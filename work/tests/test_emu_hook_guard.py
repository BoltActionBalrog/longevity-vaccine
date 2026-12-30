"""No new emulator harness may call into Python on every emulated instruction.

`uc.hook_add(UC_HOOK_CODE, cb)` with no address range runs `cb` once per instruction.  A harness that only stops or
records at a few addresses pays for all the others: the icon rig took 11 s against 0.3 s on a 4K pixel loop, and
seven such harnesses cost the suite ~700 s of serial time (audit 2026-12-23).  Hook the addresses instead
(`emu_watch.hook_at`, `WatchSet`, `WatchDict`): same stops, same registers, no per-instruction call.

This guard fails an unranged code hook unless

  * its `hook_add` line carries a comment `# every-instruction: <why>` (a tracer or an instruction counter is one), or
  * the file is in GRANDFATHERED with at least that many sites.  Those harnesses run short stretches, so their hooks
    are cheap today; the table only shrinks.  A count above what the file still has fails too, so a converted
    harness leaves the table.

A hook with a range (`begin`, `end`) is not judged: its author chose the addresses.
"""
from __future__ import annotations

import ast
import functools
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ESCAPE = "every-instruction:"

GRANDFATHERED = {
    "test_artillery_101.py": 1,
    "test_bw_wheel_asm_parity.py": 1,
    "test_cavdirty_asm_parity.py": 1,
    "test_diplo_asm_parity.py": 2,
    "test_diplo_status_fit_asm_parity.py": 2,
    "test_diplowin_asm_parity.py": 1,
    "test_filedlg_graphicwin_parity.py": 1,
    "test_list_face_phase_asm.py": 1,
    "test_ornate_fieldr_asm_parity.py": 1,
    "test_ornate_text_chain_parity.py": 2,
    "test_pp_selbox_asm.py": 1,
    "test_rowbox_phase_asm.py": 1,
    "test_rw_rowcum_asm.py": 1,
    "test_save_header_init.py": 1,
    "test_scaling_combat_parity.py": 1,
    "test_scaling_diplowin.py": 1,
    "test_scaling_hud_ticker_asm.py": 1,
    "test_scaling_map_dashline_asm.py": 1,
    "test_scaling_menu_strip_g.py": 1,
    "test_scaling_msglog_parity.py": 1,
    "test_scaling_ornate_popup_symmetry.py": 1,
    "test_scaling_planwin_line_asm.py": 1,
    "test_scaling_popup_title_font.py": 1,
    "test_scaling_rw_console_boxes.py": 1,
    "test_splash_asm_parity.py": 1,
    "test_tech_asm_parity.py": 1,
}


def _names(node) -> set:
    return {n.id if isinstance(n, ast.Name) else n.attr
            for n in ast.walk(node) if isinstance(n, (ast.Name, ast.Attribute))}


def unranged_code_hooks(text: str, name: str = "<text>") -> list:
    """Line numbers of `hook_add(UC_HOOK_CODE, ...)` calls with no address range and no escape comment."""
    lines = text.splitlines()
    out = []
    for n in ast.walk(ast.parse(text, name)):
        if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "hook_add"):
            continue
        if not n.args or "UC_HOOK_CODE" not in _names(n.args[0]):
            continue
        if len(n.args) >= 5 or {"begin", "end"} <= {k.arg for k in n.keywords}:
            continue
        if any(ESCAPE in lines[i] for i in range(n.lineno - 1, n.end_lineno)):
            continue
        out.append(n.lineno)
    return sorted(out)


@functools.lru_cache(maxsize=1)
def _sites() -> dict:
    found = {}
    for p in sorted(ROOT.rglob("*.py")):
        if "timings" in p.parts or "__pycache__" in p.parts:
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        if "UC_HOOK_CODE" not in text:
            continue
        if lines := unranged_code_hooks(text, str(p)):
            found[p.relative_to(ROOT).as_posix()] = lines
    return found


def test_no_new_hook_runs_on_every_instruction():
    bad = {f: lines for f, lines in _sites().items() if len(lines) > GRANDFATHERED.get(f, 0)}
    assert not bad, ("a Unicorn code hook with no address range calls Python once per emulated instruction; hook "
                     "the addresses (emu_watch.hook_at / WatchSet / WatchDict), or, for a tracer that needs every "
                     f"instruction, put `# {ESCAPE} <why>` on the hook_add line: {bad}")


def test_the_grandfather_table_only_shrinks():
    sites = _sites()
    stale = {f: (n, len(sites.get(f, ()))) for f, n in GRANDFATHERED.items() if len(sites.get(f, ())) < n}
    assert not stale, f"these files have fewer unranged hooks than GRANDFATHERED allows (lower or drop them): {stale}"


def test_the_guard_reads_a_hook_call():
    """The scan is not vacuous: it tells the three shapes apart."""
    src = ("uc.hook_add(UC_HOOK_CODE, cb)\n"
           "uc.hook_add(U.UC_HOOK_CODE, cb, None, 0x401000, 0x401000)\n"
           "uc.hook_add(UC_HOOK_CODE, cb, begin=a, end=a)\n"
           "uc.hook_add(UC_HOOK_CODE, trace)  # every-instruction: counts them\n"
           "uc.hook_add(UC_HOOK_MEM_WRITE, cb)\n"
           "h = uc.hook_add(\n    UC_HOOK_CODE, cb)\n")
    assert unranged_code_hooks(src) == [1, 6]
