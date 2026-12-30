"""The PRACX + Thinker target's OWN bake (conftest's `baked_thinker_exe`): what it is, and that the picker Thinker
builds is the same picker on it.

A player with Thinker runs the `pracx_thinker` bake, not the plain `pracx` one: the same patch set minus the four
sites uimod.dll writes at run time, after Thinker has verified and patched (patches.yaml `exclude_sites`). Every
emulation suite runs on the plain bake (`baked_exe`). That is sound only as far as the two images are the same, so
this module pins HOW FAR they are:

  * test_the_two_bakes_differ_only_in_the_four_sites_left_to_uimod   both bakes are the builds patches.yaml records
        (MD5), and they differ in four byte runs and nowhere else -- the four excluded sites, which the Thinker bake
        leaves exactly as the .bak has them. None of the four is in the faction picker or the base screen.
  * test_thinkers_picker_is_the_shipped_picker_on_the_thinker_bake   and, not left to that argument: the pinned
        thinker.dll's own build of CHOOSE YOUR FACTIONS on the Thinker bake at g = 25, by the very test function
        the plain bake's suite runs at every g (test_scaling_thinker_picker_e2e.py) -- every element == the law,
        Thinker's path == the engine's path, the wrappers' flags.

The base screen's slide rails on this bake (the real glue, and Thinker's BaseWin_on_status reaching the baked rail
thunks) are in test_thinker_port_exec.py, beside the same runs on the plain bake: they need that module's rig.

Not in the pre-commit sweep (no "scaling" in a name): the full suite runs it.
COST (py timing_report.py): the bake is the session's shared one (~1.2 s, once per run); the picker test boots its
own image of it (~3 s) and runs one e2e pass at g = 25 (~6 s). ~10 s serial for the module.
"""
from __future__ import annotations

import hashlib
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import apply_patches as ap  # noqa: E402

TARGET = "pracx_thinker"
#: the four runs the two bakes differ in: first differing address -> length to the last differing byte of the site
RUNS = {0x428A8C: 50, 0x4AE6BC: 30, 0x4AE715: 43, 0x618A94: 1}
G = 25


def _md5(path) -> str:
    return hashlib.md5(pathlib.Path(path).read_bytes()).hexdigest()


def test_the_two_bakes_differ_only_in_the_four_sites_left_to_uimod(baked_exe, baked_thinker_exe, bak_bytes, patches_path):
    import numpy as np
    import pefile
    table = ap.load_targets(patches_path)
    plain, thinker = pathlib.Path(baked_exe).read_bytes(), pathlib.Path(baked_thinker_exe).read_bytes()
    assert baked_exe != baked_thinker_exe, "two builds: the fixture did not hand out the plain bake again"
    assert _md5(baked_exe) == table["pracx"].patched_md5 and _md5(baked_thinker_exe) == table[TARGET].patched_md5
    assert table[TARGET].base_md5 == table["pracx"].base_md5 == hashlib.md5(bak_bytes).hexdigest(), "one .bak for both"
    assert len(plain) == len(thinker)

    pe, pe_bak = pefile.PE(data=plain, fast_load=True), pefile.PE(data=bak_bytes, fast_load=True)
    base = pe.OPTIONAL_HEADER.ImageBase
    sites, _groups, _caves, _symbols = ap.load_patches(patches_path)
    by_id = {s["id"]: s for s in sites}
    excluded = sorted(table[TARGET].exclude_sites)
    assert len(excluded) == 4 and not table["pracx"].exclude_sites
    extents, untouched = {}, {}                    # site id -> (file offset, size) of the bytes the site writes
    for sid in excluded:
        va, size = int(by_id[sid]["virtual_addr"]), int(by_id[sid]["length"])
        assert ap.ByteTemplate(str(by_id[sid]["new_bytes"])).total_length == size
        extents[sid] = (pe.get_offset_from_rva(va - base), size)
        at = pe_bak.get_offset_from_rva(va - base)  # (the patcher appends a section: the .bak is read by address)
        untouched[sid] = bak_bytes[at:at + size]

    differ = [int(i) for i in np.flatnonzero(np.frombuffer(plain, np.uint8) != np.frombuffer(thinker, np.uint8))]
    owner = {i: sid for sid, (off, size) in extents.items() for i in range(off, off + size)}
    stray = [hex(base + pe.get_rva_from_offset(i)) for i in differ if i not in owner]
    assert not stray, f"the bakes differ outside the four excluded sites: {stray[:8]}"
    runs = {}
    for sid, (off, size) in extents.items():
        mine = [i for i in differ if owner[i] == sid]
        assert mine, f"{sid}: excluded, yet the two bakes agree on it"
        runs[base + pe.get_rva_from_offset(mine[0])] = mine[-1] - mine[0] + 1
        assert thinker[off:off + size] == untouched[sid] != plain[off:off + size], f"{sid}: the Thinker bake leaves it as the .bak has it"
    assert runs == RUNS
    # none of them is in the engine functions Thinker 5.6.2 replaces with its own (the picker's build and handler,
    # 0x4887A0 .. FactionPickWin_exec 0x48A810; BaseWin_on_status 0x41DAD0, whose two rail sites end at 0x41DC6A)
    for lo, hi in ((0x4887A0, 0x48A810), (0x41DAD0, 0x41DC6A)):
        assert not any(lo <= va < hi for va in runs)


def test_thinkers_picker_is_the_shipped_picker_on_the_thinker_bake(baked_exe, baked_thinker_exe, need_local):
    pytest.importorskip("unicorn", reason="unicorn absent")
    import test_scaling_thinker_picker_e2e as PICKER
    import thinker_overlap as TO
    import thinker_pick_emu as T
    dll = str(need_local(TO.pinned_thinker_dll(), "the pinned Thinker release (refs/thinker-release, or SMACX_THINKER_DLL)"))
    assert str(baked_thinker_exe) != str(baked_exe)
    try:
        p = T.shared_picker(baked_thinker_exe, dll)          # this bake's own boot (another image than the plain one's)
        assert T.snapshot_of(p).p is p and p.patched
        PICKER.test_scaling_thinker_built_picker_is_the_shipped_picker(p, G)
    finally:
        T.release()
