#!/usr/bin/env python
"""Assembler for the HUD panel rings after an HQ report (group report_close_ring_restore, 2026-12-25).

THE BUG (vanilla SMACX, at 1024x768 in the unmodified game too). While an HQ report (F2-F8, and the faction
dossier) is up, ReportIf_console_chrome 0x4A3D20 frames its four console panels on the HUD strip's canvas
(MainWin canvas 0x7AEC64) with Buffer_box_sprite(box set 0x78DA50) on ReportIf's copies of the strip's panel
rects: +0x20 left (MainWin +0xD80), +0x30 right (+0xD90), +0x40 the tab strip (+0xDB0, drawn from L - 7 under
its own clip) and +0x50 centre (+0xDA0).  Those frames sit ON the rect edge (inset 0).  Closing the report runs
ReportIf_activate(0) 0x4A41D0 (ReportIf vtbl 0x66D700 slot 0), which hides the report and puts nothing back on
the strip; the HUD then repaints with MainWin_tile_panels 0x45C290, which re-tiles each rect at inset 1 only
([L+1, R-1) x [T+1, B-1); DB0 from L).  The 1-px ring stays the report's frame colour until the game is left.
In SMAC's console2.pcx those pixels are the frame colour anyway, so the leftover only shows with SMACX's
console2_A.pcx art (gold / brown).  Green WHILE a report is open is the vanilla chrome and is kept.

MEASURED (tests/test_report_close_ring.py, the real chrome painter on the walked bake): what the report leaves
on the strip after the HUD's re-tile is exactly the 1-device-px ring of the four rects, at g = 16 (3,983 px,
the count the investigator measured in the stock game at 1024x768) and at every g above it: the scaled frame's
K-wide strokes reach in from the rect edge and every column / row past the first is inside the re-tile.  Law
scaling_laws.report_ring_segments.

THE FIX: a save-under in the console save-under's style (t_cr_snap / t_cr_tile_exit), restored at the owner's
own hide.  t_rr_status replaces ReportIf vtbl slot 0 (the only reference to ReportIf_activate: no E8 caller):
  on != 0  (the report opens or comes back): g_report_activate_guard 0x8A6240 == 0 (activate draws: a set guard
           makes it return at once) and nothing saved -> snapshot the ring of the four rects (ReportIf +0x20..+0x5F,
           read live, each clipped to the canvas) into a VirtualAlloc'd store, arm; then tail-jump to the native.
  on == 0  (the report hides): call the native, then -- armed, and the canvas still the size it was -- copy the
           ring back, disarm, and GraphicWin_soft_update each of the 16 one-pixel edges.  RET 4.
Every resolution, no g gate (vanilla's bug at 1024 too); a pixel copy, no scaling arithmetic.
Nesting: a screen opened from the report (its DATALINKS button, a base) pushes its mode, so the report's own
activate(0) runs first and restores the ring before that screen snapshots or draws (the console save-under's
t_cr_snap_dl then saves a clean column); coming back, the screen's on_mode(0) (t_cr_tile_exit) restores its own
column before ReportIf's activate(1) snapshots again.  One restore per snapshot.
Store: 8 * (canvas w + canvas h) bytes bounds four clipped rings; allocated once (again only if a bigger canvas
needs more).  Cells: g_rcr_buf, g_rcr_cap, g_rcr_armed, g_rcr_w, g_rcr_h, g_rcr_rects (the four rects as saved).
v2 (2026-12-25, harness: F4 / F7 left the ring green above 1024x768): v1 named the cells g_rr_*, and g_rr_w / g_rr_h
were already thunk_rail_bake's cells (the list bar's rail rect).  YAML kept the later declaration, so the rail bake --
which runs when F4's or F7's list bar slides in, above g = 16 only -- wrote the bar's size into the save-under's canvas
size and the hide skipped the restore as if the canvas had been resized.  Renamed g_rcr_*; tests/test_patches_yaml_keys.py
fails a key declared twice with different values.

Run:  py assemble_report_ring.py   -> prints the thunk bytes and the yaml to splice into patches.yaml
"""
from __future__ import annotations

import struct
import sys

from capstone import CS_ARCH_X86, CS_MODE_32, Cs
from keystone import KS_ARCH_X86, KS_MODE_32, Ks
import ks_guard  # noqa: F401  (keystone hex-misread guard, see ks_guard.py)

PCAVE2 = 0x00A0C000
GROUP = "report_close_ring_restore"

# pcave2 layout (cave_map.py 2026-12-25: 0x3CC30..0x3D000 free, between g_bw_tabrow_tbl and t_cw_s1)
CELLS = {"g_rcr_buf": (0x3CC40, 4), "g_rcr_cap": (0x3CC44, 4), "g_rcr_armed": (0x3CC48, 4), "g_rcr_w": (0x3CC4C, 4),
         "g_rcr_h": (0x3CC50, 4), "g_rcr_rects": (0x3CC60, 0x40)}
OFF_CODE, OFF_LIMIT = 0x3CD00, 0x3D000

# engine
REPORTIF_ACTIVATE = 0x4A41D0        # ReportIf_activate(this, on) thiscall RET 4 (Thinker ReportIf_on_status)
REPORTIF_VTBL0 = 0x66D700           # ReportIf vtbl slot 0 -> ReportIf_activate
GUARD = 0x8A6240                    # g_report_activate_guard
RI = 0x885F38                       # ReportIf; +0x20..+0x5F = the four panel rects (L, R, tab strip, centre)
RECTS_OFF, RECTS_N = 0x20, 4
MW = 0x7AE820                       # MainWin (GraphicWin)
CANVAS = 0x7AEC64                   # MainWin +0x444: the strip canvas (Buffer)
CANVAS_DATA, CANVAS_W, CANVAS_H, CANVAS_STRIDE = CANVAS + 0x54, CANVAS + 0x80, CANVAS + 0x84, CANVAS + 0x4A8
SOFT_UPDATE = 0x5D5720              # GraphicWin_soft_update(this; x, y, w, h) RET 0x10
IAT_VIRTUALALLOC = 0x669134

SITE_VA = REPORTIF_VTBL0
SITE_ORIG = struct.pack("<I", REPORTIF_ACTIVATE)


def va(name: str) -> int:
    return PCAVE2 + (CELLS[name][0] if name in CELLS else OFF_CODE)


def asm_status() -> str:
    """t_rr_status: thiscall(ecx = ReportIf; [esp+4] = on) RET 4, in ReportIf vtbl slot 0.
    rr_walk (ebp = 0 save / 1 restore, edi = store cursor, esi = rect) visits each saved rect's ring as rows
    T and B-1 over [L, R) and columns L and R-1 over [T+1, B-1), the second row / column only when it is not
    the first, each clipped to [0, w) x [0, h); rr_seg copies ecx bytes from canvas address eax, step edx."""
    buf, cap, armed, w, h, rects = (va(n) for n in ("g_rcr_buf", "g_rcr_cap", "g_rcr_armed", "g_rcr_w", "g_rcr_h",
                                                   "g_rcr_rects"))
    return f"""
    cmp dword ptr [esp+4], 0
    je rr_off
    cmp dword ptr [{GUARD:#x}], 0
    jne rr_native
    cmp dword ptr [{armed:#x}], 0
    jne rr_native
    pushad
    call rr_snap
    popad
rr_native:
    jmp {REPORTIF_ACTIVATE:#x}
rr_off:
    push 0
    call {REPORTIF_ACTIVATE:#x}
    cmp dword ptr [{armed:#x}], 0
    je rr_done
    pushad
    call rr_restore
    popad
rr_done:
    ret 4

rr_snap:
    cmp dword ptr [{CANVAS_DATA:#x}], 0
    je rr_snap_out
    mov eax, dword ptr [{CANVAS_W:#x}]
    mov edx, dword ptr [{CANVAS_H:#x}]
    neg edx
    test eax, eax
    jle rr_snap_out
    test edx, edx
    jle rr_snap_out
    mov dword ptr [{w:#x}], eax
    mov dword ptr [{h:#x}], edx
    add eax, edx
    shl eax, 3
    cmp eax, dword ptr [{cap:#x}]
    jbe rr_have
    push eax
    push 4
    push 0x3000
    push eax
    push 0
    call dword ptr [{IAT_VIRTUALALLOC:#x}]
    pop edx
    test eax, eax
    je rr_snap_out
    mov dword ptr [{buf:#x}], eax
    mov dword ptr [{cap:#x}], edx
rr_have:
    mov esi, {RI + RECTS_OFF:#x}
    mov edi, {rects:#x}
    mov ecx, {RECTS_N * 4}
    rep movsd dword ptr es:[edi], dword ptr [esi]
    xor ebp, ebp
    call rr_walk
    mov dword ptr [{armed:#x}], 1
rr_snap_out:
    ret

rr_restore:
    mov dword ptr [{armed:#x}], 0
    cmp dword ptr [{CANVAS_DATA:#x}], 0
    je rr_rest_out
    mov eax, dword ptr [{CANVAS_W:#x}]
    cmp eax, dword ptr [{w:#x}]
    jne rr_rest_out
    mov eax, dword ptr [{CANVAS_H:#x}]
    neg eax
    cmp eax, dword ptr [{h:#x}]
    jne rr_rest_out
    mov ebp, 1
    call rr_walk
    mov esi, {rects:#x}
    push {RECTS_N}
rr_su_loop:
    mov eax, dword ptr [esi]
    mov ebx, dword ptr [esi+8]
    sub ebx, eax
    jle rr_su_next
    mov edi, dword ptr [esi+0xC]
    sub edi, dword ptr [esi+4]
    jle rr_su_next
    push 1
    push ebx
    push dword ptr [esi+4]
    push eax
    mov ecx, {MW:#x}
    call {SOFT_UPDATE:#x}
    push 1
    push ebx
    mov eax, dword ptr [esi+0xC]
    dec eax
    push eax
    push dword ptr [esi]
    mov ecx, {MW:#x}
    call {SOFT_UPDATE:#x}
    push edi
    push 1
    push dword ptr [esi+4]
    push dword ptr [esi]
    mov ecx, {MW:#x}
    call {SOFT_UPDATE:#x}
    push edi
    push 1
    push dword ptr [esi+4]
    mov eax, dword ptr [esi+8]
    dec eax
    push eax
    mov ecx, {MW:#x}
    call {SOFT_UPDATE:#x}
rr_su_next:
    add esi, 0x10
    dec dword ptr [esp]
    jnz rr_su_loop
    pop eax
rr_rest_out:
    ret

rr_walk:
    mov edi, dword ptr [{buf:#x}]
    mov esi, {rects:#x}
    push {RECTS_N}
rr_w_loop:
    mov eax, dword ptr [esi+8]
    cmp eax, dword ptr [esi]
    jle rr_w_next
    mov eax, dword ptr [esi+0xC]
    cmp eax, dword ptr [esi+4]
    jle rr_w_next
    mov eax, dword ptr [esi+4]
    call rr_row
    mov eax, dword ptr [esi+0xC]
    dec eax
    cmp eax, dword ptr [esi+4]
    jle rr_w_left
    call rr_row
rr_w_left:
    mov eax, dword ptr [esi]
    call rr_col
    mov eax, dword ptr [esi+8]
    dec eax
    cmp eax, dword ptr [esi]
    jle rr_w_next
    call rr_col
rr_w_next:
    add esi, 0x10
    dec dword ptr [esp]
    jnz rr_w_loop
    pop eax
    ret

rr_row:
    test eax, eax
    jl rr_seg_out
    cmp eax, dword ptr [{h:#x}]
    jge rr_seg_out
    imul eax, dword ptr [{CANVAS_STRIDE:#x}]
    mov ecx, dword ptr [esi]
    test ecx, ecx
    jge rr_row_l
    xor ecx, ecx
rr_row_l:
    mov edx, dword ptr [esi+8]
    cmp edx, dword ptr [{w:#x}]
    jle rr_row_r
    mov edx, dword ptr [{w:#x}]
rr_row_r:
    sub edx, ecx
    jle rr_seg_out
    add eax, ecx
    add eax, dword ptr [{CANVAS_DATA:#x}]
    mov ecx, edx
    mov edx, 1
    jmp rr_seg

rr_col:
    test eax, eax
    jl rr_seg_out
    cmp eax, dword ptr [{w:#x}]
    jge rr_seg_out
    mov ecx, dword ptr [esi+4]
    inc ecx
    test ecx, ecx
    jge rr_col_t
    xor ecx, ecx
rr_col_t:
    mov edx, dword ptr [esi+0xC]
    dec edx
    cmp edx, dword ptr [{h:#x}]
    jle rr_col_b
    mov edx, dword ptr [{h:#x}]
rr_col_b:
    sub edx, ecx
    jle rr_seg_out
    imul ecx, dword ptr [{CANVAS_STRIDE:#x}]
    add eax, ecx
    add eax, dword ptr [{CANVAS_DATA:#x}]
    mov ecx, edx
    mov edx, dword ptr [{CANVAS_STRIDE:#x}]

rr_seg:
    test ebp, ebp
    jnz rr_seg_rest
rr_seg_save:
    mov bl, byte ptr [eax]
    mov byte ptr [edi], bl
    add eax, edx
    inc edi
    dec ecx
    jnz rr_seg_save
    ret
rr_seg_rest:
    mov bl, byte ptr [edi]
    mov byte ptr [eax], bl
    add eax, edx
    inc edi
    dec ecx
    jnz rr_seg_rest
rr_seg_out:
    ret
"""


def assemble() -> bytes:
    src = asm_status()
    assert ";" not in src                       # keystone reads ';' as a statement separator
    enc, _ = Ks(KS_ARCH_X86, KS_MODE_32).asm(src, va("t_rr_status"))
    b = bytes(enc)
    assert sum(i.size for i in Cs(CS_ARCH_X86, CS_MODE_32).disasm(b, va("t_rr_status"))) == len(b), "disasm gap"
    assert OFF_CODE + len(b) <= OFF_LIMIT, f"t_rr_status: {len(b)} B past the slot"
    return b


def templatize(b: bytes) -> str:
    """yaml hex: the cells as {abs32:}; engine VAs literal (the thunk's offset is fixed)."""
    import assemble_se as SE
    return SE.templatize(b, va("t_rr_status"), {va(n): n for n in CELLS})


def hx(b: bytes) -> str:
    return " ".join(f"{x:02X}" for x in b)


def main() -> int:
    b = assemble()
    print(f"t_rr_status @ pcave2+{OFF_CODE:#x} (VA {va('t_rr_status'):#x}) = {len(b)} bytes")
    print("\n# symbols")
    for n, (off, size) in CELLS.items():
        print(f"  {n}:{' ' * (30 - len(n))}{{ cave: pcave2, offset: {off:#x}, size: {size:#x} }}")
    print(f"  t_rr_status:{' ' * 19}{{ cave: pcave2, offset: {OFF_CODE:#x} }}   # {len(b)}B {GROUP}")
    print("\n# pcave2 contents")
    print(f"      - id: t_rr_status\n        offset: {OFF_CODE:#x}\n        bytes: \"{templatize(b)}\"")
    print("\n# site")
    print(f"  ReportIf_vtbl.on_status_ring @{SITE_VA:#x}  orig {hx(SITE_ORIG)}  -> {{abs32:t_rr_status}}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
