r"""refs\thinker must be the pinned Thinker Mod build's source (work\scripts\thinker_source_pin.py).

The standing conflict tests (test_thinker_overlap.py and the site tests of uimod's hooks) read Thinker's source from
refs\thinker\src, a gitignored clone. Before this pin nothing tracked said which tag it must be on: a clone left on
an older tag passed or failed for reasons that had nothing to do with the build uimod.dll is pinned to. A wrong
clone now fails HERE, by name, with the command that fixes it.

The copies of each pinned release's source the re-pin resolver reads (refs\thinker-pr) are pinned the same way
(RELEASES). And every test run, whatever it runs, measures all of these trees once and fails when one is another source
(conftest's pytest_sessionstart / pytest_sessionfinish): what follows is the backstop that names the test.

THE GUARD. conftest's `thinker_clone` fixture is the one place a test gets the clone from: it measures the clone
against the pin once per run and fails with the pin's message. The last part of this module reads every module of
this folder and fails on a test or a fixture that reads the clone without standing behind that fixture.

No game, no DLL. The clone is a local reference: absent, the clone's own tests skip (need_local) and the rest run.
"""
from __future__ import annotations

import ast
import hashlib
import io
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "scripts"))

import thinker_overlap as T  # noqa: E402
import thinker_source_pin as SP  # noqa: E402
import version as V  # noqa: E402


def test_the_source_pin_is_the_build_uimod_is_pinned_to():
    """One re-pin moves both: version.py's tag (the DLL uimod.dll accepts) and the source the conflicts are read from."""
    assert SP.TAG == V.THINKER_SUPPORTED_TAG == "v" + V.THINKER_SUPPORTED_VERSION
    assert len(SP.COMMIT) == 40 and len(SP.DIGEST) == 64
    assert SP.SRC == T.THINKER_SRC, "the pin holds the tree thinker_overlap.py reads"


def test_refs_thinker_is_the_pinned_tags_source(need_local):
    """The pin's own measurement, not the shared guard's cached verdict (which is this same call, made once)."""
    src = need_local(SP.SRC / "patch.cpp", "the Thinker source clone (refs/thinker)").parent
    bad = SP.problem(src)
    assert not bad, bad
    assert SP.describe(src).startswith(f"Thinker Mod {SP.TAG}")


def _git(*args) -> str:
    r = subprocess.run(["git", "-C", str(SP.SRC.parent), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_the_pinned_digest_is_what_git_gives_for_the_tag(thinker_clone):
    """DIGEST derived WITHOUT the pin's hashing and without its path rule: `git ls-tree -r <tag>` names the blob of
    every file, this test picks the read files with its own expression, and the digest is the SHA-256 of those
    lines. The tag is the pinned commit; and the pin's two ways (from git, from the files on disk) agree with it."""
    assert _git("rev-parse", f"{SP.TAG}^{{commit}}").strip() == SP.COMMIT
    mine = re.compile(r"src/[^/]+\.(cpp|h)|docs/thinker\.ini")
    rows = []
    for ln in _git("ls-tree", "-r", SP.TAG).splitlines():
        meta, path = ln.split("\t", 1)
        if mine.fullmatch(path):
            rows.append((path, meta.split()[2]))
    assert len(rows) == 91 and ("docs/thinker.ini" in dict(rows)) and not [p for p, _ in rows if p.count("/") != 1]
    want = hashlib.sha256("".join(f"{oid} {p}\n" for p, oid in sorted(rows)).encode()).hexdigest()
    assert SP.DIGEST == want
    assert SP.digest_from_git(SP.TAG) == SP.digest_from_git(SP.COMMIT) == want
    assert SP.digest(thinker_clone) == want and SP.read_files(thinker_clone) == {p: oid for p, oid in rows}


def test_every_release_copy_the_resolver_reads_is_pinned_by_gits_digest(thinker_clone):
    """RELEASES: one digest per build that has a table, each derived here from `git ls-tree` of its tag (this test's own
    path expression), so the pin of refs\\thinker-pr\\_vXY\\src is what git says the tag holds."""
    pinned = {"v" + f.stem.split("_v")[1] for f in (ROOT / "work" / "thinker-repin").glob("thinker_sites_v*.json")}
    assert set(SP.RELEASES) == pinned >= {SP.TAG}
    mine = re.compile(r"src/[^/]+\.(cpp|h)")
    for tag, want in SP.RELEASES.items():
        rows = sorted((path, meta.split()[2]) for meta, path in
                      (ln.split("\t", 1) for ln in _git("ls-tree", "-r", tag).splitlines()) if mine.fullmatch(path))
        assert len(rows) >= 70 and hashlib.sha256("".join(f"{o} {p}\n" for p, o in rows).encode()).hexdigest() == want, tag


@pytest.mark.parametrize("tag", list(SP.RELEASES))
def test_a_release_copy_on_disk_is_its_tags_source(need_local, tag):
    need_local(SP.release_src(tag) / "patch.cpp", f"the Thinker {tag} source")
    assert SP.release_problem(SP.release_src(tag), tag) == ""


def test_an_edited_release_copy_is_refused_by_name_and_by_the_resolver(need_local, thinker_clone, tmp_path,
                                                                           monkeypatch, capsys):
    """One changed character in the copy the resolver reads: the pin names the tree and the release, the resolver's
    command line refuses it before it touches the output, and so do the checks every test run makes (problems)."""
    import shutil
    import thinker_resolve as R
    dll = need_local(ROOT / "refs" / "thinker-release" / "v5.6.2" / "thinker.dll", "the official thinker.dll v5.6.2")
    real = need_local(SP.release_src("v5.6.2") / "patch.cpp", "the Thinker v5.6.2 source").parent
    src = tmp_path / "refs" / "thinker-pr" / "_v562" / "src"
    shutil.copytree(real, src)
    assert SP.release_problem(src, "v5.6.2") == "" and SP.release_problem(src, "v5.6.1")
    path = src / "path.cpp"
    path.write_bytes(path.read_bytes().replace(b"veh_who()", b"veh_who( )", 1))
    bad = SP.release_problem(src, "v5.6.2")
    assert bad.startswith(f"{src} is not Thinker Mod v5.6.2's source (Thinker Mod v5.6.2, not a git clone; digest ")
    out = tmp_path / "out"
    assert R.main(["--dll", str(dll), "--src", str(src), "--out", str(out)]) == 2
    assert "refused: " + bad in capsys.readouterr().err and not out.exists()
    monkeypatch.setattr(SP, "ROOT", tmp_path)                   # (the clone's path is a constant: only the copies move)
    assert SP.problems() == [bad]


def test_every_run_measures_the_source_trees_and_fails_on_another_source():
    """conftest's automatic check, end to end: a run of one passing test that reads no Thinker source at all, beside a
    clone that is not the pin (the measurement replaced by its message), says so and exits 1; beside the pinned
    trees the same run exits 0. A child pytest each, ~1 s (no timing log): what is tested is a run's exit code."""
    import os
    test = "test_thinker_source_pin.py::test_the_source_pin_is_the_build_uimod_is_pinned_to"
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")} | {"SMACX_TIMINGS": "0"}
    child = ("import sys; sys.path[:0] = {path!r}; import pytest, thinker_source_pin as SP; SP.problems = lambda: {bad!r}; "
             "sys.exit(pytest.main([{test!r}, '-n', '0', '-p', 'no:cacheprovider']))")
    for bad, code in (([], 0), (["the clone is on another tag"], 1)):
        r = subprocess.run([sys.executable, "-c", child.format(path=[str(TESTS), str(SCRIPTS)], bad=bad, test=test)],
                           capture_output=True, text=True, timeout=120, cwd=TESTS, env=env)
        assert r.returncode == code and "1 passed" in r.stdout, r.stdout + r.stderr
        assert ("THIS RUN FAILS: Thinker's source is not the pinned one" in r.stdout) == bool(bad)
        assert all(b in r.stdout for b in bad)


def test_a_run_from_the_repo_root_gets_the_check_or_runs_nothing():
    r"""The check is made by work\tests\conftest.py at the session's start, so only when pytest loads that conftest
    before the session starts: a run that names work\tests, or a file in it, from the repo ROOT does, and is failed
    beside another source like any run. A bare `py -m pytest` from the root reaches the conftest only while collecting,
    too late for the check -- and too late for its `pytest_plugins`, which pytest then refuses: the run stops at
    collection (exit 2) and runs none of these tests. If the conftest ever stops declaring plugins, that run would
    collect and pass with no check: this test fails first. Two child pytests, ~1 s each (the bare one with the big
    folders ignored: what is tested is that it stops at work\tests)."""
    import os
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")} | {"SMACX_TIMINGS": "0"}
    test = "work/tests/test_thinker_source_pin.py::test_the_source_pin_is_the_build_uimod_is_pinned_to"
    child = ("import sys; sys.path[:0] = {path!r}; import pytest, thinker_source_pin as SP; "
             "SP.problems = lambda: ['the clone is on another tag']; sys.exit(pytest.main({args!r}))")
    r = subprocess.run([sys.executable, "-c", child.format(path=[str(TESTS), str(SCRIPTS)], args=[
        test, "-n", "0", "-p", "no:cacheprovider"])], capture_output=True, text=True, timeout=120, cwd=ROOT, env=env)
    assert r.returncode == 1 and "1 passed" in r.stdout, r.stdout + r.stderr
    assert "THIS RUN FAILS: Thinker's source is not the pinned one" in r.stdout
    ignore = [f"--ignore={d.name}" for d in ROOT.iterdir() if d.is_dir() and d.name not in ("work", ".git")] + \
        [f"--ignore={d.relative_to(ROOT).as_posix()}" for d in (ROOT / "work").iterdir() if d.is_dir() and d.name != "tests"]
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--co", *ignore],
                       capture_output=True, text=True, timeout=120, cwd=ROOT, env=env)
    assert r.returncode == 2 and "Defining 'pytest_plugins' in a non-top-level conftest" in r.stdout and \
        "no tests collected" in r.stdout, r.stdout + r.stderr


def test_the_pin_covers_every_file_the_tools_open_in_the_clone(thinker_clone, monkeypatch):
    """Every file of the clone the conflict tools open -- watched, not listed from memory -- is one the digest
    covers. docs\\thinker.ini is one of them (load_ini_defaults): the digest of src\\*.cpp and *.h alone, as the pin
    first had it, left the option defaults the bypass pass gates a write on outside the pin."""
    import thinker_ports as TP
    opened, real = set(), io.open

    def spy(f, *a, **k):
        opened.add(Path(f).resolve())
        return real(f, *a, **k)

    monkeypatch.setattr(io, "open", spy)
    th = T.load_thinker(thinker_clone)
    T.ThinkerSource(thinker_clone, ptr=th["ptr"]) if "ptr" in th else T.ThinkerSource(thinker_clone)
    ini = T.load_ini_defaults(thinker_clone)
    TP.writes_near(0x514050, 0x514055, thinker_clone)
    monkeypatch.undo()
    clone = thinker_clone.parent.resolve()
    read = {p.relative_to(clone).as_posix() for p in opened if clone in p.parents}
    covered = set(SP.read_files(thinker_clone))
    assert read - covered == set(), "the tools read files of the clone the pin's digest does not cover"
    assert "docs/thinker.ini" in read and ini and len(read) > 80
    # (the single files the site tests read by name are src/*.cpp and src/*.h: the scan below finds every reader)


def test_another_tags_source_is_refused_with_the_fix(need_local):
    """The previous build's release source: named for what it is, with the command that moves the clone."""
    old = need_local(ROOT / "refs" / "thinker-pr" / "_v561" / "src" / "patch.cpp", "the Thinker 5.6.1 source").parent
    bad = SP.problem(old)
    assert f"is not Thinker Mod {SP.TAG}'s source (Thinker Mod v5.6.1" in bad
    assert f"`git -C refs\\thinker checkout {SP.TAG}`" in bad and "thinker_source_pin.py" in bad


def test_the_clone_is_read_as_itself_inside_a_git_hook(thinker_clone, monkeypatch):
    """git runs a hook with GIT_DIR set to the repository being committed to, which wins over `git -C <clone>`: the
    pre-commit guards' run would then take this repo's HEAD for the clone's and call the pinned clone another source."""
    here = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--absolute-git-dir"], capture_output=True, text=True)
    if here.returncode != 0:
        pytest.skip("this tree is no git repository")
    monkeypatch.setenv("GIT_DIR", here.stdout.strip())
    assert SP.problem(thinker_clone) == "" and SP.digest_from_git(SP.TAG) == SP.DIGEST


def test_no_git_to_ask_is_no_failure(thinker_clone, monkeypatch):
    """The pin goes by the files: with no git on PATH the pinned clone is the pinned source, the check every run makes
    passes, and the tool still says what the tree is. (The final review, 2026-12-21: every run was a pytest
    INTERNALERROR, a FileNotFoundError out of conftest's session start.) Only --from-git needs git, and says so."""
    real = subprocess.run

    def no_git(cmd, *a, **k):
        if cmd and cmd[0] == "git":
            raise FileNotFoundError(2, "The system cannot find the file specified", "git")
        return real(cmd, *a, **k)
    monkeypatch.setattr(SP.subprocess, "run", no_git)
    assert SP.problem(thinker_clone) == "" and SP.problems() == []
    assert SP.describe(thinker_clone) == f"Thinker Mod {SP.TAG}, a git clone whose HEAD git did not give"
    with pytest.raises(ValueError, match="git could not be run"):
        SP.digest_from_git(SP.TAG)
    assert SP.main(["thinker_source_pin.py"]) == 0


def test_the_same_files_at_another_commit_are_the_pinned_source(thinker_clone, monkeypatch, capsys):
    """A clone checked out at another commit whose read files are the pinned ones (a re-tag, a merge that touched none
    of them) is the same source: accepted, with a note that only the commit differs -- not refused with the same
    digest printed twice."""
    monkeypatch.setattr(SP, "_head", lambda src: "0" * 40)
    assert SP.problem(thinker_clone) == "" and SP.problems() == []
    assert SP.main(["thinker_source_pin.py"]) == 0
    out = capsys.readouterr().out
    assert "OK: the pinned source" in out and \
        f"note: its git HEAD is {'0' * 12}, not the pinned commit {SP.COMMIT[:12]}: the same files" in out


def test_an_edited_source_is_refused(tmp_path):
    """The digest is of the files, not of the tag's name: one changed byte in one file is another source, and so is a
    missing or an extra file. (Line endings are not: a checkout with CRLF is the same source.)"""
    (tmp_path / "patch.cpp").write_bytes(b"bool patch_setup() {\n    return true;\n}\n")
    (tmp_path / "main.h").write_bytes(b'#define MOD_VERSION "Thinker Mod v5.6.2"\n')
    a = SP.digest(tmp_path)
    assert SP.problem(tmp_path) and "Thinker Mod v5.6.2, not a git clone" in SP.problem(tmp_path)
    (tmp_path / "patch.cpp").write_bytes(b"bool patch_setup() {\r\n    return true;\r\n}\r\n")
    assert SP.digest(tmp_path) == a
    (tmp_path / "patch.cpp").write_bytes(b"bool patch_setup() {\n    return false;\n}\n")
    b = SP.digest(tmp_path)
    (tmp_path / "extra.cpp").write_bytes(b"")
    assert len({a, b, SP.digest(tmp_path)}) == 3


def test_the_option_defaults_are_part_of_the_source(tmp_path):
    """docs\\thinker.ini beside the source folder is read by the conflict report, so it is in the digest: changing a
    default, or losing the file, is another source -- and the message says the file is missing."""
    src = tmp_path / "anything" / "src"
    src.mkdir(parents=True)
    (src / "patch.cpp").write_bytes(b"bool patch_setup() {\n    return true;\n}\n")
    (src / "main.h").write_bytes(b'#define MOD_VERSION "Thinker Mod v5.6.2"\n')
    none = SP.digest(src)
    assert "no docs\\thinker.ini beside src" in SP.problem(src)
    (tmp_path / "anything" / "docs").mkdir()
    ini = tmp_path / "anything" / "docs" / "thinker.ini"
    ini.write_bytes(b"[thinker]\nrender_high_detail=1\n")
    a = SP.digest(src)
    assert T.load_ini_defaults(src) == {"render_high_detail": "1"} and "no docs" not in SP.problem(src)
    ini.write_bytes(b"[thinker]\nrender_high_detail=0\n")
    b = SP.digest(src)
    assert len({none, a, b}) == 3
    (src / "lib").mkdir()
    (src / "lib" / "ini.c").write_bytes(b"/* not read by any tool */\n")
    (tmp_path / "anything" / "docs" / "modmenu.txt").write_bytes(b"not read\n")
    assert SP.digest(src) == b and set(SP.read_files(src)) == {"src/patch.cpp", "src/main.h", "docs/thinker.ini"}


# ---------------------------------------------------------------- every reader of the clone stands behind the guard
#
# A test "reads the clone" when its code names a path into refs\thinker:
#   - the path spelled out (`<... refs> / "thinker"`, or a string holding refs/thinker/...);
#   - a name bound to one: a module constant built from it (THINKER_SRC ...), here or in a tool or another test
#     module it imports (thinker_overlap's THINKER_SRC, thinker_source_pin's SRC);
#   - a helper that does, of its own module or imported from another (followed one module deep);
#   - a call of a function whose source parameter DEFAULTS to the clone and is not given (load_thinker(),
#     port_design(va, consumer) ...: found in the tools' own signatures, not listed here).
# Such a test, or fixture, must have conftest's `thinker_clone` among its arguments, itself or through a fixture of
# its module. What the scan cannot see: a path assembled from parts it does not recognise (a variable holding
# "thinker"), and a tool started as a separate process with its default source.

GUARD = "thinker_clone"
TESTS = Path(__file__).resolve().parent
SCRIPTS = ROOT / "work" / "scripts"
#: readers the guard does not belong on, each with its reason. Anything else found unguarded FAILS.
NOT_HELD_TO_THE_PIN = {
    ("test_thinker_source_pin.py", "test_the_source_pin_is_the_build_uimod_is_pinned_to"):
        "compares two paths; opens nothing",
    ("test_thinker_source_pin.py", "test_refs_thinker_is_the_pinned_tags_source"):
        "the pin's own measurement of the clone: the very call the guard makes once and hands out",
    ("test_thinker_source_pin.py", "test_the_guard_skips_an_absent_clone_and_fails_another_tag_with_the_pins_message"):
        "the guard's own test: it names the clone's path to compare, and opens nothing of it",
    ("test_thinker_ini.py", "test_compiled_data_is_current"):
        "gen_thinker_data.py reads git OBJECTS of the clone by tag (git show / ls-tree), not the checked-out files",
    ("test_thinker_ini.py", "test_real_stock_file_reads_clean_and_merges_from_5_3"):
        "reads `git show v5.3:docs/thinker.ini`, a git object named by tag, not the checked-out file",
    ("test_thinker_chain.py", "test_no_thinker_source_writes_inside_a_setup_range"):
        "reads EVERY Thinker tree under refs, whatever its version: what it asserts must hold for all of them",
}
_CLONE_STR = re.compile(r"refs[\\/]+thinker([\\/]|$)")
_DEF = (ast.FunctionDef, ast.AsyncFunctionDef)


def _is_clone_path(n: ast.AST) -> bool:
    """`<... refs> / "thinker"` (not `"staging" / "thinker"`), or a string that holds a path into refs/thinker/."""
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return bool(_CLONE_STR.search(n.value))
    if not (isinstance(n, ast.BinOp) and isinstance(n.op, ast.Div) and isinstance(n.right, ast.Constant)
            and n.right.value == "thinker"):
        return False
    left = n.left.right if isinstance(n.left, ast.BinOp) and isinstance(n.left.op, ast.Div) else n.left
    if isinstance(left, ast.Constant):
        return left.value == "refs"
    name = left.id if isinstance(left, ast.Name) else left.attr if isinstance(left, ast.Attribute) else ""
    return name.lower().strip("_") == "refs"


def _uses_guard(node: ast.AST) -> bool:
    """`pytest.mark.usefixtures(..., "thinker_clone", ...)` somewhere in the expression."""
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "usefixtures"
               and any(isinstance(a, ast.Constant) and a.value == GUARD for a in n.args) for n in ast.walk(node))


def _is_fixture(fn) -> bool:
    for d in fn.decorator_list:
        d = d.func if isinstance(d, ast.Call) else d
        if (isinstance(d, ast.Attribute) and d.attr == "fixture") or (isinstance(d, ast.Name) and d.id == "fixture"):
            return True
    return False


class _Facts:
    """What one piece of code (a function's body and decorators, a default, a module-level value) says, read once:
    whether it spells the clone's path, the names it uses, the `alias.attr` pairs, and its calls."""
    __slots__ = ("path", "names", "attrs", "calls")

    def __init__(self, nodes, skip: set):
        self.path, self.names, self.attrs, self.calls = False, set(), set(), []
        for top in nodes:
            for n in ast.walk(top):
                if id(n) in skip:
                    continue
                if isinstance(n, ast.Name):
                    self.names.add(n.id)
                elif isinstance(n, ast.Attribute):
                    if isinstance(n.value, ast.Name):
                        self.attrs.add((n.value.id, n.attr))
                elif isinstance(n, ast.Call):
                    f = n.func
                    key = (None, f.id) if isinstance(f, ast.Name) else \
                        (f.value.id, f.attr) if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else None
                    if key:
                        open_ended = any(isinstance(a, ast.Starred) for a in n.args) or any(k.arg is None for k in n.keywords)
                        self.calls.append((key, len(n.args), {k.arg for k in n.keywords}, open_ended))
                if not self.path and _is_clone_path(n):
                    self.path = True


class _Parsed:
    """A module, parsed once: its functions, their arguments, and the facts of each piece (whatever the world is)."""

    def __init__(self, text: str):
        tree = ast.parse(text)
        doc = set()                                              # docstrings: prose, not code
        self.imports, self.from_imports = [], []                # (module, alias) / (module, name, alias)
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                self.imports += [(a.name, a.asname or a.name) for a in n.names]
            elif isinstance(n, ast.ImportFrom):
                self.from_imports += [(n.module, a.name, a.asname or a.name) for a in n.names]
            elif isinstance(n, (ast.Module, ast.ClassDef, *_DEF)) and n.body and isinstance(n.body[0], ast.Expr) \
                    and isinstance(n.body[0].value, ast.Constant):
                doc.add(id(n.body[0].value))
        self.funcs, self.owner = [n for n in tree.body if isinstance(n, _DEF)], {}
        self.top = {f.name for f in self.funcs}
        for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
            self.funcs += [n for n in cls.body if isinstance(n, _DEF)]
            self.owner.update({n.name: cls.name for n in cls.body if isinstance(n, _DEF)})
        self.entry = {f.name for f in self.funcs if f.name.startswith("test") or _is_fixture(f)}
        self.fixtures = {f.name for f in self.funcs if _is_fixture(f)}
        self.args = {f.name: {a.arg for a in f.args.posonlyargs + f.args.args + f.args.kwonlyargs} for f in self.funcs}
        self.marked = {f.name for f in self.funcs if any(_uses_guard(d) for d in f.decorator_list)}
        # `pytestmark = pytest.mark.usefixtures("thinker_clone")`: every test of the module stands behind the guard
        self.all_held = any(isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in n.targets)
                            and _uses_guard(n.value) for n in tree.body)
        self.code = {f.name: _Facts([*f.body, *f.decorator_list], doc) for f in self.funcs}
        self.defaults = []                                       # (function, position, keyword, facts of the default)
        for f in (n for n in tree.body if isinstance(n, _DEF)):
            pos = f.args.posonlyargs + f.args.args
            for i, d in enumerate(f.args.defaults, len(pos) - len(f.args.defaults)):
                self.defaults.append((f.name, i, pos[i].arg, _Facts([d], doc)))
        self.assigns = []                                        # (names bound, facts of the value), module level
        for n in tree.body:
            if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
                bound = {x.id for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) for x in ast.walk(t)
                         if isinstance(x, ast.Name)}
                self.assigns.append((bound, _Facts([n.value], doc)))


class _Module:
    """One module's view of the clone. `world` is what the other modules give it: {module: (names, defaults)} --
    the clone names a module defines, and {function: (position, keyword)} of its parameters that default to the
    clone."""

    def __init__(self, parsed: _Parsed, world: dict):
        self.p, self.world = parsed, world
        self.names: set = set()                # bare names that stand for the clone here
        self.alias = {alias: mod for mod, alias in parsed.imports if mod in world}
        self.calls: dict = {}                  # bare function name -> (position, keyword)
        for mod, name, alias in parsed.from_imports:
            if mod in world:
                if name in world[mod][0]:
                    self.names.add(alias)
                if name in world[mod][1]:
                    self.calls[alias] = world[mod][1][name]
        self.defaults: dict = {}
        # module constants bound to a clone path, and helpers that read the clone, are clone names (a fixpoint)
        while True:
            more = {b for bound, facts in parsed.assigns if self.reads(facts) for b in bound}
            known = len(self.defaults)
            for fn, i, kw, facts in parsed.defaults:
                if self.reads(facts):
                    self.defaults[fn] = self.calls[fn] = (i, kw)
            more |= {parsed.owner.get(f, f) for f, facts in parsed.code.items() if f not in parsed.entry and self.reads(facts)}
            if more <= self.names and len(self.defaults) == known:
                break
            self.names |= more

    def reads(self, x: _Facts) -> bool:
        if x.path or x.names & self.names:
            return True
        if any(a in self.alias and attr in self.world[self.alias[a]][0] for a, attr in x.attrs):
            return True
        for (base, fn), nargs, kws, open_ended in x.calls:
            at = self.calls.get(fn) if base is None else self.world[self.alias[base]][1].get(fn) if base in self.alias else None
            # a parameter's DEFAULT is the caller's read, when the caller leaves it out
            if at and nargs <= at[0] and at[1] not in kws and not open_ended:
                return True
        return False

    def given(self) -> tuple:
        """What this module gives one that imports it: the clone names it DEFINES, and its defaulted readers."""
        mine = {b for bound, _ in self.p.assigns for b in bound} | {f.name for f in self.p.funcs} | set(self.p.owner.values())
        return self.names & mine, self.defaults

    def loose(self) -> tuple:
        """(the tests and fixtures here that read the clone, those of them not behind the guard)."""
        p = self.p

        def held(name, seen=()) -> bool:
            a = p.args.get(name, set())
            if GUARD in a or name in p.marked or (p.all_held and name not in p.fixtures):
                return True
            return any(held(x, seen + (name,)) for x in a if x in p.entry and x not in seen)

        readers = [f.name for f in p.funcs if f.name in p.entry and f.name != GUARD and self.reads(p.code[f.name])]
        return readers, [r for r in readers if not held(r)]


def _can_spell(text: str) -> bool:
    """Can this source spell the clone's path: the literal "thinker" as one part of a path, or a string into it."""
    return bool(re.search(r"""/\s*["']thinker["']""", text) and "refs" in text.lower()) or bool(_CLONE_STR.search(text))


def scan(texts: dict) -> dict:
    """{module name: (readers, unguarded readers)} for {module name: source text}; what one module gives another
    is settled first, then once more with it (so a helper imported from another module is followed one deep).

    Only a module that can name the clone is parsed: one whose text can spell the path itself (_can_spell), or
    imports a module that gives something."""
    parsed: dict = {}

    def module(name, world) -> _Module:
        if name not in parsed:
            parsed[name] = _Parsed(texts[name])
        return _Module(parsed[name], world)

    spelled = {name for name, text in texts.items() if _can_spell(text)}
    world: dict = {}
    for _ in range(3):
        mods = "|".join(map(re.escape, world))
        imp = re.compile(rf"\bfrom\s+(?:{mods})\b|\bimport\s[^\n]*\b(?:{mods})\b") if world else None
        use = spelled | {name for name, text in texts.items() if imp and imp.search(text)}
        given = {name: module(name, world).given() for name in use}
        world = {name: g for name, g in given.items() if g[0] or g[1]}
    return {name: module(name, world).loose() if name in use else ([], []) for name in texts}


def _the_folder() -> dict:
    files = [*sorted(SCRIPTS.glob("thinker_*.py")), SCRIPTS / "gen_thinker_sites.py", *sorted(TESTS.glob("*.py"))]
    return {f.stem: f.read_text(encoding="utf-8") for f in files}


def test_every_test_that_reads_the_clone_stands_behind_the_guard():
    """Every module of this folder: a test or a fixture that reads refs\\thinker has conftest's thinker_clone among
    its arguments, itself or through a fixture of its module (or the mark, on the test or on its module). A new
    module (or a new test in an old one) that reads the clone unguarded fails here, by name.

    About 3 s, once: it parses the fifty-odd modules that can name the clone (the rest are told apart by text)."""
    found = scan(_the_folder())
    readers = {(m + ".py", n) for m, (r, _u) in found.items() for n in r}
    loose = sorted((m + ".py", n) for m, (_r, u) in found.items() for n in u if (m + ".py", n) not in NOT_HELD_TO_THE_PIN)
    assert not loose, (f"these read the Thinker source clone without conftest's `{GUARD}` fixture, so a clone on "
                       f"another tag would be measured as if it were the pin: {loose}")
    stale = set(NOT_HELD_TO_THE_PIN) - readers
    assert not stale, f"exemptions for what no longer reads the clone: {stale}"
    # the scan still sees the readers it saw when it was written (2026-12-20: 56 in 23 modules)
    assert len(readers) >= 50 and len({m for m, _ in readers}) >= 22, sorted(readers)


def test_the_tool_functions_that_default_to_the_clone_are_found_by_the_scan():
    """A call that leaves the source out reads the clone; the scan learns which functions those are from the tools'
    own signatures. Pinned, so the finder cannot stop finding them unnoticed."""
    texts = {n: t for n, t in _the_folder().items() if n.startswith(("thinker_", "gen_thinker"))}
    world = {n: _Module(_Parsed(t), {}).given() for n, t in texts.items() if _can_spell(t)}
    got = {(m, f): at for m, (_names, d) in world.items() for f, at in d.items()}
    assert got == {
        ("thinker_overlap", "load_ini_defaults"): (0, "src"), ("thinker_overlap", "load_thinker"): (0, "src"),
        ("thinker_overlap", "run"): (0, "thinker_src"), ("thinker_symbols", "build"): (1, "src"),
        ("thinker_ports", "writes_near"): (2, "src"), ("thinker_ports", "port_design"): (2, "src"),
        ("thinker_source_pin", "read_files"): (0, "src"), ("thinker_source_pin", "digest"): (0, "src"),
        ("thinker_source_pin", "digest_from_git"): (1, "clone"), ("thinker_source_pin", "describe"): (0, "src"),
        ("thinker_source_pin", "problem"): (0, "src")}, got
    assert "THINKER_SRC" in world["thinker_overlap"][0] and "SRC" in world["thinker_source_pin"][0]
    assert "main" in world["thinker_overlap"][0], "the report's command line reads the clone by default"


_TOOL = 'THINKER_SRC = ROOT / "refs" / "thinker" / "src"\ndef load(src=THINKER_SRC):\n    return src.glob("*")\n' \
        'def helper():\n    return load()\ndef pure(x):\n    return x\n'
_READS = {
    "the path spelled out": 'def test_x():\n    (ROOT / "refs" / "thinker" / "src" / "patch.cpp").read_text()\n',
    "a string path": 'def test_x():\n    open(r"D:\\SmacxUi\\{c}\\src\\patch.cpp")\n'.replace("{c}", "refs" + "\\thinker"),
    "a module constant": 'HERE = REFS / "thinker" / "src"\nPATCH = HERE / "patch.cpp"\ndef test_x():\n    PATCH.read_text()\n',
    "a constant of that name": 'def test_x():\n    THINKER_SRC = _REFS / "thinker"\n    THINKER_SRC.exists()\n',
    "a helper of the module": 'def _text(n):\n    return (ROOT / "refs" / "thinker" / "src" / n).read_text()\n'
                              'def _more(n):\n    return _text(n)\ndef test_x():\n    _more("a.cpp")\n',
    "a tool's constant": 'import tool as T\ndef test_x():\n    (T.THINKER_SRC / "a.cpp").read_text()\n',
    "a tool's constant, imported": 'from tool import THINKER_SRC as S\ndef test_x():\n    (S / "a.cpp").read_text()\n',
    "a defaulted tool call": 'import tool as T\ndef test_x():\n    T.load()\n',
    "a defaulted tool call, imported": 'from tool import load\ndef test_x():\n    load()\n',
    "another module's helper": 'from tool import helper\ndef test_x():\n    helper()\n',
    "a fixture": 'import pytest\nimport tool\n@pytest.fixture(scope="module")\ndef x():\n    return tool.THINKER_SRC\n',
    "a method of a test class": 'import tool\nclass TestA:\n    def test_x(self):\n        tool.THINKER_SRC.exists()\n',
    "a class whose method reads": 'import tool\nclass World:\n    def tables(self):\n        return tool.load()\n'
                                  'def test_x():\n    World().tables()\n',
    "a decorator": 'import pytest, tool\n@pytest.mark.skipif(not tool.THINKER_SRC.exists(), reason="")\ndef test_x():\n    pass\n',
}
_NO_READ = {
    "a staging folder named thinker": 'def test_x(game):\n    (game / "LongevityMods" / "staging" / "thinker").mkdir()\n',
    "a release source tree": 'def test_x():\n    (ROOT / "refs" / "thinker-pr" / "_v562" / "src").exists()\n',
    "the clone named in prose": 'def test_x(need_local):\n    """reads {c}."""\n'.replace("{c}", "refs/" + "thinker/src") +
                                '    need_local(P, "the Thinker source clone (refs/thinker)")\n',
    "the tool call given its source": 'import tool as T\ndef test_x(src):\n    T.load(src); T.load(src=src); T.pure(1)\n',
    "another module's function of that name": 'import other as T\ndef test_x():\n    T.load(); T.THINKER_SRC\n',
}


def test_the_scan_finds_each_way_of_reading_the_clone_and_accepts_only_the_guard():
    def loose(text):
        return scan({"tool": _TOOL, "test_m": text})["test_m"]

    for name, text in _READS.items():
        readers, un = loose(text)
        assert readers and un == readers, f"{name}: not seen as an unguarded read ({readers}, {un})"
        held = text.replace("def test_x(self", f"def test_x(self, {GUARD}").replace("def test_x()", f"def test_x({GUARD})") \
                   .replace("def x()", f"def x({GUARD})")
        assert held != text and loose(held) == (readers, []), name
    for name, text in _NO_READ.items():
        assert loose(text) == ([], []), name
    # behind a fixture of the module that is itself behind the guard: held. Behind one that is not: both are loose.
    chain = ('import pytest, tool\n@pytest.fixture\ndef src({g}):\n    return tool.THINKER_SRC\n'
             '@pytest.fixture\ndef parsed(src):\n    return 1\ndef test_x(parsed):\n    tool.THINKER_SRC.exists()\n')
    assert loose(chain.format(g=GUARD)) == (["src", "test_x"], [])
    assert loose(chain.format(g="need_local")) == (["src", "test_x"], ["src", "test_x"])
    # the guard by mark, on one test or on the whole module, is the guard; on a module it does not hold a FIXTURE
    one = 'import pytest, tool\n{m}def test_x():\n    tool.load()\n@pytest.fixture\ndef fx():\n    return tool.load()\n'
    assert loose(one.format(m="")) == (["test_x", "fx"], ["test_x", "fx"])
    assert loose(one.format(m=f'@pytest.mark.usefixtures("{GUARD}")\n')) == (["test_x", "fx"], ["fx"])
    assert loose(one.format(m=f'pytestmark = pytest.mark.usefixtures("{GUARD}")\n')) == (["test_x", "fx"], ["fx"])
    assert loose(one.format(m=f'pytestmark = [pytest.mark.slow, pytest.mark.usefixtures("other", "{GUARD}")]\n'))[1] == ["fx"]
    assert loose(one.format(m='pytestmark = pytest.mark.usefixtures("need_local")\n'))[1] == ["test_x", "fx"]
    # a look-alike argument is not the guard
    assert loose(f'import tool\ndef test_x({GUARD}_path):\n    tool.THINKER_SRC.exists()\n')[1] == ["test_x"]


def test_the_guard_skips_an_absent_clone_and_fails_another_tag_with_the_pins_message(need_local, monkeypatch):
    """conftest's guard itself: the verdict for a tree that is not the pin is the pin's message, and the fixture's
    body turns the three verdicts into a skip, a failure with that message, and the clone's path."""
    import types
    import conftest as C
    old = need_local(ROOT / "refs" / "thinker-pr" / "_v561" / "src" / "patch.cpp", "the Thinker 5.6.1 source").parent
    for src, want in ((old, "other"), (ROOT / "refs" / "no-such-clone" / "src", "absent")):
        monkeypatch.setattr(C, "_THINKER_CLONE", None)
        monkeypatch.setattr(SP, "SRC", src)
        state, msg = C._thinker_clone_verdict()
        assert state == want and (msg == SP.problem(src) if want == "other" else msg == "")
        assert want != "other" or f"is not Thinker Mod {SP.TAG}'s source (Thinker Mod v5.6.1" in msg
    monkeypatch.undo()
    monkeypatch.delenv("LONGEVITY_REQUIRE_E2E", raising=False)
    held = C._thinker_clone_or_stop

    def cfg(*verdict):
        return types.SimpleNamespace(workerinput={"thinker_clone": list(verdict)})

    assert held(cfg("pinned", "")) == SP.SRC
    with pytest.raises(pytest.fail.Exception, match="the pin's message"):
        held(cfg("other", "the pin's message"))
    with pytest.raises(pytest.skip.Exception, match="the Thinker source clone"):
        held(cfg("absent", ""))
    monkeypatch.setenv("LONGEVITY_REQUIRE_E2E", "1")
    with pytest.raises(pytest.fail.Exception, match="LONGEVITY_REQUIRE_E2E is set"):
        held(cfg("absent", ""))
