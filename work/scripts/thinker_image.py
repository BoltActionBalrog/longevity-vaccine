r"""thinker_image.py -- one official thinker.dll, disassembled once and indexed for anchor queries.

The re-pin resolver (thinker_resolve.py) finds every site uimod.dll patches inside thinker.dll by ANCHORS that a GCC
-O2 rebuild cannot rearrange. This module holds the index those anchors query; it knows nothing about our sites.

What it indexes (all offsets are image-relative RVAs, the way uimod.dll's tables hold them):
  * a linear sweep of .text (capstone; an undecodable byte is stepped over and the sweep goes on);
  * direct calls / jumps (E8 / E9 rel32): target -> sites;
  * calls through a memory cell (`call dword ptr [cell]`, FF 15): cell -> sites. Thinker reaches the game's
    functions through .data cells that hold the engine's FIXED address (engine.h: `Fx x = (Fx)0x5DCEA0;`), so
    "the cell holding engine 0x5DCEA0" and "every call through it" survive any rebuild;
  * every relocated dword (the loader's .reloc table): which instruction references which DLL address (strings,
    .data cells, function pointers);
  * every instruction operand that is an absolute ENGINE address (the game exe never moves: 0x400000..0xA00000);
  * patch_setup's (engine site -> Thinker function) pairs: write_call / write_jump(site, func) compiles to
    `mov [esp+4], func ; mov [esp], site` with both as immediates, so the DLL itself says which of its functions
    Thinker installs at each FIXED engine address (thinker_symbols.py, the same join);
  * function starts: E8 targets, patch_setup functions, address-taken .text pointers, exports.

Nothing here reads the game, launches anything, or needs Thinker's source.
"""
from __future__ import annotations

import bisect
import hashlib
import re
import struct
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

ENGINE_LO, ENGINE_HI = 0x400000, 0xA00000     # terranx.exe's image (code + data + bss); fixed, never relocated
_HEX = re.compile(r"0x[0-9a-f]+")
_JTAB = re.compile(r"dword ptr \[e[a-z]{2}\*4 \+ (0x[0-9a-f]+)\]$")
_ARG0_IMM = re.compile(r"dword ptr \[esp\], (0x[0-9a-f]+)")
_ARG1_IMM = re.compile(r"dword ptr \[esp \+ 4\], (0x[0-9a-f]+)")
_NO_FALLTHROUGH = {"jmp", "ret", "retf", "ud2", "int3", "hlt"}
_REG32 = {}
for _r32, _subs in (("eax", ("ax", "al", "ah")), ("ebx", ("bx", "bl", "bh")), ("ecx", ("cx", "cl", "ch")),
                    ("edx", ("dx", "dl", "dh")), ("esi", ("si",)), ("edi", ("di",)), ("ebp", ("bp",)), ("esp", ("sp",))):
    _REG32[_r32] = _r32
    for _s in _subs:
        _REG32[_s] = _r32
CALLER_SAVED = ("eax", "ecx", "edx")
_PAD = re.compile(r"^(lea (e[a-z]{2}), (?:cs:)?\[\2(?: \+ 0)?\]|mov (e[a-z]{2}), \3|xchg ax, ax)$")


@dataclass
class Insn:
    addr: int
    size: int
    mnem: str
    ops: str


@dataclass
class Image:
    path: Path
    md5: str
    img: bytes
    base: int
    size_of_image: int
    stamp: int
    sections: list[tuple[str, int, int]]
    text_lo: int
    text_hi: int
    relocs: set[int]
    exports: dict[str, int]
    # filled by _index
    addrs: list[int] = field(default_factory=list)
    insns: list[Insn] = field(default_factory=list)
    calls: dict[int, list[int]] = field(default_factory=lambda: defaultdict(list))        # E8 target -> sites
    jumps: dict[int, list[int]] = field(default_factory=lambda: defaultdict(list))        # E9/EB/Jcc target -> sites
    cell_calls: dict[int, list[int]] = field(default_factory=lambda: defaultdict(list))   # FF 15 cell rva -> sites
    dll_refs: dict[int, list[int]] = field(default_factory=lambda: defaultdict(list))     # referenced rva -> insn addrs
    eng_refs: dict[int, list[int]] = field(default_factory=lambda: defaultdict(list))     # engine VA -> insn addrs
    installs: dict[int, int] = field(default_factory=dict)                                # engine site VA -> fn rva
    install_kind: dict[int, str] = field(default_factory=dict)                            # site -> 'jump'/'call' (inlined)
    starts: list[int] = field(default_factory=list)
    case_labels: set[int] = field(default_factory=set)
    case_src: dict[int, list[int]] = field(default_factory=dict)                          # case label -> its switch jmps
    install_list: dict[int, list] = field(default_factory=dict)                           # site -> [(fn, kind)]
    entries: set[int] = field(default_factory=set)
    indirect_fns: set[int] = field(default_factory=set)
    _md_detail: object = None

    # ---- sections / bytes --------------------------------------------------------------------------------------
    def section_of(self, rva: int) -> str:
        for n, lo, hi in self.sections:
            if lo <= rva < hi:
                return n
        return "?"

    def in_text(self, rva: int) -> bool:
        return self.text_lo <= rva < self.text_hi

    def u32(self, rva: int) -> int:
        return struct.unpack_from("<I", self.img, rva)[0]

    def bytes_at(self, rva: int, n: int) -> bytes:
        return self.img[rva:rva + n]

    def cstr(self, rva: int, limit: int = 512) -> bytes:
        end = self.img.find(b"\0", rva, rva + limit)
        return self.img[rva:end if end >= 0 else rva + limit]

    # ---- instructions ------------------------------------------------------------------------------------------
    def insn_at(self, rva: int) -> Insn | None:
        """The swept instruction that STARTS at rva (None when the sweep has no boundary there)."""
        i = bisect.bisect_left(self.addrs, rva)
        return self.insns[i] if i < len(self.addrs) and self.addrs[i] == rva else None

    def insn_containing(self, rva: int) -> Insn | None:
        i = bisect.bisect_right(self.addrs, rva) - 1
        if i >= 0 and self.addrs[i] <= rva < self.addrs[i] + self.insns[i].size:
            return self.insns[i]
        return None

    def index_of(self, rva: int) -> int:
        i = bisect.bisect_left(self.addrs, rva)
        if i >= len(self.addrs) or self.addrs[i] != rva:
            raise KeyError(f"no instruction boundary at +0x{rva:X}")
        return i

    def walk(self, rva: int, n: int) -> list[Insn]:
        i = self.index_of(rva)
        return self.insns[i:i + n]

    def back(self, rva: int, n: int) -> list[Insn]:
        """The n instructions BEFORE rva (nearest first)."""
        i = self.index_of(rva)
        return list(reversed(self.insns[max(0, i - n):i]))

    def call_target(self, rva: int) -> int | None:
        if self.img[rva] == 0xE8:
            return (rva + 5 + struct.unpack_from("<i", self.img, rva + 1)[0]) & 0xFFFFFFFF
        return None

    def cell_of_call(self, rva: int) -> int | None:
        """`call dword ptr [abs]` (FF 15 abs32, relocated) -> the cell's RVA."""
        if self.img[rva:rva + 2] == b"\xff\x15" and rva + 2 in self.relocs:
            return self.u32(rva + 2) - self.base
        return None

    # ---- functions ---------------------------------------------------------------------------------------------
    def func_of(self, rva: int) -> tuple[int, int]:
        i = bisect.bisect_right(self.starts, rva) - 1
        if i < 0:
            raise KeyError(f"+0x{rva:X} lies before the first function start")
        lo = self.starts[i]
        hi = self.starts[i + 1] if i + 1 < len(self.starts) else self.text_hi
        return lo, hi

    def func_insns(self, start: int) -> list[Insn]:
        lo, hi = self.func_of(start)
        i, j = bisect.bisect_left(self.addrs, lo), bisect.bisect_left(self.addrs, hi)
        return self.insns[i:j]

    def callers(self, fn: int) -> list[int]:
        return sorted(self.calls.get(fn, []))

    def callees(self, fn: int) -> list[int]:
        """Direct E8 targets inside fn's body, in address order (repeats kept)."""
        return [self.call_target(x.addr) for x in self.func_insns(fn) if x.mnem == "call" and self.img[x.addr] == 0xE8]

    # ---- control flow --------------------------------------------------------------------------------------------
    def preds(self, rva: int) -> list[int] | None:
        """Predecessors of the instruction at rva, or None when it can be entered from somewhere unknown: any function
        start (E8 target, patch_setup install, address-taken, export), a switch case label, or any code address a
        relocation points at. Padding never falls through into such an entry (the walk stops there instead)."""
        if rva in self.entries:
            return None
        i = self.index_of(rva)
        out = list(self.jumps.get(rva, [])) + list(self.case_src.get(rva, []))
        if i > 0 and self.insns[i - 1].mnem not in _NO_FALLTHROUGH:
            out.append(self.addrs[i - 1])
        return out

    def regs_written(self, x: Insn) -> set[str]:
        """32-bit registers an instruction writes (partial writes count; a call clobbers eax/ecx/edx)."""
        if x.mnem == "call":
            return set(CALLER_SAVED)
        if x.mnem == "nop" or _PAD.match(f"{x.mnem} {x.ops}"):
            return set()                    # alignment padding: `lea esi, [esi]`, `mov edi, edi`, nop
        if self._md_detail is None:
            import capstone
            self._md_detail = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
            self._md_detail.detail = True
        d = next(self._md_detail.disasm(self.img[x.addr:x.addr + x.size], x.addr, 1))
        _, w = d.regs_access()
        return {_REG32[n] for n in (d.reg_name(r) for r in w) if n in _REG32}

    def _access(self, x: Insn) -> tuple[set[str], set[str]]:
        """(registers read, registers written) by name as capstone reports them (sub-registers kept as named)."""
        if self._md_detail is None:
            import capstone
            self._md_detail = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
            self._md_detail.detail = True
        d = next(self._md_detail.disasm(self.img[x.addr:x.addr + x.size], x.addr, 1))
        r, w = d.regs_access()
        return {d.reg_name(i) for i in r}, {d.reg_name(i) for i in w}

    def regs_rw(self, x: Insn) -> tuple[set[str], set[str]]:
        """32-bit registers read / written. A call is taken to read AND clobber eax, ecx, edx (thiscall / fastcall /
        regparm arguments: the conservative answer for a liveness question)."""
        if x.mnem == "call":
            return set(CALLER_SAVED), set(CALLER_SAVED)
        if x.mnem == "nop" or _PAD.match(f"{x.mnem} {x.ops}"):
            return set(), set()
        r, w = self._access(x)
        if x.mnem == "xor" and len(set(x.ops.split(", "))) == 1:     # xor r, r: a write only
            r = set()
        if x.mnem.startswith("cmov"):                                 # the old value survives a false condition
            r = set(r) | set(w)
        return {_REG32[n] for n in r if n in _REG32}, {_REG32[n] for n in w if n in _REG32}

    def full_write(self, x: Insn, reg32: str) -> bool:
        """True when x replaces all 32 bits of reg32 (a write of al or ax leaves the rest live)."""
        if x.mnem == "call":
            return reg32 in CALLER_SAVED
        if x.mnem.startswith("cmov"):
            return False                                              # a conditional move may leave it as it was
        return reg32 in self._access(x)[1]

    def reaching(self, rva: int, is_def, limit: int = 4000) -> tuple[set[int], str | None]:
        """Walk every control-flow path backwards from (before) the instruction at rva; on each path stop at the
        first instruction for which is_def(insn) is True. Returns (those instructions, why-not) -- why-not is set
        when some path reaches an unknown entry or the walk exceeds `limit` instructions."""
        found: set[int] = set()
        seen: set[int] = set()
        todo = [rva]
        n = 0
        if self.starts and self.func_of(rva)[0] in self.indirect_fns:
            return found, f"+0x{rva:X} lies in a function with an unresolved indirect jump (unknown predecessors)"
        while todo:
            a = todo.pop()
            ps = self.preds(a)
            if ps is None:
                return found, f"+0x{a:X} is entered from an unknown place (entry / case label / address taken)"
            for p in ps:
                if p in seen:
                    continue
                seen.add(p)
                n += 1
                if n > limit:
                    return found, "path search too long"
                x = self.insn_at(p)
                if x is None:
                    return found, f"no instruction at +0x{p:X}"
                if is_def(x):
                    found.add(p)
                else:
                    todo.append(p)
        return found, None

    def reaching_def(self, rva: int, reg: str) -> tuple[set[int], str | None]:
        return self.reaching(rva, lambda x: reg in self.regs_written(x))

    def reg_kept(self, frm: int, to: int, reg: str) -> str | None:
        """None when every path into `to` comes through `frm` and nothing on it writes `reg`; else why not."""
        defs, why = self.reaching(to, lambda x: x.addr == frm or reg in self.regs_written(x))
        if why:
            return why
        bad = sorted(d for d in defs if d != frm)
        if bad:
            return f"{reg} is written at " + ", ".join(f"+0x{b:X}" for b in bad) + f" on a path into +0x{to:X}"
        if frm not in defs:
            return f"no path from +0x{frm:X} reaches +0x{to:X}"
        return None

    # ---- data cells --------------------------------------------------------------------------------------------
    def cells_holding(self, value: int, sections: tuple[str, ...] = (".data",)) -> list[int]:
        """Aligned dwords in the given sections whose on-disk value is `value` (an engine VA: never relocated)."""
        pat = struct.pack("<I", value)
        out = []
        for n, lo, hi in self.sections:
            if n not in sections:
                continue
            k = self.img.find(pat, lo, hi)
            while k >= 0:
                if k % 4 == 0:
                    out.append(k)
                k = self.img.find(pat, k + 1, hi)
        return out

    def strings_equal(self, s: bytes, sections: tuple[str, ...] = (".rdata", ".data")) -> list[int]:
        """Every NUL-terminated string exactly equal to s (it may be a tail of a longer string: not counted)."""
        out = []
        for n, lo, hi in self.sections:
            if n not in sections:
                continue
            k = self.img.find(s + b"\0", lo, hi)
            while k >= 0:
                if k == lo or self.img[k - 1] == 0:
                    out.append(k)
                k = self.img.find(s + b"\0", k + 1, hi)
        return out


def _engine_imms(ops: str) -> list[int]:
    return [v for v in (int(h, 16) for h in _HEX.findall(ops)) if ENGINE_LO <= v < ENGINE_HI]


def _sweep(im: Image) -> None:
    import capstone
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    code = im.img[im.text_lo:im.text_hi]
    pos = 0
    addrs, insns = im.addrs, im.insns
    while pos < len(code):
        last = pos
        for a, sz, mn, op in md.disasm_lite(code[pos:], im.text_lo + pos):
            addrs.append(a)
            insns.append(Insn(a, sz, mn, op))
            last = a - im.text_lo + sz
        pos = last + 1 if last == pos else last     # stuck on an undecodable byte: step over it


def _index(im: Image) -> None:
    _sweep(im)
    img, base = im.img, im.base
    relocs_sorted = sorted(r for r in im.relocs if im.in_text(r))
    for x in im.insns:
        b0 = img[x.addr]
        if b0 == 0xE8 and x.size == 5:
            im.calls[im.call_target(x.addr)].append(x.addr)
        elif x.mnem == "jmp" or x.mnem.startswith("j"):
            if x.ops.startswith("0x"):
                im.jumps[int(x.ops, 16)].append(x.addr)
        if b0 == 0xFF and img[x.addr + 1] == 0x15 and x.addr + 2 in im.relocs:
            im.cell_calls[im.u32(x.addr + 2) - base].append(x.addr)
        if "0x" in x.ops:
            for v in _engine_imms(x.ops):
                im.eng_refs[v].append(x.addr)
    # relocated dwords in .text -> the instruction holding them
    for r in relocs_sorted:
        x = im.insn_containing(r)
        if x is not None:
            im.dll_refs[im.u32(r) - base].append(x.addr)
    # patch_setup's installs, form 1: a helper call (write_call / write_jump / write_offset) whose two argument stores
    # `mov dword [esp], <engine site>` and `mov dword [esp+4], <relocated fn>` sit in the straight-line run right before
    # it (no branch, no call, no jump target in between). The helper's own body says what it writes (E8 / E9 / other).
    pairs: dict[int, list[tuple[int, str]]] = defaultdict(list)
    kinds: dict[int, str] = {}
    for i, x in enumerate(im.insns):
        if img[x.addr] != 0xE8 or x.size != 5:
            continue
        site = fn = None
        for y in reversed(im.insns[max(0, i - 8):i]):
            if y.mnem in ("call", "ret") or y.mnem.startswith("j"):
                break
            if y.mnem == "mov":
                m0 = _ARG0_IMM.fullmatch(y.ops)
                m1 = _ARG1_IMM.fullmatch(y.ops)
                if m0 and site is None:
                    site = int(m0.group(1), 16)
                if m1 and fn is None and (y.addr + y.size - 4) in im.relocs:
                    fn = int(m1.group(1), 16) - base
            if y.addr in im.jumps:
                break
        if site is None or fn is None or not (0x400000 <= site < 0x6B0000) or not im.in_text(fn):
            continue
        h = im.call_target(x.addr)
        if h not in kinds:
            kinds[h] = _helper_kind(im, h)
        pairs[site].append((fn, kinds[h]))
    # form 2: write_jump / write_call inlined: `mov byte [site], 0xE9|0xE8 ; mov dword [site+1], rel32` (relocated)
    for i, x in enumerate(im.insns[:-1]):
        if x.mnem == "mov" and x.ops.startswith("byte ptr [0x") and x.ops.endswith(("], 0xe9", "], 0xe8")):
            site = int(x.ops[len("byte ptr ["):x.ops.index("]")], 16)
            y = im.insns[i + 1]
            if 0x400000 <= site < 0x6B0000 and y.ops.startswith(f"dword ptr [0x{site + 1:x}], 0x"):
                rel = int(y.ops.rsplit(", ", 1)[1], 16)
                fn = ((site + 5 + rel) & 0xFFFFFFFF) - base
                if im.in_text(fn):
                    pairs[site].append((fn, "jump" if x.ops.endswith("0xe9") else "call"))
    for site, lst in pairs.items():
        im.install_list[site] = lst
        fns = {f for f, _ in lst}
        if len(fns) == 1:                     # one function, however many times it is written there
            im.installs[site] = lst[0][0]
            ks = {k for _, k in lst}
            im.install_kind[site] = ks.pop() if len(ks) == 1 else "mixed"
    # switch jump tables: `jmp dword ptr [reg*4 + table]` -> the table's relocated entries are CASE LABELS (code
    # reached from an unknown predecessor), never function starts
    for x in im.insns:
        m = _JTAB.match(x.ops) if x.mnem == "jmp" else None
        if m:
            t = int(m.group(1), 16) - base
            while t in im.relocs and im.in_text(im.u32(t) - base):
                im.case_labels.add(im.u32(t) - base)
                im.case_src.setdefault(im.u32(t) - base, []).append(x.addr)
                t += 4
    starts = set(im.calls) | {f for lst in pairs.values() for f, _ in lst} | set(im.exports.values())
    for r in im.relocs:                     # address-taken code: function pointers in data / code
        v = im.u32(r) - base
        if im.in_text(v) and not im.in_text(r) and v not in im.case_labels:
            starts.add(v)
    im.starts = sorted(s for s in starts if im.in_text(s))
    # every place control can arrive from outside the visible control flow
    # (a case label is NOT an unknown entry: its predecessor is the switch's own jmp, recorded in case_src)
    im.entries = set(im.starts) | {v for v in im.dll_refs if im.in_text(v)} | set(im.exports.values())
    # functions with an indirect jump that is not a recognised switch table: their predecessors are unknown
    for x in im.insns:
        if x.mnem == "jmp" and not x.ops.startswith("0x") and not _JTAB.match(x.ops):
            im.indirect_fns.add(im.func_of(x.addr)[0])


def _helper_kind(im: Image, h: int) -> str:
    """What a patch helper writes at its site: 'call' (E8), 'jump' (E9), or 'other' (write_offset, bytes ...).
    patch.cpp's write_call only re-points a call already there (`cmp byte [site], 0xE8`, then the rel32), so a
    compare with the opcode counts as well as a store of it."""
    if not im.in_text(h) or im.insn_at(h) is None:
        return "other"
    for x in im.walk(h, 120):
        if x.mnem in ("mov", "cmp") and x.ops.startswith("byte ptr [") and x.ops.endswith("], 0xe8"):
            return "call"
        if x.mnem in ("mov", "cmp") and x.ops.startswith("byte ptr [") and x.ops.endswith("], 0xe9"):
            return "jump"
        if x.mnem == "ret":
            break
    return "other"



def load(path: Path | str) -> Image:
    path = Path(path)
    return load_bytes(path.read_bytes(), path)


def load_bytes(raw: bytes, path: Path | str = "<memory>") -> Image:
    """Index a DLL already in memory (the tests mutate copies of the official builds this way, no file written)."""
    import pefile
    path = Path(path)
    p = pefile.PE(data=raw)
    img = bytes(p.get_memory_mapped_image())
    text = next(s for s in p.sections if s.Name.rstrip(b"\0") == b".text")
    relocs: set[int] = set()
    for blk in getattr(p, "DIRECTORY_ENTRY_BASERELOC", []):
        for e in blk.entries:
            if e.type == 3:     # IMAGE_REL_BASED_HIGHLOW
                relocs.add(e.rva)
    exports = {}
    if hasattr(p, "DIRECTORY_ENTRY_EXPORT"):
        for s in p.DIRECTORY_ENTRY_EXPORT.symbols:
            if s.name:
                exports[s.name.decode()] = s.address
    secs = [(s.Name.rstrip(b"\0").decode(), s.VirtualAddress, s.VirtualAddress + max(s.Misc_VirtualSize, s.SizeOfRawData))
            for s in p.sections]
    im = Image(path, hashlib.md5(raw).hexdigest(), img, p.OPTIONAL_HEADER.ImageBase, p.OPTIONAL_HEADER.SizeOfImage,
               p.FILE_HEADER.TimeDateStamp, secs, text.VirtualAddress, text.VirtualAddress + text.Misc_VirtualSize,
               relocs, exports)
    _index(im)
    return im
