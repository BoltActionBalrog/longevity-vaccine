r"""The DebugLog gate EXECUTED on the built uimod.dll (uimodlog.h; the source guard is test_log_gating.py): the shared
UimodDbgf and the module helpers that write a development line, run under Unicorn on test_netsync_exec.py's machine,
with init.cpp's flag set as the ini would set it.

  * DebugLog off: the helper returns having called nothing (no UimodLog: its first import) within a few
    instructions -- the CRT is linked in statically, so formatting would be thousands of instructions, not an import:
    the bound is what proves nothing was formatted. That is the "one flag check" a player's build pays;
  * DebugLog on: it goes on to format and write (the first import it reaches is one this harness does not model);
  * not read yet: the first call reads [UIMod] DebugLog from the ini (the fake answers it) and keeps the answer.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "tests"))

import test_artillery_101_exec as A  # noqa: E402
from test_netsync_exec import Net, nbuild  # noqa: E402,F401  (nbuild: the shared module fixture)

FMT = A.STRS + 0x100

HELPERS = [("init.obj", "UimodDbgf"), ("vidmode.obj", "Dbgf"), ("vidwatch.obj", "Dbg"), ("update.obj", "Dbg"),
           ("thinkercompat.obj", "Dbg")]


@pytest.fixture(scope="module")
def gsyms(nbuild):  # noqa: F811
    from pdbsyms import image_symbols
    out = {}
    for obj, name in HELPERS:
        out[(obj, name)] = image_symbols(A.PDB, A.DLL, "\\" + obj)[name]
    out["g_debugLog"] = image_symbols(A.PDB, A.DLL, "\\init.obj")["g_debugLog"]
    return out


def machine(nbuild, gsyms, flag):  # noqa: F811
    from unicorn import UC_HOOK_CODE
    g = Net(nbuild)
    g.w32(gsyms["g_debugLog"], flag & 0xFFFFFFFF)
    g.uc.mem_write(FMT, b"[uimod] test: %d\n\x00")
    base, img = nbuild[0][0], nbuild[0][1]
    g.steps = [0]
    g.uc.hook_add(UC_HOOK_CODE, lambda uc, a, s, _: g.steps.__setitem__(0, g.steps[0] + 1), begin=base,
                  end=base + len(img) - 1)
    return g


@pytest.mark.parametrize("obj,name", HELPERS)
def test_off_the_helper_returns_having_called_nothing(nbuild, gsyms, obj, name):  # noqa: F811
    g = machine(nbuild, gsyms, 0)
    g.syms[name] = gsyms[(obj, name)]
    g.call(name, FMT, 7)
    assert g.imports == [], f"{obj} {name} formatted or wrote with DebugLog off: {g.imports}"
    assert g.log == []
    assert g.steps[0] <= 40, f"{obj} {name}: {g.steps[0]} instructions with DebugLog off (more than a flag check)"


@pytest.mark.parametrize("obj,name", HELPERS)
def test_on_the_helper_formats_and_writes(nbuild, gsyms, obj, name):  # noqa: F811
    g = machine(nbuild, gsyms, 1)
    g.syms[name] = gsyms[(obj, name)]
    with pytest.raises(AssertionError, match="unexpected import call"):
        g.call(name, FMT, 7)
    assert g.imports, "it went past the flag"
    assert g.steps[0] > 200, f"{obj} {name}: only {g.steps[0]} instructions: it did not format the line"


@pytest.mark.parametrize("ini,writes", [(0, False), (1, True)])
def test_the_first_call_reads_the_ini_once(nbuild, gsyms, ini, writes):  # noqa: F811
    g = machine(nbuild, gsyms, -1)
    g.ini_debuglog = ini
    g.syms["UimodDbgf"] = gsyms[("init.obj", "UimodDbgf")]
    if writes:
        with pytest.raises(AssertionError, match="unexpected import call"):
            g.call("UimodDbgf", FMT, 7)
    else:
        g.call("UimodDbgf", FMT, 7)
        assert set(g.imports) <= {"GetModuleFileNameA", "lstrcpyA", "GetPrivateProfileIntA"}, g.imports
    assert g.imports.count("GetPrivateProfileIntA") == 1
    assert struct.unpack("<i", g.uc.mem_read(gsyms["g_debugLog"], 4))[0] == ini, "the answer is kept"
    if not writes:                                  # a second call asks the kept answer, not the ini
        g.call("UimodDbgf", FMT, 8)
        assert g.imports.count("GetPrivateProfileIntA") == 1, g.imports
