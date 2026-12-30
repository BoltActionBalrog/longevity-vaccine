"""local_inputs.py: a missing local input (a refs/ tree, the game install) skips; everything else still fails.

Each guard is shown both ways: without the input the test or module SKIPS, with it the same code RUNS and passes. And
what must NOT skip: a missing file inside an input that is there, a file in a folder a test made, a file in the tree.
The plugin's roots are pointed at scratch folders, and the runs are pytester's in-process sessions (no game, no refs/).
"""
from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

import local_inputs as LI

TESTS = Path(__file__).resolve().parent
SCRIPTS = TESTS.parent / "scripts"


@pytest.fixture
def roots(tmp_path, monkeypatch):
    """Scratch refs/ and game folders, as the plugin froze them at configure: no game backup, no reference tree."""
    refs, game = tmp_path / "refs", tmp_path / "game"
    refs.mkdir()
    game.mkdir()
    monkeypatch.setattr(LI, "REFS", refs)
    monkeypatch.setattr(LI, "GAME", game)
    monkeypatch.setattr(LI, "BAK", game / "terranx.exe.bak")
    monkeypatch.delenv("LONGEVITY_REQUIRE_E2E", raising=False)
    return refs, game


def _fnf(p) -> FileNotFoundError:
    return FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(p))


def test_absent_input_names_only_absent_inputs(roots, tmp_path):
    refs, game = roots
    assert "refs/some-tree" in LI.absent_input(_fnf(refs / "some-tree" / "src" / "x.h"))
    (refs / "some-tree").mkdir()
    assert LI.absent_input(_fnf(refs / "some-tree" / "src" / "x.h")) is None        # the tree is there: a real miss
    (refs / "thinker-release").mkdir()
    assert "thinker-release/v5.5" in LI.absent_input(_fnf(refs / "thinker-release" / "v5.5" / "thinker.ini"))
    (refs / "thinker-release" / "v5.5").mkdir()
    assert LI.absent_input(_fnf(refs / "thinker-release" / "v5.5" / "thinker.ini")) is None
    assert "game install" in LI.absent_input(_fnf(game / "terranx.exe.bak"))
    assert "game install" in LI.absent_input(_fnf(game / "interface.pcx"))           # no backup: no game set up
    assert "game install" in LI.absent_input(FileNotFoundError(LI.NO_GAME + ". Set the SMACX_GAME_DIR ..."))
    present = game / "prax.dll"
    present.write_bytes(b"x")
    assert LI.absent_input(_fnf(present)) is None                                    # there: some other failure
    assert LI.absent_input(_fnf(tmp_path / "elsewhere.bin")) is None                 # not a local input
    assert LI.absent_input(_fnf(TESTS / "no_such_fixture.json")) is None             # missing from the TREE
    assert LI.absent_input(FileNotFoundError("some other message")) is None
    assert LI.absent_input(FileNotFoundError(errno.ENOENT, "odd", 3)) is None        # not a path: never a crash
    assert LI.absent_input(PermissionError(errno.EACCES, "denied", str(game / "x"))) is None
    assert LI.absent_input(_fnf(str(refs) + "-sibling" + os.sep + "x")) is None      # a prefix is not a parent


def test_with_the_backup_present_a_missing_game_file_is_a_failure(roots):
    game = roots[1]
    (game / "terranx.exe.bak").write_bytes(b"MZ")
    assert LI.absent_input(_fnf(game / "interface.pcx")) is None
    assert LI.absent_input(_fnf(game / "LongevityMods" / "uimod.dll")) is None


def test_the_game_folder_is_frozen_before_any_test(monkeypatch):
    """Read at pytest_configure: a later SMACX_GAME_DIR (a test's own temporary game) changes nothing."""
    import config
    assert LI.GAME is not LI._UNSET
    before = (LI.GAME, LI.BAK)
    monkeypatch.setenv("SMACX_GAME_DIR", str(Path(os.sep) / "elsewhere-game"))
    LI.pytest_configure(None)
    assert (LI.GAME, LI.BAK) == before
    assert config.game_dir(required=False) != LI.GAME


def _run(pytester, roots, body: str, **files):
    refs, game = roots
    pytester.makeconftest(f"import sys\nsys.path.insert(0, {str(TESTS)!r})\nsys.path.insert(0, {str(SCRIPTS)!r})\n"
                          "pytest_plugins = ['local_inputs']\n")
    pytester.makepyfile(**{k: v.format(refs=str(refs), game=str(game)) for k, v in files.items()},
                        test_body=body.format(refs=str(refs), game=str(game)))
    return pytester.runpytest_inprocess("-p", "no:cacheprovider", "-p", "no:xdist", "-rs")


IMPORT_TIME = "from pathlib import Path\nTABLE = (Path(r'{refs}') / 'a-clone' / 'path.h').read_text()\n" \
              "def test_uses_table():\n    assert TABLE == 'tables'\n"


def test_module_read_at_import_skips_without_the_tree_and_runs_with_it(pytester, roots):
    r = _run(pytester, roots, IMPORT_TIME)
    r.assert_outcomes(skipped=1)
    r.stdout.no_fnmatch_line("*FileNotFoundError*")
    src = roots[0] / "a-clone"
    src.mkdir()
    _run(pytester, roots, IMPORT_TIME).assert_outcomes(errors=1)       # the tree is there, the file is not: an error
    (src / "path.h").write_text("tables")
    _run(pytester, roots, IMPORT_TIME).assert_outcomes(passed=1)


def test_a_module_that_imports_one_skips_with_it(pytester, roots):
    """test_log_gating_exec / test_netsync_exec / test_thinker_route_exec import test_artillery_101_exec."""
    body = "import tables_mod\ndef test_x():\n    assert tables_mod.TABLE == 'tables'\n"
    _run(pytester, roots, body, tables_mod=IMPORT_TIME).assert_outcomes(skipped=1)


GAME_READS = """
import pytest
from pathlib import Path
BAK = Path(r'{game}') / 'terranx.exe.bak'

@pytest.fixture(scope='module')
def pe():
    return BAK.read_bytes()

def test_in_fixture(pe):
    assert pe == b'MZ'

def test_in_body():
    assert BAK.read_bytes() == b'MZ'

def test_through_open():
    with open(BAK, 'rb') as f:
        assert f.read() == b'MZ'
"""


def test_game_reads_skip_without_the_backup_and_run_with_it(pytester, roots):
    r = _run(pytester, roots, GAME_READS)
    r.assert_outcomes(skipped=3)
    r.stdout.fnmatch_lines(["*test_body.py:*local input not present*"])          # reported at the test
    (roots[1] / "terranx.exe.bak").write_bytes(b"MZ")
    _run(pytester, roots, GAME_READS).assert_outcomes(passed=3)


def test_no_game_configured_at_all_skips(pytester, roots):
    body = f"def test_x():\n    raise FileNotFoundError({LI.NO_GAME!r} + '. Set the SMACX_GAME_DIR ...')\n"
    _run(pytester, roots, body).assert_outcomes(skipped=1)


def test_a_temporary_game_a_test_makes_is_not_the_game_install(pytester, roots):
    """A test that points SMACX_GAME_DIR at its own folder and misses a file there FAILS (it is the code under test)."""
    body = """
import config
def test_x(tmp_path, monkeypatch):
    (tmp_path / 'g').mkdir()
    monkeypatch.setenv('SMACX_GAME_DIR', str(tmp_path / 'g'))
    (config.game_dir() / 'prax.dll.bak').read_bytes()
"""
    _run(pytester, roots, body).assert_outcomes(failed=1)


def test_other_missing_files_still_fail(pytester, roots, tmp_path):
    body = f"""
from pathlib import Path
def test_tmp():
    Path(r'{tmp_path / "nope.bin"}').read_bytes()
def test_tree():
    Path(r'{TESTS / "no_such_fixture.json"}').read_bytes()
def test_other_error():
    raise ValueError('not a missing input')
"""
    _run(pytester, roots, body).assert_outcomes(failed=3)
    imp = f"from pathlib import Path\nX = Path(r'{tmp_path / 'nope.bin'}').read_bytes()\ndef test_x():\n    pass\n"
    _run(pytester, roots, imp).assert_outcomes(errors=1)


def test_a_release_gate_turns_the_skips_into_failures(pytester, roots, monkeypatch):
    monkeypatch.setenv("LONGEVITY_REQUIRE_E2E", "1")
    _run(pytester, roots, GAME_READS).assert_outcomes(failed=2, errors=1)     # the fixture's: a setup error
    _run(pytester, roots, IMPORT_TIME).assert_outcomes(errors=1)


def test_conftest_loads_the_plugin():
    import conftest
    assert "local_inputs" in conftest.pytest_plugins
