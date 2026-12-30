"""base_build's garrison-speed term (group base_build_no_garrison_read): the baked bytes at 0x4FD52D compute vanilla's
term for a real unit and 1 when the base's tile has none, instead of reading Vehs[-1].

The engine's AI production chooser base_build 0x4F81A0 keeps stack_fix(veh_at(base tile)) in [ebp-0x4c]: -1 when no
unit stands on the base's own tile. Vanilla then reads Vehs[-1].unit_id = the word at 0x9527FE, the high half of the
heap pointer Reactor[0].name_short, and divides a score by Chassis[Units[that].chassis_id].speed / move_rate_roads + 1.
The heap differs between machines, so two machines of a network game choose different builds (harness probe
2026-12-23: 7 of 26 runs drifted at turn 8 on one AI base, stock PRACX exe included).

Run on the baked image (flat_emu.Flat), the 58 bytes alone, from 0x4FD52D to 0x4FD567 (`mov eax,ebx`, which only
reads ebx). The tables the term reads (Vehs, Units, Chassis, Rules) are written by each test: the exe's image holds
them zeroed, the game fills them from alphax.txt.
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

from unicorn import UC_HOOK_MEM_READ  # noqa: E402

import config  # noqa: E402
from flat_emu import Flat, SCRATCH, SENT  # noqa: E402

SITE, END = 0x4FD52D, 0x4FD567
MOVSX, MOVSX_BYTES = 0x4FD538, bytes.fromhex("0F BF 82 32 28 95 00")   # movsx eax, word [edx+Vehs+0xA]
VEHS, UNITS, CHASSIS, MOVE_RATE = 0x952828, 0x9AB868, 0x94A330, 0x949738
REACTOR = 0x9527F8                                  # Reactor[4], 12 bytes each, ends where Vehs begins
FRAME = SCRATCH + 0x8000                            # ebp; the vehicle index sits at [ebp-0x4c]
VANILLA = bytes.fromhex(
    "8B 55 B4 8B C8 6B D2 34 83 C4 0C 0F BF 82 32 28 95 00 6B C0 34 33 D2 8A 90 8C B8 9A 00 8B C2 33 D2 8D 04 C0"
    " C1 E0 04 8A 90 78 A3 94 00 8B C2 99 F7 3D 38 97 94 00 40 0F AF C8")
SPEEDS = {0: 1, 1: 2, 2: 3, 3: 4, 4: 6, 5: 8, 6: 8, 7: 8, 8: 12}   # chassis id -> speed (alphax.txt #CHASSIS)


def setup_tables(f, poison_unit):
    """alphax.txt's chassis speeds, move_rate_roads 3, prototype u on chassis u % 9, and Vehs[i] = prototype i.
    `poison_unit` goes in the word vanilla reads for Vehs[-1] (the high half of Reactor[0].name_short)."""
    f.w32(MOVE_RATE, 3)
    for c, sp in SPEEDS.items():
        f.mu.mem_write(CHASSIS + c * 0x90 + 0x48, bytes([sp]))
    for u in range(64):
        f.mu.mem_write(UNITS + u * 0x34 + 0x24, bytes([u % 9]))
    for i in range(16):
        f.mu.mem_write(VEHS + i * 0x34 + 0xA, struct.pack("<h", i))
    f.mu.mem_write(VEHS - 0x34 + 0xA, struct.pack("<h", poison_unit))


def flat_with_read_log(exe):
    """A Flat whose data reads land in `f.reads` while it is a list. The hook goes in before the first run: Unicorn
    does not instrument a block it translated before a memory hook existed."""
    f = Flat(exe)
    f.reads = None
    f.mu.hook_add(UC_HOOK_MEM_READ, lambda uc, acc, a, size, val, u: f.reads.append(a) if f.reads is not None else None)
    return f


def run_term(f, veh, score=7, reads=None):
    """Run the 58 bytes with [ebp-0x4c] = veh and eax = the clamped score; returns ecx (score x term) and the regs."""
    f.w32(FRAME - 0x4C, veh)
    f.reads = reads
    try:
        regs = dict(eax=score, ebx=0x1900, esi=0x11, edi=0x22, ebp=FRAME)
        hit = f.run(SITE, stops=[END], stack=(SENT, 0x1234, 0x5678, 0x9ABC), **regs)
    finally:
        f.reads = None
    assert hit == END
    return {k: f.reg(k) for k in ("eax", "ecx", "ebx", "esi", "edi", "ebp", "esp")}


@pytest.fixture(scope="module")
def baked(baked_exe):
    f = flat_with_read_log(baked_exe)
    setup_tables(f, poison_unit=0x0B81)
    return f


@pytest.fixture(scope="module")
def vanilla(baked_exe):
    """The base game's 58 bytes on the same image: the reference for a real unit."""
    f = flat_with_read_log(baked_exe)
    f.mu.mem_write(SITE, VANILLA)
    setup_tables(f, poison_unit=0x0B81)
    return f


def test_site_bytes(baked_exe, baked_thinker_exe):
    bak = pathlib.Path(config.terranx_bak(required=True))
    import pefile
    pe = pefile.PE(str(bak), fast_load=True)
    off = pe.get_offset_from_rva(SITE - pe.OPTIONAL_HEADER.ImageBase)
    assert pe.__data__[off:off + len(VANILLA)] == VANILLA
    assert pe.__data__[off + len(VANILLA):off + len(VANILLA) + 2] == bytes.fromhex("8B C3")   # mov eax,ebx follows
    for exe in (baked_exe, baked_thinker_exe):
        got = bytes(Flat(exe).mu.mem_read(SITE, len(VANILLA) + 2))
        assert got[:len(VANILLA)] != VANILLA and got[len(VANILLA):] == bytes.fromhex("8B C3")
        # Thinker's modify_unit_limit checks the Vehs operand of this movsx at 0x4FD53B and repoints it at its own
        # vehicle array: the instruction keeps its address and its bytes.
        assert got[MOVSX - SITE:MOVSX - SITE + 7] == VANILLA[MOVSX - SITE:MOVSX - SITE + 7] == MOVSX_BYTES


@pytest.mark.parametrize("veh", range(9))
def test_real_unit_matches_vanilla(baked, vanilla, veh):
    """A unit on the tile: every chassis gives vanilla's term (speed / 3 + 1: 1, 1, 2, 2, 3, 3, 5, 3, 3)."""
    got, want = run_term(baked, veh), run_term(vanilla, veh)
    assert got == want
    assert got["ecx"] == 7 * (SPEEDS[veh] // 3 + 1)
    assert got["esp"] == baked.sp0 + 0xC                  # vanilla's add esp,0xc kept


def test_no_unit_term_is_one_and_reads_nothing_before_vehs(baked):
    """No unit on the tile (-1): the term is 1 and nothing below Vehs is read, whatever the Reactor bytes hold."""
    reads = []
    r = run_term(baked, -1, reads=reads)
    assert r["ecx"] == 7                                  # score x 1; eax is dead (mov eax,ebx follows)
    assert (r["ebx"], r["esi"], r["edi"], r["ebp"]) == (0x1900, 0x11, 0x22, FRAME)
    assert r["esp"] == baked.sp0 + 0xC
    assert reads and not [a for a in reads if REACTOR <= a < VEHS]
    for poison in (0, 3, 6, 0x0B80, 0x0B81):              # the heap pointer's high half on two machines, and more
        baked.mu.mem_write(VEHS - 0x34 + 0xA, struct.pack("<h", poison))
        assert run_term(baked, -1)["ecx"] == 7
    baked.mu.mem_write(VEHS - 0x34 + 0xA, struct.pack("<h", 0x0B81))


def test_vanilla_no_unit_reads_the_reactor_table(vanilla):
    """The control: the base game's bytes read Vehs[-1].unit_id (inside Reactor[0]) and their term follows it."""
    terms = set()
    for poison in (0, 3, 8):                              # chassis 0, 3, 8: speeds 1, 4, 12
        vanilla.mu.mem_write(VEHS - 0x34 + 0xA, struct.pack("<h", poison))
        reads = []
        terms.add(run_term(vanilla, -1, reads=reads)["ecx"] // 7)
        assert VEHS - 0x34 + 0xA in reads
    assert terms == {1, 2, 5}
    vanilla.mu.mem_write(VEHS - 0x34 + 0xA, struct.pack("<h", 0x0B81))
