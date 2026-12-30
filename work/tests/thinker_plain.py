r"""A SECOND READING of the official thinker.dll, for the tests that would otherwise compare the re-pin resolver with
itself.

The resolver (work\scripts\thinker_resolve.py, over thinker_image.py) wrote the table, the header, the fixture and the
golden of the build it pins. A test that compares one of those with another agrees by construction: it shows that
nothing drifted, not that a value is right. This module reads the same values from the DLL's bytes with pefile, struct
and capstone ONLY. It imports nothing of the resolver, of thinker_image or of any other tool of this repo, and shares
no helper with them (test_thinker_resolve.py::test_the_second_reading_shares_nothing_with_the_resolver holds it to
that), so where it agrees with the table, two readings agree.

It is deliberately the SIMPLE reading: it finds a value and proves nothing about it (no reaching definitions, no
dominance, no census of callers, no source). What a hook may assume at a site stays the resolver's to check and the
mutation tests' to break. It is written for ONE build, the official Thinker 5.6.2 release, and says so when a shape
it expects is not there (Unread) -- a later build that moves a shape gets a new reading, not a looser one.

What it reaches of the 130 keys of the 5.6.2 table, and how (each test that uses a reading says which):

  PIN (2)       the PE header's TimeDateStamp and SizeOfImage.
  INSTALLED     the function Thinker's patch_setup aims an engine site at, from the two forms the release build
  (17)          compiles the install to: inline, `C6 05 <site> E8|E9` then `C7 05 <site+1> <rel32>` (write_jump and
                write_call of a site that holds no call yet), and through the one writer function that re-aims an
                engine call, `mov [esp+4], <function> ; mov [esp], <site>` (either order) right before its call.
                Fourteen aivis keys (Path_find, Path_move, stack_fix, veh_skip and mod_enemy_veh among them) and
                the three ports.
  HEADS (13)    the first whole instructions of such a function that cover 6 bytes (the detour's `push imm32 ; ret`):
                the copied head of each entry hook (five of uimod's, three ports), the airdrop and mod_enemy_veh
                hooks' prologues, and the three lengths the C++ holds (order_veh's, the airdrop and mod_enemy_veh
                detours').
  CELLS (6)     Thinker's own pointer to an engine function: the one aligned dword outside .text that holds the
                engine address (enemy_move, NetDaemon_synch, Buffer_write_l_3, Buffer_write_right_l_5, slide_show,
                slide_hide).
  PORTS (9)     the three installed ports and their heads (above); BaseWin_on_status from patch_setup's store into
                the engine's vtable slot 0x66A3B8; the two slide pointers, each with its single code reference.
  ROUTE (24)    a recursive-descent walk of Path_find and Path_move (both among the 14 above): the occupancy tests,
                their lengths, resume and empty targets, the replayed instructions, the stubs' frame operands,
                Path_zoc_path, its head, its length and its six callers.

  ARTY (2)      action_destroy's one direct call of Thinker's stack_fix and its one of mod_battle_fight (fixes 2 and
                3's sites; stack_fix and veh_skip are two more of the INSTALLED, 16 in all from 5.6.2's fixes).

That is 63 keys (2 + 17 + 13 + 6, BaseWin_on_status, the 22 route keys that are not the two functions, and the two
call sites).

CENSUS: the reads at [register + 8] of Path_find and Path_move that are no occupancy test (13 and 5), after
pointers_followed has refused a body in which those reads need not be all there is to see of a tile's items.

NOT REACHED: the other 67 (NOT_REACHED lists each under its reason). They are places INSIDE a function chosen by what
the code around them means (the reveal, ask and gate sites, the stub witnesses, the frame operands of the pre-attack
and net-reveal stubs), functions Thinker installs at no engine site (found by the resolver from their callers and the
source) with the heads, lengths and call-site lists that hang on them, and the byte tables assembled from all of it.
For these the table, the fixture and the golden remain ONE reading; what stands behind them is the resolver's own
checks and the mutation tests that break them.
"""
from __future__ import annotations

import copy
import functools
import re
import struct
from pathlib import Path

BUILD = "v5.6.2"                     # the one release this reading is written for
ENGINE = (0x401000, 0x67F000)        # terranx.exe's code and read-only data: where an engine site or function lives
DETOUR = 6                           # the bytes an entry hook overwrites: push imm32 ; ret
PUSHAD = 0x20                        # what a stub's pushad puts between itself and the frame it reads


class Unread(Exception):
    """The shape this reading expects is not in the DLL it was given."""


def _one(xs, what: str):
    xs = list(xs)
    if len(xs) != 1:
        raise Unread(f"{what}: expected one, read {len(xs)}: {[hex(x) if isinstance(x, int) else x for x in xs][:8]}")
    return xs[0]


class Plain:
    def __init__(self, dll: Path):
        import pefile
        pe = pefile.PE(str(dll), fast_load=True)
        try:
            self.base = pe.OPTIONAL_HEADER.ImageBase
            self.stamp = pe.FILE_HEADER.TimeDateStamp
            self.size_of_image = pe.OPTIONAL_HEADER.SizeOfImage
            self.img = bytes(pe.get_memory_mapped_image())
            self.sections = [(s.Name.rstrip(b"\0").decode("ascii"), s.VirtualAddress,
                              s.VirtualAddress + max(s.Misc_VirtualSize, s.SizeOfRawData)) for s in pe.sections]
            reloc = pe.OPTIONAL_HEADER.DATA_DIRECTORY[5]
            reloc = (reloc.VirtualAddress, reloc.Size)
        finally:
            pe.close()
        self.text = _one([(lo, hi) for n, lo, hi in self.sections if n == ".text"], "a .text section")
        self.relocs = set()                       # every dword the loader rebases (type 3, HIGHLOW)
        at, end = reloc[0], reloc[0] + reloc[1]
        while at < end:
            page, size = struct.unpack_from("<II", self.img, at)
            if size < 8:
                break
            for k in range((size - 8) // 2):
                e = struct.unpack_from("<H", self.img, at + 8 + 2 * k)[0]
                if e >> 12 == 3:
                    self.relocs.add(page + (e & 0xFFF))
            at += size
        import capstone
        self._md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
        self._md.detail = True
        self._bodies: dict[int, dict] = {}
        self._kept: dict[str, object] = {}

    def kept(self, what: str, make):
        """A reading made once per image."""
        if what not in self._kept:
            self._kept[what] = make()
        return self._kept[what]

    def with_bytes(self, rva: int, new: bytes) -> "Plain":
        """The same image with some bytes replaced, read afresh: how the tests show that a reading follows the bytes
        it is given (and stops, Unread, when the shape it expects is gone)."""
        q = copy.copy(self)
        q.img = self.img[:rva] + new + self.img[rva + len(new):]
        q._bodies, q._kept = {}, {}
        for cached in ("installs", "_e8"):
            q.__dict__.pop(cached, None)
        return q

    # ---- bytes --------------------------------------------------------------------------------------------------
    def u32(self, rva: int) -> int:
        return struct.unpack_from("<I", self.img, rva)[0]

    def in_text(self, rva: int) -> bool:
        return self.text[0] <= rva < self.text[1]

    def _text_hits(self, pattern: bytes):
        lo, hi = self.text
        return [m.start() + lo for m in re.finditer(re.escape(pattern), self.img[lo:hi])]

    # ---- what patch_setup aims at ---------------------------------------------------------------------------------
    @functools.cached_property
    def installs(self) -> dict[int, set]:
        """engine site -> {(kind, function rva)}: `jump`/`call` for the inline form (the opcode byte it writes), `call`
        for a site handed to the writer function (which re-aims the E8 the engine already has there)."""
        lo, hi = self.text
        code = self.img[lo:hi]
        out: dict[int, set] = {}
        for m in re.finditer(rb"\xC6\x05(....)([\xE8\xE9])", code, re.S):
            site = struct.unpack("<I", m.group(1))[0]
            if not ENGINE[0] <= site < ENGINE[1]:
                continue
            k = code.find(b"\xC7\x05" + struct.pack("<I", site + 1), m.end(), m.end() + 32)
            if k < 0:
                raise Unread(f"0x{site:X}: an opcode byte is written and no displacement after it")
            rel = struct.unpack_from("<i", code, k + 6)[0]
            fn = (site + 5 + rel - self.base) & 0xFFFFFFFF
            out.setdefault(site, set()).add(("jump" if m.group(2) == b"\xE9" else "call", fn))
        pair = re.compile(rb"(?:\xC7\x44\x24\x04(....)\xC7\x04\x24(....)|\xC7\x04\x24(....)\xC7\x44\x24\x04(....))"
                          rb"\xE8(....)", re.S)
        handed: dict[int, list] = {}
        for m in pair.finditer(code):
            fn, site = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
            fn, site = struct.unpack("<I", fn)[0] - self.base, struct.unpack("<I", site)[0]
            call = lo + m.end() - 5
            writer = (call + 5 + struct.unpack("<i", m.group(5))[0]) & 0xFFFFFFFF
            if ENGINE[0] <= site < ENGINE[1] and self.in_text(fn):
                handed.setdefault(writer, []).append((site, fn))
        if handed:
            # the writer is the function that takes nearly all of them, and it must be the one that re-aims an E8:
            # `cmp byte ptr [eax], 0xE8` in its first instructions
            writer = max(handed, key=lambda w: len(handed[w]))
            if not any(x.mnemonic == "cmp" and x.op_str == "byte ptr [eax], 0xe8" for x in self.linear(writer, 8)):
                raise Unread(f"+0x{writer:X}: the function the (site, function) pairs go to does not test for an E8")
            for site, fn in handed[writer]:
                out.setdefault(site, set()).add(("call", fn))
        return out

    def installed_at(self, site: int, kind: str) -> int:
        """The ONE function the engine site is aimed at, by an install of that kind."""
        got = self.installs.get(site, set())
        k, fn = _one(got, f"install at engine 0x{site:X}")
        if k != kind:
            raise Unread(f"engine 0x{site:X} is aimed by a {k}, not a {kind}")
        return fn

    # ---- code -----------------------------------------------------------------------------------------------------
    def insn(self, rva: int):
        x = next(self._md.disasm(self.img[rva:rva + 16], rva), None)
        if x is None:
            raise Unread(f"+0x{rva:X}: not an instruction")
        return x

    def linear(self, rva: int, n: int) -> list:
        out = []
        while len(out) < n:
            out.append(self.insn(rva))
            rva += out[-1].size
        return out

    def body(self, entry: int) -> dict:
        """Recursive descent from the entry over direct branches: address -> instruction, in address order. A call
        is stepped over; an indirect jump (a switch) is not followed and is refused, so a body is what is listed."""
        if entry not in self._bodies:
            seen, todo = {}, [entry]
            while todo:
                a = todo.pop()
                while a not in seen:
                    if not self.in_text(a):
                        raise Unread(f"+0x{entry:X}: the walk leaves .text at +0x{a:X}")
                    x = seen[a] = self.insn(a)
                    if x.mnemonic in ("ret", "int3", "ud2", "hlt"):
                        break
                    if x.mnemonic == "jmp":
                        if not x.op_str.startswith("0x"):
                            raise Unread(f"+0x{a:X}: an indirect jump in the body of +0x{entry:X}")
                        a = int(x.op_str, 16)
                        continue
                    if x.mnemonic[0] == "j" or x.mnemonic.startswith("loop"):
                        todo.append(int(x.op_str, 16))
                    a = x.address + x.size
            self._bodies[entry] = dict(sorted(seen.items()))
        return self._bodies[entry]

    def head(self, entry: int, need: int = DETOUR) -> bytes:
        """The first whole instructions of the function that cover `need` bytes."""
        n = 0
        while n < need:
            n += self.insn(entry + n).size
        return self.img[entry:entry + n]

    def raw_callers(self, fn: int) -> list[int]:
        """Every place in .text where the bytes E8 <rel32> aim at fn. A SUPERSET of its real direct calls (the bytes
        may lie inside another instruction), so `these are all its callers` is safe to conclude from it."""
        return self._e8.get(fn, [])

    @functools.cached_property
    def _e8(self) -> dict[int, list[int]]:
        lo, hi = self.text
        out: dict[int, list[int]] = {}
        for m in re.finditer(rb"\xE8", self.img[lo:hi - 4]):
            a = lo + m.start()
            to = (a + 5 + struct.unpack_from("<i", self.img, a + 1)[0]) & 0xFFFFFFFF
            if lo <= to < hi:
                out.setdefault(to, []).append(a)
        return out

    # ---- data -----------------------------------------------------------------------------------------------------
    def cells_holding(self, value: int) -> list[int]:
        """Every aligned dword outside .text that holds the value."""
        want = struct.pack("<I", value)
        return [a for n, lo, hi in self.sections if n != ".text"
                for a in range(lo, min(hi, len(self.img)) - 3, 4) if self.img[a:a + 4] == want]

    def code_refs(self, rva: int) -> list[int]:
        """Where .text holds the address of rva as a rebased dword: the position of that operand."""
        return [a for a in self._text_hits(struct.pack("<I", self.base + rva)) if a in self.relocs]

    def pointer_to(self, engine_va: int) -> int:
        """Thinker's own pointer to an engine function: the one dword that holds its address, which code names; and
        no code holds the engine address itself."""
        cell = _one(self.cells_holding(engine_va), f"dword holding engine 0x{engine_va:X}")
        if not self.code_refs(cell):
            raise Unread(f"+0x{cell:X} holds engine 0x{engine_va:X} and no code names it")
        if self._text_hits(struct.pack("<I", engine_va)):
            raise Unread(f"code holds engine 0x{engine_va:X} itself")
        return cell


def hexbytes(b: bytes) -> str:
    return b.hex(" ").upper()


def asm(x) -> str:
    return f"{x.mnemonic} {x.op_str}".strip()


def _mem(x, k: int):
    """(base register name, index register name, disp, size) of operand k when it is memory, else None."""
    from capstone import x86_const as X
    if k >= len(x.operands) or x.operands[k].type != X.X86_OP_MEM:
        return None
    o = x.operands[k]
    return (x.reg_name(o.mem.base) if o.mem.base else None, x.reg_name(o.mem.index) if o.mem.index else None,
            o.mem.disp, o.size)


def _imm(x, k: int):
    from capstone import x86_const as X
    return x.operands[k].imm if k < len(x.operands) and x.operands[k].type == X.X86_OP_IMM else None


# ==== the values ======================================================================================================
#: table key -> (the kind of install, the engine sites patch_setup aims at the function). The sites are the engine's:
#: the entry of the function Thinker replaces (jump), or the engine's own call of it (call).
INSTALLED = {
    "aivis.kOrderVeh": ("jump", (0x5947C0,)),
    "aivis.kSpotLoc": ("jump", (0x5B5AD0,)),
    "aivis.kThinkerAirdrop": ("jump", (0x4CC360,)),
    "aivis.kThinkerDestroy": ("jump", (0x4CAA50,)),
    "aivis.kThinkerFactionUpkeep": ("jump", (0x527290,)),
    "aivis.kModEnemyMove": ("call", (0x579362,)),
    "aivis.kModBattleFight": ("call", (0x4CACFD, 0x567234)),
    "aivis.kModBattleFight2": ("call", (0x506ADE, 0x568B1C, 0x5697AC, 0x56A2E2)),
    "aivis.kThinkerEnemyTurn": ("call", (0x5295C0, 0x528289)),
    "aivis.kThinkerPathFind": ("call", (0x467695,)),
    "aivis.kThinkerPathMove": ("call", (0x4CB36C, 0x517B6D, 0x566EBB, 0x577248, 0x579056)),
    "ports.kHumanTurn": ("jump", (0x514050,)),
    "ports.kVehTurn": ("jump", (0x513B90,)),
    "ports.kSetCenter": ("jump", (0x46B1F0,)),
    "aivis.kThinkerStackFix": ("jump", (0x5B8E10,)),   # fixes 2 and 3 (5.6.2 on): the scan's stack_fix ...
    "aivis.kThinkerVehSkip": ("jump", (0x5C1D20,)),    # ... and the veh_skip a BLOCK spends the firer's moves with
    "aivis.kModEnemyVeh": ("call", (0x579703, 0x513F08)),   # the single-player attack flags (5.6.2 on)
}
#: the copied head of an entry hook -> the installed function it is the head of
HEADS = {
    "aivis.kOrderVehPrologue": "aivis.kOrderVeh",
    "aivis.kFactionUpkeepHead": "aivis.kThinkerFactionUpkeep",
    "aivis.kEnemyTurnHead": "aivis.kThinkerEnemyTurn",
    "aivis.kBattleFight2Head": "aivis.kModBattleFight2",
    "aivis.kDestroyHead": "aivis.kThinkerDestroy",
    "ports.kHumanTurnHead": "ports.kHumanTurn",
    "ports.kVehTurnHead": "ports.kVehTurn",
    "ports.kSetCenterHead": "ports.kSetCenter",
}
#: Thinker's pointer to an engine function -> that function's address in terranx.exe
CELLS = {
    "aivis.kEnemyMovePtr": 0x56B5B0,
    "aivis.kNetSynchPtr": 0x532E00,
    "text.kPtrWriteL3": 0x5DCEA0,
    "text.kPtrWriteRightL5": 0x5DD3B0,
    "ports.kSlideShowPtr": 0x45D440,
    "ports.kSlideHidePtr": 0x45D970,
}
VA_BASEWIN_ON_STATUS, VA_BASEWIN_VTBL_SLOT = 0x41DAD0, 0x66A3B8


def installed(p: Plain) -> dict:
    """The 17 installed functions, the 13 values read off their first bytes, the 6 pointers and the 2 header fields."""
    return dict(p.kept("installed", lambda: _installed(p)))


def _installed(p: Plain) -> dict:
    out = {"pin.stamp": p.stamp, "pin.size_of_image": p.size_of_image}
    for key, (kind, sites) in INSTALLED.items():
        out[key] = _one({p.installed_at(s, kind) for s in sites}, f"function for {key}")
    for key, fn in HEADS.items():
        out[key] = hexbytes(p.head(out[fn]))
    # order_veh's hook holds the length of the head it copies; the airdrop hook copies its seven bytes and pins the
    # opcode byte after them as well
    out["aivis.len.kOrderVeh"] = len(p.head(out["aivis.kOrderVeh"]))
    drop = p.head(out["aivis.kThinkerAirdrop"])
    out["aivis.kThinkerAirdropDetourLen"] = len(drop)
    out["aivis.kThinkerAirdropPrologue"] = hexbytes(p.img[out["aivis.kThinkerAirdrop"]:][:len(drop) + 1])
    # (mod_enemy_veh's hook the same way: its head, and the opcode byte after it)
    mev = p.head(out["aivis.kModEnemyVeh"])
    out["aivis.kModEnemyVehDetourLen"] = len(mev)
    out["aivis.kModEnemyVehPrologue"] = hexbytes(p.img[out["aivis.kModEnemyVeh"]:][:len(mev) + 1])
    for key, va in CELLS.items():
        out[key] = p.pointer_to(va)
    return out


def ports(p: Plain) -> tuple[dict, dict]:
    """(the nine ports values, what was read on the way): the three ports and their heads; BaseWin_on_status, from
    patch_setup's store into the engine's vtable slot; the two slide pointers and their single code reference."""
    out, seen = p.kept("ports", lambda: _ports(p))
    return dict(out), dict(seen)


def _ports(p: Plain) -> tuple[dict, dict]:
    got = installed(p)
    out = {k: got[k] for k in got if k.startswith("ports.")}
    # the slot's address is held in one dword; one instruction loads it; the engine handler's address appears once
    # in code, in the compare that guards the store; the store through the loaded register follows it
    slot_cell = _one(p.cells_holding(VA_BASEWIN_VTBL_SLOT), "dword holding the vtable slot's address 0x66A3B8")
    ref = _one(p.code_refs(slot_cell), "code reference to that dword")
    load = _one([x for back in (1, 2) for x in [p.insn(ref - back)]
                 if x.address + x.size == ref + 4 and x.mnemonic == "mov" and _mem(x, 1) == (None, None, p.base + slot_cell, 4)],
                "load of the slot's address into a register")
    reg = load.op_str.split(",")[0]
    guard = _one(p._text_hits(struct.pack("<I", VA_BASEWIN_ON_STATUS)), "place code holds engine BaseWin_on_status") - 1
    if asm(p.insn(guard)) != f"cmp eax, 0x{VA_BASEWIN_ON_STATUS:x}":
        raise Unread(f"+0x{guard:X}: not the compare with the engine's handler")
    store = _one([x for x in p.linear(guard, 6) if x.mnemonic == "mov" and _mem(x, 0) == (reg, None, 0, 4)
                  and _imm(x, 1) is not None and (x.address + x.size - 4) in p.relocs],
                 "store of a thinker.dll address through the slot register")
    # ... and the register still holds the slot there: nothing between the load and the store writes it
    a, between = load.address + load.size, []
    while a < store.address:
        between.append(p.insn(a))
        a += between[-1].size
    if a != store.address or any(reg in [x.reg_name(r) for r in x.regs_access()[1]] for x in between):
        raise Unread(f"the slot register {reg} is written between +0x{load.address:X} and +0x{store.address:X}")
    on_status = (_imm(store, 1) & 0xFFFFFFFF) - p.base
    out["ports.kBaseWinOnStatus"] = on_status
    seen = {"slot_cell": slot_cell, "load": load.address, "guard": guard, "store": store.address, "calls": {}}
    body = p.body(on_status)
    for key in ("ports.kSlideShowPtr", "ports.kSlideHidePtr"):
        cell = out[key]
        ref = _one(p.code_refs(cell), f"code reference to {key}")
        call = _one([x for x in body.values() if x.address < ref < x.address + x.size], "instruction of "
                    "BaseWin_on_status holding that reference")
        if asm(call) != f"call dword ptr [0x{p.base + cell:x}]":
            raise Unread(f"+0x{call.address:X}: {asm(call)} is not a call through the pointer")
        seen["calls"][key] = call.address
    return out, seen


PATH_FIND_SITE = INSTALLED["aivis.kThinkerPathFind"][1][0]
UNIT_BIT = 2                        # bit 1 of a tile's items byte at +8: a unit stands on the tile


def _is_call(x) -> bool:
    return x.mnemonic == "call" and x.op_str.startswith("0x")


def occupancy_tests(p: Plain, fn: int) -> list:
    """`test byte ptr [r + 8], 2` in the body: the form both of Path_find's occupancy tests have."""
    return [x for x in p.body(fn).values()
            if x.mnemonic == "test" and (_mem(x, 0) or (None,) * 4)[1:] == (None, 8, 1) and _imm(x, 1) == UNIT_BIT]


def arty(p: Plain) -> dict:
    """Fixes 2 and 3's two call sites (5.6.2 on): action_destroy's one direct call of Thinker's stack_fix and its one
    direct call of mod_battle_fight, from a walk of the function (both callees among the installed functions)."""
    return dict(p.kept("arty", lambda: _arty(p)))


def _arty(p: Plain) -> dict:
    got = installed(p)
    body = p.body(got["aivis.kThinkerDestroy"])
    out = {}
    for key, fn in (("aivis.kBombDefendCall", "aivis.kThinkerStackFix"), ("aivis.kDuelCall", "aivis.kModBattleFight")):
        out[key] = _one([a for a, x in body.items() if x.mnemonic == "call" and x.op_str == f"0x{got[fn]:x}"],
                        f"call of {fn} in action_destroy")
    return out


def route(p: Plain) -> dict:
    """The 24 values of the route group, from a walk of Path_find and Path_move."""
    return dict(p.kept("route", lambda: _route(p)))


def _route(p: Plain) -> dict:
    got = installed(p)
    pf, pm = got["aivis.kThinkerPathFind"], got["aivis.kThinkerPathMove"]
    F, M = p.body(pf), p.body(pm)
    out = {"aivis.kThinkerPathFind": pf, "aivis.kThinkerPathMove": pm}

    # Path_zoc_path is Path_find's private helper that asks who stands on a tile (path.cpp: adj->veh_who()): the one
    # function Path_find calls that nothing else in the DLL calls and that tests the unit bit itself
    callees = {int(x.op_str, 16) for x in F.values() if _is_call(x)}
    zoc = _one([t for t in sorted(callees) if p.in_text(t) and all(a in F for a in p.raw_callers(t))
                and occupancy_tests(p, t)], "function called from Path_find alone that tests a tile's unit bit")
    out["aivis.kThinkerZocPath"] = zoc
    out["aivis.kZocPathHead"] = hexbytes(p.head(zoc))
    out["aivis.len.kThinkerZocPath"] = len(p.head(zoc))
    out["aivis.kZocPathCalls"] = [a for a, x in F.items() if _is_call(x) and int(x.op_str, 16) == zoc]

    # Path_find: the two tests of the unit bit, each with the `je` it decides (the pair is what the stub replaces)
    tests = occupancy_tests(p, pf)
    if len(tests) != 2:
        raise Unread(f"Path_find tests the unit bit {len(tests)} times in the form `test byte ptr [r + 8], 2`")
    # the stub reads the function's arguments through the pointer its realigned prologue keeps in one frame slot
    pro = p.linear(pf, 16)
    argp = _one([x.op_str.split(",")[0] for x in pro if asm(x).startswith("lea ") and x.op_str.endswith(", [esp + 8]")],
                "argument-pointer register of Path_find's realigned prologue")
    slot = _one([_mem(x, 0)[2] for x in pro if x.mnemonic == "mov" and x.op_str.endswith(f", {argp}")
                 and (_mem(x, 0) or (None,))[0] == "ebp"], "store of the argument pointer to its frame slot")
    for tag, t in zip(("Occ1", "Occ2"), tests):
        je = F[t.address + t.size]
        if je.mnemonic != "je":
            raise Unread(f"+0x{t.address:X}: the occupancy test is followed by {asm(je)}")
        out[f"aivis.kPathFind{tag}Site"] = t.address
        out[f"aivis.len.kPathFind{tag}Site"] = t.size + je.size
        out[f"aivis.kPathFind{tag}Resume"] = je.address + je.size
        out[f"aivis.kPathFind{tag}Empty"] = int(je.op_str, 16)
        out[f"aivis.replay.kPathFind{tag}Site"] = asm(t)
        out[f"aivis.StubPathFind{tag}T"] = [f"ebp-0x{-slot:X}"]

    # Path_move: the items dword is loaded and kept in a frame slot, then `test al, 3 ; je`. The stub replaces the
    # load and the store, and reads the faction the prologue kept
    test = _one([x for x in M.values() if asm(x) == "test al, 3"], "`test al, 3` in Path_move")
    order = list(M)
    load, store = (M[order[order.index(test.address) - k]] for k in (2, 1))
    je = M[test.address + test.size]
    if not (load.mnemonic == "mov" and load.op_str.startswith("eax, dword ptr [") and (_mem(load, 1) or ())[1:] == (None, 8, 4)
            and load.address + load.size == store.address and store.address + store.size == test.address
            and store.mnemonic == "mov" and store.op_str.endswith(", eax") and (_mem(store, 0) or ())[:2] == ("esp", None)
            and je.mnemonic == "je"):
        raise Unread(f"+0x{load.address:X}: {asm(load)} ; {asm(store)} ; {asm(test)} ; {asm(je)}")
    items = _mem(store, 0)[2]
    pro = p.linear(pm, 14)
    faction = _one([_mem(b, 0)[2] for a, b in zip(pro, pro[1:]) if asm(a) == "movzx eax, byte ptr [eax + 0xe]"
                    and b.mnemonic == "mov" and b.op_str.endswith(", eax") and (_mem(b, 0) or ())[:2] == ("esp", None)],
                   "store of the moving unit's faction (the byte at +0xE of its record) to a frame slot")
    out["aivis.kPathMoveOccSite"] = load.address
    out["aivis.len.kPathMoveOccSite"] = load.size + store.size
    out["aivis.kPathMoveOccResume"] = test.address
    out["aivis.kPathMoveOccEmpty"] = int(je.op_str, 16)
    out["aivis.replay.kPathMoveOccSite"] = f"{asm(load)} ; {asm(store)}"
    out["aivis.StubPathMoveOccT"] = [f"esp+0x{faction + PUSHAD:X}", f"esp+0x{items:X}", f"esp+0x{items:X}"]
    return out


def reads_at_8(p: Plain, fn: int) -> list[int]:
    """Every instruction of the body that READS memory at [register + 8], with or without an index register: a field
    at +8 of something a register points to, which is where a tile keeps its items. Not through esp (the function's own
    outgoing arguments and frame), and not an address merely formed (lea)."""
    from capstone import CS_AC_READ
    out = []
    for a, x in p.body(fn).items():
        if x.mnemonic == "lea":
            continue
        for k, o in enumerate(x.operands):
            m = _mem(x, k)
            if m and m[2] == 8 and m[0] not in (None, "esp") and (o.access & CS_AC_READ):
                out.append(a)
                break
    return out


# ---- what a pointer read past at +8 is used for, and what the value read there is used for ---------------------------
# Every value a function makes is followed on its own, forward from the instruction that makes it: which places (a
# register, or a dword of the frame) hold it, and how far it has been moved. Nothing is known of what it means.
_PARTS = {f"e{r}": {f"e{r}", r, f"{r[0]}l", f"{r[0]}h"} for r in ("ax", "bx", "cx", "dx")} | \
    {f"e{r}": {f"e{r}", r} for r in ("si", "di", "bp")}
_PADDING = re.compile(r"nop.*|xchg ax, ax|lea (e..), \[\1(?: \+ 0)?\]|mov (e..), \2")
_NUM = r"(?:0x[0-9a-f]+|\d+)"
_UNKNOWN = "an unknown amount"


class _Follow:
    """The body of one function, for following a value through it."""

    def __init__(self, p: Plain, fn: int):
        self.p, self.body = p, p.body(fn)
        self.frame = "ebp" if any(asm(x) == "mov ebp, esp" for x in p.linear(fn, 12)) else "esp"
        self.steps: dict = {}
        self.nexts, self.text, self.mems, self.reads, self.writes = {}, {}, {}, {}, {}
        for a, x in self.body.items():
            jump = [int(x.op_str, 16)] if x.mnemonic[0] == "j" else []
            self.nexts[a] = jump if x.mnemonic == "jmp" else [] if x.mnemonic in ("ret", "int3", "ud2", "hlt") else \
                jump + [a + x.size]
            self.text[a] = asm(x).replace("cs:", "")
            self.mems[a] = [q for q in (_mem(x, k) for k in range(len(x.operands))) if q]
            self.reads[a], self.writes[a] = ({x.reg_name(r) for r in rs} for rs in x.regs_access())

    def made(self) -> list[tuple[int, str]]:
        """(instruction, register) wherever a register is given a value that is not another place's, moved or not."""
        moves = re.compile(rf"mov e.., e..|lea e.., \[(?!esp|{self.frame})e..(?: [+-] {_NUM})?\]|(?:add|sub) e.., -?{_NUM}|"
                           "(?:inc|dec) e..")
        return [(a, r) for a, t in self.text.items() if not _PADDING.fullmatch(t) and not moves.fullmatch(t)
                for r in _PARTS if r != self.frame
                and (r in ("eax", "ecx", "edx") if t.startswith("call") else r in self.writes[a])]

    def step(self, a: int, at):
        """What the instruction does with a value held at `at` (a register, or a displacement from the frame register):
          * [(a place that holds it afterwards, how much further moved)], with (r, "made of it") for a register that is
            computed from it;
          * [(displacement, bytes)] of what is accessed through it; with an index register 0 bytes, and no displacement
            (None) unless it is the base and the index is scaled;
          * None, or a complaint: (why, whether it also holds for a value that has not been moved)."""
        x, t, mems, wr = self.body[a], self.text[a], self.mems[a], self.writes[a]
        m = t.split(" ")[0]
        stays = [(at, 0)]
        if _PADDING.fullmatch(t):
            return stays, [], None
        if isinstance(at, int):                               # ---- a dword of the frame
            if self.frame == "esp" and m != "call" and "esp" in wr:
                y = x                                         # esp moves: the function's end, or it is lost sight of
                while y.mnemonic == "pop" or y.op_str.startswith("esp, "):
                    y = self.p.insn(y.address + y.size)
                return [], [], None if y.mnemonic == "ret" else ("the frame moves under it", True)
            if m == "lea" or not any(b == self.frame and i is None and d < at + 4 and at < d + n for b, i, d, n in mems):
                return stays, [], None
            exact = (self.frame, None, at, 4) in mems
            if exact and re.fullmatch(r"mov e.., dword ptr \[[^\]]*\]", t):
                return stays + [(t[4:7], 0)], [], None
            if exact and t.startswith("mov dword ptr"):
                return [], [], None                           # another value stands there now
            if re.fullmatch(r"mov\w* \w+, (?:byte|word) ptr \[[^\]]*\]", t) or exact and m in ("cmp", "test"):
                return stays, [], None                        # a part of it is read, or it is compared
            return [(at, _UNKNOWN)], [], None if m == "mov" else ("its place in the frame is changed or copied", True)
        # ---- a register
        if m not in ("call", "ret") and not (self.reads[a] | wr) & _PARTS[at]:
            return stays, [], None                            # not in this instruction
        if m == "call" and at in ("eax", "ecx", "edx"):
            return [], [], ("the function called may read it", False) if self.read_by_callee(x, at) else None
        if m == "ret" and at == "eax":
            return [], [], ("it is returned", False)
        q = re.fullmatch(rf"lea (e..), \[{at}(?: ([+-]) ({_NUM}))?\]", t)
        if q:
            by = int(q[3] or "0", 0) * (-1 if q[2] == "-" else 1)
            return ([] if q[1] == at else stays) + [(q[1], by)], [], None
        q = re.fullmatch(rf"(add|sub|inc|dec) {at}(?:, (-?{_NUM}))?", t)
        if q:
            return [(at, int(q[2] or "1", 0) * (-1 if q[1] in ("sub", "dec") else 1))], [], None
        q = re.fullmatch(rf"(?:mov|cmov\w+) (e..), {at}", t)
        if q:
            return stays + [(q[1], 0)], [], None
        if re.fullmatch(rf"(?:xor|sub|sbb) {at}, {at}", t):
            return [], [], None
        left = [] if at in wr and not m.startswith("cmov") else stays      # (else another value stands there now)
        named = [n for o in x.operands if o.type == 1 for n in [x.reg_name(o.reg)] if n in _PARTS[at]
                 and (o.access & 1 or n != at)]               # named for itself: read, or a part of it written
        address = [q for q in mems if at in q[:2]]
        if address and (m == "lea" or any(i for _b, i, _d, _n in address)):
            made = [(r, "made of it") for r in _PARTS if m == "lea" and r in wr]
            array = re.search(rf"\[{at} \+ e..\*", t)       # an element of the array it points to
            return left + made, [(d if array else None, 0) for _b, _i, d, _n in address], \
                ("it is added to another register", True)
        through = [(d, n) for _b, _i, d, n in address]
        if m in ("cmp", "test") or not named and (address or not self.reads[a] & _PARTS[at]):
            return left, through, None
        if named == [at] and t.startswith("mov dword ptr"):
            return stays + [(d, 0) for b, i, d, _n in mems if b == self.frame and not i], through, ("it is stored", False)
        return left + [(r, "made of it") for r in _PARTS if r in wr], through, ("something is computed from it", True)

    def read_by_callee(self, x, reg: str) -> bool:
        """Whether a function called with something in reg reads it before writing it. Through a pointer: yes."""
        if not x.op_str.startswith("0x"):
            return True
        seen, todo = set(), [int(x.op_str, 16)]
        while todo:
            a = todo.pop()
            if a in seen:
                continue
            seen.add(a)
            y = self.p.insn(a)
            rd, wr = ({y.reg_name(r) for r in rs} for rs in y.regs_access())
            if asm(y) in (f"xor {reg}, {reg}", f"sub {reg}, {reg}"):
                continue
            if rd & _PARTS[reg] or y.mnemonic == "call" or y.mnemonic == "jmp" and not y.op_str.startswith("0x"):
                return True
            if reg not in wr and y.mnemonic != "ret":
                todo += [int(y.op_str, 16)] if y.mnemonic[0] == "j" else []
                todo += [a + y.size] if y.mnemonic != "jmp" else []
        return False

    def follow(self, a: int, reg: str, products: bool = False):
        """The value instruction a leaves in reg, on every path: ([(instruction, how far it was moved, displacement,
        bytes)] accessed through it, [(instruction, why)] complained of). `products`: and what is computed from it."""
        seen, reads, bad = {}, {}, {}
        todo = [(n, reg, 0) for n in self.nexts[a]]
        while todo:
            a, at, off = todo.pop()
            if (a, at) in seen:
                if seen[a, at] in (off, _UNKNOWN):
                    continue
                off = _UNKNOWN                                # it comes here moved by two amounts
            seen[a, at] = off
            if (a, at) not in self.steps:
                self.steps[a, at] = self.step(a, at)
            after, through, why = self.steps[a, at]
            for d, n in through:
                reads[a, d] = (self.body[a], off, d, n)
            if why and (why[1] or off != 0):
                bad[a] = (self.body[a], why[0])
            for place, by in after:
                if place not in ("esp", self.frame) and (by != "made of it" or products):
                    o = _UNKNOWN if off == _UNKNOWN or isinstance(by, str) else off + by
                    todo += [(n, place, o) for n in self.nexts[a]]
        return list(reads.values()), list(bad.values())


def pointers_followed(p: Plain, fn: int) -> None:
    """Refuses (Unread) a body in which the reads at [register + 8] need not be all there is to see of a tile's items:
      * a value the body makes and reads past at byte 8 may be a tile's address. Then every read of byte 8 through it is
        `[r + 8]` with r unmoved, every other access is at one known distance from it, and it is only copied, compared,
        moved by a constant or, unmoved, stored or passed on;
      * a value READ at [register + 8] may be a tile's items. Then neither it nor anything computed from it is added to
        the address of a table (a displacement inside thinker.dll's image or the engine's) or to another register,
        unless that is a scaled index beside it (a pointer into an array)."""
    f = _Follow(p, fn)
    where = lambda x: f"+0x{x.address:X} `{asm(x)}`"                                       # noqa: E731
    arguments = set()                                         # reads of the function's own arguments: no tile's
    for a, r in f.made():
        reads, bad = f.follow(a, r)
        at8 = {x.address: off for x, off, d, n in reads
               if d is not None and (0 if off == _UNKNOWN else off) + d <= 8 < (0 if off == _UNKNOWN else off) + d + n}
        if f.text[a] == f"lea {r}, [esp + 8]":
            arguments |= set(at8)
            continue
        if not at8:
            continue
        for x, off, d, _n in reads:
            if off == _UNKNOWN or x.address in at8 and (off, d) != (0, 8):
                raise Unread(f"{where(x)}: byte 8 past the pointer made at {where(f.body[a])}, which was moved by {off}, "
                             "may be read here, and not as [register + 8]")
        for x, why in bad:
            raise Unread(f"{where(x)}: the pointer made at {where(f.body[a])} is lost sight of ({why})")
    for a in set(reads_at_8(p, fn)) - arguments:
        for r in [r for r in _PARTS if r in f.writes[a]]:
            for y, _off, d, _n in f.follow(a, r, products=True)[0]:
                at = (d or 0) & 0xFFFFFFFF
                if d is None or p.base <= at < p.base + p.size_of_image or 0x400000 <= at < 0xA00000:
                    raise Unread(f"{where(y)}: what {where(f.body[a])} reads at +8 is an index here, no pointer")


def census(p: Plain) -> dict:
    """Per route function: the reads at +8 that are NOT one of the occupancy tests the stubs replace -- what the
    resolver's census must list as its exceptions, one for one."""
    got = route(p)
    pf, pm = got["aivis.kThinkerPathFind"], got["aivis.kThinkerPathMove"]
    for fn in (pf, pm):
        pointers_followed(p, fn)
    replaced = {pf: {got["aivis.kPathFindOcc1Site"], got["aivis.kPathFindOcc2Site"]}, pm: {got["aivis.kPathMoveOccSite"]}}
    return {fn: [a for a in reads_at_8(p, fn) if a not in replaced[fn]] for fn in (pf, pm)}


@functools.lru_cache(maxsize=2)
def read(dll: Path) -> Plain:
    return Plain(dll)


#: The keys of the 5.6.2 table this reading does not reach, by why. A key added to the table must be put in one of the
#: readings above or here (test_thinker_resolve.py::test_5_6_2_the_second_reading_and_what_it_does_not_reach).
NOT_REACHED = {
    "a place inside a function, chosen by what the code around it means": (
        "aivis.kSiteZocMoveGate", "aivis.kSiteZocReveal", "aivis.kSiteRollReveal", "aivis.kSiteAirdropPact",
        "aivis.kAirdropPactWitness", "aivis.kAirdropPactWitnessBytes", "aivis.kArtySpCall", "aivis.kArtyNetCall",
        "aivis.kAskSite", "aivis.kAskResume", "aivis.kAskCancel", "aivis.len.kAskSite", "aivis.replay.kAskSite",
        "aivis.kNetRevealSite", "aivis.kNetRevealResume", "aivis.len.kNetRevealSite", "aivis.replay.kNetRevealSite",
        "aivis.kStubs.ebx.site", "aivis.kStubs.ebx.witness", "aivis.kStubs.ebx.bytes",
        "aivis.kStubs.esi.site", "aivis.kStubs.esi.witness", "aivis.kStubs.esi.bytes",
        "aivis.StubPreAttackT", "aivis.StubNetRevealT", "text.kLabelPopSizeRef",
        "aivis.StubBombDefendT", "aivis.kNerveSite", "aivis.kNerveResume", "aivis.kNerveJoin", "aivis.len.kNerveSite",
        "aivis.replay.kNerveSite", "aivis.StubNerveGateT"),
    "a table of Thinker's own data, found through the release source's path.h (aivis.kTableOffsetX ...)": (
        "aivis.kTableOffsetX", "aivis.kTableOffsetY", "aivis.kTableRange", "aivis.kMaxTableRange",
        "aivis.kTableOffsetXAt", "aivis.kTableOffsetYAt", "aivis.kTableRangeAt", "aivis.kFightOffsetXAt",
        "aivis.kFightOffsetYAt"),
    "a function Thinker installs at no engine site, and what is read off its first bytes": (
        "aivis.kAtWar", "aivis.kHasPact", "aivis.kStackSearch", "aivis.kAllowCombat", "aivis.kNonAllyInTile",
        "aivis.kModZocMove", "aivis.kModZocSea", "aivis.kModZocVeh", "aivis.kModZocAny",
        "aivis.kZocAnyHead", "aivis.kZocVehHead", "aivis.kZocSeaHead", "aivis.len.kModZocAny", "aivis.len.kModZocVeh",
        "aivis.len.kModZocSea", "aivis.imm.kModZocAny", "aivis.imm.kModZocSea"),
    "a list of the call sites of such a function, or of a switch's cases": (
        "aivis.kSitesNonAlly", "aivis.kSitesStackSearch", "aivis.kSitesAllowCombat", "aivis.kNetResynchCalls"),
    "a variable of Thinker's own, which holds no engine address to find it by": ("text.kLabelPopSize",),
    "a table assembled from the values above (the route rows of the first two are read: route_witnesses)": (
        "aivis.BytesAtT", "aivis.W", "text.kSites"),
}


def route_witnesses(p: Plain) -> dict:
    """name in aivis.W -> (rva, the image's bytes from there on): the three route sites the bake's byte check
    reads. How MANY bytes a witness holds is the resolver's choice; where it starts and what the image holds there
    is read here."""
    got = route(p)
    return {name: (got[key], p.img[got[key]:got[key] + 32]) for name, key in (
        ("pathFindOcc1", "aivis.kPathFindOcc1Site"), ("pathFindOcc2", "aivis.kPathFindOcc2Site"),
        ("pathMoveOcc", "aivis.kPathMoveOccSite"))}


def canon(v):
    """A value in one spelling, whoever wrote it: this reading (an int, text), the table's JSON (0x... text) or the
    fixture as loaded. Offsets become ints; the spaces go out of text (the table and the fixture space a replayed
    instruction differently)."""
    if isinstance(v, list):
        return [canon(x) for x in v]
    if isinstance(v, str):
        return int(v, 16) if re.fullmatch(r"0x[0-9A-Fa-f]+", v) else v.replace(" ", "")
    return v
