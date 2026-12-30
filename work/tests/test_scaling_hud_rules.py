"""The console's gold rules at one stroke width (group hud_backdrop_stripes: t_hb_rules, t_hb_band, g_hb_rules_tbl; laws
scaling_laws.hud_rule_bands / hud_rule_axis / hud_rule_ops / hud_rule_band_restore / hud_backdrop_col_of).

The defect (owner 2026-12-28, the HUD border audit's findings P2 - P7, P11): console2_A.pcx frames
the console panels with 1-px gold rules (15 / 139).  The strip is its GDI stretch (centre NN rows, the mirror column
map), so the rules came out 1, 2 or 3 px by phase (4K: the left panel's outer rule 3 px, the right panel's 1 px), the
tile covered all but the ring line of the seven rules on a panel ring (1 px at every g), the H rules' 15 / 139
alternation along x was NN-banded, and at g = 17 the unit row's top rule was gone.

1. The law (pure; the pcx where the art is the subject, skipped without it): HUD_GOLD_RULES is the pcx's; the closed
   column map is the stretch's; at every g 17..40 every rule is K = stroke_width(g) px at its anchor (a ring rule on
   its ring line inward, an outside rule flush against its panel, never on a ring line), the mirror pairs are
   mirror-exact, every texel keeps >= 1 px and moves at most 1 px, every ring line keeps its panel's edge texel, every
   anchored edge lies within 1 px of vanilla x g/16; the ops reproduce the boundaries on the texel image; end to end
   (the pcx restriped on the new boundaries, the ops' H bands, a tile, the band restore) every rule shows K px along its
   whole extent, its dither on the stripe law (V: by dest row, H: by dest column), and the restore puts back exactly the
   art the tile covered; g <= 16 / K = 1 do nothing.
2. The shipped bytes (flat image, t_hb_mirror stubbed; the real pcx as source, a random canvas): t_hb_rules == the
   law's ops at every g, its refusals write nothing; g_hb_rules_tbl == the law's table; t_hb_band ==
   hud_rule_band_restore cut to the clip (a big-centre screen, a narrow clip, another `this`, g <= 24), registers and
   the replaced epilogue; the two sites; the region.
The real chain (MainWin_build's stretch through t_hb_rules, MainWin_tile_panels through t_hb_band, a big-centre screen,
the report chrome) is test_scaling_hud_seed_mirror.py::test_real_paint (one boot per g).
COST: the unit is one t_hb_rules run on the flat image (~0.3 s at 4K: up to 14 rows of 2560 px drawn from the pcx),
one per g; the end-to-end art is numpy (~20 ms per g).  Bytes: the shipped exe (conftest baked_exe).
"""
from __future__ import annotations

import functools
import struct
import sys
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

np = pytest.importorskip("numpy")
import scaling_laws as SL  # noqa: E402

KINDS = SL.HUD_PANEL_KINDS
SCALED = range(SL.NATIVE_G + 1, SL.G_MAX + 1)
GOLD = SL.HUD_GOLD_PAIR
RULES = {r[0]: r for r in SL.HUD_GOLD_RULES}
#: the edge each rule's band is anchored on (hud_rule_bands): "lo" its first line, "hi" one past its last
ANCHOR = {"V3": "hi", "V245": "lo", "V260": "hi", "V763": "lo", "V768": "lo", "V778": "hi", "V1019": "hi",
          "H56L": "lo", "H56R": "lo", "H66": "lo", "H172": "lo", "H188": "lo", "H251L": "hi", "H251S": "hi",
          "H252R": "lo"}


def strip(g):
    return SL.hud_strip_w(g), (SL.CONSOLE_STRIP_NATIVE_H if g <= 16 else SL.popup_scale_floor(SL.CONSOLE_STRIP_NATIVE_H, g))


def seeds(g):
    return {k: tuple(SL.hud_seed_scaled(SL.HUD_PANEL_FIELDS[k] + 4 * i, v, g) for i, v in enumerate(SL.HUD_PANEL_NAT[k]))
            for k in KINDS}


def texels(b):
    return np.repeat(np.arange(len(b) - 1), np.diff(b))


@functools.lru_cache(maxsize=1)
def pcx():
    """(art int32 257 x 1024, column_dither_marks, rgb(i) of the game palette: pcx index j at game index j + 10)."""
    import assemble_stripes_leftovers as LO
    import config
    from PIL import Image
    try:
        art = LO.load_console()
        pal = Image.open(Path(config.game_dir()) / "console2_A.pcx").getpalette()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"the game's console2_A.pcx: {e}")
    marks = SL.column_dither_marks(art, 9)
    rgb = lambda i: (pal[3 * (i - 10)], pal[3 * (i - 10) + 1], pal[3 * (i - 10) + 2]) if i >= 10 else (0, 0, 0)  # noqa: E731
    return np.asarray(art, np.int32), marks, rgb


def restriped(rmap, cmap, g):
    """The pcx on a row / column map with t_hud_backdrop's restripe: a marked texel (column_dither_marks) is its pair's
    top (pair_top_by_colour) on stripe_top(dest row) rows, the other member below -- vertical_dither_regen's law."""
    art, marks, rgb = pcx()
    img = art[np.ix_(rmap, cmap)].copy()
    st = np.asarray([SL.stripe_top(y, g) for y in range(len(rmap))])
    rows_of, cols_of = {}, {}
    for y, r in enumerate(rmap):
        rows_of.setdefault(int(r), []).append(y)
    for x, c in enumerate(cmap):
        cols_of.setdefault(int(c), []).append(x)
    for (r, c), m in marks.items():
        if r in rows_of and c in cols_of:
            v = int(art[r, c])
            t = SL.pair_top_by_colour(v, m, rgb)
            for y in rows_of[r]:
                img[y, cols_of[c]] = t if st[y] else v ^ m ^ t
    return img


def h_fill(img, rects, g):
    _a, _m, rgb = pcx()
    t = SL.pair_top_by_colour(GOLD[0], GOLD[1], rgb)
    w = img.shape[1]
    for x0, y0, x1, y1, m in rects:
        for x in range(x0, x1):
            img[y0:y1, x] = t if SL.stripe_top(w - 1 - x if m else x, g) else GOLD[0] ^ GOLD[1] ^ t
    return img


#: the console frame's texel rows (the side panels' top rule .. the right panel's bottom rule) and the V rule that runs
#: on below it, to its last texel row -- pinned here and checked against the pcx (test_frame_rows_are_the_pcx), NOT
#: read from scaling_laws.HUD_FRAME_ROWS, so a change to the law's bounds fails the checks that use these
FRAME = (56, 252)
RUN_ON = {778: 253}


def copy_cols(img, cols):
    for s_, d, y0, y1 in cols:
        img[y0:y1, d] = img[y0:y1, s_]
    return img


def ref_first(g):
    """(first column, first row) of every texel from the stretch's own maps (hud_backdrop_col_map, the centre-NN
    rows), independent of hud_backdrop_first_col / first_row."""
    w, h = strip(g)
    cm = SL.hud_backdrop_col_map(w, SL.HUD_STRIP_NATIVE_W) if g > 16 else list(range(w))
    rm = [SL.nn_center_index(y, h, SL.CONSOLE_STRIP_NATIVE_H) for y in range(h)]
    fc = [cm.index(c) for c in range(SL.HUD_STRIP_NATIVE_W)] + [w]
    fr = [rm.index(r) for r in range(SL.CONSOLE_STRIP_NATIVE_H)] + [h]
    return fc, fr


def tiled_mask(sd, shape):
    m = np.zeros(shape, bool)
    for k in KINDS:
        l, t, r, b = sd[k]
        m[t + 1:b - 1, (l if k in SL.HUD_PANEL_NO_LEFT_RING else l + 1):r - 1] = True
    return m


def apply_copies(img, copies, clip=None):
    """hud_rule_band_restore applied: each copy cut to the clip and the canvas, a pixel only where its source holds a
    gold pair member."""
    h, w = img.shape
    cl, ct, cr, cb = clip or (0, 0, w, h)
    for hz, s, d, lo, hi in copies:
        if hz and 0 <= s < h and max(ct, 0) <= d < min(cb, h):
            a, b = max(lo, cl, 0), min(hi, cr, w)
            if b > a:
                m = np.isin(img[s, a:b], GOLD)
                img[d, a:b][m] = img[s, a:b][m]
        elif not hz and 0 <= s < w and max(cl, 0) <= d < min(cr, w):
            a, b = max(lo, ct, 0), min(hi, cb, h)
            if b > a:
                m = np.isin(img[a:b, s], GOLD)
                img[a:b, d][m] = img[a:b, s][m]
    return img


@functools.lru_cache(maxsize=None)
def law_paint(g):
    """(art, hud, bounds): the strip after t_hb_rules (the pcx restriped on hud_rule_bounds, the H bands filled) and
    after a tile (index 250, no rule colour) and t_hb_band."""
    sd = seeds(g)
    bc, br, bc0, _br0 = SL.hud_rule_bounds(g, sd)
    _rows, cols, rects = SL.hud_rule_ops(g, sd)
    base = restriped(texels(br), texels(bc0), g)          # the stretch on the new rows (the row ops redraw on it)
    art = h_fill(copy_cols(base, cols), rects, g)
    hud = np.where(tiled_mask(sd, art.shape), 250, art)
    hud = apply_copies(hud, SL.hud_rule_band_restore(sd, g))
    return art, hud, (bc, br)


# ---- 1. the law -------------------------------------------------------------------------------------------------
def test_rules_are_the_pcx():
    """HUD_GOLD_RULES = console2_A.pcx: every texel of a rule's extent is gold (15 / 139, or a dither texel of that
    pair); the texels just past either end are not; an H rule's row alternates 15 / 139 along x and carries no vertical
    dither mark between its end texels; a V rule's column is the 15 / 139 vertical dither on its extent's inner rows; a
    rule in HUD_GOLD_ON_RING is its panel's edge texel."""
    art, marks, _rgb = pcx()

    def gold(r, c):
        return int(art[r, c]) in GOLD or marks.get((r, c)) in GOLD
    for name, axis, s, (a0, a1) in SL.HUD_GOLD_RULES:
        at = (lambda i, s=s: (i, s)) if axis == "V" else (lambda i, s=s: (s, i))
        assert all(gold(*at(i)) for i in range(a0, a1 + 1)), name
        joined = {a for n2, ax2, s2, (b0, b1) in SL.HUD_GOLD_RULES if n2 != name and ax2 == axis and s2 == s
                  for a in range(b0, b1 + 1)}                     # the unit row's bottom continues the left panel's
        assert (a0 - 1 in joined or not gold(*at(a0 - 1))) and (a1 + 1 in joined or not gold(*at(a1 + 1))), name
        if axis == "H":
            row = art[s, a0 + 1:a1]                                  # the end texels are the V rules' corners
            assert set(row.tolist()) == set(GOLD) and (row[1:] != row[:-1]).all(), name
            assert not any((s, c) in marks for c in range(a0 + 1, a1)), name
        else:
            assert all(tuple(sorted((int(art[r, s]), marks[(r, s)]))) == GOLD for r in range(a0 + 1, a1)), name
    for name, (k, edge) in SL.HUD_GOLD_ON_RING.items():
        L, T, R, B = SL.HUD_PANEL_NAT[k]
        _n, axis, s, _e = RULES[name]
        assert s == {"top": T, "bottom": B - 1, "right": R - 1}[edge] and axis == ("V" if edge == "right" else "H")
    for a, b in SL.HUD_GOLD_MIRROR:
        ra, rb = RULES[a], RULES[b]
        if ra[1] == "V":
            assert ra[2] + rb[2] == 1023
        else:
            assert ra[2] == rb[2] and ra[3][1] + rb[3][0] == 1023            # inner ends mirror; the outer ends
            assert ra[3][0] + rb[3][1] == 1022                                 # are V3 / V1019: the art's texel


@pytest.mark.parametrize("g", SCALED)
def test_law_closed_forms_are_the_stretch_maps(g):
    """hud_backdrop_first_col / first_row -- what hud_rule_bands anchors every rule on -- are the stretch's own maps
    (the first dest column / row of each texel of hud_backdrop_col_map / the centre-NN rows)."""
    w, h = strip(g)
    fc, fr = ref_first(g)
    mid = SL.HUD_STRIP_NATIVE_W // 2                      # the middle pair 511 / 512: one tie, no closed form
    assert all(SL.hud_backdrop_first_col(c, w) == fc[c] for c in [*range(mid - 1), *range(mid + 1, 2 * mid)]), g
    assert all(SL.hud_backdrop_first_row(r, h) == fr[r] for r in range(SL.CONSOLE_STRIP_NATIVE_H)), g


@pytest.mark.parametrize("g", [*SCALED, 48, 64])
def test_law_col_of_is_the_mirror_map(g):
    w = SL.hud_strip_w(g)
    m = SL.hud_backdrop_col_map(w, SL.HUD_STRIP_NATIVE_W)
    assert [SL.hud_backdrop_col_of(x, w) for x in range(w)] == m


@pytest.mark.parametrize("g", SCALED)
def test_law_bands(g):
    """At g: every rule K px at its anchor; the six H ring rules from (to) their ring line inward, V1019 from its ring
    column outward; the rules flush with a panel edge (HUD_GOLD_FLUSH) on the panel's own edge, just past its ring line
    (option A, owner 2026-12-29); V260 on the stretch's own boundary of texel 261, never on a ring line; V245 / V778
    mirror-exact, V260 / V763 mirror-exact but at V260_V763_OFF (one px: the owner's A3, 2026-12-29); every texel >= 1 px
    and at most 1 px from the stretch's boundaries; every ring line holds its
    panel's edge texel (or that panel's rule; the centre console's left ring may hold texel 261, the same black, where
    column 260's band ends on it); each anchored edge within 1 px of vanilla x g/16; every boundary within 1 px of the
    stretch's but the right panel's outer rule's two edges (anchored on the ring column: 1019 at R.r - 1, under the
    tile to its left; 1020 at R.r - 1 + K, its offset from vanilla x g/16 pinned in RIGHT_EDGE_16THS); every
    placement EXACTLY the law's on the stretch's own maps (ref_first: independent of hud_backdrop_first_col)."""
    w, h = strip(g)
    K = SL.stroke_width(g)
    sd = seeds(g)
    bc, br, bc0, br0 = SL.hud_rule_bounds(g, sd)
    assert bc[-1] == w and br[-1] == h and bc[0] == br[0] == 0
    assert all(b - a >= 1 for a, b in zip(bc, bc[1:])) and all(b - a >= 1 for a, b in zip(br, br[1:]))
    L, R, S, C = (sd[k] for k in KINDS)
    fc, fr = ref_first(g)
    assert bc0 == fc and br0 == fr
    far = [i for i, (a, b) in enumerate(zip(bc, bc0)) if abs(a - b) > 1]
    assert far == FAR.get(g, []), (g, far)
    assert bc[1019] == R[2] - 1 and bc[1020] == R[2] - 1 + K and bc[1018] > R[0]      # 1018 grows under the tile
    assert 16 * bc[1020] - 1020 * g == RIGHT_EDGE_16THS[g]
    assert max(abs(a - b) for a, b in zip(br, br0)) <= 1
    # exact placements: a flush rule on its panel's edge, just past the ring line; V260 from the stretch's edge of
    # texel 261, never on the panel's ring line
    assert (bc[3], bc[4]) == (L[0] - K, L[0])
    assert (bc[245], bc[246]) == (L[2], L[2] + K)
    e = min(fc[261], C[0])
    assert (bc[260], bc[261]) == (e - K, e)
    assert (bc[763], bc[764]) == (C[2], C[2] + K)
    assert (bc[768], bc[769]) == (S[2], S[2] + K)
    assert (bc[778], bc[779]) == (R[0] - K, R[0])
    assert (br[172], br[173]) == (C[3], C[3] + K)
    assert (br[56], br[57]) == (L[1], L[1] + K) and (br[66], br[67]) == (C[1], C[1] + K)
    assert (br[188], br[189]) == (S[1], S[1] + K) and (br[251], br[252], br[253]) == (L[3] - K, L[3], L[3] + K)
    for name, axis, s, _e in SL.HUD_GOLD_RULES:
        b = bc if axis == "V" else br
        assert b[s + 1] - b[s] == K, (g, name)
        q = Fraction(s * g, 16) if ANCHOR[name] == "lo" else Fraction((s + 1) * g, 16)
        edge = b[s] if ANCHOR[name] == "lo" else b[s + 1]
        lim = Fraction(RIGHT_EDGE_16THS[g], 16) if name == "V1019" else 1
        assert abs(edge - q) <= lim, (g, name, edge, float(q))
    ring = {"V1019": bc[1019] <= R[2] - 1 < bc[1020], "H56L": br[56] == L[1] == R[1], "H66": br[66] == C[1],
            "H188": br[188] == S[1], "H251L": br[252] == L[3] == S[3] == R[3]}
    assert all(ring.values()), (g, ring)
    for a, b in (("V245", "V778"), ("V260", "V763")):
        sa, sb = RULES[a][2], RULES[b][2]
        off = -1 if (a == "V260" and g in V260_V763_OFF) else 0
        assert bc[sa] + bc[sb + 1] == w + off and bc[sa + 1] + bc[sb] == w + off, (g, a, b)
    ct, rt = texels(bc), texels(br)
    for k in KINDS:
        nL, nT, nR, nB = SL.HUD_PANEL_NAT[k]
        l, t, r, b = sd[k]
        assert rt[t] == nT and rt[b - 1] == nB - 1 and ct[r - 1] == nR - 1, (g, k)
        if k not in SL.HUD_PANEL_NO_LEFT_RING:
            assert ct[l] == nL or (k == "C" and ct[l] == nL - 1 and bc[261] == l), (g, k, ct[l])


@pytest.mark.parametrize("g", SCALED)
def test_law_ops_reproduce_the_bounds(g):
    """On the texel image of the stretch (row texel * 1024 + column texel): the rows redrawn on the stretch's column
    map, then the column copies in order, give exactly the texel image of hud_rule_bounds; every copy reads a column
    not yet overwritten or one that keeps its texel; the rects are the H rules' bands over their extents."""
    sd = seeds(g)
    bc, br, bc0, br0 = SL.hud_rule_bounds(g, sd)
    rows, cols, rects = SL.hud_rule_ops(g, sd)
    c0, r0 = texels(bc0), texels(br0)
    img = r0[:, None] * 1024 + c0[None, :]
    for y, r in rows:
        img[y] = r * 1024 + c0
    done = set()
    for s, d, y0, y1 in cols:
        assert s not in done or texels(bc)[s] == c0[s], (g, s, d)
        img[y0:y1, d] = img[y0:y1, s]
        done.add(d)
    ct, rt = texels(bc), texels(br)
    f0, f1 = FRAME
    want = rt[:, None] * 1024 + ct[None, :]
    stretch = rt[:, None] * 1024 + c0[None, :]
    frame = slice(br[f0], br[f1 + 1])
    assert (img[frame] == want[frame]).all(), (g, int((img[frame] != want[frame]).sum()))
    # above and below the frame every column keeps the stretch's map -- but column 778's run on to texel row 253
    assert (img[:br[f0]] == stretch[:br[f0]]).all() and (img[br[f1 + 2]:] == stretch[br[f1 + 2]:]).all()
    row253 = slice(br[f1 + 1], br[f1 + 2])
    moved = {d for _s, d, _y0, y1 in cols if y1 == br[f1 + 2]}
    assert all(abs(int(ct[x]) - 778) <= 2 for x in moved), g
    assert {y0 for _s, _d, y0, _y1 in cols} <= {br[f0]} and {y1 for *_x, y1 in cols} <= {br[f1 + 1], br[RUN_ON[778] + 1]}
    assert all((y1 == br[RUN_ON[778] + 1]) == (abs(int(ct[d]) - 778) <= 1 or abs(int(c0[d]) - 778) <= 1)
               for _s, d, _y0, y1 in cols), g
    for x in range(strip(g)[0]):
        assert (img[row253, x] == (want if x in moved else stretch)[row253, x]).all(), (g, x)
    assert {y for y, _r in rows} == set(np.nonzero(rt != r0)[0].tolist())
    right = {b for _a, b in SL.HUD_GOLD_MIRROR}
    assert rects == [(bc[a0], br[s], bc[a1 + 1], br[s + 1], int(n in right))
                     for n, ax, s, (a0, a1) in SL.HUD_GOLD_RULES if ax == "H"]


def _gold_run(line, lo, hi):
    m = np.isin(line, GOLD)
    a, b = lo, hi
    while a > 0 and m[a - 1]:
        a -= 1
    while b < len(line) and m[b]:
        b += 1
    return a, b


@pytest.mark.parametrize("g", SCALED)
def test_law_end_to_end(g):
    """The strip as the law leaves it (law_paint): along every line of every rule's extent (its end texels and the
    lines of the rules crossing it aside) the rule is gold on exactly its K px band -- the gold run through the band
    is the band, except where the art's own neighbouring texel shows gold on that line; a V rule's band carries the
    pair's top on stripe_top(dest row) rows and the other member below, an H rule's on stripe_top(dest column)
    columns; after the tile and t_hb_band every px of every rule's band shows again and equals the art -- the tile
    left nothing of a rule covered and the restore wrote nothing but the art."""
    art, hud, (bc, br) = law_paint(g)
    natart, marks, rgb = pcx()
    top = SL.pair_top_by_colour(GOLD[0], GOLD[1], rgb)

    def gold_tex(r, c):
        return int(natart[r, c]) in GOLD or marks.get((r, c)) in GOLD
    rt, ct = texels(br), texels(bc)
    hbands = [(br[s], br[s + 1], bc[a0], bc[a1 + 1]) for _n, ax, s, (a0, a1) in SL.HUD_GOLD_RULES if ax == "H"]
    for name, axis, s, (a0, a1) in SL.HUD_GOLD_RULES:
        if axis == "V":
            p, e = bc[s], bc[s + 1]
            ys = [y for y in range(br[a0 + 1], br[a1]) if not any(y0 <= y < y1 and x0 <= p < x1 for y0, y1, x0, x1 in hbands)]
            for img in (art, hud):
                for y in ys:
                    run = _gold_run(img[y], p, e)
                    ok_lo = run[0] == p or gold_tex(rt[y], s - 1)
                    ok_hi = run[1] == e or gold_tex(rt[y], s + 1)
                    assert ok_lo and ok_hi, (g, name, y, run, (p, e))
                    want = top if SL.stripe_top(y, g) else GOLD[0] ^ GOLD[1] ^ top
                    assert (img[y, p:e] == want).all(), (g, name, y)
        else:
            p, e = br[s], br[s + 1]
            xs = range(bc[a0 + 1], bc[a1])
            for img in (art, hud):
                for x in xs:
                    run = _gold_run(img[:, x], p, e)
                    ok_lo = run[0] == p or gold_tex(s - 1, ct[x])
                    ok_hi = run[1] == e or gold_tex(s + 1, ct[x])
                    assert ok_lo and ok_hi, (g, name, x, run, (p, e))
                w = img.shape[1]
                m = name in {b for _a, b in SL.HUD_GOLD_MIRROR}
                want = np.asarray([top if SL.stripe_top(w - 1 - x if m else x, g) else GOLD[0] ^ GOLD[1] ^ top
                                   for x in range(bc[a0], bc[a1 + 1])])
                assert (img[p:e, bc[a0]:bc[a1 + 1]] == want[None, :]).all(), (g, name)
    sd = seeds(g)
    tm = tiled_mask(sd, art.shape)
    restored = hud != np.where(tm, 250, art)
    assert (hud[restored] == art[restored]).all()
    assert (hud[~tm] == art[~tm]).all()


@pytest.mark.parametrize("g", [16, 17, 24, 25, 28, 40])
def test_law_band_restore(g):
    """hud_rule_band_restore: nothing at g <= 24 (K = 1); at K = 2 one inward line per ring rule -- the rows of L
    (top, bottom), R (top), S (top, bottom), C (top), each inside its panel's tiled span and in no other panel's;
    no column (the right panel's right rule grows outward); a big-centre screen leaves the tab strip's out."""
    sd = seeds(g)
    cps = SL.hud_rule_band_restore(sd, g)
    if SL.stroke_width(g) < 2 or g <= 16:
        assert cps == [] and SL.hud_rule_band_restore(sd, g, big=True) == []
        return
    tm = tiled_mask(sd, (strip(g)[1], strip(g)[0]))
    assert [c[0] for c in cps] == [True] * 6
    for hz, s, d, lo, hi in cps:
        assert abs(d - s) == 1
        assert (tm[d, lo:hi] if hz else tm[lo:hi, d]).all() and not (tm[s, lo:hi] if hz else tm[lo:hi, s]).any()
    S = sd["S"]
    assert [c[1] for c in cps[3:5]] == [S[1], S[3] - 1]                  # the tab strip's two rows, L, R before
    assert SL.hud_rule_band_restore(sd, g, big=True) == cps[:3] + cps[5:]
    L, R, C = sd["L"], sd["R"], sd["C"]
    assert cps == [(True, L[1], L[1] + 1, L[0] + 1, L[2] - 1), (True, L[3] - 1, L[3] - 2, L[0] + 1, L[2] - 1),
                   (True, R[1], R[1] + 1, R[0] + 1, R[2] - 1), (True, S[1], S[1] + 1, L[2], S[2] - 1),
                   (True, S[3] - 1, S[3] - 2, S[0], S[2] - 1), (True, C[1], C[1] + 1, C[0] + 1, C[2] - 1)]


@pytest.mark.parametrize("g", [8, 16])
def test_law_native_is_untouched(g):
    sd = seeds(16)
    assert SL.hud_rule_ops(g, sd) == ([], [], []) and SL.hud_rule_band_restore(sd, g) == []


def test_law_census_of_the_audit():
    """The audit's problems, by the law, at every g 17..40 (the HUD border audit, owner 2026-12-28): P2 the outer verticals 3 / 1019, P3 the side
    panels' bottoms 251 / 252, P4 the centre console's top / bottom 66 / 172, P5 the seven ring rules, P6 every rule,
    P11 the unit row's top at g = 17 -- all K px, every g; the art's one-texel offsets kept: the outer verticals'
    insets from their strip edges and the bottoms' rows differ by the art's texel (each at its own vanilla x g/16)."""
    for g in SCALED:
        K = SL.stroke_width(g)
        bc, br, _a, _b = SL.hud_rule_bounds(g, seeds(g))
        widths = {n: (bc if ax == "V" else br)[s + 1] - (bc if ax == "V" else br)[s] for n, ax, s, _e in SL.HUD_GOLD_RULES}
        assert set(widths.values()) == {K}, (g, widths)
        w = strip(g)[0]
        assert (w - bc[1020]) - bc[3] == 1 and br[252] - br[251] == K, g


#: the g where V260 / V763 are one px off the mirror (V763 one px left of V260's mirror): V763 flush with the centre
#: panel's right edge (C.r = fl(763 g/16)) while V260 keeps the stretch's texel edge -- the centre panel is one texel
#: off the mirror in the art.  The OWNER'S RULING of 2026-12-29 (option A3).
V260_V763_OFF = frozenset({17, 20, 23, 24, 26, 27, 29, 30, 33, 36, 39, 40})


#: (rule, g) -> 16 x (far edge - vanilla x g/16) where a flush rule's far edge lands more than 1 px early: the near edge
#: on the seed (fl(n g/16), at most 0.94 px early) and K < g/16.  The OWNER'S RULING of 2026-12-29 (option A, "Yes, all
#: three"): V245 / V778 / V763 at g 19 / 22 / 23 / 35 / 38 / 39, H172 at g 21 / 37.  Every other far edge within 1 px.
FLUSH_FAR_16THS = {("V245", 19): -18, ("V778", 19): 18, ("V245", 22): -20, ("V778", 22): 20, ("V763", 23): -20,
                   ("V245", 35): -18, ("V778", 35): 18, ("V245", 38): -20, ("V778", 38): 20, ("V763", 39): -20,
                   ("H172", 21): -17, ("H172", 37): -17}
#: the flush rules the ruling did not move whose far edge is past 1 px: V3 at g 27 (the outer texels, the owner's
#: ruling of 2026-12-28, C': OUTER_DRIFT_16THS) and H252R at g 21 / 37 (on b = fl(252 g/16) since 2026-12-28; the same
#: 1.06 px as H172's there)
FLUSH_FAR_PRE_16THS = {("V3", 27): -17, ("H252R", 21): -17, ("H252R", 37): -17}


@pytest.mark.parametrize("g", SCALED)
def test_law_flush_rules_touch_the_report_ring(g):
    """Option A (owner 2026-12-29): with an HQ report up, every rule flush with a panel edge in the art (HUD_GOLD_FLUSH)
    touches the report's ring line of that panel (report_ring_segments of the seed rect: no device line between them),
    as at g = 16; V260 keeps its black texel 261 between it and the centre panel's ring column, on the stretch's
    boundary (option A3: unchanged by the ruling); the near (panel-side) edge within 1 px of vanilla x g/16, the far
    edge within 1 px but at FLUSH_FAR_16THS; V245 / V778 mirror-exact."""
    sd = seeds(g)
    w, h = strip(g)
    K = SL.stroke_width(g)
    bc, br, bc0, _br0 = SL.hud_rule_bounds(g, sd)
    for name, (k, edge) in SL.HUD_GOLD_FLUSH.items():
        _n, axis, s, _ext = RULES[name]
        segs = SL.report_ring_segments(sd[k], w, h)
        ring_cols = {x for x, _y, _n2, horiz in segs if not horiz}
        ring_rows = {y for _x, y, _n2, horiz in segs if horiz}
        b = bc if axis == "V" else br
        p, e = b[s], b[s + 1]
        assert e - p == K
        if edge == "right":
            assert p - 1 in ring_cols and p - 1 == sd[k][2] - 1, (g, name)
        elif edge == "left":
            assert e in ring_cols and e == sd[k][0], (g, name)
        else:
            assert p - 1 in ring_rows and p - 1 == sd[k][3] - 1, (g, name)
        near, far = (p, e) if edge in ("right", "bottom") else (e, p)
        vn, vf = (s, s + 1) if edge in ("right", "bottom") else (s + 1, s)
        assert abs(16 * near - vn * g) <= 15, (g, name, near)
        pinned = {**FLUSH_FAR_16THS, **FLUSH_FAR_PRE_16THS}
        d = 16 * far - vf * g
        assert d == pinned[(name, g)] if (name, g) in pinned else abs(d) <= 16, (g, name, far, d)
    assert {r for r, _g in FLUSH_FAR_16THS} <= set(SL.HUD_GOLD_FLUSH)
    assert bc[245] + bc[779] == w and bc[246] + bc[778] == w
    c = sd["C"]
    assert bc[261] == min(bc0[261], c[0]) and c[0] - bc[261] >= 0 and bc[260] == bc[261] - K
    ring_cols = {x for x, _y, _n2, horiz in SL.report_ring_segments(c, w, h) if not horiz}
    assert c[0] in ring_cols and not any(bc[260] <= x < bc[261] for x in ring_cols)


def test_law_flush_rules_native():
    """g = 16: every flush rule touches its panel's report ring line on the native image (the vanilla relation option A
    keeps): rule column = R for a right edge, L - 1 for a left edge, B for a bottom."""
    for name, (k, edge) in SL.HUD_GOLD_FLUSH.items():
        _n, _axis, s, _ext = RULES[name]
        l, t, r, b = SL.HUD_PANEL_NAT[k]
        assert s == {"right": r, "left": l - 1, "bottom": b}[edge], name
    l, _t, _r, _b = SL.HUD_PANEL_NAT["C"]
    assert RULES["V260"][2] == l - 2


#: g -> the texel boundaries more than 1 px from the stretch's: 1019 (the right ring column, the seed's own place --
#: under the tile to its left), 1020 (the right rule's approved edge), 1021 at g 27 / 31 (the dark line keeping its
#: stretch width after the approved edge: the owner's ruling, C')
FAR = {27: [1020, 1021], 31: [1019, 1020, 1021], 34: [1019], 35: [1019, 1020], 37: [1019], 38: [1019],
       39: [1019, 1020]}


#: g -> 16 x (the right panel's outer rule's right edge - vanilla's 1020 g/16): option b of the outer-pair options,
#: the OWNER-APPROVED trade of 2026-12-28 (the rule grows outward from its ring column: K px, the mirror of V3); at
#: most 1.75 px (28/16).  Pinned: a law change that moves the edge farther fails here.
RIGHT_EDGE_16THS = {17: 4, 18: 8, 19: 12, 20: 0, 21: 4, 22: 8, 23: 12, 24: 0, 25: 20, 26: 24, 27: 28, 28: 16, 29: 20,
                    30: 24, 31: 28, 32: 16, 33: 20, 34: 24, 35: 28, 36: 16, 37: 20, 38: 24, 39: 28, 40: 16}


#: g -> device widths of the outer texels (0, 1, 2, 3 = V3, 4 | 1018, 1019 = V1019, 1020 the dark line, 1021, 1022,
#: 1023) as hud_rule_bands / hud_rule_outer_widths place them -- pinned: a change to who pays for the outer pair's
#: growth fails here.  Texel 4 and 1018 show only their ring column / nothing (under the tiles) inside the frame.
OUTER_WIDTHS = {17: (1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1), 18: (1, 1, 1, 1, 2, 2, 1, 1, 1, 1, 1),
                19: (1, 1, 1, 1, 2, 2, 1, 1, 1, 1, 1), 20: (1, 1, 2, 1, 1, 1, 1, 1, 2, 1, 1),
                21: (1, 2, 1, 1, 2, 2, 1, 1, 1, 2, 1), 22: (1, 2, 1, 1, 2, 2, 1, 1, 1, 2, 1),
                23: (1, 2, 1, 1, 2, 3, 1, 2, 1, 1, 1), 24: (2, 2, 1, 1, 1, 2, 1, 2, 1, 2, 1),
                25: (2, 1, 1, 2, 2, 2, 2, 1, 1, 1, 2), 26: (2, 1, 1, 2, 2, 3, 2, 1, 1, 1, 2),
                27: (2, 1, 1, 2, 2, 3, 2, 2, 1, 1, 1), 28: (2, 2, 1, 2, 2, 2, 2, 2, 1, 1, 2),
                29: (2, 2, 1, 2, 2, 3, 2, 2, 1, 1, 2), 30: (2, 2, 1, 2, 2, 3, 2, 1, 1, 2, 2),
                31: (2, 2, 1, 2, 3, 4, 2, 2, 1, 1, 2), 32: (2, 3, 1, 2, 2, 3, 2, 2, 1, 2, 2),
                33: (2, 3, 1, 2, 2, 3, 2, 2, 1, 2, 2), 34: (2, 3, 1, 2, 3, 4, 2, 2, 1, 2, 2),
                35: (2, 2, 2, 2, 3, 4, 2, 1, 2, 2, 2), 36: (2, 3, 2, 2, 2, 3, 2, 2, 2, 2, 2),
                37: (2, 3, 2, 2, 3, 4, 2, 2, 2, 2, 2), 38: (2, 3, 2, 2, 3, 4, 2, 2, 2, 2, 2),
                39: (2, 3, 2, 2, 3, 5, 2, 2, 2, 2, 2), 40: (3, 3, 2, 2, 2, 4, 2, 3, 2, 2, 2)}
OUTER_T = (0, 1, 2, 3, 4, 1018, 1019, 1020, 1021, 1022, 1023)
#: g -> 16 x (left edge - vanilla t x g/16) of texels 1, 2, 3 (V3), 4 (the left ring column) | 1019 (V1019 = the
#: right ring column, the seed's), 1020 (the right rule's approved edge: RIGHT_EDGE_16THS), 1021, 1022, 1023 --
#: pinned so the outer columns' drift cannot grow.  Past 1 px (16): 3 at g 27 (-17, the V3 band); 1021 at g 23 (21),
#: 27 (33), 28 (20), 29 (23), 31 (29), 33 (19), 34 (22), 38 (18), 39 (21), 40 (24); 1022 at g 27 (22) -- the texture
#: columns beyond the dark line, pushed by the approved edge where 1020 keeps its width (the owner's ruling, C').
OUTER_DRIFT_16THS = {
    17: (-1, -2, -3, -4, 5, 4, 3, 2, 1), 18: (-2, -4, -6, -8, 10, 8, 6, 4, 2), 19: (-3, -6, -9, -12, 15, 12, 9, 6, 3),
    20: (-4, -8, 4, 0, 4, 0, -4, 8, 4), 21: (-5, 6, 1, -4, 9, 4, -1, -6, 5), 22: (-6, 4, -2, -8, 14, 8, 2, -4, 6),
    23: (-7, 2, -5, -12, 19, 12, 21, 14, 7), 24: (8, 16, 8, 0, 8, 0, 8, 0, 8), 25: (7, -2, -11, -4, 13, 20, 11, 2, -7),
    26: (6, -4, -14, -8, 18, 24, 14, 4, -6), 27: (5, -6, -17, -12, 23, 28, 33, 22, 11),
    28: (4, 8, -4, 0, 12, 16, 20, 8, -4), 29: (3, 6, -7, -4, 17, 20, 23, 10, -3),
    30: (2, 4, -10, -8, 22, 24, 10, -4, -2), 31: (1, 2, -13, -12, 27, 28, 29, 14, -1),
    32: (0, 16, 0, 0, 16, 16, 16, 0, 0), 33: (-1, 14, -3, -4, 21, 20, 19, 2, 1), 34: (-2, 12, -6, -8, 26, 24, 22, 4, 2),
    35: (-3, -6, -9, -12, 31, 28, 9, 6, 3), 36: (-4, 8, 4, 0, 20, 16, 12, 8, 4), 37: (-5, 6, 1, -4, 25, 20, 15, 10, 5),
    38: (-6, 4, -2, -8, 30, 24, 18, 12, 6), 39: (-7, 2, -5, -12, 35, 28, 21, 14, 7),
    40: (8, 16, 8, 0, 24, 16, 24, 16, 8)}
DRIFT_T = (1, 2, 3, 4, 1019, 1020, 1021, 1022, 1023)


@pytest.mark.parametrize("g", SCALED)
def test_law_outer_texels(g):
    """Who pays for the outer pair's growth (hud_rule_outer_widths, the owner's ruling of 2026-12-28: C'): texels 2 and
    1021 are equal and each at most one px narrower than the stretch; every other visible outer texel (0, 1, 1020 -
    1023) is within 1 px of its stretch width and -- but the dark line at g 35 -- of vanilla x g/16; a texture
    column (0, 1, 1022, 1023) loses a px only where no split lets 2 / 1021 pay instead (g 23, 27, 29, 31, 37 - 40);
    the dark line 1020 keeps its stretch width but at g 35 (2 -> 1, 1.19 under vanilla: the owner's default) and 39
    (3 -> 2); 2 / 1021 within 1 px of vanilla but at g 33 / 34 (forced: 1.06 / 1.12).  Widths and edge drifts
    pinned: OUTER_WIDTHS, OUTER_DRIFT_16THS."""
    sd = seeds(g)
    bc, _br, bc0, _br0 = SL.hud_rule_bounds(g, sd)
    W = {t: bc[t + 1] - bc[t] for t in OUTER_T}
    W0 = {t: bc0[t + 1] - bc0[t] for t in OUTER_T}
    v16 = g
    assert tuple(W[t] for t in OUTER_T) == OUTER_WIDTHS[g], (g, W)
    assert tuple(16 * bc[t] - t * g for t in DRIFT_T) == OUTER_DRIFT_16THS[g], g
    assert SL.hud_rule_outer_widths(g, sd) is not None and not hasattr(SL, "HUD_OUTER_PENDING")
    assert W[2] == W[1021] and 0 <= W0[2] - W[2] <= 1 and 0 <= W0[1021] - W[1021] <= 1, (g, W, W0)
    for t in (0, 1, 1020, 1022, 1023):
        assert abs(W[t] - W0[t]) <= 1, (g, t, W[t], W0[t])
        assert abs(16 * W[t] - v16) <= 16 or (g, t) == (35, 1020), (g, t, W[t])
    assert (W[1020] == W0[1020]) == (g not in (35, 39)), (g, W[1020], W0[1020])
    texture_pays = {t for t in (0, 1, 1022, 1023) if W[t] < W0[t]}
    assert bool(texture_pays) == (g in (23, 27, 29, 31, 37, 38, 39, 40)), (g, texture_pays)
    thin = {t for t in (2, 1021) if abs(16 * W[t] - g) > 16}
    assert thin == ({2, 1021} if g in (33, 34) else set()), (g, thin)


def test_law_right_edge():
    """hud_rule_right_edge: the right panel's right rule is [R.r - 1, R.r - 1 + K) at every g -- its ring column and
    K - 1 columns outward over the dark line 1020, which keeps a px; never under the minimap window (+0xCFC, which
    ends at or before the ring column); its right edge's offset from vanilla x g/16 is RIGHT_EDGE_16THS."""
    assert max(RIGHT_EDGE_16THS.values()) <= 28 and set(RIGHT_EDGE_16THS) == set(SCALED)
    for g in SCALED:
        R = seeds(g)["R"]
        K = SL.stroke_width(g)
        p, e = SL.hud_rule_right_edge(g, seeds(g))
        assert (p, e) == (R[2] - 1, R[2] - 1 + K)
        assert SL.hud_seed_scaled(0xD04, 1019, g) <= p                 # the minimap's right edge
        assert 16 * e - 1020 * g == RIGHT_EDGE_16THS[g]
        bc, _br, _a, _b = SL.hud_rule_bounds(g, seeds(g))
        assert bc[1021] - bc[1020] >= 1 and bc[1019] == p and bc[1020] == e


@pytest.mark.parametrize("g", SCALED)
def test_law_outer_pair_and_mirror_dither(g):
    """The outer pair V3 / V1019: K px each and the same colours (dither phase) on every row of their common extent;
    the H mirror pair H56L / H56R: the same colour at mirror columns over H56L's extent past its corner texel
    (vanilla's row 56 is mirror-symmetric, column c = column 1023 - c) -- the right member's stripe phase runs from
    the right."""
    art, _hud, (bc, br) = law_paint(g)
    w = art.shape[1]
    K = SL.stroke_width(g)
    assert bc[4] - bc[3] == bc[1020] - bc[1019] == K
    hrows = {y for _n, ax, s, _e in SL.HUD_GOLD_RULES if ax == "H" for y in range(br[s], br[s + 1])}
    for y in range(br[57], br[251]):
        if y not in hrows:
            assert (art[y, bc[3]:bc[4]] == art[y, bc[1019]:bc[1020]]).all(), (g, y)
            assert np.isin(art[y, bc[3]:bc[4]], GOLD).all(), (g, y)
    xs = np.arange(bc[3] + 1, bc[246])
    assert (art[br[56]:br[57], xs] == art[br[56]:br[57], w - 1 - xs]).all(), g


@pytest.mark.parametrize("g", SCALED)
def test_law_texture_rows_keep_the_stretch(g):
    """Above and below the console frame (texel rows 0 - 55 and 253 - 256: the console's texture) the strip is the
    stretch exactly -- no texel there moves or changes width (the audit's item 1: texels 1017 - 1021 above and below
    the right panel); the one exception is column 778's gold run on to row 253, on its band.  Inside the frame the
    right panel's texel 1018, widened under the tile, shows on its bottom ring row only the black (index 9) that
    texels 1015 - 1017 show there, and the corner (251, 1019) is the rule's gold."""
    art, _hud, (bc, br) = law_paint(g)
    sd = seeds(g)
    _bc, _br, bc0, _br0 = SL.hud_rule_bounds(g, sd)
    base = restriped(texels(br), texels(bc0), g)
    f0, f1 = FRAME
    assert (art[:br[f0]] == base[:br[f0]]).all() and (art[br[f1 + 2]:] == base[br[f1 + 2]:]).all(), g
    row253 = slice(br[f1 + 1], br[f1 + 2])
    diff = np.nonzero((art[row253] != base[row253]).any(axis=0))[0]
    assert all(abs(int(texels(bc)[x]) - 778) <= 2 for x in diff), (g, diff.tolist())
    R = sd["R"]
    assert (art[R[3] - 1, bc[1015]:bc[1019]] == 9).all() and np.isin(art[R[3] - 1, bc[1019]:bc[1020]], GOLD).all()
    # V778's foot (its last texel row, 253, below the frame's bottom rule): gold on exactly its K-px band
    for y in range(br[RUN_ON[778]], br[RUN_ON[778] + 1]):
        run = _gold_run(art[y], bc[778], bc[779])
        assert run == (bc[778], bc[779]), (g, y, run, (bc[778], bc[779]))


def test_frame_rows_are_the_pcx():
    """FRAME / RUN_ON and the law's HUD_FRAME_ROWS against the art itself: the frame's rows are the first and last pcx
    rows holding a horizontal gold rule (a run of >= 50 gold texels), and the only vertical gold rule (a run of >= 50
    gold rows) running on below the last is column 778, to row 253."""
    art, marks, _rgb = pcx()
    gold = np.isin(art, GOLD)
    for (r, c), m in marks.items():
        if m in GOLD:
            gold[r, c] = True

    def longest(line):
        """(length, last index) of the longest run of True."""
        best, cur = (0, -1), 0
        for i, v in enumerate(line):
            cur = cur + 1 if v else 0
            best = max(best, (cur, i))
        return best
    hrows = [r for r in range(gold.shape[0]) if longest(gold[r])[0] >= 50]
    assert (min(hrows), max(hrows)) == FRAME == SL.HUD_FRAME_ROWS
    ends = {c: longest(gold[:, c])[1] for c in range(gold.shape[1]) if longest(gold[:, c])[0] >= 50}
    assert {c: e for c, e in ends.items() if e > FRAME[1]} == RUN_ON, ends


# ---- 2. the shipped bytes ---------------------------------------------------------------------------------------
pytest.importorskip("unicorn")

import assemble_hud_rules as A  # noqa: E402

BIG, BIG_SZ = 0x30000000, 0x400000                 # the strip canvas's pixels; the pcx at BIG + SRC_AT
SRC_AT = 0x200000
SRCBUF = 0x20001000                                # a fake src Buffer in flat_emu's SCRATCH


@pytest.fixture(scope="module")
def flat(baked_exe):
    from flat_emu import Flat
    f = Flat(baked_exe)
    f.mu.mem_map(BIG, BIG_SZ)
    return f


@pytest.fixture(scope="module")
def syms():
    import apply_patches as ap
    _s, _g, caves, symbols = ap.load_patches(Path(ap.DEFAULT_PATCHES))
    return ap.build_symbol_table(symbols, caves)


def _rgbq():
    _a, _m, rgb = pcx()
    return b"".join(bytes((rgb(i)[2], rgb(i)[1], rgb(i)[0], 0)) for i in range(256))


def _setup(f, syms, g, seed=1, clip=None, sd=None, values=None):
    w, h = strip(g)
    sd = sd or seeds(g)
    rng = np.random.default_rng(seed + g)
    img = (rng.integers(0, 256, (h, w), dtype=np.uint8) if values is None
           else rng.choice(np.array(values, np.uint8), (h, w)))
    f.mu.mem_write(BIG, img.tobytes())
    c = A.CANVAS
    for off, v in ((0x54, BIG), (0x80, w), (0x84, -h), (0x4A8, w)):
        f.w32(c + off, v)
    for i, v in enumerate(clip or (0, 0, w, h)):
        f.w32(c + 0x20 + 4 * i, v)
    f.mu.mem_write(c + 0xA4, _rgbq())
    f.mu.mem_write(BIG + SRC_AT, pcx()[0].astype(np.uint8).tobytes())
    for off, v in ((0x54, BIG + SRC_AT), (0x80, 1024), (0x84, -257), (0x4A8, 1024)):
        f.w32(SRCBUF + off, v)
    for i, v in enumerate(A.seed_words(sd)):
        f.w32(A.MW + A.SEED0 + 4 * i, v)
    f.w32(A.G, g)
    f.w32(syms["g_stripe_period"], SL.stripe_period(g) if g > 16 else 0)
    f.w32(A.G_BIG, 0)
    return img, w, h


def _canvas(f, w, h):
    return np.frombuffer(bytes(f.mu.mem_read(BIG, w * h)), np.uint8).reshape(h, w)


def _rules_want(img, g):
    """hud_rule_ops on a canvas: each moved row drawn from the pcx on the stretch's column map (a marked texel on the
    restripe's law for that dest row), the column copies, the H band fills."""
    rows, cols, rects = SL.hud_rule_ops(g, seeds(g))
    art, marks, rgb = pcx()
    out = img.astype(np.int32)
    cmap = SL.hud_backdrop_col_map(strip(g)[0], 1024)
    for y, r in rows:
        out[y] = art[r, cmap]
        for x, c in enumerate(cmap):
            if (r, c) in marks:
                v, m = int(art[r, c]), marks[(r, c)]
                t = SL.pair_top_by_colour(v, m, rgb)
                out[y, x] = t if SL.stripe_top(y, g) else v ^ m ^ t
    return h_fill(copy_cols(out, cols), rects, g)


def _run_rules(f, syms, g, w, h, mirror_eax=0, dst=None, args=None, src=None):
    from flat_emu import SENT
    seen = []

    def mirror(fl):
        sp = fl.reg("esp")
        seen.append((fl.reg("ecx"), tuple(fl.r32(sp + 4 * i) for i in range(10))))
        return fl.ret(0x24, eax=mirror_eax)
    args = args or (dst or A.CANVAS, 0, 0, 1024, 257, 0, 0, w, h)
    f.run(syms["t_hb_rules"], {syms["t_hb_mirror"]: mirror, SENT: None}, stack=(SENT, *args), ecx=SRCBUF if src is None else src,
          ebx=0xB0B0, esi=0x5151, edi=0xD1D1, ebp=0xEBEB, limit=400_000_000)
    return seen, args


def test_table_is_the_law(flat, syms):
    assert syms["g_hb_rules_tbl"] == A.tbl_va()
    assert bytes(flat.mu.mem_read(A.tbl_va(), A.TBL_SIZE)) == A.table()


@pytest.mark.parametrize("g", SCALED)
def test_rules_bytes_are_the_law(flat, syms, g):
    img, w, h = _setup(flat, syms, g)
    seen, args = _run_rules(flat, syms, g, w, h)
    assert len(seen) == 1 and seen[0][0] == SRCBUF and seen[0][1][1:] == args, "t_hb_mirror gets the engine's call"
    got, want = _canvas(flat, w, h), _rules_want(img, g)
    assert (got == want).all(), (g, int((got != want).sum()), list(zip(*np.nonzero(got != want)))[:4])
    assert (flat.reg("ebx"), flat.reg("esi"), flat.reg("edi"), flat.reg("ebp")) == (0xB0B0, 0x5151, 0xD1D1, 0xEBEB)
    assert flat.reg("esp") == flat.sp0 + 4 + 0x24 and flat.reg("ecx") == SRCBUF


REFUSALS = ["copy_failed", "other_dest", "seed_moved", "clip", "clip_right", "clip_left", "clip_top", "src_rect",
            "src_height", "dst_origin", "dst_height", "dst_width", "canvas_height", "canvas_width", "src_buf_width",
            "src_buf_height", "src_null", "period_1", "g41", "no_data", "src_no_data"]


@pytest.mark.parametrize("case", REFUSALS)
def test_rules_refusals_write_nothing(flat, syms, case):
    """Every guard of t_hb_rules refuses on its own: another dest, a failed copy, a seed off the table, a clip that is
    not the whole strip (each edge), a src rect or dest origin / size not the backdrop's, g past the table, the dest
    canvas's or the src buffer's pixels NULL; and each field check alone -- the canvas's own width / height, the
    source buffer's own width / height, the source pointer NULL, the stripe period < 2 -- with every argument right:
    t_hb_mirror ran, nothing else is written, the frame is popped."""
    g = 30
    sd = seeds(g)
    if case == "seed_moved":
        sd = dict(sd, C=(sd["C"][0] + 1,) + sd["C"][1:])
    w0, h0 = strip(g)
    clip = {"clip": (0, 0, w0, h0 - 1), "clip_right": (0, 0, w0 - 1, h0), "clip_left": (1, 0, w0, h0),
            "clip_top": (0, 1, w0, h0)}.get(case)
    img, w, h = _setup(flat, syms, g, sd=sd, clip=clip)
    if case == "g41":
        flat.w32(A.G, 41)
    if case == "no_data":
        flat.w32(A.CANVAS + 0x54, 0)
    if case == "src_no_data":
        flat.w32(SRCBUF + 0x54, 0)
    if case == "canvas_height":
        flat.w32(A.CANVAS + 0x84, -(h - 1))
    if case == "canvas_width":
        flat.w32(A.CANVAS + 0x80, w - 1)
    if case == "src_buf_width":
        flat.w32(SRCBUF + 0x80, 1023)
    if case == "src_buf_height":
        flat.w32(SRCBUF + 0x84, -256)
    if case == "period_1":
        flat.w32(syms["g_stripe_period"], 1)
    if case == "src_null":                  # a buffer at address 0 that would pass every later check: only the NULL
        try:                                # test refuses it (the game would fault on page 0)
            flat.mu.mem_map(0, 0x1000)
        except Exception:  # noqa: BLE001 -- already mapped
            pass
        for off, v in ((0x54, BIG + SRC_AT), (0x80, 1024), (0x84, -257), (0x4A8, 1024)):
            flat.w32(off, v)
    args = {"src_rect": (A.CANVAS, 0, 0, 1023, 257, 0, 0, w, h), "dst_origin": (A.CANVAS, 0, 0, 1024, 257, 1, 0, w, h),
            "dst_height": (A.CANVAS, 0, 0, 1024, 257, 0, 0, w, h - 1),
            "dst_width": (A.CANVAS, 0, 0, 1024, 257, 0, 0, w - 1, h),
            "src_height": (A.CANVAS, 0, 0, 1024, 256, 0, 0, w, h)}.get(case)
    seen, _a = _run_rules(flat, syms, g, w, h, mirror_eax=1 if case == "copy_failed" else 0,
                          dst=0x20002000 if case == "other_dest" else None, args=args,
                          src=0 if case == "src_null" else SRCBUF)
    flat.w32(A.CANVAS + 0x54, BIG)
    flat.w32(A.CANVAS + 0x84, -h)
    flat.w32(A.CANVAS + 0x80, w)
    if case == "src_null":
        for off in (0x54, 0x80, 0x84, 0x4A8):
            flat.w32(off, 0)
    assert len(seen) == 1
    assert (_canvas(flat, w, h) == img).all(), case
    assert flat.reg("esp") == flat.sp0 + 4 + 0x24


def test_rules_native_tail_jumps(flat, syms):
    """g <= 16: t_hb_rules is `push t_hb_mirror; ret` with the engine's stack untouched."""
    from flat_emu import SENT
    _setup(flat, syms, 16)
    got = []

    def mirror(fl):
        got.append((fl.reg("esp"), fl.r32(fl.reg("esp"))))
        return None
    flat.run(syms["t_hb_rules"], {syms["t_hb_mirror"]: mirror, SENT: None}, stack=(SENT, A.CANVAS, 0, 0, 1024, 257,
                                                                                  0, 0, 1024, 257), ecx=SRCBUF)
    assert got == [(flat.sp0, SENT)]


def _run_band(f, syms, edi=A.MW + 0xD90):
    from flat_emu import SENT
    f.run(syms["t_hb_band"], {SENT: None}, stack=(0x1111, 0x2222, 0x3333, SENT, 1), edi=edi, esi=0x9999, ebp=0x8888,
          ebx=0x7777, eax=0x6666, ecx=0x5555, edx=0x4444, limit=50_000_000)
    assert (f.reg("edi"), f.reg("esi"), f.reg("ebp"), f.reg("ebx"), f.reg("eax"), f.reg("ecx"), f.reg("edx")) == \
        (0x1111, 0x2222, 0x3333, 0x7777, 0x6666, 0x5555, 0x4444)
    assert f.reg("esp") == f.sp0 + 0x14                 # pop edi / esi / ebp, ret 4


@pytest.mark.parametrize("g,big,clip", [(17, 0, None), (24, 0, None), (25, 0, None), (30, 0, None), (33, 0, None),
                                        (40, 0, None), (40, 1, None), (30, 0, (100, 50, 1500, 400)),
                                        (40, 0, (700, 0, 2560, 200)), (40, 0, (0, 150, 2560, 642)),
                                        (25, 0, (400, 120, 1200, 401))])
def test_band_bytes_are_the_law(flat, syms, g, big, clip):
    img, w, h = _setup(flat, syms, g, seed=7, clip=clip, values=GOLD + (9, 26, 65, 198, 0, 255))   # gold and not
    flat.w32(A.G_BIG, big)
    _run_band(flat, syms)
    want = apply_copies(img.copy(), SL.hud_rule_band_restore(seeds(g), g, bool(big)), clip)
    got = _canvas(flat, w, h)
    assert (got == want).all(), (g, big, clip, int((got != want).sum()))
    assert (got != img).any() == (SL.stroke_width(g) >= 2)


def test_band_other_this_writes_nothing(flat, syms):
    img, w, h = _setup(flat, syms, 40, seed=3)
    _run_band(flat, syms, edi=0x20003000 + 0xD90)
    assert (_canvas(flat, w, h) == img).all()


@pytest.mark.parametrize("g", [41, 64])
def test_band_past_the_table_writes_nothing(flat, syms, g):
    """g past 40 (no table row; K would be 2): t_hb_band writes nothing -- its upper bound alone refuses."""
    img, w, h = _setup(flat, syms, 40, seed=5, values=GOLD + (9, 65))
    flat.w32(A.G, g)
    _run_band(flat, syms)
    flat.w32(A.G, 40)
    assert (_canvas(flat, w, h) == img).all()


def test_sites(flat, syms):
    """MainWin_build's backdrop call reaches t_hb_rules; MainWin_tile_panels' epilogue is `push t_hb_band; ret`."""
    rel = struct.unpack("<i", bytes(flat.mu.mem_read(0x459F66, 4)))[0]
    assert bytes(flat.mu.mem_read(0x459F65, 1)) == b"\xE8" and 0x459F6A + rel == syms["t_hb_rules"]
    assert bytes(flat.mu.mem_read(A.EPILOGUE, 6)) == b"\x68" + struct.pack("<I", syms["t_hb_band"]) + b"\xC3"


def test_region_holds_only_this_group():
    """pcave2 0x48000..0x49FFF is this group's region: exactly g_hb_rules_tbl, t_hb_rules and t_hb_band, each inside its
    slot (pcave2 grown 0x49000 -> 0x4A000, 2026-12-28)."""
    import apply_patches as ap
    _s, _g, caves, _sym = ap.load_patches(Path(ap.DEFAULT_PATCHES))
    cave = next(c for c in caves if c["id"] == "pcave2")
    assert int(cave["length"]) >= A.REGION[1]
    inside = {}
    for ct in cave.get("contents", []) or []:
        off = int(ct["offset"])
        n = ap.ByteTemplate(str(ct["bytes"])).total_length
        if off < A.REGION[1] and off + n > A.REGION[0]:
            inside[ct["id"]] = (off, off + n)
    assert set(inside) == {"g_hb_rules_tbl", "t_hb_rules", "t_hb_band"}, inside
    assert inside["g_hb_rules_tbl"] == (A.TBL_OFF, A.TBL_OFF + A.TBL_SIZE)
    assert A.OFF_RULES <= inside["t_hb_rules"][0] and inside["t_hb_rules"][1] <= A.OFF_BAND
    assert A.OFF_BAND <= inside["t_hb_band"][0] and inside["t_hb_band"][1] <= A.OFF_LIMIT
