"""work/symbols/terranx.h: one symbol per address.

Before the 1.0.4 source audit 44 addresses were declared twice or three times, and some pairs contradicted each other
(thiscall vs fastcall, a flag vs a text pointer, a guessed void(void) vs the observed signature). Each was settled from
Thinker's typedefs or the pristine exe's bytes; a new duplicate fails here so it is settled when it is written.
"""
from __future__ import annotations

import collections
import re
from pathlib import Path

H = Path(__file__).resolve().parents[1] / "symbols" / "terranx.h"

#: addresses that are legitimately two symbols, with the reason
TWO_BINARIES = {
    0x668160: "the loader stub in _SELFMOD: PRACX's in the PRACX exe, uimod's own in the vanilla exe it also supports",
}


def _entries() -> dict:
    out = collections.defaultdict(list)
    for n, line in enumerate(H.read_text(encoding="utf-8").splitlines(), 1):
        if line.lstrip().startswith("//"):
            continue                     # the format description and field lines (fields carry no address)
        m = re.search(r"//\s*addr:\s*0x([0-9A-Fa-f]+)", line)
        if m:
            out[int(m.group(1), 16)].append(n)
    return out


def test_one_symbol_per_address():
    dup = {f"0x{a:08X}": lines for a, lines in _entries().items() if len(lines) > 1 and a not in TWO_BINARIES}
    assert not dup, f"addresses declared more than once in terranx.h (keep one; settle a conflict from the code): {dup}"


def test_the_two_binary_exceptions_are_still_two():
    e = _entries()
    for a, why in TWO_BINARIES.items():
        assert len(e.get(a, ())) == 2, (hex(a), why)
