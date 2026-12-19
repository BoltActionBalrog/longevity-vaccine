r"""work\scripts\thinker_resolve.py: the offline re-pin resolver for the official thinker.dll.

Ground truth is the two official builds whose offsets were found by hand (thinker_pin_truth.json, parsed from
uimod.dll's sources at master = 5.5 and feat/thinker-5.6-pin = 5.6). The resolver must reproduce BOTH exactly, must
report the groups the owner stood down on 5.6 instead of inventing them, and must fail -- with no table -- when an
anchor turns ambiguous or a second check no longer holds.

The mutation tests below are the antagonistic audit's demonstrations (round 1, 2026-11-25), kept as regressions: each
perturbs ONE thing in an in-memory copy of an official build the way a plausible rebuild could, and requires the
resolver to fail loudly on the site (or, where marked, still find the right one).

Inputs are gitignored (refs\thinker-release\v5.x, refs\thinker-pr\_v5x\src); absent, everything skips (a failure
under LONGEVITY_REQUIRE_E2E). Cost: indexing + resolving one DLL is ~1.6 s, done ONCE per worker for both builds
(session fixture); each mutation test re-indexes one mutated copy in memory (~1.6 s each, a dozen tests, split across
xdist workers by measured cost). They cannot share an index: each mutation changes the bytes the index is built from.
"""
from __future__ import annotations

import json
import re
import os
import struct
from pathlib import Path

import pytest

import thinker_image as TI
import thinker_pin_truth as PT
import thinker_resolve as R

ROOT = Path(__file__).resolve().parents[2]
BUILDS = {"v5.5": "_v55", "v5.6": "_v56", "v5.6.1": "_v561"}
OUT = ROOT / "work" / "thinker-repin"


def _dll(b: str) -> Path:
    return ROOT / "refs" / "thinker-release" / b / "thinker.dll"


def _src(b: str) -> Path:
    return ROOT / "refs" / "thinker-pr" / BUILDS[b] / "src"


def _need(p: Path, what: str) -> None:
    if not p.exists():
        msg = f"{what} not found at {p}"
        if os.environ.get("LONGEVITY_REQUIRE_E2E"):
            pytest.fail(msg + " -- LONGEVITY_REQUIRE_E2E is set, so this is a failure, not a skip.")
        pytest.skip(msg)


@pytest.fixture(scope="session")
def raw() -> dict[str, bytes]:
    for b in BUILDS:
        _need(_dll(b), f"the official thinker.dll {b}")
        _need(_src(b) / "patch.cpp", f"Thinker's {b} source")
    return {b: _dll(b).read_bytes() for b in BUILDS}


@pytest.fixture(scope="session")
def images(raw) -> dict[str, TI.Image]:
    return {b: TI.load_bytes(raw[b], _dll(b)) for b in BUILDS}


@pytest.fixture(scope="session")
def runs(images) -> dict[str, R.Run]:
    # no rulings named: each official build must pick its OWN rulings by MD5
    return {b: R.resolve(_dll(b), _src(b), im=images[b]) for b in BUILDS}


@pytest.fixture(scope="session")
def truth() -> dict:
    return PT.load_fixture()


# ---- reproduction -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("b", BUILDS)
def test_every_site_found_and_checked(runs, b):
    run = runs[b]
    bad = [f"{it.key}: {it.why}" for it in run.items if not it.ok and not it.stood_down]
    assert run.ok and not bad, bad
    assert run.build["rulings"] == b and not run.build["rulings_inherited"]


@pytest.mark.parametrize("b", BUILDS)
def test_reproduces_the_hand_table_exactly(runs, truth, b):
    t = truth["builds"][b]
    assert runs[b].build["md5"] == t["md5"], "the fixture belongs to another DLL"
    assert R.compare(runs[b].table, runs[b].stood_down, t["table"], runs[b]) == []
    # the C++-hard-coded lengths, immediate offsets and replayed instructions are part of what is compared
    assert any(k.startswith("aivis.len.") for k in t["table"]) and any(k.startswith("aivis.replay.") for k in t["table"])


@pytest.mark.parametrize("b", BUILDS)
def test_known_hand_table_mislabels(runs, truth, b):
    """The resolver places the pop-boom and nerve-staple rows by their label AND their y constant (402 / 423); the
    5.5 hand table's `what` text has the two swapped (both rows are mode 'S', so nothing differs at run time); the
    5.6 one was corrected after the resolver reported it. Pinned so a resolver change is noticed."""
    notes = R.label_notes(runs[b].table, truth["builds"][b]["table"])
    if b == "v5.5":                      # master's thinkertext.cpp still has the swap
        assert len(notes) == 2 and all("pop boom" in n and "nerve staple" in n for n in notes), notes
    else:                                # fixed on feat/thinker-5.6-pin (0c77489) after this resolver reported it
        assert notes == [], notes


def test_stood_down_groups_are_reported_not_invented(runs, truth):
    """5.6: fix 1 and leaderfree's Thinker half are owner rulings -- searched, reported, never in the table; every key
    they hold was in the 5.5 hand table and none is in the 5.6 one."""
    six, five = runs["v5.6"], truth["builds"]["v5.5"]["table"]
    downs = set(six.stood_down)
    assert downs and all(k.startswith(("aivis.kReveal", "aivis.StubCombatRevealT", "aivis.len.kRevealSite",
                                       "aivis.replay.kRevealSite", "leaderfree.")) for k in downs), downs
    assert downs <= set(five) and not downs & set(truth["builds"]["v5.6"]["table"])
    assert not downs & set(six.table)
    assert not any(w["bytes"].startswith("83 BD 2C FF FF FF 01") for w in six.table["aivis.BytesAtT"])
    # 5.5: no ruling; only the group uimod wrote for 5.6 (netsync) stands down there, by version, never in its table
    groups = {it.key: it.group for it in runs["v5.5"].items}
    five_down = runs["v5.5"].stood_down
    assert five_down and all(groups[k] == "aivis.netsync" and "written for v5.6 and later" in why
                             for k, why in five_down.items()), five_down
    assert not set(five_down) & set(five) and not set(five_down) & set(runs["v5.5"].table)
    assert not any(groups.get(k) == "aivis.netsync" for k in six.stood_down)


@pytest.mark.parametrize("b", BUILDS)
def test_every_item_names_its_anchor_and_check(runs, b):
    for it in runs[b].items:
        if it.ok:
            assert it.anchor and it.check, it.key


@pytest.mark.parametrize("b", BUILDS)
def test_generated_files_are_current(runs, b):
    """work\\thinker-repin holds the reviewed output; a resolver change that moves a value must regenerate it."""
    js, md = OUT / f"thinker_sites_{b}.json", OUT / f"thinker_sites_{b}.md"
    for p in (js, md, OUT / "thinker_sites_v5.5.json"):
        _need(p, "the reviewed re-pin table")
    assert json.loads(js.read_text(encoding="utf-8")) == json.loads(json.dumps(R.table_doc(runs[b])))
    before = {"v5.6": "v5.5", "v5.6.1": "v5.6"}.get(b)
    prev = json.loads((OUT / f"thinker_sites_{before}.json").read_text(encoding="utf-8")) if before else None
    assert md.read_text(encoding="utf-8") == R.report_md(runs[b], prev)


def test_regenerating_uimods_header_from_the_official_dll_reproduces_it(runs):
    """The staleness guard of the wiring: the official pinned DLL -> the resolver's table -> thinker_pin.h, run end to
    end in memory, gives exactly the header uimod.dll compiles (test_thinker_pin_header.py holds the rest)."""
    import thinker_pin_header as H
    import version as V
    b = "v" + V.THINKER_SUPPORTED_VERSION
    doc = json.loads(json.dumps(R.table_doc(runs[b])))
    assert H.render(doc, H.table_path().name) == H.HEADER.read_text(encoding="utf-8")


def test_fixture_matches_this_checkout():
    """The hand table in THIS checkout's sources equals the fixture entry of the build it pins (version.h)."""
    fx = PT.load_fixture()
    t = PT.parse_tree(ROOT)
    b = PT.pinned_build(t, fx)
    assert b is not None, "the checkout pins a Thinker build the fixture does not know"
    assert t == fx["builds"][b]["table"]


def test_diff_lists_the_changes_in_kind(runs):
    prev = json.loads(json.dumps(R.table_doc(runs["v5.5"])))
    d = "\n".join(R.diff_kind(prev, runs["v5.6"]))
    assert "`aivis.kThinkerAirdropDetourLen`: 6 -> 7" in d
    assert "'ebp-0x128'" in d and "'ebp-0x148'" in d        # the defender word moved in the 5.6 frame
    assert "`aivis.replay.kAskSite`" in d                    # the replayed movzx reads another slot
    assert "`aivis.imm.kThinkerAirdrop`: in 5.5, not in this table" in d
    assert "`leaderfree.kThCall`: in 5.5, not in this table (stood down" in d


# ---- the index ---------------------------------------------------------------------------------------------------
def test_register_flow_on_the_stub_sites(images, truth):
    for b, im in images.items():
        t = truth["builds"][b]["table"]
        for reg in ("ebx", "esi"):
            assert im.reg_kept(t[f"aivis.kStubs.{reg}.witness"], t[f"aivis.kStubs.{reg}.site"], reg) is None
        assert im.reg_kept(t["aivis.kStubs.esi.witness"], t["aivis.kStubs.esi.site"], "eax") is not None


def test_a_function_entry_is_an_unknown_predecessor(images):
    """Audit H3: a function entered only through a patch_setup install (no E8 caller) must not read as 'unreachable'."""
    for b, im in images.items():
        fn = im.installs[0x4CD090]                           # action_arty: installed, no direct caller
        assert fn not in im.calls
        assert im.preds(fn) is None
        x = im.walk(fn, 3)[2]
        assert im.reaching_def(x.addr, "ebx")[1] is not None or im.reaching_def(x.addr, "ebx")[0]


def test_installs_are_paired_through_the_helper_call(images):
    """Audit H4: each install pair comes from ONE helper call's own argument stores; the helper's kind matches."""
    for b, im in images.items():
        assert all(len({f for f, _ in lst}) == 1 for lst in im.install_list.values())
        assert im.install_kind[0x579362] == "call" and im.install_kind[0x5947C0] == "jump"


def test_rulings_follow_the_build(raw, images):
    """Audit B6: an unknown build must NAME the rulings it inherits, and every inherited stand-down is marked."""
    m = _poke(raw["v5.6"], images["v5.6"].text_lo + 0x10, b"\xcc")       # any change: another MD5
    im = TI.load_bytes(m, _dll("v5.6"))
    with pytest.raises(ValueError, match="not a pinned build"):
        R.resolve(_dll("v5.6"), _src("v5.6"), im=im)
    run = R.resolve(_dll("v5.6"), _src("v5.6"), rulings="v5.6", im=im)
    assert run.build["rulings_inherited"] and all(v.startswith("INHERITED") for v in run.stood_down.values())
    with pytest.raises(ValueError, match="unknown rulings"):
        R.resolve(_dll("v5.6"), _src("v5.6"), rulings="v9", im=im)


def test_output_never_touches_another_builds_table(tmp_path, runs):
    """Audit B5 / B8: a table of another MD5 is never overwritten or removed; this build's old table is removed
    BEFORE resolving, so a crash cannot leave it."""
    other = tmp_path / "thinker_sites_v5.6.json"
    other.write_text(json.dumps({"build": {"md5": "0" * 32}}), encoding="utf-8")
    with pytest.raises(ValueError, match="belongs to another build"):
        R.claim(tmp_path, "5.6", runs["v5.6"].build["md5"])
    assert other.exists()
    other.write_text(json.dumps({"build": {"md5": runs["v5.6"].build["md5"]}}), encoding="utf-8")
    R.claim(tmp_path, "5.6", runs["v5.6"].build["md5"])
    assert not other.exists()


# ---- failure: one thing broken at a time, in memory --------------------------------------------------------------
def _poke(raw: bytes, rva: int, new: bytes, old: bytes | None = None) -> bytes:
    import pefile
    p = pefile.PE(data=raw, fast_load=True)
    off = p.get_offset_from_rva(rva)
    if old is not None:
        assert raw[off:off + len(old)] == old, (hex(rva), raw[off:off + len(old)].hex(" "))
    return raw[:off] + new + raw[off + len(new):]


def _move_reloc(raw: bytes, old: int, new: int) -> bytes:
    """Re-point one HIGHLOW relocation entry to another RVA in the same 4 KB page (a rebuild moves relocs with code)."""
    import pefile
    p = pefile.PE(data=raw)
    for blk in p.DIRECTORY_ENTRY_BASERELOC:
        for e in blk.entries:
            if e.rva == old:
                assert new >> 12 == old >> 12
                off = e.struct.get_file_offset()
                return raw[:off] + struct.pack("<H", (3 << 12) | (new & 0xFFF)) + raw[off + 2:]
    raise AssertionError(f"no relocation at {old:#x}")


def _mutated_run(raw: bytes, b: str, src: Path | None = None) -> R.Run:
    return R.resolve(_dll(b), src or _src(b), rulings=b, im=TI.load_bytes(raw, _dll(b)))


def _failed(run: R.Run) -> dict[str, str]:
    return {it.key: it.why for it in run.items if not it.ok and not it.stood_down}


def test_fails_when_at_war_tests_another_bit(raw, truth):
    """The leaf that answers at_war now tests bit 3: the emulated behaviour no longer matches -> no table."""
    aw = truth["builds"]["v5.6"]["table"]["aivis.kAtWar"]
    m = _poke(raw["v5.6"], aw + 0x32, bytes([0xC0, 0xE8, 0x03]), bytes([0xC0, 0xE8, 0x04]))
    run = _mutated_run(m, "v5.6")
    f = _failed(run)
    assert not run.ok and run.table == {} and "aivis.kAtWar" in f and "aivis.kStubs.ebx.site" in f


def test_fails_when_the_vehs_loop_steps_wrong(raw, images, truth):
    """combat_move's artillery loop stepping by 0x30: the register-flow check on the loop fails."""
    im = images["v5.6"]
    w = truth["builds"]["v5.6"]["table"]["aivis.kStubs.ebx.witness"]
    lo, hi = im.func_of(w)
    step = next(x.addr for x in im.func_insns(lo) if x.mnem == "add" and x.ops == "ebx, 0x34")
    m = _poke(raw["v5.6"], step, bytes([0x83, 0xC3, 0x30]), bytes([0x83, 0xC3, 0x34]))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "fn.combat_move" in f and "sizeof(VEH)" in f["fn.combat_move"]


def test_fails_when_a_label_is_ambiguous(raw, images):
    """A second .data array initialised to "N +%d": the label anchor is no longer unique."""
    im = images["v5.5"]
    _, lo, hi = next(s for s in im.sections if s[0] == ".data")
    blank = im.img.find(b"\0" * 16, lo + 0x100, hi)
    m = _poke(raw["v5.5"], blank + 4, b"N +%d\0")
    f = _failed(_mutated_run(m, "v5.5"))
    assert "label.sat_n" in f and "2 matches" in f["label.sat_n"] and "text.kSites" in f


def test_fails_when_an_install_moves(raw, images):
    """patch_setup no longer jumps engine order_veh (0x5947C0) anywhere: the install anchor is gone."""
    im = images["v5.5"]
    a = im.eng_refs[0x5947C0][0]                              # mov byte ptr [0x5947c0], 0xe9
    m = _poke(raw["v5.5"], a + 2, struct.pack("<I", 0x5947D0), struct.pack("<I", 0x5947C0))
    run = _mutated_run(m, "v5.5")
    f = _failed(run)
    assert not run.ok and "fn.order_veh" in f and "aivis.kSiteZocMoveGate" in f


def test_fails_when_the_source_names_another_function(raw, images, tmp_path):
    """The release source must name the function Thinker installs, once: a renamed or a second write fails."""
    text = (_src("v5.6") / "patch.cpp").read_text(encoding="utf-8", errors="replace")
    for bad in (text.replace("write_jump(0x4CC360, (int)action_airdrop)", "write_jump(0x4CC360, (int)action_airdrop_v2)"),
                text.replace("write_jump(0x4CC360, (int)action_airdrop);",
                             "write_jump(0x4CC360, (int)action_airdrop);\n    write_jump(0x4CC360, (int)&alt);")):
        src = tmp_path / str(abs(hash(bad)))
        src.mkdir()
        (src / "patch.cpp").write_text(bad, encoding="utf-8")
        (src / "main.h").write_text((_src("v5.6") / "main.h").read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
        run = R.resolve(_dll("v5.6"), src, rulings="v5.6", im=images["v5.6"])
        f = _failed(run)
        assert not run.ok and "fn.action_airdrop" in f and "patch.cpp" in f["fn.action_airdrop"]


def test_fails_on_a_second_install_at_one_engine_site(raw, images):
    """Audit B1: a second inlined write_jump to engine 0x4CC360 naming another function -> ambiguous, not 'last wins'."""
    im = images["v5.5"]
    pad = im.img.find(b"\x90" * 17, im.text_lo, im.text_hi)
    if pad < 0:
        pytest.skip("no 17-byte nop run to place the decoy in")
    other = 0x40340
    rel = (im.base + other) - (0x4CC360 + 5)
    code = b"\xC6\x05" + struct.pack("<I", 0x4CC360) + b"\xE9" + b"\xC7\x05" + struct.pack("<I", 0x4CC361) + \
        struct.pack("<i", rel)
    f = _failed(_mutated_run(_poke(raw["v5.5"], pad, code), "v5.5"))
    assert "fn.action_airdrop" in f and "different functions" in f["fn.action_airdrop"]


def test_decoy_combat_type_slot_is_not_taken(raw, truth):
    """Audit B2: an earlier call also taking (?, veh_id_atk, [slot]) must not move the combat_type witness."""
    m = raw["v5.6"]
    m = _poke(m, 0xD9A8B, bytes.fromhex("8B 85 10 FF FF FF 89 44 24 08"), bytes.fromhex("C7 85 08 FF FF FF 00 00 00 00"))
    m = _poke(m, 0xD9A95, bytes.fromhex("8B 85 28 FF FF FF"), bytes.fromhex("8B 85 1C FF FF FF"))
    m = _poke(m, 0xD9FB3, struct.pack("<i", 0xD9A8B - (0xD9FB2 + 5)))     # the loop-back jmp now enters the decoy
    run = _mutated_run(m, "v5.6")
    good = truth["builds"]["v5.6"]["table"]["aivis.StubPreAttackT"]
    assert (not run.ok) or run.table["aivis.StubPreAttackT"] == good, run.table.get("aivis.StubPreAttackT")


def test_fails_when_the_ask_site_loads_another_register(raw):
    """Audit H1: `movzx edx` at the ask site: the stub replays `movzx eax` -> fail, never a table."""
    m = _poke(raw["v5.6"], 0xD9FC0, bytes.fromhex("0F B6 95"), bytes.fromhex("0F B6 85"))
    m = _poke(m, 0xD9FC7, bytes.fromhex("89 95"), bytes.fromhex("89 85"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kAskSite" in f


def test_fails_when_a_zoc_immediate_leaves_the_detour(raw, truth):
    """Audit B3: zoc_sea's NearbyTiles immediate moved past the copied bytes -> the head check fails."""
    sea = truth["builds"]["v5.6"]["table"]["aivis.kModZocSea"]
    old = raw["v5.6"]
    import pefile
    off = pefile.PE(data=old, fast_load=True).get_offset_from_rva(sea)
    imm = old[off + 5:off + 9]
    m = _poke(old, sea, bytes.fromhex("55 57 56 53 83 EC 2C BB") + imm, bytes.fromhex("55 57 56 53 BB") + imm + bytes.fromhex("83 EC 2C"))
    m = _move_reloc(m, sea + 5, sea + 8)
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kZocSeaHead" in f


def test_fails_when_a_planner_helper_is_cloned(raw, images, truth):
    """Audit B4: a copy of allow_combat elsewhere (a GCC clone) is a caller path the site list cannot see."""
    t = truth["builds"]["v5.6"]["table"]
    ac = t["aivis.kAllowCombat"]
    lo, hi = images["v5.6"].func_of(ac)
    body = images["v5.6"].img[lo:hi]
    m = _poke(raw["v5.6"], 0x2AE0, body)
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kSitesAllowCombat" in f and "twin" in f["aivis.kSitesAllowCombat"]


def test_fails_on_a_stray_version_string(raw, images):
    """Audit B5: a 'Thinker Mod v5.5' string in the 5.6 DLL: the version no longer agrees with the source."""
    im = images["v5.6"]
    _, lo, hi = next(s for s in im.sections if s[0] == ".rdata")
    blank = im.img.find(b"\0" * 24, lo + 0x40, hi)
    m = _poke(raw["v5.6"], blank + 2, b"Thinker Mod v5.5\0")
    f = _failed(_mutated_run(m, "v5.6"))
    assert "pin.stamp" in f


def test_fails_when_a_cells_address_is_taken(raw, truth):
    """Audit B7: `push &cell` instead of `call [cell]`: the read-only property no longer holds."""
    cell = truth["builds"]["v5.6"]["table"]["aivis.kEnemyMovePtr"]
    m = _poke(raw["v5.6"], 0xE12FD, bytes([0x68]) + struct.pack("<I", 0x71300000 + cell) + b"\x90",
              bytes([0xFF, 0x15]) + struct.pack("<I", 0x71300000 + cell))
    m = _move_reloc(m, 0xE12FF, 0xE12FE)
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kEnemyMovePtr" in f


def test_fails_when_something_jumps_into_a_detour(raw, images, truth):
    """Audit M3: a branch landing inside order_veh's copied bytes makes the 6-byte detour unsafe."""
    im = images["v5.6"]
    ov = truth["builds"]["v5.6"]["table"]["aivis.kOrderVeh"]
    j = next(x.addr for x in im.insns if im.img[x.addr] == 0xE9 and x.size == 5 and not (ov <= x.addr < ov + 0x7000))
    m = _poke(raw["v5.6"], j + 1, struct.pack("<i", (ov + 2) - (j + 5)))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.len.kOrderVeh" in f


def test_fails_when_the_nerve_join_reads_a_block_register(raw, truth):
    """Audit M2: after the join, read ecx (written inside the nerve block) before writing it -> stale on the duel
    path; the liveness check must refuse the join."""
    j = truth["builds"]["v5.6"]["table"]["aivis.kNerveJoin"]
    m = _poke(raw["v5.6"], j + 5, bytes.fromhex("89 CA"), bytes.fromhex("8B 10"))     # mov edx,[eax] -> mov edx,ecx
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kNerveJoin" in f


# ---- round 2 (2026-11-25): the audit's demonstrations, kept as regressions ------------------------------------------
def _redirect_one_caller(raw: bytes, im: TI.Image, fn: int, to: int, skip: int = 0) -> bytes:
    site = im.callers(fn)[skip]
    return _poke(raw, site + 1, struct.pack("<i", to - (site + 5)))


def test_fails_when_a_call_path_bypasses_a_wrapped_helper(raw, images, truth):
    """Round 2 B1: one of non_ally_in_tile's ten call paths no longer reaches it by E8 (a clone, an inlined copy):
    the source census (10 calls outside asserts) no longer matches."""
    im, t = images["v5.6"], truth["builds"]["v5.6"]["table"]
    m = _redirect_one_caller(raw["v5.6"], im, t["aivis.kNonAllyInTile"], t["aivis.kStackSearch"])
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kSitesNonAlly" in f


def test_fails_when_a_call_path_bypasses_a_detoured_port(raw, images, truth):
    """Round 2 B2: the same for an ENTRY-detoured function (zoc_veh): its census no longer matches."""
    im, t = images["v5.6"], truth["builds"]["v5.6"]["table"]
    m = _redirect_one_caller(raw["v5.6"], im, t["aivis.kModZocVeh"], t["aivis.kModZocAny"])
    f = _failed(_mutated_run(m, "v5.6"))
    assert any(k in f for k in ("aivis.kModZocVeh", "aivis.kModZocAny"))


def test_fails_when_the_nerve_join_reads_a_register_written_out_of_line(raw, truth):
    """Round 2 B3: edi is written only in the nerve block's OUT-OF-LINE part; reading it after the join must fail."""
    j = truth["builds"]["v5.6"]["table"]["aivis.kNerveJoin"]
    m = _poke(raw["v5.6"], j + 5, bytes.fromhex("89 FA"), bytes.fromhex("8B 10"))     # mov edx,[eax] -> mov edx,edi
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kNerveJoin" in f


def test_fails_when_a_path_skips_the_nerve_gate(raw, truth):
    """Round 2 B4: the jump that enters the nerve site goes to site + 6 instead -- around the gate."""
    s = truth["builds"]["v5.6"]["table"]["aivis.kNerveSite"]
    m = _poke(raw["v5.6"], 0xDCD74, b"\xE9" + struct.pack("<i", (s + 6) - (0xDCD74 + 5)),
              b"\xE9" + struct.pack("<i", s - (0xDCD74 + 5)))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kNerveJoin" in f and "only through the site" in f["aivis.kNerveJoin"]


def test_fails_when_a_path_skips_the_ask(raw, images, truth):
    """Round 2 B4: some jump in mod_battle_fight_2 lands on the ask's resume point, skipping the ask."""
    im, t = images["v5.6"], truth["builds"]["v5.6"]["table"]
    r = t["aivis.kAskResume"]
    lo, hi = im.func_of(t["aivis.kAskSite"])
    j = next(x.addr for x in im.func_insns(lo) if im.img[x.addr] == 0xE9 and x.size == 5 and x.addr > r + 0x100)
    m = _poke(raw["v5.6"], j + 1, struct.pack("<i", r - (j + 5)))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kAskResume" in f


def test_the_attacker_faction_slot_belongs_to_the_attacker(raw, truth):
    """Round 2 B5: is_human() after the ask site now reads the DEFENDER's faction slot: never reported as the
    attacker's."""
    m = _poke(raw["v5.6"], 0xD9B71, bytes.fromhex("89 85 B4 FE FF FF"), bytes.fromhex("89 BD BC FE FF FF"))
    m = _poke(m, 0xD9FCD, bytes.fromhex("8B 85 B4 FE FF FF"), bytes.fromhex("8B 85 08 FF FF FF"))
    run = _mutated_run(m, "v5.6")
    good = truth["builds"]["v5.6"]["table"]["aivis.StubPreAttackT"]
    assert (not run.ok) or run.table["aivis.StubPreAttackT"] == good, run.table.get("aivis.StubPreAttackT")


def test_fails_on_an_unlisted_text_write(raw, truth):
    """Round 2 B7: one more call through the right-aligned writer cell in the pop painter: an unscaled line."""
    cell = truth["builds"]["v5.6"]["table"]["text.kPtrWriteRightL5"]
    m = _poke(raw["v5.6"], 0x14682, struct.pack("<I", 0x71300000 + cell), bytes.fromhex("58 82 41 71"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "text.kSites" in f


def test_fails_on_an_unexplained_stack_change(raw):
    """Round 2 B9: `sub esp, eax` after a call in action_destroy is not a callee-clean re-balance."""
    m = _poke(raw["v5.6"], 0xD3120, bytes.fromhex("29 C4"), bytes.fromhex("85 C0"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.StubBombardStackCheckT" in f


def test_fails_when_a_wrapped_helper_is_installed_at_an_engine_site(raw, images, truth):
    """Round 2 B6: an inlined write_call of non_ally_in_tile at an engine site is a second, unwrapped entry."""
    im, t = images["v5.6"], truth["builds"]["v5.6"]["table"]
    pad = im.img.find(b"\x90" * 17, im.text_lo, im.text_hi)
    if pad < 0:
        pytest.skip("no 17-byte nop run to place the install in")
    fn, site = t["aivis.kNonAllyInTile"], 0x5A0000
    code = b"\xC6\x05" + struct.pack("<I", site) + b"\xE8" + b"\xC7\x05" + struct.pack("<I", site + 1) + \
        struct.pack("<i", (im.base + fn) - (site + 5))
    f = _failed(_mutated_run(_poke(raw["v5.6"], pad, code), "v5.6"))
    assert "aivis.kSitesNonAlly" in f


def test_a_report_of_another_build_is_not_overwritten(tmp_path, runs):
    """Round 2 C2: the .md is claimed by MD5 too."""
    (tmp_path / "thinker_sites_v5.6.md").write_text("- DLL: `thinker.dll`  MD5 `" + "1" * 32 + "`\n", encoding="utf-8")
    with pytest.raises(ValueError, match="reports another build"):
        R.claim(tmp_path, "5.6", runs["v5.6"].build["md5"])


@pytest.mark.parametrize("b", BUILDS)
def test_derived_values_inherit_from_a_checked_item(runs, b):
    """Round 2 d1-d10: a value with no check of its own must name the item it is read from, and that item (or the
    item IT is read from) carries a real second check."""
    items = {it.key: it for it in runs[b].items if it.ok}
    for it in items.values():
        k = it.key
        seen = set()
        while items[k].check.startswith("derived from "):
            seen.add(k)
            src = items[k].check[len("derived from "):].split(" ")[0]
            assert src in items, f"{it.key}: derived from {src}, which is not a found item"
            k = src
            assert k not in seen, f"{it.key}: a derivation cycle"
        assert items[k].check and not items[k].check.startswith("derived"), it.key


# ---- round 3 (2026-11-25): the audit's demonstrations, kept as regressions ------------------------------------------
_PAD8 = bytes.fromhex("2E 8D B4 26 00 00 00 00")          # an 8-byte `lea esi, cs:[esi]` alignment pad


def _jump_from_pad(raw: bytes, pad: int, to: int) -> bytes:
    return _poke(raw, pad, b"\xE9" + struct.pack("<i", to - (pad + 5)) + b"\x90\x90\x90", _PAD8)


def test_fails_when_a_path_skips_the_reveal(raw, truth):
    """Round 3 B1 (5.5): a jump from dead padding onto the reveal's resume `je`, around the stub."""
    r = truth["builds"]["v5.5"]["table"]["aivis.kRevealResume"]
    f = _failed(_mutated_run(_jump_from_pad(raw["v5.5"], 0xA7977, r), "v5.5"))
    assert "aivis.kRevealResume" in f


def test_fails_when_a_path_enters_the_asked_path_after_the_stub(raw):
    """Round 3 B2: a jump into the ask path just after the replayed movzx and its store (GCC crossjumping)."""
    f = _failed(_mutated_run(_jump_from_pad(raw["v5.6"], 0xD9FB7, 0xD9FCD), "v5.6"))
    assert "aivis.kAskResume" in f


def test_fails_on_a_text_write_through_a_register(raw, truth):
    """Round 3 B3: `mov eax, [writer cell] ; call eax` in the pop painter: an unlisted write the cell count missed."""
    cell = truth["builds"]["v5.6"]["table"]["text.kPtrWriteRightL5"]
    m = _poke(raw["v5.6"], 0x14817, b"\xA1" + struct.pack("<I", 0x71300000 + cell) + b"\xFF\xD0\x90",
              bytes.fromhex("89 D9 FF 15 58 82 41 71"))
    m = _move_reloc(m, 0x1481B, 0x14818)
    f = _failed(_mutated_run(m, "v5.6"))
    assert "text.kSites" in f


def test_fails_on_a_text_write_to_the_engine_address(raw):
    """Round 3 B3: `mov eax, 0x5DD3B0 ; call eax` in the pop painter: a direct engine call, no cell at all."""
    m = _poke(raw["v5.6"], 0x14817, bytes.fromhex("B8 B0 D3 5D 00 FF D0 90"), bytes.fromhex("89 D9 FF 15 58 82 41 71"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "text.kSites" in f


def test_fails_when_a_stub_slot_is_overwritten_before_the_ask(raw):
    """Round 3 B4: a store on a path into the ask site now writes the MapWin-owner slot the stub pushes."""
    m = _poke(raw["v5.6"], 0xD9F99, bytes.fromhex("89 85 E4 FE FF FF"), bytes.fromhex("89 85 0C FF FF FF"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.StubPreAttackT" in f


def test_fails_when_the_census_balances_by_coincidence(raw, images, truth):
    """Round 3 B5: mod_alien_move loses its zoc_veh call while order_veh gains one: the counts still add up, the
    caller set does not."""
    zv = truth["builds"]["v5.6"]["table"]["aivis.kModZocVeh"]
    m = _poke(raw["v5.6"], 0xE00CB, struct.pack("<i", 0x719B0 - (0xE00CA + 5)), struct.pack("<i", zv - (0xE00CA + 5)))
    m = _poke(m, 0xCBF0C, struct.pack("<i", zv - (0xCBF0B + 5)))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kModZocVeh" in f


def test_cli_refuses_a_dll_and_source_of_different_releases(tmp_path, raw):
    """Round 3 B6: the 5.6 DLL with the 5.5 source writes nothing at all (no report under the wrong name)."""
    rc = R.main(["--dll", str(_dll("v5.6")), "--src", str(_src("v5.5")), "--out", str(tmp_path)])
    assert rc == 2 and list(tmp_path.iterdir()) == []


def test_release_lines_drop_debug_blocks():
    """Round 3 B5: a call inside `#ifdef BUILD_DEBUG` is not a release call site."""
    src = ["a();", "#ifdef BUILD_DEBUG", "b();", "#else", "c();", "#endif", "#if 0", "d();", "#endif", "e();"]
    assert R._release_lines(src) == ["a();", "c();", "e();"]


# ---- round 4 (2026-11-25) --------------------------------------------------------------------------------------------
def test_fails_when_the_rescuer_slot_is_overwritten_before_the_message(raw):
    """Round 4 LF1 (5.5): between the message's gate and its call, the veh_fc_id slot the stub pushes is zeroed."""
    m = _poke(raw["v5.5"], 0x811B2, bytes.fromhex("31 C9 89 8D 30 AB FF FF 90 90"),
              bytes.fromhex("31 C9 C7 44 24 0C FF FF FF FF"))
    f = _failed(_mutated_run(m, "v5.5"))
    assert "leaderfree.StubFreedThinker" in f


def test_fails_when_an_airdrop_caller_leaves_its_entry(raw, images, truth):
    """Round 4 AD1: one of action_airdrop's two E8 callers now goes elsewhere: the source census (2) catches it."""
    ad = truth["builds"]["v5.6"]["table"]["aivis.kThinkerAirdrop"]
    m = _redirect_one_caller(raw["v5.6"], images["v5.6"], ad, truth["builds"]["v5.6"]["table"]["aivis.kThinkerVehSkip"])
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kThinkerAirdrop" in f


def test_case_labels_take_their_switch_as_predecessor(images):
    """A switch case label is reached from its table's jmp, not from 'somewhere unknown'."""
    im = images["v5.5"]
    lab, srcs = next(iter(im.case_src.items()))
    assert im.preds(lab) is not None and set(srcs) <= set(im.preds(lab))


# ---- round 5 (2026-11-25) --------------------------------------------------------------------------------------------
def test_fails_when_a_wrapped_helper_takes_a_register_argument(raw):
    """Round 5 X5: stack_search reads x from edx at entry (a GCC-local regparm function): the cdecl wrapper would read
    garbage, so the run must fail."""
    m = _poke(raw["v5.6"], 0x8262C, bytes.fromhex("89 D5 90 90"), bytes.fromhex("8B 6C 24 30"))   # mov ebp, edx
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kSitesStackSearch" in f and "register argument" in f["aivis.kSitesStackSearch"]


def test_fails_on_another_text_writer_in_a_painter(raw):
    """Round 5 X3: a call in the pop painter now goes through the Buffer_write_right_l_3 cell: an unlisted line."""
    m = _poke(raw["v5.6"], 0x1481B, struct.pack("<I", 0x71300000 + 0x118220), struct.pack("<I", 0x71418258))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "text.kSites" in f


def test_fails_when_the_nerve_block_writes_a_frame_slot(raw):
    """Round 5 X6: a store to [ebp-0xd8] inside the gated block: the duel path skips it, so the slot goes stale."""
    m = _poke(raw["v5.6"], 0xDBEB0, bytes.fromhex("89 85 28 FF FF FF"), bytes.fromhex("8B 85 28 FF FF FF"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kNerveJoin" in f


def test_fails_when_the_bombard_parameter_slot_is_modified(raw):
    """Round 5 X4: `inc dword [esp+0x60]` in action_destroy: the slot the bombard stub reads is no longer veh_id."""
    m = _poke(raw["v5.6"], 0xD3534, bytes.fromhex("FF 44 24 60"), bytes.fromhex("8B 44 24 60"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.StubBombardStackCheckT" in f


def test_cli_refusal_leaves_a_consistent_output(tmp_path, raw, images):
    """Round 5 X1: an unpinned DLL run with --rulings writes json + md; the same DLL without --rulings is refused
    BEFORE the output is touched (no json-less 'OK' report)."""
    m = _poke(raw["v5.6"], images["v5.6"].text_lo + 0x10, b"\xcc")
    dll = tmp_path / "dll" / "thinker.dll"
    dll.parent.mkdir()
    dll.write_bytes(m)
    out = tmp_path / "out"
    assert R.main(["--dll", str(dll), "--src", str(_src("v5.6")), "--rulings", "v5.6", "--out", str(out)]) == 0
    before = sorted(p.name for p in out.iterdir())
    assert R.main(["--dll", str(dll), "--src", str(_src("v5.6")), "--out", str(out)]) == 2
    assert sorted(p.name for p in out.iterdir()) == before == ["thinker_sites_v5.6.json", "thinker_sites_v5.6.md"]


# ---- round 6 (2026-11-25) --------------------------------------------------------------------------------------------
def test_fails_when_a_wrapped_helper_gains_a_parameter(raw):
    """Round 6 #1: non_ally_in_tile reads a 4th stack parameter; the 3-argument wrapper would pass garbage."""
    m = _poke(raw["v5.6"], 0x83D82, bytes.fromhex("8B 6C 24 5C"), bytes.fromhex("8B 6C 24 58"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kSitesNonAlly" in f and "parameters" in f["aivis.kSitesNonAlly"]


def test_fails_when_a_detoured_port_gains_a_parameter(raw):
    """Round 6 #1: zoc_veh reads a 4th stack parameter; the 3-argument FZoc hook would pass garbage."""
    m = _poke(raw["v5.6"], 0x9EA93, bytes.fromhex("39 4C 24 4C"), bytes.fromhex("39 4C 24 48"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kModZocVeh" in f


def test_out_of_line_code_belongs_to_its_function(raw):
    """Round 6 #3: action_destroy's veh_id slot is overwritten in an OUT-OF-LINE block (a .cold part) on a path
    into the bombard scan; the frame check must see it."""
    pad = 0x1B0D
    code = bytes.fromhex("89 5C 24 60") + b"\xE9" + struct.pack("<i", 0xD3A60 - (pad + 4 + 5))
    m = _poke(raw["v5.6"], pad, code + b"\x90" * (8 - len(code) % 8 if len(code) % 8 else 0), _PAD8 * 2)
    m = _poke(m, 0xD38F2, struct.pack("<i", pad - (0xD38F0 + 6)), bytes.fromhex("6A 01 00 00"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.StubBombardStackCheckT" in f


def test_claim_refuses_a_report_it_cannot_attribute(tmp_path, runs):
    """Round 6 #5: a report-named file with no MD5 line is not this build's to delete."""
    (tmp_path / "thinker_sites_v5.6.md").write_text("my notes\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no MD5 line"):
        R.claim(tmp_path, "5.6", runs["v5.6"].build["md5"])
    assert (tmp_path / "thinker_sites_v5.6.md").exists()


# ---- round 7 (2026-11-25) --------------------------------------------------------------------------------------------
def test_fails_when_an_order_veh_caller_leaves_its_entry(raw, images, truth):
    """Round 7 B1: action_go_to's call no longer reaches order_veh's entry (a .part split): the caller-FUNCTION census
    (source 3 functions, which survives GCC merging calls inside one) no longer matches."""
    ov = truth["builds"]["v5.6"]["table"]["aivis.kOrderVeh"]
    site = 0xD2763
    assert images["v5.6"].call_target(site) == ov
    m = _poke(raw["v5.6"], site + 1, struct.pack("<i", 0x5B40 - (site + 5)))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kOrderVeh" in f


def test_fails_when_a_painter_draws_through_a_helper(raw, images):
    """Round 7 B2: the pop painter now calls a Thinker function that writes text itself: a line one call away."""
    site = 0x14870
    assert images["v5.6"].insn_at(site).mnem == "call"
    m = _poke(raw["v5.6"], site + 1, struct.pack("<i", 0x6D5E0 - (site + 5)))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "text.kSites" in f


def test_release_lines_keep_unknown_conditionals_whole():
    src = ["#ifdef __GNUC__", "a();", "#else", "b();", "#endif"]
    assert R._release_lines(src) == ["a();", "b();"]


# ---- round 8 (2026-11-25) --------------------------------------------------------------------------------------------
def test_fails_when_a_painter_tail_jumps_to_a_drawing_helper(raw):
    """Round 8 E2: a sibcall (`jmp`) from the pop painter to a Thinker function that writes text."""
    m = _poke(raw["v5.6"], 0x14870, b"\xE9" + struct.pack("<i", 0x6D5E0 - (0x14870 + 5)), bytes.fromhex("E8 CB 12 FF FF"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "text.kSites" in f


def test_fails_when_text_is_drawn_two_calls_away(raw):
    """Round 8 E6: the pop painter calls a helper, which calls a function that writes text."""
    m = _poke(raw["v5.6"], 0x100B, struct.pack("<i", 0x6D5E0 - (0x100A + 5)))
    m = _poke(m, 0x14871, struct.pack("<i", 0x1000 - (0x14870 + 5)), bytes.fromhex("CB 12 FF FF"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "text.kSites" in f


def test_fails_when_a_painter_wraps_text(raw):
    """Round 8 E7: the pop painter calls Buffer_wrap (another engine text writer, from engine.cpp) through its cell."""
    m = _poke(raw["v5.6"], 0x1489E, struct.pack("<I", 0x71300000 + 0x11821C), struct.pack("<I", 0x71418258))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "text.kSites" in f


# ---- round 9 (2026-11-25): minors --------------------------------------------------------------------------------------
def test_debug_calls_are_not_call_sites():
    t = 'a(); debug("%d", zoc_any(x, y, f)); debugw("%d\n", g(h(1)));'
    assert R._strip_debug_calls(t) == 'a(); debug(); debugw();'


def test_release_lines_ifndef_build_debug():
    assert R._release_lines(["#ifndef BUILD_DEBUG", "a();", "#else", "b();", "#endif"]) == ["a();"]
    assert R._release_lines(["#if defined(BUILD_DEBUG) || defined(BUILD_REL)", "a();", "#endif"]) == ["a();"]


def test_claim_touches_nothing_when_it_refuses(tmp_path, runs):
    """Round 9 E7: this build's table plus another build's report: refused, and the table is still there."""
    md5 = runs["v5.6"].build["md5"]
    (tmp_path / "thinker_sites_v5.6.json").write_text(json.dumps({"build": {"md5": md5}}), encoding="utf-8")
    (tmp_path / "thinker_sites_v5.6.md").write_text("MD5 `" + "2" * 32 + "`\n", encoding="utf-8")
    with pytest.raises(ValueError):
        R.claim(tmp_path, "5.6", md5)
    assert (tmp_path / "thinker_sites_v5.6.json").exists()


def test_a_clone_with_other_padding_is_still_a_twin(raw, images, truth):
    """Round 9 E5: allow_combat's code up to its last ret, copied elsewhere with different alignment padding."""
    im, ac = images["v5.6"], truth["builds"]["v5.6"]["table"]["aivis.kAllowCombat"]
    last_ret = max(x.addr + x.size for x in im.func_insns(ac) if x.mnem == "ret")
    body = im.img[ac:last_ret]
    m = _poke(raw["v5.6"], 0x2AE0, body + _PAD8)
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kSitesAllowCombat" in f and "twin" in f["aivis.kSitesAllowCombat"]


# ---- wiring round 1 (2026-11-28): the netsync recipes' audit, kept as regressions ---------------------------------
def _edited_src(tmp_path: Path, b: str, name: str, edit) -> Path:
    """A copy of build b's release source (3.5 MB) with `name` passed through edit(text) -> text."""
    import shutil
    d = tmp_path / "src"
    shutil.copytree(_src(b), d)
    f = d / name
    t = f.read_text(encoding="utf-8", errors="replace")
    t2 = edit(t)
    assert t2 != t, "the edit changed nothing"
    f.write_text(t2, encoding="utf-8")
    return d


def test_w1_the_reveal_cl_is_the_one_reaching_the_store(raw):
    """W1-1: ecx reused for the combat_type test between the shl and the store (cmp [ebp-0xD4],1 -> mov ecx,[..] ;
    dec ecx): the stub would log another register as the defender. cl is checked where the stub reads it."""
    m = _poke(raw["v5.6"], 0xDA69C, bytes.fromhex("8B8D2CFFFFFF49"), bytes.fromhex("83BD2CFFFFFF01"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "at.netRevealStore" in f and "reaching the store" in f["at.netRevealStore"]


def test_w1_resynch_calls_are_the_switchs_only(raw, images, truth, tmp_path):
    """W1-2: a routine NetDaemon_synch call in net_upkeep before its switch (source and binary alike): the table keeps
    the switch's 12 calls, not 13 (uimod reads a synch returning in [first + 6, last + 6] as a resynch)."""
    im = images["v5.6"]
    m = _poke(raw["v5.6"], 0x66976, b"\xFF\x15" + struct.pack("<I", im.base + 0x116584), bytes.fromhex("FF15048E4171"))
    src = _edited_src(tmp_path, "v5.6", "gameturn.cpp", lambda t: t.replace(
        "    NetState->dword_93E8D8 = -1;\n    ++(*NetUpkeepCount);\n    synch_flag = 0;",
        "    NetState->dword_93E8D8 = -1;\n    ++(*NetUpkeepCount);\n    NetDaemon_synch(NetState, 1, 0, 0, 0, 0, 1u, 0x2101);\n"
        "    synch_flag = 0;", 1))
    run = _mutated_run(m, "v5.6", src)
    assert run.ok, _failed(run)
    assert run.table["aivis.kNetResynchCalls"] == truth["builds"]["v5.6"]["table"]["aivis.kNetResynchCalls"]


def test_w1_a_respelled_reveal_is_still_the_reveal(raw, runs, tmp_path):
    """W1-3: the source spells the reveal another way; the binary still has it. It is never Absent: since round 2
    the source census counts any assignment to a visibility, so the same site resolves (Absent needs both sides
    to have none)."""
    src = _edited_src(tmp_path, "v5.6", "veh_combat.cpp", lambda t: t.replace(
        "veh_atk->visibility |= (1 << faction_id_def);", "Vehs[veh_id_atk].visibility |= (1 << faction_id_def);"))
    run = _mutated_run(raw["v5.6"], "v5.6", src)
    assert run.ok and run.table == runs["v5.6"].table


def test_w1_an_extern_c_block_keeps_its_functions(raw, runs, tmp_path):
    """W1-3: mod_battle_fight_2 inside `extern "C" { }`: its body is still its own (the walk treats the block as a
    shell), so nothing changes."""
    def edit(t):
        i = t.index("int __cdecl mod_battle_fight_2(")
        j = t.index("\n}\n", i) + 3
        return t[:i] + 'extern "C" {\n' + t[i:j] + '} // extern "C"\n' + t[j:]
    src = _edited_src(tmp_path, "v5.6", "veh_combat.cpp", edit)
    run = _mutated_run(raw["v5.6"], "v5.6", src)
    assert run.ok and run.table == runs["v5.6"].table


def test_w1_a_renamed_net_upkeep_with_reworded_log_fails(raw, images, tmp_path):
    """W1-4: the function renamed and its log text reworded: 12 cell calls in one function remain, so net_upkeep is
    not Absent -- it fails."""
    st = images["v5.6"].strings_equal(b"Failed GAME checksum - resynch")[0]
    m = _poke(raw["v5.6"], st, b"Failed GAME checksum, resynch!", b"Failed GAME checksum - resynch")
    src = _edited_src(tmp_path, "v5.6", "gameturn.cpp", lambda t: t.replace("void __cdecl net_upkeep() {",
                                                                            "void __cdecl net_upkeep_turn() {"))
    f = _failed(_mutated_run(m, "v5.6", src))
    assert "fn.net_upkeep" in f and "aivis.kNetResynchCalls" in f


def test_w1_a_caller_function_bypassing_an_entry_fails(raw, images):
    """W1-5: one caller function of faction_upkeep stops reaching it while net_upkeep gains a second call (the E8
    count balances): the caller-FUNCTION census fails."""
    im = images["v5.6"]
    def retarget(r, site, to):
        return _poke(r, site + 1, struct.pack("<i", to - (site + 5)))
    m = retarget(raw["v5.6"], 0x65D62, im.call_target(0x65676))
    m = retarget(m, 0x6692C, 0x651F0)
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kThinkerFactionUpkeep" in f and "source function(s)" in f["aivis.kThinkerFactionUpkeep"]


def test_w1_an_aligned_frame_reading_past_its_parameters_fails(raw):
    """W1-6: mod_battle_fight_2 (realigned frame, parameters through ecx) reads an 8th parameter."""
    m = _poke(raw["v5.6"], 0xD99CE, bytes.fromhex("8B491C"), bytes.fromhex("8B4918"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kModBattleFight2" in f and "[ecx+0x1C]" in f["aivis.kModBattleFight2"]


def test_w1_detour_lengths_stay_within_uimods_buffers():
    assert R._pick([5, 6, 9], "x") == 6 and R._pick([5, 17, 9], "x") == 9
    with pytest.raises(R.Fail):
        R._pick([5, 17, 20], "x")


# ---- wiring round 2 (2026-11-28) --------------------------------------------------------------------------------
def test_w2_a_second_visibility_write_fails(raw):
    """W2-F1: another write of a VEH+0x27 byte in mod_battle_fight_2 (an `or [ecx+0x27], al`): a reveal the stub
    would not see. The matched store must be the only one."""
    m = _poke(raw["v5.6"], 0xDDD46, bytes.fromhex("08412790"), bytes.fromhex("0fb67927"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "at.netRevealStore" in f and "only write" in f["at.netRevealStore"]


def test_w2_an_or_form_reveal_with_respelled_source_fails_not_absent(raw, tmp_path):
    """W2-F2: the store as `or [esi+0x27], al` (5.5's form) and the source line spelled through Vehs[]: the reveal
    exists, so it fails instead of going Absent."""
    m = _poke(raw["v5.6"], 0xDA6A9, bytes.fromhex("084627"), bytes.fromhex("884627"))
    src = _edited_src(tmp_path, "v5.6", "veh_combat.cpp", lambda t: t.replace(
        "veh_atk->visibility |= (1 << faction_id_def);", "Vehs[veh_id_atk].visibility |= (1 << faction_id_def);"))
    f = _failed(_mutated_run(m, "v5.6", src))
    assert "at.netRevealStore" in f and "aivis.kNetRevealSite" in f


def test_w2_net_upkeep_through_a_helper_fails_not_absent(raw, images, truth, tmp_path):
    """W2-F3: the resynch calls go through one helper and the log text is reworded; the source still defines
    net_upkeep, so it is not Absent."""
    calls = truth["builds"]["v5.6"]["table"]["aivis.kNetResynchCalls"]
    m = raw["v5.6"]
    for s in calls[:-1]:
        m = _poke(m, s, b"\xE8" + struct.pack("<i", calls[-1] - (s + 5)) + b"\x90")
    st = images["v5.6"].strings_equal(b"Failed GAME checksum - resynch")[0]
    m = _poke(m, st, b"Failed GAME checksum, resynch!", b"Failed GAME checksum - resynch")

    def edit(t):
        i = t.index("void __cdecl net_upkeep() {")
        j = t.index("\nvoid __cdecl mash_planes()", i)
        body = t[i:j].replace("NetDaemon_synch(NetState,", "net_resynch(NetState,").replace(
            "Failed GAME checksum - resynch", "Failed GAME checksum, resynch!")
        helper = ("static void net_resynch(AlphaNet* s, int16_t a, int id, int a4, int a5, char* a6, int d, int16_t a8) {\n"
                  "    NetDaemon_synch(s, a, id, a4, a5, a6, d, a8);\n}\n\n")
        return t[:i] + helper + body + t[j:]
    f = _failed(_mutated_run(m, "v5.6", _edited_src(tmp_path, "v5.6", "gameturn.cpp", edit)))
    assert "fn.net_upkeep" in f and "aivis.kNetResynchCalls" in f


def test_w2_a_jbe_bounds_check_still_finds_the_switch(raw, truth):
    """W2-F5 (a false failure): `jbe table_jmp ; jmp default` instead of `ja default ; jmp [table]`."""
    tbl = raw["v5.6"]
    im = TI.load_bytes(tbl, _dll("v5.6"))
    assert im.insn_at(0x66FFF).mnem == "jmp" and im.insn_at(0x66FF9).ops == "0x674d1"
    old = im.bytes_at(0x66FF9, 0x67010 - 0x66FF9)
    tab = old[0x66FFF - 0x66FF9 + 3:0x66FFF - 0x66FF9 + 7]
    new = (b"\x0F\x86" + struct.pack("<i", 0x67006 - (0x66FF9 + 6)) +          # jbe Ltab
           b"\xE9" + struct.pack("<i", 0x674D1 - (0x66FFF + 5)) + b"\x90\x90" +  # jmp default
           b"\xFF\x24\x9D" + tab + b"\x90\x90\x90")                            # Ltab: jmp [ebx*4 + table]
    m = _poke(tbl, 0x66FF9, new)
    run = _mutated_run(m, "v5.6")
    assert run.ok, _failed(run)
    assert run.table["aivis.kNetResynchCalls"] == truth["builds"]["v5.6"]["table"]["aivis.kNetResynchCalls"]


def test_w2_a_realigned_frames_outgoing_argument_is_not_a_parameter_read(raw, images):
    """W2-F7 (a false failure): mod_battle_fight_2 storing a call's argument at [esp+0x20]."""
    im = images["v5.6"]
    c = R.Ctx(im, _src("v5.6"))
    xs = [x for x in c.body(0xD9990) if x.mnem == "mov" and re.match(r"dword ptr \[esp \+ 0x1[0-9a-f]\], ", x.ops)]
    b = bytearray(im.bytes_at(xs[-1].addr, xs[-1].size))
    assert b[2] == 0x24 and 0x10 <= b[3] < 0x20
    b[3] = 0x20
    run = _mutated_run(_poke(raw["v5.6"], xs[-1].addr, bytes(b)), "v5.6")
    assert run.ok, _failed(run)


def test_w2_file_scope_blocks_belong_to_no_function(tmp_path):
    """W2-F6: a struct with an inline method, an enum and an initializer after a function are not its body."""
    (tmp_path / "a.cpp").write_text(
        "void __cdecl net_upkeep() {\n    NetDaemon_synch(1);\n}\n"
        "struct Synch { void go() { NetDaemon_synch(2); } };\n"
        "enum E { A, B };\nint xs[] = { 1, 2 };\n"
        'extern "C" {\nvoid __cdecl other() { NetDaemon_synch(3); }\n}\n', encoding="utf-8")
    c = R.Ctx(None, tmp_path)
    assert c.source_calls_in("net_upkeep", "NetDaemon_synch") == 1
    assert c.source_calls_in("other", "NetDaemon_synch") == 1


# ---- wiring round 3 (2026-11-28) --------------------------------------------------------------------------------
@pytest.mark.parametrize("new", ["084C1027", "0F114120"])   # or byte [eax+edx+0x27], cl ; movups [ecx+0x20], xmm0
def test_w3_an_indexed_or_wide_visibility_write_fails(raw, new):
    """W3-F1: a second write covering VEH+0x27 through an index register or 16 bytes wide."""
    m = _poke(raw["v5.6"], 0xDDD46, bytes.fromhex(new), bytes.fromhex("0fb67927"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "at.netRevealStore" in f and "only write" in f["at.netRevealStore"]


def _externc_control_turn(t: str) -> str:
    i, j = t.index("void __cdecl control_turn() {"), t.index("\nvoid __cdecl mash_planes()")
    return t[:i] + 'extern "C" {\n' + t[i:j] + "}\n" + t[j:]


def test_w3_an_extern_c_block_is_no_false_failure(raw, runs, tmp_path):
    """W3-F2: control_turn inside `extern "C" { }`: the caller-function census sees it (one source walker)."""
    run = _mutated_run(raw["v5.6"], "v5.6", _edited_src(tmp_path, "v5.6", "gameturn.cpp", _externc_control_turn))
    assert run.ok and run.table == runs["v5.6"].table, _failed(run)


def test_w3_a_bypassing_caller_inside_extern_c_fails(raw, images, tmp_path):
    """W3-F2: control_turn (inside extern "C") stops reaching both entries while net_upkeep gains duplicates."""
    im = images["v5.6"]

    def retarget(r, site, to):
        return _poke(r, site + 1, struct.pack("<i", to - (site + 5)))
    m = retarget(raw["v5.6"], 0x65D62, im.call_target(0x65676))
    m = retarget(m, 0x6692C, 0x651F0)
    m = retarget(m, 0x661DB, im.call_target(0x65676))
    m = retarget(m, 0x66A3C, 0xE1430)
    f = _failed(_mutated_run(m, "v5.6", _edited_src(tmp_path, "v5.6", "gameturn.cpp", _externc_control_turn)))
    assert "aivis.kThinkerFactionUpkeep" in f or "aivis.kThinkerEnemyTurn" in f


def test_w3_a_relocated_byte_in_a_witness_fails(raw):
    """W3-F3: a global load scheduled inside the old-visibility witness: its pointer is rebased in game."""
    m = _poke(raw["v5.6"], 0xDA5E0, b"\x8B\x0D" + struct.pack("<I", 0x7141992C) + b"\x90", bytes.fromhex("80BDABFEFFFF00"))
    m = _move_reloc(m, 0xDA022, 0xDA5E2)
    f = _failed(_mutated_run(m, "v5.6"))
    assert "w.netRevealOldVis" in f and "relocated" in f["w.netRevealOldVis"]


def test_w3_a_relocated_operand_in_the_replayed_bytes_fails(raw):
    """W3-F3: the replayed instruction stores a relocated immediate: the stub's asm would hard-code an address."""
    m = _poke(raw["v5.6"], 0xDA69C, b"\x90" * 3 + bytes.fromhex("C785A0FEFFFF") + struct.pack("<I", 0x7141992C),
              bytes.fromhex("83BD2CFFFFFF01") + bytes.fromhex("8995A0FEFFFF"))
    m = _move_reloc(m, 0xDA022, 0xDA6A5)
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kNetRevealSite" in f and "relocated" in f["aivis.kNetRevealSite"]


def test_w3_a_parameter_read_through_the_saved_frame_pointer_fails(raw):
    """W3-F4: mod_battle_fight_2 reads an 8th parameter through its saved (DRAP) pointer slot."""
    m = _poke(raw["v5.6"], 0xD9DF3, bytes.fromhex("8B45F08B401C"), bytes.fromhex("8B8514FFFFFF"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kModBattleFight2" in f


# ---- wiring round 4 (2026-11-28) --------------------------------------------------------------------------------
def test_w4_a_replayed_load_of_the_stores_pointer_fails(raw):
    """W4 major: `mov edi, [ebp-0xBC] ; mov [edi+0x27], al` at the site: the stub would read the store's unit pointer
    before the first replayed instruction sets it. The registers checked are the matched store's, not a fixed set."""
    m = _poke(raw["v5.6"], 0xDA6A3, bytes.fromhex("8BBD44FFFFFF884727"), bytes.fromhex("8995A0FEFFFF884627"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kNetRevealSite" in f and "edi" in f["aivis.kNetRevealSite"]


def test_w4_a_faction_load_moved_out_of_line_fails(raw):
    """W4-2: the defending faction's load moved elsewhere (jmp out and back): the store witness would shrink to its
    first instruction. It must be one straight run to the store."""
    cave, cl, back = 0xDB98D, 0xDA686, 0xDA68D
    code = bytes.fromhex("0FB68D30FFFFFF") + b"\xE9" + struct.pack("<i", back - (cave + 12)) + b"\x90" * 7
    m = _poke(raw["v5.6"], cave, code)
    m = _poke(m, cl, b"\xE9" + struct.pack("<i", cave - (cl + 5)) + b"\x90\x90", bytes.fromhex("0FB68D30FFFFFF"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "w.netRevealStore" in f


def test_w4_a_reveal_moved_into_a_helper_fails_not_absent(raw, tmp_path):
    """W4-3: the reveal moved into a helper (binary: a call to it; source: reveal_attacker(..)): never Absent."""
    cave, site = 0xF0F10, 0xDA6A3
    m = _poke(raw["v5.6"], cave, bytes.fromhex("8995A0FEFFFF884627C3") + b"\x90" * 9)
    m = _poke(m, site, b"\xE8" + struct.pack("<i", cave - (site + 5)) + b"\x90" * 4, bytes.fromhex("8995A0FEFFFF884627"))

    def ed(t):
        t = t.replace("veh_atk->visibility |= (1 << faction_id_def);", "reveal_attacker(veh_atk, faction_id_def);")
        i = t.index("int __cdecl mod_battle_fight_2(")
        return t[:i] + "static void reveal_attacker(VEH* v, int f) {\n    v->visibility |= (1 << f);\n}\n\n" + t[i:]
    run = _mutated_run(m, "v5.6", _edited_src(tmp_path, "v5.6", "veh_combat.cpp", ed))
    assert not run.ok and "at.netRevealStore" in _failed(run)


# ---- wiring round 5 (2026-11-28) --------------------------------------------------------------------------------
@pytest.mark.parametrize("old,new", [
    ("0FB6792789FA83FF01", "8D79270807" + "90" * 4),   # lea edi, [ecx+0x27] ; or byte [edi], al
    ("0FB67927", "0841F390"),                           # or byte [ecx-0xD], al: +0x27 of the unit before (0x34 apart)
])
def test_w5_a_visibility_write_through_a_field_pointer_or_the_next_unit_fails(raw, old, new):
    m = _poke(raw["v5.6"], 0xDDD46, bytes.fromhex(new), bytes.fromhex(old))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "at.netRevealStore" in f and "only write" in f["at.netRevealStore"]


def test_w5_a_new_function_writing_a_visibility_fails(raw, tmp_path):
    """W5-F2: mod_battle_fight_2 calls a new helper that writes a visibility (a stack reveal): review, not pass."""
    def ed(t):
        t = t.replace("veh_atk->visibility |= (1 << faction_id_def);",
                      "veh_atk->visibility |= (1 << faction_id_def);\n    reveal_stack(veh_id_atk, faction_id_def);")
        i = t.index("int __cdecl mod_battle_fight_2(")
        return t[:i] + "static void reveal_stack(int v, int f) {\n    Vehs[v].visibility |= (1 << f);\n}\n\n" + t[i:]
    f = _failed(_mutated_run(raw["v5.6"], "v5.6", _edited_src(tmp_path, "v5.6", "veh_combat.cpp", ed)))
    assert "at.netRevealStore" in f and "known one" in f["at.netRevealStore"]


def test_w5_a_comment_marker_inside_a_string_is_not_a_comment():
    """W5-F3: `//` inside a string literal swallowed the rest of the line, then the string ran to the next quote."""
    t = 'void f() {\n    log_say("see https://github.com/x", 1);\n    faction_upkeep(1);\n}\n// "\nint g = 1\'000;\n'
    got = R._strip_cpp(t)
    assert "faction_upkeep(1);" in got and 'log_say("", 1);' in got and "1'000" in got and "//" not in got


def test_w5_an_8th_parameter_read_after_a_branch_fails(raw):
    """W5-F5: the saved-pointer reload, a branch, then a read of [eax+0x1C]."""
    m = _poke(raw["v5.6"], 0xD9DF3, bytes.fromhex("8B45F0909090"), bytes.fromhex("8B8514FFFFFF"))
    m = _poke(m, 0xD9DFD, bytes.fromhex("8B781C909090"), bytes.fromhex("8BBD18FFFFFF"))
    assert "aivis.kModBattleFight2" in _failed(_mutated_run(m, "v5.6"))


def test_w5_an_entry_calling_through_ecx_is_not_cdecl(raw):
    """W5-F6: `call dword ptr [ecx+4]` before ecx is written reads a register argument."""
    m = _poke(raw["v5.6"], 0x651FB, bytes.fromhex("FF5104"), bytes.fromhex("891C24"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "aivis.kThinkerFactionUpkeep" in f and "register argument" in f["aivis.kThinkerFactionUpkeep"]


# ---- wiring round 6 (2026-11-28) --------------------------------------------------------------------------------
def test_w6_a_cmov_is_no_full_write(raw):
    """W6-F1: `cmove esi, edi` after the nerve join keeps esi (written inside the skipped block) when ZF=0."""
    m = _poke(raw["v5.6"], 0xDBEDF, bytes.fromhex("89B5C8FEFFFF"), bytes.fromhex("8985C8FEFFFF"))
    m = _poke(m, 0xDBEDC, bytes.fromhex("0F44F7"), bytes.fromhex("0F44C7"))
    assert "aivis.kNerveJoin" in _failed(_mutated_run(m, "v5.6"))


def test_w6_a_call_after_a_label_is_counted(raw, images, tmp_path):
    """W6-F2: a `label:` line before a call made the census take the call for a definition, hiding a bypass."""
    im = images["v5.6"]
    site, to = 0xE0D8F, im.call_target(0x65676)
    m = _poke(raw["v5.6"], site + 1, struct.pack("<i", to - (site + 5)))
    old = "                    action_destroy(veh_id, 0, -1, -1);\n                    return 0;"
    src = _edited_src(tmp_path, "v5.6", "veh_turn.cpp", lambda t: t.replace(old, "                destroy_now:\n" + old, 1))
    assert "fn.action_destroy_entry" in _failed(_mutated_run(m, "v5.6", src))


@pytest.mark.parametrize("new", ["83C1270801" + "90" * 4,       # add ecx, 0x27 ; or [ecx], al
                                 "89CF83C72708079090",          # mov edi, ecx ; add edi, 0x27 ; or [edi], al
                                 "8D7C0127080790" + "9090",     # lea edi, [ecx+eax+0x27] ; or [edi], al
                                 "08904F289500909090"])         # or [eax+0x95284F], dl: Vehs[i].visibility, absolute
def test_w6_a_visibility_write_through_add_or_an_absolute_array_fails(raw, new):
    m = _poke(raw["v5.6"], 0xDDD46, bytes.fromhex(new), bytes.fromhex("0FB6792789FA83FF01"))
    f = _failed(_mutated_run(m, "v5.6"))
    assert "at.netRevealStore" in f and "only write" in f["at.netRevealStore"]


def test_w6_the_sync_group_is_never_absent_on_its_builds(runs):
    """W6-F5: from 5.6 on (GROUP_SINCE) nothing of the netsync group may go Absent: what is not found fails."""
    for it in runs["v5.6"].items:
        if it.group == "aivis.netsync":
            assert it.value is not None or not it.ok, it.key
