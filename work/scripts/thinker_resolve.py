r"""thinker_resolve.py -- find, in an official Thinker Mod thinker.dll, every site uimod.dll patches, and write the table.

WHY: uimod.dll patches about 60 places inside thinker.dll (the AI perception filter's Thinker half, the 1.0.1
artillery groups, the base-window text re-anchoring, and -- on 5.5 -- the freed-leader message), each pinned as an
image offset of ONE official build and byte-checked at run time. A new Thinker release moves almost all of them.
This tool re-finds every one of them OFFLINE, from the binary alone (plus the release's own source, only to confirm
names), and refuses to produce a table unless every site is found exactly once AND passes a second, independent
check. The run-time pin does not change: the shipped DLL still accepts only the exact pinned build (PE stamp +
SizeOfImage) and keeps its byte checks at every site; this tool only produces and checks the table that gets pinned.

ANCHORS, most durable first (a GCC -O2 rebuild reorders blocks, renames registers and changes inlining; it cannot move
the game exe, change a string, or change which game function a Thinker function replaces):
  install    the Thinker function patch_setup writes at a FIXED engine address (write_call / write_jump
             immediates in the DLL itself: `mov [esp+4], fn ; mov [esp], site` or the inlined `mov byte [site], E9`)
  cell       the .data / .rdata dword holding a FIXED engine address (engine.cpp: `Fx x = (Fx)0x5DCEA0;`), and the
             calls through it
  string     a unique string (a popup label, an image name), or a .data array by its default text
  call graph a function's callers / callees among anchored functions, with engine constants to tell them apart
  derived    an instruction located from a found one: an argument's reaching definition (control-flow graph),
             a frame slot read from a found instruction, the n-th instruction after a found call
  (No masked byte pattern of a whole function is used, and no prologue pattern is an anchor: a prologue is only
  ever a PROPERTY of a function found by other means -- it is what uimod's detour copies.)

CHECKS: every item names a second check of a different kind -- a second route to the same address, the release
source naming the function Thinker installs at that engine site, a behavioural emulation (Unicorn), a register or
argument data-flow property on every control-flow path, or a structural property of what was found.

Any failure fails the run for that build, with a per-site report; no partial table is written.

    py work\scripts\thinker_resolve.py --dll refs\thinker-release\v5.6\thinker.dll --src refs\thinker-pr\_v56\src \
        --rulings v5.6 --out work\thinker-repin\v5.6
    py work\scripts\thinker_resolve.py --dll <new thinker.dll> --src <its source tree> --rulings v5.6 --out <dir>    # a new release

`--rulings` picks whose stand-down rulings apply: a pinned build (known by its MD5) gets its own, and any other
build must name the pin whose rulings it inherits; every inherited stand-down is marked for the owner to confirm.
Sites stood down are still searched and reported, but never enter the table.
"""
from __future__ import annotations

import argparse
import collections
import functools
import hashlib
import json
import re
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import thinker_image as TI  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]

# ---- fixed engine addresses (terranx.exe never moves; names from Thinker's engine.cpp / patch.cpp) -------------
VA_ENEMY_MOVE = 0x56B5B0            # engine enemy_move (Thinker's fallback pointer)
VA_WRITE_L3 = 0x5DCEA0              # Buffer_write_l_3
VA_WRITE_RIGHT_L5 = 0x5DD3B0        # Buffer_write_right_l_5
#: every engine Buffer_write_* text writer (engine.cpp), for "no unlisted text write" in a painter
TEXT_WRITERS = {0x5DAD70, 0x5DB040, 0x5DB580, 0x5DB660, 0x5DB6C0, 0x5DB720, 0x5DB780, 0x5DB810, 0x5DB870, 0x5DB8D0,
                0x5DB930, 0x5DBD00, 0x5DCAE0, 0x5DCEA0, 0x5DCF40, 0x5DD020, 0x5DD0E0, 0x5DD130, 0x5DD250, 0x5DD300,
                0x5DD3B0, 0x5DD450}
VA_NETMSG_POP2 = 0x50B9E0           # NetMsg_pop_2
VA_FACTIONS = 0x96C9E0
VA_VEHS = 0x952828
VA_VEHCOUNT = 0x9A64C8
VA_MAPWIN = 0x9156B0                # Console MapWin; +0x23BD4 cOwner
MAPWIN_OWNER = 0x23BD4
VA_VEH_ATTACK_FLAGS = 0x93E904
VA_BATTLE_FIGHT = 0x506A60          # engine battle_fight / battle_fight_2 (the attack flags' engine census)
VA_BATTLE_FIGHT_2 = 0x506AF0
ENGINE_TEXT_LO, ENGINE_TEXT_HI = 0x401000, 0x664000   # terranx.exe's .text (the attack flags' census)
VA_MULTIPLAYER = 0x93F660
VA_SYNCH_VEH = 0x593220
VA_UNITS, VA_WEAPON = 0x9AB868, 0x94AE60
VA_VEH_DRAW_ATTACK_ID = 0x689F28
VA_NET_DAEMON_SYNCH = 0x532E00
DIPLO_COMMLINK = 0x8
VEH_SIZE, VEH_FACTION = 0x34, 0x0E
DIPLO_PACT, DIPLO_VENDETTA = 0x1, 0x10
STATE_USED_NERVE_GAS = 0x80000
NEARBY_TILES = [(1, -1), (2, 0), (1, 1), (0, 2), (-1, 1), (-2, 0), (-1, -1), (0, -2)]   # path.cpp / engine NearbyTiles

# engine sites where patch_setup installs a Thinker function (patch.cpp), and the name it gives it
INSTALLS = {
    0x5947C0: ("jump", "order_veh"), 0x579362: ("call", "mod_enemy_move"), 0x4CC360: ("jump", "action_airdrop"),
    0x4CAA50: ("jump", "action_destroy"), 0x4CD090: ("jump", "action_arty"), 0x5C1D20: ("jump", "veh_skip"),
    0x59F120: ("jump", "probe"), 0x56B65E: ("call", "mod_alien_move"), 0x55F770: ("jump", "break_treaty"),
    0x4CACFD: ("call", "mod_battle_fight"), 0x567234: ("call", "mod_battle_fight"),
    0x506ADE: ("call", "mod_battle_fight_2"), 0x568B1C: ("call", "mod_battle_fight_2"),
    0x5697AC: ("call", "mod_battle_fight_2"), 0x56A2E2: ("call", "mod_battle_fight_2"),
    0x40F8F8: ("call", "BaseWin_draw_farm_set_font"), 0x4129E5: ("call", "BaseWin_draw_energy_set_text_color"),
    0x415AD8: ("call", "BaseWin_draw_misc_eco_damage"),
    0x45F3C2: ("call", "window_scale_load_pcx"), 0x5D552E: ("call", "window_scale_load_pcx"),
    0x527290: ("jump", "faction_upkeep"), 0x5295C0: ("call", "mod_enemy_turn"), 0x528289: ("call", "mod_enemy_turn"),
    0x5B5AD0: ("jump", "spot_loc"), 0x5B58E0: ("jump", "spot_stack"),
    # fix 2 under Thinker 5.6.1 on: the counter-battery scan's stack_fix (whose callee stack_sort is its property) and
    # whose_territory (the owner the scan compares with): write_jumps at the engine's entries (patch.cpp)
    0x5B8E10: ("jump", "stack_fix"), 0x5B8B60: ("jump", "stack_sort"), 0x4E3EF0: ("jump", "whose_territory"),
    # Thinker's own route-finder ports (path.cpp, from 5.6.2): CALLs written at the engine's own call sites of
    # Path::find / Path::move / Path::sensors. An older build installs nothing at any of them (PORTS, Ctx.port).
    0x467695: ("call", "Path_find"),
    0x4CB36C: ("call", "Path_move"), 0x517B6D: ("call", "Path_move"), 0x566EBB: ("call", "Path_move"),
    0x577248: ("call", "Path_move"), 0x579056: ("call", "Path_move"),
    0x4EC9F5: ("call", "Path_sensors"), 0x4ECB3E: ("call", "Path_sensors"), 0x56BF1B: ("call", "Path_sensors"),
    0x573981: ("call", "Path_sensors"), 0x573FA3: ("call", "Path_sensors"),
    # the single-player attack flags (group aivis.attackflags): mod_enemy_veh at enemy_veh's two engine callers
    # (Console_veh_turn 0x513F08 -- dead under a Thinker that replaces Console_veh_turn, still written -- and
    # enemy_turn 0x579703)
    0x579703: ("call", "mod_enemy_veh"), 0x513F08: ("call", "mod_enemy_veh"),
}

#: Thinker functions that exist only from some release on, each installed as a call at EVERY engine call site of
#: the engine function it replaces (patch.cpp). They matter to the ZOC ports' recipes because they are new CALLERS
#: of those ports: 5.6.2's Path_sensors calls zoc_veh, and its Path_move carries two inlined zoc_move bodies.
#: Whether a build has one is measured (the binary's install pairs AND the release's patch.cpp, at every site that
#: sits in an engine function the release leaves running, or at none: Ctx.port), never taken from the version
#: number. These are the engine's call sites of the replaced function, dead ones included: which of them are dead
#: under a given release is measured on that release (Ctx.engine_dead_sites), not marked here.
PORTS = {
    "Path_move": (0x4CB36C, 0x517B6D, 0x566EBB, 0x577248, 0x579056),
    "Path_sensors": (0x4EC9F5, 0x4ECB3E, 0x56BF1B, 0x573981, 0x573FA3),
}

#: Owner rulings: groups stood down on a pinned build (searched and reported, never in the table). Each ruling is
#: tied to the build it was made for (MD5): on that build it applies; on any other build it applies only when named
#: explicitly (--rulings), and every inherited stand-down is marked for the owner to confirm.
RULINGS = {
    "v5.5": {"md5": "5af21362f345b94e1c9a5f6af7d605c6", "groups": {}},
    "v5.6": {"md5": "b9f70fa77f2a501e6405b07fb79f8e76", "groups": {
        "aivis.fix1": "owner 2026-11-24: combat reveal (fix 1) is not installed under Thinker (maximum compatibility); "
                      "Thinker 5.6's own attacker reveal runs",
        "leaderfree": "owner 2026-11-24: leaderfree's Thinker half removed; Thinker 5.6 carries its own fix of the "
                      "freed-leader message",
    }},
    # 5.6.1: the two stand-downs made for 5.6 are standing rulings about Thinker in general (the code each rests on is
    # the same in 5.6.1: the attacker reveal in mod_battle_fight_2 and the freed-leader fix in probe) and the owner
    # confirmed both for this build; fix 2, fix 3 and the counter-battery call's wrapper are new for this build.
    "v5.6.1": {"md5": "a002cc7cdd35d3dd6faa76c87ba840de", "groups": {
        "aivis.fix1": "owner 2026-11-24, confirmed for 5.6.1 by the owner 2026-12-05 (\"I approve of number three as "
                      "well\"): combat reveal (fix 1) is not installed under Thinker (maximum compatibility); Thinker's "
                      "own attacker reveal runs",
        "leaderfree": "owner 2026-11-24, confirmed for 5.6.1 by the owner 2026-12-05 (\"I approve of number three as "
                      "well\"): leaderfree's Thinker half removed; Thinker carries its own fix of the freed-leader "
                      "message",
        "aivis.pillage": "owner 2026-12-05 (\"We're going to stand down on decision number two. Let's not keep it. It "
                         "risks future compatibility.\"): the wrapper around action_destroy's one mod_battle_fight call "
                         "(no shot by a filtered AI firer at a stack it has never seen) is not installed under Thinker "
                         "5.6.1, which rewrote the scan around that call (the firer is no longer skipped before it, "
                         "and the offset it passes follows the rules file's artillery range); Thinker's own rule "
                         "decides there",
        "aivis.fix2": "owner 2026-12-03 (\"Stand both down\"): the bombard scan's undetected-stack skip (fix 2) is not "
                      "installed under Thinker 5.6.1, which rewrote action_destroy's counter-battery scan (its own "
                      "allow_defend_arty replaces the stack_check(stack, 15, owner, -1, -1) call fix 2 hooked); "
                      "Thinker's own rule decides there",
        "aivis.fix3": "owner 2026-12-03 (\"Stand both down\"): the repaired counter-battery duel (fix 3) is not "
                      "installed under Thinker 5.6.1, which moved veh_skip after its scan and dropped the "
                      "`*VehAttackFlags = 0` fix 3's entry record sat on; Thinker's own rule decides there",
    }},
    # 5.6.2: all five stand-downs of 5.6.1 were carried (the Thinker code each rests on is unchanged in 5.6.2:
    # veh_combat.cpp and probe.cpp are the same files; veh_action.cpp differs in one line of action_road_to, so
    # action_destroy and veh_skip are 5.6.1's), and the owner confirmed all five for this build on 2026-12-20. Fixes 2
    # and 3 then came back (owner 2026-12-23, "Plan it on PR 18. But the issues you identified are ones that we need to
    # solve in our plan."): fix 2 re-points the scan's stack_fix call, fix 3 wraps the counter-battery call for the
    # repaired duel only (work\briefs\thinker-562\ARTY-FIXES-PLAN.md). aivis.pillage, aivis.fix1 and leaderfree stay.
    "v5.6.2": {"md5": "6c3ef39050ab26c22a3d3db8943cdd77", "groups": {
        "aivis.fix1": "carried from 5.6.1, Thinker source unchanged, owner-confirmed 2026-12-20 (first ruled "
                      "2026-11-24): combat reveal (fix 1) is not installed under Thinker (maximum compatibility); "
                      "Thinker's own attacker reveal runs",
        "leaderfree": "carried from 5.6.1, Thinker source unchanged, owner-confirmed 2026-12-20 (first ruled "
                      "2026-11-24): leaderfree's Thinker half removed; Thinker carries its own fix of the "
                      "freed-leader message",
        "aivis.pillage": "carried from 5.6.1, Thinker source unchanged, owner-confirmed 2026-12-20 (first ruled "
                         "2026-12-05, \"It risks future compatibility.\"): the wrapper around action_destroy's one "
                         "mod_battle_fight call (no shot by a filtered AI firer at a stack it has never seen) is not "
                         "installed under Thinker, whose 5.6.1 rewrote the scan around that call (the firer is no "
                         "longer skipped before it, and the offset it passes follows the rules file's artillery "
                         "range); Thinker's own rule decides there",
    }},
}
LATEST_PIN = "v5.6.2"

#: A binary-side property of each function Thinker installs, independent of the install pair: a string its body
#: references (from the release source), or a call-graph fact.
INSTALL_PROPS = {
    "order_veh": ("string", b"DISEMBARK"), "action_airdrop": ("string", b"DROPRANGE"),
    "action_destroy": ("string", b"HAVEDESTROYED"), "action_arty": ("string", b"OUTOFRANGE"),
    "probe": ("string", b"infil_sm.pcx"), "mod_alien_move": ("string", b"MINDWORMSWARM"),
    "break_treaty": ("string", b"BREAKINGTREATY"), "mod_battle_fight_2": ("string", b"USENERVE"),
    "window_scale_load_pcx": ("prefix", b"Thinker Mod v"),
    "BaseWin_draw_misc_eco_damage": ("label", b"Eco-Damage: %d%%"),
    "BaseWin_draw_farm_set_font": ("label", b"N +%d"),
    "BaseWin_draw_energy_set_text_color": ("label", b"Pop: %d / %d / %d / %d"),
    "mod_enemy_move": ("cellcall", VA_ENEMY_MOVE), "mod_battle_fight": ("calls", 0x506ADE),
    "veh_skip": ("store", "it stores a byte at VEH+0x28 (moves_spent = veh_speed(..))"),
    "faction_upkeep": ("string", b"CORNERWARNING"), "mod_enemy_turn": ("calls", 0x5C1D20),
    "spot_loc": ("calls", 0x5B58E0),
    "stack_fix": ("calls", 0x5B8B60),               # veh.cpp stack_fix: `stack_sort(veh_id)`
    "Path_move": ("calls", 0x467695),               # path.cpp Path_move: `Path_find(This, x1, y1, x2, y2, ..)`
    "Path_find": ("engcall", (0x592140, "goody_at")),   # path.cpp Path_find: `if (goody_at(nx, ny))`
    "Path_sensors": ("engcall", (0x592030, "bonus_at")),   # path.cpp Path_sensors: `if (bonus_at(x, y))`
    "mod_enemy_veh": ("engcall", (0x5FCB20, "do_all_non_input")),   # veh_turn.cpp mod_enemy_veh: `do_all_non_input()`
}

#: Groups uimod added for a later pin: on a build older than that (by the release source's MOD_VERSION) the group is
#: stood down -- still searched and reported, never in the table (uimod never ran it there).
GROUP_SINCE = {"aivis.netsync": "v5.6", "aivis.zocreveal": "v5.6.1", "aivis.rollreveal": "v5.6.1",
               "aivis.route": "v5.6.2", "aivis.attackflags": "v5.6.2"}

#: Functions mod_battle_fight_2 calls (release source, one level) that write a visibility and are known not to be the
#: attacker reveal uimod's reveal line observes: mod_eliminate_player (5.5, 5.6), spot_base (5.6) -- bases and
#: players. A function not listed fails the reveal recipe until a person has looked at it.
REVEAL_CALLEES_KNOWN = {"mod_eliminate_player", "spot_base"}

#: uimod writes at least six bytes at a detoured entry (jmp rel32 + nop: its DetourEntry6 form, which every entry
#: detour started from). A five-byte detour is equally valid; the table takes the shortest valid length of at least
#: six so that the pinned bytes stay the ones uimod has always written.
MIN_DETOUR = 6


#: and at most this many (uimod's DetourEntryN / DetourSlot / siteJmp patch buffers)
MAX_DETOUR = 16


def _pick(lens: list[int], what: str) -> int:
    xs = [n for n in lens if MIN_DETOUR <= n <= MAX_DETOUR]
    if not xs:
        raise Fail(f"{what}: no valid entry detour of {MIN_DETOUR} to {MAX_DETOUR} bytes (valid: {lens})")
    return xs[0]


class Fail(Exception):
    pass


class Absent(Exception):
    """The value does not exist on this build by measurement (e.g. no relocated operand in a detour): the item is
    checked and reported, and its key is left out of the table."""


class Pending(Exception):
    """A recipe needs an item whose recipe has not run yet: retried in a later pass."""


@dataclass
class Item:
    key: str
    group: str
    value: object = None
    anchor: str = ""
    check: str = ""
    shown: str = ""                 # bytes / text at the site, for the reviewer
    ok: bool = False
    why: str = ""
    stood_down: str = ""


def _norm(asm: str) -> str:
    """One spelling for an x86 instruction (capstone's or the C++ __asm's): lower case, single spaces, hex numbers
    without leading zeros, no `ptr` spacing differences."""
    t = re.sub(r"\s+", " ", asm.strip().lower())
    t = re.sub(r"0x0*([0-9a-f]+)", lambda m: "0x" + m.group(1), t)
    t = re.sub(r"\s*([\[\],+\-])\s*", r"\1", t)
    return t


def _hx(v: int) -> str:
    return f"0x{v:X}"


def _ops_disp(ops: str, base: str = "ebp") -> int | None:
    """The displacement of the first `[base +/- d]` in capstone's text (d as capstone prints it: decimal below 10, hex
    above; `[base]` is 0); None when there is no such operand."""
    m = re.search(rf"\[{base}(?: ([-+]) (0x[0-9a-f]+|\d+))?\]", ops)
    if not m:
        return None
    d = int(m.group(2), 0) if m.group(2) else 0
    return -d if m.group(1) == "-" else d


def _disp(d: int) -> str:
    """A displacement the way capstone prints it: decimal below 10, hex above."""
    return str(d) if d < 10 else f"0x{d:x}"


def esp_slot(k: int) -> str:
    return "dword ptr [esp]" if k == 0 else f"dword ptr [esp + {_disp(4 * k)}]"


def _operand(base: str, disp: int) -> str:
    return f"{base}{'-' if disp < 0 else '+'}0x{abs(disp):X}"


#: What was parsed from one release-source file, by the SHA-1 of its bytes: the text a release build compiles
#: (comments, strings, asserts, debug blocks removed), its function bodies, and call counts by name. Parsing the
#: 3.5 MB tree is most of a run; a second run on the same tree, or on a copy with one file edited, re-reads only
#: what differs (the tests resolve dozens of mutated DLLs against unchanged sources).
_SRC_FILES: dict[bytes, dict] = {}
#: What was worked out from a whole release-source TREE and from nothing else, by the tree's digest (Ctx.source_key:
#: every .cpp / .h by name and SHA-1): the joined function bodies, which functions call a name, a prototype's
#: parameter count, patch.cpp without comments. None of it reads the DLL, so a run on a mutated image against an
#: unchanged source finds it here. The last few trees are kept (a test's edited copy is a tree of its own).
_SRC_TREES: dict[tuple, dict] = {}
_SRC_TREES_KEPT = 8
#: Dead engine bodies (Ctx.engine_dead_sites), by everything the measurement read: the release tree's file hashes,
#: the clean engine exe's MD5 and PRACX's DLL's MD5.
_ENGINE_DEAD: dict[tuple, list] = {}
#: The indexed clean engine exe by its MD5, and PRACX's engine references by its DLL's MD5 (thinker_overlap's
#: clean_exe / load_pracx results: both files are re-read and re-hashed at every measurement, then looked up here).
_ENGINE: dict[str, tuple] = {}
_PRACX: dict[str, dict] = {}
#: "Nothing of ours" for thinker_overlap.bypass (the shape of load_lv's result): engine_dead_sites asks what THINKER
#: replaces, and must not answer differently when patches.yaml or the uimod sources change.
_NO_LV: dict = {"sites": [], "site_vas": [], "site_by_id": {}, "dll": [], "dll_vas": [], "code_refs": [],
                "ref_targets": [], "undone": {}}


def _engine_dead_bodies(b: dict) -> list[tuple[int, int, str]]:
    """(start, end, name) of the engine bodies a thinker_overlap.bypass result calls plainly dead under every
    configuration: `dead` and not gated by an option. Not a body an option gates (it runs with the option off), one
    Thinker's replacement calls through (`wrapped`), one whose fate the pass could not tell (`unknown`), one PRACX
    may still call (`pracx`), or one only assumed dead (`dead-if`, `lv-call`: labels that need our own code, which
    engine_dead_sites never passes in)."""
    return sorted((r["extent"]["start"], r["extent"]["end"], r["name"]) for r in b["functions"]
                  if r["body"] == "dead" and r["gate"] == "always")


def _src_file(f: Path) -> dict:
    k = hashlib.sha1(f.read_bytes()).digest()
    e = _SRC_FILES.get(k)
    if e is None:
        t = _strip_cpp(f.read_text(encoding="utf-8", errors="replace"))   # string literals are not calls
        t = "\n".join(ln for ln in _release_lines(t.splitlines()) if "assert(" not in ln)
        e = _SRC_FILES[k] = {"key": k, "text": _strip_debug_calls(t), "calls": {}, "bodies": None}
    return e


def _file_bodies(t: str) -> dict[str, str]:
    """One stripped file's function bodies by name (a top-level brace-depth walk; a name defined more than once
    gets its bodies joined)."""
    out: dict[str, str] = {}
    depth, cur, pending, start, shells = 0, None, None, 0, 0
    for tok in re.finditer(r'extern\s*""\s*\{|namespace(?:\s+\w+)?\s*\{|[{};]|\b(\w+)\s*\(', t):
        if depth == 0 and tok.group(0) not in ("{", "}", ";") and tok.group(0).endswith("{"):
            shells += 1                    # extern "C" { / namespace x {: its functions are top level
            continue
        if tok.group(0) == ";":
            if depth == 0:
                pending = None             # a declaration ended: no function body follows
            continue
        if tok.group(0) == "{":
            if depth == 0:
                # a function body opens after its parameter list (and qualifiers); a struct / enum / initializer
                # block at file scope belongs to no function
                fn_body = re.search(r"\)\s*(?:const|noexcept|override|final|\s)*$", t[max(0, tok.start() - 200):tok.start()])
                cur, start = (pending if fn_body else None), tok.end()
            depth += 1
        elif tok.group(0) == "}":
            if depth == 0:
                shells = max(0, shells - 1)
                continue
            depth -= 1
            if depth == 0:
                if cur:
                    out[cur] = out.get(cur, "") + t[start:tok.start()] + "\n"
                cur, pending = None, None
        elif depth == 0 and tok.group(1) not in ("if", "for", "while", "switch", "return", "sizeof"):
            pending = tok.group(1)
    return out


class Ctx:
    """One build: the index, the release source (optional), and everything found so far."""

    def __init__(self, im: TI.Image, src: Path | None):
        self.im = im
        self.src = src
        self.got: dict[str, object] = {}
        self.anchors: list[str] = []
        self.checks: list[str] = []
        self.fail_why: dict[str, str] = {}
        self._patch_cpp: str | None = None
        self.version: str | None = None
        self.src_version: str | None = None
        self.lens: dict[str, list[int]] = {}         # key -> every valid length (for the comparison, not the table)
        self.context: dict[str, str] = {}            # key -> bytes around a head (for the comparison)
        self.known: set[str] = {k for k, _, _ in RECIPES}
        #: the game files this run read, by MD5 ([{"what", "md5"}]): empty unless engine_dead_sites was consulted
        self.game_files: list[dict] = []
        self.game_files_refused = ""            # why engine_dead_sites could not read them, when it was asked and could not

    # ---- bookkeeping ---------------------------------------------------------------------------------------------
    def need(self, key: str):
        if key not in self.got and key not in self.fail_why and key in self.known:
            raise Pending(key)
        if key not in self.got:
            raise Fail(f"needs {key}, which was not found" + (f" ({self.fail_why[key]})" if key in self.fail_why else ""))
        return self.got[key]

    def anchor(self, s: str) -> None:
        self.anchors.append(s)

    def derived(self, frm: str) -> None:
        """A value that is a READING of an item already found and checked (its bytes, a resume offset, a length, an
        alias): it has no anchor of its own to second-check; it inherits the item's checks, and the report says so."""
        self.checks.append(f"derived from {frm} (inherits its checks)")

    def source_files(self) -> list[tuple[str, dict]]:
        """(suffix, parsed file) of the release source's .cpp and .h files, in name order (shared: _SRC_FILES)."""
        if self.src is None:
            raise Fail("no --src: cannot count call sites in the release source")
        if not hasattr(self, "_files"):
            fs = sorted(list(Path(self.src).glob("*.cpp")) + list(Path(self.src).glob("*.h")))
            self._files = [(f.suffix, _src_file(f)) for f in fs]
            self._source_key = tuple((f.name, e["key"]) for f, (_s, e) in zip(fs, self._files))
        return self._files

    def source_key(self) -> tuple:
        """The release source as this run reads it: every .cpp and .h by name and SHA-1, in the order they are read."""
        self.source_files()
        return self._source_key

    def source_memo(self, what: str, make):
        """`make()`, once per source tree: for what is derived from the source ALONE (never from the image, the
        rulings or anything found so far). The files are hashed anew by every run, so an edited tree is another key."""
        key = self.source_key()
        tree = _SRC_TREES.pop(key, None)
        if tree is None:
            tree = {}
            while len(_SRC_TREES) >= _SRC_TREES_KEPT:
                del _SRC_TREES[next(iter(_SRC_TREES))]
        _SRC_TREES[key] = tree                               # (re-inserted last: the oldest is the one dropped)
        if what not in tree:
            tree[what] = make()
        return tree[what]

    def source_calls(self, name: str) -> int:
        """Calls of `name` in the release source's .cpp files: comments and assert(...) lines removed (compiled out of
        a release build), definitions not counted. An independent census of how many call sites the binary should
        hold: a GCC clone or an inlined copy of the function shows up as a missing E8."""
        calls = defs = 0
        for _suffix, e in self.source_files():
            n = e["calls"].get(name)
            if n is None:
                # a definition: a return type (scoped with ::, never a `label:` / `default:`), then the name, on ONE line
                n = e["calls"][name] = (
                    len(re.findall(rf"(?<![\w.>]){re.escape(name)}\s*\(", e["text"])),
                    len(re.findall(rf"^[ \t]*(?!return\b|else\b|case\b|default\b|goto\b|delete\b|new\b)"
                                   rf"(?:(?:static|extern|inline)[ \t]+)*[A-Za-z_][\w<>]*(?:::[\w<>~]+)*[ \t\*&]+"
                                   rf"(?:__cdecl[ \t]+)?{re.escape(name)}[ \t]*\(", e["text"], re.M)))
            calls, defs = calls + n[0], defs + n[1]
        return calls - defs

    def source_caller_fns(self, name: str) -> set[str]:
        """The release source's functions (by name) whose bodies call `name` (comments, strings, asserts and debug
        blocks removed): the same walk as source_fn_bodies (extern "C" / namespace shells, file-scope blocks)."""
        def scan() -> frozenset:
            pat = re.compile(rf"(?<![\w.>]){re.escape(name)}\s*\(")
            return frozenset(f for f, body in self.source_fn_bodies().items() if f != name and pat.search(body))
        return set(self.source_memo(("caller_fns", name), scan))

    def source_fn_bodies(self) -> dict[str, str]:
        """The release source's function bodies by name (comments, strings, asserts and debug blocks removed; a
        top-level brace-depth walk; a name defined more than once gets its bodies joined)."""
        if hasattr(self, "_fn_bodies"):
            return self._fn_bodies

        def join() -> dict[str, str]:
            out: dict[str, str] = {}
            for suffix, e in self.source_files():
                if suffix != ".cpp":
                    continue
                if e["bodies"] is None:
                    e["bodies"] = _file_bodies(e["text"])
                for fn, body in e["bodies"].items():
                    out[fn] = out.get(fn, "") + body
            return out
        self._fn_bodies = self.source_memo("fn_bodies", join)     # (read, never written: shared between runs)
        return self._fn_bodies

    def patch_cpp(self) -> str:
        """The release's patch.cpp without comments (a commented-out write is not a write)."""
        if self._patch_cpp is None:
            self._patch_cpp = self.source_memo("patch_cpp", lambda: _strip_cpp(
                (self.src / "patch.cpp").read_text(encoding="utf-8", errors="replace")))
        return self._patch_cpp

    def source_calls_in(self, fn_name: str, callee: str) -> int:
        """Calls of `callee` inside the release source's function `fn_name` (0 when it defines no such function)."""
        body = self.source_fn_bodies().get(fn_name, "")
        return len(re.findall(rf"(?<![\w.>]){re.escape(callee)}\s*\(", body))

    def caller_fn_census(self, fn: int, name: str) -> None:
        """Distinct caller functions: the release source's against the binary's E8 callers' functions. Survives GCC
        merging duplicate calls inside one function; catches a caller that no longer reaches the entry (a .part split,
        an inlined copy)."""
        src_fns = self.source_caller_fns(name)
        bin_fns = {self.im.func_of(c)[0] for c in self.im.callers(fn)}
        self.check(len(src_fns) == len(bin_fns), f"{len(src_fns)} source function(s) call {name} "
                   f"({', '.join(sorted(src_fns))}); the binary's E8 calls of it sit in {len(bin_fns)} function(s)",
                   f"source {sorted(src_fns)}, binary {[_hx(b) for b in sorted(bin_fns)]}")

    def census(self, fn: int, names: tuple[str, ...], inlined: tuple[int, str] = (0, "")) -> None:
        """Every call of fn the release source makes is an E8 call of its entry. `inlined` = (k, what): k further E8
        calls that the source does not spell as calls of fn -- bodies of a CALLER of fn that the compiler inlined
        into that caller's own callers, each proven by the recipe that passes them (never a tolerance: the count
        must still be exact)."""
        n_src = max(self.source_calls(n) for n in names)
        n_bin = len(self.im.callers(fn))
        k, what = inlined
        plus, why = (f" plus {k} {what}", f" + {k} inlined callers") if k else ("", "")
        self.check(n_src + k == n_bin, f"a census of the release source: {n_src} call(s) of {'/'.join(names)} outside "
                   f"asserts{plus}, {n_bin} E8 call(s) in the binary (a clone or an inlined copy would be missing)",
                   f"source {n_src}{why}, binary {n_bin}")

    def not_installed(self, fn: int, name: str, allowed: tuple[int, ...] = ()) -> None:
        hits = [site for site, lst in self.im.install_list.items() for f, _ in lst if f == fn and site not in allowed]
        self.check(not hits, f"{name} is not installed at any other engine site (a second entry into it)",
                   str([_hx(h) for h in hits]))

    def cdecl_entry(self, fn: int, name: str) -> None:
        """The function takes no argument in a register: on every path from its entry, eax / ecx / edx are written
        before they are read (a GCC-local regparm function would read them). A call only clobbers them here."""
        why = self.live_in(fn, {"eax", "ecx", "edx"}, call_reads=False)
        self.check(why is None, f"{name} takes no register argument (eax / ecx / edx are written before any read on "
                   "every path from its entry): the cdecl wrapper / detour sees the real arguments", why or "")

    def stack_args(self, sites: list[int], n: int, name: str) -> None:
        """Every call site stores all n arguments on the stack ([esp], [esp+4], ...)."""
        bad = [s for s in sites for k in range(n) if _arg_or_none(self, s, k) is None]
        self.check(not bad, f"each of the {len(sites)} calls of {name} stores its {n} arguments on the stack (cdecl)",
                   str(sorted({_hx(b) for b in bad})))

    def source_arity(self, names: tuple[str, ...]) -> int | None:
        """The parameter count of the release source's prototype (any header), or None when it declares none."""
        def headers() -> list[str]:
            return [re.sub(r"//[^\n]*", "", f.read_text(encoding="utf-8", errors="replace"))
                    for f in sorted(Path(self.src).glob("*.h"))]

        def scan() -> int | None:
            for t in self.source_memo("headers", headers):
                for n in names:
                    m = re.search(rf"\b{re.escape(n)}\s*\(([^()]*)\)\s*;", t)
                    if m:
                        ps = [x for x in m.group(1).split(",") if x.strip() and x.strip() != "void"]
                        return len(ps)
            return None
        return self.source_memo(("arity", tuple(names)), scan)

    def arg_base(self, fn: int) -> tuple[str, int]:
        """Where fn finds its first stack parameter: ("ebp", 8) with an ebp frame, else ("esp", pushes + sub + 4)."""
        n = 0
        for x in self.im.walk(fn, 12):
            if x.mnem == "push":
                n += 4
            elif x.mnem == "sub" and x.ops.startswith("esp, "):
                return "esp", n + int(x.ops.split(", ")[1], 0) + 4
            elif x.mnem == "mov" and x.ops == "ebp, esp":
                return "ebp", 8
            elif x.mnem in ("mov", "xor") and re.fullmatch(r"e[a-z]{2}, (0x[0-9a-f]+|\d+|e[a-z]{2})", x.ops) \
                    and not x.ops.startswith(("esp", "ebp, e")):
                continue
            elif x.mnem == "xor" and re.fullmatch(r"(e[a-z]{2}), \1", x.ops) and not x.ops.startswith("esp"):
                continue                                    # zeroing a register (ebp too) is not a frame
            else:
                return "esp", n + 4
        return "esp", n + 4

    def arity(self, fn: int, n: int, names: tuple[str, ...], sites: list[int] | None = None) -> None:
        """fn takes exactly n stack parameters, the count uimod's wrapper forwards: the release header says n; no call
        site stores an argument n; the function never reads its incoming slot n or beyond."""
        src_n = self.source_arity(names)
        extra = [s for s in (sites if sites is not None else self.im.callers(fn)) if _arg_or_none(self, s, n) is not None]
        reg, base = self.arg_base(fn)
        beyond = []
        first = self.im.walk(fn, 1)[0]
        al = re.fullmatch(r"(e[a-z]{2}), \[esp \+ 4\]", first.ops) if first.mnem == "lea" else None
        for x in ([] if al else self.body(fn)):   # (a realigned frame's [esp+k] are its own outgoing arguments)
            for m in re.finditer(rf"\[{reg} \+ (0x[0-9a-f]+|\d+)\]", x.ops):
                k = int(m.group(1), 0)
                if base + 4 * n <= k < base + 4 * n + 0x40:
                    beyond.append(x.addr)
        if al:
            # GCC's realigned frame: the parameters are [reg + 4k] while reg still holds the incoming esp + 4 --
            # every instruction until reg is written again, on every path (the entry's straight run and beyond)
            areg = al.group(1)
            todo, seen = [self.nxt(fn, 1).addr], set()
            while todo:
                a = todo.pop()
                while a not in seen and len(seen) < 4000:
                    x = self.insn(a)
                    seen.add(a)
                    for m in re.finditer(rf"\[{areg} \+ (0x[0-9a-f]+|\d+)\]", x.ops):
                        if int(m.group(1), 0) >= 4 * n:
                            beyond.append(x.addr)
                    if areg in self.im.regs_rw(x)[1] or x.mnem in ("ret", "retf", "call"):
                        break
                    if x.mnem == "jmp":
                        if not x.ops.startswith("0x"):
                            break
                        a = int(x.ops, 16)
                        continue
                    if x.mnem.startswith("j") and x.ops.startswith("0x"):
                        todo.append(int(x.ops, 16))
                    a = a + x.size
            # ... and where the entry saves that pointer (`push reg` after `mov ebp, esp`: the DRAP slot), every
            # reload of the slot into a register and what is read through it before that register is rewritten
            slot, pushes = None, 0
            for x in self.im.walk(fn, 16)[1:]:
                if x.mnem == "mov" and x.ops == "ebp, esp":
                    pushes = 0
                    continue
                if x.mnem == "push":
                    pushes += 1
                    if x.ops == areg:
                        slot = -4 * pushes
                        break
            if slot is not None:
                for x in self.body(fn):
                    mm = re.fullmatch(rf"(e[a-z]{{2}}), dword ptr \[ebp - 0x{-slot:x}\]", x.ops) if x.mnem == "mov" else None
                    if not mm:
                        continue
                    r = mm.group(1)
                    todo2, seen2 = [self.nxt(x.addr, 1).addr], set()
                    while todo2:                   # by control flow, until r is written again (or a call clobbers it)
                        a2 = todo2.pop()
                        while a2 not in seen2 and len(seen2) < 400:
                            y = self.insn(a2)
                            seen2.add(a2)
                            for m2 in re.finditer(rf"\[{r} \+ (0x[0-9a-f]+|\d+)\]", y.ops):
                                if int(m2.group(1), 0) >= 4 * n:
                                    beyond.append(y.addr)
                            if r in self.im.regs_rw(y)[1] or y.mnem in ("ret", "retf"):
                                break
                            if y.mnem == "call" and r in ("eax", "ecx", "edx"):
                                break
                            if y.mnem == "jmp":
                                if not y.ops.startswith("0x"):
                                    break
                                a2 = int(y.ops, 16)
                                continue
                            if y.mnem.startswith("j") and y.ops.startswith("0x"):
                                todo2.append(int(y.ops, 16))
                            a2 = a2 + y.size
            reg, base = areg, 0
        self.check(src_n == n and not extra and not beyond, f"{names[0]} takes exactly {n} parameters, what the wrapper "
                   f"forwards: the release header declares {n}, no call stores a {n + 1}th, and the body never reads "
                   f"[{reg}+0x{base + 4 * n:X}] or beyond", f"header {src_n}, extra stores {[_hx(e) for e in extra]}, "
                   f"reads beyond {[_hx(b) for b in beyond]}")

    def entry_cover(self, fn: int, names: tuple[str, ...], installed_at: tuple[int, ...] = (), census: bool = True,
                    inlined: tuple[int, str] = (0, "")):
        """An ENTRY-detoured function: every way in passes its entry. No twin (a clone would be entered elsewhere), the
        source's call census matches the binary's E8 calls (an inlined copy bypasses the entry), and no further
        engine site installs it. `inlined`: see census."""
        tw = self.twins(fn)
        self.check(not tw, f"no other function is a byte-for-byte twin of {names[0]}", str([_hx(t) for t in tw]))
        self.cdecl_entry(fn, names[0])
        if census:
            self.census(fn, names, inlined)
        self.not_installed(fn, names[0], installed_at)

    def region(self, start: int, stop: int, limit: int = 2000) -> set[int]:
        """Every instruction reachable forward from start before reaching stop (control flow, not address order).
        Fails when a path leaves the function, returns, or takes an indirect jump first."""
        lo, hi = self.im.func_of(start)
        seen: set[int] = set()
        todo = [start]
        while todo:
            a = todo.pop()
            while a != stop and a not in seen:
                if len(seen) > limit:
                    raise Fail("region walk too long")
                if not lo <= a < hi:
                    raise Fail(f"a path from +{_hx(start)} leaves the function at +{_hx(a)} before +{_hx(stop)}")
                x = self.insn(a)
                seen.add(a)
                if x.mnem in ("ret", "retf"):
                    raise Fail(f"a path from +{_hx(start)} returns at +{_hx(a)} before +{_hx(stop)}")
                if x.mnem == "jmp":
                    if not x.ops.startswith("0x"):
                        raise Fail(f"indirect jmp at +{_hx(a)} inside the region")
                    a = int(x.ops, 16)
                    continue
                if x.mnem.startswith("j") and x.ops.startswith("0x"):
                    todo.append(int(x.ops, 16))
                a = a + x.size
        return seen

    def extent(self, fn: int, limit: int = 20000) -> set[int]:
        """A function's instructions by CONTROL FLOW from its entry: fall-through and direct jumps (into .cold parts
        too), never through calls. An indirect jump that is not a recognised switch fails."""
        if not hasattr(self, "_extents"):
            self._extents = {}
        if fn in self._extents:
            return self._extents[fn]
        seen: set[int] = set()
        todo = [fn]
        while todo:
            a = todo.pop()
            while a not in seen:
                if len(seen) > limit:
                    raise Fail(f"+{_hx(fn)}: extent walk too long")
                if a != fn and a in self.im.entries:
                    break                          # another function's entry: a tail call / fall-through, not ours
                x = self.insn(a)
                seen.add(a)
                if x.mnem in ("ret", "retf", "ud2", "hlt", "int3"):
                    break
                if x.mnem == "jmp":
                    if x.ops.startswith("0x"):
                        a = int(x.ops, 16)
                        continue
                    m = TI._JTAB.match(x.ops)
                    if not m:
                        raise Fail(f"+{_hx(fn)}: indirect jmp at +{_hx(a)} ({x.ops})")
                    t = int(m.group(1), 16) - self.im.base
                    while t in self.im.relocs and self.im.in_text(self.im.u32(t) - self.im.base):
                        todo.append(self.im.u32(t) - self.im.base)
                        t += 4
                    break
                if x.mnem.startswith("j") and x.ops.startswith("0x"):
                    todo.append(int(x.ops, 16))
                a = a + x.size
        self._extents[fn] = seen
        return seen

    def block_start(self, a: int) -> int:
        """The first instruction of the basic block holding a (walk back while the only way in is falling through)."""
        while True:
            pr = self.im.preds(a)
            prev = self.im.back(a, 1)
            if not pr or len(pr) != 1 or not prev or pr[0] != prev[0].addr or prev[0].mnem.startswith(("j", "ret")):
                return a
            a = prev[0].addr

    def reach_avoiding(self, fn: int, cut: int, limit: int = 20000) -> set[int]:
        """fn's instructions reachable from its entry by control flow (as extent) without passing `cut`: what `cut`
        does NOT dominate."""
        seen: set[int] = set()
        todo = [fn]
        while todo:
            a = todo.pop()
            while a not in seen and a != cut:
                if len(seen) > limit:
                    raise Fail(f"+{_hx(fn)}: reach walk too long")
                if a != fn and a in self.im.entries:
                    break
                x = self.insn(a)
                seen.add(a)
                if x.mnem in ("ret", "retf", "ud2", "hlt", "int3"):
                    break
                if x.mnem == "jmp":
                    if x.ops.startswith("0x"):
                        a = int(x.ops, 16)
                        continue
                    labels = self._switch_targets().get(a)
                    if not labels:
                        raise Fail(f"+{_hx(fn)}: indirect jmp at +{_hx(a)} ({x.ops})")
                    todo.extend(labels)
                    break
                if x.mnem.startswith("j") and x.ops.startswith("0x"):
                    todo.append(int(x.ops, 16))
                a = a + x.size
        return seen

    def gate_block(self, site: int, stop_at_call: bool = True, flags_dead: bool = False) -> list[int]:
        """The straight-line run a site governs: from the site to the first call or branch. Every instruction after the
        site must be reachable only by falling through from the one before it (nothing jumps past the stub into
        the work it gates). With flags_dead, nothing in the run may read the flags before writing them (the stub's
        replay leaves them as its own code set them). Returns the offending instructions."""
        bad = []
        x = self.insn(site)
        a = site + x.size
        flags_written = not flags_dead
        while True:
            y = self.insn(a)
            if a in self.im.entries or self.im.jumps.get(a) or a in self.im.case_src:
                bad.append(a)
            reads = y.mnem.startswith(("set", "cmov", "adc", "sbb", "pushf", "lahf")) or \
                (y.mnem.startswith("j") and y.mnem != "jmp")
            if reads and not flags_written:
                bad.append(a)
            if y.mnem in ("cmp", "test", "add", "sub", "and", "or", "xor", "inc", "dec", "neg", "shl", "shr", "sar",
                          "imul", "call"):
                flags_written = True
            if y.mnem == "call" and stop_at_call or y.mnem.startswith("j") or y.mnem in ("ret", "retf"):
                break
            a += y.size
        return bad

    def slot_writes(self, x: TI.Insn, disp: int, size: int = 4) -> bool:
        """Does x write any byte of the frame slot [ebp+disp, +size) -- any width -- or take an address at or below it
        (a buffer that could cover it)?"""
        if x.mnem == "lea":
            m = re.search(r"\[ebp - (0x[0-9a-f]+)\]", x.ops)
            return bool(m) and not x.ops.startswith("esp,") and -int(m.group(1), 16) <= disp
        if x.mnem.startswith("rep") or x.mnem.startswith("stos"):
            return True
        if x.mnem in ("cmp", "test", "push") or not x.ops:
            return False
        dst = x.ops.split(", ")[0]
        m = re.fullmatch(r"(byte|word|dword|qword|xmmword) ptr \[ebp - (0x[0-9a-f]+|\d+)\]", dst)
        if not m:
            return False
        width = {"byte": 1, "word": 2, "dword": 4, "qword": 8, "xmmword": 16}[m.group(1)]
        lo = -int(m.group(2), 0)
        return lo < disp + size and disp < lo + width

    def slot_defs(self, at: int, disp: int, size: int = 4) -> tuple[set[int], str | None]:
        """Writes of the slot reaching `at` on every path; a path that reaches the containing function's own entry
        first contributes no write (the slot is then whatever the function left there, as for Thinker's own read)."""
        fn = self.im.func_of(at)[0]
        found: set[int] = set()
        seen: set[int] = set()
        todo = [at]
        n = 0
        while todo:
            a = todo.pop()
            if a == fn:
                continue
            ps = self.im.preds(a)
            if ps is None:
                return found, f"+{_hx(a)} is entered from an unknown place"
            for q in ps:
                if q in seen:
                    continue
                seen.add(q)
                n += 1
                if n > 20000:
                    return found, "path search too long"
                x = self.insn(q)
                if self.slot_writes(x, disp, size):
                    found.add(q)
                else:
                    todo.append(q)
        return found, None

    def entered_only_through(self, region: set[int], site: int) -> list[int]:
        """Instructions of the region that control can reach from OUTSIDE it without passing the site."""
        bad = []
        for a in region:
            if a == site:
                continue
            ps = self.im.preds(a)
            if ps is None or any(p not in region for p in ps):
                bad.append(a)
        return sorted(bad)

    def check(self, cond: bool, s: str, why: str = "") -> None:
        if not cond:
            raise Fail(f"second check failed: {s}" + (f" -- {why}" if why else ""))
        self.checks.append(s)

    @staticmethod
    def one(xs, what: str):
        xs = sorted(set(xs))
        if len(xs) != 1:
            raise Fail(f"{what}: {len(xs)} matches" + (" (" + ", ".join(_hx(x) for x in xs[:8]) + ")" if xs else ""))
        return xs[0]

    # ---- primitives ----------------------------------------------------------------------------------------------
    def install(self, site: int) -> int:
        kind, name = INSTALLS[site]
        cands = self.im.install_list.get(site, [])
        fns = sorted({f for f, _ in cands})
        if not fns:
            raise Fail(f"Thinker installs nothing at engine 0x{site:X} (patch_setup pairs)")
        if len(fns) > 1:
            raise Fail(f"engine 0x{site:X}: {len(fns)} different functions are installed there "
                       f"({', '.join(_hx(f) for f in fns)})")
        k = self.im.install_kind.get(site)
        if k != kind:
            raise Fail(f"engine 0x{site:X}: Thinker writes a {k}, not a {kind}")
        return fns[0]

    def source_names(self, site: int) -> None:
        """Second check for an install anchor: the release source's patch.cpp installs the expected function there."""
        kind, name = INSTALLS[site]
        if self.src is None:
            raise Fail("no --src: cannot confirm the install from Thinker's patch.cpp")
        # EVERY write_* at this site, however its second argument is spelled; exactly one, naming the function
        alls = re.findall(rf"write_(\w+)\(\s*0x0*{site:X}\s*,(.*?)\)\s*;", self.patch_cpp(), re.I)
        ok = len(alls) == 1 and alls[0][0] == kind and re.fullmatch(rf"\s*\(int\)\s*&?{name}\s*", alls[0][1])
        self.check(bool(ok), f"patch.cpp: one write_{kind}(0x{site:X}, {name}) and no other write at that site",
                   f"source has {alls}")

    def installed(self, site: int, also: tuple[int, ...] = ()) -> int:
        """An install anchor with its source check (and any further engine sites that must install the same fn)."""
        fn = self.install(site)
        kind, name = INSTALLS[site]
        self.anchor(f"Thinker's {name}: the one function patch_setup writes as a {kind} at engine 0x{site:X}")
        self.source_names(site)
        for s in also:
            self.check(self.install(s) == fn, f"engine 0x{s:X} installs the same function (a second route)")
            self.source_names(s)
        self.install_property(fn, name)
        return fn

    def engine_dead_sites(self, sites: tuple[int, ...]) -> dict[int, str]:
        """Which of these engine addresses sit in an engine function that no longer runs under THIS release (site ->
        that function's name): its patch.cpp replaces the function unconditionally -- a write_jump at its entry, or
        every reference taken -- and nothing else enters it. Measured, not listed: thinker_overlap's bypass pass on
        this release's source tree, the clean engine exe and the clean PRACX DLL (an engine function whose entry
        PRACX's DLL holds may still be called from there: never dead). Only a body the pass calls plainly dead
        counts (_engine_dead_bodies).

        The answer is a fact about Thinker's build alone: nothing of OURS is given to the pass (no patches.yaml, no
        uimod source, no kUndo table), so re-pinning the same thinker.dll gives the same table whatever our own
        tree holds. What our code does with a body Thinker replaced is the conflict report's question
        (thinker_overlap.py --bypass), not this one's.

        The two game files are read HERE and nowhere else in a run (the resolver's only use of the game folder), and
        only as the bytes they are known to be: thinker_overlap.clean_exe / load_pracx accept each by MD5 (the clean
        exe bases, PRACX's DLL as shipped) and refuse anything else -- an absent file, the live exe with our patch
        set in it, the prax.dll our installer patched -- so this raises Fail, naming the file, its MD5 and the
        accepted ones, instead of measuring on other bytes. The MD5s used go into the run (Ctx.game_files -> the
        table's `game_files_read` and the report), and the cache is keyed on them with the release tree."""
        import thinker_overlap as TO
        try:
            base = TO.clean_exe()
            pracx = TO.load_pracx()
        except TO.GameFileError as e:
            self.game_files_refused = str(e)
            raise Fail(f"cannot measure which engine functions this release replaces: {e}") from None
        exe_md5, pracx_md5 = base.checked["md5"], pracx["md5"]
        for what, h in (("the clean engine exe", exe_md5), ("PRACX's clean DLL", pracx_md5)):
            if {"what": what, "md5": h} not in self.game_files:
                self.game_files.append({"what": what, "md5": h})
        key = (tuple(e["key"] for _s, e in self.source_files()), exe_md5, pracx_md5)
        if key not in _ENGINE_DEAD:
            if exe_md5 not in _ENGINE:
                _ENGINE[exe_md5] = (base, TO.CodeIndex(base))
            base, code = _ENGINE[exe_md5]
            pracx = _PRACX.setdefault(pracx_md5, pracx)
            b = TO.bypass(TO.load_thinker(Path(self.src)), Path(self.src), base, dict(_NO_LV), code, pracx=pracx)
            _ENGINE_DEAD[key] = _engine_dead_bodies(b)
        dead = _ENGINE_DEAD[key]
        return {s: n for s in sites for lo, hi, n in dead if lo <= s < hi}

    def port(self, name: str) -> int | None:
        """A Thinker function that exists only from some release on (PORTS), installed as a call at the engine call
        sites of the engine function it replaces. None when this build installs nothing at ANY of those sites and
        its patch.cpp writes none of them: the engine's own function still runs there. The function when the binary
        installs ONE function at every site that sits in an engine function that STILL RUNS and patch.cpp names it at
        each: a site inside an engine body the release replaces anyway (5.6.2 writes Path_move at 0x4CB36C, inside
        action_go_to, which its own write_jump replaces) may be written or not -- which sites those are is measured
        on this release (engine_dead_sites), never listed. Anything in between fails: the binary and patch.cpp
        disagreeing about a site, or a site in running engine code left to the engine's own function."""
        sites = PORTS[name]
        if self.src is None:
            raise Fail("no --src: cannot tell from Thinker's patch.cpp whether this release has its own " + name)
        in_bin = [s for s in sites if self.im.install_list.get(s)]
        in_src = [s for s in sites if re.search(rf"write_\w+\(\s*0x0*{s:X}\s*,", self.patch_cpp(), re.I)]
        if not in_bin and not in_src:
            return None
        rule = "every site in an engine function that still runs, or none"
        if in_bin != in_src:
            raise Fail(f"Thinker's own {name}: the binary installs something at {len(in_bin)} of its {len(sites)} "
                       f"engine call sites and patch.cpp writes {len(in_src)} of them ({rule}); they disagree about "
                       + ", ".join(f"0x{s:X}" for s in sorted(set(in_bin) ^ set(in_src))))
        missing = [s for s in sites if s not in in_bin]
        if missing:
            dead = self.engine_dead_sites(sites)
            live = [s for s in missing if s not in dead]
            if live or not [s for s in in_bin if s not in dead]:
                raise Fail(f"Thinker's own {name}: installed at {len(in_bin)} of its {len(sites)} engine call sites "
                           f"({rule}); not at " + ", ".join(
                               f"0x{s:X} (" + (f"inside {dead[s]}, which this release replaces" if s in dead else
                                               "engine code that still runs") + ")" for s in missing))
        fn = self.installed(in_bin[0], also=tuple(in_bin[1:]))
        if missing:
            self.check(True, f"Thinker's own {name} is installed at every engine call site that still runs "
                       f"({len(in_bin)} of {len(sites)}); the other {len(missing)} sit in engine bodies this release "
                       "replaces (" + ", ".join(f"0x{s:X} in {dead[s]}" for s in missing) + "), measured on "
                       + " and ".join(f"{g['what']} (MD5 {g['md5']})" for g in self.game_files))
        kind, arg = INSTALL_PROPS[name]
        if kind == "calls":
            self.source_names(arg)                 # the callee the property names is itself what patch.cpp installs
        return fn

    def install_property(self, fn: int, name: str) -> None:
        """A binary-side check of what the install pair named: the body references the string the release source
        gives that function, or has its call-graph fact."""
        kind, arg = INSTALL_PROPS[name]
        lo, hi = self.im.func_of(fn)
        if kind in ("string", "label", "prefix"):
            if kind == "prefix":
                cands = [m.start() for m in re.finditer(re.escape(arg) + rb"[0-9.]+\0", self.im.img)]
            elif kind == "label":
                cands = self.im.strings_equal(arg, (".data",))
            else:
                cands = self.im.strings_equal(arg)
            ok = any(lo <= a < hi for r in cands for a in self.im.dll_refs.get(r, []))
            self.check(ok, f"{name}'s body references {arg.decode()!r} (the release source's)")
        elif kind == "cellcall":
            cells = [c for c in self.im.cells_holding(arg, (".data", ".rdata"))]
            self.check(any(self.cell_calls_in(fn, c) for c in cells), f"{name} calls through the cell holding engine "
                       f"0x{arg:X} (its own fallback)")
        elif kind == "engcall":
            va, what = arg
            cells = [c for c in self.im.cells_holding(va, (".data", ".rdata"))]
            self.check(any(self.cell_calls_in(fn, c) for c in cells), f"{name} calls the engine's {what} through the "
                       f"cell holding 0x{va:X} (the release source's)")
        elif kind == "calls":
            other = self.install(arg)
            self.check(other in self.callees(fn), f"{name} calls the function installed at engine 0x{arg:X}")
        elif kind == "store":
            ok = any(x.mnem == "mov" and re.fullmatch(r"byte ptr \[e[a-z]{2} \+ 0x28\], [a-d]l", x.ops)
                     for x in self.body(fn))
            self.check(ok, f"{name}: {arg}")

    def cell(self, va: int) -> int:
        cells = [c for c in self.im.cells_holding(va, (".data", ".rdata"))
                 if c in self.im.dll_refs or c in self.im.cell_calls]
        return self.one(cells, f"code-referenced dword holding engine 0x{va:X}")

    def cell_is_read_only_pointer(self, c: int) -> None:
        """Every code reference to the cell is a memory READ of it (a call through it or a load): never a write,
        never its address taken as an immediate."""
        users = self.im.dll_refs.get(c, [])
        mem = f"[0x{self.im.base + c:x}]"
        bad = []
        for a in users:
            x = self.im.insn_at(a)
            ops = x.ops if x else ""
            writes = ops.startswith(f"dword ptr {mem},") and x.mnem not in ("cmp", "test")
            reads = x is not None and f"dword ptr {mem}" in ops and x.mnem != "lea" and not writes
            if not reads:
                bad.append(a)
        self.check(bool(users) and not bad, f"every one of the {len(users)} code references reads the cell "
                   "(a call through it or a load; no write, no address taken)", f"other uses at {[_hx(b) for b in bad]}")

    def string(self, s: bytes) -> int:
        return self.one([r for r in self.im.strings_equal(s) if r in self.im.dll_refs], f"referenced string {s!r}")

    def label(self, default: bytes) -> int:
        """A .data char array by its default (initialised) text."""
        return self.one([r for r in self.im.strings_equal(default, (".data",))], f".data array initialised to {default!r}")

    def body(self, fn: int) -> list[TI.Insn]:
        """fn's instructions by CONTROL FLOW (its .cold parts too, other functions' code never), in address order.
        Real 5.5 / 5.6 builds already split mod_battle_fight_2, order_veh and probe into hot and cold parts that sit
        inside other functions' address ranges, so an address-range body misses code that belongs to fn."""
        return [self.insn(a) for a in sorted(self.extent(fn))]

    def calls_in_extent(self, fn: int, target: int) -> list[int]:
        return sorted(a for a in self.extent(fn) if self.im.img[a] == 0xE8 and self.insn(a).size == 5
                      and self.im.call_target(a) == target)

    def calls_in(self, fn: int, target: int) -> list[int]:
        return [x.addr for x in self.body(fn) if self.im.img[x.addr] == 0xE8 and self.im.call_target(x.addr) == target]

    def cell_calls_in(self, fn: int, cell: int) -> list[int]:
        return [x.addr for x in self.body(fn) if self.im.cell_of_call(x.addr) == cell]

    def refs_in(self, fn: int, rva: int) -> list[int]:
        ext = self.extent(fn)
        return [a for a in self.im.dll_refs.get(rva, []) if a in ext]

    def callees(self, fn: int) -> set[int]:
        return {t for t in self.im.callees(fn) if t is not None and self.im.in_text(t)}

    def caller_fns(self, fn: int) -> list[int]:
        return [self.im.func_of(c)[0] for c in self.im.callers(fn)]

    def eng_cells(self, fn: int) -> set[int]:
        """Engine VAs a function reaches through .data/.rdata cells (globals read, functions called)."""
        lo, hi = self.im.func_of(fn)
        out = set()
        for x in self.body(fn):
            for r in range(x.addr, x.addr + x.size):
                if r in self.im.relocs:
                    c = self.im.u32(r) - self.im.base
                    if self.im.section_of(c) in (".data", ".rdata") and c % 4 == 0:
                        v = self.im.u32(c)
                        if TI.ENGINE_LO <= v < TI.ENGINE_HI:
                            out.add(v)
        return out

    def insn(self, a: int) -> TI.Insn:
        x = self.im.insn_at(a)
        if x is None:
            raise Fail(f"no instruction boundary at +{_hx(a)}")
        return x

    def text(self, a: int) -> str:
        x = self.insn(a)
        return f"{x.mnem} {x.ops}".strip()

    def nxt(self, a: int, k: int = 1) -> TI.Insn:
        i = self.im.index_of(a) + k
        return self.im.insns[i]

    def span(self, a: int, n: int, extra: int = 0) -> str:
        """Bytes of n whole instructions from a, plus `extra` bytes of the next one -- a witness uimod compares raw,
        so none of them may be relocated (thinker.dll is rebased: such a byte never matches in game)."""
        xs = self.im.walk(a, n + (1 if extra else 0))
        end = xs[n - 1].addr + xs[n - 1].size if n else a
        self.no_relocs(a, end - a + extra, "a byte witness")
        return self.im.bytes_at(a, end - a + extra).hex(" ").upper()

    def no_relocs(self, a: int, n: int, what: str) -> None:
        rel = [r for r in range(a - 3, a + n) if r in self.im.relocs and r + 4 > a]
        if rel:
            raise Fail(f"{what} at +{_hx(a)} ({n} bytes) holds a relocated operand at {[_hx(r) for r in rel]}: uimod "
                       "compares / copies these bytes raw, and thinker.dll is rebased in game")

    def arg_def(self, call: int, k: int) -> TI.Insn:
        """The instruction that stores argument k ([esp + 4k]) for the call at `call`, on every path (unique): a plain
        `mov dword ptr [esp + 4k], <src>`, with nothing after it that can change a byte of the slot or move esp
        before the call (_stack_write: any store that may overlap it, whatever its opcode or width; a store through
        a register that may point there; an instruction this proof does not know)."""
        slot = esp_slot(k)
        defs, why = self.im.reaching(call, lambda x: _stack_write(self, x, 4 * k, 4, call) is not None)
        if why or len(defs) != 1:
            raise Fail(f"argument {k} of the call at +{_hx(call)}: {why or f'{len(defs)} reaching stores'}")
        x = self.im.insn_at(defs.pop())
        if not (x.mnem == "mov" and x.ops.startswith(slot + ",")):
            raise Fail(f"argument {k} of the call at +{_hx(call)}: reached `{x.mnem} {x.ops}` at +{_hx(x.addr)} first "
                       f"({_stack_write(self, x, 4 * k, 4, call)[1]})")
        return x

    def reg_def(self, at: int, reg: str) -> TI.Insn:
        defs, why = self.im.reaching_def(at, reg)
        if why or len(defs) != 1:
            raise Fail(f"{reg} before +{_hx(at)}: {why or f'{len(defs)} reaching definitions'}")
        return self.im.insn_at(defs.pop())

    def arg_value_def(self, call: int, k: int) -> TI.Insn:
        """Follow argument k back through `mov [esp+4k], reg` to the reaching definition of that register."""
        st = self.arg_def(call, k)
        src = st.ops.split(", ", 1)[1]
        if not re.fullmatch(r"e[a-z]{2}", src):
            return st
        return self.reg_def(st.addr, src)

    def entry_slots(self, fn: int, limit: int = 60) -> dict[str, int]:
        """Symbolic run of a function's straight-line entry block: which ebp slots receive which parameter (the
        GCC aligned frame: `lea ecx, [esp+4]` ... `mov reg, [ecx + 4k]`) and which receive MapWin->cOwner."""
        regs: dict[str, str] = {}
        slots: dict[str, int] = {}
        for x in self.im.walk(fn, limit):
            if x.mnem.startswith("j") or x.mnem in ("call", "ret"):
                break
            o = x.ops
            if x.mnem == "lea" and o == "ecx, [esp + 4]":
                regs["ecx"] = "args"
                continue
            m = re.fullmatch(r"(e[a-z]{2}), dword ptr \[(e[a-z]{2})(?: \+ (0x[0-9a-f]+|\d+))?\]", o) if x.mnem == "mov" else None
            if m:
                dst, b, d = m.group(1), m.group(2), int(m.group(3) or "0", 0)
                if regs.get(b) == "args":
                    regs[dst] = f"arg{d // 4}"
                elif regs.get(b) == "mapwin" and d == MAPWIN_OWNER:
                    regs[dst] = "mapwin_owner"
                else:
                    regs.pop(dst, None)
                continue
            m = re.fullmatch(r"(e[a-z]{2}), dword ptr \[(0x[0-9a-f]+)\]", o) if x.mnem == "mov" else None
            if m:
                c = int(m.group(2), 16) - self.im.base
                regs[m.group(1)] = "mapwin" if self.im.section_of(c) in (".data", ".rdata") and self.im.u32(c) == VA_MAPWIN else "?"
                continue
            m = re.fullmatch(r"dword ptr \[ebp - (0x[0-9a-f]+)\], (e[a-z]{2})", o) if x.mnem == "mov" else None
            if m and m.group(2) in regs and regs[m.group(2)] not in ("args", "mapwin", "?"):
                slots.setdefault(regs[m.group(2)], -int(m.group(1), 16))
                slots.setdefault(regs[m.group(2)] + "@", x.addr)
                continue
            for w in self.im.regs_written(x):
                regs.pop(w, None)
        return slots

    def movable(self, x: TI.Insn, esp_args: int | None = None) -> bool:
        """An instruction a trampoline can run from another address: no relative branch / call / loop, no ret, and
        no esp-relative memory operand (the detours are entered by a jump). `esp_args` = n: the instruction opens an
        ENTRY whose trampoline is called exactly like the function with its n stack arguments, so an operand inside
        that argument frame ([esp+4] .. [esp+4n-1], before any push) means the same in the trampoline."""
        if x.mnem.startswith(("j", "loop")) or x.mnem in ("call", "ret", "retf"):
            return False
        if not ("[" in x.ops and "esp" in x.ops):
            return True
        if esp_args is None:
            return False
        mems = re.findall(r"\[([^\]]*)\]", x.ops)
        for m in mems:
            if "esp" not in m:
                continue
            k = re.fullmatch(r"esp \+ (0x[0-9a-f]+|\d+)", m)
            if not k or not 4 <= int(k.group(1), 0) < 4 + 4 * esp_args:
                return False
        return True

    def interior_targets(self, a: int, n: int) -> list[int]:
        """Addresses strictly inside [a, a+n) that control can arrive at: a jump target, an entry, a case label."""
        return [t for t in range(a + 1, a + n) if t in self.im.jumps or t in self.im.entries or t in self.im.case_src]

    def detour_lens(self, fn: int, upto: int = 16, esp_args: int | None = None) -> list[int]:
        """Every valid entry-detour length (>= 5): whole movable instructions, nothing branching into them. An
        esp-relative operand counts as movable only in the first instruction and only inside the argument frame
        (`esp_args`; see movable)."""
        out, n = [], 0
        for x in self.im.walk(fn, 10):
            if not self.movable(x, esp_args if n == 0 else None) or self.interior_targets(fn, n + x.size):
                break
            n += x.size
            if n >= 5:
                out.append(n)
            if n >= upto:
                break
        return out

    def site_len(self, a: int) -> int:
        """A mid-function jmp site whose stub replays exactly the one instruction at a: its length, >= 5, nothing
        branching into it, nothing relocated in it (the stub's asm replays it as written)."""
        x = self.insn(a)
        if x.size < 5 or self.interior_targets(a, x.size) or not self.movable(x):
            raise Fail(f"+{_hx(a)}: {x.mnem} {x.ops} ({x.size} bytes) cannot carry a 5-byte jmp replaying it")
        self.no_relocs(a, x.size, "a replayed instruction")
        return x.size

    def detour(self, fn: int) -> tuple[int, str]:
        """The entry detour uimod writes: whole instructions until >= MIN_DETOUR bytes, none a relative branch /
        call, none reading esp-relative memory that a trampoline would shift. Returns (length, the check pattern:
        those bytes with relocated ones as ??, then the next instruction's bytes up to its first relocated byte, at
        most four -- what uimod compares to prove the copy ends on an instruction boundary)."""
        n, pat = 0, []
        for x in self.im.walk(fn, 8):
            b = self.im.bytes_at(x.addr, x.size)
            if n >= MIN_DETOUR:
                rb = {r for y in self.im.walk(x.addr, 4) for r in self._reloc_bytes(y)}
                tail = self.im.bytes_at(fn + n, 4)
                for i in range(4):
                    if (fn + n + i) in rb:
                        break
                    pat.append(f"{tail[i]:02X}")
                return n, " ".join(pat)
            if not self.movable(x) or self.interior_targets(fn, n + x.size):
                raise Fail(f"entry +{_hx(fn)}: {x.mnem} {x.ops} at +{_hx(x.addr)} cannot be moved into a trampoline "
                           "(a branch / call / esp-relative operand, or a jump target inside the copied bytes)")
            pat.extend("??" if (x.addr + i) in self._reloc_bytes(x) else f"{b[i]:02X}" for i in range(x.size))
            n += x.size
        raise Fail(f"entry +{_hx(fn)}: no detour boundary")

    def _reloc_bytes(self, x: TI.Insn) -> set[int]:
        out = set()
        for r in range(x.addr - 3, x.addr + x.size):
            if r in self.im.relocs:
                out.update(range(r, r + 4))
        return out

    def completeness(self, fn: int, sites: list[int], name: str) -> None:
        """A brute-force scan of the raw image, independent of the instruction index: every byte position whose
        E8 / E9 / Jcc rel32 or EB / Jcc rel8 lands on fn, and every dword anywhere equal to fn's address. The E8 hits
        must be exactly the listed sites; nothing else may reach fn. Then: no other function is fn's twin (a GCC
        clone of it would be a caller the list cannot see)."""
        import numpy as np
        if not hasattr(self, "_raw_branches"):
            # where every byte position of .text WOULD branch to, read as each branch form: the same for every fn
            # asked about in this run (it reads the image only), so it is worked out once per run
            img = np.frombuffer(self.im.img, dtype=np.uint8)
            lo, hi = self.im.text_lo, self.im.text_hi
            pos = np.arange(lo, hi - 5, dtype=np.int64)
            rel32 = (img[pos + 1].astype(np.int64) | (img[pos + 2].astype(np.int64) << 8) |
                     (img[pos + 3].astype(np.int64) << 16) | (img[pos + 4].astype(np.int64) << 24))
            rel32 = np.where(rel32 >= 1 << 31, rel32 - (1 << 32), rel32)
            rel32b = (img[pos + 2].astype(np.int64) | (img[pos + 3].astype(np.int64) << 8) |
                      (img[pos + 4].astype(np.int64) << 16) | (np.append(img[pos[1:] + 4], 0).astype(np.int64) << 24))
            rel32b = np.where(rel32b >= 1 << 31, rel32b - (1 << 32), rel32b)
            r8 = img[pos + 1].astype(np.int64)
            r8 = np.where(r8 >= 128, r8 - 256, r8)
            self._raw_branches = (
                pos, img[pos] == 0xE8, img[pos] == 0xE9, pos + 5 + rel32,
                (img[pos] == 0x0F) & (img[pos + 1] >= 0x80) & (img[pos + 1] <= 0x8F), pos + 6 + rel32b,
                (img[pos] == 0xEB) | ((img[pos] >= 0x70) & (img[pos] <= 0x7F)), pos + 2 + r8)
        pos, is_e8, is_e9, to5, is_jcc, to6, is_short, to2 = self._raw_branches
        e8 = pos[is_e8 & (to5 == fn)]
        e9 = pos[is_e9 & (to5 == fn)]
        jcc = pos[is_jcc & (to6 == fn)]
        short = pos[is_short & (to2 == fn)]
        # E8 / E9 hits must lie on decoded instruction boundaries (code hidden off the linear sweep is refused);
        # Jcc / rel8 hits are counted only on boundaries (a byte coincidence inside an instruction is not a branch)
        e8, e9 = sorted(int(a) for a in e8), sorted(int(a) for a in e9)
        off = [a for a in e8 + e9 if self.im.insn_at(a) is None]
        self.check(not off, f"every raw E8 / E9 byte reaching {name} starts a decoded instruction",
                   str([_hx(a) for a in off]))
        jcc = sorted(int(a) for a in jcc if self.im.insn_at(int(a)) is not None)
        short = sorted(int(a) for a in short if self.im.insn_at(int(a)) is not None)
        va = struct.pack("<I", self.im.base + fn)
        dwords = []
        k = self.im.img.find(va)
        while k >= 0:
            dwords.append(k)
            k = self.im.img.find(va, k + 1)
        ok = e8 == sorted(sites) and not e9 and not jcc and not short and not dwords and fn not in self.im.exports.values()
        self.check(ok, f"a raw byte scan of the image finds {name} reached only through these {len(sites)} E8 calls "
                   "(no jmp, no Jcc, no rel8, no stored address, not exported)",
                   f"E8 {[_hx(x) for x in e8]} E9 {e9} Jcc {jcc} rel8 {short} dwords {[_hx(x) for x in dwords]}")
        twins = self.twins(fn)
        self.check(not twins, f"no other function is a byte-for-byte twin of {name} (a clone would be an unlisted "
                   "caller path)", f"twins at {[_hx(t) for t in twins]}")
        self.not_installed(fn, name)
        self.census(fn, (name,))

    def masked(self, fn: int) -> bytes:
        """fn's bytes with every relocated dword and every E8 / E9 rel32 masked (a twin test, never an anchor)."""
        lo, hi = self.im.func_of(fn)
        b = bytearray(self.im.img[lo:hi])
        top = self.im.base + self.im.size_of_image
        for x in self.im.func_insns(lo):
            if self.im.img[x.addr] in (0xE8, 0xE9) and x.size == 5:
                b[x.addr - lo + 1:x.addr - lo + 5] = b"\0\0\0\0"
            # every operand dword that points into thinker.dll, relocated or not (a copy keeps the original's values)
            for r in range(x.addr, x.addr + x.size - 3):
                if r in self.im.relocs or self.im.base <= self.im.u32(r) < top:
                    b[r - lo:r - lo + 4] = b"\0\0\0\0"
        # drop trailing alignment padding instructions (nop, int3, MinGW's `lea esi, [esi]` forms)
        insns = self.im.func_insns(lo)
        end = len(b)
        for x in reversed(insns):
            if x.mnem in ("nop", "int3") or TI._PAD.match(f"{x.mnem} {x.ops}"):
                end = x.addr - lo
            else:
                break
        return bytes(b[:end])

    def twins(self, fn: int) -> list[int]:
        """Functions whose masked bytes START with fn's whole masked body (a clone, even one followed by other code
        in the same region). Pre-filtered on a few unmasked bytes so only plausible candidates are masked."""
        lo, hi = self.im.func_of(fn)
        me = self.masked(fn)
        probe = [i for i in range(len(me)) if me[i] != 0][:12]
        img = self.im.img
        out = []
        for s2 in self.im.starts:
            if s2 == lo:
                continue
            a, b = self.im.func_of(s2)
            if b - a < len(me) or any(img[a + i] != me[i] for i in probe):
                continue
            if self.masked(s2)[:len(me)] == me:
                out.append(s2)
        return out

    def live_in(self, at: int, regs: set[str], limit: int = 600, call_reads: bool = True) -> str | None:
        """None when no register of `regs` is read before being fully written on any path from `at`; else why."""
        todo = [(at, frozenset(regs))]
        seen = set()
        n = 0
        while todo:
            a, rs = todo.pop()
            while rs:
                if (a, rs) in seen:
                    break
                seen.add((a, rs))
                n += 1
                if n > limit:
                    return "liveness walk too long"
                x = self.im.insn_at(a)
                if x is None:
                    return f"no instruction at +{_hx(a)}"
                rd, wr = self.im.regs_rw(x)
                if x.mnem == "call" and not call_reads:
                    # the callee's view of the registers is not read here, but the call's own operand is
                    rd = set(re.findall(r"\b(e[a-z]{2}|[a-d][xlh]|[sd]i)\b", x.ops)) if not x.ops.startswith("0x") else set()
                hit = rs & rd
                if x.mnem == "ret":
                    hit = hit | (rs & {"eax"})
                if hit:
                    return f"{sorted(hit)} read at +{_hx(a)} ({x.mnem} {x.ops})"
                rs = rs - (wr & {r for r in wr if self.im.full_write(x, r)})
                if x.mnem == "ret":
                    break
                if x.mnem == "jmp":
                    if not x.ops.startswith("0x"):
                        # a switch's jump table (the index pairs each case label with its switch jmp): every case
                        labels = self._switch_targets().get(a)
                        if not labels:
                            return f"indirect jmp at +{_hx(a)}"
                        todo.extend((t, rs) for t in labels)
                        break
                    a = int(x.ops, 16)
                    continue
                if x.mnem.startswith("j") and x.ops.startswith("0x"):
                    todo.append((int(x.ops, 16), rs))
                a = a + x.size
        return None

    def _switch_targets(self) -> dict[int, list[int]]:
        """Switch jmp -> its case labels (the index's case_src, inverted)."""
        if not hasattr(self, "_sw"):
            self._sw: dict[int, list[int]] = {}
            for lab, srcs in self.im.case_src.items():
                for j in srcs:
                    self._sw.setdefault(j, []).append(lab)
        return self._sw


# ==== the recipes ====================================================================================================
# Each recipe finds one value, records its anchor and its second check, and raises Fail on anything unexpected.

RECIPES: list[tuple[str, str, Callable[[Ctx], object]]] = []


def recipe(key: str, group: str):
    def deco(f):
        RECIPES.append((key, group, f))
        return f
    return deco


# ---- the pin -----------------------------------------------------------------------------------------------------
@recipe("pin.stamp", "pin")
def _(c: Ctx):
    c.anchor("PE FileHeader.TimeDateStamp")
    found = sorted({m.group(1).decode() for m in re.finditer(rb"Thinker Mod v([0-9][0-9.]*)\0", c.im.img)})
    c.check(c.src_version is not None and found == [c.src_version], "every \"Thinker Mod v...\" string in the DLL "
            f"names the version the release source defines (main.h MOD_VERSION = {c.src_version})", f"DLL has {found}")
    return c.im.stamp


@recipe("pin.size_of_image", "pin")
def _(c: Ctx):
    c.anchor("PE OptionalHeader.SizeOfImage")
    c.derived("pin.stamp (the same PE header, the build the source version names)")
    return c.im.size_of_image


# ---- installed functions ----------------------------------------------------------------------------------------
@recipe("fn.order_veh", "aivis")
def _(c):
    return c.installed(0x5947C0)


@recipe("fn.mod_enemy_move", "aivis")
def _(c):
    return c.installed(0x579362)


@recipe("fn.mod_alien_move", "aivis")
def _(c):
    return c.installed(0x56B65E)


@recipe("fn.mod_battle_fight", "aivis")
def _(c):
    return c.installed(0x4CACFD, also=(0x567234,))


@recipe("fn.mod_battle_fight_2", "aivis")
def _(c):
    return c.installed(0x506ADE, also=(0x568B1C, 0x5697AC, 0x56A2E2))


@recipe("fn.action_airdrop", "aivis")
def _(c):
    return c.installed(0x4CC360)


@recipe("fn.action_destroy", "aivis")
def _(c):
    return c.installed(0x4CAA50)


@recipe("fn.action_arty", "aivis.fix4")
def _(c):
    return c.installed(0x4CD090)


@recipe("fn.veh_skip", "aivis.fix3")
def _(c):
    return c.installed(0x5C1D20)


@recipe("fn.break_treaty", "aivis.fix4")
def _(c):
    return c.installed(0x55F770)


@recipe("fn.probe", "leaderfree")
def _(c):
    return c.installed(0x59F120)


@recipe("fn.BaseWin_draw_misc_eco_damage", "text")
def _(c):
    return c.installed(0x415AD8)


@recipe("fn.BaseWin_draw_farm_set_font", "text")
def _(c):
    return c.installed(0x40F8F8)


@recipe("fn.BaseWin_draw_energy_set_text_color", "text")
def _(c):
    return c.installed(0x4129E5)


@recipe("fn.window_scale_load_pcx", "text")
def _(c):
    return c.installed(0x45F3C2, also=(0x5D552E,))


# ---- engine cells -----------------------------------------------------------------------------------------------
def _cell_recipe(key, group, va, what):
    @recipe(key, group)
    def _(c):
        x = c.cell(va)
        c.anchor(f"the dword holding engine 0x{va:X} ({what}), the only one code references")
        c.cell_is_read_only_pointer(x)
        return x


for _k, _g, _va, _w in (("cell.Factions", "aivis", VA_FACTIONS, "Factions"), ("cell.VehCount", "aivis", VA_VEHCOUNT, "VehCount"), ("cell.MapWin", "aivis", VA_MAPWIN, "MapWin"),
                        ("cell.VehAttackFlags", "aivis", VA_VEH_ATTACK_FLAGS, "VehAttackFlags"),
                        ("cell.MultiplayerActive", "aivis", VA_MULTIPLAYER, "MultiplayerActive"),
                        ("cell.synch_veh", "aivis.fix3", VA_SYNCH_VEH, "synch_veh"),
                        ("text.kPtrWriteL3", "text", VA_WRITE_L3, "Buffer_write_l_3"),
                        ("text.kPtrWriteRightL5", "text", VA_WRITE_RIGHT_L5, "Buffer_write_right_l_5"),
                        ("leaderfree.kThPointer", "leaderfree", VA_NETMSG_POP2, "NetMsg_pop_2")):
    _cell_recipe(_k, _g, _va, _w)


@recipe("aivis.kEnemyMovePtr", "aivis")
def _(c):
    x = c.cell(VA_ENEMY_MOVE)
    c.anchor("the dword holding engine enemy_move 0x56B5B0, the only one code references")
    me = c.need("fn.mod_enemy_move")
    reach = {me} | c.callees(me)
    hits = [f for f in reach if c.cell_calls_in(f, x)]
    c.check(len(hits) >= 1, "mod_enemy_move (or the body it calls) calls through it -- the tutorial fallback (veh_turn.cpp)")
    direct = c.im.eng_refs.get(VA_ENEMY_MOVE, [])
    c.check(not direct, "no code reaches engine enemy_move by its address directly (the pointer swap would miss it)",
            str([_hx(d) for d in direct]))
    c.cell_is_read_only_pointer(x)
    return x


# ---- the order_veh / zone-of-control family ---------------------------------------------------------------------
@recipe("aivis.kOrderVeh", "aivis")
def _(c):
    fn = c.need("fn.order_veh")
    c.anchor("= fn.order_veh, entry-detoured")
    c.entry_cover(fn, ("order_veh",), installed_at=(0x5947C0,), census=False)   # GCC merges same-function calls
    c.caller_fn_census(fn, "order_veh")
    c.arity(fn, 3, ("order_veh",))
    return fn


@recipe("aivis.kOrderVehPrologue", "aivis")
def _(c):
    fn = c.need("fn.order_veh")
    n, pat = c.detour(fn)
    c.anchor(f"order_veh's entry: {n} bytes of whole, position-independent instructions")
    c.check(n == 6 and not any(r in c.im.relocs for r in range(fn - 3, fn + n)),
            "push ebp ; mov eax, <stack-probe size>: two whole instructions, nothing relocated (copied verbatim)")
    return c.im.bytes_at(fn, n).hex(" ").upper()


@recipe("data.NearbyTiles", "aivis")
def _(c):
    blob = b"".join(struct.pack("<ii", dx, dy) for dx, dy in NEARBY_TILES)
    hits = []
    for n, lo, hi in c.im.sections:
        if n == ".rdata":
            k = c.im.img.find(blob, lo, hi)
            while k >= 0:
                hits.append(k)
                k = c.im.img.find(blob, k + 1, hi)
    xs = sorted(h for h in hits if h in c.im.dll_refs)
    if not xs:
        raise Fail("no referenced .rdata table holds NearbyTiles' eight (dx, dy) pairs")
    c.anchor(f"the .rdata tables holding NearbyTiles' eight (dx, dy) pairs ({len(xs)}: identical copies)")
    c.check(all(x + 64 in c.im.dll_refs for x in xs), "code also references each one's end (a range-for bound)")
    return xs


def _zoc_family(c) -> dict[int, set[int]]:
    """Users of NearbyTiles that call has_pact -> their caller functions."""
    hp = c.need("aivis.kHasPact")
    users = {c.im.func_of(a)[0] for nt in c.need("data.NearbyTiles") for a in c.im.dll_refs.get(nt, [])}
    return {u: set(c.caller_fns(u)) for u in users if hp in c.callees(u)}


@recipe("aivis.kModZocMove", "aivis")
def _(c):
    ov = c.need("fn.order_veh")
    fam = _zoc_family(c)
    # zoc_move: mapsq, the base test, then zoc_sea -- a function with exactly two distinct DLL callees, one of them
    # a NearbyTiles+has_pact user; order_veh calls it twice in a row (veh_action.cpp `zoc_move(veh..) && zoc_move(tgt..)`)
    xs = c.body(ov)
    pairs = []
    calls = [x.addr for x in xs if c.im.img[x.addr] == 0xE8]
    for a, b in zip(calls, calls[1:]):
        if c.im.call_target(a) == c.im.call_target(b) and c.im.index_of(b) - c.im.index_of(a) <= 8:
            t = c.im.call_target(a)
            ce = c.callees(t)
            if len(ce) == 2 and len(ce & set(fam)) == 1:
                pairs.append(t)
    fn = c.one(pairs, "a function order_veh calls twice back to back whose two callees include one NearbyTiles user")
    c.anchor("order_veh's ZOC gate: two back-to-back calls of one function whose callees are mapsq and a "
             "NearbyTiles+has_pact scanner")
    c.got["_zoc_sea_from_move"] = (c.callees(fn) & set(fam)).pop()
    bf2 = c.need("fn.mod_battle_fight_2")
    c.check(bf2 in c.caller_fns(fn), "a second route: mod_battle_fight_2 (installed at engine 0x506ADE) calls it too "
            "(veh_combat.cpp `!zoc_move(m.x, m.y, faction_id_def)`)")
    return fn


@recipe("aivis.kSiteZocMoveGate", "aivis")
def _(c):
    ov, zm = c.need("fn.order_veh"), c.need("aivis.kModZocMove")
    sites = c.calls_in(ov, zm)
    calls = [x.addr for x in c.body(ov) if c.im.img[x.addr] == 0xE8]
    firsts = [a for a, b in zip(calls, calls[1:]) if a in sites and b in sites and c.im.index_of(b) - c.im.index_of(a) <= 8]
    s = c.one(firsts, "the first of order_veh's two consecutive zoc_move calls")
    c.anchor("order_veh: the first of its two consecutive zoc_move calls")
    a0 = c.text(c.arg_value_def(s, 0).addr)
    b0 = c.text(c.arg_value_def(sites[sites.index(s) + 1], 0).addr)
    c.check(a0 != b0, "the two calls test different tiles (veh x,y then target x,y)", f"{a0} / {b0}")
    return s


def _live_preds(c, a: int) -> list[int] | None:
    """preds(a) without dead alignment padding (a nop / `lea esi, [esi]` that nothing reaches: it sits after a ret or
    a jmp and only pads the next block)."""
    ps = c.im.preds(a)
    if ps is None:
        return None
    return [p for p in ps if not ((c.insn(p).mnem == "nop" or TI._PAD.match(c.text(p))) and c.im.preds(p) == [])]


def _only_through(c, frm: int, to: int, bad) -> bool:
    """Every path into `to` comes through `frm`, and no instruction for which bad(insn) holds lies on any of them
    after the last `frm`."""
    defs, why = c.im.reaching(to, lambda z: z.addr == frm or bad(z))
    return not why and defs == {frm}


def _keeps_esp(c, call) -> bool:
    """A direct call of a DLL function that returns with a plain `ret` everywhere and jumps to no other function:
    the caller's esp is the same after it (a `ret n` callee, a tail call or a call through a pointer is not proven)."""
    if c.im.img[call.addr] != 0xE8 or call.size != 5:
        return False
    t = c.im.call_target(call.addr)
    if t is None or not c.im.in_text(t):
        return False
    try:
        ext = c.extent(t)
    except Fail:
        return False
    rets = [c.insn(q) for q in ext if c.insn(q).mnem.startswith("ret")]
    # (a switch's `jmp [reg*4 + table]` stays inside the extent, which followed its case labels: not a tail)
    tails = [q for q in ext if c.insn(q).mnem == "jmp" and c.insn(q).ops.startswith("0x")
             and int(c.insn(q).ops, 16) not in ext]
    return bool(rets) and all(r.mnem == "ret" and not r.ops for r in rets) and not tails


# ---- what may change a stack slot --------------------------------------------------------------------------------
# The question arg_def and _same_arg ask of every instruction on a path: can it change a byte of [esp + lo, + n), or
# move esp so that the same operand names another slot? It is answered from a WHITELIST: an instruction is cleared
# only when its mnemonic is one listed here AND what it writes is known not to be the slot. Everything else -- an
# opcode this table does not hold, a store through a register that may point into the frame, a string store -- counts
# as a write. capstone's own operand-access flags are an extra signal only (a store it marks is a store): in 5.0.7
# they call `movq [m], xmm`, `cmpxchg [m], r`, `fstp [m]`, `fnstcw [m]`, `stmxcsr [m]`, `rol byte [m], 1` READS and
# report 4 bytes for fxsave's 512, so nothing is cleared on their word.

#: Mnemonics that write no memory through an explicit operand (compares, loads, x87 loads and arithmetic, jumps).
_NO_STORE = frozenset("""
    cmp test bt lea nop jmp div idiv mul lodsb lodsw lodsd scasb scasw scasd cmpsb cmpsw
    cdq cwde cbw cwd sahf lahf cld std clc stc cmc pause emms lfence mfence sfence
    ucomiss ucomisd comiss comisd ldmxcsr fldcw
    fld fild fadd fsub fsubr fmul fdiv fdivr fiadd fisub fisubr fimul fidiv fidivr fcom fcomp ficom ficomp
    fucom fucomp fucompp fcompp fucomi fucompi fucomip fcomi fcompi fcomip fxch faddp fsubp fsubrp fmulp fdivp fdivrp
    fchs fabs fsqrt fld1 fldz fldpi fldl2e fldl2t fldlg2 fldln2 frndint fsin fcos fsincos fptan fpatan fyl2x fyl2xp1
    fprem fprem1 fscale fxtract f2xm1 ftst fxam fnclex fwait ffree
""".split())
#: Mnemonics whose only memory store is their FIRST operand, as wide as that operand is spelled (`dword ptr`): no
#: memory is written when it is a register. (bts / btr / btc are left out on purpose: with a register bit offset
#: they reach memory far from the operand. xchg is handled apart: either operand is written.)
_STORE_OP0 = frozenset("""
    mov movzx movsx movbe add adc sub sbb and or xor not neg inc dec shl sal shr sar rol ror rcl rcr shld shrd imul
    bswap bsf bsr popcnt lzcnt tzcnt xadd cmpxchg xchg
    movss movaps movups movapd movupd movdqa movdqu movq movd movlps movhps movlpd movhpd movlhps movhlps
    movmskps movmskpd pmovmskb
    fst fstp fist fistp fisttp fnstcw fnstsw stmxcsr
""".split())
_STORE_OP0_RE = re.compile(
    r"set[a-z]+|cmov[a-z]+|cvt[a-z0-9]+|"
    r"(?:add|sub|mul|div|sqrt|min|max|rcp|rsqrt|and|andn|or|xor|unpckl|unpckh|shuf|cmp[a-z]*)(?:ss|sd|ps|pd)")
#: Packed-integer operations (pxor, paddd, pshufd, punpck.., psll.. ...): cleared only with an mm / xmm register first.
_PACKED_RE = re.compile(r"p(?:xor|or|and|andn|add|sub|mul|madd|cmp|shuf|unpck|ack|sll|srl|sra|max|min|avg|sad|ins|ext)[a-z]*")
_ESP_MOVERS = frozenset("push pop pushal popal pushaw popaw pushfd popfd pushf popf leave enter ret retf iretd "
                        "int int3 into syscall sysenter".split())
_STRING_STORES = frozenset("stosb stosw stosd movsb movsw insb insw insd".split())
_PTR_WIDTH = {"byte": 1, "word": 2, "dword": 4, "fword": 6, "qword": 8, "xword": 10, "tbyte": 10, "xmmword": 16,
              "ymmword": 32, "zmmword": 64}


def _stack_fx(c, z: TI.Insn):
    """What z may do to the stack, apart from where its operands point: None (nothing: it writes no memory and
    leaves esp alone), a (kind, why) pair when it counts as a write of everything -- "esp": it moves esp, "unknown":
    not an instruction this table clears -- or the list of memory operands it may store to, each (base, index, disp,
    width), width None when the store's extent is not known from the operand."""
    cache = c.__dict__.setdefault("_stack_fx_cache", {})
    if z.addr in cache:
        return cache[z.addr]
    cache[z.addr] = fx = _stack_fx_of(c, z)
    return fx


def _stack_fx_of(c, z: TI.Insn):
    import capstone
    from capstone import x86_const as X
    text = f"{z.mnem} {z.ops}".strip()
    if z.mnem == "nop" or TI._PAD.match(text):
        return None
    words = z.mnem.split()
    core = words[-1]
    if core == "call":
        return "esp", "a call"
    im = c.im
    if im._md_detail is None:
        im._md_detail = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
        im._md_detail.detail = True
    d = next(im._md_detail.disasm(im.img[z.addr:z.addr + z.size], z.addr, 1), None)
    if d is None or d.size != z.size:
        return "unknown", "bytes capstone does not decode"
    ops = list(d.operands)
    wr = {d.reg_name(r) for r in d.regs_access()[1]}
    if core in _ESP_MOVERS or wr & {"esp", "sp", "spl"}:
        return "esp", "it moves esp"
    is_reg = [o.type == X.X86_OP_REG for o in ops]
    vec = bool(ops) and is_reg[0] and re.fullmatch(r"x?mm\d+", d.reg_name(ops[0].reg) or "") is not None
    has_vec = any(r and re.fullmatch(r"x?mm\d+", d.reg_name(o.reg) or "") for o, r in zip(ops, is_reg))
    if core in _STRING_STORES or (core == "movsd" and not has_vec) or len(words) > 1 and words[0].startswith("rep"):
        return "unknown", "a string store (through edi, as long as ecx says)"
    if core in _NO_STORE or (core == "cmpsd" and not has_vec) or (core.startswith("j") and core != "jmp") \
            or core.startswith(("loop", "fcmov")):
        store0 = False
    elif core in _STORE_OP0 or core in ("movsd", "cmpsd") or _STORE_OP0_RE.fullmatch(core) \
            or (_PACKED_RE.fullmatch(core) and vec):
        store0 = True
    else:
        return "unknown", f"`{core}` is not an instruction this proof clears"
    widths = [_PTR_WIDTH.get(w) for w in re.findall(r"\b(\w+) ptr ", z.ops)]
    mems = [i for i, o in enumerate(ops) if o.type == X.X86_OP_MEM]
    if len(widths) != len(mems):
        widths = [None] * len(mems)
    out = []
    for i, w in zip(mems, widths):
        o = ops[i]
        if not ((store0 and (i == 0 or core == "xchg")) or o.access & capstone.CS_AC_WRITE):
            continue
        m = o.mem
        out.append((d.reg_name(m.base) if m.base else "", d.reg_name(m.index) if m.index else "", m.disp, w))
    return out or None


def _ebp_frame(c, fn: int):
    """(fn's instructions, P) when fn keeps the frame GCC sets up -- `mov ebp, esp`, pushes, one `sub esp, N` in its
    entry block (P = 4 * pushes + N) -- so that esp == ebp - P at every call in its body: after the entry block only
    a return run (`lea esp, [..]` / `pop` / `leave` / `add esp` straight into `ret`) writes ebp or esp, apart from
    calls and the `sub esp, n` that re-balances a callee-clean one (_rebalance_ok), which nothing jumps onto; and a
    direct call into thinker.dll with no such `sub` after it returns with esp unchanged (_keeps_esp). None when
    any of that is not so.

    LIMIT: a call through a pointer (the engine's functions) with no `sub esp` after it is taken to leave esp alone,
    as cdecl does; its callee is not in this image to be read.

    DORMANT on the pinned builds (measured 2026-12-20 over 5.5, 5.6, 5.6.1 and 5.6.2): the recipes ask this of three
    or four functions per build and it proves no frame in any of them, so every ebp store they meet is an "alias"
    write and no pinned value rests on this function. It is kept for a build whose frames do prove; the hand-assembled
    cases in test_thinker_resolve.py are what holds it meanwhile.

    RELIANCE, to read before this path wakes up: _takes_frame_address knows a frame address formed from ESP only.
    One formed through the frame pointer (`lea r, [ebp - d]`, `mov r, ebp`) it does not see. _same_arg's way 2 is
    safe in an ebp-frame function for ONE reason: `mov ebp, esp` reads esp as a register operand, so
    _takes_frame_address flags the frame's own setup and way 2 rejects every such function, whatever it does with
    ebp afterwards. Exempting `mov ebp, esp` (to let way 2 prove something there) is only sound once
    _takes_frame_address also knows ebp-formed addresses: test_way_2_stands_on_mov_ebp_esp_being_a_frame_address
    fails on the first without the second."""
    cache = c.__dict__.setdefault("_ebp_frames", {})
    if fn in cache:
        return cache[fn]
    cache[fn] = None
    try:
        ext = c.extent(fn)
        body = c.body(fn)
    except Fail:
        return None
    pro: set[int] = set()
    depth = None
    for x in c.im.walk(fn, 16):
        if x.addr not in ext or (x.addr != fn and (c.im.jumps.get(x.addr) or x.addr in c.im.case_labels)):
            return None
        pro.add(x.addr)
        if depth is None:
            if x.mnem.startswith("j") or x.mnem in ("call", "ret"):
                return None
            if (x.mnem, x.ops) == ("mov", "ebp, esp"):
                depth = 0
            continue
        m = re.fullmatch(r"esp, (0x[0-9a-f]+|\d+)", x.ops) if x.mnem == "sub" else None
        if m:
            depth += int(m.group(1), 0)
            break
        if not (x.mnem == "push" and re.fullmatch(r"e[a-z]{2}", x.ops)):
            pro.discard(x.addr)
            break
        depth += 4
    else:
        return None
    if depth is None:
        return None

    def return_run(x) -> bool:
        for y in c.im.walk(x.addr, 12):
            if y.mnem == "ret":
                return True
            if not (y.mnem in ("pop", "leave") or (y.mnem in ("lea", "add") and y.ops.startswith("esp,"))
                    or (y.mnem, y.ops) == ("mov", "esp, ebp")):
                return False
        return False

    for i, x in enumerate(body):
        if x.addr in pro:
            continue
        if x.mnem == "call":
            nx = c.im.insn_at(x.addr + x.size)
            if nx is not None and nx.mnem == "sub" and nx.ops.startswith("esp,"):
                if not _rebalance_ok(c, x, nx) or c.im.preds(nx.addr) != [x.addr]:
                    return None
            elif c.im.img[x.addr] == 0xE8 and x.size == 5 and c.im.in_text(c.im.call_target(x.addr)) \
                    and not _keeps_esp(c, x):
                return None
            continue
        fx = _stack_fx(c, x)
        moves = isinstance(fx, tuple) and fx[0] == "esp"
        if not moves and "ebp" not in c.im.regs_written(x):
            continue
        if x.mnem == "sub" and x.ops.startswith("esp,") and i and body[i - 1].mnem == "call" \
                and body[i - 1].addr + body[i - 1].size == x.addr:
            continue                                   # the re-balance checked with its call above
        if not return_run(x):
            return None
    cache[fn] = (ext, depth)
    return cache[fn]


def _stack_write(c, z: TI.Insn, lo: int, n: int = 4, home: int | None = None):
    """None when z provably changes no byte of [esp + lo, esp + lo + n) and leaves esp alone; else (kind, why):
      "esp"     it moves esp (a call, push / pop, any arithmetic on esp, leave ...)
      "slot"    a store to an esp or frame-pointer operand that overlaps the slot, in any width, by any opcode
      "alias"   a store through a register that may hold the slot's address (anything but esp without an index and,
                in a function whose frame _ebp_frame proves, ebp without one)
      "unknown" an instruction the whitelist above does not clear (string stores, fxsave and its kind, bts ...)
    `home` is the address whose esp the slot is counted from (the call): it names the function whose frame an ebp
    operand is measured in. A store to an absolute address is a global, never the stack."""
    fx = _stack_fx(c, z)
    if fx is None or isinstance(fx, tuple):
        return fx
    for base, index, disp, width in fx:
        if not base and not index:
            continue
        if index or base not in ("esp", "ebp"):
            return "alias", f"a store through {base or index}, which may point at the slot"
        if base == "ebp":
            fr = _ebp_frame(c, c.im.func_of(home)[0]) if home is not None else None
            if fr is None or home not in fr[0] or z.addr not in fr[0]:
                return "alias", "a store through ebp in a function whose frame is not proven"
            disp += fr[1]                              # ebp == esp + P
        if disp < lo + n and (width is None or lo < disp + width):
            return "slot", f"a store to [esp {'-' if disp < 0 else '+'} 0x{abs(disp):X}], {width or 'unknown'} byte(s) wide"
    return None


def _takes_frame_address(c, z: TI.Insn, lo: int) -> bool:
    """Does z put an address of the frame at or below [esp + lo + 4) -- or esp itself -- where a later store or a
    callee could use it: `lea r, [esp + d]` (any d with an index register), esp read as a register operand (`mov r,
    esp`, `push esp`, `xchg`, `add r, esp` ...), pushal / enter.

    ESP-formed addresses only. An address taken through the frame pointer (`lea r, [ebp - d]`, `mov r, ebp`) is NOT
    recognised here; that gap is closed by `mov ebp, esp` itself being one of the flagged forms (esp as a register
    operand), which makes every ebp-frame function a "takes its frame address" function. See _ebp_frame, RELIANCE."""
    if z.mnem in ("pushal", "pushaw", "enter"):
        return True
    parts = z.ops.split(", ") if z.ops else []
    if z.mnem == "lea" and parts[0] != "esp" and "esp" in parts[-1]:
        q = re.fullmatch(r"\[esp(?: \+ (0x[0-9a-f]+|\d+))?\]", parts[-1])
        return not q or int(q.group(1) or "0", 0) < lo + 4
    return "esp" in parts[1:] or (z.mnem in ("push", "xchg", "xadd", "cmpxchg") and "esp" in parts)


def _same_arg(c, fn: int, a: int, b: int, k: int) -> bool:
    """The calls at a and b (both in fn; every path into b comes through a) pass the same value as stack argument
    k. Each call's argument is first traced to its one store (arg_def: after that store nothing on any path to the
    call can change the slot or move esp). Then the two stored values are proven equal in one of two ways, each on
    every control-flow path:

    1. ONE defining instruction reaches both argument stores through the SAME register, and it does not run again
       between the store for a and the store for b (so both stores read the same execution of it).
    2. Both stores load ONE esp frame slot that nothing can have changed between the two loads: fn's body stores the
       slot exactly once, and from the first load to the store for b -- and from the second load to it -- no
       instruction may write the slot (_stack_write: a store of any width by any opcode, a store through a register
       that may point there, an instruction the proof does not know), moves esp (the same `[esp + d]` would name
       another slot), or is a call not proven to return with esp unchanged; and fn never takes the address of its
       frame at or below the slot (_takes_frame_address), so no callee can reach it either.

    LIMIT: a store through a pointer that came from outside fn (a caller that kept the address of ITS frame cannot
    hold this one's locals; a global holding a stack address would) is not seen in a callee. Nothing rests on this
    proof alone: the caller also requires the exact census of zoc_move / zoc_sea calls and the gate's shape.

    Two notes on the clauses below, from the mutation rounds (2026-12-20):
      * Way 2's last clause (second load -> second store) is NOT implied by the one before it (first call -> second
        store). The second call's load may come BEFORE the first call's -- GCC keeps an incoming-argument slot's old
        value in a register and reuses the slot -- and then the slot's one store lies between the two loads on a path
        the other three clauses never walk (load for b, store, load for a): without this clause the old and the new
        value are called equal (test_the_second_load_must_also_reach_its_store_unchanged).
      * Way 1's `sa -> a` clause cannot be told from its removal by any test, because it follows from what arg_def
        and arg_value_def proved: if d ran again after sa on a path to a, sa would lie on every path from the entry
        to d (arg_def: every path into a passes sa last), so the first arrival at sa would have no d behind it,
        which arg_value_def (d reaches sa on every path) has already excluded."""
    try:
        sa, sb = c.arg_def(a, k), c.arg_def(b, k)
        x, y = c.arg_value_def(a, k), c.arg_value_def(b, k)
    except Fail:
        return False
    if x.addr == y.addr:
        d = x.addr
        return sa.ops.split(", ", 1)[1] == sb.ops.split(", ", 1)[1] and d not in (sa.addr, sb.addr) \
            and _only_through(c, sa.addr, a, lambda z: z.addr == d) \
            and _only_through(c, a, sb.addr, lambda z: z.addr == d)
    sx, sy = x.ops.split(", ", 1)[-1], y.ops.split(", ", 1)[-1]
    m = re.fullmatch(r"dword ptr \[esp \+ (0x[0-9a-f]+|\d+)\]", sx)
    if not (x.mnem == y.mnem == "mov" and sx == sy and m):
        return False
    lo = int(m.group(1), 0)

    def bad(z) -> bool:
        if z.mnem == "call":
            return z.addr != a and not _keeps_esp(c, z)
        return _stack_write(c, z, lo, 4, a) is not None

    body = c.body(fn)
    if len([z for z in body if z.mnem != "call" and (_stack_write(c, z, lo, 4, a) or ("",))[0] == "slot"]) != 1:
        return False
    if any(_takes_frame_address(c, z, lo) for z in body):
        return False
    return _keeps_esp(c, c.insn(a)) and _only_through(c, x.addr, sa.addr, bad) and _only_through(c, sa.addr, a, bad) \
        and _only_through(c, a, sb.addr, bad) and _only_through(c, y.addr, sb.addr, bad)


def _zoc_move_gate(c, fn: int, call: int):
    """How control reaches a zoc_sea call inside a zoc_move body (path.cpp: `MAP* sq = mapsq(x, y); if (sq &&
    !sq->is_base()) return zoc_sea(x, y, faction_id);`): the block holding the call is entered only by conditional
    jumps, each right after a `test byte ptr [reg + k], imm` of what ONE earlier call returned on every path
    (mapsq), and the zoc_sea call passes on that call's own x and y. Returns (mapsq, the sorted (jump, k, imm)
    tests), or None when the call is not reached that way."""
    b = c.block_start(call)
    ps = _live_preds(c, b)
    if not ps:
        return None
    tests, tiles = [], set()
    for p in ps:
        j = c.insn(p)
        if not (j.mnem.startswith("j") and j.mnem != "jmp" and j.ops.startswith("0x")) or c.im.jumps.get(p):
            return None
        t = c.im.back(p, 1)[0]
        m = re.fullmatch(r"byte ptr \[(e[a-z]{2}) \+ (0x[0-9a-f]+|\d+)\], (0x[0-9a-f]+|\d+)", t.ops) \
            if t.mnem == "test" else None
        if not m:
            return None
        defs, why = c.im.reaching_def(t.addr, m.group(1))
        if why or len(defs) != 1:
            return None
        tiles.add(next(iter(defs)))
        # a jump TO the block is taken as written; falling into it means the jump's condition was false
        tests.append((j.mnem if int(j.ops, 16) == b else "not " + j.mnem, int(m.group(2), 0), int(m.group(3), 0)))
    if len(tiles) != 1:
        return None
    tile = tiles.pop()
    if c.im.img[tile] != 0xE8 or c.insn(tile).size != 5:
        return None
    if not (_same_arg(c, fn, tile, call, 0) and _same_arg(c, fn, tile, call, 1)):
        return None
    return c.im.call_target(tile), tuple(sorted(tests))


def _zoc_move_copies(c, zm: int, sea: int) -> list[int]:
    """The E8 calls of zoc_sea that are zoc_move bodies the compiler inlined into Thinker's own Path_move. 5.6.2's
    path.cpp calls zoc_move(x1, y1, ..) and zoc_move(nx, ny, ..) there, in zoc_move's own translation unit, and GCC
    inlined both: the source spells neither as a call of zoc_sea, yet each is one in the binary (and each still
    enters zoc_sea at its entry, which is what uimod detours; an entry detour of zoc_MOVE would not see them). []
    on a build without a Path_move of its own. Nothing is assumed about a build that has one: the source's own
    count for Path_move, the binary's count in the installed function, the whole program's zoc_move census and the
    shape of every copy must all agree."""
    pm = c.port("Path_move")
    if pm is None:
        return []
    mv, se = ("zoc_move", "mod_zoc_move"), ("zoc_sea", "mod_zoc_sea")
    src_mv = max(c.source_calls_in("Path_move", n) for n in mv)
    src_se = max(c.source_calls_in("Path_move", n) for n in se)
    e8_mv, copies = c.calls_in(pm, zm), c.calls_in(pm, sea)
    c.check(src_se == 0 and src_mv == len(e8_mv) + len(copies),
            f"the release source's Path_move calls zoc_move {src_mv} time(s) and zoc_sea never; the installed "
            f"function holds {len(e8_mv)} E8 call(s) of zoc_move and {len(copies)} of zoc_sea: {len(copies)} zoc_move "
            "bodies inlined there", f"source zoc_move {src_mv}, zoc_sea {src_se}; binary zoc_move {len(e8_mv)}, "
            f"zoc_sea {len(copies)}")
    n_src, n_bin = max(c.source_calls(n) for n in mv), len(c.im.callers(zm))
    c.check(n_src == n_bin + len(copies), f"zoc_move's own census: {n_src} call(s) in the release source outside "
            f"asserts, {n_bin} E8 call(s) in the binary plus those {len(copies)} inlined bodies (no other copy). "
            "This count is what backs the same-x/y proof of each copy, which does not see a write to a frame slot "
            "through a pointer formed outside Path_move",
            f"source {n_src}, binary {n_bin} + {len(copies)}")
    own = c.calls_in(zm, sea)
    ref = _zoc_move_gate(c, zm, own[0]) if len(own) == 1 else None
    got = [_zoc_move_gate(c, pm, s) for s in copies]
    c.check(ref is not None and all(g == ref for g in got),
            "each inlined body has zoc_move's own shape: the zoc_sea call is entered only through the non-base tests "
            "of the tile one mapsq call returned, and passes on that call's x and y (one defining instruction, or two "
            "loads of one frame slot with no write, esp change or unproven call between them)" +
            (" (" + ", ".join(f"{j} after test byte [tile+0x{k:X}], 0x{v:X}" for j, k, v in ref[1]) + ")" if ref else ""),
            f"zoc_move {ref}; Path_move {dict(zip([_hx(s) for s in copies], got))}")
    return copies


@recipe("aivis.kModZocSea", "aivis")
def _(c):
    zm = c.need("aivis.kModZocMove")
    fn = c.got["_zoc_sea_from_move"]
    c.anchor("the NearbyTiles+has_pact scanner zoc_move calls")
    e = c.eng_cells(fn)
    c.check(VA_VEHS in e and VA_MULTIPLAYER in e, "it walks Vehs and reads MultiplayerActive (path.cpp zoc_sea: the "
            "stack's visibility test)")
    copies = _zoc_move_copies(c, zm, fn)
    c.entry_cover(fn, ("zoc_sea", "mod_zoc_sea"), inlined=(
        len(copies), "zoc_move bodies inlined into Thinker's own Path_move, each an E8 call of zoc_sea's entry (at "
        + ", ".join("+" + _hx(s) for s in copies) + ")"))
    c.arity(fn, 3, ("zoc_sea", "mod_zoc_sea"))
    return fn


@recipe("aivis.kModZocVeh", "aivis")
def _(c):
    ov, am = c.need("fn.order_veh"), c.need("fn.mod_alien_move")
    fam = _zoc_family(c)
    # 5.6.2 on: Thinker's own Path_sensors calls zoc_veh too (path.cpp). The caller set stays EXACT on every build:
    # order_veh and mod_alien_move, plus Path_sensors where (and only where) this build installs one.
    ps = c.port("Path_sensors")
    who = "order_veh and mod_alien_move" if ps is None else "order_veh, mod_alien_move and Thinker's own Path_sensors"
    xs = [u for u, callers in fam.items() if callers == {ov, am} | ({ps} if ps is not None else set())]
    fn = c.one(xs, f"a NearbyTiles+has_pact scanner called from exactly {who}")
    c.anchor(f"the NearbyTiles+has_pact scanner whose only callers are {who} (zoc_veh)")
    if ps is not None:
        n_src = max(c.source_calls_in("Path_sensors", n) for n in ("zoc_veh", "mod_zoc_veh"))
        n_bin = len(c.calls_in(ps, fn))
        c.check(n_src == n_bin > 0, f"the release source's Path_sensors calls zoc_veh {n_src} time(s), and the "
                f"installed function holds {n_bin} E8 call(s) of it", f"source {n_src}, binary {n_bin}")
    e = c.eng_cells(fn)
    c.check(VA_VEHS not in e, "it never walks Vehs (zoc_veh reads the tile's veh_who only)")
    c.entry_cover(fn, ("zoc_veh", "mod_zoc_veh"))
    c.arity(fn, 3, ("zoc_veh", "mod_zoc_veh"))
    return fn


@recipe("aivis.kModZocAny", "aivis")
def _(c):
    ov, am = c.need("fn.order_veh"), c.need("fn.mod_alien_move")
    zv, zs = c.need("aivis.kModZocVeh"), c.need("aivis.kModZocSea")
    fam = _zoc_family(c)
    xs = [u for u, callers in fam.items() if u not in (zv, zs) and {ov, am} <= callers]
    fn = c.one(xs, "another NearbyTiles+has_pact scanner called from order_veh AND mod_alien_move")
    c.anchor("the other NearbyTiles+has_pact scanner order_veh and mod_alien_move call (zoc_any)")
    me = c.need("fn.mod_enemy_move")
    c.check(len(set(c.caller_fns(fn)) - {ov, am}) >= 2, "it has callers beyond those two (TileSearch, the enemy-move "
            "skip test: path.cpp / veh_turn.cpp)")
    c.entry_cover(fn, ("zoc_any", "mod_zoc_any"))
    c.arity(fn, 3, ("zoc_any", "mod_zoc_any"))
    return fn


# ---- zone of control: order_veh's reveal after a refused move (group aivis.zocreveal, uimod's from 5.6.1 on) ----------
# veh_action.cpp order_veh, after `zoc_move(veh..) && zoc_move(tgt..)` refuses a land move: for each of the target's
# eight neighbours, `cur_id = stack_fix(veh_at(px, py))`, then a foreign, non-pact stack whose top unit the mover has
# not seen (`!Vehs[cur_id].is_visible(veh_fc_id)`, the byte at VEH+0x27) is revealed with spot_loc(px, py, veh_fc_id).
# uimod re-points that ONE call (aivis.cpp ZocRevealSkips: a stack of units all exempt for the mover stays unrevealed).
@recipe("aivis.kSpotLoc", "aivis.zocreveal")
def _(c):
    fn = c.installed(0x5B5AD0)
    c.arity(fn, 3, ("spot_loc",))
    return fn


@recipe("aivis.kSiteZocReveal", "aivis.zocreveal")
def _(c):
    ov, sl = c.need("fn.order_veh"), c.need("aivis.kSpotLoc")
    c.need("aivis.kSiteZocMoveGate")
    body = c.body(ov)
    idx = {x.addr: i for i, x in enumerate(body)}

    def before(s, n):
        return body[max(0, idx[s] - n): idx[s]]

    sites = c.calls_in(ov, sl)
    xs = [s for s in sites if any(re.search(r"\[e[a-z]{2} \+ 0x27\]", x.ops) for x in before(s, 12))]
    s = c.one(xs, "the spot_loc call in order_veh preceded (12 instructions) by a read of a unit's sight byte VEH+0x27")
    c.anchor("order_veh: the one spot_loc call whose loop first tests the unit's sight byte (VEH+0x27) -- the reveal "
             "after a zone-of-control refusal (the other spot_loc call, after veh_scoot, tests nothing)")
    near = before(s, 40)
    c.check(any(x.mnem == "imul" and x.ops.endswith(", 0x34") for x in near) and
            any(re.search(r"\+ 0x18\], 1$", x.ops) for x in near),
            "the same loop indexes Vehs by a call's result (imul .., 0x34: stack_fix(veh_at(..))) and tests "
            "Factions[f].diplo_status[owner] & DIPLO_PACT (+0x18, 1)",
            str([c.text(x.addr) for x in near[-14:]]))
    return s


# ---- order_veh's reveal after a failed partial-move roll (group aivis.rollreveal, uimod's from 5.6.1 on) ------------
# veh_action.cpp order_veh: a human land unit loses the move roll (random(cost) >= moves left), veh_scoot plays the
# lurch back, stack_put puts it down, and `for i < 8: px = wrap(tgt_x + BaseOffsetX[i]), py = tgt_y + BaseOffsetY[i];
# if (on_map(px, py)) spot_loc(px, py, veh_fc_id)` reveals every stack around the target. uimod re-points that ONE call
# (aivis.cpp RollRevealSkips: a stack of only unseen hidden-kind units, outside a base, stays unrevealed).
@recipe("aivis.kSiteRollReveal", "aivis.rollreveal")
def _(c):
    ov, sl, zr = c.need("fn.order_veh"), c.need("aivis.kSpotLoc"), c.need("aivis.kSiteZocReveal")
    body = c.body(ov)
    idx = {x.addr: i for i, x in enumerate(body)}
    sites = [s for s in c.calls_in(ov, sl) if s != zr]
    s = c.one(sites, "order_veh's spot_loc call other than the zone-of-control reveal")
    c.anchor("order_veh: its other spot_loc call -- the reveal around the target after a failed partial-move roll")
    near = body[max(0, idx[s] - 30): idx[s] + 4]
    c.check(not any(re.search(r"\[e[a-z]{2} \+ 0x27\]", x.ops) for x in near),
            "its loop tests no unit's sight byte (VEH+0x27): it reveals every stack around the target",
            str([c.text(x.addr) for x in near]))
    c.check(any(x.mnem == "cmp" and re.fullmatch(r"e[a-z]{2}, 8", x.ops) for x in near) and
            sum(1 for x in near if re.search(r"\[e[a-z]{2}\*4 \+ 0x[0-9a-f]+\]", x.ops)) >= 2,
            "the loop runs over the 8 directions and reads two offset tables (BaseOffsetX/Y[i])",
            str([c.text(x.addr) for x in near]))
    return s


# ---- the route-finder: Thinker's own Path_find / Path_move / Path_zoc_path (group aivis.route, uimod's from 5.6.2 on) -
# path.cpp 5.6.2 replaces the engine's Path::find / Path::move at every engine caller (INSTALLS 0x467695 / PORTS), and
# Path::zoc_path with them (its only engine callers sit in the engine's Path_find). uimod carries its three route rules
# into Thinker's code (thinkeraivis.cpp InstallThinkerRoute): an entry detour on Path_zoc_path, and three stubs at the
# inline occupancy tests -- `veh_who()` twice in Path_find (the search loop and the final direction pick) and
# `anything_at()` once in Path_move's fallback -- each `items & bit, owner nibble, own faction, pact` with no visibility
# test. Each stub replaces the unit-bit test with the branch it takes when the bit is clear (Path_find) or the load and
# store of the tile's items in front of it (Path_move), and sends a tile whose stack is hidden from the pathing faction to
# Thinker's own "no unit" target. What a stub assumes at entry is measured here: the tile register (the replayed
# instruction), the faction (Path_find: its sixth stack argument through the argument pointer its realigned frame keeps
# in an ebp slot; Path_move: veh.faction_id in an esp slot, with esp never moved in the body), the items slot Path_move
# re-reads, that nothing branches into the replaced bytes, and that the "no unit" target is also where Thinker sends an
# owner nibble of 8 or more (a second way in, so that block reads no register the stub could leave changed).
ROUTE = "aivis.route"


@recipe("fn.Path_find", ROUTE)
def _(c):
    return c.installed(0x467695)


def _thiscall_calls(c, name: str) -> int:
    """source_calls for a `__thiscall` function: its prototype and definition (`int __thiscall name(`, which
    source_calls' definition pattern does not know) are not calls."""
    decls = sum(len(re.findall(rf"\b__thiscall\s+{re.escape(name)}\s*\(", e["text"])) for _s, e in c.source_files())
    return c.source_calls(name) - decls


def _route_census(c, fn: int, name: str) -> None:
    """No inlined copy of a route function bypasses the stubs inside it: the release source's calls of it are the
    binary's E8 calls of its entry (the engine's callers reach it through patch_setup's writes, which are data)."""
    n_src = _thiscall_calls(c, name)
    n_bin = len(c.im.callers(fn))
    c.check(n_src == n_bin and n_bin > 0, f"a census of {name}: {n_src} call(s) in the release source outside asserts, "
            f"{n_bin} E8 call(s) of its entry in the binary (an inlined copy would carry the occupancy test without the "
            "stub)", f"source {n_src}, binary {n_bin}")
    tw = c.twins(fn)
    c.check(not tw, f"no other function is a byte-for-byte twin of {name}", str([_hx(t) for t in tw]))


@recipe("aivis.kThinkerPathFind", ROUTE)
def _(c):
    fn = c.need("fn.Path_find")
    c.anchor("= fn.Path_find (its two occupancy tests are stubbed; uimod checks the engine's call at 0x467695 lands here)")
    _route_census(c, fn, "Path_find")
    return fn


@recipe("aivis.kThinkerPathMove", ROUTE)
def _(c):
    fn = c.port("Path_move")
    if fn is None:
        raise Fail("this build installs no Path_move of its own at the engine's call sites")
    c.anchor("Thinker's own Path_move: what patch_setup writes at the engine's Path::move call sites (its fallback's "
             "occupancy test is stubbed; uimod checks the engine's call at 0x517B6D lands here)")
    c.check(c.need("fn.Path_find") in c.callees(fn), "a second route: it calls the Path_find Thinker installs at engine "
            "0x467695, as the release source's Path_move does")
    _route_census(c, fn, "Path_move")
    return fn


UNIT_BIT = 2                 # MAP.items & BIT_VEH_IN_TILE (tile + 8, bit 1)
_LOW8 = {"eax": "al", "ebx": "bl", "ecx": "cl", "edx": "dl"}


def _reg_parts(r: str) -> tuple[str, str, str | None, str | None]:
    """A 32-bit register's names: (itself, its low word, its low byte, its byte 1); esi, edi and ebp have no byte."""
    low = _LOW8.get(r)
    return r, r[1:], low, (low[0] + "h" if low else None)


@functools.lru_cache(maxsize=1 << 15)
def _decoded(addr: int, code: bytes) -> tuple[tuple[tuple, ...], frozenset[str], frozenset[str], int | None]:
    """One instruction with capstone's detail, kept by its address and bytes (so every image that holds it shares it):
      * its operands: ("reg", the 32-bit register, the register as named, read?) | ("mem", base, index, scale,
        displacement, bytes accessed (0 for `lea`), written?) | ("imm", the value, signed);
      * the registers it reads, as named, whether or not an operand names them; the 32-bit registers it writes;
      * the address of its 4-byte displacement, or None."""
    import capstone
    X = capstone.x86
    if not _DETAIL:
        _DETAIL.append(capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32))
        _DETAIL[0].detail = True
    d = next(_DETAIL[0].disasm(code, addr, 1))
    name = lambda r: d.reg_name(r) if r else ""                                         # noqa: E731
    ops: list[tuple] = []
    for o in d.operands:
        if o.type == X.X86_OP_REG:
            ops.append(("reg", TI._REG32.get(name(o.reg), name(o.reg)), name(o.reg), bool(o.access & capstone.CS_AC_READ)))
        elif o.type == X.X86_OP_MEM:
            ops.append(("mem", name(o.mem.base), name(o.mem.index), o.mem.scale, o.mem.disp,
                        0 if d.mnemonic == "lea" else o.size, bool(o.access & capstone.CS_AC_WRITE)))
        else:
            ops.append(("imm", o.imm - (1 << 32) if o.imm >= 1 << 31 else o.imm))
    rd, wr = d.regs_access()
    return (tuple(ops), frozenset(name(r) for r in rd), frozenset(TI._REG32[name(r)] for r in wr if name(r) in TI._REG32),
            addr + d.encoding.disp_offset if d.encoding.disp_size == 4 else None)


_DETAIL: list = []                       # the detail disassembler, made on first use


def _decode(c, x):
    return _decoded(x.addr, c.im.img[x.addr:x.addr + x.size])


def _mem_operands(c, x) -> list[tuple[str, str, int, int]]:
    """x's memory operands as (base, index, displacement, bytes accessed); `lea`'s operand has 0 bytes."""
    return [(o[1], o[2], o[4], o[5]) for o in _decode(c, x)[0] if o[0] == "mem"]


def _succs(c, x) -> list[int]:
    if x.mnem in ("ret", "retf", "ud2", "hlt", "int3"):
        return []
    if x.mnem == "jmp" and not x.ops.startswith("0x"):
        return [t for t, js in c.im.case_src.items() if x.addr in js]
    out = [int(x.ops, 16)] if x.mnem.startswith("j") and x.ops.startswith("0x") else []
    return out if x.mnem == "jmp" else out + [x.addr + x.size]


def _follow_items(c, fn: int, load: int, reg: str) -> tuple[list[int], str]:
    """Every use of the value `load` put in `reg` (a dword or byte read at [r + 8]), on every path forward, through
    register copies and frame slots: (the instructions that test its unit bit, what the value otherwise is). Anything
    not known to leave the unit bit alone is a Fail: a compare, arithmetic, a push, a store outside the frame, a call or
    a jump out of the function with the value still in a register.

    The one use that is not a test is as an ADDRESS, and only a pointer may be one: a value that is all four bytes of
    a dword load (`mov r32, dword ptr [..]`, carried on only by whole-register copies and dword frame slots) and that
    is the BASE of a memory access by what the access MEANS, not by how it is encoded. So each of these is a Fail:
      * a byte of the value as an address: a byte is never a pointer, and a byte of items that indexes a table
        (`movzx eax, byte [tile + 8] ; movzx eax, byte [eax + table]`) is an occupancy test by lookup;
      * the value as the index register, scaled or not;
      * the value as the base register of an operand whose displacement is the address of a table (_fixed_table: a
        relocated dword, or a number inside thinker.dll's image or the engine's): `[value + table]` is the table
        indexed by the value, whichever register the encoding calls the base;
      * the value as the base register beside an UNSCALED index register (`[value + r]`): the encoding does not say
        which of the two is the pointer (r may hold a table's address);
      * an address formed from it and kept (`lea`)."""
    hits: set[int] = set()
    pointer = False
    masks: set[int] = set()
    seen: set[tuple[int, str, bool]] = set()
    first = c.insn(load)
    # `wide`: the location still holds all four bytes of a dword load
    wide0 = first.mnem == "mov" and re.fullmatch(r"e[a-z]{2}, dword ptr \[[^\]]*\]", first.ops) is not None
    todo = [(s, reg, wide0) for s in _succs(c, first)]
    ext = c.extent(fn)

    def unknown(x, loc, why: str = ""):
        where = f"[{loc[0]} {'-' if loc[1] < 0 else '+'} {_hx(abs(loc[1]))}]" if isinstance(loc, tuple) else loc
        raise Fail(f"+{_hx(load)}: the value read at [r + 8] is used by +{_hx(x.addr)} {c.text(x.addr)} (as {where}): "
                   + (why + ": " if why else "") + "not a use the unit-bit census knows; a reviewer must read it")

    def masked(x, m: str) -> None:
        v = int(m, 0)
        masks.add(v)
        if v & UNIT_BIT:
            hits.add(x.addr)

    while todo:
        a, loc, wide = todo.pop()
        if (a, loc, wide) in seen:
            continue
        seen.add((a, loc, wide))
        x = c.insn(a)
        if a not in ext:
            unknown(x, loc)
        go = True
        if isinstance(loc, tuple):                        # a frame slot: ("ebp", -0x4c), its displacement decoded
            frame, sd = loc
            over = [(d, n) for b, i, d, n in _mem_operands(c, x) if b == frame and
                    (i or d <= sd < d + max(n, 1))]        # an indexed frame access may be the slot
            if over:
                m = re.fullmatch(r"(?:byte|dword) ptr \[[^\]]*\], (0x[0-9a-f]+|\d+)", x.ops)
                r = re.fullmatch(r"(e[a-z]{2}), (?:dword|byte) ptr \[[^\]]*\]", x.ops)
                if any(b == frame and i for b, i, _d, _n in _mem_operands(c, x)):
                    unknown(x, loc)
                elif x.mnem == "test" and m:
                    masked(x, m.group(1))
                elif x.mnem in ("mov", "movzx") and r:
                    w = wide and x.mnem == "mov" and ", dword ptr [" in x.ops     # a byte of the slot is no pointer
                    todo += [(s, r.group(1), w) for s in _succs(c, x)]
                elif x.mnem == "mov" and x.ops.startswith("dword ptr [") and over[0] == (sd, 4):
                    go = False                              # overwritten
                else:
                    unknown(x, loc)
        else:
            rd, wr = c.im.regs_rw(x)
            if x.mnem == "call":
                if loc in TI.CALLER_SAVED:
                    # the call ends the value, unless it is an argument: a local (regparm) callee that reads it, or ecx
                    # of an engine function (thiscall / fastcall; none Thinker calls takes edx or eax)
                    t = c.im.call_target(x.addr)
                    if (t is not None and c.live_in(t, {loc}, call_reads=False) is not None) or \
                            (t is None and (c.im.cell_of_call(x.addr) is None or loc == "ecx")):
                        unknown(x, loc)
                    go = False
            elif loc in rd or loc in wr:
                _r, word, low, high = _reg_parts(loc)
                names = "|".join(n for n in (loc, word, low) if n)          # (esi / edi / ebp: no byte register)
                m = re.fullmatch(rf"(?:{names}), (0x[0-9a-f]+|\d+)", x.ops)
                ops = _decode(c, x)[0]
                # a store of the value, or of its low byte, to a frame slot: the slot's place from the decoder
                st = None
                if x.mnem == "mov" and len(ops) == 2 and ops[0][0] == "mem" and ops[0][1] in ("esp", "ebp") and \
                        not ops[0][2] and ops[1][0] == "reg" and (ops[0][5], ops[1][2]) in ((4, loc), (1, low)):
                    st = ((ops[0][1], ops[0][4]), ops[0][5] == 4)
                cp = re.fullmatch(rf"(e[a-z]{{2}}), (?:{'|'.join(n for n in (loc, low) if n)})", x.ops)
                mem = _mem_operands(c, x)
                bare = re.sub(r"\[[^\]]*\]", "", x.ops)    # the operands outside any memory reference
                if x.mnem.split()[-1].startswith("cmpxchg"):     # (also `lock cmpxchg`, `xacquire lock ...`)
                    # it reads its destination though the decoder does not say so, and copies it into eax when the
                    # compare fails: the value goes on unseen (the last review, 2026-12-21)
                    unknown(x, loc, "cmpxchg reads its destination and may copy it into eax")
                elif x.mnem == "test" and m:
                    masked(x, m.group(1))
                elif x.mnem == "and" and m:
                    masked(x, m.group(1))
                    go = False                              # the unit bit is gone, or counted here
                elif x.mnem == "test" and high and re.fullmatch(rf"{high}, (0x[0-9a-f]+|\d+)", x.ops):
                    pass                                    # bits 8..15
                elif st:
                    todo += [(s, st[0], wide and st[1]) for s in _succs(c, x)]
                elif x.mnem in ("mov", "movzx") and cp and cp.group(1) != loc:
                    w = wide and x.mnem == "mov" and x.ops.endswith(", " + loc)      # `movzx r, al`: a byte again
                    todo += [(s, cp.group(1), w) for s in _succs(c, x)]
                elif any(loc in (b, i) for b, i, _d, _n in mem) and \
                        not re.search(rf"\b(?:{'|'.join(n for n in (loc, word, low, high) if n)})\b",
                                      bare.split(", ", 1)[-1] if x.mnem in ("mov", "movzx", "movsx") else bare):
                    # an address: `movsx r, word [value + i*2]`. Only a pointer may be one (see above).
                    if not wide:
                        unknown(x, loc, "a byte of the value is used as an address, and a byte is never a pointer (a "
                                        "table indexed by it is a test by lookup)")
                    if any(i == loc for _b, i, _d, _n in mem):
                        unknown(x, loc, "the value is an INDEX register of the address, not its base: no pointer")
                    if any(n == 0 for b, _i, _d, n in mem if b == loc):
                        unknown(x, loc, "the address it forms is kept (lea), not accessed")
                    table = [t for t in (_fixed_table(c, x, d) for b, _i, d, _n in mem if b == loc) if t]
                    if table:
                        unknown(x, loc, f"the address is the value plus {table[0]}: the value is an INDEX into that "
                                        "table, not a pointer (a table indexed by it is a test by lookup)")
                    if any(o[0] == "mem" and o[1] == loc and o[2] and o[3] == 1 for o in _decode(c, x)[0]):
                        unknown(x, loc, "the address is the value plus an UNSCALED register: which of the two is the "
                                        "pointer is not told by the encoding (the other may hold a table's address)")
                    pointer = True
                    go = not c.im.full_write(x, loc)
                elif loc in wr and loc not in rd and c.im.full_write(x, loc):
                    go = False                              # overwritten
                else:
                    unknown(x, loc)
            if x.mnem == "ret" and loc == "eax":
                unknown(x, loc)
        if go:
            todo += [(s, loc, wide) for s in _succs(c, x)]
    if pointer and masks:
        raise Fail(f"+{_hx(load)} {c.text(load)}: the value read at [r + 8] is both tested ({sorted(masks)}) and used "
                   "as an address")
    what = ("a pointer: a dword load whose every use is as the base register of a memory access (a Path table), "
            "never tested") if pointer else \
        "items whose tests mask " + ", ".join(f"0x{v:X}" for v in sorted(masks)) if masks else "never used"
    return sorted(hits), what


def _fixed_table(c, x, disp: int) -> str | None:
    """What a memory operand's displacement names when it is the ADDRESS of something at a fixed place, else None: a
    dword the loader rebases (an address inside thinker.dll), or a number inside thinker.dll's image or inside the
    engine's (which Thinker addresses absolutely, with no relocation). A register added to such a displacement is an
    index into what stands there."""
    v = disp & 0xFFFFFFFF
    if _decode(c, x)[3] in c.im.relocs or c.im.base <= v < c.im.base + c.im.size_of_image:
        return f"an address of thinker.dll's own (+0x{(v - c.im.base) & 0xFFFFFFFF:X})"
    if TI.ENGINE_LO <= v < TI.ENGINE_HI:
        return f"an address of the engine's (0x{v:X})"
    return None


def _not_a_tile(c, x, base: str, index: str) -> str | None:
    """Why the [base + 8] that x reads is no map tile, for the two shapes whose value the census cannot follow: the
    function's own argument block, and a row of an engine table at a fixed address (the map is heap memory: a tile's
    address is always loaded, never `row offset + constant`). None: not shown."""
    if index:
        return None
    d = base
    at = x.addr
    for _ in range(3):
        defs, why = c.im.reaching_def(at, d)
        if why or len(defs) != 1:
            return None
        y = c.insn(next(iter(defs)))
        if y.mnem == "lea" and y.ops == f"{d}, [esp + 8]" and y.addr - 1 in c.im.entries:
            return "the function's own stack arguments (its realigned frame's argument pointer)"
        m = re.fullmatch(rf"{d}, dword ptr \[0x([0-9a-f]+)\]", y.ops)
        if y.mnem == "add" and m:
            cell = int(m.group(1), 16) - c.im.base
            if cell + 0 in range(len(c.im.img)) and c.im.section_of(cell) in (".data", ".rdata") and \
                    TI.ENGINE_LO <= c.im.u32(cell) < TI.ENGINE_HI:
                return f"a row of the engine table at 0x{c.im.u32(cell):X} (a fixed address)"
            return None
        m = re.fullmatch(rf"{d}, (e[a-z]{{2}})", y.ops)
        if not (y.mnem == "mov" and m):
            return None
        d, at = m.group(1), y.addr
    return None


def _engine_arg_regs(c) -> dict[int, set[str]]:
    """Engine address -> the registers the function there takes arguments in, from the release source: a pointer to it
    is defined `Type name = (Type)0x<address>;`, and Type is `typedef R (__convention *Type)(...)`. A convention
    this does not know is taken to use all three."""
    regs = {"__cdecl": set(), "__stdcall": set(), "__thiscall": {"ecx"}, "__fastcall": {"ecx", "edx"}}

    def read() -> dict[int, set[str]]:
        text = "\n".join(e["text"] for _s, e in c.source_files())
        types: dict[str, set[str]] = {}
        for conv, name in re.findall(r"\btypedef\b[^;()]*\(\s*(\w*)\s*\*\s*(\w+)\s*\)\s*\(", text):
            types[name] = types.get(name, set()) | regs.get(conv, set(TI.CALLER_SAVED))
        out: dict[int, set[str]] = {}
        for name, va in re.findall(r"\b(\w+)[ \t]+\w+[ \t]*=[ \t]*\(\1\)[ \t]*0[xX]([0-9A-Fa-f]+)[ \t]*;", text):
            out[int(va, 16)] = out.get(int(va, 16), set()) | types.get(name, set(TI.CALLER_SAVED))
        return out
    return c.source_memo("engine_arg_regs", read)


class _PtrFlow:
    """What the unit-bit census knows of each register and frame slot at each instruction of fn: a value is
    (origins, offset). An ORIGIN is a value the census did not derive (a register as fn was entered, a load, a call's
    result, any arithmetic but the kinds below), named (address, register); the OFFSET is the constant the body has
    added to it since, or None when that is not one constant on every path. A value is carried, with its offset, by

      * `mov r, r` and `cmovcc r, r` (either value: a join);
      * `lea r, [r + d]` with no index, and `add / sub r, d`, `inc / dec r`;
      * the same through a frame slot: a whole dword at a constant place, reached through ebp under an ebp frame and
        through esp otherwise, below every address the body takes or indexes (a slot at or above one is memory like
        any other: what is loaded from it is a new origin). esp slots end when esp is written;
      * `push` and `pop`, without the order of the pushes: a popped value is any value pushed, at no known offset.

    Where two paths meet the origins are united, and the offset stays only if both paths have it. A slot written in
    part, or by arithmetic, holds what it held at no known offset (the compiler re-uses a dead pointer's slot for a
    byte: Path_find +0xA1C63). A callee is taken not to write its caller's slots.

    walk(use) replays the body and yields (instruction, state before it); every use of a value that is NOT one of the
    carriers above is handed to use(x, value, what, moved_only). So what is carried and what is refused are decided in
    one place. `moved_only`: the use loses nothing for a pointer nothing was added to (it is stored, passed or returned
    whole, and is a new origin wherever it comes back)."""

    REGS = ("eax", "ebx", "ecx", "edx", "esi", "edi", "ebp")

    def __init__(self, c, fn: int, ebp_frame: bool):
        self.c, self.ext, self.fr = c, c.extent(fn), "ebp" if ebp_frame else "esp"
        self.regs = [r for r in self.REGS if r != self.fr]
        body = c.body(fn)
        self.taken = min((o[4] for x in body for o in _decode(c, x)[0] if o[0] == "mem" and o[1] == self.fr
                          and (x.mnem == "lea" or o[2]) and not self._pad(x)), default=1 << 31)
        succs = {x.addr: [s for s in _succs(c, x) if s in self.ext] for x in body}
        self.leaders = {fn} | {s for x in body for s in succs[x.addr] if len(succs[x.addr]) > 1 or s != x.addr + x.size}
        self.succs = succs
        self.into: dict[int, dict] = {fn: {r: (frozenset({(-1, r)}), 0) for r in self.regs}}
        dirty = {fn}
        while dirty:                                          # sweeps over the blocks in address order (mostly the
            for a in sorted(self.leaders):                    # order of execution), until nothing changes
                if a not in dirty:
                    continue
                dirty.discard(a)
                for _x, st, nxt in self._block(a, None):
                    pass
                for s in nxt:
                    if s not in self.into:
                        self.into[s] = dict(st)
                        dirty.add(s)
                    elif self._join(self.into[s], st):
                        dirty.add(s)

    @staticmethod
    def _pad(x) -> bool:
        return x.mnem == "nop" or TI._PAD.match(f"{x.mnem} {x.ops}") is not None

    @staticmethod
    def _both(p, q):
        """Either of two values; None (a slot one path has not written) joined with a value: that value's origins."""
        if p is None or q is None:
            return ((p or q)[0], None)
        return (p[0] if q[0] <= p[0] else p[0] | q[0], p[1] if p[1] == q[1] else None)

    def _join(self, a: dict, b: dict) -> bool:
        """b joined into a: whether a changed."""
        changed = False
        for k in a.keys() | b.keys():
            p, q = a.get(k), b.get(k)
            if p is not q and p != q:
                m = self._both(p, q)
                if m != p:
                    a[k], changed = m, True
        return changed

    def _block(self, a: int, use):
        """(instruction, the state before it, the leaders after it) from the leader a on; the state object is one, and
        is the state AFTER the last instruction once the generator ends."""
        st = dict(self.into[a])
        while True:
            x = self.c.insn(a)
            nxt = self.succs[a]
            last = len(nxt) != 1 or nxt[0] in self.leaders
            yield x, st, nxt if last else []
            self._step(x, st, use)
            if last:
                return
            a = nxt[0]

    def walk(self, use=None):
        for a in sorted(self.into):
            for x, st, _n in self._block(a, use):
                yield x, st

    def slot(self, o) -> str | None:
        """The key of the followed frame slot a memory operand is, exactly."""
        return f"[{o[4]:+#x}]" if o[0] == "mem" and o[1] == self.fr and not o[2] and o[5] == 4 and o[4] < self.taken \
            else None

    def _covered(self, o, st: dict) -> list[str]:
        """The slots of st a frame operand may touch."""
        return [k for k in st if k[0] == "[" and (o[2] or o[4] < int(k[1:-1], 16) + 4 and int(k[1:-1], 16) < o[4] + o[5])]

    def _leaving(self, x) -> bool:
        """Whether x is of an epilogue: only pops and moves of esp from it to the return."""
        while x.mnem in ("pop", "leave") or x.mnem in ("add", "mov", "lea") and x.ops.startswith("esp, "):
            x = self.c.insn(x.addr + x.size)
        return x.mnem == "ret"

    def _reads_argument(self, x, r: str) -> bool:
        """Whether what x transfers to (a call, or a jump out of fn) takes register r as an argument: a function of
        thinker.dll, when it reads r, or calls anything, before writing it (a callee that passes r on to one that reads
        it takes it as surely); an engine function called through Thinker's pointer to it,
        when the calling convention the release source declares that pointer with says so; anything else: yes."""
        if x.ops.startswith("0x"):
            return self.c.live_in(int(x.ops, 16), {r}) is not None
        cell = self.c.im.cell_of_call(x.addr)
        return cell is None or r in _engine_arg_regs(self.c).get(self.c.im.u32(cell), TI.CALLER_SAVED)

    def _step(self, x, st: dict, use) -> None:
        if self._pad(x):
            return
        ops, reads, written, _d = _decode(self.c, x)
        asked, use = use is not None, use or (lambda *_a: None)
        fresh = lambda k: (frozenset({(x.addr, k)}), 0)                                  # noqa: E731
        whole = lambda o: o[0] == "reg" and o[1] == o[2] and o[1] in self.regs           # noqa: E731
        m = x.mnem
        a, b = (ops + (("none",), ("none",)))[:2]

        def moved(v, k: int):
            return (v[0], None if v[1] is None else v[1] + k)

        def value(o):                                         # what a whole register or slot operand holds
            return st[o[1]] if whole(o) else st.get(self.slot(o)) or fresh(o[1])

        for o in ops:                                         # an address the placing of the reads cannot follow: any
            if o[0] == "mem" and o[2]:                        # with an index, but `[r + index + 8]`, r unmoved (placed)
                at8 = m != "lea" and o[4] <= 8 < o[4] + o[5]
                for r in (o[1], o[2]):
                    if r in st:
                        use(x, st[r], f"{r} is part of an address with an index", at8)
        out = m.startswith("j") and x.ops.startswith("0x") and int(x.ops, 16) not in self.ext
        if m == "call" or out:
            for r in TI.CALLER_SAVED if asked else ():
                if self._reads_argument(x, r):
                    use(x, st[r], f"what is called reads {r}", True)
            if self.fr == "esp":
                for k in [k for k in st if k[0] == "["]:
                    use(x, st[k], f"the slot [esp{k[1:]} may be an argument of what is called", True)
            if m == "call":
                for r in TI.CALLER_SAVED:
                    if r in st:
                        st[r] = fresh(r)
            return
        if m == "ret":
            use(x, st["eax"], "eax is returned", True)
            return
        if self.fr == "esp" and "esp" in written:             # the esp slots are renamed: not followed past this
            for k in [k for k in st if k[0] == "["]:
                v = st.pop(k)
                if not self._leaving(x):
                    use(x, v, f"the slot [esp{k[1:]} is lost when esp moves", True)
        dst = a[1] if whole(a) else self.slot(a)              # what is written whole, if one is
        src = whole(b) or self.slot(b) is not None
        if m == "mov" and dst and (src or b[0] == "imm" or b[0] == "mem" and b[1] != self.fr):
            st[dst] = value(b) if src else fresh(dst)
        elif m == "mov" and a[0] == "mem" and a[1] != self.fr and whole(b):
            use(x, st[b[1]], f"{b[1]} is stored where the census does not follow it", True)
        elif m.startswith("cmov") and dst and src:
            st[dst] = self._both(st[dst], value(b))
        elif m == "lea" and dst:
            st[dst] = moved(st[b[1]], b[4]) if b[1] in st and not b[2] else fresh(dst)
        elif m in ("add", "sub", "inc", "dec") and dst and (len(ops) == 1 or b[0] == "imm"):
            st[dst] = moved(value(a), {"add": 1, "sub": -1, "inc": 1, "dec": -1}[m] * (b[1] if len(ops) == 2 else 1))
        elif m == "push":
            if dst:
                use(x, value(a), "it is pushed", True)
                st["^"] = self._both(st.get("^"), value(a))
        elif m == "pop" and whole(a):
            st[a[1]] = st.get("^") or fresh(a[1])
        elif m in ("cmp", "test"):
            pass
        elif m in ("xor", "sub", "sbb") and a[0] == "reg" and a[:3] == b[:3]:
            if whole(a):
                st[a[1]] = fresh(a[1])                        # (the old value is not used; `sbb r, r` is the carry)
        else:
            # what x reads: its register operands read (or written in part: the rest is kept), every register the
            # decoder says it reads that is not only a memory operand's base or index (those are placed above), and
            # cmpxchg's destination, which it reads though the decoder does not say so
            addr = {r for o in ops if o[0] == "mem" for r in o[1:3]}
            read = {o[1] for o in ops if o[0] == "reg" and (o[3] or o[1] != o[2] or m.startswith("cmpxchg"))}
            for r in sorted(read | {TI._REG32.get(r, r) for r in reads} - addr):
                if r in st:
                    use(x, st[r], f"{r} is used in a way the census does not follow", False)
            for o in ops:
                if o[0] == "mem" and o[1] == self.fr:
                    for k in self._covered(o, st):
                        if o[5] >= 4:
                            use(x, st[k], f"the slot [{self.fr}{k[1:]} is used in a way the census does not follow", False)
                        if o[6]:
                            st[k] = (st[k][0] | fresh(k)[0], None)
            for r in written:
                if r in st:
                    st[r] = fresh(r)


#: Every string instruction, with or without a rep prefix: each reads or writes through esi / edi, which its operands
#: do not place (`movsd xmm, ...` is SSE, not this)
_STRING_FORM = re.compile(r"(?:rep\w* )?(?:movs|lods|stos|scas|cmps|ins|outs)[bwd]")


def _unit_bit_tests(c, fn: int) -> tuple[list[int], list[str]]:
    """The census of fn's reads of a tile's items (MAP + 8), fail-closed.

    WHAT IS INSPECTED. Every memory operand in fn's body -- any width, any opcode, indexed or not, esp / the frame's
    ebp aside -- is placed: its displacement plus the constants its base register (and an unscaled index register) has
    been moved by since its origin (_PtrFlow). One that covers byte 8 past the origin is one of:
      * a test of a constant mask: its bits are read from the instruction;
      * a plain load: every use of the value is followed (_follow_items) and its masks are read;
      * a listed exception, shown to be no tile (_not_a_tile);
      * a Fail.
    So `lea r, [tile + 4] ; test byte [r + 4], 2` and `add r, 4` twice before `test byte [r], 2` are the tests of byte 8
    they mean. Taking the address in one step (`lea r, [r + 8]`, `add r, 8`) is a Fail, and so is every form whose
    operands do not show what it reads: a string instruction (movs*, lods*, stos*, scas*, cmps*, ins*, outs*, with or
    without rep), xlatb, a bit test of memory by a register (bt / bts / btr / btc reach past their operand), and a
    register cmpxchg reads without the decoder saying so.

    WHAT IS REFUSED BECAUSE IT CANNOT BE PLACED. A TILE POINTER is, here, every value with an origin that the body reads
    byte 8 past at a constant offset (the exceptions and the indexed reads aside). Each of these is a Fail:
      * an operand based on a register with no one constant offset, when it is a tile pointer or when the displacement
        alone covers byte 8;
      * a use of a tile pointer that _PtrFlow does not carry: arithmetic with a variable, a logic operation, an
        exchange, a write of part of the register, a move to another kind of register, an address with an index;
      * a tile pointer something was added to that is stored outside the followed slots, pushed, returned, or in a
        register the callee reads (or an esp slot of an esp frame) at a call.

    WHAT IT DOES NOT SEE. A tile pointer is known only by a read of byte 8 at a constant offset. One the body only ever
    moves by a variable, or that it loads back from memory that is not followed, is a new origin: a sum the census
    cannot follow starts a pointer of its own (a tile's address IS formed as one: the map's base plus an index), and
    only its own byte 8 is looked at. Offsets are added as plain integers: constants whose sum wraps past 2**32 (`add
    r, 0x7ffffff0` twice, then `[r + 0x28]`, which is byte 8) place the read where the sum says, not where the address
    wraps to. A frame slot the items value is stored in is read as a whole dword at its own place: a read of it at
    another alignment (`test dword [slot - 1], 0x200`, a dword loaded from [slot - 1]) has its mask taken as if it were
    aligned. A frame slot reached through esp is placed by its displacement alone, with no account of the pushes, pops
    and other moves of esp before it (`mov [esp + 4], ecx ; push 0 ; test byte [esp + 8], 2` reads the slot written,
    and is not seen as such; Path_move's recipe checks that esp does not move in its body). In an ebp frame, a slot
    reached through esp is not matched with the same slot reached through ebp. And
    the items value itself (_follow_items) is followed with callee liveness, which the final review found three ways
    past: stored to an esp-based slot of an ebp frame and passed to a call as a stack argument; spilled to a slot and
    read back through a frame address taken below it (`lea eax, [ebp - 0x28] ; test byte [eax + 4], 2`); left in ecx
    for a callee that does not read it but passes it on to one that does. A strict rule (the value held at any call is
    a Fail) refuses the official 5.6.2, which keeps the items value across calls in Path_move's loop; the owner ruled
    (2026-12-21) to leave these three as limits. What stands behind them: a test of an EXISTING occupancy check hidden
    this way leaves the count short of the source's, which fails the group; a NEW one needs a change to the source
    ROUTE_SOURCE names (the route functions, the same-file functions inlined into them, and the inline MAP members
    they read the items byte with), which the stopping rule puts in front of a person.

    STOPPING RULE. The census is not extended further (owner, 2026-12-21). A change since the previous pin to the source
    it rests on (ROUTE_SOURCE) is listed in the report's changes in kind for a person to read.

    Returns (every instruction that tests the unit bit, the other reads and what each is: they go into the report)."""
    ebp_frame = any(x.mnem == "mov" and x.ops == "ebp, esp" for x in c.im.walk(fn, 12))
    frame = {"esp"} | ({"ebp"} if ebp_frame else set())
    flow = _PtrFlow(c, fn, ebp_frame)
    hits: set[int] = set()
    other: list[str] = []
    tiles: set[tuple] = set()                 # the origins byte 8 is read past
    unplaced: list[tuple] = []                # (instruction, value of its base or index): at no one offset
    state = {x.addr: dict(st) for x, st in flow.walk()}
    for x in c.body(fn):
        if _STRING_FORM.fullmatch(x.mnem) and "xmm" not in x.ops:
            raise Fail(f"+{_hx(x.addr)} {c.text(x.addr)}: a string instruction (what it reads is not followed)")
        if x.mnem == "xlatb":
            raise Fail(f"+{_hx(x.addr)} {c.text(x.addr)}: reads [ebx + al], an address its operands do not show")
        ops = _decode(c, x)[0]
        if x.mnem in ("bt", "bts", "btr", "btc") and ops[0][0] == "mem" and ops[1][0] == "reg":
            raise Fail(f"+{_hx(x.addr)} {c.text(x.addr)}: a bit test of memory by a register, which reaches past its "
                       "operand (the bit offset is not bounded by it)")
        if re.fullmatch(r"e[a-z]{2}, 8", x.ops) and x.mnem == "add" and not x.ops.startswith("esp") or \
                re.fullmatch(r"e[a-z]{2}, -8", x.ops) and x.mnem == "sub":
            raise Fail(f"+{_hx(x.addr)} {c.text(x.addr)}: may take the address of a tile's items")
        if TI._PAD.match(f"{x.mnem} {x.ops}") or x.mnem == "nop":
            continue
        st = state.get(x.addr)
        if st is None:
            raise Fail(f"+{_hx(x.addr)} {c.text(x.addr)}: the census's walk from the entry does not reach it")
        for _m, base, index, scale, disp, size, _w in (o for o in _decode(c, x)[0] if o[0] == "mem"):
            if not base and not index or base in frame:
                continue
            if x.mnem == "lea":
                if disp == 8:
                    raise Fail(f"+{_hx(x.addr)} {c.text(x.addr)}: may take the address of a tile's items")
                continue
            parts = [st[r] for r in ((base, index) if scale == 1 else (base,)) if r in st]
            if any(v[1] is None for v in parts):
                if disp <= 8 < disp + size:
                    raise Fail(f"+{_hx(x.addr)} {c.text(x.addr)}: its displacement covers byte 8 past a pointer that is "
                               "not at one constant offset on every path here: the read cannot be placed")
                unplaced += [(x, v) for v in parts]
                continue
            at = disp + sum(v[1] for v in parts)              # where the operand starts, past the origin
            if not at <= 8 < at + size:
                continue
            why = _not_a_tile(c, x, base, index) if at == disp else None
            if why:
                other.append(f"+{_hx(x.addr)} `{c.text(x.addr)}`: {why}")
                continue
            if not index:
                tiles |= parts[0][0]
            m = re.fullmatch(r"(?:byte|word|dword) ptr \[[^\]]*\], (0x[0-9a-f]+|\d+)", x.ops)
            ld = re.fullmatch(r"([a-d]l|e[a-z]{2}), (?:byte|dword) ptr \[[^\]]*\]", x.ops)
            if x.mnem == "test" and m and at == 8:
                if int(m.group(1), 0) & UNIT_BIT:
                    hits.add(x.addr)
                else:
                    other.append(f"+{_hx(x.addr)} `{c.text(x.addr)}`: other bits")
            elif x.mnem in ("mov", "movzx") and ld and at == 8:
                r = ld.group(1)
                h, what = _follow_items(c, fn, x.addr, r if r.startswith("e") else f"e{r[0]}x")
                hits |= set(h)
                if not h:
                    other.append(f"+{_hx(x.addr)} `{c.text(x.addr)}`: {what}")
            else:
                raise Fail(f"+{_hx(x.addr)} {c.text(x.addr)}: reads byte 8 past a pointer in a form the unit-bit census "
                           "does not know, and the pointer is not shown to be no tile; a reviewer must read it")

    def use(x, v, what: str, moved_only: bool) -> None:
        if v[0] & tiles and not (moved_only and v[1] == 0):
            at = "at no one constant offset" if v[1] is None else f"at offset {v[1]:#x}"
            raise Fail(f"+{_hx(x.addr)} {c.text(x.addr)}: a tile pointer ({at}) is not followed past this: {what}. A "
                       "reviewer must read it")
    for x, v in unplaced:
        use(x, v, "the address is not at one constant offset on every path here", False)
    for _ in flow.walk(use):
        pass
    return sorted(hits), other


def _owner_nibble_jump(c, after: int, tile: str | tuple[str, int]) -> tuple[int, int]:
    """The owner-nibble test right after an occupancy branch: `movzx r, byte [tile + 2] ; test rl, 8 ; jne T` (veh_owner()
    answers -1 for an owner of 8 or more). (address of the movzx, T). `tile` is the register holding the tile, or the
    frame slot it was loaded from, (frame register, displacement) as decoded, which the fall-through may reload into
    another register first."""
    run = c.im.walk(after, 4)
    k = 0
    if isinstance(tile, tuple):
        ops = _decode(c, run[0])[0] if run[0].mnem == "mov" else ()
        if len(ops) == 2 and ops[0][0] == "reg" and ops[0][1] == ops[0][2] and ops[1][0] == "mem" and \
                not ops[1][2] and ops[1][5] == 4 and (ops[1][1], ops[1][4]) == tile and "s:[" not in run[0].ops:
            tile, k = ops[0][1], 1
    mz, ts, jn = run[k], run[k + 1], run[k + 2]
    m = re.fullmatch(r"(e[a-z]{2}), byte ptr \[(e[a-z]{2}) \+ 2\]", mz.ops) if mz.mnem == "movzx" else None
    ok = bool(m) and m.group(2) == tile and ts.mnem == "test" and ts.ops == f"{m.group(1)[1]}l, 8" and jn.mnem == "jne"
    if not ok:
        raise Fail(f"no owner-nibble test of the same tile after +{_hx(after)}: "
                   + " / ".join(c.text(x.addr) for x in run))
    return mz.addr, int(jn.ops, 16)


#: STOPPING RULE (owner, 2026-12-21). The census above counts the binary's occupancy tests against the number the release
#: source spells; it does not read what each test means, and it gets no further extensions. So any change, since the
#: previous pin, to the source the route group rests on is a change a person must read (diff_kind): Thinker's own
#: Path_find and Path_move (the occupancy tests uimod's stubs replace), Path_zoc_path (the one function Path_find alone
#: calls that tests the unit bit itself), zoc_move (path.cpp, inlined twice into 5.6.2's Path_move) and zoc_sea (path.cpp,
#: which zoc_move calls and which tests the unit bit through veh_who: it may be inlined too), the MAP members those
#: tests are spelled with, the inline MAP members these functions call that read the items byte (base_who, is_base,
#: is_fungus), and the bits the route code tests (the unit and base bits; BIT_FUNGUS through is_fungus, BIT_AIRBASE in
#: Path_move). A body inlined from another translation unit cannot reach these functions (no LTO).
ROUTE_SOURCE = {"function": ("Path_find", "Path_move", "Path_zoc_path", "zoc_move", "zoc_sea"),
                "MAP member": ("veh_who", "anything_at", "veh_owner", "base_who", "is_base", "is_fungus"),
                "enumerator": ("BIT_VEH_IN_TILE", "BIT_BASE_IN_TILE", "BIT_FUNGUS", "BIT_AIRBASE")}
#: route_source() of each pinned build whose pin holds the route group (GROUP_SINCE): a re-pin records its build here.
ROUTE_SOURCE_PINNED = {
    "v5.6.2": {"Path_find": "406bd60f963e754d", "Path_move": "e5182380fee55c25", "Path_zoc_path": "3e46303b23dcebca",
               "zoc_move": "9b103ec55dd94bce", "zoc_sea": "db79f35afb106a74",
               "veh_who": "5322947f5062a48d", "anything_at": "1055d23081f92800", "veh_owner": "76549119daed3ac2",
               "base_who": "4ab25a976a840739", "is_base": "fa638e9f11f89700", "is_fungus": "23ea219c47487456",
               "BIT_VEH_IN_TILE": "5f6f0f3ebb5eb25c", "BIT_BASE_IN_TILE": "a03279d346f55099",
               "BIT_FUNGUS": "a766b7b336b982ec", "BIT_AIRBASE": "144341c2372d3eee"},
}


# ---- per-group source guards ---------------------------------------------------------------------------------------
# What a hooked group's correctness rests on in the release source, beyond what its recipes measure. Each guard is a
# pair of module tables, <NAME> (the bodies it reads, by kind) and <NAME>_PINNED (their digests per pinned build that
# holds the guard's group), and a field of Run (the digests the run read). A body that is not the previous pin's is a
# change in kind, listed in the report and printed as READ BEFORE PINNING: a person reads the release's diff of it.
#   ROUTE_SOURCE  the route-finder's occupancy census (aivis.route; the stopping rule, owner 2026-12-21)
#   ARTY_SOURCE   the counter-battery hooks of fixes 2 and 3 from 5.6.2 (aivis.fix2 / aivis.fix3): Thinker's scan
#                 must still mean "a negative stack_fix = the next tile", the duel's battle must still open the way
#                 fix 3 relies on, and the scan's offsets must still be the tables uimod carries
# Kinds: "function" (a release function's body), "MAP member" (an inline `name() { ... }` in a header), "enumerator"
# (`NAME = value`), "opening" (a function's body from its start to the end of the statement a marker opens:
# GUARD_OPENINGS) and "constant" (a header's `const int NAME ... ;`).
ARTY = "aivis.fix2 / aivis.fix3"
ARTY_SOURCE = {"function": ("action_destroy", "allow_defend_arty", "stack_fix", "veh_skip", "at_war", "veh_wake",
                            "veh_top", "mod_battle_fight"),
               "opening": ("mod_battle_fight_2:opening",),
               "constant": ("TableOffsetX", "TableOffsetY", "TableRange", "MaxTableRange")}
#: an "opening" entry -> (the function, a regex that ends it at the end of its statement): mod_battle_fight_2 up to its
#: attacker reveal -- the `!(*VehAttackFlags & 2)` return, HAS_MOVED on both units, the hasty penalty and the reveal
GUARD_OPENINGS = {"mod_battle_fight_2:opening": ("mod_battle_fight_2", r"visibility\s*\|=\s*\(\s*1\s*<<\s*faction_id_def\s*\)")}
#: arty_source() of each pinned build whose pin holds the guarded hooks (from 5.6.2): a re-pin records its build here.
ARTY_SOURCE_PINNED = {
    "v5.6.2": {"action_destroy": "c5609177683316c0", "allow_defend_arty": "b7efb9c88d7106a0",
               "stack_fix": "743adfd60568d9a9", "veh_skip": "4bd89f3fd98ddbeb", "at_war": "6d777e6cfe0d33b1",
               "veh_wake": "a648f1989a57ba5b", "veh_top": "40ccb071989d6cee",
               "mod_battle_fight": "efbca9107f545340",
               "mod_battle_fight_2:opening": "59ed1456fd294e3d",
               "TableOffsetX": "d414a81ac6213e52", "TableOffsetY": "efa57f0add961a5c", "TableRange": "6907447e1e6518af",
               "MaxTableRange": "880d63b758a45fc6"},
}
#: guard -> (its table's module name, the Run field, the first version whose pin holds its group, what the census or
#: hook does not read: the line's reason)
SOURCE_GUARDS = {
    ROUTE: ("ROUTE_SOURCE", "route_source", None,
            "the census counts the occupancy tests, it does not read what each one means"),
    ARTY: ("ARTY_SOURCE", "arty_source", "v5.6.2",
           "the hooks rely on what this code means: a negative stack_fix answer takes the scan to the next tile, the "
           "battle opens as fix 3 expects, the offsets are the tables uimod carries"),
}


def _guard_text(bodies: dict, heads: str, kind: str, name: str) -> list[str]:
    if kind == "function":
        return [bodies[name]] if name in bodies else []
    if kind == "enumerator":
        return re.findall(rf"\b{name}\s*=\s*([^,}}\n]+)", heads)
    if kind == "opening":
        fn, marker = GUARD_OPENINGS[name]
        body = bodies.get(fn, "")
        m = re.search(marker + r"[^;]*;", body)
        return [body[:m.end()]] if m else []
    if kind == "constant":
        return re.findall(rf"\bconst\s+int\s+{name}\b[^;]*;", heads)
    texts = []                                            # "MAP member": an inline `int name() { ... }` in a header
    for m in re.finditer(rf"\b{name}\s*\(\s*\)\s*(?:const\s*)?\{{", heads):
        depth, i = 1, m.end()
        while depth and i < len(heads):
            depth += {"{": 1, "}": -1}.get(heads[i], 0)
            i += 1
        texts.append(heads[m.end():i - 1])
    return texts


def guard_source(c, guard: str) -> dict[str, str]:
    """name -> a digest (16 hex digits) of the release-build text of each body the guard names (comments, string
    literals, asserts and debug blocks removed, white space collapsed: a change there is no change), or "absent"."""
    table = globals()[SOURCE_GUARDS[guard][0]]

    def read() -> dict[str, str]:
        bodies = c.source_fn_bodies()
        heads = "\n".join(e["text"] for suffix, e in c.source_files() if suffix == ".h")
        out = {}
        for kind, names in table.items():
            for name in names:
                texts = _guard_text(bodies, heads, kind, name)
                text = " ".join(re.sub(r"\s+", " ", t).strip() for t in texts)
                out[name] = hashlib.sha256(text.encode()).hexdigest()[:16] if texts else "absent"
        return out
    return c.source_memo(("guard_source", guard, repr(table)), read)


def route_source(c) -> dict[str, str]:
    """The route guard's digests (ROUTE_SOURCE): guard_source of the route-finder's bodies."""
    return guard_source(c, ROUTE)


def arty_source(c) -> dict[str, str]:
    """The counter-battery guard's digests (ARTY_SOURCE)."""
    return guard_source(c, ARTY)


def _route_sites(c, fn: int, name: str, src_name: str, src_calls: tuple[str, ...]) -> list[int]:
    sites, other = _unit_bit_tests(c, fn)
    body = c.source_fn_bodies().get(src_name, "")
    n_src = sum(len(re.findall(rf"(?<![\w]){n}\s*\(", body)) for n in src_calls)
    c.check(len(sites) == n_src, f"a census: {name}'s release source calls {'/'.join(src_calls)} {n_src} time(s) (the "
            f"occupancy tests); its binary body tests a tile's unit bit {len(sites)} time(s). Every read of byte 8 past a "
            "pointer in the body is counted there, or is one of these: " + "; ".join(other),
            f"source {n_src}, binary {[_hx(s) for s in sites]}")
    return sites


def _pf_args_slot(c, pf: int) -> int:
    """The ebp slot where Path_find's realigned frame keeps the pointer to its stack arguments: GCC's DRAP opens
    `push edi ; lea edi, [esp + 8]`, and the one store of edi into an ebp slot before edi is written again is it."""
    run = c.im.walk(pf, 20)
    ok = run[0].mnem == "push" and run[1].mnem == "lea" and re.fullmatch(r"(e[a-z]{2}), \[esp \+ 8\]", run[1].ops)
    if not ok:
        raise Fail("Path_find does not open with a realigned frame (`push r ; lea r, [esp + 8]`)")
    reg = run[1].ops.split(",")[0]
    st = None
    for x in run[2:]:
        if x.mnem == "mov" and re.fullmatch(rf"dword ptr \[ebp - 0x[0-9a-f]+\], {reg}", x.ops):
            st = x
            break
        if reg in c.im.regs_written(x):
            break
    if st is None:
        raise Fail(f"Path_find's entry stores no copy of {reg} (its argument pointer) in an ebp slot")
    slot = _ops_disp(st.ops)
    writes = [x.addr for x in c.body(pf) if _ops_disp(x.ops) == slot and x.ops.startswith(f"dword ptr [ebp - 0x{-slot:x}],")
              and x.mnem not in ("cmp", "test")]
    lea = [x.addr for x in c.body(pf) if x.mnem == "lea" and _ops_disp(x.ops) == slot]
    ebp_w = [x.addr for x in c.body(pf) if "ebp" in c.im.regs_written(x) and not (x.mnem == "mov" and x.ops == "ebp, esp")
             and x.mnem != "pop"]
    c.check(writes == [st.addr] and not lea and not ebp_w,
            f"Path_find's argument pointer ({reg} = the incoming esp + 4, its first stack argument) is stored once, at "
            f"its entry, in {_operand('ebp', slot)}: no other write of that slot, its address never taken, ebp never "
            "written in the body but by the frame's own `mov ebp, esp` / `pop ebp`",
            f"writes {[_hx(w) for w in writes]}, lea {[_hx(a) for a in lea]}, ebp writes {[_hx(a) for a in ebp_w]}")
    c.got["_pf_args_store"] = st.addr
    return slot


def _pf_faction_index(c) -> int:
    """faction_id's index among Path_find's STACK parameters, from the release source's definition (`This` is ecx)."""
    m = re.search(r"\bint\s+__thiscall\s+Path_find\s*\(([^)]*)\)", "\n".join(e["text"] for _s, e in c.source_files()))
    if not m:
        raise Fail("the release source defines no `int __thiscall Path_find(...)`")
    ps = [p.strip().split()[-1].lstrip("*") for p in m.group(1).split(",")]
    if "faction_id" not in ps or ps.index("faction_id") < 1:
        raise Fail(f"Path_find's parameters {ps}: no faction_id after This")
    return ps.index("faction_id") - 1


@recipe("_pf_sites", ROUTE)
def _(c):
    """Path_find's two occupancy sites, `test byte [tile + 8], 2 ; je <no unit>`, in address order: {'first', 'second'}."""
    pf = c.need("aivis.kThinkerPathFind")
    c.anchor("Path_find's two unit-bit tests (source veh_who() x2), each `test byte [tile + 8], 2 ; je <no unit>`")
    sites = _route_sites(c, pf, "Path_find", "Path_find", ("veh_who",))
    if len(sites) != 2:
        raise Fail(f"Path_find: {len(sites)} occupancy tests, not 2")
    slot = _pf_args_slot(c, pf)
    k = _pf_faction_index(c)
    out = {}
    for s in sites:
        x, j = c.insn(s), c.nxt(s, 1)
        m = re.fullmatch(r"byte ptr \[(e[a-z]{2}) \+ 8\], 2", x.ops)
        if not (m and x.mnem == "test" and j.mnem == "je" and c.im.img[j.addr] == 0x0F):
            raise Fail(f"Path_find +{_hx(s)}: not `test byte [r+8], 2 ; je rel32` ({c.text(s)} / {c.text(j.addr)})")
        tile = m.group(1)
        empty = int(j.ops, 16)
        n = x.size + j.size
        resume = s + n
        # the fall-through reads the same tile's owner nibble, and jumps to the same "no unit" block for owner >= 8
        tdefs, _why = c.im.reaching_def(s, tile)
        src = c.insn(next(iter(tdefs))) if len(tdefs) == 1 else None
        sops = _decode(c, src)[0] if src is not None and src.mnem == "mov" else ()
        same = (sops[1][1], sops[1][4]) if len(sops) == 2 and sops[0][0] == "reg" and sops[0][1] == tile and \
            sops[1][0] == "mem" and sops[1][1] == "ebp" and not sops[1][2] and sops[1][5] == 4 and "s:[" not in src.ops \
            else tile
        nib, t2 = _owner_nibble_jump(c, resume, same)
        c.check(t2 == empty, f"+{_hx(s)}: its `je` target is also where the owner-nibble test (owner >= 8: veh_owner() "
                "answers -1) jumps -- both -1 answers of veh_who() go to one block, so it reads no register the "
                "two ways in leave different", f"je {_hx(empty)}, owner >= 8 {_hx(t2)}")
        # the owner compare reads the faction through the argument pointer: [slot] + 4k
        cmpx = next((y for y in c.im.walk(nib, 10) if y.mnem == "cmp" and re.fullmatch(r"e[a-z]{2}, e[a-z]{2}", y.ops)),
                    None)
        if cmpx is None:
            raise Fail(f"+{_hx(s)}: no owner / faction compare after the owner-nibble test")
        fa = [r for r in cmpx.ops.split(", ") if r != c.insn(nib).ops.split(",")[0]]
        fdef = c.reg_def(cmpx.addr, fa[0]) if fa else None
        pdef = c.reg_def(fdef.addr, re.search(r"\[(e[a-z]{2}) \+", fdef.ops).group(1)) \
            if fdef is not None and re.fullmatch(r"e[a-z]{2}, dword ptr \[e[a-z]{2} \+ 0x[0-9a-f]+\]", fdef.ops) else None
        c.check(fdef is not None and pdef is not None and _ops_disp(fdef.ops, fdef.ops.split("[")[1].split()[0]) == 4 * k
                and pdef.mnem == "mov" and _ops_disp(pdef.ops) == slot,
                f"+{_hx(s)}: a second route to the faction: Thinker's own owner compare reads faction_id (stack "
                f"parameter {k}, the release source's) at [{_operand('ebp', slot)}] + 0x{4 * k:X}, where the stub reads it",
                f"{c.text(cmpx.addr)} / {c.text(fdef.addr) if fdef else None} / {c.text(pdef.addr) if pdef else None}")
        defs, why = c.slot_defs(s, slot)
        c.check(not why and defs == {c.got["_pf_args_store"]}, f"+{_hx(s)}: the argument-pointer slot was last written "
                "by the entry's store, on every path", why or str([_hx(d) for d in defs]))
        c.check(not c.interior_targets(s, n), f"+{_hx(s)}: nothing branches into the {n} replaced bytes",
                str([_hx(t) for t in c.interior_targets(s, n)]))
        c.no_relocs(s, n, "an occupancy stub's replaced bytes")
        out[s] = {"site": s, "n": n, "resume": resume, "empty": empty, "tile": tile, "slot": slot, "k": k}
    if 4 * k != 0x14:
        raise Fail(f"faction_id is Path_find's stack parameter {k}: the stubs read it at [args + 0x14] (a change in "
                   "kind: the stub's asm changes)")
    # in address order: each stub is written for its site's tile register, which its replay key names, so a build that
    # swaps them changes both keys and the stubs are rewritten (5.6.2: the first is the final direction pick, the second
    # the search loop)
    first, second = sorted(out)
    return {"first": out[first], "second": out[second]}


def _pf_site(c, which: str) -> dict:
    c.derived("_pf_sites")
    return c.need("_pf_sites")[which]


def _pf_recipes(which: str, tag: str):
    @recipe(f"aivis.kPathFind{tag}Site", ROUTE)
    def _site(c):
        r = _pf_site(c, which)
        c.anchor(f"the {which} (by address) of Path_find's two occupancy tests: `test byte [tile + 8], 2 ; je <no unit>`")
        return r["site"]

    @recipe(f"aivis.len.kPathFind{tag}Site", ROUTE)
    def _len(c):
        r = _pf_site(c, which)
        c.lens[f"aivis.len.kPathFind{tag}Site"] = [r["n"]]
        c.anchor("the test and its je, which the stub replaces")
        return r["n"]

    @recipe(f"aivis.kPathFind{tag}Resume", ROUTE)
    def _res(c):
        r = _pf_site(c, which)
        c.anchor("the instruction after the je: Thinker's code for a tile with a unit (the stub replays the test first, "
                 "so the flags there are the original's)")
        return r["resume"]

    @recipe(f"aivis.kPathFind{tag}Empty", ROUTE)
    def _emp(c):
        r = _pf_site(c, which)
        c.anchor("the je's target: Thinker's code for a tile with no unit (the stub arrives there with ZF set, as the je "
                 "does)")
        return r["empty"]

    @recipe(f"aivis.replay.kPathFind{tag}Site", ROUTE)
    def _rep(c):
        r = _pf_site(c, which)
        c.anchor("the unit-bit test the stub makes and replays (it names the tile's register)")
        return _norm(c.text(r["site"]))

    @recipe(f"aivis.StubPathFind{tag}T", ROUTE)
    def _ops(c):
        r = _pf_site(c, which)
        c.anchor("the frame operand the stub reads: Path_find's argument-pointer slot")
        return [_operand("ebp", r["slot"])]

    @recipe(f"w.pathFind{tag}", ROUTE)
    def _w(c):
        r = _pf_site(c, which)
        c.anchor("the replaced test and je, and the opcode bytes of the instruction after them")
        return {"rva": r["site"], "bytes": c.span(r["site"], 2, 2)}


_pf_recipes("first", "Occ1")
_pf_recipes("second", "Occ2")


def _esp_constant_body(c, fn: int, frame: int) -> None:
    """fn moves esp only in its prologue (pushes + `sub esp, frame`) and its epilogues (`add esp, frame`, pops, `ret`):
    every other esp write is a `sub esp, n` right after a call of a callee that returns `ret n`, and every call is a
    direct call of a DLL function that returns with a plain `ret` or that `ret n` one. So [esp + d] names the same slot
    everywhere in the body."""
    bad = []
    pro = set()
    for x in c.im.walk(fn, 12):
        pro.add(x.addr)
        if x.mnem == "sub" and x.ops == f"esp, 0x{frame:x}":
            break
    for x in c.body(fn):
        if x.addr in pro or x.mnem == "ret":
            continue
        if x.mnem == "call":
            t = c.im.call_target(x.addr) if c.im.img[x.addr] == 0xE8 else None
            if t is None:
                bad.append(f"+{_hx(x.addr)} {c.text(x.addr)} (not a direct call)")
                continue
            if _keeps_esp(c, x):
                continue
            rets = {c.insn(q).ops for q in c.extent(t) if c.insn(q).mnem == "ret"}
            nx = c.nxt(x.addr, 1)
            if not (len(rets) == 1 and next(iter(rets)) and nx.mnem == "sub" and nx.ops == f"esp, {next(iter(rets))}"):
                bad.append(f"+{_hx(x.addr)} {c.text(x.addr)} (returns {sorted(rets)}, then {c.text(nx.addr)})")
            continue
        if x.mnem in ("push", "pushal", "pushfd", "pop", "popal", "popfd", "leave", "enter"):
            prev_ok = x.mnem == "pop" and all(y.mnem == "pop" or (y.mnem == "add" and y.ops == f"esp, 0x{frame:x}")
                                              for y in c.im.back(x.addr, 1))
            if not prev_ok:
                bad.append(f"+{_hx(x.addr)} {c.text(x.addr)}")
            continue
        if "esp" in c.im.regs_written(x):
            if x.mnem == "add" and x.ops == f"esp, 0x{frame:x}":
                run = c.im.walk(x.addr, 6)[1:]
                if all(y.mnem == "pop" for y in run[:4]) and any(y.mnem == "ret" for y in run):
                    continue
            if x.mnem == "sub" and any(c.im.img[p] == 0xE8 for p in (c.im.preds(x.addr) or [])):
                continue                                    # judged with its call above
            bad.append(f"+{_hx(x.addr)} {c.text(x.addr)}")
    c.check(not bad, f"esp is never moved in the body (prologue sub esp, 0x{frame:X}; each callee-pop call followed by "
            "its own sub; no push / pop but the epilogues'): an [esp + d] slot is one slot everywhere", str(bad[:6]))


@recipe("_pm_site", ROUTE)
def _(c):
    pm = c.need("aivis.kThinkerPathMove")
    sites = _route_sites(c, pm, "Path_move", "Path_move", ("anything_at",))
    if len(sites) != 1:
        raise Fail(f"Path_move: {len(sites)} occupancy tests, not 1")
    t = sites[0]
    tx, je = c.insn(t), c.nxt(t, 1)
    m = re.fullmatch(r"([a-d])l, 3", tx.ops)
    if not (m and tx.mnem == "test" and je.mnem == "je"):
        raise Fail(f"Path_move +{_hx(t)}: not `test al, 3 ; je` ({c.text(t)} / {c.text(je.addr)})")
    r32 = f"e{m.group(1)}x"
    st, ld = c.im.back(t, 2)                           # (nearest first)
    ml = re.fullmatch(rf"{r32}, dword ptr \[(e[a-z]{{2}}) \+ 8\]", ld.ops) if ld.mnem == "mov" else None
    ms = re.fullmatch(rf"dword ptr \[esp \+ (0x[0-9a-f]+)\], {r32}", st.ops) if st.mnem == "mov" else None
    if not (ml and ms and c.im.preds(st.addr) == [ld.addr] and c.im.preds(t) == [st.addr]):
        raise Fail(f"Path_move: the test is not preceded by `mov {r32}, [tile + 8] ; mov [esp + d], {r32}` in one straight "
                   f"run ({c.text(ld.addr)} / {c.text(st.addr)})")
    tile, items = ml.group(1), int(ms.group(1), 16)
    site, n = ld.addr, ld.size + st.size
    empty = int(je.ops, 16)
    nib, t2 = _owner_nibble_jump(c, je.addr + je.size, tile)
    c.check(t2 == empty, "its `je` target is also where the owner-nibble test (owner >= 8: anything_at() answers -1) "
            "jumps: one block for both -1 answers", f"je {_hx(empty)}, owner >= 8 {_hx(t2)}")
    # the faction: Thinker's own owner compare reads it from an esp slot written once, from the unit's faction byte
    cmpx = next((y for y in c.im.walk(nib, 6) if y.mnem == "cmp" and re.fullmatch(r"dword ptr \[esp \+ 0x[0-9a-f]+\], e[a-z]{2}",
                                                                                   y.ops)), None)
    if cmpx is None:
        raise Fail("Path_move: no compare of the owner with an esp slot after the owner-nibble test")
    fslot = _ops_disp(cmpx.ops, "esp")
    wr = [x for x in c.body(pm) if x.ops.startswith((f"dword ptr [esp + 0x{fslot:x}],", f"byte ptr [esp + 0x{fslot:x}]",
                                                     f"word ptr [esp + 0x{fslot:x}]")) and x.mnem not in ("cmp", "test")]
    lea = [x.addr for x in c.body(pm) if x.mnem == "lea" and _ops_disp(x.ops, "esp") in (fslot, items)]
    src = c.reg_def(wr[0].addr, wr[0].ops.split(", ")[1]) if len(wr) == 1 and re.fullmatch(r"dword ptr \[esp \+ 0x[0-9a-f]+\], e[a-z]{2}", wr[0].ops) else None
    c.check(src is not None and src.mnem == "movzx" and re.fullmatch(rf"e[a-z]{{2}}, byte ptr \[e[a-z]{{2}} \+ 0x{VEH_FACTION:x}\]", src.ops)
            and not lea, f"a second route to the faction: Thinker's own owner compare reads {_operand('esp', fslot)}, written "
            f"once in the body, from a unit's faction byte (VEH+0x{VEH_FACTION:X}: veh.faction_id); neither slot's address "
            "is taken", f"writes {[c.text(x.addr) for x in wr]}, from {c.text(src.addr) if src else None}, lea {lea}")
    frame = next((int(x.ops.split(", ")[1], 16) for x in c.im.walk(pm, 12) if x.mnem == "sub" and x.ops.startswith("esp, 0x")), None)
    if frame is None:
        raise Fail("Path_move: no `sub esp, frame` in its prologue")
    _esp_constant_body(c, pm, frame)
    c.check(not c.interior_targets(site, n), "nothing branches into the replaced load and store",
            str([_hx(a) for a in c.interior_targets(site, n)]))
    c.no_relocs(site, n, "Path_move's occupancy stub's replaced bytes")
    c.anchor("Path_move's one unit-bit test (`test al, 3`; source anything_at() x1) and the load and store of the items "
             "in front of it")
    return {"site": site, "n": n, "resume": t, "empty": empty, "tile": tile, "items": items, "fslot": fslot,
            "load": ld.addr, "store": st.addr}


@recipe("aivis.kPathMoveOccSite", ROUTE)
def _(c):
    c.anchor("the load of the tile's items in front of Path_move's `test al, 3` (the stub replaces it and the store)")
    c.derived("_pm_site")
    return c.need("_pm_site")["site"]


@recipe("aivis.len.kPathMoveOccSite", ROUTE)
def _(c):
    r = c.need("_pm_site")
    c.lens["aivis.len.kPathMoveOccSite"] = [r["n"]]
    c.anchor("the load and the store the stub replaces")
    c.derived("_pm_site")
    return r["n"]


@recipe("aivis.kPathMoveOccResume", ROUTE)
def _(c):
    c.anchor("Thinker's own `test al, 3 ; je` (the stub resumes there after replaying the load and store)")
    c.derived("_pm_site")
    return c.need("_pm_site")["resume"]


@recipe("aivis.kPathMoveOccEmpty", ROUTE)
def _(c):
    c.anchor("that je's target: Thinker's code for a tile with nothing in the way (reached with ZF set)")
    c.derived("_pm_site")
    return c.need("_pm_site")["empty"]


@recipe("aivis.replay.kPathMoveOccSite", ROUTE)
def _(c):
    r = c.need("_pm_site")
    c.anchor("the two instructions the stub replays on both its ways out (the tile register; the items slot)")
    c.derived("_pm_site")
    return _norm(c.text(r["load"]) + " ; " + c.text(r["store"]))   # (one spelling of the joined pair, as the C++'s is read)


@recipe("aivis.StubPathMoveOccT", ROUTE)
def _(c):
    r = c.need("_pm_site")
    c.anchor("the frame operands the stub reads: the faction slot after its pushad (+0x20), then the items slot twice "
             "(the replayed store, on each way out)")
    c.derived("_pm_site")
    return [_operand("esp", r["fslot"] + 0x20), _operand("esp", r["items"]), _operand("esp", r["items"])]


@recipe("w.pathMoveOcc", ROUTE)
def _(c):
    r = c.need("_pm_site")
    c.anchor("the replaced load and store and Thinker's `test al, 3 ; je` after them (the je's target included)")
    c.derived("_pm_site")
    return {"rva": r["site"], "bytes": c.span(r["site"], 4)}


def _zero_tested(c, fn: int, call: int) -> str | None:
    """None when the answer of the call at `call` is only ever compared with zero: by a test of the register it lands in
    (or a copy of it) within a few instructions, or stored to one ebp slot whose every load in fn is followed by such a
    test. Else why not."""
    held, slot = {"eax"}, None
    for y in c.im.walk(call, 7)[1:]:
        rd, wr = c.im.regs_rw(y)
        if y.mnem == "test" and re.fullmatch(r"(e[a-z]{2}), \1", y.ops) and y.ops.split(",")[0] in held:
            return None
        if y.mnem == "mov" and re.fullmatch(r"e[a-z]{2}, e[a-z]{2}", y.ops) and y.ops.split(", ")[1] in held:
            held.add(y.ops.split(",")[0])
            continue
        if y.mnem == "mov" and re.fullmatch(r"dword ptr \[ebp - 0x[0-9a-f]+\], (e[a-z]{2})", y.ops) and y.ops.split(", ")[1] in held:
            slot = _ops_disp(y.ops)
            break
        if held & rd and not (y.mnem == "sub" and y.ops.startswith("esp,")):
            return f"+{_hx(y.addr)} {c.text(y.addr)} reads the answer"
        held -= wr
        if not held:
            return f"the answer of +{_hx(call)} is overwritten untested"
        if y.mnem.startswith("j") or y.mnem == "ret":
            return f"a branch at +{_hx(y.addr)} before the answer is tested"
    if slot is None:
        return f"no test of the answer of +{_hx(call)}"
    for x in c.body(fn):
        if x.mnem == "mov" and _ops_disp(x.ops) == slot and re.fullmatch(r"e[a-z]{2}, dword ptr \[ebp - 0x[0-9a-f]+\]", x.ops):
            r = x.ops.split(",")[0]
            nxt = c.im.walk(x.addr, 4)[1:]
            hit = next((i for i, y in enumerate(nxt) if y.mnem == "test" and y.ops == f"{r}, {r}"), None)
            if hit is None or any(r in c.im.regs_rw(y)[0] | c.im.regs_rw(y)[1] for y in nxt[:hit]):
                return f"the slot {_operand('ebp', slot)} is loaded at +{_hx(x.addr)} for more than a zero test"
        elif _ops_disp(x.ops) == slot and x.mnem not in ("mov",) and "[ebp" in x.ops:
            return f"+{_hx(x.addr)} {c.text(x.addr)} uses the slot {_operand('ebp', slot)} otherwise"
    return None


@recipe("aivis.kThinkerZocPath", ROUTE)
def _(c):
    pf = c.need("fn.Path_find")
    names = ("Path_zoc_path",)
    n_src = _thiscall_calls(c, "Path_zoc_path")
    n_src_pf = c.source_calls_in("Path_find", "Path_zoc_path")
    cands = []
    for t in sorted(c.callees(pf)):
        callers = c.im.callers(t)
        if len(callers) < max(n_src, 1) or not all(c.im.func_of(a)[0] == c.im.func_of(pf)[0] or a in c.extent(pf)
                                                     for a in callers):
            continue
        rets = {c.insn(q).ops for q in c.extent(t) if c.insn(q).mnem == "ret"}
        if rets == {"0xc"}:
            cands.append(t)
    fn = c.one(cands, "a function every E8 call of which lies in Path_find, called at least as often as the source "
                      "calls Path_zoc_path, returning `ret 0xc` everywhere")
    c.anchor("call graph: Path_find's callee that only Path_find calls and that returns `ret 0xc` (Path_zoc_path: "
             "thiscall, x / y / faction_id on the stack)")
    c.check(n_src == n_src_pf > 0 and len(c.im.callers(fn)) >= n_src,
            f"the release source calls Path_zoc_path {n_src} time(s), all inside Path_find; the binary's "
            f"{len(c.im.callers(fn))} E8 calls are all inside Path_find (GCC duplicates calls on its tails, never "
            "fewer)", f"source {n_src} (in Path_find {n_src_pf}), binary {len(c.im.callers(fn))}")
    m = re.search(r"\bint\s+__thiscall\s+Path_zoc_path\s*\(([^)]*)\)", "\n".join(e["text"] for _s, e in c.source_files()))
    ps = [p.strip() for p in m.group(1).split(",")] if m else []
    c.check(len(ps) == 4 and ps[0].startswith("Path"), "the release source's prototype: `Path*` (ecx) and three stack "
            "parameters, as `ret 0xc` pops", str(ps))
    # where each binary call comes from: the source's `zoc_here = .. Path_zoc_path(..)` (its answer kept in an ebp slot),
    # and its `if (Path_zoc_path(..)) { cost += 1000; if (zoc_here) cost += 2000; }`, which GCC compiles twice (one copy
    # per zoc_here, adding 1000 or 3000): 2 + 2 x 2 calls for 4 in the source, and no room for an inlined copy
    body_pf = c.source_fn_bodies().get("Path_find", "")
    src_zh = len(re.findall(r"zoc_here\s*=\s*[^;]*\bPath_zoc_path\s*\(", body_pf))
    src_cost = n_src_pf - src_zh
    kinds = {}
    for a in c.im.callers(fn):
        after = c.im.walk(a, 12)[1:]
        if any(y.mnem == "mov" and re.fullmatch(r"dword ptr \[ebp - 0x[0-9a-f]+\], eax", y.ops) for y in after[:3]):
            kinds[a] = "zoc_here"
            continue
        adds = {int(m.group(1), 16) for y in after for m in [re.search(r"(?:\+ |, )(0x3e8|0xbb8)\]?$", y.ops)]
                if m and y.mnem in ("lea", "add")}
        kinds[a] = adds.pop() if len(adds) == 1 else None
    vals = list(kinds.values())
    c.check(vals.count("zoc_here") == src_zh and vals.count(1000) == vals.count(3000) == src_cost and None not in vals,
            f"a census of the calls: the source's Path_find keeps Path_zoc_path's answer in zoc_here {src_zh} time(s) and "
            f"adds its cost {src_cost} time(s); the binary stores the answer {vals.count('zoc_here')} time(s) and holds "
            f"{vals.count(1000)} +1000 and {vals.count(3000)} +3000 copies of the cost add (GCC's two copies per source "
            "call): every call accounted for, no inlined body", str({_hx(a): k for a, k in kinds.items()}))
    c.check(any(x.mnem == "test" and x.ops.endswith(", 0x11") for x in c.body(fn)),
            "it tests DIPLO_PACT|DIPLO_VENDETTA (0x11) of a neighbour's owner, as path.cpp's Path_zoc_path does")
    tw = c.twins(fn)
    c.check(not tw, "no other function is a byte-for-byte twin of Path_zoc_path", str([_hx(t) for t in tw]))
    c.cdecl_entry(fn, "Path_zoc_path")                     # ecx (This) is never read: nothing rides in a register
    c.not_installed(fn, "Path_zoc_path")
    bad = {_hx(a): w for a in c.im.callers(fn) if (w := _zero_tested(c, pf, a)) is not None}
    c.check(not bad, "every caller only compares its answer with zero (uimod's hook answers 0 or an owner + 1 that may "
            "differ from Thinker's), directly or through one ebp slot whose every load is zero-tested", str(bad))
    return fn


@recipe("aivis.len.kThinkerZocPath", ROUTE)
def _(c):
    fn = c.need("aivis.kThinkerZocPath")
    lens = c.detour_lens(fn, esp_args=3)
    c.lens["aivis.len.kThinkerZocPath"] = lens
    c.anchor(f"Path_zoc_path's entry: the shortest run of whole, movable instructions of at least {MIN_DETOUR} bytes")
    c.derived("aivis.kThinkerZocPath")
    return _pick(lens, "Path_zoc_path")


@recipe("aivis.kZocPathHead", ROUTE)
def _(c):
    fn = c.need("aivis.kThinkerZocPath")
    n = c.need("aivis.len.kThinkerZocPath")
    c.anchor("Path_zoc_path's entry bytes, which uimod checks and copies")
    rel = [r for r in range(fn - 3, fn + n) if r in c.im.relocs and r + 4 > fn]
    c.check(not rel, "nothing relocated in the copied bytes", str([_hx(r) for r in rel]))
    return c.im.bytes_at(fn, n).hex(" ").upper()


@recipe("aivis.kZocPathCalls", ROUTE)
def _(c):
    fn = c.need("aivis.kThinkerZocPath")
    c.anchor("every E8 call of Path_zoc_path (all in Path_find): uimod checks each still calls its entry")
    c.derived("aivis.kThinkerZocPath")
    return sorted(c.im.callers(fn))



def _head(key, fnkey, imm_expected: bool):
    """A ZOC port's entry detour. uimod checks the bytes up to the NearbyTiles immediate and range-checks the
    immediate, which must therefore sit INSIDE the copied bytes, at a fixed offset (zoc_any, zoc_sea); zoc_veh's
    detour carries no relocated operand at all."""
    short = fnkey.split("k")[-1]

    @recipe(f"aivis.len.{fnkey.split('.')[-1]}", "aivis")
    def _len(c):
        fn = c.need(fnkey)
        lens = c.detour_lens(fn)
        if not lens:
            raise Fail(f"{short}: no valid entry detour")
        c.lens[f"aivis.len.{fnkey.split('.')[-1]}"] = lens
        c.anchor(f"{short}'s entry: the shortest run of whole, movable instructions of at least {MIN_DETOUR} bytes")
        c.derived(fnkey)
        return _pick(lens, short)

    @recipe(key, "aivis")
    def _(c):
        fn = c.need(fnkey)
        n = c.need(f"aivis.len.{fnkey.split('.')[-1]}")
        nt = c.need("data.NearbyTiles")
        rel = [r for r in range(fn - 3, fn + n) if r in c.im.relocs and r + 4 > fn]
        c.anchor(f"{short}'s entry bytes up to the NearbyTiles immediate" if imm_expected else f"{short}'s entry bytes")
        if imm_expected:
            c.check(len(rel) == 1 and fn <= rel[0] and rel[0] + 4 <= fn + n and c.im.u32(rel[0]) - c.im.base in nt,
                    "exactly one relocated operand in the copied bytes, wholly inside them, and it is NearbyTiles",
                    str([_hx(r) for r in rel]))
            c.got[f"_imm_{key}"] = rel[0] - fn
            head = c.im.bytes_at(fn, rel[0] - fn)
        else:
            c.check(not rel, "no relocated operand in the copied bytes", str([_hx(r) for r in rel]))
            head = c.im.bytes_at(fn, n)
        c.context[key] = c.im.bytes_at(fn, 16).hex(" ").upper()
        return head.hex(" ").upper()

    if imm_expected:
        @recipe(f"aivis.imm.{fnkey.split('.')[-1]}", "aivis")
        def _imm(c):
            c.need(key)
            c.anchor(f"the offset of the NearbyTiles immediate in {short}'s entry (uimod reads it there)")
            c.derived(key)
            return c.got[f"_imm_{key}"]
    return _


_head("aivis.kZocAnyHead", "aivis.kModZocAny", True)
_head("aivis.kZocVehHead", "aivis.kModZocVeh", False)
_head("aivis.kZocSeaHead", "aivis.kModZocSea", True)


@recipe("aivis.len.kOrderVeh", "aivis")
def _(c):
    fn = c.need("fn.order_veh")
    lens = c.detour_lens(fn)
    if not lens:
        raise Fail("order_veh: no valid entry detour")
    c.lens["aivis.len.kOrderVeh"] = lens
    n = _pick(lens, "order_veh")
    c.anchor(f"order_veh's entry: the shortest run of whole, movable instructions of at least {MIN_DETOUR} bytes")
    c.check(not any(r in c.im.relocs for r in range(fn - 3, fn + n)), "nothing relocated in the copied bytes")
    return n


# ---- the diplomacy leaves ---------------------------------------------------------------------------------------
def _factions_leaves(c) -> list[int]:
    """Every function of at most 0x60 bytes that reads the Factions cell."""
    fac = c.need("cell.Factions")
    out = []
    for f in {c.im.func_of(a)[0] for a in c.im.dll_refs.get(fac, [])}:
        lo, hi = c.im.func_of(f)
        if hi - lo <= 0x60:
            out.append(f)
    return sorted(out)


def _emulate_diplo(c, fn: int, want) -> str | None:
    """Run a candidate in Unicorn against a fake Factions table for f1, f2 in {-1, 1, 3, 7} and four diplo_status
    words; None when every answer (al != 0) equals want(f1, f2, word), else why not."""
    try:
        import unicorn as U
        from unicorn import x86_const as X
    except ImportError:
        return "unicorn not installed"
    mu = U.Uc(U.UC_ARCH_X86, U.UC_MODE_32)
    base = c.im.base
    size = (c.im.size_of_image + 0xFFF) & ~0xFFF
    mu.mem_map(base, size)
    mu.mem_write(base, c.im.img[:size])
    fbase, stack, stop = 0x02000000, 0x01000000, 0x00500000
    mu.mem_map(fbase, 0x20000)
    mu.mem_map(stack, 0x10000)
    mu.mem_map(stop, 0x1000)
    mu.mem_write(stop, bytes([0xF4]))   # hlt
    mu.mem_write(base + c.need("cell.Factions"), struct.pack("<I", fbase))
    errs = []
    for word in (0, DIPLO_PACT, DIPLO_VENDETTA, 0xFF ^ DIPLO_PACT, 0xFF ^ DIPLO_VENDETTA, 0xFF):
        for i in range(8):
            mu.mem_write(fbase + i * 0x20CC + 0x18, struct.pack("<I", word) * 8)
        for f1 in (-1, 1, 3, 7):
            for f2 in (-1, 1, 3, 7):
                sp = stack + 0x8000
                mu.mem_write(sp, struct.pack("<Iii", stop, f1, f2))
                mu.reg_write(X.UC_X86_REG_ESP, sp)
                mu.reg_write(X.UC_X86_REG_EAX, 0xDEAD)
                try:
                    mu.emu_start(base + fn, stop, count=200)
                except U.UcError as e:
                    return f"emulation stopped: {e}"
                if mu.reg_read(X.UC_X86_REG_EIP) != stop:
                    return "did not return within 200 instructions"
                got = (mu.reg_read(X.UC_X86_REG_EAX) & 0xFF) != 0
                if got != bool(want(f1, f2, word)):
                    errs.append((f1, f2, hex(word), got))
    return f"wrong answers {errs[:3]}" if errs else None


def _at_war(f1, f2, word):
    return f1 != f2 and f1 >= 0 and f2 >= 0 and word & DIPLO_VENDETTA


def _has_pact(f1, f2, word):
    return f1 >= 0 and f2 >= 0 and word & DIPLO_PACT


def _diplo_recipe(key, want, bit, what):
    @recipe(key, "aivis")
    def _(c):
        xs = [f for f in _factions_leaves(c) if _emulate_diplo(c, f, want) is None]
        fn = c.one(xs, f"small Factions leaves that BEHAVE as {what} under emulation")
        c.anchor(f"the one small Factions leaf whose emulated answers (Unicorn, fake Factions table, 96 cases) are "
                 f"exactly faction.cpp {what}")
        t = " ; ".join(f"{x.mnem} {x.ops}" for x in c.body(fn))
        shift = bit.bit_length() - 1
        static = ("0x20cc" in t and "+ 0x18]" in t and "xor eax, 1" not in t and
                  (f"shr al, {shift} ; and eax, 1" in t if shift else ("and eax, 1" in t and "shr al" not in t)))
        c.check(static, f"static shape: diplo_status (+0x18, stride 0x20CC) bit 0x{bit:X} extracted, not negated")
        return fn
    return _


_diplo_recipe("aivis.kAtWar", _at_war, DIPLO_VENDETTA, "at_war")
_diplo_recipe("aivis.kHasPact", _has_pact, DIPLO_PACT, "has_pact")


# ---- the planner (move.cpp) -------------------------------------------------------------------------------------
def _loop_atwar_site(c, fns: set[int], reg: str) -> tuple[int, int]:
    """(site, witness): an at_war call inside one of fns whose 2nd argument is VEH.faction_id read through reg."""
    aw = c.need("aivis.kAtWar")
    out = []
    for f in fns:
        for s in c.calls_in(f, aw):
            try:
                d = c.arg_value_def(s, 1)
            except Fail:
                continue
            if d.mnem == "movzx" and d.ops == f"eax, byte ptr [{reg} + 0x{VEH_FACTION:x}]":
                out.append((s, d.addr))
    if len(out) != 1:
        raise Fail(f"at_war calls with VEH.faction_id through {reg} as the 2nd argument: {len(out)}")
    return out[0]


@recipe("fn.mod_enemy_move_body", "aivis")
def _(c):
    me = c.need("fn.mod_enemy_move")
    em = c.need("aivis.kEnemyMovePtr")
    xs = [f for f in c.callees(me) if c.cell_calls_in(f, em)]
    fn = c.one(xs, "the function under mod_enemy_move that calls engine enemy_move through Thinker's pointer")
    c.anchor("mod_enemy_move, or the body it calls, that falls back to the engine's enemy_move through the pointer")
    c.check(len(c.callees(fn)) >= 10 and bool(c.cell_calls_in(me, em)), "it dispatches to the per-kind movers "
            "(colony / former / crawler / combat ...), and mod_enemy_move's own veh_id < 0 fallback calls the same pointer")
    return fn


@recipe("fn.combat_move", "aivis")
def _(c):
    body = c.need("fn.mod_enemy_move_body")
    cands = {t for t in c.callees(body) if c.caller_fns(t) == [body]}
    s, w = _loop_atwar_site(c, cands, "ebx")
    fn = c.im.func_of(s)[0]
    c.anchor("the per-kind mover of mod_enemy_move's dispatch whose loop asks at_war(f, v->faction_id) with v in ebx "
             "(move.cpp combat_move, the artillery loop)")
    defs, why = c.im.reaching_def(w, "ebx")
    kinds = sorted(c.text(d) for d in defs)
    vehs_cells = {r for r in c.im.cells_holding(VA_VEHS, (".data", ".rdata"))}
    ok = (not why and len(defs) == 2 and f"add ebx, 0x{VEH_SIZE:x}" in kinds and
          any(re.fullmatch(r"mov ebx, dword ptr \[(0x[0-9a-f]+)\]", k) and
              int(re.fullmatch(r"mov ebx, dword ptr \[(0x[0-9a-f]+)\]", k).group(1), 16) - c.im.base in vehs_cells
              for k in kinds))
    c.check(ok, "the loop register is Vehs, stepped by sizeof(VEH): ebx reaching the witness comes only from "
            "`mov ebx, [Vehs]` and `add ebx, 0x34` (`for (v = Vehs; ...; ++v)`)", why or str(kinds))
    c.got["_stub_ebx"] = (s, w)
    return fn


@recipe("aivis.kStackSearch", "aivis")
def _(c):
    cm, aw, hp = c.need("fn.combat_move"), c.need("aivis.kAtWar"), c.need("aivis.kHasPact")
    xs = [t for t in c.callees(cm) if {aw, hp} <= c.callees(t) and {VA_VEHS, VA_VEHCOUNT} <= c.eng_cells(t)
          <= {VA_VEHS, VA_VEHCOUNT, VA_UNITS, VA_WEAPON}]
    fn = c.one(xs, "a callee of combat_move that reads only Vehs / VehCount / Units / Weapon and asks at_war and has_pact")
    c.anchor("combat_move's callee that walks Vehs (unit weapon modes from Units / Weapon) and calls at_war AND "
             "has_pact (move.cpp stack_search)")
    mu = c.need("fn.move_upkeep")
    where = sorted(c.im.func_of(x)[0] for x in c.im.callers(fn))
    c.check(where == sorted([cm, mu, mu]), "a second route: its callers are once in combat_move and twice in "
            "move_upkeep (found through its own census stub)", str([_hx(w) for w in where]))
    return fn


@recipe("aivis.kAllowCombat", "aivis")
def _(c):
    cm, aw, hp = c.need("fn.combat_move"), c.need("aivis.kAtWar"), c.need("aivis.kHasPact")
    xs = [t for t in c.callees(cm) if c.caller_fns(t) == [cm] and not ({aw, hp} & c.callees(t))
          and {VA_VEHS, VA_VEHCOUNT} <= c.eng_cells(t) and len(c.eng_cells(t)) <= 3]
    fn = c.one(xs, "a callee only combat_move calls that walks Vehs with no at_war / has_pact")
    c.anchor("combat_move's private callee that walks Vehs without at_war / has_pact (move.cpp allow_combat)")
    consts = []
    for s2 in [x.addr for x in c.body(fn) if c.im.img[x.addr] == 0xE8]:
        try:
            consts.append(c.arg_def(s2, 2).ops)
        except Fail:
            pass
    c.check(f"dword ptr [esp + 8], {_disp(DIPLO_COMMLINK)}" in consts, "it passes DIPLO_COMMLINK (8) as a 3rd "
            "argument (has_treaty(f, veh->faction_id, DIPLO_COMMLINK))", str(consts))
    return fn


@recipe("aivis.kNonAllyInTile", "aivis")
def _(c):
    cm, aw, hp = c.need("fn.combat_move"), c.need("aivis.kAtWar"), c.need("aivis.kHasPact")
    xs = [t for t in c.callees(cm) if hp in c.callees(t) and aw not in c.callees(t)
          and c.eng_cells(t) == {VA_VEHS, VA_VEHCOUNT}]
    fn = c.one(xs, "a callee of combat_move that reads only Vehs / VehCount and asks has_pact (not at_war)")
    c.anchor("combat_move's callee reading only Vehs / VehCount and asking has_pact (move.cpp non_ally_in_tile's cache)")
    bss = {n: (lo, hi) for n, lo, hi in c.im.sections}[".bss"]
    written = set()
    for x in c.body(fn):
        m = re.match(r"dword ptr \[(0x[0-9a-f]+)\], e[a-z]{2}$", x.ops) if x.mnem == "mov" else None
        if m and bss[0] <= int(m.group(1), 16) - c.im.base < bss[1]:
            written.add(int(m.group(1), 16))
    # writers that store a REGISTER (a value); move.cpp's reset elsewhere stores the constant 0
    owners = {c.im.func_of(r)[0] for va in written for r in c.im.dll_refs.get(va - c.im.base, [])
              if re.fullmatch(rf"mov dword ptr \[0x{va:x}\], e[a-z]{{2}}", c.text(r))}
    c.check(len(written) >= 2 and owners == {fn}, "it keeps its (VehCount, faction) cache in .bss globals that no other "
            "function sets to a value (move.cpp nonally_veh_count / nonally_faction_id; the reset elsewhere stores 0)",
            f"{len(written)} written, writers {[_hx(o) for o in owners]}")
    return fn


def _sites_recipe(key, fnkey, name, caller_counts, n_args):
    @recipe(key, "aivis")
    def _(c):
        fn = c.need(fnkey)
        sites = sorted(c.im.callers(fn))
        c.anchor(f"every E8 call of {name} the instruction index sees")
        c.completeness(fn, sites, name)
        c.stack_args(sites, n_args, name)
        c.cdecl_entry(fn, name)
        c.arity(fn, n_args, (name,), sites)
        c.caller_fn_census(fn, name)
        if caller_counts:
            got = {}
            for s in sites:
                got[c.im.func_of(s)[0]] = got.get(c.im.func_of(s)[0], 0) + 1
            want = {c.need(k): n for k, n in caller_counts.items()}
            c.check(got == want, f"they sit where move.cpp calls it: {caller_counts}", f"got {got}")
        return sites
    return _


_sites_recipe("aivis.kSitesNonAlly", "aivis.kNonAllyInTile", "non_ally_in_tile", None, 3)
_sites_recipe("aivis.kSitesStackSearch", "aivis.kStackSearch", "stack_search", {"fn.combat_move": 1, "fn.move_upkeep": 2}, 5)
_sites_recipe("aivis.kSitesAllowCombat", "aivis.kAllowCombat", "allow_combat", {"fn.combat_move": 1}, 4)


@recipe("fn.move_upkeep", "aivis")
def _(c):
    body = c.need("fn.mod_enemy_move_body")
    cands = {t for t in c.callees(body)}
    s, w = _loop_atwar_site(c, cands, "esi")
    fn = c.im.func_of(s)[0]
    c.anchor("the callee of mod_enemy_move's body whose unit census asks at_war(f, veh->faction_id) with veh in esi "
             "(move.cpp move_upkeep)")
    defs, why = c.im.reaching_def(w, "esi")
    vehs = set(c.im.cells_holding(VA_VEHS, (".data", ".rdata")))
    ok = not why and defs and all(re.fullmatch(r"(add|mov) esi, dword ptr \[(0x[0-9a-f]+)\]", c.text(d)) and
                                  int(re.fullmatch(r"(add|mov) esi, dword ptr \[(0x[0-9a-f]+)\]", c.text(d)).group(2), 16)
                                  - c.im.base in vehs for d in defs)
    c.check(bool(ok), "the census pointer is Vehs-based: every definition of esi reaching the witness reads the Vehs "
            "cell (`veh = &Vehs[i]`)", why or str([c.text(d) for d in defs]))
    c.check(len(set(c.caller_fns(fn))) == 2 and body in c.caller_fns(fn), "two callers: mod_enemy_move (UM_Player) "
            "and the turn upkeep (UM_Full)")
    c.got["_stub_esi"] = (s, w)
    return fn


def _stub_recipes(reg, fnkey):
    @recipe(f"aivis.kStubs.{reg}.site", "aivis")
    def _(c):
        c.need(fnkey)
        s, w = c.got[f"_stub_{reg}"]
        c.anchor(f"the at_war call in {fnkey[3:]} whose 2nd argument is VEH.faction_id read through {reg}")
        why = c.im.reg_kept(w, s, reg)
        c.check(why is None, f"on every control-flow path from the witness to the call nothing writes {reg} "
                "(the stub forwards it)", why or "")
        return s

    @recipe(f"aivis.kStubs.{reg}.witness", "aivis")
    def _(c):
        c.need(fnkey)
        s, w = c.got[f"_stub_{reg}"]
        c.anchor(f"the reaching definition of that argument: movzx eax, byte [{reg} + 0xE]")
        c.derived(f"aivis.kStubs.{reg}.site")
        return w

    @recipe(f"aivis.kStubs.{reg}.bytes", "aivis")
    def _(c):
        c.need(fnkey)
        s, w = c.got[f"_stub_{reg}"]
        c.anchor("the witness instruction's bytes")
        c.derived(f"aivis.kStubs.{reg}.site")
        return c.span(w, 1)


_stub_recipes("ebx", "fn.combat_move")
_stub_recipes("esi", "fn.move_upkeep")


@recipe("fn.allow_airdrop", "aivis")
def _(c):
    zm = c.need("aivis.kModZocMove")
    inst = {c.need(k) for k in ("fn.order_veh", "fn.mod_battle_fight_2", "fn.action_airdrop")}
    xs = [f for f in set(c.caller_fns(zm)) if f not in inst]
    fn = c.one(xs, "a caller of zoc_move that is not a function Thinker installs")
    c.anchor("the one caller of zoc_move that Thinker does not install at an engine site (move.cpp allow_airdrop)")
    hp = c.need("aivis.kHasPact")
    c.check(len(c.calls_in(fn, hp)) == 2 and VA_VEHS in c.eng_cells(fn), "it asks has_pact twice (territory, then "
            "each unit on the tile) and walks Vehs")
    return fn


@recipe("aivis.kSiteAirdropPact", "aivis")
def _(c):
    fn, hp = c.need("fn.allow_airdrop"), c.need("aivis.kHasPact")
    out = []
    for s in c.calls_in(fn, hp):
        try:
            d = c.arg_value_def(s, 1)
        except Fail:
            continue
        m = re.fullmatch(rf"eax, byte ptr \[(e[a-z]{{2}}) \+ 0x{VEH_FACTION:x}\]", d.ops) if d.mnem == "movzx" else None
        if m:
            out.append((s, d.addr, m.group(1)))
    if len(out) != 1:
        raise Fail(f"has_pact calls in allow_airdrop with VEH.faction_id as the 2nd argument: {len(out)}")
    s, d, base = out[0]
    # the VEH pointer register: base = idx * 0x34 + Vehs
    a = c.reg_def(d, base)
    m0 = re.fullmatch(rf"add {base}, dword ptr \[(0x[0-9a-f]+)\]", c.text(a.addr))
    if not m0 or int(m0.group(1), 16) - c.im.base not in c.im.cells_holding(VA_VEHS, (".data", ".rdata")):
        raise Fail(f"the unit pointer is not Vehs + ... ({c.text(a.addr)})")
    a2 = c.reg_def(a.addr, base)
    m = re.fullmatch(rf"{base}, (e[a-z]{{2}}), 0x34", a2.ops) if a2.mnem == "imul" else None
    if not m:
        raise Fail(f"the unit pointer is not Vehs + index * 0x34 ({a2.mnem} {a2.ops})")
    c.got["_airdrop_witness"] = (a2.addr, m.group(1))
    c.anchor("allow_airdrop's has_pact call whose 2nd argument is Vehs[idx].faction_id")
    why = c.im.reg_kept(a2.addr, s, m.group(1))
    c.check(why is None and m.group(1) == "ebx", "the loop index (ebx, what the stub forwards) is not written between "
            "the index * 0x34 and the call", why or m.group(1))
    return s


@recipe("aivis.kAirdropPactWitness", "aivis")
def _(c):
    c.need("aivis.kSiteAirdropPact")
    w, reg = c.got["_airdrop_witness"]
    c.anchor("the reaching `imul eax, <idx>, 0x34` that forms the unit pointer")
    c.derived("aivis.kSiteAirdropPact")
    return w


@recipe("aivis.kAirdropPactWitnessBytes", "aivis")
def _(c):
    w = c.need("aivis.kAirdropPactWitness")
    c.anchor("the witness's bytes")
    c.derived("aivis.kAirdropPactWitness")
    return c.span(w, 1)


@recipe("aivis.kThinkerAirdrop", "aivis")
def _(c):
    fn = c.need("fn.action_airdrop")
    c.anchor("= fn.action_airdrop, entry-detoured")
    c.entry_cover(fn, ("action_airdrop",), installed_at=(0x4CC360,))
    c.arity(fn, 4, ("action_airdrop",))
    return fn


@recipe("aivis.kThinkerAirdropDetourLen", "aivis")
def _(c):
    fn = c.need("fn.action_airdrop")
    n, pat = c.detour(fn)
    c.lens["aivis.kThinkerAirdropDetourLen"] = c.detour_lens(fn)
    c.anchor(f"action_airdrop's entry: the shortest run of whole, movable instructions of at least {MIN_DETOUR} bytes")
    c.derived("fn.action_airdrop")
    c.got["_airdrop_pat"] = pat
    return n


@recipe("aivis.imm.kThinkerAirdrop", "aivis")
def _(c):
    fn = c.need("fn.action_airdrop")
    n = c.need("aivis.kThinkerAirdropDetourLen")
    rel = [r for r in range(fn - 3, fn + n) if r in c.im.relocs and r + 4 > fn]
    c.anchor("the relocated operand inside action_airdrop's detour, if any (uimod range-checks it)")
    if not rel:
        raise Absent("no relocated operand in the copied bytes")
    c.check(len(rel) == 1 and fn <= rel[0] and rel[0] + 4 <= fn + n and c.im.in_text(fn) and
            c.im.base <= c.im.u32(rel[0]) < c.im.base + c.im.size_of_image,
            "one relocated operand, wholly inside the copied bytes, pointing into thinker.dll", str([_hx(r) for r in rel]))
    return rel[0] - fn


@recipe("aivis.kThinkerAirdropPrologue", "aivis")
def _(c):
    c.need("aivis.kThinkerAirdropDetourLen")
    c.anchor("the detoured bytes plus the next instruction (relocated bytes as ??)")
    c.derived("aivis.kThinkerAirdropDetourLen")
    return c.got["_airdrop_pat"]


# ---- the single-player attack flags under Thinker (group aivis.attackflags; owner 2026-12-24) ----------------------
# Thinker's mod_enemy_veh (veh_turn.cpp) replaces the engine's enemy_veh and keeps its network-only store
# `if (*MultiplayerActive) *VehAttackFlags = 3;`: after a load in a fresh process the flags are 0, so the first
# automated attack is not fought (mod_battle_fight_2's `!(*VehAttackFlags & 2)` return) and the unit loses its turn
# (harness run 2026-12-24). uimod's entry detour stores the 3 in single player too, as
# its base-game fix (patches.yaml enemy_veh_attack_flags) does for the engine's enemy_veh.
@recipe("fn.mod_enemy_veh", "aivis.attackflags")
def _(c):
    return c.installed(0x579703, also=(0x513F08,))


def _enemy_veh_net_store(c, fn: int) -> int:
    """The address of mod_enemy_veh's `mov dword ptr [r], 3` through the VehAttackFlags cell, checked to be reached
    only past a `je` on the value read through the MultiplayerActive cell (the release source's network-only store)."""
    vaf, mpa = c.need("cell.VehAttackFlags"), c.need("cell.MultiplayerActive")
    ins = list(c.body(fn))
    stores = []
    for i, x in enumerate(ins):
        m = re.fullmatch(r"dword ptr \[(e[a-z]{2})\], 3", x.ops) if x.mnem == "mov" else None
        if m:
            d = c.reg_def(x.addr, m.group(1))
            if c.text(d.addr) == f"mov {m.group(1)}, dword ptr [0x{c.im.base + vaf:x}]":
                stores.append(x.addr)
    st = c.one(stores, "stores of 3 through the VehAttackFlags cell in mod_enemy_veh")
    # the guard: a `je` past the store, whose flags come from `test r, r` on the MultiplayerActive value
    guard = None
    for i, x in enumerate(ins):
        if x.addr >= st:
            break
        if x.mnem == "je" and x.ops.startswith("0x") and int(x.ops, 16) > st and i >= 2:
            t, ld = ins[i - 1], None
            if t.mnem == "test":
                r = t.ops.split(", ")[0]
                d = c.reg_def(t.addr, r)
                if re.fullmatch(rf"{r}, dword ptr \[e[a-z]{{2}}\]", d.ops) and d.mnem == "mov":
                    p = c.reg_def(d.addr, re.search(r"\[(e[a-z]{2})\]", d.ops).group(1))
                    ld = c.text(p.addr)
            if ld == f"mov {ld.split(',')[0].split()[1]}, dword ptr [0x{c.im.base + mpa:x}]" if ld else False:
                guard = x.addr
    c.check(guard is not None, "the store is skipped by a `je` on *MultiplayerActive (`test r, r` on the value read "
            "through its cell): mod_enemy_veh sets the flags in a network game only, the bug uimod's detour completes")
    return st


#: Engine functions holding a call of battle_fight / battle_fight_2 that runs under Thinker outside mod_enemy_veh, each
#: with why the detour need not come first there (the attack flags' engine census, _attack_cover).
ATTACK_ENGINE_NAMED = {
    0x534400: ("NetDaemon_process_message", "a network game's message handler, which runs a peer's fight: a network "
               "game only, where Thinker's own mod_enemy_veh store has the flags at 3"),
    0x511BB0: ("Console_give_hints", "the hint query enemy_move(-1 - veh) of the unit's order loop (Thinker's own "
               "Console_veh_turn calls it as the engine's did). A static walk of the clean exe's enemy_move (round-9 "
               "review): a negative id sets the query flag [ebp-0x6C] (0x56B5F5-0x56B604), and every query path "
               "leaves before any battle_fight, air_power or action_destroy call; the one fight-capable call it can "
               "reach, alien_move at 0x56B65E, comes before the flag test and only for a faction-0 native unit that is "
               "not network-local, and hints are for the human's own units, never faction 0"),
}
#: Thinker functions outside mod_enemy_veh's coverage that call mod_battle_fight / mod_battle_fight_2, each with the
#: release source's fact that makes the flags theirs (the attack flags' DLL census, _attack_cover).
ATTACK_DLL_NAMED = {
    "order_veh": ("fn.order_veh", r"\*VehAttackFlags\s*=\s*flag\s*;", "sets the flags from its argument "
                  "(`*VehAttackFlags = flag;`)"),
    "action_arty": ("fn.action_arty", r"\*VehAttackFlags\s*=\s*3\s*;", "sets 3 before its fight "
                    "(`*VehAttackFlags = 3;`)"),
    "action_destroy": ("fn.action_destroy", None, "its one fight is fix 3's counter-battery duel, which uimod's "
                       "WrapDuelFightT runs with the flags at 2"),
    "mod_battle_fight": ("fn.mod_battle_fight", None, "mod_battle_fight_2's one caller is mod_battle_fight, whose "
                         "own callers are this census"),
}


#: padding the engine census skips at a chunk's end (`lea esi, [esi]` and the like)
_PAD_LITE = re.compile(r"^(lea (e[a-z]{2}), \[\2(?: \+ 0)?\]|mov (e[a-z]{2}), \3|xchg ax, ax)$")


def _install_store(c, a: int, g: int) -> int | None:
    """The engine site when the instruction at a is the function argument of one of patch_setup's install pairs that
    installs g (`mov dword ptr [esp + 4], g` with `mov dword ptr [esp], <site>` within eight instructions), else None."""
    x = c.im.insn_at(a)
    if x is None or x.mnem != "mov" or x.ops != f"dword ptr [esp + 4], 0x{c.im.base + g:x}":
        return None
    i = c.im.index_of(a)
    for y in c.im.insns[max(0, i - 8):i + 9]:
        m = re.fullmatch(r"dword ptr \[esp\], (0x[0-9a-f]+)", y.ops) if y.mnem == "mov" else None
        if m and g in {f for f, _k in c.im.install_list.get(int(m.group(1), 16), [])}:
            return int(m.group(1), 16)
    return None


def _addr_refs(c, g: int) -> list[int]:
    """Every place thinker.dll holds g's address: relocated dwords in code (the instruction) and in data (the dword)."""
    if not hasattr(c, "_data_ptrs"):
        c._data_ptrs = collections.defaultdict(list)
        for r in c.im.relocs:
            if not c.im.in_text(r):
                c._data_ptrs[c.im.u32(r) - c.im.base].append(r)
    return sorted(set(c.im.dll_refs.get(g, [])) | set(c._data_ptrs.get(g, [])))


def _engine_fight_census(c, inside) -> list[str]:
    """The engine's calls of battle_fight / battle_fight_2 that can run under this release outside mod_enemy_veh:
    what no rule accounts for ([] when everything does). NOT part of the re-pin (a pinned build resolves without
    reading the game folder, and its table file says so): test_thinker_resolve.py runs it on the clean exe for the
    pinned build (test_the_pins_engine_fights_are_accounted_for). `inside(rva)`: thinker.dll code inside
    mod_enemy_veh's coverage."""
    return _engine_verdict(c, _engine_graph(c), inside)


#: chunks the graph does not walk past (their own facts are recorded): ATTACK_ENGINE_NAMED as written, fixed at import so
#: one cached graph serves a verdict with any name list
_ENGINE_WALK_STOP = frozenset(ATTACK_ENGINE_NAMED)
_ENGINE_GRAPH: dict = {}
_EXE_CODE_REFS: dict = {}


def _direct_target(mn: str, op: str) -> int | None:
    """The target of a direct call / jmp / jcc (capstone text), else None."""
    if (mn == "call" or mn.startswith("j")) and op.startswith("0x") and "[" not in op:
        return int(op, 16)
    return None


def _exe_decode(code, keep: bool = True) -> dict:
    """The exe's .text decoded in step: a linear sweep, then a restart at every direct call / jump target whose own
    site is an instruction of the decode and that the sweep did not land on (a sweep out of step after data or
    padding), each run until it meets the decode again, every sweep instruction it overlaps dropped (with the targets
    those gave). From the result: `calls` / `jumps` (target -> sites of the E8 calls / the direct jmp and jcc, every
    form), `starts` (the E8 targets, sorted: the census's chunk starts -- an E8 byte that is no instruction of the
    decode starts nothing), `refs` (every number an instruction holds as an operand but a direct target: value ->
    [(insn, text)], `rkeys` sorted), `size` (offset from .text -> the length of the instruction starting there, 0
    if none), `restarts` (how many). One decode per exe (~3 s, kept; `keep=False`: a test's changed copy, not
    kept)."""
    import capstone
    key = id(code)
    if keep and key in _EXE_CODE_REFS:
        return _EXE_CODE_REFS[key][1]
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    buf, lo, hi = code.code, code.lo, code.hi
    size = bytearray(len(buf))
    info: dict[int, tuple[str, str]] = {}

    def put(a, sz, mn, op):
        size[a - lo] = sz
        if "0x" in op:
            info[a] = (mn, op)

    def drop(a):
        size[a - lo] = 0
        info.pop(a, None)

    pos = 0
    while pos < len(buf):
        last = pos
        for a, sz, mn, op in md.disasm_lite(buf[pos:], lo + pos):
            put(a, sz, mn, op)
            last = a - lo + sz
        pos = last + 1 if last == pos else last
    # switch tables (`jmp dword ptr [reg*4 + T]`): their dwords are data -- the sweep's instructions in them dropped
    # (with the targets those gave) -- and their entries are code targets to restart at
    tables = []
    for a, (mn, op) in list(info.items()):
        m = re.fullmatch(r"dword ptr \[e[a-z]{2}\*4 \+ (0x[0-9a-f]+)\]", op) if mn == "jmp" else None
        if m and lo <= int(m.group(1), 16) < hi and size[a - lo]:
            t0 = int(m.group(1), 16)
            k = 0
            while k < 256 and t0 + 4 * k + 4 <= hi and lo <= struct.unpack_from("<I", buf, t0 + 4 * k - lo)[0] < hi:
                k += 1
            if k:
                tables.append((t0, t0 + 4 * k, a))
    for t0, t1, _a in tables:
        for q in range(max(lo, t0 - 15), t1):
            if size[q - lo] and q + size[q - lo] > t0:
                drop(q)
    data = bytearray(len(buf))
    for t0, t1, _a in tables:
        data[t0 - lo:t1 - lo] = b"\x01" * (t1 - t0)
    todo = [(t, a) for a, (mn, op) in info.items() if (t := _direct_target(mn, op)) is not None and lo <= t < hi]
    todo += [(struct.unpack_from("<I", buf, q - lo)[0], a) for t0, t1, a in tables for q in range(t0, t1, 4)]
    restarts = 0
    while todo:
        t, src = todo.pop()
        if not size[src - lo] or size[t - lo] or data[t - lo]:
            continue
        restarts += 1
        p = t
        while p < hi and not data[p - lo] and (p == t or not size[p - lo]):
            x = next(md.disasm_lite(buf[p - lo:p - lo + 16], p, 1), None)
            if x is None:
                break
            a, sz, mn, op = x
            for q in range(max(lo, p - 15), p):
                if size[q - lo] and q + size[q - lo] > p:
                    drop(q)
            for q in range(p + 1, min(hi, p + sz)):
                if size[q - lo]:
                    drop(q)
            put(a, sz, mn, op)
            t2 = _direct_target(mn, op)
            if t2 is not None and lo <= t2 < hi:
                todo.append((t2, a))
            p += sz
    calls: dict[int, list[int]] = collections.defaultdict(list)
    jumps: dict[int, list[int]] = collections.defaultdict(list)
    refs: dict[int, list[tuple[int, str]]] = collections.defaultdict(list)
    for a, (mn, op) in info.items():
        t = _direct_target(mn, op)
        if t is not None:
            if lo <= t < hi:
                (calls if mn == "call" and buf[a - lo] == 0xE8 else jumps)[t].append(a)
            continue
        for h in re.findall(r"0x[0-9a-f]+", op):
            v = int(h, 16)
            if lo <= v < hi:
                refs[v].append((a, f"{mn} {op}"))
    d = {"calls": calls, "jumps": jumps, "starts": sorted(calls), "refs": refs, "rkeys": sorted(refs), "size": size,
         "restarts": restarts}
    if keep:
        _EXE_CODE_REFS[key] = (code, d)     # (the index held, so its id is never another object's)
    return d


def _engine_graph(c, code=None) -> dict:
    """The engine side of the attack flags' census, from the clean exe and the release source alone (no thinker.dll
    fact: one graph per exe and source, kept). From each call of battle_fight / battle_fight_2, upward: a call in a
    body this release replaces is dead (engine_dead_sites) and ends there; otherwise its chunk -- from the nearest E8
    target at or before it to the next, E8 calls being instructions of the exe decoded in step (_exe_decode: a stray
    E8 byte inside another instruction or in data starts no chunk) -- is recorded with every way into it: its calls,
    the direct jumps (every form) into it from outside it, and falling through from the instruction that ends where
    it starts; each is walked the same way (a chunk in _ENGINE_WALK_STOP is recorded, its entries not walked). With
    each chunk: every dword in the file equal to its first byte, and every decoded code operand anywhere in .text
    that holds an address inside it (any byte), but its own switch table's `jmp [reg*4 + table]`. `code`: another
    exe's code index of the same layout (a test's changed copy; not kept)."""
    import bisect
    import capstone
    c.engine_dead_sites(())
    md5 = next(e["md5"] for e in c.game_files if e["what"] == "the clean engine exe")
    pracx = next(e["md5"] for e in c.game_files if e["what"] == "PRACX's clean DLL")
    key = (tuple(e["key"] for _s, e in c.source_files()), md5, pracx)
    if code is None and key in _ENGINE_GRAPH:
        return _ENGINE_GRAPH[key]
    keep = code is None
    code = _ENGINE[md5][1] if code is None else code
    dec = _exe_decode(code, keep)
    starts, calls, jumps, size = dec["starts"], dec["calls"], dec["jumps"], dec["size"]
    jts = sorted(jumps)
    rkeys, refs = dec["rkeys"], dec["refs"]
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)

    def chunk(va):
        k = bisect.bisect_right(starts, va) - 1
        return (starts[k] if k >= 0 else code.lo), (starts[k + 1] if k + 1 < len(starts) else code.hi)

    def falls_into(lo):
        # the decoded instruction that ends at lo (padding stepped over); None when it cannot fall through
        end = lo
        while True:
            q = next((q for q in range(end - 1, max(code.lo, end - 16) - 1, -1)
                      if size[q - code.lo] and q + size[q - code.lo] == end), None)
            if q is None:
                return None
            x = next(md.disasm_lite(code.code[q - code.lo:end - code.lo], q, 1))
            if x[2] in ("int3", "nop") or _PAD_LITE.match(f"{x[2]} {x[3]}"):
                end = q
                continue
            return None if x[2] in ("ret", "jmp") else q

    g = {"sinks": [], "chunks": {}, "dead": {}, "bad": [], "restarts": dec["restarts"]}

    def site(s: int) -> None:
        d = c.engine_dead_sites((s,))
        if d:
            g["dead"][s] = d[s]
            return
        lo, hi = chunk(s)
        if lo in g["chunks"]:
            return
        ent = [(t, "call") for t in calls.get(lo, [])]
        for t in jts[bisect.bisect_left(jts, lo):bisect.bisect_left(jts, hi)]:
            ent += [(s2, "jump") for s2 in jumps[t] if not lo <= s2 < hi]
        f = falls_into(lo)
        ent += [(f, "fall-through")] if f is not None else []
        own = []
        for v in rkeys[bisect.bisect_left(rkeys, lo):bisect.bisect_left(rkeys, hi)]:
            for a, text in refs[v]:
                m = re.search(r"\[e[a-z]{2}\*4 \+ (0x[0-9a-f]+)\]", text)
                if not (text.startswith("jmp ") and m and lo <= a < hi and int(m.group(1), 16) == v):
                    own.append((a, text))
        g["chunks"][lo] = {"hi": hi, "entries": sorted(set(ent)), "start_abs": code.abs_refs(lo), "code_refs": own}
        if lo in _ENGINE_WALK_STOP:
            return
        for s2, _k in g["chunks"][lo]["entries"]:
            site(s2)

    for target in (VA_BATTLE_FIGHT, VA_BATTLE_FIGHT_2):
        if code.abs_refs(target) or jumps.get(target):
            g["bad"].append(f"engine 0x{target:X} is jumped to or address-taken")
        for s in sorted(calls.get(target, [])):
            g["sinks"].append(s)
            site(s)
    if keep:
        _ENGINE_GRAPH[key] = g
    return g


def _thinker_engine_refs(c) -> tuple[list[int], dict[int, list[int]]]:
    """thinker.dll's dwords outside code that hold an engine code address (cells, tables): value -> [dword], sorted."""
    if not hasattr(c, "_eng_cells"):
        cells: dict[int, list[int]] = collections.defaultdict(list)
        for n, lo, hi in c.im.sections:
            if n in (".text", ".reloc", ".eh_fram", ".edata", ".idata"):
                continue
            for a in range(lo, hi - 3, 4):
                v = c.im.u32(a)
                if ENGINE_TEXT_LO <= v < ENGINE_TEXT_HI:
                    cells[v].append(a)
        c._eng_cells = (sorted(cells), cells)
    return c._eng_cells


def _patch_helpers(c) -> set[int]:
    """thinker.dll's patch helpers, measured: every function an install pair calls (write_call / write_jump) and every
    function those call (exit_fail, which the inlined write_bytes / write_byte paths report a failed compare to)."""
    if not hasattr(c, "_patch_helpers_set"):
        hs = set()
        for i, x in enumerate(c.im.insns):
            m = re.fullmatch(r"dword ptr \[esp\], (0x[0-9a-f]+)", x.ops) if x.mnem == "mov" else None
            if m and int(m.group(1), 16) in c.im.install_list:
                h = _next_call(c, i)
                if h is not None:
                    hs.add(h)
        c._patch_helpers_set = hs | {t for h in hs for t in c.callees(h)}
    return c._patch_helpers_set


def _next_call(c, i: int) -> int | None:
    """The target of the first E8 call within the eight instructions after insns[i], before any jump, return or other
    call; else None."""
    for y in c.im.insns[i + 1:i + 9]:
        if y.mnem == "call":
            return c.im.call_target(y.addr) if c.im.img[y.addr] == 0xE8 and y.size == 5 else None
        if y.mnem.startswith("j") or y.mnem == "ret":
            return None
    return None


def _patch_store(c, a: int) -> bool:
    """The instruction at a is a patch helper's site argument: `mov dword ptr [esp], <engine address>` followed,
    before any jump, return or other call, by an E8 call of a measured patch helper (_patch_helpers) -- a write to
    the engine (or its failure report), not a way into it."""
    x = c.im.insn_at(a)
    if x is None or x.mnem != "mov" or not re.fullmatch(r"dword ptr \[esp\], 0x[0-9a-f]+", x.ops):
        return False
    return _next_call(c, c.im.index_of(a)) in _patch_helpers(c)


def _engine_verdict(c, g: dict, inside) -> list[str]:
    """The graph judged for this thinker.dll: from each fight call, a dead call ends; an entry Thinker re-points (an
    install pair at that call) no longer enters its chunk (a fight call it re-points goes to Thinker's own function,
    which the DLL census counts); a chunk named in ATTACK_ENGINE_NAMED ends with its reason. Every other reached chunk
    must hold: no dword in the exe equal to its first byte, no decoded code operand holding an address inside it (any
    byte; a data dword inside it is not decidable without relocations, which terranx.exe has none of: on 5.6.2 the
    dwords equal to such addresses are strings and palette entries), and every reference thinker.dll makes to an
    address inside it -- a cell or table dword holding one, used in any form (`call [cell]`, `mov reg, [cell]`, an
    indexed read), or the address as an immediate -- from inside mod_enemy_veh's coverage, but a patch helper's site
    argument. A reached chunk the graph did not record (walked past a name the list no longer has) refuses."""
    import bisect
    bad = list(g["bad"])
    ckeys, cells = _thinker_engine_refs(c)
    ekeys = sorted(c.im.eng_refs)
    seen: set[int] = set()
    todo = [(s, True) for s in g["sinks"]]
    los = sorted(g["chunks"])
    while todo:
        s, sink = todo.pop()
        if not sink and s in c.im.install_list:
            continue
        if s in g["dead"]:
            continue
        k = bisect.bisect_right(los, s) - 1
        if k < 0 or not los[k] <= s < g["chunks"][los[k]]["hi"]:
            bad.append(f"engine 0x{s:X}: its chunk was not walked")
            continue
        lo = los[k]
        ch = g["chunks"][lo]
        if lo in ATTACK_ENGINE_NAMED or lo in seen:
            continue
        seen.add(lo)
        if ch["start_abs"]:
            bad.append(f"engine 0x{lo:X} is address-taken: dwords equal to it at {[_hx(a) for a in ch['start_abs']]}")
        if ch["code_refs"]:
            bad.append(f"engine 0x{lo:X}..0x{ch['hi']:X}: code takes an address inside it at "
                       f"{[f'0x{a:X} ({t})' for a, t in ch['code_refs'][:4]]}")
        use = []
        for v in ckeys[bisect.bisect_left(ckeys, lo):bisect.bisect_left(ckeys, ch["hi"])]:
            for cell in cells[v]:
                use += [(x, f"cell +{_hx(cell)} = 0x{v:X}") for x in c.im.dll_refs.get(cell, []) if not inside(x)]
        for v in ekeys[bisect.bisect_left(ekeys, lo):bisect.bisect_left(ekeys, ch["hi"])]:
            use += [(x, f"immediate 0x{v:X}") for x in c.im.eng_refs[v] if not inside(x) and not _patch_store(c, x)]
        if use:
            bad.append(f"thinker.dll refers to engine 0x{lo:X}..0x{ch['hi']:X} from outside the coverage: "
                       f"{[f'+{_hx(x)} ({w})' for x, w in use[:4]]}")
        todo += [(s2, False) for s2, _k in ch["entries"]]
    return bad


def _attack_sets(c, fn: int):
    """(mod_enemy_move's entry, mod_battle_fight, mod_battle_fight_2, mod_enemy_move's body functions, its fighting
    callees, the code that enters them -- mod_enemy_veh and the body --, the whole coverage), each function by its
    extent (_attack_cover)."""
    me, bf, bf2 = c.need("fn.mod_enemy_move"), c.need("fn.mod_battle_fight"), c.need("fn.mod_battle_fight_2")
    body_fns = {me} | {c.im.call_target(a) for a in c.extent(me) if c.im.img[a] == 0xE8 and c.insn(a).size == 5}
    # (callees by extent: a call in a .cold part of the body counts, and nothing in another function's range does)
    called = {c.im.call_target(a) for b in body_fns for a in c.extent(b) if c.im.img[a] == 0xE8 and c.insn(a).size == 5}
    cms = sorted({f for f in called if f is not None and c.im.in_text(f) and c.calls_in_extent(f, bf)})
    enter = set(c.extent(fn)).union(*(c.extent(b) for b in body_fns))
    cover = enter.union(*(c.extent(f) for f in cms))
    return me, bf, bf2, body_fns, cms, enter, cover


def _attack_cover(c, fn: int) -> None:
    """mod_enemy_veh's entry comes before every automated fight in thinker.dll, and every other fight sets its own
    flags. Each rule is its own check (the mutation tests name which one fired)."""
    bodies = c.source_fn_bodies()
    # source: the engine fallback (enemy_move -> battle_fight) and Thinker's own combat_move (its artillery branch
    # calls mod_battle_fight from inside thinker.dll; harness 2026-12-24) both run inside mod_enemy_move, which only
    # mod_enemy_veh calls
    calls_of = {f: sorted(k for k, v in bodies.items() if re.search(rf"\b{f}\s*\(", v)) for f in ("mod_enemy_move", "combat_move")}
    c.check(calls_of == {"mod_enemy_move": ["mod_enemy_veh"], "combat_move": ["mod_enemy_move"]},
            "the release source: only mod_enemy_veh calls mod_enemy_move, and only mod_enemy_move calls combat_move",
            str(calls_of))
    fighters = sorted(k for k in bodies if re.search(rf"\b{k}\s*\(", bodies.get("mod_enemy_move", "")) and
                      re.search(r"\bmod_battle_fight\s*\(", bodies[k]))
    c.check("combat_move" in fighters, "the release source: combat_move is one of mod_enemy_move's callees that "
            "call mod_battle_fight", str(fighters))
    # the binary. GCC splits mod_enemy_move: its installed entry (engine 0x579362, in enemy_veh, whose two callers
    # Thinker re-points to mod_enemy_veh) calls a body that mod_enemy_veh also calls directly. Its body B = the entry
    # and the functions it calls; the fighters = the functions called from B that call mod_battle_fight directly, as
    # many as the source's (combat_move, and mod_alien_move, whose engine install 0x56B65E is in engine enemy_move,
    # reached only through mod_enemy_move's fallback cell or the hint query: the engine census). Every function is
    # its extent: by control flow from its entry, .cold parts included.
    me, bf, bf2, body_fns, cms, enter, cover = _attack_sets(c, fn)
    c.check(not c.im.callers(me), "the binary: nothing calls mod_enemy_move's entry (its engine install alone reaches "
            "it)", str([_hx(s) for s in c.im.callers(me)]))
    c.check(len(cms) == len(fighters), f"the binary: as many functions called from mod_enemy_move's body call "
            f"mod_battle_fight as the source's {len(fighters)} ({', '.join(fighters)})", str([_hx(f) for f in cms]))
    stray = {_hx(f): [_hx(s) for s in c.im.callers(f) if s not in enter] for f in sorted(body_fns) + cms}
    c.check(not any(stray.values()), "the binary: every call of mod_enemy_move's body and of its fighting callees "
            "comes from mod_enemy_veh or that body", str(stray))
    guarded = sorted({fn} | body_fns | set(cms))
    jumps = {_hx(g): [_hx(s) for s in c.im.jumps.get(g, []) if s not in c.extent(g)] for g in guarded}
    c.check(not any(jumps.values()), "the binary: no jump reaches mod_enemy_veh, mod_enemy_move's entry or body or "
            "its fighting callees from outside their own code (a tail call would bypass the entry)", str(jumps))
    taken = {_hx(g): [_hx(a) for a in _addr_refs(c, g) if _install_store(c, a, g) is None] for g in guarded}
    c.check(not any(taken.values()), "the binary: no address of mod_enemy_veh, mod_enemy_move's entry or body or its "
            "fighting callees is held anywhere in thinker.dll but patch_setup's install pairs", str(taken))
    # every other fight in thinker.dll sets its own flags
    named = {}
    for nm, (key, rx, why) in ATTACK_DLL_NAMED.items():
        f = c.need(key)
        if rx is not None:
            c.check(re.search(rx, bodies.get(nm, "")) is not None, f"the release source: {nm} {why}")
        named[nm] = set(c.extent(f))
    ad_calls = c.calls_in_extent(c.need("fn.action_destroy"), bf)
    c.check(len(re.findall(r"\bmod_battle_fight\s*\(", bodies.get("action_destroy", ""))) == 1 and len(ad_calls) == 1,
            "action_destroy makes one mod_battle_fight call, in the release source and in the binary (fix 3's duel)",
            str([_hx(a) for a in ad_calls]))
    unknown = []
    for sink, ok in ((bf, ATTACK_DLL_NAMED.keys() - {"mod_battle_fight"}), (bf2, {"mod_battle_fight"})):
        for s in sorted(set(c.im.callers(sink)) | set(c.im.jumps.get(sink, []))):
            if s not in cover and not any(s in named[n] for n in ok):
                unknown.append(_hx(s))
        unknown += [f"address at {_hx(a)}" for a in _addr_refs(c, sink) if _install_store(c, a, sink) is None]
    c.check(not unknown, "the binary: every call of mod_battle_fight and mod_battle_fight_2 in thinker.dll is inside "
            "mod_enemy_veh's coverage or in a function that sets its own flags (" +
            "; ".join(f"{n}: {w}" for n, (_k, _r, w) in ATTACK_DLL_NAMED.items()) + ")", str(unknown))
    # the engine's own battle_fight / battle_fight_2 calls are not measured here: that needs the clean exe, and a
    # pinned build resolves without reading the game folder. _engine_fight_census walks them (a test runs it).
    c.checks.append("the engine's own battle_fight / battle_fight_2 calls are not measured by the re-pin (it reads no "
                    "game file): test_the_pins_engine_fights_are_accounted_for walks them on the clean exe for the pinned build "
                    "(_engine_fight_census; named: " + "; ".join(n for n, _w in ATTACK_ENGINE_NAMED.values()) + ")")


@recipe("aivis.kModEnemyVeh", "aivis.attackflags")
def _(c):
    fn = c.need("fn.mod_enemy_veh")
    body = c.source_fn_bodies().get("mod_enemy_veh", "")
    c.anchor("= fn.mod_enemy_veh, entry-detoured; the release source stores VehAttackFlags = 3 in a network game only")
    c.check(re.search(r"if\s*\(\s*\*MultiplayerActive\s*\)\s*\{\s*\*VehAttackFlags\s*=\s*3\s*;\s*\}", body)
            is not None and len(re.findall(r"\*VehAttackFlags\s*=", body)) == 1,
            "the release source: mod_enemy_veh's one VehAttackFlags store is `if (*MultiplayerActive) { "
            "*VehAttackFlags = 3; }`")
    _enemy_veh_net_store(c, fn)
    _attack_cover(c, fn)
    c.entry_cover(fn, ("mod_enemy_veh",), installed_at=(0x579703, 0x513F08))
    c.arity(fn, 1, ("mod_enemy_veh",))
    return fn


@recipe("aivis.kModEnemyVehDetourLen", "aivis.attackflags")
def _(c):
    fn = c.need("aivis.kModEnemyVeh")
    n, pat = c.detour(fn)
    c.lens["aivis.kModEnemyVehDetourLen"] = c.detour_lens(fn)
    c.anchor(f"mod_enemy_veh's entry: the shortest run of whole, movable instructions of at least {MIN_DETOUR} bytes")
    c.derived("aivis.kModEnemyVeh")
    c.got["_enemy_veh_pat"] = pat
    rel = [r for r in range(fn - 3, fn + n) if r in c.im.relocs and r + 4 > fn]
    c.check(not rel, "no relocated operand in the copied bytes (the trampoline copies them as they are)",
            str([_hx(r) for r in rel]))
    return n


@recipe("aivis.kModEnemyVehPrologue", "aivis.attackflags")
def _(c):
    c.need("aivis.kModEnemyVehDetourLen")
    c.anchor("the detoured bytes plus the next instruction (relocated bytes as ??)")
    c.derived("aivis.kModEnemyVehDetourLen")
    return c.got["_enemy_veh_pat"]


# ---- mod_enemy_move / mod_battle_fight ---------------------------------------------------------------------------
@recipe("aivis.kModEnemyMove", "aivis")
def _(c):
    c.anchor("= fn.mod_enemy_move")
    c.derived("fn.mod_enemy_move")
    return c.need("fn.mod_enemy_move")


@recipe("aivis.kModBattleFight", "aivis")
def _(c):
    c.anchor("= fn.mod_battle_fight")
    c.derived("fn.mod_battle_fight")
    return c.need("fn.mod_battle_fight")


def _rebalance_ok(c, call: TI.Insn, sub: TI.Insn) -> bool:
    """`sub esp, N` right after a call re-balances a callee-clean (thiscall) call only when N is what the callee
    pops: the callee's own `ret N` for a call into thinker.dll, else the number of stack arguments the call site
    stored (N / 4 of them)."""
    m = re.fullmatch(r"esp, (0x[0-9a-f]+|\d+)", sub.ops)
    if not m:
        return False
    n = int(m.group(1), 0)
    t = c.im.call_target(call.addr)
    if t is not None and c.im.in_text(t):
        rets = {x.ops for x in c.im.func_insns(t) if x.mnem == "ret"}
        return rets == {_disp(n) if n >= 10 else str(n)} or rets == {f"0x{n:x}"}
    stored = {k for k in range(8) if _arg_or_none(c, call.addr, k) is not None}
    return stored == set(range(n // 4)) and n % 4 == 0


def _veh_index_source(c, at: int, reg: str):
    """Follow a VEH pointer register back to `Vehs + index * 0x34` and return where the index comes from: an ebp slot
    displacement, "arg0" (the entry's first-parameter load), or None."""
    vehs = set(c.im.cells_holding(VA_VEHS, (".data", ".rdata")))
    for _ in range(6):
        d = c.reg_def(at, reg)
        t = c.text(d.addr)
        m = re.fullmatch(rf"mov {reg}, (e[a-z]{{2}})", t)
        if m:
            at, reg = d.addr, m.group(1)
            continue
        m = re.fullmatch(rf"add {reg}, dword ptr \[(0x[0-9a-f]+)\]", t)
        if not m or int(m.group(1), 16) - c.im.base not in vehs:
            return None
        d2 = c.reg_def(d.addr, reg)
        m2 = re.fullmatch(rf"imul {reg}, (.+), 0x34", c.text(d2.addr))
        if not m2:
            return None
        srcop = m2.group(1)
        if srcop.startswith("dword ptr [ebp - "):
            return _ops_disp(srcop)
        if re.fullmatch(r"e[a-z]{2}", srcop):
            d3 = c.reg_def(d2.addr, srcop)
            t3 = c.text(d3.addr)
            if t3.startswith(f"mov {srcop}, dword ptr [ebp - "):
                return _ops_disp(t3)
            if t3 == f"mov {srcop}, dword ptr [ecx]":
                return "arg0"
        return None
    return None


def _text_writers(c) -> dict[int, str]:
    """Every engine text writer: the release source's engine.cpp Buffer_* functions named *write* or *wrap*, plus the
    built-in list (so a source without engine.cpp still has the known ones)."""
    out = {v: "Buffer_write_*" for v in TEXT_WRITERS}
    eng = Path(c.src) / "engine.cpp" if c.src else None
    if eng is not None and eng.exists():
        t = eng.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r"\b(Buffer_\w*(?:write|wrap)\w*)\s*=\s*\(\w+\)\s*(0x[0-9A-Fa-f]+)", t):
            out[int(m.group(2), 16)] = m.group(1)
    return out


def _text_closure_drawers(c, painter: int, limit: int = 4000) -> list[str]:
    """Functions reachable from a painter (E8 calls, tail jumps to other entries, `jmp [data cell]` thunks; an
    import thunk ends the walk) that call an engine text writer -- other than the painter's own two listed writers.
    A function whose control-flow extent cannot be built is scanned by its address range instead."""
    W = _text_writers(c)
    listed = {VA_WRITE_L3, VA_WRITE_RIGHT_L5}
    seen, todo, out = {painter}, [painter], []
    while todo and len(seen) < limit:
        f = todo.pop()
        first = c.insn(f)
        m = re.fullmatch(r"dword ptr \[(0x[0-9a-f]+)\]", first.ops) if first.mnem == "jmp" else None
        if m:                                              # a thunk through a cell
            cell = int(m.group(1), 16) - c.im.base
            if c.im.section_of(cell) == ".idata":
                continue                                   # a system DLL import
            v = c.im.u32(cell)
            if v in W:
                out.append(f"{_hx(f)} jumps to {W[v]}")
            elif c.im.in_text(v - c.im.base) and v - c.im.base not in seen:
                seen.add(v - c.im.base)
                todo.append(v - c.im.base)
            continue
        try:
            insns = [c.insn(a) for a in c.extent(f)]
        except Fail:
            insns = c.im.func_insns(f)                     # opaque (runtime dispatch): its address range
        for x in insns:
            a = x.addr
            cc = c.im.cell_of_call(a)
            if cc is None and x.mnem == "jmp":
                mm = re.fullmatch(r"dword ptr \[(0x[0-9a-f]+)\]", x.ops)
                cc = int(mm.group(1), 16) - c.im.base if mm else None
            if cc is not None and c.im.section_of(cc) in (".data", ".rdata"):
                v = c.im.u32(cc)
                if v in W and not (f == painter and v in listed):
                    out.append(f"{_hx(f)} calls {W[v]} at {_hx(a)}")
            for v in TI._engine_imms(x.ops):
                if v in W and not (f == painter and v in listed):
                    out.append(f"{_hx(f)} names {W[v]} at {_hx(a)}")
            t = None
            if c.im.img[a] == 0xE8 and x.size == 5:
                t = c.im.call_target(a)
            elif x.mnem == "jmp" and x.ops.startswith("0x") and int(x.ops, 16) in c.im.entries:
                t = int(x.ops, 16)
            if t is not None and c.im.in_text(t) and t not in seen:
                seen.add(t)
                todo.append(t)
    if todo:
        out.append(f"call graph larger than {limit} functions")
    return out


def _bool_store(c, d: int) -> bool:
    """`mov [slot], reg` where reg is a 0/1 flag: `setcc r8 ; movzx reg, r8` (combat_type = a < b)."""
    m = re.fullmatch(r"mov dword ptr \[ebp - 0x[0-9a-f]+\], (e[a-z]{2})", c.text(d))
    if not m:
        return False
    z = c.reg_def(d, m.group(1))
    return z.mnem == "movzx" and re.fullmatch(rf"{m.group(1)}, [a-d]l", z.ops) is not None and \
        c.im.back(z.addr, 1)[0].mnem.startswith("set")


def _strip_cpp(t: str) -> str:
    """C++ with comments removed and string / char literals emptied, in ONE left-to-right pass (a `//` inside a string
    is not a comment, a quote inside a comment is not a string). Newlines are kept, so line-based passes still work."""
    out, i, n = [], 0, len(t)
    while i < n:
        c = t[i]
        if c == "/" and t.startswith("//", i):
            j = t.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == "/" and t.startswith("/*", i):
            j = t.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(" " + "\n" * t.count("\n", i, j))
            i = j
            continue
        if c == "'" and 0 < i < n - 1 and t[i - 1].isalnum() and t[i + 1].isalnum() and not t[i - 1].isspace() \
                and re.match(r"[0-9A-Fa-fxX]", t[i - 1]) and re.match(r"[0-9A-Fa-f]", t[i + 1]):
            out.append(c)                               # a digit separator (1'000), not a char literal
            i += 1
            continue
        if c in "\"'":
            j = i + 1
            while j < n and t[j] != c and t[j] != "\n":
                j += 2 if t[j] == "\\" else 1
            out.append(c + c)
            i = j + 1 if j < n and t[j] == c else j
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _strip_debug_calls(t: str) -> str:
    """Remove the argument lists of debug(), debugw(), debug_ver() and flushlog(): main.h defines them as nothing in
    a release build, so a call inside them is not a call site."""
    out, i = [], 0
    for m in re.finditer(r"\b(?:debug|debugw|debug_ver|flushlog)\s*\(", t):
        if m.start() < i:
            continue
        out.append(t[i:m.end()])
        depth, j = 1, m.end()
        while j < len(t) and depth:
            depth += {"(": 1, ")": -1}.get(t[j], 0)
            j += 1
        out.append(")")
        i = j
    out.append(t[i:])
    return "".join(out)


def _release_lines(lines: list[str]) -> list[str]:
    """Drop the lines a release build does not compile: `#if 0` and `#ifdef BUILD_DEBUG` / `#if DEBUG` blocks (their
    #else part is kept); other conditionals are kept whole."""
    out, stack = [], []          # per open conditional: True = disabled here, False = enabled, None = unknown (kept)
    for ln in lines:
        t = ln.strip()
        if re.match(r"#\s*if(def|ndef)?\b", t):
            if re.fullmatch(r"#\s*(if\s+0|ifdef\s+BUILD_DEBUG|if\s+DEBUG|if\s+defined\(BUILD_DEBUG\))\s*", t):
                stack.append(True)            # a debug-only block
            elif re.fullmatch(r"#\s*ifndef\s+BUILD_DEBUG\s*", t):
                stack.append(False)           # release code; its #else is debug-only
            else:
                stack.append(None)            # unknown: kept whole
            continue
        if re.match(r"#\s*else\b", t) and stack:
            if stack[-1] is not None:
                stack[-1] = not stack[-1]
            continue
        if re.match(r"#\s*endif\b", t) and stack:
            stack.pop()
            continue
        if not any(x is True for x in stack):
            out.append(ln)
    return out


def _arg_or_none(c, call: int, k: int):
    try:
        return c.arg_def(call, k)
    except Fail:
        return None


def _frame_arg0(c, fn: int) -> int:
    """esp-relative offset of argument 0 inside a frameless GCC function: pushes + sub esp."""
    n = 0
    for x in c.im.walk(fn, 8):
        if x.mnem == "push":
            n += 4
        elif x.mnem == "sub" and x.ops.startswith("esp, "):
            return n + int(x.ops.split(", ")[1], 16) + 4
        else:
            break
    raise Fail(f"+{_hx(fn)}: not a frameless push/sub prologue")


@recipe("aivis.kSitePillageFight", "aivis.pillage")
def _(c):
    ad, bf = c.need("fn.action_destroy"), c.need("fn.mod_battle_fight")
    s = c.one(c.calls_in_extent(ad, bf), "mod_battle_fight calls in action_destroy (by control flow, cold parts too)")
    c.anchor("action_destroy's one mod_battle_fight call (the counter-battery duel of a bombardment)")
    a2, a3 = c.arg_def(s, 2), c.arg_def(s, 3)
    c.check(a2.ops.endswith(", 1") and a3.ops.endswith(", 1"), "arguments 2 and 3 are the constants 1, 1 "
            "(veh_action.cpp mod_battle_fight(veh_id, i, 1, 1, 0))")
    return s


@recipe("aivis.kPillageWitness", "aivis.pillage")
def _(c):
    s, ad = c.need("aivis.kSitePillageFight"), c.need("fn.action_destroy")
    d = c.arg_value_def(s, 0)
    off = _frame_arg0(c, ad)
    c.anchor("the reaching definition of the call's 1st argument (the firer)")
    c.check(d.text if False else c.text(d.addr) == f"mov eax, dword ptr [esp + 0x{off:x}]",
            f"it loads action_destroy's own veh_id parameter ([esp+0x{off:X}] in its frameless frame)", c.text(d.addr))
    return d.addr


@recipe("aivis.kPillageWitnessBytes", "aivis.pillage")
def _(c):
    w = c.need("aivis.kPillageWitness")
    c.anchor("the witness's bytes")
    c.derived("aivis.kPillageWitness")
    return c.span(w, 1)


# ---- fix 2: the bombard scan ------------------------------------------------------------------------------------
# Up to 5.6 action_destroy's counter-battery scan asks stack_check(stack, 15, owner, -1, -1) of every stack it finds,
# and fix 2 re-points that call. Thinker 5.6.1 replaced it with its own allow_defend_arty (veh_action.cpp, inlined into
# action_destroy), so from then on fix 2 re-points the scan's stack_fix call instead (aivis.kBombDefendCall, below):
# each build has exactly one of the two hooks, and the other's items are Absent, each by the release source AND the
# binary agreeing.
def _defend_scan(c) -> bool:
    """Is action_destroy's counter-battery scan 5.6.1's: allow_defend_arty decides (the release source)?"""
    return c.source_calls_in("action_destroy", "allow_defend_arty") > 0


def _type15_calls(c, ad: int) -> list[int]:
    out = []
    for x in c.body(ad):
        if c.im.img[x.addr] == 0xE8:
            try:
                a1 = c.arg_def(x.addr, 1)
            except Fail:
                continue
            if a1.ops == "dword ptr [esp + 4], 0xf":
                out.append(x.addr)
    return out


def _scan_call_absent(c) -> None:
    """Absent on a build whose scan is allow_defend_arty's: the source says so and the binary has no type-15 call."""
    if not _defend_scan(c):
        return
    ad = c.need("fn.action_destroy")
    n = _type15_calls(c, ad)
    c.anchor("the release source's action_destroy calls allow_defend_arty")
    c.check(not n, "the binary agrees: action_destroy makes no call whose 2nd argument is the constant 15",
            str([_hx(a) for a in n]))
    raise Absent("action_destroy's scan is allow_defend_arty's (5.6.1 on): no stack_check(.., 15, ..) call to "
                 "re-point; fix 2 re-points the scan's stack_fix call (aivis.kBombDefendCall)")


@recipe("aivis.kBombScanCall", "aivis.fix2")
def _(c):
    _scan_call_absent(c)
    ad = c.need("fn.action_destroy")
    s = c.one(_type15_calls(c, ad), "calls in action_destroy whose 2nd argument is the constant 15")
    c.anchor("action_destroy's call with 2nd argument 15 (stack_check(stack, 15, owner, -1, -1))")
    a3, a4 = c.arg_def(s, 3), c.arg_def(s, 4)
    c.check(a3.ops.endswith(", 0xffffffff") and a4.ops.endswith(", 0xffffffff"), "arguments 4 and 5 are -1, -1")
    return s


@recipe("aivis.kModStackCheck", "aivis.fix2")
def _(c):
    _scan_call_absent(c)
    s = c.need("aivis.kBombScanCall")
    fn = c.im.call_target(s)
    c.anchor("the callee of the bombard scan call (veh.cpp stack_check)")
    c.check(len(c.im.callers(fn)) >= 20 and VA_VEHS in c.eng_cells(fn), "a widely used helper (>= 20 callers) that "
            "walks Vehs")
    return fn


@recipe("w.bombScanArgs", "aivis.fix2")
def _(c):
    _scan_call_absent(c)
    s = c.need("aivis.kBombScanCall")
    first = c.arg_def(s, 2)            # mov [esp+8], edi -- whose edi load opens the run
    d = c.reg_def(first.addr, first.ops.split(", ")[1])
    run = c.im.walk(d.addr, 8)
    n = next(i for i, x in enumerate(run) if x.addr == s)
    c.anchor("the call's argument run, from the load of the owner argument to the call")
    c.check(all(x.mnem == "mov" for x in run[:n]), "straight-line moves only")
    return {"rva": d.addr, "bytes": c.span(d.addr, n)}


@recipe("aivis.StubBombardStackCheckT", "aivis.fix2")
def _(c):
    _scan_call_absent(c)
    ad = c.need("fn.action_destroy")
    off = _frame_arg0(c, ad)
    c.anchor("action_destroy's veh_id parameter seen from inside the stub (+4 for the return address)")
    w = c.need("aivis.kPillageWitness")
    c.check(c.text(w).endswith(f"[esp + 0x{off:x}]"), "the pillage witness loads the same slot")
    _destroy_esp_constant(c, ad, off)
    sc = c.need("aivis.kBombScanCall")
    n_args = len([k for k in range(8) if _arg_or_none(c, sc, k)])
    c.check(n_args == 5, "the scan call passes exactly five arguments (the stub forwards five)", str(n_args))
    return [f"esp+0x{off + 4:X}"] + ["esp+0x18"] * 5


def _destroy_esp_constant(c, ad: int, off: int) -> None:
    """A stub called in action_destroy's frame reads its veh_id at a fixed esp offset: esp is constant across the
    body and nothing writes [esp+off]."""
    body = c.body(ad)
    bad = []
    for i, x in enumerate(body):
        if i < 8 and x.mnem in ("push", "sub"):
            continue                                   # the prologue
        if x.mnem in ("push", "pop") or (x.mnem in ("add", "sub", "lea", "and", "mov") and x.ops.startswith("esp,")):
            prev, nxt = body[i - 1], (body[i + 1] if i + 1 < len(body) else None)
            rebalance = x.mnem == "sub" and prev.mnem == "call" and _rebalance_ok(c, prev, x)   # callee-clean
            epilogue = (x.mnem == "add" and nxt is not None and nxt.mnem in ("pop", "ret")) or \
                       (x.mnem == "pop" and nxt is not None and nxt.mnem in ("pop", "ret"))
            if not (rebalance or epilogue):
                bad.append(x.addr)
        dst = x.ops.split(", ")[0]
        m_esp = re.fullmatch(r"(byte|word|dword|qword|xmmword) ptr \[esp \+ (0x[0-9a-f]+|\d+)\]", dst)
        if m_esp and x.mnem not in ("cmp", "test", "push", "call") and "," in x.ops:
            w = {"byte": 1, "word": 2, "dword": 4, "qword": 8, "xmmword": 16}[m_esp.group(1)]
            lo = int(m_esp.group(2), 0)
            if lo < off + 4 and off < lo + w:
                bad.append(x.addr)
        if x.mnem in ("inc", "dec", "neg", "not") and re.fullmatch(rf"dword ptr \[esp \+ 0x{off:x}\]", x.ops):
            bad.append(x.addr)
        if x.mnem == "lea" and "[esp" in x.ops:
            m_l = re.search(r"\[esp \+ (0x[0-9a-f]+|\d+)\]", x.ops)
            if m_l and int(m_l.group(1), 0) <= off:
                bad.append(x.addr)
    c.check(not bad, f"esp is constant across action_destroy's body (pushes / pops only in the epilogue, every other "
            f"esp change re-balances a callee-clean call) and nothing writes [esp+0x{off:X}]",
            str([f"{_hx(b)} {c.text(b)}" for b in bad[:4]]))


# ---- fix 2 from Thinker 5.6.1 on: the scan's stack_fix call (design: matikij's PR 18) ---------------------------
# veh_action.cpp action_destroy, 5.6.1 / 5.6.2:
#     int stack_id = stack_fix(veh_at(px, py));
#     if (stack_id >= 0 && allow_defend_arty(veh_id, stack_id, owner)) { mod_battle_fight(veh_id, i, 1, 1, 0); return; }
# The stack_fix call is re-pointed to a stub (thinkeraivis.cpp StubBombDefendT): Thinker's own stack_fix answers
# first, and a stack the firer must pass by answers -1, which Thinker's own `js` takes to the next tile. The stub
# forwards the call's one argument, the firer ([esp+arg0], action_destroy's veh_id) and the territory owner the scan
# compares each unit with (the frame slot whose_territory's answer is stored in).
def _defend_absent(c) -> None:
    """Absent on a build whose scan asks stack_check(.., 15, ..): the source's action_destroy calls no
    allow_defend_arty, and the binary has the type-15 call (aivis.kBombScanCall finds it)."""
    if _defend_scan(c):
        return
    c.need("aivis.kBombScanCall")
    c.anchor("the release source's action_destroy calls no allow_defend_arty")
    c.check(True, "the binary agrees: action_destroy's stack_check(.., 15, ..) call is there (aivis.kBombScanCall)")
    raise Absent("action_destroy's scan asks stack_check(.., 15, ..) of each stack (up to 5.6): fix 2 re-points that "
                 "call (aivis.kBombScanCall), not stack_fix")


@recipe("fn.stack_fix", "aivis.fix2")
def _(c):
    _defend_absent(c)
    return c.installed(0x5B8E10)


@recipe("aivis.kThinkerStackFix", "aivis.fix2")
def _(c):
    _defend_absent(c)
    c.anchor("= fn.stack_fix")
    c.derived("fn.stack_fix")
    return c.need("fn.stack_fix")


@recipe("aivis.kBombDefendCall", "aivis.fix2")
def _(c):
    _defend_absent(c)
    ad, sf, aw = c.need("fn.action_destroy"), c.need("fn.stack_fix"), c.need("aivis.kAtWar")
    s = c.one(c.calls_in_extent(ad, sf), "stack_fix calls in action_destroy (by control flow, cold parts too)")
    c.anchor("action_destroy's one stack_fix call: the counter-battery scan's stack_fix(veh_at(px, py))")
    c.check(c.source_calls_in("action_destroy", "stack_fix") == 1 and
            c.source_calls_in("allow_defend_arty", "at_war") == 1,
            "the release source: action_destroy calls stack_fix once, allow_defend_arty calls at_war once")
    c.check(c.source_arity(("stack_fix",)) == 1, "stack_fix takes one argument (the release header): the stub forwards "
            "exactly one")
    d = c.arg_def(s, 0)
    c.check(c.text(d.addr) == "mov dword ptr [esp], eax" and c.nxt(d.addr, 1).addr == s,
            "its one argument, veh_at's answer, is stored at [esp] from eax right before the call", c.text(d.addr))
    t1, t2 = c.nxt(s, 1), c.nxt(s, 2)
    c.check(t1.mnem == "test" and t1.ops == "eax, eax" and t2.mnem == "js" and t2.ops.startswith("0x"),
            "its answer's sign is tested at once: `test eax, eax ; js` (the source's `stack_id >= 0`)",
            f"{c.text(t1.addr)} ; {c.text(t2.addr)}")
    nxt_tile = int(t2.ops, 16)
    _next_tile(c, ad, nxt_tile)
    w = c.one(c.calls_in_extent(ad, aw), "at_war calls in action_destroy (allow_defend_arty's, inlined)")
    tw, jw = c.nxt(w, 1), c.nxt(w, 2)
    c.check(tw.mnem == "test" and tw.ops == "al, al" and jw.mnem == "je" and jw.ops.startswith("0x"),
            "at_war's answer is tested: `test al, al ; je` (allow_defend_arty's `return false`)",
            f"{c.text(tw.addr)} ; {c.text(jw.addr)}")
    tail = c.im.walk(int(jw.ops, 16), 6)
    j = next((x for x in tail if x.mnem.startswith("j") or x.mnem in ("call", "ret")), None)
    c.check(j is not None and j.mnem == "jmp" and j.ops.startswith("0x") and int(j.ops, 16) == nxt_tile and
            all(x.mnem == "mov" for x in tail[:tail.index(j)]),
            f"a second route: a stack with a unit not at war leaves the scan's unit loop by restoring registers (moves "
            f"only) and jumping to the same next tile, +{_hx(nxt_tile)}, as a negative stack_fix",
            " ; ".join(f"{_hx(x.addr)} {c.text(x.addr)}" for x in tail))
    return s


def _next_tile(c, ad: int, nt: int) -> str:
    """The `js` target of the scan's stack_fix test is the scan's next-tile step: `add r, 1`, then r compared with the
    count, and r indexes a dword table in action_destroy (the offset tables). Fix 2's -1 relies on it (the stub's
    answer must move the scan on, not stop it), and fix 3 reads r as the duel's offset. Returns r."""
    x = c.im.insn_at(nt)
    m = re.fullmatch(r"(e[a-z]{2}), 1", x.ops) if x.mnem == "add" else None
    r = m.group(1) if m else None
    y = c.nxt(nt, 1)
    ok = r is not None and y.mnem == "cmp" and r in y.ops.split(", ") and \
        any(rr == r for uses in _indexed_tables(c, ad).values() for _a, rr in uses)
    c.check(ok, "the `js` lands on the scan's next-tile step: `add r, 1` then a compare of r with the count, r "
            "indexing action_destroy's offset tables (a negative answer moves the scan on)",
            f"{c.text(nt)} ; {c.text(y.addr)}")
    return r


@recipe("w.bombDefendArg", "aivis.fix2")
def _(c):
    _defend_absent(c)
    s = c.need("aivis.kBombDefendCall")
    d = c.arg_def(s, 0)
    c.anchor("the store of the call's one argument, right before it")
    c.derived("aivis.kBombDefendCall")
    return {"rva": d.addr, "bytes": c.span(d.addr, 1)}


@recipe("w.bombDefendTest", "aivis.fix2")
def _(c):
    _defend_absent(c)
    s = c.need("aivis.kBombDefendCall")
    t = c.nxt(s, 1)
    c.anchor("the call's sign test and its jump to the next tile: `test eax, eax ; js` (the stub's -1 takes it)")
    c.derived("aivis.kBombDefendCall")
    return {"rva": t.addr, "bytes": c.span(t.addr, 2)}


_ESP_MEM = re.compile(r"\[esp(?: \+ (0x[0-9a-f]+|\d+))?\]")
_ESP_ANY = re.compile(r"\[esp\b[^\]]*\]")
#: stores _stack_fx cannot bound -- a bit offset from a register, or a whole FPU / SSE state -- named apart so the
#: count fails closed on them whatever _stack_fx's tables say
_UNBOUNDED_STORES = frozenset("bts btr btc fnsave fsave fnstenv fstenv fxsave fxsave64 xsave xsaveopt xsavec "
                              "xsaves".split())


def _esp_operand_slots(op: str, what: str) -> set[int] | None:
    """The dword slots an `[esp + d]` operand covers over its full width (_PTR_WIDTH: a qword is 2 slots, an xword /
    tbyte 3, an xmmword 4); None when it is no esp operand. Fails on an esp operand with an index register or with no
    width this table knows: its extent cannot be bounded."""
    if not _ESP_ANY.search(op):
        return None
    m = re.fullmatch(r"(?:(\w+) ptr )?\[esp(?: \+ (0x[0-9a-f]+|\d+))?\]", op)
    if not m:
        why = ("addresses below esp" if re.search(r"\[esp - ", op) else
               "addresses the frame through a segment override" if re.search(r"\w+:\[esp", op) else
               "addresses the frame through an index register" if re.search(r"\[esp \+ e[a-z]{2}", op) else
               "addresses the frame in a form this count does not read")
        raise Fail(f"the stack arguments cannot be counted: `{what}` {why}")
    size = _PTR_WIDTH.get(m.group(1) or "")
    if size is None:
        raise Fail(f"the stack arguments cannot be counted: `{what}` writes or reads the frame with no known width")
    d = int(m.group(2) or "0", 0)
    return set(range(d & ~3, d + size, 4))


def _in_epilogue(c, x) -> bool:
    """x is in a return run: from it to the next `ret`, nothing but instructions that move esp (add esp / lea esp /
    pop / leave) -- the function's own way out."""
    for y in c.im.walk(x.addr, 12):
        if y.mnem == "ret":
            return True
        fx = _stack_fx(c, y)
        if y.mnem == "call" or not (isinstance(fx, tuple) and fx[0] == "esp"):
            return False
    return False


def _most_stack_args(c, fn: int) -> int:
    """A conservative count of the stack arguments any call in fn is given (a callee may write its own argument
    slots). An outgoing argument slot is one fn stores at [esp+d] and never reads back from that slot (a local is
    read back), so the count is the highest such slot + 1 -- whatever branch the store was hoisted above and whatever
    slots in between are unused -- and at least each call's run of `mov [esp + 4k]` stores right before it.

    The stores are _stack_fx's (any opcode, over the operand's full width: `fstp qword ptr [esp+0xc]` fills two
    slots). A read hides a stored slot only where it starts: a wide read over a stored slot above it (`fld qword ptr
    [esp+0x10]` over [esp+0x14]) leaves that slot counted -- the safe direction. Fails closed when the count cannot be
    established: an instruction _stack_fx does not clear (or a store it cannot bound: bts, fnsave, fxsave ...), an
    esp operand with an index register or with no known width, anything but a call moving esp outside the prologue
    (only callee-saved pushes of ebx / esi / edi / ebp, `mov ebp, esp` and the frame's `sub esp, N`, at the entry)
    and the return runs (push, pop, sub esp, pushfd, leave ...; the `sub esp, N` that re-balances a callee-clean call
    right after it is allowed: _rebalance_ok), or an address of the frame taken (lea of esp, esp as a source operand)."""
    prologue = set()                                     # callee-saved pushes, `mov ebp, esp`, the frame's sub esp
    for x in c.im.walk(fn, 8):
        if (x.mnem == "push" and x.ops in ("ebx", "esi", "edi", "ebp")) or (x.mnem, x.ops) == ("mov", "ebp, esp"):
            prologue.add(x.addr)
            continue
        if x.mnem == "sub" and re.fullmatch(r"esp, (0x[0-9a-f]+|\d+)", x.ops):
            prologue.add(x.addr)
        break
    stored, read, most = set(), set(), 0
    for x in c.body(fn):
        if x.addr in prologue:
            continue
        what = f"{c.text(x.addr)}` at +{_hx(x.addr)} in fn +{_hx(fn)}"
        if x.mnem in _UNBOUNDED_STORES:
            raise Fail(f"the stack arguments cannot be counted: `{what} is a store with no bound")
        fx = _stack_fx(c, x)
        if isinstance(fx, tuple):
            if fx[0] == "unknown":
                raise Fail(f"the stack arguments cannot be counted: `{what} ({fx[1]})")
            prev = c.im.back(x.addr, 1)[0] if x.mnem == "sub" else None
            rebalance = prev is not None and prev.mnem == "call" and _rebalance_ok(c, prev, x) and \
                c.im.preds(x.addr) == [prev.addr]       # a callee-clean call's re-balance, reached only from it
            if x.mnem != "call" and not rebalance and not _in_epilogue(c, x):
                raise Fail(f"the stack arguments cannot be counted: `{what} moves esp inside the body")
        if _takes_frame_address(c, x, 0x7FFFFFFF):
            raise Fail(f"the stack arguments cannot be counted: `{what} takes an address of the frame")
        stores = fx if isinstance(fx, list) else []
        st_esp = [s for s in stores if s[0] == "esp" or s[1] == "esp"]
        parts = x.ops.split(", ") if x.ops else []
        # (lea reads no memory: `lea esp, [esp + N]` in a return run is checked as an esp move above. Skipping lea
        # here is safe only because _takes_frame_address, earlier in this loop, already refused every lea that forms
        # an esp address into another register.)
        esp_ops = [] if x.mnem == "lea" else [(k, op) for k, op in enumerate(parts) if _ESP_ANY.search(op)]
        for k, op in esp_ops:
            slots = _esp_operand_slots(op, what)
            stored_here = any(s[0] == "esp" and not s[1] and s[2] == int(re.search(r"\[esp(?: \+ (0x[0-9a-f]+|\d+))?\]",
                                                                               op).group(1) or "0", 0) for s in st_esp)
            if stored_here:
                stored |= slots
            else:
                read.add(min(slots))
        if any(s[1] for s in st_esp):
            raise Fail(f"the stack arguments cannot be counted: `{what} stores through an index register")
        if x.mnem == "call":
            ks = set()
            for y in c.im.back(x.addr, 24):
                if y.mnem == "call" or y.mnem.startswith("j") or y.mnem == "ret":
                    break
                m = re.match(r"dword ptr \[esp(?: \+ (0x[0-9a-f]+|\d+))?\], ", y.ops) if y.mnem == "mov" else None
                if m:
                    ks.add(int(m.group(1) or "0", 0))
            n = 0
            while 4 * n in ks:
                n += 1
            most = max(most, n)
    args = stored - read
    return max(most, max(args) // 4 + 1 if args else 0)


def _esp_slot_defs(c, fn: int, ats: tuple[int, ...], slot: int) -> list[set[int]]:
    """For each of `ats`, the stores that reach it on every control-flow path for the frame slot [esp+slot] of a frameless function
    whose esp is constant across its body (_destroy_esp_constant): any store overlapping the slot, in any width. A
    store through another register cannot reach the slot when the function never takes an address of its frame at
    or below it, and a call writes at most its own argument slots (checked: the slot lies above the most stack
    arguments any call in the function is given, _most_stack_args)."""
    taken = [x.addr for x in c.body(fn) if _takes_frame_address(c, x, slot)]
    c.check(not taken, f"the function never takes an address of its frame at or below [esp+0x{slot:X}] (no store through "
            "another register can reach the slot)", str([f"{_hx(a)} {c.text(a)}" for a in taken[:4]]))
    most = _most_stack_args(c, fn)
    c.check(slot >= 4 * most, f"the slot lies above every call's stack arguments: [esp+0x{slot:X}] >= 4 x {most}, the "
            "most argument stores any call in the function is given (a callee may write its own argument slots)")

    out = []
    for at in ats:
        def is_def(x, at=at):
            fx = _stack_fx(c, x)
            if isinstance(fx, list) and any(s[0] == "esp" and s[1] for s in fx):
                return True                                # an esp-with-index store may hit the slot: a def
            k = _stack_write(c, x, slot, 4, at)
            return k is not None and k[0] not in ("esp", "alias")
        defs, why = c.im.reaching(at, is_def)
        if why:
            raise Fail(f"[esp+0x{slot:X}] before +{_hx(at)}: {why}")
        out.append(defs)
    return out


@recipe("w.bombDefendOwner", "aivis.fix2")
def _(c):
    _defend_absent(c)
    ad, s = c.need("fn.action_destroy"), c.need("aivis.kBombDefendCall")
    off = _frame_arg0(c, ad)
    _destroy_esp_constant(c, ad, off)
    # the scan's unit loop compares each unit's faction byte (VEH+0xE) with the owner it loaded from the frame
    reads = []
    for x in c.body(ad):
        m = re.fullmatch(r"(e[a-z]{2}), byte ptr \[e[a-z]{2} \+ 0xe\]", x.ops) if x.mnem == "movzx" else None
        y = c.nxt(x.addr, 1) if m else None
        if not m or y.mnem != "cmp" or x.addr < s:
            continue
        ops = y.ops.split(", ")
        other = ops[0] if ops[1] == m.group(1) else ops[1] if ops[0] == m.group(1) else None
        if other is None or not re.fullmatch(r"e[a-z]{2}", other):
            continue
        try:
            d = c.reg_def(y.addr, other)
        except Fail:
            continue
        mm = re.fullmatch(rf"{other}, dword ptr \[esp \+ (0x[0-9a-f]+)\]", d.ops) if d.mnem == "mov" else None
        if mm:
            reads.append((d.addr, int(mm.group(1), 16)))
    ld = c.one([r[0] for r in reads], "loads of a frame slot that the scan's unit loop compares a unit's faction with "
               "(allow_defend_arty's `Vehs[i].faction_id == owner_id`)")
    slot = dict(reads)[ld]
    defs_call, defs_read = _esp_slot_defs(c, ad, (s, ld), slot)
    st = c.one(defs_call, f"stores to [esp+0x{slot:X}] that reach the stack_fix call")
    c.check(defs_read == {st}, f"the same one store reaches the loop's read of the slot (+{_hx(ld)}): the stub reads at "
            "the call what the loop compares with", str([_hx(a) for a in sorted(defs_read)]))
    c.check(c.text(st) == f"mov dword ptr [esp + 0x{slot:x}], eax", "it stores eax", c.text(st))
    every = sorted(x.addr for x in c.body(ad) if (k := _stack_write(c, x, slot, 4, s)) and k[0] == "slot")
    prev = c.im.back(st, 1)[0]
    wt = c.install(0x4E3EF0)
    c.check(prev.mnem == "call" and c.im.call_target(prev.addr) == wt, "a second route: it stores the answer of the call "
            "right before it, to the function Thinker installs at engine 0x4E3EF0 (whose_territory: `owner = "
            "whose_territory(faction_id, tx, ty, 0, 0)`)", c.text(prev.addr))
    c.source_names(0x4E3EF0)
    c.anchor(f"the one store of the owner slot [esp+0x{slot:X}] that reaches the scan (the function stores the slot at "
             f"{', '.join('+' + _hx(a) for a in every)}; the others reach neither the stack_fix call nor the loop's read)")
    return {"rva": st, "bytes": c.span(st, 1)}


@recipe("w.bombDefendFirer", "aivis.fix2")
def _(c):
    _defend_absent(c)
    ad, bf = c.need("fn.action_destroy"), c.need("fn.mod_battle_fight")
    s = c.one(c.calls_in_extent(ad, bf), "mod_battle_fight calls in action_destroy (by control flow, cold parts too)")
    d = c.arg_value_def(s, 0)
    off = _frame_arg0(c, ad)
    c.anchor("the reaching definition of the counter-battery call's 1st argument (the firer)")
    c.check(c.text(d.addr) == f"mov eax, dword ptr [esp + 0x{off:x}]",
            f"it loads action_destroy's own veh_id parameter ([esp+0x{off:X}] in its frameless frame)", c.text(d.addr))
    return {"rva": d.addr, "bytes": c.span(d.addr, 1)}


@recipe("aivis.StubBombDefendT", "aivis.fix2")
def _(c):
    _defend_absent(c)
    ad = c.need("fn.action_destroy")
    off = _frame_arg0(c, ad)
    owner = _ops_disp(c.text(c.need("w.bombDefendOwner")["rva"]), "esp")
    c.check(c.text(c.need("w.bombDefendFirer")["rva"]).endswith(f"[esp + 0x{off:x}]"),
            "the firer witness loads action_destroy's veh_id slot")
    _destroy_esp_constant(c, ad, off)
    c.anchor("inside the stub: the owner slot (+4, the call's return address), then action_destroy's veh_id (+4 more, "
             "after the stub's first push), then the call's own argument (at [esp] in action_destroy: +4 and two pushes)")
    c.derived("w.bombDefendOwner, w.bombDefendFirer and aivis.kBombDefendCall")
    return [f"esp+0x{owner + 4:X}", f"esp+0x{off + 8:X}", "esp+0xC"]

# ---- fix 3: the duel --------------------------------------------------------------------------------------------
@recipe("aivis.kThinkerDestroy", "aivis")
def _(c):
    c.anchor("= fn.action_destroy")
    c.derived("fn.action_destroy")
    return c.need("fn.action_destroy")


@recipe("aivis.kThinkerVehSkip", "aivis.fix3")
def _(c):
    c.anchor("= fn.veh_skip")
    c.derived("fn.veh_skip")
    return c.need("fn.veh_skip")


def _destroy_zeroes_flags(c) -> bool:
    """Does the release source's action_destroy open with `veh_skip(veh_id); *VehAttackFlags = 0;` (up to 5.6)?
    5.6.1 removed both (Thinker commit 6610dae): veh_skip runs after the scan, and the flags are never written.
    The opening only: the statements before the function's first control statement (a `*VehAttackFlags = 0` later
    in the body is no entry record)."""
    body = re.sub(r"//[^\n]*|/\*.*?\*/", "", c.source_fn_bodies().get("action_destroy", ""), flags=re.S)
    m = re.search(r"\b(?:if|for|while|switch|do)\b\s*[({]", body)
    opening = body[:m.start()] if m else body
    return re.search(r"\bveh_skip\s*\(\s*veh_id\s*\)\s*;\s*\*VehAttackFlags\s*=\s*0\s*;", opening) is not None


def _entry_record_absent(c) -> None:
    """Absent on a build whose action_destroy writes no VehAttackFlags: the source says so and so does the binary."""
    if _destroy_zeroes_flags(c):
        return
    ad, vaf = c.need("fn.action_destroy"), c.need("cell.VehAttackFlags")
    refs = c.refs_in(ad, vaf)
    c.anchor("the release source's action_destroy does not open with `veh_skip(veh_id); *VehAttackFlags = 0;`")
    c.check(not refs, "the binary agrees: action_destroy does not reference VehAttackFlags at all (if it does, the "
            "source and the binary disagree about the entry record: read both before pinning)",
            str([_hx(a) for a in refs]))
    raise Absent("action_destroy no longer skips the firer and zeroes VehAttackFlags at its entry (5.6.1 on: its "
                 "veh_skip runs after the scan, and the duel path never reaches it); fix 3 records the duel at the "
                 "combat call (aivis.kDuelCall)")


@recipe("aivis.kDestroySkipCall", "aivis.fix3")
def _(c):
    _entry_record_absent(c)
    ad, vs, vaf = c.need("fn.action_destroy"), c.need("fn.veh_skip"), c.need("cell.VehAttackFlags")
    out = []
    for s in c.calls_in(ad, vs):
        n1, n2 = c.nxt(s, 1), c.nxt(s, 2)
        if n1.ops == f"eax, dword ptr [0x{c.im.base + vaf:x}]" and n2.ops == "dword ptr [eax], 0":
            out.append(s)
    s = c.one(out, "veh_skip calls in action_destroy followed by *VehAttackFlags = 0")
    c.anchor("action_destroy's veh_skip call followed by `*VehAttackFlags = 0`")
    d = c.arg_value_def(s, 0)
    off = _frame_arg0(c, ad)
    c.check(c.text(d.addr) == f"mov eax, dword ptr [esp + 0x{off:x}]", "its argument is action_destroy's own veh_id")
    return s


@recipe("w.destroySkipArgs", "aivis.fix3")
def _(c):
    _entry_record_absent(c)
    s = c.need("aivis.kDestroySkipCall")
    d = c.arg_value_def(s, 0)
    c.anchor("the veh_id load and its store, right before the call")
    c.check(c.nxt(d.addr, 2).addr == s, "two instructions, then the call")
    return {"rva": d.addr, "bytes": c.span(d.addr, 2)}


@recipe("w.destroyZeroFlags", "aivis.fix3")
def _(c):
    _entry_record_absent(c)
    s = c.need("aivis.kDestroySkipCall")
    a = c.nxt(s, 2).addr
    c.anchor("the `mov dword [eax], 0` after the call")
    c.derived("aivis.kDestroySkipCall")
    return {"rva": a, "bytes": c.span(a, 1)}


@recipe("aivis.kNerveSite", "aivis.fix3")
def _(c):
    bf2 = c.need("fn.mod_battle_fight_2")
    mask = f"0x{0xFFFFFFFF ^ STATE_USED_NERVE_GAS:x}"
    ands = [x.addr for x in c.body(bf2) if x.mnem == "and" and x.ops.endswith(", " + mask)]
    a = c.one(ands, f"`and <reg>, {mask}` (clear VSTATE_USED_NERVE_GAS) in mod_battle_fight_2")
    site = c.im.back(a, 1)[0]
    c.anchor("the instruction before mod_battle_fight_2's `state &= ~VSTATE_USED_NERVE_GAS`")
    nxt = c.nxt(a, 1)
    c.check(site.size == 6 and re.fullmatch(r"esi, dword ptr \[ebp - 0x[0-9a-f]+\]", site.ops) is not None and
            nxt.ops == "dword ptr [esi + 4], eax", "a 6-byte `mov esi, [ebp-slot]` (veh_atk) whose state the next "
            "store writes (VEH+4)", f"{site.mnem} {site.ops} / {nxt.ops}")
    use = c.string(b"USENERVE")
    ors = [x for x in c.body(bf2) if x.mnem == "or" and x.ops.endswith(f", 0x{STATE_USED_NERVE_GAS:x}")]
    c.check(bool(c.refs_in(bf2, use)) and bool(ors), "the same function asks the USENERVE popup and sets "
            "VSTATE_USED_NERVE_GAS (veh_combat.cpp: the clear is the start of that block)")
    return site.addr


@recipe("aivis.kNerveResume", "aivis.fix3")
def _(c):
    s = c.need("aivis.kNerveSite")
    c.anchor("the instruction after the 6-byte site")
    if c.nxt(s, 1).addr != s + 6:
        raise Fail("no instruction boundary at site + 6")
    c.need("aivis.kNerveJoin")
    c.derived("aivis.kNerveJoin")
    return s + 6


@recipe("aivis.kNerveJoin", "aivis.fix3")
def _(c):
    s, bf2, sv = c.need("aivis.kNerveSite"), c.need("fn.mod_battle_fight_2"), c.need("cell.synch_veh")
    vaf = c.need("cell.VehAttackFlags")
    calls = [a for a in c.cell_calls_in(bf2, sv) if 0 < a - s < 0x300]
    a = c.one(calls, "synch_veh calls within 0x300 bytes after the nerve site")
    j = c.nxt(a, 1)
    c.anchor("the instruction after the nerve block's one synch_veh(veh_id_atk) call (veh_combat.cpp: the "
             "`if (*VehAttackFlags & 2 && ...)` that follows the block)")
    c.check(j.ops == f"eax, dword ptr [0x{c.im.base + vaf:x}]", "it reads VehAttackFlags", j.ops)
    srcs = c.im.jumps.get(j.addr, [])
    c.check(bool(srcs) and all(s < src < j.addr for src in srcs), "it closes the block: besides the synch_veh "
            "fall-through it is entered only by the block's own `if (*MultiplayerActive)` skip",
            str([_hx(x) for x in srcs]))
    block = c.region(s, j.addr)
    slot_stores = sorted(a for a in block if a != s and (c.insn(a).mnem not in ("cmp", "test", "push", "call") and
                                                          c.insn(a).ops.split(", ")[0].find("[ebp") >= 0
                                                          or c.insn(a).mnem == "lea" and "[ebp" in c.insn(a).ops))
    c.check(not slot_stores, "the block writes no frame slot (the duel path jumps over it, so a slot written there would "
            "be stale after the join)", str([f"{_hx(a)} {c.text(a)}" for a in slot_stores]))
    written = set()
    for a in block:
        written |= c.im.regs_rw(c.insn(a))[1]
    written -= {"esp", "ebp"}
    bypass = c.entered_only_through(block, s)
    c.check(not bypass, f"the block ({len(block)} instructions, by control flow) is entered only through the site: "
            "nothing reaches its resume point or interior around the gate", str([_hx(b) for b in bypass]))
    why = c.live_in(j.addr, written)
    c.check(why is None, f"no register the block writes on any of its paths ({sorted(written)}) is read at the join before it is "
            "rewritten: the stub's jump over the block leaves nothing stale", why or "")
    c.got["_nerve_join_next"] = c.nxt(j.addr, 1).addr
    return j.addr


@recipe("w.nerveSite", "aivis.fix3")
def _(c):
    s = c.need("aivis.kNerveSite")
    c.anchor("the site and the two instructions after it")
    c.derived("aivis.kNerveSite")
    return {"rva": s, "bytes": c.span(s, 3)}


@recipe("w.nerveJoin", "aivis.fix3")
def _(c):
    j = c.need("aivis.kNerveJoin")
    c.anchor("the join's opcode")
    c.derived("aivis.kNerveJoin")
    return {"rva": j, "bytes": c.span(j, 0, 1)}


@recipe("w.nerveJoinNext", "aivis.fix3")
def _(c):
    c.need("aivis.kNerveJoin")
    a = c.got["_nerve_join_next"]
    c.anchor("the join goes on: the two instructions after it")
    c.derived("aivis.kNerveJoin")
    return {"rva": a, "bytes": c.span(a, 2)}


@recipe("aivis.len.kNerveSite", "aivis.fix3")
def _(c):
    s = c.need("aivis.kNerveSite")
    n = c.site_len(s)
    c.lens["aivis.len.kNerveSite"] = [n]
    c.anchor("the one instruction the stub replays")
    c.derived("aivis.kNerveSite")
    return n


@recipe("aivis.replay.kNerveSite", "aivis.fix3")
def _(c):
    s = c.need("aivis.kNerveSite")
    c.anchor("the instruction the nerve stub must replay")
    c.derived("aivis.kNerveSite")
    return _norm(c.text(s))


@recipe("aivis.StubNerveGateT", "aivis.fix3")
def _(c):
    s = c.need("aivis.kNerveSite")
    c.anchor("the frame slot the replayed instruction loads")
    c.derived("aivis.kNerveSite")
    return [_operand("ebp", _ops_disp(c.text(s)))]


# ---- fix 3 from Thinker 5.6.1 on: the duel at the counter-battery call (design: matikij's PR 18) ----------------
# 5.6.1 has no entry veh_skip: the firer's moves are its own when the scan reaches mod_battle_fight, so uimod wraps
# that one call (thinkeraivis.cpp WrapDuelFightT) for the repaired duel only -- a fair duel or BLOCK, VehAttackFlags = 2
# around the battle. (The 1.0.0 refusal at the same call, aivis.pillage, stays stood down: the wrapper has no refusal.)
@recipe("aivis.kDuelCall", "aivis.fix3")
def _(c):
    if _destroy_zeroes_flags(c):
        c.need("aivis.kDestroySkipCall")
        c.anchor("the release source's action_destroy skips the firer and zeroes VehAttackFlags at its entry")
        c.check(True, "the binary agrees: that entry veh_skip call is there (aivis.kDestroySkipCall)")
        raise Absent("up to 5.6 the duel rides the counter-battery call's 1.0.0 wrapper (aivis.kSitePillageFight), with "
                     "the firer's moves recorded at the entry veh_skip (aivis.kDestroySkipCall)")
    ad, bf, s_fix = c.need("fn.action_destroy"), c.need("fn.mod_battle_fight"), c.need("aivis.kBombDefendCall")
    s = c.one(c.calls_in_extent(ad, bf), "mod_battle_fight calls in action_destroy (by control flow, cold parts too)")
    c.anchor("action_destroy's one mod_battle_fight call (the counter-battery duel of a bombardment)")
    a2, a3 = c.arg_def(s, 2), c.arg_def(s, 3)
    c.check(a2.ops.endswith(", 1") and a3.ops.endswith(", 1"), "arguments 2 and 3 are the constants 1, 1 "
            "(veh_action.cpp mod_battle_fight(veh_id, i, 1, 1, 0))")
    c.check(all(_arg_or_none(c, s, k) is not None for k in range(5)), "it stores five stack arguments (the wrapper, "
            "called in its place, takes mod_battle_fight's five)")
    acc = c.nxt(s_fix, 3).addr
    reach = c.reach_avoiding(ad, acc)
    c.check(s not in reach, f"a second route, by control flow: every path from action_destroy's entry to this call passes "
            f"+{_hx(acc)}, the scan's accepted-stack branch after stack_fix's `js` -- the duel is fought only against "
            "a stack fix 2's stub let through")
    a1 = c.arg_def(s, 1)
    reg = a1.ops.split(", ")[1]
    nt = int(c.nxt(s_fix, 2).ops, 16)
    step = _next_tile(c, ad, nt)
    c.check(re.fullmatch(r"e[a-z]{2}", reg) is not None and reg == step,
            f"its offset argument is the scan's index: {reg}, which the scan's next-tile step increments",
            f"{c.text(a1.addr)} / {c.text(nt)}")
    return s


# The offsets the scan walks: Thinker's own tables (path.h), TableRange[clamp(Rules->artillery_max_rng, 1,
# MaxTableRange)] of them, up to 289 (radius 8). uimod's duel rules read the firer's target square from the same
# offset, so under Thinker they carry these tables; the values are the release source's, checked against the bytes
# the scan itself reads in the DLL. Before 5.6.1 the scan stopped at the constant 25 (the engine's 25-entry offsets
# covered it).
_PATH_H_TABLES = ("TableOffsetX", "TableOffsetY", "TableRange")


def _path_h(c) -> dict:
    def read() -> dict:
        t = re.sub(r"//[^\n]*", "", (Path(c.src) / "path.h").read_text(encoding="utf-8", errors="replace"))
        out = {}
        for n in _PATH_H_TABLES:
            m = re.search(rf"\bconst\s+int\s+{n}\s*\[\s*\]\s*=\s*\{{([^}}]*)\}};", t)
            out[n] = [int(v) for v in re.findall(r"-?\d+", m.group(1))] if m else None
        m = re.search(r"\bconst\s+int\s+MaxTableRange\s*=\s*(\d+)\s*;", t)
        out["MaxTableRange"] = int(m.group(1)) if m else None
        return out
    if c.src is None:
        raise Fail("no --src: the scan's offset tables are read from the release source's path.h")
    return c.source_memo("path_h_tables", read)


def _one_index_value(c, reads: list[tuple[int, str]], arg1: int) -> bool:
    """Every one of `reads` (instruction, index register) indexes with one register and one value of it: the same
    definition reaches each read site of both tables, and it loads the function's own 2nd argument [esp+arg1]."""
    regs = {r for _a, r in reads}
    if len(regs) != 1 or not reads:
        return False
    r = next(iter(regs))
    defs = {c.reg_def(a, r).addr for a, _r in reads}
    return len(defs) == 1 and c.text(next(iter(defs))) == f"mov {r}, dword ptr [esp + 0x{arg1:x}]"


def _largest_disp(c, fn: int) -> int:
    """The largest displacement (by magnitude, under 64 KB) any register-based memory operand of fn carries, frame
    operands left out: an [esp + d] is a local or an argument, never a biased table base. An [ebp + d] is left out
    only when _ebp_frame proves fn keeps an ebp frame; in a frameless function ebp is one more register (Thinker's
    mod_battle_fight loads its 3rd argument into it), so [ebp + d] dereferences a pointer or adds d to an index."""
    most = ebp = 0
    for x in c.body(fn):
        for m in re.finditer(r"\[(e[a-z]{2})(?: \+ e[a-z]{2}(?:\*\d)?)? [+-] (0x[0-9a-f]+|\d+)\]", x.ops):
            v = int(m.group(2), 0)
            if m.group(1) == "esp" or v >= 0x10000:
                continue
            if m.group(1) == "ebp":
                ebp = max(ebp, v)
            else:
                most = max(most, v)
    if ebp > most and _ebp_frame(c, fn) is None:
        most = ebp
    return most


#: the least reach the fight-table check accepts, in bytes either side of a copy (inclusive): an index adjusted by a
#: constant folds into the displacement (TableOffsetX[i - 1] is `[i*4 + table - 4]`), so a reference 4 to 16 bytes
#: off a copy is TableOffsetX[i -/+ 1..4], and nothing a static read can tell from a neighbour's read is closer. It is
#: kept below 0x1C, the tightest spacing the 5.6.1 / 5.6.2 linker leaves between two of these tables (the Y copy's end
#: to the X copy's start, 32-byte alignment), so a legitimate neighbour laid out as tightly as the copies still passes.
_FIGHT_REACH_MIN = 0x10


def _numbers(ops: str) -> list[int]:
    """Every hex number (displacement or immediate) in an operand string, a `- 0x..` displacement as its 32-bit
    two's complement (so it lands where the CPU would put it, far from any table address)."""
    return [(-int(h, 16) if neg else int(h, 16)) & 0xFFFFFFFF for neg, h in re.findall(r"(- )?(0x[0-9a-f]+)", ops)]


def _copy_distance(v: int, copies: list[tuple[str, int, int]]) -> tuple[int, str, str]:
    """(distance, copy, side) of address v from the nearest of `copies` (name, va, size): the bytes before its start
    (side "before") or past its end ("past", 0 = the end itself); (-1, copy, "inside") when v lies in one."""
    best = None
    for n, va, size in copies:
        if va <= v < va + size:
            return (-1, n, "inside")
        d, side = (va - v, "before") if v < va else (v - (va + size), "past")
        if best is None or d < best[0]:
            best = (d, n, side)
    return best


def _fight_refs(c, fn: int, copies: list[tuple[str, int, int]], skip: set[int]) -> list[tuple[int, int, str, str, int]]:
    """(distance, instruction, copy, side, number) of every number (displacement or immediate) an instruction of fn
    other than `skip` holds, measured from the nearest of `copies` (_copy_distance), nearest first."""
    out = []
    for x in c.body(fn):
        if x.addr in skip:
            continue
        for v in _numbers(x.ops):
            d, n, side = _copy_distance(v, copies)
            out.append((d, x.addr, n, side, v))
    return sorted(out)


def _indexed_tables(c, fn: int) -> dict[int, list[tuple[int, str]]]:
    """rva -> [(instruction, index register)] of every `[reg*4 + disp]` operand in fn's body (a dword table read)."""
    idx: dict[int, list[tuple[int, str]]] = {}
    for x in c.body(fn):
        m = re.search(r"\[(e[a-z]{2})\*4 \+ (0x[0-9a-f]+)\]", x.ops)
        if m:
            idx.setdefault(int(m.group(2), 16) - c.im.base, []).append((x.addr, m.group(1)))
    return idx


def _arty_tables(c) -> dict:
    """The scan's tables, measured: the source's values, each found as the one table action_destroy indexes whose
    bytes are those values, and the clamp's bound as the immediate before the TableRange load. path.h's tables are
    `const int` arrays, so each translation unit holds its own copy: mod_battle_fight (veh_combat.cpp), which turns
    the duel's offset into its target square, indexes copies of TableOffsetX / Y of its own, measured the same way."""
    if "TableRange[" not in c.source_fn_bodies().get("action_destroy", ""):
        ad = c.need("fn.action_destroy")
        idx = _indexed_tables(c, ad)
        n25 = []
        for x in c.body(ad):
            m = re.fullmatch(r"(e[a-z]{2}), 0x19", x.ops) if x.mnem == "cmp" else None
            if m and c.im.back(x.addr, 1)[0].mnem == "add" and c.im.back(x.addr, 1)[0].ops == f"{m.group(1)}, 1" and \
                    any(r == m.group(1) for uses in idx.values() for _a, r in uses):
                n25.append(x.addr)
        c.anchor("the release source's action_destroy scans no TableRange")
        c.check(len(n25) == 1, "the binary agrees: the scan's index steps `add r, 1 ; cmp r, 0x19` (it stops at the "
                "constant 25) and indexes a dword table", str([_hx(a) for a in n25]))
        raise Absent("the scan stops at offset 24 (up to 5.6): the engine's own 25-entry offsets cover it")
    if "_arty_tables" in c.got:
        return c.got["_arty_tables"]
    src = _path_h(c)
    c.check(all(src[n] for n in _PATH_H_TABLES) and src["MaxTableRange"] and
            len(src["TableOffsetX"]) == len(src["TableOffsetY"]) == src["TableRange"][-1] and
            len(src["TableRange"]) == src["MaxTableRange"] + 1, "path.h: TableOffsetX / Y hold TableRange's last count "
            "of entries, TableRange holds MaxTableRange + 1", str({k: (len(v) if isinstance(v, list) else v)
                                                                  for k, v in src.items()}))
    ad = c.need("fn.action_destroy")

    def find(fn, what, names):
        idx = _indexed_tables(c, fn)
        out = {}
        for n in names:
            v = src[n]
            hits = [a for a in idx if c.im.section_of(a) in (".rdata", ".data") and
                    list(struct.unpack_from(f"<{len(v)}i", c.im.img, a)) == v]
            out[n] = c.one(hits, f"tables {what} indexes whose {len(v)} dwords are path.h's {n}")
        return out, idx
    at, idx = find(ad, "action_destroy", _PATH_H_TABLES)
    load = c.one([a for a, _r in idx[at["TableRange"]]], "action_destroy's loads of TableRange")
    reg = dict(idx[at["TableRange"]])[load]
    before = c.im.back(load, 8)                         # nearest first

    def imm_of(r, upto):
        """The immediate `mov r, imm` sets among `before` past index `upto` (the nearest such move), else None."""
        for x in before[upto + 1:]:
            if x.mnem == "mov" and x.ops.startswith(f"{r}, "):
                m = re.fullmatch(rf"{r}, (0x[0-9a-f]+|\d+)", x.ops)
                return int(m.group(1), 0) if m else None
        return None
    gi = next((i for i, x in enumerate(before) if x.mnem == "cmovg" and x.ops.startswith(f"{reg}, ")), None)
    li = next((i for i, x in enumerate(before) if x.mnem == "cmovle" and x.ops.startswith(f"{reg}, ")), None)
    hi_imm = imm_of(before[gi].ops.split(", ")[1], gi) if gi is not None else None
    lo_imm = imm_of(before[li].ops.split(", ")[1], li) if li is not None else None
    c.check(gi is not None and li is not None and li < gi and hi_imm == src["MaxTableRange"] and lo_imm == 1,
            f"the TableRange load's index {reg} is clamped right before it: `cmovg {reg}, r` with r = "
            f"{src['MaxTableRange']} (MaxTableRange), then `cmovle {reg}, r'` with r' = 1 (clamp(Rules->artillery_max_rng, "
            "1, MaxTableRange))", " ; ".join(c.text(x.addr) for x in reversed(before)))
    # mod_battle_fight's own copies: the duel's target square is wrap(x + TableOffsetX[offset]), y + TableOffsetY[offset]
    bf = c.need("fn.mod_battle_fight")
    body = c.source_fn_bodies().get("mod_battle_fight", "")
    c.check(re.search(r"TableOffsetX\s*\[\s*offset\s*\]", body) is not None and
            re.search(r"TableOffsetY\s*\[\s*offset\s*\]", body) is not None,
            "the release source: mod_battle_fight reads TableOffsetX[offset] and TableOffsetY[offset]")
    fight, fidx = find(bf, "mod_battle_fight", ("TableOffsetX", "TableOffsetY"))
    regs = {r for n in fight for _a, r in fidx[fight[n]]}
    arg1 = _frame_arg0(c, bf) + 4
    reads = [u for n in ("TableOffsetX", "TableOffsetY") for u in fidx[fight[n]]]
    ok = _one_index_value(c, reads, arg1)
    # ... and those are its only references to the copies: no other displacement or immediate lies inside one (a
    # base + index read, a register loaded with the table's address) or near one. Near: a reference k bytes off a
    # copy reads it when the k comes back at run time -- from an operand (`mov eax, table-k` ; `[eax + ecx*4 + k]`)
    # or from the index itself (TableOffsetX[i - 1] is `[i*4 + table - 4]`, and `add r, 4` / `inc r` count no
    # displacement). A static read cannot tell such a reference from a neighbouring table's, so the reach is sized
    # from the function's own references: R is the distance of the nearest number it holds outside the copies, apart
    # from the known reads (0x5C on 5.6.1 and 5.6.2: the next table it indexes, past the X copy's end), and the build
    # is refused unless R exceeds the reach a biased reference needs -- _FIGHT_REACH_MIN, or the largest non-frame
    # displacement (_largest_disp) if that is more. Every reference within that need, or inside a copy, is named.
    # LIMIT: a copy's address that never appears as a number -- read from a pointer in memory, returned by a callee,
    # or a register stepped by more than the need from a reference that passed -- is not seen.
    copies = [(n, c.im.base + fight[n], 4 * len(src[n])) for n in ("TableOffsetX", "TableOffsetY")]
    need = max(_FIGHT_REACH_MIN, _largest_disp(c, bf))
    refs = _fight_refs(c, bf, copies, {a for a, _r in reads})
    near = [r for r in refs if r[0] <= need]
    reach = ("no other number" if not refs else "a number inside a copy" if refs[0][0] < 0 else
             f"R = 0x{refs[0][0]:X}: its nearest other reference, "
             f"{_hx(refs[0][4]) if refs[0][4] < c.im.base else '+' + _hx(refs[0][4] - c.im.base)}, lies 0x{refs[0][0]:X} "
             f"{refs[0][3]} the {refs[0][2]} copy's {'start' if refs[0][3] == 'before' else 'end'}")
    c.check(not near, "mod_battle_fight refers to its TableOffsetX / Y copies only at those indexed reads: no other "
            f"number it holds lies inside a copy or within 0x{need:X} bytes of either side of one, the larger of "
            f"0x{_FIGHT_REACH_MIN:X} and its largest non-frame displacement ({reach})",
            str([f"{_hx(a)} {c.text(a)} ({'inside' if d < 0 else f'0x{d:X} {side}'} the {n} copy)"
                 for d, a, n, side, _v in near[:4]]))
    c.check(ok, "a second route: mod_battle_fight reads both of its copies with one index register and one value of it, loaded from its "
            f"own 2nd argument ([esp+0x{arg1:X}], the duel's offset) -- the values match the scan's tables, so uimod's "
            "one copy names the square the battle is fought on", str(sorted(regs)))
    out = {"src": src, "at": at, "fight": fight}
    c.got["_arty_tables"] = out
    return out


def _table_recipe(key, name):
    @recipe(key, "aivis.fix3")
    def _(c):
        t = _arty_tables(c)
        c.anchor(f"path.h's {name} (the release source)")
        c.check(True, f"a second route: the DLL's .rdata holds the same {len(t['src'][name])} values at "
                f"+{_hx(t['at'][name])}, the table action_destroy's scan indexes")
        return " ".join(str(v) for v in t["src"][name])
    return _


_table_recipe("aivis.kTableOffsetX", "TableOffsetX")
_table_recipe("aivis.kTableOffsetY", "TableOffsetY")
_table_recipe("aivis.kTableRange", "TableRange")


def _table_at_recipe(key, part, name, who):
    @recipe(key, "aivis.fix3")
    def _(c):
        t = _arty_tables(c)
        c.anchor(f"the one .rdata table {who} indexes whose dwords are path.h's {name}")
        c.derived(f"aivis.k{name}")
        return t[part][name]
    return _


# uimod compares its own tables with these at install (thinkeraivis.cpp): a later build that moved or changed one
# leaves the duel group out instead of fighting on the wrong square
_table_at_recipe("aivis.kTableOffsetXAt", "at", "TableOffsetX", "action_destroy's scan")
_table_at_recipe("aivis.kTableOffsetYAt", "at", "TableOffsetY", "action_destroy's scan")
_table_at_recipe("aivis.kTableRangeAt", "at", "TableRange", "action_destroy's scan")
_table_at_recipe("aivis.kFightOffsetXAt", "fight", "TableOffsetX", "mod_battle_fight")
_table_at_recipe("aivis.kFightOffsetYAt", "fight", "TableOffsetY", "mod_battle_fight")


@recipe("aivis.kMaxTableRange", "aivis.fix3")
def _(c):
    t = _arty_tables(c)
    c.anchor("path.h's MaxTableRange (the release source)")
    c.check(True, "a second route: the scan clamps its TableRange index to it (the immediate before the load)")
    return t["src"]["MaxTableRange"]

# ---- fix 4: the hasty ask ---------------------------------------------------------------------------------------
def _arty_call(c, flags: int) -> int:
    aa, bf, vaf = c.need("fn.action_arty"), c.need("fn.mod_battle_fight"), c.need("cell.VehAttackFlags")
    out = []
    for s in c.calls_in(aa, bf):
        st, why = c.im.reaching(s, lambda x: x.ops.startswith("dword ptr [eax], ") and x.mnem == "mov")
        if why:
            raise Fail(f"the VehAttackFlags store before +{_hx(s)}: {why}")
        vals = {c.text(a).rsplit(", ", 1)[1] for a in st}
        loads = [c.im.back(a, 1)[0].ops for a in st]
        if vals == {f"{flags}"} and all(l == f"eax, dword ptr [0x{c.im.base + vaf:x}]" for l in loads):
            out.append(s)
    return c.one(out, f"mod_battle_fight calls in action_arty after *VehAttackFlags = {flags}")


@recipe("aivis.kArtySpCall", "aivis.fix4")
def _(c):
    s = _arty_call(c, 3)
    c.anchor("action_arty's mod_battle_fight call after `*VehAttackFlags = 3` (single player)")
    a2, a3 = c.arg_def(s, 2), c.arg_def(s, 3)
    c.check(a2.ops.endswith(", 1") and a3.ops.endswith(", 1"), "arguments 2 and 3 are the constants 1, 1")
    c.check(len(c.calls_in_extent(c.need("fn.action_arty"), c.need("fn.mod_battle_fight"))) == 2, "action_arty has "
            "exactly the two combat calls (single player, network check pass), counted by control flow")
    return s


@recipe("aivis.kArtyNetCall", "aivis.fix4")
def _(c):
    s = _arty_call(c, 1)
    c.anchor("action_arty's mod_battle_fight call after `*VehAttackFlags = 1` (the network check pass)")
    a2, a3 = c.arg_def(s, 2), c.arg_def(s, 3)
    c.check(a2.ops.endswith(", 1") and a3.ops.endswith(", 1") and s != c.need("aivis.kArtySpCall"),
            "arguments 2 and 3 are the constants 1, 1 (veh_action.cpp mod_battle_fight(veh_id, offset, 1, 1, 0)), and it "
            "is not the single-player call")
    return s


@recipe("frame.bf2", "aivis.fix4")
def _(c):
    bf2 = c.need("fn.mod_battle_fight_2")
    sl = c.entry_slots(bf2)
    c.anchor("mod_battle_fight_2's entry block, run symbolically: the slot each parameter and MapWin->cOwner lands in")
    for k in ("arg0", "arg5", "mapwin_owner"):
        if k not in sl:
            raise Fail(f"the entry block stores no {k}")
    c.check(len({sl["arg0"], sl["arg5"], sl["mapwin_owner"]}) == 3, "three distinct slots")
    speed = []
    for x in c.body(bf2):
        if c.im.img[x.addr] == 0xE8:
            a0, a1 = _arg_or_none(c, x.addr, 0), _arg_or_none(c, x.addr, 1)
            if a0 is not None and a1 is not None and a1.ops == "dword ptr [esp + 4], 0":
                try:
                    v = c.arg_value_def(x.addr, 0)
                except Fail:
                    continue
                if v.mnem == "mov" and _ops_disp(v.ops) == sl["arg0"]:
                    speed.append(x.addr)
    c.check(bool(speed), "a second route to the attacker-id slot: the body passes it as (slot, 0) to a call "
            "(veh_combat.cpp veh_speed(veh_id_atk, 0))")
    return sl


@recipe("w.bf2AtkIdStore", "aivis.fix4")
def _(c):
    sl = c.need("frame.bf2")
    a = sl["arg0@"]
    c.anchor("the entry's store of veh_id_atk (the 1st parameter)")
    c.derived("frame.bf2")
    return {"rva": a, "bytes": c.span(a, 1)}


@recipe("w.bf2MapWinOwnerStore", "aivis.fix4")
def _(c):
    sl = c.need("frame.bf2")
    a = sl["mapwin_owner@"]
    c.anchor("the entry's store of MapWin->cOwner (+0x23BD4)")
    c.derived("frame.bf2")
    return {"rva": a, "bytes": c.span(a, 1)}


@recipe("aivis.kAskSite", "aivis.fix4")
def _(c):
    bf2, sl = c.need("fn.mod_battle_fight_2"), c.need("frame.bf2")
    opt = sl["arg5"]
    out = []
    for x in c.body(bf2):
        if x.mnem == "jne" and x.ops.startswith("0x"):
            p1, p2 = c.im.back(x.addr, 2)
            m = re.fullmatch(r"(e[a-z]{2}), dword ptr \[ebp - (0x[0-9a-f]+)\]", p2.ops) if p2.mnem == "mov" else None
            if p1.mnem == "test" and m and p1.ops == f"{m.group(1)}, {m.group(1)}" and -int(m.group(2), 16) == opt:
                out.append((x.addr, int(x.ops, 16)))
    if len(out) != 1:
        raise Fail(f"`mov r, [option] ; test r, r ; jne` in mod_battle_fight_2: {len(out)}")
    j, t = out[0]
    c.got["_ask_jne"] = j
    c.anchor("the target of mod_battle_fight_2's `if (!option)` branch: `mov r, [ebp+option] ; test r, r ; jne <ask>` "
             "(the non-odds path)")
    bt = c.need("fn.break_treaty")
    c.check(any(a > t for a in c.calls_in(bf2, bt)), "the function goes on to call break_treaty (the treaty question "
            "the non-odds path asks first; installed by Thinker at engine 0x55F770)")
    x = c.insn(t)
    nx = c.nxt(t, 1)
    c.check(re.fullmatch(r"eax, byte ptr \[ebp - 0x[0-9a-f]+\]", x.ops) is not None and x.mnem == "movzx" and
            re.fullmatch(r"dword ptr \[ebp - 0x[0-9a-f]+\], eax", nx.ops) is not None and not c._reloc_bytes(x),
            "the displaced instruction is `movzx eax, byte [ebp-slot]` and the next stores eax (the register the "
            "stub replays into)", f"{x.mnem} {x.ops} / {nx.mnem} {nx.ops}")
    return t


@recipe("aivis.len.kAskSite", "aivis.fix4")
def _(c):
    t = c.need("aivis.kAskSite")
    n = c.site_len(t)
    c.lens["aivis.len.kAskSite"] = [n]
    c.anchor("the one instruction the stub replays")
    c.derived("aivis.kAskSite")
    return n


@recipe("aivis.replay.kAskSite", "aivis.fix4")
def _(c):
    t = c.need("aivis.kAskSite")
    c.anchor("the instruction the ask stub must replay")
    c.derived("aivis.kAskSite")
    return _norm(c.text(t))


@recipe("aivis.kAskResume", "aivis.fix4")
def _(c):
    t = c.need("aivis.kAskSite")
    r = t + c.insn(t).size
    c.anchor("the instruction after the displaced movzx")
    bad = c.gate_block(t, flags_dead=True)
    c.check(not bad, "from the site to the is_human call, every instruction is reached only by falling through and "
            "nothing reads the flags before writing them", str([_hx(b) for b in bad]))
    return r


@recipe("w.askSite", "aivis.fix4")
def _(c):
    t = c.need("aivis.kAskSite")
    c.anchor("the site and the store after it")
    c.derived("aivis.kAskSite")
    return {"rva": t, "bytes": c.span(t, 2)}


@recipe("w.askJne", "aivis.fix4")
def _(c):
    c.need("aivis.kAskSite")
    j = c.got["_ask_jne"]
    c.anchor("the `jne` into the site")
    c.derived("aivis.kAskSite")
    return {"rva": j, "bytes": c.span(j, 1)}


@recipe("aivis.kAskCancel", "aivis.fix4")
def _(c):
    bf2, j = c.need("fn.mod_battle_fight_2"), c.need("w.askJne")["rva"]
    # the odds path: the fall-through of that jne, ending `value = offense * k / (defense + 1); return value;`
    a, ep = c.nxt(j, 1).addr, None
    for _ in range(400):                                  # the fall-through path, following unconditional jumps
        x = c.insn(a)
        if x.mnem == "lea" and x.ops == "esp, [ebp - 0x10]":
            ep = x
            break
        if x.mnem == "jmp" and x.ops.startswith("0x"):
            a = int(x.ops, 16)
            continue
        if x.mnem in ("ret", "jmp"):
            break
        a += x.size
    if ep is None:
        raise Fail("no epilogue on the odds path within 200 instructions")
    c.anchor("the first epilogue on the odds path (the fall-through of the `if (!option)` jne)")
    seq = [f"{x.mnem} {x.ops}".strip() for x in c.im.walk(ep.addr, 8)]
    prev = c.im.back(ep.addr, 1)[0]
    c.check(seq == ["lea esp, [ebp - 0x10]", "pop ecx", "pop ebx", "pop esi", "pop edi", "pop ebp",
                    "lea esp, [ecx - 4]", "ret"] and prev.mnem == "idiv",
            "a bare epilogue that undoes the aligned entry frame, right after an idiv (`return offense * k / "
            "(defense + 1)`: the quotient is the return value)", f"{prev.mnem} / {seq}")
    return ep.addr


@recipe("w.askCancel", "aivis.fix4")
def _(c):
    a = c.need("aivis.kAskCancel")
    c.anchor("the epilogue's bytes")
    c.derived("aivis.kAskCancel")
    return {"rva": a, "bytes": c.span(a, 8)}


@recipe("w.bf2CombatTypeLoad", "aivis.fix4")
def _(c):
    bf2, sl = c.need("fn.mod_battle_fight_2"), c.need("frame.bf2")
    # find_defender(veh_id_def, veh_id_atk, combat_type): the call whose 2nd argument is the veh_id_atk slot
    out = []
    for x in c.body(bf2):
        if c.im.img[x.addr] != 0xE8:
            continue
        try:
            a1 = c.arg_value_def(x.addr, 1)
            a2 = c.arg_value_def(x.addr, 2)
        except Fail:
            continue
        if _ops_disp(a1.ops) == sl["arg0"] and a1.mnem == "mov" and a2.mnem == "mov" and _ops_disp(a2.ops) is not None \
                and a2.ops.startswith("eax, dword ptr [ebp"):
            out.append((x.addr, a2.addr))
    good = []
    for call, ld in out:
        w = _def_word_store(c, call)
        if w is not None:
            good.append((call, ld, w))
    if len(good) != 1:
        raise Fail(f"calls taking (?, veh_id_atk, [slot]) whose result becomes the defender word: {len(good)}")
    call, ld, w = good[0]
    c.got["_find_defender_call"] = call
    c.got["_def_word"] = w
    c.anchor("the 3rd argument of the one call taking (stack, veh_id_atk, slot) whose RESULT becomes the defender: "
             "find_defender(veh_id_def, veh_id_atk, combat_type), kept as a word then scaled by sizeof(VEH)")
    ct = _ops_disp(c.text(ld))
    c.check(any(x.mnem == "cmp" and _ops_disp(x.ops) == ct and x.ops.endswith(", 1") for x in c.body(bf2)) or
            any(x.mnem == "mov" and _ops_disp(x.ops) == ct and x.ops.endswith(", 1") for x in c.body(bf2)),
            "the slot is compared with / set to CT_CAN_ARTY (1) elsewhere in the function")
    return {"rva": ld, "bytes": c.span(ld, 1)}


def _def_word_store(c, call: int):
    """The `mov word [ebp-slot], ax ; imul eax, eax, 0x34` after `call` whose ax is the call's own result (directly,
    or reloaded from the slot the result was stored to right after the call); None when there is not exactly one."""
    after = c.nxt(call, 1)
    saved = _ops_disp(after.ops) if after.mnem == "mov" and after.ops.endswith(", eax") else None
    vehs = set(c.im.cells_holding(VA_VEHS, (".data", ".rdata")))
    out = []
    for x in c.im.walk(call, 40)[1:]:
        if not (x.mnem == "mov" and re.fullmatch(r"word ptr \[ebp - 0x[0-9a-f]+\], ax", x.ops) and
                c.text(c.nxt(x.addr, 1).addr) == "imul eax, eax, 0x34"):
            continue
        try:
            d1 = c.reg_def(x.addr, "eax")                            # movsx eax, word [R + 0xa]  (unit_id)
            m1 = re.fullmatch(r"eax, word ptr \[(e[a-z]{2}) \+ 0xa\]", d1.ops) if d1.mnem == "movsx" else None
            if not m1:
                continue
            d2 = c.reg_def(d1.addr, m1.group(1))                     # add R, [Vehs]
            m2 = re.fullmatch(rf"add {m1.group(1)}, dword ptr \[(0x[0-9a-f]+)\]", c.text(d2.addr))
            if not m2 or int(m2.group(1), 16) - c.im.base not in vehs:
                continue
            d3 = c.reg_def(d2.addr, m1.group(1))                     # imul R, <the call's result>, 0x34
            m3 = re.fullmatch(rf"imul {m1.group(1)}, (.+), 0x34", c.text(d3.addr))
        except Fail:
            continue
        if not m3:
            continue
        src = m3.group(1)
        if src.startswith("dword ptr [ebp - ") and saved is not None and _ops_disp(src) == saved:
            out.append(x.addr)
        elif re.fullmatch(r"e[a-z]{2}", src):
            try:
                if c.reg_def(d3.addr, src).addr == call:
                    out.append(x.addr)
            except Fail:
                pass
    return out[0] if len(out) == 1 else None


@recipe("w.bf2DefUnitWord", "aivis.fix4")
def _(c):
    c.need("w.bf2CombatTypeLoad")
    w = c.got["_def_word"]
    c.anchor("the `mov word [ebp-slot], ax` that keeps Vehs[find_defender(..)].unit_id (VEH+0xA) as a word")
    c.derived("w.bf2CombatTypeLoad")
    return {"rva": w, "bytes": c.span(w, 1)}


@recipe("w.bf2AtkFactionStore", "aivis.fix4")
def _(c):
    t = c.need("aivis.kAskSite")
    # right after the site: `mov [ebp-x], eax ; mov eax, [ebp-AF] ; mov [esp], eax ; call is_human`
    ld = c.im.walk(t, 4)[2]
    af = _ops_disp(ld.ops)
    if ld.mnem != "mov" or af is None:
        raise Fail(f"no slot load after the ask site ({ld.mnem} {ld.ops})")
    bf2 = c.need("fn.mod_battle_fight_2")
    st = [x for x in c.body(bf2) if x.mnem == "mov" and _ops_disp(x.ops) == af and x.ops.startswith("dword ptr [ebp")
          and x.ops.endswith(", eax")]
    fac = [x.addr for x in st if c.text(c.im.back(x.addr, 1)[0].addr).startswith("movzx eax, byte ptr [e")
           and c.text(c.im.back(x.addr, 1)[0].addr).endswith(" + 0xe]")]
    c.got["_atk_faction_slot"] = af
    c.anchor("the slot is_human(faction_id_atk) reads right after the ask site")
    c.check(len(st) == 1 and fac == [st[0].addr], "the function stores into that slot once, and that store is a "
            "VEH.faction_id byte (movzx [veh + 0xE])", f"{len(st)} stores")
    mz = c.im.back(st[0].addr, 1)[0]
    unit_reg = re.search(r"\[(e[a-z]{2}) \+ 0xe\]", mz.ops).group(1)
    idx = _veh_index_source(c, mz.addr, unit_reg)
    sl = c.need("frame.bf2")
    c.check(idx in (sl["arg0"], "arg0"), "a second route: that VEH is Vehs[veh_id_atk] -- its pointer traces back to "
            "Vehs + (the attacker-id slot or parameter) * 0x34", str(idx))
    return {"rva": st[0].addr, "bytes": c.span(st[0].addr, 1)}


@recipe("aivis.StubPreAttackT", "aivis.fix4")
def _(c):
    sl = c.need("frame.bf2")
    unit = _ops_disp(c.text(c.need("w.bf2DefUnitWord")["rva"]))
    ct = _ops_disp(c.text(c.need("w.bf2CombatTypeLoad")["rva"]))
    c.need("w.bf2AtkFactionStore")
    af = c.got["_atk_faction_slot"]
    site = _ops_disp(c.text(c.need("aivis.kAskSite")))
    c.anchor("the stub's six frame operands, each read from its witness: defender word, combat_type, MapWin owner, "
             "attacker faction, attacker id, and the displaced movzx's own slot")
    c.check(len({unit, ct, sl["mapwin_owner"], af, sl["arg0"]}) == 5, "five distinct slots")
    t = c.need("aivis.kAskSite")
    wit = {unit: [c.need("w.bf2DefUnitWord")["rva"]], sl["mapwin_owner"]: [sl["mapwin_owner@"]],
           af: [c.need("w.bf2AtkFactionStore")["rva"]], sl["arg0"]: [sl["arg0@"]]}
    # the replayed byte slot: written by the store of a VEH.faction_id byte
    probs = []
    for disp, allowed in wit.items():
        defs, why = c.slot_defs(t, disp, 2 if disp == unit else 4)
        if disp == af:                         # `int faction_id_atk = 0;` reaches the site when veh_id_atk < 0
            defs = {d for d in defs if c.text(d) != f"mov dword ptr [ebp - 0x{-af:x}], 0"}
        if why or not defs or not defs <= set(allowed):
            probs.append(f"{_operand('ebp', disp)}: {why or [_hx(d) + ' ' + c.text(d) for d in sorted(defs)]}")
    defs, why = c.slot_defs(t, ct)
    if why or not defs or not all(re.fullmatch(rf"(mov|or) dword ptr \[ebp - 0x{-ct:x}\], (0x[0-9a-f]+|\d+)", c.text(d))
                                  or _bool_store(c, d) for d in defs):
        probs.append(f"combat_type {_operand('ebp', ct)}: {why or [c.text(d) for d in sorted(defs)]}")
    defs, why = c.slot_defs(t, site, 1)
    if why or not defs or not all(re.fullmatch(rf"mov byte ptr \[ebp - 0x{-site:x}\], [a-d]l", c.text(d)) for d in defs):
        probs.append(f"replayed byte {_operand('ebp', site)}: {why or [c.text(d) for d in sorted(defs)]}")
    c.check(not probs, "on every path into the ask site each slot was last written by its own witness (the store the "
            "slot was identified by; combat_type only ever receives constants; the replayed byte a faction byte): "
            "nothing overwrites a slot before the stub reads it", "; ".join(probs))
    return [_operand("ebp", unit), _operand("ebp", ct), _operand("ebp", sl["mapwin_owner"]), _operand("ebp", af),
            _operand("ebp", sl["arg0"]), _operand("ebp", site)]


# ---- fix 1 (5.5; stood down on 5.6): the combat reveal ----------------------------------------------------------
@recipe("aivis.kRevealSite", "aivis.fix1")
def _(c):
    bf2 = c.need("fn.mod_battle_fight_2")
    ct = _ops_disp(c.text(c.need("w.bf2CombatTypeLoad")["rva"]))
    out = [x.addr for x in c.body(bf2) if x.mnem == "cmp" and x.ops == f"dword ptr [ebp - 0x{-ct:x}], 1"
           and c.nxt(x.addr, 1).mnem == "je" and int(c.nxt(x.addr, 1).ops, 16) - x.addr > 0x1000]
    s = c.one(out, "`cmp [combat_type], 1 ; je` skipping > 0x1000 bytes in mod_battle_fight_2")
    c.anchor("mod_battle_fight_2's branch split `cmp combat_type, 1 ; je <artillery>` (the je that skips the "
             "direct-combat body, > 0x1000 bytes; a WEAK anchor -- fix 1 is 5.5-only, stood down from 5.6)")
    j = c.nxt(s, 1)
    c.check(c.insn(s).size + j.size == 13 and j.size == 6, "7-byte cmp + 6-byte je: the 7 displaced bytes end on a boundary")
    return s


@recipe("aivis.len.kRevealSite", "aivis.fix1")
def _(c):
    s = c.need("aivis.kRevealSite")
    n = c.site_len(s)
    c.lens["aivis.len.kRevealSite"] = [n]
    c.anchor("the one instruction the stub replays")
    c.derived("aivis.kRevealSite")
    return n


@recipe("aivis.replay.kRevealSite", "aivis.fix1")
def _(c):
    s = c.need("aivis.kRevealSite")
    c.anchor("the instruction the reveal stub must replay")
    c.derived("aivis.kRevealSite")
    return _norm(c.text(s))


@recipe("aivis.kRevealResume", "aivis.fix1")
def _(c):
    s = c.need("aivis.kRevealSite")
    c.anchor("the je after the cmp")
    bad = c.gate_block(s)
    c.check(not bad, "the je is reached only by falling through from the cmp: no path skips the reveal stub",
            str([_hx(b) for b in bad]))
    return c.nxt(s, 1).addr


@recipe("w.revealSite", "aivis.fix1")
def _(c):
    s = c.need("aivis.kRevealSite")
    c.anchor("the cmp and the je")
    c.derived("aivis.kRevealSite")
    return {"rva": s, "bytes": c.span(s, 2)}


@recipe("w.revealAtkIdLoad", "aivis.fix1")
def _(c):
    bf2, sl = c.need("fn.mod_battle_fight_2"), c.need("frame.bf2")
    dra = c.cell(VA_VEH_DRAW_ATTACK_ID)
    xs = [x.addr for x in c.body(bf2) if x.mnem == "mov" and x.ops == f"esi, dword ptr [ebp - 0x{-sl['arg0']:x}]"
          and any(y.ops == f"eax, dword ptr [0x{c.im.base + dra:x}]" for y in c.im.walk(x.addr, 3))
          and any(y.ops == "dword ptr [eax], esi" for y in c.im.walk(x.addr, 5))]
    a = c.one(xs, "`mov esi, [veh_id_atk]` feeding *VehDrawAttackID = veh_id_atk in mod_battle_fight_2")
    c.anchor("the `mov esi, [veh_id_atk slot]` that stores it into *VehDrawAttackID (proves the slot the reveal stub pushes)")
    defs, why = c.slot_defs(a, sl["arg0"])
    c.check(not why and defs == {sl["arg0@"]}, "a second route: on every path the slot it loads was last written by "
            "the entry's store of veh_id_atk (memory reaching definition)", why or str([_hx(d) for d in defs]))
    return {"rva": a, "bytes": c.span(a, 1)}


@recipe("w.revealDefFactionLoad", "aivis.fix1")
def _(c):
    bf2 = c.need("fn.mod_battle_fight_2")
    t = c.need("aivis.kAskSite")
    st = c.nxt(t, 1)                     # mov [ebp-DF], eax  (faction_id_def, from the displaced movzx)
    df = _ops_disp(st.ops)
    xs = [x.addr for x in c.body(bf2) if x.mnem == "mov" and x.ops == f"esi, dword ptr [ebp - 0x{-df:x}]"
          and c.text(c.nxt(x.addr, 1).addr) == "mov dword ptr [esp], esi" and c.nxt(x.addr, 2).mnem == "call"]
    a = c.one(xs, "`mov esi, [faction_id_def] ; mov [esp], esi ; call` in mod_battle_fight_2")
    c.anchor("a call taking faction_id_def (the slot the ask site's store fills) as its 1st argument")
    defs, why = c.slot_defs(a, df)
    st = c.nxt(t, 1).addr
    c.check(not why and defs == {st}, "a second route: on every path the slot it loads was last written by the ask "
            "site's store (faction_id_def)", why or str([_hx(d) for d in defs]))
    c.got["_def_faction_slot"] = df
    return {"rva": a, "bytes": c.span(a, 2, 1)}


@recipe("aivis.StubCombatRevealT", "aivis.fix1")
def _(c):
    sl = c.need("frame.bf2")
    c.need("w.revealDefFactionLoad")
    ct = _ops_disp(c.text(c.need("w.bf2CombatTypeLoad")["rva"]))
    c.anchor("faction_id_def (w.revealDefFactionLoad), veh_id_atk (frame.bf2) and combat_type (w.bf2CombatTypeLoad) slots")
    site = c.need("aivis.kRevealSite")
    df = c.got["_def_faction_slot"]
    probs = []
    for disp, ok_def in ((sl["arg0"], lambda d: d == sl["arg0@"]),
                         (df, lambda d: c.text(d) == f"mov dword ptr [ebp - 0x{-df:x}], eax")):
        defs, why = c.slot_defs(site, disp)
        if why or not defs or not all(ok_def(d) for d in defs):
            probs.append(f"{_operand('ebp', disp)}: {why or [c.text(d) for d in sorted(defs)]}")
    c.check(not probs, "at the reveal site itself, veh_id_atk's slot was last written by the entry's store and "
            "faction_id_def's by its eax store, on every path", "; ".join(probs))
    return [_operand("ebp", df), _operand("ebp", sl["arg0"]), _operand("ebp", ct)]


_WIDTH = {"byte": 1, "word": 2, "dword": 4, "fword": 6, "qword": 8, "tbyte": 10, "xmmword": 16, "ymmword": 32}


def _aliases(r: str) -> set[str]:
    """A 32-bit register and every part of it an instruction can write."""
    if r in ("eax", "ebx", "ecx", "edx"):
        return {r, r[1:], r[1] + "l", r[1] + "h"}
    return {r, r[1:]}


def _may_write_field(x: TI.Insn, field: int, c=None, stride: int = VEH_SIZE) -> bool:
    """Whether x may write the byte at <struct pointer> + field: a store of any width through any non-frame base, with
    or without an index register, whose displacement range covers it -- also modulo the struct's size (a pointer to
    the next / previous unit in an array loop: [r-0xD] is +0x27 of the unit before) and through a base that a `lea`
    set to a field address (with `c`: the base's one reaching definition); and any string store (rep stos / movs),
    which no displacement bounds. A frame slot ([ebp..] / [esp..]) and an absolute address are not a struct field."""
    if x.mnem.startswith("rep") or (x.mnem in ("stosb", "stosw", "stosd", "movsb", "movsw", "movsd") and "es:[edi]" in x.ops):
        return True
    m = re.match(r"(\w+) ptr (?:[cdefgs]s:)?\[([^\]]+)\]", x.ops)
    if not m or x.mnem in ("cmp", "test", "push", "bt") or m.group(1) not in _WIDTH:
        return False
    inner = m.group(2).replace(" ", "")
    base = re.match(r"(e[a-z]{2})", inner)
    if not base or base.group(1) in ("ebp", "esp"):
        return False
    d = 0
    dm = re.search(r"([+-])(0x[0-9a-f]+|\d+)$", inner)
    if dm and not re.fullmatch(r"e[a-z]{2}", dm.group(2)):
        d = int(dm.group(2), 0) * (-1 if dm.group(1) == "-" else 1)
    if c is not None:
        try:
            df = c.reg_def(x.addr, base.group(1))
        except Fail:
            df = None
        if df is not None and df.mnem == "lea":          # a field address: lea r, [b (+ i*s) +/- d]
            lm = re.fullmatch(r"e[a-z]{2}, \[[^\]]*?(?: ([+-]) (0x[0-9a-f]+|\d+))?\]", df.ops)
            if lm and lm.group(2):
                d += int(lm.group(2), 0) * (-1 if lm.group(1) == "-" else 1)
        elif df is not None and df.mnem in ("add", "sub"):   # ... or add r, imm on a struct pointer
            am = re.fullmatch(rf"{base.group(1)}, (0x[0-9a-f]+|\d+)", df.ops)
            if am:
                d += int(am.group(1), 0) * (-1 if df.mnem == "sub" else 1)
    if d >= 0x400000:                                     # an absolute array base: offsets count from the unit array
        d -= VA_VEHS
    w = _WIDTH[m.group(1)]
    return d <= field < d + w or (stride and any((d + k - field) % stride == 0 for k in range(min(w, stride))))


def _callees_write_visibility(c, bf2: int) -> bool:
    """Whether what mod_battle_fight_2 calls may write a visibility: the release source's bodies it calls by name, and
    its direct callees in thinker.dll (one that cannot be walked, a thunk, counts as may)."""
    bodies = c.source_fn_bodies()
    called = set(re.findall(r"\b(\w+)\s*\(", bodies.get("mod_battle_fight_2", ""))) & set(bodies)
    if any(re.search(r"\bvisibility\s*[|&^+-]?=(?!=)", bodies[f]) for f in called):
        return True
    for f in c.callees(bf2):
        try:
            if any(_may_write_field(y, 0x27) for y in c.body(f)):
                return True
        except Fail:
            return True
    return False


# ---- the network game's sync diagnostics (netsync; observation only) ---------------------------------------------
# uimod's netsync.cpp: entry detours on the functions Thinker's own network turn loop calls per faction, the bombard
# order and the battle; the calls of Thinker's net_upkeep port through its NetDaemon_synch pointer (its resynch
# switch); and the reveal of the attacker in mod_battle_fight_2.
# (No item of this group is ever Absent: the group is uimod's from 5.6 on (GROUP_SINCE), so on an older build it stands
# down, and on a pinned one whatever is not found fails -- a person decides, the table never just drops the key.)
@recipe("fn.faction_upkeep", "aivis.netsync")
def _(c):
    return c.installed(0x527290)


@recipe("fn.mod_enemy_turn", "aivis.netsync")
def _(c):
    return c.installed(0x5295C0, also=(0x528289,))


@recipe("aivis.kThinkerFactionUpkeep", "aivis.netsync")
def _(c):
    fn = c.need("fn.faction_upkeep")
    c.anchor("= fn.faction_upkeep, entry-detoured")
    c.entry_cover(fn, ("faction_upkeep",), installed_at=(0x527290,))
    c.caller_fn_census(fn, "faction_upkeep")
    c.arity(fn, 1, ("faction_upkeep",))
    return fn


@recipe("aivis.kThinkerEnemyTurn", "aivis.netsync")
def _(c):
    fn = c.need("fn.mod_enemy_turn")
    c.anchor("= fn.mod_enemy_turn, entry-detoured")
    c.entry_cover(fn, ("mod_enemy_turn",), installed_at=(0x5295C0, 0x528289))
    c.caller_fn_census(fn, "mod_enemy_turn")
    c.arity(fn, 1, ("mod_enemy_turn",))
    return fn


@recipe("aivis.kModBattleFight2", "aivis.netsync")
def _(c):
    fn = c.need("fn.mod_battle_fight_2")
    c.anchor("= fn.mod_battle_fight_2, entry-detoured (the battle wrapper that finishes the reveal line)")
    c.entry_cover(fn, ("mod_battle_fight_2",), installed_at=(0x506ADE, 0x568B1C, 0x5697AC, 0x56A2E2))
    c.caller_fn_census(fn, "mod_battle_fight_2")
    c.arity(fn, 7, ("mod_battle_fight_2",))
    return fn


@recipe("fn.action_destroy_entry", "aivis.netsync")
def _(c):
    fn = c.need("fn.action_destroy")
    c.anchor("Thinker's action_destroy, entry-detoured (the bombard order line)")
    c.entry_cover(fn, ("action_destroy",), installed_at=(0x4CAA50,))
    c.caller_fn_census(fn, "action_destroy")
    c.arity(fn, 4, ("action_destroy",))
    return fn


def _entry_head(key, fnkey, name, n_args):
    @recipe(key, "aivis.netsync")
    def _(c):
        fn = c.need(fnkey)
        lens = c.detour_lens(fn, esp_args=n_args)
        n = _pick(lens, name)
        c.lens[key] = lens
        c.anchor(f"{name}'s entry: the shortest run of whole, movable instructions of at least {MIN_DETOUR} bytes "
                 "(uimod copies it verbatim and compares it whole)")
        rel = [r for r in range(fn - 3, fn + n) if r in c.im.relocs and r + 4 > fn]
        c.check(not rel, "nothing relocated in the copied bytes (uimod compares and copies them as they are)",
                str([_hx(r) for r in rel]))
        c.derived(fnkey)
        return c.im.bytes_at(fn, n).hex(" ").upper()
    return _


_entry_head("aivis.kFactionUpkeepHead", "aivis.kThinkerFactionUpkeep", "faction_upkeep", 1)
_entry_head("aivis.kEnemyTurnHead", "aivis.kThinkerEnemyTurn", "mod_enemy_turn", 1)
_entry_head("aivis.kBattleFight2Head", "aivis.kModBattleFight2", "mod_battle_fight_2", 7)
_entry_head("aivis.kDestroyHead", "fn.action_destroy_entry", "action_destroy", 4)


@recipe("fn.net_upkeep", "aivis.netsync")
def _(c):
    c.anchor("Thinker's net_upkeep port: the one function referencing its \"Failed GAME checksum - resynch\" log text")
    s = c.im.strings_equal(b"Failed GAME checksum - resynch")
    src_most = max((len(re.findall(r"(?<![\w.>])NetDaemon_synch\s*\(", b)) for b in c.source_fn_bodies().values()),
                   default=0)
    cells = c.im.cells_holding(VA_NET_DAEMON_SYNCH, (".data", ".rdata"))
    per_fn: dict[int, int] = {}
    for cl in cells:
        for a in c.im.cell_calls.get(cl, []):
            f = c.im.func_of(a)[0]
            per_fn[f] = per_fn.get(f, 0) + 1
    bin_most = max(per_fn.values(), default=0)
    if not s and src_most < 2 and bin_most < 2 and "net_upkeep" not in c.source_fn_bodies():
        raise Fail("the release source defines no net_upkeep, no Thinker function calls NetDaemon_synch more than "
                     "once (source or binary), and no resynch log text: no net_upkeep port (Thinker's own network "
                     "upkeep is 5.6 and later)")
    st = c.string(b"Failed GAME checksum - resynch")
    fns = {c.im.func_of(a)[0] for a in c.im.dll_refs.get(st, [])}
    fn = c.one(fns, "the function referencing \"Failed GAME checksum - resynch\"")
    fu = c.need("fn.faction_upkeep")
    c.check(bool(c.calls_in(fn, fu)) and c.source_calls_in("net_upkeep", "faction_upkeep") > 0,
            "a second route: it calls the faction_upkeep Thinker installs at engine 0x527290, as the release "
            "source's net_upkeep does")
    return fn


@recipe("aivis.kNetSynchPtr", "aivis.netsync")
def _(c):
    x = c.cell(VA_NET_DAEMON_SYNCH)
    c.anchor(f"the dword holding engine NetDaemon_synch 0x{VA_NET_DAEMON_SYNCH:X}, the only one code references")
    c.cell_is_read_only_pointer(x)
    n_src = c.source_calls("NetDaemon_synch")
    n_bin = len(c.im.cell_calls.get(x, []))
    c.check(n_src == n_bin, f"a census: the release source calls NetDaemon_synch {n_src} time(s); the binary calls "
            f"through the cell {n_bin} time(s) (a copy of the pointer in a register would be a call the list misses)",
            f"source {n_src}, binary {n_bin}")
    return x


@recipe("aivis.kNetResynchCalls", "aivis.netsync")
def _(c):
    c.anchor("every call of net_upkeep through the NetDaemon_synch cell (its resynch switch)")
    nu = c.need("fn.net_upkeep")
    if nu is None:
        raise Fail("no net_upkeep port on this build")
    cell = c.need("aivis.kNetSynchPtr")
    every = sorted(c.cell_calls_in(nu, cell))
    ext = c.extent(nu)
    sws = sorted({j for j in c._switch_targets() if j in ext})
    owners = {}
    for j in sws:
        cut = c.block_start(j)
        # the bounds check's own block (`cmp idx, n ; ja default` falling through, or `jbe` jumping to the table jmp):
        # the one reachable way into the jmp's block is a conditional branch -> cut at that branch's block
        pr = [a for a in (c.im.preds(cut) or []) if a in ext]
        if len(pr) == 1 and c.insn(pr[0]).mnem.startswith("j") and c.insn(pr[0]).mnem != "jmp":
            cut = c.block_start(pr[0])
        open_ = c.reach_avoiding(nu, cut)
        dom = [a for a in every if a not in open_]
        if dom:
            owners[j] = dom
    j = c.one(list(owners), "a switch in net_upkeep whose dispatch block every one of a set of NetDaemon_synch "
                            "calls lies behind")
    xs = owners[j]
    # the source: the NetDaemon_synch calls inside net_upkeep's switch, and the ones outside it
    body = c.source_fn_bodies().get("net_upkeep", "")
    inside, k = [], 0
    for m in re.finditer(r"\bswitch\s*\(", body):
        i = body.index("{", m.end())
        d, e = 0, i
        while True:
            d += {"{": 1, "}": -1}.get(body[e], 0)
            if d == 0:
                break
            e += 1
        n = len(re.findall(r"(?<![\w.>])NetDaemon_synch\s*\(", body[i:e]))
        if n:
            inside.append(n)
    n_all = c.source_calls_in("net_upkeep", "NetDaemon_synch")
    c.check(len(inside) == 1 and inside[0] == len(xs) and n_all - inside[0] == len(every) - len(xs),
            f"the release source's net_upkeep calls NetDaemon_synch {inside} time(s) inside one switch and "
            f"{n_all - sum(inside)} outside; the binary's switch dominates {len(xs)} cell calls and "
            f"{len(every) - len(xs)} lie elsewhere in the function",
            f"source switch {inside}, source all {n_all}, binary switch {len(xs)}, binary all {len(every)}")
    # (each is `call dword ptr [cell]`, FF 15 + the cell's address, 6 bytes: what cell_of_call matches; no check of its own)
    lo, hi = xs[0] + 6, xs[-1] + 6
    others = [a for a in c.im.cell_calls.get(cell, []) if a not in xs and lo <= a + 6 <= hi]
    c.check(not others, "no other call through the cell returns inside [first + 6, last + 6] (uimod tells a resynch "
            "by its return address lying in that range)", str([_hx(o) for o in others]))
    return xs


@recipe("at.netRevealStore", "aivis.netsync")
def _(c):
    c.anchor("mod_battle_fight_2's one store of a VEH.visibility byte (+0x27) whose value is an old visibility byte OR "
             "(1 << cl) -- `veh_atk->visibility |= (1 << faction_id_def)`")
    bf2 = c.need("fn.mod_battle_fight_2")
    # every write of a visibility byte, however spelled: the source's assignments to any `.visibility` /
    # `->visibility`, the binary's writes of any form and width that cover a VEH+0x27 byte
    n_src = len(re.findall(r"\bvisibility\s*[|&^+-]?=(?!=)", c.source_fn_bodies().get("mod_battle_fight_2", "")))
    vis_bin = [x.addr for x in c.body(bf2) if _may_write_field(x, 0x27, c)]
    out = []
    for x in c.body(bf2):
        m = re.fullmatch(r"byte ptr \[(e[a-z]{2}) \+ 0x27\], ([a-d])l", x.ops)
        if x.mnem != "mov" or not m:
            continue
        try:
            o = c.reg_def(x.addr, f"e{m.group(2)}x")
            if o.mnem != "or":
                continue
            ra, rb = o.ops.split(", ")
            old, sh = c.reg_def(o.addr, ra), c.reg_def(o.addr, rb)
            mo = re.fullmatch(r"e[a-z]{2}, byte ptr \[(e[a-z]{2}) \+ 0x27\]", old.ops)
            if not (old.mnem == "movzx" and mo and sh.mnem == "shl" and sh.ops == f"{rb}, cl"):
                continue
            one, cl = c.reg_def(sh.addr, rb), c.reg_def(sh.addr, "ecx")
            base, p = c.reg_def(old.addr, mo.group(1)), c.reg_def(x.addr, m.group(1))
        except Fail:
            continue
        if one.mnem == "mov" and one.ops == f"{rb}, 1":
            out.append((x.addr, old, base, cl, p))
    # a reveal moved into a helper is still a reveal: Absent also needs the functions mod_battle_fight_2 calls to write
    # no visibility (source: the bodies it calls by name; binary: its direct callees in thinker.dll)
    if n_src == 0 and not vis_bin and not _callees_write_visibility(c, bf2):
        raise Fail("neither the release source's mod_battle_fight_2 nor what it calls (no assignment to a visibility) "
                     "nor the binary's (no write covering a VEH+0x27 byte) writes a unit's visibility")
    c.check(n_src == 1, "the release source's mod_battle_fight_2 writes a visibility once (the binary's candidate "
            f"stores: {len(out)})", f"source {n_src}")
    hit = c.one([o[0] for o in out], "a `mov byte [reg+0x27], <movzx byte [reg'+0x27]> | (1 << cl)` in mod_battle_fight_2")
    st, old, base, cl, p = next(o for o in out if o[0] == hit)
    bodies = c.source_fn_bodies()
    called = set(re.findall(r"\b(\w+)\s*\(", bodies.get("mod_battle_fight_2", ""))) & set(bodies)
    revealers = sorted(f for f in called if re.search(r"\bvisibility\s*[|&^+-]?=(?!=)", bodies[f]))
    c.check(set(revealers) <= REVEAL_CALLEES_KNOWN, "every function mod_battle_fight_2 calls directly that writes a "
            f"visibility is a known one ({sorted(REVEAL_CALLEES_KNOWN)}): a change in kind next to the reveal, for a "
            "person to review (one level, .cpp bodies: a change-of-shape detector, not a proof of coverage)",
            str(revealers))
    c.check(vis_bin == [st], "it is the only write of any form or width covering a VEH+0x27 byte in mod_battle_fight_2's "
            "own body, as the source writes one (the reveal line observes THIS reveal; units revealed by what the battle "
            "calls -- spot_stack, spot_loc, ... -- are not its business)", str([f"{_hx(a)} {c.text(a)}" for a in vis_bin]))
    df = _ops_disp(c.text(c.need("aivis.kAskSite")))       # faction_id_def's byte slot (the ask site's movzx)
    atk = _ops_disp(c.text(c.need("aivis.kNerveSite")))    # veh_atk's pointer slot (the nerve block's state store)
    at_st = c.reg_def(st, "ecx")
    c.check(cl.mnem == "movzx" and "byte ptr" in cl.ops and _ops_disp(cl.ops) == df and at_st.addr == cl.addr,
            f"a second route: cl is the byte in the ask site's faction_id_def slot ({_operand('ebp', df)}), and it is "
            "still the definition of ecx reaching the store, on every path (the stub reads cl there)",
            f"{c.text(cl.addr)} / at the store: {c.text(at_st.addr)}")
    c.check(all(y.mnem == "mov" and _ops_disp(y.ops) == atk for y in (base, p)),
            f"a second route: the unit read and the unit written are both loaded from the slot the nerve block's "
            f"veh_atk state store goes through ({_operand('ebp', atk)})", f"{c.text(base.addr)} / {c.text(p.addr)}")
    old, base, cl = old.addr, base.addr, cl.addr
    c.got["_net_reveal"] = {"store": st, "old": old, "base": base, "cl": cl, "atk": atk, "df": df}
    return st


@recipe("aivis.kNetRevealSite", "aivis.netsync")
def _(c):
    c.anchor("the instruction before the reveal store, through the store: the jmp needs five bytes and the store "
             "is three")
    st = c.need("at.netRevealStore")
    if st is None:
        raise Fail("no attacker reveal on this build")
    prev = c.im.back(st, 1)[0]
    site = prev.addr
    n = prev.size + c.insn(st).size
    c.check(5 <= n <= MAX_DETOUR and c.movable(prev) and c.movable(c.insn(st)) and prev.mnem == "mov",
            f"two whole movable `mov`s of five to {MAX_DETOUR} bytes", f"{c.text(site)} / {c.text(st)}")
    c.check(not c.interior_targets(site, n), "nothing branches into the replaced bytes (every path to the store "
            "passes the jmp)", str([_hx(t) for t in c.interior_targets(site, n)]))
    c.no_relocs(site, n, "the reveal stub's replaced (and replayed) bytes")
    r = c.got["_net_reveal"]
    w = c.im.regs_rw(prev)[1]
    sm = re.fullmatch(r"byte ptr \[(e[a-z]{2}) \+ 0x27\], ([a-d])l", c.insn(st).ops)
    reads = _aliases(sm.group(1)) | _aliases(f"e{sm.group(2)}x") | _aliases("ecx")
    c.check(not (reads & w) and not _may_write_field(prev, 0x27),
            f"the first replayed instruction writes none of the registers the stub reads before it replays (the "
            f"store's unit pointer {sm.group(1)}, its value {sm.group(2)}l, the faction cl) nor a visibility byte",
            f"{c.text(site)} writes {sorted(w)}")
    sl = c.need("frame.bf2")
    defs, why = c.slot_defs(site, sl["arg0"])
    c.check(not why and defs == {sl["arg0@"]}, "at the site the attacker id slot the stub pushes was last written by "
            "the entry's store of veh_id_atk, on every path", why or str([_hx(d) for d in defs]))
    c.got["_net_reveal_site"] = (site, n)
    return site


def _net_site(c) -> tuple[int, int]:
    """(site, length) of the reveal stub's jmp; Absent when this build has no attacker reveal."""
    if c.need("aivis.kNetRevealSite") is None:
        raise Fail("no attacker reveal on this build")
    return c.got["_net_reveal_site"]


@recipe("aivis.len.kNetRevealSite", "aivis.netsync")
def _(c):
    site, n = _net_site(c)
    c.lens["aivis.len.kNetRevealSite"] = [n]
    c.anchor("the two instructions the stub replays")
    c.derived("aivis.kNetRevealSite")
    return n


@recipe("aivis.kNetRevealResume", "aivis.netsync")
def _(c):
    site, n = _net_site(c)
    nxt = c.insn(site + n)
    c.anchor("the instruction after the store")
    c.derived("aivis.kNetRevealSite")
    return nxt.addr


@recipe("aivis.replay.kNetRevealSite", "aivis.netsync")
def _(c):
    site, n = _net_site(c)
    st = c.need("at.netRevealStore")
    c.anchor("the two instructions the reveal stub must replay")
    c.derived("aivis.kNetRevealSite")
    return _norm(c.text(site)) + " ; " + _norm(c.text(st))


@recipe("aivis.StubNetRevealT", "aivis.netsync")
def _(c):
    site, n = _net_site(c)
    sl = c.need("frame.bf2")
    c.anchor("the attacker id slot (frame.bf2) and the frame operand of the replayed first instruction")
    c.derived("aivis.kNetRevealSite")
    return [_operand("ebp", sl["arg0"]), _operand("ebp", _ops_disp(c.text(site)))]


@recipe("w.netRevealOldVis", "aivis.netsync")
def _(c):
    _net_site(c)
    r = c.got["_net_reveal"]
    run = c.im.walk(r["base"], 40)
    k = next((i + 1 for i, x in enumerate(run) if x.addr == r["old"]), 0)
    c.anchor("the load of veh_atk's pointer through the load of its old visibility byte")
    c.check(k > 0 and all(c.im.preds(x.addr) == [run[i].addr] for i, x in enumerate(run[1:k])),
            "the pointer load precedes the old-byte load in one straight run (nothing enters between them)")
    c.derived("at.netRevealStore")
    return {"rva": r["base"], "bytes": c.span(r["base"], k)}


@recipe("w.netRevealStore", "aivis.netsync")
def _(c):
    _net_site(c)
    r = c.got["_net_reveal"]
    run = c.im.walk(r["cl"], 40)
    k = next((i + 1 for i, x in enumerate(run) if x.addr == r["store"]), 0)
    c.anchor("the load of the defending faction byte through the store, and the opcode of the jump after it")
    c.check(k > 0 and all(c.im.preds(x.addr) == [run[i].addr] for i, x in enumerate(run[1:k])),
            "the faction load precedes the store in one straight run (the check covers the shift and the store)")
    return {"rva": r["cl"], "bytes": c.span(r["cl"], k, 2)}


# ---- text: the base-window painters and the version label ------------------------------------------------------
LABELS = {
    "eco": b"Eco-Damage: %d%%", "sat_n": b"N +%d", "sat_m": b"M +%d", "sat_e": b"E +%d",
    "stockpile": b"Stockpile: %d per turn", "pop": b"Pop: %d / %d / %d / %d", "boom": b"Population Boom",
    "staple": b"Nerve Staple: %d turns",
}
#: the uimod rows (thinkertext.cpp kSites): label -> (painter, cell, mode, what, a y check)
TEXT_ROWS = [
    ("eco", "fn.BaseWin_draw_misc_eco_damage", "text.kPtrWriteL3", "P",
     "BaseWin_draw_misc_eco_damage: the engine's x,y, scaled by our chain already", None),
    ("sat_n", "fn.BaseWin_draw_farm_set_font", "text.kPtrWriteL3", "S", "satellite nutrient line (x1 + 5, y2 - 64)", -64),
    ("sat_m", "fn.BaseWin_draw_farm_set_font", "text.kPtrWriteL3", "S", "satellite mineral line (x1 + 5, y2 - 50)", -50),
    ("sat_e", "fn.BaseWin_draw_farm_set_font", "text.kPtrWriteL3", "S", "satellite energy line (x1 + 5, y2 - 36)", -36),
    ("version", "fn.window_scale_load_pcx", "text.kPtrWriteL3", "L",
     "window_scale_load_pcx: the version label at (20, H - 32) on the menu-time backgrounds", None),
    ("stockpile", "fn.BaseWin_draw_farm_set_font", "text.kPtrWriteRightL5", "S", "stockpile energy line (x2 - 5, y2 - 36)", -36),
    ("pop", "fn.BaseWin_draw_energy_set_text_color", "text.kPtrWriteRightL5", "N",
     "Pop: T/W/D/S (690, 381): renumbered with the would-be totals", 381),
    ("boom", "fn.BaseWin_draw_energy_set_text_color", "text.kPtrWriteRightL5", "S", "pop boom (690, 402)", 402),
    ("staple", "fn.BaseWin_draw_energy_set_text_color", "text.kPtrWriteRightL5", "S", "nerve staple turns (690, 423)", 423),
]


def _label_recipe(name, default):
    @recipe(f"label.{name}", "text")
    def _(c):
        x = c.label(default)
        c.anchor(f"the .data char array initialised to {default.decode()!r}")
        key = {"sat_n": "label_sat_nutrient", "sat_m": "label_sat_mineral", "sat_e": "label_sat_energy",
               "stockpile": "label_stockpile_energy", "pop": "label_pop_size", "boom": "label_pop_boom",
               "staple": "label_nerve_staple", "eco": "label_eco_damage"}[name]
        k = c.string(key.encode())
        spans = [c.im.func_of(a) for a in c.im.dll_refs.get(k, [])]      # the parser region holding the key's compare
        c.check(any(lo <= r < hi for lo, hi in spans for r in c.im.dll_refs.get(x, [])), f"a second route: the thinker.ini parser that matches "
                f"\"{key}\" also references it (main.cpp parse_format_args)")
        return x
    return _


for _n, _d in LABELS.items():
    _label_recipe(_n, _d)


def _text_site(c, row) -> int:
    name, fnkey, cellkey, mode, what, y = row
    fn, cell = c.need(fnkey), c.need(cellkey)
    calls = sorted(a for a in c.extent(fn) if c.im.cell_of_call(a) == cell)
    if name == "eco":
        s = c.one(calls, "Buffer_write_l_3 calls in BaseWin_draw_misc_eco_damage")
        c.anchor("BaseWin_draw_misc_eco_damage's one Buffer_write_l_3 call")
        lab = c.need("label.eco")
        c.check(bool(c.refs_in(fn, lab)), "the painter formats label_eco_damage (the one it replaces the text with)")
        return s
    if name == "version":
        s = c.one(calls, "Buffer_write_l_3 calls in window_scale_load_pcx")
        c.anchor("window_scale_load_pcx's one Buffer_write_l_3 call")
        a1, a3 = c.arg_def(s, 1), c.arg_def(s, 3)
        c.check(a1.ops.endswith(", 0x14") and a3.ops.endswith(", 0x64"), "x = 20 and len = 100 (gui.cpp "
                "Buffer_write_l_3(This, buf, 20, conf.window_height-32, 100))")
        return s
    # the painter's labels: each write is the first call through the cell after its label is referenced
    lab = c.need(f"label.{name}")
    refs = c.refs_in(fn, lab)
    r = c.one(refs, f"references to label_{name} in {fnkey[3:]}")
    after = [a for a in calls if a > r]
    others = [c.need(f"label.{n}") for n, f2, *_ in TEXT_ROWS if f2 == fnkey and n != name]
    nxt_lab = min([a for o in others for a in c.refs_in(fn, o) if a > r] or [1 << 30])
    s = c.one([a for a in after if a < nxt_lab], f"{cellkey[5:]} calls between label_{name} and the next label "
              "this painter formats")
    c.anchor(f"in {fnkey[3:]}: the one call through the {cellkey.split('.')[-1]} cell between the reference to "
             f"label_{name} and the next label")
    a2 = c.arg_def(s, 2)
    if y > 0:
        c.check(a2.ops == f"dword ptr [esp + 8], 0x{y:x}", f"its y argument is the constant {y} (basewin.cpp)", a2.ops)
    else:
        m = re.fullmatch(r"dword ptr \[esp \+ 8\], (e[a-z]{2})", a2.ops)
        d = c.reg_def(a2.addr, m.group(1)) if m else a2
        ok = m is not None and (re.fullmatch(rf"lea {m.group(1)}, \[e[a-z]{{2}} - 0x{-y:x}\]", c.text(d.addr)) or
                                re.fullmatch(rf"sub {m.group(1)}, 0x{-y:x}", c.text(d.addr)))
        c.check(bool(ok), f"its y argument is formed as y2 - {-y} (basewin.cpp): `lea r, [y2 - {-y}]` or "
                f"`sub r, {-y}`", f"{a2.ops} <- {c.text(d.addr)}")
    return s


@recipe("text.kSites", "text")
def _(c):
    want: dict[tuple[str, str], int] = {}
    for _n, fnkey, cellkey, *_ in TEXT_ROWS:
        want[(fnkey, cellkey)] = want.get((fnkey, cellkey), 0) + 1
    for fnkey in sorted({r[1] for r in TEXT_ROWS}):
        ext = c.extent(c.need(fnkey))
        for cellkey, va in (("text.kPtrWriteL3", VA_WRITE_L3), ("text.kPtrWriteRightL5", VA_WRITE_RIGHT_L5)):
            cell = c.need(cellkey)
            calls = [a for a in ext if c.im.cell_of_call(a) == cell]
            refs = [a for a in c.im.dll_refs.get(cell, []) if a in ext]
            direct = [a for a in c.im.eng_refs.get(va, []) if a in ext]
            n = want.get((fnkey, cellkey), 0)
            c.check(len(calls) == n and sorted(refs) == sorted(calls) and not direct,
                    f"{fnkey[3:]} reaches {cellkey[5:]} exactly {n} time(s), all as `call [cell]` (by control flow, cold "
                    "parts too; no load of the cell, no direct engine address): no unlisted text write",
                    f"{len(calls)} calls, refs {[_hx(a) for a in refs]}, direct {[_hx(a) for a in direct]}")
    for fnkey in sorted({r[1] for r in TEXT_ROWS}):
        ext = c.extent(c.need(fnkey))
        other = sorted({c.im.u32(cc) for cc in (c.im.cell_of_call(a) for a in ext) if cc is not None
                        if c.im.u32(cc) in TEXT_WRITERS and c.im.u32(cc) not in (VA_WRITE_L3, VA_WRITE_RIGHT_L5)})
        other_direct = sorted({v for v in TEXT_WRITERS for a in c.im.eng_refs.get(v, []) if a in ext})
        c.check(not other and not other_direct, f"{fnkey[3:]} calls no other engine text writer (Buffer_write_*): a "
                "line drawn by one would be unlisted", str([_hx(v) for v in other + other_direct]))
        drawing = _text_closure_drawers(c, c.need(fnkey))
        c.check(not drawing, f"nothing {fnkey[3:]} reaches -- its Thinker callees, transitively, tail calls and data-cell "
                "thunks included -- writes text through an engine writer (the release source's Buffer_*write* / "
                "*wrap* functions): no line drawn one or more calls away", "; ".join(drawing[:6]))
    rows = []
    for row in TEXT_ROWS:
        s = _text_site(c, row)
        rows.append({"site": s, "ptr": "kPtrWriteL3" if row[2].endswith("L3") else "kPtrWriteRightL5", "mode": row[3],
                     "what": row[4]})
    c.got["_text_order"] = [r[0] for r in TEXT_ROWS]
    return sorted(rows, key=lambda r: (r["ptr"], r["site"]))   # one order: by cell, then by site (uimod's table)


@recipe("text.kLabelPopSize", "text")
def _(c):
    c.anchor("= label.pop")
    c.derived("label.pop")
    return c.need("label.pop")


@recipe("text.kLabelPopSizeRef", "text")
def _(c):
    fn, lab = c.need("fn.BaseWin_draw_energy_set_text_color"), c.need("label.pop")
    a = c.one(c.refs_in(fn, lab), "references to label_pop_size in BaseWin_draw_energy_set_text_color")
    c.anchor("the painter's one reference to label_pop_size")
    c.check(c.text(a) == f"mov dword ptr [esp + 8], 0x{c.im.base + lab:x}", "it is snprintf's format argument "
            "(snprintf(buf, StrBufLen, label_pop_size, ...))", c.text(a))
    return a


# ---- leaderfree (5.5; stood down on 5.6) ------------------------------------------------------------------------
@recipe("leaderfree.kThLabel", "leaderfree")
def _(c):
    x = c.string(b"WILLYFREE")
    c.anchor("the string \"WILLYFREE\" (the freed-leader popup label)")
    c.check(c.im.func_of(c.im.dll_refs[x][0])[0] == c.need("fn.probe"), "referenced from probe")
    return x


@recipe("leaderfree.kThImage", "leaderfree")
def _(c):
    x = c.string(b"fac_escape_sm.pcx")
    c.anchor("the string \"fac_escape_sm.pcx\" (that popup's image)")
    c.check(all(c.im.func_of(a)[0] == c.need("fn.probe") for a in c.im.dll_refs[x]), "referenced from probe only")
    return x


@recipe("leaderfree.kThPushes", "leaderfree")
def _(c):
    img, lab, pr = c.need("leaderfree.kThImage"), c.need("leaderfree.kThLabel"), c.need("fn.probe")
    xs = [a for a in c.refs_in(pr, img) if c.text(a) == f"mov dword ptr [esp + 4], 0x{c.im.base + img:x}"
          and c.text(c.nxt(a, 1).addr) == f"mov dword ptr [esp], 0x{c.im.base + lab:x}"]
    a = c.one(xs, "`mov [esp+4], image ; mov [esp], label` in probe")
    c.anchor("probe's argument stores of (WILLYFREE, fac_escape_sm.pcx)")
    c.check(c.im.cell_of_call(c.nxt(a, 2).addr) == c.need("leaderfree.kThPointer"), "the next instruction calls through "
            "the NetMsg_pop_2 cell (anchored on its engine address)")
    return a


@recipe("leaderfree.kThCall", "leaderfree")
def _(c):
    a, cell = c.need("leaderfree.kThPushes"), c.need("leaderfree.kThPointer")
    x = c.nxt(a, 2)
    c.anchor("the instruction after the two argument stores")
    if not (c.im.cell_of_call(x.addr) == cell and x.size == 6):
        raise Fail("the instruction after the stores is not a 6-byte call through the NetMsg_pop_2 cell")
    c.derived("leaderfree.kThPushes")
    return x.addr


@recipe("leaderfree.kThSetSlot", "leaderfree")
def _(c):
    pr = c.need("fn.probe")
    xs = [x for x in c.im.walk(pr, 60) if x.mnem == "mov" and re.fullmatch(r"dword ptr \[ebp - 0x[0-9a-f]+\], esi", x.ops)]
    # veh_fc_id = Vehs[veh_id].faction_id: the first frame store of esi after `movzx esi, byte [.. + 0xe]`
    out = []
    for x in xs:
        d = c.reg_def(x.addr, "esi")
        if d.mnem == "movzx" and d.ops.startswith("esi, byte ptr [") and d.ops.endswith(" + 0xe]"):
            out.append(x.addr)
    a = c.one(out, "probe's entry-block stores of veh_fc_id (esi = movzx VEH+0x0E)")
    c.anchor("probe's first frame store of veh_fc_id (esi = Vehs[veh_id].faction_id, its reaching definition)")
    push = c.need("leaderfree.kThPushes")
    gates, why = c.im.reaching(push, lambda x: _owner_gate_load(c, x))
    c.check(not why and len(gates) == 1 and _ops_disp(c.text(next(iter(gates)))) == _ops_disp(c.text(a)),
            "a second route: the message's own gate (the last frame load compared with MapWin->cOwner on every "
            "path into it) reads this slot", why or str([_hx(g) for g in gates]))
    return a


def _owner_gate_load(c, x) -> bool:
    """`mov reg, [ebp-slot]` compared within four instructions against a MapWin->cOwner read."""
    if x.mnem != "mov" or not re.fullmatch(r"e[a-z]{2}, dword ptr \[ebp - 0x[0-9a-f]+\]", x.ops):
        return False
    win = [f"{y.mnem} {y.ops}" for y in c.im.walk(x.addr, 5)]
    return any(f"+ 0x{MAPWIN_OWNER:x}]" in w for w in win) and any(w.startswith("cmp") for w in win)


@recipe("leaderfree.kThReadSlot", "leaderfree")
def _(c):
    push = c.need("leaderfree.kThPushes")
    defs, why = c.im.reaching(push, lambda x: _owner_gate_load(c, x))
    if why or len(defs) != 1:
        raise Fail(f"frame loads compared with MapWin->cOwner on the paths into the message: {why or len(defs)}")
    a = defs.pop()
    c.anchor("the last frame load compared with MapWin->cOwner on every path into the message (its own gate)")
    s = c.need("leaderfree.kThSetSlot")
    c.check(_ops_disp(c.text(a)) == _ops_disp(c.text(s)), "a second route: it reads the slot probe's entry fills with "
            "veh_fc_id")
    return a


@recipe("leaderfree.kExpectThSetSlot", "leaderfree")
def _(c):
    c.anchor("the set-slot instruction's bytes")
    c.derived("leaderfree.kThSetSlot")
    return c.span(c.need("leaderfree.kThSetSlot"), 1)


@recipe("leaderfree.kExpectThReadSlot", "leaderfree")
def _(c):
    c.anchor("the read-slot instruction's bytes")
    c.derived("leaderfree.kThReadSlot")
    return c.span(c.need("leaderfree.kThReadSlot"), 1)


@recipe("leaderfree.StubFreedThinker", "leaderfree")
def _(c):
    st, call = c.need("leaderfree.kThSetSlot"), c.need("leaderfree.kThCall")
    slot = _ops_disp(c.text(st))
    c.anchor("the veh_fc_id slot, as the stub reads it at the message's call")
    defs, why = c.slot_defs(call, slot)
    bad = []
    for d in defs:
        if d == st:
            continue
        m = re.fullmatch(rf"mov dword ptr \[ebp - 0x{-slot:x}\], (e[a-z]{{2}})", c.text(d))
        if not m:                               # a re-store is fine only when it writes back a load of the same slot
            bad.append(d)
            continue
        src = c.reg_def(d, m.group(1))
        if not (src.mnem == "mov" and _ops_disp(src.ops) == slot and src.ops.startswith(f"{m.group(1)}, dword ptr [ebp")):
            bad.append(d)
    c.check(not why and defs and not bad, "on every path into the message's call the slot was last written by the "
            "entry's veh_fc_id store, or by a store of a value loaded from that same slot (memory reaching definition)",
            why or str([f"{_hx(b)} {c.text(b)}" for b in bad]))
    n_args = [k for k in range(4) if _arg_or_none(c, call, k) is not None]
    c.check(n_args == [0, 1], "the message's call passes exactly two stack arguments (label, image): the stub, called "
            "in its place, forwards [esp+8] and [esp+4]", str(n_args))
    return ["esp+0x8", "esp+0x4", _operand("ebp", slot)]


# ==== Thinker's own ports of engine functions (uimod's thinkerport.cpp; the "ports" groups) ==========================
# >>> BEGIN the ports region. Everything this region needs is declared inside it (its INSTALLS / INSTALL_PROPS /
# >>> GROUP_SINCE entries are added here, not in the tables at the top of the file), so it merges beside any other
# >>> recipe work without touching it.
#
# From 5.6.2 Thinker replaces whole engine functions with its own C++ (patch.cpp: a write_jump at the engine entry,
# or the engine's vtable slot rewritten) and CALLS ITS OWN COPIES DIRECTLY, so a hook of uimod's at, or inside, the
# engine original runs for the engine's callers only, or never. uimod therefore hooks the ENTRY of Thinker's port:
# every caller passes it, Thinker's direct E8 calls and the engine's callers that arrive through the entry's jump.
#   ports.console   Console_human_turn (the update prompt's turn-begin signal; hudsync (a)) and Console_veh_turn
#                   (hudsync (b))
#   ports.mapwin    MapWin_set_center (Modern Control Set: the camera options at its entry; the hover line by an
#                   entry + exit pair that hides the dest-line global from the port's one read of it)
#   ports.rails     Thinker's BaseWin_on_status makes the base screen's one slide_show / slide_hide call each
#                   through its own pointers: uimod points both at the exe's rail thunks
# What each hook assumes about the port is a second check here, so a later build that breaks it fails the run.
VA_CONSOLE_HUMAN_TURN, VA_CONSOLE_VEH_TURN, VA_MAPWIN_SET_CENTER = 0x514050, 0x513B90, 0x46B1F0
VA_BASEWIN_ON_STATUS, VA_BASEWIN_IFACE_VTBL = 0x41DAD0, 0x66A3B8
VA_SLIDE_SHOW, VA_SLIDE_HIDE = 0x45D440, 0x45D970
VA_WORLDWIN_SET_WORLD_MAP, VA_CONTROL_TURN_MOVE, VA_GAME_STATE = 0x4C3990, 0x9B2070, 0x9A64C0
VA_DEST_LINE_VEH, VA_DRAW_MY_DEST, VA_GRAPHICWIN_FILL = 0x6874C4, 0x4B4BF0, 0x5D5250
CONSOLE_MOVE_MODE, CONSOLE_VEH_ID = 0x23BD8, 0x23BDC    # Console (MapWin 0x9156B0) +: InVehMode, VehID

INSTALLS.update({
    VA_CONSOLE_HUMAN_TURN: ("jump", "Console_human_turn"), VA_CONSOLE_VEH_TURN: ("jump", "Console_veh_turn"),
    VA_MAPWIN_SET_CENTER: ("jump", "MapWin_set_center"),
})
INSTALL_PROPS.update({
    "Console_human_turn": ("calls", VA_CONSOLE_VEH_TURN),            # gamewin.cpp: `waited |= Console_veh_turn(This)`
    "Console_veh_turn": ("engcall", (0x532570, "NetDaemon_action")),  # gamewin.cpp: `NetDaemon_action(NetState, ..)`
    "MapWin_set_center": ("engcall", (VA_DRAW_MY_DEST, "draw_my_dest")),   # mapwin.cpp: `draw_my_dest(dest_veh_id)`
})
GROUP_SINCE["ports"] = "v5.6.2"


def _thiscall(c, fn: int, name: str, n_stack: int) -> None:
    """fn is `__thiscall name(This, n_stack stack arguments)`: the hook reads ecx as This and the stack arguments at
    [esp+4..]; the release header declares it so, the body reads ecx before writing it and never eax / edx, and every
    return pops exactly the stack arguments."""
    decl = None
    for f in sorted(Path(c.src).glob("*.h")):
        t = re.sub(r"//[^\n]*", "", f.read_text(encoding="utf-8", errors="replace"))
        m = re.search(rf"\b__thiscall\s+{re.escape(name)}\s*\(([^()]*)\)\s*;", t)
        if m:
            decl = [x for x in m.group(1).split(",") if x.strip() and x.strip() != "void"]
            break
    c.check(decl is not None and len(decl) == n_stack + 1, f"the release header declares `__thiscall {name}` with This "
            f"and {n_stack} stack parameter(s)", f"declaration {decl}")
    c.check(c.live_in(fn, {"ecx"}, call_reads=False) is not None and c.live_in(fn, {"eax", "edx"}, call_reads=False) is None,
            f"{name} reads ecx before writing it (This) and neither eax nor edx (no other register argument)")
    rets = [x for x in c.body(fn) if x.mnem in ("ret", "retf")]
    want = "" if n_stack == 0 else _disp(4 * n_stack)
    c.check(bool(rets) and all(x.mnem == "ret" and x.ops == want for x in rets),
            f"every return of {name} is `ret{' ' + want if want else ''}` (the callee pops its {n_stack} stack "
            "argument(s))", str([f"{_hx(x.addr)} {x.mnem} {x.ops}" for x in rets]))


def _own_exits(c, fn: int, name: str) -> None:
    """Nothing but fn's own `ret` leaves fn. uimod's leave hook swaps a call's return address and waits for the port
    ITSELF to return through it, popping the port's own stack arguments; a jump out of the body -- a tail call,
    direct, conditional or through a table -- would hand that return to another function's epilogue, with another
    count of arguments popped. (Ctx.extent stops at another function's entry without a word: the check is here.)"""
    ext = c.extent(fn)
    out = []
    for x in c.body(fn):
        if not x.mnem.startswith(("j", "loop")):
            continue
        if x.ops.startswith("0x"):
            targets = [int(x.ops, 16)]
        else:
            targets = c._switch_targets().get(x.addr)
            if not targets:
                out.append(f"+{_hx(x.addr)} {x.mnem} {x.ops} (indirect)")
                continue
        out += [f"+{_hx(x.addr)} {x.mnem} -> +{_hx(t)}" for t in targets if t not in ext or t == fn]
    c.check(not out, f"no jump leaves {name}'s body or re-enters its entry: its only way out is its own `ret` (a leave "
            "hook returns through the port's own return)", str(out))


def _port_source_calls(c, name: str) -> int:
    """Calls of a __thiscall port in the release source's .cpp files (comments, strings and asserts removed), its own
    definition aside. (Ctx.source_calls recognises a definition by a plain or __cdecl signature only.)"""
    return c.source_memo(("port_calls", name), lambda: sum(
        len(re.findall(rf"(?<![\w.>])(?<!__thiscall ){re.escape(name)}\s*\(", e["text"]))
        for suffix, e in c.source_files() if suffix == ".cpp"))


def _port_source_defs(c, name: str) -> int:
    return c.source_memo(("port_defs", name), lambda: sum(
        len(re.findall(rf"\b__thiscall {re.escape(name)}\s*\(", e["text"]))
        for suffix, e in c.source_files() if suffix == ".cpp"))


def _port_entry(key: str, fnkey: str, group: str, site: int, name: str, n_stack: int, marker):
    """One entry-hooked port: `fnkey` = the function patch_setup jumps the engine's `site` to; `key` = the same
    address with everything the entry hook stands on; `key + "Head"` = the bytes the hook's jump displaces.
    `marker` = (kind, engine VA, what): an operand the release source uses in this function only -- every code
    reference to it in the whole DLL must lie in this one body (an inlined copy of the port would carry it too)."""
    @recipe(fnkey, group)
    def _fn(c):
        return c.installed(site)

    @recipe(key, group)
    def _(c):
        fn = c.need(fnkey)
        c.anchor(f"= {fnkey}, entry-hooked: Thinker's own {name}, which patch_setup jumps the engine's 0x{site:X} to")
        tw = c.twins(fn)
        c.check(not tw, f"no other function is a byte-for-byte twin of {name}", str([_hx(t) for t in tw]))
        c.not_installed(fn, name, (site,))
        c.caller_fn_census(fn, name)
        n_src, n_def, n_bin = _port_source_calls(c, name), _port_source_defs(c, name), len(c.im.callers(fn))
        c.check(n_def == 1, f"the release source defines `__thiscall {name}` once", f"{n_def} definitions")
        c.check(n_bin >= n_src > 0, f"the binary holds no fewer E8 calls of {name} than the release source spells "
                f"({n_bin} against {n_src}: a call the compiler duplicated shows as more, an inlined copy as fewer)",
                f"source {n_src}, binary {n_bin}")
        kind, va, what = marker
        ext = c.extent(fn)
        if kind == "direct":
            refs = list(c.im.eng_refs.get(va, []))
        else:
            refs = list(c.im.dll_refs.get(c.cell(va), []))
        c.check(bool(refs) and all(r in ext for r in refs), f"every code reference in the DLL to {what} (0x{va:X}, "
                f"used by {name} alone in the release source) lies in this one body: no inlined or cloned copy of "
                "the port exists", str([_hx(r) for r in refs if r not in ext]))
        uses = {f for f, body in c.source_fn_bodies().items() if re.search(rf"(?<![\w.>]){re.escape(what)}\b", body)}
        c.check(uses == {name}, f"the release source uses {what} in {name} only", str(sorted(uses)))
        _thiscall(c, fn, name, n_stack)
        _own_exits(c, fn, name)
        c.check(any(c.im.cell_of_call(x.addr) is not None for x in c.body(fn)), f"{name} calls engine functions "
                "through pointers, so its callers treat every call-clobbered register as lost across it (GCC's "
                "-fipa-ra cannot narrow that for a function with an indirect call)")
        if n_stack:
            c.stack_args(c.im.callers(fn), n_stack, name)
        return fn

    @recipe(key + "Head", group)
    def _head(c):
        fn = c.need(key)
        lens = c.detour_lens(fn, esp_args=n_stack or None)
        n = _pick(lens, name)
        c.anchor(f"{name}'s entry: the shortest run of whole, movable instructions of at least {MIN_DETOUR} bytes "
                 "(uimod compares it whole, copies it to its trampoline and writes its jump over it)")
        rel = [r for r in range(fn - 3, fn + n) if r in c.im.relocs and r + 4 > fn]
        c.check(not rel, "nothing relocated in the copied bytes (uimod compares and copies them as they are)",
                str([_hx(r) for r in rel]))
        c.derived(key)
        return c.im.bytes_at(fn, n).hex(" ").upper()
    return _


_port_entry("ports.kHumanTurn", "fn.Console_human_turn", "ports.console", VA_CONSOLE_HUMAN_TURN, "Console_human_turn",
            0, ("direct", 0x90D930, "dword_90D930"))
_port_entry("ports.kVehTurn", "fn.Console_veh_turn", "ports.console", VA_CONSOLE_VEH_TURN, "Console_veh_turn",
            0, ("direct", 0x93F664, "dword_93F664"))
_port_entry("ports.kSetCenter", "fn.MapWin_set_center", "ports.mapwin", VA_MAPWIN_SET_CENTER, "MapWin_set_center",
            3, ("cell", VA_DRAW_MY_DEST, "draw_my_dest"))


def _stores(c, addrs) -> list[str]:
    """The memory-writing instructions among `addrs` (stack pushes and compares aside), registers spelled `r`."""
    out = []
    for a in sorted(addrs):
        x = c.insn(a)
        if x.mnem in ("cmp", "test", "push", "pop", "call", "lea", "nop") or x.mnem.startswith("j") or "[" not in x.ops:
            continue
        dst = x.ops.split(", ")[0]
        if "[" in dst:
            out.append(re.sub(r"\be[a-ds][xipl]\b", "r", f"{x.mnem} {x.ops}"))
    return out


@recipe("at.humanTurnModeRead", "ports.console")
def _(c):
    """hudsync (a) runs at the port's ENTRY; the engine's stub ran after the function's opening block, right before
    its move-mode test. The two are the same only while that opening block neither reads nor writes what the fix
    reads and writes (MapWin->InVehMode, This->VehID, MultiplayerActive, GameState bit 0x80, ControlTurnMove) --
    measured here: the block's one call and its every store."""
    fn = c.need("ports.kHumanTurn")
    ext = c.extent(fn)
    ctm = c.cell(VA_CONTROL_TURN_MOVE)
    reads = sorted(a for a in c.im.dll_refs.get(ctm, []) if a in ext)
    if not reads:
        raise Fail("Console_human_turn never reads ControlTurnMove")
    first = reads[0]
    c.anchor("the port's first read of ControlTurnMove (its `if (*ControlTurnMove)`), then its load of "
             "MapWin->InVehMode: where the engine's own hudsync stub sat")
    before = c.region(fn, first)
    c.check(all(r >= first for r in reads) and c.reach_avoiding(fn, first) == before,
            "everything the port runs before that read is one block that always arrives at it")
    calls = [a for a in sorted(before) if c.insn(a).mnem == "call"]
    c.check(len(calls) == 1 and c.im.cell_of_call(calls[0]) == c.cell(VA_WORLDWIN_SET_WORLD_MAP),
            "the block's one call is WorldWin_set_world_map, through Thinker's pointer to the engine's (the engine's "
            "own function made the same call first)", str([f"{_hx(a)} {c.text(a)}" for a in calls]))
    want = sorted(["mov dword ptr [0x90d930], 0", "and dword ptr [r], 0xfffffbff", "mov dword ptr [r], 1",
                   "mov dword ptr [r + 0x23d1c], 0", "and dword ptr [r], 0xf7ffffff"])
    got = sorted(_stores(c, before))
    c.check(got == want, "the block's stores are exactly the engine's own five (dword_90D930 = 0, GameState &= ~0x400, "
            "dword_93A940 = 1, This->field_23D1C = 0, each unit's state &= ~0x8000000): nothing the fix reads is "
            "written before the port's move-mode test", str(got))
    touched = [a for a in sorted(before) for x in [c.insn(a)]
               if re.search(rf"\+ 0x({CONSOLE_MOVE_MODE:x}|{CONSOLE_VEH_ID:x})\]", x.ops)]
    cells = {c.cell(VA_MULTIPLAYER)} | set(c.im.cells_holding(VA_MAPWIN, (".data", ".rdata")))
    touched += [a for a in sorted(before) if any(a in c.im.dll_refs.get(k, []) for k in cells)]
    c.check(not touched, "the block reads neither MapWin->InVehMode, This->VehID nor MultiplayerActive",
            str([f"{_hx(a)} {c.text(a)}" for a in touched]))
    # ... and right after the ControlTurnMove test the port loads MapWin->InVehMode to choose set_move / set_view
    mode = None
    for x in c.im.walk(first, 8)[1:]:
        m = re.fullmatch(rf"(e[a-z]{{2}}), dword ptr \[(e[a-z]{{2}}) \+ 0x{CONSOLE_MOVE_MODE:x}\]", x.ops) if x.mnem == "mov" else None
        if m:
            d = c.reg_def(x.addr, m.group(2))
            cm = re.fullmatch(r"e[a-z]{2}, dword ptr \[(0x[0-9a-f]+)\]", d.ops) if d.mnem == "mov" else None
            if cm and c.im.u32(int(cm.group(1), 16) - c.im.base) == VA_MAPWIN:
                mode = x.addr
                break
    if mode is None:
        raise Fail("no load of MapWin->InVehMode right after the port's ControlTurnMove test")
    return mode


@recipe("at.setCenterDestRead", "ports.mapwin")
def _(c):
    """The hover line's entry + exit pair hides the dest-line unit (dword_6874C4) from the port for the length of one
    call. That equals skipping the port's overlay fill and its draw_my_dest call only while the port reads the global
    ONCE, before both, and both hang on that one value -- and while nothing else in the DLL reads it at all."""
    fn = c.need("ports.kSetCenter")
    ext = c.extent(fn)
    refs = list(c.im.eng_refs.get(VA_DEST_LINE_VEH, []))
    c.anchor("the one instruction in the whole DLL that references the engine's dest-line unit (0x6874C4): "
             "MapWin_set_center's load of it")
    at = c.one(refs, "code reference to engine 0x6874C4")
    x = c.insn(at)
    m = re.fullmatch(r"(e[a-z]{2}), dword ptr \[0x6874c4\]", x.ops) if x.mnem == "mov" else None
    c.check(at in ext and bool(m), "it is a load, inside the port", f"{_hx(at)} {x.mnem} {x.ops}")
    fill, dest = c.cell(VA_GRAPHICWIN_FILL), c.cell(VA_DRAW_MY_DEST)
    fills, dests = c.cell_calls_in(fn, fill), c.cell_calls_in(fn, dest)
    c.check(len(fills) == 1 and len(dests) == 1 and c.im.dll_refs.get(dest, []) == dests,
            "the port makes one call through its GraphicWin_fill pointer and the DLL's only call through its "
            "draw_my_dest pointer", f"fill {[_hx(a) for a in fills]}, draw_my_dest {[_hx(a) for a in dests]}")
    for what, call in (("the overlay fill", fills[0]), ("draw_my_dest", dests[0])):
        c.check(call not in c.reach_avoiding(fn, at), f"{what} is reached only through that load",
                f"+{_hx(call)} is reachable without passing +{_hx(at)}")
    body = c.source_fn_bodies().get("MapWin_set_center", "")
    c.check(len(re.findall(r"\bdword_6874C4\b", body)) == 1 and
            re.search(r"dest_veh_id\s*=\s*\*dword_6874C4\s*;\s*if\s*\(\s*dest_veh_id\s*>=\s*0", body) is not None and
            re.search(r"if\s*\(\s*dest_veh_id\s*>=\s*0\s*\)\s*\{\s*draw_my_dest\(dest_veh_id\)", body) is not None and
            sum(len(re.findall(r"\bdword_6874C4\b", b)) for b in c.source_fn_bodies().values()) == 1,
            "the release source reads dword_6874C4 once, in MapWin_set_center, and makes both the overlay fill and "
            "draw_my_dest conditional on `dest_veh_id >= 0` (a negative value skips both)")
    return at


@recipe("ports.kBaseWinOnStatus", "ports.rails")
def _(c):
    """Thinker's BaseWin_on_status: not a write_jump (so no install pair) but a rewrite of the engine's BaseWin
    interface vtable slot, compiled inline into patch_setup -- `cmp eax, 0x41DAD0` (the slot must hold the engine's
    handler or Thinker's) and then the store of Thinker's function into the slot."""
    cmps = [a for a in c.im.eng_refs.get(VA_BASEWIN_ON_STATUS, [])
            if c.insn(a).mnem == "cmp" and c.insn(a).ops.endswith(f", 0x{VA_BASEWIN_ON_STATUS:x}")]
    c.anchor("the function patch_setup stores into the engine's BaseWin interface vtable slot 0x66A3B8, right after "
             "its check that the slot holds the engine's BaseWin_on_status (0x41DAD0)")
    at = c.one(cmps, "compare of a value with the engine's BaseWin_on_status address")
    fns = []
    for x in c.im.walk(at, 8)[1:]:
        m = re.fullmatch(r"dword ptr \[(e[a-z]{2})\], (0x[0-9a-f]+)", x.ops) if x.mnem == "mov" else None
        if m and (x.addr + x.size - 4) in c.im.relocs and c.im.in_text(int(m.group(2), 16) - c.im.base):
            d = c.reg_def(x.addr, m.group(1))
            slot = re.fullmatch(rf"{m.group(1)}, (0x[0-9a-f]+)", d.ops) if d.mnem == "mov" else None
            cell = re.fullmatch(rf"{m.group(1)}, dword ptr \[(0x[0-9a-f]+)\]", d.ops) if d.mnem == "mov" else None
            holds = int(slot.group(1), 16) if slot else c.im.u32(int(cell.group(1), 16) - c.im.base) if cell else None
            if holds == VA_BASEWIN_IFACE_VTBL:
                fns.append(int(m.group(2), 16) - c.im.base)
    fn = c.one(fns, "store of a thinker.dll function into the vtable slot 0x66A3B8")
    c.check(fn in c.im.entries, "the stored address is a function entry")
    pc = c.patch_cpp()
    c.check(len(re.findall(r"write_word\(\s*\(int32_t\)\s*&BaseWinIfaceVtbl\[0\]\s*,\s*0x0*41DAD0\s*,\s*\(int32_t\)\s*"
                           r"BaseWin_on_status\s*\)", pc, re.I)) == 1 and
            len(re.findall(r"\bBaseWinIfaceVtbl\b", pc)) == 3 and
            any(re.search(r"\bBaseWinIfaceVtbl\s*=\s*\(void\*\*\s*\)\s*0x0*66A3B8\b", e["text"], re.I)
                for _s, e in c.source_files()),
            "patch.cpp: one write_word(&BaseWinIfaceVtbl[0], 0x41DAD0, BaseWin_on_status), the slot's only write, and "
            "the release source's BaseWinIfaceVtbl is 0x66A3B8")
    _thiscall(c, fn, "BaseWin_on_status", 1)
    return fn


def _slide_ptr(key: str, va: int, name: str):
    @recipe(key, "ports.rails")
    def _(c):
        fn = c.need("ports.kBaseWinOnStatus")
        cell = c.cell(va)
        c.anchor(f"Thinker's own pointer to the engine's {name}: the one code-referenced dword holding 0x{va:X}")
        c.cell_is_read_only_pointer(cell)
        users, calls = list(c.im.dll_refs.get(cell, [])), c.cell_calls_in(fn, cell)
        c.check(len(users) == 1 and calls == users and not c.im.eng_refs.get(va),
                f"the pointer has ONE user in the whole DLL, a call inside Thinker's BaseWin_on_status, and no code "
                f"holds the engine address itself: re-pointing it changes that one call and nothing else",
                f"users {[_hx(u) for u in users]}, calls in on_status {[_hx(a) for a in calls]}, "
                f"direct {[_hx(a) for a in c.im.eng_refs.get(va, [])]}")
        c.check(c.source_calls(name) == 1 and c.source_calls_in("BaseWin_on_status", name) == 1 and
                re.search(rf"\b{name}\(win, 0\)", c.source_fn_bodies().get("BaseWin_on_status", "")) is not None,
                f"the release source calls {name} once, as `{name}(win, 0)` in BaseWin_on_status")
        n_args = [k for k in range(4) if _arg_or_none(c, calls[0], k) is not None]
        c.check(n_args == [0, 1], f"the call passes exactly two stack arguments (cdecl {name}(win, 0)), what the "
                "exe's rail thunk forwards", str(n_args))
        return cell
    return _


_slide_ptr("ports.kSlideShowPtr", VA_SLIDE_SHOW, "slide_show")
_slide_ptr("ports.kSlideHidePtr", VA_SLIDE_HIDE, "slide_hide")
# <<< END the ports region


# ==== the run ========================================================================================================
#: table keys that are internal (helpers, witnesses folded into aivis.BytesAtT) -> not emitted as table entries
def _internal(key: str) -> bool:
    return key.split(".")[0] in ("fn", "cell", "data", "label", "frame", "w", "at") or key.startswith("_")


#: the witnesses uimod checks with BytesAtT (folded into one list, like the C++)
BYTES_AT_T = {"aivis.fix2": ["w.bombScanArgs", "aivis.kPillageWitness", "w.bombDefendArg", "w.bombDefendTest",
                             "w.bombDefendOwner", "w.bombDefendFirer"],
              "aivis.fix3": ["w.destroySkipArgs", "w.destroyZeroFlags", "w.nerveSite", "w.nerveJoin", "w.nerveJoinNext"],
              "aivis.fix4": ["w.askSite", "w.askJne", "w.askCancel", "w.bf2AtkIdStore", "w.bf2CombatTypeLoad",
                             "w.bf2DefUnitWord", "w.bf2MapWinOwnerStore", "w.bf2AtkFactionStore"],
              "aivis.fix1": ["w.revealSite", "w.bf2AtkIdStore", "w.askSite", "w.revealAtkIdLoad", "w.revealDefFactionLoad"],
              "aivis.netsync": ["w.bf2AtkIdStore", "w.netRevealOldVis", "w.netRevealStore"],
              "aivis.route": ["w.pathFindOcc1", "w.pathFindOcc2", "w.pathMoveOcc"]}


@dataclass
class Run:
    build: dict
    items: list[Item]
    table: dict
    stood_down: dict
    ok: bool
    lens: dict = field(default_factory=dict)      # length key -> every valid length (comparison only)
    context: dict = field(default_factory=dict)   # head key -> the 16 entry bytes (comparison only)
    #: the game files the run read, by MD5 ([{"what", "md5"}], Ctx.engine_dead_sites): empty when the dead-body
    #: measurement was not consulted, and then the run did not depend on the game folder at all
    game_files: list = field(default_factory=list)
    #: the measurement was consulted and a file it needs was absent or not accepted: what thinker_overlap said of it
    game_files_refused: str = ""
    #: () for a whole run. A FILTERED run (resolve(groups=...)) names its groups here: `items` then holds only what
    #: ran (the groups' recipes and everything they asked for), `table` is empty, and write() refuses it
    partial: tuple = ()
    #: route_source() of the release source the run read ({} without one): diff_kind compares it with the previous pin's
    route_source: dict = field(default_factory=dict)
    #: arty_source() of the release source the run read ({} without one): the same, for the counter-battery guard
    arty_source: dict = field(default_factory=dict)


class FilteredRunError(Exception):
    """A filtered run met something it cannot answer the way a whole run does (see resolve)."""


def source_version(src: Path | None) -> str | None:
    """MOD_VERSION as the release source defines it (main.h `#define MOD_VERSION "Thinker Mod v5.6"`)."""
    if src is None:
        return None
    for f in sorted(Path(src).glob("*.h")):
        m = re.search(r'#define\s+MOD_VERSION\s+"Thinker Mod v([0-9][0-9.]*)"', f.read_text(encoding="utf-8", errors="replace"))
        if m:
            return m.group(1)
    return None


def rulings_for(md5: str, rulings: str | None) -> tuple[str, bool]:
    """(the rulings to apply, inherited?). A known build gets its own; any other build must NAME the pin whose
    rulings it inherits, and every inherited stand-down is marked for the owner to confirm."""
    if rulings is None:
        own = [k for k, v in RULINGS.items() if v["md5"] == md5]
        if not own:
            raise ValueError("this thinker.dll is not a pinned build: name the rulings to inherit (--rulings "
                             f"{LATEST_PIN}); each inherited stand-down is then marked for the owner to confirm")
        return own[0], False
    if rulings not in RULINGS:
        raise ValueError(f"unknown rulings {rulings!r} (known: {', '.join(sorted(RULINGS))})")
    return rulings, RULINGS[rulings]["md5"] != md5


def resolve(dll: Path, src: Path | None, rulings: str | None = None, version: str | None = None,
            im: TI.Image | None = None, groups: tuple[str, ...] | None = None) -> Run:
    """Run every recipe on one build. The result is a table only when everything that is needed was found.

    `groups` (a FILTERED run, for a test that asks about one group on a mutated image): run only the recipes of the
    named groups -- exact names, `aivis` does not take `aivis.route` with it -- plus their dependency closure: a
    recipe that asks for a key outside the selection (Ctx.need) brings that key's recipe in, and so on. Every item
    of a filtered run is what the whole run finds for that key (the same recipe, given the same items it asked
    for); what it does NOT say is anything about the keys it left out, so it is never a table: `partial` names the
    groups, `table` is empty, `ok` speaks for the items that ran, and write() refuses it. A recipe that reads a side
    value (`c.got["_..."]`) whose writer it never asked for raises FilteredRunError instead of failing its item."""
    im = im or TI.load(dll)
    rulings, inherited = rulings_for(im.md5, rulings)
    c = Ctx(im, src)
    c.src_version = source_version(src)
    c.version = version or c.src_version
    downs = {g: (f"INHERITED from {rulings}, the owner must confirm it for this build: {why}" if inherited else why)
             for g, why in RULINGS[rulings]["groups"].items()}
    for g, since in GROUP_SINCE.items():
        if c.version and _ver(c.version) < _ver(since):
            downs[g] = f"not part of this build's pin: uimod's {g} group was written for {since} and later"
    done: dict[str, Item] = {}
    todo = list(RECIPES)
    chosen: set[str] | None = None
    if groups is not None:
        every = {g for _, g, _ in RECIPES}
        if not groups or set(groups) - every:
            raise ValueError(f"resolve(groups={groups!r}): the groups are {sorted(every)}")
        chosen = {k for k, g, _ in RECIPES if g in groups}
        todo = [r for r in RECIPES if r[0] in chosen]
    while todo:
        later, asked = [], set()
        for key, group, f in todo:
            c.anchors, c.checks = [], []
            it = Item(key, group)
            it.stood_down = next((why for g, why in downs.items() if group == g or group.startswith(g + ".")), "")
            try:
                v = f(c)
                it.value, it.ok = v, True
                c.got[key] = v
            except Pending as e:
                later.append((key, group, f))
                if chosen is not None and e.args and e.args[0] not in chosen:
                    asked.add(e.args[0])                   # (need() raises Pending for a known recipe key only)
                continue
            except Absent as e:
                it.ok, it.value = True, None
                c.got[key] = None                 # dependents see None and are absent too
                c.checks.append(f"absent on this build: {e}")
            except Fail as e:
                it.why = str(e)
                c.fail_why[key] = str(e)
            except Exception as e:   # a recipe bug is a failure too, never a silent pass
                if chosen is not None and isinstance(e, KeyError) and e.args and str(e.args[0]).startswith("_"):
                    raise FilteredRunError(f"{key} read the side value {e.args[0]!r}, which no recipe it asked for "
                                           f"wrote: a run filtered to {groups} cannot answer for it") from e
                it.why = f"{type(e).__name__}: {e}"
                c.fail_why[key] = it.why
            it.anchor, it.check = " / ".join(c.anchors), " / ".join(c.checks)
            it.shown = _shown(c, it.value) if it.ok else ""
            done[key] = it
        if asked:                            # a filtered run: bring in what was asked for, in the recipes' order
            chosen |= asked
            waiting = {k for k, _, _ in later} | asked
            todo = [r for r in RECIPES if r[0] in waiting]
            continue
        if len(later) == len(todo):
            for key, group, f in later:      # a dependency cycle: report, never loop
                done[key] = Item(key, group, why="dependency cycle")
                c.fail_why[key] = "dependency cycle"
            break
        todo = later
    items = [done[k] for k, _, _ in RECIPES if k in done]
    if chosen is not None:
        build = {"dll": str(dll), "md5": im.md5, "stamp": im.stamp, "size_of_image": im.size_of_image,
                 "version": c.version, "rulings": rulings, "rulings_inherited": inherited}
        stood = {it.key: it.stood_down for it in items if it.stood_down and not _internal(it.key)}
        run = Run(build, items, {}, stood, all(it.ok for it in items if not it.stood_down), partial=tuple(groups))
        run.lens, run.context = dict(c.lens), dict(c.context)
        run.game_files, run.game_files_refused = [dict(g) for g in c.game_files], c.game_files_refused
        return run
    table, stood = {}, {}
    for it in items:
        if _internal(it.key):
            continue
        if it.stood_down:
            stood[it.key] = it.stood_down
            continue
        if it.value is None:
            continue                                   # Absent: measured not to exist on this build
        table[it.key] = it.value
    w, named = [], {}
    for g, keys in BYTES_AT_T.items():
        if any(g == d or g.startswith(d + ".") for d in downs):
            continue
        for k in keys:
            v = c.got.get(k)
            if v is None or (k in done and done[k].stood_down):
                continue                               # Absent, or another group's witness that group stood down
            v = v if k != "aivis.kPillageWitness" else {"rva": v, "bytes": c.span(v, 1)}
            named[k.split(".")[-1]] = v
            if v not in w:
                w.append(v)
    table["aivis.BytesAtT"] = sorted({(x["rva"], x["bytes"]): x for x in w}.values(), key=lambda x: (x["rva"], x["bytes"]))
    table["aivis.W"] = dict(sorted(named.items()))   # the same witnesses by name (the generated header's names)
    needed = [it for it in items if not it.stood_down]
    ok = all(it.ok for it in needed)
    build = {"dll": str(dll), "md5": im.md5, "stamp": im.stamp, "size_of_image": im.size_of_image,
             "version": c.version, "rulings": rulings, "rulings_inherited": inherited}
    run = Run(build, items, table if ok else {}, stood, ok)
    run.route_source = dict(route_source(c)) if src is not None else {}
    run.arty_source = dict(arty_source(c)) if src is not None else {}
    run.lens, run.context = dict(c.lens), dict(c.context)
    run.game_files, run.game_files_refused = [dict(g) for g in c.game_files], c.game_files_refused
    return run


def _shown(c: Ctx, v) -> str:
    im = c.im
    if isinstance(v, dict) and "rva" in v:
        return f"+{_hx(v['rva'])}: {v['bytes']}"
    if isinstance(v, int) and im.in_text(v) and im.insn_at(v) is not None:
        x = im.insn_at(v)
        return f"+{_hx(v)}: {im.bytes_at(v, x.size).hex(' ').upper()}  ({x.mnem} {x.ops})"
    if isinstance(v, int) and im.section_of(v) in (".data", ".rdata"):
        s = im.cstr(v, 40)
        if len(s) >= 3 and all(32 <= b < 127 for b in s):
            return f"+{_hx(v)} {im.section_of(v)}: {s.decode()!r}"
        return f"+{_hx(v)} {im.section_of(v)}: {im.bytes_at(v, 4).hex(' ').upper()} (= 0x{im.u32(v):X})"
    if isinstance(v, list) and v and isinstance(v[0], int):
        return ", ".join(_hx(x) for x in v)
    if isinstance(v, list) and v and isinstance(v[0], dict):
        return "; ".join(f"{r['mode']} +{_hx(r['site'])}" for r in v)
    return str(v)


# ---- output -------------------------------------------------------------------------------------------------------
from thinker_pin_truth import from_json, to_json  # noqa: E402  (one JSON convention for the truth and the table)


def _whole(run: Run) -> None:
    """A filtered run holds some groups' items and no table: it has no report and no table document."""
    if run.partial:
        raise ValueError(f"a run filtered to {run.partial} is not a table and is not written")


def report_md(run: Run, prev: dict | None = None) -> str:
    _whole(run)
    b = run.build
    out = [f"# thinker.dll re-pin report: Thinker Mod v{b['version']}", "",
           f"- DLL: `{Path(b['dll']).name}`  MD5 `{b['md5']}`",
           f"- PE stamp `0x{b['stamp']:08X}`, SizeOfImage `0x{b['size_of_image']:X}`",
           f"- Rulings applied: {b['rulings']} (stood-down groups are searched and listed, never in the table)"
           + (" -- **INHERITED from another build: the owner must confirm every stand-down below for this build**"
              if b.get("rulings_inherited") else ""),
           f"- Result: **{'OK: every site found exactly once and second-checked' if run.ok else 'FAILED: no table written'}**",
           "- Game files read: " + _game_files_line(run),
           ""]
    fails = [it for it in run.items if not it.ok and not it.stood_down]
    if fails:
        out += ["## Failures", ""] + [f"- `{it.key}` ({it.group}): {it.why}" for it in fails] + [""]
    if prev is not None:
        out += [f"## Changes in kind from the previous pin ({prev['build']['version']})", "",
                "Value changes are expected (everything moves); listed here are the changes a reviewer must read: a key "
                "present on one build only, a stood-down group, a different detour length, a different frame "
                "operand, a witness that is no longer the same instruction.", ""]
        out += [f"- {d}" for d in diff_kind(prev, run)] or ["- none"]
        out.append("")
    out += ["## Sites", "", "Internal keys (`fn.`, `cell.`, `label.`, `data.`, `frame.`, `at.`, `w.`) are anchors and witnesses; "
            "`w.` witnesses are folded into `aivis.BytesAtT`. A value that is a reading of an item above it (bytes, a "
            "resume offset, an alias) inherits that item's second check and says so.", "",
            "| key | group | value | anchor | second check | bytes / text |", "|---|---|---|---|---|---|"]
    for it in run.items:
        val = "" if not it.ok else _short(to_json(it.value))
        st = f"STOOD DOWN ({it.stood_down}); " if it.stood_down else ""
        res = (f"{st}{it.check}" if it.ok else f"{st}**{'not found' if it.stood_down else 'FAILED'}**: {it.why}")
        out.append(f"| `{it.key}` | {it.group} | {val} | {_md(it.anchor)} | {_md(res)} | {_md(it.shown)} |")
    if run.stood_down:
        out += ["", "## Stood down (not in the table)", ""] + [f"- `{k}`: {v}" for k, v in run.stood_down.items()]
    return "\n".join(out) + "\n"


def _game_files_line(run: Run) -> str:
    """The report's account of what the run read from the game folder (Run.game_files / game_files_refused)."""
    files = run.game_files
    if run.game_files_refused:
        return ("**REFUSED.** The dead-body measurement was consulted (a port is installed at only some of its engine "
                "call sites) and could not be made: " + _md(run.game_files_refused))
    if not files:
        return ("none (the dead-body measurement was not consulted: no port is installed at only some of its engine "
                "call sites, so this run did not depend on the game folder)")
    return ("for the dead-body measurement (a port installed at only some of its engine call sites), each accepted "
            "by its hash: " + "; ".join(f"{g['what']}, md5 `{g['md5']}`" for g in files))


def _short(v) -> str:
    s = json.dumps(v)
    return f"`{s if len(s) <= 60 else s[:57] + '...'}`"


def _md(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def table_doc(run: Run) -> dict:
    _whole(run)
    return {"_doc": "Generated by work/scripts/thinker_resolve.py; review with the .md report beside it. The pinned "
                    "build's table is uimod.dll's source of thinker.dll offsets: work/scripts/thinker_pin_header.py "
                    "writes src/uimod/src/thinker_pin.h from it.",
            "build": to_json({k: v for k, v in run.build.items() if k != "dll"}),
            "table": to_json(run.table), "stood_down": run.stood_down,
            # not part of the table: which game files the run read (Run.game_files); [] = none, and no dependence
            "game_files_read": [dict(g) for g in run.game_files]}


def _atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def claim(out: Path, version: str | None, md5: str) -> Path:
    """The table path this build may write: refuses when the file there belongs to ANOTHER build (another MD5), and
    removes this build's previous table BEFORE resolving, so a crash can never leave a stale one behind."""
    if not version:
        raise ValueError("no version (the release source's MOD_VERSION): refusing to name the output")
    js = out / f"thinker_sites_v{version}.json"
    md = out / f"thinker_sites_v{version}.md"
    # validate BOTH before touching either
    if js.exists():
        old = json.loads(js.read_text(encoding="utf-8")).get("build", {}).get("md5")
        if old != md5:
            raise ValueError(f"{js} belongs to another build (MD5 {old}); this DLL is {md5}: refusing to overwrite it")
    if md.exists():
        m = re.search(r"MD5 `([0-9a-f]{32})`", md.read_text(encoding="utf-8", errors="replace"))
        if not m:
            raise ValueError(f"{md} names no build (no MD5 line): refusing to overwrite it")
        if m.group(1) != md5:
            raise ValueError(f"{md} reports another build (MD5 {m.group(1)}); this DLL is {md5}: refusing to overwrite it")
    for f in (js, md):                    # this build's old table and report go together: nothing stale survives a crash
        if f.exists():
            f.unlink()
    return js


def write(run: Run, out: Path, prev: dict | None = None) -> None:
    _whole(run)
    out.mkdir(parents=True, exist_ok=True)
    js = claim(out, run.build["version"], run.build["md5"])
    if run.ok:
        _atomic(js, json.dumps(table_doc(run), indent=1) + "\n")
    _atomic(out / f"thinker_sites_v{run.build['version']}.md", report_md(run, prev))


def diff_kind(prev: dict, run: Run) -> list[str]:
    """What changed IN KIND between a previous pin's table document and this run (values always move)."""
    a, b = from_json(prev["table"]), run.table
    out = []
    for k in sorted(set(a) | set(b)):
        if k in ("aivis.BytesAtT", "aivis.W"):
            continue
        if k not in b:
            why = run.stood_down.get(k)
            out.append(f"`{k}`: in {prev['build']['version']}, not in this table" + (f" (stood down: {why})" if why else ""))
        elif k not in a:
            out.append(f"`{k}`: new in this table")
        elif isinstance(a[k], str) and isinstance(b[k], str) and a[k] != b[k]:
            out.append(f"`{k}`: {a[k]!r} -> {b[k]!r}")
        elif (k.endswith("DetourLen") or k.startswith(("aivis.len.", "aivis.imm."))) and a[k] != b[k]:
            out.append(f"`{k}`: {a[k]} -> {b[k]}")
        elif isinstance(a[k], list) and a[k] and isinstance(a[k][0], str) and a[k] != b[k]:
            out.append(f"`{k}`: {a[k]} -> {b[k]}")
        elif isinstance(a[k], list) and isinstance(b[k], list) and len(a[k]) != len(b[k]):
            out.append(f"`{k}`: {len(a[k])} entries -> {len(b[k])}")
    wa = {w["bytes"] for w in a.get("aivis.BytesAtT", [])}
    wb = {w["bytes"] for w in b.get("aivis.BytesAtT", [])}
    for x in sorted(wa - wb):
        out.append(f"witness bytes no longer present: {x}")
    for x in sorted(wb - wa):
        out.append(f"witness bytes new: {x}")
    return out + source_guard_changes(prev, run)


def guard_changes(prev: dict, run: Run, guard: str) -> list[str]:
    """One source guard's line: the bodies it names that are not the previous pin's, when that pin holds the guard's
    group. A run without a source cannot say, and says so."""
    table_name, run_field, since, why = SOURCE_GUARDS[guard]
    table, pinned = globals()[table_name], globals()[table_name + "_PINNED"]
    since = since or GROUP_SINCE[guard]
    names = ", ".join(n for ns in table.values() for n in ns)
    was = pinned.get("v" + prev["build"]["version"])
    if was is None:
        if _ver(prev["build"]["version"]) < _ver(since):
            return []                                         # that pin held no such group: nothing to compare with
        return [f"`{guard}` source: v{prev['build']['version']}'s pin holds the {'route' if guard == ROUTE else 'guarded'} "
                f"group, but no {'route' if guard == ROUTE else 'guarded'} source is recorded for it ({table_name}_PINNED: "
                "its re-pin did not record its build): nothing to compare with, so a person must read the release's diff "
                "of " + names + " before this table is pinned (README step 3)"]
    got = getattr(run, run_field)
    if not got:
        return [f"`{guard}` source: not compared with v{prev['build']['version']}'s (this run read no release source): "
                "a person must read the diff of " + names]
    moved = [n for n in got if got[n] != was.get(n)]
    if not moved:
        return []
    return [f"`{guard}` source: {', '.join(moved)} changed since v{prev['build']['version']} ({why}): a person must read "
            "the release's diff of these bodies before this table is pinned (README step 3)"]


def route_source_changes(prev: dict, run: Run) -> list[str]:
    """The route-finder's stopping rule (ROUTE_SOURCE): guard_changes for the route guard."""
    return guard_changes(prev, run, ROUTE)


def source_guard_changes(prev: dict, run: Run) -> list[str]:
    """Every source guard's line, the route guard first."""
    return [ln for g in SOURCE_GUARDS for ln in guard_changes(prev, run, g)]


# ---- comparison with a hand table (thinker_pin_truth.py) ----------------------------------------------------------
PATTERN_KEYS = {"aivis.kOrderVehPrologue", "aivis.kThinkerAirdropPrologue", "aivis.kModEnemyVehPrologue"}
HEAD_KEYS = {"aivis.kZocAnyHead", "aivis.kZocVehHead", "aivis.kZocSeaHead"}


def _pattern_ok(truth: str, got: str) -> bool:
    """The hand pattern is a prefix of the resolved one, token for token (a ?? only matches a ??)."""
    t, g = truth.split(), got.split()
    return len(t) <= len(g) and t == g[:len(t)]


def label_notes(table: dict, truth: dict) -> list[str]:
    """Rows whose site the hand table describes as a different line than the resolver's anchors do (a comment
    issue: the value is reproduced; only the hand table's `what` text sits on another row)."""
    out = []
    got = {r["site"]: r["what"] for r in table.get("text.kSites", [])}
    for r in truth.get("text.kSites", []):
        if r["site"] in got and got[r["site"]] != r["what"]:
            out.append(f"text.kSites +0x{r['site']:X}: the hand table calls it {r['what']!r}; its anchors (label "
                       f"reference + y constant) say {got[r['site']]!r}")
    return out


def _ver(tag: str) -> tuple[int, ...]:
    return tuple(int(x) for x in tag.lstrip("v").split("."))


def compare(table: dict, stood_down: dict, truth: dict, run: Run | None = None) -> list[str]:
    """Differences between a resolved table and a hand table; empty when the resolver reproduces it exactly.
    A length the hand table chose is accepted when it is one of the valid lengths the resolver measured (the table
    carries the shortest of at least MIN_DETOUR); a ZOC head when it matches the entry bytes and covers at least the
    resolved head."""
    lens = run.lens if run else {}
    ctx = run.context if run else {}
    out = []
    if "aivis.W" in table:
        named = {(w["rva"], w["bytes"]) for w in table["aivis.W"].values()}
        listed = {(w["rva"], w["bytes"]) for w in table.get("aivis.BytesAtT", [])}
        if named != listed:
            out.append("aivis.W: the named witnesses are not the BytesAtT list")
    for k, tv in truth.items():
        if k == "aivis.BytesAtT":
            have = {(w["rva"], w["bytes"]) for w in table.get(k, [])}
            for w in tv:
                if (w["rva"], w["bytes"]) not in have:
                    out.append(f"{k}: hand check +0x{w['rva']:X} {w['bytes']!r} not produced")
            continue
        if k in stood_down:
            out.append(f"{k}: in the hand table but stood down by the rulings")
            continue
        if k not in table:
            out.append(f"{k}: not produced")
            continue
        gv = table[k]
        if k in lens and isinstance(tv, int):
            if tv not in lens[k]:
                out.append(f"{k}: hand {tv} is not a valid length here (valid: {lens[k]})")
            continue
        if k in HEAD_KEYS:
            if not (_pattern_ok(tv, ctx.get(k, "")) and len(tv.split()) >= len(gv.split()) and
                    _pattern_ok(gv, ctx.get(k, ""))):
                out.append(f"{k}: hand {tv!r} vs resolved {gv!r} (entry {ctx.get(k)!r})")
            continue
        if k.startswith("aivis.replay."):
            if _norm(tv) != gv:
                out.append(f"{k}: hand {tv!r} vs resolved {gv!r}")
            continue
        if k in PATTERN_KEYS:
            if not _pattern_ok(tv, gv):
                out.append(f"{k}: hand {tv!r} vs resolved {gv!r}")
        elif k == "text.kSites":
            # uimod applies every row; the order of the rows is not part of the table
            a = sorted((r["site"], r["ptr"], r["mode"]) for r in tv)
            b = sorted((r["site"], r["ptr"], r["mode"]) for r in gv)
            if a != b:
                out.append(f"{k}: hand {[(hex(x), p, m) for x, p, m in a]} vs resolved {[(hex(x), p, m) for x, p, m in b]}")
        elif tv != gv:
            out.append(f"{k}: hand {to_json(tv)} vs resolved {to_json(gv)}")
    for k in table:
        if k not in truth and k not in ("aivis.BytesAtT", "aivis.W"):
            out.append(f"{k}: resolved but absent from the hand table")
    return out


def extra_witnesses(table: dict, truth: dict) -> list[str]:
    """Byte witnesses the resolver checks that the hand table does not (reported, not a failure)."""
    have = {(w["rva"], w["bytes"]) for w in truth.get("aivis.BytesAtT", [])}
    return [f"+0x{w['rva']:X} {w['bytes']}" for w in table.get("aivis.BytesAtT", []) if (w["rva"], w["bytes"]) not in have]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dll", required=True)
    ap.add_argument("--src", required=True, help="the release's source tree (its src folder, with patch.cpp): every "
                    "install anchor is confirmed against it")
    ap.add_argument("--rulings", choices=sorted(RULINGS), help="whose stand-down rulings apply; default: the pinned "
                    "build with this DLL's MD5 (required for any other build, and then marked INHERITED)")
    ap.add_argument("--prev", help="the previous pin's generated thinker_sites_<tag>.json: list what changed in kind")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    prev = json.loads(Path(a.prev).read_text(encoding="utf-8")) if a.prev else None
    if prev is not None and not ({"build", "table"} <= set(prev) and "version" in prev["build"]):
        print(f"--prev {a.prev} is not a generated thinker_sites_<tag>.json", file=sys.stderr)
        return 2
    try:
        im = TI.load(Path(a.dll))
        sv = source_version(Path(a.src))
        dv = sorted({m.group(1).decode() for m in re.finditer(rb"Thinker Mod v([0-9][0-9.]*)\0", im.img)})
        if dv != [sv]:
            raise ValueError(f"the DLL says Thinker Mod v{dv} and the source says v{sv}: not the same release; nothing "
                             "written")
        import thinker_source_pin as SP
        if f"v{sv}" in SP.RELEASES:
            bad = SP.release_problem(Path(a.src), f"v{sv}")
            if bad:
                raise ValueError(bad)
        else:
            print(f"note: v{sv} is no pinned release (RELEASES in thinker_source_pin.py): the source is taken as it is")
        rulings_for(im.md5, a.rulings)      # refuse an unknown build without --rulings BEFORE touching the output
        claim(Path(a.out), sv, im.md5)      # refuse / clear BEFORE any work
        run = resolve(Path(a.dll), Path(a.src), a.rulings, im=im)
    except ValueError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    write(run, Path(a.out), prev)
    for ln in source_guard_changes(prev, run) if prev is not None else []:
        print(f"READ BEFORE PINNING: {ln}")
    for it in run.items:
        if not it.ok and not it.stood_down:
            print(f"FAIL {it.key}: {it.why}", file=sys.stderr)
    print(f"{'OK' if run.ok else 'FAILED'}: {sum(it.ok for it in run.items)}/{len(run.items)} items found and checked, "
          f"{len(run.stood_down)} table keys stood down -> {a.out}")
    return 0 if run.ok else 1


if __name__ == "__main__":
    sys.exit(main())
