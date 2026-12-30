"""g_faction_active is cleared at the faction picker's OWN exit, and no other set/clear of ours hides in engine code
Thinker 5.5 never runs.

THE BUG (2026-11-15, PRACX + Thinker 5.5, 4K): after a game started through Make Random Map / Customize (the faction
picker shown), the HUD MENU button's face banded (4K device-row runs 5,7,5,8,5,5) from its first hover for the rest of
the process.  g_faction_active is SET at the picker's build (thunk_factionwin_graphicwin, inside FactionPickWin_build
0x4887A0) and was CLEARED only by thunk_faction_show at the engine's call site in config_game (0x58A75A).  Thinker
replaces config_game and calls PickWin_init 0x4887A0 / PickWin_show_window 0x48A810 itself, so the clear never ran,
and thunk_faction_portrait (FlatButton's state-sprite Sprite_draw_2 @0x607F43) drew every >32-px state sprite at g/16
from (0,0) before thunk_btn_2dscale's zoom: the face enlarged twice.  t_fpw_exit clears the flag at exec's own exit.

  1. Emulation (baked exe vs the clean PRACX base): FactionPickWin_exec returns the same eax / esi / esp / EFLAGS as
     vanilla, the flag is still set while its modal pump runs, and it is 0 at the exit where the base leaves it 1
     (the bug, kept visible).
  2. Census: every patches.yaml site that lies inside an engine function Thinker 5.5 makes unreachable BY DIRECT
     CALLS (a write_jump target, or a function not taken by address whose every E8 call site Thinker re-points or
     that lies in such a function, and that Thinker's own code does not call back) is listed in DEAD_UNDER_THINKER
     with the reason it is harmless.  A new entry means a site that silently stops running under Thinker -- a set
     without its clear, a scale without its restore -- and needs the same treatment.
     NOT SEEN by the census: functions reached through a pointer Thinker replaces (its write_offset callbacks /
     vtable slots: anything taken by address is treated as live), E9 tail-jump edges, function ends the _extent
     heuristic misjudges, uimod.dll's run-time patches, and a set/clear pair split across LIVE code Thinker merely
     calls in a different order.  It is a tripwire for the config_game class of bug, not proof of the rest.
  3. The same census on the PINNED Thinker's own source (5.6.2), with the conflict checker's bypass pass as a second
     measure that also sees a function Thinker replaces through a pointer slot.  5.6.2 replaces the faction picker
     and BaseWin_on_status, so fifteen sites of ours no longer run there.  All fifteen have their Thinker-path
     twins and are accounted for in DEAD_SINCE_THINKER_562: the thirteen picker sites by entry wrappers of the
     engine functions Thinker's picker calls, the two base-screen rail sites by Thinker's own slide pointers,
     re-pointed at the rail thunks (restored by test, not yet seen in game).  An entry there is not a sentence: it
     names the test that proves its replacement runs on THINKER'S path, and that test must exist and ask about the
     wrapper (or name the site) the entry claims.  A wrapper that RUNS is not yet a wrapper that does the site's
     work, so a picker entry also names its MUTANTS (thinker_pick_mutants.py): the wrapper with the one job the entry
     claims taken out, under which test_thinker_picker_mutants.py shows the named test fails.  An entry whose
     mutant, or whose mutant runner, is gone is refused.  A site with nothing doing its work yet goes, by name and with
     the package that closes it, into KNOWN_OPEN_UNDER_THINKER_562 (empty today).  That list is NOT an account --
     the tests fail when a site joins the dead code without being listed, and when a listed site is no longer open.
"""
from __future__ import annotations

import bisect
import collections
import re
import struct
import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(_SCRIPTS))

import thinker_overlap as T  # noqa: E402

pefile = pytest.importorskip("pefile")
unicorn = pytest.importorskip("unicorn")
capstone = pytest.importorskip("capstone")
from unicorn import Uc, UC_ARCH_X86, UC_MODE_32  # noqa: E402
from unicorn.x86_const import (UC_X86_REG_EAX, UC_X86_REG_ECX, UC_X86_REG_EFLAGS, UC_X86_REG_ESI,  # noqa: E402
                               UC_X86_REG_ESP)

FPW_EXEC = 0x48A810                 # FactionPickWin_exec (Thinker: PickWin_show_window)
G_FACTION_ACTIVE = 0xA0D2D0         # pcave2 + 0x12D0
RESULT_OFF = 0x5DA8                 # exec's return value [esi+0x5da8]

THIS = 0x00300000
VTBL = 0x00310000
STUBS = 0x00320000
MAGIC = 0x00330000
PUMP_SAW = STUBS + 0x100            # where the pump stub records the flag it saw
STACK_TOP = 0x00F00000


def _sections(path: Path):
    pe = pefile.PE(str(path), fast_load=True)
    ib = pe.OPTIONAL_HEADER.ImageBase
    out = []
    for s in pe.sections:
        vsize = max(s.Misc_VirtualSize, s.SizeOfRawData)
        data = s.get_data()[:vsize]
        out.append((ib + s.VirtualAddress, data + b"\x00" * (((vsize + 0xFFF) & ~0xFFF) - len(data))))
    pe.close()
    return out


def _run_exec(path: Path, flag_in: int) -> dict:
    """Run FactionPickWin_exec with its three virtual calls stubbed to their RET-imm contracts."""
    uc = Uc(UC_ARCH_X86, UC_MODE_32)
    for va, data in _sections(path):
        base = va & ~0xFFF
        uc.mem_map(base, ((va + len(data) + 0xFFF) & ~0xFFF) - base)
        uc.mem_write(va, data)
    for page in (THIS, VTBL, STUBS, MAGIC):
        uc.mem_map(page, 0x10000)
    if not any(r[0] <= G_FACTION_ACTIVE <= r[1] for r in uc.mem_regions()):   # the clean base has no pcave2
        uc.mem_map(G_FACTION_ACTIVE & ~0xFFF, 0x1000)
    uc.mem_map(STACK_TOP - 0x10000, 0x10000)
    # vtbl[+0xF8] redraw (no args), vtbl[+4] (1 arg), vtbl[+0xE4] the modal pump (3 args): thiscall, callee cleans.
    # The pump stub records the flag it sees (mov eax,[flag]; mov [PUMP_SAW],eax): the hover redraws run in the pump,
    # so the flag must still be set there -- a clear placed before the pump would pass the exit checks alone.
    uc.mem_write(STUBS, bytes.fromhex("C3"))
    uc.mem_write(STUBS + 0x10, bytes.fromhex("C2 04 00"))
    uc.mem_write(STUBS + 0x20, b"\xA1" + struct.pack("<I", G_FACTION_ACTIVE) + b"\xA3" + struct.pack("<I", PUMP_SAW)
                 + bytes.fromhex("C2 0C 00"))
    uc.mem_write(PUMP_SAW, struct.pack("<I", 0xDEADBEEF))
    uc.mem_write(VTBL + 0xF8, struct.pack("<I", STUBS))
    uc.mem_write(VTBL + 0x04, struct.pack("<I", STUBS + 0x10))
    uc.mem_write(VTBL + 0xE4, struct.pack("<I", STUBS + 0x20))
    uc.mem_write(THIS, struct.pack("<I", VTBL))
    uc.mem_write(THIS + RESULT_OFF, struct.pack("<I", 0x1234ABCD))
    uc.mem_write(G_FACTION_ACTIVE, struct.pack("<I", flag_in))
    esp0 = STACK_TOP - 0x1000
    uc.mem_write(esp0, struct.pack("<I", MAGIC))
    uc.reg_write(UC_X86_REG_ESP, esp0)
    uc.reg_write(UC_X86_REG_ECX, THIS)
    uc.reg_write(UC_X86_REG_ESI, 0x5E5E5E5E)
    uc.reg_write(UC_X86_REG_EFLAGS, 0x202)
    uc.emu_start(FPW_EXEC, MAGIC, count=10_000)
    return {"eax": uc.reg_read(UC_X86_REG_EAX), "esi": uc.reg_read(UC_X86_REG_ESI),
            "esp": uc.reg_read(UC_X86_REG_ESP) - esp0, "eflags": uc.reg_read(UC_X86_REG_EFLAGS),
            "flag": struct.unpack("<I", uc.mem_read(G_FACTION_ACTIVE, 4))[0],
            "pump_saw": struct.unpack("<I", uc.mem_read(PUMP_SAW, 4))[0]}


def test_picker_exit_clears_faction_active(bak_path, baked_exe):
    base = _run_exec(bak_path, flag_in=1)
    ours = _run_exec(baked_exe, flag_in=1)
    for k in ("eax", "esi", "esp", "eflags"):
        assert ours[k] == base[k], (k, hex(ours[k]), hex(base[k]))
    assert ours["eax"] == 0x1234ABCD and ours["esi"] == 0x5E5E5E5E and ours["esp"] == 4
    assert base["flag"] == 1, "the clean base never touches the flag (the cave is ours)"
    assert ours["pump_saw"] == 1, "the flag must still be set while the modal pump (the hover redraws) runs"
    assert ours["flag"] == 0, "FactionPickWin_exec must clear g_faction_active at its own exit"


def test_picker_exit_leaves_a_clear_flag_clear(baked_exe):
    assert _run_exec(baked_exe, flag_in=0)["flag"] == 0


# --- census: sites inside engine code Thinker 5.5 never runs -------------------------------------------------------

#: site id -> why it is harmless that it never runs under Thinker.  Add an entry only with the fix that makes it so.
DEAD_UNDER_THINKER = {
    "config_game.faction_show_bracket":
        "set g_faction_active + ensure_scale before the picker, clear after: under Thinker the set happens at the "
        "picker's build (thunk_factionwin_graphicwin, which also ensures the scale) and the clear at the picker's own "
        "exit (FactionPickWin_exec.clear_faction_active)",
    # Thinker replaces save_daemon / load_daemon (mod_save_daemon / mod_load_daemon) with its own save path:
    "game_data.header_init":
        "Thinker's own game_data (savegame.cpp:147) zero-initialises the header with version 12 -- the same hardening",
    **{f"crt_filelock.{f}_{k}":
       "the exe CRT's fgetc/fputc are reached only from the engine's header_check/header_write; Thinker's own "
       "(savegame.cpp:798/814) run on thinker.dll's CRT, so there is nothing for these locks to protect"
       for f in ("fgetc", "fputc") for k in ("lock", "unlock")},
    # Thinker replaces turn_upkeep (both references) and calls its own alien_fauna:
    "alien_fauna.sea_native_roll":
        "Thinker's own alien_fauna (gameturn.cpp, from its own turn_upkeep) already draws game_rand() % 2 for the sea "
        "native -- the same fix",
    # Thinker re-points both of enemy_veh's callers (Console_veh_turn 0x513F08, enemy_turn 0x579703) to mod_enemy_veh:
    "enemy_veh.attack_flags_always":
        "the base-game fix stands down where Thinker replaces enemy_veh (owner, 2026-12-23: \"Fix both\"); Thinker's "
        "mod_enemy_veh (veh_turn.cpp) keeps the base game's network-only VehAttackFlags store, Thinker's own bug, "
        "which uimod's Thinker half fixes on the pinned build (thinkeraivis.cpp InstallThinkerAttackFlags, owner "
        "2026-12-24)",
}


def _image(data: bytes):
    pe = pefile.PE(data=data, fast_load=True)
    ib = pe.OPTIONAL_HEADER.ImageBase
    text = next(s for s in pe.sections if s.Name.rstrip(b"\x00") == b".text")
    lo = ib + text.VirtualAddress
    code = text.get_data()[: text.Misc_VirtualSize]
    return lo, code


_EXTENTS: dict[tuple[int, int, int], int] = {}     # (hash of the code, its base, start) -> end: one exe, two censuses


def _extent(lo: int, code: bytes, start: int) -> int:
    """End of the function at `start`: the first ret/jmp at or past the furthest forward branch target."""
    key = (hash(code), lo, start)
    if key not in _EXTENTS:
        _EXTENTS[key] = _extent_walk(lo, code, start)
    return _EXTENTS[key]


def _extent_walk(lo: int, code: bytes, start: int) -> int:
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    o = start - lo
    hi = start
    for ins in md.disasm(code[o:o + 0x8000], start):
        if ins.mnemonic.startswith("j") and ins.op_str.startswith("0x"):
            t = int(ins.op_str, 16)
            if start <= t < start + 0x8000:
                hi = max(hi, t)
        if ins.mnemonic in ("ret", "jmp") and ins.address >= hi:
            return ins.address + ins.size
    return start + 1


UIMOD_COMPAT = T.UIMOD_SRC / "thinkercompat.cpp"


def _thinker_calls_back(src: Path) -> set[int]:
    """Engine functions Thinker's own code still CALLS (through the engine.cpp pointer): its engine.h keeps the
    `extern` live (it comments out the extern of every engine function it overrides with its own) and some other
    source file calls the name.  mod_tech_pick -> tech_pick, mod_calc_dim -> MapWin_calculate_dimensions, ..."""
    names = {int(a, 16): n for n, a in
             re.findall(r"^\w+\s+(\w+)\s*=\s*\(\w+\)\s*0x([0-9A-Fa-f]{6,8})\s*;", (src / "engine.cpp").read_text(
                 encoding="utf-8", errors="replace"), re.M)}
    live_externs = set(re.findall(r"^extern\s+\w+\s+(\w+)\s*;", (src / "engine.h").read_text(
        encoding="utf-8", errors="replace"), re.M))
    others = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in src.glob("*.cpp")
                       if p.name != "engine.cpp")
    called = set(re.findall(r"\b(\w+)\s*\(", others))         # one pass (a per-name search was ~75 s)
    return {a for a, n in names.items() if n in live_externs and n in called}


def _uimod_undone_sites() -> set[int]:
    """Thinker call sites uimod.dll puts back to the engine's callee at run time (thinkercompat.cpp kUndo)."""
    text = UIMOD_COMPAT.read_text(encoding="utf-8", errors="replace")
    block = text[text.index("kUndo[]"):]
    block = block[: block.index("};")]
    return {int(a, 16) for a in re.findall(r"\{\s*0x([0-9A-Fa-f]+)\s*,\s*0x[0-9A-Fa-f]+\s*,", block)}


#: E8 bytes the call scan below must not read as calls: each is a byte inside another instruction (address -> that
#: instruction's start, length and bytes; test_not_a_call_is_inside_an_instruction disassembles each).  0x568C1B is
#: the disp8 of `mov [ebp-0x18],eax` (89 45 E8); read as a call it "calls" 0x575709, a point inside enemy_move that
#: execution reaches by falling through from 0x575703, and the census called enemy_move's tail 0x575709..0x579208
#: dead (it held the arty_bombard_message_order vendetta site, which runs on the paths Thinker leaves to enemy_move).
NOT_A_CALL = {0x568C1B: (0x568C19, 3, "89 45 E8")}


def _dead_functions(bak: bytes, writes, src: Path) -> dict[int, tuple[int, str]]:
    """Engine functions that never run under PRACX + Thinker 5.5 (any Thinker option on): a write_jump target, or a
    function not taken by address whose every E8 caller Thinker re-points (and uimod.dll does not undo) or lies in a
    dead function, and that Thinker's code does not call back itself.  To a fixpoint."""
    lo, code = _image(bak)
    hi_text = lo + len(code)
    live = [w for w in writes if w.gating(reduced_mode=True)[0] != "never"]
    dead: dict[int, tuple[int, str]] = {}
    for w in live:
        if w.kind == "write_jump" and lo <= w.addr < hi_text:
            dead[w.addr] = (_extent(lo, code, w.addr), f"write_jump -> {w.target}")
    repointed = {w.addr for w in live if w.kind in ("write_call", "remove_call", "write_jump")} - _uimod_undone_sites()
    called_back = _thinker_calls_back(src)
    callers: dict[int, list[int]] = {}
    callee_of: dict[int, int] = {}
    for m in re.finditer(rb"\xE8", code):
        site = lo + m.start()
        if m.start() + 5 > len(code) or site in NOT_A_CALL:
            continue
        tgt = (site + 5 + struct.unpack_from("<i", code, m.start() + 1)[0]) & 0xFFFFFFFF
        if lo <= tgt < hi_text:
            callers.setdefault(tgt, []).append(site)
            callee_of[site] = tgt
    starts: list[int] = []
    max_end: list[int] = []                                    # max_end[i] = max end over dead intervals 0..i

    def index_dead():
        starts[:] = sorted(dead)
        run = 0
        max_end[:] = [run := max(run, dead[a][0]) for a in starts]

    def in_dead(s: int) -> bool:                               # bisect, not a scan of ~340 intervals per site
        i = bisect.bisect_right(starts, s) - 1
        return i >= 0 and max_end[i] > s

    while True:
        index_dead()
        candidates = {callee_of[s] for s in callee_of if s in repointed or in_dead(s)}
        grew = False
        for f in sorted(candidates - set(dead)):
            if f in called_back or struct.pack("<I", f) in bak:   # Thinker calls it / taken by address
                continue
            if all(s in repointed or in_dead(s) for s in callers[f]):
                dead[f] = (_extent(lo, code, f), "every caller re-pointed or dead")
                grew = True
        if not grew:
            return dead


@pytest.fixture(scope="module")
def census(need_local, bak_bytes, thinker_clone):
    need_local(T.THINKER_SRC / "patch.cpp", "the Thinker source clone (refs/thinker)")
    need_local(UIMOD_COMPAT, "the uimod.dll source (src/uimod)")
    dead = _dead_functions(bak_bytes, T.load_thinker()["writes"], T.THINKER_SRC)
    sites, _, _ = T.load_sites()
    inside = {}
    for s in sites:
        for a, (e, why) in dead.items():
            if a <= s["va"] < e:
                inside[s["id"]] = (a, why)
    return dead, inside


def test_not_a_call_is_inside_an_instruction(bak_bytes):
    """Each NOT_A_CALL byte lies inside the instruction it names, and the instruction before that one ends where it
    starts (a linear disassembly from 16 bytes earlier lands on it), so skipping the byte drops no real call."""
    lo, code = _image(bak_bytes)
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    for e8, (start, size, raw) in NOT_A_CALL.items():
        assert start < e8 < start + size and code[e8 - lo] == 0xE8
        assert code[start - lo:start - lo + size] == bytes.fromhex(raw)
        seen = {i.address: i.size for i in md.disasm(code[start - lo - 16:start - lo + size], start - 16)}
        assert seen.get(start) == size and e8 not in seen, f"{e8:#x}: {sorted(map(hex, seen))}"


def test_enemy_moves_tail_is_not_dead_under_thinker(census):
    """The arty_bombard_message_order vendetta site at 0x578D53 runs where Thinker calls the engine's enemy_move
    (mod_enemy_move's fallback): no dead interval of the census may hold it."""
    dead, _ = census
    assert not any(a <= 0x578D53 < e for a, (e, _w) in dead.items())


def test_the_new_game_flow_is_dead_under_thinker(census):
    dead, _ = census
    for name, va in (("config_game", 0x589D30), ("map_menu", 0x58D6B0), ("top_menu", 0x58E360)):
        assert va in dead, f"{name} {va:#x} no longer measured as unreachable under Thinker -- the census is blind"


def test_no_unaccounted_site_in_code_thinker_never_runs(census, thinker_clone):
    """On the Thinker source CLONE (refs/thinker; thinker_source_pin.py holds it at the pinned release's tag, v5.6.2
    since 2026-12-20).  When the clone is at the pin's own release, the sites the pin's census lists as KNOWN OPEN
    are that test's to report (test_the_pin_census_finds_exactly_the_known_open_sites), not this one's a second
    time."""
    _, inside = census
    at_pin = _release_of(T.THINKER_SRC) == PIN_RELEASE
    accounted = set(DEAD_UNDER_THINKER) | (set(DEAD_SINCE_THINKER_562) if at_pin else set())
    listed = set(KNOWN_OPEN_UNDER_THINKER_562) if at_pin else set()
    unaccounted = {k: f"{a:#x} ({why})" for k, (a, why) in inside.items() if k not in accounted and k not in listed}
    assert not unaccounted, ("sites that never run under Thinker 5.5 -- give each its Thinker-path twin (like "
                             "t_fpw_exit), then record it in DEAD_UNDER_THINKER: " + repr(unaccounted))
    stale = accounted - set(inside) - (SEEN_BY_THE_BYPASS_PASS_ONLY if at_pin else set())
    assert not stale, f"DEAD_UNDER_THINKER entries no longer inside dead code (drop them): {sorted(stale)}"


# --- the same census on the PINNED Thinker (5.6.2) ----------------------------------------------------------------
# uimod.dll is pinned to Thinker 5.6.2 (version.py), which ports more of the engine than the releases before it:
# its own faction picker (write_jump at PickWin_init 0x4887A0 and PickWin_on_button_clicked 0x489BA0) and its own
# BaseWin_on_status (BaseWinIfaceVtbl[0] repointed; the engine's 0x41DAD0 has no other reference).  This census reads
# that release's source, the copy the re-pin and test_thinker_overlap.py's bypass tests read.
# Cost: one more census (~4 s once the function extents above are kept; ~7 s alone) and one bypass pass (~4 s) for
# the worker that runs these, both module-scoped.  They are two measures on purpose: the census is this file's own
# algorithm and cannot see a function that is taken by address; the bypass pass (thinker_overlap.py) can.

PIN_RELEASE = "5.6.2"
PIN_SRC = T.ROOT / "refs" / "thinker-pr" / "_v562" / "src"
CENSUS, BYPASS_ONLY = "census", "bypass pass only"

# The packages are the work packages of the retarget from Thinker 5.6.1 to 5.6.2 (Package 0 is the pin itself).

#: KNOWN OPEN under Thinker 5.6.2 -- measured 2026-12-20 (Package 0 of the 5.6.2 retarget).
#: Every site here is a patch of ours that SILENTLY does not run under the pinned Thinker, and NOTHING does its work
#: on Thinker's path yet: a known defect with an owner, not an account.  site id -> (which measure sees it, what is
#: open and the package that closes it).  An entry LEAVES this list in the change that closes it: the site gets its
#: Thinker-path twin and moves to DEAD_SINCE_THINKER_562 below with the reason it is harmless (not to
#: DEAD_UNDER_THINKER: a clone on an earlier release still runs these functions, and the clone census above would
#: call the entry stale).  Never add an entry to make a test pass: a site that newly falls into dead code is a new
#: defect and goes to the owner first.
#: Empty since 2026-12-20: Package 3 closed the thirteen picker sites, Package 2 the two base-screen rail sites.
KNOWN_OPEN_UNDER_THINKER_562: dict[str, tuple[str, str]] = {}

# Package 3 (2026-12-20): the faction picker Thinker 5.6.2 builds itself (PickWin_init / PickWin_on_button_clicked)
# is scaled at the ENTRY of the engine functions its build calls (group thinker_picker_build + the two chain heads,
# scripts\assemble_thinker_picker.py); each wrapper acts only for a picker the engine did not build (g_tpw).  Measured
# with Thinker's own bytes: test_scaling_thinker_picker_e2e.py (geometry) and test_thinker_picker_paint.py (pixels),
# both equal to the engine-built picker.
_TPW = "; measured: test_scaling_thinker_picker.py, test_scaling_thinker_picker_e2e.py"
#: the test that runs the pinned thinker.dll's own PickWin_init / PickWin_on_button_clicked on the baked image and
#: asks, per wrapper, how often execution reached it (thinker_pick_emu.TPicker.ran)
_E2E = "test_scaling_thinker_picker_e2e.py::test_scaling_thinker_built_picker_is_the_shipped_picker"
# Package 2 (2026-12-20): the base screen's slide rails.  Thinker's own BaseWin_on_status calls slide_show /
# slide_hide through two pointers of its own; uimod.dll points each at the baked rail thunk at startup.
_PORT_EXEC = "test_thinker_port_exec.py"
_RAILS_GLUE = f"{_PORT_EXEC}::test_the_real_slide_rail_glue_repoints_both_pointers_on_the_baked_exe"
_RAILS_HANDLER = f"{_PORT_EXEC}::test_thinkers_base_screen_handler_runs_the_baked_rail_thunks"
_RAILS_RESTORED = (
    "engine BaseWin_on_status 0x41DAD0 never runs under Thinker 5.6.2 (the census is blind here: the bypass pass sees "
    "it). Thinker's own handler calls slide_show / slide_hide through two pointers of its own, and uimod.dll points "
    "each at this site's thunk at startup (thinkercompat.cpp InstallSlideRails -> thinkerport.cpp "
    "ThinkerSlidePointers). Restored by test, not yet seen in game: the first test runs the real InstallSlideRails "
    "(the native selftest, work\\tests\\thinkerport_selftest.cpp) on the baked exe's image and the official "
    "thinker.dll; the second runs Thinker's official handler through the pointer into the baked thunk's own bytes")

#: What ties a closed entry's test to the replacement it claims:
#:   a patches.yaml symbol (an entry wrapper, "t_tpw_..."): the entry's text names it, patches.yaml defines it, and the
#:       test's own source asks how often execution reached it on Thinker's path -- `.ran("<symbol>")`.  That the
#:       wrapper RAN says nothing about what it did, so the entry also names its MUTANTS: keys of
#:       thinker_pick_mutants.E2E, each the wrapper with one job taken out of the baked image.
#:       test_thinker_picker_mutants.py runs the entry's own test on each and requires it to fail, with the words
#:       of that job.  A build entry's mutants are broken before Thinker's build, a rebuild entry's when Thinker's
#:       list rebuild begins, after a clean build.  (rebuildA and rebuildB are two places in the ENGINE's handler;
#:       Thinker's PickWin_on_button_clicked has one rebuild_faction_list for both, so the two share their mutants.)
#:   SITE: the test's own source names this site's address (the replacement is no code of ours at an entry, but
#:       Thinker's own pointer led to the thunk this very site calls).
SITE = "this site's address"
#: one closed entry: why it is harmless that the site never runs under the pinned Thinker; the test that proves its
#: replacement runs on THINKER'S path; the tie (above); further tests the text leans on (each must exist); the
#: mutants under which the test fails (a wrapper entry: at least one)
Closed = collections.namedtuple("Closed", "why test ref also mutants", defaults=((), ()))
_GWINIT = ("gwinit.engine_caller", "gwinit.latch_clear", "gwinit.foreign_caller", "gwinit.latch_set", "gwinit.build_flag",
           "gwinit.active_flag", "gwinit.x", "gwinit.y", "gwinit.w", "gwinit.h")
_DROPS = ("button.drop_id", "button.row_y", "button.x", "button.w", "button.h")
_LIST = ("dlginit.left", "dlginit.top", "dlginit.right", "dlginit.bottom", "dlginit.repoint")
_MENU = ("menu.route", "menu.busy_up", "menu.busy_down")

#: site id -> its closed entry: DEAD_UNDER_THINKER's twin for the engine functions 5.6.2 newly replaces.  A package
#: that closes a KNOWN OPEN entry above moves it here; add an entry only with the fix that makes it so, and only
#: with a test that runs the replacement on Thinker's path (test_every_closed_entry_names_the_test_that_proves_it
#: refuses a test that does not exist, or that never asks about the wrapper / names the site).  A test is not the
#: owner's eyes: none of these has been seen in the game yet.
DEAD_SINCE_THINKER_562: dict[str, Closed] = {
    # engine FactionPickWin_build 0x4887A0 == Thinker's PickWin_init
    "FactionPickWin_build.graphicwin": Closed(
        "the window's origin / size and both picker flags: t_tpw_gwinit (GraphicWin_init's chain head) scales "
        "Thinker's call and sets g_faction_active / g_faction_build_active" + _TPW, _E2E, "t_tpw_gwinit",
        mutants=_GWINIT),
    "FactionPickWin_build.droppos": Closed(
        "the seven drop arrows' row law: t_tpw_button (BaseButton_init's head) places ids 0x3039..0x303F by "
        "faction_drop_rect" + _TPW, _E2E, "t_tpw_button", mutants=_DROPS),
    "FactionPickWin_build.list": Closed(
        "the list rect: t_tpw_dlginit (Dialog_init_3's entry) hands the engine the scaled copy of PickWin+0x86AC" + _TPW,
        _E2E, "t_tpw_dlginit", mutants=_LIST),
    "FactionPickWin_build.pitch": Closed(
        "the row pitch: t_tpw_attach (ListBox_attach's entry) writes faction_list_row_pitch over Thinker's 19" + _TPW,
        _E2E, "t_tpw_attach", mutants=("attach.pitch",)),
    "FactionPickWin_build.rowgap": Closed(
        "the row gap: t_tpw_attach writes faction_list_row_gap over Thinker's 3" + _TPW, _E2E, "t_tpw_attach",
        mutants=("attach.gap",)),
    "FactionPickWin_build.clrflag": Closed(
        "the build flag's end: t_tpw_attach clears g_faction_build_active at the list's attach (and t_tpw_button at "
        "the first button of another window)" + _TPW, _E2E, "t_tpw_attach", mutants=("attach.build_flag",)),
    # engine FactionPickWin_on_command 0x489BA0 == Thinker's PickWin_on_button_clicked (rebuild_faction_list)
    "FactionPickWin_on_command.rebuildA_list": Closed(
        "Thinker's rebuild_faction_list calls Dialog_init_3 with the same native rect: t_tpw_dlginit scales it "
        "again" + _TPW, _E2E, "t_tpw_dlginit", mutants=("rebuild.list",)),
    "FactionPickWin_on_command.rebuildA_pitch": Closed(
        "Thinker's rebuild ends in ListBox_attach: t_tpw_attach rewrites the pitch" + _TPW, _E2E, "t_tpw_attach",
        mutants=("rebuild.pitch",)),
    "FactionPickWin_on_command.rebuildA_gap": Closed(
        "Thinker's rebuild ends in ListBox_attach: t_tpw_attach rewrites the gap" + _TPW, _E2E, "t_tpw_attach",
        mutants=("rebuild.gap",)),
    "FactionPickWin_on_command.submenu_scale": Closed(
        "the dropdown's font and margins: t_tpw_menu (Menu_run's entry) routes Thinker's PopMenu_exec through "
        "thunk_faction_submenu, the engine site's own bracket" + _TPW, _E2E, "t_tpw_menu", mutants=_MENU),
    "FactionPickWin_on_command.rebuildB_list": Closed(
        "the second rebuild is the same rebuild_faction_list under Thinker: t_tpw_dlginit" + _TPW, _E2E, "t_tpw_dlginit",
        mutants=("rebuild.list",)),
    "FactionPickWin_on_command.rebuildB_pitch": Closed(
        "the second rebuild is the same rebuild_faction_list under Thinker: t_tpw_attach" + _TPW, _E2E, "t_tpw_attach",
        mutants=("rebuild.pitch",)),
    "FactionPickWin_on_command.rebuildB_gap": Closed(
        "the second rebuild is the same rebuild_faction_list under Thinker: t_tpw_attach" + _TPW, _E2E, "t_tpw_attach",
        mutants=("rebuild.gap",)),
    # engine BaseWin_on_status 0x41DAD0 (basewin_slide_rails, calls at 0x41DBCB / 0x41DC65): restored by test, not
    # yet seen in game
    "BaseWin_on_status.railarm_show": Closed(_RAILS_RESTORED, _RAILS_GLUE, SITE, (_RAILS_HANDLER,)),
    "BaseWin_on_status.railarm_hide": Closed(_RAILS_RESTORED, _RAILS_GLUE, SITE, (_RAILS_HANDLER,)),
}
#: the DEAD_SINCE_THINKER_562 entries only the bypass pass can see (a function taken by address): the census never
#: lists them, so its "stale" checks leave them to test_the_bypass_pass_agrees_and_sees_the_sites_the_census_cannot
SEEN_BY_THE_BYPASS_PASS_ONLY = {"BaseWin_on_status.railarm_show", "BaseWin_on_status.railarm_hide"}


def _mutant_problems(sid: str, entry: Closed, runner: str | None) -> list[str]:
    """What is wrong with a wrapper entry's mutants ([] when they hold): at least one; each a key of
    thinker_pick_mutants.E2E that breaks THIS entry's wrapper, at the build or at the rebuild as the entry is; the
    entry's test is the test the mutants are run against; and the runner exists and runs the whole list."""
    import thinker_pick_mutants as M
    from test_thinker_bypassed_hooks import TESTS, _test_source, _text
    runner = runner or M.RUNNER_E2E
    if not entry.mutants:
        return [f"{sid}: names no mutant that breaks {entry.ref} (thinker_pick_mutants.E2E)"]
    bad = []
    if entry.test != M.E2E_TEST:
        bad.append(f"{sid}: its mutants are run against {M.E2E_TEST}, not against the test it names")
    module, _, fn = runner.partition("::")
    if _test_source(runner) is None:
        bad.append(f"{sid}: the mutants' runner `{runner}` does not exist")
    elif f'@pytest.mark.parametrize("key", sorted(M.E2E))\ndef {fn}(' not in _text(TESTS / module).replace("\r\n", "\n"):
        bad.append(f"{sid}: the mutants' runner `{runner}` does not run every key of thinker_pick_mutants.E2E")
    rebuild = ".rebuild" in sid
    for key in entry.mutants:
        m = M.E2E.get(key)
        if m is None:
            bad.append(f"{sid}: names the mutant `{key}`, which thinker_pick_mutants.E2E does not list")
        elif m.wrapper != entry.ref:
            bad.append(f"{sid}: its mutant `{key}` breaks {m.wrapper}, not {entry.ref}")
        elif (m.at == "rebuild") != rebuild:
            bad.append(f"{sid}: its mutant `{key}` is broken at the {m.at}, which is not where this site's work is done")
    return bad


def closed_entry_problems(sid: str, entry: Closed, site_va: int | None, symbols: set[str],
                          runner: str | None = None) -> list[str]:
    """Everything wrong with one closed entry ([] when it holds): its test (and every further one) exists, and the
    test's own source asks about the wrapper the entry claims, or names the entry's own site; and a wrapper entry
    names mutants of that wrapper under which a test that exists (`runner`: thinker_pick_mutants.RUNNER_E2E) shows
    the entry's test fails."""
    from test_thinker_bypassed_hooks import _test_source
    bad = [f"{sid}: names `{t}`, which does not exist" for t in (entry.test, *entry.also) if _test_source(t) is None]
    body = _test_source(entry.test)
    if body is None:
        return bad
    if entry.ref == SITE:
        if site_va is None:
            bad.append(f"{sid}: is no site of patches.yaml")
        elif not re.search(rf"\b0x0*{site_va:X}\b", body, re.I):
            bad.append(f"{sid}: its test never names the site 0x{site_va:X}")
        elif entry.mutants:
            bad.append(f"{sid}: a site entry has no wrapper to break, and names mutants {entry.mutants!r}")
    elif not (isinstance(entry.ref, str) and re.fullmatch(r"t_\w+", entry.ref)):
        bad.append(f"{sid}: names no wrapper and no site ({entry.ref!r})")
    elif entry.ref not in symbols:
        bad.append(f"{sid}: patches.yaml defines no `{entry.ref}`")
    elif not re.search(rf"\b{re.escape(entry.ref)}\b", entry.why):
        bad.append(f"{sid}: its text never names `{entry.ref}`, the wrapper its test is tied to")
    elif f'.ran("{entry.ref}")' not in body:
        bad.append(f"{sid}: its test never asks whether {entry.ref} ran")
    else:
        bad += _mutant_problems(sid, entry, runner)
    return bad


def _release_of(src: Path) -> str | None:
    """The release a Thinker source tree is (its MOD_VERSION), or None."""
    main_h = src / "main.h"
    if not main_h.exists():
        return None
    m = re.search(r'#define\s+MOD_VERSION\s+"Thinker Mod v([0-9.]+)"', main_h.read_text(encoding="utf-8", errors="replace"))
    return m.group(1) if m else None


@pytest.fixture(scope="module")
def pin_src(need_local) -> Path:
    src = need_local(PIN_SRC / "patch.cpp", "the pinned Thinker release's source (refs/thinker-pr/_v562)").parent
    assert _release_of(src) == PIN_RELEASE, f"{src} is Thinker {_release_of(src)}, not {PIN_RELEASE}"
    return src


@pytest.fixture(scope="module")
def census_pin(pin_src, need_local, bak_bytes):
    need_local(UIMOD_COMPAT, "the uimod.dll source (src/uimod)")
    dead = _dead_functions(bak_bytes, T.load_thinker(pin_src)["writes"], pin_src)
    sites, _, _ = T.load_sites()
    inside = {}
    for s in sites:
        for a, (e, why) in dead.items():
            if a <= s["va"] < e:
                inside[s["id"]] = (a, why)
    return dead, inside


@pytest.fixture(scope="module")
def bypassed_pin(pin_src, bak_path, patches_path) -> dict:
    """patches.yaml site id -> the engine function it is inside, for every body the bypass pass measures as never
    running under the pinned Thinker ("dead", or "dead-if": dead unless our DLL calls into it)."""
    img = T.clean_exe(bak_path)        # by its MD5: the measurement is of the clean engine, not of whatever is in the .bak
    idx = T.CodeIndex(img)
    # no PRACX, deliberately: with its DLL a replaced body whose entry PRACX holds reads "pracx" (may still run), without
    # it "dead"; here a site in such a body is to be accounted for too, so nothing is excused on PRACX's account
    b = T.bypass(T.load_thinker(pin_src), pin_src, img, T.load_lv(idx, patches_path), idx, pracx=None)
    return {s["id"]: (r["name"], r["addr"], r["body"]) for r in b["functions"] if r["body"] in ("dead", "dead-if")
            for s in r["inside"]["sites"] if s["where"] == "inside"}


def test_the_known_open_list_is_the_pins():
    """The list was measured on ONE Thinker release.  A re-pin re-measures it (and renames it) instead of carrying it."""
    import version as V
    assert V.THINKER_SUPPORTED_VERSION == PIN_RELEASE, (
        f"uimod.dll is pinned to Thinker {V.THINKER_SUPPORTED_VERSION}; KNOWN_OPEN_UNDER_THINKER_562 was measured on "
        f"{PIN_RELEASE}: measure the new pin's dead sites and bring them to the owner")
    both = set(KNOWN_OPEN_UNDER_THINKER_562) & (set(DEAD_UNDER_THINKER) | set(DEAD_SINCE_THINKER_562))
    assert not both, f"listed as open AND as accounted for: {sorted(both)}"
    assert not set(DEAD_UNDER_THINKER) & set(DEAD_SINCE_THINKER_562)
    for sid, (how, what) in KNOWN_OPEN_UNDER_THINKER_562.items():
        assert how in (CENSUS, BYPASS_ONLY) and re.search(r"closes with Package [1-3] \(", what), sid


def test_the_pin_census_finds_exactly_the_known_open_sites(census_pin):
    """Both directions.  A site that newly lies in code Thinker 5.6.2 never runs and is in neither list FAILS (it is
    not added to the list to pass: it goes to the owner).  A listed site the census no longer finds unaccounted FAILS
    too -- it was closed, renamed, removed or recorded in DEAD_UNDER_THINKER -- so the list cannot outlive its
    defects."""
    dead, inside = census_pin
    for name, va in (("config_game", 0x589D30), ("PickWin_init", 0x4887A0), ("PickWin_on_button_clicked", 0x489BA0)):
        assert va in dead, f"{name} {va:#x} no longer measured as unreachable under Thinker {PIN_RELEASE} -- the census is blind"
    accounted = set(DEAD_UNDER_THINKER) | set(DEAD_SINCE_THINKER_562)
    unaccounted = {k for k in inside if k not in accounted}
    listed = {k for k, (how, _what) in KNOWN_OPEN_UNDER_THINKER_562.items() if how == CENSUS}
    new = {k: f"{inside[k][0]:#x} ({inside[k][1]})" for k in sorted(unaccounted - listed)}
    assert not new, (f"sites that never run under Thinker {PIN_RELEASE} and are neither accounted for "
                     f"(DEAD_UNDER_THINKER / DEAD_SINCE_THINKER_562) nor a known open defect "
                     f"(KNOWN_OPEN_UNDER_THINKER_562): {new!r}")
    gone = sorted(listed - unaccounted)
    assert not gone, (f"listed as KNOWN OPEN under Thinker {PIN_RELEASE}, but the census no longer finds them "
                      f"unaccounted -- drop them from the list (and say what closed them): {gone}")
    # an accounted-for site the census does not find dead is stale, unless it is one the census cannot see at all
    # (the bypass-pass test below holds those)
    stale = set(DEAD_UNDER_THINKER) - set(inside)
    assert not stale, f"DEAD_UNDER_THINKER entries not inside dead code under Thinker {PIN_RELEASE}: {sorted(stale)}"


def test_the_bypass_pass_agrees_and_sees_the_sites_the_census_cannot(census_pin, bypassed_pin):
    """The second measure.  Every site of ours inside a body the bypass pass finds dead under Thinker 5.6.2 is either
    accounted for or on the known-open list, and the reverse -- the same set as the census plus the two base-screen
    rail sites, which sit in a function the engine reaches only through a vtable slot Thinker repoints (the census
    treats anything taken by address as live, so it cannot see them)."""
    dead, inside = census_pin
    open_ = set(KNOWN_OPEN_UNDER_THINKER_562)
    accounted = set(DEAD_UNDER_THINKER) | set(DEAD_SINCE_THINKER_562)
    measured = set(bypassed_pin)
    new = {k: bypassed_pin[k][0] for k in sorted(measured - open_ - accounted)}
    assert not new, (f"sites inside engine bodies Thinker {PIN_RELEASE} replaces, in neither list (to the owner "
                     f"first; never straight into the list): {new!r}")
    gone = sorted(open_ - measured)
    assert not gone, f"listed as KNOWN OPEN, but the bypass pass no longer finds them in a dead body: {gone}"
    assert accounted <= measured, f"accounted for, but in no dead body under Thinker {PIN_RELEASE}: {sorted(accounted - measured)}"
    # the two measures differ exactly by the sites in BaseWin_on_status, which only the bypass pass can see
    blind = {k for k, (name, _a, _b) in bypassed_pin.items() if name == "BaseWin_on_status"}
    assert measured == set(inside) | blind and not blind & set(inside)
    assert blind == {"BaseWin_on_status.railarm_show", "BaseWin_on_status.railarm_hide"}
    assert SEEN_BY_THE_BYPASS_PASS_ONLY == blind, "the census's stale checks skip exactly the sites it cannot see"
    assert {bypassed_pin[k] for k in blind} == {("BaseWin_on_status", 0x41DAD0, "dead-if")}
    assert 0x41DAD0 not in dead, "BaseWin_on_status is taken by address: the census cannot call it dead"
    for sid, (how, _what) in KNOWN_OPEN_UNDER_THINKER_562.items():
        assert (how == BYPASS_ONLY) == (sid in blind), f"{sid}: listed as seen by {how!r}"


@pytest.fixture(scope="module")
def closed_world(patches_path) -> tuple[dict, set]:
    """(site id -> address, the symbols patches.yaml defines) for the closed entries' ties."""
    import apply_patches as ap
    _sites, _groups, caves, symbols = ap.load_patches(patches_path)
    sites, _, _ = T.load_sites()
    return {s["id"]: s["va"] for s in sites}, set(ap.build_symbol_table(symbols, caves))


def test_every_closed_entry_names_the_test_that_proves_it(closed_world):
    """Owner 2026-12-20: a closed entry must name a test that proves the replacement runs on Thinker's path, and
    the named test must exist and reference the wrapper or hook the entry claims.  Fifteen entries: thirteen picker
    sites behind five entry wrappers, each asked about by the test that runs Thinker's own picker code; the two
    rail sites behind Thinker's slide pointers, each site named by the test that runs the real glue."""
    vas, symbols = closed_world
    bad = [b for sid, entry in DEAD_SINCE_THINKER_562.items()
           for b in closed_entry_problems(sid, entry, vas.get(sid), symbols)]
    assert not bad, "\n".join(bad)
    assert len(DEAD_SINCE_THINKER_562) == 15 and not KNOWN_OPEN_UNDER_THINKER_562
    by = collections.Counter((e.test.split("::")[0], e.ref) for e in DEAD_SINCE_THINKER_562.values())
    assert by == {("test_scaling_thinker_picker_e2e.py", "t_tpw_gwinit"): 1, ("test_scaling_thinker_picker_e2e.py", "t_tpw_button"): 1,
                  ("test_scaling_thinker_picker_e2e.py", "t_tpw_dlginit"): 3, ("test_scaling_thinker_picker_e2e.py", "t_tpw_attach"): 7,
                  ("test_scaling_thinker_picker_e2e.py", "t_tpw_menu"): 1, ("test_thinker_port_exec.py", SITE): 2}
    # every wrapper of the group holds at least one entry, and no entry claims anything else
    assert {e.ref for e in DEAD_SINCE_THINKER_562.values()} - {SITE} == {n for n in symbols if n.startswith("t_tpw_")}
    # the rails: worded as what they are, and the two entries are the two sites the glue test names
    for sid in SEEN_BY_THE_BYPASS_PASS_ONLY:
        e = DEAD_SINCE_THINKER_562[sid]
        assert e.ref == SITE and "Restored by test, not yet seen in game" in e.why and e.also == (_RAILS_HANDLER,)
    assert {vas[sid] for sid in SEEN_BY_THE_BYPASS_PASS_ONLY} == {0x41DBCB, 0x41DC65}
    assert {sid for sid, e in DEAD_SINCE_THINKER_562.items() if e.ref == SITE} == SEEN_BY_THE_BYPASS_PASS_ONLY
    # the mutants: every picker entry stands on at least one, no e2e mutant is left that no entry stands on, and the
    # two rebuild places of the engine's handler (one rebuild_faction_list under Thinker) stand on the same three
    import thinker_pick_mutants as M
    picker = {sid: e for sid, e in DEAD_SINCE_THINKER_562.items() if e.ref != SITE}
    assert len(picker) == 13 and all(e.mutants for e in picker.values())
    assert {k for e in picker.values() for k in e.mutants} == set(M.E2E)
    for part in ("list", "pitch", "gap"):
        a, b = (picker[f"FactionPickWin_on_command.rebuild{x}_{part}"] for x in "AB")
        assert a.mutants == b.mutants == (f"rebuild.{part}",) and a.ref == b.ref == M.E2E[f"rebuild.{part}"].wrapper
    assert {M.E2E[k].wrapper for k in M.E2E} == {e.ref for e in picker.values()} == set(M.WRAPPERS)


def test_a_closed_entry_without_its_proof_is_refused(closed_world):
    """Each way an entry can name a real test without that test proving ITS replacement."""
    vas, symbols = closed_world
    sid = "FactionPickWin_build.list"
    e = DEAD_SINCE_THINKER_562[sid]
    why = lambda entry, s=sid: closed_entry_problems(s, entry, vas.get(s), symbols)  # noqa: E731
    assert why(e) == []
    assert why(e._replace(test="test_scaling_thinker_picker_e2e.py::test_no_such_test")) == [
        f"{sid}: names `test_scaling_thinker_picker_e2e.py::test_no_such_test`, which does not exist"]
    assert why(e._replace(test="test_no_such_module.py::test_scaling_thinker_built_picker_is_the_shipped_picker"))[0].endswith(
        "which does not exist")
    assert why(e._replace(also=("test_thinker_picker_paint.py::test_no_such_test",))) == [
        f"{sid}: names `test_thinker_picker_paint.py::test_no_such_test`, which does not exist"]
    # a real test that never asks about this wrapper (it measures the vanilla picker: no wrapper runs there)
    assert why(e._replace(test="test_scaling_thinker_picker_e2e.py::test_scaling_vanilla_picker_is_the_native_table")) == [
        f"{sid}: its test never asks whether t_tpw_dlginit ran"]
    # a wrapper patches.yaml does not define; one the entry's own text does not name; none at all
    assert why(e._replace(ref="t_tpw_nothing")) == [f"{sid}: patches.yaml defines no `t_tpw_nothing`"]
    assert why(e._replace(ref="t_tpw_menu")) == [f"{sid}: its text never names `t_tpw_menu`, the wrapper its test is tied to"]
    assert why(e._replace(ref=None)) == [f"{sid}: names no wrapper and no site (None)"]
    # a wrapper that RAN is not a wrapper that did the work: the entry needs mutants -- of ITS wrapper, broken where
    # ITS site's work is done -- and the test that runs them
    assert why(e._replace(mutants=())) == [f"{sid}: names no mutant that breaks t_tpw_dlginit (thinker_pick_mutants.E2E)"]
    assert why(e._replace(mutants=("dlginit.left", "dlginit.nothing"))) == [
        f"{sid}: names the mutant `dlginit.nothing`, which thinker_pick_mutants.E2E does not list"]
    assert why(e._replace(mutants=("attach.pitch",))) == [
        f"{sid}: its mutant `attach.pitch` breaks t_tpw_attach, not t_tpw_dlginit"]
    assert why(e._replace(mutants=("rebuild.list",))) == [
        f"{sid}: its mutant `rebuild.list` is broken at the rebuild, which is not where this site's work is done"]
    again = "FactionPickWin_on_command.rebuildB_list"
    b = DEAD_SINCE_THINKER_562[again]
    assert why(b, again) == [] and why(b._replace(mutants=e.mutants[:1]), again) == [
        f"{again}: its mutant `dlginit.left` is broken at the start, which is not where this site's work is done"]
    gone = "test_thinker_picker_mutants.py::test_no_such_runner"
    assert closed_entry_problems(sid, e, vas[sid], symbols, runner=gone) == [f"{sid}: the mutants' runner `{gone}` does not exist"]
    unrun = "test_thinker_picker_mutants.py::test_the_gate_test_fails_without_this_gate"      # a real test: the other list's
    assert closed_entry_problems(sid, e, vas[sid], symbols, runner=unrun) == [
        f"{sid}: the mutants' runner `{unrun}` does not run every key of thinker_pick_mutants.E2E"]
    # a site entry: the test must name THIS site's address, and the entry must be a site of patches.yaml
    assert why(e._replace(ref=SITE)) == [f"{sid}: its test never names the site 0x{vas[sid]:X}"]
    rail = "BaseWin_on_status.railarm_show"
    r = DEAD_SINCE_THINKER_562[rail]
    assert why(r, rail) == [] and why(r._replace(test=_RAILS_HANDLER), rail) == [
        f"{rail}: its test never names the site 0x41DBCB"]
    assert why(r._replace(mutants=("attach.pitch",)), rail) == [
        f"{rail}: a site entry has no wrapper to break, and names mutants ('attach.pitch',)"]
    assert closed_entry_problems("no.such_site", r, None, symbols) == ["no.such_site: is no site of patches.yaml"]


#: call-site brackets RE-HOMED to their callee's entry because the function holding the call site never runs under
#: Thinker 5.6 (2026-11-24, test_entry_brackets.py): old site id -> (its engine function, new site id, the callee).
#: Not DEAD_UNDER_THINKER entries: nothing of ours is left in dead code -- the bracket runs on Thinker's own call.
REHOMED = {
    "monument.load_monicons": (0x476A50, "load_monicons.entry_bracket", 0x472230),
    "system_init.battlewin_init": (0x58F040, "BattleWin_init.entry_bracket", 0x4219E0),
    "multiplayer_init.netwin_bracket": (0x58DB30, "NetWin_exec.entry_bracket", 0x482490),
}


def test_rehomed_brackets_sit_in_code_thinker_runs(census, thinker_clone):
    """Each re-homed bracket: the engine function that held its call site is still measured unreachable under Thinker
    (the reason it moved), the old site is gone, and the new site is the callee's ENTRY, which is live -- Thinker's own
    code calls the callee through its engine pointer."""
    dead, inside = census
    sites, _, _ = T.load_sites()
    by_id = {s["id"]: s for s in sites}
    called_back = _thinker_calls_back(T.THINKER_SRC)
    for old, (holder, new, callee) in REHOMED.items():
        assert holder in dead, f"{old}: {holder:#x} is no longer dead under Thinker -- re-check the re-home"
        assert old not in by_id, f"{old}: the call-site bracket is still in patches.yaml"
        assert by_id[new]["va"] == callee, (new, hex(by_id[new]["va"]))
        assert callee not in dead and callee in called_back, f"{new}: {callee:#x} is not live under Thinker"
        assert new not in inside
