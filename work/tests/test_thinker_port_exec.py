r"""thinkerport.cpp EXECUTED: the hooks at the entry of Thinker's own ports, on the official thinker.dll's REAL bytes.

Thinker 5.6.2 runs its own Console_human_turn, Console_veh_turn and MapWin_set_center and calls them directly, so a
hook at or inside the engine's originals never runs (the update prompt's turn start, three HUD fixes, the camera
options and the hover line were all lost that way while their installs logged "on"). The hooks now sit at the entry
of THINKER'S functions. Two halves, tied by one model of what the install writes (`entry_bytes` / `tramp_bytes`):

  * NATIVE (thinkerport_selftest.cpp): thinkerport.cpp itself, compiled with stubs, installs onto the official DLL
    mapped away from its preferred base. Proves what is written in each gate state -- on the pin, off it, a changed
    opening, no Thinker writes, another Thinker function behind the engine's entry, changed slide pointers -- and
    that a refusal writes nothing. The ports' places come from the re-pin table, not from the header under test.
  * UNICORN: the built uimod.dll (its real stubs, PortEnter / PortLeave and the consumers' hook functions, found
    through uimod.pdb) and the official thinker.dll, relocated, with the install's writes applied from the same
    model. Thinker's real port bytes then run: from EVERY direct call site Thinker has, and from the engine's entry
    through its jump. Each hook must run exactly once per call, every register, EFLAGS and the caller's stack must
    reach the port as an unhooked run leaves them, and each consumer's effect is read from memory or from the
    engine calls the port goes on to make (faked, and recorded; each fake pops what the clean exe's own function
    pops, read from its bytes).

The slide rails, end to end: thinkercompat.cpp's InstallSlideRails (inlined into its caller in the shipped DLL, so
the selftest compiles the real source) runs natively on the baked exe's image and the official DLL -- both of
Thinker's pointers end up at the exe's rail thunks, and every refusal writes nothing. The Unicorn half then takes the
pointers' values FROM that native run, lays the baked exe's image under Thinker's real BaseWin_on_status, and lets
the thunks' real bytes run.

The hooks act on the arming thread only: natively PortEnter is called from a second real thread; in Unicorn the
faked GetCurrentThreadId answers with another id while a main-thread call is pending.

Each port writes ONE line to every player's log, the first time its enter hooks run on the arming thread (PortEnter's
FirstRunLine): UimodLog is faked here (the line is read from the DLL's own memory, the fake clobbers what a cdecl
callee may and the thread's last error), so "once per port, never for another thread's call, every register and the
last error as an unhooked run leaves them" is measured on the stubs' real bytes.

Cost: one cl build per run (cpp_harness's shared cache) and sixteen short selftest runs (seven of them lay a 6 MB
exe image, ~0.1-0.4 s each); ~75 Unicorn machines of ~10 MB each, built from images that are loaded once per worker
(module fixtures). Skips without the toolchain, the built DLL, the pinned thinker.dll or the clean exe (failures
under LONGEVITY_REQUIRE_E2E).
"""
from __future__ import annotations

import functools
import json
import re
import struct
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "scripts"))
sys.path.insert(0, str(ROOT / "work" / "tests"))
import cpp_harness  # noqa: E402
import thinker_overlap as T  # noqa: E402
import version as V  # noqa: E402

SRC = ROOT / "src" / "uimod" / "src"
BUILD = ROOT / "src" / "uimod" / "build" / "Release"
DLL, PDB = BUILD / "uimod.dll", BUILD / "uimod.pdb"
SELFTEST = ROOT / "work" / "tests" / "thinkerport_selftest.cpp"
TABLE = ROOT / "work" / "thinker-repin" / f"thinker_sites_{V.THINKER_SUPPORTED_TAG}.json"

# ---- engine addresses (terranx.h) ----
CONSOLE_HUMAN_TURN, CONSOLE_VEH_TURN, MAPWIN_SET_CENTER = 0x514050, 0x513B90, 0x46B1F0
ENGINE = (CONSOLE_HUMAN_TURN, CONSOLE_VEH_TURN, MAPWIN_SET_CENTER)
PORT_KEYS = ("HumanTurn", "VehTurn", "SetCenter")
STACK_ARGS = (0, 0, 3)                      # the ports' own stack arguments (thiscall, callee pops)
DIRECT_CALLERS = (5, 1, 12)                 # Thinker's direct call sites of each port (the resolver's census)
MAPWIN = 0x9156B0                           # MapWin_g: the Console, and Thinker's `MapWin`
MOVE_MODE, CUR_VEH = MAPWIN + 0x23BD8, MAPWIN + 0x23BDC
CENTRE_X, CENTRE_Y = MAPWIN + 0x1DD9C, MAPWIN + 0x1DDA0
MAP_OWNER = MAPWIN + 0x23BD4
CONTROL_TURN_MOVE, MULTIPLAYER, GAME_STATE, MORE_PREFS = 0x9B2070, 0x93F660, 0x9A64C0, 0x9A6494
VEH_COUNT, VEHS, VEH_SIZE = 0x9A64C8, 0x952828, 0x34
STATUS_WIN, INFO_TILE_X, INFO_TILE_Y = 0x8C5568, 0x15B4, 0x15B8
DEST_LINE_VEH = 0x6874C4
MAP_AREA_X = 0x949870
BASEWIN_IFACE, GRAPHICWIN_SIZE = 0x6A7628 + 0xA14, 0xA14      # BaseWin's interface sub-object: on_status's `this`
F_SET_WORLD_MAP, F_SET_MOVE = 0x4C3990, 0x511520
F_STATUS_SET_LOC, F_STATUS_REDRAW = 0x4B9F90, 0x4B9EA0
F_TUT_RESET, F_DRAW_MAP, F_FOLLOW_CENTER, F_GWIN_FILL, F_DRAW_MY_DEST = 0x4BDDE0, 0x46A550, 0x4C3EA0, 0x5D5250, 0x4B4BF0
F_SLIDE_SHOW, F_SLIDE_HIDE = 0x45D440, 0x45D970
THUNK_SHOW, THUNK_HIDE = 0x00A0F550, 0x00A104D0               # thunk_popup_railshow / railhide (thinker_sites.h)
# what the fakes pop, measured from the clean exe's own functions (test_fakes_pop_what_the_engine_pops)
POPS = {F_SET_WORLD_MAP: 0, F_SET_MOVE: 4, F_STATUS_SET_LOC: 8, F_STATUS_REDRAW: 0, F_TUT_RESET: 0,
        F_DRAW_MAP: 4, F_FOLLOW_CENTER: 8, F_GWIN_FILL: 4, F_DRAW_MY_DEST: 0, F_SLIDE_SHOW: 0, F_SLIDE_HIDE: 0}
HELD = 0x80000001                           # modernctl.cpp kDestLineHeld
POPUP_SCALE_NUM = 0x668740                  # g_popup_scale_num (terranx.h)
RAIL_SITES = {"show": 0x0041DBCB, "hide": 0x0041DC65}        # the baked call sites in the ENGINE's BaseWin_on_status
RAIL_WINBUF_OFF = 0x444                     # the rail thunks point g_fd_winbuf at win + 0x444 for the slide
MAIN_TID, OTHER_TID = 0x1A2C, 0x2B3D        # the faked GetCurrentThreadId: the arming thread, and another
F_CONSOLE_CENTER = 0x515400                 # Console_center (no arguments): what StubBaseCenter goes on to
LAST_ERROR = 0x57                           # the thread's last-error value a port's caller left
#: the one line each port writes when its enter hooks first run (thinkerport.cpp FirstRunLine)
FIRST_RUN = tuple(f"[uimod] thinkerport: the entry hook of Thinker's own {name} has run for the first time (Thinker's "
                  f"function, not the engine's 0x{va:X}; on the thread the hooks act on)\n"
                  for name, va in (("Console_human_turn", 0x514050), ("Console_veh_turn", 0x513B90),
                                   ("MapWin_set_center", 0x46B1F0)))

# ---- the machine's map ----
STACK, STACK_TOP = 0x00100000, 0x001F0000
SENT, IMPS, TRAMPS = 0x00300000, 0x00301000, 0x00310000
ENGINE_LO, ENGINE_HI = 0x00400000, 0x00B00000
VFAKE = 0x00AF0000                          # the fake virtual functions (the vtable at address 0 points here)
TBASE = 0x62000000                          # thinker.dll, away from its preferred base
REGS = {"eax": 0xA1A1A1A1, "ebx": 0x0B0B0B0B, "edx": 0xD2D2D2D2, "esi": 0x05050505, "edi": 0x0D0D0D0D,
        "ebp": 0x0E0E0E0E}
FLAGS = 0x8C5                               # CF PF ZF SF OF set, DF clear


# ---- the model of what Arm() writes (thinkerport.cpp) -----------------------------------------------------------------

def entry_bytes(n: int, port: int, stub: int) -> bytes:
    """The port's first n bytes once hooked: a jump to its stub, then NOPs."""
    return b"\xE9" + struct.pack("<i", stub - (port + 5)) + b"\x90" * (n - 5)


def tramp_bytes(head: bytes, port: int, tramp: int) -> bytes:
    """The trampoline: the displaced bytes, then a jump back to the port's next instruction."""
    n = len(head)
    return head + b"\xE9" + struct.pack("<i", (port + n) - (tramp + n + 5))


def _skip_e2e(msg: str) -> None:
    import os
    if os.environ.get("LONGEVITY_REQUIRE_E2E"):
        pytest.fail(msg + " -- LONGEVITY_REQUIRE_E2E is set, so this is a failure, not a skip.")
    pytest.skip(msg)


@pytest.fixture(scope="module")
def table() -> dict:
    t = json.loads(TABLE.read_text(encoding="utf-8"))["table"]
    out = {"ports": [int(t[f"ports.k{k}"], 16) for k in PORT_KEYS],
           "heads": [bytes.fromhex(t[f"ports.k{k}Head"]) for k in PORT_KEYS],
           "on_status": int(t["ports.kBaseWinOnStatus"], 16),
           "show": int(t["ports.kSlideShowPtr"], 16), "hide": int(t["ports.kSlideHidePtr"], 16)}
    assert all(len(h) >= 5 for h in out["heads"])
    return out


@pytest.fixture(scope="module")
def thinker_dll(need_local) -> Path:
    return need_local(T.pinned_thinker_dll(), "the pinned Thinker release (refs/thinker-release, or SMACX_THINKER_DLL)")


# ======================================================================================================================
# NATIVE: the install
# ======================================================================================================================

DYNAMIC_BASE = 0x0040
MODES = ("onpin", "offpin", "badhead", "engine", "otherfn", "badcells", "thread")
# InstallSlideRails on an exe image: (mode, the image)
RAIL_MODES = (("rails", "baked"), ("rails_unbaked", "clean"), ("rails_showsite", "baked"), ("rails_hidesite", "baked"),
              ("rails_showthunk", "baked"), ("rails_hidethunk", "baked"), ("rails_offpin", "baked"),
              ("rails_engine", "baked"), ("rails_otherfn", "baked"), ("rails_badcells", "baked"),
              # the bake a player WITH Thinker runs (conftest's baked_thinker_exe: target pracx_thinker)
              ("rails_thinker_bake", "thinker"))
#: the two bakes the glue has to work on: the mode of each one's plain run
RAIL_BAKES = {"pracx": "rails", "pracx_thinker": "rails_thinker_bake"}


@pytest.fixture(scope="module")
def selftest(tmp_path_factory) -> Path:
    import os
    if not cpp_harness.have_toolchain():
        _skip_e2e("Visual Studio x86 toolchain not available")
    built = cpp_harness.build(SELFTEST, "thinkerport_selftest_", "/std:c++17")
    data = bytearray(built.read_bytes())
    nt = struct.unpack_from("<I", data, 0x3C)[0]
    assert struct.unpack_from("<I", data, nt + 0x18 + 0x1C)[0] == 0x400000, "the exe's ImageBase is 0x400000"
    off = nt + 0x18 + 0x46
    struct.pack_into("<H", data, off, struct.unpack_from("<H", data, off)[0] & ~DYNAMIC_BASE)
    dest = tmp_path_factory.mktemp("thinkerport") / "thinkerport_selftest.exe"
    dest.write_bytes(bytes(data))
    return dest


def _selftest_run(selftest, thinker_dll, table, mode: str, *more: str) -> dict:
    args = [f"{v:X}" for v in (*table["ports"], table["on_status"], table["show"], table["hide"])]
    p = subprocess.run([str(selftest), str(thinker_dll), mode, *args, *more], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, f"selftest setup failed in mode {mode} (exit {p.returncode}):\n{p.stdout}{p.stderr}"
    facts = {}
    for line in p.stdout.splitlines():
        if "=" in line and not line.startswith(("LOG ", "DBG ")):
            k, v = line.split("=", 1)
            facts[k] = int(v, 16) if v.startswith("0x") else int(v) if re.fullmatch(r"-?\d+", v) else v
    assert facts.get("done") == 1, f"the selftest did not finish in mode {mode}:\n{p.stdout}{p.stderr}"
    facts["logs"] = [ln[4:] for ln in p.stdout.splitlines() if ln.startswith("LOG ")]     # every player's log
    facts["dbg"] = [ln[4:] for ln in p.stdout.splitlines() if ln.startswith("DBG ")]      # with DebugLog=1 only
    return facts


@pytest.fixture(scope="module")
def native(selftest, thinker_dll, table) -> dict:
    """Every mode's facts: one short process each, run once per worker."""
    return {mode: _selftest_run(selftest, thinker_dll, table, mode) for mode in MODES}


@pytest.fixture(scope="module")
def rails_native(selftest, thinker_dll, table, baked_exe, baked_thinker_exe, need_local) -> dict:
    """The real InstallSlideRails on an exe image laid at 0x400000 -- the baked exe a player runs (conftest's shared
    builds, read only: the plain PRACX bake and the PRACX + Thinker one), or the clean one -- and the official
    thinker.dll. One short process per mode."""
    import config
    images = {"baked": str(baked_exe), "thinker": str(baked_thinker_exe),
              "clean": str(need_local(config.terranx_bak(), "the clean exe (.bak)"))}
    return {mode: _selftest_run(selftest, thinker_dll, table, mode if image == "baked" else "rails", images[image])
            for mode, image in RAIL_MODES}


def test_the_rig_reproduces_the_in_game_view(native, rails_native):
    for mode, r in {**native, **rails_native}.items():
        assert r["exe_base"] == 0x400000 and r["engine_covered"] == 1, mode
        assert r["dll_base"] != r["preferred_base"], "thinker.dll was not relocated"
        assert r["on_pin"] == (0 if mode in ("offpin", "rails_offpin") else 1)
        if mode in rails_native:
            continue                                   # the rails glue logs: test_the_real_slide_rail_glue*
        assert (r["show_cell_file"], r["hide_cell_file"]) == (F_SLIDE_SHOW, F_SLIDE_HIDE), \
            "Thinker's slide pointers hold the engine's slide_show / slide_hide in the official DLL"
        # thinkerport.cpp's install does not log: its callers say what is in force.  (The one line of the mode that
        # calls PortEnter itself is that call's: the port's hooks ran for the first time.)
        assert r["logs"] == ([FIRST_RUN[2].rstrip("\n")] if mode == "thread" else []), mode


def test_on_the_pin_each_port_gets_the_modelled_detour(native, table):
    """The opening becomes a jump to the port's own stub; the displaced bytes -- the table's head, whole -- move to
    an executable, read-only trampoline that jumps back; nothing past the head changes."""
    r = native["onpin"]
    assert r["armed_thread_is_this"] == 1, "the hooks act on the thread that armed them (the Unicorn half's g_thread)"
    for i, head in enumerate(table["heads"]):
        n = r[f"n_{i}"]
        assert n == len(head) and r[f"stack_args_{i}"] == STACK_ARGS[i] and r[f"why_{i}"] == ""
        assert r[f"port_{i}"] == r["dll_base"] + table["ports"][i]
        before, entry = bytes.fromhex(r[f"before_{i}"]), bytes.fromhex(r[f"entry_{i}"])
        assert before[:n] == head, "the official DLL opens the port with the table's bytes"
        assert (r[f"owns_{i}"], r[f"hook_a_{i}"], r[f"hook_b_{i}"], r[f"owns_after_{i}"]) == (1, 1, 1, 1)
        assert entry[:n] == entry_bytes(n, r[f"port_{i}"], r[f"stub_{i}"])
        assert entry[n:] == before[n:]
        assert bytes.fromhex(r[f"trampbytes_{i}"]) == tramp_bytes(head, r[f"port_{i}"], r[f"tramp_{i}"])
        assert r[f"tramp_protect_{i}"] == 0x20, "the trampoline is left PAGE_EXECUTE_READ"
        assert r[f"port_protect_{i}"] == native["engine"][f"port_protect_{i}"], "the port's page protection is restored"
        assert r[f"engine_entry_{i}"] == 0xE9, "the engine's entry is left alone (Thinker's jump)"
    assert len({r[f"stub_{i}"] for i in range(3)}) == 3 and len({r[f"tramp_{i}"] for i in range(3)}) == 3


def test_hooks_fill_a_port_in_the_order_asked_and_a_full_port_refuses(native):
    r = native["onpin"]
    assert [r[f"hooks_{i}"] for i in range(3)] == ["AB--"] * 3
    assert (r["hook_c"], r["hook_d"], r["hook_e"]) == (1, 1, 0) and r["hooks_full"] == "ABCC"
    assert r["max_hooks"] == 4 and r["hook_null"] == 0 and r["why_e"] == "every hook slot of the function is taken"


REFUSALS = {"offpin": "not the supported Thinker Mod build",
            "badhead": "the supported build, but its function does not open with the measured bytes",
            "engine": "the engine's entry does not jump into thinker.dll",
            "otherfn": "the supported build, but the engine's entry jumps to another of its functions"}


@pytest.mark.parametrize("mode,owns", [("offpin", 1), ("badhead", 1), ("engine", 0), ("otherfn", 1)])
def test_a_refused_port_is_not_touched(native, mode, owns):
    """Off the pin, with a changed opening, without Thinker's jump, or with another Thinker function behind the
    engine's entry: no hook is kept and not one byte of thinker.dll or of the engine's entry changes. What Thinker
    owns is still reported, so the caller's log can say its engine-side hook would be dead code -- and the refusal
    names the cause that was met (ThinkerPortRefusal: the clause the consumers' log lines carry)."""
    r = native[mode]
    for i in range(3):
        assert (r[f"hook_a_{i}"], r[f"hook_b_{i}"]) == (0, 0), mode
        assert r[f"entry_{i}"] == r[f"before_{i}"] and r[f"tramp_{i}"] == 0 and r[f"hooks_{i}"] == "----"
        assert (r[f"owns_{i}"], r[f"owns_after_{i}"]) == (owns, owns)
        assert r[f"engine_entry_{i}"] == (0x55 if mode == "engine" else 0xE9)
        assert r[f"why_{i}"] == REFUSALS[mode]
    assert (r["hook_c"], r["hook_e"]) == (0, 0) and r["armed_thread_is_this"] == 0


def test_the_consumers_log_the_refusal_that_was_met():
    """Each consumer's "not hooked" line carries ThinkerPortRefusal's clause, not a guess of its own: the clause is
    true off the pin, on the pin with a refused port, and for a refused write alike."""
    for name, port, n in (("update.cpp", "kPortHumanTurn", 1), ("hudsync.cpp", "kPortHumanTurn", 1),
                          ("hudsync.cpp", "kPortVehTurn", 1), ("modernctl.cpp", "kPortSetCenter", 2)):
        src = (SRC / name).read_text(encoding="utf-8")
        assert len(re.findall(rf"ThinkerPortRefusal\({port}\)", src)) == n, (name, port)
    for name in ("update.cpp", "hudsync.cpp", "modernctl.cpp"):
        src = (SRC / name).read_text(encoding="utf-8")
        assert "does not open with the measured bytes" not in src and "or unexpected bytes)" not in src, name


def test_a_port_asked_for_on_another_thread_is_refused(native):
    """The hooks act on one thread, so every port is armed by it: a second thread's request writes nothing."""
    r = native["thread"]
    assert (r["hook_first"], r["hook_other_thread"], r["hook_third"]) == (1, 0, 1)
    assert r["why_other_thread"] == "asked for on another thread than the one the hooks act on"
    assert r["entry_1"] == r["before_1"] and r["hooks_1"] == "----" and r["armed_thread_is_this"] == 1


def test_another_threads_call_gets_no_hook_while_this_threads_leave_is_pending(native):
    """PortEnter itself, called as the stubs call it, from two REAL threads. The arming thread's call runs its enter
    hook, has its return address swapped and is on record; a call from another thread while that one is pending
    runs no hook, keeps its own return address, adds no frame and finishes nothing; the arming thread's call then
    returns through the leave exactly once, to its real return address."""
    r = native["thread"]
    assert (r["main_enter"], r["main_swapped"], r["main_depth"]) == (1, 1, 1)
    assert (r["other_enter"], r["other_slot"], r["other_depth"], r["other_leave"]) == (0, 0x22222222, 1, 0)
    assert (r["main_ret"], r["main_leave"], r["end_depth"]) == (0x11111111, 1, 0)
    # the port's one line: written by the arming thread's call, not by the other thread's
    assert [ln for ln in r["logs"] if "has run for the first time" in ln] == [FIRST_RUN[2].rstrip("\n")]
    assert all("has run for the first time" not in ln for mode, f in native.items() if mode != "thread" for ln in f["logs"])


@pytest.mark.parametrize("mode,want,changed", [("onpin", 1, True), ("badhead", 1, True), ("offpin", -1, False),
                                               ("engine", 0, False), ("otherfn", -1, False), ("badcells", -2, False)])
def test_the_slide_pointers(native, mode, want, changed):
    """Re-pointed only on the pin, with Thinker's own handler in the base screen's slot and both pointers still
    holding the engine's functions; otherwise both are left exactly as found, and the answer says which it was
    (0 no thinker.dll function in the slot; -1 one that is not the pinned handler; -2 the pointers hold something
    else)."""
    r = native[mode]
    assert r["slides"] == want and r["slides_null"] == 0 and r["owns_handler"] == (0 if mode == "engine" else 1)
    after = (r["show_cell_after"], r["hide_cell_after"])
    assert after == ((THUNK_SHOW, THUNK_HIDE) if changed else (r["show_cell_before"], r["hide_cell_before"]))
    if mode == "badcells":
        assert r["show_cell_before"] == 0x12345678 and r["hook_a_0"] == 1, "the ports do not depend on the slide pointers"


# ---- the REAL slide-rail glue (thinkercompat.cpp InstallSlideRails) on an exe image -----------------------------------

def _changed(r: dict, key: str) -> set[int]:
    at = {int(x, 16) for x in str(r[f"{key}_at"]).split(",") if x != ""}
    assert len(at) == r[key] or r[key] > 16, key
    return at


@pytest.mark.parametrize("bake", sorted(RAIL_BAKES))
def test_the_real_slide_rail_glue_repoints_both_pointers_on_the_baked_exe(rails_native, table, bake):
    """thinkercompat.cpp's InstallSlideRails itself (compiled from the source: the shipped DLL has it inlined), on the
    baked exe's image and the official thinker.dll, on the pin: both of Thinker's pointers end up holding the exe's
    rail thunks -- the ones the exe's own two baked call sites call -- and those eight bytes are ALL that changed, in
    thinker.dll and in the exe's image. Asked again it answers the same and writes nothing.

    On BOTH bakes: the plain PRACX one every other test here runs on, and the PRACX + Thinker one -- the exe that is
    actually beside thinker.dll in a player's folder, and so the only one this glue ever meets in a game."""
    r = rails_native[RAIL_BAKES[bake]]
    assert RAIL_SITES == {"show": 0x41DBCB, "hide": 0x41DC65}, "the two sites patches.yaml bakes, dead under Thinker"
    assert r["rails"] == 1 and r["owns_handler"] == 1
    assert (r["show_cell_rva"], r["hide_cell_rva"]) == (table["show"], table["hide"])
    assert (r["show_cell_before"], r["hide_cell_before"]) == (F_SLIDE_SHOW, F_SLIDE_HIDE)
    assert (r["show_cell_after"], r["hide_cell_after"]) == (r["show_thunk_va"], r["hide_thunk_va"]) == (THUNK_SHOW, THUNK_HIDE)
    for cell, site in RAIL_SITES.items():
        call = bytes.fromhex(r[f"{cell}_site_0"])
        assert call[0] == 0xE8 and site + 5 + struct.unpack_from("<i", call, 1)[0] == r[f"{cell}_thunk_va"], \
            f"the baked exe's own {cell} site calls the thunk the pointer now holds"
    cells = set(range(table["show"], table["show"] + 4)) | set(range(table["hide"], table["hide"] + 4))
    changed = _changed(r, "thinker_changed")
    assert changed and changed <= cells, [hex(c) for c in sorted(changed - cells)]
    assert r["engine_changed"] == 0, "the glue reads the exe and never writes it"
    assert not r["logs"] and len(set(r["dbg"])) == 1, "nothing in a player's log; one development line (twice: asked again)"
    assert "now enter our rail thunks 0x00A0F550 / 0x00A104D0" in r["dbg"][0]
    assert r["again"] == 1 and r["again_changed"] == 0


@pytest.mark.parametrize("mode,answer,line", [
    # an exe that was not baked with the rails (the clean exe: the engine's own calls, no thunks)
    ("rails_unbaked", 0, "BaseWin_on_status.railarm_show @ 0x0041DBCB or its thunk is not baked into this exe"),
    # one baked site, or one thunk's opening, holds foreign bytes
    ("rails_showsite", 0, "BaseWin_on_status.railarm_show @ 0x0041DBCB or its thunk is not baked into this exe"),
    ("rails_hidesite", 0, "BaseWin_on_status.railarm_hide @ 0x0041DC65 or its thunk is not baked into this exe"),
    ("rails_showthunk", 0, "BaseWin_on_status.railarm_show @ 0x0041DBCB or its thunk is not baked into this exe"),
    ("rails_hidethunk", 0, "BaseWin_on_status.railarm_hide @ 0x0041DC65 or its thunk is not baked into this exe"),
    # off the pin, with Thinker's handler in the slot
    ("rails_offpin", 0, "this Thinker Mod build runs its own base screen handler and is not the supported build"),
    # the pin, but another thinker.dll function in the slot; the pin, but the pointers hold something else
    ("rails_otherfn", -1, "the function in the base screen's handler slot is not the supported build's BaseWin_on_status"),
    ("rails_badcells", -2, "Thinker's slide pointers do not hold the engine's slide_show / slide_hide"),
    # the engine's own handler in the slot: the baked sites run, nothing is lost and nothing is said
    ("rails_engine", 0, None),
])
def test_the_real_slide_rail_glue_refuses_and_writes_nothing(rails_native, mode, answer, line):
    """Every refusal of the real glue: not one byte of thinker.dll or of the exe's image changes, both pointers hold
    what they held, and -- when the rails are lost under a Thinker that runs its own handler -- the player's log
    (DebugLog off) says so in one line that names the cause."""
    r = rails_native[mode]
    assert r["rails"] == answer and r["again"] == answer
    assert r["thinker_changed"] == 0 and r["engine_changed"] == 0 and r["again_changed"] == 0
    assert (r["show_cell_after"], r["hide_cell_after"]) == (r["show_cell_before"], r["hide_cell_before"])
    if line is None:
        assert r["slot"] == 0x41DAD0, "the engine's own BaseWin_on_status is in the slot: its baked sites are live"
        assert not r["logs"] and r["owns_handler"] == 0 and all("the baked call sites run" in d for d in r["dbg"]) and r["dbg"]
        return
    assert r["slot"] != 0x41DAD0
    assert len(set(r["logs"])) == 1 and line in r["logs"][0], r["logs"]
    assert r["logs"][0].startswith("[uimod] thinker: slide rails") and not r["dbg"]


def test_the_rail_modes_differ_only_as_named(rails_native):
    """The rig's own honesty: the baked image carries our call at both sites and both thunks; the clean image the
    engine's calls and no thunk; each foreign-bytes mode differs from the baked one in the one place it names."""
    baked, clean = rails_native["rails"], rails_native["rails_unbaked"]
    keys = ("show_site_0", "hide_site_0", "show_thunk_0", "hide_thunk_0")
    assert clean["show_site_0"] == "E870F80300" and clean["hide_site_0"] == "E806FD0300", "the engine's own two calls"
    assert RAIL_SITES["show"] + 5 + 0x3F870 == F_SLIDE_SHOW and RAIL_SITES["hide"] + 5 + 0x3FD06 == F_SLIDE_HIDE
    assert clean["show_thunk_0"] == clean["hide_thunk_0"] == 0, "no thunk there (an all-digit fact reads as a number)"
    for mode, key in (("rails_showsite", "show_site_0"), ("rails_hidesite", "hide_site_0"),
                      ("rails_showthunk", "show_thunk_0"), ("rails_hidethunk", "hide_thunk_0")):
        assert [k for k in keys if rails_native[mode][k] != baked[k]] == [key], mode
    for mode in ("rails_offpin", "rails_engine", "rails_otherfn", "rails_badcells"):
        assert all(rails_native[mode][k] == baked[k] for k in keys), mode
    # the PRACX + Thinker bake carries the same two calls and the same two thunks, at the same addresses
    other = rails_native["rails_thinker_bake"]
    assert all(other[k] == baked[k] for k in keys)
    assert (other["show_thunk_va"], other["hide_thunk_va"]) == (baked["show_thunk_va"], baked["hide_thunk_va"])
    assert set(RAIL_BAKES.values()) == {m for m, image in RAIL_MODES if m == "rails" or image == "thinker"}


# ======================================================================================================================
# UNICORN: Thinker's real bytes with the hooks in
# ======================================================================================================================

def _relocated(path: Path, base: int) -> tuple[bytes, tuple[int, int]]:
    """thinker.dll as the loader maps it at `base` (its base relocations applied), and its .text range (RVAs)."""
    import pefile
    pe = pefile.PE(str(path), fast_load=True)
    img = bytearray(pe.get_memory_mapped_image())
    img += b"\0" * (pe.OPTIONAL_HEADER.SizeOfImage - len(img))
    delta = base - pe.OPTIONAL_HEADER.ImageBase
    d = pe.OPTIONAL_HEADER.DATA_DIRECTORY[5]
    pos, end = d.VirtualAddress, d.VirtualAddress + d.Size
    while pos < end:
        page, size = struct.unpack_from("<II", img, pos)
        if size < 8:
            break
        for (e,) in struct.iter_unpack("<H", bytes(img[pos + 8:pos + size])):
            if e >> 12 == 3:
                at = page + (e & 0xFFF)
                struct.pack_into("<I", img, at, (struct.unpack_from("<I", img, at)[0] + delta) & 0xFFFFFFFF)
            else:
                assert e >> 12 == 0, f"an unexpected relocation type {e >> 12}"
        pos += size
    text = next(s for s in pe.sections if s.Name.rstrip(b"\0") == b".text")
    return bytes(img), (text.VirtualAddress, text.VirtualAddress + text.Misc_VirtualSize)


def _direct_callers(img: bytes, text: tuple[int, int], port: int) -> list[int]:
    out, pos = [], img.find(b"\xE8", text[0])
    while 0 <= pos < text[1] - 5:
        if pos + 5 + struct.unpack_from("<i", img, pos + 1)[0] == port:
            out.append(pos)
        pos = img.find(b"\xE8", pos + 1)
    return out


@pytest.fixture(scope="module")
def clean_exe(need_local):
    import config
    return T.Image(need_local(config.terranx_bak(), "the clean exe (.bak)"))


@functools.lru_cache(maxsize=None)
def _ret_pop_cached(exe, va: int) -> int:
    import capstone
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    for _ in range(4):                                   # a leading jmp is a thunk: measure what it reaches
        first = next(md.disasm(exe.rd(va, 16), va))
        if first.mnemonic != "jmp" or not first.op_str.startswith("0x"):
            break
        va = int(first.op_str, 16)
    for ins in md.disasm(exe.rd(va, 0x3000), va):
        if ins.mnemonic == "ret":
            return int(ins.op_str, 16) if ins.op_str else 0
    raise AssertionError(f"no ret found from {va:#x}")


@pytest.fixture(scope="module")
def rig(table, thinker_dll, clean_exe):
    pefile = pytest.importorskip("pefile")
    pytest.importorskip("unicorn")
    from pdbsyms import Pdb, image_symbols
    if not DLL.exists() or not PDB.exists():
        _skip_e2e("uimod.dll / uimod.pdb not built (src\\uimod\\build.bat)")
    newest = max((SRC / n).stat().st_mtime for n in ("thinkerport.cpp", "thinkerport.h", "thinker_pin.h", "hudsync.cpp",
                                                     "update.cpp", "modernctl.cpp"))
    assert DLL.stat().st_mtime >= newest, "uimod.dll is older than its sources: rebuild before trusting these tests"
    pe = pefile.PE(str(DLL))
    cv = [d.struct for d in pe.DIRECTORY_ENTRY_DEBUG if d.struct.Type == 2][0]
    rsds = pe.__data__[cv.PointerToRawData:cv.PointerToRawData + 24]
    pdb = Pdb(PDB)
    assert rsds[:4] == b"RSDS" and pdb.guid() == rsds[4:20] and pdb.age() == struct.unpack_from("<I", rsds, 20)[0], \
        "uimod.pdb is not the PDB of this uimod.dll"
    sym = {o: image_symbols(PDB, DLL, f"\\{o}.obj") for o in ("thinkerport", "hudsync", "update", "modernctl", "init")}
    imports = {imp.address: imp.name.decode() for e in pe.DIRECTORY_ENTRY_IMPORT for imp in e.imports if imp.name}
    timg, text = _relocated(thinker_dll, TBASE)
    callers = [_direct_callers(timg, text, p) for p in table["ports"]]
    return {"dll_base": pe.OPTIONAL_HEADER.ImageBase, "dll": bytes(pe.get_memory_mapped_image()), "sym": sym,
            "imports": imports, "thinker": timg, "callers": callers, "table": table, "exe": clean_exe}


class Machine:
    """One fresh process image: uimod.dll, the relocated thinker.dll, an empty engine whose functions are fakes.
    `image` lays an exe's mapped image over the engine's range; code in the `real` ranges of it then RUNS (its bytes),
    everything else in the engine's range stays a fake. `tid` is what the faked GetCurrentThreadId answers."""

    def __init__(self, rig, hooked=True, image=None, real=()):
        from unicorn import Uc, UC_ARCH_X86, UC_MODE_32, UC_HOOK_CODE
        self.rig, self.sym, self.t = rig, rig["sym"], rig["table"]
        self.real, self.tid = tuple(real), MAIN_TID
        uc = self.uc = Uc(UC_ARCH_X86, UC_MODE_32)
        uc.mem_map(rig["dll_base"], (len(rig["dll"]) + 0xFFF) & ~0xFFF)
        uc.mem_write(rig["dll_base"], rig["dll"])
        uc.mem_map(TBASE, (len(rig["thinker"]) + 0xFFF) & ~0xFFF)
        uc.mem_write(TBASE, rig["thinker"])
        for lo, size in ((0, 0x1000), (STACK, 0x100000), (SENT, 0x2000), (TRAMPS, 0x1000),
                         (ENGINE_LO, ENGINE_HI - ENGINE_LO)):
            uc.mem_map(lo, size)
        if image is not None:
            assert len(image) <= VFAKE - ENGINE_LO
            uc.mem_write(ENGINE_LO, image)
        self.imp_names = {}
        for k, (slot, name) in enumerate(sorted(rig["imports"].items())):
            self.imp_names[IMPS + 8 * k] = name
            uc.mem_write(slot, struct.pack("<I", IMPS + 8 * k))
        uc.hook_add(UC_HOOK_CODE, self._imp, begin=IMPS, end=IMPS + 0x1000)
        uc.hook_add(UC_HOOK_CODE, self._engine, begin=ENGINE_LO, end=ENGINE_HI)
        uc.hook_add(UC_HOOK_CODE, self._log, begin=self.sym["init"]["UimodLog"], end=self.sym["init"]["UimodLog"])
        self.lines: list[str] = []             # what reached UimodLog (every player's log)
        self.last_error = LAST_ERROR           # the thread's last-error value (GetLastError / SetLastError)
        self.calls: list[tuple] = []           # (engine va, ecx, first stack args) in call order
        self.on_call = {}                      # engine va -> callable(machine) run inside that fake
        self.stop_after = None                 # stop once this many engine calls were made
        self.error = None
        self.hits: dict[str, int] = {}
        self.counted: dict[int, str] = {}      # address -> its counter in `hits`
        self.ports = [TBASE + p for p in self.t["ports"]]
        # what Thinker's patch_setup writes: the engine entries jump to its ports
        for va, port in zip(ENGINE, self.ports):
            uc.mem_write(va, b"\xE9" + struct.pack("<i", port - (va + 5)))
        # the vtable at address 0: every object here is zero-filled, so its virtual calls land on these fakes
        for slot in range(64):
            self.w32(slot * 4, VFAKE + slot * 16)
        self.w32(MAP_AREA_X, 40)
        self.w32(self.sym["modernctl"]["g_vehs"], VEHS)
        if hooked:
            self.install()

    # ---- the install, from the model the native half proves ----
    def install(self):
        tp = self.sym["thinkerport"]
        stubs = [tp["StubHumanTurnPort"], tp["StubVehTurnPort"], tp["StubSetCenterPort"]]
        for i, (port, head) in enumerate(zip(self.ports, self.t["heads"])):
            tramp = TRAMPS + 0x40 * i
            assert bytes(self.uc.mem_read(port, len(head))) == head
            self.uc.mem_write(tramp, tramp_bytes(head, port, tramp))
            self.w32(tp["g_tramp"] + 4 * i, tramp)
            self.uc.mem_write(port, entry_bytes(len(head), port, stubs[i]))
        self.w32(tp["g_thread"], MAIN_TID)     # Arm(): the thread that armed (native: armed_thread_is_this)
        # the hooks, in init.cpp's install order: modernctl (hover pair, camera), update, hudsync
        mc, up, hs = self.sym["modernctl"], self.sym["update"], self.sym["hudsync"]
        self.hooks = {0: [("update", up["OnThinkerHumanTurn"], 0), ("hudsync_a", hs["OnThinkerHumanTurn"], 0)],
                      1: [("hudsync_b", hs["OnThinkerVehTurn"], 0)],
                      2: [("hover", mc["OnThinkerSetCenterHover"], mc["OnThinkerSetCenterLeft"]),
                          ("camera", mc["OnThinkerSetCenterCamera"], 0)]}
        for port, hooks in self.hooks.items():
            for k, (name, enter, leave) in enumerate(hooks):
                self.uc.mem_write(tp["g_hooks"] + (port * 4 + k) * 8, struct.pack("<II", enter, leave))
                self.count(name, enter)
                if leave:
                    self.count(name + "_left", leave)
        self.count("PortEnter", tp["PortEnter"])
        self.count("PortLeave", tp["PortLeave"])

    def ran(self, obj, symbol):
        """How often execution reached `symbol` of the built DLL's `obj` (its address comes from the DLL's own symbols).
        test_thinker_bypassed_hooks.py ties a bypassed hook's account to the test that asks this about that hook."""
        return self.hits[self.counted[self.sym[obj][symbol]]]

    def count(self, name, addr):
        from unicorn import UC_HOOK_CODE
        self.hits[name] = 0
        self.counted[addr] = name

        def hit(uc, a, size, user):
            self.hits[name] += 1
        self.uc.hook_add(UC_HOOK_CODE, hit, begin=addr, end=addr)

    # ---- memory ----
    def w32(self, a, v):
        self.uc.mem_write(a, struct.pack("<I", v & 0xFFFFFFFF))

    def r32(self, a):
        return struct.unpack("<I", self.uc.mem_read(a, 4))[0]

    def depth(self):
        return self.r32(self.sym["thinkerport"]["g_depth"])

    def flag(self, obj, name, v):
        self.uc.mem_write(self.sym[obj][name], bytes([v]))

    # ---- fakes ----
    def _log(self, uc, addr, size, user):
        """UimodLog(const char*), cdecl: the line is kept; the fake then leaves what the real one may -- eax / ecx /
        edx and the arithmetic flags clobbered, the thread's last error overwritten (its file calls)."""
        from unicorn.x86_const import (UC_X86_REG_ESP, UC_X86_REG_EAX, UC_X86_REG_ECX, UC_X86_REG_EDX, UC_X86_REG_EIP,
                                       UC_X86_REG_EFLAGS)
        esp = uc.reg_read(UC_X86_REG_ESP)
        ra, msg = struct.unpack("<II", uc.mem_read(esp, 8))
        self.lines.append(bytes(uc.mem_read(msg, 400)).split(b"\0", 1)[0].decode("ascii"))
        self.last_error = 0xDEAD0005
        for reg, v in ((UC_X86_REG_EAX, 0xDEAD0006), (UC_X86_REG_ECX, 0xDEAD0007), (UC_X86_REG_EDX, 0xDEAD0008)):
            uc.reg_write(reg, v)
        uc.reg_write(UC_X86_REG_EFLAGS, uc.reg_read(UC_X86_REG_EFLAGS) ^ 0x8D5)      # CF PF AF ZF SF OF flipped
        uc.reg_write(UC_X86_REG_ESP, esp + 4)
        uc.reg_write(UC_X86_REG_EIP, ra)

    def _imp(self, uc, addr, size, user):
        from unicorn.x86_const import UC_X86_REG_ESP, UC_X86_REG_EAX, UC_X86_REG_EIP
        name = self.imp_names.get(addr)
        if name in ("GetLastError", "SetLastError"):  # stdcall() / stdcall(value)
            esp = uc.reg_read(UC_X86_REG_ESP)
            ra, arg = struct.unpack("<II", uc.mem_read(esp, 8))
            if name == "SetLastError":
                self.last_error = arg
            uc.reg_write(UC_X86_REG_EAX, self.last_error if name == "GetLastError" else 0)
            uc.reg_write(UC_X86_REG_ESP, esp + (4 if name == "GetLastError" else 8))
            uc.reg_write(UC_X86_REG_EIP, ra)
            return
        if name == "GetCurrentThreadId":              # stdcall(): eax; a callee may clobber ecx / edx
            from unicorn.x86_const import UC_X86_REG_ECX, UC_X86_REG_EDX
            esp = uc.reg_read(UC_X86_REG_ESP)
            uc.reg_write(UC_X86_REG_EAX, self.tid)
            uc.reg_write(UC_X86_REG_ECX, 0xDEAD0003)
            uc.reg_write(UC_X86_REG_EDX, 0xDEAD0004)
            uc.reg_write(UC_X86_REG_ESP, esp + 4)
            uc.reg_write(UC_X86_REG_EIP, struct.unpack("<I", uc.mem_read(esp, 4))[0])
            return
        if name not in ("GetModuleHandleA", "GetModuleHandleW"):
            self.error = f"unexpected import call: {name}"
            uc.emu_stop()
            return
        esp = uc.reg_read(UC_X86_REG_ESP)
        ra, arg = struct.unpack("<II", uc.mem_read(esp, 8))
        assert arg == 0
        uc.reg_write(UC_X86_REG_EAX, ENGINE_LO)
        uc.reg_write(UC_X86_REG_ESP, esp + 8)
        uc.reg_write(UC_X86_REG_EIP, ra)

    def _engine(self, uc, addr, size, user):
        from unicorn.x86_const import UC_X86_REG_ESP, UC_X86_REG_EAX, UC_X86_REG_ECX, UC_X86_REG_EDX, UC_X86_REG_EIP
        if addr in ENGINE:
            return                                    # Thinker's jump at the engine's entry: it runs
        if any(lo <= addr < hi for lo, hi in self.real):
            return                                    # the exe image's own code: it runs
        if VFAKE <= addr < VFAKE + 64 * 16:
            pop = {1: 4}.get((addr - VFAKE) // 16, 0)     # vtbl+4 = Win_show(mode); the others take no argument
        elif addr in (THUNK_SHOW, THUNK_HIDE):
            pop = 0                                       # cdecl(win, a2), as the engine's slide functions
        else:
            try:
                pop = _ret_pop_cached(self.rig["exe"], addr)
            except Exception as e:                        # not a function of the engine: a wild jump
                self.error = f"execution reached {addr:#x}: {e}"
                uc.emu_stop()
                return
        esp = uc.reg_read(UC_X86_REG_ESP)
        ra, *args = struct.unpack("<5I", uc.mem_read(esp, 20))
        self.calls.append((addr, uc.reg_read(UC_X86_REG_ECX), tuple(args)))
        if addr in self.on_call:
            self.on_call[addr](self)
        uc.reg_write(UC_X86_REG_EAX, 0)
        uc.reg_write(UC_X86_REG_ECX, 0xDEAD0001)          # a callee may clobber ecx / edx
        uc.reg_write(UC_X86_REG_EDX, 0xDEAD0002)
        uc.reg_write(UC_X86_REG_ESP, esp + 4 + pop)
        uc.reg_write(UC_X86_REG_EIP, ra)
        if self.stop_after is not None and len(self.calls) >= self.stop_after:
            uc.emu_stop()

    def called(self, va):
        return [c for c in self.calls if c[0] == va]

    # ---- running ----
    def start(self, port, route, this, args=(), until=None, esp=STACK_TOP - 0x400):
        """Enter port `port` (0..2) the way `route` says: an int = that direct call site of Thinker's (its real E8
        runs), "engine" = through the engine's entry and its jump. Runs to `until` (default: the caller's return
        address) and returns the register state there."""
        from unicorn.x86_const import (UC_X86_REG_ESP, UC_X86_REG_EIP, UC_X86_REG_ECX, UC_X86_REG_EFLAGS,
                                       UC_X86_REG_EAX, UC_X86_REG_EBX, UC_X86_REG_EDX, UC_X86_REG_ESI,
                                       UC_X86_REG_EDI, UC_X86_REG_EBP)
        uc = self.uc
        ids = {"eax": UC_X86_REG_EAX, "ebx": UC_X86_REG_EBX, "ecx": UC_X86_REG_ECX, "edx": UC_X86_REG_EDX,
               "esi": UC_X86_REG_ESI, "edi": UC_X86_REG_EDI, "ebp": UC_X86_REG_EBP, "esp": UC_X86_REG_ESP}
        for r, v in REGS.items():
            uc.reg_write(ids[r], v)
        uc.reg_write(UC_X86_REG_ECX, this)
        uc.reg_write(UC_X86_REG_EFLAGS, FLAGS)
        uc.mem_write(esp - 0x100, b"\xCC" * 0x200)
        if route == "engine":
            begin, ret = ENGINE[port], SENT
            esp -= 4 + 4 * len(args)
            uc.mem_write(esp, struct.pack(f"<{1 + len(args)}I", ret, *[a & 0xFFFFFFFF for a in args]))
        else:
            begin = TBASE + self.rig["callers"][port][route]
            ret = begin + 5
            esp -= 4 * len(args)
            if args:
                uc.mem_write(esp, struct.pack(f"<{len(args)}I", *[a & 0xFFFFFFFF for a in args]))
        uc.reg_write(UC_X86_REG_ESP, esp)
        self.ret = ret
        uc.emu_start(begin, ret if until is None else until, count=200000)
        assert self.error is None, self.error
        out = {r: uc.reg_read(i) for r, i in ids.items()}
        out["eip"], out["eflags"] = uc.reg_read(UC_X86_REG_EIP), uc.reg_read(UC_X86_REG_EFLAGS)
        out["stack"] = bytes(uc.mem_read(out["esp"], 0x40))
        return out


def _routes(rig, port):
    return list(range(len(rig["callers"][port]))) + ["engine"]


def test_the_rig_runs_the_official_bytes(rig):
    """What the Unicorn half stands on: thinker.dll is relocated (its ports' pointers follow TBASE), Thinker has
    exactly the direct call sites the resolver counted, and the symbols are the DLL's own."""
    for i, n in enumerate(DIRECT_CALLERS):
        assert len(rig["callers"][i]) == n, f"{PORT_KEYS[i]}: {len(rig['callers'][i])} direct call sites, expected {n}"
    m = Machine(rig, hooked=False)
    for port, head in zip(m.ports, rig["table"]["heads"]):
        assert bytes(m.uc.mem_read(port, len(head))) == head
    assert m.r32(TBASE + rig["table"]["show"]) == F_SLIDE_SHOW and m.r32(TBASE + rig["table"]["hide"]) == F_SLIDE_HIDE


def test_fakes_pop_what_the_engine_pops(rig):
    """Each fake engine function pops what the clean exe's own function pops, read from its `ret`."""
    for va, pop in POPS.items():
        assert _ret_pop_cached(rig["exe"], va) == pop, f"{va:#x}"


@pytest.mark.parametrize("port", [0, 1, 2])
def test_every_caller_passes_the_hook_once_and_reaches_the_port_untouched(rig, port):
    """From EVERY direct call site Thinker has, and from the engine's entry through its jump: the port's hooks run
    exactly once, and at the port's next instruction every register, EFLAGS and the caller's stack are what an
    unhooked run leaves there."""
    n = len(rig["table"]["heads"][port])
    this = MAPWIN
    args = (11, 13, 1) if port == 2 else ()
    for route in _routes(rig, port):
        base = Machine(rig, hooked=False)
        want = base.start(port, route, this, args, until=base.ports[port] + n)
        m = Machine(rig)
        got = m.start(port, route, this, args, until=m.ports[port] + n)
        assert got == want, f"{PORT_KEYS[port]} via {route}"
        assert want["eip"] == base.ports[port] + n and want["ecx"] == this
        assert m.ran("thinkerport", "PortEnter") == 1 and m.hits["PortLeave"] == 0, route
        # (this call is the machine's first of the port: its one log line was written inside it -- and still every
        # register, EFLAGS and the stack compared above are an unhooked run's, and the last error is the caller's)
        assert m.lines == [FIRST_RUN[port]] and m.last_error == LAST_ERROR == base.last_error and not base.lines, route
        for name, _, _ in m.hooks[port]:
            assert m.hits[name] == 1, f"{name} via {route}"
        for other, hooks in m.hooks.items():
            if other != port:
                assert all(m.hits[name] == 0 for name, _, _ in hooks)
        assert m.depth() == 0 and not m.calls


# ---- the arming thread only ---------------------------------------------------------------------------------------------

def _would_act(m, port):
    """The state in which every consumer's hook of `port` acts when it runs."""
    if port == 0:
        m.w32(CONTROL_TURN_MOVE, 1)
        m.w32(CUR_VEH, 3)
    elif port == 1:
        m.w32(VEH_COUNT, 4)
        m.w32(CUR_VEH, 2)
        m.w32(MOVE_MODE, 1)
        m.uc.mem_write(VEHS + 2 * VEH_SIZE, struct.pack("<hh", 10, 12))
        m.w32(STATUS_WIN + INFO_TILE_X, 4)
        m.w32(STATUS_WIN + INFO_TILE_Y, 12)
    else:
        _dest_line(m)
        m.flag("modernctl", "g_hoverOwned", 1)
        m.flag("modernctl", "g_inLeftClick", 1)
        m.flag("modernctl", "g_camOk", 1)
        m.w32(m.sym["modernctl"]["g_clickKeepsView"], 1)


@pytest.mark.parametrize("port", [0, 1, 2])
def test_a_call_from_another_thread_reaches_the_port_with_no_hook(rig, port):
    """A call of a hooked port on any thread but the arming one, in the state where every hook would act: at the
    port's next instruction every register, EFLAGS and the stack (the caller's return address unswapped) are what an
    UNHOOKED run leaves there; no consumer hook ran, nothing they write changed, and no call is on record."""
    n = len(rig["table"]["heads"][port])
    args = (11, 13, 1) if port == 2 else ()
    for route in (0, "engine"):
        base = Machine(rig, hooked=False)
        _would_act(base, port)
        want = base.start(port, route, MAPWIN, args, until=base.ports[port] + n)
        m = Machine(rig)
        _would_act(m, port)
        m.tid = OTHER_TID
        got = m.start(port, route, MAPWIN, args, until=m.ports[port] + n)
        assert got == want, f"{PORT_KEYS[port]} via {route}"
        assert m.hits["PortEnter"] == 1 and m.hits["PortLeave"] == 0, "the stub ran, and went straight on"
        assert all(m.hits[name] == 0 for hooks in m.hooks.values() for name, _, _ in hooks)
        assert m.depth() == 0 and not m.calls
        assert not m.lines and _ran_flags(m) == [0, 0, 0], "another thread's call is not the hook's first run"
        assert m.r32(m.sym["update"]["g_turnBegan"]) == 0 and m.r32(MOVE_MODE) == base.r32(MOVE_MODE)
        assert m.r32(DEST_LINE_VEH) == base.r32(DEST_LINE_VEH)
        # the same machine, the arming thread: the hooks are in
        m.tid = MAIN_TID
        m.start(port, route, MAPWIN, args, until=m.ports[port] + n)
        assert all(m.hits[name] == 1 for name, _, _ in m.hooks[port]), route
        assert m.lines == [FIRST_RUN[port]], "... and its line is this call's"


# ---- the one line a port writes when its hooks first run ------------------------------------------------------------

def _ran_flags(m) -> list[int]:
    return list(struct.unpack("<3i", m.uc.mem_read(m.sym["thinkerport"]["g_ran"], 12)))


def test_each_port_says_once_that_its_hook_ran(rig):
    """One machine, every port called three times by different routes on the arming thread: each port's line is
    written exactly once, in its FIRST call, names that port and says the function is Thinker's own; a call of one
    port never writes another's.  The thread's last error is the caller's after every call."""
    m = Machine(rig)
    assert m.lines == [] and _ran_flags(m) == [0, 0, 0]
    want = []
    for port in (1, 0, 2):
        args = (11, 13, 1) if port == 2 else ()
        n = len(rig["table"]["heads"][port])
        for k, route in enumerate((0, "engine", len(rig["callers"][port]) - 1)):
            m.last_error = LAST_ERROR + k
            m.start(port, route, MAPWIN, args, until=m.ports[port] + n)
            if k == 0:
                want.append(FIRST_RUN[port])
            assert m.lines == want, (port, route)
            assert m.last_error == LAST_ERROR + k, "the last error is put back after the line"
            assert _ran_flags(m) == [int(FIRST_RUN[p] in want) for p in range(3)]
    assert m.lines == [FIRST_RUN[1], FIRST_RUN[0], FIRST_RUN[2]] and m.hits["PortEnter"] == 9
    for port, line in enumerate(FIRST_RUN):
        name = ("Console_human_turn", "Console_veh_turn", "MapWin_set_center")[port]
        assert f"Thinker's own {name} " in line and f"not the engine's 0x{ENGINE[port]:X}" in line
        assert line.startswith("[uimod] thinkerport: the entry hook of ") and line.endswith(")\n") and line.count("\n") == 1
        assert not re.search(r"confirmed|seen in (the )?game|verified", line, re.I)
    assert len(set(FIRST_RUN)) == 3
    # the lines are the source's, written by PortEnter on the arming thread only, the flag set before the call
    src = (SRC / "thinkerport.cpp").read_text(encoding="utf-8")
    for line in FIRST_RUN:
        text = "".join(re.findall(r'"((?:[^"\\\n]|\\.)*)"', src[src.index("void FirstRunLine(int port)"):src.index("// At a port's entry.")]))
        assert line.replace("\n", "\\n") in text
    enter = src[src.index("void __cdecl PortEnter(int port, void* self, void** slot)"):]
    enter = enter[:enter.index("\n}\n")]
    a = enter.index("if (GetCurrentThreadId() != g_thread) return;")
    b = enter.index("if (!g_ran[port]) {", a)
    c = enter.index("g_ran[port] = 1;", b)
    d = enter.index("FirstRunLine(port);", c)
    assert a < b < c < d < enter.index("while (g_depth > 0") and src.count("FirstRunLine(") == 2
    assert re.search(r"const DWORD err = GetLastError\(\);\s*UimodLog\(kLine\[port\]\);\s*SetLastError\(err\);", src)


def test_a_call_whose_leave_is_awaited_still_writes_the_line_once(rig):
    """The hover line's enter hook asks for its leave: set_center's first call has its return address swapped AND
    writes the line; the leave, and a second call, write nothing more."""
    m = Machine(rig)
    _dest_line(m)
    m.flag("modernctl", "g_hoverOwned", 1)
    for k in range(2):
        r = m.start(2, "engine", MAPWIN, (30 + k, 14, 1))
        assert r["eip"] == m.ret and m.hits["PortLeave"] == k + 1 and m.depth() == 0
        assert m.lines == [FIRST_RUN[2]] and m.last_error == LAST_ERROR


def test_another_threads_call_leaves_a_pending_leave_alone(rig):
    """The arming thread is INSIDE set_center with its leave pending (the hover line holds the overlay's unit) when
    another thread calls the port, on a stack ABOVE the pending call's -- where a call of the arming thread's own
    would finish the pending one as abandoned. The other thread's call runs to its end with no hook: the pending
    call stays on record, its held value stays held, its frame is untouched. The arming thread's call then returns
    through its leave exactly once and the unit is back."""
    m = Machine(rig)
    tp = m.sym["thinkerport"]
    _dest_line(m)
    m.flag("modernctl", "g_hoverOwned", 1)
    m.stop_after = 1                                       # stopped inside the port: back from TutWin_reset
    inside = m.start(2, "engine", MAPWIN, (30, 14, 1))
    main_ret = m.ret
    assert TBASE <= inside["eip"] < TBASE + len(rig["thinker"]) and m.r32(DEST_LINE_VEH) == HELD and m.depth() == 1
    saved = m.uc.context_save()
    frames = bytes(m.uc.mem_read(tp["g_frames"], 16 * 16))
    hits = dict(m.hits)

    m.tid, m.stop_after, m.calls = OTHER_TID, None, []
    other = m.start(2, 0, MAPWIN, (31, 15, 1), esp=STACK_TOP + 0x8000)
    assert other["eip"] == m.ret and other["esp"] == STACK_TOP + 0x8000, "the other thread's call returned to its caller"
    assert m.hits == {**hits, "PortEnter": 2}, "the stub asked once more; no enter hook, no leave"
    assert m.depth() == 1 and bytes(m.uc.mem_read(tp["g_frames"], 16 * 16)) == frames
    assert m.r32(DEST_LINE_VEH) == HELD and (m.r32(CENTRE_X), m.r32(CENTRE_Y)) == (31, 15)

    m.tid, m.calls = MAIN_TID, []
    m.uc.context_restore(saved)
    from unicorn.x86_const import UC_X86_REG_EIP
    m.uc.emu_start(inside["eip"], main_ret, count=200000)
    assert m.error is None, m.error
    assert m.uc.reg_read(UC_X86_REG_EIP) == main_ret and m.depth() == 0
    assert m.r32(DEST_LINE_VEH) == 5 and (m.hits["hover_left"], m.hits["PortLeave"]) == (1, 1)
    assert m.hits["hover"] == 1 and not m.called(F_DRAW_MY_DEST)


# ---- the update prompt's turn start ---------------------------------------------------------------------------------

def test_the_turn_start_is_raised_for_every_caller(rig):
    for route in _routes(rig, 0):
        m = Machine(rig)
        g = m.sym["update"]["g_turnBegan"]
        assert m.r32(g) == 0
        m.start(0, route, MAPWIN, until=m.ports[0] + len(rig["table"]["heads"][0]))
        assert m.r32(g) == 1 and m.ran("update", "OnThinkerHumanTurn") == 1, route
    m = Machine(rig)
    m.start(1, "engine", MAPWIN, until=m.ports[1] + len(rig["table"]["heads"][1]))
    assert m.r32(m.sym["update"]["g_turnBegan"]) == 0, "Console_veh_turn is not a turn start"
    assert m.ran("update", "OnThinkerHumanTurn") == 0


# ---- hudsync (a): a resumed turn with a pending unit enters move mode -------------------------------------------------

@pytest.mark.parametrize("ctm", [0, 1])
@pytest.mark.parametrize("mp", [0, 1])
@pytest.mark.parametrize("editor", [0, 0x80])
@pytest.mark.parametrize("veh", [-1, 0, 3])
def test_resumed_turn_enters_move_mode(rig, ctm, mp, editor, veh):
    """The engine-side stub's rule, at the port's entry: ControlTurnMove set, single player, not the scenario
    editor, a unit pending -> MoveMode = 1. Then Thinker's REAL function runs on: its move-mode test sends it to
    Console_set_move(1) exactly when the rule held (else, with a turn in progress, into its own Console_set_view)."""
    want = bool(ctm and not mp and not editor and veh >= 0)
    for route in (0, "engine"):
        m = Machine(rig)
        m.w32(CONTROL_TURN_MOVE, ctm)
        m.w32(MULTIPLAYER, mp)
        m.w32(GAME_STATE, editor | 0x400)
        m.w32(CUR_VEH, veh)
        m.stop_after = 2                                   # WorldWin_set_world_map, then the branch's first call
        m.start(0, route, MAPWIN)
        assert m.ran("hudsync", "OnThinkerHumanTurn") == 1, "the rule is the hook's: it ran, once, whatever it decided"
        assert m.r32(MOVE_MODE) == (1 if want else 0)
        assert m.calls[0][0] == F_SET_WORLD_MAP, "the port's opening block is the one the fix was measured against"
        assert m.r32(GAME_STATE) == editor, "the opening block cleared bit 0x400 and nothing else"
        if want:
            assert m.calls[1][:2] == (F_SET_MOVE, MAPWIN) and m.calls[1][2][0] == 1
        elif ctm:
            assert len(m.calls) == 2 and m.calls[1][0] != F_SET_MOVE, "view mode: Thinker's own Console_set_view runs"


def test_without_the_hook_the_resumed_turn_stays_in_view_mode(rig):
    """The base-game behaviour the fix changes, on the same bytes: unhooked, a resumed turn goes to set_view."""
    m = Machine(rig, hooked=False)
    m.w32(CONTROL_TURN_MOVE, 1)
    m.w32(CUR_VEH, 3)
    m.stop_after = 2
    m.start(0, "engine", MAPWIN)
    assert m.calls[0][0] == F_SET_WORLD_MAP and m.calls[1][0] != F_SET_MOVE and m.r32(MOVE_MODE) == 0


# ---- hudsync (b): the HUD unit panel follows the unit awaiting orders -------------------------------------------------

@pytest.mark.parametrize("stale", [True, False])
def test_unit_panel_follows_the_unit_at_veh_turn(rig, stale):
    for route in (0, "engine"):
        m = Machine(rig)
        m.w32(VEH_COUNT, 4)
        m.w32(CUR_VEH, 2)
        m.w32(MOVE_MODE, 1)
        m.uc.mem_write(VEHS + 2 * VEH_SIZE, struct.pack("<hh", 10, 12))
        m.w32(STATUS_WIN + INFO_TILE_X, 4 if stale else 10)
        m.w32(STATUS_WIN + INFO_TILE_Y, 12)
        m.start(1, route, MAPWIN, until=m.ports[1] + len(rig["table"]["heads"][1]))
        assert m.ran("hudsync", "OnThinkerVehTurn") == 1
        if stale:
            assert [(c[0], c[1]) for c in m.calls] == [(F_STATUS_SET_LOC, STATUS_WIN), (F_STATUS_REDRAW, STATUS_WIN)]
            assert m.calls[0][2][:2] == (10, 12)
        else:
            assert not m.calls, "the panel already shows the unit's tile"


# ---- the camera option ----------------------------------------------------------------------------------------------

def _map(m, cx=20, cy=22):
    m.w32(CENTRE_X, cx)
    m.w32(CENTRE_Y, cy)


@pytest.mark.parametrize("in_click,option,cam_ok", [(1, 1, 1), (1, 0, 1), (0, 1, 1), (1, 1, 0)])
def test_click_keeps_view(rig, in_click, option, cam_ok):
    """Inside the map's left-click handler with the option on, the port gets the map's CURRENT centre: Thinker's
    real function then finds the centre unchanged and does not redraw the map. Otherwise it recentres as asked.
    cam_ok = 0: the camera install reported both options off AFTER this hook was registered (a later base-site
    write failed; a port hook cannot be taken back) -- the hook still runs, and does not act."""
    keep = bool(in_click and option and cam_ok)
    for route in (0, len(rig["callers"][2]) - 1, "engine"):
        m = Machine(rig)
        _map(m)
        m.flag("modernctl", "g_inLeftClick", in_click)
        m.flag("modernctl", "g_camOk", cam_ok)
        m.w32(m.sym["modernctl"]["g_clickKeepsView"], option)
        r = m.start(2, route, MAPWIN, (30, 14, 1))
        assert r["eip"] == m.ret and m.ran("modernctl", "OnThinkerSetCenterCamera") == 1
        assert bool(m.called(F_DRAW_MAP)) == (not keep), route
        assert (m.r32(CENTRE_X), m.r32(CENTRE_Y)) == ((20, 22) if keep else (30, 14))
        assert len(m.called(F_TUT_RESET)) == 1, "the rest of set_center still runs"
        assert all(r[k] == REGS[k] for k in ("ebx", "esi", "edi", "ebp"))


def _run_stub(m, stub: str, this=MAPWIN, args=()):
    """Runs a naked stub of modernctl.cpp as the engine reaches it (ecx = this, the stack arguments above the
    return address) up to the first engine function it goes on to; answers (that function, ecx, its stack)."""
    from unicorn.x86_const import UC_X86_REG_ESP, UC_X86_REG_ECX
    seen = []
    m.calls, m.stop_after = [], 1
    for va in (F_CONSOLE_CENTER, MAPWIN_SET_CENTER + 5):
        m.on_call[va] = lambda mm, va=va: seen.append(
            (va, mm.uc.reg_read(UC_X86_REG_ECX), struct.unpack("<8I", mm.uc.mem_read(mm.uc.reg_read(UC_X86_REG_ESP), 32))))
    esp = STACK_TOP - 0x400 - 4 * (1 + len(args))
    m.uc.mem_write(esp, struct.pack(f"<{1 + len(args)}I", SENT, *[a & 0xFFFFFFFF for a in args]))
    m.uc.reg_write(UC_X86_REG_ESP, esp)
    m.uc.reg_write(UC_X86_REG_ECX, this)
    m.uc.emu_start(m.sym["modernctl"][stub], SENT, count=2000)
    return seen, m.uc.reg_read(UC_X86_REG_ESP) - esp


@pytest.mark.parametrize("cam_ok", [1, 0])
def test_without_thinker_the_camera_stubs_do_not_act_once_both_options_are_reported_off(rig, cam_ok):
    """The same rule on the engine's own sites (no Thinker), by the built stubs' real bytes.  StubSetCenter, written
    at the engine's entry before a later base-site write failed, and StubBaseCenter, written at the first base site
    before the second was refused: with g_camOk clear (the install's line says both camera options are disabled)
    the click recentres as asked and the base screen's close recentres; with it set both options are in force."""
    mc = rig["sym"]["modernctl"]
    # Click Keeps View: StubSetCenter(this, x, y, flag), in the left-click handler with the option on
    m = Machine(rig, hooked=False)
    _map(m)
    m.flag("modernctl", "g_inLeftClick", 1)
    m.flag("modernctl", "g_camOk", cam_ok)
    m.w32(mc["g_clickKeepsView"], 1)
    m.w32(mc["g_setCenterResume"], MAPWIN_SET_CENTER + 5)
    seen, _ = _run_stub(m, "StubSetCenter", args=(30, 14, 1))
    (va, ecx, stack), = seen
    # at the resume point: ebx, ecx, ebp pushed (the displaced bytes), then the return address and x, y, flag
    assert va == MAPWIN_SET_CENTER + 5 and ecx == MAPWIN and stack[1] == MAPWIN and stack[3] == SENT
    assert stack[4:7] == ((20, 22, 1) if cam_ok else (30, 14, 1))
    # Base Close Keeps View: StubBaseCenter() in place of `call Console_center`
    for option in (1, 0):
        m = Machine(rig, hooked=False)
        m.flag("modernctl", "g_camOk", cam_ok)
        m.w32(mc["g_baseKeepsView"], option)
        m.w32(mc["g_consoleCenter"], F_CONSOLE_CENTER)
        seen, moved = _run_stub(m, "StubBaseCenter")
        assert [s[0] for s in seen] == ([] if cam_ok and option else [F_CONSOLE_CENTER]), (cam_ok, option)
        assert moved == 4 and (not seen or seen[0][2][0] == SENT), "it returns to the site, or Console_center does"
    # and the install: one flag, set from the camera install's result, which both stubs and Thinker's port hook ask
    src = (SRC / "modernctl.cpp").read_text(encoding="utf-8")
    assert "return g_camOk && g_clickKeepsView && g_inLeftClick ? 1 : 0;" in src
    assert src.count("call KeepView") == 1 and "if (g_inLeftClick && KeepView(args[0], args[1])) {" in src
    base = src[src.index("__declspec(naked) void StubBaseCenter()"):]
    base = base[:base.index("\n}\n")]
    assert re.search(r"cmp  byte ptr \[g_camOk\], 0[^\n]*\n\s*je   orig\n\s*cmp  byte ptr \[g_baseKeepsView\], 0\n\s*jne  skip\n"
                     r"\s*orig:\n\s*jmp  dword ptr \[g_consoleCenter\]\n\s*skip:\n\s*ret\n", base)
    assert src.count("g_camOk = cam == kCamOk;") == 1 and len(re.findall(r"(?<!bool )g_camOk = ", src)) == 1


def test_the_port_returns_to_its_caller_with_its_arguments_popped(rig):
    for route in _routes(rig, 2):
        m = Machine(rig)
        _map(m)
        esp0 = STACK_TOP - 0x400
        r = m.start(2, route, MAPWIN, (30, 14, 1), esp=esp0)
        assert r["eip"] == m.ret and r["esp"] == esp0, route


# ---- the hover line ---------------------------------------------------------------------------------------------------

def _dest_line(m, veh=5, owner=1):
    """The overlay shows unit `veh`'s route and the unit is the map owner's: set_center clears and redraws it."""
    _map(m)
    m.w32(DEST_LINE_VEH, veh)
    m.w32(MAP_OWNER, owner)
    m.uc.mem_write(VEHS + veh * VEH_SIZE + 0x0E, bytes([owner]))


def test_unhooked_set_center_clears_and_redraws_the_route(rig):
    """What the pair stands aside from: Thinker's real function fills the overlay and calls draw_my_dest(unit)."""
    m = Machine(rig, hooked=False)
    _dest_line(m)
    m.start(2, "engine", MAPWIN, (30, 14, 1))
    fill, dest = m.called(F_GWIN_FILL), m.called(F_DRAW_MY_DEST)
    assert len(fill) == 1 and fill[0][2][0] == 9 and len(dest) == 1 and dest[0][2][0] == 5


@pytest.mark.parametrize("owned", [True, False])
@pytest.mark.parametrize("moved", [True, False])
def test_hover_line_keeps_the_overlay_through_set_center(rig, owned, moved):
    """While the hover owns the overlay neither call is made, by any caller, and the unit recorded for the overlay
    is back in place when the call returns; while it does not, both calls are made as unhooked."""
    for route in (0, len(rig["callers"][2]) - 1, "engine"):
        m = Machine(rig)
        _dest_line(m)
        m.flag("modernctl", "g_hoverOwned", 1 if owned else 0)
        seen = []
        m.on_call[F_TUT_RESET] = lambda mm: seen.append((mm.r32(DEST_LINE_VEH), mm.depth()))
        r = m.start(2, route, MAPWIN, (30, 14, 1) if moved else (20, 22, 1))
        assert r["eip"] == m.ret and m.r32(DEST_LINE_VEH) == 5 and m.depth() == 0, route
        assert len(m.called(F_GWIN_FILL)) == len(m.called(F_DRAW_MY_DEST)) == (0 if owned else 1)
        assert bool(m.called(F_DRAW_MAP)) == moved, "the map itself is still redrawn when the centre moves"
        assert seen == [(HELD, 1) if owned else (5, 0)]
        assert m.ran("modernctl", "OnThinkerSetCenterHover") == 1
        assert (m.ran("modernctl", "OnThinkerSetCenterLeft"), m.hits["PortLeave"]) == (1 if owned else 0, 1 if owned else 0)
        assert all(r[k] == REGS[k] for k in ("ebx", "esi", "edi", "ebp"))


def test_hover_line_keeps_a_value_written_during_the_call(rig):
    """The engine's writers of the recorded unit win: a value written while the hook holds it is not put back."""
    m = Machine(rig)
    _dest_line(m)
    m.flag("modernctl", "g_hoverOwned", 1)
    m.on_call[F_DRAW_MAP] = lambda mm: mm.w32(DEST_LINE_VEH, 7)
    m.start(2, "engine", MAPWIN, (30, 14, 1))
    assert m.r32(DEST_LINE_VEH) == 7 and not m.called(F_DRAW_MY_DEST)


@pytest.mark.parametrize("shown", [-1, HELD])
def test_hover_line_leaves_no_route_alone(rig, shown):
    """No route shown (the engine's -1), or the value an outer call already holds: nothing to hold, no leave."""
    m = Machine(rig)
    _dest_line(m)
    m.w32(DEST_LINE_VEH, shown)
    m.flag("modernctl", "g_hoverOwned", 1)
    m.start(2, "engine", MAPWIN, (30, 14, 1))
    assert m.r32(DEST_LINE_VEH) == shown & 0xFFFFFFFF and m.hits["hover_left"] == 0 and not m.called(F_GWIN_FILL)


def test_hover_line_ignores_another_map_window(rig):
    """Only the main map's set_center reads the overlay's unit (Thinker: `if (This == MapWin)`)."""
    m = Machine(rig)
    _dest_line(m)
    m.flag("modernctl", "g_hoverOwned", 1)
    other = 0x7D0000
    m.w32(other + 0x1DD9C, 20)
    m.w32(other + 0x1DDA0, 22)
    m.start(2, "engine", other, (30, 14, 1))
    assert m.r32(DEST_LINE_VEH) == 5 and m.hits["hover_left"] == 0 and not m.called(F_GWIN_FILL)


def test_a_call_that_never_returned_is_finished_at_the_next_entry(rig):
    """A set_center whose stack was unwound (it never returned): its leave hook runs when the port is next entered
    at or above that stack address, before the new call's hooks -- the held value does not outlive it."""
    m = Machine(rig)
    _dest_line(m)
    m.flag("modernctl", "g_hoverOwned", 1)
    m.stop_after = 1                                       # abandon the first call inside TutWin_reset
    m.start(2, "engine", MAPWIN, (30, 14, 1))
    assert m.r32(DEST_LINE_VEH) == HELD and m.depth() == 1
    m.stop_after, m.calls = None, []
    seen = []
    m.on_call[F_TUT_RESET] = lambda mm: seen.append((mm.r32(DEST_LINE_VEH), mm.depth(), mm.hits["hover_left"]))
    r = m.start(2, "engine", MAPWIN, (30, 14, 1))
    assert seen == [(HELD, 1, 1)], "the stale call's leave ran first; the new call then holds the value itself"
    assert r["eip"] == m.ret and m.r32(DEST_LINE_VEH) == 5 and m.depth() == 0 and m.hits["hover_left"] == 2


def test_more_pending_calls_than_frames_run_their_leave_at_once(rig):
    """With the frame list full a call's leave hooks run before the port instead of after it: the hover line's
    stand-aside is lost for that one call (as without the hook), and nothing is left held or swapped."""
    m = Machine(rig)
    _dest_line(m)
    m.flag("modernctl", "g_hoverOwned", 1)
    tp = m.sym["thinkerport"]
    for k in range(16):                                    # sixteen pending outer calls (higher on the stack)
        m.uc.mem_write(tp["g_frames"] + 16 * k, struct.pack("<IIII", STACK_TOP - 0x100 - 8 * k, SENT + 0x100, 1, 0))
    m.w32(tp["g_depth"], 16)
    r = m.start(2, "engine", MAPWIN, (30, 14, 1))
    assert r["eip"] == m.ret and m.depth() == 16 and m.hits["PortLeave"] == 0 and m.hits["hover_left"] == 1
    assert m.r32(DEST_LINE_VEH) == 5 and len(m.called(F_DRAW_MY_DEST)) == 1


# ---- the slide rails ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("enter,cell,thunk,engine", [(1, "show", THUNK_SHOW, F_SLIDE_SHOW),
                                                      (0, "hide", THUNK_HIDE, F_SLIDE_HIDE)])
def test_thinkers_base_screen_handler_slides_through_its_pointer(rig, enter, cell, thunk, engine):
    """Thinker's real BaseWin_on_status makes its one slide call through its pointer with (the window, 0): what
    the engine's own call site passes, so the rail thunk the pointer now holds gets the window it arms the rails on.
    Unchanged, the same call lands on the engine's function."""
    win = BASEWIN_IFACE - GRAPHICWIN_SIZE
    for repointed in (False, True):
        m = Machine(rig, hooked=False)
        if repointed:
            m.w32(TBASE + rig["table"]["show"], THUNK_SHOW)
            m.w32(TBASE + rig["table"]["hide"], THUNK_HIDE)
        from unicorn.x86_const import UC_X86_REG_ESP, UC_X86_REG_ECX, UC_X86_REG_EIP
        esp = STACK_TOP - 0x400
        m.uc.mem_write(esp, struct.pack("<II", SENT, enter))
        m.uc.reg_write(UC_X86_REG_ESP, esp)
        m.uc.reg_write(UC_X86_REG_ECX, BASEWIN_IFACE)
        m.uc.emu_start(TBASE + rig["table"]["on_status"], SENT, count=400000)
        assert m.error is None, m.error
        assert m.uc.reg_read(UC_X86_REG_EIP) == SENT and m.uc.reg_read(UC_X86_REG_ESP) == esp + 8
        slides = [c for c in m.calls if c[0] in (thunk, engine, THUNK_SHOW, THUNK_HIDE, F_SLIDE_SHOW, F_SLIDE_HIDE)]
        assert [c[0] for c in slides] == [thunk if repointed else engine], f"{cell}: one slide call, through the pointer"
        assert slides[0][2][:2] == (win, 0)


def _mapped(exe) -> bytes:
    import pefile
    pe = pefile.PE(str(exe), fast_load=True)
    assert pe.OPTIONAL_HEADER.ImageBase == ENGINE_LO
    return bytes(pe.get_memory_mapped_image())


@pytest.fixture(scope="module")
def baked_image(baked_exe) -> bytes:
    """The baked exe as the loader maps it (conftest's shared build, read only)."""
    return _mapped(baked_exe)


@pytest.fixture(scope="module")
def baked_thinker_image(baked_thinker_exe) -> bytes:
    """The PRACX + Thinker bake as the loader maps it (conftest's shared build, read only)."""
    return _mapped(baked_thinker_exe)


def _rail_thunk(image: bytes, va: int, lead: int, callee: int) -> dict:
    """One baked rail thunk's own operands, read from its bytes (patches.yaml thunk_popup_railshow / _railhide: `lead`
    bytes of unconditional disarm, then the wrapper both share): the scale it tests, the gate flag and window
    pointer it arms for the length of the slide, where it saves the pointer, and the engine function it wraps."""
    b = image[va - ENGINE_LO + lead:va - ENGINE_LO + lead + 100]
    u = lambda o: struct.unpack_from("<I", b, o)[0]                                             # noqa: E731
    t = {"va": va, "len": lead + 100, "scale": u(1), "active": u(12), "winbuf": u(30), "save": u(36)}
    assert b[0] == 0xA1 and b[5:12] == bytes.fromhex("83F8107E54833D") and b[16:28] == bytes.fromhex("00754B8B442404" "0544040000")
    assert b[28:30] == b"\x8B\x0D" and b[34:36] == b"\x89\x0D" and b[40] == 0xA3 and u(41) == t["winbuf"]
    assert b[45:47] == b"\xC7\x05" and (u(47), u(51)) == (t["active"], 1)
    assert b[55:64] == bytes.fromhex("FF742408FF742408E8") and va + lead + 68 + struct.unpack_from("<i", b, 64)[0] == callee
    assert b[68:73] == bytes.fromhex("83C408C705") and (u(73), u(77)) == (t["active"], 0)
    assert b[81:83] == b"\x8B\x0D" and u(83) == t["save"] and b[87:89] == b"\x89\x0D" and u(89) == t["winbuf"]
    assert b[93:95] == b"\xC3\x68" and u(95) == callee and b[99] == 0xC3
    assert t["scale"] == POPUP_SCALE_NUM and int.from_bytes(b[24:28], "little") == RAIL_WINBUF_OFF
    return t


@pytest.mark.parametrize("g", [16, 22, 40])
@pytest.mark.parametrize("enter,cell,engine", [(1, "show", F_SLIDE_SHOW), (0, "hide", F_SLIDE_HIDE)])
def test_thinkers_base_screen_handler_runs_the_baked_rail_thunks(rig, rails_native, baked_image, enter, cell, engine, g):
    """End to end on the baked exe's image. Thinker's two pointers hold what the REAL InstallSlideRails left in them
    (the native half's run); Thinker's real BaseWin_on_status then makes its one slide call through its pointer and
    lands in the exe's rail thunk, whose REAL bytes run: handed (the window, 0) -- what the exe's own baked call site
    hands it -- it arms the rail gate on that window for the length of the engine's slide (g > 16), calls the
    engine's function with the same two arguments, disarms, and returns to Thinker's handler with the stack even.
    At g <= 16 the thunk is the engine's function and nothing is armed."""
    _handler_runs_the_rail_thunk(rig, rails_native["rails"], baked_image, enter, cell, engine, g)


@pytest.mark.parametrize("g", [16, 25])
@pytest.mark.parametrize("enter,cell,engine", [(1, "show", F_SLIDE_SHOW), (0, "hide", F_SLIDE_HIDE)])
def test_thinkers_base_screen_handler_runs_the_thinker_bakes_rail_thunks(rig, rails_native, baked_thinker_image,
                                                                         baked_image, enter, cell, engine, g):
    """The same, on the image a player with Thinker really runs: the PRACX + Thinker bake (target pracx_thinker),
    with the pointers as the real InstallSlideRails left them on THAT image. The two bakes differ in four sites
    (test_thinker_target_bake.py), none of them here -- which this run does not lean on."""
    r = rails_native["rails_thinker_bake"]
    assert r is not rails_native["rails"] and baked_thinker_image != baked_image, "another image than the plain bake's"
    _handler_runs_the_rail_thunk(rig, r, baked_thinker_image, enter, cell, engine, g)


def _handler_runs_the_rail_thunk(rig, r, baked_image, enter, cell, engine, g):
    """`r`: the real glue's facts on the image `baked_image` is (rails_native)."""
    thunks = {"show": _rail_thunk(baked_image, r["show_thunk_va"], 0, F_SLIDE_SHOW),
              "hide": _rail_thunk(baked_image, r["hide_thunk_va"], 20, F_SLIDE_HIDE)}
    t = thunks[cell]
    assert thunks["show"]["winbuf"] == thunks["hide"]["winbuf"] and thunks["show"]["active"] == thunks["hide"]["active"]
    # the exe's own site: push 0; push <win>; call the thunk -- the contract Thinker's call has to meet
    site = RAIL_SITES[cell] - ENGINE_LO
    assert baked_image[site - 3:site - 1] == b"\x6A\x00" and baked_image[site - 1] in (0x53, 0x56) and baked_image[site] == 0xE8
    assert RAIL_SITES[cell] + 5 + struct.unpack_from("<i", baked_image, site + 1)[0] == t["va"]

    win = BASEWIN_IFACE - GRAPHICWIN_SIZE
    m = Machine(rig, hooked=False, image=baked_image, real=[(x["va"], x["va"] + x["len"]) for x in thunks.values()])
    m.w32(TBASE + rig["table"]["show"], r["show_cell_after"])
    m.w32(TBASE + rig["table"]["hide"], r["hide_cell_after"])
    m.w32(t["scale"], g)
    m.w32(t["winbuf"], 0x12340000)
    m.w32(t["active"], 0)
    m.count("thunk", t["va"])
    during = []
    m.on_call[engine] = lambda mm: during.append((mm.r32(t["winbuf"]), mm.r32(t["active"])))
    from unicorn.x86_const import UC_X86_REG_ESP, UC_X86_REG_ECX, UC_X86_REG_EIP
    esp = STACK_TOP - 0x400
    m.uc.mem_write(esp, struct.pack("<II", SENT, enter))
    m.uc.reg_write(UC_X86_REG_ESP, esp)
    m.uc.reg_write(UC_X86_REG_ECX, BASEWIN_IFACE)
    m.uc.emu_start(TBASE + rig["table"]["on_status"], SENT, count=400000)
    assert m.error is None, m.error
    assert m.uc.reg_read(UC_X86_REG_EIP) == SENT and m.uc.reg_read(UC_X86_REG_ESP) == esp + 8
    assert m.hits["thunk"] == 1, "Thinker's call entered the baked thunk"
    slides = [c for c in m.calls if c[0] in (F_SLIDE_SHOW, F_SLIDE_HIDE)]
    assert [c[0] for c in slides] == [engine] and slides[0][2][:2] == (win, 0), "the engine's slide, with the window"
    armed = g > 16
    assert during == [(win + RAIL_WINBUF_OFF, 1) if armed else (0x12340000, 0)]
    assert m.r32(t["save"]) == (0x12340000 if armed else 0) or not armed
    assert (m.r32(t["winbuf"]), m.r32(t["active"])) == (0x12340000, 0), "disarmed and restored when the slide is over"


def test_the_consumers_register_these_hooks(rig):
    """The Unicorn half installs the consumers' hook functions by name; this ties those names to the registration
    calls in the sources (the native half proves ThinkerPortHook keeps them in the order asked)."""
    want = {"update.cpp": [r"ThinkerPortHook\(kPortHumanTurn, &OnThinkerHumanTurn, nullptr\)"],
            "hudsync.cpp": [r"ThinkerPortHook\(kPortVehTurn, &OnThinkerVehTurn, nullptr\)",
                            r"ThinkerPortHook\(kPortHumanTurn, &OnThinkerHumanTurn, nullptr\)"],
            "modernctl.cpp": [r"ThinkerPortHook\(kPortSetCenter, &OnThinkerSetCenterHover, &OnThinkerSetCenterLeft\)",
                              r"ThinkerPortHook\(kPortSetCenter, &OnThinkerSetCenterCamera, nullptr\)"]}
    total = 0
    for name, pats in want.items():
        src = (SRC / name).read_text(encoding="utf-8")
        for pat in pats:
            assert len(re.findall(pat, src)) == 1, f"{name}: {pat}"
        total += len(re.findall(r"\bThinkerPortHook\(", src))
        assert len(re.findall(r"\bThinkerPortHook\(", src)) == len(pats), f"{name}: a registration this module does not run"
    others = [p.name for p in SRC.glob("*.cpp") if p.name not in want and p.name != "thinkerport.cpp"
              and re.search(r"\bThinkerPortHook\(", p.read_text(encoding="utf-8", errors="replace"))]
    assert not others and total == 5, f"a consumer this module does not run: {others}"
