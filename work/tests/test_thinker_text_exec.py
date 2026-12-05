r"""thinkertext.cpp EXECUTED against the official thinker.dll 5.6, in init.cpp's call order.

The defect this pins (fixed in ef8fa24): the base-screen font chain (thinkercompat.cpp, InstallThinkerCompat) asks
ThinkerTextWillPlace() BEFORE InstallThinkerText() runs. The shared check built each call-site's pointer address from
the global g_base, still null at that moment, so the first answer was false and Thinker's satellite lines drew in the
native font while thinkertext still re-anchored them. Every other test of this file is a source-text grep; this one
runs the code.

tests\thinkertext_selftest.cpp compiles thinkertext.cpp itself (one translation unit) with stubs for ThinkerLoaded /
ThinkerRange / ThinkerOnPin / UimodLog / PsSphereWouldBePop, maps thinker.dll with DONT_RESOLVE_DLL_REFERENCES (no
DllMain; its preferred range reserved first, so it is relocated), and hands that mapping out as Thinker's range. The
exe is copied with its DYNAMIC_BASE bit cleared, so it loads at 0x400000 and At(va) == va: Thinker's two pointers hold
the engine writers' absolute VAs (0x5DCEA0 / 0x5DD3B0) and pass the check on the DLL's own bytes. CheckText compares
those values only; no engine address is dereferenced.

One build per run (cpp_harness's cache), two exe runs (on the pin / off it). Skips without the VS x86 toolchain or the
pinned DLL (refs\thinker-release\<tag>, or SMACX_THINKER_DLL; a failure under LONGEVITY_REQUIRE_E2E).
"""
from __future__ import annotations

import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "scripts"))
sys.path.insert(0, str(ROOT / "work" / "tests"))
import cpp_harness  # noqa: E402
import thinker_overlap as T  # noqa: E402

SELFTEST = ROOT / "work" / "tests" / "thinkertext_selftest.cpp"
ENGINE_WRITE_L3, ENGINE_WRITE_RIGHT_L5 = 0x5DCEA0, 0x5DD3B0   # what Thinker's two pointers hold (thinkertext.cpp kVA_*)
DYNAMIC_BASE = 0x0040

@pytest.fixture(scope="module", autouse=True)
def _toolchain():
    """No toolchain: a skip, and a failure under LONGEVITY_REQUIRE_E2E."""
    import os
    if not cpp_harness.have_toolchain():
        msg = "Visual Studio x86 toolchain not available"
        if os.environ.get("LONGEVITY_REQUIRE_E2E"):
            pytest.fail(msg + " -- LONGEVITY_REQUIRE_E2E is set, so this is a failure, not a skip.")
        pytest.skip(msg)


def _fixed_base_copy(exe: Path, dest: Path) -> Path:
    """`exe` copied to `dest` with IMAGE_DLLCHARACTERISTICS_DYNAMIC_BASE cleared: it then loads at its ImageBase,
    0x400000 (the selftest prints where it landed and the tests assert it). The shared build is never modified."""
    data = bytearray(exe.read_bytes())
    nt = struct.unpack_from("<I", data, 0x3C)[0]
    assert data[nt:nt + 4] == b"PE\0\0" and struct.unpack_from("<H", data, nt + 0x18)[0] == 0x10B, "a PE32 exe"
    assert struct.unpack_from("<I", data, nt + 0x18 + 0x1C)[0] == 0x400000, "the exe's ImageBase is 0x400000"
    off = nt + 0x18 + 0x46                                   # OptionalHeader.DllCharacteristics
    struct.pack_into("<H", data, off, struct.unpack_from("<H", data, off)[0] & ~DYNAMIC_BASE)
    dest.write_bytes(bytes(data))
    return dest


@pytest.fixture(scope="module")
def dll(need_local) -> Path:
    return need_local(T.pinned_thinker_dll(), "the pinned Thinker release (refs/thinker-release, or SMACX_THINKER_DLL)")


@pytest.fixture(scope="module")
def selftest(dll, tmp_path_factory) -> Path:
    built = cpp_harness.build(SELFTEST, "thinkertext_selftest_", "/std:c++17")
    return _fixed_base_copy(built, tmp_path_factory.mktemp("thinkertext") / "thinkertext_selftest.exe")


def _run(exe: Path, dll: Path, mode: str) -> dict:
    p = subprocess.run([str(exe), str(dll), mode], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, f"selftest setup failed (exit {p.returncode}):\n{p.stdout}{p.stderr}"
    facts, logs, order = {}, [], []
    for line in p.stdout.splitlines():
        if line.startswith("LOG "):
            logs.append(line[4:])
            order.append(("LOG", line[4:]))
        elif "=" in line:
            k, v = line.split("=", 1)
            facts[k] = int(v, 0) if v[:1].isdigit() else v
            order.append((k, v))
    assert facts.get("done") == 1, f"the selftest did not finish:\n{p.stdout}{p.stderr}"
    facts["logs"], facts["order"], facts["stdout"] = logs, order, p.stdout
    return facts


def _install_logs(r: dict) -> list[str]:
    """The UimodLog lines printed between install=begin and install=end."""
    keys = [k for k, _ in r["order"]]
    a, b = keys.index("install"), len(keys) - 1 - keys[::-1].index("install")
    return [v for k, v in r["order"][a + 1:b] if k == "LOG"]


@pytest.fixture(scope="module")
def on_pin(selftest, dll) -> dict:
    return _run(selftest, dll, "onpin")


@pytest.fixture(scope="module")
def off_pin(selftest, dll) -> dict:
    return _run(selftest, dll, "offpin")


def test_the_rig_reproduces_the_in_game_view(on_pin):
    """The preconditions the other assertions stand on: the exe at 0x400000 (At(va) == va), the DLL mapped away from
    its preferred base (relocated, as ASLR maps it in game), still holding the engine writers, g_base null at the
    first ask (InstallThinkerText has not run)."""
    r = on_pin
    assert r["exe_base"] == 0x400000, r["stdout"]
    assert r["dll_base"] != r["preferred_base"], "thinker.dll was not relocated"
    assert (r["slot3_before"], r["slot5_before"]) == (ENGINE_WRITE_L3, ENGINE_WRITE_RIGHT_L5), r["stdout"]
    assert r["g_base_before"] == 0


def test_will_place_is_true_before_the_install(on_pin):
    """(1) THE DEFECT: the font chain's question, asked before InstallThinkerText (init.cpp order). With the old
    IsCallThrough reading the null g_base this was 0. Read-only: it logs nothing and leaves g_base alone."""
    assert on_pin["will_before"] == 1, on_pin["stdout"]
    assert on_pin["will_before_logged"] == 0, on_pin["stdout"]


def test_install_wraps_both_pointers(on_pin):
    """(2) the install logs the re-anchor line with both pointers wrapped, raises no other complaint, sets g_base to the
    mapping, and the two pointer slots (+0x1181E4, +0x1181C8) now hold our wrappers -- inside this exe, not the engine."""
    r = on_pin
    logs = _install_logs(r)
    line = [s for s in logs if "base-screen text: 7 Thinker lines re-anchored" in s]
    assert len(line) == 1, logs
    assert "pointers write_l_3 wrapped/write_right_l_5 wrapped" in line[0] and "PARTIALLY" not in line[0], line[0]
    assert logs == line, f"unexpected install log lines: {logs}"   # no bad-bytes / label_pop_size / other-build line
    assert r["g_base_after"] == r["dll_base"]
    assert r["slot3_after"] == r["wrap3"] and r["slot5_after"] == r["wrap5"], r["stdout"]
    assert r["wrap3"] != r["wrap5"]
    for w in (r["wrap3"], r["wrap5"]):
        assert r["exe_base"] <= w < r["exe_end"], f"0x{w:X} is not in the selftest exe"
        assert w not in (ENGINE_WRITE_L3, ENGINE_WRITE_RIGHT_L5)


def test_will_place_stays_true_after_the_install(on_pin):
    """(3) after the install the checks alone would fail (the pointers hold our wrappers now); the answer is what the
    install did."""
    assert on_pin["will_after"] == 1, on_pin["stdout"]


def test_off_the_pin_nothing_is_placed_or_written(off_pin):
    """(4) ThinkerOnPin() false (reduced mode): WillPlace is false before and after, the install logs the off-pin line
    only, and neither pointer is touched."""
    r = off_pin
    assert r["on_pin"] == 0
    assert r["will_before"] == 0 and r["will_after"] == 0, r["stdout"]
    logs = _install_logs(r)
    assert len(logs) == 1 and "not the supported Thinker Mod build" in logs[0], logs
    assert (r["slot3_after"], r["slot5_after"]) == (ENGINE_WRITE_L3, ENGINE_WRITE_RIGHT_L5), r["stdout"]
    assert r["g_base_after"] == 0
