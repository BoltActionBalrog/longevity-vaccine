r"""The engine functions Thinker Mod replaces with its own and calls DIRECTLY, whose entry uimod hooks inside thinker.dll.

Thinker 5.6.2 writes a jump over the engine's Console_human_turn, Console_veh_turn and MapWin_set_center and calls its
own copies itself, so a hook at (or inside) the engine's function sees only the callers that still arrive through the
engine entry -- or none. uimod therefore hooks the ENTRY of Thinker's own function (src\uimod\src\thinkerport.cpp, the
pinned build only), which every caller passes: Thinker's direct calls, and the engine's through the entry's jump.

The site tests of update.cpp, hudsync.cpp and modernctl.cpp once asserted "Thinker writes nothing here". That is no
longer true and no longer the design; what they assert now is `port_design`: Thinker's ONE write at the entry is the
jump to its own function, and uimod hooks that function -- with the test that executes the hook for every caller
named, and required to exist. A Thinker that writes anything else there, or a uimod that stops hooking the port,
fails. (A Thinker that inlines or clones its port is the resolver's to refuse: `ports.*` in thinker_resolve.py, held
by test_thinker_resolve.py, and the callers are counted from the official DLL in test_thinker_port_exec.py.)
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "uimod" / "src"
THINKER_SRC = ROOT / "refs" / "thinker" / "src"
EXEC = Path(__file__).with_name("test_thinker_port_exec.py")

#: engine entry -> (Thinker's function, thinkerport.h's id, thinkerport.cpp's engine constant, thinker_pin.h's name)
PORTS = {
    0x514050: ("Console_human_turn", "kPortHumanTurn", "kVA_ConsoleHumanTurn", "kHumanTurn"),
    0x513B90: ("Console_veh_turn", "kPortVehTurn", "kVA_ConsoleVehTurn", "kVehTurn"),
    0x46B1F0: ("MapWin_set_center", "kPortSetCenter", "kVA_MapWinSetCenter", "kSetCenter"),
}
#: the test that runs Thinker's official bytes with the hook in, once per port, from EVERY direct call site and
#: through the engine entry's jump
PROOF = "test_every_caller_passes_the_hook_once_and_reaches_the_port_untouched"

_WRITE = re.compile(r"\b(write_\w+|remove_call|long_jump|short_jump)\s*\(\s*0x([0-9A-Fa-f]{6,8})\b([^;]*);")


def writes_near(lo: int, hi: int, src: Path = THINKER_SRC) -> list[tuple[str, str, int, str]]:
    """(file, kind, va, statement) of every patch statement in Thinker's source naming an address in (lo - 5, hi):
    conservatively, anything that starts up to four bytes before the span reaches into it."""
    out = []
    for f in sorted(src.glob("*.cpp")):
        text = re.sub(r"//[^\n]*", "", f.read_text(encoding="utf-8", errors="replace"))
        for m in _WRITE.finditer(text):
            va = int(m.group(2), 16)
            if lo - 5 < va < hi:
                out.append((f.name, m.group(1), va, " ".join(m.group(0).split())))
    return out


def port_design(va: int, consumer: str, src: Path = THINKER_SRC) -> list[str]:
    """Everything that is wrong with "Thinker jumps the engine's `va` to its own function and uimod hooks that
    function's entry" ([] when it holds). `consumer` is the uimod source file whose engine-side hook the port takes."""
    name, pid, eng, pin = PORTS[va]
    bad = []
    # 1. Thinker's one write at the entry: the jump to its own function, from patch.cpp
    near = writes_near(va, va + 5, src)
    want = f"write_jump(0x{va:X}, (int){name});"
    if [(f, k, a) for f, k, a, _s in near] != [("patch.cpp", "write_jump", va)] or near[0][3] != want:
        bad.append(f"Thinker's writes at 0x{va:X} are {near}, not the one `{want}`")
    # 2. ... and that function is Thinker's own code (one definition with a body), not a pointer back to the engine
    defs = [f.name for f in sorted(src.glob("*.cpp"))
            if re.search(rf"^\w[\w \*]*\b__thiscall {name}\([^;{{]*\)\s*\{{", f.read_text(encoding="utf-8", errors="replace"), re.M)]
    if len(defs) != 1:
        bad.append(f"Thinker defines {name} in {defs} (one definition expected)")
    # 3. uimod's port table hooks the function that jump leads to, by the header's names
    port = (SRC / "thinkerport.cpp").read_text(encoding="utf-8")
    api = (SRC / "thinkerport.h").read_text(encoding="utf-8")
    rows = re.findall(r"^\s*\{\s*(kVA_\w+)\s*,\s*(k\w+)\s*,\s*(k\w+)\s*,\s*sizeof (k\w+)\s*,", port, re.M)
    ids = dict(re.findall(r"\b(kPort\w+)\s*=\s*(\d+)", api))
    if not re.search(rf"\b{eng}\s*=\s*0x0*{va:X}\b", port, re.I):
        bad.append(f"thinkerport.cpp: {eng} is not 0x{va:X}")
    if pid not in ids or int(ids[pid]) >= len(rows) or rows[int(ids[pid])] != (eng, pin, pin + "Head", pin + "Head"):
        bad.append(f"thinkerport.cpp: row {ids.get(pid)} of kPorts is not ({eng}, {pin}, {pin}Head): {rows}")
    header = (SRC / "thinker_pin.h").read_text(encoding="utf-8")
    if not re.search(rf"^constexpr uint32_t {pin} = 0x[0-9A-F]+;$", header, re.M):
        bad.append(f"thinker_pin.h has no {pin}")
    table = ROOT / "work" / "thinker-repin"
    if table.is_dir():                                     # (not part of an exported tree)
        import version as V
        doc = json.loads((table / f"thinker_sites_v{V.THINKER_SUPPORTED_VERSION}.json").read_text(encoding="utf-8"))
        if f"ports.{pin}" not in doc["table"]:
            bad.append(f"the pinned table has no ports.{pin} (the resolver's recipe finds the port and checks its callers)")
    # 4. the consumer hooks the port
    code = re.sub(r"//[^\n]*", "", (SRC / consumer).read_text(encoding="utf-8"))
    if not re.search(rf"\bThinkerPortHook\(\s*{pid}\s*,\s*&\w+", code):
        bad.append(f"{consumer} does not hook {pid}")
    if not re.search(rf"\bThinkerOwnsEngineFunction\(\s*{pid}\s*\)", code):
        bad.append(f"{consumer} does not ask whether Thinker owns the engine's function before it hooks the engine's")
    # 5. and the executed proof exists, parametrised over every port
    proof = EXEC.read_text(encoding="utf-8")
    if not re.search(rf"^def {PROOF}\(", proof, re.M):
        bad.append(f"{EXEC.name} has no {PROOF}")
    return bad
