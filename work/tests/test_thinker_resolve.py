r"""work\scripts\thinker_resolve.py: the offline re-pin resolver for the official thinker.dll.

Ground truth is the two official builds whose offsets were found by hand (thinker_pin_truth.json, parsed from
uimod.dll's sources at the 5.5 pin and at the 5.6 pin before its merge). The resolver must reproduce BOTH exactly, must
report the groups the owner stood down on 5.6 instead of inventing them, and must fail -- with no table -- when an
anchor turns ambiguous or a second check no longer holds. 5.6.1 is the first build pinned FROM the resolver, 5.6.2
the second: such a build's fixture entry is the reviewed pin's own sources read back through thinker_pin.h
(work\thinker-repin\README.md step 6), so for it the comparison records what was reviewed and proves nothing by
itself; what is measured on it here is its rulings and that its generated files are current. For 5.6.2, 56 of the
107 values are therefore read a SECOND way, from the DLL's bytes by thinker_plain.py, which shares nothing with the
resolver (the section `the second reading`); the other 51 are named there with why that reading does not reach them.

The mutation tests below are the antagonistic audit's demonstrations (round 1, 2026-11-25), kept as regressions: each
perturbs ONE thing in an in-memory copy of an official build the way a plausible rebuild could, and requires the
resolver to fail loudly on the site (or, where marked, still find the right one).

Inputs are gitignored (refs\thinker-release\v5.x, refs\thinker-pr\_v5x\src); absent, everything skips (a failure
under LONGEVITY_REQUIRE_E2E). Cost: indexing one DLL is ~2 s and resolving it ~2.5 s once its release source is
parsed (~6 s per tree, once per process: thinker_resolve._SRC_FILES keeps every parsed source file by content, so the
mutated DLLs below are resolved against sources parsed for the session fixture; what is worked out from the source
alone is kept per source tree, thinker_resolve._SRC_TREES). Each binary mutation re-indexes one mutated copy in memory
(~1.5 to 2 s) and resolves it. A test that asserts on the whole result -- run.ok, the table, exactly which keys fail --
resolves the whole build (~2.4 s on 5.6.2); a test that asserts ONE named failing key resolves that key's group and
what it asks for (`only=`: R.resolve(groups=...), 0.01 to 0.7 s; test_a_filtered_run_holds_the_whole_runs_items is
what that stands on). Split across xdist workers by measured cost. They cannot share an index: each mutation changes
the bytes the index is built from.

The stack-slot proof (arg_def, _same_arg, _keeps_esp, _ebp_frame) is also measured on hand-assembled code, a few
instructions per case (the `_syn_ctx` tests at the end: ~140 cases, a few milliseconds each, no release file needed).
"""
from __future__ import annotations

import json
import re
import os
import struct
from pathlib import Path

import pytest

import thinker_image as TI
import thinker_pin_truth as PT
import thinker_plain as TP
import thinker_resolve as R
import thinker_source_pin as SP

ROOT = Path(__file__).resolve().parents[2]
BUILDS = {"v5.5": "_v55", "v5.6": "_v56", "v5.6.1": "_v561", "v5.6.2": "_v562"}
PREV = {"v5.6": "v5.5", "v5.6.1": "v5.6", "v5.6.2": "v5.6.1"}   # the pin each build's report is compared with ("changes in kind")
OUT = ROOT / "work" / "thinker-repin"


def _dll(b: str) -> Path:
    return ROOT / "refs" / "thinker-release" / b / "thinker.dll"


def _src(b: str) -> Path:
    return ROOT / "refs" / "thinker-pr" / BUILDS[b] / "src"


def _need(p: Path, what: str) -> None:
    if not p.exists():
        msg = f"{what} not found at {p}"
        if os.environ.get("LONGEVITY_REQUIRE_E2E"):
            pytest.fail(msg + " -- LONGEVITY_REQUIRE_E2E is set, so this is a failure, not a skip.")
        pytest.skip(msg)


@pytest.fixture(scope="session")
def raw() -> dict[str, bytes]:
    for b in BUILDS:
        _need(_dll(b), f"the official thinker.dll {b}")
        _need(_src(b) / "patch.cpp", f"Thinker's {b} source")
        assert not SP.release_problem(_src(b), b), SP.release_problem(_src(b), b)
    return {b: _dll(b).read_bytes() for b in BUILDS}


@pytest.fixture(scope="session")
def images(raw) -> dict[str, TI.Image]:
    return {b: TI.load_bytes(raw[b], _dll(b)) for b in BUILDS}


@pytest.fixture(scope="session")
def runs(images) -> dict[str, R.Run]:
    # no rulings named: each official build must pick its OWN rulings by MD5
    return {b: _resolved(b, lambda b=b: images[b])[1] for b in BUILDS}


#: build -> (its image, its whole run): one resolve of a build per worker, shared by `runs` and the census's light
#: fixture (pin_census), whichever asks first
_RESOLVED: dict[str, tuple] = {}


def _resolved(b: str, image) -> tuple:
    if b not in _RESOLVED:
        im = image()
        _RESOLVED[b] = (im, R.resolve(_dll(b), _src(b), im=im))
    return _RESOLVED[b]


@pytest.fixture(scope="session")
def truth() -> dict:
    return PT.load_fixture()


# ---- a filtered run (resolve(groups=...)) -----------------------------------------------------------------------
def _item(it: R.Item) -> dict:
    import dataclasses
    return dataclasses.asdict(it)


def test_a_filtered_run_holds_the_whole_runs_items(runs, images):
    """What every `only=` test below stands on. On the pinned build, a run filtered to each group in turn holds
    that group's recipes and everything they ask for, and every item it holds -- value, verdict, message, anchor,
    checks -- is the whole run's item for that key. It is no table: `partial` names the groups, the table is empty,
    and write() refuses it. (One test, not one per group: the whole run and the image are this worker's fixtures.)"""
    whole, im = runs[NEXT], images[NEXT]
    by_key = {it.key: _item(it) for it in whole.items}
    order = [k for k, _, _ in R.RECIPES]
    brought = {}
    for g in sorted({g for _, g, _ in R.RECIPES}):
        run = R.resolve(_dll(NEXT), _src(NEXT), im=im, groups=(g,))
        keys = [it.key for it in run.items]
        own = [k for k, gg, _ in R.RECIPES if gg == g]
        assert run.partial == (g,) and run.table == {} and run.build == whole.build
        assert set(own) <= set(keys) and keys == [k for k in order if k in set(keys)], g
        assert [_item(it) for it in run.items] == [by_key[k] for k in keys], g
        assert run.ok and run.game_files == []
        brought[g] = sorted({it.group for it in run.items} - {g})
    # the closure is real: these groups cannot answer alone, and get what they ask for from the groups named
    assert brought["aivis"] == [] and brought["aivis.route"] == [] and brought["text"] == []
    assert brought["aivis.fix1"] == ["aivis", "aivis.fix4"] and "aivis" in brought["aivis.netsync"], brought
    two = R.resolve(_dll(NEXT), _src(NEXT), im=im, groups=("pin", "text"))
    assert two.partial == ("pin", "text") and {it.group for it in two.items} == {"pin", "text"}


def test_a_filtered_run_is_never_written_and_names_only_real_groups(runs, images, tmp_path):
    im = images[NEXT]
    run = R.resolve(_dll(NEXT), _src(NEXT), im=im, groups=("pin",))
    with pytest.raises(ValueError, match="filtered to .'pin',. is not a table"):
        R.write(run, tmp_path)
    assert list(tmp_path.iterdir()) == []
    # ... and no report or table document is made of one either, by whoever asks for it
    for make in (R.report_md, R.table_doc):
        with pytest.raises(ValueError, match="filtered to .'pin',. is not a table"):
            make(run)
    for bad in ((), ("aivis.rout",), ("pin", "nope"), ("aivis.kModZocSea",)):          # (a key is not a group)
        with pytest.raises(ValueError, match="the groups are "):
            R.resolve(_dll(NEXT), _src(NEXT), im=im, groups=bad)
    assert runs[NEXT].partial == ()


@pytest.mark.parametrize("b,rva,new,old,key,says", [
    ("v5.6", 0x14817, "B8 B0 D3 5D 00 FF D0 90", "89 D9 FF 15 58 82 41 71", "text.kSites", ""),
    ("v5.6", 0xDDD46, "08412790", "0fb67927", "at.netRevealStore", "only write"),
    ("v5.6.2", 0xA4490, "F6 40 08 02", "F6 40 08 01", "aivis.kModZocSea", "zoc_move's own shape"),
], ids=["text", "netsync", "aivis"])
def test_a_filtered_run_of_a_mutated_build_fails_the_key_as_the_whole_run_does(raw, b, rva, new, old, key, says):
    """The permanent sample of the comparison every `only=` test was given once (all 61 of them, item by item,
    when they were converted): three mutated builds, each resolved whole and filtered on the same image. The
    filtered run reports the same failing keys with the same messages for what it holds, and each of its items is
    the whole run's. (~4 s each: one re-index, one whole run, one filtered.)"""
    im = TI.load_bytes(_poke(raw[b], rva, bytes.fromhex(new), bytes.fromhex(old)), _dll(b))
    whole = R.resolve(_dll(b), _src(b), rulings=b, im=im)
    part = R.resolve(_dll(b), _src(b), rulings=b, im=im, groups=_groups_of(key))
    held = {it.key for it in part.items}
    assert key in _failed(part) and says in _failed(part)[key] and not whole.ok and not part.ok
    assert _failed(part) == {k: v for k, v in _failed(whole).items() if k in held}
    by_key = {it.key: _item(it) for it in whole.items}
    assert [_item(it) for it in part.items] == [by_key[it.key] for it in part.items]
    assert len(held) < len(by_key)


def test_a_filtered_run_brings_in_what_a_recipe_asks_for_and_refuses_an_unasked_side_value(images, monkeypatch):
    """The closure, on recipes small enough to read: a recipe that asks for a key of another group (need) gets
    that key's recipe run, and only that one; a failure it depends on reads as in a whole run. A recipe that reads
    a SIDE value (c.got["_..."]) written by a recipe it never asked for cannot be answered by a filtered run: that
    is an error raised to the caller, never a failed item that a test could take for its finding."""
    def b_value(c):
        c.got["_side"] = 7
        return 1

    def c_fails(c):
        raise R.Fail("no such thing")

    recipes = [("b.value", "b", b_value),
               ("b.other", "b", lambda c: 2),
               ("a.sum", "a", lambda c: c.need("b.value") + 10),
               ("a.side", "a", lambda c: c.need("b.value") + c.got["_side"]),
               ("c.gone", "c", c_fails),
               ("d.needs_gone", "d", lambda c: c.need("c.gone")),
               ("e.unasked", "e", lambda c: c.got["_side"])]
    monkeypatch.setattr(R, "RECIPES", recipes)
    im = images[NEXT]

    def run(*groups):
        return R.resolve(_dll(NEXT), None, rulings=NEXT, im=im, groups=groups or None)

    whole = {it.key: (it.value, it.ok, it.why) for it in run().items}
    assert whole["a.sum"] == (11, True, "") and whole["a.side"] == (8, True, "") and whole["e.unasked"] == (7, True, "")
    a = run("a")
    assert [(it.key, it.value) for it in a.items] == [("b.value", 1), ("a.sum", 11), ("a.side", 8)] and a.ok
    d = run("d")
    assert {it.key: (it.value, it.ok, it.why) for it in d.items} == {k: whole[k] for k in ("c.gone", "d.needs_gone")}
    assert not d.ok and d.items[1].why == "needs c.gone, which was not found (no such thing)"
    with pytest.raises(R.FilteredRunError, match="e.unasked read the side value '_side'"):
        run("e")
    assert [it.key for it in run("e", "b").items] == ["b.value", "b.other", "e.unasked"]


# ---- what is worked out from the source alone is worked out once per source tree ---------------------------------
def test_source_only_work_is_kept_per_source_tree_and_never_across_trees(tmp_path, monkeypatch):
    """Ctx.source_memo: a second run against the same tree finds what the first worked out; a tree with one byte
    changed is another tree (the files are hashed by every run); only the last few trees are kept. And what is
    kept is the same answer a fresh scan gives."""
    monkeypatch.setattr(R, "_SRC_TREES", {})
    a = tmp_path / "a"
    a.mkdir()
    (a / "one.cpp").write_text("int f(int x) {\n    return g(x) + g(1);\n}\nint h() {\n    return 2;\n}\n", encoding="utf-8")
    (a / "one.h").write_text("int g(int a, int b); // int g(int a);\nint h();\n", encoding="utf-8")
    (a / "patch.cpp").write_text("void patch_setup() {\n    // write_call(0x1, (int)f);\n    write_call(0x2, (int)f);\n}\n", encoding="utf-8")
    made = []

    def ask(src):
        c = R.Ctx(None, src)
        return c, (c.source_caller_fns("g"), c.source_arity(("g",)), c.source_arity(("h",)), c.source_arity(("nope",)),
                   c.patch_cpp().count("write_call"), c.source_fn_bodies().keys() >= {"f", "h"},
                   c.source_memo("probe", lambda: made.append(src) or len(made)))

    c1, first = ask(a)
    assert first[:6] == ({"f"}, 2, 0, None, 1, True) and first[6] == 1
    c2, again = ask(a)
    assert again == first and made == [a] and c2.source_key() == c1.source_key() and len(R._SRC_TREES) == 1
    assert c2.source_fn_bodies() is c1.source_fn_bodies()                       # the tree's, not this run's
    # the memo holds source-derived answers only (no item, no image, nothing of the rulings)
    assert set(R._SRC_TREES[c1.source_key()]) == {"fn_bodies", "patch_cpp", "headers", "probe", ("caller_fns", "g"),
                                                  ("arity", ("g",)), ("arity", ("h",)), ("arity", ("nope",))}
    # one byte of one file: another tree, asked afresh
    (a / "one.cpp").write_text("int f(int x) {\n    return x;\n}\nint h() {\n    return g(2);\n}\n", encoding="utf-8")
    c3, edited = ask(a)
    assert edited[0] == {"h"} and edited[6] == 2 and c3.source_key() != c1.source_key() and len(R._SRC_TREES) == 2
    # ... and a renamed file is another tree too (the order files are read in is part of what was read)
    (a / "one.cpp").rename(a / "zzz.cpp")
    assert ask(a)[0].source_key() != c3.source_key() and len(made) == 3
    # the oldest trees go: the memo is bounded
    for i in range(R._SRC_TREES_KEPT + 2):
        (a / "one.h").write_text(f"int g(int a); // {i}\n", encoding="utf-8")
        ask(a)
    assert len(R._SRC_TREES) == R._SRC_TREES_KEPT and c1.source_key() not in R._SRC_TREES


def test_the_source_memo_gives_the_answers_a_fresh_scan_gives(images, monkeypatch):
    """On the pinned release's real source: what a run reads through the memo (a second run: everything is found
    there) is what a run with an empty memo works out."""
    def answers():
        c = R.Ctx(images[NEXT], _src(NEXT))
        return ({n: sorted(c.source_caller_fns(n)) for n in ("zoc_move", "Path_find", "mod_battle_fight_2", "veh_init")},
                {n: c.source_arity((n,)) for n in ("zoc_move", "mod_battle_fight_2", "veh_init", "no_such_function")},
                {n: (R._port_source_calls(c, n), R._port_source_defs(c, n)) for n in ("Console_human_turn", "MapWin_set_center")},
                hashlib.sha256(c.patch_cpp().encode()).hexdigest())

    import hashlib
    monkeypatch.setattr(R, "_SRC_TREES", {})
    fresh = answers()
    assert len(R._SRC_TREES) == 1 and fresh[0]["zoc_move"] and fresh[1]["zoc_move"] and fresh[2]["Console_human_turn"][1] == 1
    monkeypatch.setattr(R.Ctx, "source_fn_bodies", lambda self: pytest.fail("worked out again"), raising=True)
    assert answers() == fresh                                                   # (the callers come from the memo now)


# ---- reproduction -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("b", BUILDS)
def test_every_site_found_and_checked(runs, b):
    """A snapshot: `run.ok` is the resolver's verdict on its own work, so this shows that the official builds still
    resolve and not that any value is right."""
    run = runs[b]
    bad = [f"{it.key}: {it.why}" for it in run.items if not it.ok and not it.stood_down]
    assert run.ok and not bad, bad
    assert run.build["rulings"] == b and not run.build["rulings_inherited"]


@pytest.mark.parametrize("b", BUILDS)
def test_reproduces_the_hand_table_exactly(runs, truth, b):
    """For v5.5 and v5.6 the fixture is the table found by hand, an independent copy. For v5.6.1 and v5.6.2 this is a
    snapshot: the fixture entry was read back from sources the resolver's own table generated, so it shows that
    nothing moved since the review and not that a value is right (v5.6.2's are read a second way below:
    test_5_6_2_the_second_reading_and_what_it_does_not_reach)."""
    t = truth["builds"][b]
    assert runs[b].build["md5"] == t["md5"], "the fixture belongs to another DLL"
    assert R.compare(runs[b].table, runs[b].stood_down, t["table"], runs[b]) == []
    # the C++-hard-coded lengths, immediate offsets and replayed instructions are part of what is compared
    assert any(k.startswith("aivis.len.") for k in t["table"]) and any(k.startswith("aivis.replay.") for k in t["table"])


@pytest.mark.parametrize("b", BUILDS)
def test_known_hand_table_mislabels(runs, truth, b):
    """The resolver places the pop-boom and nerve-staple rows by their label AND their y constant (402 / 423); the
    5.5 hand table's `what` text has the two swapped (both rows are mode 'S', so nothing differs at run time); the
    5.6 one was corrected after the resolver reported it. Pinned so a resolver change is noticed."""
    notes = R.label_notes(runs[b].table, truth["builds"][b]["table"])
    if b == "v5.5":                      # master's thinkertext.cpp still has the swap
        assert len(notes) == 2 and all("pop boom" in n and "nerve staple" in n for n in notes), notes
    else:                                # fixed in the 5.6 pin's sources (0c77489) after this resolver reported it
        assert notes == [], notes


NEW_IN_561 = ("aivis.zocreveal", "aivis.rollreveal")   # uimod's groups first written for the 5.6.1 pin (GROUP_SINCE)
# ... and for the 5.6.2 pin: Thinker's own route-finder (thinkeraivis.cpp) ...
ROUTE_GROUPS_562 = ("aivis.route",)
#: the table keys of the 5.6.2 group (Thinker's own Path_find / Path_move / Path_zoc_path, retarget package 1)
ROUTE_KEYS = {f"aivis.{k}" for k in ("kThinkerPathFind", "kThinkerPathMove", "kThinkerZocPath", "len.kThinkerZocPath",
                                      "kZocPathHead", "kZocPathCalls", "kPathMoveOccSite", "len.kPathMoveOccSite",
                                      "kPathMoveOccResume", "kPathMoveOccEmpty", "replay.kPathMoveOccSite",
                                      "StubPathMoveOccT")} | {
    f"aivis.{p}PathFind{t}{s}" for t in ("Occ1", "Occ2") for p, s in (("k", "Site"), ("len.k", "Site"), ("k", "Resume"),
                                                                      ("k", "Empty"), ("replay.k", "Site"))} | {
    f"aivis.StubPathFind{t}T" for t in ("Occ1", "Occ2")}
# ... and the hooks at the entry of Thinker's OWN ports and its slide pointers (thinkerport.cpp).
# 5.6.2 is the first build that calls its ports directly; on every older build the group stands down by VERSION, so
# those builds' tables are what they were.
PORT_GROUPS_562 = ("ports.console", "ports.mapwin", "ports.rails")
#: the nine values, as the resolver first gave them; test_5_6_2_the_ports_are_what_the_bytes_say reads each from the
#: DLL's bytes a second way, so this literal is not only the resolver's own output written down
PORTS_562 = {"ports.kHumanTurn": 0x69BC0, "ports.kHumanTurnHead": "55 57 56 53 89 CB",
             "ports.kVehTurn": 0x69700, "ports.kVehTurnHead": "55 57 56 53 89 CB",
             "ports.kSetCenter": 0x820D0, "ports.kSetCenterHead": "55 89 CD 57 56 53",
             "ports.kBaseWinOnStatus": 0x13D00, "ports.kSlideShowPtr": 0x121824, "ports.kSlideHidePtr": 0x121820}
# ... and the single-player attack flags (owner 2026-12-24): an entry detour on Thinker's mod_enemy_veh
ATTACK_GROUPS_562 = ("aivis.attackflags",)
ATTACK_KEYS_562 = {"aivis.kModEnemyVeh", "aivis.kModEnemyVehDetourLen", "aivis.kModEnemyVehPrologue"}
#: every group first written for the 5.6.2 pin, and every table key they hold (the three packages joined)
NEW_IN_562 = ROUTE_GROUPS_562 + PORT_GROUPS_562 + ATTACK_GROUPS_562
NEW_KEYS_562 = ROUTE_KEYS | set(PORTS_562) | ATTACK_KEYS_562
#: fixes 2 and 3 back on the 5.6.2 pin (owner 2026-12-23: "Plan it on PR 18. But the issues you identified are ones that
#: we need to solve in our plan."): the keys of PR 18's design -- the scan's stack_fix call and its stub (fix 2), the
#: combat call, Thinker's veh_skip, the nerve gate and the scan's tables (fix 3). Measured Absent on 5.5 / 5.6 (their
#: scan calls stack_check type 15), stood down by ruling on 5.6.1.
ARTY_KEYS_562 = {f"aivis.{k}" for k in ("kThinkerStackFix", "kBombDefendCall", "StubBombDefendT", "kThinkerVehSkip",
                                        "kNerveSite", "kNerveResume", "kNerveJoin", "len.kNerveSite",
                                        "replay.kNerveSite", "StubNerveGateT", "kDuelCall", "kTableOffsetX",
                                        "kTableOffsetY", "kTableRange", "kMaxTableRange", "kTableOffsetXAt",
                                        "kTableOffsetYAt", "kTableRangeAt", "kFightOffsetXAt", "kFightOffsetYAt")}
#: the 5.6 port's own keys of fixes 2 and 3 (the type-15 stack_check call, its stub, the entry record): measured Absent
#: from 5.6.1 on, where action_destroy calls allow_defend_arty and never writes the flags
ARTY_GONE_562 = {"aivis.kBombScanCall", "aivis.kModStackCheck", "aivis.StubBombardStackCheckT", "aivis.kDestroySkipCall"}


# ---- the second reading: 5.6.2's values from the DLL's bytes alone (thinker_plain.py) ---------------------------
@pytest.fixture(scope="module")
def plain562() -> TP.Plain:
    _need(_dll("v5.6.2"), "the official thinker.dll v5.6.2")
    return TP.read(_dll("v5.6.2"))


def test_the_second_reading_shares_nothing_with_the_resolver():
    """thinker_plain.py imports the standard library, pefile and capstone, and no module of this repo: what it reads
    it reads without the resolver's index, helpers or rules, or its agreement with the table would be the resolver
    agreeing with itself."""
    import ast
    src = Path(TP.__file__).read_text(encoding="utf-8")
    names = set()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Import):
            names |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            names.add((n.module or "").split(".")[0])
    assert names == {"__future__", "copy", "functools", "re", "struct", "pathlib", "pefile", "capstone"}
    assert not re.search(r"sys\.path|importlib|__import__|\bexec\(|\beval\(", src)


def test_the_second_reading_is_of_the_pinned_build():
    """A re-pin does not leave the new build with one reading unnoticed: thinker_plain.py says which build it reads,
    and that is the pinned one. On a new pin this fails until the reading is taken over to it, build by build -- or
    until someone writes here that the new pin's values have only the resolver's."""
    assert TP.BUILD == SP.TAG, (f"thinker_plain.py reads {TP.BUILD}; uimod.dll is pinned to {SP.TAG}: read the new "
                                "build's values a second way (work\\thinker-repin\\README.md, step 6)")


def test_5_6_2_the_second_reading_and_what_it_does_not_reach(plain562, truth):
    """v5.6.2's fixture entry was read back from sources the resolver's own table generated, so on that build
    test_reproduces_the_hand_table_exactly compares the resolver with itself. Here 63 of the 130 values are read from
    the official DLL's bytes by thinker_plain.py and must equal BOTH the committed table (which
    test_generated_files_are_current ties to the resolver's run) and the fixture: the PE header's two fields, the 17
    functions patch_setup aims an engine site at (decoded from the install's own bytes), the 13 values read off their
    first instructions, the 6 pointers to engine functions, BaseWin_on_status, the route group's other 22, and fixes
    2 and 3's two call sites. The other 67 are listed in thinker_plain.NOT_REACHED under why: a key added to the
    table must be read a second way or be named there."""
    js = OUT / "thinker_sites_v5.6.2.json"
    _need(js, "the reviewed re-pin table")
    table = json.loads(js.read_text(encoding="utf-8"))["table"]
    hand = truth["builds"]["v5.6.2"]["table"]
    read = {**TP.installed(plain562), **TP.ports(plain562)[0], **TP.route(plain562), **TP.arty(plain562)}
    assert len(read) == 63 and len(TP.installed(plain562)) == 2 + 17 + 13 + 6 and len(TP.route(plain562)) == 24
    for k, v in read.items():
        assert TP.canon(v) == TP.canon(table[k]), f"{k}: the table"
        assert TP.canon(v) == TP.canon(hand[k]), f"{k}: the fixture"
    unread = [k for ks in TP.NOT_REACHED.values() for k in ks]
    assert len(unread) == len(set(unread)) == 67 and not set(unread) & set(read)
    assert set(read) | set(unread) == set(table), "a key of the table is neither read a second way nor named as unread"
    assert set(read) <= set(NEW_KEYS_562) | {k for k in table if not k.startswith("ports.")}
    assert NEW_KEYS_562 <= set(read), "every value first pinned for 5.6.2 (24 route, 9 ports, 3 attack flags) is read a second way"
    assert {"aivis.kThinkerStackFix", "aivis.kThinkerVehSkip", "aivis.kBombDefendCall", "aivis.kDuelCall"} <= set(read)


def test_5_6_2_the_ports_are_what_the_bytes_say(plain562):
    """PORTS_562 above was written down from the resolver's own first run. Here the nine are read from the bytes:
    the three ports from the jump patch_setup writes over the engine's entry (`C6 05 <entry> E9` and the displacement
    stored after it), their heads from the first whole instructions that cover the detour's 6 bytes,
    BaseWin_on_status from the store into the engine's vtable slot 0x66A3B8 (the slot's address is loaded from the
    one dword that holds it, and the store follows the one compare with the engine's handler 0x41DAD0), and each
    slide pointer as the one dword holding the engine function's address -- which code names ONCE in the whole DLL, in a
    call through it inside BaseWin_on_status."""
    p = plain562
    got, seen = TP.ports(p)
    assert got == PORTS_562
    for key, site in (("ports.kHumanTurn", 0x514050), ("ports.kVehTurn", 0x513B90), ("ports.kSetCenter", 0x46B1F0)):
        assert p.installs[site] == {("jump", PORTS_562[key])}, "the engine's entry is aimed here and nowhere else"
    assert p.u32(seen["slot_cell"]) == 0x66A3B8 and p.code_refs(seen["slot_cell"]) == [seen["load"] + 2]
    assert seen["load"] < seen["guard"] < seen["store"] <= seen["guard"] + 0x20
    body = p.body(got["ports.kBaseWinOnStatus"])
    for key, va in (("ports.kSlideShowPtr", 0x45D440), ("ports.kSlideHidePtr", 0x45D970)):
        assert p.u32(got[key]) == va and len(p.code_refs(got[key])) == 1
        assert seen["calls"][key] in body and p.code_refs(got[key]) == [seen["calls"][key] + 2]
    assert len(set(seen["calls"].values())) == 2


def test_the_second_reading_follows_the_bytes_it_is_given(plain562):
    """The reading is no copy of the table: with a byte of the image changed it reads another value, or stops when the
    shape it expects is gone."""
    p = plain562
    # order_veh's install: the displacement patch_setup stores after the E9 it writes at the engine's 0x5947C0
    at = p.img.index(b"\xC7\x05" + struct.pack("<I", 0x5947C1)) + 6
    moved = p.with_bytes(at, struct.pack("<i", struct.unpack_from("<i", p.img, at)[0] + 0x10))
    assert TP.installed(moved)["aivis.kOrderVeh"] == TP.installed(p)["aivis.kOrderVeh"] + 0x10 == 0xD3D90
    # Path_find's first occupancy test, its mask 2 -> 4: one test of the unit bit left
    site = TP.route(p)["aivis.kPathFindOcc1Site"]
    assert p.img[site:site + 4] == bytes.fromhex("F6410802")
    with pytest.raises(TP.Unread, match="tests the unit bit 1 times"):
        TP.route(p.with_bytes(site + 3, b"\x04"))
    # Path_move's `test al, 3` after the replaced load and store
    resume = TP.route(p)["aivis.kPathMoveOccResume"]
    with pytest.raises(TP.Unread, match="`test al, 3` in Path_move"):
        TP.route(p.with_bytes(resume + 1, b"\x01"))
    # a seventh caller of Path_zoc_path, outside Path_find (the review's poke: a call in Path_move re-aimed)
    zoc = TP.route(p)["aivis.kThinkerZocPath"]
    assert p.img[0xA4535] == 0xE8
    with pytest.raises(TP.Unread, match="called from Path_find alone"):
        TP.route(p.with_bytes(0xA4536, struct.pack("<i", zoc - (0xA4535 + 5))))
    # the slide_show pointer holding another address: no dword holds the engine's slide_show
    cell = TP.ports(p)[0]["ports.kSlideShowPtr"]
    with pytest.raises(TP.Unread, match="dword holding engine 0x45D440"):
        TP.ports(p.with_bytes(cell, struct.pack("<I", 0x45D444)))
    # a second code reference to the slide_hide pointer: one of the calls through the enemy_move pointer re-aimed
    hide = TP.ports(p)[0]["ports.kSlideHidePtr"]
    ref = p.code_refs(TP.installed(p)["aivis.kEnemyMovePtr"])[0]
    with pytest.raises(TP.Unread, match="code reference to ports.kSlideHidePtr"):
        TP.ports(p.with_bytes(ref, struct.pack("<I", p.base + hide)))


def test_stood_down_groups_are_reported_not_invented(runs, truth):
    """5.6: fix 1 and leaderfree's Thinker half are owner rulings -- searched, reported, never in the table; every key
    they hold was in the 5.5 hand table and none is in the 5.6 one."""
    six, five = runs["v5.6"], truth["builds"]["v5.5"]["table"]
    six_groups = {it.key: it.group for it in six.items}
    # the two refused/failed-move reveal groups (uimod's from 5.6.1 on), and the route-finder's and the ports' (5.6.2 on),
    # stand down on 5.6 by VERSION, not by ruling
    by_version = {k for k in six.stood_down if six_groups[k] in NEW_IN_561 + NEW_IN_562}
    assert by_version == {"aivis.kSpotLoc", "aivis.kSiteZocReveal", "aivis.kSiteRollReveal"} | NEW_KEYS_562 and all(
        f"written for {'v5.6.2' if six_groups[k] in NEW_IN_562 else 'v5.6.1'} and later" in six.stood_down[k]
        for k in by_version), by_version
    downs = set(six.stood_down) - by_version
    assert downs and all(k.startswith(("aivis.kReveal", "aivis.StubCombatRevealT", "aivis.len.kRevealSite",
                                       "aivis.replay.kRevealSite", "leaderfree.")) for k in downs), downs
    assert downs <= set(five) and not downs & set(truth["builds"]["v5.6"]["table"])
    assert not downs & set(six.table)
    assert not any(w["bytes"].startswith("83 BD 2C FF FF FF 01") for w in six.table["aivis.BytesAtT"])
    # 5.5: no ruling; only the groups uimod wrote for later builds (netsync 5.6; zocreveal and rollreveal 5.6.1) stand
    # down there, by version, never in its table
    groups = {it.key: it.group for it in runs["v5.5"].items}
    five_down = runs["v5.5"].stood_down
    since = {"aivis.netsync": "v5.6", **{g: "v5.6.1" for g in NEW_IN_561}, **{g: "v5.6.2" for g in NEW_IN_562}}
    assert five_down and all(groups[k] in since and f"written for {since[groups[k]]} and later" in why
                             for k, why in five_down.items()), five_down
    assert {groups[k] for k in five_down} == set(since)
    assert not set(five_down) & set(five) and not set(five_down) & set(runs["v5.5"].table)
    assert not any(groups.get(k) == "aivis.netsync" for k in six.stood_down)


def test_5_6_1_stand_downs_are_the_owners_rulings(runs):
    """5.6.1: Thinker rewrote action_destroy's counter-battery scan. Owner 2026-12-03 ("Stand both down"): fix 2 (the
    scan's undetected-stack skip) and fix 3 (the repaired duel) are not installed there. Owner 2026-12-05: neither is
    the wrapper around the scan's combat call (the 1.0.0 rule: a filtered AI firer does not shoot a stack it has never
    seen), and the two stand-downs made for 5.6 (fix 1, leaderfree) are confirmed for this build. Every key of all
    five groups is out of the table, each with its ruling's own words; no stand-down is merely inherited; and nothing
    ELSE left the 5.6 table, and only the two move-reveal groups (uimod's from 5.6.1 on) joined it."""
    one, six = runs["v5.6.1"], runs["v5.6"]
    assert one.ok and one.build["rulings"] == "v5.6.1" and not one.build["rulings_inherited"]
    groups = {it.key: it.group for it in one.items}
    # the ports group (uimod's from 5.6.2 on) stands down here by VERSION, not by a ruling
    ports = {k: why for k, why in one.stood_down.items() if groups[k] in PORT_GROUPS_562}
    assert set(ports) == set(PORTS_562) and all("written for v5.6.2 and later" in w for w in ports.values()), ports
    by = {}
    for k, why in one.stood_down.items():
        if k in ports:
            continue
        g = groups[k]
        if g in ROUTE_GROUPS_562 + ATTACK_GROUPS_562:   # uimod's route-finder and attack-flags groups: by version
            assert "written for v5.6.2 and later" in why, (k, why)
            continue
        by.setdefault(".".join(g.split(".")[:2]) if g.startswith("aivis.") else g, {})[k] = why
    assert set(by) == {"aivis.fix1", "aivis.fix2", "aivis.fix3", "aivis.pillage", "leaderfree"}, sorted(by)
    assert {k for k in one.stood_down if groups[k] in ROUTE_GROUPS_562} == ROUTE_KEYS
    assert {k for k in one.stood_down if groups[k] in NEW_IN_562} == NEW_KEYS_562
    for g in ("aivis.fix2", "aivis.fix3"):
        assert all(w.startswith('owner 2026-12-03 ("Stand both down")') for w in by[g].values()), by[g]
    for g in ("aivis.fix1", "leaderfree"):
        assert all(w.startswith('owner 2026-11-24, confirmed for 5.6.1 by the owner 2026-12-05 ("I approve of number '
                                'three as well")') for w in by[g].values()), by[g]
    assert all(w.startswith('owner 2026-12-05 ("We\'re going to stand down on decision number two. Let\'s not keep it. '
                            'It risks future compatibility.")') for w in by["aivis.pillage"].values()), by["aivis.pillage"]
    assert not any("INHERITED" in w or "carried over" in w for w in one.stood_down.values())
    assert set(by["aivis.fix2"]) == {"aivis.kBombScanCall", "aivis.kModStackCheck", "aivis.StubBombardStackCheckT",
                                     "aivis.kThinkerStackFix", "aivis.kBombDefendCall", "aivis.StubBombDefendT"}
    assert set(by["aivis.fix3"]) == {"aivis.kThinkerVehSkip", "aivis.kDestroySkipCall", "aivis.kNerveSite",
                                     "aivis.kNerveResume", "aivis.kNerveJoin", "aivis.len.kNerveSite",
                                     "aivis.replay.kNerveSite", "aivis.StubNerveGateT", "aivis.kDuelCall",
                                     "aivis.kTableOffsetX", "aivis.kTableOffsetY", "aivis.kTableRange",
                                     "aivis.kMaxTableRange", "aivis.kTableOffsetXAt", "aivis.kTableOffsetYAt",
                                     "aivis.kTableRangeAt", "aivis.kFightOffsetXAt", "aivis.kFightOffsetYAt"}
    assert set(by["aivis.pillage"]) == {"aivis.kSitePillageFight", "aivis.kPillageWitness", "aivis.kPillageWitnessBytes"}
    # what left the 5.6 table is exactly those three groups (but for PR 18's keys, written for 5.6.2: Absent on 5.6);
    # only the zocreveal and rollreveal groups joined it
    assert not ARTY_KEYS_562 & set(six.table) - {"aivis.kThinkerVehSkip", "aivis.kNerveSite", "aivis.kNerveResume",
                                                 "aivis.kNerveJoin", "aivis.len.kNerveSite", "aivis.replay.kNerveSite",
                                                 "aivis.StubNerveGateT"}
    assert set(six.table) - set(one.table) == (set(by["aivis.fix2"]) | set(by["aivis.fix3"]) | set(by["aivis.pillage"])) \
        - (ARTY_KEYS_562 - set(six.table))
    joined = {k for k, g in groups.items() if g in NEW_IN_561}
    assert set(one.table) - set(six.table) == joined == {"aivis.kSpotLoc", "aivis.kSiteZocReveal", "aivis.kSiteRollReveal"}
    # no witness of fix 2 / fix 3 is byte-checked any more, and the other groups' witnesses are all still there
    gone = {"bombScanArgs", "kPillageWitness", "destroySkipArgs", "destroyZeroFlags", "nerveSite", "nerveJoin",
            "nerveJoinNext"}
    names = set(one.table["aivis.W"])
    assert gone <= set(six.table["aivis.W"]) and names == set(six.table["aivis.W"]) - gone
    # nothing in the table lies inside action_destroy but its entry: the sync lines' bombard-order detour (the
    # function's address and head), which is no part of any stood-down group
    assert groups["aivis.kThinkerDestroy"] == "aivis" and {"aivis.kThinkerDestroy", "aivis.kDestroyHead"} <= set(one.table)
    got = {it.key: it.value for it in one.items}
    lo, hi = got["fn.action_destroy"], got["fn.action_arty"]

    def inside(v):
        if isinstance(v, bool):
            return []
        if isinstance(v, int):
            return [v] if lo < v < hi else []
        if isinstance(v, dict):
            return [x for k, y in v.items() if k in ("rva", "site") or isinstance(y, (dict, list)) for x in inside(y)]
        if isinstance(v, list):
            return [x for y in v for x in inside(y)]
        return []
    assert lo < hi and {k: inside(v) for k, v in one.table.items() if inside(v)} == {}, "an offset inside action_destroy"
    # the pillage call itself is still there, found and checked (only set aside); fix 2's scan call and fix 3's entry
    # record are gone from the DLL: measured Absent (the source calls allow_defend_arty and never writes the flags)
    why = {it.key: it.why for it in one.items}
    checks = {it.key: it.check for it in one.items}
    assert lo < got["aivis.kSitePillageFight"] < hi and not why["aivis.kSitePillageFight"]
    for k in ("aivis.kBombScanCall", "aivis.kDestroySkipCall"):
        assert not why[k] and got[k] is None and "absent on this build" in checks[k], (k, why[k], checks[k])
    # PR 18's sites are there on 5.6.1 too, found and checked (only set aside by the ruling)
    assert lo < got["aivis.kBombDefendCall"] < got["aivis.kDuelCall"] < hi


CARRIED_562 = "carried from 5.6.1, Thinker source unchanged, owner-confirmed 2026-12-20 (first ruled "


def test_5_6_2_stand_downs_are_carried_and_owner_confirmed(runs):
    """5.6.2: the five stand-downs of 5.6.1 are carried, each with its own line in the build's entry saying so (the
    Thinker code each rests on is unchanged in 5.6.2; owner-confirmed 2026-12-20). The build picks its OWN rulings by
    MD5, so none is merely inherited; the same keys stand down as on 5.6.1 and the same keys are in the table."""
    two, one = runs["v5.6.2"], runs["v5.6.1"]
    assert two.ok and two.build["rulings"] == "v5.6.2" and not two.build["rulings_inherited"]
    assert two.build["md5"] == R.RULINGS["v5.6.2"]["md5"] == "6c3ef39050ab26c22a3d3db8943cdd77"
    assert set(R.RULINGS["v5.6.1"]["groups"]) == {"aivis.fix1", "aivis.fix2", "aivis.fix3", "aivis.pillage", "leaderfree"}
    # owner 2026-12-23: fixes 2 and 3 come back on 5.6.2 (PR 18's design); the other three stand-downs are carried
    assert set(R.RULINGS["v5.6.2"]["groups"]) == {"aivis.fix1", "aivis.pillage", "leaderfree"}
    assert all(w.startswith(CARRIED_562) for w in R.RULINGS["v5.6.2"]["groups"].values())
    # ... and for the route-finder and ports groups, uimod's from 5.6.2 on: stood down on 5.6.1 by version, in
    # 5.6.2's table; fixes 2 and 3: stood down on 5.6.1 by ruling, PR 18's keys in 5.6.2's table, the 5.6 port's Absent
    assert set(two.stood_down) == set(one.stood_down) - NEW_KEYS_562 - ARTY_KEYS_562 - ARTY_GONE_562
    assert set(two.table) == set(one.table) | NEW_KEYS_562 | ARTY_KEYS_562
    assert not ARTY_GONE_562 & (set(two.table) | set(two.stood_down))
    assert all(w.startswith(CARRIED_562) and "INHERITED" not in w for w in two.stood_down.values()), two.stood_down
    # the first ruling's date rides along, so the report still says when each was made
    groups = {it.key: it.group for it in two.items}
    first = {"aivis.fix1": "2026-11-24", "leaderfree": "2026-11-24", "aivis.pillage": "2026-12-05"}
    for k, why in two.stood_down.items():
        g = groups[k]
        g = ".".join(g.split(".")[:2]) if g.startswith("aivis.") else g
        assert why.startswith(CARRIED_562 + first[g]), (k, why)
    assert R.LATEST_PIN == "v5.6.2"


def test_fixes_2_and_3_on_each_build_are_measured_absent_or_ruled(runs):
    """Every key of fixes 2 and 3 is accounted for on every build: in the table, stood down by a ruling (5.6.1), or
    measured Absent with the reason in its row (the 5.6 port's keys from 5.6.1 on; PR 18's on 5.5 and 5.6)."""
    def absent(run, keys):
        items = {it.key: it for it in run.items}
        for k in keys:
            it = items[k]
            assert it.ok and it.value is None and "absent on this build" in it.check, (k, it.check, it.why)
            assert k not in run.table and k not in run.stood_down, k
    two = runs["v5.6.2"]
    absent(two, ARTY_GONE_562)
    assert ARTY_KEYS_562 <= set(two.table)
    for b in ("v5.5", "v5.6"):
        absent(runs[b], ARTY_KEYS_562 - {"aivis.kThinkerVehSkip", "aivis.kNerveSite", "aivis.kNerveResume",
                                         "aivis.kNerveJoin", "aivis.len.kNerveSite", "aivis.replay.kNerveSite",
                                         "aivis.StubNerveGateT"})
    items = {it.key: it for it in two.items}
    assert "allow_defend_arty" in items["aivis.kBombScanCall"].check
    assert "VehAttackFlags" in items["aivis.kDestroySkipCall"].check
    # the values read from the disassembly (step 1)
    want = {"aivis.kThinkerStackFix": 0xC36F0, "aivis.kBombDefendCall": 0xDB852, "aivis.kDuelCall": 0xDBA14,
            "aivis.kThinkerVehSkip": 0xC5FD0, "aivis.kNerveSite": 0xE3DCF, "aivis.kNerveResume": 0xE3DD5,
            "aivis.kNerveJoin": 0xE3E1F, "aivis.kMaxTableRange": 8}
    assert {k: two.table[k] for k in want} == want
    assert two.table["aivis.StubBombDefendT"] == ["esp+0x30", "esp+0x68", "esp+0xC"]
    assert two.table["aivis.kTableRange"] == "1 9 25 49 81 121 169 225 289"
    # path.h's tables are `const int`: action_destroy and mod_battle_fight each index their own copy (same values)
    assert {k: two.table[k] for k in ("aivis.kTableOffsetXAt", "aivis.kTableOffsetYAt", "aivis.kTableRangeAt",
                                      "aivis.kFightOffsetXAt", "aivis.kFightOffsetYAt")} == {
        "aivis.kTableOffsetXAt": 0x13E9E0, "aivis.kTableOffsetYAt": 0x13E540, "aivis.kTableRangeAt": 0x13EE80,
        "aivis.kFightOffsetXAt": 0x13F5A0, "aivis.kFightOffsetYAt": 0x13F100}
    # T4: the owner slot lies above every call's stack arguments (action_destroy's calls are given six at most)
    assert "[esp+0x2C] >= 4 x 6" in items["w.bombDefendOwner"].check
    # T5: the next-tile proof is fix 2's own (standing fix 3 down alone keeps it)
    assert "the `js` lands on the scan's next-tile step" in items["aivis.kBombDefendCall"].check


@pytest.mark.parametrize("b", BUILDS)
def test_every_item_names_its_anchor_and_check(runs, b):
    for it in runs[b].items:
        if it.ok:
            assert it.anchor and it.check, it.key


@pytest.mark.parametrize("b", BUILDS)
def test_generated_files_are_current(runs, b):
    """work\\thinker-repin holds the reviewed output; a resolver change that moves a value must regenerate it.
    A snapshot: the committed files against what the resolver writes today, which shows they are current and not that
    they are right."""
    js, md = OUT / f"thinker_sites_{b}.json", OUT / f"thinker_sites_{b}.md"
    pj = OUT / f"thinker_sites_{PREV[b]}.json" if b in PREV else None
    for p in (js, md, pj or js):
        _need(p, "the reviewed re-pin table")
    assert json.loads(js.read_text(encoding="utf-8")) == json.loads(json.dumps(R.table_doc(runs[b])))
    prev = json.loads(pj.read_text(encoding="utf-8")) if pj else None
    assert md.read_text(encoding="utf-8") == R.report_md(runs[b], prev)


def test_regenerating_uimods_header_from_the_official_dll_reproduces_it(runs):
    """The staleness guard of the wiring: the official pinned DLL -> the resolver's table -> thinker_pin.h, run end to
    end in memory, gives exactly the header uimod.dll compiles (test_thinker_pin_header.py holds the rest).
    A snapshot: the committed header against what the same tools generate today, which shows it is current and not
    that an offset in it is right."""
    import thinker_pin_header as H
    import version as V
    b = "v" + V.THINKER_SUPPORTED_VERSION
    doc = json.loads(json.dumps(R.table_doc(runs[b])))
    assert H.render(doc, H.table_path().name) == H.HEADER.read_text(encoding="utf-8")


def test_fixture_matches_this_checkout():
    """The hand table in THIS checkout's sources equals the fixture entry of the build it pins (version.h)."""
    fx = PT.load_fixture()
    t = PT.parse_tree(ROOT)
    b = PT.pinned_build(t, fx)
    assert b is not None, "the checkout pins a Thinker build the fixture does not know"
    assert t == fx["builds"][b]["table"]


def test_diff_lists_the_changes_in_kind(runs):
    """A snapshot: the lines expected here were read off the tool's own diff of the two hand-found builds, so this
    shows the diff still says them and not that it would say every change in kind."""
    prev = json.loads(json.dumps(R.table_doc(runs["v5.5"])))
    d = "\n".join(R.diff_kind(prev, runs["v5.6"]))
    assert "`aivis.kThinkerAirdropDetourLen`: 6 -> 7" in d
    assert "'ebp-0x128'" in d and "'ebp-0x148'" in d        # the defender word moved in the 5.6 frame
    assert "`aivis.replay.kAskSite`" in d                    # the replayed movzx reads another slot
    assert "`aivis.imm.kThinkerAirdrop`: in 5.5, not in this table" in d
    assert "`leaderfree.kThCall`: in 5.5, not in this table (stood down" in d


# ---- the index ---------------------------------------------------------------------------------------------------
def test_register_flow_on_the_stub_sites(images, truth):
    for b, im in images.items():
        t = truth["builds"][b]["table"]
        for reg in ("ebx", "esi"):
            assert im.reg_kept(t[f"aivis.kStubs.{reg}.witness"], t[f"aivis.kStubs.{reg}.site"], reg) is None
        assert im.reg_kept(t["aivis.kStubs.esi.witness"], t["aivis.kStubs.esi.site"], "eax") is not None


def test_a_function_entry_is_an_unknown_predecessor(images):
    """Audit H3: a function entered only through a patch_setup install (no E8 caller) must not read as 'unreachable'."""
    for b, im in images.items():
        fn = im.installs[0x4CD090]                           # action_arty: installed, no direct caller
        assert fn not in im.calls
        assert im.preds(fn) is None
        x = im.walk(fn, 3)[2]
        assert im.reaching_def(x.addr, "ebx")[1] is not None or im.reaching_def(x.addr, "ebx")[0]


def test_installs_are_paired_through_the_helper_call(images):
    """Audit H4: each install pair comes from ONE helper call's own argument stores; the helper's kind matches."""
    for b, im in images.items():
        assert all(len({f for f, _ in lst}) == 1 for lst in im.install_list.values())
        assert im.install_kind[0x579362] == "call" and im.install_kind[0x5947C0] == "jump"


def test_rulings_follow_the_build(raw, images):
    """Audit B6: an unknown build must NAME the rulings it inherits, and every inherited stand-down is marked."""
    m = _poke(raw["v5.6"], images["v5.6"].text_lo + 0x10, b"\xcc")       # any change: another MD5
    im = TI.load_bytes(m, _dll("v5.6"))
    with pytest.raises(ValueError, match="not a pinned build"):
        R.resolve(_dll("v5.6"), _src("v5.6"), im=im)
    run = R.resolve(_dll("v5.6"), _src("v5.6"), rulings="v5.6", im=im)
    # every RULING is marked inherited; a group stood down by version (uimod's, newer than the build) is a fact, not a
    # ruling, and stays as it is
    rul = {k: v for k, v in run.stood_down.items() if "not part of this build's pin" not in v}
    assert run.build["rulings_inherited"] and rul and all(v.startswith("INHERITED") for v in rul.values())
    with pytest.raises(ValueError, match="unknown rulings"):
        R.resolve(_dll("v5.6"), _src("v5.6"), rulings="v9", im=im)


def test_output_never_touches_another_builds_table(tmp_path, runs):
    """Audit B5 / B8: a table of another MD5 is never overwritten or removed; this build's old table is removed
    BEFORE resolving, so a crash cannot leave it."""
    other = tmp_path / "thinker_sites_v5.6.json"
    other.write_text(json.dumps({"build": {"md5": "0" * 32}}), encoding="utf-8")
    with pytest.raises(ValueError, match="belongs to another build"):
        R.claim(tmp_path, "5.6", runs["v5.6"].build["md5"])
    assert other.exists()
    other.write_text(json.dumps({"build": {"md5": runs["v5.6"].build["md5"]}}), encoding="utf-8")
    R.claim(tmp_path, "5.6", runs["v5.6"].build["md5"])
    assert not other.exists()


# ---- failure: one thing broken at a time, in memory --------------------------------------------------------------
def _poke(raw: bytes, rva: int, new: bytes, old: bytes | None = None) -> bytes:
    import pefile
    p = pefile.PE(data=raw, fast_load=True)
    off = p.get_offset_from_rva(rva)
    if old is not None:
        assert raw[off:off + len(old)] == old, (hex(rva), raw[off:off + len(old)].hex(" "))
    return raw[:off] + new + raw[off + len(new):]


def _move_reloc(raw: bytes, old: int, new: int) -> bytes:
    """Re-point one HIGHLOW relocation entry to another RVA in the same 4 KB page (a rebuild moves relocs with code)."""
    import pefile
    p = pefile.PE(data=raw)
    for blk in p.DIRECTORY_ENTRY_BASERELOC:
        for e in blk.entries:
            if e.rva == old:
                assert new >> 12 == old >> 12
                off = e.struct.get_file_offset()
                return raw[:off] + struct.pack("<H", (3 << 12) | (new & 0xFFF)) + raw[off + 2:]
    raise AssertionError(f"no relocation at {old:#x}")


def _groups_of(key: str | None) -> tuple[str, ...] | None:
    """The filter for a test that asserts ONE named failing key: that key's group (resolve brings in what it needs)."""
    return None if key is None else (next(g for k, g, _ in R.RECIPES if k == key),)


def _mutated_run(raw: bytes, b: str, src: Path | None = None, only: str | None = None) -> R.Run:
    """A build with its bytes changed, resolved. `only` = the one key the test asserts on: the run is then FILTERED
    to that key's group and what it asks for (R.resolve(groups=...)) -- every item it holds is the whole run's item
    (test_a_filtered_run_holds_the_whole_runs_items; each test that passes `only` was compared with its whole run,
    item by item, when it was converted, 2026-12-20). A test that asserts on the whole result -- run.ok, the table,
    exactly which keys fail -- passes no `only`."""
    return R.resolve(_dll(b), src or _src(b), rulings=b, im=TI.load_bytes(raw, _dll(b)), groups=_groups_of(only))


def _failed(run: R.Run) -> dict[str, str]:
    return {it.key: it.why for it in run.items if not it.ok and not it.stood_down}


def test_fails_when_at_war_tests_another_bit(raw, truth):
    """The leaf that answers at_war now tests bit 3: the emulated behaviour no longer matches -> no table."""
    aw = truth["builds"]["v5.6"]["table"]["aivis.kAtWar"]
    m = _poke(raw["v5.6"], aw + 0x32, bytes([0xC0, 0xE8, 0x03]), bytes([0xC0, 0xE8, 0x04]))
    run = _mutated_run(m, "v5.6")
    f = _failed(run)
    assert not run.ok and run.table == {} and "aivis.kAtWar" in f and "aivis.kStubs.ebx.site" in f


def test_fails_when_the_vehs_loop_steps_wrong(raw, images, truth):
    """combat_move's artillery loop stepping by 0x30: the register-flow check on the loop fails."""
    im = images["v5.6"]
    w = truth["builds"]["v5.6"]["table"]["aivis.kStubs.ebx.witness"]
    lo, hi = im.func_of(w)
    step = next(x.addr for x in im.func_insns(lo) if x.mnem == "add" and x.ops == "ebx, 0x34")
    m = _poke(raw["v5.6"], step, bytes([0x83, 0xC3, 0x30]), bytes([0x83, 0xC3, 0x34]))
    f = _failed(_mutated_run(m, "v5.6", only="fn.combat_move"))
    assert "fn.combat_move" in f and "sizeof(VEH)" in f["fn.combat_move"]


def test_fails_when_a_label_is_ambiguous(raw, images):
    """A second .data array initialised to "N +%d": the label anchor is no longer unique."""
    im = images["v5.5"]
    _, lo, hi = next(s for s in im.sections if s[0] == ".data")
    blank = im.img.find(b"\0" * 16, lo + 0x100, hi)
    m = _poke(raw["v5.5"], blank + 4, b"N +%d\0")
    f = _failed(_mutated_run(m, "v5.5"))
    assert "label.sat_n" in f and "2 matches" in f["label.sat_n"] and "text.kSites" in f


def test_fails_when_an_install_moves(raw, images):
    """patch_setup no longer jumps engine order_veh (0x5947C0) anywhere: the install anchor is gone."""
    im = images["v5.5"]
    a = im.eng_refs[0x5947C0][0]                              # mov byte ptr [0x5947c0], 0xe9
    m = _poke(raw["v5.5"], a + 2, struct.pack("<I", 0x5947D0), struct.pack("<I", 0x5947C0))
    run = _mutated_run(m, "v5.5")
    f = _failed(run)
    assert not run.ok and "fn.order_veh" in f and "aivis.kSiteZocMoveGate" in f


def test_fails_when_the_source_names_another_function(raw, images, tmp_path):
    """The release source must name the function Thinker installs, once: a renamed or a second write fails."""
    text = (_src("v5.6") / "patch.cpp").read_text(encoding="utf-8", errors="replace")
    for bad in (text.replace("write_jump(0x4CC360, (int)action_airdrop)", "write_jump(0x4CC360, (int)action_airdrop_v2)"),
                text.replace("write_jump(0x4CC360, (int)action_airdrop);",
                             "write_jump(0x4CC360, (int)action_airdrop);\n    write_jump(0x4CC360, (int)&alt);")):
        src = tmp_path / str(abs(hash(bad)))
        src.mkdir()
        (src / "patch.cpp").write_text(bad, encoding="utf-8")
        (src / "main.h").write_text((_src("v5.6") / "main.h").read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
        run = R.resolve(_dll("v5.6"), src, rulings="v5.6", im=images["v5.6"])
        f = _failed(run)
        assert not run.ok and "fn.action_airdrop" in f and "patch.cpp" in f["fn.action_airdrop"]


def test_fails_on_a_second_install_at_one_engine_site(raw, images):
    """Audit B1: a second inlined write_jump to engine 0x4CC360 naming another function -> ambiguous, not 'last wins'."""
    im = images["v5.5"]
    pad = im.img.find(b"\x90" * 17, im.text_lo, im.text_hi)
    if pad < 0:
        pytest.skip("no 17-byte nop run to place the decoy in")
    other = 0x40340
    rel = (im.base + other) - (0x4CC360 + 5)
    code = b"\xC6\x05" + struct.pack("<I", 0x4CC360) + b"\xE9" + b"\xC7\x05" + struct.pack("<I", 0x4CC361) + \
        struct.pack("<i", rel)
    f = _failed(_mutated_run(_poke(raw["v5.5"], pad, code), "v5.5", only="fn.action_airdrop"))
    assert "fn.action_airdrop" in f and "different functions" in f["fn.action_airdrop"]


def test_decoy_combat_type_slot_is_not_taken(raw, truth):
    """Audit B2: an earlier call also taking (?, veh_id_atk, [slot]) must not move the combat_type witness."""
    m = raw["v5.6"]
    m = _poke(m, 0xD9A8B, bytes.fromhex("8B 85 10 FF FF FF 89 44 24 08"), bytes.fromhex("C7 85 08 FF FF FF 00 00 00 00"))
    m = _poke(m, 0xD9A95, bytes.fromhex("8B 85 28 FF FF FF"), bytes.fromhex("8B 85 1C FF FF FF"))
    m = _poke(m, 0xD9FB3, struct.pack("<i", 0xD9A8B - (0xD9FB2 + 5)))     # the loop-back jmp now enters the decoy
    run = _mutated_run(m, "v5.6")
    good = truth["builds"]["v5.6"]["table"]["aivis.StubPreAttackT"]
    assert (not run.ok) or run.table["aivis.StubPreAttackT"] == good, run.table.get("aivis.StubPreAttackT")


def test_fails_when_the_ask_site_loads_another_register(raw):
    """Audit H1: `movzx edx` at the ask site: the stub replays `movzx eax` -> fail, never a table."""
    m = _poke(raw["v5.6"], 0xD9FC0, bytes.fromhex("0F B6 95"), bytes.fromhex("0F B6 85"))
    m = _poke(m, 0xD9FC7, bytes.fromhex("89 95"), bytes.fromhex("89 85"))
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kAskSite"))
    assert "aivis.kAskSite" in f


def test_fails_when_a_zoc_immediate_leaves_the_detour(raw, truth):
    """Audit B3: zoc_sea's NearbyTiles immediate moved past the copied bytes -> the head check fails."""
    sea = truth["builds"]["v5.6"]["table"]["aivis.kModZocSea"]
    old = raw["v5.6"]
    import pefile
    off = pefile.PE(data=old, fast_load=True).get_offset_from_rva(sea)
    imm = old[off + 5:off + 9]
    m = _poke(old, sea, bytes.fromhex("55 57 56 53 83 EC 2C BB") + imm, bytes.fromhex("55 57 56 53 BB") + imm + bytes.fromhex("83 EC 2C"))
    m = _move_reloc(m, sea + 5, sea + 8)
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kZocSeaHead"))
    assert "aivis.kZocSeaHead" in f


def test_fails_when_a_planner_helper_is_cloned(raw, images, truth):
    """Audit B4: a copy of allow_combat elsewhere (a GCC clone) is a caller path the site list cannot see."""
    t = truth["builds"]["v5.6"]["table"]
    ac = t["aivis.kAllowCombat"]
    lo, hi = images["v5.6"].func_of(ac)
    body = images["v5.6"].img[lo:hi]
    m = _poke(raw["v5.6"], 0x2AE0, body)
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kSitesAllowCombat"))
    assert "aivis.kSitesAllowCombat" in f and "twin" in f["aivis.kSitesAllowCombat"]


def test_fails_on_a_stray_version_string(raw, images):
    """Audit B5: a 'Thinker Mod v5.5' string in the 5.6 DLL: the version no longer agrees with the source."""
    im = images["v5.6"]
    _, lo, hi = next(s for s in im.sections if s[0] == ".rdata")
    blank = im.img.find(b"\0" * 24, lo + 0x40, hi)
    m = _poke(raw["v5.6"], blank + 2, b"Thinker Mod v5.5\0")
    f = _failed(_mutated_run(m, "v5.6", only="pin.stamp"))
    assert "pin.stamp" in f


def test_fails_when_a_cells_address_is_taken(raw, truth):
    """Audit B7: `push &cell` instead of `call [cell]`: the read-only property no longer holds."""
    cell = truth["builds"]["v5.6"]["table"]["aivis.kEnemyMovePtr"]
    m = _poke(raw["v5.6"], 0xE12FD, bytes([0x68]) + struct.pack("<I", 0x71300000 + cell) + b"\x90",
              bytes([0xFF, 0x15]) + struct.pack("<I", 0x71300000 + cell))
    m = _move_reloc(m, 0xE12FF, 0xE12FE)
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kEnemyMovePtr"))
    assert "aivis.kEnemyMovePtr" in f


def test_fails_when_something_jumps_into_a_detour(raw, images, truth):
    """Audit M3: a branch landing inside order_veh's copied bytes makes the 6-byte detour unsafe."""
    im = images["v5.6"]
    ov = truth["builds"]["v5.6"]["table"]["aivis.kOrderVeh"]
    j = next(x.addr for x in im.insns if im.img[x.addr] == 0xE9 and x.size == 5 and not (ov <= x.addr < ov + 0x7000))
    m = _poke(raw["v5.6"], j + 1, struct.pack("<i", (ov + 2) - (j + 5)))
    f = _failed(_mutated_run(m, "v5.6", only="aivis.len.kOrderVeh"))
    assert "aivis.len.kOrderVeh" in f


def test_fails_when_the_nerve_join_reads_a_block_register(raw, truth):
    """Audit M2: after the join, read ecx (written inside the nerve block) before writing it -> stale on the duel
    path; the liveness check must refuse the join."""
    j = truth["builds"]["v5.6"]["table"]["aivis.kNerveJoin"]
    m = _poke(raw["v5.6"], j + 5, bytes.fromhex("89 CA"), bytes.fromhex("8B 10"))     # mov edx,[eax] -> mov edx,ecx
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kNerveJoin"))
    assert "aivis.kNerveJoin" in f


# ---- round 2 (2026-11-25): the audit's demonstrations, kept as regressions ------------------------------------------
def _redirect_one_caller(raw: bytes, im: TI.Image, fn: int, to: int, skip: int = 0) -> bytes:
    site = im.callers(fn)[skip]
    return _poke(raw, site + 1, struct.pack("<i", to - (site + 5)))


def test_fails_when_a_call_path_bypasses_a_wrapped_helper(raw, images, truth):
    """Round 2 B1: one of non_ally_in_tile's ten call paths no longer reaches it by E8 (a clone, an inlined copy):
    the source census (10 calls outside asserts) no longer matches."""
    im, t = images["v5.6"], truth["builds"]["v5.6"]["table"]
    m = _redirect_one_caller(raw["v5.6"], im, t["aivis.kNonAllyInTile"], t["aivis.kStackSearch"])
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kSitesNonAlly"))
    assert "aivis.kSitesNonAlly" in f


def test_fails_when_a_call_path_bypasses_a_detoured_port(raw, images, truth):
    """Round 2 B2: the same for an ENTRY-detoured function (zoc_veh): its census no longer matches."""
    im, t = images["v5.6"], truth["builds"]["v5.6"]["table"]
    m = _redirect_one_caller(raw["v5.6"], im, t["aivis.kModZocVeh"], t["aivis.kModZocAny"])
    f = _failed(_mutated_run(m, "v5.6"))
    assert any(k in f for k in ("aivis.kModZocVeh", "aivis.kModZocAny"))


def test_fails_when_the_nerve_join_reads_a_register_written_out_of_line(raw, truth):
    """Round 2 B3: edi is written only in the nerve block's OUT-OF-LINE part; reading it after the join must fail."""
    j = truth["builds"]["v5.6"]["table"]["aivis.kNerveJoin"]
    m = _poke(raw["v5.6"], j + 5, bytes.fromhex("89 FA"), bytes.fromhex("8B 10"))     # mov edx,[eax] -> mov edx,edi
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kNerveJoin"))
    assert "aivis.kNerveJoin" in f


def test_fails_when_a_path_skips_the_nerve_gate(raw, truth):
    """Round 2 B4: the jump that enters the nerve site goes to site + 6 instead -- around the gate."""
    s = truth["builds"]["v5.6"]["table"]["aivis.kNerveSite"]
    m = _poke(raw["v5.6"], 0xDCD74, b"\xE9" + struct.pack("<i", (s + 6) - (0xDCD74 + 5)),
              b"\xE9" + struct.pack("<i", s - (0xDCD74 + 5)))
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kNerveJoin"))
    assert "aivis.kNerveJoin" in f and "only through the site" in f["aivis.kNerveJoin"]


def test_fails_when_a_path_skips_the_ask(raw, images, truth):
    """Round 2 B4: some jump in mod_battle_fight_2 lands on the ask's resume point, skipping the ask."""
    im, t = images["v5.6"], truth["builds"]["v5.6"]["table"]
    r = t["aivis.kAskResume"]
    lo, hi = im.func_of(t["aivis.kAskSite"])
    j = next(x.addr for x in im.func_insns(lo) if im.img[x.addr] == 0xE9 and x.size == 5 and x.addr > r + 0x100)
    m = _poke(raw["v5.6"], j + 1, struct.pack("<i", r - (j + 5)))
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kAskResume"))
    assert "aivis.kAskResume" in f


def test_the_attacker_faction_slot_belongs_to_the_attacker(raw, truth):
    """Round 2 B5: is_human() after the ask site now reads the DEFENDER's faction slot: never reported as the
    attacker's."""
    m = _poke(raw["v5.6"], 0xD9B71, bytes.fromhex("89 85 B4 FE FF FF"), bytes.fromhex("89 BD BC FE FF FF"))
    m = _poke(m, 0xD9FCD, bytes.fromhex("8B 85 B4 FE FF FF"), bytes.fromhex("8B 85 08 FF FF FF"))
    run = _mutated_run(m, "v5.6")
    good = truth["builds"]["v5.6"]["table"]["aivis.StubPreAttackT"]
    assert (not run.ok) or run.table["aivis.StubPreAttackT"] == good, run.table.get("aivis.StubPreAttackT")


def test_fails_on_an_unlisted_text_write(raw, truth):
    """Round 2 B7: one more call through the right-aligned writer cell in the pop painter: an unscaled line."""
    cell = truth["builds"]["v5.6"]["table"]["text.kPtrWriteRightL5"]
    m = _poke(raw["v5.6"], 0x14682, struct.pack("<I", 0x71300000 + cell), bytes.fromhex("58 82 41 71"))
    f = _failed(_mutated_run(m, "v5.6", only="text.kSites"))
    assert "text.kSites" in f


def test_fails_on_an_unexplained_stack_change(raw):
    """Round 2 B9: `sub esp, eax` after a call in action_destroy is not a callee-clean re-balance."""
    m = _poke(raw["v5.6"], 0xD3120, bytes.fromhex("29 C4"), bytes.fromhex("85 C0"))
    f = _failed(_mutated_run(m, "v5.6", only="aivis.StubBombardStackCheckT"))
    assert "aivis.StubBombardStackCheckT" in f


def test_fails_when_a_wrapped_helper_is_installed_at_an_engine_site(raw, images, truth):
    """Round 2 B6: an inlined write_call of non_ally_in_tile at an engine site is a second, unwrapped entry."""
    im, t = images["v5.6"], truth["builds"]["v5.6"]["table"]
    pad = im.img.find(b"\x90" * 17, im.text_lo, im.text_hi)
    if pad < 0:
        pytest.skip("no 17-byte nop run to place the install in")
    fn, site = t["aivis.kNonAllyInTile"], 0x5A0000
    code = b"\xC6\x05" + struct.pack("<I", site) + b"\xE8" + b"\xC7\x05" + struct.pack("<I", site + 1) + \
        struct.pack("<i", (im.base + fn) - (site + 5))
    f = _failed(_mutated_run(_poke(raw["v5.6"], pad, code), "v5.6", only="aivis.kSitesNonAlly"))
    assert "aivis.kSitesNonAlly" in f


def test_a_report_of_another_build_is_not_overwritten(tmp_path, runs):
    """Round 2 C2: the .md is claimed by MD5 too."""
    (tmp_path / "thinker_sites_v5.6.md").write_text("- DLL: `thinker.dll`  MD5 `" + "1" * 32 + "`\n", encoding="utf-8")
    with pytest.raises(ValueError, match="reports another build"):
        R.claim(tmp_path, "5.6", runs["v5.6"].build["md5"])


@pytest.mark.parametrize("b", BUILDS)
def test_derived_values_inherit_from_a_checked_item(runs, b):
    """Round 2 d1-d10: a value with no check of its own must name the item it is read from, and that item (or the
    item IT is read from) carries a real second check."""
    items = {it.key: it for it in runs[b].items if it.ok}
    for it in items.values():
        k = it.key
        seen = set()
        while items[k].check.startswith("derived from "):
            seen.add(k)
            src = items[k].check[len("derived from "):].split(" ")[0]
            assert src in items, f"{it.key}: derived from {src}, which is not a found item"
            k = src
            assert k not in seen, f"{it.key}: a derivation cycle"
        assert items[k].check and not items[k].check.startswith("derived"), it.key


# ---- round 3 (2026-11-25): the audit's demonstrations, kept as regressions ------------------------------------------
_PAD8 = bytes.fromhex("2E 8D B4 26 00 00 00 00")          # an 8-byte `lea esi, cs:[esi]` alignment pad


def _jump_from_pad(raw: bytes, pad: int, to: int) -> bytes:
    return _poke(raw, pad, b"\xE9" + struct.pack("<i", to - (pad + 5)) + b"\x90\x90\x90", _PAD8)


def test_fails_when_a_path_skips_the_reveal(raw, truth):
    """Round 3 B1 (5.5): a jump from dead padding onto the reveal's resume `je`, around the stub."""
    r = truth["builds"]["v5.5"]["table"]["aivis.kRevealResume"]
    f = _failed(_mutated_run(_jump_from_pad(raw["v5.5"], 0xA7977, r), "v5.5", only="aivis.kRevealResume"))
    assert "aivis.kRevealResume" in f


def test_fails_when_a_path_enters_the_asked_path_after_the_stub(raw):
    """Round 3 B2: a jump into the ask path just after the replayed movzx and its store (GCC crossjumping)."""
    f = _failed(_mutated_run(_jump_from_pad(raw["v5.6"], 0xD9FB7, 0xD9FCD), "v5.6", only="aivis.kAskResume"))
    assert "aivis.kAskResume" in f


def test_fails_on_a_text_write_through_a_register(raw, truth):
    """Round 3 B3: `mov eax, [writer cell] ; call eax` in the pop painter: an unlisted write the cell count missed."""
    cell = truth["builds"]["v5.6"]["table"]["text.kPtrWriteRightL5"]
    m = _poke(raw["v5.6"], 0x14817, b"\xA1" + struct.pack("<I", 0x71300000 + cell) + b"\xFF\xD0\x90",
              bytes.fromhex("89 D9 FF 15 58 82 41 71"))
    m = _move_reloc(m, 0x1481B, 0x14818)
    f = _failed(_mutated_run(m, "v5.6", only="text.kSites"))
    assert "text.kSites" in f


def test_fails_on_a_text_write_to_the_engine_address(raw):
    """Round 3 B3: `mov eax, 0x5DD3B0 ; call eax` in the pop painter: a direct engine call, no cell at all."""
    m = _poke(raw["v5.6"], 0x14817, bytes.fromhex("B8 B0 D3 5D 00 FF D0 90"), bytes.fromhex("89 D9 FF 15 58 82 41 71"))
    f = _failed(_mutated_run(m, "v5.6", only="text.kSites"))
    assert "text.kSites" in f


def test_fails_when_a_stub_slot_is_overwritten_before_the_ask(raw):
    """Round 3 B4: a store on a path into the ask site now writes the MapWin-owner slot the stub pushes."""
    m = _poke(raw["v5.6"], 0xD9F99, bytes.fromhex("89 85 E4 FE FF FF"), bytes.fromhex("89 85 0C FF FF FF"))
    f = _failed(_mutated_run(m, "v5.6", only="aivis.StubPreAttackT"))
    assert "aivis.StubPreAttackT" in f


def test_fails_when_the_census_balances_by_coincidence(raw, images, truth):
    """Round 3 B5: mod_alien_move loses its zoc_veh call while order_veh gains one: the counts still add up, the
    caller set does not."""
    zv = truth["builds"]["v5.6"]["table"]["aivis.kModZocVeh"]
    m = _poke(raw["v5.6"], 0xE00CB, struct.pack("<i", 0x719B0 - (0xE00CA + 5)), struct.pack("<i", zv - (0xE00CA + 5)))
    m = _poke(m, 0xCBF0C, struct.pack("<i", zv - (0xCBF0B + 5)))
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kModZocVeh"))
    assert "aivis.kModZocVeh" in f


def test_cli_refuses_a_dll_and_source_of_different_releases(tmp_path, raw):
    """Round 3 B6: the 5.6 DLL with the 5.5 source writes nothing at all (no report under the wrong name)."""
    rc = R.main(["--dll", str(_dll("v5.6")), "--src", str(_src("v5.5")), "--out", str(tmp_path)])
    assert rc == 2 and list(tmp_path.iterdir()) == []


def test_release_lines_drop_debug_blocks():
    """Round 3 B5: a call inside `#ifdef BUILD_DEBUG` is not a release call site."""
    src = ["a();", "#ifdef BUILD_DEBUG", "b();", "#else", "c();", "#endif", "#if 0", "d();", "#endif", "e();"]
    assert R._release_lines(src) == ["a();", "c();", "e();"]


# ---- round 4 (2026-11-25) --------------------------------------------------------------------------------------------
def test_fails_when_the_rescuer_slot_is_overwritten_before_the_message(raw):
    """Round 4 LF1 (5.5): between the message's gate and its call, the veh_fc_id slot the stub pushes is zeroed."""
    m = _poke(raw["v5.5"], 0x811B2, bytes.fromhex("31 C9 89 8D 30 AB FF FF 90 90"),
              bytes.fromhex("31 C9 C7 44 24 0C FF FF FF FF"))
    f = _failed(_mutated_run(m, "v5.5", only="leaderfree.StubFreedThinker"))
    assert "leaderfree.StubFreedThinker" in f


def test_fails_when_an_airdrop_caller_leaves_its_entry(raw, images, truth):
    """Round 4 AD1: one of action_airdrop's two E8 callers now goes elsewhere: the source census (2) catches it."""
    ad = truth["builds"]["v5.6"]["table"]["aivis.kThinkerAirdrop"]
    m = _redirect_one_caller(raw["v5.6"], images["v5.6"], ad, truth["builds"]["v5.6"]["table"]["aivis.kThinkerVehSkip"])
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kThinkerAirdrop"))
    assert "aivis.kThinkerAirdrop" in f


def test_case_labels_take_their_switch_as_predecessor(images):
    """A switch case label is reached from its table's jmp, not from 'somewhere unknown'."""
    im = images["v5.5"]
    lab, srcs = next(iter(im.case_src.items()))
    assert im.preds(lab) is not None and set(srcs) <= set(im.preds(lab))


# ---- round 5 (2026-11-25) --------------------------------------------------------------------------------------------
def test_fails_when_a_wrapped_helper_takes_a_register_argument(raw):
    """Round 5 X5: stack_search reads x from edx at entry (a GCC-local regparm function): the cdecl wrapper would read
    garbage, so the run must fail."""
    m = _poke(raw["v5.6"], 0x8262C, bytes.fromhex("89 D5 90 90"), bytes.fromhex("8B 6C 24 30"))   # mov ebp, edx
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kSitesStackSearch"))
    assert "aivis.kSitesStackSearch" in f and "register argument" in f["aivis.kSitesStackSearch"]


def test_fails_on_another_text_writer_in_a_painter(raw):
    """Round 5 X3: a call in the pop painter now goes through the Buffer_write_right_l_3 cell: an unlisted line."""
    m = _poke(raw["v5.6"], 0x1481B, struct.pack("<I", 0x71300000 + 0x118220), struct.pack("<I", 0x71418258))
    f = _failed(_mutated_run(m, "v5.6", only="text.kSites"))
    assert "text.kSites" in f


def test_fails_when_the_nerve_block_writes_a_frame_slot(raw):
    """Round 5 X6: a store to [ebp-0xd8] inside the gated block: the duel path skips it, so the slot goes stale."""
    m = _poke(raw["v5.6"], 0xDBEB0, bytes.fromhex("89 85 28 FF FF FF"), bytes.fromhex("8B 85 28 FF FF FF"))
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kNerveJoin"))
    assert "aivis.kNerveJoin" in f


def test_fails_when_the_bombard_parameter_slot_is_modified(raw):
    """Round 5 X4: `inc dword [esp+0x60]` in action_destroy: the slot the bombard stub reads is no longer veh_id."""
    m = _poke(raw["v5.6"], 0xD3534, bytes.fromhex("FF 44 24 60"), bytes.fromhex("8B 44 24 60"))
    f = _failed(_mutated_run(m, "v5.6", only="aivis.StubBombardStackCheckT"))
    assert "aivis.StubBombardStackCheckT" in f


def test_cli_refusal_leaves_a_consistent_output(tmp_path, raw, images):
    """Round 5 X1: an unpinned DLL run with --rulings writes json + md; the same DLL without --rulings is refused
    BEFORE the output is touched (no json-less 'OK' report)."""
    m = _poke(raw["v5.6"], images["v5.6"].text_lo + 0x10, b"\xcc")
    dll = tmp_path / "dll" / "thinker.dll"
    dll.parent.mkdir()
    dll.write_bytes(m)
    out = tmp_path / "out"
    assert R.main(["--dll", str(dll), "--src", str(_src("v5.6")), "--rulings", "v5.6", "--out", str(out)]) == 0
    before = sorted(p.name for p in out.iterdir())
    assert R.main(["--dll", str(dll), "--src", str(_src("v5.6")), "--out", str(out)]) == 2
    assert sorted(p.name for p in out.iterdir()) == before == ["thinker_sites_v5.6.json", "thinker_sites_v5.6.md"]


# ---- round 6 (2026-11-25) --------------------------------------------------------------------------------------------
def test_fails_when_a_wrapped_helper_gains_a_parameter(raw):
    """Round 6 #1: non_ally_in_tile reads a 4th stack parameter; the 3-argument wrapper would pass garbage."""
    m = _poke(raw["v5.6"], 0x83D82, bytes.fromhex("8B 6C 24 5C"), bytes.fromhex("8B 6C 24 58"))
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kSitesNonAlly"))
    assert "aivis.kSitesNonAlly" in f and "parameters" in f["aivis.kSitesNonAlly"]


def test_fails_when_a_detoured_port_gains_a_parameter(raw):
    """Round 6 #1: zoc_veh reads a 4th stack parameter; the 3-argument FZoc hook would pass garbage."""
    m = _poke(raw["v5.6"], 0x9EA93, bytes.fromhex("39 4C 24 4C"), bytes.fromhex("39 4C 24 48"))
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kModZocVeh"))
    assert "aivis.kModZocVeh" in f


def test_out_of_line_code_belongs_to_its_function(raw):
    """Round 6 #3: action_destroy's veh_id slot is overwritten in an OUT-OF-LINE block (a .cold part) on a path
    into the bombard scan; the frame check must see it."""
    pad = 0x1B0D
    code = bytes.fromhex("89 5C 24 60") + b"\xE9" + struct.pack("<i", 0xD3A60 - (pad + 4 + 5))
    m = _poke(raw["v5.6"], pad, code + b"\x90" * (8 - len(code) % 8 if len(code) % 8 else 0), _PAD8 * 2)
    m = _poke(m, 0xD38F2, struct.pack("<i", pad - (0xD38F0 + 6)), bytes.fromhex("6A 01 00 00"))
    f = _failed(_mutated_run(m, "v5.6", only="aivis.StubBombardStackCheckT"))
    assert "aivis.StubBombardStackCheckT" in f


def test_claim_refuses_a_report_it_cannot_attribute(tmp_path, runs):
    """Round 6 #5: a report-named file with no MD5 line is not this build's to delete."""
    (tmp_path / "thinker_sites_v5.6.md").write_text("my notes\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no MD5 line"):
        R.claim(tmp_path, "5.6", runs["v5.6"].build["md5"])
    assert (tmp_path / "thinker_sites_v5.6.md").exists()


# ---- round 7 (2026-11-25) --------------------------------------------------------------------------------------------
def test_fails_when_an_order_veh_caller_leaves_its_entry(raw, images, truth):
    """Round 7 B1: action_go_to's call no longer reaches order_veh's entry (a .part split): the caller-FUNCTION census
    (source 3 functions, which survives GCC merging calls inside one) no longer matches."""
    ov = truth["builds"]["v5.6"]["table"]["aivis.kOrderVeh"]
    site = 0xD2763
    assert images["v5.6"].call_target(site) == ov
    m = _poke(raw["v5.6"], site + 1, struct.pack("<i", 0x5B40 - (site + 5)))
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kOrderVeh"))
    assert "aivis.kOrderVeh" in f


def test_fails_when_a_painter_draws_through_a_helper(raw, images):
    """Round 7 B2: the pop painter now calls a Thinker function that writes text itself: a line one call away."""
    site = 0x14870
    assert images["v5.6"].insn_at(site).mnem == "call"
    m = _poke(raw["v5.6"], site + 1, struct.pack("<i", 0x6D5E0 - (site + 5)))
    f = _failed(_mutated_run(m, "v5.6", only="text.kSites"))
    assert "text.kSites" in f


def test_release_lines_keep_unknown_conditionals_whole():
    src = ["#ifdef __GNUC__", "a();", "#else", "b();", "#endif"]
    assert R._release_lines(src) == ["a();", "b();"]


# ---- round 8 (2026-11-25) --------------------------------------------------------------------------------------------
def test_fails_when_a_painter_tail_jumps_to_a_drawing_helper(raw):
    """Round 8 E2: a sibcall (`jmp`) from the pop painter to a Thinker function that writes text."""
    m = _poke(raw["v5.6"], 0x14870, b"\xE9" + struct.pack("<i", 0x6D5E0 - (0x14870 + 5)), bytes.fromhex("E8 CB 12 FF FF"))
    f = _failed(_mutated_run(m, "v5.6", only="text.kSites"))
    assert "text.kSites" in f


def test_fails_when_text_is_drawn_two_calls_away(raw):
    """Round 8 E6: the pop painter calls a helper, which calls a function that writes text."""
    m = _poke(raw["v5.6"], 0x100B, struct.pack("<i", 0x6D5E0 - (0x100A + 5)))
    m = _poke(m, 0x14871, struct.pack("<i", 0x1000 - (0x14870 + 5)), bytes.fromhex("CB 12 FF FF"))
    f = _failed(_mutated_run(m, "v5.6", only="text.kSites"))
    assert "text.kSites" in f


def test_fails_when_a_painter_wraps_text(raw):
    """Round 8 E7: the pop painter calls Buffer_wrap (another engine text writer, from engine.cpp) through its cell."""
    m = _poke(raw["v5.6"], 0x1489E, struct.pack("<I", 0x71300000 + 0x11821C), struct.pack("<I", 0x71418258))
    f = _failed(_mutated_run(m, "v5.6", only="text.kSites"))
    assert "text.kSites" in f


# ---- round 9 (2026-11-25): minors --------------------------------------------------------------------------------------
def test_debug_calls_are_not_call_sites():
    t = 'a(); debug("%d", zoc_any(x, y, f)); debugw("%d\n", g(h(1)));'
    assert R._strip_debug_calls(t) == 'a(); debug(); debugw();'


def test_release_lines_ifndef_build_debug():
    assert R._release_lines(["#ifndef BUILD_DEBUG", "a();", "#else", "b();", "#endif"]) == ["a();"]
    assert R._release_lines(["#if defined(BUILD_DEBUG) || defined(BUILD_REL)", "a();", "#endif"]) == ["a();"]


def test_claim_touches_nothing_when_it_refuses(tmp_path, runs):
    """Round 9 E7: this build's table plus another build's report: refused, and the table is still there."""
    md5 = runs["v5.6"].build["md5"]
    (tmp_path / "thinker_sites_v5.6.json").write_text(json.dumps({"build": {"md5": md5}}), encoding="utf-8")
    (tmp_path / "thinker_sites_v5.6.md").write_text("MD5 `" + "2" * 32 + "`\n", encoding="utf-8")
    with pytest.raises(ValueError):
        R.claim(tmp_path, "5.6", md5)
    assert (tmp_path / "thinker_sites_v5.6.json").exists()


def test_a_clone_with_other_padding_is_still_a_twin(raw, images, truth):
    """Round 9 E5: allow_combat's code up to its last ret, copied elsewhere with different alignment padding."""
    im, ac = images["v5.6"], truth["builds"]["v5.6"]["table"]["aivis.kAllowCombat"]
    last_ret = max(x.addr + x.size for x in im.func_insns(ac) if x.mnem == "ret")
    body = im.img[ac:last_ret]
    m = _poke(raw["v5.6"], 0x2AE0, body + _PAD8)
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kSitesAllowCombat"))
    assert "aivis.kSitesAllowCombat" in f and "twin" in f["aivis.kSitesAllowCombat"]


# ---- wiring round 1 (2026-11-28): the netsync recipes' audit, kept as regressions ---------------------------------
def _edited_src(tmp_path: Path, b: str, name: str, edit) -> Path:
    """A copy of build b's release source (3.5 MB) with `name` passed through edit(text) -> text."""
    import shutil
    d = tmp_path / "src"
    shutil.copytree(_src(b), d)
    f = d / name
    t = f.read_text(encoding="utf-8", errors="replace")
    t2 = edit(t)
    assert t2 != t, "the edit changed nothing"
    f.write_text(t2, encoding="utf-8")
    return d


def test_w1_the_reveal_cl_is_the_one_reaching_the_store(raw):
    """W1-1: ecx reused for the combat_type test between the shl and the store (cmp [ebp-0xD4],1 -> mov ecx,[..] ;
    dec ecx): the stub would log another register as the defender. cl is checked where the stub reads it."""
    m = _poke(raw["v5.6"], 0xDA69C, bytes.fromhex("8B8D2CFFFFFF49"), bytes.fromhex("83BD2CFFFFFF01"))
    f = _failed(_mutated_run(m, "v5.6", only="at.netRevealStore"))
    assert "at.netRevealStore" in f and "reaching the store" in f["at.netRevealStore"]


def test_w1_resynch_calls_are_the_switchs_only(raw, images, truth, tmp_path):
    """W1-2: a routine NetDaemon_synch call in net_upkeep before its switch (source and binary alike): the table keeps
    the switch's 12 calls, not 13 (uimod reads a synch returning in [first + 6, last + 6] as a resynch)."""
    im = images["v5.6"]
    m = _poke(raw["v5.6"], 0x66976, b"\xFF\x15" + struct.pack("<I", im.base + 0x116584), bytes.fromhex("FF15048E4171"))
    src = _edited_src(tmp_path, "v5.6", "gameturn.cpp", lambda t: t.replace(
        "    NetState->dword_93E8D8 = -1;\n    ++(*NetUpkeepCount);\n    synch_flag = 0;",
        "    NetState->dword_93E8D8 = -1;\n    ++(*NetUpkeepCount);\n    NetDaemon_synch(NetState, 1, 0, 0, 0, 0, 1u, 0x2101);\n"
        "    synch_flag = 0;", 1))
    run = _mutated_run(m, "v5.6", src)
    assert run.ok, _failed(run)
    assert run.table["aivis.kNetResynchCalls"] == truth["builds"]["v5.6"]["table"]["aivis.kNetResynchCalls"]


def test_w1_a_respelled_reveal_is_still_the_reveal(raw, runs, tmp_path):
    """W1-3: the source spells the reveal another way; the binary still has it. It is never Absent: since round 2
    the source census counts any assignment to a visibility, so the same site resolves (Absent needs both sides
    to have none)."""
    src = _edited_src(tmp_path, "v5.6", "veh_combat.cpp", lambda t: t.replace(
        "veh_atk->visibility |= (1 << faction_id_def);", "Vehs[veh_id_atk].visibility |= (1 << faction_id_def);"))
    run = _mutated_run(raw["v5.6"], "v5.6", src)
    assert run.ok and run.table == runs["v5.6"].table


def test_w1_an_extern_c_block_keeps_its_functions(raw, runs, tmp_path):
    """W1-3: mod_battle_fight_2 inside `extern "C" { }`: its body is still its own (the walk treats the block as a
    shell), so nothing changes."""
    def edit(t):
        i = t.index("int __cdecl mod_battle_fight_2(")
        j = t.index("\n}\n", i) + 3
        return t[:i] + 'extern "C" {\n' + t[i:j] + '} // extern "C"\n' + t[j:]
    src = _edited_src(tmp_path, "v5.6", "veh_combat.cpp", edit)
    run = _mutated_run(raw["v5.6"], "v5.6", src)
    assert run.ok and run.table == runs["v5.6"].table


def test_w1_a_renamed_net_upkeep_with_reworded_log_fails(raw, images, tmp_path):
    """W1-4: the function renamed and its log text reworded: 12 cell calls in one function remain, so net_upkeep is
    not Absent -- it fails."""
    st = images["v5.6"].strings_equal(b"Failed GAME checksum - resynch")[0]
    m = _poke(raw["v5.6"], st, b"Failed GAME checksum, resynch!", b"Failed GAME checksum - resynch")
    src = _edited_src(tmp_path, "v5.6", "gameturn.cpp", lambda t: t.replace("void __cdecl net_upkeep() {",
                                                                            "void __cdecl net_upkeep_turn() {"))
    f = _failed(_mutated_run(m, "v5.6", src))
    assert "fn.net_upkeep" in f and "aivis.kNetResynchCalls" in f


def test_w1_a_caller_function_bypassing_an_entry_fails(raw, images):
    """W1-5: one caller function of faction_upkeep stops reaching it while net_upkeep gains a second call (the E8
    count balances): the caller-FUNCTION census fails."""
    im = images["v5.6"]
    def retarget(r, site, to):
        return _poke(r, site + 1, struct.pack("<i", to - (site + 5)))
    m = retarget(raw["v5.6"], 0x65D62, im.call_target(0x65676))
    m = retarget(m, 0x6692C, 0x651F0)
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kThinkerFactionUpkeep"))
    assert "aivis.kThinkerFactionUpkeep" in f and "source function(s)" in f["aivis.kThinkerFactionUpkeep"]


def test_w1_an_aligned_frame_reading_past_its_parameters_fails(raw):
    """W1-6: mod_battle_fight_2 (realigned frame, parameters through ecx) reads an 8th parameter."""
    m = _poke(raw["v5.6"], 0xD99CE, bytes.fromhex("8B491C"), bytes.fromhex("8B4918"))
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kModBattleFight2"))
    assert "aivis.kModBattleFight2" in f and "[ecx+0x1C]" in f["aivis.kModBattleFight2"]


def test_w1_detour_lengths_stay_within_uimods_buffers():
    assert R._pick([5, 6, 9], "x") == 6 and R._pick([5, 17, 9], "x") == 9
    with pytest.raises(R.Fail):
        R._pick([5, 17, 20], "x")


# ---- wiring round 2 (2026-11-28) --------------------------------------------------------------------------------
def test_w2_a_second_visibility_write_fails(raw):
    """W2-F1: another write of a VEH+0x27 byte in mod_battle_fight_2 (an `or [ecx+0x27], al`): a reveal the stub
    would not see. The matched store must be the only one."""
    m = _poke(raw["v5.6"], 0xDDD46, bytes.fromhex("08412790"), bytes.fromhex("0fb67927"))
    f = _failed(_mutated_run(m, "v5.6", only="at.netRevealStore"))
    assert "at.netRevealStore" in f and "only write" in f["at.netRevealStore"]


def test_w2_an_or_form_reveal_with_respelled_source_fails_not_absent(raw, tmp_path):
    """W2-F2: the store as `or [esi+0x27], al` (5.5's form) and the source line spelled through Vehs[]: the reveal
    exists, so it fails instead of going Absent."""
    m = _poke(raw["v5.6"], 0xDA6A9, bytes.fromhex("084627"), bytes.fromhex("884627"))
    src = _edited_src(tmp_path, "v5.6", "veh_combat.cpp", lambda t: t.replace(
        "veh_atk->visibility |= (1 << faction_id_def);", "Vehs[veh_id_atk].visibility |= (1 << faction_id_def);"))
    f = _failed(_mutated_run(m, "v5.6", src))
    assert "at.netRevealStore" in f and "aivis.kNetRevealSite" in f


def test_w2_net_upkeep_through_a_helper_fails_not_absent(raw, images, truth, tmp_path):
    """W2-F3: the resynch calls go through one helper and the log text is reworded; the source still defines
    net_upkeep, so it is not Absent."""
    calls = truth["builds"]["v5.6"]["table"]["aivis.kNetResynchCalls"]
    m = raw["v5.6"]
    for s in calls[:-1]:
        m = _poke(m, s, b"\xE8" + struct.pack("<i", calls[-1] - (s + 5)) + b"\x90")
    st = images["v5.6"].strings_equal(b"Failed GAME checksum - resynch")[0]
    m = _poke(m, st, b"Failed GAME checksum, resynch!", b"Failed GAME checksum - resynch")

    def edit(t):
        i = t.index("void __cdecl net_upkeep() {")
        j = t.index("\nvoid __cdecl mash_planes()", i)
        body = t[i:j].replace("NetDaemon_synch(NetState,", "net_resynch(NetState,").replace(
            "Failed GAME checksum - resynch", "Failed GAME checksum, resynch!")
        helper = ("static void net_resynch(AlphaNet* s, int16_t a, int id, int a4, int a5, char* a6, int d, int16_t a8) {\n"
                  "    NetDaemon_synch(s, a, id, a4, a5, a6, d, a8);\n}\n\n")
        return t[:i] + helper + body + t[j:]
    f = _failed(_mutated_run(m, "v5.6", _edited_src(tmp_path, "v5.6", "gameturn.cpp", edit)))
    assert "fn.net_upkeep" in f and "aivis.kNetResynchCalls" in f


def test_w2_a_jbe_bounds_check_still_finds_the_switch(raw, truth):
    """W2-F5 (a false failure): `jbe table_jmp ; jmp default` instead of `ja default ; jmp [table]`."""
    tbl = raw["v5.6"]
    im = TI.load_bytes(tbl, _dll("v5.6"))
    assert im.insn_at(0x66FFF).mnem == "jmp" and im.insn_at(0x66FF9).ops == "0x674d1"
    old = im.bytes_at(0x66FF9, 0x67010 - 0x66FF9)
    tab = old[0x66FFF - 0x66FF9 + 3:0x66FFF - 0x66FF9 + 7]
    new = (b"\x0F\x86" + struct.pack("<i", 0x67006 - (0x66FF9 + 6)) +          # jbe Ltab
           b"\xE9" + struct.pack("<i", 0x674D1 - (0x66FFF + 5)) + b"\x90\x90" +  # jmp default
           b"\xFF\x24\x9D" + tab + b"\x90\x90\x90")                            # Ltab: jmp [ebx*4 + table]
    m = _poke(tbl, 0x66FF9, new)
    run = _mutated_run(m, "v5.6")
    assert run.ok, _failed(run)
    assert run.table["aivis.kNetResynchCalls"] == truth["builds"]["v5.6"]["table"]["aivis.kNetResynchCalls"]


def test_w2_a_realigned_frames_outgoing_argument_is_not_a_parameter_read(raw, images):
    """W2-F7 (a false failure): mod_battle_fight_2 storing a call's argument at [esp+0x20]."""
    im = images["v5.6"]
    c = R.Ctx(im, _src("v5.6"))
    xs = [x for x in c.body(0xD9990) if x.mnem == "mov" and re.match(r"dword ptr \[esp \+ 0x1[0-9a-f]\], ", x.ops)]
    b = bytearray(im.bytes_at(xs[-1].addr, xs[-1].size))
    assert b[2] == 0x24 and 0x10 <= b[3] < 0x20
    b[3] = 0x20
    run = _mutated_run(_poke(raw["v5.6"], xs[-1].addr, bytes(b)), "v5.6")
    assert run.ok, _failed(run)


def test_w2_file_scope_blocks_belong_to_no_function(tmp_path):
    """W2-F6: a struct with an inline method, an enum and an initializer after a function are not its body."""
    (tmp_path / "a.cpp").write_text(
        "void __cdecl net_upkeep() {\n    NetDaemon_synch(1);\n}\n"
        "struct Synch { void go() { NetDaemon_synch(2); } };\n"
        "enum E { A, B };\nint xs[] = { 1, 2 };\n"
        'extern "C" {\nvoid __cdecl other() { NetDaemon_synch(3); }\n}\n', encoding="utf-8")
    c = R.Ctx(None, tmp_path)
    assert c.source_calls_in("net_upkeep", "NetDaemon_synch") == 1
    assert c.source_calls_in("other", "NetDaemon_synch") == 1


# ---- wiring round 3 (2026-11-28) --------------------------------------------------------------------------------
@pytest.mark.parametrize("new", ["084C1027", "0F114120"])   # or byte [eax+edx+0x27], cl ; movups [ecx+0x20], xmm0
def test_w3_an_indexed_or_wide_visibility_write_fails(raw, new):
    """W3-F1: a second write covering VEH+0x27 through an index register or 16 bytes wide."""
    m = _poke(raw["v5.6"], 0xDDD46, bytes.fromhex(new), bytes.fromhex("0fb67927"))
    f = _failed(_mutated_run(m, "v5.6", only="at.netRevealStore"))
    assert "at.netRevealStore" in f and "only write" in f["at.netRevealStore"]


def _externc_control_turn(t: str) -> str:
    i, j = t.index("void __cdecl control_turn() {"), t.index("\nvoid __cdecl mash_planes()")
    return t[:i] + 'extern "C" {\n' + t[i:j] + "}\n" + t[j:]


def test_w3_an_extern_c_block_is_no_false_failure(raw, runs, tmp_path):
    """W3-F2: control_turn inside `extern "C" { }`: the caller-function census sees it (one source walker)."""
    run = _mutated_run(raw["v5.6"], "v5.6", _edited_src(tmp_path, "v5.6", "gameturn.cpp", _externc_control_turn))
    assert run.ok and run.table == runs["v5.6"].table, _failed(run)


def test_w3_a_bypassing_caller_inside_extern_c_fails(raw, images, tmp_path):
    """W3-F2: control_turn (inside extern "C") stops reaching both entries while net_upkeep gains duplicates."""
    im = images["v5.6"]

    def retarget(r, site, to):
        return _poke(r, site + 1, struct.pack("<i", to - (site + 5)))
    m = retarget(raw["v5.6"], 0x65D62, im.call_target(0x65676))
    m = retarget(m, 0x6692C, 0x651F0)
    m = retarget(m, 0x661DB, im.call_target(0x65676))
    m = retarget(m, 0x66A3C, 0xE1430)
    f = _failed(_mutated_run(m, "v5.6", _edited_src(tmp_path, "v5.6", "gameturn.cpp", _externc_control_turn)))
    assert "aivis.kThinkerFactionUpkeep" in f or "aivis.kThinkerEnemyTurn" in f


def test_w3_a_relocated_byte_in_a_witness_fails(raw):
    """W3-F3: a global load scheduled inside the old-visibility witness: its pointer is rebased in game."""
    m = _poke(raw["v5.6"], 0xDA5E0, b"\x8B\x0D" + struct.pack("<I", 0x7141992C) + b"\x90", bytes.fromhex("80BDABFEFFFF00"))
    m = _move_reloc(m, 0xDA022, 0xDA5E2)
    f = _failed(_mutated_run(m, "v5.6", only="w.netRevealOldVis"))
    assert "w.netRevealOldVis" in f and "relocated" in f["w.netRevealOldVis"]


def test_w3_a_relocated_operand_in_the_replayed_bytes_fails(raw):
    """W3-F3: the replayed instruction stores a relocated immediate: the stub's asm would hard-code an address."""
    m = _poke(raw["v5.6"], 0xDA69C, b"\x90" * 3 + bytes.fromhex("C785A0FEFFFF") + struct.pack("<I", 0x7141992C),
              bytes.fromhex("83BD2CFFFFFF01") + bytes.fromhex("8995A0FEFFFF"))
    m = _move_reloc(m, 0xDA022, 0xDA6A5)
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kNetRevealSite"))
    assert "aivis.kNetRevealSite" in f and "relocated" in f["aivis.kNetRevealSite"]


def test_w3_a_parameter_read_through_the_saved_frame_pointer_fails(raw):
    """W3-F4: mod_battle_fight_2 reads an 8th parameter through its saved (DRAP) pointer slot."""
    m = _poke(raw["v5.6"], 0xD9DF3, bytes.fromhex("8B45F08B401C"), bytes.fromhex("8B8514FFFFFF"))
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kModBattleFight2"))
    assert "aivis.kModBattleFight2" in f


# ---- wiring round 4 (2026-11-28) --------------------------------------------------------------------------------
def test_w4_a_replayed_load_of_the_stores_pointer_fails(raw):
    """W4 major: `mov edi, [ebp-0xBC] ; mov [edi+0x27], al` at the site: the stub would read the store's unit pointer
    before the first replayed instruction sets it. The registers checked are the matched store's, not a fixed set."""
    m = _poke(raw["v5.6"], 0xDA6A3, bytes.fromhex("8BBD44FFFFFF884727"), bytes.fromhex("8995A0FEFFFF884627"))
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kNetRevealSite"))
    assert "aivis.kNetRevealSite" in f and "edi" in f["aivis.kNetRevealSite"]


def test_w4_a_faction_load_moved_out_of_line_fails(raw):
    """W4-2: the defending faction's load moved elsewhere (jmp out and back): the store witness would shrink to its
    first instruction. It must be one straight run to the store."""
    cave, cl, back = 0xDB98D, 0xDA686, 0xDA68D
    code = bytes.fromhex("0FB68D30FFFFFF") + b"\xE9" + struct.pack("<i", back - (cave + 12)) + b"\x90" * 7
    m = _poke(raw["v5.6"], cave, code)
    m = _poke(m, cl, b"\xE9" + struct.pack("<i", cave - (cl + 5)) + b"\x90\x90", bytes.fromhex("0FB68D30FFFFFF"))
    f = _failed(_mutated_run(m, "v5.6", only="w.netRevealStore"))
    assert "w.netRevealStore" in f


def test_w4_a_reveal_moved_into_a_helper_fails_not_absent(raw, tmp_path):
    """W4-3: the reveal moved into a helper (binary: a call to it; source: reveal_attacker(..)): never Absent."""
    cave, site = 0xF0F10, 0xDA6A3
    m = _poke(raw["v5.6"], cave, bytes.fromhex("8995A0FEFFFF884627C3") + b"\x90" * 9)
    m = _poke(m, site, b"\xE8" + struct.pack("<i", cave - (site + 5)) + b"\x90" * 4, bytes.fromhex("8995A0FEFFFF884627"))

    def ed(t):
        t = t.replace("veh_atk->visibility |= (1 << faction_id_def);", "reveal_attacker(veh_atk, faction_id_def);")
        i = t.index("int __cdecl mod_battle_fight_2(")
        return t[:i] + "static void reveal_attacker(VEH* v, int f) {\n    v->visibility |= (1 << f);\n}\n\n" + t[i:]
    run = _mutated_run(m, "v5.6", _edited_src(tmp_path, "v5.6", "veh_combat.cpp", ed))
    assert not run.ok and "at.netRevealStore" in _failed(run)


# ---- wiring round 5 (2026-11-28) --------------------------------------------------------------------------------
@pytest.mark.parametrize("old,new", [
    ("0FB6792789FA83FF01", "8D79270807" + "90" * 4),   # lea edi, [ecx+0x27] ; or byte [edi], al
    ("0FB67927", "0841F390"),                           # or byte [ecx-0xD], al: +0x27 of the unit before (0x34 apart)
])
def test_w5_a_visibility_write_through_a_field_pointer_or_the_next_unit_fails(raw, old, new):
    m = _poke(raw["v5.6"], 0xDDD46, bytes.fromhex(new), bytes.fromhex(old))
    f = _failed(_mutated_run(m, "v5.6", only="at.netRevealStore"))
    assert "at.netRevealStore" in f and "only write" in f["at.netRevealStore"]


def test_w5_a_new_function_writing_a_visibility_fails(raw, tmp_path):
    """W5-F2: mod_battle_fight_2 calls a new helper that writes a visibility (a stack reveal): review, not pass."""
    def ed(t):
        t = t.replace("veh_atk->visibility |= (1 << faction_id_def);",
                      "veh_atk->visibility |= (1 << faction_id_def);\n    reveal_stack(veh_id_atk, faction_id_def);")
        i = t.index("int __cdecl mod_battle_fight_2(")
        return t[:i] + "static void reveal_stack(int v, int f) {\n    Vehs[v].visibility |= (1 << f);\n}\n\n" + t[i:]
    f = _failed(_mutated_run(raw["v5.6"], "v5.6", _edited_src(tmp_path, "v5.6", "veh_combat.cpp", ed), only="at.netRevealStore"))
    assert "at.netRevealStore" in f and "known one" in f["at.netRevealStore"]


def test_w5_a_comment_marker_inside_a_string_is_not_a_comment():
    """W5-F3: `//` inside a string literal swallowed the rest of the line, then the string ran to the next quote."""
    t = 'void f() {\n    log_say("see https://github.com/x", 1);\n    faction_upkeep(1);\n}\n// "\nint g = 1\'000;\n'
    got = R._strip_cpp(t)
    assert "faction_upkeep(1);" in got and 'log_say("", 1);' in got and "1'000" in got and "//" not in got


def test_w5_an_8th_parameter_read_after_a_branch_fails(raw):
    """W5-F5: the saved-pointer reload, a branch, then a read of [eax+0x1C]."""
    m = _poke(raw["v5.6"], 0xD9DF3, bytes.fromhex("8B45F0909090"), bytes.fromhex("8B8514FFFFFF"))
    m = _poke(m, 0xD9DFD, bytes.fromhex("8B781C909090"), bytes.fromhex("8BBD18FFFFFF"))
    assert "aivis.kModBattleFight2" in _failed(_mutated_run(m, "v5.6", only="aivis.kModBattleFight2"))


def test_w5_an_entry_calling_through_ecx_is_not_cdecl(raw):
    """W5-F6: `call dword ptr [ecx+4]` before ecx is written reads a register argument."""
    m = _poke(raw["v5.6"], 0x651FB, bytes.fromhex("FF5104"), bytes.fromhex("891C24"))
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kThinkerFactionUpkeep"))
    assert "aivis.kThinkerFactionUpkeep" in f and "register argument" in f["aivis.kThinkerFactionUpkeep"]


# ---- wiring round 6 (2026-11-28) --------------------------------------------------------------------------------
def test_w6_a_cmov_is_no_full_write(raw):
    """W6-F1: `cmove esi, edi` after the nerve join keeps esi (written inside the skipped block) when ZF=0."""
    m = _poke(raw["v5.6"], 0xDBEDF, bytes.fromhex("89B5C8FEFFFF"), bytes.fromhex("8985C8FEFFFF"))
    m = _poke(m, 0xDBEDC, bytes.fromhex("0F44F7"), bytes.fromhex("0F44C7"))
    assert "aivis.kNerveJoin" in _failed(_mutated_run(m, "v5.6", only="aivis.kNerveJoin"))


def test_w6_a_call_after_a_label_is_counted(raw, images, tmp_path):
    """W6-F2: a `label:` line before a call made the census take the call for a definition, hiding a bypass."""
    im = images["v5.6"]
    site, to = 0xE0D8F, im.call_target(0x65676)
    m = _poke(raw["v5.6"], site + 1, struct.pack("<i", to - (site + 5)))
    old = "                    action_destroy(veh_id, 0, -1, -1);\n                    return 0;"
    src = _edited_src(tmp_path, "v5.6", "veh_turn.cpp", lambda t: t.replace(old, "                destroy_now:\n" + old, 1))
    assert "fn.action_destroy_entry" in _failed(_mutated_run(m, "v5.6", src, only="fn.action_destroy_entry"))


@pytest.mark.parametrize("new", ["83C1270801" + "90" * 4,       # add ecx, 0x27 ; or [ecx], al
                                 "89CF83C72708079090",          # mov edi, ecx ; add edi, 0x27 ; or [edi], al
                                 "8D7C0127080790" + "9090",     # lea edi, [ecx+eax+0x27] ; or [edi], al
                                 "08904F289500909090"])         # or [eax+0x95284F], dl: Vehs[i].visibility, absolute
def test_w6_a_visibility_write_through_add_or_an_absolute_array_fails(raw, new):
    m = _poke(raw["v5.6"], 0xDDD46, bytes.fromhex(new), bytes.fromhex("0FB6792789FA83FF01"))
    f = _failed(_mutated_run(m, "v5.6", only="at.netRevealStore"))
    assert "at.netRevealStore" in f and "only write" in f["at.netRevealStore"]


def test_w6_the_sync_group_is_never_absent_on_its_builds(runs):
    """W6-F5: from 5.6 on (GROUP_SINCE) nothing of the netsync group may go Absent: what is not found fails."""
    for it in runs["v5.6"].items:
        if it.group == "aivis.netsync":
            assert it.value is not None or not it.ok, it.key


# ---- 5.6.2 (2026-12-20): Thinker's own Path_move / Path_sensors are new callers of its ZOC ports ------------------
# 5.6.2 rewrote path.cpp: its Path_sensors calls zoc_veh, and its Path_move calls zoc_move twice, both inlined by GCC
# (so each is an E8 call of zoc_sea that the source does not spell as one). The two recipes key their expectation on
# what the build installs and what its source says; nothing is loosened for the older builds (their reports above are
# compared byte for byte). 5.6.2 is the pin since 2026-12-20 (it was resolved with 5.6.1's rulings before that): the
# tests below read the session's own index and run of it, and a mutated copy (another MD5) names the pin's rulings.
# Its values here were read from the disassembly. Cost: one re-index per mutation below.
NEXT = "v5.6.2"


@pytest.fixture(scope="session")
def raw562(raw) -> bytes:
    return raw[NEXT]


def _src562() -> Path:
    return _src(NEXT)


@pytest.fixture(scope="session")
def image562(images) -> TI.Image:
    return images[NEXT]


@pytest.fixture(scope="session")
def run562(runs) -> R.Run:
    return runs[NEXT]


def _mutated562(raw: bytes, src: Path | None = None, only: str | None = None) -> dict[str, str]:
    return _failed(R.resolve(_dll(NEXT), src or _src562(), rulings=NEXT, im=TI.load_bytes(raw, _dll(NEXT)),
                             groups=_groups_of(only)))


def test_5_6_2_zoc_ports_resolve_through_thinkers_own_path_ports(run562, image562, runs):
    got = {it.key: it for it in run562.items}
    bad = [f"{it.key}: {it.why}" for it in run562.items if not it.ok and not it.stood_down]
    assert run562.ok and not bad, bad
    assert [got[k].value for k in ("aivis.kModZocAny", "aivis.kModZocVeh", "aivis.kModZocSea", "aivis.kModZocMove")] == \
        [0xA3B10, 0xA3BB0, 0xA41A0, 0xA48B0]
    pm, ps = image562.installs[0x4CB36C], image562.installs[0x4EC9F5]
    assert (pm, ps) == (0xA42D0, 0xA3C50)
    # zoc_veh: the caller set is exact, and names the new caller
    assert "whose only callers are order_veh, mod_alien_move and Thinker's own Path_sensors" in got["aivis.kModZocVeh"].anchor
    assert {image562.func_of(s)[0] for s in image562.callers(0xA3BB0)} == \
        {got["fn.order_veh"].value, got["fn.mod_alien_move"].value, ps}
    # zoc_sea: 2 source calls + the two zoc_move bodies inlined into Path_move, every one an E8 call of its entry
    chk = got["aivis.kModZocSea"].check
    assert "2 call(s) of zoc_sea/mod_zoc_sea outside asserts plus 2 zoc_move bodies inlined into Thinker's own " \
           "Path_move, each an E8 call of zoc_sea's entry (at +0xA47D7, +0xA47FB), 4 E8 call(s) in the binary" in chk
    assert "7 call(s) in the release source outside asserts, 5 E8 call(s) in the binary plus those 2 inlined bodies" in chk
    assert "je after test byte [tile+0x8], 0x1, jne after test byte [tile+0x2], 0x8" in chk
    assert [s for s in image562.callers(0xA41A0) if image562.func_of(s)[0] == pm] == [0xA47D7, 0xA47FB]
    assert not [s for s in image562.callers(0xA48B0) if image562.func_of(s)[0] == pm]     # no E8 call of zoc_move there
    # against the pin before it: the same keys, and nothing changed in kind but two entry stores' source registers
    prev = json.loads(json.dumps(R.table_doc(runs["v5.6.1"])))
    # (but the route-finder and ports groups, uimod's from 5.6.2 on, which are new in this table, and the three
    # witnesses the route-finder group checks)
    # (and fixes 2 and 3, back on 5.6.2 on PR 18's design, owner 2026-12-23: their keys and seven witnesses are new)
    assert set(run562.table) == set(runs["v5.6.1"].table) | NEW_KEYS_562 | ARTY_KEYS_562 and \
        set(run562.stood_down) == set(runs["v5.6.1"].stood_down) - NEW_KEYS_562 - ARTY_KEYS_562 - ARTY_GONE_562
    new = [f"`{k}`: new in this table" for k in sorted(NEW_KEYS_562 | ARTY_KEYS_562)]   # diff_kind's order: by key
    route_w = sorted(f"witness bytes new: {w['bytes']}" for n, w in run562.table["aivis.W"].items() if n.startswith("path"))
    arty_w = sorted(f"witness bytes new: {w['bytes']}" for n, w in run562.table["aivis.W"].items()
                    if n.startswith(("bombDefend", "nerve")))
    assert len(route_w) == 3 and len(arty_w) == 7
    kind = R.diff_kind(prev, run562)
    assert not any(" source:" in d for d in kind), "no source guard moved: 5.6.1's pin held neither guarded group"
    assert kind == new + ["witness bytes no longer present: 89 8D E4 FE FF FF",
                          "witness bytes no longer present: 89 BD 28 FF FF FF"] + sorted(
        ["witness bytes new: 89 95 E4 FE FF FF", "witness bytes new: 89 B5 28 FF FF FF"] + route_w + arty_w)
    # each package's own lines, as it pinned them
    assert sorted(d for d in kind if "ports." in d) == sorted(f"`{k}`: new in this table" for k in PORTS_562)
    assert sorted(d for d in kind if "`aivis." in d) == sorted(f"`{k}`: new in this table"
                                                             for k in ROUTE_KEYS | ARTY_KEYS_562 | ATTACK_KEYS_562)
    w5, w6 = runs["v5.6.1"].table["aivis.W"], run562.table["aivis.W"]
    assert {n for n in w5 if w5[n]["bytes"] != w6[n]["bytes"]} == {"bf2AtkIdStore", "bf2MapWinOwnerStore"}


def test_path_ports_exist_on_5_6_2_only(images, image562):
    """Whether a build has Thinker's own Path_move / Path_sensors is measured (install pairs and patch.cpp, every
    site in running engine code or none), so the older builds keep their own expectation: order_veh and mod_alien_move alone call zoc_veh, and no
    zoc_move body is inlined anywhere."""
    for b, im in images.items():
        if b == NEXT:
            continue
        c = R.Ctx(im, _src(b))
        assert c.port("Path_move") is None and c.port("Path_sensors") is None, b
        assert not c.anchors and not c.checks
    c = R.Ctx(image562, _src562())
    assert (c.port("Path_move"), c.port("Path_sensors")) == (0xA42D0, 0xA3C50)


def test_5_6_2_a_scanner_that_lost_its_path_sensors_caller_is_not_zoc_veh(raw562, image562, run562):
    """The caller set is exact on 5.6.2 as well: with Path_sensors' call going elsewhere, the scanner that only
    order_veh and mod_alien_move call (the 5.6.1 answer) is not accepted."""
    zv, za = run562.table["aivis.kModZocVeh"], run562.table["aivis.kModZocAny"]
    site = next(s for s in image562.callers(zv) if image562.func_of(s)[0] == image562.installs[0x4EC9F5])
    f = _mutated562(_poke(raw562, site + 1, struct.pack("<i", za - (site + 5))), only="aivis.kModZocVeh")
    assert "aivis.kModZocVeh" in f and "Thinker's own Path_sensors: 0 matches" in f["aivis.kModZocVeh"]


@pytest.mark.parametrize("what", ["gate", "call"])
def test_5_6_2_an_unproven_zoc_sea_call_in_path_move_fails(raw562, run562, what):
    """A zoc_sea call in Path_move counts as an inlined zoc_move body only when it is one: behind zoc_move's own
    non-base tests ("gate": the first body's `test byte [sq+8], 1` now tests bit 1), and as many of them as the
    source's Path_move has zoc_move calls ("call": the second body's call no longer reaches zoc_sea)."""
    if what == "gate":
        m = _poke(raw562, 0xA4490, bytes.fromhex("F6 40 08 02"), bytes.fromhex("F6 40 08 01"))
        want = "zoc_move's own shape"
    else:
        za = run562.table["aivis.kModZocAny"]
        m = _poke(raw562, 0xA47FB + 1, struct.pack("<i", za - (0xA47FB + 5)), struct.pack("<i", 0xA41A0 - (0xA47FB + 5)))
        want = "bodies inlined there"
    f = _mutated562(m, only="aivis.kModZocSea")
    assert "aivis.kModZocSea" in f and want in f["aivis.kModZocSea"]


# ---- 5.6.2: mutations of the two ports' own checks (review of ac2ec682, 2026-12-20) -------------------------------
# Cost: a binary mutation re-indexes one DLL (~2 s) and resolves it against sources that are already parsed (~2.5 s:
# thinker_resolve._SRC_FILES keeps each parsed file by content); a source mutation re-parses the ONE file it edits in
# a copy made once per worker (src562_copy). The two tests that ask which engine functions a release replaces also
# run the conflict checker's bypass pass once per edited tree (~4 s, needs the clean engine exe).
@pytest.fixture(scope="session")
def src562_copy(tmp_path_factory, raw562) -> Path:
    """ONE copy of the 5.6.2 release source per worker. A test edits a file in it through _edited and puts it back."""
    import shutil
    d = tmp_path_factory.mktemp("src562") / "src"
    shutil.copytree(_src562(), d)
    return d


class _edited:
    """`with _edited(src, name, edit):` -- file `name` of the tree passed through edit(text) -> text, restored after."""

    def __init__(self, src: Path, name: str, edit):
        self.f, self.edit = src / name, edit

    def __enter__(self):
        self.old = self.f.read_bytes()
        t = self.old.decode("utf-8", errors="replace")
        t2 = self.edit(t)
        assert t2 != t, "the edit changed nothing"
        self.f.write_bytes(t2.encode("utf-8"))
        return self.f.parent

    def __exit__(self, *exc):
        self.f.write_bytes(self.old)


def _without_writes(*sites: int):
    """patch.cpp without its write_call at each of the given engine sites."""
    def edit(t: str) -> str:
        for s in sites:
            t, n = re.subn(rf"^[ \t]*write_call\(0x{s:X}, \(int\)\w+\);[^\n]*\n", "", t, flags=re.M)
            assert n == 1, hex(s)
        return t
    return edit


def _drop_installs(raw: bytes, *sites: int) -> bytes:
    """thinker.dll whose patch_setup no longer installs anything at the given engine sites: each `mov dword ptr
    [esp], <site>` before the write_call helper now names an address outside the engine image (what a build that
    dropped the write would lack; the pushed function and the helper call are left alone)."""
    for s in sites:
        pat = bytes.fromhex("C70424") + struct.pack("<I", s)
        assert raw.count(pat) == 1, hex(s)
        k = raw.index(pat)
        raw = raw[:k + 3] + struct.pack("<I", s | 0x7F000000) + raw[k + 7:]
    return raw


@pytest.fixture(scope="session")
def image562_less(raw562) -> TI.Image:
    """5.6.2 with one LIVE engine call site of each port left to the engine: Path_move's in enemy_move (0x579056) and
    Path_sensors' in enemy_move (0x573FA3). One re-index for the tests that need it."""
    im = TI.load_bytes(_drop_installs(raw562, 0x579056, 0x573FA3), _dll(NEXT))
    assert 0x579056 not in im.install_list and 0x573FA3 not in im.install_list and 0x577248 in im.install_list
    return im


@pytest.fixture(scope="session")
def image562_dead_less(raw562) -> TI.Image:
    """5.6.2 without Path_move's two writes inside engine bodies it replaces anyway (0x4CB36C in action_go_to, 0x566EBB
    in alien_move): the one shape of build that makes the resolver consult the dead-body measurement. One re-index."""
    im = TI.load_bytes(_drop_installs(raw562, 0x4CB36C, 0x566EBB), _dll(NEXT))
    assert [s for s in R.PORTS["Path_move"] if s in im.install_list] == [0x517B6D, 0x577248, 0x579056]
    return im


def _engine_exe() -> bytes:
    """The clean engine exe's bytes; a skip when it, or the clean PRACX DLL beside it, is absent (which engine
    functions a release replaces is measured on both)."""
    import config
    import thinker_overlap as TO
    exe = config.terranx_bak(required=False)
    _need(exe, "the clean engine exe (which engine functions a release replaces is measured on it)")
    _need(TO.pracx_dll_path() or exe.with_name("prax.dll.bak"),
          "the clean PRACX DLL (an engine function it holds the address of is never counted as replaced)")
    return exe.read_bytes()


def _dead_by_plain_reading(sites: tuple[int, ...], exe: bytes, src: Path) -> dict[int, str]:
    """engine_dead_sites once more, WITHOUT thinker_overlap: three regexes over the release source and one byte scan
    of the clean exe. The function a site is in is the nearest address at or below it that engine.cpp names; no E8
    anywhere in .text (tried at every byte) may land between that entry and the site; and the function is dead when
    patch.cpp write_jump's its entry at the top level of patch_setup, or when every E8 that lands on the entry is a
    site patch.cpp write_call's there. Anything else: not dead."""
    import pefile
    p = pefile.PE(data=exe, fast_load=True)
    t = p.sections[0]
    lo = p.OPTIONAL_HEADER.ImageBase + t.VirtualAddress
    code = exe[t.PointerToRawData:t.PointerToRawData + t.SizeOfRawData]
    landing: dict[int, list[int]] = {}
    for m in re.finditer(rb"(?s)\xE8(?=(....))", code):
        to = (lo + m.start() + 5 + int.from_bytes(m.group(1), "little", signed=True)) & 0xFFFFFFFF
        landing.setdefault(to, []).append(lo + m.start())
    names = {int(m.group(2), 16): m.group(1) for m in re.finditer(
        r"(?m)^\w+ (\w+) = \(\w+\)0x([0-9A-Fa-f]{6});", (src / "engine.cpp").read_text(encoding="utf-8", errors="replace"))}
    patch = (src / "patch.cpp").read_text(encoding="utf-8", errors="replace")
    jumped = {int(m.group(1), 16) for m in re.finditer(r"(?m)^    write_jump\(0x([0-9A-Fa-f]+),", patch)}
    called = {int(m.group(1), 16) for m in re.finditer(r"(?m)^    write_call\(0x([0-9A-Fa-f]+),", patch)}
    out = {}
    for s in sites:
        entry = max(a for a in names if a <= s)
        callers = landing.get(entry, [])
        if not any(entry < a <= s for a in landing) and (entry in jumped or (callers and all(a in called for a in callers))):
            out[s] = names[entry]
    return out


def test_5_6_2_a_port_installed_at_only_some_sites_in_the_binary_fails(image562_less):
    """The binary installs each port at four of its five engine call sites while patch.cpp writes all five: the two
    disagree, and neither "this build has one" nor "it has none" is chosen."""
    f = _failed(R.resolve(_dll(NEXT), _src562(), rulings=NEXT, im=image562_less))
    assert "aivis.kModZocSea" in f and "aivis.kModZocVeh" in f, sorted(f)
    assert ("Thinker's own Path_move: the binary installs something at 4 of its 5 engine call sites and patch.cpp "
            "writes 5 of them") in f["aivis.kModZocSea"] and "they disagree about 0x579056" in f["aivis.kModZocSea"]
    assert ("Thinker's own Path_sensors: the binary installs something at 4 of its 5 engine call sites and patch.cpp "
            "writes 5 of them") in f["aivis.kModZocVeh"] and "they disagree about 0x573FA3" in f["aivis.kModZocVeh"]


def test_5_6_2_a_port_written_at_only_some_sites_in_patch_cpp_fails(image562, src562_copy):
    """The other side: patch.cpp writes Path_move at four of its five engine call sites, the binary installs five.
    A write that is only commented out counts as absent too."""
    with _edited(src562_copy, "patch.cpp", _without_writes(0x579056)) as src:
        f = _failed(R.resolve(_dll(NEXT), src, rulings=NEXT, im=image562, groups=_groups_of("aivis.kModZocSea")))
    assert "aivis.kModZocSea" in f and "the binary installs something at 5 of its 5 engine call sites and patch.cpp " \
        "writes 4 of them" in f["aivis.kModZocSea"] and "they disagree about 0x579056" in f["aivis.kModZocSea"]
    line = "    write_call(0x579056, (int)Path_move); // enemy_move\n"
    for dead in ("    //" + line.lstrip(), "    /* " + line.strip() + " */\n"):
        with _edited(src562_copy, "patch.cpp", lambda t: t.replace(line, dead)) as src:
            c = R.Ctx(image562, src)
            with pytest.raises(R.Fail, match="patch.cpp writes 4 of them"):
                c.port("Path_move")
            assert c.port("Path_sensors") == 0xA3C50


def test_5_6_2_a_port_missing_where_the_engine_still_runs_fails(image562_less, src562_copy, monkeypatch):
    """Binary and patch.cpp agree, and both leave enemy_move's call at 0x579056 to the engine's own Path::move. That
    engine function is not replaced, so the engine's path code still runs there: not a whole port.

    Which engine functions the release replaces is asked of Thinker's source, the clean exe and the clean PRACX DLL
    alone: patches.yaml, the uimod sources and uimod's kUndo table are never opened (the bypass pass is handed an
    empty index), so a re-pin of one thinker.dll does not change with our own tree."""
    exe = _engine_exe()
    import thinker_overlap as TO
    seen, real = {}, TO.bypass

    def no_lv(*a, **k):
        raise AssertionError("engine_dead_sites read our own patch set")

    def spy(thinker, tree, base, lv, code, **kw):
        seen.update(lv=lv, pracx=kw.get("pracx"))
        return real(thinker, tree, base, lv, code, **kw)

    for name in ("load_lv", "dll_literals", "dll_undone_calls", "_patches_spec"):
        monkeypatch.setattr(TO, name, no_lv)
    monkeypatch.setattr(TO, "bypass", spy)
    with _edited(src562_copy, "patch.cpp", _without_writes(0x579056)) as src:
        c = R.Ctx(image562_less, src)
        with pytest.raises(R.Fail) as e:
            c.port("Path_move")
        assert "installed at 4 of its 5 engine call sites" in str(e.value)
        assert "not at 0x579056 (engine code that still runs)" in str(e.value)
        assert c.engine_dead_sites(R.PORTS["Path_move"]) == {0x4CB36C: "action_go_to", 0x566EBB: "alien_move"}
        assert c.engine_dead_sites(R.PORTS["Path_sensors"]) == {}
        # the same two answers from the bytes and the source text alone, without the bypass pass
        for port in ("Path_move", "Path_sensors"):
            assert _dead_by_plain_reading(R.PORTS[port], exe, src) == c.engine_dead_sites(R.PORTS[port]), port
        # A fact about Thinker's build alone. enemy_turn: every caller redirected, so it is replaced -- though the
        # conflict report calls it "dead unless our DLL calls into it" (uimod names its entry); what OUR code does
        # is not the port rule's question. drone_riot: its one reference sits in a replaced body.
        assert c.engine_dead_sites((0x579511, 0x4F4FB5)) == {0x579511: "enemy_turn", 0x4F4FB5: "drone_riot"}
        assert _dead_by_plain_reading((0x579511,), exe, src) == {0x579511: "enemy_turn"}
        # elev_at: Thinker redirects the one call the exe makes to it, and a plain reading calls it dead. PRACX's
        # DLL holds its address, so PRACX may still call it: never counted as replaced.
        assert _dead_by_plain_reading((0x5919C5,), exe, src) == {0x5919C5: "elev_at"}
        assert c.engine_dead_sites((0x5919C5,)) == {}
        assert (0x5919C0).to_bytes(4, "little") in TO.pracx_dll_path().read_bytes()
    assert seen["lv"] == R._NO_LV and not any(seen["lv"].values()) and 0x5919C0 in seen["pracx"]["refs"]


def test_only_a_plainly_dead_body_counts_as_replaced():
    """A body an option gates runs with the option off; one Thinker's replacement calls through, one PRACX may call,
    one whose fate the pass could not tell and one only assumed dead are not "no longer runs" either."""
    def row(i, body, gate="always"):
        return {"name": f"f{i}", "body": body, "gate": gate, "extent": {"start": 0x401000 + 0x100 * i, "end": 0x401040 + 0x100 * i}}
    rows = [row(0, "dead"), row(1, "dead", "option"), row(2, "dead-if"), row(3, "lv-call"), row(4, "pracx"),
            row(5, "wrapped"), row(6, "unknown"), row(7, "dead")]
    assert R._engine_dead_bodies({"functions": list(reversed(rows))}) == [(0x401000, 0x401040, "f0"), (0x401700, 0x401740, "f7")]


def test_5_6_2_a_port_not_written_inside_replaced_engine_bodies_is_whole(image562_dead_less, run562, src562_copy):
    """5.6.2 writes Path_move at 0x4CB36C inside action_go_to (which its own write_jump replaces) and at 0x566EBB
    inside alien_move (every caller of which it redirects): both calls are dead code. A later build that drops
    those two writes still has a whole port -- and the two sites are found by measuring that build, not from a list:
    the result is the 5.6.2 table, with the reason in the report."""
    import hashlib
    import thinker_overlap as TO
    exe = _engine_exe()
    im = image562_dead_less
    with _edited(src562_copy, "patch.cpp", _without_writes(0x4CB36C, 0x566EBB)) as src:
        run = R.resolve(_dll(NEXT), src, rulings=NEXT, im=im)
    assert run.ok and not _failed(run), _failed(run)
    assert run.table == run562.table and set(run.stood_down) == set(run562.stood_down)
    chk = {it.key: it.check for it in run.items}["aivis.kModZocSea"]
    assert ("Thinker's own Path_move is installed at every engine call site that still runs (3 of 5); the other 2 sit "
            "in engine bodies this release replaces (0x4CB36C in action_go_to, 0x566EBB in alien_move)") in chk
    # what the measurement was made on is on record, by hash, apart from the table: in the run, the table file, the
    # report's head, and the check that used it
    used = [{"what": "the clean engine exe", "md5": hashlib.md5(exe).hexdigest()},
            {"what": "PRACX's clean DLL", "md5": TO.load_pracx()["md5"]}]
    assert run.game_files == used and used[0]["md5"] in TO.CLEAN_EXE_MD5 and used[1]["md5"] in TO.CLEAN_PRACX_MD5
    doc = R.table_doc(run)
    assert doc["game_files_read"] == used and doc["table"] == R.table_doc(run562)["table"]
    assert (f"measured on the clean engine exe (MD5 {used[0]['md5']}) and PRACX's clean DLL (MD5 {used[1]['md5']})") in chk
    assert (f"- Game files read: for the dead-body measurement (a port installed at only some of its engine call "
            f"sites), each accepted by its hash: the clean engine exe, md5 `{used[0]['md5']}`; PRACX's clean DLL, "
            f"md5 `{used[1]['md5']}`\n") in R.report_md(run)
    # the unmutated build needs no such measurement, says nothing of the kind, and read no game file
    assert "still runs" not in {it.key: it.check for it in run562.items}["aivis.kModZocSea"]
    assert run562.game_files == [] and "- Game files read: none (" in R.report_md(run562)


def _game_folder(tmp_path: Path, monkeypatch, **files: bytes) -> Path:
    """A game folder of small synthetic files (`prax_dll_bak` -> prax.dll.bak ...), made the configured one."""
    g = tmp_path / "game"
    g.mkdir(exist_ok=True)
    for name, data in files.items():
        (g / name.replace("_", ".")).write_bytes(data)
    monkeypatch.setenv("SMACX_GAME_DIR", str(g))
    monkeypatch.setenv("SMACX_EXE_NAME", "terranx.exe")
    return g


def test_5_6_2_the_dead_body_measurement_refuses_what_is_not_the_clean_game_files(image562_dead_less, src562_copy,
                                                                                    tmp_path, monkeypatch):
    """Where the measurement IS consulted (a port installed at only some of its engine call sites), a game folder
    without the clean exe, with another exe under its name, or with only the prax.dll our installer patched, fails
    the port -- naming the file, its MD5 and the accepted ones -- instead of answering from other bytes or from
    none. Small synthetic files in a configured folder; the real game folder is not read."""
    import hashlib
    import thinker_overlap as TO
    from types import SimpleNamespace as NS
    md5 = lambda b: hashlib.md5(b).hexdigest()                                                  # noqa: E731
    monkeypatch.setattr(TO, "bypass", lambda *a, **k: pytest.fail("measured on a file that was not accepted"))
    with _edited(src562_copy, "patch.cpp", _without_writes(0x4CB36C, 0x566EBB)) as src:
        def port_fails() -> str:
            c = R.Ctx(image562_dead_less, src)
            with pytest.raises(R.Fail) as e:
                c.port("Path_move")
            assert c.game_files == []
            return str(e.value)

        g = _game_folder(tmp_path, monkeypatch)                                 # an empty game folder
        why = port_fails()
        assert why.startswith("cannot measure which engine functions this release replaces: the clean engine exe was "
                              f"not found ({g / 'terranx.exe.bak'}: absent). Accepted: MD5 2d0b1438eb73f98519134d7a4f6bc054, ")
        assert "MD5 cc659f53cb6fa0eaaddccd0a54176647, the un-modded GOG exe" in why
        live = b"MZ: the exe with our patch set in it"
        _game_folder(tmp_path, monkeypatch, terranx_exe_bak=live)              # another exe under the .bak's name
        assert f"terranx.exe.bak: MD5 {md5(live)}, {len(live)} bytes)" in port_fails()
        # the exe accepted (a stand-in: no 3 MB copy), PRACX's DLL not: absent, then only the patched one
        monkeypatch.setattr(TO, "clean_exe", lambda path=None: NS(checked={"file": "terranx.exe.bak", "md5": "0" * 32}))
        why = port_fails()
        assert f"PRACX's clean DLL was not found ({g / 'prax.dll.bak'}: absent; {g / 'prax.dll'}: absent)" in why
        patched = b"prax.dll as our installer leaves it"
        _game_folder(tmp_path, monkeypatch, prax_dll=patched)
        why = port_fails()
        assert f"{g / 'prax.dll'}: MD5 {md5(patched)}, {len(patched)} bytes). Accepted: MD5 89a0037b705278f6ead8526ea2dc734d, " in why
        # ... and as a whole run it is the port's keys that fail, with that message and no table
        run = R.resolve(_dll(NEXT), src, rulings=NEXT, im=image562_dead_less)
        f = _failed(run)
        assert not run.ok and run.table == {} and "PRACX's clean DLL was not found" in f["aivis.kThinkerPathMove"]
        # ... and the report says the files were asked for and refused, not that the run did without them
        line = next(ln for ln in R.report_md(run).splitlines() if ln.startswith("- Game files read: "))
        assert line.startswith("- Game files read: **REFUSED.** The dead-body measurement was consulted ")
        assert "PRACX's clean DLL was not found" in line and md5(patched) in line and "none" not in line


def test_the_dead_body_cache_is_keyed_on_the_files_it_was_measured_on(tmp_path, monkeypatch):
    """One measurement per (release tree, clean exe, PRACX DLL): another exe or another PRACX DLL (by MD5) is measured
    again, never answered from what an earlier file gave. Stand-ins for the two loaders and the pass; no game file."""
    import thinker_overlap as TO
    from types import SimpleNamespace as NS
    (tmp_path / "patch.cpp").write_text("void patch_setup() {}\n", encoding="utf-8")
    now = {"exe": "a" * 32, "pracx": "b" * 32}
    calls = []

    def bypass(thinker, tree, base, lv, code, pracx=None, **kw):
        calls.append((base.checked["md5"], pracx["md5"]))
        # each exe "kills" a body of its own, each PRACX DLL "keeps" one alive
        fns = [{"name": "by_exe_" + base.checked["md5"][0], "body": "dead", "gate": "always", "extent": {"start": 0x401000, "end": 0x401040}},
               {"name": "pracx_" + pracx["md5"][0], "body": "dead", "gate": "always", "extent": {"start": 0x402000, "end": 0x402040}}]
        return {"functions": fns}

    monkeypatch.setattr(TO, "clean_exe", lambda path=None: NS(checked={"file": "x.exe.bak", "md5": now["exe"]}))
    monkeypatch.setattr(TO, "load_pracx", lambda path=None: {"file": "prax.dll.bak", "md5": now["pracx"], "refs": {}})
    monkeypatch.setattr(TO, "CodeIndex", lambda img: NS(img=img))
    monkeypatch.setattr(TO, "load_thinker", lambda src: {})
    monkeypatch.setattr(TO, "bypass", bypass)
    for cache in ("_ENGINE", "_PRACX", "_ENGINE_DEAD"):
        monkeypatch.setattr(R, cache, {})
    sites = (0x401010, 0x402010)

    def ask() -> dict:
        c = R.Ctx(None, tmp_path)
        got = c.engine_dead_sites(sites)
        assert c.game_files == [{"what": "the clean engine exe", "md5": now["exe"]},
                                {"what": "PRACX's clean DLL", "md5": now["pracx"]}]
        return got

    assert ask() == ask() == {0x401010: "by_exe_a", 0x402010: "pracx_b"} and len(calls) == 1
    now["exe"] = "c" * 32
    assert ask() == {0x401010: "by_exe_c", 0x402010: "pracx_b"} and len(calls) == 2
    now["pracx"] = "d" * 32
    assert ask() == ask() == {0x401010: "by_exe_c", 0x402010: "pracx_d"} and len(calls) == 3
    now.update(exe="a" * 32, pracx="b" * 32)
    assert ask() == {0x401010: "by_exe_a", 0x402010: "pracx_b"} and len(calls) == 3      # the first one, still held
    assert calls == [("a" * 32, "b" * 32), ("c" * 32, "b" * 32), ("c" * 32, "d" * 32)]


def test_the_resolver_reads_the_game_folder_in_one_place_only():
    """engine_dead_sites is the resolver's only door to the game folder (and it records what it read): outside it
    the module names neither config.py's paths nor thinker_overlap's loaders."""
    import inspect
    text = inspect.getsource(R)
    door = inspect.getsource(R.Ctx.engine_dead_sites)
    assert door in text and "TO.clean_exe()" in door and "TO.load_pracx()" in door and "self.game_files.append" in door
    rest = "\n".join(ln.split("#")[0] for ln in text.replace(door, "").splitlines())
    for name in ("import config", "config.", "game_dir", "terranx_bak", "terranx(", "pracx_dll", "clean_exe(", "load_pracx(",
                 "read_clean_file", "SMACX_GAME_DIR", "import thinker_overlap"):
        assert name not in rest, name


@pytest.mark.parametrize("b", BUILDS)
def test_an_official_build_resolves_without_reading_the_game_folder(runs, b):
    """No pinned build installs a port at only some of its engine call sites, so none consults the dead-body
    measurement: the run read no game file, and its table file says so."""
    assert runs[b].game_files == [] and R.table_doc(runs[b])["game_files_read"] == []


def test_5_6_2_re_pins_to_the_same_table_with_an_empty_game_folder(image562, tmp_path, monkeypatch):
    """The whole 5.6.2 re-pin with the game folder pointed at an empty directory, and every way into the game folder
    counted: the committed table, and nothing was asked of config.py's paths or of thinker_overlap's loaders.
    Every file the run opens is watched too: it is the release's source tree and nothing else (the DLL is handed in
    here, indexed), so neither patches.yaml nor uimod's sources can move a table. (One more full resolve of the shared index, about 3 s: the session's `runs` were made with the real folder.)"""
    import io
    import config
    import thinker_overlap as TO
    opened, real_open = set(), io.open

    def spy(f, *a, **k):
        opened.add(Path(f).resolve())
        return real_open(f, *a, **k)

    g = _game_folder(tmp_path, monkeypatch)
    assert config.game_dir(required=False) == g and not list(g.iterdir())
    asked = []
    for mod, name in ((config, "game_dir"), (config, "terranx_bak"), (config, "terranx"), (TO, "read_clean_file"),
                      (TO, "clean_exe"), (TO, "load_pracx"), (TO, "pracx_dll_path")):
        monkeypatch.setattr(mod, name, lambda *a, _n=name, **k: asked.append(_n) or pytest.fail(f"{_n} was called"))
    with monkeypatch.context() as m:
        m.setattr(io, "open", spy)
        run = R.resolve(_dll(NEXT), _src562(), im=image562)
    assert len(opened) > 80 and {p.parent for p in opened} == {_src562().resolve()}
    js = OUT / f"thinker_sites_{NEXT}.json"
    _need(js, "the reviewed re-pin table")
    assert run.ok and asked == [] and run.game_files == []
    assert json.loads(js.read_text(encoding="utf-8")) == json.loads(json.dumps(R.table_doc(run)))


@pytest.mark.parametrize("edit, want", [
    (lambda t: t.replace("            int zoc = zoc_veh(x, y, faction_id);\n",
                         "            int zoc = zoc_veh(x, y, faction_id) + zoc_veh(x, y, 0);\n"),
     "the release source's Path_sensors calls zoc_veh 2 time(s), and the installed function holds 1 E8 call(s) of it"),
    (lambda t: t.replace("            int zoc = zoc_veh(x, y, faction_id);\n", "            int zoc = 0;\n"),
     "the release source's Path_sensors calls zoc_veh 0 time(s), and the installed function holds 1 E8 call(s) of it"),
], ids=["one more in the source", "none in the source"])
def test_5_6_2_the_zoc_veh_count_inside_path_sensors_is_exact(image562, src562_copy, edit, want):
    """Path_sensors is accepted as zoc_veh's third caller only with as many calls as its source has (and at least
    one): a source with two, or with none, does not describe this binary."""
    with _edited(src562_copy, "path.cpp", edit) as src:
        f = _failed(R.resolve(_dll(NEXT), src, rulings=NEXT, im=image562, groups=_groups_of("aivis.kModZocVeh")))
    assert "aivis.kModZocVeh" in f and want in f["aivis.kModZocVeh"], f.get("aivis.kModZocVeh")


def test_5_6_2_the_zoc_move_census_counts_the_inlined_copies_exactly(image562, src562_copy):
    """7 zoc_move calls in the source = 5 E8 calls + the 2 bodies inlined into Path_move. One more call elsewhere in
    the source (move.cpp) with no E8 call to match is a third copy nobody has located: no table."""
    def edit(t: str) -> str:
        return t.replace("    if (!combat && zoc_move(x, y, faction_id)) {\n",
                         "    if (!combat && zoc_move(x, y, faction_id) && zoc_move(x, y, 0)) {\n")
    with _edited(src562_copy, "move.cpp", edit) as src:
        f = _failed(R.resolve(_dll(NEXT), src, rulings=NEXT, im=image562, groups=_groups_of("aivis.kModZocSea")))
    assert "aivis.kModZocSea" in f and "zoc_move's own census" in f["aivis.kModZocSea"]
    assert "source 8, binary 5 + 2" in f["aivis.kModZocSea"]


#: 5.6.2's Path_move (+0xA42D0) and its two inlined zoc_move bodies: (the mapsq call, the zoc_sea call). The first
#: body passes x and y on from two frame slots ([esp + 0x20], [esp + 0x24]), the second from two registers.
PM562, BODY1, BODY2 = 0xA42D0, (0xA447F, 0xA47D7), (0xA45FB, 0xA47FB)


def _same_arg_alone_rejects(image562, im: TI.Image, body: tuple[int, int], lost: set[int], monkeypatch) -> None:
    """The mutated build `im` is turned down by _same_arg and by nothing else: on the official image both arguments
    of the body are proven, on `im` exactly those in `lost` are not, and with _same_arg answering yes the body has
    zoc_move's shape again."""
    c0, c = R.Ctx(image562, _src562()), R.Ctx(im, _src562())
    assert c0.port("Path_move") == PM562 and [s for s in c0.calls_in(PM562, 0xA41A0)] == [BODY1[1], BODY2[1]]
    for k in (0, 1):
        assert R._same_arg(c0, PM562, *body, k), k
        assert R._same_arg(c, PM562, *body, k) == (k not in lost), k
    ref = R._zoc_move_gate(c0, PM562, body[1])
    assert ref is not None and R._zoc_move_gate(c, PM562, body[1]) is None
    monkeypatch.setattr(R, "_same_arg", lambda *a: True)
    assert R._zoc_move_gate(R.Ctx(im, _src562()), PM562, body[1]) == ref


@pytest.mark.parametrize("pokes, lost, why", [
    # the first inlined body's zoc_sea call takes its y from [esp+0x28], mapsq took [esp+0x24]
    ([(0xA47C8, "8B442428", "8B442424")], {1}, "another slot"),
    # ... takes x from the slot mapsq read, but the slot's ONLY store now sits between the two loads (the original
    # store at +0xA4326 goes to another slot; `mov [esp+8], eax` before the call becomes `mov [esp+0x20], eax`)
    ([(0xA4326, "89542430", "89542420"), (0xA47C4, "89442420", "89442408")], {0}, "stored between the loads"),
    # ... esp moves between the two loads: `push eax ; pop ecx ; nop ; nop` where the third argument was stored
    ([(0xA47C4, "50599090", "89442408")], {0, 1}, "esp moves between the loads"),
    # ... the slot is written between the loads by something that is not a mov, or not a dword
    ([(0xA47C4, "FF442420", "89442408")], {0}, "inc dword [esp+0x20] between the loads"),
    ([(0xA47C4, "88442427", "89442408")], {1}, "mov byte [esp+0x27], al between the loads"),
], ids=["another slot", "stored between the loads", "esp moves between the loads", "inc of the slot between the loads",
        "a byte of the slot written between the loads"])
def test_5_6_2_an_inlined_body_passing_other_coordinates_is_not_zoc_move(raw562, image562, monkeypatch, pokes, lost, why):
    """zoc_move calls zoc_sea with the x and y it gave mapsq. A zoc_sea call behind the same tests whose x or y is
    not PROVEN to be that call's (a different slot, a slot rewritten in between, a frame that moved) is not an
    inlined zoc_move body: the recipe fails on the shape instead of counting it. Each case is turned down by the
    same-argument proof itself, for the argument it touches (_same_arg_alone_rejects)."""
    m = raw562
    for rva, new, old in pokes:
        m = _poke(m, rva, bytes.fromhex(new), bytes.fromhex(old))
    im = TI.load_bytes(m, _dll(NEXT))
    f = _failed(R.resolve(_dll(NEXT), _src562(), rulings="v5.6.1", im=im, groups=_groups_of("aivis.kModZocSea")))
    assert "aivis.kModZocSea" in f and "zoc_move's own shape" in f["aivis.kModZocSea"], (why, f.get("aivis.kModZocSea"))
    _same_arg_alone_rejects(image562, im, BODY1, lost, monkeypatch)


@pytest.mark.parametrize("rva, new, old, lost, why", [
    # review 2's two: the spill of edx between the second body's argument stores and its zoc_sea call becomes ...
    (0xA47F7, "FF442404", "89542438", {1}, "inc dword [esp+4]: zoc_sea receives y + 1"),
    (0xA47F7, "FF042490", "89542438", {0}, "inc dword [esp]: zoc_sea receives x + 1"),
    # ... and a store WIDER than the slot that covers both (over the third argument's store and the spill)
    (0xA47F3, "660FD60424909090", "8944240889542438", {0, 1}, "movq [esp], xmm0 over x and y"),
], ids=["inc y after its store", "inc x after its store", "a movq over x and y"])
def test_5_6_2_a_write_to_an_argument_slot_after_its_store_is_not_zoc_move(raw562, image562, monkeypatch, rva, new, old,
                                                                           lost, why):
    """The value is proven up to the instruction that stores the argument; the path from that store to the call has
    to be proven as strictly. The official 5.6.2 with one instruction changed there resolved with a full table
    (review 2, 2026-12-20: only `mov <slot>, ..`, push / pop, calls and esp arithmetic counted as a write of the
    slot). Cost: three mutated builds, re-indexed (~2 s each). The finding was that the WHOLE resolver let them
    through; the run is filtered to the port's group, and a filtered run's item IS the whole run's item, so the key
    failing here is the whole resolver refusing the table."""
    im = TI.load_bytes(_poke(raw562, rva, bytes.fromhex(new), bytes.fromhex(old)), _dll(NEXT))
    f = _failed(R.resolve(_dll(NEXT), _src562(), rulings="v5.6.1", im=im, groups=_groups_of("aivis.kModZocSea")))
    assert "aivis.kModZocSea" in f and "zoc_move's own shape" in f["aivis.kModZocSea"], (why, f.get("aivis.kModZocSea"))
    c = R.Ctx(im, _src562())
    for k in (0, 1):
        if k in lost:
            with pytest.raises(R.Fail, match=rf"argument {k} of the call at \+0xA47FB: reached `(inc|movq) "):
                c.arg_def(BODY2[1], k)
        else:
            assert c.arg_def(BODY2[1], k).addr == {0: 0xA47F0, 1: 0xA47EC}[k]
    _same_arg_alone_rejects(image562, im, BODY2, lost, monkeypatch)


def test_parsed_release_sources_are_shared_by_content(image562, src562_copy):
    """The per-file parse is keyed by the file's bytes: a second context on the same tree, or on a copy of it, parses
    nothing again, and an edited file is its own entry (never a stale answer)."""
    a, b = R.Ctx(image562, _src562()), R.Ctx(image562, src562_copy)
    assert a.source_calls("zoc_move") == b.source_calls("zoc_move") == 7
    assert [e["key"] for _s, e in a.source_files()] == [e["key"] for _s, e in b.source_files()]
    assert all(x is y for (_s, x), (_t, y) in zip(a.source_files(), b.source_files()))
    with _edited(src562_copy, "move.cpp", lambda t: t.replace("zoc_move(x, y, faction_id)", "zoc_sea(x, y, faction_id)")) as src:
        c = R.Ctx(image562, src)
        assert (c.source_calls("zoc_move"), c.source_calls("zoc_sea")) == (6, 3)
    assert R.Ctx(image562, src562_copy).source_calls("zoc_move") == 7


# ---- the stack-slot proof on hand-assembled code (review 2, 2026-12-20) ------------------------------------------
# arg_def / _same_arg / _keeps_esp / _ebp_frame measured on a few instructions each, assembled with keystone into an
# image with no PE around it: milliseconds per case, no release file needed. What they pin is the WHITELIST: any
# instruction that may change a byte of an argument slot, in any width, by any opcode, through any register that may
# point there, is a write -- and so is one the proof does not know.
SYN_BASE, SYN_TEXT = 0x10000000, 0x1000


def _syn_ctx(asm: str, table: tuple[int, list[tuple[str, str]]] | None = None):
    """(Ctx, at) over `asm` (Intel syntax, its first instruction the exported function `fn` at RVA 0x1000).
    at(mnemonic, operands=None, n=0) is the RVA of the n-th instruction spelled that way. `table`: (rva, [(mnemonic,
    operands)]) writes a relocated switch table of those instructions' addresses at `rva`."""
    keystone = pytest.importorskip("keystone", reason="keystone not installed (the synthetic resolver images)")
    code = bytes(keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_32).asm(asm, SYN_BASE + SYN_TEXT)[0])

    def build(extra: bytes = b"", relocs=()) -> TI.Image:
        img = bytes(SYN_TEXT) + code + bytes(64)
        if extra:
            img = img.ljust(table[0], b"\0") + extra + bytes(16)
        im = TI.Image(Path("<synthetic>"), "", img, SYN_BASE, len(img), 0, [(".text", SYN_TEXT, SYN_TEXT + len(code))],
                      SYN_TEXT, SYN_TEXT + len(code), set(relocs), {"fn": SYN_TEXT})
        TI._index(im)
        return im

    def at_in(im):
        def at(mnem: str, ops: str | None = None, n: int = 0) -> int:
            hits = [x.addr for x in im.insns if x.mnem == mnem and (ops is None or x.ops == ops)]
            assert len(hits) > n, (mnem, ops, n, [(x.mnem, x.ops) for x in im.insns])
            return hits[n]
        return at

    im = build()
    if table:
        labels = [at_in(im)(m, o) for m, o in table[1]]
        im = build(b"".join(struct.pack("<I", SYN_BASE + a) for a in labels), [table[0] + 4 * i for i in range(len(labels))])
    return R.Ctx(im, None), at_in(im)


#: callees: two that return plainly, one that pops its arguments, one that leaves through another function -- and a
#: caller of each, so that all four are known function starts whatever the function under test calls
_LEAVES = """
leaf:
    ret
leaf2:
    ret
leafn:
    ret 8
leaft:
    jmp leaf
    call leaf
    call leaf2
    call leafn
    call leaft
    ret
"""

#: two calls whose arguments 0 and 1 are stored by plain movs; `{mid}` sits between the second call's stores and it
_ARGS = """
    sub esp, 0x40
    mov dword ptr [esp], eax
    mov dword ptr [esp + 4], edx
    call leaf
    mov dword ptr [esp], eax
    mov dword ptr [esp + 4], edx
    {mid}
    call leaf2
    add esp, 0x40
    ret
""" + _LEAVES

#: (the instruction(s) between the argument stores and the call, the arguments whose slot they may have changed)
_SLOT_WRITES = [
    # the reviewer's two: a non-mov write to the slot
    ("inc dword ptr [esp + 4]", {1}), ("inc dword ptr [esp]", {0}),
    # any opcode with a memory destination
    ("add dword ptr [esp + 4], 1", {1}), ("and dword ptr [esp], 0x7f", {0}), ("or dword ptr [esp + 4], eax", {1}),
    ("xor dword ptr [esp], eax", {0}), ("neg dword ptr [esp + 4]", {1}), ("not dword ptr [esp]", {0}),
    ("shl dword ptr [esp + 4], 1", {1}), ("sar dword ptr [esp], cl", {0}), ("rol byte ptr [esp + 4], 1", {1}),
    ("xchg dword ptr [esp + 4], edx", {1}), ("xchg edx, dword ptr [esp]", {0}),
    ("cmpxchg dword ptr [esp + 4], edx", {1}), ("xadd dword ptr [esp], edx", {0}),
    ("sete byte ptr [esp + 4]", {1}), ("cmovne eax, dword ptr [esp + 4]", set()),
    # any operand size, and a wider store that starts before the slot
    ("mov word ptr [esp + 4], dx", {1}), ("mov byte ptr [esp + 7], dl", {1}), ("mov byte ptr [esp + 3], dl", {0}),
    ("mov word ptr [esp + 3], dx", {0, 1}), ("mov dword ptr [esp + 1], edx", {0, 1}),
    ("mov dword ptr [esp + 3], edx", {0, 1}), ("mov dword ptr [esp - 3], edx", {0}),
    ("movq qword ptr [esp], xmm0", {0, 1}), ("movq qword ptr [esp + 4], xmm0", {1}),
    ("movq qword ptr [esp - 4], xmm0", {0}), ("movdqu xmmword ptr [esp - 8], xmm0", {0, 1}),
    ("movaps xmmword ptr [esp - 0x10], xmm0", set()), ("movups xmmword ptr [esp + 8], xmm0", set()),
    ("movd dword ptr [esp + 4], xmm0", {1}), ("movss dword ptr [esp], xmm0", {0}),
    ("movsd qword ptr [esp - 4], xmm0", {0}), ("movlps qword ptr [esp], xmm0", {0, 1}),
    # x87 and control-word stores (capstone 5.0.7 calls most of these reads)
    ("fstp dword ptr [esp + 4]", {1}), ("fst qword ptr [esp]", {0, 1}), ("fistp qword ptr [esp - 4]", {0}),
    ("fnstcw word ptr [esp + 4]", {1}), ("stmxcsr dword ptr [esp]", {0}),
    # a store through a register that may point at the slot
    ("mov dword ptr [eax], edx", {0, 1}), ("mov byte ptr [ecx + 0x100], dl", {0, 1}),
    ("mov dword ptr [esp + ecx*4], edx", {0, 1}), ("mov dword ptr [ebp - 4], edx", {0, 1}),
    ("add dword ptr [esi + edi*2], 1", {0, 1}), ("movq qword ptr [ebx], xmm0", {0, 1}),
    # string stores, and what the proof does not know
    ("rep stosd dword ptr es:[edi], eax", {0, 1}), ("stosb byte ptr es:[edi], al", {0, 1}),
    ("movsd dword ptr es:[edi], dword ptr [esi]", {0, 1}), ("rep movsb byte ptr es:[edi], byte ptr [esi]", {0, 1}),
    ("fxsave [esp + 0x200]", {0, 1}), ("fnstenv [esp + 0x100]", {0, 1}), ("fnsave [esp + 0x100]", {0, 1}),
    ("bts dword ptr [esp + 0x20], eax", {0, 1}), ("cpuid", {0, 1}), ("maskmovdqu xmm0, xmm1", {0, 1}),
    # esp itself
    ("push eax\n pop eax", {0, 1}), ("add esp, 4", {0, 1}), ("sub esp, 4", {0, 1}), ("lea esp, [esp + 4]", {0, 1}),
    ("pop dword ptr [esp + 0x20]", {0, 1}), ("xchg esp, eax", {0, 1}), ("call leaf", {0, 1}),
    # not writes of either slot
    ("nop", set()), ("mov dword ptr [esp + 8], edx", set()), ("mov dword ptr [esp + 0x3c], edx", set()),
    ("mov word ptr [esp + 8], dx", set()), ("mov dword ptr [esp - 4], edx", set()),
    ("cmp dword ptr [esp + 4], edx", set()), ("test byte ptr [esp], 1", set()), ("bt dword ptr [esp], 3", set()),
    ("mov edx, dword ptr [esp + 4]", set()), ("add ecx, dword ptr [esp]", set()), ("lea ecx, [esp + 4]", set()),
    ("movq xmm0, qword ptr [esp]", set()), ("fld dword ptr [esp + 4]", set()), ("fild qword ptr [esp]", set()),
    ("fldcw word ptr [esp + 4]", set()), ("imul ecx, dword ptr [esp + 4], 3", set()),
    ("mov dword ptr [0x12345678], edx", set()), ("inc dword ptr [0x12345678]", set()),
    ("movzx ecx, byte ptr [esp + 4]", set()), ("pxor xmm0, xmmword ptr [esp]", set()), ("jmp near_next\nnear_next:", set()),
]


@pytest.mark.parametrize("mid, hit", _SLOT_WRITES, ids=[m.split("\n")[0] for m, _h in _SLOT_WRITES])
def test_any_instruction_that_may_write_an_argument_slot_ends_the_trace(mid, hit):
    c, at = _syn_ctx(_ARGS.format(mid=mid))
    call = at("call", n=2 if mid == "call leaf" else 1)
    stores = {0: at("mov", "dword ptr [esp], eax", 1), 1: at("mov", "dword ptr [esp + 4], edx", 1)}
    for k in (0, 1):
        if k in hit:
            with pytest.raises(R.Fail, match=rf"argument {k} of the call at \+0x{call:X}: reached `"):
                c.arg_def(call, k)
            assert R._arg_or_none(c, call, k) is None
        else:
            assert c.arg_def(call, k).addr == stores[k], (mid, k)


def test_stack_write_says_what_kind_of_write_it_is():
    c, at = _syn_ctx("""
    inc dword ptr [esp + 4]
    mov dword ptr [esp + 8], edx
    mov dword ptr [eax], edx
    mov dword ptr [ebp - 4], edx
    rep stosd dword ptr es:[edi], eax
    fxsave [esp + 0x200]
    push eax
    call leaf
    sub esp, 8
    mov dword ptr [0x12345678], edx
    cmp dword ptr [esp + 4], edx
    ret
leaf:
    ret
""")
    kind = {(x.mnem, x.ops): (R._stack_write(c, x, 4) or (None,))[0] for x in c.im.insns}
    assert kind[("inc", "dword ptr [esp + 4]")] == "slot" and kind[("mov", "dword ptr [esp + 8], edx")] is None
    assert kind[("mov", "dword ptr [eax], edx")] == "alias" and kind[("mov", "dword ptr [ebp - 4], edx")] == "alias"
    assert kind[("rep stosd", "dword ptr es:[edi], eax")] == "unknown" and kind[("fxsave", "[esp + 0x200]")] == "unknown"
    assert kind[("push", "eax")] == kind[("sub", "esp, 8")] == "esp" and [k for (m, _o), k in kind.items() if m == "call"] == ["esp"]
    assert kind[("mov", "dword ptr [0x12345678], edx")] is None and kind[("cmp", "dword ptr [esp + 4], edx")] is None
    # the slot is a range: [esp + 8, + 12) is argument 2's, and a 2-byte slot at +6 is not touched by a dword at +8
    store8 = c.im.insn_at(at("mov", "dword ptr [esp + 8], edx"))
    assert R._stack_write(c, store8, 8)[0] == "slot" and R._stack_write(c, store8, 6, 2) is None
    assert R._stack_write(c, store8, 5, 4)[0] == "slot" and R._stack_write(c, store8, 12, 4) is None


#: a function with the frame GCC gives one that keeps ebp: esp == ebp - 0x40 at every call
_EBP = """
    push ebp
    mov ebp, esp
    push esi
    push ebx
    sub esp, 0x38
    {pre}
    mov dword ptr [esp], eax
    mov dword ptr [esp + 4], edx
    {mid}
    call {callee}
    {post}
    lea esp, [ebp - 8]
    pop ebx
    pop esi
    pop ebp
    ret
""" + _LEAVES


@pytest.mark.parametrize("mid, hit", [
    ("mov dword ptr [ebp - 0x3c], ecx", {1}), ("mov dword ptr [ebp - 0x40], ecx", {0}),
    ("mov byte ptr [ebp - 0x3d], cl", {0}), ("mov word ptr [ebp - 0x3d], cx", {0, 1}),
    ("inc dword ptr [ebp - 0x3c]", {1}), ("movq qword ptr [ebp - 0x44], xmm0", {0}),
    ("mov dword ptr [ebp - 0x38], ecx", set()), ("mov dword ptr [ebp - 0x10], ecx", set()),
    ("mov dword ptr [ebp + 8], ecx", set()), ("mov dword ptr [ebp + ecx*4 - 0x10], edx", {0, 1}),
])
def test_a_store_through_the_frame_pointer_is_placed_in_the_frame(mid, hit):
    """mod_battle_fight_2 stores a local through ebp between an argument store and its call (5.5 .. 5.6.2): in a
    function whose frame is proven, `[ebp - d]` is `[esp + P - d]`, and only a store that overlaps the slot counts."""
    c, at = _syn_ctx(_EBP.format(pre="", mid=mid, callee="leaf", post=""))
    assert R._ebp_frame(c, SYN_TEXT)[1] == 0x40
    for k in (0, 1):
        assert (R._arg_or_none(c, at("call"), k) is None) == (k in hit), (mid, k)


@pytest.mark.parametrize("pre, callee, post, proven", [
    ("", "leaf", "", True),
    ("", "leafn", "sub esp, 8", True),              # a callee-clean call, re-balanced by what the callee pops
    ("", "leafn", "", False),                       # ... not re-balanced: esp is not where the frame says
    ("", "leafn", "sub esp, 4", False),             # ... re-balanced by another amount
    ("", "leaft", "", False),                       # a callee that leaves through another function
    ("and esp, 0xfffffff0", "leaf", "", False),     # esp re-aligned after the entry block
    ("mov ebp, ecx", "leaf", "", False),            # ebp is not the frame pointer any more
    ("push eax", "leaf", "", False),
    ("", "eax", "", True),                          # the documented limit: a pointer call is taken as cdecl
], ids=["plain", "ret n rebalanced", "ret n", "wrong rebalance", "tail-calling callee", "realigned", "ebp reused",
        "a push in the body", "call through a register"])
def test_a_frame_pointer_frame_is_proven_or_every_ebp_store_is_a_write(pre, callee, post, proven):
    c, at = _syn_ctx(_EBP.format(pre=pre, mid="mov dword ptr [ebp - 0x10], ecx", callee=callee, post=post))
    fr = R._ebp_frame(c, SYN_TEXT)
    assert (fr is not None) == proven and (not proven or fr[1] == 0x40)
    x = c.im.insn_at(at("mov", "dword ptr [ebp - 0x10], ecx"))
    call = at("call")
    assert (R._stack_write(c, x, 4, 4, call) or (None,))[0] == (None if proven else "alias")
    if pre in ("", "mov ebp, ecx"):                 # (the other two move esp themselves, after the stores)
        assert (R._arg_or_none(c, call, 1) is not None) == proven


#: a function that reads a tile's byte 8 (ebx: a tile pointer), then does `{mid}`; one callee reads ecx, one writes it
_TILE = """
    push ebx
    sub esp, 0x20
    mov ebx, dword ptr [ecx]
    test byte ptr [ebx + 8], 1
    {mid}
    add esp, 0x20
    pop ebx
    ret
reads:
    mov eax, dword ptr [ecx + 4]
    ret
writes:
    mov ecx, 1
    xor eax, eax
    ret
    call reads
    call writes
    ret
"""


#: what thinker_plain says of byte 8 read through a pointer that was moved, or of one that is lost sight of
_MOVED, _GONE = "may be read here, and not as", "is lost sight of"


@pytest.mark.parametrize("mid, says, plain_says", [
    # moved by a constant, however it is spelled: the test of the unit bit is counted ("counted"); the plain reading,
    # which counts only `[r + 8]`, refuses it
    ("lea ecx, [ebx + 4]\n test byte ptr [ecx + 4], 2", "counted", _MOVED),
    ("add ebx, 4\n add ebx, 4\n test byte ptr [ebx], 2", "counted", _MOVED),
    ("mov ecx, ebx\n sub ecx, -4\n test byte ptr [ecx + 4], 2", "counted", _MOVED),
    ("lea ecx, [ebx + 7]\n inc ecx\n test byte ptr [ecx], 2", "counted", _MOVED),
    ("lea ecx, [ebx + 9]\n dec ecx\n test byte ptr [ecx], 2", "counted", _MOVED),
    ("lea ecx, [ebx - 0x78]\n test byte ptr [ecx + 0x80], 2", "counted", _MOVED),
    ("mov dword ptr [esp + 8], ebx\n add dword ptr [esp + 8], 4\n mov ecx, dword ptr [esp + 8]\n"
     " test byte ptr [ecx + 4], 2", "counted", _MOVED + "|" + _GONE),
    ("add ebx, 4\n mov ecx, dword ptr [ebx + 3]\n and ecx, 0x200", "reads byte 8 past a pointer in a form", _MOVED),
    # moved by what is no constant, or used in a way that is not followed
    ("add ebx, ecx\n test byte ptr [ebx + 4], 2", "used in a way", _GONE),
    ("lea ecx, [ebx + ecx]\n test byte ptr [ecx + 4], 2", "an address with an index", _GONE),
    ("lea ecx, [ebx*2 + 4]", "an address with an index", _GONE),
    ("test byte ptr [ebx + ecx + 4], 2", "an address with an index", _GONE),
    ("test byte ptr [ecx + ebx*4], 2", "an address with an index", _GONE),
    ("lea ecx, [ebx + 4]\n test byte ptr [ecx + edx + 8], 1", "an address with an index", _GONE),
    ("push ebx\n pop ecx\n add ecx, esi", "used in a way", _GONE),
    ("push ebx\n pop ecx\n test byte ptr [ecx + 4], 2", "not at one constant offset", _GONE),
    ("or ebx, 4\n test byte ptr [ebx], 2", "used in a way", _GONE),
    ("xchg ecx, ebx\n add ecx, esi", "used in a way", _GONE),
    ("mov bl, 4\n test byte ptr [ebx], 2", "used in a way", _GONE),
    ("movd xmm0, ebx", "used in a way", _GONE),
    ("mov dword ptr [esp + 8], ebx\n movups xmm0, xmmword ptr [esp]", "the slot .* is used in a way", _GONE),
    ("mov dword ptr [esp + 8], ebx\n or dword ptr [esp + 8], 4", "the slot .* is used in a way", _GONE),
    ("mov dword ptr [esp + 8], ebx\n mov byte ptr [esp + 8], 0\n mov ecx, dword ptr [esp + 8]\n mov cl, byte ptr [ecx]",
     "not at one constant offset", _MOVED),
    ("lea ecx, [ebx + 4]\n push ecx\n pop ecx", "it is pushed", _GONE),
    ("lea ecx, [ebx + 4]\n mov dword ptr [esi], ecx", "is stored", "it is stored"),
    ("mov dword ptr [esi], ebx\n cmp ebx, esi\n test ebx, ebx\n mov ecx, dword ptr [ebx + 4]\n xor ebx, ebx", None, None),
    # a moved pointer in a register at a call: refused when the callee reads that register, and only then
    ("lea ecx, [ebx + 4]\n call reads", "what is called reads ecx", "the function called may read it"),
    ("lea ecx, [ebx + 4]\n call writes", None, None),
    ("mov ecx, ebx\n call reads", None, None),
    ("lea ecx, [ebx + 4]\n call eax", "what is called reads ecx", "the function called may read it"),
    ("lea ecx, [ebx + 4]\n je reads", "what is called reads ecx", "may be read here, and not as"),    # (a tail jump)
    ("lea eax, [ebx + 4]", "eax is returned", "it is returned"),
    # a moved pointer in an esp slot: an argument of what is called, or lost when esp moves
    ("lea eax, [ebx + 4]\n mov dword ptr [esp + 8], eax\n call writes", "may be an argument", "it is stored"),
    ("lea eax, [ebx + 4]\n mov dword ptr [esp + 8], eax\n xor eax, eax\n sub esp, 8\n add esp, 8", "lost when esp moves",
     "it is stored"),
    ("mov dword ptr [esp + 8], ebx\n call writes\n mov edx, dword ptr [esp + 8]\n test byte ptr [edx + 2], 1", None, None),
    ("mov dword ptr [esp + 8], ebx\n mov edx, dword ptr [esp + 8]\n add edx, esi", "edx is used in a way",
     "something is computed from it"),
    # two paths: one constant offset on each, or none
    ("test ecx, ecx\n je over\n add ebx, 4\nover:\n test byte ptr [ebx + 4], 2", "not at one constant offset",
     "may be read here, and not as"),
    ("next:\n add ebx, 4\n test byte ptr [ebx + 0x20], 1\n jne next", "not at one constant offset",
     "may be read here, and not as"),
    ("mov esi, dword ptr [edx]\nnext:\n add esi, 4\n test byte ptr [esi + 8], 2\n jne next", "the read cannot be placed",
     _MOVED),
    ("test ecx, ecx\n je over\n lea eax, [ebx + 4]\n mov dword ptr [esp + 8], eax\n xor eax, eax\nover:\n"
     " mov edx, dword ptr [esp + 8]\n test byte ptr [edx + 4], 2", "not at one constant offset",
     "may be read here, and not as"),
    ("test ecx, ecx\n je other\n add ebx, 4\n jmp over\nother:\n add ebx, 4\nover:\n test byte ptr [ebx], 2", None, None),
])
def test_a_moved_tile_pointer_is_placed_or_refused(mid, says, plain_says):
    """The occupancy census's rule for a tile pointer that is moved, form by form, in both readings, on hand-assembled
    code (a few milliseconds each; the calls, joins, loops and the esp frame have no room in the patched official
    Path_find of test_thinker_route_resolve.py). None: nothing to refuse."""
    c, _at = _syn_ctx(_TILE.format(mid=mid))
    p = _syn_plain(c.im)
    if says is None:
        assert R._unit_bit_tests(c, SYN_TEXT) == ([], ["+0x1006 `test byte ptr [ebx + 8], 1`: other bits"])
        TP.pointers_followed(p, SYN_TEXT)
        return
    if says == "counted":
        assert len(R._unit_bit_tests(c, SYN_TEXT)[0]) == 1
    else:
        with pytest.raises(R.Fail, match=says):
            R._unit_bit_tests(c, SYN_TEXT)
    with pytest.raises(TP.Unread, match=plain_says):
        TP.pointers_followed(p, SYN_TEXT)


def _syn_plain(im: TI.Image) -> TP.Plain:
    """thinker_plain's reader over the same bytes."""
    import capstone
    p = TP.Plain.__new__(TP.Plain)
    p.img, p.base, p.size_of_image, p.relocs = im.img, im.base, im.size_of_image, set()
    p.text, p._bodies, p._kept = (im.text_lo, im.text_hi), {}, {}
    p._md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    p._md.detail = True
    return p


# ---- the census on ordinary code: no crash, the forms it does not see refused, each rule held (final review, 2026-12-21)
_REALIGNED = ("push edi\n lea edi, [esp + 8]\n mov ebx, dword ptr [edi]\n test byte ptr [ebx + 8], 1\n {mid}\n"
         " xor eax, eax\n xor ecx, ecx\n xor edx, edx\n pop edi\n ret\n")


@pytest.mark.parametrize("mid, hits", [
    ("test byte ptr [edi + 8], 2", 0),                         # the function's own argument: excused (listed)
    ("add edi, 4\n test byte ptr [edi + 4], 2", 1),
    ("mov eax, edi\n add eax, 4\n test byte ptr [eax + 4], 2", 1),
    ("lea eax, [edi + 4]\n test byte ptr [eax + 4], 2", 1),
])
def test_a_moved_argument_pointers_byte_8_is_counted_not_excused(mid, hits):
    """The argument pointer of a realigned frame (`lea edi, [esp + 8]`) is excused as no tile only where it is read
    unmoved: moved by a constant, its byte 8 is a test of the unit bit like any other (the last review, 2026-12-21).
    _unit_bit_tests asks _not_a_tile only of an unmoved base, and _not_a_tile's own reaching-definition chain refuses a
    moved one anyway: either guard alone holds this, so neither has a mutant of its own that this test can kill."""
    c, _at = _syn_ctx(_REALIGNED.format(mid=mid))
    got, other = R._unit_bit_tests(c, SYN_TEXT)
    assert len(got) == hits, (got, other)
    assert any("the function's own stack arguments" in o for o in other) == (hits == 0), other


@pytest.mark.parametrize("first, slot, found", [
    ("mov edx, dword ptr [ebp - 0x4c]", ("ebp", -0x4c), True),
    ("mov edx, dword ptr [ebp - 8]", ("ebp", -8), True),        # a decimal displacement (refused when it was text)
    ("mov edx, dword ptr [ebp + 0x10]", ("ebp", 0x10), True),
    ("mov edx, dword ptr [ebp - 0x50]", ("ebp", -0x4c), False),  # another slot
    ("movzx edx, byte ptr [ebp - 0x4c]", ("ebp", -0x4c), False),
    ("mov edx, dword ptr [ebp + eax - 0x4c]", ("ebp", -0x4c), False),
    ("mov edx, dword ptr fs:[ebp - 0x4c]", ("ebp", -0x4c), False),  # another segment: no frame slot (the last check)
])
def test_the_owner_nibble_test_reloads_the_tile_from_its_own_slot_only(first, slot, found):
    """_owner_nibble_jump with the tile's frame slot as decoded: the reload is matched by base, displacement and width,
    in the stack segment only."""
    c, _at = _syn_ctx(f"{first}\n movzx eax, byte ptr [edx + 2]\n test al, 8\n jne L\n nop\nL:\n ret\n")
    if found:
        assert R._owner_nibble_jump(c, SYN_TEXT, slot)[0] == SYN_TEXT + c.insn(SYN_TEXT).size
    else:
        with pytest.raises(R.Fail, match="no owner-nibble test of the same tile"):
            R._owner_nibble_jump(c, SYN_TEXT, slot)


def _census(mid: str, cells: dict[str, int] | None = None, src: Path | None = None, extra: str = ""):
    """R._unit_bit_tests over _TILE with `{mid}` (ebx a tile pointer: the function reads its byte 8): (hits, other), or
    the Fail's message. `cells`: name -> an engine address, each a relocated dword of the image that `call dword ptr
    [name]` in `mid` calls through (the engine's functions, as Thinker reaches them); `src`: the release source the
    calling conventions are read from; `extra`: more functions, after _TILE's."""
    keystone = pytest.importorskip("keystone", reason="keystone not installed (the synthetic resolver images)")
    at = {name: SYN_BASE + 0x3000 + 4 * k for k, name in enumerate(cells or {})}
    for name, va in at.items():
        mid = mid.replace(f"[{name}]", f"[{va:#x}]")
    code = bytes(keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_32).asm(_TILE.format(mid=mid) + extra,
                                                                         SYN_BASE + SYN_TEXT)[0])
    img = bytearray((bytes(SYN_TEXT) + code + bytes(64)).ljust(0x3000, b"\0") + bytes(64))
    relocs = set()
    for k, va in enumerate((cells or {}).values()):
        struct.pack_into("<I", img, 0x3000 + 4 * k, va)
        cell = struct.pack("<I", SYN_BASE + 0x3000 + 4 * k)
        i = code.find(b"\xff\x15" + cell)
        while i >= 0:
            relocs.add(SYN_TEXT + i + 2)
            i = code.find(b"\xff\x15" + cell, i + 1)
    im = TI.Image(Path("<synthetic>"), "", bytes(img), SYN_BASE, len(img), 0,
                  [(".text", SYN_TEXT, SYN_TEXT + len(code)), (".data", 0x3000, 0x3040)], SYN_TEXT, SYN_TEXT + len(code),
                  relocs, {"fn": SYN_TEXT})
    TI._index(im)
    c = R.Ctx(im, src)
    try:
        return R._unit_bit_tests(c, SYN_TEXT)
    except R.Fail as e:
        return str(e)


_BASE_TEST = "+0x1006 `test byte ptr [ebx + 8], 1`: other bits"


@pytest.mark.parametrize("mid, hits, other", [
    # the items in a register with no byte register (the census crashed on these: a regex with "?" in it)
    ("mov esi, dword ptr [ebx + 8]\n test esi, 4\n xor esi, esi", 0, "items whose tests mask 0x4"),
    ("mov edi, dword ptr [ebx + 8]\n test edi, 2\n xor edi, edi", 1, None),
    ("mov esi, dword ptr [ebx + 8]\n mov ecx, dword ptr [esi + 4]\n xor esi, esi", 0, "a pointer"),
    # ... and spilled to an esp slot whose displacement capstone prints in decimal, or not at all (a TypeError)
    ("mov ecx, dword ptr [ebx + 8]\n mov dword ptr [esp], ecx\n test byte ptr [esp], 4\n xor ecx, ecx", 0,
     "items whose tests mask 0x4"),
    ("mov ecx, dword ptr [ebx + 8]\n mov dword ptr [esp + 4], ecx\n test byte ptr [esp + 4], 2\n xor ecx, ecx", 1, None),
    ("mov ecx, dword ptr [ebx + 8]\n mov dword ptr [esp + 8], ecx\n xor ecx, ecx\n mov edx, dword ptr [esp + 8]\n"
     " test dl, 2\n xor edx, edx", 1, None),
], ids=["esi", "edi", "esi pointer", "[esp]", "[esp + 4]", "[esp + 8] reloaded"])
def test_the_census_reads_items_in_any_register_and_slot(mid, hits, other):
    got = _census(mid)
    assert not isinstance(got, str), got
    assert len(got[0]) == hits and got[1][0] == _BASE_TEST, got
    assert (got[1][1:] == [] if other is None else len(got[1]) == 2 and other in got[1][1]), got


def test_ops_disp_reads_every_spelling_of_a_displacement():
    """capstone prints a displacement below 10 in decimal and none at all for 0: `[esp]`, `[esp + 4]`, `[ebp - 8]`."""
    assert [R._ops_disp(t, b) for t, b in (("dword ptr [esp], eax", "esp"), ("dword ptr [esp + 4], eax", "esp"),
                                           ("eax, dword ptr [ebp - 8]", "ebp"), ("eax, dword ptr [ebp - 0x4c]", "ebp"),
                                           ("eax, dword ptr [ebp + 0x10]", "ebp"), ("eax, dword ptr [esi + 4]", "ebp"))] \
        == [0, 4, -8, -0x4C, 0x10, None]


#: (the code after the tile's first read, what the Fail says): forms the census does not see into, refused by name
_UNSEEN = [
    # a bit test of memory by a register reaches past its operand: bit 0x41 of [tile] is bit 1 of byte 8
    ("mov ecx, 0x41\n bt dword ptr [ebx], ecx", "a bit test of memory by a register"),
    ("mov ecx, 0x41\n bts dword ptr [ebx - 4], ecx", "a bit test of memory by a register"),
    ("mov ecx, 0x41\n btr dword ptr [esp + 4], ecx", "a bit test of memory by a register"),
    # xlatb reads [ebx + al]: no operand says so
    ("mov al, 8\n xlatb\n test al, 2", r"reads \[ebx \+ al\]"),
    # cmpxchg reads its destination register, which the decoder does not mark
    ("cmpxchg ebx, ecx", "ebx is used in a way the census does not follow"),
    ("cmpxchg ecx, ebx", "ebx is used in a way the census does not follow"),
    # every string form, with or without rep
    ("mov esi, ebx\n movsw", "a string instruction"), ("mov esi, ebx\n movsb", "a string instruction"),
    ("mov esi, ebx\n outsd", "a string instruction"), ("mov edi, ebx\n stosd", "a string instruction"),
    ("mov edi, ebx\n insb", "a string instruction"), ("mov esi, ebx\n lodsw", "a string instruction"),
    ("mov edi, ebx\n scasb", "a string instruction"), ("mov esi, ebx\n cmpsd", "a string instruction"),
    ("mov esi, ebx\n rep movsb byte ptr es:[edi], byte ptr [esi]", "a string instruction"),
    # a register the instruction reads without naming it as an operand (cdq reads eax)
    ("lea eax, [ebx + 4]\n cdq", "eax is used in a way the census does not follow"),
    ("lea eax, [ebx + 4]\n mul ecx", "eax is used in a way the census does not follow"),
]


@pytest.mark.parametrize("mid, says", _UNSEEN, ids=[m.split("\n")[-1].strip() for m, _s in _UNSEEN])
def test_a_form_the_census_does_not_see_into_is_refused(mid, says):
    got = _census(mid)
    assert isinstance(got, str) and re.search(says, got), got
    assert re.match(r"\+0x[0-9A-F]+ ", got), got                # (every refusal names the address and the instruction)


@pytest.mark.parametrize("mid", ["movsx ecx, word ptr [ebx + 4]", "movss xmm0, dword ptr [ebx + 4]",
                                 "movsd xmm0, qword ptr [ebx - 8]", "insertps xmm0, xmm1, 0",
                                 "mov ecx, 3\n bt dword ptr [ebx], 3", "bt ecx, edx", "cmpxchg ecx, edx"])
def test_the_forms_like_them_are_no_failure(mid):
    """The controls: a sign-extending load, SSE moves and inserts (`movs*` / `ins*` that are no string instruction), a
    bit test by a constant (it stays inside its operand) or of a register, a cmpxchg of no tile pointer."""
    got = _census(mid)
    assert not isinstance(got, str) and got[0] == [], got


#: the release source a few engine functions are declared in, as Thinker declares them (engine.h): `Type name =
#: (Type)0x<address>;` with `typedef R (__convention *Type)(...)`
_CONVENTIONS = """
typedef int (__cdecl *Fcdecl)(int a);
typedef int (__stdcall *Fstd)(int a);
typedef int (__thiscall *Fthis)(void* This, int a);
typedef int (__fastcall *Ffast)(int a, int b);
typedef int (__vectorcall *Fodd)(int a);
typedef int (*Fplain)(int a);
Fcdecl f_cdecl = (Fcdecl)0x5DC000;
Fstd f_std = (Fstd)0x5DC010;
Fthis f_this = (Fthis)0x5DC020;
Ffast f_fast = (Ffast)0x5DC030;
Fodd f_odd = (Fodd)0x5DC040;
Fplain f_plain = (Fplain)0x5DC050;
Fnowhere f_untyped = (Fnowhere)0x5DC060;
"""


@pytest.fixture(scope="module")
def conventions(tmp_path_factory) -> Path:
    src = tmp_path_factory.mktemp("conventions")
    (src / "engine.h").write_text(_CONVENTIONS, encoding="utf-8")
    return src


def test_engine_calling_conventions_are_read_from_the_release_source(conventions):
    """The registers an engine function takes arguments in, per convention; one the parser does not know (an
    unknown convention, no convention spelled, a type with no typedef) is taken to take all three."""
    c = R.Ctx(TI.Image(Path("<none>"), "", b"", SYN_BASE, 0, 0, [], 0, 0, set(), {}), conventions)
    three = set(TI.CALLER_SAVED)
    assert R._engine_arg_regs(c) == {0x5DC000: set(), 0x5DC010: set(), 0x5DC020: {"ecx"}, 0x5DC030: {"ecx", "edx"},
                                     0x5DC040: three, 0x5DC050: three, 0x5DC060: three}


@pytest.mark.parametrize("va, reg, refused", [
    (0x5DC000, "ecx", False), (0x5DC010, "edx", False), (0x5DC020, "ecx", True), (0x5DC020, "edx", False),
    (0x5DC030, "edx", True), (0x5DC040, "eax", True), (0x5DC050, "ecx", True), (0x5DC060, "edx", True),
    (0x5DC070, "ecx", True),                                    # an engine function the source does not declare
], ids=["cdecl", "stdcall", "thiscall ecx", "thiscall edx", "fastcall edx", "unknown convention", "no convention",
        "unknown type", "undeclared"])
def test_a_moved_tile_pointer_at_an_engine_call_is_refused_when_the_callee_may_read_it(conventions, va, reg, refused):
    got = _census(f"lea {reg}, [ebx + 4]\n call dword ptr [cell]", {"cell": va}, conventions)
    assert isinstance(got, str) == refused, got
    if refused:
        assert f"what is called reads {reg}" in got, got


@pytest.mark.parametrize("mid, says", [
    # a frame slot at or above an address the body takes (lea) or indexes is memory like any other: what is stored
    # there is lost sight of (it may be read through that address), and what is loaded back is a new value
    ("lea eax, [ebx + 4]\n mov dword ptr [esp + 8], eax\n lea ecx, [esp + 4]\n mov edx, dword ptr [esp + 8]\n"
     " test byte ptr [edx + 4], 2", "eax is used in a way the census does not follow"),
    ("lea eax, [ebx + 4]\n mov dword ptr [esp + 8], eax\n mov ecx, dword ptr [esp + edx*4 + 4]\n"
     " mov edx, dword ptr [esp + 8]\n test byte ptr [edx + 4], 2", "eax is used in a way the census does not follow"),
    # ... below them, the slot is followed: the test through it is the test of byte 8 it is
    ("lea eax, [ebx + 4]\n mov dword ptr [esp + 4], eax\n lea ecx, [esp + 8]\n mov edx, dword ptr [esp + 4]\n"
     " test byte ptr [edx + 4], 2\n xor eax, eax", None),
], ids=["above a lea of the frame", "above an indexed frame access", "below (followed)"])
def test_a_slot_at_or_above_a_taken_frame_address_is_not_followed(mid, says):
    got = _census(mid)
    if says is None:
        assert not isinstance(got, str) and len(got[0]) == 1, got
    else:
        assert isinstance(got, str) and says in got, got


def test_an_index_registers_offset_places_the_read():
    """`[tile + q + 8]` with q a value moved by 4 since it was loaded starts 12 bytes past the tile's origin plus q:
    no read of byte 8 is placed there (the index's offset counts, as the base's does)."""
    got = _census("mov ecx, dword ptr [esi]\n add ecx, 4\n test byte ptr [ebx + ecx + 8], 2")
    assert got == ([], [_BASE_TEST]), got
    got = _census("mov ecx, dword ptr [esi]\n test byte ptr [ebx + ecx + 8], 2")
    assert not isinstance(got, str) and len(got[0]) == 1, got


#: a function that passes ecx on to `reads` without reading it itself, and one that sets ecx first
_WRAPPERS = """
wrap:
    push 1
    call reads
    add esp, 4
    ret
wrapw:
    mov ecx, 1
    call reads
    ret
    call wrap
    call wrapw
    ret
"""


@pytest.mark.parametrize("mid, refused", [("lea ecx, [ebx + 4]\n call wrap", True), ("lea ecx, [ebx + 4]\n call wrapw", False),
                                          ("lea ecx, [ebx + 4]\n call reads", True)],
                         ids=["through a wrapper", "a wrapper that sets ecx", "the reader itself"])
def test_a_moved_tile_pointer_passed_on_by_a_callee_is_refused(mid, refused):
    """A callee that does not read ecx itself but calls one that does takes it as an argument all the same (the final
    review's case: +0x10B020 calls +0x10D9B0, which starts `mov ecx, [ecx + 4]`): a call it makes before writing the
    register counts as a read."""
    got = _census(mid, extra=_WRAPPERS)
    assert isinstance(got, str) == refused, got
    if refused:
        assert "what is called reads ecx" in got, got


#: the value loaded from [tile + 8], each way it may leave the census's sight (the rules of _follow_items)
@pytest.mark.parametrize("mid, says", [
    ("mov ecx, dword ptr [ebx + 8]\n call dword ptr [cell]", r"\(as ecx\)"),          # ecx of an engine function
    ("mov ecx, dword ptr [ebx + 8]\n call reads", r"\(as ecx\)"),                     # a callee that reads it
    ("mov eax, dword ptr [ebx + 8]", r"ret.*\(as eax\)"),                             # returned
    ("mov eax, dword ptr [ebx + 8]\n test al, 2\n mov ecx, dword ptr [eax + 4]\n xor eax, eax",   # tested AND an address
     r"\+0x100A mov eax, dword ptr \[ebx \+ 8\]: the value read at \[r \+ 8\] is both tested \(\[2\]\) and used as an "
     "address"),
    ("mov eax, dword ptr [ebx + 8]\n mov dword ptr [esp + 8], eax\n xor eax, eax\n mov ecx, dword ptr [esp + edx*4]",
     r"\(as \[esp \+ 0x8\]\)"),                                                       # its slot read through an index
    ("mov eax, dword ptr [ebx + 8]\n je reads\n xor eax, eax",                        # a jump out of the function
     r"used by \+0x[0-9A-F]+ mov eax, dword ptr \[ecx \+ 4\] \(as eax\)"),
], ids=["engine ecx", "callee reads", "returned", "tested and an address", "slot indexed", "jump out"])
def test_the_items_value_is_refused_where_it_leaves_the_censuss_sight(conventions, mid, says):
    got = _census(mid, {"cell": 0x5DC000}, conventions)
    assert isinstance(got, str) and re.search(says, got), got


def test_keeps_esp_is_proven_from_the_callees_own_returns():
    c, at = _syn_ctx("""
    call leaf
    call leafn
    call leaft
    call leafsw
    call leafmix
    call leaftr
    call eax
    call dword ptr [0x12345678]
    ret
leaf:
    ret
leafn:
    ret 8
leaft:
    jmp leaf
leaftr:
    test eax, eax
    je trdone
    jmp leafn
trdone:
    ret
leafsw:
    cmp eax, 1
    ja swend
    jmp dword ptr [eax*4 + 0x10001f00]
    mov eax, 0x11
    ret
    mov eax, 0x22
swend:
    ret
leafmix:
    test eax, eax
    je mixn
    ret
mixn:
    ret 4
""", table=(0x1F00, [("mov", "eax, 0x11"), ("mov", "eax, 0x22")]))
    calls = [x for x in c.im.insns if x.mnem == "call"]
    assert len(calls) == 8 and len(c.im.case_labels) == 2
    # plain ret: yes.  ret n, a tail jump into another function (alone, or on one path of a callee whose other path
    # returns plainly), one `ret n` among plain rets, a pointer call: no.
    # A switch (`jmp [reg*4 + table]`) stays inside the callee: its cases all return plainly.
    assert [R._keeps_esp(c, x) for x in calls] == [True, False, False, True, False, False, False, False]


#: two calls that pass on the SAME frame slots (zoc_move inlined: mapsq(x, y) then zoc_sea(x, y, ..)): `x` and `y`
#: live in [esp + 0x24] and [esp + 0x28], each stored once and loaded for each call
_TWO_LOADS = """
    sub esp, 0x40
    {store}
    mov dword ptr [esp + 0x28], edx
    {top}
    mov eax, dword ptr [esp + 0x24]
    {x_sa}
    mov dword ptr [esp], eax
    mov edx, dword ptr [esp + 0x28]
    mov dword ptr [esp + 4], edx
    {sa_a}
    call {first}
    {a_y}
    test eax, eax
    je done
    mov eax, dword ptr [esp + 0x24]
    mov dword ptr [esp], eax
    mov edx, dword ptr [esp + {y_slot}]
    mov dword ptr [esp + 4], edx
    call leaf2
done:
    {tail}
    add esp, 0x40
    ret
""" + _LEAVES
_STORE = "mov dword ptr [esp + 0x24], ecx"


@pytest.mark.parametrize("edit, want", [
    ({}, (True, True)),
    # a slot above the two is not the slot; a load is not a write; a frame address above the slot cannot reach it
    ({"a_y": "mov dword ptr [esp + 0x30], ecx"}, (True, True)),
    ({"a_y": "cmp dword ptr [esp + 0x24], ecx"}, (True, True)),
    ({"top": "lea ecx, [esp + 0x2c]"}, (True, True)),
    ({"a_y": "call leaf"}, (True, True)),                     # a call proven to return with esp unchanged
    # the second call loads y from another slot
    ({"y_slot": "0x2c"}, (True, False)),
    # the slot's ONE store sits between the two loads ...
    ({"store": "", "a_y": _STORE}, (False, True)),
    # ... between the first load and its argument store (mapsq got the old value, zoc_sea gets the new one) ...
    ({"store": "", "x_sa": _STORE}, (False, True)),
    # ... or between the first call's argument store and that call
    ({"store": "", "sa_a": _STORE}, (False, True)),
    # a second store of the slot anywhere in the function, on no path between the loads
    ({"tail": "mov dword ptr [esp + 0x24], ebx"}, (False, True)),
    ({"tail": "inc dword ptr [esp + 0x24]"}, (False, True)),
    ({"tail": "mov byte ptr [esp + 0x27], bl"}, (False, True)),
    ({"tail": "movq qword ptr [esp + 0x20], xmm0"}, (False, True)),
    ({"tail": "mov word ptr [esp + 0x27], bx"}, (False, False)),
    # a write of another kind between the loads: through a register, a string store, an unknown instruction
    ({"a_y": "mov dword ptr [ecx], ebx"}, (False, False)), ({"a_y": "rep stosd dword ptr es:[edi], eax"}, (False, False)),
    ({"a_y": "fxsave [esp + 0x200]"}, (False, False)),
    # esp moves between the loads: the same operand names another slot
    ({"a_y": "push eax\n pop ecx"}, (False, False)), ({"a_y": "sub esp, 4\n add esp, 4"}, (False, False)),
    # a call between the loads that is not proven to return with esp unchanged; the first call itself is one
    ({"a_y": "call leafn"}, (False, False)), ({"a_y": "call leaft"}, (False, False)), ({"a_y": "call ecx"}, (False, False)),
    ({"first": "leafn"}, (False, False)), ({"first": "leaft"}, (False, False)),
    # the frame's address is taken at or below the slot: a callee or a later store could write it unseen (an address
    # above the slot is taken to be written upwards only: [esp + 0x28] can reach y's slot, not x's below it)
    ({"top": "lea ecx, [esp + 0x24]"}, (False, False)), ({"top": "lea ecx, [esp + 0x28]"}, (True, False)),
    ({"top": "lea ecx, [esp + 0x10]"}, (False, False)), ({"tail": "lea ecx, [esp + 0x20]"}, (False, False)),
    ({"top": "mov ecx, esp"}, (False, False)), ({"top": "lea ecx, [esp + ebx*4 + 0x30]"}, (False, False)),
    ({"tail": "add ecx, esp"}, (False, False)), ({"tail": "cmp ecx, esp"}, (False, False)),
], ids=lambda v: (" / ".join(f"{k}={s.replace(chr(10), ';')}" for k, s in v.items()) or "as compiled") if isinstance(v, dict) else "")
def test_two_loads_of_one_frame_slot_are_the_same_value_only_when_nothing_can_change_it(edit, want):
    f = {"store": _STORE, "top": "", "x_sa": "", "sa_a": "", "first": "leaf", "a_y": "", "y_slot": "0x28", "tail": "", **edit}
    c, at = _syn_ctx(_TWO_LOADS.format(**f))
    a = at("call", n=0)
    b = [x.addr for x in c.im.insns if x.mnem == "call" and c.im.call_target(x.addr) == at("ret", n=2)][0]
    assert c.im.starts == [SYN_TEXT, at("ret", n=1), at("ret", n=2), at("ret", "8"), at("jmp")] and a < b < at("ret", n=0)
    assert (R._same_arg(c, SYN_TEXT, a, b, 0), R._same_arg(c, SYN_TEXT, a, b, 1)) == want


def test_way_2_stands_on_mov_ebp_esp_being_a_frame_address():
    """_takes_frame_address sees a frame address formed from esp, not one formed through the frame pointer: the `lea
    ecx, [ebp - 0x1c]` below IS the address of the slot both calls load ([esp + 0x24]), handed to a callee between
    the two loads, and by itself it is not flagged. What keeps _same_arg's way 2 from calling the two loads equal is
    that the frame's own setup, `mov ebp, esp`, is flagged (esp read as a register operand), so every ebp-frame
    function is rejected. This test fails if that ever stops being so while ebp-formed addresses are still unseen
    (thinker_resolve._ebp_frame, RELIANCE)."""
    ebp = """
    push ebp
    mov ebp, esp
    sub esp, 0x40
    mov dword ptr [esp + 0x24], ecx
    {take}
    mov eax, dword ptr [esp + 0x24]
    mov dword ptr [esp], eax
    call leaf
    mov dword ptr [esp + 4], ecx
    call leaf
    mov eax, dword ptr [esp + 0x24]
    mov dword ptr [esp], eax
    call leaf2
    leave
    ret
""" + _LEAVES
    for take in ("lea ecx, [ebp - 0x1c]", "mov ecx, ebp", "lea ecx, [esp + 0x24]"):
        c, at = _syn_ctx(ebp.format(take=take))
        a, b = at("call", n=0), at("call", n=2)
        assert c.im.call_target(b) == at("ret", n=2) and c.arg_value_def(a, 0).addr != c.arg_value_def(b, 0).addr
        setup = c.im.insn_at(at("mov", "ebp, esp"))
        taken = c.im.insn_at(at(*take.split(" ", 1)))
        sees_ebp_formed = R._takes_frame_address(c, taken, 0x24)
        assert sees_ebp_formed == (take == "lea ecx, [esp + 0x24]"), "ebp-formed frame addresses are now seen: " \
            "re-read _ebp_frame's RELIANCE note and this test"
        # the reliance itself: the setup is flagged for as long as an ebp-formed address is not
        assert R._takes_frame_address(c, setup, 0x24) or sees_ebp_formed, take
        # ... and its effect: the two loads are never called the same value in this function
        assert not R._same_arg(c, SYN_TEXT, a, b, 0), take


def test_the_second_load_must_also_reach_its_store_unchanged():
    """Way 2's last clause, on the joined review's counterexample: the SECOND call's load (into edi) comes first, then
    the slot's one store, then the first call's load -- an incoming-argument slot whose old value the compiler kept
    in a register before reusing the slot. The first call gets the new value and the second the old one. The clauses
    that walk from the first load, the first store and the first call never pass the slot's store; only the walk
    from the second load to its store does. (A mutant without that clause calls this pair equal.)"""
    before = """
    sub esp, 0x40
    {early}
    mov dword ptr [esp + 0x44], ecx
    {late}
    mov eax, dword ptr [esp + 0x44]
    mov dword ptr [esp], eax
    call leaf
    mov dword ptr [esp], edi
    call leaf2
    add esp, 0x40
    ret
""" + _LEAVES
    load = "mov edi, dword ptr [esp + 0x44]"
    for early, late, same in ((load, "", False), ("", load, True)):
        c, at = _syn_ctx(before.format(early=early, late=late))
        a, b = at("call", n=0), at("call", n=1)
        x, y = c.arg_value_def(a, 0), c.arg_value_def(b, 0)
        # both arguments are loads of the one slot, which the function stores exactly once
        assert x.addr == at("mov", "eax, dword ptr [esp + 0x44]") and y.addr == at("mov", "edi, dword ptr [esp + 0x44]")
        assert [(z.mnem, z.ops) for z in c.body(SYN_TEXT) if (R._stack_write(c, z, 0x44, 4, a) or ("",))[0] == "slot"] == \
            [("mov", "dword ptr [esp + 0x44], ecx")]
        assert (y.addr < at("mov", "dword ptr [esp + 0x44], ecx")) == (not same)
        assert R._same_arg(c, SYN_TEXT, a, b, 0) is same, (early, late)


def test_one_defining_instruction_is_the_same_value_only_for_one_execution_and_one_register():
    """The other way two arguments are proven equal: one instruction defines the register both stores read."""
    one = """
    sub esp, 0x40
    {d}
    mov dword ptr [esp], esi
    call leaf
    mov dword ptr [esp], {src}
    call leaf2
    add esp, 0x40
    ret
""" + _LEAVES
    c, at = _syn_ctx(one.format(d="mov esi, dword ptr [ebx + 8]", src="esi"))
    assert R._same_arg(c, SYN_TEXT, at("call", n=0), at("call", n=1), 0)
    # one instruction that defines TWO registers (xchg), each call given a different one: not the same value
    c, at = _syn_ctx(one.format(d="xchg esi, edi", src="edi"))
    assert c.arg_value_def(at("call", n=0), 0).addr == c.arg_value_def(at("call", n=1), 0).addr == at("xchg")
    assert not R._same_arg(c, SYN_TEXT, at("call", n=0), at("call", n=1), 0)
    c, at = _syn_ctx(one.format(d="xchg esi, edi", src="esi"))
    assert R._same_arg(c, SYN_TEXT, at("call", n=0), at("call", n=1), 0)
    # the defining instruction runs AGAIN between the first call and the second call's store: the same instruction,
    # another value
    c, at = _syn_ctx("""
    sub esp, 0x40
    jmp d
sa:
    mov dword ptr [esp], esi
    call leaf
d:
    mov esi, dword ptr [ebx + 8]
    test ecx, ecx
    je sa
    mov dword ptr [esp], esi
    call leaf2
    add esp, 0x40
    ret
""" + _LEAVES)
    a, b = at("call", n=0), at("call", n=1)
    d = at("mov", "esi, dword ptr [ebx + 8]")
    assert c.arg_value_def(a, 0).addr == c.arg_value_def(b, 0).addr == d
    assert not R._same_arg(c, SYN_TEXT, a, b, 0)


# ---- the ports group: the entry of Thinker's own ports, and its slide pointers (5.6.2 on) -------------------------
def test_5_6_2_ports_resolve_with_what_each_hook_stands_on(run562, image562):
    """uimod hooks the ENTRY of Thinker's own Console_human_turn, Console_veh_turn and MapWin_set_center, and
    re-points its slide_show / slide_hide pointers. Each value is found from Thinker's own install (the engine
    entry's write_jump; patch_setup's write of the base screen's vtable slot) and carries what its hook assumes."""
    assert {k: run562.table[k] for k in PORTS_562} == PORTS_562
    by = {it.key: it for it in run562.items}
    assert all(by[k].ok and not by[k].stood_down and by[k].group in PORT_GROUPS_562 for k in PORTS_562)
    for fn, name, site in (("HumanTurn", "Console_human_turn", 0x514050), ("VehTurn", "Console_veh_turn", 0x513B90),
                           ("SetCenter", "MapWin_set_center", 0x46B1F0)):
        it = by[f"ports.k{fn}"]
        assert f"which patch_setup jumps the engine's 0x{site:X} to" in it.anchor
        assert [fn_ for fn_, _kind in image562.install_list[site]] == [it.value], "the engine's entry is jumped here"
        for claim in (f"no other function is a byte-for-byte twin of {name}",
                      "lies in this one body: no inlined or cloned copy of the port exists",
                      f"the release source uses", f"every return of {name} is `ret",
                      f"no jump leaves {name}'s body or re-enters its entry: its only way out is its own `ret`",
                      f"{name} reads ecx before writing it (This) and neither eax nor edx",
                      f"the binary holds no fewer E8 calls of {name} than the release source spells",
                      "its callers treat every call-clobbered register as lost across it"):
            assert claim in it.check, (fn, claim)
        head = by[f"ports.k{fn}Head"]
        assert f"shortest run of whole, movable instructions of at least {R.MIN_DETOUR} bytes" in head.anchor
        assert "nothing relocated in the copied bytes" in head.check
        assert image562.bytes_at(it.value, len(bytes.fromhex(head.value))) == bytes.fromhex(head.value)
    # the direct call sites every entry hook must see (and does: they are E8 calls of the entry itself)
    assert [len(image562.callers(PORTS_562[f"ports.k{f}"])) for f in ("HumanTurn", "VehTurn", "SetCenter")] == [5, 1, 12]
    # hudsync (a) at the entry == the engine's mid-function stub: the opening block is measured
    a = by["at.humanTurnModeRead"]
    assert a.ok and "the block's one call is WorldWin_set_world_map" in a.check
    assert "the block's stores are exactly the engine's own five" in a.check
    assert "the block reads neither MapWin->InVehMode, This->VehID nor MultiplayerActive" in a.check
    # the hover line's entry + exit pair: one read of the dest-line unit, before both overlay calls, nowhere else
    d = by["at.setCenterDestRead"]
    assert d.ok and d.value == 0x821A8 and image562.eng_refs[0x6874C4] == [0x821A8]
    assert "the overlay fill is reached only through that load" in d.check
    assert "draw_my_dest is reached only through that load" in d.check
    assert "a negative value skips both" in d.check
    # the slide pointers: one user each, the call in Thinker's own BaseWin_on_status
    s = by["ports.kBaseWinOnStatus"]
    assert "the slot's only write" in s.check and "vtable slot 0x66A3B8" in s.anchor
    for k, name in (("ports.kSlideShowPtr", "slide_show"), ("ports.kSlideHidePtr", "slide_hide")):
        assert "the pointer has ONE user in the whole DLL, a call inside Thinker's BaseWin_on_status" in by[k].check
        assert f"the release source calls {name} once, as `{name}(win, 0)` in BaseWin_on_status" in by[k].check
        assert "the call passes exactly two stack arguments" in by[k].check


@pytest.mark.parametrize("b", [b for b in BUILDS if b != NEXT])
def test_ports_stand_down_by_version_before_5_6_2(runs, b):
    """Older builds do not call their ports directly (5.5 / 5.6 / 5.6.1 have no such ports at all): the group stands
    down there, so their tables hold none of its keys."""
    run = runs[b]
    assert not set(PORTS_562) & set(run.table)
    assert all("uimod's ports group was written for v5.6.2 and later" in run.stood_down[k] for k in PORTS_562)


_PAD_562 = 0x8223B     # 5 bytes of padding after MapWin_set_center's last return (`lea esi, cs:[esi]`)


@pytest.mark.parametrize("what, poke, keys, why", [
    # a second instruction that reads the dest-line unit: hiding it from set_center alone is no longer the whole story
    ("a second reader of the dest-line unit", (_PAD_562, "A1C4746800", "2E8D742600"), ["at.setCenterDestRead"],
     "code reference to engine 0x6874C4"),
    # something jumps into the bytes the entry hook displaces
    ("a jump into a displaced opening", (_PAD_562, "E991FEFFFF", "2E8D742600"), ["ports.kSetCenterHead"], ""),
    # the opening block of Console_human_turn clears the scenario-editor bit too: hudsync (a) at the entry would then
    # read another GameState than the engine-side stub did
    ("the opening block writes what hudsync (a) reads", (0x69BEA, "81277FFBFFFF", "8127FFFBFFFF"),
     ["at.humanTurnModeRead"], "the block's stores are exactly the engine's own five"),
    # Thinker's slide_show pointer holds slide_hide: two cells hold one function, none the other
    ("a slide pointer holds another function", (0x121824, "70D94500", "40D44500"),
     ["ports.kSlideShowPtr", "ports.kSlideHidePtr"], ""),
    # MapWin_set_center's last `ret 0xC` becomes a tail jump to Thinker's MapWin_focus (+0x822A0, `ret 8`): a leave
    # hook's swapped return address would then be popped by ANOTHER function, with another count of arguments (the
    # Package 2 review's mutant, 2026-12-20; before the check it passed: the body walk stops at another function's
    # entry, and the port's other return is still `ret 0xC`)
    ("a tail jump out of a port", (0x82238, "E963000000909090", "C20C002E8D742600"), ["ports.kSetCenter"],
     "no jump leaves MapWin_set_center's body or re-enters its entry"),
], ids=lambda v: v if isinstance(v, str) and " " in v and len(v) < 60 else "")
def test_5_6_2_a_port_that_breaks_its_hooks_assumption_fails(raw562, what, poke, keys, why):
    """Each entry hook's assumption is a check of its recipe: broken one at a time in memory, the run fails on the
    key that stands on it (and on nothing unrelated)."""
    rva, new, old = poke
    f = _mutated562(_poke(raw562, rva, bytes.fromhex(new), bytes.fromhex(old)))
    for k in keys:
        assert k in f, (what, sorted(f))
        assert why in f[k], (what, f[k])
    assert all(k.startswith(("ports.", "at.humanTurn", "at.setCenter", "fn.")) for k in f), (what, sorted(f))


# ---- the stopping rule: a change to the source the route census rests on is a change to read (owner, 2026-12-21) ----
def test_the_route_source_of_every_pin_that_holds_the_route_group_is_recorded(runs):
    """ROUTE_SOURCE_PINNED holds route_source() of each pinned build whose pin holds the route group, and of no other
    build: what a later re-pin's report compares its release with."""
    holds = {f"v{runs[b].build['version']}" for b in BUILDS
             if R._ver(runs[b].build["version"]) >= R._ver(R.GROUP_SINCE[R.ROUTE])}
    assert set(R.ROUTE_SOURCE_PINNED) == holds == {"v5.6.2"}
    # ... keyed to the committed tables too, not only to BUILDS: a pinned build this file forgot is still held to it
    committed = {p.stem.removeprefix("thinker_sites_") for p in OUT.glob("thinker_sites_v*.json")}
    assert {v for v in committed if R._ver(v[1:]) >= R._ver(R.GROUP_SINCE[R.ROUTE])} == set(R.ROUTE_SOURCE_PINNED)
    for b in BUILDS:
        if f"v{runs[b].build['version']}" in holds:
            assert runs[b].route_source == R.ROUTE_SOURCE_PINNED[f"v{runs[b].build['version']}"], b
            assert "absent" not in runs[b].route_source.values()


def test_a_changed_route_source_body_is_a_change_in_kind(run562):
    """A release whose Path_move differs from the previous pin's -- however the census still counts -- is listed in
    the report's changes in kind for a person to read; the same source is not; a run with no source says it could not
    compare. The 5.6.2 report against its predecessor has no such line: 5.6.1's pin held no route group."""
    import dataclasses
    prev = json.loads((OUT / "thinker_sites_v5.6.2.json").read_text(encoding="utf-8"))
    kind = lambda run: (lambda md: md[md.index("## Changes in kind"):md.index("## Sites")])(R.report_md(run, prev))  # noqa: E731
    assert "`aivis.route` source" not in kind(run562)
    moved = dataclasses.replace(run562, route_source={**run562.route_source, "Path_move": "0" * 16})
    assert "- `aivis.route` source: Path_move changed since v5.6.2 (the census counts the occupancy tests, it does not " \
           "read what each one means): a person must read the release's diff of these bodies before this table is " \
           "pinned (README step 3)" in kind(moved)
    assert "not compared with v5.6.2's (this run read no release source)" in kind(dataclasses.replace(run562, route_source={}))
    before = json.loads((OUT / "thinker_sites_v5.6.1.json").read_text(encoding="utf-8"))
    assert R.route_source_changes(before, moved) == []


def test_a_previous_pin_with_no_recorded_route_source_is_said(run562, monkeypatch):
    """A pin that holds the route group but whose re-pin forgot ROUTE_SOURCE_PINNED: the next re-pin cannot compare, and
    says so instead of passing the stopping rule silently (the last review, 2026-12-21)."""
    prev = json.loads((OUT / "thinker_sites_v5.6.2.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(R, "ROUTE_SOURCE_PINNED", {})
    got = R.route_source_changes(prev, run562)
    assert len(got) == 1 and "v5.6.2's pin holds the route group, but no route source is recorded for it" in got[0], got


@pytest.mark.parametrize("name, edit, moved", [
    ("path.cpp", lambda t: t.replace("int owner = sq->anything_at();", "int owner = sq->anything_at(); owner += 0;", 1),
     {"Path_move"}),
    ("path.cpp", lambda t: t.replace("int veh_owner = sq->veh_who();", "int veh_owner = sq->veh_who(); // a note", 1),
     set()),                                                  # a comment is no change
    ("engine_types.h", lambda t: t.replace("if (items & BIT_VEH_IN_TILE) {", "if (items & (BIT_VEH_IN_TILE|4)) {", 1),
     {"veh_who"}),
    ("engine_enums.h", lambda t: t.replace("BIT_VEH_IN_TILE = 0x2,", "BIT_VEH_IN_TILE = 0x6,", 1), {"BIT_VEH_IN_TILE"}),
    ("engine_enums.h", lambda t: t.replace("BIT_FUNGUS = 0x20,", "BIT_FUNGUS = 0x22,", 1), {"BIT_FUNGUS"}),
    ("engine_enums.h", lambda t: t.replace("BIT_AIRBASE = 0x40000,", "BIT_AIRBASE = 0x40002,", 1), {"BIT_AIRBASE"}),
    ("engine_types.h", lambda t: t.replace("bool is_fungus() {", "bool is_fungus() { (void)0;", 1), {"is_fungus"}),
    ("path.cpp", lambda t: t.replace("int __thiscall Path_zoc_path(", "int __thiscall Path_zoc_path2(", 1),
     {"Path_zoc_path"}),
    ("path.cpp", lambda t: t.replace("int __cdecl zoc_move(int x, int y, int faction_id) {",
                                     "int __cdecl zoc_move(int x, int y, int faction_id) { x += 0;", 1), {"zoc_move"}),
    ("engine_types.h", lambda t: t.replace("int base_who() {", "int base_who() { (void)0;", 1), {"base_who"}),
    ("engine_types.h", lambda t: t.replace("bool is_base() {", "bool is_base() { (void)0;", 1), {"is_base"}),
], ids=["a statement in Path_move", "a comment", "veh_who's test", "the unit bit's value", "the fungus bit's value",
        "the airbase bit's value", "is_fungus", "Path_zoc_path renamed", "zoc_move (inlined into Path_move)", "base_who",
        "is_base"])
def test_route_source_sees_each_body_it_names(src562_copy, image562, name, edit, moved):
    """route_source on an edited copy of the 5.6.2 source: exactly the edited body's digest moves."""
    with _edited(src562_copy, name, edit) as src:
        got = R.route_source(R.Ctx(image562, src))
    pinned = R.ROUTE_SOURCE_PINNED["v5.6.2"]
    assert {n for n in pinned if got[n] != pinned[n]} == moved
    assert (got["Path_zoc_path"] == "absent") == (moved == {"Path_zoc_path"})


# ---- the counter-battery guard: fixes 2 and 3 rest on what Thinker's scan and battle mean (owner 2026-12-23) -----------
def test_the_arty_source_of_the_pin_is_recorded(runs):
    """ARTY_SOURCE_PINNED holds arty_source() of each pinned build whose pin holds fixes 2 and 3 (from 5.6.2), and of no
    other: what a later re-pin's report compares its release with. The bodies were the same in 5.6.1's release (the
    ruling that stood them down there was about 5.6.1's rewrite of the scan, which 5.6.2 kept)."""
    since = R.SOURCE_GUARDS[R.ARTY][2]
    holds = {f"v{runs[b].build['version']}" for b in BUILDS if R._ver(runs[b].build["version"]) >= R._ver(since[1:])}
    assert set(R.ARTY_SOURCE_PINNED) == holds == {"v5.6.2"}
    # ... keyed to the committed tables too, not only to BUILDS: a pinned build this file forgot is still held to it
    committed = {p.stem.removeprefix("thinker_sites_") for p in OUT.glob("thinker_sites_v*.json")}
    assert {v for v in committed if R._ver(v[1:]) >= R._ver(since[1:])} == set(R.ARTY_SOURCE_PINNED)
    for b in BUILDS:
        if f"v{runs[b].build['version']}" in holds:
            assert runs[b].arty_source == R.ARTY_SOURCE_PINNED[f"v{runs[b].build['version']}"], b
            assert "absent" not in runs[b].arty_source.values()
    two = runs["v5.6.2"].arty_source
    assert two == R.ARTY_SOURCE_PINNED["v5.6.2"] and "absent" not in two.values()
    assert set(two) == {n for ns in R.ARTY_SOURCE.values() for n in ns}
    assert runs["v5.6.1"].arty_source == two
    assert all(v == "absent" or v != two.get(k) for k, v in runs["v5.6"].arty_source.items() if k == "action_destroy")


def test_a_changed_arty_source_body_is_a_change_in_kind(run562, runs):
    """A release whose action_destroy (or any other guarded body) differs from the pin's is listed in the report's
    changes in kind for a person to read; the same source is not; a run with no source says it could not compare; a pin
    before 5.6.2 (which held no such hooks) is no comparison. The route guard's lines are the same as before."""
    import dataclasses
    prev = json.loads((OUT / "thinker_sites_v5.6.2.json").read_text(encoding="utf-8"))
    kind = lambda run: (lambda md: md[md.index("## Changes in kind"):md.index("## Sites")])(R.report_md(run, prev))  # noqa: E731
    assert "source:" not in kind(run562)
    moved = dataclasses.replace(run562, arty_source={**run562.arty_source, "action_destroy": "0" * 16,
                                                      "TableRange": "1" * 16})
    line = (f"- `{R.ARTY}` source: action_destroy, TableRange changed since v5.6.2 ({R.SOURCE_GUARDS[R.ARTY][3]}): a "
            "person must read the release's diff of these bodies before this table is pinned (README step 3)")
    assert line in kind(moved)
    assert R.source_guard_changes(prev, moved) == [line[2:]]
    assert R.route_source_changes(prev, moved) == []
    assert f"`{R.ARTY}` source: not compared with v5.6.2's (this run read no release source)" in \
        kind(dataclasses.replace(run562, arty_source={}))
    before = json.loads((OUT / "thinker_sites_v5.6.1.json").read_text(encoding="utf-8"))
    assert R.source_guard_changes(before, moved) == []


def test_a_previous_pin_with_no_recorded_arty_source_is_said(run562, monkeypatch):
    prev = json.loads((OUT / "thinker_sites_v5.6.2.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(R, "ARTY_SOURCE_PINNED", {})
    got = R.guard_changes(prev, run562, R.ARTY)
    assert len(got) == 1 and "v5.6.2's pin holds the guarded group, but no guarded source is recorded for it" in got[0]


def _nth_value(t: str, name: str, k: int, delta: int) -> str:
    """path.h with the k-th value of table `name` moved by delta."""
    i = t.index(f"const int {name}[] = {{")
    j = t.index("};", i)
    body = t[i:j]
    nums = list(re.finditer(r"-?\d+", body[body.index("{"):]))
    m = nums[k]
    a, b = i + body.index("{") + m.start(), i + body.index("{") + m.end()
    return t[:a] + str(int(m.group()) + delta) + t[b:]


@pytest.mark.parametrize("name, edit, moved", [
    ("veh_action.cpp", lambda t: t.replace("if (stack_id >= 0 && allow_defend_arty(veh_id, stack_id, owner)) {",
                                           "if (stack_id > 0 && allow_defend_arty(veh_id, stack_id, owner)) {", 1),
     {"action_destroy"}),
    ("veh_action.cpp", lambda t: t.replace("static bool allow_defend_arty(int veh_id, int near_stack_id, int owner_id) {",
                                           "static bool allow_defend_arty(int veh_id, int near_stack_id, int owner_id) "
                                           "{ (void)0;", 1), {"allow_defend_arty"}),
    ("veh_action.cpp", lambda t: t.replace("if (stack_id >= 0 && allow_defend_arty(veh_id, stack_id, owner)) {",
                                           "if (stack_id >= 0 && allow_defend_arty(veh_id, stack_id, owner)) { // a note",
                                           1), set()),
    ("veh.cpp", lambda t: t.replace("int __cdecl stack_fix(int veh_id) {", "int __cdecl stack_fix(int veh_id) { (void)0;", 1),
     {"stack_fix"}),
    ("veh.cpp", lambda t: t.replace("void __cdecl veh_skip(int veh_id) {", "void __cdecl veh_skip(int veh_id) { (void)0;", 1),
     {"veh_skip"}),
    ("veh.cpp", lambda t: t.replace("int __cdecl veh_wake(int veh_id) {", "int __cdecl veh_wake(int veh_id) { (void)0;", 1),
     {"veh_wake"}),
    ("veh.cpp", lambda t: t.replace("int __cdecl veh_top(int veh_id) {", "int __cdecl veh_top(int veh_id) { (void)0;", 1),
     {"veh_top"}),
    ("faction.cpp", lambda t: t.replace("bool at_war(int faction1, int faction2) {",
                                        "bool at_war(int faction1, int faction2) { (void)0;", 1), {"at_war"}),
    ("veh_combat.cpp", lambda t: t.replace("int render_tile = (atk_visible || def_visible);",
                                           "int render_tile = (atk_visible && def_visible);", 1),
     {"mod_battle_fight_2:opening"}),
    ("veh_combat.cpp", lambda t: t.replace("add_goal(faction_id_def, AI_GOAL_PREV_DEFEND, 4, tx, ty, -1);",
                                           "add_goal(faction_id_def, AI_GOAL_PREV_DEFEND, 5, tx, ty, -1);", 1), set()),
    ("path.h", lambda t: t.replace("const int MaxTableRange = 8;", "const int MaxTableRange = 7;", 1), {"MaxTableRange"}),
    ("path.h", lambda t: t.replace("const int TableRange[] = {1, 9, 25,", "const int TableRange[] = {1, 9, 26,", 1),
     {"TableRange"}),
    ("path.h", lambda t: _nth_value(t, "TableOffsetX", 100, 1), {"TableOffsetX"}),
    ("path.h", lambda t: _nth_value(t, "TableOffsetY", 288, 1), {"TableOffsetY"}),
    ("veh_combat.cpp", lambda t: t.replace("veh_atk->visibility |= (1 << faction_id_def);",
                                           "veh_atk->visibility |= (2 << faction_id_def);", 1),
     {"mod_battle_fight_2:opening"}),
    ("veh_combat.cpp", lambda t: t.replace("x2 = wrap(veh->x + TableOffsetX[offset]);",
                                           "x2 = wrap(veh->x - TableOffsetX[offset]);", 1), {"mod_battle_fight"}),
], ids=["a statement in action_destroy", "allow_defend_arty", "a comment", "stack_fix", "veh_skip", "veh_wake",
        "veh_top", "at_war", "the battle's opening", "the battle past its opening", "MaxTableRange", "TableRange",
        "a TableOffsetX value", "TableOffsetY's last value", "the opening's end marker", "mod_battle_fight's lookup"])
def test_arty_source_sees_each_body_it_names(src562_copy, image562, name, edit, moved):
    """arty_source on an edited copy of the 5.6.2 source: exactly the edited body's digest moves (a statement of
    mod_battle_fight_2 past the attacker reveal is no part of the opening fix 3 relies on)."""
    with _edited(src562_copy, name, edit) as src:
        got = R.arty_source(R.Ctx(image562, src))
    pinned = R.ARTY_SOURCE_PINNED["v5.6.2"]
    assert {n for n in pinned if got[n] != pinned[n]} == moved


def test_the_entry_record_is_read_at_action_destroys_opening_only():
    """T6: `veh_skip(veh_id); *VehAttackFlags = 0;` counts only as the function's opening statements; the same
    statements later in the body (after the first control statement) are no entry record."""
    class C:
        def __init__(self, body):
            self.b = body

        def source_fn_bodies(self):
            return {"action_destroy": self.b}
    head = "{\n    VEH* veh = &Vehs[veh_id];\n    // a note\n    veh_skip(veh_id);\n    *VehAttackFlags = 0;\n"
    assert R._destroy_zeroes_flags(C(head + "    if (x) { y(); }\n}"))
    assert not R._destroy_zeroes_flags(C("{\n    if (x) { y(); }\n    veh_skip(veh_id);\n    *VehAttackFlags = 0;\n}"))
    assert not R._destroy_zeroes_flags(C("{\n    veh_skip(veh_id);\n    if (x) { *VehAttackFlags = 0; }\n}"))
    assert not R._destroy_zeroes_flags(C("{\n    *VehAttackFlags = 0;\n}")), "the veh_skip goes with it"
    assert not R._destroy_zeroes_flags(C("{\n    // veh_skip(veh_id); *VehAttackFlags = 0;\n}")), "a comment is no code"


def test_the_owner_slot_must_lie_above_the_call_arguments(run562, image562):
    """T4: _esp_slot_defs refuses a slot a callee may write as its own argument."""
    c = R.Ctx(image562, _src562())
    got = {it.key: it.value for it in run562.items}
    ad, s = got["fn.action_destroy"], got["aivis.kBombDefendCall"]
    assert R._most_stack_args(c, ad) == 6
    with pytest.raises(R.Fail, match=r"lies above every call's stack arguments: \[esp\+0x10\] >= 4 x 6"):
        R._esp_slot_defs(c, ad, (s,), 0x10)


# ---- T3: each new recipe of fixes 2 and 3 fails on the one byte it rests on (5.6.2 mutated in memory) --------------
_TO_DB7E3 = (0xDB7E3 - (0xDB9DC + 5)) & 0xFFFFFFFF
_TO_FIGHT = (0xE7970 - (0xDB8DF + 5)) & 0xFFFFFFFF
_TO_MOVE_BODY = (0xE8DD0 - (0xDB8DF + 5)) & 0xFFFFFFFF   # mod_enemy_move's split-off body (GCC)


@pytest.mark.parametrize("what, rva, new, old, key, why", [
    ("the sign test's js becomes jle", 0xDB859, "7E85", "7885", "aivis.kBombDefendCall",
     "its answer's sign is tested at once"),
    ("at_war's fail exit jumps past the next-tile step", 0xDB9DC, "E9" + struct.pack("<I", _TO_DB7E3).hex(), "E9FFFDFFFF",
     "aivis.kBombDefendCall", "a stack with a unit not at war leaves the scan's unit loop"),
    ("a second store reaches the owner slot", 0xDB884, "897C242C", "897C2434", "w.bombDefendOwner",
     "stores to [esp+0x2C] that reach the stack_fix call: 2 matches"),
    ("the firer is loaded from another slot", 0xDB9F3, "8B44245C", "8B442460", "w.bombDefendFirer",
     "loads action_destroy's own veh_id parameter"),
    ("a second mod_battle_fight call", 0xDB8DF, "E8" + struct.pack("<I", _TO_FIGHT).hex(), "E8AC67FEFF", "aivis.kDuelCall",
     "mod_battle_fight calls in action_destroy (by control flow, cold parts too): 2 matches"),
    ("the clamp's bound is 9", 0xDB79F, "BA09000000", "BA08000000", "aivis.kMaxTableRange",
     "is clamped right before it"),
    ("the clamp's floor is 0", 0xDB7AC, "BA00000000", "BA01000000", "aivis.kMaxTableRange",
     "is clamped right before it"),
    ("a type-15 call where the scan is allow_defend_arty's", 0xDB8D0, "C74424040F000000", "C744240401000000",
     "aivis.kBombScanCall", "the binary agrees: action_destroy makes no call whose 2nd argument is the constant 15"),
    # T1 (review 2026-12-23): mod_battle_fight's Y read with another value of the index register than its X read
    ("the fight's index register redefined between its two reads", 0xE799A, "89C690", "890424", "aivis.kTableOffsetX",
     "one index register and one value of it"),
    # L-c (round-4 review): another reference to a fight table copy (here a plain read of TableOffsetX's address)
    ("the fight reads a table copy another way", 0xE7986, "031DA0F54371", "031DF4194271", "aivis.kTableOffsetX",
     "refers to its TableOffsetX / Y copies only at those indexed reads"),
    # L4 (round-5 review): a reference biased outside the copy (TableOffsetX - 2: within the reach, 0x10 on 5.6.2;
    # the round-7 cases below test_a_reference_near_a_fight_table_copy_refuses hold the rest of it)
    ("the fight reads a table copy through a biased base", 0xE7986, "031D9EF54371", "031DF4194271",
     "aivis.kTableOffsetX", "refers to its TableOffsetX / Y copies only at those indexed reads"),
    # the single-player attack flags (owner 2026-12-24): mod_enemy_veh's network-only store and the reach of its entry
    ("mod_enemy_veh's store is no longer network-only", 0xE91FE, "9090", "741C", "aivis.kModEnemyVeh",
     "the store is skipped by a `je` on *MultiplayerActive"),
    ("mod_enemy_veh stores 2", 0xE9216, "C70002000000", "C70003000000", "aivis.kModEnemyVeh",
     "stores of 3 through the VehAttackFlags cell in mod_enemy_veh: 0 matches"),
    ("mod_enemy_move's body called from action_destroy", 0xDB8DF, "E8" + struct.pack("<I", _TO_MOVE_BODY).hex(),
     "E8AC67FEFF", "aivis.kModEnemyVeh", "comes from mod_enemy_veh or that body"),
], ids=lambda v: v if isinstance(v, str) and " " in v and len(v) < 70 else "")
def test_t3_a_broken_assumption_of_fixes_2_and_3_fails(raw562, what, rva, new, old, key, why):
    f = _mutated562(_poke(raw562, rva, bytes.fromhex(new), bytes.fromhex(old)), only=key)
    assert key in f, (what, sorted(f))
    assert why in f[key], (what, f[key])


# ---- the attack flags' coverage (round-8 review L2): each rule fires on its own ------------------------------------
# 5.6.2: mod_enemy_veh 0xE91E0; mod_enemy_move's entry 0xE91B0 and body 0xE8DD0; its fighting callees combat_move
# 0x8E440 (its artillery branch's mod_battle_fight call at 0x91A2F) and mod_alien_move 0xE7CE0; mod_battle_fight
# 0xE7970, mod_battle_fight_2 0xE18F0. 0xDB8DF is a 5-byte call in action_destroy that the mutations re-aim.
_AF = "aivis.kModEnemyVeh"


def _e8(at: int, to: int) -> str:
    return "E8" + struct.pack("<i", to - (at + 5)).hex()


def _af_why(f: dict) -> str:
    assert _AF in f, sorted(f)
    return f[_AF]


@pytest.mark.parametrize("what, rva, new, old, why", [
    ("a call of mod_enemy_move's entry", 0xDB8DF, _e8(0xDB8DF, 0xE91B0), "E8AC67FEFF",
     "nothing calls mod_enemy_move's entry"),
    ("combat_move no longer calls mod_battle_fight", 0x91A2F, _e8(0x91A2F, 0xE18F0), _e8(0x91A2F, 0xE7970),
     "as many functions called from mod_enemy_move's body call mod_battle_fight as the source's 2"),
    ("a tail jump to combat_move from action_destroy", 0xDB8DF, "E9" + _e8(0xDB8DF, 0x8E440)[2:], "E8AC67FEFF",
     "no jump reaches mod_enemy_veh, mod_enemy_move's entry or body or its fighting callees"),
], ids=lambda v: v if isinstance(v, str) and " " in v and len(v) < 70 else "")
def test_an_attack_flags_coverage_rule_fires_on_its_own(raw562, what, rva, new, old, why):
    got = _af_why(_mutated562(_poke(raw562, rva, bytes.fromhex(new), bytes.fromhex(old)), only=_AF))
    assert why in got, (what, got)


def test_an_address_of_a_guarded_function_refuses(raw562, image562):
    """A function pointer in data re-aimed at combat_move (one whose old target is an E8 target too, so the function
    starts do not move): the entry could be bypassed through it."""
    im = image562
    r = min(r for r in im.relocs if not im.in_text(r) and im.u32(r) - im.base in im.calls)
    m = _poke(raw562, r, struct.pack("<I", im.base + 0x8E440), struct.pack("<I", im.u32(r)))
    got = _af_why(_mutated562(m, only=_AF))
    assert "no address of mod_enemy_veh, mod_enemy_move's entry or body or its fighting callees" in got, got
    assert f"{r:X}" in got.upper(), got


def test_an_unknown_caller_of_mod_battle_fight_refuses(raw562, image562):
    """A call in break_treaty re-aimed at mod_battle_fight: a fight outside mod_enemy_veh's coverage that sets no flags
    of its own."""
    im = image562
    bt = im.installs[0x55F770]
    s = next(x.addr for x in im.func_insns(bt) if x.mnem == "call" and im.img[x.addr] == 0xE8 and x.size == 5)
    got = _af_why(_mutated562(_poke(raw562, s, bytes.fromhex(_e8(s, 0xE7970)), bytes(im.img[s:s + 5])), only=_AF))
    assert "every call of mod_battle_fight and mod_battle_fight_2 in thinker.dll is inside" in got, got
    assert f"{s:X}" in got.upper(), got


# ---- the attack flags' engine census (round-9 review M1, M2, L3) ---------------------------------------------------
# Run on the build uimod is pinned to (thinker_source_pin.TAG), not a named one, so a re-pin is measured too. It reads the
# clean exe, so it is a test and not part of the re-pin (a pinned build resolves without reading the game folder, and
# its table file says so: test_an_official_build_resolves_without_reading_the_game_folder). Absent game files skip it,
# and fail it under LONGEVITY_REQUIRE_E2E. One walk per run: the graph is the exe's and the source's (R._ENGINE_GRAPH
# keeps it), and every test here is one xdist unit with its own light fixture (the pinned build alone, resolved once:
# ~14 s with its source parse, not the module's four builds, ~40 s), so the walk (~11 s: the bypass pass, one decode
# of the exe) is made once per run; each test judges it (measured 2026-12-24: the unit ~27 s, the walk's judges
# 0.2-2 s each).
CENSUS = pytest.mark.xdist_group("attack_engine_census")


@pytest.fixture(scope="session")
def pin_census():
    """(the pinned build's tag, its bytes, its image, the values its run found) -- or a skip / failure without the
    clean game files."""
    import thinker_overlap as TO
    try:
        TO.clean_exe(), TO.load_pracx()
    except TO.GameFileError as e:
        msg = f"the clean game files: {e}"
        if os.environ.get("LONGEVITY_REQUIRE_E2E"):
            pytest.fail(msg + " -- LONGEVITY_REQUIRE_E2E is set, so this is a failure, not a skip.")
        pytest.skip(msg)
    b = SP.TAG
    assert b in BUILDS, f"uimod is pinned to {b}, which this module does not resolve: add it to BUILDS"
    _need(_dll(b), f"the official thinker.dll {b}")
    raw = _dll(b).read_bytes()
    im, run = _resolved(b, lambda: TI.load_bytes(raw, _dll(b)))
    got = {it.key: it.value for it in run.items if it.ok}
    assert "aivis.kModEnemyVeh" in got, f"the pinned build {b} resolves no attack flags: decide whether the census applies"
    return b, raw, im, got


def _pin_census_ctx(pin, im: TI.Image | None = None):
    """(a Ctx of the pinned build holding its run's values, the coverage test) -- im: the build's bytes changed."""
    b, _raw, im0, got = pin
    c = R.Ctx(im or im0, _src(b))
    c.got = dict(got)
    cover = R._attack_sets(c, got["aivis.kModEnemyVeh"])[-1]
    return c, (lambda s: s in cover)


@CENSUS
def test_the_pins_engine_fights_are_accounted_for(pin_census):
    """Every battle_fight / battle_fight_2 call in terranx.exe that runs under the pinned build is reached only from
    mod_enemy_veh's coverage (on 5.6.2: engine enemy_move, through mod_enemy_move's fallback cell) or is named: the
    network handler, and the hint query (round-8 review M1)."""
    c, inside = _pin_census_ctx(pin_census)
    assert R._engine_fight_census(c, inside) == []


@CENSUS
def test_an_unnamed_engine_fight_path_refuses(pin_census, monkeypatch):
    """Console_give_hints taken off the named list: Thinker's own Console_veh_turn calls it through a cell from outside
    mod_enemy_veh's coverage, and it reaches engine enemy_move's battle_fight call."""
    c, inside = _pin_census_ctx(pin_census)
    monkeypatch.setattr(R, "ATTACK_ENGINE_NAMED", {k: v for k, v in R.ATTACK_ENGINE_NAMED.items() if k != 0x511BB0})
    bad = R._engine_fight_census(c, inside)
    assert bad and any("0x511BB0" in b and "from outside the coverage" in b for b in bad), bad


@CENSUS
@pytest.mark.parametrize("what, field, fake, why", [
    # a `mov reg, offset` into the middle of engine enemy_move (a function pointer to any byte of a reached chunk)
    ("code takes an address inside a reached chunk", "code_refs", (0x52ED27, "mov eax, 0x56d4e8"),
     "code takes an address inside it"),
    ("a dword holds a reached chunk's first byte", "start_abs", 0x6A0000, "is address-taken"),
], ids=lambda v: v if isinstance(v, str) and " " in v and len(v) < 70 else "")
def test_an_engine_address_taken_refuses(pin_census, what, field, fake, why):
    """M2 (round-9 review), fake cases on the walked graph: an address inside engine enemy_move taken by code, and a
    dword equal to its first byte (the exe has no relocations, so the case is injected, not found)."""
    import copy
    c, inside = _pin_census_ctx(pin_census)
    g = copy.deepcopy(R._engine_graph(c))
    g["chunks"][R.VA_ENEMY_MOVE][field] = [fake]
    bad = R._engine_verdict(c, g, inside)
    assert any(why in b and "0x56B5B0" in b for b in bad), (what, bad)


@CENSUS
def test_thinkers_other_uses_of_a_reached_chunk_refuse(pin_census):
    """M2 (round-9 review): thinker.dll reaching engine enemy_move from outside the coverage in the two forms besides
    `call [cell]` -- `mov eax, [cell]` (a relocated load of Thinker's enemy_move cell, then a call through eax) and
    the address as an immediate (`mov eax, 0x56b5b0`) -- each its own entry. One changed image for both."""
    b, raw, im0, _got = pin_census
    c0, inside0 = _pin_census_ctx(pin_census)
    cell = next(a for a in R._thinker_engine_refs(c0)[1][R.VA_ENEMY_MOVE])
    # two instructions outside the coverage: an `A1 abs32` load (its operand relocated) and a `B8 imm32`
    ld = next(x.addr for x in im0.insns if im0.img[x.addr] == 0xA1 and x.size == 5 and x.addr + 1 in im0.relocs
              and not inside0(x.addr))
    mv = next(x.addr for x in im0.insns if im0.img[x.addr] == 0xB8 and x.size == 5 and not inside0(x.addr)
              and x.addr not in range(ld - 8, ld + 8))
    m = _poke(raw, ld + 1, struct.pack("<I", im0.base + cell), bytes(im0.img[ld + 1:ld + 5]))
    m = _poke(m, mv + 1, struct.pack("<I", R.VA_ENEMY_MOVE), bytes(im0.img[mv + 1:mv + 5]))
    c, inside = _pin_census_ctx(pin_census, TI.load_bytes(m, _dll(b)))
    bad = [x for x in R._engine_fight_census(c, inside) if "refers to engine 0x56B5B0" in x]
    assert len(bad) == 1 and f"+0x{ld:X} (cell" in bad[0] and f"+0x{mv:X} (immediate 0x56B5B0)" in bad[0], bad


@CENSUS
def test_an_engine_address_argument_to_a_non_helper_refuses(pin_census):
    """Round-10 re-check L-b: `mov dword ptr [esp], <engine enemy_move>` counts as a patch site argument only when
    the next call is a measured patch helper; the same store before another call (here one outside the coverage that
    passes some other constant) refuses."""
    b, raw, im0, _got = pin_census
    c0, inside0 = _pin_census_ctx(pin_census)
    helpers = R._patch_helpers(c0)
    st = next(x.addr for i, x in enumerate(im0.insns)
              if x.mnem == "mov" and im0.img[x.addr:x.addr + 3] == b"\xC7\x04\x24" and x.size == 7
              and not inside0(x.addr) and R._next_call(c0, i) not in helpers | {None})
    m = _poke(raw, st + 3, struct.pack("<I", R.VA_ENEMY_MOVE), bytes(im0.img[st + 3:st + 7]))
    c, inside = _pin_census_ctx(pin_census, TI.load_bytes(m, _dll(b)))
    bad = [x for x in R._engine_fight_census(c, inside) if "refers to engine 0x56B5B0" in x]
    assert len(bad) == 1 and f"+0x{st:X} (immediate 0x56B5B0)" in bad[0], bad


@CENSUS
def test_the_census_reads_the_exe_decoded_in_step(pin_census):
    """Round-10 re-check M-a / L-a, on the real exe: a stray E8 byte is no chunk start -- 0x567B94, the second byte of
    `xor ecx, ecx` inside air_power, "called" from stray bytes at 0x5677A8 in dead alien_move -- so air_power's three
    battle_fight_2 calls sit in its own chunk from its entry; and every call or jump target of the decode is an
    instruction of it but one (the sweep restarted at each, switch tables read as data)."""
    import thinker_overlap as TO
    c, _inside = _pin_census_ctx(pin_census)
    g = R._engine_graph(c)
    code = R._ENGINE[TO.clean_exe().checked["md5"]][1]
    dec = R._exe_decode(code)
    assert 0x567B94 in code.calls and 0x567B94 not in dec["starts"]
    assert {s for s in g["sinks"] if 0x5678C0 <= s < g["chunks"][0x5678C0]["hi"]} == {0x568B1C, 0x5697AC, 0x56A2E2}
    off = [t for t in list(dec["calls"]) + list(dec["jumps"]) if not dec["size"][t - code.lo]]
    assert len(off) <= 1, [hex(t) for t in off]


@CENSUS
def test_a_changed_exe_copy_cannot_hide_a_fight_or_an_address(pin_census):
    """Round-10 re-check M-a, L-c, on a changed copy of the real exe (the clean file is untouched): a stray E8 planted
    inside another instruction's operand, aimed into engine enemy_move just before its battle_fight call (0x56FB56),
    starts no chunk -- the fight stays in enemy_move's chunk, entered from its entry; and a `mov eax, 0x56d4e8` planted
    in other code is found by the sweep itself (not injected into the graph) and refuses."""
    import thinker_overlap as TO
    c, inside = _pin_census_ctx(pin_census)
    clean = TO.clean_exe()
    code0 = R._ENGINE[clean.checked["md5"]][1]
    size = R._exe_decode(code0)["size"]
    lo = code0.lo
    def first(opcode: bytes, n: int, after: int) -> int:
        a = after
        while not (size[a - lo] == n and bytes(code0.code[a - lo:a - lo + len(opcode)]) == opcode):
            a += 1
        return a
    data = bytearray(clean.data)
    put = lambda va, bs: data.__setitem__(slice(clean.res.to_file_offset(va), clean.res.to_file_offset(va) + len(bs)), bs)
    st = first(b"\xC7\x45", 7, 0x401000)                 # mov dword ptr [ebp + d8], imm32: E8 at +2, rel32 = the imm
    put(st + 2, b"\xE8" + struct.pack("<i", 0x56FB56 - (st + 7)))
    mv = first(b"\xB8", 5, st + 7)                         # mov eax, imm32
    put(mv + 1, struct.pack("<I", 0x56D4E8))
    code = TO.CodeIndex(TO.Image(clean.path, bytes(data)))
    assert 0x56FB56 in code.calls and st + 2 in code.calls[0x56FB56]       # the raw scan sees the fake start
    g = R._engine_graph(c, code)
    assert 0x56FB56 not in g["chunks"] and 0x56FB6D in g["sinks"]
    assert R.VA_ENEMY_MOVE in g["chunks"] and g["chunks"][R.VA_ENEMY_MOVE]["hi"] > 0x56FB6D
    bad = R._engine_verdict(c, g, inside)
    assert any("code takes an address inside it" in b and f"0x{mv:X}" in b for b in bad), bad


@pytest.mark.parametrize("what, name, edit, why", [
    ("the store is no longer network-only", "veh_turn.cpp",
     lambda t: re.sub(r"if \(\*MultiplayerActive\) \{(\s*\*VehAttackFlags = 3;)", r"if (1) {\1", t, count=1),
     "mod_enemy_veh's one VehAttackFlags store is"),
    ("a second caller of combat_move", "veh_turn.cpp",
     lambda t: t.replace("    do_all_non_input();", "    do_all_non_input();\n    combat_move(veh_id);", 1),
     "only mod_enemy_veh calls mod_enemy_move, and only mod_enemy_move calls combat_move"),
    ("combat_move fights through another name", "move.cpp",
     lambda t: t.replace("mod_battle_fight(", "mod_battle_fight_x("),
     "combat_move is one of mod_enemy_move's callees that call mod_battle_fight"),
], ids=lambda v: v if isinstance(v, str) and " " in v and len(v) < 70 else "")
def test_an_attack_flags_source_rule_fires_on_its_own(raw562, src562_copy, what, name, edit, why):
    with _edited(src562_copy, name, edit) as src:
        got = _af_why(_mutated562(raw562, src=src, only=_AF))
    assert why in got, (what, got)


@pytest.mark.parametrize("table, k", [("aivis.kTableOffsetXAt", 100), ("aivis.kFightOffsetYAt", 7),
                                      ("aivis.kTableRangeAt", 8)])
def test_t3_a_changed_table_dword_fails(raw562, run562, table, k):
    """One dword of a table the scan or the battle reads, changed: path.h's values are no longer there."""
    at = run562.table[table] + 4 * k
    import pefile
    off = pefile.PE(data=raw562, fast_load=True).get_offset_from_rva(at)
    v = struct.unpack_from("<i", raw562, off)[0]
    f = _mutated562(_poke(raw562, at, struct.pack("<i", v + 1), struct.pack("<i", v)), only="aivis.kTableOffsetX")
    assert "aivis.kTableOffsetX" in f
    who = "mod_battle_fight" if "Fight" in table else "action_destroy"
    assert f"tables {who} indexes whose" in f["aivis.kTableOffsetX"] and "0 matches" in f["aivis.kTableOffsetX"], \
        f["aivis.kTableOffsetX"]


def test_t3_the_entry_record_absent_fails_on_a_flags_reference(raw562, run562, image562):
    """_entry_record_absent: the source has no entry record, but the binary's action_destroy references
    VehAttackFlags -- source and binary disagree, so the run fails instead of going Absent."""
    vaf = {it.key: it.value for it in run562.items}["cell.VehAttackFlags"]
    f = _mutated562(_poke(raw562, 0xDB87F, b"\xA1" + struct.pack("<I", image562.base + vaf), bytes.fromhex("A1F4194271")),
                    only="aivis.kDestroySkipCall")
    assert "aivis.kDestroySkipCall" in f and "source and the binary disagree" in f["aivis.kDestroySkipCall"], f


def test_t3_the_defend_absent_fails_without_the_type15_call(raw):
    """_defend_absent (5.6): the source asks stack_check(.., 15, ..), but the binary's call lost its 15: fix 2's
    5.6.2 keys are not Absent, they fail on the missing call."""
    m = _poke(raw["v5.6"], 0xD39C3, bytes.fromhex("C74424040E000000"), bytes.fromhex("C74424040F000000"))
    f = _failed(_mutated_run(m, "v5.6", only="fn.stack_fix"))
    assert "fn.stack_fix" in f and "aivis.kBombScanCall" in f["fn.stack_fix"], f


@pytest.mark.parametrize("what, rva, new, old", [
    ("the bound is 26", 0xD393B, "83FB1A", "83FB19"),
    # a compare with 25 is still there, but the index steps by 2: not the scan's step (T7: any `cmp ..., 0x19` passed)
    ("the index steps by 2", 0xD3938, "83C302", "83C301"),
])
def test_t3_the_tables_absent_fails_without_the_25_bound(raw, what, rva, new, old):
    """_arty_tables' Absent (5.6): the source scans no TableRange, but the binary's scan no longer stops at 25."""
    m = _poke(raw["v5.6"], rva, bytes.fromhex(new), bytes.fromhex(old))
    f = _failed(_mutated_run(m, "v5.6", only="aivis.kTableOffsetX"))
    assert "aivis.kTableOffsetX" in f and "the scan's index steps `add r, 1 ; cmp r, 0x19`" in f["aivis.kTableOffsetX"], f


class _FakeInsn:
    def __init__(self, addr, text):
        self.addr = addr
        self.mnem, _, self.ops = text.partition(" ")


class _FakeCtx:
    """Just enough of a Ctx for _most_stack_args: a straight-line body, assembled (keystone) and read back the way
    the image is read (capstone), so _stack_fx classifies the real bytes."""
    def __init__(self, lines, ret="ret 8", join=None):
        import capstone
        import keystone
        ks = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_32)
        md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
        img, self.insns, a = bytearray(0x1000), [], 0x1000
        for s in lines:
            enc, _ = ks.asm(s, a)
            d = next(md.disasm(bytes(enc), a))
            img += bytes(enc)
            x = _FakeInsn(a, f"{d.mnemonic} {d.op_str}".strip())
            x.size = len(enc)
            self.insns.append(x)
            a += len(enc)
        ctx = self

        class Im:
            _md_detail = None

            def walk(self, at, n):
                i = [x.addr for x in ctx.insns].index(at)
                return ctx.insns[i:i + n]

            def back(self, at, n):
                i = [x.addr for x in ctx.insns].index(at)
                return list(reversed(ctx.insns[max(0, i - n):i]))

            def preds(self, at):
                i = [x.addr for x in ctx.insns].index(at)
                extra = [0x9999] if join is not None and i == join else []     # a jump onto line `join`
                return ([ctx.insns[i - 1].addr] if i else []) + extra

            def call_target(self, at):
                return 0x2000                       # every fake call: one callee, whose only ret is `ret`

            def in_text(self, t):
                return True

            def func_insns(self, t):
                return [_FakeInsn(t, ret)]
        self.im = Im()
        self.im.img = bytes(img)

    def body(self, fn):
        return self.insns

    def text(self, a):
        x = next(y for y in self.insns if y.addr == a)
        return f"{x.mnem} {x.ops}".strip()


_PROLOGUE = ["push ebp", "push edi", "sub esp, 0x2c"]


@pytest.mark.parametrize("what, lines, want", [
    ("each call's own run", ["mov dword ptr [esp + 4], eax", "mov dword ptr [esp], ebx", "call 0x2000"], 2),
    # a store hoisted above a branch: the run before the call misses it, the never-read slot does not
    ("a store hoisted above a branch", ["mov dword ptr [esp + 0x14], eax", "je 0x3000", "mov dword ptr [esp], ebx",
                                        "call 0x2000"], 6),
    # a gap: argument 1 unchanged since an earlier call -- the run stops at it, the slot set does not
    ("a gap in the arguments", ["mov dword ptr [esp], eax", "mov dword ptr [esp + 8], 1", "call 0x2000"], 3),
    # a local read back is no argument: [esp+0x20] would make it 9; the hoisted [esp+8] makes it 3, where the
    # call's own run sees 1 (review 2026-12-23: the old case passed with the fix reverted)
    ("a local read back", ["mov dword ptr [esp + 0x20], eax", "mov dword ptr [esp + 8], ecx", "je 0x3000",
                           "mov dword ptr [esp], ebx", "call 0x2000", "mov ecx, dword ptr [esp + 0x20]"], 3),
    # any first operand [esp+d] is a store, over its width (review 2026-12-23: only `mov` counted)
    ("an x87 qword store", ["fstp qword ptr [esp + 0xc]", "mov dword ptr [esp], ebx", "call 0x2000"], 5),
    ("an SSE xmmword store", ["movdqu xmmword ptr [esp + 0x10], xmm0", "mov dword ptr [esp], ebx", "call 0x2000"], 8),
    # an x87 load of a local is a read, not a store (9 if it were); the hoisted float argument makes it 3
    ("an x87 load of a local", ["fstp dword ptr [esp + 0x20]", "fld dword ptr [esp + 0x20]",
                                "fstp dword ptr [esp + 8]", "je 0x3000", "mov dword ptr [esp], ebx", "call 0x2000"], 3),
    # widths come from _PTR_WIDTH (round-4 review M1): an x87 extended store fills three slots (0xc..0x17)
    ("an x87 xword store", ["fstp tbyte ptr [esp + 0xc]", "mov dword ptr [esp], ebx", "call 0x2000"], 6),
    ("an SSE qword store", ["movq qword ptr [esp + 0x10], xmm0", "mov dword ptr [esp], ebx", "call 0x2000"], 6),
    # a wide read hides only the slot it starts at: [esp+0x14] stays counted (the safe direction; 1 otherwise)
    ("a wide read over a stored slot", ["mov dword ptr [esp + 0x14], eax", "fld qword ptr [esp + 0x10]",
                                        "mov dword ptr [esp], ebx", "call 0x2000"], 6),
    # a callee-clean call's re-balance right after it is no esp move of the body's own
    ("a callee-clean re-balance", ["mov dword ptr [esp + 4], eax", "mov dword ptr [esp], ebx", "call 0x2000",
                                   "sub esp, 8", "mov dword ptr [esp], ebx", "call 0x2000"], 2),
])
def test_most_stack_args_counts_conservatively(what, lines, want):
    """T4 (review 2026-12-23): the count can no longer only under-count."""
    assert R._most_stack_args(_FakeCtx(_PROLOGUE + lines), 0x1000) == want, what


@pytest.mark.parametrize("line", [
    "push eax", "lea eax, [esp + 0x10]", "mov eax, esp",
    # round-4 review: a store _stack_fx cannot bound (M1), an esp operand with an index (L-a), any esp move but a
    # call's outside the prologue and the return runs (L-b)
    "fnsave [esp]", "fnstenv [esp]", "fxsave [esp]", "bts dword ptr [esp + 8], eax",
    "mov dword ptr [esp + ecx*4 + 8], eax", "mov eax, dword ptr [esp + ecx*4]",
    "pushfd", "pop eax", "sub esp, 8", "add esp, 4",
])
def test_most_stack_args_fails_closed(line):
    with pytest.raises(R.Fail, match="cannot be counted"):
        R._most_stack_args(_FakeCtx(_PROLOGUE + [line, "mov dword ptr [esp], eax", "call 0x2000"]), 0x1000)


class _DefCtx:
    """reg_def / text for _one_index_value: `defs` maps a read site to the instruction defining its register."""
    def __init__(self, defs, texts):
        self.defs, self.texts = defs, texts

    def reg_def(self, a, r):
        return _FakeInsn(self.defs[a], self.texts[self.defs[a]])

    def text(self, a):
        return self.texts[a]


_ARG = "mov esi, dword ptr [esp + 0x44]"


@pytest.mark.parametrize("what, reads, defs, want", [
    ("one value at every site", [(0x10, "esi"), (0x20, "esi"), (0x30, "esi")], {0x10: 0x1, 0x20: 0x1, 0x30: 0x1}, True),
    # N2 (review 2026-12-23): a later read site with another definition of the register
    ("a later site redefined", [(0x10, "esi"), (0x20, "esi"), (0x30, "esi")], {0x10: 0x1, 0x20: 0x1, 0x30: 0x2}, False),
    ("two registers", [(0x10, "esi"), (0x20, "edi")], {0x10: 0x1, 0x20: 0x1}, False),
])
def test_every_fight_read_site_sees_one_index_value(what, reads, defs, want):
    """mod_battle_fight's table reads (5.6.2 has one per table) must all see one definition of one register, loaded
    from its 2nd argument -- every site, not only the first of each table."""
    c = _DefCtx(defs, {0x1: _ARG, 0x2: "mov esi, eax"})
    assert R._one_index_value(c, reads, 0x44) is want, what


# L2 (round-5 review): the callee-clean re-balance allowance refuses what it must
_REBAL = ["mov dword ptr [esp + 4], eax", "mov dword ptr [esp], ebx", "call 0x2000", "sub esp, 8",
          "mov dword ptr [esp], ebx", "call 0x2000"]


@pytest.mark.parametrize("what, ret, join", [
    ("the callee pops another count", "ret 0xc", None),
    ("a cdecl callee (plain ret)", "ret", None),
    ("the sub is also a jump target", "ret 8", len(_PROLOGUE) + 3),
])
def test_most_stack_args_refuses_a_false_rebalance(what, ret, join):
    with pytest.raises(R.Fail, match="moves esp inside the body"):
        R._most_stack_args(_FakeCtx(_PROLOGUE + _REBAL, ret=ret, join=join), 0x1000)


def test_most_stack_args_judges_the_entry_like_the_body():
    """L3 (round-5 review): only callee-saved pushes, `mov ebp, esp` and the frame's sub esp are the prologue; a push
    of an argument in the first instructions is no prologue (it moves esp inside the body)."""
    with pytest.raises(R.Fail, match="moves esp inside the body"):
        R._most_stack_args(_FakeCtx(["push ebx", "mov eax, dword ptr [esp + 8]", "push eax", "call 0x2000",
                                     "add esp, 4", "pop ebx", "ret"]), 0x1000)
    assert R._most_stack_args(_FakeCtx(["push ebp", "mov ebp, esp", "push esi", "sub esp, 0x10",
                                        "mov dword ptr [esp], eax", "call 0x2000", "add esp, 0x10", "pop esi",
                                        "pop ebp", "ret"]), 0x1000) == 1


@pytest.mark.parametrize("line, why", [
    ("lea esp, [esp + 0x10]", None),                       # a return run's lea esp passes
    ("mov eax, dword ptr [esp - 4]", "addresses below esp"),
    ("mov eax, dword ptr fs:[esp + 8]", "segment override"),   # (keystone drops a redundant ss: / ds: on esp)
])
def test_most_stack_args_names_what_it_cannot_read(line, why):
    body = _PROLOGUE + ["mov dword ptr [esp], eax", "call 0x2000", line, "pop edi", "pop ebp", "ret"]
    if why is None:
        assert R._most_stack_args(_FakeCtx(body), 0x1000) == 1
    else:
        with pytest.raises(R.Fail, match=why):
            R._most_stack_args(_FakeCtx(body), 0x1000)


def test_a_segment_override_operand_text_fails_with_its_name():
    """`ss:[esp + d]` as capstone would spell it with the prefix kept (no assembler keeps a redundant ss: on esp, so
    the classifier is fed the text)."""
    with pytest.raises(R.Fail, match="segment override"):
        R._esp_operand_slots("dword ptr ss:[esp + 8]", "mov eax, dword ptr ss:[esp + 8]")


def test_a_frame_displacement_does_not_widen_the_table_span():
    """Round-6 review: the displacement floor of the fight-table reach is the largest NON-frame displacement; an
    argument load [esp + 0x50] can never bias a table base, and must not widen the reach over a neighbouring table."""
    c = _FakeCtx(["mov ecx, dword ptr [esp + 0x50]", "movsx edx, word ptr [ebx + 2]", "ret"])
    assert R._largest_disp(c, 0x1000) == 2
    assert R._largest_disp(_FakeCtx(["mov ecx, dword ptr [esp + 0x50]", "ret"]), 0x1000) == 0


@pytest.mark.parametrize("pre, frame", [("", True), ("mov ebp, ecx", False)], ids=["ebp frame", "frameless"])
def test_an_ebp_displacement_counts_unless_the_frame_is_proven(pre, frame):
    """Round-7 review (low): mod_battle_fight is frameless and keeps its 3rd argument in ebp, so [ebp + d] there
    dereferences a pointer (or adds d to an index): it counts toward the displacement floor unless _ebp_frame proves
    the function keeps an ebp frame, where it is a local."""
    c, _at = _syn_ctx(_EBP.format(pre=pre, mid="mov eax, dword ptr [ebp + 0x60]", callee="leaf", post=""))
    assert (R._ebp_frame(c, SYN_TEXT) is not None) == frame
    assert R._largest_disp(c, SYN_TEXT) == (0 if frame else 0x60)


def test_a_reference_is_measured_from_the_nearest_copy_on_either_side():
    copies = [("X", 0x1000, 0x10), ("Y", 0x2000, 0x10)]
    assert R._copy_distance(0xFFC, copies) == (4, "X", "before")
    assert R._copy_distance(0x1010, copies) == (0, "X", "past")
    assert R._copy_distance(0x1FF0, copies) == (0x10, "Y", "before")
    assert R._copy_distance(0x2008, copies) == (-1, "Y", "inside")
    # a negative displacement is where the CPU puts it, not a positive number near a table
    assert R._numbers("dword ptr [eax + ecx*4 - 0x10], 0x7143f59c") == [0xFFFFFFF0, 0x7143F59C]


# ---- round-7 review (medium, fail-open): the fight-table reach ----------------------------------------------------
# 5.6.2's mod_battle_fight indexes its TableOffsetX copy at 0x13F5A0 (0x484 bytes, its end at 0x13FA24) and its Y copy
# at 0x13F100, and two more tables at 0x13FA80 / 0x13FAC0 (0x5C / 0x9C past X's end). A reference whose +k comes back
# in the index (TableOffsetX[i - 1] = `[esi*4 + X - 4]`) carries no displacement the old span counted.
_X562, _Y562, _XEND562 = 0x7143F5A0, 0x7143F100, 0x7143FA24


def _fight_mutant(raw562, rva, new, old):
    m = _poke(raw562, rva, bytes.fromhex(new), bytes.fromhex(old))
    return R.resolve(_dll(NEXT), _src562(), rulings=NEXT, im=TI.load_bytes(m, _dll(NEXT)),
                     groups=_groups_of("aivis.kTableOffsetX"))


_NEIGHBOUR_C0 = "0304b5c0fa4371"            # 0xE79E0: add eax, [esi*4 + 0x7143fac0] (the table 0x9C past X's end)
_NEIGHBOUR_80 = "0314b580fa4371"            # 0xE79F3: add edx, [esi*4 + 0x7143fa80] (the table 0x5C past X's end)
_DATA_LOAD = "031df4194271"                 # 0xE7986: add ebx, [0x714219f4]


@pytest.mark.parametrize("what, rva, new, old, at", [
    # the finding's own form: TableOffsetX[i - 1], the -1 folded into the displacement, the index from a frame slot
    ("an a[i-1] read of the X copy", 0xE79E0, "0304b5" + struct.pack("<I", _X562 - 4).hex(), _NEIGHBOUR_C0,
     "0x4 before the TableOffsetX copy"),
    ("an a[i-1] read of the Y copy (its low side)", 0xE79E0, "0304b5" + struct.pack("<I", _Y562 - 4).hex(),
     _NEIGHBOUR_C0, "0x4 before the TableOffsetY copy"),
    ("a read 0xC past the X copy's end", 0xE79F3, "0314b5" + struct.pack("<I", _XEND562 + 0xC).hex(), _NEIGHBOUR_80,
     "0xC past the TableOffsetX copy"),
    ("a register loaded with table-4", 0xE7986, "c7c3" + struct.pack("<I", _X562 - 4).hex(), _DATA_LOAD,
     "0x4 before the TableOffsetX copy"),
    # (refused before the fix as well: an immediate table address anywhere but the known reads lies inside a copy)
    ("a register loaded with the table's address", 0xE7986, "c7c3" + struct.pack("<I", _X562).hex(), _DATA_LOAD,
     "inside the TableOffsetX copy"),
    ("a register loaded with an address inside the Y copy", 0xE7986, "c7c3" + struct.pack("<I", _Y562 + 0x100).hex(),
     _DATA_LOAD, "inside the TableOffsetY copy"),
    # mod_battle_fight is frameless (ebp = its 3rd argument): `mov eax, [ebp + 0x60]` raises the reach it needs past
    # the 0x5C neighbour, so the build is refused rather than guessing that ebp is no biased table base
    ("an [ebp + 0x60] dereference in the frameless function", 0xE79B1, "8b456090", "896c2410",
     "0x5C past the TableOffsetX copy"),
], ids=lambda v: v if isinstance(v, str) and " " in v and len(v) < 70 else "")
def test_a_reference_near_a_fight_table_copy_refuses(raw562, what, rva, new, old, at):
    f = _failed(_fight_mutant(raw562, rva, new, old))
    assert "aivis.kTableOffsetX" in f, (what, sorted(f))
    why = f["aivis.kTableOffsetX"]
    assert "refers to its TableOffsetX / Y copies only at those indexed reads" in why and at in why, (what, why)


def test_the_fight_table_reach_is_the_nearest_neighbour(run562):
    """5.6.2 as built: R is 0x5C, the table indexed past the X copy's end; the reach needed is 0x10."""
    chk = {it.key: it for it in run562.items}["aivis.kTableOffsetX"].check
    assert "within 0x10 bytes of either side of one, the larger of 0x10 and its largest non-frame displacement " \
           "(R = 0x5C: its nearest other reference, +0x13FA80, lies 0x5C past the TableOffsetX copy's end)" in chk, chk


@pytest.mark.parametrize("k, ok", [(0x14, True), (0x10, False)])
def test_a_neighbour_read_passes_outside_the_reach(raw562, k, ok):
    """The 0x5C neighbour's read moved to k past the X copy's end: outside the reach (0x10, inclusive) it passes and
    sets R; at it, it is refused."""
    run = _fight_mutant(raw562, 0xE79F3, "0314b5" + struct.pack("<I", _XEND562 + k).hex(), _NEIGHBOUR_80)
    f = _failed(run)
    assert ("aivis.kTableOffsetX" not in f) == ok, f
    if ok:
        chk = {it.key: it for it in run.items}["aivis.kTableOffsetX"].check
        assert f"(R = 0x{k:X}: its nearest other reference, +0x{_XEND562 + k - 0x71300000:X}, lies 0x{k:X} past the " \
               "TableOffsetX copy's end)" in chk, chk


@pytest.mark.parametrize("k, ok", [(0x14, True), (0x10, False)])
def test_a_neighbour_read_passes_outside_the_reach_before_a_copy(raw562, k, ok):
    """The before side, mirroring the past side (round 7b's re-check): the 0x5C neighbour's read moved to k before the
    Y copy's start (the copy with no table below it): outside the reach (0x10, inclusive) it passes and sets R; at it,
    it is refused."""
    run = _fight_mutant(raw562, 0xE79F3, "0314b5" + struct.pack("<I", _Y562 - k).hex(), _NEIGHBOUR_80)
    f = _failed(run)
    assert ("aivis.kTableOffsetX" not in f) == ok, f
    if ok:
        chk = {it.key: it for it in run.items}["aivis.kTableOffsetX"].check
        assert f"(R = 0x{k:X}: its nearest other reference, +0x{_Y562 - k - 0x71300000:X}, lies 0x{k:X} before the " \
               "TableOffsetY copy's start)" in chk, chk
    else:
        assert f"0x{k:X} before the TableOffsetY copy" in f["aivis.kTableOffsetX"], f
