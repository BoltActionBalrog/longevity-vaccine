r"""comdlg.cpp EXECUTED around the engine's own file-dialog wrappers (the 2026-11-26 Save-dialog-behind-the-game fix).

The defect: in Fullscreen the Windows Save / Open dialog (asked for by save_game when the map window is not visible,
by load_game with WindowsFileBox=1, by the editor's map save always) opened BEHIND the topmost game -- the engine's
wrappers 0x634C30 / 0x634CF0 pass hwndOwner = NULL -- and the game sat in its modal loop. comdlg.cpp wraps the two
comdlg32 import slots: the safety layer holds nothing while a dialog is open, an unowned dialog gets the game window
as its owner, and one diagnostic line names the engine path and the three conditions save_game decides by.

tests\comdlg_selftest.cpp compiles comdlg.cpp with stubs for the safety layer, the map chain and the log, loads at
0x400000 (DYNAMIC_BASE cleared), maps the engine's REAL wrapper bytes (from the clean exe) at 0x634C30, puts a
`call <wrapper> ; ret` at each engine call site, and fakes the dialog in PRACX's place. So the frame offset to the
wrapper's caller, the owner handling and the restore on OK / Cancel / an SEH exception all run for real. One build per
run (cpp_harness's cache), a few exe runs, each showing a 200x100 window for a moment (never activated): skipped under
LV_NO_WINDOW_TESTS=1 (no_window.py). The checks of the engine's bytes and of the source run either way.
"""
from __future__ import annotations

import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "tests"))

import cpp_harness  # noqa: E402
import no_window  # noqa: E402

SELFTEST = ROOT / "work" / "tests" / "comdlg_selftest.cpp"
SRC = ROOT / "src" / "uimod" / "src"
DYNAMIC_BASE = 0x0040
WRAPPERS = (0x634C30, 0x180)        # both wrappers, 0x634C30..0x634DB0
pytestmark = pytest.mark.skipif(not cpp_harness.have_toolchain(), reason="Visual Studio x86 toolchain not available")


def _fixed_base_copy(exe: Path, dest: Path) -> Path:
    data = bytearray(exe.read_bytes())
    nt = struct.unpack_from("<I", data, 0x3C)[0]
    assert data[nt:nt + 4] == b"PE\0\0" and struct.unpack_from("<I", data, nt + 0x18 + 0x1C)[0] == 0x400000
    off = nt + 0x18 + 0x46
    struct.pack_into("<H", data, off, struct.unpack_from("<H", data, off)[0] & ~DYNAMIC_BASE)
    dest.write_bytes(bytes(data))
    return dest


@pytest.fixture(scope="module")
def setup(bak_path, tmp_path_factory):
    no_window.skip_if_on("shows a small window, minimises and hides it")
    import pefile
    d = tmp_path_factory.mktemp("comdlg")
    pe = pefile.PE(str(bak_path), fast_load=True)
    va, n = WRAPPERS
    blob = d / "wrappers.bin"
    blob.write_bytes(pe.get_memory_mapped_image()[va - 0x400000:va - 0x400000 + n])
    ini = d / "prefs.ini"
    ini.write_text("[Alpha Centauri]\r\nWindowsFileBox=0\r\n", encoding="ascii")
    exe = _fixed_base_copy(cpp_harness.build(SELFTEST, "comdlg_selftest_", "/std:c++17"), d / "comdlg_selftest.exe")
    return exe, blob, ini


def _run(setup, *extra, debuglog=True) -> dict:
    no_window.skip_if_on("shows a small window, minimises and hides it")     # (setup asked too: asked where it starts)
    exe, blob, ini = setup
    env = {**os.environ, "UIMOD_TEST_DEBUGLOG": "1" if debuglog else "0"}
    p = subprocess.run([str(exe), str(blob), str(ini), *extra], capture_output=True, text=True, timeout=60, env=env)
    assert p.returncode == 0, f"selftest setup failed (exit {p.returncode}):\n{p.stdout}{p.stderr}"
    facts, logs = {}, []
    for line in p.stdout.splitlines():
        if line.startswith("LOG "):
            logs.append(line[4:])
        elif "=" in line:
            k, v = line.split("=", 1)
            facts[k] = int(v, 0) if v[:1].isdigit() else v
    assert facts.get("done") == 1, f"the selftest did not finish:\n{p.stdout}{p.stderr}"
    facts["logs"] = logs
    return facts


@pytest.fixture(scope="module")
def run(setup) -> dict:
    return _run(setup)


def _dlg_lines(run):
    return [x for x in run["logs"] if x.startswith("[uimod] comdlg: the Windows ")]


def test_loaded_at_the_image_base_and_wrapped_around_the_slot(run):
    assert run["base"] == 0x400000
    assert run["slot_save_ours"] == 1 and run["slot_open_ours"] == 1
    assert run["prev_save_fake"] == 1, "the wrapper chains whatever the slot held (PRACX's wrapper under PRACX)"
    assert run["frame_save"] == 1 and run["frame_open"] == 1, "the engine's wrapper bytes are the measured ones"
    inst = [x for x in run["logs"] if x.startswith("[uimod] comdlg: Windows file dialogs open in front")]
    assert len(inst) == 1 and "Save wrapped, Open wrapped" in inst[0] and "frames ok/ok" in inst[0], inst


@pytest.mark.parametrize("case,open_", [("save", 0), ("mapsave", 0), ("load", 1), ("unlisted", 0)])
def test_a_dialog_is_owned_by_the_game_and_the_safety_layer_told_first(run, case, open_):
    r = {k.split(".", 1)[1]: v for k, v in run.items() if isinstance(k, str) and k.startswith(case + ".")}
    assert r["how"] == 1 and r["ret_is_obj"] == 1, r            # the engine wrapper's own result: OK -> its object
    assert r["calls"] == 1 and r["open"] == open_, r
    assert r["begins"] == 1 and r["ends"] == 1 and r["end_arg"] == 1 and r["depth_after"] == 0, r
    assert r["depth_seen"] == 1, "Begin ran before the dialog"
    assert r["owner_seen"] == "game", "an unowned dialog gets the game window as its owner"


def test_the_diagnostic_names_the_engine_path(run):
    lines = _dlg_lines(run)
    assert "the Windows Save dialog, asked for by save_game (005AA1D5)" in lines[0], lines[0]
    assert "asked for by the scenario editor's map save (save_map 0x5ABB90) (005ABC45)" in lines[1], lines[1]
    assert "the Windows Open dialog, asked for by load_game (005AACDE)" in lines[2], lines[2]
    assert "asked for by an unlisted caller of 00634C30 (005A8005)" in lines[3], lines[3]
    for x in lines[:4]:
        assert "map window visible=0, GameHalted=0, WindowsFileBox=0 (raw '0')" in x and "map chain: STUBCHAIN" in x, x
        assert "owner set to the game window" in x, x
    # each path with the rule IT took the Windows dialog by (audit 2026-11-26: the Open line quoted save_game's)
    assert "(save_game uses the game's own dialog only with map visible=1, GameHalted=0, WindowsFileBox=0)" in lines[0]
    assert "(the map save always uses the Windows dialog)" in lines[1]
    assert "(load_game uses the game's own dialog only with WindowsFileBox=0)" in lines[2]
    assert "(an engine path this module does not know)" in lines[3]


def test_the_diagnostic_reads_the_conditions_live(run):
    halted = _dlg_lines(run)[6]
    assert "map window visible=1, GameHalted=1, WindowsFileBox=0" in halted, halted


@pytest.mark.parametrize("case,how,ret", [("cancel", 1, 0), ("raise", 2, None)])
def test_cancel_and_an_exception_still_end_the_dialog(run, case, how, ret):
    r = {k.split(".", 1)[1]: v for k, v in run.items() if isinstance(k, str) and k.startswith(case + ".")}
    assert r["how"] == how, r
    if ret is not None:
        assert r["ret_is_obj"] == ret, "Cancel: the engine wrapper returns 0"
    assert r["begins"] == 1 and r["ends"] == 1 and r["depth_after"] == 0, r


def test_no_begin_no_end_effect(run):
    r = {k.split(".", 1)[1]: v for k, v in run.items() if isinstance(k, str) and k.startswith("notbegun.")}
    assert r["ends"] == 1 and r["end_arg"] == 0, "End(false): the matching no-op"


@pytest.mark.parametrize("case", ["minimised", "hidden"])
def test_a_minimised_or_hidden_game_does_not_own_the_dialog(run, case):
    """An owned window is hidden with a minimised owner: the dialog is left unowned then."""
    assert run["iconic"] == 1
    r = {k.split(".", 1)[1]: v for k, v in run.items() if isinstance(k, str) and k.startswith(case + ".")}
    assert r["owner_seen"] == "null" and r["ends"] == 1, r


def test_the_owner_is_put_back_and_a_preset_one_left_alone(run):
    assert run["direct_null.owner_seen"] == "game" and run["direct_null.owner_after"] == "unchanged"
    assert run["direct_raise.how"] == 2 and run["direct_raise.owner_after"] == "unchanged", \
        "an exception still puts the field back (__finally)"
    assert run["direct_preset.owner_seen"] == "preset" and run["direct_preset.owner_after"] == "unchanged"
    assert run["direct_null.depth_after"] == 0 and run["direct_raise.depth_after"] == 0
    direct = _dlg_lines(run)[12]
    assert "asked for by 00" in direct and "unlisted" not in direct, "a call not from an engine wrapper: no frame read"


def test_the_diagnostic_is_rate_limited(run):
    lines = _dlg_lines(run)
    assert len(lines) == 32 and lines[-1].endswith("(last comdlg line this run)"), len(lines)


def test_a_slot_that_holds_no_code_is_left_alone(setup):
    r = _run(setup, "badslot")
    assert r["slot_save_ours"] == 0 and r["slot_open_ours"] == 1
    inst = [x for x in r["logs"] if x.startswith("[uimod] comdlg: Windows file dialogs open in front")]
    assert "Save NOT wrapped, Open wrapped" in inst[0], inst


# ---- the engine facts the module relies on (the clean exe) ---------------------------------------------------------

@pytest.fixture(scope="module")
def exe_img(bak_path):
    import pefile
    pe = pefile.PE(str(bak_path))
    return pe, bytes(pe.get_memory_mapped_image())


def _rd(img, va, n):
    return img[va - 0x400000:va - 0x400000 + n]


def test_the_slots_are_the_only_comdlg32_imports(exe_img):
    pe, _ = exe_img
    imps = {(e.dll.lower(), i.name): i.address for e in pe.DIRECTORY_ENTRY_IMPORT for i in e.imports}
    comdlg = {k: v for k, v in imps.items() if k[0].startswith(b"comdlg32")}
    assert comdlg == {(b"comdlg32.dll", b"GetSaveFileNameA"): 0x669394, (b"comdlg32.dll", b"GetOpenFileNameA"): 0x669398}


def test_the_thunks_and_the_only_callers(exe_img):
    import re
    _, img = exe_img
    assert _rd(img, 0x6501F6, 6) == b"\xff\x25" + struct.pack("<I", 0x669394)
    assert _rd(img, 0x6501FC, 6) == b"\xff\x25" + struct.pack("<I", 0x669398)

    def callers(tgt):
        return {0x400000 + m.start() for m in re.finditer(rb"\xe8", img)
                if m.start() + 5 <= len(img) and 0x400000 + m.start() + 5 + struct.unpack_from("<i", img, m.start() + 1)[0] == tgt}
    assert {c for c in callers(0x6501F6) if 0x401000 <= c < 0x669000} == {0x634CDC}
    assert {c for c in callers(0x6501FC) if 0x401000 <= c < 0x669000} == {0x634D9C}
    assert callers(0x634C30) == {0x5AA1D0, 0x5ABC40}, "save_game and the editor's map save"
    assert callers(0x634CF0) == {0x5AACD9}, "load_game"
    src = (SRC / "comdlg.cpp").read_text(encoding="utf-8")
    for ret in (0x5AA1D5, 0x5ABC45, 0x5AACDE):
        assert f"0x{ret:X}" in src


def test_the_engine_passes_no_owner_and_the_frame_offset(exe_img):
    """hwndOwner (OPENFILENAMEA +4) is stored from ebx = 0; and at the call the wrapper has moved esp by
    sub 0x4C + three pushes + the argument: its return address is 0x60 above ours."""
    from capstone import CS_ARCH_X86, CS_MODE_32, Cs
    _, img = exe_img
    md = Cs(CS_ARCH_X86, CS_MODE_32)
    for fn, call in ((0x634C30, 0x634CDC), (0x634CF0, 0x634D9C)):
        delta, ebx0, owner0 = 0, False, False
        for ins in md.disasm(_rd(img, fn, call + 5 - fn), fn):
            if ins.address == call:
                assert ins.mnemonic == "call"
                break
            m, o = ins.mnemonic, ins.op_str
            if m == "push":
                delta += 4
            elif m == "pop":
                delta -= 4
            elif m == "sub" and o.startswith("esp, "):
                delta += int(o.split(", ")[1], 0)
            elif m == "add" and o.startswith("esp, "):
                delta -= int(o.split(", ")[1], 0)
            if m == "xor" and o == "ebx, ebx":
                ebx0 = True
            # the struct is at esp+0xC before the arg push: lStructSize there, hwndOwner at +0x10
            if m == "mov" and o == "dword ptr [esp + 0x10], ebx" and ebx0:
                owner0 = True
        assert delta + 4 == 0x60, hex(delta)
        assert owner0, f"0x{fn:X}: hwndOwner = 0"
    src = (SRC / "comdlg.cpp").read_text(encoding="utf-8")
    assert "constexpr uint32_t kOuterRetOfs = 0x60;" in src


def test_save_game_branch_is_what_the_diagnostic_says(exe_img):
    """save_game 0x5AA196..: Win_is_visible(map window) && !GameHalted && !WindowsFileBox -> the game's FileDlg."""
    _, img = exe_img
    assert _rd(img, 0x5AA196, 6) == b"\x8b\x0d" + struct.pack("<I", 0x9156B0)       # mov ecx,[MapWin_g]
    assert _rd(img, 0x5AA19F, 9) == b"\x8b\x49\x04\x81\xc1" + struct.pack("<I", 0x9156B0)
    assert _rd(img, 0x5AA1A8, 1) == b"\xe8"
    assert 0x5AA1A8 + 5 + struct.unpack_from("<i", img, 0x5AA1A9 - 0x400000)[0] == 0x5F7E90   # Win_is_visible
    assert _rd(img, 0x5AA1B1, 6) == b"\x39\x1d" + struct.pack("<I", 0x68F21C)       # cmp [GameHalted],ebx
    assert _rd(img, 0x5AA17E, 5) == b"\x68" + struct.pack("<I", 0x690DEC)            # push "WindowsFileBox"
    assert _rd(img, 0x690DEC, 15) == b"WindowsFileBox\0"


def test_pracx_wraps_the_same_slots(need_local):
    """Our wrapper chains PRACX's (installed before ours): PRACX's API table names these two slots for SMACX."""
    src = need_local(ROOT / "refs" / "pracx" / "shared" / "pracx.cpp", "the PRACX source (refs/pracx)").read_text(
        encoding="utf-8", errors="replace")
    assert "{ _cx(0x0068B3D0, 0x00669398), PRACXGetOpenFileName, (void**)&pfncGetOpenFileName }" in src
    assert "{ _cx(0x0068B3D4, 0x00669394), PRACXGetSaveFileName, (void**)&pfncGetSaveFileName }" in src


def test_init_installs_after_vidmode():
    init = (SRC / "init.cpp").read_text(encoding="utf-8")
    assert init.index("InstallVidMode(pracx);") < init.index("InstallComDlg();") < init.index("InstallMapVisDiag();")


def test_the_pref_is_read_as_vanilla_reads_it(setup, tmp_path):
    """String + atoi, with the raw text beside it: "0x1" is 0 to vanilla's prefs_get_2 (Thinker 5.6's
    GetPrivateProfileIntA would say 1 -- the raw text shows which). Audit round 2 (minor): only "0" was tested."""
    exe, blob, _ = setup
    ini = tmp_path / "prefs.ini"
    ini.write_text("[Alpha Centauri]\r\nWindowsFileBox=0x1\r\n", encoding="ascii")
    r = _run((exe, blob, ini))
    first = _dlg_lines(r)[0]
    assert "WindowsFileBox=0 (raw '0x1')" in first, first


def test_debuglog_off_the_dialogs_are_still_fixed_and_no_dialog_line_is_written(setup):
    """[UIMod] DebugLog off (a player's build, uimodlog.h): the per-dialog diagnostic is a development line; the
    dialogs are owned by the game as before, and the install line is a player's."""
    off = _run(setup, debuglog=False)
    assert _dlg_lines(off) == []
    on = _run(setup)
    assert _dlg_lines(on), "the same run writes them with DebugLog on"
    assert {k: v for k, v in off.items() if k != "logs"} == {k: v for k, v in on.items() if k != "logs"}
    assert [x for x in off["logs"] if x.startswith("[uimod] comdlg: Windows file dialogs open in front")]
