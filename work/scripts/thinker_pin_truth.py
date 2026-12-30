r"""thinker_pin_truth.py -- read the hand-found thinker.dll table out of uimod.dll's C++ sources.

Until 2026-11-28 uimod.dll pinned every site it patches inside thinker.dll as hand-copied hex constants in its sources
(thinkeraivis.cpp, thinkertext.cpp, leaderfree.cpp; prefs.cpp, thinkercompat.cpp and hudmovesfix.cpp follow Thinker's
own E8 / E9 at engine sites at run time and pin no thinker.dll offset). Since then those values come from the
generated thinker_pin.h (the re-pin resolver's table); the naked stubs' code stays in the .cpp. This module parses
either form into one flat table of named values, the same names the resolver (thinker_resolve.py) produces, so the
two can be compared exactly.

It is the GROUND TRUTH side of the re-pin resolver: the 5.5 table is master's sources at the 5.5 pin, the 5.6 table
the 5.6 pin's sources before its merge -- both from before the wiring, when the values were found and copied by hand
(HAND_PINNED). A build pinned since then (5.6.1 on) is born from the resolver: its entry is its reviewed pin commit's
sources read back through thinker_pin.h, added only once the table's values have been checked against the
disassembly (work\thinker-repin\README.md step 6). Such an entry records what was reviewed; it proves nothing by
itself, and the tests say so where they compare with it.
`--write` regenerates work\tests\thinker_pin_truth.json from those git refs (read with `git show`; nothing is
checked out). A test re-parses the sources of the CURRENT checkout (now through thinker_pin.h) and requires them to
equal the fixture's entry for the build they pin (version.h), byte for byte.

Value kinds in the table:
  int                 an image-relative offset (RVA) or a length
  list[int]           an ordered list of offsets (call-site arrays)
  "hex bytes"         expected bytes; "??" marks a byte the code accepts as any value (a relocated immediate it
                      range-checks instead)
  {"rva", "bytes"}    a BytesAtT witness: the bytes uimod.dll requires at that offset
  str                 a register name, or a frame operand of a naked stub ("ebp-0xD8")

    py work\scripts\thinker_pin_truth.py --show v5.5          # print one build's table (from its git ref)
    py work\scripts\thinker_pin_truth.py --write              # regenerate the fixture from both refs
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = "src/uimod/src"
FIXTURE = ROOT / "work" / "tests" / "thinker_pin_truth.json"

#: the git ref whose sources pin each official build (5.6: until that branch is merged, then master's history)
REFS = {"v5.5": "9f1029ff7da657416eaa336d767b25308668e688", "v5.6": "35ff54aa545cfec297a2c8792380747924f4e713",   # 5.6: the pin's last commit before its merge (a63f4af); both are in the private history
        "v5.6.1": "4e197882616af1aeba73b7ac4fcf3822d493d782",   # the reviewed 5.6.1 pin commit (resolver-born: it reads thinker_pin.h); 4e197882: + kSpotLoc / kSiteZocReveal / kSiteRollReveal, checked against the disassembly 2026-12-06
        "v5.6.2": "1ac0433755f2d32de5f86665a392a10287c2fc4a"}   # the 5.6.2 pin commit (resolver-born) with the single-player attack flags (1ac04337: the two call sites named as constants after the round-8 review, no table value changed; before that da77b77a: + kModEnemyVeh / kModEnemyVehDetourLen / kModEnemyVehPrologue, owner 2026-12-24; first recorded at 94b1d723, then the two engine call sites written at the install compare and the OFF line through ThinkerOwnFixesOff, no table value changed); before that a4bc5f69, the 5.6.2 pin commit (resolver-born) after the second narrow check (a4bc5f69: the data tables became constexpr int, values unchanged); before that bfc0a7d5, the 5.6.2 pin commit (resolver-born) after the narrow check of the review fixes (bfc0a7d5: no table value changed; the install also copies thinker.dll's TableRange to check the scan count fits uimod's arrays); before that 4dae57a4, after the review of fixes 2 and 3 (4dae57a4): its 5 new values, the tables uimod compares with thinker.dll at install (kTableOffsetXAt 0x13E9E0, kTableOffsetYAt 0x13E540, kTableRangeAt 0x13EE80 -- action_destroy's -- and kFightOffsetXAt 0x13F5A0, kFightOffsetYAt 0x13F100 -- mod_battle_fight's own copies), independently disassembled 2026-12-23; before that ef075409 (fixes 2 and 3 returned on PR 18's design, owner 2026-12-23): its 15 new values (kThinkerStackFix 0xC36F0, kBombDefendCall 0xDB852 and StubBombDefendT's three frame operands, kThinkerVehSkip 0xC5FD0, the nerve site 0xE3DCF / resume 0xE3DD5 / join 0xE3E1F with its length and StubNerveGateT's replay, kDuelCall 0xDBA14, the three scan tables at .rdata +0x13E9E0 / +0x13E540 / +0x13EE80 equal to path.h, and the clamp bound 8) independently disassembled from the official bytes 2026-12-23, four of them also read by thinker_plain.py; no other value, check or write changed from 9f92b0f0. Before that: 9f92b0f0, the joined retarget as of the join's fix round (9f92b0f0: no table value, check or write changed from f906f1e0 -- RouteFixOff's log line names the AI's routes, and thinkerport.cpp writes one line when a port's hook first runs); the joined retarget (the route-finder, ports and picker packages merged) carries c11fa2d6's 73 values unchanged (checked against the 5.6.2 disassembly 2026-12-20); + the route-finder group (aivis.route), its 24 values checked against the disassembly 2026-12-20 (2ca80753; 51d26746: the same values, the stubs installed on their own checks); + the ports namespace (9 values, 7f124361), read against the disassembly by the package that added them and executed on the official bytes (test_thinker_port_exec.py); all 33 values new with the joined retarget (the route-finder group's 24 and these 9) were then independently disassembled by the review of the joined branch, 2026-12-20 (work\thinker-repin\README.md step 6)
#: the official builds (MD5 of thinker.dll from the author's release zip) and the PE identity uimod.dll pins
BUILDS = {"v5.5": {"md5": "5af21362f345b94e1c9a5f6af7d605c6"}, "v5.6": {"md5": "b9f70fa77f2a501e6405b07fb79f8e76"},
          "v5.6.1": {"md5": "a002cc7cdd35d3dd6faa76c87ba840de"}, "v5.6.2": {"md5": "6c3ef39050ab26c22a3d3db8943cdd77"}}
#: the builds whose ref holds the offsets as hand-copied literals: an independent copy of what the resolver finds.
#: Every later build's ref is its reviewed, resolver-born pin commit (it reads thinker_pin.h).
HAND_PINNED = ("v5.5", "v5.6")

AIVIS_CONSTS = [
    "kAtWar", "kNonAllyInTile", "kStackSearch", "kAllowCombat", "kOrderVeh", "kModEnemyMove", "kEnemyMovePtr",
    "kModBattleFight", "kSitePillageFight", "kPillageWitness", "kHasPact", "kThinkerAirdrop", "kSiteAirdropPact",
    "kAirdropPactWitness", "kModZocAny", "kModZocVeh", "kModZocSea", "kModZocMove", "kSiteZocMoveGate",
    "kRevealSite", "kRevealResume", "kBombScanCall", "kModStackCheck", "kDestroySkipCall", "kThinkerVehSkip",
    "kThinkerDestroy", "kNerveSite", "kNerveResume", "kNerveJoin", "kArtySpCall", "kArtyNetCall", "kAskSite",
    "kAskResume", "kAskCancel", "kThinkerAirdropDetourLen",
    # the network game's sync diagnostics (netsync; 5.6 and later)
    "kThinkerFactionUpkeep", "kThinkerEnemyTurn", "kModBattleFight2", "kNetSynchPtr", "kNetRevealSite", "kNetRevealResume",
]
AIVIS_ARRAYS = ["kSitesNonAlly", "kSitesStackSearch", "kSitesAllowCombat", "kNetResynchCalls"]
AIVIS_BYTES = ["kOrderVehPrologue", "kZocAnyHead", "kZocVehHead", "kZocSeaHead", "kPillageWitnessBytes",
               "kAirdropPactWitnessBytes", "kThinkerAirdropPrologue",
               "kFactionUpkeepHead", "kEnemyTurnHead", "kBattleFight2Head", "kDestroyHead"]
AIVIS_STUBS = ["StubCombatRevealT", "StubBombardStackCheckT", "StubNerveGateT", "StubPreAttackT", "StubNetRevealT",
               "StubBombDefendT",   # fix 2's scan stub from Thinker 5.6.1 on (the stack_fix call)
               # the route-finder's occupancy stubs (Thinker 5.6.2 on)
               "StubPathFindOcc1T", "StubPathFindOcc2T", "StubPathMoveOccT"]
TEXT_CONSTS = ["kPtrWriteL3", "kPtrWriteRightL5", "kLabelPopSize", "kLabelPopSizeRef"]
LF_CONSTS = ["kThCall", "kThPushes", "kThPointer", "kThLabel", "kThImage", "kThSetSlot", "kThReadSlot"]
LF_BYTES = ["kExpectThSetSlot", "kExpectThReadSlot"]


def git_show(ref: str, path: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), "show", f"{ref}:{path}"], check=True, capture_output=True,
                          text=True, encoding="utf-8").stdout


def _hexint(s: str) -> int:
    return int(s, 16) if s.lower().startswith("0x") else int(s)


def _const(src: str, name: str) -> int | None:
    m = re.search(rf"\b{name}\s*=\s*(0x[0-9A-Fa-f]+|\d+)\s*[;,]", src)
    return _hexint(m.group(1)) if m else None


def _array(src: str, name: str) -> list[int] | None:
    m = re.search(rf"\b{name}\[\d*\]\s*=\s*\{{([^}}]*)\}}", src)
    return [int(x, 16) for x in re.findall(r"0x[0-9A-Fa-f]+", m.group(1))] if m else None


def _bytes(src: str, name: str) -> str | None:
    m = re.search(rf"\b{name}\[\d*\]\s*=\s*\{{([^}}]*)\}}", src)
    return " ".join(f"{int(x, 16):02X}" for x in re.findall(r"0x([0-9A-Fa-f]{1,2})\b", m.group(1))) if m else None


def _stub_operands(src: str, stub: str) -> list[str] | None:
    """The frame operands a naked stub reads ([ebp - 0x..] / [esp + 0x..]), in source order -- comments removed, and
    any frame operand in another spelling (decimal, an expression) reported as NONCANONICAL so it can never match."""
    m = re.search(rf"__declspec\(naked\)\s+(?:void\s+)?{stub}\(\)\s*\{{\s*__asm\s*\{{(.*?)\}}\s*\}}", src, re.S)
    if not m:
        return None
    body = "\n".join(ln.split("//")[0].split(";")[0] for ln in m.group(1).splitlines())
    out = []
    for op in re.findall(r"\[[^\]]*\b(?:ebp|esp)\b[^\]]*\]", body):
        c = re.fullmatch(r"\[\s*(ebp|esp)\s*([-+])\s*(0x[0-9A-Fa-f]+|\d+)\s*\]", op)   # one literal, hex or decimal
        out.append(f"{c.group(1)}{c.group(2)}0x{int(c.group(3), 0):X}" if c else f"NONCANONICAL {op}")
    return out


def _defines(version_h: str) -> dict:
    d = {}
    for k in ("UIMOD_THINKER_SUPPORTED_STAMP", "UIMOD_THINKER_SUPPORTED_IMAGE_SIZE"):
        m = re.search(rf"#define\s+{k}\s+(0x[0-9A-Fa-f]+)", version_h)
        d[k] = int(m.group(1), 16) if m else None
    m = re.search(r'#define\s+UIMOD_THINKER_SUPPORTED_VERSION\s+"([^"]+)"', version_h)
    d["UIMOD_THINKER_SUPPORTED_VERSION"] = m.group(1) if m else None
    return d


HEADER = f"{SRC}/thinker_pin.h"


def parse(read) -> dict:
    """`read(relpath) -> text` for the sources of one checkout; returns the flat table. A checkout whose
    thinkeraivis.cpp includes the generated thinker_pin.h reads its values from that header (parse_wired); an older one
    holds them as hand-copied literals (the git refs the fixture is made from)."""
    a = read(f"{SRC}/thinkeraivis.cpp")
    if '#include "thinker_pin.h"' in a:
        return parse_wired(read)
    t: dict = {}
    v = _defines(read(f"{SRC}/version.h"))
    t["pin.stamp"] = v["UIMOD_THINKER_SUPPORTED_STAMP"]
    t["pin.size_of_image"] = v["UIMOD_THINKER_SUPPORTED_IMAGE_SIZE"]

    for n in AIVIS_CONSTS:
        x = _const(a, n)
        if x is not None:
            t[f"aivis.{n}"] = x
    for n in AIVIS_ARRAYS:
        x = _array(a, n)
        if x is not None:
            t[f"aivis.{n}"] = x
    for n in AIVIS_BYTES:
        x = _bytes(a, n)
        if x is not None:
            t[f"aivis.{n}"] = x
    # 5.5 checked action_airdrop's `push ebp ; mov edx, imm32 ; push edi ; push esi ; push ebx ; sub esp,..` inline
    # (imm32 range-checked) and detoured six bytes with DetourEntry6; 5.6 names the prologue and its length.
    if "aivis.kThinkerAirdropPrologue" not in t and "DetourEntry6(g_base + kThinkerAirdrop" in a:
        assert "a[0] != 0x55 || a[1] != 0xBA" in a and "{ 0x57, 0x56, 0x53, 0x83 }" in a
        t["aivis.kThinkerAirdropPrologue"] = "55 BA ?? ?? ?? ?? 57 56 53 83"
        t["aivis.kThinkerAirdropDetourLen"] = 6
    for m in re.finditer(r"\{\s*(0x[0-9A-Fa-f]+),\s*\"(\w+)\",\s*&(Stub\w+),\s*(0x[0-9A-Fa-f]+),\s*\{([^}]*)\}\s*\}", a):
        reg = m.group(2)
        t[f"aivis.kStubs.{reg}.site"] = int(m.group(1), 16)
        t[f"aivis.kStubs.{reg}.witness"] = int(m.group(4), 16)
        t[f"aivis.kStubs.{reg}.bytes"] = " ".join(f"{int(b, 16):02X}" for b in re.findall(r"0x([0-9A-Fa-f]{2})", m.group(5)))
    names = {n: t[f"aivis.{n}"] for n in AIVIS_CONSTS if f"aivis.{n}" in t}
    chk = []
    for m in re.finditer(r"BytesAtT\(\s*(\w+)\s*,\s*((?:\"[0-9A-Fa-f ]*\"\s*)+)\)", a):   # adjacent literals join
        rva = int(m.group(1), 16) if m.group(1).startswith("0x") else names[m.group(1)]
        hexs = " ".join("".join(re.findall(r"\"([0-9A-Fa-f ]*)\"", m.group(2))).split())
        chk.append({"rva": rva, "bytes": hexs.upper()})
    t["aivis.BytesAtT"] = sorted({(c["rva"], c["bytes"]): c for c in chk}.values(), key=lambda c: (c["rva"], c["bytes"]))
    _code_shape(a, t)
    # the lengths the C++ hard-codes: entry detours and mid-function jmp sites
    for m in re.finditer(r"DetourEntry6\(\s*g_base\s*\+\s*(k\w+)", a):
        if m.group(1) != "kThinkerAirdrop":                 # carried as aivis.kThinkerAirdropDetourLen
            t[f"aivis.len.{m.group(1)}"] = 6
    for m in re.finditer(r"DetourEntryN\(\s*g_base\s*\+\s*(k\w+)\s*,\s*(\d+)\s*,", a):
        t[f"aivis.len.{m.group(1)}"] = int(m.group(2))
    for m in re.finditer(r"siteJmp\(\s*(k\w+)\s*,\s*(\d+)\s*,", a):
        t[f"aivis.len.{m.group(1)}"] = int(m.group(2))
    # the reveal stub's jmp is written inline: `BYTE patch[N] = { 0xE9, ... }` then the rel32 to StubNetRevealT
    m = re.search(r"BYTE patch\[(\d+)\]\s*=\s*\{\s*0xE9[^}]*\};\s*const int32_t rel = [^;]*&StubNetRevealT\)\s*-\s*"
                  r"\(g_base \+ kNetRevealSite \+ 5\)", a)
    if m:
        t["aivis.len.kNetRevealSite"] = int(m.group(1))
    # where the C++ reads each ZOC port's NearbyTiles immediate (memcpy(&imm, a + 2, 4) with a = g_base + kModZocAny)
    assigns = [(m.start(), m.group(1), m.group(2))
               for m in re.finditer(r"const BYTE\*\s+(\w+)\s*=\s*g_base\s*\+\s*(k\w+)\s*;", a)]
    for m in re.finditer(r"memcpy\(\s*&imm\w*\s*,\s*(\w+)\s*\+\s*(\d+)\s*,\s*4\s*\)", a):
        before = [k for pos, v, k in assigns if v == m.group(1) and pos < m.start()]   # the nearest assignment above
        if before:
            t[f"aivis.imm.{before[-1]}"] = int(m.group(2))

    x = read(f"{SRC}/thinkertext.cpp")
    for n in TEXT_CONSTS:
        t[f"text.{n}"] = _const(x, n)
    rows = re.findall(r"\{\s*(0x[0-9A-Fa-f]+),\s*(kPtr\w+),\s*'(\w)',\s*\"([^\"]*)\"\s*\}", x)
    t["text.kSites"] = [{"site": int(s, 16), "ptr": p, "mode": md, "what": w} for s, p, md, w in rows]
    _leaderfree(read, t)
    return t


def _code_shape(a: str, t: dict) -> None:
    """What the naked stubs ARE (code, never generated): the frame operands each reads, and the instructions each
    mid-function stub replays -- the run of mov / movzx lines right before its `jmp [g_t<X>Resume]` (one for the
    nerve and ask stubs, two for the reveal stub), joined with " ; "; with no such run, the one line before."""
    for s in AIVIS_STUBS:
        ops = _stub_operands(a, s)
        if ops is not None:
            t[f"aivis.{s}"] = ops
    for m in re.finditer(r"__declspec\(naked\)\s+(?:void\s+)?\w+\(\)\s*\{\s*__asm\s*\{(.*?)\}\s*\}", a, re.S):
        lines = [ln.split("//")[0].strip() for ln in m.group(1).splitlines()]
        lines = [ln for ln in lines if ln]
        for i, ln in enumerate(lines):
            r = re.fullmatch(r"jmp\s+dword ptr \[g_t(\w+)Resume\]", ln)
            if r and i > 0:
                k = i
                while k > 0 and re.match(r"movz?x?\s", lines[k - 1]):
                    k -= 1
                k = k if k < i else i - 1                  # no mov run: the one line before (a replayed cmp)
                if k < i:
                    t[f"aivis.replay.k{r.group(1)}Site"] = " ; ".join(re.sub(r"\s+", " ", x) for x in lines[k:i])


def _leaderfree(read, t: dict) -> None:
    lf = read(f"{SRC}/leaderfree.cpp")
    for n in LF_CONSTS:
        v2 = _const(lf, n)
        if v2 is not None:
            t[f"leaderfree.{n}"] = v2
    for n in LF_BYTES:
        v2 = _bytes(lf, n)
        if v2 is not None:
            t[f"leaderfree.{n}"] = v2
    ops = _stub_operands(lf, "StubFreedThinker")
    if ops is not None:
        t["leaderfree.StubFreedThinker"] = ops


def _ns_body(h: str, ns: str) -> str:
    m = re.search(rf"^namespace {ns} \{{\n(.*?)^\}} // namespace {ns}$", h, re.S | re.M)
    return m.group(1) if m else ""


#: every line shape thinker_pin_header.py writes; anything else (a macro, a second declaration form) is refused
_HEADER_LINES = re.compile(r"""(?x)^(?:
    |//.*|\#pragma\ once|\#include\ <\w+>|\#include\ "version\.h"\ +//.*
    |static_assert\(UIMOD_THINKER_SUPPORTED_(?:STAMP|IMAGE_SIZE)\ ==\ 0x[0-9A-F]+u,\ "[^"]*"\);
    |namespace\ (?:thinker_pin|aivis|text|ports)\ \{|\}\ //\ namespace\ (?:thinker_pin|aivis|text|ports)
    |struct\ Witness\ \{\ uint32_t\ off;\ const\ char\*\ hex;\ \};
    |struct\ TextSite\ \{\ uint32_t\ site;\ uint32_t\ ptr;\ char\ mode;\ const\ char\*\ what;\ \};
    |constexpr\ uint32_t\ k\w+\ =\ 0x[0-9A-F]+;|constexpr\ size_t\ k\w+\ =\ \d+;
    |const\ uint8_t\ k\w+\[\d+\]\ =\ \{\ [^}]*\ \};|const\ uint32_t\ k\w+\[\d+\]\ =\ \{\ [^}]*\ \};
    |(?:const|constexpr)\ int\ k\w+\[\d+\]\ =\ \{\ -?\d+(?:,\ -?\d+)*\ \};
    |constexpr\ Witness\ k\w+\ =\ \{\ 0x[0-9A-F]+,\ "[0-9A-F ]+"\ \};
    |const\ TextSite\ kSites\[\d+\]\ =\ \{|\ {4}\{\ 0x[0-9A-F]+,\ kPtr\w+,\ '\w',\ "[^"\\]*"\ \},|\};
)$""")


def parse_header(h: str) -> dict:
    """The generated thinker_pin.h back into the flat table (keys as thinker_resolve names them). Independent of the
    generator's code: it reads the C++ declarations as a compiler would see their values, and refuses a header with
    any other line (a #define after the declarations would change what the compiler sees, not what is parsed)."""
    bad = [ln for ln in h.splitlines() if not _HEADER_LINES.match(ln) or ln.endswith("\\")]   # (a \ splices lines)
    if bad:
        raise ValueError(f"thinker_pin.h holds lines the generator never writes: {bad[:5]}")
    t: dict = {}
    for k, macro in (("pin.stamp", "STAMP"), ("pin.size_of_image", "IMAGE_SIZE")):
        m = re.search(rf"static_assert\(UIMOD_THINKER_SUPPORTED_{macro} == (0x[0-9A-Fa-f]+)u", h)
        t[k] = int(m.group(1), 16) if m else None
    for ns in ("aivis", "text", "ports"):
        body = re.sub(r"//[^\n]*", "", _ns_body(h, ns))
        decl: dict = {}
        for m in re.finditer(r"^constexpr uint32_t (\w+) = (0x[0-9A-Fa-f]+);$", body, re.M):
            decl[m.group(1)] = int(m.group(2), 16)
        for m in re.finditer(r"^constexpr size_t (\w+) = (\d+);$", body, re.M):
            decl[m.group(1)] = ("size", int(m.group(2)))
        for m in re.finditer(r"^const uint8_t (\w+)\[(\d+)\] = \{ ([^}]*) \};$", body, re.M):
            b = [int(x, 16) for x in m.group(3).split(", ")]
            assert len(b) == int(m.group(2)), m.group(1)
            decl[m.group(1)] = " ".join(f"{x:02X}" for x in b)
        for m in re.finditer(r"^const uint32_t (\w+)\[(\d+)\] = \{ ([^}]*) \};$", body, re.M):
            v = [int(x, 16) for x in m.group(3).split(", ")]
            assert len(v) == int(m.group(2)), m.group(1)
            decl[m.group(1)] = v
        for m in re.finditer(r"^(?:const|constexpr) int (\w+)\[(\d+)\] = \{ ([^}]*) \};$", body, re.M):   # a data table (path.h; const int before 2026-12-23)
            v = [int(x) for x in m.group(3).split(", ")]
            assert len(v) == int(m.group(2)), m.group(1)
            decl[m.group(1)] = " ".join(str(x) for x in v)
        wit = [{"rva": int(m.group(2), 16), "bytes": m.group(3)}
               for m in re.finditer(r'^constexpr Witness (\w+) = \{ (0x[0-9A-Fa-f]+), "([0-9A-F ]+)" \};$', body, re.M)]
        rows = re.search(r"^const TextSite kSites\[(\d+)\] = \{\n(.*?)^\};$", body, re.S | re.M)
        for name, v in decl.items():
            st = re.fullmatch(r"kStub([A-Z][a-z]+)(Site|Witness|Bytes)", name)
            if st:
                t[f"{ns}.kStubs.{st.group(1).lower()}.{st.group(2).lower()}"] = v
            elif isinstance(v, tuple) and name.endswith("Len") and not name.endswith("DetourLen"):
                t[f"{ns}.len.{name[:-3]}"] = v[1]
            elif isinstance(v, tuple) and name.endswith("Imm"):
                t[f"{ns}.imm.{name[:-3]}"] = v[1]
            else:
                t[f"{ns}.{name}"] = v[1] if isinstance(v, tuple) else v
        if wit:
            t[f"{ns}.BytesAtT"] = sorted({(w["rva"], w["bytes"]): w for w in wit}.values(),
                                         key=lambda w: (w["rva"], w["bytes"]))
        if rows:
            r = re.findall(r"^    \{ (0x[0-9A-Fa-f]+), (kPtr\w+), '(\w)', \"([^\"]*)\" \},$", rows.group(2), re.M)
            assert len(r) == int(rows.group(1)), "kSites rows"
            t[f"{ns}.kSites"] = [{"site": int(a, 16), "ptr": p, "mode": md, "what": w} for a, p, md, w in r]
    return t


def parse_wired(read) -> dict:
    """A checkout whose offsets come from thinker_pin.h: the header's values, the pin from version.h (the header's
    static_asserts must agree), and the stubs' code shape from thinkeraivis.cpp itself."""
    h = parse_header(read(HEADER))
    v = _defines(read(f"{SRC}/version.h"))
    t: dict = {"pin.stamp": v["UIMOD_THINKER_SUPPORTED_STAMP"], "pin.size_of_image": v["UIMOD_THINKER_SUPPORTED_IMAGE_SIZE"]}
    assert (h.pop("pin.stamp"), h.pop("pin.size_of_image")) == (t["pin.stamp"], t["pin.size_of_image"]), \
        "thinker_pin.h belongs to another build than version.h pins"
    t.update(h)
    _code_shape(read(f"{SRC}/thinkeraivis.cpp"), t)
    _leaderfree(read, t)
    return t


def parse_ref(ref: str) -> dict:
    return parse(lambda p: git_show(ref, p))


def parse_tree(root: Path = ROOT) -> dict:
    return parse(lambda p: (root / p).read_text(encoding="utf-8"))


_TEXT_FIELDS = ("mode", "what", "ptr", "bytes", "ref", "md5", "commit", "_doc")


def to_json(v):
    """Offsets as "0x..." strings (readable in review); text fields untouched."""
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, int):
        return f"0x{v:X}"
    if isinstance(v, list):
        return [to_json(x) for x in v]
    if isinstance(v, dict):
        return {k: (x if k in _TEXT_FIELDS else to_json(x)) for k, x in v.items()}
    return v


def from_json(v):
    if isinstance(v, str) and re.fullmatch(r"0x[0-9A-Fa-f]+", v):
        return int(v, 16)
    if isinstance(v, list):
        return [from_json(x) for x in v]
    if isinstance(v, dict):
        return {k: from_json(x) for k, x in v.items()}
    return v


def load_fixture(path: Path = FIXTURE) -> dict:
    return from_json(json.loads(path.read_text(encoding="utf-8")))


def pinned_build(table: dict, fixture: dict) -> str | None:
    """The fixture build whose PE identity a parsed table pins."""
    for b, e in fixture["builds"].items():
        if e["table"]["pin.stamp"] == table["pin.stamp"] and e["table"]["pin.size_of_image"] == table["pin.size_of_image"]:
            return b
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--show", metavar="BUILD")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    if a.show:
        print(json.dumps(parse_ref(REFS[a.show]), indent=1))
    if a.write:
        out = {"_doc": "Hand-found thinker.dll tables, parsed from uimod.dll's sources by work/scripts/thinker_pin_truth.py "
                       "--write. Ground truth for thinker_resolve.py; do not edit by hand.",
               "builds": {b: {"ref": REFS[b], "md5": BUILDS[b]["md5"],
                              "commit": subprocess.run(["git", "-C", str(ROOT), "rev-parse", REFS[b]], check=True,
                                                       capture_output=True, text=True).stdout.strip(),
                              "table": parse_ref(REFS[b])} for b in REFS}}
        FIXTURE.write_text(json.dumps(to_json(out), indent=1) + "\n", encoding="utf-8")
        print(f"wrote {FIXTURE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
