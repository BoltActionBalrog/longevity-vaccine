r"""gen_thinker_sites.py -- the run-time patch table uimod.dll applies under Thinker, generated from patches.yaml.

WHY: Thinker (thinker.dll, injected by thinker.exe) patches terranx.exe in memory before the game's first
instruction and verifies each of its own writes against the bytes it expects; a failed guard is exit_fail and the
game never starts. Four sites of ours would fail those guards, so the `pracx_thinker` target leaves them clean on
disk (`exclude_sites`) and uimod.dll writes them AFTER Thinker has run. Two more Thinker merely clobbers (its
write_call replaces our E8) and the user decided ours wins at one and BOTH at two others (our thunk chained into
Thinker's function). Every one of those is a recorded user decision (ACTION_ITEMS "THINKER", 2026-10-28).

This script reads the yaml (the one source of each site's bytes), Thinker's source (where inside each span
Thinker writes, and what), and the baked cave (the exact bytes of the two base-screen thunks and the cores they
jump to, found by disassembly), and emits `src\uimod\src\thinker_sites.h`. A test regenerates the header and
fails when the checked-in one is stale, so the DLL can never carry a private, drifting copy of the yaml.

    py work\scripts\gen_thinker_sites.py            # rewrite the header
    py work\scripts\gen_thinker_sites.py --check    # exit 1 if the header on disk differs
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import shutil
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import apply_patches as ap  # noqa: E402
import config  # noqa: E402
import thinker_overlap as T  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
HEADER = ROOT / "src" / "uimod" / "src" / "thinker_sites.h"
TARGET_ID = "pracx_thinker"

#: Sites Thinker CLOBBERS (our E8 passes its guard, its call then replaces ours in memory) where the decision is
#: OURS: the DLL writes our bytes back after Thinker. (decision 2, 2026-10-28)
RESTORE_SITES = ["SetupWin_draw_item.decoration_blit_redirect"]

#: Sites Thinker clobbers where the decision is BOTH: our call-redirect thunk runs first and then enters Thinker's
#: function instead of the engine's. site id -> the engine function the thunk chain finally enters (its "native",
#: the one call the trampoline re-points at Thinker's function). (decision 4, 2026-10-28)
CHAIN_SITES = {
    "bw2.setfont_40f8f8": "Buffer_set_font",
    "bw2.l3_415ad8": "Buffer_write_l_3",
}
#: Engine entry points the chain cores end in (assemble_basewin.py SET_FONT / WRITE_L_3).
NATIVE_VA = {"Buffer_set_font": 0x5DAC70, "Buffer_write_l_3": 0x5DCEA0}

#: Sites that are a MINIMUM, not a fixed value: an imm32 the engine only needs to be "at least ours". The DLL reads
#: the live immediate and writes ours only when it is smaller -- whatever was there (clean, Scient/Thinker's, another
#: mod's). site id -> the instruction bytes around the immediate that prove it is still the instruction we mean, as
#: (offset from the site's va, byte); each is verified against the clean base when the header is generated.
#: Caviar.E_imm_618a92 is `68 <imm32>` (push size) / `E8 <rel32>` (the allocator) / `83 C4 04` at 0x618A91: the
#: z-plane buffer whose fill count a baked sibling site raises to 2 MB, so a smaller size is a heap overrun.
MIN_IMM32_SITES = {
    "Caviar.E_imm_618a92": [(-1, 0x68), (4, 0xE8), (9, 0x83), (10, 0xC4), (11, 0x04)],
}
#: The base screen's two slide calls (group basewin_slide_rails), baked as call redirects inside the ENGINE's
#: BaseWin_on_status. From 5.6.2 Thinker runs its own BaseWin_on_status (the engine's vtable slot is re-pointed), so
#: both baked sites are dead code there; Thinker's function makes the same two calls through its own pointers to the
#: engine's slide_show / slide_hide, and the DLL re-points those at the same two thunks (thinkerport.cpp, owner
#: ruling 2026-12-20). site id -> the engine function the clean site calls. The header carries, per site, the bytes
#: the bake holds there (the proof the running exe was baked with the rails) and the thunk with its first bytes.
RAIL_SITES = {
    "BaseWin_on_status.railarm_show": 0x45D440,   # slide_show(win, a2), cdecl
    "BaseWin_on_status.railarm_hide": 0x45D970,   # slide_hide(win, a2), cdecl
}
#: How many bytes of each call/jump destination the DLL compares before it writes a site that transfers there: a site
#: is written only into an exe that really carries our code at the other end (the developer exe has none).
DEST_BYTES = 8

WIN_CALL, WIN_SCIENT = 1, 2


def _quiet_load(path: Path):
    with contextlib.redirect_stdout(io.StringIO()):
        return ap.load_patches(path)


def _resolve(site: dict, key: str, s2v: dict) -> bytes:
    return ap.ByteTemplate(site[key]).resolve(int(site["virtual_addr"]), s2v)


def _thinker_windows(site: dict, thinker: dict, base: T.Image) -> list[dict]:
    """Where Thinker writes inside this site's span, in its order: (offset, length, kind, expected new byte)."""
    va, ln = int(site["virtual_addr"]), int(site["length"])
    known = T.forced_options(thinker.get("assigns", []), True)
    out = []
    for w in thinker["writes"]:
        if w.gating(True, known)[0] == "never":
            continue
        fp = T.footprint(w, base)
        if w.addr < va + ln and va < w.addr + fp:
            if w.kind == "write_call":
                kind, new = WIN_CALL, 0
            elif w.kind == "scient":
                kind, new = WIN_SCIENT, w.new[0]
            else:
                raise SystemExit(f"{site['id']}: Thinker write kind {w.kind!r} at {w.addr:#x} is not modelled; "
                                 f"extend gen_thinker_sites.py and thinkercompat.cpp together")
            text = w.text.strip() or f"Scient triple {w.old[0]:02X}->{w.new[0]:02X} (patchdata.h)"
            if w.addr < va or w.addr + fp > va + ln:
                # the DLL judges a window against the site's own byte arrays: one that sticks out would be read past them
                raise SystemExit(f"{site['id']}: Thinker's write at {w.addr:#x} (+{fp}) only partly overlaps the site "
                                 f"[{va:#x}, {va + ln:#x}); widen the site or model the partial window")
            out.append({"off": w.addr - va, "len": fp, "kind": kind, "new": new, "text": text})
    return out


def _bake(bak: Path, yaml_path: Path, workdir: Path, target: str = "pracx") -> bytes:
    """A bake of `target` (every group, the cave content these thunks live in). The cave bytes are the same in both
    targets; build() checks that, and everything else the DLL will compare, against BOTH."""
    dst = workdir / f"terranx_bake_{target}.exe"
    shutil.copy2(bak, dst)
    spec = ap.load_targets(yaml_path)[target]
    with contextlib.redirect_stdout(io.StringIO()):
        rc = ap.apply_patches(dst, yaml_path, do_apply=True, spec=spec)
    if rc != 0:
        raise SystemExit(f"apply_patches --apply ({target}) on a copy of {bak} failed (rc {rc})")
    return dst.read_bytes()


def _verify_against_bakes(entries: list, base: T.Image, bakes: dict) -> None:
    """What the DLL compares at run time, checked against the two exes it really runs on. A mismatch here would
    otherwise pass every test and then, in every player's game, skip a group (a destination) or STOP THE GAME (a
    guard of a minimum-value site) -- so it fails the generation instead (code audit 2026-11-14)."""
    for name, img in bakes.items():
        for e in entries:
            va, ln = e["va"], e["len"]
            for g in e["guards"]:
                have = img.rd(va + g["off"], 1)[0]
                if have != g["byte"]:
                    raise SystemExit(f"{e['id']}: guard byte at {va + g['off']:#x} is {have:02X} in the {name} bake, not "
                                     f"{g['byte']:02X}: a patch now touches the instruction this site's guards describe")
            for d in e["dests"]:
                have = img.rd(d["va"], len(d["bytes"]))
                if have != d["bytes"]:
                    raise SystemExit(f"{e['id']}: destination {d['va']:#x} holds {have.hex()} in the {name} bake, not "
                                     f"{d['bytes'].hex()}: the two targets no longer share that code")
            live = img.rd(va, ln)
            if e["mode"] == "MIN_IMM32":
                want = e["ours"] if name == "pracx" else e["clean"]
            else:
                want = e["ours"] if name == "pracx" or e["mode"] == "RESTORE" else e["clean"]
            if live != want:
                raise SystemExit(f"{e['id']}: the {name} bake holds {live.hex()} at the site, expected {want.hex()}")
    for e in entries:
        for d in e["dests"]:
            try:
                clean = base.rd(d["va"], len(d["bytes"]))
            except Exception:                      # beyond the clean image: a cave section of ours
                continue
            if clean == d["bytes"]:
                raise SystemExit(f"{e['id']}: destination {d['va']:#x} holds the same bytes in the clean exe: it is not OUR "
                                 f"code, so comparing it proves nothing (and another mod may rewrite it)")


def _disasm_extent(img: T.Image, va: int) -> tuple[int, list[dict]]:
    """Linear sweep from `va` to the first unconditional jmp/ret past every forward branch seen so far.
    Returns (length, rel32 fixups [{off, target, is_jmp}]) -- rel32 CALL/JMP/Jcc only; rel8 branches stay valid
    inside a contiguous copy and are not listed."""
    import capstone
    cs = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    cs.detail = True
    code = img.rd(va, 0x200)
    fix, far, pos = [], va, 0
    for ins in cs.disasm(code, va):
        pos = ins.address + ins.size - va
        uncond = ins.mnemonic in ("jmp", "ret")
        if ins.mnemonic in ("call", "jmp") or ins.mnemonic.startswith("j"):
            op = ins.operands[0] if ins.operands else None
            if op is not None and op.type == capstone.x86.X86_OP_IMM:
                tgt = op.imm
                if ins.size in (5, 6) and ins.bytes[0] in (0xE8, 0xE9, 0x0F):
                    fix.append({"off": ins.address + ins.size - 4 - va, "target": tgt, "is_jmp": ins.mnemonic != "call"})
                if ins.mnemonic != "call" and va <= tgt < va + 0x200:
                    far = max(far, tgt)
        if uncond and ins.address >= far:
            break
    else:
        raise SystemExit(f"no terminating jmp/ret within 0x200 bytes of {va:#x}")
    return pos, fix


def _chain(site: dict, native: str, s2v: dict, bake: T.Image) -> dict:
    """The call-redirect thunk at the site (`call core; jmp ext` or `mov edx,imm; jmp core`) and the core it jumps
    to, as one contiguous trampoline image: thunk minus its final jmp, then the core. Every rel32 keeps its
    absolute target except the ONE that enters the native engine function -- the DLL re-points that at Thinker's."""
    new_t = ap.ByteTemplate(site["new_bytes"])
    names = [p for k, p in new_t.segments if k == "rel32"]
    if len(names) != 1:
        raise SystemExit(f"{site['id']}: expected one rel32 thunk in new_bytes, got {names}")
    thunk_va = s2v[names[0]]
    t_len, t_fix = _disasm_extent(bake, thunk_va)
    if not t_fix or not t_fix[-1]["is_jmp"] or t_fix[-1]["off"] != t_len - 4:
        raise SystemExit(f"{site['id']}: thunk {names[0]} at {thunk_va:#x} does not end in `jmp core`")
    core_va = t_fix[-1]["target"]
    prelude_len = t_len - 5
    c_len, c_fix = _disasm_extent(bake, core_va)
    nat = NATIVE_VA[native]
    tails = [f for f in c_fix if f["target"] == nat]
    if len(tails) != 1:
        raise SystemExit(f"{site['id']}: core at {core_va:#x} must enter {native} exactly once, found {len(tails)}")
    # A rel32 that lands INSIDE the copied bytes would keep its absolute target and jump back into the original
    # cave, whose tail enters the ENGINE function -- Thinker's would be skipped on that path. Both cores branch
    # internally with rel8 only today; refuse the day one grows a rel32.
    for f in t_fix[:-1]:
        if thunk_va <= f["target"] < thunk_va + t_len:
            raise SystemExit(f"{site['id']}: thunk at {thunk_va:#x} branches inside itself with a rel32 at +{f['off']:#x}")
    for f in c_fix:
        if core_va <= f["target"] < core_va + c_len:
            raise SystemExit(f"{site['id']}: core at {core_va:#x} branches inside itself with a rel32 at +{f['off']:#x}")
    fixups = [{"off": f["off"], "target": f["target"]} for f in t_fix[:-1]]
    fixups += [{"off": prelude_len + f["off"], "target": f["target"]} for f in c_fix]
    return {"id": site["id"], "site_va": int(site["virtual_addr"]), "thunk": names[0], "thunk_va": thunk_va,
            "thunk_bytes": bake.rd(thunk_va, t_len), "prelude_len": prelude_len,
            "core_va": core_va, "core_bytes": bake.rd(core_va, c_len),
            "fixups": fixups, "tail_off": prelude_len + tails[0]["off"], "native": native, "native_va": nat}


def build(yaml_path: Path, bak: Path, thinker_src: Path) -> str:
    sites, groups, caves, symbols = _quiet_load(yaml_path)
    s2v = ap.build_symbol_table(symbols, caves)
    by_id = {s["id"]: s for s in sites}
    spec = ap.load_targets(yaml_path)[TARGET_ID]
    thinker = T.load_thinker(thinker_src)
    base = T.Image(bak)
    with tempfile.TemporaryDirectory(prefix="thinker_sites_") as td:
        raw = _bake(bak, yaml_path, Path(td))
        bake = T.Image(Path(td) / "terranx_bake_pracx.exe", raw)
        bake_md5 = hashlib.md5(raw).hexdigest()
        raw_t = _bake(bak, yaml_path, Path(td), TARGET_ID)
        bake_thinker = T.Image(Path(td) / f"terranx_bake_{TARGET_ID}.exe", raw_t)

    excluded = [by_id[i] for i in sorted(spec.exclude_sites)]
    restore = [by_id[i] for i in RESTORE_SITES]
    # A site Thinker writes into must belong to a patches.yaml group: the DLL's all-or-nothing rule skips the GROUP
    # in reduced mode, and a standalone site has none to skip (patches.yaml also has standalone sites; none of them
    # may collide with Thinker).
    for s in sites:
        if "length" in s and not s.get("group") and _thinker_windows(s, thinker, base):
            raise SystemExit(f"{s['id']}: Thinker writes inside this standalone site; give it a patches.yaml group "
                             f"so reduced mode can skip it with its group")
    entries = []
    for mode, group in (("EXCLUDED", excluded), ("RESTORE", restore)):
        for s in group:
            wins = _thinker_windows(s, thinker, base)
            if not wins:
                raise SystemExit(f"{s['id']}: Thinker writes nothing inside it; it should not be in this table")
            va, ln = int(s["virtual_addr"]), int(s["length"])
            site_mode, guards = mode, []
            if s["id"] in MIN_IMM32_SITES:
                if mode != "EXCLUDED" or ln != 4:
                    raise SystemExit(f"{s['id']}: a minimum-value site must be an excluded 4-byte immediate")
                site_mode = "MIN_IMM32"
                for off, byte in MIN_IMM32_SITES[s["id"]]:
                    have = base.rd(va + off, 1)[0]
                    if have != byte:
                        raise SystemExit(f"{s['id']}: guard byte at {va + off:#x} is {have:02X} in the clean base, not {byte:02X}")
                    guards.append({"off": off, "byte": byte})
            entries.append({"id": s["id"], "mode": site_mode, "va": va, "len": ln, "group": s["group"],
                            "clean": _resolve(s, "original_bytes", s2v), "ours": _resolve(s, "new_bytes", s2v),
                            "windows": wins, "dests": _dests(s, s2v, bake), "guards": guards})
    for sid in MIN_IMM32_SITES:
        if sid not in {e["id"] for e in entries}:
            raise SystemExit(f"{sid}: listed as a minimum-value site but not in the table")
    _verify_against_bakes(entries, base, {"pracx": bake, TARGET_ID: bake_thinker})
    chains = [_chain(by_id[i], n, s2v, bake) for i, n in CHAIN_SITES.items()]
    rails = [_rail(by_id[i], eng, s2v, thinker, base, {"pracx": bake, TARGET_ID: bake_thinker})
             for i, eng in RAIL_SITES.items()]
    return render(entries, chains, spec, bake_md5, thinker, rails)


def _rail(site: dict, engine_va: int, s2v: dict, thinker: dict, base: T.Image, bakes: dict) -> dict:
    """One base-screen slide call: the clean site must be `call <engine_va>`, ours `call <one thunk>`, Thinker must
    write nothing there, and BOTH bakes must hold our bytes at the site (the DLL takes them as the proof that the
    running exe carries the rails)."""
    sid, va, ln = site["id"], int(site["virtual_addr"]), int(site["length"])
    clean, ours = _resolve(site, "original_bytes", s2v), _resolve(site, "new_bytes", s2v)
    if ln != 5 or clean[0] != 0xE8 or ours[0] != 0xE8:
        raise SystemExit(f"{sid}: a slide-rail site must be a 5-byte call in the clean base and in ours")
    if base.rd(va, ln) != clean:
        raise SystemExit(f"{sid}: the clean base does not hold the site's original bytes")
    target = (va + 5 + struct.unpack("<i", clean[1:5])[0]) & 0xFFFFFFFF
    if target != engine_va:
        raise SystemExit(f"{sid}: the clean site calls {target:#x}, not {engine_va:#x}")
    if _thinker_windows(site, thinker, base):
        raise SystemExit(f"{sid}: Thinker writes inside this site; it is not a dead call that only needs its pointer moved")
    for name, img in bakes.items():
        if img.rd(va, ln) != ours:
            raise SystemExit(f"{sid}: the {name} bake does not hold our call at {va:#x}")
    dests = _dests(site, s2v, bakes["pracx"])
    if len(dests) != 1:
        raise SystemExit(f"{sid}: expected one thunk, found {len(dests)}")
    if any(img.rd(dests[0]["va"], DEST_BYTES) != dests[0]["bytes"] for img in bakes.values()):
        raise SystemExit(f"{sid}: the bakes disagree about {dests[0]['name']}")
    return {"id": sid, "va": va, "ours": ours, "engine_va": engine_va, "thunk": dests[0]}


def _dests(site: dict, s2v: dict, bake: T.Image) -> list[dict]:
    """Every symbol our bytes at this site transfer to (its rel32 segments), with the first DEST_BYTES bytes the PRACX
    bake holds there. The DLL writes the site only when the running exe holds the same bytes at each: our code is
    really at the other end of the call."""
    if site["id"] in MIN_IMM32_SITES:
        return []                                  # an immediate, not code: it transfers nowhere
    import capstone
    va, ln = int(site["virtual_addr"]), int(site["length"])
    names = {s2v[p]: p for k, p in ap.ByteTemplate(site["new_bytes"]).segments if k == "rel32"}
    cs = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    cs.detail = True
    out, seen, end = [], set(), va
    # Our bytes are code: decode them where they will live and take every call / jump that leaves the site. (A symbol
    # in the yaml and a literal rel32 both show up here; the names are only for the header's comments.)
    for ins in cs.disasm(_resolve(site, "new_bytes", s2v), va):
        end = ins.address + ins.size
        if ins.mnemonic == "call" or ins.mnemonic.startswith("j"):
            op = ins.operands[0] if ins.operands else None
            if op is not None and op.type == capstone.x86.X86_OP_IMM:
                tgt = op.imm & 0xFFFFFFFF
                if not (va <= tgt < va + ln) and tgt not in seen:
                    seen.add(tgt)
                    out.append({"name": names.get(tgt, "(literal)"), "va": tgt, "bytes": bake.rd(tgt, DEST_BYTES)})
    if end != va + ln:
        raise SystemExit(f"{site['id']}: our bytes do not decode to the end of the site ({end:#x} != {va + ln:#x})")
    missing = set(names) - seen
    if missing:
        raise SystemExit(f"{site['id']}: rel32 symbols not reached by decoding: {sorted(names[m] for m in missing)}")
    return out


def _hex(b: bytes, per_line: int = 16, indent: str = "    ") -> str:
    lines = []
    for i in range(0, len(b), per_line):
        lines.append(indent + ", ".join(f"0x{x:02X}" for x in b[i:i + per_line]) + ",")
    return "\n".join(lines)


def _cname(sid: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in sid)


def render(entries: list, chains: list, spec, bake_md5: str, thinker: dict, rails: list) -> str:
    o = []
    w = o.append
    w("// thinker_sites.h -- GENERATED by work\\scripts\\gen_thinker_sites.py from work\\patches\\patches.yaml")
    w(f"// (target {spec.id}, pracx bake {bake_md5}, Thinker write surface: {thinker['counts'].get('write_call')} write_call /")
    w(f"// {thinker['counts'].get('scient')} Scient triples). DO NOT EDIT: tests/test_thinker_sites_header.py regenerates it")
    w("// and fails when this file differs. The decisions behind every entry: ACTION_ITEMS.md \"THINKER\" (user, 2026-10-28).")
    w("#pragma once")
    w("#include <cstdint>")
    w("")
    w("namespace thinker_sites {")
    w("")
    w("// Where Thinker writes inside a site's span. kCall: a write_call -> E8 + rel32 whose target lies inside")
    w("// thinker.dll. kScient: one of Scient's byte triples -> the byte is either the clean value or `scient_new`.")
    w("enum WindowKind : uint8_t { kCall = 1, kScient = 2 };")
    w("struct Window { uint32_t off; uint32_t len; WindowKind kind; uint8_t scient_new; };")
    w("")
    w("// kExcluded: left CLEAN on disk by the patcher under Thinker (Thinker's guard would reject our bytes); every byte")
    w("//   outside the windows must still read as the clean base, then the DLL writes `ours`. Also applied when Thinker is")
    w("//   NOT loaded (terranx.exe started directly in a Thinker folder): the rest of the group is on disk and assumes it.")
    w("// kRestore: OUR bytes are on disk; Thinker's write_call replaces our E8's rel32; the DLL writes `ours` back.")
    w("// kMinImm32: an imm32 the engine needs to be AT LEAST `ours` (little-endian). The DLL checks `guards` (the")
    w("//   instruction around it), reads the live value and writes ours only when it is smaller -- whatever was there.")
    w("//   Never skipped with its group: a smaller value is a heap overrun under the group's baked sites.")
    w("enum SiteMode : uint8_t { kExcluded = 1, kRestore = 2, kMinImm32 = 3 };")
    w("// A place our bytes at a site call or jump to, and the bytes the PRACX bake holds there: the site is written only")
    w("// when the running exe holds them too (an exe without our code caves gets none of these calls).")
    w(f"struct Dest {{ uint32_t va; uint8_t bytes[{DEST_BYTES}]; }};")
    w("// One byte of the instruction around a kMinImm32 immediate, at `off` bytes from the site's va.")
    w("struct Guard { int32_t off; uint8_t byte; };")
    w("struct Site {")
    w("    const char* id;")
    w("    uint32_t va;")
    w("    uint32_t len;")
    w("    const uint8_t* clean;     // the clean base's bytes (resolved original_bytes)")
    w("    const uint8_t* ours;      // what the patcher would have written (resolved new_bytes)")
    w("    const Window* windows;")
    w("    uint32_t nwindows;")
    w("    const char* group;        // the patches.yaml group: its other sites are baked on disk and assume these")
    w("    const Dest* dests;")
    w("    uint32_t ndests;")
    w("    const Guard* guards;")
    w("    uint32_t nguards;")
    w("    SiteMode mode;")
    w("};")
    w("")
    w("// A call-redirect site where the decision is BOTH ours and Thinker's: our thunk (`thunk_bytes` at thunk_va, a")
    w("// `call core; jmp ext` / `mov edx,imm; jmp core` stub) and the core it jumps to are copied into one trampoline")
    w("// (thunk minus its final jmp, then the core); every rel32 keeps its absolute target except the one at `tail_off`,")
    w("// which entered the engine function `native_va` and now enters Thinker's function (read from the E8 Thinker left")
    w("// at the site). The site's E8 is then re-pointed at the trampoline. The trampoline's actual forms (a witness")
    w("// counter first, three shapes) are in thinkerchain_core.h; `off` is relative to the thunk's first byte.")
    w("struct Fixup { uint32_t off; uint32_t target; };")
    w("struct Chain {")
    w("    const char* id;")
    w("    uint32_t site_va;")
    w("    uint32_t thunk_va;")
    w("    const uint8_t* thunk_bytes;")
    w("    uint32_t thunk_len;")
    w("    uint32_t prelude_len;     // thunk bytes copied (all but its final 5-byte jmp)")
    w("    uint32_t core_va;")
    w("    const uint8_t* core_bytes;")
    w("    uint32_t core_len;")
    w("    const Fixup* fixups;      // offsets into thunk prelude + core (as if laid end to end)")
    w("    uint32_t nfixups;")
    w("    uint32_t tail_off;        // the fixup that enters native_va -> Thinker's function")
    w("    uint32_t native_va;")
    w("};")
    w("")
    for e in entries:
        n = _cname(e["id"])
        w(f"// {e['id']} @ {e['va']:#010x} ({e['len']} bytes, {e['mode'].lower()}); Thinker writes:")
        for win in e["windows"]:
            w(f"//   +{win['off']:#x} len {win['len']}: {win['text']}")
        w(f"static const uint8_t k_{n}_clean[{e['len']}] = {{")
        w(_hex(e["clean"]))
        w("};")
        w(f"static const uint8_t k_{n}_ours[{e['len']}] = {{")
        w(_hex(e["ours"]))
        w("};")
        w(f"static const Window k_{n}_win[{len(e['windows'])}] = {{")
        for win in e["windows"]:
            kind = "kCall" if win["kind"] == WIN_CALL else "kScient"
            w(f"    {{ {win['off']:#x}, {win['len']}, {kind}, 0x{win['new']:02X} }},")
        w("};")
        if e["dests"]:
            w(f"static const Dest k_{n}_dest[{len(e['dests'])}] = {{")
            for d in e["dests"]:
                w(f"    {{ {d['va']:#010x}, {{ {', '.join(f'0x{x:02X}' for x in d['bytes'])} }} }},   // {d['name']}")
            w("};")
        if e["guards"]:
            w(f"static const Guard k_{n}_guard[{len(e['guards'])}] = {{")
            for g in e["guards"]:
                w(f"    {{ {g['off']}, 0x{g['byte']:02X} }},")
            w("};")
        w("")
    modes = {"EXCLUDED": "kExcluded", "RESTORE": "kRestore", "MIN_IMM32": "kMinImm32"}
    w(f"static const Site kSites[{len(entries)}] = {{")
    for e in entries:
        n = _cname(e["id"])
        dest = f"k_{n}_dest, {len(e['dests'])}" if e["dests"] else "nullptr, 0"
        guard = f"k_{n}_guard, {len(e['guards'])}" if e["guards"] else "nullptr, 0"
        w(f"    {{ \"{e['id']}\", {e['va']:#010x}, {e['len']}, k_{n}_clean, k_{n}_ours, k_{n}_win, {len(e['windows'])}, "
          f"\"{e['group']}\", {dest}, {guard}, {modes[e['mode']]} }},")
    w("};")
    w(f"static const uint32_t kNumSites = {len(entries)};")
    w("")
    for c in chains:
        n = _cname(c["id"])
        w(f"// {c['id']} @ {c['site_va']:#010x}: {c['thunk']} @ {c['thunk_va']:#010x} -> core @ {c['core_va']:#010x} -> {c['native']} @ {c['native_va']:#010x}")
        w(f"static const uint8_t k_{n}_thunk[{len(c['thunk_bytes'])}] = {{")
        w(_hex(c["thunk_bytes"]))
        w("};")
        w(f"static const uint8_t k_{n}_core[{len(c['core_bytes'])}] = {{")
        w(_hex(c["core_bytes"]))
        w("};")
        w(f"static const Fixup k_{n}_fix[{len(c['fixups'])}] = {{")
        for f in c["fixups"]:
            w(f"    {{ {f['off']:#x}, {f['target']:#010x} }},")
        w("};")
        w("")
    w(f"static const Chain kChains[{len(chains)}] = {{")
    for c in chains:
        n = _cname(c["id"])
        w(f"    {{ \"{c['id']}\", {c['site_va']:#010x}, {c['thunk_va']:#010x}, k_{n}_thunk, {len(c['thunk_bytes'])}, {c['prelude_len']}, "
          f"{c['core_va']:#010x}, k_{n}_core, {len(c['core_bytes'])}, k_{n}_fix, {len(c['fixups'])}, {c['tail_off']:#x}, {c['native_va']:#010x} }},")
    w("};")
    w(f"static const uint32_t kNumChains = {len(chains)};")
    w("")
    w("// The base screen's slide calls, baked as call redirects inside the ENGINE's BaseWin_on_status. A Thinker that runs")
    w("// its own BaseWin_on_status never reaches them: it calls `engine_va` through its own pointer, which the DLL re-points")
    w("// at `thunk` (cdecl(win, a2), as the engine's call) -- only when the running exe holds `ours` at the dead site and")
    w("// the thunk's first bytes, i.e. it was baked with the rails.")
    w("struct Rail { const char* id; uint32_t site_va; uint8_t ours[5]; uint32_t engine_va; Dest thunk; };")
    w(f"static const Rail kSlideRails[{len(rails)}] = {{")
    for r in rails:
        t = r["thunk"]
        w(f"    {{ \"{r['id']}\", {r['va']:#010x}, {{ {', '.join(f'0x{x:02X}' for x in r['ours'])} }}, {r['engine_va']:#010x}, "
          f"{{ {t['va']:#010x}, {{ {', '.join(f'0x{x:02X}' for x in t['bytes'])} }} }} }},   // {t['name']}")
    w("};")
    w("enum : uint32_t { kRailShow = 0, kRailHide = 1 };")
    w("")
    w("} // namespace thinker_sites")
    return "\n".join(o) + "\n"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument("--yaml", type=Path, default=Path(ap.DEFAULT_PATCHES))
    p.add_argument("--bak", type=Path, default=None, help="the clean PRACX base (default: the configured .bak)")
    p.add_argument("--thinker-src", type=Path, default=T.THINKER_SRC)
    p.add_argument("--out", type=Path, default=HEADER)
    p.add_argument("--check", action="store_true", help="compare with --out instead of writing; exit 1 on drift")
    a = p.parse_args(argv)
    bak = a.bak or config.terranx_bak()
    text = build(a.yaml, bak, a.thinker_src)
    if a.check:
        cur = a.out.read_text(encoding="utf-8") if a.out.exists() else ""
        if cur != text:
            print(f"{a.out} is STALE: regenerate with  py {Path(__file__).name}")
            return 1
        print(f"{a.out} is current")
        return 0
    a.out.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {a.out} ({len(text.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
