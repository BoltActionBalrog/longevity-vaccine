"""CHOOSE YOUR FACTIONS, built by Thinker 5.6.2's own code, on the baked image: the GEOMETRY, per g, against the law.

Owner ruling P2: under Thinker the picker ends fully and consistently scaled, the SAME values as the shipped
(engine-built) picker; P4: the two paths never both scale. Nothing here is a model of either build:

  * `vanilla`  -- the PRISTINE PRACX image's FactionPickWin_build: the native picker, measured (every rect the
    engine's GraphicWin_init / BaseButton_init / Dialog_init_3 / ListBox_attach received). thinker_pick_emu.NATIVE
    is that measurement written down, and one test here re-measures it on every run; every expectation is
    scaling_laws applied to it, element by element (thinker_pick_emu.expected).
  * engine path -- the baked image's FactionPickWin_build (our build-side sites): the shipped picker.
  * Thinker path -- the pinned thinker.dll's PickWin_init bytes, mapped beside the baked image (thinker_pick_emu.py,
    which lists what is not the real process: no DllMain, no Thinker run-time patches, Python CRT).

One test per g (the study's 14 scaled values and g = 16): Thinker build -> Thinker's list rebuild
(PickWin_on_button_clicked 0x102) -> Thinker's dropdown (a drop arrow's click, as far as Menu_run's body) -> engine
build on the same image -> the engine's dropdown. It asserts: every element == law(vanilla); Thinker path == engine
path; the dropdown's font and margins are swapped once, the same on both paths, and restored; the latch / build
flag / active flag end as the wrappers promise. Two more run the builds in the OPPOSITE order.

NOT here: pixels. The picker's paint, its guard bands and the pixel comparison of the two builds are
test_thinker_picker_paint.py, which the pre-commit sweep does not select (no "scaling" in its names; the full suite
runs it). So that these tests do not pay for a paint nobody looks at, the shared image carries a harness gate on
FactionPickWin_redraw (thinker_pick_emu.TPicker._paint_gate): a build's own first paint returns at once. The
paint module builds with the gate open and shows the build is the same build.
NOT emulated: Menu_run's own body (a modal message loop). The image is booted with that body replaced by
`return -1` at 0x59D256 -- past the entry site under test -- and the state it would run in is read there.

ONE BOOT PER WORKER. Every test takes the `picker` fixture: the process's one booted image, RESTORED to its
post-boot state (thinker_pick_emu.Snapshot: all mapped memory, the CPU context, the emulator's Python tables).
No test can see another's state; test_scaling_shared_image_restore_is_complete proves the restore itself.

COST (py timing_report.py): ~3 s for a worker's boot, then 2..4 s per g (Thinker's build parses the faction files
through Python CRT stubs and makes 16 buttons); ~65 s serial for the module, the longest test ~10 s (the restore
proof, which paints once). It splits per test: every xdist chunk pays one boot.
"""
from __future__ import annotations

import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import scaling_laws as SL  # noqa: E402

pytest.importorskip("unicorn", reason="unicorn absent")

from unicorn.x86_const import UC_X86_REG_ECX  # noqa: E402

import thinker_overlap as TO  # noqa: E402
import thinker_pick_emu as T  # noqa: E402
from thinker_pick_emu import diff, dropdown, expected  # noqa: E402

G_SWEEP = (16, 17, 18, 20, 22, 24, 25, 26, 28, 30, 32, 34, 36, 37, 40)
DROP = SL.FACTION_DROP_ID0 + 2          # the drop arrow the dropdown tests click
LIST_KEYS = ("list_rect", "list_window", "attach", "pitch", "gap", "list_field")


@pytest.fixture(scope="session")
def dll(need_local) -> str:
    return str(need_local(TO.pinned_thinker_dll(), "the pinned Thinker release (refs/thinker-release, or SMACX_THINKER_DLL)"))


@pytest.fixture(scope="module", autouse=True)
def _free_the_shared_image():
    yield
    T.release()


@pytest.fixture
def picker(baked_exe, dll) -> T.TPicker:
    """The worker's shared image, restored to its post-boot state."""
    return T.shared_picker(baked_exe, dll)


def flags(p) -> tuple:
    return (p.e.r32(T.G_TPW), p.e.r32(T.G_BUILD), p.e.r32(T.G_ACTIVE))


def thinker_dropdown(p, g) -> dict:
    """PickWin_on_button_clicked(a drop arrow) -> PopMenu_exec = the engine's Menu_run, through t_tpw_menu."""
    d = dropdown(p, lambda: p.click(DROP), busy=1)       # through thunk_faction_submenu, once, the wrapper's bracket up
    assert d["margins"] == SL.faction_menu_margins(g, *d["native"][1:])
    assert (d["font"] != d["native"][0]) == (g > SL.NATIVE_G), "the menu font is swapped above g = 16 only"
    return d


def engine_dropdown(p, like: dict) -> dict:
    """FactionPickWin_on_command(a drop arrow): the engine site's own thunk_faction_submenu bracket."""
    d = dropdown(p, lambda: T.engine_drop(p), busy=0)    # the engine's own site: its bracket, not the wrapper's
    assert (d["font"], d["margins"], d["native"]) == (like["font"], like["margins"], like["native"]), "one dropdown"
    return d


def test_scaling_vanilla_picker_is_the_native_table(bak_path):
    """NATIVE is the PRISTINE image's own picker, re-measured here; and the laws' constants are that picker."""
    v = T.TPicker(str(bak_path)).build_engine(16)
    assert {k: v[k] for k in T.NATIVE} == T.NATIVE
    assert v["gw_callers"] == [T.ENGINE_GWINIT_RET] and v["list_rect_arg"] == T.FPW + 0x86AC
    assert v["window"] == (SL.FACTION_PICKER_ORIGIN, SL.FACTION_PICKER_ORIGIN, 790, 300)
    assert v["list_rect"] == SL.FACTION_LIST_RECT and (v["pitch"], v["gap"]) == (SL.FACTION_LIST_PITCH, SL.FACTION_LIST_GAP)
    for n in range(7):
        assert v["buttons"][SL.FACTION_DROP_ID0 + n][:4] == SL.faction_drop_rect(n, 16)
    assert expected(16) == {k: T.NATIVE[k] for k in expected(16)}, "the law at g = 16 is the identity on vanilla"


def test_scaling_harness_addresses_are_the_assemblers(patches_path):
    """The addresses thinker_pick_emu observes at are the ones the wrappers were assembled against."""
    pytest.importorskip("keystone", reason="keystone absent")
    import apply_patches as ap
    import assemble_thinker_picker as ASM
    _sites, _groups, caves, symbols = ap.load_patches(patches_path)
    s2v = ap.build_symbol_table(symbols, caves)
    assert T.MENU_BODY == ASM.MENURUN_RESUME and T.ENGINE_GWINIT_RET == ASM.ENGINE_GWINIT_RET
    assert T.SUBMENU_RET == s2v["thunk_faction_submenu"] + ASM.SUBMENU_MENU_CALL + 5
    assert (T.G_TPW, T.G_TPW_MENU) == (s2v["g_tpw"], s2v["g_tpw_menu"])
    assert T.WRAPPERS == {n: va for n, va in s2v.items() if n.startswith("t_tpw_")}, "TPicker.ran counts at these"
    assert (T.G_BUILD, T.G_ACTIVE) == (s2v["g_faction_build_active"], s2v["g_faction_active"])
    assert T.G_MENU_FONT == s2v.get("g_menu_font", T.G_MENU_FONT)


@pytest.mark.parametrize("g", G_SWEEP)
def test_scaling_thinker_built_picker_is_the_shipped_picker(picker, g, fail_fast=False):
    """`fail_fast` is not a fixture and changes no assertion: a caller that expects a failure
    (test_thinker_picker_mutants.py runs this very function on an image with one wrapper job removed) asks for the
    geometry differences at the end of the step that found them instead of after all five steps."""
    p, e = picker, picker.e
    want = expected(g)
    bad = []

    def step():
        assert not (fail_fast and bad), f"g={g}:\n  " + "\n  ".join(bad)
    assert flags(p) == (0, 0, 0), "a restored image: no picker has been built"

    # ---- Thinker's own build, first on a fresh image (the latch starts clear) --------------------------------
    t = p.build_thinker(g)
    # every build-side entry wrapper ran on Thinker's own build: its 18 windows, its 16 buttons, the one list (the
    # list's attach is this harness's, as config_game's population; the rebuild below is Thinker's own). The accounts
    # of our build-side sites that are dead under Thinker name this test and ask exactly this
    # (test_faction_active_exit.DEAD_SINCE_THINKER_562).
    ran = (p.ran("t_tpw_gwinit"), p.ran("t_tpw_button"), p.ran("t_tpw_dlginit"), p.ran("t_tpw_attach"))
    assert ran == (18, 16, 1, 1), \
        ("Thinker's own build: 18 windows, 16 buttons, one list, each through its wrapper (no scroll bar, nothing else): "
         f"ran {ran}, the list rect the engine got {t.get('list_rect')}")
    assert p.ran("t_tpw_menu") == 0
    bad += [f"thinker {d}" for d in diff(want, t)]
    assert len(t["gw_callers"]) == 1 and t["gw_callers"][0] != T.ENGINE_GWINIT_RET
    assert flags(p) == (1, 0, 1), f"after Thinker's build: latch, build flag, picker active: want (1, 0, 1) got {flags(p)}"
    assert t["list_rect_arg"] == (0xA0D010 if g > 16 else T.FPW + 0x86AC)
    step()

    # ---- Thinker's list rebuild (a preset / dropdown choice): the same list again -----------------------------
    r = p.click(0x102)
    ran = (p.ran("t_tpw_dlginit"), p.ran("t_tpw_attach"), p.ran("t_tpw_button"))
    assert ran == (1, 1, 0), \
        ("Thinker's own rebuild_faction_list: Dialog_init_3 and ListBox_attach, once each, through the wrappers: "
         f"ran {ran}, the list rect the engine got {r.get('list_rect')}")
    bad += [f"rebuild {d}" for d in diff(want, r, LIST_KEYS)]
    assert not r["buttons"] and "window" not in r, "a rebuild makes no window and no button"
    assert flags(p) == (1, 0, 1)
    step()

    # ---- Thinker's dropdown ------------------------------------------------------------------------------------
    dt = thinker_dropdown(p, g)
    assert p.ran("t_tpw_menu") == 2, "Thinker's call of Menu_run, and thunk_faction_submenu's own call inside it"

    # ---- the engine's build on the same image: the shipped path, untouched by the wrappers -------------------
    s = p.build_engine(g)
    bad += [f"engine {d}" for d in diff(want, s)]
    assert s["gw_callers"] == [T.ENGINE_GWINIT_RET], "one GraphicWin_init on the picker: the build's own site"
    assert flags(p)[:2] == (0, 0), \
        (f"an engine-built picker clears the latch: latch, build flag: want (0, 0) got {flags(p)[:2]}, "
         f"the window the engine got {s['window']}")
    bad += [f"paths differ: {d}" for d in diff({k: t[k] for k in want}, s)]
    engine_dropdown(p, dt)
    assert p.ran("t_tpw_menu") == 1, "the engine's site: only thunk_faction_submenu's own call passes the wrapper"
    step()
    if g == 25:                                    # and back: the latch follows the builder, both ways
        t2 = p.build_thinker(g)
        bad += [f"thinker after engine {d}" for d in diff(want, t2)]
        assert flags(p)[:2] == (1, 0)
    if g == 22:                                    # ListBox_item never reads the pitch or the gap (hook placement)
        reads = p.reads_of(T.DLG + 0x44, T.DLG + 0x4C, lambda: [
            e.call(T.F.LISTBOX_ITEM, ecx=T.LB, args=(e.cstr(f"Faction {i}"), 8 + i), count=50_000_000) for i in range(7)])
        assert reads == []
    assert not bad, f"g={g}:\n  " + "\n  ".join(bad)


@pytest.mark.parametrize("g", (22, 40))
def test_scaling_engine_built_first_then_thinker(picker, g):
    """The OPPOSITE order on a fresh image -- the game without Thinker never sets the latch at all, and a picker
    Thinker builds after an engine one is the same picker. With the test above this is both orders, so neither
    result depends on what was built before it."""
    p = picker
    want = expected(g)
    s = p.build_engine(g)
    assert diff(want, s) == [] and s["gw_callers"] == [T.ENGINE_GWINIT_RET]
    assert flags(p)[:2] == (0, 0), "plain PRACX: the latch is never set"
    de = dropdown(p, lambda: T.engine_drop(p), busy=0)
    t = p.build_thinker(g)
    assert diff(want, t) == [] and flags(p) == (1, 0, 1)
    assert diff({k: s[k] for k in want}, t) == []
    dt = thinker_dropdown(p, g)
    assert (dt["font"], dt["margins"], dt["native"]) == (de["font"], de["margins"], de["native"])
    assert diff(want, p.click(0x102), LIST_KEYS) == []


def test_scaling_shared_image_restore_is_complete(picker, baked_exe, dll):
    """The shared boot's guarantee. After ANY use -- both builds at another g, a rebuild, a dropdown, a guarded
    paint (canvas planes relocated, hooks added) -- a restore puts back every mapped byte and every Python-side
    table, and the same build then leaves memory bit-identical to the first time.

    Three states of a use that no mapped byte and no attribute shows are part of it (each was missed once, or could
    be): a table only a CLOSURE holds (Thinker's open FILEs), a HOOK added after the snapshot, and CODE written after
    the snapshot (Unicorn runs its translated blocks, not the bytes)."""
    import assemble_thinker_picker as ASM
    p = picker
    snap = T.snapshot_of(p)
    clean = snap.memory_digest()
    assert snap.py_diff() == []
    files = T.closure_cell(p.e.api_tk_fopen, "files")      # map_thinker's FILE table: no attribute names it
    assert files == {} and all(v is not files for o in snap.objs for v in vars(o).values())
    first = p.build_thinker(25)
    after_first = snap.memory_digest()
    assert after_first != clean
    open_after_first = {fp: list(v) for fp, v in files.items()}
    assert open_after_first, "Thinker's build leaves a FILE open: the table is state a restore has to put back"
    assert [d for d in snap.py_diff() if d.startswith("closure ")] == ["closure map_thinker:files"]

    assert T.shared_picker(baked_exe, dll) is p
    assert snap.memory_digest() == clean and snap.py_diff() == [] and files == {}
    late = []
    p.e.observe(T.WRAPPERS["t_tpw_gwinit"], lambda e: late.append(e.reg(UC_X86_REG_ECX)))      # a hook, after the snapshot
    _id, attach, plain, _new = next(s for s in ASM.SITES if s[0] == "ListBox_attach.tpw_entry")
    p.patch(attach, bytes.fromhex(plain))                  # the entry loses its wrapper: code written after it has run
    p.build_engine(40)
    assert p.build_thinker(22)["pitch"] == SL.FACTION_LIST_PITCH != expected(22)["pitch"], "the late code runs"
    p.click(0x102)
    p.click(DROP)
    p.repaint()
    assert p.guards and snap.memory_digest() != clean
    assert late and files and p.code_writes and {"Uc hooks", "closure map_thinker:files"} <= set(snap.py_diff())

    assert T.shared_picker(baked_exe, dll) is p
    assert snap.memory_digest() == clean and snap.py_diff() == [] and not p.guards and not p.code_writes
    del late[:]
    assert p.build_thinker(25) == first, "the same build: the wrapper is back in the code that RUNS, not only in memory"
    assert late == [], "the late hook is gone"
    assert files == open_after_first, "and the FILE table is what the first build left"
    assert snap.memory_digest() == after_first, "the same build, bit for bit, whatever ran before the restore"
