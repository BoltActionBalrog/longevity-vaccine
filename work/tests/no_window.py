"""LV_NO_WINDOW_TESTS: the one switch that keeps a test run off the desktop and the audio device.

Most of the suite runs no window at all. A few modules start a small C++ program that must make a real one, or that
plays (silent) buffers through the real audio device, or (one test) a hidden console: on the machine of whoever is
working there, that is a window in the corner of the screen, a focus change, a sound. LV_NO_WINDOW_TESTS=1 (anything but "" or "0") skips exactly those
tests, each with a reason that names the switch; every automated run started beside someone at work sets it. Without
it nothing changes. test_no_window_switch.py checks, by a SOURCE SCAN of work/tests (its module text has the exact
rules and what they do not see): every C / C++ source there whose code -- with what it includes from work/tests and
src/uimod/src -- calls a window / dialog / console / shell / sound function is listed there with the one module that
starts it; every process start in that module comes after skip_if_on() or on() in the same function or fixture; and
every Python name there that opens something itself (CREATE_NEW_CONSOLE, MessageBox, winsound, os.startfile, ...)
comes after one too, or is on that module's allowlist with its reason. The scan does not judge what is done with
the answer, nor see a start made through another module.

A release gate (LONGEVITY_REQUIRE_E2E) never skips them: there, the switch is a failure that says to unset it.
"""
from __future__ import annotations

import os

import pytest

SWITCH = "LV_NO_WINDOW_TESTS"


def on() -> bool:
    return os.environ.get(SWITCH, "") not in ("", "0")


def skip_if_on(what: str) -> None:
    """Called before the program is started, with what it would do ("makes a window", "opens the audio device")."""
    if not on():
        return
    if os.environ.get("LONGEVITY_REQUIRE_E2E"):
        pytest.fail(f"{SWITCH} is set in a run that must prove everything (LONGEVITY_REQUIRE_E2E): unset it; this test {what}")
    pytest.skip(f"{SWITCH} is set: this test {what}")
