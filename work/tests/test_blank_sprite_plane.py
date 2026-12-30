"""The blank sprite's plane (group blank_sprite_plane_init): the baked Sprite_create_blank writes the sprite's key into
its one-byte plane, so a blank sprite draws nothing.

The base game (SMACX) bug: Sprite_create_blank 0x5EAF3F sets a canvas of (w, h), a blit of 1x1 at (0,0) and a plane
of one byte from mem_get(1), and never writes that byte. Buffer_box_sprite draws a corner with the sprite's own key
(`mov al,[ebp+8]` at 0x5E2E09) and the keyed copy skips a pixel only when it equals the key, so the "blank" corner
draws one pixel of whatever the heap held. Measured on the production box of the base screen (harness 2026-12-23):
index 0 on first paint, in the stock exe too; after Datalinks the allocation returned a freed block and the pixel was
the low byte of its free-list link (108 at 1920x1080 and 3840x2160, 68 at 1600x1200).

Run on the baked image (flat_emu.Flat) from the function's entry to its return, mem_get emulated.
"""
from __future__ import annotations

import pathlib
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "scripts"))

pytest.importorskip("unicorn", reason="unicorn absent -- asm parity unverified")

import config  # noqa: E402
from flat_emu import SCRATCH, SENT, Flat  # noqa: E402

ENTRY, MEM_GET, SPRITE_SAVE = 0x5EAF3F, 0x5D4510, 0x5EAF8F
SITE = 0x5EAF73
VANILLA = bytes.fromhex("83 C4 04 89 46 04 F7 D8 1B C0 5E 24 FC 83 C0 04 C2 0C 00 90 90 90 90 90 90 90 90 90")
BAKED = bytes.fromhex("83 C4 04 89 46 04 85 C0 74 05 8A 4E 08 88 08 F7 D8 1B C0 5E 24 FC 83 C0 04 C2 0C 00")
SPRITE, PLANE = SCRATCH + 0x100, SCRATCH + 0x400
CALLERS = [0x40D424, 0x40E524, 0x48C3B0, 0x48D120, 0x613BF6, 0x613C10, 0x613C2A, 0x63CE76]
ESI = 0x1234ABCD


def create(f, w, h, key, garbage, plane=PLANE):
    """Sprite_create_blank(SPRITE, w, h, key) with mem_get returning `plane` (0 = no memory: emulated only, since the
    real mem_get exits on failure and the 4 = no memory path is dead). -> (eax, plane byte)."""
    f.mu.mem_write(SPRITE, b"\xEE" * 0x40)
    f.mu.mem_write(PLANE - 4, bytes([0xA5] * 4 + [garbage] + [0xA5] * 7))
    f.mu.mem_write(0, b"\x00" * 16)
    asked = []

    def mem_get(f):
        asked.append(f.r32(f.reg("esp") + 4))
        return f.ret(eax=plane)                       # cdecl: the caller pops its own argument

    hit = f.run(ENTRY, stops={MEM_GET: mem_get, SENT: None}, stack=(SENT, w, h, key), ecx=SPRITE, esi=ESI)
    assert hit == SENT
    assert asked == [1]
    assert f.reg("esp") == f.sp0 + 4 + 0xC            # ret 0xC
    assert f.reg("esi") == ESI
    return f.reg("eax"), f.mu.mem_read(PLANE, 1)[0]


def fields(f):
    key = f.mu.mem_read(SPRITE + 8, 1)[0]
    return [f.r32(SPRITE + o) for o in (0x04, 0x0C, 0x10, 0x14, 0x18, 0x1C, 0x20, 0x24)] + [key]


@pytest.fixture(scope="module")
def baked(baked_exe):
    return Flat(baked_exe)


@pytest.fixture(scope="module")
def vanilla(baked_exe):
    f = Flat(baked_exe)
    f.mu.mem_write(SITE, VANILLA)
    return f


def test_site_bytes(baked_exe, baked_thinker_exe):
    import pefile
    pe = pefile.PE(str(config.terranx_bak(required=True)), fast_load=True)
    off = pe.get_offset_from_rva(SITE - pe.OPTIONAL_HEADER.ImageBase)
    assert pe.__data__[off:off + len(VANILLA)] == VANILLA
    for exe in (baked_exe, baked_thinker_exe):
        f = Flat(exe)
        assert bytes(f.mu.mem_read(SITE, len(BAKED))) == BAKED
        assert SITE + len(BAKED) == SPRITE_SAVE                           # the rewrite ends where Sprite_save begins
        assert bytes(f.mu.mem_read(SPRITE_SAVE, 2)) == bytes.fromhex("6A FF")
        assert bytes(f.mu.mem_read(0x5E2E07, 5)) == bytes.fromhex("33 C0 8A 45 08")   # box_sprite: key = the sprite's


def test_every_caller_is_known(baked):
    """The fix reaches every blank sprite the game makes: these eight calls and no other."""
    assert sorted(baked.calls_to(ENTRY)) == CALLERS


@pytest.mark.parametrize("dims", [(6, 6), (8, 8), (15, 15), (1, 1)])
@pytest.mark.parametrize("key", [0, 9, 0x6C, 0xFF])
@pytest.mark.parametrize("garbage", [0x00, 0x09, 0x44, 0x6C, 0xFF])
def test_baked_plane_is_the_key(baked, dims, key, garbage):
    w, h = dims
    eax, px = create(baked, w, h, key, garbage)
    assert (eax, px) == (0, key)
    assert fields(baked) == [PLANE, w, 1, 1, w, h, 0, 0, key]
    assert bytes(baked.mu.mem_read(PLANE - 4, 4)) == b"\xA5" * 4          # one byte written, no more
    assert bytes(baked.mu.mem_read(PLANE + 1, 7)) == b"\xA5" * 7


@pytest.mark.parametrize("key", [0, 9, 0xFF])
def test_baked_no_memory_writes_nothing(baked, key):
    eax, px = create(baked, 6, 6, key, 0x44, plane=0)
    assert (eax, px) == (4, 0x44)
    assert baked.r32(SPRITE + 4) == 0
    assert bytes(baked.mu.mem_read(0, 16)) == b"\x00" * 16


@pytest.mark.parametrize("garbage", [0x00, 0x44, 0x6C])
def test_vanilla_leaves_the_plane_as_the_heap_had_it(vanilla, garbage):
    """The control: the base game's bytes return the same fields and never write the plane."""
    eax, px = create(vanilla, 6, 6, 9, garbage)
    assert (eax, px) == (0, garbage)
    assert fields(vanilla) == [PLANE, 6, 1, 1, 6, 6, 0, 0, 9]
    assert create(vanilla, 6, 6, 9, garbage, plane=0)[0] == 4
