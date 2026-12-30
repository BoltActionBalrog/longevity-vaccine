"""Static Thinker-vs-patches.yaml overlap check (rebuilt 2026-10-28; the 2026-09-21 original was lost).

Thinker (refs/thinker, tag v5.5) never touches terranx.exe on disk: thinker.exe starts the PRACX exe
suspended, injects thinker.dll, and the DLL patches the image IN MEMORY.  Every one of its writes is
guarded by its own byte check and a failed check is `exit_fail` -- a MessageBox and no game.  So a
site of ours that changes a byte Thinker checks is FATAL for the player, and a Thinker write that
lands inside a site of ours silently replaces our bytes (CLOBBER).  This script measures both, from
the real sources and the real exe bytes; it decides nothing.  Exclusions and screen ownership are the
user's decisions (memory feedback-thinker-conflicts-user-decides).

What is parsed (all of Thinker's write surface at v5.5):
  * patchdata.h  AXPatchData[]   {addr, old, new} single-byte triples (Scient's patch), checked
                                 old||new except inside [AXSkipVerifyStart, AXSkipVerifyEnd]
  * patchveh.h   VehPatchData[]  {addr, field_off}: the int32 operand at addr must equal
                                 VehsDef + field_off (modify_unit_limit; default on)
  * patch.cpp    patch_setup(): write_call / write_jump / write_bytes / write_byte / write_word /
                                 write_offset / remove_call / short_jump / long_jump, direct
                                 `*(T*)0x... =`, memset / memcpy to literal addresses, and the
                                 `*(T*)0x... == ...` read-gates in if-conditions -- each with its
                                 enclosing if-conditions, so PRACX gating (`cf->reduced_mode`,
                                 set when the exe carries PRACX's "prax" marker) is known.

A third thing no byte comparison shows is a BYPASS (pass 3, `--bypass`): Thinker replaces a whole engine function
(`write_jump` at its entry, a vtable slot repointed, or every call site `write_call`ed to its own C++), so the
engine body never runs again and every patch of ours INSIDE it goes silent -- no guard fails, nothing is logged.
The pass lists each replaced function, its extent, and our sites / DLL literals / cave-thunk targets inside it;
a function is also replaced when its last reference (a call, a tail jump, a pushed or stored address) sits in a
replaced body.  It lists as well every stretch of a function that STILL runs which a Thinker write makes
unreachable (`short_jump`, `long_jump`, bytes that install a jump, a `write_jump` that is not at a function's
start), with what of ours sits in the stretch.  Three things keep a body from being called dead on the exe's own
references alone: PRACX's DLL holding the function's address (it may call the engine original; `--pracx-dll`, by
default the clean prax.dll beside the game exe; the pass refuses an exe or a PRACX DLL that is not the clean one by
MD5, and the report names what it read), a reference from bytes no path from a known function reaches
(origin unknown: it may be live code), and our own DLL naming the entry.

Usage:
  thinker_overlap.py [--base <clean PRACX exe>] [--patched <baked exe>] [--report out.md]
                     [--json out.json] [--dll] [--bypass] [--all-modes] [--thinker-src <tree>/src]
                     [--pracx-dll <clean prax.dll>]
Defaults: base = config.terranx_bak(), patched = config.terranx(), Thinker source = refs/thinker/src.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pefile  # noqa: E402

import apply_patches as ap  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent.parent
THINKER_SRC = ROOT / "refs" / "thinker" / "src"
#: The OFFICIAL release of the pinned build (version.py THINKER_SUPPORTED_TAG), as its GitHub zip holds it
#: (gen_thinker_data.py extracts it there). Every test that reads offsets inside thinker.dll reads this file;
#: SMACX_THINKER_DLL overrides it.
def pinned_thinker_dll() -> Path:
    import os
    import version
    return Path(os.environ.get("SMACX_THINKER_DLL",
                               str(ROOT / "refs" / "thinker-release" / version.THINKER_SUPPORTED_TAG / "thinker.dll")))
PATCHES = ROOT / "work" / "patches" / "patches.yaml"
UIMOD_SRC = ROOT / "src" / "uimod" / "src"
SYMBOLS_H = ROOT / "work" / "symbols" / "terranx.h"

IMAGE_BASE = 0x401000          # Thinker's AC_IMAGE_BASE (patch.h)
IMAGE_LEN = 0x263000           # Thinker's AC_IMAGE_LEN
PRACX_MARKER = 0x668165        # strcmp((char*)0x668165, "prax") == 0  ->  cf->reduced_mode

SHORT_JCC = {0x74, 0x75, 0x7C, 0x7D, 0x7E}
LONG_JCC = {0x840F, 0x850F, 0x8C0F, 0x8D0F, 0x8E0F}


# ----------------------------------------------------------------------------------------------
# Thinker's write surface
# ----------------------------------------------------------------------------------------------

@dataclasses.dataclass
class Write:
    kind: str                       # scient | veh_operand | write_call | ... | direct | memset | memcpy | read_check
    addr: int
    length: int                     # bytes WRITTEN (write_call: 5 for E8, 6 for FF15 -- see footprint())
    conds: tuple                    # enclosing if-conditions, outermost first; "!(c)" for an else branch
    line: int                       # source line (0 for the tables)
    text: str = ""                  # the source statement
    comment: str = ""               # trailing // comment, if any
    old: bytes | None = None        # bytes Thinker expects (write_bytes exact; scient/byte/word: old)
    new: bytes | None = None        # bytes Thinker writes when they are literal
    target: str = ""                # mod_* function / expression for calls, jumps, offsets
    field_off: int | None = None    # veh_operand
    width: int = 0                  # read_check / direct: operand width

    @property
    def end(self) -> int:
        return self.addr + self.length

    def gating(self, reduced_mode: bool = True, known: dict | None = None) -> tuple[str, tuple]:
        """('always' | 'never' | 'option', gating conditions) under the given cf->reduced_mode.
        `known` maps option names Thinker itself forces in this mode (see forced_options) to their truth value."""
        return classify_conds(self.conds, reduced_mode, known)


_COND_SPLIT = re.compile(r"(&&|\|\||!(?!=)|\(|\))")


def _formula_values(cond: str, reduced_mode: bool, known: dict | None = None) -> set:
    """Every truth value the condition can take: atoms are unknown except `reduced_mode` and `known` options."""
    known = known or {}
    tokens = [t.strip() for t in _COND_SPLIT.split(cond) if t.strip()]
    atoms: list[str] = []
    out = []
    for t in tokens:
        if t == "&&":
            out.append(" and ")
        elif t == "||":
            out.append(" or ")
        elif t == "!":
            out.append(" not ")
        elif t in "()":
            out.append(t)
        else:
            norm = t.replace(" ", "")
            if norm in ("cf->reduced_mode", "conf.reduced_mode"):
                out.append("True" if reduced_mode else "False")
            elif norm.startswith("cf->") and norm[4:] in known:
                out.append("True" if known[norm[4:]] else "False")
            else:
                if t not in atoms:
                    atoms.append(t)
                out.append(f"v[{atoms.index(t)}]")
    expr = "".join(out)
    vals = set()
    n = len(atoms)
    for bits in range(1 << n):
        v = [bool(bits >> i & 1) for i in range(n)]
        try:
            vals.add(bool(eval(expr, {"__builtins__": {}}, {"v": v})))  # noqa: S307 - our own tokens
        except SyntaxError:
            return {True, False}   # a condition shape the tokenizer did not understand: treat as an option gate
    return vals


def classify_conds(conds, reduced_mode: bool = True, known: dict | None = None) -> tuple[str, tuple]:
    gates = []
    for c in conds:
        if c is None:
            continue
        vals = _formula_values(c, reduced_mode, known)
        if vals == {False}:
            return "never", (c,)
        if vals == {True}:
            continue
        gates.append(c)
    return ("option", tuple(gates)) if gates else ("always", ())


def forced_options(assigns, reduced_mode: bool = True) -> dict:
    """Options patch_setup() itself overwrites with a literal in this mode (`cf->smooth_scrolling = 0` under PRACX):
    an assignment whose enclosing conditions hold whenever the option is on makes the option effectively that literal."""
    known: dict = {}
    for a in assigns:
        name, value = a.target, a.width
        if _formula_values(" && ".join(f"({c})" for c in a.conds) or "1", reduced_mode, {name: True}) == {True}:
            known[name] = bool(value)
    return known


def load_ini_defaults(src: Path = THINKER_SRC) -> dict:
    """`key=value` defaults from the source tree's docs/thinker.ini (what a player gets out of the box)."""
    p = Path(src).parent / "docs" / "thinker.ini"
    out = {}
    if p.exists():
        for line in p.read_text(encoding="utf-8", errors="replace").split("\n"):
            m = re.match(r"^([A-Za-z_]\w*)\s*=\s*([^;]*?)\s*$", line)
            if m:
                out[m.group(1)] = m.group(2)
    return out


def parse_patchdata(path: Path) -> tuple[list[Write], tuple[int, int]]:
    """AXPatchData triples and the skip-verify range."""
    text = path.read_text(encoding="utf-8", errors="replace")
    m1 = re.search(r"AXSkipVerifyStart\s*=\s*\(void\*\)0x([0-9A-Fa-f]+)", text)
    m2 = re.search(r"AXSkipVerifyEnd\s*=\s*\(void\*\)0x([0-9A-Fa-f]+)", text)
    skip = (int(m1.group(1), 16), int(m2.group(1), 16)) if m1 and m2 else (0, -1)
    body = text.split("AXPatchData[] = {", 1)[1].split("};", 1)[0]
    writes = []
    for m in re.finditer(r"\{\s*0x([0-9A-Fa-f]+)\s*,\s*0x([0-9A-Fa-f]+)\s*,\s*0x([0-9A-Fa-f]+)\s*\}", body):
        a, old, new = (int(m.group(i), 16) for i in (1, 2, 3))
        writes.append(Write("scient", a, 1, (), 0, old=bytes([old]), new=bytes([new])))
    return writes, skip


def parse_patchveh(path: Path) -> list[Write]:
    text = path.read_text(encoding="utf-8", errors="replace")
    body = text.split("VehPatchData[][2] = {", 1)[1].split("};", 1)[0]
    writes = []
    for m in re.finditer(r"\{\s*0x([0-9A-Fa-f]+)\s*,\s*0x([0-9A-Fa-f]+)\s*\}\s*,?\s*(//[^\n]*)?", body):
        writes.append(Write("veh_operand", int(m.group(1), 16), 4, ("cf->modify_unit_limit",), 0,
                            comment=(m.group(3) or "").strip("/ "), field_off=int(m.group(2), 16)))
    return writes


def parse_vehs_def(engine_cpp: Path) -> int:
    m = re.search(r"VehsDef\s*=\s*\(VEH\*\s*\)\s*0x([0-9A-Fa-f]+)", engine_cpp.read_text(encoding="utf-8", errors="replace"))
    if not m:
        raise SystemExit("VehsDef not found in engine.cpp")
    return int(m.group(1), 16)


_WIDTH = {"byte": 1, "uint8_t": 1, "char": 1, "int8_t": 1, "uint16_t": 2, "int16_t": 2,
          "uint32_t": 4, "int32_t": 4, "int": 4}
_CAST_WRITE = re.compile(r"\*\(\s*(u?int(?:8|16|32)_t|int|byte|char)\s*\*\s*\)\s*\(?\s*0x([0-9A-Fa-f]{6,8})\s*\)?\s*=(?!=)")
_CAST_READ = re.compile(r"\*\(\s*(u?int(?:8|16|32)_t|int|byte|char)\s*\*\s*\)\s*\(?\s*0x([0-9A-Fa-f]{6,8})\s*\)?\s*(==|!=)\s*(0x[0-9A-Fa-f]+|\d+)")
_MEMSET = re.compile(r"memset\(\s*\(void\*\)\s*0x([0-9A-Fa-f]{6,8})\s*,\s*(0x[0-9A-Fa-f]+|\d+)\s*,\s*(\d+|sizeof\(\w+\))\s*\)")
_MEMCPY = re.compile(r"memcpy\(\s*\(void\*\)\s*0x([0-9A-Fa-f]{6,8})\s*,\s*(\w+)\s*,\s*(\d+|sizeof\(\w+\))\s*\)")
_HELPER = re.compile(r"^\s*(write_call|write_jump|write_bytes|write_byte|write_word|write_offset|remove_call|short_jump|long_jump)\(\s*0x([0-9A-Fa-f]{6,8})\s*(?:,\s*(.*))?\)\s*;")
#: a slot of a named engine table (5.6.2: `write_word((int32_t)&BaseWinIfaceVtbl[0], 0x41DAD0, (int32_t)BaseWin_on_status)`);
#: the table's address comes from its definition in the source tree (parse_pointer_globals).
_HELPER_SLOT = re.compile(r"^\s*(write_word)\(\s*\(\s*(?:int32_t|int|uint32_t)\s*\)\s*&\s*(\w+)\s*\[\s*(\d+)\s*\]\s*,\s*(.*)\)\s*;")
_PTR_GLOBAL = re.compile(r"^[ \t]*(?:[\w:<>,\*&]+[ \t\*&]+)+?(\w+)[ \t]*=[ \t]*\([ \t]*[\w:<>,\*& \t]+?\)[ \t]*0x([0-9A-Fa-f]{5,8})[ \t]*;", re.M)
_ASSIGN = re.compile(r"^\s*cf->(\w+)\s*=\s*(0x[0-9A-Fa-f]+|\d+)\s*;")
_ARRAY = re.compile(r"(?:const\s+)?(?:byte|uint8_t)\s+(\w+)\[\]\s*=\s*\{")


def _int_literal(s: str) -> int | None:
    s = s.strip()
    m = re.fullmatch(r"\(?\s*(?:\(int\))?\s*(0x[0-9A-Fa-f]+|\d+)\s*\)?", s)
    return int(m.group(1), 0) if m else None


def _split_args(s: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch == "," and depth == 0:
            out.append(cur.strip()); cur = ""
            continue
        depth += ch in "([{"
        depth -= ch in ")]}"
        cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def parse_pointer_globals(src: Path) -> dict[str, tuple[int, str, int]]:
    """`T name = (T)0xADDR;` at file scope in the tree's .cpp files: name -> (address, file, line).  This is how
    Thinker names the engine (engine.cpp: functions as pointer variables, tables such as BaseWinIfaceVtbl); engine.cpp
    is read first, so an alias in another file (gui.cpp's PRACX names) never displaces Thinker's own name."""
    out: dict[str, tuple[int, str, int]] = {}
    files = sorted(Path(src).glob("*.cpp"), key=lambda f: (f.name != "engine.cpp", f.name))
    import bisect
    for f in files:
        text = f.read_text(encoding="utf-8", errors="replace")
        nl = [m.start() for m in re.finditer("\n", text)]
        for m in _PTR_GLOBAL.finditer(text):
            out.setdefault(m.group(1), (int(m.group(2), 16), f.name, bisect.bisect_left(nl, m.start(1)) + 1))
    return out


def parse_patch_cpp(path: Path, globals_: dict | None = None) -> list[Write]:
    """Every write and read-gate in patch_setup(), with its enclosing if-conditions.  `globals_` (name -> (address,
    ...), parse_pointer_globals) resolves a write to a slot of a named engine table."""
    lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
    start = next(i for i, l in enumerate(lines) if l.startswith("bool patch_setup("))
    writes: list[Write] = []
    arrays: dict[str, bytes] = {}
    # frames: (depth_after_open, cond or None, is_cond_frame)
    frames: list[tuple[int, str | None]] = []
    depth = 0
    last_closed_cond: str | None = None
    pending_cond: str | None = None       # an `if (...)` whose body (brace or single statement) comes next
    i = start
    n = len(lines)

    def conds_now():
        return tuple(c for _, c in frames if c is not None)

    def add(kind, addr, length, line_no, text, comment, **kw):
        writes.append(Write(kind, addr, length, conds_now(), line_no, text.strip(), comment, **kw))

    def add_read_checks(cond: str, line_no: int, comment: str):
        """`*(T*)0x... == v` inside an if-condition: Thinker reads those bytes to decide a feature."""
        for m in _CAST_READ.finditer(cond):
            w = _WIDTH[m.group(1)]
            v = int(m.group(4), 0)
            writes.append(Write("read_check", int(m.group(2), 16), 0, conds_now(), line_no, cond, comment,
                                old=(v & ((1 << (8 * w)) - 1)).to_bytes(w, "little"), target=m.group(3), width=w))

    while i < n:
        raw = lines[i]
        line_no = i + 1
        code, _, comment = raw.partition("//")
        comment = comment.strip()
        s = code.strip()
        i += 1
        if not s:
            continue
        # -- byte-array definitions (brace initialisers must not count as blocks)
        am = _ARRAY.search(code)
        if am:
            buf = code[am.end():]
            while "}" not in buf and i < n:
                buf += " " + lines[i].partition("//")[0]
                i += 1
            body = buf.split("}", 1)[0]
            arrays[am.group(1)] = bytes(int(x, 0) for x in re.findall(r"0x[0-9A-Fa-f]+|\b\d+\b", body))
            continue
        # -- control flow
        im = re.match(r"^(?:\}\s*)?(else\s+if|if|else)\b\s*(.*)$", s)
        if im:
            closing = s.startswith("}")
            if closing:
                # the frame this brace closes
                depth -= 1
                while frames and frames[-1][0] > depth:
                    last_closed_cond = frames.pop()[1]
            kw, rest = im.group(1), im.group(2)
            cond = None
            if kw in ("if", "else if"):
                # collect the parenthesised condition, possibly over several lines
                buf = rest
                while buf.count("(") > buf.count(")") and i < n:
                    buf += " " + lines[i].partition("//")[0].strip()
                    i += 1
                open_idx = buf.index("(")
                d = 0
                for j in range(open_idx, len(buf)):
                    d += buf[j] == "("
                    d -= buf[j] == ")"
                    if d == 0:
                        break
                cond = buf[open_idx + 1:j].strip()
                rest = buf[j + 1:].strip()
                if kw == "else if":
                    cond = f"!({last_closed_cond}) && ({cond})"
            else:
                cond = f"!({last_closed_cond})"
            if kw != "else":
                add_read_checks(cond, line_no, comment)
            if rest.startswith("{"):
                depth += 1
                frames.append((depth, cond))
                rest = rest[1:].strip()
                if rest:
                    # statement on the same line as the brace: fall through to parse it
                    s = rest
                else:
                    continue
            else:
                pending_cond = cond
                if rest:
                    s = rest
                else:
                    continue
        gated_single = False
        if pending_cond is not None:
            # braceless if-body: this single statement (same line or the next) is gated
            frames.append((depth + 1, pending_cond))
            gated_single = True
            pending_cond = None
        # -- block braces on plain lines (for/while/switch/scope)
        if s == "{" or s.endswith("{"):
            depth += 1
            frames.append((depth, None))
            s = s[:-1].strip() if s != "{" else ""
        if s.startswith("}"):
            depth -= 1
            while frames and frames[-1][0] > depth:
                last_closed_cond = frames.pop()[1] or last_closed_cond
            s = s[1:].strip()
        if not s:
            if gated_single:
                frames.pop()
            continue
        # -- option assignments (Thinker forcing one of its own options, e.g. smooth_scrolling under PRACX)
        asg = _ASSIGN.match(s)
        if asg:
            add("assign", 0, 0, line_no, s, comment, target=asg.group(1), width=int(asg.group(2), 0))
        # -- helpers
        sm = _HELPER_SLOT.match(s)
        if sm:
            g = (globals_ or {}).get(sm.group(2))
            if g is None:
                raise SystemExit(f"patch.cpp:{line_no}: table `{sm.group(2)}` has no `= (T)0x...` definition in the tree: {s}")
            s = f"{sm.group(1)}({g[0] + 4 * int(sm.group(3)):#x}, {sm.group(4)});"
        hm = _HELPER.match(s)
        if hm:
            kind, addr, args = hm.group(1), int(hm.group(2), 16), _split_args(hm.group(3) or "")
            if kind == "write_call" or kind == "write_jump":
                add(kind, addr, 5, line_no, s, comment, target=args[0] if args else "")
            elif kind == "write_offset":
                add(kind, addr, 5, line_no, s, comment, target=args[0] if args else "")
            elif kind == "remove_call":
                add(kind, addr, 5, line_no, s, comment, new=b"\x90" * 5)
            elif kind == "short_jump":
                add(kind, addr, 1, line_no, s, comment, new=b"\xEB")
            elif kind == "long_jump":
                add(kind, addr, 2, line_no, s, comment, new=b"\x90\xE9")
            elif kind == "write_byte":
                old, new = _int_literal(args[0]), _int_literal(args[1])
                add(kind, addr, 1, line_no, s, comment, old=bytes([old]) if old is not None else None,
                    new=bytes([new]) if new is not None else None, target=args[1])
            elif kind == "write_word":
                old, new = _int_literal(args[0]), _int_literal(args[1])
                add(kind, addr, 4, line_no, s, comment,
                    old=old.to_bytes(4, "little", signed=True) if old is not None else None,
                    new=new.to_bytes(4, "little", signed=True) if new is not None else None, target=args[1])
            elif kind == "write_bytes":
                oldn, newn, lenx = args[0], args[1], args[2]
                old = arrays.get(oldn)
                new = None if newn == "NULL" else arrays.get(newn)
                lm = re.fullmatch(r"sizeof\((\w+)\)", lenx)
                length = len(arrays[lm.group(1)]) if lm and lm.group(1) in arrays else _int_literal(lenx)
                if length is None:
                    raise SystemExit(f"patch.cpp:{line_no}: write_bytes length not resolved: {s}")
                if new is None and newn == "NULL":
                    new = b"\x90" * length
                add(kind, addr, length, line_no, s, comment, old=old[:length] if old else None,
                    new=new[:length] if new else None)
        else:
            for m in _CAST_WRITE.finditer(s):
                w = _WIDTH[m.group(1)]
                rhs = s[m.end():].strip().rstrip(";")
                v = _int_literal(rhs)
                add("direct", int(m.group(2), 16), w, line_no, s, comment,
                    new=v.to_bytes(w, "little", signed=v < 0) if v is not None else None, target=rhs, width=w)
            for m in _MEMSET.finditer(s):
                lm = re.fullmatch(r"sizeof\((\w+)\)", m.group(3))
                length = len(arrays[lm.group(1)]) if lm else int(m.group(3))
                add("memset", int(m.group(1), 16), length, line_no, s, comment, new=bytes([int(m.group(2), 0) & 0xFF]) * length)
            for m in _MEMCPY.finditer(s):
                lm = re.fullmatch(r"sizeof\((\w+)\)", m.group(3))
                src = arrays.get(m.group(2))
                length = len(arrays[lm.group(1)]) if lm and lm.group(1) in arrays else (int(m.group(3)) if m.group(3).isdigit() else (len(src) if src else None))
                if length is None:
                    raise SystemExit(f"patch.cpp:{line_no}: memcpy length not resolved: {s}")
                add("memcpy", int(m.group(1), 16), length, line_no, s, comment, new=src[:length] if src else None, target=m.group(2))
        if gated_single:
            frames.pop()
    return writes


def load_thinker(src: Path = THINKER_SRC) -> dict:
    """Thinker's writes in the order patch_setup() performs them: the Scient triples at their loop, the unit-array
    operands at theirs, everything else by source line.  Order matters -- a later guard reads what an earlier write
    left (VehPatchData was generated against the Scient-patched image, so its guards fail on the raw exe)."""
    scient, skip = parse_patchdata(src / "patchdata.h")
    veh = parse_patchveh(src / "patchveh.h")
    globals_ = parse_pointer_globals(src)
    cpp = parse_patch_cpp(src / "patch.cpp", globals_)
    lines = (src / "patch.cpp").read_text(encoding="utf-8", errors="replace").split("\n")
    scient_line = next(i + 1 for i, l in enumerate(lines) if "AXPatchData" in l and "for (" in l)
    veh_line = next(i + 1 for i, l in enumerate(lines) if "VehPatchData" in l and "for (" in l)
    for w in scient:
        w.line = scient_line
    for w in veh:
        w.line = veh_line
    order = {"scient": 0, "veh_operand": 1}
    assigns = [w for w in cpp if w.kind == "assign"]
    cpp = [w for w in cpp if w.kind != "assign"]
    writes = sorted(scient + veh + cpp, key=lambda w: (w.line, order.get(w.kind, 2)))
    return {"writes": writes, "assigns": assigns, "skip_verify": skip, "vehs_def": parse_vehs_def(src / "engine.cpp"),
            "counts": _counts(writes), "table_lines": {"scient": scient_line, "veh_operand": veh_line},
            "ini_defaults": load_ini_defaults(src), "globals": globals_}


def _counts(writes) -> dict:
    c: dict[str, int] = {}
    for w in writes:
        c[w.kind] = c.get(w.kind, 0) + 1
    return dict(sorted(c.items()))


# ----------------------------------------------------------------------------------------------
# Thinker's checks, emulated on real exe bytes
# ----------------------------------------------------------------------------------------------

class Image:
    def __init__(self, path: Path, data: bytes | None = None):
        self.path = Path(path)
        self.data = bytearray(data if data is not None else self.path.read_bytes())
        self.pe = pefile.PE(data=bytes(self.data), fast_load=True)
        self.res = ap.VaResolver(self.pe)
        self.base = self.pe.OPTIONAL_HEADER.ImageBase

    def copy(self) -> "Image":
        return Image(self.path, bytes(self.data))

    def rd(self, va: int, n: int) -> bytes | None:
        off = self.res.to_file_offset(va)
        if off is None or off + n > len(self.data):
            return None
        return bytes(self.data[off:off + n])

    def wr(self, va: int, b: bytes) -> None:
        off = self.res.to_file_offset(va)
        if off is not None and off + len(b) <= len(self.data):
            self.data[off:off + len(b)] = b

    def i32(self, va: int) -> int | None:
        b = self.rd(va, 4)
        return int.from_bytes(b, "little", signed=True) if b else None

    def u16(self, va: int) -> int | None:
        b = self.rd(va, 2)
        return int.from_bytes(b, "little") if b else None


def footprint(w: Write, img: Image) -> int:
    """Bytes Thinker writes at w.addr on this image (write_call is 6 for an FF15 site)."""
    if w.kind == "write_call":
        return 6 if img.u16(w.addr) == 0x15FF else 5
    if w.kind == "read_check":
        return w.width
    return w.length


def check(w: Write, img: Image, skip: tuple[int, int], vehs_def: int) -> tuple[str, str]:
    """('ok'|'fail'|'none', detail): would Thinker's own guard pass on this image?"""
    b1 = img.rd(w.addr, 1)
    if b1 is None:
        return "fail", "address not in the file image"
    b = b1[0]
    k = w.kind
    if k == "scient":
        if skip[0] <= w.addr <= skip[1]:
            return "none", "inside AXSkipVerify range (written without a check)"
        return ("ok" if b in (w.old[0], w.new[0]) else "fail"), f"byte {b:02X} vs old {w.old[0]:02X}/new {w.new[0]:02X}"
    if k == "veh_operand":
        v = img.i32(w.addr)
        want = vehs_def + w.field_off
        return ("ok" if v == want else "fail"), f"int32 {v & 0xFFFFFFFF:08X} vs VehsDef+{w.field_off:#x} = {want:08X}"
    if k == "write_call":
        if img.u16(w.addr) == 0x15FF and (img.i32(w.addr + 2) or 0) + w.addr >= IMAGE_BASE:
            return "ok", "FF15 indirect call"
        if b == 0xE8 and (img.i32(w.addr + 1) or 0) + w.addr >= IMAGE_BASE:
            return "ok", "E8 call"
        return "fail", f"opcode {img.rd(w.addr, 2).hex().upper()} is neither FF15 nor E8 into the image"
    if k == "write_jump":
        if (w.addr & 0xF) == 0:
            return "none", "16-aligned (function entry): written without a check"
        return ("ok" if b == 0xE9 else "fail"), f"opcode {b:02X} (needs E9 unless 16-aligned)"
    if k == "write_bytes":
        have = img.rd(w.addr, w.length)
        return ("ok" if have == w.old else "fail"), f"{have.hex().upper()} vs {w.old.hex().upper()}"
    if k in ("write_byte", "write_word"):
        have = img.rd(w.addr, w.length)
        if w.old is None:
            return "none", "non-literal old value"
        ok = have == w.old or (w.new is not None and have == w.new)
        return ("ok" if ok else "fail"), f"{have.hex().upper()} vs old {w.old.hex().upper()}" + (f"/new {w.new.hex().upper()}" if w.new else "")
    if k == "write_offset":
        return ("ok" if b == 0x68 and (img.i32(w.addr + 1) or 0) >= IMAGE_BASE else "fail"), f"opcode {b:02X} (needs 68 push imm32)"
    if k == "remove_call":
        return ("ok" if b == 0xE8 and (img.i32(w.addr + 1) or 0) + w.addr >= IMAGE_BASE else "fail"), f"opcode {b:02X} (needs E8)"
    if k == "short_jump":
        return ("ok" if b in SHORT_JCC or b == 0xEB else "fail"), f"opcode {b:02X}"
    if k == "long_jump":
        v = img.u16(w.addr)
        return ("ok" if v in LONG_JCC or v == 0xE990 else "fail"), f"opcode {img.rd(w.addr, 2).hex().upper()}"
    if k == "read_check":
        have = img.rd(w.addr, w.width)
        eq = have == w.old
        taken = eq if w.target == "==" else not eq
        return ("ok" if taken else "fail"), f"{have.hex().upper()} {w.target} {w.old.hex().upper()} -> {'taken' if taken else 'not taken'}"
    return "none", "no guard (direct write)"


def result_bytes(w: Write, img: Image) -> bytes | None:
    """What the bytes at the footprint look like after Thinker's write, when that is literal."""
    if w.kind in ("write_call", "write_jump", "write_offset", "veh_operand", "read_check"):
        return None   # depend on thinker.dll's load address / relocated array
    return w.new


def apply_write(w: Write, img: Image, vehs_def: int) -> None:
    """Perform Thinker's write on the in-memory copy so later guards see what Thinker's would.  Targets that
    depend on thinker.dll's load address get a placeholder operand; the opcode bytes are exact."""
    k = w.kind
    if k == "read_check":
        return
    if k == "write_call":
        if img.u16(w.addr) == 0x15FF:
            img.wr(w.addr, b"\x90\xE8" + b"\x00" * 4)
        else:
            img.wr(w.addr, b"\xE8" + b"\x00" * 4)
    elif k == "write_jump":
        img.wr(w.addr, b"\xE9" + b"\x00" * 4)
    elif k == "write_offset":
        img.wr(w.addr, b"\x68" + (IMAGE_BASE + IMAGE_LEN).to_bytes(4, "little"))
    elif k == "veh_operand":
        img.wr(w.addr, (vehs_def + w.field_off + 0x100000).to_bytes(4, "little"))
    elif w.new is not None:
        img.wr(w.addr, w.new)


# ----------------------------------------------------------------------------------------------
# Our side
# ----------------------------------------------------------------------------------------------

_SPEC_CACHE: dict = {}


def _patches_spec(yaml_path: Path) -> dict:
    """patches.yaml parsed once per file state (the parse is ~0.7 s; both passes and the tests read it)."""
    p = Path(yaml_path)
    st = p.stat()
    key = (str(p.resolve()), st.st_mtime_ns, st.st_size)
    if key not in _SPEC_CACHE:
        _SPEC_CACHE.clear()
        with p.open("r", encoding="utf-8") as f:
            _SPEC_CACHE[key] = ap._yaml_load(f) or {}
    return _SPEC_CACHE[key]


def load_sites(yaml_path: Path = PATCHES):
    spec = _patches_spec(yaml_path)
    sites, caves = spec.get("sites", []) or [], spec.get("code_caves", []) or []
    live = []
    for s in sites:
        if s.get("status") == "skip" or not s.get("length"):
            continue
        live.append({"id": s["id"], "group": s.get("group"), "function": s.get("function", ""),
                     "va": int(s["virtual_addr"]), "length": int(s["length"]),
                     "original_bytes": str(s.get("original_bytes", "")), "new_bytes": str(s.get("new_bytes", ""))})
    cave_ranges = [(c["id"], int(c["virtual_addr"]), int(c["length"])) for c in caves]
    group_sizes: dict[str, int] = {}
    for s in live:
        group_sizes[s["group"]] = group_sizes.get(s["group"], 0) + 1
    return live, cave_ranges, group_sizes


def _byte_index(sites):
    idx: dict[int, list] = {}
    for s in sites:
        for a in range(s["va"], s["va"] + s["length"]):
            idx.setdefault(a, []).append(s)
    return idx


# ----------------------------------------------------------------------------------------------
# The measurement
# ----------------------------------------------------------------------------------------------

def measure(thinker: dict, sites, caves, base: Image, patched: Image | None, reduced_mode: bool = True) -> dict:
    skip, vehs_def = thinker["skip_verify"], thinker["vehs_def"]
    known = forced_options(thinker.get("assigns", []), reduced_mode)
    idx = _byte_index(sites)
    hits = []            # one record per (write, site) overlap
    base_fails = []      # Thinker's guard already fails on the clean base (not caused by us)
    cave_hits = []
    skipped_mode = []    # writes that do not apply in this mode (reduced_mode gating)
    # Thinker's guards are evaluated in ITS order on a copy that carries its earlier writes (engine call order).
    mb = base.copy()
    mp = patched.copy() if patched else None
    for w in thinker["writes"]:
        gate, gates = w.gating(reduced_mode, known)
        fp = footprint(w, mb)
        lo, hi = w.addr, w.addr + fp
        if gate == "never":
            over = sorted({s["id"] for a in range(lo, hi) for s in idx.get(a, [])})
            if over:
                skipped_mode.append({"write": _wdict(w, fp), "sites": over, "why": gates[0]})
            continue
        cb = check(w, mb, skip, vehs_def)
        cp = check(w, mp, skip, vehs_def) if mp else ("none", "no patched image given")
        ours = mp.rd(lo, fp) if mp else None
        apply_write(w, mb, vehs_def)
        if mp:
            apply_write(w, mp, vehs_def)
        if cb[0] == "fail":
            base_fails.append({"write": _wdict(w, fp), "gate": gate, "gates": gates, "detail": cb[1]})
        for cid, cva, clen in caves:
            if lo < cva + clen and cva < hi:
                cave_hits.append({"write": _wdict(w, fp), "cave": cid})
        over: dict[str, dict] = {}
        for a in range(lo, hi):
            for s in idx.get(a, []):
                over[s["id"]] = s
        if not over:
            continue
        for s in over.values():
            if cp[0] == "fail" and cb[0] != "fail":
                cls = "FATAL"            # our bytes break Thinker's guard -> exit_fail, game never starts
            elif cp[0] == "fail":
                cls = "PRE-EXISTING"     # Thinker's guard fails on the clean base already
            else:
                rb = result_bytes(w, patched or base)
                if w.kind == "read_check":
                    cls = "READ-GATE"    # Thinker reads our bytes to decide whether to apply a feature
                elif rb is not None and ours is not None and rb == ours:
                    cls = "BENIGN"       # Thinker writes exactly the bytes we already put there
                else:
                    cls = "CLOBBER"      # Thinker's write replaces our bytes in memory
            hits.append({"class": cls, "gate": gate, "gates": gates, "write": _wdict(w, fp),
                         "site": {k: s[k] for k in ("id", "group", "function", "va", "length")},
                         "check_base": cb, "check_patched": cp})
    return {"hits": hits, "base_fails": base_fails, "cave_hits": cave_hits, "skipped_mode": skipped_mode,
            "counts": thinker["counts"], "reduced_mode": reduced_mode, "forced": known,
            "ini_defaults": thinker.get("ini_defaults", {})}


def _wdict(w: Write, fp: int) -> dict:
    return {"kind": w.kind, "addr": w.addr, "length": fp, "line": w.line, "text": w.text, "comment": w.comment,
            "target": w.target, "conds": list(w.conds)}


def summarize(m: dict, group_sizes: dict) -> dict:
    groups: dict[str, dict] = {}
    for h in m["hits"]:
        g = h["site"]["group"]
        d = groups.setdefault(g, {"sites_total": group_sizes.get(g, 0), "sites_hit": set(), "classes": {}, "gates": set()})
        d["sites_hit"].add(h["site"]["id"])
        d["classes"][h["class"]] = d["classes"].get(h["class"], 0) + 1
        for x in h["gates"]:
            d["gates"].add(x)
    for g, d in groups.items():
        d["sites_hit"] = sorted(d["sites_hit"])
        d["gates"] = sorted(d["gates"])
    return dict(sorted(groups.items()))


# ----------------------------------------------------------------------------------------------
# Pass 2 (heuristic): uimod.dll's runtime sites
# ----------------------------------------------------------------------------------------------

_DLL_LITERAL = re.compile(r"0x0*([4-6][0-9A-Fa-f]{5})\b")


def _blank(m) -> str:
    return re.sub(r"[^\n]", " ", m.group(0))


def dll_code_view(text: str) -> str:
    """A DLL source file with everything that can NAME an engine address without USING it blanked, offsets and line
    breaks kept: comments, and the contents of string and character literals (a log message such as "entry 0x4CF740
    -> 0x%08X" is not a site).  Nothing is blanked by the NAME of the function it is passed to: an address literal
    among a call's arguments is code whatever the callee is called (a logger's `%02X` argument may be a read of that
    address), and on the DLL's sources every address a logging call mentions sits inside its format string."""
    return _CXX_NOISE.sub(_blank, text)


def dll_literals(src_dir: Path = UIMOD_SRC, patterns: tuple = ("*.cpp",)):
    """(file, line, VA, source line) for every engine CODE address written as a literal in the DLL sources, in file /
    line order.  Comments and strings mention addresses that are not sites, so they are not read (dll_code_view).
    A site the DLL reaches any other way (a computed address, a table built at run time) is invisible to this
    scanner."""
    for pat in patterns:
        for f in sorted(Path(src_dir).glob(pat)):
            raw = f.read_text(encoding="utf-8", errors="replace")
            for ln, (code, line) in enumerate(zip(dll_code_view(raw).split("\n"), raw.split("\n")), 1):
                if not code.strip():
                    continue
                for m in _DLL_LITERAL.finditer(code):
                    va = int(m.group(1), 16)
                    if IMAGE_BASE <= va < IMAGE_BASE + IMAGE_LEN:
                        yield f.name, ln, va, line.strip()[:140]


def dll_proximity(thinker: dict, base: Image, src_dir: Path = UIMOD_SRC, window: int = 16, reduced_mode: bool = True) -> list:
    """Engine-address literals in the DLL sources that a Thinker write touches or sits within `window` bytes of, on
    either side (Thinker's movie hook at 0x403BD4 is 12 bytes BEFORE our amovie_project_2 entry hook at 0x403BE0).
    The DLL byte-checks its sites at Init and self-disables, so a hit here is a feature of ours going INERT (or a
    Thinker feature ours re-patches over), never a crash at launch -- but it is still a conflict for the user."""
    known = forced_options(thinker.get("assigns", []), reduced_mode)
    writes = [(w, footprint(w, base)) for w in thinker["writes"] if w.gating(reduced_mode, known)[0] != "never" and w.kind != "read_check"]
    writes.sort(key=lambda t: t[0].addr)
    starts = [w.addr for w, _ in writes]
    import bisect
    out = []
    for fname, ln, va, text in dll_literals(src_dir):
        lo, hi = va - window, va + window
        j = bisect.bisect_left(starts, lo - 8)
        while j < len(writes) and writes[j][0].addr < hi:
            w, fp = writes[j]
            if w.addr < hi and lo < w.addr + fp:
                out.append({"file": fname, "line": ln, "literal": va, "code": text, "write": _wdict(w, fp),
                            "gate": w.gating(reduced_mode, known)})
            j += 1
    return out


# ----------------------------------------------------------------------------------------------
# Pass 3: bypass -- whole engine functions Thinker replaces
# ----------------------------------------------------------------------------------------------
#
# Thinker takes an engine function away in three ways, and none of them changes a byte of ours:
#   (a) write_jump(<function entry>, its_own_function): the entry becomes `jmp thinker`; write_jump keeps no
#       trampoline, so the engine body cannot be entered at its start again;
#   (b) a pointer to the function is repointed (a vtable slot through write_word, a `push offset` through
#       write_offset);
#   (c) every `call` of the function is write_call-redirected (or remove_call-ed).
# After (b)/(c) the body is dead only when NOTHING references the function any more, so the pass accounts for every
# reference the clean exe holds (E8 / E9 / Jcc rel32, absolute dwords, a rel8 branch or a fall-through from the
# neighbour) -- including the ones that sit inside a body that is itself dead, which is how a function reached only
# from a replaced one is found: a helper it calls (Path::zoc_path), a function it ends in with a tail `jmp`
# (drone_riot, from base_drones), a callback whose address it pushes or stores (battle_routine).
#   (d) Thinker changes a branch INSIDE a function it leaves running (short_jump / long_jump / bytes that hold a
#       jmp): part of that function is no longer reached.  Measured per write as reachable-before minus
#       reachable-after inside the function (bypass()['skipped']).
# What it measures is the exe and the two source trees; what our code should do about it is the user's decision.

_JTAB = re.compile(r"dword ptr \[e[a-z]{2}\*4 \+ (0x[0-9a-f]+)\]$")
_HEX_OPERAND = re.compile(r"0x[0-9a-f]{5,8}\b")
_PAD_BYTES = frozenset((0x90, 0xCC, 0x00))
_FLOW_END = frozenset(("ret", "retf", "iretd", "int3", "hlt", "ud2"))
_CHUNK = 512        # bytes handed to the decoder at a time (capstone copies its input on every call)
_CS = None


def _cs():
    global _CS
    if _CS is None:
        import capstone
        _CS = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    return _CS


def function_extent(code: bytes, lo: int, entry: int, cap: int, keep_insns: bool = False, seeds: tuple = ()) -> dict:
    """[entry, end) of the function at `entry`, by recursive-descent disassembly (capstone): follow every branch that
    stays inside [entry, cap), read `jmp [reg*4 + table]` switch tables, stop at ret / a jump out / padding.  `code` is
    the bytes at VA `lo`; `cap` is the next known function start (never decoded past).  `end` is the end of the last
    byte REACHED (an instruction or a switch table); what lies between it and `cap` is counted in `gap` and, when it is
    not padding, `gap_other` (byte-index tables, exception funclets, or code the descent has no path to).  `flags`
    names anything that makes the bound less than certain.

    Every way the reached code names OTHER code is kept, each as (instruction, target): `calls` (direct calls),
    `tails` (a `jmp` out of [entry, cap)), `exits` (a conditional branch out of it), and `imms` (an address inside
    `code` but outside [entry, cap) that an instruction pushes, loads or stores: `push offset fn`,
    `mov [obj+8], offset fn`).  `falls` says the flow runs off the end into `cap`.  `keep_insns` adds `insn_map`
    (address -> size of every instruction reached).  `seeds`: further addresses inside (entry, cap) the descent
    starts from as well (places other code enters the function at)."""
    md = _cs()
    hi = lo + len(code)
    cap = min(cap, hi)
    seen: dict[int, int] = {}
    calls: list[tuple[int, int]] = []
    tails: list[tuple[int, int]] = []
    exits: list[tuple[int, int]] = []
    imms: list[tuple[int, int]] = []
    tables: list[tuple[int, int]] = []
    flags: set[str] = set()
    falls = False
    import heapq
    work = sorted({entry, *(x for x in seeds if entry < x < cap)})   # lowest address first: straight-line decoding then covers most branch targets
    push = heapq.heappush
    while work:
        a = heapq.heappop(work)
        if a in seen or not (entry <= a < cap):
            continue
        ended = False
        while not ended:
            chunk_end = min(cap, a + _CHUNK)
            nxt = a
            for addr, size, mnem, ops in md.disasm_lite(code[a - lo:chunk_end - lo], a):
                if addr in seen:
                    ended = True
                    break
                seen[addr] = size
                nxt = addr + size
                if mnem in _FLOW_END:
                    ended = True
                    break
                if mnem == "jmp":
                    ended = True
                    if ops.startswith("0x"):
                        t = int(ops, 16)
                        if entry <= t < cap:
                            push(work, t)
                        else:
                            tails.append((addr, t))
                    else:
                        m = _JTAB.search(ops)
                        if m:
                            tab = k = int(m.group(1), 16)
                            while lo <= k and k + 4 <= hi:
                                v = int.from_bytes(code[k - lo:k - lo + 4], "little")
                                if not (entry <= v < cap):
                                    break
                                push(work, v)
                                k += 4
                            if k > tab:
                                tables.append((tab, k))
                            else:
                                flags.add("a switch table was not resolved")
                    break
                if mnem == "call":
                    if ops.startswith("0x"):
                        calls.append((addr, int(ops, 16)))
                elif mnem[0] == "j" or mnem.startswith("loop"):
                    if ops.startswith("0x"):
                        t = int(ops, 16)
                        if entry <= t < cap:
                            push(work, t)
                        else:
                            exits.append((addr, t))
                            flags.add("a conditional branch leaves [entry, next known start)")
                elif size >= 5 and "0x" in ops:          # an imm32 / disp32 needs five bytes at least
                    for h in _HEX_OPERAND.findall(ops):
                        v = int(h, 16)
                        if lo <= v < hi and not (entry <= v < cap):
                            imms.append((addr, v))
            if ended:
                break
            if nxt >= cap:
                falls = True
                flags.add("flow runs into the next known function start")
                break
            if nxt == a or chunk_end - nxt >= 15:        # the decoder stopped with room left: not an instruction
                flags.add("undecodable bytes on a reached path")
                break
            a = nxt                                      # the chunk ran out mid-run: go on from the next instruction
    end = max([a + s for a, s in seen.items()] + [t[1] for t in tables if entry <= t[0] < cap] + [entry])
    end = min(end, cap)
    gap = code[end - lo:cap - lo]
    out = {"start": entry, "end": end, "cap": cap, "insns": len(seen), "calls": sorted(calls), "tails": sorted(tails),
           "exits": sorted(exits), "imms": sorted(imms), "falls": falls,
           "tables": sorted(tables), "flags": sorted(flags), "gap": len(gap),
           "gap_other": sum(1 for b in gap if b not in _PAD_BYTES)}
    if keep_insns:
        out["insn_map"] = seen
    return out


def where_in(ext: dict, va: int, length: int = 1) -> str | None:
    """Where [va, va+length) sits against a function extent: 'entry' (it covers the first byte), 'inside' (it starts in
    [start, end)), 'tail' (after the last reached byte but before the next known function start, and that stretch is
    not just padding), or None (outside).  THE containment rule of the pass."""
    s, e, c = ext["start"], ext["end"], ext["cap"]
    if va <= s < va + length:
        return "entry"
    if s <= va < e:
        return "inside"
    if e <= va < c and ext.get("gap_other"):
        return "tail"
    return None


class CodeIndex:
    """The clean exe's .text, scanned once: every rel32 call and jump by target.  A raw byte scan (every E8 / E9 /
    0F 8x whose rel32 lands in .text), so it cannot miss a caller a disassembler desynchronised over; the price is a
    false match when four data bytes happen to spell an exact function entry (about 1 in 2^32 per byte)."""

    def __init__(self, img: Image):
        import struct
        from collections import defaultdict
        sec = next(s for s in img.pe.sections if s.Name.rstrip(b"\0") == b".text")
        self.img = img
        self.lo = img.base + sec.VirtualAddress
        n = min(sec.Misc_VirtualSize, sec.SizeOfRawData)
        self.hi = self.lo + n
        self.code = bytes(img.data[sec.PointerToRawData:sec.PointerToRawData + n])
        self.text_raw = (sec.PointerToRawData, sec.PointerToRawData + n)
        #: file ranges of the sections that hold initialised data (vtables, callback tables): .rdata / .data
        self.data_raw = [(s.PointerToRawData, s.PointerToRawData + s.SizeOfRawData) for s in img.pe.sections
                         if s.Name.rstrip(b"\0") in (b".rdata", b".data")]
        self.calls: dict[int, list[int]] = defaultdict(list)       # target -> E8 sites
        self.jumps: dict[int, list[int]] = defaultdict(list)       # target -> E9 / 0F 8x sites
        self.extents: dict[tuple[int, int], dict] = {}             # (entry, cap) -> function_extent, shared by every tree
        self._abs: dict[int, list[int]] = defaultdict(list)        # dword value in .text -> file offsets holding it
        self._secs = [(s.PointerToRawData, s.PointerToRawData + s.SizeOfRawData, img.base + s.VirtualAddress)
                      for s in img.pe.sections]
        b2 = bytes(range((self.lo >> 16) & 0xFF, ((self.hi - 1) >> 16 & 0xFF) + 1))
        if not (self.lo >> 24) and not ((self.hi - 1) >> 24):
            pat = re.compile(rb"(?s)(?=(..[" + re.escape(b2[:1]) + b"-" + re.escape(b2[-1:]) + rb"]\x00))")
            for m in pat.finditer(bytes(img.data)):
                v = int.from_bytes(m.group(1), "little")
                if self.lo <= v < self.hi:
                    self._abs[v].append(m.start())
        code, lo, hi = self.code, self.lo, self.hi
        unpack = struct.unpack_from
        for op, bucket in ((b"\xE8", self.calls), (b"\xE9", self.jumps)):
            pos = code.find(op)
            while pos != -1 and pos + 5 <= n:
                t = (lo + pos + 5 + unpack("<i", code, pos + 1)[0]) & 0xFFFFFFFF
                if lo <= t < hi:
                    bucket[t].append(lo + pos)
                pos = code.find(op, pos + 1)
        pos = code.find(b"\x0F")
        while pos != -1 and pos + 6 <= n:
            if 0x80 <= code[pos + 1] <= 0x8F:
                t = (lo + pos + 6 + unpack("<i", code, pos + 2)[0]) & 0xFFFFFFFF
                if lo <= t < hi:
                    self.jumps[t].append(lo + pos)
            pos = code.find(b"\x0F", pos + 1)

    def in_text(self, va: int) -> bool:
        return self.lo <= va < self.hi

    def data_pointer(self, target: int) -> int | None:
        """The VA of a dword in .rdata / .data that holds `target` (the first), or None."""
        for k in self._abs.get(target, ()):
            if any(f0 <= k < f1 for f0, f1 in self.data_raw):
                return next(va + k - f0 for f0, f1, va in self._secs if f0 <= k < f1)
        return None

    def abs_refs(self, target: int) -> list[int]:
        """VAs of every dword in the file equal to `target` (a vtable slot, a `push offset`, a `mov reg, offset`)."""
        out = []
        for k in self._abs.get(target, ()):
            for f0, f1, va in self._secs:
                if f0 <= k < f1:
                    out.append(va + k - f0)
                    break
        return out


_CXX_NOISE = re.compile(r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'", re.S)
_CXX_FUNC = re.compile(r"^(?:[A-Za-z_][\w:<>,\*&\s]*?[\s\*&])?([A-Za-z_]\w*(?:::~?\w+)?)\s*\(([^;{}]*)\)\s*(?:const\s*)?\{", re.M)
_CXX_TOKEN_NL = re.compile(r"[A-Za-z_]\w*|0x[0-9A-Fa-f]+|\n")
_CXX_KEYWORDS = frozenset(("if", "for", "while", "switch", "return", "sizeof", "catch", "else", "do"))


_PARENS, _BRACES = re.compile(r"[()]"), re.compile(r"[{}]")


def _blank_debug_only(text: str) -> str:
    """`text` (comments and strings already blanked) with debug-only code blanked too: the arguments of `assert(...)`,
    the block of `if (DEBUG) {...}`, and `#ifdef BUILD_DEBUG` up to its `#else` / `#endif`.  Offsets are kept."""
    if "assert" not in text and "DEBUG" not in text:
        return text
    spans: list[tuple[int, int]] = []

    def close(k: int, pat) -> int:
        depth = 0
        for m in pat.finditer(text, k):
            depth += 1 if m.group(0) in "({" else -1
            if depth == 0:
                return m.start()
        return len(text)

    for m in re.finditer(r"\bassert\s*\(", text):
        spans.append((m.end(), close(m.end() - 1, _PARENS)))
    for m in re.finditer(r"\bif\s*\(\s*DEBUG\s*\)\s*\{", text):
        spans.append((m.end(), close(m.end() - 1, _BRACES)))
    for m in re.finditer(r"^[ \t]*#[ \t]*ifdef[ \t]+BUILD_DEBUG\b[^\n]*\n", text, re.M):
        depth, end = 1, len(text)
        for d in re.finditer(r"^[ \t]*#[ \t]*(if\w*|else|elif|endif)\b", text[m.end():], re.M):
            if d.group(1).startswith("if"):
                depth += 1
            elif d.group(1) == "endif":
                depth -= 1
            if depth == 0 or (depth == 1 and d.group(1) in ("else", "elif")):
                end = m.end() + d.start()
                break
        spans.append((m.end(), end))
    out, pos = [], 0
    for a, b in sorted(spans):
        if b <= pos:
            continue
        a = max(a, pos)
        out.append(text[pos:a])
        out.append(re.sub(r"[^\n]", " ", text[a:b]))
        pos = b
    out.append(text[pos:])
    return "".join(out)


class ThinkerSource:
    """What the pass needs from a Thinker source tree, read once:
      * `ptr`: the engine as Thinker names it -- `T name = (T)0xADDR;` pointer variables (parse_pointer_globals);
      * `externs`: which of those names a header still declares.  When Thinker ports an engine function it comments
        the `extern` out and declares its OWN function of that name (engine.h `//extern FPath_find Path_find;`, path.h
        `int __thiscall Path_find(...)`), so a name is a way to call the ENGINE only where the pointer is visible;
      * `funcs`: every function DEFINED in the tree, with the lines its definition spans;
      * `uses`: where each pointer name / each engine code address literal is used in code the RELEASE build compiles;
      * `debug_uses`: the same inside debug-only code -- `assert(...)`, `if (DEBUG) {...}`, `#ifdef BUILD_DEBUG`.
        main.h defines NDEBUG and `DEBUG 0` unless BUILD_DEBUG is set, so the released thinker.dll has none of it
        (Thinker's ports check themselves there: `assert(value == battle_fight_2(...))` is not a wrapper)."""

    def __init__(self, src: Path, text_lo: int = IMAGE_BASE, text_hi: int = IMAGE_BASE + IMAGE_LEN, ptr: dict | None = None):
        import bisect
        from collections import defaultdict
        self.src = Path(src)
        self.ptr = ptr if ptr is not None else parse_pointer_globals(self.src)
        self.by_addr: dict[int, list[str]] = defaultdict(list)
        for name, (addr, _f, _l) in self.ptr.items():
            self.by_addr[addr].append(name)
        self.externs: set[str] = set()
        self.funcs: dict[str, list[dict]] = defaultdict(list)
        self.uses: dict[object, list[tuple[str, int]]] = defaultdict(list)
        self.debug_uses: dict[object, list[tuple[str, int]]] = defaultdict(list)
        self._ranges: dict[str, list[tuple[int, int, str]]] = {}
        self._lines: dict[str, list[str]] = {}
        defs = {(f, l) for _a, f, l in self.ptr.values()}
        blank = lambda m: re.sub(r"[^\n]", " ", m.group(0))  # noqa: E731
        for f in sorted(self.src.glob("*.cpp")) + sorted(self.src.glob("*.h")):
            text = _CXX_NOISE.sub(blank, f.read_text(encoding="utf-8", errors="replace"))
            release = _blank_debug_only(text)
            nl = [m.start() for m in re.finditer("\n", text)]
            lines = self._lines[f.name] = text.split("\n")
            ranges = []
            if f.suffix == ".h":
                for m in re.finditer(r"^[ \t]*extern\b[^;(]*?\b(\w+)[ \t]*(?:\[[^\]]*\])?[ \t]*;", text, re.M):
                    self.externs.add(m.group(1))
            for m in _CXX_FUNC.finditer(text):
                name = m.group(1)
                if name in _CXX_KEYWORDS or "=" in text[m.start():m.start(1)]:
                    continue
                depth, k = 0, m.end() - 1
                for br in re.finditer(r"[{}]", text[k:]):
                    depth += 1 if br.group(0) == "{" else -1
                    if depth == 0:
                        end = k + br.end()
                        break
                else:
                    continue
                l0, l1 = bisect.bisect_left(nl, m.start(1)) + 1, bisect.bisect_left(nl, end) + 1
                self.funcs[name].append({"file": f.name, "line": l0, "end_line": l1})
                ranges.append((l0, l1, name))
            self._ranges[f.name] = sorted(ranges)
            helper = f.name == "patch.cpp"
            ptr = self.ptr

            def scan(view: str) -> list:
                """(key, line) for every pointer name / engine code literal in `view` (one C-level tokenise)."""
                got, ln = [], 1
                for t in _CXX_TOKEN_NL.findall(view):
                    if t == "\n":
                        ln += 1
                    elif t in ptr:
                        got.append((t, ln))
                    elif t[0] == "0" and len(t) > 2:
                        v = int(t, 16)
                        if text_lo <= v < text_hi:
                            got.append((v, ln))
                return got

            everywhere = scan(text)
            in_release = set(scan(release)) if release is not text else None
            for key, ln in everywhere:
                line = lines[ln - 1]
                if line.lstrip().startswith(("extern", "typedef", "#")) or (f.name, ln) in defs:
                    continue          # declarations and the pointer definitions themselves are not uses
                if isinstance(key, int) and helper and (_HELPER.match(line) or _HELPER_SLOT.match(line)):
                    continue          # the site argument of patch_setup's own write helpers
                (self.uses if in_release is None or (key, ln) in in_release else self.debug_uses)[key].append((f.name, ln))

    def visible(self, name: str, file: str) -> bool:
        """Is `name` the ENGINE pointer in this file (declared by a header, or defined in the file itself)?"""
        return name in self.ptr and (name in self.externs or self.ptr[name][1] == file)

    def func_at(self, file: str, line: int) -> str:
        for l0, l1, name in self._ranges.get(file, ()):
            if l0 <= line <= l1:
                return name
        return ""

    def resolve(self, name: str) -> tuple[str, object]:
        """What an identifier in patch.cpp stands for: ('thinker', its definitions) | ('engine', address) | ('unknown', None)."""
        if name in self.funcs and not self.visible(name, "patch.cpp"):
            return "thinker", self.funcs[name]
        if self.visible(name, "patch.cpp"):
            return "engine", self.ptr[name][0]
        if name in self.funcs:
            return "thinker", self.funcs[name]
        return "unknown", None

    def engine_uses(self, addr: int, debug: bool = False) -> list[dict]:
        """Every place Thinker's release code can reach the ENGINE function at `addr`: a visible pointer name, or the
        address as a literal (outside patch_setup's write helpers and the pointer definitions).  `debug=True` gives
        the uses inside debug-only code instead."""
        idx = self.debug_uses if debug else self.uses
        out = []
        for name in self.by_addr.get(addr, ()):
            for f, ln in idx.get(name, ()):
                if self.visible(name, f):
                    out.append({"file": f, "line": ln, "via": name, "in": self.func_at(f, ln)})
        for f, ln in idx.get(addr, ()):
            out.append({"file": f, "line": ln, "via": f"{addr:#x}", "in": self.func_at(f, ln)})
        return sorted(out, key=lambda u: (u["file"], u["line"]))

    def body_calls(self, fn: str, addr: int) -> dict | None:
        """The first call `fn`'s own body makes to the engine function at `addr` (through a visible pointer or a cast
        literal), or None."""
        for d in self.funcs.get(fn, ()):
            for u in self.engine_uses(addr):
                if u["file"] == d["file"] and d["line"] <= u["line"] <= d["end_line"]:
                    line = self._lines[u["file"]][u["line"] - 1]
                    if u["via"].startswith("0x") or re.search(rf"\b{re.escape(u['via'])}\s*\(", line):
                        return u
        return None


def _starts_after_boundary(code: bytes, off: int) -> bool:
    """Do the bytes before `off` end a function (padding, ret, a jump)?  The raw call scan also matches E8 bytes inside
    other instructions (`mov dword [ebp-0x18], 0` holds `E8 00 00 00 00`, a "call" to the next instruction), so a
    call target counts as a function start only where the code before it stops."""
    if off <= 0:
        return True
    if code[off - 1] in (0x90, 0xCC, 0xC3):
        return True
    return ((off >= 3 and code[off - 3] == 0xC2) or (off >= 5 and code[off - 5] == 0xE9) or (off >= 2 and code[off - 2] == 0xEB)
            or (off >= 6 and code[off - 6:off - 4] == b"\xFF\x25") or (off >= 7 and code[off - 7:off - 5] == b"\xFF\x24"))


def _plausible_entry(code: bytes, off: int) -> bool:
    """Could a function start at this offset?  It is 16-aligned (the engine's compiler aligns every function), the
    code before it stops (padding, ret, a jump), and it does not itself begin with a padding byte."""
    return off % 16 == 0 and 0 <= off < len(code) and code[off] not in _PAD_BYTES and _starts_after_boundary(code, off)


class FunctionStarts:
    """Known function starts in .text, each with where the knowledge comes from: Thinker's engine names, our
    terranx.h, and the targets of the exe's own direct calls (16-aligned, or called from two places).

    Two more sources are WEAK (`weak`): a `data pointer` (a dword in .rdata / .data -- a vtable slot, a callback
    table -- that holds a plausible entry, _plausible_entry) and a `jump target` (a plausible entry that a rel32 jump
    in ANOTHER function goes to: a tail call).  Nothing calls such a function directly, so before these sources its
    bytes sat in the gap of the function in front of it, or were taken for that function's own code.  A weak start
    caps the function before it only where that function demonstrably stops short of it (bypass() `extent`): a
    plausible-looking address that the function in front runs straight through is refuted, never a bound."""

    def __init__(self, code: CodeIndex, src: ThinkerSource | None = None, symbols_h: Path = SYMBOLS_H):
        self.names: dict[int, str] = {}
        self.source: dict[int, str] = {}
        self.weak: set[int] = set()
        if src is not None:
            for name, (addr, f, _l) in sorted(src.ptr.items(), key=lambda kv: (kv[1][1] != "engine.cpp", kv[1][1], kv[1][2])):
                if code.in_text(addr) and addr not in self.names:
                    self.names[addr], self.source[addr] = name, "thinker"
        if Path(symbols_h).exists():
            for m in re.finditer(r"^extern\s[^;]*?\b(\w+)\s*\([^;]*\)\s*;\s*//\s*addr:\s*0x([0-9A-Fa-f]+)",
                                 Path(symbols_h).read_text(encoding="utf-8", errors="replace"), re.M):
                addr = int(m.group(2), 16)
                if code.in_text(addr):
                    self.names.setdefault(addr, m.group(1))
                    self.source.setdefault(addr, "terranx.h")
        for t, sites in code.calls.items():
            if t not in self.source and (t % 16 == 0 or len(sites) >= 2) and _starts_after_boundary(code.code, t - code.lo):
                self.source[t] = "call target"
        import bisect
        strong = sorted(self.source)
        for t in sorted(code._abs):
            if t not in self.source and _plausible_entry(code.code, t - code.lo) and code.data_pointer(t) is not None:
                self.source[t] = "data pointer"
                self.weak.add(t)
        for t, sites in code.jumps.items():
            if t in self.source or not _plausible_entry(code.code, t - code.lo):
                continue
            home = bisect.bisect_right(strong, t)
            if any(bisect.bisect_right(strong, s) != home for s in sites):     # a jump from another function
                self.source[t] = "jump target"
                self.weak.add(t)
        self.addrs = sorted(self.source)
        self.hi = code.hi

    def name(self, addr: int) -> str:
        return self.names.get(addr) or f"FUN_{addr:06X}"

    def cap(self, addr: int) -> int:
        """The next known start after `addr`, of any kind (a weak one included)."""
        import bisect
        i = bisect.bisect_right(self.addrs, addr)
        return self.addrs[i] if i < len(self.addrs) else self.hi

    def strong_cap(self, addr: int) -> int:
        """The next start after `addr` that is not a weak one."""
        import bisect
        i = bisect.bisect_right(self.addrs, addr)
        while i < len(self.addrs) and self.addrs[i] in self.weak:
            i += 1
        return self.addrs[i] if i < len(self.addrs) else self.hi

    def strong_floor(self, addr: int) -> int | None:
        """The last start at or before `addr` that is not a weak one."""
        import bisect
        i = bisect.bisect_right(self.addrs, addr) - 1
        while i >= 0 and self.addrs[i] in self.weak:
            i -= 1
        return self.addrs[i] if i >= 0 else None

    def containing(self, addr: int) -> int | None:
        import bisect
        i = bisect.bisect_right(self.addrs, addr) - 1
        return self.addrs[i] if i >= 0 else None

    def label(self, addr: int) -> str:
        s = self.containing(addr)
        return f"{self.name(s)}+{addr - s:#x}" if s is not None else f"{addr:#x}"


_DLL_UNDO = re.compile(r"\bkUndo\s*\[\s*\]\s*=\s*\{(.*?)^\};", re.S | re.M)


def dll_undone_calls(dll_src: Path = UIMOD_SRC) -> dict[int, dict]:
    """Call sites uimod.dll puts BACK to the engine's callee after Thinker redirected them (thinkercompat.cpp
    `kUndo[] = { { site, engine callee, "why" }, ... }`): site -> {callee, file, line, note}.  At such a site Thinker's
    write_call does not hold, so the callee's engine body still runs from it (on the pinned Thinker build: the DLL
    leaves the undos out beside any other)."""
    out: dict[int, dict] = {}
    for f in sorted(Path(dll_src).glob("*.cpp")) if Path(dll_src).is_dir() else ():
        text = f.read_text(encoding="utf-8", errors="replace")
        for blk in _DLL_UNDO.finditer(text):
            body = re.sub(r"//[^\n]*", lambda m: " " * len(m.group(0)), blk.group(1))
            for m in re.finditer(r"\{\s*0x([0-9A-Fa-f]+)\s*,\s*0x([0-9A-Fa-f]+)\s*,\s*\"([^\"]*)\"", body):
                out[int(m.group(1), 16)] = {"callee": int(m.group(2), 16), "file": f.name, "note": m.group(3),
                                            "line": text.count("\n", 0, blk.start(1) + m.start()) + 1}
    return out


# ---- the game files the bypass pass reads, held to their known bytes ---------------------------------------------
# The pass answers "which engine bodies still run" from two files of the game folder: the clean engine exe and PRACX's
# DLL. A file that is not the clean one changes the answer and nothing else shows it (the live exe, which carries our
# own patch set, moves three bodies in or out of the dead list under Thinker 5.6.2; the prax.dll our installer has
# patched is other bytes than the one GOG ships). So both are accepted by MD5 only, whatever they are named, and a
# file that is absent or not one of these is a GameFileError wherever a loader below is asked -- never "no
# references".
#
# The hashes are the repo's own; test_thinker_overlap.py holds these literals equal to patches.yaml. (They are
# literals here because the re-pin resolver, which calls these loaders, must not read patches.yaml: the same
# thinker.dll resolves to the same table whatever our patch set holds.)
#: The clean engine exe. Either base gives the pass the same input: the two files differ in 39 bytes, none in .text
#: (PRACX's loader hook at 0x668160..0x668189 in _SELFMOD and three bytes at 0x682000 in .data), and the CodeIndex
#: built from each -- .text, every rel32 call and jump, every dword of the file that names a .text address -- is
#: equal (test_the_two_clean_exe_bases_give_the_pass_the_same_index; the pass's whole result was measured identical
#: on the 5.6.1 and 5.6.2 trees, and its dead list on all four pinned trees, 2026-12-20).
CLEAN_EXE_MD5 = {
    "2d0b1438eb73f98519134d7a4f6bc054": "the PRACX-patched GOG exe (patches.yaml target.md5; targets.pracx and "
                                        "targets.pracx_thinker base_md5)",
    "cc659f53cb6fa0eaaddccd0a54176647": "the un-modded GOG exe (patches.yaml target.pristine_md5; targets.vanilla "
                                        "base_md5)",
}
#: PRACX's DLL as GOG ships it: what our installer requires before it patches prax.dll, and keeps as prax.dll.bak.
CLEAN_PRACX_MD5 = {
    "89a0037b705278f6ead8526ea2dc734d": "PRACX's prax.dll as shipped (patches.yaml targets.pracx and "
                                        "targets.pracx_thinker companion prax.dll base_md5; patches_prax.yaml "
                                        "target.md5)",
}


class GameFileError(Exception):
    """A game file the bypass pass was asked to read is absent, or is not one of the accepted clean files."""


def _md5(raw: bytes) -> str:
    import hashlib
    return hashlib.md5(raw).hexdigest()


def read_clean_file(candidates: list[Path], accepted: dict[str, str], what: str) -> tuple[Path, bytes, str]:
    """(path, bytes, MD5) of the first candidate whose bytes are an accepted clean file. GameFileError when none is:
    the message names every candidate with its MD5 (or that it is absent) and every accepted MD5."""
    seen = []
    for p in candidates:
        p = Path(p)
        if not p.is_file():
            seen.append(f"{p}: absent")
            continue
        raw = p.read_bytes()
        h = _md5(raw)
        if h in accepted:
            return p, raw, h
        seen.append(f"{p}: MD5 {h}, {len(raw)} bytes")
    raise GameFileError(f"{what} was not found ({'; '.join(seen) or 'no file to look at'}). Accepted: "
                        + "; ".join(f"MD5 {h}, {why}" for h, why in accepted.items())
                        + ". The measurement is not made on any other file: it would answer differently and nothing "
                          "would show it.")


def clean_exe(path: Path | None = None) -> "Image":
    """The clean engine exe as an Image, its MD5 checked (CLEAN_EXE_MD5): `path`, or `<exe name>.bak` in the game
    folder (config.terranx_bak: the folder from SMACX_GAME_DIR / work\\game-path.txt, the exe name from
    SMACX_EXE_NAME / work\\game-exe.txt, default terranx.exe). `.checked` on the result is {"file", "md5"}: what was
    read, for the report."""
    if path is None:
        import config
        path = config.terranx_bak(required=False)
    p, raw, h = read_clean_file([Path(path)], CLEAN_EXE_MD5, "the clean engine exe")
    img = Image(p, raw)
    img.checked = {"file": p.name, "md5": h}
    return img


def pracx_dll_candidates() -> list[Path]:
    """Where PRACX's clean DLL may be, beside the game exe: `prax.dll.bak` (the original our installer keeps before
    its companion patch), then `prax.dll` (an install our installer never touched)."""
    import config
    g = config.game_dir(required=False)
    return [] if g is None else [Path(g) / "prax.dll.bak", Path(g) / "prax.dll"]


def pracx_dll_path() -> Path | None:
    """The first of pracx_dll_candidates that exists, unchecked (for a test's "is there one to read" skip); None when
    the game folder holds neither. What the pass READS is load_pracx's, which checks the bytes."""
    return next((p for p in pracx_dll_candidates() if p.is_file()), None)


def pracx_refs(raw: bytes, name: str = "prax.dll", lo: int = 0x400000, hi: int = 0x700000) -> dict:
    """Every engine address (lo <= VA < hi: the game exe's image, by default) PRACX's DLL holds as a dword, at any byte
    offset of the file (a table of engine functions and globals in its .data, an immediate in its code):
    {"file", "md5", "refs": {VA: [(file offset, section)]}}.
    PRACX calls the engine through such addresses, so an engine function whose ENTRY is among them may be entered
    from PRACX whatever Thinker did to the exe's own references.  No disassembly: a dword that only happens to equal
    an entry keeps that function alive too, which errs on the side of not calling a body dead."""
    import hashlib
    try:
        secs = [(x.PointerToRawData, x.PointerToRawData + x.SizeOfRawData, x.Name.rstrip(b"\0").decode("ascii", "replace"))
                for x in pefile.PE(data=raw, fast_load=True).sections]
    except pefile.PEFormatError:
        secs = []
    refs: dict[int, list] = {}
    assert 0 <= lo < hi <= 0x1000000, "an address below 16 MB: the scan keys on the dword's two high bytes"
    pat = b"(?s)(?=(..[" + re.escape(bytes([lo >> 16])) + b"-" + re.escape(bytes([(hi - 1) >> 16])) + b"]\x00))"
    for m in re.finditer(pat, raw):
        va = int.from_bytes(m.group(1), "little")
        if lo <= va < hi:
            refs.setdefault(va, []).append((m.start(), next((n for f0, f1, n in secs if f0 <= m.start() < f1), "?")))
    return {"file": name, "md5": hashlib.md5(raw).hexdigest(), "refs": refs}


def load_pracx(path: Path | None = None) -> dict:
    """pracx_refs of the CLEAN PRACX DLL, its MD5 checked (CLEAN_PRACX_MD5): `path`, or the first of prax.dll.bak /
    prax.dll beside the game exe that is the clean one. GameFileError when there is none: no file, or only the
    prax.dll our installer has patched. (bypass(pracx=None) still means "not read", for a caller that hands the pass
    nothing; no loader returns None.)"""
    p, raw, _h = read_clean_file([Path(path)] if path else pracx_dll_candidates(), CLEAN_PRACX_MD5, "PRACX's clean DLL")
    return pracx_refs(raw, p.name)


def load_lv(code: CodeIndex, yaml_path: Path = PATCHES, dll_src: Path = UIMOD_SRC) -> dict:
    """Our side, indexed for the bypass pass (built once; the same index serves every Thinker tree):
      * `undone`: the call sites uimod.dll restores after Thinker (dll_undone_calls);
      * `sites`: every live patches.yaml site, with the cave thunks its new bytes name and whether target
        pracx_thinker leaves it off the disk (exclude_sites: uimod.dll writes those after Thinker);
      * `dll`: every engine code literal in the DLL sources (dll_literals, .cpp and .h);
      * `code_refs`: every engine .text address our NEW code names -- a call / jump / push / immediate inside a cave
        thunk or a site's new bytes (templates resolved against the symbol table, then disassembled).  A thunk's
        return address is one of these."""
    import bisect
    spec = _patches_spec(yaml_path)
    raw_sites, caves, symbols = spec.get("sites", []) or [], spec.get("code_caves", []) or [], spec.get("symbols", {}) or {}
    symtab = ap.build_symbol_table(symbols, caves)
    try:
        excluded = set(ap.TargetSpec("pracx_thinker", (spec.get("targets") or {})["pracx_thinker"]).exclude_sites)
    except (KeyError, ValueError, TypeError):
        excluded = set()
    # cave thunk blocks
    blocks = []                                    # (va, end, cave id, block id)
    for c in caves:
        cva = int(c["virtual_addr"])
        for b in c.get("contents") or []:
            if "bytes" not in b:
                continue
            try:
                raw = ap.ByteTemplate(str(b["bytes"])).resolve(cva + int(b["offset"]), symtab)
            except (KeyError, ValueError):
                continue
            blocks.append({"va": cva + int(b["offset"]), "end": cva + int(b["offset"]) + len(raw), "cave": c["id"],
                           "id": b["id"], "raw": raw, "roots": set(), "next": set()})
    blocks.sort(key=lambda b: b["va"])
    bstarts = [b["va"] for b in blocks]

    def block_at(va: int):
        i = bisect.bisect_right(bstarts, va) - 1
        return blocks[i] if i >= 0 and blocks[i]["va"] <= va < blocks[i]["end"] else None

    md = _cs()
    code_refs = []

    def scan(raw: bytes, va: int, owner: dict, kind_owner: str):
        """Engine .text addresses named by this code; returns the cave blocks it branches to."""
        nxt = set()
        for addr, _size, mnem, ops in md.disasm_lite(raw, va):
            if "0x" not in ops:
                continue
            branch = ops.startswith("0x") and (mnem == "call" or mnem[0] == "j" or mnem.startswith("loop"))
            for h in re.findall(r"0x[0-9a-f]+", ops):
                t = int(h, 16)
                if code.in_text(t):
                    kind = ("call" if mnem == "call" else "jump") if branch else ("push" if mnem == "push" else "imm")
                    code_refs.append({"target": t, "kind": kind, "at": addr, "owner": kind_owner, **owner})
                else:
                    b = block_at(t)
                    if b is not None:
                        nxt.add(b["va"])
        return nxt

    for b in blocks:
        b["next"] = scan(b["raw"], b["va"], {"thunk": b["id"], "cave": b["cave"]}, "thunk")
    sites = []
    for s in raw_sites:
        if s.get("status") == "skip" or not s.get("length"):
            continue
        va = int(s["virtual_addr"])
        rec = {"id": s["id"], "group": s.get("group"), "function": s.get("function", ""), "va": va,
               "length": int(s["length"]), "excluded": s["id"] in excluded, "thunks": []}
        if s.get("new_bytes"):
            try:
                tpl = ap.ByteTemplate(str(s["new_bytes"]))
                raw = tpl.resolve(va, symtab)
            except (KeyError, ValueError):
                tpl, raw = None, b""
            first = set()
            if tpl is not None:
                for name in tpl.referenced_symbols():
                    b = block_at(symtab.get(name, 0))
                    if b is not None:
                        first.add(b["va"])
                first |= scan(raw, va, {"site": s["id"], "group": s.get("group"), "site_va": va}, "site")
            # every thunk this site can reach (a thunk may chain into another)
            todo, reach = list(first), set()
            while todo:
                k = todo.pop()
                if k in reach:
                    continue
                reach.add(k)
                todo.extend(blocks[bisect.bisect_left(bstarts, k)]["next"])
            for k in reach:
                blocks[bisect.bisect_left(bstarts, k)]["roots"].add(s["id"])
            rec["thunks"] = sorted(blocks[bisect.bisect_left(bstarts, k)]["id"] for k in first)
        sites.append(rec)
    sites.sort(key=lambda s: s["va"])
    roots = {b["id"]: sorted(b["roots"]) for b in blocks}
    for r in code_refs:
        if r["owner"] == "thunk":
            r["used_by"] = roots.get(r["thunk"], [])
    code_refs.sort(key=lambda r: (r["target"], r["at"]))
    dll = sorted(({"file": f, "line": ln, "literal": va, "code": text}
                  for f, ln, va, text in dll_literals(dll_src, ("*.cpp", "*.h"))),
                 key=lambda d: (d["literal"], d["file"], d["line"]))
    return {"sites": sites, "site_vas": [s["va"] for s in sites], "site_by_id": {s["id"]: s for s in sites},
            "dll": dll, "dll_vas": [d["literal"] for d in dll],
            "code_refs": code_refs, "ref_targets": [r["target"] for r in code_refs], "undone": dll_undone_calls(dll_src)}


def lv_inside(lv: dict, ext: dict) -> dict:
    """Everything of ours that sits in the function's extent (where_in): sites, DLL literals, and the engine addresses
    our own new code names there (a thunk's return address, a jump back into the body)."""
    import bisect
    s, c = ext["start"], ext["cap"]
    out = {"sites": [], "dll": [], "code_refs": []}
    for x in lv["sites"][max(0, bisect.bisect_left(lv["site_vas"], s) - 4):bisect.bisect_left(lv["site_vas"], c)]:
        w = where_in(ext, x["va"], x["length"])
        if w:
            out["sites"].append({**x, "where": w, "offset": x["va"] - s})
    for x in lv["dll"][bisect.bisect_left(lv["dll_vas"], s):bisect.bisect_left(lv["dll_vas"], c)]:
        w = where_in(ext, x["literal"])
        if w:
            out["dll"].append({**x, "where": w, "offset": x["literal"] - s})
    for x in lv["code_refs"][bisect.bisect_left(lv["ref_targets"], s):bisect.bisect_left(lv["ref_targets"], c)]:
        w = where_in(ext, x["target"])
        if w:
            out["code_refs"].append({**x, "where": w, "offset": x["target"] - s})
    return out


def lv_at_call_sites(lv: dict, callers: list[int], dead_of) -> dict:
    """Ours at the CALL SITES of a replaced function: a site or DLL literal on the 5-byte call (or its resume address).
    That code is in the caller, so it still runs -- unless the caller is itself inside a replaced body (`dead_of`)."""
    import bisect
    out = {"sites": [], "dll": []}
    for c in callers:
        if dead_of(c) is not None:
            continue
        for x in lv["sites"][max(0, bisect.bisect_left(lv["site_vas"], c) - 4):bisect.bisect_left(lv["site_vas"], c + 5)]:
            if x["va"] < c + 5 and c < x["va"] + x["length"]:
                out["sites"].append({**x, "call_site": c})
        for x in lv["dll"][bisect.bisect_left(lv["dll_vas"], c):bisect.bisect_right(lv["dll_vas"], c + 5)]:
            out["dll"].append({**x, "call_site": c, "offset": x["literal"] - c})
    return out


def _paren(cond: str) -> str:
    return f"({cond})" if re.search(r"&&|\|\|", cond) else cond


def _target_name(expr: str) -> str:
    """`(int)Path_find` / `(void*)mod_turn_timer` -> the identifier."""
    m = re.fullmatch(r"[A-Za-z_]\w*", re.sub(r"\([^()]*\)", "", expr).strip())
    return m.group(0) if m else ""


def lv_in_ranges(lv: dict, ranges: list) -> dict:
    """Everything of ours inside the given [lo, hi) address ranges: sites that overlap one, DLL literals and the
    engine addresses our own new code names that fall in one."""
    import bisect
    out = {"sites": [], "dll": [], "code_refs": []}
    for lo, hi in ranges:
        for x in lv["sites"][max(0, bisect.bisect_left(lv["site_vas"], lo) - 4):bisect.bisect_left(lv["site_vas"], hi)]:
            if x["va"] < hi and lo < x["va"] + x["length"] and x not in out["sites"]:
                out["sites"].append(x)
        out["dll"] += lv["dll"][bisect.bisect_left(lv["dll_vas"], lo):bisect.bisect_left(lv["dll_vas"], hi)]
        out["code_refs"] += lv["code_refs"][bisect.bisect_left(lv["ref_targets"], lo):bisect.bisect_left(lv["ref_targets"], hi)]
    return out


def bytes_after_write(w: Write, have: bytes, outside: int) -> bytes | None:
    """What the bytes at w.addr hold after Thinker's write, given what they hold now (`have`, at least the
    footprint).  Where the real operand depends on thinker.dll's load address the opcode is exact and the operand a
    stand-in with the same meaning for control flow: a `jmp` goes to `outside` (an address in no function), a `call`
    returns.  None when the bytes written are not literal in the source."""
    k = w.kind
    if k == "short_jump":
        return b"\xEB" if have[0] in SHORT_JCC else have[:1]
    if k == "long_jump":
        return b"\x90\xE9" if int.from_bytes(have[:2], "little") in LONG_JCC else have[:2]
    if k == "write_jump":
        return b"\xE9" + ((outside - w.addr - 5) & 0xFFFFFFFF).to_bytes(4, "little")
    if k == "write_call":
        return b"\x90\xE8" + bytes(4) if have[:2] == b"\xFF\x15" else b"\xE8" + bytes(4)
    if k == "write_offset":
        return have[:5]
    if k in ("veh_operand", "read_check"):
        return have[:w.length or w.width]
    return w.new


_REL8 = frozenset([0xEB, 0xE0, 0xE1, 0xE2, 0xE3] + list(range(0x70, 0x80)))      # jmp / loop* / jecxz / jcc, rel8


def _tally(items) -> dict:
    out: dict = {}
    for x in items:
        out[x] = out.get(x, 0) + 1
    return dict(sorted(out.items()))


def _branches_in(w: Write, code: CodeIndex, insns=None) -> list:
    """Which control transfers the bytes a write leaves at its address spell, on the clean bytes: a sorted subset of
    'jmp', 'jcc', 'call', 'ret'.  Empty for a write of data or of straight-line code.  Read in the context of the
    instruction the write lands in (`insns()`: address -> size of the owning function's instructions), so two bytes
    written into an immediate (`write_word(0x4D4479, 192, 224)`: E0 00 would read `loopne`) are not a branch."""
    if w.kind in ("short_jump", "long_jump", "write_jump"):
        return ["jmp"]
    if w.kind == "write_call":
        return ["call"]
    if w.kind in ("remove_call", "write_offset", "veh_operand", "read_check") or not w.new:
        return []
    start = w.addr
    insns = insns() if insns else None
    if insns and start not in insns:
        start = next((x for x in range(w.addr - 1, w.addr - 15, -1) if x in insns and x + insns[x] > w.addr), w.addr)
    o, end = start - code.lo, w.addr + len(w.new)
    buf = bytearray(code.code[o:o + (end - start) + 16])
    buf[w.addr - start:w.addr - start + len(w.new)] = bytes(w.new)
    out = set()
    for addr, _n, mnem, _ops in _cs().disasm_lite(bytes(buf), start):
        if addr >= end:
            break
        if mnem == "jmp" or mnem == "call":
            out.add(mnem)
        elif mnem.startswith("ret"):
            out.add("ret")
        elif mnem[0] == "j" or mnem.startswith("loop"):
            out.add("jcc")
    return sorted(out)


def _reach_mask(data: bytes, a: int, cap: int, seeds: tuple = ()) -> bytearray:
    """One byte per address of [a, cap): 1 where an instruction the descent reaches from `a` (and `seeds`) covers it."""
    m = bytearray(cap - a)
    for addr, size in function_extent(data, a, a, cap, keep_insns=True, seeds=seeds)["insn_map"].items():
        m[addr - a:addr - a + size] = b"\x01" * size
    return m


def _rel32_target(buf, off: int, lo: int) -> tuple[int, int] | None:
    """(length, target VA) when the bytes at `off` spell a rel32 call / jmp / jcc."""
    if off < 0 or off + 5 > len(buf):
        return None
    if buf[off] in (0xE8, 0xE9):
        return 5, (lo + off + 5 + int.from_bytes(buf[off + 1:off + 5], "little", signed=True)) & 0xFFFFFFFF
    if buf[off] == 0x0F and off + 6 <= len(buf) and 0x80 <= buf[off + 1] <= 0x8F:
        return 6, (lo + off + 6 + int.from_bytes(buf[off + 2:off + 6], "little", signed=True)) & 0xFFFFFFFF
    return None


def _measure_function(code: CodeIndex, a: int, cap: int, units: list, seeds0: tuple = (), seeds1: tuple = ()) -> list:
    """For each unit of writes inside the function [a, cap) -- (is unconditional, [(Write, footprint), ...]), in
    Thinker's order -- the [lo, hi) ranges that are reachable before it and not after, and how it went:
    (ranges, 'skips' | 'none' | 'unreached' | 'not literal').  A last entry holds what all units together make
    unreachable from the clean bytes.  Reachable = from the entry and from every place other code enters the hull:
    `seeds0` on the clean image, `seeds1` on the image that carries Thinker's writes (Scient's patch moves
    Caviar_init_class's entry 0x258 bytes into the old body and re-points its callers)."""
    clean = code.code[a - code.lo:cap - code.lo]

    def apply(buf: bytearray, wr: bytearray, ws: list) -> bool:
        literal = True
        for w, fp in ws:
            o = w.addr - a
            new = bytes_after_write(w, bytes(buf[o:o + max(fp, 6)]), code.hi)
            if new is None:
                literal = False
                continue
            new = new[:len(buf) - o]
            buf[o:o + len(new)] = new
            n = len(wr[o:o + max(fp, len(new))])
            wr[o:o + n] = b"\x01" * n
        return literal

    def ranges_of(before: bytearray, after: bytearray, wr: bytearray) -> list:
        out = []
        for i in range(len(clean)):
            if before[i] and not after[i] and not wr[i]:
                if out and out[-1][1] == a + i:
                    out[-1][1] = a + i + 1
                else:
                    out.append([a + i, a + i + 1])
        return out

    def step(buf: bytearray, mask: bytearray, ws: list) -> tuple:
        # only the unit's OWN bytes are left out of its stretch (they are an overlap, pass 1's business); code an
        # earlier unit of Thinker's wrote and this one jumps over is a stretch like any other
        nb, own = bytearray(buf), bytearray(len(buf))
        literal = apply(nb, own, ws)
        if nb == buf:
            return nb, mask, ([], "none" if literal else "not literal")
        after = _reach_mask(bytes(nb), a, cap, seeds1)
        if not any(mask[w.addr - a] or after[w.addr - a] for w, _fp in ws):
            return nb, after, ([], "unreached")
        r = ranges_of(mask, after, own)
        return nb, after, (r, "skips" if r else "none")

    mask0 = _reach_mask(clean, a, cap, seeds0)
    buf, mask = bytearray(clean), mask0
    results: list = [None] * len(units)
    for i, (always, ws) in enumerate(units):
        if always:
            buf, mask, results[i] = step(buf, mask, ws)
    if seeds1 != seeds0 and mask is mask0:
        mask = _reach_mask(clean, a, cap, seeds1)      # no unconditional unit here: the option units' "before"
    for i, (always, ws) in enumerate(units):
        if not always:
            results[i] = step(buf, mask, ws)[2]
    together = []
    if len(units) > 1:
        allb, allw = bytearray(clean), bytearray(len(clean))
        for _always, ws in units:
            apply(allb, allw, ws)
        together = ranges_of(mask0, _reach_mask(bytes(allb), a, cap, seeds1), allw) if allb != clean else []
    return results + [(together, "skips" if together else "none")]


def _skipped_ranges(flow: list, code: CodeIndex, lv: dict, owner, extent, dead_of, funcs: dict, starts, st: dict) -> list:
    """The records of bypass()['skipped']: one per unit of Thinker writes that makes code of a still-running function
    unreachable (see the comment at the call).  `flow`: (Write, footprint, gate, gates) in Thinker's order."""
    import bisect
    from collections import defaultdict
    by_fn: dict = defaultdict(list)
    after: dict = defaultdict(list)                # replaced function -> writes after its last reached byte
    census: dict[int, dict] = {}                   # flow index -> the row of a write whose bytes carry a branch
    insn_cache = code.__dict__.setdefault("insn_cache", {})

    def insns_of(a: int) -> dict:
        k = (a, extent(a)["cap"])
        if k not in insn_cache:
            insn_cache[k] = function_extent(code.code, code.lo, k[0], k[1], keep_insns=True)["insn_map"]
        return insn_cache[k]

    for i, (w, fp, gate, gates) in enumerate(flow):
        a = owner(w.addr)
        carries = _branches_in(w, code, (lambda: insns_of(a)) if a is not None else None) if w.kind != "scient" else []
        if carries:
            census[i] = {"write": _wdict(w, fp), "gate": gate, "gates": list(gates), "carries": carries,
                         "function": a, "name": starts.name(a) if a is not None else "", "result": "no function"}
        if a is None:
            st["unreached"].append({"writes": [_wdict(w, fp)], "function": None, "name": "", "why": "the address is in no known function"})
        elif dead_of(a) is not None and w.addr >= extent(a)["end"]:
            # the hull of a replaced function, but past the last byte any path from its entry reaches: nothing shows
            # these bytes are that function's code (a function nothing references, an exception funclet), so the
            # write is counted neither as "inside a replaced body" nor for a function that still runs
            after[a].append((w, fp))
            if carries:
                census[i]["result"] = "after a replaced body"
        elif dead_of(a) is not None:
            st["in_replaced_bodies"] += 1
            st.setdefault("in_replaced_by_kind", {})
            st["in_replaced_by_kind"][w.kind] = st["in_replaced_by_kind"].get(w.kind, 0) + 1
            if carries:
                census[i]["result"] = "replaced body"
        else:
            by_fn[a].append((i, w, fp, gate, gates))
    st["after_replaced"] = [{"writes": [_wdict(w, fp) for w, fp in ws], "function": a, "name": starts.name(a),
                             "end": extent(a)["end"], "cap": extent(a)["cap"]} for a, ws in sorted(after.items())]
    cache = code.__dict__.setdefault("skip_cache", {})         # kept on the CodeIndex: the next tree reuses it

    # Where other code enters a function below its start.  On the clean image: the rel32 targets of the scan.  On
    # Thinker's image: those whose instruction its writes left alone, plus every rel32 call / jump its literal
    # writes put anywhere in .text (every option on: an entry too many hides a skipped stretch, it never invents one).
    if "entry_targets" not in code.__dict__:
        code.entry_targets = sorted(set(code.calls) | set(code.jumps))
    ptext, lo = bytearray(code.code), code.lo
    for w, fp, _g, _gs in flow:
        o = w.addr - lo
        new = bytes_after_write(w, bytes(ptext[o:o + max(fp, 6)]), code.hi)
        if new is not None and w.kind not in ("write_call", "write_jump"):       # those go to thinker.dll
            ptext[o:o + len(new)] = new
    made = set()
    for w, fp, _g, _gs in flow:
        o = w.addr - lo
        for q in range(o - 5, o + fp):
            x = _rel32_target(ptext, q, lo)
            if x and q + x[0] > o and code.in_text(x[1]) and ptext[q:q + x[0]] != code.code[q:q + x[0]]:
                made.add((lo + q, x[1]))

    def entries(a: int, cap: int) -> tuple:
        ts = code.entry_targets
        before, after = set(), set()
        for t in ts[bisect.bisect_right(ts, a):bisect.bisect_left(ts, cap)]:
            sites = [x for x in code.calls.get(t, []) + code.jumps.get(t, []) if not (a <= x < cap)]
            if sites:
                before.add(t)
                if any((_rel32_target(ptext, x - lo, lo) or (0, 0))[1] == t for x in sites):
                    after.add(t)
        after.update(t for x, t in made if a < t < cap and not (a <= x < cap))
        return tuple(sorted(before)), tuple(sorted(after))

    out = []

    def rec(a: int, ws: list, kind: str, ranges: list) -> dict:
        gate = "always" if all(g == "always" for _i, _w, _fp, g, _gs in ws) else "option"
        f = funcs.get(a)
        ins = lv_in_ranges(lv, ranges)
        return {"function": a, "name": starts.name(a), "kind": kind, "writes": [_wdict(w, fp) for _i, w, fp, _g, _gs in ws],
                "gate": gate, "gates": sorted({c for _i, _w, _fp, _g, gs in ws for c in gs}) if gate == "option" else [],
                "function_body": f["body"] if f else "runs", "ranges": ranges, "bytes": sum(h - l for l, h in ranges),
                "inside": ins, "lv_count": sum(len(v) for v in ins.values())}

    for a, ws in sorted(by_fn.items()):
        cap = extent(a)["cap"]
        # units: Scient's bytes of this function together, every other write with the writes it overlaps or abuts
        groups, scient = [], [x for x in ws if x[1].kind == "scient"]
        for x in sorted((x for x in ws if x[1].kind != "scient"), key=lambda x: x[1].addr):
            if groups and x[1].addr <= groups[-1][0]:
                groups[-1][1].append(x)
                groups[-1][0] = max(groups[-1][0], x[1].addr + x[2])
            else:
                groups.append([x[1].addr + x[2], [x]])
        units = ([sorted(scient, key=lambda x: x[0])] if scient else []) + [sorted(g, key=lambda x: x[0]) for _e, g in groups]
        units.sort(key=lambda u: u[0][0])                        # Thinker's order, by each unit's first write
        seeds0, seeds1 = entries(a, cap)
        key = (a, cap, seeds0, seeds1, tuple((all(x[3] == "always" for x in u),
                                              tuple((x[1].addr, x[1].kind, x[1].new) for x in u)) for u in units))
        if key not in cache:
            cache[key] = _measure_function(code, a, cap, [(k[0], [(x[1], x[2]) for x in u]) for k, u in zip(key[4], units)],
                                           seeds0, seeds1)
        res = cache[key]
        told: set = set()
        for u, (ranges, how) in zip(units, res):
            st["units"] += 1
            for x in u:
                if x[0] in census:
                    census[x[0]]["result"] = {"skips": "skips", "none": "no change", "unreached": "unreached"}.get(how, how)
                    census[x[0]]["ranges"] = ranges
            if how == "skips":
                out.append(rec(a, u, "scient" if u[0][1].kind == "scient" else "write", ranges))
                told.update(i for l, h in ranges for i in range(l, h))
            elif how == "unreached":
                st["unreached"].append({"writes": [_wdict(x[1], x[2]) for x in u], "function": a, "name": starts.name(a),
                                        "why": f"no path from the entry of {starts.name(a)} reaches any of its bytes, before or after"})
            elif how == "not literal":
                st["not_literal"] += 1
            else:
                st["no_effect"] += 1
        extra = [r for r in res[-1][0] if not all(i in told for i in range(r[0], r[1]))]
        if extra and len(units) > 1:
            out.append(rec(a, [x for u in units for x in u], "combined", extra))
    out.sort(key=lambda r: (r["ranges"][0][0], r["kind"]))
    rows = [census[i] for i in sorted(census)]
    st["census"] = rows
    st["census_counts"] = {"writes": len(rows), "by_kind": _tally(r["write"]["kind"] for r in rows),
                           "by_result": _tally(r["result"] for r in rows),
                           "jumps": sum(1 for r in rows if set(r["carries"]) & {"jmp", "jcc", "ret"}),
                           "jumps_by_result": _tally(r["result"] for r in rows if set(r["carries"]) & {"jmp", "jcc", "ret"})}
    st.update({"flow_changing": sum(r["kind"] != "combined" for r in out),
               "combined": sum(r["kind"] == "combined" for r in out),
               "with_lv_inside": sum(1 for r in out if r["lv_count"]),
               "by_kind": _counts([Write(r["writes"][0]["kind"], 0, 0, (), 0) for r in out if r["kind"] != "combined"])})
    return out


def bypass(thinker: dict, thinker_src: Path, base: Image, lv: dict | None = None, code: CodeIndex | None = None,
           reduced_mode: bool = True, yaml_path: Path = PATCHES, dll_src: Path = UIMOD_SRC,
           pracx: dict | None = None) -> dict:
    """The bypass measurement for one Thinker tree (see the block comment above).  `code` (CodeIndex of the clean
    exe) and `lv` (load_lv) are tree-independent: build them once when measuring several trees.  `pracx`
    (load_pracx / pracx_refs): the engine addresses PRACX's DLL holds; a function whose entry is among them is never
    called dead on the strength of the exe's references alone (body `pracx`).  None = PRACX's DLL was not read, and
    the result says so."""
    import bisect
    from collections import defaultdict
    code = code or CodeIndex(base)
    lv = lv or load_lv(code, yaml_path, dll_src)
    src = ThinkerSource(Path(thinker_src), code.lo, code.hi, thinker.get("globals"))
    starts = FunctionStarts(code, src)
    known = forced_options(thinker.get("assigns", []), reduced_mode)
    stats = {"import_calls": 0, "unreadable": 0}

    def wrec(w, fp, gate, gates, **kw):
        return {"write": _wdict(w, fp), "gate": gate, "gates": list(gates), **kw}

    extents: dict[int, dict] = {}
    refuted: set[int] = set()                      # weak starts the function in front runs through: not bounds

    def raw_extent(a: int, cap: int) -> dict:
        if (a, cap) not in code.extents:
            code.extents[(a, cap)] = function_extent(code.code, code.lo, a, cap)
        return code.extents[(a, cap)]

    def stops_short(a: int, e: dict) -> bool:
        """Does the function at `a`, decoded up to the weak start e['cap'], end before it?  Not when its flow runs
        off the end, a conditional branch goes on past the cap, or a jump lands beyond it somewhere that is no known
        start (a jump TO a start is a tail call)."""
        cap, far = e["cap"], starts.strong_cap(a)
        return not (e["falls"] or any(cap <= t < far for _s, t in e["exits"])
                    or any(cap <= t < far and t not in starts.source for _s, t in e["tails"]))

    def extent(a: int) -> dict:
        if a not in extents:
            cap = starts.cap(a)
            while True:
                e = raw_extent(a, cap)
                if cap not in starts.weak or stops_short(a, e):
                    break
                refuted.add(cap)
                cap = starts.cap(cap)
            e = dict(e)
            e["cap_name"] = starts.name(cap) if cap < code.hi else "(end of .text)"
            e["cap_source"] = starts.source.get(cap, "end of .text")
            e["method"] = "capstone recursive descent from the entry; capped at the next known function start"
            extents[a] = e
        return extents[a]

    def owner(pos: int) -> int | None:
        """The function whose hull [start, accepted cap) holds `pos`: from the last strong start, cap by cap, so a
        refuted weak start is never taken for a function."""
        a = starts.strong_floor(pos)
        while a is not None and a <= pos:
            c = extent(a)["cap"]
            if pos < c:
                return a
            a = c if c < code.hi else None
        return None

    def starts_function(a: int) -> bool:
        """Is `a` where a function starts -- what a write_jump there must be to replace a WHOLE function?  A known
        start that the function in front does not run through (a refuted weak start is code of that function); or,
        for an address no source names, a plausible entry (16-aligned, the code before it stops) at or past the last
        byte the function in front reaches.  A 16-aligned address alone proves nothing: compilers align loop heads
        too."""
        if a in starts.source:
            return a not in starts.weak or owner(a) == a
        g = owner(a)
        return _plausible_entry(code.code, a - code.lo) and (g is None or a >= extent(g)["end"])

    entry_jumps: dict[int, list] = defaultdict(list)
    redir: dict[tuple[int, str], list] = defaultdict(list)       # (position, call|jump|abs) -> Thinker's writes there
    other: list[tuple[int, int, dict]] = []                       # every other write, for "overwritten" references
    flow: list[tuple[Write, int, str, tuple]] = []                # ... those in .text, for the skipped-range measurement
    targets: set[int] = set()
    for w in thinker["writes"]:
        gate, gates = w.gating(reduced_mode, known)
        if gate == "never" or w.kind == "read_check":
            continue
        fp = footprint(w, base)
        b = base.rd(w.addr, 6)
        if b is None:
            stats["unreadable"] += 1
            continue
        rel = lambda n: (w.addr + n + 4 + int.from_bytes(b[n:n + 4], "little", signed=True)) & 0xFFFFFFFF  # noqa: E731
        name = _target_name(w.target)
        if w.kind == "write_jump":
            if starts_function(w.addr):
                entry_jumps[w.addr].append(wrec(w, fp, gate, gates, to=name))
                continue
            # anywhere else it is a jump out of the middle of a function: a redirect of the jmp already there, or a
            # write measured with the other flow-changing ones (what it makes unreachable, `skipped`)
            if b[0] == 0xE9 and code.in_text(rel(1)):
                redir[(w.addr, "jump")].append(wrec(w, fp, gate, gates, to=name, target=rel(1), how="redirected"))
                targets.add(rel(1))
                continue
        elif w.kind in ("write_call", "remove_call"):
            if w.kind == "write_call" and b[:2] == b"\xFF\x15":
                stats["import_calls"] += 1
                continue
            if b[0] == 0xE8 and code.in_text(rel(1)):
                redir[(w.addr, "call")].append(wrec(w, fp, gate, gates, to=name, target=rel(1),
                                                    how="removed" if w.kind == "remove_call" else "redirected"))
                targets.add(rel(1))
                continue
        elif w.kind == "write_offset":
            old = int.from_bytes(b[1:5], "little")
            if b[0] == 0x68 and code.in_text(old):
                redir[(w.addr + 1, "abs")].append(wrec(w, fp, gate, gates, to=name, target=old, how="redirected"))
                targets.add(old)
                continue
        elif w.kind in ("write_word", "direct") and fp == 4 and w.new is None:
            old = int.from_bytes(b[:4], "little")
            if code.in_text(old) and (w.kind == "direct" or w.old == b[:4]):
                redir[(w.addr, "abs")].append(wrec(w, fp, gate, gates, to=name, target=old, how="redirected"))
                targets.add(old)
                continue
        other.append((w.addr, w.addr + fp, _wdict(w, fp)))
        if code.in_text(w.addr) and w.kind != "veh_operand":      # an operand that names the unit array: never a branch
            flow.append((w, fp, gate, gates))
    other.sort(key=lambda t: t[0])
    other_starts = [t[0] for t in other]
    other_span = max([t[1] - t[0] for t in other] + [1])

    def overwritten(pos: int, n: int):
        j = bisect.bisect_left(other_starts, pos - other_span)
        while j < len(other) and other[j][0] < pos + n:
            if pos < other[j][1]:
                return other[j][2]
            j += 1
        return None

    dead: list[tuple[int, int, int]] = []          # (start, end, function) of every body that no longer runs
    dead_starts: list[int] = []

    def dead_of(pos: int):
        i = bisect.bisect_right(dead_starts, pos) - 1
        return dead[i][2] if i >= 0 and dead[i][0] <= pos < dead[i][1] else None

    near_cache: dict[int, list] = {}

    def near_refs(t: int) -> list[tuple[int, str]]:
        """References the rel32 / dword scans cannot hold: a rel8 branch to `t` from a neighbouring function, and the
        function in front falling into it.  Only DECODED instructions count (two bytes that spell a short jump inside
        another instruction are not one), so the neighbour is disassembled -- and only when its bytes can hold one."""
        if t not in near_cache:
            out, b, off = [], code.code, t - code.lo
            for q in range(max(0, off - 129), min(len(b) - 1, off + 126)):
                if b[q] in _REL8 and q + 2 + (b[q + 1] - 256 if b[q + 1] > 127 else b[q + 1]) == off:
                    g = owner(code.lo + q)
                    if g is not None and g != t and any(
                            x == (code.lo + q, t) for x in extent(g)["tails"] + extent(g)["exits"]):
                        out.append((code.lo + q, "jump"))
            if off > 0 and not _starts_after_boundary(b, off):
                g = owner(t - 1)
                if g is not None and g != t and raw_extent(g, t)["falls"]:
                    out.append((t - 1, "fall"))
            near_cache[t] = out
        return near_cache[t]

    def refs_of(t: int) -> list[tuple[int, str]]:
        return ([(s, "call") for s in code.calls.get(t, ())] + [(s, "jump") for s in code.jumps.get(t, ())]
                + [(s, "abs") for s in code.abs_refs(t)] + near_refs(t))

    funcs: dict[int, dict] = {}
    orphan_cands: set[int] = set()
    pracx_at = (pracx or {}).get("refs", {})       # engine VA -> where PRACX's DLL holds it
    undone = lv.get("undone", {})                  # Thinker call sites uimod.dll puts back to the engine callee

    def undo_at(pos: int, typ: str, t: int):
        u = undone.get(pos) if typ == "call" else None
        return u if u and u["callee"] == t else None

    def is_self(t: int, pos: int) -> bool:
        """Is `pos` inside the function at `t` (a reference from itself)?  Only in what a path from its entry
        reaches, [t, end): the bytes between `end` and the next known start are code of no known function, and a
        reference from there is of unknown origin -- it keeps `t` alive (judge), it is never t's own.  Past a weak
        start only when the function runs through it (the accepted cap of extent())."""
        c1 = starts.cap(t)
        if not (t <= pos < c1 or (c1 <= pos < starts.strong_cap(t) and t in starts.source)):
            return False                               # (outside every possible hull: no decode needed)
        return pos < extent(t)["end"]

    def has_live_branch(t: int) -> bool:
        """A call / jump to `t` that nothing of Thinker's takes: the cheap test, before the absolute-reference scan."""
        for typ, sites in (("call", code.calls.get(t, ())), ("jump", code.jumps.get(t, ()))):
            for pos in sites:
                if ((pos, typ) not in redir or undo_at(pos, typ, t)) and dead_of(pos) is None and not is_self(t, pos):
                    return True
        return False

    def judge(t: int) -> list[dict]:
        out = []
        for pos, typ in refs_of(t):
            r = {"addr": pos, "type": typ, "in": starts.label(pos) if code.in_text(pos) else base.res.section_for(pos)}
            ws = redir.get((pos, typ))
            d = dead_of(pos) if code.in_text(pos) else None
            if ws:
                r["status"] = "removed" if all(x["how"] == "removed" for x in ws) else "redirected"
                u = undo_at(pos, typ, t)
                if u:                                # Thinker's write is there, and our DLL writes the engine call back
                    r["status"], r["undo"] = "restored", u
                r["to"] = sorted({x["to"] for x in ws if x["how"] != "removed"})
                r["gate"] = "always" if any(x["gate"] == "always" for x in ws) else "option"
                r["gates"] = sorted({g for x in ws for g in x["gates"]}) if r["gate"] == "option" else []
                r["line"] = ws[0]["write"]["line"]
            elif d is not None:
                r["status"], r["dead_in"] = "dead", d
            elif is_self(t, pos):
                r["status"] = "self"
            else:
                ow = overwritten(pos, 4 if typ == "abs" else 5)
                r["status"] = "overwritten" if ow else "live"
                if ow:
                    r["by"] = ow
                g = owner(pos) if code.in_text(pos) else None
                if g is not None and pos >= extent(g)["end"]:
                    # after the last byte any path from g's entry reaches: not known to be g's code, or anyone's
                    r["origin"] = "unknown"
                    r["in"] = f"unreached bytes after {starts.name(g)} (+{pos - g:#x}), origin unknown"
            out.append(r)
        return out

    def wrap_of(t: int, names: list[str], kind: str) -> tuple[str, str, list]:
        label, detail, uses = wrap_release(t, names, kind)
        dbg = src.engine_uses(t, debug=True)
        if dbg and kind != "entry":
            detail += (f" Debug-only code names the original too ({len(dbg)} use(s), first {dbg[0]['file']}:{dbg[0]['line']}"
                       " in an assert / `if (DEBUG)` / BUILD_DEBUG block): a release thinker.dll compiles that out, a debug build does not.")
        return label, detail, uses

    def wrap_release(t: int, names: list[str], kind: str) -> tuple[str, str, list]:
        uses = src.engine_uses(t)
        if kind == "entry":
            note = ""
            if uses:
                note = (f" Thinker's own code still names the engine address ({len(uses)} use(s), first "
                        f"{uses[0]['file']}:{uses[0]['line']}): those calls land on the replacement too.")
            return ("full replacement", "the entry is overwritten with `jmp <Thinker>` and write_jump keeps no trampoline, "
                    "so nothing can enter the engine body at its start." + note, uses)
        thinker_fns, unknown = [], []
        for n in names:
            k, _v = src.resolve(n)
            if k == "thinker":
                thinker_fns.append(n)
            elif k == "unknown":
                unknown.append(n)
        for n in thinker_fns:
            u = src.body_calls(n, t)
            if u:
                return ("wraps original", f"`{n}` calls the engine original through `{u['via']}` ({u['file']}:{u['line']}).", uses)
        if unknown:
            return "unknown", "replacement not found as a function in the source: " + ", ".join(f"`{n}`" for n in unknown), uses
        own = {(d["file"], ln) for n in thinker_fns for d in src.funcs[n] for ln in range(d["line"], d["end_line"] + 1)}
        elsewhere = [u for u in uses if (u["file"], u["line"]) not in own]
        if uses:
            where = "; ".join(f"{u['file']}:{u['line']}" + (f" in `{u['in']}`" if u["in"] else "") for u in (elsewhere or uses)[:4])
            return ("unknown", "the replacement's own body does not call the engine original, but Thinker's code names it "
                    f"elsewhere ({len(elsewhere or uses)} use(s): {where}), so the body may still run on those paths.", uses)
        if kind == "orphan":
            return "full replacement", "nothing in Thinker's source names this engine function, and every reference the exe holds is dead.", uses
        return "full replacement", "nothing in Thinker's source names the engine original (its `extern` is gone or it has none).", uses

    def gates_of(recs) -> tuple[str, list]:
        if any(r["gate"] == "always" for r in recs):
            return "always", []
        return "option", sorted({g for r in recs for g in r["gates"]})

    def ours_at_entry(t: int) -> tuple[list, list]:
        """Our own references to the function's first byte: (new code that calls / jumps to / pushes it, DLL literals)."""
        i, j = bisect.bisect_left(lv["ref_targets"], t), bisect.bisect_left(lv["dll_vas"], t)
        return (lv["code_refs"][i:bisect.bisect_right(lv["ref_targets"], t)], lv["dll"][j:bisect.bisect_right(lv["dll_vas"], t)])

    def settle(t: int, rec: dict, body: str, assumes: list | tuple = ()) -> None:
        """`body`: 'dead' | 'dead-if' (dead unless our DLL CALLS an entry it names: `assumes`) | 'lv-call' (our own new
        code calls the entry) | 'wrapped' (Thinker's replacement calls through) | 'unknown'."""
        rec["addr"], rec["name"], rec["body"], rec["assumes"] = t, starts.name(t), body, list(assumes)
        rec["pracx"] = [{"offset": o, "section": sec} for o, sec in pracx_at.get(t, ())]
        rec["body_dead"] = body == "dead"
        # an option-gated replacement holds only under its options: every taken reference's condition (and)
        rec.setdefault("when", " && ".join(_paren(g) for g in rec["gates"]) if rec["gate"] == "option" else "")
        rec["extent"] = extent(t)
        funcs[t] = rec
        if body in ("dead", "dead-if"):
            e = rec["extent"]
            i = bisect.bisect_left(dead_starts, e["start"])
            dead.insert(i, (e["start"], e["end"], t))
            dead_starts.insert(i, e["start"])
            # what this body alone may keep alive: its callees, and every function it reaches without a call -- a
            # tail jump (`jmp drone_riot` at the end of base_drones), a conditional branch out, an address it pushes
            # or stores (a callback).  The latter three count only where they name a known function start.
            orphan_cands.update(c for _s, c in e["calls"] if code.in_text(c))
            orphan_cands.update(c for _s, c in e["tails"] + e["exits"] + e["imms"] if c in starts.source)

    for a, recs in sorted(entry_jumps.items()):
        gate, gates = gates_of(recs)
        names = sorted({r["to"] for r in recs})
        wrap, detail, uses = wrap_of(a, names, "entry")
        # several write_jumps at one entry are alternatives: any one of them replaces the function (or)
        alts = sorted({" && ".join(_paren(g) for g in r["gates"]) for r in recs})
        when = "" if gate == "always" else (alts[0] if len(alts) == 1 else " || ".join(f"({x})" for x in alts))
        settle(a, {"kind": "entry_jump", "how": f"write_jump at the entry (patch.cpp:{recs[0]['write']['line']})",
                   "replacement": names, "wrap": wrap, "wrap_detail": detail, "thinker_uses": uses,
                   "gate": gate, "gates": gates, "refs": None, "when": when}, "dead")

    still_called: dict[int, dict] = {}
    changed = True
    while changed:
        changed = False
        for t in sorted((targets | orphan_cands) - funcs.keys() - still_called.keys()):
            if has_live_branch(t):
                continue
            if t in starts.weak and owner(t) != t:
                continue                             # a refuted weak start: code of the function in front, no function
            refs = judge(t)
            if not refs or any(r["status"] in ("live", "overwritten", "restored") for r in refs):
                continue
            ext_refs = [r for r in refs if r["status"] != "self"]
            if not ext_refs:
                continue
            taken = [r for r in ext_refs if r["status"] in ("redirected", "removed")]
            names = sorted({n for r in taken for n in r.get("to", ())})
            kind = "refs_redirected" if taken else "orphan"
            wrap, detail, uses = wrap_of(t, names, kind)
            dep_gates = [{"gate": funcs[r["dead_in"]]["gate"], "gates": funcs[r["dead_in"]]["gates"]} for r in ext_refs if r["status"] == "dead"]
            all_gates = [{"gate": r["gate"], "gates": r["gates"]} for r in taken] + dep_gates
            gate = "always" if all(g["gate"] == "always" for g in all_gates) else "option"
            gates = sorted({c for g in all_gates for c in g["gates"]})
            # the body: dead only when neither Thinker's replacement nor OUR own code still enters it
            assumes = {a for r in ext_refs if r["status"] == "dead" for a in funcs[r["dead_in"]]["assumes"]}
            our_code, our_dll = ours_at_entry(t)
            if wrap != "full replacement":
                body = "wrapped" if wrap == "wraps original" else "unknown"
            elif our_code:
                body = "lv-call"
            elif t in pracx_at:
                body = "pracx"                       # PRACX's DLL holds the entry: it may call the engine original
            else:
                if our_dll:
                    assumes.add(starts.name(t))
                body = "dead-if" if assumes else "dead"
            if kind == "orphan":
                if wrap != "full replacement":
                    still_called[t] = {"addr": t, "name": starts.name(t), "thinker_uses": uses}
                    continue
                inside = sorted({starts.name(r["dead_in"]) for r in ext_refs})
                word = {"call": "call(s)", "jump": "jump(s)", "abs": "pushed / stored address(es)", "fall": "fall-through(s)"}
                kinds_ = ", ".join(f"{sum(1 for r in ext_refs if r['type'] == k)} {word[k]}"
                                   for k in ("call", "jump", "abs", "fall") if any(r["type"] == k for r in ext_refs))
                how = (f"orphaned: all {len(ext_refs)} reference(s) are inside replaced bodies ({', '.join(inside[:4])}"
                       f"{', ...' if len(inside) > 4 else ''}): {kinds_}")
            else:
                n = {k: sum(1 for r in ext_refs if r["status"] == k) for k in ("redirected", "removed", "dead")}
                slots = [r for r in taken if r["type"] == "abs"]
                bits = []
                if n["redirected"] - len(slots):
                    bits.append(f"{n['redirected'] - len(slots)} call site(s) write_call-redirected")
                if slots:
                    bits.append(f"{len(slots)} pointer slot(s) repointed (" + ", ".join(f"{r['addr']:#x}" for r in slots[:3]) + ")")
                if n["removed"]:
                    bits.append(f"{n['removed']} call(s) removed")
                if n["dead"]:
                    bits.append(f"{n['dead']} reference(s) inside replaced bodies")
                how = f"all {len(ext_refs)} reference(s) taken: " + ", ".join(bits) + f" (patch.cpp:{taken[0]['line']})"
            settle(t, {"kind": kind, "how": how, "replacement": names, "wrap": wrap, "wrap_detail": detail,
                       "thinker_uses": uses, "gate": gate, "gates": gates, "refs": refs}, body, sorted(assumes))
            changed = changed or body in ("dead", "dead-if")

    partial = []
    for t in sorted(targets - funcs.keys()):
        refs = judge(t)
        ext_refs = [r for r in refs if r["status"] != "self"]
        taken = [r for r in ext_refs if r["status"] in ("redirected", "removed")]
        left = [r for r in ext_refs if r["status"] in ("live", "overwritten", "restored")]
        names = sorted({n for r in ext_refs if r["status"] in ("redirected", "removed", "restored") for n in r.get("to", ())})
        wrap, detail, uses = wrap_of(t, names, "partial")
        partial.append({"addr": t, "name": starts.name(t), "kind": "partial", "replacement": names, "wrap": wrap,
                        "wrap_detail": detail, "thinker_uses": uses, "taken": len(taken),
                        "restored": sum(1 for r in left if r["status"] == "restored"),
                        "dead_refs": sum(1 for r in ext_refs if r["status"] == "dead"), "total": len(ext_refs),
                        "leftover": left, "refs": refs, "extent": extent(t), "body": "partial", "assumes": [],
                        "body_dead": False})

    # ---- code a write makes unreachable inside a function that still runs --------------------------------------
    # Not "the bytes between the jump and its target": the function's reachable instructions (the same descent) on
    # the bytes BEFORE the write against the bytes with it applied.  As everywhere in this module, "before" is the
    # image that carries Thinker's earlier writes (patch_setup's order): Scient's byte triples go first and re-lay
    # code that later helpers are aimed at.  Writes whose bytes overlap or abut are one unit (a write_bytes and the
    # write_call that fills its placeholder; all of Scient's bytes in one function).  An unconditional unit is
    # measured against the unconditional units before it; an option-gated one against all the unconditional ones;
    # and all units of a function are measured together once more against the clean bytes, so an effect only a
    # combination has is not lost.
    skip_stats = {"units": 0, "in_replaced_bodies": 0, "not_literal": 0, "unreached": [], "no_effect": 0,
                  "after_replaced": []}
    skipped = _skipped_ranges(flow, code, lv, owner, extent, dead_of, funcs, starts, skip_stats)

    for rec in list(funcs.values()) + partial:
        t, e = rec["addr"], rec["extent"]
        rec["inside"] = lv_inside(lv, e)
        callers = [s for s in code.calls.get(t, ())] + [s for s in code.jumps.get(t, ())]
        rec["call_sites"] = lv_at_call_sites(lv, [c for c in callers if not (e["start"] <= c < e["end"])], dead_of)
        for x in rec["call_sites"]["sites"] + rec["call_sites"]["dll"]:
            x["thinker_rewrites"] = bool(redir.get((x["call_site"], "call")) or redir.get((x["call_site"], "jump")))
        if rec["kind"] == "partial":
            # a function Thinker only partly took is one we may simply CALL: our references to its entry are not
            # code inside it (a site that patches its first bytes still is)
            rec["entry_refs"] = {"dll": [d for d in rec["inside"]["dll"] if d["where"] == "entry"],
                                 "code_refs": [c for c in rec["inside"]["code_refs"] if c["where"] == "entry"]}
            rec["inside"]["dll"] = [d for d in rec["inside"]["dll"] if d["where"] != "entry"]
            rec["inside"]["code_refs"] = [c for c in rec["inside"]["code_refs"] if c["where"] != "entry"]
        rec["lv_count"] = sum(len(v) for v in rec["inside"].values())
        rec["call_site_count"] = sum(len(v) for v in rec["call_sites"].values())
        if rec.get("refs") is not None:
            for r in rec["refs"]:
                if "dead_in" in r:
                    r["dead_in_name"] = starts.name(r["dead_in"])
    out = sorted(funcs.values(), key=lambda r: r["addr"])
    stats.update({"entry_jump": sum(r["kind"] == "entry_jump" for r in out),
                  "refs_redirected": sum(r["kind"] == "refs_redirected" for r in out),
                  "orphan": sum(r["kind"] == "orphan" for r in out),
                  "wraps_original": sum(r["wrap"] == "wraps original" for r in out),
                  "unknown_wrap": sum(r["wrap"] == "unknown" for r in out),
                  "body": {k: sum(r["body"] == k for r in out) for k in ("dead", "dead-if", "lv-call", "pracx", "wrapped", "unknown")},
                  "partial": len(partial), "engine_callers_dead_but_thinker_calls": len(still_called),
                  "restored_by_uimod": sum(p["restored"] for p in partial),
                  "with_lv_inside": sum(1 for r in out if r["lv_count"]),
                  "bounds_flagged": sum(1 for r in out if r["extent"]["flags"]),
                  "tail_items": sum(1 for r in out + partial for v in r["inside"].values() for x in v if x["where"] == "tail"),
                  "weak_starts": {k: sum(1 for a in starts.weak if starts.source[a] == k) for k in ("data pointer", "jump target")},
                  "weak_caps_used": sum(1 for r in out + partial if r["extent"]["cap"] in starts.weak),
                  "weak_starts_refuted": len(refuted), "skip": skip_stats,
                  "tails_not_padding": [{"addr": r["addr"], "name": r["name"], "from": r["extent"]["end"], "to": r["extent"]["cap"],
                                         "bytes": r["extent"]["gap_other"]}
                                        for r in sorted(out + partial, key=lambda r: r["addr"]) if r["extent"]["gap_other"]]})
    return {"thinker_src": str(thinker_src), "reduced_mode": reduced_mode, "functions": out, "partial": partial,
            "skipped": skipped,
            "still_called_by_thinker": sorted(still_called.values(), key=lambda r: r["addr"]), "stats": stats,
            "exe": getattr(base, "checked", None),         # {"file", "md5"} of a clean_exe; None: an image handed in
            "pracx": None if pracx is None else {"file": pracx["file"], "md5": pracx["md5"],
                                                 "addresses": sum(1 for v in pracx_at if code.in_text(v))},
            "ini_defaults": thinker.get("ini_defaults", {})}


def _lv_summary(dep: dict) -> str:
    """`group x3, group2 x1; file.cpp x2` for a table cell."""
    from collections import Counter
    g = Counter(s["group"] or "(no group)" for s in dep.get("sites", ()))
    f = Counter(d["file"] for d in dep.get("dll", ()))
    t = Counter(r.get("thunk") or r.get("site") for r in dep.get("code_refs", ()))
    bits = [", ".join(f"`{k}` x{v}" for k, v in sorted(g.items()))] if g else []
    if f:
        bits.append(", ".join(f"{k} x{v}" for k, v in sorted(f.items())))
    if t:
        bits.append("new-code targets: " + ", ".join(f"`{k}`" for k in sorted(t)))
    return "; ".join(bits) or "-"


_DLL_LINES = 10      # literals of one DLL file listed per function before the rest is summarised

_BODY_TEXT = {"dead": "dead", "dead-if": "dead, unless our DLL calls into it", "lv-call": "still entered by our own new code",
              "pracx": "possibly still reached through PRACX",
              "wrapped": "runs when Thinker's replacement calls through", "unknown": "unknown", "partial": "still runs for the callers Thinker left"}
_BODY_STATE = {"dead": "BYPASSED", "dead-if": "BYPASSED (unless our DLL calls the entry)",
               "lv-call": "runs only from our own call to the entry", "wrapped": "runs only when Thinker's replacement calls through",
               "pracx": "may still run: PRACX's DLL holds the entry's address",
               "unknown": "UNKNOWN whether it still runs", "partial": "still runs on the paths Thinker left"}


def _when(r: dict) -> str:
    """` when <condition>` for a replacement that an option gates (auto_save is replaced only when
    `cf->autosave_interval > 0`): without it "dead" would read as unconditional."""
    if not r.get("when") or r["body"] not in ("dead", "dead-if"):
        return ""
    names = sorted({m.group(1) for m in re.finditer(r"cf->(\w+)", r["when"])})
    defaults = ", ".join(f"{n}={_INI_DEFAULTS[n]}" for n in names if n in _INI_DEFAULTS)
    return f" when `{r['when']}`" + (f" (thinker.ini default: {defaults})" if defaults else "")


def _body_text(r: dict) -> str:
    if r["body"] == "dead-if":
        return "dead" + _when(r) + ", unless our DLL calls into it"
    return _BODY_TEXT[r["body"]] + _when(r)


def _body_state(r: dict) -> str:
    if r["body"] == "dead-if":
        return "BYPASSED" + _when(r) + " (unless our DLL calls the entry)"
    return _BODY_STATE[r["body"]] + _when(r)


def _pracx_where(r: dict) -> str:
    return ", ".join(f"{x['section']}, file offset {x['offset']:#x}" for x in r.get("pracx", ())[:3]) \
        + (f", +{len(r['pracx']) - 3} more" if len(r.get("pracx", ())) > 3 else "")


_TAIL_STATE = ("UNPLACED (after the last byte reached from this function's entry and before the next known start: "
               "it may be another function's code -- listed here so that it is not dropped, NOT known to be bypassed)")


def _bypass_details(r: dict, L: list) -> None:
    e = r["extent"]
    L.append(f"#### `{r['name']}` {r['addr']:#x} .. {e['end']:#x}\n")
    if r["kind"] == "partial":
        L.append(f"- PARTIAL: {r['taken']} of {r['total']} reference(s) taken by Thinker"
                 + (f", {r['restored']} more redirected by Thinker and PUT BACK by uimod.dll" if r["restored"] else "")
                 + (f", {r['dead_refs']} more inside replaced bodies" if r["dead_refs"] else "")
                 + f"; {len(r['leftover'])} left: "
                 + ", ".join(f"{x['addr']:#x} ({x['in']}" + ("; restored" if x["status"] == "restored" else "") + ")" for x in r["leftover"][:8])
                 + (" ..." if len(r["leftover"]) > 8 else ""))
        for x in r["leftover"]:
            if x["status"] == "restored":
                u = x["undo"]
                L.append(f"  - {x['addr']:#x}: Thinker's write_call (patch.cpp:{x['line']}) is undone by `{u['file']}:{u['line']}` kUndo -- \"{u['note']}\". "
                         "The DLL applies its undos only beside the pinned Thinker build; beside any other this call stays Thinker's and the body is bypassed from it.")
    else:
        L.append(f"- How: {r['how']}; {_gate_str(r['gate'], r['gates'])}")
    if r["replacement"]:
        L.append("- Thinker's replacement: " + ", ".join(f"`{n}`" for n in r["replacement"]))
    L.append(f"- Original: **{r['wrap']}** -- {r['wrap_detail']}")
    L.append(f"- Extent: {e['insns']} instructions reached; next known start {e['cap']:#x} `{e['cap_name']}` ({e['cap_source']}); "
             f"gap {e['gap']} byte(s)" + (f", {e['gap_other']} not padding" if e["gap_other"] else "")
             + ("; FLAGS: " + "; ".join(e["flags"]) if e["flags"] else ""))
    ins = r["inside"]
    state = _body_state(r)
    if r["body"] != "partial":
        L.append(f"- Engine body: **{_body_text(r)}**"
                 + (" -- our DLL names the entry of " + ", ".join(f"`{a}`" for a in r["assumes"])
                    + "; the pass cannot tell a hook there (dead) from a call through it (the body then still runs from our DLL)" if r["assumes"] else "")
                 + (" -- every reference the exe holds is taken or dead, but PRACX's DLL holds the entry's address ("
                    + _pracx_where(r) + ") and may call the engine original through it" if r["body"] == "pracx" else ""))
    entry_note = ("AT THE ENTRY: Thinker's jmp is written on these bytes (a hook there collides with it; a call through the "
                  "address lands in Thinker's replacement)" if r["kind"] == "entry_jump" else
                  "AT THE ENTRY: a hook there runs only when the engine original is entered; a call through the address enters "
                  "the engine original, not Thinker's replacement")
    for s in ins["sites"]:
        L.append(f"  - {entry_note if s['where'] == 'entry' and r['kind'] != 'partial' else _TAIL_STATE if s['where'] == 'tail' else state}: patches.yaml `{s['group']}` / `{s['id']}` @ {s['va']:#x}+{s['length']} ({s['where']}, +{s['offset']:#x})"
                 + (" [exclude_sites: uimod.dll writes it at run time]" if s["excluded"] else "")
                 + (f" -> thunk {', '.join('`' + t + '`' for t in s['thunks'])}" if s["thunks"] else ""))
    per_file: dict[str, int] = {}
    for d in ins["dll"]:
        per_file[d["file"]] = per_file.get(d["file"], 0) + 1
    shown: dict[str, int] = {}
    for d in ins["dll"]:
        shown[d["file"]] = shown.get(d["file"], 0) + 1
        if per_file[d["file"]] > _DLL_LINES and shown[d["file"]] > _DLL_LINES - 2 and d["where"] != "entry":
            if shown[d["file"]] == _DLL_LINES - 1:
                rest = [x for x in ins["dll"] if x["file"] == d["file"]][_DLL_LINES - 2:]
                L.append(f"  - {state}: DLL `{d['file']}` -- {len(rest)} more literal(s) inside, {rest[0]['literal']:#x} .. {rest[-1]['literal']:#x} "
                         f"(lines {min(x['line'] for x in rest)}-{max(x['line'] for x in rest)}; the --json output lists each)")
            continue
        L.append(f"  - {entry_note if d['where'] == 'entry' else _TAIL_STATE if d['where'] == 'tail' else state}: DLL `{d['file']}:{d['line']}` literal {d['literal']:#x} ({d['where']}, +{d['offset']:#x}): `{d['code']}`")
    for c in ins["code_refs"]:
        who = f"cave thunk `{c['thunk']}`" + (f" (used by {', '.join('`' + u + '`' for u in c['used_by'][:4])}{' ...' if len(c['used_by']) > 4 else ''})" if c.get("used_by") else "") \
            if c["owner"] == "thunk" else f"site `{c['site']}` new bytes"
        if c["where"] == "entry":
            what = ("reaches Thinker's replacement" if r["kind"] == "entry_jump" else
                    "reaches the ENGINE ORIGINAL, not Thinker's replacement: this path keeps the body alive")
            L.append(f"  - {who}: {c['kind']} to the entry {c['target']:#x} from {c['at']:#x} -- {what}")
        else:
            L.append(f"  - {who}: {c['kind']} into the body at {c['target']:#x} (+{c['offset']:#x}) from {c['at']:#x}"
                     + (" -- " + _TAIL_STATE if c["where"] == "tail" else
                        " -- an address inside a body that no longer runs" if r["body"] in ("dead", "dead-if") else ""))
    cs = r["call_sites"]
    for s in cs["sites"]:
        L.append(f"  - call-site, still runs: patches.yaml `{s['group']}` / `{s['id']}` @ {s['va']:#x}+{s['length']} on the call at {s['call_site']:#x}"
                 + (" (Thinker's write_call rewrites this call too: see the overlap list)" if s["thinker_rewrites"] else ""))
    for d in cs["dll"]:
        off = f", +{d['offset']}" if d["offset"] else ""
        L.append(f"  - call-site, still runs: DLL `{d['file']}:{d['line']}` literal {d['literal']:#x} (call at {d['call_site']:#x}{off})"
                 + (" (Thinker's write_call rewrites this call too)" if d["thinker_rewrites"] else "") + f": `{d['code']}`")
    L.append("")


def _unit_label(r: dict) -> str:
    ws = r["writes"]
    if r["kind"] == "scient":
        return f"Scient's patch: {len(ws)} byte(s) at {ws[0]['addr']:#x} .. {ws[-1]['addr']:#x} (patchdata.h, applied at patch.cpp:{ws[0]['line']})"
    if r["kind"] == "combined":
        return f"{len(ws)} writes together ({ws[0]['addr']:#x} .. {max(w['addr'] for w in ws):#x})"
    return " + ".join(f"{w['kind']} @ {w['addr']:#x}+{w['length']} (patch.cpp:{w['line']})" for w in ws) \
        + (f" // {ws[0]['comment']}" if ws[0]["comment"] else "")


def _ranges_str(r: dict, limit: int = 4) -> str:
    rs = r["ranges"]
    return ", ".join(f"{lo:#x}..{hi:#x}" for lo, hi in rs[:limit]) + (f", ... ({len(rs)} ranges)" if len(rs) > limit else "") \
        + f" ({r['bytes']} byte(s))"


_SKIP_FN = {"runs": "", "wrapped": " (runs when Thinker's replacement calls through)", "unknown": " (unknown whether it still runs)",
            "lv-call": " (runs only from our own call to the entry)",
            "pracx": " (may still run: PRACX's DLL holds its entry)"}


def _render_skipped(b: dict, L: list) -> None:
    sk, rows = b["stats"].get("skip"), b.get("skipped")
    if sk is None or rows is None:
        return
    L.append(f"### Code a Thinker write makes unreachable inside functions that still run ({len(rows)})\n")
    L.append("Thinker changes a branch inside a function it does NOT replace (`short_jump`, `long_jump`, `write_bytes`, a direct "
             "write, Scient's byte patch), and a stretch of that function can no longer be reached. A patch of ours in that "
             "stretch is still on disk, passes every guard, and does nothing. Measured, not taken as \"the bytes between the jump "
             "and its target\": the function's reachable instructions on the bytes before the write (Thinker's earlier writes "
             "applied, in its own order) against the bytes with it applied.\n")
    rep_k = ", ".join(f"{k} {v}" for k, v in sorted(sk.get("in_replaced_by_kind", {}).items()))
    L.append(f"- Measured: {sk['units']} unit(s) of writes in functions that still run (writes that overlap are one unit; Scient's "
             f"bytes are one unit per function). **{sk['flow_changing']}** make code unreachable ("
             + (", ".join(f"{k} {v}" for k, v in sk["by_kind"].items()) or "none") + f"); {sk['no_effect']} change no reachability; "
             f"{sk['not_literal']} could not be applied (bytes not literal in the source); {len(sk['unreached'])} sit where no path "
             f"from the function's entry reaches. {sk['combined']} further stretch(es) are unreachable only with several writes together.")
    L.append(f"- Not measured: {sk['in_replaced_bodies']} write(s) inside bodies Thinker replaces anyway (listed above; "
             + (rep_k or "none") + ").")
    for u in sk.get("after_replaced", ()):
        ws = u["writes"]
        L.append("  - not counted there, nor for any function: "
                 + ", ".join(f"{k} x{v}" for k, v in _tally(w["kind"] for w in ws).items())
                 + f" at {min(w['addr'] for w in ws):#x} .. {max(w['addr'] for w in ws):#x}, after the last byte a path from the "
                 f"entry of `{u['name']}` reaches ({u['end']:#x}) and before the next known start ({u['cap']:#x}) -- Thinker "
                 "replaces that function, but nothing shows these bytes are its code (they may belong to a function nothing "
                 "references)")
    for u in sk["unreached"]:
        ws = u["writes"]
        L.append(f"  - not on a reached path: {ws[0]['kind']} x{len(ws)} at {min(w['addr'] for w in ws):#x} .. {max(w['addr'] for w in ws):#x}"
                 + (f" in `{u['name']}`" if u["name"] else "") + f" -- {u['why']}")
    L.append(f"- {sk['with_lv_inside']} of the stretches hold our code.")
    cc = sk.get("census_counts")
    if cc:
        word = lambda d: ", ".join(f"{k} {v}" for k, v in d.items()) or "none"       # noqa: E731
        L.append(f"- Census: {cc['writes']} Thinker write(s) outside the call redirects leave a call, a jump or a ret at their "
                 f"address ({word(cc['by_kind'])}); {cc['jumps']} of them a jump or a ret. Of all {cc['writes']}: "
                 f"{word(cc['by_result'])}. Of the {cc['jumps']}: {word(cc['jumps_by_result'])}. "
                 "(`replaced body` = the write is inside a function Thinker replaces anyway; `after a replaced body` = it "
                 "follows such a function's last reached byte, see above; `no change` = every byte "
                 "reached before is reached after; the JSON holds each row, stats.skip.census.)")
    L.append("")
    if rows:
        L.append("| Thinker write | function | gating | no longer reached | ours inside |\n|---|---|---|---|---|")
        for r in rows:
            L.append(f"| {_unit_label(r)} | `{r['name']}` {r['function']:#x}{_SKIP_FN.get(r['function_body'], '')} | {_gate_str(r['gate'], r['gates'])} "
                     f"| {_ranges_str(r)} | {_lv_summary(r['inside'])} |")
        L.append("")
    for r in rows:
        if not r["lv_count"]:
            continue
        L.append(f"#### `{r['name']}` {r['function']:#x}: {_ranges_str(r, 8)}\n")
        L.append(f"- Write: {_unit_label(r)}; {_gate_str(r['gate'], r['gates'])}")
        state = "SKIPPED" + ("" if r["gate"] == "always" else " when " + " && ".join(f"`{g}`" for g in r["gates"]))
        for x in r["inside"]["sites"]:
            L.append(f"  - {state}: patches.yaml `{x['group'] or '(no group)'}` / `{x['id']}` @ {x['va']:#x}+{x['length']}"
                     + (" [exclude_sites: uimod.dll writes it at run time]" if x.get("excluded") else "")
                     + (f" -> thunk {', '.join('`' + t + '`' for t in x['thunks'])}" if x.get("thunks") else ""))
        for d in r["inside"]["dll"]:
            L.append(f"  - {state}: DLL `{d['file']}:{d['line']}` literal {d['literal']:#x}: `{d['code']}`")
        for c in r["inside"]["code_refs"]:
            who = f"cave thunk `{c['thunk']}`" if c["owner"] == "thunk" else f"site `{c['site']}` new bytes"
            L.append(f"  - {who}: {c['kind']} to {c['target']:#x} from {c['at']:#x} -- our own new code names an address in the stretch "
                     "(if that code runs, the stretch is entered from it)")
        L.append("")


def render_bypass(b: dict) -> str:
    global _INI_DEFAULTS
    _INI_DEFAULTS = b.get("ini_defaults", {})
    st = b["stats"]
    kinds = {"entry_jump": "write_jump at entry", "refs_redirected": "all references taken", "orphan": "orphaned"}
    L = ["## Bypass pass: whole engine functions Thinker replaces\n"]
    L.append(f"- Thinker source: `{b['thinker_src']}`; mode: {'PRACX (cf->reduced_mode = 1)' if b['reduced_mode'] else 'Thinker alone'}")
    L.append(f"- Replaced: **{len(b['functions'])}** engine functions -- {st['entry_jump']} by write_jump at the entry, "
             f"{st['refs_redirected']} by taking every reference (write_call / remove_call / pointer repoint), "
             f"{st['orphan']} orphaned (every reference -- a call, a tail jump, a pushed or stored address -- sits inside a "
             f"replaced body). {st['with_lv_inside']} of them hold our code.")
    L.append(f"- Of those, Thinker's replacement **wraps the original** in {st['wraps_original']} and the answer is **unknown** in {st['unknown_wrap']}. "
             f"Engine bodies: {st['body']['dead']} dead, {st['body']['dead-if']} dead unless our DLL calls an entry it names, "
             f"{st['body']['lv-call']} still entered by our own new code, "
             + (f"{st['body']['pracx']} possibly still reached through PRACX, " if b.get("pracx") else "")
             + f"{st['body']['wrapped']} run through Thinker's wrapper, {st['body']['unknown']} unknown.")
    ex = b.get("exe")
    L.append(f"- Engine exe: `{ex['file']}`, MD5 {ex['md5']} ({CLEAN_EXE_MD5[ex['md5']]})." if ex else
             "- Engine exe: an image handed to the pass, its bytes not checked against the clean exe's MD5 here.")
    px = b.get("pracx")
    if px is None:
        L.append("- PRACX's DLL was not read (the caller handed the pass none): a function listed "
                 "as dead here may still be called from PRACX through an address its DLL holds.")
    else:
        named = [r for r in b["functions"] if r.get("pracx")]
        L.append(f"- PRACX's DLL (`{px['file']}`, MD5 {px['md5']}"
                 + (", the clean DLL" if px["md5"] in CLEAN_PRACX_MD5 else ", NOT a file this tool's loader accepts")
                 + f") holds {px['addresses']} engine code address(es) as a dword "
                 f"somewhere in its bytes. The entry of {len(named)} function(s) listed here is among them"
                 + (":" if named else "."))
        for r in named:
            L.append(f"  - `{r['name']}` {r['addr']:#x} ({_pracx_where(r)}): "
                     + {"pracx": "every reference the exe holds is taken or dead, but PRACX may call the engine original "
                                 "-> **possibly still reached through PRACX**, not counted dead",
                        "wrapped": "its body already runs when Thinker's replacement calls through",
                        "lv-call": "its body is already entered by our own new code",
                        "unknown": "already unknown whether its body still runs"}.get(
                            r["body"], "the entry is Thinker's jmp, so a call from PRACX lands in Thinker's replacement; "
                            "the engine body stays dead" if r["kind"] == "entry_jump" else r["body"]))
    L.append("- Thinker's side is its RELEASE build: code inside `assert(...)`, `if (DEBUG)` and `#ifdef BUILD_DEBUG` is not counted "
             "(main.h defines NDEBUG and DEBUG 0 without BUILD_DEBUG); a debug thinker.dll calls many originals from its asserts.")
    L.append(f"- Partially redirected: {st['partial']} functions (some references taken, callers left over"
             + (f"; {st['restored_by_uimod']} call site(s) among them are Thinker redirects that uimod.dll puts back, thinkercompat.cpp kUndo" if st.get("restored_by_uimod") else "") + "). "
             f"{st['engine_callers_dead_but_thinker_calls']} more have no live engine caller but are still called by Thinker's own code (not bypassed, not listed).")
    wk = st.get("weak_starts", {})
    L.append("- Bounds: no Ghidra export or function table exists in this repo, so every extent is capstone recursive descent from the "
             "entry, capped at the next known function start (Thinker's engine names, terranx.h, the exe's own call targets; and, "
             f"where the function in front stops short of it, a 16-aligned entry that a dword in .rdata / .data holds ({wk.get('data pointer', 0)}) "
             f"or that another function jumps to ({wk.get('jump target', 0)}): {st.get('weak_caps_used', 0)} extent(s) here end at one, "
             f"{st.get('weak_starts_refuted', 0)} such address(es) were refuted). {st['bounds_flagged']} extent(s) carry a flag; "
             f"{st.get('tail_items', 0)} item(s) of ours sit after a function's last reached byte (listed as UNPLACED).")
    tails = st.get("tails_not_padding") or []
    if tails:
        L.append(f"  - {len(tails)} listed function(s) are followed by bytes that are not padding and that no path from their entry "
                 "reaches (an exception funclet, a byte table, or a function nothing references -- not attributed to either side): "
                 + ", ".join(f"`{t['name']}` {t['from']:#x}..{t['to']:#x} ({t['bytes']})" for t in tails))
    sk = st.get("skip")
    if sk is not None:
        L.append(f"- Skipped inside functions that still run: **{sk['flow_changing']}** Thinker write(s) make part of such a function "
                 f"unreachable; {sk['with_lv_inside']} of those stretches hold our code (the section after the replaced functions).")
    L.append("- `BYPASSED` = the code is inside a body that no longer runs under this Thinker. `call-site, still runs` = our code is in a "
             "CALLER, on the call to the replaced function. This pass decides nothing: each entry is a user decision.\n")

    hot = [r for r in b["functions"] if r["lv_count"]]
    L.append(f"### Replaced functions that hold our code ({len(hot)})\n")
    if hot:
        L.append("| engine function | how replaced | original | engine body | gating | extent | ours inside | ours at call sites |\n|---|---|---|---|---|---|---|---|")
        for r in hot:
            e = r["extent"]
            L.append(f"| `{r['name']}` {r['addr']:#x} | {kinds[r['kind']]}" + (f" -> `{'`, `'.join(r['replacement'])}`" if r["replacement"] else "")
                     + f" | {r['wrap']} | {_body_text(r)} | {'unconditional' if r['gate'] == 'always' else 'option-gated'} | {e['start']:#x}..{e['end']:#x}"
                     + (" (flagged)" if e["flags"] else "") + f" | {_lv_summary(r['inside'])} | {_lv_summary(r['call_sites'])} |")
        L.append("")
        for r in hot:
            _bypass_details(r, L)
    else:
        L.append("(none)\n")

    edge = [r for r in b["functions"] if not r["lv_count"] and r["call_site_count"]]
    L.append(f"### Replaced functions with our code only at their call sites ({len(edge)})\n")
    for r in edge:
        _bypass_details(r, L)
    if not edge:
        L.append("(none)\n")

    hot_p = [r for r in b["partial"] if r["lv_count"]]
    L.append(f"### Partially redirected functions that hold our code ({len(hot_p)})\n")
    L.append("Our code inside still runs when a leftover caller enters the function; it is skipped on the redirected paths unless Thinker's replacement wraps the original.\n")
    for r in hot_p:
        _bypass_details(r, L)
    if not hot_p:
        L.append("(none)\n")

    rest = [r for r in b["functions"] if not r["lv_count"] and not r["call_site_count"]]
    L.append(f"### Replaced functions with none of our code ({len(rest)})\n")
    if rest:
        L.append("| engine function | how replaced | original | engine body | gating | extent |\n|---|---|---|---|---|---|")
        for r in rest:
            e = r["extent"]
            L.append(f"| `{r['name']}` {r['addr']:#x} | {kinds[r['kind']]}" + (f" -> `{'`, `'.join(r['replacement'])}`" if r["replacement"] else "")
                     + f" | {r['wrap']} | {_body_text(r)} | {'unconditional' if r['gate'] == 'always' else 'option-gated: ' + ' ; '.join(r['gates'])} | {e['start']:#x}..{e['end']:#x}"
                     + (" (flagged: " + "; ".join(e["flags"]) + ")" if e["flags"] else "") + " |")
        L.append("")

    rest_p = [r for r in b["partial"] if not r["lv_count"]]
    L.append(f"### Partially redirected functions with none of our code inside ({len(rest_p)})\n")
    if rest_p:
        L.append("| engine function | taken / references | Thinker's target | original | leftover callers |\n|---|---|---|---|---|")
        for r in rest_p:
            left = ", ".join(f"{x['addr']:#x}" for x in r["leftover"][:6]) + (f" ... (+{len(r['leftover']) - 6})" if len(r["leftover"]) > 6 else "")
            L.append(f"| `{r['name']}` {r['addr']:#x} | {r['taken']}{' (+' + str(r['restored']) + ' restored by uimod.dll)' if r['restored'] else ''} / {r['total']} | {', '.join('`' + n + '`' for n in r['replacement']) or '(removed)'} | {r['wrap']} | {left} |")
        L.append("")

    _render_skipped(b, L)

    L.append("### What this pass cannot see\n")
    L.append("- Calls it has no bytes for: an indirect call through a register or a computed pointer, and anything prax.dll, "
             "thinker.dll's compiled code or uimod.dll does at run time. Thinker's side is read from its SOURCE (pointer names and "
             "address literals), ours from patches.yaml and the address LITERALS in src/uimod/src (comments and strings are not "
             "read: an address in a log message is not a site).")
    L.append("- PRACX's DLL is read for one thing: dwords equal to the entry of a function listed here, wherever they sit in the "
             "file (no disassembly). A call it makes to an address it computes, or into the middle of a function, is not seen; "
             "a dword that only happens to equal an entry keeps that function listed as possibly reached.")
    L.append("- Thinker writes patch.cpp does not spell with a literal address (`for (int p : locations) *(uint32_t*)p = ...`) and "
             "anything Thinker writes outside patch_setup are not parsed, by any pass of this report.")
    L.append("- `wraps original` is detected only when the replacement's OWN body calls the engine pointer. A call made by a helper the "
             "replacement calls is reported as `unknown` with the places Thinker names the original.")
    L.append("- An orphan is only as sure as the reference scan. The scan holds every rel32 call and jump, every dword in the file equal "
             "to the entry (a vtable slot, a callback table, a `push offset`), a rel8 branch from a neighbouring function and a "
             "fall-through from the function in front; ONE of them outside a replaced body keeps the function out of the list. "
             "A dword in .rdata / .data therefore keeps a function alive even when only replaced code reads that table (a miss, "
             "never a false entry). A function entered solely through an address computed at run time would be listed as orphaned "
             "when it is not. Two functions that reference only each other are never listed.")
    L.append("- From a replaced body the pass follows calls, tail jumps, conditional branches out and addresses the body pushes or "
             "stores -- the last three only to a KNOWN function start. A callback that is not named, never called directly, held by "
             "no data dword and not a 16-aligned entry another function jumps to is not followed.")
    L.append("- A jump INTO the middle of a replaced body from another function keeps that stretch alive; only our own new code is checked for that.")
    L.append("- Function bounds are a descent, not Ghidra's. A function that nothing calls directly is a known start only through a "
             "data dword or a jump from another function (and only at a 16-aligned address where the code before it stops); one "
             "that has neither (0x500380 after `drop_range`) stays in the gap of the function in front. Nothing in a gap is "
             "attributed silently: an item of ours there is listed under that function as UNPLACED (`tail`), and code reachable "
             "only through an exception table or an unresolved switch is reported the same way or flagged.")
    L.append("- Skipped stretches are measured for writes patch.cpp spells with a literal address and literal bytes (the unit-array "
             "operand table is left out: it rewrites data addresses, never a branch). A `call` Thinker installs is taken to return and "
             "a mid-function `jmp` into Thinker's code never to come back; what Thinker's function does after that is not modelled. "
             "Reachable means: from the function's entry, and from every place another function calls or jumps into it, along "
             "direct branches and resolved switch tables. Code entered only through an exception table or a computed jump is "
             "reached neither before nor after, so a write there is counted under `not on a reached path` and nothing is "
             "listed for it. The bytes a write itself replaces are not part of its stretch (ours on those bytes is an overlap, "
             "in the list at the top). The measurement is on the clean engine bytes plus Thinker's writes: where OUR patch "
             "changes a branch of the same function, reachability is not recomputed with our bytes (our new code's own "
             "targets inside a skipped stretch are listed). A stretch is listed for an option-gated write whatever the "
             "option's default. An option-gated write is measured alone against the unconditional ones, and all writes "
             "of a function once more together (every option on); a stretch that only some other combination of options "
             "skips is not listed.")
    L.append("- Option gating is Thinker's `if (cf->...)` nesting in patch_setup; an option that changes behaviour INSIDE Thinker's replacement is not modelled.\n")
    return "\n".join(L)


# ----------------------------------------------------------------------------------------------
# Report
# ----------------------------------------------------------------------------------------------

_INI_DEFAULTS: dict = {}


def _gate_str(gate, gates) -> str:
    if gate == "always":
        return "unconditional"
    names = sorted({m.group(1) for g in gates for m in re.finditer(r"cf->(\w+)", g)})
    defaults = ", ".join(f"{n}={_INI_DEFAULTS[n]}" for n in names if n in _INI_DEFAULTS)
    return "option-gated: " + " ; ".join(gates) + (f" (thinker.ini default: {defaults})" if defaults else "")


def render(m: dict, summary: dict, base: Image, patched: Image | None, dll_hits: list | None, thinker_src: Path) -> str:
    global _INI_DEFAULTS
    _INI_DEFAULTS = m.get("ini_defaults", {})
    L = []
    L.append("# Thinker overlap report (static, measured)\n")
    L.append(f"- Thinker source: `{thinker_src}`  |  clean base: `{base.path}`  |  patched: `{patched.path if patched else '(none)'}`")
    L.append(f"- Mode: {'PRACX (cf->reduced_mode = 1)' if m['reduced_mode'] else 'Thinker alone (reduced_mode = 0; NOT a shipping target)'}")
    L.append("- Thinker write surface parsed: " + ", ".join(f"{k} {v}" for k, v in m["counts"].items()))
    L.append("- Classes: **FATAL** = our bytes fail Thinker's guard -> exit_fail at launch; **CLOBBER** = Thinker's write replaces our bytes in memory;"
             " **READ-GATE** = Thinker reads our bytes to decide a feature; **BENIGN** = identical bytes; **PRE-EXISTING** = Thinker's guard fails on the clean base already.")
    if m.get("forced"):
        L.append("- Options Thinker forces in this mode: " + ", ".join(f"{k}={int(v)}" for k, v in sorted(m["forced"].items())))
    L.append("- This report decides nothing. Every FATAL / CLOBBER / READ-GATE is a user decision (feedback-thinker-conflicts-user-decides).\n")

    L.append("## Groups touched\n")
    if not summary:
        L.append("(none)\n")
    else:
        L.append("| group | sites hit / total | classes | gating |\n|---|---|---|---|")
        for g, d in summary.items():
            cls = ", ".join(f"{k} {v}" for k, v in sorted(d["classes"].items()))
            gates = "; ".join(d["gates"]) if d["gates"] else "unconditional"
            L.append(f"| `{g}` | {len(d['sites_hit'])} / {d['sites_total']} | {cls} | {gates} |")
        L.append("")

    L.append("## Every overlap\n")
    for h in sorted(m["hits"], key=lambda h: (h["site"]["group"], h["site"]["va"], h["write"]["addr"])):
        w, s = h["write"], h["site"]
        L.append(f"- **{h['class']}** `{s['group']}` / `{s['id']}` ({s['function']}) @ {s['va']:#x}+{s['length']}  <->  "
                 f"Thinker {w['kind']} @ {w['addr']:#x}+{w['length']}" + (f" -> {w['target']}" if w['target'] else "")
                 + (f" (patch.cpp:{w['line']})" if w['line'] else "") + (f" // {w['comment']}" if w['comment'] else ""))
        L.append(f"  - {_gate_str(h['gate'], h['gates'])}; guard on base: {h['check_base'][0]} ({h['check_base'][1]}); on patched: {h['check_patched'][0]} ({h['check_patched'][1]})")
    if not m["hits"]:
        L.append("(none)")
    L.append("")

    L.append("## Caves\n")
    L.append("(no Thinker write inside our caves)\n" if not m["cave_hits"] else "\n".join(f"- `{c['cave']}` <- {c['write']}" for c in m["cave_hits"]) + "\n")

    L.append("## Thinker guards that fail on the clean base (not caused by us: Thinker's own option combinations / PRACX)\n")
    if not m["base_fails"]:
        L.append("(none)\n")
    else:
        for b in m["base_fails"]:
            w = b["write"]
            L.append(f"- {w['kind']} @ {w['addr']:#x}+{w['length']} ({_gate_str(b['gate'], b['gates'])}): {b['detail']}" + (f" // {w['comment']}" if w['comment'] else ""))
        L.append("")

    L.append("## Writes that do not apply in this mode but overlap our sites\n")
    if not m["skipped_mode"]:
        L.append("(none)\n")
    else:
        for s in m["skipped_mode"]:
            w = s["write"]
            L.append(f"- {w['kind']} @ {w['addr']:#x}+{w['length']} skipped by `{s['why']}`; sites: {', '.join(s['sites'])}")
        L.append("")

    if dll_hits is not None:
        L.append("## uimod.dll runtime sites (heuristic: address literals in src/uimod/src within 16 bytes of a Thinker write)\n")
        if not dll_hits:
            L.append("(none)\n")
        else:
            for d in dll_hits:
                w = d["write"]
                L.append(f"- `{d['file']}:{d['line']}` literal {d['literal']:#x}  <->  Thinker {w['kind']} @ {w['addr']:#x}+{w['length']}"
                         + (f" -> {w['target']}" if w['target'] else "") + f" ({_gate_str(*d['gate'])})" + (f" // {w['comment']}" if w['comment'] else ""))
                L.append(f"  - `{d['code']}`")
            L.append("")
    return "\n".join(L)


def run(thinker_src: Path = THINKER_SRC, yaml_path: Path = PATCHES, base_path: Path | None = None,
        patched_path: Path | None = None, reduced_mode: bool = True, dll: bool = False, with_bypass: bool = False,
        pracx_dll: Path | None = None) -> dict:
    import config
    # with the bypass pass, the base must BE the clean exe and PRACX's DLL the clean one (GameFileError otherwise):
    # the pass's dead / live verdicts are read off their bytes
    base = clean_exe(base_path) if with_bypass else Image(base_path or config.terranx_bak())
    patched = Image(patched_path) if patched_path else (Image(config.terranx()) if config.terranx(required=False).exists() else None)
    thinker = load_thinker(Path(thinker_src))
    sites, caves, group_sizes = load_sites(yaml_path)
    m = measure(thinker, sites, caves, base, patched, reduced_mode)
    summary = summarize(m, group_sizes)
    dll_hits = dll_proximity(thinker, base, reduced_mode=reduced_mode) if dll else None
    byp = bypass(thinker, Path(thinker_src), base, reduced_mode=reduced_mode, yaml_path=yaml_path,
                 pracx=load_pracx(pracx_dll)) if with_bypass else None
    report = render(m, summary, base, patched, dll_hits, Path(thinker_src))
    if byp is not None:
        report += "\n" + render_bypass(byp)
    return {"measure": m, "summary": summary, "dll": dll_hits, "bypass": byp, "base": base, "patched": patched,
            "thinker": thinker, "report": report}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--thinker-src", type=Path, default=THINKER_SRC)
    p.add_argument("--yaml", type=Path, default=PATCHES)
    p.add_argument("--base", type=Path, help="clean PRACX exe (default: config.terranx_bak()); with --bypass its "
                                              "MD5 must be a clean base's")
    p.add_argument("--patched", type=Path, help="our baked exe (default: config.terranx())")
    p.add_argument("--all-modes", action="store_true", help="also report Thinker-alone gating (not a target)")
    p.add_argument("--dll", action="store_true", help="add the heuristic uimod.dll runtime-site pass")
    p.add_argument("--bypass", action="store_true",
                   help="add the bypass pass: engine functions Thinker replaces whole, and our code inside them")
    p.add_argument("--pracx-dll", type=Path, help="the clean PRACX DLL the bypass pass reads engine addresses from "
                                                   "(default: prax.dll.bak, else prax.dll, beside the game exe); "
                                                   "its MD5 must be the clean DLL's")
    p.add_argument("--report", type=Path, help="write the markdown report here")
    p.add_argument("--json", type=Path, help="write the structured result here")
    p.add_argument("--quiet", action="store_true")
    a = p.parse_args(argv)
    try:
        r = run(a.thinker_src, a.yaml, a.base, a.patched, True, a.dll, a.bypass, a.pracx_dll)
    except GameFileError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    text = r["report"]
    if a.all_modes:
        r2 = run(a.thinker_src, a.yaml, a.base, a.patched, False, False)
        text += "\n\n---\n\n" + r2["report"]
    if a.report:
        a.report.write_text(text, encoding="utf-8")
    if a.json:
        a.json.write_text(json.dumps({"measure": r["measure"], "summary": r["summary"], "dll": r["dll"],
                                      "bypass": r["bypass"]}, indent=1), encoding="utf-8")
    if not a.quiet:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
