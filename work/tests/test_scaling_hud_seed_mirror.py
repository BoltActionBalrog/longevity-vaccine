"""F32 (2026-10-25): the HUD strip's right console panel on the mirror grid.

DEFECT (user shots, 4K): on the map HUD and every HQ report console the right console panel's whole inner chain sat
1 px left of the mirror of the left panel (F2 da50 / d5a0 / d528 at 2587 / 2594 / 2601, mirrors 2588 / 2595 / 2602;
the F6 ORBITAL ATTACK VIEW target buttons 560 vs 561 wide).  thunk_hud_seedscale floored each seed alone:
fl(245g/16) + fl(779g/16) = 64g - 1 at every g that is not a multiple of 16 (the left panel +0xD80 (4, 56, 245, 252)
and the right +0xD90 (779, 56, 1020, 252) are vanilla's exact mirror pair), and where 1020g/16 is fractional the
outer edge too (1920x1080 / 1600x1200: the whole panel 1 px left, stroke sums W - 2).

Laws (scaling_laws.py): hud_seed_x / hud_seed_scaled (the right-panel x fields HUD_SEED_MIRROR_FIELDS on the mirror
grid W' - fl((1024 - x)g/16) == ceil(x*g/16)), hud_map_btn_pair (one width for the WORLD / DETAIL map buttons),
hud_boxframe_rect / hud_box_rects (the box-9 frames on the same grid).  Ports: thunk_hud_seedscale v2 +
g_hud_seedtable v2 + t_hud_btnpair (assemble_hud_seed_mirror.py), thunk_hud_boxframe v3 + g_hud_nat_table
(assemble_hud_widgets.py; its parity guard is test_scaling_hud_boxframe_parity.py).

F32 v2 (audit-w2C): the console backdrop stretch made mirror-symmetric (hud_backdrop_col_map, port t_hb_mirror: GDI
sends centre-NN ties to the upper texel, so the right panel's art strokes ran one column wider than their left mirrors
at g 24 / 40 ...); the box-9 inner frame's right edge exclusive and the outer frame nested s(3) inside the panel on both
sides (hud_box9_outer_rect, port t_box9_outer); the map-button pair's width (R - L - s(2)) >> 1.

Proof layers, all on the real bytes of conftest's shared `baked_exe`:
  1. law sweeps (g 16..64) incl. the per-edge-floor mutant (the v1 thunk), the backdrop map vs GDI's, box 9;
  2. UNIT: the seedscale -> t_hud_btnpair -> t_hud_mi_square chain from its call-redirect frame on a random native
     table == the law, registers / flags / frame preserved; the bit-15 marks are exactly HUD_SEED_MIRROR_FIELDS;
  3. END TO END on image_emu (the real MainWin_build): (a) the whole seed table at every g 16..40 == the law of the
     pristine image's own natives, g = 16 == the pristine table; the bake with the marks cleared in memory reproduces
     the defect (4K +0xD90 = 1947 -> screen 2587); (b) test_real_paint, at every g 16..40, the real paint chain -- the
     stretched backdrop (and the same boot's stretch without t_hb_rules), MainWin_tile_panels via its wrapped call
     site (t_hb_band at its epilogue), the box-9 painter (thunk_hud_boxframe / t_box9_outer -> hollow_flat), a big-centre screen opening and
     closing (the save-under snapshot, slide_show's and slide_hide's flag-2 tails) and the report console chrome
     (ReportIf_ctor, init_report_screen, ReportIf_console_chrome): every right-half tie column of the stretch is its
     left neighbour, t_hb_rules' canvas is the law's ops on it (hud_rule_ops) and the tiles leave every ring rule's
     band (hud_rule_band_restore), every console gold rule is K px with its dither on the stripe law against the
     NATIVE art on the HUD and under the bezel, every panel edge shows its native lines, the strip comes back byte for
     byte; at the tie-column g 19 / 20 / 22 /
     24 / 25 / 28 / 36 / 40 the tile edges and the stroke runs (abutting same-colour art columns included) mirror on
     every panel-body row of the HUD and the chrome, box 9's channels to the panel are equal; g = 16 == the pristine
     canvases; (c) the bake with the backdrop site pointed back at t_hud_backdrop differs only on the tie columns
     (g 24 / 40).

3b also runs, on the same boot, test_scaling_hud_box_frames.check_real_paint (the HUD border audit's group 2: every
other box frame through its engine call, the MENU / COMMLINK plates and the unit-row arrows, measured on the pixels).

COST: 3a is one boot per image per worker (~1 s, three images) + ~5 ms per g.  3b / 3c re-run MainWin_build with its
pcx art per item (~3-5 s each, 25 + 2 items + one native boot per worker, split across xdist by g): the strokes are the
engine's stretched console art plus the chrome's own frames -- no lighter path draws them, and the defect lives in
exactly that composition; which ring line the stretch loses changes at every g.
"""
from __future__ import annotations

import functools
import random
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

np = pytest.importorskip("numpy", reason="numpy absent")
pytest.importorskip("unicorn", reason="unicorn absent")
pefile = pytest.importorskip("pefile", reason="pefile absent")
from unicorn import UC_ARCH_X86, UC_MODE_32, Uc  # noqa: E402
from unicorn.x86_const import (  # noqa: E402
    UC_X86_REG_EAX, UC_X86_REG_EBP, UC_X86_REG_EBX, UC_X86_REG_ECX, UC_X86_REG_EDI, UC_X86_REG_EDX,
    UC_X86_REG_EFLAGS, UC_X86_REG_EIP, UC_X86_REG_ESI, UC_X86_REG_ESP)

import apply_patches as ap  # noqa: E402
import scaling_laws as SL  # noqa: E402

MAINWIN = 0x7AE820
G_VA, SW_VA, SH_VA = 0x668740, 0x9B7B1C, 0x9B7B20
SEEDSCALE_SITE, SEEDSCALE_RET, BUFFER_LOAD_PCX = 0x459E8A, 0x459E8F, 0x5D7DE0
MI_FIELDS = (0xA2C, 0xA30, 0xA3C, 0xA48, 0xA4C)          # t_hud_mi_square's five writes (law hud_mi_btn_rect)
STRIP_RECT = (0xA1C, 0xA20, 0xA24, 0xA28)                 # recomputed by seedscale, not in the table
LEFT_PANEL, RIGHT_PANEL = 0xD80, 0xD90
ALL_G = range(16, 41)
HEAP = 0x30000000


def _res(g):
    return 64 * g, 48 * g                                 # g_popup_scale_num = floor(16 * min(W/1024, H/768)) = g


def _ceil(x, g):
    return -((-x * g) >> 4)


# ============================================================================== 1. laws
@pytest.mark.parametrize("g", range(16, 65))
def test_hud_seed_ceil_equals_mirror(g):
    """The mirror form W' - fl((1024 - x)g/16) is the ceil image (x*g + 15) >> 4 the thunk computes, for every strip x
    (W' = fl(1024g/16) = 64g exactly); off the mirror grid it is the plain floor; g <= 16 the identity."""
    if g > 16:
        assert SL.hud_strip_w(g) == 64 * g
    for x in range(0, SL.HUD_STRIP_NATIVE_W + 1):
        if g <= 16:
            assert SL.hud_seed_x(x, g, True) == SL.hud_seed_x(x, g, False) == x
            continue
        assert SL.hud_seed_x(x, g, True) == _ceil(x, g) == (x * g + 15) >> 4
        assert SL.hud_seed_x(x, g, False) == (x * g) >> 4


@pytest.mark.parametrize("g", range(16, 65))
def test_scaling_right_panel_mirrors_left_panel(g):
    """Every right-panel x seed is the device mirror of its vanilla mirror partner's floor image, so the panel pair
    sums to the strip width on both edges (strokes on Wd - 1) at every g; the v1 per-edge floor (the mutant) does not
    at any g that is not a multiple of 16."""
    W = SL.hud_strip_w(g)
    left, right = (4, 56, 245, 252), (779, 56, 1020, 252)
    assert all(a + b == SL.HUD_STRIP_NATIVE_W for a, b in ((left[0], right[2]), (left[2], right[0])))
    sc = SL.hud_seed_scaled
    assert sc(0xD80, 4, g) + sc(0xD98, 1020, g) == W
    assert sc(0xD88, 245, g) + sc(0xD90, 779, g) == W
    for x in range(0, SL.HUD_STRIP_NATIVE_W + 1):                     # any right-panel x mirrors its partner
        assert sc(0xD90, SL.HUD_STRIP_NATIVE_W - x, g) == W - sc(0xD80, x, g)
    floor_ok = SL.popup_scale_floor(245, g) + SL.popup_scale_floor(779, g) == W
    assert floor_ok == (g <= 16 or g % 16 == 0)
    for f in SL.HUD_SEED_MIRROR_FIELDS:                                # the y / other fields keep the floor
        assert sc(f + 4, 100, g) == SL.popup_scale_floor(100, g)


@pytest.mark.parametrize("g", range(16, 65))
def test_scaling_map_btn_pair(g):
    """WORLD / DETAIL: one width (R - L - s(2)) >> 1 within 1 px of 54g/16, outer edges on the mirror grid, the seam
    s(2) or s(2) + 1."""
    (wl, wr), (dl, dr) = SL.hud_map_btn_pair(g)
    if g <= 16:
        assert (wl, wr, dl, dr) == (904, 958, 960, 1014)
        return
    assert wr - wl == dr - dl and abs(16 * (wr - wl) - 54 * g) < 16
    assert (wl, dr) == (_ceil(904, g), _ceil(1014, g))
    assert SL.popup_scale_floor(2, g) <= dl - wr <= SL.popup_scale_floor(2, g) + 1


def test_scaling_map_btn_per_edge_mutants_unequal():
    """Each edge alone -- floor (v1) or the mirror grid -- leaves the two windows 1 px apart at 6 of 24 g."""
    fl = SL.popup_scale_floor
    assert [g for g in range(17, 41) if fl(958, g) - fl(904, g) != fl(1014, g) - fl(960, g)] == [21, 23, 29, 31, 37, 39]
    assert [g for g in range(17, 41) if _ceil(958, g) - _ceil(904, g) != _ceil(1014, g) - _ceil(960, g)] == \
        [17, 19, 25, 27, 33, 35]


@pytest.mark.parametrize("g", range(16, 65))
def test_scaling_backdrop_col_map_is_mirror_and_gdi_but_right_ties(g):
    """The console backdrop map (F32 v2): mirror-symmetric; equal to GDI's centre-NN (ties to the upper texel,
    nn_center_index) on every column but the right-half ties, where it is GDI's texel of the column before (the copy
    t_hb_mirror makes).  Without the copy the right strokes run one column wider at the ties: 4K art 779 -> 1947..1949
    against 244 -> 610..611."""
    n, src = SL.hud_strip_w(g), SL.HUD_STRIP_NATIVE_W
    m = SL.hud_backdrop_col_map(n, src)
    gdi = [SL.nn_center_index(d, n, src) for d in range(n)]
    ties = set(SL.hud_backdrop_tie_cols(n, src))
    assert all(m[n - 1 - d] == src - 1 - m[d] for d in range(n))
    assert all(m[d] == (gdi[d - 1] if d in ties else gdi[d]) for d in range(n))
    assert all(gdi[d] != gdi[d - 1] for d in ties)                   # every tie copy is a real change
    if g == 40:
        assert [d for d in range(n) if gdi[d] == 779] == [1947, 1948, 1949]
        assert [d for d in range(n) if m[d] == 779] == [1948, 1949] == [n - 1 - d for d in (611, 610)]


@pytest.mark.parametrize("g", range(17, 65))
def test_scaling_box9_outer_nested_symmetric(g):
    """Box-9 outer frame: s(3) inside the right panel on both sides -> both channels to the tiled interior
    (P.l + 1 .. P.r - 2) are s(3) - 1, and the drawn box stays within 2 px of vanilla x g/16."""
    pl, pr = SL.hud_seed_x(779, g, True), SL.hud_seed_x(1020, g, True)
    l, t, r, b = SL.hud_box9_outer_rect(pl, pr, g)
    assert l - (pl + 1) == (pr - 2) - r == SL.popup_scale_floor(3, g) - 1
    assert abs(16 * l - 782 * g) < 32 and abs(16 * (r + 1) - 1017 * g) < 32
    assert (t, b) == ((211 * g) >> 4, (249 * g) >> 4)


# ============================================================================== 2. unit (Unicorn, the baked bytes)
@pytest.fixture(scope="module")
def symtab():
    _s, _g, caves, symbols = ap.load_patches(Path(ap.DEFAULT_PATCHES))
    return ap.build_symbol_table(symbols, caves)


@pytest.fixture(scope="module")
def image(baked_exe):
    return Path(baked_exe).read_bytes()


class Chain:
    """The baked image under Unicorn; runs thunk_hud_seedscale from its call-redirect frame to Buffer_load_pcx."""

    def __init__(self, data: bytes, symtab):
        pe = pefile.PE(data=data)
        ib = pe.OPTIONAL_HEADER.ImageBase
        mu = self.mu = Uc(UC_ARCH_X86, UC_MODE_32)
        for s in pe.sections:
            va = ib + s.VirtualAddress
            mu.mem_map(va, (max(s.Misc_VirtualSize, s.SizeOfRawData) + 0xFFF) & ~0xFFF)
            mu.mem_write(va, s.get_data())
        mu.mem_map(HEAP, 0x100000)
        self.seedscale = SEEDSCALE_SITE + 5 + struct.unpack("<i", bytes(mu.mem_read(SEEDSCALE_SITE + 1, 4)))[0]
        assert self.seedscale == symtab["thunk_hud_seedscale"]
        tb = symtab["g_hud_seedtable"]
        words = []
        while True:
            w = struct.unpack("<H", bytes(mu.mem_read(tb + 2 * len(words), 2)))[0]
            if w == 0xFFFF:
                break
            words.append(w)
        self.words = words

    def run(self, g: int, natives: dict, regs: dict = None):
        mu = self.mu
        W, H = _res(g)
        for a, v in ((SW_VA, W), (SH_VA, H), (G_VA, 0)):
            mu.mem_write(a, struct.pack("<i", v))
        mu.mem_write(MAINWIN + 0xA00, b"\0" * 0x400)
        for f, v in natives.items():
            mu.mem_write(MAINWIN + f, struct.pack("<i", v))
        sp = HEAP + 0x80000
        mu.mem_write(sp, struct.pack("<I", SEEDSCALE_RET))
        regs = dict(regs or {})
        regs[UC_X86_REG_ESP] = sp
        for r, v in regs.items():
            mu.reg_write(r, v)
        mu.emu_start(self.seedscale, BUFFER_LOAD_PCX, count=100_000)
        assert mu.reg_read(UC_X86_REG_EIP) == BUFFER_LOAD_PCX
        assert mu.reg_read(UC_X86_REG_ESP) == sp and struct.unpack("<I", bytes(mu.mem_read(sp, 4)))[0] == SEEDSCALE_RET
        got_g = struct.unpack("<i", bytes(mu.mem_read(G_VA, 4)))[0]
        return got_g, {o: struct.unpack("<i", bytes(mu.mem_read(MAINWIN + o, 4)))[0] for o in range(0xA1C, 0xE00, 4)}


@pytest.fixture(scope="module")
def chain(image, symtab):
    return Chain(image, symtab)


def test_seedtable_marks_are_the_mirror_fields(chain):
    """97 words, the v1 order and offsets; bit 15 on exactly HUD_SEED_MIRROR_FIELDS."""
    assert len(chain.words) == 97
    assert {w & 0x7FFF for w in chain.words if w & 0x8000} == set(SL.HUD_SEED_MIRROR_FIELDS)
    assert all(w & 0x7FFF < 0x1000 and not w & 0x7000 for w in chain.words)


def _want(g, natives, words):
    """The law for the chain's output table (seedscale, then t_hud_btnpair, t_hud_plates, t_hud_mi_square) on `natives`."""
    want = {}
    for w in words:
        f = w & 0x7FFF
        want[f] = SL.hud_seed_scaled(f, natives[f], g)
    if g > 16:
        w = (want[0xAA4] - want[0xA8C] - SL.popup_scale_floor(2, g)) >> 1   # t_hud_btnpair on whatever the seeds were
        want[0xA94] = want[0xA8C] + w
        want[0xA9C] = want[0xAA4] - w
        s20 = SL.popup_scale_floor(20, g)                     # t_hud_mi_square (its own guard pins it fully)
        for f in (0xA2C, 0xA3C, 0xA4C):
            want[f] = want[f + 8] - s20
        want[0xA30] = want[0xA38] - s20
        want[0xA48] = want[0xA40] + s20
        for name, f in SL.HUD_PLATE_FIELDS.items():         # t_hud_plates (2026-12-28, audit P10): the MENU / COMMLINK
            for k, v in enumerate(SL.hud_plate_rects(g)[name]):   # windows from g_hud_box_tbl, whatever the natives
                want[f + 4 * k] = v
        W, H = _res(g)
        sw, sh = SL.hud_strip_w(g), (257 * g) >> 4
        want[0xA1C] = (W - sw) >> 1
        want[0xA24] = want[0xA1C] + sw
        want[0xA28] = H
        want[0xA20] = H - sh
    return want


@pytest.mark.parametrize("g", ALL_G)                         # ensure_scale clamps g to 16..40
def test_chain_matches_the_law_on_random_natives(chain, g):
    """The real bytes on random natives (0..1100) == the law, every register and the arithmetic flags preserved."""
    rnd = random.Random(g)
    for _ in range(6):
        natives = {w & 0x7FFF: rnd.randint(0, 1100) for w in chain.words}
        regs = {r: rnd.getrandbits(32) for r in (UC_X86_REG_EAX, UC_X86_REG_EBX, UC_X86_REG_ECX, UC_X86_REG_EDX,
                                                    UC_X86_REG_EDI, UC_X86_REG_EBP, UC_X86_REG_ESI)}
        regs[UC_X86_REG_EFLAGS] = 0x202 | (rnd.getrandbits(12) & 0x8D5)
        got_g, out = chain.run(g, natives, regs)
        assert got_g == g
        for r, v in regs.items():
            got = chain.mu.reg_read(r)
            assert (got & 0x8D5 == v & 0x8D5) if r == UC_X86_REG_EFLAGS else got == v, r
        want = _want(g, natives, chain.words) if g > 16 else {f: natives[f] for f in natives}
        for f, v in want.items():
            if g <= 16 and f in STRIP_RECT:
                continue
            assert out[f] == v, (g, hex(f), out[f], v)


# ============================================================================== 3. end to end (image_emu)
def _emu():
    import image_emu as E
    for k, n in (("LoadLibraryA", 1), ("GetProcAddress", 2), ("FreeLibrary", 1)):
        E.NARGS.setdefault(k, n)        # thunk_ed_immfix probes a DLL in MainWin_build; served as "absent" (0)
    return E


class Seeds:
    """One boot of an image; MainWin_build from its entry to the Buffer_load_pcx the seed chain tail-jumps (the seed
    stores, the derivation, seedscale -> btnpair -> mi_square), at any screen."""

    def __init__(self, exe):
        E = self.E = _emu()
        self.e = E.boot(str(exe), 1024, 768, popups=False)

    def table(self, W, H, pre=None):
        E, e = self.E, self.e
        e.w32(E.SW, W)
        e.w32(E.SH, H)
        e.w32(E.GSCALE, 0)
        uc = e.uc
        esp = E.STACK + E.STACK_SZ - 0x1000 - 4
        e.w32(esp, E.SENT)
        uc.reg_write(UC_X86_REG_ESP, esp)
        uc.reg_write(UC_X86_REG_ECX, MAINWIN)
        uc.reg_write(UC_X86_REG_EBP, 0)
        uc.emu_start(0x459680, BUFFER_LOAD_PCX, count=5_000_000)
        assert uc.reg_read(UC_X86_REG_EIP) == BUFFER_LOAD_PCX
        return e.s32(G_VA), {o: e.s32(MAINWIN + o) for o in range(0xA1C, 0xE00, 4)}


@pytest.fixture(scope="module")
def natives(bak_path):
    """The pristine image's own table (no seedscale: its values at the detour are the final ones)."""
    g, t = Seeds(bak_path).table(1024, 768)
    assert t[0xD80] == 4 and t[0xD88] == 245 and t[0xD90] == 779 and t[0xD98] == 1020
    return t


@pytest.fixture(scope="module")
def seeds_new(baked_exe):
    return Seeds(baked_exe)


@pytest.fixture(scope="module")
def seeds_unmarked(baked_exe, tmp_path_factory, symtab):
    """The bake with the bit-15 marks cleared in memory (the seedtable v1 = the per-edge floor of the v1 thunk)."""
    data = bytearray(Path(baked_exe).read_bytes())
    pe = pefile.PE(data=bytes(data), fast_load=True)
    off = pe.get_offset_from_rva(symtab["g_hud_seedtable"] - pe.OPTIONAL_HEADER.ImageBase)
    for i in range(97):
        w = struct.unpack_from("<H", data, off + 2 * i)[0]
        struct.pack_into("<H", data, off + 2 * i, w & 0x7FFF)
    p = tmp_path_factory.mktemp("hud_seed_unmarked") / "unmarked.exe"
    p.write_bytes(bytes(data))
    return Seeds(p)


@pytest.mark.parametrize("g", ALL_G)
def test_real_build_table_is_the_law(seeds_new, natives, chain, g):
    """The real MainWin_build on the bake: every table dword == the law of the pristine natives (the right-panel x on
    the mirror grid, the map buttons one width, the M / I column, the strip rect), the panels mirror on both edges,
    the two map buttons equally wide; g = 16 == the pristine table, dword for dword."""
    got_g, t = seeds_new.table(*_res(g))
    assert got_g == g
    if g == 16:
        assert t == natives
        return
    want = _want(g, natives, chain.words)
    for f in list(want) + [LEFT_PANEL, RIGHT_PANEL]:
        if f in MI_FIELDS:
            continue
        assert t[f] == want[f], (g, hex(f), t[f], want[f])
    for obj, f in SL.HUD_MI_SEED_FIELDS.items():
        assert tuple(t[f + 4 * k] for k in range(4)) == SL.hud_mi_btn_rect(obj, g)
    W = t[0xA24] - t[0xA1C]
    assert W == SL.hud_strip_w(g)
    assert t[0xD80] + t[0xD98] == W and t[0xD88] + t[0xD90] == W
    (wl, wr), (dl, dr) = SL.hud_map_btn_pair(g)
    assert (t[0xA8C], t[0xA94], t[0xA9C], t[0xAA4]) == (wl, wr, dl, dr)


@pytest.mark.parametrize("g", ALL_G)
def test_unmarked_bake_reproduces_the_defect(seeds_unmarked, natives, g):
    """Marks cleared (= v1): the right panel's left edge is the floor, one px left of the mirror at every g that is not
    a multiple of 16 -- 4K: 1947, the shot's da50 at 640 + 1947 = 2587 (mirror 2588)."""
    _g, t = seeds_unmarked.table(*_res(g))
    W = t[0xA24] - t[0xA1C]
    assert t[0xD90] == (779 * g) >> 4
    assert (t[0xD88] + t[0xD90] == W) == (g % 16 == 0)
    if g == 40:
        assert 640 + t[0xD90] == 2587 and 640 + (W - t[0xD88]) == 2588


#: Colour classes for stroke-run measurement: the console art's stroke pixels (canvas index 9) and the chrome's da50
#: K stroke (index 26) render the same green in the game (0x496c3d).  Pinned EMPIRICALLY from the user's shots, not from palette.pcx (whose index 9 is purple): the 4K F2 shot shows the
#: art column next to the right da50 stroke as part of it, audit-w2C gditie.py).  Every other index is its own class.
COLOUR_CLASS = {9: 26}
TIE_GS = [16, 19, 20, 22, 24, 25, 28, 36, 40]


def _cls(img):
    out = img.astype(np.int32)
    for a, b in COLOUR_CLASS.items():
        out[out == a] = b
    return out


BACKDROP_SITE, BACKDROP_RET = 0x459F65, 0x459F6A                 # MainWin_build's console stretch (t_hb_rules)
SLIDE_SHOW_BIG = (0x45D8B6, 0x45D922)       # slide_show's flag-2 tail: the big-centre bezel, the DC0-clipped tile_panels
SLIDE_HIDE_BIG = (0x45DDC5, 0x45DE50)       # slide_hide's flag-2 tail: the centre sprite, tile_panels -> t_cr_tile_exit
SNAP_DL = 0x432060                          # DatalinkIface_on_mode: t_cr_snap_dl's resume (the save-under snapshot)
REGS = (UC_X86_REG_EAX, UC_X86_REG_EBX, UC_X86_REG_ECX, UC_X86_REG_EDX, UC_X86_REG_ESI, UC_X86_REG_EDI, UC_X86_REG_EBP,
        UC_X86_REG_ESP, UC_X86_REG_EFLAGS)


def _syms():
    global _SYMS
    try:
        return _SYMS
    except NameError:
        _s, _g, caves, symbols = ap.load_patches(Path(ap.DEFAULT_PATCHES))
        _SYMS = ap.build_symbol_table(symbols, caves)
        return _SYMS


def _build_with_pre(e, E):
    """MainWin_build with its backdrop call made twice: into t_hb_mirror alone first (-> the canvas without the ring:
    the stretch as 1.0.4 drew it), then, registers restored, the real call and the rest of the build."""
    uc = e.uc
    esp = E.STACK + E.STACK_SZ - 0x1000 - 4
    e.w32(esp, E.SENT)
    uc.reg_write(UC_X86_REG_ESP, esp)
    uc.reg_write(UC_X86_REG_ECX, MAINWIN)
    uc.reg_write(UC_X86_REG_EBP, 0)
    uc.emu_start(0x459680, BACKDROP_SITE, count=0)
    assert uc.reg_read(UC_X86_REG_EIP) == BACKDROP_SITE
    saved = [uc.reg_read(r) for r in REGS]
    e.w32(saved[7] - 4, BACKDROP_RET)
    uc.reg_write(UC_X86_REG_ESP, saved[7] - 4)
    uc.emu_start(_syms()["t_hb_mirror"], BACKDROP_RET, count=0)
    pre = E.canvas_of(e, MAINWIN).copy()
    for r, v in zip(REGS, saved):
        uc.reg_write(r, v)
    uc.emu_start(BACKDROP_SITE, E.SENT, count=0)
    assert uc.reg_read(UC_X86_REG_EIP) == E.SENT
    return pre


def _run_tail(e, E, span):
    uc = e.uc
    base = E.STACK + E.STACK_SZ - 0x8000
    uc.reg_write(UC_X86_REG_EBP, base)
    uc.reg_write(UC_X86_REG_ESP, base - 0x2000)
    if span == SLIDE_HIDE_BIG:
        uc.reg_write(UC_X86_REG_EDI, 0)                       # slide_hide's own `xor edi, edi` @0x45D99F, held to here
    e.w32(base + 0xC, 2)                                      # the flags arg: 2 = big centre
    uc.emu_start(span[0], span[1], count=0)
    assert uc.reg_read(UC_X86_REG_EIP) == span[1]


def _canvas_mem(e):
    c = MAINWIN + 0x444
    return e.r32(c + 0x54), e.s32(c + 0x4A8) * abs(e.s32(c + 0x84))


CONSOLE_PCX_INDEX_OFFSET = 10      # console2_A.pcx index j is game index j + 10 (assemble_stripes_leftovers.load_console)
BUFFER_COLOUR_TABLE = 0xA4         # Buffer+0xA4: a Buffer's RGBQUAD colour table -- what t_hud_backdrop's pair_top reads


@functools.lru_cache(maxsize=1)
def _game_colour_table():
    """Game indices 10..255 as RGBQUADs (B, G, R, 0): console2_A.pcx's own palette, index j at game index j + 10.
    On every index the console's dither pairs use it is the colour the game shows (the 1.0.4 capture's palette;
    test_game_colour_table_is_the_captured_one), so pair_top orders every pair as in game, and every in-game capture
    of the strip, 1024x768 to 3840x2160, matched the paint made with it.  Not every index matches exactly: 43, 67 and
    93 differ by a few levels in game (one channel shows 235 where the pcx has 237 / 236 / 240); none is in a
    dither pair.  The emulator boots with a placeholder table (entry i = (0, 0, i)), under which pair_top picks the
    other member of nearly every pair: every regenerated dither pixel came out in the opposite phase."""
    import config
    from PIL import Image
    pal = Image.open(Path(config.game_dir()) / "console2_A.pcx").getpalette()
    n = 256 - CONSOLE_PCX_INDEX_OFFSET
    return b"".join(bytes((pal[3 * j + 2], pal[3 * j + 1], pal[3 * j], 0)) for j in range(n))


#: game index -> RGB as the game showed it (the 1.0.4 1024x768 console capture, 2026-12-27): members of the console
#: art's vertical dither pairs, the colours pair_top orders.
CAPTURED_RGB = {15: (126, 103, 78), 139: (119, 118, 40), 26: (73, 108, 61), 79: (72, 88, 88), 78: (80, 104, 104),
                210: (83, 120, 116), 82: (42, 49, 48), 83: (27, 33, 31), 146: (57, 50, 18), 147: (48, 41, 15),
                197: (11, 18, 24), 198: (12, 12, 16)}
#: g -> (strip x, first strip row, the indices the game showed there, down the column): the regenerated dither
#: columns' phase in-game, read from v6 captures (2026-12-27 hidden-desktop sweep; v6 PRACX and v6 PRACX + Thinker,
#: both captures of each, all four agree).  Per g, one column of each pair: 15 / 139 (native column 245 at 1216x912
#: (g 19) and 1920x1080 (g 22), 778 at 1600x1200 (g 25), 3 at 3840x2160 (g 40: strip x 7 in the capture, x 8 since
#: the gold-rule law put the rule on [8, 10) -- the stripes run by dest row, so the column moved, not the phase;
#: column 245 at g 19 / 22: strip x 291 / 337 in the captures, 290 / 336 since the report-rule flush put it on the left
#: panel's edge fl(245 g/16), owner 2026-12-29));
#: 26 / 79 (native 2, the left outer
#: dotted separator; at g 40 x 5 in the capture, x 6 since hud_rule_outer_widths widened texel 0 to fill the left
#: edge space -- texel 2 keeps 2 px, the mirror of 1021); 84 / 197 (native 765, right of the centre console); 82 / 147 (native 247); 82 / 83 (native 246,
#: g 40).  The emulation's hud must show the same: the emulator's placeholder colour table inverts the 15 / 139 and
#: 82 / 147 columns at every g here, a table one entry off (pcx j at game j + 9) the 84 / 197 and 82 / 147 ones.  A
#: table in R, G, B order passes them all (pair_top keys on the peak channel and the sum, not their order): the table
#: _paint leaves in the canvas is read back against CAPTURED_RGB too (test_real_paint).
GAME_PIXELS = {19: [(290, 119, (139, 15, 139, 15, 139, 15, 139, 15)),
                    (2, 81, (26, 79, 79, 26, 79, 79, 79, 26)),
                    (908, 80, (84, 84, 197, 84, 197, 84, 197, 84)),
                    (293, 171, (147, 82, 147, 82, 147, 82, 147, 82))],
               22: [(336, 137, (15, 139, 139, 15, 15, 139, 139, 15, 15, 139)),
                    (3, 91, (79, 79, 26, 26, 79, 79, 79, 26)),
                    (1052, 92, (84, 197, 84, 84, 197, 197, 84, 84)),
                    (340, 198, (147, 147, 82, 82, 147, 147, 82, 82))],
               25: [(1216, 156, (15, 15, 139, 139, 15, 15, 139, 139, 15, 15, 139)),
                    (3, 104, (79, 79, 26, 26, 79, 79, 79, 26)),
                    (1195, 105, (84, 84, 84, 197, 197, 84, 84, 197)),
                    (386, 225, (82, 147, 147, 82, 82, 147, 147, 82))],
               40: [(8, 250, (139, 139, 15, 15, 139, 139, 15, 15, 139, 139, 15, 15, 139, 139, 15, 15, 139)),
                    (6, 170, (26, 26, 79, 79, 79, 79, 79, 26)),
                    (1913, 169, (84, 84, 84, 197, 197, 84, 84, 197)),
                    (615, 425, (82, 83, 83, 82, 82, 83, 83, 82)),
                    (617, 292, (82, 82, 147, 147, 82, 82, 147, 147))]}


def test_game_colour_table_is_the_captured_one():
    """_game_colour_table (console2_A.pcx's palette, index j at game index j + 10) gives the dither pairs' members the
    colours the game showed them in, so pair_top orders each pair as in game."""
    try:
        tab = _game_colour_table()
    except OSError as e:
        pytest.skip(f"the game's console2_A.pcx: {e}")
    rgb = lambda i: (tab[4 * (i - 10) + 2], tab[4 * (i - 10) + 1], tab[4 * (i - 10)])   # noqa: E731
    assert {i: rgb(i) for i in CAPTURED_RGB} == CAPTURED_RGB
    for a, b in ((15, 139), (26, 79), (78, 210), (82, 83), (146, 82), (147, 82), (197, 198)):
        assert SL.pair_top_by_colour(a, b, rgb) == SL.pair_top_by_colour(a, b, CAPTURED_RGB.__getitem__), (a, b)


def _paint(exe, g, retarget=None, art_only=False, full=False, boxes=False):
    """The real MainWin_build + MainWin_tile_panels (via its wrapped call site 0x45BC73, the engine's arg 1) + the box-9
    painter + the report console chrome, on one boot.  -> dict: art (canvas right after MainWin_build: the stretched,
    restriped, mirror-copied backdrop), tile (after tile_panels), hud (after box 9), rep (after the chrome), the
    hollow_flat rects keyed by the Buffer_box_sprite site, the 0x45BF39 engine rect, the ReportIf panel rects, seeds.
    retarget: (site VA, new call target) written over a call rel32 before anything runs (an in-memory variant).
    full (g > 16): also pre (the backdrop through t_hb_mirror alone, on the same boot), and after hud a big-centre
    screen as Datalinks opens and closes one: the save-under snapshot (t_cr_snap_dl), slide_show's flag-2 tail -> big
    (and bigmask: the pixels its bezel and DC0 tile left undrawn), slide_hide's -> after."""
    E = _emu()
    e = E.boot(str(exe), *_res(g))
    E.Files(e)
    if retarget:
        va, tgt = retarget
        assert bytes(e.uc.mem_read(va, 1)) == b"\xE8"
        e.uc.mem_write(va + 1, struct.pack("<i", tgt - (va + 5)))
    sites, hf, outer = [], [], []       # observers go in before any code runs: unicorn does not re-hook a cached block

    def on_box(e):
        esp = e.reg(UC_X86_REG_ESP)
        if e.reg(UC_X86_REG_ECX) == MAINWIN + 0x444:
            sites.append(e.r32(esp))
            if e.r32(esp) == 0x45BF3E:
                r = e.r32(esp + 4)
                outer.append(tuple(e.s32(r + 4 * k) for k in range(4)))

    def on_hf(e):
        r = e.r32(e.reg(UC_X86_REG_ESP) + 4)
        hf.append(tuple(e.s32(r + 4 * k) for k in range(4)))
    backdrop_dsts = []

    def on_backdrop(e):                                       # the game palette in the dest canvas's colour table
        dst = e.r32(e.reg(UC_X86_REG_ESP) + 4)                # as t_hud_backdrop reads it (pair_top), every call
        backdrop_dsts.append(dst)
        e.uc.mem_write(dst + BUFFER_COLOUR_TABLE + 4 * CONSOLE_PCX_INDEX_OFFSET, _game_colour_table())
    e.observe(0x5E2DD3, on_box)
    e.observe(0xA0C140, on_hf)                                # thunk_box_thick_hollow_flat (absent in the pristine)
    if g > 16:
        e.observe(_syms()["t_hud_backdrop"], on_backdrop)     # (g <= 16 tail-jumps to the native copy: no pair_top)
    e.call(0x455610, count=0)                                 # load_interface (the console pcx art)
    e.call(0x6168F0, ecx=0x9B90D8, args=(0x40000,))           # Strings_init
    e.call(0x616A00, count=50_000_000)                        # labels_init
    full = full and g > 16
    if full:
        pre = _build_with_pre(e, E)                           # MainWin_build, its stretch twice
    else:
        e.call(0x459680, ecx=MAINWIN, count=0)                # MainWin_build
        assert e.reg(UC_X86_REG_EIP) == E.SENT
    out = {"art": E.canvas_of(e, MAINWIN).copy()}
    assert g <= 16 or (backdrop_dsts and set(backdrop_dsts) == {MAINWIN + 0x444}), backdrop_dsts
    if g > 16:                                                # the canvas's colour table as t_hud_backdrop read it
        out["colour_table"] = bytes(e.uc.mem_read(MAINWIN + 0x444 + BUFFER_COLOUR_TABLE, 4 * 256))
    if full:
        out["pre"] = pre
    if art_only:
        return out
    site = 0x45BC73
    e.call(site + 5 + e.s32(site + 1), ecx=MAINWIN, args=(1,), count=0)
    assert e.reg(UC_X86_REG_EIP) == E.SENT
    out["tile"] = E.canvas_of(e, MAINWIN).copy()
    del sites[:], hf[:], outer[:]
    e.call(0x45BE80, ecx=MAINWIN, count=0)                    # MainWin_draw_box9
    assert e.reg(UC_X86_REG_EIP) == E.SENT
    out["hud"] = E.canvas_of(e, MAINWIN).copy()
    out["box9"] = dict(zip(sites, hf)) if hf else {}
    out["outer"] = outer[0] if outer else None
    out["seeds"] = {o: e.s32(MAINWIN + o) for o in (0xD80, 0xD84, 0xD88, 0xD8C, 0xD90, 0xD94, 0xD98, 0xD9C)}
    out["fields"] = {o: tuple(e.s32(MAINWIN + o + 4 * i) for i in range(4)) for o in (0xD3C, 0xD80, 0xD90, 0xDA0, 0xDB0,
                                                                                      0xDC0, 0xDD0)}
    out["ring_seeds"] = {k: out["fields"][SL.HUD_PANEL_FIELDS[k]] for k in SL.HUD_PANEL_KINDS}
    if full:
        uc = e.uc
        esp = E.STACK + E.STACK_SZ - 0x1000
        e.w32(esp, E.SENT)
        e.w32(esp + 4, 1)
        uc.reg_write(UC_X86_REG_ESP, esp)
        uc.reg_write(UC_X86_REG_ECX, MAINWIN)
        uc.emu_start(_syms()["t_cr_snap_dl"], SNAP_DL, count=0)          # the snapshot, as Datalinks opens
        bits, n = _canvas_mem(e)
        keep = bytes(e.uc.mem_read(bits, n))
        e.uc.mem_write(bits, b"\xfe" * n)                     # 0xFE: no console art index
        _run_tail(e, E, SLIDE_SHOW_BIG)
        out["bigmask"] = E.canvas_of(e, MAINWIN) == 0xFE
        e.uc.mem_write(bits, keep)
        _run_tail(e, E, SLIDE_SHOW_BIG)
        out["big"] = E.canvas_of(e, MAINWIN).copy()
        _run_tail(e, E, SLIDE_HIDE_BIG)
        out["after"] = E.canvas_of(e, MAINWIN).copy()
    ri = 0x885F38
    e.call(0x4AD170, ecx=ri, count=20_000_000)                # ReportIf_ctor
    e.call(0x4A3460, ecx=ri, count=0)                         # init_report_screen (panel copies +0x20 / +0x30)
    e.call(0x4A3D20, ecx=ri, count=0)                         # ReportIf_console_chrome (da50 panel frames)
    assert e.reg(UC_X86_REG_EIP) == E.SENT
    out["rep"] = E.canvas_of(e, MAINWIN).copy()
    out["rects"] = {k: tuple(e.s32(ri + k + 4 * i) for i in range(4)) for k in (0x20, 0x30)}
    if boxes:                                                 # the HUD border audit's group 2 on the same boot
        import hud_box_frames_emu as HBF                      # (hud_box_frames_emu.draw_rest: the strip after box 9
        out["boxes"] = HBF.draw_rest(e, hf, out["box9"], out["hud"])   # written back, every other frame, the plates
    return out                                                # and arrows: test_scaling_hud_box_frames)


@pytest.fixture(scope="module")
def native_paint(baked_exe):
    """The g = 16 paint (== the pristine one: test_real_paint[16]) and the pcx's column dither marks on it."""
    p = _paint(baked_exe, 16, boxes=True)
    p["marks"] = SL.column_dither_marks(p["art"].tolist(), 9)
    return p


@pytest.fixture(scope="module")
def native_art(native_paint):
    """Per native column c of the console art (the g = 16 canvas, == the pristine one: test_real_paint[16]):
    whether it carries the stroke green on the panel-body rows while its mirror column 1023 - c does not (or the other
    way round) -- the art's own (vanilla) stroke-colour asymmetries, e.g. the left outer dotted separator (native 2,
    a 1A / 4F dither) that has no counterpart at 1021."""
    art = _cls(native_paint["art"])[60:186]
    green = [bool((art[:, c] == COLOUR_CLASS[9]).any()) for c in range(1024)]
    return [green[c] != green[1023 - c] for c in range(1024)]


def _run_at(row, x):
    v, a, b = row[x], x, x
    while a > 0 and row[a - 1] == v:
        a -= 1
    while b < len(row) - 1 and row[b + 1] == v:
        b += 1
    return a, b


def _edge_runs_mirror(img, seeds, g, cmap, nat_differs, outer=True):
    """Every panel-body row: the stroke run (same colour class, abutting art columns included) through the left
    panel's last column vs the right panel's first (inner) -- and the outer pair -- mirror exactly about the strip
    centre, except where an extra column's native art column differs from its own mirror (vanilla's art).  A pair
    with a gold rule pixel on either side is _rule_problems' (the outer pair: the left ring column is the black texel
    4, the right one the gold rule 1019, which grows outward from it -- hud_rule_right_edge).
    -> list of (row, left run, right run) that fail."""
    img = _cls(img)
    W = img.shape[1]
    bad = []
    pairs = [(seeds[0xD88] - 1, seeds[0xD90])] + ([(seeds[0xD80], seeds[0xD98] - 1)] if outer else [])
    for y in range((60 * g) >> 4, (186 * g) >> 4):
        row = img[y]
        for xl, xr in pairs:
            if row[xl] in GOLD or row[xr] in GOLD:
                continue
            a, b = _run_at(row, xl)
            c, d = _run_at(row, xr)
            left, right = set(range(a, b + 1)), {W - 1 - x for x in range(c, d + 1)}
            if any(not nat_differs[cmap[x]] for x in left ^ right):
                bad.append((y, (a, b), (c, d)))
    return bad


RING_FIELDS = {"L": 0xD80, "R": 0xD90, "S": 0xDB0, "C": 0xDA0}
BIG_FIELDS = {"L": 0xD80, "R": 0xD90, "C": 0xDC0}       # what slide_show's tile_panels tiles inside its DC0 clip


def _texels(b):
    return np.repeat(np.arange(len(b) - 1), np.diff(b))


def _rule_maps(p):
    """(row texel per strip row, column texel per strip column, column bounds, row bounds) of the strip t_hb_rules
    leaves: hud_rule_bounds on the paint's own seeds."""
    bc, br, _bc0, _br0 = SL.hud_rule_bounds(p["g"], p["ring_seeds"])
    return _texels(br), _texels(bc), bc, br


def _col_texels(p):
    """Column texel of every strip px as t_hb_rules leaves it: the stretch's map, then hud_rule_ops' column copies over
    their rows (the console frame's), so the texture rows above and below keep the stretch's map."""
    g = p["g"]
    h, w = p["tile"].shape
    _bc, _br, bc0, _br0 = SL.hud_rule_bounds(g, p["ring_seeds"])
    img = np.repeat(_texels(bc0)[None, :], h, axis=0)
    for s_, d, y0, y1 in SL.hud_rule_ops(g, p["ring_seeds"])[1]:
        img[y0:y1, d] = img[y0:y1, s_]
    return img


def _canvas_rgb(p):
    ct = p["colour_table"]                                    # the dest canvas's RGBQUADs as t_hb_rules reads them
    return lambda i: (ct[4 * i + 2], ct[4 * i + 1], ct[4 * i])


def _rules_law_art(p, n):
    """scaling_laws.hud_rule_ops on the paint's own stretch (pre: the engine's stretch, restripe and mirror copy):
    each moved row drawn from the native art on the stretch's column map (a marked texel on the restripe's law for its
    dest row), the column copies, the H rules' bands on the stripe law along x -- what t_hb_rules must leave."""
    g, pre = p["g"], p["pre"]
    rows, cols, rects = SL.hud_rule_ops(g, p["ring_seeds"])
    na, marks, rgb = n["art"].astype(np.int32), n["marks"], _canvas_rgb(p)
    out = pre.astype(np.int32)
    cmap = SL.hud_backdrop_col_map(pre.shape[1], SL.HUD_STRIP_NATIVE_W)
    for y, r in rows:
        out[y] = na[r, cmap]
        for x, c in enumerate(cmap):
            if (r, c) in marks:
                v, m = int(na[r, c]), marks[(r, c)]
                t = SL.pair_top_by_colour(v, m, rgb)
                out[y, x] = t if SL.stripe_top(y, g) else v ^ m ^ t
    for s_, d, y0, y1 in cols:
        out[y0:y1, d] = out[y0:y1, s_]
    t = SL.pair_top_by_colour(GOLD[0], GOLD[1], rgb)
    w = out.shape[1]
    for x0, y0, x1, y1, m in rects:
        for x in range(x0, x1):
            out[y0:y1, x] = t if SL.stripe_top(w - 1 - x if m else x, g) else GOLD[0] ^ GOLD[1] ^ t
    return out


def _gold_run(line, lo, hi):
    m = np.isin(line, GOLD)
    a, b = lo, hi
    while a > 0 and m[a - 1]:
        a -= 1
    while b < len(line) and m[b]:
        b += 1
    return a, b


MIRROR_RIGHT = {b for _a, b in SL.HUD_GOLD_MIRROR}


def _rule_problems(p, n, big=False):
    """Every console gold rule on the real canvas -- the HUD after MainWin_tile_panels (t_hb_band included) or, big, the
    big-centre canvas where its bezel and DC0 tile drew nothing -- against the NATIVE art: along every line of its
    extent (its end texels and the lines of the H rules crossing it aside) the gold run through its band is exactly the
    band, K = stroke_width(g) px (where the native neighbouring texel shows gold on that line the run may go on into
    it); a V rule's band carries the pair's top on stripe_top(dest row) rows, the other member below; an H rule's band
    the top on stripe_top(dest column) columns -- from the right (w - 1 - x) for an H mirror pair's right member --
    over its whole extent, closing into the V rules' bands at its corners.
    -> problems."""
    g = p["g"]
    img = p["big"] if big else p["tile"]
    vis = p["bigmask"] if big else np.ones(img.shape, bool)
    na, marks = n["art"], n["marks"]
    rt, ct, bc, br = _rule_maps(p)
    top = SL.pair_top_by_colour(GOLD[0], GOLD[1], _canvas_rgb(p))
    mate = GOLD[0] ^ GOLD[1] ^ top

    def gold_tex(r, c):
        return 0 <= c < 1024 and 0 <= r < 257 and (int(na[r, c]) in GOLD or marks.get((r, c)) in GOLD)
    hbands = [(br[s], br[s + 1], bc[a0], bc[a1 + 1]) for _n, ax, s, (a0, a1) in SL.HUD_GOLD_RULES if ax == "H"]
    bad = []
    for name, axis, s, (a0, a1) in SL.HUD_GOLD_RULES:
        if axis == "V":
            p0, e0 = bc[s], bc[s + 1]
            # the end texel's rows too, where no H rule closes over them (V778's foot at row 253, below the frame)
            end = br[a1 + 1] if not any(y0 <= br[a1] < y1 and x0 <= p0 < x1 for y0, y1, x0, x1 in hbands) else br[a1]
            for y in range(br[a0 + 1], end):
                if any(y0 <= y < y1 and x0 <= p0 < x1 for y0, y1, x0, x1 in hbands) or not vis[y, p0 - 1:e0 + 1].all():
                    continue
                a, b = _gold_run(img[y], p0, e0)
                if not ((a == p0 or gold_tex(rt[y], s - 1)) and (b == e0 or gold_tex(rt[y], s + 1))):
                    bad.append((g, name, "width", y, (a, b), (p0, e0)))
                want = top if SL.stripe_top(y, g) else mate
                if not (img[y, p0:e0] == want).all():
                    bad.append((g, name, "dither", y, img[y, p0:e0].tolist(), want))
        else:
            p0, e0 = br[s], br[s + 1]
            for x in range(bc[a0], bc[a1 + 1]):
                if not vis[p0 - 1:e0 + 1, x].all():
                    continue
                if bc[a0 + 1] <= x < bc[a1]:
                    a, b = _gold_run(img[:, x], p0, e0)
                    if not ((a == p0 or gold_tex(s - 1, ct[x])) and (b == e0 or gold_tex(s + 1, ct[x]))):
                        bad.append((g, name, "width", x, (a, b), (p0, e0)))
                want = top if SL.stripe_top(img.shape[1] - 1 - x if name in MIRROR_RIGHT else x, g) else mate
                if not (img[p0:e0, x] == want).all():
                    bad.append((g, name, "dither", x, img[p0:e0, x].tolist(), want))
    return bad


def _collapse(seq):
    out = []
    for v in seq:
        if not out or out[-1] != v:
            out.append(v)
    return out


#: the visible lines that may differ from native: the centre console's left edge at g = 18 and 21.  Natively its ring
#: column (262) has the black texel 261 and then the gold rule 260 outside it, the right ring column (762) the gold
#: rule 763 directly; the seed mirror puts the two ring columns at mirror places, and the rules 260 / 763 are a mirror
#: pair (hud_rule_bands), so where 260's band ends on C.l (g = 18, 21) the channel has one px for texels 261 / 262:
#: 261 shows on the ring column, 262 under the tile.  Symmetry over 1-px exactness: the owner's ruling of 2026-12-27,
#: as 1.0.4 drew it.  (The unit row's top at g = 17, the third exception up to t_hb_ring, shows now.)
VISIBLE_LINE_EXCEPTIONS = {(18, "C", "left"), (21, "C", "left")}


def _visible_line_problems(p, n):
    """Every console panel edge shows the native sequence of lines at its edge, on the HUD canvas against the NATIVE
    canvas, not against the law: on each untiled body row (column) of the panel, the run-collapsed colour sequence
    from the ring line outward over the pixels mapped to the edge texel and the two outside it equals the native
    sequence of those three texels -- the edge texel's line, then the lines outside it, none missing, none added (a
    dither texel's pair is one colour; run lengths are not compared, so the art's own one-texel offset at the outer
    edges, which makes the left panel's gold column 3 two to three px wide and the right panel's 1019 one, is not a
    difference).  Rows / columns where two of the three texels share a palette index, and other panels' ring lines
    crossing, are skipped; pixels on the ring line mapped inward of the edge texel (a rule one px outside its panel)
    are not part of the sequence.  -> [(g, kind, edge, line, device, native)], minus VISIBLE_LINE_EXCEPTIONS."""
    g, tile = p["g"], p["tile"]
    h, w = tile.shape
    rmap, cmap, _bc, _br = _rule_maps(p)
    nt, na, marks = n["tile"], n["art"], n["marks"]
    tiled = np.zeros(tile.shape, bool)
    for k, o in RING_FIELDS.items():
        l, t, r, b = p["fields"][o]
        tiled[t + 1:b - 1, (l if k in SL.HUD_PANEL_NO_LEFT_RING else l + 1):r - 1] = True
    ring_rows = {v for o in RING_FIELDS.values() for v in (p["fields"][o][1], p["fields"][o][3] - 1)}
    ring_cols = {v for k, o in RING_FIELDS.items() for v in
                 ([] if k in SL.HUD_PANEL_NO_LEFT_RING else [p["fields"][o][0]]) + [p["fields"][o][2] - 1]}

    def classes(texels):
        cl = {GOLD[0]: GOLD, GOLD[1]: GOLD}                   # the rules' dither is regenerated: one gold class
        for tx in texels:
            if tx in marks:
                pr = tuple(sorted((int(na[tx]), int(marks[tx]))))
                if any(cl.get(v, pr) != pr for v in pr):
                    return None
                cl.update({v: pr for v in pr})
        return None if {int(nt[tx]) for tx in texels if tx not in marks} & set(cl) else cl

    bad = []
    for k, o in RING_FIELDS.items():
        if (g, k, "*") in VISIBLE_LINE_EXCEPTIONS:
            continue
        L, T, R, B = SL.HUD_PANEL_NAT[k]
        l, t, r, b = p["fields"][o]
        sides = ([] if k in SL.HUD_PANEL_NO_LEFT_RING else [("left", l, -1, L)]) + [("right", r - 1, 1, R - 1)]
        for e, x0, st, s in sides:
            for y in range(t + 1, b - 1):
                rr = rmap[y]
                if not T + 1 <= rr <= B - 2 or y in ring_rows:
                    continue
                tex = [(rr, s + st * i) for i in range(3)]
                cl = classes(tex)
                xs = [x0 + st * i for i in range(w) if 0 <= x0 + st * i < w and 0 <= (cmap[x0 + st * i] - s) * st <= 2]
                if cl is None or any(tiled[y, x] for x in xs[1:]):
                    continue
                dev = _collapse(cl.get(int(tile[y, x]), int(tile[y, x])) for x in xs)
                nat = _collapse(cl.get(int(nt[tx]), int(nt[tx])) for tx in tex)
                if dev != nat:
                    bad.append((g, k, e, y, dev, nat))
        for e, y0, st, s in (("top", t, -1, T), ("bottom", b - 1, 1, B - 1)):
            for x in range(l + 1, r - 1):
                c = cmap[x]
                if not L + 1 <= c <= R - 2 or x in ring_cols:
                    continue
                tex = [(s + st * i, c) for i in range(3)]
                cl = classes(tex)
                ys = [y0 + st * i for i in range(h) if 0 <= y0 + st * i < h and 0 <= (rmap[y0 + st * i] - s) * st <= 2]
                if cl is None or any(tiled[y, x] for y in ys[1:]):
                    continue
                dev = _collapse(cl.get(int(tile[y, x]), int(tile[y, x])) for y in ys)
                nat = _collapse(cl.get(int(nt[tx]), int(nt[tx])) for tx in tex)
                if dev != nat:
                    bad.append((g, k, e, x, dev, nat))
    return [b_ for b_ in bad if b_[:3] not in VISIBLE_LINE_EXCEPTIONS]


GOLD = (15, 139)


def _gold_art(n):
    """Native texels that can show gold (their index, or their dither pair's other member), computed once per native
    paint and kept in it."""
    if "gold_art" not in n:
        na, marks = n["art"], n["marks"]
        g_ = np.isin(na, GOLD)
        for (r_, c_), m in marks.items():
            if m in GOLD:
                g_[r_, c_] = True
        n["gold_art"] = g_
    return n["gold_art"]


def _rule_axis(t):
    """"H" / "V" for a texel of an H / V gold rule (a corner is the H rule's, as hud_rule_ops paints it), else None:
    the dither phase runs along x on an H rule and along y on a V rule, so only texels of the same kind compare."""
    r, c = t
    for _n, ax, s, (a0, a1) in SL.HUD_GOLD_RULES:
        if ax == "H" and r == s and a0 <= c <= a1:
            return "H"
    for _n, ax, s, (a0, a1) in SL.HUD_GOLD_RULES:
        if ax == "V" and c == s and a0 <= r <= a1:
            return "V"
    return None


def _mirror_problems(p, n):
    """The mirrored edges agree pixel for pixel in the gold rule colour (15 / 139: run lengths and places, so a line
    one px thinner on one side fails): the left panel's right edge vs the right panel's left (the outer edges, one
    texel apart in the art, are _rule_problems'), the side panels' tops and bottoms, the centre console's left vs right -- each over a window
    of two texels either side of the edge, the panel's rows / columns and four texels past them (so a step just past
    the panel shows), every g.  Pixels tiled on either side, other panels' ring lines and the ring's corner rows /
    columns are skipped.  A mismatch passes where vanilla's own art is not mirror-symmetric there (gold-ness of the
    native texels the two pixels show on hud_rule_bounds' boundaries).  Two gold pixels must also be the same pair
    member -- the dither phase -- where the two native texels are mirror texels (c, 1023 - c) of the same colour and
    of the same kind of rule (_rule_axis: vanilla's row 56; a V rule's rows).
    -> [(g, edge pair, y, x, texels)]."""
    g, tile = p["g"], p["tile"]
    h, w = tile.shape
    rmap, cmap, _bc, _br = _rule_maps(p)
    fr = lambda s_: SL.hud_backdrop_first_row(s_, h)     # noqa: E731
    fc = lambda s_: SL.hud_backdrop_first_col(s_, w)     # noqa: E731
    gold_art = _gold_art(n)
    tiled = np.zeros(tile.shape, bool)
    for k, o in RING_FIELDS.items():
        l, t, r, b = p["fields"][o]
        tiled[t + 1:b - 1, (l if k in SL.HUD_PANEL_NO_LEFT_RING else l + 1):r - 1] = True
    ring_rows = {v for o in RING_FIELDS.values() for v in (p["fields"][o][1], p["fields"][o][3] - 1)}
    ring_cols = {v for k, o in RING_FIELDS.items() for v in
                 ([] if k in SL.HUD_PANEL_NO_LEFT_RING else [p["fields"][o][0]]) + [p["fields"][o][2] - 1]}
    gold = np.isin(tile, GOLD)

    cimg = _col_texels(p)

    def texels(y, x):
        return [(int(rmap[y]), int(cimg[y, x]))]

    Lf, Rf, Cf = p["fields"][0xD80], p["fields"][0xD90], p["fields"][0xDA0]
    L_, T_, R_, B_ = SL.HUD_PANEL_NAT["L"]
    C_ = SL.HUD_PANEL_NAT["C"]
    vertical = [("L-right / R-left", Lf, R_ - 2, R_ + 2, T_, B_),
                ("C-left / C-right", Cf, C_[0] - 2, C_[0] + 2, C_[1], C_[3])]
    horizontal = [("L-top / R-top", Lf, T_ - 2, T_ + 2, L_, R_), ("L-bottom / R-bottom", Lf, B_ - 3, B_ + 2, L_, R_)]
    bad = []

    na = n["art"]

    def judge(name, y, x):
        xm = w - 1 - x
        if tiled[y, x] or tiled[y, xm]:
            return
        ta, tb = texels(y, x)[0], texels(y, xm)[0]
        if gold[y, x] != gold[y, xm]:
            if gold_art[ta] == gold_art[tb]:
                bad.append((g, name, int(y), int(x), ta, tb))
        elif gold[y, x] and tile[y, x] != tile[y, xm] and tb[1] == SL.HUD_STRIP_NATIVE_W - 1 - ta[1] \
                and na[ta] == na[tb] and _rule_axis(ta) == _rule_axis(tb) != None:
            bad.append((g, name + " (dither phase)", int(y), int(x), ta, tb))

    for name, f, c0, c1, T0, B0 in vertical:
        l, t, r, b = f
        for y in range(max(fr(T0 - 4), 0), min(fr(B0 + 4), h)):
            if y in ring_rows or (t <= y < b and not T0 + 1 <= rmap[y] <= B0 - 2):
                continue
            for x in range(fc(c0), fc(c1)):
                judge(name, y, x)
    for name, f, r0, r1, L0, R0 in horizontal:
        l, t, r, b = f
        for x in range(max(fc(L0 - 4), 0), fc(R0 + 4)):
            if x in ring_cols or (l <= x < r and not L0 + 1 <= cmap[x] <= R0 - 2) or x >= w // 2 or x < l:
                continue                                      # outside the outer edges: _rule_problems
            for y in range(fr(r0), min(fr(r1), h)):
                judge(name, y, x)
    return bad


@pytest.mark.parametrize("g", range(16, 41))
def test_real_paint(baked_exe, bak_path, native_paint, native_art, g):
    """The real paint chain at every strip from 1024 to 2560 wide (g 16..40), one boot per g.
    RULES (every g > 16): the console backdrop before t_hb_rules (pre: the same boot's stretch through t_hb_mirror
    alone) is the mirror-symmetric stretch -- every right-half tie column == its left neighbour, no exceptions -- and
    the canvas t_hb_rules leaves is exactly the law's ops on it (hud_rule_ops); after MainWin_tile_panels (t_hb_band)
    the strip outside the tiles and on every ring rule's restored line (hud_rule_band_restore) is that art; against
    the native art, on the HUD and on a big-centre screen (Datalinks: snapshot, bezel, DC0 tile), every gold rule is
    K px along its whole extent with its dither on the stripe law (_rule_problems), every panel edge shows its native
    lines (_visible_line_problems), the mirrored edges agree in the gold colour (_mirror_problems); the save-under puts
    the strip back byte for byte when it closes.  MIRROR (g 19 / 20 / 22 / 24 / 25 / 28 / 36 / 40, the tie-column g): the
    panels' tiled interiors mirror about the strip centre, the inner and outer stroke runs -- abutting same-colour art
    columns included -- mirror on every panel-body row of the HUD and of the report chrome (exceptions only where
    vanilla's own art is asymmetric: native_art), the box-9 frames are the law and their channels to the panel art
    equal, the two report panels equally wide.  g = 16 == the pristine image, canvas for canvas.  No whitelist.
    The canvas's colour table holds the game palette when t_hud_backdrop restripes (_game_colour_table), so its dither
    columns come out in the game's phase -- the table read back against CAPTURED_RGB at every g, and the phase
    pinned against in-game captures at g 19 / 22 / 25 / 40, four dither pairs (five at g 40: GAME_PIXELS).
    COST: the rules' sweep is 16 boots more than the mirror g (~3-4 s each, split across xdist by g): the rules it
    checks are the engine's stretch under the engine's tiles, and where each texel lands changes at every g."""
    from test_scaling_hud_box_frames import check_real_paint     # the box frames / plates / arrows (audit group 2)
    if g == 16:                                               # the bake's g = 16 paint is native_paint's
        q = _paint(bak_path, g, boxes=True)
        for k in ("art", "tile", "hud", "rep"):
            assert np.array_equal(native_paint[k], q[k]), k
        assert native_paint["rects"] == q["rects"]
        check_real_paint(native_paint["boxes"], 16, pristine=q["boxes"])
        return
    p = _paint(baked_exe, g, full=True, boxes=True)
    p["g"] = g
    err = None
    try:
        _real_paint_checks(p, g, native_paint, native_art)
    except AssertionError as e:
        err = e
    try:                                                      # its own block: a seed-mirror failure hides no box one
        check_real_paint(p["boxes"], g)
    except AssertionError as e2:
        if err is not None:
            raise AssertionError(f"seed-mirror checks: {err}\nbox-frame checks: {e2}") from e2
        raise
    if err is not None:
        raise err


def _real_paint_checks(p, g, native_paint, native_art):
    """test_real_paint's seed-mirror / rule / mirror checks on one paint of g > 16."""
    art, tile, hud, rep, seeds, pre = p["art"], p["tile"], p["hud"], p["rep"], p["seeds"], p["pre"]
    W, H = hud.shape[1], hud.shape[0]
    assert W == SL.hud_strip_w(g)
    ct = p["colour_table"]                                    # what _paint left in the canvas's table: the game's
    assert {i: tuple(ct[4 * i:4 * i + 4]) for i in CAPTURED_RGB} == \
        {i: (b_, g_, r_, 0) for i, (r_, g_, b_) in CAPTURED_RGB.items()}, g      # RGBQUAD: B, G, R, 0
    for x, y0, col in GAME_PIXELS.get(g, ()):                 # the dither phase the game showed (captures)
        assert hud[y0:y0 + len(col), x].tolist() == list(col), (g, x, hud[y0:y0 + len(col), x].tolist())
    cmap = SL.hud_backdrop_col_map(W, SL.HUD_STRIP_NATIVE_W)
    # (1) the backdrop as stretched (the mirror map), then t_hb_rules: exactly the law's ops on it
    for d in SL.hud_backdrop_tie_cols(W, SL.HUD_STRIP_NATIVE_W):
        assert np.array_equal(pre[:, d], pre[:, d - 1]), d
    want = _rules_law_art(p, native_paint)
    assert np.array_equal(art, want), int((art != want).sum())
    # (1b) MainWin_tile_panels + t_hb_band: outside the tiles the strip is the art; inside, the ring rules' inner lines
    # are the art again where their ring line is gold (hud_rule_band_restore, cut to the clip: the whole strip here)
    tiled = np.zeros(tile.shape, bool)
    for k, o in RING_FIELDS.items():
        l, t, r, b = p["fields"][o]
        tiled[t + 1:b - 1, (l if k in SL.HUD_PANEL_NO_LEFT_RING else l + 1):r - 1] = True
    restored = np.zeros(tile.shape, bool)                     # where the source line holds gold (t_hb_band's gate)
    for hz, s_, d, lo, hi in SL.hud_rule_band_restore(p["ring_seeds"], g):
        if hz:
            restored[d, lo:hi] = np.isin(art[s_, lo:hi], GOLD)
        else:
            restored[lo:hi, d] = np.isin(art[lo:hi, s_], GOLD)
    assert restored.sum() == (restored & tiled).sum()
    assert np.array_equal(tile[~tiled], art[~tiled]) and np.array_equal(tile[restored], art[restored])
    # (1c) every gold rule K px along its whole extent, its dither on the stripe law, against the native art: the HUD
    # and a big-centre screen (where its bezel and tile drew nothing); every panel edge shows its native sequence of
    # lines (_visible_line_problems: none missing, none added); the mirrored edges agree in the gold colour
    rules = _rule_problems(p, native_paint)
    assert rules == [], rules[:4]
    rules = _rule_problems(p, native_paint, big=True)
    assert rules == [], rules[:4]
    vis = _visible_line_problems(p, native_paint)
    assert vis == [], vis[:4]
    mirror = _mirror_problems(p, native_paint)
    assert mirror == [], mirror[:4]
    assert np.array_equal(p["after"], hud), int((p["after"] != hud).sum())
    if g not in TIE_GS:
        return
    # (2) tile interiors mirror
    y = (seeds[0xD84] + seeds[0xD8C]) // 2
    la, lb = _run_at(tile[y], (seeds[0xD80] + seeds[0xD88]) // 2)
    ra, rb = _run_at(tile[y], (seeds[0xD90] + seeds[0xD98]) // 2)
    assert (la + rb, lb + ra) == (W - 1, W - 1), (la, lb, ra, rb)
    # (3) the side panels' stroke runs incl. abutting art (the green stroke class, at the tie-column g only; the gold
    # rules and the centre console's sides are (1c)'s _mirror_problems at every g): HUD and report chrome
    assert _edge_runs_mirror(tile, seeds, g, cmap, native_art) == []
    assert _edge_runs_mirror(rep, seeds, g, cmap, native_art) == []
    # (4) box 9: both frames = the law (hud_box_rects, 2026-12-28 audit P8 / P9), the outer's engine rect =
    # hud_box9_outer_rect (t_box9_outer), channels to the panel art equal
    assert p["box9"][0x45BF66] == SL.hud_box_rects(g)["box9i"]
    assert p["outer"] == SL.hud_box9_outer_rect(seeds[0xD90], seeds[0xD98], g)
    assert p["box9"][0x45BF3E] == SL.hud_box_rects(g)["box9o"]
    yb = (230 * g) >> 4
    cols = np.where(hud[yb] != tile[yb])[0]
    cols = cols[(cols >= seeds[0xD90]) & (cols < seeds[0xD98])]
    fill = {65, 198, 196, 34, 31}                             # the panel tile / box fill indices (audit box9x.py)
    x = seeds[0xD90]
    while tile[yb, x] not in fill:
        x += 1
    art_l = x - 1
    x = seeds[0xD98] - 1
    while tile[yb, x] not in fill:
        x -= 1
    art_r = x + 1
    assert cols.min() - art_l - 1 == art_r - cols.max() - 1, (cols.min(), cols.max(), art_l, art_r)
    # (5) report panels
    L, R = p["rects"][0x20], p["rects"][0x30]
    assert L[2] - L[0] == R[2] - R[0] and L[0] + R[2] == W and L[2] + R[0] == W
    if g == 40:                                               # the F2 shot's columns (strip at x = 640)
        row = _cls(rep)[(160 * g) >> 4]
        assert _run_at(row, seeds[0xD90]) == (2588 - 640, 2589 - 640)          # was 2587..2589 (3 px)
        assert _run_at(row, seeds[0xD88] - 1) == (1250 - 640, 1251 - 640)
    # (6) the report's ring line and every gold rule flush with a panel edge touch on the real paint (option A, owner
    # 2026-12-29: the defect was gold, a dark line, the ring)
    import test_report_close_ring as RCR
    for name, pts in RCR.flush_rule_lines(g, p["ring_seeds"], W, H).items():
        bad = [(x, y, int(rep[y, x])) for x, y in pts if rep[y, x] not in SL.HUD_GOLD_PAIR]
        assert pts and not bad, (g, name, len(bad), bad[:3])


@pytest.mark.parametrize("g", [24, 40])
def test_backdrop_mirror_copy_touches_only_the_ties(baked_exe, symtab, g):
    """The bake with the backdrop site pointed at t_hb_mirror alone (the stretch before t_hb_rules' gold-rule ops) vs
    pointed back at t_hud_backdrop (in memory): the stretched art differs exactly on right-half tie columns, and there
    the mirrored one shows the unmirrored art's left neighbour.  The unmirrored stretch is the audit's C1: at g = 24 /
    40 the right inner art stroke one column wider than the left."""
    new = _paint(baked_exe, g, retarget=(0x459F65, symtab["t_hb_mirror"]), art_only=True)["art"]
    old = _paint(baked_exe, g, retarget=(0x459F65, symtab["t_hud_backdrop"]), art_only=True)["art"]
    W = new.shape[1]
    ties = SL.hud_backdrop_tie_cols(W, SL.HUD_STRIP_NATIVE_W)
    diff = set(np.where((new != old).any(axis=0))[0].tolist())
    assert diff and diff <= set(ties)
    for d in ties:
        assert np.array_equal(new[:, d], old[:, d - 1])
