"""Unicorn parity for thunk_hud_boxframe v5 (assemble_hud_box_frames.py; Buffer_box_sprite 0x5E2DD3 entry detour)
against scaling_laws.hud_boxframe_rect / hud_box_rects (the HUD border audit's P8 / P9, 2026-12-28).

The REAL bytes from patches.yaml run at the real cave VA, with g_hud_nat_table v5 (site -> row) and g_hud_box_tbl (the
per-g rects) mapped.  thunk_box_thick_hollow_flat is stubbed with `ret 8`; the rect it receives (its [esp+4] ->
g_hud_rect or the caller's own rect) is read back after the run, along with g_faction_scratch_rect (FC_RECT) and the
g_fc_exact arm / disarm.  Unit of work: one Unicorn run of ~150 instructions per (site, g, drift); no image boot.

The regression the shared-painter case pins (frida_infowin_clear_20260918T213604/213713.log): the InfoWin typewriter
clears EITHER box-5 panel through the two shared painters (ret 0x45910D / 0x4564A7); a site-only table cleared the LEFT
panel for both, so the right panel never lost its old text.
"""
from __future__ import annotations

import pathlib
import re
import struct
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
pytest.importorskip("unicorn")
from unicorn import UC_ARCH_X86, UC_HOOK_CODE, UC_MODE_32, Uc  # noqa: E402
from unicorn.x86_const import (UC_X86_REG_ECX, UC_X86_REG_EDI, UC_X86_REG_EIP,  # noqa: E402
                               UC_X86_REG_ESI, UC_X86_REG_ESP)

import scaling_laws as SL  # noqa: E402

PCAVE2 = 0xA0C000
VA, SITES, RECT = PCAVE2 + 0x5740, PCAVE2 + 0x5600, PCAVE2 + 0x5720
HOLLOW_FLAT, FC_RECT, FC_EXACT = 0xA0C140, 0xA0D010, 0xA0E554
G = 0x668740
NATIVE_RESUME = 0x5E2DD8
HUD1, HUD2 = 0x7AEC64, 0x8C59AC
STACK = 0x2500000
SP0 = STACK + 0x8000
ENGINE_RECT = STACK + 0x9000
PARAMS = 0x78D7F8


def _entry(name: str):
    import apply_patches as ap
    _s, _g, caves, symbols = ap.load_patches(ROOT / "patches" / "patches.yaml")
    st = ap.build_symbol_table(symbols, caves)
    t = (ROOT / "patches" / "patches.yaml").read_text(encoding="utf-8")
    m = re.search(r'- id: %s\r?\n\s*offset: (0x[0-9A-Fa-f]+)\r?\n\s*bytes: "([^"]+)"' % name, t)
    assert m, name
    va = PCAVE2 + int(m.group(1), 16)
    return va, ap.ByteTemplate(m.group(2)).resolve(va, st)


_va, CODE = _entry("thunk_hud_boxframe")
_sv, SITE_MAP = _entry("g_hud_nat_table")
TBL_VA, TBL = _entry("g_hud_box_tbl")
assert (_va, _sv) == (VA, SITES)
CODE_RUN = CODE                                                     # the bytes _run executes (a test may swap a mutant)


def _run(g: int, dest: int, site: int, rect):
    uc = Uc(UC_ARCH_X86, UC_MODE_32)
    uc.mem_map(PCAVE2, 0x8000)
    uc.mem_map(TBL_VA & ~0xFFF, 0x2000)
    uc.mem_map(G & ~0xFFF, 0x1000)
    uc.mem_map(NATIVE_RESUME & ~0xFFF, 0x1000)
    uc.mem_map(STACK, 0x10000)
    uc.mem_write(VA, CODE_RUN)
    uc.mem_write(SITES, SITE_MAP)
    uc.mem_write(TBL_VA, TBL)
    uc.mem_write(HOLLOW_FLAT, b"\xc2\x08\x00")                     # ret 8
    uc.mem_write(G, struct.pack("<I", g))
    uc.mem_write(NATIVE_RESUME, b"\xf4")
    uc.mem_write(ENGINE_RECT, struct.pack("<4i", *rect))
    # the 5-byte site is `call thunk`: [esp]=0x5E2DD8, then the caller's frame (ret, &rect, params)
    uc.mem_write(SP0, struct.pack("<4I", NATIVE_RESUME, site, ENGINE_RECT, PARAMS))
    uc.reg_write(UC_X86_REG_ESP, SP0)
    uc.reg_write(UC_X86_REG_ECX, dest)
    uc.reg_write(UC_X86_REG_ESI, 0x51515151)
    uc.reg_write(UC_X86_REG_EDI, 0xD1D1D1D1)
    seen = {}

    def on_code(u, addr, size, _):
        if addr == HOLLOW_FLAT:
            esp = u.reg_read(UC_X86_REG_ESP)
            prect, params = struct.unpack("<2I", bytes(u.mem_read(esp + 4, 8)))
            seen["rect"] = struct.unpack("<4i", bytes(u.mem_read(prect, 16)))
            seen["prect"] = prect
            seen["params"] = params
            seen["ecx"] = u.reg_read(UC_X86_REG_ECX)
            seen["exact"] = struct.unpack("<I", bytes(u.mem_read(FC_EXACT, 4)))[0]
            seen["fc"] = struct.unpack("<4i", bytes(u.mem_read(FC_RECT, 16)))

    uc.hook_add(UC_HOOK_CODE, on_code, begin=HOLLOW_FLAT, end=HOLLOW_FLAT)
    try:
        uc.emu_start(VA, 0, count=400)
    except Exception:
        pass                                                        # stops on the hlt
    return uc, seen


def test_fits_its_slots_and_tables_match_the_law():
    assert len(CODE) <= 0xE0                                        # thunk_hud_cellclip starts at 0x5820
    assert len(SITE_MAP) == 8 * len(SL.HUD_BOX_SITE_ROW) <= 0x5720 - 0x5600
    rows = [struct.unpack_from("<II", SITE_MAP, i) for i in range(0, len(SITE_MAP), 8)]
    assert rows == [(s, SL.HUD_BOX_TABLE_ROWS.index(r)) for s, r in SL.HUD_BOX_SITE_ROW.items()]
    assert TBL == SL.hud_box_table()
    lefts = [SL.HUD_BOX_NAT[r][0] for r in SL.HUD_BOX_SITE_ROW.values()]
    assert min(abs(v - SL.HUD_BOX5_SPLIT_NATIVE) for v in lefts) >= 100   # split margin


def _drifted(nat, g, d):
    return tuple(v * g // 16 + d for v in nat)


@pytest.mark.parametrize("g", range(17, 41))
@pytest.mark.parametrize("dest", [HUD1, HUD2])
def test_scaling_every_site_matches_the_law(g, dest):
    right = SL.HUD_BOX_NAT["box5b"]
    for site, row in SL.HUD_BOX_SITE_ROW.items():
        nat = SL.HUD_BOX_NAT[row]
        for src in (nat, right) if site in (0x45910D, 0x4564A7) else (nat,):
            for d in (0, 1, 3):                                     # the engine's n*floor drift
                eng = _drifted(src, g, d)
                uc, seen = _run(g, dest, site, eng)
                want = SL.hud_boxframe_rect(site, eng, g)
                assert seen["rect"] == want == seen["fc"], (hex(site), g, d)
                assert seen["prect"] == RECT                        # g_hud_rect: the box-6 cell ring reads it
                assert seen["exact"] == 1 and seen["params"] == PARAMS and seen["ecx"] == dest
                assert struct.unpack("<I", bytes(uc.mem_read(FC_EXACT, 4)))[0] == 0
                assert struct.unpack("<4i", bytes(uc.mem_read(ENGINE_RECT, 16))) == eng   # caller's rect untouched
                assert uc.reg_read(UC_X86_REG_EIP) == site          # RET 8 back to the engine caller
                assert uc.reg_read(UC_X86_REG_ESP) == SP0 + 16     # site ret + RET 8 consumed
                assert uc.reg_read(UC_X86_REG_ESI) == 0x51515151
                assert uc.reg_read(UC_X86_REG_EDI) == 0xD1D1D1D1


def test_scaling_box9_frames():
    """Box 9 (right console panel): the inner frame's x on the mirror grid with an exclusive right edge (F32), the outer
    frame's x = hud_box9_outer_rect's (t_box9_outer's) -- both listed sites, their y by hud_box_rects."""
    for g in range(17, 41):
        r = SL._hud_box_seeds(g)["R"]
        o, i = SL.hud_box_rects(g)["box9o"], SL.hud_box_rects(g)["box9i"]
        b9 = SL.hud_box9_outer_rect(r[0], r[2], g)
        assert (o[0], o[2]) == (b9[0], b9[2])
        assert i[2] == SL.hud_seed_x(901, g, True) - 1
        for site, want in ((0x45BF3E, o), (0x45BF66, i)):
            _uc, seen = _run(g, HUD1, site, b9 if site == 0x45BF3E else _drifted(SL.HUD_BOX_NAT["box9i"], g, 1))
            assert seen["rect"] == want, (g, hex(site))


def test_scaling_shared_painter_split_is_load_bearing():
    """The split test: with it removed (the `jle rk` after the compare forced taken), the right-panel request clears
    the LEFT panel -- the 2026-09-18 typewriter defect."""
    i = CODE.index(b"\x39\xF7\x7E")                                 # cmp edi, esi / jle rk
    mutant = CODE[:i + 2] + b"\xEB" + CODE[i + 3:]
    global CODE_RUN
    eng = _drifted(SL.HUD_BOX_NAT["box5b"], 40, 1)
    good = _run(40, HUD1, 0x45910D, eng)[1]["rect"]
    try:
        CODE_RUN = mutant
        bad = _run(40, HUD1, 0x45910D, eng)[1]["rect"]
    finally:
        CODE_RUN = CODE
    assert good == SL.hud_box_rects(40)["box5b"] and bad == SL.hud_box_rects(40)["box5a"]


@pytest.mark.parametrize("g", [22, 25, 40])
def test_scaling_shared_painters_clear_the_panel_the_engine_asked_for(g):
    left, right = SL.HUD_BOX_NAT["box5a"], SL.HUD_BOX_NAT["box5b"]
    for site in (0x45910D, 0x4564A7):
        _, a = _run(g, HUD1, site, _drifted(left, g, 1))
        _, b = _run(g, HUD1, site, _drifted(right, g, 1))
        assert a["rect"] == SL.hud_box_rects(g)["box5a"]
        assert b["rect"] == SL.hud_box_rects(g)["box5b"]


def test_scaling_unlisted_site_and_past_the_table_pass_the_engine_rect():
    eng = (1500, 182, 1813, 413)
    _, seen = _run(40, HUD1, 0x4588CF, eng)                         # InfoWin bare box: not in the table
    assert seen["rect"] == eng == SL.hud_boxframe_rect(0x4588CF, eng, 40)
    assert seen["prect"] == ENGINE_RECT
    eng = _drifted(SL.HUD_BOX_NAT["box3o"], 41, 0)
    _, seen = _run(41, HUD1, 0x4B4D73, eng)                          # g > 40: no table row
    assert seen["rect"] == eng == SL.hud_boxframe_rect(0x4B4D73, eng, 41)


@pytest.mark.parametrize("g,dest", [(16, HUD1), (12, HUD2), (40, 0x940824)])
def test_scaling_native_passthrough(g, dest):
    uc, seen = _run(g, dest, 0x45910D, (269, 73, 495, 165))
    assert not seen                                                 # hollow_flat never entered
    assert uc.reg_read(UC_X86_REG_EIP) in (NATIVE_RESUME, NATIVE_RESUME + 1)
    esp = uc.reg_read(UC_X86_REG_ESP)
    # displaced prologue replayed: push ecx/ebx/ebp/esi/edi below the caller's frame
    assert esp == SP0 + 4 - 20
    assert struct.unpack("<I", bytes(uc.mem_read(SP0, 4)))[0] == dest
