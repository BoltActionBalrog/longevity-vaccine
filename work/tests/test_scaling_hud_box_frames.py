"""The HUD console's box frames, MENU / COMMLINK plates and unit-row arrows (the HUD border audit's second group, P8 /
P9 / P10 / P12, 2026-12-28; src scripts\\assemble_hud_box_frames.py; laws scaling_laws.hud_box_rects / hud_plate_rects
/ hud_unit_arrow_edges / hud_plate_zoom_src, table hud_box_table).

The defects (1.0.4): P8 every frame closer to its panel's right / bottom (4K ring -> stroke 9 / 8, 1920x1080 5 / 3);
P9 an outer -> inner channel different per side (4K box 3 5 / 6); P10 the MENU / COMMLINK band off-centre in its black
slot (a black row under it, a sliver right of COMMLINK); P12 the left unit-row arrow over box 6's inner stroke (g = 30).

Proof layers:
  1. LAW (pure, every g 17..40): every frame edge within 1 px of vanilla x g/16; every outer -> inner channel equal on
     opposite sides and within 1 px of 2 g/16; the ring -> stroke channels equal on opposite sides except the pinned
     one-px pairs (PINNED: symmetry there needs an edge > 1 px off vanilla x g/16 -- the owner's trade); vanilla's shared
     rows kept; the arrows on box 6's inner strokes; the plates' margins within 1 px, T = B, one width, no sliver.
  2. UNIT (Unicorn, the baked bytes): t_hud_plates and t_hud_plate_pin at every g against the law, registers and flags
     transparent (thunk_hud_boxframe v5 / arrowseeds v2: test_scaling_hud_boxframe_parity.py,
     test_arrowseeds_asm_parity.py).
  3. END TO END (image_emu, check_real_paint): run by test_scaling_hud_seed_mirror.test_real_paint on its own boot of
     every g 16..40 (hud_box_frames_emu.draw_rest after its box-9 stage): every other frame through its own engine
     call and the plates' / arrows' content draws composited onto the strip; each frame drawn = the law; ON THE PIXELS
     the dark run gold -> stroke on every panel side = the laws' and within 1 px of vanilla x g/16, the left panel's
     L = R (audit B1); each plate's band fills its window, its black margins = the law's; the arrows' tips abut box 6's
     inner strokes and leave them whole; g = 16 = the pristine image's paint, byte for byte.

COST: layers 1 / 2 are milliseconds; layer 3 adds ~0.3 s of draws to a boot test_scaling_hud_seed_mirror already makes
(no MainWin_build of its own).
"""
from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import scaling_laws as SL  # noqa: E402

G_RANGE = range(SL.HUD_BOX_G_RANGE[0], SL.HUD_BOX_G_RANGE[1] + 1)
#: the ring -> stroke pairs left one px apart (hud_box_asymmetries): symmetric needs an edge > 1 px off vanilla x g/16.
#: Since the report-rule flush (hud_rule_bands option A, OWNER'S RULING 2026-12-29): the left panel's gold -> stroke
#: channels one px apart at g 19 / 22 / 35 / 38 (LEFT_GOLD_RESIDUAL: rule 245 on the seed's fl(245 g/16), 0.88 -
#: 0.94 px early) -- accepted; box 9's bottom vs sides (gold 778 -> stroke = stroke -> gold row 252), one px apart at g
#: 18 / 22 / 25 / 34 / 38 before, is now equal at every g (rule 778 on the seed's mirror edge).
LEFT_GOLD_RESIDUAL = frozenset({19, 22, 35, 38})
PINNED = {
    17: {"unit row ring channel T = B"},
    19: {"left panel gold -> stroke channel L = R"},
    21: {"box 4 bottom on the H188 rule", "centre ring channel L = R"},
    22: {"left panel gold -> stroke channel L = R"},
    23: {"centre ring channel L = R"},
    26: {"centre ring channel L = R"},
    29: {"left panel ring channel T = B", "unit row ring channel T = B", "centre ring channel L = R",
         "centre ring channel T = B"},
    33: {"unit row ring channel T = B"},
    35: {"left panel gold -> stroke channel L = R"},
    37: {"box 4 bottom on the H188 rule", "centre ring channel L = R"},
    38: {"left panel gold -> stroke channel L = R"},
    39: {"centre ring channel L = R"},
}
assert {g for g, s in PINNED.items() if "left panel gold -> stroke channel L = R" in s} == LEFT_GOLD_RESIDUAL
PAIRS = (("box3o", "box3i"), ("box4o", "box4i"), ("box6o", "box6i"), ("box9o", "box9i"))
#: box 9's outer x: hud_box9_outer_rect (F32 v2, the match-opposite-edge-margin rule, owner-approved; unchanged here) --
#: P.l + s(3) / P.r - s(3) - 1 on the right panel's mirror-grid seeds, within 2 px of vanilla x g/16 (its right end up
#: to 1.56 px past, g = 31): proportionate to the PANEL (s(3) each side), the panel itself on the ceil grid.
BOX9_OUTER_X_SLACK = 32


# ============================================================================== 1. law
def _err16(n, x, lo, g):
    """16 x (device edge - vanilla x g/16): a lo edge's first px against n g/16, a hi edge's end (x + 1) against it."""
    return 16 * x - n * g if lo else 16 * (x + 1) - n * g


def _gold(g):
    return SL._hud_gold_bands(g)


def _ring_channels(rects, seeds, g):
    """{name: (a, b)} of the ring -> stroke channels measured from the ring px (seed l / r - 1 / t / b - 1)."""
    lp, cp, sp, rp = seeds["L"], seeds["C"], seeds["S"], seeds["R"]
    r = rects
    e3, p245 = SL._hud_left_gold_edges(g)                   # the left panel's x: from the gold rules (audit B1)
    return {"left panel gold -> stroke channel L = R": (r["box3o"][0] - e3, p245 - 1 - r["box4o"][2]),
            "left panel ring channel T = B": (r["box3o"][1] - lp[1] - 1, lp[3] - 1 - r["box3o"][3] - 1),
            "unit row ring channel T = B": (r["box6o"][1] - sp[1] - 1, sp[3] - 1 - r["box6o"][3] - 1),
            "centre ring channel L = R": (r["box5o"][0] - cp[0] - 1, cp[2] - 1 - r["box5o"][2] - 1),
            "centre ring channel T = B": (r["box5o"][1] - cp[1] - 1, cp[3] - 1 - r["box5o"][3] - 1),
            "box 9 bottom channel = sides": (_gold(g)[1][252][0] - 1 - r["box9o"][3], r["box9o"][0] - _gold(g)[0][778][1])}


def _insets(rects, k):
    """{frame: {side: px}} outer -> inner channels (both inclusive, the outer's stroke K px) on the sides where vanilla
    has one (2 px): box 5's right panel ends 34 px short of its frame, box 9's inner right is the text box's own edge."""
    out = {}
    for o, i in PAIRS:
        a, b = rects[o], rects[i]
        out[o[:4]] = {"L": b[0] - a[0] - k, "T": b[1] - a[1] - k, "R": a[2] - b[2] - k, "B": a[3] - b[3] - k}
    del out["box9"]["R"]
    a, l_ = rects["box5o"], rects["box5a"]
    out["box5"] = {"L": l_[0] - a[0] - k, "T": l_[1] - a[1] - k, "B": a[3] - l_[3] - k}
    return out


@pytest.mark.parametrize("g", G_RANGE)
def test_scaling_frames_within_a_px_of_vanilla(g):
    rects = SL.hud_box_rects(g)
    assert set(rects) == set(SL.HUD_BOX_NAT)
    for name, nat in SL.HUD_BOX_NAT.items():
        for k, lo in enumerate((True, True, False, False)):
            e = _err16(nat[k], rects[name][k], lo, g)
            slack = BOX9_OUTER_X_SLACK if (name, k) in (("box9o", 0), ("box9o", 2)) else 16
            assert abs(e) <= slack, (g, name, "ltrb"[k], e / 16)
    r = SL._hud_box_seeds(g)["R"]
    assert (rects["box9o"][0], rects["box9o"][2]) == SL.hud_box9_outer_rect(r[0], r[2], g)[0::2]


@pytest.mark.parametrize("g", G_RANGE)
def test_scaling_insets_symmetric_and_proportionate(g):
    k = SL.stroke_width(g)
    for frame, ins in _insets(SL.hud_box_rects(g), k).items():
        for a, b in (("L", "R"), ("T", "B")):                      # opposite sides equal
            if a in ins and b in ins:
                assert ins[a] == ins[b], (g, frame, ins)
        assert all(abs(16 * v - 2 * g) <= 16 for v in ins.values()), (g, frame, ins)


@pytest.mark.parametrize("g", G_RANGE)
def test_scaling_ring_channels_symmetric_but_the_pinned(g):
    rects, seeds = SL.hud_box_rects(g), SL._hud_box_seeds(g)
    off = set()
    for name, (a, b) in _ring_channels(rects, seeds, g).items():
        assert abs(a - b) <= 1, (g, name, a, b)
        if a != b:
            off.add(name)
    if (rects["box4o"][3] - (seeds["S"][1] + SL.stroke_width(g) - 1)) != 0:
        off.add("box 4 bottom on the H188 rule")
    assert off == PINNED.get(g, set()), g
    assert {n for n, _px in SL.hud_box_asymmetries(g)} == off


@pytest.mark.parametrize("g", G_RANGE)
def test_scaling_vanilla_shared_rows_kept(g):
    r = SL.hud_box_rects(g)
    assert r["box3o"][1] == r["box4o"][1] and r["box3i"][1] == r["box4i"][1]
    assert r["box3o"][3] == r["box6o"][3] and r["box3i"][3] == r["box6i"][3]
    assert r["box5a"][1] == r["box5b"][1] and r["box5a"][3] == r["box5b"][3]


@pytest.mark.parametrize("g", G_RANGE)
def test_scaling_arrows_abut_box6_inner_strokes(g):
    r, k = SL.hud_box_rects(g)["box6i"], SL.stroke_width(g)
    l8, r10 = SL.hud_unit_arrow_edges(g)
    assert (l8, r10) == (r[0] + k, r[2] - k + 1)
    assert abs(16 * l8 - 143 * g) <= 16 and abs(16 * r10 - 760 * g) <= 16
    rects = SL.hud_unit_arrow_rects((0, 0, 0, 0), 0, 12, 42, g)
    assert rects["btn8"][0] == l8 and rects["btn10"][2] == r10


def _plate_margins(name, rect, g):
    w = SL.hud_strip_w(g)
    h = SL.popup_scale_floor(SL.CONSOLE_STRIP_NATIVE_H, g)
    sl, st, sr, sb = SL.HUD_PLATE_SLOT[name]
    l, t, r, b = rect
    return (l - SL.hud_backdrop_first_col(sl, w), t - SL.hud_backdrop_first_row(st, h),
            SL.hud_backdrop_first_col(sr, w) - r, SL.hud_backdrop_first_row(sb, h) - b)


@pytest.mark.parametrize("g", G_RANGE)
def test_scaling_plates_centred_and_proportionate(g):
    p = SL.hud_plate_rects(g)
    widths = {r[2] - r[0] for r in p.values()}
    assert len(widths) == 1 and abs(16 * widths.pop() - 106 * g) <= 16
    for name, rect in p.items():
        nat, slot = SL.HUD_PLATE_NAT[name], SL.HUD_PLATE_SLOT[name]
        vm = (nat[0] - slot[0], nat[1] - slot[1], slot[2] - nat[2], slot[3] - nat[3])
        m = _plate_margins(name, rect, g)
        assert all(abs(16 * a - v * g) <= 16 for a, v in zip(m, vm)), (g, name, m, vm)
        assert m[1] == m[3], (g, name, m)                          # equal black above and below (vanilla 2 / 2)
        assert abs(16 * (rect[3] - rect[1]) - 14 * g) <= 16
    assert _plate_margins("COMMLINK", p["COMMLINK"], g)[2] == 0     # no sliver right of COMMLINK (vanilla: none)


def test_scaling_table_is_the_laws():
    t = SL.hud_box_table()
    n = len(SL.HUD_BOX_TABLE_ROWS)
    assert len(t) == n * SL.HUD_BOX_TABLE_ROW_BYTES * len(G_RANGE)
    for g in G_RANGE:
        rows = [struct.unpack_from("<4h", t, ((g - G_RANGE[0]) * n + i) * 8) for i in range(n)]
        want = SL.hud_box_rects(g)
        for i, name in enumerate(SL.HUD_BOX_TABLE_ROWS):
            if name in want:
                assert rows[i] == want[name]
            elif name in SL.HUD_PLATE_NAMES:
                assert rows[i] == SL.hud_plate_rects(g)[name]
            elif name == "arrows":
                assert rows[i][:2] == SL.hud_unit_arrow_edges(g)
            else:
                assert rows[i] == SL.hud_box_text_clip({"clip3": "box3", "clip4": "box4"}[name], g)[0]


def test_scaling_native_and_past_the_table_are_identity():
    assert SL.hud_plate_rects(16) == SL.HUD_PLATE_NAT
    eng = (8, 60, 136, 248)
    assert SL.hud_boxframe_rect(0x4B4D73, eng, 16) == eng
    assert SL.hud_boxframe_rect(0x4B4D73, eng, 41) == eng
    assert SL.hud_boxframe_rect(0x4588CF, eng, 30) == eng             # unlisted
    for obj in SL.HUD_PLATE_OBJECTS.values():
        assert SL.hud_plate_zoom_src(obj, 16) is None and SL.hud_plate_zoom_src(obj, 25) == (106, 14)
    assert SL.hud_plate_zoom_src(0x7B5080, 25) is None


# ============================================================================== 2. unit (Unicorn, the baked bytes)
pytest.importorskip("unicorn", reason="unicorn absent")
from unicorn import UC_ARCH_X86, UC_MODE_32, Uc  # noqa: E402
from unicorn.x86_const import (UC_X86_REG_EAX, UC_X86_REG_EBP, UC_X86_REG_EBX, UC_X86_REG_ECX,  # noqa: E402
                               UC_X86_REG_EDI, UC_X86_REG_EDX, UC_X86_REG_EFLAGS, UC_X86_REG_EIP,
                               UC_X86_REG_ESI, UC_X86_REG_ESP)

import apply_patches as ap  # noqa: E402

GPR = (UC_X86_REG_EAX, UC_X86_REG_EBX, UC_X86_REG_ECX, UC_X86_REG_EDX, UC_X86_REG_ESI, UC_X86_REG_EDI, UC_X86_REG_EBP)
MAINWIN, G_VA = 0x7AE820, 0x668740
PENDING, NATW, NATH = 0xA0C534, 0xA0C540, 0xA0C544
STACK = 0x2500000


@pytest.fixture(scope="module")
def caves():
    """{id: (va, bytes)} of the entries this module runs, resolved from patches.yaml."""
    _s, _g, cv, symbols = ap.load_patches(Path(ap.DEFAULT_PATCHES))
    st = ap.build_symbol_table(symbols, cv)
    out = {"_st": st}
    import re
    text = Path(ap.DEFAULT_PATCHES).read_text(encoding="utf-8")
    for name in ("t_hud_plates", "t_hud_plate_pin", "g_hud_box_tbl"):
        m = re.search(r'- id: %s\r?\n\s*offset: (0x[0-9A-Fa-f]+)\r?\n\s*bytes: "([^"]*)"' % name, text)
        va = 0xA0C000 + int(m.group(1), 16)
        out[name] = (va, ap.ByteTemplate(m.group(2)).resolve(va, st))
    return out


def _uc(caves):
    uc = Uc(UC_ARCH_X86, UC_MODE_32)
    uc.mem_map(0xA0C000, 0x40000)
    uc.mem_map(G_VA & ~0xFFF, 0x1000)
    uc.mem_map(0x7AE000, 0x20000)
    uc.mem_map(0x600000, 0x10000)
    uc.mem_map(STACK, 0x10000)
    for name in ("t_hud_plates", "t_hud_plate_pin", "g_hud_box_tbl"):
        uc.mem_write(*caves[name])
    return uc


def _run(uc, va, stop, regs):
    sp = STACK + 0x8000
    for r, v in regs.items():
        uc.reg_write(r, v)
    uc.reg_write(UC_X86_REG_ESP, sp)
    uc.mem_write(stop, b"\xF4")
    try:
        uc.emu_start(va, stop, count=2000)
    except Exception:
        pass
    assert uc.reg_read(UC_X86_REG_EIP) == stop
    assert uc.reg_read(UC_X86_REG_ESP) == sp
    return uc


@pytest.mark.parametrize("g", [12, 16] + list(G_RANGE) + [41, 48])
def test_scaling_plates_thunk_is_the_law(caves, g):
    """t_hud_plates from its push/ret entry: g 17..40 -> the MENU / COMMLINK rects = hud_plate_rects, else untouched;
    exits by `push t_hud_mi_square; ret`; every register and the arithmetic flags preserved."""
    st = caves["_st"]
    uc = _uc(caves)
    mi = st["t_hud_mi_square"]
    rnd = random.Random(g)
    junk = [rnd.randint(-5000, 5000) for _ in range(8)]
    uc.mem_write(MAINWIN + 0xA5C, struct.pack("<8i", *junk))
    uc.mem_write(G_VA, struct.pack("<i", g))
    regs = {r: rnd.getrandbits(32) for r in GPR}
    regs[UC_X86_REG_EFLAGS] = 0x202 | (rnd.getrandbits(12) & 0x8D5)
    _run(uc, caves["t_hud_plates"][0], mi, regs)
    got = struct.unpack("<8i", bytes(uc.mem_read(MAINWIN + 0xA5C, 32)))
    if 16 < g <= 40:
        p = SL.hud_plate_rects(g)
        assert got == p["MENU"] + p["COMMLINK"]
    else:
        assert list(got) == junk
    for r, v in regs.items():
        x = uc.reg_read(r)
        assert (x & 0x8D5 == v & 0x8D5) if r == UC_X86_REG_EFLAGS else x == v, r


@pytest.mark.parametrize("g", [16, 17, 25, 40, 41])
@pytest.mark.parametrize("pending", [0, 1])
@pytest.mark.parametrize("obj", [0x7B1804, 0x7B2350, 0x7B5080])
def test_scaling_plate_pin_is_the_law(caves, g, pending, obj):
    """t_hud_plate_pin: the 2D zoom armed on MENU / COMMLINK at g > 16 -> the native source 106 x 14 (g_btn_nativeW /
    H, [esi+0x4C4] / [esi+0x4C8] = -14), otherwise nothing; exits to 0x607E85; registers and flags preserved."""
    uc = _uc(caves)

    uc.mem_write(G_VA, struct.pack("<i", g))
    uc.mem_write(PENDING, struct.pack("<i", pending))
    uc.mem_write(NATW, struct.pack("<2i", 107, 15))
    uc.mem_write(obj + 0x4C4, struct.pack("<2i", 107, -15))
    rnd = random.Random(g * 7 + pending)
    regs = {r: rnd.getrandbits(32) for r in GPR}
    regs[UC_X86_REG_ESI] = obj
    regs[UC_X86_REG_EFLAGS] = 0x202 | (rnd.getrandbits(12) & 0x8D5)
    _run(uc, caves["t_hud_plate_pin"][0], 0x607E85, regs)
    want = SL.hud_plate_zoom_src(obj, g) if pending == 1 else None
    nat = struct.unpack("<2i", bytes(uc.mem_read(NATW, 8)))
    fld = struct.unpack("<2i", bytes(uc.mem_read(obj + 0x4C4, 8)))
    if want:
        assert nat == want and fld == (want[0], -want[1])
    else:
        assert nat == (107, 15) and fld == (107, -15)
    for r, v in regs.items():
        x = uc.reg_read(r)
        assert (x & 0x8D5 == v & 0x8D5) if r == UC_X86_REG_EFLAGS else x == v, r


CLIP_THUNKS = {"t_hud_clip3": (0x4B4DAB, 0x4B4DCA, "box3"), "t_hud_clip4": (0x4B6A46, 0x4B6A63, "box4")}


def _clip_run(code_va, code, g, bp, regs, stop, tbl):
    """Run code at code_va until stop with a frame at bp: [bp-0x2C..-0x20] and [bp-0x10..-4] the locals, [bp+0xC]."""
    uc = Uc(UC_ARCH_X86, UC_MODE_32)
    uc.mem_map(0xA0C000, 0x40000)
    uc.mem_map(G_VA & ~0xFFF, 0x1000)
    uc.mem_map(0x4B4000, 0x3000)
    uc.mem_map(STACK, 0x10000)
    uc.mem_write(tbl[0], tbl[1])
    uc.mem_write(code_va, code)
    uc.mem_write(stop, b"\xF4")
    uc.mem_write(G_VA, struct.pack("<i", g))
    for off, v in bp.items():
        uc.mem_write(STACK + 0x8000 + off, struct.pack("<i", v))
    for r, v in regs.items():
        uc.reg_write(r, v & 0xFFFFFFFF)
    uc.reg_write(UC_X86_REG_EBP, STACK + 0x8000)
    uc.reg_write(UC_X86_REG_ESP, STACK + 0x7000)
    try:
        uc.emu_start(code_va, stop, count=500)
    except Exception:
        pass
    assert uc.reg_read(UC_X86_REG_EIP) == stop
    assert uc.reg_read(UC_X86_REG_ESP) == STACK + 0x7000
    sgn = lambda v: struct.unpack("<i", struct.pack("<I", v))[0]  # noqa: E731
    return ({r: sgn(uc.reg_read(r)) for r in GPR},
            {off: struct.unpack("<i", bytes(uc.mem_read(STACK + 0x8000 + off, 4)))[0] for off in bp})


@pytest.fixture(scope="module")
def clip_code(caves, bak_path):
    """{thunk: (va, bytes, the pristine block it displaces)} -- the block read from the pristine image."""
    import pefile
    pe = pefile.PE(str(bak_path), fast_load=True)
    img, ib = pe.get_memory_mapped_image(), pe.OPTIONAL_HEADER.ImageBase
    import re
    text = Path(ap.DEFAULT_PATCHES).read_text(encoding="utf-8")
    out = {}
    for name, (site, resume, _b) in CLIP_THUNKS.items():
        m = re.search(r'- id: %s\r?\n\s*offset: (0x[0-9A-Fa-f]+)\r?\n\s*bytes: "([^"]*)"' % name, text)
        va = 0xA0C000 + int(m.group(1), 16)
        out[name] = (va, ap.ByteTemplate(m.group(2)).resolve(va, caves["_st"]), img[site - ib:resume - ib])
    return out


@pytest.mark.parametrize("g", [12, 16] + list(G_RANGE) + [41])
@pytest.mark.parametrize("name", sorted(CLIP_THUNKS))
def test_scaling_clip_thunks(caves, clip_code, name, g):
    """t_hud_clip3 / t_hud_clip4 from their push/ret entry: 17 <= g <= 40 -> at the resume point the registers and
    locals the engine's block would leave for the law's clip (hud_box_text_clip); otherwise exactly the pristine block's
    effect (the displaced block run from the image), esi / edi / ebp untouched."""
    va, code, block = clip_code[name]
    site, resume, box = CLIP_THUNKS[name]
    rnd = random.Random(g * 31 + len(name))
    bp = {o: rnd.randint(50, 2000) for o in (-0x2C, -0x28, -0x24, -0x20, -0x10, -0xC, -8, -4, 0xC)}
    regs = {r: rnd.getrandbits(32) for r in GPR if r != UC_X86_REG_EBP}
    regs[UC_X86_REG_ESI] = SL.popup_scale_floor(3, max(g, 16))
    tbl = caves["g_hud_box_tbl"]
    got_r, got_m = _clip_run(va, code, g, bp, regs, resume, tbl)
    if 16 < g <= 40:
        l, t, r, b = SL.hud_box_text_clip(box, g)[0]
        if box == "box3":
            assert (got_r[UC_X86_REG_ESI], got_r[UC_X86_REG_EAX], got_r[UC_X86_REG_ECX], got_r[UC_X86_REG_EDX]) == (l, l, t, b)
            assert got_r[UC_X86_REG_EBX] == bp[0xC] and (got_m[-0x2C], got_m[-0x24]) == (l, r)
        else:
            assert (got_r[UC_X86_REG_ECX], got_r[UC_X86_REG_EBX], got_r[UC_X86_REG_EDX]) == (l, t, b)
            assert got_r[UC_X86_REG_EAX] == STACK + 0x8000 - 0x10 - (1 << 32) * ((STACK + 0x8000 - 0x10) >> 31)
            assert (got_m[-0x10], got_m[-8]) == (l, r) and got_r[UC_X86_REG_ESI] == regs[UC_X86_REG_ESI]
        assert got_r[UC_X86_REG_EDI] == struct.unpack("<i", struct.pack("<I", regs[UC_X86_REG_EDI]))[0]
    else:
        want_r, want_m = _clip_run(site, block, g, bp, regs, resume, tbl)
        assert (got_r, got_m) == (want_r, want_m)


# ============================================================================== 3. end to end (image_emu)
np = pytest.importorskip("numpy", reason="numpy absent")

#: the dark runs gold -> stroke allowed more than 1 px from vanilla x g/16: box 9's right -- its frame's x is F32 v2's
#: (hud_box9_outer_rect, owner-approved) and rule 1019 grows outward from the right panel's ring column (hud_rule_right_
#: edge, the owner's 2026-12-28 trade): 6 px at g 38 / 39 against 4.75 / 4.875.  Every other run within 1 px
#: (scaling_laws._hud_gold_runs holds them in the frame law's budget).
GOLD_RUN_SLACK = {("box 9 R", 38): 32, ("box 9 R", 39): 32}


def check_real_paint(p: dict, g: int, pristine: dict = None):
    """The end-to-end checks on one paint (hud_box_frames_emu.draw_rest's dict), run by
    test_scaling_hud_seed_mirror.test_real_paint on ITS boot of g (one MainWin_build per g across both modules):
      - every frame as drawn = the law, every painted site seen; the built seeds = the law's;
      - ON THE PIXELS (audit B1 / S2): for every panel side the dark run from the outer stroke to the gold rule beyond it
        (hud_box_frames_emu.gold_runs) = the laws' (law_gold_runs), within 1 px of vanilla's run x g/16, and the left
        panel's L = R;
      - ON THE PIXELS (audit items 3 / 2): every frame's strokes K px at the law's position on every side span
        (stroke_problems) and every corner on vanilla's chamfer in K x K blocks (corner_problems);
      - the box 3 / box 4 text clips the real painters set = the law's (hud_box_text_clips), gaps TEXT_GAPS;
      - the ring channels from the seeds = the law (PINNED pairs one px apart);
      - each plate's band fills its window and its black margins = the law's;
      - the arrows' windows on the law, tips on their outermost columns, box 6's inner strokes left whole;
      - g = 16: the strip = the pristine image's, byte for byte, and its gold runs are vanilla's."""
    import hud_box_frames_emu as H
    assert p["g"] == g
    hud, pre = p["hud"], p["pre"]
    runs = H.gold_runs(hud, H.frame_rects(g), g)
    assert H.stroke_problems(pre, g) == [], (g, H.stroke_problems(pre, g)[:4])      # every stroke on the pixels
    assert H.corner_problems(pre, g) == [], (g, H.corner_problems(pre, g)[:4])      # and every corner (vanilla's
    #   one-px chamfer in K x K blocks, rows / columns -2 .. 3K: hud_box_frames_emu.corner_reference)
    if g == 16:
        assert np.array_equal(hud, pristine["hud"]) and p["windows"] == pristine["windows"]
        assert runs == {s: v for s, _f, _a, _d, _n, v in H.GOLD_SIDES} == H.law_gold_runs(16)
        assert p["clips"] == pristine["clips"] == SL.HUD_TEXT_CLIP_NAT, p["clips"]
        return
    # the text clips the REAL painters set (audit S4) = the law's; their gaps to the drawn inner strokes = TEXT_GAPS
    k0 = SL.stroke_width(g)
    assert p["clips"] == {b: SL.hud_box_text_clip(b, g)[0] for b in SL.HUD_TEXT_BOXES}, (g, p["clips"])
    for b in SL.HUD_TEXT_BOXES:
        gaps = SL.hud_box_text_gaps(SL.hud_box_rects(g)[b + "i"], p["clips"][b], k0)
        assert gaps == TEXT_GAPS[b][g], (g, b, gaps)
    k = SL.stroke_width(g)
    law = SL.hud_box_rects(g)
    # every frame as drawn (its hollow_flat call) = the law, every painted site seen (box 5's second outer site 0x45BE28
    # and the two shared panel painters draw the same rows: test_scaling_hud_boxframe_parity.py)
    assert set(p["frames"]) == set(H.SITE_SET) | {0x45BF3E, 0x45BF66}
    assert p["frames"] == {s: law[SL.HUD_BOX_SITE_ROW[s]] for s in p["frames"]}
    assert p["seeds"] == SL._hud_box_seeds(g)
    # the pixels: gold -> stroke on every side
    assert runs == H.law_gold_runs(g), (g, runs)
    for side, _f, _a, _d, _n, v in H.GOLD_SIDES:
        assert abs(16 * runs[side] - v * g) <= GOLD_RUN_SLACK.get((side, g), 16), (g, side, runs[side], v * g / 16)
    assert runs["left panel L"] - runs["left panel R"] == (1 if g in LEFT_GOLD_RESIDUAL else 0), (g, runs)
    for name, (a, b) in _ring_channels(law, p["seeds"], g).items():
        assert abs(a - b) <= (1 if name in PINNED.get(g, ()) else 0), (g, name, a, b)
    # each plate's band fills its window; its black margins = the law's
    for name in SL.HUD_PLATE_NAMES:
        win = p["windows"][name]
        assert win == SL.hud_plate_rects(g)[name]
        m = H.black_margins(hud, win)
        assert m["band"] == win, (g, name, m)
        lm = _plate_margins(name, win, g)
        assert (m["L"], m["T"], m["R"], m["B"]) == lm, (g, name, m, lm)
    # the arrows: windows on the law, tips on their outermost columns, box 6's inner strokes left whole
    b6 = law["box6i"]
    l8, r10 = SL.hud_unit_arrow_edges(g)
    w8, w10 = p["windows"]["arrow8"], p["windows"]["arrow10"]
    assert w8[0] == l8 and w10[2] == r10
    a8, a10 = p["buttons"]["arrow8"], p["buttons"]["arrow10"]
    assert (a8[:, 0] != H.KEY).any() and (a10[:, -1] != H.KEY).any()
    rows = slice(max(w8[1], b6[1]), min(w8[3], b6[3] + 1))
    for x in list(range(b6[0], b6[0] + k)) + list(range(b6[2] - k + 1, b6[2] + 1)):
        assert np.array_equal(hud[rows, x], pre[rows, x]), (g, x)


#: the stroke -> text-clip gaps (L, T, R, B) of box 3 / box 4 at every g (audit S4): equal on opposite sides, one T
#: for both boxes; 1.0.4 had e.g. box 4 1 / 1 / 2 / 2 at g 21 / 25 and 001f9458 0 / 1 / 2 / 1 there.
TEXT_GAPS = {b: {g: SL.hud_box_text_gaps(SL.hud_box_rects(g)[b + "i"], SL.hud_box_text_clip(b, g)[0],
                                         SL.stroke_width(g)) for g in G_RANGE} for b in SL.HUD_TEXT_BOXES}
#: (cx, cy) per g, box 3 then box 4 -- the law's choice, pinned (S1: least edge error first).  g 18 / 19 / 28 / 34 / 35
#: follow the frames the report-rule flush moved (2026-12-29): every clip edge still within 1 px, gaps equal L = R.
TEXT_GAPS_PINNED = {
    17: ((2, 2), (2, 2)), 18: ((2, 2), (2, 2)), 19: ((3, 3), (3, 3)), 20: ((2, 2), (2, 2)), 21: ((3, 3), (3, 3)),
    22: ((3, 3), (3, 3)), 23: ((4, 3), (4, 3)), 24: ((4, 4), (4, 4)), 25: ((3, 3), (2, 3)), 26: ((3, 3), (3, 3)),
    27: ((3, 3), (3, 3)), 28: ((3, 4), (3, 4)), 29: ((3, 3), (4, 3)), 30: ((3, 3), (4, 3)), 31: ((4, 4), (4, 4)),
    32: ((4, 4), (4, 4)), 33: ((4, 4), (4, 4)), 34: ((4, 4), (4, 4)), 35: ((5, 5), (5, 5)), 36: ((4, 4), (4, 4)),
    37: ((5, 5), (5, 5)), 38: ((5, 5), (5, 5)), 39: ((6, 5), (6, 5)), 40: ((6, 6), (6, 6))}
#: where no symmetric clip keeps every edge within 1 px of vanilla x g/16 (the owner's list): 1.125 px, as 1.0.4
TEXT_CLIP_OUT = {17: {"box3", "box4"}, 25: {"box3"}, 33: {"box3", "box4"}}


@pytest.mark.parametrize("g", G_RANGE)
def test_scaling_text_clips(g):
    """Audit S4 by the law: box 3's / box 4's text clips from the drawn inner frames -- gaps equal on opposite sides
    (pinned per g), never below 1.0.4's smaller gap on that axis, the two first lines level (one top), every clip edge
    within 1 px of vanilla x g/16 but at TEXT_CLIP_OUT (1.125 px there, never worse than 1.0.4's worst edge); at
    g = 32 (2x) every edge exactly vanilla x 2 (S1: edge error ranks above any 1.0.4-like wider gap)."""
    if g == 32:
        for b in SL.HUD_TEXT_BOXES:
            assert SL.hud_box_text_clip(b, g)[0] == tuple(2 * v for v in SL.HUD_TEXT_CLIP_NAT[b])
    k = SL.stroke_width(g)
    clips = SL.hud_box_text_clips(g)
    assert clips["box3"][0][1] == clips["box4"][0][1]
    assert (clips["box3"][1], clips["box4"][1]) == TEXT_GAPS_PINNED[g]
    for b in SL.HUD_TEXT_BOXES:
        clip, (cx, cy), within = clips[b]
        gaps = SL.hud_box_text_gaps(SL.hud_box_rects(g)[b + "i"], clip, k)
        assert gaps == (cx, cy, cx, cy) == TEXT_GAPS[b][g]
        old = SL.hud_box_text_gaps(SL.hud_box_rects_deployed(g)[b + "i"], SL.hud_box_text_clip_engine(b, g), k)
        assert cx >= min(old[0], old[2]) and cy >= min(old[1], old[3]), (g, b, gaps, old)
        err = max(abs(16 * c - n * g) for c, n in zip(clip, SL.HUD_TEXT_CLIP_NAT[b]))
        old_err = max(abs(16 * c - n * g) for c, n in zip(SL.hud_box_text_clip_engine(b, g), SL.HUD_TEXT_CLIP_NAT[b]))
        assert within == (b not in TEXT_CLIP_OUT.get(g, ())) and (err <= 16 if within else err <= min(18, old_err))


@pytest.mark.parametrize("g", G_RANGE)
def test_scaling_frame_gaps(g):
    """Audit item 5: the gaps between neighbouring frames within 1 px of vanilla x g/16 -- box 3 | box 4 (4), box 3 |
    box 6 (3), box 4 / box 6 (3), the box-5 panels (3), box 5b's right stroke -> box 5's (34, K-px strokes apart)."""
    r, k = SL.hud_box_rects(g), SL.stroke_width(g)
    for name, px, v in (("box 3 | box 4", r["box4o"][0] - r["box3o"][2] - 1, 4),
                        ("box 3 | box 6", r["box6o"][0] - r["box3o"][2] - 1, 3),
                        ("box 4 / box 6", r["box6o"][1] - r["box4o"][3] - 1, 3),
                        ("box 5 panels", r["box5b"][0] - r["box5a"][2] - 1, 3),
                        ("box 5b -> box 5 right", r["box5o"][2] - r["box5b"][2] - k, 34)):
        assert abs(16 * px - v * g) <= 16, (g, name, px, v * g / 16)


@pytest.mark.parametrize("g", G_RANGE)
def test_scaling_left_panel_gold_channels_symmetric(g):
    """Audit B1: the left panel's L / R dark runs (gold rule 3's inner edge -> box 3's stroke, box 4's stroke -> gold
    rule 245's) are equal by the laws at every g but LEFT_GOLD_RESIDUAL (L one px wider: the owner's ruling of
    2026-12-29, report-rule flush) and within 1 px of vanilla's 4 x g/16 (the pixels: check_real_paint)."""
    import hud_box_frames_emu as H
    runs = H.law_gold_runs(g)
    assert runs["left panel L"] - runs["left panel R"] == (1 if g in LEFT_GOLD_RESIDUAL else 0), (g, runs)
    assert abs(16 * runs["left panel L"] - 4 * g) <= 16


@pytest.mark.parametrize("g", G_RANGE)
def test_scaling_gold_runs_proportionate(g):
    """Audit S2 by the laws: every dark run gold rule -> outer stroke within 1 px of vanilla's run x g/16 (GOLD_RUN_SLACK
    apart) -- an edge and a rule each within 1 px put the centre's right run 1.25 px off at g 27 before the frame law
    held the runs too (_hud_gold_runs)."""
    import hud_box_frames_emu as H
    runs = H.law_gold_runs(g)
    for side, _f, _a, _d, _n, v in H.GOLD_SIDES:
        assert abs(16 * runs[side] - v * g) <= GOLD_RUN_SLACK.get((side, g), 16), (g, side, runs[side], v * g / 16)
