"""The HUD console's box frames, MENU / COMMLINK plates and unit-row arrows painted on the real image (image_emu.py):
MainWin_build, MainWin_tile_panels (its wrapped call site 0x45BC73), the box-9 painter, then every other box frame
through its own engine call instruction (`call Buffer_box_sprite` at site - 5, the args the engine pushes: the rect,
the stroke set), then the MENU / COMMLINK / arrow-8 / arrow-10 FlatButtons' own content draw composited onto the strip
at their windows (key 9 transparent, as the screen composite does).  Shared by test_scaling_hud_box_frames.py and the
maintainer's evidence sheets for the fix (private, not in this repo).

ONE boot per paint (~3-4 s at 64g x 48g): the strip, its seeds and the buttons' windows are built for the boot's screen,
so every g needs its own boot.  Pristine image: every thunk absent, the vanilla draws.
"""
from __future__ import annotations

import numpy as np

import image_emu as IE
import scaling_laws as SL
from unicorn.x86_const import UC_X86_REG_ECX, UC_X86_REG_EIP, UC_X86_REG_ESP

MAINWIN = 0x7AE820
CANVAS = MAINWIN + 0x444                         # the strip canvas (0x7AEC64)
BOX_SPRITE = 0x5E2DD3
TILE_SITE = 0x45BC73                             # MainWin's call of MainWin_tile_panels (arg 1)
BOX9_PAINTER = 0x45BE80
CONTENT_DRAW = 0x607E50                          # FlatButton_content_draw
KEY = 9
SLOT_BLACK = 65                                  # the slot's black in the strip canvas (the game shows 65 and 9 alike)
#: the HUD box-frame call sites drawn here (box 9's two come from its painter): site -> (frame, stroke set)
OUTER, INNER, UNION = 0x78D870, 0x78D7F8, 0x78D5A0
SITE_SET = {0x4B4D73: OUTER, 0x4B4DAB: INNER, 0x4B6A0E: OUTER, 0x4B6A46: INNER, 0x45BD88: UNION, 0x45BD99: INNER,
            0x45BDAA: INNER, 0x4B80CE: OUTER, 0x4B8106: INNER}
ARROW_OBJECTS = {"arrow8": (0x7B5080, 0xAAC), "arrow10": (0x7B6718, 0xACC)}


def _t_hud_backdrop() -> int:
    from pathlib import Path
    import apply_patches as ap
    _s, _g, caves, symbols = ap.load_patches(Path(ap.DEFAULT_PATCHES))
    return ap.build_symbol_table(symbols, caves)["t_hud_backdrop"]


def _emu():
    for k, n in (("LoadLibraryA", 1), ("GetProcAddress", 2), ("FreeLibrary", 1)):
        IE.NARGS.setdefault(k, n)        # thunk_ed_immfix probes a DLL in MainWin_build; served as "absent" (0)
    return IE


def res(g: int):
    return 64 * g, 48 * g                        # g_popup_scale_num = floor(16 * min(W/1024, H/768)) = g


def engine_rect(frame: str, g: int):
    """The rect the engine pushes for a frame (its seed-scaled drift is the thunk's to discard): the floor image."""
    return tuple(SL.popup_scale_floor(v, g) if g > SL.NATIVE_G else v for v in SL.HUD_BOX_NAT[frame])


def draw_rest(e, hf: list, box9: dict, hud_after_box9) -> dict:
    """On a boot that has run MainWin_build, MainWin_tile_panels and the box-9 painter (hud_after_box9: the strip canvas
    then; it is written back first, so stages run after it on the same boot do not matter): every other box frame through
    its own engine call instruction, then the MENU / COMMLINK / arrow content draws composited onto a copy of the strip.
    hf: the list an observer on thunk_box_thick_hollow_flat (0xA0C140) appends each call's rect to (observers must be in
    place before any code runs).  box9: {site: rect} the box-9 painter's hollow_flat calls got.
    -> dict: hud (the strip with every frame, the plates and the arrows), pre (it before the buttons), frames ({site:
    the rect its hollow_flat call got}, g > 16), seeds ({kind: MainWin seed rect}), windows ({name: (l, t, r, b)} of the
    plates / arrows), buttons ({name: the button's own canvas}), g."""
    E = IE
    bits = e.r32(MAINWIN + 0x498)
    w = e.s32(CANVAS + 0x38)
    st = (w + 3) & ~3
    h0 = hud_after_box9.shape[0]
    buf = np.frombuffer(bytes(e.uc.mem_read(bits, st * h0)), np.uint8).reshape(h0, st).copy()
    buf[:, :w] = hud_after_box9
    e.uc.mem_write(bits, buf.tobytes())
    frames = dict(box9)
    rect_mem = e.alloc(0x40)
    uc = e.uc
    for site, params in SITE_SET.items():
        call = site - 5
        assert bytes(uc.mem_read(call, 1)) == b"\xE8" and call + 5 + e.s32(call + 1) == BOX_SPRITE, hex(site)
        frame = SL.HUD_BOX_SITE_ROW[site]
        g = e.s32(0x668740)
        for k, v in enumerate(engine_rect(frame, g)):
            e.w32(rect_mem + 4 * k, v & 0xFFFFFFFF)
        esp = E.STACK + E.STACK_SZ - 0x2000
        e.w32(esp, rect_mem)
        e.w32(esp + 4, params)
        uc.reg_write(UC_X86_REG_ESP, esp)
        uc.reg_write(UC_X86_REG_ECX, CANVAS)
        n0 = len(hf)
        uc.emu_start(call, site, count=50_000_000)
        assert uc.reg_read(UC_X86_REG_EIP) == site and uc.reg_read(UC_X86_REG_ESP) == esp + 8, hex(site)
        if len(hf) > n0:
            frames[site] = hf[n0]
    hud = IE.canvas_of(e, MAINWIN).copy()
    pre = hud.copy()                             # the frames, before the buttons composite
    windows, buttons = {}, {}
    objs = {n: (SL.HUD_PLATE_OBJECTS[n], SL.HUD_PLATE_FIELDS[n]) for n in SL.HUD_PLATE_NAMES}
    objs.update(ARROW_OBJECTS)
    for name, (obj, field) in objs.items():
        l, t, r, b = (e.s32(MAINWIN + field + 4 * k) for k in range(4))
        windows[name] = (l, t, r, b)
        e.w32(obj + 0xAB8, 0)                    # draw state 0 (idle)
        e.call(CONTENT_DRAW, ecx=obj, count=50_000_000)
        assert e.reg(UC_X86_REG_EIP) == E.SENT
        can = IE.canvas_of(e, obj)
        buttons[name] = can
        hh, ww = can.shape
        sub = hud[t:t + hh, l:l + ww]
        m = can[:sub.shape[0], :sub.shape[1]] != KEY
        sub[m] = can[:sub.shape[0], :sub.shape[1]][m]
    seeds = {k: tuple(e.s32(MAINWIN + f + 4 * i) for i in range(4)) for k, f in SL.HUD_PANEL_FIELDS.items()}
    return {"hud": hud, "pre": pre, "frames": frames, "seeds": seeds, "windows": windows, "buttons": buttons,
            "clips": text_clips(e), "g": e.s32(0x668740)}


TEXT_CLIP_RETS = {0x4B4DF7: "box3", 0x4B6A74: "box4"}    # Buffer_set_clip's returns in the two painters


def text_clips(e) -> dict:
    """{box: the clip (half-open) the REAL painter sets for box 3's unit text / box 4's tile text}: StatusWin_draw_active
    (veh 0) and StatusWin_draw_status run on the strip after everything else (their drawing is not read).  Their game
    state is stubbed only as far as they need to reach the clip: the divisor 0x949738 the unit's move text divides by,
    a zeroed map for the unit's tile.  The painters' later text fails in the emulation (no rules / no glyph
    rasterizer), so a fault after the clip is expected and ignored."""
    clips = {}

    def on_clip(e):
        ret = e.r32(e.reg(UC_X86_REG_ESP))
        if ret in TEXT_CLIP_RETS:
            r = e.r32(e.reg(UC_X86_REG_ESP) + 4)
            clips.setdefault(TEXT_CLIP_RETS[ret], tuple(e.s32(r + 4 * k) for k in range(4)))
    e.observe(0x5D8000, on_clip)
    e.uc.ctl_remove_cache(0x5D8000, 0x5D9000)             # Buffer_set_clip ran before: drop its translation for the hook
    if not e.r32(0x949738):
        e.w32(0x949738, 3)
    if not e.r32(0x94A30C):
        e.w32(0x94A30C, e.alloc(0x20000))
    for fn, args in ((0x4B4CF0, (0, 0xFFFFFFFF, 0)), (0x4B6570, (0xFFFFFFFF, 0xFFFFFFFF, 0, 0, 0))):
        try:
            e.call(fn, ecx=0x8C5568, args=args, count=50_000_000)
        except RuntimeError:
            pass
    return clips


def paint(exe, g: int) -> dict:
    """A standalone boot for tooling (the evidence sheets): MainWin_build, tile_panels, the box-9 painter, draw_rest.
    The TESTS do not call this -- test_scaling_hud_seed_mirror._paint runs draw_rest on its own boot per g (one
    MainWin_build per g across both modules)."""
    E = _emu()
    e = E.boot(str(exe), *res(g))
    E.Files(e)
    hf = []
    if g > SL.NATIVE_G:
        # the game palette in the backdrop's dest colour table, as t_hud_backdrop's pair_top reads it (the emulator's
        # placeholder table inverts the regenerated dither's phase): test_scaling_hud_seed_mirror._game_colour_table
        from test_scaling_hud_seed_mirror import BUFFER_COLOUR_TABLE, CONSOLE_PCX_INDEX_OFFSET, _game_colour_table

        def on_backdrop(e):
            dst = e.r32(e.reg(UC_X86_REG_ESP) + 4)
            e.uc.mem_write(dst + BUFFER_COLOUR_TABLE + 4 * CONSOLE_PCX_INDEX_OFFSET, _game_colour_table())
        e.observe(_t_hud_backdrop(), on_backdrop)

    def on_hf(e):
        r = e.r32(e.reg(UC_X86_REG_ESP) + 4)
        hf.append(tuple(e.s32(r + 4 * k) for k in range(4)))
    e.observe(0xA0C140, on_hf)                   # thunk_box_thick_hollow_flat (absent in the pristine)
    e.call(0x455610, count=0)                    # load_interface (the console pcx art, the box sprite sets)
    e.call(0x6168F0, ecx=0x9B90D8, args=(0x40000,))
    e.call(0x616A00, count=50_000_000)           # labels_init
    e.call(0x459680, ecx=MAINWIN, count=0)       # MainWin_build
    assert e.reg(UC_X86_REG_EIP) == E.SENT
    e.call(TILE_SITE + 5 + e.s32(TILE_SITE + 1), ecx=MAINWIN, args=(1,), count=0)
    assert e.reg(UC_X86_REG_EIP) == E.SENT
    del hf[:]
    e.call(BOX9_PAINTER, ecx=MAINWIN, count=0)
    assert e.reg(UC_X86_REG_EIP) == E.SENT
    box9 = dict(zip((0x45BF3E, 0x45BF66), hf[:2])) if hf else {}
    return draw_rest(e, hf, box9, IE.canvas_of(e, MAINWIN).copy())


# ---- measurements on a paint -----------------------------------------------------------------------------------------
def stroke_runs(line: np.ndarray, colour: int):
    """[(first, last)] of the runs of `colour` along a 1-D line."""
    out, x, n = [], 0, len(line)
    while x < n:
        if line[x] == colour:
            a = x
            while x < n and line[x] == colour:
                x += 1
            out.append((a, x - 1))
        else:
            x += 1
    return out


def black_margins(hud: np.ndarray, win, key=SLOT_BLACK):
    """The plate's black margins L / R / T / B: the runs of the slot's black out from the window's mid row / column,
    and the band's own extent there (the first / last px that is not the slot's black)."""
    l, t, r, b = win
    my, mx = (t + b) // 2, (l + r) // 2
    row, col = hud[my], hud[:, mx]
    bl = next(x for x in range(l - 1, -1, -1) if row[x] != key)
    br = next(x for x in range(r, len(row)) if row[x] != key)
    bt = next(y for y in range(t - 1, -1, -1) if col[y] != key)
    bb = next(y for y in range(b, len(col)) if col[y] != key)
    first = next(x for x in range(l, r) if row[x] != key)
    last = next(x for x in range(r - 1, l - 1, -1) if row[x] != key)
    top = next(y for y in range(t, b) if col[y] != key)
    bot = next(y for y in range(b - 1, t - 1, -1) if col[y] != key)
    return {"L": first - bl - 1, "R": br - last - 1, "T": top - bt - 1, "B": bb - bot - 1,
            "band": (first, top, last + 1, bot + 1)}


# ---- gold rule -> stroke, on the screen (audit B1 / S2) ---------------------------------------------------------------
GOLD = (15, 139)                                 # the console gold rules' colours (test_scaling_hud_seed_mirror.GOLD)
#: (side, outer frame, axis, direction from the frame, native scan line, vanilla's dark run in native px): the dark run
#: between the outer frame's stroke and the gold rule beyond it (ring texel included -- the eye reads gold -> stroke).
GOLD_SIDES = (
    ("left panel L", "box3o", "x", -1, 150, 4), ("left panel R", "box4o", "x", 1, 150, 4),
    ("left panel T", "box3o", "y", -1, 70, 3), ("box 4 T", "box4o", "y", -1, 190, 3),
    ("left panel B", "box3o", "y", 1, 70, 3),
    ("unit row T", "box6o", "y", -1, 450, 3), ("unit row B", "box6o", "y", 1, 450, 3),
    ("centre T", "box5o", "y", -1, 400, 3), ("centre B", "box5o", "y", 1, 400, 4),
    ("centre L", "box5o", "x", -1, 120, 5), ("centre R", "box5o", "x", 1, 120, 4),
    ("box 9 L", "box9o", "x", -1, 230, 3), ("box 9 R", "box9o", "x", 1, 230, 2), ("box 9 B", "box9o", "y", 1, 950, 3),
)


def frame_rects(g: int) -> dict:
    """The outer frames as drawn, inclusive: the law at g > 16, vanilla's half-open rects less one at g = 16."""
    if g > SL.NATIVE_G:
        return SL.hud_box_rects(g)
    return {n: (l, t, r - 1, b - 1) for n, (l, t, r, b) in SL.HUD_BOX_NAT.items()}


def gold_runs(hud: np.ndarray, rects: dict, g: int) -> dict:
    """{side: px} measured on the strip: from the frame's outer stroke outward along the scan line to the first gold
    pixel, the pixels in between."""
    out = {}
    for side, frame, axis, d, nat, _v in GOLD_SIDES:
        l, t, r, b = rects[frame]
        line = SL.popup_scale_floor(nat, g) if g > SL.NATIVE_G else nat
        if axis == "x":
            vec, start = hud[line, :], (l if d < 0 else r)
        else:
            vec, start = hud[:, line], (t if d < 0 else b)
        x = start + d
        while 0 <= x < len(vec) and vec[x] not in GOLD:
            x += d
        out[side] = abs(x - start) - 1
    return out


def law_gold_runs(g: int) -> dict:
    """{side: px} the same runs by the laws: the frames (frame_rects) against the gold rules' inner edges
    (scaling_laws.hud_rule_bands; vanilla's texel boundaries at g = 16)."""
    r = frame_rects(g)
    if g > SL.NATIVE_G:
        seeds = SL._hud_box_seeds(g)
        cols, rows, _cp, _rp = SL.hud_rule_bands(g, seeds, SL.hud_strip_w(g),
                                                 SL.popup_scale_floor(SL.CONSOLE_STRIP_NATIVE_H, g))
        rr = SL.hud_rule_right_edge(g, seeds)
    else:
        cols = {3: (3, 4), 245: (245, 246), 260: (260, 261), 763: (763, 764), 778: (778, 779)}
        rows = {56: (56, 57), 66: (66, 67), 172: (172, 173), 188: (188, 189), 251: (251, 252), 252: (252, 253)}
        rr = (1019, 1020)
    return {"left panel L": r["box3o"][0] - cols[3][1], "left panel R": cols[245][0] - r["box4o"][2] - 1,
            "left panel T": r["box3o"][1] - rows[56][1], "box 4 T": r["box4o"][1] - rows[56][1],
            "left panel B": rows[251][0] - r["box3o"][3] - 1,
            "unit row T": r["box6o"][1] - rows[188][1], "unit row B": rows[251][0] - r["box6o"][3] - 1,
            "centre T": r["box5o"][1] - rows[66][1], "centre B": rows[172][0] - r["box5o"][3] - 1,
            "centre L": r["box5o"][0] - cols[260][1], "centre R": cols[763][0] - r["box5o"][2] - 1,
            "box 9 L": r["box9o"][0] - cols[778][1], "box 9 R": rr[0] - r["box9o"][2] - 1,
            "box 9 B": rows[252][0] - r["box9o"][3] - 1}     # the right panel's bottom ring is not a rule: row 252


# ---- the strokes themselves, on the pixels (audit item 3) -------------------------------------------------------------
STROKE_COLOUR = {"o": 31, "i": 34}           # outer frames' stroke index, inner frames' (box 5's two panels are inner)


def stroke_problems(img: np.ndarray, g: int) -> list:
    """Every frame's four strokes on the strip (img: before the buttons composite), measured: along each side, off the
    chamfered corners, the K = stroke_width(g) lines at the law's position (frame_rects) are the stroke's colour on
    every pixel of the span and the lines just outside and just inside are not -- one wrong pixel line, a stroke 1 px
    out, thin, thick or with a span missing, is a problem.  -> [(frame, side, what)]."""
    k = SL.stroke_width(g) if g > SL.NATIVE_G else 1
    out = []
    for name, (l, t, r, b) in frame_rects(g).items():
        c = STROKE_COLOUR["o" if name.endswith("o") else "i"]
        xs, ys = slice(l + 2 * k + 2, r - 2 * k - 1), slice(t + 2 * k + 2, b - 2 * k - 1)
        sides = {"L": [img[ys, l + j] for j in range(k)] + [None, img[ys, l - 1], img[ys, l + k]],
                 "R": [img[ys, r - j] for j in range(k)] + [None, img[ys, r + 1], img[ys, r - k]],
                 "T": [img[t + j, xs] for j in range(k)] + [None, img[t - 1, xs], img[t + k, xs]],
                 "B": [img[b - j, xs] for j in range(k)] + [None, img[b + 1, xs], img[b - k, xs]]}
        for side, lines in sides.items():
            body, outside, inside = lines[:k], lines[k + 1], lines[k + 2]
            for j, ln in enumerate(body):
                if not (ln == c).all():
                    out.append((name, side, f"stroke line {j} has {int((ln != c).sum())} px off colour"))
            if (outside == c).any():
                out.append((name, side, f"stroke colour 1 px outside ({int((outside == c).sum())} px)"))
            if (inside == c).any():
                out.append((name, side, f"stroke colour 1 px inside ({int((inside == c).sum())} px)"))
    return out


def corner_reference(k: int) -> np.ndarray:
    """The frame corner (top-left), rows / columns -2 .. 3k from the frame's corner pixel: vanilla's one-px chamfer
    (row 0 from column 2, the (1, 1) step, column 0 from row 2) with every pixel a k x k block -- True = stroke."""
    n = 3 * k + 3
    ref = np.zeros((n, n), bool)
    for y in range(n):
        for x in range(n):
            yy, xx = y - 2, x - 2
            if yy < 0 or xx < 0:
                continue
            ref[y, x] = (yy < k and xx >= 2 * k) or (k <= yy < 2 * k and k <= xx < 2 * k) or (yy >= 2 * k and xx < k)
    return ref


def corner_problems(img: np.ndarray, g: int) -> list:
    """Every frame's four corners on the strip (the spans stroke_problems skips), each turned to top-left: the frame's
    stroke colour exactly on corner_reference(K) over rows / columns -2 .. 3K -- an erased corner, a stray pixel on
    the diagonal, a gap next to the corner or a ghost line 1 or 2 px outside is a problem.  -> [(frame, corner, px)]."""
    k = SL.stroke_width(g) if g > SL.NATIVE_G else 1
    ref = corner_reference(k)
    n = ref.shape[0]
    out = []
    for name, (l, t, r, b) in frame_rects(g).items():
        c = STROKE_COLOUR["o" if name.endswith("o") else "i"]
        for corner, (y0, x0, fy, fx) in {"TL": (t - 2, l - 2, 1, 1), "TR": (t - 2, r + 2, 1, -1),
                                         "BL": (b + 2, l - 2, -1, 1), "BR": (b + 2, r + 2, -1, -1)}.items():
            ys = np.arange(n) * fy + y0
            xs = np.arange(n) * fx + x0
            got = img[np.ix_(ys, xs)] == c
            bad = int((got != ref).sum())
            if bad:
                out.append((name, corner, bad))
    return out
