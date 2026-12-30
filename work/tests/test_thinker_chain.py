"""The two chained base-screen sites of the "apply after Thinker" pass (src/uimod/src/thinkerchain_core.h,
thinkercompat.cpp InstallChain) now run beside ANY Thinker build (owner 2026-11-21, design A D3 option b, inventory
row 7). They hold no address inside thinker.dll: Thinker's function is read from the E8 it left at the engine site,
and that site fixes the contract (thiscall, the same arguments, callee cleanup).

- the self-test exe drives the decision over the REAL generated table (thinker_sites.h) through every state a site
  can be in, and prints each trampoline exactly as InstallChain builds it (witness `inc`, thunk prelude, core);
- Unicorn runs each image against a stand-in "Thinker function" that honours the site's contract, plus the REAL
  thunk_bw_xy_core bytes from the baked exe: the substituted font / scaled x,y reach it at the floor law, the stack
  balances, callee-saved registers survive, the witness counts once per call, and a native-size base window
  (canvas <= 758) is a pass-through;
- source checks: the chains are no longer behind the pin, the SUPPORT-tab undos still are, the witness is read only
  at the base screen's leave.

One self-test build per module (cpp_harness), one Unicorn instance per case.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "scripts"))

import cpp_harness  # noqa: E402
import scaling_laws as SL  # noqa: E402

pytest.importorskip("unicorn")
pefile = pytest.importorskip("pefile")
from unicorn import UC_ARCH_X86, UC_HOOK_CODE, UC_MODE_32, Uc  # noqa: E402
from unicorn.x86_const import (  # noqa: E402
    UC_X86_REG_EAX, UC_X86_REG_EBP, UC_X86_REG_EBX, UC_X86_REG_ECX, UC_X86_REG_EDI, UC_X86_REG_EDX,
    UC_X86_REG_EFLAGS, UC_X86_REG_ESI, UC_X86_REG_ESP,
)

SRC = ROOT.parent / "src" / "uimod" / "src"
COMPAT = re.sub(r"//.*", "", (SRC / "thinkercompat.cpp").read_text(encoding="utf-8"))
ROWFIX = re.sub(r"//.*", "", (SRC / "rowarrowfix.cpp").read_text(encoding="utf-8"))

SETFONT, SETFONT_CALL, L3 = "bw2.setfont_40f8f8.core", "bw2.setfont_40f8f8.callcore", "bw2.l3_415ad8.tail"
SET_FONT = 0x5DAC70                                    # the engine's Buffer_set_font: CallThenCore's tail
CANVAS, CANVAS_W, G = 0x6A7A6C, 0x6A7AEC, 0x668740
FACE_PTR, FACE = 0x691B2C, 0x00691C00
FONT_OBJ, FONT_INIT = 0xA176E0, 0x618F40
XY_CORE, SAVED_RET = 0xA174C0, 0xA17CB0
STACK, SP0 = 0x00300000, 0x00308000
RET_SITE = 0x00600100
CALLEE_SAVED = {"ebx": 0x1111B0B0, "esi": 0x2222C0C0, "edi": 0x3333D0D0, "ebp": 0x4444E0E0}
REGS = {"eax": UC_X86_REG_EAX, "ebx": UC_X86_REG_EBX, "ecx": UC_X86_REG_ECX, "edx": UC_X86_REG_EDX,
        "esi": UC_X86_REG_ESI, "edi": UC_X86_REG_EDI, "ebp": UC_X86_REG_EBP, "esp": UC_X86_REG_ESP}
TAIL_RET = 0x5EED0000          # what the stand-in "Thinker function" returns in eax


@pytest.fixture(scope="module")
def out():
    if not cpp_harness.have_toolchain():
        pytest.skip("MSVC toolchain not present")
    exe = cpp_harness.build(ROOT / "tests" / "thinkerchain_selftest.cpp", "thinkerchain_selftest_")
    p = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    return p.stdout.splitlines()


@pytest.fixture(scope="module")
def images(out):
    imgs = {}
    for line in out:
        if line.startswith("IMAGE "):
            _, cid, base, tail, counter, hexs = line.split()
            imgs[cid] = (int(base, 16), int(tail, 16), int(counter, 16), bytes.fromhex(hexs))
    assert set(imgs) == {SETFONT, SETFONT_CALL, L3}, imgs.keys()
    return imgs


@pytest.fixture(scope="module")
def xy_core(baked_exe):
    """The REAL thunk_bw_xy_core the l3 prelude calls, as a player's exe carries it."""
    pe = pefile.PE(str(baked_exe), fast_load=True)
    off = pe.get_offset_from_rva(XY_CORE - pe.OPTIONAL_HEADER.ImageBase)
    return Path(baked_exe).read_bytes()[off:off + 0x40]


def test_every_selftest_check_passes(out):
    fails = [line for line in out if line.startswith("FAIL")]
    assert not fails, fails
    assert sum(line.startswith("PASS decide_") for line in out) == 2 * 12
    for check in ("build_date", "recognition_rules", "recognition_matches_nothing_today",
                  "recognition_plain_releases_only", "tail_refused_off_the_text_site_bw2.setfont_40f8f8",
                  "tail_shape_real_chain_accepted_bw2.l3_415ad8",
                  *(f"tail_shape_refuses_{clause}_bw2.l3_415ad8" for clause in (
                      "not_a_call", "prelude_not_5", "call_not_reaimed", "no_jmp", "thunk_len", "off_the_text_site",
                      "tail_in_prelude"))):
        assert f"PASS {check} " in [line.rstrip() + " " for line in out], check


def test_the_setup_bytes_are_the_engines_own(bak_path, baked_exe):
    """thinkerchain_core.h kSetups: the argument setup before each site, in the pristine AND the baked exe."""
    core = (SRC / "thinkerchain_core.h").read_text(encoding="utf-8")
    rows = re.findall(r"\{ 0x([0-9A-F]{8}), (\d+), \{([^}]*)\} \}", core)
    table = (SRC / "thinker_sites.h").read_text(encoding="utf-8")
    chains = {int(va, 16) for va in re.findall(r'^    \{ "[^"]+", 0x([0-9a-f]{8}), 0x[0-9a-f]{8}, k_', table, re.M)}
    assert len(chains) == 2, chains
    assert {int(va, 16) for va, _n, _b in rows} == chains, "every chain needs its setup row"
    for path in (bak_path, baked_exe):
        pe = pefile.PE(str(path), fast_load=True)
        data = Path(path).read_bytes()
        for va, n, b in rows:
            want = bytes(int(x, 16) for x in re.findall(r"0x([0-9A-F]{2})", b))
            assert len(want) == int(n)
            off = pe.get_offset_from_rva(int(va, 16) - int(n) - pe.OPTIONAL_HEADER.ImageBase)
            assert data[off:off + int(n)] == want, (path, va)


def test_no_thinker_source_writes_inside_a_setup_range():
    """kSetups says no Thinker build writes the setup bytes: every write_* address in every Thinker tree we hold."""
    core = (SRC / "thinkerchain_core.h").read_text(encoding="utf-8")
    ranges = [(int(va, 16) - int(n), int(va, 16)) for va, n in re.findall(r"\{ 0x([0-9A-F]{8}), (\d+), \{", core)]
    refs = ROOT.parent / "refs"
    trees = [p for p in [refs / "thinker", refs / "thinker-latest", *sorted((refs / "thinker-pr").glob("*"))]
             if (p / "src" / "patch.cpp").is_file()]
    if not trees:
        pytest.skip("no Thinker source clone under refs")
    # how many bytes each writer can cover from its address (write_bytes / memset: their length argument)
    ext = {"write_call": 5, "write_jump": 5, "long_jump": 5, "short_jump": 2, "remove_call": 5, "write_offset": 5,
           "write_byte": 1, "write_word": 2}
    pat = re.compile(r"\b(write_\w+|short_jump|long_jump|remove_call|memset)\(\s*(?:\(void\*\))?\s*(0x[0-9A-Fa-f]+)"
                     r"([^;]*)\)\s*;")
    for tree in trees:
        for src in [*(tree / "src").glob("*.cpp"), *(tree / "src").glob("*.h")]:
            for m in pat.finditer(src.read_text(encoding="utf-8", errors="replace")):
                a = int(m.group(2), 16)
                n = ext.get(m.group(1))
                if n is None:                                  # write_bytes(addr, old, new, len) / memset(p, v, len)
                    nums = re.findall(r"\b(\d+)\b", m.group(3))
                    n = int(nums[-1]) if nums else 64
                assert not any(a < hi and a + n > lo for lo, hi in ranges), (src, m.group(0))


def test_a_failed_site_write_frees_the_trampoline_only_when_the_site_is_unchanged():
    chain = _fn(COMPAT, "int InstallChain(uint32_t i, bool fontToThinker)")
    fail = chain[chain.index("if (!WriteCode(site, patch, 5)) {"):]
    fail = fail[:fail.index("return -1;")]
    keep = fail.index("} else {")
    assert fail.index("if (memcmp(site, before, 5) == 0) {") < fail.index("VirtualFree(tr, 0, MEM_RELEASE);") < keep
    assert "VirtualFree" not in fail[keep:], "a site that may enter the trampoline must not have it freed"
    assert "g_chained[i] = true;" in fail[keep:] and "g_chained" not in fail[:keep]
    ok = chain[chain.index("if (!WriteCode(site, patch, 5)) {"):]
    ok = ok[ok.index("\n    }\n"):]
    assert ok.lstrip("\n }").startswith("g_chained[i] = true;"), "marked in only after the site write succeeded"
    assert chain.index("g_chained[i] = true;") > chain.index("if (!WriteCode(site, patch, 5)) {")


def test_the_log_branches_say_what_happened():
    chain = _fn(COMPAT, "int InstallChain(uint32_t i, bool fontToThinker)")
    foreign = chain[chain.index("case thinkerchain::Decision::Foreign:"):chain.index("case thinkerchain::Decision::NoCave:")]
    assert foreign.index("if (g_thHi == 0) {") < foreign.index("image range is unreadable") < foreign.index("return -1;") \
        < foreign.index("neither our thunk")
    notcall = chain[chain.index("case thinkerchain::Decision::NotCall:"):chain.index("case thinkerchain::Decision::Setup:")]
    assert "ReadLive(nullptr, c.site_va, 1)" in notcall and "At(c.site_va)" not in notcall


class Run:
    """One trampoline call from the engine site, under Unicorn, with stand-ins honouring each callee's contract."""

    def __init__(self, image, g, canvas_w, xy_core=None, tail_code=None):
        base, tail, counter, code = image
        self.base, self.tail, self.counter = base, tail, counter
        uc = Uc(UC_ARCH_X86, UC_MODE_32)
        self.uc = uc
        for page, size in ((base, 0x1000), (tail, 0x1000), (counter, 0x1000), (STACK, 0x10000), (0x668000, 0x1000),
                           (0x6A7000, 0x1000), (0x691000, 0x1000), (0x618000, 0x1000), (0xA17000, 0x1000),
                           (0x600000, 0x1000)):
            uc.mem_map(page, size)
        uc.mem_write(base, code)
        if xy_core is not None:
            uc.mem_write(XY_CORE, xy_core)
        self.w32(G, g)
        self.w32(CANVAS_W, canvas_w)
        self.w32(FACE_PTR, FACE)
        uc.mem_write(FONT_INIT, bytes.fromhex("89C8C20C00"))           # mov eax, ecx; ret 0xC (thiscall, 3 args)
        uc.mem_map(0x5DA000, 0x1000)
        uc.mem_write(SET_FONT, bytes.fromhex("C21000"))                     # the engine's Buffer_set_font: ret 0x10
        # the stand-in "Thinker function": clobbers what thiscall lets it (ecx, edx, eax), cleans its 4 arguments
        uc.mem_write(tail, tail_code or (bytes.fromhex("B9EFBEADDE BA0DF0ADBA B8") + TAIL_RET.to_bytes(4, "little") +
                                         bytes.fromhex("C21000")))
        uc.mem_write(RET_SITE, b"\xf4")
        self.font_calls, self.tail_calls, self.setfont_calls, self.events = [], [], [], []
        uc.hook_add(UC_HOOK_CODE, self._font, begin=FONT_INIT, end=FONT_INIT)
        uc.hook_add(UC_HOOK_CODE, self._setfont, begin=SET_FONT, end=SET_FONT)
        uc.hook_add(UC_HOOK_CODE, self._tail, begin=tail, end=tail)
        uc.hook_add(UC_HOOK_CODE, self._land, begin=RET_SITE, end=RET_SITE)

    def w32(self, a, v):
        self.uc.mem_write(a, (v & 0xFFFFFFFF).to_bytes(4, "little"))

    def r32(self, a):
        return int.from_bytes(self.uc.mem_read(a, 4), "little")

    def reg(self, k):
        return self.uc.reg_read(REGS[k])

    def _args(self, n):
        esp = self.reg("esp")
        return [self.r32(esp + 4 * i) for i in range(n + 1)]       # [return address, arg1..argn]

    def _font(self, uc, addr, size, ud):
        self.font_calls.append((self.reg("ecx"), self._args(3)))

    def _setfont(self, uc, addr, size, ud):
        self.setfont_calls.append((self.reg("ecx"), self._args(4)))
        self.events.append("setfont")

    def _tail(self, uc, addr, size, ud):
        self.tail_calls.append((self.reg("ecx"), self._args(4), {k: self.reg(k) for k in CALLEE_SAVED}))
        self.events.append("thinker")

    def _land(self, uc, addr, size, ud):
        uc.emu_stop()

    def call(self, ecx, args, eflags=0x202, sp=SP0):
        for i, v in enumerate([RET_SITE] + list(args)):
            self.w32(sp + 4 * i, v)
        self.uc.reg_write(UC_X86_REG_ESP, sp)
        self.uc.reg_write(UC_X86_REG_ECX, ecx)
        self.uc.reg_write(UC_X86_REG_EAX, 0xA5A5A5A5)
        self.uc.reg_write(UC_X86_REG_EFLAGS, eflags)
        for k, v in CALLEE_SAVED.items():
            self.uc.reg_write(REGS[k], v)
        self.uc.emu_start(self.base, 0, count=10_000)
        assert self.uc.reg_read(REGS["esp"]) == sp + 4 + 4 * len(args), "callee cleanup: the site's contract"
        assert {k: self.reg(k) for k in CALLEE_SAVED} == CALLEE_SAVED
        return self


def canvas(g):
    return SL.basewin_window_rect(3840, 2160, 0, g)[2]


GS = list(range(16, SL.G_MAX + 1))
A2, A3, A4, A5 = 0x0078A520, 0x11, 0x22, 0x33   # the engine passes (font, 0, 0, 0); distinct values catch reordering


@pytest.mark.parametrize("g", GS)
def test_setfont_chain_substitutes_the_scaled_font_then_enters_thinker(images, g):
    r = Run(images[SETFONT], g, canvas(g)).call(CANVAS, [A2, A3, A4, A5])
    assert r.r32(r.counter) == 1
    assert len(r.tail_calls) == 1
    ecx, args, _ = r.tail_calls[0]
    assert ecx == CANVAS and args[0] == RET_SITE
    if g <= 16:                                              # native-size base window: pass-through
        assert r.font_calls == [] and args[1:] == [A2, A3, A4, A5]
    else:
        assert len(r.font_calls) == 1
        assert r.font_calls[0][0] == FONT_OBJ and r.font_calls[0][1][1:] == [FACE, SL.basewin_font_size(12, g), 1]
        assert args[1:] == [FONT_OBJ, A3, A4, A5]
    assert r.reg("eax") == TAIL_RET


@pytest.mark.parametrize("g,w", [(40, 758), (25, 758), (40, 0)])
def test_setfont_chain_is_a_pass_through_on_a_native_canvas(images, g, w):
    r = Run(images[SETFONT], g, w).call(CANVAS, [A2, A3, A4, A5])
    assert r.font_calls == [] and r.tail_calls[0][1][1:] == [A2, A3, A4, A5] and r.r32(r.counter) == 1


def test_setfont_chain_leaves_another_buffer_alone(images):
    r = Run(images[SETFONT], 40, canvas(40)).call(0x00123456, [A2, A3, A4, A5])
    assert r.font_calls == [] and r.tail_calls[0][0] == 0x00123456 and r.tail_calls[0][1][1:] == [A2, A3, A4, A5]


BUF, LEN = 0x009B86A0, 15


def descaled(v, g):
    """`shl eax, 4; cdq; idiv g`: 32-bit, signed, truncating toward zero."""
    sv = (v << 4) & 0xFFFFFFFF
    sv = sv - (1 << 32) if sv >= 1 << 31 else sv
    q = -((-sv) // g) if sv < 0 else sv // g
    return q & 0xFFFFFFFF
XYS = [(33, 423), (0, 0), (171, 193), (757, 489), (690, 381)]


@pytest.mark.parametrize("g", GS)
@pytest.mark.parametrize("x,y", XYS)
def test_l3_chain_scales_x_y_once_then_enters_thinker(images, xy_core, g, x, y):
    r = Run(images[L3], g, canvas(g), xy_core).call(CANVAS, [BUF, x, y, LEN])
    assert r.r32(r.counter) == 1 and len(r.tail_calls) == 1
    ecx, args, saved = r.tail_calls[0]
    assert ecx == CANVAS and saved == CALLEE_SAVED
    assert args[1:] == [BUF, SL.basewin_pt(x, g), SL.basewin_pt(y, g), LEN]
    assert args[0] == RET_SITE, "Thinker's function returns straight to the engine site"
    assert r.r32(SAVED_RET) == 0, "the shared return-address slot of the cave brackets is never touched"
    assert r.reg("eax") == TAIL_RET                                    # eax is dead at 0x415ADD: no descale


@pytest.mark.parametrize("g,w", [(40, 758), (16, 758)])
def test_l3_chain_is_a_pass_through_on_a_native_canvas(images, xy_core, g, w):
    r = Run(images[L3], g, w, xy_core).call(CANVAS, [BUF, 33, 423, LEN])
    assert r.tail_calls[0][1][1:] == [BUF, 33, 423, LEN] and r.reg("eax") == TAIL_RET


def test_l3_chain_survives_thinker_reentering_it(images, xy_core):
    """A Thinker eco function that writes another bracketed text line before returning (the hazard of the old core's
    shared slot): both calls return where they came from."""
    base = images[L3][0]
    flag = 0x07000100
    nested = SP0 - 0x400
    code = (bytes.fromhex("833D") + flag.to_bytes(4, "little") + b"\x00" +          # cmp dword [flag], 0
            bytes.fromhex("751A") +                                                # jne done (26 bytes on)
            bytes.fromhex("C705") + flag.to_bytes(4, "little") + (1).to_bytes(4, "little") +   # mov [flag], 1
            bytes.fromhex("6A0F 6A10 6A20") + bytes.fromhex("68") + BUF.to_bytes(4, "little") +  # len, y, x, buf
            bytes.fromhex("E8") + b"\0\0\0\0" +                                    # call trampoline (rel fixed below)
            bytes.fromhex("B8") + TAIL_RET.to_bytes(4, "little") + bytes.fromhex("C21000"))     # done: ret 0x10
    call_at = code.index(bytes.fromhex("E8") + b"\0\0\0\0")
    tail = images[L3][1]
    rel = (base - (tail + call_at + 5)) & 0xFFFFFFFF
    code = code[:call_at + 1] + rel.to_bytes(4, "little") + code[call_at + 5:]
    r = Run(images[L3], 40, canvas(40), xy_core, tail_code=code)
    r.call(CANVAS, [BUF, 33, 423, LEN], sp=nested)
    assert r.r32(r.counter) == 2 and len(r.tail_calls) == 2
    assert r.tail_calls[0][1][1:] == [BUF, SL.basewin_pt(33, 40), SL.basewin_pt(423, 40), LEN]
    assert r.tail_calls[1][1][1:] == [BUF, SL.basewin_pt(0x20, 40), SL.basewin_pt(0x10, 40), 0x0F]


@pytest.mark.parametrize("g", GS)
def test_setfont_callcore_gives_thinker_the_engines_font_then_scales_the_engines_text(images, g):
    """Off the pin, on a Thinker not known to place its own lines (owner 2026-11-21, F3): Thinker's farm function
    keeps the engine's font for its own satellite lines; our scaled font is then set for the engine's farm text."""
    r = Run(images[SETFONT_CALL], g, canvas(g)).call(CANVAS, [A2, A3, A4, A5])
    assert r.r32(r.counter) == 1
    assert len(r.tail_calls) == 1
    ecx, args, saved = r.tail_calls[0]
    assert ecx == CANVAS and args[1:] == [A2, A3, A4, A5] and saved == CALLEE_SAVED
    assert args[0] != RET_SITE, "called, not jumped to: it returns into the trampoline"
    assert len(r.setfont_calls) == 1
    sf_ecx, sf_args = r.setfont_calls[0]
    assert sf_ecx == CANVAS, "this survives Thinker's function clobbering ecx"
    assert sf_args[0] == RET_SITE, "the engine's set_font returns straight to the engine site"
    if g <= 16:
        assert r.font_calls == [] and sf_args[1:] == [A2, A3, A4, A5]
    else:
        assert len(r.font_calls) == 1
        assert r.font_calls[0][0] == FONT_OBJ and r.font_calls[0][1][1:] == [FACE, SL.basewin_font_size(12, g), 1]
        assert sf_args[1:] == [FONT_OBJ, A3, A4, A5]
    assert r.events == ["thinker", "setfont"], "Thinker's function first, then our set_font"


def test_setfont_callcore_leaves_another_buffer_alone(images):
    r = Run(images[SETFONT_CALL], 40, canvas(40)).call(0x00123456, [A2, A3, A4, A5])
    assert r.font_calls == [] and r.setfont_calls[0][1][1:] == [A2, A3, A4, A5] and r.setfont_calls[0][0] == 0x00123456


def test_witness_counts_every_call(images, xy_core):
    r = Run(images[L3], 40, canvas(40), xy_core)
    for _ in range(3):
        r.call(CANVAS, [BUF, 33, 423, LEN])
    assert r.r32(r.counter) == 3 and len(r.tail_calls) == 3


def test_flags_at_entry_do_not_matter(images, xy_core):
    """The witness `inc` changes flags; the site is a CALL, so nothing after it may read them -- and the
    trampoline itself must not either."""
    for eflags in (0x202, 0x2C3, 0xAD7):
        r = Run(images[L3], 25, canvas(25), xy_core).call(CANVAS, [BUF, 171, 193, LEN], eflags)
        assert r.tail_calls[0][1][1:] == [BUF, SL.basewin_pt(171, 25), SL.basewin_pt(193, 25), LEN]
        f = Run(images[SETFONT], 25, canvas(25)).call(CANVAS, [A2, A3, A4, A5], eflags)
        assert f.tail_calls[0][1][1] == FONT_OBJ


# ---------------------------------------------------------------- source: gate, undos, witness placement

def _fn(src: str, head: str) -> str:
    body = src[src.index(head):]
    return body[:body.index("\n}\n")]


def test_chains_run_on_any_build_and_the_undos_stay_pinned():
    install = _fn(COMPAT, "void InstallThinkerCompat()")
    chains = install[install.index("int chained = 0"):install.index("int undone = 0")]
    undos = install[install.index("int undone = 0"):]
    assert "if (present) {" in chains and "if (onPin)" not in chains
    # the pin picks the font form only, and only when thinkertext will place the lines (review 2026-11-24)
    assert "const bool placed = onPin && ThinkerTextWillPlace();" in chains
    assert "const bool fontToThinker = placed || ThinkerPlacesBaseText();" in chains
    before = install[:install.index("int chained = 0")]
    assert "return" not in before, "nothing may leave the pass before the chains (an early pin bail-out)"
    assert install.count("onPin") == 5, ("onPin: its declaration, the log line, the pinned font decision and its log, "
                                         "and the undo gate")
    # the slide rails (Thinker 5.6.2), after the pass: asked under ANY Thinker, so a build that is not the pin gets
    # its "not restored" line; the glue itself re-points Thinker's two pointers on the pinned build only
    # (test_thinker_port_exec.py runs it: off the pin nothing is written)
    assert undos.index("if (present) InstallSlideRails();") > undos.index("undone, undoFailed);")
    rails = _fn(COMPAT, "int InstallSlideRails()")
    assert rails.index("if (!ThinkerOwnsBaseStatusHandler())") < rails.index("if (!ThinkerOnPin())") < rails.index(
        "for (const Rail& r : kSlideRails)") < rails.index("ThinkerSlidePointers(")
    core = re.sub(r"//.*", "", (SRC / "thinkerchain_core.h").read_text(encoding="utf-8"))
    assert "OnPin" not in core and "Stamp" not in core and "TimeDateStamp" not in core
    assert undos.index("if (onPin) {") < undos.index("UndoThinkerCall(u)")
    chain = _fn(COMPAT, "int InstallChain(uint32_t i, bool fontToThinker)")
    assert "thinkerchain::Decide(c, view, &tgt)" in chain and "thinkerchain::BuildImage(" in chain
    assert "OnPin" not in chain and "Stamp" not in chain


def test_the_font_decision_reads_thinkers_own_strings_and_a_strict_setting():
    fn = _fn(COMPAT, "static bool ThinkerPlacesBaseText()")
    assert 'GetPrivateProfileIntW(L"UIMod", L"DevAssumeThinkerBaseText", 0, ini) == 1' in fn
    assert "ReadThinkerString(0x00691870, version, sizeof version);" in fn
    assert "ReadThinkerString(0x00691874, date, sizeof date);" in fn
    assert "thinkerchain::PlacesBaseText(version, ymd)" in fn
    reader = _fn(COMPAT, "static bool ReadThinkerString(uint32_t ptrVa, char* out, size_t cap)")
    assert reader.index("if (g_thHi == 0) return false;") < reader.index("thinkerlive::ReadString(p, g_thLo, g_thHi, out, cap)")


def test_the_recognition_constants_can_only_ever_name_builds_after_the_pin():
    """Tripwire for the day they are set: the first release must be newer than the pinned 5.5 (\"5.5\" by mistake
    would recognise every 5.5-labelled build), the merge date later than the pin's link date (2026-08-16)."""
    import version as ver
    core = (SRC / "thinkerchain_core.h").read_text(encoding="utf-8")
    first = re.search(r'constexpr char kBaseTextFirstRelease\[\] = "([^"]*)";', core).group(1)
    merge = int(re.search(r"constexpr int kBaseTextMergeDate = (\d+);", core).group(1))
    def as_tuple(s):                                   # "5.5" == "5.5.0", as CompareVersions has it
        parts = [int(x) for x in s.split(".")]
        return tuple(parts + [0] * (4 - len(parts)))
    assert as_tuple("5.5.0") == as_tuple("5.5") and not as_tuple("5.5.0") > as_tuple(ver.THINKER_SUPPORTED_VERSION)
    if first:   # ParseDotted: at most 4 parts of at most 5 digits; anything else never parses (never recognised)
        assert re.fullmatch(r"[0-9]{1,5}(\.[0-9]{1,5}){0,3}", first), first   # ASCII digits, as IsDigit
        assert as_tuple(first) > as_tuple(ver.THINKER_SUPPORTED_VERSION), first
    if merge:
        assert merge > 20260816, merge


def test_the_witness_is_read_only_at_the_base_screen_leave():
    assert re.search(r"if \(enter == 0\) \{\s*HideRowArrows\(\);\s*ThinkerChainWitness\(\);\s*\}", ROWFIX)
    callers = {p.name for p in SRC.glob("*.cpp")
               if re.search(r"ThinkerChainWitness\(\);", re.sub(r"//.*", "", p.read_text(encoding="utf-8", errors="replace")))}
    assert callers == {"rowarrowfix.cpp"}, callers           # nothing on a draw path calls it
    # the three ways the leave hook is not installed: Thinker's own handler holds the slot (5.6.2: its fix is in
    # force and ours stands down), the engine's handler bytes differ, the slot cannot be written
    assert ROWFIX.count("ThinkerChainWitnessUnavailable(true);") == 1
    assert ROWFIX.count("ThinkerChainWitnessUnavailable(false);") == 2
    inst = _fn(ROWFIX, "void InstallRowArrowFix()")
    assert inst.index("rowarrowfix: Thinker's fix in force") < inst.index("ThinkerChainWitnessUnavailable(true);") < inst.index(
        "base screen handler bytes differ") < inst.index("ThinkerChainWitnessUnavailable(false);")
    # under the pin the witness is accepted as unavailable (owner 2026-12-20): the line says it is the Thinker build
    said = _fn(COMPAT, "void ThinkerChainWitnessUnavailable(bool thinkersHandler)")
    assert said.index("if (thinkersHandler)") < said.index("witness unavailable under this Thinker build: it runs its "
                                                          "own base screen ") < said.index("else")
    witness = _fn(COMPAT, "void ThinkerChainWitness()")
    assert "thinkerchain::Enlarged(g, canvasW)" in witness and "g_chained[i]" in witness
