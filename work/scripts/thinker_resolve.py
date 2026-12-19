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
    py work\scripts\thinker_resolve.py --dll <new thinker.dll> --src <its source tree> --out <dir>    # a new release

`--rulings` picks the owner's stand-down rulings of a known pin (default: the latest pin). Sites stood down there
are still searched and reported, but never enter the table.
"""
from __future__ import annotations

import argparse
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
    "v5.6.1": {"md5": "a002cc7cdd35d3dd6faa76c87ba840de", "groups": {
        "aivis.fix1": "owner 2026-11-24: combat reveal (fix 1) is not installed under Thinker (maximum compatibility); "
                      "Thinker's own attacker reveal runs",
        "leaderfree": "owner 2026-11-24: leaderfree's Thinker half removed; Thinker carries its own fix of the "
                      "freed-leader message",
    }},
}
LATEST_PIN = "v5.6.1"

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
}

#: Groups uimod added for a later pin: on a build older than that (by the release source's MOD_VERSION) the group is
#: stood down -- still searched and reported, never in the table (uimod never ran it there).
GROUP_SINCE = {"aivis.netsync": "v5.6"}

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
    m = re.search(rf"\[{base} ([-+]) (0x[0-9a-f]+)\]", ops)
    if not m:
        return None
    d = int(m.group(2), 16)
    return -d if m.group(1) == "-" else d


def _disp(d: int) -> str:
    """A displacement the way capstone prints it: decimal below 10, hex above."""
    return str(d) if d < 10 else f"0x{d:x}"


def esp_slot(k: int) -> str:
    return "dword ptr [esp]" if k == 0 else f"dword ptr [esp + {_disp(4 * k)}]"


def _operand(base: str, disp: int) -> str:
    return f"{base}{'-' if disp < 0 else '+'}0x{abs(disp):X}"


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

    def source_calls(self, name: str) -> int:
        """Calls of `name` in the release source's .cpp files: comments and assert(...) lines removed (compiled out of
        a release build), definitions not counted. An independent census of how many call sites the binary should
        hold: a GCC clone or an inlined copy of the function shows up as a missing E8."""
        if self.src is None:
            raise Fail("no --src: cannot count call sites in the release source")
        if not hasattr(self, "_cpp"):
            parts = []
            for f in sorted(list(Path(self.src).glob("*.cpp")) + list(Path(self.src).glob("*.h"))):
                t = _strip_cpp(f.read_text(encoding="utf-8", errors="replace"))   # string literals are not calls
                t = "\n".join(ln for ln in _release_lines(t.splitlines()) if "assert(" not in ln)
                t = _strip_debug_calls(t)
                parts.append(t)
            self._cpp = "\n".join(parts)
        calls = len(re.findall(rf"(?<![\w.>]){re.escape(name)}\s*\(", self._cpp))
        # a definition: a return type (scoped with ::, never a `label:` / `default:`), then the name, on ONE line
        defs = len(re.findall(rf"^[ \t]*(?!return\b|else\b|case\b|default\b|goto\b|delete\b|new\b)"
                              rf"(?:(?:static|extern|inline)[ \t]+)*[A-Za-z_][\w<>]*(?:::[\w<>~]+)*[ \t\*&]+"
                              rf"(?:__cdecl[ \t]+)?{re.escape(name)}[ \t]*\(", self._cpp, re.M))
        return calls - defs

    def source_caller_fns(self, name: str) -> set[str]:
        """The release source's functions (by name) whose bodies call `name` (comments, strings, asserts and debug
        blocks removed): the same walk as source_fn_bodies (extern "C" / namespace shells, file-scope blocks)."""
        pat = re.compile(rf"(?<![\w.>]){re.escape(name)}\s*\(")
        return {f for f, body in self.source_fn_bodies().items() if f != name and pat.search(body)}

    def source_fn_bodies(self) -> dict[str, str]:
        """The release source's function bodies by name (comments, strings, asserts and debug blocks removed; a
        top-level brace-depth walk; a name defined more than once gets its bodies joined)."""
        if hasattr(self, "_fn_bodies"):
            return self._fn_bodies
        self.source_calls("_")                       # requires --src
        out: dict[str, str] = {}
        for f in sorted(Path(self.src).glob("*.cpp")):
            t = _strip_cpp(f.read_text(encoding="utf-8", errors="replace"))
            t = "\n".join(ln for ln in _release_lines(t.splitlines()) if "assert(" not in ln)
            t = _strip_debug_calls(t)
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
        self._fn_bodies = out
        return out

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

    def census(self, fn: int, names: tuple[str, ...]) -> None:
        n_src = max(self.source_calls(n) for n in names)
        n_bin = len(self.im.callers(fn))
        self.check(n_src == n_bin, f"a census of the release source: {n_src} call(s) of {'/'.join(names)} outside "
                   f"asserts, {n_bin} E8 call(s) in the binary (a clone or an inlined copy would be missing)",
                   f"source {n_src}, binary {n_bin}")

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
        for f in sorted(Path(self.src).glob("*.h")):
            t = re.sub(r"//[^\n]*", "", f.read_text(encoding="utf-8", errors="replace"))
            for n in names:
                m = re.search(rf"\b{re.escape(n)}\s*\(([^()]*)\)\s*;", t)
                if m:
                    ps = [x for x in m.group(1).split(",") if x.strip() and x.strip() != "void"]
                    return len(ps)
        return None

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

    def entry_cover(self, fn: int, names: tuple[str, ...], installed_at: tuple[int, ...] = (), census: bool = True):
        """An ENTRY-detoured function: every way in passes its entry. No twin (a clone would be entered elsewhere), the
        source's call census matches the binary's E8 calls (an inlined copy bypasses the entry), and no further
        engine site installs it."""
        tw = self.twins(fn)
        self.check(not tw, f"no other function is a byte-for-byte twin of {names[0]}", str([_hx(t) for t in tw]))
        self.cdecl_entry(fn, names[0])
        if census:
            self.census(fn, names)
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
        if self._patch_cpp is None:
            self._patch_cpp = (self.src / "patch.cpp").read_text(encoding="utf-8", errors="replace")
        # EVERY write_* at this site, however its second argument is spelled; exactly one, naming the function
        alls = re.findall(rf"write_(\w+)\(\s*0x0*{site:X}\s*,(.*?)\)\s*;", self._patch_cpp, re.I)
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
        """The instruction that stores argument k ([esp + 4k]) for the call at `call`, on every path (unique)."""
        slot = esp_slot(k)
        defs, why = self.im.reaching(call, lambda x: x.mnem == "call" or
                                     (x.mnem == "mov" and x.ops.startswith(slot + ",")) or
                                     x.mnem in ("push", "pop") or
                                     (x.mnem in ("sub", "add", "lea", "and") and x.ops.startswith("esp,")))
        if why or len(defs) != 1:
            raise Fail(f"argument {k} of the call at +{_hx(call)}: {why or f'{len(defs)} reaching stores'}")
        x = self.im.insn_at(defs.pop())
        if x.mnem != "mov":
            raise Fail(f"argument {k} of the call at +{_hx(call)}: reached a {x.mnem} first")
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
        img = np.frombuffer(self.im.img, dtype=np.uint8)
        lo, hi = self.im.text_lo, self.im.text_hi
        pos = np.arange(lo, hi - 5, dtype=np.int64)
        rel32 = (img[pos + 1].astype(np.int64) | (img[pos + 2].astype(np.int64) << 8) |
                 (img[pos + 3].astype(np.int64) << 16) | (img[pos + 4].astype(np.int64) << 24))
        rel32 = np.where(rel32 >= 1 << 31, rel32 - (1 << 32), rel32)
        e8 = pos[(img[pos] == 0xE8) & (pos + 5 + rel32 == fn)]
        e9 = pos[(img[pos] == 0xE9) & (pos + 5 + rel32 == fn)]
        rel32b = (img[pos + 2].astype(np.int64) | (img[pos + 3].astype(np.int64) << 8) |
                  (img[pos + 4].astype(np.int64) << 16) | (np.append(img[pos[1:] + 4], 0).astype(np.int64) << 24))
        rel32b = np.where(rel32b >= 1 << 31, rel32b - (1 << 32), rel32b)
        jcc = pos[(img[pos] == 0x0F) & (img[pos + 1] >= 0x80) & (img[pos + 1] <= 0x8F) & (pos + 6 + rel32b == fn)]
        r8 = img[pos + 1].astype(np.int64)
        r8 = np.where(r8 >= 128, r8 - 256, r8)
        short = pos[((img[pos] == 0xEB) | ((img[pos] >= 0x70) & (img[pos] <= 0x7F))) & (pos + 2 + r8 == fn)]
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


@recipe("aivis.kModZocSea", "aivis")
def _(c):
    c.need("aivis.kModZocMove")
    fn = c.got["_zoc_sea_from_move"]
    c.anchor("the NearbyTiles+has_pact scanner zoc_move calls")
    e = c.eng_cells(fn)
    c.check(VA_VEHS in e and VA_MULTIPLAYER in e, "it walks Vehs and reads MultiplayerActive (path.cpp zoc_sea: the "
            "stack's visibility test)")
    c.entry_cover(fn, ("zoc_sea", "mod_zoc_sea"))
    c.arity(fn, 3, ("zoc_sea", "mod_zoc_sea"))
    return fn


@recipe("aivis.kModZocVeh", "aivis")
def _(c):
    ov, am = c.need("fn.order_veh"), c.need("fn.mod_alien_move")
    fam = _zoc_family(c)
    xs = [u for u, callers in fam.items() if callers == {ov, am}]
    fn = c.one(xs, "a NearbyTiles+has_pact scanner called from exactly order_veh and mod_alien_move")
    c.anchor("the NearbyTiles+has_pact scanner whose only callers are order_veh and mod_alien_move (zoc_veh)")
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


@recipe("aivis.kSitePillageFight", "aivis")
def _(c):
    ad, bf = c.need("fn.action_destroy"), c.need("fn.mod_battle_fight")
    s = c.one(c.calls_in_extent(ad, bf), "mod_battle_fight calls in action_destroy (by control flow, cold parts too)")
    c.anchor("action_destroy's one mod_battle_fight call (the bombardment after pillaging)")
    a2, a3 = c.arg_def(s, 2), c.arg_def(s, 3)
    c.check(a2.ops.endswith(", 1") and a3.ops.endswith(", 1"), "arguments 2 and 3 are the constants 1, 1 "
            "(veh_action.cpp mod_battle_fight(veh_id, i, 1, 1, 0))")
    return s


@recipe("aivis.kPillageWitness", "aivis")
def _(c):
    s, ad = c.need("aivis.kSitePillageFight"), c.need("fn.action_destroy")
    d = c.arg_value_def(s, 0)
    off = _frame_arg0(c, ad)
    c.anchor("the reaching definition of the call's 1st argument (the firer)")
    c.check(d.text if False else c.text(d.addr) == f"mov eax, dword ptr [esp + 0x{off:x}]",
            f"it loads action_destroy's own veh_id parameter ([esp+0x{off:X}] in its frameless frame)", c.text(d.addr))
    return d.addr


@recipe("aivis.kPillageWitnessBytes", "aivis")
def _(c):
    w = c.need("aivis.kPillageWitness")
    c.anchor("the witness's bytes")
    c.derived("aivis.kPillageWitness")
    return c.span(w, 1)


# ---- fix 2: the bombard scan ------------------------------------------------------------------------------------
def _destroy_inlines_defend(c) -> bool:
    """5.6.1 replaced action_destroy's stack_check(stack, 15, owner, -1, -1) with allow_defend_arty (veh_action.cpp),
    which GCC inlines: fix 2 then hooks the stack_fix call that feeds that loop instead of the stack_check call."""
    return c.source_calls_in("action_destroy", "allow_defend_arty") > 0


def _scan_call_absent(c) -> None:
    if _destroy_inlines_defend(c):
        c.anchor("the release source's action_destroy calls allow_defend_arty")
        raise Absent("action_destroy calls allow_defend_arty (5.6.1 on): no stack_check(.., 15, ..) scan call; "
                     "fix 2 hooks aivis.kBombDefendCall")


@recipe("aivis.kBombScanCall", "aivis.fix2")
def _(c):
    _scan_call_absent(c)
    ad = c.need("fn.action_destroy")
    out = []
    for x in c.body(ad):
        if c.im.img[x.addr] == 0xE8:
            try:
                a1 = c.arg_def(x.addr, 1)
            except Fail:
                continue
            if a1.ops == "dword ptr [esp + 4], 0xf":
                out.append(x.addr)
    s = c.one(out, "calls in action_destroy whose 2nd argument is the constant 15")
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
    _destroy_esp_constant(c, ad, off)
    sc = c.need("aivis.kBombScanCall")
    n_args = len([k for k in range(8) if _arg_or_none(c, sc, k)])
    c.check(n_args == 5, "the scan call passes exactly five arguments (the stub forwards five)", str(n_args))
    return [f"esp+0x{off + 4:X}"] + ["esp+0x18"] * 5


def _destroy_esp_constant(c, ad: int, off: int) -> None:
    """The firer slot a stub reads from action_destroy's frame ([esp+off], its veh_id): the pillage witness loads it,
    esp is constant across the body and nothing writes it."""
    w = c.need("aivis.kPillageWitness")
    c.check(c.text(w).endswith(f"[esp + 0x{off:x}]"), "the pillage witness loads the same slot")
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


def _defend_absent(c) -> None:
    if not _destroy_inlines_defend(c):
        c.anchor("the release source's action_destroy calls no allow_defend_arty")
        raise Absent("action_destroy calls stack_check(.., 15, ..) (before 5.6.1): fix 2 hooks aivis.kBombScanCall")


@recipe("aivis.kBombDefendCall", "aivis.fix2")
def _(c):
    _defend_absent(c)
    ad, at_war = c.need("fn.action_destroy"), c.need("aivis.kAtWar")
    wars = c.calls_in(ad, at_war)
    w = c.one(wars, "at_war calls in action_destroy (allow_defend_arty's, inlined)")
    out = []
    for x in c.body(ad):
        if x.addr < w and c.im.img[x.addr] == 0xE8:
            n1, n2 = c.nxt(x.addr, 1), c.nxt(x.addr, 2)
            if n1.mnem == "test" and n1.ops == "eax, eax" and n2.mnem == "js":
                out.append(x.addr)
    c.check(bool(out), "a `call ; test eax, eax ; js` before the loop's at_war call")
    s = out[-1]
    c.anchor("the last `call ; test eax, eax ; js` before action_destroy's one at_war call: "
             "stack_fix(veh_at(px, py)), whose negative answer passes the tile by")
    c.check(c.source_calls_in("action_destroy", "stack_fix") >= 1 and
            c.source_calls_in("allow_defend_arty", "at_war") == 1,
            "the release source: action_destroy calls stack_fix, allow_defend_arty calls at_war once")
    skip = int(c.nxt(s, 2).ops, 16)
    a = w
    while c.insn(a).mnem != "je" and a < w + 0x20:
        a = c.nxt(a, 1).addr
    no_war = int(c.insn(a).ops, 16)
    tail = [c.nxt(no_war, k) for k in range(4)]
    jmp = next((y for y in tail if y.mnem == "jmp"), None)
    c.check(jmp is not None and int(jmp.ops, 16) == skip,
            "a second route: the loop's not-at-war exit jumps to the same next-tile target as a negative stack_fix",
            f"{_hx(skip)} / {jmp.ops if jmp else None}")
    c.check(c.text(c.arg_def(s, 0).addr) == "mov dword ptr [esp], eax", "its one argument is stored at [esp] from eax")
    return s


@recipe("aivis.kThinkerStackFix", "aivis.fix2")
def _(c):
    _defend_absent(c)
    s = c.need("aivis.kBombDefendCall")
    fn = c.im.call_target(s)
    c.anchor("the callee of the scan's stack_fix call")
    c.check(len(c.im.callers(fn)) >= 10 and VA_VEHS in c.eng_cells(fn), "a widely used helper (>= 10 callers) that "
            "reads Vehs (veh.cpp stack_fix)")
    return fn


@recipe("w.bombDefendArg", "aivis.fix2")
def _(c):
    _defend_absent(c)
    s = c.need("aivis.kBombDefendCall")
    d = c.arg_def(s, 0)
    c.anchor("the store of the call's one argument, right before it")
    c.check(c.nxt(d.addr, 1).addr == s, "the store, then the call")
    c.derived("aivis.kBombDefendCall")
    return {"rva": d.addr, "bytes": c.span(d.addr, 1)}


@recipe("w.bombDefendOwner", "aivis.fix2")
def _(c):
    _defend_absent(c)
    ad, s = c.need("fn.action_destroy"), c.need("aivis.kBombDefendCall")
    loads = [x for x in c.im.walk(s, 32) if x.mnem == "mov" and
             re.fullmatch(r"esi, dword ptr \[esp \+ 0x[0-9a-f]+\]", x.ops)]
    c.check(bool(loads), "the loop's `mov esi, [esp+slot]` (the owner it compares each unit's faction with)")
    ld = loads[0]
    slot = _ops_disp(ld.ops, "esp")
    after = [x for x in c.im.walk(ld.addr, 12) if x.mnem == "cmp" and x.ops.startswith("esi, ")]
    c.check(bool(after), "the loop compares esi with a unit's faction (`owner < 0 || Vehs[i].faction_id == owner`)")
    stores = [x.addr for x in c.body(ad) if x.addr < s and "[esp + 0x%x]" % slot in x.ops.split(", ")[0]
              and x.mnem not in ("cmp", "test", "push")]
    c.check(bool(stores), f"a store to [esp+0x{slot:X}] before the scan's stack_fix call")
    st = c.insn(max(stores))                                 # the frame slot is reused earlier in the function
    c.check(st.ops == f"dword ptr [esp + 0x{slot:x}], eax", "the nearest store before the scan is `mov [slot], eax`",
            c.text(st.addr))
    fight = c.need("aivis.kSitePillageFight")
    into = [(src, dst) for dst, srcs in c.im.jumps.items() if st.addr < dst <= s for src in srcs
            if not st.addr <= src <= fight]
    c.check(not into, "no branch from outside the scan (store .. combat call) lands between the store and the call: "
            "the store reaches the scan on every path", str([(_hx(a), _hx(b)) for a, b in into[:4]]))
    prev = c.im.back(st.addr, 1)[0]
    c.check(prev.mnem == "call" and c.source_calls_in("action_destroy", "whose_territory") >= 1,
            "a second route: its one writer stores a call's result (owner = whose_territory(..))", c.text(prev.addr))
    c.anchor("the owner slot's one store (the slot the loop reads into esi)")
    return {"rva": st.addr, "bytes": c.span(st.addr, 1)}


@recipe("aivis.StubBombDefendT", "aivis.fix2")
def _(c):
    _defend_absent(c)
    ad = c.need("fn.action_destroy")
    off = _frame_arg0(c, ad)
    owner = _ops_disp(c.text(c.need("w.bombDefendOwner")["rva"]), "esp")
    _destroy_esp_constant(c, ad, off)
    c.anchor("the owner slot and action_destroy's veh_id seen from inside the stub (the call's return address, then "
             "one push each), then the call's own argument")
    c.derived("w.bombDefendOwner")
    return [f"esp+0x{owner + 4:X}", f"esp+0x{off + 8:X}", "esp+0xC"]


# ---- fix 3: the duel --------------------------------------------------------------------------------------------
@recipe("aivis.kThinkerDestroy", "aivis.fix3")
def _(c):
    c.anchor("= fn.action_destroy")
    c.derived("fn.action_destroy")
    return c.need("fn.action_destroy")


@recipe("aivis.kThinkerVehSkip", "aivis")   # fix 3's BLOCK and the pillage refusal (WrapPillageFight)
def _(c):
    c.anchor("= fn.veh_skip")
    c.derived("fn.veh_skip")
    return c.need("fn.veh_skip")


def _destroy_skip_absent(c) -> None:
    if not re.search(r"\*VehAttackFlags\s*=\s*0\s*;", c.source_fn_bodies().get("action_destroy", "")):
        c.anchor("the release source's action_destroy has no `*VehAttackFlags = 0`")
        raise Absent("action_destroy no longer calls veh_skip then zeroes VehAttackFlags at entry (5.6.1 on: veh_skip "
                     "runs after the counter-artillery scan, the duel path never reaches it); the duel is recorded "
                     "in WrapPillageFight")


@recipe("aivis.kDestroySkipCall", "aivis.fix3")
def _(c):
    _destroy_skip_absent(c)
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
    _destroy_skip_absent(c)
    s = c.need("aivis.kDestroySkipCall")
    d = c.arg_value_def(s, 0)
    c.anchor("the veh_id load and its store, right before the call")
    c.check(c.nxt(d.addr, 2).addr == s, "two instructions, then the call")
    return {"rva": d.addr, "bytes": c.span(d.addr, 2)}


@recipe("w.destroyZeroFlags", "aivis.fix3")
def _(c):
    _destroy_skip_absent(c)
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


# ==== the run ========================================================================================================
#: table keys that are internal (helpers, witnesses folded into aivis.BytesAtT) -> not emitted as table entries
def _internal(key: str) -> bool:
    return key.split(".")[0] in ("fn", "cell", "data", "label", "frame", "w", "at") or key.startswith("_")


#: the witnesses uimod checks with BytesAtT (folded into one list, like the C++)
BYTES_AT_T = {"aivis.fix2": ["w.bombScanArgs", "w.bombDefendArg", "w.bombDefendOwner", "aivis.kPillageWitness"],
              "aivis.fix3": ["w.destroySkipArgs", "w.destroyZeroFlags", "w.nerveSite", "w.nerveJoin", "w.nerveJoinNext"],
              "aivis.fix4": ["w.askSite", "w.askJne", "w.askCancel", "w.bf2AtkIdStore", "w.bf2CombatTypeLoad",
                             "w.bf2DefUnitWord", "w.bf2MapWinOwnerStore", "w.bf2AtkFactionStore"],
              "aivis.fix1": ["w.revealSite", "w.bf2AtkIdStore", "w.askSite", "w.revealAtkIdLoad", "w.revealDefFactionLoad"],
              "aivis.netsync": ["w.bf2AtkIdStore", "w.netRevealOldVis", "w.netRevealStore"]}


@dataclass
class Run:
    build: dict
    items: list[Item]
    table: dict
    stood_down: dict
    ok: bool
    lens: dict = field(default_factory=dict)      # length key -> every valid length (comparison only)
    context: dict = field(default_factory=dict)   # head key -> the 16 entry bytes (comparison only)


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
            im: TI.Image | None = None) -> Run:
    im = im or TI.load(dll)
    rulings, inherited = rulings_for(im.md5, rulings)
    c = Ctx(im, src)
    c.src_version = source_version(src)
    c.version = version or c.src_version
    groups = RULINGS[rulings]["groups"]
    downs = {g: (f"INHERITED from {rulings}, the owner must confirm it for this build: {why}" if inherited else why)
             for g, why in groups.items()}
    for g, since in GROUP_SINCE.items():
        if c.version and _ver(c.version) < _ver(since):
            downs[g] = f"not part of this build's pin: uimod's {g} group was written for {since} and later"
    done: dict[str, Item] = {}
    todo = list(RECIPES)
    while todo:
        later = []
        for key, group, f in todo:
            c.anchors, c.checks = [], []
            it = Item(key, group)
            it.stood_down = next((why for g, why in downs.items() if group == g or group.startswith(g + ".")), "")
            try:
                v = f(c)
                it.value, it.ok = v, True
                c.got[key] = v
            except Pending:
                later.append((key, group, f))
                continue
            except Absent as e:
                it.ok, it.value = True, None
                c.got[key] = None                 # dependents see None and are absent too
                c.checks.append(f"absent on this build: {e}")
            except Fail as e:
                it.why = str(e)
                c.fail_why[key] = str(e)
            except Exception as e:   # a recipe bug is a failure too, never a silent pass
                it.why = f"{type(e).__name__}: {e}"
                c.fail_why[key] = it.why
            it.anchor, it.check = " / ".join(c.anchors), " / ".join(c.checks)
            it.shown = _shown(c, it.value) if it.ok else ""
            done[key] = it
        if len(later) == len(todo):
            for key, group, f in later:      # a dependency cycle: report, never loop
                done[key] = Item(key, group, why="dependency cycle")
                c.fail_why[key] = "dependency cycle"
            break
        todo = later
    items = [done[k] for k, _, _ in RECIPES]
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
            if v is None:
                continue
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
    run.lens, run.context = dict(c.lens), dict(c.context)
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


def report_md(run: Run, prev: dict | None = None) -> str:
    b = run.build
    out = [f"# thinker.dll re-pin report: Thinker Mod v{b['version']}", "",
           f"- DLL: `{Path(b['dll']).name}`  MD5 `{b['md5']}`",
           f"- PE stamp `0x{b['stamp']:08X}`, SizeOfImage `0x{b['size_of_image']:X}`",
           f"- Rulings applied: {b['rulings']} (stood-down groups are searched and listed, never in the table)"
           + (" -- **INHERITED from another build: the owner must confirm every stand-down below for this build**"
              if b.get("rulings_inherited") else ""),
           f"- Result: **{'OK: every site found exactly once and second-checked' if run.ok else 'FAILED: no table written'}**",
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


def _short(v) -> str:
    s = json.dumps(v)
    return f"`{s if len(s) <= 60 else s[:57] + '...'}`"


def _md(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def table_doc(run: Run) -> dict:
    return {"_doc": "Generated by work/scripts/thinker_resolve.py; review with the .md report beside it. The pinned "
                    "build's table is uimod.dll's source of thinker.dll offsets: work/scripts/thinker_pin_header.py "
                    "writes src/uimod/src/thinker_pin.h from it.",
            "build": to_json({k: v for k, v in run.build.items() if k != "dll"}),
            "table": to_json(run.table), "stood_down": run.stood_down}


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
    return out


# ---- comparison with a hand table (thinker_pin_truth.py) ----------------------------------------------------------
PATTERN_KEYS = {"aivis.kOrderVehPrologue", "aivis.kThinkerAirdropPrologue"}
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
        rulings_for(im.md5, a.rulings)      # refuse an unknown build without --rulings BEFORE touching the output
        claim(Path(a.out), sv, im.md5)      # refuse / clear BEFORE any work
        run = resolve(Path(a.dll), Path(a.src), a.rulings, im=im)
    except ValueError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    write(run, Path(a.out), prev)
    for it in run.items:
        if not it.ok and not it.stood_down:
            print(f"FAIL {it.key}: {it.why}", file=sys.stderr)
    print(f"{'OK' if run.ok else 'FAILED'}: {sum(it.ok for it in run.items)}/{len(run.items)} items found and checked, "
          f"{len(run.stood_down)} table keys stood down -> {a.out}")
    return 0 if run.ok else 1


if __name__ == "__main__":
    sys.exit(main())
