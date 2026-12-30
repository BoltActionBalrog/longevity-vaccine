r"""The 1.0.1 artillery rules EXECUTED: the compiled C logic of the built uimod.dll, located through uimod.pdb, run under
Unicorn against fake game memory (vehicles, units, map squares, the factions' diplomacy, the network state), with every
engine call it makes faked and recorded. Each case is checked against a model of the rule as the spec states it
(work\briefs\cloak-filter-1.0.1-spec.md), and the memory layout the fakes write is pinned to Thinker's packed engine
headers (refs\thinker\src), an independent source -- as are aivis.cpp's own offset constants.

Entry points are the functions the game itself calls -- the ones LTCG must keep at their declared cdecl convention:
BombardStackCheck (the scan's stack_check), WrapDestroySkip / WrapBombardDuel (the redirect's veh_skip and fight),
CombatReveal (the branch split), AskHastyEngine (the pre-attack stub), WrapArtyFight, WrapUpkeepSend, AiVisOnGameStart,
and Thinker's AskHastyT (under Thinker 5.6.1 the scan skip, the repaired duel and the 1.0.0 wrapper at the
counter-battery call are not installed, owner 2026-12-03 / 2026-12-05: Thinker's own code runs there). The small rules (NewRuleActive, MutualWar, DuelSafe, DuelIneligible,
DuelRun, AskHastyCore) are compiled into them with register conventions or inlined, so they are covered through those.

Cost: ~2,510 cases, ~57 ms each on average (one fresh Unicorn machine per case, the DLL image and symbols shared per
worker); ~145 s serial (measured 2026-12-20: 2,512 cases, 143 s with -n 0), split evenly by xdist (~18 s on 64
workers). Its value is the executed truth tables: a mutation audit (2026-11-15) showed the source-shape tests in
test_artillery_101.py let a dropped treaty / pact test or a missing record check through.
"""
from __future__ import annotations

import itertools
import re
import struct
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "uimod" / "src"
BUILD = ROOT / "src" / "uimod" / "build" / "Release"
DLL, PDB = BUILD / "uimod.dll", BUILD / "uimod.pdb"
THINKER_SRC = ROOT / "refs" / "thinker" / "src"

# ---- engine addresses (terranx.h) ----
MP, SERVER, CURPLAYER = 0x93F660, 0x93E8C0, 0x939284
ATTACK_FLAGS, CUR_VEH, ROAD, SCRIPT_FILE = 0x93E904, 0x9A64DC, 0x949738, 0x691B0C
VEH_COUNT, UNITS, FACTION_STATUS, FACTIONS = 0x9A64C8, 0x9AB868, 0x9A64E8, 0x96C9E0
MAP_TILES, MAP_HALF_X, MAP_AX, MAP_AY, MAP_FLAT = 0x94A30C, 0x68FAF0, 0x949870, 0x949874, 0x94988C
F_VEH_AT, F_CAN_ARTY, F_STACK_CHECK, F_FIGHT = 0x5BFE90, 0x5C0DB0, 0x5B9580, 0x506A60
F_VEH_SKIP, F_VEH_SPEED, F_POPP, F_SAYS, F_NUM, F_MSG = 0x5C1D20, 0x5C1540, 0x48C0A0, 0x625EC0, 0x625E30, 0x592EE0
F_NETMSG_POP, NETMSG = 0x47A890, 0x805338   # NetMsg_pop: thiscall (ecx = the ticker), 4 stack args, RET 0x10;
                                            # reads its label from the DEFAULT script file (its last arg is unused)
F_SET_DEF_FILE, DEF_FILE = 0x6043D0, 0x9B8AA8   # BasePop_set_def_file(name) cdecl -> 0 / 3 (> 12 chars); char[13]
F_ASK_RET = 0x506A70         # the fake fight's return path when it chains into AskHastyEngine
CURRENT_TURN = 0x9A64D4      # what aivis.cpp's g_curTurn points at (the per-turn counters roll on it)
DIR_DX, DIR_DY = 0x66EF50, 0x66EF74   # the engine's 8-direction offsets (zone of control's neighbours)
F_T_SEARCH, F_T_ALLOW = 0x5FFF00, 0x5FFF10   # where these tests point Thinker's stack_search / allow_combat (fakes)
F_ZOC = 0x5FFF20             # ... and the zoc_* hooks' trampolines (the original's answer)
F_ORDER_TRAMP, F_T_NONALLY, F_T_ATWAR, F_T_HASPACT, F_AIRDROP_NEXT = 0x5FFF30, 0x5FFF40, 0x5FFF50, 0x5FFF60, 0x5FFF70
F_VEH_WHO, F_ANYTHING_AT, F_SPOT_STACK, F_BASE_AT, F_DROP_RANGE = 0x500250, 0x5798E0, 0x5B58E0, 0x4E3A50, 0x500320
F_LOG = 0x5FFF80             # where netsync.cpp's log pointer is aimed (the recorder)
F_SPOT_LOC = 0x5B5AD0        # the engine's spot_loc: what the refused move's reveal continues to
F_STACK_FIX, F_PICK_TOP = 0x5B8E10, 0x5593E0   # stack_fix (identity here), pick_top_veh (the stack's top)
F_ZOC_PATH = 0x5FFF90        # the route-finder's zoc_path trampoline (stdcall, 3 args: the original's answer, 3)
F_ENEMY_VEH = 0x5FFFA0       # Thinker's mod_enemy_veh past the attack flags' detour (records the flags it sees)
F_ABS = 0x644F3A             # the CRT's abs (cdecl), which the engine's own quick_zoc calls
F_ZOC_MOVE, F_DRAW_TILE, F_SYNCH_BIT = 0x5C8D40, 0x46AF40, 0x591E50
BASES, BASE_SIZE, B_NAME, B_FACS = 0x97D040, 0x134, 0x13, 0x8C
WEAPONS, UNIT_WEAPON = 0x94AE60, 0x25
SECRET_PROJECTS, SP_CLOUDBASE = 0x9A6514, 35
GAME_DRAW_STATE = 0x90D91C
QUICK_ZOC, QUICK_ZOC_END = 0x593830, 0x5939FC   # the engine's quick_zoc: run from the pristine exe's own bytes
AIRDROP, AIRDROP_END = 0x4CC360, 0x4CD051       # the engine's action_airdrop (cdecl veh, x, y, flags), likewise
FAC_BIT, FAC_BIT_END = 0x50BA00, 0x50BA27       # its facility-bit helper (fac, &byte, &mask): pure
AIRDROP_STRS, AIRDROP_STRS_END = 0x687E38, 0x687F7C   # the strings it pushes (.rdata)
ENGINE_VEHS = 0x952828                          # Vehs[] where the engine's own bytes read it (the DLL reads g_vehs)
MFACTIONS, MFACTION_SIZE = 0x946F58, 0x59C      # MFactions[f].rule_flags (0x80 = alien)
# the engine's offset tables battle_fight reads (TableOffset: 289 entries, radius 8; BaseOffset: 9) -- written into the
# fake memory from Thinker's path.h, an independent source (test_zoc_hidden_rule.py holds the exe's bytes equal to it)
TABLE_OFFSET_X, TABLE_OFFSET_Y, BASE_OFFSET_X, BASE_OFFSET_Y = 0x66EFBC, 0x66F440, 0x66EF50, 0x66EF74


# The offset tables below are read from the Thinker source clone when this module is IMPORTED, where no fixture can
# stand in front of the read; nearly every test here runs on them (the fake memory). So every test of the module
# stands behind conftest's guard: a clone that is not the pinned build's source fails each of them with the pin's
# message. A fixture or a test of ANOTHER module that uses these tables asks for `thinker_clone` itself
# (test_thinker_source_pin.py finds those).
pytestmark = pytest.mark.usefixtures("thinker_clone")


def _path_h_tables() -> dict:
    src = (THINKER_SRC / "path.h").read_text(encoding="utf-8")
    out = {}
    for name in ("TableOffsetX", "TableOffsetY", "BaseOffsetX", "BaseOffsetY"):
        body = re.search(name + r"\[\] = \{(.*?)\};", src, re.S).group(1)
        out[name] = tuple(int(v) for v in re.findall(r"-?\d+", body))
    assert len(out["TableOffsetX"]) == len(out["TableOffsetY"]) == 289
    assert out["BaseOffsetX"][:9] == (1, 2, 1, 0, -1, -2, -1, 0, 0) and len(out["BaseOffsetY"]) == 9
    return out


ENGINE_TABLES = _path_h_tables()

# the per-turn counters (aivisstats_core.h): Stats = turn, openState, lastState, humans, then int c[8][kKinds]
_CORE = (SRC / "aivisstats_core.h").read_text(encoding="utf-8")
KINDS = re.findall(r"^\s*(k\w+)", _CORE[_CORE.index("enum Kind {"):_CORE.index("    kKinds")], re.M)
STATS_C = 16

# ---- layouts: Thinker's packed headers are the reference (test_layouts_match_thinker pins every one) ----
VEH_SIZE, FACTION_SIZE, UNIT_SIZE, MAP_SIZE = 0x34, 0x20CC, 0x34, 0x2C
V_X, V_Y, V_STATE, V_FLAGS, V_UNIT, V_FACTION = 0x00, 0x02, 0x04, 0x08, 0x0A, 0x0E
V_VIS, V_MOVES, V_NEXT, V_PREV = 0x27, 0x28, 0x30, 0x32
V_ORDER, V_WAYPOINT = 0x11, 0x14
F_DIPLO, U_ABILITY = 0x18, 0x20
M_ITEMS = 0x08

PACT, TREATY, TRUCE, VENDETTA = 0x1, 0x2, 0x4, 0x10
WAR = VENDETTA
HAS_MOVED, NO_HASTE, NERVE = 0x4, 0x1000, 0x80000
U_CLOAK_ARTY, U_ARTY, U_PLAIN = 1, 2, 3     # cloaked artillery, artillery, a unit that cannot bombard
CAN_ARTY = {U_CLOAK_ARTY: True, U_ARTY: True, U_PLAIN: False}
TABLE_X = (0, 1, 2, 1, 0, -1, -2, -1, 0, 2, 2, -2, -2, 1, 3, 3, 1, -1, -3, -3, -1, 4, -4, 0, 0)
TABLE_Y = (0, -1, 0, 1, 2, 1, 0, -1, -2, -2, 2, 2, -2, -3, -1, 1, 3, 3, 1, -1, -3, 0, 0, 4, -4)

STACK, STACK_TOP = 0x00100000, 0x001F0000
SENT, IMPS = 0x00300000, 0x00301000
GDT, TEB = 0x00304000, 0x00305000
GAME_LO, GAME_HI = 0x00400000, 0x00A00000
TILES, VEHS, STRS = 0x02000000, 0x03000000, 0x04000000
MAP_W, MAP_H = 20, 20
CALLEE_SAVED = {"ebx": 0x0B0B0B0B, "esi": 0x05050505, "edi": 0x0D0D0D0D, "ebp": 0x0E0E0E0E}


# ---- layouts --------------------------------------------------------------------------------------------------------

_SIZES = {"int8_t": 1, "uint8_t": 1, "char": 1, "int16_t": 2, "uint16_t": 2, "int32_t": 4, "uint32_t": 4, "int": 4}


def thinker_offsets(header: str, struct_name: str) -> dict[str, int]:
    """Field offsets of a #pragma pack(1) struct in Thinker's headers (scalar and array members up to the first
    method)."""
    text = (THINKER_SRC / header).read_text(encoding="utf-8", errors="replace")
    body = re.sub(r"/\*.*?\*/", "", text[text.index(f"struct {struct_name} {{"):], flags=re.S)
    out, off = {}, 0
    for line in body.splitlines()[1:]:
        code = line.split("//")[0].strip()
        if not code:
            continue
        if "(" in code or code.startswith("}"):
            break
        m = re.fullmatch(r"(\w+)\s+(\w+)((?:\[\d+\])*);", code)
        assert m, f"{struct_name}: cannot parse {code!r}"
        if m.group(1) not in _SIZES:
            break                       # a nested struct type: later offsets are unknown (a lookup past it fails)
        out[m.group(2)] = off
        count = 1
        for dim in re.findall(r"\[(\d+)\]", m.group(3)):
            count *= int(dim)
        off += _SIZES[m.group(1)] * count
    return out


def test_layouts_match_thinker():
    if not THINKER_SRC.exists():
        pytest.skip("refs\\thinker not cloned")
    veh = thinker_offsets("engine_veh.h", "VEH")
    unit = thinker_offsets("engine_veh.h", "UNIT")
    fac = thinker_offsets("engine_types.h", "Faction")
    sq = thinker_offsets("engine_types.h", "MAP")
    want = [(veh, "x", V_X), (veh, "y", V_Y), (veh, "state", V_STATE), (veh, "flags", V_FLAGS),
            (veh, "unit_id", V_UNIT), (veh, "faction_id", V_FACTION), (veh, "visibility", V_VIS),
            (veh, "moves_spent", V_MOVES), (veh, "next_veh_id_stack", V_NEXT), (veh, "prev_veh_id_stack", V_PREV),
            (fac, "diplo_status", F_DIPLO), (unit, "ability_flags", U_ABILITY), (sq, "items", M_ITEMS)]
    for table, field, off in want:
        assert table[field] == off, f"{field}: Thinker says {table[field]:#x}, the fakes write {off:#x}"
    # aivis.cpp's own constants against the same reference
    src = (SRC / "aivis.cpp").read_text(encoding="utf-8")
    consts = {m.group(1): int(m.group(2), 16) for m in re.finditer(r"\b(k\w+)\s*=\s*(0x[0-9A-Fa-f]+)", src)}
    for name, ref in {"kVehX": veh["x"], "kVehY": veh["y"], "kVehFlags": veh["flags"], "kVehUnit": veh["unit_id"],
                      "kVehFaction": veh["faction_id"], "kVehOrder": veh["order"], "kVehVisibility": veh["visibility"],
                      "kVehNext": veh["next_veh_id_stack"], "kVehPrev": veh["prev_veh_id_stack"],
                      "kVehState": veh["state"], "kVehMoves": veh["moves_spent"], "kVehWaypointX0": veh["waypoint_x"],
                      "kUnitAbility": unit["ability_flags"], "kUnitChassis": unit["chassis_id"],
                      "kUnitCarry": unit["carry_capacity"], "kFactionDiplo": fac["diplo_status"]}.items():
        assert consts[name] == ref, f"aivis.cpp {name} = {consts[name]:#x}, Thinker's layout says {ref:#x}"


# ---- the machine ----------------------------------------------------------------------------------------------------


def _skip_e2e(msg: str) -> None:
    """A missing input is a skip, and a failure under LONGEVITY_REQUIRE_E2E."""
    import os
    if os.environ.get("LONGEVITY_REQUIRE_E2E"):
        pytest.fail(msg + " -- LONGEVITY_REQUIRE_E2E is set, so this is a failure, not a skip.")
    pytest.skip(msg)

@pytest.fixture(scope="module")
def build():
    pefile = pytest.importorskip("pefile")
    pytest.importorskip("unicorn")
    from pdbsyms import Pdb, image_symbols
    if not DLL.exists() or not PDB.exists():
        _skip_e2e("uimod.dll / uimod.pdb not built (src\\uimod\\build.bat)")
    newest = max((SRC / n).stat().st_mtime for n in ("aivis.cpp", "aivis.h", "thinkeraivis.cpp", "thinker_pin.h"))
    assert DLL.stat().st_mtime >= newest, "uimod.dll is older than its sources: rebuild before trusting these tests"
    pe = pefile.PE(str(DLL))
    cv = [d.struct for d in pe.DIRECTORY_ENTRY_DEBUG if d.struct.Type == 2][0]   # CodeView: 'RSDS' + GUID + age
    rsds = pe.__data__[cv.PointerToRawData:cv.PointerToRawData + 24]
    pdb = Pdb(PDB)
    assert rsds[:4] == b"RSDS" and pdb.guid() == rsds[4:20] and pdb.age() == struct.unpack_from("<I", rsds, 20)[0], \
        "uimod.pdb is not the PDB of this uimod.dll"
    syms = image_symbols(PDB, DLL, "\\aivis.obj")
    tsyms = image_symbols(PDB, DLL, "\\thinkeraivis.obj")
    thinker_state = image_symbols(PDB, DLL, "\\thinkerversion.obj")["g"]   # thinkerversion.cpp's `Detected g`
    nsy = image_symbols(PDB, DLL, "\\netsync.obj")
    # netsync.cpp's log pointer (its lines and the host's mask line) and its [UIMod] DebugLog flag
    log_ptr = {"g_log": nsy["g_log"], "g_on": nsy["g_on"]}
    imports = {imp.address: imp.name.decode() for e in pe.DIRECTORY_ENTRY_IMPORT for imp in e.imports if imp.name}
    return (pe.OPTIONAL_HEADER.ImageBase, bytes(pe.get_memory_mapped_image()), syms, tsyms, imports, thinker_state,
            log_ptr)


_BOOLS = {"g_coreOk", "g_thinkerHalf", "g_zocOk", "g_thinkerZocOk", "g_netOk", "g_netValid", "g_hostSentValid", "g_revealOk", "g_bombardOk", "g_duelOk", "g_askOk",
          "g_duelFileOk"}


class Game:
    """One fresh machine: the DLL, fake engine memory, fake engine functions."""

    def __init__(self, build, debuglog=True):
        from unicorn import Uc, UC_ARCH_X86, UC_MODE_32, UC_HOOK_CODE
        base, img, self.syms, self.tsyms, imports, thinker_state, log_ptr = build
        uc = self.uc = Uc(UC_ARCH_X86, UC_MODE_32)
        uc.mem_map(base, (len(img) + 0xFFF) & ~0xFFF)
        uc.mem_write(base, img)
        for lo, size in ((STACK, 0x100000), (SENT, 0x2000), (GAME_LO, GAME_HI - GAME_LO), (TILES, 0x100000),
                         (VEHS, 0x100000), (STRS, 0x1000)):
            uc.mem_map(lo, size)
        self.imp_names = {}
        for k, (slot, name) in enumerate(sorted(imports.items())):
            stub = IMPS + 8 * k
            self.imp_names[stub] = name
            uc.mem_write(slot, struct.pack("<I", stub))
        uc.hook_add(UC_HOOK_CODE, self._imp, begin=IMPS, end=IMPS + 0x1000)
        uc.hook_add(UC_HOOK_CODE, self._engine, begin=GAME_LO, end=GAME_HI)
        self.calls: list[tuple] = []
        self.log: list[str] = []         # the lines netsync.cpp's log pointer writes (aimed at F_LOG below)
        self.tick = 0                    # what the fake GetTickCount64 answers (ms)
        self.vehs: list[tuple[int, int]] = []
        self.veh_at_pick = "last"        # which stack member the fake veh_at returns (the rules must walk to the top)
        self.fight_ret, self.popp_ret, self.speed = 1, 0, 3
        self.stack_ret = 7               # the fake stack_check's answer (the engine's, or Thinker's port)
        self.search_ret, self.allow_ret = 1, 0   # the fake Thinker stack_search / allow_combat answers
        self.nonally_ret, self.diplo_ret, self.drop_ret = 1, 1, 1   # non_ally_in_tile, at_war / has_pact, action_airdrop
        self.fight_declines = False      # the fake fight sets g_duelDeclined (the DUELHASTY "lose the turn" answer)
        self.fight_asks = None           # (ctype, defUnit): the fake fight reaches the pre-attack point
        self.real: list[tuple[int, int]] = []   # engine ranges that run their own bytes (loaded by the test)
        self.drop_fn = None              # a callable (game, veh, x, y, flags) -> the fake action_airdrop's answer
        self.zoc_move_ret = 0            # the fake zoc_move's answer
        self.bases: dict[tuple[int, int], int] = {}   # base_at's answers
        self.watch = None                # a square whose units bit every UI call records (ui_bits)
        self.ui_bits: list[int] = []
        self.thinker_state = thinker_state
        self.error = None
        self.w32(MAP_AX, MAP_W)
        self.w32(MAP_AY, MAP_H)
        self.w32(MAP_HALF_X, MAP_W // 2)
        self.w32(MAP_TILES, TILES)
        self.road(3)
        for name, at in (("TableOffsetX", TABLE_OFFSET_X), ("TableOffsetY", TABLE_OFFSET_Y),
                         ("BaseOffsetX", BASE_OFFSET_X), ("BaseOffsetY", BASE_OFFSET_Y)):
            v = ENGINE_TABLES[name]
            self.uc.mem_write(at, struct.pack(f"<{len(v)}i", *v))
        # plain PRACX: thinkerversion.cpp's detection already ran and found no thinker.dll (Detected{decided, found}).
        # Its own run opens a C++ EH frame through fs:[0], which this machine has no thread block for; a loaded
        # Thinker's reduced-mode gates are that file's, tested by its own suite.
        uc.mem_write(thinker_state, b"\x01\x00")
        uc.mem_write(DEF_FILE, b"xscript\0" + b"\xEE" * 5)   # the game's default script name (+ junk after its NUL)
        self._thread_block()
        self.uc.mem_write(STRS, b"SCRIPT\0")
        self.w32(SCRIPT_FILE, STRS)
        for x in range(MAP_W):                     # land everywhere
            for y in range(MAP_H):
                self.uc.mem_write(self.tile(x, y), b"\x60")
        for u, name in ((U_CLOAK_ARTY, b"Cloaked Artillery"), (U_ARTY, b"Artillery"), (U_PLAIN, b"Scout")):
            self.uc.mem_write(UNITS + u * UNIT_SIZE, name + b"\0")
        self.uc.mem_write(UNITS + U_CLOAK_ARTY * UNIT_SIZE + U_ABILITY, struct.pack("<I", 0x04))   # ABL_CLOAKED
        self.w32(self.syms["g_vehs"], VEHS)
        self.w32(log_ptr["g_log"], F_LOG)
        # netsync.cpp's lines are DebugLog=1 only (NetSyncOn, at install, which these tests do not run): on by default
        uc.mem_write(log_ptr["g_on"], bytes([1 if debuglog else 0]))
        self.w32(self.tsyms["g_vehs"], VEHS)
        self.w32(self.tsyms["g_battleFight"], F_FIGHT)
        # everything installed and in force for single player
        self.dll(g_coreOk=1, g_netOk=1, g_revealOk=1, g_bombardOk=1, g_duelOk=1, g_askOk=1, g_duelFileOk=1, g_local=1)
        # the carrier rides message_data's entry: WrapUpkeepSend forwards through the trampoline pointer, which here
        # is the fake engine's message_data itself
        self.dll(g_msgDataNext=F_MSG)
        # the per-turn counters are live (InstallAiVisibility points g_curTurn at CurrentTurn)
        self.w32(CURRENT_TURN, 1)
        self.dll(g_curTurn=CURRENT_TURN)
        self.humans(1)
        self.w32(CURPLAYER, 1)

    # ---- memory ----
    def w32(self, a, v):
        self.uc.mem_write(a, struct.pack("<I", v & 0xFFFFFFFF))

    def r32(self, a):
        return struct.unpack("<I", self.uc.mem_read(a, 4))[0]

    def r8(self, a):
        return self.uc.mem_read(a, 1)[0]

    def road(self, r):
        self.w32(ROAD, r)

    def dll(self, **kv):
        """Set the DLL's own globals (bools are one byte, the rest four)."""
        for k, v in kv.items():
            if k in _BOOLS:
                self.uc.mem_write(self.syms[k], bytes([v & 1]))
            else:
                self.w32(self.syms[k], v)

    def get(self, k):
        return self.r8(self.syms[k]) if k in _BOOLS else self.r32(self.syms[k])

    def counts(self):
        """The current turn's nonzero counts: {(faction, kind name): n} (aivisstats::Stats::c)."""
        n = len(KINDS)
        raw = struct.unpack(f"<{8 * n}i", self.uc.mem_read(self.syms["g_stats"] + STATS_C, 4 * 8 * n))
        return {(f, KINDS[k]): raw[f * n + k] for f in range(8) for k in range(n) if raw[f * n + k]}

    def humans(self, *factions):
        self.uc.mem_write(FACTION_STATUS, bytes([sum(1 << f for f in factions)]))

    def net(self, n):
        """A network game: n = dict(server, mask (client), sent (host), net_ok)."""
        self.w32(MP, 1)
        self.w32(SERVER, 1 if n["server"] else 0)
        self.dll(g_netOk=int(n.get("net_ok", True)),
                 g_netValid=int(n.get("mask") is not None), g_netMask=n.get("mask") or 0,
                 g_hostSentValid=int(n.get("sent") is not None), g_hostSent=n.get("sent") or 0)

    def diplo(self, f, g, v):
        self.w32(FACTIONS + f * FACTION_SIZE + F_DIPLO + g * 4, v)

    def war(self, f, g):
        self.diplo(f, g, WAR)
        self.diplo(g, f, WAR)

    def tile(self, x, y):
        return TILES + (y * (MAP_W // 2) + (x >> 1)) * MAP_SIZE

    def explore(self, x, y, f):
        sq = self.tile(x, y)
        self.uc.mem_write(sq + 4, bytes([self.r8(sq + 4) | (1 << f)]))

    def base_at(self, x, y):
        self.w32(self.tile(x, y) + M_ITEMS, 1)

    def veh(self, x, y, faction, unit, vis=0, moves=0, state=0):
        i = len(self.vehs)
        self.vehs.append((x, y))
        a = VEHS + i * VEH_SIZE
        self.uc.mem_write(a + V_X, struct.pack("<hhI", x, y, state))
        self.uc.mem_write(a + V_UNIT, struct.pack("<h", unit))
        self.uc.mem_write(a + V_FACTION, bytes([faction]))
        self.uc.mem_write(a + V_VIS, bytes([vis, moves]))
        self.w32(VEH_COUNT, len(self.vehs))
        self.relink()
        return i

    def relink(self):
        """Link every square's stack in creation order (the first unit made is the top)."""
        for sq in set(self.vehs):
            stack = [j for j, p in enumerate(self.vehs) if p == sq]
            for k, j in enumerate(stack):
                nxt = stack[k + 1] if k + 1 < len(stack) else -1
                prv = stack[k - 1] if k > 0 else -1
                self.uc.mem_write(VEHS + j * VEH_SIZE + V_NEXT, struct.pack("<hh", nxt, prv))

    def move(self, i, x, y):
        self.vehs[i] = (x, y)
        self.uc.mem_write(VEHS + i * VEH_SIZE + V_X, struct.pack("<hh", x, y))
        self.relink()

    def vset(self, i, off, fmt, v):
        self.uc.mem_write(VEHS + i * VEH_SIZE + off, struct.pack(fmt, v))

    def vfield(self, i, off, fmt="<I"):
        return struct.unpack(fmt, self.uc.mem_read(VEHS + i * VEH_SIZE + off, struct.calcsize(fmt)))[0]

    def vis(self, i):
        return self.r8(VEHS + i * VEH_SIZE + V_VIS)

    def cstr(self, a):
        b = bytes(self.uc.mem_read(a, 64))
        return b[:b.index(b"\0")].decode("latin-1")

    # ---- fakes ----
    def _thread_block(self):
        """fs -> a TEB whose SEH chain is empty (fs:[0] = -1), through a one-entry GDT: the DLL's C++ EH frames
        (thinkerversion.cpp's detection, reached from ThinkerAllows) push and pop fs:[0]."""
        from unicorn.x86_const import (UC_X86_REG_GDTR, UC_X86_REG_CS, UC_X86_REG_DS, UC_X86_REG_ES, UC_X86_REG_SS,
                                       UC_X86_REG_FS)
        uc = self.uc
        uc.mem_map(GDT, 0x1000)
        uc.mem_map(TEB, 0x1000)
        uc.mem_write(TEB, struct.pack("<I", 0xFFFFFFFF))
        uc.mem_write(TEB + 0x18, struct.pack("<I", TEB))

        def desc(base, limit, access, flags):            # flags 0xC: 4K granular, 32-bit; 0x4: byte granular, 32-bit
            return (limit & 0xFFFF) | ((base & 0xFFFFFF) << 16) | (access << 40) | (((limit >> 16) & 0xF) << 48) | \
                   (flags << 52) | (((base >> 24) & 0xFF) << 56)
        uc.mem_write(GDT + 8, struct.pack("<QQQ", desc(0, 0xFFFFF, 0x9A, 0xC),     # 1: flat code, ring 0
                                          desc(0, 0xFFFFF, 0x92, 0xC),             # 2: flat data
                                          desc(TEB, 0xFFF, 0x92, 0x4)))            # 3: the TEB
        uc.reg_write(UC_X86_REG_GDTR, (0, GDT, 4 * 8 - 1, 0))
        uc.reg_write(UC_X86_REG_CS, 1 << 3)
        for r in (UC_X86_REG_DS, UC_X86_REG_ES, UC_X86_REG_SS):
            uc.reg_write(r, 2 << 3)
        uc.reg_write(UC_X86_REG_FS, 3 << 3)

    def _ret(self, uc, eax):
        from unicorn.x86_const import UC_X86_REG_ESP, UC_X86_REG_EAX, UC_X86_REG_EIP, UC_X86_REG_ECX, UC_X86_REG_EDX
        esp = uc.reg_read(UC_X86_REG_ESP)
        ra = struct.unpack("<I", uc.mem_read(esp, 4))[0]
        uc.reg_write(UC_X86_REG_EAX, eax & 0xFFFFFFFF)
        uc.reg_write(UC_X86_REG_ECX, 0xDEAD0001)      # a cdecl callee may clobber ecx / edx
        uc.reg_write(UC_X86_REG_EDX, 0xDEAD0002)
        uc.reg_write(UC_X86_REG_ESP, esp + 4)
        uc.reg_write(UC_X86_REG_EIP, ra)

    def _args(self, uc, n):
        from unicorn.x86_const import UC_X86_REG_ESP
        esp = uc.reg_read(UC_X86_REG_ESP)
        return struct.unpack(f"<{n}i", uc.mem_read(esp + 4, 4 * n))

    def _imp(self, uc, addr, size, _):
        from unicorn.x86_const import UC_X86_REG_ESP, UC_X86_REG_EAX, UC_X86_REG_EIP
        name = self.imp_names.get(addr)
        if name in ("GetModuleHandleA", "GetModuleHandleW"):
            esp = uc.reg_read(UC_X86_REG_ESP)
            ra, p = struct.unpack("<II", uc.mem_read(esp, 8))
            wide = name.endswith("W")
            raw = bytes(uc.mem_read(p, 64)) if p else b""
            text = (raw.decode("utf-16-le", "replace") if wide else raw.decode("latin-1")).split("\0")[0] if p else ""
            # the game's own module (null or its name) -> its base; thinker.dll -> not loaded (these tests model plain
            # PRACX: the reduced-mode gates of a loaded Thinker are thinkerversion.cpp's, tested by its own suite)
            uc.reg_write(UC_X86_REG_EAX, 0 if text.lower() == "thinker.dll" else 0x400000)
            uc.reg_write(UC_X86_REG_ESP, esp + 8)     # stdcall, one argument
            uc.reg_write(UC_X86_REG_EIP, ra)
            return
        if name == "GetTickCount64":                  # netsync.cpp's writer stamps each write (stdcall, no args)
            from unicorn.x86_const import UC_X86_REG_EDX
            esp = uc.reg_read(UC_X86_REG_ESP)
            ra = struct.unpack("<I", uc.mem_read(esp, 4))[0]
            uc.reg_write(UC_X86_REG_EAX, self.tick & 0xFFFFFFFF)
            uc.reg_write(UC_X86_REG_EDX, self.tick >> 32)
            uc.reg_write(UC_X86_REG_ESP, esp + 4)
            uc.reg_write(UC_X86_REG_EIP, ra)
            return
        self.error = f"unexpected import call: {name}"
        uc.emu_stop()

    def _engine(self, uc, addr, size, _):
        from unicorn.x86_const import UC_X86_REG_ESP, UC_X86_REG_EIP, UC_X86_REG_EAX
        for lo, hi in self.real:                     # the engine's own bytes run as they are
            if lo <= addr < hi:
                return
        if addr == F_ABS:
            (v,) = self._args(uc, 1)
            return self._ret(uc, abs(v))
        if self.watch is not None and addr in (F_POPP, F_NETMSG_POP, F_SAYS, F_NUM):
            self.ui_bits.append(self.r32(self.tile(*self.watch) + M_ITEMS) & 2)
        if addr == F_ZOC_MOVE:
            self.calls.append(("zoc_move",) + self._args(uc, 3))
            self.calls.append(("zoc_move_mute", self.r32(self.syms["g_zocStatMute"])))
            return self._ret(uc, self.zoc_move_ret)
        if addr == F_DRAW_TILE:
            self.calls.append(("draw_tile",) + self._args(uc, 3))
            return self._ret(uc, 0)
        if addr == F_SYNCH_BIT:
            self.calls.append(("synch_bit",) + self._args(uc, 3))
            return self._ret(uc, 0)
        if addr == F_LOG:
            (p,) = self._args(uc, 1)
            raw = bytes(uc.mem_read(p, 2048))
            self.log.append(raw[:raw.index(b"\0")].decode("latin-1"))
            return self._ret(uc, 0)
        if addr == F_VEH_AT:
            x, y = self._args(uc, 2)
            ids = [j for j, p in enumerate(self.vehs) if p == (x, y)]
            self.calls.append(("veh_at", x, y))
            return self._ret(uc, (ids[-1] if self.veh_at_pick == "last" else ids[0]) if ids else -1)
        if addr == F_CAN_ARTY:
            unit, sea = self._args(uc, 2)
            self.calls.append(("can_arty", unit, sea))
            return self._ret(uc, 0x7FFFFF00 | int(CAN_ARTY.get(unit, False)))   # junk above al
        if addr == F_STACK_CHECK:
            self.calls.append(("stack_check",) + self._args(uc, 5))
            return self._ret(uc, self.stack_ret)
        if addr == F_T_SEARCH:
            self.calls.append(("stack_search",) + self._args(uc, 5))
            return self._ret(uc, self.search_ret)
        if addr in (F_VEH_WHO, F_ANYTHING_AT):    # the faction of the tile's first unit, or -1
            x, y = self._args(uc, 2)
            ids = [j for j, p in enumerate(self.vehs) if p == (x, y)]
            self.calls.append(("veh_who" if addr == F_VEH_WHO else "anything_at", x, y))
            return self._ret(uc, self.vfield(ids[0], V_FACTION, "<B") if ids else -1)
        if addr == F_SPOT_STACK:
            self.calls.append(("spot_stack",) + self._args(uc, 2))
            return self._ret(uc, 0)
        if addr == F_BASE_AT:
            x, y = self._args(uc, 2)
            return self._ret(uc, self.bases.get((x, y), -1))
        if addr == F_DROP_RANGE:
            return self._ret(uc, 10)
        if addr == F_ORDER_TRAMP:
            self.calls.append(("order_veh",) + self._args(uc, 3))
            return self._ret(uc, 1)
        if addr == F_T_NONALLY:
            self.calls.append(("non_ally",) + self._args(uc, 3))
            return self._ret(uc, self.nonally_ret)
        if addr in (F_T_ATWAR, F_T_HASPACT):
            self.calls.append(("at_war" if addr == F_T_ATWAR else "has_pact",) + self._args(uc, 2))
            return self._ret(uc, self.diplo_ret)
        if addr == F_AIRDROP_NEXT:
            args = self._args(uc, 4)
            self.calls.append(("airdrop",) + args)
            self.calls.append(("airdrop_units_bit", args[1], args[2], self.r32(self.tile(args[1], args[2]) + M_ITEMS) & 2))
            return self._ret(uc, self.drop_fn(self, *args) if self.drop_fn else self.drop_ret)
        if addr == F_ZOC:
            self.calls.append(("zoc",) + self._args(uc, 3))
            return self._ret(uc, 3)
        if addr == F_STACK_FIX:
            (v,) = self._args(uc, 1)
            self.calls.append(("stack_fix", v))
            return self._ret(uc, v)
        if addr == F_PICK_TOP:
            (v,) = self._args(uc, 1)
            ids = [j for j, p in enumerate(self.vehs) if 0 <= v < len(self.vehs) and p == self.vehs[v]]
            self.calls.append(("pick_top_veh", v))
            return self._ret(uc, ids[0] if ids else -1)
        if addr == F_SPOT_LOC:
            self.calls.append(("spot_loc",) + self._args(uc, 3))
            return self._ret(uc, 0)
        if addr == F_ENEMY_VEH:
            (v,) = self._args(uc, 1)
            self.calls.append(("mod_enemy_veh", v, self.r32(ATTACK_FLAGS)))
            return self._ret(uc, 1)
        if addr == F_ZOC_PATH:                       # stdcall: the callee pops its three arguments
            self.calls.append(("zoc_path",) + self._args(uc, 3))
            esp = uc.reg_read(UC_X86_REG_ESP)
            ra = struct.unpack("<I", uc.mem_read(esp, 4))[0]
            uc.reg_write(UC_X86_REG_EAX, 3)
            uc.reg_write(UC_X86_REG_ESP, esp + 4 + 12)
            uc.reg_write(UC_X86_REG_EIP, ra)
            return
        if addr == F_T_ALLOW:
            self.calls.append(("allow_combat",) + self._args(uc, 4))
            return self._ret(uc, self.allow_ret)
        if addr == F_FIGHT:
            args = self._args(uc, 5)
            self.calls.append(("fight", args, dict(
                flags=self.r32(ATTACK_FLAGS), cur=self.r32(CUR_VEH), in_duel=self.r32(self.syms["g_aivisInDuel"]),
                ask=self.get("g_askHasty"), moves=self.vfield(args[0], V_MOVES, "<B"),
                state=self.vfield(args[0], V_STATE))))
            if self.fight_declines:
                self.dll(g_duelDeclined=1)
            if self.fight_asks is not None:          # chain: the fight reaches the pre-attack point
                ctype, def_unit = self.fight_asks
                # the haste block's moves left: speed - moves spent, as the fight sees them (the restore must reach it)
                left = max(0, self.speed - self.vfield(args[0], V_MOVES, "<B"))
                self.calls.append(("left", left))
                esp = uc.reg_read(UC_X86_REG_ESP)
                f = self.vfield(args[0], V_FACTION, "<B")
                uc.mem_write(esp - 24, struct.pack("<6i", F_ASK_RET, args[0], f, ctype, left, def_unit * UNIT_SIZE))
                uc.reg_write(UC_X86_REG_ESP, esp - 24)
                uc.reg_write(UC_X86_REG_EIP, self.syms["AskHastyEngine"])
                return
            return self._ret(uc, self.fight_ret)
        if addr == F_ASK_RET:                         # AskHastyEngine returned into the fake fight
            asked = uc.reg_read(UC_X86_REG_EAX)
            self.calls.append(("ask_returned", asked))
            esp = uc.reg_read(UC_X86_REG_ESP)        # cdecl: its five arguments are still on the stack
            uc.reg_write(UC_X86_REG_ESP, esp + 20)
            return self._ret(uc, 0 if asked else self.fight_ret)
        if addr == F_VEH_SKIP:
            self.calls.append(("veh_skip",) + self._args(uc, 1))
            return self._ret(uc, 0)
        if addr == F_VEH_SPEED:
            self.calls.append(("veh_speed",) + self._args(uc, 2))
            return self._ret(uc, self.speed)
        if addr == F_POPP:
            file, label, a3, pcx, fn = self._args(uc, 5)
            self.calls.append(("popp", self.cstr(file), self.cstr(label), self.cstr(pcx)))
            self.w32(ATTACK_FLAGS, 0x55)             # a modal pumps messages: the flags must be restored after it
            return self._ret(uc, self.popp_ret)
        if addr == F_NETMSG_POP:
            from unicorn.x86_const import UC_X86_REG_ECX
            this = uc.reg_read(UC_X86_REG_ECX)
            label, delay, a4, _unused = self._args(uc, 4)
            self.calls.append(("netmsg", this, self.cstr(label), delay, a4, self.cstr(DEF_FILE)))   # the file it reads
            if _unused:
                self.calls.append(("netmsg_pcx", self.cstr(_unused)))
            esp = uc.reg_read(UC_X86_REG_ESP)
            ra = struct.unpack("<I", uc.mem_read(esp, 4))[0]
            uc.reg_write(UC_X86_REG_ESP, esp + 4 + 16)   # callee-cleaned
            uc.reg_write(UC_X86_REG_EAX, 0)
            uc.reg_write(UC_X86_REG_EIP, ra)
            return
        if addr == F_SET_DEF_FILE:
            (p,) = self._args(uc, 1)
            name = self.cstr(p)
            self.calls.append(("set_def_file", name))
            if len(name) > 12:
                return self._ret(uc, 3)
            uc.mem_write(DEF_FILE, name.encode("latin-1") + b"\0")
            return self._ret(uc, 0)
        if addr == F_SAYS:
            slot, text, a3, a4 = self._args(uc, 4)
            self.calls.append(("says", slot, self.cstr(text)))
            return self._ret(uc, 0)
        if addr == F_NUM:
            self.calls.append(("num",) + self._args(uc, 2))
            return self._ret(uc, 0)
        if addr == F_MSG:
            self.calls.append(("message_data",) + tuple(a & 0xFFFFFFFF for a in self._args(uc, 6)))
            return self._ret(uc, 0)
        self.error = f"unexpected engine call {addr:#x}"
        uc.emu_stop()

    # ---- calling ----
    def call(self, fn, *args, thinker=False, stdcall=False):
        from unicorn import x86_const as R
        addr = fn if isinstance(fn, int) else (self.tsyms if thinker else self.syms)[fn]
        esp = STACK_TOP - 4 * (len(args) + 1)
        self.uc.mem_write(esp, struct.pack(f"<I{len(args)}i", SENT, *args))
        self.uc.reg_write(R.UC_X86_REG_ESP, esp)
        for reg, v in CALLEE_SAVED.items():
            self.uc.reg_write(getattr(R, f"UC_X86_REG_{reg.upper()}"), v)
        self.uc.emu_start(addr, SENT, count=200_000)
        assert self.error is None, self.error
        assert self.uc.reg_read(R.UC_X86_REG_EIP) == SENT, f"{fn}: did not return (instruction budget spent)"
        want = esp + 4 + (4 * len(args) if stdcall else 0)
        assert self.uc.reg_read(R.UC_X86_REG_ESP) == want, f"{fn}: unbalanced stack (not {'stdcall' if stdcall else 'cdecl'}?)"
        for reg, v in CALLEE_SAVED.items():
            assert self.uc.reg_read(getattr(R, f"UC_X86_REG_{reg.upper()}")) == v, f"{fn}: {reg} not preserved"
        return self.uc.reg_read(R.UC_X86_REG_EAX)

    def named(self, kind):
        return [c for c in self.calls if c[0] == kind]


# ---- the rules as the spec states them -----------------------------------------------------------------------------

def mutual_war(dip, f, g):
    """Spec B1: vendetta in both directions and no truce / treaty / pact either way; natives at war with everyone."""
    if f == g:
        return False
    if f == 0 or g == 0:
        return True
    a, b = dip.get((f, g), 0), dip.get((g, f), 0)
    return bool(a & VENDETTA) and bool(b & VENDETTA) and not ((a | b) & (PACT | TREATY | TRUCE))


def rule(bit, local_on, installed, n):
    """Spec common rules: single player = the local value; a host = the mask it last broadcast; a client = the mask it
    received; nothing broadcast / received, no carrier, or the group not installed -> off."""
    if not installed:
        return False
    if n is None:
        return local_on
    if not n.get("net_ok", True):
        return False
    # a host its last broadcast; a client -- or a host that has not broadcast yet (it became host mid-session) -- the
    # mask it last received (review 2026-11-15)
    m = n["sent"] if n["server"] and n.get("sent") is not None else n.get("mask")
    return m is not None and bool(m & (1 << bit))


ALL = 0x1FF
NETS = {
    "single": None,
    "host_sent_all": dict(server=1, sent=ALL),
    "host_cloak_off": dict(server=1, sent=ALL & ~0x41),         # host's cloak setting off: bits 0 and 6 clear
    "host_before_first_broadcast": dict(server=1),
    "host_new_follows_last_received": dict(server=1, mask=ALL & ~0x100),   # became host mid-session: no broadcast yet
    "host_new_sent_overrides": dict(server=1, mask=0x1F, sent=ALL),        # once it broadcasts, its own mask wins
    "host_no_carrier": dict(server=1, sent=ALL, net_ok=False),
    "client_101": dict(server=0, mask=ALL),
    "client_101_cloak_off": dict(server=0, mask=ALL & ~0x41),
    "client_follows_100_host": dict(server=0, mask=0x1F),       # a 1.0.0 host sends bits 0..4 only
    "client_nothing_received": dict(server=0),
    "client_no_carrier": dict(server=0, mask=ALL, net_ok=False),
}

# diplomacy between the firer's faction 1 and faction 2, both directions
DIPLO = {
    "war": {(1, 2): WAR, (2, 1): WAR},
    "war_one_way": {(1, 2): WAR, (2, 1): 0},
    "war_other_way": {(1, 2): 0, (2, 1): WAR},
    "truce": {(1, 2): WAR | TRUCE, (2, 1): WAR | TRUCE},
    "truce_their_side": {(1, 2): WAR, (2, 1): WAR | TRUCE},
    "treaty_over_war": {(1, 2): WAR | TREATY, (2, 1): WAR | TREATY},
    "treaty_our_side": {(1, 2): WAR | TREATY, (2, 1): WAR},
    "pact_over_war": {(1, 2): WAR | PACT, (2, 1): WAR | PACT},
    "pact_their_side": {(1, 2): WAR, (2, 1): WAR | PACT},
    "treaty": {(1, 2): TREATY, (2, 1): TREATY},
    "none": {},
}


def _dip(diplo):
    d = dict(DIPLO[diplo])
    for f, g in ((1, 3), (2, 3), (2, 4), (2, 5), (3, 4)):
        d[(f, g)] = d[(g, f)] = WAR
    d[(1, 4)] = d[(4, 1)] = WAR | PACT          # faction 4: the firer's pact partner (vendetta bit left set on purpose)
    d[(1, 5)] = d[(5, 1)] = WAR | TREATY        # faction 5: a treaty partner
    return d


def _world(g, diplo="war", net=None):
    for (f, h), v in _dip(diplo).items():
        g.diplo(f, h, v)
    if net is not None:
        g.net(net)


# ---- the bombard scan: fix 2's cloak half + the non-war skip (BombardStackCheck) -----------------------------------

SQUARES = {   # units on the scanned square: (faction, unit, seen by the firer's faction 1); the first made is the top
    "foreign_arty": [(2, U_ARTY, False)],
    "foreign_hidden": [(2, U_CLOAK_ARTY, False)],
    "foreign_seen_cloaked": [(2, U_CLOAK_ARTY, True)],
    "own": [(1, U_ARTY, False)],
    "natives": [(0, U_ARTY, False)],
    "arty_beside_scout_of_3": [(2, U_ARTY, False), (3, U_PLAIN, False)],
    "scout_of_3_then_arty": [(3, U_PLAIN, False), (2, U_ARTY, False)],
    "arty_of_2_and_3": [(2, U_ARTY, False), (3, U_ARTY, False)],
    "arty_of_3_then_2": [(3, U_ARTY, False), (2, U_ARTY, False)],
    "only_a_scout_of_3": [(3, U_PLAIN, False)],
    "pact_partner_arty": [(4, U_ARTY, False)],
}


def _scan_expect(units, owner, ff, passed, dip, n, firer, local, bomb_ok=True, duel_ok=True, base=False,
                 reveal_ok=True):
    counted = [fac for fac, unit, _s in units if (owner < 0 or fac == owner) and CAN_ARTY[unit]]
    assert bomb_ok or not duel_ok, "impossible: the duel group requires the scan group"
    # user 2026-11-15: a stack that cannot take a FAIR duel (a friendly unit of any kind on it, a base) is passed by
    fair = not base and all(mutual_war(dip, ff, fac) for fac, _u, _s in units)
    peace = rule(8, True, duel_ok, n) and (not any(mutual_war(dip, ff, fac) for fac in counted) or not fair)
    hidden = (not base) and all(fac != ff and unit == U_CLOAK_ARTY and not seen for fac, unit, seen in units)
    if firer.startswith("ai"):
        on = rule(6, local != 0, bomb_ok and reveal_ok, n)   # needs the reveal group too (review 2026-11-15)
    elif firer == "human":
        on = n is None and rule(7, True, bomb_ok, n)         # single machine only: a human's seen bits are local
    else:
        on = False                                    # natives: the cloak half is vanilla
    if peace:
        return "kBombIneligible"
    if on and units[passed][0] != ff and hidden:
        return "kBombAiHidden" if firer.startswith("ai") else "kBombHumanHidden"
    return None


def _scan(build, units, *, owner, diplo="war", firer="human", net=None, passed=0, local=1, groups=None, base=False):
    g = Game(build)
    _world(g, diplo, NETS[net] if net else None)
    g.dll(g_local=local, **(groups or {}))
    if firer.startswith("ai"):
        g.humans(3)
    ff = 0 if firer == "native" else 1
    actor = g.veh(5, 5, ff, U_ARTY)
    ids = [g.veh(7, 5, fac, unit, vis=(1 << ff) if seen else 0) for fac, unit, seen in units]
    if base:
        g.base_at(7, 5)
    r = g.call("BombardStackCheck", ids[passed], 15, owner, -1, -1, actor)
    kind = _scan_expect(units, owner, ff, passed, _dip(diplo), NETS[net] if net else None, firer, local,
                        bomb_ok=bool((groups or {}).get("g_bombardOk", 1)),
                        duel_ok=bool((groups or {}).get("g_duelOk", 1)), base=base,
                        reveal_ok=bool((groups or {}).get("g_revealOk", 1)))
    # the engine's own answer is asked either way (a pure read; on a skip it is the count's evidence)
    assert g.named("stack_check") == [("stack_check", ids[passed], 15, owner, -1, -1)]
    if kind:
        assert r == 0, "skipped: the scan sees no stack here"
        assert g.counts() == {(ff, kind): 1}, "one count of the skip's own kind, for the firer"
    else:
        assert r == 7, "the engine's own answer"
        assert g.counts() == {}, "nothing changed, nothing counted"
    return g


def _war_rule_cases():
    """square x diplo x owner x the unit handed to the scan (the top, the last made).  A square holding one unit has
    one case per diplo / owner: its top IS its last (the same call)."""
    return [pytest.param(square, diplo, owner, passed, id=f"{square}-{diplo}-{owner}-{name}")
            for square, units in SQUARES.items() for diplo in DIPLO for owner in (-1, 2, 3)
            for passed, name in ((0, "top"), (-1, "last")) if name == "top" or len(units) > 1]


@pytest.mark.parametrize("square,diplo,owner,passed", _war_rule_cases())
def test_scan_war_rules(build, square, diplo, owner, passed):
    """Single player, a human firer: which stacks the scan no longer sees (only units type 15 counts decide)."""
    units = SQUARES[square]
    _scan(build, units, owner=owner, diplo=diplo, passed=passed % len(units))


@pytest.mark.parametrize("groups", [{}, {"g_duelOk": 0}, {"g_bombardOk": 0, "g_duelOk": 0}, {"g_revealOk": 0}],
                         ids=["all", "no_duel_group", "no_scan_group", "no_reveal_group"])   # duel needs the scan group
@pytest.mark.parametrize("net", NETS)
@pytest.mark.parametrize("square", ["foreign_hidden", "foreign_arty", "own", "pact_partner_arty"])
@pytest.mark.parametrize("firer,local", [("human", 1), ("ai", 1), ("ai_local_off", 0), ("native", 1)])
def test_scan_gates(build, firer, local, square, net, groups):
    """Who the rules apply to, and when: the setting, the host's broadcast, a 1.0.0 host, a missing group."""
    _scan(build, SQUARES[square], owner=-1, firer=firer, net=net, local=local, groups=groups)


def test_scan_passes_by_at_war_artillery_in_a_base(build):
    """No silent BLOCK (user 2026-11-15): a base square cannot take a fair duel, so the scan goes on."""
    g = _scan(build, SQUARES["foreign_arty"], owner=-1, base=True)
    assert g.counts() == {(1, "kBombIneligible"): 1}


@pytest.mark.parametrize("duel_ok", [1, 0])
def test_scan_firer_that_cannot_bombard_passes_every_stack(build, duel_ok):
    """A firer with no artillery of its own (a terrain strike by any other unit) cannot duel: with the duel repaired
    every at-war artillery stack is passed by and the bombardment lands; without it, vanilla asks stack_check."""
    g = Game(build)
    _world(g, "war", None)
    g.dll(g_local=1, g_duelOk=duel_ok)
    actor = g.veh(5, 5, 1, U_PLAIN)
    stack = g.veh(7, 5, 2, U_ARTY)
    r = g.call("BombardStackCheck", stack, 15, -1, -1, -1, actor)
    if duel_ok:
        assert r == 0 and g.counts() == {(1, "kBombIneligible"): 1}
    else:
        assert r == 7 and g.counts() == {}


def test_scan_hidden_stack_in_a_base_is_seen(build):
    _scan(build, SQUARES["foreign_hidden"], owner=-1, base=True)


def test_scan_hidden_stack_passed_by_its_last_unit(build):
    _scan(build, [(2, U_CLOAK_ARTY, False), (2, U_CLOAK_ARTY, True)], owner=-1, passed=1)


# ---- fix 3: the repaired duel (WrapDestroySkip + WrapBombardDuel) ---------------------------------------------------

def _duel(build, *, diplo="war", net=None, target=((2, U_ARTY),), firer_unit=U_ARTY, firer_faction=1, base=False,
          offset=2, at=(5, 5), humans=(1,), local=1, flat=False, state=NERVE, moves=1, mutate=None, groups=None,
          seen=False):
    g = Game(build)
    _world(g, diplo, net)
    g.dll(**(groups or {}))
    g.humans(*humans)
    g.w32(CURPLAYER, local)
    g.w32(MAP_FLAT, 1 if flat else 0)
    x, y = at
    actor = g.veh(x, y, firer_faction, firer_unit, moves=moves, state=state)
    g.w32(ATTACK_FLAGS, 0x13)            # the stale value vanilla leaves
    g.w32(CUR_VEH, 0x77)
    g.call("WrapDestroySkip", actor)     # the entry veh_skip: records the firer, then spends its moves
    assert g.named("veh_skip") == [("veh_skip", actor)]
    g.vset(actor, V_MOVES, "<B", g.speed)          # veh_skip spent every move
    if mutate:
        mutate(g, actor)                 # the firer changes between the record and the fight
    x, y = g.vehs[actor]
    tx, ty = x + TABLE_X[offset], y + TABLE_Y[offset]
    if not flat:
        tx %= MAP_W
    for fac, unit in target:
        g.veh(tx, ty, fac, unit, vis=(1 << firer_faction) if seen else 0)
    if seen:
        g.explore(tx, ty, firer_faction)
    if base:
        g.base_at(tx, ty)
    g.calls.clear()
    return g, actor


def _fought(g):
    return [c for c in g.calls if c[0] == "fight"]


def _restored(g):
    assert g.r32(ATTACK_FLAGS) == 0x13, "the flags are restored"
    assert g.r32(g.syms["g_aivisInDuel"]) == 0 and g.get("g_askHasty") == 0
    assert struct.unpack("<i", g.uc.mem_read(g.syms["g_duel"], 4))[0] == -1, "the record is consumed"


@pytest.mark.parametrize("pick", ["first", "last"])
@pytest.mark.parametrize("diplo", DIPLO)
def test_duel_fights_only_at_mutual_war(build, diplo, pick):
    g, actor = _duel(build, diplo=diplo, target=((2, U_ARTY), (2, U_ARTY)))
    g.veh_at_pick = pick
    r = g.call("WrapBombardDuel", actor, 2, 0, 0, 0)
    if mutual_war(_dip(diplo), 1, 2):
        (_, args, at) = _fought(g)[0]
        assert args == (actor, 2, 0, 0, 0) and r == 1
        notice = ("netmsg", NETMSG, "DUELFIRE", 5000, 0, "uimod_duel")
        assert g.named("netmsg") == [notice], "the firer's ticker says the enemy returns fire"
        assert g.calls.index(notice) < g.calls.index(_fought(g)[0]), "before the duel is fought"
        assert at["flags"] == 2, "execute, non-interactive"
        assert at["moves"] == 1, "the firer's moves before the entry veh_skip"
        assert at["state"] & NERVE == 0, "no stale used-nerve-gas"
        assert at["cur"] == actor and at["in_duel"] == 1
        assert at["ask"] == 2, "single player, the local human firer: DUELHASTY may be asked"
    else:
        assert not _fought(g) and r == 0, "BLOCK: no shot"
        assert not g.named("netmsg"), "a BLOCK says nothing"
    assert g.counts() == {(1, "kDuelFought" if mutual_war(_dip(diplo), 1, 2) else "kDuelBlocked"): 1}
    _restored(g)
    assert not g.named("veh_skip")


@pytest.mark.parametrize("file_ok", [1, 0])
@pytest.mark.parametrize("net", ["single", "host_sent_all", "client_101"])
@pytest.mark.parametrize("firer", ["local_human", "other_human", "ai"])
def test_duel_notice_only_on_the_firers_machine(build, net, firer, file_ok):
    """The ticker is display only: the local human firer's machine, single player or network, never a peer's or an
    AI's (and nothing without the script file)."""
    humans = {"local_human": (1,), "other_human": (1, 2), "ai": (3,)}[firer]
    local = 2 if firer == "other_human" else 1
    g, actor = _duel(build, net=NETS[net], humans=humans, local=local, groups={"g_duelFileOk": file_ok})
    g.call("WrapBombardDuel", actor, 2, 0, 0, 0)
    assert _fought(g)
    shown = file_ok and firer == "local_human"
    assert g.named("netmsg") == ([("netmsg", NETMSG, "DUELFIRE", 5000, 0, "uimod_duel")] if shown else [])
    assert g.named("set_def_file") == ([("set_def_file", "uimod_duel"), ("set_def_file", "xscript")] if shown else [])
    assert g.cstr(DEF_FILE) == "xscript", "the game's default script file is put back"


def test_duel_notice_text():
    src = (SRC / "aivis.cpp").read_text(encoding="utf-8")
    body = src[src.index("bool BuildDuelFile()"):]
    body = body[:body.index("\n}\n") if "\n}\n" in body else body.index("\r\n}\r\n")]
    assert '"#DUELFIRE\\r\\n#xs 440\\r\\n#caption Operations Director\\r\\n"' in body
    assert '"Enemy artillery is returning fire!\\r\\n\\r\\n";' in body, "the user's wording (2026-11-15)"
    assert "if (g_askOk || g_duelOk) g_duelFileOk = BuildDuelFile();" in src, "the engine half writes it for the duel too"
    assert "if (duel && !g_duelFileOk) g_duelFileOk = BuildDuelFile();" in src, \
        "under Thinker only with the duel: never installed there (5.6.1), so the file is not written"
    assert "(ask || duel) && !g_duelFileOk" not in src


def _moved_x(g, a):
    g.move(a, g.vehs[a][0] + 1, g.vehs[a][1])


def _moved_y(g, a):
    g.move(a, g.vehs[a][0], g.vehs[a][1] + 1)


def _other_unit(g, a):
    g.vset(a, V_UNIT, "<h", U_CLOAK_ARTY)


def _other_faction(g, a):
    g.vset(a, V_FACTION, "<B", 3)


def _record_of_another(g, a):
    other = g.veh(15, 15, 1, U_ARTY, moves=1)
    g.call("WrapDestroySkip", other)


@pytest.mark.parametrize("case,blocks,kw", [
    ("baseline", False, {}),
    ("cannot_bombard", True, dict(firer_unit=U_PLAIN)),
    ("base_square", True, dict(base=True)),
    ("pact_partner_first_on_square", True, dict(target=((4, U_ARTY), (2, U_ARTY)))),
    ("pact_partner_last_on_square", True, dict(target=((2, U_ARTY), (4, U_ARTY)))),
    ("treaty_partner_first_on_square", True, dict(target=((5, U_PLAIN), (2, U_ARTY)))),
    ("own_unit_first_on_square", True, dict(target=((1, U_PLAIN), (2, U_ARTY)))),
    ("natives_on_square", False, dict(target=((0, U_ARTY), (2, U_ARTY)))),
    ("native_firer", False, dict(firer_faction=0)),
    ("firer_moved_x", True, dict(mutate=_moved_x)),
    ("firer_moved_y", True, dict(mutate=_moved_y)),
    ("firer_unit_changed", True, dict(mutate=_other_unit)),
    ("firer_faction_changed", True, dict(mutate=_other_faction)),
    ("record_of_another_vehicle", True, dict(mutate=_record_of_another)),
    ("wraps_west_edge", False, dict(at=(0, 5), offset=6)),          # dx -2 -> x 18
    ("wraps_east_edge", False, dict(at=(19, 5), offset=2)),         # dx +2 -> x 1
    ("flat_map_off_edge", True, dict(at=(0, 5), offset=6, flat=True)),
])
def test_duel_safe_cases(build, case, blocks, kw):
    g, actor = _duel(build, **kw)
    g.veh_at_pick = "last"
    r = g.call("WrapBombardDuel", actor, kw.get("offset", 2), 0, 0, 0)
    assert bool(_fought(g)) is not blocks and (r == 0) is blocks
    assert g.counts() == {(g.vfield(actor, V_FACTION, "<B"), "kDuelBlocked" if blocks else "kDuelFought"): 1}, \
        "one count, for the firer's faction as the duel saw it"
    if case == "wraps_west_edge":
        assert ("veh_at", MAP_W - 2, 5) in g.calls
    if case == "wraps_east_edge":
        assert ("veh_at", 1, 5) in g.calls
    if case == "cannot_bombard":
        assert ("can_arty", U_PLAIN, 1) in g.calls
    _restored(g)


@pytest.mark.parametrize("offset", [0, 25, -1])
def test_duel_bad_offset_is_never_fought(build, offset):
    g, actor = _duel(build)
    assert g.call("WrapBombardDuel", actor, offset, 0, 0, 0) == 0 and not _fought(g)
    assert g.counts() == {(1, "kDuelBlocked"): 1}


@pytest.mark.parametrize("why", ["client_follows_100_host", "client_nothing_received", "host_before_first_broadcast",
                                 "client_no_carrier", "no_duel_group"])
def test_duel_is_vanilla_when_bit_8_is_not_in_force(build, why):
    if why == "no_duel_group":
        g, actor = _duel(build, groups={"g_duelOk": 0})
    else:
        g, actor = _duel(build, net=NETS[why])
    r = g.call("WrapBombardDuel", actor, 2, 0, 0, 0)
    (_, _args, at) = _fought(g)[0]
    assert r == 1 and at["flags"] == 0x13 and at["cur"] == 0x77 and at["moves"] == g.speed and at["in_duel"] == 0, \
        "vanilla: the stale flags, no restored moves, no duel marker"
    assert not g.named("netmsg"), "vanilla's own path: no notice"
    assert g.counts() == {}, "the repair did not act: nothing counted"


@pytest.mark.parametrize("ask_ok", [1, 0])
@pytest.mark.parametrize("net", ["single", "host_sent_all", "client_101"])
@pytest.mark.parametrize("firer", ["local_human", "other_human", "ai"])
def test_duel_asks_only_the_local_human_in_single_player(build, net, firer, ask_ok):
    humans = {"local_human": (1,), "other_human": (1, 2), "ai": (3,)}[firer]
    local = 2 if firer == "other_human" else 1
    g, actor = _duel(build, net=NETS[net], humans=humans, local=local, groups={"g_askOk": ask_ok})
    g.call("WrapBombardDuel", actor, 2, 0, 0, 0)
    (_, _args, at) = _fought(g)[0]
    asks = ask_ok and net == "single" and firer == "local_human"
    assert at["ask"] == (2 if asks else 0)


def test_duel_declined_loses_the_turn(build):
    g, actor = _duel(build, state=0)
    g.fight_declines = True
    r = g.call("WrapBombardDuel", actor, 2, 0, 0, 0)
    assert r == 1
    assert g.named("veh_skip") == [("veh_skip", actor)], "the declined firer is skipped after the call"
    assert not g.vfield(actor, V_STATE) & HAS_MOVED, "the engine's own veh_skip decides the state"
    assert g.get("g_duelDeclined") == 0
    assert g.counts() == {(1, "kDuelDeclined"): 1}


def test_duel_block_writes_nothing_to_the_firer(build):
    g, actor = _duel(build, diplo="truce", state=0)
    r = g.call("WrapBombardDuel", actor, 2, 0, 0, 0)
    assert r == 0 and not _fought(g)
    assert not g.vfield(actor, V_STATE) & HAS_MOVED
    assert g.counts() == {(1, "kDuelBlocked"): 1}


@pytest.mark.parametrize("recorded,popp,asked,fought", [
    (1, 0, True, True),          # one move left of three: hasty -> DUELHASTY; "Order the assault." -> fight
    (1, 1, True, False),         # "Await preparations and lose the turn." -> no fight, firer skipped
    (0, 0, False, True),         # a full turn's moves left: no penalty, no question
])
def test_duel_chain_through_duelhasty(build, recorded, popp, asked, fought):
    """The whole path: the restored moves reach the haste block, which asks DUELHASTY; the answer decides."""
    g, actor = _duel(build, state=0, moves=recorded, seen=True)
    g.popp_ret = popp
    g.fight_asks = (3, U_ARTY)
    r = g.call("WrapBombardDuel", actor, 2, 0, 0, 0)
    assert g.named("left") == [("left", g.speed - recorded)]
    popps = g.named("popp")
    if asked:
        assert [p[1:3] for p in popps] == [("uimod_duel", "DUELHASTY")]
        assert ("says", 1, "Artillery") in g.calls, "$UNITTYPE1 = the defender"
    else:
        assert not popps
    assert r == (1 if fought else 0)
    assert g.named("veh_skip") == ([] if fought else [("veh_skip", actor)])
    # DUELHASTY's answer counts in both groups (the question, and what the duel did)
    want = {(1, "kDuelFought" if fought else "kDuelDeclined"): 1}
    if asked:
        want[(1, "kHastyAssault" if popp == 0 else "kHastyAwait")] = 1
    assert g.counts() == want


# ---- fix 4: the ask (AskHastyEngine -> AskHastyCore) ----------------------------------------------------------------

ASK_CASES = {   # name -> (overrides, asks)
    "long_range_fire": ({}, True),
    "no_mark": ({"mark": 0}, False),
    "not_interactive_pass": ({"flags": 2}, False),
    "network_check_pass": ({"flags": 1, "mp": 1}, True),
    "bombardment_not_duel": ({"ctype": 1}, False),
    "no_haste_state": ({"state": NO_HASTE}, False),
    "unit_0xF": ({"unit": 0xF}, False),
    "unit_0x8": ({"unit": 0x8}, False),
    "not_the_local_player": ({"local": 2, "humans": (1, 2)}, False),
    "ai_firer": ({"humans": ()}, False),
    "native_firer": ({"f": 0}, False),
    "redirect_single_player": ({"mark": 2}, True),
    "redirect_network": ({"mark": 2, "mp": 1}, False),
    "redirect_no_defender": ({"mark": 2, "def_off": -1}, False),
    "redirect_bad_defender_offset": ({"mark": 2, "def_off": 0x35}, False),
    # 0x1000: battle_fight_2 clears it on the network check pass before the execute pass applies the penalty
    "no_haste_state_network": ({"state": NO_HASTE, "flags": 1, "mp": 1}, True),
    # the #134 visibility rule (hasty-561, 2026-12-06): the target square, re-read at ask time
    "target_unknown": ({"target": None}, False),
    "target_unexplored": ({"explored": False}, False),
    "target_unexplored_map_revealed": ({"explored": False, "revealed": True}, True),
    "target_is_a_base": ({"base": True}, False),
    "defender_unseen": ({"stack": ((2, U_ARTY, False),)}, False),
    "second_unit_unseen": ({"stack": ((2, U_ARTY, True), (2, U_PLAIN, False))}, False),
    "drawn_unit_not_the_defender_type": ({"stack": ((2, U_PLAIN, True), (2, U_ARTY, True))}, False),
    "drawn_same_type_as_defender": ({"stack": ((2, U_ARTY, True), (2, U_ARTY, True))}, True),
    "defender_cannot_bombard": ({"stack": ((2, U_PLAIN, True),), "def_off": U_PLAIN * UNIT_SIZE}, False),
    "redirect_defender_unseen": ({"mark": 2, "stack": ((2, U_ARTY, False),)}, False),
    "redirect_target_is_a_base": ({"mark": 2, "base": True}, False),
}


def _ask_target(g, o, f=1):
    """The target square (7, 5): a stack of (faction, unit, seen by f) units, the first made on top; explored by f."""
    target = o.get("target", (7, 5))
    if target is None:
        g.dll(g_askTx=0xFFFFFFFF, g_askTy=0xFFFFFFFF)
        return
    for fac, unit, seen in o.get("stack", ((2, U_ARTY, True),)):
        g.veh(*target, fac, unit, vis=(1 << f) if seen else 0)
    if o.get("explored", True):
        g.explore(*target, f)
    if o.get("revealed"):
        g.w32(FACTIONS + f * FACTION_SIZE, 0x200)       # PFLAG_MAP_REVEALED
    if o.get("base"):
        g.base_at(*target)
    g.dll(g_askTx=target[0], g_askTy=target[1])


def _ask(build, o, answer, left=1, road=3):
    g = Game(build)
    f = o.get("f", 1)
    g.humans(*o.get("humans", (1,)))
    g.w32(CURPLAYER, o.get("local", 1))
    g.w32(MP, o.get("mp", 0))
    g.road(road)
    atk = g.veh(5, 5, f, o.get("unit", U_ARTY), state=o.get("state", 0))
    _ask_target(g, o)
    g.dll(g_askHasty=o.get("mark", 1))
    flags = o.get("flags", 3)
    g.w32(ATTACK_FLAGS, flags)
    g.popp_ret = answer
    r = g.call("AskHastyEngine", atk, f, o.get("ctype", 3), left, o.get("def_off", U_ARTY * UNIT_SIZE))
    assert g.get("g_askHasty") == 0, "the mark is one-shot"
    assert g.r32(ATTACK_FLAGS) == flags, "the flags survive the modal"
    return g, r


@pytest.mark.parametrize("answer", [0, 1])
@pytest.mark.parametrize("case", ASK_CASES)
def test_ask_hasty(build, case, answer):
    o, asks = ASK_CASES[case]
    g, r = _ask(build, o, answer)
    popps = g.named("popp")
    if not asks:
        assert r == 0 and not popps and not g.named("says")
        assert g.counts() == {}, "no question, nothing counted"
        return
    assert g.counts() == {(o.get("f", 1), "kHastyAssault" if answer == 0 else "kHastyAwait"): 1}
    redirect = o.get("mark", 1) == 2
    assert popps == [("popp", "uimod_duel" if redirect else "SCRIPT", "DUELHASTY" if redirect else "HASTY",
                      "bad_sm.pcx")]
    assert ("says", 0, "Artillery") in g.calls and ("num", 0, 1) in g.calls and ("num", 1, 3) in g.calls
    assert r == answer, "0 = Order the assault., anything else cancels"
    assert g.get("g_duelDeclined") == (1 if redirect and answer else 0)


@pytest.mark.parametrize("road,delta", [(r, d) for r in (1, 2, 3, 4) for d in (-2, -1, 0, 1, 996) if r + d >= 0])
def test_ask_only_below_one_full_move(build, road, delta):
    """The haste penalty applies when the moves left are below one full move (the road rate): exactly one full move,
    or more, asks nothing."""
    left = road + delta
    g, r = _ask(build, {}, 1, left=left, road=road)
    assert r == int(left < road) and bool(g.named("popp")) is (left < road)


@pytest.mark.parametrize("mark,speed,moves,asks", [(0, 3, 2, False), (1, 3, 2, True), (1, 6, 3, False),
                                                    (1, 6, 4, True), (1, 3, 5, True), (1, 9, 0, False)])
def test_thinker_ask_computes_moves_left(build, mark, speed, moves, asks):
    g = Game(build)
    g.speed = speed
    atk = g.veh(5, 5, 1, U_ARTY, moves=moves)
    _ask_target(g, {})
    g.dll(g_askHasty=mark)
    g.w32(ATTACK_FLAGS, 3)
    g.popp_ret = 1
    r = g.call("AskHastyT", atk, 1, 1, 3, U_ARTY, thinker=True)
    assert bool(g.named("veh_speed")) is (mark != 0), "no mark, no work"
    assert r == int(asks)
    if asks:
        assert ("num", 0, max(0, speed - moves)) in g.calls


def test_long_range_fire_marks_its_call(build):
    g = Game(build)
    atk = g.veh(5, 5, 1, U_ARTY)
    g.dll(g_askHasty=7)
    r = g.call("WrapArtyFight", atk, 2, 0, 0, 0)
    (_, _args, at) = _fought(g)[0]
    assert r == 1 and at["ask"] == 1 and g.get("g_askHasty") == 7


# ---- fix 1: the combat reveal (CombatReveal) ------------------------------------------------------------------------

@pytest.mark.parametrize("core_ok", [1, 0])
@pytest.mark.parametrize("reveal_ok", [1, 0])
@pytest.mark.parametrize("net", NETS)
@pytest.mark.parametrize("local", [1, 0])
@pytest.mark.parametrize("hidden", ["hidden", "visible_kind", "in_base"])
def test_combat_reveal(build, net, local, hidden, reveal_ok, core_ok):
    g = Game(build)
    n = NETS[net]
    if n is not None:
        g.net(n)
    g.dll(g_local=local, g_revealOk=reveal_ok, g_coreOk=core_ok)
    mate = g.veh(5, 5, 2, U_CLOAK_ARTY)                  # the stack's top
    atk = g.veh(5, 5, 2, U_ARTY if hidden == "visible_kind" else U_CLOAK_ARTY)   # the attacker is not the top
    if hidden == "in_base":
        g.base_at(5, 5)
    g.call("CombatReveal", atk, 1)
    is_hidden = hidden == "hidden"
    if not rule(5, local != 0, bool(reveal_ok), n):
        want = (0, 0)
    elif n is None:
        want = (2, 2) if is_hidden else (0, 0)
    else:
        cloak = core_ok and rule(0, False, True, n)
        want = (2, 2 if is_hidden and cloak else 0)       # every machine marks the attacker; the stack with bit 0
    assert (g.vis(atk), g.vis(mate)) == want


def test_combat_reveal_ignores_own_faction_and_bad_ids(build):
    g = Game(build)
    atk = g.veh(5, 5, 1, U_CLOAK_ARTY)
    g.call("CombatReveal", atk, 1)
    g.call("CombatReveal", atk, 8)
    g.call("CombatReveal", atk, -1)
    g.call("CombatReveal", 99, 2)
    g.call("CombatReveal", -1, 2)
    assert g.vis(atk) == 0


# ---- the carrier and the session reset -----------------------------------------------------------------------------

@pytest.mark.parametrize("local", [1, 0])
@pytest.mark.parametrize("groups", list(itertools.product([0, 1], repeat=4)))
def test_upkeep_send_advertises_installed_groups_and_latches(build, groups, local):
    g = Game(build)
    reveal, bomb, duel, ask = groups
    g.dll(g_revealOk=reveal, g_bombardOk=bomb, g_duelOk=duel, g_askOk=ask, g_local=local)
    g.net(dict(server=1))
    g.call("WrapUpkeepSend", 0x4303, 0, 0, 0, 0, 0)
    (msg,) = g.named("message_data")
    mask = msg[5]
    assert msg[6] == 0x4C4D0001
    assert bool(mask & 1 << 5) == bool(reveal), "bit 5 whenever installed (not parent-gated)"
    assert bool(mask & 1 << 6) == bool(bomb and local and reveal), "bit 6 rides the cloak setting and needs the reveal group"
    assert bool(mask & 1 << 7) == bool(bomb) and bool(mask & 1 << 8) == bool(duel)
    assert bool(mask & 1) == bool(local)
    assert g.get("g_hostSent") == mask and g.get("g_hostSentValid") == 1


@pytest.mark.parametrize("thinker_half, bombard, reveal, duel, net_on, sp_on", [
    (1, 1, 0, 1, True, True),     # the pinned Thinker 5.6.2: fixes 2 and 3 installed, the reveal Thinker's own (A1: on)
    (1, 1, 0, 0, False, False),   # under Thinker with the duel group refused: no AI half
    (0, 1, 1, 1, True, True),     # no Thinker: the engine's bombard + reveal groups
    (0, 1, 0, 1, False, False),   # no Thinker, the engine reveal failed its check: off
    (0, 0, 1, 0, False, False),   # no Thinker, no bombard group: off
    (1, 1, 1, 1, True, True),     # NOT a state the DLL can reach (under Thinker the reveal is never set)
    (1, 0, 1, 0, False, False),
])
def test_bit6_follows_the_a1_gate(build, thinker_half, bombard, reveal, duel, net_on, sp_on):
    """Bit 6 (the AI half of the bombard scan: an AI firer's scan skips a stack it has not detected). Without Thinker
    it needs the bombard group and the combat reveal, whose mark puts the defender's seen bit on every machine. Under
    Thinker the reveal is Thinker's own (owner 2026-11-24); the AI half rides the Thinker half and the duel group (the
    A1 gate), in single player and network games alike (A1 ruled on, owner 2026-12-23); without the duel group, off."""
    src = (SRC / "thinkeraivis.cpp").read_text(encoding="utf-8")
    assert "AiVisSetThinkerGroups(false, ok2, ok3, ok4);" in src, "what the Thinker half reports"
    assert src.count("AiVisSetThinkerGroups(") == 7 and src.count("AiVisSetThinkerGroups(false, false, false, false);") == 6
    state = dict(g_revealOk=reveal, g_bombardOk=bombard, g_duelOk=duel, g_askOk=1, g_local=1, g_thinkerHalf=thinker_half)
    # advertised (or not) in the host's broadcast
    g = Game(build)
    g.dll(**state)
    g.net(dict(server=1))
    g.call("WrapUpkeepSend", 0x4303, 0, 0, 0, 0, 0)
    (msg,) = g.named("message_data")
    assert bool(msg[5] & 1 << 6) is net_on
    assert bool(msg[5] & 1 << 7) is bool(bombard) and bool(msg[5] & 1 << 8) is bool(duel)
    assert bool(msg[5] & 1 << 5) is bool(reveal)
    # a client: in force exactly when the host sent bit 6 AND its own groups install it (the network gate)
    for host_bit6 in (0, 1):
        g = Game(build)
        _world(g, "war")
        g.dll(**state)
        g.net(dict(server=0, mask=(0x1E0 if host_bit6 else 0x1A0) | 1))
        g.humans(3)
        actor = g.veh(5, 5, 1, U_ARTY)
        stack = g.veh(7, 5, 2, U_CLOAK_ARTY)
        skipped = g.call("BombardStackCheck", stack, 15, -1, -1, -1, actor) == 0
        assert (g.counts() == {(1, "kBombAiHidden"): 1}) is skipped
        assert skipped is (net_on and bool(host_bit6)), (host_bit6, skipped)
    # in force (or not): single player, an AI firer at a stack of a human it has not detected (the A1 gate)
    g = Game(build)
    _world(g, "war")
    g.dll(**state)
    g.humans(3)
    actor = g.veh(5, 5, 1, U_ARTY)
    stack = g.veh(7, 5, 2, U_CLOAK_ARTY)
    if sp_on:
        assert g.call("BombardStackCheck", stack, 15, -1, -1, -1, actor) == 0
        assert g.counts() == {(1, "kBombAiHidden"): 1}
    else:
        assert g.call("BombardStackCheck", stack, 15, -1, -1, -1, actor) == 7 and g.named("stack_check")
        assert g.counts() == {}

@pytest.mark.parametrize("state, bits", [
    ("pinned", 0x1C0),         # 5.6.2: fixes 2 and 3 installed, fix 1 Thinker's own -> bits 6 (A1 on), 7 and 8
    ("checks_failed", 0x000),  # the pinned build with fixes 2 and 3's checks failed: nothing of 5..8
    ("off_pin", 0x000),        # another Thinker build: the half installs nothing
])
def test_bits_5_to_8_under_thinker_on_or_off_the_pin(build, state, bits):
    """What a host under Thinker advertises of the 1.0.1 rule bits: on the pinned 5.6.2 the Thinker half reports fixes
    2 and 3 installed (bits 7 and 8) and fix 1 Thinker's own (bit 5 never); bit 6 rides the duel group (A1 ruled on)."""
    ok = state == "pinned"
    g = Game(build)
    g.dll(g_revealOk=0, g_bombardOk=int(ok), g_duelOk=int(ok), g_askOk=int(state != "off_pin"), g_local=1,
          g_thinkerHalf=int(state != "off_pin"))
    g.net(dict(server=1))
    g.call("WrapUpkeepSend", 0x4303, 0, 0, 0, 0, 0)
    (msg,) = g.named("message_data")
    assert msg[5] & 0x1E0 == bits, hex(msg[5])


def test_a_host_bit_for_a_group_this_machine_has_not_installed_is_ignored(build):
    """A client under Thinker 5.6.1 whose host sent bits 5..8 all the same (another build: unsupported, but it must
    not half-apply): with no group installed, no rule of them is in force here."""
    g = Game(build)
    _world(g, "war")
    g.dll(g_revealOk=0, g_bombardOk=0, g_duelOk=0, g_askOk=1, g_local=1, g_thinkerHalf=1)
    g.net(dict(server=0, mask=ALL))
    g.humans(3)
    actor = g.veh(5, 5, 1, U_ARTY)
    stack = g.veh(7, 5, 2, U_CLOAK_ARTY)
    assert g.call("BombardStackCheck", stack, 15, -1, -1, -1, actor) == 7 and g.counts() == {}, "the scan rule: off"
    g = Game(build)
    _world(g, "war")
    g.dll(g_revealOk=0, g_bombardOk=0, g_duelOk=0, g_askOk=1, g_local=1, g_thinkerHalf=1)
    g.net(dict(server=0, mask=ALL))
    g.humans(1)
    actor = g.veh(5, 5, 1, U_ARTY, moves=1)
    g.veh(7, 5, 2, U_ARTY)
    g.w32(ATTACK_FLAGS, 0x13)
    assert g.call("WrapBombardDuel", actor, 2, 0, 0, 0) == 1
    ((_, _args, at),) = _fought(g)
    assert at["flags"] == 0x13 and at["in_duel"] == 0 and g.counts() == {}, "the duel rule: off"


def test_bit6_off_the_pin_stands_down_with_the_bombard_group(build):
    """Off the pinned build the Thinker half installs nothing: g_bombardOk and g_thinkerHalf stay false, so bit 6 is
    neither advertised nor in force, whatever the (engine-half) reveal flag says."""
    g = Game(build)
    g.dll(g_revealOk=0, g_bombardOk=0, g_duelOk=0, g_askOk=0, g_local=1, g_thinkerHalf=0)
    g.net(dict(server=1))
    g.call("WrapUpkeepSend", 0x4303, 0, 0, 0, 0, 0)
    (msg,) = g.named("message_data")
    assert not msg[5] & 0x1E0


def test_upkeep_send_on_a_client_passes_through(build):
    g = Game(build)
    g.net(dict(server=0, mask=0x1F))
    g.call("WrapUpkeepSend", 0x4303, 0, 1, 2, 3, 4)
    assert g.named("message_data") == [("message_data", 0x4303, 0, 1, 2, 3, 4)]
    assert g.get("g_hostSentValid") == 0


def test_other_messages_pass_through_on_the_host(build):
    g = Game(build)
    g.net(dict(server=1))
    g.call("WrapUpkeepSend", 0x4304, 0, 1, 2, 3, 4)
    assert g.named("message_data") == [("message_data", 0x4304, 0, 1, 2, 3, 4)]
    assert g.get("g_hostSentValid") == 0


def test_host_rules_follow_the_broadcast_not_the_checkbox(build):
    g = Game(build)
    g.net(dict(server=1))
    g.humans(3)
    actor = g.veh(5, 5, 1, U_ARTY)
    stack = g.veh(7, 5, 2, U_CLOAK_ARTY)
    g.war(1, 2)
    assert g.call("BombardStackCheck", stack, 15, -1, -1, -1, actor) == 7, "before the first broadcast: vanilla"
    g.call("WrapUpkeepSend", 0x4303, 0, 0, 0, 0, 0)
    assert g.call("BombardStackCheck", stack, 15, -1, -1, -1, actor) == 0, "after it: the AI scan skips"
    g.dll(g_local=0)                  # the host turns the cloak setting off mid-turn
    assert g.call("BombardStackCheck", stack, 15, -1, -1, -1, actor) == 0, "still the broadcast mask"
    g.call("WrapUpkeepSend", 0x4303, 0, 0, 0, 0, 0)
    assert g.call("BombardStackCheck", stack, 15, -1, -1, -1, actor) == 7, "the next broadcast switches it off"


# prefs.cpp's PrefWin_build hook passes g_desktopInitRet: 0 on every game start / load (the engine's desktop_init or
# Thinker 5.6's own), and the return address only from the two wrapped desktop_init calls that are not a game start.
# (0x51AD08 was a frame-walk artefact -- it returns from 0x51BBA0, not from desktop_init -- and 0x51BC14, a game load's
# desktop_init return, never reaches the hook under this design: both dropped.)
@pytest.mark.parametrize("ret,resets", [(0, True), (0x51C5D9, False), (0x515441, False)])
def test_game_start_resets_the_masks(build, ret, resets):
    g = Game(build)
    g.net(dict(server=0, mask=ALL, sent=ALL))
    g.call("AiVisOnGameStart", ret)
    assert (g.get("g_netValid") == 0) is resets and (g.get("g_hostSentValid") == 0) is resets
    assert (g.get("g_netMask") == 0) is resets


def test_single_player_forgets_a_network_mask(build):
    g = Game(build)
    g.dll(g_netValid=1, g_netMask=ALL, g_hostSentValid=1, g_hostSent=ALL)
    actor = g.veh(5, 5, 1, U_ARTY)
    stack = g.veh(7, 5, 2, U_ARTY)
    g.war(1, 2)
    g.call("BombardStackCheck", stack, 15, -1, -1, -1, actor)
    assert g.get("g_netValid") == 0 and g.get("g_hostSentValid") == 0 and g.get("g_netMask") == 0


# ---- delta audit 2026-11-15: each of these kills a code mutant the cases above let through ---------------------------

def test_scan_walks_a_deep_stack_to_its_top(build):
    """The deciding unit (at-war artillery) is the top of a four-unit stack passed by its last unit."""
    units = [(2, U_ARTY, False), (3, U_PLAIN, False), (3, U_PLAIN, False), (3, U_PLAIN, False)]
    _scan(build, units, owner=2, passed=3)


def test_scan_hidden_rule_walks_to_the_top(build):
    """A seen top makes the stack visible even when an unseen cloaked unit below it is the one passed."""
    _scan(build, [(2, U_CLOAK_ARTY, True), (2, U_CLOAK_ARTY, False)], owner=-1, passed=1)


def test_scan_native_firer_skips_native_artillery(build):
    _scan(build, [(0, U_ARTY, False)], owner=-1, firer="native")


def test_scan_passes_the_territory_owner(build):
    """BombardStackCheck hands a3 (the territory owner), not a4, to the skip."""
    g = Game(build)
    _world(g, "war")
    actor = g.veh(5, 5, 1, U_ARTY)
    partner = g.veh(7, 5, 5, U_ARTY)          # treaty partner's artillery in its own territory: skipped
    assert g.call("BombardStackCheck", partner, 15, 5, 2, -1, actor) == 0
    assert g.counts() == {(1, "kBombIneligible"): 1}, "the engine's own answer was nonzero: the skip changed it"
    enemy = g.veh(9, 5, 2, U_ARTY)            # at war, owner 2 (a4 names the treaty partner): the engine's answer
    assert g.call("BombardStackCheck", enemy, 15, 2, 5, -1, actor) == 7
    assert g.named("stack_check") == [("stack_check", partner, 15, 5, 2, -1), ("stack_check", enemy, 15, 2, 5, -1)]
    assert g.counts() == {(1, "kBombIneligible"): 1}, "a stack the scan sees is not counted"


def test_the_thinker_half_has_the_scan_stub_and_duel_wrapper_only(build):
    """Under Thinker 5.6.2 fixes 2 and 3 are installed on PR 18's design (owner 2026-12-23): the built DLL holds the
    Thinker-side scan stub, the duel wrapper and the nerve gate; nothing of the 5.6 port (the type-15 stack_check stub,
    the entry record) and no counter-battery refusal (owner 2026-12-05)."""
    g = Game(build)
    for gone in ("BombardStackCheckT", "StubBombardStackCheckT", "WrapDestroySkipT", "g_modStackCheck",
                 "WrapPillageFight"):
        assert gone not in g.tsyms, gone
    for kept in ("WrapArtyFightT", "AskHastyT", "g_tAskResume", "g_tAskCancel", "g_battleFight", "StubBombDefendT",
                 "BombDefendT", "WrapDuelFightT", "StubNerveGateT", "g_thinkerStackFix", "g_thinkerVehSkip",
                 "g_tNerveResume", "g_tNerveJoin"):
        assert kept in g.tsyms, kept

# ---- the per-turn counters count only an answer the filter CHANGED (owner 2026-11-27, option A) ------------------------
# At these sites the filter answers without the original, so the original (a pure read) is asked too and the answer
# counted only when it differs. These cases pin that for each, both ways, against the engine's (fake) answer.

@pytest.mark.parametrize("square", ["foreign_hidden", "pact_partner_arty", "foreign_arty"])
@pytest.mark.parametrize("firer", ["ai", "human"])
def test_scan_skip_the_scan_would_pass_anyway_is_not_counted(build, square, firer):
    """stack_check answers 0 (nothing type 15 counts): the skip changes nothing, so nothing is counted."""
    g = Game(build)
    _world(g, "war")
    if firer == "ai":
        g.humans(3)
    g.stack_ret = 0
    actor = g.veh(5, 5, 1, U_ARTY)
    ids = [g.veh(7, 5, fac, unit, vis=2 if seen else 0) for fac, unit, seen in SQUARES[square]]
    assert g.call("BombardStackCheck", ids[0], 15, -1, -1, -1, actor) == 0
    assert g.named("stack_check") == [("stack_check", ids[0], 15, -1, -1, -1)]
    assert g.counts() == {}


def test_scan_counts_only_a_changed_answer(build):
    g = Game(build)
    _world(g, "war")
    g.humans(3)
    actor = g.veh(5, 5, 1, U_ARTY)
    hidden = g.veh(7, 5, 2, U_CLOAK_ARTY)
    assert g.call("BombardStackCheck", hidden, 15, -1, -1, -1, actor) == 0
    g.stack_ret = 0
    assert g.call("BombardStackCheck", hidden, 15, -1, -1, -1, actor) == 0
    assert g.counts() == {(1, "kBombAiHidden"): 1}, "one changed answer of two"


def _planner(build, *, seen=False, own=False):
    g = Game(build)
    _world(g, "war")
    g.humans(3)                               # faction 1 plans as an AI; 2 is the cloaked unit's owner
    g.dll(g_viewer=1)
    unit = g.veh(7, 5, 1 if own else 2, U_CLOAK_ARTY, vis=2 if seen else 0)
    return g, unit


@pytest.mark.parametrize("ret,counted", [(7, True), (-3, True), (0, False)])
def test_engine_planner_stack_check_counts_only_a_change(build, ret, counted):
    """WrapStackCheck answers 0 for an unseen hidden stack; counted only when stack_check would not have (type 8
    can answer a negative number: still a change)."""
    g, unit = _planner(build)
    g.stack_ret = ret
    assert g.call("WrapStackCheck", unit, 8, -1, -1, -1) == 0
    assert g.named("stack_check") == [("stack_check", unit, 8, -1, -1, -1)]
    assert g.counts() == ({(1, "kEnginePlanner"): 1} if counted else {})


@pytest.mark.parametrize("seen,own", [(True, False), (False, True)])
def test_engine_planner_stack_check_passes_a_visible_stack(build, seen, own):
    g, unit = _planner(build, seen=seen, own=own)
    assert g.call("WrapStackCheck", unit, 1, -1, -1, -1) == 7
    assert g.counts() == {}


def _thinker_planner(build, seen=False):
    g = Game(build)
    _world(g, "war")
    g.humans(3)
    g.w32(g.tsyms["g_stackSearch"], F_T_SEARCH)
    g.w32(g.tsyms["g_allowCombat"], F_T_ALLOW)
    g.veh(7, 5, 2, U_CLOAK_ARTY, vis=2 if seen else 0)
    return g


@pytest.mark.parametrize("ret,counted", [(1, True), (0x7FFFFF01, True), (0x7FFFFF00, False), (0, False)])
def test_thinker_stack_search_counts_only_a_change(build, ret, counted):
    """The filter answers "nothing there"; counted only when stack_search would have found something (a GCC bool:
    only al counts)."""
    g = _thinker_planner(build)
    g.search_ret = ret
    assert g.call("WrapStackSearch", 7, 5, 1, 0, 0, thinker=True) == 0
    assert g.named("stack_search") == [("stack_search", 7, 5, 1, 0, 0)]
    assert g.counts() == ({(1, "kStackSearch"): 1} if counted else {})


@pytest.mark.parametrize("ret,counted", [(0, True), (0x7FFFFF00, True), (0x7FFFFF01, False), (1, False)])
def test_thinker_allow_combat_counts_only_a_change(build, ret, counted):
    g = _thinker_planner(build)
    g.allow_ret = ret
    assert g.call("WrapAllowCombat", 7, 5, 1, 0, thinker=True) == 1
    assert g.named("allow_combat") == [("allow_combat", 7, 5, 1, 0)]
    assert g.counts() == ({(1, "kAllowCombat"): 1} if counted else {})


def test_thinker_planner_passes_a_seen_stack_uncounted(build):
    g = _thinker_planner(build, seen=True)
    assert g.call("WrapStackSearch", 7, 5, 1, 0, 0, thinker=True) == 1
    assert g.call("WrapAllowCombat", 7, 5, 1, 0, thinker=True) == 0
    assert g.counts() == {}


# ---- zone of control: natives keep the engine's answer (owner 2026-11-27) ---------------------------------------------

HOOKS = [(fn, tramp, thinker) for thinker, names in ((False, ("HookZocAny", "HookZocVeh", "HookZocSea")),
                                                   (True, ("HookThinkerZocAny", "HookThinkerZocVeh", "HookThinkerZocSea")))
         for fn, tramp in zip(names, ("g_zocAnyTramp", "g_zocVehTramp", "g_zocSeaTramp"))]


def _zoc(build, tramp, thinker):
    g = Game(build)
    _world(g, "war")
    g.humans(2)                               # faction 2 (the cloaked unit's owner) is human
    for d in range(8):
        g.w32(DIR_DX + 4 * d, TABLE_X[d + 1])
        g.w32(DIR_DY + 4 * d, TABLE_Y[d + 1])
    g.veh(6, 4, 2, U_CLOAK_ARTY)              # (5,5)'s direction-0 neighbour; unseen by everyone
    sq = g.tile(6, 4)
    g.uc.mem_write(sq + 2, bytes([2]))       # owner nibble
    g.w32(sq + M_ITEMS, 2)                    # units on it
    g.w32((g.tsyms if thinker else g.syms)[tramp], F_ZOC)   # the original answers 3 (faction 2's zone)
    return g


@pytest.mark.parametrize("fn,tramp,thinker", HOOKS, ids=[h[0] for h in HOOKS])
def test_zoc_natives_keep_the_engine_answer(build, fn, tramp, thinker):
    g = _zoc(build, tramp, thinker)
    assert g.call(fn, 5, 5, 0, thinker=thinker) == 3, "natives: vanilla (the hidden-unit exemption is not theirs)"
    assert g.named("zoc") == [("zoc", 5, 5, 0)]
    assert g.counts() == {}


@pytest.mark.parametrize("fn,tramp,thinker", HOOKS, ids=[h[0] for h in HOOKS])
def test_zoc_an_ai_faction_is_exempted_and_counted(build, fn, tramp, thinker):
    g = _zoc(build, tramp, thinker)
    assert g.call(fn, 5, 5, 1, thinker=thinker) == 0, "an unseen human cloaked unit exerts none on faction 1"
    assert g.counts() == {(1, "kZoc"): 1}


# ---- every other family counts only the answer it changed (audit 2026-11-27, round 2: executed, not source shape) -----

def _filtered(build, *, seen=False, own=False, at=(7, 5), unit=U_CLOAK_ARTY, owner=2):
    """Faction 1 an AI with the filter on; one unit of `owner` (2, a human) on `at`, hidden unless `seen` / `own`."""
    g = Game(build)
    _world(g, "war")
    g.humans(owner if owner > 0 else 7)
    u = g.veh(*at, 1 if own else owner, unit, vis=2 if seen else 0)
    return g, u


NEG = 0xFFFFFFFF


@pytest.mark.parametrize("fn", ["WrapVehAt", "WrapVehWho", "WrapAnythingAt"])
@pytest.mark.parametrize("case", ["hidden", "seen", "own", "plain_unit", "empty"])
def test_engine_planner_tile_primitives_count_only_a_change(build, fn, case):
    g = Game(build)
    _world(g, "war")
    g.humans(2)
    g.dll(g_viewer=1)
    if case != "empty":
        g.veh(7, 5, 1 if case == "own" else 2, U_PLAIN if case == "plain_unit" else U_CLOAK_ARTY,
              vis=2 if case == "seen" else 0)
    r = g.call(fn, 7, 5)
    if case == "hidden":
        assert r == NEG and g.counts() == {(1, "kEnginePlanner"): 1}
    else:
        original = -1 if case == "empty" else (0 if fn == "WrapVehAt" else (1 if case == "own" else 2))
        assert r == original & NEG and g.counts() == {}, "the engine's answer, uncounted"


def test_engine_planner_counts_nothing_outside_a_plan(build):
    g, _u = _filtered(build)
    g.dll(g_viewer=-1)
    assert g.call("WrapVehAt", 7, 5) == 0 and g.counts() == {}


@pytest.mark.parametrize("ret,seen,want,counted", [(1, False, 0, True), (0x7FFFFF01, False, 0, True),
                                                    (0, False, 0, False), (0x7FFFFF00, False, 0, False),
                                                    (1, True, 1, False)])
def test_thinker_non_ally_in_tile_counts_only_a_change(build, ret, seen, want, counted):
    g, _u = _filtered(build, seen=seen)
    g.w32(g.tsyms["g_nonAlly"], F_T_NONALLY)
    g.nonally_ret = ret
    assert g.call("WrapNonAllyInTile", 7, 5, 1, thinker=True) == want
    assert g.counts() == ({(1, "kNonAlly"): 1} if counted else {})


@pytest.mark.parametrize("ret,seen,aligned,want,counted", [(1, False, True, 0, True), (0, False, True, 0, False),
                                                            (1, True, True, 1, False), (1, False, False, 1, False)])
def test_thinker_at_war_unit_counts_only_a_change(build, ret, seen, aligned, want, counted):
    g, u = _filtered(build, seen=seen)
    g.w32(g.tsyms["g_atWar"], F_T_ATWAR)
    g.diplo_ret = ret
    assert g.call("AtWarUnit", 1, 2, VEHS + u * VEH_SIZE + (0 if aligned else 2), thinker=True) == want
    assert g.counts() == ({(1, "kAtWar"): 1} if counted else {})


@pytest.mark.parametrize("ret,seen,want,counted", [(0, False, 1, True), (1, False, 1, False), (0, True, 0, False)])
def test_thinker_airdrop_pact_counts_only_a_change(build, ret, seen, want, counted):
    g, u = _filtered(build, seen=seen)
    g.w32(g.tsyms["g_hasPact"], F_T_HASPACT)
    g.diplo_ret = ret
    assert g.call("HasPactUnitIdx", 1, 2, u, thinker=True) == want
    assert g.counts() == ({(1, "kAirdropPact"): 1} if counted else {})


def _dirs(g):
    for d in range(8):
        g.w32(DIR_DX + 4 * d, TABLE_X[d + 1])
        g.w32(DIR_DY + 4 * d, TABLE_Y[d + 1])


@pytest.mark.parametrize("case", ["hidden", "seen", "human_mover", "filter_off"])
def test_bump_counts_a_discovery_only(build, case):
    g, u = _filtered(build, seen=case == "seen", at=(6, 4))
    _dirs(g)
    g.w32(g.tile(6, 4) + M_ITEMS, 2)
    g.w32(g.syms["g_orderVehTramp"], F_ORDER_TRAMP)
    if case == "filter_off":
        g.dll(g_local=0)
    mover = g.veh(5, 5, 3 if case == "human_mover" else 1, U_PLAIN)
    if case == "human_mover":
        g.humans(2, 3)
    r = g.call("HookOrderVeh", mover, 0, 0)
    if case == "hidden":
        assert r == 0 and g.named("spot_stack") == [("spot_stack", u, 1)] and not g.named("order_veh")
        assert g.counts() == {(1, "kBump"): 1}
    else:
        assert r == 1 and g.named("order_veh") and not g.named("spot_stack")
        assert g.counts() == {}


@pytest.mark.parametrize("case,faction,want", [("ai_hidden", 1, 1), ("ai_seen", 1, 0), ("ai_filter_off", 1, 0),
                                               ("human_filter_off", 3, 1), ("natives", 0, 0), ("own_tile", 2, 0)])
def test_path_counts_each_tile_it_opened(build, case, faction, want):
    g, _u = _filtered(build, seen=case == "ai_seen")
    g.uc.mem_write(g.tile(7, 5) + 2, bytes([2]))
    if case.endswith("filter_off"):
        g.dll(g_local=0)
    if faction == 3:
        g.humans(2, 3)
    assert g.call("PathTileHidden", g.tile(7, 5), faction) == want
    assert g.counts() == ({(faction, "kPath"): 1} if want else {})


@pytest.mark.parametrize("flags,counted", [(3, True), (2, True), (1, False)])
def test_airdrop_diversion_counts_the_executing_call_only(build, flags, counted):
    """A network game checks with flags 1 and then executes with 2: one drop, one count."""
    g, _u = _filtered(build)
    g.uc.mem_write(g.syms["g_airdropOk"], b"\x01")
    g.dll(g_airdropOn=1, g_airdropNext=F_AIRDROP_NEXT)
    g.w32(CURPLAYER, 3)                       # not the acting player's machine: no popup in this fake
    _dirs(g)
    drop = g.veh(5, 5, 1, U_PLAIN)
    assert g.call("WrapActionAirdrop", drop, 7, 5, flags) == 1
    assert [c[4] for c in g.named("airdrop")] == [flags & ~3, flags], "the silent probe, then the real call"
    assert g.counts() == ({(1, "kAirdropDivert"): 1} if counted else {})


def test_airdrop_onto_a_seen_stack_is_not_counted(build):
    g, _u = _filtered(build, seen=True)
    g.uc.mem_write(g.syms["g_airdropOk"], b"\x01")
    g.dll(g_airdropOn=1, g_airdropNext=F_AIRDROP_NEXT)
    drop = g.veh(5, 5, 1, U_PLAIN)
    assert g.call("WrapActionAirdrop", drop, 7, 5, 3) == 1
    assert g.named("airdrop") == [("airdrop", drop, 7, 5, 3)] and g.counts() == {}


# ---- zone of control: the human-mover rule, the refused move's reveal, the route-finder (owner 2026-12-06) -----------
# The MOVER rule: an unseen hidden-kind unit of ANY owner, off a base tile, exerts no zone of control on a HUMAN mover
# (always on; host bit 9 in a network game; in force only once the zoc_* group is installed). The OWNER rule (the AI
# checkbox) is the 2026-10-30 one above. The reveal after a refused move skips a stack only when EVERY unit is exempt
# under the rules in force; the route-finder's zoc_path follows the owner rule for an AI's routes.

NB = (6, 4)                                   # (5,5)'s direction-0 neighbour


def _mover(build, *, mover_human=True, owner=2, owner_human=False, units=(U_CLOAK_ARTY,), seen=False, base=False,
           checkbox=0, zoc_ok=1, net=None, diplo=None, zoc_path_ok=1, cargo=False):
    g = Game(build)
    _world(g, "war")
    if diplo is not None:
        g.diplo(1, owner, diplo)
        g.diplo(owner, 1, diplo)
    g.humans(*([1] if mover_human else []) + ([owner] if owner_human else []))
    for d in range(8):
        g.w32(DIR_DX + 4 * d, TABLE_X[d + 1])
        g.w32(DIR_DY + 4 * d, TABLE_Y[d + 1])
    g.veh_at_pick = "first"                   # the engine's veh_at answers the stack's top
    for u in units:
        g.veh(*NB, owner, u, vis=2 if seen else 0)
    if cargo:                                 # an ordinary unit aboard the first (cloaked) unit: ORDER_SENTRY_BOARD
        c = g.veh(*NB, owner, U_PLAIN, vis=2 if seen else 0)
        g.vset(c, V_ORDER, "<b", 1)
        g.vset(c, V_WAYPOINT, "<h", len(g.vehs) - 1 - len(units))
    sq = g.tile(*NB)
    g.uc.mem_write(sq + 2, bytes([owner]))
    g.w32(sq + M_ITEMS, 3 if base else 2)
    g.dll(g_local=checkbox, g_zocOk=zoc_ok, g_zocRevealNext=F_SPOT_LOC, g_zocPathOk=zoc_path_ok,
          g_rollRevealNext=F_SPOT_LOC)
    g.w32(g.syms["g_zocPathTramp"], F_ZOC_PATH)
    for tramp in ("g_zocAnyTramp", "g_zocVehTramp", "g_zocSeaTramp"):
        g.w32(g.syms[tramp], F_ZOC)
        g.w32(g.tsyms[tramp], F_ZOC)
    g.w32(g.tsyms["g_spotLocNext"], F_SPOT_LOC)
    if net is not None:
        g.net(net)
    return g


MOVER_CASES = {   # name: (_mover kwargs, the hooks' answer: 0 = no zone of control, 3 = the original's)
    "human_vs_ai_cloak": (dict(), 0),
    "human_vs_ai_cloak_checkbox_on": (dict(checkbox=1), 0),
    "human_vs_seen_cloak": (dict(seen=True), 3),
    "human_vs_plain_unit": (dict(units=(U_PLAIN,)), 3),
    "human_vs_mixed_stack": (dict(units=(U_CLOAK_ARTY, U_PLAIN)), 3),
    "human_vs_cloak_in_base": (dict(base=True), 3),
    "human_vs_native_cloak": (dict(owner=0), 0),
    "human_not_installed": (dict(zoc_ok=0), 3),
    "ai_vs_ai_cloak": (dict(mover_human=False, checkbox=1), 3),
    "ai_vs_human_cloak_checkbox_on": (dict(mover_human=False, owner_human=True, checkbox=1), 0),
    "ai_vs_human_cloak_checkbox_off": (dict(mover_human=False, owner_human=True), 3),
}


@pytest.mark.parametrize("fn,tramp,thinker", HOOKS, ids=[h[0] for h in HOOKS])
@pytest.mark.parametrize("case", list(MOVER_CASES))
def test_zoc_mover_rule(build, fn, tramp, thinker, case):
    kw, want = MOVER_CASES[case]
    g = _mover(build, **kw)
    assert g.call(fn, 5, 5, 1, thinker=thinker) == want
    assert g.named("zoc") == [("zoc", 5, 5, 1)], "the original answers first"
    assert g.counts() == ({(1, "kZoc"): 1} if want == 0 else {})


def test_zoc_mover_rule_never_for_native_movers(build):
    g = _mover(build, owner=2)
    g.humans(0, 1)
    assert g.call("HookZocAny", 5, 5, 0) == 3


@pytest.mark.parametrize("net,want", [
    (dict(server=False, mask=0x2), 3),               # a 1.0.x host: bit 1 only -> the old rule
    (dict(server=False, mask=0x2 | 0x200), 0),       # a host with bit 9
    (dict(server=False, mask=None), 3),              # nothing received yet
    (dict(server=True, sent=0x200), 0),              # the host itself: what it last broadcast
    (dict(server=True, sent=None), 3),               # a host before its first broadcast
    (dict(server=False, mask=0x200, net_ok=False), 3),   # no carrier
])
def test_zoc_mover_rule_follows_host_bit_9(build, net, want):
    """zoc_any tests only the owner nibble, so in a network game the rule changes a move's legality: every machine
    follows the host's bit 9 (a NEW bit: a 1.0.x host sends bit 1 and runs the old rule)."""
    g = _mover(build, net=net)
    assert g.call("HookZocAny", 5, 5, 1) == want


def test_local_net_mask_advertises_bit_9_only_when_installed(build):
    for zoc_ok in (0, 1):
        g = _mover(build, zoc_ok=zoc_ok)
        g.net(dict(server=True, sent=0))
        g.call("WrapUpkeepSend", 0x4303, 0, 1, 1, 0, 0)
        sent = [c for c in g.named("message_data") if c[1] == 0x4303]
        assert sent and bool(sent[-1][5] & 0x200) == bool(zoc_ok), sent


REVEAL_CASES = {   # name: (_mover kwargs, revealed?)
    "lone_unseen_cloak": (dict(), False),
    "seen_cloak": (dict(seen=True), True),
    "plain_unit": (dict(units=(U_PLAIN,)), True),
    "cloak_over_plain": (dict(units=(U_CLOAK_ARTY, U_PLAIN)), True),
    "plain_over_cloak": (dict(units=(U_PLAIN, U_CLOAK_ARTY)), True),
    "two_cloaks": (dict(units=(U_CLOAK_ARTY, U_CLOAK_ARTY)), False),
    "base_garrison": (dict(base=True), True),
    "native_cloak": (dict(owner=0), False),
    "not_installed": (dict(zoc_ok=0), True),
    "not_installed_owner_rule": (dict(zoc_ok=0, owner_human=True, checkbox=1), False),
}


@pytest.mark.parametrize("fn,thinker", [("WrapZocRevealSpot", False), ("WrapThinkerZocReveal", True)])
@pytest.mark.parametrize("case", list(REVEAL_CASES))
def test_refused_move_reveal(build, fn, thinker, case):
    kw, revealed = REVEAL_CASES[case]
    g = _mover(build, **kw)
    g.call(fn, *NB, 1, thinker=thinker)
    assert g.named("spot_loc") == ([("spot_loc", *NB, 1)] if revealed else [])


ROUTE_CASES = {   # name: (_mover kwargs, zoc_path's answer)
    "ai_route_human_cloak": (dict(mover_human=False, owner_human=True, checkbox=1, diplo=TREATY), 0),
    "ai_route_checkbox_off": (dict(mover_human=False, owner_human=True, checkbox=0, diplo=TREATY), 3),
    "ai_route_ai_cloak": (dict(mover_human=False, checkbox=1, diplo=TREATY), 3),
    "ai_route_seen": (dict(mover_human=False, owner_human=True, checkbox=1, seen=True, diplo=TREATY), 3),
    "ai_route_mixed": (dict(mover_human=False, owner_human=True, checkbox=1, units=(U_CLOAK_ARTY, U_PLAIN), diplo=TREATY), 3),
    "ai_route_base": (dict(mover_human=False, owner_human=True, checkbox=1, base=True, diplo=TREATY), 3),
    "human_route": (dict(checkbox=1, diplo=TREATY), 3),
}


@pytest.mark.parametrize("case", list(ROUTE_CASES))
def test_route_finder_zoc_path(build, case):
    kw, want = ROUTE_CASES[case]
    g = _mover(build, **kw)
    assert g.call("HookZocPath", 5, 5, 1, stdcall=True) == want
    assert g.named("zoc_path") == [("zoc_path", 5, 5, 1)], "the original answers first"
    assert g.counts() == ({(1, "kPath"): 1} if want == 0 else {})


def test_route_finder_keeps_the_engines_vendetta_rule(build):
    """zoc_path never counts a neighbour at pact OR vendetta with the pathing faction: the port repeats that."""
    g = _mover(build, mover_human=False, owner_human=True, checkbox=1, units=(U_PLAIN,), diplo=TREATY)
    assert g.call("HookZocPath", 5, 5, 1, stdcall=True) == 3
    g = _mover(build, mover_human=False, owner_human=True, checkbox=1, units=(U_PLAIN,), diplo=WAR)
    assert g.call("HookZocPath", 5, 5, 1, stdcall=True) == 0



TARGET_CASES = {   # name: (offset, battle_fight's table flag, (dx, dy) from the firer, or None = unknown)
    "radius1": (2, 1, (2, 0)),
    "radius2": (21, 1, (4, 0)),
    "radius3": (40, 1, (-5, -1)),                # beyond the old 25-entry table: sea artillery at Thinker's range 3-4
    "radius4": (60, 1, (5, 3)),
    "last_entry": (288, 1, (-1, -15)),
    "wraps_east": (57, 1, (8, 0)),                 # x wraps on a round map, as battle_fight's own wrap does
    "past_the_table": (289, 1, None),
    "negative": (-1, 1, None),
    "base_offset": (3, 0, (0, 2)),                 # table flag 0: BaseOffset, as battle_fight reads it
    "past_base_offset": (9, 0, None),
}


@pytest.mark.parametrize("fn,thinker", [("WrapArtyFight", False), ("WrapArtyFightT", True)])
@pytest.mark.parametrize("case", list(TARGET_CASES))
def test_long_range_fire_records_its_target_square(build, fn, thinker, case):
    """The marked fight's target square (the #134 rule re-reads it at ask time) is the square the fight itself attacks:
    the firer's square plus the offset's entry in the engine's own tables (TableOffset when the table flag is set, else
    BaseOffset), as battle_fight computes it -- any range, not only the first 25 entries -- and the previous target is
    put back after the fight."""
    off, table, want = TARGET_CASES[case]
    t = ENGINE_TABLES
    if want is not None:                               # the cases' offsets are the tables' own entries
        xs, ys = (t["TableOffsetX"], t["TableOffsetY"]) if table else (t["BaseOffsetX"], t["BaseOffsetY"])
        assert want == (xs[off], ys[off]), case
        want = ((14 + want[0]) % MAP_W, 10 + want[1])
    g = Game(build)
    atk = g.veh(14, 10, 1, U_ARTY)
    g.dll(g_askTx=11, g_askTy=12)
    seen = {}
    from unicorn import UC_HOOK_CODE              # read the target as the fight starts (before the fake answers)

    def grab(uc, addr, size, data):
        seen["t"] = tuple(v - (1 << 32) if v >= 1 << 31 else v for v in (g.get("g_askTx"), g.get("g_askTy")))
    g.uc.hook_add(UC_HOOK_CODE, grab, begin=F_FIGHT, end=F_FIGHT)
    g.call(fn, atk, off, table, 0, 0, thinker=thinker)
    assert seen["t"] == (want if want is not None else (-1, -1))
    assert (g.get("g_askTx"), g.get("g_askTy")) == (11, 12)


def test_a_range_four_shot_still_asks(build):
    """R2 (owner 2026-12-06): Thinker 5.6.1's sea artillery fires at range 3-4 (long_range_artillery=2); the question is
    asked there exactly as at range 1-2 when every term holds."""
    g = Game(build)
    _world(g, "war")
    g.humans(1)
    atk = g.veh(10, 10, 1, U_ARTY)
    tx, ty = 10 + ENGINE_TABLES["TableOffsetX"][60], 10 + ENGINE_TABLES["TableOffsetY"][60]
    g.veh(tx, ty, 2, U_ARTY, vis=1 << 1)
    g.explore(tx, ty, 1)
    g.fight_asks = (3, U_ARTY)
    g.speed = 1                                      # one move point left: below the road rate
    g.w32(ATTACK_FLAGS, 3)                           # single player: the interactive pass
    g.call("WrapArtyFight", atk, 60, 1, 0, 0)
    assert g.named("popp") and g.named("ask_returned") == [("ask_returned", 0)]


# ---- R1: the route-finder hook rides its own host bit 10, nested under the checkbox (owner 2026-12-06) -------------
@pytest.mark.parametrize("net,want", [
    (dict(server=False, mask=0x1), 3),               # a 1.0.x host: bit 0 without the hook -> vanilla everywhere
    (dict(server=False, mask=0x1 | 0x400), 0),       # checkbox on and the hook installed on the host
    (dict(server=False, mask=0x400), 3),             # bit 10 never stands without the checkbox (bit 0)
    (dict(server=True, sent=0x1 | 0x400), 0),        # the host itself: what it last broadcast
    (dict(server=True, sent=0x1), 3),
])
def test_route_finder_follows_host_bit_10(build, net, want):
    g = _mover(build, mover_human=False, owner_human=True, checkbox=1, diplo=TREATY, net=net)
    assert g.call("HookZocPath", 5, 5, 1, stdcall=True) == want


@pytest.mark.parametrize("checkbox,installed", list(itertools.product((0, 1), (0, 1))))
def test_route_finder_single_player_needs_checkbox_and_install(build, checkbox, installed):
    g = _mover(build, mover_human=False, owner_human=True, checkbox=checkbox, diplo=TREATY, zoc_path_ok=installed)
    assert g.call("HookZocPath", 5, 5, 1, stdcall=True) == (0 if checkbox and installed else 3)


@pytest.mark.parametrize("checkbox,installed", list(itertools.product((0, 1), (0, 1))))
def test_local_net_mask_advertises_bit_10_with_checkbox_and_install(build, checkbox, installed):
    g = _mover(build, checkbox=checkbox, zoc_path_ok=installed)
    g.net(dict(server=True, sent=0))
    g.call("WrapUpkeepSend", 0x4303, 0, 1, 1, 0, 0)
    sent = [c for c in g.named("message_data") if c[1] == 0x4303]
    assert sent and bool(sent[-1][5] & 0x400) == bool(checkbox and installed), sent


# ---- R3: the failed partial-move roll's reveal around the target (owner 2026-12-06) ---------------------------------
ROLL_CASES = {   # name: (_mover kwargs, revealed?)
    "lone_unseen_cloak": (dict(), False),
    "two_cloaks": (dict(units=(U_CLOAK_ARTY, U_CLOAK_ARTY)), False),
    "native_cloak": (dict(owner=0), False),
    "human_owned_cloak": (dict(owner_human=True), False),
    "seen_cloak": (dict(seen=True), True),
    "plain_unit": (dict(units=(U_PLAIN,)), True),          # ordinary units are still revealed
    "cloak_over_plain": (dict(units=(U_CLOAK_ARTY, U_PLAIN)), True),
    "plain_over_cloak": (dict(units=(U_PLAIN, U_CLOAK_ARTY)), True),
    "base_garrison": (dict(base=True), True),
    "ai_mover": (dict(mover_human=False, checkbox=1), True),   # only a human's machine runs this branch
    "zoc_group_off": (dict(zoc_ok=0), False),             # independent of the zone-of-control group
    "network_old_host": (dict(net=dict(server=False, mask=0x2)), False),   # local to the mover's machine: no bit
}


@pytest.mark.parametrize("fn,thinker", [("WrapRollRevealSpot", False), ("WrapThinkerRollReveal", True)])
@pytest.mark.parametrize("case", list(ROLL_CASES))
def test_failed_move_reveal(build, fn, thinker, case):
    """A skipped stack's SQUARE is still explored as spot_loc explores it (owner 2026-12-07, A): its explored bit and
    synch_bit; only the stack half (spot_stack, sight bits) is left out."""
    kw, revealed = ROLL_CASES[case]
    g = _mover(build, **kw)
    sq = g.tile(*NB)
    g.call(fn, *NB, 1, thinker=thinker)
    assert g.named("spot_loc") == ([("spot_loc", *NB, 1)] if revealed else [])
    if not revealed:
        assert g.named("synch_bit") == [("synch_bit", *NB, 1)] and g.r8(sq + 4) & (1 << 1)
        assert not any(g.vis(i) & (1 << 1) for i in range(len(g.vehs))), "no unit spotted"


@pytest.mark.parametrize("explored,local,omniscient,revealed,mark", [
    (False, True, False, False, True),             # the local player's first sight of the square: newly seen
    (True, True, False, False, False),
    (False, False, False, False, False),           # another faction's (never the case here, but spot_loc's test)
    (False, True, True, False, False),
    (False, True, False, True, False),             # PFLAG_MAP_REVEALED
])
def test_failed_move_skip_marks_the_square_as_spot_loc_does(build, explored, local, omniscient, revealed, mark):
    g = _mover(build)
    sq = g.tile(*NB)
    if explored:
        g.explore(*NB, 1)
    g.w32(CURPLAYER, 1 if local else 3)
    if omniscient:
        g.w32(0x9A64C0, 0x80)
    if revealed:
        g.w32(FACTIONS + 1 * FACTION_SIZE, 0x200)
    g.w32(sq + 0xC, 0x5)
    g.w32(GAME_DRAW_STATE, 0x10)
    g.call("WrapRollRevealSpot", *NB, 1)
    assert not g.named("spot_loc") and g.r8(sq + 4) & 2
    assert g.r32(sq + 0xC) == (0x400005 if mark else 0x5)
    assert g.r32(GAME_DRAW_STATE) == (0x11 if mark else 0x10)


def test_failed_move_reveal_of_an_empty_square_passes_through(build):
    g = _mover(build)
    g.call("WrapRollRevealSpot", 9, 9, 1)
    assert g.named("spot_loc") == [("spot_loc", 9, 9, 1)]


# ---- R4: the ZOCMSG tutorial pointer (quick_zoc, owner 2026-12-06) --------------------------------------------------
# The port is checked against the ENGINE'S OWN quick_zoc, run from the pristine exe's bytes: with no exempt stack the
# two answer alike on every configuration; with exempt stacks the port answers what the original answers once those
# stacks are taken off the map.
OUT = STRS + 0x200

def _quick_zoc_game(build, bak_bytes, conf):
    pefile = pytest.importorskip("pefile")
    img = bytes(pefile.PE(data=bak_bytes).get_memory_mapped_image())
    g = Game(build)
    _world(g, "war")
    g.humans(1)
    g.uc.mem_write(QUICK_ZOC, img[QUICK_ZOC - 0x400000:QUICK_ZOC_END - 0x400000])
    g.real.append((QUICK_ZOC, QUICK_ZOC_END))
    g.veh_at_pick = "first"
    g.dll(g_zocOk=1, g_local=0)
    g.w32(g.syms["g_quickZocTramp"], QUICK_ZOC)
    for owner, pact in conf["diplo"].items():
        g.diplo(1, owner, PACT if pact else WAR)
    for (x, y), b in conf["terrain"].items():
        g.uc.mem_write(g.tile(x, y), bytes([b]))
    for (x, y), (owner, units) in conf["stacks"].items():
        for unit, seen in units:
            g.veh(x, y, owner, unit, vis=2 if seen else 0)
        sq = g.tile(x, y)
        g.uc.mem_write(sq + 2, bytes([owner]))
        g.w32(sq + M_ITEMS, 2)
    return g


def _quick_zoc_run(g, fn, x, y, ox, oy):
    g.w32(OUT, 0)
    g.w32(OUT + 4, 0)
    g.call(fn, x, y, 1, ox, oy, OUT, OUT + 4)
    return g.r32(OUT), g.r32(OUT + 4)


def _quick_zoc_conf(rnd, exempt):
    x, y = rnd.choice([(0, 4), (MAP_W - 1, 6), (6, 0), (5, 5), (7, 7), (8, MAP_H - 1)])
    nbrs = [((x + ENGINE_TABLES["BaseOffsetX"][d]) % MAP_W, y + ENGINE_TABLES["BaseOffsetY"][d]) for d in range(8)]
    stacks, terrain = {}, {}
    if rnd.random() < 0.3:
        terrain[(x, y)] = 0x20                       # the mover stands at sea
    for n in nbrs:
        if not 0 <= n[1] < MAP_H:
            continue
        if rnd.random() < 0.25:
            terrain[n] = 0x20
        if rnd.random() < 0.6:
            owner = rnd.choice([0, 1, 2, 3, 4, 5])
            hidden = exempt and owner != 1 and rnd.random() < 0.5
            units = [(U_CLOAK_ARTY, False)] * rnd.choice([1, 2]) if hidden else \
                [(rnd.choice([U_PLAIN, U_ARTY, U_CLOAK_ARTY]), rnd.random() < 0.5)]
            stacks[n] = (owner, units)
    diplo = {o: rnd.random() < 0.3 for o in range(0, 8) if o != 1}
    ox, oy = rnd.randrange(MAP_W), rnd.randrange(MAP_H)
    return dict(x=x, y=y, ox=ox, oy=oy, stacks=stacks, terrain=terrain, diplo=diplo)


def _exempt(stack):
    owner, units = stack
    return all(u == U_CLOAK_ARTY and not seen for u, seen in units)


@pytest.mark.parametrize("seed", range(24))
def test_quick_zoc_port_matches_the_engine(build, bak_bytes, seed):
    import random
    conf = _quick_zoc_conf(random.Random(seed), exempt=False)
    conf["stacks"] = {k: v for k, v in conf["stacks"].items() if not _exempt(v)}
    g = _quick_zoc_game(build, bak_bytes, conf)
    want = _quick_zoc_run(g, QUICK_ZOC, conf["x"], conf["y"], conf["ox"], conf["oy"])
    got = _quick_zoc_run(g, "HookQuickZoc", conf["x"], conf["y"], conf["ox"], conf["oy"])
    assert got == want, conf


@pytest.mark.parametrize("seed", range(24))
def test_quick_zoc_skips_stacks_exempt_for_the_mover(build, bak_bytes, seed):
    import random
    conf = _quick_zoc_conf(random.Random(1000 + seed), exempt=True)
    g = _quick_zoc_game(build, bak_bytes, conf)
    got = _quick_zoc_run(g, "HookQuickZoc", conf["x"], conf["y"], conf["ox"], conf["oy"])
    model = dict(conf, stacks={k: v for k, v in conf["stacks"].items() if not _exempt(v)})
    m = _quick_zoc_game(build, bak_bytes, model)
    want = _quick_zoc_run(m, QUICK_ZOC, conf["x"], conf["y"], conf["ox"], conf["oy"])
    assert got == want, conf


def test_quick_zoc_without_the_rule_is_the_engines(build, bak_bytes):
    """No rule in force (the zone-of-control group not installed): the engine's own answer, exempt stacks included."""
    conf = dict(x=5, y=5, ox=3, oy=5, terrain={}, diplo={2: False}, stacks={(6, 4): (2, [(U_CLOAK_ARTY, False)])})
    g = _quick_zoc_game(build, bak_bytes, conf)
    g.dll(g_zocOk=0)
    assert _quick_zoc_run(g, "HookQuickZoc", 5, 5, 3, 5) == (6, 4)
    g.dll(g_zocOk=1)
    assert _quick_zoc_run(g, "HookQuickZoc", 5, 5, 3, 5) == (0, 0), "the only blocker is exempt: no pointer"


# ---- L1: a drop onto an unseen stack that no neighbour can divert (owner 2026-12-06) --------------------------------
def _l1(build, *, flags=3, empty=1, base=False, near=True, cloaked=True, mp=None, curplayer=1, free=False, nbr=1):
    g = Game(build)
    _world(g, "war")
    g.humans(1)
    g.uc.mem_write(g.syms["g_airdropOk"], b"\x01")
    g.dll(g_airdropOn=1, g_airdropNext=F_AIRDROP_NEXT, g_airdropFileOk=1)
    _dirs(g)
    for d in range(8):                                 # every neighbour of the target is sea: nowhere to divert
        g.uc.mem_write(g.tile(7 + TABLE_X[d + 1], 5 + TABLE_Y[d + 1]), b"\x20")
    if free:                                           # ... but the first direction (8, 4): land, empty
        g.uc.mem_write(g.tile(8, 4), b"\x60")
    u = g.veh(7, 5, 2, U_CLOAK_ARTY if cloaked else U_PLAIN)
    g.w32(g.tile(7, 5) + M_ITEMS, 3 if base else 2)
    drop = g.veh(5, 5, 1, U_PLAIN) if near else g.veh(17, 19, 1, U_PLAIN)   # 12 squares off: past range 10
    g.w32(ATTACK_FLAGS, 0x55)
    g.w32(CURPLAYER, curplayer)

    def answer(game, veh, x, y, fl):                  # the engine: a target's units bit refuses (DROPUNIT)
        if game.r32(game.tile(x, y) + M_ITEMS) & 2:
            return 0
        return empty if (x, y) == (7, 5) else nbr
    g.drop_fn = answer
    if mp is not None:
        g.net(mp)
    return g, u, drop


def test_l1_single_player_spends_the_drop_and_reveals(build):
    g, u, drop = _l1(build)
    assert g.call("WrapActionAirdrop", drop, 7, 5, 3) == 1
    assert g.named("airdrop") == [("airdrop", drop, 7, 5, 0)], "one silent check of the target, judged empty"
    assert g.named("airdrop_units_bit") == [("airdrop_units_bit", 7, 5, 0)], "the units bit hidden for that check"
    assert g.r32(g.tile(7, 5) + M_ITEMS) == 2, "and put back"
    assert g.vfield(drop, V_STATE) & 0x20, "VSTATE_MADE_AIRDROP"
    assert g.named("spot_stack") == [("spot_stack", u, 1)]
    assert [c[2] for c in g.named("popp")] == ["DROPABORTED"]
    assert g.r32(ATTACK_FLAGS) == 3


def test_l1_fog_wording(build):
    g, u, drop = _l1(build, cloaked=False)
    assert g.call("WrapActionAirdrop", drop, 7, 5, 3) == 1
    assert [c[2] for c in g.named("popp")] == ["DROPABORTEDFOG"]


def test_l1_single_player_target_refused_for_its_own_reason(build):
    """Air defence over the target / a non-combat unit's zone of control there: the empty target's own refusal, named
    by the port and shown with the units bit back -- never by re-running the engine with the bit hidden."""
    g, u, drop = _l1(build, empty=0)
    g.zoc_move_ret = 1
    assert g.call("WrapActionAirdrop", drop, 7, 5, 3) == 0
    assert g.named("airdrop") == [("airdrop", drop, 7, 5, 0)]
    assert [c[3] for c in g.named("airdrop_units_bit")] == [0]
    assert g.r32(g.tile(7, 5) + M_ITEMS) == 2
    assert [c[2] for c in g.named("netmsg")] == ["NONCOMDROP"]
    assert not g.vfield(drop, V_STATE) & 0x20 and not g.named("spot_stack") and not g.named("popp")


@pytest.mark.parametrize("flags,curplayer", [(1, 1), (2, 1), (2, 3)])
def test_l1_network_check_and_execute(build, flags, curplayer):
    """The check pass answers 1 (the order is sent); every peer's execute spends the drop and reveals the stack; the
    popup only on the acting player's machine."""
    g, u, drop = _l1(build, mp=dict(server=False, mask=0x810), curplayer=curplayer)
    assert g.call("WrapActionAirdrop", drop, 7, 5, flags) == 1
    assert g.named("airdrop") == [("airdrop", drop, 7, 5, 0)]
    assert bool(g.vfield(drop, V_STATE) & 0x20) == bool(flags & 2)
    assert g.named("spot_stack") == ([("spot_stack", u, 1)] if flags & 2 else [])
    assert [c[2] for c in g.named("popp")] == (["DROPABORTED"] if flags & 2 and curplayer == 1 else [])
    assert g.r32(ATTACK_FLAGS) == flags


def test_l1_network_target_refused_for_its_own_reason_is_shown(build):
    """Never a silent 0 (owner 2026-12-07): the network check pass shows the empty square's refusal too."""
    g, u, drop = _l1(build, empty=0, mp=dict(server=False, mask=0x810))
    g.zoc_move_ret = 1
    assert g.call("WrapActionAirdrop", drop, 7, 5, 1) == 0
    assert g.named("airdrop") == [("airdrop", drop, 7, 5, 0)] and [c[2] for c in g.named("netmsg")] == ["NONCOMDROP"]
    assert g.r32(ATTACK_FLAGS) == 1


def test_l1_base_target_is_the_engines(build):
    g, u, drop = _l1(build, base=True)
    g.call("WrapActionAirdrop", drop, 7, 5, 3)
    assert g.named("airdrop")[-1] == ("airdrop", drop, 7, 5, 3)
    assert g.named("airdrop_units_bit")[-1][3] == 2, "the engine sees the occupant"
    assert not g.vfield(drop, V_STATE) & 0x20


def test_l1_out_of_range_is_the_engines(build):
    g, u, drop = _l1(build, near=False)
    g.call("WrapActionAirdrop", drop, 7, 5, 3)
    assert g.named("airdrop") == [("airdrop", drop, 7, 5, 3)]


# ---- F (owner 2026-12-07): the move rules use LV's one hidden-stack definition -- a hidden carrier's cargo is hidden --
@pytest.mark.parametrize("fn,tramp,thinker", HOOKS, ids=[h[0] for h in HOOKS])
@pytest.mark.parametrize("seen,want", [(False, 0), (True, 3)])
def test_zoc_mover_rule_counts_a_hidden_carriers_cargo_as_hidden(build, fn, tramp, thinker, seen, want):
    g = _mover(build, cargo=True, seen=seen)
    assert g.call(fn, 5, 5, 1, thinker=thinker) == want


@pytest.mark.parametrize("net,want", [
    (None, 0),                                         # single player, the group installed
    (dict(server=False, mask=0x1), 3),                 # a 1.0.x host (bit 0, no bit 9): its owner rule counted the cargo
    (dict(server=False, mask=0x1 | 0x200), 0),         # a host with bit 9: LV's stack definition everywhere
])
def test_owner_rule_stack_definition_rides_bit_9(build, net, want):
    g = _mover(build, mover_human=False, owner_human=True, checkbox=1, cargo=True, net=net)
    assert g.call("HookZocAny", 5, 5, 1) == want


def test_cargo_without_a_hidden_carrier_still_exerts(build):
    g = _mover(build, units=(U_PLAIN,), cargo=True)     # the "carrier" is an ordinary unit
    assert g.call("HookZocAny", 5, 5, 1) == 3


@pytest.mark.parametrize("fn,thinker,kind", [("WrapZocRevealSpot", False, "refused"),
                                             ("WrapThinkerZocReveal", True, "refused"),
                                             ("WrapRollRevealSpot", False, "roll"),
                                             ("WrapThinkerRollReveal", True, "roll")])
def test_move_reveals_skip_a_hidden_carriers_cargo(build, fn, thinker, kind):
    g = _mover(build, cargo=True)
    g.call(fn, *NB, 1, thinker=thinker)
    assert not g.named("spot_loc")


def test_route_finder_counts_a_hidden_carriers_cargo_as_hidden(build):
    g = _mover(build, mover_human=False, owner_human=True, checkbox=1, diplo=TREATY, cargo=True)
    assert g.call("HookZocPath", 5, 5, 1, stdcall=True) == 0


# ---- L1 round 3 (owner 2026-12-07): human droppers only; the empty square's refusal named and shown with the units --
# ---- bit back; never a silent 0; a real spend; the square redrawn ---------------------------------------------------
def _combat(g, unit, offense):
    g.uc.mem_write(UNITS + unit * UNIT_SIZE + UNIT_WEAPON, bytes([unit]))
    g.uc.mem_write(WEAPONS + unit * 0x10 + 8, bytes([offense]))


def _base(g, at, owner, bid=3, aerospace=False, name=b"Gaia's Landing"):
    b = BASES + bid * BASE_SIZE
    g.uc.mem_write(b + 4, bytes([owner]))
    g.uc.mem_write(b + B_NAME, name + b"\0")
    if at is None:                                     # a base off the target's neighbourhood: its record only
        return
    assert (at[0] + at[1]) % 2 == 0, f"{at} is not a map square (x + y odd)"
    assert 0 <= at[0] < MAP_W and 0 <= at[1] < MAP_H, f"{at} is off the map"
    g.bases[at] = bid
    sq = g.tile(*at)
    g.w32(sq + M_ITEMS, g.r32(sq + M_ITEMS) | 1)
    g.uc.mem_write(sq + 2, bytes([owner]))
    if aerospace:
        g.uc.mem_write(b + B_FACS + 29 // 8, bytes([1 << (29 % 8)]))


def _l1r3(build, *, combat=False, zoc=0, mp=None, flags=3, ai=False, empty=0, free=False):
    g, u, drop = _l1(build, empty=empty, mp=mp, free=free)
    g.w32(SECRET_PROJECTS + SP_CLOUDBASE * 4, 0xFFFFFFFF)
    g.stack_ret = 0
    _combat(g, U_PLAIN, 3 if combat else 0)
    g.zoc_move_ret = zoc
    g.watch = (7, 5)
    if ai:
        g.humans(2)
    return g, u, drop


@pytest.mark.parametrize("mp,flags", [(None, 3), (dict(server=False, mask=0x810), 1)])
def test_l1r3_noncombat_zone_of_control_shows_noncomdrop(build, mp, flags):
    """Single player and a network check pass alike: the engine's NONCOMDROP ticker line and picture, on the acting
    player's machine, with the units bit back; nothing spent; one silent check of the target, no other engine call."""
    g, u, drop = _l1r3(build, zoc=1, mp=mp)
    assert g.call("WrapActionAirdrop", drop, 7, 5, flags) == 0
    assert g.named("airdrop") == [("airdrop", drop, 7, 5, 0)]
    assert [c[2] for c in g.named("netmsg")] == ["NONCOMDROP"] and g.named("netmsg_pcx") == [("netmsg_pcx", "airdp_sm.pcx")]
    assert [c[3] for c in g.named("netmsg")] == [-5000]
    assert g.ui_bits == [2], "the units bit is back before the ticker"
    assert g.named("zoc_move") == [("zoc_move", 7, 5, 1)]
    assert not g.vfield(drop, V_STATE) & 0x20 and not g.named("spot_stack") and g.r32(ATTACK_FLAGS) == flags


def test_l1r3_combat_unit_is_never_noncomdrop(build):
    g, u, drop = _l1r3(build, combat=True, zoc=1)
    _base(g, (8, 6), 2, aerospace=True)
    g.call("WrapActionAirdrop", drop, 7, 5, 3)
    assert not g.named("zoc_move") and [c[2] for c in g.named("netmsg")] == ["AIRDEFENSES"]


@pytest.mark.parametrize("how", ["aerospace", "cloudbase", "air_superiority"])
def test_l1r3_air_defences_name_the_base(build, how):
    g, u, drop = _l1r3(build, combat=True)
    _base(g, (9, 5), 2, aerospace=how == "aerospace")
    if how == "cloudbase":
        g.w32(SECRET_PROJECTS + SP_CLOUDBASE * 4, 3)   # the project stands in a base of faction 2 (here the same base)
    if how == "air_superiority":
        g.stack_ret = 1
    assert g.call("WrapActionAirdrop", drop, 7, 5, 3) == 0
    assert g.named("says") == [("says", 0, "Gaia's Landing")]
    assert [c[2] for c in g.named("netmsg")] == ["AIRDEFENSES"] and g.named("netmsg_pcx") == [("netmsg_pcx", "air_sm.pcx")]
    assert g.ui_bits == [2, 2]
    if how == "air_superiority":
        assert [c[1:4] for c in g.named("stack_check")] == [(-1, 2, 4)]


@pytest.mark.parametrize("case", ["not_at_vendetta", "out_of_radius_2", "own_base", "no_defence"])
def test_l1r3_bases_that_do_not_defend(build, case):
    """No refusal for the empty square: the drop is spent and the stack revealed (never a silent 0). Out of radius 2:
    table entry 29, (+5, -1), a square of the next ring (entries 25..48, starting at entry 25, (+1, -5)), so past the
    engine's 25 entries."""
    g, u, drop = _l1r3(build, combat=True)
    tx, ty = ENGINE_TABLES["TableOffsetX"], ENGINE_TABLES["TableOffsetY"]
    at = (7 + tx[29], 5 + ty[29]) if case == "out_of_radius_2" else (8, 6)
    _base(g, at, 1 if case == "own_base" else 2, aerospace=case != "no_defence")
    if case == "not_at_vendetta":
        g.diplo(1, 2, TREATY)
    assert g.call("WrapActionAirdrop", drop, 7, 5, 3) == 1
    assert not g.named("netmsg") and g.vfield(drop, V_STATE) & 0x20 and g.named("spot_stack")


@pytest.mark.parametrize("thinker,refused", [(False, False), (True, True)])
def test_l1r3_natives_bases_count_under_thinker_only(build, thinker, refused):
    """The engine's loop counts factions 1..7; Thinker 5.6.1 counts natives' (0) bases too."""
    g, u, drop = _l1r3(build, combat=True)
    _base(g, (8, 6), 0, aerospace=True)
    g.diplo(1, 0, VENDETTA)
    g.uc.mem_write(g.thinker_state, b"\x01\x01" if thinker else b"\x01\x00")
    assert g.call("WrapActionAirdrop", drop, 7, 5, 3) == (0 if refused else 1)


@pytest.mark.parametrize("flags,curplayer,shown", [(1, 1, True), (3, 1, True), (3, 2, False), (2, 1, False)])
def test_l1r3_refusal_only_on_the_acting_machines_interactive_pass(build, flags, curplayer, shown):
    g, u, drop = _l1r3(build, zoc=1, mp=dict(server=False, mask=0x810) if flags != 3 else None)
    g.w32(CURPLAYER, curplayer)
    assert g.call("WrapActionAirdrop", drop, 7, 5, flags) == 0
    assert bool(g.named("netmsg")) == shown


def test_l1r3_spend_matches_a_real_drop(build):
    """VSTATE_MADE_AIRDROP; a non-combat unit's turn ends (veh_skip); the stack is revealed and its square redrawn; the
    popup with the units bit in place."""
    g, u, drop = _l1(build)
    _combat(g, U_PLAIN, 0)
    g.watch = (7, 5)
    assert g.call("WrapActionAirdrop", drop, 7, 5, 3) == 1
    assert g.vfield(drop, V_STATE) & 0x20 and g.named("veh_skip") == [("veh_skip", drop)]
    assert g.named("spot_stack") == [("spot_stack", u, 1)] and g.named("draw_tile") == [("draw_tile", 7, 5, 2)]
    assert g.ui_bits == [2]


def test_l1r3_combat_unit_is_not_skipped(build):
    g, u, drop = _l1(build)
    _combat(g, U_PLAIN, 3)
    assert g.call("WrapActionAirdrop", drop, 7, 5, 3) == 1
    assert g.vfield(drop, V_STATE) & 0x20 and not g.named("veh_skip")


@pytest.mark.parametrize("flags", [1, 2, 3])
def test_l1r3_ai_dropper_is_the_engines_as_before(build, flags):
    """An AI's drop onto a cloaked stack nobody can divert goes to the engine with its own flags, as before L1."""
    g, u, drop = _l1r3(build, ai=True)
    g.call("WrapActionAirdrop", drop, 7, 5, flags)
    assert g.named("airdrop") == [("airdrop", drop, 7, 5, flags)]
    assert g.named("airdrop_units_bit")[-1][3] == 2 and not g.vfield(drop, V_STATE) & 0x20
    assert not g.named("spot_stack") and not g.named("netmsg")


def test_l1r3_no_ui_while_the_bit_is_hidden(build):
    """Every UI call on every L1 path sees the target's units bit set (a modal pumps the network and redraws)."""
    for kw, setup in ((dict(zoc=1), None), (dict(combat=True), "airdef"), (dict(combat=True), None)):
        g, u, drop = _l1r3(build, **kw)
        if setup == "airdef":
            _base(g, (8, 6), 2, aerospace=True)
        g.call("WrapActionAirdrop", drop, 7, 5, 3)
        assert g.ui_bits and all(b == 2 for b in g.ui_bits), (kw, setup, g.ui_bits)



# ---- round 4 (owner 2026-12-11) ----------------------------------------------------------------------------------------
# A1: L1 rides host bit 11, nested under bit 4. A 1.0.x host sends bit 4 alone: every machine runs the 1.0.x diversion
# (divert, else the engine's own answer with the real flags).
@pytest.mark.parametrize("net,on", [
    (dict(server=False, mask=0x10), False),            # a 1.0.x host: bit 4 alone
    (dict(server=False, mask=0x810), True),            # a host on this release
    (dict(server=False, mask=0x800), False),           # a host with bit 4 off: no diversion, no L1
    (dict(server=False, mask=None), False),            # nothing received yet
    (dict(server=True, sent=0x810), True),             # the host itself: what it last broadcast
    (dict(server=True, sent=0x10), False),
    (dict(server=True, sent=None), False),             # a host before its first broadcast
])
@pytest.mark.parametrize("refused", [False, True])
def test_l1_rides_host_bit_11(build, net, on, refused):
    g, u, drop = _l1r3(build, zoc=1 if refused else 0, empty=0 if refused else 1, mp=net)
    r = g.call("WrapActionAirdrop", drop, 7, 5, 1)
    if on:
        assert g.named("airdrop") == [("airdrop", drop, 7, 5, 0)], "the silent check only"
        assert r == (0 if refused else 1)
        assert [c[2] for c in g.named("netmsg")] == (["NONCOMDROP"] if refused else [])
    else:
        assert g.named("airdrop") == [("airdrop", drop, 7, 5, 1)], "the engine with the real flags, as in 1.0.x"
        assert g.named("airdrop_units_bit") == [("airdrop_units_bit", 7, 5, 2)] and r == 0
        assert not g.named("netmsg") and not g.named("zoc_move")
    assert g.r32(ATTACK_FLAGS) == 1 if on else True


@pytest.mark.parametrize("on,ok", [(0, 0), (0, 1), (1, 0), (1, 1)])
def test_local_net_mask_advertises_bit_11_with_bit_4(build, on, ok):
    g, u, drop = _l1(build)
    g.uc.mem_write(g.syms["g_airdropOk"], bytes([ok]))
    g.dll(g_airdropOn=on)
    g.net(dict(server=True, sent=0))
    g.call("WrapUpkeepSend", 0x4303, 0, 1, 1, 0, 0)
    sent = [c for c in g.named("message_data") if c[1] == 0x4303]
    assert sent and bool(sent[-1][5] & 0x800) == bool(sent[-1][5] & 0x10) == bool(on and ok), sent


# A2: bit 10 only together with bit 9; single player pairs them the same way.
def test_bit_10_needs_bit_9(build):
    g = _mover(build, checkbox=1, zoc_ok=0)
    g.net(dict(server=True, sent=0))
    g.call("WrapUpkeepSend", 0x4303, 0, 1, 1, 0, 0)
    sent = [c for c in g.named("message_data") if c[1] == 0x4303]
    assert sent and not sent[-1][5] & 0x600, sent
    g = _mover(build, mover_human=False, owner_human=True, checkbox=1, diplo=TREATY, zoc_ok=0)
    assert g.call("HookZocPath", 5, 5, 1, stdcall=True) == 3, "single player: no route rule without the move rule"


# The pre-existing case (owner 2026-12-11): the silent check runs BEFORE any diversion; a target an empty square would
# refuse gets that refusal and is not diverted. The diversion order itself is unchanged.
@pytest.mark.parametrize("why", ["noncomdrop", "airdefenses"])
def test_l1_refusal_comes_before_diverting(build, why):
    g, u, drop = _l1r3(build, combat=why == "airdefenses", zoc=1 if why == "noncomdrop" else 0, free=True)
    if why == "airdefenses":
        _base(g, (6, 6), 2, aerospace=True)
    assert g.call("WrapActionAirdrop", drop, 7, 5, 3) == 0
    assert g.named("airdrop") == [("airdrop", drop, 7, 5, 0)], "no neighbour is probed"
    assert [c[2] for c in g.named("netmsg")] == [why.upper()] and g.ui_bits and set(g.ui_bits) == {2}
    assert not g.named("popp") and not g.named("spot_stack") and not g.vfield(drop, V_STATE) & 0x20
    assert g.r32(ATTACK_FLAGS) == 3


def test_l1_accepted_target_still_diverts(build):
    g, u, drop = _l1r3(build, empty=1, free=True)
    assert g.call("WrapActionAirdrop", drop, 7, 5, 3) == 1
    assert [c[1:] for c in g.named("airdrop")] == [(drop, 7, 5, 0), (drop, 8, 4, 0), (drop, 8, 4, 3)]
    assert [c[2] for c in g.named("popp")] == ["DROPDIVERTED"] and not g.named("netmsg")


@pytest.mark.parametrize("who", ["ai", "old_host"])
def test_refused_target_diverts_as_in_1_0_x_for_an_ai_or_under_an_old_host(build, who):
    g, u, drop = _l1r3(build, zoc=1, free=True, ai=who == "ai", mp=dict(server=False, mask=0x10) if who == "old_host" else None)
    g.w32(CURPLAYER, 3)
    assert g.call("WrapActionAirdrop", drop, 7, 5, 1) == 1
    assert [c[1:] for c in g.named("airdrop")] == [(drop, 8, 4, 0), (drop, 8, 4, 1)] and not g.named("netmsg")


# The refusal cases the round-3 review found untested
def test_noncomdrop_wins_over_air_defences(build):
    g, u, drop = _l1r3(build, zoc=1)
    _base(g, (8, 6), 2, aerospace=True)
    g.stack_ret = 1
    assert g.call("WrapActionAirdrop", drop, 7, 5, 3) == 0
    assert [c[2] for c in g.named("netmsg")] == ["NONCOMDROP"] and not g.named("says") and not g.named("stack_check")


@pytest.mark.parametrize("holder,refused", [(2, True), (3, False)])
def test_cloudbase_held_in_another_base(build, holder, refused):
    """The Cloudbase Academy in ANOTHER base: it defends every base of its holder's faction (Bases[proj].faction)."""
    g, u, drop = _l1r3(build, combat=True)
    _base(g, (8, 6), 2, bid=3)                          # no Aerospace Complex of its own
    _base(g, None, holder, bid=4, name=b"Far Away")
    g.w32(SECRET_PROJECTS + SP_CLOUDBASE * 4, 4)
    assert g.call("WrapActionAirdrop", drop, 7, 5, 3) == (0 if refused else 1)
    assert g.named("says") == ([("says", 0, "Gaia's Landing")] if refused else [])


def test_two_defending_bases_name_the_first_in_table_order(build):
    tx, ty = ENGINE_TABLES["TableOffsetX"], ENGINE_TABLES["TableOffsetY"]
    first, later = (7 + tx[2], 5 + ty[2]), (7 + tx[5], 5 + ty[5])
    g, u, drop = _l1r3(build, combat=True)
    _base(g, later, 2, bid=3, aerospace=True, name=b"Later")
    _base(g, first, 3, bid=4, aerospace=True, name=b"First")
    g.diplo(1, 3, VENDETTA)
    assert g.call("WrapActionAirdrop", drop, 7, 5, 3) == 0
    assert g.named("says") == [("says", 0, "First")]


@pytest.mark.parametrize("why,pcx", [("NONCOMDROP", "al_drop_sm.pcx"), ("AIRDEFENSES", "alair_sm.pcx")])
def test_alien_pictures(build, why, pcx):
    g, u, drop = _l1r3(build, combat=why == "AIRDEFENSES", zoc=1)
    _base(g, (8, 6), 2, aerospace=True)
    g.uc.mem_write(MFACTIONS + 1 * MFACTION_SIZE, b"\x80")
    assert g.call("WrapActionAirdrop", drop, 7, 5, 3) == 0
    assert [c[2] for c in g.named("netmsg")] == [why] and g.named("netmsg_pcx") == [("netmsg_pcx", pcx)]


def test_an_accepted_target_never_consults_the_port(build):
    """The engine's yes wins: the port is asked only after the engine refused the empty target."""
    g, u, drop = _l1r3(build, zoc=1, empty=1)
    _base(g, (8, 6), 2, aerospace=True)
    assert g.call("WrapActionAirdrop", drop, 7, 5, 3) == 1
    assert not g.named("zoc_move") and not g.named("netmsg") and g.vfield(drop, V_STATE) & 0x20


# The statistics nit: one refused drop, one zone-of-control count (the port's second question is not counted)
def test_the_ports_zone_of_control_question_is_not_counted_again(build):
    g, u, drop = _l1r3(build, zoc=1)
    g.call("WrapActionAirdrop", drop, 7, 5, 3)
    assert g.named("zoc_move_mute") == [("zoc_move_mute", 1)] and g.get("g_zocStatMute") == 0
    for mute, counted in ((1, False), (0, True)):
        m = _mover(build)
        m.dll(g_zocStatMute=mute)
        assert m.call("HookZocAny", 5, 5, 1) == 0
        assert m.counts() == ({(1, "kZoc"): 1} if counted else {})


# F: cargo with no board order aboard a hidden carrier at sea (RidesHiddenTransport's second branch, through ZocStackAt's
# ocean and carrier arguments), and a veh_at that does not answer the stack's top
U_CARRY = 0x28


def _cargo_at_sea(build, *, ocean=True, carry=True, pick="first", **kw):
    g = _mover(build, units=(U_CLOAK_ARTY, U_PLAIN), **kw)    # a cloaked unit and a land unit with no board order
    g.uc.mem_write(UNITS + U_CLOAK_ARTY * UNIT_SIZE + U_CARRY, bytes([2 if carry else 0]))
    if ocean:
        for at in (NB, (5, 5)):
            g.uc.mem_write(g.tile(*at), b"\x20")
    g.veh_at_pick = pick
    return g


@pytest.mark.parametrize("fn,tramp,thinker", HOOKS, ids=[h[0] for h in HOOKS])
@pytest.mark.parametrize("ocean,carry,pick,want", [
    (True, True, "first", 0), (True, True, "last", 0),           # the cargo rides hidden: no zone of control
    (True, False, "first", 3),                                   # the cloaked unit carries nothing
    (False, True, "first", 3),                                   # on land a unit with no board order is not cargo
])
def test_cargo_at_sea_without_a_board_order(build, fn, tramp, thinker, ocean, carry, pick, want):
    g = _cargo_at_sea(build, ocean=ocean, carry=carry, pick=pick)
    assert g.call(fn, 5, 5, 1, thinker=thinker) == want


@pytest.mark.parametrize("fn,thinker", [("WrapZocRevealSpot", False), ("WrapThinkerZocReveal", True),
                                        ("WrapRollRevealSpot", False), ("WrapThinkerRollReveal", True)])
@pytest.mark.parametrize("carry", [True, False])
def test_reveals_skip_cargo_at_sea_without_a_board_order(build, fn, thinker, carry):
    g = _cargo_at_sea(build, carry=carry, pick="last")
    g.call(fn, *NB, 1, thinker=thinker)
    assert bool(g.named("spot_loc")) == (not carry)


def test_route_finder_cargo_at_sea_without_a_board_order(build):
    g = _cargo_at_sea(build, mover_human=False, owner_human=True, checkbox=1, diplo=TREATY, pick="last")
    assert g.call("HookZocPath", 5, 5, 1, stdcall=True) == 0


# B against the ENGINE'S OWN action_airdrop (owner 2026-12-11), run from the pristine exe's bytes with its facility-bit
# helper; every other callee is the harness's fake. (Thinker 5.6.1 replaces action_airdrop with its own code, which this
# harness cannot run: its source is pinned by test_zoc_hidden_rule.py::test_thinker_561_action_airdrop_check_pass_is_silent.)
def _real_airdrop(g, img):
    for lo, hi in ((AIRDROP, AIRDROP_END), (FAC_BIT, FAC_BIT_END)):
        g.uc.mem_write(lo, img[lo - 0x400000:hi - 0x400000])
        g.real.append((lo, hi))
    g.uc.mem_write(AIRDROP_STRS, img[AIRDROP_STRS - 0x400000:AIRDROP_STRS_END - 0x400000])   # its labels and pictures
    g.dll(g_airdropNext=AIRDROP)
    g.uc.mem_write(ENGINE_VEHS, bytes(g.uc.mem_read(VEHS, len(g.vehs) * VEH_SIZE)))


@pytest.fixture(scope="module")
def exe_image(bak_bytes):
    pefile = pytest.importorskip("pefile")
    return bytes(pefile.PE(data=bak_bytes).get_memory_mapped_image())


def _airdrop_conf(rnd):
    near = [(7 + dx, 5 + dy) for dx in range(-3, 4) for dy in range(-3, 4)          # real squares only: x + y even
            if (dx + dy) % 2 == 0 and (7 + dx, 5 + dy) not in ((7, 5), (5, 5))]
    bases = []
    for bid in range(3, 3 + rnd.choice([0, 1, 1, 2, 3])):
        at = rnd.choice([a for a in near if a not in [b[0] for b in bases]])
        bases.append((at, rnd.choice([0, 1, 2, 3]), bid, rnd.random() < 0.4, f"Base{bid}".encode()))
    far_owner = rnd.choice([0, 2, 3])
    return dict(combat=rnd.random() < 0.5, zoc=int(rnd.random() < 0.3), air=int(rnd.random() < 0.25),
                alien=rnd.random() < 0.3, bases=bases, far_owner=far_owner,
                cloudbase=rnd.choice([-1, -1, 9] + [b[2] for b in bases]),
                diplo={o: rnd.choice([VENDETTA, VENDETTA, TREATY]) for o in (0, 2, 3)})


def _airdrop_game(build, img, conf, *, hidden, mp=None):
    g, u, drop = _l1r3(build, combat=conf["combat"], zoc=conf["zoc"], mp=mp)
    g.stack_ret = conf["air"]
    for o, v in conf["diplo"].items():
        g.diplo(1, o, v)
    for at, owner, bid, aero, name in conf["bases"]:
        _base(g, at, owner, bid=bid, aerospace=aero, name=name)
    _base(g, None, conf["far_owner"], bid=9, name=b"Far Away")
    g.w32(SECRET_PROJECTS + SP_CLOUDBASE * 4, conf["cloudbase"])
    if conf["alien"]:
        g.uc.mem_write(MFACTIONS + 1 * MFACTION_SIZE, b"\x80")
    if not hidden:                                     # the truly empty target the refusal must match
        g.w32(g.tile(7, 5) + M_ITEMS, 0)
    _real_airdrop(g, img)
    return g, u, drop


def _shown(g):
    return [c[2] for c in g.named("netmsg")], g.named("netmsg_pcx"), g.named("says")


@pytest.mark.parametrize("seed", range(40))
def test_refusal_port_matches_the_engines_own_action_airdrop(build, exe_image, seed):
    """The engine's own action_airdrop on a truly EMPTY target (interactive check pass) against LV's wrapper on the same
    target holding an unseen cloaked unit: the same refusal -- label, picture, base named -- or, where the engine takes
    the drop, a spent drop; and every UI call made with the target's units bit set."""
    import random
    conf = _airdrop_conf(random.Random(seed))
    ref, _u, rdrop = _airdrop_game(build, exe_image, conf, hidden=False)
    want = ref.call(AIRDROP, rdrop, 7, 5, 1)
    g, u, drop = _airdrop_game(build, exe_image, conf, hidden=True)
    got = g.call("WrapActionAirdrop", drop, 7, 5, 3)
    assert got == want, conf
    assert _shown(g) == _shown(ref), conf
    assert bool(g.vfield(drop, V_STATE) & 0x20) == bool(want), conf
    assert g.ui_bits and set(g.ui_bits) == {2}, (conf, g.ui_bits)
    assert g.r32(g.tile(7, 5) + M_ITEMS) == 2 and g.r32(ATTACK_FLAGS) == 3


@pytest.mark.parametrize("case", ["noncomdrop", "airdefenses", "spent"])
@pytest.mark.parametrize("mp,flags", [(None, 3), (dict(server=False, mask=0x810), 1), (dict(server=False, mask=0x810), 2)])
def test_no_ui_while_the_bit_is_hidden_with_the_engines_own_action_airdrop(build, exe_image, case, mp, flags):
    """Every L1 path, single player and both network passes, with the engine's own action_airdrop as the silent check:
    every UI call (popp, NetMsg_pop, parse_says, parse_num) sees the target's units bit set."""
    conf = dict(combat=case != "noncomdrop", zoc=int(case == "noncomdrop"), air=0, alien=False, far_owner=3,
                cloudbase=-1, diplo={0: TREATY, 2: VENDETTA, 3: TREATY},
                bases=[((8, 6), 2, 3, True, b"Aero")] if case == "airdefenses" else [])
    g, u, drop = _airdrop_game(build, exe_image, conf, hidden=True, mp=mp)
    r = g.call("WrapActionAirdrop", drop, 7, 5, flags)
    assert r == (1 if case == "spent" else 0)
    shown = (case != "spent" and flags & 1) or (case == "spent" and flags & 2)
    assert bool(g.ui_bits) == bool(shown) and set(g.ui_bits) <= {2}, g.ui_bits
    assert g.r32(g.tile(7, 5) + M_ITEMS) == 2 and g.r32(ATTACK_FLAGS) == flags



# ---- round 5 (owner 2026-12-11) ----------------------------------------------------------------------------------------
# The network fix: a host follows the mask it LAST BROADCAST for bit 4 as for bit 11. Its checkbox changing mid-turn
# changes nothing on any machine until the next upkeep carries it to every peer at once.
def _drop_outcome(g, drop, flags=1):
    """One interactive pass on this machine (a network check pass by default; single player passes 3): the L1 refusal
    (bits 4 and 11), the 1.0.x diversion to the free neighbour (bit 4 alone), or the engine with the real flags (bit 4
    off)."""
    g.calls.clear()
    r = g.call("WrapActionAirdrop", drop, 7, 5, flags)
    a = [c[1:] for c in g.named("airdrop")]
    if a == [(drop, 7, 5, 0)] and [c[2] for c in g.named("netmsg")] == ["NONCOMDROP"] and r == 0:
        return "l1"
    if a == [(drop, 8, 4, 0), (drop, 8, 4, flags)] and r == 1 and not g.named("netmsg"):
        return "divert"
    if a == [(drop, 7, 5, flags)] and r == 0 and not g.named("netmsg"):
        return "engine"
    return a, r


def _upkeep(g):
    g.calls.clear()
    g.call("WrapUpkeepSend", 0x4303, 0, 1, 1, 0, 0)
    sent = [c for c in g.named("message_data") if c[1] == 0x4303]
    assert sent and g.get("g_hostSent") == sent[-1][5] & 0xFFFFFFFF
    return sent[-1][5] & 0x810


@pytest.mark.parametrize("first", ["on", "off"])
def test_host_checkbox_mid_turn_waits_for_the_next_upkeep(build, first):
    g, u, drop = _l1r3(build, zoc=1, free=True, mp=dict(server=True, sent=None))
    on = first == "on"
    g.dll(g_airdropOn=int(on))
    assert _drop_outcome(g, drop) == "engine", "before its first broadcast the host runs what its clients run: nothing"
    assert _upkeep(g) == (0x810 if on else 0)
    assert _drop_outcome(g, drop) == ("l1" if on else "engine")
    g.dll(g_airdropOn=int(not on))                     # the host flips the box mid-turn
    assert _drop_outcome(g, drop) == ("l1" if on else "engine"), "bits 4 and 11 still follow the broadcast"
    assert g.get("g_hostSent") & 0x810 == (0x810 if on else 0)
    assert _upkeep(g) == (0 if on else 0x810)          # the next upkeep carries it to every peer
    assert _drop_outcome(g, drop) == ("engine" if on else "l1")


def test_host_bit_4_alone_follows_its_broadcast(build):
    """The 1.0.x diversion itself (bit 4 without bit 11, as a host's last broadcast) holds through a mid-turn untick."""
    g, u, drop = _l1r3(build, zoc=1, free=True, mp=dict(server=True, sent=0x10))
    assert _drop_outcome(g, drop) == "divert"
    g.dll(g_airdropOn=0)
    assert _drop_outcome(g, drop) == "divert"
    g.dll(g_airdropOn=1)
    g.net(dict(server=True, sent=0))
    assert _drop_outcome(g, drop) == "engine", "a broadcast with bit 4 off: no diversion even with the box ticked"


def test_single_player_follows_the_live_checkbox(build):
    """Single player: no broadcast to follow; every drop reads the live checkbox (the Preferences row acts at once)."""
    g, u, drop = _l1r3(build, zoc=1, free=True)
    for on, want in ((1, "l1"), (0, "engine"), (1, "l1")):
        g.dll(g_airdropOn=on)
        assert _drop_outcome(g, drop, flags=3) == want, on


# The refusal branches the random configurations never reached, against the ENGINE'S OWN action_airdrop (the pristine
# exe's bytes). Each case names the branch edges it must take inside the engine, so a configuration that stops reaching
# its branch fails instead of passing on the wrong path.
# What a case tests: LV's port (EmptyDropRefusal) is consulted only after the engine's silent check REFUSED the empty
# target. A case whose answer is 1 (the engine takes the drop) never runs the port: it is a PIN OF THE ENGINE'S BEHAVIOUR
# (named engine_pin_*), not a test of the port. The port is tested where the answer is 0 (it must name the engine's own
# refusal and base) and by the fake-engine cases, where the port alone decides.
_E_AERO_NOT = 0x4CC89D        # the base has no Aerospace Complex: on to the Cloudbase Academy
_E_CLOUD_JNE = 0x4CC8C1       # jne: the Cloudbase stands in a base of this base's faction
_E_AIR_CHECK = 0x4CC8C7       # the air-superiority stack check
_E_AIR_JNE = 0x4CC8E7         # jne: an air-superiority unit guards the base
_E_NEXT = 0x4CC8ED            # this base does not defend: the next table entry
_E_REFUSE = 0x4CC97C          # AIRDEFENSES
_EDGE_ADDRS = (_E_AERO_NOT, _E_CLOUD_JNE, _E_AIR_CHECK, _E_AIR_JNE, _E_NEXT, _E_REFUSE)


def _engine_edges(g, img):
    """The consecutive pairs of the instructions above as the engine executes them."""
    from unicorn import UC_HOOK_CODE
    assert img[_E_CLOUD_JNE - 0x400000:_E_CLOUD_JNE - 0x400000 + 2] == b"\x0f\x85", "jne at the Cloudbase test"
    assert img[_E_AIR_JNE - 0x400000:_E_AIR_JNE - 0x400000 + 2] == b"\x0f\x85", "jne at the air-superiority test"
    seen = []
    g.uc.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: seen.append(a) if a in _EDGE_ADDRS else None,
                  begin=min(_EDGE_ADDRS), end=max(_EDGE_ADDRS))
    return seen


def _directed(build, img, conf, edges=()):
    """The engine on a truly empty target, then LV's wrapper on the same target holding an unseen cloaked unit: the same
    answer, label, picture and base named; the engine (in both runs) takes every named edge."""
    ref, _u, rdrop = _airdrop_game(build, img, conf, hidden=False)
    rseen = _engine_edges(ref, img)
    want = ref.call(AIRDROP, rdrop, 7, 5, 1)
    g, u, drop = _airdrop_game(build, img, conf, hidden=True)
    seen = _engine_edges(g, img)
    got = g.call("WrapActionAirdrop", drop, 7, 5, 3)
    assert got == want, conf
    assert _shown(g) == _shown(ref), conf
    assert bool(g.vfield(drop, V_STATE) & 0x20) == bool(want), conf
    assert g.ui_bits and set(g.ui_bits) == {2}, (conf, g.ui_bits)
    assert g.r32(g.tile(7, 5) + M_ITEMS) == 2 and g.r32(ATTACK_FLAGS) == 3
    for s in (rseen, seen):
        pairs = set(zip(s, s[1:]))
        for e in edges:
            assert e in pairs, (e, s)
    return want, _shown(g)


def _conf(**kw):
    c = dict(combat=True, zoc=0, air=0, alien=False, far_owner=3, cloudbase=-1,
             diplo={0: TREATY, 2: VENDETTA, 3: TREATY}, bases=[((8, 6), 2, 3, False, b"Plain")])
    c.update(kw)
    return c


def _airdef(name):
    return ["AIRDEFENSES"], [("netmsg_pcx", "air_sm.pcx")], [("says", 0, name)]


AIRDEF_NAMED = _airdef("Plain")
NOTHING_SHOWN = ([], [], [])


@pytest.mark.parametrize("case,conf,edges,want,shown", [
    # (a) air superiority over a vendetta base with no complex and no Cloudbase
    ("air_superiority", _conf(air=1), [(_E_AERO_NOT, _E_AIR_CHECK), (_E_AIR_JNE, _E_REFUSE)], 0, AIRDEF_NAMED),
    # (b) the Cloudbase Academy held by ANOTHER faction (base 9, faction 3) falls through to the air-superiority check,
    # which still refuses
    ("cloudbase_other_faction_air", _conf(cloudbase=9, far_owner=3, air=1),
     [(_E_AERO_NOT, _E_CLOUD_JNE), (_E_CLOUD_JNE, _E_AIR_CHECK), (_E_AIR_JNE, _E_REFUSE)], 0, AIRDEF_NAMED),
    ("cloudbase_same_faction", _conf(cloudbase=9, far_owner=2), [(_E_AERO_NOT, _E_CLOUD_JNE), (_E_CLOUD_JNE, _E_REFUSE)],
     0, AIRDEF_NAMED),
    # engine pins (answer 1: the port is never consulted)
    ("engine_pin_no_air_superiority", _conf(air=0), [(_E_AIR_JNE, _E_NEXT)], 1, NOTHING_SHOWN),
    ("engine_pin_cloudbase_other_faction", _conf(cloudbase=9, far_owner=3), [(_E_CLOUD_JNE, _E_AIR_CHECK)], 1, NOTHING_SHOWN),
])
def test_engine_air_defence_branches(build, exe_image, case, conf, edges, want, shown):
    assert _directed(build, exe_image, conf, edges) == (want, shown)


def test_cloudbase_of_another_faction_does_not_defend_the_nearer_base(build, exe_image):
    """(b) against the PORT's own Cloudbase faction check: two vendetta bases of faction 2, "Near" (table entry 3) with no
    complex and "Aero" (entry 21) with an Aerospace Complex, and the Cloudbase held by faction 3. The engine passes Near
    (the Cloudbase is not its faction's) and names Aero; a port that let any Cloudbase defend would name Near."""
    bases = [((8, 6), 2, 3, False, b"Near"), ((11, 5), 2, 4, True, b"Aero")]
    conf = _conf(bases=bases, cloudbase=9, far_owner=3)
    edges = [(_E_AERO_NOT, _E_CLOUD_JNE), (_E_CLOUD_JNE, _E_AIR_CHECK), (_E_AIR_JNE, _E_NEXT)]
    assert _directed(build, exe_image, conf, edges) == (0, _airdef("Aero"))


# (c) both refusals at once: a non-combat unit into a zone of control, over a base that would refuse by each air defence
@pytest.mark.parametrize("why", ["aerospace", "cloudbase", "air_superiority"])
def test_engine_both_refusals_at_once_is_noncomdrop(build, exe_image, why):
    base = [((8, 6), 2, 3, why == "aerospace", b"Plain")]
    conf = _conf(combat=False, zoc=1, bases=base, air=int(why == "air_superiority"),
                 cloudbase=9 if why == "cloudbase" else -1, far_owner=2)
    ref = _conf(combat=True, zoc=0, bases=base, air=conf["air"], cloudbase=conf["cloudbase"], far_owner=2)
    assert _directed(build, exe_image, ref) == (0, AIRDEF_NAMED), "the base alone refuses"
    want, shown = _directed(build, exe_image, conf)
    assert want == 0 and shown[0] == ["NONCOMDROP"] and shown[2] == [], "NONCOMDROP wins; no base is named"


# (d) the outer ring of the air-defence radius: the engine walks table entries 0..24. An Aerospace Complex at entries
# 21..24 ((+-4, 0), (0, +-4)) refuses, and the port names it. Entries 25..48 make up the next ring (45..48 are (0, +-6) and
# (+-6, 0)); the engine never reads them, so those cases (answer 1) pin the ENGINE. Every entry of that ring is pinned
# except 47, (0, -6): from target (7, 5) it lands at y = -1, off the map, so _NEXT_RING skips it (the 20x20 map does not
# wrap in y). The port's own bound is tested with the fake engine, where the port alone decides
# (test_port_radius_stops_at_entry_24).
_TX, _TY = ENGINE_TABLES["TableOffsetX"], ENGINE_TABLES["TableOffsetY"]
_NEXT_RING = [e for e in range(25, 49) if 0 <= 7 + _TX[e] < MAP_W and 0 <= 5 + _TY[e] < MAP_H]


@pytest.mark.parametrize("entry", list(range(21, 25)))
def test_engine_air_defence_radius_outer_ring(build, exe_image, entry):
    at = (7 + _TX[entry], 5 + _TY[entry])
    assert _directed(build, exe_image, _conf(bases=[(at, 2, 3, True, b"Plain")])) == (0, AIRDEF_NAMED), at


@pytest.mark.parametrize("entry", _NEXT_RING)
def test_engine_pin_next_ring_is_never_read(build, exe_image, entry):
    at = (7 + _TX[entry], 5 + _TY[entry])
    assert _directed(build, exe_image, _conf(bases=[(at, 2, 3, True, b"Plain")])) == (1, NOTHING_SHOWN), at


@pytest.mark.parametrize("entry,named", [(21, True), (24, True), (25, False), (29, False)])
def test_port_radius_stops_at_entry_24(build, entry, named):
    """The fake engine refuses the empty target for a reason of its own; the only defending base stands at table entry
    `entry`. The port names it at entries 21..24 and must not see it past 24: a port reading entry 25 or later would
    refuse where the engine never looks. With nothing the port can name, the drop is spent (never a silent 0)."""
    g, u, drop = _l1r3(build, combat=True)
    _base(g, (7 + _TX[entry], 5 + _TY[entry]), 2, aerospace=True)
    assert g.call("WrapActionAirdrop", drop, 7, 5, 3) == (0 if named else 1)
    assert [c[2] for c in g.named("netmsg")] == (["AIRDEFENSES"] if named else [])
    assert bool(g.vfield(drop, V_STATE) & 0x20) == (not named)


# ---- fixes 2 and 3 under Thinker 5.6.2 (owner 2026-12-23; design: matikij's PR 18) ---------------------------------
# Thinker's own action_destroy scan: stack_fix(veh_at(px, py)), then its allow_defend_arty. Fix 2's stub answers first
# for Thinker's stack_fix (BombDefendT: a stack passed by answers -1, Thinker's `js` takes it to the next tile); fix 3's
# wrapper takes the one combat call (WrapDuelFightT: the duel only, no refusal). The Thinker half's globals point at the
# fakes: Thinker's stack_fix is the identity, its veh_skip the recorder, its mod_battle_fight the recording fight.
RULES_ARTY_MAX_RNG = 0x949744                       # Rules->artillery_max_rng (Rules 0x949738 + 0xC)
TABLE_RANGE = (1, 9, 25, 49, 81, 121, 169, 225, 289)   # path.h TableRange (test_the_scan_tables_are_path_h_s pins it)
THINKER_GROUPS = dict(g_revealOk=0, g_thinkerHalf=1)   # fix 1 is Thinker's own under Thinker


def _thinker(g, rng=2, veh_skip=True):
    g.dll(**THINKER_GROUPS)
    g.w32(g.tsyms["g_thinkerStackFix"], F_STACK_FIX)
    g.w32(g.tsyms["g_thinkerVehSkip"], F_VEH_SKIP if veh_skip else 0)
    g.w32(RULES_ARTY_MAX_RNG, rng & 0xFFFFFFFF)


def _tscan_expect(units, owner, ff, passed, dip, n, firer, local, duel_ok):
    """Under Thinker the scan skip's rules are the engine half's, with the AI half's precondition the A1 gate: single
    player and network games alike (A1 ruled on), the Thinker half and the duel group. Its counts are the Thinker
    scan's own columns (passed_*: every stack passed by)."""
    counted = [fac for fac, unit, _s in units if (owner < 0 or fac == owner) and CAN_ARTY[unit]]
    fair = all(mutual_war(dip, ff, fac) for fac, _u, _s in units)
    peace = rule(8, True, duel_ok, n) and (not any(mutual_war(dip, ff, fac) for fac in counted) or not fair)
    hidden = all(fac != ff and unit == U_CLOAK_ARTY and not seen for fac, unit, seen in units)
    if firer.startswith("ai"):
        on = rule(6, local != 0, bool(duel_ok), n)
    elif firer == "human":
        on = n is None
    else:
        on = False
    if peace:
        return "kBombPassUnfit"
    if on and units[passed][0] != ff and hidden:
        return "kBombPassAiHidden" if firer.startswith("ai") else "kBombPassHumanHidden"
    return None


def _tscan(build, units, *, owner=-1, diplo="war", firer="human", net=None, passed=0, local=1, duel_ok=1):
    g = Game(build)
    _world(g, diplo, NETS[net] if net else None)
    _thinker(g)
    g.dll(g_local=local, g_duelOk=duel_ok)
    if firer.startswith("ai"):
        g.humans(3)
    ff = 0 if firer == "native" else 1
    actor = g.veh(5, 5, ff, U_ARTY)
    ids = [g.veh(7, 5, fac, unit, vis=(1 << ff) if seen else 0) for fac, unit, seen in units]
    r = g.call("BombDefendT", ids[passed], actor, owner, thinker=True)
    kind = _tscan_expect(units, owner, ff, passed, _dip(diplo), NETS[net] if net else None, firer, local, duel_ok)
    assert g.named("stack_fix") == [("stack_fix", ids[passed])], "Thinker's own stack_fix answers first, once"
    assert not g.named("stack_check"), "Thinker's own rule is not asked again (no copy of allow_defend_arty)"
    if kind:
        assert r == 0xFFFFFFFF, "passed by: -1, Thinker's own `js` takes the scan to the next tile"
        assert g.counts() == {(ff, kind): 1}, "every stack passed by is counted, with its reason"
    else:
        assert r == ids[passed], "Thinker's own stack_fix answer: Thinker's allow_defend_arty decides"
        assert g.counts() == {}
    return g


@pytest.mark.parametrize("owner", [-1, 2, 3])
@pytest.mark.parametrize("diplo", ["war", "war_one_way", "truce", "treaty_over_war"])
@pytest.mark.parametrize("square", SQUARES)
def test_thinker_scan_skip_answers_minus_one(build, square, diplo, owner):
    """Single player, a human firer: the stub's answer for each square (BombDefendT, executed)."""
    _tscan(build, SQUARES[square], owner=owner, diplo=diplo)


@pytest.mark.parametrize("duel_ok", [1, 0])
@pytest.mark.parametrize("net", ["single", "host_sent_all", "client_101"])
@pytest.mark.parametrize("square", ["foreign_hidden", "foreign_arty", "own"])
@pytest.mark.parametrize("firer,local", [("human", 1), ("ai", 1), ("ai_local_off", 0), ("native", 1)])
def test_thinker_scan_gates_and_the_a1_gate(build, firer, local, square, net, duel_ok):
    """The A1 gate, executed: under Thinker an AI firer's hidden-stack skip runs with the duel group, in single player
    and in a network game (through the host's bit 6; A1 ruled on, owner 2026-12-23); a human's, single player only."""
    _tscan(build, SQUARES[square], firer=firer, net=net, local=local, duel_ok=duel_ok)


def test_thinker_scan_no_stack_on_the_square_is_thinkers_own_minus_one(build):
    g = Game(build)
    _world(g)
    _thinker(g)
    actor = g.veh(5, 5, 1, U_ARTY)
    assert g.call("BombDefendT", -1, actor, -1, thinker=True) == 0xFFFFFFFF
    assert g.named("stack_fix") == [("stack_fix", -1)] and g.counts() == {}


def _tduel(build, *, diplo="war", target=((2, U_ARTY),), offset=2, rng=2, at=None, humans=(1,), moves=1, state=NERVE,
           duel_ok=1, veh_skip=True, seen=True, firer_faction=1, net=None):
    g = Game(build)
    _world(g, diplo, NETS[net] if net else None)
    _thinker(g, rng, veh_skip)
    g.dll(g_duelOk=duel_ok)
    g.humans(*humans)
    tx_, ty_ = ENGINE_TABLES["TableOffsetX"][offset], ENGINE_TABLES["TableOffsetY"][offset]
    x, y = at or (10, 10 - ty_ // 2)                      # the target on the 20-row map whatever the offset
    actor = g.veh(x, y, firer_faction, U_ARTY, moves=moves, state=state)
    g.w32(ATTACK_FLAGS, 0x13)                            # the stale value Thinker leaves (5.6.1 on: never written here)
    g.w32(CUR_VEH, 0x77)
    tx, ty = (x + tx_) % MAP_W, y + ty_
    for fac, unit in target:
        g.veh(tx, ty, fac, unit, vis=(1 << firer_faction) if seen else 0)
    if seen:
        g.explore(tx, ty, firer_faction)
    g.calls.clear()
    return g, actor, (tx, ty)


def test_thinker_duel_is_fought_with_flags_2_and_the_firers_own_moves(build):
    """A fair duel: VehAttackFlags 2 around the battle (5.6.1 leaves them stale per machine: step 1, A2), the firer's
    moves as they are (no record, no restore: they yield to Thinker's veh_skip move, A3), no stale nerve-gas state, the
    tail's attacker set; nothing spends the firer's moves (Thinker's battle does)."""
    g, actor, _t = _tduel(build, moves=1)
    r = g.call("WrapDuelFightT", actor, 2, 1, 1, 0, thinker=True)
    (_, args, at) = _fought(g)[0]
    assert r == 1 and args == (actor, 2, 1, 1, 0)
    assert at["flags"] == 2 and at["moves"] == 1 and at["state"] & NERVE == 0 and at["cur"] == actor
    assert at["in_duel"] == 1
    assert not g.named("veh_skip") and not g.vfield(actor, V_STATE) & HAS_MOVED
    assert g.r32(ATTACK_FLAGS) == 0x13 and g.r32(g.syms["g_aivisInDuel"]) == 0
    assert g.counts() == {(1, "kDuelFought"): 1}


@pytest.mark.parametrize("why", ["truce", "pact_partner_on_square"])
def test_thinker_duel_block_spends_moves_with_thinkers_veh_skip_and_sets_has_moved(build, why):
    """BLOCK under Thinker, a unit test (a BLOCK cannot be staged in game: the scan passes by every stack DuelSafe would
    refuse). No shot; the firer's moves spent with Thinker's own veh_skip (nothing has spent them: 5.6.1 runs veh_skip
    after the scan) and HAS_MOVED set, or Thinker's veh_wake would hand a skipped human unit its moves back."""
    kw = dict(diplo="truce") if why == "truce" else dict(target=((4, U_ARTY), (2, U_ARTY)))
    g, actor, _t = _tduel(build, state=0, **kw)
    r = g.call("WrapDuelFightT", actor, 2, 1, 1, 0, thinker=True)
    assert r == 0 and not _fought(g)
    assert g.named("veh_skip") == [("veh_skip", actor)], "Thinker's veh_skip, once"
    assert g.vfield(actor, V_STATE) & HAS_MOVED
    assert g.r32(ATTACK_FLAGS) == 0x13, "a BLOCK changes no engine state"
    assert g.counts() == {(1, "kDuelBlocked"): 1}


def test_thinker_duel_block_without_thinkers_veh_skip_skips_nothing(build):
    """Thinker's veh_skip is used only when the engine's veh_skip jump lands on it (the install then refuses the duel
    group): with no pointer the BLOCK calls nothing, and still marks the firer moved."""
    g, actor, _t = _tduel(build, diplo="truce", state=0, veh_skip=False)
    assert g.call("WrapDuelFightT", actor, 2, 1, 1, 0, thinker=True) == 0
    assert not g.named("veh_skip") and g.vfield(actor, V_STATE) & HAS_MOVED


def test_thinker_duel_declined_is_skipped_by_thinkers_veh_skip(build):
    g, actor, _t = _tduel(build, state=0)
    g.fight_declines = True
    assert g.call("WrapDuelFightT", actor, 2, 1, 1, 0, thinker=True) == 1
    assert g.named("veh_skip") == [("veh_skip", actor)] and g.vfield(actor, V_STATE) & HAS_MOVED
    assert g.counts() == {(1, "kDuelDeclined"): 1}


_RNG = [-1, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 50]


def _count(rng):
    return TABLE_RANGE[min(max(rng, 1), 8)]


@pytest.mark.parametrize("rng", _RNG)
@pytest.mark.parametrize("which", ["24", "25", "288", "last", "first_out"])
def test_thinker_duel_reads_thinkers_289_entry_tables_up_to_the_rules_range(build, rng, which):
    """Thinker's scan walks TableRange[clamp(artillery_max_rng, 1, 8)] offsets of its own 289-entry tables: the duel
    reads its target there (offsets 24, 25 and 288 among them, from the generated thinker_pin.h) and BLOCKs any offset
    at or past that count (a range above 8 is clamped to 8, below 1 to 1). No offset falls through unfiltered."""
    offset = {"24": 24, "25": 25, "288": 288, "last": _count(rng) - 1, "first_out": _count(rng)}[which]
    if offset >= 289:
        pytest.skip("past the table: covered by 'first_out' at the largest count")
    if offset <= 0:
        offset = 0
    g, actor, (tx, ty) = _tduel(build, offset=offset, rng=rng, state=0)
    r = g.call("WrapDuelFightT", actor, offset, 1, 1, 0, thinker=True)
    inside = 0 < offset < _count(rng)
    if inside:
        assert ("veh_at", tx, ty) in g.calls, "the target is the firer's square plus Thinker's offset"
        assert _fought(g) and r == 1 and g.counts() == {(1, "kDuelFought"): 1}
    else:
        assert not g.named("veh_at") and not _fought(g) and r == 0
        assert g.named("veh_skip") == [("veh_skip", actor)] and g.vfield(actor, V_STATE) & HAS_MOVED
        assert g.counts() == {(1, "kDuelBlocked"): 1}


@pytest.mark.parametrize("duel_ok", [1, 0])
def test_thinker_wrapper_has_no_refusal_path(build, duel_ok):
    """The 1.0.0 refusal stays stood down (owner 2026-12-05): a filtered AI firer's call at a stack it has never seen is
    NOT refused by the wrapper -- with the duel in force it is the fair duel, without it Thinker's own call. The debug
    counter (kPillage) records it while bit 6 is in force (it stays 0 in game then: fix 2's scan passed such a stack by
    before this call); without the duel group bit 6 is not in force under Thinker, and it records nothing (R1)."""
    g, actor, _t = _tduel(build, humans=(3,), target=((2, U_CLOAK_ARTY),), seen=False, duel_ok=duel_ok, state=0)
    g.dll(g_local=1)
    r = g.call("WrapDuelFightT", actor, 2, 1, 1, 0, thinker=True)
    (_, args, at) = _fought(g)[0]
    assert r == 1 and args == (actor, 2, 1, 1, 0)
    assert at["flags"] == (2 if duel_ok else 0x13)
    want = {(1, "kPillage"): 1, (1, "kDuelFought"): 1} if duel_ok else {}
    assert g.counts() == want


@pytest.mark.parametrize("case", ["seen_target", "human_firer", "setting_off", "duel_group_off"])
def test_thinker_debug_counter_counts_only_a_filtered_firers_hidden_target(build, case):
    """... and only while bit 6 is in force (R1, plan item A4): without the duel group the AI firers' scan rule is not
    in force under Thinker, Thinker's own rule may pick the stack by design, and that is no leak."""
    humans = (1,) if case == "human_firer" else (3,)
    g, actor, _t = _tduel(build, humans=humans, target=((2, U_CLOAK_ARTY),), seen=case == "seen_target", state=0,
                          duel_ok=0 if case == "duel_group_off" else 1)
    g.dll(g_local=0 if case == "setting_off" else 1)
    g.call("WrapDuelFightT", actor, 2, 1, 1, 0, thinker=True)
    assert (1, "kPillage") not in g.counts()


@pytest.mark.parametrize("case", ["bit6_in_force", "duel_group_off", "scan_stub_missing"])
def test_thinker_scan_then_duel_on_one_stack_keeps_the_watch_at_0(build, case):
    """R6: Thinker's own scan, executed on one stack -- BombDefendT at its stack_fix call, then (as Thinker's `js` does
    with a non-negative answer) WrapDuelFightT at its combat call. An AI firer at a human's unseen cloaked artillery:
      - bit 6 in force: the scan passes the stack by (-1), the combat call is never reached, and the watch stays 0;
      - the duel group off (bit 6 not in force under Thinker): the stack is Thinker's to pick and the call is reached,
        but the watch counts nothing (R1: no leak by design);
      - the scan's stub missing (the wrapper reached with bit 6 in force, as if the stack_fix call were not re-pointed):
        the watch counts it -- what it is there to catch."""
    g, actor, (tx, ty) = _tduel(build, humans=(3,), target=((2, U_CLOAK_ARTY),), seen=False, state=0,
                                duel_ok=0 if case == "duel_group_off" else 1)
    g.dll(g_local=1)
    stack = next(j for j, p in enumerate(g.vehs) if p == (tx, ty))
    r = stack if case == "scan_stub_missing" else g.call("BombDefendT", stack, actor, -1, thinker=True)
    if case == "bit6_in_force":
        assert r == 0xFFFFFFFF and g.counts() == {(1, "kBombPassAiHidden"): 1}
    else:
        assert r == stack
        g.call("WrapDuelFightT", actor, 2, 1, 1, 0, thinker=True)
    pillage = g.counts().get((1, "kPillage"), 0)
    assert pillage == (1 if case == "scan_stub_missing" else 0), g.counts()
    if case != "bit6_in_force":
        assert _fought(g), "the call reached Thinker's battle (or the duel)"


@pytest.mark.parametrize("net", ["host_sent_all", "client_101"])
def test_thinker_watch_counts_in_a_network_game_too(build, net):
    """A1 ruled on (owner 2026-12-23): bit 6 runs in network games under Thinker, so the counter-battery watch counts
    there as well (R1: it counts wherever bit 6 is in force) -- and the scan passes the stack by first, so in game it
    stays 0. Here the wrapper is reached directly, as if the scan's stub were missing."""
    g, actor, (tx, ty) = _tduel(build, humans=(3,), target=((2, U_CLOAK_ARTY),), seen=False, state=0, net=net)
    g.dll(g_local=1)
    stack = next(j for j, p in enumerate(g.vehs) if p == (tx, ty))
    assert g.call("BombDefendT", stack, actor, -1, thinker=True) == 0xFFFFFFFF, "the scan passes it by (bit 6 in force)"
    g.call("WrapDuelFightT", actor, 2, 1, 1, 0, thinker=True)
    assert g.counts().get((1, "kPillage"), 0) == 1


# ---- the single-player attack flags under Thinker (owner 2026-12-24; Thinker's bug, the base-game fix's twin) ---------
@pytest.mark.parametrize("mp,start,want", [
    (0, 0, 3),      # single player after a load in a fresh process: the lost shot (harness 2026-12-24) -> fought
    (0, 1, 3),      # whatever the last order left, single player sees the 3 the engine's network path stores
    (0, 3, 3),
    (1, 0, 0),      # a network game: untouched (Thinker's own mod_enemy_veh stores the 3 there)
    (1, 2, 2),
])
def test_thinker_enemy_veh_sets_the_attack_flags_in_single_player(build, mp, start, want):
    """HookThinkerEnemyVeh, the entry detour on Thinker's mod_enemy_veh: in single player VehAttackFlags is 3 before
    Thinker's function runs (the engine fallback's battle_fight and combat_move's own mod_battle_fight both run inside
    it); in a network game it writes nothing. Thinker's answer is passed back. (The trampoline here is a fake: the real
    prologue it copies is covered by the pin trace's `TRAMP ... head T+<kModEnemyVeh> ... intact` line,
    test_thinker_pin_exec.py test_the_attack_flags_detour_is_on_the_pin_only.)"""
    g = Game(build)
    g.w32(MP, mp)
    g.w32(ATTACK_FLAGS, start)
    g.w32(g.tsyms["g_enemyVehTramp"], F_ENEMY_VEH)
    assert g.call("HookThinkerEnemyVeh", 113, thinker=True) == 1
    assert g.named("mod_enemy_veh") == [("mod_enemy_veh", 113, want)]
    assert g.r32(ATTACK_FLAGS) == want
