r"""What uimod.dll's Thinker half DOES to the official thinker.dll, as normalised traces (work\tests\test_thinker_pin_exec.py).

Each half is compiled, unchanged but for a recording wrapper around thinkeraivis.cpp's BytesAtT, into a small x86 exe
(thinker_pin_trace_main.inc / thinker_pin_trace_text.inc + thinker_pin_trace_rec.h) that maps the official DLL and
runs its installs in init.cpp's order. Every memcmp / memcpy / VirtualAlloc / VirtualProtect and every byte check
with its result is printed; then the globals, the detour slots, the trampolines (their heads checked against the
DLL's bytes) and every byte of the image that no recorded write explains. Rel32s become target names, so a trace is
independent of where the DLL, the exe and the trampolines landed.

The installs run in several states:
  * each gate: on, Thinker absent, off the pin, another build's PE stamp, the network-sync diagnostics off, the AI
    filter's engine half absent (aivis), so a gate that stops gating changes a trace;
  * POISONED: for every byte the baseline run reads (and the opcode bytes in front of each rel32 or pointer it
    reads, which the C++ reads directly), one run with that one byte's top bit flipped (not the byte inverted: an
    inverted pointer byte landed inside or outside the image depending on where Windows loaded the ASLR-enabled DLL,
    which made a run's trace depend on the load base); one run per in-image pointer it reads,
    moved below and above the image; and per engine host, its E8 / E9 swapped and its rel32 moved. Every check must notice its own byte, so a check that is dropped, shortened, moved into
    another group or made to accept anything changes that run's trace.
The golden (thinker_pin_trace_v<X.Y>.txt) is recorded from the pinned build's pin commit (the fixture's ref,
thinker_pin_truth.REFS): the current sources must compare, copy and write exactly what that commit's did, in every
state. For 5.5 and 5.6 that commit held the offsets as hand-copied literals, so the golden was an independent copy;
since 5.6.1 a pin is born from the re-pin resolver and its pin commit already reads thinker_pin.h, so the golden
is that commit's recording: it holds later edits to it, and the SHIFT / COMPLEMENT / mutation runs still prove what
they did. Full traces are kept for the gate states; a poisoned run is kept as the SHA-256 of its trace.
The golden's first line names the commit it was recorded from and nothing else about it: whether that commit has
been reviewed is recorded where reviews are (work\thinker-repin\README.md step 6), never in a generated file.

    py work\tests\thinker_pin_trace.py --write     # record the golden from the fixture's ref (needs git)
"""
from __future__ import annotations

import hashlib
import os
import re
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "work" / "scripts"))
sys.path.insert(0, str(HERE))
import cpp_harness  # noqa: E402
import thinker_pin_truth as PT  # noqa: E402
import version as V  # noqa: E402

SRC = "src/uimod/src"
PIN = "v" + V.THINKER_SUPPORTED_VERSION
GOLDEN = HERE / f"thinker_pin_trace_{PIN}.txt"
def _project_defines() -> str:
    """The preprocessor definitions uimod.vcxproj compiles the DLL with (one set for every configuration): the
    harness must see the halves exactly as the shipped DLL is compiled from them."""
    proj = (ROOT / "src" / "uimod" / "uimod.vcxproj").read_text(encoding="utf-8")
    sets = {m for m in re.findall(r"<PreprocessorDefinitions>([^<]*)</PreprocessorDefinitions>", proj)}
    assert len(sets) == 1, f"uimod.vcxproj has {len(sets)} different PreprocessorDefinitions: pick the Release one"
    return " ".join(f"/D{d}" for d in sets.pop().split(";") if d and not d.startswith("%("))


FLAGS = "/std:c++17 " + _project_defines()
HALVES = {"aivis": "thinkeraivis.cpp", "text": "thinkertext.cpp"}
MODES = {"aivis": ("on", "nothinker", "offpin", "stamp", "size", "netsync_off", "core_off"),
         "text": ("on", "nothinker", "offpin", "stamp", "size")}
#: the engine's Thinker jumps / calls the AI harness writes (Thinker's patch_setup does it in game), by hand-table key
ENGINE_TARGETS = ("aivis.kThinkerAirdrop", "aivis.kOrderVeh", "aivis.kModEnemyMove", "aivis.kThinkerDestroy",
                  "aivis.kThinkerFactionUpkeep", "aivis.kThinkerEnemyTurn", "aivis.kThinkerPathFind",
                  "aivis.kThinkerPathMove", "aivis.kThinkerStackFix", "aivis.kThinkerVehSkip", "aivis.kModEnemyVeh")
ENGINE_HOSTS = (0x4CC360, 0x5947C0, 0x579362, 0x4CAA50, 0x527290, 0x5295C0, 0x467695, 0x517B6D, 0x5B8E10, 0x5C1D20,
                0x579703, 0x513F08)
#: what the AI trace names: the half's stubs and wrappers (rel32 targets) and its globals (printed after the install)
# (5.6.1: no scan stub, entry record, nerve gate or counter-battery wrapper, and none of their globals; 5.6.2 brings
# back fix 2's scan stub, fix 3's duel wrapper and nerve gate, on PR 18's design)
FUNCS = ("WrapNonAllyInTile", "WrapStackSearch", "WrapAllowCombat", "StubBombDefendT", "BombDefendT", "WrapDuelFightT",
         "StubNerveGateT",
         "WrapArtyFightT", "StubPreAttackT", "StubHasPactIdxEbx", "StubAtWarEbx",
         "StubAtWarEsi", "HookThinkerOrderVeh", "HookThinkerZocAny", "HookThinkerZocVeh", "HookThinkerZocSea",
         "StubNetRevealT", "OnNetRevealT", "AskHastyT", "AtWarUnit", "HasPactUnitIdx",
         "StubPathFindOcc1T", "StubPathFindOcc2T", "StubPathMoveOccT", "HookThinkerZocPath", "HookThinkerEnemyVeh")
GLOBALS = ("g_base", "g_battleFight", "g_atWar", "g_hasPact", "g_nonAlly", "g_stackSearch", "g_allowCombat",
           "g_orderVehTramp", "g_zocAnyTramp", "g_zocVehTramp", "g_zocSeaTramp", "g_enemyVehTramp",
           "g_tAskResume", "g_tAskCancel", "g_tNetRevealResume", "g_zocPathTrampT",
           "g_tPathFindOcc1Resume", "g_tPathFindOcc1Empty", "g_tPathFindOcc2Resume", "g_tPathFindOcc2Empty",
           "g_tPathMoveOccResume", "g_tPathMoveOccEmpty", "g_thinkerStackFix", "g_thinkerVehSkip", "g_tNerveResume",
           "g_tNerveJoin")
DYNAMIC_BASE = 0x0040


def tree_sources(root: Path = ROOT) -> dict[str, str]:
    d = root / SRC
    out = {p.name: p.read_text(encoding="utf-8") for p in sorted(d.glob("*.h"))}
    for cpp in HALVES.values():
        out[cpp] = (d / cpp).read_text(encoding="utf-8")
    return out


def ref_sources(ref: str) -> dict[str, str]:
    names = subprocess.run(["git", "-C", str(ROOT), "ls-tree", "--name-only", f"{ref}:{SRC}"], check=True,
                           capture_output=True, text=True).stdout.split()
    return {n: PT.git_show(ref, f"{SRC}/{n}") for n in names if n.endswith(".h") or n in HALVES.values()}


def instrument(cpp: str) -> str:
    """thinkeraivis.cpp's BytesAtT, renamed, behind a wrapper that records what it checks and what it answered (it
    reads thinker.dll itself, without memcmp)."""
    cpp = cpp.replace("\r\n", "\n")
    defs = list(re.finditer(r"^bool BytesAtT\((?P<sig>[^)]*)\)[^\n]*\n\{\n", cpp, re.M))
    assert len(defs) == 1, "BytesAtT's definition not found once"
    m = defs[0]
    sig = m.group("sig").strip()
    end = cpp.index("\n}\n", m.end()) + 3
    impl = cpp[m.start():end].replace("bool BytesAtT(", "static bool BytesAtT_rec_impl(", 1)
    if sig == "const Witness& w":
        wrap = ("bool BytesAtT(const Witness& w) { const bool r = BytesAtT_rec_impl(w); rec_bytesat(w.off, w.hex, r); "
                "return r; }\n")
    elif sig == "uint32_t off, const char* hex":
        wrap = ("bool BytesAtT(uint32_t off, const char* hex) { const bool r = BytesAtT_rec_impl(off, hex); "
                "rec_bytesat(off, hex, r); return r; }\n")
    else:
        raise AssertionError(f"BytesAtT's signature: {sig}")
    return cpp[:m.start()] + impl + wrap + cpp[end:]


def build(sources: dict[str, str], half: str = "aivis") -> Path:
    """The harness exe of one half for these sources (shared by the xdist workers of one run: a content-keyed folder)."""
    files = dict(sources)
    cpp = HALVES[half]
    if half == "aivis":
        files[cpp] = instrument(files[cpp])
        names = "\n".join(f'    name("{f}", reinterpret_cast<const void*>(&{f}));' for f in FUNCS)
        globs = "\n".join(f'    glob("{g}", reinterpret_cast<const void*>({g}));' for g in GLOBALS)
        unit = (f'#include "thinker_pin_trace_rec.h"\n#include "src/{cpp}"\n\n'
                "void trace_names(void (*name)(const char*, const void*), void (*glob)(const char*, const void*))\n{\n"
                f"{names}\n{globs}\n}}\n\n#include \"thinker_pin_trace_main.inc\"\n")
        inc = "thinker_pin_trace_main.inc"
    else:
        unit = f'#include "thinker_pin_trace_rec.h"\n#include "src/{cpp}"\n\n#include "thinker_pin_trace_text.inc"\n'
        inc = "thinker_pin_trace_text.inc"
    extra = {"thinker_pin_trace_rec.h": (HERE / "thinker_pin_trace_rec.h").read_text(encoding="utf-8"),
             "thinker_pin_trace_shift.inc": (HERE / "thinker_pin_trace_shift.inc").read_text(encoding="utf-8"),
             inc: (HERE / inc).read_text(encoding="utf-8")}
    h = hashlib.sha256(half.encode())
    for k in sorted(files):
        h.update(f"src/{k}\0{files[k]}\0".encode())
    for k in sorted(extra):
        h.update(f"{k}\0{extra[k]}\0{unit}\0".encode())
    d = Path(tempfile.gettempdir()) / f"smacx-pin-trace-{h.hexdigest()[:20]}"
    with cpp_harness.file_lock(d.with_suffix(".lock")):
        if not (d / "t.cpp").exists():
            (d / "src").mkdir(parents=True, exist_ok=True)
            for k, v in files.items():
                (d / "src" / k).write_text(v, encoding="utf-8", newline="\n")
            for k, v in extra.items():
                (d / k).write_text(v, encoding="utf-8", newline="\n")
            (d / "t.cpp").write_text(unit, encoding="utf-8", newline="\n")   # last: its presence means complete
    built = cpp_harness.build(d / "t.cpp", f"thinker_pin_trace_{half}_", FLAGS)
    exe = built.with_name("t_fixed.exe")
    data = bytearray(built.read_bytes())
    nt = struct.unpack_from("<I", data, 0x3C)[0]
    assert struct.unpack_from("<I", data, nt + 0x18 + 0x1C)[0] == 0x400000, "the exe's ImageBase is 0x400000"
    off = nt + 0x18 + 0x46
    struct.pack_into("<H", data, off, struct.unpack_from("<H", data, off)[0] & ~DYNAMIC_BASE)
    with cpp_harness.file_lock(built.with_name("t_fixed.lock")):   # xdist workers share this build folder
        if not exe.exists() or exe.read_bytes() != bytes(data):
            tmp = exe.with_name(f"t_fixed.{os.getpid()}.tmp")
            tmp.write_bytes(bytes(data))
            os.replace(tmp, exe)
    return exe


def _args(half: str, exe: Path, dll: Path, table: dict, mode: str, poison: tuple[str, ...]) -> list[str]:
    if half == "aivis":
        return [str(exe), str(dll)] + [f"{table[k]:X}" for k in ENGINE_TARGETS] + [mode, *poison]
    return [str(exe), str(dll), mode] + [f"{r['site']:X}" for r in table["text.kSites"]] + ["--", *poison]


def run(exe: Path, dll: Path, table: dict, mode: str = "on", poison: tuple[str, ...] = (), half: str = "aivis",
        shift: int = 0, keep: Path | None = None) -> str:
    env = {k: v for k, v in os.environ.items() if k not in ("PIN_SHIFT", "PIN_COMPLEMENT")}
    if shift:
        env["PIN_SHIFT"] = f"{shift:X}"
    if keep is not None:
        env["PIN_COMPLEMENT"] = str(keep)
    p = subprocess.run(_args(half, exe, dll, table, mode, poison), capture_output=True, text=True, timeout=60, env=env)
    assert p.returncode == 0 and p.stdout.rstrip().endswith("done"), f"harness exit {p.returncode}:\n{p.stdout[-3000:]}"
    return normalise(p.stdout)


def _reads(base_trace: str) -> tuple[set[int], set[int], set[int]]:
    """(bytes compared exactly, bytes of 4-byte values that hold an in-image pointer, the dword offsets of those)."""
    exact, ptr_bytes, ptrs = set(), set(), set()
    for ln in base_trace.splitlines():
        m = re.match(r"CMP T\+([0-9A-F]+) n=(\d+)", ln)
        if m:
            exact.update(range(int(m.group(1), 16), int(m.group(1), 16) + int(m.group(2))))
        m = re.match(r'BYTESAT T\+([0-9A-F]+) "([0-9A-F ]+)"', ln)
        if m:
            exact.update(range(int(m.group(1), 16), int(m.group(1), 16) + len(m.group(2).split())))
        m = re.match(r"CPY S <- T\+([0-9A-F]+) n=4 \(rel->(\S+) \| abs->(\S+)\)", ln)
        if m:
            x = int(m.group(1), 16)
            if m.group(3).startswith("T+"):        # a pointer into the image: range-checked or compared as a whole
                ptr_bytes.update(range(x, x + 4))
                ptrs.add(x)
            else:                                   # a rel32 or an outside value: every byte decides
                exact.update(range(x, x + 4))
    return exact, ptr_bytes, ptrs


#: a recorded compare longer than this (the duel's offset tables: 1,156 bytes each, compared whole) is poisoned at a
#: sample of its bytes -- its first and last dword and every SAMPLE_STRIDE-th byte -- not at each one: a memcmp notices
#: any byte by construction, and one run per byte would add thousands of runs. The COMPLEMENT run still keeps every
#: byte of it (keep_ranges).
LONG_COMPARE, SAMPLE_STRIDE = 64, 97


def _unsampled(base_trace: str) -> set[int]:
    """The bytes of each long recorded compare that are not in its poison sample."""
    out = set()
    for ln in base_trace.splitlines():
        m = re.match(r"CMP T\+([0-9A-F]+) n=(\d+)", ln)
        if m and int(m.group(2)) > LONG_COMPARE:
            o, n = int(m.group(1), 16), int(m.group(2))
            keep = set(range(o, o + 4)) | set(range(o + n - 4, o + n)) | set(range(o, o + n, SAMPLE_STRIDE))
            out |= set(range(o, o + n)) - keep
    return out


def poisons(base_trace: str, half: str, table: dict) -> list[str]:
    """One poison per byte the baseline run reads (and the opcode bytes in front of each 4-byte read, which the C++
    reads directly), each in-image pointer it reads moved below and above the image, and (aivis) each engine host's
    opcode and rel32."""
    exact, ptr_bytes, ptrs = _reads(base_trace)
    offs = (set(exact) - _unsampled(base_trace)) | ptr_bytes
    for ln in base_trace.splitlines():
        m = re.match(r"CPY S <- T\+([0-9A-F]+) n=4", ln)
        if m:
            x = int(m.group(1), 16)
            offs.update((x - 1, x - 2))
    if half == "aivis":
        for s_ in table.get("aivis.kNetResynchCalls", []):
            offs.update((s_, s_ + 1))
    out = [f"T{o:X}" for o in sorted(offs)] + [f"{k}{x:X}" for x in sorted(ptrs) for k in "LH"]
    if half == "aivis":
        out += [f"{k}{h:X}" for h in ENGINE_HOSTS for k in "ER"]
    return out


def must_notice(base_trace: str, half: str, table: dict) -> set[str]:
    """The poisons every check must notice: each byte it compares exactly, each pointer moved out of the image, each
    engine host's opcode and rel32, each resynch call's FF 15. (A pointer's own bytes may move it within the image,
    which a range check accepts; an opcode byte in front of a read is not always one the half reads.)"""
    exact, _ptr_bytes, ptrs = _reads(base_trace)
    out = {f"T{o:X}" for o in set(exact) - _unsampled(base_trace)} | {f"{k}{x:X}" for x in ptrs for k in "LH"}
    if half == "aivis":
        out |= {f"{k}{h:X}" for h in ENGINE_HOSTS for k in "ER"}
        out |= {f"T{o:X}" for s_ in table.get("aivis.kNetResynchCalls", []) for o in (s_, s_ + 1)}
    return out


#: the window ZocPortsLookRight scans zoc_move for its call of zoc_sea (code in thinkeraivis.cpp, not table), plus a
#: call's five bytes
ZOC_MOVE_SCAN = 0xC0 + 5


def keep_ranges(base_trace: str, half: str, table: dict) -> list[tuple[int, int]]:
    """The bytes of thinker.dll a half is KNOWN to read in its unpoisoned run: every compared, checked, copied or
    4-byte-read byte the trace records, the opcode bytes in front of each 4-byte read (read directly), and what the
    C++ reads without the recorder by design -- the resynch calls' FF 15, zoc_move's scan window (aivis), the label
    RenumberPop formats from (text). The COMPLEMENT run inverts everything else."""
    exact, ptr_bytes, _ptrs = _reads(base_trace)
    offs = set(exact) | ptr_bytes
    for ln in base_trace.splitlines():
        m = re.match(r"CPY S <- T\+([0-9A-F]+) n=4", ln)
        if m:
            x = int(m.group(1), 16)
            offs.update((x - 1, x - 2))
        m = re.match(r"CPY A\+[0-9A-F]+ <- T\+([0-9A-F]+) n=(\d+)", ln)
        if m:
            offs.update(range(int(m.group(1), 16), int(m.group(1), 16) + int(m.group(2))))
    if half == "aivis":
        for s_ in table.get("aivis.kNetResynchCalls", []):
            offs.update((s_, s_ + 1))
        z = table["aivis.kModZocMove"]
        offs.update(range(z, z + ZOC_MOVE_SCAN))
    else:
        offs.update(range(table["text.kLabelPopSize"], table["text.kLabelPopSize"] + 256))
    out, start, prev = [], None, None
    for o in sorted(offs):
        if start is None:
            start = prev = o
        elif o == prev + 1:
            prev = o
        else:
            out.append((start, prev + 1))
            start = prev = o
    if start is not None:
        out.append((start, prev + 1))
    return out


def complement_run(exe: Path, dll: Path, table: dict, half: str, base_trace: str, work: Path) -> str:
    keep = work / f"keep_{half}.txt"
    keep.write_text("".join(f"{a:X} {b:X}\n" for a, b in keep_ranges(base_trace, half, table)), encoding="ascii")
    return run(exe, dll, table, "on", (), half, keep=keep)


def without_poison_line(trace: str) -> str:
    return "\n".join(ln for ln in trace.splitlines() if not ln.startswith("POISON ")) + "\n"


def traces(sources: dict[str, str], dll: Path, table: dict, poison_list: dict[str, list[str]] | None = None) -> dict:
    """{(half, state): trace} for every gate state and every poisoned run (poisons from the baseline unless given)."""
    out: dict = {}
    jobs = []
    for half in HALVES:
        exe = build(sources, half)
        base = run(exe, dll, table, "on", (), half)
        out[(half, "on")] = base
        for mode in MODES[half][1:]:
            jobs.append((half, mode, exe, mode, ()))
        for p in (poison_list or {}).get(half) or poisons(base, half, table):
            jobs.append((half, f"poison {p}", exe, "on", (p,)))
    with ThreadPoolExecutor(max_workers=8) as ex:
        res = list(ex.map(lambda j: run(j[2], dll, table, j[3], j[4], j[0]), jobs))
    for j, r in zip(jobs, res):
        out[(j[0], j[1])] = r
    return out


def first_difference(sources: dict[str, str], dll: Path, table: dict, golden: dict, halves=None) -> tuple | None:
    """The first (half, state) of `halves` (default: both) whose run is not the golden's (the golden in comparable()
    form), or None when every one matches. Only the named halves are built. The gate states run first, then the
    golden's poisons in batches, and nothing runs after the batch that holds a difference: for a caller that asks only
    WHETHER a trace changed (a mutation), not what every trace is."""
    def same(half: str, state: str, trace: str) -> bool:
        key = (half, state)
        return comparable({key: trace})[key] == golden.get(key)

    for half in halves or HALVES:
        exe = build(sources, half)
        for mode in MODES[half]:
            if not same(half, mode, run(exe, dll, table, mode, (), half)):
                return half, mode
    for half in halves or HALVES:
        exe = build(sources, half)                                  # (built above: the content-keyed folder)
        todo = [k[1] for k in golden if k[0] == half and k[1].startswith("poison ")]
        with ThreadPoolExecutor(max_workers=8) as ex:
            for i in range(0, len(todo), 32):
                batch = todo[i:i + 32]
                res = ex.map(lambda s: run(exe, dll, table, "on", (s.split()[1],), half), batch)
                for state, trace in zip(batch, list(res)):
                    if not same(half, state, trace):
                        return half, state
    return None


def render(tr: dict, ref: str) -> str:
    lines = [f"# GENERATED by work\\tests\\thinker_pin_trace.py --write from {ref} (the {PIN} pin commit "
             f"thinker_pin_truth.REFS names) on the official thinker.dll {PIN}; do not edit."]
    for (half, state), t in tr.items():
        if state.startswith("poison "):
            continue
        lines += [f"## {half} {state}", t.rstrip("\n")]
    for half in HALVES:
        lines.append(f"## {half} poisoned (one run per byte: sha256 of its trace)")
        lines += [f"{state.split()[1]} {hashlib.sha256(t.encode()).hexdigest()[:24]}"
                  for (h, state), t in tr.items() if h == half and state.startswith("poison ")]
    return "\n".join(lines) + "\n"


def parse_golden(text: str) -> tuple[str, dict]:
    head, _, body = text.partition("\n")
    out: dict = {}
    for block in re.split(r"^## ", body, flags=re.M)[1:]:
        title, _, rest = block.partition("\n")
        half, state = title.split(" ", 1)
        if state.startswith("poisoned"):
            for ln in rest.splitlines():
                if ln.strip():
                    p, h = ln.split()
                    out[(half, f"poison {p}")] = h
        else:
            out[(half, state)] = rest.rstrip("\n") + "\n"
    return head, out


def comparable(tr: dict) -> dict:
    """The form the golden keeps: full traces for the gate states, hashes for the poisoned runs."""
    return {k: (hashlib.sha256(v.encode()).hexdigest()[:24] if k[1].startswith("poison ") else v) for k, v in tr.items()}


# ---- the SHIFT test: every thinker.dll offset in the header + D, the DLL's contents moved D higher ----------------
SHIFT = 0x40


def _not_offsets() -> frozenset:
    import thinker_pin_header as H
    return frozenset(H.NOT_OFFSETS)


H_NOT_OFFSETS = _not_offsets()   # table values that are data, not thinker.dll offsets (the scan's tables and its bound)


def shift_table(table: dict, d: int) -> dict:
    """The flat table (thinker_pin_truth / resolver keys) with every thinker.dll offset + d; lengths, immediate
    offsets, bytes and code shapes unchanged."""
    out = {}
    for k, v in table.items():
        rest = k.split(".", 1)[1] if "." in k else k
        if k.startswith("pin.") or rest.startswith(("len.", "imm.", "Stub", "replay.")) or rest.endswith("DetourLen") \
                or k in H_NOT_OFFSETS:
            out[k] = v
        elif k == "aivis.BytesAtT":
            out[k] = [dict(w, rva=w["rva"] + d) for w in v]
        elif k == "aivis.W":
            out[k] = {n: dict(w, rva=w["rva"] + d) for n, w in v.items()}
        elif k == "text.kSites":
            out[k] = [dict(r, site=r["site"] + d) for r in v]
        elif isinstance(v, int) and not isinstance(v, bool):
            out[k] = v + d
        elif isinstance(v, list) and all(isinstance(x, int) for x in v):
            out[k] = [x + d for x in v]
        else:
            out[k] = v                                  # bytes, register names
    return out


def shifted_sources(sources: dict[str, str], doc: dict, d: int) -> dict[str, str]:
    """The sources with thinker_pin.h regenerated from the resolver table with every offset + d."""
    import thinker_pin_header as H
    t = PT.from_json(doc["table"])
    moved = dict(doc, table=PT.to_json(shift_table(t, d)))
    return dict(sources, **{"thinker_pin.h": H.render(moved, "SHIFTED")})


def shifted_golden(trace: str, d: int) -> str:
    """What the trace must become when every thinker.dll offset (from +0x1000) moves by d."""
    return re.sub(r"T\+([0-9A-F]+)", lambda m: f"T+{int(m.group(1), 16) + (d if int(m.group(1), 16) >= 0x1000 else 0):X}",
                  trace)


def normalise(raw: str) -> str:
    """rel32s and pointers -> names; values that depend on where the harness itself was linked -> `?`."""
    lines = raw.splitlines()
    t_lo = int(next(ln for ln in lines if ln.startswith("T_LO=")).split("=")[1], 16)
    names = {int(a, 16): n for n, a in (ln.split()[1:] for ln in lines if ln.startswith("NAME "))}
    arena = 0x30000000

    def where(a, engine=True):
        if a in names:
            return names[a]
        if t_lo <= a < t_lo + V.THINKER_SUPPORTED_IMAGE_SIZE:
            return f"T+{a - t_lo:X}"
        if arena <= a < arena + 0x10000:
            return f"A+{a - arena:X}"
        if 0x0BAD0000 <= a < 0x0BAE0000:
            return f"EXT{a:08X}"
        if engine and 0x480000 <= a < 0x700000:
            return f"E{a:X}"                           # an engine VA (the harness's array stands over them)
        return "?"

    out = []
    for ln in lines:
        if ln.startswith(("NAME ", "T_LO", "SHIFT ", "COMPLEMENT ")):
            continue
        m = re.match(r"CPY (T\+|A\+)([0-9A-F]+) <- (\S+) n=(\d+) data=((?:[0-9A-F]{2} )*)\s*(slots=\d+)?$", ln)
        if m:
            base = t_lo if m.group(1) == "T+" else arena
            dst = base + int(m.group(2), 16)
            b = bytes.fromhex(m.group(5).replace(" ", ""))
            sl = f" {m.group(6)}" if m.group(6) else ""
            if b[:1] in (b"\xe8", b"\xe9") and len(b) >= 5:
                rel = int.from_bytes(b[1:5], "little", signed=True)
                ln = (f"CPY {m.group(1)}{m.group(2)} <- {m.group(3)} n={m.group(4)} op={b[0]:02X} -> "
                      f"{where((dst + 5 + rel) & 0xFFFFFFFF)} tail={b[5:].hex(' ').upper()}{sl}")
            elif len(b) == 4 and m.group(3) == "S" and m.group(1) == "A+":
                rel = int.from_bytes(b, "little", signed=True)
                ln = f"CPY {m.group(1)}{m.group(2)} <- S n=4 rel -> {where((dst + 4 + rel) & 0xFFFFFFFF)}"
            elif len(b) == 4 and m.group(1) == "T+":
                ln = f"CPY {m.group(1)}{m.group(2)} <- {m.group(3)} n=4 value -> {where(int.from_bytes(b, 'little'))}{sl}"
            elif m.group(3).startswith("T+"):
                # a copy OUT of thinker.dll (a trampoline's head): the DLL's own bytes at that offset, relocated pointers
                # included (they move with the load base); the harness checks the head is still those bytes at the end
                ln = f"CPY {m.group(1)}{m.group(2)} <- {m.group(3)} n={m.group(4)} (the DLL's bytes){sl}"
        m = re.match(r"(CMP \S+ n=\d+ exp=)((?:[0-9A-F]{2} )*)(-> \d)$", ln)
        if m:   # an expected absolute pointer into thinker.dll (thinkertext's label check) moves with the load base
            b = bytes.fromhex(m.group(2).replace(" ", ""))
            toks, i = [], 0
            while i < len(b):
                v = int.from_bytes(b[i:i + 4], "little") if i + 4 <= len(b) else None
                if v is not None and t_lo <= v < t_lo + V.THINKER_SUPPORTED_IMAGE_SIZE:
                    toks.append(f"<T+{v - t_lo:X}>")
                    i += 4
                else:
                    toks.append(f"{b[i]:02X}")
                    i += 1
            ln = f"{m.group(1)}{' '.join(toks)} {m.group(3)}"
        if re.match(r"CPY S <- S n=4 data=", ln):
            continue                                   # rel32 temporaries on the stack
        m = re.match(r"CPY S <- T\+([0-9A-F]+) n=4 data=(.*)$", ln)
        if m:
            v = int.from_bytes(bytes.fromhex(m.group(2).replace(" ", "")), "little")
            # read as a rel32, a target outside the image means nothing (and moves with the load base): `?`
            rel = where((t_lo + int(m.group(1), 16) + 4 + v) & 0xFFFFFFFF, engine=False)
            ln = f"CPY S <- T+{m.group(1)} n=4 (rel->{rel} | abs->{where(v)})"
        m = re.match(r"CPY S <- E([0-9A-F]+) n=4 data=(.*)$", ln)
        if m:                                          # an engine rel32 read back: its target
            v = int.from_bytes(bytes.fromhex(m.group(2).replace(" ", "")), "little", signed=True)
            ln = f"CPY S <- E{m.group(1)} n=4 rel -> {where((int(m.group(1), 16) + 4 + v) & 0xFFFFFFFF)}"
        out.append(ln)
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    import argparse
    import thinker_overlap as T
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    fx = PT.load_fixture()["builds"][PIN]
    tr = traces(ref_sources(fx["ref"]), T.pinned_thinker_dll(), fx["table"])
    text = render(tr, fx["ref"])
    if a.write:
        GOLDEN.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {GOLDEN} ({len(tr)} runs)")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
