r"""The cloak filter's per-turn counters (src\uimod\src\aivisstats_core.h; counted in aivis.cpp / thinkeraivis.cpp,
written from wheel.cpp's message hook through aivis.cpp AiVisStatsPoll).

Why (owner 2026-11-27): section 9 of the 5.6 in-game check list could not be confirmed from uimod.log -- the release
build said only that the filter was installed. Each finished turn now writes one status line (in force, or why not) and
one line per faction with any count: each answer the filter CHANGED, by family.

1. the core, executed (tests\aivisstats_selftest.cpp): counting, the roll at a turn change (on a count or at the
   poll), the queue and its overflow, the main-menu close, the line format;
2. the sources: every family is counted at the point where the filter returns its changed answer, nothing else
   reads the counters (observation only: no decision, no network message, no save), InForceState mirrors Enabled()
   without its side effect, and the poll is wired into the message hook.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "tests"))

import cpp_harness  # noqa: E402

SRC = ROOT / "src" / "uimod" / "src"
SELFTEST = ROOT / "work" / "tests" / "aivisstats_selftest.cpp"
CORE = (SRC / "aivisstats_core.h").read_text(encoding="utf-8").replace("\r\n", "\n")
AIVIS = (SRC / "aivis.cpp").read_text(encoding="utf-8").replace("\r\n", "\n")
TAIVIS = (SRC / "thinkeraivis.cpp").read_text(encoding="utf-8").replace("\r\n", "\n")
WHEEL = (SRC / "wheel.cpp").read_text(encoding="utf-8").replace("\r\n", "\n")

KINDS = re.findall(r"^\s+(k[A-Z]\w+)(?: = 0)?,", CORE.split("enum Kind {")[1].split("kKinds")[0], re.M)


def _body(text: str, head: str) -> str:
    i = text.index(head)
    return text[i:text.index("\n}\n", i)]


@pytest.fixture(scope="module")
def exe():
    if not cpp_harness.have_toolchain():
        pytest.skip("Visual Studio x86 toolchain not available")
    return cpp_harness.build(SELFTEST, "aivisstats_selftest_", "/std:c++17")


def run(exe, script: str) -> list[str]:
    r = subprocess.run([str(exe)], input="\n".join(x.strip() for x in script.strip().splitlines()) + "\n",
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.splitlines()


# ---- 1. the core, executed ----------------------------------------------------------------------------------------

def test_kinds_are_the_families_the_lines_name():
    assert KINDS == ["kEnginePlanner", "kNonAlly", "kStackSearch", "kAllowCombat", "kAtWar", "kPillage", "kAirdropPact",
                     "kBump", "kPath", "kZoc", "kAirdropDivert", "kBombAiHidden", "kBombHumanHidden", "kBombIneligible",
                     "kDuelFought", "kDuelBlocked", "kDuelDeclined", "kHastyAssault", "kHastyAwait"]


def test_a_turn_is_written_when_the_next_one_starts(exe):
    out = run(exe, """
        poll 5
        count 5 3 0
        count 5 3 0
        count 5 3 7
        count 5 1 8
        flush
        dump
        poll 6
        flush
        dump
    """)
    assert out[0] == "turn=5 n=0 dropped=0 stateCalls=1", "nothing is written for the turn still being counted"
    lines = [x[5:] for x in out if x.startswith("LINE ")]
    assert lines[0] == ("[uimod] aivis stats: turn 5: the AI filter was in force (AI Cannot See Cloaked Units: on); "
                        "2 factions with counts below")
    assert lines[1].startswith("[uimod] aivis stats: turn 5 faction 1 (human): planner engine=0 ") and " path_tiles=1 " in lines[1]
    assert lines[2].startswith("[uimod] aivis stats: turn 5 faction 3 (AI): planner engine=2 ") and " bump=1 " in lines[2]
    assert out[-1] == "turn=6 n=0 dropped=0 stateCalls=2"


def test_a_count_after_the_turn_changed_goes_to_the_new_turn(exe):
    """The roll also happens on a count: a decision made after the turn number changed, before the poll noticed,
    is never counted against the finished turn."""
    out = run(exe, """
        poll 5
        count 5 2 9
        count 6 2 9
        count 6 2 9
        poll 6
        poll 7
        flush
    """)
    lines = [x[5:] for x in out if x.startswith("LINE ")]
    assert "turn 5 faction 2 (AI)" in lines[1] and " zoc_removed=1 " in lines[1]
    assert "turn 6 faction 2 (AI)" in lines[3] and " zoc_removed=2 " in lines[3]


def test_the_status_is_the_turn_s_own_and_a_change_is_named(exe):
    """Audit 2026-11-27 (minor): the state was read when the line was written (the next turn's start), not for the
    turn it describes."""
    out = run(exe, """
        poll 3
        state 1
        poll 4
        poll 4
        state 0
        poll 4
        poll 5
        flush
    """)
    lines = [x[5:] for x in out if x.startswith("LINE ")]
    assert lines[0] == ("[uimod] aivis stats: turn 3: the AI filter was in force (AI Cannot See Cloaked Units: on); "
                        "0 factions with counts"), lines[0]
    assert lines[1] == ("[uimod] aivis stats: turn 4: the AI filter was NOT in force: AI Cannot See Cloaked Units is off "
                        "(CHANGED during the turn; last seen: the AI filter was in force (AI Cannot See Cloaked Units: on))"
                        " (path_tiles in a human row, hidden_human, cannot_take_shot, duel, hasty and airdrop_diverted follow "
                        "their own settings and can still count); 0 factions with counts"), lines[1]
    assert "follow their own settings" not in lines[0], "only when the AI filter is not in force"


def test_the_human_label_is_the_turn_s_own(exe):
    out = run(exe, """
        poll 2
        count 2 1 8
        humans 4
        poll 3
        count 3 1 8
        poll 4
        flush
    """)
    lines = [x[5:] for x in out if x.startswith("LINE ")]
    assert "turn 2 faction 1 (human)" in lines[1] and "turn 3 faction 1 (AI)" in lines[3]


def test_a_reload_of_the_same_turn_stands_alone(exe):
    """Audit 2026-11-27 (minor): a load inside a game (no main menu) of the same turn number added two timelines into
    one line. The teardown closes the turn (AiVisStatsGameEnd), the load's desktop_init starts afresh (Restart)."""
    out = run(exe, """
        poll 5
        count 5 3 7
        end
        poll 5
        start
        poll 5
        count 5 3 7
        count 5 3 7
        poll 6
        flush
    """)
    lines = [x[5:] for x in out if x.startswith("LINE ")]
    assert [x for x in lines if "faction 3" in x] == [
        x for x in lines if "turn 5 faction 3 (AI)" in x]
    bumps = [int(x.split(" bump=")[1].split(" ")[0]) for x in lines if "faction 3" in x]
    assert bumps == [1, 2], lines


def test_after_a_teardown_the_poll_reopens_no_turn(exe):
    """Audit 2026-11-27 (minor): after a teardown the game pumps messages with the old turn number before it halts or
    reloads; re-opening that turn wrote a second, empty status line for it."""
    out = run(exe, """
        poll 5
        count 5 3 7
        end
        poll 5
        poll 5
        halt
        dump
        flush
    """)
    lines = [x[5:] for x in out if x.startswith("LINE ")]
    assert out[0] == "turn=-999 n=1 dropped=0 stateCalls=1", "one turn queued, none opened by the polls"
    assert [x for x in lines if ": turn 5: " in x] == [lines[0]] and "1 faction with counts below" in lines[0]


@pytest.mark.parametrize("lift,opens", [("start", True), ("resume", True), ("halt", True), ("count 5 2 9", True),
                                        ("poll 6", False), ("state 1", False)])
def test_what_lifts_the_teardown_seal(exe, lift, opens):
    """A desktop_init (start / resume), the main menu or a counted decision lift it; another turn number alone does not
    (a load can change the turn number before its desktop_init: that would write an empty line for a turn not yet
    played)."""
    out = run(exe, f"""
        poll 5
        end
        {lift}
        poll 5
        dump
    """)
    assert out[-1].startswith("turn=5 ") is opens, out


def test_an_unarmed_teardown_does_not_seal(exe):
    """Audit 2026-11-27 round 3: with no start hook to lift it (prefs.cpp not armed), a seal would cost every later
    turn's status line; the poll re-opens as before."""
    out = run(exe, """
        poll 5
        end_unarmed
        poll 5
        dump
    """)
    assert out[-1].startswith("turn=5 ")


@pytest.mark.parametrize("init,bumps", [("resume", [2]), ("start", [1, 1])])
def test_resume_goes_on_counting_and_restart_splits(exe, init, bumps):
    """A desktop_init inside the same game (the two excluded calls) keeps the turn open; a game start / load closes it
    (audit round 3: neither was executed with a turn open)."""
    out = run(exe, f"""
        poll 5
        count 5 3 7
        {init}
        poll 5
        count 5 3 7
        poll 6
        flush
    """)
    lines = [x[5:] for x in out if x.startswith("LINE ")]
    assert [int(x.split(" bump=")[1].split(" ")[0]) for x in lines if "turn 5 faction 3" in x] == bumps, lines


def test_the_state_is_read_only_when_a_turn_opens(exe):
    out = run(exe, """
        poll 1
        count 1 4 0
        count 1 4 0
        count 1 4 13
        dump
    """)
    assert out[-1].endswith("stateCalls=1"), "the counting path never evaluates the state"


def test_the_main_menu_closes_the_turn(exe):
    out = run(exe, """
        poll 9
        count 9 5 14
        halt
        dump
        flush
    """)
    assert out[0] == "turn=-999 n=1 dropped=0 stateCalls=1"
    lines = [x[5:] for x in out if x.startswith("LINE ")]
    assert "turn 9 faction 5 (AI)" in lines[1] and " duel fought=1 " in lines[1]


def test_the_queue_overflow_is_counted_not_silent(exe):
    script = "\n".join(f"poll {t}" for t in range(1, 12)) + "\ndump\nflush\ndump"
    out = run(exe, script)
    assert out[0] == "turn=11 n=8 dropped=2 stateCalls=11"
    lines = [x[5:] for x in out if x.startswith("LINE ")]
    assert [int(x.split("turn ")[1].split(":")[0]) for x in lines] == list(range(3, 11)), "the oldest gave way"


def test_out_of_range_factions_and_kinds_are_ignored(exe):
    out = run(exe, """
        poll 1
        count 1 8 0
        count 1 -1 0
        count 1 2 19
        count 1 0 0
        poll 2
        flush
    """)
    lines = [x[5:] for x in out if x.startswith("LINE ")]
    assert len(lines) == 2 and "faction 0 (natives)" in lines[1]


# ---- 2. the sources -----------------------------------------------------------------------------------------------

def _stats_calls():
    calls = re.findall(r"\bStat\(([\w\[\]]+), aivisstats::(k\w+)\)", AIVIS)
    calls += re.findall(r"\bAiVisStat\((\w+), aivisstats::(k\w+)\)", TAIVIS)
    tern = re.findall(r"\bStat\([\w\[\]]+, [^;]*?\? aivisstats::(k\w+) : aivisstats::(k\w+)\);", AIVIS)
    # the bombard scan: BombardSkip names the kind, BombardScan counts it (test_the_bombard_scan_counts_only_a_change)
    skip = re.findall(r"aivisstats::(kBomb\w+)", _body(AIVIS, "int BombardSkip(int stack, int actor, int owner)"))
    return [k for _f, k in calls] + [k for pair in tern for k in pair] + skip


def test_every_family_is_counted_somewhere():
    used = set(_stats_calls())
    assert used == set(KINDS), set(KINDS) ^ used


def test_the_engine_planner_counts_at_its_four_primitives():
    for head in ("int __cdecl WrapVehAt(", "int __cdecl WrapVehWho(", "int __cdecl WrapAnythingAt(", "int __cdecl WrapStackCheck("):
        b = _body(AIVIS, head)
        assert b.count("Stat(g_viewer, aivisstats::kEnginePlanner);") == 1, head
        # the count sits with the changed answer
        i = b.index("Stat(g_viewer, aivisstats::kEnginePlanner);")
        assert re.match(r"\s*return (-1|0);", b[i + len("Stat(g_viewer, aivisstats::kEnginePlanner);"):]), head
    # the three tile primitives count a real answer (r >= 0) turned into -1; stack_check answers without the original,
    # so the original is asked and the count taken only when it answered nonzero (owner 2026-11-27, option A)
    sc = _body(AIVIS, "int __cdecl WrapStackCheck(")
    assert re.search(r"if \(reinterpret_cast<FStackCk>\(At\(kVA_StackCheck\)\)\(veh, type, a3, a4, a5\) != 0\)\s*"
                     r"Stat\(g_viewer, aivisstats::kEnginePlanner\);\s*return 0;", sc), sc


@pytest.mark.parametrize("head,stat,ret", [
    ("int __cdecl WrapNonAllyInTile(", "AiVisStat(f, aivisstats::kNonAlly);", "return 0;"),
    ("int __cdecl WrapStackSearch(", "if (B(g_stackSearch(x, y, f, type, mode))) AiVisStat(f, aivisstats::kStackSearch);",
     "return 0;"),
    ("int __cdecl WrapAllowCombat(", "if (!B(g_allowCombat(x, y, f, sq))) AiVisStat(f, aivisstats::kAllowCombat);",
     "return 1;"),
    ("int __cdecl WrapPillageFight(", "AiVisStat(f, aivisstats::kPillage);", "return 0;"),
    ("int __cdecl AtWarUnit(", "AiVisStat(f1, aivisstats::kAtWar);", "return 0;"),
    ("int __cdecl HasPactUnitIdx(", "AiVisStat(f1, aivisstats::kAirdropPact);", "return 1;"),
])
def test_the_thinker_planner_counts_with_its_changed_answer(head, stat, ret):
    b = _body(TAIVIS, head)
    assert b.count(stat) == 1
    assert b[b.index(stat) + len(stat):].lstrip().startswith(ret), head


def test_the_bombard_scan_counts_only_a_change():
    """BombardSkip only names why a stack is passed by; BombardScan asks the original (the engine's stack_check, or
    Thinker's mod_stack_check: pure reads) and counts only when it would have answered nonzero (option A). Executed:
    test_artillery_101_exec.py (_scan, test_scan_skip_the_scan_would_pass_anyway_is_not_counted)."""
    skip = _body(AIVIS, "int BombardSkip(int stack, int actor, int owner)")
    assert "Stat(" not in skip
    assert "return aivisstats::kBombIneligible;" in skip
    assert "return IsFilteredAi(f) ? aivisstats::kBombAiHidden : aivisstats::kBombHumanHidden;" in skip
    scan = _body(AIVIS, "int BombardScan(int stack, int type, int a3, int a4, int a5, int actor, FStackCk next)")
    # the original is asked once, on both paths; the answer is its own when nothing is skipped, else 0; the network
    # game's decision line (netsync.cpp) reads the same two values and returns nothing (2026-11-27, section 10)
    want = ["const int skip = BombardSkip(stack, actor, a3);", "const int game = next(stack, type, a3, a4, a5);",
            "if (skip >= 0 && game != 0) Stat(VehFaction(actor), skip);", "NetSyncBombard(actor, stack, skip, game);",
            "return skip < 0 ? game : 0;"]
    assert [scan.index(w) for w in want] == sorted(scan.index(w) for w in want), scan
    assert scan.count("next(") == 1 and scan.count("return") == 1, scan
    assert "return BombardScan(stack, type, a3, a4, a5, actor, reinterpret_cast<FStackCk>(At(kVA_StackCheck)));" in \
        _body(AIVIS, "int __cdecl BombardStackCheck(")
    # Thinker 5.6.1: the same skip, on the inlined allow_defend_arty's stack_fix; its answer recomputed for the count
    defend = _body(AIVIS, "int BombardDefend(int stack, int actor, int owner, FDiplo2 atWar)")
    want = ["const int skip = BombardSkip(stack, actor, owner);",
            "const int game = AllowDefendArty(stack, actor, owner, atWar);",
            "if (skip >= 0 && game != 0) Stat(VehFaction(actor), skip);", "NetSyncBombard(actor, stack, skip, game);",
            "return skip >= 0 ? 1 : 0;"]
    assert [defend.index(w) for w in want] == sorted(defend.index(w) for w in want), defend
    assert "return AiVisBombardDefend(stack, actor, owner, reinterpret_cast<void*>(g_atWar)) ? -1 : stack;" in \
        _body(TAIVIS, "int __cdecl BombDefendT(")


def test_nothing_reads_the_counters_but_the_poll():
    """Observation only: g_stats is touched by Stat() and AiVisStatsPoll and nothing else; the core is included by the
    two counting files and nowhere else."""
    uses = [m.start() for m in re.finditer(r"\bg_stats\b", AIVIS)]
    allowed = [_body(AIVIS, h) for h in ("inline void Stat(int f, int kind)", "void AiVisStatsPoll()",
                                         "void AiVisStatsGameEnd()", "static void WriteStats()\n{",
                                         "void  __cdecl AiVisOnGameStart(unsigned ret)")]
    for u in uses:
        ctx = AIVIS[max(0, u - 4000):u + 40]
        assert any(AIVIS.find(b) <= u < AIVIS.find(b) + len(b) for b in allowed) or AIVIS[u - 25:u].endswith("aivisstats::Stats "), \
            AIVIS[u - 80:u + 40]
    incl = [p.name for p in SRC.glob("*.*") if '"aivisstats_core.h"' in p.read_text(encoding="utf-8", errors="replace")]
    assert sorted(incl) == ["aivis.cpp", "netsync.cpp", "thinkeraivis.cpp"], incl
    # netsync.cpp (section 10's diagnostics) names the bombard kinds in its decision line; it never sees a counter
    ns = (SRC / "netsync.cpp").read_text(encoding="utf-8")
    assert not re.search(r"\bg_stats\b|\bStats\b|AiVisStat\b|\bCount\(", ns)
    assert set(re.findall(r"aivisstats::(\w+)", ns)) == {"kBombAiHidden", "kBombHumanHidden", "kBombIneligible"}


def test_in_force_state_mirrors_enabled_without_its_reset():
    en = _body(AIVIS, "bool Enabled()")
    st = _body(AIVIS, "int InForceState()")
    assert "NetMasksReset" in en and "NetMasksReset" not in st
    for cond in ("g_coreOk", "ThinkerAllows()", "Rd<int>(kVA_MultiplayerActive) == 0", "g_netOk", "Rd<int>(kVA_NetIsServer) != 0",
                 "g_netValid && (g_netMask & kNetBitAiVis) != 0", "g_local != 0"):
        assert cond in en and cond in st, cond


def test_the_poll_is_in_the_message_hook_and_writes_nowhere_else():
    hook = _body(WHEEL, "LRESULT CALLBACK GetMsgProc(")
    assert "if (code == HC_ACTION) AiVisStatsPoll();" in hook
    assert AIVIS.count("aivisstats::Format(") == 1 and "aivisstats::Format(" in _body(AIVIS, "static void WriteStats()\n{")
    end = _body(AIVIS, "void AiVisStatsGameEnd()")
    assert "g_stats.Teardown(PrefsGameStartHookArmed());" in end and "WriteStats();" in end
    assert "bool PrefsGameStartHookArmed() { return g_gameStartResetOk; }" in (SRC / "prefs.cpp").read_text(encoding="utf-8")
    poll = _body(AIVIS, "void AiVisStatsPoll()")
    assert "g_stats.Poll(*g_curTurn, Rd<int>(kVA_GameHaltedStat) != 0, OpenNow, InForceState);" in poll, \
        "the poll's decisions are the core's (executed by the self-test)"
    start = _body(AIVIS, "void  __cdecl AiVisOnGameStart(unsigned ret)")
    excluded = start.index("if (ret == 0x0051C5D9 || ret == 0x00515441) {")
    assert excluded < start.index("g_stats.Resume();") < start.index("return;") < start.index("g_stats.Restart();")
    assert start.index("g_stats.Restart();") < start.index("WriteStats();") < start.index("NetMasksReset();"), \
        "a game start writes the closed turn at once"
    music = (SRC / "musicfix.cpp").read_text(encoding="utf-8")
    stub = music[music.index("__declspec(naked) void StubMapwinShutdown()"):]
    stub = stub[:stub.index("}\n}") if "}\n}" in stub else stub.index("}\r\n}")]
    assert stub.index("pushad") < stub.index("call AiVisStatsGameEnd") < stub.index("popad"), "inside the register save"
    assert "UimodLog" not in _body(AIVIS, "inline void Stat(int f, int kind)")


def test_the_core_does_no_io_alloc_or_float_on_the_counting_path():
    count = CORE[CORE.index("template <typename OpenFn> void Count("):]
    count = count[:count.index("\n    }\n")]
    roll = CORE[CORE.index("    void Close()"):]
    roll = roll[:roll.index("\n    }\n")]
    for body in (count, roll):
        for bad in ("printf", "new ", "malloc", "float", "double", "UimodLog"):
            assert bad not in body, bad


def test_zoc_counts_only_a_changed_answer():
    z = _body(AIVIS, "int ZocAdjust(int kind, int r, int x, int y, int f)")
    assert "if (a == 0) Stat(f, aivisstats::kZoc);" in z, "removed, not merely a different owner (audit 2026-11-27)"
    assert z.index("if (r == 0 || f <= 0 || f >= 8 || !Enabled()) return r;") < z.index("Stat(")
