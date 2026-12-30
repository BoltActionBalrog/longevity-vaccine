"""The HUD's panel rings after an HQ report (group report_close_ring_restore, t_rr_status; law
scaling_laws.report_ring_segments).

The base game's bug (SMACX, at 1024x768 in the stock exe too): ReportIf_console_chrome frames the strip's four console
panels with box set 0x78DA50 ON the rect edges; closing the report (ReportIf_activate(0)) puts nothing back and
MainWin_tile_panels re-tiles each rect at inset 1, so the 1-px ring keeps the report's frame colour.  t_rr_status, in
ReportIf vtbl slot 0, saves the four rings when the report opens and copies them back at its own hide.

1. The law: segment geometry, clipping and the store bound (pure).
2. The real chrome painter (0x4A3D20 on the walked bake, box sets cut by the image's own loader from interface.pcx --
   the test_scaling_rw_strip_frame harness) and the real MainWin_tile_panels (t_tile_force included) on a canvas
   seeded with console2_A.pcx, at g = 16, 17, 22, 25, 37, 40.  Each g runs every flow on one boot:
   A  open -> chrome -> close -> HUD re-tile == the HUD before the report, byte for byte.  Without the restore the
      re-tile leaves ring pixels only (3,983 at g = 16, the stock game's count), and above g = 16 some outside the
      console save-under's column, which therefore cannot cover them.
   Bar  (g > 16) F4 / F7: the report's list bar bakes its rail strip while the report is up (the REAL thunk_rail_bake,
      callees stubbed): the save-under's cells are untouched and the strip ends as the HUD was.  (v1 shared two cells
      with the bake through a duplicated symbol name; the harness saw F4 / F7 leave the ring green above 1024x768.)
      The other kinds differ from A only inside the re-tiled panel interiors (their console painters, pinned by
      test_scaling_rw_console_boxes.py), which no flow here can tell apart.
   B  F2 -> DATALINKS -> back -> close, with the console save-under (t_cr_snap_dl / t_cr_tile_exit) running: the
      report's hide restores before Datalinks snapshots, the strip is the HUD again when the report comes back, its
      second snapshot is the clean ring, its own frame draws again, one restore per snapshot, and the strip ends as
      the HUD was.
   C  the console save-under armed from an earlier HUD Datalinks visit and the HUD repaint at close through
      t_cr_tile: the strip ends as the HUD was.
   Cost: the unit is the chrome render (~6 s at 4K: the scaled frames, band map and pair remap), ONE per g -- later
   draws replay it where the strip is checked to be exactly the HUD -- plus seven real re-tiles (~1.3 s each at 4K).
   About 13 s for g = 40 and 40 s serial for the six, one test per g so xdist spreads them; no cheaper stand-in
   reproduces the painter's pixels, which is the point of the module.
3. t_rr_status alone (flat image, engine calls stubbed): the guard / armed / no-memory / no-canvas paths, the store
   layout against the law on clipped and degenerate rects, a resized canvas, registers and RET 4; the rail bake
   between open and hide; no code outside t_rr_status names one of its cells.
4. The Thinker bake carries the same bytes in the same slot.

Bytes: the shipped exe (conftest baked_exe / baked_thinker_exe).
"""
from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

pytest.importorskip("unicorn")
pytest.importorskip("capstone")
pytest.importorskip("keystone")

from keystone import KS_ARCH_X86, KS_MODE_32, Ks  # noqa: E402

import assemble_rail_scrollbar as RAIL  # noqa: E402
import assemble_report_ring as A  # noqa: E402
import config  # noqa: E402
import scaling_laws as SL  # noqa: E402

GS = (16, 17, 22, 25, 37, 40)
RI, MW, MAIN = A.RI, A.MW, A.CANVAS
TILE_PANELS, ACTIVATE, SOFT_UPDATE, GUARD = 0x45C290, A.REPORTIF_ACTIVATE, A.SOFT_UPDATE, A.GUARD
G_BIG, MODE_IDX, MODE_TAB = 0x7D3930, 0x7D392C, 0x7AE778
DL_ONMODE = 0x432060
CHROME, CHROME_END = 0x4A3D20, 0x4A3F54          # past the last frame draw and the painter's rect restores
DA50 = 0x1A                                       # the report frame's colour on the harness canvas (interface.pcx + 10)
FIELD_OF = {"L": 0xD80, "R": 0xD90, "S": 0xDB0, "C": 0xDA0}
RI_OFF = {"L": 0x20, "R": 0x30, "S": 0x40, "C": 0x50}
NAT = {"L": (4, 56, 245, 252), "R": (779, 56, 1020, 252), "S": (244, 188, 768, 252), "C": (262, 66, 763, 172)}
CELL = {n: A.va(n) for n in A.CELLS}
T_RR = A.va("t_rr_status")


def seeds(g):
    """The four panel rects as thunk_hud_seedscale leaves them in MainWin (and init_report_screen copies them)."""
    return {k: tuple(SL.hud_seed_scaled(FIELD_OF[k] + 4 * i, NAT[k][i], g) for i in range(4)) for k in NAT}


def strip_wh(g):
    return SL.hud_strip_w(g), (SL.CONSOLE_STRIP_NATIVE_H if g <= 16 else SL.popup_scale_floor(SL.CONSOLE_STRIP_NATIVE_H, g))


def ring_pixels(regs, w, h):
    out = set()
    for r in regs.values():
        for x, y, n, horiz in SL.report_ring_segments(r, w, h):
            out.update(((x + i, y) if horiz else (x, y + i)) for i in range(n))
    return out


_SYMS = {}


def syms():
    """patches.yaml's symbol table (the patcher's own loader), once per process."""
    if not _SYMS:
        import apply_patches as ap
        _s, _g, caves, symbols = ap.load_patches(Path(ap.DEFAULT_PATCHES))
        _SYMS.update(ap.build_symbol_table(symbols, caves))
    return _SYMS


RW = 0x876478                                   # ReportWin: the window an F4 / F7 list bar slides in on
RAIL_BAKE = RAIL.PCAVE2 + RAIL.BAKE2_OFF


def run_rail_bake(uc, scratch, g, end):
    """The REAL thunk_rail_bake (the F4 / F7 list bar's rail strip, rail_slide_in @0x45E4C1) as it runs while a report is
    up, on `uc`'s shipped image: its gate (ReportWin is in the rail family), the strip x, the rect cells it keeps and
    its channel pass run for real; its three callees (strip mark, column blit, wall) are stubbed -- they draw only on
    the window's own canvas.  A pixel-free stand-in for the bar's whole draw, which is all the report's save-under can
    meet.  `scratch` = 0x10000 mapped bytes; returns the rail rect cells (x, y, w, h) it left."""
    uc.mem_write(RAIL.MARK_VA, b"\xC3")
    uc.mem_write(RAIL.WALL_VA, b"\xC3")
    uc.mem_write(RAIL.RSB_BLIT_VA, b"\xC2\x18\x00")
    uc.mem_write(0x668740, struct.pack("<i", g))
    uc.mem_write(0x66879C, struct.pack("<i", SL.stripe_period(g)))
    strip, dest, sb, frame, stack = scratch, scratch + 0x600, scratch + 0xC00, scratch + 0x1000, scratch + 0x2000
    spix, dpix, dw, dh = scratch + 0x3000, scratch + 0x4000, 160, 60
    for buf, pix, w, h in ((strip, spix, 47, 40), (dest, dpix, dw, dh)):
        uc.mem_write(buf, bytes(0x600))
        for off, v in ((0x54, pix), (0x80, w), (0x84, -h), (0x4A8, w)):
            uc.mem_write(buf + off, struct.pack("<i", v))
    uc.mem_write(dpix, bytes([0x41]) * (dw * dh))
    uc.mem_write(frame + 8, struct.pack("<II", RW, sb))
    rr = [syms()[n] for n in ("g_rr_x", "g_rr_y", "g_rr_w", "g_rr_h")]
    for a in rr:
        uc.mem_write(a, bytes(4))
    uc.mem_write(stack, struct.pack("<7I", end, dest, 9, dw - 47, 0, 1, 1))
    from unicorn.x86_const import UC_X86_REG_EBP, UC_X86_REG_ECX, UC_X86_REG_EIP, UC_X86_REG_ESP
    uc.reg_write(UC_X86_REG_ESP, stack)
    uc.reg_write(UC_X86_REG_EBP, frame)
    uc.reg_write(UC_X86_REG_ECX, strip)
    uc.emu_start(RAIL_BAKE, end, count=2_000_000)
    assert uc.reg_read(UC_X86_REG_EIP) == end
    return tuple(struct.unpack("<i", bytes(uc.mem_read(a, 4)))[0] for a in rr)


# ---- 1. the law ----------------------------------------------------------------------------------------------------
def test_law_ring_of_a_plain_rect():
    segs = SL.report_ring_segments((2, 3, 7, 6), 100, 100)
    assert segs == [(2, 3, 5, True), (2, 5, 5, True), (2, 4, 1, False), (6, 4, 1, False)]
    assert sum(s[2] for s in segs) == 2 * 5 + 2 * 3 - 4


@pytest.mark.parametrize("rect, want", [
    ((5, 5, 5, 9), []), ((5, 9, 8, 9), []), ((5, 5, 4, 9), []),             # empty
    ((5, 5, 6, 9), [(5, 5, 1, True), (5, 8, 1, True), (5, 6, 2, False)]),    # one column wide: no second column
    ((5, 5, 9, 6), [(5, 5, 4, True)]),                                       # one row tall: no second row, no columns
    ((5, 5, 9, 7), [(5, 5, 4, True), (5, 6, 4, True)]),                      # two rows: columns empty
    ((-3, -2, 4, 3), [(0, 2, 4, True), (3, 0, 2, False)]),                     # off the top-left: row t, column l gone
    ((96, 97, 104, 103), [(96, 97, 4, True), (96, 98, 2, False)]),           # off the bottom-right (w = h = 100)
    ((-9, 10, -2, 20), []), ((100, 10, 120, 20), []),                        # wholly outside
])
def test_law_clips_and_degenerates(rect, want):
    assert SL.report_ring_segments(rect, 100, 100) == want


@pytest.mark.parametrize("g", range(8, SL.G_MAX + 1))
def test_law_store_bound_holds_four_rings(g):
    w, h = strip_wh(g)
    need = sum(n for r in seeds(g).values() for _x, _y, n, _h in SL.report_ring_segments(r, w, h))
    assert need <= SL.report_ring_store_bound(w, h)


def test_law_count_at_1024():
    # the four rings at 1024x768 (seeds = vanilla) on the 1024 x 257 strip: 4,058 px.  The re-tile also covers 62 of
    # them (the tab strip's left column, DB0 being tiled from L) and the chrome's keyed corners leave 13 untouched:
    # 3,983 left, the count the investigator measured in the stock game (checked on the painter below)
    regs = seeds(16)
    ring = ring_pixels(regs, 1024, 257)
    l, t, r, b = regs["S"]
    assert len(ring) == 4058 and len({(l, y) for y in range(t + 1, b - 1)} & ring) == 62


# ---- 2. the real painter and the real re-tile --------------------------------------------------------------------
@pytest.fixture(scope="module")
def pcx():
    try:
        from PIL import Image
    except ImportError:
        pytest.skip("PIL not installed")
    out = {}
    for name in ("interface.pcx", "console2_A.pcx"):
        p = config.game_dir(required=False) / name
        if not p.is_file():
            pytest.skip(f"{name} not found at {p}")
        im = Image.open(p)
        out[name] = (im.size[0], im.size[1], bytes((b + 10) & 0xFF for b in im.tobytes()))   # the canvas's +10 remap
    return out


def _texels(b):
    return [s for s in range(len(b) - 1) for _ in range(b[s + 1] - b[s])]


def _art(console, w, h, g):
    """console2_A stretched to the strip like MainWin_build (mirror column map, centre NN rows), with the gold rules on
    the texel boundaries t_hb_rules gives them above g = 16 (hud_rule_bounds; the thunk's bytes against that law:
    test_scaling_hud_rules).  Every texel of a rule is gold, so a rule's lines are gold here as in the game; their
    dither phase is the texel's, not the stripe law's (no check here reads it)."""
    sw, sh, px = console
    if g > 16:
        bc, br, _bc0, _br0 = SL.hud_rule_bounds(g, seeds(g))
        cols, rows = _texels(bc), _texels(br)
    else:
        cols = list(range(w))
        rows = [SL.nn_center_index(y, h, sh) for y in range(h)]
    return b"".join(bytes(px[r * sw + c] for c in cols) for r in rows)


def flush_rule_lines(g, regs, w, h):
    """{rule: [(x, y)]} -- for each gold rule flush with a panel edge (HUD_GOLD_FLUSH), the strip pixels just past the
    panel's report ring line (report_ring_segments) along the rule's extent, inside the ring's span, less any pixel inside
    another panel's rect, where the report draws its own frame (the unit row's top crosses V245's foot):
    where the rule's first line lies when it touches the
    ring (option A, owner 2026-12-29)."""
    bc, br, _a, _b = SL.hud_rule_bounds(g, seeds(g)) if g > 16 else (list(range(1025)), list(range(258)), 0, 0)
    out = {}

    def other(x, y, k):
        return any(o != k and rl <= x < rr and rt <= y < rb for o, (rl, rt, rr, rb) in regs.items())
    rules = {r[0]: r for r in SL.HUD_GOLD_RULES}
    for name, (k, edge) in SL.HUD_GOLD_FLUSH.items():
        _n, axis, _s, (a0, a1) = rules[name]
        segs = SL.report_ring_segments(regs[k], w, h)
        l, t, r, b = regs[k]
        if axis == "V":
            (x_ring,) = {x for x, _y, _n2, hz in segs if not hz and x == (r - 1 if edge == "right" else l)}
            x = x_ring + 1 if edge == "right" else x_ring - 1
            out[name] = [(x, y) for y in range(max(t + 1, br[a0]), min(b - 1, br[a1 + 1])) if not other(x, y, k)]
        else:
            (y_ring,) = {y for _x, y, _n2, hz in segs if hz and y == b - 1}
            out[name] = [(x, y_ring + 1) for x in range(max(l + 1, bc[a0]), min(r - 1, bc[a1 + 1]))
                         if not other(x, y_ring + 1, k)]
    return out


class Strip:
    """The walked bake with the report chrome harness, a strip canvas of the real size, the panel seeds and copies,
    and stubs for the engine calls the flows do not run (activate, DatalinkIface_on_mode, soft_update)."""

    LOG = 0x40000000 - 0x10000                    # soft_update log, under the harness heap
    RAIL = 0x50000000                             # scratch for the list bar's rail bake

    def __init__(self, baked, g, pcx):
        import test_scaling_rw_strip_frame as SF
        self.g = g
        c = self.c = SF.Chrome(baked, g, SF._flat(baked, g))
        c.load_boxsets(pcx["interface.pcx"])
        self.w, self.h = strip_wh(g)
        c.buffer_at(MAIN, self.w, self.h)
        self.data, self.pitch, bw, bh = c.plane(MAIN)
        assert (bw, bh) == (self.w, self.h)
        self.regs = seeds(g)
        for k, r in self.regs.items():
            c.w32(MW + FIELD_OF[k], *r)
            c.w32(RI + RI_OFF[k], *r)
        c.w32(G_BIG, 0)
        ks = Ks(KS_ARCH_X86, KS_MODE_32)
        c.uc.mem_write(ACTIVATE, b"\xC2\x04\x00")
        c.uc.mem_write(DL_ONMODE, b"\xC2\x04\x00")
        c.uc.mem_map(self.LOG, 0x10000)
        c.uc.mem_map(self.RAIL, 0x10000)
        stub = (f"mov eax, dword ptr [{self.LOG:#x}]\n" + "".join(
            f"mov edx, dword ptr [esp+{4 * (i + 1):#x}]\nmov dword ptr [eax+{4 * i:#x}], edx\n" for i in range(4))
            + f"mov dword ptr [eax+0x10], ecx\nadd dword ptr [{self.LOG:#x}], 0x14\nret 0x10\n")
        c.uc.mem_write(SOFT_UPDATE, bytes(ks.asm(stub, SOFT_UPDATE)[0]))
        self.art = _art(pcx["console2_A.pcx"], self.w, self.h, g)
        self.put(self.art)
        self.tile()
        self.hud = self.get()                     # the HUD as it stands before any report: art + re-tiled panels
        assert self.hud != self.art
        self.report = None

    # canvas
    def get(self):
        raw = bytes(self.c.uc.mem_read(self.data, self.pitch * self.h))
        return b"".join(raw[y * self.pitch:y * self.pitch + self.w] for y in range(self.h))

    def put(self, img):
        for y in range(self.h):
            self.c.uc.mem_write(self.data + y * self.pitch, img[y * self.w:(y + 1) * self.w])

    def fill(self, rect, v):
        l, t, r, b = rect
        l, t, r, b = max(l, 0), max(t, 0), min(r, self.w), min(b, self.h)
        for y in range(t, b):
            self.c.uc.mem_write(self.data + y * self.pitch + l, bytes([v]) * (r - l))

    def diff(self, img):
        import numpy as np
        idx = np.flatnonzero(np.frombuffer(self.get(), np.uint8) != np.frombuffer(img, np.uint8))
        return {(int(i) % self.w, int(i) // self.w) for i in idx}

    # cells and engine state
    def cell(self, name):
        return self.c.rd(CELL[name] if name in CELL else self.sym(name))[0]

    def reset(self):
        for n, (off, size) in A.CELLS.items():
            if n not in ("g_rcr_buf", "g_rcr_cap"):     # the store survives, as in the game
                self.c.uc.mem_write(CELL[n], bytes(size))
        self.c.w32(GUARD, 0)
        for n in ("g_cr_armed", "g_cr_mode"):
            self.c.w32(self.sym(n), 0)
        self.put(self.hud)
        self.log0()

    def sym(self, name):
        import apply_patches as ap
        if not hasattr(Strip, "_syms"):
            _s, _g, caves, symbols = ap.load_patches(Path(ap.DEFAULT_PATCHES))
            Strip._syms = ap.build_symbol_table(symbols, caves)
        return Strip._syms[name]

    def modes(self, *stack):
        self.c.w32(MODE_TAB, *stack)
        self.c.w32(MODE_IDX, len(stack) - 1)

    def log0(self):
        self.c.w32(self.LOG, self.LOG + 0x10)

    def log(self):
        end = self.c.rd(self.LOG)[0]
        n = (end - self.LOG - 0x10) // 0x14
        return [self.c.rd(self.LOG + 0x10 + 0x14 * i, 5) for i in range(n)]

    def store(self):
        buf = self.cell("g_rcr_buf") & 0xFFFFFFFF
        n = sum(s[2] for r in self.regs.values() for s in SL.report_ring_segments(r, self.w, self.h))
        return bytes(self.c.uc.mem_read(buf, n))

    def law_store(self, img):
        out = bytearray()
        for k in ("L", "R", "S", "C"):                # ReportIf +0x20 / +0x30 / +0x40 / +0x50
            for x, y, n, horiz in SL.report_ring_segments(self.regs[k], self.w, self.h):
                out += bytes(img[(y + (0 if horiz else i)) * self.w + x + (i if horiz else 0)] for i in range(n))
        return bytes(out)

    # engine
    def status(self, on):
        self.c.call(T_RR, ecx=RI, args=(on,))

    def chrome(self):
        """The report's chrome.  The painter runs once per g (its cost is the module's: ~6 s at 4K) on the HUD; every
        later draw is that render, replayed only where the strip is exactly the HUD again -- which each flow must reach
        before its report (re)opens, so the precondition is itself checked."""
        if self.report is None:
            assert self.get() == self.hud
            self.c.chrome(self.regs, CHROME_END)
            assert not self.c.stretch
            self.report = self.get()
        else:
            assert self.get() == self.hud, f"g{self.g}: the strip is not the HUD when the report draws"
            self.put(self.report)

    def content(self, seed):
        """What the console painters draw inside the panels (well inside the re-tiled interiors)."""
        rnd = random.Random(seed)
        k4 = max(4, self.g // 4)
        for l, t, r, b in self.regs.values():
            self.fill((l + k4, t + k4, r - k4, b - k4), rnd.randrange(0x30, 0x60))

    def tile(self):
        self.c.call(TILE_PANELS, ecx=MW, args=(0,))

    def tile_wrapped(self):
        """A HUD repaint through one of the 12 tile_panels callers (each calls t_cr_tile)."""
        self.c.call(self.sym("t_cr_tile"), ecx=MW, args=(0,))

    def edges(self):
        out = []
        for k in ("L", "R", "S", "C"):
            l, t, r, b = self.regs[k]
            out += [(l, t, r - l, 1, MW), (l, b - 1, r - l, 1, MW), (l, t, 1, b - t, MW), (r - 1, t, 1, b - t, MW)]
        return out


def flow_a(s):
    """Open, chrome, close, HUD re-tile."""
    s.reset()
    s.modes(0, 5)
    s.status(1)
    assert s.cell("g_rcr_armed") == 1
    assert s.c.rd(CELL["g_rcr_rects"], 16) == sum((s.regs[k] for k in ("L", "R", "S", "C")), ())
    assert s.store() == s.law_store(s.hud), "the snapshot is the law's ring of the HUD as it stood"
    s.chrome()
    s.content(1)
    ring = ring_pixels(s.regs, s.w, s.h)
    cur = s.get()
    drawn = {(x, y) for x, y in ring if cur[y * s.w + x] != s.hud[y * s.w + x]}
    # the report's frame is on the ring (da50 nearly everywhere; at some g its strip's d5a0 or a restripe reaches a few)
    assert drawn and 10 * sum(cur[y * s.w + x] == DA50 for x, y in drawn) >= 9 * len(drawn)
    # the report's ring line and the gold rules flush with the panel edges touch, as at g = 16 (option A, owner
    # 2026-12-29: no dark line between them -- the defect was gold, black, green)
    for name, pts in flush_rule_lines(s.g, s.regs, s.w, s.h).items():
        assert pts, (s.g, name)
        bad = [(x, y, cur[y * s.w + x]) for x, y in pts if cur[y * s.w + x] not in SL.HUD_GOLD_PAIR]
        assert not bad, f"g{s.g}: {name} does not touch the report ring ({len(bad)} px, e.g. {bad[:3]})"
    # without the restore: the re-tile leaves exactly ring pixels (the defect), nothing off the ring
    open_canvas = s.get()
    s.tile()
    left = s.diff(s.hud)
    # ... and, at K = 2, the ring rules' inner lines (hud_rule_band_restore: t_hb_band copies only a gold ring line
    # inward, so over the report's frame the tile stays there until the ring is restored)
    band = {(x, d) if hz else (d, x) for hz, _src, d, lo, hi in SL.hud_rule_band_restore(s.regs, s.g)
            for x in range(lo, hi)}
    assert left and left <= ring | band, f"g{s.g}: the report left {len(left - ring - band)} px off the law's ring"
    if s.g == 16:
        assert len(left) == 3983                                       # the stock game's count
    else:   # the console save-under's column [DB0.L, D90.L) holds part of it; the side panels' rings are ours alone
        col = SL.console_save_under_rect(s.g)
        assert any(not (col[0] <= x < col[2]) for x, _y in left)
    s.put(open_canvas)
    s.modes(0)
    s.status(0)
    assert s.cell("g_rcr_armed") == 0
    assert s.log() == s.edges()
    s.tile()
    assert s.get() == s.hud, f"g{s.g}: {len(s.diff(s.hud))} px differ from the HUD after the report"
    # a second hide (nothing saved) writes nothing and blits nothing
    s.fill((s.regs["L"][0], s.regs["L"][1], s.regs["L"][0] + 1, s.regs["L"][3]), 0x77)
    before = s.get()
    s.log0()
    s.status(0)
    assert s.get() == before and s.log() == []


def flow_bar(s):
    """F4 / F7: the report's list bar slides in (rail_slide_in -> the REAL thunk_rail_bake, which keeps a rect in cells
    of its own) while the report is up.  Harness 2026-12-25: with v1's cells -- g_rr_w / g_rr_h re-declared over the
    bake's cells of the same names -- the bake wrote its rail width / height into the save-under's canvas size, the
    hide found the canvas "resized" and skipped the restore, and F4 / F7 left the whole ring green above g = 16."""
    s.reset()
    s.modes(0, 5)
    s.status(1)
    s.chrome()
    s.content(5)
    cells = bytes(s.c.uc.mem_read(CELL["g_rcr_buf"], 0x60))
    rail = run_rail_bake(s.c.uc, s.RAIL, s.g, s.c.END)
    assert bytes(s.c.uc.mem_read(CELL["g_rcr_buf"], 0x60)) == cells, "the rail bake wrote the save-under's cells"
    assert rail[2] > 0 and rail[3] > 0, "the rail bake's body did not run (its own rect cells are empty)"
    s.modes(0)
    s.status(0)
    assert s.log() == s.edges() and s.cell("g_rcr_armed") == 0
    s.tile()
    assert s.get() == s.hud, f"g{s.g}: {len(s.diff(s.hud))} px differ after a report with its list bar"


def flow_b(s):
    """F2 -> DATALINKS -> back -> close, with the console save-under."""
    s.reset()
    s.modes(0, 5)
    s.status(1)
    s.chrome()
    s.content(2)
    # DATALINKS: set_iface_mode pushes 8, the report's on_mode(0), then Datalinks' on_mode(1)
    s.modes(0, 5, 8)
    s.status(0)
    assert s.cell("g_rcr_armed") == 0
    ring = ring_pixels(s.regs, s.w, s.h)
    cur = s.get()
    assert all(cur[y * s.w + x] == s.hud[y * s.w + x] for x, y in ring), "the ring is clean before Datalinks"
    s.c.call(s.sym("t_cr_snap_dl"), ecx=0x12345678, args=(1,))
    big = s.g > 16
    assert s.cell("g_cr_armed") == (2 if big else 0)           # a non-HUD snapshot (mode 5 left): one-shot
    l, t, r, b = SL.console_bezel_rect(s.g)
    s.fill((l, t, r, b), 0x66)                                  # Datalinks' bezel and its big centre
    for k, v in (("L", 0x67), ("R", 0x68)):                     # its repaint of the side panels (tile_panels(1):
        lk, tk, rk, bk = s.regs[k]                              # the interiors, inset 1)
        s.fill((lk + 1, tk + 1, rk - 1, bk - 1), v)
    # back: release_iface_mode pops 8, Datalinks' on_mode(0) -> slide_hide(win, 2) -> its tail sprite + the exit site
    s.modes(0, 5)
    if big:   # the normal-centre sprite drawn 1:1 (the band t_cr_tile_exit's column covers)
        s.fill((244, 161, 244 + 535, 161 + 96), 0x69)
    else:     # vanilla: that sprite IS the art at 1:1
        for y in range(t, min(b, s.h)):
            s.c.uc.mem_write(s.data + y * s.pitch + l, s.art[y * s.w + l:y * s.w + min(r, s.w)])
    s.c.call(s.sym("t_cr_tile_exit"), ecx=MW, args=(0,))
    if big:
        assert s.c.rd(s.sym("g_cr_mode"))[0] == -1, "the one-shot restore was consumed"
    s.log0()
    s.status(1)                                                 # ReportIf's on_mode(1): the report comes back
    assert s.cell("g_rcr_armed") == 1
    assert s.store() == s.law_store(s.hud), f"g{s.g}: the second snapshot is not the clean ring"
    s.chrome()
    s.content(3)
    cur = s.get()
    assert any(cur[y * s.w + x] == DA50 for x, y in ring), "the report's own frame is back"
    s.modes(0)
    s.status(0)
    assert s.log() == s.edges() and s.cell("g_rcr_armed") == 0
    s.tile_wrapped()
    assert s.get() == s.hud, f"g{s.g}: {len(s.diff(s.hud))} px differ after F2 -> Datalinks -> back -> close"


def flow_c(s):
    """The console save-under armed from an earlier HUD -> Datalinks -> HUD visit, then a report."""
    s.reset()
    s.modes(0, 8)
    s.c.call(s.sym("t_cr_snap_dl"), ecx=0x12345678, args=(1,))
    big = s.g > 16
    assert s.cell("g_cr_armed") == (1 if big else 0)           # a HUD snapshot: kept for every later HUD repaint
    l, t, r, b = SL.console_bezel_rect(s.g)
    s.fill((l, t, r, b), 0x66)
    s.modes(0)
    if not big:
        for y in range(t, min(b, s.h)):
            s.c.uc.mem_write(s.data + y * s.pitch + l, s.art[y * s.w + l:y * s.w + min(r, s.w)])
    s.c.call(s.sym("t_cr_tile_exit"), ecx=MW, args=(0,))
    assert s.get() == s.hud
    s.modes(0, 5)
    s.status(1)
    s.chrome()
    s.content(4)
    s.modes(0)
    s.status(0)
    s.tile_wrapped()
    return s.get() == s.hud


@pytest.mark.parametrize("g", GS)
def test_report_round_trips_on_the_real_painter(baked_exe, pcx, g):
    s = Strip(str(baked_exe), g, pcx)               # the one boot for this g; every flow runs on it
    flow_a(s)                                       # F2 / F3 / F5 / F6 / F8 (no list bar)
    if g > 16:                                      # F4 / F7: the bar's rail bake keeps its cells only above 16
        flow_bar(s)
    flow_b(s)
    assert flow_c(s), f"g{g}: the strip differs from the HUD after a report with the save-under armed"


# ---- 3. t_rr_status alone ------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def flat(baked_exe):
    from flat_emu import Flat
    return Flat(baked_exe)


class Calls:
    VALLOC = 0x20000000 + 0x1E000                  # flat_emu SCRATCH + 0x1E000: the IAT target (never executed)
    STORE = 0x20000000 + 0x10000                   # what the stub VirtualAlloc hands out
    CANVAS_PIX = 0x20000000 + 0x1000                # a w x h canvas in SCRATCH

    def __init__(self, f, alloc=True):
        self.f, self.alloc = f, alloc
        self.activate, self.soft, self.vallocs, self.canvas_at_native = [], [], [], []
        f.w32(A.IAT_VIRTUALALLOC, self.VALLOC)

    def _activate(self, f):
        self.activate.append((f.reg("ecx"), f.r32(f.reg("esp") + 4), f.reg("esp")))
        self.canvas_at_native.append(bytes(f.mu.mem_read(self.CANVAS_PIX, W * H)))   # what the native hide finds
        return f.ret(4)

    def _soft(self, f):
        sp = f.reg("esp")
        self.soft.append(tuple(f.s32(sp + 4 * i) for i in (1, 2, 3, 4)) + (f.reg("ecx"),))
        return f.ret(0x10)

    def _valloc(self, f):
        sp = f.reg("esp")
        self.vallocs.append(tuple(f.r32(sp + 4 * i) for i in (1, 2, 3, 4)))
        return f.ret(0x10, eax=self.STORE if self.alloc else 0)

    def run(self, on, ecx=RI, **regs):
        from flat_emu import SENT
        f = self.f
        stops = {ACTIVATE: self._activate, SOFT_UPDATE: self._soft, self.VALLOC: self._valloc, SENT: None}
        regs = {"ebx": 0x1111, "esi": 0x2222, "edi": 0x3333, "ebp": 0x4444, **regs}
        f.run(T_RR, stops, stack=(SENT, on), ecx=ecx, **regs)
        return f


def _canvas(f, w, h, rects, data=Calls.CANVAS_PIX):
    f.w32(A.CANVAS_DATA, data)
    f.w32(A.CANVAS_W, w)
    f.w32(A.CANVAS_H, -h)
    f.w32(A.CANVAS_STRIDE, w)
    pix = bytes((i * 7 + i // w) & 0xFF for i in range(w * h))
    f.mu.mem_write(Calls.CANVAS_PIX, pix)
    for k, r in zip(("L", "R", "S", "C"), rects):
        f.mu.mem_write(RI + RI_OFF[k], struct.pack("<4i", *r))
    for n, (off, size) in A.CELLS.items():
        f.mu.mem_write(CELL[n], bytes(size))
    f.w32(GUARD, 0)
    return pix


RECTS = [(-3, -2, 30, 20), (60, 5, 61, 40), (10, 30, 90, 31), (20, 10, 140, 95)]   # clipped, 1-wide, 1-tall, off-canvas
W, H = 100, 60


def test_snapshot_store_is_the_law(flat):
    c = Calls(flat)
    pix = _canvas(flat, W, H, RECTS)
    c.run(1)
    want = bytearray()
    for r in RECTS:
        for x, y, n, horiz in SL.report_ring_segments(r, W, H):
            want += bytes(pix[(y + (0 if horiz else i)) * W + x + (i if horiz else 0)] for i in range(n))
    assert bytes(flat.mu.mem_read(Calls.STORE, len(want))) == bytes(want)
    assert flat.r32(CELL["g_rcr_armed"]) == 1
    assert c.vallocs == [(0, SL.report_ring_store_bound(W, H), 0x3000, 4)]
    assert flat.r32(CELL["g_rcr_cap"]) == SL.report_ring_store_bound(W, H)
    assert c.activate and c.activate[0][:2] == (RI, 1)
    assert c.activate[0][2] == flat.sp0, "enter tail-jumps with the caller's stack"
    # the store's size is that bound: one more column of canvas would need a bigger store, never a smaller
    assert len(want) <= flat.r32(CELL["g_rcr_cap"])


def test_restore_puts_the_ring_back_and_blits_the_edges(flat):
    c = Calls(flat)
    pix = _canvas(flat, W, H, RECTS)
    c.run(1)
    flat.mu.mem_write(Calls.CANVAS_PIX, bytes([0xAB]) * (W * H))          # the report's chrome and content
    for k, r in zip(("L", "R", "S", "C"), RECTS):                          # ReportIf's copies are not read back
        flat.mu.mem_write(RI + RI_OFF[k], bytes(16))
    c.run(0)
    assert c.activate[-1][:2] == (RI, 0)
    assert c.canvas_at_native[-1] == bytes([0xAB]) * (W * H), "the ring goes back AFTER the native hide, not before"
    ring = set()
    for r in RECTS:
        for x, y, n, horiz in SL.report_ring_segments(r, W, H):
            ring.update(((x + i, y) if horiz else (x, y + i)) for i in range(n))
    cur = bytes(flat.mu.mem_read(Calls.CANVAS_PIX, W * H))
    for i in range(W * H):
        assert cur[i] == (pix[i] if (i % W, i // W) in ring else 0xAB), (i % W, i // W)
    want = []
    for l, t, r, b in RECTS:
        want += [(l, t, r - l, 1, MW), (l, b - 1, r - l, 1, MW), (l, t, 1, b - t, MW), (r - 1, t, 1, b - t, MW)]
    assert c.soft == want
    assert flat.r32(CELL["g_rcr_armed"]) == 0


@pytest.mark.parametrize("case", ["guard", "armed", "no_memory", "no_canvas", "zero_size"])
def test_snapshot_skips(flat, case):
    c = Calls(flat, alloc=case != "no_memory")
    _canvas(flat, W, H, RECTS)
    if case == "guard":
        flat.w32(GUARD, 1)
    elif case == "armed":
        flat.w32(CELL["g_rcr_armed"], 1)
        flat.w32(CELL["g_rcr_w"], 0x55)
    elif case == "no_canvas":
        flat.w32(A.CANVAS_DATA, 0)
    elif case == "zero_size":
        flat.w32(A.CANVAS_H, 0)
    before = bytes(flat.mu.mem_read(CELL["g_rcr_buf"], 0x60))
    c.run(1)
    assert c.activate and c.activate[0][:2] == (RI, 1) and c.activate[0][2] == flat.sp0
    after = bytes(flat.mu.mem_read(CELL["g_rcr_buf"], 0x60))
    if case in ("guard", "armed"):
        assert after == before and not c.vallocs
    else:
        assert flat.r32(CELL["g_rcr_armed"]) == 0
    assert flat.r32(CELL["g_rcr_armed"]) == (1 if case == "armed" else 0)


@pytest.mark.parametrize("case", ["width", "height", "no_canvas", "not_armed"])
def test_restore_skips(flat, case):
    c = Calls(flat)
    _canvas(flat, W, H, RECTS)
    c.run(1)
    flat.mu.mem_write(Calls.CANVAS_PIX, bytes([0xAB]) * (W * H))
    if case == "width":
        flat.w32(A.CANVAS_W, W + 1)
    elif case == "height":
        flat.w32(A.CANVAS_H, -(H - 1))
    elif case == "no_canvas":
        flat.w32(A.CANVAS_DATA, 0)
    else:
        flat.w32(CELL["g_rcr_armed"], 0)
    c.run(0)
    assert bytes(flat.mu.mem_read(Calls.CANVAS_PIX, W * H)) == bytes([0xAB]) * (W * H)
    assert c.soft == [] and flat.r32(CELL["g_rcr_armed"]) == 0
    assert c.activate[-1][:2] == (RI, 0)


def test_store_grows_only_for_a_bigger_canvas(flat):
    c = Calls(flat)
    _canvas(flat, W, H, RECTS)
    c.run(1)
    c.run(0)
    c.run(1)                                     # same canvas: the store is reused
    c.run(0)
    assert len(c.vallocs) == 1
    flat.w32(A.CANVAS_W, W + 8)
    flat.w32(A.CANVAS_STRIDE, W + 8)
    c.run(1)
    assert len(c.vallocs) == 2 and c.vallocs[1][1] == SL.report_ring_store_bound(W + 8, H)


@pytest.mark.parametrize("on", [0, 1])
def test_registers_and_stack(flat, on):
    from flat_emu import SENT
    c = Calls(flat)
    _canvas(flat, W, H, RECTS)
    if on == 0:
        c.run(1)
    f = c.run(on, ebx=0xB0B0, esi=0x5151, edi=0xD1D1, ebp=0xEBEB)
    assert (f.reg("ebx"), f.reg("esi"), f.reg("edi"), f.reg("ebp")) == (0xB0B0, 0x5151, 0xD1D1, 0xEBEB)
    assert f.reg("esp") == f.sp0 + 8, "RET 4"
    assert f.reg("eip") == SENT


@pytest.mark.parametrize("g", [17, 22, 25, 40])
def test_list_bar_rail_bake_leaves_the_save_under_alone(flat, g):
    """F4 / F7 (harness 2026-12-25, v1 green at 1920x1080): the report's list bar bakes its rail strip while the report
    is up.  The real thunk_rail_bake runs between the open and the hide; the ring must still come back."""
    from flat_emu import SCRATCH, SENT
    c = Calls(flat)
    pix = _canvas(flat, W, H, RECTS)
    c.run(1)
    cells = bytes(flat.mu.mem_read(CELL["g_rcr_buf"], 0x60))
    rail = run_rail_bake(flat.mu, SCRATCH + 0x11000, g, SENT)
    assert bytes(flat.mu.mem_read(CELL["g_rcr_buf"], 0x60)) == cells, "the rail bake wrote the save-under's cells"
    assert rail[2] > 0 and rail[3] > 0, "the rail bake's body did not run (its own rect cells are empty)"
    flat.mu.mem_write(Calls.CANVAS_PIX, bytes([0xAB]) * (W * H))
    c.run(0)
    assert len(c.soft) == 16 and flat.r32(CELL["g_rcr_armed"]) == 0
    cur = bytes(flat.mu.mem_read(Calls.CANVAS_PIX, W * H))
    ring = {(x + i, y) if hz else (x, y + i) for r in RECTS for x, y, n, hz in SL.report_ring_segments(r, W, H)
            for i in range(n)}
    assert all(cur[y * W + x] == pix[y * W + x] for x, y in ring)


def test_no_other_code_touches_the_cells(baked_exe):
    """No code section of the shipped exe holds a cell address of the save-under outside t_rr_status (every imm32 /
    disp32 operand that names one is the dword itself, so a byte search finds them all; a data dword that happens to
    fall in the range would also be reported, and checked by hand).  v1 shared two cells with thunk_rail_bake through
    a duplicated symbol name; see also test_patches_yaml_keys.py."""
    import pefile
    pe = pefile.PE(str(baked_exe), fast_load=True)
    ib = pe.OPTIONAL_HEADER.ImageBase
    lo = min(CELL.values())
    hi = max(CELL[n] + A.CELLS[n][1] for n in CELL)
    assert lo >> 8 == (hi - 1) >> 8                         # one 256-byte page: the three high bytes are fixed
    top = struct.pack("<I", lo)[1:]
    t0, t1 = T_RR, T_RR + len(A.assemble())
    found, mine = [], 0
    for sec in pe.sections:
        if not sec.Characteristics & 0x20000000:          # IMAGE_SCN_MEM_EXECUTE
            continue
        data, base = sec.get_data(), ib + sec.VirtualAddress
        k = data.find(top, 1)
        while k > 0:
            v = struct.unpack_from("<I", data, k - 1)[0]
            if lo <= v < hi:
                if t0 <= base + k - 1 < t1:
                    mine += 1
                else:
                    found.append(f"{base + k - 1:#x}: {v:#x}")
            k = data.find(top, k + 1)
    import capstone
    own = sum(1 for ins in capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32).disasm(A.assemble(), T_RR)
              if any(struct.pack("<I", c)[1:] == top and lo <= c < hi
                     for c in (struct.unpack_from("<I", ins.bytes, i)[0] for i in range(len(ins.bytes) - 3))))
    assert mine == own and not found, (mine, own, found)


# ---- 4. the Thinker bake ---------------------------------------------------------------------------------------------
def test_thinker_bake_carries_the_same_thunk(baked_exe, baked_thinker_exe):
    import pefile
    imgs = [pefile.PE(str(p), fast_load=True).get_memory_mapped_image() for p in (baked_exe, baked_thinker_exe)]
    ib = 0x400000
    for img in imgs:
        assert struct.unpack_from("<I", img, A.REPORTIF_VTBL0 - ib)[0] == T_RR
    b = A.assemble()                             # the assembler is the source: the shipped bytes must be its output
    for img in imgs:
        assert img[T_RR - ib:T_RR - ib + len(b)] == b
