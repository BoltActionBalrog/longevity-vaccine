"""uimod's coast clip (src/uimod/src/coastclip.cpp) against the exes it installs into.

The DLL re-points three rel32 calls at thunks:
  0x464DE3  call Sprite_blit_scaled_core 0x5E4B9A  -- the uranium / geothermal overlay (thiscall, 4 args, RET 0x10)
  0x46547C  call Texture_draw_coast_2 0x623F80     -- a coast quadrant (thiscall, 8 args, RET 0x20)
  0x46A93B  call Buffer_copy_4 0x5DFF00            -- MapWin_draw_map's scroll self-copy (thiscall, 7 args, RET 0x1C)
The first two sit in MapWin_gen_terrain_poly 0x4632D0; their thunks read the tile from its frame ([ebp+0x20] /
[ebp+0x24]), the Console ([ebp+0xC]) and its view grid, the diamond from 0x7D3C08 and the map from MapTiles & co. Every byte the DLL checks must be the one each exe carries (the PRACX
base, the plain vanilla exe -- the DLL loads in both -- and the baked exe: no patch of ours may touch them), and each
contract the thunk assumes must hold in the bytes.
"""
from __future__ import annotations

import pathlib
import re
import struct
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import pefile  # noqa: E402

import config  # noqa: E402

BAK = config.terranx_bak(required=False)
pytestmark = pytest.mark.skipif(not BAK or not pathlib.Path(BAK).exists(), reason="pristine exe not available")

SRC_DIR = ROOT.parent / "src" / "uimod" / "src"
FIX = (SRC_DIR / "coastclip.cpp").read_text(encoding="utf-8")
INIT = (SRC_DIR / "init.cpp").read_text(encoding="utf-8")


def cpp_bytes(name):
    m = re.search(r"const BYTE " + name + r"\[\d+\]\s*=\s*\{([^}]*)\}", FIX)
    assert m, name
    return bytes(int(t, 16) for t in re.findall(r"0x([0-9A-Fa-f]{2})", m.group(1)))


def cpp_va(name):
    m = re.search(name + r"\s*=\s*0x([0-9A-Fa-f]+)", FIX)
    assert m, name
    return int(m.group(1), 16)


def install_checks():
    """(va, array name) for every memcmp in InstallCoastClip -- the checks the DLL really makes."""
    body = FIX[FIX.index("void InstallCoastClip()"):]
    out = []
    for m in re.finditer(r"memcmp\(At\(([^)]*)\),\s*(k\w+),", body):
        expr = m.group(1).strip()
        named = re.fullmatch(r"(kVA_\w+) - (\d+)", expr)
        va = cpp_va(named.group(1)) - int(named.group(2)) if named else int(expr, 16)
        out.append((va, m.group(2)))
    return out


BLIT_CALL, BLIT = cpp_va("kVA_BlitCall"), cpp_va("kVA_Blit")
COAST_CALL, COAST = cpp_va("kVA_CoastCall"), cpp_va("kVA_Coast")


def naked_body(name):
    m = re.search(r"void __declspec\(naked\) " + name + r"\(\)\s*\{\s*__asm\s*\{(.*?)\}\s*\}", FIX, re.S)
    assert m, name
    return m.group(1)


def test_source_names_the_measured_sites():
    assert (BLIT_CALL, BLIT) == (0x464DE3, 0x5E4B9A)
    assert cpp_va("kVA_TileDiamond") == 0x7D3C08
    assert (cpp_va("kVA_MapTiles"), cpp_va("kVA_MapHalfX"), cpp_va("kVA_MapWidth"), cpp_va("kVA_MapHeight"),
            cpp_va("kVA_MapFlat")) == (0x94A30C, 0x68FAF0, 0x949870, 0x949874, 0x94988C)
    assert re.search(r"kFrameTileX\s*=\s*0x20\b", FIX) and re.search(r"kFrameTileY\s*=\s*0x24\b", FIX)
    assert (COAST_CALL, COAST) == (0x46547C, 0x623F80)
    assert re.findall(r"\bret\s+0x[0-9A-Fa-f]+", naked_body("ThunkBlit")) == ["ret  0x10"]
    assert re.findall(r"\bret\s+0x[0-9A-Fa-f]+", naked_body("ThunkCoast")) == ["ret  0x20"]
    assert "Repoint(kVA_BlitCall, reinterpret_cast<void*>(&ThunkBlit))" in FIX
    assert "Repoint(kVA_CoastCall, reinterpret_cast<void*>(&ThunkCoast))" in FIX
    # the coast hook reads no frame local: after the overlay, the territory-border pass reuses the lift slot [ebp-0x40]
    # as a flag (0x465198 / 0x4652A4) -- the shore record is keyed by the tile's corners instead
    on_coast = FIX[FIX.index("int __cdecl OnCoast"):FIX.index("void __declspec(naked) ThunkCoast")]
    assert "kFrameLift" not in on_coast and "kFramePy" not in FIX and "kFrameMesh" not in on_coast
    assert "InstallCoastClip();" in INIT
    names = {n for _, n in install_checks()}
    assert names == {"kBlitSite", "kBlitAlt", "kFrameY", "kFrameX", "kDiamondFill", "kLiftStore", "kLiftRead",
                     "kMeshStore", "kMeshStoreY", "kMeshLift", "kMapIndex", "kWaterTest", "kMapHeight", "kMapWidth",
                     "kMapFlat", "kCoastSite", "kCoastPushes", "kQuadLoop", "kQuadStep", "kFrameCon", "kGridRow",
                     "kSelfBlit"}, names
    assert (cpp_va("kVA_SelfBlitCall"), cpp_va("kVA_Copy4")) == (0x46A93B, 0x5DFF00)
    assert re.findall(r"\bret\s+0x[0-9A-Fa-f]+", naked_body("ThunkSelfBlit")) == ["ret  0x1C"]
    assert "Repoint(kVA_SelfBlitCall, reinterpret_cast<void*>(&ThunkSelfBlit))" in FIX
    # mapscroll checks the same call site: it must accept the coast clip's re-pointed call, and report its own shift
    ms = (SRC_DIR / "mapscroll.cpp").read_text(encoding="utf-8")
    assert "!CoastClipOwnsSelfBlit(At(kVA_SiteSelfBlit))" in ms and "CoastClipCanvasShifted(canvas, dx, dy);" in ms
    assert re.search(r"kFrameLift\s*=\s*-0x40;", FIX) and re.search(r"kFrameMesh\s*=\s*-0x188;", FIX)


@pytest.fixture(scope="module", params=["bak", "vanilla", "baked"])
def image(request, pristine_bytes):
    if request.param == "bak":
        return pefile.PE(str(BAK), fast_load=True)
    if request.param == "vanilla":
        return pefile.PE(data=pristine_bytes, fast_load=True)
    return pefile.PE(str(request.getfixturevalue("baked_exe")), fast_load=True)


def rd(pe, va, n):
    return pe.get_data(va - pe.OPTIONAL_HEADER.ImageBase, n)


def call_target(pe, va):
    b = rd(pe, va, 5)
    assert b[0] == 0xE8
    return va + 5 + struct.unpack("<i", b[1:])[0]


def test_checked_bytes_match_every_exe(image):
    for va, name in install_checks():
        want = cpp_bytes(name)
        assert rd(image, va, len(want)) == want, (hex(va), name)
    assert call_target(image, BLIT_CALL) == BLIT
    assert call_target(image, COAST_CALL) == COAST
    assert call_target(image, 0x46A93B) == 0x5DFF00
    assert rd(image, 0x5DFF27, 3) == bytes.fromhex("C21C00")              # Buffer_copy_4: ret 0x1C (its early exit)
    # 0x464DBA's `jmp short` lands on the blit call: the uranium path shares it
    assert 0x464DBF + 2 + rd(image, 0x464DBF, 2)[1] == BLIT_CALL


def test_checked_bytes_mean_what_the_thunk_assumes(image):
    """The anchors are the instructions the thunk relies on, not just any bytes: the frame slots are gen_terrain_poly's
    y1 / x1 loads, the diamond fill stores 0x7D3C0C (the first corner's y) in the loop that writes POINT[4] 0x7D3C08."""
    assert rd(image, 0x463301, 3) == bytes.fromhex("8B5D24")              # mov ebx, [ebp+0x24]  (y1)
    assert rd(image, 0x463313, 3) == bytes.fromhex("8B7520")              # mov esi, [ebp+0x20]  (x1)
    fill = rd(image, 0x4640BC, 7)
    assert fill[:3] == bytes.fromhex("C745C8") and struct.unpack("<I", fill[3:])[0] == 0x7D3C0C


def test_frame_and_map_anchors_mean_what_the_thunk_reads(image):
    """[ebp-0x40] is the tile's mean corner lift (stored after the >> 2 of its four corners, read back to place the
    overlay); [ebp-0x188] is the 12-point mesh, written x / y and lifted by the corner loop; the map index and water test
    are the engine's own (MapHalfX 0x68FAF0, & 0xE0 < 0x60), the height global MapAreaY 0x949874."""
    assert rd(image, 0x463485, 6) == bytes.fromhex("C1FE02" "8975C0")       # sar esi, 2 ; mov [ebp-0x40], esi
    assert rd(image, 0x464D2E, 3) == bytes.fromhex("8B45C0")                 # mov eax, [ebp-0x40] (y = top - lift)
    assert rd(image, 0x463EB8, 7) == bytes.fromhex("89841578FEFFFF")    # x at -0x188 ...
    assert rd(image, 0x463EC6, 7) == bytes.fromhex("898C157CFEFFFF")    # ... y at -0x184
    assert rd(image, 0x4640F1, 7) == bytes.fromhex("8DBCC57CFEFFFF")
    assert rd(image, 0x464C28, 7) == bytes.fromhex("0FAF05F0FA6800") and rd(image, 0x464C48, 5) == bytes.fromhex("24E083F860")
    assert rd(image, 0x46330B, 6) == bytes.fromhex("3B1D74989400")       # cmp ebx, [MapAreaY]
    assert rd(image, 0x46331A, 6) == bytes.fromhex("3B3570989400")       # cmp esi, [g_map_width_tiles]
    assert rd(image, 0x464BCB, 6) == bytes.fromhex("8A0D8C989400")       # mov cl, [MapToggleFlat]


def test_coast_call_contract(image):
    """Texture_draw_coast_2 returns with ret 0x20 (its 8 args); the 8 pushes put the canvas ([ebp+8]) first, the quadrant
    polygon (lea [ebp+esi-0x2E8], local_2ec) second and the point count 4 sixth. Between the overlay and the coast the
    border pass writes 0 / 1 into the lift slot [ebp-0x40] (why the coast hook does not read it); the tile's diamond
    0x7D3C08 is written only by the corner loop before the overlay (the code after it reads it or passes it on)."""
    assert rd(image, 0x623FBC, 3) == bytes.fromhex("C22000") and rd(image, 0x624623, 3) == bytes.fromhex("C22000")
    assert rd(image, 0x465460, 0x17) == bytes.fromhex("50" "51" "8B4D08" "6A04" "52" "68A0E87600" "8D843518FDFFFF" "53" "50" "51")
    assert rd(image, 0x465198, 7) == bytes.fromhex("C745C000000000") and rd(image, 0x4652A4, 7) == bytes.fromhex("C745C001000000")


def test_callee_contract(image):
    """Sprite_blit_scaled_core cleans its 4 args: the caller does not adjust esp after the call; the 4 pushes on both
    paths are y, x, key, dest (dest = [ebp+8], gen_terrain_poly's canvas)."""
    assert rd(image, BLIT_CALL + 5, 3) == bytes.fromhex("8B45D4")         # mov eax,[ebp-0x2C]: no add esp
    assert rd(image, 0x464DD2, 0x11) == bytes.fromhex("52" "51" "8B4D08" "25FF000000" "50" "51" "B92CA77800")
    assert rd(image, 0x464DA7, 0x13) == bytes.fromhex("52" "8B5508" "51" "8B0D08A77800" "81E1FF000000" "51" "52")


def test_gen_terrain_poly_is_cdecl_with_the_tile_at_args_7_8():
    """gen_map pushes (..., x, y, px, py) -- edi = x and ebx = y here -- and cleans 0x30 (10 args + 2 of the next
    call): cdecl, so [ebp+0x20] / [ebp+0x24] are args 7 / 8."""
    pe = pefile.PE(str(BAK), fast_load=True)
    assert call_target(pe, 0x469E47) == 0x4632D0
    assert rd(pe, 0x469E35, 2) == bytes.fromhex("5357")                   # push ebx (y) ; push edi (x)
    assert rd(pe, 0x469E53, 3) == bytes.fromhex("83C430")


def test_grid_and_quadrant_anchors_mean_what_the_thunks_read(image):
    """MapWin_tile_to_pixel's row term: py = (y - [con+0x1DDA8] - 1) * [con+0x1DDC0] + [con+0x1DDB0] - mean altitude;
    gen_terrain_poly's Console is its 2nd arg (edi = [ebp+0xC], the ecx of the corner get_alt calls); the coast loop
    walks 4 quadrants with esi = 0, 0x20, 0x40, 0x60 over [ebp+esi-0x2E8]; gen_map places each tile by tile_to_pixel
    before drawing it."""
    assert rd(image, 0x463349, 3) == bytes.fromhex("8B7D0C") and rd(image, 0x463446, 2) == bytes.fromhex("8BCF")
    assert rd(image, 0x463013, 6) == bytes.fromhex("8B86A8DD0100")       # mov eax, [esi+0x1DDA8]  (top row)
    assert rd(image, 0x465360, 7) == bytes.fromhex("33F6BB44667F00")
    assert rd(image, 0x46548A, 9) == bytes.fromhex("83C62081FB84667F00")
    assert call_target(image, 0x469E0E) == 0x462F00 and call_target(image, 0x469E47) == 0x4632D0


# Every absolute reference to the tile diamond POINT[4] 0x7D3C08..0x7D3C27 in the image. The coast hook reads the
# diamond at 0x46547C as the tile's own: between the corner loop that fills it (0x4640BC: mov [ebp-0x38], 0x7D3C0C,
# the pointer its stores go through) and the coast call, every reference must READ it or pass it on (to the
# polygon-drawing callees, which read their polygon arg).
DIAMOND_REFS = {
    0x40F387, 0x40F405, 0x40F41D, 0x4640BF, 0x464739, 0x4647BE, 0x4647CB, 0x4647EB, 0x4647F8, 0x464819, 0x46482D,
    0x464845, 0x464859, 0x464939, 0x464946, 0x464966, 0x464973, 0x464994, 0x4649A8, 0x4649C3, 0x4649D7, 0x464A76,
    0x464A83, 0x464AA3, 0x464AB0, 0x464AD1, 0x464AE5, 0x464B00, 0x464B14, 0x464BF6, 0x464C9D, 0x464CA3, 0x464D18,
    0x464F00, 0x46500F, 0x4650B7, 0x465336, 0x4655A7, 0x4655F6, 0x465A1F, 0x465A25, 0x465A2C, 0x465A33, 0x465CC1,
    0x465CF7, 0x465D7A, 0x465D97, 0x466AE1, 0x466BC9, 0x466BDF, 0x466BE5, 0x466C27, 0x46A956,
}


def test_nothing_writes_the_diamond_between_the_corner_loop_and_the_coast(image):
    import numpy as np
    import capstone
    lo, hi = 0x7D3C08, 0x7D3C28
    text = next(s for s in image.sections if s.Name.rstrip(b"\x00") == b".text")
    base = image.OPTIONAL_HEADER.ImageBase + text.VirtualAddress
    data = text.get_data()
    refs = set()
    for k in range(4):
        n = (len(data) - k) // 4
        v = np.frombuffer(data, "<u4", count=n, offset=k)
        refs |= {base + k + 4 * int(i) for i in np.nonzero((v >= lo) & (v < hi))[0]}
    assert refs == DIAMOND_REFS, (sorted(hex(a) for a in refs - DIAMOND_REFS), sorted(hex(a) for a in DIAMOND_REFS - refs))
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    md.detail = True
    code = rd(image, 0x4640C3, 0x46547C - 0x4640C3)
    for ins in md.disasm(code, 0x4640C3):
        if not any(ins.address <= r < ins.address + ins.size for r in DIAMOND_REFS):
            continue
        text_ = f"{ins.mnemonic} {ins.op_str}"
        if ins.mnemonic == "push" or (ins.mnemonic == "mov" and ins.operands[0].type == capstone.x86.X86_OP_REG):
            continue                                                         # a read, or the address passed on
        raise AssertionError(f"{ins.address:#x}: {text_} may write the diamond")


def test_self_copy_hook_shifts_only_a_whole_copy():
    """Buffer_copy_4 returns 0 when it copied (7: no data, 3: no lock) -- and 0 too when the destination clip cut the
    copy short or emptied it: the records move only for a 0 under a clip that is the whole canvas (+0x20, half-open),
    and only for a self-copy; any other 0 forgets the canvas's records."""
    body = FIX[FIX.index("int __cdecl OnSelfBlit"):FIX.index("void __declspec(naked) ThunkCoast")]
    assert "r == 0 && self == reinterpret_cast<void*>(args[0])" in body
    assert "k.l <= 0 && k.t <= 0 && k.r >= c.w && k.b >= c.h" in body and "g_shore.Forget(c.data);" in body
    assert re.search(r"kBufClip\s*=\s*0x20;", FIX)


def test_blit_hook_breaks_the_coast_draw():
    """OnBlit ends any coast draw being recorded (Shore::Break) before anything else: a tile's draw is a new draw."""
    body = FIX[FIX.index("int __cdecl OnBlit"):FIX.index("int __cdecl OnCoast")]
    assert body.index("g_shore.Break();") < body.index("g_clip.BeforeBlit")
