r"""Assemble the CHOOSE YOUR FACTIONS wrappers for a picker the ENGINE did not build, and the guarded frame clamp.

PORT OF: scaling_laws.py :: faction_picker_origin / popup_scale_floor (window), faction_drop_rect (drop arrows),
         faction_list_row_pitch / faction_list_row_gap (the name list), faction_menu_margins /
         faction_menu_font_request (the dropdown, through the shipped thunk_faction_submenu), frame_clamp_rect /
         frame_small_size (the 9-slice renderers' rect clamp).  scaling_laws.py is the SOURCE OF TRUTH; this file
         is its x86.

WHY.  Thinker Mod 5.6.2 builds the picker with its own C++ (pickwin.cpp PickWin_init / PickWin_on_button_clicked,
written over the engine's 0x4887A0 / 0x489BA0 entries), at native size: GraphicWin_init(5, 5, 790, 300), sixteen
BaseButton_init, Dialog_init_3(&list rect), pitch 19 / gap 3, PopMenu (Menu_run) for the dropdown.  Every one of
our build-side sites lives INSIDE the two engine functions Thinker replaced, so none of them runs; the redraw-side
sites still do.  Result: a half-scaled picker, and at g >= 37 "Unable to allocate draw-buffer" (the list ring's
scaled left/top lie outside the native canvas -> thunk_clamp_frame_rect clamped only right/bottom -> a negative
size, divided unsigned, reached Buffer_resize as ~10^8 px a side).

Thinker's build calls the ENGINE's functions (through its pointer table), so the picker is scaled where those
calls land -- five entry heads, each gated on the picker object 0x822718 and on g_tpw, the "this picker was not
built by the engine's own build" latch.  Nothing is written inside thinker.dll.

  t_tpw_gwinit   GraphicWin_init 0x5D4EF0, a new link at the HEAD of the entry chain (-> thunk_basewin_gwinit ->
                 thunk_pref_gwinit, both unchanged).  ecx == picker: return address == 0x488BE4 (the engine
                 build's own call, already scaled by thunk_fac_origin / thunk_factionwin_graphicwin) -> g_tpw = 0,
                 nothing else.  Any other caller -> g_tpw = 1, g_faction_build_active = g_faction_active = 1,
                 thunk_ensure_scale, and at g > 16: g_su16, x / y / w / h = floor(v * g/16).
  t_tpw_button   BaseButton_init 0x607210, a new link in front of thunk_factionwin_button (unchanged: it scales
                 x / y / w / h of every button while g_faction_build_active).  Only when g_tpw and the build flag
                 are set: a button whose parent is not the picker ends the build (the flag is cleared: it can
                 never scale another window's buttons); a drop arrow (ids 0x3039..0x303F) gets faction_drop_rect
                 -- y rides its ROW -- and resumes at 0x607217, past both links, exactly as the engine path's
                 thunk_faction_droppos does.
  t_tpw_dlginit  Dialog_init_3 0x609470 (new entry detour).  g_tpw, ecx == the list's Dialog and the rect argument
                 IS the picker's native list-rect field: the scaled copy goes to g_faction_scratch_rect and the
                 argument is repointed (thunk_factionwin_list's own idiom; the field is never written).
  t_tpw_attach   ListBox_attach 0x60A670 (new entry detour).  g_tpw and ecx == the list's Dialog: the build flag
                 is cleared (Thinker builds its six text buttons AFTER the list, so the flag must outlive
                 Dialog_init_3; config_game's ListBox_attach is the first engine call after the build), and at
                 g > 16 the pitch / gap fields get the law, ABSOLUTE from the native rect (re-attach is
                 idempotent).  ListBox_item does not read either field (measured: test_scaling_thinker_picker_e2e.py).
  t_tpw_menu     Menu_run 0x59D250 (new entry detour).  g_tpw and g_faction_active: one bracket of the SHIPPED
                 thunk_faction_submenu (font / margins swap, Menu_run, restore).  thunk_faction_submenu's own
                 inner call re-enters this head and is recognised by its return address, so no route ever
                 swaps twice.
  thunk_clamp_frame_guard   the clamp's new body (the old 43 B slot keeps a push/ret trampoline: six cave thunks
                 call it by rel32).  A frame that fails scaling_laws.frame_clamp_rect -- its origin is past the
                 canvas, or the caller's own scratch size (frame_small_size; thunk_frame_intK, whose formula
                 differs, is known by its return address) would be < 1 -- is SKIPPED: the one-shots
                 the renderer's tail would have consumed (g_fc_exact, g_fd_bilinear) are consumed, and the
                 caller's own epilogue runs from here (every caller shares the frame `push ebp; mov ebp,esp;
                 sub esp,N; push ebx; push esi; push edi` and is a Buffer_box_sprite drop-in, RET 8 -- pinned
                 by test_scaling_frame_clamp_guard.py over every E8 that reaches the clamp).

NO DOUBLE SCALING, by construction (not by the latch): the window is scaled by caller identity (0x488BE4 or
not); a button passes exactly one scaler (drop arrows leave through 0x607217 on both paths, the rest through
thunk_factionwin_button); the list rect by argument identity (the engine path's argument is already the scratch
rect); pitch / gap are absolute; the dropdown by caller identity.

SLOTS (cave_map --at 0x45C00, 2026-12-20: FREE, prev g_hb_btnfont ends 0x44ECC, next t_rp_bracket 0x46000).

Run:  py work\scripts\assemble_thinker_picker.py            -> prints the yaml symbol + content lines
      py work\scripts\assemble_thinker_picker.py --check    -> exit 1 if patches.yaml differs from this file
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

PCAVE2_VA = 0x00A0C000

PICKWIN = 0x00822718              # the FactionPickWin static (the only instance: one build caller each in the engine
#                                   0x58A604 and in Thinker game.cpp config_game)
LIST_RECT = PICKWIN + 0x86AC      # RECT, native, never written back
LIST_DLG = PICKWIN + 0x86BC + 0xA60   # the name ListBox's Dialog part (0x82B834)
DLG_GAP, DLG_PITCH = 0x44, 0x48   # Dialog fields (0x82B878 / 0x82B87C on the picker's list)
DROP_ID0 = 0x3039                 # drop arrow n's BaseButton id = 12345 + n
ENGINE_GWINIT_RET = 0x00488BE4    # the return address of FactionPickWin_build's own `call GraphicWin_init` @0x488BDF
SUBMENU_MENU_CALL = 0x7D          # offset, inside thunk_faction_submenu, of its `call Menu_run`
INTK_CLAMP_CALL = 0x34            # offset, inside thunk_frame_intK, of its `call thunk_clamp_frame_rect`
BASEBUTTON_RESUME = 0x00607217    # past BaseButton_init's 7 displaced bytes
DLGINIT_RESUME = 0x00609477       # past Dialog_init_3's 7 displaced bytes
ATTACH_RESUME = 0x0060A676        # past ListBox_attach's 6 displaced bytes
MENURUN_RESUME = 0x0059D256       # past Menu_run's 6 displaced bytes

# cave slots (pcave2 offsets)
G_TPW_OFF = 0x45C00               # 4 B: 1 = the current picker was built by a caller other than the engine's build
G_TPW_MENU_OFF = 0x45C04          # 4 B: 1 while t_tpw_menu's bracket is on the stack
GWINIT_OFF = 0x45C10
BUTTON_OFF = 0x45CC0
DLGINIT_OFF = 0x45DA0
ATTACH_OFF = 0x45E20
MENU_OFF = 0x45E90
CLAMP_GUARD_OFF = 0x45EF0
CLAMP_OFF = 0x260                 # thunk_clamp_frame_rect's original slot (43 B): now the trampoline
RESERVED = (0x45C00, 0x46000)     # [lo, hi)

# sentinel imm32 -> symbol (every sentinel is distinct in all four byte windows)
_ABS = ("g_popup_scale_num", "g_tpw", "g_tpw_menu", "g_faction_build_active", "g_faction_active", "g_su16",
        "g_faction_scratch_rect", "thunk_basewin_gwinit", "thunk_factionwin_button", "g_fc_exact", "g_fd_bilinear",
        "thunk_clamp_frame_guard")
_CALL = ("popup_scale", "thunk_ensure_scale", "thunk_faction_submenu")
S = {n: 0xDE5A0000 + 0x0101 * (i + 1) * 0x10 for i, n in enumerate(_ABS + _CALL)}
SENT_ABS = {S[n]: n for n in _ABS}
SENT_CALL = {S[n]: n for n in _CALL}


def asm_gwinit() -> str:
    return f"""
        cmp ecx, {PICKWIN}
        jne chain
        cmp dword ptr [esp], {ENGINE_GWINIT_RET}
        jne foreign
        mov dword ptr [{S['g_tpw']}], 0
        jmp chain
    foreign:
        mov dword ptr [{S['g_tpw']}], 1
        mov dword ptr [{S['g_faction_build_active']}], 1
        mov dword ptr [{S['g_faction_active']}], 1
        pushad
        call {S['thunk_ensure_scale']}
        popad
        cmp dword ptr [{S['g_popup_scale_num']}], 0x10
        jle chain
        mov eax, 0x10
        call {S['popup_scale']}
        mov dword ptr [{S['g_su16']}], eax
        mov eax, dword ptr [esp + 4]
        call {S['popup_scale']}
        mov dword ptr [esp + 4], eax
        mov eax, dword ptr [esp + 8]
        call {S['popup_scale']}
        mov dword ptr [esp + 8], eax
        mov eax, dword ptr [esp + 0xc]
        call {S['popup_scale']}
        mov dword ptr [esp + 0xc], eax
        mov eax, dword ptr [esp + 0x10]
        call {S['popup_scale']}
        mov dword ptr [esp + 0x10], eax
    chain:
        push {S['thunk_basewin_gwinit']}
        ret
    """


def _pitch(dst: str) -> str:
    """eax = faction_list_row_pitch(g) (g > 16), edx = popup_scale_floor(16); ecx preserved, `dst` clobbered."""
    assert dst == "edx"
    return f"""
        mov eax, dword ptr [{LIST_RECT + 0xC}]
        sub eax, dword ptr [{LIST_RECT + 4}]
        call {S['popup_scale']}
        mov edx, eax
        mov eax, 0x10
        call {S['popup_scale']}
        sub edx, eax
        push eax
        mov eax, edx
        xor edx, edx
        push ecx
        mov ecx, 6
        div ecx
        pop ecx
        pop edx
    """


def asm_button() -> str:
    # entry: [esp]=ret, +4 label, +8 id, +0xC x, +0x10 y, +0x14 w, +0x18 h, +0x1C parent, +0x20 flags; eax dead.
    return f"""
        cmp dword ptr [{S['g_tpw']}], 0
        je chain
        cmp dword ptr [{S['g_faction_build_active']}], 0
        je chain
        cmp dword ptr [esp + 0x1c], {PICKWIN}
        je mine
        mov dword ptr [{S['g_faction_build_active']}], 0
        jmp chain
    mine:
        cmp dword ptr [{S['g_popup_scale_num']}], 0x10
        jle chain
        mov eax, dword ptr [esp + 8]
        sub eax, {DROP_ID0}
        cmp eax, 6
        ja chain
        push edx
        push eax
        {_pitch('edx')}
        pop edx
        imul edx, eax
        mov eax, dword ptr [{LIST_RECT + 4}]
        call {S['popup_scale']}
        add eax, edx
        pop edx
        mov dword ptr [esp + 0x10], eax
        mov eax, dword ptr [esp + 0xc]
        call {S['popup_scale']}
        mov dword ptr [esp + 0xc], eax
        mov eax, dword ptr [esp + 0x14]
        call {S['popup_scale']}
        mov dword ptr [esp + 0x14], eax
        mov eax, dword ptr [esp + 0x18]
        call {S['popup_scale']}
        mov dword ptr [esp + 0x18], eax
        push ebx
        push esi
        mov esi, ecx
        push edi
        mov eax, dword ptr [esi]
        push {BASEBUTTON_RESUME}
        ret
    chain:
        push {S['thunk_factionwin_button']}
        ret
    """


def asm_dlginit() -> str:
    # displaced (7 B): mov eax,[esp+4]; push esi; test eax,eax -- the flags are live at the resume (jne @0x609479).
    rect = "\n".join(f"""
        mov eax, dword ptr [{LIST_RECT + 4 * i}]
        call {S['popup_scale']}
        mov dword ptr [edx + {4 * i}], eax""" for i in range(4))
    return f"""
        cmp dword ptr [{S['g_tpw']}], 0
        je replay
        cmp ecx, {LIST_DLG}
        jne replay
        cmp dword ptr [esp + 4], {LIST_RECT}
        jne replay
        cmp dword ptr [{S['g_popup_scale_num']}], 0x10
        jle replay
        push edx
        mov edx, {S['g_faction_scratch_rect']}
        {rect}
        pop edx
        mov dword ptr [esp + 4], {S['g_faction_scratch_rect']}
    replay:
        mov eax, dword ptr [esp + 4]
        push esi
        test eax, eax
        push {DLGINIT_RESUME}
        ret
    """


def asm_attach() -> str:
    # displaced (6 B): mov eax,[esp+4]; push ebx; push ebp.
    return f"""
        cmp dword ptr [{S['g_tpw']}], 0
        je replay
        cmp ecx, {LIST_DLG}
        jne replay
        mov dword ptr [{S['g_faction_build_active']}], 0
        cmp dword ptr [{S['g_popup_scale_num']}], 0x10
        jle replay
        push edx
        {_pitch('edx')}
        mov dword ptr [ecx + {DLG_PITCH}], eax
        sub eax, edx
        mov dword ptr [ecx + {DLG_GAP}], eax
        pop edx
    replay:
        mov eax, dword ptr [esp + 4]
        push ebx
        push ebp
        push {ATTACH_RESUME}
        ret
    """


def asm_menu(submenu_ret: int) -> str:
    # displaced (6 B): push ebp; mov ebp,esp; sub esp,8.  thiscall (x, y, a4) RET 0xC.
    return f"""
        cmp dword ptr [esp], {submenu_ret}
        je body
        cmp dword ptr [{S['g_tpw']}], 0
        je body
        cmp dword ptr [{S['g_faction_active']}], 0
        je body
        cmp dword ptr [{S['g_tpw_menu']}], 0
        jne body
        inc dword ptr [{S['g_tpw_menu']}]
        push dword ptr [esp + 0xc]
        push dword ptr [esp + 0xc]
        push dword ptr [esp + 0xc]
        call {S['thunk_faction_submenu']}
        dec dword ptr [{S['g_tpw_menu']}]
        ret 0xc
    body:
        push ebp
        mov ebp, esp
        sub esp, 8
        push {MENURUN_RESUME}
        ret
    """


def asm_clamp_guard(intk_ret: int) -> str:
    # ECX = dest Buffer, ESI = &rect (the caller's own argument), EBX = delta.  Clobbers EAX only.
    # The size test is the CALLER's own small-buffer formula (scaling_laws.frame_small_size): five renderers ask
    # for (span + 2 delta) * 16 / g, thunk_frame_intK (known by its return address) for (span + K/2) / K with
    # K = (g + 7) >> 4 <= 2 at g <= 40, which is >= 1 exactly when span >= 1.
    return f"""
        mov eax, dword ptr [ecx + 0x80]
        cmp dword ptr [esi], eax
        jge skip
        dec eax
        sub eax, ebx
        cmp dword ptr [esi + 8], eax
        jle c1
        mov dword ptr [esi + 8], eax
    c1:
        mov eax, dword ptr [ecx + 0x84]
        test eax, eax
        jge c2
        neg eax
    c2:
        cmp dword ptr [esi + 4], eax
        jge skip
        dec eax
        sub eax, ebx
        cmp dword ptr [esi + 0xc], eax
        jle c3
        mov dword ptr [esi + 0xc], eax
    c3:
        cmp dword ptr [esp], {intk_ret}
        je intk
        mov eax, dword ptr [esi + 8]
        sub eax, dword ptr [esi]
        add eax, ebx
        add eax, ebx
        shl eax, 4
        cmp eax, dword ptr [{S['g_popup_scale_num']}]
        jl skip
        mov eax, dword ptr [esi + 0xc]
        sub eax, dword ptr [esi + 4]
        add eax, ebx
        add eax, ebx
        shl eax, 4
        cmp eax, dword ptr [{S['g_popup_scale_num']}]
        jl skip
        ret
    intk:
        mov eax, dword ptr [esi + 8]
        sub eax, dword ptr [esi]
        test eax, eax
        jle skip
        mov eax, dword ptr [esi + 0xc]
        sub eax, dword ptr [esi + 4]
        test eax, eax
        jle skip
        ret
    skip:
        xor eax, eax
        mov dword ptr [{S['g_fc_exact']}], eax
        mov dword ptr [{S['g_fd_bilinear']}], eax
        add esp, 4
        pop edi
        pop esi
        pop ebx
        mov esp, ebp
        pop ebp
        ret 8
    """


def asm_clamp_tramp() -> str:
    return f"""
        push {S['thunk_clamp_frame_guard']}
        ret
    """


def _ks(asm: str, va: int) -> bytes:
    from keystone import KS_ARCH_X86, KS_MODE_32, Ks
    import ks_guard  # noqa: F401  (keystone 0.9.2 hex-misread guard)
    code, _ = Ks(KS_ARCH_X86, KS_MODE_32).asm(asm, addr=va)
    return bytes(code)


def template(off: int, asm: str) -> str:
    """The yaml byte template of `asm` assembled at pcave2+off: sentinel imm32s -> {abs32:sym}, E8 to a sentinel
    target -> E8 {rel32:sym}.  Branches inside the thunk stay literal (position-independent rel8/rel32)."""
    va = PCAVE2_VA + off
    blob = _ks(asm, va)
    out, i = [], 0
    while i < len(blob):
        if blob[i] == 0xE8 and i + 5 <= len(blob):
            tgt = (va + i + 5 + int.from_bytes(blob[i + 1:i + 5], "little", signed=True)) & 0xFFFFFFFF
            if tgt in SENT_CALL:
                out += ["E8", "{rel32:%s}" % SENT_CALL[tgt]]
                i += 5
                continue
        v = int.from_bytes(blob[i:i + 4], "little") if i + 4 <= len(blob) else None
        if v in SENT_ABS:
            out.append("{abs32:%s}" % SENT_ABS[v])
            i += 4
            continue
        assert v not in SENT_CALL, f"a call sentinel used as data at +{i:#x}"
        out.append(f"{blob[i]:02X}")
        i += 1
    return " ".join(out)


def resolve(tpl: str, va: int, symbols: dict) -> bytes:
    """A template's bytes at `va` (what apply_patches writes)."""
    out = bytearray()
    for tok in tpl.split():
        m = re.fullmatch(r"\{(abs32|rel32):(\w+)\}", tok)
        if not m:
            out.append(int(tok, 16))
        elif m.group(1) == "abs32":
            out += (symbols[m.group(2)] & 0xFFFFFFFF).to_bytes(4, "little")
        else:
            out += ((symbols[m.group(2)] - (va + len(out) + 4)) & 0xFFFFFFFF).to_bytes(4, "little")
    return bytes(out)


def thunks(submenu_va: int, intk_va: int):
    """(name, pcave2 offset, template) of every content entry this file owns. The two VAs are the baked
    thunk_faction_submenu and thunk_frame_intK: a wrapper knows each by the return address of one call inside it."""
    submenu_ret = submenu_va + SUBMENU_MENU_CALL + 5
    intk_ret = intk_va + INTK_CLAMP_CALL + 5
    out = (
        ("t_tpw_gwinit", GWINIT_OFF, template(GWINIT_OFF, asm_gwinit())),
        ("t_tpw_button", BUTTON_OFF, template(BUTTON_OFF, asm_button())),
        ("t_tpw_dlginit", DLGINIT_OFF, template(DLGINIT_OFF, asm_dlginit())),
        ("t_tpw_attach", ATTACH_OFF, template(ATTACH_OFF, asm_attach())),
        ("t_tpw_menu", MENU_OFF, template(MENU_OFF, asm_menu(submenu_ret))),
        ("thunk_clamp_frame_guard", CLAMP_GUARD_OFF, template(CLAMP_GUARD_OFF, asm_clamp_guard(intk_ret))),
        ("thunk_clamp_frame_rect", CLAMP_OFF, template(CLAMP_OFF, asm_clamp_tramp())),
    )
    spans = sorted((off, off + template_len(tpl), n) for n, off, tpl in out if n != "thunk_clamp_frame_rect")
    assert spans[0][0] >= G_TPW_MENU_OFF + 4 and spans[-1][1] <= RESERVED[1], spans
    assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:])), spans
    return out


def template_len(tpl: str) -> int:
    return len(tpl.split()) + 3 * tpl.count("{")


DATA = (("g_tpw", G_TPW_OFF, 4), ("g_tpw_menu", G_TPW_MENU_OFF, 4))

SITES = (
    # id, va, original bytes, new bytes
    ("basewin_gwinit.chain_head", 0x005D4EF0, "64 A1 00 00 00 00", "68 {abs32:t_tpw_gwinit} C3"),
    ("BaseButton_init.factionwin_scale", 0x00607210, "53 56 8B F1 57 8B 06", "68 {abs32:t_tpw_button} C3 90"),
    ("Dialog_init_3.tpw_entry", 0x00609470, "8B 44 24 04 56 85 C0", "68 {abs32:t_tpw_dlginit} C3 90"),
    ("ListBox_attach.tpw_entry", 0x0060A670, "8B 44 24 04 53 55", "68 {abs32:t_tpw_attach} C3"),
    ("Menu_run.tpw_entry", 0x0059D250, "55 8B EC 83 EC 08", "68 {abs32:t_tpw_menu} C3"),
)


def _yaml():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import apply_patches as ap
    sites, _groups, caves, symbols = ap.load_patches(Path(ap.DEFAULT_PATCHES))
    return ap, sites, caves, symbols


def submenu_va_from_yaml() -> int:
    ap, _sites, caves, symbols = _yaml()
    return ap.build_symbol_table(symbols, caves)["thunk_faction_submenu"]


def stale() -> list:
    """The names of everything in patches.yaml that differs from what this file generates."""
    ap, sites, caves, symbols = _yaml()
    s2v = ap.build_symbol_table(symbols, caves)
    cave = next(c for c in caves if c["id"] == "pcave2")
    have = {ct["id"]: (int(ct["offset"]), " ".join(str(ct["bytes"]).split())) for ct in cave["contents"]}
    bad = [n for n, off, tpl in thunks(s2v["thunk_faction_submenu"], s2v["thunk_frame_intK"]) if have.get(n) != (off, tpl)]
    bad += [n for n, off, sz in DATA
            if ((symbols.get(n) or {}).get("offset"), (symbols.get(n) or {}).get("size")) != (off, sz)]
    by_id = {s["id"]: s for s in sites}
    bad += [i for i, va, old, new in SITES
            if i not in by_id or " ".join(str(by_id[i]["new_bytes"]).split()) != new
            or " ".join(str(by_id[i]["original_bytes"]).split()) != old or int(by_id[i]["virtual_addr"]) != va]
    return bad


def main() -> int:
    ap, sites, caves, symbols = _yaml()
    s2v = ap.build_symbol_table(symbols, caves)
    ths = thunks(s2v["thunk_faction_submenu"], s2v["thunk_frame_intK"])
    if "--check" in sys.argv:
        bad = stale()
        print("stale: " + ", ".join(bad) if bad else "patches.yaml agrees with assemble_thinker_picker.py")
        return 1 if bad else 0
    for n, off, sz in DATA:
        print(f"  {n}: {{ cave: pcave2, offset: {off:#x}, size: {sz} }}")
    for n, off, tpl in ths:
        ln = template_len(tpl)
        print(f"{n}  {ln} B @ pcave2+{off:#x} .. {off + ln:#x}")
        print(f'        bytes: "{tpl}"')
    return 0


if __name__ == "__main__":
    sys.exit(main())
