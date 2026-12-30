"""The 9-slice frame renderers' rect clamp: it SKIPS a frame it cannot make drawable (scaling_laws.frame_clamp_rect).

DEFECT (Thinker 5.6.2, 4K): the faction picker's window stayed native 790 x 300 while the redraw's list-ring frame
arrived scaled (left 832 > 790). thunk_clamp_frame_rect clamped only right/bottom, the renderer computed
`(R - L) * 16 / g` UNSIGNED from a negative width, and Buffer_resize died in "Unable to allocate draw-buffer". The
same hole was open to every frame on every target: six cave renderers share the clamp, and ~250 patched draw sites
reach them (the census below pins the six; work\\briefs has the site tree).

  * the law: an accepted rect always gives its renderer a scratch buffer of >= 1 px on both axes and never wider
    than the canvas; a rect whose origin is past the canvas is refused; and the guard changes NO frame that drew
    before it existed -- a rect is skipped only when the old clamp's result could not be allocated;
  * every `call thunk_clamp_frame_rect` in the baked image is one of the six known renderers, and each has the
    exact frame the skip path unwinds (push ebp; mov ebp,esp; sub esp,N; push ebx; push esi; push edi; no stack
    traffic up to the call; the shared epilogue; RET 8) -- a seventh caller, or a caller that pushes first, fails;
  * the baked clamp, run from each renderer's own entry at EVERY g from 17 to G_MAX: clamps exactly as the law, or
    leaves through the renderer's epilogue with the caller's registers and stack intact and the tail's one-shots
    consumed. (Until 2026-12-20 this ran at seven g only -- 17, 18, 22, 25, 32, 37, 40 -- while the deltas and the
    requests above were already read at every g: a renderer whose clamp call misbehaved at one g between them
    would have passed. 6 renderers x 24 g x 310 rects: ~5.5 s serial more than the seven g were.)

THE GUARD'S TWO ASSUMPTIONS, pinned on the baked bytes (no table of deltas lives in this file):
  * "origin past the canvas => the old clamp could not draw it either" needs each renderer's delta to stay
    <= scaling_laws.frame_clamp_delta_max(g). The delta is READ here: EBX when the renderer's own bytes reach
    `call thunk_clamp_frame_rect`, at every g.
  * the thunk_frame_intK branch tests `span >= 1`; that is the law only while K <= FRAME_INTK_K_MAX (2). K is
    MEASURED here from the sizes thunk_frame_intK asks Buffer_resize for, and g <= G_MAX from thunk_ensure_scale.
  * and every renderer's Buffer_resize request, with the clamp stubbed out, is frame_small_size -- the arithmetic
    the guard has to agree with -- for spans from negative to 47 px at every g.
The reviewer's grid (clampgrid.py in the review scratch) is the law-level statement: with a delta inside
the bound a rect is skipped if and only if the old clamp's result could not be allocated; one past the bound it
is not.
"""
from __future__ import annotations

import pathlib
import random
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from scaling_laws import (  # noqa: E402
    FRAME_INTK_K_MAX, G_MAX, frame_clamp_delta_max, frame_clamp_rect, frame_small_size,
)

pytest.importorskip("unicorn", reason="unicorn absent -- asm parity unverified")
pytest.importorskip("keystone", reason="keystone absent")
capstone = pytest.importorskip("capstone")

import assemble_thinker_picker as ASM  # noqa: E402
from flat_emu import SCRATCH, SENT, Flat  # noqa: E402

G = 0x668740
G_FC_EXACT, G_FD_BILINEAR = 0xA0E554, 0xA0E940
GS = tuple(range(17, G_MAX + 1))      # every scaled g: the clamp is one piece of code, but each renderer's delta is not
CANVASES = ((790, 300), (1975, 750), (100, 40), (1, 1), (0, 0))
#: the six renderers that call the clamp (the census). The delta each passes is NOT written here: `deltas` reads it
#: out of the baked bytes.
RENDERERS = ("thunk_box_thick", "thunk_box_thick_flat", "thunk_box_thick_hollow", "thunk_box_thick_hollow_flat",
             "thunk_frame_intK", "thunk_hollow_keyint")
INT_K = "thunk_frame_intK"            # the one the guard treats differently, by the return address of its clamp call
BUFFER_RESIZE = 0x5D79C0
DEST, RECT, DEFN, FRAMEBUF = SCRATCH + 0x1000, SCRATCH + 0x2000, SCRATCH + 0x3000, SCRATCH + 0x4000
#: the reviewer's grid: canvases, and per axis every pair of edges around 0 and around the far edge
GRID_CANVASES = ((790, 300), (1975, 750), (100, 40), (3840, 2160), (2, 2), (1, 1), (0, 0))
M32 = 0xFFFFFFFF


def _rects(w, h, rng):
    out = [
        (10, 10, w - 20, h - 20), (0, 0, w, h), (0, 0, w + 500, h + 500), (5, 5, w - 1, h - 1),
        (w - 1, 5, w + 50, h - 5), (w, 5, w + 50, h - 5), (w + 42, 5, w + 400, h - 5),          # left at / past the edge
        (5, h - 1, w - 5, h + 50), (5, h, w - 5, h + 50), (5, h + 27, w - 5, h + 300),          # top at / past the edge
        (832, 327, 1957, 667),                                                                  # the picker's ring at g=40
        (40, 40, 40, 80), (40, 40, 41, 80), (40, 40, 42, 80), (40, 40, 43, 80), (40, 40, 39, 80),   # 0..3 px, inverted
        (40, 40, 80, 40), (40, 40, 80, 41), (40, 40, 80, 42), (40, 40, 80, 37),
        (-30, -20, 60, 50), (-5, 10, w + 9, h + 9),
    ]
    out += [tuple(rng.randint(-40, m + 80) for m in (w, h, w, h)) for _ in range(40)]
    return out


# ---------------------------------------------------------------- the law
def _old_clamp(rect, w, h, delta):
    """The clamp as it shipped before the guard: right / bottom only."""
    l, t, r, b = rect
    return (l, t, min(r, w - 1 - delta), min(b, h - 1 - delta))


@pytest.mark.parametrize("g", range(17, G_MAX + 1))
def test_scaling_law_an_accepted_frame_always_has_a_drawable_small_buffer(g):
    rng = random.Random(g)
    for w, h in CANVASES:
        for delta, int_k in ((0, False), ((g - 16) >> 3, False), (0, True)):
            for rect in _rects(w, h, rng):
                got = frame_clamp_rect(rect, w, h, delta, g, int_k)
                l, t, r, b = old = _old_clamp(rect, w, h, delta)
                sizes = [frame_small_size(hi - lo, delta, g, int_k) for lo, hi in ((l, r), (t, b))]
                if rect[0] >= w or rect[1] >= h:
                    assert got is None, "origin past the canvas"
                    assert min(sizes) < 1, "... which the old clamp could never draw either"
                # the guard changes no frame that drew: skipped <=> the old clamp's rect has no scratch buffer
                assert (got is None) == (min(sizes) < 1)
                if got is None:
                    continue
                assert got == old
                for (lo, hi), small, span in zip(((l, r), (t, b)), sizes, (w, h)):
                    assert small >= 1
                    if lo >= 0:
                        assert small <= span, "never wider than the canvas"


@pytest.mark.parametrize("g", range(17, G_MAX + 1))
def test_scaling_law_small_size_is_the_renderers_arithmetic(g):
    """frame_small_size against the two x86 formulas, written out (unsigned 32-bit), and the fact the guard's
    intK branch relies on: at g <= G_MAX its K is 1 or 2, so (span + K/2) / K >= 1 exactly when span >= 1."""
    k = (g + 7) >> 4
    assert k in (1, 2)
    for delta in (0, (g - 16) >> 3):
        for span in range(-300, 600):
            nn = (((span + 2 * delta) << 4) & 0xFFFFFFFF) // g
            want = frame_small_size(span, delta, g)
            assert want == (nn if span + 2 * delta > 0 else 0) and (want >= 1) == ((span + 2 * delta) * 16 >= g)
    for span in range(-300, 600):
        ik = ((span + k // 2) & 0xFFFFFFFF) // k
        want = frame_small_size(span, 0, g, int_k=True)
        assert want == (ik if span > 0 else 0) and (want >= 1) == (span >= 1)


def test_scaling_law_the_reported_crash_is_a_skip():
    """4K under Thinker 5.6.2: the list ring (832, 327, 1957, 667) into the native 790 x 300 canvas."""
    for g in (37, 38, 39, 40):
        ring = tuple(v * g >> 4 for v in (333, 131, 783, 267))
        assert ring[0] >= 790 or ring[1] >= 300
        assert frame_clamp_rect(ring, 790, 300, 0, g) is None
    assert frame_clamp_rect((832, 327, 1957, 667), 1975, 750, 0, 40) == (832, 327, 1957, 667)   # the scaled window


def _x86_allocatable(rect, w, h, delta, g, int_k) -> bool:
    """NOT the law: the old clamp, then the renderer's own unsigned 32-bit arithmetic. True when the result is a
    size Buffer_resize could be given (1 .. 65536 a side)."""
    l, t, r, b = _old_clamp(rect, w, h, delta)
    k = (g + 7) >> 4
    sizes = [(((hi - lo + (k >> 1)) & M32) // k) if int_k else ((((hi - lo + 2 * delta) << 4) & M32) // g)
             for lo, hi in ((l, r), (t, b))]
    return all(1 <= s <= 1 << 16 for s in sizes)


def _grid(w, h):
    xs = sorted({-50, -3, -1, 0, 1, 2, 3, w - 5, w - 4, w - 3, w - 2, w - 1, w, w + 1, w + 2, w + 50})
    ys = sorted({-50, -3, -1, 0, 1, 2, 3, h - 5, h - 4, h - 3, h - 2, h - 1, h, h + 1, h + 2, h + 50})
    for a in xs:
        for b in xs:
            yield (a, 10, b, h + 5) if h >= 20 else (a, 0, b, h + 5)
    for a in ys:
        for b in ys:
            yield (10, a, w + 5, b) if w >= 20 else (0, a, w + 5, b)


@pytest.mark.parametrize("g", range(17, G_MAX + 1))
def test_scaling_law_guard_skips_exactly_what_the_old_clamp_could_not_allocate(g):
    """The reviewer's grid. For every delta a renderer really passes -- 0, (g - 16) >> 3 -- and up to the bound
    frame_clamp_delta_max(g): skipped if and only if the old clamp's result could not be allocated, and a rect that
    is not skipped is the old clamp's rect. ONE past the bound the equivalence is gone: that is the assumption."""
    top = frame_clamp_delta_max(g)
    assert (top - 1) * 16 < g <= top * 16
    assert (g - 16) >> 3 <= top, "thunk_box_thick's delta is inside the bound at this g"
    n = 0
    for w, h in GRID_CANVASES:
        for int_k, ds in ((False, sorted({0, (g - 16) >> 3, *range(top + 1)})), (True, (0,))):
            for delta in ds:
                for rect in _grid(w, h):
                    n += 1
                    got = frame_clamp_rect(rect, w, h, delta, g, int_k)
                    assert (got is None) == (not _x86_allocatable(rect, w, h, delta, g, int_k)), (w, h, delta, int_k, rect)
                    assert got is None or got == _old_clamp(rect, w, h, delta)
    assert n > 7000
    # past the bound: a frame whose origin is on the canvas edge, which the old clamp could allocate 1 px for
    w, h, delta = 790, 300, top + 1
    rect = (w, 10, w + 50, h + 5)
    assert _x86_allocatable(rect, w, h, delta, g, False) and frame_clamp_rect(rect, w, h, delta, g) is None


def test_scaling_law_intk_shortcut_holds_only_up_to_k_max():
    """The guard's thunk_frame_intK branch is `span >= 1`. As the law that is true for K <= FRAME_INTK_K_MAX only."""
    for k in range(1, 6):
        same = all((((span + k // 2) // k) >= 1) == (span >= 1) for span in range(0, 40))
        assert same == (k <= FRAME_INTK_K_MAX), k
    assert max((g + 7) >> 4 for g in range(17, G_MAX + 1)) == FRAME_INTK_K_MAX
    assert (G_MAX + 1 + 7) >> 4 == FRAME_INTK_K_MAX + 1, "the first g past thunk_ensure_scale's clamp is the first K = 3"


# ---------------------------------------------------------------- the baked renderers
@pytest.fixture(scope="module")
def flat(baked_exe) -> Flat:
    return Flat(baked_exe)


@pytest.fixture(scope="module")
def s2v(patches_path) -> dict:
    import apply_patches as ap
    _sites, _groups, caves, symbols = ap.load_patches(patches_path)
    return ap.build_symbol_table(symbols, caves)


@pytest.fixture(scope="module")
def callers(flat, patches_path) -> dict:
    """renderer name -> (entry VA, VA of its `call thunk_clamp_frame_rect`)."""
    import apply_patches as ap
    _sites, _groups, caves, symbols = ap.load_patches(patches_path)
    s2v = ap.build_symbol_table(symbols, caves)
    code = sorted((va, n) for n, va in s2v.items() if n in {ct["id"] for c in caves for ct in c.get("contents", [])})
    out = {}
    for site in flat.calls_to(s2v["thunk_clamp_frame_rect"]):
        va, name = max((v, n) for v, n in code if v <= site)
        assert name not in out, f"{name} calls the clamp twice"
        out[name] = (va, site)
    out["_guard"] = (s2v["thunk_clamp_frame_guard"], s2v["thunk_clamp_frame_rect"])
    return out


def test_scaling_clamp_callers_are_the_six_known_renderers(flat, callers):
    assert sorted(set(callers) - {"_guard"}) == sorted(RENDERERS), (
        "a renderer was added to / removed from thunk_clamp_frame_rect: its frame must match the skip path's unwind")
    guard, tramp = callers["_guard"]
    assert bytes(flat.mu.mem_read(tramp, 6)) == b"\x68" + guard.to_bytes(4, "little") + b"\xC3"
    # the guard knows thunk_frame_intK by the return address of its clamp call: that literal is the baked call
    intk_ret = (callers[INT_K][1] + 5).to_bytes(4, "little")
    body = bytes(flat.mu.mem_read(guard, 0xA0))
    assert body.count(b"\x81\x3C\x24" + intk_ret) == 1, "cmp dword [esp], <thunk_frame_intK's return address>"
    assert callers[INT_K][1] - callers[INT_K][0] == ASM.INTK_CLAMP_CALL
    assert flat.calls_to(guard) == [], "the guard is reached only through the trampoline (its unwind assumes a CALL)"


@pytest.mark.parametrize("name", RENDERERS)
def test_scaling_clamp_caller_frame_is_what_the_skip_path_unwinds(flat, callers, name):
    entry, site = callers[name]
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    ins = list(md.disasm(bytes(flat.mu.mem_read(entry, site + 5 - entry)), entry))
    text = [f"{i.mnemonic} {i.op_str}".strip() for i in ins]
    # g <= 16 -> the native Buffer_box_sprite, tail-jumped: the clamp only ever runs at g > 16
    assert text[:4] == ["cmp dword ptr [0x668740], 0x10", "jg 0x%x" % ins[4].address, "push 0x5e2dd3", "ret"], text[:4]
    frame = text[4:10]
    assert frame[:2] == ["push ebp", "mov ebp, esp"] and frame[2].startswith("sub esp, 0x")
    assert frame[3:] == ["push ebx", "push esi", "push edi"], frame
    for t in text[10:-1]:
        assert t.split()[0] in ("mov", "xor", "sub", "shr", "nop", "lea", "add", "sar"), f"{name}: `{t}` before the clamp"
        assert not t.split(",")[0].endswith(("esp", "ebp")), f"{name}: `{t}` moves the frame"
    assert text[-1].startswith("call")
    assert "mov esi, dword ptr [ebp + 8]" in text, "esi = the rect argument"
    # ... and the epilogue the skip path replicates
    tail = bytes(flat.mu.mem_read(entry, 0x200))
    assert any(tail.find(e) > 0 for e in (bytes.fromhex("5F 5E 5B 8B E5 5D C2 08 00"),
                                          bytes.fromhex("5F 5E 5B 89 EC 5D C2 08 00")))


def _arm(flat, g, rect, canvas):
    flat.w32(G, g)
    flat.w32(DEST + 0x80, canvas[0])
    flat.w32(DEST + 0x84, -canvas[1])                 # Buffer height is stored negative (top-down)
    for i, v in enumerate(rect):
        flat.w32(RECT + 4 * i, v)


@pytest.fixture(scope="module")
def deltas(flat, callers) -> dict:
    """renderer -> {g: delta}, READ from the baked bytes: EBX at the moment the renderer's own code reaches its
    `call thunk_clamp_frame_rect`, for every g. (Nothing but g may feed it: two unlike rects / canvases agree.)"""
    out = {}
    for name in RENDERERS:
        entry, site = callers[name]
        out[name] = {}
        for g in range(17, G_MAX + 1):
            seen = set()
            for rect, canvas, ebx in (((10, 10, 300, 200), (790, 300), 0xB1B1B1B1), ((-7, 900, 5, 2), (1, 1), 0x7FFFFFF0)):
                _arm(flat, g, rect, canvas)
                assert flat.run(entry, (site,), stack=[SENT, RECT, DEFN, 0x77777777], ecx=DEST, ebx=ebx) == site
                seen.add(flat.reg("ebx"))
            assert len(seen) == 1, f"{name} at g={g}: the delta depends on something other than g: {seen}"
            out[name][g] = seen.pop()
    return out


def _requests(flat, callers, s2v, name, g, spans) -> dict:
    """span -> the (w, h) the renderer's own bytes ask Buffer_resize for, UNSIGNED, with the clamp call stubbed to
    a plain return (so this is the renderer's arithmetic alone, guard or no guard). The rect is (100, 100,
    100 + span, 100 + span + 3) in a canvas far larger: the h of span s is the size for span s + 3."""
    entry, _site = callers[name]
    stops = {s2v["thunk_clamp_frame_rect"]: lambda f: f.ret(),
             s2v["thunk_ensure_frame_buf"]: lambda f: f.ret(eax=FRAMEBUF),
             BUFFER_RESIZE: None}
    out = {}
    for span in spans:
        _arm(flat, g, (100, 100, 100 + span, 103 + span), (30000, 30000))
        assert flat.run(entry, stops, stack=[SENT, RECT, DEFN, 0x77777777], ecx=DEST) == BUFFER_RESIZE
        esp = flat.reg("esp")
        assert flat.reg("ecx") == FRAMEBUF, "Buffer_resize on the frame scratch buffer"
        out[span] = (flat.r32(esp + 4), flat.r32(esp + 8))
    return out


@pytest.mark.parametrize("name", RENDERERS)
def test_scaling_guard_assumptions_hold_in_the_baked_renderer(flat, callers, s2v, deltas, name):
    """What the guard takes for granted about this renderer, derived from the renderer's baked bytes at every g:
    its delta is inside frame_clamp_delta_max (and is one of the two values the law grid sweeps); the size it asks
    Buffer_resize for is frame_small_size; and for thunk_frame_intK, K <= FRAME_INTK_K_MAX with a request of
    >= 1 px exactly when span >= 1 -- the comparison the guard's intK branch makes."""
    int_k = name == INT_K
    spans = range(-8, 48)
    for g in range(17, G_MAX + 1):
        delta = deltas[name][g]
        assert delta <= frame_clamp_delta_max(g), (
            f"{name} passes delta {delta} at g={g}: past the bound, the guard would skip frames that drew")
        assert delta in (0, (g - 16) >> 3), f"{name}: delta {delta} at g={g} is not one the law grid sweeps"
        assert not (int_k and delta), "thunk_frame_intK's branch of the guard ignores ebx: its delta must be 0"
        req = _requests(flat, callers, s2v, name, g, spans)
        for span in spans:
            for got, sp in zip(req[span], (span, span + 3)):
                want = frame_small_size(sp, delta, g, int_k)
                assert (got == want) if want >= 1 else (got == 0 or got > 1 << 16), (
                    f"{name} g={g} span {sp}: Buffer_resize side {got}, frame_small_size {want}")
        if int_k:
            k = sum(1 for span in spans if req[span][0] == 10)      # how many spans share one small size: K
            assert k == (g + 7) >> 4 and k <= FRAME_INTK_K_MAX, f"K = {k} at g={g}"
            assert all((1 <= req[span][0] <= 1 << 16) == (span >= 1) for span in spans), "the guard's `span >= 1`"


def test_scaling_g_is_clamped_to_the_bound_the_guard_assumes(flat, s2v):
    """Both assumptions are stated for g <= G_MAX = 40. thunk_ensure_scale's own bytes never store more, on any
    screen (test_scaling_popup_g_parity.py is its full parity test)."""
    assert G_MAX == 40 and s2v["g_popup_scale_num"] == G
    for w, h in ((1024, 768), (3840, 2160), (5120, 2880), (7680, 4320), (32768, 32768), (1_000_000, 1_000_000)):
        flat.w32(s2v["ScreenWidth"], w)
        flat.w32(s2v["ScreenHeight"], h)
        flat.mu.mem_write(G, bytes(8))                 # g == 0: computed once
        assert flat.run(s2v["thunk_ensure_scale"], (SENT,), stack=[SENT]) == SENT
        got = flat.s32(G)
        assert 16 <= got <= G_MAX and (got == G_MAX or w < 2560), (w, h, got)


def test_scaling_the_baked_clamp_is_run_at_every_scaled_g():
    """The sweep of the test below is all six renderers at every g a screen can have above native -- no g picked."""
    assert GS == tuple(range(17, 41)) and G_MAX == 40 and len(RENDERERS) == 6 and len(set(RENDERERS)) == 6


@pytest.mark.parametrize("name", RENDERERS)
@pytest.mark.parametrize("g", GS)
def test_scaling_clamp_runs_as_the_law_from_every_renderer(flat, callers, deltas, name, g):
    entry, site = callers[name]
    delta, int_k = deltas[name][g], name == INT_K
    rng = random.Random(g * 131 + len(name))
    marks = dict(ebx=0xB1B1B1B1, esi=0x51515151, edi=0xD1D1D1D1, ebp=0xE1E1E1E1)
    flat.w32(G, g)
    n_skip = 0
    for w, h in CANVASES:
        flat.w32(DEST + 0x80, w)
        flat.w32(DEST + 0x84, -h)                     # Buffer height is stored negative (top-down)
        for rect in _rects(w, h, rng):
            for i, v in enumerate(rect):
                flat.w32(RECT + 4 * i, v)
            flat.w32(G_FC_EXACT, 1)
            flat.w32(G_FD_BILINEAR, 1)
            stop = flat.run(entry, (site + 5, SENT), stack=[SENT, RECT, DEFN, 0x77777777], ecx=DEST, **marks)
            want = frame_clamp_rect(rect, w, h, delta, g, int_k)
            got = tuple(flat.s32(RECT + 4 * i) for i in range(4))
            if want is None:
                n_skip += 1
                assert stop == SENT, f"{rect} in {w}x{h}: the frame must be skipped"
                assert flat.reg("esp") == flat.sp0 + 12 and flat.r32(flat.sp0 + 12) == 0x77777777, "RET 8"
                assert {r: flat.reg(r) for r in marks} == marks
                assert (flat.r32(G_FC_EXACT), flat.r32(G_FD_BILINEAR)) == (0, 0), "the tail's one-shots are consumed"
            else:
                assert stop == site + 5, f"{rect} in {w}x{h}: a drawable frame was skipped"
                assert got == want
                assert (flat.reg("esi"), flat.reg("ebx"), flat.reg("ecx"), flat.reg("edi")) == (
                    RECT, delta, DEST, marks["edi"])
                assert (flat.r32(G_FC_EXACT), flat.r32(G_FD_BILINEAR)) == (1, 1)
    assert n_skip > 20
