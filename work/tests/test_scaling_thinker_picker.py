"""The faction picker's wrappers for a build the ENGINE did not make (Thinker 5.6.2): laws, and the baked x86 against them.

`scaling_laws.py :: faction_list_row_pitch / faction_list_row_gap / faction_drop_rect / faction_menu_margins /
faction_menu_font_request` (and popup_scale_floor / faction_picker_origin for the window) are the source of truth.
The x86 (scripts/assemble_thinker_picker.py) is tested AS BAKED: the session's baked exe is mapped flat (flat_emu.py)
and each engine function is entered at its own first byte, so the site, every link of the entry chain and the thunk
run exactly as shipped, and stop where the engine's own body resumes.

  * the laws: the four approved resolutions' values (owner ruling P2), the native literals at g <= 16, pitch ==
    row + gap, the seven rows end inside the scaled list rect;
  * GraphicWin_init: the engine build's own call (return address 0x488BE4) is passed through and clears the latch;
    any other caller of the picker object sets the latch + both flags and gets x/y/w/h = floor(v * g/16); any other
    window is untouched; the frame, ecx and every other argument survive the whole chain;
  * BaseButton_init: the gate matrix (latch x build flag x parent x id) -- one scaler per button, the drop arrows'
    row law, the foreign-parent self-heal, the displaced prologue;
  * Dialog_init_3 / ListBox_attach: argument-identity and object gates, the scratch rect, pitch / gap, the build
    flag's end, the displaced bytes (flags included);
  * Menu_run: exactly ONE font / margin swap on every route (Thinker's direct call, the engine site's
    thunk_faction_submenu with the latch clear AND set), restored after, nothing when gated off;
  * every wrapper leaves by its own exit: the next link of the chain, or the engine's body past the entry site;
  * patches.yaml carries exactly what the assembler generates, and the literal return address t_tpw_menu compares
    against is the baked thunk_faction_submenu's own `call Menu_run`.

The assertions that thinker_pick_mutants.py breaks say what they saw (want / got): test_thinker_picker_mutants.py takes
one instruction out of a wrapper and reads in the message that it is THAT instruction's job which is missing.
"""
from __future__ import annotations

import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import scaling_laws as SL  # noqa: E402
from scaling_laws import (  # noqa: E402
    FACTION_LIST_RECT, NATIVE_G, faction_drop_rect, faction_list_row_gap, faction_list_row_pitch,
    faction_menu_font_request, faction_menu_margins, faction_picker_origin, popup_scale_floor,
)

pytest.importorskip("unicorn", reason="unicorn absent -- asm parity unverified")
pytest.importorskip("keystone", reason="keystone absent -- the assembler cannot be compared")

import assemble_thinker_picker as ASM  # noqa: E402
from flat_emu import SCRATCH, SENT, Flat  # noqa: E402

GS = list(range(NATIVE_G, 41))
PICKWIN, LIST_RECT, LIST_DLG = ASM.PICKWIN, ASM.LIST_RECT, ASM.LIST_DLG
G = 0x668740
G_TPW, G_TPW_MENU = ASM.PCAVE2_VA + ASM.G_TPW_OFF, ASM.PCAVE2_VA + ASM.G_TPW_MENU_OFF
G_BUILD, G_ACTIVE, G_SU16, SCRATCH_RECT = 0xA0D000, 0xA0D2D0, 0xA0D540, 0xA0D010
GW, GW_BODY = 0x5D4EF0, 0x5D4EF6
BTN, BTN_BODY = 0x607210, 0x607217
DLGI, DLGI_BODY = 0x609470, 0x609477
ATT, ATT_BODY = 0x60A670, 0x60A676
MENU, MENU_BODY = 0x59D250, 0x59D256
FIND_FONT = 0x5882F0
G_MENU_FONT, G_MARGIN_V, G_MARGIN_H = 0x9B7B68, 0x696E1C, 0x696E04
SUBMENU = 0xA0D880                  # thunk_faction_submenu
ENGINE_RET = ASM.ENGINE_GWINIT_RET
THINKER_RET = 0x713A9221            # any address outside the engine build (Thinker 5.6.2's own call returns here)
OTHER_RECT = (300, 100, 700, 300)   # a second list rect: the thunks read the FIELD, not a constant


# ---------------------------------------------------------------- the laws
APPROVED = {40: (47, 7, 335), 22: (26, 4, 184), 25: (29, 4, 209), 30: (35, 5, 251)}   # pitch, gap, drop y0 (P2)


@pytest.mark.parametrize("g", sorted(APPROVED))
def test_scaling_law_values_at_the_approved_resolutions(g):
    pitch, gap, y0 = APPROVED[g]
    assert (faction_list_row_pitch(g), faction_list_row_gap(g)) == (pitch, gap)
    assert [faction_drop_rect(n, g)[1] for n in range(7)] == [y0 + pitch * n for n in range(7)]
    assert faction_drop_rect(0, g)[0::2] == (popup_scale_floor(764, g), g) and faction_drop_rect(0, g)[3] == g
    assert faction_menu_margins(g) == {40: (2, 25), 22: (1, 13), 25: (1, 15), 30: (1, 18)}[g]
    assert faction_menu_font_request(g) == (g, 0)


@pytest.mark.parametrize("g", GS)
def test_scaling_law_list_rows(g):
    pitch, gap = faction_list_row_pitch(g), faction_list_row_gap(g)
    row = popup_scale_floor(16, g)
    assert pitch == row + gap and gap >= 1
    top, bottom = popup_scale_floor(FACTION_LIST_RECT[1], g), popup_scale_floor(FACTION_LIST_RECT[3], g)
    last = faction_drop_rect(6, g)
    assert last[1] + last[3] <= bottom, "the seventh row ends inside the scaled list rect"
    assert bottom - (last[1] + last[3]) <= 6 + 1, "and no more than the pitch's lost remainder above its end"
    assert [faction_drop_rect(n, g)[1] for n in range(7)] == [top + n * pitch for n in range(7)], "arrows ride rows"
    assert abs(pitch * 16 - 19 * g) <= 16, "pitch within 1 px of vanilla 19 x g/16"
    assert abs(gap * 16 - 3 * g) <= 16


def test_scaling_law_native_is_the_engine_literals():
    for g in (0, 1, 15, 16):
        assert (faction_list_row_pitch(g), faction_list_row_gap(g)) == (19, 3)
        assert [faction_drop_rect(n, g) for n in range(7)] == [(764, 134 + 19 * n, 16, 16) for n in range(7)]
        assert faction_menu_margins(g) == (1, 10) and faction_menu_font_request(g) is None


# ---------------------------------------------------------------- the baked x86
@pytest.fixture(scope="module")
def flat(baked_exe) -> Flat:
    return Flat(baked_exe)


def _state(f: Flat, g, tpw, build, active, rect=FACTION_LIST_RECT):
    f.w32(G, g)
    f.w32(G_TPW, tpw)
    f.w32(G_TPW_MENU, 0)
    f.w32(G_BUILD, build)
    f.w32(G_ACTIVE, active)
    f.w32(G_SU16, 0x5A5A)
    for i, v in enumerate(rect):
        f.w32(LIST_RECT + 4 * i, v)


def _args(f: Flat, n, off=0):
    return [f.s32(f.reg("esp") + off + 4 + 4 * i) for i in range(n)]


GW_ARGS = [5, 5, 790, 300, 0x834D6C, 0x1000000, 0, 0, 0]


@pytest.mark.parametrize("g", GS)
def test_scaling_gwinit_engine_build_is_passed_through(flat, g):
    """Return address 0x488BE4 = FactionPickWin_build's own call, whose arguments thunk_fac_origin /
    thunk_factionwin_graphicwin have ALREADY scaled: nothing may be scaled again, and the latch clears."""
    already = [faction_picker_origin(g), faction_picker_origin(g), popup_scale_floor(790, g), popup_scale_floor(300, g)]
    args = already + GW_ARGS[4:]
    _state(flat, g, tpw=1, build=1, active=1)
    assert flat.run(GW, (GW_BODY,), stack=[ENGINE_RET] + args, ecx=PICKWIN, esi=0x51515151, edi=0xD1D1D1D1) == GW_BODY
    assert _args(flat, 9) == args, f"the engine build's own window: want {args[:4]} got {_args(flat, 4)}"
    assert flat.r32(G_TPW) == 0, "the engine built this picker"
    assert (flat.reg("esp"), flat.reg("ecx"), flat.r32(flat.sp0)) == (flat.sp0, PICKWIN, ENGINE_RET)
    assert flat.r32(G_SU16) == 0x5A5A


@pytest.mark.parametrize("g", GS)
def test_scaling_gwinit_foreign_build_scales_the_window_once(flat, g):
    _state(flat, g, tpw=0, build=0, active=0)
    assert flat.run(GW, (GW_BODY,), stack=[THINKER_RET] + GW_ARGS, ecx=PICKWIN, esi=0x51515151, edi=0xD1D1D1D1,
                    ebx=0xB1B1B1B1, ebp=0xE1E1E1E1) == GW_BODY
    o = faction_picker_origin(g)
    assert _args(flat, 9) == [o, o, popup_scale_floor(790, g), popup_scale_floor(300, g)] + GW_ARGS[4:]
    assert (flat.r32(G_TPW), flat.r32(G_BUILD), flat.r32(G_ACTIVE)) == (1, 1, 1)
    su16 = popup_scale_floor(16, g) if g > NATIVE_G else 0x5A5A
    assert flat.r32(G_SU16) == su16, f"g_su16 at g={g}: want {su16:#x} got {flat.r32(G_SU16):#x}"
    assert (flat.reg("esp"), flat.reg("ecx"), flat.r32(flat.sp0)) == (flat.sp0, PICKWIN, THINKER_RET)
    assert [flat.reg(r) for r in ("esi", "edi", "ebx", "ebp")] == [0x51515151, 0xD1D1D1D1, 0xB1B1B1B1, 0xE1E1E1E1]
    if g == NATIVE_G:
        assert _args(flat, 9) == GW_ARGS, "g <= 16: the native call, untouched"


@pytest.mark.parametrize("g", (17, 22, 40))
def test_scaling_gwinit_foreign_build_derives_the_scale_before_it_reads_it(flat, loaded, g):
    """Thinker's picker can be the first scaled window of a session, so the wrapper calls thunk_ensure_scale before
    it reads g, and loses nothing of its caller's to that call (pushad / popad). The scale is still unset (0) on
    entry here and the call is answered by the test, which also dirties every register: without the call the
    window stays native. (No other test of this module would notice the call missing: they all enter with g set.)"""
    seen = []

    def ensure(f):
        seen.append(f.r32(G))
        f.w32(G, g)
        f.set(eax=0xA1A1A1A1, ecx=0xC1C1C1C1, edx=0xD2D2D2D2, ebx=0xB2B2B2B2, esi=0x52525252, edi=0xD3D3D3D3,
              ebp=0xE2E2E2E2)
        return f.ret()
    _state(flat, 0, tpw=0, build=0, active=0)
    assert flat.run(GW, {loaded["s2v"]["thunk_ensure_scale"]: ensure, GW_BODY: None}, stack=[THINKER_RET] + GW_ARGS,
                    ecx=PICKWIN, esi=0x51515151, edi=0xD1D1D1D1, ebx=0xB1B1B1B1, ebp=0xE1E1E1E1) == GW_BODY
    assert seen == [0], f"thunk_ensure_scale is asked once, while g is still unset (0): want [0] got {seen}"
    o = faction_picker_origin(g)
    assert _args(flat, 9) == [o, o, popup_scale_floor(790, g), popup_scale_floor(300, g)] + GW_ARGS[4:]
    assert flat.r32(G_SU16) == popup_scale_floor(16, g)
    assert (flat.reg("esp"), flat.reg("ecx"), flat.r32(flat.sp0)) == (flat.sp0, PICKWIN, THINKER_RET)
    assert [flat.reg(r) for r in ("esi", "edi", "ebx", "ebp")] == [0x51515151, 0xD1D1D1D1, 0xB1B1B1B1, 0xE1E1E1E1]


@pytest.mark.parametrize("g", (16, 22, 40))
@pytest.mark.parametrize("ret", (ENGINE_RET, THINKER_RET))
def test_scaling_gwinit_other_windows_are_untouched(flat, g, ret):
    for win, parent in ((0x82AE1C, PICKWIN), (0x8289A4, PICKWIN), (0x7D0000, 0)):     # the list, a button, a stranger
        for tpw in (0, 1):
            _state(flat, g, tpw=tpw, build=0, active=0)
            args = [40, 30, 200, 100, 0, 0x1000320, parent, 0, 0]
            assert flat.run(GW, (GW_BODY,), stack=[ret] + args, ecx=win) == GW_BODY
            assert _args(flat, 9) == args, f"another window ({win:#x}): want {args[:4]} got {_args(flat, 4)}"
            assert (flat.r32(G_TPW), flat.r32(G_BUILD), flat.r32(G_ACTIVE), flat.reg("ecx")) == (tpw, 0, 0, win)


def _button(flat, g, tpw, build, parent, bid, xywh, rect=FACTION_LIST_RECT):
    _state(flat, g, tpw=tpw, build=build, active=1, rect=rect)
    stack = [THINKER_RET, 0x9B86A0, bid, *xywh, parent, 0]
    assert flat.run(BTN, (BTN_BODY,), stack=stack, ecx=SCRATCH + 0x100, ebx=0xB1B1B1B1, esi=0x51515151,
                    edi=0xD1D1D1D1, edx=0xD2D2D2D2, ebp=0xE1E1E1E1) == BTN_BODY
    # the displaced prologue: push ebx; push esi; mov esi,ecx; push edi; mov eax,[esi]
    esp = flat.reg("esp")
    assert esp == flat.sp0 - 12
    assert [flat.r32(esp + 4 * i) for i in range(4)] == [0xD1D1D1D1, 0x51515151, 0xB1B1B1B1, THINKER_RET]
    assert (flat.reg("esi"), flat.reg("ecx"), flat.reg("eax")) == (SCRATCH + 0x100, SCRATCH + 0x100, 0x0BADF00D)
    assert (flat.reg("edx"), flat.reg("ebp"), flat.reg("ebx")) == (0xD2D2D2D2, 0xE1E1E1E1, 0xB1B1B1B1)
    a = _args(flat, 8, off=12)
    assert a[0:2] == [0x9B86A0, bid] and a[6:] == [parent, 0]
    return tuple(a[2:6])


@pytest.fixture(scope="module")
def flat_btn(flat) -> Flat:
    flat.w32(SCRATCH + 0x100, 0x0BADF00D)     # the button object's first dword (its vtable) -> eax
    return flat


@pytest.mark.parametrize("g", GS)
def test_scaling_button_drop_arrows_ride_their_rows(flat_btn, g):
    for rect in (FACTION_LIST_RECT, OTHER_RECT):
        for n in range(7):
            native = (rect[2] + 2, rect[1] + 19 * n, 16, 16)
            got = _button(flat_btn, g, 1, 1, PICKWIN, 0x3039 + n, native, rect)
            if g <= NATIVE_G:
                assert got == native, f"drop arrow {n} at g={g}: want {native} got {got}"
            else:
                want = faction_drop_rect(n, g, rect)
                assert got == (popup_scale_floor(native[0], g),) + want[1:]
            assert flat_btn.r32(G_BUILD) == 1


@pytest.mark.parametrize("g", GS)
def test_scaling_button_every_other_button_meets_exactly_one_scaler(flat_btn, g):
    """thunk_factionwin_button, unchanged, behind the new link: floor(v * g/16) of all four, once -- with the latch
    set (Thinker's build) and clear (the engine's)."""
    psf = (lambda v: popup_scale_floor(v, g)) if g > NATIVE_G else (lambda v: v)
    for tpw in (0, 1):
        for bid, xywh in ((0x100, (5, 38, 258, 90)), (0x106, (199, 271, 192, 22)), (0x104, (6, 132, 216, 22)),
                          (0x3038, (764, 115, 16, 16)), (0x3040, (764, 267, 16, 16))):
            assert _button(flat_btn, g, tpw, 1, PICKWIN, bid, xywh) == tuple(psf(v) for v in xywh)
    # the engine path's drop arrows never reach the entry (thunk_faction_droppos resumes at 0x607217); if one did,
    # with the latch clear it is the old behaviour: the plain floor of all four
    assert _button(flat_btn, g, 0, 1, PICKWIN, 0x303B, (764, 172, 16, 16)) == tuple(psf(v) for v in (764, 172, 16, 16))


@pytest.mark.parametrize("g", (16, 17, 22, 25, 40))
def test_scaling_button_gates(flat_btn, g):
    xywh = (764, 172, 16, 16)
    psf = (lambda v: popup_scale_floor(v, g)) if g > NATIVE_G else (lambda v: v)
    # no build running: nothing scales, whatever the latch says
    for tpw in (0, 1):
        for bid in (0x303B, 0x100):
            got = _button(flat_btn, g, tpw, 0, PICKWIN, bid, xywh)
            assert got == xywh, f"no build running (latch {tpw}, id {bid:#x}): want {xywh} got {got}"
            assert flat_btn.r32(G_BUILD) == 0
    # a button of ANOTHER window while a foreign build is flagged: the flag ends there, and it is not scaled
    other = (700, 100, 40, 18)          # its y is no row's: the plain scaler and the row law differ on it
    for parent in (0, 0x6A7628, PICKWIN + 4):
        got = (_button(flat_btn, g, 1, 1, parent, 0x303B, other), flat_btn.r32(G_BUILD))
        assert got == (other, 0), f"a button of another window ({parent:#x}): its rect and the build flag: want {(other, 0)} got {got}"
    # the engine's own build (latch clear) keeps its shipped rule: the flag alone decides, any parent
    want, got = (tuple(psf(v) for v in xywh), 1), (_button(flat_btn, g, 0, 1, 0x6A7628, 0x100, xywh), flat_btn.r32(G_BUILD))
    assert got == want, f"the engine's own build (latch clear), any parent: the rect and the build flag: want {want} got {got}"


@pytest.mark.parametrize("g", GS)
def test_scaling_dialog_init_scales_the_native_list_rect_into_the_scratch(flat, g):
    edx = SCRATCH + 0x600               # the caller's: kept, and never written through
    for rect in (FACTION_LIST_RECT, OTHER_RECT):
        _state(flat, g, tpw=1, build=1, active=1, rect=rect)
        for i in range(4):
            flat.w32(SCRATCH_RECT + 4 * i, 0x77777777)
        assert flat.run(DLGI, (DLGI_BODY,), stack=[THINKER_RET, LIST_RECT, 0], ecx=LIST_DLG, esi=0x51515151,
                        edx=edx) == DLGI_BODY
        esp = flat.reg("esp")
        assert (esp, flat.r32(esp), flat.r32(esp + 4)) == (flat.sp0 - 4, 0x51515151, THINKER_RET)   # push esi
        arg = flat.r32(esp + 8)
        assert flat.reg("eax") == arg and flat.reg("eflags") & 0x40 == 0, "mov eax,[esp+4]; test eax,eax"
        assert (flat.reg("ecx"), flat.reg("edx")) == (LIST_DLG, edx)
        assert tuple(flat.s32(LIST_RECT + 4 * i) for i in range(4)) == rect, "the native field is never written"
        if g <= NATIVE_G:
            assert arg == LIST_RECT, f"g={g}: the engine gets the native field: want {LIST_RECT:#x} got {arg:#x}"
        else:
            assert arg == SCRATCH_RECT
            want, got = tuple(popup_scale_floor(v, g) for v in rect), tuple(flat.s32(SCRATCH_RECT + 4 * i) for i in range(4))
            assert got == want, f"the scaled copy in g_faction_scratch_rect: want {want} got {got}"


@pytest.mark.parametrize("g", (16, 22, 40))
def test_scaling_dialog_init_gates(flat, g):
    cases = (
        (0, LIST_DLG, LIST_RECT),            # latch clear (the engine path; and its argument is the scratch anyway)
        (1, LIST_DLG, SCRATCH_RECT),         # already the scaled copy: argument identity -- never scaled twice
        (1, LIST_DLG + 4, LIST_RECT),        # another dialog
        (1, LIST_DLG, LIST_RECT + 16),       # another rect
        (1, LIST_DLG, 0),                    # NULL: the engine's own `return 3` path needs ZF
    )
    for tpw, ecx, rect in cases:
        _state(flat, g, tpw=tpw, build=1, active=1)
        for i in range(4):
            flat.w32(SCRATCH_RECT + 4 * i, 0x1000 + i)
        assert flat.run(DLGI, (DLGI_BODY,), stack=[THINKER_RET, rect, 0], ecx=ecx) == DLGI_BODY
        case = f"Dialog_init_3 with latch {tpw}, object list{ecx - LIST_DLG:+d}, rect {rect:#x}"
        arg, copy = flat.r32(flat.reg("esp") + 8), [flat.r32(SCRATCH_RECT + 4 * i) for i in range(4)]
        assert arg == rect == flat.reg("eax"), f"{case}: the argument: got {arg:#x}"
        assert bool(flat.reg("eflags") & 0x40) == (rect == 0)
        assert copy == [0x1000 + i for i in range(4)], f"{case}: the scratch rect is left alone: got {copy}"


@pytest.mark.parametrize("g", GS)
def test_scaling_attach_writes_the_pitch_law_and_ends_the_build(flat, g):
    for rect in (FACTION_LIST_RECT, OTHER_RECT):
        _state(flat, g, tpw=1, build=1, active=1, rect=rect)
        flat.w32(LIST_DLG + 0x48, 19)
        flat.w32(LIST_DLG + 0x44, 3)
        stack = [THINKER_RET, PICKWIN, 336, 134, 0x80020]
        assert flat.run(ATT, (ATT_BODY,), stack=stack, ecx=LIST_DLG, ebx=0xB1B1B1B1, ebp=0xE1E1E1E1,
                        edx=0xD2D2D2D2, esi=0x51515151) == ATT_BODY
        esp = flat.reg("esp")
        assert (esp, flat.r32(esp), flat.r32(esp + 4), flat.r32(esp + 8)) == (flat.sp0 - 8, 0xE1E1E1E1, 0xB1B1B1B1,
                                                                             THINKER_RET)
        assert _args(flat, 4, off=8) == stack[1:] and flat.reg("eax") == PICKWIN
        assert (flat.reg("ecx"), flat.reg("edx"), flat.reg("esi")) == (LIST_DLG, 0xD2D2D2D2, 0x51515151)
        assert flat.r32(G_BUILD) == 0, "Thinker's build ends at the list's attach"
        want, got = (faction_list_row_pitch(g, rect), faction_list_row_gap(g, rect)), (
            flat.s32(LIST_DLG + 0x48), flat.s32(LIST_DLG + 0x44))
        assert got == want, f"pitch and gap at g={g}: want {want} got {got}"
        if g <= NATIVE_G:
            assert (flat.s32(LIST_DLG + 0x48), flat.s32(LIST_DLG + 0x44)) == (19, 3)
        # a re-attach (ListBox's own refresh path 0x60CA26) lands on the same values: absolute, never compounded
        assert flat.run(ATT, (ATT_BODY,), stack=stack, ecx=LIST_DLG) == ATT_BODY
        assert (flat.s32(LIST_DLG + 0x48), flat.s32(LIST_DLG + 0x44)) == (
            faction_list_row_pitch(g, rect), faction_list_row_gap(g, rect))


@pytest.mark.parametrize("g", (16, 22, 40))
def test_scaling_attach_gates(flat, g):
    for tpw, ecx in ((0, LIST_DLG), (1, LIST_DLG + 4), (1, SCRATCH + 0x400)):
        _state(flat, g, tpw=tpw, build=1, active=1)
        flat.w32(LIST_DLG + 0x48, 0x1111)
        flat.w32(LIST_DLG + 0x44, 0x2222)
        assert flat.run(ATT, (ATT_BODY,), stack=[THINKER_RET, PICKWIN, 1, 2, 3], ecx=ecx) == ATT_BODY
        got = (flat.r32(LIST_DLG + 0x48), flat.r32(LIST_DLG + 0x44), flat.r32(G_BUILD))
        assert got == (0x1111, 0x2222, 1), \
            f"ListBox_attach with latch {tpw}, object list{ecx - LIST_DLG:+d}: the list's pitch, gap and the build flag: got {got}"
        assert flat.reg("ecx") == ecx


# ---- Menu_run: the dropdown ---------------------------------------------------------------------------------
NATIVE_FONT = 0x00C0FFEE


def _menu(flat, g, tpw, active, entry, busy=0, margins=(1, 10)):
    """Enter `entry` (Menu_run itself, or thunk_faction_submenu as the engine's site calls it) with a recording
    stand-in for Menu_run's body and for find_font. Returns the (font, mv, mh) seen by each body run."""
    _state(flat, g, tpw=tpw, build=0, active=active)
    flat.w32(G_TPW_MENU, busy)
    flat.w32(G_MENU_FONT, NATIVE_FONT)
    flat.w32(G_MARGIN_V, margins[0])
    flat.w32(G_MARGIN_H, margins[1])
    seen, fonts = [], []

    def body(f):                        # after `push ebp; mov ebp,esp; sub esp,8`: leave; ret 0xC
        args = [f.s32(f.reg("ebp") + 8 + 4 * i) for i in range(3)]
        # here, not after the run: a bracket that hands on the wrong arguments may not come back to its caller at all
        assert args == [111, 222, 333], f"Menu_run's arguments: want [111, 222, 333] got {args}"
        seen.append((f.r32(G_MENU_FONT), f.s32(G_MARGIN_V), f.s32(G_MARGIN_H), f.reg("ecx")))
        f.set(esp=f.reg("ebp"))
        f.set(ebp=f.r32(f.reg("esp")), esp=f.reg("esp") + 4)
        return f.ret(popbytes=12, eax=0x1234)

    def find_font(f):                   # cdecl (size, variant)
        size, var = f.s32(f.reg("esp") + 4), f.s32(f.reg("esp") + 8)
        fonts.append((size, var))
        f.set(ecx=0xDEAD, edx=0xDEAD)   # caller-saved: a real find_font trashes them
        return f.ret(eax=0xF0000000 | size << 8 | var)

    stack = [SENT, 111, 222, 333, 0x44444444]
    # (111, the first argument, is a stop too: a wrapper that leaves its pushed arguments on the stack returns INTO it)
    at = flat.run(entry, {MENU_BODY: body, FIND_FONT: find_font, SENT: None, 111: None}, stack=stack, ecx=SCRATCH + 0x800,
                  ebp=0xE1E1E1E1, ebx=0xB1B1B1B1, esi=0x51515151, edi=0xD1D1D1D1)
    assert at == SENT, f"the dropdown returns to its caller: want {SENT:#x} got {at:#x}"
    assert flat.reg("esp") == flat.sp0 + 16 and flat.r32(flat.sp0 + 16) == 0x44444444, "thiscall RET 0xC"
    assert flat.reg("eax") == 0x1234
    assert [flat.reg(r) for r in ("ebp", "ebx", "esi", "edi")] == [0xE1E1E1E1, 0xB1B1B1B1, 0x51515151, 0xD1D1D1D1]
    want, after = (NATIVE_FONT, *margins), (flat.r32(G_MENU_FONT), flat.s32(G_MARGIN_V), flat.s32(G_MARGIN_H))
    assert after == want, f"the menu font and margins are restored: want {want} got {after}"
    assert flat.r32(G_TPW_MENU) == busy
    assert len(seen) == 1, f"Menu_run's body runs once: ran {len(seen)} times"
    font, mv, mh, ecx = seen[0]
    assert ecx == SCRATCH + 0x800
    return (font, mv, mh), fonts


def _swapped(g, margins=(1, 10)):
    if g <= NATIVE_G:
        return (NATIVE_FONT, *margins), []
    size, var = faction_menu_font_request(g)
    return (0xF0000000 | size << 8 | var, *faction_menu_margins(g, *margins)), [(size, var)]


@pytest.mark.parametrize("g", GS)
def test_scaling_menu_thinkers_dropdown_gets_one_swap(flat, g):
    for margins in ((1, 10), (3, 7)):
        assert _menu(flat, g, tpw=1, active=1, entry=MENU, margins=margins) == _swapped(g, margins)


@pytest.mark.parametrize("g", GS)
@pytest.mark.parametrize("tpw", (0, 1))
def test_scaling_menu_engine_site_still_gets_exactly_one_swap(flat, g, tpw):
    """The engine's on_command site calls thunk_faction_submenu, whose own `call Menu_run` re-enters the new head:
    recognised by its return address, whatever the latch says -- never a second swap."""
    want, got = _swapped(g), _menu(flat, g, tpw=tpw, active=1, entry=SUBMENU)
    assert got == want, f"one swap of font and margins at the engine's site: want {want} got {got}"


@pytest.mark.parametrize("g", (16, 22, 40))
def test_scaling_menu_gates(flat, g):
    native = ((NATIVE_FONT, 1, 10), [])
    for why, state in (("an engine-built picker: its site does the swap", dict(tpw=0, active=1)),
                       ("no picker on screen: every other menu is native", dict(tpw=1, active=0)),
                       ("neither", dict(tpw=0, active=0)),
                       ("one bracket at a time", dict(tpw=1, active=1, busy=1))):
        got = _menu(flat, g, entry=MENU, **state)
        assert got == native, f"{why}: want {native} got {got}"


# ---- the way out of a wrapper: `push <where>; ret` ------------------------------------------------------------
#: exit -> (wrapper, where it goes, the state it is taken in, ecx, the arguments under the return address)
EXITS = {
    "gwinit": ("t_tpw_gwinit", "thunk_basewin_gwinit", dict(tpw=0, build=0, active=0), 0x7D0000, GW_ARGS),
    "button row": ("t_tpw_button", BTN_BODY, dict(tpw=1, build=1, active=1), SCRATCH + 0x100,
                   [0x9B86A0, 0x303B, 764, 172, 16, 16, PICKWIN, 0]),
    "button chain": ("t_tpw_button", "thunk_factionwin_button", dict(tpw=0, build=1, active=1), SCRATCH + 0x100,
                     [0x9B86A0, 0x100, 5, 38, 258, 90, PICKWIN, 0]),
    "dlginit": ("t_tpw_dlginit", DLGI_BODY, dict(tpw=0, build=0, active=0), LIST_DLG, [LIST_RECT, 0]),
    "attach": ("t_tpw_attach", ATT_BODY, dict(tpw=0, build=0, active=0), LIST_DLG, [PICKWIN, 1, 2, 3]),
    "menu body": ("t_tpw_menu", MENU_BODY, dict(tpw=0, build=0, active=0), SCRATCH + 0x800, [111, 222, 333]),
}


@pytest.mark.parametrize("name", sorted(EXITS))
def test_scaling_every_wrapper_leaves_by_its_own_exit(flat, loaded, name):
    """Each exit of a wrapper goes where it has to: the next link of the entry chain, or the engine's body past the
    displaced bytes. The tests above enter at the engine's entry and stop in the body, so a link that is jumped over
    is not theirs to see. Everything a broken exit could return into (the saved registers, the stack below the entry)
    is one address the run stops at, and so are every wrapper's exits and the first byte after this wrapper."""
    s2v = loaded["s2v"]
    wrapper, to, state, ecx, args = EXITS[name]
    size = {n: ASM.template_len(tpl) for n, _off, tpl in ASM.thunks(s2v["thunk_faction_submenu"], s2v["thunk_frame_intK"])}
    ways = {s2v.get(t, t): t if isinstance(t, str) else f"{t:#x}" for _w, t, _s, _e, _a in EXITS.values()}
    ways[SENT], ways[s2v[wrapper] + size[wrapper]] = "a return address", "the bytes after the wrapper"
    _state(flat, 22, **state)
    for i in range(1, 17):
        flat.w32(flat.sp0 - 4 * i, SENT)
    at = flat.run(s2v[wrapper], tuple(ways), stack=[SENT] + args, ecx=ecx, ebx=SENT, esi=SENT, edi=SENT, ebp=SENT)
    assert at == s2v.get(to, to), f"exit `{name}`: want {ways[s2v.get(to, to)]} got {ways[at]}"


# ---- what is baked is what the assembler generates ------------------------------------------------------------
def test_scaling_yaml_carries_exactly_the_assembled_thunks():
    assert ASM.stale() == []


def test_scaling_baked_bytes_are_the_templates(flat, loaded):
    s2v = loaded["s2v"]
    for name, off, tpl in ASM.thunks(s2v["thunk_faction_submenu"], s2v["thunk_frame_intK"]):
        va = ASM.PCAVE2_VA + off
        assert s2v[name] == va
        want = ASM.resolve(tpl, va, s2v)
        assert bytes(flat.mu.mem_read(va, len(want))) == want, name
    for name, off, size in ASM.DATA:
        assert s2v[name] == ASM.PCAVE2_VA + off
    # the old clamp slot past the trampoline, and the slack after each thunk, are zeros
    assert bytes(flat.mu.mem_read(ASM.PCAVE2_VA + ASM.CLAMP_OFF + 6, 0x2A0 - 0x266)) == bytes(0x2A0 - 0x266)


def test_scaling_menu_head_knows_the_submenu_thunks_own_call(flat, loaded):
    """t_tpw_menu compares its return address with a LITERAL: the instruction after thunk_faction_submenu's
    `call Menu_run`. Pin it to the baked thunk, so moving or editing that thunk fails here, not in a menu."""
    s2v = loaded["s2v"]
    call = s2v["thunk_faction_submenu"] + ASM.SUBMENU_MENU_CALL
    assert s2v["thunk_faction_submenu"] == SUBMENU and flat.calls_to(MENU).count(call) == 1
    head = s2v["t_tpw_menu"]
    assert bytes(flat.mu.mem_read(head, 3)) == bytes.fromhex("81 3C 24") and flat.r32(head + 3) == call + 5
    # ... and it is the ONLY cave route into Menu_run that swaps the menu font
    assert [c for c in flat.calls_to(MENU) if c >= 0x668000] == [call, ]


def test_scaling_entry_sites_and_displaced_bytes(flat, bak_bytes, loaded):
    s2v = loaded["s2v"]
    for sid, va, original, new in ASM.SITES:
        want = ASM.resolve(new, va, s2v)
        assert bytes(flat.mu.mem_read(va, len(want))) == want, sid
        assert bak_bytes[va - 0x400000: va - 0x400000 + len(want)] == bytes.fromhex(original), sid
    for resume, n in ((ASM.BASEBUTTON_RESUME, 7), (ASM.DLGINIT_RESUME, 7), (ASM.ATTACH_RESUME, 6),
                      (ASM.MENURUN_RESUME, 6)):
        assert bytes(flat.mu.mem_read(resume, 8)) == bak_bytes[resume - 0x400000: resume - 0x400000 + 8]
        del n
    assert SL.FACTION_DROP_ID0 == ASM.DROP_ID0 and SL.FACTION_LIST_RECT == FACTION_LIST_RECT
