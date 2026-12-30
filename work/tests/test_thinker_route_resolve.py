r"""The route-finder recipes of the re-pin resolver (work\scripts\thinker_resolve.py, group aivis.route) FAIL when the
assumption each one checks is broken: the official Thinker 5.6.2 thinker.dll, one place changed at a time, resolved.

  * test_a_broken_assumption_fails_the_resolve: the antagonistic review's mutations (2026-12-20) of what uimod's stubs and
    its Path_zoc_path detour rest on -- a second store to Path_find's argument-pointer slot, a jump into a replaced span, a
    seventh caller of Path_zoc_path, a caller that uses its value, one more occupancy test, a second store to Path_move's
    faction slot;
  * test_every_read_of_a_tiles_items_is_known: the occupancy census is fail-closed: a test of the unit bit in any other
    form (a byte load, an index, a dword test, a register copy, a frame slot, ...) either is counted, and the count then
    disagrees with the release source, or fails by itself. The one use that is not a test is as an address, and only
    a pointer may be one: a dword load used as the base register of a memory access (test_only_a_dword_used_as_a_base_
    is_a_pointer). A byte of items that indexes a table is a test by lookup: it fails the group, and so does a dword
    of items beside a table's address, whichever register the encoding calls the base;
  * a tile pointer moved by a constant is placed where it points (`lea r, [tile + 4] ; test byte [r + 4], 2` is a test of
    byte 8), and one the census cannot place fails the group. The forms run through thinker_plain.py's own two rules as
    well (test_the_second_reading_refuses_the_same_forms); most ways to move or lose a pointer are measured, in both
    readings, on assembled code: test_thinker_resolve.py, test_a_moved_tile_pointer_is_placed_or_refused;
  * a tile-register swap is no failure: it resolves, flagged as a change in kind (the stub's asm is then rewritten by hand:
    work\thinker-repin\README.md), and test_thinker_pin_header.py holds the stub to the table.

Cost: a mutation that needs the index rebuilt takes ~1.3 s (thinker_image.load_bytes) and ~0.1 s for the route recipes
alone (`_route_run`: the resolver's own run over that group; a group's failure is the whole run's, which one full run
shows); two full runs, ~4 s each; the census cases patch the indexed image in place (~0.2 s), and the same forms read
by thinker_plain.py take ~0.5 s each. About 55 s serial in all,
and it splits across xdist workers: the module fixture (one index) is ~1.5 s, no test depends on another.
"""
from __future__ import annotations

import bisect
import copy
import dataclasses
import json
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "scripts"))
import thinker_image as TI    # noqa: E402
import thinker_resolve as R   # noqa: E402

import thinker_plain as TP    # noqa: E402  (beside this file: the DLL read without the resolver)

DLL = ROOT / "refs" / "thinker-release" / "v5.6.2" / "thinker.dll"
SRC = ROOT / "refs" / "thinker-pr" / "_v562" / "src"
TABLE = ROOT / "work" / "thinker-repin" / "thinker_sites_v5.6.2.json"


@pytest.fixture(scope="module")
def official():
    for p in (DLL, SRC / "path.cpp", TABLE):
        if not p.exists():
            msg = f"{p.relative_to(ROOT)} not present"
            if os.environ.get("LONGEVITY_REQUIRE_E2E"):
                pytest.fail(msg + " -- LONGEVITY_REQUIRE_E2E is set, so this is a failure, not a skip.")
            pytest.skip(msg)
    raw = DLL.read_bytes()
    return raw, TI.load_bytes(raw, DLL)


def _poke(raw: bytes, *pokes: tuple[int, str, str]) -> bytes:
    """(rva, old bytes, new bytes) in the file's image."""
    import pefile
    pe = pefile.PE(data=raw, fast_load=True)
    out = bytearray(raw)
    for rva, old, new in pokes:
        o, n = bytes.fromhex(old), bytes.fromhex(new)
        off = pe.get_offset_from_rva(rva)
        assert out[off:off + len(o)] == o and len(n) == len(o), (hex(rva), out[off:off + len(o)].hex())
        out[off:off + len(n)] = n
    return bytes(out)


def _full_run(raw: bytes) -> R.Run:
    return R.resolve(DLL, SRC, rulings="v5.6.2", im=TI.load_bytes(raw, DLL))


def _route_run(im: TI.Image) -> R.Run:
    """The resolver's run over the route group's recipes alone (they need nothing of another group)."""
    all_ = R.RECIPES
    R.RECIPES = [r for r in all_ if r[1] == R.ROUTE]
    try:
        return R.resolve(DLL, SRC, rulings="v5.6.2", im=im)
    finally:
        R.RECIPES = all_


def _why(run: R.Run) -> dict[str, str]:
    """The recipes that failed of themselves (not the ones that only needed them)."""
    return {it.key: it.why for it in run.items if not it.ok and not it.stood_down and "which was not found" not in it.why}


def test_the_group_alone_resolves_as_in_the_whole_run(official):
    """What the cases below stand on: on the official DLL the group's own run gives the pinned table's values."""
    run = _route_run(official[1])
    assert run.ok and not _why(run)
    table = json.loads(TABLE.read_text(encoding="utf-8"))["table"]
    mine = {k: v for k, v in R.table_doc(run)["table"].items() if k not in ("aivis.BytesAtT", "aivis.W")
            and not k.startswith("pin.")}
    assert len(mine) == 24 and mine == {k: table[k] for k in mine}


def test_the_groups_24_values_are_what_a_plain_walk_of_the_two_functions_reads(official):
    """The table's 24 route values against a SECOND reading that shares no helper with the resolver
    (thinker_plain.route: pefile, struct and capstone only). Path_find and Path_move are the functions patch_setup aims
    the engine's calls at; a recursive-descent walk of each gives the occupancy tests (`test byte ptr [r + 8], 2` and
    the `je` after it; in Path_move the load and store before `test al, 3`), so the sites, the replaced lengths, the
    resume and empty targets, the replayed instructions and the frame operands the stubs read; Path_zoc_path is the
    one function Path_find alone calls that tests the unit bit itself, with its head and its six callers. The three
    route rows of the bake's byte table start at those sites and hold the image's bytes there."""
    p = TP.read(DLL)
    read = TP.route(p)
    table = json.loads(TABLE.read_text(encoding="utf-8"))["table"]
    assert len(read) == 24 and set(read) == {k for k, g, _ in R.RECIPES if g == R.ROUTE} & set(table)
    for k, v in read.items():
        assert TP.canon(v) == TP.canon(table[k]), k
    for name, (rva, image) in TP.route_witnesses(p).items():
        w = table["aivis.W"][name]
        assert int(w["rva"], 16) == rva and image.startswith(bytes.fromhex(w["bytes"])), name
        assert w in table["aivis.BytesAtT"]


def test_the_exception_counts_are_what_a_plain_scan_counts(official):
    """13 and 5, counted a second way (thinker_plain.census): every instruction of the walked body that reads memory
    at [register + 8], indexed or not, through any register but esp, less the occupancy tests the stubs replace. The
    resolver's list of exceptions must be those instructions one for one -- its count is then not only its own."""
    p, c = TP.read(DLL), R.Ctx(official[1], SRC)
    plain = TP.census(p)
    assert list(plain) == [0xA13D0, 0xA42D0] and [len(v) for v in plain.values()] == [13, 5]
    for fn, addrs in plain.items():
        _hits, other = R._unit_bit_tests(c, fn)
        assert sorted(int(ln[1:ln.index(" ")], 16) for ln in other) == addrs


#: name: (the pokes, {the recipe that fails: what its message says})
BROKEN = {
    "a second store to the argument-pointer slot": (
        [(0xA1A68, "8b45bc", "8945bc")], {"_pf_sites": r"is stored once.*writes \['0xA13EF', '0xA1A68'\]"}),
    "a jump into a replaced span": (
        [(0xA19ED, "0f859d010000", "0f8507000000")], {"_pf_sites": r"nothing branches into the 10 replaced bytes"}),
    "a jump into a replaced instruction": (
        [(0xA1E65, "0f84fd020000", "0f8401030000")], {"_pf_sites": r"tests a tile's unit bit 1 time"}),
    "a seventh Path_zoc_path caller, inside Path_zoc_path": (
        [(0xA12AD, "e8ae2afdff", "e8beffffff")], {"aivis.kThinkerZocPath": "every E8 call of which lies in Path_find"}),
    "a seventh Path_zoc_path caller, inside Path_move": (
        [(0xA4535, "e876f5fcff", "e836cdffff")], {"aivis.kThinkerZocPath": "every E8 call of which lies in Path_find",
                                                  "_pm_site": "esp is never moved in the body"}),
    "a caller that uses Path_zoc_path's value": (
        [(0xA26DE, "85d2", "39d1")], {"aivis.kThinkerZocPath": "every caller only compares its answer with zero"}),
    "one more occupancy test": (
        [(0xA1DED, "a801", "a803")], {"_pf_sites": r"tests a tile's unit bit 3 time"}),
    "a second store to Path_move's faction slot": (
        [(0xA4640, "8b44242c", "8944242c")], {"_pm_site": r"a second route to the faction"}),
}


@pytest.mark.parametrize("name", list(BROKEN))
def test_a_broken_assumption_fails_the_resolve(official, name):
    pokes, want = BROKEN[name]
    run = _route_run(TI.load_bytes(_poke(official[0], *pokes), DLL))
    why = _why(run)
    assert not run.ok and set(why) == set(want), why
    for key, msg in want.items():
        assert re.search(msg, why[key]), why[key]


def test_an_uncounted_occupancy_test_fails_the_whole_run(official):
    """The review's own case: `mov al, [edi + 8] ; test al, 2` in Path_find's loop resolved with no change in kind."""
    run = _full_run(_poke(official[0], (0xA1DE6, "8b4708", "8a4708"), (0xA1DE9, "a804", "a802")))
    assert not run.ok and set(_why(run)) == {"_pf_sites"}
    assert "tests a tile's unit bit 3 time" in _why(run)["_pf_sites"]


def test_a_tile_register_swap_is_flagged_as_a_change_in_kind(official):
    """Another register at a site resolves (the site is there, and every check of it holds), and the report's list of
    changes in kind names it: the stub's asm is rewritten for it (README), never generated."""
    run = _full_run(_poke(official[0], (0xA19F3, "8b4dd0", "8b55d0"), (0xA19F6, "f6410802", "f6420802")))
    assert run.ok
    md = R.report_md(run, json.loads(TABLE.read_text(encoding="utf-8")))
    kind = md[md.index("## Changes in kind"):]
    kind = kind[:kind.index("\n## ", 5)]
    assert "- `aivis.replay.kPathFindOcc1Site`: 'test byte ptr[ecx+8],2' -> 'test byte ptr[edx+8],2'" in kind


# ---- the census, form by form ----------------------------------------------------------------------------------------
def _patched(im: TI.Image, at: int, code: bytes, end: int) -> TI.Image:
    """The indexed image with [at, end) replaced by `code` (nop-filled), the instructions there decoded anew. For code
    without a branch, a call or a relocation: everything else of the index stands."""
    import capstone
    assert len(code) <= end - at
    code = code.ljust(end - at, b"\x90")
    out = copy.copy(im)
    out.img = im.img[:at] + code + im.img[end:]
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    new = [TI.Insn(a, n, m, o) for a, n, m, o in md.disasm_lite(code, at)]
    assert new and new[-1].addr + new[-1].size == end and not any(x.mnem.startswith(("j", "call", "ret")) for x in new)
    i, j = bisect.bisect_left(im.addrs, at), bisect.bisect_left(im.addrs, end)
    assert im.addrs[i] == at and im.addrs[j] == end
    assert not any(x.mnem == "call" for x in im.insns[i:j])
    out.insns = im.insns[:i] + new + im.insns[j:]
    out.addrs = im.addrs[:i] + [x.addr for x in new] + im.addrs[j:]
    out.jumps = {t: [s for s in ss if not at <= s < end] for t, ss in im.jumps.items()}
    return out


# Path_find's loop: `mov eax, [edi + 8] ; test al, 4 ; jne` (the tile in edi), then `test al, 1 ; je`: 13 bytes to write in
AT, END = 0xA1DE6, 0xA1DF5
COUNTED = r"tests a tile's unit bit 3 time"
UNKNOWN = r"unit-bit census (?:knows|does not know)"
INDEX = r"is the value plus an address of (?:thinker\.dll|the engine)'s.*an INDEX into that table"
LOST = r"a tile pointer \(at .*\) is not followed past this"
FORMS = {                                                    # name: (code, the failure it gives)
    "byte load, then test": ("8a4708 a802", COUNTED),
    "dword load, then and": ("8b4708 83e002", COUNTED),
    "dword load, then test eax": ("8b4708 a902000000", COUNTED),
    "movzx load, then test": ("0fb64708 a802", COUNTED),
    "indexed test": ("31c0 f644070802", COUNTED),
    "scaled-index load": ("31c0 8b448708 a802", COUNTED),
    "dword test": ("f7470802000000", COUNTED),
    "through another register": ("8b4708 89c2 f6c202", COUNTED),
    "through a frame slot": ("8b4708 8945a8 f645a802", COUNTED),
    "another mask with the bit in it": ("f64708ff", COUNTED),
    "bt": ("0fba670801", UNKNOWN),
    "a compare": ("807f0802", UNKNOWN),
    "an and with memory": ("b802000000 234708", UNKNOWN),
    "a shift of the loaded items": ("8b4708 d1e8 a801", UNKNOWN),
    "a compare of the loaded items": ("8b4708 3c02", UNKNOWN),
    "a not of the loaded items": ("8b4708 f7d0 a802", UNKNOWN),
    "a store outside the frame": ("8b4708 8906", UNKNOWN),
    "a push of the loaded items": ("8b4708 50 58", UNKNOWN),
    "a wide load over the items": ("f30f6f07", UNKNOWN),
    "a word load over the items": ("668b4708", UNKNOWN),
    # the last review's (2026-12-21): the items in cmpxchg's destination, copied into eax unseen -- before, the group
    # resolved with this third test hidden
    "the loaded items in cmpxchg's destination": ("8b4f08 31c0 0fb1d1 a802", "cmpxchg reads its destination.*" + UNKNOWN),
    # ... with a lock prefix, the items in eax as the base of the destination (the last check, 2026-12-21: it resolved)
    "the loaded items in eax, lock cmpxchg [eax + 4]": ("8b4708 f00fb14804", "cmpxchg reads its destination.*" + UNKNOWN),
    "the loaded items in eax, lock cmpxchg8b [eax]": ("8b4708 f00fc708", "cmpxchg reads its destination.*" + UNKNOWN),
    "the loaded items as cmpxchg's source": ("8b5708 31c0 0fb1d1 a802", UNKNOWN),
    # the loaded value as an ADDRESS: only a pointer may be one (a dword load, the base register of a memory access).
    # The first two are the joined tooling review's escapes (2026-12-20): both read "a pointer (a Path table)" before.
    "items byte as a table index": ("0fb64708 0fb680{table} a801", "a byte is never a pointer.*" + UNKNOWN),
    "items dword as a scaled index": ("8b4708 8b0485{table}", "an INDEX register of the address.*" + UNKNOWN),
    "items dword as an unscaled index": ("8b4708 8b0407", "an INDEX register of the address.*" + UNKNOWN),
    "items dword narrowed to a byte, then a base": ("8b4708 89c2 0fb6ca 8a09", "a byte is never a pointer.*" + UNKNOWN),
    "items dword, its address arithmetic kept": ("8b4708 8d4804 f6c102", r"kept \(lea\), not accessed.*" + UNKNOWN),
    # ... and only beside no table: `[eax + table]` is the table indexed by the value, though the encoding calls eax the
    # base (the reviewer's two, 2026-12-21, and the engine's tables, which no relocation marks)
    "items dword + table, byte load, then test": ("8b4708 0fb688{table} f6c101", f"{INDEX}.*{UNKNOWN}"),
    "items dword + table, tested in place": ("8b4708 f680{table}01", f"{INDEX}.*{UNKNOWN}"),
    "items dword + an engine table": ("8b4708 f680{engine}01", f"{INDEX}.*{UNKNOWN}"),
    "items dword + table + a scaled register": ("8b4708 8b8488{table}", f"{INDEX}.*{UNKNOWN}"),
    "items dword + an unscaled register": ("8b4708 8b0408", "plus an UNSCALED register.*" + UNKNOWN),
    # ... and what is computed from the value is the value: shifted, it is still no pointer (the final review, 2026-12-21:
    # thinker_plain follows what is made of it, `products`)
    "items dword shifted, then a table index": ("8b4708 c1e002 8b80{table}", UNKNOWN),
    # a tile pointer moved by a constant (the reviewer's two first): byte 8 is where it is, however it is spelled. More
    # spellings, and more ways to lose one, in test_thinker_resolve.py (test_a_moved_tile_pointer_is_placed_or_refused)
    "lea +4, then +4": ("8d4704 f6400402", COUNTED),
    "add 4 twice": ("89f8 83c004 83c004 f60002", COUNTED),
    "lea +4 through a frame slot": ("8d4704 8945a8 8b55a8 f6420402 31d2", COUNTED),     # (edx cleared: a callee reads it)
    "a frame slot moved by 4": ("897da8 8345a804 8b45a8 f6400402", COUNTED),
    "lea +4, items loaded": ("8d4704 8b4004 a802", COUNTED),
    # ... and one that cannot be placed is refused
    "tile + a variable": ("89f8 01c8 f6400402", LOST),
    "tile +4 or +0 (cmov)": ("8d4704 0f45c7 f6400402", LOST),
    "tile +4 stored": ("8d4704 8906", LOST),
    "tile +4 as an outgoing argument": ("8d4704 890424", LOST),
    "the field's address (lea)": ("8d4708 f60002", "may take the address of a tile's items"),
    "the field's address (add)": ("89f8 83c008 f60002", "may take the address of a tile's items"),
    "a string load": ("ac", "a string instruction"),
}


def _form(base: int, code: str) -> bytes:
    """A form's bytes: `table` is an address in thinker.dll's .data, `engine` one in the engine's."""
    return bytes.fromhex(code.format(table=(base + 0x121000).to_bytes(4, "little").hex(), engine="60ae9400"))


@pytest.mark.parametrize("form", list(FORMS))
def test_every_read_of_a_tiles_items_is_known(official, form):
    c = R.Ctx(_patched(official[1], AT, _form(official[1].base, FORMS[form][0]), END), SRC)
    c.key = "_pf_sites"
    with pytest.raises(R.Fail, match=FORMS[form][1]):
        R._route_sites(c, 0xA13D0, "Path_find", "Path_find", ("veh_who",))


#: the forms of the two rules above that thinker_plain.py states for itself (a value read at +8 is no index; a tile
#: pointer is followed or refused), and what it says. It is the stricter of the two: it counts no test through a moved
#: pointer, it refuses it
PLAIN = {f: "is an index here, no pointer|added to another register" for f in FORMS if f.startswith("items ") and
         (" + " in f or "index" in f)} | \
    {f: r"byte 8 past the pointer .* may be read here, and not as|is lost sight of" for f, (_c, m) in FORMS.items()
     if m == LOST or f.startswith(("lea ", "add ", "sub ", "a frame slot moved"))}


@pytest.fixture(scope="module")
def plain(official):
    return TP.read(DLL)


@pytest.mark.parametrize("form", list(PLAIN))
def test_the_second_reading_refuses_the_same_forms(plain, form):
    """thinker_plain.pointers_followed on the same patched bytes: it shares no code with the resolver's census, and says
    of each form that the reads at +8 are not all there is to see."""
    code = _form(plain.base, FORMS[form][0]).ljust(END - AT, b"\x90")
    with pytest.raises(TP.Unread, match=PLAIN[form]):
        TP.pointers_followed(plain.with_bytes(AT, code), 0xA13D0)


#: what must stay readable: a pointer followed and used, a tile pointer moved to another field, copied, compared, stored
FOLLOWED = {
    "items dword as a pointer": "8b4708 8b4004",
    "items dword as an array's address": "8b4708 8b0448",
    "tile +4, byte 4": "8d4704 f60002",
    "tile compared": "89f8 39c8 85c0",
    "tile in a frame slot": "897da8 8b45a8 f6400801",
}


@pytest.mark.parametrize("form", list(FOLLOWED))
def test_a_followed_pointer_is_no_failure(official, plain, form):
    """The control for the forms above, in both readings: the sites are what they were."""
    code = bytes.fromhex(FOLLOWED[form])
    c = R.Ctx(_patched(official[1], AT, code, END), SRC)
    assert R._route_sites(c, 0xA13D0, "Path_find", "Path_find", ("veh_who",)) == [0xA19F6, 0xA2168]
    TP.pointers_followed(plain.with_bytes(AT, code.ljust(END - AT, b"\x90")), 0xA13D0)


@pytest.mark.parametrize("form", ["items byte as a table index", "items dword as a scaled index",
                                  "items dword + table, tested in place"])
def test_an_items_byte_or_index_used_as_an_address_fails_the_group(official, form):
    """The reviews' patched forms at Path_find +0xA1DE6, as a run of the group: `movzx eax, byte [edi + 8] ; movzx
    eax, byte [eax + table]` (the occupancy bit read by lookup), a dword load used as a scaled index, and one used as
    the base beside a table's address. Each fails the occupancy recipe and with it the group -- none is passed on as "a
    pointer"."""
    run = _route_run(_patched(official[1], AT, _form(official[1].base, FORMS[form][0]), END))
    why = _why(run)
    assert not run.ok and set(why) == {"_pf_sites"}, why
    assert re.search(FORMS[form][1], why["_pf_sites"]) and "+0xA1DE6: the value read at [r + 8] is used by" in why["_pf_sites"]


def test_only_a_dword_used_as_a_base_is_a_pointer(official):
    """The control for the forms above: the same dword load, used as the base register of a memory access and nothing
    else, is a pointer -- listed as one, no occupancy test, the sites what they were. That is what the four Path-table
    loads of the official Path_find are (test_the_exceptions_are_listed_with_their_reason)."""
    for code in ("8b4708 8b4004", "8b4708 0fb64001 8b10", "8b4708 89c2 8b4a04", "8b4708 8945a8 8b55a8 8b0a"):
        c = R.Ctx(_patched(official[1], AT, bytes.fromhex(code), END), SRC)
        sites, other = R._unit_bit_tests(c, 0xA13D0)
        assert sites == [0xA19F6, 0xA2168], code
        assert [ln for ln in other if ln.startswith("+0xA1DE6 ")] == [
            "+0xA1DE6 `mov eax, dword ptr [edi + 8]`: a pointer: a dword load whose every use is as the base register "
            "of a memory access (a Path table), never tested"], code


def test_harmless_reads_stay_harmless(official):
    """The same patching with a read of other bits: counted as it was (the cases above fail for what they read)."""
    for code in ("8b4708 a804", "f6470820", "8b4708 25f0000000 85c0", "8b4708 89c2 f6c201", "8a4709 a802"):
        c = R.Ctx(_patched(official[1], AT, bytes.fromhex(code), END), SRC)
        assert R._route_sites(c, 0xA13D0, "Path_find", "Path_find", ("veh_who",)) == [0xA19F6, 0xA2168], code


def test_the_exceptions_are_listed_with_their_reason(official):
    """Every read of byte 8 past a pointer that is no occupancy test is in the report, with what it is."""
    c = R.Ctx(official[1], SRC)
    for fn, n, special in ((0xA13D0, 13, {"0xA13FF": "own stack arguments", "0xA15D2": "a pointer", "0xA168B": "a pointer",
                                          "0xA1F32": "a pointer", "0xA1F6C": "a pointer", "0xA1DE6": "mask 0x1, 0x4"}),
                           (0xA42D0, 5, {"0xA43AD": "a row of the engine table"})):
        _hits, other = R._unit_bit_tests(c, fn)
        assert len(other) == n
        for ln in other:
            a = ln[1:ln.index(" ")]
            assert (special[a] if a in special else "other bits") in ln, ln
    md = (TABLE.with_suffix(".md")).read_text(encoding="utf-8")
    assert all(a in md for a in ("+0xA13FF", "+0xA1DE6", "+0xA43AD"))
