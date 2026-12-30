"""alien_fauna's sea-native roll (group alien_fauna_shared_roll): the baked bytes at 0x522779 draw the C runtime
rand() 0x64601D instead of reading the machine's clock, so every machine of a network game spawns the same native.

The base game (SMACX) picks the sea native with `call [timeGetTime] ; test al,1 ; je 0x5227C1`: an even clock is an
Isle of the Deep (unit 9, with mind-worm cargo), an odd one a Sealurk (14). Each machine reads its own clock, so a
network game split on every such spawn (harness probe 2026-12-23: 6 of 6 runs drifted at turn 8 exactly when the two
machines' clock bits disagreed). rand() is reseeded from the same message seeds on every machine and stayed in step
in every probed run. Thinker 5.6.2 replaces alien_fauna with its own (gameturn.cpp: `game_rand() % 2`), so under
Thinker these bytes are never reached (thinker_overlap: alien_fauna 0x522180 dead, unconditional).

Run on the baked image (flat_emu.Flat): the real rand() runs; only _getptd (0x6491C3, TLS) is stood in for, handing
back a scratch per-thread block whose +0x14 is the generator state.
"""
from __future__ import annotations

import pathlib
import struct
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "scripts"))

pytest.importorskip("unicorn", reason="unicorn absent -- asm parity unverified")

import config  # noqa: E402
from flat_emu import Flat, SCRATCH, SENT  # noqa: E402

SITE, SEALURK, ISLE = 0x522779, 0x522783, 0x5227C1
RAND, GETPTD = 0x64601D, 0x6491C3
PTD = SCRATCH + 0x100
CLOCK, TGT_IAT = SCRATCH + 0x300, 0x669368          # a stub for timeGetTime, and its import slot
VANILLA = bytes.fromhex("FF 15 68 93 66 00")        # call dword ptr [timeGetTime]
FOLLOW = bytes.fromhex("A8 01 74 3E")               # test al,1 ; je 0x5227C1 (unchanged)


def lcg(s):
    s = (s * 0x343FD + 0x269EC3) & 0xFFFFFFFF
    return s, (s >> 16) & 0x7FFF


def state_for(parity):
    """A generator state whose next rand() value has the given low bit."""
    s = 0x0B4B55F0
    while lcg(s)[1] & 1 != parity:
        s += 1
    return s


@pytest.fixture(scope="module")
def flat(baked_exe):
    return Flat(baked_exe)


def test_site_bytes(baked_exe, baked_thinker_exe):
    bak = pathlib.Path(config.terranx_bak(required=True))
    for exe in (baked_exe, baked_thinker_exe):
        f = Flat(exe)
        got = bytes(f.mu.mem_read(SITE, 10))
        rel = struct.unpack_from("<i", got, 1)[0]
        assert got[0] == 0xE8 and (SITE + 5 + rel) & 0xFFFFFFFF == RAND, got.hex()
        assert got[5] == 0x90 and got[6:] == FOLLOW
    import pefile
    pe = pefile.PE(str(bak), fast_load=True)
    off = pe.get_offset_from_rva(SITE - pe.OPTIONAL_HEADER.ImageBase)
    assert pe.__data__[off:off + 10] == VANILLA + FOLLOW


@pytest.mark.parametrize("parity,want", [(0, ISLE), (1, SEALURK)])
def test_roll_picks_by_rand(flat, parity, want):
    s0 = state_for(parity)
    flat.w32(PTD + 0x14, s0)
    regs = dict(ebx=0x2A, esi=0x47, edi=5, ebp=SCRATCH + 0x8000)
    hit = flat.run(SITE, stops={GETPTD: lambda f: f.ret(eax=PTD), ISLE: None, SEALURK: None}, stack=(SENT,), **regs)
    assert hit == want
    s1, v = lcg(s0)
    assert flat.r32(PTD + 0x14) == s1                 # exactly one draw
    assert flat.reg("eax") == v                       # the value the branch tested
    for k, v0 in regs.items():                        # what the spawn code reads next: x, y, count, frame
        assert flat.reg(k) == v0, k
    assert flat.reg("esp") == flat.sp0                # the call returned; nothing left on the stack


def _pick_with_clock(f, clock, seen):
    """The native the site picks when the machine's clock reads `clock` (the timeGetTime import is pointed at a stub
    that counts its calls in `seen`) and the generator holds an even next value."""
    def tgt(fm):
        seen.append(clock)
        return fm.ret(eax=clock)
    f.w32(TGT_IAT, CLOCK)
    f.w32(PTD + 0x14, state_for(0))
    return f.run(SITE, stops={GETPTD: lambda fm: fm.ret(eax=PTD), CLOCK: tgt, ISLE: None, SEALURK: None},
                 stack=(SENT,))


def test_clock_does_not_decide(baked_exe):
    """Two machines whose clocks disagree pick the same native: the baked site never reads the clock. The control
    runs the base game's bytes on the same image and shows the two clocks then split."""
    seen = []
    f = Flat(baked_exe)
    assert {_pick_with_clock(f, c, seen) for c in (0x1000, 0x1001)} == {ISLE}
    assert seen == []
    g = Flat(baked_exe)
    g.mu.mem_write(SITE, VANILLA)
    assert [_pick_with_clock(g, c, seen) for c in (0x1000, 0x1001)] == [ISLE, SEALURK]
    assert seen == [0x1000, 0x1001]
