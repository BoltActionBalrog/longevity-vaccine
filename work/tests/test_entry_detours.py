"""uimod.dll's run-time ENTRY detours of engine functions (the Thinker 5.6 re-homes, design F), against the clean exe.

A call-site hook dies when Thinker replaces or orphans the function holding the call (Thinker 5.6 owns desktop_init,
desktop_close, net_upkeep_phase and control_game). An entry detour of the CALLEE survives: every caller, the engine's
or Thinker's through its engine pointer table, enters there. Each one here must be sound on the pristine exe:

  * the displaced head is whole instructions, byte for byte the DLL's expectation, and position-independent;
  * nothing in .text branches into the displaced head (a jump into bytes we overwrite would run our jmp's tail);
  * neither Thinker (the pinned source's write surface) nor our own bake writes inside the head;
  * the callers are the ones the sources' comments name.
"""
from __future__ import annotations

import re
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import thinker_overlap as T  # noqa: E402

SRC = ROOT.parent / "src" / "uimod" / "src"

# name: (entry, displaced head as the DLL checks it, source file, expected engine callers or None = do not pin)
DETOURS = {
    "mapwin_system_shutdown": (0x4710E0, "56 57 BF 3C 3C 7D 00", "musicfix.cpp", {0x58F004, 0x58DF99, 0x58F46F}),
    "message_data": (0x592EE0, "55 8B EC 83 EC 20", "aivis.cpp", None),
    "NetDaemon_process_message": (0x534400, "55 8B EC 64 A1 00 00 00 00", "aivis.cpp", None),
    "PrefWin_build": (0x48D840, "55 8B EC 83 EC 14", "prefs.cpp", {0x58EED5}),
    # the map-visibility diagnostic (mapvis.cpp): every caller, so none pinned
    "Win_show": (0x5ED9D0, "83 EC 14 56 8B F1", "mapvis.cpp", None),
    "Win_hide": (0x5EDCD0, "53 8B D9 56 57", "mapvis.cpp", None),
    "Win_close": (0x5EB640, "51 A1 CC 7A 9B 00", "mapvis.cpp", None),
    # the network game's sync diagnostics (netsync.cpp): net_upkeep (4), net_end_of_turn (0), net_control_turn (1),
    # world_climate (2 and 3; Thinker's write_jump replaces that function) -- Thinker's own ports call the entry
    # through its engine pointer; and the bulk synch, every caller (the host's resynch among them)
    "do_checksums": (0x51E760, "55 8B EC 81 EC A0 05 00 00", "netsync.cpp",
                     {0x529624, 0x52A20F, 0x52A418, 0x5C5A32, 0x5C5AD2}),
    "NetDaemon_synch": (0x532E00, "55 8B EC 83 EC 7C", "netsync.cpp", None),
}


@pytest.fixture(scope="module")
def exe(bak_path):
    """Every EXECUTABLE section of the clean exe (.text and PRACX's _SELFMOD alike), and the whole mapped image."""
    import pefile
    pe = pefile.PE(str(bak_path), fast_load=True)
    base = pe.OPTIONAL_HEADER.ImageBase
    secs = [(base + x.VirtualAddress, pe.get_data(x.VirtualAddress, x.Misc_VirtualSize))
            for x in pe.sections if x.Characteristics & 0x20000000]
    return base, secs, bytes(pe.get_memory_mapped_image())


def _rd(exe, va, n):
    for lo, code in exe[1]:
        if lo <= va < lo + len(code):
            return code[va - lo:va - lo + n]
    raise AssertionError(f"0x{va:X} is in no executable section")


def _boundary(lo, code, va) -> bool:
    """True when va starts an instruction: disassemble from the function start before it (the 0x90 run that pads every
    function to 16), stepping instruction by instruction. (A heuristic that can only DROP a raw hit: see
    test_the_boundary_filter_keeps_real_branches.)"""
    from capstone import CS_ARCH_X86, CS_MODE_32, Cs
    i = va - lo
    while i > 0 and not (code[i - 1] in (0x90, 0xCC, 0xC3) and (lo + i) % 16 == 0):
        i -= 1
    md = Cs(CS_ARCH_X86, CS_MODE_32)
    for ins in md.disasm(code[i:va - lo + 16], lo + i):
        if ins.address >= va:
            return ins.address == va
    return False


@pytest.fixture(scope="module")
def scan(exe):
    """One pass over the executable sections: every raw E8/E9 rel32, 0F 8x rel32 and 7x/EB rel8 branch as (site,
    target, section lo, section code), then, per detour, the branches into its displaced head (at an instruction
    boundary), its direct callers, and every dword anywhere in the image that points inside the head."""
    branches = []
    for lo, code in exe[1]:
        n = len(code)
        for m in re.finditer(rb"[\xE8\xE9]", code):
            i = m.start()
            if i + 5 <= n:
                branches.append((lo + i, lo + i + 5 + struct.unpack_from("<i", code, i + 1)[0], code[i], lo, code))
        for m in re.finditer(rb"\x0F[\x80-\x8F]", code):
            i = m.start()
            if i + 6 <= n:
                branches.append((lo + i, lo + i + 6 + struct.unpack_from("<i", code, i + 2)[0], 0x0F, lo, code))
        for m in re.finditer(rb"[\x70-\x7F\xEB]", code):
            i = m.start()
            if i + 2 <= n:
                branches.append((lo + i, lo + i + 2 + struct.unpack_from("<b", code, i + 1)[0], code[i], lo, code))
    base, _, img = exe
    out = {}
    for name, (entry, head, _, _) in DETOURS.items():
        hi = entry + len(bytes.fromhex(head))
        into = [s for s, t, _, lo, code in branches if entry < t < hi and _boundary(lo, code, s)]
        calls = {s for s, t, op, lo, code in branches if op == 0xE8 and t == entry and _boundary(lo, code, s)}
        ptrs = _pointers_into(img, base, entry, hi)
        out[name] = {"into": into, "calls": calls, "ptrs": ptrs}
    return out


def _pointers_into(img, base, lo_va, hi_va):
    """Every byte offset whose little-endian dword lies strictly inside (lo_va, hi_va): a data reference into the head."""
    hits = []
    for v in range(lo_va + 1, hi_va):
        needle = v.to_bytes(4, "little")
        i = img.find(needle)
        while i >= 0:
            hits.append(base + i)
            i = img.find(needle, i + 1)
    return hits


@pytest.mark.parametrize("name", sorted(DETOURS))
def test_head_is_what_the_dll_checks(exe, name):
    entry, head, src, _ = DETOURS[name]
    want = bytes.fromhex(head)
    assert _rd(exe, entry, len(want)) == want
    body = (SRC / src).read_text(encoding="utf-8")
    assert ", ".join(f"0x{b:02X}" for b in want) in body, f"{src} does not check {head}"
    # the displaced head is whole instructions, and none is relative (a copy runs the same anywhere)
    from capstone import CS_ARCH_X86, CS_MODE_32, Cs
    md = Cs(CS_ARCH_X86, CS_MODE_32)
    ins = list(md.disasm(want, entry))
    assert sum(i.size for i in ins) == len(want)
    assert not any(i.mnemonic.startswith(("j", "call", "loop")) for i in ins)


@pytest.mark.parametrize("name", sorted(DETOURS))
def test_nothing_branches_into_the_head(scan, name):
    assert scan[name]["into"] == [], [hex(x) for x in scan[name]["into"]]


@pytest.mark.parametrize("name", sorted(DETOURS))
def test_no_pointer_into_the_head(scan, name):
    assert scan[name]["ptrs"] == [], [hex(x) for x in scan[name]["ptrs"]]


@pytest.mark.parametrize("name", [n for n in sorted(DETOURS) if DETOURS[n][3] is not None])
def test_the_pinned_callers(scan, name):
    assert scan[name]["calls"] == DETOURS[name][3], [hex(x) for x in scan[name]["calls"]]


def test_the_boundary_filter_keeps_real_branches(scan):
    # the boundary filter only DROPS raw hits; one that dropped everything would pass the "nothing branches in" tests
    # above. The callers go through the same filter, so known real calls must survive it.
    assert {0x58F004, 0x58DF99, 0x58F46F} <= scan["mapwin_system_shutdown"]["calls"]
    assert 0x58EED5 in scan["PrefWin_build"]["calls"]


@pytest.mark.parametrize("name", sorted(DETOURS))
def test_pracx_hook_tables_leave_the_head_alone(need_local, name):
    src = need_local(ROOT.parent / "refs" / "pracx" / "shared" / "pracx.cpp", "the PRACX source (refs/pracx)")
    entry, head, _, _ = DETOURS[name]
    hi = entry + len(bytes.fromhex(head))
    text = src.read_text(encoding="utf-8", errors="replace")
    for m in re.finditer(r"0x00([0-9A-Fa-f]{6})\b", text):
        v = int(m.group(1), 16)
        assert not (entry <= v < hi), (name, m.group(0))


@pytest.mark.parametrize("name", sorted(DETOURS))
def test_no_thinker_or_bake_write_inside_the_head(need_local, baked_exe, bak_path, name, thinker_clone):
    entry, head, _, _ = DETOURS[name]
    n = len(bytes.fromhex(head))
    need_local(T.THINKER_SRC / "patch.cpp", "the Thinker source clone (refs/thinker)")
    th = T.load_thinker(T.THINKER_SRC)
    img = T.Image(bak_path)
    for w in th["writes"]:
        span = max(T.footprint(w, img), 1)
        assert not (w.addr < entry + n and entry < w.addr + span), (name, w)
    assert T.Image(baked_exe).rd(entry, n) == bytes.fromhex(head), f"our bake writes inside {name}'s head"


def test_thinker_reaches_the_callees_through_its_pointers(need_local, thinker_clone):
    src = need_local(T.THINKER_SRC / "game.cpp", "the Thinker source clone (refs/thinker)").read_text(encoding="utf-8")
    eng = (T.THINKER_SRC / "engine.cpp").read_text(encoding="utf-8")
    turn = (T.THINKER_SRC / "gameturn.cpp").read_text(encoding="utf-8")
    assert re.search(r"mapwin_system_shutdown = \(fp_none\)0x4710E0;", eng)
    assert re.search(r"message_data = \(Fmessage_data\)0x592EE0;", eng)
    close = src[src.index("void __cdecl desktop_close() {"):]
    close = close[:close.index("\n}\n")]
    assert "mapwin_system_shutdown();" in close
    # the only use outside desktop_close is none: the music stop runs on a teardown only
    assert sum(len(re.findall(r"mapwin_system_shutdown\(\)", (T.THINKER_SRC / f.name).read_text(encoding="utf-8")))
               for f in T.THINKER_SRC.glob("*.cpp")) == 1
    # Thinker's NEXT-UPKEEP broadcast goes through message_data (the carrier stamps it there)
    assert "message_data(0x4303, 0, value, *CurrentTurn, 0, 0);" in turn


def test_prefs_tab_rides_the_entry_not_desktop_init():
    prefs = (SRC / "prefs.cpp").read_text(encoding="utf-8")
    assert "kVA_BuildCallSite" not in prefs and "0x0058EED5" not in prefs.split("namespace {", 1)[1].split("// ----", 2)[1]
    assert "call dword ptr [g_prefBuildRest]" in prefs


def test_carrier_rides_the_entry_not_a_call_site():
    ai = (SRC / "aivis.cpp").read_text(encoding="utf-8")
    assert "0x0052902A" not in ai and "kVA_UpkeepSendSite" not in ai
    assert "DetourEntryBytes(kVA_MessageData, sizeof kMsgDataPrologue, &WrapUpkeepSend)" in ai
    assert "return g_msgDataNext(msg, dest, p1, p2, p3, p4);" in ai


def test_music_stop_rides_the_entry_not_desktop_close():
    fix = (SRC / "musicfix.cpp").read_text(encoding="utf-8")
    assert "0x58EFF5" not in fix and "kVA_MapwinShutdown = 0x4710E0" in fix
    assert "pushad" in fix and "call StopGameMusic" in fix and "jmp  dword ptr [g_shutdown_rest]" in fix


@pytest.mark.parametrize("site", [0x51C5D4, 0x51543C])
def test_the_non_start_desktop_init_calls_are_engine_calls_nobody_else_writes(need_local, baked_exe, bak_path, site, thinker_clone):
    """prefs.cpp re-points these two E8s (desktop_init calls that are not a game start) at WrapDesktopInitNotStart."""
    need_local(T.THINKER_SRC / "patch.cpp", "the Thinker source clone (refs/thinker)")
    img, baked = T.Image(bak_path), T.Image(baked_exe)
    for im in (img, baked):
        b = im.rd(site, 5)
        assert b[0] == 0xE8 and site + 5 + struct.unpack("<i", b[1:])[0] == 0x58EE60
    for w in T.load_thinker(T.THINKER_SRC)["writes"]:
        assert not (w.addr < site + 5 and site < w.addr + max(T.footprint(w, img), 1)), w


def test_thinker_56_builds_the_preferences_through_prefwin_build(need_local, thinker_clone):
    """Thinker 5.6's own desktop_init (it replaces the engine's) calls PrefWin_init = 0x48D840 through its pointer, so
    the entry detour sees that build too. Source, and the official binary: a .data dword holding 0x48D840 and a
    `call [it]`."""
    import pefile
    src = need_local(T.THINKER_SRC / "game.cpp", "the Thinker source clone (refs/thinker)").read_text(encoding="utf-8")
    eng = (T.THINKER_SRC / "engine.cpp").read_text(encoding="utf-8")
    assert re.search(r"PrefWin_init = \(FPrefWin\)0x48D840;", eng)
    init = src[src.index("int __cdecl desktop_init(int flag) {"):]
    assert "PrefWin_init(PrefWin);" in init[:init.index("\n}\n")]
    dll = need_local(T.pinned_thinker_dll(), "the pinned Thinker release")
    pe = pefile.PE(str(dll), fast_load=True)
    img, base = bytes(pe.get_memory_mapped_image()), pe.OPTIONAL_HEADER.ImageBase
    ptrs = [m.start() for m in re.finditer(re.escape(struct.pack("<I", 0x48D840)), img)]
    calls = [p for p in ptrs if re.search(re.escape(b"\xff\x15" + struct.pack("<I", base + p)), img)]
    assert calls, "no `call [ptr]` through a pointer holding PrefWin_build"


def test_every_desktop_init_caller_is_classified(scan, bak_path, need_local, thinker_clone):
    """The game-start mask reset (prefs.cpp) skips exactly the calls that are not a game start or load. Engine callers
    of desktop_init 0x58EE60, by hand (review 2026-11-24): loads 0x51BC0F / 0x58F4D0 (game_reload), control_game
    0x52ACC0, the NetSetupType 3 path 0x58DFEB; the Console menu 0x51C5D4 and 0x51543C are the two non-starts. Thinker
    5.6's own calls (game.cpp) are all a start or a load: control_game, the NetSetupType 3 path, game_reload."""
    import pefile
    pe = pefile.PE(str(bak_path), fast_load=True)
    base = pe.OPTIONAL_HEADER.ImageBase
    s = next(x for x in pe.sections if x.Name.startswith(b".text"))
    lo, code = base + s.VirtualAddress, pe.get_data(s.VirtualAddress, s.Misc_VirtualSize)
    callers = {lo + m.start() for m in re.finditer(rb"\xE8", code)
               if m.start() + 5 <= len(code) and lo + m.start() + 5 + struct.unpack_from("<i", code, m.start() + 1)[0] == 0x58EE60}
    callers = {c for c in callers if _boundary(lo, code, c)}
    assert callers == {0x51543C, 0x51BC0F, 0x51C5D4, 0x52ACC0, 0x58DFEB, 0x58F4D0}, sorted(hex(c) for c in callers)
    prefs = (SRC / "prefs.cpp").read_text(encoding="utf-8")
    assert "kVA_DesktopInitNotStart1 = 0x0051C5D4" in prefs and "kVA_DesktopInitNotStart2 = 0x0051543C" in prefs
    game = need_local(T.THINKER_SRC / "game.cpp", "the Thinker source clone (refs/thinker)").read_text(encoding="utf-8")
    body = re.sub(r"int __cdecl desktop_init\(int flag\) \{", "", game)
    assert len(re.findall(r"\bdesktop_init\(", body)) == 3, "a new Thinker caller of desktop_init: classify it"
