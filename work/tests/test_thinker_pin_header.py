r"""src\uimod\src\thinker_pin.h: uimod.dll's thinker.dll offsets come from the re-pin resolver's table and from nowhere else.

uimod.dll pins one official Thinker Mod build (version.h). Every site it patches inside that thinker.dll, every
witness and head it checks there, every detour length and relocated-immediate offset is a name from thinker_pin.h, which
work\scripts\thinker_pin_header.py generates from the resolver's table (work\thinker-repin\thinker_sites_v<X.Y>.json),
which thinker_resolve.py writes from the official DLL and its release source. This module holds that chain:

  * the header is exactly what the pinned table gives (and test_thinker_resolve.py: regenerating the table, and
    then the header, from the official DLL reproduces both checked-in files);
  * the values the C++ now compiles equal the pin's fixture entry byte for byte (work\tests\thinker_pin_truth.json):
    for 5.5 and 5.6 parsed from the last commit whose sources still held the offsets as hand-copied literals, an
    independent copy; for a pin born from the resolver (5.6.1 on) parsed from its reviewed pin commit, a record of
    what was reviewed (work\thinker-repin\README.md step 6) that holds later edits to it;
  * the naked stubs' frame operands and replayed instructions -- code, never generated -- equal the table;
  * no thinker.dll offset of uimod's own in the Thinker half; and no table offset in any uimod source (comments included: a number in a
    comment goes stale on a re-pin); in the Thinker half and the headers it includes, no number in thinker.dll's address range in the Thinker half's code or the
    headers it includes, every byte check / detour length / jmp length there a header name, no literal length (but a
    dword's 4 and a call's 5) and no literal offset past an instruction's encoding on a thinker.dll pointer or a
    header name, and every header name used (an assert is no use).

What stays code, not table: the x86 encodings the C++ matches and writes (E8 / E9 rel32, FF 15 abs32, the C7 44 24 08
store before label_pop_size, 90 padding) and the 0xC0-byte window ZocPortsLookRight scans zoc_move for its zoc_sea call.
A re-pin that changes those is a change in kind.

No game, no DLL: the header, the table json, the fixture and the sources only (and git, for one check).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "scripts"))
import thinker_pin_header as H  # noqa: E402
import thinker_pin_truth as PT  # noqa: E402
import thinker_resolve as R  # noqa: E402  (_norm: one spelling of an x86 instruction)
import version as V  # noqa: E402

import thinker_pin_src as PS  # noqa: E402
import os  # noqa: E402

SRC = ROOT / "src" / "uimod" / "src"
HALF = ("thinkeraivis.cpp", "thinkertext.cpp", "thinkerport.cpp")   # thinkerport.cpp: Thinker's own ports (5.6.2 on)
PIN = "v" + V.THINKER_SUPPORTED_VERSION


def _skip(msg: str) -> None:
    if os.environ.get("LONGEVITY_REQUIRE_E2E"):
        pytest.fail(msg + " -- LONGEVITY_REQUIRE_E2E is set, so this is a failure, not a skip.")
    pytest.skip(msg)


@pytest.fixture(scope="module")
def doc() -> dict:
    """The resolver's table of the pinned build (work\\thinker-repin, not part of an exported source tree)."""
    if not H.table_path().exists():
        _skip(f"{H.table_path().relative_to(ROOT)} not present (an exported tree)")
    return json.loads(H.table_path().read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def compiled() -> dict:
    """What the compiler sees: thinker_pin.h's values (the guard needs no json)."""
    return PT.parse_header(H.HEADER.read_text(encoding="utf-8"))


#: an integer literal as C++ (suffixes, digit separators) or MASM (`08EA99h`, inline asm) writes it
_SUFFIX = r"(?:[uU]?[iI](?:8|16|32|64)|[uUlLzZ]+|_\w+)?"   # C++ / MSVC suffixes and user-defined literals
_NUM = re.compile(rf"\b(?:0[xX][0-9A-Fa-f']+|0[bB][01']+|\d[\d']*){_SUFFIX}\b|\b\d[0-9A-Fa-f]*[hH]\b")


def _ints(text: str) -> list[tuple[str, int]]:
    out = []
    for m in _NUM.finditer(text):
        tok = m.group(0)
        t = tok.replace("'", "")
        if t[-1] in "hH" and not t.lower().startswith("0x") and re.fullmatch(r"\d[0-9A-Fa-f]*[hH]", t):
            v = int(t[:-1], 16)
        else:
            t = re.sub(r"(?:[uU]?[iI](?:8|16|32|64)|[uUlLzZ]+|_\w+)$", "", t) if not t.lower().startswith("0x") else \
                re.sub(r"(?:[uU]?[iI](?:8|16|32|64)|[uUlLzZ]+|_\w+)$", "", t)
            v = (int(t, 8) if re.fullmatch(r"0[0-7]+", t) else int(t, 16) if t[:2].lower() == "0x"
                 else int(t[2:], 2) if t[:2].lower() == "0b" else int(t, 10))
        out.append((tok, v))
    return out


def _code(text: str) -> str:
    """C++ with comments and string literals removed (what the compiler turns into numbers)."""
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    return re.sub(r'"(?:\\.|[^"\\])*"', '""', text)


def _offsets(table: dict) -> set[int]:
    """Every thinker.dll offset the table holds (sites, functions, cells, witnesses, rows), >= 0x1000."""
    out: set[int] = set()

    def walk(v, key=""):
        if isinstance(v, bool):
            return
        if isinstance(v, int):
            if v >= 0x1000:
                out.add(v)
        elif isinstance(v, list):
            for x in v:
                walk(x, key)
        elif isinstance(v, dict):
            for k, x in v.items():
                if k in ("rva", "site") or isinstance(x, (dict, list)):
                    walk(x, k)

    for k, v in table.items():
        if not k.startswith(("pin.", "aivis.len.", "aivis.imm.")) and not k.endswith("DetourLen"):
            walk(v, k)
    return out


def _uimod_sources():
    """Every text file under src\\uimod (any extension: a .inc or .txt can be #included), the build output and the
    vendored third-party tree aside."""
    for f in sorted((ROOT / "src" / "uimod").rglob("*")):
        rel = f.relative_to(ROOT / "src" / "uimod").parts
        if not f.is_file() or f.name == "thinker_pin.h" or rel[0] in ("build", "third_party"):
            continue
        if _text(f) is None:
            continue                                   # binary (an icon, a resource)
        yield f


def _text(f: Path) -> str | None:
    """A source file's text in any encoding cl reads (UTF-16 with or without a BOM included); None for a binary."""
    data = f.read_bytes()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    if b"\0" not in data[:8192]:
        return data.decode("utf-8", errors="replace")
    for enc in ("utf-16-le", "utf-16-be"):
        try:
            t = data.decode(enc)
        except UnicodeDecodeError:
            continue
        if sum(ch.isprintable() or ch in "\r\n\t" for ch in t[:4096]) > 0.95 * min(len(t), 4096):
            return t
    return None


def _joined(text: str) -> str:
    """Backslash-newline splices removed first, as the preprocessor does."""
    return re.sub(r"\\\r?\n", "", text)


# ---- the chain: table -> header, header == the hand-found pin -------------------------------------------------------
def test_the_header_is_what_the_pinned_table_gives(doc):
    assert H.HEADER.read_text(encoding="utf-8") == H.render(doc, H.table_path().name), \
        "thinker_pin.h is stale: py work\\scripts\\thinker_pin_header.py --write"


def test_the_table_is_the_runtime_pins(doc):
    """The header's table belongs to the build version.h / version.py pin, by its own resolver run (no inherited
    rulings), and to the DLL the fixture entry and the resolver's rulings name."""
    b = doc["build"]
    fx = PT.load_fixture()["builds"][PIN]
    assert b["version"] == V.THINKER_SUPPORTED_VERSION and b["rulings"] == PIN and not b["rulings_inherited"]
    assert int(b["stamp"], 16) == V.THINKER_SUPPORTED_STAMP and int(b["size_of_image"], 16) == V.THINKER_SUPPORTED_IMAGE_SIZE
    assert b["md5"] == fx["md5"] == R.RULINGS[PIN]["md5"] == PT.BUILDS[PIN]["md5"]
    assert R.LATEST_PIN == PIN, "a new build inherits the current pin's rulings by default"
    h = H.HEADER.read_text(encoding="utf-8")
    assert f"UIMOD_THINKER_SUPPORTED_STAMP == 0x{V.THINKER_SUPPORTED_STAMP:X}u" in h     # and the compiler holds it
    assert f"UIMOD_THINKER_SUPPORTED_IMAGE_SIZE == 0x{V.THINKER_SUPPORTED_IMAGE_SIZE:X}u" in h


def test_the_compiled_values_equal_the_pins_fixture_entry_byte_for_byte():
    """What uimod now compiles (thinker_pin.h's values, the stubs' code) equals the pin's fixture entry -- every
    offset, length, byte, witness and row -- with no tolerance: replays compared as written. For a hand-found pin
    (5.5, 5.6) the entry is an independent copy; for a resolver-born one it is the reviewed pin commit's own values."""
    fx = PT.load_fixture()["builds"][PIN]
    assert PT.parse_tree(ROOT) == fx["table"]


@pytest.mark.parametrize("build", sorted(PT.REFS))
def test_each_fixture_entry_is_what_its_ref_says_it_is(build):
    """A hand-found build's entry (5.5, 5.6) was parsed from a commit whose sources still held the offsets as literals
    (not from this header), so for those the comparisons with the resolver are between two independent copies. A
    later build's ref is its resolver-born pin commit: it reads thinker_pin.h, and its entry is a record."""
    ref = PT.load_fixture()["builds"][build]["ref"]
    r = subprocess.run(["git", "-C", str(ROOT), "show", f"{ref}:src/uimod/src/thinkeraivis.cpp"], capture_output=True,
                       text=True, encoding="utf-8")
    if r.returncode != 0:
        _skip(f"git history without {ref} (an exported tree)")
    if build in PT.HAND_PINNED:
        assert '#include "thinker_pin.h"' not in r.stdout and "constexpr uint32_t kAtWar = 0x" in r.stdout
    else:
        assert '#include "thinker_pin.h"' in r.stdout and "constexpr uint32_t kAtWar = 0x" not in r.stdout


def test_the_stub_code_equals_the_table(doc):
    """The naked stubs are code: their frame operands and replayed instructions are written by hand and held equal to
    the table here (a change there is a change in kind: the stub is rewritten, never generated)."""
    tab = PT.from_json(doc["table"])
    cpp = PT.parse_tree(ROOT)
    shape = lambda t: {k for k in t if k.startswith(("aivis.Stub", "aivis.replay."))}   # noqa: E731
    assert shape(cpp) == shape(tab)
    for k in shape(tab):
        got = R._norm(cpp[k]) if k.startswith("aivis.replay.") else cpp[k]
        assert got == tab[k], k


ROUTE_STUBS = ("PathFindOcc1", "PathFindOcc2", "PathMoveOcc")


def _tile_registers(src: str, stub: str) -> dict[str, str]:
    """The register each of a route stub's three uses of the tile names: its own unit-bit test, the argument it passes
    to PathTileHiddenT, and the replayed instructions (every other read of the tile's items included)."""
    m = re.search(rf"__declspec\(naked\) void Stub{stub}T\(\)\s*\{{\s*__asm\s*\{{(.*?)\}}\s*\}}", src, re.S)
    lines = [re.sub(r"\s+", " ", ln.split("//")[0]).strip() for ln in m.group(1).splitlines()]
    lines = [ln for ln in lines if ln]
    test = re.fullmatch(r"test byte ptr \[(e[a-z]{2}) \+ 8\], [23]", lines[0])
    push = re.fullmatch(r"push (e[a-z]{2})", lines[lines.index("call PathTileHiddenT") - 1])
    rest = {r for ln in lines[1:] for r in re.findall(r"\[(e[a-z]{2}) \+ 8\]", ln)}
    assert test and push and len(rest) == 1, (stub, lines)
    return {"the leading test": test.group(1), "the pushed argument": push.group(1), "the replay": rest.pop()}


@pytest.mark.parametrize("stub", ROUTE_STUBS)
def test_a_route_stub_names_the_tables_tile_register_everywhere(doc, stub):
    """The tile's register is in three places of each occupancy stub; the table's replay key names it. A re-pin that
    updates only the replayed instruction leaves a stub that tests, or passes on, another register."""
    want = re.search(r"\[(e[a-z]{2})\+8\]", doc["table"][f"aivis.replay.k{stub}Site"]).group(1)
    src = (SRC / "thinkeraivis.cpp").read_text(encoding="utf-8")
    assert _tile_registers(src, stub) == dict.fromkeys(("the leading test", "the pushed argument", "the replay"), want)
    # and each place alone is noticed: another register there, the other two as they are
    body = src[src.index(f"void Stub{stub}T()"):]
    body = body[:body.index("\n}\n")]
    items = [m.start() for m in re.finditer(rf"\[{want} \+ 8\]", body)]
    push = re.search(rf"push  {want}\n\s*call  PathTileHiddenT", body).start() + len("push  ")
    for at in (items[0] + 1, push, items[-1] + 1):
        bad = src.replace(body, body[:at] + "esi" + body[at + 3:])
        try:
            got = set(_tile_registers(bad, stub).values())
        except AssertionError:
            continue                                         # (the replay's reads disagree among themselves)
        assert got == {want, "esi"}


# ---- the guard: no thinker.dll offset of uimod's own ---------------------------------------------------------------
def test_no_table_offset_anywhere_outside_the_header(compiled):
    vals = _offsets(compiled)
    assert len(vals) > 70
    hits = []
    for f in _uimod_sources():
        for i, ln in enumerate(_joined(_text(f)).splitlines(), 1):
            for tok, v in _ints(ln):
                if v in vals:
                    hits.append(f"{f.relative_to(ROOT)}:{i}: {tok}")
    assert not hits, "thinker.dll offsets outside thinker_pin.h (use its name; a comment names the site):\n" + "\n".join(hits)


@pytest.mark.parametrize("name", HALF)
def test_no_number_in_thinker_dlls_range_in_the_thinker_half(name):
    """Code of the Thinker half and of every header it includes: no literal in [0x1000, SizeOfImage) -- an offset into
    thinker.dll -- and no `+0x....` offset notation in the half's comments (an unnamed site a re-pin leaves stale)."""
    src = (SRC / name).read_text(encoding="utf-8")
    bad = []
    for g in sorted(_include_closure(SRC / name) - {SRC / name}):
        for i, ln in enumerate(_code(_joined(_text(g))).splitlines(), 1):
            for tok, v in _ints(ln):
                if 0x1000 <= v < V.THINKER_SUPPORTED_IMAGE_SIZE and not re.fullmatch(r"0[xX]F+", tok, re.I):
                    bad.append(f"{g.name}:{i}: {tok}")
    for i, ln in enumerate(_code(src).splitlines(), 1):
        for tok, v in _ints(ln):
            if 0x1000 <= v < V.THINKER_SUPPORTED_IMAGE_SIZE and not re.fullmatch(r"0[xX]F+", tok, re.I):   # 0xFFFF: a mask
                bad.append(f"{name}:{i}: {tok}")
    for i, ln in enumerate(src.splitlines(), 1):
        if re.search(r"(?:^|[^\w\]])\+ ?0x[0-9A-Fa-f]{4,6}\b", ln):
            bad.append(f"{name}:{i}: {ln.strip()[:90]}")
    assert not bad, "\n".join(bad)


#: an integer or character literal, in any spelling C++ / MSVC accept
_LIT = r"(?:0[xX][0-9A-Fa-f']+|0[bB][01']+|\d[\d']*)(?:[uU]?[iI](?:8|16|32|64)|[uUlLzZ]+|_\w+)?|'(?:\\.|[^'\\])+'"


def _lit_value(tok: str) -> int | None:
    if tok.startswith("'"):
        return None                                        # a char literal: no length / offset is spelled that way
    return _ints(tok)[0][1] if _ints(tok) else None


def _balanced_args(code: str, fname: str) -> list[str]:
    """The argument text of every call `fname(...)`, parentheses balanced."""
    out = []
    for m in re.finditer(rf"\b{fname}\s*\(", code):
        i, d = m.end(), 1
        while i < len(code) and d:
            d += {"(": 1, ")": -1}.get(code[i], 0)
            i += 1
        out.append(code[m.end():i - 1])
    return out


def _length_violations(aivis: str, text: str, port: str) -> list[str]:
    """Every way the halves (their source text) spell a thinker.dll length, offset or byte check of their own."""
    h = PS.header_ns("aivis")
    names = set(re.findall(r"^(?:constexpr|const) \w+ (k\w+)", h, re.M))
    hnames = names | set(re.findall(r"^(?:constexpr|const) \w+ (k\w+)", PS.header_ns("text"), re.M)) | \
        set(re.findall(r"^(?:constexpr|const) \w+ (k\w+)", PS.header_ns("ports"), re.M))
    code, t, p = _code(_joined(aivis)), _code(_joined(text)), _code(_joined(port))
    bad = []
    # byte checks: BytesAtT takes one named witness, never a literal or a Witness built here
    calls = _balanced_args(code, "BytesAtT")
    if not calls:
        bad.append("thinkeraivis.cpp: no BytesAtT call")
    bad += [f"thinkeraivis.cpp: BytesAtT({c})" for c in calls if c.strip() not in names and c.strip() != "const Witness& w"]
    for label, c in (("thinkeraivis.cpp", code), ("thinkertext.cpp", t), ("thinkerport.cpp", p)):
        if re.search(r"\bWitness\s*[({]", c):
            bad.append(f"{label}: a Witness built in the C++ (the header's are the only ones)")
    # entry detours and mid-function jmps: their lengths are the table's
    lens = re.findall(r"DetourEntryN\(\s*g_base\s*\+\s*(\w+)\s*,\s*(\w+)\s*,", code)
    jmps = re.findall(r"siteJmp\(\s*(\w+)\s*,\s*(\w+)\s*,", code)
    slots = re.findall(r"DetourSlot\(\s*(\w+)\s*,\s*(\w+)\s*,\s*sizeof (\w+)\s*,", code)
    # (one mid-function jmp since 5.6.1: the nerve gate left with fix 3; 5.6.2 adds the route-finder's Path_zoc_path
    # detour and its three occupancy stubs, and brings the nerve gate back with fix 3, owner 2026-12-23; and the
    # single-player attack flags' mod_enemy_veh detour, owner 2026-12-24)
    if (len(lens), len(jmps), len(slots)) != (7, 5, 4):
        bad.append(f"thinkeraivis.cpp: detours {lens} jmps {jmps} slots {slots}")
    bad += [f"thinkeraivis.cpp: length {n} of {site}" for site, n in lens + jmps
            if not (site in names and n in names and n.endswith("Len"))]
    bad += [f"thinkeraivis.cpp: DetourSlot({site}, {head})" for site, head, head2 in slots
            if not (site in names and head == head2 and head in names)]
    # thinkerport.cpp: each port's displaced bytes are a header array and their length is its sizeof, in ONE table
    # (kPorts); the entry detour compares, copies and overwrites exactly that many
    heads = re.findall(r"\{\s*kVA_\w+\s*,\s*(k\w+)\s*,\s*(k\w+)\s*,\s*sizeof (k\w+)\s*,", p)
    pnames = set(re.findall(r"^(?:constexpr|const) \w+ (k\w+)", PS.header_ns("ports"), re.M))
    if len(heads) != 3:
        bad.append(f"thinkerport.cpp: kPorts rows {heads}")
    bad += [f"thinkerport.cpp: port row ({off}, {head}, sizeof {head2})" for off, head, head2 in heads
            if not (off in pnames and head in pnames and head == head2 == off + "Head")]
    for use in ("memcmp(fn, p.head, p.n)", "memcpy(tramp, fn, p.n)", "WriteCode(fn, patch, p.n)"):
        if _joined(p).count(use) != 1:
            bad.append(f"thinkerport.cpp: `{use}` not found once (the detour's compare / copy / write of the head)")
    for label, c in (("thinkeraivis.cpp", code), ("thinkertext.cpp", t), ("thinkerport.cpp", p)):
        # a compare / copy / write of thinker.dll bytes: as long as a header array (sizeof), a header length, a
        # parameter -- or a dword (4) / the 5-byte call; never another literal length, never bytes spelled in a string
        for fn in ("memcmp", "memcpy", "WriteCode", "WriteData"):
            for args in _balanced_args(c, fn):
                size = args.rsplit(",", 1)[-1].strip()
                if re.fullmatch(_LIT, size) and _lit_value(size) not in (4, 5):
                    bad.append(f"{label}: {fn}({args}): a literal length")
                if fn == "memcmp" and '""' in args:
                    bad.append(f"{label}: {fn}({args}): bytes spelled in a string")
        # a header name plus a literal is a private offset (only the x86 encodings: +4 past an imm32, +5 past a jmp)
        for m in re.finditer(rf"\b(k\w+)\s*[+-]\s*({_LIT})", c):
            if m.group(1) in hnames and _lit_value(m.group(2)) not in (4, 5):
                bad.append(f"{label}: {m.group(0)}")
        for m in re.finditer(rf"({_LIT})\s*\+\s*(?:g_base|b)\b", c):
            bad.append(f"{label}: {m.group(0)} (a literal added to thinker.dll's base)")
        # a pointer into thinker.dll plus (or indexed by) a literal past an instruction's encoding (8 or more):
        #   per function body, a local name means such a pointer only where that body sets it from g_base
        glob = {"g_base"} | {g for g in re.findall(r"\b(g_\w+)\s*=\s*g_base\b", c)}
        for body in _top_level_blocks(c):
            ptrs = glob | {"b", "base", "site", "fn"} | set(re.findall(r"\b(\w+)\s*=\s*g_base\b", body))
            consts = set(re.findall(rf"\b(?:const|constexpr)\s+[\w:]+\s+(\w+)\s*=\s*(?:{_LIT})\s*;", body))
            for m in re.finditer(r"\b([a-z_]\w*)\s*(?:\+|\[)\s*(\w+)\b", body):
                if m.group(1) in ptrs and m.group(2) in consts:
                    bad.append(f"{label}: {m.group(0)} (a named constant added to a thinker.dll pointer)")
            for m in re.finditer(rf"\b([a-z_]\w*)\s*(?:\+|\[)\s*({_LIT})", body):   # p + n, p[n]
                if re.search(r"\b(?:char|BYTE|u?int\w*|wchar_t|size_t)\s*\**\s*$", body[:m.start()]):
                    continue                                 # a declaration (`char s[768]`), not an access
                v = _lit_value(m.group(2))
                if m.group(1) in ptrs and (v is None or v >= 8):
                    bad.append(f"{label}: {m.group(0)}")
        if re.search(r"\b(?:g_base|b)\s*\+\s*(?:0x|\d|')", c):
            bad.append(f"{label}: thinker.dll indexed with a number")
    return bad


#: The named numeric constants the Thinker half declares itself (reviewed 2026-11-28: none is a thinker.dll offset,
#: length or byte; engine VAs `kVA_*` >= 0x400000 are allowed besides). A new one fails until it is reviewed here.
#: (kTableOffsetX / kTableOffsetY left with the counter-battery call's wrapper, owner 2026-12-05.)
HALF_CONSTANTS = {
    "thinkeraivis.cpp": {"kStamp", "kSizeOfImage", "kVehSize", "kNumResynchCalls", "kOff", "kStubs"},
    "thinkertext.cpp": {"kStamp", "kSizeOfImage", "kBaseCanvasNativeW", "kVersionLabel", "kLabelX",
                        "kLabelBottomMargin", "kStrBufLen"},
    # (reviewed 2026-12-20: the hook pairs a port takes and the pending calls it tracks; neither is a place in thinker.dll)
    "thinkerport.cpp": {"kStamp", "kSizeOfImage", "kMaxHooks", "kMaxFrames"},
}


@pytest.mark.parametrize("name", HALF)
def test_no_new_named_constant_in_the_halves(name):
    code = _code(_joined((SRC / name).read_text(encoding="utf-8")))
    declared = set()
    for m in re.finditer(r"\b(?:constexpr|const)\s+(?:unsigned\s+|signed\s+)?[\w:]+\s*\**\s+((?:k\w+\s*(?:\[\d*\])?\s*=\s*[^,;]*,\s*)*k\w+)\s*(?:\[\d*\])?\s*=", code):
        declared |= set(re.findall(r"\b(k\w+)\s*(?:\[\d*\])?\s*=", m.group(0)))
    engine = {n for n in declared if n.startswith("kVA_")}
    for n in engine:
        v = re.search(rf"\b{n}\s*=\s*(0x[0-9A-Fa-f]+)", code)
        assert v and int(v.group(1), 16) >= 0x400000, f"{name}: {n} is not an engine address"
    new = declared - engine - HALF_CONSTANTS[name]
    assert not new, f"{name}: named constants not reviewed (a private offset or length?): {sorted(new)}"


def test_every_check_and_length_in_the_thinker_half_is_a_header_name():
    bad = _length_violations(*((SRC / n).read_text(encoding="utf-8") for n in HALF))
    assert not bad, "\n".join(bad)


def _unused(name: str, src: str) -> list[str]:
    """The header names of its namespace a half's source does not use. An assert, a `(void)name;` and a `sizeof` of a
    call are no use."""
    ns = PS.NS[name]
    code = _code(_joined(src))
    code = re.sub(r"\bstatic_assert\s*\((?:[^()]|\([^()]*\))*\)\s*;", "", code)
    code = re.sub(r"\(\s*void\s*\)\s*\(?\s*\w+\s*\)?\s*;", "", code)
    code = re.sub(r"\bsizeof\s*\(\s*\w+\s*\((?:[^()]|\([^()]*\))*\)\s*\)", "", code)
    # a local that only stores a header name and is used nowhere else is no use of it (round 6)
    for m in list(re.finditer(r"\b(?:const\s+|constexpr\s+|static\s+)*[\w:]+\s*[*&]?\s*(\w+)\s*=\s*([^;]*);", code)):
        if len(re.findall(rf"\b{re.escape(m.group(1))}\b", code)) == 1:
            code = code.replace(m.group(0), "", 1)
    names = re.findall(r"^(?:constexpr|const) \w+ (k\w+)", PS.header_ns(ns), re.M)
    return [n for n in names if not re.search(rf"\b{n}\b", code)] if names else ["(no names)"]


@pytest.mark.parametrize("name", HALF)
def test_every_header_name_is_used_by_its_half(name):
    """A header value nobody reads would let a private copy stand beside it: every name is used by the half that
    includes its namespace (and each half includes the header and its namespace)."""
    ns = PS.NS[name]
    src = (SRC / name).read_text(encoding="utf-8")
    assert '#include "thinker_pin.h"' in src and f"using namespace thinker_pin::{ns};" in src
    unused = _unused(name, src)
    assert not unused, unused


#: wiring audit round 5: offsets and bytes of the half's own, spelled so that each moves with the DLL (the SHIFT test
#: in test_thinker_pin_exec.py cannot see a delta from a header name) or so that an earlier text rule missed it
RELATIVE = {
    "literal_first": ("thinkeraivis.cpp", "        g_tNetRevealResume = g_base + kNetRevealResume;",
                      "        g_tNetRevealResume = 9 + g_base + kNetRevealSite; (void)kNetRevealResume;"),
    "suffixed": ("thinkeraivis.cpp", "    memcpy(&immS, s + kModZocSeaImm, 4);", "    memcpy(&immS, s + 5u, 4); (void)kModZocSeaImm;"),
    "named_delta": ("thinkeraivis.cpp", "    memcpy(&immS, s + kModZocSeaImm, 4);",
                    "    constexpr size_t kSeaImmAt = 5;\n    memcpy(&immS, s + kSeaImmAt, 4); (void)kModZocSeaImm;"),
    "char_literal": ("thinkeraivis.cpp", "        g_tAskCancel = g_base + kAskCancel;",
                     "        g_tAskCancel = g_base + kAskSite + '\\x50'; (void)kAskCancel;"),
    "string_prologue": ("thinkeraivis.cpp", "memcmp(g_base + kOrderVeh, kOrderVehPrologue, sizeof kOrderVehPrologue)",
                        'memcmp(g_base + kOrderVeh, "\\x55\\xB8\\x3C\\x54\\x00\\x00", sizeof kOrderVehPrologue)'),
    "built_witness": ("thinkeraivis.cpp", "BytesAtT(kWAskCancel)",
                      'BytesAtT((Witness{ kAskCancel + 5, "5E 5F 5D 8D 61 FC C3" })) && sizeof(BytesAtT(kWAskCancel))'),
    "suffixed_length": ("thinkeraivis.cpp", "memcmp(g_base + kThinkerAirdrop, kThinkerAirdropPrologue, sizeof kThinkerAirdropPrologue)",
                        "memcmp(g_base + kThinkerAirdrop, kThinkerAirdropPrologue, 8u)"),
    # round 6: a dead local keeps the header name "used" beside a private named delta
    "dead_local": ("thinkeraivis.cpp", "    memcpy(&immA, a + kModZocAnyImm, 4);",
                   "    const size_t anyImm = kModZocAnyImm; (void)anyImm;\n    const size_t anyAt = 2;\n"
                   "    memcpy(&immA, a + anyAt, 4);"),
    # thinkerport.cpp (5.6.2): a private head length, a head of another port, a pointer beside the header's
    "port_literal_length": ("thinkerport.cpp", "memcmp(fn, p.head, p.n)", "memcmp(fn, p.head, 6)"),
    "port_other_head": ("thinkerport.cpp", "kVehTurn,   kVehTurnHead,   sizeof kVehTurnHead,",
                        "kVehTurn,   kHumanTurnHead, sizeof kHumanTurnHead,"),
    "port_short_copy": ("thinkerport.cpp", "    memcpy(tramp, fn, p.n);", "    memcpy(tramp, fn, 5);"),
    "port_pointer_delta": ("thinkerport.cpp", "reinterpret_cast<uintptr_t*>(g_base + kSlideHidePtr)",
                           "reinterpret_cast<uintptr_t*>(g_base + kSlideShowPtr - 4)"),
    "port_private_place": ("thinkerport.cpp", "g_base + kBaseWinOnStatus)", "g_base + 0x13D00)"),
}


@pytest.mark.parametrize("case", sorted(RELATIVE))
def test_a_private_length_offset_or_byte_check_is_refused(case):
    f, old, new = RELATIVE[case]
    srcs = {n: (SRC / n).read_text(encoding="utf-8").replace("\r\n", "\n") for n in HALF}
    assert srcs[f].count(old) == 1, case
    srcs[f] = srcs[f].replace(old, new)
    found = _length_violations(*(srcs[n] for n in HALF)) + _unused(f, srcs[f])
    assert found, f"{case}: the guard accepts it"


def test_no_header_name_is_redefined():
    """A header name means the header's value: no macro of that name anywhere in uimod's sources (a header included
    after thinker_pin.h would override it), and no declaration of it in the Thinker half (a local would shadow it)."""
    names = set()
    for ns in PS.NS.values():
        names |= set(re.findall(r"^(?:constexpr|const) \w+ (k\w+)", PS.header_ns(ns), re.M))
    hits = []
    for f in _uimod_sources():   # (comments removed first: `/**/ #define x` is still a directive)
        for m in re.finditer(r"^\s*#\s*define\s+(\w+)", _code(_joined(_text(f))), re.M):
            if m.group(1) in names:
                hits.append(f"{f.relative_to(ROOT)}: #define {m.group(1)}")
    for f in sorted({g for name in HALF for g in _include_closure(SRC / name)}):   # the halves and what they include
        code = _code(_joined(_text(f)))
        name = f.name
        for n in names:     # any initialisation, assignment or construction of the name, whatever declares it
            if re.search(rf"\b{n}\s*(?:=(?!=)|\{{|\(|\[[^\]]*\]\s*[={{])", code) or \
                    re.search(rf"\b(?:const|constexpr|static|auto|u?int\w*|size_t|BYTE|DWORD|uintptr_t|Witness|decltype\([^)]*\))"
                              rf"\s*[&*]?\s*{n}\s*;", code):
                hits.append(f"{name}: declares or assigns {n}")
    assert not hits, hits


def _top_level_blocks(code: str) -> list[str]:
    """The text of every outermost { } block that is a function body (a namespace's braces are walked through)."""
    out, depth, start = [], 0, None
    for m in re.finditer(r"\bnamespace\s*\w*\s*\{|[{}]", code):
        t = m.group(0)
        if t.startswith("namespace"):
            continue                                       # its body is top level
        if t == "{":
            if depth == 0:
                start = m.end()
            depth += 1
        else:
            depth -= 1
            if depth == 0 and start is not None:
                out.append(code[start:m.start()])
            depth = max(depth, 0)
    return out


def _include_closure(f: Path) -> set[Path]:
    """f and every uimod file it reaches through `#include "..."` (cl's lookup: the includer's folder)."""
    seen, todo = set(), [f]
    while todo:
        g = todo.pop()
        if g in seen or not g.is_file() or g.name == "thinker_pin.h":
            continue
        seen.add(g)
        text = re.sub(r"//[^\n]*", "", re.sub(r"/\*.*?\*/", " ", _joined(_text(g) or ""), flags=re.S))   # strings kept
        for m in re.finditer(r'^\s*#\s*include\s*"([^"]+)"', text, re.M):
            todo.append((g.parent / m.group(1)).resolve())
    return seen


def test_the_fixture_is_the_pinned_commits():
    """thinker_pin_truth.json is what thinker_pin_truth.parse_ref reads from each build's ref (for 5.5 and 5.6 two
    independent copies: the hand-copied literals there, the generated header here; for a later build the header as its
    reviewed pin commit had it)."""
    fx = PT.load_fixture()
    for b, e in fx["builds"].items():
        if subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", e["ref"]], capture_output=True).returncode:
            _skip(f"git history without {e['ref']} (an exported tree)")
        assert PT.parse_ref(e["ref"]) == e["table"], b


def test_the_header_parse_refuses_an_unknown_line():
    h = H.HEADER.read_text(encoding="utf-8")
    PT.parse_header(h)
    with pytest.raises(ValueError):
        PT.parse_header(h.replace("} // namespace aivis", "#define kAskResume 0xD9FC6\n} // namespace aivis"))


def test_only_the_thinker_half_includes_the_header():
    users = sorted(f.name for f in _uimod_sources() if '#include "thinker_pin.h"' in f.read_text(encoding="utf-8",
                                                                                                    errors="replace"))
    assert users == sorted(HALF), users


def test_the_number_scanner_reads_every_spelling():
    """Wiring audit 2026-11-28: a suffix, a digit separator or MASM hex hid an offset from the guard."""
    got = [v for _t, v in _ints("a = 0x8EA99u; b = 0x8'EA99; mov eax, 08EA99h; c = 584345UL; d = 09; e = 0777; "
                                "f = 0b10001110101010011001; g = 0xD39FCui64; h = 892871i32; i = 0xD39FC_o;")]
    assert got == [0x8EA99, 0x8EA99, 0x8EA99, 584345, 9, 0o777, 0x8EA99, 0xD39FC, 892871, 0xD39FC]


def test_a_stub_operand_in_another_spelling_never_matches():
    """Wiring audit round 2: `[ebp - 328 + 32]   // [ebp - 0x148]` read the comment's operand."""
    src = "__declspec(naked) void StubX()\n{\n    __asm {\n        push dword ptr [ebp - 328 + 32]   // [ebp - 0x148]\n" \
          "        push dword ptr [ebp - 0xD4]\n    }\n}\n"
    assert PT._stub_operands(src, "StubX") == ["NONCANONICAL [ebp - 328 + 32]", "ebp-0xD4"]


def test_a_spliced_header_line_is_refused():
    h = H.HEADER.read_text(encoding="utf-8")
    with pytest.raises(ValueError):
        PT.parse_header(h.replace("by name)\n", "by name) \\\n", 1))
