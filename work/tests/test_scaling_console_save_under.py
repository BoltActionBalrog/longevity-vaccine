"""The console save-under holds everything a big-centre screen paints over (the unit row's gold line after Datalinks).

Datalinks, the diplomacy talk, the diplomacy window and the combat console open with slide_show(win, 2), which draws the
big-centre bezel sprite g:16 on the HUD strip's canvas.  Four snapshot thunks (t_cr_snap and its clones) save a column of
the strip first and t_cr_tile_exit puts it back.  Up to 2026-12-23 the column stopped 2 rows into the unit row, so after
base -> Datalinks -> EXIT the row's right gold line was gone at every g > 16, and at 4K one column on the left too.

Laws: scaling_laws.console_bezel_rect / console_save_under_rect.  Bytes: run from the shipped exe (conftest baked_exe).
"""
from __future__ import annotations

import pathlib
import struct
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import scaling_laws as SL  # noqa: E402

ALL_G = range(17, 65)

# ---------------------------------------------------------------------------------------------------- the law


@pytest.mark.parametrize("g", ALL_G)
def test_column_holds_the_bezel(g):
    l, t, r, b = SL.console_save_under_rect(g)
    bl, bt, br, bb = SL.console_bezel_rect(g)
    assert l <= bl and t <= bt and r >= br and b >= bb
    assert bb == b                      # the bezel's foot is the strip's last row, so nothing shorter will do


@pytest.mark.parametrize("g", ALL_G)
def test_the_old_column_did_not(g):
    # bottom = DB0.top + 2: the sweep must keep failing it, or it could come back
    assert SL.hud_seed_scaled(0xDB4, 188, g) + 2 < SL.console_bezel_rect(g)[3]


def test_the_old_left_edge_missed_a_column_at_4k():
    old = lambda g: SL.hud_seed_scaled(0xD88, 245, g) - 1                    # noqa: E731  (D80.right - 1)
    assert (old(40), SL.console_bezel_rect(40)[0]) == (611, 610)            # measured in game: column 610 was lost
    assert old(22) == SL.console_bezel_rect(22)[0] == 335                   # and at 1920x1080 it was not


def test_measured_strips():
    # MainWin seeds and canvas read from the running game: 1920x1080 (g 22) and native
    assert SL.console_save_under_rect(22) == (335, 0, 1072, 353)
    assert SL.console_bezel_rect(16) == (244, 161, 779, 257)
    assert SL.console_save_under_rect(16) == (244, 0, 779, 257)


# ------------------------------------------------------------------------------------------- the shipped thunks

G_VA, BIG, IAT_VALLOC = 0x668740, 0x7D3930, 0x669134
MW, CANVAS = 0x7AE820, 0x7AEC64
TILE_PANELS, SOFT_UPDATE = 0x45C290, 0x5D5720
D80, D90, DB0 = MW + 0xD80, MW + 0xD90, MW + 0xDB0
CELLS = PCAVE2 = 0xA0C000
CELLS += 0x12790                        # g_cr_buf, L, R, B, armed, mode
PIX, BUF, STUBS, STACK = 0x10000000, 0x20000000, 0x30000000, 0x40000000
SNAPSHOTS = {"t_cr_snap": 0x440380, "t_cr_snap_dl": 0x432060, "t_cmb_snap": 0x422CC0, "t_dw_snap": 0x443C70}


@pytest.fixture(scope="module")
def shipped(baked_exe, patches_path):
    """(pcave2 image from the baked exe, {symbol: va})."""
    pytest.importorskip("unicorn")
    import apply_patches as ap
    import pefile
    pe = pefile.PE(str(baked_exe), fast_load=True)
    rva = PCAVE2 - pe.OPTIONAL_HEADER.ImageBase
    sec = next(s for s in pe.sections if s.VirtualAddress <= rva < s.VirtualAddress + max(s.Misc_VirtualSize, s.SizeOfRawData))
    _s, _g, caves, symbols = ap.load_patches(patches_path)
    return sec.get_data()[rva - sec.VirtualAddress:], ap.build_symbol_table(symbols, caves)


class World:
    """The strip of one scale: seeds, a canvas of its real size, and stubs for the four engine calls."""

    def __init__(self, shipped, g, alloc=True):
        from unicorn import UC_ARCH_X86, UC_MODE_32, Uc
        image, self.sym = shipped
        self.uc = uc = Uc(UC_ARCH_X86, UC_MODE_32)
        self.w, self.h = SL.hud_strip_w(g), SL.popup_scale_floor(SL.CONSOLE_STRIP_NATIVE_H, g)
        uc.mem_map(PCAVE2, (len(image) + 0xFFF) & ~0xFFF)
        uc.mem_write(PCAVE2, image)
        for page in {a & ~0xFFF for a in (G_VA, BIG, IAT_VALLOC, MW, CANVAS, D80, CANVAS + 0x4A8, TILE_PANELS, SOFT_UPDATE,
                                         *SNAPSHOTS.values())}:
            uc.mem_map(page, 0x1000)
        size = (self.w * self.h + 0xFFFF) & ~0xFFFF
        for a, n in ((PIX, size), (BUF, size), (STUBS, 0x1000), (STACK, 0x10000)):
            uc.mem_map(a, n)
        s = lambda field, native: SL.hud_seed_scaled(field, native, g)       # noqa: E731
        self.db0_top = s(0xDB4, 188)
        for va, v in ((G_VA, g), (IAT_VALLOC, STUBS), (CANVAS + 0x54, PIX), (CANVAS + 0x84, -self.h), (CANVAS + 0x4A8, self.w),
                      (D80 + 8, s(0xD88, 245)), (D90, s(0xD90, 779)), (DB0, s(0xDB0, 244)), (DB0 + 4, self.db0_top)):
            self.w32(va, v)
        uc.mem_write(STUBS, b"\xb8" + struct.pack("<I", BUF if alloc else 0) + b"\xc2\x10\x00")      # VirtualAlloc
        uc.mem_write(TILE_PANELS, b"\xc2\x04\x00")
        # soft_update(x, y, w, h): keep h, return
        uc.mem_write(SOFT_UPDATE, b"\x8b\x44\x24\x10\xa3" + struct.pack("<I", STUBS + 0x100) + b"\xc2\x10\x00")

    def w32(self, va, v):
        self.uc.mem_write(va, struct.pack("<I", v & 0xFFFFFFFF))

    def r32(self, va):
        return struct.unpack("<i", self.uc.mem_read(va, 4))[0]

    def call(self, thunk, ecx, arg, until):
        from unicorn.x86_const import UC_X86_REG_ECX, UC_X86_REG_EIP, UC_X86_REG_ESP
        self.uc.mem_write(STACK + 0x8000, struct.pack("<II", STUBS + 0x200, arg))
        self.uc.reg_write(UC_X86_REG_ESP, STACK + 0x8000)
        self.uc.reg_write(UC_X86_REG_ECX, ecx)
        self.uc.emu_start(self.sym[thunk], until, count=20_000_000)
        assert self.uc.reg_read(UC_X86_REG_EIP) == until, thunk

    def column(self):
        l, r, b = (self.r32(CELLS + 4 * k) for k in (1, 2, 3))
        return l, 0, r, b


@pytest.mark.parametrize("thunk", sorted(SNAPSHOTS))
def test_every_snapshot_takes_the_column_of_the_law(shipped, thunk):
    for g in (18, 22, 25, 30, 40):
        w = World(shipped, g, alloc=False)      # no buffer: the thunk leaves after it has stored its rectangle
        w.call(thunk, MW, 1, SNAPSHOTS[thunk])
        assert w.column() == SL.console_save_under_rect(g), g


@pytest.mark.parametrize("g", [22, 25, 40])
def test_the_strip_survives_a_round_trip(shipped, g):
    w = World(shipped, g)
    n = w.w * w.h
    before = (bytes(range(251)) * (n // 251 + 1))[:n]
    w.uc.mem_write(PIX, before)
    w.call("t_cr_snap_dl", MW, 1, SNAPSHOTS["t_cr_snap_dl"])
    l, t, r, b = SL.console_bezel_rect(g)
    r, b = min(r, w.w), min(b, w.h)
    for y in range(t, b):
        w.uc.mem_write(PIX + y * w.w + l, b"\xff" * (r - l))
    assert bytes(w.uc.mem_read(PIX, n)) != before
    w.call("t_cr_tile_exit", MW, 0, STUBS + 0x200)
    assert bytes(w.uc.mem_read(PIX, n)) == before
    # the immediate blit stays above the unit row: its painter has not run yet (a taller one flashes an empty row)
    assert w.r32(STUBS + 0x100) == w.db0_top


# ---------------------------------------------------------------------- the strip's cover over a sliding window

COVER = {"t_slide_cover_s": (0x45D5DE, -0x40), "t_slide_cover_h": (0x45DB79, -0x3C)}


@pytest.mark.parametrize("g", range(8, 65))
def test_the_strip_covers_the_foot_of_a_sliding_window(g):
    # a full-height window reaches 44 native rows under the strip; +1 for the two edges' own rounding
    n = max(g, 16)
    assert SL.slide_strip_cover_h(g) >= (44 * n + 15) // 16 + 1
    assert g > 16 or SL.slide_strip_cover_h(g) == 57


def test_the_native_cover_was_too_short_at_1600x1200():
    # measured: the base ends at screen row 868, the strip starts at 799, so 69 rows overlap and 57 were covered
    assert 57 < 868 - 799 <= SL.slide_strip_cover_h(25) == 89


@pytest.mark.parametrize("thunk", sorted(COVER))
def test_the_shipped_cover_is_the_law(shipped, thunk):
    from unicorn import UC_ARCH_X86, UC_MODE_32, Uc
    from unicorn.x86_const import UC_X86_REG_EBP, UC_X86_REG_ESP
    image, sym = shipped
    resume, cell = COVER[thunk]
    for g in (0, 12, 16, 17, 22, 25, 40, 64):
        uc = Uc(UC_ARCH_X86, UC_MODE_32)
        uc.mem_map(PCAVE2, (len(image) + 0xFFF) & ~0xFFF)
        uc.mem_write(PCAVE2, image)
        for page in (G_VA & ~0xFFF, resume & ~0xFFF, STACK):
            uc.mem_map(page, 0x1000)
        uc.mem_write(G_VA, struct.pack("<I", g))
        uc.reg_write(UC_X86_REG_EBP, STACK + 0x800)
        uc.reg_write(UC_X86_REG_ESP, STACK + 0x400)
        uc.emu_start(sym[thunk], resume, count=50)
        assert struct.unpack("<i", uc.mem_read(STACK + 0x800 + cell, 4))[0] == SL.slide_strip_cover_h(g), g
        assert uc.reg_read(UC_X86_REG_ESP) == STACK + 0x400
