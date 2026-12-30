"""The five faction-picker entry wrappers (patches.yaml group thinker_picker_build), each with ONE job taken out.

A wrapper is closed over a dead site by test_faction_active_exit.DEAD_SINCE_THINKER_562 on the strength of a test.
That test proves the wrapper's work only if it FAILS when the wrapper stops doing it. This module is the list of
those failures: every job of every wrapper, the one instruction that does it, how the instruction is broken, the
test that has to fail and the words its failure has to carry. test_thinker_picker_mutants.py runs the list.

WHERE AN INSTRUCTION IS comes from the assembler, never from an address written here: a mutant names the
instruction by its own text in scripts/assemble_thinker_picker.py (`line`, with the assembler's symbols in braces),
`layout()` assembles the wrapper the way the bake does and reads the offsets off the result, and the runner checks
the baked image holds exactly those bytes before it changes one. A wrapper that is re-assembled moves its mutants
with it; a job whose instruction is gone fails by name.

TWO PLACES A MUTANT IS RUN.
  E2E   on the booted baked image, with the pinned thinker.dll building the picker (thinker_pick_emu.py, g = 25):
        test_scaling_thinker_picker_e2e.test_scaling_thinker_built_picker_is_the_shipped_picker -- the test the
        closed entries name -- has to fail. Every one of these is a job a closed entry stands on. `at` says when the instruction is broken: "start" (before Thinker's
        build) or "rebuild" (after the build, when Thinker's own list rebuild begins: the build is then clean, so the
        failure is the rebuild's own).
  FLAT  for the jobs Thinker's build never asks of a wrapper at g = 25 -- a gate that keeps the wrapper OFF another
        window, another caller, a second swap, a native-size screen; a way out of the wrapper; the plumbing of the
        dropdown's bracket -- on the baked image mapped flat (flat_emu.py): the named test of
        test_scaling_thinker_picker.py has to fail.

A MUTANT DIES BY ITS OWN WORDS. `dies` is what the failure has to say, the value it saw included, and no other
mutant's failure of the same list may say it (`verdict`): with the expectations of any two exchanged both fail. A test
that fails for some other reason, or by an emulator fault, is no proof of the job.

THE LIST IS COMPLETE AGAINST THE ASSEMBLER: `jobs()` reads, from each wrapper's own source, every instruction that is
not on the short list NOT_A_JOB, and test_thinker_picker_mutants.py fails unless each one is broken by a mutant here
or stands in NOT_MUTATED with its reason. A new store, gate, jump, push or exit in a wrapper therefore arrives with
its mutant, and so does an instruction of a kind no wrapper has today. NOT_A_JOB, and not mutated here: a compare or
test, arithmetic on a register and the calls of popup_scale (the store of the result is the job), and a register
saved, restored or set up -- the displaced engine bytes each wrapper replays among them
(test_scaling_entry_sites_and_displaced_bytes compares those, and the gate tests read every register at the exit).
A COMPARE IS NOT PROVED BY ITS JUMP'S MUTANT: made NOPs, it leaves the jump reading the flags of whatever ran before
it -- at a wrapper's head, the flags it was entered with -- and a gate test entered with the flags that happen to
agree passes (t_tpw_dlginit's latch compare did, while flat_emu let a run inherit the previous run's flags).
test_thinker_picker_mutants.test_the_gate_tests_fail_without_this_compare therefore takes out every compare / test
of every wrapper and requires a gate test to fail by its own assertion with the wrapper entered under flat_emu's
ZF_CLEAR AND under ZF_SET, which between them decide every je / jne / jle / ja the wrappers have both ways.

rebuildA / rebuildB. The engine's FactionPickWin_on_command rebuilds the name list at two places; Thinker's
PickWin_on_button_clicked has ONE rebuild_faction_list for both, so the six rebuild entries of the census
(rebuildA_* and rebuildB_*) stand on the same three "rebuild" mutants.
"""
from __future__ import annotations

import collections
import functools
import re

import assemble_thinker_picker as ASM

E2E_TEST = "test_scaling_thinker_picker_e2e.py::test_scaling_thinker_built_picker_is_the_shipped_picker"
FLAT_MODULE = "test_scaling_thinker_picker.py"
#: the tests that run this list (test_faction_active_exit.py refuses a closed entry when its runner is gone)
RUNNER_E2E = "test_thinker_picker_mutants.py::test_the_picker_test_fails_without_this_job"
RUNNER_FLAT = "test_thinker_picker_mutants.py::test_the_gate_test_fails_without_this_gate"
G = 25

NOP, TAKEN = "nop", "taken"           # the instruction becomes NOPs / a conditional jump becomes unconditional
NEXT_ARG = "next arg"                 # `push dword ptr [esp + 0xc]` pushes the argument one lower ([esp + 8]): the
#                                       stack stays level, so the wrapper still returns and the test can say what it saw

#: wrapper, the job in words, the instruction (assembler text; nth occurrence), how it is broken, when ("start" /
#: "rebuild"), and the words the failure of E2E_TEST must carry (all of them)
Mutant = collections.namedtuple("Mutant", "wrapper job line nth how at dies")
#: the same for FLAT: the test of FLAT_MODULE that must fail, the arguments it is run with, and what it must say
Gate = collections.namedtuple("Gate", "wrapper job line nth how test args dies")


def _m(wrapper, job, line, how, dies, nth=0, at="start"):
    return Mutant(wrapper, job, line, nth, how, at, tuple([dies] if isinstance(dies, str) else dies))


def _g(wrapper, job, line, how, test, args, dies, nth=0):
    return Gate(wrapper, job, line, nth, how, test, tuple(args), tuple([dies] if isinstance(dies, str) else dies))


_FLAGS = "after Thinker's build: latch, build flag, picker active: want (1, 0, 1) got ({}, {}, {})".format
_LATCH = "an engine-built picker clears the latch: latch, build flag: want (0, 0) got (1, 0), the window the engine got {}".format
_BUILD_RAN = "Thinker's own build: 18 windows, 16 buttons, one list, each through its wrapper"
_REBUILD_RAN = "Thinker's own rebuild_faction_list: Dialog_init_3 and ListBox_attach, once each, through the wrappers"
_GOT_LIST = "the list rect the engine got {}".format
_WIN = "thinker window: want (7, 7, 1234, 468) got "          # the native window is (5, 5, 790, 300); g = 25
_ESP = "mov dword ptr [esp + {}], eax".format


def _arrow(x, y, w, h):
    """The failure of the build's button comparison that shows the SECOND drop arrow (id 0x303A; native (764, 153,
    16, 16), the law at g = 25: (1193, 238, 25, 25)) as the engine received it."""
    return "thinker buttons:", f"{ASM.DROP_ID0 + 1}: ({x}, {y}, {w}, {h}, {ASM.PICKWIN})"


_SCR = "mov dword ptr [edx + {}], eax".format

E2E: dict[str, Mutant] = {
    # ---- t_tpw_gwinit: GraphicWin_init on the picker object ----------------------------------------------------
    "gwinit.engine_caller": _m(
        "t_tpw_gwinit", "the engine build's own call is known by its return address and left alone",
        "jne foreign", TAKEN, _LATCH((10, 10, 1928, 731))),
    "gwinit.latch_clear": _m(
        "t_tpw_gwinit", "an engine-built picker clears the latch", "mov dword ptr [{g_tpw}], 0", NOP,
        _LATCH((7, 7, 1234, 468))),
    "gwinit.foreign_caller": _m(
        "t_tpw_gwinit", "any other caller of the picker object is a build the engine did not make",
        "jne foreign", NOP, _FLAGS(0, 0, 0)),
    "gwinit.latch_set": _m("t_tpw_gwinit", "sets the latch", "mov dword ptr [{g_tpw}], 1", NOP, _FLAGS(0, 1, 1)),
    "gwinit.build_flag": _m(
        "t_tpw_gwinit", "sets g_faction_build_active (thunk_factionwin_button scales the buttons while it is set)",
        "mov dword ptr [{g_faction_build_active}], 1", NOP, _arrow(764, 153, 16, 16)),
    "gwinit.active_flag": _m("t_tpw_gwinit", "sets g_faction_active",
                             "mov dword ptr [{g_faction_active}], 1", NOP, _FLAGS(1, 0, 0)),
    "gwinit.x": _m("t_tpw_gwinit", "the window's x = floor(5 * g/16)", _ESP(4), NOP, _WIN + "(5, 7, 1234, 468)"),
    "gwinit.y": _m("t_tpw_gwinit", "the window's y", _ESP(8), NOP, _WIN + "(7, 5, 1234, 468)"),
    "gwinit.w": _m("t_tpw_gwinit", "the window's width", _ESP("0xc"), NOP, _WIN + "(7, 7, 790, 468)"),
    "gwinit.h": _m("t_tpw_gwinit", "the window's height", _ESP("0x10"), NOP, _WIN + "(7, 7, 1234, 300)"),
    # ---- t_tpw_button: BaseButton_init, the seven drop arrows --------------------------------------------------
    "button.drop_id": _m(
        "t_tpw_button", "a drop arrow (ids 0x3039..0x303F) is taken out of the plain button scaler",
        "ja chain", TAKEN, _arrow(1193, 239, 25, 25)),            # the plain scaler: floor(153 * 25/16), off its row
    "button.row_y": _m("t_tpw_button", "a drop arrow's y rides its row (faction_drop_rect)", _ESP("0x10"), NOP,
                       _arrow(1193, 153, 25, 25)),
    "button.x": _m("t_tpw_button", "a drop arrow's x", _ESP("0xc"), NOP, _arrow(764, 238, 25, 25)),
    "button.w": _m("t_tpw_button", "a drop arrow's width", _ESP("0x14"), NOP, _arrow(1193, 238, 16, 25)),
    "button.h": _m("t_tpw_button", "a drop arrow's height", _ESP("0x18"), NOP, _arrow(1193, 238, 25, 16)),
    # ---- t_tpw_dlginit: Dialog_init_3 on the list --------------------------------------------------------------
    # (a list rect that ends too high, or the native one, is too short for seven scaled rows: the engine adds a
    #  scroll bar, and the build is caught by its window / button count before its geometry is compared)
    "dlginit.left": _m("t_tpw_dlginit", "the scaled list rect's left", _SCR(0), NOP,
                       "thinker list_rect: want (525, 209, 1190, 412) got (0, 209, 1190, 412)"),
    "dlginit.top": _m("t_tpw_dlginit", "the scaled list rect's top", _SCR(4), NOP,
                      "thinker list_rect: want (525, 209, 1190, 412) got (525, 0, 1190, 412)"),
    "dlginit.right": _m("t_tpw_dlginit", "the scaled list rect's right", _SCR(8), NOP,
                        "thinker list_rect: want (525, 209, 1190, 412) got (525, 209, 0, 412)"),
    "dlginit.bottom": _m("t_tpw_dlginit", "the scaled list rect's bottom", _SCR(12), NOP,
                         (_BUILD_RAN, _GOT_LIST((525, 209, 1190, 0)))),
    "dlginit.repoint": _m(
        "t_tpw_dlginit", "the engine is handed the scaled copy, not the native field",
        "mov dword ptr [esp + 4], {g_faction_scratch_rect}", NOP,
        (_BUILD_RAN, _GOT_LIST((336, 134, 762, 264)))),
    # ---- t_tpw_attach: ListBox_attach on the list --------------------------------------------------------------
    "attach.build_flag": _m(
        "t_tpw_attach", "the build is over: clears g_faction_build_active",
        "mov dword ptr [{g_faction_build_active}], 0", NOP, _FLAGS(1, 1, 1)),
    "attach.pitch": _m("t_tpw_attach", "the row pitch = faction_list_row_pitch",
                       "mov dword ptr [ecx + {DLG_PITCH}], eax", NOP, "thinker pitch: want 29 got 19"),
    "attach.gap": _m("t_tpw_attach", "the row gap = faction_list_row_gap",
                     "mov dword ptr [ecx + {DLG_GAP}], eax", NOP, "thinker gap: want 4 got 3"),
    # ---- Thinker's rebuild_faction_list (PickWin_on_button_clicked), after a clean build -----------------------
    "rebuild.list": _m(
        "t_tpw_dlginit", "the rebuild's Dialog_init_3 gets the scaled copy again",
        "mov dword ptr [esp + 4], {g_faction_scratch_rect}", NOP,
        (_REBUILD_RAN, _GOT_LIST((336, 134, 762, 264))), at="rebuild"),
    "rebuild.pitch": _m("t_tpw_attach", "the rebuild's ListBox_attach rewrites the pitch over Thinker's 19",
                        "mov dword ptr [ecx + {DLG_PITCH}], eax", NOP, "rebuild pitch: want 29 got 19", at="rebuild"),
    "rebuild.gap": _m("t_tpw_attach", "the rebuild's ListBox_attach rewrites the gap over Thinker's 3",
                      "mov dword ptr [ecx + {DLG_GAP}], eax", NOP, "rebuild gap: want 4 got 3", at="rebuild"),
    # ---- t_tpw_menu: Menu_run, Thinker's dropdown ----------------------------------------------------------------
    "menu.route": _m(
        "t_tpw_menu", "Thinker's call of Menu_run goes through thunk_faction_submenu's bracket",
        "je body", TAKEN, "Menu_run is called by thunk_faction_submenu: its body returns to thinker.dll+0x"),
    "menu.busy_up": _m("t_tpw_menu", "the bracket is marked busy while it is on the stack",
                       "inc dword ptr [{g_tpw_menu}]", NOP, "the busy flag while the bracket runs: want 1 got 0"),
    "menu.busy_down": _m("t_tpw_menu", "the busy mark comes down when the bracket returns",
                         "dec dword ptr [{g_tpw_menu}]", NOP, "the busy flag after the bracket: want 0 got 1"),
}

_OTHER = "a button of another window (0x0): its rect and the build flag: want ((700, 100, 40, 18), 0) got "
_SWAP = "got ((4026537472, 1, 13), [(22, 0)])"               # the scaled font and margins (g = 22), asked for once

#: gates: what keeps a wrapper from acting where Thinker's build at g = 25 never puts it to the test
FLAT: dict[str, Gate] = {
    "gwinit.picker_only": _g(
        "t_tpw_gwinit", "only the picker object: every other window is untouched",
        "jne chain", NOP, "test_scaling_gwinit_other_windows_are_untouched", [(22, 0x713A9221)],
        "another window (0x82ae1c): want [40, 30, 200, 100] got [55, 41, 275, 137]"),
    "gwinit.ensure_scale": _g(
        "t_tpw_gwinit", "the scale is derived before it is read (thunk_ensure_scale)",
        "call {thunk_ensure_scale}", NOP,
        "test_scaling_gwinit_foreign_build_derives_the_scale_before_it_reads_it", [(22,)],
        "thunk_ensure_scale is asked once, while g is still unset (0): want [0] got []"),
    "gwinit.su16": _g(
        "t_tpw_gwinit", "g_su16 = floor(16 * g/16), the unit the picker's redraw reads",
        "mov dword ptr [{g_su16}], eax", NOP, "test_scaling_gwinit_foreign_build_scales_the_window_once", [(22,)],
        "g_su16 at g=22: want 0x16 got 0x5a5a"),
    "button.latch": _g(
        "t_tpw_button", "only for a picker the engine did not build (the latch)",
        "je chain", NOP, "test_scaling_button_gates", [(22,)],
        ("the engine's own build (latch clear), any parent: ", "got ((764, 172, 16, 16), 0)")),
    "button.build_flag": _g(
        "t_tpw_button", "only while that build runs (the build flag)",
        "je chain", NOP, "test_scaling_button_gates", [(22,)],
        "no build running (latch 1, id 0x303b): want (764, 172, 16, 16) got (1050, 236, 22, 22)", nth=1),
    "button.parent": _g(
        "t_tpw_button", "only the picker's own buttons: another window's button is not placed as a drop arrow",
        "je mine", TAKEN, "test_scaling_button_gates", [(22,)],
        _OTHER + "((962, 236, 55, 24), 1)"),
    "button.foreign_ends_build": _g(
        "t_tpw_button", "a button of another window ends the build (the flag can never scale that window's buttons)",
        "mov dword ptr [{g_faction_build_active}], 0", NOP, "test_scaling_button_gates", [(22,)],
        _OTHER + "((962, 137, 55, 24), 1)"),
    "dlginit.latch": _g(
        "t_tpw_dlginit", "only for a picker the engine did not build",
        "je replay", NOP, "test_scaling_dialog_init_gates", [(22,)],
        "Dialog_init_3 with latch 0, object list+0, rect 0x82adc4: the argument: got 0xa0d010"),
    "dlginit.list_only": _g(
        "t_tpw_dlginit", "only the list's Dialog",
        "jne replay", NOP, "test_scaling_dialog_init_gates", [(22,)],
        "Dialog_init_3 with latch 1, object list+4, rect 0x82adc4: the argument: got 0xa0d010"),
    "dlginit.native_rect_only": _g(
        "t_tpw_dlginit", "only when the argument IS the native list-rect field (the engine path hands the scratch rect)",
        "jne replay", NOP, "test_scaling_dialog_init_gates", [(22,)],
        "object list+0, rect 0xa0d010: the scratch rect is left alone: got [462, 184, 1047, 363]", nth=1),
    "attach.latch": _g(
        "t_tpw_attach", "only for a picker the engine did not build",
        "je replay", NOP, "test_scaling_attach_gates", [(22,)],
        "ListBox_attach with latch 0, object list+0: the list's pitch, gap and the build flag: got (26, 4, 0)"),
    "attach.list_only": _g(
        "t_tpw_attach", "only the list's Dialog",
        "jne replay", NOP, "test_scaling_attach_gates", [(22,)],
        "ListBox_attach with latch 1, object list+4: the list's pitch, gap and the build flag: got (4, 8738, 0)"),
    "menu.inner_call": _g(
        "t_tpw_menu", "thunk_faction_submenu's own inner call is known by its return address: never a second swap",
        "je body", NOP, "test_scaling_menu_engine_site_still_gets_exactly_one_swap", [(22, 1)],
        "the menu font and margins are restored: want (12648430, 1, 10) got (4026537472, 1, 13)"),
    "menu.latch": _g(
        "t_tpw_menu", "only for a picker the engine did not build",
        "je body", NOP, "test_scaling_menu_gates", [(22,)],
        ("an engine-built picker: its site does the swap", _SWAP), nth=1),
    "menu.active": _g(
        "t_tpw_menu", "only while the picker is up (g_faction_active)",
        "je body", NOP, "test_scaling_menu_gates", [(22,)],
        ("no picker on screen: every other menu is native", _SWAP), nth=2),
    "menu.busy": _g(
        "t_tpw_menu", "never a bracket inside a bracket (the busy mark)",
        "jne body", NOP, "test_scaling_menu_gates", [(22,)],
        ("one bracket at a time", _SWAP)),
}


def _exit(wrapper, name, line, how_to, got, nth=0):
    return _g(wrapper, f"the way out `{name}`: {how_to}", line, NOP, "test_scaling_every_wrapper_leaves_by_its_own_exit",
              [(name,)], f"exit `{name}`: want " + got, nth)


_PUSH_ARG = "push dword ptr [esp + 0xc]"
_ONE_SWAP = "test_scaling_menu_thinkers_dropdown_gets_one_swap"
_WHERE, _GO = "`push <where>`", "the `ret` that goes there"
_BACK, _ON = " got a return address", " got the bytes after the wrapper"
FLAT.update({
    # ---- native size (g <= 16): nothing is scaled. (g = 16 where the native call differs from the law's identity,
    #      an unset scale, g = 0, where it does not)
    "gwinit.native": _g("t_tpw_gwinit", "nothing is scaled at g <= 16", "jle chain", NOP,
                        "test_scaling_gwinit_foreign_build_scales_the_window_once", [(16,)], "g_su16 at g=16: want 0x5a5a got 0x10"),
    "button.native": _g("t_tpw_button", "a drop arrow keeps its place at g <= 16", "jle chain", NOP,
                        "test_scaling_button_drop_arrows_ride_their_rows", [(0,)], "drop arrow 0 at g=0: want (764, 134, 16, 16) got (0, 0, 0, 0)"),
    "dlginit.native": _g("t_tpw_dlginit", "the engine gets the native field at g <= 16", "jle replay", NOP,
                         "test_scaling_dialog_init_scales_the_native_list_rect_into_the_scratch", [(16,)], "g=16: the engine gets the native field: want 0x82adc4 got 0xa0d010"),
    "attach.native": _g("t_tpw_attach", "the pitch and the gap stay the engine's at g <= 16", "jle replay", NOP,
                        "test_scaling_attach_writes_the_pitch_law_and_ends_the_build", [(0,)], "pitch and gap at g=0: want (19, 3) got (0, 0)"),
    # ---- the jump over the other half of a wrapper
    "gwinit.engine_done": _g(
        "t_tpw_gwinit", "with the latch cleared the engine's own window is done with: not scaled again", "jmp chain", NOP,
        "test_scaling_gwinit_engine_build_is_passed_through", [(22,)], "the engine build's own window: want [6, 6, 1086, 412] got [8, 8, 1493, 566]"),
    "button.foreign_done": _g(
        "t_tpw_button", "with the build ended another window's button is done with: not placed as a drop arrow",
        "jmp chain", NOP, "test_scaling_button_gates", [(22,)], _OTHER + "((962, 236, 55, 24), 0)"),
    # ---- the list rect goes to the scratch rect
    "dlginit.scratch": _g(
        "t_tpw_dlginit", "the scaled copy is written into g_faction_scratch_rect", "mov edx, {g_faction_scratch_rect}", NOP,
        "test_scaling_dialog_init_scales_the_native_list_rect_into_the_scratch", [(22,)], ("the scaled copy in g_faction_scratch_rect: want (462, 184, 1047, 363) got (", f"{0x77777777}, " * 3)),
    # ---- the dropdown's bracket: its three arguments, its call, its return
    **{f"menu.arg{3 - n}": _g("t_tpw_menu", f"argument {3 - n} of Menu_run is handed on", _PUSH_ARG, NEXT_ARG, _ONE_SWAP,
                              [(22,)], f"Menu_run's arguments: want [111, 222, 333] got {got}", nth=n)
       for n, got in enumerate(("[111, 222, 222]", "[111, 111, 333]", f"[{0x2001F000}, 222, 333]"))},
    "menu.bracket": _g("t_tpw_menu", "the bracket itself: the shipped thunk_faction_submenu is called",
                       "call {thunk_faction_submenu}", NOP, _ONE_SWAP, [(22,)], "the dropdown returns to its caller: want 0x2001f000 got 0x6f"),
    "menu.return": _g("t_tpw_menu", "the bracket's end is the wrapper's: back to the caller, never on into Menu_run",
                      "ret 0xc", NOP, _ONE_SWAP, [(22,)], "Menu_run's body runs once: ran 2 times"),
    # ---- the ways out: `push <where>; ret`, each half on its own
    "gwinit.exit": _exit("t_tpw_gwinit", "gwinit", "push {thunk_basewin_gwinit}", _WHERE, "thunk_basewin_gwinit" + _BACK),
    "gwinit.exit_ret": _exit("t_tpw_gwinit", "gwinit", "ret", _GO, "thunk_basewin_gwinit" + _ON),
    "button.row_exit": _exit("t_tpw_button", "button row", "push {BASEBUTTON_RESUME}", _WHERE, "0x607217" + _BACK),
    "button.row_exit_ret": _exit("t_tpw_button", "button row", "ret", _GO, "0x607217 got thunk_factionwin_button"),
    "button.exit": _exit("t_tpw_button", "button chain", "push {thunk_factionwin_button}", _WHERE,
                         "thunk_factionwin_button" + _BACK),
    "button.exit_ret": _exit("t_tpw_button", "button chain", "ret", _GO, "thunk_factionwin_button" + _ON, nth=1),
    "dlginit.exit": _exit("t_tpw_dlginit", "dlginit", "push {DLGINIT_RESUME}", _WHERE, "0x609477" + _BACK),
    "dlginit.exit_ret": _exit("t_tpw_dlginit", "dlginit", "ret", _GO, "0x609477" + _ON),
    "attach.exit": _exit("t_tpw_attach", "attach", "push {ATTACH_RESUME}", _WHERE, "0x60a676" + _BACK),
    "attach.exit_ret": _exit("t_tpw_attach", "attach", "ret", _GO, "0x60a676" + _ON),
    "menu.exit": _exit("t_tpw_menu", "menu body", "push {MENURUN_RESUME}", _WHERE, "0x59d256" + _BACK),
    "menu.exit_ret": _exit("t_tpw_menu", "menu body", "ret", _GO, "0x59d256" + _ON),
})

WRAPPERS = ("t_tpw_gwinit", "t_tpw_button", "t_tpw_dlginit", "t_tpw_attach", "t_tpw_menu")

#: (wrapper, instruction, occurrence) -> why no mutant breaks it (see `jobs`). Empty: every job has its mutant. An
#: instruction may stand here only with an argument that breaking it changes NOTHING a player or the engine can see.
NOT_MUTATED: dict[tuple, str] = {}


def verdict(key: str, said: str, table: dict) -> list[str]:
    """What is wrong with `said`, the failure of mutant `key` of `table`, as the failure of THAT mutant ([] when it is
    one): it lacks words of its own, or it holds every word of another's, so the two could change places unseen."""
    bad = [f"{key} ({table[key].job}): the test failed, but its failure does not say {d!r}" for d in table[key].dies if d not in said]
    return bad + [f"{key}: its failure is also what {k} is told by: {m.dies}" for k, m in table.items()
                  if k != key and all(d in said for d in m.dies)]


def mutants_of(wrapper: str) -> list[str]:
    """The keys of every mutant (both lists) that breaks a job of `wrapper`."""
    return [k for k, m in {**E2E, **FLAT}.items() if m.wrapper == wrapper]


# ---------------------------------------------------------------- where an instruction is
Ins = collections.namedtuple("Ins", "off size text")
_SOURCE = {"t_tpw_gwinit": (ASM.GWINIT_OFF, lambda s2v: ASM.asm_gwinit()),
           "t_tpw_button": (ASM.BUTTON_OFF, lambda s2v: ASM.asm_button()),
           "t_tpw_dlginit": (ASM.DLGINIT_OFF, lambda s2v: ASM.asm_dlginit()),
           "t_tpw_attach": (ASM.ATTACH_OFF, lambda s2v: ASM.asm_attach()),
           "t_tpw_menu": (ASM.MENU_OFF,
                          lambda s2v: ASM.asm_menu(s2v["thunk_faction_submenu"] + ASM.SUBMENU_MENU_CALL + 5))}
_NAMES = {**{k: v for k, v in vars(ASM).items() if k.isupper() and isinstance(v, int)}, **ASM.S}


def _norm(line: str) -> str:
    return " ".join(line.split())


@functools.lru_cache(maxsize=None)
def _layout(wrapper: str, submenu: int):
    from capstone import CS_ARCH_X86, CS_MODE_32, Cs
    off, asm = _SOURCE[wrapper]
    text = asm({"thunk_faction_submenu": submenu})
    va = ASM.PCAVE2_VA + off
    lines = [_norm(ln) for ln in text.splitlines() if ln.strip() and not ln.strip().endswith(":")]
    blob = ASM._ks(text, va)
    dis = list(Cs(CS_ARCH_X86, CS_MODE_32).disasm(blob, va))
    # one source line is one instruction, in order, and the wrapper is nothing but its instructions
    assert len(dis) == len(lines) and sum(i.size for i in dis) == len(blob), (wrapper, len(dis), len(lines))
    return va, blob, ASM.template(off, text), tuple(Ins(i.address - va, i.size, ln) for i, ln in zip(dis, lines))


def layout(wrapper: str, s2v: dict):
    """(the wrapper's VA, its bytes AS BAKED, its instructions as Ins(offset, size, assembler text)): the assembler's
    own source assembled where patches.yaml puts it, symbols resolved the way apply_patches resolves them."""
    va, blob, tpl, ins = _layout(wrapper, s2v["thunk_faction_submenu"])
    baked = ASM.resolve(tpl, va, s2v)
    assert len(baked) == len(blob) and s2v[wrapper] == va
    return va, baked, ins


def patch_of(m, s2v: dict):
    """(VA, the bytes there as baked, the bytes of the mutant) for one Mutant / Gate."""
    va, baked, ins = layout(m.wrapper, s2v)
    want = _norm(m.line.format(**_NAMES))
    hits = [i for i in ins if i.text == want]
    assert len(hits) > m.nth, f"{m.wrapper}: no instruction `{want}` (occurrence {m.nth}) -- the wrapper changed; re-derive this mutant"
    i = hits[m.nth]
    old = baked[i.off:i.off + i.size]
    if m.how == NOP:
        new = b"\x90" * i.size
    elif m.how == NEXT_ARG:
        assert old == bytes.fromhex("FF 74 24 0C"), f"{m.wrapper}: `{want}` is no push of [esp + 0xc]"
        new = old[:-1] + b"\x08"
    elif m.how == TAKEN:
        if 0x70 <= old[0] <= 0x7F and i.size == 2:
            new = b"\xEB" + old[1:]
        else:
            assert old[0] == 0x0F and 0x80 <= old[1] <= 0x8F and i.size == 6, f"{m.wrapper}: `{want}` is no conditional jump"
            new = b"\x90\xE9" + old[2:]
    else:
        raise AssertionError(f"{m.how!r}: no such way to break an instruction")
    assert new != old and len(new) == len(old)
    return va + i.off, old, new


_REG = r"(?:e[abcd]x|e[sd]i|ebp)"            # (not esp: moving the stack is a job; the displaced `sub esp, 8` is not)
#: what is no job of its own (the module text): everything else in a wrapper is one, a new kind of instruction included
NOT_A_JOB = re.compile(
    r"cmp .*|test .*|sub esp, 8"
    rf"|(?:mov|add|sub|imul|xor|div|inc|dec|neg) {_REG}(?:, .*)?"
    rf"|(?:push|pop) {_REG}|pushad|popad")


def jobs(wrapper: str, s2v: dict) -> list[tuple]:
    """(instruction text with the assembler's names in braces resolved, occurrence) of every instruction of `wrapper`
    that decides or does something: every one but those of NOT_A_JOB and the calls of popup_scale (arithmetic). A
    register loaded with the address of a cave global is one: the stores behind it go where it points. Each one needs a
    mutant or a line in NOT_MUTATED."""
    _va, _baked, ins = layout(wrapper, s2v)
    scale = _norm("call {popup_scale}".format(**_NAMES))
    out, seen = [], collections.Counter()
    for i in ins:
        address = re.fullmatch(rf"mov {_REG}, (\d+)", i.text)
        if i.text != scale and (not NOT_A_JOB.fullmatch(i.text) or address and int(address.group(1)) in ASM.SENT_ABS):
            out.append((i.text, seen[i.text]))
        seen[i.text] += 1
    return out


def accounted(wrapper: str) -> dict:
    """(instruction text, occurrence) -> the mutant keys that break it, or the reason nothing does."""
    out = collections.defaultdict(list)
    for key, m in {**E2E, **FLAT}.items():
        if m.wrapper == wrapper:
            out[(_norm(m.line.format(**_NAMES)), m.nth)].append(key)
    for (w, line, nth), why in NOT_MUTATED.items():
        if w == wrapper:
            out[(_norm(line.format(**_NAMES)), nth)].append(why)
    return dict(out)
