r"""Longevity's route-finder rules EXECUTED inside Thinker 5.6.2's own route-finder: the official thinker.dll's REAL
Path_find, Path_move and Path_zoc_path bytes run under Unicorn on test_artillery_101_exec.py's fake game (its Game: fake
engine memory, the built uimod.dll and its PDB), once as Thinker has them and once after uimod's own install
(thinkeraivis.cpp InstallThinkerRoute, run from the built DLL: its byte checks, its three occupancy stubs and its
Path_zoc_path detour, written into the emulated thinker.dll).

Thinker 5.6.2 replaces the engine's Path::find / Path::move / Path::zoc_path at every engine caller, so the engine-side
route sites (aivis.cpp) would never run under it; owner 2026-12-20 (retarget package 1): the same rules are carried into
Thinker's code. What each case checks is the rule the engine-side tests hold (test_artillery_101_exec.py: PathTileHidden,
the route-finder's zoc_path cases):
  * a stack hidden from the pathing faction on the straight route: the route runs into it (the discovery is then
    order_veh's), where Thinker's own code bends around it;
  * a visible stack, a mixed stack, or one in a network game whose host has not sent the rule: the route bends, as Thinker's;
  * a pact partner's stack and the mover's own units: passable, by Thinker's own rule, with or without the stubs;
  * a human mover: always in single player, host bit 1 in a network game; an AI mover: the setting (bit 0);
  * Path_zoc_path for an AI pather: a human's unseen cloaked unit exerts no zone of control on its route under the
    setting with bit 10 in force (the owner rule's AI branch), as the engine's hook answers.
Each of Path_find's two stubs is shown to be the one that decides its own case: the other site's original bytes put back,
the route is as with both.

Thinker's own leaves (mapsq, wrap, map_range, is_ocean, is_human, its veh_at, zoc_sea, ...) run as they are; four of
its functions that read game state this fake has no model of are answered here (mod_hex_cost: 1, so a step costs the
same everywhere; has_abil: none; veh_speed: 3; veh_skip: recorded), and the engine's speed_proto, goody_at and
do_all_non_input through Thinker's own pointers. The DLL is the pinned official build (MD5 checked), loaded at its
preferred base; Thinker's two pointers to the engine's unit array are aimed at the fake's array (the fake keeps its
units where uimod.dll reads them). Offsets come from the generated thinker_pin.h, never from this file, except those four
leaves, which are checked to be callees of the two functions.

Cost: one fresh machine per route asked (the uimod image and thinker.dll, ~2 MB, written into it; the PDB is read once
per worker by the module fixture, ~2 s), a few hundred thousand emulated instructions per route: about 0.1 s a machine,
so 0.1 to 0.4 s a case.
"""
from __future__ import annotations

import hashlib
import re
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "scripts"))
import test_artillery_101_exec as A  # noqa: E402
import thinker_pin_truth as PT       # noqa: E402

SRC = ROOT / "src" / "uimod" / "src"
TDLL = ROOT / "refs" / "thinker-release" / "v5.6.2" / "thinker.dll"
PIN_MD5 = "6c3ef39050ab26c22a3d3db8943cdd77"
TBASE = 0x71300000                       # thinker.dll's preferred base (no relocation needed there)

# Thinker functions answered here (5.6.2 RVAs; each checked to be a direct callee of Path_find or Path_move)
T_FAKES = {0x76900: "mod_hex_cost", 0xC1F40: "has_abil", 0xC3360: "veh_speed", 0xC5FD0: "veh_skip"}
T_VEHS_CELLS = (0x1219F4, 0x124E3C)      # .data / .rdata dwords holding the engine's Vehs (0x952828): see the fixture
T_MEMSET_IAT = 0x1D44E8                  # msvcrt memset's IAT slot (Path_find clears its cost table)
# engine functions Thinker calls through its own pointers
E_SPEED_PROTO, E_GOODY_AT, E_DO_ALL_NON_INPUT = 0x5C13B0, 0x592140, 0x5FCB20
MAPWIN_PTR = 0x7D3C3C                    # MapWinPtr[0]: Path_find reads ->DrawFlags
MAP_AREA_TILES = 0x949884                # *MapAreaTiles: the size of Path's tables
ENGINE_FIND_SITE, ENGINE_MOVE_SITE = 0x467695, 0x517B6D   # where Thinker's patch_setup writes its two functions

POOL, POOL_SIZE = 0x06000000, 0x10000    # VirtualAlloc's answers (the zoc_path trampoline)
PATHS = 0x07000000                       # a Path object and its three tables
TIMPS = 0x00307000                       # thinker.dll's import stubs
MAPWIN = 0x07100000

LAND, OCEAN = 0x60, 0x20
NOWHERE = 0xFF                           # a tile's territory owner: none


def _skip_e2e(msg: str) -> None:
    import os
    if os.environ.get("LONGEVITY_REQUIRE_E2E"):
        pytest.fail(msg + " -- LONGEVITY_REQUIRE_E2E is set, so this is a failure, not a skip.")
    pytest.skip(msg)


@pytest.fixture(scope="module")
def rbuild():
    pefile = pytest.importorskip("pefile")
    pytest.importorskip("unicorn")
    from pdbsyms import Pdb, image_symbols
    if not A.DLL.exists() or not A.PDB.exists():
        _skip_e2e("uimod.dll / uimod.pdb not built (src\\uimod\\build.bat)")
    if not TDLL.exists():
        _skip_e2e(f"{TDLL.relative_to(ROOT)} not present")
    newest = max((SRC / n).stat().st_mtime for n in ("aivis.cpp", "aivis.h", "thinkeraivis.cpp", "thinker_pin.h"))
    assert A.DLL.stat().st_mtime >= newest, "uimod.dll is older than its sources: rebuild before trusting these tests"
    raw = TDLL.read_bytes()
    assert hashlib.md5(raw).hexdigest() == PIN_MD5, "not the pinned official Thinker 5.6.2"
    pe = pefile.PE(str(A.DLL))
    cv = [d.struct for d in pe.DIRECTORY_ENTRY_DEBUG if d.struct.Type == 2][0]
    rsds = pe.__data__[cv.PointerToRawData:cv.PointerToRawData + 24]
    assert rsds[:4] == b"RSDS" and Pdb(A.PDB).guid() == rsds[4:20], "uimod.pdb is not the PDB of this uimod.dll"
    syms = image_symbols(A.PDB, A.DLL, "\\aivis.obj")
    tsyms = image_symbols(A.PDB, A.DLL, "\\thinkeraivis.obj")
    thinker_state = image_symbols(A.PDB, A.DLL, "\\thinkerversion.obj")["g"]
    log = image_symbols(A.PDB, A.DLL, "\\init.obj")["UimodLog"]
    nsy = image_symbols(A.PDB, A.DLL, "\\netsync.obj")
    imports = {imp.address: imp.name.decode() for e in pe.DIRECTORY_ENTRY_IMPORT for imp in e.imports if imp.name}
    base = (pe.OPTIONAL_HEADER.ImageBase, bytes(pe.get_memory_mapped_image()), syms, tsyms, imports, thinker_state,
            {"g_log": nsy["g_log"], "g_on": nsy["g_on"]})
    tpe = pefile.PE(data=raw)
    assert tpe.OPTIONAL_HEADER.ImageBase == TBASE
    timg = bytes(tpe.get_memory_mapped_image())
    pin = PT.parse_header((SRC / "thinker_pin.h").read_text(encoding="utf-8"))
    # the answered leaves are what this test says they are: direct callees of Path_find / Path_move in this build
    import thinker_image as TI
    im = TI.load_bytes(raw, TDLL)
    callees = set(im.callees(pin["aivis.kThinkerPathFind"])) | set(im.callees(pin["aivis.kThinkerPathMove"]))
    assert set(T_FAKES) <= callees, sorted(hex(x) for x in set(T_FAKES) - callees)
    assert all(im.u32(c) == A.ENGINE_VEHS for c in T_VEHS_CELLS) and \
        sorted(im.cells_holding(A.ENGINE_VEHS, (".data", ".rdata"))) == sorted(T_VEHS_CELLS)
    return base, log, timg, pin


class Route(A.Game):
    """The fake game with the official thinker.dll mapped, a pinned Thinker as uimod sees it, and a Path object."""

    def __init__(self, rb, *, checkbox=1):
        base, self.log_fn, timg, self.pin = rb
        super().__init__(base)
        from unicorn import UC_HOOK_CODE
        uc = self.uc
        uc.mem_map(TBASE, (len(timg) + 0xFFF) & ~0xFFF)
        uc.mem_write(TBASE, timg)
        for lo, size in ((POOL, POOL_SIZE), (PATHS, 0x10000), (TIMPS, 0x1000), (MAPWIN, 0x40000)):
            uc.mem_map(lo, size)
        self.pool = POOL
        for c in T_VEHS_CELLS:
            self.w32(TBASE + c, A.VEHS)
        self.w32(TBASE + T_MEMSET_IAT, TIMPS)
        uc.hook_add(UC_HOOK_CODE, self._timp, begin=TIMPS, end=TIMPS + 0x10)
        for rva in T_FAKES:
            uc.hook_add(UC_HOOK_CODE, self._tfake, begin=TBASE + rva, end=TBASE + rva)
        uc.hook_add(UC_HOOK_CODE, self._uimodlog, begin=self.log_fn, end=self.log_fn)
        from unicorn import UC_HOOK_MEM_INVALID
        uc.hook_add(UC_HOOK_MEM_INVALID, self._bad_mem)
        self.w32(MAPWIN_PTR, MAPWIN)
        self.lines: list[str] = []
        self.skipped: list[int] = []
        # how often execution reached each of uimod's four route hooks (ran): counted from the first instruction on
        self.hook_syms = {"thinkeraivis": self.tsyms, "aivis": self.syms}
        self.hits = {}
        for name in ROUTE_HOOKS:
            self.hits[name] = 0
            uc.hook_add(UC_HOOK_CODE, self._hit, name, begin=self.tsyms[name], end=self.tsyms[name])
        self.protects, self.fail_protect = 0, 0         # fail_protect = n: the n-th code write's VirtualProtect fails
        # a pinned Thinker, as thinkerversion.cpp's detection decides it (Detected{decided, found, readable, test, stamp,
        # size, lo, hi, state = Pin})
        uc.mem_write(self.thinker_state, struct.pack("<4BIIIIi", 1, 1, 1, 0, 0x6B27F51E, 0x1E4000, TBASE,
                                                     TBASE + 0x1E4000, 1))
        self.dll(g_thinkerHalf=1, g_zocOk=1, g_thinkerZocOk=1, g_local=checkbox)
        # the map: land, no territory
        for x in range(A.MAP_W):
            for y in range(A.MAP_H):
                if (x + y) % 2 == 0:
                    sq = self.tile(x, y)
                    uc.mem_write(sq, bytes([LAND]))
                    uc.mem_write(sq + 7, bytes([NOWHERE]))
        # a Path object: mapTable (4 bytes a tile), xTable, yTable (2 each)
        tiles = A.MAP_W * A.MAP_H // 2
        uc.mem_write(PATHS, struct.pack("<3I8i", PATHS + 0x100, PATHS + 0x100 + 4 * tiles, PATHS + 0x100 + 6 * tiles,
                                        0, 0, -1, -1, -1, 0, 0, 0))
        self.w32(MAP_AREA_TILES, tiles)

    def _hit(self, uc, addr, size, name):
        self.hits[name] += 1

    def ran(self, obj, symbol):
        """How often execution reached `symbol` of the built DLL's `obj` (its address comes from the DLL's own
        symbols). test_thinker_bypassed_hooks.py ties a bypassed engine-side route hook's account to the test that
        asks this about the hook standing in for it inside Thinker's route-finder."""
        at = self.hook_syms[obj][symbol]
        return self.hits[next(n for n in ROUTE_HOOKS if self.tsyms[n] == at)]

    # ---- the world ----
    def ocean(self, *squares):
        for x, y in squares:
            self.uc.mem_write(self.tile(x, y), bytes([OCEAN]))

    def land_only(self, squares):
        """Ocean everywhere but `squares`."""
        keep = set(squares)
        for x in range(A.MAP_W):
            for y in range(A.MAP_H):
                if (x + y) % 2 == 0:
                    self.uc.mem_write(self.tile(x, y), bytes([LAND if (x, y) in keep else OCEAN]))

    def stack(self, at, owner, units=(A.U_CLOAK_ARTY,), seen_by=()):
        vis = sum(1 << f for f in seen_by)
        for u in units:
            self.veh(*at, owner, u, vis=vis)
        sq = self.tile(*at)
        self.uc.mem_write(sq + 2, bytes([owner]))
        self.w32(sq + A.M_ITEMS, self.r32(sq + A.M_ITEMS) | 2)

    # ---- uimod's install, as InstallThinkerAiVis reaches it ----
    def hosts(self):
        """The engine's two route-finder calls hold Thinker's writes."""
        for site, fn in ((ENGINE_FIND_SITE, self.pin["aivis.kThinkerPathFind"]),
                         (ENGINE_MOVE_SITE, self.pin["aivis.kThinkerPathMove"])):
            self.uc.mem_write(site, b"\xE8" + struct.pack("<i", TBASE + fn - (site + 5)))

    def install(self, zoc_ports=1, mutant=None):
        """thinker.dll's engine hosts hold Thinker's writes; then the built DLL's own two route installs run. `mutant`
        (STUB_MUTANTS) then changes one instruction of a stub."""
        self.hosts()
        self.w32(self.tsyms["g_base"], TBASE)
        # Thinker's zoc_* ports detoured or not (InstallThinkerAiVis' zoc_sea trampoline, the last of the three)
        self.w32(self.tsyms["g_zocSeaTramp"], A.F_ZOC if zoc_ports else 0)
        self.call("InstallThinkerRoute", thinker=True)
        self.call("InstallThinkerZocPath", thinker=True)
        if mutant:
            stub, old, new = STUB_MUTANTS[mutant]
            at = self.tsyms[stub]
            code = bytes(self.uc.mem_read(at, 0x40)).split(b"\xCC\xCC")[0]       # (int3 padding ends the stub)
            assert code.count(bytes.fromhex(old)) == 1, (mutant, code.hex())
            self.uc.mem_write(at + code.index(bytes.fromhex(old)), bytes.fromhex(new))

    def restore(self, key: str):
        """Put back the original bytes of one occupancy site (its byte check's witness; the other stubs stay)."""
        hexs = next(x["bytes"] for x in self.pin["aivis.BytesAtT"] if x["rva"] == self.pin[key])
        self.uc.mem_write(TBASE + self.pin[key], bytes.fromhex(hexs.replace(" ", "")))

    # ---- calling Thinker's functions (thiscall: ecx = the Path, the callee pops its stack arguments) ----
    def tcall(self, rva, *args, ecx=PATHS):
        from unicorn import x86_const as R
        esp = A.STACK_TOP - 4 * (len(args) + 1)
        self.uc.mem_write(esp, struct.pack(f"<I{len(args)}i", A.SENT, *args))
        self.uc.reg_write(R.UC_X86_REG_ESP, esp)
        self.uc.reg_write(R.UC_X86_REG_ECX, ecx)
        for reg, v in A.CALLEE_SAVED.items():
            self.uc.reg_write(getattr(R, f"UC_X86_REG_{reg.upper()}"), v)
        from unicorn import UcError
        try:
            self.uc.emu_start(TBASE + rva, A.SENT, count=5_000_000)
        except UcError as e:
            raise AssertionError(self.error or str(e)) from None
        assert self.error is None, self.error
        assert self.uc.reg_read(R.UC_X86_REG_EIP) == A.SENT, "did not return (instruction budget spent)"
        assert self.uc.reg_read(R.UC_X86_REG_ESP) == esp + 4 + 4 * len(args), "unbalanced stack (not thiscall?)"
        for reg, v in A.CALLEE_SAVED.items():
            assert self.uc.reg_read(getattr(R, f"UC_X86_REG_{reg.upper()}")) == v, f"{reg} not preserved"
        r = self.uc.reg_read(R.UC_X86_REG_EAX)
        return r - (1 << 32) if r >= 1 << 31 else r

    def path_find(self, x1, y1, x2, y2, faction, unit=A.U_PLAIN, flags=0, cached=False):
        if not cached:
            self.w32(PATHS + 0x18, 0xFFFFFFFF)      # Path.xDst = -1: a fresh search (Thinker caches one per destination)
        return self.tcall(self.pin["aivis.kThinkerPathFind"], x1, y1, x2, y2, unit, faction, flags, -1)

    def path_move(self, veh, faction):
        return self.tcall(self.pin["aivis.kThinkerPathMove"], veh, faction)

    def zoc_path(self, x, y, faction):
        return self.tcall(self.pin["aivis.kThinkerZocPath"], x, y, faction)

    # ---- fakes ----
    def _bad_mem(self, uc, access, addr, size, value, _):
        from unicorn.x86_const import UC_X86_REG_EIP
        eip = uc.reg_read(UC_X86_REG_EIP)
        where = f"thinker.dll+{eip - TBASE:#x}" if TBASE <= eip < TBASE + 0x1E4000 else f"{eip:#x}"
        self.error = f"unmapped access {addr:#x} ({size} bytes) at {where}"
        return False

    def _uimodlog(self, uc, addr, size, _):
        (p,) = self._args(uc, 1)
        raw = bytes(uc.mem_read(p, 2048))
        self.lines.append(raw[:raw.index(b"\0")].decode("latin-1"))
        return self._ret(uc, 0)

    def _timp(self, uc, addr, size, _):            # memset(dst, value, n)
        dst, v, n = self._args(uc, 3)
        uc.mem_write(dst, bytes([v & 0xFF]) * n)
        return self._ret(uc, dst)

    def _tfake(self, uc, addr, size, _):
        name = T_FAKES[addr - TBASE]
        if name == "mod_hex_cost":
            return self._ret(uc, 1)
        if name == "has_abil":
            return self._ret(uc, 0)
        if name == "veh_speed":
            return self._ret(uc, 3)
        (v,) = self._args(uc, 1)
        self.skipped.append(v)
        return self._ret(uc, 0)

    def _imp(self, uc, addr, size, data):
        from unicorn.x86_const import UC_X86_REG_ESP, UC_X86_REG_EAX, UC_X86_REG_EIP
        name = self.imp_names.get(addr)
        n = {"VirtualAlloc": 4, "VirtualProtect": 4, "FlushInstructionCache": 3, "GetCurrentProcess": 0}.get(name)
        if n is None:
            return super()._imp(uc, addr, size, data)
        esp = uc.reg_read(UC_X86_REG_ESP)
        ra = struct.unpack("<I", uc.mem_read(esp, 4))[0]
        args = struct.unpack(f"<{n}I", uc.mem_read(esp + 4, 4 * n)) if n else ()
        r = 1
        if name == "VirtualAlloc":
            r, self.pool = self.pool, self.pool + ((args[1] + 0xF) & ~0xF)
            assert self.pool <= POOL + POOL_SIZE
        elif name == "VirtualProtect":
            self.w32(args[3], 0x20)
            self.protects += 1
            r = 0 if self.fail_protect and self.protects == 2 * self.fail_protect - 1 else 1   # (two calls a write)
        elif name == "GetCurrentProcess":
            r = 0xFFFFFFFF
        uc.reg_write(UC_X86_REG_EAX, r)
        uc.reg_write(UC_X86_REG_ESP, esp + 4 + 4 * n)      # stdcall
        uc.reg_write(UC_X86_REG_EIP, ra)

    def _engine(self, uc, addr, size, data):
        if addr == E_SPEED_PROTO:
            return self._ret(uc, 3)
        if addr in (E_GOODY_AT, E_DO_ALL_NON_INPUT):
            return self._ret(uc, 0)
        return super()._engine(uc, addr, size, data)


EAST = 1                     # BaseOffset index 1: (+2, 0)
FROM, TO = (4, 10), (12, 10)
#: uimod's hooks inside Thinker's route-finder (thinkeraivis.cpp): the three occupancy stubs and the Path_zoc_path
#: detour's hook. Route.ran counts how often execution reached each.
ROUTE_HOOKS = ("StubPathFindOcc1T", "StubPathFindOcc2T", "StubPathMoveOccT", "HookThinkerZocPath")


def _world(rb, *, mover_human, owner_human=True, checkbox=1, diplo=A.TREATY, net=None):
    g = Route(rb, checkbox=checkbox)
    A._world(g, "war")
    g.diplo(1, 2, diplo)
    g.diplo(2, 1, diplo)
    g.humans(*([1] if mover_human else []) + ([2] if owner_human else []))
    g.veh_at_pick = "first"
    if net is not None:
        g.net(net)
    return g


# ---- Path_find: a stack next to the mover on the straight route (both of its occupancy tests decide this one) ------
FIND_CASES = {   # name: (world kwargs, stack kwargs, route with uimod's install: "straight" / "bends")
    "ai_mover_human_cloak": (dict(mover_human=False), dict(owner=2), "straight"),
    "ai_mover_checkbox_off": (dict(mover_human=False, checkbox=0), dict(owner=2), "bends"),
    "ai_mover_seen": (dict(mover_human=False), dict(owner=2, seen_by=(1,)), "bends"),
    "ai_mover_mixed_stack": (dict(mover_human=False), dict(owner=2, units=(A.U_CLOAK_ARTY, A.U_PLAIN)), "bends"),
    "ai_mover_net_client_bit0": (dict(mover_human=False, net=dict(server=False, mask=0x1)), dict(owner=2), "straight"),
    "ai_mover_net_client_no_bit0": (dict(mover_human=False, net=dict(server=False, mask=0x2)), dict(owner=2), "bends"),
    "human_mover_ai_cloak": (dict(mover_human=True, owner_human=False), dict(owner=2), "straight"),
    "human_mover_checkbox_off": (dict(mover_human=True, owner_human=False, checkbox=0), dict(owner=2), "straight"),
    "human_mover_seen": (dict(mover_human=True, owner_human=False), dict(owner=2, seen_by=(1,)), "bends"),
    "human_mover_net_client_bit1": (dict(mover_human=True, owner_human=False, net=dict(server=False, mask=0x2)),
                                    dict(owner=2), "straight"),
    "human_mover_net_client_no_bit1": (dict(mover_human=True, owner_human=False, net=dict(server=False, mask=0x1)),
                                       dict(owner=2), "bends"),
    "human_mover_net_host": (dict(mover_human=True, owner_human=False, net=dict(server=True)), dict(owner=2), "straight"),
}


@pytest.mark.parametrize("case", list(FIND_CASES))
def test_path_find_runs_into_a_stack_hidden_from_the_mover(rbuild, case):
    kw, skw, want = FIND_CASES[case]
    base = _world(rbuild, **kw)
    assert base.path_find(*FROM, *TO, 1) == EAST, "no stack: straight east"
    plain = _world(rbuild, **kw)
    plain.stack((6, 10), **skw)
    thinker_dir = plain.path_find(*FROM, *TO, 1)
    assert thinker_dir in (0, 2), "Thinker's own route bends around any non-pact stack, seen or not"
    g = _world(rbuild, **kw)
    g.stack((6, 10), **skw)
    g.install()
    assert g.path_find(*FROM, *TO, 1) == (EAST if want == "straight" else thinker_dir)
    n = g.counts().get((1, "kPath"), 0)
    assert (n > 0) == (want == "straight") and set(g.counts()) <= {(1, "kPath")}, "a stub counts each tile it opens"


@pytest.mark.parametrize("who", ["pact_hidden", "pact_seen", "own"])
@pytest.mark.parametrize("installed", [False, True])
def test_path_find_passes_a_pact_or_own_stack_either_way(rbuild, who, installed):
    """Passable by Thinker's own rule, with or without the stubs. Each stub runs before Thinker's pact test, as the
    engine-side stub runs before the engine's (the same PathTileHidden): a pact partner's stack hidden from the mover is
    opened -- and counted -- by the stub, a seen one by Thinker's rule; the mover's own units never reach the scan."""
    g = _world(rbuild, mover_human=False, diplo=A.PACT if who.startswith("pact") else A.TREATY)
    g.stack((6, 10), owner=1 if who == "own" else 2, seen_by=(1,) if who == "pact_seen" else ())
    if installed:
        g.install()
    assert g.path_find(*FROM, *TO, 1) == EAST
    opened = installed and who == "pact_hidden"
    assert bool(g.counts()) == opened and set(g.counts()) <= {(1, "kPath")}


@pytest.mark.parametrize("restored", ["aivis.kPathFindOcc1Site", "aivis.kPathFindOcc2Site"])
def test_path_find_next_to_the_mover_needs_both_stubs(rbuild, restored):
    """The search loop gives the tile its cost and the direction pick chooses it: with either site as Thinker has it,
    the route still bends."""
    g = _world(rbuild, mover_human=False)
    g.stack((6, 10), owner=2)
    g.install()
    g.restore(restored)
    assert g.path_find(*FROM, *TO, 1) in (0, 2)


# ---- Path_find: a stack further down a corridor (the search loop's test alone decides it) -------------------------
CORRIDOR = [(4, 10), (6, 10), (8, 10), (10, 10), (12, 10),             # the straight way (4 steps)
            (4, 8), (4, 6), (6, 6), (8, 6), (10, 6), (12, 6), (12, 8)]  # the long way round (8 steps), touching the
NORTH = 7                    # BaseOffset index 7: (0, -2)                # straight way only at its two ends


@pytest.mark.parametrize("restored,want", [(None, EAST), ("aivis.kPathFindOcc1Site", EAST),
                                           ("aivis.kPathFindOcc2Site", NORTH)])
def test_path_find_down_a_corridor_is_the_search_loops_stub(rbuild, restored, want):
    for installed in (False, True):
        g = _world(rbuild, mover_human=False)
        g.land_only(CORRIDOR)
        if not installed:
            assert g.path_find(*FROM, *TO, 1) == EAST, "the corridor is open"
        g.stack((8, 10), owner=2)
        if installed:
            g.install()
            if restored:
                g.restore(restored)
        assert g.path_find(*FROM, *TO, 1) == (want if installed else NORTH), "Thinker's own route: the long way"
        # the search loop's stub is the one that ran (unless its site holds Thinker's bytes again); the direction
        # pick's runs on every search it is installed for
        assert (g.ran("thinkeraivis", "StubPathFindOcc2T") > 0) == (installed and restored != "aivis.kPathFindOcc2Site")
        assert (g.ran("thinkeraivis", "StubPathFindOcc1T") > 0) == (installed and restored != "aivis.kPathFindOcc1Site")


@pytest.mark.parametrize("installed", [False, True])
def test_path_find_down_a_corridor_bends_around_a_seen_stack(rbuild, installed):
    g = _world(rbuild, mover_human=False)
    g.land_only(CORRIDOR)
    g.stack((8, 10), owner=2, seen_by=(1,))
    if installed:
        g.install()
    assert g.path_find(*FROM, *TO, 1) == NORTH


# ---- Path_find on its cached table: the direction pick's test alone -----------------------------------------------
def _cached_game(rb, *, installed, mutant=None, flags=0, stacks=()):
    """A fresh search with nothing in the way; then `stacks` appear; then the same call. Thinker reuses the table it
    built (same destination, flags, faction), so only the final direction pick sees them. Returns (the game, the
    second call's answer); the game's hook counters (ran) hold the SECOND call alone."""
    g = _world(rb, mover_human=False)
    if installed:
        g.install(mutant=mutant)
    assert g.path_find(*FROM, *TO, 1, flags=flags) == EAST
    for at, kw in stacks:
        g.stack(at, owner=2, **kw)
    for name in g.hits:
        g.hits[name] = 0
    return g, g.path_find(*FROM, *TO, 1, flags=flags, cached=True)


def _cached(rb, **kw):
    return _cached_game(rb, **kw)[1]


CACHED = {"hidden": (dict(), True), "seen": (dict(seen_by=(1,)), False),
          "mixed": (dict(units=(A.U_CLOAK_ARTY, A.U_PLAIN)), False)}


@pytest.mark.parametrize("kind", list(CACHED))
@pytest.mark.parametrize("installed", [False, True])
def test_path_find_on_a_cached_table_is_the_direction_picks_stub(rbuild, kind, installed):
    kw, opens = CACHED[kind]
    g, d = _cached_game(rbuild, installed=installed, stacks=[((6, 10), kw)])
    assert (d == EAST) == (installed and opens)
    # on the cached table the direction pick's stub runs and the search loop's does not
    assert (g.ran("thinkeraivis", "StubPathFindOcc1T") > 0) == installed
    assert g.ran("thinkeraivis", "StubPathFindOcc2T") == 0


# ---- Path_find with the zone-of-control penalty (PATH_AVOID_ZOC / PATH_AVOID_TRT, path.h) ---------------------------
AVOID_ZOC, AVOID_TRT = 0x40, 0x80
SEEN = dict(seen_by=(1,))


def _zoc_corridor(rb, mutant=None):
    """The straight corridor's hidden stack stands in the zone of control of a seen stack beside it, the only land
    outside the corridor: the search loop's penalty for that one tile decides between the two ways."""
    g = _world(rb, mover_human=False)
    g.land_only([*CORRIDOR, (8, 12)])
    g.stack((8, 10), owner=2)
    g.stack((8, 12), owner=2, **SEEN)
    g.install(mutant=mutant)
    return g.path_find(*FROM, *TO, 1, flags=AVOID_ZOC)


def test_after_a_hidden_tile_thinkers_zone_of_control_penalty_still_applies(rbuild):
    """Thinker's "no unit" blocks read the faction from eax: a tile the stubs open is still weighed as an empty one in a
    seen stack's zone of control -- in the search loop (the long way round) and in the direction pick (cached table)."""
    assert _zoc_corridor(rbuild) == NORTH
    assert _cached(rbuild, installed=True, flags=AVOID_ZOC, stacks=[((6, 10), {})]) == EAST
    assert _cached(rbuild, installed=True, flags=AVOID_ZOC, stacks=[((6, 10), {}), ((6, 8), SEEN)]) != EAST


@pytest.mark.parametrize("flags", [AVOID_ZOC, AVOID_ZOC | AVOID_TRT])
def test_a_search_follows_the_zoc_path_detour(rbuild, flags):
    """An unseen cloaked unit beside the straight route: Thinker's own search keeps out of its zone of control (with
    the occupancy stubs in or not), and goes straight on once Path_zoc_path is detoured."""
    out = {}
    for name, kw in (("thinker", None), ("no_detour", dict(zoc_ports=0)), ("detour", dict())):
        g = _world(rbuild, mover_human=False)
        g.stack((7, 9), owner=2)
        if kw is not None:
            g.install(**kw)
        out[name] = g.path_find(*FROM, *TO, 1, flags=flags)
        # Thinker's own Path_find reaches the hook through its own calls of Path_zoc_path, once the entry is detoured
        assert (g.ran("thinkeraivis", "HookThinkerZocPath") > 0) == (name == "detour"), name
    assert out["thinker"] == out["no_detour"] != EAST and out["detour"] == EAST, out


# ---- the stubs' registers ------------------------------------------------------------------------------------------
REGS = ("eax", "ecx", "edx", "ebx", "esp", "ebp", "esi", "edi")


def _exits(rb, which, *, mutant=None, hidden=True, flags=AVOID_ZOC | AVOID_TRT):
    """Every pass of one stub over the occupied tile (6, 10): (the registers at the site, at its exit, the zero flag there,
    the exit: "Empty" / "Resume")."""
    from unicorn import UC_HOOK_CODE, x86_const as X
    move = which == "PathMoveOcc"
    g, mv = _fallback(rb, mover_human=False) if move else (_world(rb, mover_human=False), None)
    g.install(mutant=mutant)
    if which == "PathFindOcc1":                              # the pick weighs only tiles the search opened: its cached table
        assert g.path_find(*FROM, *TO, 1, flags=flags) == EAST
    g.stack((6, 10), owner=2, seen_by=() if hidden else (1,))
    tile, treg = g.tile(6, 10), {"PathFindOcc1": "ecx", "PathFindOcc2": "edi", "PathMoveOcc": "ebx"}[which]
    regs = lambda uc: {r: uc.reg_read(getattr(X, f"UC_X86_REG_{r.upper()}")) for r in REGS}      # noqa: E731
    at, out = [], []

    def enter(uc, a, s, d):
        r = regs(uc)
        at[:] = [r] if r[treg] == tile else []

    def leave(uc, a, s, how):
        if at:
            out.append((at.pop(), regs(uc), bool(uc.reg_read(X.UC_X86_REG_EFLAGS) & 0x40), how))

    site = TBASE + g.pin[f"aivis.k{which}Site"]
    g.uc.hook_add(UC_HOOK_CODE, enter, begin=site, end=site)
    for how in ("Empty", "Resume"):
        a = TBASE + g.pin[f"aivis.k{which}{how}"]
        g.uc.hook_add(UC_HOOK_CODE, leave, how, begin=a, end=a)
    g.path_move(mv, 1) if move else g.path_find(*FROM, *TO, 1, flags=flags, cached=which == "PathFindOcc1")
    assert out, "the stub ran on the stack's tile"
    return out, g.r32(tile + A.M_ITEMS)


@pytest.mark.parametrize("hidden", [True, False])
@pytest.mark.parametrize("which", ["PathFindOcc1", "PathFindOcc2", "PathMoveOcc"])
def test_each_stub_keeps_every_register(rbuild, which, hidden, thinker_clone):
    """At either exit every register is what it was at the site (Path_move's eax: the tile's items, the replaced load),
    and the zero flag is what Thinker's own test leaves for the exit it stands for."""
    out, items = _exits(rbuild, which, hidden=hidden)
    for before, after, zf, how in out:
        assert how == ("Empty" if hidden else "Resume")
        want = dict(before, eax=items) if which == "PathMoveOcc" else before
        assert after == want
        if not (which == "PathMoveOcc" and how == "Resume"):        # (there Thinker's own test runs next)
            assert zf == hidden


#: one instruction of a stub changed: (stub, old bytes, new bytes)
STUB_MUTANTS = {
    "occ1_opens_every_unit": ("StubPathFindOcc1T", "7408", "9090"),
    "occ2_opens_every_unit": ("StubPathFindOcc2T", "7408", "9090"),
    "occ1_inverted": ("StubPathFindOcc1T", "7408", "7508"),
    "occ2_inverted": ("StubPathFindOcc2T", "7408", "7508"),
    "occ1_clobbers_eax": ("StubPathFindOcc1T", "3bc0", "31c0"),
    "occ2_clobbers_eax": ("StubPathFindOcc2T", "3bc0", "31c0"),
    "occ1_clobbers_edx": ("StubPathFindOcc1T", "3bc0", "f7d2"),
    "occ2_clobbers_edx": ("StubPathFindOcc2T", "3bc0", "f7d2"),
    "occ1_other_argument": ("StubPathFindOcc1T", "ff7014", "ff7010"),
    "occ2_other_argument": ("StubPathFindOcc2T", "ff7014", "ff7018"),
}


@pytest.mark.parametrize("mutant", list(STUB_MUTANTS))
def test_the_cases_above_catch_each_stub_mutant(rbuild, mutant, thinker_clone):
    """What the assertions above stand on: each mutant changes at least one asserted outcome, and the outcome named for
    it (a register that no later code reads, edx, is caught by the register comparison alone)."""
    occ = mutant[:4]
    hidden = (6, 10), {}
    outcomes = {
        "occ1": {"cached_hidden": lambda m: _cached(rbuild, installed=True, mutant=m, stacks=[hidden]) == EAST,
                 "cached_seen": lambda m: _cached(rbuild, installed=True, mutant=m, stacks=[((6, 10), SEEN)]) != EAST,
                 "cached_zoc": lambda m: _cached(rbuild, installed=True, mutant=m, flags=AVOID_ZOC,
                                                 stacks=[hidden, ((6, 8), SEEN)]) != EAST},
        "occ2": {"corridor_hidden": lambda m: _corridor(rbuild, m) == EAST,
                 "corridor_seen": lambda m: _corridor(rbuild, m, **SEEN) == NORTH,
                 "corridor_zoc": lambda m: _zoc_corridor(rbuild, m) == NORTH},
    }[occ]
    regs = lambda m: all(a == b for b, a, _z, _h in _exits(rbuild, f"PathFindO{occ[1:]}", mutant=m)[0])   # noqa: E731
    caught = {n for n, ok in outcomes.items() if not ok(mutant)} | (set() if regs(mutant) else {"registers"})
    want = {"opens_every_unit": "_seen", "inverted": "_hidden", "clobbers_eax": "_zoc", "clobbers_edx": "registers",
            "other_argument": "_seen" if occ == "occ1" else "_hidden"}[mutant[5:]]   # (unit_id 3: a faction; flags 0: natives)
    assert any(c.endswith(want) for c in caught), caught


def _corridor(rb, mutant=None, **kw):
    g = _world(rb, mover_human=False)
    g.land_only(CORRIDOR)
    g.stack((8, 10), owner=2, **kw)
    g.install(mutant=mutant)
    return g.path_find(*FROM, *TO, 1)


# ---- Path_move's fallback (no route: the greedy step) ------------------------------------------------------------
def _fallback(rb, **kw):
    g = _world(rb, **kw)
    # the destination is an island: Path_find finds no route, so Path_move takes its greedy fallback
    g.ocean(*[(TO[0] + dx, TO[1] + dy) for dx, dy in zip(A.ENGINE_TABLES["BaseOffsetX"][:8],
                                                          A.ENGINE_TABLES["BaseOffsetY"][:8])])
    mover = g.veh(*FROM, 1, A.U_PLAIN)
    g.vset(mover, A.V_WAYPOINT, "<h", TO[0])
    g.vset(mover, A.V_WAYPOINT + 8, "<h", TO[1])
    return g, mover


@pytest.mark.parametrize("case", ["ai_hidden", "ai_checkbox_off", "ai_seen", "human_hidden", "human_net_no_bit1"])
def test_path_move_fallback_steps_onto_a_hidden_stack(rbuild, case, thinker_clone):
    kw = dict(mover_human=case.startswith("human"), owner_human=not case.startswith("human"),
              checkbox=0 if case == "ai_checkbox_off" else 1,
              net=dict(server=False, mask=0x1) if case == "human_net_no_bit1" else None)
    base, mv = _fallback(rbuild, **kw)
    assert base.path_move(mv, 1) == EAST, "nothing in the way: the step nearest the destination"
    plain, mv = _fallback(rbuild, **kw)
    plain.stack((6, 10), owner=2, seen_by=(1,) if case == "ai_seen" else ())
    thinker_dir = plain.path_move(mv, 1)
    assert thinker_dir != EAST
    g, mv = _fallback(rbuild, **kw)
    g.stack((6, 10), owner=2, seen_by=(1,) if case == "ai_seen" else ())
    g.install()
    want = EAST if case in ("ai_hidden", "human_hidden") else thinker_dir
    assert g.path_move(mv, 1) == want
    assert plain.ran("thinkeraivis", "StubPathMoveOccT") == 0 and g.ran("thinkeraivis", "StubPathMoveOccT") > 0, \
        "the fallback's stub ran, whatever it decided"
    g2, mv = _fallback(rbuild, **kw)
    g2.stack((6, 10), owner=2, seen_by=(1,) if case == "ai_seen" else ())
    g2.install()
    g2.restore("aivis.kPathMoveOccSite")
    assert g2.path_move(mv, 1) == thinker_dir, "with the fallback's site as Thinker has it, Thinker's answer"
    assert g2.ran("thinkeraivis", "StubPathMoveOccT") == 0


def test_path_move_fallback_keeps_the_items_slot_for_the_air_test(rbuild, thinker_clone):
    """The stub replays Thinker's store of the tile's items (its air branch reads the airbase bit from that slot):
    after a hidden tile, the slot holds that tile's real items, as Thinker's own code leaves it."""
    g, mv = _fallback(rbuild, mover_human=False)
    g.stack((6, 10), owner=2)
    g.w32(g.tile(6, 10) + A.M_ITEMS, 2 | 0x40000)         # units + an airbase
    g.install()
    from unicorn import UC_HOOK_CODE
    from unicorn.x86_const import UC_X86_REG_ESP
    seen = []
    empty = TBASE + g.pin["aivis.kPathMoveOccEmpty"]
    g.uc.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: seen.append(g.r32(uc.reg_read(UC_X86_REG_ESP) + 0x38)),
                  begin=empty, end=empty)
    assert g.path_move(mv, 1) == EAST
    assert 2 | 0x40000 in seen


# ---- Path_zoc_path: the AI branch's owner rule --------------------------------------------------------------------
ZOC_CASES = {   # name: (world kwargs, stack kwargs, install kwargs, uimod's answer; Thinker's own is 3 = owner + 1)
    "ai_pather_human_cloak": (dict(mover_human=False), dict(owner=2), dict(), 0),
    "ai_pather_checkbox_off": (dict(mover_human=False, checkbox=0), dict(owner=2), dict(), 3),
    "ai_pather_seen": (dict(mover_human=False), dict(owner=2, seen_by=(1,)), dict(), 3),
    "ai_pather_ai_cloak": (dict(mover_human=False, owner_human=False), dict(owner=2), dict(), 3),
    "ai_pather_mixed": (dict(mover_human=False), dict(owner=2, units=(A.U_CLOAK_ARTY, A.U_PLAIN)), dict(), 3),
    "ai_pather_ports_not_detoured": (dict(mover_human=False), dict(owner=2), dict(zoc_ports=0), 3),
    "ai_pather_net_client_bits_0_10": (dict(mover_human=False, net=dict(server=False, mask=0x401)), dict(owner=2),
                                       dict(), 0),
    "ai_pather_net_client_bit_0_only": (dict(mover_human=False, net=dict(server=False, mask=0x1)), dict(owner=2),
                                        dict(), 3),
}


@pytest.mark.parametrize("case", list(ZOC_CASES))
def test_zoc_path_follows_the_owner_rule_for_an_ai_pather(rbuild, case):
    kw, skw, ikw, want = ZOC_CASES[case]
    plain = _world(rbuild, **kw)
    plain.stack((6, 10), **skw)
    assert plain.zoc_path(7, 9, 1) == 3, "Thinker's own: every non-pact, non-vendetta neighbour counts for an AI"
    g = _world(rbuild, **kw)
    g.stack((6, 10), **skw)
    g.install(**ikw)
    assert g.zoc_path(7, 9, 1) == want
    assert g.counts() == ({(1, "kPath"): 1} if want == 0 else {})
    # the hook ran once, whatever it answered -- unless the detour was refused (Thinker's zoc_* ports not detoured)
    assert plain.ran("thinkeraivis", "HookThinkerZocPath") == 0
    assert g.ran("thinkeraivis", "HookThinkerZocPath") == (0 if ikw.get("zoc_ports") == 0 else 1)


def test_zoc_path_leaves_a_human_pather_to_thinker(rbuild):
    """A human pather's branch is Thinker's (only units it has seen count): the hook passes its answer through."""
    for seen, want in (((), 0), ((1,), 3)):
        for installed in (False, True):
            g = _world(rbuild, mover_human=True, owner_human=False)
            g.stack((6, 10), owner=2, seen_by=seen)
            if installed:
                g.install()
            assert g.zoc_path(7, 9, 1) == want


# ---- what is reported in force ------------------------------------------------------------------------------------
OFF = "route-finder: the human route fix is OFF for this game ("
#: what every OFF line goes on to say: without the stubs Thinker's route-finder reads the real unit bit for EVERY
#: faction, so an AI's routes avoid unseen stacks too -- also in the state where the AI filter's planner half is in
AI_TOO = (") -> a go-to still bends around unseen hidden units, and AI routes still avoid unseen stacks (the AI perception "
          "filter's planner half does not cover routes)\n")
ON = "route-finder (Thinker's own Path_find / Path_move): the human route fix is on"


def _engine_hosts(g):
    """The engine's three other hosts InstallThinkerAiVis checks, as Thinker's patch_setup leaves them (their VAs from
    thinkeraivis.cpp)."""
    src = (SRC / "thinkeraivis.cpp").read_text(encoding="utf-8")
    va = {n: int(v, 16) for n, v in re.findall(r"constexpr uintptr_t (kVA_\w+)\s*=\s*(0x[0-9A-Fa-f]+);", src)}
    for name, op, fn in (("kVA_EngineAirdrop", 0xE9, "aivis.kThinkerAirdrop"), ("kVA_EngineOrderVeh", 0xE9, "aivis.kOrderVeh"),
                         ("kVA_EnemyVehCallSite", 0xE8, "aivis.kModEnemyMove")):
        g.uc.mem_write(va[name], bytes([op]) + struct.pack("<i", TBASE + g.pin[fn] - (va[name] + 5)))


def _full_install(rb, state, *, mover_human=True, net=None, airdrop=0):
    """The whole of InstallThinkerAiVis, from the state InstallAiVisibility leaves, for one of the log's states."""
    g = _world(rb, mover_human=mover_human, owner_human=not mover_human, net=net)
    g.dll(g_thinkerHalf=0, g_thinkerZocOk=0, g_coreOk=1, g_zocOk=1, g_airdropOk=0, g_airdropOn=airdrop)
    g.hosts()
    _engine_hosts(g)
    if state == "off_pin":
        g.uc.mem_write(g.thinker_state + 20, struct.pack("<i", 2))           # Detected.state: not Pin
    elif state == "route_check":
        g.w32(ENGINE_MOVE_SITE + 1, 0)                   # (the engine's Path::move call is not Thinker's)
    elif state == "ai_check":
        g.uc.mem_write(TBASE + g.pin["aivis.kSitesNonAlly"][0], b"\x90")
    elif state == "core":
        g.dll(g_coreOk=0)
    g.call("InstallThinkerAiVis", thinker=True)
    return g


#: state: (the human route fix on?, the AI filter in force?, Path_zoc_path's line: "detoured" / None = no such line)
STATES = {"installed": (True, True, "detoured"), "route_check": (False, True, "detoured"), "ai_check": (True, False, None),
          "core": (True, False, None), "off_pin": (False, False, None)}


@pytest.mark.parametrize("state", list(STATES))
def test_every_state_logs_and_advertises_what_is_true(rbuild, state):
    """The real InstallThinkerAiVis in each state under Thinker: one route-finder line, true to what a human's and an
    AI's route then do; bit 1 on the wire only with the stubs in; bits 0 and 10 only with the AI half in. The human fix
    survives a failed check of the AI half (owner 2026-12-20)."""
    human, ai, zoc = STATES[state]
    g = _full_install(rbuild, state)
    line = [x for x in g.lines if "the human route fix is" in x]
    assert len(line) == 1 and ((ON if human else OFF) in line[0]), g.lines
    # an OFF line says the AI's routes avoid unseen stacks too (true in every OFF state: the last loop below runs an
    # AI mover in each); an ON line never does
    assert line[0].endswith(AI_TOO) == (not human) and ("AI routes still avoid unseen stacks" in line[0]) == (not human)
    if state == "route_check":
        # the state the review named: the AI filter's planner half IS in ("Thinker's AI plans against the units it has
        # actually seen"), the route stubs are not -- the OFF line is the only one that says AI routes are not covered
        assert ai and any("Thinker's AI plans against the units it has actually seen" in x for x in g.lines)
        assert sum("AI routes still avoid unseen stacks" in x for x in g.lines) == 1
    z = [x for x in g.lines if "Path_zoc_path" in x]
    assert len(z) == (1 if zoc else 0) and all(zoc in x for x in z)
    assert any("the AI perception filter is OFF" in x or "Thinker half is skipped" in x for x in g.lines) == (not ai)
    mask = g.call("LocalNetMask")
    assert bool(mask & 0x2) == human and bool(mask & 0x1) == ai and bool(mask & 0x400) == (zoc is not None) == bool(mask & 0x200)
    for mover_human, want in ((True, human), (False, human and ai)):
        g = _full_install(rbuild, state, mover_human=mover_human)
        g.stack((6, 10), owner=2)
        assert (g.path_find(*FROM, *TO, 1) == EAST) == want, "the line says what the route does"


def test_the_host_mask_on_the_pin(rbuild):
    """What the in-game check list quotes: the setting on, everything installed -- bits 0, 1, 9 and 10, and with the
    air-drop row on (its default) bits 4 and 11 as well."""
    assert _full_install(rbuild, "installed").call("LocalNetMask") == 0x603
    assert _full_install(rbuild, "installed", airdrop=1).call("LocalNetMask") == 0xE13


def test_without_a_net_carrier_the_line_says_so(rbuild):
    on = _full_install(rbuild, "installed", net=dict(server=True))
    off = _full_install(rbuild, "installed", net=dict(server=True, net_ok=False))
    pick = lambda g: next(x for x in g.lines if ON in x)      # noqa: E731
    assert "host bit 1 in a network game" in pick(on) and "never in a network game (no net carrier)" in pick(off)
    off.stack((6, 10), owner=2)
    assert off.path_find(*FROM, *TO, 1) != EAST, "and there the rule is off"


@pytest.mark.parametrize("failing", [1, 2, 3])
def test_a_failed_write_leaves_the_rule_off_at_every_site(rbuild, failing):
    """A write that fails after an earlier stub went in: the stubs already written answer "not hidden", the line says OFF
    and bit 1 is not advertised."""
    g = _world(rbuild, mover_human=True, owner_human=False)
    g.fail_protect = failing
    g.install(zoc_ports=0)
    assert [x for x in g.lines if OFF + "a write failed" + AI_TOO in x] and not [x for x in g.lines if ON in x]
    assert not g.call("LocalNetMask") & 0x2
    g.stack((6, 10), owner=2)
    assert g.path_find(*FROM, *TO, 1) != EAST and not g.counts()


def test_the_zone_of_control_line_names_why_it_is_off(rbuild):
    g = _world(rbuild, mover_human=False)
    g.install(zoc_ports=0)
    assert [x for x in g.lines if "Path_zoc_path) NOT detoured (Thinker's zoc_* ports are not)" in x]
    g = _world(rbuild, mover_human=False)
    g.uc.mem_write(TBASE + g.pin["aivis.kThinkerZocPath"], b"\x90")
    g.install()
    assert [x for x in g.lines if "Path_zoc_path) NOT detoured (unexpected bytes" in x]
    assert [x for x in g.lines if ON in x], "the occupancy stubs do not depend on it"


@pytest.mark.parametrize("thinker_flag,engine_flag,bit10", [(0, 1, False), (1, 0, True), (1, 1, True), (0, 0, False)])
def test_under_thinker_only_its_own_route_finder_detour_counts(rbuild, thinker_flag, engine_flag, bit10):
    """The engine-side Path::zoc_path detour's flag never puts bit 10 in force or on the wire under a loaded Thinker
    (its callers, in the engine's Path_find, never run there): only the Thinker half's counts."""
    g = _world(rbuild, mover_human=False)
    g.uc.mem_write(g.syms["g_zocPathOk"], bytes([engine_flag]))            # (bools: one byte each)
    g.uc.mem_write(g.syms["g_thinkerZocPathOk"], bytes([thinker_flag]))
    mask = g.call("LocalNetMask") & 0xFFFFFFFF
    assert bool(mask & 0x400) == bit10
    g.stack((6, 10), owner=2)
    g.w32(g.syms["g_zocPathTramp"], A.F_ZOC_PATH)
    assert g.call("HookZocPath", 7, 9, 1, stdcall=True) == (0 if bit10 else 3)


def test_without_thinker_bit_1_is_sent_as_in_1_0_0(rbuild):
    """Without Thinker a host always sends bit 1, and follows the human fixes itself: the diplomacy half rides on the same
    bit (LeakFixAppliesTo), so gating it on the engine's route sites is the owner's decision (asked 2026-12-20). If it is
    gated, this is the test that changes: aivis.cpp HumanLeaksAdvertised() and HumanLeakFixActive()'s host answer."""
    g = _world(rbuild, mover_human=True, owner_human=False, net=dict(server=True))
    g.uc.mem_write(g.thinker_state, struct.pack("<4B", 1, 0, 0, 0))      # detection decided: no thinker.dll
    assert g.call("LocalNetMask") & 0x2
    g.stack((6, 10), owner=2)
    assert g.call("PathTileHidden", g.tile(6, 10), 1) == 1, "HumanLeakFixActive() on a host"


def test_every_state_without_the_route_stubs_says_ai_routes_avoid_unseen_stacks_too():
    """RouteFixOff is the ONE writer of the OFF line, and every state without the stubs goes through it: thinker.dll
    unreadable, off the pin (the detection, and the PE stamp), a failed check, a failed write. Its text says what a
    human's go-to and an AI's route then do, as the engine half's own line does without Thinker."""
    src = (SRC / "thinkeraivis.cpp").read_text(encoding="utf-8")
    fn = src[src.index("void RouteFixOff(const char* why)\n{"):]
    fn = fn[:fn.index("\n}\n")]
    said = "".join(re.findall(r'"((?:[^"\\\n]|\\.)*)"', fn)).replace("\\n", "\n")
    assert fn.count("Log(") == 1 and said == "[uimod] thinker: " + OFF + "%s" + AI_TOO
    code = re.sub(r"//[^\n]*", "", src)
    # the three early states (unreadable, off the pin, the PE stamp) reach it through ThinkerOwnFixesOff, which hands the
    # same reason to the attack flags' OFF line (owner 2026-12-24); InstallThinkerRoute calls it directly
    own = code[code.index("void ThinkerOwnFixesOff(const char* why)\n{"):]
    own = own[:own.index("\n}\n")]
    assert own.count("RouteFixOff(why);") == 1 and own.count("AttackFlagsOff(why);") == 1
    calls = [c for c in re.findall(r"\bRouteFixOff\(([^;]*)\);", code) + re.findall(r"\bThinkerOwnFixesOff\(([^;]*)\);", code)
             if not c.startswith("const char* why)")]          # (the two definitions)
    assert len(calls) == 5 and calls.count("why") == 1
    assert sum('"not the supported Thinker Mod build"' in c for c in calls) == 2
    assert sum('"thinker.dll could not be read"' in c for c in calls) == 1 and sum('"a write failed"' in c for c in calls) == 1
    assert code.count("the human route fix is OFF") == 1, "no other line of the Thinker half says OFF without the rest"
    engine = (SRC / "aivis.cpp").read_text(encoding="utf-8")
    assert ('"[uimod] aivis: pathfinder byte check FAILED -> the human route fix is OFF and AI routes will still avoid "\n'
            in engine.replace("\r\n", "\n"))
    assert not re.search(r"confirmed|seen in (the )?game", said, re.I)


def test_the_engine_route_sites_are_never_installed_under_thinker():
    """aivis.cpp: under a loaded Thinker the engine's occupancy stubs and its Path::zoc_path detour are not written,
    and the summary line says whose the route rule is -- the Thinker half's line on the pin, "the human route fix is OFF"
    off it -- never "paths on" for code that never runs."""
    src = (SRC / "aivis.cpp").read_text(encoding="utf-8")
    inst = src[src.index("    // path group: the pathfinder's inline occupied-tile tests"):]
    inst = inst[:inst.index("    // diplomacy group")]
    assert re.search(r"bool pathOk = false;\s*if \(thinker\) \{[^}]*\} else if \(memcmp\(At\(kVA_PathFindOcc1\)", inst)
    assert inst.count("DetourSite6(") == 3 and inst.index("if (thinker)") < inst.index("DetourSite6(")
    assert "if (!thinker && memcmp(At(kVA_ZocPath), kZocPathPrologue" in src
    summ = src[src.index('"[uimod] aivis: AI perception filter installed (128 sites%s; paths %s;'):]
    summ = summ[:summ.index("UimodLog(s);")]
    assert re.search(r'onPin \? "left to the Thinker half \(its route-finder line says whether the human route fix is on\)"\s*'
                     r': thinker \? "OFF, the human route fix is OFF \(not the supported Thinker build\)"\s*'
                     r': \(pathOk \? "on" : "OFF, the human route fix is OFF"\)', summ)


def test_without_thinker_every_early_return_says_the_human_route_fix_is_off():
    """The engine half installs its route stubs after the core group: each return before them says the fix is off."""
    src = (SRC / "aivis.cpp").read_text(encoding="utf-8")
    fn = src[src.index("void InstallAiVisibility()\n{"):]
    fn = fn[:fn.index("    // path group: the pathfinder's inline occupied-tile tests")]
    fn = fn[fn.index("auto routeFixOff = "):]
    assert len(re.findall(r"\breturn;", fn)) == 2 == len(re.findall(r"routeFixOff\(\);\s*return;", fn))
    assert "pathfinder byte check FAILED -> the human route fix is OFF" in src
