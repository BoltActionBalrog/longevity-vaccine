"""Three screen brackets at their callee's ENTRY (2026-11-24), the way the Council's moved on 2026-11-21 (ebc538e).

THE BUG: Thinker 5.6 (our pinned Thinker) replaces or orphans the engine functions that held three call-site brackets,
and calls the callee itself, so each bracket never ran under it:
  * the Monument   -- t_mon_build sat on `call load_monicons` @0x476AE6 inside monument() 0x476A50, which 5.6
                      write_jumps to its own monument() (monument.cpp, MonuWin_init = 0x472230): vanilla size;
  * combat console -- t_cmb_init sat on `call BattleWin_init` @0x58F1DB inside the engine's system_init 0x58F040,
                      orphaned by 5.6's own system_init (game.cpp): the boxes kept the native 4-px inset / 3-px gap;
  * the lobby      -- thunk_netwin_bracket sat on `call NetWin_exec` @0x58DBDA inside the engine's
                      multiplayer_init 0x58DB30, orphaned by 5.6's own multiplayer_init (game.cpp, NetWin_exec =
                      0x482490): g_netwin_active stayed 0, LAUNCH GAME / CANCEL clipped to a strip (seen in game).
THE FIX: each callee's entry is `push <thunk>; ret` + 3 NOPs over its 9-byte prologue (site <callee>.entry_bracket,
detour_inplace); the thunk calls a trampoline on the entry-trampoline page pcave2 0x47000..0x47FFF (the 9 displaced
bytes verbatim, then `push <entry + 9>; ret`); the engine's old call is the engine's own again.  Every caller is
bracketed: the engine's (no Thinker, Thinker 5.5) and Thinker 5.6's own.

This module pins, per bracket: the displaced head is whole instructions with no relative operand, read from the clean
base; the yaml site / trampoline; the SHIPPED bytes (entry, thunk -> trampoline, old call site = the base); that
nothing else in the image reaches the inside of the head and the entry keeps exactly its one engine caller; that
neither Thinker 5.6 (every write of patch.cpp / patchdata) nor PRACX (pracx.cpp's hook / change / api tables) writes
inside the head; that Thinker's own code calls the callee (why the entry is the point that catches it); and that the
two assemblers emit the shipped trampolines.  The screens' behaviour through the entry: test_mon_asm_parity.py
(the build lever entered at 0x472230), test_scaling_combat_parity.py + test_combat_entry_e2e.py (BattleWin_init on the
real image), test_netwin_entry_e2e.py (the lobby on the real image).
"""
from __future__ import annotations

import contextlib
import io
import re
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
pefile = pytest.importorskip("pefile")
np = pytest.importorskip("numpy")
capstone = pytest.importorskip("capstone")

import apply_patches as ap  # noqa: E402

PCAVE2 = 0x00A0C000
TRAMP_PAGE = (PCAVE2 + 0x47000, PCAVE2 + 0x48000)
#: site id -> (callee, entry, displaced head, thunk, trampoline, the engine call it sat on until 2026-11-24, its old
#: site id, Thinker 5.6's name for the callee)
ENTRIES = {
    "load_monicons.entry_bracket": ("load_monicons", 0x472230, "55 8B EC 64 A1 00 00 00 00", "t_mon_build",
                                    "t_mon_tramp", 0x476AE6, "monument.load_monicons", "MonuWin_init"),
    "BattleWin_init.entry_bracket": ("BattleWin_init", 0x4219E0, "55 8B EC 81 EC 88 05 00 00", "t_cmb_init",
                                     "t_cmb_tramp", 0x58F1DB, "system_init.battlewin_init", "BattleWin_init"),
    "NetWin_exec.entry_bracket": ("NetWin_exec", 0x482490, "55 8B EC 81 EC C0 0A 00 00",
                                         "thunk_netwin_bracket", "t_nw_exec_tramp", 0x58DBDA,
                                         "multiplayer_init.netwin_bracket", "NetWin_exec"),
}
IDS = sorted(ENTRIES)


@pytest.fixture(scope="module")
def doc():
    sites, _groups, caves, symbols = ap.load_patches(Path(ap.DEFAULT_PATCHES))
    sym = ap.build_symbol_table(symbols, caves)
    contents = {}
    for c in caves:
        for ent in c.get("contents") or []:
            va = int(c["virtual_addr"]) + int(ent["offset"])
            contents[ent["id"]] = (va, bytes(ap.ByteTemplate(" ".join(str(ent["bytes"]).split())).resolve(va, sym)))
    return {s["id"]: s for s in sites}, sym, contents


def _pe(path):
    pe = pefile.PE(str(path), fast_load=True)
    return pe, pe.OPTIONAL_HEADER.ImageBase


def _head(sid):
    fn, entry, head, *_ = ENTRIES[sid]
    return entry, bytes.fromhex(head)


# ---- the head, from the clean base ---------------------------------------------------------------------------------
@pytest.mark.parametrize("sid", IDS)
def test_head_is_whole_instructions_without_relative_operands(bak_path, sid):
    """`push imm32; ret` needs six bytes: the head is the first instructions covering them, WHOLE, with no relative
    operand (they run at another address) -- and the resume point is the next instruction."""
    entry, head = _head(sid)
    pe, ib = _pe(bak_path)
    code = pe.get_data(entry - ib, 32)
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    md.detail = True
    n = 0
    for ins in md.disasm(code, entry):
        if n >= 6:
            break
        assert not (ins.mnemonic.startswith("j") or ins.mnemonic in ("call", "loop", "loope", "loopne", "jecxz")), ins
        n += ins.size
    assert n == len(head) == 9 and code[:n] == head, (sid, n, code[:n].hex())


# ---- the yaml ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("sid", IDS)
def test_yaml_site_is_the_entry_detour_and_the_trampoline_the_head(doc, sid):
    sites, sym, contents = doc
    fn, entry, head_hex, thunk, tramp, old_site, old_id, _tn = ENTRIES[sid]
    head = bytes.fromhex(head_hex)
    s = sites[sid]
    assert (s["function"], s["virtual_addr"], s["length"], s["pattern"]) == (fn, entry, 9, "detour_inplace")
    assert bytes.fromhex(s["original_bytes"]) == head
    assert " ".join(s["new_bytes"].split()) == f"68 {{abs32:{thunk}}} C3 90 90 90"
    assert old_id not in sites, "the call-site bracket is retired"
    for o in sites.values():                     # nothing of ours left on the engine's old call
        lo, ln = int(o["virtual_addr"]), int(o.get("length") or len(str(o.get("original_bytes", "")).split()))
        assert not (lo <= old_site + 4 and old_site < lo + ln), (o["id"], hex(old_site))
    va, b = contents[tramp]
    assert va == sym[tramp] and TRAMP_PAGE[0] <= va and va + 16 <= TRAMP_PAGE[1] and va % 16 == 0
    assert b == head + b"\x68" + struct.pack("<I", entry + len(head)) + b"\xC3"


def test_the_trampoline_page_slots_are_disjoint(doc):
    _s, sym, contents = doc
    on_page = sorted((va, va + len(b), n) for n, (va, b) in contents.items() if TRAMP_PAGE[0] <= va < TRAMP_PAGE[1])
    assert [n for *_r, n in on_page] == ["t_cw_exec_tramp", "t_mon_tramp", "t_cmb_tramp", "t_nw_exec_tramp"]
    for (_a0, a1, n1), (b0, _b1, n2) in zip(on_page, on_page[1:]):
        assert a1 <= b0, (n1, n2)


# ---- the shipped image ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("sid", IDS)
def test_shipped_entry_thunk_trampoline_and_the_engine_call(baked_exe, bak_path, doc, sid):
    """The entry holds the detour, the thunk calls the trampoline (and never the entry -- that would bracket twice and
    recurse), the trampoline is shipped, and the engine's old call is the base's own byte for byte (a bracket there AND
    at the entry would raise and drop the flag twice, and run ensure / the post-build levers twice)."""
    _s, sym, contents = doc
    fn, entry, head_hex, thunk, tramp, old_site, _oid, _tn = ENTRIES[sid]
    pe, ib = _pe(baked_exe)
    base, _ = _pe(bak_path)
    assert pe.get_data(entry - ib, 9) == b"\x68" + struct.pack("<I", sym[thunk]) + b"\xC3\x90\x90\x90"
    call = b"\xE8" + struct.pack("<i", entry - (old_site + 5))
    assert pe.get_data(old_site - ib, 5) == base.get_data(old_site - ib, 5) == call
    tva, tb = contents[tramp]
    assert pe.get_data(tva - ib, len(tb)) == tb
    hva, hb = contents[thunk]
    assert pe.get_data(hva - ib, len(hb)) == hb
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    targets = [int(i.op_str, 16) for i in md.disasm(hb, hva) if i.mnemonic in ("call", "jmp") and i.op_str.startswith("0x")]
    assert targets.count(tva) == 1 and entry not in targets, [hex(t) for t in targets]


def _sync_starts(data, va, entry, lo, hi):
    """Instruction starts in [lo, hi) of a linear decode that SYNCS with the function entry: started at a 16-aligned
    address after padding (int3 / nop / ret) before `lo` -- a byte pattern inside an immediate is not a branch."""
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    for s in range((lo - 0x4000) & ~0xF, lo & ~0xF, 16):     # the nearest function start before may lie far back
        if s - va < 1 or data[s - va - 1] not in (0xCC, 0x90, 0xC3):
            continue
        starts = {i.address: i for i in md.disasm(bytes(data[s - va:hi - va + 16]), s)}
        if entry in starts:
            return {a: i for a, i in starts.items() if lo <= a < hi}
    raise AssertionError(f"no padding-aligned decode syncs with {entry:#x}")


@pytest.mark.parametrize("sid", IDS)
def test_nothing_else_reaches_the_inside_of_the_head(baked_exe, sid):
    """Nothing in the shipped image -- the engine, the caves, any section -- branches or points into entry+1 .. entry+8
    (the detour's operand, its ret and NOPs): no call / jmp / jcc rel32, no short branch, no absolute pointer.  And the
    entry itself keeps exactly its one direct caller, the engine's call (our thunks reach the function through the
    trampoline)."""
    fn, entry, _h, _t, _tr, old_site, _oid, _tn = ENTRIES[sid]
    lo, hi = entry + 1, entry + 9
    pe, ib = _pe(baked_exe)
    callers = []
    for sec in pe.sections:
        data = np.frombuffer(sec.get_data(), dtype=np.uint8)
        va = ib + sec.VirtualAddress
        n = len(data)
        if n < 8:
            continue
        pos = np.arange(n - 5, dtype=np.int64)
        le32 = (data[:-3].astype(np.int64) | (data[1:-2].astype(np.int64) << 8) | (data[2:-1].astype(np.int64) << 16)
                | (data[3:].astype(np.int64) << 24))
        s32 = np.where(le32 >= 1 << 31, le32 - (1 << 32), le32)
        op = data[:n - 5]
        near = (op == 0xE8) | (op == 0xE9)
        tgt = (va + pos + 5 + s32[1:n - 4]) & 0xFFFFFFFF
        assert not np.any(near & (tgt >= lo) & (tgt < hi)), f"{sec.Name}: a call/jmp rel32 into the head"
        callers += [(int(va + i), int(op[i])) for i in np.nonzero(near & (tgt == entry))[0]]
        jcc = (data[:n - 5] == 0x0F) & ((data[1:n - 4] & 0xF0) == 0x80)
        tgt6 = (va + pos + 6 + s32[2:n - 3]) & 0xFFFFFFFF
        assert not np.any(jcc & (tgt6 >= lo) & (tgt6 < hi)), f"{sec.Name}: a jcc rel32 into the head"
        assert not np.any((le32 >= lo) & (le32 < hi)), f"{sec.Name}: an absolute pointer into the head"
        if va <= entry < va + n:
            w0, w1 = entry - 130, entry + 9 + 130
            for a, ins in _sync_starts(data, va, entry, w0, w1).items():
                b = data[a - va]
                if b == 0xEB or 0x70 <= b <= 0x7F or 0xE0 <= b <= 0xE3:
                    t = a + 2 + int(np.int8(data[a - va + 1]))
                    assert not lo <= t < hi, f"{a:#x}: short branch into the head ({ins.mnemonic} {ins.op_str})"
    real = []
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    for a, opc in callers:                              # a byte pattern inside an instruction is not a caller
        ins = next(md.disasm(pe.get_data(a - ib, 5), a), None)
        if ins is not None and ins.size == 5 and int(ins.op_str, 16) == entry:
            real.append((a, opc))
    assert real == [(old_site, 0xE8)], real


# ---- nobody else writes there --------------------------------------------------------------------------------------
@pytest.mark.parametrize("sid", IDS)
def test_thinker_writes_nothing_in_the_head(need_local, bak_path, sid, thinker_clone):
    import thinker_overlap as T
    need_local(T.THINKER_SRC / "patch.cpp", "the Thinker source clone (refs/thinker)")
    entry, head = _head(sid)
    img = T.Image(bak_path)
    hits = []
    for w in T.load_thinker()["writes"]:
        fp = max(T.footprint(w, img), 1)
        if w.addr < entry + len(head) and entry < w.addr + fp:
            hits.append((hex(w.addr), w.kind, w.text[:80]))
    assert not hits, hits


@pytest.mark.parametrize("sid", IDS)
def test_pracx_writes_nothing_near_the_head(need_local, sid):
    """prax.dll patches the image at startup from three tables in pracx.cpp (m_astHooks: a rel32 at addr..addr+3,
    m_astChanges: bytes at addr.., m_astApi: a dword): no address of them within 16 bytes of the head."""
    src = need_local(ROOT.parent / "refs" / "pracx" / "shared" / "pracx.cpp", "the PRACX source clone (refs/pracx)")
    text = src.read_text(encoding="utf-8", errors="replace")
    block = text[text.index("m_astHooks[] = {"):text.index("m_aiZoomDetailChanges")]
    addrs = {int(a, 16) for a in re.findall(r"0x([0-9A-Fa-f]{6,8})\b", block)}
    assert len(addrs) > 40, "the tables were not found"
    entry, head = _head(sid)
    assert not [hex(a) for a in addrs if entry - 16 <= a < entry + len(head) + 16]


@pytest.mark.parametrize("sid", IDS)
def test_thinker_calls_the_callee_itself(need_local, sid, thinker_clone):
    """Why the ENTRY: Thinker 5.6's own C++ calls the callee through its engine pointer (the engine function that held
    the old call site is replaced or orphaned), and the pointer is the entry address."""
    import thinker_overlap as T
    src = need_local(T.THINKER_SRC / "engine.cpp", "the Thinker source clone (refs/thinker)").parent
    _fn, entry, *_r, tname = ENTRIES[sid]
    eng = (src / "engine.cpp").read_text(encoding="utf-8", errors="replace")
    m = re.search(r"^\w+\s+%s\s*=\s*\(\w+\)\s*0x([0-9A-Fa-f]+)\s*;" % re.escape(tname), eng, re.M)
    assert m and int(m.group(1), 16) == entry, tname
    users = [p.name for p in src.glob("*.cpp") if p.name != "engine.cpp"
             and re.search(r"\b%s\s*\(" % re.escape(tname), p.read_text(encoding="utf-8", errors="replace"))]
    assert users, f"{tname}: no Thinker caller (the bracket would still run at the entry, but re-check the reason)"


# ---- the assemblers emit the shipped trampolines -------------------------------------------------------------------
def test_assemble_mon_emits_the_shipped_entry(doc):
    sites, _sym, contents = doc
    with contextlib.redirect_stdout(io.StringIO()):
        import assemble_mon as AM
    layout, _c, _e, names = AM.assemble_all()
    off, b = layout["t_mon_tramp"]
    assert (AM.PCAVE2 + off, b) == contents["t_mon_tramp"]
    s = [x for x in AM.site_list(names) if x["id"] == "load_monicons.entry_bracket"][0]
    assert (s["va"], s["orig"], s["new"]) == (0x472230, bytes.fromhex(ENTRIES[s["id"]][2]),
                                              sites[s["id"]]["new_bytes"])
    assert not [x for x in AM.site_list(names) if x["id"] == "monument.load_monicons"]


def test_assemble_combat_emits_the_shipped_entry(doc):
    _sites, _sym, contents = doc
    with contextlib.redirect_stdout(io.StringIO()):
        import assemble_combat as ACB
    off, b = ACB.OUT["t_cmb_tramp"]
    assert (ACB.PCAVE2 + off, b) == contents["t_cmb_tramp"]
    assert ACB.ENTRY_SITE[:4] == ("BattleWin_init.entry_bracket", "BattleWin_init", 0x4219E0,
                                  bytes.fromhex(ENTRIES["BattleWin_init.entry_bracket"][2]))
    assert "system_init.battlewin_init" not in [s[0] for s in ACB.SITES]
    # t_cmb_init's call goes to the trampoline (raw keystone bytes in this bake)
    hva, hb = contents["t_cmb_init"]
    assert ACB.OUT["t_cmb_init"][1] == hb
