r"""src\uimod\src\thinkertext.cpp re-anchors the lines Thinker draws into the base screen by swapping Thinker's two
engine text-writer function pointers for caller-aware wrappers, driven by a hand-written table of call sites. This
module checks that table against thinker.dll itself:

  * the PE pin (TimeDateStamp / SizeOfImage) matches;
  * each pointer variable holds the engine writer the table names;
  * every listed site is `call dword ptr [that pointer]` (FF 15 abs32);
  * COMPLETENESS: every such call in .text through either pointer is listed and classified -- an unlisted caller
    would pass through unplaced (or, worse, be a base-screen line left at its native place);
  * the law: the C++ anchor arithmetic is popup_scale_floor (floor(v * g / 16)) from scaling_laws.py, checked on the
    probe-measured anchors at the baseline resolutions.

The DLL is the official release of the pinned build (thinker_overlap.pinned_thinker_dll(): refs\thinker-release\<tag>,
or SMACX_THINKER_DLL); absent it skips (a failure under LONGEVITY_REQUIRE_E2E). Cheap: byte scans only.
"""
from __future__ import annotations

import re
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CPP = ROOT / "src" / "uimod" / "src" / "thinkertext.cpp"
sys.path.insert(0, str(ROOT / "work" / "scripts"))
import scaling_laws as L  # noqa: E402
import thinker_overlap as T  # noqa: E402
import thinker_pin_src as PS  # noqa: E402  (the .cpp plus the generated thinker_pin.h names it reads)


def _const(src: str, name: str) -> int:
    """A hex literal, or a UIMOD_* macro resolved from version.h (the Thinker pin lives there since 2026-10-30)."""
    m = re.search(rf"\b{name}\s*=\s*(0x[0-9A-Fa-f]+|UIMOD_[A-Z_]+)", src)
    assert m, f"{name} not found in thinkertext.cpp"
    val = m.group(1)
    if val.startswith("UIMOD_"):
        hdr = (ROOT / "src" / "uimod" / "src" / "version.h").read_text(encoding="utf-8")
        d = re.search(rf"^\s*#define\s+{val}\s+(0x[0-9A-Fa-f]+)\s*$", hdr, re.M)
        assert d, f"{val} not defined in version.h"
        val = d.group(1)
    return int(val, 16)


@pytest.fixture(scope="module")
def table() -> dict:
    src = PS.source("thinkertext.cpp")
    rows = [(int(m.group(1), 16), m.group(2), m.group(3))
            for m in re.finditer(r"\{\s*(0x[0-9A-Fa-f]+),\s*(kPtr\w+),\s*'([SPLN])',\s*\"", src)]
    assert len(rows) == 9, "nine Thinker call sites through the two writer pointers (measured in 5.5, re-measured in 5.6)"
    return {"stamp": _const(src, "kStamp"), "size": _const(src, "kSizeOfImage"),
            "ptrs": {"kPtrWriteL3": (_const(src, "kPtrWriteL3"), _const(src, "kVA_WriteL3")),
                     "kPtrWriteRightL5": (_const(src, "kPtrWriteRightL5"), _const(src, "kVA_WriteRightL5"))},
            "rows": rows}


@pytest.fixture(scope="module")
def dll(need_local) -> dict:
    pefile = pytest.importorskip("pefile")
    path = T.pinned_thinker_dll()
    need_local(path, "the pinned Thinker release (refs/thinker-release, or SMACX_THINKER_DLL)")
    p = pefile.PE(str(path))
    text = next(s for s in p.sections if s.Name.startswith(b".text"))
    return {"img": bytes(p.get_memory_mapped_image()), "base": p.OPTIONAL_HEADER.ImageBase,
            "stamp": p.FILE_HEADER.TimeDateStamp, "size": p.OPTIONAL_HEADER.SizeOfImage,
            "text": (text.VirtualAddress, text.VirtualAddress + text.Misc_VirtualSize)}


def test_pe_pin(table, dll):
    assert (dll["stamp"], dll["size"]) == (table["stamp"], table["size"])


def test_pointers_hold_the_engine_writers(table, dll):
    for name, (off, va) in table["ptrs"].items():
        assert struct.unpack_from("<I", dll["img"], off)[0] == va, f"{name} (+{off:X}) does not hold 0x{va:X}"


def test_listed_sites_call_through_the_named_pointer(table, dll):
    for site, ptr, _mode in table["rows"]:
        off = table["ptrs"][ptr][0]
        assert dll["img"][site:site + 6] == b"\xff\x15" + struct.pack("<I", dll["base"] + off), f"+{site:X} is not call [{ptr}]"


def test_table_lists_every_call_through_either_pointer(table, dll):
    lo, hi = dll["text"]
    found = set()
    for name, (off, _va) in table["ptrs"].items():
        pat = re.escape(b"\xff\x15" + struct.pack("<I", dll["base"] + off))
        found |= {lo + m.start() for m in re.finditer(pat, dll["img"][lo:hi])}
    assert found == {site for site, _p, _m in table["rows"]}, (
        f"calls through the writer pointers in the DLL {sorted(f'+{x:X}' for x in found)} != the table's "
        f"{sorted(f'+{s:X}' for s, _p, _m in table['rows'])} -- an unlisted caller is unplaced")


def test_the_shared_check_never_reads_g_base():
    """In-game defect 2026-11-24 (on the 5.6 pin Thinker's satellite lines drew in the native font): the font chain
    asks ThinkerTextWillPlace() BEFORE InstallThinkerText sets g_base, and IsCallThrough built the pointer address from
    g_base, so every site check failed there and the chain chose the engine's font. CheckText and everything it calls
    must work from the base it is handed."""
    src = PS.source("thinkertext.cpp")
    def body(head):
        b = src[src.index(head):]
        return b[:b.index("\n}\n")]
    for head in ("TextGate CheckText(", "bool IsCallThrough(", "bool ThinkerTextWillPlace()"):
        assert "g_base" not in body(head), head
    assert "IsCallThrough(b, b + s.site, s.ptr)" in body("TextGate CheckText(")


def test_no_other_reference_to_either_pointer(table, dll):
    """A caller need not be `FF 15 [ptr]`: 5.6's probe() calls through a pointer as `mov edx,[ptr] ; call edx`. Every
    dword in .text equal to a pointer's address must be one of the table's `FF 15` operands (review 2026-11-24)."""
    lo, hi = dll["text"]
    listed = {site + 2 for site, _p, _m in table["rows"]}
    for name, (off, _va) in table["ptrs"].items():
        needle = struct.pack("<I", dll["base"] + off)
        refs = {lo + m.start() for m in re.finditer(re.escape(needle), dll["img"][lo:hi])}
        assert refs <= listed, f"{name}: references not in the table: {sorted(f'+{r:X}' for r in refs - listed)}"


def test_pop_label_format_is_where_the_table_says(dll):
    src = PS.source("thinkertext.cpp")
    label, ref = _const(src, "kLabelPopSize"), _const(src, "kLabelPopSizeRef")
    img = dll["img"]
    assert img[label:label + 23] == b"Pop: %d / %d / %d / %d\x00", "label_pop_size's default text (gui.cpp) at +%X" % label
    assert img[ref:ref + 8] == b"\xc7\x44\x24\x08" + struct.pack("<I", dll["base"] + label), "the painter's mov [esp+8], label_pop_size"
    lo, hi = dll["text"]
    refs = [lo + m.start() - 4 for m in re.finditer(re.escape(struct.pack("<I", dll["base"] + label)), img[lo:hi])
            if img[lo + m.start() - 4:lo + m.start()] == b"\xc7\x44\x24\x08"]
    assert refs == [ref], f"the painter's format reference: {[hex(r) for r in refs]}"


def test_each_fixed_anchor_row_names_the_line_its_site_draws(dll):
    """Each row's label must be the line its site draws (the swapped pop-boom / nerve-staple labels, 2026-11-25). The
    rows with a literal anchor "(690, y)" are checked against the bytes: the site's own argument stores, within the 0x30
    bytes before the call, must be `mov [esp+4], 690` and `mov [esp+8], y`; and y names the line as Thinker's
    basewin.cpp writes it (Pop at 423 - 42, pop boom at 423 - 21, nerve staple at 423)."""
    src = PS.source("thinkertext.cpp")
    rows = [(int(m.group(1), 16), m.group(2), int(m.group(3)), int(m.group(4)))
            for m in re.finditer(r"\{\s*(0x[0-9A-Fa-f]+),\s*kPtr\w+,\s*'[SPLN]',\s*\"([^\"]*)\((\d+), (\d+)\)", src)]
    line_at = {423 - 42: "Pop:", 423 - 21: "pop boom", 423: "nerve staple"}
    assert sorted(y for _s, _w, _x, y in rows) == sorted(line_at), rows
    img = dll["img"]
    for site, what, x, y in rows:
        assert what.startswith(line_at[y]), f"+{site:X} draws the line at y={y} ({line_at[y]}), labelled {what!r}"
        win = img[site - 0x30:site]
        assert b"\xc7\x44\x24\x04" + struct.pack("<I", x) in win, f"+{site:X}: no x = {x} store before the call"
        assert b"\xc7\x44\x24\x08" + struct.pack("<I", y) in win, f"+{site:X}: no y = {y} store before the call"


def test_modes_are_the_measured_ones(table):
    modes = {site: mode for site, _p, mode in table["rows"]}
    # the pinned 5.6.2's offsets (5.6.1: 0x140EC, 0x6CA9A, 0x1471E)
    assert modes[0x141FC] == "P", "the eco-damage line arrives with the engine's scaled x,y (our chain)"
    assert modes[0x6EDA0] == "L", "the version label is screen-anchored and decided separately"
    assert modes[0x1482E] == "N", "the Pop: T/W/D/S line is re-anchored AND renumbered with the would-be totals"
    assert sum(1 for m in modes.values() if m in "SN") == 7


@pytest.mark.parametrize("g", [16, 22, 25, 40])
def test_anchor_law_is_popup_scale_floor(g):
    # the probe-measured native anchors: satellite lines (171, 193/207/221) and the Pop line (690, 381)
    for v in (171, 193, 207, 221, 690, 381, 402, 423, 20, 32):   # 20 / 32 = the version label's margins
        assert (v * g) >> 4 == L.popup_scale_floor(v, g)
    # the 14-px native line step scales with the same factor as the font and the canvas
    assert L.popup_scale_floor(207, g) - L.popup_scale_floor(193, g) in (L.popup_scale_floor(14, g), L.popup_scale_floor(14, g) + 1)
    if g == 16:
        assert L.popup_scale_floor(171, g) == 171   # native: untouched
