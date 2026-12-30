r"""uimod.dll's thinker.dll half as the compiler sees it: a .cpp plus the generated thinker_pin.h it reads its offsets from.

thinkeraivis.cpp, thinkertext.cpp and thinkerport.cpp hold no thinker.dll offset of their own: every offset, byte check,
detour length and witness is a name from src\uimod\src\thinker_pin.h (namespaces thinker_pin::aivis / ::text / ::ports), generated
from the re-pin resolver's table by work\scripts\thinker_pin_header.py. Tests that read the pinned values out of the
sources read them here: `source()` is the .cpp with its namespace's declarations appended (so `kAtWar = 0x26000`
and `kSitesNonAlly[10] = { ... }` are found as before), `bytes_at_t()` resolves `BytesAtT(kW...)` calls to their
offset and bytes, and `value()` answers one name.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "uimod" / "src"
HEADER = SRC / "thinker_pin.h"
NS = {"thinkeraivis.cpp": "aivis", "thinkertext.cpp": "text", "thinkerport.cpp": "ports"}


def header_ns(ns: str) -> str:
    h = HEADER.read_text(encoding="utf-8")
    m = re.search(rf"^namespace {ns} \{{\n(.*?)^\}} // namespace {ns}$", h, re.S | re.M)
    assert m, f"thinker_pin.h has no namespace {ns}"
    return m.group(1)


def source(name: str) -> str:
    """The .cpp text, then the thinker_pin.h declarations it uses (its `using namespace thinker_pin::<ns>`)."""
    cpp = (SRC / name).read_text(encoding="utf-8").replace("\r\n", "\n")
    ns = NS[name]
    assert f"using namespace thinker_pin::{ns};" in cpp, f"{name} does not read thinker_pin::{ns}"
    return cpp + f"\n// ---- thinker_pin.h, namespace {ns} (generated) ----\n" + header_ns(ns)


def witnesses() -> dict[str, tuple[int, str]]:
    return {m.group(1): (int(m.group(2), 16), m.group(3)) for m in
            re.finditer(r'^constexpr Witness (\w+) = \{ (0x[0-9A-Fa-f]+), "([0-9A-F ]+)" \};$', header_ns("aivis"), re.M)}


def bytes_at_t(text: str) -> list[tuple[int, str]]:
    """(offset, hex) of every `BytesAtT(kW...)` call in `text`, in order."""
    w = witnesses()
    out = []
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)                  # a commented-out check is no check
    for m in re.finditer(r"BytesAtT\(\s*(\w+)\s*\)", text):
        assert m.group(1) in w, f"BytesAtT({m.group(1)}): not a thinker_pin.h witness"
        out.append(w[m.group(1)])
    return out


def value(name: str, ns: str = "aivis"):
    """One thinker_pin.h name: an int (offset or length), a list of offsets, or bytes."""
    body = header_ns(ns)
    m = re.search(rf"^constexpr (?:uint32_t|size_t) {name} = (0x[0-9A-Fa-f]+|\d+);$", body, re.M)
    if m:
        return int(m.group(1), 0)
    m = re.search(rf"^const uint8_t {name}\[\d+\] = \{{ ([^}}]*) \}};$", body, re.M)
    if m:
        return bytes(int(x, 16) for x in m.group(1).split(", "))
    m = re.search(rf"^const uint32_t {name}\[\d+\] = \{{ ([^}}]*) \}};$", body, re.M)
    if m:
        return [int(x, 16) for x in m.group(1).split(", ")]
    m = re.search(rf"^constexpr int {name}\[\d+\] = \{{ ([^}}]*) \}};$", body, re.M)   # a data table (path.h)
    if m:
        return [int(x) for x in m.group(1).split(", ")]
    raise KeyError(f"thinker_pin.h has no {name} in namespace {ns}")
