r"""uimod.dll's Thinker half EXECUTED against the official thinker.dll: since its offsets come from the generated
thinker_pin.h, it must still check, copy and write exactly what the hand-pinned code did -- in every state.

thinker_pin_trace.py compiles each half (thinkeraivis.cpp with a recording wrapper around BytesAtT; thinkertext.cpp
unchanged) into a harness exe and runs its installs on the pinned official DLL in each gate state (on, no Thinker, off the
pin, another build's PE stamp or SizeOfImage, the sync diagnostics off, the filter's engine half absent) and once per
poison (every byte the install reads, its top bit flipped; every in-image pointer it reads, moved out of the image; every engine
host's opcode swapped and rel32 moved). Every compare, copy, allocation and
protection change, every byte check and its answer, the detour slots at each write, the globals, the trampolines
(their heads still the DLL's bytes), the text rows' run-time lookup and every image byte no recorded write explains
are traced. The golden is recorded from the fixture's ref: for 5.5 and 5.6 the last commit whose sources held the
offsets as hand-copied literals (an independent copy); for a pin born from the re-pin resolver (5.6.1 on) the reviewed
pin commit itself, so there the golden holds later edits to that commit and the SHIFT / COMPLEMENT / mutation runs
carry the proof. The harness compiles the halves with uimod.vcxproj's own preprocessor definitions.

The SHIFT test: the DLL's contents are moved 0x40 bytes higher in the harness (relocated pointers moved with them)
and the halves are compiled against a header whose every offset is + 0x40; every gate state's trace must be the
golden with every offset + 0x40. An absolute offset the C++ holds itself, however it is spelled, stays where it was
-- seen when it reaches what the harness records (a compare, copy, global, slot, write, or the text half's run-time
row lookup and Pop-line renumbering); a delta from a header name moves with the DLL and is the static guard's
(test_thinker_pin_header.py). The COMPLEMENT run: every byte outside the reads the harness knows is inverted, and the
trace must not change -- so no read the recorder misses (a direct load) decides anything during the install. The mutations below are the wiring audit's (rounds 1 and 2, 2026-11-28): each changes what the
game would see, and each must change a trace.

What this does not run: anything after the install. From the built uimod.dll, test_artillery_101 executes the
pre-attack / at_war / has_pact stubs, test_artillery_101_exec the counter-battery wrapper and the hasty ask,
test_netsync_exec the sync wrappers and test_thinker_text_exec the text install. NOT executed by any test (a known
gap, older than the wiring): HookThinkerOrderVeh and WrapArtyFightT, and the text half's run-time placement (Place /
RenumberPop / the version label).

Cost: one compile per half per distinct source set (~4 s each, shared by the xdist workers of one run) and 552
harness runs per full trace set (~20 s, eight at a time). A mutation is one source set; it builds only the half it can
reach and stops at the first run that differs (most at a gate state, ~4 s in all; a few only at a poison). The tests
are independent and split across workers.
"""
from __future__ import annotations

import difflib
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "scripts"))
import cpp_harness  # noqa: E402
import thinker_overlap as T  # noqa: E402
import thinker_pin_trace as P  # noqa: E402
import thinker_pin_truth as PT  # noqa: E402


def _skip(msg: str) -> None:
    if os.environ.get("LONGEVITY_REQUIRE_E2E"):
        pytest.fail(msg + " -- LONGEVITY_REQUIRE_E2E is set, so this is a failure, not a skip.")
    pytest.skip(msg)


@pytest.fixture(scope="module")
def toolchain() -> None:
    if not cpp_harness.have_toolchain():
        _skip("Visual Studio x86 toolchain not available")


@pytest.fixture(scope="module")
def dll(need_local) -> Path:
    return need_local(T.pinned_thinker_dll(), "the pinned Thinker release (refs/thinker-release, or SMACX_THINKER_DLL)")


@pytest.fixture(scope="module")
def hand() -> dict:
    return PT.load_fixture()["builds"][P.PIN]


@pytest.fixture(scope="module")
def golden(hand) -> dict:
    head, g = P.parse_golden(P.GOLDEN.read_text(encoding="utf-8"))
    assert head.startswith("# GENERATED") and hand["ref"] in head
    return g


def _poisons(golden: dict) -> dict[str, list[str]]:
    return {h: [s.split()[1] for (hh, s) in golden if hh == h and s.startswith("poison ")] for h in P.HALVES}


def _traces(sources: dict, dll: Path, hand: dict, golden: dict) -> dict:
    return P.comparable(P.traces(sources, dll, hand["table"], _poisons(golden)))


def _report(golden: dict, got: dict) -> str:
    bad = [k for k in golden if golden[k] != got.get(k)] + [k for k in got if k not in golden]
    out = [f"{len(bad)} of {len(golden)} runs differ: {bad[:8]}"]
    for k in bad:
        if not k[1].startswith("poison ") and k in got and k in golden:
            out.append("".join(list(difflib.unified_diff(golden[k].splitlines(True), got[k].splitlines(True),
                                                         f"golden {k}", f"this build {k}"))[:40]))
            break
    return "\n".join(out)


def test_the_wired_halves_do_exactly_what_the_hand_pinned_halves_did(toolchain, dll, hand, golden):
    """For a pin born from the resolver (5.6.1 on) this is a snapshot: the golden was recorded from the same generated
    header the working tree compiles, so it shows the C++ still does what was reviewed and not that an offset is
    right."""
    got = _traces(P.tree_sources(), dll, hand, golden)
    assert got == golden, _report(golden, got)


def test_the_golden_is_the_pins_reviewed_commit(toolchain, dll, hand, golden):
    """The golden is what the fixture's ref gives, not a recording of the working tree. For a hand-found pin (5.5,
    5.6) that ref held the offsets as hand-copied literals, an independent copy; for a pin born from the resolver
    (5.6.1 on) it is the reviewed pin commit itself, which already reads thinker_pin.h."""
    if subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", f"{hand['ref']}:{P.SRC}/thinkeraivis.cpp"],
                      capture_output=True).returncode:
        _skip(f"git history without {hand['ref']} (an exported tree)")
    src = P.ref_sources(hand["ref"])
    wired = '#include "thinker_pin.h"' in src["thinkeraivis.cpp"]
    assert wired is (P.PIN not in PT.HAND_PINNED), "a hand-found pin's ref holds literals; a resolver-born pin's the header"
    got = _traces(src, dll, hand, golden)
    assert got == golden, _report(golden, got)


def test_the_traces_see_every_state_every_check_and_every_write(golden):
    """What the comparison stands on (the golden alone: no compiler, no DLL)."""
    on = golden[("aivis", "on")].splitlines()
    # fix 1 is never installed under Thinker; fixes 2 and 3 are on the pin (owner 2026-12-23, PR 18's design)
    assert "GROUPS 0 1 1 1" in on and "THINKERHALF installed" in on
    # fix 4's eight witnesses, the reveal line's three, (5.6.2) the route-finder's three occupancy sites, and fixes 2
    # and 3's seven (the scan call's argument, its sign test, the owner and firer slots; the nerve site and its join)
    assert sum(ln.startswith("BYTESAT ") and ln.endswith("-> 1") for ln in on) == 21
    tramps = [ln for ln in on if ln.startswith("TRAMP ")]
    assert len(tramps) == 11 and all(" intact, then E9 -> T+" in ln for ln in tramps)
    assert all(t.count("untraced=0") == 1 for k, t in golden.items() if not k[1].startswith("poison "))
    for half in P.HALVES:
        for state in ("nothinker", "offpin", "stamp", "size"):     # nothing of ours touches thinker.dll there
            assert not any(ln.startswith(("CPY T+", "VPROT T+")) for ln in golden[(half, state)].splitlines()), (half, state)
    assert "WILL before 1" in golden[("text", "on")] and "WILL after 1" in golden[("text", "on")]
    assert "GVEHS 0" in on, "g_vehs is the unit array the engine half hands over"
    table = PT.load_fixture()["builds"][P.PIN]["table"]
    # nothing of ours inside Thinker's action_destroy but the sync lines' entry detour and fixes 2 and 3's two calls
    # with fix 2's four witnesses (owner 2026-12-23; 2026-12-05: no refusal at the combat call): in every gate state the
    # EXECUTED install compares, copies, protects and writes no other byte between the seven it detours and
    # action_arty's first patched call -- whatever the code that would do so is called
    lo, hi = table["aivis.kThinkerDestroy"], min(table["aivis.kArtySpCall"], table["aivis.kArtyNetCall"])
    assert lo < hi < lo + 0x1000 and f"CMP T+{lo:X} n=7 " in golden[("aivis", "on")]
    calls = (table["aivis.kBombDefendCall"], table["aivis.kDuelCall"])          # each call, and its rel32 re-aimed
    ours = {lo + 7} | {c + d for c in calls for d in (0, 1)} | {
        w["rva"] for w in table["aivis.BytesAtT"] if lo < w["rva"] < hi}
    assert len(ours) == 9 and all(lo < o < hi for o in ours)
    for k, t in golden.items():
        if not k[1].startswith("poison "):
            inside = {int(m, 16) for m in re.findall(r"T\+([0-9A-F]+)", t)} & set(range(lo + 1, hi))
            assert inside <= ours, (k, sorted(hex(o) for o in inside - ours))     # (+7: the trampoline's jump back)
    # every poison a check must notice is noticed: its trace is not the unpoisoned one plus its own POISON line
    for half in P.HALVES:
        lines = golden[(half, "on")].splitlines(True)
        runs = {k[1].split()[1]: v for k, v in golden.items() if k[0] == half and k[1].startswith("poison ")}
        must = P.must_notice(golden[(half, "on")], half, table)
        assert must and must <= set(runs), half
        same = [q for q in must if runs[q] == hashlib.sha256((lines[0] + f"POISON {q}\n" + "".join(lines[1:])).encode()).hexdigest()[:24]]
        assert not same, f"{half}: poisons no check notices: {sorted(same)[:10]}"


def test_the_attack_flags_detour_is_on_the_pin_only(golden):
    """The single-player attack flags (owner 2026-12-24): on the pin, mod_enemy_veh is entry-detoured after both engine
    calls are checked to land on it, and the line says so; in every state off the pin nothing is written there,
    g_enemyVehTramp stays null and (Thinker loaded) the line says the flags are not set."""
    table = PT.load_fixture()["builds"][P.PIN]["table"]
    fn, n = table["aivis.kModEnemyVeh"], table["aivis.kModEnemyVehDetourLen"]
    on = golden[("aivis", "on")]
    assert any(ln.startswith("TRAMP ") and ln.endswith(f" head T+{fn:X} n={n} intact, then E9 -> T+{fn + n:X}")
               for ln in on.splitlines())
    assert "mod_enemy_veh's attack flags: set in single player too" in on
    assert "GLOBAL g_enemyVehTramp = null" not in on
    for state in ("nothinker", "offpin", "stamp", "size"):
        t = golden[("aivis", state)]
        assert f"T+{fn:X}" not in t and "GLOBAL g_enemyVehTramp = null" in t, state
        assert ("attack flags: NOT set in single player" in t) is (state != "nothinker"), state
        assert "attack flags: set in single player too" not in t, state


def _rebased(dll: Path, base: int, dest: Path) -> Path:
    import pefile
    pe = pefile.PE(str(dll))
    pe.relocate_image(base)
    pe.OPTIONAL_HEADER.ImageBase = base
    pe.OPTIONAL_HEADER.DllCharacteristics &= ~0x40           # no ASLR: it loads at that base
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(pe.write())
    return dest


@pytest.mark.parametrize("base", [0x6EA00000, 0x6F310000, 0x6F6E0000])
def test_the_traces_do_not_depend_on_where_thinker_dll_loads(toolchain, dll, hand, golden, base, tmp_path):
    """Wiring audit round 3: a poisoned pointer read as a rel32 once named an engine address that moved with the load
    base (0x6EA00000 was one such base). Every run, at other bases, must give the golden's trace.
    0x6F6E0000 (2026-12-05): the official DLL is ASLR-enabled, and at this base the INVERTED third byte of every
    relocated in-image pointer (the twelve resynch call operands, the two ZOC immediates, the nine text call operands)
    landed back inside the image -- 23 poison runs differed from the golden, on the 5.6 pin as on this one; in a full
    run four of them once did when Windows moved the DLL mid-run. The poison now flips the byte's top bit, which leaves
    a pointer on the same side of the image's bounds at any base."""
    moved = _rebased(dll, base, tmp_path / "thinker.dll")
    for half in P.HALVES:                                    # it really loaded there (not somewhere the OS chose)
        raw = subprocess.run(P._args(half, P.build(P.tree_sources(), half), moved, hand["table"], "on", ()),
                             capture_output=True, text=True, timeout=60).stdout
        t_lo = next(ln for ln in raw.splitlines() if ln.startswith("T_LO="))
        assert int(t_lo.split("=")[1], 16) == base, f"{half}: {t_lo}, not 0x{base:X}"
    got = P.comparable(P.traces(P.tree_sources(), moved, hand["table"], _poisons(golden)))
    assert got == golden, _report(golden, got)


def _shifted(sources: dict, dll: Path, hand: dict) -> dict:
    import json
    import thinker_pin_header as H
    doc = json.loads(H.table_path().read_text(encoding="utf-8"))
    src = P.shifted_sources(sources, doc, P.SHIFT)
    table = P.shift_table(hand["table"], P.SHIFT)
    out = {}
    for half in P.HALVES:
        exe = P.build(src, half)
        for mode in P.MODES[half]:
            out[(half, mode)] = P.run(exe, dll, table, mode, (), half, shift=P.SHIFT)
    return out


def _shift_report(golden: dict, got: dict) -> str:
    bad = [k for k in got if got[k] != P.shifted_golden(golden[k], P.SHIFT)]
    if not bad:
        return ""
    k = bad[0]
    return f"{len(bad)} states differ ({bad}):\n" + "".join(list(difflib.unified_diff(
        P.shifted_golden(golden[k], P.SHIFT).splitlines(True), got[k].splitlines(True), "golden + 0x40", "shifted"))[:40])


def test_every_offset_moves_with_the_dll(toolchain, dll, hand, golden):
    """The SHIFT test: the halves compiled against a header with every offset + 0x40, on the DLL moved 0x40 higher, do
    in every gate state exactly what the golden says at + 0x40 -- no offset of their own (wiring audit round 5)."""
    rep = _shift_report(golden, _shifted(P.tree_sources(), dll, hand))
    assert not rep, rep


def test_no_byte_outside_the_known_reads_matters(toolchain, dll, hand, golden, tmp_path):
    """The COMPLEMENT run (wiring audit round 6): every byte of thinker.dll the halves are not known to read -- the
    trace's own reads plus the few the C++ reads by design (keep_ranges) -- inverted before the install: the trace
    must not change. A byte the half reads without the recorder seeing it (a direct load, a private check) would."""
    for half in P.HALVES:
        exe = P.build(P.tree_sources(), half)
        got = P.complement_run(exe, dll, hand["table"], half, golden[(half, "on")], tmp_path)
        assert got == golden[(half, "on")], f"{half}:\n" + "".join(list(difflib.unified_diff(
            golden[(half, "on")].splitlines(True), got.splitlines(True), "golden", "complement"))[:40])


#: private bytes read directly, which no recorded compare sees (wiring audit round 6): the COMPLEMENT run must see each
DIRECT = {
    "padding_byte": [("thinkeraivis.cpp", "BytesAtT(kWAskCancel) &&", "BytesAtT(kWAskCancel) && (g_base + kAskCancel)[12] == 0x66 &&")],
    "composed_direct": [("thinkeraivis.cpp", "BytesAtT(kWAskCancel) &&",
                         "BytesAtT(kWAskCancel) && (g_base + (0xDA << 12 | 0x38E))[0] == 0x66 &&")],
}


@pytest.mark.parametrize("name", sorted(DIRECT))
def test_a_direct_read_of_a_private_byte_is_seen(toolchain, dll, hand, golden, tmp_path, name):
    src = P.tree_sources()
    for f, old, new in DIRECT[name]:
        t = src[f].replace("\r\n", "\n")
        assert t.count(old) == 1, (name, old[:60])
        src[f] = t.replace(old, new)
    exe = P.build(src, "aivis")
    plain = P.run(exe, dll, hand["table"], "on", (), "aivis")
    got = P.complement_run(exe, dll, hand["table"], "aivis", golden[("aivis", "on")], tmp_path)
    assert got != golden[("aivis", "on")] or plain != golden[("aivis", "on")], f"{name}: not seen"


#: private ABSOLUTE thinker.dll offsets in spellings a text guard misses (wiring audit round 5): the SHIFT test
#: must see each. (A delta from a header name moves with the DLL by construction: test_thinker_pin_header.py's
#: RELATIVE cases hold those.)
PRIVATE = {
    "composed": [("thinkeraivis.cpp", "        g_tNetRevealResume = g_base + kNetRevealResume;",
                  "        g_tNetRevealResume = g_base + (0xDA << 12 | 0xC0C); (void)kNetRevealResume;")],
    "text_cell": [("thinkertext.cpp", "    memcpy(&p5, b + kPtrWriteRightL5, 4);",
                   "    memcpy(&p5, b + (0x118 << 12 | 0x1C8), 4); (void)kPtrWriteRightL5;")],
}


@pytest.mark.parametrize("name", sorted(PRIVATE))
def test_a_private_offset_does_not_move_with_the_dll(toolchain, dll, hand, golden, name):
    src = P.tree_sources()
    for f, old, new in PRIVATE[name]:
        t = src[f].replace("\r\n", "\n")
        assert t.count(old) == 1, (name, old[:60])
        src[f] = t.replace(old, new)
    assert _shift_report(golden, _shifted(src, dll, hand)), f"{name}: the SHIFT test did not see it"


A, TXT, TV = "thinkeraivis.cpp", "thinkertext.cpp", "thinkerversion.h"
MUTATIONS = {
    # ---- round 1: a header value used wrongly
    "orderveh_len": [(A, "DetourEntryN(g_base + kOrderVeh, kOrderVehLen, &HookThinkerOrderVeh)",
                      "DetourEntryN(g_base + kOrderVeh, kAskSiteLen, &HookThinkerOrderVeh)")],
    "reveal_len": [(A, "rv = WriteCode(g_base + kNetRevealSite, patch, kNetRevealSiteLen);",
                    "rv = WriteCode(g_base + kNetRevealSite, patch, sizeof patch);")],
    "shadow_ask_resume": [(A, "    if (chk4) {\n        g_tAskResume = g_base + kAskResume;",
                           "    const uint32_t kAskResume = kAskSite + kModZocAnyLen;\n    if (chk4) {\n"
                           "        g_tAskResume = g_base + kAskResume;")],
    "macro_in_thinkerversion_h": [(TV, "bool ThinkerOnPin();\n", "bool ThinkerOnPin();\n#define kAskResume 0xDA526\n")],
    # (the ask site's witness checked by another group -- the reveal line's -- instead of the one that writes there)
    "move_ask_witness": [(A, "                      BytesAtT(kWAskSite) && BytesAtT(kWAskJne) &&",
                          "                      BytesAtT(kWAskJne) &&"),
                         (A, "BytesAtT(kWBf2AtkIdStore) && BytesAtT(kWNetRevealOldVis) && BytesAtT(kWNetRevealStore);",
                          "BytesAtT(kWBf2AtkIdStore) && BytesAtT(kWNetRevealOldVis) && BytesAtT(kWNetRevealStore) && "
                          "BytesAtT(kWAskSite);")],
    "drop_ask_witness": [(A, "                      BytesAtT(kWAskSite) && BytesAtT(kWAskJne) &&",
                          "                      (void(kWAskSite), true) && BytesAtT(kWAskJne) &&")],
    # (R4: the duel's tables compared with thinker.dll's at install -- one compare dropped, or shortened)
    "fight_table_unchecked": [(A, "memcmp(g_base + kFightOffsetYAt, kTableOffsetY, sizeof kTableOffsetY) == 0;",
                               "(void(kFightOffsetYAt), true);")],
    "scan_table_short": [(A, "memcmp(g_base + kTableOffsetXAt, kTableOffsetX, sizeof kTableOffsetX) == 0",
                          "memcmp(g_base + kTableOffsetXAt, kTableOffsetX, sizeof kTableOffsetX / 2) == 0")],
    "stub_witness_short": [(A, "memcmp(g_base + st.witness, st.bytes, st.n)", "memcmp(g_base + st.witness, st.bytes, st.n / 2)")],
    # ---- round 2: gates, checks and writes the first trace could not see
    "netsync_gate": [(A, "void InstallThinkerNetSync()\n{\n    uintptr_t lo, hi;\n",
                      "void InstallThinkerNetSync()\n{\n    uintptr_t lo, hi;\n    auto NetSyncOn = [] { return true; };\n")],
    "pin_dropped": [(A, "    if (!ThinkerOnPin()) {                                     // reduced mode",
                     "    if (false && !ThinkerOnPin()) {                                     // reduced mode"),
                    (A, "    if (nt->FileHeader.TimeDateStamp != kStamp || nt->OptionalHeader.SizeOfImage != kSizeOfImage) {\n        Log(",
                     "    if (false && (nt->FileHeader.TimeDateStamp != kStamp || nt->OptionalHeader.SizeOfImage != kSizeOfImage)) {\n        Log(")],
    "tramp_head_byte": [(A, "    memcpy(tramp, fn, n);\n    tramp[n] = 0xE9;\n    const int32_t back = static_cast<int32_t>((fn + n) - (tramp + n + 5));\n"
                            "    memcpy(tramp + n + 1, &back, 4);\n    FlushInstructionCache(GetCurrentProcess(), tramp, n + 5);\n    BYTE patch[16];",
                         "    memcpy(tramp, fn, n);\n    tramp[0] = 0x90;\n    tramp[n] = 0xE9;\n    const int32_t back = static_cast<int32_t>((fn + n) - (tramp + n + 5));\n"
                         "    memcpy(tramp + n + 1, &back, 4);\n    FlushInstructionCache(GetCurrentProcess(), tramp, n + 5);\n    BYTE patch[16];")],
    "tramp_noexec": [(A, "    BYTE* tramp = static_cast<BYTE*>(VirtualAlloc(nullptr, 32, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE));\n    if (!tramp) return nullptr;",
                      "    BYTE* tramp = static_cast<BYTE*>(VirtualAlloc(nullptr, 32, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE));\n    if (!tramp) return nullptr;")],
    "no_reprotect": [(A, "    memcpy(p, bytes, n);\n    VirtualProtect(p, n, old, &old);\n    FlushInstructionCache",
                      "    memcpy(p, bytes, n);\n    VirtualProtect(p, n, PAGE_EXECUTE_READWRITE, &old);\n    FlushInstructionCache")],
    "bytesat_noop": [(A, "        if (p[i] != static_cast<BYTE>(hi * 16 + lo)) return false;\n", "        (void)p;\n")],
    "resynch_no_ff15": [(A, "rs = rs && g_base[site] == 0xFF && g_base[site + 1] == 0x15 && abs ==", "rs = rs && abs ==")],
    "upkeep_any_opcode": [(A, "TransfersTo(At(kVA_EngineFactionUpkeep), 0xE9,", "TransfersTo(At(kVA_EngineFactionUpkeep), *At(kVA_EngineFactionUpkeep),")],
    "transfers_no_opcode": [(A, "    if (site[0] != opcode) return false;\n", "    (void)opcode;\n")],
    "zoc_imm_unchecked": [(A, "if (memcmp(a, kZocAnyHead, sizeof kZocAnyHead) != 0 || immA < lo || immA >= hi) return false;",
                           "if (memcmp(a, kZocAnyHead, sizeof kZocAnyHead) != 0) return false;")],
    "slot_after_jump": [(A, "    *slot = tramp;\n    BYTE patch[16];\n    memset(patch, 0x90, sizeof patch);\n    patch[0] = 0xE9;\n"
                            "    const int32_t fwd = static_cast<int32_t>(static_cast<BYTE*>(hook) - (fn + 5));\n    memcpy(patch + 1, &fwd, 4);\n"
                            "    return WriteCode(fn, patch, n);",
                         "    BYTE patch[16];\n    memset(patch, 0x90, sizeof patch);\n    patch[0] = 0xE9;\n"
                         "    const int32_t fwd = static_cast<int32_t>(static_cast<BYTE*>(hook) - (fn + 5));\n    memcpy(patch + 1, &fwd, 4);\n"
                         "    const bool w = WriteCode(fn, patch, n);\n    *slot = tramp;\n    return w;")],
    "text_swap": [(TXT, "const bool ok3 = WriteData(g_base + kPtrWriteL3, &w3, 4);", "const bool ok3 = WriteData(g_base + kPtrWriteL3, &w5, 4);"),
                  (TXT, "const bool ok5 = WriteData(g_base + kPtrWriteRightL5, &w5, 4);", "const bool ok5 = WriteData(g_base + kPtrWriteRightL5, &w3, 4);")],
    "text_popref_unchecked": [(TXT, "g_popFmtOk = memcmp(g_base + kLabelPopSizeRef, ref, sizeof ref) == 0;",
                               "g_popFmtOk = true; (void)kLabelPopSizeRef;")],
    # ---- round 3: weakenings only a poison outside the official build's values reaches
    "zoc_lower_bound_dropped": [(A, "if (memcmp(s, kZocSeaHead, sizeof kZocSeaHead) != 0 || immS < lo || immS >= hi) return false;",
                                 "if (memcmp(s, kZocSeaHead, sizeof kZocSeaHead) != 0 || immS >= hi) return false;")],
    "engine_target_ignored": [(A, "    if (site[0] != opcode) return false;\n    int32_t rel; memcpy(&rel, site + 1, 4);\n    return site + 5 + rel == target;",
                               "    if (site[0] != opcode) return false;\n    int32_t rel; memcpy(&rel, site + 1, 4);\n"
                               "    return (site + 5 + rel == target) || (reinterpret_cast<uintptr_t>(site) >= 0x400000 && "
                               "reinterpret_cast<uintptr_t>(site) < 0x600000);")],
    "sizeofimage_unchecked": [(TXT, "if (*stamp != kStamp || *size != kSizeOfImage) return TextGate::OtherBuild;",
                               "if (*stamp != kStamp) return TextGate::OtherBuild;")],
    "g_vehs_off_by_one": [(A, "    g_vehs = ModernCtlVehs();", "    g_vehs = ModernCtlVehs() + kVehSize;")],
    # ---- round 5: only the shipped preprocessor definitions reach it
    "usrdll_cancel": [(A, "        g_tAskCancel = g_base + kAskCancel;",
                       "        g_tAskCancel = g_base + kAskCancel;\n#ifdef _USRDLL\n        g_tAskCancel = g_base + kAskResume;\n#endif")],
}


@pytest.mark.parametrize("name", sorted(MUTATIONS))
def test_a_changed_check_or_write_changes_a_trace(toolchain, dll, hand, golden, name):
    src = P.tree_sources()
    for f, old, new in MUTATIONS[name]:
        t = src[f].replace("\r\n", "\n")
        assert t.count(old) == 1, (name, old[:60])
        src[f] = t.replace(old, new)
    # a half is reached by its own .cpp or by any header; the other half's exe would be the unmutated one
    cpps = set(P.HALVES.values())
    halves = [h for h, cpp in P.HALVES.items() if any(f == cpp or f not in cpps for f, _old, _new in MUTATIONS[name])]
    assert P.first_difference(src, dll, hand["table"], golden, halves), f"{name}: no trace changed"


def test_a_short_offset_table_does_not_compile(toolchain):
    """uimod's offset tables cut to 288 entries -- shorter than the scan's largest count, TableRange[MaxTableRange] =
    289 -- fail to compile (the static_assert beside the table asserts, review 2026-12-23). The install's runtime
    check against thinker.dll's own TableRange stays; a cut uimod table never reaches it."""
    import re as _re
    src = P.tree_sources()
    h = src["thinker_pin.h"].replace("\r\n", "\n")
    for name in ("kTableOffsetX", "kTableOffsetY"):
        m = _re.search(rf"constexpr int {name}\[289\] = \{{ ([^}}]*) \}};", h)
        assert m, name
        vals = m.group(1).split(", ")
        h = h.replace(m.group(0), f"constexpr int {name}[288] = {{ {', '.join(vals[:288])} }};")
    src["thinker_pin.h"] = h
    with pytest.raises(RuntimeError, match="the scan's largest count fits the offset tables"):
        P.build(src, "aivis")


def test_a_range_count_too_big_for_uimods_tables_stops_the_duel_before_the_compares(toolchain, dll, hand):
    """The install's runtime fit check, executed (round-4 review L-d): thinker.dll's own TableRange[MaxTableRange]
    poisoned from 289 to 417 (its low byte's top bit) no longer fits uimod's 289-entry arrays, so `fits` refuses the
    duel group before any table is compared -- no CMP of the offset tables runs. (memcmp of TableRange would refuse
    it too, after comparing TableOffsetX: the missing compares are the guard's own doing.)"""
    t = hand["table"]
    at = t["aivis.kTableRangeAt"] + 4 * t["aivis.kMaxTableRange"]
    exe = P.build(P.tree_sources(), "aivis")
    out = P.run(exe, dll, t, "on", (f"T{at:X}",), "aivis").splitlines()
    assert f"POISON T{at:X}" in out
    assert "GROUPS 0 1 0 1" in out, "the duel group is not installed"
    compares = [ln for ln in out if ln.startswith("CMP T+")]
    for k in ("aivis.kTableOffsetXAt", "aivis.kTableOffsetYAt", "aivis.kFightOffsetXAt", "aivis.kFightOffsetYAt"):
        assert not [ln for ln in compares if ln.startswith(f"CMP T+{t[k]:X} ")], k
    base = P.run(exe, dll, t, "on", (), "aivis").splitlines()
    assert any(ln.startswith(f"CMP T+{t['aivis.kTableOffsetXAt']:X} ") for ln in base), "unpoisoned, the compares run"
