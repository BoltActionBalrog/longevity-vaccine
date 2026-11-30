"""uimod's coast clip core (src/uimod/src/coastclip_core.h) on SYNTHETIC canvases: each rule of the shore-water
record pinned on its own, where the engine scenes (test_coastclip_emu.py) may never meet it.

Geometry: tiles of half width 16 (half height 8). Overlay tile T = (5, 5), its flat top corner at (100, 100); its
upper neighbours NW P = (4, 4), NE (6, 4), N (5, 3). A shore record is made the way coastclip.cpp makes one: BeginCoast
marks the quadrant, the test writes the "coast" (the same pixels on both runs), MidCoast, writes it again, EndCoast.
The overlay blit is the test writing overlay values between BeforeBlit and AfterBlit.

  1. an overhang pixel over a neighbour's recorded shore water that still holds that water is taken back;
  2. ... not when the pixel no longer holds the recorded value (drawn over since: the value check);
  3. ... not when the neighbour's record does not share the tile's corners (another place: the corner check);
  4. ... also inside the tile's own flat cell, above what the tile paints (a corner drawn below the flat grid);
  5. a quadrant that does not follow the last one starts a new draw: the earlier draw's marks are gone;
  6. a draw of the same tile at another place (a round map's second copy) is a record of its own;
  7. Shift moves a canvas's records with its content; a tile size change on a canvas drops its records;
  8. a raised centre's shore water above the tile's corners is recorded (the box's room above the corners);
  9. the view grid, not sprY + lift, locates the sea; a tile off it by more than half a tile height is left alone;
 10. a redraw under a clip rewrites the record inside the clip and keeps it outside;
 11. a record is consulted only while its tile is land with water beside it;
 12. a redraw of a tile whose other corners moved (a terraform) replaces its record there;
 13. the canvas list is least recently used; a re-box keeps the records within budget; Forget drops a canvas.
Cost: one host-DLL build (shared with test_coastclip_emu.py), then microseconds per case.
"""
from __future__ import annotations

import ctypes
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
pytest.importorskip("unicorn", reason="unicorn absent")

import cpp_harness  # noqa: E402

pytestmark = pytest.mark.skipif(not cpp_harness.have_toolchain(), reason="VS 2022 toolchain absent")

import coastclip_emu as C  # noqa: E402

HW = 16
WATER, LAND, OVERLAY, OTHER = 0x30, 0x50, 0x77, 0x51
CW, CH = 240, 200
MW, MH = 12, 12


@pytest.fixture(scope="module")
def dll():
    return C.core_dll()


class Rig:
    """One canvas, one map, one clip + shore record (fresh per test)."""

    def __init__(self, dll, budget=None):
        self.dll = dll
        self.buf = (ctypes.c_uint8 * (CW * CH))(*([LAND] * (CW * CH)))
        self.p = ctypes.addressof(self.buf)
        self.clip = dll.cc_new()
        self.shore = dll.cc_shore_new() if budget is None else dll.cc_shore_new_budget(budget)
        dll.cc_use_shore(self.clip, self.shore)
        tiles = bytearray(0x2C * (MW // 2) * MH)
        for y in range(MH):
            for x in range(y & 1, MW, 2):
                tiles[(y * (MW // 2) + x // 2) * 0x2C] = 3 << 5          # land everywhere
        self.tiles = tiles
        self.set_ocean(2, 4)                                             # some sea nearby (BeforeBlit's pre-check),
        self.set_ocean(3, 3)                                             # beside NW and N (their coasts)
        self.set_overlay(5, 5)

    def set_ocean(self, x, y):
        self.tiles[(y * (MW // 2) + x // 2) * 0x2C] = 2 << 5

    def set_land(self, x, y):
        self.tiles[(y * (MW // 2) + x // 2) * 0x2C] = 3 << 5

    def set_overlay(self, x, y):
        o = (y * (MW // 2) + x // 2) * 0x2C + 0x0C
        self.tiles[o:o + 4] = C.LM_URANIUM.to_bytes(4, "little")

    def map(self):
        self._blk = bytes(self.tiles)
        return self._blk, MW // 2, MW, MH, 1

    def px(self, x, y):
        return self.buf[x + y * CW]

    def put(self, x, y, v):
        self.buf[x + y * CW] = v

    def coast(self, tile, corners, pixels, qi=0, value=WATER, clip=(0, 0, CW, CH), buf=None):
        """A coast quadrant of land tile `tile` drawn with these corners, painting `pixels` (its quadrant polygon =
        their bounding box); True when the record ran it twice."""
        xs, ys = [p[0] for p in pixels], [p[1] for p in pixels]
        poly = (ctypes.c_int * 8)(min(xs), min(ys), max(xs), min(ys), max(xs), max(ys), min(xs), max(ys))
        q = (ctypes.c_int * 8)(*[v for pt in corners for v in pt])
        k = (ctypes.c_int * 4)(*clip)
        buf = self.buf if buf is None else buf
        p = ctypes.addressof(buf)
        twice = self.dll.cc_shore_begin(self.shore, p, CW, CW, CH, k, poly, 4, q, qi, *self.map(), *tile)
        inside = [(x, y) for x, y in pixels if clip[0] <= x < clip[2] and clip[1] <= y < clip[3]]   # the draw is clipped
        for x, y in inside:
            buf[x + y * CW] = value
        if twice:
            self.dll.cc_shore_mid(self.shore, p, CW, CW, CH)
            for x, y in inside:
                buf[x + y * CW] = value
            self.dll.cc_shore_end(self.shore, p, CW, CW, CH)
        return twice

    def blit(self, corners, overhang, flat_top=100, spr_y=None, grid=None, tile=(5, 5)):
        """The overlay blit of `tile` drawn with `corners`, its flat top (sprY + lift) at flat_top; writes OVERLAY at
        `overhang`; returns how many came back (-1: not armed)."""
        q = (ctypes.c_int * 8)(*[v for pt in corners for v in pt])
        top = corners[1]
        spr_y = flat_top - 10 if spr_y is None else spr_y
        armed = self.dll.cc_before_blit(self.clip, self.p, CW, CW, CH, q, top[0], top[1], spr_y, flat_top - spr_y,
                                        *self.map(),
                                        *tile, 0 if grid is None else 1, 0 if grid is None else grid)
        for x, y in overhang:
            self.put(x, y, OVERLAY)
        return self.dll.cc_after_blit(self.clip, self.p, CW, CW, CH) if armed else -1


def diamond(tx, ty, top=(100, 100), lifts=(0, 0, 0, 0)):
    """The corners (left, top, right, bottom) of tile (tx, ty) on the grid where (5, 5)'s top corner is `top`."""
    cx, cy = top[0] + (tx - 5) * HW, top[1] + (ty - 5) * HW // 2
    pts = [(cx - HW, cy + HW // 2), (cx, cy), (cx + HW, cy + HW // 2), (cx, cy + HW)]
    return [(x, y - lift) for (x, y), lift in zip(pts, lifts)]


T = diamond(5, 5)
NW, N = diamond(4, 4), diamond(5, 3)
# a pixel above T's upper-left edge, inside NW's diamond near its bottom; one more for the value check
A, B = (92, 101), (90, 102)


def test_overhang_on_recorded_shore_water_comes_back(dll):
    r = Rig(dll)
    assert r.coast((4, 4), NW, [A, B])
    assert r.blit(T, [A, B]) == 2
    assert r.px(*A) == WATER and r.px(*B) == WATER


def test_value_check(dll):
    """B was painted as shore water, then something drew over it (OTHER): the overhang there is not over water."""
    r = Rig(dll)
    r.coast((4, 4), NW, [A, B])
    r.put(*B, OTHER)
    assert r.blit(T, [A, B]) == 1
    assert r.px(*A) == WATER and r.px(*B) == OVERLAY


def test_corner_check(dll):
    """The NW record was drawn one pixel lower than T's corners (not where T meets it): it is not consulted."""
    r = Rig(dll)
    r.coast((4, 4), [(x, y + 1) for x, y in NW], [A, B])
    assert r.blit(T, [A, B]) == 0
    assert r.px(*A) == OVERLAY


def test_own_flat_cell_above_the_paint(dll):
    """T's top corner drawn 4 px BELOW its flat place (lift 0 under a mean of 4): just under the flat top corner is
    T's own flat cell, yet above what T paints -- the N neighbour's shore water there comes back too."""
    r = Rig(dll)
    t = [(84, 104), (100, 104), (116, 104), (100, 112)]     # drawn: the flat diamond moved down 4, but the flat top
    n = diamond(5, 3, top=(100, 100))
    n = n[:3] + [(100, 104)]                                 # N's bottom corner is T's (drawn) top corner
    p = (100, 102)                                           # in T's flat cell, above T's top corner
    assert r.coast((5, 3), n, [p])
    assert r.blit(t, [p]) == 1                               # flat top = sprY + lift = 100
    assert r.px(*p) == WATER


def test_quadrant_order_starts_a_new_draw(dll):
    r = Rig(dll)
    r.coast((4, 4), NW, [A], qi=0)
    r.coast((4, 4), NW, [B], qi=1)                           # the same draw: A and B
    r.coast((4, 4), NW, [B], qi=0)                           # a new draw that paints only B
    r.put(*A, WATER)                                         # A still shows the earlier water
    assert r.blit(T, [A, B]) == 1
    assert r.px(*A) == OVERLAY and r.px(*B) == WATER


def test_two_copies_two_records(dll):
    """The same tile drawn at two places (a round map shown twice): each overlay tile below finds its own copy."""
    r = Rig(dll)
    far = 96                                                 # the second copy, 6 tile half-widths to the right
    r.coast((4, 4), NW, [A], qi=0)
    r.coast((4, 4), [(x + far, y) for x, y in NW], [(A[0] + far, A[1])], qi=1)   # follows on: still a new draw
    assert r.dll.cc_shore_count(r.shore) == 2
    assert r.blit(T, [A]) == 1
    assert r.blit([(x + far, y) for x, y in T], [(A[0] + far, A[1])]) == 1


def test_shift_moves_records_and_zoom_drops_them(dll):
    r = Rig(dll)
    r.coast((4, 4), NW, [A])
    # the canvas content moves down 8 px: the record moves with it
    img = bytes(r.buf)
    for y in range(CH - 1, 7, -1):
        r.buf[y * CW:(y + 1) * CW] = img[(y - 8) * CW:(y - 7) * CW]
    dll.cc_shore_shift(r.shore, r.p, 0, 8)
    t8 = [(x, y + 8) for x, y in T]
    assert r.blit(t8, [(A[0], A[1] + 8)], flat_top=108) == 1
    assert r.blit(T, [A]) == 0                     # nothing is recorded at the old place any more
    # a tile of another size drawn on this canvas: a zoom -- the old records are gone
    small = [(200, 190), (208, 186), (216, 190), (208, 194)]
    r.set_overlay(7, 9)
    assert r.coast((8, 8), small, [(207, 189)])
    assert dll.cc_shore_count(r.shore) == 1
    r.put(A[0], A[1] + 8, WATER)
    assert r.blit(t8, [(A[0], A[1] + 8)], flat_top=108) == 0


def test_raised_centre_water_is_recorded(dll):
    """N's centre stands 6 px above its top corner; its coast paints water up there; T's overhang reaching it comes
    back (the record's box has room above the corners)."""
    r = Rig(dll)
    n = diamond(5, 3)
    p = (100, n[1][1] - 6)
    assert r.coast((5, 3), n, [p, (100, n[3][1] - 1)])
    assert r.blit(T, [p], spr_y=p[1] - 4) == 1
    assert r.px(*p) == WATER


def test_view_grid_locates_the_sea(dll):
    """T drawn 3 px above its place on the view grid (a fresh altitude cache): the sea is located from the grid (100),
    not from sprY + lift (97) -- a pixel that is the sea's on the grid and a land tile's on the shifted one comes back;
    12 px off (more than half a tile height, 8) the tile is left alone."""
    r = Rig(dll)
    r.set_ocean(5, 3)                                        # the tile straight above is sea
    t = [(x, y - 3) for x, y in T]
    q8 = (ctypes.c_int * 8)(*[v for pt in t for v in pt])

    def cell(top, x, y):
        a, b = ctypes.c_int(), ctypes.c_int()
        dll.cc_cell(100, top, HW, x, y, ctypes.byref(a), ctypes.byref(b))
        return a.value, b.value
    pick = [(x, y) for y in range(86, 104) for x in range(84, 100)
            if y < dll.cc_upper_edge_row(q8, x) and cell(100, x, y) == (0, -2) and cell(97, x, y) != (0, -2)]
    assert pick, "no pixel tells the two grids apart"
    p = pick[0]
    assert r.blit(t, [p], flat_top=97, grid=100) == 1
    assert r.px(*p) == LAND                                  # back to what was there (the canvas fill)
    assert r.blit(t, [p], flat_top=97, grid=109) == -1
    assert r.blit(t, [p], flat_top=97) == 0                  # no grid: sprY + lift, a land cell


def test_corner_check_straight_above(dll):
    """The tile straight above shares only T's top corner: drawn there it is consulted; drawn one pixel lower it is
    not (its bottom corner is not T's top corner)."""
    p = (100, 96)                                            # above T's top corner, in N's cell
    for dy, back in ((0, 1), (1, 0)):
        r = Rig(dll)
        assert r.coast((5, 3), [(x, y + dy) for x, y in N], [p])
        assert r.blit(T, [p]) == back


def test_clipped_redraw_keeps_the_marks_outside_the_clip(dll):
    """NW redrawn under a clip that leaves B out (a scroll strip, a dirty rect): the canvas still shows NW's water at B,
    and its record still says so."""
    r = Rig(dll)
    r.coast((4, 4), NW, [A, B])
    r.coast((4, 4), NW, [A, B], qi=0, clip=(91, 0, CW, CH))  # a new draw: B (x 90) is outside the clip
    assert r.blit(T, [A, B]) == 2
    assert r.px(*A) == WATER and r.px(*B) == WATER


def test_record_needs_water_beside_its_tile(dll):
    """NW's water was filled in since its record was made (terraformed: no sea touches it, so it draws no coast): the
    record is not consulted -- the pixel there is land now."""
    r = Rig(dll)
    r.coast((4, 4), NW, [A])
    r.set_land(2, 4)
    r.set_land(3, 3)
    r.set_ocean(8, 4)                                        # sea elsewhere, not beside NW (the clip still arms)
    assert r.blit(T, [A]) == 0
    assert r.px(*A) == OVERLAY


def test_canvas_list_is_least_recently_used(dll):
    """Records on five canvases: the one drawn on least recently loses its records, not the one drawn on first."""
    r = Rig(dll)
    other = [(ctypes.c_uint8 * (CW * CH))(*([LAND] * (CW * CH))) for _ in range(4)]
    r.coast((4, 4), NW, [A])                                 # the map canvas, first
    for b in other[:3]:
        r.coast((4, 4), NW, [A], buf=b)
    r.coast((6, 4), diamond(6, 4), [(108, 101)])             # the map canvas again: now the most recent
    r.coast((4, 4), NW, [A], buf=other[3])                   # a fifth canvas
    assert r.blit(T, [A]) == 1


def test_terraform_redraw_replaces_the_record(dll):
    """NW raised (a terraform): its top corner moves, the corners it shares with T do not. Its new draw paints only B;
    A still shows the old water. The new draw's record replaces the old one: A is not water any more as far as the
    clip knows, B is."""
    r = Rig(dll)
    r.coast((4, 4), NW, [A])
    raised = [NW[0], (NW[1][0], NW[1][1] - 2), NW[2], NW[3]]
    r.coast((4, 4), raised, [B])
    assert dll.cc_shore_count(r.shore) == 1
    assert r.blit(T, [A, B]) == 1
    assert r.px(*A) == OVERLAY and r.px(*B) == WATER


def test_record_of_a_tile_now_ocean_is_not_consulted(dll):
    """N became ocean since its record was made: its record is not consulted (T's own flat cell is not the sea's)."""
    r = Rig(dll)
    t = [(84, 104), (100, 104), (116, 104), (100, 112)]
    n = diamond(5, 3)[:3] + [(100, 104)]
    p = (100, 102)
    r.coast((5, 3), n, [p])
    r.set_ocean(5, 3)
    assert r.blit(t, [p]) == 0
    assert r.px(*p) == OVERLAY


def test_rebox_keeps_the_budget(dll):
    """A record clamped at the canvas's left edge, moved right by a scroll and drawn again there, grows to its whole
    box: the least recently drawn others go so the records stay within the budget."""
    budget = 12000
    r = Rig(dll, budget=budget)
    r.set_overlay(7, 7)                                              # (6, 6) and (8, 6) above it qualify too
    full = [((6, 4), diamond(6, 4)), ((5, 3), diamond(5, 3)), ((6, 6), diamond(6, 6)), ((8, 6), diamond(8, 6))]
    for tile, q in full:
        r.coast(tile, q, [(q[1][0], q[1][1] + 2)])
    edge = [(-8, 20), (8, 12), (24, 20), (8, 28)]                    # its box clamped at x = 0
    r.coast((4, 4), edge, [(8, 14)])
    assert dll.cc_shore_bytes(r.shore) <= budget
    dll.cc_shore_shift(r.shore, r.p, 12, 0)
    r.coast((4, 4), [(x + 12, y) for x, y in edge], [(20, 14)])     # the same place: the record grows (re-box)
    assert dll.cc_shore_bytes(r.shore) <= budget
    assert dll.cc_shore_count(r.shore) >= 1


def test_forget_drops_a_canvas(dll):
    r = Rig(dll)
    r.coast((4, 4), NW, [A])
    dll.cc_shore_forget(r.shore, r.p)
    assert dll.cc_shore_count(r.shore) == 0
    assert r.blit(T, [A]) == 0


def test_a_draw_does_not_continue_across_other_draws(dll):
    """NW is the last tile recorded (quadrant 0 painting A); its next draw at the same place starts at quadrant 2 and
    paints only B. Another tile's draw came in between -- its overlay blit (Break) or a coast that is not recorded --
    so that is a new draw: A's mark is cleared."""
    for between in ("blit", "coast"):
        r = Rig(dll)
        r.coast((4, 4), NW, [A], qi=0)
        if between == "blit":
            dll.cc_shore_break(r.shore)
        else:
            assert not r.coast((8, 8), diamond(8, 8), [(150, 150)])     # no overlay below (8, 8): not recorded
        r.coast((4, 4), NW, [B], qi=2)
        r.put(*A, WATER)
        assert r.blit(T, [A, B]) == 1, between
        assert r.px(*A) == OVERLAY and r.px(*B) == WATER
