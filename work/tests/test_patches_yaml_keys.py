"""patches.yaml: a key written twice in one mapping must say the same thing twice.

YAML keeps the LAST of two equal keys and says nothing.  In 1.0.4 the report save-under declared cells named g_rr_w /
g_rr_h in its symbols block while thunk_rail_bake's cells of those names were declared 500 lines earlier: every
{abs32:g_rr_w} in the rail bake silently moved onto the save-under's cell, the F4 / F7 list bar overwrote the
save-under's canvas size, and the HUD ring stayed green after those reports at every size above 1024x768 (harness
2026-12-25).  Three duplicates are older and harmless -- an ENGINE symbol ({ va: }) declared twice with the same
value -- and stay allowed; any other duplicate fails here, cave cells included even when the two values agree (two
owners sharing a cell is the bug, whatever the offsets say).  The same commit's cave content entry `g_rr_w` still sat at
the rail bake's offset while the symbol had moved: every content id that is also a symbol must sit where the symbol
says.  One YAML parse with the C loader where it is available (~1 s).
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import apply_patches as ap  # noqa: E402


def duplicate_keys(text: str) -> list:
    """[(key, first value, second value, first line, second line)] for every key a mapping holds twice."""
    out = []

    class Loader(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):
        pass

    def mapping(loader, node, deep=False):
        seen = {}
        for k, v in node.value:
            key = loader.construct_object(k, deep=True)
            val = loader.construct_object(v, deep=True)
            if key in seen:
                out.append((key, seen[key][0], val, seen[key][1], k.start_mark.line + 1))
            seen[key] = (val, k.start_mark.line + 1)
        return yaml.SafeLoader.construct_mapping(loader, node, deep=True)

    Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, mapping)
    yaml.load(text, Loader=Loader)
    return out


def _engine_symbol(v) -> bool:
    return isinstance(v, dict) and set(v) == {"va"}


def test_no_key_says_two_things():
    dups = duplicate_keys(Path(ap.DEFAULT_PATCHES).read_text(encoding="utf-8"))
    bad = [d for d in dups if not (d[1] == d[2] and _engine_symbol(d[1]))]
    assert not bad, "keys declared twice (YAML keeps the last, silently): " + "; ".join(
        f"{k!r} line {l1} {v1!r} vs line {l2} {v2!r}" for k, v1, v2, l1, l2 in bad)
    assert sorted(d[0] for d in dups) == ["Buffer_set_clip", "Buffer_text_line_height", "Font_init"]


def test_cave_content_sits_where_its_symbol_says():
    _sites, _groups, caves, symbols = ap.load_patches(Path(ap.DEFAULT_PATCHES))
    bad = []
    for cave in caves:
        for ct in cave.get("contents", []) or []:
            sym = symbols.get(ct["id"])
            if isinstance(sym, dict) and "offset" in sym and (sym.get("cave") != cave["id"]
                                                               or int(sym["offset"]) != int(ct["offset"])):
                bad.append(f"{ct['id']}: content {cave['id']}+{int(ct['offset']):#x}, symbol "
                           f"{sym.get('cave')}+{int(sym['offset']):#x}")
    assert not bad, bad


def test_the_guard_sees_a_conflict():
    text = "symbols:\n  a: { cave: pcave2, offset: 0x10 }\n  b: { va: 1 }\n  a: { cave: pcave2, offset: 0x20 }\n"
    dups = duplicate_keys(text)
    assert [(k, v1["offset"], v2["offset"]) for k, v1, v2, _l1, _l2 in dups] == [("a", 0x10, 0x20)]
    assert duplicate_keys("s:\n  a: 1\n  a: 1\n") == [("a", 1, 1, 2, 3)]
