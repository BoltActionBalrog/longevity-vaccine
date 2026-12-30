r"""The network game's sync diagnostics (src\uimod\src\netsync.cpp, netsync_core.h; owner 2026-11-27,
IN-GAME-CHECKS-5.6.md section 10): uimod.log lines two machines' logs are diffed by (work\scripts\compare_net_logs.py).

1. the core, executed (tests\netsync_selftest.cpp): the fingerprint equals an independent Python hash of the same
   bytes, field group by field group, at the per-faction and the FULL points; each field moves exactly the hashes the
   header says it does (and the left-out ones move none); the event tally is order-free; every line format parses
   with the compare tool's own patterns;
2. the layouts: the core's VEH / MAP / BASE offsets against Thinker's packed headers;
3. the hosts: Thinker 5.6 runs its own net turn loop (so the per-faction points must be Thinker's functions), its
   loop calls do_checksums and NetDaemon_synch through the engine's entries, and the pinned thinker.dll holds every
   head and byte thinkeraivis.cpp checks, with nothing branching into what a detour overwrites; its resynch switch's
   12 calls are where the range says and the function has no other; without Thinker, net_upkeep's per-faction calls
   and resynch switch are where netsync.cpp expects them;
4. the sources: observation only (no engine write outside the install, every line behind the network-game test, a
   continuation stored before its jump), the install order, and the bombard line reading the scan's own two values.

The executed hooks are test_netsync_exec.py's.
"""
from __future__ import annotations

import functools
import re
import struct
import subprocess
import sys
from pathlib import Path

import pytest

import thinker_pin_src as PS  # the Thinker half's sources with the generated thinker_pin.h names

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "tests"))
sys.path.insert(0, str(ROOT / "work" / "scripts"))

import compare_net_logs as C  # noqa: E402
import cpp_harness  # noqa: E402

SRC = ROOT / "src" / "uimod" / "src"
SELFTEST = ROOT / "work" / "tests" / "netsync_selftest.cpp"
CORE = (SRC / "netsync_core.h").read_text(encoding="utf-8").replace("\r\n", "\n")
NETSYNC = (SRC / "netsync.cpp").read_text(encoding="utf-8").replace("\r\n", "\n")
AIVIS = (SRC / "aivis.cpp").read_text(encoding="utf-8").replace("\r\n", "\n")
TAIVIS = PS.source("thinkeraivis.cpp")   # the .cpp plus the generated thinker_pin.h names it reads
INIT = (SRC / "init.cpp").read_text(encoding="utf-8").replace("\r\n", "\n")
THINKER_SRC = ROOT / "refs" / "thinker" / "src"

VEH, MAP, BASE = 0x34, 0x2C, 0x134
OFF = {m.group(1): int(m.group(2), 16) for m in re.finditer(r"\b(k[VMB]\w+) = (0x[0-9A-Fa-f]+)", CORE)}


def _body(text: str, head: str) -> str:
    i = text.index(head)
    return text[i:text.index("\n}\n", i)]


@pytest.fixture(scope="module")
def exe():
    if not cpp_harness.have_toolchain():
        pytest.skip("Visual Studio x86 toolchain not available")
    return cpp_harness.build(SELFTEST, "netsync_selftest_", "/std:c++17")


def run(exe, script: str) -> list[str]:
    r = subprocess.run([str(exe)], input="\n".join(x.strip() for x in script.strip().splitlines()) + "\n",
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.splitlines()


# ---- 1. the core, executed ------------------------------------------------------------------------------------------

class H:
    """FNV-1a 32, fed the way netsync_core.h's Hash is: bytes, little-endian words and dwords."""
    def __init__(self):
        self.h = 2166136261

    def b(self, v):
        self.h = ((self.h ^ (v & 0xFF)) * 16777619) & 0xFFFFFFFF

    def w(self, v):
        self.b(v); self.b(v >> 8)

    def d(self, v):
        self.w(v & 0xFFFF); self.w((v >> 16) & 0xFFFF)


def _u16(v, o):
    return struct.unpack_from("<H", v, o)[0]


def _u32(v, o):
    return struct.unpack_from("<I", v, o)[0]


def text_hash(s: str) -> int:
    h = H()
    for c in s.encode("latin-1"):
        h.b(c)
    return h.h


STATE_LOCAL = 0x4000000   # the per-machine state bit the fingerprint leaves out (netsync_core.h kStateLocal)


def ref_print(units: bytes, tiles: bytes = b"", bases: bytes = b"", full: bool = True) -> dict:
    """The fingerprint from the field list in netsync_core.h's header, written again from that text."""
    n = len(units) // VEH
    nt, nb = (len(tiles) // MAP, len(bases) // BASE) if full else (0, 0)
    owner = [H() for _ in range(8)]
    pos, state, order = H(), H(), H()
    vis, mp, items, bs = ([H() for _ in range(8)] for _ in range(4))

    def g_pos(h, i, v):
        h.d(i); h.b(v[0x0E]); h.w(_u16(v, 0x0A)); h.w(_u16(v, 0x00)); h.w(_u16(v, 0x02))
        h.b(v[0x10]); h.b(v[0x24]); h.b(v[0x28]); h.w(_u16(v, 0x2E))

    def g_state(h, i, v):
        h.d(i); h.d(_u32(v, 0x04) & ~STATE_LOCAL); h.w(_u16(v, 0x08))

    def g_order(h, i, v):
        h.d(i); h.b(v[0x11])
        for k in range(4):
            h.w(_u16(v, 0x14 + 2 * k)); h.w(_u16(v, 0x1C + 2 * k))
        h.b(v[0x12]); h.b(v[0x13]); h.b(v[0x25]); h.b(v[0x26])

    for i in range(n):
        v = units[i * VEH:(i + 1) * VEH]
        o = owner[v[0x0E] & 7]
        g_pos(o, i, v); g_state(o, i, v); g_order(o, i, v)
        g_pos(pos, i, v); g_state(state, i, v); g_order(order, i, v)
        for f in range(8):
            if (v[0x27] >> f) & 1:
                vis[f].d(i)
    for t in range(nt):
        m = tiles[t * MAP:(t + 1) * MAP]
        for f in range(8):
            if (m[0x04] >> f) & 1:
                mp[f].d(t)
        for f in range(1, 8):
            items[f].d(_u32(m, 0x10 + 4 * (f - 1)))
    for b in range(nb):
        for f in range(8):
            if (bases[b * BASE + 0x0A] >> f) & 1:
                bs[f].d(b)
    out = {"units": [x.h for x in owner], "vis": [x.h for x in vis], "parts": [pos.h, state.h, order.h], "n": n}
    if full:
        out.update({"map": [x.h for x in mp], "items": [x.h for x in items[1:]], "seenbases": [x.h for x in bs],
                    "tiles": nt, "bases": nb})
    a = H()
    for f in range(8):
        a.d(out["units"][f]); a.d(out["vis"][f])
        if full:
            a.d(out["map"][f]); a.d(items[f].h if f else 0); a.d(out["seenbases"][f])
    for x in out["parts"]:
        a.d(x)
    a.d(n); a.d(nt); a.d(nb)
    out["all"] = a.h
    return out


def parsed(line: str) -> dict:
    m = C.FP.search(line)
    assert m, line
    d = C.parse_fp(m.group(3))
    out = {"turn": int(m.group(1)), "point": m.group(2), "n": int(d["n"]), "all": int(d["all"], 16)}
    for k in ("units", "parts", "vis", "map", "items", "seenbases"):
        if k in d:
            out[k] = [int(x, 16) for x in d[k]]
    for k in ("tiles", "bases"):
        if k in d:
            out[k] = int(d[k])
    return out


def _buffers(out: list[str]) -> tuple[bytes, bytes, bytes]:
    get = lambda tag: bytes.fromhex(next(x for x in out if x.startswith(tag + " "))[len(tag) + 1:])  # noqa: E731
    return get("UNITS"), get("TILES"), get("BASES")


@pytest.mark.parametrize("full", [0, 1])
@pytest.mark.parametrize("seed,n,nt,nb", [(1, 0, 0, 0), (7, 3, 4, 2), (99, 40, 64, 9), (12345, 200, 0, 0)])
def test_the_fingerprint_is_the_documented_hash(exe, seed, n, nt, nb, full):
    out = run(exe, f"""
        units {n}
        tiles {nt}
        bases {nb}
        rand {seed}
        hex
        print 12 {full} ai 3
    """)
    units, tiles, bases = _buffers(out)
    got = parsed(out[-1])
    assert (got["turn"], got["point"]) == (12, "ai 3")
    want = ref_print(units, tiles, bases, bool(full))
    assert set(got) - {"turn", "point"} == set(want)
    for k in want:
        assert got[k] == want[k], k


# (unit offset, the hashes one changed byte there must move) -- every byte of the 0x34-byte unit is accounted for
_UNIT_FIELDS = {
    0x00: "pos", 0x01: "pos", 0x02: "pos", 0x03: "pos", 0x04: "state", 0x05: "state", 0x06: "state", 0x07: "state",
    0x08: "state", 0x09: "state", 0x0A: "pos", 0x0B: "pos", 0x0E: "owner", 0x10: "pos", 0x11: "order", 0x12: "order",
    0x13: "order", **{o: "order" for o in range(0x14, 0x24)}, 0x24: "pos", 0x25: "order", 0x26: "order", 0x27: "vis",
    0x28: "pos", 0x2E: "pos", 0x2F: "pos",
}
_LEFT_OUT = sorted(set(range(VEH)) - set(_UNIT_FIELDS))


def test_the_left_out_bytes_are_the_documented_ones():
    names = {0x0C: "pad_0", 0x0D: "pad_0", 0x0F: "year_end_lurking", 0x29: "rotate_angle", 0x2A: "iter_count",
             0x2B: "status_icon", 0x2C: "probe_action", 0x2D: "probe_sabotage_id", 0x30: "next_veh_id_stack",
             0x31: "next_veh_id_stack", 0x32: "prev_veh_id_stack", 0x33: "prev_veh_id_stack"}
    assert _LEFT_OUT == sorted(names)
    head = CORE[:CORE.index("#pragma once")]
    for words in ("rotate angle", "iteration count", "status icon", "probe fields", "year_end_lurking", "stack links",
                  "movement_turns (terraform progress)", "order_auto_type"):
        assert words in head, words


@pytest.mark.parametrize("off", sorted(_UNIT_FIELDS) + _LEFT_OUT)
def test_each_unit_byte_moves_only_its_own_hashes(exe, off):
    script = """
        units 4
        tiles 2
        bases 1
        rand 5
        vb 2 14 3
        vb 2 39 0
        {}
        print 1 1 end
    """
    base = run(exe, script.format(""))[-1]
    moved = run(exe, script.format(f"vb 2 {off} {0xA5 if off != 0x0E else 6}\nvb 2 39 {0x08 if off == 0x27 else 0}"))[-1]
    a, b = parsed(base), parsed(moved)
    keys = ("units", "parts", "vis", "map", "items", "seenbases")
    changed = {k for k in keys if a[k] != b[k]}
    kind = _UNIT_FIELDS.get(off)
    if kind is None:
        assert a == b, f"+{off:#x} is left out but moved {changed}"
        return
    if kind == "vis":
        assert changed == {"vis"} and [i for i in range(8) if a["vis"][i] != b["vis"][i]] == [3]
    elif kind == "owner":     # unit 2 moves from faction 3 to faction 6: both owners' hashes, and pos
        assert changed == {"units", "parts"}
        assert [i for i in range(8) if a["units"][i] != b["units"][i]] == [3, 6]
        assert [i for i, (x, y) in enumerate(zip(a["parts"], b["parts"])) if x != y] == [0]
    else:
        part = {"pos": 0, "state": 1, "order": 2}[kind]
        assert changed == {"units", "parts"}, (hex(off), changed)
        assert [i for i in range(8) if a["units"][i] != b["units"][i]] == [3]
        assert [i for i, (x, y) in enumerate(zip(a["parts"], b["parts"])) if x != y] == [part]
    assert a["all"] != b["all"]


def test_only_the_per_machine_state_bit_is_left_out(exe):
    """Bit 26 of the state word is set by the machine whose player activated the unit alone, so the fingerprint leaves
    it out (owner 2026-12-24); every other bit of the word still moves the state hash and the owner's. One run: a print
    after each single-bit word."""
    lines = ["units 3", "rand 11", "vb 1 14 4"]
    for bit in [None, *range(32)]:
        word = 0 if bit is None else 1 << bit
        lines += [f"vb 1 {4 + k} {(word >> 8 * k) & 0xFF}" for k in range(4)] + ["print 1 0 end"]
    out = [parsed(x) for x in run(exe, "\n".join(lines)) if C.FP.search(x)]
    assert len(out) == 33
    base = out[0]
    for bit, got in zip(range(32), out[1:]):
        if 1 << bit == STATE_LOCAL:
            assert got == base, bit
        else:
            assert got["parts"][1] != base["parts"][1] and got["parts"][0::2] == base["parts"][0::2], bit
            assert [f for f in range(8) if got["units"][f] != base["units"][f]] == [4], bit


def test_the_left_out_state_bit_is_written_down():
    assert "constexpr uint32_t kStateLocal = 0x4000000u;" in CORE
    assert "U32(v + kVState) & ~kStateLocal" in CORE
    head = CORE[:CORE.index("#pragma once")]
    assert "kStateLocal (0x4000000, Thinker's VSTATE_WORKING)" in head


@pytest.mark.parametrize("cmd,kind,f", [("tb 1 4 32", "map", 5), (f"tb 1 {0x10 + 4 * 2} 90", "items", 3),
                                        (f"tb 1 {0x10 + 4 * 6 + 3} 90", "items", 7), ("bb 0 10 4", "seenbases", 2),
                                        ("tb 1 0 9", None, None), ("tb 1 8 9", None, None), ("bb 0 0 9", None, None),
                                        ("bb 0 11 9", None, None)])
def test_each_map_and_base_byte_moves_only_its_own_hashes(exe, cmd, kind, f):
    script = """
        units 1
        tiles 3
        bases 2
        rand 9
        tb 1 4 0
        bb 0 10 0
        {}
        print 2 1 checksum
    """
    a = parsed(run(exe, script.format(""))[-1])
    b = parsed(run(exe, script.format(cmd))[-1])
    keys = ("units", "parts", "vis", "map", "items", "seenbases")
    changed = {k for k in keys if a[k] != b[k]}
    if kind is None:
        assert a == b, f"{cmd} (not a seen field) moved {changed}"
        return
    assert changed == {kind}
    idx = [i for i in range(len(a[kind])) if a[kind][i] != b[kind][i]]
    assert idx == ([f - 1] if kind == "items" else [f]), idx


def test_a_per_faction_point_walks_no_map(exe):
    out = run(exe, """
        units 2
        tiles 3
        bases 2
        rand 4
        print 3 0 upkeep 2
        tb 1 4 255
        bb 0 10 255
        print 3 0 upkeep 2
    """)
    assert out[0] == out[1]
    assert not re.search(r"\b(tiles|bases|map|items|seenbases)=", out[0])


def test_the_tally_is_order_free(exe):
    a = run(exe, "tally 1 one\ntally 1 two\ntally 0 three")
    b = run(exe, "tally 0 three\ntally 1 two\ntally 1 one")
    assert a[-1].split()[1:3] == ["3", "2"] and b[-1].split()[1:3] == ["3", "2"]
    assert a[-1].split()[3] == b[-1].split()[3] == f"{(text_hash('one') + text_hash('two') + text_hash('three')) & 0xFFFFFFFF:08X}"


def test_the_compare_line_names_each_difference(exe):
    mine = [1, 2, 3, 4, 5] + list(range(6, 22))
    theirs = list(mine)
    theirs[3] = 0x40
    theirs[5 + 7] = 0x99
    out = run(exe, f"cmp 9 2 {' '.join(f'{x:X}' for x in mine + theirs)}")
    m = C.VERSUS.search(out[0])
    assert m and (m.group(1), m.group(2)) == ("9", "2")
    assert m.group(3) == "DIFFERS (mine/theirs: vehicles 4/40, map section 7 D/99)"
    assert out[1] == "DIFFERS=1"
    every = run(exe, f"cmp 9 2 {' '.join(f'{x | 0x7FFFFFF0:X}' for x in mine)} {' '.join('FFFFFFFF' for _ in mine)}")
    assert every[0].endswith("map section 15 7FFFFFF5/FFFFFFFF)"), "every part fits in the line"
    same = run(exe, f"cmp 9 2 {' '.join(f'{x:X}' for x in mine + mine)}")
    assert C.VERSUS.search(same[0]).group(3) == "equal" and same[1] == "DIFFERS=0"
    none = run(exe, f"cmp 9 2 {' '.join(f'{x:X}' for x in mine + [0] * 21)}")
    assert C.VERSUS.search(none[0]).group(3) == "none received yet" and none[1] == "DIFFERS=0"


def test_the_engine_checksum_and_unit_lines_parse(exe):
    out = run(exe, """
        sum 4 1 2 3 4 5 6 7 8 9 A B C D E F 10 11 12 13 14 15
        units 3
        tiles 0
        bases 0
        rand 3
        hex
        unit 4 2
    """)
    m = C.ENGINE.search(out[0])
    assert m and m.group(1) == "4" and m.group(2).startswith("game=1 leaders=2 map=3 vehicles=4 bases=5 sections=6,7,")
    units, _, _ = _buffers(out)
    v = units[2 * VEH:3 * VEH]
    u = C.UNIT.search(out[-1])
    assert u and (u.group(1), u.group(2)) == ("4", "2")
    s16 = lambda o: struct.unpack_from("<h", v, o)[0]  # noqa: E731
    assert u.group(3) == (f"owner={v[0x0E]} unit={s16(0x0A)} at {s16(0)},{s16(2)} state={_u32(v, 4):08X} "
                          f"flags={_u16(v, 8):04X} order={v[0x11]} wp={s16(0x14)},{s16(0x1C)} moves={v[0x28]} "
                          f"damage={v[0x10]} morale={v[0x24]} vis={v[0x27]:02X} home={s16(0x2E)} "
                          f"waypoints={v[0x12]}:{s16(0x16)},{s16(0x1E)};{s16(0x18)},{s16(0x20)};{s16(0x1A)},{s16(0x22)} "
                          f"patrol={v[0x13]} movement_turns={v[0x25]} auto={v[0x26]}")
    # every field the order / pos / state hashes read is in the dump, so a hash difference shows in it
    dumped = {0x00, 0x02, 0x04, 0x08, 0x0A, 0x0E, 0x10, 0x11, 0x12, 0x13, 0x14, 0x16, 0x18, 0x1A, 0x1C, 0x1E, 0x20,
              0x22, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2E}
    hashed = {o & ~1 if o not in (0x0E, 0x10, 0x11, 0x12, 0x13, 0x24, 0x25, 0x26, 0x27, 0x28) else o
              for o in _UNIT_FIELDS} - {0x06}
    assert hashed <= dumped, sorted(hashed - dumped)


@pytest.mark.parametrize("t,name", [(0, "GAME"), (36, "GAME"), (6, "LEADERS"), (7, "LEADERS"), (15, "LEADERS"),
                                    (4098, "MAP"), (5, "MAP"), (37, "VEHICLES"), (18, "VEHICLES"), (38, "BASES"),
                                    (20, "BASES"), (48, "MAP section"), (2, "other")])
def test_synch_sections_follow_the_resynch_switch(exe, t, name):
    assert run(exe, f"synch {t}") == [name]


def test_the_synch_names_are_the_engine_resynch_switch(thinker_clone):
    """The section types follow Thinker's mirror of net_upkeep's resynch (gameturn.cpp: case 0 GAME, 1 LEADERS, ...)."""
    if not THINKER_SRC.exists():
        pytest.skip("refs\\thinker not cloned")
    g = (THINKER_SRC / "gameturn.cpp").read_text(encoding="utf-8", errors="replace")
    sw = g[g.index('log_say_2("Failed GAME checksum - resynch"'):g.index('log_say_2("Failed MAP section chcksum')]
    want = {"GAME": (0, 36), "LEADERS": (6, 7, 15), "MAP checksum": (4098, 5), "VEHICLES": (37, 18), "BASES": (38, 20)}
    for label, types in want.items():
        part = sw[sw.index(f"Failed {label}"):]
        part = part[:part.index("break;")]
        assert [int(x) for x in re.findall(r"NetDaemon_synch\(NetState, (\d+),", part)] == list(types), label
    up = _body(g, "void __cdecl net_upkeep() {")
    assert up.count("NetDaemon_synch(") == 12, "the resynch switch is the port's only synch (12 calls)"


@pytest.mark.parametrize("skip,game,text", [
    (-1, 1, "picked (the scan stops here: this stack answers the shot)"),
    (-1, 0, "passed (no artillery the scan counts)"),
    (11, 1, "passed (hidden from the firer: hidden_ai; the game alone would have picked it)"),
    (12, 0, "passed (hidden from the firer: hidden_human; the game alone would have passed it too)"),
    (13, 1, "passed (cannot take the shot: cannot_take_shot; the game alone would have picked it)"),
])
def test_bombard_outcomes(exe, skip, game, text):
    assert run(exe, f"outcome {skip} {game}") == [text]


@pytest.mark.parametrize("skip,text", [
    (-1, "seen (Thinker's own rule decides whether it answers the shot)"),
    (19, "passed (hidden from the firer: passed_hidden_ai)"),
    (20, "passed (hidden from the firer: passed_hidden_human)"),
    (21, "passed (cannot take the shot: passed_unfit)"),
    (13, "passed (unknown reason)"),          # the engine half's cannot_take_shot is no reason of this line
])
def test_thinker_bombard_outcomes_have_no_game_answer(exe, skip, text):
    """Under Thinker (5.6.2 on) the scan's line names the firer, the stack and uimod's reason only: Thinker's own rule
    (allow_defend_arty) runs after it and is not copied, so the line claims no game answer (plan item 3)."""
    assert run(exe, f"passed {skip}") == [text]


def test_the_thinker_bombard_line_is_the_scan_pass_s():
    call = _body(NETSYNC, "void NetSyncBombardThinker(int actor, int stack, int skip)")
    assert call.split("{", 1)[1].lstrip().startswith("if (!Net()) return;"), "network games only"
    assert re.search(r"BombardPassOutcome\(skip, aivisstats::kBombPassAiHidden, aivisstats::kBombPassHumanHidden,\s*"
                     r"aivisstats::kBombPassUnfit\)", call), "the Thinker scan's own columns (passed_*)"
    assert "game" not in "\n".join(ln.split("//")[0] for ln in call.splitlines())


# (bit 6 needs the duel group under Thinker, and the duel group needs the bombard scan's: a machine runs both or neither)
@pytest.mark.parametrize("mask,thinker,half,bomb_ai,duel,want,why", [
    (0x1E1, 1, 1, 1, 1, None, None),                  # everything installed here: nothing ignored
    (0x1E1, 1, 1, 0, 0, "the AI firers' bombard scan (bit 6) and the repaired duel (bit 8)", "did not complete"),
    (0x1A1, 1, 1, 0, 0, "the repaired duel (bit 8) on", "did not complete"),   # the host's AI setting off: no bit 6
    (0x1E1, 1, 0, 0, 0, "the AI firers' bombard scan (bit 6) and the repaired duel (bit 8)", "Thinker half is not installed"),
    (0x0A1, 1, 1, 0, 0, None, None),                  # bit 7 alone: no network machine runs it
    (0x1E1, 0, 0, 0, 0, None, None),                  # no Thinker: not this line's case
])
def test_a_client_says_when_it_ignores_a_host_arty_bit(exe, mask, thinker, half, bomb_ai, duel, want, why):
    """A client under Thinker that cannot run a host's bit 6 (the AI firers' scan) or bit 8 (the repaired duel) keeps
    ignoring it (NewRuleActive's `installed`), and says once, when the host's mask arrives, that counter-fire may then
    resolve differently from the host -- also when its Thinker half is not installed at all. Bit 7 (a human firer's
    scan) runs on no network machine, so it is never named."""
    out = run(exe, f"ignored {mask:x} {thinker} {half} {bomb_ai} {duel}")
    if want is None:
        assert out == ["NONE"]
    else:
        assert len(out) == 1 and want in out[0] and why in out[0] and "bit 7" not in out[0]
        assert "this machine ignores" in out[0] and "may resolve differently from the host" in out[0]


def test_the_client_line_is_on_the_mask_arrival_only():
    peek = _body(AIVIS, "void __cdecl PeekNextUpkeep(const uint32_t* m)")
    i, j = peek.index("if (!g_netValid || mask != g_netMask) {"), peek.index("g_netMask = mask;")
    assert i < peek.index("netsync::IgnoredHostArtyBits(ign, sizeof ign, mask, ThinkerLoaded(), g_thinkerHalf, "
                          "BombAiNetInstalled(),") < j, \
        "logged when the mask changes, before it is taken"
    code = "\n".join(ln.split("//")[0] for ln in peek.splitlines())
    assert "NewRuleActive" not in code, "the policy itself is unchanged: a bit this machine did not install is ignored"


def test_the_bombard_kinds_are_the_counters_kinds():
    kinds = re.findall(r"^\s*(k\w+)", (SRC / "aivisstats_core.h").read_text(encoding="utf-8").split("enum Kind {")[1]
                       .split("kKinds")[0], re.M)
    assert [kinds.index(k) for k in ("kBombAiHidden", "kBombHumanHidden", "kBombIneligible")] == [11, 12, 13]
    assert [kinds.index(k) for k in ("kBombPassAiHidden", "kBombPassHumanHidden", "kBombPassUnfit")] == [19, 20, 21]
    call = _body(NETSYNC, "void NetSyncBombard(int actor, int stack, int skip, int game)")
    assert re.search(r"BombardOutcome\(skip, game, aivisstats::kBombAiHidden, aivisstats::kBombHumanHidden,\s*"
                     r"aivisstats::kBombIneligible\)", call)


# ---- 2. the layouts ---------------------------------------------------------------------------------------------------

def test_offsets_match_thinker(thinker_clone):
    if not THINKER_SRC.exists():
        pytest.skip("refs\\thinker not cloned")
    from test_artillery_101_exec import thinker_offsets
    veh = thinker_offsets("engine_veh.h", "VEH")
    sq = thinker_offsets("engine_types.h", "MAP")
    base = thinker_offsets("engine_base.h", "BASE")
    want = {"kVX": veh["x"], "kVY": veh["y"], "kVState": veh["state"], "kVFlags": veh["flags"], "kVUnit": veh["unit_id"],
            "kVFaction": veh["faction_id"], "kVDamage": veh["damage_taken"], "kVOrder": veh["order"],
            "kVWpCount": veh["waypoint_count"], "kVPatrol": veh["patrol_current_point"], "kVWpX": veh["waypoint_x"],
            "kVWpY": veh["waypoint_y"], "kVMorale": veh["morale"], "kVMoveTurns": veh["movement_turns"],
            "kVAutoType": veh["order_auto_type"], "kVVis": veh["visibility"], "kVMoves": veh["moves_spent"],
            "kVHome": veh["home_base_id"], "kMVis": sq["visibility"], "kMSeenItems": sq["visible_items"],
            "kBVis": base["visibility"]}
    for k, v in want.items():
        assert OFF[k] == v, f"{k} = {OFF[k]:#x}, Thinker says {v:#x}"
    assert veh["prev_veh_id_stack"] + 2 == VEH
    eh = (THINKER_SRC / "engine.h").read_text(encoding="utf-8", errors="replace")
    assert 'static_assert(sizeof(BASE) == 308, "");' in eh and OFF["kBaseSize"] == 308
    ec = (THINKER_SRC / "engine.cpp").read_text(encoding="utf-8", errors="replace")
    assert "int* const BaseCount = (int*)0x9A64CC;" in ec and "Bases              = (BASE*          )0x97D040;" in ec
    assert "kVA_BaseCount         = 0x009A64CC;" in NETSYNC and "kVA_Bases             = 0x0097D040;" in NETSYNC


# ---- 3. the hosts ---------------------------------------------------------------------------------------------------

def test_thinker_runs_its_own_net_turn_loop(thinker_clone):
    """Why the per-faction points are Thinker's functions under Thinker: its engine.h leaves net_control_turn,
    net_upkeep and faction_upkeep to its own ports (the engine pointers commented out), its control_game (the
    WinMain write_call) calls its net_control_turn, which calls its net_upkeep; that loop calls its faction_upkeep and
    mod_enemy_turn per faction and the ENGINE's do_checksums / NetDaemon_synch through their pointers."""
    if not THINKER_SRC.exists():
        pytest.skip("refs\\thinker not cloned")
    eh = (THINKER_SRC / "engine.h").read_text(encoding="utf-8", errors="replace")
    ec = (THINKER_SRC / "engine.cpp").read_text(encoding="utf-8", errors="replace")
    for name in ("net_upkeep", "net_control_turn", "faction_upkeep"):
        assert re.search(rf"^//extern \w+ {name};", eh, re.M), name
    assert re.search(r"^extern Fdo_checksums do_checksums;", eh, re.M)
    assert "Fdo_checksums do_checksums = (Fdo_checksums)0x51E760;" in ec
    assert re.search(r"^extern FNetDaemon_synch NetDaemon_synch;", eh, re.M)
    assert "FNetDaemon_synch NetDaemon_synch = (FNetDaemon_synch)0x532E00;" in ec
    patch = (THINKER_SRC / "patch.cpp").read_text(encoding="utf-8", errors="replace")
    assert "write_call(0x45FB00, (int)control_game); // WinMain" in patch
    assert "write_jump(0x527290, (int)faction_upkeep);" in patch
    assert "write_call(0x5295C0, (int)mod_enemy_turn); // net_upkeep" in patch
    g = (THINKER_SRC / "gameturn.cpp").read_text(encoding="utf-8", errors="replace")
    up = _body(g, "void __cdecl net_upkeep() {")
    assert "faction_upkeep(fc_id);" in up and "mod_enemy_turn(fc_id);" in up
    assert up.index("mod_enemy_turn(fc_id);") < up.index("do_checksums(4);") < up.index("message_big_data(0x2307")
    assert "do_checksums(0);" in _body(g, "void __cdecl net_end_of_turn() {")
    ct = _body(g, "void __cdecl net_control_turn() {")
    assert ct.index("do_checksums(1);") < ct.index("net_upkeep();")
    game = (THINKER_SRC / "game.cpp").read_text(encoding="utf-8", errors="replace")
    assert "net_control_turn();" in _body(game, "void __cdecl control_game() {")


def test_the_reveal_is_one_store(thinker_clone):
    if not THINKER_SRC.exists():
        pytest.skip("refs\\thinker not cloned")
    vc = (THINKER_SRC / "veh_combat.cpp").read_text(encoding="utf-8", errors="replace")
    assert vc.count("veh_atk->visibility |= (1 << faction_id_def);") == 1
    assert "visibility" not in _body(vc, "int __cdecl mod_battle_fight_2(").split(
        "veh_atk->visibility |= (1 << faction_id_def);")[0].split("veh_def->is_visible(player_id);")[1]


@functools.lru_cache(maxsize=None)
def _tconst(name: str) -> int:
    return int(re.search(rf"\b{name} = (0x[0-9A-Fa-f]+)", TAIVIS).group(1), 16)


def _tbytes(name: str) -> bytes:
    m = re.search(rf"{name}\[\d+\] = \{{([^}}]*)\}}", TAIVIS)
    return bytes(int(x, 16) for x in re.findall(r"0x([0-9A-Fa-f]{2})", m.group(1)))


def _tarray(name: str) -> list[int]:
    m = re.search(rf"{name}\[\d+\] = \{{([^}}]*)\}}", TAIVIS)
    return [int(x, 16) for x in re.findall(r"0x([0-9A-Fa-f]+)", m.group(1))]


def _bytes_at_t(off: int) -> bytes:
    w = {o: bytes.fromhex(h.replace(" ", "")) for o, h in PS.bytes_at_t(TAIVIS)}   # BytesAtT(kW...) -> thinker_pin.h
    assert off in w, f"no BytesAtT of a witness at 0x{off:X}"
    return w[off]


@pytest.fixture(scope="module")
def tdll(need_local):
    pefile = pytest.importorskip("pefile")
    capstone = pytest.importorskip("capstone")
    import thinker_overlap as T
    path = need_local(T.pinned_thinker_dll(), "the pinned Thinker release (refs/thinker-release, or SMACX_THINKER_DLL)")
    pe = pefile.PE(str(path))
    img = bytes(pe.get_memory_mapped_image())
    text = next(s for s in pe.sections if s.Name.startswith(b".text"))
    lo, hi = text.VirtualAddress, text.VirtualAddress + text.Misc_VirtualSize
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    md.skipdata = True
    targets, ins = set(), []
    for a, sz, mn, op in md.disasm_lite(img[lo:hi], lo):
        ins.append((a, sz, mn, op))
        if (mn == "call" or mn.startswith("j") or mn.startswith("loop")) and op.startswith("0x"):
            targets.add(int(op, 16))
    base = pe.OPTIONAL_HEADER.ImageBase
    relocs = {struct.unpack_from("<I", img, e.rva)[0] - base for b in getattr(pe, "DIRECTORY_ENTRY_BASERELOC", [])
              for e in b.entries if e.type == 3}
    return {"img": img, "base": base, "targets": targets, "md": md, "ins": ins, "relocs": relocs}


HEADS = [("kThinkerFactionUpkeep", "kFactionUpkeepHead", ("push", "sub")),
         ("kThinkerEnemyTurn", "kEnemyTurnHead", ("push", "xor")),
         ("kModBattleFight2", "kBattleFight2Head", ("lea", "and")),
         ("kThinkerDestroy", "kDestroyHead", ("push", "sub"))]


@pytest.mark.parametrize("fn,head,ok", HEADS)
def test_the_heads_are_the_pinned_bytes(tdll, fn, head, ok):
    img = tdll["img"]
    off, want = _tconst(fn), _tbytes(head)
    assert img[off:off + len(want)] == want, fn
    ins = list(tdll["md"].disasm(img[off:off + 16], off))
    assert len(want) in {i.address + i.size - off for i in ins}, f"{fn}: the head does not end on an instruction boundary"
    for i in ins:
        if i.address - off >= len(want):
            break
        assert i.mnemonic in ok, (fn, i.mnemonic, i.op_str)
        assert "0x" not in i.op_str or i.op_str in ("ecx, [esp + 4]", "esp, 0xfffffff0") or i.mnemonic == "sub", \
            (fn, i.op_str)     # no absolute operand: position-independent
    for t in range(off + 1, off + len(want)):
        assert t not in tdll["targets"] and t not in tdll["relocs"], f"something lands inside {fn}'s head (+{t:#x})"


def test_the_engine_hosts_land_on_thinkers_functions(tdll):
    """Thinker's own patch code: write_jump(0x527290, faction_upkeep) is compiled to an E9 store whose rel32 lands on
    kThinkerFactionUpkeep; write_call(0x5295C0, mod_enemy_turn) passes kThinkerEnemyTurn's address; the engine's
    action_destroy and the six combat callers land on kThinkerDestroy / kModBattleFight2."""
    img, base = tdll["img"], tdll["base"]
    i = img.find(b"\xC6\x05" + struct.pack("<I", 0x527290) + b"\xE9")
    assert i > 0
    j = img.find(b"\xC7\x05" + struct.pack("<I", 0x527291), i)
    assert 0 < j - i < 16
    rel = struct.unpack_from("<i", img, j + 6)[0]
    assert (0x527295 + rel - base) & 0xFFFFFFFF == _tconst("kThinkerFactionUpkeep")
    k = img.find(b"\xC7\x04\x24" + struct.pack("<I", 0x5295C0))
    assert k > 0 and img[k - 8:k - 4] == b"\xC7\x44\x24\x04"
    assert struct.unpack_from("<I", img, k - 4)[0] - base == _tconst("kThinkerEnemyTurn")
    assert "TransfersTo(At(kVA_EngineDestroy), 0xE9, g_base + kThinkerDestroy)" in _body(TAIVIS, "void InstallThinkerNetSync()")
    calls = [a for a, sz, mn, op in tdll["ins"] if mn == "call" and op == hex(_tconst("kModBattleFight2"))]
    assert calls, "Thinker calls mod_battle_fight_2 directly (mod_battle_fight among them)"


def test_the_resynch_callers(tdll):
    """The 12 `call [NetDaemon_synch]` of Thinker's net_upkeep resynch switch: the pointer holds the engine's
    function, every site is that call, and between the first and the last there is no other synch call (so the
    return-address range names the resynch and nothing else); one more caller elsewhere (not in the range)."""
    img, base = tdll["img"], tdll["base"]
    ptr, sites = _tconst("kNetSynchPtr"), _tarray("kNetResynchCalls")
    assert struct.unpack_from("<I", img, ptr)[0] == 0x532E00
    want = b"\xFF\x15" + struct.pack("<I", base + ptr)
    every = [a for a, sz, mn, op in tdll["ins"] if mn == "call" and op == f"dword ptr [{hex(base + ptr)}]"]
    assert len(sites) == 12 and all(img[s:s + 6] == want for s in sites)
    assert [a for a in every if sites[0] <= a <= sites[-1]] == sites
    assert len(every) == 13
    # the faction loop of the same function (its per-faction calls) lies before the switch
    fu = [a for a, sz, mn, op in tdll["ins"] if mn == "call" and op == hex(_tconst("kThinkerFactionUpkeep"))]
    assert any(sites[0] - 0x1000 < a < sites[0] for a in fu)
    t = _body(TAIVIS, "void InstallThinkerNetSync()")
    assert "kNetResynchCalls[0] + 6" in t and "kNetResynchCalls[kNumResynchCalls - 1] + 6" in t
    assert "constexpr size_t kNumResynchCalls = sizeof kNetResynchCalls / sizeof kNetResynchCalls[0];" in TAIVIS


def test_the_engine_resynch_range(bak_image):
    img, base = bak_image
    calls = []
    for va in range(0x529700, 0x529C00):
        o = va - base
        if img[o] == 0xE8 and (va + 5 + struct.unpack_from("<i", img, o + 1)[0]) & 0xFFFFFFFF == 0x532E00:
            calls.append(va)
    assert len(calls) == 12 and calls[0] == 0x529827 and calls[-1] == 0x529B43
    assert "kVA_ResynchLo         = 0x0052982C;" in NETSYNC and "kVA_ResynchHi         = 0x00529B48;" in NETSYNC


def test_the_reveal_site_is_the_pinned_bytes(tdll):
    img = tdll["img"]
    site, resume = _tconst("kNetRevealSite"), _tconst("kNetRevealResume")
    assert (site, resume) == (0xE2603, 0xE260C)                          # (5.6.1: 0xDAC03, 0xDAC0C)
    chk = _bytes_at_t(0xE25E6)                                           # (5.6.1: 0xDABE6, 0xD9F31, 0xDAB3A)
    assert img[0xE25E6:0xE25E6 + len(chk)] == chk
    assert img[site:resume] == bytes.fromhex("89 95 A0 FE FF FF 88 46 27".replace(" ", ""))
    assert img[resume:resume + 2] == b"\x0F\x84", "the je whose flags the stub keeps"
    assert img[0xE1943:0xE1949] == _bytes_at_t(0xE1943) == bytes.fromhex("89B528FFFFFF")   # from esi (edi before 5.6.2)
    assert img[0xE253A:0xE253A + 17] == _bytes_at_t(0xE253A)
    for t in range(site + 1, resume):
        assert t not in tdll["targets"], f"a branch lands inside the reveal patch (+{t:#x})"
    stub = re.search(r"__declspec\(naked\) void StubNetRevealT\(\)\s*\{\s*__asm\s*\{([^}]*)\}", TAIVIS).group(1)
    ops = [x.strip() for x in stub.strip().splitlines()]
    assert ops[:2] == ["pushfd", "pushad"] and ops[-5:] == ["popad", "popfd", "mov   dword ptr [ebp - 0x160], edx",
                                                           "mov   byte ptr [esi + 0x27], al",
                                                           "jmp   dword ptr [g_tNetRevealResume]"]
    # [ebp-0xD8], the attacker id the stub reports: stored twice in the whole of mod_battle_fight_2 -- at its top
    # (kWBf2AtkIdStore), and once far below both of uimod's sites, where the id is adjusted after a unit is removed
    # (it reaches neither site: test_artillery_101.py walks every path to the ask site, and the reveal site lies
    # before that store on the same straight run)
    lo, hi = _tconst("kModBattleFight2"), _tconst("kModBattleFight")
    writes = [lo + m.start() for m in re.finditer(rb"\x89[\x85\x8D\x95\x9D\xAD\xB5\xBD]\x28\xFF\xFF\xFF", img[lo:hi])]
    assert len(writes) == 2 and writes[0] == 0xE1943 and writes[0] < site < resume < writes[1], [hex(w) for w in writes]


@pytest.fixture(scope="module")
def bak_image(bak_path):
    pefile = pytest.importorskip("pefile")
    pe = pefile.PE(str(bak_path), fast_load=True)
    return bytes(pe.get_memory_mapped_image()), pe.OPTIONAL_HEADER.ImageBase


def test_engine_per_faction_sites_without_thinker(bak_image):
    img, base = bak_image
    for site, target in ((0x52918F, 0x527290), (0x5295C0, 0x579510)):
        o = site - base
        assert img[o] == 0xE8 and (site + 5 + struct.unpack_from("<i", img, o + 1)[0]) & 0xFFFFFFFF == target
    assert img[0x52918E - base] == 0x51, "push ecx (the faction) right before faction_upkeep's call"
    assert img[0x5295BF - base] == 0x56, "push esi (the faction) right before enemy_turn's call"
    for va, head in ((0x51E760, "kDoChecksumsHead"), (0x532E00, "kSynchHead")):
        m = re.search(rf"{head}\[\d+\] = \{{([^}}]*)\}}", NETSYNC)
        want = bytes(int(x, 16) for x in re.findall(r"0x([0-9A-Fa-f]{2})", m.group(1)))
        assert img[va - base:va - base + len(want)] == want, head


# ---- 4. the sources -------------------------------------------------------------------------------------------------

def test_every_line_is_a_network_games():
    for head in ("void NetSyncBombard(int actor, int stack, int skip, int game)",
                 "void NetSyncCombatReveal(int atk, int defFaction, int before, int written)",
                 "void __cdecl OnSynch(int type, int id, uintptr_t ret)", "void Point(const char* what, int f, bool full)"):
        assert _body(NETSYNC, head).split("{", 1)[1].lstrip().startswith("if (!Net()) return;"), head
    assert "if (Net()) {" in _body(NETSYNC, "void __cdecl WrapActionDestroy(int veh, int item, int tx, int ty)")
    wrap = _body(NETSYNC, "void __cdecl WrapDoChecksums(int when)")
    assert wrap.count("Net()") == 2 and "g_dcTramp(when);" in wrap
    # ... and with [UIMod] DebugLog=1 only: the flag first, so with it off no game memory is read
    assert "bool Net() { return g_on && Rd<int>(kVA_MultiplayerActive) != 0; }" in NETSYNC


def test_the_lines_need_debuglog():
    """[UIMod] DebugLog=1 is the switch (owner 2026-11-28): off, no hook goes in and no line is written."""
    assert "bool g_on = false;" in NETSYNC
    on = _body(NETSYNC, "bool NetSyncOn()")
    assert "g_on = UimodDebugLogOn();" in on and "return g_on;" in on
    assert len(re.findall(r"\bg_on = ", NETSYNC)) == 2        # its declaration, and one write: from DebugLog
    # both installers ask first: before any detour, byte check or line
    inst = _body(NETSYNC, "void InstallNetSync()").split("{", 1)[1].lstrip()
    assert inst.startswith("if (!NetSyncOn()) return;"), inst[:80]
    tinst = _body(TAIVIS, "void InstallThinkerNetSync()")
    gate = tinst.index("if (!NetSyncOn()) return;")
    assert gate < tinst.index("kOff") and gate < tinst.index("DetourSlot(") and gate < tinst.index("Log(")
    assert tinst.index("if (!ThinkerLoaded()) return;") < gate
    # the battle wrapper is the one hook that does not go through Net(): it passes straight through
    bw = _body(NETSYNC, "int __cdecl WrapBattleFight2(int a0, int a1, int a2, int a3, int a4, int a5, int a6)")
    assert bw.split("{", 1)[1].lstrip().startswith("if (!g_on) return g_battleNext(a0, a1, a2, a3, a4, a5, a6);")
    # the host's settings-mask line is not gated (section 10 reads it whatever DebugLog says)
    assert "void NetSyncLog(const char* line) { Emit(line); Flush(); }" in NETSYNC


def test_observation_only():
    """No engine write outside the install helpers; every wrapper passes its arguments and its answer through."""
    install = [_body(NETSYNC, h) for h in ("bool WriteCode(BYTE* p, const void* bytes, size_t n)",
                                           "bool DetourHead(uintptr_t va, const BYTE* head, size_t n, void* hook, void** slot)",
                                           "bool Retarget(uintptr_t site, void* fn)")]
    rest = NETSYNC
    for b in install:
        rest = rest.replace(b, "")
    assert not re.search(r"memcpy\(At\(|memset\(At\(|\bWr<|\*At\(", rest)
    for f, point in (("WrapFactionUpkeep", "upkeep"), ("WrapEnemyTurn", "ai")):
        b = _body(NETSYNC, f"int __cdecl {f}(int f)")
        assert re.search(rf"const int r = g_\w+Next\(f\);\n    Point\(\"{point}\", f, false\);\n    return r;", b), f
    bw = _body(NETSYNC, "int __cdecl WrapBattleFight2(int a0, int a1, int a2, int a3, int a4, int a5, int a6)")
    assert "const int r = g_battleNext(a0, a1, a2, a3, a4, a5, a6);" in bw and bw.rstrip().endswith("return r;")
    assert _body(NETSYNC, "void __cdecl WrapActionDestroy(int veh, int item, int tx, int ty)").rstrip().endswith(
        "g_destroyNext(veh, item, tx, ty);")
    assert "NetSyncBombard(actor, stack, skip, game);" in _body(AIVIS, "int BombardScan(")


def test_a_continuation_is_stored_before_its_jump():
    for text, head in ((NETSYNC, "bool DetourHead(uintptr_t va, const BYTE* head, size_t n, void* hook, void** slot)"),
                       (TAIVIS, "bool DetourSlot(uint32_t off, const BYTE* head, size_t n, void* hook, void** slot)")):
        b = _body(text, head)
        assert b.index("*slot = tramp;") < b.index("return WriteCode(fn, patch, n);"), head
    t = _body(TAIVIS, "void InstallThinkerNetSync()")
    for wrapper, slot, const in (("NetSyncUpkeepWrapper()", "NetSyncUpkeepNext()", "kThinkerFactionUpkeep"),
                                 ("NetSyncEnemyTurnWrapper()", "NetSyncEnemyTurnNext()", "kThinkerEnemyTurn"),
                                 ("NetSyncDestroyWrapper()", "NetSyncDestroyNext()", "kThinkerDestroy"),
                                 ("NetSyncBattleWrapper()", "NetSyncBattleNext()", "kModBattleFight2")):
        m = re.search(rf"DetourSlot\({const}, k\w+Head, sizeof k\w+Head,\s*{re.escape(wrapper)},\s*{re.escape(slot)}\)", t)
        assert m, (const, wrapper, slot)
    assert t.index("NetSyncBattleNext()") < t.index("WriteCode(g_base + kNetRevealSite"), "the wrapper before the stub"
    inst = _body(NETSYNC, "void InstallNetSync()")
    assert inst.index("g_upkeepNext = ") < inst.index("up = Retarget(") and inst.index("g_enemyTurnNext = ") < inst.index("et = Retarget(")


def test_install_order():
    i = [INIT.index(x) for x in ("InstallAiVisibility();", "InstallThinkerAiVis();", "InstallThinkerNetSync();",
                                 "InstallNetSync();")]
    assert i == sorted(i)
    assert "if (!ThinkerLoaded()) {" in _body(NETSYNC, "void InstallNetSync()")
    t = _body(TAIVIS, "void InstallThinkerNetSync()")
    assert "!ThinkerOnPin()" in t and "kStamp" in t


def test_a_session_starts_from_nothing():
    w = _body(NETSYNC, "void __cdecl WrapDoChecksums(int when)")
    one = w[w.index("if (when == 1) {"):w.index("} else if (when == 0) {")]
    for reset in ("g_haveMaster = false;", "g_dumped = false;", "g_ev = Turnly();", "g_nrev = 0;", "g_battleDepth = 0;"):
        assert reset in one, reset


def test_only_the_resynch_is_written():
    s = _body(NETSYNC, "void __cdecl OnSynch(int type, int id, uintptr_t ret)")
    assert s.index("if (!IsResynch(ret)) return;") < s.index("Event(")
    assert "kLinesPerTurn" in _body(NETSYNC, "void Event(netsync::Tally& t, const char* kind, const char* body, const char* digest = nullptr)")


def test_the_lines_are_flushed():
    """At each fingerprint and at a teardown at once; from the message-hook poll (every pumped message) only a fuller
    buffer, or after 2 s -- not one file write per event line again."""
    for fn, call in (("void AiVisStatsPoll()", "NetSyncFlush();"), ("void AiVisStatsGameEnd()", "NetSyncFlushNow();")):
        b = _body(AIVIS, fn)
        assert b.split("{", 1)[1].lstrip().startswith(call), fn
    assert "Flush();" in _body(NETSYNC, "void Point(const char* what, int f, bool full)")
    poll = _body(NETSYNC, "void NetSyncFlush()")
    assert "if (g_len && (g_len > sizeof g_buf / 4 || GetTickCount64() - g_flushed >= 2000)) Flush();" in poll
    assert "g_flushed = GetTickCount64();" in _body(NETSYNC, "void Flush()")


def test_each_end_writes_the_session_again():
    """A long session can rotate uimod.log past its header: every turn's end says who plays what again."""
    w = _body(NETSYNC, "void __cdecl WrapDoChecksums(int when)")
    end = w[w.index("} else if (when == 0) {"):]
    assert end.index("WriteTotals();") < end.index("GoesOn();") < end.index('Point("end", -1, true);')
    assert "network game goes on" in _body(NETSYNC, "void GoesOn()")   # executed: test_netsync_exec.py


def test_an_off_pin_thinker_says_so():
    t = _body(TAIVIS, "void InstallThinkerNetSync()")
    assert t.count("UimodLog(kOff)") == 2 and "NOT installed (not the supported Thinker" in t


def test_the_attacker_is_matched_on_what_a_battle_does_not_change():
    f = _body(NETSYNC, "int Twins(const Reveal& r, int* last)")
    for field in ("kVUnit", "kVFaction", "kVHome", "kVX", "kVY"):
        assert field in f, field
    w = _body(NETSYNC, "void WriteReveal(const Reveal& r, bool measured)")
    assert "r.twins == 1 ? Twins(r, &i) : -1" in w, "measured only for a unit with no identical twin on its tile"


def test_the_host_logs_the_mask_it_sends():
    w = _body(AIVIS, "int __cdecl WrapUpkeepSend(int msg, int dest, int p1, int p2, int p3, int p4)")
    assert w.index("if (!g_hostSentValid || mask != g_hostSent) {") < w.index("g_hostSent = mask;")
    assert '"[uimod] aivis: settings mask sent to clients=%08X\\n"' in w and "NetSyncLog(s);" in w
    assert C.MASK_SENT.search("[uimod] aivis: settings mask sent to clients=000001FF")
    peek = _body(AIVIS, "void __cdecl PeekNextUpkeep(const uint32_t* m)")
    assert '"[uimod] aivis: host settings mask=%08X (%s)\\n"' in peek
    assert C.MASK_RECV.search("[uimod] aivis: host settings mask=000001FF (mod host)")
