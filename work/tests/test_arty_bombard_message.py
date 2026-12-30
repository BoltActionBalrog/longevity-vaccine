"""The AI mover's artillery bombard message (group arty_bombard_message_order): the two baked sites in enemy_move send
message 0x2413 as message_data(0x2413, 0, veh, x, y, 0), the order the receiver reads, instead of the base game's
message_data(0x2413, veh, x, y, 0, 0).

The base game (SMACX) bug: in a network game, a local player's automated artillery unit ("Automate Unit", "Place
Unit On Alert") that picks an empty square to bombard reaches 0x56F815 or 0x578D5A. message_data 0x592EE0 builds the
packet from (msg, dest, p1, p2, p3, p4); the receiver (0x536A89) calls action_destroy(p1, 0, p2, p3). The unit number
went to `dest` and x to p1, so every machine ran action_destroy on unit x at square (y, 0), the artillery never
fired, kept its moves and was picked again: an endless loop and a turn that cannot end (harness 2026-12-23:
stock PRACX 3 of 3, our build 1 of 1). The human path (0x4CD1B2) sends (0x2413, 0, veh, x, y, 0).

Run on the baked image (flat_emu.Flat) from the instruction that loads x and y to message_data's entry, where the
six arguments are read off the stack.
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
from flat_emu import Flat, SCRATCH, SENT  # noqa: E402

MESSAGE_DATA = 0x592EE0
FRAME = SCRATCH + 0x8000                            # ebp: x at [ebp-4], y at [ebp-8]
VEH, X, Y = 122, 6, 58                              # the harness's run N6: unit 122 bombarding (6,58)
# (start, the 7 rewritten bytes' address, vanilla bytes, baked bytes)
SITES = {
    "site1": (0x56F808, 0x56F80E, "6A 00 6A 00 50 51 56", "6A 00 50 51 56 6A 00"),
    "site2": (0x578D4D, 0x578D53, "6A 00 6A 00 51 52 56", "6A 00 51 52 56 6A 00"),
}


def args_sent(f, start):
    f.w32(FRAME - 4, X)
    f.w32(FRAME - 8, Y)
    hit = f.run(start, stops=[MESSAGE_DATA], stack=(SENT,), esi=VEH, ebp=FRAME, ebx=0x33, edi=0x44)
    assert hit == MESSAGE_DATA
    esp = f.reg("esp")
    return [f.s32(esp + 4 * i) for i in range(1, 7)]


@pytest.fixture(scope="module")
def baked(baked_exe):
    return Flat(baked_exe)


@pytest.fixture(scope="module")
def vanilla(baked_exe):
    """The base game's bytes at both sites, on the same image."""
    f = Flat(baked_exe)
    for _, at, old, _new in SITES.values():
        f.mu.mem_write(at, bytes.fromhex(old))
    return f


def test_site_bytes(baked_exe, baked_thinker_exe):
    import pefile
    pe = pefile.PE(str(config.terranx_bak(required=True)), fast_load=True)
    for _, at, old, new in SITES.values():
        off = pe.get_offset_from_rva(at - pe.OPTIONAL_HEADER.ImageBase)
        assert pe.__data__[off:off + 12] == bytes.fromhex(old + " 68 13 24 00 00")
        for exe in (baked_exe, baked_thinker_exe):
            assert bytes(Flat(exe).mu.mem_read(at, 12)) == bytes.fromhex(new + " 68 13 24 00 00")


@pytest.mark.parametrize("site", SITES)
def test_baked_sends_the_receivers_order(baked, site):
    assert args_sent(baked, SITES[site][0]) == [0x2413, 0, VEH, X, Y, 0]
    assert baked.reg("ebx") == 0x33 and baked.reg("edi") == 0x44


@pytest.mark.parametrize("site", SITES)
def test_vanilla_sends_the_unit_as_addressee(vanilla, site):
    """The control: the base game's bytes put the unit in the addressee slot and x where the unit belongs."""
    assert args_sent(vanilla, SITES[site][0]) == [0x2413, VEH, X, Y, 0, 0]
