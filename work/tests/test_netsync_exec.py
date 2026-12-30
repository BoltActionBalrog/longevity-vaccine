r"""The network game's sync diagnostics EXECUTED (src\uimod\src\netsync.cpp; the Thinker side in thinkeraivis.cpp):
the built uimod.dll's hooks run under Unicorn on test_artillery_101_exec.py's fake game (its Game: fake engine memory
and functions; netsync.cpp's log pointer aimed at a recorder), each against what the game around it expects of it:

  * StubNetRevealT (Thinker's reveal store, kNetRevealSite): every register and EFLAGS as they were, the two displaced
    stores made; for a hidden-kind attacker in a network game a line, finished when WrapBattleFight2 returns (the bit
    then: kept, cleared, or the attacker gone or moved down), and none otherwise;
  * WrapDoChecksums (do_checksums' entry): the original called with its argument; the header and the start point at
    1 (a new session forgets the last one's counts and dump); the engine checksum and the checksum point after 4; the
    compare (each other living human, never the local one or an AI), the turn's totals and the end point at 0; the
    one-shot dump at the first difference only; the fingerprints equal to test_netsync.py's independent hash;
  * HookSynch (NetDaemon_synch's entry, thiscall RET 0x1C): ecx and every argument reach the original; only a call
    from net_upkeep's resynch switch (the engine's, or Thinker's port: by the return address) is written;
  * WrapFactionUpkeep / WrapEnemyTurn / WrapActionDestroy: the arguments and the answer pass through, then the line;
  * the bombard scan's decision line (aivis.cpp's BombardStackCheck), the per-turn cap and the totals past it.
Every line also parses with work\scripts\compare_net_logs.py's patterns.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "tests"))
sys.path.insert(0, str(ROOT / "work" / "scripts"))

import compare_net_logs as C  # noqa: E402
import version as ver  # noqa: E402
import test_artillery_101_exec as A  # noqa: E402
from test_netsync import ref_print, parsed, text_hash  # noqa: E402

SRC = ROOT / "src" / "uimod" / "src"
MASTER, REMOTE, AREA_TILES, BASE_COUNT, BASES = 0x93A008, 0x93A510, 0x949884, 0x9A64CC, 0x97D040
F_DC, F_SYNCH, F_UPKEEP, F_ENEMY, F_RESUME, F_BATTLE, F_DESTROY = (0x5FFF90, 0x5FFFA0, 0x5FFFB0, 0x5FFFC0, 0x5FFFD0,
                                                                     0x5FFFE0, 0x5FFFF0)
DAEMON = 0x93CD90
TILES_N = A.MAP_W * A.MAP_H // 2
FRAME = A.STACK_TOP - 0x8000       # the fake Thinker battle frame (below anything the calls use)
T_BASE = 0x71300000                # where these tests pretend thinker.dll sits (only addresses are compared)
ENGINE_RESYNCH_RET, ROUTINE_RET = 0x52982C, 0x593225



def _skip_e2e(msg: str) -> None:
    """A missing input is a skip, and a failure under LONGEVITY_REQUIRE_E2E."""
    import os
    if os.environ.get("LONGEVITY_REQUIRE_E2E"):
        pytest.fail(msg + " -- LONGEVITY_REQUIRE_E2E is set, so this is a failure, not a skip.")
    pytest.skip(msg)

@pytest.fixture(scope="module")
def nbuild():
    pefile = pytest.importorskip("pefile")
    pytest.importorskip("unicorn")
    from pdbsyms import Pdb, image_symbols
    if not A.DLL.exists() or not A.PDB.exists():
        _skip_e2e("uimod.dll / uimod.pdb not built (src\\uimod\\build.bat)")
    newest = max((SRC / n).stat().st_mtime for n in ("netsync.cpp", "netsync_core.h", "netsync.h", "aivis.cpp",
                                                    "thinkeraivis.cpp", "thinker_pin.h", "version.h"))
    assert A.DLL.stat().st_mtime >= newest, "uimod.dll is older than its sources: rebuild before trusting these tests"
    pe = pefile.PE(str(A.DLL))
    cv = [d.struct for d in pe.DIRECTORY_ENTRY_DEBUG if d.struct.Type == 2][0]
    rsds = pe.__data__[cv.PointerToRawData:cv.PointerToRawData + 24]
    pdb = Pdb(A.PDB)
    assert rsds[:4] == b"RSDS" and pdb.guid() == rsds[4:20], "uimod.pdb is not the PDB of this uimod.dll"
    syms = image_symbols(A.PDB, A.DLL, "\\aivis.obj")
    tsyms = image_symbols(A.PDB, A.DLL, "\\thinkeraivis.obj")
    nsyms = image_symbols(A.PDB, A.DLL, "\\netsync.obj")
    msyms = image_symbols(A.PDB, A.DLL, "\\modernctl.obj")
    thinker_state = image_symbols(A.PDB, A.DLL, "\\thinkerversion.obj")["g"]
    imports = {imp.address: imp.name.decode() for e in pe.DIRECTORY_ENTRY_IMPORT for imp in e.imports if imp.name}
    base = (pe.OPTIONAL_HEADER.ImageBase, bytes(pe.get_memory_mapped_image()), syms, tsyms, imports, thinker_state,
            {"g_log": nsyms["g_log"], "g_on": nsyms["g_on"]})
    return base, nsyms, msyms


def _sym(syms, plain, mangled):
    return syms.get(plain) or syms[mangled]


class Net(A.Game):
    def __init__(self, nb, server=True, debuglog=True):
        base, self.nsyms, msyms = nb
        super().__init__(base, debuglog)
        self.syms = {**self.syms, **{k: self.nsyms[k] for k in ("WrapDoChecksums", "WrapFactionUpkeep", "WrapEnemyTurn",
                                                               "WrapBattleFight2", "WrapActionDestroy")}}
        self.w32(msyms["g_vehs"], A.VEHS)          # ModernCtlVehs(): the live array
        self.w32(AREA_TILES, TILES_N)
        self.master = list(range(1, 22))
        self.w32(A.MP, 1)
        self.w32(A.SERVER, 1 if server else 0)
        self.alive(0, 1, 2, 3)
        self.humans(1, 2)
        self.w32(A.CURPLAYER, 1)
        self.nset(g_dcTramp=F_DC, g_synchTramp=F_SYNCH, g_upkeepNext=F_UPKEEP, g_enemyTurnNext=F_ENEMY,
                  g_battleNext=F_BATTLE, g_destroyNext=F_DESTROY, g_tResynchLo=T_BASE + 0x67020,
                  g_tResynchHi=T_BASE + 0x674B6)
        self.uc.mem_write(self.tsyms["g_tNetRevealResume"], struct.pack("<I", F_RESUME))
        self.stop_state = None
        self.battle = None               # what the fake mod_battle_fight_2 does: (atk, def, new_byte, after_fn)
        self.depth_at_battle = None      # netsync's battle nesting as the fake battle saw it (0: the wrapper passed by)
        self.ini_debuglog = 1            # what the fake GetPrivateProfileIntA answers for [UIMod] DebugLog
        self.imports: list[str] = []     # every import the emulated code called, in order (see _imp)
        self.saved = None

    def nset(self, **kv):
        for k, v in kv.items():
            if k in ("g_haveMaster", "g_dumped", "g_on"):
                self.uc.mem_write(self.nsyms[k], bytes([v]))
            else:
                self.w32(self.nsyms[k], v)

    def alive(self, *factions):
        self.uc.mem_write(A.FACTION_STATUS + 1, bytes([sum(1 << f for f in factions)]))

    def remote(self, f, words):
        self.uc.mem_write(REMOTE + f * 84, struct.pack("<21I", *words))

    def base(self, i, vis):
        self.uc.mem_write(BASES + i * 0x134 + 0x0A, bytes([vis]))
        self.w32(BASE_COUNT, max(self.r32(BASE_COUNT), i + 1))

    def frame(self, atk, defending, new_byte, eflags=0x0247):
        """Registers as Thinker has them at kNetRevealSite."""
        from unicorn import x86_const as R
        ebp = FRAME
        self.uc.mem_write(ebp - 0xD8, struct.pack("<i", atk))
        self.uc.mem_write(ebp - 0x160, struct.pack("<I", 0x11111111))
        start = {"eax": 0x7A5B3C00 | new_byte, "ebx": 0x0B0B0B0B, "ecx": defending, "edx": 0xCAFEBABE,
                 "esi": A.VEHS + atk * A.VEH_SIZE, "edi": 0x0D0D0D0D, "ebp": ebp, "esp": ebp - 0x200, "eflags": eflags}
        for k, v in start.items():
            self.uc.reg_write(getattr(R, f"UC_X86_REG_{k.upper()}"), v)
        return start

    def _imp(self, uc, addr, size, _):
        """What init.cpp's UimodDebugLogOn calls (the exe's path, then the ini key); everything else as A.Game's."""
        from unicorn.x86_const import UC_X86_REG_ESP, UC_X86_REG_EAX, UC_X86_REG_EIP
        name = self.imp_names.get(addr)
        stdcall = {"GetModuleFileNameA": 3, "GetPrivateProfileIntA": 4, "lstrcpyA": 2}
        self.imports.append(name)        # every import call, the ones A.Game serves too (a module lookup, the clock)
        if name not in stdcall:
            return super()._imp(uc, addr, size, _)
        esp = uc.reg_read(UC_X86_REG_ESP)
        ra, *args = struct.unpack(f"<I{stdcall[name]}I", uc.mem_read(esp, 4 + 4 * stdcall[name]))
        if name == "GetModuleFileNameA":
            path = b"C:\\Game\\terranx.exe\0"
            uc.mem_write(args[1], path)
            ret = len(path) - 1
        elif name == "lstrcpyA":
            raw = bytes(uc.mem_read(args[1], 260))
            uc.mem_write(args[0], raw[:raw.index(b"\0") + 1])
            ret = args[0]
        else:
            app, key = (bytes(uc.mem_read(p, 32)).split(b"\0")[0] for p in args[:2])
            assert (app, key) == (b"UIMod", b"DebugLog"), (app, key)
            ret = self.ini_debuglog
        uc.reg_write(UC_X86_REG_EAX, ret)
        uc.reg_write(UC_X86_REG_ESP, esp + 4 + 4 * stdcall[name])
        uc.reg_write(UC_X86_REG_EIP, ra)

    def _engine(self, uc, addr, size, _):
        from unicorn.x86_const import UC_X86_REG_ESP, UC_X86_REG_EIP, UC_X86_REG_ECX, UC_X86_REG_EAX
        if addr == F_DC:
            (when,) = self._args(uc, 1)
            self.calls.append(("do_checksums", when))
            if when == 4:
                uc.mem_write(MASTER, struct.pack("<21I", *self.master))
            return self._ret(uc, 0)
        if addr in (F_UPKEEP, F_ENEMY):
            (f,) = self._args(uc, 1)
            self.calls.append(("upkeep" if addr == F_UPKEEP else "enemy_turn", f, len(self.log)))
            return self._ret(uc, 0x1200 + f)
        if addr == F_DESTROY:
            self.calls.append(("action_destroy",) + self._args(uc, 4))
            return self._ret(uc, 0)
        if addr == F_SYNCH:
            esp = uc.reg_read(UC_X86_REG_ESP)
            ra, *args = struct.unpack("<I7i", uc.mem_read(esp, 32))
            self.calls.append(("synch", uc.reg_read(UC_X86_REG_ECX), ra, tuple(args)))
            uc.reg_write(UC_X86_REG_ESP, esp + 4 + 28)     # thiscall RET 0x1C ...
            uc.reg_write(UC_X86_REG_EIP, A.SENT)           # ... back to the test (the caller's address was data)
            return
        if addr == F_BATTLE:                               # mod_battle_fight_2: Thinker's reveal store runs inside
            args = self._args(uc, 7)
            self.calls.append(("battle",) + args)
            self.depth_at_battle = self.r32(self.nsyms["g_battleDepth"])
            esp = uc.reg_read(UC_X86_REG_ESP)
            self.saved = esp
            self.saved_regs = {k: v for k, v in self.regs().items() if k in ("ebx", "esi", "edi", "ebp")}
            atk, defending, new_byte, _after = self.battle
            self.frame(atk, defending, new_byte)
            uc.reg_write(UC_X86_REG_EIP, self.tsyms["StubNetRevealT"])
            return
        if addr == F_RESUME:
            self.stop_state = self.regs()
            if self.saved is None:
                uc.emu_stop()
                return
            _atk, _def, _byte, after = self.battle      # the rest of the battle, then its return
            if after:
                after(self)
            esp = self.saved
            self.saved = None
            from unicorn import x86_const as R
            for k, v in self.saved_regs.items():          # a cdecl callee keeps them
                uc.reg_write(getattr(R, f"UC_X86_REG_{k.upper()}"), v)
            ra = struct.unpack("<I", uc.mem_read(esp, 4))[0]
            uc.reg_write(UC_X86_REG_ESP, esp + 4)
            uc.reg_write(UC_X86_REG_EAX, 0x77)
            uc.reg_write(UC_X86_REG_EIP, ra)
            return
        return super()._engine(uc, addr, size, _)

    def regs(self):
        from unicorn import x86_const as R
        names = ("eax", "ebx", "ecx", "edx", "esi", "edi", "ebp", "esp", "eflags")
        return {n: self.uc.reg_read(getattr(R, f"UC_X86_REG_{n.upper()}")) for n in names}

    def call(self, fn, *args, thinker=False):
        """A.Game.call with a larger instruction budget (a full point hashes the whole fake map)."""
        from unicorn import x86_const as R
        addr = (self.tsyms if thinker else self.syms)[fn]
        esp = A.STACK_TOP - 4 * (len(args) + 1)
        self.uc.mem_write(esp, struct.pack(f"<I{len(args)}i", A.SENT, *args))
        self.uc.reg_write(R.UC_X86_REG_ESP, esp)
        for reg, v in A.CALLEE_SAVED.items():
            self.uc.reg_write(getattr(R, f"UC_X86_REG_{reg.upper()}"), v)
        self.uc.emu_start(addr, A.SENT, count=5_000_000)
        assert self.error is None, self.error
        assert self.uc.reg_read(R.UC_X86_REG_EIP) == A.SENT, f"{fn}: did not return (instruction budget spent)"
        assert self.uc.reg_read(R.UC_X86_REG_ESP) == esp + 4, f"{fn}: unbalanced stack (not cdecl?)"
        for reg, v in A.CALLEE_SAVED.items():
            assert self.uc.reg_read(getattr(R, f"UC_X86_REG_{reg.upper()}")) == v, f"{fn}: {reg} not preserved"
        return self.uc.reg_read(R.UC_X86_REG_EAX)

    def poll(self):
        """NetSyncFlush, what the message-hook poll calls (AiVisStatsPoll, inlined into wheel.cpp's hook)."""
        self.syms["NetSyncFlush"] = _sym(self.nsyms, "NetSyncFlush", "?NetSyncFlush@@YAXXZ")
        return self.call("NetSyncFlush")

    def flush(self):
        """netsync.cpp's Flush (inlined in the build): the buffered block out, the buffer emptied."""
        n = self.r32(self.nsyms["g_len"])
        if n:
            self.log.append(bytes(self.uc.mem_read(self.nsyms["g_buf"], n)).decode("latin-1"))
            self.w32(self.nsyms["g_len"], 0)
            self.uc.mem_write(self.nsyms["g_buf"], b"\x00")

    def lines(self, what=""):
        self.flush()
        out = [y for x in self.log for y in x.splitlines()]
        return [x for x in out if f"netsync: {what}" in x] if what else [x for x in out if "netsync" in x]

    def fp_ref(self, full=True):
        n = self.r32(A.VEH_COUNT)
        nb = self.r32(BASE_COUNT)
        return ref_print(bytes(self.uc.mem_read(A.VEHS, n * A.VEH_SIZE)),
                         bytes(self.uc.mem_read(A.TILES, TILES_N * A.MAP_SIZE)),
                         bytes(self.uc.mem_read(BASES, nb * 0x134)), full)


# ---- StubNetRevealT ------------------------------------------------------------------------------------------------

def bare_reveal(g: Net, atk, defending, new_byte, eflags=0x0247):
    start = g.frame(atk, defending, new_byte, eflags)
    g.uc.emu_start(g.tsyms["StubNetRevealT"], 0, count=200_000)
    assert g.error is None, g.error
    assert g.stop_state is not None, "the stub did not resume at kNetRevealResume"
    return start


def test_hidden_units_line_lists_every_hidden_kind(nbuild):
    g = Net(nbuild)
    g.w32(A.CURRENT_TURN, 4)
    g.veh(1, 1, 1, A.U_ARTY)
    for k in range(125):
        g.veh(2 + k % 15, 3 + k // 15, 3, A.U_CLOAK_ARTY, vis=k & 0xFF)
    g.call("WrapDoChecksums", 4)
    first, second = [x for x in g.lines() if "hidden units" in x]      # 120 to a line, the same head
    a, b = C.HIDDEN.search(first).group(2).split(), C.HIDDEN.search(second).group(2).split()
    assert len(a) == 120 and len(b) == 5
    assert a[0] == "1(3)=00" and a[119] == "120(3)=77" and b == [f"{i}(3)={(i - 1) & 0xFF:02X}" for i in range(121, 126)]


@pytest.mark.parametrize("eflags", [0x0247, 0x0202, 0x0A93])
def test_reveal_stub_keeps_every_register_and_makes_both_stores(nbuild, eflags):
    g = Net(nbuild)
    g.veh(1, 1, 2, A.U_ARTY)
    atk = g.veh(5, 6, 3, A.U_CLOAK_ARTY, vis=0x04)
    start = bare_reveal(g, atk, 1, 0x06, eflags)
    assert g.stop_state == start, "a register or EFLAGS changed"
    assert g.r32(FRAME - 0x160) == 0xCAFEBABE
    assert g.vis(atk) == 0x06


def test_a_reveal_outside_a_wrapped_battle_is_written_at_once(nbuild):
    g = Net(nbuild)
    g.w32(A.CURRENT_TURN, 17)
    atk = g.veh(5, 6, 3, A.U_CLOAK_ARTY)
    bare_reveal(g, atk, 1, 0x02)
    assert g.lines("turn 17 combat reveal") == [
        f"[uimod] netsync: turn 17 combat reveal #1: attacker {atk} (faction 3, AI, unit {A.U_CLOAK_ARTY}) at 5,6, a "
        f"hidden kind; defender faction 1 (human); the attacker's seen-by-defender bit before=0 written=1 after the battle=not measured"]


@pytest.mark.parametrize("after,want", [
    (None, "after the battle=1"),
    (lambda g: g.vset(1, A.V_VIS, "<B", 0), "after the battle=0"),
    ("delete_below", "after the battle=1 (its index changed)"),
    ("delete_self", "after the battle=the attacker did not survive"),
    ("twin_shifts_in", "after the battle=the attacker did not survive"),
    ("twin_on_its_tile", "after the battle=not measured (2 identical units on its tile)"),
])
def test_the_reveal_is_finished_when_the_battle_returns(nbuild, after, want):
    g = Net(nbuild)
    g.w32(A.CURRENT_TURN, 9)
    g.veh(1, 1, 2, A.U_ARTY)                               # unit 0, below the attacker
    atk = g.veh(5, 6, 3, A.U_CLOAK_ARTY)                   # unit 1

    def delete(i):
        def run(gg):
            n = gg.r32(A.VEH_COUNT)
            rest = bytes(gg.uc.mem_read(A.VEHS + (i + 1) * A.VEH_SIZE, (n - i - 1) * A.VEH_SIZE))
            gg.uc.mem_write(A.VEHS + i * A.VEH_SIZE, rest)
            gg.w32(A.VEH_COUNT, n - 1)
        return run
    if after == "twin_shifts_in":                         # an identical cloaked unit of the same faction, elsewhere
        g.veh(8, 8, 3, A.U_CLOAK_ARTY, vis=0x02)
    if after == "twin_on_its_tile":                       # ... and one on the attacker's own tile
        g.veh(5, 6, 3, A.U_CLOAK_ARTY, vis=0x02)
        after = None
    fn = {"delete_below": delete(0), "delete_self": delete(1), "twin_shifts_in": delete(1)}.get(after, after)
    g.battle = (atk, 1, 0x02, fn)
    assert g.call("WrapBattleFight2", atk, 2, 6, 6, 0, 1, 0) == 0x77
    assert g.named("battle") == [("battle", atk, 2, 6, 6, 0, 1, 0)], "every argument reaches mod_battle_fight_2"
    (line,) = g.lines("turn 9 combat reveal")
    assert line.endswith("before=0 written=1 " + want)
    assert g.depth_at_battle == 1, "the wrapper's nesting, as the battle saw it"
    assert C.EVENT.search(line).group(2) == "combat reveal"


@pytest.mark.parametrize("unit,mp", [(A.U_ARTY, 1), (A.U_CLOAK_ARTY, 0)])
def test_no_reveal_line_otherwise(nbuild, unit, mp):
    g = Net(nbuild)
    g.w32(A.MP, mp)
    atk = g.veh(5, 6, 3, unit)
    g.battle = (atk, 1, 0x02, None)
    g.call("WrapBattleFight2", atk, 2, 6, 6, 0, 1, 0)
    assert g.lines() == [] and g.vis(atk) == 0x02


# ---- WrapDoChecksums -----------------------------------------------------------------------------------------------

def _world(g: Net):
    g.veh(3, 3, 1, A.U_ARTY, vis=0x04, moves=1, state=0x8)
    g.veh(4, 3, 2, A.U_CLOAK_ARTY, vis=0x00)
    g.veh(9, 9, 3, A.U_PLAIN, vis=0x06)
    for t in (0, 5, 77):
        g.uc.mem_write(A.TILES + t * A.MAP_SIZE + 4, bytes([0x0E]))
        g.uc.mem_write(A.TILES + t * A.MAP_SIZE + 0x10, struct.pack("<I", 0x100 + t))
    g.base(0, 0x06)
    g.base(1, 0x80)


def test_a_turn_of_checksum_points(nbuild):
    g = Net(nbuild)
    _world(g)
    g.w32(A.CURRENT_TURN, 30)
    g.call("WrapDoChecksums", 1)
    head, start = g.lines()
    assert head == ("[uimod] netsync: network game at turn 30: this machine is the host, playing faction 1; human "
                    f"factions=06 alive=0F; uimod {ver.VERSION}; Thinker: none")
    assert C.HEADER.search(head)
    p = parsed(start)
    assert (p["turn"], p["point"]) == (30, "start")
    ref = g.fp_ref()
    assert {k: p[k] for k in ref} == ref, "the DLL's fingerprint is not the documented hash of the same memory"
    assert p["bases"] == 2 and p["tiles"] == TILES_N
    g.log.clear()
    g.w32(A.CURRENT_TURN, 31)
    g.call("WrapDoChecksums", 4)
    eng, hidden, chk = g.lines()
    assert C.ENGINE.search(eng).group(1) == "31"
    assert hidden == "[uimod] netsync: turn 31 hidden units at the checksum: 1(2)=00", "the one cloaked unit, by id (owner)"
    assert C.HIDDEN.search(hidden)
    assert eng.endswith("game=1 leaders=2 map=3 vehicles=4 bases=5 sections=6,7,8,9,A,B,C,D,E,F,10,11,12,13,14,15")
    assert parsed(chk)["point"] == "checksum"
    g.log.clear()
    g.remote(2, g.master)                          # the other human sent the same
    g.remote(3, [9] * 21)                          # an AI's slot is never compared
    g.call("WrapDoChecksums", 0)
    cmp_, totals, goes_on, end = g.lines()
    assert goes_on == ("[uimod] netsync: turn 31: this machine is the host, playing faction 1; human factions=06 "
                       f"alive=0F; uimod {ver.VERSION}; Thinker: none (the network game goes on)")
    assert C.GOESON.search(goes_on)
    assert cmp_ == "[uimod] netsync: turn 31 engine checksum vs faction 2's: equal"
    assert totals == ("[uimod] netsync: turn 31 totals: bombard orders 0 (0 shown) digest 00000000; bombard decisions 0 "
                      "(0 shown) digest 00000000; combat reveals 0 (0 shown) digest 00000000; resynchs 0 (0 shown) "
                      "digest 00000000")
    assert C.TOTALS.search(totals)
    assert parsed(end)["point"] == "end"
    assert g.named("do_checksums") == [("do_checksums", 1), ("do_checksums", 4), ("do_checksums", 0)]


def test_first_difference_dumps_once_per_session(nbuild):
    g = Net(nbuild, server=False)
    _world(g)
    g.w32(A.CURRENT_TURN, 40)
    g.call("WrapDoChecksums", 1)
    g.call("WrapDoChecksums", 4)
    theirs = list(g.master)
    theirs[3] = 0x55
    g.remote(2, theirs)
    g.lines()
    g.log.clear()
    g.call("WrapDoChecksums", 0)
    out = g.lines()
    assert out[0] == "[uimod] netsync: turn 40 engine checksum vs faction 2's: DIFFERS (mine/theirs: vehicles 4/55)"
    assert out[1].startswith("[uimod] netsync: turn 40 unit dump (one-shot: the first checksum difference this "
                             "session, against faction 2's): 3 units")
    units = [C.UNIT.search(x) for x in out[2:5]]
    assert [u.group(2) for u in units] == ["0", "1", "2"]
    assert units[0].group(3).startswith("owner=1 unit=2 at 3,3 state=00000008 flags=0000 order=0")
    assert C.TOTALS.search(out[5]) and C.GOESON.search(out[6]) and parsed(out[7])["point"] == "end"
    g.log.clear()
    g.call("WrapDoChecksums", 4)
    g.call("WrapDoChecksums", 0)
    assert not [x for x in g.lines() if "unit dump" in x or C.UNIT.search(x)], "one dump per session"
    g.log.clear()
    g.call("WrapDoChecksums", 1)                    # a new session (a reload): it may dump again
    g.call("WrapDoChecksums", 4)
    g.call("WrapDoChecksums", 0)
    assert any("unit dump" in x for x in g.lines())


def test_no_compare_before_a_checksum_of_this_session(nbuild):
    g = Net(nbuild)
    g.remote(2, [5] * 21)
    g.call("WrapDoChecksums", 1)
    g.call("WrapDoChecksums", 0)                    # a load: the first turn has no upkeep
    assert not [x for x in g.lines() if "vs faction" in x]


def test_single_player_writes_nothing_and_passes_through(nbuild):
    g = Net(nbuild)
    g.w32(A.MP, 0)
    for w in (1, 4, 0, 2):
        g.call("WrapDoChecksums", w)
    assert g.lines() == [] and g.named("do_checksums") == [("do_checksums", w) for w in (1, 4, 0, 2)]


# ---- HookSynch -----------------------------------------------------------------------------------------------------

def synch(g: Net, type_: int, id_: int, ret: int):
    from unicorn import x86_const as R
    args = (type_, id_, 0, 0, 0, 1, 0x2101)
    esp = A.STACK_TOP - 4 * 8
    g.uc.mem_write(esp, struct.pack("<I7i", ret, *args))
    g.uc.reg_write(R.UC_X86_REG_ESP, esp)
    g.uc.reg_write(R.UC_X86_REG_ECX, DAEMON)
    for reg, v in A.CALLEE_SAVED.items():
        g.uc.reg_write(getattr(R, f"UC_X86_REG_{reg.upper()}"), v)
    g.uc.emu_start(g.nsyms["HookSynch"], A.SENT, count=200_000)
    assert g.error is None, g.error
    assert g.uc.reg_read(R.UC_X86_REG_ESP) == esp + 32
    for reg, v in A.CALLEE_SAVED.items():
        assert g.uc.reg_read(getattr(R, f"UC_X86_REG_{reg.upper()}")) == v, reg
    assert g.named("synch")[-1] == ("synch", DAEMON, ret, args), "ecx, the return or an argument did not reach the original"


@pytest.mark.parametrize("ret,written", [(ENGINE_RESYNCH_RET, True), (0x529B48, True), (0x529B49, False),
                                         (0x52982B, False), (ROUTINE_RET, False), (T_BASE + 0x67020, True),
                                         (T_BASE + 0x674B6, True), (T_BASE + 0x674B7, False), (T_BASE + 0xB7E17, False)])
def test_only_the_resynch_switch_is_written(nbuild, ret, written):
    g = Net(nbuild)
    g.w32(A.CURRENT_TURN, 12)
    synch(g, 37, 0, ret)
    out = g.lines("turn 12 resynch sent")
    if written:
        assert out == ["[uimod] netsync: turn 12 resynch sent #1: VEHICLES (type 37, id 0) -- the host repairs a "
                       "machine whose checksum differed"]
        assert C.EVENT.search(out[0]).group(2) == "resynch sent"
    else:
        assert out == []


def test_resynch_lines_are_numbered_and_counted(nbuild):
    g = Net(nbuild)
    g.w32(A.CURRENT_TURN, 3)
    for k in range(3):
        synch(g, 0x10000 + 48, k, ENGINE_RESYNCH_RET)     # the int16 parameter: the high word is junk
    synch(g, 17, 0, ROUTINE_RET)
    out = g.lines("turn 3 resynch sent")
    assert [x.split(": ", 2)[1] for x in out] == ["turn 3 resynch sent #1", "turn 3 resynch sent #2", "turn 3 resynch sent #3"]
    assert out[0].endswith("MAP section (type 48, id 0) -- the host repairs a machine whose checksum differed")
    g.call("WrapDoChecksums", 0)
    totals = next(x for x in g.lines() if "totals" in x)
    assert "resynchs 3 (3 shown)" in totals


def test_no_synch_line_in_single_player(nbuild):
    g = Net(nbuild)
    g.w32(A.MP, 0)
    synch(g, 37, 0, ENGINE_RESYNCH_RET)
    assert g.lines() == []


# ---- the per-faction wrappers and the bombard order --------------------------------------------------------------

@pytest.mark.parametrize("fn,fake,point", [("WrapFactionUpkeep", "upkeep", "upkeep"), ("WrapEnemyTurn", "enemy_turn", "ai")])
def test_per_faction_points(nbuild, fn, fake, point):
    g = Net(nbuild)
    _world(g)
    g.w32(A.CURRENT_TURN, 8)
    assert g.call(fn, 3) == 0x1203
    assert g.named(fake) == [(fake, 3, 0)], "the original runs first, before any line"
    (line,) = g.lines()
    p = parsed(line)
    assert (p["turn"], p["point"]) == (8, f"{point} 3")
    assert "map" not in p and "tiles" not in p, "a per-faction point walks no map"
    ref = g.fp_ref(full=False)
    assert {k: p[k] for k in ref} == ref
    g.w32(A.MP, 0)
    g.log.clear()
    assert g.call(fn, 5) == 0x1205 and g.lines() == []


def test_the_bombard_order(nbuild):
    g = Net(nbuild)
    g.w32(A.CURRENT_TURN, 21)
    firer = g.veh(5, 5, 3, A.U_ARTY)
    g.call("WrapActionDestroy", firer, 0, 7, 6)
    assert g.named("action_destroy") == [("action_destroy", firer, 0, 7, 6)]
    assert g.lines("turn 21 bombard order") == [
        f"[uimod] netsync: turn 21 bombard order #1: firer {firer} (faction 3, AI) at 5,5 aims at 7,6 (item 0)"]
    g.w32(A.MP, 0)
    g.log.clear()
    g.call("WrapActionDestroy", firer, 2, 7, 6)
    assert g.lines() == [] and g.named("action_destroy")[-1] == ("action_destroy", firer, 2, 7, 6)


# ---- the bombard scan's decision line ------------------------------------------------------------------------------

def test_bombard_decisions_on_the_host(nbuild):
    g = Net(nbuild)
    g.humans(2)
    g.w32(A.CURRENT_TURN, 21)
    actor = g.veh(5, 5, 1, A.U_ARTY)                 # an AI firer
    hidden = g.veh(7, 5, 2, A.U_CLOAK_ARTY)          # a human's undetected cloaked artillery
    seen = g.veh(6, 6, 2, A.U_ARTY)
    g.war(1, 2)
    g.call("WrapUpkeepSend", 0x4303, 0, 0, 0, 0, 0)  # the host's first broadcast: its rules are in force
    g.flush()
    sent = [y for x in g.log for y in x.splitlines() if "settings mask sent" in y]
    assert len(sent) == 1 and C.MASK_SENT.search(sent[0])
    g.call("WrapUpkeepSend", 0x4303, 0, 0, 0, 0, 0)
    g.flush()
    assert len([y for x in g.log for y in x.splitlines() if "settings mask sent" in y]) == 1,         "logged when it changes, not every upkeep"
    assert g.call("BombardStackCheck", hidden, 15, -1, -1, -1, actor) == 0
    assert g.call("BombardStackCheck", seen, 15, -1, -1, -1, actor) == 7
    g.stack_ret = 0
    assert g.call("BombardStackCheck", seen, 15, -1, -1, -1, actor) == 0
    out = g.lines("turn 21 bombard #")
    head = f"firer {actor} (faction 1, AI) at 5,5; stack "
    assert out == [
        f"[uimod] netsync: turn 21 bombard #1: {head}{hidden} (faction 2) at 7,5: passed (hidden from the firer: "
        f"hidden_ai; the game alone would have picked it)",
        f"[uimod] netsync: turn 21 bombard #2: {head}{seen} (faction 2) at 6,6: picked (the scan stops here: this "
        f"stack answers the shot)",
        f"[uimod] netsync: turn 21 bombard #3: {head}{seen} (faction 2) at 6,6: passed (no artillery the scan counts)",
    ]
    assert all(C.EVENT.search(x).group(2) == "bombard" for x in out)
    assert len(g.named("stack_check")) == 3, "the original is asked once per stack"


def test_the_cap_and_the_totals_past_it(nbuild):
    g = Net(nbuild)
    g.w32(A.CURRENT_TURN, 5)
    actor = g.veh(5, 5, 1, A.U_ARTY)
    stack = g.veh(6, 5, 2, A.U_ARTY)
    g.war(1, 2)
    for _ in range(260):
        g.call("BombardStackCheck", stack, 15, -1, -1, -1, actor)
    shown = g.lines("turn 5 bombard #")
    assert len(shown) == 256 and shown[-1].startswith("[uimod] netsync: turn 5 bombard #256:")
    g.call("WrapDoChecksums", 0)
    totals = next(x for x in g.lines() if "totals" in x)
    body = shown[0].split(": ", 2)[2]
    assert f"bombard decisions 260 (256 shown) digest {(260 * text_hash(body)) & 0xFFFFFFFF:08X}" in totals


def test_an_event_after_the_end_is_not_numbered_twice(nbuild):
    g = Net(nbuild)
    g.w32(A.CURRENT_TURN, 5)
    actor = g.veh(5, 5, 1, A.U_ARTY)
    stack = g.veh(6, 5, 2, A.U_ARTY)
    g.war(1, 2)
    g.call("BombardStackCheck", stack, 15, -1, -1, -1, actor)
    g.call("WrapDoChecksums", 0)
    g.call("BombardStackCheck", stack, 15, -1, -1, -1, actor)     # before the next turn's upkeep
    nums = [x.split(": ", 2)[1] for x in g.lines("turn 5 bombard #")]
    assert nums == ["turn 5 bombard #1", "turn 5 bombard #2"]


def test_the_poll_writes_only_a_fuller_buffer_or_after_two_seconds(nbuild):
    """NetSyncFlush, the message-hook poll's write."""
    g = Net(nbuild)
    g.w32(A.CURRENT_TURN, 5)
    actor = g.veh(5, 5, 1, A.U_ARTY)
    stack = g.veh(6, 5, 2, A.U_ARTY)
    g.war(1, 2)
    g.call("BombardStackCheck", stack, 15, -1, -1, -1, actor)
    g.w32(g.nsyms["g_flushed"], 0)
    g.w32(g.nsyms["g_flushed"] + 4, 0)
    g.tick = 1000                                     # 1 s after the last write: kept
    g.poll()
    assert g.r32(g.nsyms["g_len"]) > 0 and not [x for x in g.log if "bombard" in x]
    g.tick = 2500                                     # 2.5 s: written
    g.poll()
    assert g.r32(g.nsyms["g_len"]) == 0 and [x for x in g.log if "bombard" in x]


def test_a_new_session_restarts_the_numbers(nbuild):
    g = Net(nbuild)
    g.w32(A.CURRENT_TURN, 5)
    actor = g.veh(5, 5, 1, A.U_ARTY)
    stack = g.veh(6, 5, 2, A.U_ARTY)
    g.war(1, 2)
    g.call("BombardStackCheck", stack, 15, -1, -1, -1, actor)
    g.call("WrapDoChecksums", 1)                    # a reload into the same turn
    g.call("BombardStackCheck", stack, 15, -1, -1, -1, actor)
    nums = [x.split(": ", 2)[1] for x in g.lines("turn 5 bombard #")]
    assert nums == ["turn 5 bombard #1", "turn 5 bombard #1"]


def test_no_bombard_line_in_single_player(nbuild):
    g = Net(nbuild)
    g.w32(A.MP, 0)
    actor = g.veh(5, 5, 1, A.U_ARTY)
    stack = g.veh(7, 5, 2, A.U_ARTY)
    g.war(1, 2)
    assert g.call("BombardStackCheck", stack, 15, -1, -1, -1, actor) == 7
    assert g.lines() == []


# ---- round 3 of the audit (2026-11-27) ------------------------------------------------------------------------------

def _reveal_digest(nbuild, defender_human, before):
    g = Net(nbuild)
    g.w32(A.CURRENT_TURN, 9)
    if defender_human:
        g.humans(1, 2)                                     # the defender (faction 2) is human
    else:
        g.humans(1)
    atk = g.veh(5, 6, 3, A.U_CLOAK_ARTY, vis=before << 2)
    g.battle = (atk, 2, 0x04, None)
    g.call("WrapBattleFight2", atk, 2, 6, 6, 0, 1, 0)
    g.call("WrapDoChecksums", 0)
    out = g.lines()
    rev = next(x for x in out if "combat reveal #" in x)
    tot = next(x for x in out if " totals: " in x)
    return rev, tot


def test_a_human_defenders_reveal_digest_blanks_their_own_bits(nbuild):
    """The tool compares a human defender's before / after bits apart (their own view): the totals must not hold
    them, or a healthy game fails on the digest (audit round 3, both reviewers)."""
    r0, t0 = _reveal_digest(nbuild, True, 0)
    r1, t1 = _reveal_digest(nbuild, True, 1)
    assert "before=0" in r0 and "before=1" in r1
    assert t0 == t1, "the digest holds no human-view bit"
    a0, s0 = _reveal_digest(nbuild, False, 0)
    a1, s1 = _reveal_digest(nbuild, False, 1)
    assert s0 != s1, "an AI defender's bits are in the digest"
    body = a0.split(": ", 2)[2]
    part = next(m for m in C.TOTAL_PART.finditer(s0.split(" totals: ")[1]) if m.group(1) == "combat reveals")
    assert (part.group(2), part.group(3), part.group(4)) == ("1", "1", f"{text_hash(body):08X}")


def test_the_real_lines_match_the_tools_patterns(nbuild):
    """Every pattern the tool reads a field with, against the DLL's own output (not only synthetic lines)."""
    g = Net(nbuild)
    g.w32(A.CURRENT_TURN, 9)
    atk = g.veh(5, 6, 3, A.U_CLOAK_ARTY)
    g.battle = (atk, 2, 0x04, None)
    g.call("WrapBattleFight2", atk, 2, 6, 6, 0, 1, 0)
    g.call("WrapDoChecksums", 4)
    g.call("WrapDoChecksums", 0)
    out = g.lines()
    rev = next(x for x in out if "combat reveal #" in x)
    assert C.DEFENDER.search(rev).groups() == ("2", "human")
    assert C.BITS.search(rev).groups() == ("0", "1", "1")
    tot = next(x for x in out if " totals: " in x)
    assert [m.group(1) for m in C.TOTAL_PART.finditer(C.TOTALS.search(tot).group(2))] == [
        "bombard orders", "bombard decisions", "combat reveals", "resynchs"]
    hid = C.HIDDEN.search(next(x for x in out if "hidden units" in x)).group(2).split()
    assert [C.HIDDEN_ONE.match(t).groups() for t in hid] == [(str(atk), "3", "04")]
    goes = next(x for x in out if "goes on" in x)
    assert C.GOESON.search(goes).group(4) == "06"



def test_the_dump_head_and_install_lines_match_the_tools_patterns(nbuild):
    """The dump header executed; the two install lines (written at Init, not executed here) by their format strings."""
    g = Net(nbuild, server=False)
    _world(g)
    g.w32(A.CURRENT_TURN, 40)
    g.call("WrapDoChecksums", 1)
    g.call("WrapDoChecksums", 4)
    theirs = list(g.master)
    theirs[3] = 0x55
    g.remote(2, theirs)
    g.call("WrapDoChecksums", 0)
    head = next(x for x in g.lines() if "unit dump" in x)
    assert C.DUMP_HEAD.search(head) and C.DUMP_HEAD.search(head).group(1) == "40"
    ns = (SRC / "netsync.cpp").read_text(encoding="utf-8")
    ts = (SRC / "thinkeraivis.cpp").read_text(encoding="utf-8")
    assert '"[uimod] netsync: network-game sync lines: checksum points %s, resynch lines %s%s\\n"' in ns
    assert C.INSTALL.search("[uimod] netsync: network-game sync lines: checksum points installed, resynch lines installed")
    assert '"[uimod] thinker: network-game sync lines: upkeep points %s, ai points %s, resynch callers %s, bombard orders "' in ts
    assert C.INSTALL.search("[uimod] thinker: network-game sync lines: upkeep points installed, ai points installed")
    assert '"[uimod] thinker: network-game sync lines: NOT installed (not the supported Thinker "' in ts


# ---- [UIMod] DebugLog off (owner 2026-11-28): no line, and no work past the flag --------------------------------------

def _game_reads(g: Net):
    """Every emulated data read of the game's memory (its globals, the map, the units) from now on."""
    from unicorn import UC_HOOK_MEM_READ
    reads = []
    for lo, size in ((A.GAME_LO, A.GAME_HI - A.GAME_LO), (A.TILES, 0x100000), (A.VEHS, 0x100000)):
        g.uc.hook_add(UC_HOOK_MEM_READ, lambda uc, access, addr, size, value, _: reads.append(addr),
                      begin=lo, end=lo + size - 1)
    return reads


def test_debuglog_off_a_network_turn_writes_nothing_and_reads_no_game_state(nbuild):
    """Every hook a network turn runs, with the flag off: each original gets its arguments and its answer passes
    back, no line is buffered or written, and no game memory is read (no fingerprint, no checksum copy, no unit walk).
    The one read allowed is Thinker's own displaced instruction in the reveal stub (the old visibility byte), which
    the stub runs whatever netsync does with it (and which is not installed with DebugLog off)."""
    g = Net(nbuild, debuglog=False)
    _world(g)
    g.w32(A.CURRENT_TURN, 7)
    firer = g.veh(5, 5, 3, A.U_ARTY)
    atk = g.veh(5, 6, 3, A.U_CLOAK_ARTY)
    g.battle = (atk, 1, 0x02, None)
    reads = _game_reads(g)
    g.call("WrapDoChecksums", 1)
    for f in (0, 1, 2, 3):
        assert g.call("WrapFactionUpkeep", f) == 0x1200 + f
    assert g.call("WrapEnemyTurn", 3) == 0x1203
    g.call("WrapActionDestroy", firer, 0, 7, 6)
    synch(g, 37, 0, ENGINE_RESYNCH_RET)
    assert g.call("WrapBattleFight2", atk, 2, 6, 6, 0, 1, 0) == 0x77
    g.call("WrapDoChecksums", 4)
    theirs = list(g.master)
    theirs[3] = 0x55
    g.remote(2, theirs)
    g.call("WrapDoChecksums", 0)
    g.poll()
    assert g.named("do_checksums") == [("do_checksums", 1), ("do_checksums", 4), ("do_checksums", 0)]
    assert [c[:2] for c in g.named("upkeep")] == [("upkeep", f) for f in (0, 1, 2, 3)]
    assert [c[:2] for c in g.named("enemy_turn")] == [("enemy_turn", 3)]
    assert g.named("action_destroy") == [("action_destroy", firer, 0, 7, 6)]
    assert g.named("battle") == [("battle", atk, 2, 6, 6, 0, 1, 0)]
    assert g.depth_at_battle == 0, "the battle wrapper passes straight through (no nesting kept)"
    assert g.vis(atk) == 0x02, "the reveal store is still made"
    assert g.r32(g.nsyms["g_len"]) == 0 and g.log == [] and g.lines() == []
    stub_read = A.VEHS + atk * A.VEH_SIZE + A.V_VIS
    assert [hex(a) for a in reads if a != stub_read] == []
    assert g.uc.mem_read(g.nsyms["g_haveMaster"], 1) == b"\x00", "no checksum kept for a compare"


def test_debuglog_off_the_reveal_and_the_bombard_scan_write_nothing(nbuild):
    """The two entries other code calls whatever is installed (the reveal through the stub, the bombard scan's
    decision from aivis.cpp): with the flag off, no line; the scan's answers are its own."""
    g = Net(nbuild, debuglog=False)
    g.humans(2)
    g.w32(A.CURRENT_TURN, 21)
    atk = g.veh(5, 6, 3, A.U_CLOAK_ARTY)
    bare_reveal(g, atk, 1, 0x02)
    actor = g.veh(5, 5, 1, A.U_ARTY)
    hidden = g.veh(7, 5, 2, A.U_CLOAK_ARTY)
    seen = g.veh(6, 6, 2, A.U_ARTY)
    g.war(1, 2)
    g.call("WrapUpkeepSend", 0x4303, 0, 0, 0, 0, 0)
    assert g.call("BombardStackCheck", hidden, 15, -1, -1, -1, actor) == 0
    assert g.call("BombardStackCheck", seen, 15, -1, -1, -1, actor) == 7
    assert g.lines("turn 21") == [], "no reveal or bombard line"
    # the host's settings-mask line is not a sync line: it is written either way (section 10 reads it)
    g.flush()
    sent = [y for x in g.log for y in x.splitlines() if "settings mask sent" in y]
    assert len(sent) == 1 and C.MASK_SENT.search(sent[0])


def test_debuglog_on_is_the_default_of_these_tests_and_writes_the_turn(nbuild):
    """The other tests run with the flag on (what NetSyncOn sets from DebugLog=1); the same turn then writes."""
    g = Net(nbuild)
    assert g.uc.mem_read(g.nsyms["g_on"], 1) == b"\x01"
    _world(g)
    g.w32(A.CURRENT_TURN, 7)
    g.call("WrapDoChecksums", 1)
    g.call("WrapFactionUpkeep", 0)
    g.call("WrapDoChecksums", 4)
    g.call("WrapDoChecksums", 0)
    out = g.lines()
    assert [C.FP.search(x).group(2) for x in out if C.FP.search(x)] == ["start", "upkeep 0", "checksum", "end"]
    assert any("network game at turn 7" in x for x in out)
    assert any("engine checksum:" in x for x in out) and any("totals" in x for x in out)


@pytest.mark.parametrize("debuglog", [0, 1])
def test_the_installer_reads_debuglog_and_with_it_off_touches_nothing(nbuild, debuglog):
    """InstallThinkerNetSync executed (InstallNetSync is inlined into Init by LTCG; both start at the same
    NetSyncOn), with thinker.dll reported loaded and the fake ini answering DebugLog=0 or 1. Off: the exe path and the
    ini key are its only calls (no module lookup, no VirtualAlloc / VirtualProtect, no line) and the flag stays 0.
    On: it goes past the flag (its next call is one this harness does not model: proof the run is not empty)."""
    g = Net(nbuild)
    g.uc.mem_write(g.nsyms["g_on"], b"\x00")
    g.uc.mem_write(nbuild[0][5], b"\x01\x01")            # thinkerversion.cpp's Detected: decided, found
    g.ini_debuglog = debuglog
    g.syms["InstallThinkerNetSync"] = _sym(g.nsyms, "InstallThinkerNetSync", "?InstallThinkerNetSync@@YAXXZ")
    if not debuglog:
        g.call("InstallThinkerNetSync")
        assert "GetPrivateProfileIntA" in g.imports and set(g.imports) <= {"GetModuleFileNameA", "GetPrivateProfileIntA",
                                                                           "lstrcpyA"}, g.imports
        assert g.uc.mem_read(g.nsyms["g_on"], 1) == b"\x00"
        assert g.log == [] and g.r32(g.nsyms["g_len"]) == 0
    else:
        # past the flag: thinkerversion.cpp's one-time detection (ThinkerRange), which this harness does not model
        with pytest.raises(AssertionError, match=r"unexpected import call: InitOnceExecuteOnce\n"):
            g.call("InstallThinkerNetSync")
        assert "GetPrivateProfileIntA" in g.imports
        assert g.imports.index("GetPrivateProfileIntA") < g.imports.index("InitOnceExecuteOnce")
        assert g.uc.mem_read(g.nsyms["g_on"], 1) == b"\x01"
