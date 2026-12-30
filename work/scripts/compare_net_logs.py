r"""Compare the host's and a client's uimod.log from one network game (IN-GAME-CHECKS-5.6.md section 10).

Usage:
    compare_net_logs.py HOST_LOG CLIENT_LOG [--host-old FILE] [--client-old FILE]
                        [--host-pid N] [--client-pid N] [--expect FILE=SIZE,FNV|none ...]

Each log is the uimod.log of one machine. A uimod.log.old beside it (the log rotates at 4 MB) is read first
automatically; --host-old / --client-old name another one. The two machines' timestamps, process ids and other
lines do not matter: only the netsync / mask lines are read, paired by what they describe (turn, point, the event's
text), never by time. A log may hold several launches and games: the last network game (from its "network game at
turn" line on) is used, unless --host-pid / --client-pid picks the process.

What it reports (src\uimod\src\netsync.cpp and netsync_core.h write the lines):
  SESSION        which machine was the host, the build on each side, any piece that did not install
  MASK           the settings mask the host sent equals the one the client received
  FINGERPRINTS   for each hash, the first point where the machines differ. What every machine must agree on (the
                 units, their state and orders, what an AI or the natives see) decides the verdict at the FULL points
                 (start, checksum, end: after a barrier); a difference at a per-faction point (upkeep F, ai F) that
                 the next full point no longer shows is reported as transient. A human faction's own view (vis, map,
                 items, seen bases of a human player) may differ by the base game's design and is reported apart.
                 A point that only one machine wrote, within the turns both logs cover, is a difference.
  ENGINE         the engine's own checksum on each side, and every "engine checksum vs ... DIFFERS"
  EVENTS         bombard orders, bombard-scan decisions and combat reveals: the same events on both machines in
                 every turn (in any order), and the same per-turn totals (which count past the per-turn line cap)
  RESYNCH        every resynch the host sent, with its turn
  HIDDEN UNITS   each hidden-kind unit's seen bits at each checksum: the same on both machines (a human player's
                 own bits apart)
  UNIT DUMP      when both machines wrote the one-shot dump for the same turn: the units that differ

The Thinker-only baseline (IN-GAME-CHECKS-5.6.md section 10b: Thinker 5.6 built locally with a netsync logger,
no uimod.dll) writes the same lines to thinker-netsync.log under the tag "[thinker] netsync:"
and "uimod none" in its session lines (measured: "uimod loaded" when a uimod.dll is in the process, a difference);
give the two machines' thinker-netsync.log the same way. Between two such logs MASK, the bombard / reveal events and
HIDDEN UNITS do not apply; SESSION also checks the game files each machine ran ("game exe" / "game dll" lines: the
stock PRACX exe, PRACX's clean prax.dll and GOG's ddraw.dll, or --expect), and three sections are added:
  RANDOM         the map seed at each session's start (different seeds are a difference), then the random states at
                 each point, as a diagnosis: where the machines' generators parted, which one is drawn in the shared
                 part of the turn from states that differ between the machines (a NOTE), and what each drew in the
                 stretch to the first fingerprint or state difference. A fork never decides the verdict, which rests on the
                 game state above. Each generator's draws are counted per stretch between two points, on each machine
                 from its own state; a stretch in which a machine reseeded it is listed apart, never counted, and a
                 fork in a human phase (each machine's own players' actions) after the shared ones. The generators:
                 Thinker's random() (its draw counter; its seed is per machine by design), map_rand, the engine's
                 game_random and its C-runtime rand() (which many network messages reseed on the receiving machine).
                 No random-state point or no map seed on both machines is inconclusive.
  EVENTS         "ai order": each unit whose orders or waypoints an AI turn changed, the same on both machines
  STATE          the leaders, the bases, the techs and the secret projects, hashed at each full point: the checksum
                 points decide (a difference at a start or end point the next checksum no longer shows is transient)
  FIELD DUMP     the leader and base fields at every engine checksum, as a diagnosis: at the first STATE difference
                 (else the first dump where they differ) the fields every machine must agree on that differ, then
                 the fields that may differ by design

Exit code: 0 = the two machines agree, 1 = a difference, 2 = a log has no network game, 3 = inconclusive (no
difference, but a piece did not install on a machine, Thinker is not the supported build, the logs have no turn in
common, a per-faction difference is followed by no full point before the logs end, or two Thinker-only logs have
no random-state point in common).
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

STAMP = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) \[(\d+)\] (.*)$")
HEADER = re.compile(r"\[uimod\] netsync: network game at turn (-?\d+): this machine is (the host|a client), "
                    r"playing faction (\d+); human factions=([0-9A-F]{2}) alive=([0-9A-F]{2}); uimod ([\d.]+|none|loaded); "
                    r"Thinker: (.*)$")
MASK_SENT = re.compile(r"\[uimod\] aivis: settings mask sent to clients=([0-9A-F]{8})$")
MASK_RECV = re.compile(r"\[uimod\] aivis: host settings mask=([0-9A-F]{8}) \((mod host|vanilla host)\)$")
FP = re.compile(r"\[uimod\] netsync: turn (-?\d+) fp (start|end|checksum|upkeep \d+|ai \d+): (.*)$")
ENGINE = re.compile(r"\[uimod\] netsync: turn (-?\d+) engine checksum: (.*)$")
VERSUS = re.compile(r"\[uimod\] netsync: turn (-?\d+) engine checksum vs faction (\d+)'s: (.*)$")
EVENT = re.compile(r"\[uimod\] netsync: turn (-?\d+) (resynch sent|bombard order|bombard|combat reveal|ai order) #(\d+): "
                   r"(.*)$")
TOTALS = re.compile(r"\[uimod\] netsync: turn (-?\d+) totals: (.*)$")
DUMP_HEAD = re.compile(r"\[uimod\] netsync: turn (-?\d+) unit dump \(")
VIS = re.compile(r"\bvis=([0-9A-F]{2})\b")    # a unit line's seen bits
UNIT_STATE = re.compile(r"\bstate=([0-9A-F]{8})\b")  # a unit line's state word
#: The state bit the machine whose player activates a unit sets alone (netsync_core.h kStateLocal; the fingerprint leaves
#: it out, owner 2026-12-24): a unit dump line that differs only there is kept per machine, like a human's own view.
STATE_LOCAL = 0x4000000
UNIT = re.compile(r"\[uimod\] netsync: turn (-?\d+) unit (\d+): (.*)$")
INSTALL = re.compile(r"\[uimod\] (?:thinker|netsync): network-game sync lines: (.*)$")
GOESON = re.compile(r"\[uimod\] netsync: turn (-?\d+): this machine is (the host|a client), playing faction (\d+); "
                    r"human factions=([0-9A-F]{2}) alive=([0-9A-F]{2}); uimod ([\d.]+|none|loaded); Thinker: (.*) "
                    r"\(the network game goes on\)$")
HIDDEN = re.compile(r"\[uimod\] netsync: turn (-?\d+) hidden units at the checksum: (.*)$")
HIDDEN_ONE = re.compile(r"^(\d+)\((\d+)\)=([0-9A-F]{2})$")
BITS = re.compile(r"before=(\d) written=(\d) after the battle=(.+)$")
DEFENDER = re.compile(r"defender faction (\d+) \((human|AI|natives)\);")
# the Thinker-only baseline (Thinker 5.6 with a netsync logger, thinker-netsync.log; "uimod none" in its session lines)
THINKER_TAG = "[thinker] netsync: "
RNG = re.compile(r"\[uimod\] netsync: turn (-?\d+) rng (start|end|checksum|(?:before )?(?:upkeep|ai) \d+): "
                 r"thinker=([0-9A-F]{8}) draws=(\d+) map=([0-9A-F]{8}) engine=([0-9A-F]{8}) "
                 r"game_random=([0-9A-F]{8})$")
FIELD_HEAD = re.compile(r"\[uimod\] netsync: turn (-?\d+) field dump \(")
FIELD = re.compile(r"\[uimod\] netsync: turn (-?\d+) (faction|base) (\d+): (.*)$")
# the field dump's fields that may differ between machines by design (the state hash leaves them out)
PER_MACHINE_FIELDS = {"player_flags", "diplo_status", "diplo_agenda", "hurry_cost_total", "state_flags", "in_checksum"}
STATE = re.compile(r"\[uimod\] netsync: turn (-?\d+) state (start|checksum|end): factions=((?:[0-9A-F]{8},){7}[0-9A-F]{8}) "
                   r"bases=([0-9A-F]{8}) n=(\d+) techs=([0-9A-F]{8}) projects=([0-9A-F]{8})$")
AT = re.compile(r"\bat (-?\d+,-?\d+)")    # a field dump's "at x,y": one field
LCG_LIMIT = 1 << 16                     # draws counted between two states of a generator, at most
MAPSEED = re.compile(r"\[uimod\] netsync: turn (-?\d+) map seed ([0-9A-F]{8})$")
GAMEFILE = re.compile(r"\[uimod\] netsync: turn (-?\d+) game (exe|dll): (.*?)(?: not loaded|, (\d+) bytes, fnv "
                      r"([0-9A-F]{8}))$")
# the game files a Thinker-only baseline must run (size, FNV-1a of the file): the stock PRACX exe (MD5 2d0b1438),
# PRACX's clean prax.dll (89a0037b) and GOG's ddraw.dll, DDrawCompat (f64472b6); --expect replaces one
STOCK_FILES = {"exe": ("3084288", "326CFD74"), "prax.dll": ("305152", "985E831D"), "ddraw.dll": ("2835968", "A8736005")}
EXPECTED = dict(STOCK_FILES)

FULL = ("start", "checksum", "end")
VIEWS = {"vis": ("which units faction {} sees", 0), "map": ("which tiles faction {} has seen", 0),
         "items": ("what faction {} remembers of the tiles", 1), "seenbases": ("which bases faction {} has seen", 0)}
UNITS = "the units of faction {}"
PARTS = ("unit positions / damage / moves (pos)", "unit state and flags (state)", "unit orders and waypoints (order)")
EVENT_KINDS = ("bombard order", "bombard", "combat reveal")
THINKER_EVENT_KINDS = ("ai order",)
TOTAL_NAMES = {"bombard order": "bombard orders", "bombard": "bombard decisions", "combat reveal": "combat reveals",
               "ai order": "ai orders"}
TOTAL_PART = re.compile(r"(bombard orders|bombard decisions|combat reveals|ai orders|resynchs) (\d+) \((\d+) shown\) "
                        r"digest ([0-9A-F]{8})")


def read_lines(paths: list[Path]) -> list[tuple[str | None, str]]:
    out = []
    for p in paths:
        for raw in p.read_text(encoding="utf-8", errors="replace").splitlines():
            m = STAMP.match(raw)
            pid, text = (m.group(2), m.group(3)) if m else (None, raw)
            if text.startswith(THINKER_TAG):         # thinker-netsync.log: the same lines under Thinker's tag
                text = "[uimod] netsync: " + text[len(THINKER_TAG):]
            out.append((pid, text))
    return out


def pick_session(lines: list[tuple[str | None, str]], pid: str | None) -> list[str] | None:
    """The chosen process's lines from its last network-game header on, after its install lines."""
    if pid is None:
        for p, text in reversed(lines):
            if HEADER.search(text):
                pid = p
                break
        else:
            return None
    mine = [t for p, t in lines if p == pid]
    heads = [i for i, t in enumerate(mine) if HEADER.search(t)]
    if not heads:
        return None
    return [t for t in mine[:heads[-1]] if INSTALL.search(t)] + mine[heads[-1]:]


def pick_rotated(lines: list[tuple[str | None, str]], pid: str | None) -> list[str] | None:
    """No header left (the log rotated past it): the last process's lines from its first 'goes on' line."""
    if pid is None:
        for p, text in reversed(lines):
            if GOESON.search(text):
                pid = p
                break
        else:
            return None
    mine = [t for p, t in lines if p == pid]
    first = next((i for i, t in enumerate(mine) if GOESON.search(t)), None)
    return None if first is None else [t for t in mine[:first] if INSTALL.search(t)] + mine[first:]


def parse_fp(rest: str) -> dict[str, object]:
    out: dict[str, object] = {}
    for tok in rest.split():
        k, _, v = tok.partition("=")
        out[k] = v.split(",") if "," in v else v
    return out


def keyed(items) -> dict[tuple, object]:
    """(turn, what, payload) in order -> {(turn, what, occurrence): payload}."""
    seen: dict[tuple, int] = {}
    out = {}
    for turn, what, payload in items:
        k = (turn, what)
        seen[k] = seen.get(k, 0) + 1
        out[(turn, what, seen[k])] = payload
    return out


@dataclass
class Facts:
    header: re.Match | None = None
    sent: list[str] = field(default_factory=list)
    recv: list[tuple[str, str]] = field(default_factory=list)
    fps: list[tuple[int, str, dict]] = field(default_factory=list)
    engine: list[tuple[int, str, str]] = field(default_factory=list)
    versus: list[tuple[int, int, str]] = field(default_factory=list)
    events: dict[str, list[tuple[int, str]]] = field(default_factory=dict)
    totals: dict[int, str] = field(default_factory=dict)
    dumps: dict[int, dict[int, str]] = field(default_factory=dict)
    install: list[str] = field(default_factory=list)
    humans: dict[int, str] = field(default_factory=dict)      # turn -> the human mask (the turn's "goes on" line)
    goes_on: re.Match | None = None                             # the last "goes on" line (a header that rotated away)
    hidden: dict[int, dict[int, tuple[int, int]]] = field(default_factory=dict)   # turn -> id -> (owner, vis)
    rng: list[tuple[int, str, tuple]] = field(default_factory=list)   # (thinker, draws, map, engine, game_random)
    fields: dict[int, dict[tuple[str, int], str]] = field(default_factory=dict)  # turn -> (faction|base, id) -> text
    mapseeds: list[tuple[int, str]] = field(default_factory=list)   # (turn, the map seed) at each session's start
    states: list[tuple[int, str, dict]] = field(default_factory=list)  # (turn, point, the leaders/bases/... hashes)
    files: dict[str, tuple[str, str | None, str | None]] = field(default_factory=dict)  # exe|dll -> (name, size, fnv)


def facts(lines: list[str]) -> Facts:
    f = Facts()
    dump_turn = None
    field_turn = None
    for t in lines:
        if m := HEADER.search(t):
            f.header = m
        elif m := MASK_SENT.search(t):
            f.sent.append(m.group(1))
        elif m := MASK_RECV.search(t):
            f.recv.append((m.group(1), m.group(2)))
        elif m := FP.search(t):
            f.fps.append((int(m.group(1)), m.group(2), parse_fp(m.group(3))))
        elif m := ENGINE.search(t):
            f.engine.append((int(m.group(1)), "engine", m.group(2)))
        elif m := VERSUS.search(t):
            f.versus.append((int(m.group(1)), int(m.group(2)), m.group(3)))
        elif m := EVENT.search(t):
            f.events.setdefault(m.group(2), []).append((int(m.group(1)), m.group(4)))
        elif m := TOTALS.search(t):
            f.totals[int(m.group(1))] = m.group(2)
        elif m := DUMP_HEAD.search(t):
            dump_turn = int(m.group(1))
            f.dumps.setdefault(dump_turn, {})
        elif m := UNIT.search(t):
            if dump_turn is not None and int(m.group(1)) == dump_turn:
                f.dumps[dump_turn][int(m.group(2))] = m.group(3)
        elif m := INSTALL.search(t):
            f.install.append(m.group(1))
        elif m := GOESON.search(t):
            f.humans[int(m.group(1))] = m.group(4)
            f.goes_on = m
        elif m := HIDDEN.search(t):
            units = {}
            for tok in m.group(2).split():
                if u := HIDDEN_ONE.match(tok):
                    units[int(u.group(1))] = (int(u.group(2)), int(u.group(3), 16))
            f.hidden.setdefault(int(m.group(1)), {}).update(units)     # 120 to a line: one turn's lines merge
        elif m := STATE.search(t):
            f.states.append((int(m.group(1)), m.group(2), {"factions": m.group(3).split(","), "bases": m.group(4),
                                                          "n": m.group(5), "techs": m.group(6),
                                                          "projects": m.group(7)}))
        elif m := MAPSEED.search(t):
            f.mapseeds.append((int(m.group(1)), m.group(2)))
        elif m := GAMEFILE.search(t):
            key = "exe" if m.group(2) == "exe" else m.group(3).split(" ")[0].lower()   # as loaded: DDRAW.dll, prax.DLL
            f.files[key] = (m.group(3), m.group(4), m.group(5))
        elif m := RNG.search(t):
            f.rng.append((int(m.group(1)), m.group(2), (m.group(3), int(m.group(4)), m.group(5), m.group(6),
                                                        m.group(7))))
        elif m := FIELD_HEAD.search(t):
            field_turn = int(m.group(1))
            f.fields.setdefault(field_turn, {})
        elif m := FIELD.search(t):
            if field_turn is not None and int(m.group(1)) == field_turn:
                f.fields[field_turn][(m.group(2), int(m.group(3)))] = m.group(4)
    return f


def thinker_only(fa: "Facts") -> bool:
    """A log of the Thinker-only baseline's build (thinker-netsync.log: "uimod none", or "uimod loaded" when a
    uimod.dll was in that process after all -- a difference SESSION names)."""
    m = fa.header or fa.goes_on
    return bool(m) and m.group(6) in ("none", "loaded")


def lcg_steps(a: int, b: int, limit: int = LCG_LIMIT, mul: int = 214013, inc: int = 2531011) -> int | None:
    """The number of draws of a linear congruential generator (state = state * mul + inc, mod 2^32; by default the C
    runtime's rand()) from state a to state b, or None past `limit` (or reseeded)."""
    s = a
    for n in range(limit + 1):
        if s == b:
            return n
        s = (s * mul + inc) & 0xFFFFFFFF
    return None


NR = (1664525, 1013904223)               # Thinker's random() and map_rand, and the engine's game_random (the same LCG)
CRT = (214013, 2531011)                  # the C runtime's rand(): the engine's game_rand


def human_phase(p: tuple, k: tuple) -> bool:
    """The stretch holds a human phase (which runs per machine): up to an end point, or from a checksum on past a
    missing end point (a stretch from the start or an end to the next turn's upkeep is turn_upkeep: shared)."""
    return k[1] == "end" or (p[1] == "checksum" and k[1] != "end")


def stretch_name(p: tuple, k: tuple) -> str:
    """What runs between two random-state points p and k (gameturn.cpp's net turn loop)."""
    a, b = p[1], k[1]
    if a == "start" and b == "end":
        return f"turn {k[0]}, from the session's start to the end of the turn (no upkeep: a resumed turn)"
    if b == "end":
        return f"turn {k[0]}'s human phase (from the checksum to the end of the turn)"
    if human_phase(p, k):
        return (f"from turn {p[0]} rng {a} to turn {k[0]} rng {b} (a human phase and a turn's start: no end point "
                f"between)")
    if b.startswith("upkeep "):
        return f"faction {b.split()[1]}'s upkeep in turn {k[0]}"
    if b.startswith("ai "):
        return f"AI faction {b.split()[1]}'s turn in turn {k[0]}"
    if b == "checksum":
        return (f"turn {k[0]}'s upkeep after the AI turns (to the checksum)" if a.startswith("ai ")
                else f"turn {k[0]}'s upkeep after the factions' upkeeps (to the checksum; no AI turn)")
    if b.startswith("before ai "):
        return (f"turn {k[0]}'s upkeep between the factions' upkeeps and the AI turns (synch, research, designs, "
                f"the council)" if a.startswith("upkeep ") else f"turn {k[0]}'s upkeep between two AI turns")
    if b.startswith("before upkeep "):
        return (f"the start of turn {k[0]} (turn_upkeep: the random events, ...)" if a in ("start", "end")
                else f"turn {k[0]}'s upkeep between two factions' upkeeps")
    return f"from turn {p[0]} rng {a} to turn {k[0]} rng {b}"


def compare_rng(host: "Facts", client: "Facts", first_diff: tuple | None = None,
                tonly: bool = False, first_kind: str = "fp", span_info: dict | None = None
                ) -> tuple[list[str], bool, bool]:
    """The random states (Thinker-only logs), as a diagnosis: where the machines' generators parted, which one draws
    in the shared part of the turn from states that differ between the machines, and what each drew just before the
    first difference (`first_diff`: a key of a fingerprint point, or of a state point when `first_kind` is "state"). A fork never decides the verdict -- a draw on one
    machine only need not change any state the machines share; the fingerprints, the engine checksum and the events
    decide -- except the map seed itself ("map seed" line at the session's start).
    Each generator's draws are counted per stretch (between two consecutive points both logs have) on each machine,
    from that machine's own state, so a draw one machine alone took does not hide a later fork; a stretch in which a
    machine's generator was reseeded cannot be counted, and is listed apart. A stretch holding a human phase runs per
    machine (its players' own actions): its forks are expected and listed after the others.
      Thinker's random()   seeded per machine from its clock (random.cpp setup_random); its draw counter is compared
      map_rand             seeded per machine the same way; random_events reseeds it from the map's seed, from turn
                           75 - 10 x difficulty on (never under the Bell Curve rule, nor in a turn a perihelion begins
                           or ends); mapgen on the machine that generates the map
      game_random          the engine's own generator (state 0x9BB568): game_init seeds it from each machine's clock;
                           under Thinker nothing reseeds it in a network game
      the engine's rand()  the C runtime's: game_srand at a session's start (the map's seed), at a supply pod, at an
                           Ironman load, and at many network messages (NetDaemon_process_message reseeds the receiver
                           from the sender's clock: next turn, next upkeep, unit moves, ...)
    Returns (lines, bad, inconclusive)."""
    lines: list[str] = []
    bad = inconclusive = False
    hs, cs = host.mapseeds, client.mapseeds
    if tonly and (not hs or not cs):
        lines.append(f"RANDOM: the {'host' if not hs else 'client'} log has no 'map seed' line")
        inconclusive = True
    for a, b in zip(hs, cs):
        if a[1] != b[1]:
            lines.append(f"RANDOM: DIFFERS: the map seed at the session's start (turn {a[0]}): host {a[1]}, client "
                         f"{b[1]}: the machines hold different games")
            bad = True
            break
    else:
        if hs and cs:
            lines.append(f"RANDOM: the map seed is the same on both machines ({hs[-1][1]})")
    hk, ck = keyed(host.rng), keyed(client.rng)
    common = [k for k in hk if k in ck]
    if not common:
        return lines + ["RANDOM: no random-state point on both machines (not this build's lines?)"], bad, True

    def where(k):
        return f"turn {k[0]} rng {k[1]}{f' (occurrence {k[2]})' if k[2] > 1 else ''}"
    lines.append(f"RANDOM: {len(common)} random-state points on both machines (a fork below is a cause to look at, "
                 f"not the verdict: the game state above decides)")
    stretches = list(zip(common, common[1:]))
    first = common[0]

    def drew(x):
        return isinstance(x, int) and x > 0

    def lcg(i, mul_inc):
        cache = {}

        def counts(fk, p, k):
            if hk[p][i] == ck[p][i] and hk[k][i] == ck[k][i]:
                return 0 if fk[p][i] == fk[k][i] else "same"     # equal at both ends: as many draws on both
            key = (id(fk), p, k)
            if key not in cache:
                cache[key] = lcg_steps(int(fk[p][i], 16), int(fk[k][i], 16), mul=mul_inc[0], inc=mul_inc[1])
            return cache[key]
        return counts

    def show(x):
        return "reseeded" if x is None else "as many as the other" if x == "same" else f"+{x}"

    gens = [("Thinker's random()", 0, lambda fk, p, k: fk[k][1] - fk[p][1]), ("map_rand", 2, lcg(2, NR)),
            ("game_random", 4, lcg(4, NR)), ("the engine's rand()", 3, lcg(3, CRT))]

    def generator(name, i, counts):
        shared_forks, human_forks, unknown, notes = [], [], 0, []
        for p, k in stretches:
            a, b = counts(hk, p, k), counts(ck, p, k)
            # drawn (a count proves it, a reseed does not) while the states differ at both ends of a shared stretch
            if not human_phase(p, k) and hk[p][i] != ck[p][i] and hk[k][i] != ck[k][i] and (drew(a) or drew(b)):
                notes.append((p, k))
            if a is None or b is None:
                unknown += 1
            elif a != b:
                (human_forks if human_phase(p, k) else shared_forks).append((p, k, a, b))
        if notes:
            p, k = notes[0]
            lines.append(f"RANDOM: NOTE {name} is drawn in the shared part of the turn while its state differs between "
                         f"the machines (first in {stretch_name(p, k)}, from {where(p)}; {len(notes)} such "
                         f"stretch(es) in all): whatever it decides there can differ between the machines")
        if not shared_forks and not human_forks:
            lines.append(f"RANDOM: {name}: as many draws on both machines in every stretch that could be counted")
        for j, (p, k, a, b) in enumerate(shared_forks[:5]):
            lines.append(f"RANDOM: FORKED: {name}: {'first' if not j else 'also'} in {stretch_name(p, k)} (from "
                         f"{where(p)} to {where(k)}): host +{a}, client +{b} draws")
        if len(shared_forks) > 5:
            lines.append(f"RANDOM: FORKED: {name}: {len(shared_forks) - 5} more shared stretch(es)")
        if human_forks:
            p, k, a, b = human_forks[0]
            lines.append(f"RANDOM: {name}: forked in {len(human_forks)} human phase(s) (each machine's own players' "
                         f"actions: expected), first in {stretch_name(p, k)}: host +{a}, client +{b} draws")
        if unknown:
            lines.append(f"RANDOM: {name}: {unknown} stretch(es) not counted (reseeded on a machine, or more than "
                         f"{LCG_LIMIT} draws)")

    # Thinker's random(): the seed (per machine by design); its draws by its counter
    same0 = hk[first][0] == ck[first][0]
    lines.append(f"RANDOM: Thinker's random() seed {'is the same on both machines' if same0 else 'differs'} at "
                 f"{where(first)}" + ("" if same0 else " (each machine seeds it from its own clock: random.cpp "
                                                       "setup_random)"))
    generator(*gens[0])
    # map_rand: each machine's own seed until random_events reseeds it from the map
    agree = next((i for i, k in enumerate(common) if hk[k][2] == ck[k][2]), None)
    if agree is None:
        lines.append("RANDOM: map_rand holds each machine's own seed at every point (random_events reseeds it from "
                     "the map's seed from turn 75 - 10 x difficulty on, never under the Bell Curve rule)")
    elif agree:
        lines.append(f"RANDOM: map_rand agrees from {where(common[agree])} on (before it, each machine's own seed: "
                     f"random_events reseeds it from the map's seed)")
    else:
        lines.append(f"RANDOM: map_rand's state is the same on both machines at {where(first)}")
    generator(*gens[1])
    for name, i, counts in gens[2:]:
        lines.append(f"RANDOM: {name}: {'the same state on both machines' if hk[first][i] == ck[first][i] else 'a different state on each machine'}"
                     f" at {where(first)}")
        generator(name, i, counts)
    # what each generator drew in the stretch that ends at the first fingerprint or state difference
    what = "fingerprint" if first_kind == "fp" else "state"
    if first_diff is not None:
        k = (first_diff[0], first_diff[1], first_diff[2])
        if first_kind == "state" and span_info:
            # a state difference: the span from where the machines last agreed to the checksum that decides it (where
            # it was first seen is named: often an end point before it), each generator's draws summed on each
            # machine, the shared stretches (upkeeps, AI turns) apart from the human phases (each machine's own
            # players' actions)
            fr, label, seen = span_info["from"], span_info["label"], span_info["seen"]
            if fr in hk and fr in ck and k in hk and k in ck and common.index(fr) < common.index(k):
                lo, hi = common.index(fr), common.index(k)
                span = list(zip(common[lo:hi], common[lo + 1:hi + 1]))
                parts = []
                for (name, i, counts), mul_inc in zip(gens, (None, NR, NR, CRT)):
                    def total(fk, stretches):
                        if mul_inc is None:
                            return sum(fk[b][1] - fk[a][1] for a, b in stretches)
                        steps = [lcg_steps(int(fk[a][i], 16), int(fk[b][i], 16), mul=mul_inc[0], inc=mul_inc[1])
                                 for a, b in stretches]
                        return None if None in steps else sum(steps)
                    shared_part = [(a, b) for a, b in span if not human_phase(a, b)]
                    human_part = [(a, b) for a, b in span if human_phase(a, b)]
                    where_drawn = [stretch_name(a, b) for a, b in shared_part if hk[a][i] != ck[a][i]
                                   and (counts(hk, a, b) not in (0, None, "same")
                                        or counts(ck, a, b) not in (0, None, "same"))]
                    text = f"{name}"
                    if shared_part:
                        text += (f" shared host {show(total(hk, shared_part))}, client {show(total(ck, shared_part))}"
                                 + (f" (from states that differ, in {', '.join(where_drawn[:4])}"
                                    + (f" and {len(where_drawn) - 4} more" if len(where_drawn) > 4 else "") + ")"
                                    if where_drawn else ""))
                    if human_part:
                        text += (("," if shared_part else "") + f" human phase host {show(total(hk, human_part))}, "
                                 f"client {show(total(ck, human_part))}")
                    parts.append(text)
                lines.append(f"RANDOM: from turn {fr[0]} state {fr[1]} ({label}) to the checksum that decides the first "
                             f"state difference (turn {k[0]} state {k[1]}"
                             + (f"; {span_info.get('part', 'it')} first seen at turn {seen[0]} state {seen[1]}"
                                if seen != k else "") + "): "
                             + "; ".join(parts))
            elif fr in hk and fr in ck and fr == k:
                lines.append(f"RANDOM: the first state difference is at the first point both logs have (turn {k[0]} "
                             f"state {k[1]}): no span before it (the machines started from different games?)")
            else:
                lines.append(f"RANDOM: the first state difference (turn {k[0]} state {k[1]}) has no random-state point "
                             f"on both machines")
        elif k in hk and k in ck and common.index(k) == 0:
            lines.append(f"RANDOM: the first {what} difference is at the first point both logs have (turn {k[0]} "
                         f"{first_kind} {k[1]}): no stretch before it (the machines started from different games?)")
        elif k in hk and k in ck:
            p = common[common.index(k) - 1]
            parts = []
            for (name, i, counts), mul_inc in zip(gens, (None, NR, NR, CRT)):
                if mul_inc is None:            # Thinker's draw counter
                    a, b = counts(hk, p, k), counts(ck, p, k)
                else:                          # counted on each machine, never the "both equal" shortcut
                    a, b = (lcg_steps(int(fk[p][i], 16), int(fk[k][i], 16), mul=mul_inc[0], inc=mul_inc[1])
                            for fk in (hk, ck))
                parts.append(f"{name} host {show(a)}, client {show(b)}"
                             + (" (from states that differ)" if hk[p][i] != ck[p][i] else ""))
            lines.append(f"RANDOM: in the stretch to the first {what} difference "
                         + ("(undecided) " if first_kind == "fp" and span_info == "undecided" else "")
                         + f"(turn {k[0]} {first_kind} {k[1]}: {stretch_name(p, k)}): " + "; ".join(parts))
        else:
            lines.append(f"RANDOM: the first {what} difference (turn {first_diff[0]} {first_kind} {first_diff[1]}) has no "
                         f"random-state point on both machines")
    return lines, bad, inconclusive


def humans_at(fa: "Facts", turn: int, at_end: bool = False) -> int:
    """The human mask in force at a point of `turn`. A turn's "goes on" line is written at its end (before fp end): it
    holds for the end point; the turn's earlier points take the previous turn's (or the header's)."""
    best = None
    for t, mask in fa.humans.items():
        if (t <= turn if at_end else t < turn) and (best is None or t > best[0]):
            best = (t, mask)
    if best:
        return int(best[1], 16)
    later = sorted(t for t in fa.humans if t > turn)
    if fa.header:
        return int(fa.header.group(4), 16)
    return int(fa.humans[later[0]], 16) if later else 0


def dedupe(xs: list) -> list:
    return [x for i, x in enumerate(xs) if i == 0 or x != xs[i - 1]]


def components(d: dict, humans: int) -> dict[str, tuple[str, object, bool]]:
    """name -> (words, value, must_agree)."""
    out: dict[str, tuple[str, object, bool]] = {}
    for k, words in (("n", "the unit count"), ("tiles", "the map size"), ("bases", "the base count")):
        if k in d:
            out[k] = (words, d[k], True)
    for i, v in enumerate(d.get("units") or []):
        out[f"units[{i}]"] = (UNITS.format(i), v, True)
    for i, v in enumerate(d.get("parts") or []):
        out[f"parts[{i}]"] = (PARTS[i] if i < len(PARTS) else f"parts[{i}]", v, True)
    for k, (words, base) in VIEWS.items():
        for i, v in enumerate(d.get(k) or []):
            f = i + base
            human = bool((humans >> f) & 1)
            out[f"{k}[{f}]"] = (words.format(f) + (" (a human player's own view)" if human else ""), v, not human)
    return out


def compare(host: Facts, client: Facts) -> tuple[list[str], int]:
    lines: list[str] = []
    bad = False
    inconclusive = False

    # SESSION
    hh, ch = host.header, client.header
    if not hh or not ch:
        lines.append("SESSION: a log's 'network game at turn' line rotated away: its first 'goes on' line is used")
    # the build checks hold on the "goes on" lines too (groups 6 and 7 in both patterns)
    hb, cb = hh or host.goes_on, ch or client.goes_on
    if (not hh or not ch) and hb and cb:
        if hb.group(6) != cb.group(6) or hb.group(7) != cb.group(7):
            lines.append("SESSION: DIFFERENT builds on the two machines (uimod or Thinker)")
            bad = True
        if "NOT the supported" in hb.group(7) or "NOT the supported" in cb.group(7):
            lines.append("SESSION: Thinker is not the supported build: its per-faction points, bombard orders, reveals "
                         "and resynch lines are not written")
            inconclusive = True
    tonly = thinker_only(host) and thinker_only(client)
    for side, m in (("host", hb), ("client", cb)):
        if m and m.group(6) == "loaded":
            lines.append(f"SESSION: DIFFERS: uimod.dll is loaded on the {side}'s machine: not a Thinker-only baseline")
            bad = True
    if tonly:
        for side, fa in (("host", host), ("client", client)):
            for key, want in EXPECTED.items():
                got = fa.files.get(key)
                what = "the game exe" if key == "exe" else key
                if got is None:
                    lines.append(f"SESSION: the {side} log has no 'game {'exe' if key == 'exe' else 'dll'}' line for "
                                 f"{what}")
                    inconclusive = True
                elif want is None:
                    if got[1] is not None:
                        lines.append(f"SESSION: DIFFERS: the {side} loaded {got[0]} ({got[1]} bytes), expected none")
                        bad = True
                elif (got[1], got[2]) != want or (key != "exe" and got[0].lower() != key):
                    lines.append(f"SESSION: DIFFERS: the {side} ran {got[0]}" + (f" ({got[1]} bytes, fnv {got[2]})"
                                 if got[1] else " not loaded") + f", not the expected {what} ({want[0]} bytes, fnv "
                                 f"{want[1]}{': the stock one' if STOCK_FILES.get(key) == want else ''})")
                    bad = True
        ok = [k for k in EXPECTED if all(fa.files.get(k) and (fa.files[k][1], fa.files[k][2]) == EXPECTED[k]
                                         for fa in (host, client))]
        if ok:
            lines.append("SESSION: both machines ran the expected " + ", ".join(
                (f"game exe ({host.files['exe'][0]})" if k == "exe" else k)
                + (" (stock)" if STOCK_FILES.get(k) == EXPECTED[k] else "") for k in ok))
    if hb and cb and hb.group(3) == cb.group(3):
        lines.append(f"SESSION: both logs come from faction {hb.group(3)}'s machine (the same log twice?)")
        bad = True
    if hh and ch:
        lines.append(f"SESSION: host log: {hh.group(2)}, faction {hh.group(3)}, uimod {hh.group(6)}, Thinker {hh.group(7)}; "
                     f"client log: {ch.group(2)}, faction {ch.group(3)}, uimod {ch.group(6)}, Thinker {ch.group(7)}")
        two_clients = hh.group(2) == ch.group(2) == "a client"
        if two_clients:
            lines.append("SESSION: two clients' logs (a game of three or more): the mask check does not apply")
        elif hh.group(2) != "the host" or ch.group(2) != "a client":
            lines.append("SESSION: WARNING the first log is not the host's or the second is not a client's")
            bad = True
        if hh.group(6) != ch.group(6) or hh.group(7) != ch.group(7):
            lines.append("SESSION: DIFFERENT builds on the two machines (uimod or Thinker)")
            bad = True
        if hh.group(4) != ch.group(4):
            lines.append(f"SESSION: the machines disagree on who is human ({hh.group(4)} / {ch.group(4)})")
            bad = True
        if "NOT the supported" in hh.group(7) or "NOT the supported" in ch.group(7):
            lines.append("SESSION: Thinker is not the supported build: its per-faction points, bombard orders, reveals "
                         "and resynch lines are not written")
            inconclusive = True
    for t in sorted(set(host.humans) & set(client.humans)):
        if host.humans[t] != client.humans[t]:
            lines.append(f"SESSION: turn {t}: the machines disagree on who is human ({host.humans[t]} / {client.humans[t]})")
            bad = True
            break
    for side, fa in (("host", host), ("client", client)):
        for x in fa.install:
            if "NOT installed" in x:
                lines.append(f"SESSION: {side}: {x}")
                inconclusive = True

    # MASK (the host sends it at each upkeep, and logs it when it changes: a game loaded and left before its first
    # upkeep has none)
    sent, recv = dedupe(host.sent), dedupe([m for m, _ in client.recv])
    kinds = {k for _, k in client.recv}
    upkeep = bool({(t, p) for t, p, _ in host.fps if p == "checksum"} & {(t, p) for t, p, _ in client.fps if p == "checksum"})
    if tonly:
        lines.append("MASK: not applicable (Thinker-only logs: no Longevity Vaccine on either machine)")
    elif hh and ch and hh.group(2) == ch.group(2) == "a client":
        pass
    elif (not sent and not hh) or (not recv and not ch):
        lines.append("MASK: not in what is left of a rotated log (the mask is sent at the game's first upkeep)")
        inconclusive = True
    elif (not sent or not recv) and not upkeep:
        lines.append("MASK: not written yet (no upkeep both logs cover)")
        inconclusive = True
    elif not sent:
        lines.append("MASK: the host log has no 'settings mask sent to clients' line in this game")
        bad = True
    elif not recv:
        lines.append("MASK: the client log has no 'host settings mask' line in this game")
        bad = True
    elif sent == recv and kinds == {"mod host"}:
        lines.append(f"MASK: equal (host sent {', '.join(sent)}; the client received the same, from a mod host)")
    else:
        lines.append(f"MASK: DIFFERENT: host sent {', '.join(sent)}; client received {', '.join(recv)} "
                     f"({'/'.join(sorted(kinds))})")
        bad = True

    # FINGERPRINTS
    first_diff, first_kind = None, "fp"
    state_first = state_from = state_decide = state_span = None
    first_open = None
    hk, ck = keyed(host.fps), keyed(client.fps)
    common = [k for k in hk if k in ck]
    if not common:
        lines.append("FINGERPRINTS: none in common (did both machines play the same turns?)")
        inconclusive = True
    else:
        lo, hi = common[0][0], common[-1][0]
        one_sided = []                         # a point one machine wrote between two points both wrote
        for side, a, b in (("host", hk, ck), ("client", ck, hk)):
            order = list(a)
            shared = [i for i, k in enumerate(order) if k in b]
            other = client if side == "host" else host
            missing = {kind for kind in ("upkeep", "ai")
                       if any(f"{kind} points NOT installed" in x or "per-faction points NOT installed" in x
                              or f"per-faction points: {kind} NOT installed" in x or "not the supported Thinker" in x
                              for x in other.install)}
            for i, k in enumerate(order):
                if k not in b and shared and shared[0] < i < shared[-1]:
                    if k[1].split()[0] in missing:
                        continue             # the other machine said it could not write these (INCONCLUSIVE above)
                    one_sided.append((k, side))

        def comps(fa, d, turn, point):
            return components(d, humans_at(fa, turn, point == "end"))
        # every stretch of consecutive points where a hash differs ("a run") is classified on its own:
        #   decided    must agree at some point of it, and a full point (after a barrier) is in it
        #   transient  must agree, no full point in it, and a later full point exists (it agrees: it is not in the run)
        #   undecided  must agree, no full point in it, and the logs end before the next full point
        #   human      a human player's own view at every point of it
        names: list[str] = []
        state: dict[str, list] = {}            # name -> the open run [(key, must)]
        runs: list[tuple[str, list]] = []
        for k in common:
            a, b = comps(host, hk[k], k[0], k[1]), comps(client, ck[k], k[0], k[1])
            for name in list(a) + [x for x in b if x not in a]:
                if name not in names:
                    names.append(name)
                va, vb = a.get(name, (None, "absent", True)), b.get(name, (None, "absent", True))
                if va[1] != vb[1]:
                    state.setdefault(name, []).append((k, va[2] and vb[2], va[0] or vb[0]))
                elif name in state:
                    runs.append((name, state.pop(name)))
        runs += list(state.items())
        full_keys = [i for i, k in enumerate(common) if k[1] in FULL]
        decided, transient, open_end, info = [], [], [], []
        seen_class: set[tuple[str, str]] = set()
        for name, run in sorted(runs, key=lambda r: common.index(r[1][0][0])):
            first = run[0][0]
            where = f"turn {first[0]} fp {first[1]}{f' (occurrence {first[2]})' if first[2] > 1 else ''}"
            must_pts = [x for x in run if x[1]]
            words = (must_pts or run)[0][2]
            if not must_pts:
                cls, text = "human", f"{words} from {where}"
            else:
                mk = must_pts[0][0]
                mwhere = f"turn {mk[0]} fp {mk[1]}{f' (occurrence {mk[2]})' if mk[2] > 1 else ''}"
                fulls = [x[0] for x in must_pts if x[0][1] in FULL]
                last = common.index(run[-1][0])
                after = [common[i] for i in full_keys if i > last]
                if fulls:
                    cls = "decided"
                    if first_diff is None or common.index(mk) < common.index(first_diff):
                        first_diff = mk        # RANDOM reads the first decided difference (a transient one is not
                                               # where the games parted)
                    text = f"{words}: first at {mwhere}" + (f", still at turn {fulls[0][0]} fp {fulls[0][1]}"
                                                           if fulls[0] != mk else "")
                elif after:
                    cls, text = "transient", f"{words} at {mwhere} (turn {after[0][0]} fp {after[0][1]} agrees again)"
                else:
                    cls, text = "undecided", f"{words} at {mwhere} (the logs end before a full point after it)"
                    if first_open is None or common.index(mk) < common.index(first_open):
                        first_open = mk
            if (name, cls) in seen_class:
                continue                       # the first run of each kind per hash is enough to read
            seen_class.add((name, cls))
            {"decided": decided, "transient": transient, "undecided": open_end, "human": info}[cls].append(text)
        if first_diff is None and first_open is not None:
            first_diff = first_open            # nothing decided: RANDOM reads the first undecided difference
            state_from = "undecided"
        lines.append(f"FINGERPRINTS: {len(common)} points on both machines, turns {lo} to {hi}")
        if not decided:
            lines.append("FINGERPRINTS: every point agrees on what every machine must agree on"
                         if not transient else "FINGERPRINTS: the full points agree on what every machine must agree on")
        for x in decided:
            lines.append(f"FINGERPRINTS: DIFFERS: {x}")
            bad = True
        for x in transient:
            lines.append(f"FINGERPRINTS: transient: {x}")
        for x in open_end:
            lines.append(f"FINGERPRINTS: undecided: {x}")
            inconclusive = True
        for x in info:
            lines.append(f"FINGERPRINTS: a human view differs (the base game keeps it per machine): {x}")
        for k, side in one_sided[:10]:
            lines.append(f"FINGERPRINTS: DIFFERS: turn {k[0]} fp {k[1]} was written by the {side} only")
            bad = True

    # ENGINE
    he, ce = keyed(host.engine), keyed(client.engine)
    ecommon = [k for k in he if k in ce]
    ediff = [k for k in ecommon if he[k] != ce[k]]
    lines.append(f"ENGINE: {len(ecommon)} checksums on both machines, "
                 + ("all equal" if not ediff else f"{len(ediff)} differ, the first at turn {ediff[0][0]}"))
    bad |= bool(ediff)
    for side, fa in (("host", host), ("client", client)):
        for t, fct, text in fa.versus:
            if text.startswith("DIFFERS"):
                lines.append(f"ENGINE: {side}: turn {t}, against faction {fct}'s checksum: {text}")
                bad = True

    # STATE (Thinker-only logs: the leaders, bases, techs and secret projects at each FULL point; the engine's own
    # checksum of them is a byte-wise XOR that two changes can cancel, and leaves fields out)
    if tonly or host.states or client.states:
        sk, sc = keyed(host.states), keyed(client.states)
        scommon = [k for k in sk if k in sc]
        state_first = None
        if not scommon:
            lines.append("STATE: no state point on both machines")
            inconclusive = True
        else:
            words = [(f"the leader fields of faction {i}", lambda d, i=i: d["factions"][i]) for i in range(8)]
            words += [("the bases (their fields, and how many)", lambda d: (d["bases"], d["n"])),
                      ("who has which tech", lambda d: d["techs"]), ("the secret projects", lambda d: d["projects"])]
            # the checksum points decide: there every machine has just recomputed every base in the upkeep. A
            # start or end difference (a base screen's recompute on one machine, a base window closed at the turn's
            # end) that the next checksum point no longer shows is transient; with no checksum after it, undecided
            found, transient, undecided = [], [], []
            for name, get in words:
                diffs = [k for k in scommon if get(sk[k]) != get(sc[k])]
                at_checksum = [k for k in diffs if k[1] == "checksum"]
                if at_checksum:
                    # a start or end difference just before it (nothing agreed in between) is where it was first seen
                    c = at_checksum[0]
                    seen = c
                    for k in reversed(scommon[:scommon.index(c)]):
                        if k not in diffs:
                            break
                        seen = k
                    found.append((scommon.index(c), name, c, seen))
                else:
                    for k in diffs:                   # each start or end difference: a later checksum decides it
                        later = [c for c in scommon[scommon.index(k):] if c[1] == "checksum"]
                        (transient if later else undecided).append((name, k, later[0] if later else None))
            for _, name, k, seen in sorted(found):
                lines.append(f"STATE: DIFFERS: {name}: at turn {k[0]} state checksum"
                             + (f" (first seen at turn {seen[0]} state {seen[1]})" if seen != k else ""))
                bad = True
            by_name: dict[str, list] = {}
            for name, k, c in transient:
                by_name.setdefault(name, []).append((k, c))
            for name, items in by_name.items():               # the first of each part, then how many more
                (k, c) = items[0]
                lines.append(f"STATE: transient: {name} at turn {k[0]} state {k[1]} (turn {c[0]} state checksum agrees)"
                             + (f"; {len(items) - 1} more such point(s)" if len(items) > 1 else ""))
            for name, k, _ in undecided:
                lines.append(f"STATE: undecided: {name} at turn {k[0]} state {k[1]} (the logs end before a checksum "
                             f"point after it)")
                inconclusive = True
            if found:
                # RANDOM reads the span to where the first difference was first seen, from the last state point
                # where every part agreed (None: it was there from the first point both logs have)
                first_found = min(found, key=lambda f: scommon.index(f[3]))
                state_first, state_decide = first_found[3], first_found[2]
                get_first = dict(words)[first_found[1]]
                bad_keys = {k for name, get in words for k in scommon if get(sk[k]) != get(sc[k])}
                head = scommon[:scommon.index(state_first)]
                every = [k for k in head if k not in bad_keys]
                part_only = [k for k in head if get_first(sk[k]) == get_first(sc[k])]
                if every:
                    state_span = {"from": every[-1], "label": "where every part agreed"}
                elif part_only:
                    state_span = {"from": part_only[-1], "label": f"where {first_found[1]} last agreed"}
                else:                                        # that part differed from the first point on
                    state_span = {"from": state_first, "label": "the first point both logs have: it already differed "
                                                                 "there, so the machines may have started from "
                                                                 "different games (the save, or the join)"}
                state_span["seen"] = state_first
                state_span["part"] = first_found[1]
            elif not transient and not undecided:
                lines.append(f"STATE: {len(scommon)} state points on both machines agree (the leaders, the bases, the "
                             f"techs, the secret projects)")
            else:
                lines.append("STATE: every checksum point agrees (the leaders, the bases, the techs, the secret "
                             "projects)")
        # RANDOM reads the stretch to the earlier of the first fingerprint and the first state difference
        order = list(keyed(host.fps))
        if state_first and (first_diff is None or (state_first in order and first_diff in order
                                                   and order.index(state_first) < order.index(first_diff))):
            first_diff, first_kind = state_decide, "state"
            state_from = state_span

    # RANDOM (Thinker-only logs: the random states at each point)
    if host.rng or client.rng or tonly:
        rl, rbad, rinc = compare_rng(host, client, first_diff, tonly, first_kind, state_from)
        lines += rl
        bad |= rbad
        inconclusive |= rinc

    # EVENTS (only in turns BOTH logs cover from start to end: the turns whose totals both wrote. A session starts at a
    # turn's beginning -- its header -- or, in a rotated log, at a turn's "goes on" line, which the totals of that turn
    # precede: either way a turn with totals in the session was covered from its start.)
    def covered(fa, t):
        return t in fa.totals
    in_range = lambda t: covered(host, t) and covered(client, t)  # noqa: E731

    def capped(fa, kind, t):
        m = {x.group(1): (int(x.group(2)), int(x.group(3))) for x in TOTAL_PART.finditer(fa.totals.get(t, ""))}
        n, shown = m.get(TOTAL_NAMES[kind], (0, 0))
        return shown < n

    def body(fa, kind, t, x):
        """A reveal's bits for a HUMAN defender are that player's own view (kept per machine): compared apart."""
        if kind != "combat reveal":
            return x
        d = DEFENDER.search(x)
        if d and d.group(2) == "human":     # the defender's kind as the DLL saw it at the reveal
            return BITS.sub(lambda m: f"before=? written={m.group(2)} after the battle=?", x)
        return x       # (the DLL's digest of a reveal blanks the same bits: netsync.cpp WriteReveal)
    for kind in THINKER_EVENT_KINDS if tonly else EVENT_KINDS:
        he_ = [(t, x) for t, x in host.events.get(kind, []) if in_range(t)]
        ce_ = [(t, x) for t, x in client.events.get(kind, []) if in_range(t)]
        turns = sorted({t for t, _ in he_} | {t for t, _ in ce_})
        diffs = []
        for t in turns:
            if capped(host, kind, t) or capped(client, kind, t):
                continue                      # past the cap: the totals' digests compare them all
            a = sorted(body(host, kind, t, x) for tt, x in he_ if tt == t)
            b = sorted(body(client, kind, t, x) for tt, x in ce_ if tt == t)
            if a != b:
                only_a = [x for x in a if x not in b]
                only_b = [x for x in b if x not in a]
                diffs.append(f"turn {t}: host {len(a)}, client {len(b)}"
                             + (f"; host only: {only_a[0]}" if only_a else "") + (f"; client only: {only_b[0]}" if only_b else ""))
        if diffs:
            bad = True
            lines.append(f"EVENTS: {kind}: DIFFERENT in {len(diffs)} turn(s); first {diffs[0]}")
        else:
            lines.append(f"EVENTS: {kind}: {len(he_)} on each machine, the same in every turn")
    for t in sorted(set(host.totals) & set(client.totals)):
        a = [x.group(0) for x in TOTAL_PART.finditer(host.totals[t]) if x.group(1) != "resynchs"]   # host only
        b = [x.group(0) for x in TOTAL_PART.finditer(client.totals[t]) if x.group(1) != "resynchs"]
        if a != b:                            # both wrote the turn's totals: both covered it
            lines.append(f"EVENTS: turn {t} totals DIFFER: host {'; '.join(a)} / client {'; '.join(b)}")
            bad = True
    for side, fa in (("host", host), ("client", client)):
        for t, x in fa.events.get("combat reveal", []):
            m = BITS.search(x)
            if m and m.group(2) != "1":
                lines.append(f"EVENTS: {side}: turn {t}: the reveal did not write the bit: {x}")
                bad = True
            elif m and m.group(3) == "0":
                lines.append(f"EVENTS: NOTE {side}: turn {t}: the bit was cleared again before the battle returned: {x}")
    hr = {(t, x) for t, x in host.events.get("combat reveal", []) if in_range(t)}
    cr = {(t, x) for t, x in client.events.get("combat reveal", []) if in_range(t)}
    for t, x in sorted(hr ^ cr)[:5]:
        if body(host, "combat reveal", t, x) != x:      # (the line names its defender's kind)
            lines.append(f"EVENTS: a human defender's own view of a reveal differs (kept per machine): turn {t}: {x}")

    # HIDDEN UNITS (every hidden-kind unit's seen bits at each checksum)
    hdiff, hinfo = [], []
    for t in sorted(set(host.hidden) & set(client.hidden)):     # a checksum both machines reached
        hmask = humans_at(host, t)            # the checksum precedes the turn's "goes on" line
        a, b = host.hidden[t], client.hidden[t]
        for i in sorted(set(a) | set(b)):
            if i not in a or i not in b:
                hdiff.append(f"turn {t}: unit {i} is listed by the {'host' if i in a else 'client'} only")
                continue
            if a[i][0] != b[i][0]:
                hdiff.append(f"turn {t}: unit {i}: owner {a[i][0]}/{b[i][0]}")
                continue
            x = a[i][1] ^ b[i][1]
            if x & ~hmask & 0xFF:
                hdiff.append(f"turn {t}: unit {i} (faction {a[i][0]}): seen bits {a[i][1]:02X}/{b[i][1]:02X} "
                             f"(an AI's or the natives' view)")
            elif x:
                hinfo.append(f"turn {t}: unit {i}: seen bits {a[i][1]:02X}/{b[i][1]:02X}")
    if tonly:
        lines.append("HIDDEN UNITS: not written by Thinker-only logs")
    elif hdiff:
        bad = True
        lines.append(f"HIDDEN UNITS: DIFFERENT: {len(hdiff)}; first {hdiff[0]}")
        for x in hdiff[1:10]:
            lines.append(f"HIDDEN UNITS: {x}")
    else:
        lines.append(f"HIDDEN UNITS: the same at {len(set(host.hidden) & set(client.hidden))} checksum(s)")
    for x in hinfo[:5]:
        lines.append(f"HIDDEN UNITS: a human player's own view differs (kept per machine): {x}")

    # RESYNCH
    res = [(side, t, x) for side, fa in (("host", host), ("client", client)) for t, x in fa.events.get("resynch sent", [])]
    if not res:
        lines.append("RESYNCH: none")
    else:
        bad = True
        lines.append(f"RESYNCH: {len(res)} resynch synch call(s), turns {', '.join(map(str, sorted({t for _, t, _ in res})))}")
        for side, t, x in res[:20]:
            lines.append(f"RESYNCH: {side}: turn {t}: {x}")

    # UNIT DUMP
    for t in sorted(set(host.dumps) & set(client.dumps)):
        a, b = host.dumps[t], client.dumps[t]
        ids = sorted(set(a) | set(b))
        hmask = humans_at(host, t)            # the dump is taken at the checksum, before the turn's "goes on" line

        def no_human_view(text):
            """The line with what the base game keeps per machine blanked: the human players' own seen bits, and the
            state bit only the activating machine sets."""
            if not text:
                return text
            text = VIS.sub(lambda m: f"vis={int(m.group(1), 16) & ~hmask & 0xFF:02X}", text)
            return UNIT_STATE.sub(lambda m: f"state={int(m.group(1), 16) & ~STATE_LOCAL:08X}", text)
        diff = [i for i in ids if no_human_view(a.get(i)) != no_human_view(b.get(i))]
        own = sum(1 for i in ids if a.get(i) != b.get(i) and i not in diff)
        lines.append(f"UNIT DUMP: turn {t}: {len(diff)} of {len(ids)} units differ"
                     + (f" ({own} more only in what each machine keeps: a human player's own view or the activating"
                        " machine's state bit)" if own else ""))
        for i in diff[:20]:
            lines.append(f"UNIT DUMP: unit {i}: host {a.get(i, 'absent')} / client {b.get(i, 'absent')}")
    for side, fa, other in (("host", host, client), ("client", client, host)):
        for t in sorted(set(fa.dumps) - set(other.dumps)):
            lines.append(f"UNIT DUMP: turn {t}: only the {side} wrote one")

    # FIELD DUMP (Thinker-only logs: the leader and base fields at every engine checksum; diagnostic: STATE decides).
    # The turn is chosen by the fields every machine must agree on (the ones STATE hashes): the turn of the first STATE
    # difference, else the first dump where one of them differs. The fields that may differ by design are listed
    # apart, after them.
    def split_fields(text):
        d = dict(x.partition("=")[::2] for x in AT.sub(r"at=\1", text).split() if "=" in x)
        return ({k: v for k, v in d.items() if k not in PER_MACHINE_FIELDS},
                {k: v for k, v in d.items() if k in PER_MACHINE_FIELDS})

    dumps_both = sorted(set(host.fields) & set(client.fields))
    shared_diff_turns, any_diff_turns = [], []
    for t in dumps_both:
        a, b = host.fields[t], client.fields[t]
        ids = set(a) | set(b)
        if any(i not in a or i not in b or split_fields(a[i])[0] != split_fields(b[i])[0] for i in ids):
            shared_diff_turns.append(t)
        if any(a.get(i) != b.get(i) for i in ids):
            any_diff_turns.append(t)
    if dumps_both and not any_diff_turns:
        lines.append(f"FIELD DUMP: {len(dumps_both)} dump(s) on both machines, the same fields in all")
    elif dumps_both:
        anchor = state_decide[0] if state_decide and state_decide[0] in host.fields and state_decide[0] in client.fields \
            else (shared_diff_turns[0] if shared_diff_turns else any_diff_turns[0])
        lines.append(f"FIELD DUMP: the fields every machine must agree on differ in {len(shared_diff_turns)} of "
                     f"{len(dumps_both)} dump(s) on both machines"
                     + (f", first at turn {shared_diff_turns[0]}" if shared_diff_turns else "")
                     + f"; shown: turn {anchor}" + (" (the checksum of the first STATE difference)" if state_decide
                                                     and anchor == state_decide[0] else ""))
        a, b = host.fields[anchor], client.fields[anchor]
        ids = sorted(set(a) | set(b))
        shown = maybe = 0
        rows, maybe_rows = [], []
        for i in ids:
            if i not in a or i not in b:
                rows.append(f"FIELD DUMP: {i[0]} {i[1]}: only in the {'host' if i in a else 'client'}'s dump")
                continue
            (sa, pa), (sb, pb) = split_fields(a[i]), split_fields(b[i])
            which = [k for k in sa if sa.get(k) != sb.get(k)] + [k for k in sb if k not in sa]
            if which:
                rows.append(f"FIELD DUMP: {i[0]} {i[1]}: " + ", ".join(f"{k} {sa.get(k, 'absent')}/{sb.get(k, 'absent')}"
                                                                         for k in which))
            other = [k for k in pa if pa.get(k) != pb.get(k)] + [k for k in pb if k not in pa]
            if other:
                maybe_rows.append(f"FIELD DUMP: {i[0]} {i[1]} (fields that may differ by design): "
                                  + ", ".join(f"{k} {pa.get(k, 'absent')}/{pb.get(k, 'absent')}" for k in other))
        lines.append(f"FIELD DUMP: turn {anchor}: {len(rows)} of {len(ids)} factions and bases differ in the fields "
                     f"every machine must agree on")
        lines += rows[:20] + ([f"FIELD DUMP: {len(rows) - 20} more"] if len(rows) > 20 else [])
        lines += maybe_rows[:10] + ([f"FIELD DUMP: {len(maybe_rows) - 10} more in the fields that may differ by "
                                     f"design"] if len(maybe_rows) > 10 else [])
    for side, fa, other in (("host", host, client), ("client", client, host)):
        for t in sorted(set(fa.fields) - set(other.fields)):
            lines.append(f"FIELD DUMP: turn {t}: only the {side} wrote one")

    code = 1 if bad else 3 if inconclusive else 0
    verdict = {0: "OK, the two machines agree", 1: "DIFFERENCES FOUND",
               3: "INCONCLUSIVE (no difference, but see SESSION / FINGERPRINTS)"}[code]
    return ["RESULT: " + verdict] + lines, code


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("host", type=Path)
    ap.add_argument("client", type=Path)
    ap.add_argument("--host-old", type=Path)
    ap.add_argument("--client-old", type=Path)
    ap.add_argument("--host-pid")
    ap.add_argument("--client-pid")
    ap.add_argument("--expect", action="append", default=[], metavar="FILE=SIZE,FNV",
                    help="a game file a Thinker-only log must name, other than the stock one: exe, prax.dll or "
                         "ddraw.dll, =SIZE,FNV or =none (not loaded); repeatable")
    a = ap.parse_args(argv)
    EXPECTED.clear()
    EXPECTED.update(STOCK_FILES)
    for x in a.expect:
        m = re.fullmatch(r"\s*(exe|prax\.dll|ddraw\.dll)\s*=\s*(?:(\d+)\s*,\s*([0-9A-Fa-f]{8})|(none))\s*", x)
        if not m:
            print(f"RESULT: --expect {x!r}: give exe=SIZE,FNV, prax.dll=SIZE,FNV, ddraw.dll=SIZE,FNV or FILE=none")
            return 2
        EXPECTED[m.group(1)] = None if m.group(4) else (m.group(2), m.group(3).upper())
    sessions = []
    for name, main_log, old, pid in (("host", a.host, a.host_old, a.host_pid), ("client", a.client, a.client_old, a.client_pid)):
        if old is None:
            sibling = main_log.with_name(main_log.name + ".old")
            old = sibling if sibling.exists() else None
        lines = read_lines([p for p in (old, main_log) if p])
        s = pick_session(lines, pid) or pick_rotated(lines, pid)
        if s is None:
            # a Thinker-only log (thinker-netsync.log) is written whatever the ini says: the hint is uimod's alone
            thinker_log = "thinker-netsync" in main_log.name.lower() or any(
                THINKER_TAG in p.read_text(encoding="utf-8", errors="replace") for p in (old, main_log) if p)
            print(f"RESULT: the {name} log ({main_log}{' and ' + str(old) if old else ''}) has no network game "
                  f"(no 'netsync: network game' line"
                  + ("" if thinker_log else "; a uimod.log has these lines only with [UIMod] DebugLog=1 in "
                                            "Alpha Centauri.ini, on both machines") + ")")
            return 2
        sessions.append(s)
    out, code = compare(facts(sessions[0]), facts(sessions[1]))
    print("\n".join(out))
    return code


if __name__ == "__main__":
    sys.exit(main())
