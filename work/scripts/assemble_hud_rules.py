#!/usr/bin/env python
"""Assembler for the console's gold rules (group hud_backdrop_stripes, 2026-12-28; laws scaling_laws.hud_rule_bands /
hud_rule_axis / hud_rule_ops / hud_rule_band_restore).

THE DEFECT (ours, above native scale; owner 2026-12-28, HUD border audit P2 - P7, P11).  console2_A.pcx frames the
console panels with 1-px gold rules (15 / 139).  The strip is the GDI stretch of the pcx (centre NN rows, the mirror
column map), so a rule came out 1, 2 or 3 px by texel phase (4K: the left panel's outer rule 3 px, the right's 1 px),
and MainWin_tile_panels' tile covered all but the 1-px ring line of every rule on a panel ring (the side panels' tops,
the centre console's top, the unit row's top and bottom, the left panel's bottom, the right panel's right edge) -- so
they stayed 1 px at every g; the rules' 15 / 139 alternation along x was NN-banded; at g = 17 the unit row's top rule
was gone.  (1.0.4 had all of it; t_hb_ring, 2026-12-26 / 27, put lost ring rules back at 1 px.)

THE FIX: every gold rule is K = stroke_width(g) device px, flush against the panel it frames (hud_rule_bands), the
backdrop's other texels moved at most one px to make room, none lost (hud_rule_axis), the H rules' dither on the
stripe law along x; the tile no longer hides a ring rule's inner lines.
  t_hb_rules  replaces t_hb_ring at MainWin_build's backdrop stretch (Buffer_copy_3 @0x459F65, RET 0x24) and wraps
              t_hb_mirror: g <= 16 -> t_hb_mirror with the stack untouched; else t_hb_mirror (the engine stretch, the
              stripe-law restripe, the mirror copy), then -- if it returned 0, the dest is the strip canvas, both rects
              are the whole pcx / strip at the origin, the clip is the whole strip and the live seeds are the ones the
              table was built for -- hud_rule_ops from g_hb_rules_tbl's row for g: the moved rows drawn again from the
              pcx (the stretch's column map in closed form, hud_backdrop_col_of; a vertical dither texel on the stripe
              law of its dest row, its pair top from the dest colour table as t_hb_col orders it), the moved columns
              copied, the H rules' bands regenerated (pair top on stripe_top(x) columns).
  t_hb_band   MainWin_tile_panels' epilogue (0x45C38D: pop edi / pop esi / pop ebp / ret 4, replaced by push / ret):
              at g >= 25 (K = 2) and this == MainWin, hud_rule_band_restore: each ring rule's K - 1 inward lines :=
              its ring line over the tiled span, cut to the canvas clip (the tab strip only without a big-centre
              screen, g_big == 0); then the epilogue.
g_hb_rules_tbl: one 0x100-byte row per g = 17 .. 40 (TBL_ROW): u16 strip w, u16 strip h, u8 row ops, u8 column ops,
u8 rects, u8 0, the 16 seed dwords MainWin +0xD80 .. +0xDBC as u16 (L, R, C, S rects in memory order), then the row
ops (u16 y, u16 pcx row), the column copies (u16 src, u16 dst, u16 y0, u16 y1: over rows [y0, y1)) and the rects
(u16 x0, y0, x1, y1, m: m = 1 takes the stripe phase from w - 1 - x, the right member of an H mirror pair).  Each row is the
law's output for that g (hud_rule_ops of the law's seeds, hud_seed_scaled): the thunk only interprets it.

Run:  py assemble_hud_rules.py   -> the bytes and the yaml to splice into patches.yaml
"""
from __future__ import annotations

import os
import struct
import sys

sys.path.insert(0, os.path.dirname(__file__))
import assemble_se as SE  # noqa: E402
import scaling_laws as SL  # noqa: E402

PCAVE2 = 0x00A0C000
assert PCAVE2 == SE.PCAVE2
GROUP = "hud_backdrop_stripes"

# pcave2 placement: this group's own region, 0x48000..0x49FFF (pcave2 grown 0x49000 -> 0x4A000, 2026-12-28; the old
# t_hb_ring region 0x48000..0x48FFF is reused).
REGION = (0x48000, 0x4A000)
TBL_OFF, TBL_ROW = 0x48000, 0x100
G_LO, G_HI = SL.NATIVE_G + 1, SL.G_MAX
TBL_SIZE = TBL_ROW * (G_HI - G_LO + 1)
OFF_RULES = TBL_OFF + TBL_SIZE                       # 0x49800
OFF_BAND, OFF_LIMIT = 0x49D00, 0x4A000
SEED0, NSEED = 0xD80, 16                             # MainWin +0xD80 .. +0xDBC: L (D80), R (D90), C (DA0), S (DB0)
ROWS_AT = 8 + 2 * NSEED

G = 0x00668740                      # g_popup_scale_num
MW = 0x007AE820                     # MainWin
CANVAS = MW + 0x444                 # the strip canvas (Buffer): clip +0x20.., data +0x54, W +0x80, H +0x84 (negative),
                                    # colour table +0xA4 (RGBQUAD), stride +0x4A8
G_BIG = 0x007D3930                  # nonzero while a big-centre screen is up (tile_panels tiles DD0 / DC0)
EPILOGUE = 0x0045C38D               # MainWin_tile_panels: pop edi; pop esi; pop ebp; ret 4
EPILOGUE_ORIG = bytes.fromhex("5F5E5DC20400")
KEY = 9                             # column_dither_marks' key (the console pcx's panel black)
NATW, NATH = SL.HUD_STRIP_NATIVE_W, SL.CONSOLE_STRIP_NATIVE_H


def law_seeds(g: int) -> dict:
    return {k: tuple(SL.hud_seed_scaled(SL.HUD_PANEL_FIELDS[k] + 4 * i, v, g) for i, v in enumerate(SL.HUD_PANEL_NAT[k]))
            for k in SL.HUD_PANEL_KINDS}


def seed_words(sd: dict) -> list:
    """The 16 seed dwords in MainWin memory order +0xD80 .. +0xDBC."""
    by_field = {SL.HUD_PANEL_FIELDS[k]: sd[k] for k in SL.HUD_PANEL_KINDS}
    return [v for f in sorted(by_field) for v in by_field[f]]


def table_row(g: int) -> bytes:
    sd = law_seeds(g)
    rows, cols, rects = SL.hud_rule_ops(g, sd)
    w, h = SL.hud_strip_w(g), SL.popup_scale_floor(NATH, g)
    out = struct.pack("<HHBBBB", w, h, len(rows), len(cols), len(rects), 0)
    out += struct.pack(f"<{NSEED}H", *seed_words(sd))
    out += b"".join(struct.pack("<HH", y, r) for y, r in rows)
    out += b"".join(struct.pack("<4H", *c) for c in cols)
    out += b"".join(struct.pack("<5H", *rc) for rc in rects)
    assert len(out) <= TBL_ROW, (g, len(out))
    return out + bytes(TBL_ROW - len(out))


def table() -> bytes:
    out = b"".join(table_row(g) for g in range(G_LO, G_HI + 1))
    assert len(out) == TBL_SIZE
    return out


def tbl_va() -> int:
    return PCAVE2 + TBL_OFF


# NO comments inside the asm text (keystone reads ';' as a statement separator); the notes live here.
#
# t_hb_rules.  Entry: ecx = src Buffer*, [esp] ret, +4 dst Buffer* .. +0x24 dstH.  After `push ecx` the nine args sit
# at +8..+0x28, so nine `push [esp+0x28]` re-push them; t_hb_mirror pops them (RET 0x24).  pushad keeps eax (the
# copy's result) and every register.  Frame: ebp = esp after pushad -> +0x24 dst, +0x28 srcX, +0x2C srcY, +0x30 srcW,
# +0x34 srcH, +0x38 dstX, +0x3C dstY, +0x40 dstW, +0x44 dstH.  Locals: -4 the table row, -8 P, -0xC b (the first
# column of texel 511: (1022 w + 1023) >> 11), -0x10 w, -0x14 the first middle column holding texel 512
# (b + (w - 2b + 1) / 2), -0x18 dest row base, -0x1C y, -0x20 pcx row r, -0x24 last c, -0x28 last pixel, -0x2C top,
# -0x30 mate, -0x34 loop count, -0x38 cursor.  esi = src Buffer, edi = dst Buffer.
#   rs_col (eax = x -> eax = c): hud_backdrop_col_of; clobbers edx.
#   rs_pix (eax = c, ecx = r -> al = the pixel for dest row [ebp-0x1C]): the texel (r, c) of the pcx, a marked one
#     (the last window A,B,A,B of the column starting in [r - 3, r] with 4 rows left: column_dither_marks) as the
#     pair's top where stripe_top(y), the other member below; clobbers ebx, ecx, edx.
#   rs_ptop (al, dl -> al): pair_top_by_colour on the dst colour table (t_hb_col's key order); keeps ecx.
def asm_rules(mirror_va: int, period_va: int) -> str:
    return f"""
    cmp dword ptr [{G:#x}], 16
    jg rs_scaled
    push {mirror_va:#x}
    ret
rs_scaled:
    push ecx
    push dword ptr [esp+0x28]
    push dword ptr [esp+0x28]
    push dword ptr [esp+0x28]
    push dword ptr [esp+0x28]
    push dword ptr [esp+0x28]
    push dword ptr [esp+0x28]
    push dword ptr [esp+0x28]
    push dword ptr [esp+0x28]
    push dword ptr [esp+0x28]
    mov eax, {mirror_va:#x}
    call eax
    pop ecx
    pushad
    mov ebp, esp
    sub esp, 0x40
    test eax, eax
    jne rs_out
    mov esi, ecx
    mov edi, dword ptr [ebp+0x24]
    cmp edi, {CANVAS:#x}
    jne rs_out
    test esi, esi
    je rs_out
    mov eax, dword ptr [ebp+0x28]
    or eax, dword ptr [ebp+0x2C]
    or eax, dword ptr [ebp+0x38]
    or eax, dword ptr [ebp+0x3C]
    or eax, dword ptr [edi+0x20]
    or eax, dword ptr [edi+0x24]
    jne rs_out
    cmp dword ptr [ebp+0x30], {NATW}
    jne rs_out
    cmp dword ptr [ebp+0x34], {NATH}
    jne rs_out
    cmp dword ptr [esi+0x80], {NATW}
    jl rs_out
    mov eax, dword ptr [esi+0x84]
    neg eax
    cmp eax, {NATH}
    jl rs_out
    cmp dword ptr [esi+0x54], 0
    je rs_out
    cmp dword ptr [edi+0x54], 0
    je rs_out
    mov eax, dword ptr [{G:#x}]
    sub eax, {G_LO}
    cmp eax, {G_HI - G_LO}
    ja rs_out
    shl eax, 8
    add eax, {tbl_va():#x}
    mov ebx, eax
    mov dword ptr [ebp-4], ebx
    movzx eax, word ptr [ebx]
    cmp eax, dword ptr [ebp+0x40]
    jne rs_out
    cmp eax, dword ptr [edi+0x80]
    jne rs_out
    cmp eax, dword ptr [edi+0x28]
    jne rs_out
    mov dword ptr [ebp-0x10], eax
    movzx eax, word ptr [ebx+2]
    cmp eax, dword ptr [ebp+0x44]
    jne rs_out
    cmp eax, dword ptr [edi+0x2C]
    jne rs_out
    mov edx, dword ptr [edi+0x84]
    neg edx
    cmp eax, edx
    jne rs_out
    xor ecx, ecx
rs_seed:
    movzx eax, word ptr [ebx+ecx*2+8]
    cmp eax, dword ptr [ecx*4+{MW + SEED0:#x}]
    jne rs_out
    inc ecx
    cmp ecx, {NSEED}
    jl rs_seed
    mov eax, dword ptr [{period_va:#x}]
    cmp eax, 2
    jl rs_out
    mov dword ptr [ebp-8], eax
    mov eax, dword ptr [ebp-0x10]
    imul eax, eax, {2 * (NATW // 2 - 1)}
    add eax, {NATW - 1}
    sar eax, 11
    mov dword ptr [ebp-0xC], eax
    mov edx, dword ptr [ebp-0x10]
    sub edx, eax
    sub edx, eax
    inc edx
    sar edx, 1
    add eax, edx
    mov dword ptr [ebp-0x14], eax
    mov al, {SL.HUD_GOLD_PAIR[0]}
    mov dl, {SL.HUD_GOLD_PAIR[1]}
    call rs_ptop
    movzx eax, al
    mov dword ptr [ebp-0x2C], eax
    xor eax, {SL.HUD_GOLD_PAIR[0] ^ SL.HUD_GOLD_PAIR[1]}
    mov dword ptr [ebp-0x30], eax
    mov ebx, dword ptr [ebp-4]
    movzx eax, byte ptr [ebx+4]
    mov dword ptr [ebp-0x34], eax
    lea eax, [ebx+{ROWS_AT}]
    mov dword ptr [ebp-0x38], eax
rs_rowop:
    cmp dword ptr [ebp-0x34], 0
    je rs_rows_done
    mov ebx, dword ptr [ebp-0x38]
    movzx eax, word ptr [ebx]
    mov dword ptr [ebp-0x1C], eax
    imul eax, dword ptr [edi+0x4A8]
    add eax, dword ptr [edi+0x54]
    mov dword ptr [ebp-0x18], eax
    movzx eax, word ptr [ebx+2]
    mov dword ptr [ebp-0x20], eax
    or dword ptr [ebp-0x24], -1
    push edi
    xor edi, edi
rs_x:
    cmp edi, dword ptr [ebp-0x10]
    jge rs_x_done
    mov eax, edi
    call rs_col
    cmp eax, dword ptr [ebp-0x24]
    je rs_x_same
    mov dword ptr [ebp-0x24], eax
    mov ecx, dword ptr [ebp-0x20]
    call rs_pix
    movzx eax, al
    mov dword ptr [ebp-0x28], eax
rs_x_same:
    mov eax, dword ptr [ebp-0x28]
    mov edx, dword ptr [ebp-0x18]
    mov byte ptr [edx+edi], al
    inc edi
    jmp rs_x
rs_x_done:
    pop edi
    add dword ptr [ebp-0x38], 4
    dec dword ptr [ebp-0x34]
    jmp rs_rowop
rs_rows_done:
    mov ebx, dword ptr [ebp-4]
    movzx eax, byte ptr [ebx+5]
    mov dword ptr [ebp-0x34], eax
rs_colop:
    cmp dword ptr [ebp-0x34], 0
    je rs_cols_done
    mov ebx, dword ptr [ebp-0x38]
    movzx eax, word ptr [ebx+4]
    imul eax, dword ptr [edi+0x4A8]
    add eax, dword ptr [edi+0x54]
    movzx ecx, word ptr [ebx]
    movzx edx, word ptr [ebx+2]
    add ecx, eax
    add edx, eax
    movzx eax, word ptr [ebx+6]
    movzx ebx, word ptr [ebx+4]
    sub eax, ebx
    mov ebx, eax
    test ebx, ebx
    jle rs_cy_done
rs_cy:
    mov al, byte ptr [ecx]
    mov byte ptr [edx], al
    add ecx, dword ptr [edi+0x4A8]
    add edx, dword ptr [edi+0x4A8]
    dec ebx
    jnz rs_cy
rs_cy_done:
    add dword ptr [ebp-0x38], 8
    dec dword ptr [ebp-0x34]
    jmp rs_colop
rs_cols_done:
    mov ebx, dword ptr [ebp-4]
    movzx eax, byte ptr [ebx+6]
    mov dword ptr [ebp-0x34], eax
rs_rectop:
    cmp dword ptr [ebp-0x34], 0
    je rs_out
    mov ebx, dword ptr [ebp-0x38]
    movzx ecx, word ptr [ebx]
rs_rx:
    movzx eax, word ptr [ebx+4]
    cmp ecx, eax
    jge rs_rx_done
    mov eax, ecx
    cmp word ptr [ebx+8], 0
    je rs_rnm
    mov eax, dword ptr [ebp-0x10]
    dec eax
    sub eax, ecx
rs_rnm:
    xor edx, edx
    div dword ptr [ebp-8]
    add edx, edx
    mov eax, dword ptr [ebp-0x2C]
    cmp edx, dword ptr [ebp-8]
    jl rs_rtop
    mov eax, dword ptr [ebp-0x30]
rs_rtop:
    movzx edx, word ptr [ebx+2]
rs_ry:
    movzx esi, word ptr [ebx+6]
    cmp edx, esi
    jge rs_ry_done
    mov esi, edx
    imul esi, dword ptr [edi+0x4A8]
    add esi, dword ptr [edi+0x54]
    mov byte ptr [esi+ecx], al
    inc edx
    jmp rs_ry
rs_ry_done:
    inc ecx
    jmp rs_rx
rs_rx_done:
    add dword ptr [ebp-0x38], 10
    dec dword ptr [ebp-0x34]
    jmp rs_rectop
rs_out:
    mov esp, ebp
    popad
    ret 0x24

rs_col:
    cmp eax, dword ptr [ebp-0xC]
    jl rs_col_left
    mov edx, dword ptr [ebp-0x10]
    sub edx, dword ptr [ebp-0xC]
    cmp eax, edx
    jge rs_col_right
    cmp eax, dword ptr [ebp-0x14]
    mov eax, {NATW // 2 - 1}
    jl rs_col_ret
    inc eax
rs_col_ret:
    ret
rs_col_left:
    lea eax, [eax*2+1]
    shl eax, 9
    xor edx, edx
    div dword ptr [ebp-0x10]
    ret
rs_col_right:
    mov edx, dword ptr [ebp-0x10]
    sub edx, eax
    lea eax, [edx*2-1]
    shl eax, 9
    xor edx, edx
    div dword ptr [ebp-0x10]
    neg eax
    add eax, {NATW - 1}
    ret

rs_pix:
    push esi
    push edi
    mov edi, dword ptr [esi+0x4A8]
    mov esi, dword ptr [esi+0x54]
    add esi, eax
    mov eax, ecx
    imul eax, edi
    movzx edx, byte ptr [esi+eax]
    push edx
    mov ebx, ecx
rs_win:
    mov eax, ecx
    sub eax, ebx
    cmp eax, 3
    jg rs_plain
    test ebx, ebx
    js rs_plain
    cmp ebx, {NATH - 4}
    jg rs_win_next
    mov eax, ebx
    imul eax, edi
    add eax, esi
    mov dl, byte ptr [eax]
    mov dh, byte ptr [eax+edi]
    cmp dl, dh
    je rs_win_next
    cmp dl, {KEY}
    je rs_win_next
    cmp dh, {KEY}
    je rs_win_next
    cmp dl, byte ptr [eax+edi*2]
    jne rs_win_next
    add eax, edi
    cmp dh, byte ptr [eax+edi*2]
    jne rs_win_next
    mov al, dl
    mov dl, dh
    mov bl, al
    xor bl, dl
    push ebx
    mov edi, dword ptr [ebp+0x24]
    call rs_ptop
    pop ebx
    mov edx, dword ptr [ebp-0x1C]
    push eax
    mov eax, edx
    xor edx, edx
    div dword ptr [ebp-8]
    add edx, edx
    pop eax
    cmp edx, dword ptr [ebp-8]
    jl rs_pix_out
    xor al, bl
    jmp rs_pix_out
rs_win_next:
    dec ebx
    jmp rs_win
rs_plain:
    mov eax, dword ptr [esp]
rs_pix_out:
    pop edx
    pop edi
    pop esi
    ret

rs_ptop:
    push ecx
    push ebx
    push esi
    movzx ebx, al
    movzx esi, dl
    call rs_pk
    push eax
    xchg ebx, esi
    call rs_pk
    pop ecx
    cmp ecx, eax
    mov eax, esi
    jae rs_ptop_a
    mov eax, ebx
rs_ptop_a:
    pop esi
    pop ebx
    pop ecx
    ret
rs_pk:
    lea ecx, [edi+ebx*4+0xA4]
    movzx eax, byte ptr [ecx]
    movzx edx, byte ptr [ecx+1]
    cmp eax, edx
    jae rs_pk1
    mov eax, edx
rs_pk1:
    movzx edx, byte ptr [ecx+2]
    cmp eax, edx
    jae rs_pk2
    mov eax, edx
rs_pk2:
    shl eax, 20
    movzx edx, byte ptr [ecx]
    shl edx, 8
    add eax, edx
    movzx edx, byte ptr [ecx+1]
    shl edx, 8
    add eax, edx
    movzx edx, byte ptr [ecx+2]
    shl edx, 8
    add eax, edx
    mov edx, 255
    sub edx, ebx
    add eax, edx
    ret
"""


# t_hb_band: entered by `push t_hb_band; ret` at MainWin_tile_panels 0x45C38D, the function's own frame live (ebp),
# edi = this + 0xD90 (0x45C35D), esi dead; it ends with the replaced epilogue pop edi / pop esi / pop ebp / ret 4.
# Locals after pushad: [esp] the copy count, ebp-free (ebp still the host's frame, unused).
#   hb_row (ecx = src row, edx = dst row, eax = x0, ebx = x1): copy canvas row src onto dst over [x0, x1) cut to the
#     canvas clip and the canvas, a pixel only where the source holds a gold pair member (eax clobbered).
#   The rows, hud_rule_band_restore's order: L (top, bottom), R (top), S (top, bottom; not with a big-centre screen
#   up), C (top).  K - 1 = 1 inward line (K = 2 at every g 25 .. 40).
def band_shape_problems() -> list:
    """t_hb_band hardcodes hud_rule_band_restore's shape at every g 25..40: K = 2, one line per ring rule in the order
    L top, L bottom, R top, S top, S bottom, C top; every row over its panel's tiled span, the unit row's top from
    L.r (past the left panel's tile and right ring column)."""
    out = []
    for g in range(G_LO, G_HI + 1):
        sd = law_seeds(g)
        L, R, S, C = (sd[k] for k in SL.HUD_PANEL_KINDS)
        K = SL.stroke_width(g)
        want = [] if K < 2 else [
            (True, L[1], L[1] + 1, L[0] + 1, L[2] - 1), (True, L[3] - 1, L[3] - 2, L[0] + 1, L[2] - 1),
            (True, R[1], R[1] + 1, R[0] + 1, R[2] - 1), (True, S[1], S[1] + 1, L[2], S[2] - 1),
            (True, S[3] - 1, S[3] - 2, S[0], S[2] - 1), (True, C[1], C[1] + 1, C[0] + 1, C[2] - 1)]
        if K > 2 or SL.hud_rule_band_restore(sd, g) != want:
            out.append(g)
    return out


def asm_band() -> str:
    assert not band_shape_problems() and SL.stroke_width(24) == 1
    L, R, C, S = (MW + SL.HUD_PANEL_FIELDS[k] for k in ("L", "R", "C", "S"))
    return f"""
    cmp dword ptr [{G:#x}], 25
    jl hb_done
    cmp dword ptr [{G:#x}], {G_HI}
    jg hb_done
    cmp edi, {MW + 0xD90:#x}
    jne hb_done
    pushad
    mov ecx, dword ptr [{L + 4:#x}]
    lea edx, [ecx+1]
    mov eax, dword ptr [{L:#x}]
    inc eax
    mov ebx, dword ptr [{L + 8:#x}]
    dec ebx
    call hb_row
    mov ecx, dword ptr [{L + 0xC:#x}]
    dec ecx
    lea edx, [ecx-1]
    mov eax, dword ptr [{L:#x}]
    inc eax
    mov ebx, dword ptr [{L + 8:#x}]
    dec ebx
    call hb_row
    mov ecx, dword ptr [{R + 4:#x}]
    lea edx, [ecx+1]
    mov eax, dword ptr [{R:#x}]
    inc eax
    mov ebx, dword ptr [{R + 8:#x}]
    dec ebx
    call hb_row
    cmp dword ptr [{G_BIG:#x}], 0
    jne hb_nos
    mov eax, dword ptr [{L + 8:#x}]
    mov ecx, dword ptr [{S + 4:#x}]
    lea edx, [ecx+1]
    mov ebx, dword ptr [{S + 8:#x}]
    dec ebx
    call hb_row
    mov ecx, dword ptr [{S + 0xC:#x}]
    dec ecx
    lea edx, [ecx-1]
    mov eax, dword ptr [{S:#x}]
    mov ebx, dword ptr [{S + 8:#x}]
    dec ebx
    call hb_row
hb_nos:
    mov ecx, dword ptr [{C + 4:#x}]
    lea edx, [ecx+1]
    mov eax, dword ptr [{C:#x}]
    inc eax
    mov ebx, dword ptr [{C + 8:#x}]
    dec ebx
    call hb_row
    popad
hb_done:
    pop edi
    pop esi
    pop ebp
    ret 4

hb_row:
    mov esi, {CANVAS:#x}
    mov edi, dword ptr [esi+0x84]
    neg edi
    test ecx, ecx
    js hb_ret
    cmp ecx, edi
    jge hb_ret
    cmp edx, dword ptr [esi+0x24]
    jl hb_ret
    cmp edx, dword ptr [esi+0x2C]
    jge hb_ret
    test edx, edx
    js hb_ret
    cmp edx, edi
    jge hb_ret
    cmp eax, dword ptr [esi+0x20]
    jge hb_r0
    mov eax, dword ptr [esi+0x20]
hb_r0:
    test eax, eax
    jns hb_r1
    xor eax, eax
hb_r1:
    cmp ebx, dword ptr [esi+0x28]
    jle hb_r2
    mov ebx, dword ptr [esi+0x28]
hb_r2:
    cmp ebx, dword ptr [esi+0x80]
    jle hb_r3
    mov ebx, dword ptr [esi+0x80]
hb_r3:
    sub ebx, eax
    jle hb_ret
    mov edi, dword ptr [esi+0x4A8]
    imul ecx, edi
    imul edx, edi
    mov esi, dword ptr [esi+0x54]
    test esi, esi
    je hb_ret
    add esi, eax
    lea edi, [esi+edx]
    add esi, ecx
    mov ecx, ebx
hb_rl:
    mov al, byte ptr [esi]
    cmp al, {SL.HUD_GOLD_PAIR[0]}
    je hb_rc
    cmp al, {SL.HUD_GOLD_PAIR[1]}
    jne hb_rn
hb_rc:
    mov byte ptr [edi], al
hb_rn:
    inc esi
    inc edi
    dec ecx
    jnz hb_rl
hb_ret:
    ret

"""


def _symtab() -> dict:
    import apply_patches as ap
    from pathlib import Path
    _s, _g, caves, symbols = ap.load_patches(Path(ap.DEFAULT_PATCHES))
    return ap.build_symbol_table(symbols, caves)


def mirror_va() -> int:
    return _symtab()["t_hb_mirror"]


def period_va() -> int:
    return _symtab()["g_stripe_period"]


def assemble_rules(mva: int | None = None, pva: int | None = None) -> bytes:
    mva = mva if mva is not None else mirror_va()
    pva = pva if pva is not None else period_va()
    src = asm_rules(mva, pva)
    assert ";" not in src
    b = SE.assemble(src, PCAVE2 + OFF_RULES)
    assert OFF_RULES + len(b) <= OFF_BAND, f"t_hb_rules: {len(b)} B past its slot"
    return b


def assemble_band() -> bytes:
    src = asm_band()
    assert ";" not in src
    b = SE.assemble(src, PCAVE2 + OFF_BAND)
    assert OFF_BAND + len(b) <= OFF_LIMIT, f"t_hb_band: {len(b)} B past its slot"
    return b


def templatize_rules(b: bytes, mva: int, pva: int) -> str:
    return SE.templatize(b, PCAVE2 + OFF_RULES, {tbl_va(): "g_hb_rules_tbl", mva: "t_hb_mirror",
                                                  pva: "g_stripe_period"})


def templatize_band(b: bytes) -> str:
    return SE.templatize(b, PCAVE2 + OFF_BAND, {})


def hx(b: bytes) -> str:
    return " ".join(f"{x:02X}" for x in b)


def main() -> int:
    mva, pva = mirror_va(), period_va()
    rb, bb = assemble_rules(mva, pva), assemble_band()
    print(f"; t_hb_rules @ pcave2+{OFF_RULES:#x} = {len(rb)} B; t_hb_band @ pcave2+{OFF_BAND:#x} = {len(bb)} B")
    print("\n# symbols")
    print(f"  g_hb_rules_tbl:                {{ cave: pcave2, offset: {TBL_OFF:#x}, size: {TBL_SIZE:#x} }}")
    print(f"  t_hb_rules:                    {{ cave: pcave2, offset: {OFF_RULES:#x} }}   # {len(rb)}B")
    print(f"  t_hb_band:                     {{ cave: pcave2, offset: {OFF_BAND:#x} }}   # {len(bb)}B")
    print("\n# pcave2 contents")
    print(f"      - id: g_hb_rules_tbl\n        offset: {TBL_OFF:#x}\n        bytes: \"{hx(table())}\"")
    print(f"      - id: t_hb_rules\n        offset: {OFF_RULES:#x}\n        bytes: \"{templatize_rules(rb, mva, pva)}\"")
    print(f"      - id: t_hb_band\n        offset: {OFF_BAND:#x}\n        bytes: \"{templatize_band(bb)}\"")
    print(f"\n# site MainWin_tile_panels.epilogue @{EPILOGUE:#x}: 68 {{abs32:t_hb_band}} C3 (was {hx(EPILOGUE_ORIG)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
