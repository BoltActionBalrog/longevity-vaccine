r"""The hidden-unit zone-of-control rule (user, 2026-10-30): a HUMAN faction's unit that is hidden-kind (Cloaking Device,
Deep Pressure Hull, scenario-invisible) and not yet seen by faction X exerts no zone of control on X, human or AI; once
seen it exerts as before. The natives (faction 0) keep the engine's answer (owner 2026-11-27). aivis.cpp entry-detours the engine's zoc_any / zoc_veh / zoc_sea (the original answers first,
a nonzero answer is recomputed without the exempt units); thinkeraivis.cpp detours the pinned Thinker's (5.6) own ports
(path.cpp zoc_any / _veh / _sea, mod_zoc_* before 5.6) onto the same adjustment.

Pinned here:
  * the engine entries hold the prologues the C++ relocates, no patch of ours sits on them, zoc_move still calls
    zoc_sea, and each function's return shape is what the ports reproduce (owner+1 / max owner+1 / owner+1);
  * the Thinker offsets hold their heads, the NearbyTiles immediates point inside the image, zoc_move calls
    zoc_sea, order_veh's gate calls zoc_move twice in a row, mod_enemy_veh's skip test calls zoc_any;
  * the source shape: the exemption is hidden-kind AND unseen AND human-owned, every hook asks the original first,
    the adjustment keeps a zero and keeps everything while the setting is off, the Thinker half uses kinds 0/1/2.
"""
from __future__ import annotations

import re
import struct
import sys
from pathlib import Path

import pytest

import thinker_pin_src as PS  # the Thinker half's sources with the generated thinker_pin.h names

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "scripts"))

import thinker_overlap as T  # noqa: E402

SRC = ROOT / "src" / "uimod" / "src"
ZOC_ANY, ZOC_VEH, ZOC_SEA, ZOC_MOVE = 0x5C89F0, 0x5C8AC0, 0x5C8BA0, 0x5C8D40
ENGINE_VEH_AT = 0x5BFE90


def _src(name: str) -> str:
    if name in PS.NS:                 # the Thinker half: the .cpp plus the generated thinker_pin.h names it reads
        return PS.source(name)
    return (SRC / name).read_text(encoding="utf-8")


def _bytes_array(src: str, name: str) -> bytes:
    m = re.search(rf"{name}\[\d*\]\s*=\s*\{{([^}}]*)\}}", src)
    assert m, f"{name} not found"
    return bytes(int(b, 16) for b in re.findall(r"0x([0-9A-Fa-f]{2})", m.group(1)))


def _const(src: str, name: str) -> int:
    m = re.search(rf"\b{name}\s*=\s*(0x[0-9A-Fa-f]+)", src)
    assert m, f"{name} not found"
    return int(m.group(1), 16)


@pytest.fixture(scope="module")
def image(bak_bytes) -> bytes:
    pefile = pytest.importorskip("pefile")
    return bytes(pefile.PE(data=bak_bytes).get_memory_mapped_image())


def _call_target(img: bytes, site: int) -> int | None:
    if img[site] != 0xE8:
        return None
    return site + 5 + struct.unpack_from("<i", img, site + 1)[0]


# ---- the engine ---------------------------------------------------------------------------------------------------

def test_cpp_addresses_and_prologues_match_the_engine(image):
    src = _src("aivis.cpp")
    assert _const(src, "kVA_ZocAny") == ZOC_ANY and _const(src, "kVA_ZocVeh") == ZOC_VEH and _const(src, "kVA_ZocSea") == ZOC_SEA
    for name, va, n in (("kZocAnyPrologue", ZOC_ANY, 10), ("kZocVehPrologue", ZOC_VEH, 6), ("kZocSeaPrologue", ZOC_SEA, 6)):
        pro = _bytes_array(src, name)
        assert len(pro) == n, f"{name}: {n} relocatable bytes"
        o = va - 0x400000
        assert image[o:o + n] == pro, f"{name} differs from the pristine exe at {va:#x}"
    # the relocated bytes are whole instructions with no rel32: push ebp ; mov ebp,esp ; then push ecx + mov ecx,[abs32]
    # (zoc_any) or sub esp,8 (zoc_veh / zoc_sea)
    assert _bytes_array(src, "kZocAnyPrologue") == bytes.fromhex("558bec518b0d8c989400")
    assert _bytes_array(src, "kZocVehPrologue") == bytes.fromhex("558bec83ec08")
    assert _bytes_array(src, "kZocSeaPrologue") == bytes.fromhex("558bec83ec08")


def test_engine_return_shapes_are_what_the_ports_reproduce(image):
    # zoc_any: `inc eax` on the owner nibble (owner+1); zoc_veh: returns its running max from [ebp-4]; zoc_sea: lea eax,[edi+1]
    assert image[0x5C8ABA - 0x400000] == 0x40, "zoc_any returns owner+1"
    assert image[0x5C8B8D - 0x400000:0x5C8B8D - 0x400000 + 3] == bytes.fromhex("8b45fc"), "zoc_veh returns max(owner+1)"
    assert image[0x5C8B7E - 0x400000:0x5C8B7E - 0x400000 + 3] == bytes.fromhex("894dfc"), "zoc_veh stores the running max (mov [ebp-4], ecx)"
    assert image[0x5C8D2C - 0x400000:0x5C8D2C - 0x400000 + 3] == bytes.fromhex("8d4701"), "zoc_sea returns owner+1"
    # zoc_sea's per-unit tests the port repeats: the sight bit, the multiplayer test, VFLAG_INVISIBLE; and its veh_at
    s = 0x5C8CE2 - 0x400000
    assert image[s:s + 6] == bytes.fromhex("84904f289500") and image[s + 8:s + 10] == b"\x85\xf6"
    assert image[s + 19:s + 25] == bytes.fromhex("81e100040000")
    assert _call_target(image, 0x5C8CB8 - 0x400000) == ENGINE_VEH_AT - 0x400000, "zoc_sea walks the stack from veh_at"
    # the tile tests: zoc_any `test cl,3` (units or base), zoc_veh / zoc_sea `test byte [..+8], 2` (units)
    assert image[0x5C8A6E - 0x400000:0x5C8A6E - 0x400000 + 3] == bytes.fromhex("f6c103")
    assert image[0x5C8B40 - 0x400000:0x5C8B40 - 0x400000 + 4] == bytes.fromhex("f6410802")
    assert image[0x5C8C54 - 0x400000:0x5C8C54 - 0x400000 + 5] == bytes.fromhex("f6448708" + "02")
    # same land/sea test in zoc_sea (altitude byte & 0xE0 < 0x60 on both tiles)
    assert image[0x5C8C89 - 0x400000:0x5C8C89 - 0x400000 + 9] == bytes.fromhex("83e2e083fa608b55f8")


def test_baked_exe_keeps_the_entries_and_zoc_move(baked_exe):
    # the bytes a player runs (audit 2026-10-30: the pristine image alone would miss a longer patch that starts earlier)
    pefile = pytest.importorskip("pefile")
    img = bytes(pefile.PE(str(baked_exe)).get_memory_mapped_image())
    src = _src("aivis.cpp")
    for name, va in (("kZocAnyPrologue", ZOC_ANY), ("kZocVehPrologue", ZOC_VEH), ("kZocSeaPrologue", ZOC_SEA)):
        pro = _bytes_array(src, name)
        assert img[va - 0x400000:va - 0x400000 + len(pro)] == pro, f"{name} differs in the baked exe"
    assert _call_target(img, 0x5C8D8C - 0x400000) == ZOC_SEA - 0x400000


def test_zoc_move_still_calls_zoc_sea_and_no_patch_touches_the_entries(image, patches_path):
    assert _call_target(image, 0x5C8D8C - 0x400000) == ZOC_SEA - 0x400000, "zoc_move -> zoc_sea (no detour needed on zoc_move)"
    text = patches_path.read_text(encoding="utf-8", errors="replace")
    hits = []
    for m in re.finditer(r"virtual_addr:\s*(0x[0-9A-Fa-f]+)", text):
        va = int(m.group(1), 16)
        for entry in (ZOC_ANY, ZOC_VEH, ZOC_SEA):
            if entry - 16 <= va < entry + 6:
                hits.append(hex(va))
    assert not hits, f"a patch of ours sits on a zoc_* prologue: {hits}"


# ---- the pinned Thinker -------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def thinker(need_local) -> dict:
    pefile = pytest.importorskip("pefile")
    dll = need_local(T.pinned_thinker_dll(), "the pinned Thinker release (refs/thinker-release, or SMACX_THINKER_DLL)")
    p = pefile.PE(str(dll))
    img = bytes(p.get_memory_mapped_image())
    text = next(s for s in p.sections if s.Name.startswith(b".text"))
    return {"img": img, "base": p.OPTIONAL_HEADER.ImageBase, "size": p.OPTIONAL_HEADER.SizeOfImage,
            "text": (text.VirtualAddress, text.VirtualAddress + text.Misc_VirtualSize)}


def test_thinker_zoc_pins(thinker):
    src = _src("thinkeraivis.cpp")
    img, base, size = thinker["img"], thinker["base"], thinker["size"]
    any_, veh, sea, move = (_const(src, k) for k in ("kModZocAny", "kModZocVeh", "kModZocSea", "kModZocMove"))
    assert img[any_:any_ + 2] == _bytes_array(src, "kZocAnyHead") == b"\x55\xbd"
    assert img[veh:veh + 6] == _bytes_array(src, "kZocVehHead") == bytes.fromhex("55575631f653")
    assert img[sea:sea + 5] == _bytes_array(src, "kZocSeaHead") == bytes.fromhex("55575653bb")
    # the NearbyTiles immediates: the same table, inside the image -- {1,-1},{2,0},{1,1},{0,2},{-1,1},{-2,0},{-1,-1},{0,-2}
    imm_any = struct.unpack_from("<I", img, any_ + 2)[0]
    imm_sea = struct.unpack_from("<I", img, sea + 5)[0]
    assert base <= imm_any < base + size and base <= imm_sea < base + size
    table = struct.pack("<16i", 1, -1, 2, 0, 1, 1, 0, 2, -1, 1, -2, 0, -1, -1, 0, -2)
    assert img[imm_any - base:imm_any - base + 64] == table and img[imm_sea - base:imm_sea - base + 64] == table
    assert img[veh + 7:veh + 11] == struct.pack("<I", imm_any), "zoc_veh loads the same table into ebx"
    # zoc_move: its one direct call besides mapsq is zoc_sea
    sea_calls = [move + i for i in range(0xC0) if _call_target(img, move + i) == sea]
    assert len(sea_calls) == 1, "zoc_move calls zoc_sea once"
    # order_veh's ZOC gate calls zoc_move twice in a row (veh_action.cpp: zoc_move(veh) && zoc_move(tgt))
    gate = _const(src, "kSiteZocMoveGate")
    order_veh = _const(src, "kOrderVeh")
    assert order_veh < gate < order_veh + 0x3000
    assert _call_target(img, gate) == move
    assert any(_call_target(img, gate + i) == move for i in range(5, 0x40)), "the second zoc_move call of the gate"
    # mod_enemy_veh's skip test calls zoc_any (veh_turn.cpp:109); the pinned build's mod_enemy_veh is +0xE91E0 (5.6.1: +0xE17E0;
    # 5.6: +0xE12A0; thinker_symbols.py's join of patch_setup's immediates with patch.cpp names it; its head
    # `57 31 FF 56 53 83 EC 10` is 5.5's)
    enemy_veh = 0xE91E0
    assert img[enemy_veh:enemy_veh + 8] == bytes.fromhex("5731ff565383ec10"), "mod_enemy_veh's head"
    assert any(_call_target(img, enemy_veh + i) == any_ for i in range(0x200)), "mod_enemy_veh -> zoc_any"


def test_thinker_zoc_callers_match_the_source(thinker):
    # completeness (audit 2026-10-30): the caller COUNT of each port equals its call sites in Thinker's source, so a
    # compiler clone (.constprop / .isra) or an inlined copy of a zoc_* body that would bypass the detour shows up
    # here as a missing call. Source (v5.6): zoc_any 7 (gameturn.cpp 1885, path.cpp 86, veh.cpp 1403, veh_action.cpp
    # 3220, veh_turn.cpp 109/275/361), zoc_veh 3 (veh_action.cpp 3071/3275, veh_turn.cpp 394), zoc_sea 2
    # (faction_event.cpp 1272 -- new in 5.6 -- and zoc_move), zoc_move 5 (move.cpp 2368, veh_action.cpp 967 -- new in
    # 5.6, action_airdrop -- and 2093/2094, veh_combat.cpp 1976). The entry detours cover the new callers too.
    # 5.6.2 (Thinker ports the route finder, path.cpp): zoc_veh 4 (Path_sensors, path.cpp 799, is new) and zoc_move 7
    # in the source (Path_move, path.cpp 521 and 549, are new). The compiler inlined those two zoc_move calls: the
    # DLL has 5 calls to zoc_move, as before, and 4 to zoc_sea -- the two more are the inlined copies, each still a
    # call to zoc_sea itself (measured below: both lie between zoc_sea and zoc_move, inside Path_move, the function
    # patch_setup writes at engine 0x4CB36C). zoc_move has no detour of its own; the one on zoc_sea's entry covers them.
    src = _src("thinkeraivis.cpp")
    img = thinker["img"]
    lo, hi = thinker["text"]
    want = {_const(src, "kModZocAny"): 7, _const(src, "kModZocVeh"): 4, _const(src, "kModZocSea"): 4, _const(src, "kModZocMove"): 5}
    callers = {f: [] for f in want}
    for m in re.finditer(rb"\xe8", img[lo:hi]):
        site = lo + m.start()
        t = _call_target(img, site)
        if t in callers:
            callers[t].append(site)
    got = {hex(f): len(c) for f, c in callers.items()}
    assert {f: len(c) for f, c in callers.items()} == want, f"caller counts {got} != source"

    def installed_at(engine_site: int) -> int:        # patch_setup: mov [esp+4], <function> ; mov [esp], <engine site>
        hits = [m.start() for m in re.finditer(re.escape(b"\xc7\x04\x24" + struct.pack("<I", engine_site)), img[lo:hi])]
        assert len(hits) == 1, (hex(engine_site), hits)
        at = lo + hits[0]
        assert img[at - 8:at - 4] == b"\xc7\x44\x24\x04", hex(at)
        return struct.unpack_from("<I", img, at - 4)[0] - thinker["base"]

    any_, veh, sea, move = (_const(src, k) for k in ("kModZocAny", "kModZocVeh", "kModZocSea", "kModZocMove"))
    path_move, path_sensors = installed_at(0x4CB36C), installed_at(0x4EC9F5)      # action_go_to, base_connect
    assert veh < path_sensors < sea < path_move < move, "the order the measurement below leans on"
    assert sorted(c for c in callers[sea] if path_move < c < move) == sorted(callers[sea])[1:3], \
        "the two inlined zoc_move copies of Path_move call zoc_sea itself"
    assert [c for c in callers[sea] if move < c < move + 0xC0] == sorted(callers[sea])[3:], "zoc_move's own call"
    assert not [c for c in callers[move] if path_move < c < move], "Path_move holds no call to zoc_move: both were inlined"
    assert len([c for c in callers[veh] if path_sensors < c < sea]) == 1, "Path_sensors' one zoc_veh call"


# ---- source shape -------------------------------------------------------------------------------------------------

def test_exemption_is_hidden_kind_and_unseen_and_one_rule():
    """Unseen by the mover and hidden -- hidden-kind, or (LV's one stack definition, owner 2026-12-07 F, riding bit 9)
    the cargo of a hidden-kind carrier -- and then EITHER rule: the owner rule (the unit's owner is human; the AI
    checkbox) or the mover rule (the mover is human; always on, owner 2026-12-06)."""
    src = _src("aivis.cpp")
    body = re.search(r"bool ZocExempt\(int i, int f, int rules, const ZocStack& s\)\s*\{(.*?)\n\}", src, re.S).group(1)
    assert "if (((v[kVehVisibility] >> f) & 1) != 0) return false;" in body
    assert "HiddenKind(v) ||" in body and "(rules & kZocStackRule) != 0 && RidesHiddenTransport(i, s.n, s.x, s.y, s.ocean, s.carrier)" in body
    assert "((rules & kZocOwnerRule) && IsHuman(v[kVehFaction])) || (rules & kZocMoverRule) != 0" in body
    rules = re.search(r"int ZocRules\(int f\)\s*\{(.*?)\n\}", src, re.S).group(1)
    assert "if (f <= 0 || f >= 8) return 0;" in rules, "natives (0): vanilla"
    assert "(Enabled() ? kZocOwnerRule : 0) | (IsHuman(f) && v11 ? kZocMoverRule : 0)" in rules
    assert "const bool v11 = HumanZocActive();" in rules and "return r != 0 && v11 ? r | kZocStackRule : r;" in rules, \
        "the stack definition rides bit 9: a 1.0.x host's owner rule counted each unit's own kind"
    # the tile-level ports exempt a stack only when EVERY unit is exempt, never on a base tile, never on an empty answer
    stack = re.search(r"bool StackAllExempt\(int x, int y, int f, const BYTE\* sq, int rules\)\s*\{(.*?)\n\}", src, re.S).group(1)
    assert "& 1) != 0) return false" in stack and "if (s.top < 0) return false" in stack and "if (!ZocExempt(k, f, rules, s)) return false" in stack
    assert "if (k >= s.n || guard++ >= 4096) return false" in stack, "a broken stack link is never exempt"
    assert "kVA_VehAt" in stack, "the engine's own veh_at finds the stack"
    # zoc_sea's port agrees with the tile-level ones on base tiles: a garrison always exerts
    sea = re.search(r"int ZocSeaRule\(int x, int y, int f, int rules\)(.*?)\n\}", src, re.S).group(1)
    assert "(baseTile || !ZocExempt(k, f, rules, s))" in sea and "baseTile = (items & 1) != 0" in sea


def test_every_hook_asks_the_original_first_and_a_zero_stays_zero():
    src = _src("aivis.cpp")
    for kind, tramp in ((0, "g_zocAnyTramp"), (1, "g_zocVehTramp"), (2, "g_zocSeaTramp")):
        assert re.search(rf"return ZocAdjust\({kind}, {tramp}\(x, y, f\), x, y, f\);", src), f"hook kind {kind}"
    adjust = re.search(r"int ZocAdjust\(int kind, int r, int x, int y, int f\)\s*\{(.*?)\n\}", src, re.S).group(1)
    # natives (faction 0) keep the engine's answer (owner 2026-11-27; executed: test_artillery_101_exec.py test_zoc_*);
    # so does every faction while neither rule is in force (ZocRules == 0)
    assert "if (r == 0) return r;" in adjust and "const int rules = ZocRules(f);" in adjust and "if (rules == 0) return r;" in adjust
    # the ports repeat the engine's own tests: owner nibble, pact, units bit (and zoc_sea: same land/sea, sight bit, invisible flag)
    sea = re.search(r"int ZocSeaRule\(int x, int y, int f, int rules\)(.*?)\n\}", src, re.S).group(1)
    assert "kVA_MultiplayerActive" in sea and "kVflagInvisible" in sea and "kVehVisibility] >> f) & 1) return owner + 1" in sea
    assert "< 0x60) != ocean) continue" in sea and "PactWith(f, owner)" in sea
    # installed with trampolines over the pinned prologues, gated by the byte check
    assert "DetourEntryBytes(kVA_ZocAny, sizeof kZocAnyPrologue, &HookZocAny)" in src
    assert "DetourEntryBytes(kVA_ZocVeh, sizeof kZocVehPrologue, &HookZocVeh)" in src
    assert "DetourEntryBytes(kVA_ZocSea, sizeof kZocSeaPrologue, &HookZocSea)" in src
    assert "memcmp(At(kVA_ZocSea), kZocSeaPrologue, sizeof kZocSeaPrologue) == 0" in src


def test_thinker_half_uses_the_same_adjustment():
    src = _src("thinkeraivis.cpp")
    hdr = _src("aivis.h")
    assert "int   AiVisZocAdjust(int kind, int r, int x, int y, int f);" in hdr
    for kind, tramp in ((0, "g_zocAnyTramp"), (1, "g_zocVehTramp"), (2, "g_zocSeaTramp")):
        assert re.search(rf"return AiVisZocAdjust\({kind}, {tramp}\(x, y, f\), x, y, f\);", src), f"Thinker hook kind {kind}"
    # the lengths are the table's (thinker_pin.h): 6 / 6 / 9 on 5.6
    assert "DetourEntryN(g_base + kModZocAny, kModZocAnyLen, &HookThinkerZocAny)" in src
    assert "DetourEntryN(g_base + kModZocVeh, kModZocVehLen, &HookThinkerZocVeh)" in src
    assert "DetourEntryN(g_base + kModZocSea, kModZocSeaLen, &HookThinkerZocSea)" in src
    assert (PS.value("kModZocAnyLen"), PS.value("kModZocVehLen"), PS.value("kModZocSeaLen")) == (6, 6, 9)
    assert "if (ZocPortsLookRight(lo, hi))" in src
    # the residual note no longer lists mod_zoc_sea as left alone (the paragraph runs up to the first FIXED note)
    residual = re.search(r"Left as Thinker has them(.*?)FIXED", src, re.S).group(1)
    assert "mod_zoc_sea" not in residual


# ---- the human-mover rule, the refused move's reveal, the route-finder (owner 2026-12-06) ---------------------------------

SPOT_LOC, REVEAL_SITE, ZOC_PATH = 0x5B5AD0, 0x596AC9, 0x59A370
ZOC_PATH_CALLERS = (0x59A937, 0x59AF1A, 0x59B45F, 0x59B7B1)
PATH_MOVE_ZOC_MOVE = (0x59BEB2, 0x59C0B7)


def test_human_mover_rule_rides_a_new_net_bit():
    """Bit 9 is new: every 1.0.x host sends bit 1 (the always-on path fix) and runs zone of control the old way, so a
    client that read bit 1 for this rule would allow moves its host refuses."""
    src = _src("aivis.cpp")
    assert "constexpr uint32_t kNetBitHumanZoc = 1u << 9;" in src
    assert "bool HumanZocActive() { return NewRuleActive(kNetBitHumanZoc, true, HumanZocInstalled()); }" in src
    assert "bool HumanZocInstalled() { return g_zocOk && (!ThinkerLoaded() || g_thinkerZocOk); }" in src
    mask = re.search(r"uint32_t LocalNetMask\(\)\s*\{(.*?)\n\}", src, re.S).group(1)
    assert "(HumanZocInstalled() ? kNetBitHumanZoc : 0)" in mask, "advertised only where it is installed"
    rules = re.search(r"int ZocRules\(int f\)\s*\{(.*?)\n\}", src, re.S).group(1)
    assert "kNetBitHumanLeaks" not in rules and "HumanLeakFixActive" not in rules, "bit 1 does not carry this rule"
    # the Thinker half reports its three ports, so the bit is advertised under Thinker only when its order_veh is covered
    t = _src("thinkeraivis.cpp")
    assert "AiVisThinkerZocInstalled();" in t
    assert "void AiVisThinkerZocInstalled() { g_thinkerZocOk = true; }" in src


def test_engine_reveal_site_is_the_refusal_loops_spot_loc(image):
    """order_veh's reveal after a zone-of-control refusal: the one spot_loc call in the loop over the target's
    neighbours, after the top unit's sight-bit test. The C++ checks these bytes before it re-points the call."""
    src = _src("aivis.cpp")
    assert _const(src, "kVA_ZocRevealSite") == REVEAL_SITE and _const(src, "kVA_SpotLoc") == SPOT_LOC
    assert _call_target(image, REVEAL_SITE - 0x400000) == SPOT_LOC - 0x400000
    want = re.search(r'BytesAt\(kVA_ZocRevealSite - 0x10, "([0-9A-F ]+)"\)', src).group(1)
    o = REVEAL_SITE - 0x10 - 0x400000
    assert image[o:o + 16] == bytes.fromhex(want), "the sight-bit test and the three pushes before the call"
    # the only other spot_loc call in order_veh (0x5947C0..) is not this loop's
    others = [a for a in range(0x5947C0 - 0x400000, 0x599C00 - 0x400000) if _call_target(image, a) == SPOT_LOC - 0x400000]
    assert REVEAL_SITE - 0x400000 in others and len(others) == 2
    assert "RetargetOk(kVA_ZocRevealSite, &WrapZocRevealSpot)" in src
    wrap = re.search(r"void __cdecl WrapZocRevealSpot\(int x, int y, int f\)\s*\{(.*?)\n\}", src, re.S).group(1)
    assert "if (!ZocRevealSkips(x, y, f)) g_zocRevealNext(x, y, f);" in wrap
    skip = re.search(r"bool ZocRevealSkips\(int x, int y, int f\)\s*\{(.*?)\n\}", src, re.S).group(1)
    assert "ZocRules(f)" in skip and "StackAllExempt(x, y, f, sq, rules)" in skip, "the same rule as the primitives"


def test_route_finder_zoc_path_is_detoured_and_path_move_inherits(image):
    src = _src("aivis.cpp")
    assert _const(src, "kVA_ZocPath") == ZOC_PATH
    o = ZOC_PATH - 0x400000
    assert image[o:o + 6] == _bytes_array(src, "kZocPathPrologue") == bytes.fromhex("558bec83ec08")
    for c in ZOC_PATH_CALLERS:
        assert _call_target(image, c - 0x400000) == o, f"Path_find's zoc_path call at {c:#x}"
        assert f"IsCallTo({c:#X}, kVA_ZocPath)".replace("0X", "0x") in src
    # RET 0xC with ecx never read before it is written: a __stdcall hook stands in for the thiscall
    assert image[0x59A519 - 0x400000:0x59A519 - 0x400000 + 3] == bytes.fromhex("c20c00")
    assert image[0x59A37B - 0x400000:0x59A37B - 0x400000 + 3] == bytes.fromhex("8b4d08"), "mov ecx,[ebp+8] before any ecx read"
    assert "int __stdcall HookZocPath(int x, int y, int f)" in src
    # its AI branch: pact OR vendetta neighbours never count (test [diplo], 0x11); the port repeats it
    assert image[0x59A496 - 0x400000:0x59A496 - 0x400000 + 8] == bytes.fromhex("f60485f8c9960011")
    rule = re.search(r"int ZocPathRule\(int x, int y, int f\)(.*?)\n\}", src, re.S).group(1)
    assert "(Diplo(f, owner) & 0x11) != 0" in rule and "StackAllExempt(nx, ny, f, sq, kZocOwnerRule | kZocStackRule)" in rule
    adj = re.search(r"int ZocPathAdjust\(int r, int x, int y, int f\)\s*\{(.*?)\n\}", src, re.S).group(1)
    assert "if (r == 0 || f <= 0 || f >= 8 || IsHuman(f) || !Enabled() ||" in adj, "a human's route: the engine's"
    assert "!NewRuleActive(kNetBitZocPath, g_local != 0, ZocPathInstalled())) return r;" in adj, "R1: its own bit 10"
    # A2: bit 10 only with bit 9; under Thinker only Thinker's own Path_zoc_path detour counts (retarget package 1)
    assert "bool ZocPathInstalled() { return (ThinkerLoaded() ? g_thinkerZocPathOk : g_zocPathOk) && HumanZocInstalled(); }" \
        in src, "A2: bit 10 only with bit 9"
    # the engine's detour is never written under Thinker (its callers, in the engine's Path_find, never run there)
    assert "if (!thinker && memcmp(At(kVA_ZocPath), kZocPathPrologue, sizeof kZocPathPrologue) == 0 &&" in src
    mask = src[src.index("uint32_t LocalNetMask()"):]
    assert "(g_local && ZocPathInstalled() && family ? kNetBitZocPath : 0)" in mask[:mask.index("\n}")]
    # Path::move's greedy fallback calls the engine's zoc_move -> zoc_sea (detoured): it inherits both rules
    for c in PATH_MOVE_ZOC_MOVE:
        assert _call_target(image, c - 0x400000) == ZOC_MOVE - 0x400000


def test_thinker_reveal_site_is_its_refusal_loops_spot_loc(thinker):
    src = _src("thinkeraivis.cpp")
    img = thinker["img"]
    site, spot, ov = _const(src, "kSiteZocReveal"), _const(src, "kSpotLoc"), _const(src, "kOrderVeh")
    assert ov < site < ov + 0x6000
    assert _call_target(img, site) == spot
    assert img[spot] == 0x55, "Thinker's spot_loc opens push ebp"
    # the loop's sight-bit read (movzx edx, byte [ecx+0x27] ; bt edx, eax ; jb ..) right before the argument stores
    assert bytes.fromhex("0fb65127") in img[site - 0x20:site] and bytes.fromhex("0fa3c2") in img[site - 0x20:site]
    assert "IsCallTo(g_base + kSiteZocReveal, g_base + kSpotLoc)" in src
    assert "Retarget(g_base + kSiteZocReveal, &WrapThinkerZocReveal)" in src
    wrap = re.search(r"void __cdecl WrapThinkerZocReveal\(int x, int y, int f\)\s*\{(.*?)\n\}", src, re.S).group(1)
    assert "if (!AiVisZocRevealSkips(x, y, f)) g_spotLocNext(x, y, f);" in wrap


# ---- owner 2026-12-06 round 2: R1 bit 10, R2 the fight's own offset tables, R3 the failed-move reveal, R4 quick_zoc ---
ROLL_SITE, QUICK_ZOC, QZ_CALLERS = 0x59793F, 0x593830, (0x5969B7, 0x5969D2)


def test_route_finder_bit_10_is_its_own_and_nested_under_the_checkbox():
    src = _src("aivis.cpp")
    assert re.search(r"constexpr uint32_t kNetBitZocPath\s*=\s*1u << 10;", src)
    mask = re.search(r"uint32_t LocalNetMask\(\)\s*\{(.*?)\n\}", src, re.S).group(1)
    assert "(g_local && ZocPathInstalled() && family ? kNetBitZocPath : 0)" in mask
    assert "(HumanZocInstalled() ? kNetBitHumanZoc : 0)" in mask, "bit 9 stays independent of the route-finder hook"


def test_the_ask_target_tables_are_the_engines_and_thinkers(image, thinker, thinker_clone):
    """R2: the marked fight's target is read from the engine's own TableOffset / BaseOffset -- the tables battle_fight
    loads (its four `mov edx,[edi*4+table]`) -- and Thinker's mod_battle_fight carries equal copies, entry for entry."""
    src = _src("aivis.cpp")
    for va, hexs in ((0x506A70, "8B 14 BD BC EF 66 00"), (0x506A79, "8B 14 BD 50 EF 66 00"),
                     (0x506AB8, "8B 14 BD 40 F4 66 00"), (0x506AC1, "8B 14 BD 74 EF 66 00")):
        assert image[va - 0x400000:va - 0x400000 + 7] == bytes.fromhex(hexs), hex(va)
        assert f'BytesAt(0x{va:X}, "{hexs}")' in src
    tx = struct.unpack_from("<289i", image, 0x66EFBC - 0x400000)
    ty = struct.unpack_from("<289i", image, 0x66F440 - 0x400000)
    src_h = (Path(__file__).resolve().parents[2] / "refs" / "thinker" / "src" / "path.h").read_text(encoding="utf-8")

    def table(name):
        return tuple(int(v) for v in re.findall(r"-?\d+", re.search(name + r"\[\] = \{(.*?)\};", src_h, re.S).group(1)))
    assert tx == table("TableOffsetX") and ty == table("TableOffsetY")
    assert struct.unpack_from("<9i", image, 0x66EF50 - 0x400000) == table("BaseOffsetX")
    assert struct.unpack_from("<9i", image, 0x66EF74 - 0x400000) == table("BaseOffsetY")
    assert thinker["img"].count(struct.pack("<289i", *tx)) >= 1 and thinker["img"].count(struct.pack("<289i", *ty)) >= 1, \
        "thinker.dll holds the same tables"
    for name in ("aivis.cpp", "thinkeraivis.cpp"):
        assert "AskTablesOk()" in _src(name), name


def test_engine_failed_move_reveal_site(image):
    """R3: order_veh's second spot_loc call -- the loop over the target's 8 BaseOffset neighbours after a failed
    partial-move roll; its witness bytes, and the re-point to WrapRollRevealSpot (engine only, any rule state)."""
    src = _src("aivis.cpp")
    assert _const(src, "kVA_RollRevealSite") == ROLL_SITE
    o = ROLL_SITE - 0x400000
    assert _call_target(image, o) == SPOT_LOC - 0x400000
    for va, hexs in ((0x5978FB, "8B 86 50 EF 66 00"), (0x59791F, "8B 8E 74 EF 66 00"), (ROLL_SITE - 6, "8B 55 10 52 51 50"),
                     (0x59794D, "83 C6 04 83 FE 20 7C A6")):
        assert image[va - 0x400000:va - 0x400000 + len(bytes.fromhex(hexs))] == bytes.fromhex(hexs), hex(va)
    assert "RetargetOk(kVA_RollRevealSite, &WrapRollRevealSpot)" in src
    skip = re.search(r"bool RollRevealSkips\(int x, int y, int f\)\s*\{(.*?)\n\}", src, re.S).group(1)
    assert "IsHuman(f)" in skip and "StackAllExempt(x, y, f, sq, kZocMoverRule | kZocStackRule)" in skip
    wrap = re.search(r"void __cdecl WrapRollRevealSpot\(int x, int y, int f\)\s*\{(.*?)\n\}", src, re.S).group(1)
    assert "if (RollRevealSkips(x, y, f)) SpotLocSquare(x, y, f);" in wrap, "a skip still explores the square (A)"
    assert "ZocRules" not in skip and "NewRuleActive" not in skip, "local to the mover's machine: no bit"


def test_thinker_failed_move_reveal_site(thinker):
    src = _src("thinkeraivis.cpp")
    img = thinker["img"]
    site, spot, ov, zoc = (_const(src, k) for k in ("kSiteRollReveal", "kSpotLoc", "kOrderVeh", "kSiteZocReveal"))
    assert ov < site < ov + 0x6000 and site != zoc
    assert _call_target(img, site) == spot
    assert "if (AiVisRollRevealSkips(x, y, f)) AiVisRollRevealSquare(x, y, f);" in src


def test_quick_zoc_detour(image, thinker_clone):
    """R4: quick_zoc's 6-byte prologue and the engine order_veh's two calls; Thinker's order_veh calls the engine's
    quick_zoc through its address and patches nothing there, so one entry detour serves both halves."""
    src = _src("aivis.cpp")
    assert _const(src, "kVA_QuickZoc") == QUICK_ZOC
    o = QUICK_ZOC - 0x400000
    assert image[o:o + 6] == _bytes_array(src, "kQuickZocPrologue") == bytes.fromhex("558bec83ec10")
    for c in QZ_CALLERS:
        assert _call_target(image, c - 0x400000) == o, hex(c)
        assert f"IsCallTo({c:#X}, kVA_QuickZoc)".replace("0X", "0x") in src
    thinker_src = Path(__file__).resolve().parents[2] / "refs" / "thinker" / "src"
    if (thinker_src / "engine.cpp").exists():
        assert "quick_zoc = (Fquick_zoc)0x593830;" in (thinker_src / "engine.cpp").read_text(encoding="utf-8")
        assert "0x593830" not in (thinker_src / "patch.cpp").read_text(encoding="utf-8")


def test_airdrop_l1_fallback_shape():
    """L1: hide only the target's units bit, for one silent check BEFORE any diversion (owner 2026-12-11), never with a
    base on the target, only on bit 11; the flags back before any message; the drop spent with VSTATE_MADE_AIRDROP
    where no neighbour takes the unit; the flags put back after the (modal) popup."""
    src = _src("aivis.cpp")
    body = re.search(r"int __cdecl WrapActionAirdrop\(int veh, int tx, int ty, int flags\)\s*\{(.*?)\n\}", src, re.S).group(1)
    l1 = body[body.index("// L1 (owner 2026-12-06/07/11"):]
    assert "const bool l1 = inRange && IsHuman(f) && (*reinterpret_cast<const uint32_t*>(tsq + 8) & 1) == 0 &&" in l1
    assert "AirdropFallbackActive();" in l1
    assert l1.count("UnitsBitHidden") == 1, "the bit is hidden for the one silent check only (owner 2026-12-07, B)"
    assert "{ UnitsBitHidden h(sq); empty = g_airdropNext(veh, tx, ty, flags & ~3); }" in l1
    assert l1.count("g_airdropNext(") == 2 and l1.rstrip().endswith("return g_airdropNext(veh, tx, ty, flags);"), \
        "the engine is never re-run with the bit hidden: the one other call is the function's own fall-through"
    hidden = l1.index("UnitsBitHidden")
    assert hidden < l1.index("= flags;") < l1.index("ShowDropRefusal("), "the flags back before the message"
    assert l1.index("ShowDropRefusal(") < l1.index("for (int d = 0; inRange && d < 8; ++d)"), "the refusal before diverting"
    spend = l1[l1.index("// L1, no square next to the target took"):]
    assert spend.index("kStateMadeAirdrop") < spend.index("kVA_VehSkip") < spend.index("kVA_DrawTile") < spend.index("kAirdropAbortLabel")
    assert spend.index("kAirdropAbortLabel") < spend.rindex("= flags;")
    fb = re.search(r"bool AirdropFallbackActive\(\) \{(.*?)\}", src).group(1)
    assert "AirdropActive() && NewRuleActive(kNetBitAirdropL1, g_airdropOn != 0, g_airdropOk)" in fb, "A1: bit 11 under bit 4"
    assert re.search(r"constexpr uint32_t kNetBitAirdropL1 = 1u << 11;", src)
    mask = src[src.index("uint32_t LocalNetMask()"):]
    assert "(g_airdropOn && g_airdropOk ? kNetBitAirdropL1 : 0)" in mask[:mask.index("\n}")]
    assert _const(src, "kStateMadeAirdrop") == 0x20
    hidden = re.search(r"struct UnitsBitHidden\s*\{(.*?)\n\};", src, re.S).group(1)
    assert "sq[8] &= ~2" in hidden and "sq[8] |= 2" in hidden
    for t in re.findall(r'const char kAirdrop\w*Text\w*\[\]\s*=\s*"([^"]*)"', src):
        assert len(t) <= 96, t            # popup label lines over 96 characters smash the stack



def test_air_drop_refusal_port_matches_the_engines_bytes(image):
    """B: the empty square's refusal is named by a port of action_airdrop's own checks after DROPUNIT; the constants it
    reads are the engine's: NONCOMDROP's weapon test and zoc_move call; the air-defence loop's 25 squares, base bit,
    owners 1..7, vendetta bit, Aerospace Complex (facility 29) and Cloudbase Academy (SecretProjects[35]), and the
    air-superiority stack_check; the ticker's labels and pictures."""
    src = _src("aivis.cpp")
    def at(va, n):
        return image[va - 0x400000:va - 0x400000 + n]
    assert at(0x4CC5C5, 7) == bytes.fromhex("8A1485 8DB89A00".replace(" ", "")), "Units[].weapon (+0x25)"
    assert at(0x4CC5CF, 6) == bytes.fromhex("8A82 68AE9400".replace(" ", "")), "Weapon[] +8 (offense)"
    assert _call_target(image, 0x4CC5E3 - 0x400000) == 0x5C8D40 - 0x400000, "zoc_move"
    assert at(0x4CC8F9, 3) == bytes.fromhex("83F864"), "the loop's 25 squares (0x64 / 4)"
    assert at(0x4CC794, 6) == bytes.fromhex("8B81BCEF6600"), "TableOffsetX"
    assert at(0x4CC811, 5) == bytes.fromhex("83FB080F8D") and at(0x4CC81A, 4) == bytes.fromhex("85DB0F8E"), "owners 1..7"
    assert at(0x4CC882, 7) == bytes.fromhex("8A848ACCD09700"), "Bases[] +0x8C, the facility bits"
    assert at(0x4CC83F, 8) == bytes.fromhex("F6048DF8C9960010"), "DIPLO_VENDETTA"
    assert at(0x4CC86C, 2) == bytes.fromhex("6A1D"), "facility 29, the Aerospace Complex"
    assert at(0x4CC89D, 5) == bytes.fromhex("A1A0659A00"), "SecretProjects[35] (Cloudbase Academy)"
    assert at(0x4CC8CE, 4) == bytes.fromhex("6A046A02"), "stack_check(.., 2, PLAN_AIR_SUPERIORITY 4, ..)"
    assert "for (int i = 0; i < 25; ++i)" in src and "kSpCloudbase = 105 - 70" in src and "kFacAerospace = 29" in src
    assert "const int lowest = ThinkerLoaded() ? 0 : 1;" in src, "the engine counts owners 1..7; Thinker (5.6.1, 5.6.2) 0..7"
    refuse = re.search(r"int EmptyDropRefusal\(int veh, int tx, int ty, int f, int\* baseOut\)\s*\{(.*?)\n\}", src, re.S).group(1)
    assert "++g_zocStatMute;" in refuse and "--g_zocStatMute;" in refuse, "one refused drop, one zone-of-control count"
    assert "if (a == 0 && g_zocStatMute == 0) Stat(f, aivisstats::kZoc);" in src
    for va, text in ((0x687EE8, b"NONCOMDROP"), (0x687F58, b"AIRDEFENSES"), (0x687F48, b"alair_sm.pcx"),
                     (0x687F64, b"air_sm.pcx"), (0x687ED8, b"al_drop_sm.pcx"), (0x687EF4, b"airdp_sm.pcx")):
        assert at(va, len(text)) == text
        assert '"' + text.decode() + '"' in src


@pytest.mark.parametrize("release", ["5.6.1", "5.6.2"])
def test_thinker_action_airdrop_check_pass_is_silent(release):
    """B under Thinker (5.6.1 and the 5.6.2 pin, whose action_airdrop is the same text): the silent check runs Thinker's
    own action_airdrop, which the Unicorn harness cannot run.
    Its source pins what the harness proves for the engine's bytes: with flag bits 0 and 1 clear, every message, number,
    says and treaty question before the execute point is behind `*VehAttackFlags & 1`, and nothing random or written
    (but VehAttackFlags itself) comes before it."""
    path = ROOT / "refs" / "thinker-pr" / ("_v" + release.replace(".", "")) / "src" / "veh_action.cpp"
    if not path.exists():
        pytest.skip(f"Thinker {release}'s source not found at {path}")
    text = path.read_text(encoding="utf-8", errors="replace")
    i = text.index("int __cdecl action_airdrop(int veh_id, int tx, int ty, int flags) {")
    j = text.index("if (!(*VehAttackFlags & 2)) {", i)
    body = text[i:j]
    calls = list(re.finditer(r"\b(NetMsg_pop|parse_says|parse_num|popp|popb|X_pop|break_treaty)\(", body))
    assert len(calls) >= 7, [m.group(0) for m in calls]
    for m in calls:
        cond = body[body.rindex("if (", 0, m.start()):m.start()]
        assert "(*VehAttackFlags & 1)" in cond, (m.group(1), cond)
    for bad in ("game_rand", "random(", "veh_kill", "spot_", "draw_", "synch_"):
        assert bad not in body, bad
    assert body.count("*VehAttackFlags = ") == 1
