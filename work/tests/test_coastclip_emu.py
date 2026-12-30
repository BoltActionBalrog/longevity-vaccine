"""uimod's coast clip (src/uimod/src/coastclip_core.h + coastclip.cpp) on the REAL engine's map draw.

Base-game bug: on a coast tile the uranium (and geothermal) overlay's overhang past the tile's upper edges stays in the
sea after the tile's own coast hid the in-tile part. The fix takes back the overhang pixels that lie over an OCEAN tile
(coastclip_core.h: ocean tiles and every corner touching water sit at sea level, so the flat grid locates the sea).
Here MapWin_gen_terrain_poly 0x4632D0 draws synthetic maps under Unicorn (coastclip_emu.py: the baked image, the game's
own art, the shipped header at the DLL's call site with the frame values the DLL reads, the shipped map test on the
emulated map), each scene as vanilla, fixed, bare (no overlays) and with overlays on the even / the odd rows only.
The sea / water masks are MEASURED on the bare render: sea = last painted by an ocean tile, water = that or by a coast
call (Engine.render water=True).

  1. the bug is there: vanilla draws overlay pixels on sea;
  2. fixed draws none -- not one overlay pixel on a pixel an ocean tile painted, nor on one a land tile's own coast
     painted as shore water (water touching only a corner of it; Shore records it by running that coast twice, and
     the second run must write exactly what the first did);
  3. fixed changes nothing on land: every pixel that differs from vanilla is water (1 px of raster slack);
  4. fixed only ever takes overlay pixels back: each pixel is vanilla's, or the bare map's, or (where a tile's overhang
     lay over its neighbour's own overlay -- neighbours sit on rows of opposite parity) one of the row renders';
  5. away from the sea nothing changes: an all-land map renders byte-identical, and no blit is even armed;
  6. under a clip strip (the scroll path's) nothing outside the strip changes, and 2.-3. hold inside it;
  7. with faction borders drawn (their pass overwrites the frame's lift slot before the coast) 1.-4. still hold;
  8. a partial redraw (rows from r0 down, over the canvas a full render left) gives the full render back exactly:
     the shore records outlive the pass that made them -- after a scroll (the records move with the canvas) and after
     a clipped redraw (a record is rewritten only inside the clip) too;
  9. on the first draw after a zoom change (a fresh altitude cache) a tile drawn off the view grid is clipped against
     the grid: 2.-3. hold. A round map shown twice: 1.-4. hold on both copies.
Terrain: flat, and hilly at the game's own per-level lifts (25, and 8 under the low-relief preference) with heights
that rise from the shore (coast_levels; rough = a hill can stand on the shore). Vertical cliffs on the shore
(cliff_levels: any height on any tile) are a bounded tripwire, not a claim: there a NEIGHBOUR's raised centre can bulge
over the sea's flat footprint, and overhang onto that bulge is taken back too (a known residual).
Scenes: random coastlines and the audit's neighbour layouts around one tile (one ocean edge each way, vertex-only water,
ocean to the left with land above-left -- where a coast-coverage rule cut dry-land art -- lakes, a lone island).
Zooms: the engine's index path (-7, -6, 0, 6) and PRACX's num/den (40/16 = 2.5x, 88/16 = 5.5x: the 4K range, through
the baked zoom-cap thunk).
Cost: boot + load_terrain ~3 s per worker; a random-map case 0.5-4 s (five renders), a layout case 0.2-2.5 s, an
island 0.5-6 s (the 5.5x canvas is 3.9K x 2K).
"""
from __future__ import annotations

import ctypes
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
pytest.importorskip("unicorn", reason="unicorn absent")

import cpp_harness  # noqa: E402

pytestmark = pytest.mark.skipif(not cpp_harness.have_toolchain(), reason="VS 2022 toolchain absent")

import coastclip_emu as C  # noqa: E402

OX, OY = 40, 200          # room above the map for the lifted rows


@pytest.fixture(scope="module")
def engine(baked_exe):
    return C.Engine(baked_exe, C.core_dll())


def levels_for(terrain, land, seed):
    if terrain == "flat":
        return None, 0
    if terrain == "cliffs":
        return C.cliff_levels(land, seed), C.LIFT_GAME
    lift = C.LIFT_LOW if terrain.endswith("-low") else C.LIFT_GAME
    return C.coast_levels(land, seed, terrain.startswith("rough")), lift


def territory(W, H):
    """Two factions' territory split down the middle, sea and land alike: a border runs through every coast."""
    return {(x, y): 1 if x < W // 2 else 2 for y in range(H) for x in range(y & 1, W, 2)}


def scene(eng, land, lm, W, H, zoom=0, num=0, terrain="flat", seed=0, fix_only=False, clip=None, levels=None,
          borders=False, copies=1):
    """copies=2: a round map drawn twice across the canvas (every tile on screen twice)."""
    z = C.tile_size(zoom, num, 16)
    cols = (lambda y: range(y & 1, copies * W, 2)) if copies > 1 else None
    terr = territory(W, H) if borders else None
    flags = C.FLAGS | (C.BORDERS if borders else 0)
    base_levels, lift = levels_for(terrain, land, seed)
    levels = base_levels if levels is None else levels
    variants = {"vanilla": (lm, False), "fixed": (lm, True)}
    if not fix_only:
        variants.update(bare=({}, False),
                        even=({t: v for t, v in lm.items() if t[1] % 2 == 0}, False),
                        odd=({t: v for t, v in lm.items() if t[1] % 2 == 1}, False))
    out, stats = {}, None
    for name, (marks, fix) in variants.items():
        eng.layout(land, marks, W, H, levels, terr, flat=copies == 1)
        con = eng.console(W, H, zoom, lift) if lift else 0
        b = eng.new_canvas(copies * W * 4 * z + 2 * OX, H * 2 * z + 2 * OY + 4 * z)
        if clip:
            eng.set_clip(b, *clip)
        eng.render(b, W, H, zoom, num, 16, console=con, fix=fix, ox=OX, oy=OY, flags=flags, water=(name == "bare"),
                   cols=cols)
        out[name] = eng.pixels(b)
        if name == "bare":
            out["water"], out["sea"] = eng.water.copy(), eng.sea.copy()
        if fix:
            stats = dict(blits=eng.blits, armed=eng.armed, restored=eng.restored, max_lift=eng.max_lift,
                         corner_over_top=eng.corner_over_top, centre_over_top=eng.centre_over_top,
                         shore_runs=eng.shore_runs, nondeterministic=eng.nondeterministic,
                         lift_clobbered=eng.lift_clobbered, off_grid=eng.off_grid, records=eng.dll.cc_shore_count(eng.shore),
                         record_bytes=eng.dll.cc_shore_bytes(eng.shore))
            assert eng.nondeterministic == 0, "a coast quadrant's second run wrote something the first did not"
    return z, out, stats


def dilate(m):
    d = m.copy()
    d[1:, :] |= m[:-1, :]; d[:-1, :] |= m[1:, :]; d[:, 1:] |= m[:, :-1]; d[:, :-1] |= m[:, 1:]
    return d


def check(o, region=None):
    """Claims 1-4 on one scene (region: a mask the checks are limited to)."""
    v, f, bare = o["vanilla"], o["fixed"], o["bare"]
    reg = np.ones(v.shape, bool) if region is None else region
    sea = o["sea"] & reg
    assert ((v != bare) & sea).sum() > 0, "the scene must show the base-game bug"
    floating = np.argwhere((f != bare) & sea)
    assert len(floating) == 0, f"overlay pixels left on sea at (y, x) {floating[:8].tolist()}"
    shore = np.argwhere((f != bare) & o["water"] & reg)    # a land tile's own coast water (Shore)
    assert len(shore) == 0, f"overlay pixels left on shore water at (y, x) {shore[:8].tolist()}"
    on_land = np.argwhere((f != v) & ~dilate(o["water"]))
    assert len(on_land) == 0, f"pixels changed away from any water at (y, x) {on_land[:8].tolist()}"
    allowed = (f == v) | (f == bare) | (f == o["even"]) | (f == o["odd"])
    assert allowed.all(), f"pixels that are no render's: {np.argwhere(~allowed)[:8].tolist()}"


RANDOM = [  # (seed, zoom index, PRACX num /16, terrain)
    (3, 0, 0, "flat"), (3, 0, 0, "smooth"), (5, 0, 0, "rough"), (7, 0, 0, "rough-low"), (3, -6, 0, "rough"),
    (3, 6, 0, "smooth"), (3, 0, 40, "rough"), (5, 0, 40, "flat"), (3, 0, 88, "smooth"),
]


@pytest.mark.parametrize("seed,zoom,num,terrain", RANDOM, ids=[f"s{s}-z{z}-n{n}-{t}" for s, z, n, t in RANDOM])
def test_random_coasts(engine, seed, zoom, num, terrain):
    W, H = (10, 9) if num >= 64 else (16, 14)
    land = C.random_land(seed, W, H)
    _, o, st = scene(engine, land, C.overlays(land, seed, 0.5), W, H, zoom, num, terrain, seed)
    check(o)
    assert st["restored"] > 0


PEAKS = ((6, 4), (7, 3), (8, 4))    # shore tiles (x + y even) of island(7, 6, 4): its north-west, top and north-east coasts


ISLANDS = [("smooth", 88), ("rough", 88), ("rough-peaks", 40), ("rough-peaks", 0)]


@pytest.mark.parametrize("terrain,num", ISLANDS, ids=[f"{t}-n{n}" for t, n in ISLANDS])
def test_hilly_island(engine, terrain, num):
    """An island big enough to rise inland, at the game's lift 25.
    At PRACX 88/16 (5.5x, the 4K range) tiles stand up to ~100 px above their flat place and vanilla leaves whole glyphs
    out in open sea. rough-peaks raises three shore tiles to level 6: their sea-side corners stay at sea level while the
    rest stand high, so a corner stands above the top corner (the diamond check must accept that) and the raised centre
    above the corner outline (the tile's own paint must include its spokes). Both need a lift past half a tile's
    height, and get_alt caps a lift at 127 px (a signed byte), which is below half a tile at 5.5x (138 px): so the peaks
    run at 2.5x and at zoom 0, and the test asserts the two shapes really occurred."""
    W, H = 14, 13
    land = C.island(7, 6, 4)
    lm = C.overlays(land, 11, 0.5)
    levels = None
    if terrain == "rough-peaks":
        levels = C.coast_levels(land, 11, True)
        levels.update({t: 6 for t in PEAKS})
        lm.update({t: C.LM_URANIUM for t in PEAKS})
    z, o, st = scene(engine, land, lm, W, H, 0, num, terrain.replace("-peaks", ""), 11, levels=levels)
    assert st["max_lift"] >= z, f"the scene is not hilly enough to test anything (max lift {st['max_lift']} px)"
    if terrain == "rough-peaks":
        assert st["corner_over_top"] and st["centre_over_top"], st
    check(o)


@pytest.mark.parametrize("seed,num", [(3, 0), (5, 40)])
def test_cliff_coasts_tripwire(engine, seed, num):
    """Vertical shore cliffs (any height on any tile, the game's lift 25): no overlay left on sea beyond a trace, and
    what is taken back off land (overhang onto a neighbour's raised bulge) stays a small fraction of what is fixed."""
    W, H = 16, 14
    land = C.random_land(seed, W, H)
    _, o, _ = scene(engine, land, C.overlays(land, seed, 0.5), W, H, 0, num, "cliffs", seed)
    v, f, bare, sea = o["vanilla"], o["fixed"], o["bare"], o["sea"]
    on_sea_vanilla = int(((v != bare) & sea).sum())
    assert on_sea_vanilla > 0
    assert ((f != bare) & sea).sum() <= on_sea_vanilla // 100
    assert ((f != v) & ~dilate(o["water"])).sum() <= int((f != v).sum()) // 8


N, NE, E, SE, S, SW, W_, NW = (1 << i for i in range(8))
LAYOUTS = {   # ocean neighbours of the centre tile; every other tile is land
    "nw-edge": NW, "ne-edge": NE, "north-vertex": N, "west-ocean-nw-land": W_ | SW, "west-vertex": W_,
    "east-ocean-ne-land": E | SE, "lake-ring": NW | N | NE, "lone-island": 0xFF,
}
LAYOUT_ZOOMS = [(0, 0, "flat"), (-7, 0, "flat"), (0, 0, "rough"), (0, 40, "smooth"), (0, 88, "flat")]


@pytest.mark.parametrize("zoom,num,terrain", LAYOUT_ZOOMS, ids=[f"z{z}-n{n}-{t}" for z, n, t in LAYOUT_ZOOMS])
@pytest.mark.parametrize("name", list(LAYOUTS))
@pytest.mark.parametrize("art", ["uranium", "geothermal"])
def test_neighbour_layouts(engine, art, name, zoom, num, terrain):
    W, H, cx, cy = (8, 8, 4, 4) if num >= 64 else (12, 12, 6, 6)
    land = C.neighbourhood(LAYOUTS[name], cx, cy, W, H)
    lm = {t: (C.LM_URANIUM if art == "uranium" else C.LM_GEOTHERMAL) for t in land}
    _, o, _ = scene(engine, land, lm, W, H, zoom, num, terrain, 7)
    if ((o["vanilla"] != o["bare"]) & o["sea"]).any():
        check(o)
    else:   # no overhang reaches the sea here: nothing may change at all
        assert np.array_equal(o["fixed"], o["vanilla"])


def test_all_land_untouched(engine):
    W, H = 16, 14
    land = {(x, y) for y in range(H) for x in range(y & 1, W, 2)}
    _, o, st = scene(engine, land, C.overlays(land, 1), W, H, 0, 0, "cliffs", 1, fix_only=True)
    assert np.array_equal(o["fixed"], o["vanilla"])
    assert st["blits"] > 0 and st["armed"] == 0


def test_clip_strip(engine):
    """A clip strip across the coasts (MapWin_draw_map's scroll path draws exposed strips under a clip): the
    take-back stays inside it."""
    W, H = 16, 14
    land = C.random_land(3, W, H)
    z = C.tile_size(0, 40, 16)
    top, bottom = OY + 3 * 2 * z, OY + 7 * 2 * z
    clip = (0, top, W * 4 * z + 2 * OX, bottom)
    _, o, _ = scene(engine, land, C.overlays(land, 3), W, H, 0, 40, "smooth", 3, clip=clip)
    outside = np.ones(o["vanilla"].shape, bool)
    outside[top:bottom, :] = False
    assert np.array_equal(o["fixed"][outside], o["vanilla"][outside])
    check(o, region=~outside)


def test_ocean_and_cell(engine):
    """The shipped map test and flat-grid cell (the two things the rule decides with) on known inputs."""
    W, H = 12, 12
    engine.layout(C.neighbourhood(NW | N, 6, 6, W, H), {}, W, H)
    assert [engine.ocean(x, y) for x, y in ((5, 5), (6, 4), (7, 5), (6, 6))] == [1, 1, 0, 0]
    assert engine.ocean(6, -1) == -1 and engine.ocean(6, H) == -1 and engine.ocean(-1, 5) == -1   # flat map: no wrap

    def cell(px, py):
        a, b = ctypes.c_int(), ctypes.c_int()
        engine.dll.cc_cell(100, 50, 48, px, py, ctypes.byref(a), ctypes.byref(b))
        return a.value, b.value
    assert cell(100, 74) == (0, 0)                                     # the centre (top corner (100, 50), hw 48)
    assert cell(52, 50) == (-1, -1) and cell(148, 50) == (1, -1)       # the upper-left / upper-right centres
    assert cell(100, 26) == (0, -2) and cell(100, 122) == (0, 2)       # the tiles straight above / below
    # ON the shared upper edges: the engine fills a diamond's left edges, so the upper-left edge is this tile's and the
    # upper-right edge the upper-right neighbour's (its lower-left edge)
    assert cell(76, 62) == (0, 0) and cell(124, 62) == (1, -1)
    assert cell(76, 61) == (-1, -1) and cell(124, 63) == (0, 0)        # a row off them: the tile they face


BORDER_CASES = [(3, 0, 0, "flat"), (5, 0, 0, "rough"), (3, 0, 40, "smooth"), (5, 0, 88, "rough")]


@pytest.mark.parametrize("seed,zoom,num,terrain", BORDER_CASES, ids=[f"s{s}-z{z}-n{n}-{t}" for s, z, n, t in BORDER_CASES])
def test_faction_borders(engine, seed, zoom, num, terrain):
    """Territory borders on (two factions, the line through every coast): the border pass reuses the lift slot
    [ebp-0x40] as a flag between the overlay and the coast, so a shore record placed from it would sit in the wrong
    place inside any territory. Claims 1-4 hold, the slot really was overwritten, and shore water was recorded."""
    W, H = (10, 9) if num >= 64 else (16, 14)
    land = C.random_land(seed, W, H)
    _, o, st = scene(engine, land, C.overlays(land, seed, 0.5), W, H, zoom, num, terrain, seed, borders=True)
    if terrain != "flat":                 # flat: the lift is 0, and so is most of what the border pass writes there
        assert st["lift_clobbered"] > 0, st
    assert st["shore_runs"] > 0, st
    check(o)


@pytest.mark.parametrize("seed,num,terrain", [(3, 40, "smooth"), (5, 0, "rough")])
def test_partial_redraw_keeps_shore_records(engine, seed, num, terrain):
    """gen_map under a dirty rect redraws some rows over what the canvas already shows. Redrawing every row from r0 down
    (the overlay tiles there, without the shore tiles above them) must give the full fixed render back exactly: the
    shore records made by the full render are still there. With them cleared the shore leak comes back somewhere --
    so the records are what does it."""
    W, H = 16, 14
    land = C.random_land(seed, W, H)
    lm = C.overlays(land, seed, 0.5)
    base_levels, lift = levels_for(terrain, land, seed)
    z = C.tile_size(0, num, 16)
    shape = (W * 4 * z + 2 * OX, H * 2 * z + 2 * OY + 4 * z)
    leaked = 0
    for r0 in (H // 3, H // 2, 2 * H // 3):
        out = {}
        for keep in (True, False):
            engine.layout(land, lm, W, H, base_levels)
            con = engine.console(W, H, 0, lift) if lift else 0
            b = engine.new_canvas(*shape)
            engine.render(b, W, H, 0, num, 16, console=con, fix=True, ox=OX, oy=OY)
            full = engine.pixels(b)
            engine.render(b, W, H, 0, num, 16, console=con, fix=True, ox=OX, oy=OY, rows=set(range(r0, H)),
                          keep_shore=keep)
            out[keep] = engine.pixels(b)
        diff = np.argwhere(out[True] != full)
        assert len(diff) == 0, f"r0={r0}: a partial redraw changed {len(diff)} px, e.g. (y, x) {diff[:8].tolist()}"
        leaked += int((out[False] != full).sum())
    assert leaked > 0, "the scene never needed a record from an earlier pass"


def test_dense_wide_coast(engine):
    """Zoomed out (index -4) over a wide, overlay-dense coast: well over a hundred shore tiles are recorded in one pass.
    Claims 1-4 hold, and the records stay within budget. (A fixed pool of a dozen records leaves ~30 px of overlay on
    shore water here: a record goes before the overlay tile below it is drawn.) ~3 s: five renders of 320 tiles."""
    W, H = 40, 16
    land = C.random_land(9, W, H, 0.6)
    lm = {t: (C.LM_GEOTHERMAL if (t[0] // 2 + t[1]) % 2 else C.LM_URANIUM) for t in land}
    _, o, st = scene(engine, land, lm, W, H, -4, 0, "flat", 9)
    check(o)
    assert st["records"] > 100, st
    assert 0 < st["record_bytes"] <= (64 << 20), st


@pytest.mark.parametrize("seed", [7, 27])
def test_fresh_altitude_cache(engine, seed):
    """The first draw after a zoom change, at 5.5x over shore cliffs: a tile with a corner above 127 px is placed by its
    caller with the corner's computed altitude but drawn with the cached one (clamped to 127), so it sits off the view
    grid. Its overhang is located against the GRID: none is left on sea, and nothing is taken back over land (sprY +
    lift there took back 11 / 36 px of art over land on these seeds)."""
    W, H = 10, 9
    land = C.random_land(seed, W, H)
    _, o, st = scene(engine, land, C.overlays(land, seed, 0.5), W, H, 0, 88, "cliffs", seed)
    assert st["off_grid"] > 0, st
    v, f, bare = o["vanilla"], o["fixed"], o["bare"]
    assert ((v != bare) & o["sea"]).sum() > 0
    floating = np.argwhere((f != bare) & o["sea"])
    assert len(floating) == 0, f"overlay pixels left on sea at (y, x) {floating[:8].tolist()}"
    on_land = np.argwhere((f != v) & ~dilate(o["water"]))
    assert len(on_land) == 0, f"pixels changed away from any water at (y, x) {on_land[:8].tolist()}"
    shore = np.argwhere((f != bare) & o["water"])
    assert len(shore) == 0, f"overlay pixels left on shore water at (y, x) {shore[:8].tolist()}"


@pytest.mark.parametrize("seed,num,terrain", [(3, 40, "flat"), (5, 40, "smooth"), (5, 0, "rough")])
def test_clipped_redraw_keeps_the_record_outside_the_clip(engine, seed, num, terrain):
    """A redraw of every row under a clip that cuts through the shore tiles above row r0 (a dirty rect, a scroll strip)
    gives the full render back; so must a later redraw of rows r0 and below without that clip: the shore water the
    clipped redraw did not repaint is still on the canvas and still in the records."""
    W, H = 16, 14
    land = C.random_land(seed, W, H)
    lm = C.overlays(land, seed, 0.5)
    levels, lift = levels_for(terrain, land, seed)
    z = C.tile_size(0, num, 16)
    shape = (W * 4 * z + 2 * OX, H * 2 * z + 2 * OY + 4 * z)
    engine.layout(land, lm, W, H, levels)
    con = engine.console(W, H, 0, lift) if lift else 0
    b = engine.new_canvas(*shape)

    def render(**k):
        engine.render(b, W, H, 0, num, 16, console=con, fix=True, ox=OX, oy=OY, **k)
    render()
    full = engine.pixels(b)
    r0 = H // 2
    for cut in (-z, 0):
        render()
        engine.set_clip(b, 0, 0, shape[0], OY + r0 * 2 * z + cut)
        render(keep_shore=True)
        engine.set_clip(b, 0, 0, *shape)
        assert np.array_equal(engine.pixels(b), full)
        render(rows=set(range(r0, H)), keep_shore=True)
        diff = np.argwhere(engine.pixels(b) != full)
        assert len(diff) == 0, f"cut {cut}: {len(diff)} px differ, e.g. (y, x) {diff[:8].tolist()}"


@pytest.mark.parametrize("seed,num,terrain", [(3, 40, "smooth"), (5, 0, "rough")])
def test_scroll_moves_the_records(engine, seed, num, terrain):
    """MapWin_draw_map's scroll path: the canvas content moves two rows down (Buffer_copy_4's self-copy, the DLL's
    hook moves the shore records with it), then rows from r0 down are redrawn at the new place. The result is the full
    render at the new place, exactly; without moving the records the shore leak comes back somewhere."""
    W, H = 16, 14
    land = C.random_land(seed, W, H)
    lm = C.overlays(land, seed, 0.5)
    levels, lift = levels_for(terrain, land, seed)
    z = C.tile_size(0, num, 16)
    D = 4 * z
    shape = (W * 4 * z + 2 * OX, H * 2 * z + 2 * OY + 4 * z)
    engine.layout(land, lm, W, H, levels)
    b = engine.new_canvas(*shape)
    engine.render(b, W, H, 0, num, 16, console=engine.console(W, H, 0, lift) if lift else 0, fix=True, ox=OX,
                  oy=OY + D)
    ref = engine.pixels(b)
    leaked = 0
    for r0 in (H // 3, H // 2, 2 * H // 3):
        out = {}
        for move in (True, False):
            b = engine.new_canvas(*shape)
            con = engine.console(W, H, 0, lift) if lift else 0
            engine.render(b, W, H, 0, num, 16, console=con, fix=True, ox=OX, oy=OY)
            engine.scroll(b, 0, D, shift_records=move)
            engine.render(b, W, H, 0, num, 16, console=con, fix=True, ox=OX, oy=OY + D, rows=set(range(r0, H)),
                          keep_shore=True)
            out[move] = engine.pixels(b)
        diff = np.argwhere(out[True] != ref)
        assert len(diff) == 0, f"r0={r0}: {len(diff)} px differ from the full render, e.g. (y, x) {diff[:8].tolist()}"
        leaked += int((out[False] != ref).sum())
    assert leaked > 0, "the scene never needed a moved record"


@pytest.mark.parametrize("seed,zoom,num,terrain", [(3, 0, 40, "flat"), (5, 0, 0, "rough")])
def test_round_map_shown_twice(engine, seed, zoom, num, terrain):
    """A round map drawn twice across the view (PRACX's whole-map zoom shows the seam column twice; a wide view whole
    copies): every shore tile has a record per copy, and claims 1-4 hold on both copies."""
    W, H = 16, 14
    land = C.random_land(seed, W, H)
    _, o, st = scene(engine, land, C.overlays(land, seed, 0.5), W, H, zoom, num, terrain, seed, copies=2)
    check(o)


@pytest.mark.parametrize("seed,num", [(7, 40), (9, 0)])
def test_terraform_then_redraw(engine, seed, num):
    """Every shore tile with an overlay tile below is raised two levels (a terraform) between two full renders on the
    same canvas, records kept: their new draws have other corners, but meet the overlay tiles at the same ones. The
    result must be what the same map renders with no earlier records (the old records replaced, not consulted)."""
    W, H = 16, 14
    land = C.random_land(seed, W, H)
    lm = C.overlays(land, seed, 0.5)
    levels = C.coast_levels(land, seed, True)
    z = C.tile_size(0, num, 16)
    shape = (W * 4 * z + 2 * OX, H * 2 * z + 2 * OY + 4 * z)

    def sea(x, y):
        return 0 <= y < H and (x % W, y) not in land
    shore = [t for t in land if any(sea(t[0] + dx, t[1] + dy) for dx, dy in C.NEIGHBOURS)
             and any((t[0] + dx, t[1] + dy) in lm for dx, dy in ((-1, 1), (1, 1), (0, 2)))]
    raised = dict(levels)
    for t in shore:
        raised[t] = min(7, raised.get(t, 3) + 2)

    def render(b, keep):
        engine.render(b, W, H, 0, num, 16, console=engine.console(W, H, 0, C.LIFT_GAME), fix=True, ox=OX, oy=OY,
                      keep_shore=keep)
    engine.layout(land, lm, W, H, levels)
    b = engine.new_canvas(*shape)
    render(b, False)
    engine.layout(land, lm, W, H, raised)
    render(b, True)
    stale = engine.pixels(b)
    b = engine.new_canvas(*shape)
    render(b, False)
    fresh = engine.pixels(b)
    diff = np.argwhere(stale != fresh)
    assert len(diff) == 0, f"{len(diff)} px differ from a render with no earlier records, e.g. (y, x) {diff[:8].tolist()}"
