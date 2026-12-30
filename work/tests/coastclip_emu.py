"""The REAL MapWin_gen_terrain_poly 0x4632D0 drawing synthetic maps under Unicorn, with uimod's coastclip core (the
shipped header, built for this interpreter: coastclip_capi.cpp) run at the call site the DLL re-points.

Engine: image_emu.boot (no popups) + load_terrain 0x451C50 (the game's PCX art). A map is laid out from a set of land
tiles (MapTiles / MapHalfX / MapAreaX / MapAreaY, flat map), each tile drawn by gen_terrain_poly(canvas, console,
zoom, faction -1, -1, flags, x, y, px, py) in the engine's own row order, at px = ox + x*4z, py = oy + y*2z
(z = (zoom5 + 1) / 4, zoom5 = num*50/den under a PRACX zoom (g_map_zoom_num 0x691E6C > 0), else
(zoom*5 + 80)*10/16 -- gen_terrain_poly's own derivation), lifted like MapWin_tile_to_pixel when hilly.

The glue mirrors coastclip.cpp's thunk: at the blit CALL 0x464DE3 ([esp] = dest, +0xC = y) the tile from the frame
([ebp+0x20/0x24]), the diamond from 0x7D3C08 and the EMULATED map (its block copied, read by the shipped Ocean), then
BeforeBlit; at its return 0x464DE8 AfterBlit (0x464DE8 is also reached without the
call: only after a BeforeBlit that armed). The emulated heap is host memory (Engine._share_heap), so the core works on
the emulator's own canvas bytes, as the DLL does on the game's.

A console with an altitude cache (MapWin_get_alt 0x46FE70 reads [console+4] + tile*12, corner byte +4+c, -1 =
compute) gives hilly coasts; console 0 = every corner at sea level.
"""
from __future__ import annotations

import ctypes
import mmap
import pathlib
import random

import numpy as np
from unicorn import UC_HOOK_CODE, UC_PROT_ALL
from unicorn.x86_const import UC_X86_REG_EBP, UC_X86_REG_ECX, UC_X86_REG_EIP, UC_X86_REG_ESP

import cpp_harness
import image_emu as ie

GEN = 0x4632D0
LOAD_TERRAIN = 0x451C50
MAPTILES, HALFX, AREAX, AREAY, FLAT = 0x94A30C, 0x68FAF0, 0x949870, 0x949874, 0x94988C
ZNUM, ZDEN = 0x691E6C, 0x691E70
DIAMOND = 0x7D3C08
SITE_BLIT, RET_BLIT = 0x464DE3, 0x464DE8
SITE_COAST, RET_COAST = 0x46547C, 0x465481     # Texture_draw_coast_2's call
LIFT_STORED = 0x46348B                          # just after mov [ebp-0x40], esi: the tile's mean corner lift
FLAGS = 0x200 | 0x1 | 0x20 | 0x400          # bonus resources + landmarks, translucent, improvements, rivers
BORDERS = 0x10000                            # gen_terrain_poly's territory-border pass (0x464024 / 0x4650E8)
PLAYER, OMNI = 0x939284, 0x9A64C0           # the viewing faction; bit 0x80 = see every tile (whose_territory 0x4E3EF0)
LM_URANIUM, LM_GEOTHERMAL = 0x8, 0x400
CAPI = pathlib.Path(__file__).resolve().parent / "coastclip_capi.cpp"


def core_dll():
    dll = ctypes.CDLL(str(cpp_harness.build_host_dll(CAPI, "coastclip_capi_")))
    P, I = ctypes.c_void_p, ctypes.c_int
    dll.cc_new.restype = P
    dll.cc_free.argtypes = [P]
    dll.cc_ocean.argtypes = [P, I, I, I, I, I, I]
    dll.cc_ocean.restype = I
    dll.cc_cell.argtypes = [I, I, I, I, I, P, P]
    dll.cc_before_blit.argtypes = [P, P, I, I, I, P, I, I, I, I, P, I, I, I, I, I, I, I, I]
    dll.cc_before_blit.restype = I
    dll.cc_after_blit.argtypes = [P, P, I, I, I]
    dll.cc_after_blit.restype = I
    dll.cc_upper_edge_row.argtypes = [P, I]
    dll.cc_shore_new.restype = P
    dll.cc_use_shore.argtypes = [P, P]
    dll.cc_shore_begin.argtypes = [P, P, I, I, I, P, P, I, P, I, P, I, I, I, I, I, I]
    dll.cc_shore_shift.argtypes = [P, P, I, I]
    dll.cc_shore_begin.restype = I
    dll.cc_shore_mid.argtypes = [P, P, I, I, I]
    dll.cc_shore_end.argtypes = [P, P, I, I, I]
    dll.cc_shore_clear.argtypes = [P]
    dll.cc_shore_break.argtypes = [P]
    dll.cc_shore_new_budget.argtypes = [ctypes.c_ulonglong]
    dll.cc_shore_new_budget.restype = P
    dll.cc_shore_forget.argtypes = [P, P]
    dll.cc_shore_count.argtypes = [P]
    dll.cc_shore_count.restype = I
    dll.cc_shore_bytes.argtypes = [P]
    dll.cc_shore_bytes.restype = ctypes.c_longlong
    return dll


def tile_size(zoom=0, num=0, den=16):
    zoom5 = num * 50 // den if num > 0 else (zoom * 5 + 80) * 10 // 16
    return (zoom5 + 1) // 4


class Engine:
    """One booted image (boot + load_terrain ~3 s); every render lays out its own map and canvas."""

    def __init__(self, exe, dll):
        self.e = e = ie.boot(str(exe), 1024, 768, popups=False)
        self._share_heap()
        ie.Files(e)
        e.call(LOAD_TERRAIN, count=0)
        self.dll = dll
        self.clip = dll.cc_new()
        self.shore = dll.cc_shore_new()
        dll.cc_use_shore(self.clip, self.shore)
        self.coast_pass = 0
        self.fix = False
        self.blit_pending = False
        self.restored = self.blits = self.armed = 0
        self.water = None
        for va, cb in ((SITE_BLIT, self._pre_blit), (RET_BLIT, self._post_blit),
                       (SITE_COAST, self._pre_coast), (RET_COAST, self._post_coast), (LIFT_STORED, self._lift)):
            e.uc.hook_add(UC_HOOK_CODE, lambda uc, a, s, u, cb=cb: cb(), begin=va, end=va)

    def _share_heap(self):
        """Re-map the emulated heap (every canvas's pixels are in it) onto host memory, its bytes kept: the harness and
        the core then read and write the very bytes the emulator draws on, with no copy out and back (a canvas is
        megabytes, and the thunk runs at every blit and every coast quadrant). The memory is held by the Emu, so it
        lives as long as the Uc it is mapped into."""
        e = self.e
        held = bytes(e.uc.mem_read(ie.HEAP, ie.HEAP_SZ))
        e.uc.mem_unmap(ie.HEAP, ie.HEAP_SZ)
        e.host_heap = mmap.mmap(-1, ie.HEAP_SZ)                      # page-aligned
        self._heap = np.frombuffer(e.host_heap, np.uint8)
        self._heap[:] = np.frombuffer(held, np.uint8)
        e.uc.mem_map_ptr(ie.HEAP, ie.HEAP_SZ, UC_PROT_ALL, self._heap.ctypes.data)

    # ---------------------------------------------------------------- map / canvas
    def layout(self, land, landmarks, W, H, levels=None, territory=None, flat=True):
        """levels: land tile -> altitude level 3..7 (default 3, sea level's land); ocean tiles are level 2.
        territory: tile -> owning faction (MAP +7; default none, -1)."""
        e = self.e
        half = W // 2
        if getattr(self, "_tiles_size", 0) < half * H * 0x2C:       # one map block per engine, grown when needed
            self._tiles, self._tiles_size = e.alloc(half * H * 0x2C), half * H * 0x2C
        tiles = self._tiles
        for y in range(H):
            for x in range(y & 1, W, 2):
                a = tiles + (y * half + x // 2) * 0x2C
                isl = (x, y) in land
                lvl = (levels or {}).get((x, y), 3) if isl else 2
                clim = (lvl << 5) | 0x08 | 0x01                               # moist, temperate
                owner = (territory or {}).get((x, y), -1) & 0xFF
                e.uc.mem_write(a, bytes([clim, 0x80, 0xFF, 1 if isl else 65, 0xFF, 0, 0, owner]))
                e.w32(a + 8, 0)
                e.w32(a + 0xC, landmarks.get((x, y), 0) if isl else 0)
        e.w32(MAPTILES, tiles); e.w32(HALFX, half); e.w32(AREAX, W); e.w32(AREAY, H); e.w32(FLAT, 1 if flat else 0)

    def console(self, W, H, zoom, lift):
        """A console for MapWin_get_alt: an altitude cache saying 'compute' for every corner ([+4], 12 B a tile), the
        per-level lift +0x1DD6C (Thinker's iZoomX2) and the zoom index +0x1DD98 it scales by."""
        e = self.e
        if not getattr(self, "_con", 0):
            self._con = e.alloc(0x22000)              # past the view fields (+0x1DDA4..+0x1DDD8) and +0x21A44
        n = (W // 2) * H * 12
        if getattr(self, "_cache_size", 0) < n:
            self._cache, self._cache_size = e.alloc(n), n
        e.uc.mem_write(self._cache, b"\xFF" * n)
        e.w32(self._con + 4, self._cache)
        e.w32(self._con + 0x1DD6C, lift)
        e.w32(self._con + 0x1DD98, zoom & 0xFFFFFFFF)
        return self._con

    def new_canvas(self, w, h, fillv=0):
        """A w x h canvas filled with fillv, its clip the whole buffer. One Buffer per size per engine (the emulated
        heap is not freed), so a size used again is refilled, not re-allocated."""
        e = self.e
        cache = self.__dict__.setdefault("_canvases", {})
        if (w, h) not in cache:
            b = e.alloc(0x600)
            e.call(0x5D7210, ecx=b)                       # Buffer_ctor
            e.call(0x5D7670, ecx=b, args=(w, h, 0, 0))    # Buffer_init
            cache[(w, h)] = (b, [e.s32(b + 0x20 + 4 * i) for i in range(4)])
        b, full = cache[(w, h)]
        self.set_clip(b, *full)
        bits, st = e.r32(b + 0x54), e.s32(b + 0x4A8)
        e.uc.mem_write(bits, bytes([fillv]) * (st * abs(e.s32(b + 0x84))))
        return b

    def _bits(self, b):
        """Canvas b's pixel block, stride * height bytes, as a LIVE view of the emulator's memory (it changes when the
        emulator or the core draws), with its stride, width and height."""
        e = self.e
        bits, w, h, st = e.r32(b + 0x54), e.s32(b + 0x80), abs(e.s32(b + 0x84)), e.s32(b + 0x4A8)
        off = bits - ie.HEAP
        assert 0 <= off and off + st * h <= ie.HEAP_SZ, "a canvas whose pixels are not in the emulated heap"
        return self._heap[off:off + st * h], st, w, h

    def _live(self, b):
        """The canvas as an (h, w) live view: for a read that is done before the emulator runs again."""
        mem, st, w, h = self._bits(b)
        return mem.reshape(h, st)[:, :w]

    def pixels(self, b):
        """A copy of the canvas, (h, w)."""
        return self._live(b).copy()

    def alt(self, console, x, y, corner):
        """MapWin_get_alt 0x46FE70 (thiscall on the console): a corner's lift in pixels (corner 0 = the centre)."""
        v = self.e.call(0x46FE70, ecx=console, args=(x, y, corner))
        return v - (1 << 32) if v & 0x80000000 else v

    def set_clip(self, b, l, t, r, btm):
        for i, v in enumerate((l, t, r, btm)):
            self.e.w32(b + 0x20 + 4 * i, v)

    def render(self, b, W, H, zoom=0, num=0, den=16, console=0, fix=False, ox=40, oy=40, flags=FLAGS, water=False,
               rows=None, keep_shore=False, cols=None):
        """Draw every tile in the engine's order. water=True also measures where the engine paints WATER: after the
        render, self.water marks the pixels whose last write came from an ocean tile's draw or from a coast call
        (self.sea: from an ocean tile's draw only)
        (Texture_draw_coast_2, inside any tile) -- found by diffing the canvas around each tile draw and each coast
        call (a write of the value already there is not seen; the oracle tolerates that).
        rows: draw only these map rows (gen_map under a dirty rect: a partial redraw over what is on the canvas);
        keep_shore: keep the shore records of the previous render (the DLL's live across redraws). flags with BORDERS
        draws the territory borders as player 1 seeing every tile. cols: y -> the screen columns to draw (map x
        folded onto the map: a round map wider than the view shows a tile twice). With a console its view grid is
        the render's (top row -1, row step 2z, y offset oy: MapWin_tile_to_pixel's row term = oy + y * 2z)."""
        e = self.e
        self.fix, self.canvas = fix, b
        self.restored = self.blits = self.armed = self.max_lift = 0
        self.shore_runs = self.nondeterministic = 0
        self.coast_pass = 0
        if not keep_shore:
            self.dll.cc_shore_clear(self.shore)
        self.lift_clobbered = 0          # coast calls whose [ebp-0x40] no longer holds the tile's lift
        self.off_grid = 0                # blits of a tile drawn off the view grid (a fresh altitude cache)
        self._blit_lift = {}
        e.w32(PLAYER, 1)
        omni = e.r32(OMNI)
        e.w32(OMNI, (omni | 0x80) if flags & BORDERS else (omni & ~0x80))
        self.corner_over_top = self.centre_over_top = False   # a blit saw a corner / the mesh centre above the top corner
        self.blit_pending = False
        self.water = np.zeros(self._live(b).shape, bool) if water else None
        self.sea = np.zeros(self._live(b).shape, bool) if water else None      # last written by an OCEAN tile
        e.w32(ZNUM, num if num > 0 else 0); e.w32(ZDEN, den if num > 0 else 0)
        z = tile_size(zoom, num, den)
        if console:
            e.w32(console + 0x1DDA8, 0xFFFFFFFF); e.w32(console + 0x1DDC0, 2 * z); e.w32(console + 0x1DDB0, oy)
        for y in range(H):
            if rows is not None and y not in rows:
                continue
            for xx in (cols(y) if cols else range(y & 1, W, 2)):
                x = xx % W
                py = oy + y * 2 * z
                if console:     # MapWin_tile_to_pixel 0x462F00 lifts the tile by its corners' mean (get_alt 1..4, >> 2)
                    py -= sum(self.alt(console, x, y, c) for c in range(1, 5)) >> 2
                if water:
                    self._ocean_tile = not self._is_land(x, y)
                    self._coast_px = np.zeros(self.water.shape, bool)
                    before = self.pixels(b)
                e.call(GEN, args=(b, console, zoom, 0xFFFFFFFF, 0xFFFFFFFF, flags, x, y, ox + xx * 4 * z, py & 0xFFFFFFFF),
                       count=0)
                if water:
                    other = (self._live(b) != before) & ~self._coast_px
                    self.water[other] = self._ocean_tile
                    self.sea[other] = self._ocean_tile
                    self.water[self._coast_px] = True
                    self.sea[self._coast_px] = False
        return z

    def scroll(self, b, dx, dy, shift_records=True):
        """MapWin_draw_map's scroll path: the canvas content moves by (dx, dy) (Buffer_copy_4's self-copy), the exposed
        strips are filled with 0, and -- the DLL's hook on that copy -- the shore records move with it."""
        mem, st, w, h = self._bits(b)
        img = mem.reshape(h, st)
        out = np.zeros_like(img)
        sy0, sy1 = max(0, -dy), h - max(0, dy)
        sx0, sx1 = max(0, -dx), w - max(0, dx)
        out[sy0 + dy:sy1 + dy, sx0 + dx:sx1 + dx] = img[sy0:sy1, sx0:sx1]
        img[:] = out
        if shift_records:
            self.canvas = b
            self.dll.cc_shore_shift(self.shore, self._host()[1], dx, dy)

    # ---------------------------------------------------------------- the DLL's thunk, as hooks
    def _host(self):
        """The canvas being rendered, for the core: its pixel block (a live view), that block's host address, stride,
        width, height. What the core writes there the emulator sees."""
        mem, st, w, h = self._bits(self.canvas)
        return mem, mem.ctypes.data, st, w, h

    def _lift(self):
        e = self.e
        ebp = e.uc.reg_read(UC_X86_REG_EBP)
        self._blit_lift[(e.s32(ebp + 0x20), e.s32(ebp + 0x24))] = e.s32(ebp - 0x40)

    def _is_land(self, x, y):
        e = self.e
        return (e.uc.mem_read(e.r32(MAPTILES) + (y * e.s32(HALFX) + x // 2) * 0x2C, 1)[0] & 0xE0) >= 0x60

    def _pre_coast(self):
        # water mask (bare renders): what the canvas held before the coast call
        if self.water is not None and self.coast_pass != 2:
            self._coast_before = self.pixels(self.canvas)
        # coastclip.cpp's OnCoast: BeginCoast; run; when it asked for two runs: MidCoast; run again; EndCoast. The
        # second run re-executes the real CALL with the args / ecx of the first (saved here: the callee may reuse its
        # own arg slots).
        if not self.fix or self.coast_pass == 2:
            return
        e = self.e
        esp, ebp = e.uc.reg_read(UC_X86_REG_ESP), e.uc.reg_read(UC_X86_REG_EBP)
        if e.r32(esp) != self.canvas:
            return
        n = e.s32(esp + 0x14)
        if not 3 <= n <= 8:
            return
        poly = (ctypes.c_int * (2 * n))(*[e.s32(e.r32(esp + 4) + 4 * i) for i in range(2 * n)])
        _, p, st, w, h = self._host()
        q = (ctypes.c_int * 8)(*[e.s32(DIAMOND + 4 * i) for i in range(8)])
        tile = (e.s32(ebp + 0x20), e.s32(ebp + 0x24))
        if tile in self._blit_lift and self._blit_lift[tile] != e.s32(ebp - 0x40):
            self.lift_clobbered += 1
        qoff = e.r32(esp + 4) - ((ebp - 0x2E8) & 0xFFFFFFFF)
        if not (0 <= qoff < 0x80 and qoff % 0x20 == 0):
            return
        clip = (ctypes.c_int * 4)(*[e.s32(self.canvas + 0x20 + 4 * i) for i in range(4)])
        if self.dll.cc_shore_begin(self.shore, p, st, w, h, clip, poly, n, q, qoff // 0x20, *self.map_args(),
                                   e.s32(ebp + 0x20), e.s32(ebp + 0x24)):
            self.coast_call = (bytes(e.uc.mem_read(esp, 0x20)), e.uc.reg_read(UC_X86_REG_ECX))
            self.coast_pass = 1

    def _post_coast(self):       # 0x465481 is also a jump target: only after a call this render saw
        e = self.e
        if self.coast_pass == 1:
            mem, p, st, w, h = self._host()
            self.first_run = mem.copy()
            self.dll.cc_shore_mid(self.shore, p, st, w, h)
            args, ecx = self.coast_call
            esp = e.uc.reg_read(UC_X86_REG_ESP) - 0x20
            e.uc.mem_write(esp, args)
            e.uc.reg_write(UC_X86_REG_ESP, esp)
            e.uc.reg_write(UC_X86_REG_ECX, ecx)
            e.uc.reg_write(UC_X86_REG_EIP, SITE_COAST)
            self.coast_pass = 2
            return
        if self.coast_pass == 2:
            self.coast_pass = 0
            second, p, st, w, h = self._host()
            # the whole block is compared; where the runs differ may only be pixels the coast left alone: marker A vs B
            diff = np.flatnonzero(second != self.first_run)
            if np.any((self.first_run[diff] != 0x00) | (second[diff] != 0xFF)):
                self.nondeterministic += 1
            self.dll.cc_shore_end(self.shore, p, st, w, h)
            self.shore_runs += 1
            return
        if self.water is not None and getattr(self, "_coast_before", None) is not None:
            self._coast_px |= self._live(self.canvas) != self._coast_before
            self._coast_before = None

    def map_args(self):
        """The five map globals coastclip.cpp reads, with MapTiles' block copied out of the emulator (the copy is kept
        on self until the next call: the core reads it again in AfterBlit)."""
        e = self.e
        half, width, height = e.s32(HALFX), e.s32(AREAX), e.s32(AREAY)
        self._map_blk = bytes(e.uc.mem_read(e.r32(MAPTILES), half * height * 0x2C))
        return self._map_blk, half, width, height, e.s32(FLAT) & 1

    def ocean(self, x, y):
        """The shipped Ocean() on the emulated map: 1 sea, 0 land, -1 no tile."""
        return self.dll.cc_ocean(*self.map_args(), x, y)

    def _pre_blit(self):
        if not self.fix:
            return
        self.dll.cc_shore_break(self.shore)        # coastclip.cpp's OnBlit: a tile's draw ends any coast draw
        e = self.e
        esp = e.uc.reg_read(UC_X86_REG_ESP)
        if e.r32(esp) != self.canvas:
            return
        ebp = e.uc.reg_read(UC_X86_REG_EBP)
        q = (ctypes.c_int * 8)(*[e.s32(DIAMOND + 4 * i) for i in range(8)])
        _, p, st, w, h = self._host()
        self.blits += 1
        self.max_lift = max(self.max_lift, e.s32(ebp - 0x40))
        ys = [q[1], q[3], q[5], q[7]]                       # left, top, right, bottom y
        self.corner_over_top |= any(y < ys[1] for i, y in enumerate(ys) if i != 1)
        self.centre_over_top |= e.s32(ebp - 0x184) < ys[1]
        con, ty = e.r32(ebp + 0xC), e.s32(ebp + 0x24)
        grid = (ty - e.s32(con + 0x1DDA8) - 1) * e.s32(con + 0x1DDC0) + e.s32(con + 0x1DDB0) if con else 0
        if con and grid != e.s32(esp + 0xC) + e.s32(ebp - 0x40):
            self.off_grid += 1
        if self.dll.cc_before_blit(self.clip, p, st, w, h, q, e.s32(ebp - 0x188), e.s32(ebp - 0x184), e.s32(esp + 0xC),
                                   e.s32(ebp - 0x40), *self.map_args(),
                                   e.s32(ebp + 0x20), ty, 1 if con else 0, grid):
            self.blit_pending = True
            self.armed += 1

    def _post_blit(self):
        if not self.blit_pending:
            return
        self.blit_pending = False
        _, p, st, w, h = self._host()
        self.restored += self.dll.cc_after_blit(self.clip, p, st, w, h)


# ---------------------------------------------------------------- scenes
def island(cx, cy, r):
    return {(x, y) for y in range(cy - r, cy + r + 1) for x in range(y & 1, 64, 2) if abs(x - cx) + abs(y - cy) <= r}


def random_land(seed, W, H, p=0.55):
    rnd = random.Random(seed)
    return {(x, y) for y in range(1, H - 1) for x in range(y & 1, W, 2) if 1 <= x < W - 1 and rnd.random() < p}


# the 8 neighbours of (x, y), the bit order neighbourhood() takes
NEIGHBOURS = ((0, -2), (1, -1), (2, 0), (1, 1), (0, 2), (-1, 1), (-2, 0), (-1, -1))   # N NE E SE S SW W NW


def neighbourhood(ocean_bits, cx=6, cy=6, W=12, H=12):
    """Land everywhere except the neighbours of (cx, cy) whose bit is set in ocean_bits (NEIGHBOURS order) -- the
    audit's layouts: one ocean edge, vertex-only water, left ocean with land above-left, lakes, a lone island."""
    land = {(x, y) for y in range(H) for x in range(y & 1, W, 2)}
    for i, (dx, dy) in enumerate(NEIGHBOURS):
        if ocean_bits >> i & 1:
            land.discard((cx + dx, cy + dy))
    return land


# MapWin_calculate_dimensions 0x462D1D / 0x462D38: the console's per-level lift is 25, or 8 under the preference bit
# 0x10000 of 0x9A6494
LIFT_GAME, LIFT_LOW = 25, 8


def coast_levels(land, seed, rough):
    """Altitude levels the way a world rises from its coasts: level 3 on the shore, one more per tile inland (to 6);
    rough adds -1 / 0 / +1 noise (never below 3) -- a hill can stand on the shore."""
    dist = {t: 1 for t in land if any((t[0] + dx, t[1] + dy) not in land for dx, dy in NEIGHBOURS)}
    frontier = list(dist)
    for t in frontier:
        for dx, dy in NEIGHBOURS:
            n = (t[0] + dx, t[1] + dy)
            if n in land and n not in dist:
                dist[n] = dist[t] + 1
                frontier.append(n)
    rnd = random.Random(seed)
    return {t: max(3, min(6, 2 + dist.get(t, 1) + (rnd.choice((-1, 0, 0, 1)) if rough else 0))) for t in sorted(land)}


def cliff_levels(land, seed):
    """Any level 3..6 on any tile: vertical cliffs on the shore (harsher than a generated world)."""
    rnd = random.Random(seed)
    return {t: rnd.choice((3, 4, 5, 6)) for t in sorted(land)}


def overlays(land, seed=0, geo=0.3):
    rnd = random.Random(seed)
    return {t: (LM_GEOTHERMAL if rnd.random() < geo else LM_URANIUM) for t in land}


def ocean_interior(W, H, land, z, ox, oy, shape, margin=2):
    """Mask of the pixels inside every ocean tile's diamond (sea-level corners), `margin` px in (negative: out)."""
    hh, ww = shape
    yy, xx = np.mgrid[0:hh, 0:ww]
    m = np.zeros(shape, bool)
    for y in range(H):
        for x in range(y & 1, W, 2):
            if (x, y) in land:
                continue
            cx, cy = ox + x * 4 * z + 4 * z, oy + y * 2 * z + 2 * z
            m |= (np.abs(xx - cx) * (2 * z) + np.abs(yy - cy) * (4 * z)) < (8 * z * z - margin * 4 * z)
    return m
