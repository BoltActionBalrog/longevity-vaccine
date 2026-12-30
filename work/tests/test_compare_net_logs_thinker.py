r"""work\scripts\compare_net_logs.py on the Thinker-only baseline's logs (IN-GAME-CHECKS-5.6.md section 10b).

That baseline runs Thinker 5.6 built locally with a netsync logger (never published) with no uimod.dll: thinker-netsync.log holds the same lines as uimod.log's netsync lines under the tag
"[thinker] netsync:", "uimod none" in its session lines, and three kinds of its own: the random states ("rng"), the
AI turns' order changes ("ai order" events, in the totals) and the one-shot leader / base field dump. Pinned here:
the tag is read, the Longevity-only sections stand down between two such logs, and each verdict on the new lines.
The Thinker branch's diag\check_netsync.py runs the real logger (netsync.cpp, compiled with Thinker's toolchain)
through this tool; these tests pin the tool without that toolchain.
"""
from __future__ import annotations

import contextlib
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "scripts"))

import compare_net_logs as C  # noqa: E402

H8 = "0123ABCD"
FULL = ("start", "checksum", "end")
BUILD = "5.6 + the netsync log (a local build, 6B0A5996)"
TAG = "[thinker] netsync:"
NR = (1664525, 1013904223)                # Thinker random.cpp; the engine game_random 0x625810


def lcg(s, n=1, mul=214013, inc=2531011):
    for _ in range(n):
        s = (s * mul + inc) & 0xFFFFFFFF
    return s


def fp(turn, point, units=None, parts=None):
    units = units or [H8] * 8
    parts = parts or [H8] * 3
    line = (f"{TAG} turn {turn} fp {point}: n=5 all=AAAA0000 units={','.join(units)} parts={','.join(parts)} "
            f"vis={','.join([H8] * 8)}")
    if point in FULL:
        line += (f" tiles=200 bases=3 map={','.join([H8] * 8)} items={','.join([H8] * 7)} "
                 f"seenbases={','.join([H8] * 8)}")
    return line


class Rng:
    """One machine's random states: Thinker's seed (per machine), its draws, map_rand, the engine's rand() and its
    game_random."""
    def __init__(self, seed):
        self.seed, self.draws, self.map, self.engine, self.game = seed, 0, 777, 12345, 4242

    def line(self, turn, point):
        return (f"{TAG} turn {turn} rng {point}: thinker={self.seed:08X} draws={self.draws} map={self.map:08X} "
                f"engine={self.engine:08X} game_random={self.game:08X}")


def session(host, turn=5, humans="06", uimod="none", build=BUILD):
    who = "the host" if host else "a client"
    return f"network game at turn {turn}: this machine is {who}, playing faction {1 if host else 2}; human " \
           f"factions={humans} alive=1F; uimod {uimod}; Thinker: {build}"


STOCK_EXE = "terranx.exe, 3084288 bytes, fnv 326CFD74"
STOCK_PRAX = "prax.dll, 305152 bytes, fnv 985E831D"
STOCK_DDRAW = "ddraw.dll, 2835968 bytes, fnv A8736005"


def state(turn, point, factions=None, bases="0B0B0B0B", n=3, techs="7E7E7E7E", projects="5A5A5A5A"):
    factions = factions or [H8] * 8
    return (f"{TAG} turn {turn} state {point}: factions={','.join(factions)} bases={bases} n={n} techs={techs} "
            f"projects={projects}")


def game(host, turns=(6, 7, 8), *, hooks=None, orders=None, build=BUILD, exe=STOCK_EXE, prax=STOCK_PRAX,
         ddraw=STOCK_DDRAW, seed="00003039", states=None):
    """states[(turn, point)] = state() keyword overrides for that full point's state line."""
    states = states or {}
    """hooks[(turn, point)](rng) runs before that point's rng line; orders[(turn, faction)] = the ai order bodies."""
    hooks, orders = hooks or {}, orders or {}
    r = Rng(0x1111 if host else 0x2222)
    who = "the host" if host else "a client"
    out = [f"{TAG} network-game sync lines: written by Thinker itself, {build}", f"{TAG} {session(host, build=build)}",
           f"{TAG} turn 5 game exe: {exe}", f"{TAG} turn 5 game dll: {prax}", f"{TAG} turn 5 game dll: {ddraw}",
           f"{TAG} turn 5 map seed {seed}", fp(5, "start"), state(5, "start", **states.get((5, "start"), {}))]

    def rng(t, p):
        if (t, p) in hooks:
            hooks[(t, p)](r)
        out.append(r.line(t, p))
    rng(5, "start")
    for t in turns:
        n = 0
        for f in (0, 1, 2, 3):
            rng(t, f"before upkeep {f}")
            r.draws += 1
            out.append(fp(t, f"upkeep {f}"))
            rng(t, f"upkeep {f}")
        for f in (0, 3):
            rng(t, f"before ai {f}")
            r.engine = lcg(r.engine, 3)
            r.game = lcg(r.game, 2, *NR)
            out.append(fp(t, f"ai {f}"))
            rng(t, f"ai {f}")
            bodies = orders.get((t, f), [f"faction {f}'s turn: unit {f} (owner {f}, unit 1) at 1,1: order 0 waypoints "
                                          f"0:0,0;0,0;0,0;0,0 patrol 0 movement_turns 0 auto 0 -> order 24 waypoints "
                                          f"0:2,2;0,0;0,0;0,0 patrol 0 movement_turns 0 auto 0"])
            for b in bodies:
                n += 1
                out.append(f"{TAG} turn {t} ai order #{n}: {b}")
        out.append(f"{TAG} turn {t} engine checksum: game=1 leaders=2 map=3 vehicles=4 bases=5 "
                   f"sections=6,7,8,9,A,B,C,D,E,F,10,11,12,13,14,15")
        out.append(fp(t, "checksum"))
        out.append(state(t, "checksum", **states.get((t, "checksum"), {})))
        rng(t, "checksum")
        out.append(f"{TAG} turn {t} engine checksum vs faction {2 if host else 1}'s: equal")
        digest = sum(C_hash(b) for f in (0, 3) for b in orders.get((t, f), [None])) if orders else 0
        out.append(f"{TAG} turn {t} totals: ai orders {n} ({n} shown) digest {digest & 0xFFFFFFFF:08X}; "
                   f"resynchs 0 (0 shown) digest 00000000")
        out.append(f"{TAG} turn {t}: this machine is {who}, playing faction {1 if host else 2}; human factions=06 "
                   f"alive=1F; uimod none; Thinker: {build} (the network game goes on)")
        out.append(fp(t, "end"))
        out.append(state(t, "end", **states.get((t, "end"), {})))
        rng(t, "end")
    return out


def C_hash(body):
    if body is None:
        return 0
    h = 2166136261
    for ch in body.encode():
        h = ((h ^ ch) * 16777619) & 0xFFFFFFFF
    return h


def write(path: Path, lines, pid):
    path.write_text("\n".join(f"2026-11-27 10:00:{k % 60:02d}.{k % 1000:03d} [{pid}] {x}" for k, x in enumerate(lines))
                    + "\n", encoding="utf-8")
    return path


def run(tmp_path, host_lines, client_lines):
    h = write(tmp_path / "host-thinker-netsync.log", host_lines, 4242)
    c = write(tmp_path / "client-thinker-netsync.log", client_lines, 777)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = C.main([str(h), str(c)])
    return code, buf.getvalue().splitlines()


def test_a_thinker_log_with_no_game_gets_no_debuglog_hint(tmp_path):
    """DebugLog is uimod's switch; Thinker's build writes its log whatever the ini says (audit 2026-11-28)."""
    code, out = run(tmp_path, [f"{TAG} network-game sync lines: written by Thinker itself, {BUILD}"], game(False))
    assert code == 2 and out[0].startswith("RESULT: the host log") and out[0].endswith("(no 'netsync: network game' line)")
    assert "DebugLog" not in out[0]


def test_two_agreeing_thinker_only_machines(tmp_path):
    code, out = run(tmp_path, game(True), game(False))
    assert code == 0 and out[0] == "RESULT: OK, the two machines agree", out
    assert f"SESSION: host log: the host, faction 1, uimod none, Thinker {BUILD}; client log: a client, faction 2, " \
           f"uimod none, Thinker {BUILD}" in out
    assert "MASK: not applicable (Thinker-only logs: no Longevity Vaccine on either machine)" in out
    assert "FINGERPRINTS: every point agrees on what every machine must agree on" in out
    assert "RANDOM: Thinker's random() seed differs at turn 5 rng start (each machine seeds it from its own clock: " \
           "random.cpp setup_random)" in out
    assert "RANDOM: Thinker's random(): as many draws on both machines in every stretch that could be counted" in out
    assert ("SESSION: both machines ran the expected game exe (terranx.exe) (stock), prax.dll (stock), ddraw.dll "
            "(stock)") in out
    assert not any("FORKED" in x or "DIFFERS" in x for x in out)
    assert "EVENTS: ai order: 6 on each machine, the same in every turn" in out
    assert "HIDDEN UNITS: not written by Thinker-only logs" in out
    # the Longevity-only event kinds are not reported between two Thinker-only logs
    assert not any(x.startswith(("EVENTS: bombard", "EVENTS: combat reveal")) for x in out)


def note(name, stretch, frm):
    """The start of a NOTE line (its count of such stretches follows)."""
    return (f"RANDOM: NOTE {name} is drawn in the shared part of the turn while its state differs between the machines "
            f"(first in {stretch}, from {frm}; ")


def has(out, prefix):
    return any(x.startswith(prefix) for x in out)


def test_the_note_names_the_first_stretch_that_drew(tmp_path):
    code, out = run(tmp_path, game(True), game(False))
    assert has(out, note("Thinker's random()", "faction 0's upkeep in turn 6", "turn 6 rng before upkeep 0")), out


def test_the_note_skips_an_upkeep_that_did_not_draw(tmp_path):
    def none(r):
        r.draws -= 1                        # turn 6's upkeep 0 takes no draw
    hooks = {(6, "upkeep 0"): none}
    code, out = run(tmp_path, game(True, hooks=hooks), game(False, hooks=hooks))
    assert has(out, note("Thinker's random()", "faction 1's upkeep in turn 6", "turn 6 rng before upkeep 1")), out


def test_the_note_sees_draws_at_the_turns_start(tmp_path):
    """turn_upkeep (the random events) runs before net_upkeep: its draws fall before the first upkeep's point."""
    def two(r):
        r.draws += 2
    hooks = {(6, "before upkeep 0"): two}
    code, out = run(tmp_path, game(True, hooks=hooks), game(False, hooks=hooks))
    assert has(out, note("Thinker's random()", "the start of turn 6 (turn_upkeep: the random events, ...)",
                "turn 5 rng start")), out


def test_a_shared_seed_is_reported_and_no_note(tmp_path):
    def same(r):
        r.seed = 0x5555
    code, out = run(tmp_path, game(True, hooks={(5, "start"): same}), game(False, hooks={(5, "start"): same}))
    assert code == 0, out
    assert "RANDOM: Thinker's random() seed is the same on both machines at turn 5 rng start" in out
    assert not any("RANDOM: NOTE" in x for x in out)


def test_agreeing_generators(tmp_path):
    code, out = run(tmp_path, game(True), game(False))
    for name in ("Thinker's random()", "map_rand", "game_random", "the engine's rand()"):
        assert f"RANDOM: {name}: as many draws on both machines in every stretch that could be counted" in out, (name, out)
    assert "RANDOM: the map seed is the same on both machines (00003039)" in out
    assert "RANDOM: map_rand's state is the same on both machines at turn 5 rng start" in out
    assert "RANDOM: game_random: the same state on both machines at turn 5 rng start" in out
    assert "RANDOM: the engine's rand(): the same state on both machines at turn 5 rng start" in out
    assert not any("not counted" in x for x in out)


def test_an_engine_draw_in_the_human_phase_is_counted_and_is_not_the_verdict(tmp_path):
    """A fork of the random states is a cause to look at; the game state decides (audit 2026-11-27: a draw taken on
    one machine only, in its own player's actions, need not change anything the machines share)."""
    def three(r):
        r.engine = lcg(r.engine, 3)
    code, out = run(tmp_path, game(True), game(False, hooks={(7, "end"): three}))
    assert code == 0 and out[0] == "RESULT: OK, the two machines agree", out
    assert ("RANDOM: the engine's rand(): forked in 1 human phase(s) (each machine's own players' actions: expected), first in turn 7's human phase (from the "
            "checksum to the end of the turn): host +0, client +3 draws") in out, out
    # later stretches are counted on each machine from its own state: no fork after it
    assert not any(x.startswith("RANDOM: FORKED: the engine's rand(): also") for x in out)
    # ... but from then on the shared draws come from different states (audit round 3)
    assert has(out, note("the engine's rand()", "AI faction 0's turn in turn 8", "turn 8 rng before ai 0"))
    assert any(x.startswith("RANDOM: ") and "a fork below is a cause to look at, not the verdict" in x for x in out)


def test_a_one_machine_draw_does_not_hide_a_later_fork(tmp_path):
    """audit round 2, M2: Thinker moves a human's automated units on that player's machine only."""
    def one(r):
        r.draws += 1
    code, out = run(tmp_path, game(True), game(False, hooks={(6, "end"): one, (7, "ai 3"): one}))
    assert ("RANDOM: FORKED: Thinker's random(): first in AI faction 3's turn in turn 7 (from turn 7 rng before ai 3 "
            "to turn 7 rng ai 3): host +0, client +1 draws") in out, out
    assert ("RANDOM: Thinker's random(): forked in 1 human phase(s) (each machine's own players' actions: expected), first in turn 6's human phase (from the checksum to "
            "the end of the turn): host +0, client +1 draws") in out


def test_a_fork_and_a_real_difference(tmp_path):
    def three(r):
        r.engine = lcg(r.engine, 3)
    units = [H8] * 8
    units[3] = "33333333"
    client = [fp(8, p, units=units) if f" turn 8 fp {p}:" in x else x for x in game(False, hooks={(7, "end"): three})
              for p in [next((q for q in ("ai 3", "checksum", "end") if f" turn 8 fp {q}:" in x), None)]]
    code, out = run(tmp_path, game(True), client)
    assert code == 1 and "FINGERPRINTS: DIFFERS: the units of faction 3: first at turn 8 fp ai 3, still at turn 8 fp " \
                         "checksum" in out, out
    assert any(x.startswith("RANDOM: the engine's rand(): forked in 1 human phase(s)") for x in out)


def test_different_map_seeds_are_a_difference(tmp_path):
    """audit rounds 2-3: the map seed itself, logged at the session's start."""
    code, out = run(tmp_path, game(True), game(False, seed="00003040"))
    assert code == 1 and out[0] == "RESULT: DIFFERENCES FOUND", out
    assert ("RANDOM: DIFFERS: the map seed at the session's start (turn 5): host 00003039, client 00003040: the "
            "machines hold different games") in out


def test_an_engine_state_that_differs_at_the_start_alone_is_a_diagnosis(tmp_path):
    """A draw or a message's reseed between game_srand and the start point (the Multi Debug popup) is not a
    difference: the map seed line decides that."""
    def other(r):
        r.engine = 999
    code, out = run(tmp_path, game(True), game(False, hooks={(5, "start"): other}))
    assert code == 0, out
    assert "RANDOM: the engine's rand(): a different state on each machine at turn 5 rng start" in out


def test_a_reseed_is_not_counted_as_draws(tmp_path):
    """The engine reseeds a receiver's rand() from the sender's clock at many network messages (audit round 3)."""
    def reseed(r):
        r.engine = 0x13572468
    code, out = run(tmp_path, game(True), game(False, hooks={(7, "before ai 3"): reseed}))
    assert code == 0
    assert "RANDOM: the engine's rand(): as many draws on both machines in every stretch that could be counted" in out
    assert (f"RANDOM: the engine's rand(): 1 stretch(es) not counted (reseeded on a machine, or more than "
            f"{C.LCG_LIMIT} draws)") in out, out
    assert not any("FORKED" in x for x in out)


def test_a_receivers_reseed_at_every_turn_hides_no_real_fork(tmp_path):
    """The client's rand() reseeded at each turn's first barrier ("From Server: NEXT TURN"), the host's not; a real
    extra draw in turn 8's AI turn of faction 3 must still be named (audit round 3, M1)."""
    def reseed(t):
        def f(r):
            r.engine = 0xA0000 + t
        return f

    def extra(r):
        r.engine = lcg(r.engine, 1)
    hooks = {(t, "before upkeep 0"): reseed(t) for t in (6, 7, 8)}
    hooks[(8, "ai 3")] = extra
    code, out = run(tmp_path, game(True), game(False, hooks=hooks))
    assert "RANDOM: FORKED: the engine's rand(): first in AI faction 3's turn in turn 8 (from turn 8 rng before ai 3 to " \
           "turn 8 rng ai 3): host +3, client +4 draws" in out, out
    assert any(x.startswith("RANDOM: the engine's rand(): 3 stretch(es) not counted") for x in out)
    assert has(out, note("the engine's rand()", "AI faction 0's turn in turn 6", "turn 6 rng before ai 0"))


def test_both_machines_reseeded_alike_count_as_the_same(tmp_path):
    def reseed(r):
        r.engine = 0xBEEF
    hooks = {(7, "before upkeep 0"): reseed}
    code, out = run(tmp_path, game(True, hooks=hooks), game(False, hooks=hooks))
    assert "RANDOM: the engine's rand(): as many draws on both machines in every stretch that could be counted" in out
    assert not any("not counted" in x or "NOTE the engine" in x for x in out), out


def test_a_per_machine_game_random_drawn_in_the_ai_turns(tmp_path):
    """game_init seeds game_random from each machine's clock; Thinker's AI diplomacy draws it on every machine
    (audit round 3, M2): equal draw counts, different values."""
    def own(seed):
        def f(r):
            r.game = seed
        return f
    code, out = run(tmp_path, game(True, hooks={(5, "start"): own(4242)}), game(False, hooks={(5, "start"): own(4343)}))
    assert code == 0
    assert "RANDOM: game_random: a different state on each machine at turn 5 rng start" in out
    assert has(out, note("game_random", "AI faction 0's turn in turn 6", "turn 6 rng before ai 0")), out
    assert "RANDOM: game_random: as many draws on both machines in every stretch that could be counted" in out


def test_a_game_random_draw_on_one_machine(tmp_path):
    def one(r):
        r.game = lcg(r.game, 1, *NR)
    code, out = run(tmp_path, game(True), game(False, hooks={(8, "end"): one}))
    assert code == 0
    assert ("RANDOM: game_random: forked in 1 human phase(s) (each machine's own players' actions: expected), first in turn 8's human phase (from the checksum to the "
            "end of the turn): host +0, client +1 draws") in out, out


def test_map_rand_is_counted_with_its_own_lcg(tmp_path):
    def two(r):
        r.map = lcg(r.map, 2, *NR)
    code, out = run(tmp_path, game(True), game(False, hooks={(7, "upkeep 1"): two}))
    assert "RANDOM: FORKED: map_rand: first in faction 1's upkeep in turn 7 (from turn 7 rng before upkeep 1 to turn 7 " \
           "rng upkeep 1): host +0, client +2 draws" in out, out


def test_many_draws_in_one_stretch_are_counted(tmp_path):
    def many(r):
        r.engine = lcg(r.engine, 3000)
    code, out = run(tmp_path, game(True, hooks={(7, "ai 3"): many}), game(False, hooks={(7, "ai 3"): many}))
    assert not any("not counted" in x or "FORKED" in x for x in out), out
    many2 = lambda r: setattr(r, "engine", lcg(r.engine, 3001))  # noqa: E731
    code, out = run(tmp_path, game(True, hooks={(7, "ai 3"): many}), game(False, hooks={(7, "ai 3"): many2}))
    assert "RANDOM: FORKED: the engine's rand(): first in AI faction 3's turn in turn 7 (from turn 7 rng before ai 3 to " \
           "turn 7 rng ai 3): host +3003, client +3004 draws" in out, out


def test_states_meeting_from_different_starts_are_counted(tmp_path):
    """Equal at a stretch's end but not at its start: the draws are counted, not assumed equal."""
    def to(v):
        def f(r):
            r.engine = v
        return f
    start = lcg(0x4444, 5)
    code, out = run(tmp_path, game(True, hooks={(7, "before ai 3"): to(0x4444), (7, "ai 3"): to(start)}),
                    game(False, hooks={(7, "before ai 3"): to(lcg(0x4444, 2)), (7, "ai 3"): to(start)}))
    assert "RANDOM: FORKED: the engine's rand(): first in AI faction 3's turn in turn 7 (from turn 7 rng before ai 3 to " \
           "turn 7 rng ai 3): host +5, client +3 draws" in out, out
    # they meet at its end: whatever drew there, both machines hold the same state after it (no NOTE)
    assert not any(x.startswith("RANDOM: NOTE the engine") for x in out), out


def test_the_note_reads_the_client_too(tmp_path):
    """A generator drawn on the client alone in the shared part, its states different: the NOTE names it."""
    kept = {}

    def own(r):
        r.game = 9999

    def keep(r):
        kept["game"] = r.game

    def undo(r):                          # the host's AI turns take no game_random draw
        r.game = kept["game"]
    hooks = {(5, "start"): own}
    for t in (6, 7, 8):
        for f in (0, 3):
            hooks[(t, f"before ai {f}")] = keep
            hooks[(t, f"ai {f}")] = undo
    code, out = run(tmp_path, game(True, hooks=hooks), game(False))
    assert has(out, note("game_random", "AI faction 0's turn in turn 6", "turn 6 rng before ai 0")), out


def test_map_rand_that_forks_after_agreeing(tmp_path):
    def other(r):
        r.map = 778
    code, out = run(tmp_path, game(True), game(False, hooks={(8, "before upkeep 0"): other}))
    assert code == 0
    assert any(x.startswith("RANDOM: map_rand: 1 stretch(es) not counted") for x in out), out


def test_map_rand_on_each_machines_own_seed_until_it_is_reseeded(tmp_path):
    """setup_random() seeds map_rand from each machine's clock; random_events reseeds it from the map from turn
    75 - 10 x difficulty on (audit 2026-11-27, B1: before that every healthy game differed)."""
    def own(seed):
        def f(r):
            r.map = seed
        return f

    def reseed(r):
        r.map = 999
    host = game(True, hooks={(5, "start"): own(0xEEEE), (7, "before upkeep 0"): reseed})
    client = game(False, hooks={(5, "start"): own(0xDDDD), (7, "before upkeep 0"): reseed})
    code, out = run(tmp_path, host, client)
    assert code == 0 and out[0] == "RESULT: OK, the two machines agree", out
    assert "RANDOM: map_rand agrees from turn 7 rng before upkeep 0 on (before it, each machine's own seed: " \
           "random_events reseeds it from the map's seed)" in out
    assert not any("FORKED" in x or "NOTE map_rand" in x for x in out), out
    code, out = run(tmp_path, game(True, hooks={(5, "start"): own(0xEEEE)}), game(False, hooks={(5, "start"): own(0xDDDD)}))
    assert code == 0
    assert any(x.startswith("RANDOM: map_rand holds each machine's own seed at every point") for x in out)


def test_no_random_states_between_two_thinker_only_logs_is_inconclusive(tmp_path):
    def cut(lines):
        return [x for x in lines if " rng " not in x]
    code, out = run(tmp_path, cut(game(True)), cut(game(False)))
    assert code == 3 and out[0].startswith("RESULT: INCONCLUSIVE"), out
    assert "RANDOM: no random-state point on both machines (not this build's lines?)" in out


def test_rotated_thinker_only_logs_are_still_thinker_only(tmp_path):
    def cut(lines):
        return [x for x in lines if "network game at turn" not in x]
    code, out = run(tmp_path, cut(game(True)), cut(game(False)))
    assert "MASK: not applicable (Thinker-only logs: no Longevity Vaccine on either machine)" in out, out
    assert "HIDDEN UNITS: not written by Thinker-only logs" in out


def main_out(*argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = C.main([str(a) for a in argv])
    return code, buf.getvalue().splitlines()


def test_the_game_exe_must_be_the_stock_pracx_exe(tmp_path):
    code, out = run(tmp_path, game(True), game(False, exe="terranx.exe, 3379200 bytes, fnv FBD21B6E"))
    assert code == 1
    assert ("SESSION: DIFFERS: the client ran terranx.exe (3379200 bytes, fnv FBD21B6E), not the expected the game "
            "exe (3084288 bytes, fnv 326CFD74: the stock one)") in out, out
    code, out = run(tmp_path, game(True), game(False))
    assert ("SESSION: both machines ran the expected game exe (terranx.exe) (stock), prax.dll (stock), ddraw.dll "
            "(stock)") in out, out


def test_longevitys_prax_dll_is_a_difference(tmp_path):
    code, out = run(tmp_path, game(True), game(False, prax="prax.dll, 305152 bytes, fnv F2D4BD2F"))
    assert code == 1
    assert ("SESSION: DIFFERS: the client ran prax.dll (305152 bytes, fnv F2D4BD2F), not the expected prax.dll "
            "(305152 bytes, fnv 985E831D: the stock one)") in out, out


def test_a_ddraw_dll_from_elsewhere_or_none_is_a_difference(tmp_path):
    code, out = run(tmp_path, game(True), game(False, ddraw="ddraw.dll (not the game folder's), 2835968 bytes, fnv "
                                                            "A8736005"))
    assert code == 1 and any(x.startswith("SESSION: DIFFERS: the client ran ddraw.dll (not the game folder's)")
                             for x in out), out
    code, out = run(tmp_path, game(True), game(False, ddraw="ddraw.dll not loaded"))
    assert code == 1 and any(x.startswith("SESSION: DIFFERS: the client ran ddraw.dll not loaded, not the expected")
                             for x in out), out


def test_other_expected_game_files(tmp_path):
    exe = "netsync_harness.exe, 100 bytes, fnv 0000000A"
    h = write(tmp_path / "h.log", game(True, exe=exe, prax="prax.dll not loaded", ddraw="ddraw.dll not loaded"), 4242)
    c = write(tmp_path / "c.log", game(False, exe=exe, prax="prax.dll not loaded", ddraw="ddraw.dll not loaded"), 777)
    code, out = main_out(h, c, "--expect", "exe=100,0000000a", "--expect", " prax.dll = none ", "--expect",
                         "ddraw.dll=none")
    assert code == 0, out
    assert "SESSION: both machines ran the expected game exe (netsync_harness.exe)" in out
    code, out = main_out(h, c)
    assert code == 1                      # the defaults again: the stock files


def test_a_malformed_expect_is_refused(tmp_path):
    h = write(tmp_path / "h.log", game(True), 4242)
    c = write(tmp_path / "c.log", game(False), 777)
    for bad in ("exe=3084288", "exe=3084288,326CFD7", "thinker.dll=1,00000000", "exe"):
        code, out = main_out(h, c, "--expect", bad)
        assert code == 2 and out[0].startswith(f"RESULT: --expect {bad!r}"), (bad, out)


def test_a_missing_game_file_line_is_inconclusive(tmp_path):
    def cut(lines):
        return [x for x in lines if " game exe: " not in x]
    code, out = run(tmp_path, cut(game(True)), game(False))
    assert code == 3 and "SESSION: the host log has no 'game exe' line for the game exe" in out, out
    code, out = run(tmp_path, [x for x in game(True) if "game dll: prax.dll" not in x], game(False))
    assert code == 3 and "SESSION: the host log has no 'game dll' line for prax.dll" in out, out


def test_a_loaded_uimod_is_a_difference(tmp_path):
    client = [x.replace("uimod none", "uimod loaded") for x in game(False)]
    code, out = run(tmp_path, game(True), client)
    assert code == 1
    assert "SESSION: DIFFERS: uimod.dll is loaded on the client's machine: not a Thinker-only baseline" in out, out
    # a log of this build still: the Longevity-only sections stand down, so SESSION alone makes it a difference
    assert "MASK: not applicable (Thinker-only logs: no Longevity Vaccine on either machine)" in out


def test_a_missing_map_seed_is_inconclusive(tmp_path):
    code, out = run(tmp_path, game(True), [x for x in game(False) if " map seed " not in x])
    assert code == 3 and "RANDOM: the client log has no 'map seed' line" in out, out


def test_the_stretch_to_the_first_fingerprint_difference(tmp_path):
    """The draws just before the first difference, per generator and machine (audit round 4: a NOTE names only its
    first stretch)."""
    def extra(r):
        r.draws += 2
        r.engine = lcg(r.engine, 1)
    units = [H8] * 8
    units[3] = "33333333"
    client = [fp(8, p, units=units) if f" turn 8 fp {p}:" in x else x for x in game(False, hooks={(8, "ai 3"): extra})
              for p in [next((q for q in ("ai 3", "checksum", "end") if f" turn 8 fp {q}:" in x), None)]]
    code, out = run(tmp_path, game(True), client)
    assert code == 1
    line = next(x for x in out if x.startswith("RANDOM: in the stretch to the first fingerprint difference"))
    assert line.startswith("RANDOM: in the stretch to the first fingerprint difference (turn 8 fp ai 3: AI faction 3's "
                           "turn in turn 8): Thinker's random() host +0, client +2 (from states that differ); "), line
    assert "the engine's rand() host +3, client +4" in line


def test_shared_forks_come_before_the_human_phases(tmp_path):
    """Forks in the human phases (per machine by design) do not push a shared fork out of view (audit round 4)."""
    def one(r):
        r.draws += 1
    turns = tuple(range(6, 17))
    hooks = {(t, "end"): one for t in turns}
    hooks[(14, "upkeep 0")] = one
    code, out = run(tmp_path, game(True, turns=turns), game(False, turns=turns, hooks=hooks))
    assert ("RANDOM: FORKED: Thinker's random(): first in faction 0's upkeep in turn 14 (from turn 14 rng before "
            "upkeep 0 to turn 14 rng upkeep 0): host +1, client +2 draws") in out, out
    assert ("RANDOM: Thinker's random(): forked in 11 human phase(s) (each machine's own players' actions: expected), "
            "first in turn 6's human phase (from the checksum to the end of the turn): host +0, client +1 draws") in out


def test_a_reseed_alone_makes_no_note(tmp_path):
    """The engine's rand() reseeded at each turn's start on the client, and nothing draws it: no NOTE (audit round 4)."""
    def reseed(t):
        def f(r):
            r.engine = 0xA0000 + t
        return f

    def undo(r):
        r.engine = kept["e"]
    kept = {}

    def keep(r):
        kept["e"] = r.engine
    hooks = {}
    for t in (6, 7, 8):
        for f in (0, 3):
            hooks[(t, f"before ai {f}")] = keep
            hooks[(t, f"ai {f}")] = undo
    host = game(True, hooks=dict(hooks))
    hooks.update({(t, "before upkeep 0"): reseed(t) for t in (6, 7, 8)})
    code, out = run(tmp_path, host, game(False, hooks=hooks))
    assert not any(x.startswith("RANDOM: NOTE the engine's rand()") for x in out), out
    assert any(x.startswith("RANDOM: the engine's rand(): 3 stretch(es) not counted") for x in out), out


def test_a_missing_end_point_is_a_human_phase(tmp_path):
    p, k = (7, "checksum", 1), (8, "before upkeep 0", 1)
    assert C.human_phase(p, k)
    assert not C.human_phase((7, "end", 1), (8, "before upkeep 0", 1))
    assert not C.human_phase((7, "start", 1), (8, "before upkeep 0", 1))      # turn_upkeep: shared
    assert C.stretch_name(p, k).endswith("(a human phase and a turn's start: no end point between)")


def test_stretch_names():
    s = C.stretch_name
    assert s((6, "checksum", 1), (6, "end", 1)) == "turn 6's human phase (from the checksum to the end of the turn)"
    assert s((6, "start", 1), (6, "end", 1)) == ("turn 6, from the session's start to the end of the turn (no upkeep: a "
                                                 "resumed turn)")
    assert s((6, "before upkeep 3", 1), (6, "upkeep 3", 1)) == "faction 3's upkeep in turn 6"
    assert s((6, "before ai 4", 1), (6, "ai 4", 1)) == "AI faction 4's turn in turn 6"
    assert s((6, "ai 4", 1), (6, "checksum", 1)) == "turn 6's upkeep after the AI turns (to the checksum)"
    assert s((6, "upkeep 7", 1), (6, "before ai 0", 1)).startswith("turn 6's upkeep between the factions' upkeeps")
    assert s((6, "ai 0", 1), (6, "before ai 3", 1)) == "turn 6's upkeep between two AI turns"
    assert s((5, "end", 1), (6, "before upkeep 6", 1)) == "the start of turn 6 (turn_upkeep: the random events, ...)"
    assert s((5, "start", 1), (5, "before upkeep 5", 1)).startswith("the start of turn 5")
    assert s((6, "upkeep 6", 1), (6, "before upkeep 7", 1)) == "turn 6's upkeep between two factions' upkeeps"


def test_an_ai_order_that_differs(tmp_path):
    body = ("faction 3's turn: unit 7 (owner 3, unit 2) at 4,4: order 0 waypoints 0:0,0;0,0;0,0;0,0 patrol 0 "
            "movement_turns 0 auto 0 -> order 24 waypoints 0:{},5;0,0;0,0;0,0 patrol 0 movement_turns 0 auto 0")
    host = game(True, orders={(7, 3): [body.format(5)]})
    client = game(False, orders={(7, 3): [body.format(9)]})
    code, out = run(tmp_path, host, client)
    assert code == 1
    line = next(x for x in out if x.startswith("EVENTS: ai order:"))
    assert line.startswith("EVENTS: ai order: DIFFERENT in 1 turn(s); first turn 7: host 2, client 2; host only: "
                           + body.format(5)), line
    assert any(x.startswith("EVENTS: turn 7 totals DIFFER: host ai orders 2") for x in out)


def test_ai_orders_in_any_order_agree(tmp_path):
    a = "faction 3's turn: unit 7 (owner 3, unit 2) at 4,4: new: order 24 waypoints 0:5,5;0,0;0,0;0,0 patrol 0 " \
        "movement_turns 0 auto 0"
    b = "faction 3's turn: unit 8 (owner 3, unit 2) at 4,4: new: order 24 waypoints 0:6,6;0,0;0,0;0,0 patrol 0 " \
        "movement_turns 0 auto 0"
    code, out = run(tmp_path, game(True, orders={(7, 3): [a, b]}), game(False, orders={(7, 3): [b, a]}))
    assert code == 0, out


def test_ai_orders_past_the_cap_compare_by_their_totals(tmp_path):
    host, client = game(True), game(False)

    def capped(lines, digest):
        return [x.replace("totals: ai orders 2 (2 shown) digest 00000000", f"totals: ai orders 5000 (2 shown) digest "
                          f"{digest}") if " turn 7 totals:" in x else x for x in lines]
    other = [x.replace("order 24 waypoints 0:2,2", "order 24 waypoints 0:3,3") if " turn 7 ai order #2:" in x else x
             for x in client]
    code, out = run(tmp_path, capped(host, "11111111"), capped(other, "11111111"))
    assert code == 0, out                     # past the cap the lines are not compared; the totals agree
    code, out = run(tmp_path, capped(host, "11111111"), capped(other, "22222222"))
    assert code == 1 and any(x.startswith("EVENTS: turn 7 totals DIFFER") for x in out)


def field_dump(t, credits=103, minerals=4):
    return [f"{TAG} turn {t} field dump (one-shot: the first leaders or bases checksum difference this session, against "
            f"faction 2's): 8 factions, 1 bases as they stood at this turn's engine checksum",
            f"{TAG} turn {t} faction 3: energy_credits={credits} hurry_cost_total=0 integrity_blemishes=0 "
            f"SE_pending=0,0,0,0 tech_accumulated=5",
            f"{TAG} turn {t} base 0: owner=1 former=1 at 0,0 pop=3 nutrients=0 minerals={minerals} queue=1:-5"]


def with_after(lines, marker, extra):
    out = []
    for x in lines:
        out.append(x)
        if marker in x:
            out += extra
    return out


def test_the_field_dump_names_the_fields_that_differ(tmp_path):
    host = with_after(game(True), " turn 7 engine checksum vs", field_dump(7))
    client = with_after(game(False), " turn 7 engine checksum vs", field_dump(7, credits=110, minerals=5))
    code, out = run(tmp_path, host, client)
    assert "FIELD DUMP: turn 7: 2 of 2 factions and bases differ in the fields every machine must agree on" in out, out
    assert "FIELD DUMP: base 0: minerals 4/5" in out
    assert "FIELD DUMP: faction 3: energy_credits 103/110" in out


def test_a_field_dump_on_one_side_only(tmp_path):
    code, out = run(tmp_path, with_after(game(True), " turn 7 engine checksum vs", field_dump(7)), game(False))
    assert "FIELD DUMP: turn 7: only the host wrote one" in out


def test_a_uimod_log_against_a_thinker_only_log(tmp_path):
    client = [x.replace("uimod none", "uimod 1.0.2") for x in game(False)]
    code, out = run(tmp_path, game(True), client)
    assert code == 1
    assert "SESSION: DIFFERENT builds on the two machines (uimod or Thinker)" in out
    assert not any(x.startswith("MASK: not applicable") for x in out)


def test_two_builds_of_the_baseline(tmp_path):
    other = BUILD.replace("6B0A5996", "6B0A5997")
    code, out = run(tmp_path, game(True), game(False, build=other))
    assert code == 1 and "SESSION: DIFFERENT builds on the two machines (uimod or Thinker)" in out


def test_the_tag_is_read_only_at_the_line_start(tmp_path):
    lines = C.read_lines([write(tmp_path / "x.log", [f"{TAG} turn 5 fp start: n=1",
                                                     f"[uimod] vidmode: quoted {TAG} turn 5 fp start: n=1"], 9)])
    assert lines[0] == ("9", "[uimod] netsync: turn 5 fp start: n=1")
    assert lines[1] == ("9", f"[uimod] vidmode: quoted {TAG} turn 5 fp start: n=1")


def test_lcg_steps():
    assert C.lcg_steps(12345, 12345) == 0
    assert C.lcg_steps(12345, lcg(12345, 7)) == 7
    assert C.lcg_steps(12345, lcg(12345, 50), limit=10) is None
    assert C.lcg_steps(4242, lcg(4242, 9, *NR), mul=NR[0], inc=NR[1]) == 9
    assert C.NR == NR


def test_the_rng_pattern_takes_every_point():
    for p in ("start", "end", "checksum", "upkeep 3", "ai 0", "before upkeep 7", "before ai 4"):
        m = C.RNG.search(f"[uimod] netsync: turn 6 rng {p}: thinker=00001111 draws=3 map=00000309 engine=00003039 "
                         f"game_random=00001092")
        assert m and m.group(2) == p


# ---- after the audit (2026-11-27): the field dump paths no test pinned ---------------------------------------------

def test_a_field_dump_line_on_one_side_and_a_moved_base(tmp_path):
    host = with_after(game(True), " turn 7 engine checksum vs", field_dump(7))
    moved = [x.replace("at 0,0", "at 2,4") for x in field_dump(7)] + [
        f"{TAG} turn 7 base 1: owner=2 former=2 at 5,5 pop=1 nutrients=0 minerals=0 queue=1:-5"]
    client = with_after(game(False), " turn 7 engine checksum vs", moved)
    code, out = run(tmp_path, host, client)
    assert "FIELD DUMP: turn 7: 2 of 3 factions and bases differ in the fields every machine must agree on" in out, out
    assert "FIELD DUMP: base 0: at 0,0/2,4" in out
    assert "FIELD DUMP: base 1: only in the client's dump" in out


def test_a_field_dump_written_by_the_client_only(tmp_path):
    code, out = run(tmp_path, game(True), with_after(game(False), " turn 7 engine checksum vs", field_dump(7)))
    assert "FIELD DUMP: turn 7: only the client wrote one" in out


def test_field_lines_of_another_turn_are_not_part_of_the_dump(tmp_path):
    """(A stray line of turn 8 after turn 7's dump is not read as part of it.)"""
    stray = [f"{TAG} turn 8 base 0: owner=1 former=1 at 0,0 pop=9 nutrients=0 minerals=99 queue=1:-5"]
    host = with_after(game(True), " turn 7 engine checksum vs", field_dump(7))
    client = with_after(with_after(game(False), " turn 7 engine checksum vs", field_dump(7)), " turn 8 engine checksum vs",
                        stray)
    code, out = run(tmp_path, host, client)
    assert "FIELD DUMP: 1 dump(s) on both machines, the same fields in all" in out, out



def test_a_draw_in_the_human_phase_alone_makes_no_note(tmp_path):
    """The NOTE names draws in the shared part of the turn only (the human phase runs per machine)."""
    def less(r):
        r.draws -= 1

    def more(r):
        r.draws += 1
    hooks = {(6, f"upkeep {f}"): less for f in (0, 1, 2, 3)}
    hooks[(6, "end")] = more
    code, out = run(tmp_path, game(True, turns=(6,), hooks=hooks), game(False, turns=(6,), hooks=hooks))
    assert code == 0, out
    assert not any(x.startswith("RANDOM: NOTE") for x in out), out


# ---- after audit round 5 (2026-11-27) ------------------------------------------------------------------------------

def test_dll_names_as_the_loader_spells_them(tmp_path):
    """GetModuleFileNameW keeps the name a module was loaded by: the exe imports DDRAW.dll, PRACX loads "prax"."""
    upper = dict(prax="prax.DLL, 305152 bytes, fnv 985E831D", ddraw="DDRAW.dll, 2835968 bytes, fnv A8736005")
    code, out = run(tmp_path, game(True, **upper), game(False, **upper))
    assert code == 0, out
    code, out = run(tmp_path, game(True, **upper), game(False, prax=upper["prax"],
                                                        ddraw="DDRAW.dll, 2835968 bytes, fnv 12345678"))
    assert code == 1 and any(x.startswith("SESSION: DIFFERS: the client ran DDRAW.dll (2835968 bytes, fnv 12345678)")
                             for x in out), out


def test_uimod_loaded_on_both_machines_is_a_difference(tmp_path):
    both = [[x.replace("uimod none", "uimod loaded") for x in game(h)] for h in (True, False)]
    code, out = run(tmp_path, *both)
    assert code == 1, out
    assert "SESSION: DIFFERS: uimod.dll is loaded on the host's machine: not a Thinker-only baseline" in out


def test_an_expected_absent_dll_that_was_loaded(tmp_path):
    h = write(tmp_path / "h.log", game(True), 4242)
    c = write(tmp_path / "c.log", game(False), 777)
    code, out = main_out(h, c, "--expect", "prax.dll=none")
    assert code == 1 and "SESSION: DIFFERS: the host loaded prax.dll (305152 bytes), expected none" in out, out


def test_the_first_difference_skips_a_human_view(tmp_path):
    """A human player's own view differing first is not "the first fingerprint difference" RANDOM reads."""
    def view(line):
        vis = [H8] * 8
        vis[1] = "11111111"                   # faction 1 is human: its own view
        return line.replace(f"vis={','.join([H8] * 8)}", f"vis={','.join(vis)}")
    units = [H8] * 8
    units[3] = "33333333"
    client = []
    for x in game(False):
        if " turn 6 fp " in x or " turn 7 fp " in x:
            x = view(x)
        for p in ("ai 3", "checksum", "end"):
            if f" turn 8 fp {p}:" in x:
                x = view(fp(8, p, units=units))
        client.append(x)
    code, out = run(tmp_path, game(True), client)
    assert code == 1
    assert any(x.startswith("RANDOM: in the stretch to the first fingerprint difference (turn 8 fp ai 3:")
               for x in out), out


def test_a_difference_at_the_first_point(tmp_path):
    units = [H8] * 8
    units[2] = "22222222"
    client = [fp(5, "start", units=units) if " turn 5 fp start:" in x else x for x in game(False)]
    code, out = run(tmp_path, game(True), client)
    assert code == 1
    assert ("RANDOM: the first fingerprint difference is at the first point both logs have (turn 5 fp start): no "
            "stretch before it (the machines started from different games?)") in out, out


def unit_line(t, i, vis):
    return (f"{TAG} turn {t} unit {i}: owner=3 unit=1 at 4,4 state=00000000 flags=0000 order=0 wp=0,0 moves=3 damage=0 "
            f"morale=2 vis={vis} home=1 waypoints=0:0,0;0,0;0,0 patrol=0 movement_turns=0 auto=0")


def unit_dump(t, vis0, vis1):
    return [f"{TAG} turn {t} unit dump (one-shot: the first checksum difference this session, against faction 2's): "
            f"2 units as they stood at this turn's engine checksum", unit_line(t, 0, vis0), unit_line(t, 1, vis1)]


def test_the_unit_dump_sets_a_human_players_own_view_apart(tmp_path):
    """Seen bits of a human faction differ by the base game's design (humans 06: factions 1 and 2)."""
    host = with_after(game(True), " turn 7 engine checksum vs", unit_dump(7, "09", "08"))
    client = with_after(game(False), " turn 7 engine checksum vs", unit_dump(7, "0B", "18"))
    code, out = run(tmp_path, host, client)
    # unit 0: 09/0B differ in bit 1 (faction 1, human); unit 1: 08/18 in bit 4 (faction 4, an AI)
    assert ("UNIT DUMP: turn 7: 1 of 2 units differ (1 more only in what each machine keeps: a human player's own view or "
            "the activating machine's state bit)") in out, out
    assert any(x.startswith("UNIT DUMP: unit 1: host ") for x in out)
    assert not any(x.startswith("UNIT DUMP: unit 0:") for x in out)


# ---- after audit round 6 (2026-11-27): the leaders, bases, techs and projects, hashed at every FULL point -----------

def test_agreeing_states(tmp_path):
    code, out = run(tmp_path, game(True), game(False))
    assert code == 0, out
    assert ("STATE: 7 state points on both machines agree (the leaders, the bases, the techs, the secret projects)"
            in out), out


def test_a_base_difference_the_engine_checksum_misses(tmp_path):
    """The engine's checksum is a byte-wise XOR: minerals 4->5 and nutrients 8->9 cancel. The state hash does not."""
    code, out = run(tmp_path, game(True), game(False, states={(7, "checksum"): {"bases": "0C0C0C0C"},
                                                             (7, "end"): {"bases": "0C0C0C0C"}}))
    assert code == 1 and out[0] == "RESULT: DIFFERENCES FOUND", out
    assert "STATE: DIFFERS: the bases (their fields, and how many): at turn 7 state checksum" in out
    assert not any(x.startswith("ENGINE: host: turn") for x in out)     # the engine's checksum agreed


def test_each_state_part_is_named(tmp_path):
    f = [H8] * 8
    f[4] = "44444444"
    code, out = run(tmp_path, game(True), game(False, states={(7, "checksum"): {"factions": f, "techs": "11111111"},
                                                             (8, "checksum"): {"projects": "22222222", "n": 4}}))
    assert code == 1
    found = [x for x in out if x.startswith("STATE: DIFFERS")]
    assert found == ["STATE: DIFFERS: the leader fields of faction 4: at turn 7 state checksum",
                     "STATE: DIFFERS: who has which tech: at turn 7 state checksum",
                     "STATE: DIFFERS: the bases (their fields, and how many): at turn 8 state checksum",
                     "STATE: DIFFERS: the secret projects: at turn 8 state checksum"], found


def test_a_difference_at_an_end_point_alone_is_transient(tmp_path):
    """A base screen's recompute (F4) or a base window closed at the turn's end runs on one machine: the next
    checksum point decides (audit round 7)."""
    code, out = run(tmp_path, game(True), game(False, states={(6, "end"): {"bases": "0C0C0C0C"}}))
    assert code == 0, out
    assert ("STATE: transient: the bases (their fields, and how many) at turn 6 state end (turn 7 state checksum "
            "agrees)") in out
    assert "STATE: every checksum point agrees (the leaders, the bases, the techs, the secret projects)" in out


def test_a_difference_at_the_last_end_point_is_undecided(tmp_path):
    code, out = run(tmp_path, game(True), game(False, states={(8, "end"): {"bases": "0C0C0C0C"}}))
    assert code == 3, out
    assert ("STATE: undecided: the bases (their fields, and how many) at turn 8 state end (the logs end before a "
            "checksum point after it)") in out


def test_no_state_lines_is_inconclusive(tmp_path):
    def cut(lines):
        return [x for x in lines if " state " not in x]
    code, out = run(tmp_path, cut(game(True)), cut(game(False)))
    assert code == 3 and "STATE: no state point on both machines" in out, out


def test_the_random_line_spans_from_the_last_agreeing_state_point(tmp_path):
    """A state difference at a checksum: the draws of the whole span from the last state point that agreed, where the
    upkeeps and the AI turns changed the bases (audit round 8)."""
    def extra(r):
        r.draws += 2
    client = game(False, hooks={(7, "upkeep 2"): extra}, states={(7, "checksum"): {"bases": "0C0C0C0C"},
                                                                 (7, "end"): {"bases": "0C0C0C0C"}})
    code, out = run(tmp_path, game(True), client)
    assert code == 1
    line = next(x for x in out if x.startswith("RANDOM: from turn "))
    assert line.startswith("RANDOM: from turn 6 state end (where every part agreed) to the checksum that decides the first state "
                           "difference (turn 7 state checksum): Thinker's random() shared host "
                           "+4, client +6 (from states that differ, in faction 0's upkeep in turn 7, faction 1's "
                           "upkeep in turn 7, faction 2's upkeep in turn 7, faction 3's upkeep in turn 7); "), line
    assert "the engine's rand() shared host +6, client +6" in line


def test_a_later_undecided_state_difference_is_not_hidden(tmp_path):
    """An earlier transient difference does not hide a later one the logs end on (audit round 8)."""
    code, out = run(tmp_path, game(True), game(False, states={(6, "end"): {"bases": "0C0C0C0C"},
                                                             (8, "end"): {"bases": "0C0C0C0C"}}))
    assert code == 3, out
    assert any(x.startswith("STATE: transient: the bases") and "turn 6 state end" in x for x in out)
    assert any(x.startswith("STATE: undecided: the bases") and "turn 8 state end" in x for x in out)


def test_a_field_dump_difference_alone_is_a_diagnosis(tmp_path):
    """The dump holds fields that may be per machine (player_flags, state_flags): STATE decides, not the dump."""
    host = with_after(game(True), " turn 7 engine checksum vs", field_dump(7))
    client = with_after(game(False), " turn 7 engine checksum vs", field_dump(7, credits=110))
    code, out = run(tmp_path, host, client)
    assert code == 0, out
    assert ("FIELD DUMP: the fields every machine must agree on differ in 1 of 1 dump(s) on both machines, first at "
            "turn 7; shown: turn 7") in out, out


def field_dump2(t, credits=103, flags="00000000", minerals=4, state="00000000"):
    return [f"{TAG} turn {t} field dump (at every engine checksum): 8 factions, 1 bases as they stood at this turn's "
            f"engine checksum",
            f"{TAG} turn {t} faction 3: in_checksum=yes energy_credits={credits} integrity_blemishes=0 | "
            f"hurry_cost_total=0 tech_cost=10 player_flags={flags}",
            f"{TAG} turn {t} base 0: owner=1 former=1 at 0,0 pop=3 nutrients=0 minerals={minerals} | "
            f"minerals_2=0 state_flags={state}"]


def test_the_field_dump_sets_the_by_design_fields_apart(tmp_path):
    """audit round 7: a field that may differ by design (state_flags, player_flags, ...) does not choose the turn."""
    host = with_after(with_after(game(True), " turn 6 engine checksum vs", field_dump2(6)),
                      " turn 8 engine checksum vs", field_dump2(8))
    client = with_after(with_after(game(False), " turn 6 engine checksum vs", field_dump2(6, state="00000010")),
                        " turn 8 engine checksum vs", field_dump2(8, state="00000010", minerals=5, flags="00000002"))
    code, out = run(tmp_path, host, client)
    assert ("FIELD DUMP: the fields every machine must agree on differ in 1 of 2 dump(s) on both machines, first at "
            "turn 8; shown: turn 8") in out, out
    assert "FIELD DUMP: turn 8: 1 of 2 factions and bases differ in the fields every machine must agree on" in out
    assert "FIELD DUMP: base 0: minerals 4/5" in out
    assert "FIELD DUMP: base 0 (fields that may differ by design): state_flags 00000000/00000010" in out
    assert "FIELD DUMP: faction 3 (fields that may differ by design): player_flags 00000000/00000002" in out


def test_the_field_dump_shows_the_turn_of_the_first_state_difference(tmp_path):
    host = with_after(with_after(game(True), " turn 6 engine checksum vs", field_dump2(6)),
                      " turn 7 engine checksum vs", field_dump2(7))
    client = with_after(with_after(game(False, states={(7, "checksum"): {"bases": "0C0C0C0C"}}),
                                   " turn 6 engine checksum vs", field_dump2(6, credits=104)),
                        " turn 7 engine checksum vs", field_dump2(7, credits=104, minerals=5))
    code, out = run(tmp_path, host, client)
    assert code == 1
    assert ("FIELD DUMP: the fields every machine must agree on differ in 2 of 2 dump(s) on both machines, first at "
            "turn 6; shown: turn 7 (the checksum of the first STATE difference)") in out, out
    assert "FIELD DUMP: base 0: minerals 4/5" in out


# ---- after audit round 9 (2026-11-27) ------------------------------------------------------------------------------

def test_a_state_difference_first_seen_at_an_end_point(tmp_path):
    """Section 10 run 1's shape: the bases differ at turn 6's end and at turn 7's checksum. The DIFFERS line says where
    it was first seen, and the span RANDOM sums starts where every part last agreed (turn 6's checksum)."""
    diff = {"bases": "0C0C0C0C"}
    code, out = run(tmp_path, game(True), game(False, states={(6, "end"): diff, (7, "checksum"): diff, (7, "end"): diff}))
    assert code == 1
    assert ("STATE: DIFFERS: the bases (their fields, and how many): at turn 7 state checksum (first seen at turn 6 "
            "state end)") in out, out
    assert any(x.startswith("RANDOM: from turn 6 state checksum (where every part agreed) to the checksum that decides the first state "
                            "difference (turn 7 state checksum; the bases (their fields, and how many) first seen at turn 6 state end): Thinker's random() shared") for x in out), out


def test_the_span_starts_where_every_part_agreed(tmp_path):
    code, out = run(tmp_path, game(True), game(False, states={(6, "end"): {"techs": "11111111"},
                                                             (7, "checksum"): {"bases": "0C0C0C0C"}}))
    assert any(x.startswith("STATE: transient: who has which tech at turn 6 state end") for x in out), out
    assert any(x.startswith("RANDOM: from turn 6 state checksum (where every part agreed) to the checksum that decides the first state "
                            "difference (turn 7 state checksum)") for x in out), out


def test_transient_lines_are_one_per_part(tmp_path):
    diff = {"bases": "0C0C0C0C"}
    turns = tuple(range(6, 12))
    code, out = run(tmp_path, game(True, turns=turns), game(False, turns=turns,
                                                            states={(t, "end"): diff for t in range(6, 11)}))
    found = [x for x in out if x.startswith("STATE: transient")]
    assert found == ["STATE: transient: the bases (their fields, and how many) at turn 6 state end (turn 7 state "
                     "checksum agrees); 4 more such point(s)"], found


# ---- after audit round 10 (2026-11-27) -----------------------------------------------------------------------------

def test_the_span_keeps_the_human_phase_apart(tmp_path):
    """Draws a machine takes alone in a human phase are summed apart from the shared stretches."""
    def five(r):
        r.draws += 5
    diff = {"bases": "0C0C0C0C"}
    # the techs differ at turn 6's end alone (transient): the last point where every part agreed is turn 6's checksum,
    # so the span holds turn 6's human phase and turn 7's upkeeps
    client = game(False, hooks={(6, "end"): five}, states={(6, "end"): {"techs": "11111111"}, (7, "checksum"): diff,
                                                          (7, "end"): diff})
    code, out = run(tmp_path, game(True), client)
    line = next(x for x in out if x.startswith("RANDOM: from turn "))
    assert line.startswith("RANDOM: from turn 6 state checksum (where every part agreed) to the checksum that decides the first state "
                           "difference (turn 7 state checksum): Thinker's random() shared host +4, "
                           "client +4 (from states that differ, in "), line
    assert "Thinker's random() shared host +4, client +4" in line and ", human phase host +0, client +5;" in line, line


def test_a_state_difference_from_the_first_point(tmp_path):
    diff = {"bases": "0C0C0C0C"}
    code, out = run(tmp_path, game(True), game(False, states={(5, "start"): diff, (6, "checksum"): diff}))
    assert code == 1
    assert ("STATE: DIFFERS: the bases (their fields, and how many): at turn 6 state checksum (first seen at turn 5 "
            "state start)") in out, out
    assert any(x.startswith("RANDOM: from turn 5 state start (the first point both logs have: it already differed "
                            "there, so the machines may have started from different games (the save, or the join)) to "
                            "the checksum that decides the first state difference (turn 6 state checksum; "
                            "the bases (their fields, and how many) first seen at turn 5 state start): ") for x in out), out


def test_a_state_difference_at_the_first_state_point_that_is_a_checksum(tmp_path):
    """No start state on either log: the first state point both have is the deciding checksum (audit round 13)."""
    diff = {"bases": "0C0C0C0C"}
    drop = state(5, "start")
    code, out = run(tmp_path, [x for x in game(True) if x != drop],
                    [x for x in game(False, states={(6, "checksum"): diff}) if x != drop])
    assert code == 1
    assert ("RANDOM: the first state difference is at the first point both logs have (turn 6 state checksum): no "
            "span before it (the machines started from different games?)") in out, out


def test_a_state_difference_first_seen_before_a_fingerprint_one_is_the_one_read(tmp_path):
    """The earlier of the two, by where the state difference was first seen (audit round 10)."""
    diff = {"bases": "0C0C0C0C"}
    units = [H8] * 8
    units[3] = "33333333"
    client = [fp(7, p, units=units) if f" turn 7 fp {p}:" in x else x
              for x in game(False, states={(6, "end"): diff, (7, "checksum"): diff, (7, "end"): diff})
              for p in [next((q for q in ("upkeep 2", "upkeep 3", "ai 0", "ai 3", "checksum", "end")
                              if f" turn 7 fp {q}:" in x), None)]]
    code, out = run(tmp_path, game(True), client)
    assert any(x.startswith("RANDOM: from turn 6 state checksum (where every part agreed) to the checksum that decides the first state "
                            "difference (turn 7 state checksum; the bases (their fields, and how many) first seen at turn 6 state end)") for x in out), out


# ---- after audit round 11 (2026-11-27) -----------------------------------------------------------------------------

def test_the_field_dump_shows_the_deciding_checksum(tmp_path):
    """The dumps are written at checksums: first seen at turn 6's end, the dump to read is turn 7's."""
    diff = {"bases": "0C0C0C0C"}
    host = with_after(with_after(game(True), " turn 6 engine checksum vs", field_dump2(6)),
                      " turn 7 engine checksum vs", field_dump2(7))
    client = with_after(with_after(game(False, states={(6, "end"): diff, (7, "checksum"): diff, (7, "end"): diff}),
                                   " turn 6 engine checksum vs", field_dump2(6)),
                        " turn 7 engine checksum vs", field_dump2(7, minerals=5))
    code, out = run(tmp_path, host, client)
    assert any(x.endswith("shown: turn 7 (the checksum of the first STATE difference)") for x in out), out
    assert "FIELD DUMP: base 0: minerals 4/5" in out


def test_no_point_where_every_part_agreed_falls_back_to_the_deciding_part(tmp_path):
    """The techs differ at the first point alone (transient), the bases at turn 6's checksum: the span starts where
    the bases last agreed, not "different games"."""
    code, out = run(tmp_path, game(True), game(False, states={(5, "start"): {"techs": "11111111"},
                                                             (6, "checksum"): {"bases": "0C0C0C0C"}}))
    assert not any("started from different games" in x for x in out), out
    assert any(x.startswith("RANDOM: from turn 5 state start (where the bases (their fields, and how many) last agreed) to the checksum that decides the first state "
                            "difference (turn 6 state checksum)") for x in out), out


def test_a_transient_fingerprint_difference_is_not_the_one_read(tmp_path):
    units = [H8] * 8
    units[3] = "33333333"
    client = [fp(6, "upkeep 2", units=units) if " turn 6 fp upkeep 2:" in x else x
              for x in game(False, states={(7, "checksum"): {"bases": "0C0C0C0C"}})]
    code, out = run(tmp_path, game(True), client)
    assert code == 1
    assert any(x.startswith("FINGERPRINTS: transient: the units of faction 3") for x in out), out
    assert not any(x.startswith("RANDOM: in the stretch to the first fingerprint difference") for x in out), out
    assert any(x.startswith("RANDOM: from turn 6 state end (where every part agreed) to the checksum that decides the first state "
                            "difference (turn 7 state checksum)") for x in out), out


def test_the_part_first_seen_earliest_is_the_one_read(tmp_path):
    """Two parts decided at the same checksum: the one first seen earlier (the techs, at turn 6's end) sets the span."""
    code, out = run(tmp_path, game(True), game(False, states={(6, "end"): {"techs": "11111111"},
                                                             (7, "checksum"): {"techs": "11111111",
                                                                               "bases": "0C0C0C0C"}}))
    assert any(x.startswith("RANDOM: from turn 6 state checksum (where every part agreed) to the checksum that decides the first state "
                            "difference (turn 7 state checksum; who has which tech first seen at turn 6 state end)") for x in out), out


# ---- after audit round 12 (2026-11-27) -----------------------------------------------------------------------------

def test_the_span_runs_to_the_deciding_checksum(tmp_path):
    """First seen at turn 6's end, decided at turn 7's checksum, Thinker's random() forked in turn 7's upkeep: the span
    holds that upkeep (audit round 12)."""
    def three(r):
        r.draws += 3
    diff = {"bases": "0C0C0C0C"}
    client = game(False, hooks={(7, "upkeep 1"): three}, states={(6, "end"): diff, (7, "checksum"): diff,
                                                                 (7, "end"): diff})
    code, out = run(tmp_path, game(True), client)
    line = next(x for x in out if x.startswith("RANDOM: from turn "))
    assert line.startswith("RANDOM: from turn 6 state checksum (where every part agreed) to the checksum that decides "
                           "the first state difference (turn 7 state checksum; the bases (their fields, and how many) first seen at turn 6 state end): "
                           "Thinker's random() shared host +4, client +7 (from states that differ, in "), line
    assert "faction 1's upkeep in turn 7" in line


def test_an_undecided_fingerprint_difference_gets_a_random_line(tmp_path):
    """Nothing decided: RANDOM reads the first undecided difference (the logs end before a full point after it)."""
    def cut(lines):
        i = next(n for n, x in enumerate(lines) if " turn 8 fp ai 3:" in x)
        return lines[:i + 2]                  # up to turn 8's ai 3 point and its rng line
    units = [H8] * 8
    units[3] = "33333333"
    client = [fp(8, "ai 3", units=units) if " turn 8 fp ai 3:" in x else x for x in game(False)]
    code, out = run(tmp_path, cut(game(True)), cut(client))
    assert code == 3, out
    assert any(x.startswith("FINGERPRINTS: undecided: the units of faction 3") for x in out), out
    assert any(x.startswith("RANDOM: in the stretch to the first fingerprint difference (undecided) (turn 8 fp ai 3:")
               for x in out), out
