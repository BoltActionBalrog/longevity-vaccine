r"""work\scripts\compare_net_logs.py on synthetic host / client logs (IN-GAME-CHECKS-5.6.md section 10).

The logs differ the way two machines' logs do -- timestamps, process ids, other modules' lines in between, a launch
or a game before the network game -- and the tool must read through all of it. Each verdict the tool can give is
pinned: the mask; per hash, the first point that differs; a human's own view kept apart; a per-faction difference the
next full point clears (transient) against one that persists; a point one machine alone wrote; the engine checksum and
its compare; the events in any order, and their totals; the resynchs; the unit dump diff; the session pick, the
rotated .old file and every exit code. The line formats here are the DLL's: test_netsync.py and test_netsync_exec.py
run the real formatter's output through the same patterns.
"""
from __future__ import annotations

import contextlib
import io
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "scripts"))

import compare_net_logs as C  # noqa: E402

H8 = "0123ABCD"
FULL = ("start", "checksum", "end")


def fp(turn, point, *, units=None, vis=None, mp=None, items=None, seen=None, parts=None, n=5):
    units = units or [H8] * 8
    vis = vis or [H8] * 8
    parts = parts or [H8] * 3
    line = (f"[uimod] netsync: turn {turn} fp {point}: n={n} all=AAAA0000 units={','.join(units)} "
            f"parts={','.join(parts)} vis={','.join(vis)}")
    if point in FULL:
        line += (f" tiles=200 bases=3 map={','.join(mp or [H8] * 8)} items={','.join(items or [H8] * 7)} "
                 f"seenbases={','.join(seen or [H8] * 8)}")
    return line


def header(host, turn=5, humans="06"):
    return (f"[uimod] netsync: network game at turn {turn}: this machine is {'the host' if host else 'a client'}, "
            f"playing faction {1 if host else 2}; human factions={humans} alive=0F; uimod 1.0.2; Thinker: the supported build")


TOTALS0 = ("bombard orders 0 (0 shown) digest 00000000; bombard decisions 0 (0 shown) digest 00000000; combat "
           "reveals 0 (0 shown) digest 00000000; resynchs 0 (0 shown) digest 00000000")


def turn_lines(t, over=None, totals=TOTALS0, cmp="equal", humans="06", hidden="12(1)=04 40(3)=02", host=True,
               engine="game=1 leaders=2 map=3 vehicles=4 bases=5 sections=6,7,8,9,A,B,C,D,E,F,10,11,12,13,14,15"):
    over = over or {}
    out = []
    for p in ("upkeep 1", "upkeep 2", "upkeep 3", "ai 3", "checksum", "end"):
        if p == "end":
            out.append(f"[uimod] netsync: turn {t} engine checksum vs faction 2's: {cmp}")
            out.append(f"[uimod] netsync: turn {t} totals: {totals}")
            out.append(f"[uimod] netsync: turn {t}: this machine is {'the host' if host else 'a client'}, playing "
                       f"faction {1 if host else 2}; human factions={humans} alive=0F; uimod 1.0.2; Thinker: the supported build "
                       f"(the network game goes on)")
        if p == "checksum":
            out.append(f"[uimod] netsync: turn {t} engine checksum: {engine}")
            out.append(f"[uimod] netsync: turn {t} hidden units at the checksum: {hidden}")
        out.append(fp(t, p, **over.get(p, {})))
    return out


def game(host, turns=(6, 7, 8), extra=None, mask="000001FF", over=None, install="installed"):
    lines = [f"[uimod] thinker: network-game sync lines: upkeep points {install}, ai points installed, resynch "
             f"callers installed, bombard orders installed, combat reveal line installed (after the battle: installed)",
             "[uimod] netsync: network-game sync lines: checksum points installed, resynch lines installed (the "
             "per-faction points, bombard orders and reveals: see the thinker line)",
             header(host), fp(5, "start")]
    lines.append(f"[uimod] aivis: settings mask sent to clients={mask}" if host
                 else f"[uimod] aivis: host settings mask={mask} (mod host)")
    for t in turns:
        lines += (extra or {}).get(("pre", t), [])
        lines += turn_lines(t, host=host, **(over or {}).get(t, {}))
        lines += (extra or {}).get(t, [])
    return lines


def write(path: Path, lines, pid, hour, noise=True, pre=None):
    out = []
    for k, x in enumerate(pre or []):
        out.append(f"2026-11-27 0{hour - 1}:00:{k % 60:02d}.000 [{pid - 7}] {x}")
    for k, x in enumerate(lines):
        if noise and k % 3 == 0:
            out.append(f"2026-11-27 {hour:02d}:{k // 60:02d}:{k % 60:02d}.{k:03d} [{pid}] [uimod] vidmode: something else")
        out.append(f"2026-11-27 {hour:02d}:{k // 60:02d}:{k % 60:02d}.{(k * 7) % 1000:03d} [{pid}] {x}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return path


def main(*argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = C.main([str(a) for a in argv])
    return code, buf.getvalue().splitlines()


def run(tmp_path, host_lines, client_lines, *argv, host_pre=None):
    h = write(tmp_path / "host.log", host_lines, 4242, 10, pre=host_pre)
    c = write(tmp_path / "client.log", client_lines, 777, 9, noise=False)
    return main(h, c, *argv)


def test_two_agreeing_machines(tmp_path):
    code, out = run(tmp_path, game(True), game(False))
    assert code == 0 and out[0] == "RESULT: OK, the two machines agree", out
    assert "MASK: equal (host sent 000001FF; the client received the same, from a mod host)" in out
    assert "FINGERPRINTS: 19 points on both machines, turns 5 to 8" in out
    assert "FINGERPRINTS: every point agrees on what every machine must agree on" in out
    assert "ENGINE: 3 checksums on both machines, all equal" in out
    assert "EVENTS: combat reveal: 0 on each machine, the same in every turn" in out and "RESYNCH: none" in out


def test_each_hash_is_reported_at_its_own_first_difference(tmp_path):
    """A benign early difference no longer hides a later real one."""
    items = [H8] * 7
    items[1] = "11111111"                             # faction 2 (human) remembers the map differently: from turn 6
    units = [H8] * 8
    units[3] = "33333333"                             # faction 3's units diverge at turn 8
    over = {t: {"over": {p: {"items": items} for p in FULL}} for t in (6, 7)}
    over[8] = {"over": {p: {"items": items, "units": units} for p in ("ai 3", "checksum", "end")}}
    code, out = run(tmp_path, game(True), game(False, over=over))
    assert code == 1
    assert "FINGERPRINTS: DIFFERS: the units of faction 3: first at turn 8 fp ai 3, still at turn 8 fp checksum" in out
    assert ("FINGERPRINTS: a human view differs (the base game keeps it per machine): what faction 2 remembers of the "
            "tiles (a human player's own view) from turn 6 fp checksum") in out


def test_a_human_view_alone_does_not_fail(tmp_path):
    vis = [H8] * 8
    vis[1] = "DEADBEEF"                               # faction 1 is human (06 = factions 1 and 2)
    over = {7: {"over": {p: {"vis": vis} for p in ("upkeep 2", "checksum", "end")}}}
    code, out = run(tmp_path, game(True), game(False, over=over))
    assert code == 0, out
    assert any(x.startswith("FINGERPRINTS: a human view differs") and "which units faction 1 sees" in x for x in out)


def test_an_ai_view_does_fail(tmp_path):
    vis = [H8] * 8
    vis[3] = "DEADBEEF"
    over = {7: {"over": {p: {"vis": vis} for p in ("ai 3", "checksum", "end")}}}
    code, out = run(tmp_path, game(True), game(False, over=over))
    assert code == 1
    assert "FINGERPRINTS: DIFFERS: which units faction 3 sees: first at turn 7 fp ai 3, still at turn 7 fp checksum" in out


def test_a_per_faction_difference_the_next_full_point_clears_is_transient(tmp_path):
    units = [H8] * 8
    units[2] = "00000002"
    over = {7: {"over": {"upkeep 2": {"units": units, "n": 6}}}}
    code, out = run(tmp_path, game(True), game(False, over=over))
    assert code == 0, out
    assert "FINGERPRINTS: the full points agree on what every machine must agree on" in out
    assert "FINGERPRINTS: transient: the unit count at turn 7 fp upkeep 2 (turn 7 fp checksum agrees again)" in out
    assert any(x.startswith("FINGERPRINTS: transient: the units of faction 2 at turn 7 fp upkeep 2") for x in out)


@pytest.mark.parametrize("key,idx,words", [("parts", 1, "unit state and flags (state)"),
                                           ("mp", 3, "which tiles faction 3 has seen"),
                                           ("seen", 0, "which bases faction 0 has seen")])
def test_each_hash_has_a_name(tmp_path, key, idx, words):
    vals = [H8] * (3 if key == "parts" else 8)
    vals[idx] = "11111111"
    code, out = run(tmp_path, game(True), game(False, over={6: {"over": {"end": {key: vals}}}}))
    assert code == 1
    assert f"FINGERPRINTS: DIFFERS: {words}: first at turn 6 fp end" in out, out


def test_a_point_one_machine_alone_wrote(tmp_path):
    client = [x for x in game(False) if "turn 7 fp ai 3" not in x]
    code, out = run(tmp_path, game(True), client)
    assert code == 1 and "FINGERPRINTS: DIFFERS: turn 7 fp ai 3 was written by the host only" in out


def test_a_log_cut_short_is_not_one_sided(tmp_path):
    """The client crashed after turn 7: the common turns are compared, the rest is outside the overlap."""
    code, out = run(tmp_path, game(True), game(False, turns=(6, 7)))
    assert code == 0 and "FINGERPRINTS: 13 points on both machines, turns 5 to 7" in out


def test_mask_mismatch_and_vanilla_host(tmp_path):
    code, out = run(tmp_path, game(True, mask="000001FF"), game(False, mask="000000FE"))
    assert code == 1 and any(x.startswith("MASK: DIFFERENT: host sent 000001FF; client received 000000FE") for x in out)
    client = [x.replace("(mod host)", "(vanilla host)") for x in game(False)]
    code, out = run(tmp_path, game(True), client)
    assert code == 1 and any("vanilla host" in x for x in out if x.startswith("MASK"))


def test_a_mask_change_mid_game_in_order(tmp_path):
    host = game(True, extra={7: ["[uimod] aivis: settings mask sent to clients=000001FE"]})
    client = game(False, extra={7: ["[uimod] aivis: host settings mask=000001FE (mod host)"]})
    code, out = run(tmp_path, host, client)
    assert code == 0 and "MASK: equal (host sent 000001FF, 000001FE; the client received the same, from a mod host)" in out


REV = ("[uimod] netsync: turn 7 combat reveal #1: attacker 12 (faction 1, human, unit 30) at 4,5, a hidden kind; "
       "defender faction 3 (AI); the attacker's seen-by-defender bit before=0 written=1 after the battle=1")
B1 = ("[uimod] netsync: turn 8 bombard #1: firer 20 (faction 3, AI) at 4,6; stack 12 (faction 1) at 4,5: picked (the "
      "scan stops here: this stack answers the shot)")
B2 = ("[uimod] netsync: turn 8 bombard #2: firer 21 (faction 3, AI) at 5,6; stack 12 (faction 1) at 4,5: passed (no "
      "artillery the scan counts)")


def test_events_are_compared_per_turn_in_any_order(tmp_path):
    swapped = [B2.replace("#2", "#1"), B1.replace("#1", "#2")]
    code, out = run(tmp_path, game(True, extra={7: [REV], ("pre", 8): [B1, B2]}),
                    game(False, extra={7: [REV], ("pre", 8): swapped}))
    assert code == 0, out
    assert "EVENTS: combat reveal: 1 on each machine, the same in every turn" in out
    assert "EVENTS: bombard: 2 on each machine, the same in every turn" in out


def test_a_missing_reveal_and_a_different_decision(tmp_path):
    other = B1.replace("picked (the scan stops here: this stack answers the shot)",
                       "passed (hidden from the firer: hidden_ai; the game alone would have picked it)")
    code, out = run(tmp_path, game(True, extra={7: [REV], ("pre", 8): [B1]}), game(False, extra={("pre", 8): [other]}))
    assert code == 1
    assert any(x.startswith("EVENTS: combat reveal: DIFFERENT in 1 turn(s); first turn 7: host 1, client 0") for x in out)
    assert any(x.startswith("EVENTS: bombard: DIFFERENT in 1 turn(s); first turn 8: host 1, client 1; host only:")
               and "hidden_ai" in x for x in out)


def test_the_totals_compare_past_the_cap(tmp_path):
    t2 = TOTALS0.replace("bombard decisions 0 (0 shown) digest 00000000", "bombard decisions 300 (256 shown) digest 12345678")
    t3 = TOTALS0.replace("bombard decisions 0 (0 shown) digest 00000000", "bombard decisions 301 (256 shown) digest 12345679")
    code, out = run(tmp_path, game(True, over={7: {"totals": t2}}), game(False, over={7: {"totals": t3}}))
    assert code == 1 and any(x.startswith("EVENTS: turn 7 totals DIFFER: host bombard orders 0") for x in out)


def test_a_reveal_that_did_not_write_or_was_cleared(tmp_path):
    bad = REV.replace("written=1", "written=0")
    code, out = run(tmp_path, game(True, extra={7: [bad]}), game(False, extra={7: [bad]}))
    assert code == 1 and any("the reveal did not write the bit" in x for x in out)
    cleared = REV.replace("after the battle=1", "after the battle=0")
    code, out = run(tmp_path, game(True, extra={7: [cleared]}), game(False, extra={7: [cleared]}))
    assert code == 0 and any(x.startswith("EVENTS: NOTE host: turn 7: the bit was cleared again") for x in out)


def test_resynch_and_engine_differences(tmp_path):
    host = game(True, over={7: {"cmp": "DIFFERS (mine/theirs: vehicles 4/40)"}},
                extra={7: ["[uimod] netsync: turn 7 resynch sent #1: VEHICLES (type 37, id 0) -- the host repairs a "
                           "machine whose checksum differed"]})
    code, out = run(tmp_path, host, game(False))
    assert code == 1
    assert "ENGINE: host: turn 7, against faction 2's checksum: DIFFERS (mine/theirs: vehicles 4/40)" in out
    assert "RESYNCH: 1 resynch synch call(s), turns 7" in out
    assert "RESYNCH: host: turn 7: VEHICLES (type 37, id 0) -- the host repairs a machine whose checksum differed" in out


def test_unit_dump_diff(tmp_path):
    def dump(owner_of_3):
        return ["[uimod] netsync: turn 8 unit dump (one-shot: the first checksum difference this session, against "
                "faction 2's): 4 units as they stood at this turn's engine checksum"] + [
            f"[uimod] netsync: turn 8 unit {i}: owner={owner_of_3 if i == 3 else 1} unit=2 at {i},{i} state=00000000 "
            f"flags=0000 order=0 wp=0,0 moves=0 damage=0 morale=0 vis=00 home=-1" for i in range(4)]
    code, out = run(tmp_path, game(True, extra={8: dump(1)}), game(False, extra={8: dump(5)}))
    assert "UNIT DUMP: turn 8: 1 of 4 units differ" in out
    assert any(x.startswith("UNIT DUMP: unit 3: host owner=1 ") and "client owner=5 " in x for x in out)


def test_unit_dump_ignores_the_activating_machines_state_bit(tmp_path):
    def dump(state):
        return ["[uimod] netsync: turn 8 unit dump (one-shot: the first checksum difference this session, against "
                "faction 2's): 2 units as they stood at this turn's engine checksum"] + [
            f"[uimod] netsync: turn 8 unit {i}: owner=1 unit=2 at {i},{i} state={state if i == 1 else '00000200'} "
            f"flags=0000 order=0 wp=0,0 moves=0 damage=0 morale=0 vis=00 home=-1" for i in range(2)]
    code, out = run(tmp_path, game(True, extra={8: dump("04000200")}), game(False, extra={8: dump("00000200")}))
    assert any(x.startswith("UNIT DUMP: turn 8: 0 of 2 units differ (1 more only in what each machine keeps") for x in out)
    code, out = run(tmp_path, game(True, extra={8: dump("08000200")}), game(False, extra={8: dump("00000200")}))
    assert "UNIT DUMP: turn 8: 1 of 2 units differ" in out


def test_the_last_network_game_is_used(tmp_path):
    """An earlier launch AND an earlier game in the same launch: only the last game's lines count."""
    earlier = game(True, turns=(1,), mask="00000001")
    h = tmp_path / "host.log"
    a = write(tmp_path / "a.log", earlier, 1000, 8).read_text()
    b = write(tmp_path / "b.log", earlier + game(True), 2000, 10).read_text()     # two games in one launch
    h.write_text(a + b, encoding="utf-8")
    c = write(tmp_path / "client.log", game(False), 3000, 9)
    code, out = main(h, c)
    assert code == 0, out
    assert "MASK: equal (host sent 000001FF; the client received the same, from a mod host)" in out
    code, out = main(h, c, "--host-pid", "1000")
    assert code == 1 and any(x.startswith("MASK: DIFFERENT: host sent 00000001") for x in out)


def test_a_single_player_launch_before_does_not_matter(tmp_path):
    code, out = run(tmp_path, game(True), game(False), host_pre=["[uimod] aivis stats: turn 3: whatever", fp(3, "end")])
    assert code == 0


def test_the_rotated_old_file_is_read_by_itself(tmp_path):
    lines = game(True)
    cut = len(lines) // 2
    write(tmp_path / "uimod.log.old", lines[:cut], 4242, 10)
    new = write(tmp_path / "uimod.log", lines[cut:], 4242, 11)
    c = write(tmp_path / "client.log", game(False), 777, 9)
    code, out = main(new, c)
    assert code == 0 and "FINGERPRINTS: 19 points on both machines, turns 5 to 8" in out
    named = write(tmp_path / "elsewhere.old", lines[:cut], 4242, 10)
    (tmp_path / "uimod.log.old").unlink()
    code, out = main(new, c, "--host-old", named)
    assert code == 0


def test_no_network_session(tmp_path):
    code, out = run(tmp_path, ["[uimod] aivis stats: turn 3: x"], game(False))
    assert code == 2 and out[0].startswith("RESULT: the host log")
    assert out[0].endswith("; a uimod.log has these lines only with [UIMod] DebugLog=1 in Alpha Centauri.ini, on both "
                           "machines)"), out[0]


def test_a_repeated_turn_pairs_by_occurrence(tmp_path):
    """A reload of the same turn writes its points again: the k-th occurrence pairs with the k-th."""
    code, out = run(tmp_path, game(True, turns=(6, 6, 7)), game(False, turns=(6, 6, 7)))
    assert code == 0 and "FINGERPRINTS: 19 points on both machines, turns 5 to 7" in out
    units = [H8] * 8
    units[0] = "1"
    client = game(False, turns=(6,)) + turn_lines(6, over={"end": {"units": units}}, host=False) + turn_lines(7, host=False)
    code, out = run(tmp_path, game(True, turns=(6, 6, 7)), client)
    assert "FINGERPRINTS: DIFFERS: the units of faction 0: first at turn 6 fp end (occurrence 2)" in out


def test_the_wrong_logs_order_is_flagged(tmp_path):
    code, out = run(tmp_path, game(False), game(True))
    assert code == 1 and "SESSION: WARNING the first log is not the host's or the second is not a client's" in out


def test_a_failed_install_is_inconclusive(tmp_path):
    code, out = run(tmp_path, game(True, install="NOT installed (unexpected bytes)"), game(False))
    assert code == 3 and out[0].startswith("RESULT: INCONCLUSIVE")
    assert any(x.startswith("SESSION: host: upkeep points NOT installed (unexpected bytes)") for x in out)


def test_no_turn_in_common_is_inconclusive(tmp_path):
    client = [x for x in game(False) if " fp " not in x]
    code, out = run(tmp_path, game(True), client)
    assert code == 3 and "FINGERPRINTS: none in common (did both machines play the same turns?)" in out


# ---- round 2 of the audit (2026-11-27): each of these pins a verdict a mutation of the tool got through ------------

def test_a_human_defenders_reveal_bits_are_their_own_view(tmp_path):
    human_def = REV.replace("defender faction 3 (AI)", "defender faction 2 (human)")
    other = human_def.replace("before=0", "before=1")
    code, out = run(tmp_path, game(True, extra={7: [human_def]}), game(False, extra={7: [other]}))
    assert code == 0, out
    assert "EVENTS: combat reveal: 1 on each machine, the same in every turn" in out
    assert any(x.startswith("EVENTS: a human defender's own view of a reveal differs") for x in out)
    ai_def = REV.replace("before=0", "before=1")
    code, out = run(tmp_path, game(True, extra={7: [REV]}), game(False, extra={7: [ai_def]}))
    assert code == 1, "an AI defender's bits must agree"


def test_events_outside_the_common_turns_do_not_count(tmp_path):
    code, out = run(tmp_path, game(True, extra={("pre", 8): [B1]}), game(False, turns=(6, 7)))
    assert code == 0, out


def test_a_per_faction_difference_the_logs_end_on_is_undecided(tmp_path):
    units = [H8] * 8
    units[3] = "3"
    host = game(True, turns=(6,)) + turn_lines(7)[:4]
    client = game(False, turns=(6,)) + turn_lines(7, host=False, over={"ai 3": {"units": units}})[:4]
    code, out = run(tmp_path, host, client)
    assert code == 3, out
    assert any(x.startswith("FINGERPRINTS: undecided: the units of faction 3 at turn 7 fp ai 3") for x in out)


def test_a_log_ending_mid_turn_is_not_one_sided(tmp_path):
    host = game(True)
    client = game(False, turns=(6, 7)) + turn_lines(8, host=False)[:2]       # the client stopped after upkeep 2
    code, out = run(tmp_path, host, client)
    assert code == 0, out
    assert not any("written by the" in x for x in out)


def test_a_hash_missing_on_one_side_differs(tmp_path):
    client = [x.split(" tiles=")[0] if " fp checksum:" in x else x for x in game(False)]
    code, out = run(tmp_path, game(True), client)
    assert code == 1 and any("which tiles faction 0 has seen" in x and "DIFFERS" in x for x in out)


def test_an_off_pin_thinker_is_inconclusive(tmp_path):
    def off(lines):
        return [x.replace("Thinker: the supported build", "Thinker: loaded, NOT the supported build") for x in lines]
    code, out = run(tmp_path, off(game(True)), off(game(False)))
    assert code == 3 and any(x.startswith("SESSION: Thinker is not the supported build") for x in out)


def test_a_rotated_header_falls_back_to_the_goes_on_line(tmp_path):
    def cut(lines):
        return [x for x in lines if "network game at turn" not in x]
    code, out = run(tmp_path, cut(game(True)), cut(game(False)))
    assert code == 3, out                       # the mask went with the header: inconclusive, not a difference
    assert any(x.startswith("SESSION: a log's 'network game at turn' line rotated away") for x in out)
    assert "FINGERPRINTS: every point agrees on what every machine must agree on" in out


def test_the_human_mask_follows_the_turn(tmp_path):
    """Faction 2 is human until turn 6, then the AI takes it over: its view must agree from turn 7 on."""
    vis = [H8] * 8
    vis[2] = "2"
    over = {t: {"humans": "02", "over": {p: {"vis": vis} for p in ("checksum", "end")}} for t in (7, 8)}
    host = game(True, over={t: {"humans": "02"} for t in (7, 8)})
    code, out = run(tmp_path, host, game(False, over=over))
    # turn 7's checksum comes before its "goes on" line: faction 2 was still human there (its own view); from turn 7's
    # end on the AI has it, and its view must agree
    assert code == 1 and "FINGERPRINTS: DIFFERS: which units faction 2 sees: first at turn 7 fp end" in out, out


@pytest.mark.parametrize("what,line", [
    ("humans", "SESSION: the machines disagree on who is human (06 / 0E)"),
    ("build", "SESSION: DIFFERENT builds on the two machines (uimod or Thinker)"),
])
def test_session_disagreements_fail(tmp_path, what, line):
    client = game(False)
    if what == "humans":
        client = [x.replace("human factions=06", "human factions=0E") if "network game at turn" in x else x
                  for x in client]                 # the header only: the per-turn lines have their own test
    else:
        client = [x.replace("uimod 1.0.2;", "uimod 1.0.1;") if "network game at turn" in x else x for x in client]
    code, out = run(tmp_path, game(True), client)
    assert code == 1 and line in out


def test_a_different_engine_checksum_line_fails(tmp_path):
    code, out = run(tmp_path, game(True), game(False, over={7: {"engine": "game=1 leaders=2 map=3 vehicles=9 bases=5 "
                                                                         "sections=6,7,8,9,A,B,C,D,E,F,10,11,12,13,14,15"}}))
    assert code == 1 and "ENGINE: 3 checksums on both machines, 1 differ, the first at turn 7" in out


def test_a_dump_line_of_another_turn_is_not_read(tmp_path):
    head = ("[uimod] netsync: turn 8 unit dump (one-shot: the first checksum difference this session, against "
            "faction 2's): 1 units as they stood at this turn's engine checksum")
    unit = "[uimod] netsync: turn {} unit 0: owner={} unit=2 at 0,0"
    code, out = run(tmp_path, game(True, extra={8: [head, unit.format(8, 1), unit.format(9, 7)]}),
                    game(False, extra={8: [head, unit.format(8, 1), unit.format(9, 5)]}))
    assert "UNIT DUMP: turn 8: 0 of 1 units differ" in out


def test_the_mask_order_matters(tmp_path):
    host = game(True, extra={7: ["[uimod] aivis: settings mask sent to clients=000001FE"]})
    client = [x.replace("host settings mask=000001FF", "host settings mask=000001FE") for x in game(False)]
    client = client + ["[uimod] aivis: host settings mask=000001FF (mod host)"]
    code, out = run(tmp_path, host, client)
    assert code == 1 and any(x.startswith("MASK: DIFFERENT") for x in out)


def test_the_resynch_count_alone_does_not_fail_the_totals(tmp_path):
    t_host = TOTALS0.replace("resynchs 0 (0 shown)", "resynchs 2 (2 shown)")
    code, out = run(tmp_path, game(True, over={7: {"totals": t_host}}), game(False))
    assert not any("totals DIFFER" in x for x in out)


def test_past_the_cap_only_the_totals_compare(tmp_path):
    t = TOTALS0.replace("bombard decisions 0 (0 shown) digest 00000000", "bombard decisions 300 (256 shown) digest 12345678")
    code, out = run(tmp_path, game(True, over={8: {"totals": t}}, extra={("pre", 8): [B1]}),
                    game(False, over={8: {"totals": t}}, extra={("pre", 8): [B2.replace("#2", "#1")]}))
    assert code == 0, out


@pytest.mark.parametrize("client_hidden,verdict,line", [
    ("12(1)=04 40(3)=03", 1, "HIDDEN UNITS: DIFFERENT: 1; first turn 6: unit 40 (faction 3): seen bits 02/03 "
                              "(an AI's or the natives' view)"),
    ("12(1)=06 40(3)=02", 0, "HIDDEN UNITS: a human player's own view differs (kept per machine): turn 6: unit 12: "
                              "seen bits 04/06"),
    ("12(1)=04", 1, "HIDDEN UNITS: DIFFERENT: 1; first turn 6: unit 40 is listed by the host only"),
])
def test_hidden_units(tmp_path, client_hidden, verdict, line):
    code, out = run(tmp_path, game(True), game(False, over={6: {"hidden": client_hidden}}))
    assert code == verdict and line in out, out


# ---- round 3 of the audit (2026-11-27): the mutations it found surviving --------------------------------------------

def test_a_difference_that_returns_at_a_later_full_point_is_decided(tmp_path):
    units = [H8] * 8
    units[3] = "3"
    over = {6: {"over": {"ai 3": {"units": units}}}, 8: {"over": {"checksum": {"units": units}}}}
    code, out = run(tmp_path, game(True), game(False, over=over))
    assert code == 1
    assert any(x.startswith("FINGERPRINTS: DIFFERS: the units of faction 3: first at turn 8 fp checksum") for x in out)
    assert any(x.startswith("FINGERPRINTS: transient: the units of faction 3 at turn 6 fp ai 3") for x in out)


def test_a_log_starting_later_is_not_one_sided(tmp_path):
    client = game(False, turns=(6, 7, 8))
    cut = next(i for i, x in enumerate(client) if " fp checksum:" in x)
    code, out = run(tmp_path, game(True), client[:3] + client[cut:])       # the client joins the log at turn 6 checksum
    assert not any("written by the" in x for x in out), out


def test_events_before_a_machine_covers_the_turn_are_not_compared(tmp_path):
    host = game(True, turns=(6, 7, 8), extra={("pre", 6): [B1.replace("turn 8", "turn 6")]})
    client = [x for x in game(False, turns=(6, 7, 8)) if "turn 6 totals" not in x]      # turn 6 not covered
    code, out = run(tmp_path, host, client)
    assert not any("EVENTS: bombard: DIFFERENT" in x for x in out), out


def test_totals_of_an_uncovered_turn_are_not_compared(tmp_path):
    t = TOTALS0.replace("bombard orders 0 (0 shown)", "bombard orders 3 (3 shown)")
    host = game(True, over={6: {"totals": t}})
    client = [x for x in game(False) if "turn 5 fp start" not in x and "turn 5:" not in x]
    client = [x.replace("network game at turn 5", "network game at turn 7") for x in client]
    code, out = run(tmp_path, host, client)
    assert not any("turn 6 totals DIFFER" in x for x in out), out


def test_a_hidden_units_owner_differs(tmp_path):
    code, out = run(tmp_path, game(True), game(False, over={6: {"hidden": "12(1)=04 40(4)=02"}}))
    assert code == 1 and "HIDDEN UNITS: DIFFERENT: 1; first turn 6: unit 40: owner 3/4" in out


def test_a_repeated_mask_line_is_one_mask(tmp_path):
    host = game(True, extra={6: ["[uimod] aivis: settings mask sent to clients=000001FF"]})
    code, out = run(tmp_path, host, game(False))
    assert code == 0 and "MASK: equal (host sent 000001FF; the client received the same, from a mod host)" in out


def test_who_is_human_per_turn(tmp_path):
    code, out = run(tmp_path, game(True), game(False, over={7: {"humans": "0E"}}))
    assert code == 1 and "SESSION: turn 7: the machines disagree on who is human (06 / 0E)" in out


def test_one_side_past_the_cap_skips_the_lines(tmp_path):
    t = TOTALS0.replace("bombard decisions 0 (0 shown) digest 00000000", "bombard decisions 300 (256 shown) digest 12345678")
    t2 = TOTALS0.replace("bombard decisions 0 (0 shown) digest 00000000", "bombard decisions 300 (300 shown) digest 12345678")
    code, out = run(tmp_path, game(True, over={8: {"totals": t}}, extra={("pre", 8): [B1]}),
                    game(False, over={8: {"totals": t2}}, extra={("pre", 8): [B2.replace("#2", "#1")]}))
    assert not any("EVENTS: bombard: DIFFERENT" in x for x in out), out


def test_a_view_is_a_humans_when_either_machine_says_so(tmp_path):
    vis = [H8] * 8
    vis[3] = "3"
    over = {7: {"humans": "0E"}, 8: {"humans": "0E", "over": {p: {"vis": vis} for p in ("checksum", "end")}}}
    code, out = run(tmp_path, game(True), game(False, over=over))
    assert any(x.startswith("FINGERPRINTS: a human view differs") and "faction 3" in x for x in out), out
    assert not any(x.startswith("FINGERPRINTS: DIFFERS: which units faction 3 sees") for x in out)


def test_two_clients(tmp_path):
    other = [x.replace("playing faction 2", "playing faction 3") for x in game(False)]
    code, out = run(tmp_path, game(False), other)
    assert code == 0 and "SESSION: two clients' logs (a game of three or more): the mask check does not apply" in out


def test_a_missing_mask_before_any_upkeep_is_inconclusive(tmp_path):
    host = [x for x in game(True, turns=()) if "settings mask" not in x]
    client = [x for x in game(False, turns=()) if "settings mask" not in x]
    code, out = run(tmp_path, host, client)
    assert code == 3 and "MASK: not written yet (no upkeep both logs cover)" in out


def test_a_rotated_log_keeps_its_install_lines(tmp_path):
    def cut(lines):
        return [x for x in lines if "network game at turn" not in x]
    host = cut(game(True, install="NOT installed (unexpected bytes)"))
    code, out = run(tmp_path, host, cut(game(False)))
    assert any(x.startswith("SESSION: host: upkeep points NOT installed") for x in out)


# ---- after round 4 (2026-11-27): its minors, and the mutations it found surviving ----------------------------------

def test_the_same_log_twice(tmp_path):
    code, out = run(tmp_path, game(False), game(False))
    assert code == 1 and "SESSION: both logs come from faction 2's machine (the same log twice?)" in out


def test_points_a_not_installed_line_explains_are_not_one_sided(tmp_path):
    client = [x for x in game(False, install="NOT installed (unexpected bytes)") if " fp upkeep " not in x]
    code, out = run(tmp_path, game(True), client)
    assert code == 3, out
    assert not any("written by the" in x for x in out)


def test_a_missing_mask_after_a_common_upkeep_differs(tmp_path):
    client = [x for x in game(False) if "host settings mask" not in x]
    code, out = run(tmp_path, game(True), client)
    assert code == 1 and "MASK: the client log has no 'host settings mask' line in this game" in out


def test_a_resynch_alone_fails(tmp_path):
    host = game(True, extra={7: ["[uimod] netsync: turn 7 resynch sent #1: MAP (type 5, id 0) -- the host repairs a "
                                 "machine whose checksum differed"]})
    code, out = run(tmp_path, host, game(False))
    assert code == 1 and out[0] == "RESULT: DIFFERENCES FOUND" and "RESYNCH: 1 resynch synch call(s), turns 7" in out


def test_the_wrong_order_alone_fails(tmp_path):
    """Only the role words swapped (each log keeps its own mask line): the order warning is the one failure."""
    host = [x.replace("this machine is the host", "this machine is a client") for x in game(True)]
    client = [x.replace("this machine is a client", "this machine is the host") for x in game(False)]
    code, out = run(tmp_path, host, client)
    assert code == 1 and "SESSION: WARNING the first log is not the host's or the second is not a client's" in out
    assert "MASK: equal (host sent 000001FF; the client received the same, from a mod host)" in out


def test_a_rotated_log_starts_at_its_first_goes_on_line(tmp_path):
    def cut(lines):
        return [x for x in lines if "network game at turn" not in x]
    host, client = cut(game(True)), cut(game(False))
    code, out = run(tmp_path, host, client)
    assert "FINGERPRINTS: 13 points on both machines, turns 6 to 8" in out, out


def test_a_rotated_header_still_checks_the_build(tmp_path):
    def cut(lines):
        return [x for x in lines if "network game at turn" not in x]
    client = [x.replace("uimod 1.0.2;", "uimod 1.0.1;") for x in cut(game(False))]
    code, out = run(tmp_path, cut(game(True)), client)
    assert code == 1 and "SESSION: DIFFERENT builds on the two machines (uimod or Thinker)" in out


def test_duplicate_totals_of_a_turn_keep_the_last(tmp_path):
    t = TOTALS0.replace("bombard orders 0 (0 shown)", "bombard orders 1 (1 shown)")
    host = game(True, extra={6: [f"[uimod] netsync: turn 6 totals: {t}"]})
    client = game(False, extra={6: [f"[uimod] netsync: turn 6 totals: {t}"]})
    code, out = run(tmp_path, host, client)
    assert not any("totals DIFFER" in x for x in out)
    code, out = run(tmp_path, host, game(False))
    assert any("turn 6 totals DIFFER" in x for x in out)


def test_hidden_units_over_several_lines_merge(tmp_path):
    h = game(True, extra={("pre", 7): []})
    extra_h = ["[uimod] netsync: turn 6 hidden units at the checksum: 90(3)=02"]
    extra_c = ["[uimod] netsync: turn 6 hidden units at the checksum: 90(3)=03"]
    host = []
    for x in game(True):
        host.append(x)
        if "turn 6 hidden units" in x:
            host += extra_h
    client = []
    for x in game(False):
        client.append(x)
        if "turn 6 hidden units" in x:
            client += extra_c
    code, out = run(tmp_path, host, client)
    assert code == 1 and "HIDDEN UNITS: DIFFERENT: 1; first turn 6: unit 90 (faction 3): seen bits 02/03 (an AI's or the natives' view)" in out
