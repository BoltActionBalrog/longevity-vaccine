#!/usr/bin/env python
"""Assembler for the HUD console's box frames, MENU / COMMLINK plates and unit-row arrows (2026-12-28, the HUD
border audit's second group: P8, P9, P10, P12; laws scaling_laws.hud_box_rects / hud_plate_rects /
hud_unit_arrow_edges, table scaling_laws.hud_box_table).

THE DEFECTS (all in 1.0.4; PRACX and Thinker identical):
  P8  every box frame sat closer to its panel's right / bottom than to its left / top: each edge was fl(n g/16) on its
      own grid and drawn by the INCLUSIVE renderer, so the right / bottom stroke landed one px past the NN image of
      vanilla's r - 1 / b - 1 (4K ring -> stroke channels 9 / 8; 1920x1080 5 / 3 in the left panel).
  P9  an outer frame and its inner, floored apart, put the 2-px channel between them at different widths per side
      (4K box 3 5 / 6, box 9 T / B 6 / 5).
  P10 the MENU / COMMLINK band sat off-centre in its black slot at fractional g: the window was its seed's floor image
      and the 2D zoom's CEIL inverse recovered 15 rows / 107 columns for the 14 x 106 face (a key row under the band, a
      black sliver right of COMMLINK).
  P12 the unit row's left scroll arrow covered the inner box-6 stroke's second column at g = 30 (its x came from the
      outer frame's seed + s(4)).

THE FIX: one per-g table, g_hud_box_tbl, holds every rect the laws give (scaling_laws.hud_box_table: one block of
HUD_BOX_TABLE_ROWS rows of four int16 per g = 17..40); the thunks only read it.
  thunk_hud_boxframe v5 (in place @0x5740): Buffer_box_sprite's entry detour for the HUD canvases -- a listed site
      (g_hud_nat_table v5 = (return VA, row) pairs, scaling_laws.HUD_BOX_SITE_ROW) draws its row's rect; box5a's shared
      painters take box5b when the engine rect lies right of the column split (law hud_boxframe_rect); an unlisted
      site, g <= 16 or g > 40: the engine rect, as v4.  The rect still lands in g_hud_rect (the box-6 cell ring
      reads it) and in g_faction_scratch_rect with g_fc_exact for the exact-fill enlarge.
  t_hud_plates: thunk_hud_seedscale's chain (seedscale -> t_hud_btnpair -> t_hud_plates -> t_hud_mi_square): g > 16
      -> MainWin +0xA5C..+0xA7B := the MENU / COMMLINK rows (half-open windows, law hud_plate_rects).
  t_hud_plate_pin: t_btn_nath_pin's tail (was push 0x607E85): the 2D zoom armed (g_btn_pending == 1, g > 16) on MENU
      / COMMLINK -> their face renders at its native 106 x 14 (g_btn_nativeW / H, [esi+0x4C4] / [esi+0x4C8]),
      whatever the window; then push 0x607E85.
  thunk_hud_arrowseeds v2 (RELOCATED from 0xECD0, 166 B, slot zeroed): the v1 block cut, plus at 17 <= g <= 40
      arrow 8's left (+0xAAC) and arrow 10's right edge (-> +0xACC = it - the scaled sprite width) from the arrows row
      (law hud_unit_arrow_edges: the tips on box 6's inner strokes).  g <= 16: v1's arithmetic (vanilla).
pcave2 placement: the W3A region's free tail 0x38100..0x38FFF (cave_map: free after t_ed_redchain, 0x380BB).

Run:  py assemble_hud_box_frames.py          -> the bytes / yaml for every entry, checked against patches.yaml
      py assemble_hud_box_frames.py --write  -> also splice them into patches.yaml (CRLF kept)
"""
from __future__ import annotations

import os
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
import assemble_se as SE  # noqa: E402
import scaling_laws as SL  # noqa: E402

PCAVE2 = 0x00A0C000
assert PCAVE2 == SE.PCAVE2
MAINWIN = 0x7AE820
G_VA = 0x668740                                   # g_popup_scale_num
HUD1, HUD2 = 0x7AEC64, 0x8C59AC                   # the strip canvas, the StatusWin canvas (v4's dest gate)
NATIVE_RESUME_BOX = 0x5E2DD8                      # Buffer_box_sprite past its 5-byte prologue
FLATBTN_RESUME = 0x607E85                         # FlatButton_content_draw past the shrink detour

TBL_OFF = 0x38100
G_LO, G_HI = SL.HUD_BOX_G_RANGE
NROWS = len(SL.HUD_BOX_TABLE_ROWS)
ROW_BYTES = SL.HUD_BOX_TABLE_ROW_BYTES
G_BYTES = NROWS * ROW_BYTES
TBL_SIZE = G_BYTES * (G_HI - G_LO + 1)
REGION_END = 0x39000                              # t_rsb_cmap starts here
SITES_OFF, SITES_LIMIT = 0x5600, 0x5720           # g_hud_nat_table (v4's slot, 260 B) .. g_hud_rect
BOX_OFF, BOX_LIMIT = 0x5740, 0x5820               # thunk_hud_boxframe (v4's slot) .. thunk_hud_cellclip
OLD_ARROW_OFF = 0xECD0                            # thunk_hud_arrowseeds v1 (freed)

ROW = {n: i for i, n in enumerate(SL.HUD_BOX_TABLE_ROWS)}
SYMS = {G_VA: "g_popup_scale_num", 0xA0C140: "thunk_box_thick_hollow_flat", 0xA0D010: "g_faction_scratch_rect",
        0xA0E554: "g_fc_exact", 0xA11720: "g_hud_rect", 0xA11600: "g_hud_nat_table", 0xA0C534: "g_btn_pending",
        0xA0C540: "g_btn_nativeW", 0xA0C544: "g_btn_nativeH", 0xA0E320: "t_hud_mi_square"}


def tbl_va() -> int:
    return PCAVE2 + TBL_OFF


def sites() -> list:
    """g_hud_nat_table v5: (return VA, row index) per listed site, HUD_BOX_SITE_ROW's order."""
    return [(site, ROW[row]) for site, row in SL.HUD_BOX_SITE_ROW.items()]


def sites_bytes() -> bytes:
    return b"".join(struct.pack("<II", s, r) for s, r in sites())


def asm_boxframe() -> str:
    t = tbl_va()
    s0, s1 = PCAVE2 + SITES_OFF, PCAVE2 + SITES_OFF + 8 * len(sites())
    return f"""
    cmp ecx, {HUD1:#x}
    je h
    cmp ecx, {HUD2:#x}
    je h
nat:
    add esp, 4
    push ecx
    push ebx
    push ebp
    push esi
    push edi
    push {NATIVE_RESUME_BOX:#x}
    ret
h:
    mov eax, dword ptr [{G_VA:#x}]
    cmp eax, {SL.NATIVE_G:#x}
    jle nat
    push esi
    push edi
    mov edx, dword ptr [esp+0xC]
    mov esi, {s0:#x}
lp:
    cmp dword ptr [esi], edx
    je hit
    add esi, 8
    cmp esi, {s1:#x}
    jb lp
pass:
    mov esi, dword ptr [esp+0x10]
    jmp stage
hit:
    cmp eax, {G_HI:#x}
    ja pass
    mov edx, dword ptr [esi+4]
    cmp edx, {ROW['box5a']:#x}
    jne rk
    mov edi, dword ptr [esp+0x10]
    mov edi, dword ptr [edi]
    shl edi, 4
    imul esi, eax, {SL.HUD_BOX5_SPLIT_NATIVE:#x}
    cmp edi, esi
    jle rk
    mov edx, {ROW['box5b']:#x}
rk:
    imul eax, eax, {G_BYTES:#x}
    lea esi, [eax+edx*8+{t - G_LO * G_BYTES:#x}]
    push ecx
    mov edi, 0xA11720
    mov ecx, 4
cp:
    movsx eax, word ptr [esi]
    mov dword ptr [edi], eax
    add esi, 2
    add edi, 4
    loop cp
    pop ecx
    mov esi, 0xA11720
stage:
    push ecx
    push esi
    push edi
    mov edi, 0xA0D010
    mov ecx, 4
    .byte 0xF3, 0xA5
    pop edi
    pop esi
    pop ecx
    mov dword ptr [0xA0E554], 1
    push dword ptr [esp+0x14]
    push esi
    call 0xA0C140
    mov dword ptr [0xA0E554], 0
    pop edi
    pop esi
    add esp, 4
    ret 8
"""


def asm_plates(mi_square: int) -> str:
    t = tbl_va()
    return f"""
    pushfd
    pushad
    mov eax, dword ptr [{G_VA:#x}]
    cmp eax, {SL.NATIVE_G:#x}
    jle out
    cmp eax, {G_HI:#x}
    ja out
    imul eax, eax, {G_BYTES:#x}
    lea esi, [eax+{t - G_LO * G_BYTES + ROW['MENU'] * ROW_BYTES:#x}]
    mov edi, {MAINWIN + SL.HUD_PLATE_FIELDS['MENU']:#x}
    mov ecx, 8
cp:
    movsx eax, word ptr [esi]
    mov dword ptr [edi], eax
    add esi, 2
    add edi, 4
    loop cp
out:
    popad
    popfd
    push {mi_square:#x}
    ret
"""


def asm_plate_pin() -> str:
    fw, fh = SL.HUD_PLATE_FACE
    return f"""
    pushfd
    cmp dword ptr [0xA0C534], 1
    jne out
    cmp dword ptr [{G_VA:#x}], {SL.NATIVE_G:#x}
    jle out
    cmp esi, {SL.HUD_PLATE_OBJECTS['MENU']:#x}
    je pin
    cmp esi, {SL.HUD_PLATE_OBJECTS['COMMLINK']:#x}
    jne out
pin:
    mov dword ptr [0xA0C540], {fw:#x}
    mov dword ptr [0xA0C544], {fh:#x}
    mov dword ptr [esi+0x4C4], {fw:#x}
    mov dword ptr [esi+0x4C8], {-fh}
out:
    popfd
    push {FLATBTN_RESUME:#x}
    ret
"""


def asm_arrowseeds() -> str:
    """v1 byte-for-byte in its flow (Unicorn parity test_arrowseeds_asm_parity.py, the exit contract: edx = &MainWin
    +0xACC, edi = bottom, ebx = ycen, [ebp-0x20] = [anchor+8], [ebp-0x28] = [anchor]), plus the table reads."""
    arrows = tbl_va() - G_LO * G_BYTES + ROW["arrows"] * ROW_BYTES
    return f"""
    pushfd
    mov eax, dword ptr [{G_VA:#x}]
    mov ebx, dword ptr [esi+0x22e40]
    imul ebx, eax
    sar ebx, 4
    mov ecx, dword ptr [esi+0x22e44]
    imul ecx, eax
    sar ecx, 4
    sar eax, 2
    push eax
    mov eax, dword ptr [edi+0xc]
    sub eax, ecx
    sub eax, dword ptr [edi+4]
    cdq
    sub eax, edx
    sar eax, 1
    add eax, dword ptr [edi+4]
    mov edx, eax
    add edx, ecx
    mov dword ptr [esi+0xab0], eax
    mov dword ptr [esi+0xab8], edx
    mov dword ptr [esi+0xac0], eax
    mov dword ptr [esi+0xac8], edx
    mov dword ptr [esi+0xad0], eax
    pop ecx
    push edx
    mov eax, dword ptr [{G_VA:#x}]
    cmp eax, {SL.NATIVE_G:#x}
    jle v8
    cmp eax, {G_HI:#x}
    ja v8
    imul eax, eax, {G_BYTES:#x}
    movsx edx, word ptr [eax+{arrows:#x}]
    mov eax, dword ptr [edi]
    mov dword ptr [ebp-0x28], eax
    jmp s8
v8:
    mov edx, dword ptr [edi]
    mov dword ptr [ebp-0x28], edx
    add edx, ecx
s8:
    mov dword ptr [esi+0xaac], edx
    add edx, ebx
    mov dword ptr [esi+0xab4], edx
    mov edx, dword ptr [esi+0xdb0]
    mov dword ptr [esi+0xabc], edx
    add edx, ebx
    mov dword ptr [esi+0xac4], edx
    mov eax, dword ptr [{G_VA:#x}]
    cmp eax, {SL.NATIVE_G:#x}
    jle v10
    cmp eax, {G_HI:#x}
    ja v10
    imul eax, eax, {G_BYTES:#x}
    movsx edx, word ptr [eax+{arrows + 2:#x}]
    mov eax, dword ptr [edi+8]
    mov dword ptr [ebp-0x20], eax
    jmp s10
v10:
    mov edx, dword ptr [edi+8]
    mov dword ptr [ebp-0x20], edx
    sub edx, ecx
s10:
    sub edx, ebx
    mov dword ptr [esi+0xacc], edx
    add edx, ebx
    mov dword ptr [esi+0xad4], edx
    mov ebx, dword ptr [esi+0xab0]
    pop edi
    lea edx, [esi+0xacc]
    popfd
    ret
"""


#: the box 3 / box 4 text clips (audit S4): (thunk, site, displaced bytes = the native block replayed, resume VA)
CLIP_SITES = {"t_hud_clip3": (0x4B4DAB, "8B4DDC8B45D48B55E08B5D0C2BCE03C6894DDC8B4DD803CE2BD68BF08945D4", 0x4B4DCA),
              "t_hud_clip4": (0x4B6A46, "8B45F88B4DF08B5DF48B55FC2BC603CE8945F88D45F0894DF003DE2BD6", 0x4B6A63)}


def asm_clip(name: str) -> str:
    """t_hud_clip3 / t_hud_clip4: push / ret detours over the engine's second s(3) inset of the inner rect (the text
    clip).  17 <= g <= 40: the clip from g_hud_box_tbl's clip row (law hud_box_text_clips), in the registers and
    locals the engine's own block leaves at the resume point; else the displaced block, then the resume."""
    site, native, resume = CLIP_SITES[name]
    row = tbl_va() - G_LO * G_BYTES + ROW["clip3" if name == "t_hud_clip3" else "clip4"] * ROW_BYTES
    nat = ", ".join(f"0x{b:02X}" for b in bytes.fromhex(native))
    if name == "t_hud_clip3":       # resume 0x4B4DCA: esi = eax = l, ecx = t, edx = b, ebx = [ebp+0xC], [ebp-0x2C] l, [ebp-0x24] r
        load = """    movsx esi, word ptr [eax]
    movsx ecx, word ptr [eax+2]
    movsx edx, word ptr [eax+6]
    movsx eax, word ptr [eax+4]
    mov dword ptr [ebp-0x24], eax
    mov dword ptr [ebp-0x2c], esi
    mov eax, esi
    mov ebx, dword ptr [ebp+0xc]
"""
    else:                           # resume 0x4B6A63: eax = &[ebp-0x10], ecx = l, ebx = t, edx = b, [ebp-0x10] l, [ebp-8] r
        load = """    movsx ecx, word ptr [eax]
    movsx ebx, word ptr [eax+2]
    movsx edx, word ptr [eax+6]
    movsx eax, word ptr [eax+4]
    mov dword ptr [ebp-8], eax
    mov dword ptr [ebp-0x10], ecx
    lea eax, [ebp-0x10]
"""
    return f"""
    mov eax, dword ptr [{G_VA:#x}]
    cmp eax, {SL.NATIVE_G:#x}
    jle nat
    cmp eax, {G_HI:#x}
    ja nat
    imul eax, eax, {G_BYTES:#x}
    lea eax, [eax+{row:#x}]
{load}    push {resume:#x}
    ret
nat:
    .byte {nat}
    push {resume:#x}
    ret
"""


def layout(syms: dict) -> dict:
    """{name: (offset, bytes)} for the table-region entries and the in-place two; syms: the yaml symbol table (for
    t_hud_mi_square)."""
    out = {"g_hud_box_tbl": (TBL_OFF, SL.hud_box_table())}
    assert len(out["g_hud_box_tbl"][1]) == TBL_SIZE
    off = (TBL_OFF + TBL_SIZE + 15) & ~15
    for name, src in (("t_hud_plates", asm_plates(syms["t_hud_mi_square"])), ("t_hud_plate_pin", asm_plate_pin()),
                      ("thunk_hud_arrowseeds", asm_arrowseeds()), ("t_hud_clip3", asm_clip("t_hud_clip3")),
                      ("t_hud_clip4", asm_clip("t_hud_clip4"))):
        b = SE.assemble(src, PCAVE2 + off)
        out[name] = (off, b)
        off = (off + len(b) + 15) & ~15
    assert off <= REGION_END, hex(off)
    sb = sites_bytes()
    assert SITES_OFF + len(sb) <= SITES_LIMIT
    out["g_hud_nat_table"] = (SITES_OFF, sb)
    bb = SE.assemble(asm_boxframe(), PCAVE2 + BOX_OFF)
    assert BOX_OFF + len(bb) <= BOX_LIMIT, len(bb)
    out["thunk_hud_boxframe"] = (BOX_OFF, bb)
    return out


def _extra(lay: dict) -> dict:
    ex = dict(SYMS)
    for name, (off, _b) in lay.items():
        ex[PCAVE2 + off] = name
    return ex


def templates(lay: dict) -> dict:
    ex = _extra(lay)
    out = {}
    for name, (off, b) in lay.items():
        if name.startswith("g_"):
            out[name] = " ".join(f"{x:02X}" for x in b)
        else:
            out[name] = SE.templatize(b, PCAVE2 + off, ex)
    return out


def symtab() -> dict:
    import apply_patches as ap
    _s, _g, caves, symbols = ap.load_patches(Path(ap.DEFAULT_PATCHES))
    return dict(ap.build_symbol_table(symbols, caves))


def roundtrip_problems(lay: dict, tpl: dict, st: dict) -> list:
    import apply_patches as ap
    st = dict(st)
    for name, (off, _b) in lay.items():
        st[name] = PCAVE2 + off
    out = []
    for name, (off, b) in lay.items():
        back = ap.ByteTemplate(tpl[name]).resolve(PCAVE2 + off, st)
        if back != b:
            out.append(name)
        toks = tpl[name].split()
        for i, tk in enumerate(toks[:-1]):
            if tk.upper() in ("E9", "EB") and toks[i + 1].startswith("{"):
                out.append(f"{name}: placeholder after a jmp")
    return out


YAML = Path(__file__).resolve().parent.parent / "patches" / "patches.yaml"


def yaml_entry(text: str, name: str):
    m = re.search(r'- id: %s\r?\n\s*offset: (0x[0-9A-Fa-f]+)\r?\n\s*bytes: "([^"]*)"' % re.escape(name), text)
    return (int(m.group(1), 16), m.group(2)) if m else None


def main(argv) -> int:
    st = symtab()
    lay = layout(st)
    tpl = templates(lay)
    probs = roundtrip_problems(lay, tpl, st)
    assert not probs, probs
    text = YAML.read_bytes().decode("utf-8")
    for name, (off, b) in lay.items():
        have = yaml_entry(text, name)
        state = "MATCH" if have == (off, tpl[name]) else ("DIFFERS" if have else "ABSENT")
        print(f"{name:24s} @pcave2+{off:#07x} {len(b):5d} B  yaml {state}")
    print(f"g_hud_box_tbl: {NROWS} rows x {ROW_BYTES} B x {G_HI - G_LO + 1} g = {TBL_SIZE:#x} B; region ends "
          f"{max(o + len(b) for n, (o, b) in lay.items() if o >= TBL_OFF):#x} (limit {REGION_END:#x})")
    if "--write" in argv:
        for name, (off, b) in lay.items():
            want = f'      - id: {name}\r\n        offset: {off:#x}\r\n        bytes: "{tpl[name]}"'
            pat = re.compile(r'      - id: %s\r?\n\s*offset: 0x[0-9A-Fa-f]+\r?\n\s*bytes: "[^"]*"' % re.escape(name))
            n = len(pat.findall(text))
            if n != 1:
                raise SystemExit(f"{name}: {n} yaml entries -- splice by hand")
            text = pat.sub(lambda _m: want, text)
        YAML.write_bytes(text.encode("utf-8"))
        print("patches.yaml updated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
