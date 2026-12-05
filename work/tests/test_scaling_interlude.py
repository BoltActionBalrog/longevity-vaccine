"""The interlude (story screen) text column: scaling_laws.interlude_text_rect, its port thunk_interlude_clamp v2.

GitHub issue #11: on a 32:9 3840x1080 screen the interlude text ran across ~2/3 of the screen before wrapping.  Cause
(measured below on the pristine bytes): vanilla derives the column from the fullscreen client rect -- 1/6 insets, then
the right edge pulled in by a third of the inset width -- so the column is ~11/18 of the SCREEN WIDTH while the font
scales only by g.  Law: the column is vanilla's on the 4:3 reference client (64g wide), left-anchored where vanilla
anchors it; g <= 16 vanilla.

  * the law's vanilla half reproduces the PRISTINE bytes 0x45F402..0x45F4A4 (Unicorn) on every client rect swept;
  * the baked exe (conftest's baked_exe) runs the same bytes through the detour and lands on interlude_text_rect;
  * the law's properties: a pure narrowing, exact at every W = 64g, 601 x g/16 (+-1) on every wider screen;
  * assemble_credits.py reproduces the yaml's thunk and site bytes.

One emulator per image per module (the image maps once); each case runs ~70 instructions.
"""
from __future__ import annotations

import pathlib
import re
import struct
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import scaling_laws as SL  # noqa: E402

START, RESUME = 0x45F402, 0x45F4A4        # lea esi,[edi+0xA14] .. the instruction after the left clamp
G_SCALE = 0x668740
OBJ, STACK = 0x30000000, 0x31000000
CLIENT, TEXT = 0x474, 0xA14

RESOLUTIONS = [(1024, 768), (1152, 864), (1280, 720), (1280, 960), (1280, 1024), (1366, 768), (1400, 1050),
               (1440, 1080), (1600, 900), (1600, 1200), (1680, 1050), (1920, 1080), (1920, 1200), (1920, 1440),
               (2048, 1536), (2560, 1080), (2560, 1440), (2560, 1600), (2560, 1920), (3440, 1440), (3840, 1080),
               (3840, 1600), (3840, 2160), (5120, 1440), (5120, 2160), (5120, 2880), (7680, 2160), (7680, 4320)]
ULTRAWIDE = (3840, 1080)


# ---------------------------------------------------------------- the law alone
def test_vanilla_column_is_eleven_eighteenths_of_the_screen():
    """The cause, in numbers: vanilla's column at the issue's screen and at 4:3."""
    assert SL.interlude_vanilla_rect((0, 0, 1024, 768)) == (170, 128, 626, 640)
    l, _, r, _ = SL.interlude_vanilla_rect((0, 0, *ULTRAWIDE[:1], ULTRAWIDE[1]))
    assert (l, r) == (640, 2347)                       # left clamp -> 34: 2313 px of text at 3840x1080
    g = SL.popup_g(*ULTRAWIDE)
    assert g == 22
    L, T, R, B = SL.interlude_text_rect((0, 0, *ULTRAWIDE), g)
    assert (L, R, R - L) == (34, 861, 827)             # 601 x 22/16 = 826.4
    assert (T, B) == (180, 900)                        # the vertical box is vanilla's


def test_law_properties_over_every_screen():
    for w in range(640, 8001, 16):
        for h in range(480, 4801, 16):
            g = SL.popup_g(w, h)
            client = (0, 0, w, h)
            v = SL.interlude_vanilla_rect(client)
            vl = min(v[0], SL.popup_scale_floor(SL.INTERLUDE_LEFT_CLAMP, g))
            L, T, R, B = SL.interlude_text_rect(client, g)
            assert (L, T, B) == (vl, v[1], v[3]), (w, h)            # only the right edge moves
            assert R <= v[2], (w, h)                                # a pure narrowing
            if g <= SL.NATIVE_G or w == 64 * g:
                assert R == v[2], (w, h)                            # lo-res gate; exact at every 4:3 reference
            else:
                # each edge within 1 px of vanilla's 1024x768 edge (25, 626) x g/16; the width, the sum of the two
                # roundings, within 1.5 (L floors as shipped, R is vanilla's own arithmetic on the 64g client)
                assert 0 <= 25 * g / 16 - L < 1 and abs(R - 626 * g / 16) <= 1, (w, h, g, L, R)
                assert abs((R - L) - 601 * g / 16) < 1.5, (w, h, g, R - L)
                assert R - L <= v[2] - vl
            # the nudged sections move T/B only
            n = SL.interlude_text_rect(client, g, nudged=True)
            d = SL.popup_scale_floor(SL.INTERLUDE_NUDGE, g)
            assert n == (L, T + d, R, B + d)


def test_client_offset_shifts_the_column_rigidly():
    for w, h in RESOLUTIONS:
        g = SL.popup_g(w, h)
        a = SL.interlude_text_rect((0, 0, w, h), g)
        b = SL.interlude_text_rect((40, 0, 40 + w, h), g)
        assert b[2] - 40 == a[2]


def test_four_by_three_reference_screens_are_untouched():
    for g in range(SL.G_MIN, SL.G_MAX + 1):
        w, h = 64 * g, 48 * g
        assert SL.popup_g(w, h) == g
        assert SL.interlude_text_rect((0, 0, w, h), g)[2] == SL.interlude_vanilla_rect((0, 0, w, h))[2]


# ---------------------------------------------------------------- the bytes
def _emu(path: pathlib.Path):
    unicorn = pytest.importorskip("unicorn", reason="unicorn absent - asm parity unverified")
    import pefile
    from unicorn import UC_ARCH_X86, UC_MODE_32, Uc
    pe = pefile.PE(str(path), fast_load=True)
    img = pe.get_memory_mapped_image()
    base = pe.OPTIONAL_HEADER.ImageBase
    uc = Uc(UC_ARCH_X86, UC_MODE_32)
    size = (len(img) + 0xFFF) & ~0xFFF
    uc.mem_map(base, size)
    uc.mem_write(base, img)
    uc.mem_map(OBJ, 0x2000)
    uc.mem_map(STACK - 0x10000, 0x20000)
    del unicorn
    return uc


def _run(uc, client, g):
    from unicorn.x86_const import (UC_X86_REG_EBP, UC_X86_REG_EBX, UC_X86_REG_EDI, UC_X86_REG_ESI,
                                   UC_X86_REG_ESP)
    uc.mem_write(OBJ, b"\0" * 0x2000)
    uc.mem_write(OBJ + CLIENT, struct.pack("<4i", *client))
    uc.mem_write(G_SCALE, struct.pack("<i", g))
    uc.reg_write(UC_X86_REG_EDI, OBJ)
    uc.reg_write(UC_X86_REG_ESP, STACK)
    uc.reg_write(UC_X86_REG_EBP, STACK + 0x100)
    uc.reg_write(UC_X86_REG_EBX, 0x1234567)
    uc.emu_start(START, RESUME, count=500)
    assert uc.reg_read(UC_X86_REG_ESP) == STACK                     # balanced
    assert uc.reg_read(UC_X86_REG_EBX) == 0x1234567                 # callee-saved register restored
    assert uc.reg_read(UC_X86_REG_ESI) == OBJ + TEXT
    from unicorn.x86_const import UC_X86_REG_EAX
    l, t, r, b = struct.unpack("<4i", uc.mem_read(OBJ + TEXT, 16))
    return uc.reg_read(UC_X86_REG_EAX), (l, t, r, b)


def _clients():
    out = []
    for w, h in RESOLUTIONS:
        out.append(((0, 0, w, h), SL.popup_g(w, h)))
    for w in range(1024, 7681, 97):
        for h in (768, 900, 1080, 1440, 2160):
            out.append(((0, 0, w, h), SL.popup_g(w, h)))
    out += [((40, 10, 40 + 3840, 10 + 1080), 22), ((7, 0, 7 + 2560, 1440), 30)]
    return out


@pytest.fixture(scope="module")
def pristine_uc(bak_path):
    return _emu(bak_path)


@pytest.fixture(scope="module")
def baked_uc(baked_exe):
    return _emu(baked_exe)


def test_pristine_bytes_are_the_laws_vanilla_half(pristine_uc):
    for client, g in _clients():
        eax, (l, t, r, b) = _run(pristine_uc, client, g)
        v = SL.interlude_vanilla_rect(client)
        lv = min(v[0], SL.INTERLUDE_LEFT_CLAMP)
        assert eax == lv and (t, r, b) == v[1:], (client, (l, t, r, b), v)


def test_baked_bytes_land_on_the_law(baked_uc):
    seen_cap = 0
    for client, g in _clients():
        for gg in sorted({g, SL.G_MIN}):                          # the measured g, and the lo-res gate on the same screen
            eax, (l, t, r, b) = _run(baked_uc, client, gg)
            L, T, R, B = SL.interlude_text_rect(client, gg)
            assert (eax, t, r, b) == (L, T, R, B), (client, gg, (eax, t, r, b), (L, T, R, B))
            seen_cap += R < SL.interlude_vanilla_rect(client)[2]
    assert seen_cap > 100                                           # the sweep really exercises the cap


# ---------------------------------------------------------------- the assembler reproduces the yaml
def test_assembler_reproduces_the_yaml():
    pytest.importorskip("keystone", reason="keystone absent - assembler parity unverified")
    import apply_patches as ap
    out = subprocess.run([sys.executable, str(ROOT / "scripts" / "assemble_credits.py")], capture_output=True,
                         text=True, cwd=str(ROOT / "scripts"), timeout=120, check=True).stdout
    m = re.search(r"^thunk_interlude_clamp @ pcave2\+0x([0-9A-F]+) .*OK\n([0-9A-F ]+)\n", out, re.M)
    assert m, out
    site = re.search(r"^site Interlude_exec\.clamp .*@ 0x45F49A len=10: ([0-9A-F ]+)$", out, re.M)
    assert site, out
    doc = ap._yaml_load(pathlib.Path(ap.DEFAULT_PATCHES).read_text(encoding="utf-8"))
    entry = [c for cave in doc["code_caves"] for c in (cave.get("contents") or []) if c["id"] == "thunk_interlude_clamp"]
    assert len(entry) == 1
    off = entry[0]["offset"]
    assert (int(off, 16) if isinstance(off, str) else off) == int(m.group(1), 16)
    assert entry[0]["bytes"].split() == m.group(2).split()
    s = [x for x in doc["sites"] if x["id"] == "Interlude_exec.clamp"]
    assert len(s) == 1 and s[0]["new_bytes"].split() == site.group(1).split()
