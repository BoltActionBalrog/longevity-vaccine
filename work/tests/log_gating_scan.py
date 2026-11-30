r"""Every call in src\uimod\src that writes a uimod.log line with [UIMod] DebugLog off (test_log_gating.py).

A "writer" is UimodLog, NetSyncLog, a line queued or handed on for another place to write (prewarm.cpp's Say,
vidsafety.h's Say), or a short module helper that forwards a line to a writer with no DebugLog gate at its top (found
per file, to a fixpoint). A writer call is GATED -- and not reported -- when

  * its function opens with `if (!UimodDebugLogOn() [|| ...]) return;` (or netsync's NetSyncOn), or
  * it sits in a block, or after an `if`, whose condition asks the gate positively and has no `||` (an `||` lets the
    other side write with DebugLog off: such a block is scanned as ungated).

A conditional call `(c ? Log : Dbg)(...)` that names a writer is reported too (one of its two sides writes).

Every other call is reported as (writer, the first ~60 characters of its first string literal, line); a call with no
literal is named by its argument text in <...>. Comments are blanked first; string literals are kept.
"""
from __future__ import annotations

import re
from pathlib import Path

BASE = {"UimodLog", "NetSyncLog"}
EXTRA = {"prewarm.cpp": {"Say"},      # prewarm's ring: the game thread writes what Say queued (portrait.cpp)
         "vidsafety.h": {"Say"}}      # the display records: Effects::Log, vidmode.cpp's WinFx -> its Logf
GATE_CALL = re.compile(r"UimodDebugLogOn\(\)|NetSyncOn\(\)")
POSITIVE_GATE = re.compile(r"(?<![!\w])\s*(UimodDebugLogOn|NetSyncOn)\(\)")
# a function's opening gate: `if (!Gate() [|| more]) return;`; before it only a plain declaration (no call) and
# Thinker's "is it loaded" test
GATED_HEAD = re.compile(r"([\w\s,\*]+;\s*)?(if\s*\(\s*!\s*ThinkerLoaded\(\)\s*\)\s*return;\s*)?"
                        r"if\s*\(\s*!\s*(UimodDebugLogOn|NetSyncOn)\(\)\s*(\|\|[^;{}]*)?\)\s*return\b")
# a helper whose whole body is one positively gated statement (init.cpp's UimodDbg)
GATED_BODY = re.compile(r"if\s*\(\s*(UimodDebugLogOn|NetSyncOn)\(\)\s*\)\s*[^;{}]*;\s*$")
COND_CALL = re.compile(r"\(\s*[^()?;]+\?\s*(\w+)\s*:\s*(\w+)\s*\)\s*\(")
HELPER_SIG = re.compile(r"const\s+char\s*\*|std::string|\.\.\.")
DECL = re.compile(r"^\s*((extern|static|inline)\s+)*(void|bool|int)\s*$")
SIG = re.compile(r"^[^\s#}][^;{}\n]*?\b(\w+)\s*\(([^;{}]|\n)*?\)\s*(const\s*)?(override\s*)?\{", re.M)
NOT_FUNCS = {"if", "for", "while", "switch", "catch", "return", "sizeof"}


def _skip_string(code: str, i: int) -> int:
    q, j = code[i], i + 1
    while j < len(code) and code[j] != q:
        j += 2 if code[j] == "\\" else 1
    return j


def strip_comments(text: str) -> str:
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c in "\"'":
            j = _skip_string(text, i)
            out.append(text[i:j + 1])
            i = j + 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(re.sub(r"[^\n]", " ", text[i:j]))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _match_brace(code: str, i: int) -> int:
    depth = 0
    while i < len(code):
        c = code[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        elif c in "\"'":
            i = _skip_string(code, i)
        i += 1
    return len(code)


def functions(code: str) -> list[tuple[str, int, int, int]]:
    """(name, start, end, body start) of each definition whose signature starts at column 0."""
    res = []
    for m in SIG.finditer(code):
        if m.group(1) in NOT_FUNCS:
            continue
        res.append((m.group(1), m.start(), _match_brace(code, m.end() - 1), m.end()))
    return res


def call_args(code: str, open_paren: int) -> str:
    depth, i = 0, open_paren
    while i < len(code):
        c = code[i]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return code[open_paren + 1:i]
        elif c in "\"'":
            i = _skip_string(code, i)
        i += 1
    return code[open_paren + 1:]


def first_literal(args: str) -> str:
    m = re.search(r'"((?:[^"\\]|\\.)*)"', args)
    return m.group(1)[:60] if m else "<" + re.sub(r"\s+", " ", args.strip())[:40] + ">"


def _blocks(code: str) -> list[tuple[int, int, str]]:
    """Every {...} block with the text of the statement that opens it (its if / for / while condition)."""
    out, stack = [], []
    i = 0
    while i < len(code):
        c = code[i]
        if c in "\"'":
            i = _skip_string(code, i)
        elif c == "{":
            k = max(code.rfind(";", 0, i), code.rfind("}", 0, i), code.rfind("{", 0, i))
            stack.append((i, code[k + 1:i]))
        elif c == "}" and stack:
            s, head = stack.pop()
            out.append((s, i, head))
        i += 1
    return out


def _positive(cond: str) -> bool:
    """An if whose condition holds only when DebugLog is on: one of its &&-joined terms is the bare gate (no !, no
    comparison, no ternary around it) and nothing is or-ed to it."""
    m = re.search(r"\bif\s*\(", cond)
    if not m or "||" in cond or "?" in cond:
        return False
    inner = cond[m.end():].rstrip()
    inner = inner[:-1] if inner.endswith(")") else inner
    for term in inner.split("&&"):
        t = term.strip()
        while t.startswith("(") and t.endswith(")") and t.count("(") == t.count(")"):
            t = t[1:-1].strip()
        if re.fullmatch(r"(UimodDebugLogOn|NetSyncOn)\(\)", t):
            return True
    return False


def _gated_by_statement(code: str, pos: int) -> bool:
    """`if (UimodDebugLogOn() [&& ...]) writer(...)` on the call's own statement (no braces)."""
    k = max(code.rfind(";", 0, pos), code.rfind("}", 0, pos), code.rfind("{", 0, pos))
    return _positive(code[k + 1:pos])


def scan_text(name: str, text: str):
    code = strip_comments(text)
    funcs = functions(code)
    writers = set(BASE) | EXTRA.get(name, set())
    gated_funcs = [(s, e) for _, s, e, bs in funcs if GATED_HEAD.match(code[bs:e].lstrip())]
    changed = True
    while changed:
        changed = False
        for fname, s, e, bs in funcs:
            if fname in writers:
                continue
            body, sig = code[bs:e], code[s:bs]
            if len(body) > 900 or not HELPER_SIG.search(sig) or GATED_HEAD.match(body.lstrip()) \
                    or GATED_BODY.match(body.strip().rstrip("}").strip()):
                continue
            if any(re.search(r"\b%s\s*\(" % w, body) for w in writers):
                writers.add(fname)
                changed = True
    gated_blocks = [(s, e) for s, e, head in _blocks(code) if _positive(head)]
    sigs = [(s, bs) for _, s, _, bs in funcs]
    sites = []
    for m in re.finditer(r"\b(%s)\s*\(" % "|".join(sorted(writers, key=len, reverse=True)), code):
        p = m.start()
        before = code[max(0, p - 2):p]
        if re.search(r"\w::$", code[max(0, p - 3):p]) or before[-1:] in (".", ">"):
            continue
        if any(s <= p < bs for s, bs in sigs):
            continue
        ls = code.rfind("\n", 0, p) + 1
        if DECL.match(code[ls:p]):
            continue
        if any(s <= p <= e for s, e in gated_funcs) or any(s < p < e for s, e in gated_blocks) \
                or _gated_by_statement(code, p):
            continue
        sites.append((m.group(1), first_literal(call_args(code, m.end() - 1)), code.count("\n", 0, p) + 1))
    for m in COND_CALL.finditer(code):
        if m.group(1) in writers or m.group(2) in writers:
            sites.append((f"{m.group(1)}|{m.group(2)}", first_literal(call_args(code, m.end() - 1)),
                          code.count("\n", 0, m.start()) + 1))
    return writers - BASE, sites


def scan_dir(src: Path) -> dict[str, list[tuple[str, str, int]]]:
    out = {}
    for p in sorted(src.glob("*.cpp")) + sorted(src.glob("*.h")):
        _, sites = scan_text(p.name, p.read_text(encoding="utf-8", errors="replace"))
        if sites:
            out[p.name] = sites
    return out


# what a gated helper's arguments may call: reads and casts, nothing that does work before the gate is asked
CHEAP = {"Rd", "RdP", "static_cast", "reinterpret_cast", "const_cast", "sizeof", "At", "UimodDebugLogOn", "Imm32",
         "FoldX"}
GATED_HELPERS = ("UimodDbgf", "Dbgf", "SayDbg")


def work_in_gated_args(text: str, helpers=GATED_HELPERS) -> list[tuple[int, str]]:
    """(line, callee) of each call inside the arguments of a gated helper: it would run with DebugLog off."""
    code = strip_comments(text)
    out = []
    for m in re.finditer(r"\b(%s)\s*\(" % "|".join(helpers), code):
        before = code[max(0, m.start() - 5):m.start()]
        if re.search(r"(void|bool)\s*$", before):
            continue
        args = re.sub(r'"(?:[^"\\]|\\.)*"', '""', call_args(code, m.end() - 1))
        for c in re.finditer(r"\b([A-Za-z_]\w*)\s*(<[^<>()]*>)?\s*\(", args):
            if c.group(1) not in CHEAP:
                out.append((code.count("\n", 0, m.start()) + 1, c.group(1)))
    return out


def format_before_gate(text: str) -> list[int]:
    """Lines of `UimodDbg(<variable>)` calls in a function that formats that line before any DebugLog check."""
    code = strip_comments(text)
    bad = []
    for _, s, e, bs in functions(code):
        body = code[bs:e]
        for m in re.finditer(r"\bUimodDbg\s*\(\s*([A-Za-z_]\w*)\s*\)", body):
            arg = m.group(1)
            fmt = re.search(r"\w*printf\w*\s*\(\s*%s\b" % arg, body[:m.start()])
            if fmt and not GATE_CALL.search(body[:fmt.start()]) and not any(
                    s2 < bs + fmt.start() < e2 for s2, e2, head in _blocks(code) if GATE_CALL.search(head)):
                bad.append(code.count("\n", 0, bs + m.start()) + 1)
    return bad
