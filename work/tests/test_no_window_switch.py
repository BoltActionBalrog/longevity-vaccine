"""The LV_NO_WINDOW_TESTS switch (no_window.py): what it skips, and what a SOURCE SCAN finds that would get round it.

Source scans and stubbed starts only: nothing here builds or runs a program.

WHAT THE SCAN CHECKS -- exactly this, no more:
  1. C / C++ programs. Every .cpp, .c, .h and .inc file under work/tests, subfolders included, is read together with
     the files its `#include "..."` lines name that exist under work/tests or src/uimod/src (followed on, through
     those files' own includes), comments stripped. A file whose code so read names a call or flag of OPENS (a
     window, a dialog, a message box, a console, a shell start, a sound) is a program that opens something, and it
     has to stand in PROGRAMS.
  2. Who starts one. The file name of each program in PROGRAMS (quoted, or after a slash) appears in exactly the
     module listed for it, among every .py under work/tests (subfolders included; not this file). In that module
     EVERY process start (STARTS: subprocess.run / Popen / call / check_call / check_output / getoutput /
     getstatusoutput, os.startfile / system /
     spawn* / exec* / popen, asyncio.create_subprocess_*) is preceded, in the same function or fixture, by a call of
     no_window.skip_if_on or no_window.on: same `def`, an earlier line.
  3. Python that opens something itself. In every .py under work/tests, every name in the CODE (tokens: not strings,
     not comments) that matches OPENS_PY -- CREATE_NEW_CONSOLE, MessageBox*, MessageBeep, Beep, winsound, startfile,
     ShellExecute*, AllocConsole, TaskDialog*, mciSend*, PlaySound*, tkinter, webbrowser, CreateWindow*, CreateDialog*,
     DialogBox* -- follows such an ask in the same function or fixture, or its file stands in PY_ALLOWED with the
     reason it opens nothing.

LIMITS -- what it does not see:
  * whether the ask governs the start: an `if` around skip_if_on counts, and so does on() whose answer is ignored;
  * a program reached by a name built at run time, a start or a call through another module (a helper under
    work/scripts, cpp_harness), a function pointer, getattr, or a macro;
  * code carried in a string (a child script written to a file and run) and an `#include <...>`, an include made
    by a macro, or one of a file outside work/tests and src/uimod/src;
  * names outside the lists above: a new kind of window, console or sound is a new entry in OPENS / OPENS_PY;
  * any program that is not built from a C / C++ source under work/tests: a start of a .bat (run_smoke.bat) other than
    through os.startfile (an OPENS_PY name, so seen), the game,
    a system tool or `cmd /c start`, a creation flag given as a number, and a DLL source put on a build command
    line rather than #included are not seen (the last review, 2026-12-21: stated, not scanned).
"""
from __future__ import annotations

import ast
import functools
import io
import re
import subprocess
import sys
import tokenize
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SRC = HERE.parent.parent / "src" / "uimod" / "src"
sys.path.insert(0, str(HERE))

import no_window  # noqa: E402

#: a program under work/tests that makes a window or opens the audio device -> the module that starts it (None: only a
#: person does, by hand)
PROGRAMS = {
    "thinkerdialog_selftest.cpp": "test_thinker_dialog.py",
    "comdlg_selftest.cpp": "test_comdlg_exec.py",
    "pracxfocus_selftest.cpp": "test_pracxfocus.py",
    "edgescroll_selftest.cpp": "test_edgescroll.py",
    "movie_audio/audio_harness.cpp": "test_movie_audio.py",
    "gpuscale/gpuscale_smoke.cpp": None,                    # run_smoke.bat
}
SOURCES = (".cpp", ".c", ".h", ".inc")
#: what gives such a program away in its own code or in the DLL source it includes
OPENS = re.compile(
    r"\b(?:CreateWindow(?:Ex)?[AW]?|CreateDialog\w*|DialogBox\w*|MessageBox(?:Ex)?[AW]?|MessageBeep|Beep|"
    r"TaskDialog\w*|AllocConsole|ShellExecute(?:Ex)?[AW]?|WinExec|GetOpenFileName[AW]?|GetSaveFileName[AW]?|"
    r"PlaySound[AW]?|sndPlaySound[AW]?|mciSendString[AW]?|mciSendCommand[AW]?|waveOutOpen|XAudio2Create|"
    r"DirectSoundCreate\w*)\s*\(|\bCREATE_NEW_CONSOLE\b")
#: the same in Python: names in the code
OPENS_PY = re.compile(r"CREATE_NEW_CONSOLE|MessageBox\w*|MessageBeep|Beep|winsound|startfile|ShellExecute\w*|"
                      r"AllocConsole|TaskDialog\w*|mciSend\w*|PlaySound\w*|sndPlaySound\w*|tkinter|webbrowser|"
                      r"CreateWindow\w*|CreateDialog\w*|DialogBox\w*")
_PY_HINT = re.compile(r"CREATE_NEW_CONSOLE|MessageB|Beep|winsound|startfile|ShellExecute|AllocConsole|TaskDialog|"
                      r"mciSend|PlaySound|tkinter|webbrowser|CreateWindow|CreateDialog|DialogBox")
#: a .py whose code names one of OPENS_PY and opens nothing -> why
PY_ALLOWED = {
    "image_emu.py": "MessageBeep is a name in the emulator's import table (its argument count): the stub is emulated",
}
#: what starts a process: (module, function names)
STARTS = {"subprocess": {"run", "Popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput"},
          "os": {"startfile", "system", "popen", "spawnl", "spawnle", "spawnlp", "spawnlpe", "spawnv", "spawnve",
                 "spawnvp", "spawnvpe", "execl", "execle", "execlp", "execlpe", "execv", "execve", "execvp", "execvpe"},
          "asyncio": {"create_subprocess_exec", "create_subprocess_shell"}}
_INCLUDE = re.compile(r'^[ \t]*#[ \t]*include[ \t]*"([^"]+)"', re.M)


@functools.lru_cache(maxsize=None)
def _code(p: Path) -> str:
    text = p.read_text(encoding="utf-8", errors="replace")
    return re.sub(r"//.*", "", re.sub(r"/\*.*?\*/", "", text, flags=re.S))


def _included(p: Path, roots: tuple[Path, ...]) -> list[Path]:
    """`p` and every file its `#include "..."` lines reach under `roots`, followed on."""
    seen, todo = [], [p.resolve()]
    while todo:
        f = todo.pop()
        if f in seen:
            continue
        seen.append(f)
        for name in _INCLUDE.findall(_code(f)):
            g = (f.parent / name).resolve()
            if g.is_file() and any(g.is_relative_to(r) for r in roots):
                todo.append(g)
    return seen


def opens(p: Path, roots: tuple[Path, ...] | None = None) -> list[str]:
    """What `p`, read with what it includes (under `roots`: work/tests and src/uimod/src), opens: 'file: call' for each
    hit."""
    roots = roots or (HERE, SRC)
    return [f.name + ": " + re.sub(r"\s*[(]$", "", m.group(0))
            for f in _included(p, roots) for m in OPENS.finditer(_code(f))]


def programs(root: Path | None = None, roots: tuple[Path, ...] | None = None) -> dict[str, list[str]]:
    """Every source file under `root` (work/tests; subfolders included) that opens something -> what it opens."""
    root = root or HERE
    found = {}
    for p in sorted(root.rglob("*")):
        if p.suffix in SOURCES and p.is_file() and "__pycache__" not in p.parts:
            hits = opens(p, roots)
            if hits:
                found[p.relative_to(root).as_posix()] = hits
    return found


def modules(root: Path | None = None) -> list[Path]:
    root = root or HERE
    return [p for p in sorted(root.rglob("*.py")) if "__pycache__" not in p.parts]


@functools.lru_cache(maxsize=None)
def _tree(p: Path) -> ast.Module:
    return ast.parse(p.read_text(encoding="utf-8", errors="replace"))


def _asked_before(tree: ast.Module, line: int) -> bool:
    """A call of no_window.skip_if_on / no_window.on stands on an earlier line of the innermost def holding `line`."""
    defs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and n.lineno <= line <= n.end_lineno]
    if not defs:
        return False
    fn = max(defs, key=lambda n: n.lineno)
    return any(isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr in ("skip_if_on", "on")
               and isinstance(c.func.value, ast.Name) and c.func.value.id == "no_window" and c.lineno < line
               for c in ast.walk(fn))


def unasked_starts(p: Path) -> list[str]:
    """Every process start in module `p` with no ask before it in its own def: 'line: call'."""
    tree = _tree(p)
    alias = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            alias.update({a.asname or a.name: a.name for a in n.names})
        elif isinstance(n, ast.ImportFrom) and n.module in STARTS:
            alias.update({a.asname or a.name: f"{n.module}.{a.name}" for a in n.names})
    out = []
    for c in ast.walk(tree):
        if not isinstance(c, ast.Call):
            continue
        f = c.func
        what = (f"{alias.get(f.value.id, f.value.id)}.{f.attr}" if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name)
                else alias.get(f.id, "") if isinstance(f, ast.Name) else "")
        mod, _, name = what.partition(".")
        if name in STARTS.get(mod, ()) and not _asked_before(tree, c.lineno):
            out.append(f"{c.lineno}: {what}")
    return out


def unasked_opens(p: Path) -> list[str]:
    """Every OPENS_PY name in the code of `p` with no ask before it in its own def: 'line: name'."""
    text = p.read_text(encoding="utf-8", errors="replace")
    if not _PY_HINT.search(text):
        return []
    hits = [(t.start[0], t.string) for t in tokenize.generate_tokens(io.StringIO(text).readline)
            if t.type == tokenize.NAME and OPENS_PY.fullmatch(t.string)]
    return [f"{line}: {name}" for line, name in hits if not _asked_before(_tree(p), line)]


def _names(program: str, root: Path | None = None) -> set[str]:
    """The modules under `root` (work/tests) that name `program`'s file."""
    root = root or HERE
    name = re.escape(program.rsplit("/", 1)[-1])
    return {p.relative_to(root).as_posix() for p in modules(root) if p != Path(__file__).resolve()
            and re.search(rf'["\'/]{name}["\']', p.read_text(encoding="utf-8", errors="replace"))}


# ---------------------------------------------------------------- the scan, on this tree
def test_every_program_that_opens_something_is_listed():
    found = programs()
    assert set(found) == set(PROGRAMS), (
        "a test program that makes a window, a console or a sound goes through no_window.py and into PROGRAMS: "
        + "; ".join(f"{k} ({', '.join(v[:3])})" for k, v in found.items() if k not in PROGRAMS))


@pytest.mark.parametrize("program,module", sorted(PROGRAMS.items(), key=lambda kv: kv[0]))
def test_only_a_module_that_asks_first_starts_it(program, module):
    assert _names(program) == ({module} if module else set())
    if module:
        assert unasked_starts(HERE / module) == [], f"{module}: a start with no no_window ask before it in its def"


def test_no_python_test_opens_something_unasked():
    bad = {p.relative_to(HERE).as_posix(): u for p in modules() if (u := unasked_opens(p))
           and p.relative_to(HERE).as_posix() not in PY_ALLOWED}
    assert bad == {}, "ask no_window.skip_if_on(...) first, in the same function or fixture"
    for name in PY_ALLOWED:
        assert unasked_opens(HERE / name), f"{name} no longer names anything of OPENS_PY: take it out of PY_ALLOWED"


# ---------------------------------------------------------------- the scan, on made-up trees: what it catches
@pytest.mark.parametrize("call", ["AllocConsole()", "TaskDialogIndirect(0, 0, 0, 0)", 'mciSendStringW(L"play x", 0, 0, 0)',
                                  'ShellExecuteW(0, 0, L"x", 0, 0, 1)', "MessageBoxW(0, 0, 0, 0)", "PlaySoundW(0, 0, 0)",
                                  "CreateWindowExW(0)", "DialogBoxParamW(0)", "GetOpenFileNameW(&o)"])
def test_the_scan_knows_the_call(tmp_path, call):
    (tmp_path / "a_selftest.cpp").write_text("int main() { %s; }\n" % call, encoding="utf-8")
    (tmp_path / "b_selftest.cpp").write_text("int main() { /* %s; */ return 0; }  // %s\n" % (call, call), encoding="utf-8")
    assert list(programs(tmp_path)) == ["a_selftest.cpp"]


def test_the_scan_reads_headers_templates_subfolders_and_the_dll_source_they_include(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "c.inc").write_text("MessageBoxW(0, 0, 0, 0);\n", encoding="utf-8")
    (tmp_path / "d.h").write_text("inline void f() { AllocConsole(); }\n", encoding="utf-8")
    (tmp_path / "sub" / "e_selftest.cpp").write_text('#include "../uses.h"\nint main() {}\n', encoding="utf-8")
    (tmp_path / "uses.h").write_text('#include "d.h"\n', encoding="utf-8")
    # the DLL's own update.cpp starts the updater with CREATE_NEW_CONSOLE: a test that compiles it in starts that
    (tmp_path / "f_selftest.cpp").write_text(f'#include "{(SRC / "update.cpp").as_posix()}"\nint main() {{}}\n',
                                             encoding="utf-8")
    (tmp_path / "g_selftest.cpp").write_text('#include "nowhere.h"\nint main() {}\n', encoding="utf-8")
    found = programs(tmp_path, roots=(tmp_path, SRC))
    assert sorted(found) == ["c.inc", "d.h", "f_selftest.cpp", "sub/e_selftest.cpp", "uses.h"]
    assert "update.cpp: CREATE_NEW_CONSOLE" in found["f_selftest.cpp"]
    assert found["sub/e_selftest.cpp"] == ["d.h: AllocConsole"]


def test_the_scan_ties_each_start_to_its_own_ask(tmp_path):
    m = tmp_path / "test_x.py"
    m.write_text('''import subprocess as sp
from subprocess import run
import os
import no_window

def asked():
    no_window.skip_if_on("makes a window")
    sp.run(["x_selftest.exe"])

def asked_by_answer():
    mode = ["quiet"] if no_window.on() else []
    sp.Popen(["x_selftest.exe"] + mode)

def asked_too_late():
    sp.run(["x_selftest.exe"])
    no_window.skip_if_on("makes a window")

def not_asked():
    run(["x_selftest.exe"])

def asked_elsewhere():
    os.startfile("x_selftest.exe")

def outer():
    no_window.skip_if_on("makes a window")
    def inner():
        sp.check_output(["x_selftest.exe"])
    return inner

def through_the_shell():
    sp.getoutput("x_selftest.exe")
    sp.getstatusoutput("x_selftest.exe")
''', encoding="utf-8")
    assert sorted(unasked_starts(m), key=lambda s: int(s.split(":")[0])) == [
        "15: subprocess.run", "19: subprocess.run", "22: os.startfile", "27: subprocess.check_output",
        "31: subprocess.getoutput", "32: subprocess.getstatusoutput"]


def test_the_scan_reads_python_that_opens_something_itself(tmp_path):
    m = tmp_path / "sub"
    m.mkdir()
    (m / "test_box.py").write_text('''"""Says CREATE_NEW_CONSOLE and MessageBoxW in its text: no call."""
import ctypes, subprocess, winsound
import no_window

def test_a():
    ctypes.windll.user32.MessageBoxW(0, "x", "y", 0)

def test_b():
    subprocess.run(["cmd"], creationflags=subprocess.CREATE_NEW_CONSOLE)

def test_c():
    no_window.skip_if_on("opens a console")
    subprocess.run(["cmd"], creationflags=subprocess.CREATE_NEW_CONSOLE)

def test_d():
    os.startfile("x.txt")   # MessageBeep in a comment
''', encoding="utf-8")
    assert [p.name for p in modules(tmp_path)] == ["test_box.py"]
    assert unasked_opens(m / "test_box.py") == ["2: winsound", "6: MessageBoxW", "9: CREATE_NEW_CONSOLE", "16: startfile"]


# ---------------------------------------------------------------- the switch, with every start stubbed
@pytest.fixture
def no_program(monkeypatch):
    """Any attempt to build or start a program is an error."""
    import cpp_harness

    def refuse(*a, **k):
        raise AssertionError(f"a program would have been built or started: {a[:1]}")
    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(cpp_harness, "build", refuse)
    monkeypatch.setattr(cpp_harness, "have_toolchain", lambda: True)


def _starts(tmp_path):
    import test_comdlg_exec as c
    import test_movie_audio as a
    import test_pracxfocus as f
    import test_thinker_install_review as r
    return {
        "comdlg": lambda: c.setup.__wrapped__(None, None),
        "comdlg run": lambda: c._run((Path("x.exe"), Path("b"), Path("i"))),
        "pracxfocus": lambda: f.results.__wrapped__(),
        "movie_audio play": lambda: a._run(Path("x.exe"), "play", "auto", "300"),
        "movie_audio abuse": lambda: a._run(Path("x.exe"), "abuse", "auto"),
        "install_review console": lambda: r.test_arrow_keys_are_read_in_a_console_spawned_like_the_games_update_window(
            tmp_path),
    }


@pytest.mark.parametrize("which", ["comdlg", "comdlg run", "pracxfocus", "movie_audio play", "movie_audio abuse",
                                   "install_review console"])
def test_with_the_switch_nothing_is_started(which, monkeypatch, no_program, tmp_path):
    start = _starts(tmp_path)[which]
    monkeypatch.delenv("LONGEVITY_REQUIRE_E2E", raising=False)
    monkeypatch.setenv(no_window.SWITCH, "1")
    with pytest.raises(pytest.skip.Exception, match=no_window.SWITCH):
        start()
    # a release gate does not skip: it fails, and says why
    monkeypatch.setenv("LONGEVITY_REQUIRE_E2E", "1")
    with pytest.raises(pytest.fail.Exception, match="unset it"):
        start()


def test_the_audio_checks_that_open_no_device_still_run_under_the_switch(monkeypatch, no_program):
    import test_movie_audio as a
    monkeypatch.setenv(no_window.SWITCH, "1")
    for args in (("parse", "auto"), ("ini", "x.ini"), ("probe",)):
        with pytest.raises(AssertionError, match="would have been built or started"):
            a._run(Path("x.exe"), *args)


@pytest.mark.parametrize("value,expect", [(None, False), ("", False), ("0", False), ("1", True), ("yes", True)])
def test_what_counts_as_set(value, expect, monkeypatch):
    monkeypatch.delenv(no_window.SWITCH, raising=False)
    if value is not None:
        monkeypatch.setenv(no_window.SWITCH, value)
    assert no_window.on() is expect
    if not expect:
        no_window.skip_if_on("does nothing here")
