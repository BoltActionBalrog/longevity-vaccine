"""The combat console's box rects on the REAL image, entered at BattleWin_init's own ENTRY (2026-11-24).

Every caller enters BattleWin_init 0x4219E0 there -- the engine's system_init @0x58F1DB and Thinker 5.6's own
system_init (game.cpp), which calls it itself.  The bake's entry is `push t_cmb_init; ret`: the function runs through
t_cmb_tramp, then the rects are recomputed with the scaled insets (law scaling_laws.battlewin_rects).

On the real image (mirror_pairs_emu.Rig: the real MainWin_build at each screen writes the seeds D80 / DC0, g from the
image's own thunk_ensure_scale), then the real BattleWin_init on the real BattleWin static 0x6EEED8:
  * the bake at 3840x2160 (g 40), 1920x1080 (g 22), 1024x768 (g 16): the four box rects == the law on the seeds the
    build left; the function body ran exactly once (its resume point after the displaced head);
  * 1024x768 is the native no-op: the bake's rects (+0x30..+0x9C) == the pristine image's;
  * the unbracketed function (the trampoline entered directly -- what a caller reached before the re-home when the
    call-site thunk did not run, i.e. under Thinker 5.6) keeps the native insets at g > 16: the defect, kept visible.
Measured during the re-home (scratch, not a test): the bake's BattleWin bytes 0..0x600 after the entry path equal the
previous bake's (a2df956d) after its call-site thunk, at all three screens.

COST: ~13 s serial (6 items, measured 2026-11-24).  Each image's rig (the council harness's; one boot serves every
screen) is booted on first use and kept for the module (~1.4 s): only the chunk that holds
test_native_at_1024_is_pristine boots the pristine image.  An item then builds its screen if the rig is not on it
(~1 s at 1024x768 or 1920x1080, ~2.5 s at 3840x2160) and runs BattleWin_init (~0.1 s).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
pytest.importorskip("unicorn")
pytest.importorskip("numpy")

import scaling_laws as SL  # noqa: E402

BW = 0x6EEED8
BW_INIT = 0x4219E0
BW_INIT_RESUME = 0x4219E9
SEED_D80, SEED_DC0 = 0x7AF5A0, 0x7AF5E0
SCREENS = {(3840, 2160): 40, (1920, 1080): 22, (1024, 768): 16}


class _Rigs(dict):
    """Each image's rig booted on first use and kept for the module: a chunk without the pristine comparison never
    boots the pristine image."""

    def __init__(self, exes):
        super().__init__()
        self.exes = exes
        self.sym = None

    def __missing__(self, name):
        import mirror_pairs_emu as MPE
        if self.sym is None:
            self.sym = MPE.symtab()
        rig = self[name] = MPE.Rig(self.exes[name], self.sym)
        return rig


@pytest.fixture(scope="module")
def rigs(baked_exe, bak_path):
    return _Rigs({"new": baked_exe, "pristine": bak_path})


def _init(rig, w, h, start=BW_INIT):
    import image_emu as IE
    e = rig.e
    if rig.screen_wh != (w, h):
        rig.screen(w, h)
    hits = []
    e.observe(BW_INIT_RESUME, lambda e_: hits.append(e_.reg(IE.UC_X86_REG_ECX)))
    e.uc.mem_write(BW + 0x30, bytes(0x70))
    e.call(start, ecx=BW, count=50_000_000)
    assert e.reg(IE.UC_X86_REG_EIP) == IE.SENT, f"BattleWin_init did not return (eip {e.reg(IE.UC_X86_REG_EIP):#x})"
    d80 = tuple(e.s32(SEED_D80 + 4 * i) for i in range(4))
    dc0 = tuple(e.s32(SEED_DC0 + 4 * i) for i in range(4))
    rects = tuple(tuple(e.s32(BW + o + 4 * k) for k in range(4)) for o in range(0x30, 0xA0, 0x10))
    return rig.g, d80, dc0, rects, hits


@pytest.mark.parametrize("res", sorted(SCREENS), ids=[f"{w}x{h}" for w, h in sorted(SCREENS)])
def test_entry_bracket_rects_are_the_law(rigs, res):
    g, d80, dc0, rects, hits = _init(rigs["new"], *res)
    assert g == SCREENS[res]
    assert rects[:4] == SL.battlewin_rects(d80, dc0, g)
    assert len(hits) == 1 and hits[0] == BW, "the function body ran once, with this = BattleWin"


def test_native_at_1024_is_pristine(rigs):
    new = _init(rigs["new"], 1024, 768)
    pri = _init(rigs["pristine"], 1024, 768)
    assert new[0] == 16 and new[1:4] == pri[1:4]


@pytest.mark.parametrize("res", [(3840, 2160), (1920, 1080)], ids=["3840x2160", "1920x1080"])
def test_unbracketed_function_keeps_the_native_insets(rigs, res):
    rig = rigs["new"]
    g, d80, dc0, rects, _hits = _init(rig, *res, start=rig.sym["t_cmb_tramp"])
    assert g > 16
    native = SL.battlewin_rects(d80, dc0, 16)            # the engine's own 4 / 3 on the scaled seeds
    assert rects[:4] == native != SL.battlewin_rects(d80, dc0, g)
