"""A missing LOCAL input skips; it does not fail or error.

Two kinds of input live outside the tree, on purpose: the game install (the pristine `.bak` the patch set is written
against, its art and DLLs) and the reference trees under `refs/` (the Thinker and PRACX clones and release copies;
see the public README's "Not in this repository"). A contributor who has not set one up -- and a fresh worktree,
which has no `refs/` clones -- must see those tests SKIP. Before this plugin about 1,500 tests read the `.bak` without
a guard (many at import, where no fixture can stand in front of the read) and four modules read `refs/thinker` at
import: a fresh clone's run was red.

The rule, in one place instead of one guard per module. A FileNotFoundError becomes a skip that names the input --
at module import (the whole module skips, and so does a module that imports it), in fixture setup and in the test --
only when the INPUT ITSELF is absent:
  * the game install is absent: config.terranx_bak() (the pristine backup every game test reads) does not exist, and
    the missing file is that backup or lies in the configured game folder; or config finds no game at all. With the
    backup present, a missing file in the game folder is a real failure.
  * a reference tree is absent: the missing file lies under refs/<tree> (refs/thinker-release/<version> and
    refs/thinker-pr/<copy> are trees of their own) and that tree's folder does not exist. A missing file inside a
    tree that is there is a real failure, and so is a missing tracked file.
The game folder and the backup are read ONCE, when pytest configures, before any test's monkeypatch: a test that
points SMACX_GAME_DIR at a temporary folder does not make that folder "the game install". Anything else stays an
error. LONGEVITY_REQUIRE_E2E=1 turns these skips into failures, as conftest's need_local does, for a release gate.

A test that WANTS to see the error catches it itself (pytest.raises); only an exception that escapes is converted.
Loaded from conftest.py (`pytest_plugins`); tested by test_local_inputs.py.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
#: the reference folder; module globals so test_local_inputs.py can point the plugin at scratch folders
REFS = ROOT / "refs"
#: folders under refs/ whose children are each a reference tree of their own
CONTAINERS = ("thinker-release", "thinker-pr")
#: config.game_dir(required=True)'s message when no game is configured or found anywhere
NO_GAME = "Could not locate the SMACX game directory"

_UNSET = object()
#: (game folder, pristine backup) as config resolved them when pytest configured; None when config could not say
GAME = _UNSET
BAK = _UNSET


def _resolve_game() -> tuple:
    try:
        import config
        return Path(config.game_dir(required=False)), Path(config.terranx_bak(required=False))
    except Exception:       # noqa: BLE001 -- no config, no game: nothing to compare against
        return None, None


def pytest_configure(config):
    global GAME, BAK
    if GAME is _UNSET:      # once per process, before any test (and kept for pytester's inner sessions)
        GAME, BAK = _resolve_game()


def _norm(p: Path) -> str:
    return os.path.normcase(os.path.abspath(str(p)))


def _under(p: Path, root: Path) -> bool:
    a, r = _norm(p), _norm(root).rstrip("\\/")
    return a == r or a.startswith(r + os.sep)


def _ref_tree(p: Path) -> Path | None:
    """The reference tree `p` lies in (refs/<tree>, or refs/<container>/<tree>), or None when it is not under refs/."""
    if not _under(p, REFS):
        return None
    parts = Path(os.path.relpath(_norm(p), _norm(REFS))).parts
    if not parts or parts[0] in (os.curdir, os.pardir):
        return None
    depth = 2 if parts[0].lower() in CONTAINERS and len(parts) > 2 else 1
    return REFS.joinpath(*parts[:depth])


def absent_input(exc: BaseException) -> str | None:
    """What local input `exc` says is absent ("the game install: <path>"), or None when it is any other error."""
    if not isinstance(exc, FileNotFoundError):
        return None
    if exc.filename is None:
        return "the game install (set it up as work/game-path.txt.example says)" if NO_GAME in str(exc) else None
    try:
        p = Path(os.fsdecode(exc.filename))
    except TypeError:
        return None
    if p.exists():
        return None
    tree = _ref_tree(p)
    if tree is not None:
        return None if tree.exists() else f"refs/{tree.relative_to(REFS).as_posix()} (a reference tree; see the README): {p}"
    game, bak = (None, None) if GAME is _UNSET else (GAME, BAK)
    if bak is not None and not bak.exists() and (_norm(p) == _norm(bak) or (game is not None and _under(p, game))):
        return f"the game install (no pristine backup at {bak}): {p}"
    return None


def _skip_or_fail(what: str, module_level: bool = False):
    msg = f"local input not present -- {what}"
    if os.environ.get("LONGEVITY_REQUIRE_E2E"):
        pytest.fail(msg + " (LONGEVITY_REQUIRE_E2E is set, so this is a failure, not a skip)", pytrace=False)
    if module_level:
        raise pytest.skip.Exception(msg, allow_module_level=True)
    raise pytest.skip.Exception(msg, _use_item_location=True)     # reported at the test, not at this plugin


class LocalInputModule(pytest.Module):
    def _getobj(self):
        try:
            return super()._getobj()
        except FileNotFoundError as e:
            what = absent_input(e)
            if what is None:
                raise
            _skip_or_fail(what, module_level=True)


def pytest_pycollect_makemodule(module_path, parent):
    if module_path.name == "__init__.py":
        return None
    return LocalInputModule.from_parent(parent, path=module_path)


def _converted():
    try:
        return (yield)
    except FileNotFoundError as e:
        what = absent_input(e)
        if what is None:
            raise
        _skip_or_fail(what)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_setup(item):
    return (yield from _converted())


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    return (yield from _converted())
