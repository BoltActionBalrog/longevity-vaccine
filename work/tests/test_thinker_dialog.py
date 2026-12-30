"""The Thinker Mod startup dialog (src/uimod/src/thinkerdialog.h): the in-memory template, the procedure and our own
modal loop.

The self-test creates the REAL dialog through CreateDialogIndirectParamW -- never visible, never foreground, a fake
clock instead of a real 400 ms wait -- and feeds the production loop body synthetic messages. So the things
a player can do before the game window exists are pinned without a game: mashing Enter or Space through the intro
(ignored for the guard interval, and auto-repeat is ignored after it), Esc (never an answer), the close box / Alt+F4 /
system menu Close (the fourth answer, kClosed, after the guard only), the default button (Update now; Not now when
update checks are off), Tab and Shift+Tab, and that the text and three buttons fit.

WHAT A RUN DOES TO THE MACHINE IT RUNS ON, stated as far as it is held by a test below and no further:
  * it makes windows -- hidden ones, on the desktop the run was started on (no desktop is created). They are not
    visible and not topmost (the self-test checks both on the window it made);
  * it feeds key-downs and key-ups only. A character message that is no mnemonic makes Windows play its default
    sound when IsDialogMessage (or, for Alt+letter, DefWindowProc) gets it; until 2026-12-21 this test fed three
    and sounded three times a run, while this text said "no beep". The source is now held to feeding none and to
    never handing back the ones IsDialogMessage's own TranslateMessage queues, and the header calls no MessageBeep;
    behind that, the self-test's build of Step reaches IsDialogMessage through a door that refuses every character
    (checked in a run, without a window). Nothing here listens for a sound;
  * it sets its own thread's key state around the Tab steps (all keys up; Shift down for Shift+Tab) and puts it
    back. Tab's direction comes from GetKeyState(VK_SHIFT), and the hidden thread's key state follows the real
    keyboard: a held Shift used to fail the Tab check.

LV_NO_WINDOW_TESTS=1 (the switch every automated / agent run sets): the self-test is run with the one argument
`template`, which runs the checks that need no window (PURE below) and returns. No window is made;
every other check is SKIPPED with a reason that names the switch. Without the switch the module is what it was:
one exe, one run of everything, well under a second after the build.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import cpp_harness  # noqa: E402
import no_window  # noqa: E402

SRC = ROOT.parent / "src" / "uimod" / "src"
HEADER = (SRC / "thinkerdialog.h").read_text(encoding="utf-8")
SELFTEST = ROOT / "tests" / "thinkerdialog_selftest.cpp"

SWITCH = no_window.SWITCH
#: set (to anything but "" or "0"): no window is made -- see the module text
NO_WINDOW = no_window.on()
NO_WINDOW_MODE = "template"

#: the checks that need no window: the in-memory template's bytes, and the door that refuses characters
PURE = [
    "template_dword_aligned", "template_five_items", "template_style", "template_production_is_foreground_topmost_visible",
    "characters_are_refused_before_isdialogmessage",
]
CHECKS = PURE + [
    "created", "ctx_bound", "title", "close_box", "close_box_enabled", "not_visible_under_test", "not_topmost_under_test",
    "three_buttons_ids_100_101_102", "no_ampersand_in_captions", "every_button_is_a_tab_stop",
    "group_on_first_button_only", "no_reserved_ids", "text_static_noprefix", "text_carried_verbatim", "icon_set",
    "controls_inside_client", "buttons_in_a_row_below_text_equal_width", "buttons_do_not_overlap", "text_fits_its_static",
    "default_update_now_when_checks_on", "default_not_now_when_checks_off",
    "close_requests_inside_guard_do_not_end_it", "keys_inside_guard_ignored", "drop_click_inside_guard",
    "command_inside_guard_ignored", "drop_close_box_press_inside_guard", "auto_repeat_after_guard_ignored",
    "click_after_guard_not_dropped", "close_box_press_after_guard_not_dropped",
    "first_answer_wins_button_then_close", "first_answer_wins_close_then_button",
    "esc_and_letters_do_nothing", "idcancel_and_idok_after_guard_do_nothing",
    "fresh_enter_presses_default", "button_100_answers", "button_101_answers", "button_102_answers",
    "foreign_command_ids_ignored",
    # the close box, Alt+F4 and system menu Close: the fourth answer
    "close_box_answers_closed", "wm_close_answers_closed", "alt_f4_answers_closed", "alt_f4_auto_repeat_ignored",
    "esc_never_answers_closed",
    # focus and the keys that move it
    "focus_starts_on_update_now", "focus_starts_on_not_now_when_checks_off", "arrow_right_wraps_last_to_first",
    "arrow_left_wraps_first_to_last", "tab_moves_to_the_next_button",
    "tab_goes_forward_when_shift_was_down_before_the_reset", "shift_tab_moves_to_the_previous_button",
    "thread_key_state_is_put_back", "space_key_up_alone_does_nothing",
    "fresh_space_presses_the_focused_button", "no_character_was_fed_to_the_dialog",
    # Run(): the real GetMessage loop
    "run_ends_on_an_answer_sent_from_another_thread", "run_destroys_its_window",
    "run_ends_closed_on_a_close_sent_from_another_thread", "run_returns_no_answer_on_quit",
    "run_hands_the_quit_on", "run_restores_the_thread_dpi_context",
]


@pytest.fixture(scope="module")
def results():
    if not cpp_harness.have_toolchain():
        pytest.skip("MSVC toolchain not present")
    exe = cpp_harness.build(SELFTEST, "thinkerdialog_selftest_", "user32.lib gdi32.lib")
    # ONE run per module, never repeated; CREATE_NO_WINDOW: the console program gets no console window of its own
    # when the test run has none to lend it
    mode = [NO_WINDOW_MODE] if no_window.on() else []          # asked here, where it starts (test_no_window_switch)
    p = subprocess.run([str(exe)] + mode, capture_output=True, text=True, timeout=60,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    assert p.returncode == 0, p.stdout + p.stderr
    out = {}
    for line in p.stdout.splitlines():
        verdict, name, *detail = line.split(" ", 2)
        out[name] = (verdict, " ".join(detail).strip())
    return out


@pytest.mark.parametrize("name", CHECKS)
def test_dialog_check(request, name):
    if NO_WINDOW and name not in PURE:
        no_window.skip_if_on("needs a window (hidden)")
    results = request.getfixturevalue("results")
    assert name in results, f"the self-test did not run {name}"
    verdict, detail = results[name]
    if verdict == "SKIP":
        pytest.skip(detail)
    assert verdict == "PASS", detail


def test_the_self_test_ran_nothing_this_file_does_not_know(results):
    """In both modes: with the switch the self-test ran the pure checks and NOTHING else (no check that needs a
    window ran, so no window was asked for); without it, every check and no other."""
    assert sorted(results) == sorted(PURE if NO_WINDOW else CHECKS)
    assert set(PURE) < set(CHECKS) and len(set(CHECKS)) == len(CHECKS)


def _code(text: str) -> str:
    """C++ source without its comments."""
    return re.sub(r"//.*", "", re.sub(r"/\*.*?\*/", "", text, flags=re.S))


#: every window message the self-test's code names. A message kind is added here by hand, with the question asked:
#: does Windows SOUND when a dialog gets it? (the key range's two bounds are named only to take characters OUT)
MESSAGES = {
    "WM_KEYDOWN", "WM_KEYUP", "WM_SYSKEYDOWN", "WM_SYSKEYUP",        # keys: down / up only
    "WM_LBUTTONDOWN", "WM_NCLBUTTONDOWN", "WM_NCLBUTTONDBLCLK", "WM_NCRBUTTONDOWN", "WM_NCRBUTTONUP",   # DropMessage only
    "WM_COMMAND", "WM_SYSCOMMAND", "WM_CLOSE", "WM_QUIT", "WM_GETFONT",
    "WM_KEYFIRST", "WM_KEYLAST",
}


def test_the_self_test_feeds_no_character_and_calls_nothing_that_sounds():
    """What the module's opening says about sound, held on the source (nothing here can listen): the self-test
    names no character message at all -- a character that is no mnemonic is what makes Windows play its default
    sound in a dialog, and three of them did until 2026-12-21 -- takes the characters IsDialogMessage's own
    TranslateMessage queues OUT before anything reads the queue, and neither it nor the header calls a function
    that sounds or shows a message box."""
    code = _code(SELFTEST.read_text(encoding="utf-8"))
    assert set(re.findall(r"\bWM_[A-Z_]+\b", code)) == MESSAGES
    for banned in ("WM_CHAR", "WM_SYSCHAR", "WM_DEADCHAR", "WM_SYSDEADCHAR", "WM_UNICHAR"):
        assert banned not in MESSAGES and banned not in code
    for name, text in (("the self-test", code), ("thinkerdialog.h", _code(HEADER))):
        for call in ("MessageBeep", "PlaySound", "sndPlaySound", "Beep(", "MessageBox", "FlashWindow", "ShowWindow"):
            assert call not in text, f"{name} calls {call}"
    # the queue's key range is emptied, unread, at each place something goes on to read the queue: after the letter
    # key-down, inside the test's own pump, and before the real GetMessage loop
    assert code.count("DropQueuedCharacters();") == 2
    assert "while (PeekMessageW(&p, nullptr, WM_KEYFIRST, WM_KEYLAST, PM_REMOVE)) {}" in code
    assert "if (p.message >= WM_KEYFIRST && p.message <= WM_KEYLAST) continue;" in code
    run_loop = code[code.index("void RunLoop()"):]
    assert run_loop.index("DropQueuedCharacters();") < run_loop.index("Run(spec")
    # no Alt+letter either: the one system key-down fed is F4
    assert re.findall(r"m\.message = WM_SYSKEYDOWN; m\.wParam = (\w+);", code) == ["VK_F4"]
    assert code.count("= WM_SYSKEYDOWN;") == 1 and "Key(dlg, WM_SYSKEYDOWN" not in code
    # and the door: the header's Step is compiled below the #define, and the real function is named once, inside it
    door = code.index("#define IsDialogMessageW MuteIsDialogMessage")
    assert code.index("static BOOL MuteIsDialogMessage(") < door < code.index('#include "../../src/uimod/src/thinkerdialog.h"')
    assert len(re.findall(r"(?<!Mute)IsDialogMessageW?\(", code)) == 1 and "return IsDialogMessageW(dlg, m);" in code[:door]
    assert "#undef" not in code and "DispatchMessage" not in code and "TranslateMessage" not in code


#: a function that hands a window a message straight to its procedure or queue -> which argument is the message
SENDERS = {"SendMessage": 1, "PostMessage": 1, "SendNotifyMessage": 1, "SendMessageTimeout": 1, "SendMessageCallback": 1,
           "PostThreadMessage": 1, "SendDlgItemMessage": 2}
NAMED_MESSAGE = re.compile(r"(?:WM|DM|STM|BM)_[A-Z0-9_]+")


def _message_args(code: str) -> list[tuple[str, str]]:
    """(call, its message argument as written) for every call of a SENDERS function (A / W / none) in `code`."""
    out = []
    for m in re.finditer(rf"\b({'|'.join(SENDERS)})[AW]?\s*\(", code):
        args, depth, cur, i = [], 0, "", m.end()
        while i < len(code) and not (depth == 0 and code[i] == ")"):
            ch = code[i]
            depth += ch in "([{"
            depth -= ch in ")]}"
            if depth == 0 and ch == ",":
                args.append(cur.strip())
                cur = ""
            else:
                cur += ch
            i += 1
        args.append(cur.strip())
        n = SENDERS[m.group(1)]
        out.append((m.group(0).rstrip("( "), args[n] if len(args) > n else ""))
    return out


def test_every_message_the_self_test_sends_is_a_named_constant():
    """A message sent or posted to the dialog goes round IsDialogMessage -- and so round MuteIsDialogMessage, the door
    that refuses characters: the character check above reads NAMES, so a raw 0x0106 (WM_SYSCHAR) or a variable would
    slip past it. Every SendMessageW / PostMessageW / SendDlgItemMessageW (and kin) message argument in the self-test
    is a named WM_ / DM_ / STM_ / BM_ constant, none of them a character."""
    sent = _message_args(_code(SELFTEST.read_text(encoding="utf-8")))
    assert len(sent) >= 10 and {c for c, _a in sent} >= {"SendMessageW", "SendDlgItemMessageW"}
    raw = [(c, a) for c, a in sent if not NAMED_MESSAGE.fullmatch(a)]
    assert raw == [], f"a message sent by number or through a variable or expression: {raw}"
    assert {a for _c, a in sent if a.startswith("WM_")} <= MESSAGES
    # what it refuses: a raw number, a variable, an expression
    for bad in ("SendMessageW(dlg, 0x0106, 'x', 0);", "PostMessageW(dlg, msg, 0, 0);", "SendMessageW(dlg, WM_USER + 1, 0, 0);",
                "SendDlgItemMessageW(dlg, 100, 0x00F5, 0, 0);", "SendMessageA(GetDlgItem(dlg, 100), 258, 0, 0);"):
        assert [a for _c, a in _message_args(bad) if not NAMED_MESSAGE.fullmatch(a)], bad
    assert _message_args("SendMessageW(GetDlgItem(dlg, 100), BM_CLICK, MAKEWPARAM(1, 2), 0);") == [("SendMessageW", "BM_CLICK")]


def test_the_self_test_shows_nothing_and_its_no_window_mode_makes_no_window():
    """Every dialog the self-test creates comes from MakeSpec (not visible, not foreground); the one visible /
    foreground Spec is built into template BYTES and never created. And `template` returns before the first
    function that makes a window."""
    code = _code(SELFTEST.read_text(encoding="utf-8"))
    spec = code[code.index("Spec MakeSpec("):code.index("MSG Key(")]
    assert "s.foreground = false;" in spec and "s.visible = false;" in spec
    assert re.findall(r"(\w+)\.(?:visible|foreground) = true;", code) == ["prod", "prod"]
    assert re.findall(r"\b(?:Create|Run)\(\s*(\w+)", code) and "prod" not in re.findall(r"\b(?:Create|Run)\(\s*(\w+)", code)
    assert len(re.findall(r"BuildTemplate\(prod\)", code)) == 1
    main = code[code.index("int main("):]
    assert re.search(r'noWindow = argc == 2 && std::strcmp\(argv\[1\], "%s"\) == 0;' % NO_WINDOW_MODE, main)
    head, rest = main.split("if (noWindow) return 0;")
    assert re.findall(r"^\s*(\w+)\(", head.split("}", 1)[1], re.M) == ["Template", "CharactersRefused"]
    template = code[code.index("void Template()"):code.index("int main(")]
    for maker in ("Create(", "Run(", "CreateWindow", "CreateDialog", "DialogBox", "GetMessage", "PeekMessage", "SetFocus"):
        assert maker not in template, f"a check of the no-window mode calls {maker}"
    assert "Structure();" in rest and "RunLoop();" in rest


def test_the_tab_step_sets_its_own_key_state_and_puts_it_back():
    """Tab's direction is GetKeyState(VK_SHIFT)'s, and the hidden thread's key state follows the real keyboard. Each
    Tab step is preceded, with nothing in between, by the key state it needs; the state is restored (the self-test
    checks that it got back what it saved: thread_key_state_is_put_back)."""
    code = _code(SELFTEST.read_text(encoding="utf-8"))
    steps = re.findall(r"keys\.(\w+)\(\);\s*m = Key\((\w+), WM_KEYDOWN, VK_TAB\); Step\(c, m\);", code)
    assert steps == [("AllUp", "b100"), ("AllUp", "b100"), ("ShiftDown", "b101")]
    assert code.count("VK_TAB") == 3, "no Tab step without its key state"
    assert "~KeyState() { Restore(); }" in code and "void Restore() { if (have) SetKeyboardState(saved); }" in code


def test_the_loop_is_ours_and_keeps_the_buttons_enabled():
    """DialogBoxIndirectParam cannot filter keys; disabled buttons leave the dialog without a focused control."""
    code = re.sub(r"//.*", "", HEADER)
    assert "DialogBoxIndirectParam" not in code
    assert "CreateDialogIndirectParamW(" in code and "IsDialogMessageW(c.dlg, &m)" in code
    assert "WS_DISABLED" not in code and "EnableWindow" not in code
    assert "(1L << 30)" in code, "auto-repeat key-downs are dropped"
    assert "WS_SYSMENU" in code, "the close box (user 2026-11-14)"
    assert "SC_CLOSE" not in code, "the close box reaches WM_CLOSE through DefWindowProc; nothing filters SC_CLOSE"
    assert "MessageBeep" not in code, "the header never beeps (and the self-test feeds it nothing Windows beeps at)"


def test_it_centres_on_the_primary_monitor_and_scales_through_a_thread_dpi_context():
    assert "SPI_GETWORKAREA" in HEADER
    assert '"SetThreadDpiAwarenessContext"' in HEADER, "resolved at run time: absent before Windows 10 1607"
    assert "MonitorFromPoint" not in HEADER and "GetCursorPos" not in HEADER
