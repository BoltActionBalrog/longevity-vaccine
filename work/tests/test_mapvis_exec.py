r"""mapvis.cpp EXECUTED: the map-visibility diagnostic's entry detours of Win_show / Win_hide / Win_close.

Why the diagnostic exists (owner's scenario-editor run, 2026-11-26): the map stopped redrawing and Save then took the
Windows dialog, which save_game does only when Win_is_visible(the map window) is false -- nothing said when or why it
became false. The detours log each change of the map window's (or a parent's) visible bit with its caller; nothing
else changes.

tests\mapvis_selftest.cpp compiles mapvis.cpp into an exe that loads at 0x400000 and carries the engine's address
range as a section of its own image; the engine's exact entry heads sit at the three entries, each followed by a short
body that does what the engine's does to +0x9C. So the naked stubs and the trampolines run for real: every callee-saved
register and the stack must come back intact, and the log must say exactly what changed.
"""
from __future__ import annotations

import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "tests"))

import cpp_harness  # noqa: E402

SELFTEST = ROOT / "work" / "tests" / "mapvis_selftest.cpp"
SRC = ROOT / "src" / "uimod" / "src"
DYNAMIC_BASE = 0x0040
pytestmark = pytest.mark.skipif(not cpp_harness.have_toolchain(), reason="Visual Studio x86 toolchain not available")


def _fixed_base_copy(exe: Path, dest: Path) -> Path:
    data = bytearray(exe.read_bytes())
    nt = struct.unpack_from("<I", data, 0x3C)[0]
    assert data[nt:nt + 4] == b"PE\0\0" and struct.unpack_from("<I", data, nt + 0x18 + 0x1C)[0] == 0x400000
    off = nt + 0x18 + 0x46
    struct.pack_into("<H", data, off, struct.unpack_from("<H", data, off)[0] & ~DYNAMIC_BASE)
    dest.write_bytes(bytes(data))
    return dest


@pytest.fixture(scope="module")
def exe(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("mapvis")
    return _fixed_base_copy(cpp_harness.build(SELFTEST, "mapvis_selftest_", "/std:c++17"), d / "mapvis_selftest.exe")


@pytest.fixture(scope="module")
def run(exe) -> dict:
    return _run(exe)


def _run(exe, debuglog=True) -> dict:
    env = {**os.environ, "UIMOD_TEST_DEBUGLOG": "1" if debuglog else "0"}
    p = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60, env=env)
    assert p.returncode == 0, f"selftest failed (exit {p.returncode}):\n{p.stdout}{p.stderr}"
    facts, by_mark, mark = {}, {}, "install"
    for line in p.stdout.splitlines():
        if line.startswith("LOG "):
            by_mark.setdefault(mark, []).append(line[4:])
        elif "=" in line:
            k, v = line.split("=", 1)
            if k == "mark":
                mark = v
                by_mark.setdefault(mark, [])
            else:
                facts[k] = int(v, 0) if v[:2] == "0x" or v.isdigit() else v
    assert facts.get("done") == 1, p.stdout
    facts["by_mark"] = by_mark
    return facts


def test_installs_on_all_three_entries(run):
    assert run["base"] == 0x400000
    assert run["show_head_jmp"] == 1 and run["hide_head_jmp"] == 1 and run["close_head_jmp"] == 1
    assert run["by_mark"]["install"] == [
        "[uimod] mapvis: diagnostic: the map window's show / hide / close are logged (Win_show on, Win_hide on, "
        "Win_close on)"]


@pytest.mark.parametrize("call,eax", [("hide_map", 0x4849), ("hide_again", 0x4849), ("show_map", 0x5150),
                                      ("show_again", 0x5), ("hide_other", 0x4849), ("hide_parent", 0x4849),
                                      ("close_root", 0x4343), ("close_hidden_map", 0x4343), ("show_closed", 0x0),
                                      ("close_closed", 0x4343), ("show_under_hidden_parent", 0x5150)])
def test_the_original_runs_with_every_register_and_the_stack_intact(run, call, eax):
    """eax: the body's marker, or -- Win_show's own early exits -- the flags it read (already shown: 5; closed: 0)."""
    assert run[f"{call}.eax"] == eax, "the engine's own code ran and returned"
    assert run[f"{call}.saved"] == 1, "ebx / esi / edi / ebp as the caller left them"
    assert run[f"{call}.esp"] == 0, "the stack balanced (Win_show's RET 4 included)"


def test_the_bits_change_as_the_engine_changes_them(run):
    assert run["flags_after_hide"] == 0x4 and run["flags_after_show"] == 0x5 and run["flags_after_close"] == 0
    assert run["flags_after_show_closed"] == 0, "Win_show of a closed window does nothing (the engine's bit-2 test)"


def _one(run, mark):
    lines = run["by_mark"][mark]
    assert len(lines) == 1, (mark, lines)
    return lines[0]


def test_a_hide_of_the_map_says_who_and_from_where(run):
    line = _one(run, "hide_map")
    assert line.startswith("[uimod] mapvis: the map window 00916000 (depth 0) HIDDEN by Win_hide from 005E8015 -> map "
                           "visible=0; editor off, edit mode 3, console mode 0x3EA, GameHalted=0; above it: "), line
    # the stack's first code address is the selftest's own call (the forwarder's caller), in the exe's code
    first = int(line.split("above it: ")[1].split(" ")[0], 16)
    assert 0x401000 <= first < run["engine_lo"], hex(first)


def test_a_show_is_logged_and_a_no_op_is_not(run):
    assert run["by_mark"]["hide_again"] == [], "Win_hide of a hidden window changes nothing"
    line = _one(run, "show_map")
    assert "the map window 00916000 (depth 0) SHOWN by Win_show from 005E8009" in line and "-> map visible=1;" in line, line
    assert run["by_mark"]["show_again"] == []
    assert run["by_mark"]["hide_other"] == [], "a window outside the map's chain"


def test_a_parent_counts(run):
    p1 = _one(run, "hide_parent")
    assert "a parent of the map window 00917000 (depth 1) HIDDEN by Win_hide from 005E8015" in p1, p1
    assert "-> map visible=0;" in p1
    p2, step = run["by_mark"]["close_root"]
    assert "a parent of the map window 00918000 (depth 2) CLOSED by Win_close (flags 00000005 -> 0, parent link cut) " \
           "from 005E8025" in p2, p2
    # a shown window's close hides it first through its vtable (0x5EB725): logged, marked as the close's own step
    assert "00918000 (depth 2) HIDDEN by Win_hide (Win_close's own hide step) from 005EB728" in step, step


def test_a_closed_map_is_seen_and_a_show_of_it_is_not_taken_for_a_recovery(run):
    """Audit 2026-11-26 (major): a hidden map window that is then CLOSED was not logged (only bit 0 was looked at), and
    a later Win_show of it -- a no-op in the engine, the window is gone until Win_init -- was logged as SHOWN."""
    c = _one(run, "close_hidden_map")
    assert "the map window 00916000 (depth 0) CLOSED by Win_close (flags 00000004 -> 0, parent link cut) from 005E8025" in c, c
    s = _one(run, "show_closed")
    assert "the map window 00916000 (depth 0) Win_show IGNORED (the window is closed: flags 00000000) from 005E8009" in s, s
    assert "-> map visible=0;" in s
    # the close cut the parent link: the chain is the map alone; the ignored show sits beside the close, never over it
    assert run["parent_after_close"] == 0
    assert run["describe2"] == ("00916000 flags 00000000 HIDDEN CLOSED [last: closed (flags 00000004) from 005E8025; then "
                                "show ignored from 005E8009]; editor off, edit mode 3, console mode 0x3EA, GameHalted=0"), \
        run["describe2"]


def test_routine_repeats_are_counted_not_spent(run):
    """Audit 2026-11-26 (major): a lifetime cap of 24 lines could be used up by routine show / hide pairs before the
    editor run. Outside the editor each (what, depth, caller) is logged at its 1st, 2nd, 4th, 8th ... occurrence."""
    many = run["by_mark"]["many"]
    hides = [x for x in many if "HIDDEN by Win_hide from 005E8015" in x]
    shows = [x for x in many if "SHOWN by Win_show from 005E8009" in x]
    # hides: counts 2..201 -> 2, 4, ..., 128; shows: 3..202 (show_under_hidden_parent was the 2nd) -> 4, ..., 128
    assert len(hides) == 7 and len(shows) == 6 and len(many) == 13, many
    assert [int(x.split("(x")[1].split(" ")[0]) for x in hides] == [2, 4, 8, 16, 32, 64, 128]


def test_nothing_to_close_is_not_logged(run):
    assert run["by_mark"]["close_closed"] == []


def test_a_show_under_a_hidden_parent_leaves_the_map_invisible(run):
    line = _one(run, "show_under_hidden_parent")
    assert "the map window 00916000 (depth 0) SHOWN by Win_show from 005E8009 (x2 from this caller) -> map visible=0;" in line


def test_the_editor_budget_falls_back_to_the_rule_and_loses_no_new_caller(run):
    """Audit round 2 (major): after the editor's every-change budget the editor went silent, a new caller and a close
    of the map included, with no notice."""
    b = run["by_mark"]["editor_budget"]
    notice = [x for x in b if "every-change budget is spent" in x]
    assert len(notice) == 1 and b[-1] == notice[0] and len(b) == 236 + 1, len(b)     # 256 - 20 spent before
    (new,) = run["by_mark"]["editor_new_caller"]
    assert "HIDDEN by Win_hide from 005F0005 -> map visible=0; editor on" in new and "(x" not in new, new
    (close,) = run["by_mark"]["editor_close"]
    assert "the map window 00916000 (depth 0) CLOSED by Win_close (flags 00000004 -> 0, parent link cut) from 005E8025 " \
           "(x2 from this caller)" in close, close      # hidden by the new caller's Win_hide just before


def test_every_close_is_logged_after_the_budget(run):
    """Audit round 3 (major): after the editor budget a repeat close from one caller (Win_init's own Win_close) was
    logged only at its 1st, 2nd, 4th ... occurrence."""
    lines = run["by_mark"]["editor_closes"]
    closes = [x for x in lines if "CLOSED by Win_close" in x]
    steps = [x for x in lines if "(Win_close's own hide step) from 005EB728" in x]
    assert [int(x.split("(x")[1].split(" ")[0]) for x in closes] == [3, 4, 5, 6, 7]
    assert len(steps) == 2 and len(lines) == 7, lines        # the hide steps follow the rule (the 1st was in parent_close): 2nd, 4th


def test_a_closed_map_names_its_closer_not_the_close_s_own_hide(run):
    """Audit round 4 (major): Win_close hides a shown window through its vtable (0x5EB725 -> 0x5EB728) after our close
    hook ran, and that nested hide overwrote the record: [last:] named Win_close's own call, never the closer."""
    d = run["describe_closes"]
    assert d.startswith("00916000 flags 00000000 HIDDEN CLOSED [last: closed (flags 00000005) from 005E8025 x7, in the "
                        "editor]"), d
    assert "005EB728" not in d
    assert run["describe_closed"].startswith("00916000 flags 00000000 HIDDEN CLOSED [last: closed (flags 00000004) from "
                                             "005E8025 x2, in the editor]; editor on"), run["describe_closed"]


def test_a_parent_close_names_the_parent_and_its_closer(run):
    """Audit round 5 (minor): a parent's close closes the map from its child loop (0x5EB884 -> 0x5EB889); the map's
    record named that loop, and the clear-above step then deleted the parent's record (the real closer)."""
    d = run["describe_parent_close"]
    assert d.startswith("00916000 flags 00000000 HIDDEN CLOSED [last: closed (flags 00000005) with its parent 00917000 "
                        "(closed from 005E8025)]"), d
    assert "005EB889" not in d


def test_a_parent_record_survives_the_map_close_and_the_re_link(run):
    """Audit round 5 (minor): a close of the map wiped its parent's record, and Win_init links back to the same parent."""
    d = run["describe_relinked"]
    assert " <- 00917000 flags 00000000 HIDDEN CLOSED [last: closed (flags 00000005) from 005E8025] <- " in d, d


def test_a_depth_re_linked_to_another_window_starts_afresh(run):
    d = run["describe_other_parent"]
    assert " <- 00919000 flags 00000004 HIDDEN; editor off" in d, d      # kOther (hidden earlier): no record of the old parent's


def test_win_close_hides_through_its_vtable_at_the_measured_place(bak_path):
    import pefile
    img = pefile.PE(str(bak_path), fast_load=True).get_memory_mapped_image()
    # the map window's own vtable (the Console ctor stores 0x66EC18): +8 is Win_hide itself
    assert struct.unpack_from("<I", img, 0x66EC18 + 8 - 0x400000)[0] == 0x5EDCD0
    # the child loop's Win_close call returns where the module expects
    assert img[0x5EB884 - 0x400000] == 0xE8
    assert 0x5EB884 + 5 + struct.unpack_from("<i", img, 0x5EB885 - 0x400000)[0] == 0x5EB640
    assert "constexpr uint32_t  kVA_CloseChildRet = 0x5EB889;" in (SRC / "mapvis.cpp").read_text(encoding="utf-8")
    assert img[0x5EB721 - 0x400000:0x5EB728 - 0x400000] == bytes.fromhex("8B16 8BCE FF5208".replace(" ", ""))
    src = (SRC / "mapvis.cpp").read_text(encoding="utf-8")
    assert "constexpr uint32_t  kVA_CloseHideRet = 0x5EB728;" in src


def test_the_last_change_is_kept_even_when_not_logged(run):
    """Audit round 3 (major): the line the diagnosis needs most -- the last change before Save -- could be rate-limited
    away. Each depth keeps its last change, logged or not, and MapVisDescribe (the file-dialog line) prints it."""
    d = run["describe_budget"]
    assert d.startswith("00916000 flags 00000005 [last: shown from 005E8009 x"), d
    n = int(d.split(" x", 1)[1].split(",")[0].split("]")[0])
    assert n & (n - 1) and n > 300, "the last show was past the budget and not a power of two: not logged"
    assert not any(f"(x{n} from this caller)" in x for x in run["by_mark"]["editor_budget"])
    assert ", in the editor]" in d
    assert run["describe_new"].startswith("00916000 flags 00000004 HIDDEN [last: hidden from 005F0005, in the editor]")


def test_the_key_table_holds_one_key_per_line():
    src = (SRC / "mapvis.cpp").read_text(encoding="utf-8")
    assert "constexpr int kEditorLines = 256, kMaxLines = 512, kKeys = kMaxLines;" in src
    assert 'static_assert(kKeys >= kMaxLines' in src


def test_the_hard_cap_and_its_notice(run):
    lines = [x for m, xs in run["by_mark"].items() if m != "install" for x in xs if x.startswith("[uimod] mapvis: the map window")
             or x.startswith("[uimod] mapvis: a parent")]
    assert len(lines) == 512, len(lines)
    cap = run["by_mark"]["cap"]
    assert cap[-1] == "[uimod] mapvis: line cap reached -> no more mapvis lines this run"
    news = [x.split(" from ")[1].split(" ")[0] for x in cap[:-1]]
    assert news == [f"{0x5F0005 + 16 * i:08X}" for i in range(1, len(news) + 1)], "each new caller logged, in order"
    assert sum("line cap reached" in x for m in run["by_mark"].values() for x in m) == 1
    assert run["by_mark"]["where"] == []


def test_in_the_editor_every_change_is_logged(run):
    ed = run["by_mark"]["editor"]
    assert len(ed) == 20 and all("editor on" in x for x in ed), ed


def test_an_address_outside_the_exe_names_its_module(run):
    """Audit 2026-11-26 (major): under Thinker 5.6 the map is shown and hidden from thinker.dll, which ASLR moves."""
    assert run["where_sleep"].lower().startswith("kernel32.dll+0x"), run["where_sleep"]
    assert run["where_exe"] == "005E8015"


def test_describe_the_chain(run):
    assert run["describe0.visible"] == 1
    assert run["describe0"] == ("00916000 flags 00000005 <- 00917000 flags 00000005 <- 00918000 flags 00000005; "
                                "editor off, edit mode 3, console mode 0x3EA, GameHalted=0")
    assert run["describe1.visible"] == 0
    assert run["describe1"].startswith("00916000 flags 00000004 HIDDEN [last: hidden from 005E8015] <- 00917000 flags 00000005")


def test_the_selftest_runs_the_engines_own_win_show_prefix(bak_path):
    """The early exits the IGNORED line rests on are the engine's bytes, not a model of them."""
    import pefile
    img = pefile.PE(str(bak_path), fast_load=True).get_memory_mapped_image()
    src = SELFTEST.read_text(encoding="utf-8")
    want = img[0x5ED9D0 - 0x400000:0x5ED9EC - 0x400000]
    assert ", ".join(f"0x{b:02X}" for b in want) in src.replace("\r\n", "\n").replace(",\n                    ", ", ")
    exit_ = img[0x5EDCC4 - 0x400000:0x5EDCCB - 0x400000]
    assert "Put(0x5EDCC4, { " + ", ".join(f"0x{b:02X}" for b in exit_) + " });" in src


def test_the_writers_of_the_bit_are_the_hooked_ones(bak_path):
    """Every store to [reg+0x9C] in the Win code (0x5EB000..0x5F9000): the constructor's zeroing, Win_close's, Win_init's
    bit-1 / bit-2 edits, Win_show's set, Win_hide's clear, and the two self-restoring screen-update helpers in
    0x5F7EC0 -- nothing else there clears bit 0 for good."""
    import pefile
    from capstone import CS_ARCH_X86, CS_MODE_32, Cs
    from capstone import x86
    pe = pefile.PE(str(bak_path), fast_load=True)
    img = pe.get_memory_mapped_image()
    md = Cs(CS_ARCH_X86, CS_MODE_32)
    md.detail = True
    lo, hi = 0x5EB000, 0x5F9000
    stores, off = [], lo
    while off < hi:
        progressed = False
        for i in md.disasm(img[off - 0x400000:hi - 0x400000], off):
            progressed = True
            off = i.address + i.size
            if i.mnemonic in ("mov", "and", "or", "xor", "btr", "bts") and i.operands and \
                    i.operands[0].type == x86.X86_OP_MEM and i.operands[0].mem.disp == 0x9C and i.operands[0].mem.base:
                stores.append(i.address)
        if not progressed:
            off += 1
    # the measured set (2026-11-26); the esp-based stores in 0x5F3xxx are a stack local, not a window
    assert [s for s in stores if s not in (0x5F3BF9, 0x5F3D83)] == [
        0x5EB414, 0x5EBC1A, 0x5EC0AF, 0x5EC0C5, 0x5EC604, 0x5EDA24, 0x5EDDB2, 0x5F7EFA, 0x5F80D5, 0x5F8177, 0x5F834C], \
        [hex(s) for s in stores]
    src = (SRC / "mapvis.cpp").read_text(encoding="utf-8")
    for fn in ("0x5ED9D0", "0x5EDCD0", "0x5EB640", "0x5EB3D0", "0x5F7EC0"):
        assert fn in src


def test_debuglog_off_nothing_is_hooked_and_nothing_written(exe):
    """[UIMod] DebugLog off (a player's build, uimodlog.h): the diagnostic installs no hook and writes no line."""
    off = _run(exe, debuglog=False)
    assert (off["show_head_jmp"], off["hide_head_jmp"], off["close_head_jmp"]) == (0, 0, 0)
    assert all(lines == [] for lines in off["by_mark"].values()), off["by_mark"]
