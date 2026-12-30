"""CHOOSE YOUR FACTIONS under Thinker 5.6.2: the PAINT. Guarded canvases, the two builds' pixels, the frame clamp.

The picker's geometry at every g is test_scaling_thinker_picker_e2e.py (same images, same helper:
thinker_pick_emu.py -- read its limits there). This module is what that one leaves out: real paints, which cost
3..12 s each under Unicorn.

NOT IN THE PRE-COMMIT SWEEP, on purpose: the hook runs `pytest -k scaling`, and nothing here has "scaling" in its
name (that keyword is how this suite puts a test in or out of the sweep). The full suite runs every test below.
What guards the paint at commit time is test_scaling_frame_clamp_guard.py: the baked clamp, from each of the six
renderers, against the law at every g.

WHICH g ARE PAINTED, and why: 17 (the first scaled g), 22 and 25 (1920x1080 and 1600x1200, the non-4K targets),
37 (the first g at which the unfixed picker died) and 40 (4K). g = 16 has its own test: the Thinker-built picker
pixel-for-pixel against the same bake with the five entry sites and the clamp reverted.

  * first paint, per g: Thinker's build, then the window's FIRST paint on canvases between write-watched guard
    bands (both connector modes, all seven name rows): no write outside a canvas, every Buffer_resize request
    positive and inside the window. Then the engine's build, painted the same way: all 18 canvases (window, list,
    16 buttons) pixel-equal between the two builds.
  * the builds above skip their own first paint (the harness gate, thinker_pick_emu.TPicker._paint_gate) so that
    the guarded paint is the first. One test opens the gate -- the image as the game runs it -- and shows the build
    is the same build: same geometry, same pixels (g = 22), with the list rebuild's and the engine build's own
    repaints running too; and at 4K the build's own paint asks for no bad buffer.
  * P3 on its own (the wrappers reverted): the native-window picker of the bug report paints at g = 37 and 40;
    and the control -- the old clamp bytes die on it.

Shared-image tests start from thinker_pick_emu.shared_picker's restore (one boot per worker, no state carried
over); the three tests that revert code boot their own image, since code patches must precede the first run.
"""
from __future__ import annotations

import pathlib
import sys

import numpy as np
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

pytest.importorskip("unicorn", reason="unicorn absent")

import image_emu as IE  # noqa: E402
import thinker_overlap as TO  # noqa: E402
import thinker_pick_emu as T  # noqa: E402
from thinker_pick_emu import canvases, check_paint, check_resizes, diff, expected  # noqa: E402

PAINT_G = (17, 22, 25, 37, 40)
OLD_CLAMP = bytes.fromhex("8B 81 80 00 00 00 48 2B C3 39 46 08 7E 03 89 46 08 8B 81 84 00 00 00 85 C0 7D 02 F7 D8 48 2B"
                          " C3 39 46 0C 7E 03 89 46 0C C3")


@pytest.fixture(scope="session")
def dll(need_local) -> str:
    return str(need_local(TO.pinned_thinker_dll(), "the pinned Thinker release (refs/thinker-release, or SMACX_THINKER_DLL)"))


@pytest.fixture(scope="session")
def s2v(patches_path) -> dict:
    import apply_patches as ap
    _sites, _groups, caves, symbols = ap.load_patches(patches_path)
    return ap.build_symbol_table(symbols, caves)


@pytest.fixture(scope="module", autouse=True)
def _free_the_shared_image():
    yield
    T.release()


@pytest.fixture
def picker(baked_exe, dll) -> T.TPicker:
    """The worker's shared image, restored to its post-boot state."""
    return T.shared_picker(baked_exe, dll)


def same_pixels(a: dict, b: dict) -> list:
    assert sorted(a) == sorted(b) and len(a) == 18
    return [f"canvas {w:#x} differs" for w in a if a[w].shape != b[w].shape or not np.array_equal(a[w], b[w])]


@pytest.mark.parametrize("g", PAINT_G)
def test_first_paint_is_clean_and_both_builds_are_the_same_pixels(picker, s2v, g):
    p = picker
    want = expected(g)
    t = p.build_thinker(g)
    bad = [f"thinker {d}" for d in diff(want, t)]
    bad += [f"thinker paint: {x}" for x in check_paint(p, want, s2v, g)]
    shot = canvases(p, t)
    assert all(len(np.unique(c)) > 1 for c in shot.values()), "a canvas was never painted"

    s = p.build_engine(g)
    bad += [f"engine {d}" for d in diff(want, s)]
    bad += [f"engine paint: {x}" for x in check_paint(p, want, s2v, g)]
    bad += [f"{x} between the two builds" for x in same_pixels(shot, canvases(p, s))]
    assert not bad, f"g={g}:\n  " + "\n  ".join(bad)


def test_a_build_that_paints_by_itself_is_the_same_picker(picker, baked_exe, dll, s2v):
    """The gate OPEN: FactionPickWin_redraw runs when the build calls it, as in the game."""
    p = picker
    want = expected(22)
    gated = p.build_thinker(22)
    assert check_paint(p, want, s2v, 22) == []
    gated_px = canvases(p, gated)

    assert T.shared_picker(baked_exe, dll) is p
    p.e.w32(p.gate_cell, 1)
    own = p.build_thinker(22)
    assert own == gated, "the build passes the same arguments whether or not it paints"
    dims = want["window"][2:]
    assert check_resizes(p.resizes, dims, s2v, 22) == [], "the build's own first paint"
    assert check_paint(p, want, s2v, 22) == []
    assert same_pixels(gated_px, canvases(p, own)) == []
    # ... and so do Thinker's list rebuild and the engine's build: their own repaints, gate still open
    p.e.w32(p.gate_cell, 1)
    p.resizes = []
    assert diff(want, p.click(0x102), ("list_rect", "list_window", "attach", "pitch", "gap")) == []
    assert p.resizes and check_resizes(p.resizes, dims, s2v, 22) == [], "the rebuild's repaint"
    p.resizes = []
    assert diff(want, p.build_engine(22)) == []
    assert p.resizes and check_resizes(p.resizes, dims, s2v, 22) == [], "the engine build's own first paint"

    # 4K, the build that died: its own first paint, inside the build, asks for no buffer it cannot have
    assert T.shared_picker(baked_exe, dll) is p
    p.e.w32(p.gate_cell, 1)
    assert diff(expected(40), p.build_thinker(40)) == []
    assert check_resizes(p.resizes, expected(40)["window"][2:], s2v, 40) == []


def _wrappers_off(s2v) -> list:
    """The five entry sites as they were before the wrappers (the two chain heads -> their old first link)."""
    return [(0x5D4EF0, b"\x68" + s2v["thunk_basewin_gwinit"].to_bytes(4, "little") + b"\xC3"),
            (0x607210, b"\x68" + s2v["thunk_factionwin_button"].to_bytes(4, "little") + b"\xC3\x90"),
            (0x609470, bytes.fromhex("8B 44 24 04 56 85 C0")),
            (0x60A670, bytes.fromhex("8B 44 24 04 53 55")),
            (0x59D250, bytes.fromhex("55 8B EC 83 EC 08"))]


def _old_clamp(s2v) -> list:
    return [(s2v["thunk_clamp_frame_rect"], OLD_CLAMP)]


def test_frame_clamp_alone_survives_a_native_window(baked_exe, dll, s2v):
    """P3 on its own: with the wrappers OFF Thinker's picker is the half-scaled one of the bug report (native 790 x 300
    window, scaled redraw). The guarded clamp must carry that paint: the frames that do not fit are skipped.
    g = 37 (the first that died) and 40: one boot (this image's code differs from the shared one), restored to its
    post-boot state before each g."""
    p = T.TPicker(str(baked_exe), dll, revert=_wrappers_off(s2v))
    snap = T.Snapshot(p)
    for g in (37, 40):
        assert snap.restore() is p
        t = p.build_thinker(g)
        assert t["window"] == T.NATIVE["window"], "the wrappers are off: the window is native"
        p.repaint()
        assert p.oob == [], g
        assert all(w > 0 and h > 0 and w <= 790 and h <= 300 for _ret, w, h in p.resizes), (g, p.resizes)
        assert p.resizes, "the frames that fit were drawn"


def test_the_old_clamp_dies_on_that_paint(baked_exe, dll, s2v):
    """The control: the same paint with the pre-fix clamp bytes reproduces the 4K crash (a negative frame size,
    divided unsigned, reaches Buffer_resize as ~107 million px a side; the real game shows "Unable to allocate
    draw-buffer", the emulator's heap gives out)."""
    p = T.TPicker(str(baked_exe), dll, revert=_wrappers_off(s2v) + _old_clamp(s2v))
    try:                              # the build's own first paint already dies: the emulator's heap gives out on
        p.build_thinker(40)           # the 4 GB request, where the game shows the fatal box
        p.repaint()
    except AssertionError as exc:
        assert "heap exhausted" in str(exc)
    assert p.resizes[-1][1:] == (107374165, 107374171), p.resizes[-3:]     # ((790 - 832 - ...) * 16) / 40, unsigned


def test_g16_is_the_image_without_the_wrappers(baked_exe, dll, s2v):
    """g <= 16: Thinker's picker on the new bake is pixel-for-pixel its picker on the same bake with the five entry
    sites and the clamp reverted -- the wrappers and the guard are native no-ops."""
    shots = []
    for revert in ((), _wrappers_off(s2v) + _old_clamp(s2v)):
        p = T.TPicker(str(baked_exe), dll, revert=revert)
        t = p.build_thinker(16)
        assert diff(expected(16), t) == []
        assert check_paint(p, expected(16), s2v, 16) == [], "no write outside a canvas, no frame through the caves"
        shots.append((IE.canvas_of(p.e, T.FPW), IE.canvas_of(p.e, T.LIST_WIN), sorted(p.resizes)))
    (a, la, ra), (b, lb, rb) = shots
    assert a.shape == (300, 790) and np.array_equal(a, b) and np.array_equal(la, lb) and ra == rb
