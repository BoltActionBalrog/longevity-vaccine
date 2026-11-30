"""The MULTIPLAYER SETUP lobby on the REAL image, entered at its builder's own ENTRY (2026-11-24).

Every caller enters NetWin_exec 0x482490 there -- the engine's multiplayer_init @0x58DBDA and Thinker 5.6's own
multiplayer_init (game.cpp, `NetWin_exec(NetWin)`), which calls it itself.  The bake's entry is
`push thunk_netwin_bracket; ret`: g_netwin_active = 1 + thunk_ensure_scale, the builder through t_nw_exec_tramp, the
flag cleared after the modal.  In game under Thinker 5.6 with the call-site bracket the lobby was mostly scaled but
LAUNCH GAME / CANCEL were clipped to a strip: the rect table scales on g alone, the buttons' 2D-zoom chain only with
g_netwin_active up.

netwin_lobby_emu.Lobby (the real builder up to its modal point, then the real FlatButton draw chain), g_netwin_active
held at 0 before each entry so only the image can raise it:
  * entered at 0x482490 on the bake at 3840x2160 (g 40), 1920x1080 (g 22) and 1024x768 (g 16) boots, each at the g
    its own boot derived (== scaling_laws.popup_g), and at g 22 forced onto the 4K boot (the harness's contract): the
    flag is up inside the builder, LAUNCH / CANCEL windows == scaling_laws.netwin_btn_pair(g) and every face fills
    its window in all three draw states;
  * the bracket's tail, same cases: the builder sits in the trampoline's frame (ebp = caller's esp - 8, the return
    into the bracket above it, the caller's ebx / edi / esi saved where the builder pops them); resumed at its own
    last block (the modal and its teardown skipped) it returns its result [NetWin+0x7614] through the bracket to the
    caller: flag down, eax intact, ebx / esi / edi / ebp the caller's, esp the caller's + 4 (thiscall, plain ret);
    the builder's early-out (a session already up) runs the same way end to end and returns 0;
  * the trampoline entered directly (the unbracketed builder: what Thinker 5.6 ran before the re-home): the flag stays
    0 and at g > 16 the faces are the in-game strip (fewer rows than the window) and the chat log's scrollbar arrow
    buttons stay native 20 x 20; at g 16 it is the same lobby.
Measured during the re-home (scratch, not a test): at 3840x2160, 1920x1080 and 1024x768 boots the entry path's flag,
rect table +0xA14..+0xD34, button windows, window canvas and all six faces equal the previous bake's (a2df956d)
call-site bracket path byte for byte.

COST: ~8 s serial (12 items, measured 2026-11-24).  Each boot is built on first use and kept for the module (~2.4 s at
4K, ~1 s at 1920x1080 or 1024x768): a chunk pays only for the boots its own items use.  Each item then re-runs the
builder (~0.1-0.2 s) and draws six canvases; a tail item adds ~0.05 s.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
pytest.importorskip("unicorn")
pytest.importorskip("numpy")

import scaling_laws as SL  # noqa: E402

LAUNCH, CANCEL = SL.NETWIN_BTN_OBJECTS
BOOTS = {"4k": (3840, 2160), "1080": (1920, 1080), "1024": (1024, 768)}
SESSION_BUSY = 0x9B2068          # the builder's early-out flag (non-zero: `xor eax,eax` and return before building)
RESULT = 0x7614                  # NetWin +0x7614: the builder's return value on its normal path
TEARDOWN_TAIL = 0x482D66         # the builder's last block, after the modal's teardown -> its epilogue @0x482D78
TEARDOWN_BYTES = bytes.fromhex("A1 68 20 9B 00 3B C6 5E 74 08 5F 33 C0 5B 8B E5 5D C3"
                               "8B 83 14 76 00 00 5F 5B 8B E5 5D C3")


class _Lobbies(dict):
    """Each boot built on first use and kept for the module: a chunk that needs no 1920x1080 lobby never boots one."""

    def __init__(self, exe):
        super().__init__()
        self.exe = exe

    def __missing__(self, boot):
        import netwin_lobby_emu as NL
        lb = self[boot] = NL.Lobby(self.exe, *BOOTS[boot])
        g = SL.popup_g(*BOOTS[boot])               # the boot's own g: thunk_ensure_scale ran on this screen
        assert (lb.g(), lb.e.r32(NL.G_STRIPE_PERIOD)) == (g, SL.stripe_period(g)), boot
        return lb


@pytest.fixture(scope="module")
def lobbies(baked_exe):
    return _Lobbies(baked_exe)


def _arm(lb, g):
    """g as thunk_ensure_scale leaves it (the boot's own, or forced on the 4K boot), the flag down, the session idle."""
    import netwin_lobby_emu as NL
    e = lb.e
    assert lb.patched
    lb.inits.clear()
    e.w32(NL.G_VA, g)
    e.w32(NL.G_STRIPE_PERIOD, SL.stripe_period(g))
    e.w32(NL.G_NETWIN_ACTIVE, 0)
    e.w32(SESSION_BUSY, 0)
    e.w32(0x93E8C0, 0)
    e.w32(NL.NETWIN + 0x772C, 1)


def _enter(lb, g, start):
    import image_emu as IE
    import netwin_lobby_emu as NL
    e = lb.e
    _arm(lb, g)
    e.call(start, ecx=NL.NETWIN, count=300_000_000)
    assert e.reg(IE.UC_X86_REG_EIP) == NL.MODAL_POINT, hex(e.reg(IE.UC_X86_REG_EIP))
    flag = e.r32(NL.G_NETWIN_ACTIVE)
    wins = {o: tuple(a[2:6]) for o, a in lb.inits}
    faces = {(o, st): len(NL.face_rows(lb.draw(o, st))) for o in (LAUNCH, CANCEL) for st in (0, 1, 2)}
    return flag, wins, faces


# every boot at its own g (4K, 1920x1080, 1024x768), and g 22 forced onto the 4K boot (the harness's contract)
CASES = [("4k", 40), ("4k", 22), ("1080", 22), ("1024", 16)]
assert all(SL.popup_g(*BOOTS[b]) == g for b, g in CASES if b != "4k" or g == 40)


@pytest.mark.parametrize("boot,g", CASES, ids=[f"{b}-g{g}" for b, g in CASES])
def test_entry_brackets_the_lobby(lobbies, boot, g):
    import netwin_lobby_emu as NL
    flag, wins, faces = _enter(lobbies[boot], g, NL.SETUP_LOBBY)
    assert flag == 1, "the entry's bracket is up while the builder runs"
    a, b = SL.netwin_btn_pair(g)
    assert wins[LAUNCH] == (a[0], a[1], a[2] - a[0], a[3] - a[1])
    assert wins[CANCEL] == (b[0], b[1], b[2] - b[0], b[3] - b[1])
    for (obj, st), rows in faces.items():
        assert rows == wins[obj][3], (hex(obj), st, rows, wins[obj][3])


@pytest.mark.parametrize("boot,g", CASES, ids=[f"{b}-g{g}" for b, g in CASES])
def test_unbracketed_builder_is_the_in_game_strip(lobbies, boot, g):
    lb = lobbies[boot]
    import netwin_lobby_emu as NL
    _f, wins_in, faces_in = _enter(lb, g, NL.SETUP_LOBBY)
    flag, wins, faces = _enter(lb, g, _tramp(lb))
    assert flag == 0
    assert {o: wins[o] for o in (LAUNCH, CANCEL)} == {o: wins_in[o] for o in (LAUNCH, CANCEL)}   # the rect table: g alone
    if g > 16:                                                # the chat scrollbar arrows stay native (20 x 20)
        assert wins != wins_in
    else:
        assert wins == wins_in
    if g > 16:
        assert all(faces[o, st] < wins[o][3] for o in (LAUNCH, CANCEL) for st in (0, 1, 2)), faces
    else:
        assert faces == faces_in


def _tramp(lb):
    """t_nw_exec_tramp, read from the image: the bracket's second call (flag := 1; call ensure; call <trampoline>)."""
    import struct
    import netwin_lobby_emu as NL
    e = lb.e
    thunk = e.r32(NL.SETUP_LOBBY + 1)                        # the entry: push thunk_netwin_bracket; ret
    code = bytes(e.uc.mem_read(thunk, 31))
    assert code[:2] == bytes.fromhex("C7 05") and code[10] == 0xE8 and code[15] == 0xE8, code.hex()
    tramp = (thunk + 20 + struct.unpack_from("<i", code, 16)[0]) & 0xFFFFFFFF
    assert bytes(e.uc.mem_read(tramp, 9)) == bytes.fromhex("55 8B EC 81 EC C0 0A 00 00")   # the displaced head
    return tramp


CALLER = {"ebx": 0x0B0B0B0B, "esi": 0x05050505, "edi": 0x0D0D0D0D, "ebp": 0x0E0E0E0E}


def _caller_regs():
    import image_emu as IE
    return {getattr(IE, f"UC_X86_REG_{r.upper()}"): v for r, v in CALLER.items()}


def _after(e):
    import image_emu as IE
    return {r: e.reg(getattr(IE, f"UC_X86_REG_{r.upper()}")) for r in CALLER}


@pytest.mark.parametrize("boot,g", CASES, ids=[f"{b}-g{g}" for b, g in CASES])
def test_entry_bracket_tail_restores_the_caller(lobbies, boot, g):
    """The bracket's TAIL, entered at 0x482490 like every caller (thiscall, plain ret): the builder runs to its modal
    point inside the trampoline's frame (ebp = the caller's esp - 8: the return into the bracket, then the caller's),
    then returns through its own last block and epilogue (the modal and its teardown skipped) -- the flag is down,
    the builder's result is in eax, ebx / esi / edi / ebp are the caller's and esp is the caller's + 4.  The
    builder's early-out (a session already up) returns the same way with nothing built."""
    import image_emu as IE
    import netwin_lobby_emu as NL
    lb = lobbies[boot]
    e = lb.e
    assert bytes(e.uc.mem_read(TEARDOWN_TAIL, len(TEARDOWN_BYTES))) == TEARDOWN_BYTES
    assert not hasattr(e, "_esp_base")
    entry_esp = IE.STACK + IE.STACK_SZ - 0x1000 - 4                # e.call's: the caller's return (SENT) at [esp]
    thunk = e.r32(NL.SETUP_LOBBY + 1)
    tramp = _tramp(lb)
    frame = struct.unpack_from("<I", bytes(e.uc.mem_read(tramp + 5, 4)))[0]    # the head's `sub esp, imm32`
    # the normal path: to the modal point, then the builder's own return
    _arm(lb, g)
    e.call(NL.SETUP_LOBBY, ecx=NL.NETWIN, regs=_caller_regs(), count=300_000_000)
    assert e.reg(IE.UC_X86_REG_EIP) == NL.MODAL_POINT
    assert e.r32(NL.G_NETWIN_ACTIVE) == 1
    ebp = e.reg(IE.UC_X86_REG_EBP)
    assert ebp == entry_esp - 8 and e.reg(IE.UC_X86_REG_EBX) == NL.NETWIN
    assert (e.r32(ebp), e.r32(ebp + 4), e.r32(ebp + 8)) == (CALLER["ebp"], thunk + 20, IE.SENT)
    saved = ebp - frame                                            # push ebx; push edi; ... push esi (popped at 0x482D6D)
    assert (e.r32(saved - 4), e.r32(saved - 8), e.r32(saved - 12)) == (CALLER["ebx"], CALLER["edi"], CALLER["esi"])
    result = 0x13572468
    e.w32(NL.NETWIN + RESULT, result)
    e.uc.reg_write(IE.UC_X86_REG_ESP, saved - 12)                   # the builder's own depth at its last block
    e.uc.reg_write(IE.UC_X86_REG_ESI, 0)                            # == [SESSION_BUSY]: its normal-path branch
    e.uc.reg_write(IE.UC_X86_REG_EAX, 0xDEADBEEF)
    e.uc.emu_start(TEARDOWN_TAIL, IE.SENT, count=1000)
    assert e.reg(IE.UC_X86_REG_EIP) == IE.SENT
    assert e.r32(NL.G_NETWIN_ACTIVE) == 0
    assert e.reg(IE.UC_X86_REG_EAX) == result
    assert _after(e) == CALLER
    assert e.reg(IE.UC_X86_REG_ESP) == entry_esp + 4
    # the early-out: the real code end to end
    _arm(lb, g)
    e.w32(SESSION_BUSY, 1)
    try:
        assert e.call(NL.SETUP_LOBBY, ecx=NL.NETWIN, regs={**_caller_regs(), IE.UC_X86_REG_EAX: 0xDEADBEEF},
                      count=1_000_000) == 0
    finally:
        e.w32(SESSION_BUSY, 0)
    assert e.reg(IE.UC_X86_REG_EIP) == IE.SENT and not lb.inits
    assert e.r32(NL.G_NETWIN_ACTIVE) == 0
    assert _after(e) == CALLER
    assert e.reg(IE.UC_X86_REG_ESP) == entry_esp + 4
