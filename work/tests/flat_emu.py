"""The baked image, flat in Unicorn, for running ONE cave thunk (or one entry chain) at its real address.

No boot, no imports, no heap: the image's sections are mapped as the loader maps them and a test starts execution at
a thunk's VA with a hand-made stack. That is the right size for a parity test of shipped bytes against scaling_laws:
the bytes are the ones in the baked exe (not a re-assembly), every chained thunk is the real one, and a run costs
microseconds. Anything that needs the engine to have initialised (fonts, canvases) belongs in image_emu.py.

    f = Flat(baked_exe)
    stop = f.run(0x607210, stops=(0x607217,), ecx=obj, stack=(RET, label, id, x, y, w, h, parent, 0))

`stops` are addresses execution halts AT (before the instruction); a dict maps a stop to a Python handler that may
emulate the callee and return the eip to resume at.

EFLAGS at entry are DEFINED: every run starts with `Flat.eflags` (ZF, SF, CF, OF clear -- ZF_CLEAR) unless the call
passes `eflags=`. Without that a run inherited the flags the previous run left, and a wrapper whose compare is gone
read them: a `je` after a NOPed `cmp` took whatever the last test case decided (test_thinker_picker_mutants.py runs
each compare's mutant with ZF_CLEAR and with ZF_SET, which between them flip every je / jne / jle / ja).
"""
import struct

import pefile
from unicorn import UC_ARCH_X86, UC_HOOK_CODE, UC_MODE_32, UC_PROT_ALL, Uc
from unicorn.x86_const import (
    UC_X86_REG_EAX, UC_X86_REG_EBP, UC_X86_REG_EBX, UC_X86_REG_ECX, UC_X86_REG_EDI, UC_X86_REG_EDX,
    UC_X86_REG_EFLAGS, UC_X86_REG_EIP, UC_X86_REG_ESI, UC_X86_REG_ESP,
)

STACK, STACK_SZ = 0x10000000, 0x20000
SCRATCH, SCRATCH_SZ = 0x20000000, 0x20000     # fake objects a test hands to a thunk
SENT = SCRATCH + 0x1F000                      # the outermost return address (a RET sits there: a block must decode)
ZF_CLEAR, ZF_SET = 0x202, 0x246              # IF + the reserved bit; ZF_SET adds ZF and PF (SF, CF, OF clear in both)
REGS = dict(eax=UC_X86_REG_EAX, ebx=UC_X86_REG_EBX, ecx=UC_X86_REG_ECX, edx=UC_X86_REG_EDX, esi=UC_X86_REG_ESI,
            edi=UC_X86_REG_EDI, ebp=UC_X86_REG_EBP, esp=UC_X86_REG_ESP, eip=UC_X86_REG_EIP, eflags=UC_X86_REG_EFLAGS)


class Flat:
    eflags = ZF_CLEAR                             # the flags every run starts with (see the module text)

    def __init__(self, exe):
        pe = pefile.PE(str(exe))
        self.ib = pe.OPTIONAL_HEADER.ImageBase
        img = pe.get_memory_mapped_image()
        size = (max(len(img), pe.OPTIONAL_HEADER.SizeOfImage) + 0xFFF) & ~0xFFF
        self.image_end = self.ib + size
        self.code = [(self.ib + s.VirtualAddress, s.get_data()) for s in pe.sections]
        mu = self.mu = Uc(UC_ARCH_X86, UC_MODE_32)
        mu.mem_map(0, 0x1000)                      # fs:[0] with a zero fs base (GraphicWin_init's displaced prologue)
        mu.mem_map(self.ib, size, UC_PROT_ALL)
        mu.mem_write(self.ib, img)
        mu.mem_map(STACK, STACK_SZ)
        mu.mem_map(SCRATCH, SCRATCH_SZ)
        mu.mem_write(SENT, b"\xC3")
        self.sp0 = STACK + STACK_SZ - 0x1000

    def r32(self, a):
        return struct.unpack("<I", bytes(self.mu.mem_read(a, 4)))[0]

    def s32(self, a):
        return struct.unpack("<i", bytes(self.mu.mem_read(a, 4)))[0]

    def w32(self, a, v):
        self.mu.mem_write(a, struct.pack("<I", v & 0xFFFFFFFF))

    def reg(self, name):
        return self.mu.reg_read(REGS[name])

    def set(self, **regs):
        for k, v in regs.items():
            self.mu.reg_write(REGS[k], v & 0xFFFFFFFF)

    def ret(self, popbytes=0, eax=None):
        """Emulate a callee's return from inside a stop handler: the eip to resume at."""
        esp = self.reg("esp")
        to = self.r32(esp)
        self.set(esp=esp + 4 + popbytes)
        if eax is not None:
            self.set(eax=eax)
        return to

    def run(self, entry, stops, stack=(), limit=200_000, **regs):
        """Run from `entry` with `stack` (first item = the return address) until a stop with no handler (or whose
        handler returns None). Returns the address it stopped at. EFLAGS start as `self.eflags` unless `eflags=` is
        given: never what the previous run left."""
        mu = self.mu
        for i, v in enumerate(stack):
            self.w32(self.sp0 + 4 * i, v)
        regs.setdefault("eflags", self.eflags)
        self.set(esp=self.sp0, **regs)
        handlers = stops if isinstance(stops, dict) else {s: None for s in stops}
        hooks = [mu.hook_add(UC_HOOK_CODE, lambda uc, a, s, u: uc.emu_stop(), begin=va, end=va) for va in handlers]
        try:
            eip = entry
            for _ in range(256):
                mu.emu_start(eip, 0xFFFFFFF0, count=limit)
                at = self.reg("eip")
                assert at in handlers, f"ran {limit} instructions from {eip:#x} without reaching a stop (eip {at:#x})"
                fn = handlers[at]
                eip = fn(self) if fn else None
                if eip is None:
                    return at
                if eip in handlers:               # a handler returned straight to a final stop
                    assert handlers[eip] is None, "a handler resumes at a handled stop"
                    self.set(eip=eip)
                    return eip
            raise AssertionError("stop-handler loop")
        finally:
            for h in hooks:
                mu.hook_del(h)

    def calls_to(self, target):
        """Every `E8 rel32` in the image whose target is `target`: the call sites' VAs."""
        out = []
        for base, data in self.code:
            i = data.find(b"\xE8")
            while 0 <= i <= len(data) - 5:
                if (base + i + 5 + struct.unpack_from("<i", data, i + 1)[0]) & 0xFFFFFFFF == target:
                    out.append(base + i)
                i = data.find(b"\xE8", i + 1)
        return out
