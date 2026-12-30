"""Thinker's OWN faction-picker build, run from the pinned thinker.dll's bytes against a terranx image (image_emu.py).

Thinker Mod 5.6.2 replaces the engine's FactionPickWin_build / on_command with pickwin.cpp's PickWin_init /
PickWin_on_button_clicked. Those call the ENGINE's window functions through Thinker's pointer table, so what the
picker looks like under Thinker is decided by what those calls meet in OUR image. This module maps the real DLL at its
preferred base next to the image and runs the real PickWin_init: nothing about Thinker's build is modelled.

What is NOT the real thing (state it wherever a result is quoted):
  * thinker.dll's DllMain / static constructors do not run. PickWin_init needs one object they initialise, config.cpp's
    `static TextBuffer Text` (its two const pointers into itself); that is set by hand. Everything else it reads is
    zero-initialised .bss (conf.smac_only = 0) or engine state.
  * Thinker's run-time patches to the exe are not applied (its write_jump over 0x4887A0 / 0x489BA0 included): the
    image is the on-disk bake. The entry points are called directly, the way config_game calls them.
  * The DLL's imports are served by Python (msvcrt string / FILE functions, user32 rect functions); a call to any
    other import stops the run with its name.
  * Menu_run's modal loop (the dropdown) is never run: the picker tests boot the image with Menu_run's BODY replaced
    by `return -1` (past its entry site) and read the state it would run in; test_scaling_thinker_picker.py drives
    the wrapper in isolation.
  * the PAINT GATE (`paint_gate=True`, the shared image): a harness jump on FactionPickWin_redraw that returns at
    once until `repaint()` opens it. A build calls the redraw exactly once, and that paint is ~3/4 of a build's
    cost under Unicorn; the geometry tests do not look at pixels. test_thinker_picker_paint.py opens the gate for
    a whole build and shows the build is the same build (same arguments, same pixels).

ONE BOOT, MANY TESTS (`shared()` / `Snapshot`). A boot costs ~3 s and a test needs a few builds, so the picker tests
share one booted image per process. A shared image must not carry one test's state into the next, so every test
starts with `Snapshot.restore()`: ALL mapped memory (the image -- code and data -- the stack, the used heap, the
stub page, thinker.dll), the CPU context and the Python-side tables of the emulator (handles, DIBs, open files, the
heap pointer, the recorders) go back to what they were right after the boot, and the heap a test used is zeroed.
So do three states no attribute of the emulator shows:
  * tables only a CLOSURE holds (map_thinker's FILE table `files`: Thinker's build leaves one FILE open) -- found by
    walking the closure cells of every function the emulator and the picker hold, restored in place;
  * Unicorn HOOKS added after the snapshot (`e.observe`, `guard`, a bare `uc.hook_add`) -- removed, by handle;
  * CODE written after the snapshot. Unicorn keeps the blocks it translated: a write over code that has already run
    is not executed until the cache of that range is dropped, and once it is, putting the bytes back does not undo
    it either (both measured). `TPicker.patch` writes and drops; a restore drops the cache of every page it puts
    back and of every range `patch` wrote. Write code into a booted image through `patch` only.
What survives a restore is only what cannot change a result: the translated blocks of code that was not written
and the process's host GDI fonts. test_scaling_thinker_picker_e2e.py proves the restore (a build after a restore is
bit-identical to the first build after the boot, whatever ran in between -- a late hook, a code patch and an open
FILE included). `revert=` patches and `setup` observers belong to the BOOT: they are part of what a restore
returns to.

Users: test_scaling_thinker_picker_e2e.py (geometry at every g; in the pre-commit sweep),
test_thinker_picker_paint.py (paints at five g), test_thinker_picker_mutants.py (the geometry test on the image with
one wrapper job written out, per job) and test_thinker_target_bake.py (the geometry test on the PRACX + Thinker
bake) -- the last three in the full suite only. The helpers they share are at the end.

The offsets below are the official 5.6.2 release's (md5 pinned): a re-pin must re-derive them, and fails here first.
"""
import gc
import hashlib
import os
import struct
import types

import numpy as np
import pefile
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_PROT_ALL
from unicorn.x86_const import UC_X86_REG_ECX, UC_X86_REG_EIP, UC_X86_REG_ESP

import faction_picker_emu as F
import image_emu as IE

#: per thinker.dll md5: RVAs of PickWin_init, PickWin_on_button_clicked, and config.cpp Text's SrcPtr / DstPtr cells
#: with the buffers they must point at (found by disassembly: text_get's `fgets(Text.SrcPtr, 511, Text.File)`).
PINS = {
    "6c3ef39050ab26c22a3d3db8943cdd77": dict(init=0xA8BC0, click=0xA9BE0, src_ptr=0x168998, dst_ptr=0x16899C,
                                             src_buf=0x168190, dst_buf=0x168590),
}
FPW, LB, DLG, LIST_WIN = F.FPW, F.LB, F.DLG, F.LIST_WIN
REDRAW = 0x489660                 # FactionPickWin_redraw
SEL_MODE = FPW + 0x12640          # 0x104 PLAY SELECTED / 0x105 PLAY RANDOM (the connector the redraw draws)
G_TPW, G_BUILD, G_ACTIVE = 0xA0C000 + 0x45C00, 0xA0D000, 0xA0D2D0
#: the five entry wrappers of patches.yaml's group thinker_picker_build, by symbol (pcave2 = 0xA0C000): TPicker.ran
#: counts how often execution reaches each (test_scaling_harness_addresses_are_the_assemblers holds the addresses)
WRAPPERS = {"t_tpw_gwinit": 0xA0C000 + 0x45C10, "t_tpw_button": 0xA0C000 + 0x45CC0, "t_tpw_dlginit": 0xA0C000 + 0x45DA0,
            "t_tpw_attach": 0xA0C000 + 0x45E20, "t_tpw_menu": 0xA0C000 + 0x45E90}
# the wrapped engine functions, observed where their own body resumes (after every entry link has run)
GW_BODY, BTN_BODY, DLG_BODY, ATT_BODY = 0x5D4EF6, 0x607217, 0x609477, 0x60A676
BUFFER_RESIZE = 0x5D79C0


def _cstr(e, a, n=4096):
    return bytes(e.uc.mem_read(a, n)).partition(b"\0")[0]     # not rstr: its split() walks every NUL of the page


def map_thinker(e, dll):
    """Map thinker.dll into emulator `e` (preferred base, imports -> Python). Returns (base, pin)."""
    raw = open(dll, "rb").read()
    pin = PINS.get(hashlib.md5(raw).hexdigest())
    assert pin, f"{dll}: not a thinker.dll this harness has offsets for -- re-derive PINS for the new pin"
    uc = e.uc
    pe = pefile.PE(data=raw)
    base = pe.OPTIONAL_HEADER.ImageBase
    size = (pe.OPTIONAL_HEADER.SizeOfImage + 0xFFF) & ~0xFFF
    uc.mem_map(base, size, UC_PROT_ALL)
    uc.mem_write(base, pe.get_memory_mapped_image()[:size])
    slot, i = IE.STUB + 0x4000, 0
    for imp in pe.DIRECTORY_ENTRY_IMPORT:
        for f in imp.imports:
            name = f.name.decode() if f.name else f"ord{f.ordinal}"
            e.imp[slot + 4 * i] = "tk_" + name
            uc.mem_write(f.address, struct.pack("<I", slot + 4 * i))
            i += 1
    assert slot + 4 * i < IE.STUB + IE.PROC_STUB
    files = {}                         # FILE* -> [data, pos]: held by the closures below ONLY (Snapshot walks them)
    e.tk_opened = []

    def arg_s(k):
        return e.s32(uc.reg_read(UC_X86_REG_ESP) + 4 + 4 * k)

    def cmp(a, b):
        return ((a > b) - (a < b)) & 0xFFFFFFFF

    def strchr():
        s, c = _cstr(e, e.arg(0)), e.arg(1) & 0xFF
        j = s.find(bytes([c])) if c else len(s)
        return 0 if j < 0 else e.arg(0) + j

    def strrchr():
        s, c = _cstr(e, e.arg(0)), e.arg(1) & 0xFF
        j = s.rfind(bytes([c])) if c else len(s)
        return 0 if j < 0 else e.arg(0) + j

    def strncpy():
        d, s, n = e.arg(0), _cstr(e, e.arg(1)), e.arg(2)
        if n:
            uc.mem_write(d, (s[:n] + bytes(n))[:n])
        return d

    def memcpy():
        d, s, n = e.arg(0), e.arg(1), e.arg(2)
        if n:
            uc.mem_write(d, bytes(uc.mem_read(s, n)))
        return d

    def memset():
        d, c, n = e.arg(0), e.arg(1) & 0xFF, e.arg(2)
        if n:
            uc.mem_write(d, bytes([c]) * n)
        return d

    def _format(buf, n, fmt, ap):
        out, i, k = b"", 0, 0
        while i < len(fmt):
            if fmt[i:i + 1] == b"%":
                c = fmt[i + 1:i + 2]
                if c == b"s":
                    out += _cstr(e, e.r32(ap + 4 * k))
                elif c == b"d":
                    out += str(e.s32(ap + 4 * k)).encode()
                else:
                    assert c == b"%", f"printf format {fmt!r} is not served"
                    out += b"%"
                    k -= 1
                k += 1
                i += 2
            else:
                out += fmt[i:i + 1]
                i += 1
        if n:
            uc.mem_write(buf, out[:n - 1] + b"\0")
        return len(out)

    def fopen():
        name, mode = _cstr(e, e.arg(0)).decode("latin-1"), _cstr(e, e.arg(1)).decode("latin-1")
        path = name if os.path.isabs(name) else os.path.join(IE.GAME, name)
        e.tk_opened.append((name, mode))
        if "w" in mode or "a" in mode or "+" in mode or not os.path.isfile(path):
            return 0
        data = open(path, "rb").read()
        if "b" not in mode:
            data = data.replace(b"\r\n", b"\n")
        fp = e.alloc(0x40)
        files[fp] = [data, 0]
        return fp

    def fgets():
        buf, n, fp = e.arg(0), e.arg(1), e.arg(2)
        data, pos = files[fp]
        if pos >= len(data):
            return 0
        j = data.find(b"\n", pos)
        j = min(len(data) if j < 0 else j + 1, pos + n - 1)
        uc.mem_write(buf, data[pos:j] + b"\0")
        files[fp][1] = j
        return buf

    def rewind():
        files[e.arg(0)][1] = 0
        return 0

    errno_cell = e.alloc(16)
    cdecl = dict(
        strchr=strchr, strrchr=strrchr, strncpy=strncpy, memcpy=memcpy, memmove=memcpy, memset=memset,
        strlen=lambda: len(_cstr(e, e.arg(0))),
        strcmp=lambda: cmp(_cstr(e, e.arg(0)), _cstr(e, e.arg(1))),
        _stricmp=lambda: cmp(_cstr(e, e.arg(0)).lower(), _cstr(e, e.arg(1)).lower()),
        strncmp=lambda: cmp(_cstr(e, e.arg(0))[:e.arg(2)], _cstr(e, e.arg(1))[:e.arg(2)]),
        _strnicmp=lambda: cmp(_cstr(e, e.arg(0))[:e.arg(2)].lower(), _cstr(e, e.arg(1))[:e.arg(2)].lower()),
        isspace=lambda: int(e.arg(0) in (9, 10, 11, 12, 13, 32)),
        toupper=lambda: e.arg(0) - 32 if 97 <= e.arg(0) <= 122 else e.arg(0),
        tolower=lambda: e.arg(0) + 32 if 65 <= e.arg(0) <= 90 else e.arg(0),
        snprintf=lambda: _format(e.arg(0), e.arg(1), _cstr(e, e.arg(2)), uc.reg_read(UC_X86_REG_ESP) + 16),
        vsnprintf=lambda: _format(e.arg(0), e.arg(1), _cstr(e, e.arg(2)), e.arg(3)),
        fopen=fopen, fgets=fgets, rewind=rewind,
        fclose=lambda: files.pop(e.arg(0), None) and 0,
        feof=lambda: int(files[e.arg(0)][1] >= len(files[e.arg(0)][0])),
        _errno=lambda: errno_cell,
    )
    cdecl["_snprintf"], cdecl["_vsnprintf"] = cdecl["snprintf"], cdecl["vsnprintf"]

    def rect(a):
        return list(struct.unpack("<4i", bytes(uc.mem_read(a, 16))))

    def set_rect():
        uc.mem_write(e.arg(0), struct.pack("<4i", arg_s(1), arg_s(2), arg_s(3), arg_s(4)))
        return 1

    def inflate_rect():
        r, dx, dy = rect(e.arg(0)), arg_s(1), arg_s(2)
        uc.mem_write(e.arg(0), struct.pack("<4i", r[0] - dx, r[1] - dy, r[2] + dx, r[3] + dy))
        return 1

    def offset_rect():
        r, dx, dy = rect(e.arg(0)), arg_s(1), arg_s(2)
        uc.mem_write(e.arg(0), struct.pack("<4i", r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy))
        return 1

    def char_upper():
        uc.mem_write(e.arg(0), _cstr(e, e.arg(0)).upper())
        return e.arg(0)

    stdcall = dict(SetRect=(set_rect, 5), InflateRect=(inflate_rect, 3), OffsetRect=(offset_rect, 3),
                   CharUpperA=(char_upper, 1))
    for name, fn in cdecl.items():
        IE.NARGS["tk_" + name] = 0
        setattr(e, "api_tk_" + name, fn)
    for name, (fn, n) in stdcall.items():
        IE.NARGS["tk_" + name] = n
        setattr(e, "api_tk_" + name, fn)
    e.w32(base + pin["src_ptr"], base + pin["src_buf"])
    e.w32(base + pin["dst_ptr"], base + pin["dst_buf"])
    return base, pin


class TPicker(F.Picker):
    """One boot of `exe` with the picker buildable BOTH ways: `build_engine(g)` (the engine's FactionPickWin_build,
    config_game's population) and `build_thinker(g)` (Thinker's PickWin_init, the same population). Every build
    records what the wrapped engine functions finally received (`self.sig()`)."""

    def __init__(self, exe, dll=None, w=3840, h=2160, revert=(), paint_gate=False):
        super().__init__(exe, w, h)
        e = self.e
        for va, blob in revert:                 # code patches go in before the first run (Unicorn caches blocks)
            e.uc.mem_write(va, blob)
        self.gate_cell = self._paint_gate() if paint_gate else None
        self.cb = IE.STUB + 0x10                # a bare RET: the cdecl(int) selection callback (thumb_routine's place)
        self.tk = self.pin = None
        if dll is not None:
            self.tk, self.pin = map_thinker(e, dll)
        self.rec, self.resizes, self.guards, self.oob = [], [], [], []
        self.code_writes = []                   # (va, size) of every `patch` since the boot / the last restore

        def at(name, off, n):
            def cb(e):
                esp = e.reg(UC_X86_REG_ESP) + off
                self.rec.append((name, e.reg(UC_X86_REG_ECX), e.r32(esp), [e.s32(esp + 4 + 4 * i) for i in range(n)]))
            return cb
        e.observe(GW_BODY, at("gw", 0, 7))
        e.observe(BTN_BODY, at("btn", 12, 7))

        def dlg(e):                             # the rect argument's VALUES, now: the scratch rect is reused later
            esp = e.reg(UC_X86_REG_ESP) + 4
            rp = e.r32(esp + 4)
            self.rec.append(("dlg", e.reg(UC_X86_REG_ECX), e.r32(esp), [rp] + [e.s32(rp + 4 * i) for i in range(4)]))
        e.observe(DLG_BODY, dlg)
        e.observe(ATT_BODY, at("att", 8, 4))
        e.observe(BUFFER_RESIZE, lambda e: self.resizes.append(
            (e.r32(e.reg(UC_X86_REG_ESP)), e.s32(e.reg(UC_X86_REG_ESP) + 4), e.s32(e.reg(UC_X86_REG_ESP) + 8))))
        self.hits = dict.fromkeys(WRAPPERS, 0)

        def reached(name):
            def cb(e):
                self.hits[name] += 1
            return cb
        for name, va in WRAPPERS.items():       # (never reached in an image without the wrappers)
            e.observe(va, reached(name))

    def patch(self, va, blob):
        """Write code into the image AFTER it has run, so that it is what runs next: the write, and the translated
        blocks of the range dropped (without that Unicorn goes on running the old bytes -- measured). The only way
        to write code into a shared image: `Snapshot.restore` drops the same ranges again."""
        blob = bytes(blob)
        self.e.uc.mem_write(va, blob)
        self.e.uc.ctl_remove_cache(va, va + len(blob))
        self.code_writes.append((va, len(blob)))

    def ran(self, wrapper):
        """How often execution reached the entry wrapper `wrapper` (a patches.yaml symbol, WRAPPERS) since the last
        build / click began. test_faction_active_exit.py ties a site that is dead under Thinker to the test that
        asks this about the wrapper doing its work on Thinker's path."""
        return self.hits[wrapper]

    def _begin(self):
        for name in self.hits:
            self.hits[name] = 0

    def _paint_gate(self):
        """A HARNESS switch on FactionPickWin_redraw: while its cell is 0 the picker's paint returns at once, so a
        build does not pay for its own first paint (90 % of a build under Unicorn is that one redraw's pixel loops)
        and `repaint()` -- which opens the gate -- is the window's FIRST paint, on guarded canvases. Set the cell to
        1 and the image is the unmodified one: the redraw's own bytes run from its second instruction on. Nothing a
        build passes to GraphicWin_init / BaseButton_init / Dialog_init_3 / ListBox_attach depends on it
        (test_thinker_picker_paint.py builds with the gate open and compares). Returns the cell's address."""
        e = self.e
        head = bytes.fromhex("55 8B EC 83 EC 24")           # push ebp; mov ebp,esp; sub esp,0x24
        assert bytes(e.uc.mem_read(REDRAW, 6)) == head, "FactionPickWin_redraw's prologue moved"
        gate = e.alloc(0x50)
        cell = gate + 0x40
        code = (b"\x83\x3D" + struct.pack("<I", cell) + b"\x00"      # cmp dword [cell], 0
                + b"\x75\x01\xC3"                                    # jne +1; ret   (fastcall(this): no stack args)
                + head + b"\x68" + struct.pack("<I", REDRAW + 6) + b"\xC3")
        e.uc.mem_write(gate, code)
        e.uc.mem_write(REDRAW, b"\xE9" + struct.pack("<i", gate - (REDRAW + 5)) + b"\x90")
        return cell

    # ---------------------------------------------------------------- builds
    def force_g(self, g):
        import scaling_laws as SL
        if self.patched:
            self.e.w32(F.G_VA, g)
            self.e.w32(F.G_STRIPE_PERIOD, SL.stripe_period(g))

    def _populate(self, selected):
        e = self.e
        for i, n in enumerate(F.NAMES, 1):
            e.call(F.LISTBOX_ITEM, ecx=LB, args=(e.cstr(n), i), count=50_000_000)
        e.call(F.LISTBOX_ATTACH, ecx=DLG, args=(FPW, e.r32(DLG + 0x24), e.r32(DLG + 0x28), 0x80020), count=200_000_000)
        e.call(F.LISTBOX_SELECT, ecx=LB, args=(selected,), count=50_000_000)

    def build_engine(self, g, selected=3):
        e = self.e
        self.rec, self.resizes, self.drops = [], [], []
        self._begin()
        self.force_g(g)
        e.call(F.BUILD, ecx=FPW, args=(self.cb, 0, e.r32(F.PARENT)), count=400_000_000)
        self._populate(selected)
        return self.sig()

    def build_thinker(self, g, selected=3):
        e = self.e
        self.rec, self.resizes = [], []
        self._begin()
        self.force_g(g)
        e.call(self.tk + self.pin["init"], ecx=FPW, args=(self.cb, 0, e.r32(F.PARENT)), count=900_000_000)
        self._populate(selected)
        return self.sig()

    def click(self, button_id):
        """Thinker's PickWin_on_button_clicked (0x100..0x102 rebuild the name list)."""
        self.rec = []
        self._begin()
        self.e.call(self.tk + self.pin["click"], ecx=FPW, args=(button_id,), count=900_000_000)
        return self.sig()

    def sig(self):
        """What this build made, as the engine's own functions received it (device px)."""
        e, s = self.e, dict(buttons={}, button_objs={}, children={}, gw_callers=[])
        for name, ecx, ret, a in self.rec:
            if name == "gw" and ecx == FPW:
                s["window"] = tuple(a[:4])
                s["gw_callers"].append(ret)
            elif name == "gw" and ecx == LIST_WIN:
                s["list_window"] = tuple(a[:4])
            elif name == "gw" and a[6] == FPW:
                s["children"][ecx] = tuple(a[:4])
            elif name == "btn":
                s["buttons"][a[1]] = tuple(a[2:6]) + (a[6],)
                s["button_objs"][ecx] = a[1]
            elif name == "dlg" and ecx == DLG:
                s["list_rect"], s["list_rect_arg"] = tuple(a[1:5]), a[0]
            elif name == "att" and ecx == DLG:
                s["attach"] = (a[1], a[2])
        s["pitch"], s["gap"] = e.s32(DLG + 0x48), e.s32(DLG + 0x44)
        s["list_field"] = tuple(e.s32(FPW + 0x86AC + 4 * i) for i in range(4))
        return s

    # ---------------------------------------------------------------- guarded repaint
    def guard(self, win, band=0x100000):
        """Move `win`'s canvas plane between two write-watched bands; a write that leaves the plane lands in
        self.oob as (window, offset from the plane, size, eip)."""
        e = self.e
        bits = e.r32(win + 0x498)
        cw, ch = e.s32(win + 0x444 + 0x38), abs(e.s32(win + 0x444 + 0x3C))
        size = ((cw + 3) & ~3) * ch
        base = e.alloc(size + 2 * band)
        p = base + band
        e.uc.mem_write(p, bytes(e.uc.mem_read(bits, size)))
        old, n = struct.pack("<I", bits), 0
        for lo, hi in ((0x668000, e.image_end), (IE.HEAP, e.heap)):
            blob = bytes(e.uc.mem_read(lo, hi - lo))
            i = blob.find(old)
            while i >= 0:
                if (lo + i) & 3 == 0:
                    e.w32(lo + i, p)
                    n += 1
                i = blob.find(old, i + 1)
        assert n, "the canvas plane pointer was not found"

        def hit(uc, acc, addr, sz, val, ud):
            if len(self.oob) < 64:
                self.oob.append((hex(win), addr - p, sz, hex(uc.reg_read(UC_X86_REG_EIP))))
        hooks = [e.uc.hook_add(UC_HOOK_MEM_WRITE, hit, begin=base, end=p - 1),
                 e.uc.hook_add(UC_HOOK_MEM_WRITE, hit, begin=p + size, end=p + size + band - 1)]
        self.guards.append(hooks)
        return cw, ch

    def repaint(self):
        """The picker's first paint, both connector states, and every name row: (window w, h) of the canvas.
        Buffer_resize requests land in self.resizes, out-of-plane writes in self.oob."""
        e = self.e
        self.resizes, self.oob = [], []
        dims = self.guard(FPW)
        self.guard(LIST_WIN)
        was = e.r32(self.gate_cell) if self.gate_cell else None
        if self.gate_cell:
            e.w32(self.gate_cell, 1)
        try:
            for mode in (0x104, 0x105):
                e.w32(SEL_MODE, mode)
                e.call(REDRAW, ecx=FPW, count=1_500_000_000)
        finally:
            if self.gate_cell:
                e.w32(self.gate_cell, was)
        for i in range(len(F.NAMES)):
            self.draw_row(i)
        return dims

    def reads_of(self, lo, hi, fn):
        """Addresses in [lo, hi) read while fn() runs."""
        seen = []
        h = self.e.uc.hook_add(UC_HOOK_MEM_READ, lambda uc, acc, addr, sz, val, ud: seen.append(addr),
                               begin=lo, end=hi - 1)
        try:
            fn()
        finally:
            self.e.uc.hook_del(h)
        return seen


# ---------------------------------------------------------------- one boot per process, reset per test
PAGE = 0x1000


def _clone(v):
    """A copy of the CONTAINERS in v (dict / list / set, nested); every leaf is shared."""
    if isinstance(v, dict):
        c = v.copy()                              # keeps a defaultdict a defaultdict
        for k, x in v.items():
            c[k] = _clone(x)
        return c
    if isinstance(v, list):
        return [_clone(x) for x in v]
    if isinstance(v, set):
        return set(v)
    return v


def _put(live, saved):
    """`saved`'s content back INTO the container `live` -- closures and stubs hold that very object -- and `live`
    returned; a leaf is returned as it was saved."""
    if isinstance(saved, dict):
        live.clear()
        live.update(_clone(saved))
    elif isinstance(saved, list):
        live[:] = _clone(saved)
    elif isinstance(saved, set):
        live.clear()
        live.update(saved)
    else:
        return saved
    return live


CONTAINERS = (dict, list, set)


def closure_containers(roots):
    """(label, container) of every dict / list / set that a function reachable from `roots` holds in a closure cell:
    the functions among the roots, inside their containers (a stub table's (fn, pop) pairs, a list of observers) and
    in each other's cells. These are tables no attribute names -- map_thinker's `files` is one."""
    out, seen, todo = [], set(), [("", r) for r in roots]
    while todo:
        label, v = todo.pop()
        if id(v) in seen:
            continue
        seen.add(id(v))
        if isinstance(v, (dict, list, tuple, set, frozenset)):
            todo += [(label, x) for x in (v.values() if isinstance(v, dict) else v)]
            continue
        fn = getattr(v, "__func__", v)
        if not isinstance(fn, types.FunctionType):
            continue
        for name, cell in zip(fn.__code__.co_freevars, fn.__closure__ or ()):
            try:
                x = cell.cell_contents
            except ValueError:                    # an empty cell
                continue
            where = f"{fn.__qualname__.rsplit('.<locals>.', 1)[0]}:{name}"      # the scope that owns the variable
            if isinstance(x, CONTAINERS) and id(x) not in seen:
                out.append((where, x))
            todo.append((where, x))
    return out


def closure_cell(fn, name):
    """The object function `fn` holds in its closure cell `name`."""
    fn = getattr(fn, "__func__", fn)
    return fn.__closure__[fn.__code__.co_freevars.index(name)].cell_contents


def _hooks(uc):
    """The handles of every hook `uc` carries. The binding keeps them (handle -> callback) so that the callbacks stay
    alive; there is no public list. A binding without the table fails here, and the restore's own test with it."""
    return set(uc._callbacks)


class Snapshot:
    """The state of a TPicker, restorable: see the module docstring."""

    def __init__(self, picker):
        self.p, e = picker, picker.e
        uc = e.uc
        self.heap = e.heap
        self.ctx = uc.context_save()
        self.mem = []
        for lo, hi, _perm in uc.mem_regions():
            n = (self.heap - lo + PAGE - 1) & ~(PAGE - 1) if lo == IE.HEAP else hi + 1 - lo
            self.mem.append((lo, np.frombuffer(bytes(uc.mem_read(lo, n)), dtype=np.uint8)))
        # the Python side: the emulator, the picker, and the CRT FILE* service behind the engine's fopen stub
        files = [fn.__self__ for fn, _pop in e.fn_stub.values() if isinstance(getattr(fn, "__self__", None), IE.Files)]
        self.objs = [e, picker, files[0]]
        self.live = [dict(o.__dict__) for o in self.objs]         # the very objects: a restore puts THEM back
        self.py = [{k: _clone(v) for k, v in d.items()} for d in self.live]
        # ... the tables only a closure holds (an attribute's own table is restored above, once)
        named = {id(v) for d in self.live for v in d.values()}
        self.cells = [(label, c, _clone(c)) for label, c in closure_containers(self.live) if id(c) not in named]
        self.hooks = _hooks(uc)

    def restore(self):
        p, e = self.p, self.p.e
        uc = e.uc
        now = _hooks(uc)
        assert self.hooks <= now, "a hook of the boot was removed: this image cannot be restored (boot another)"
        for h in now - self.hooks:                # guards, observers, whatever was added since: by handle
            uc.hook_del(h)
        used = e.heap
        for lo, saved in self.mem:
            cur = np.frombuffer(bytes(uc.mem_read(lo, len(saved))), dtype=np.uint8)
            dirty = np.flatnonzero((cur.reshape(-1, PAGE) != saved.reshape(-1, PAGE)).any(axis=1))
            for run in np.split(dirty, np.flatnonzero(np.diff(dirty) != 1) + 1) if len(dirty) else ():
                a, b = int(run[0]) * PAGE, (int(run[-1]) + 1) * PAGE
                uc.mem_write(lo + a, saved[a:b].tobytes())
                uc.ctl_remove_cache(lo + a, lo + b)       # a page put back may be code that ran while it differed
        for va, n in p.code_writes:               # and code a test wrote and put back itself (the page is not dirty)
            uc.ctl_remove_cache(va, va + n)
        top = (self.heap + PAGE - 1) & ~(PAGE - 1)
        if used > top:                            # what the test allocated past the snapshot: fresh memory is zero
            uc.mem_write(top, bytes(used - top))
        uc.context_restore(self.ctx)
        for o, live, saved in zip(self.objs, self.live, self.py):
            for k in [k for k in o.__dict__ if k not in saved]:
                delattr(o, k)
            for k, v in saved.items():
                setattr(o, k, _put(live[k], v))   # the object the snapshot saw, with the content it had
        for _label, c, saved in self.cells:
            _put(c, saved)
        return p

    def py_diff(self):
        """Names of the Python-side tables that differ from the snapshot (empty right after a restore): an attribute
        of the emulator / picker / FILE service whose value differs or is another object, a table held by a closure,
        the set of Unicorn hooks."""
        out = []
        for o, live, saved in zip(self.objs, self.live, self.py):
            for k in set(saved) | set(o.__dict__):
                v = o.__dict__.get(k, self)
                if k not in saved or v != saved[k] or (isinstance(saved[k], CONTAINERS) and v is not live[k]):
                    out.append(f"{type(o).__name__}.{k}")
        out += [f"closure {label}" for label, c, saved in self.cells if c != saved]
        if _hooks(self.p.e.uc) != self.hooks:
            out.append("Uc hooks")
        return out

    def memory_digest(self):
        """sha1 of every mapped byte a run can see (the heap up to its current top) -- for the restore's own test."""
        e, h = self.p.e, hashlib.sha1()
        for lo, hi, _perm in e.uc.mem_regions():
            n = e.heap - lo if lo == IE.HEAP else hi + 1 - lo
            h.update(bytes(e.uc.mem_read(lo, n)))
        return h.hexdigest()


_SHARED = {}


def shared(exe, dll, revert=(), setup=None):
    """The process's one booted TPicker (with the paint gate, closed) for (exe, dll, revert, setup), RESTORED to its
    post-boot state: call it at the start of every test that uses the shared image. `revert` patches go in before
    the first run, as in TPicker; `setup(picker)` runs once, before the snapshot -- the place for an observer every
    test of that image wants (a hook a test adds itself is removed by the next restore)."""
    key = (str(exe), str(dll), tuple((va, bytes(b)) for va, b in revert), getattr(setup, "__qualname__", None))
    if key not in _SHARED:
        release()                                 # one image at a time
        p = TPicker(str(exe), str(dll), revert=revert, paint_gate=True)
        if setup:
            setup(p)
        _SHARED[key] = Snapshot(p)
    return _SHARED[key].restore()


def release():
    """Free the process's shared image NOW (a booted image and its snapshot hold ~150 MB, and the emulator sits in
    a reference cycle with its hooks). The picker modules call it when their tests are done, so a worker of a
    whole-suite run does not carry the image through every later module; the next `shared()` boots again."""
    for snap in _SHARED.values():
        e = snap.p.e
        snap.p.e = None
        e.uc = None
    _SHARED.clear()
    gc.collect()


def snapshot_of(picker):
    """The Snapshot a shared picker was restored from."""
    return next(s for s in _SHARED.values() if s.p is picker)


# ---------------------------------------------------------------- what the picker tests share
MENU_BODY = 0x59D256                  # Menu_run past its 6 displaced bytes (push ebp; mov ebp,esp; sub esp,8)
MENU_LEAVE = bytes.fromhex("B8 FF FF FF FF 89 EC 5D C2 0C 00")     # mov eax,-1; mov esp,ebp; pop ebp; ret 0xC
ON_COMMAND = 0x489BA0                 # FactionPickWin_on_command (the engine's drop-arrow handler)
ENGINE_GWINIT_RET = 0x488BE4          # the return address of FactionPickWin_build's own call GraphicWin_init
SUBMENU_RET = 0xA0D880 + 0x7D + 5     # the instruction after thunk_faction_submenu's call Menu_run
G_MENU_FONT, G_MARGIN_V, G_MARGIN_H = 0x9B7B68, 0x696E1C, 0x696E04
G_TPW_MENU = G_TPW + 4
FRAME_RENDERERS = ("thunk_box_thick", "thunk_box_thick_hollow", "thunk_frame_intK", "thunk_box_thick_hollow_flat",
                   "thunk_box_thick_flat", "thunk_hollow_keyint")

#: The native picker as the PRISTINE image builds it (test_scaling_thinker_picker_e2e.py re-measures it on every
#: run): BaseButton id -> (x, y, w, h), and the window object each button is.
NATIVE_BUTTONS = {
    0x3039: (764, 134, 16, 16), 0x303A: (764, 153, 16, 16), 0x303B: (764, 172, 16, 16), 0x303C: (764, 191, 16, 16),
    0x303D: (764, 210, 16, 16), 0x303E: (764, 229, 16, 16), 0x303F: (764, 248, 16, 16),
    0x100: (5, 38, 258, 90), 0x101: (265, 38, 258, 90), 0x102: (525, 38, 258, 90),
    0x106: (199, 271, 192, 22), 0x107: (5, 271, 192, 22), 0x103: (587, 271, 192, 22), 0x108: (393, 271, 192, 22),
    0x105: (6, 157, 216, 22), 0x104: (6, 132, 216, 22),
}
NATIVE_BUTTON_OBJS = {
    0x82FDC0: 0x3039, 0x83090C: 0x303A, 0x831458: 0x303B, 0x831FA4: 0x303C, 0x832AF0: 0x303D, 0x83363C: 0x303E,
    0x834188: 0x303F, 0x8289A4: 0x100, 0x8294F0: 0x101, 0x82A03C: 0x102, 0x82B988: 0x106, 0x82C4D4: 0x107,
    0x82D020: 0x103, 0x82F204: 0x108, 0x82E6B8: 0x105, 0x82DB6C: 0x104,
}
NATIVE = dict(
    window=(5, 5, 790, 300), list_rect=(336, 134, 762, 264), list_field=(336, 134, 762, 264), attach=(336, 134),
    list_window=(336, 134, 426, 130), pitch=19, gap=3,
    buttons={bid: xywh + (FPW,) for bid, xywh in NATIVE_BUTTONS.items()}, button_objs=NATIVE_BUTTON_OBJS,
    children={obj: NATIVE_BUTTONS[bid] for obj, bid in NATIVE_BUTTON_OBJS.items()},
)


def expected(g, v=NATIVE):
    """scaling_laws applied to the measured vanilla picker: what `sig()` must be at g."""
    import scaling_laws as SL
    psf = (lambda x: SL.popup_scale_floor(x, g)) if g > SL.NATIVE_G else (lambda x: x)
    rect = v["list_rect"]
    out = dict(window=tuple(psf(a) for a in v["window"]), buttons={}, children={})
    for bid, (x, y, w, h, parent) in v["buttons"].items():
        if SL.FACTION_DROP_ID0 <= bid < SL.FACTION_DROP_ID0 + 7:
            _, dy, dw, dh = SL.faction_drop_rect(bid - SL.FACTION_DROP_ID0, g, rect)
            out["buttons"][bid] = (psf(x), dy, dw, dh, parent)
        else:
            out["buttons"][bid] = (psf(x), psf(y), psf(w), psf(h), parent)
    for obj, bid in v["button_objs"].items():
        out["children"][obj] = out["buttons"][bid][:4]
    out["list_rect"] = tuple(psf(a) for a in rect)
    out["attach"] = out["list_rect"][:2]
    out["list_window"] = (*out["list_rect"][:2], out["list_rect"][2] - out["list_rect"][0],
                          out["list_rect"][3] - out["list_rect"][1])
    out["pitch"], out["gap"] = SL.faction_list_row_pitch(g, rect), SL.faction_list_row_gap(g, rect)
    out["list_field"] = v["list_field"]
    return out


def diff(want, got, keys=None):
    return [f"{k}: want {want[k]} got {got.get(k)}" for k in (keys or want) if want[k] != got.get(k)]


def canvases(p, sig):
    """Every canvas of the picker as painted: the window, the name list, the 16 buttons."""
    return {w: IE.canvas_of(p.e, w).copy() for w in (FPW, LIST_WIN, *sig["children"])}


def check_resizes(resizes, dims, s2v, g):
    """Buffer_resize requests of a paint: every one positive, every frame scratch inside the dims window, and
    frames go through the cave renderers exactly when g > 16. Problems found (empty = clean)."""
    out, n_frames = [], 0
    spans = [(s2v[n], s2v[n] + 0x200) for n in FRAME_RENDERERS]
    for ret, w, h in resizes:
        if w <= 0 or h <= 0:
            out.append(f"Buffer_resize({w}, {h}) from {ret:#x}")
        if any(lo <= ret < hi for lo, hi in spans):
            n_frames += 1
            if w > dims[0] or h > dims[1]:
                out.append(f"frame scratch {w}x{h} from {ret:#x} is beyond the {dims} window")
    if bool(n_frames) != (g > 16):                # g <= 16: Buffer_box_sprite itself draws, no scratch buffer
        out.append(f"{n_frames} frames went through the cave renderers at g={g}")
    return out


def check_paint(p, want, s2v, g):
    """The picker's paint on guarded canvases (`repaint()`): problems found (empty = clean)."""
    out = []
    dims = p.repaint()
    if dims != want["window"][2:]:
        out.append(f"window canvas {dims} != {want['window'][2:]}")
    if p.oob:
        out.append(f"writes outside a canvas: {p.oob[:4]}")
    return out + check_resizes(p.resizes, dims, s2v, g)


def _record_menu(p):
    """What Menu_run's body would run in, each time it is reached (the body itself is MENU_LEAVE)."""
    p.menu_seen = []
    p.e.observe(MENU_BODY, lambda e: p.menu_seen.append(dict(
        font=e.r32(G_MENU_FONT), margins=(e.s32(G_MARGIN_V), e.s32(G_MARGIN_H)),
        ret=e.r32(e.reg(UC_X86_REG_ESP) + 12), busy=e.r32(G_TPW_MENU))))


def shared_picker(exe, dll):
    """THE shared image of the picker tests, restored: the baked exe + thinker.dll, the paint gate (closed), and
    Menu_run's modal body replaced by `return -1` past its entry site (a message loop cannot be emulated)."""
    return shared(exe, dll, revert=[(MENU_BODY, MENU_LEAVE)], setup=_record_menu)


def _where(p, va):
    """An address of a run in words: inside thinker.dll as an offset, anywhere else as it is."""
    return f"thinker.dll+{va - p.tk:#x}" if p.tk and p.tk <= va < p.tk + 0x400000 else f"{va:#x}"


def dropdown(p, call, busy):
    """Open a drop arrow's menu with `call` and report the state Menu_run's body would run in, and after. `busy`: what
    t_tpw_menu's busy flag has to be WHILE the body runs (1 in the wrapper's own bracket, 0 in the engine site's).
    Every failure says what it saw: thinker_pick_mutants.py tells one missing job from another by these words."""
    e = p.e
    native = (e.r32(G_MENU_FONT), e.s32(G_MARGIN_V), e.s32(G_MARGIN_H))
    del p.menu_seen[:]
    call()
    assert len(p.menu_seen) == 1, f"Menu_run's body runs once: ran {len(p.menu_seen)} times"
    seen = p.menu_seen[0]
    assert seen["ret"] == SUBMENU_RET, \
        f"Menu_run is called by thunk_faction_submenu: its body returns to {_where(p, seen['ret'])}, want {SUBMENU_RET:#x}"
    assert seen["busy"] == busy, f"the busy flag while the bracket runs: want {busy} got {seen['busy']}"
    after = (e.r32(G_MENU_FONT), e.s32(G_MARGIN_V), e.s32(G_MARGIN_H))
    assert after == native, f"font / margins restored: want {native} got {after}"
    assert e.r32(G_TPW_MENU) == 0, f"the busy flag after the bracket: want 0 got {e.s32(G_TPW_MENU)}"
    return dict(seen, native=native)


def engine_drop(p, n=2):
    """The engine's own drop-arrow handler (FactionPickWin_on_command) for arrow n."""
    p._begin()
    return p.e.call(ON_COMMAND, ecx=FPW, args=(0x3039 + n,), count=900_000_000)
