"""run_lock.py: the machine's one lock for multi-process runs, and xdist_sched's use of it.

Units of expensive work: a HOLDER is one short Python process importing run_lock alone (~0.1 s); the note checks
each run a watcher chain of three such processes; one test starts one inner serial pytest run (~3 s, conftest's
imports) -- the only way to show that a real serial run goes straight past a held lock. Every lock lives in the
test's tmp_path (SMACX_RUN_LOCK_DIR) and every marker tool is a fake: the real ones are never touched.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import run_lock as RL
import xdist_sched as XS

HERE = Path(__file__).resolve().parent
SCRIPT = Path(RL.__file__).resolve()

HOLDER = """
import sys, time
sys.path.insert(0, sys.argv[1])
import run_lock as RL
lock = RL.RunLock(sys.argv[2], 8).acquire()
if len(sys.argv) > 4:
    lock.turn_workers = int(sys.argv[4])
    lock.write_holder()
if len(sys.argv) > 3 and sys.argv[3]:
    lock.note(sys.argv[3])
print("held" if lock.held else "not held", flush=True)
line = sys.stdin.readline().strip()
lock.release(int(line) if line.isdigit() else 0)
"""

FAKE_MARKERS = r"""
import json, os, subprocess, sys
log = os.path.join(os.path.dirname(os.path.abspath(__file__)), "markers.jsonl")
def write(row):
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
args = sys.argv[1:]
mode = os.environ.get("FAKE_MARKERS_MODE", "")
if mode == "old" or args[:1] not in (["note"], ["suite"]):
    print("HELD: nothing"); sys.exit(1)                 # an older tool: its status, no usage
if len(args) < 4:
    if mode == "garbage":
        sys.stdout.buffer.write(b"\xff\xfe\x81 not text"); sys.exit(2)
    print(args[0] + ' "<who, what, N processes>" -- command ...'); sys.exit(2)
if mode == "broken":
    sys.exit(1)                                         # fails before it starts the command
write({"event": "began", "sub": args[0], "who": args[1], "command": args[3:]})
status = subprocess.call(args[3:])
write({"event": "ran", "sub": args[0], "who": args[1], "exit": status})
sys.exit(status)
"""


@pytest.fixture
def lockdir(tmp_path, monkeypatch):
    d = tmp_path / "lock"
    monkeypatch.setenv(RL.DIR_ENV, str(d))
    monkeypatch.delenv(RL.TOKEN_ENV, raising=False)       # a parallel run's own hold is not this test's
    monkeypatch.delenv(RL.TURN_WORKERS_ENV, raising=False)
    monkeypatch.setenv(RL.MARKERS_ENV, "")
    monkeypatch.setattr(RL, "_HELD_HERE", [])
    monkeypatch.setattr(RL, "POLL_S", 0.05)             # a waiter's tries: no real 0.5 s steps in these tests
    return d


@pytest.fixture
def fake_markers(tmp_path, monkeypatch):
    p = tmp_path / "markers" / "run_markers.py"
    p.parent.mkdir()
    p.write_text(FAKE_MARKERS, encoding="utf-8")
    monkeypatch.setenv(RL.MARKERS_ENV, str(p))
    monkeypatch.setattr(RL, "markers_python", lambda: [sys.executable])
    return p


def _rows(fake: Path) -> list[dict]:
    f = fake.parent / "markers.jsonl"
    return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []


def _holder(what: str = "holder A", note: str | None = None, turn_workers: int | None = None):
    extra = [note or ""] + ([str(turn_workers)] if turn_workers else [])
    p = subprocess.Popen([sys.executable, "-c", HOLDER, str(SCRIPT.parent), what] + extra,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=dict(os.environ))
    assert p.stdout.readline().strip() == "held"
    return p


def _end(p, status: int = 0) -> None:
    try:
        p.stdin.write(f"{status}\n")
        p.stdin.close()
    except OSError:
        pass
    p.wait(timeout=30)


# ---------------------------------------------------------------------------------------------- the lock itself

def test_a_second_run_waits_for_the_holder_and_says_who_it_is(lockdir):
    holder = _holder("holder A")
    try:
        said: list[str] = []
        with pytest.raises(RL.RunLockTimeout, match="holder A"):
            RL.RunLock("waiter B", wait_s=0.6, log=said.append).acquire()
        assert said and "waiter B waits for holder A" in said[0], said

        got: dict = {}

        def wait():
            got["lock"] = RL.RunLock("waiter C", wait_s=30, log=said.append).acquire()
        t = threading.Thread(target=wait)
        t.start()
        time.sleep(0.3)
        assert "lock" not in got                       # still waiting while A holds
        _end(holder)
        t.join(30)
        lock = got["lock"]
        assert lock.held and any("waiter C took the lock after" in s for s in said), said
        assert RL.read_holder(lockdir)["what"] == "waiter C"
        lock.release()
    finally:
        if holder.poll() is None:
            holder.kill()


def test_a_crashed_holder_frees_the_lock_at_once(lockdir):
    holder = _holder("holder that dies")
    holder.kill()                                       # no release: the OS drops its lock
    holder.wait(timeout=30)
    t0 = time.monotonic()
    lock = RL.RunLock("next run", wait_s=5).acquire()
    assert lock.held and time.monotonic() - t0 < 3
    assert RL.read_holder(lockdir)["what"] == "next run"      # the dead holder's note is replaced
    lock.release()
    assert not RL.lock_is_held(lockdir)


def test_a_child_of_the_holder_is_covered_and_a_stale_token_is_not(lockdir, monkeypatch):
    holder = _holder("the release gate")
    try:
        token = RL.read_holder(lockdir)["token"]
        monkeypatch.setenv(RL.TOKEN_ENV, token)         # what the holder hands every child
        lock = RL.RunLock("pytest under the gate", wait_s=0).acquire()
        assert lock.covered and not lock.held
        assert RL.covered()
        monkeypatch.setenv(RL.TOKEN_ENV, "a dead holder's token")
        with pytest.raises(RL.RunLockTimeout):
            RL.RunLock("orphan", wait_s=0).acquire()
    finally:
        _end(holder)
    monkeypatch.setenv(RL.TOKEN_ENV, token)             # the holder is gone: its token covers nothing
    assert not RL.covered()
    lock = RL.RunLock("after", wait_s=0).acquire()
    assert lock.held
    lock.release()


def test_the_holder_hands_its_token_on_and_takes_it_back(lockdir):
    lock = RL.RunLock("me").acquire()
    assert os.environ[RL.TOKEN_ENV] == lock.token == RL.read_holder(lockdir)["token"]
    assert RL.RunLock("me again").acquire().covered     # this process's own second ask
    lock.release()
    assert RL.TOKEN_ENV not in os.environ and not list(lockdir.glob("holder-*.json"))


def test_no_lock_folder_is_a_no_op_that_says_so(tmp_path, lockdir, monkeypatch):
    blocker = tmp_path / "a file"
    blocker.write_text("x")
    monkeypatch.setenv(RL.DIR_ENV, str(blocker / "sub"))
    said: list[str] = []
    lock = RL.RunLock("a contributor's run", log=said.append).acquire()
    assert not lock.held and not lock.covered and "no folder for the lock" in said[0]
    assert "runs without the lock" in said[-1]
    lock.release()


def test_the_worker_cap_is_8_and_16_only_in_a_granted_turn(lockdir, monkeypatch):
    assert RL.worker_cap() == RL.MAX_WORKERS == 8
    monkeypatch.setenv(RL.TURN_WORKERS_ENV, "16")
    assert RL.worker_cap() == 8                         # asked for by hand, outside any hold
    holder = _holder("any run of ours")
    try:
        monkeypatch.setenv(RL.TOKEN_ENV, RL.read_holder(lockdir)["token"])
        assert RL.worker_cap() == 8                     # under a hold that was granted no turn
    finally:
        _end(holder)
    holder = _holder("the release gate", turn_workers=16)
    try:
        monkeypatch.setenv(RL.TOKEN_ENV, RL.read_holder(lockdir)["token"])
        assert RL.worker_cap() == 16
        monkeypatch.setenv(RL.TURN_WORKERS_ENV, "64")
        assert RL.worker_cap() == RL.TURN_MAX_WORKERS == 16
    finally:
        _end(holder)


def test_a_lock_file_another_account_made_still_locks(lockdir):
    lockdir.mkdir(parents=True)
    f = lockdir / RL.LOCK_NAME
    f.write_bytes(b"")
    os.chmod(f, 0o444)                                  # read-only to us, as Users:(RX) on another's file
    try:
        lock = RL.RunLock("me").acquire()
        assert lock.held and RL.lock_is_held(lockdir)  # the probe is another handle: it is excluded
        lock.release()
        assert not RL.lock_is_held(lockdir)
    finally:
        os.chmod(f, 0o666)


def test_the_watcher_returns_once_the_status_is_written(tmp_path):
    st = tmp_path / "s.status"
    st.write_text("0")
    t0 = time.monotonic()
    RL.wait_for_end(os.getpid(), st)                    # this process lives on: the status alone ends the wait
    assert time.monotonic() - t0 < 2


def test_the_default_lock_folder_is_outside_any_checkout(monkeypatch):
    monkeypatch.delenv(RL.DIR_ENV, raising=False)
    repo = HERE.parents[1]
    for d in RL.lock_dirs():
        assert repo not in d.resolve().parents and d.resolve() != repo


# ---------------------------------------------------------------------------------------------- the neighbour's tool

def test_notes_and_turns_are_used_only_where_the_tool_has_them(lockdir, fake_markers, monkeypatch, tmp_path):
    assert RL.markers_script() == fake_markers
    assert RL.markers_supports(fake_markers, "note") and RL.markers_supports(fake_markers, "suite")
    monkeypatch.setenv("FAKE_MARKERS_MODE", "old")          # today's tool: no `note`, it prints its status
    assert not RL.markers_supports(fake_markers, "note")
    monkeypatch.setenv("FAKE_MARKERS_MODE", "garbage")      # undecodable output reads as no, never a crash
    assert not RL.markers_supports(fake_markers, "note")
    monkeypatch.setenv(RL.MARKERS_ENV, str(tmp_path / "absent.py"))
    assert RL.markers_script() is None
    monkeypatch.setenv(RL.MARKERS_ENV, "")
    assert RL.markers_script() is None


EXIT_4 = [sys.executable, "-c", "import sys; sys.exit(4)"]


def test_a_noted_command_runs_inside_the_note_and_without_it_where_the_tool_fails(lockdir, fake_markers,
                                                                                   monkeypatch):
    said: list[str] = []
    assert RL.run_noted("SmacxUi, x, 2 workers", EXIT_4, log=said.append) == 4
    assert [(r["event"], r["who"]) for r in _rows(fake_markers)] == [("began", "SmacxUi, x, 2 workers"),
                                                                      ("ran", "SmacxUi, x, 2 workers")]
    monkeypatch.setenv("FAKE_MARKERS_MODE", "broken")       # the tool dies before starting it: it runs all the same
    assert RL.run_noted("SmacxUi, x, 2 workers", EXIT_4, log=said.append) == 4
    assert len(_rows(fake_markers)) == 2 and "runs without a note" in said[-1]
    monkeypatch.setenv(RL.MARKERS_ENV, "")
    assert RL.run_noted("w", EXIT_4) == 4


def test_the_private_tool_path_is_read_from_the_checkout_file_only_when_no_env(lockdir, tmp_path, monkeypatch):
    f = tmp_path / "run-markers-path.txt"
    tool = tmp_path / "tool.py"
    tool.write_text("")
    f.write_text(f"# a comment\n\n{tool}\n", encoding="utf-8")
    monkeypatch.setattr(RL, "MARKERS_FILE", f)
    monkeypatch.delenv(RL.MARKERS_ENV)
    assert RL.markers_script() == tool
    monkeypatch.setattr(RL, "MARKERS_FILE", tmp_path / "no such file")     # a public clone
    assert RL.markers_script() is None


def _wait_rows(fake: Path, n: int, bound_s: float = 30.0) -> list[dict]:
    deadline = time.monotonic() + bound_s
    while time.monotonic() < deadline:
        rows = _rows(fake)
        if len(rows) >= n:
            return rows
        time.sleep(0.1)
    raise AssertionError(f"the note wrote {_rows(fake)} in {bound_s} s")


def test_a_holder_is_noted_for_its_lifetime_with_its_status(lockdir, fake_markers):
    holder = _holder("pytest -k scaling", note="SmacxUi, pytest -k scaling, 8 workers")
    began = _wait_rows(fake_markers, 1)
    assert began[0]["event"] == "began" and began[0]["who"] == "SmacxUi, pytest -k scaling, 8 workers"
    _end(holder, 7)
    ran = _wait_rows(fake_markers, 2)[1]
    assert ran == {"event": "ran", "sub": "note", "who": "SmacxUi, pytest -k scaling, 8 workers", "exit": 7}
    deadline = time.monotonic() + 30                    # the watcher writes "ran" first, then removes its status file
    while list(lockdir.glob("note-*.status")) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not list(lockdir.glob("note-*.status"))      # the watcher cleans up


def test_without_note_the_watcher_only_clears_the_status_file(lockdir, fake_markers, monkeypatch):
    monkeypatch.setenv("FAKE_MARKERS_MODE", "old")
    holder = _holder("pytest -k scaling", note="SmacxUi, pytest -k scaling, 8 workers")
    _end(holder, 0)
    deadline = time.monotonic() + 30
    while list(lockdir.glob("note-*.status")) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not list(lockdir.glob("note-*.status")) and _rows(fake_markers) == []


def test_run_takes_the_lock_notes_and_returns_the_status(lockdir, fake_markers):
    env = dict(os.environ, PYTHONPATH="")
    r = subprocess.run([sys.executable, str(SCRIPT), "run", "--what", "the DLL build", "--processes", "1", "--",
                        sys.executable, "-c", "import os, sys; sys.exit(4 if os.environ.get('SMACX_RUN_LOCK_TOKEN') "
                                              "else 9)"], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 4, r.stderr                  # ran, under the hold (its child saw the token)
    rows = _rows(fake_markers)
    assert [x["who"] for x in rows] == ["SmacxUi, the DLL build, 1 processes"] * 2 and rows[1]["exit"] == 4


def test_run_gives_up_by_name_at_the_bound(lockdir):
    holder = _holder("holder A")
    try:
        r = subprocess.run([sys.executable, str(SCRIPT), "run", "--what", "the DLL build", "--", sys.executable,
                            "-c", "pass"], env=dict(os.environ, **{RL.WAIT_ENV: "0.5"}), capture_output=True,
                           text=True, timeout=60)
        assert r.returncode == 75 and "held by holder A" in r.stderr, r.stderr
    finally:
        _end(holder)


# ---------------------------------------------------------------------------------------------- xdist_sched's use

class FakeLock:
    taken: list = []

    def __init__(self, what, workers=None, **kw):
        self.what, self.workers, self.noted, self.released = what, workers, None, None

    def acquire(self):
        FakeLock.taken.append(self)
        return self

    def note(self, label):
        self.noted = label

    def write_holder(self):
        return True

    def release(self, status=None):
        self.released = status


@pytest.fixture
def fake_lock(lockdir, monkeypatch):
    FakeLock.taken = []
    monkeypatch.setattr(RL, "RunLock", FakeLock)
    monkeypatch.setattr(XS, "_RUN_LOCK", [])
    monkeypatch.setattr(XS, "reserve_workers", lambda size: size(0.0))
    monkeypatch.setattr(XS, "memory_cap", lambda cap, pending=0.0: cap)
    monkeypatch.delenv("SMACX_XDIST_WORKERS", raising=False)
    return FakeLock


def _config(args, numprocesses="auto", **options):
    return SimpleNamespace(args=list(args), invocation_params=SimpleNamespace(dir=str(HERE), args=tuple(args)),
                           rootpath=HERE, option=SimpleNamespace(numprocesses=numprocesses, **options),
                           pluginmanager=SimpleNamespace(has_plugin=lambda name: True))


def test_a_directory_run_takes_8_workers_under_the_lock(fake_lock, monkeypatch):
    assert XS.XDIST_WORKERS == 8
    assert XS.pytest_xdist_auto_num_workers(_config([])) == min(8, os.cpu_count() or 1)
    (lock,) = fake_lock.taken
    assert lock.noted == f"SmacxUi, pytest (the whole suite), {min(8, os.cpu_count() or 1)} workers"
    XS.pytest_unconfigure(None)
    assert lock.released == 1 and XS._RUN_LOCK == []          # no session seen: noted as failed


def test_the_env_override_is_capped_and_zero_is_serial(fake_lock, monkeypatch):
    monkeypatch.setenv("SMACX_XDIST_WORKERS", "16")           # over the cap (what an older pre-commit hook exported)
    assert XS.pytest_xdist_auto_num_workers(_config([])) == 8
    monkeypatch.setattr(XS, "_RUN_LOCK", [])
    fake_lock.taken.clear()
    monkeypatch.setenv("SMACX_XDIST_WORKERS", "0")
    assert XS.pytest_xdist_auto_num_workers(_config([])) == 0 and fake_lock.taken == []


def test_the_pre_commit_hook_clamps_to_the_same_cap():
    """Source audit 1.0.5: the hook still clamped its sweep to 16 workers after the cap became 8 (2026-12-24)."""
    import re
    text = (HERE.parents[1] / ".githooks" / "pre-commit").read_text(encoding="utf-8")
    clamps = re.findall(r"SMACX_XDIST_WORKERS=(\d+)|-le (\d+)", text)
    assert clamps and {int(a or b) for a, b in clamps} == {XS.XDIST_WORKERS} == {RL.MAX_WORKERS}, clamps


def test_serial_runs_never_touch_the_lock(fake_lock, monkeypatch):
    guards = "test_scaling_law_guards.py"
    monkeypatch.setattr(XS, "load_costs", lambda: {f"{guards}::t{i}": [0.0, 100.0] for i in range(13)})
    assert XS.pytest_xdist_auto_num_workers(_config([guards])) == 0      # serial whatever it costs
    monkeypatch.setattr(XS, "load_costs", lambda: {})
    assert XS.pytest_xdist_auto_num_workers(_config(["test_run_lock.py"])) == 0     # light: serial
    for n in (0, None):
        cfg = _config([], numprocesses=n)
        XS.pytest_cmdline_main(cfg)
        assert cfg.option.numprocesses == n
    assert fake_lock.taken == []


def test_help_and_collect_only_start_no_workers_and_take_no_lock(fake_lock):
    for opt in ("help", "version", "collectonly", "showfixtures", "markers"):
        assert XS.pytest_xdist_auto_num_workers(_config([], **{opt: True})) == 0
        cfg = _config(["-n", "4"], numprocesses=4, **{opt: True})
        XS.pytest_cmdline_main(cfg)
    assert fake_lock.taken == []


def test_a_turns_workers_are_not_inherited_by_tests(fake_lock, monkeypatch):
    monkeypatch.setenv(RL.TURN_WORKERS_ENV, "16")
    XS.pytest_xdist_auto_num_workers(_config([]))
    assert RL.TURN_WORKERS_ENV not in os.environ       # sized: a test's inner run is capped at 8 again


def test_an_explicit_n_is_capped_and_locked(fake_lock, capsys):
    cfg = _config(["-n", "32"], numprocesses=32)
    XS.pytest_cmdline_main(cfg)
    assert cfg.option.numprocesses == 8 and "capped at 8" in capsys.readouterr().err
    (lock,) = fake_lock.taken
    assert lock.noted == "SmacxUi, pytest -n 32, 8 workers"
    XS.pytest_sessionfinish(SimpleNamespace(exitstatus=0), 0)
    XS.pytest_unconfigure(cfg)
    assert lock.released == 0


def test_a_real_serial_run_goes_straight_past_a_held_lock(lockdir, tmp_path):
    """~3 s: one inner `-n 0` run of one trivial test while another process holds the lock (0 s of wait allowed)."""
    holder = _holder("a sweep that holds the lock")
    try:
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_XDIST_") and k != "PYTEST_CURRENT_TEST"}
        env.update({RL.WAIT_ENV: "0", "SMACX_TIMINGS": "0"})
        r = subprocess.run([sys.executable, "-m", "pytest", f"{Path(__file__).name}::test_the_default_lock_folder_"
                            "is_outside_any_checkout", "-n", "0", "-p", "no:cacheprovider"],
                           cwd=HERE, env=env, capture_output=True, text=True, timeout=300)
        assert r.returncode == 0 and "1 passed" in r.stdout, r.stdout[-2000:] + r.stderr[-2000:]
        assert "[run lock]" not in r.stderr
    finally:
        _end(holder)
