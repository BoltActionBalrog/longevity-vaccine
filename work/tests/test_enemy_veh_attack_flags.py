"""enemy_veh's attack flags (group enemy_veh_attack_flags): the baked enemy_veh sets VehAttackFlags to 3 in single
player too, not only in a network game.

The base game (SMACX) bug: battle_fight_2 0x506AF0 resolves a fight only when VehAttackFlags (0x93E904) has bit 2
(`if ((VehAttackFlags & 2) == 0) return 0;` after the setup). enemy_veh 0x579240, the AI mover's entry (AI factions,
and a player's automated units through Console_veh_turn), stores 3 only when MultiplayerActive is set. In single
player the flags keep what the last order left: every single-player order path passes 3 (action_go_to,
action_road_to, action_destroy through order_veh; action_arty sets 3), but after loading a save they are 0 until the
player gives one. Then an automated artillery unit with an enemy in range calls battle_fight, nothing is fought, the
unit keeps its moves and is picked again: the turn cannot be ended (harness 2026-12-23, SP4-SP6, stock exe). The
baked bytes drop the network-only jump, so enemy_veh stores the 3 a single-player order would have left.

Run on the baked image (flat_emu.Flat) from enemy_veh's MultiplayerActive read to its next call.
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
from flat_emu import Flat, SENT  # noqa: E402

START, NEXT_CALL = 0x579254, 0x57928D               # mov eax,[CurrentPlayerFaction] .. call do_all_non_input
JE_AT, VANILLA_JE = 0x579281, bytes.fromhex("74 0A")
FLAGS, MP_ACTIVE, PLAYER = 0x93E904, 0x93F660, 0x939284
VEHS = 0x952828


def flags_after(f, mp, start_flags, owner=3, player=5):
    f.w32(FLAGS, start_flags)
    f.w32(MP_ACTIVE, mp)
    f.w32(PLAYER, player)
    f.mu.mem_write(VEHS + 7 * 0x34 + 0xE, bytes([owner]))        # unit 7's faction
    edi = 7 * 0x34                                                  # enemy_veh's edi: veh * 0x34 (built before START)
    hit = f.run(START, stops=[NEXT_CALL], stack=(SENT,), ebx=7, edi=edi, ebp=f.sp0 - 0x100)
    assert hit == NEXT_CALL
    return f.r32(FLAGS)


@pytest.fixture(scope="module")
def baked(baked_exe):
    return Flat(baked_exe)


@pytest.fixture(scope="module")
def vanilla(baked_exe):
    f = Flat(baked_exe)
    f.mu.mem_write(JE_AT, VANILLA_JE)
    return f


def test_site_bytes(baked_exe, baked_thinker_exe):
    import pefile
    pe = pefile.PE(str(config.terranx_bak(required=True)), fast_load=True)
    off = pe.get_offset_from_rva(JE_AT - 2 - pe.OPTIONAL_HEADER.ImageBase)
    assert pe.__data__[off:off + 14] == bytes.fromhex("85 C0 74 0A C7 05 04 E9 93 00 03 00 00 00")
    for exe in (baked_exe, baked_thinker_exe):
        assert bytes(Flat(exe).mu.mem_read(JE_AT - 2, 14)) == bytes.fromhex("85 C0 90 90 C7 05 04 E9 93 00 03 00 00 00")


@pytest.mark.parametrize("start_flags", [0, 1, 2, 3])
@pytest.mark.parametrize("mp", [0, 1])
@pytest.mark.parametrize("owner", [3, 5])                           # an AI faction's unit, the local player's
def test_baked_sets_three_everywhere(baked, mp, start_flags, owner):
    assert flags_after(baked, mp, start_flags, owner=owner) == 3


@pytest.mark.parametrize("start_flags", [0, 1, 3])
def test_vanilla_single_player_keeps_the_leftover(vanilla, start_flags):
    """The control: the base game's bytes leave single player's flags as they were (0 after a load) and set 3 only
    in a network game."""
    assert flags_after(vanilla, 0, start_flags) == start_flags
    assert flags_after(vanilla, 1, start_flags) == 3
