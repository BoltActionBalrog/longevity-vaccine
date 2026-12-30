"""One lock for every multi-process run of this repository on this machine, and optional notes in a shared log.

A development machine is often shared with other heavy work. Everything of ours that runs more than one process -- a
pytest run with xdist workers, a DLL build, the release gate -- takes ONE lock first (owner's decision, 2026-12-24):

- one holder at a time across every checkout and worktree, at most MAX_WORKERS workers;
- a second run waits for it, at most WAIT_S (SMACX_RUN_LOCK_WAIT_S), saying every SAY_EVERY_S who holds it, and then
  fails by name: never a silent hang;
- a serial run takes nothing and never waits (the callers decide that: they lock only when they start workers);
- an OS file lock (msvcrt / fcntl), released by the OS when its holder dies: a crashed run frees it at once;
- it lives outside any checkout (lock_dirs(): %ProgramData%\\SmacxUi, else the temp folder), so every worktree shares
  it; where no folder can be opened the lock is a no-op and says so;
- each holder writes its own record (holder-<token>.json: who, pid, since) and hands its children its token
  (TOKEN_ENV): a pytest run the release gate starts, or a test's inner run inside a locked suite, is COVERED by its
  parent's live hold instead of waiting for it.

Where this machine has a marker tool (markers_script(): SMACX_RUN_MARKERS, else the path in the private checkout's
work/run-markers-path.txt, which is not exported), every locked run is written into its log with the tool's `note`
command, detected at run time (`<tool> note` with no arguments prints its usage). The tool is never needed: absent,
older, or failing before it starts the command, the command runs without a note.

    py run_lock.py run --what "the DLL build" --processes 1 -- <command ...>   lock, note, run; the command's status
    py run_lock.py status                                                       who holds it now (exit 0), or 1
"""
from __future__ import annotations

import argparse
import errno
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

MAX_WORKERS = 8                 # workers of one locked run, at most (owner 2026-12-24)
TURN_MAX_WORKERS = 16           # ... except the release gate's run inside a granted turn (release_all.py)
WAIT_S = 90 * 60                # a waiter's bound: the release gate's own 30 min bound on a turn + its run, with room
SAY_EVERY_S = 60.0              # a waiter says who holds the lock this often
POLL_S = 0.5                    # ... and tries it this often
NOTE_LOOK_S = 30.0              # the marker tool's usage check, at most
STALE_STATUS_S = 86400.0        # a note's status file older than this is a killed watcher's: removed

LOCK_NAME = "run.lock"
TOKEN_ENV = "SMACX_RUN_LOCK_TOKEN"          # set by the holder for its children: they are covered by its hold
DIR_ENV = "SMACX_RUN_LOCK_DIR"              # where the lock lives (tests; another machine's layout)
WAIT_ENV = "SMACX_RUN_LOCK_WAIT_S"          # a waiter's bound, in seconds
TURN_WORKERS_ENV = "SMACX_SUITE_TURN_WORKERS"   # set by `child --turn` inside the release gate's granted turn only
MARKERS_ENV = "SMACX_RUN_MARKERS"           # the marker tool's path; empty: no notes
MARKERS_FILE = Path(__file__).resolve().parents[1] / "run-markers-path.txt"   # private checkout only
HERE = str(Path(__file__).resolve())


class RunLockTimeout(RuntimeError):
    """The lock was not free within the bound; the message names its holder."""


def _say(msg: str) -> None:
    print(f"[run lock] {msg}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------------------------- processes

def pid_alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        h = k32.OpenProcess(0x1000, False, pid)                   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 5                   # access denied: it exists
        try:
            code = ctypes.c_ulong()
            ok = k32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
            return not ok or code.value == 259                    # STILL_ACTIVE
        finally:
            k32.CloseHandle(ctypes.c_void_p(h))
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


# ---------------------------------------------------------------------------------------------- where

def lock_dirs() -> list[Path]:
    """Where the lock may live, first choice first. SMACX_RUN_LOCK_DIR alone when set."""
    env = os.environ.get(DIR_ENV)
    if env:
        return [Path(env)]
    out = []
    if sys.platform == "win32" and os.environ.get("PROGRAMDATA"):
        out.append(Path(os.environ["PROGRAMDATA"]) / "SmacxUi")
    out.append(Path(tempfile.gettempdir()) / "smacxui-run-lock")
    return out


def _open_file(d: Path):
    """The lock file in `d`, opened. Read-only where another account created it (a lock needs only read access)."""
    path = d / LOCK_NAME
    try:
        return open(path, "a+b")
    except PermissionError:
        if path.is_file():
            return open(path, "rb")
        raise


def _open_lock(log) -> tuple[object, Path] | None:
    """(the lock file opened, its folder), or None where no candidate folder can hold it. Falling back from the
    first choice is said: two runs that fell back differently would not exclude each other."""
    why = []
    for d in lock_dirs():
        try:
            d.mkdir(parents=True, exist_ok=True)
            f = _open_file(d)
        except OSError as e:
            why.append(f"{d}: {e}")
            continue
        if why:
            log(f"the lock is in {d}, not its first choice ({'; '.join(why)})")
        return f, d
    log(f"no folder for the lock ({'; '.join(why)})")
    return None


def _try_lock(f) -> bool:
    """Take the OS lock on `f` without waiting: whether it was taken."""
    if sys.platform == "win32":
        import msvcrt
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError as e:
            if e.errno in (errno.EACCES, errno.EDEADLOCK):
                return False
            raise
    import fcntl
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def _unlock(f) -> None:
    try:
        if sys.platform == "win32":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    finally:
        f.close()


def lock_is_held(d: Path) -> bool:
    """Whether some process holds the lock in `d` now (a probe that takes and drops it)."""
    try:
        f = _open_file(d)
    except OSError:
        return False
    try:
        if _try_lock(f):
            _unlock(f)
            return False
        f.close()
        return True
    except OSError:
        f.close()
        return False


# ---------------------------------------------------------------------------------------------- holders' records

def _holder_file(d: Path, token: str) -> Path:
    return d / f"holder-{token}.json"


def _read_json(p: Path) -> dict:
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def read_holder(d: Path) -> dict:
    """The live holder's record in `d`: the newest whose process is alive ({} when there is none)."""
    live = [r for r in (_read_json(p) for p in d.glob("holder-*.json")) if r and pid_alive(r.get("pid"))]
    return max(live, key=lambda r: r.get("since") or 0) if live else {}


def holder_said(info: dict) -> str:
    if not info:
        return "a holder that has not said who it is"
    since = info.get("since")
    when = time.strftime("%H:%M:%S", time.localtime(since)) if isinstance(since, (int, float)) else "?"
    n = f", {info['workers']} workers" if info.get("workers") else ""
    return f"{info.get('what', '?')} (pid {info.get('pid', '?')}{n}, since {when}, in {info.get('cwd', '?')})"


def covering_holder() -> dict:
    """The record of the live hold this process runs under (a parent's, by TOKEN_ENV), or {}."""
    tok = os.environ.get(TOKEN_ENV)
    if not tok or not tok.isalnum():
        return {}
    for d in lock_dirs():
        r = _read_json(_holder_file(d, tok))
        if r.get("token") == tok and pid_alive(r.get("pid")) and lock_is_held(d):
            return r
    return {}


def covered() -> bool:
    return bool(covering_holder())


def worker_cap() -> int:
    """Workers one run may start: MAX_WORKERS -- or, inside the release gate's granted turn, what the gate's hold
    says it was granted (TURN_WORKERS_ENV, set only by `child --turn`, and the holder's own `turn_workers`)."""
    turn = os.environ.get(TURN_WORKERS_ENV, "")
    if turn.isdigit() and int(turn) > MAX_WORKERS:
        granted = covering_holder().get("turn_workers") or 0
        if isinstance(granted, int) and granted > MAX_WORKERS:
            return min(int(turn), granted, TURN_MAX_WORKERS)
    return MAX_WORKERS


def wait_bound() -> float:
    raw = os.environ.get(WAIT_ENV, "")
    try:
        return max(0.0, float(raw)) if raw else float(WAIT_S)
    except ValueError:
        return float(WAIT_S)


# ---------------------------------------------------------------------------------------------- the lock

_HELD_HERE: list["RunLock"] = []            # this process's own hold: a second acquire in it is covered


class RunLock:
    """`with RunLock("pytest -k scaling", 8): ...` -- the machine's one run lock, waited for (bounded, said).

    After acquire(): `held` (this process took it), `covered` (a parent's or this process's earlier hold covers it),
    or neither (no folder for the lock could be opened: a no-op, said)."""

    def __init__(self, what: str, workers: int | None = None, wait_s: float | None = None, log=_say):
        self.what, self.workers = what, workers
        self.turn_workers: int | None = None
        self.wait_s = wait_bound() if wait_s is None else wait_s
        self.log = log
        self.held = self.covered = False
        self.token: str | None = None
        self._f = None
        self._dir: Path | None = None
        self._status_file: Path | None = None
        self._env_before: str | None = None
        self._since = 0.0

    def __enter__(self) -> "RunLock":
        return self.acquire()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release(None if exc_type is None else 1)

    def acquire(self) -> "RunLock":
        if _HELD_HERE:
            self.covered = True
            return self
        opened = _open_lock(self.log)
        if opened is None:
            self.log(f"{self.what} runs without the lock")
            return self
        f, d = opened
        if _try_lock(f):
            return self._take(f, d)
        if covered():
            f.close()
            self.covered = True
            return self
        t0 = time.monotonic()
        said = -SAY_EVERY_S
        while True:
            now = time.monotonic() - t0
            if now - said >= SAY_EVERY_S:
                said = now
                self.log(f"{self.what} waits for {holder_said(read_holder(d))}: {now / 60:.0f} min so far, "
                         f"{self.wait_s / 60:.0f} min at most ({d / LOCK_NAME})")
            if _try_lock(f):
                self.log(f"{self.what} took the lock after {now:.0f} s")
                return self._take(f, d)
            if now >= self.wait_s:
                f.close()
                raise RunLockTimeout(
                    f"{self.what}: the machine's run lock was not free in {self.wait_s / 60:.0f} min; it is held by "
                    f"{holder_said(read_holder(d))}. Wait for that run, or stop it, and run again "
                    f"({WAIT_ENV} sets the bound).")
            time.sleep(POLL_S)

    def _take(self, f, d: Path) -> "RunLock":
        self._f, self._dir, self.held = f, d, True
        self.token = uuid.uuid4().hex
        self._since = round(time.time(), 1)
        now = time.time()
        for old in list(d.glob("holder-*.json")) + list(d.glob("note-*.status")):
            try:                                        # a dead holder's record; a killed watcher's file
                dead = (old.suffix == ".json" and not pid_alive(_read_json(old).get("pid"))) \
                    or (old.suffix == ".status" and now - old.stat().st_mtime > STALE_STATUS_S)
                if dead:
                    old.unlink()
            except OSError:
                pass
        if not self.write_holder():
            self.log(f"could not write {_holder_file(d, self.token).name}: runs this one starts are not covered "
                     "and would wait for it")
        self._env_before = os.environ.get(TOKEN_ENV)
        os.environ[TOKEN_ENV] = self.token             # every child started from here on is covered
        _HELD_HERE.append(self)
        return self

    def write_holder(self) -> bool:
        """Write (again, once `workers` is known) this hold's own record. Whether it was written."""
        if not self.held or self._dir is None:
            return False
        info = {"token": self.token, "pid": os.getpid(), "what": self.what, "workers": self.workers,
                "turn_workers": self.turn_workers, "since": self._since, "cwd": os.getcwd()}
        path = _holder_file(self._dir, self.token)
        tmp = path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(info), encoding="utf-8")
            os.replace(tmp, path)
            return True
        except OSError:
            return False

    def note(self, label: str) -> bool:
        """Write this hold into the marker tool's log for as long as this process lives, where the tool takes notes.
        A detached watcher does it (`note-while`), so nothing here waits for the tool. Whether a watcher started."""
        script = markers_script()
        if not self.held or script is None or self._dir is None:
            return False
        self._status_file = self._dir / f"note-{self.token}.status"
        try:
            subprocess.Popen([sys.executable, HERE, "note-while", str(os.getpid()), str(self._status_file),
                              str(script), label],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), close_fds=True)
            return True
        except OSError:
            self._status_file = None
            return False

    def release(self, status: int | None = None) -> None:
        """Drop the hold (the OS would at exit). `status`: the run's exit status, for its note."""
        if self._status_file is not None and status is not None:
            try:
                self._status_file.write_text(str(int(status)), encoding="ascii")
            except OSError:
                pass
        if not self.held:
            return
        self.held = False
        if self in _HELD_HERE:
            _HELD_HERE.remove(self)
        if os.environ.get(TOKEN_ENV) == self.token:
            if self._env_before is None:
                os.environ.pop(TOKEN_ENV, None)
            else:
                os.environ[TOKEN_ENV] = self._env_before
        try:
            _holder_file(self._dir, self.token).unlink()
        except OSError:
            pass
        _unlock(self._f)
        self._f = None


# ---------------------------------------------------------------------------------------------- the marker tool

def markers_script() -> Path | None:
    """The marker tool, where this machine has one: SMACX_RUN_MARKERS (empty: none), else the first line of the
    private checkout's work/run-markers-path.txt. None when unset or not a file."""
    raw = os.environ.get(MARKERS_ENV)
    if raw is None:
        try:
            raw = next((ln.strip() for ln in MARKERS_FILE.read_text(encoding="utf-8").splitlines()
                        if ln.strip() and not ln.lstrip().startswith("#")), "")
        except (OSError, ValueError):
            raw = ""
    if not raw:
        return None
    p = Path(raw)
    return p if p.is_file() else None


def markers_python() -> list[str]:
    py = shutil.which("py")
    return [py] if py else [sys.executable]


def markers_supports(script: Path, sub: str) -> bool:
    """Whether the tool has `sub`: called with no further arguments it prints `sub "...` (its usage) and exits 2.
    An older tool that lacks it prints its status instead. Anything else that goes wrong reads as no."""
    try:
        r = subprocess.run(markers_python() + [str(script), sub], capture_output=True, text=True, errors="replace",
                           stdin=subprocess.DEVNULL, timeout=NOTE_LOOK_S)
        return r.returncode == 2 and (r.stdout or "").strip().startswith(f'{sub} "')
    except Exception:  # noqa: BLE001 - the tool is never needed
        return False


def markers_command(script: Path, sub: str, label: str, command: list[str]) -> list[str]:
    return markers_python() + [str(script), sub, label, "--", *[str(c) for c in command]]


def child_command(status_file: Path, command: list[str], turn: int | None = None) -> list[str]:
    """`command` run by `child`, which writes that it started, then its status, to `status_file` -- so a wrapper's
    own failure (or "no turn") is never read as the command's. `turn`: the workers a granted turn allows."""
    return [sys.executable, HERE, "child", *(["--turn", str(turn)] if turn else []), str(status_file), "--",
            *[str(c) for c in command]]


def read_started(status_file: Path) -> int | None | str:
    """None: the command never started; an int: its status; "started": it started and its child died."""
    try:
        got = status_file.read_text(encoding="ascii").strip()
    except OSError:
        return None
    return int(got) if got.lstrip("-").isdigit() else "started"


def run_noted(label: str, command: list[str], call=None, log=_say) -> int:
    """Run `command` (`call(argv) -> status`), inside the tool's `note` where the tool takes notes. Where the tool
    fails before starting it, the command runs without a note: the tool is never needed."""
    call = call or (lambda argv: subprocess.call(argv))
    command = [str(c) for c in command]
    script = markers_script()
    if script is None or not markers_supports(script, "note"):
        return call(command)
    fd, name = tempfile.mkstemp(prefix="smacx-noted-", suffix=".status")
    os.close(fd)
    status_file = Path(name)
    status_file.unlink()
    try:
        rc = call(markers_command(script, "note", label, child_command(status_file, command)))
        got = read_started(status_file)
        if got is None:
            log(f"the marker tool did not start {label!r} (its status {rc}): it runs without a note")
            return call(command)
        return got if isinstance(got, int) else (rc or 1)
    finally:
        try:
            status_file.unlink()
        except OSError:
            pass


def label(what: str, n: int, unit: str = "workers") -> str:
    return f"SmacxUi, {what}, {n} {unit}"


# ---------------------------------------------------------------------------------------------- watchers

def wait_for_end(pid: int, status_file: Path) -> None:
    """Return once process `pid` has ended, or once its status is written (it may end before this looks)."""
    done = lambda: isinstance(read_started(status_file), int)   # noqa: E731
    if sys.platform == "win32":
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        h = k32.OpenProcess(0x00100000, False, pid)               # SYNCHRONIZE
        if not h:
            return                                              # already gone
        try:
            while not done() and k32.WaitForSingleObject(ctypes.c_void_p(h), 1000) == 0x102:   # WAIT_TIMEOUT
                pass
        finally:
            k32.CloseHandle(ctypes.c_void_p(h))
        return
    while not done() and pid_alive(pid):
        time.sleep(1.0)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="run_lock.py", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="take the lock, note the run, run the command; its status")
    r.add_argument("--what", required=True)
    r.add_argument("--processes", type=int, default=1)
    r.add_argument("command", nargs=argparse.REMAINDER)
    sub.add_parser("status", help="who holds the lock now")
    nw = sub.add_parser("note-while")             # internal: a holder's watcher
    nw.add_argument("pid", type=int)
    nw.add_argument("status_file")
    nw.add_argument("script")
    nw.add_argument("label")
    wp = sub.add_parser("wait-pid")               # internal: the command a holder's note wraps
    wp.add_argument("pid", type=int)
    wp.add_argument("status_file")
    ch = sub.add_parser("child")                  # internal: a command whose start and status are written down
    ch.add_argument("--turn", type=int, default=0)
    ch.add_argument("status_file")
    ch.add_argument("command", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)

    if a.cmd == "status":
        for d in lock_dirs():
            if lock_is_held(d):
                print(f"held by {holder_said(read_holder(d))}")
                return 0
        print("free")
        return 1
    if a.cmd == "note-while":
        script, status_file = Path(a.script), Path(a.status_file)
        if markers_supports(script, "note"):
            subprocess.call(markers_command(script, "note", a.label, [sys.executable, HERE, "wait-pid", str(a.pid),
                                                                      a.status_file]), stdin=subprocess.DEVNULL)
        else:
            wait_for_end(a.pid, status_file)    # no note: only the status file the holder writes to clear up
        try:
            status_file.unlink()
        except OSError:
            pass
        return 0
    if a.cmd == "wait-pid":
        path = Path(a.status_file)
        wait_for_end(a.pid, path)
        got = read_started(path)
        return got if isinstance(got, int) else 1
    command = a.command[1:] if a.command[:1] == ["--"] else a.command
    if not command:
        ap.error("no command after --")
    if a.cmd == "child":
        path = Path(a.status_file)
        path.write_text("started", encoding="ascii")
        env = None
        if a.turn:                                  # we are inside the granted turn: its workers, for this command
            env = dict(os.environ, **{TURN_WORKERS_ENV: str(a.turn), "SMACX_XDIST_WORKERS": str(a.turn)})
        status = 1
        try:
            status = subprocess.call(command, env=env)
        finally:
            path.write_text(str(status), encoding="ascii")
        return status
    # run
    try:
        lock = RunLock(a.what, a.processes).acquire()
    except RunLockTimeout as e:
        _say(str(e))
        return 75
    status = 1
    try:
        if lock.held:
            status = run_noted(label(a.what, a.processes, "processes"), command)
        else:
            status = subprocess.call(command)
        return status
    finally:
        lock.release(status)


if __name__ == "__main__":
    sys.exit(main())
