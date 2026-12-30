"""uimod edgescroll_core.h -- PRACX's edge scroll under Wine / Proton (issue longevity-vaccine #15).

The self-test runs the shipped Install and call wrappers on a stand-in prax.dll image (the clean bytes at their real
offsets) with the pointer, the mouse and the clock replaced, so it shows what the code does with what Wine reports, not
what Wine reports. The bytes against the real prax.dll are test_modernctl_sites.py's; the behaviour under Proton 9, 10 and
11 was checked in the running game (ACTION_ITEMS.md, issue #15). One exe, one run, one line per case.
"""
from __future__ import annotations

import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import cpp_harness  # noqa: E402
import no_window  # noqa: E402

CASES = [
    "install", "install_other_loop_writes_nothing", "install_other_window_part_keeps_loop_fix",
    "clean_loop_hangs", "patched_loop_ends", "loop_processes_driver_events", "loop_takes_no_message",
    "window_first_call_processes_driver_events", "trembling_against_the_screen_edge", "confined_cannot_leave",
    "raw_reports_to_movement", "clock_is_fine_grained",
    "offset_is_learned", "never_left_while_inside", "fast_exits_are_caught", "late_raw_input_is_not_leaving",
    "waits_for_the_report", "offset_needs_three_and_ages", "clock_step_is_survived", "old_number_gives_way_to_lower", "rests_recorded_on_proton_9", "unsure_falls_back",
    "late_batch_is_not_leaving",
    "event_during_the_check", "compares_only_at_rest", "tiny_movement_is_not_leaving",
    "fullscreen_is_pracx_own", "window_at_edge_scrolls", "window_left_stops", "window_back_scrolls",
    "window_pracx_no_stays_no", "listens_once",
    "left_at_threshold_and_stays", "jitter_is_not_leaving", "reported_movement_does_not_count",
    "pushing_against_the_screen_edge", "unknown_position_is_pracx_own", "tick_wrap",
    "told_clock_never_early", "told_clock_forgets", "windows_is_not_wine", "hidden_wine_by_registry",
    "blocked_off_every_monitor",
]


@pytest.fixture(scope="module")
def results() -> dict[str, str]:
    no_window.skip_if_on("makes a message-only window (never on the screen)")
    if not cpp_harness.have_toolchain():
        pytest.skip("Visual Studio x86 toolchain not available")
    exe = cpp_harness.build(ROOT / "tests" / "edgescroll_selftest.cpp", "edgescroll_selftest_", "/std:c++17")
    r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    lines = dict(l.split("=", 1) for l in r.stdout.splitlines() if "=" in l)
    assert lines.get("setup") == "ok", r.stdout + r.stderr
    return lines


@pytest.mark.parametrize("case", CASES)
def test_case(results, case):
    assert results.get(case) == "ok", f"{case}: {results.get(case, 'missing')}"


def test_every_case_is_listed(results):
    assert set(results) - {"setup"} == set(CASES)


def test_shipped_calls():
    """The self-test replaces g_api, so the defaults are read here: what they are, and that the driver-event call is
    MsgWaitForMultipleObjects (PeekMessage alone lets the map run on for up to a second on Proton 9)."""
    src = (ROOT.parent / "src" / "uimod" / "src" / "edgescroll_core.h").read_text(encoding="utf-8")
    api = src[src.index("struct Api {"):src.index("inline Api g_api;")]
    for default in ("= GetCursorPos;", "= GetMouseMovePointsEx;", "= Now;", "= Blocked;", "= CannotLeave;", "= ProcessDriverEvents;", "= Listen;"):
        assert default in api, default
    assert "ProcessDriverEvents() { MsgWaitForMultipleObjects(0, nullptr, FALSE, 0, QS_ALLINPUT); }" in src
    assert "RIDEV_INPUTSINK" in src
    assert "g_motions.Add({ static_cast<DWORD>(GetMessageTime()), Now(), dx, dy });" in src    # the event's own time, not ours


def test_windows_installs_nothing():
    body = (ROOT.parent / "src" / "uimod" / "src" / "praxdrag.cpp").read_text(encoding="utf-8")
    fn = body[body.index("void InstallEdgeScrollPump()"):]
    assert fn.index('if (!edgescroll::IsWine(GetModuleHandleA("ntdll.dll"))) return;') < fn.index("edgescroll::Install(")
    assert body.count("edgescroll::Install(") == 1
