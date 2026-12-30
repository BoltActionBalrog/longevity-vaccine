"""thinker_overlap.py: the static Thinker-vs-patches.yaml collision measurement (rebuilt 2026-10-28).

Thinker patches the exe IN MEMORY behind its own byte guards; a failed guard is `exit_fail` and the game never
starts.  These tests pin three things:

  1. The parser reads ALL of the pinned Thinker's (5.6.2) write surface (counts per mechanism).  A count drift means
     either the clone moved off tag v5.6.2 or the parser lost a mechanism -- both need a re-measure, never a silent
     re-pin.  (Which tag refs\thinker must be on is test_thinker_source_pin.py's: a clone on another tag fails THERE,
     by name, before these counts are read as a conflict.)
  2. Thinker's guards are evaluated in ITS order on an image that carries its earlier writes (engine call order):
     the unit-array operand table was generated against the Scient-patched image, so every one of its guards passes
     only after the Scient triples are applied.
  3. The collision set between Thinker and the baked exe.  Every entry is a USER decision
     (memory feedback-thinker-conflicts-user-decides); a new entry here is a new conflict a wave introduced, and the
     pin may change only with the decision recorded next to it.

The bypass pass (which engine bodies no longer run, and what of ours sits in them) is pinned three ways: on three
hand-assembled exes (`syn_*`, `syn2`, `syn3`: milliseconds, no game file -- every rule of the pass has a case there,
so a checkout without the game still tests it), on the two release trees against the real exe, and, for each number
the real-data pins read back from the tool, once more from the bytes and the source text alone (`raw_refs`,
`_jumps_in_source`).  Cost: one bypass run per release tree, module-scoped (~2 s each); one pass over the exe's .text
for `raw_refs`, module-scoped (~0.2 s); everything else is under 0.1 s a test.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(_SCRIPTS))

import thinker_overlap as T  # noqa: E402

# Thinker 5.6.2 (tag v5.6.2 = 2abcff7, re-pinned 2026-12-20): the whole write surface of patch_setup() + the two
# tables. 5.6.1's counts equal 5.6's; the differences below are measured by diffing the parsed writes (kind, address)
# of the 5.6 and 5.6.2 release sources:
#   write_jump  230 -> 242  twelve more engine functions replaced whole, each by a jump over its entry: Console_arty,
#                           Console_end_of_turn, Console_human_turn, Console_new_base, Console_set_view,
#                           Console_update_data, Console_veh_turn, MapWin_focus, MapWin_set_center, PickWin_init,
#                           PickWin_on_button_clicked, reset_territory;
#   write_call  597 -> 615  17 gone (the 7 mod_MapWin_set_center and 9 mod_MapWin_focus call-site wrappers, replaced
#                           by the two whole-function jumps above, and Console_arty_cursor_on's) and 35 new: 32 engine
#                           call sites of the route finder re-pointed at Thinker's own (Path_find 10, Path_init 6,
#                           Path_move 5, Path_sensors 5, Path_continents 3, Path_territory 2, Path_shutdown 1) and
#                           the 3 breakthrough-window sites (NewTechWin_add_fixup 2, NewTechWin_tech_info 1);
#   write_bytes  40 -> 39   the artillery cursor's byte patch (0x4D927F) left with Console_arty's replacement;
#   write_offset 25 -> 26   Paths_atexit_dtor (0x59A1B0);
#   write_word    5 -> 7    the base screen's vtable slot 0x66A3B8 -> Thinker's BaseWin_on_status (the FIRST write of
#                           patch_setup now, ahead of both tables: test_tables_sit_where_patch_setup_applies_them),
#                           and 0x4820C6;
#   write_byte    7 -> 8    0x4820C0 (the pair of 0x4820C6).
# What each of these does to OUR hooks is not a collision of bytes and is not this pin's: the whole-function
# replacements are the bypass pass's (test_562_* below, test_thinker_bypassed_hooks.py). The collision set below is
# unchanged at v5.6.2.
#   (5.6 against 5.5 -- long_jump 4, memcpy 1, memset 8, remove_call 35, write_call 572, write_jump 176: the
#   engine-rewrite wave, the six commlink_attempt retargets, the TRADETECH long_jump and the faction_placement memcpy
#   removed.)
V562_COUNTS = {"direct": 7, "long_jump": 3, "memset": 6, "read_check": 3, "remove_call": 33,
               "scient": 3127, "short_jump": 23, "veh_operand": 4053, "write_byte": 8, "write_bytes": 39,
               "write_call": 615, "write_jump": 242, "write_offset": 26, "write_word": 7}

# The collision set under PRACX + Thinker (reduced_mode), measured 2026-10-28 on the PRACX bake (exe 5a3e20b0):
# (group, site id, class).  FATAL = our bytes fail Thinker's guard (exit_fail at launch); CLOBBER = Thinker's
# write replaces our bytes in memory.  DECISIONS (user, 2026-10-28; ACTION_ITEMS "THINKER" block):
#   dw_scale / menu strip / credits subwin (the 4 FATAL + decoration_blit_redirect): ours, applied by uimod.dll
#     AFTER Thinker (the FATAL four are `exclude_sites` of target pracx_thinker; the CLOBBERed E8 is restored);
#   bw2.setfont_40f8f8 / bw2.l3_415ad8: BOTH -- uimod.dll chains our thunk into Thinker's function;
#   Interlude_exec / GraphicWin_load_pcx pcx_fullscreen: Thinker's (its Ctrl+F4 version label stays).
# This pin is the PRACX bake's view; `test_the_thinker_bake_has_no_fatal_collision` pins the shipped overlay's.
PINNED_COLLISIONS = {
    ("basewin_interior_slice2", "bw2.setfont_40f8f8", "CLOBBER"),
    ("basewin_interior_slice2", "bw2.l3_415ad8", "CLOBBER"),
    ("credits_interlude_scaling", "load_credits_a.subwin", "FATAL"),
    ("credits_interlude_scaling", "Interlude_exec.pcx_fullscreen", "CLOBBER"),
    ("credits_interlude_scaling", "GraphicWin_load_pcx.pcx_fullscreen", "CLOBBER"),
    ("dw_scale", "Caviar.E_imm_618a92", "FATAL"),
    ("menu_strip_scaling", "SetupWin_draw_item.decoration_keyed_scaled", "FATAL"),
    ("menu_strip_scaling", "SetupWin_draw_item.decoration_blit_redirect", "CLOBBER"),
    ("menu_strip_scaling", "SetupWin_draw_item.decoration_soft_update_scaled", "FATAL"),
}

# Thinker guards that fail on the CLEAN PRACX base: Thinker's own `repair_*` write_bytes expect the pre-relocation
# unit-array operand after its own VehPatchData loop has rewritten it (non-default options; not ours).
BASE_FAILS_PIN = {0x52632E, 0x526376, 0x526422, 0x526540}


@pytest.fixture(scope="module")
def thinker_src(thinker_clone) -> Path:
    """The clone, held to the pin by conftest's thinker_clone: a clone on another tag fails there with the pin's
    message, before any count or collision is compared."""
    assert thinker_clone == T.THINKER_SRC
    return thinker_clone


@pytest.fixture(scope="module")
def thinker(thinker_src) -> dict:
    return T.load_thinker(thinker_src)


@pytest.fixture(scope="module")
def base_img(bak_path) -> T.Image:
    return T.clean_exe(bak_path)          # the clean exe by its MD5, as the bypass report's own run reads it


@pytest.fixture(scope="module")
def pracx_real(need_local) -> dict:
    """PRACX's clean DLL beside the game exe, read as the tool reads it (by MD5). No such file: a skip; a file that is
    not the clean one and no clean one beside it: T.GameFileError, which is a failure here too."""
    need_local(T.pracx_dll_path() or T.pracx_dll_candidates()[0], "PRACX's DLL (prax.dll.bak, or prax.dll)")
    return T.load_pracx()


@pytest.fixture(scope="module")
def patched_img(baked_exe) -> T.Image:
    return T.Image(baked_exe)


@pytest.fixture(scope="module")
def ours(patches_path):
    return T.load_sites(patches_path)


@pytest.fixture(scope="module")
def measured(thinker, ours, base_img, patched_img) -> dict:
    sites, caves, _ = ours
    return T.measure(thinker, sites, caves, base_img, patched_img, reduced_mode=True)


# ---------------------------------------------------------------- 1. the parser reads everything

def test_parser_counts_pin_thinker_v562(thinker):
    assert thinker["counts"] == V562_COUNTS, (
        "Thinker write-surface counts changed: the clone moved off tag v5.6.2, or the parser lost a mechanism. "
        "Re-measure with thinker_overlap.py and bring the collision set to the user before re-pinning.")


def test_every_write_bytes_length_and_old_bytes_resolved(thinker):
    for w in thinker["writes"]:
        if w.kind == "write_bytes":
            assert w.old is not None and len(w.old) == w.length, w.text
            assert w.new is not None and len(w.new) == w.length, w.text
        if w.kind == "scient":
            assert w.old and w.new and w.length == 1
        if w.kind == "veh_operand":
            assert w.field_off is not None and w.length == 4


def test_tables_sit_where_patch_setup_applies_them(thinker):
    """Scient's triples go first (line of their loop), then the unit-array operands, then the rest.

    5.6.2 puts ONE write ahead of both tables: the base screen's vtable slot (0x66A3B8, .rdata, under its own
    VirtualProtect) is pointed at Thinker's BaseWin_on_status before the image is opened for the tables. It is no
    table guard's business (no table entry lies in .rdata) and it must stay the only one: any other write ahead of
    the tables would be applied to an image the unit-array guards have not seen."""
    lines = thinker["table_lines"]
    assert lines["scient"] < lines["veh_operand"]
    rest = [w for w in thinker["writes"] if w.kind not in ("scient", "veh_operand")]
    early = [w for w in rest if w.line < lines["veh_operand"]]
    assert [(w.kind, w.addr, w.old, w.target) for w in early] == [
        ("write_word", 0x66A3B8, (0x41DAD0).to_bytes(4, "little"), "(int32_t)BaseWin_on_status")]
    assert early[0].line < lines["scient"]
    assert lines["veh_operand"] < min(w.line for w in rest if w is not early[0])
    order = [w.kind for w in thinker["writes"]]
    assert order[0] == "write_word" and order.index("scient") == 1          # the slot, then Scient's
    assert order.index("scient") < order.index("veh_operand") < order.index("write_word", 1)


# ---------------------------------------------------------------- 2. gating

def test_pracx_gating_and_forced_options(thinker):
    by_addr = {w.addr: w for w in thinker["writes"] if w.kind != "scient"}
    known = T.forced_options(thinker["assigns"], reduced_mode=True)
    assert known == {"smooth_scrolling": False}, "patch_setup forces smooth_scrolling off under PRACX"
    assert T.forced_options(thinker["assigns"], reduced_mode=False) == {}
    # `if (!cf->reduced_mode)`: never under PRACX, always alone
    assert by_addr[0x62D3EC].gating(True, known)[0] == "never"
    assert by_addr[0x62D3EC].gating(False)[0] == "always"
    # `if (cf->smooth_scrolling)`: forced off under PRACX, an option alone (mod_calc_dim in MapWin::draw_map)
    assert by_addr[0x46A5A9].gating(True, known)[0] == "never"
    assert by_addr[0x46A5A9].gating(False) == ("option", ("cf->smooth_scrolling",))
    # mod_gen_map (0x46AB81) was under `if (cf->smooth_scrolling)` through 5.6.1. 5.6.2 moved it inside
    # `if (!cf->reduced_mode)` and widened its own condition to `smooth_scrolling || render_high_detail`: never under
    # PRACX (the outer condition decides, whatever render_high_detail is), an option of the two alone
    assert by_addr[0x46AB81].gating(True, known) == ("never", ("!cf->reduced_mode",))
    assert by_addr[0x46AB81].gating(False) == ("option", ("cf->smooth_scrolling || cf->render_high_detail",))
    # plain writes and one-line `if (!cf->landmarks.x) remove_call(...)` bodies
    assert by_addr[0x4E27F6].gating(True, known) == ("always", ())
    assert by_addr[0x5C88A0].gating(True, known) == ("option", ("!cf->landmarks.jungle",))
    assert by_addr[0x5C88A9].gating(True, known) == ("option", ("!cf->landmarks.crater",))
    assert by_addr[0x414D52].kind == "memset" and by_addr[0x414D52].gating(True, known) == ("always", ())


def test_read_gates_are_recorded(thinker):
    rc = {w.addr: w for w in thinker["writes"] if w.kind == "read_check"}
    assert set(rc) == {0x5AF56D, 0x5AF5B5, 0x462F2E}
    assert rc[0x5AF56D].old == bytes.fromhex("83CB") and rc[0x5AF56D].width == 2


# ---------------------------------------------------------------- 3. the guards, in Thinker's order

def test_guards_pass_on_the_clean_base_in_engine_call_order(measured):
    fails = {b["write"]["addr"] for b in measured["base_fails"]}
    assert fails == BASE_FAILS_PIN, (
        "a Thinker guard fails on the CLEAN PRACX base that did not before: either PRACX's base changed or the "
        "emulation order drifted (the unit-array table is only valid after the Scient triples)")
    for b in measured["base_fails"]:
        assert b["gate"] == "option", b     # every one is a non-default option of Thinker's own


def test_unit_array_guards_need_the_scient_pass_first(thinker, base_img):
    """Measured 2026-10-28: 17 VehPatchData operands sit inside Scient-patched bytes; against the raw exe their
    guards fail, after the Scient triples they pass.  This is the engine-call-order rule in one assertion."""
    raw = base_img.copy()
    veh = [w for w in thinker["writes"] if w.kind == "veh_operand"]
    raw_fails = sum(T.check(w, raw, thinker["skip_verify"], thinker["vehs_def"])[0] == "fail" for w in veh)
    assert raw_fails == 17
    ordered = base_img.copy()
    for w in thinker["writes"]:
        if w.kind == "scient":
            T.apply_write(w, ordered, thinker["vehs_def"])
    assert sum(T.check(w, ordered, thinker["skip_verify"], thinker["vehs_def"])[0] == "fail" for w in veh) == 0


# ---------------------------------------------------------------- 4. the collision set (user decisions)

def test_no_thinker_write_inside_our_caves(measured):
    assert measured["cave_hits"] == []


def test_nothing_overlaps_only_under_thinker_alone(measured):
    """Thinker-alone is not a target; a write gated off under PRACX that overlaps a site of ours is still listed."""
    assert measured["skipped_mode"] == []


def test_collision_set_is_pinned_to_user_decisions(measured):
    got = {(h["site"]["group"], h["site"]["id"], h["class"]) for h in measured["hits"]}
    new = got - PINNED_COLLISIONS
    gone = PINNED_COLLISIONS - got
    assert not new, f"NEW Thinker collisions (a user decision each; do not re-pin without one): {sorted(new)}"
    assert not gone, f"pinned collisions disappeared (re-measure, then re-pin with the user): {sorted(gone)}"
    for h in measured["hits"]:
        assert h["class"] in ("FATAL", "CLOBBER"), h
        assert h["check_base"][0] != "fail", h   # none is pre-existing: all are ours


#: What the SHIPPED overlay (target pracx_thinker) still shares with Thinker: every one a recorded decision.
#: The four excluded sites hold clean bytes on disk, so Thinker's write there is a plain CLOBBER of the base
#: (uimod.dll writes ours on top afterwards); the five others are the CLOBBERs of the PRACX pin.
THINKER_BAKE_HITS = {sid for _, sid, _ in PINNED_COLLISIONS}


@pytest.fixture(scope="module")
def thinker_bake_img(bak_path, patches_path, tmp_path_factory) -> T.Image:
    """The pracx_thinker overlay applied to the clean base (built once per module; ~1 s)."""
    import shutil
    import apply_patches as ap
    tgt = tmp_path_factory.mktemp("thinker_bake") / "terranx.exe"
    shutil.copy2(bak_path, tgt)
    spec = ap.load_targets(patches_path)["pracx_thinker"]
    assert ap.apply_patches(tgt, patches_path, do_apply=True, spec=spec) == 0
    return T.Image(tgt)


def test_the_thinker_bake_has_no_fatal_collision(thinker, ours, base_img, thinker_bake_img):
    """THE launch guarantee: on the bytes a PRACX + Thinker player actually runs, every Thinker guard passes
    (no exit_fail), and the only shared bytes are the decided ones."""
    sites, caves, _ = ours
    m = T.measure(thinker, sites, caves, base_img, thinker_bake_img, reduced_mode=True)
    fatal = [h for h in m["hits"] if h["class"] == "FATAL"]
    assert not fatal, f"the shipped Thinker overlay would exit_fail at launch: {[h['site']['id'] for h in fatal]}"
    assert m["cave_hits"] == []
    assert {h["site"]["id"] for h in m["hits"]} == THINKER_BAKE_HITS
    for h in m["hits"]:
        assert h["class"] == "CLOBBER", h
    assert {b["write"]["addr"] for b in m["base_fails"]} == BASE_FAILS_PIN


def test_report_renders(measured, ours, base_img, patched_img, thinker_clone):
    text = T.render(measured, T.summarize(measured, ours[2]), base_img, patched_img, None, T.THINKER_SRC)
    for g in {g for g, _, _ in PINNED_COLLISIONS}:
        assert f"`{g}`" in text
    assert "decides nothing" in text and "smooth_scrolling=0" in text


# ---------------------------------------------------------------- 5. the bypass pass
#
# A collision is two writers on the same bytes.  A BYPASS has no shared byte: Thinker puts `jmp <its own function>` on
# an engine function's entry (or repoints every caller / the vtable slot), the engine body never runs again, and a
# site of ours INSIDE that body is still on disk, still passes every guard, and silently does nothing.
#
# Under PRACX + Thinker our DLL also puts some of Thinker's redirects back (thinkercompat.cpp kUndo): those calls are
# read from the DLL source and count as live.
#
# Cost: the pass reads the exe's .text once (CodeIndex, ~0.2 s), our side once (load_lv, ~1 s: patches.yaml is
# already parsed for `ours`) and each Thinker tree once (~2 s the first, ~1.3 s the next: function extents are kept
# on the CodeIndex).  All of it is module-scoped; every test below is a lookup in those results.  The two release
# trees are gitignored references (refs/thinker-pr/_v561, _v562): absent, their tests skip (need_local).

V561_SRC = T.ROOT / "refs" / "thinker-pr" / "_v561" / "src"
V562_SRC = T.ROOT / "refs" / "thinker-pr" / "_v562" / "src"

#: Engine functions 5.6.2 replaces that 5.6.1 did not, found by a write of Thinker's own (entry jump, every caller
#: redirected, or the pointer slot repointed).  The first eight hold code of ours (measured 2026-12-20).
NEW_IN_562 = {
    0x41DAD0: ("BaseWin_on_status", "refs_redirected"),       # BaseWinIfaceVtbl[0] repointed
    0x46B1F0: ("MapWin_set_center", "entry_jump"),
    0x4887A0: ("PickWin_init", "entry_jump"),
    0x489BA0: ("PickWin_on_button_clicked", "entry_jump"),
    0x513B90: ("Console_veh_turn", "entry_jump"),
    0x514050: ("Console_human_turn", "entry_jump"),
    0x59A530: ("Path_find", "refs_redirected"),               # all 10 callers write_call-redirected
    0x59BC10: ("Path_move", "refs_redirected"),               # all 5
    0x46B310: ("MapWin_focus", "entry_jump"),
    0x4CF7C0: ("Console_new_base", "entry_jump"),
    0x4D9170: ("Console_arty", "entry_jump"),
    0x511480: ("Console_set_view", "entry_jump"),
    0x513FC0: ("Console_end_of_turn", "entry_jump"),
    0x514880: ("Console_update_data", "entry_jump"),
    0x523DD0: ("reset_territory", "entry_jump"),
    0x59A1C0: ("Paths_atexit_dtor", "refs_redirected"),
    0x59A220: ("Path_init", "refs_redirected"),
    0x59A2D0: ("Path_shutdown", "refs_redirected"),
    0x59C3C0: ("Path_territory", "refs_redirected"),
    0x59C790: ("Path_continents", "refs_redirected"),
    0x59CCA0: ("Path_sensors", "refs_redirected"),
}


def _by_name(b: dict) -> dict:
    return {r["name"]: r for r in b["functions"]}


@pytest.fixture(scope="module")
def code_index(base_img) -> T.CodeIndex:
    return T.CodeIndex(base_img)


@pytest.fixture(scope="module")
def lv(code_index, patches_path) -> dict:
    return T.load_lv(code_index, patches_path)


@pytest.fixture(scope="module")
def bypass_562(need_local, base_img, lv, code_index, pracx_real) -> dict:
    src = need_local(V562_SRC / "patch.cpp", "the Thinker 5.6.2 source (refs/thinker-pr/_v562)").parent
    th = T.load_thinker(src)
    return {**T.bypass(th, src, base_img, lv, code_index, pracx=pracx_real), "_thinker": th}


@pytest.fixture(scope="module")
def bypass_561(need_local, base_img, lv, code_index, pracx_real) -> dict:
    src = need_local(V561_SRC / "patch.cpp", "the Thinker 5.6.1 source (refs/thinker-pr/_v561)").parent
    return T.bypass(T.load_thinker(src), src, base_img, lv, code_index, pracx=pracx_real)


# -- the extent / containment logic, on hand-assembled bytes (no exe, no Thinker tree)

SYN = 0x401000
SYN_CODE = bytes.fromhex(
    "55"                    # 401000 A: push ebp
    "8BEC"                  # 401001    mov ebp, esp
    "83F801"                # 401003    cmp eax, 1
    "7405"                  # 401006    je 40100d
    "E803000000"            # 401008    call 401010 (B)
    "5D"                    # 40100d    pop ebp
    "C3"                    # 40100e    ret
    "CC"                    # 40100f    padding
    "83F801"                # 401010 B: cmp eax, 1
    "7709"                  # 401013    ja 40101e
    "FF248524104000"        # 401015    jmp dword ptr [eax*4 + 0x401024]
    "40C3"                  # 40101c    case 0: inc eax; ret
    "48C3"                  # 40101e    case 1: dec eax; ret
    "CCCCCCCC"              # 401020    padding before the table
    "1C104000" "1E104000"   # 401024    the switch table (two entries, both inside B)
    "CCCCCCCC"              # 40102c    padding
    "E9CBFFFFFF"            # 401030 C: jmp 401000 (a tail jump out)
    "010203"                # 401035    bytes no path reaches, not padding
    "CCCCCCCCCCCCCCCC")     # 401038    padding up to 401040


def test_extent_follows_branches_and_switch_tables_up_to_the_last_reached_byte():
    a = T.function_extent(SYN_CODE, SYN, 0x401000, 0x401010)
    assert (a["start"], a["end"], a["insns"], a["flags"]) == (0x401000, 0x40100F, 7, [])
    assert a["calls"] == [(0x401008, 0x401010)] and (a["gap"], a["gap_other"]) == (1, 0)
    b = T.function_extent(SYN_CODE, SYN, 0x401010, 0x401030)
    assert (b["end"], b["insns"], b["flags"]) == (0x40102C, 7, []), "the switch table is part of the function"
    assert b["tables"] == [(0x401024, 0x40102C)] and (b["gap"], b["gap_other"]) == (4, 0)
    c = T.function_extent(SYN_CODE, SYN, 0x401030, 0x401040)
    assert (c["end"], c["tails"], c["flags"]) == (0x401035, [(0x401030, 0x401000)], [])
    assert (c["gap"], c["gap_other"]) == (11, 3)


def test_extent_says_when_its_bound_is_not_certain():
    """A cap in the wrong place (a "function start" that is not one) must show, never pass as a clean bound."""
    short = T.function_extent(SYN_CODE, SYN, 0x401000, 0x40100D)
    assert "a conditional branch leaves [entry, next known start)" in short["flags"]
    assert "flow runs into the next known function start" in short["flags"]
    assert short["end"] == 0x40100D
    junk = T.function_extent(bytes.fromhex("90" "0F0B" "C3"), SYN, SYN, SYN + 4)      # nop; ud2 ends the flow
    assert (junk["end"], junk["flags"]) == (SYN + 3, [])
    bad = T.function_extent(bytes.fromhex("90" "0FFF" + "FF" * 30), SYN, SYN, SYN + 32)
    assert "undecodable bytes on a reached path" in bad["flags"]
    lost = T.function_extent(bytes.fromhex("FF2485" "00005000" "C3"), SYN, SYN, SYN + 8)   # table outside the image
    assert lost["flags"] == ["a switch table was not resolved"]


def test_containment_rule():
    a = T.function_extent(SYN_CODE, SYN, 0x401000, 0x401010)
    c = T.function_extent(SYN_CODE, SYN, 0x401030, 0x401040)
    assert T.where_in(a, 0x401000, 5) == "entry"
    assert T.where_in(a, 0x400FFE, 5) == "entry", "a site that starts before the function and covers its first byte"
    assert T.where_in(a, 0x400FFB, 5) is None
    assert T.where_in(a, 0x401008, 5) == "inside" and T.where_in(a, 0x40100E) == "inside"
    assert T.where_in(a, 0x40100F) is None, "padding after the last instruction is not the function"
    assert T.where_in(a, 0x401010) is None, "the next function's first byte"
    assert T.where_in(c, 0x401036) == "tail", "unreached non-padding bytes before the next start: flagged, not dropped"
    assert T.where_in(c, 0x401040) is None


def _syn_lv(sites=(), dll=(), code_refs=(), undone=None) -> dict:
    """An `lv` index (T.load_lv's shape) from literal rows."""
    sites = sorted(({"id": i, "group": g, "function": "", "va": va, "length": n, "excluded": False, "thunks": []}
                    for g, i, va, n in sites), key=lambda s: s["va"])
    dll = sorted(({"file": f, "line": ln, "literal": va, "code": f"k = {va:#x};"} for f, ln, va in dll),
                 key=lambda d: d["literal"])
    refs = sorted(({"target": t, "kind": k, "at": at, "owner": "thunk", "thunk": th, "cave": "cave", "used_by": [use]}
                   for th, use, k, at, t in code_refs), key=lambda r: (r["target"], r["at"]))
    return {"sites": sites, "site_vas": [s["va"] for s in sites], "site_by_id": {s["id"]: s for s in sites},
            "dll": dll, "dll_vas": [d["literal"] for d in dll], "code_refs": refs, "ref_targets": [r["target"] for r in refs],
            "undone": dict(undone or {})}


def test_our_code_inside_an_extent_and_at_its_call_sites():
    lv = _syn_lv(sites=[("g", "before", 0x400FF0, 5), ("g", "straddle", 0x400FFE, 5), ("g", "callsite", 0x401008, 5),
                        ("g", "next_fn", 0x401010, 3)],
                 dll=[("x.cpp", 1, 0x40100D), ("x.cpp", 2, 0x40100F), ("x.cpp", 3, 0x401036)],
                 code_refs=[("thunk_a", "callsite", "push", 0xA0C000, 0x40100D), ("thunk_b", "next_fn", "call", 0xA0C010, 0x401010)])
    a = T.function_extent(SYN_CODE, SYN, 0x401000, 0x401010)
    got = T.lv_inside(lv, a)
    assert [(s["id"], s["where"], s["offset"]) for s in got["sites"]] == [("straddle", "entry", -2), ("callsite", "inside", 8)]
    assert [(d["line"], d["where"]) for d in got["dll"]] == [(1, "inside")]
    assert [(r["thunk"], r["where"], r["offset"]) for r in got["code_refs"]] == [("thunk_a", "inside", 0xD)]
    c = T.function_extent(SYN_CODE, SYN, 0x401030, 0x401040)
    assert [(d["line"], d["where"]) for d in T.lv_inside(lv, c)["dll"]] == [(3, "tail")]
    # the call to B at 0x401008 sits in A: our site on it is CALLER code (it still runs) ...
    at = T.lv_at_call_sites(lv, [0x401008], lambda pos: None)
    assert [s["id"] for s in at["sites"]] == ["callsite"]
    assert [(d["line"], d["offset"]) for d in at["dll"]] == [(1, 5)], "a literal naming the call's resume address"
    # ... unless the caller is itself a body that no longer runs
    assert T.lv_at_call_sites(lv, [0x401008], lambda pos: 0x401000) == {"sites": [], "dll": []}


def test_a_call_target_is_a_function_start_only_where_code_stops():
    """`E8 00 00 00 00` inside `mov dword [ebp-0x18], 0` is not a call: its "target" follows live code."""
    code = bytes.fromhex("C745E800000000" "8BC1" "C3" "90" "C20400" "40" "EB05" "40")
    assert not T._starts_after_boundary(code, 7)          # after the mov's immediate
    assert T._starts_after_boundary(code, 10)             # after ret
    assert T._starts_after_boundary(code, 11)             # after padding
    assert T._starts_after_boundary(code, 14)             # after ret 4
    assert not T._starts_after_boundary(code, 15)         # after inc eax
    assert T._starts_after_boundary(code, 17)             # after a short jmp
    assert T._starts_after_boundary(code, 0)


def test_debug_only_code_is_blanked_in_place():
    """Thinker's ports check themselves against the engine in asserts; a release thinker.dll has none of that."""
    text = ("int f() {\n    assert(v == engine_a(x, (y)));\n    if (DEBUG) {\n        if (z) { engine_b(1); }\n    }\n"
            "    return engine_c(2);\n}\n#ifdef BUILD_DEBUG\nengine_d(3);\n#else\nengine_e(4);\n#endif\n")
    out = T._blank_debug_only(text)
    assert len(out) == len(text) and out.count("\n") == text.count("\n")
    assert [n for n in "abcde" if f"engine_{n}" in out] == ["c", "e"]
    assert "return engine_c(2);" in out and out.startswith("int f() {\n    assert(")
    plain = "int g() { return engine_c(2); }\n"
    assert T._blank_debug_only(plain) is plain


# -- the classification, on a synthetic exe and a synthetic Thinker tree (runs in every checkout)

class _SynExe:
    """Just enough of T.Image for CodeIndex and bypass(): a .text and an .rdata, file offset = order of appearance."""

    def __init__(self, text_va: int, text: bytes, rdata_va: int, rdata: bytes):
        from types import SimpleNamespace as NS
        self.base = 0
        self.data = bytearray(text + rdata)
        self._maps = [(text_va, 0, len(text), ".text"), (rdata_va, len(text), len(rdata), ".rdata")]
        self.pe = NS(sections=[NS(Name=name.encode().ljust(8, b"\0"), VirtualAddress=va, Misc_VirtualSize=n,
                                  SizeOfRawData=n, PointerToRawData=off) for va, off, n, name in self._maps])
        self.res = NS(section_for=lambda va: next((name for v, _o, n, name in self._maps if v <= va < v + n), "<none>"))

    def rd(self, va: int, n: int):
        for v, off, size, _name in self._maps:
            if v <= va and va + n <= v + size:
                return bytes(self.data[off + va - v:off + va - v + n])
        return None

    def u16(self, va: int):
        b = self.rd(va, 2)
        return int.from_bytes(b, "little") if b else None


# Above the real .text and below 0x1000000, so no terranx.h symbol can land in it.
F_JUMP, F_ORPHAN, F_ALL, F_PART, F_WRAP, F_SLOT, F_CALLER, F_UNDO, F_CALLER2, SYN_VTBL = (
    0x7F0000, 0x7F0010, 0x7F0020, 0x7F0030, 0x7F0040, 0x7F0050, 0x7F0060, 0x7F0080, 0x7F0090, 0x7F1000)


def _syn_text() -> bytes:
    def call(at: int, to: int) -> bytes:
        return b"\xE8" + ((to - at - 5) & 0xFFFFFFFF).to_bytes(4, "little")
    body = bytes.fromhex("558BEC83C0015DC3")               # push ebp; mov ebp,esp; add eax,1; pop ebp; ret
    fns = {F_JUMP: call(F_JUMP, F_ORPHAN) + b"\xC3",       # the only caller of F_ORPHAN
           F_ORPHAN: bytes.fromhex("9040C3"), F_ALL: body, F_PART: body, F_WRAP: body, F_SLOT: bytes.fromhex("40C3"),
           F_CALLER: b"".join(call(F_CALLER + 5 * i, t) for i, t in enumerate((F_ALL, F_ALL, F_PART, F_PART, F_WRAP, F_JUMP))) + b"\xC3",
           F_UNDO: body, F_CALLER2: call(F_CALLER2, F_UNDO) + b"\xC3"}
    return b"".join(b.ljust(32 if a == F_CALLER else 16, b"\xCC") for a, b in sorted(fns.items()))


SYN_TREE = {
    "engine.cpp": """
fp_void F_JUMP = (fp_void)0x7F0000;
fp_void F_ORPHAN = (fp_void)0x7F0010;
fp_void F_ALL = (fp_void)0x7F0020;
fp_void F_PART = (fp_void)0x7F0030;
fp_void F_WRAP = (fp_void)0x7F0040;
fp_void F_SLOT = (fp_void)0x7F0050;
fp_void F_CALLER = (fp_void)0x7F0060;
fp_void F_UNDO = (fp_void)0x7F0080;
fp_void F_CALLER2 = (fp_void)0x7F0090;
void** const SynVtbl = (void**)0x7F1000;
""",
    # a ported function loses its extern (the name is then Thinker's own function everywhere but engine.cpp)
    "engine.h": """
typedef void (*fp_void)();
//extern fp_void F_JUMP;
extern fp_void F_ORPHAN;
//extern fp_void F_ALL;
extern fp_void F_PART;
extern fp_void F_WRAP;
//extern fp_void F_SLOT;
extern fp_void F_CALLER;
extern fp_void F_UNDO;
extern fp_void F_CALLER2;
extern void** const SynVtbl;
""",
    "mod.cpp": """
void F_JUMP() {
}
void F_ALL() {
    assert(1 == F_PART());
}
void F_SLOT() {
}
void mod_part() {
}
void mod_wrap() {
    F_WRAP();
}
void mod_undo() {
}
""",
    "patch.cpp": """
bool patch_setup(Config* cf) {
    write_jump(0x7F0000, (int)F_JUMP);
    write_call(0x7F0060, (int)F_ALL); // F_CALLER
    write_call(0x7F0065, (int)F_ALL); // F_CALLER
    write_call(0x7F006A, (int)mod_part); // F_CALLER, one of two
    if (cf->wrap_option) {
        write_call(0x7F0074, (int)mod_wrap);
    }
    write_word((int32_t)&SynVtbl[0], 0x7F0050, (int32_t)F_SLOT);
    write_call(0x7F0090, (int)mod_undo); // F_CALLER2: its only caller
    return true;
}
""",
}


SYN_UNDO = {F_CALLER2: {"callee": F_UNDO, "file": "thinkercompat.cpp", "line": 3, "note": "ours draws it"}}


@pytest.fixture(scope="module")
def syn_run(tmp_path_factory):
    """`run(undone)`: the bypass measurement of the synthetic tree, with the given uimod.dll undo table."""
    src = tmp_path_factory.mktemp("syn_thinker")
    for name, text in SYN_TREE.items():
        (src / name).write_text(text, encoding="utf-8")
    exe = _SynExe(F_JUMP, _syn_text(), SYN_VTBL, F_SLOT.to_bytes(4, "little") + bytes(12))
    globals_ = T.parse_pointer_globals(src)
    thinker = {"writes": T.parse_patch_cpp(src / "patch.cpp", globals_), "assigns": [], "globals": globals_}

    def run(undone: dict) -> dict:
        lv = _syn_lv(sites=[("g_all", "in_all", F_ALL + 3, 3), ("g_part", "in_part", F_PART + 3, 3),
                            ("g_wrap", "in_wrap", F_WRAP + 3, 3), ("g_call", "on_call", F_CALLER, 5)],
                     dll=[("hook.cpp", 7, F_ORPHAN + 1), ("hook.cpp", 9, F_SLOT)],
                     code_refs=[("thunk_ret", "in_all", "push", 0xA0C000, F_ALL + 6)], undone=undone)
        return T.bypass(thinker, src, exe, lv, T.CodeIndex(exe))
    return run


@pytest.fixture(scope="module")
def syn_bypass(syn_run) -> dict:
    return syn_run(SYN_UNDO)


def test_slot_write_is_read_as_a_write_to_the_tables_address(tmp_path):
    g = {"SynVtbl": (SYN_VTBL, "engine.cpp", 1)}
    p = tmp_path / "patch.cpp"
    p.write_text("bool patch_setup(Config* cf) {\n    write_word((int32_t)&SynVtbl[2], 0x7F0050, (int32_t)F_SLOT);\n}\n", encoding="utf-8")
    (w,) = T.parse_patch_cpp(p, g)
    assert (w.kind, w.addr, w.old, w.new) == ("write_word", SYN_VTBL + 8, (0x7F0050).to_bytes(4, "little"), None)
    with pytest.raises(SystemExit):           # an unknown table must stop the run, not drop the write
        T.parse_patch_cpp(p, {})


def test_bypass_classifies_every_way_of_replacing_a_function(syn_bypass):
    fn = _by_name(syn_bypass)
    assert set(fn) == {"F_JUMP", "F_ORPHAN", "F_ALL", "F_WRAP", "F_SLOT"}
    assert [p["name"] for p in syn_bypass["partial"]] == ["F_PART", "F_UNDO"]
    # write_jump at the entry: no trampoline, the body is dead whatever else names it
    assert (fn["F_JUMP"]["kind"], fn["F_JUMP"]["wrap"], fn["F_JUMP"]["body"], fn["F_JUMP"]["replacement"]) == (
        "entry_jump", "full replacement", "dead", ["F_JUMP"])
    # its only caller sat in that body: no write of Thinker's names it, it is dead all the same
    assert (fn["F_ORPHAN"]["kind"], fn["F_ORPHAN"]["body"]) == ("orphan", "dead")
    assert "F_JUMP" in fn["F_ORPHAN"]["how"]
    # every caller redirected, and the same-named Thinker function never calls back (its assert is debug-only)
    assert (fn["F_ALL"]["kind"], fn["F_ALL"]["wrap"], fn["F_ALL"]["body"], fn["F_ALL"]["gate"]) == (
        "refs_redirected", "full replacement", "dead", "always")
    assert "2 call site(s) write_call-redirected" in fn["F_ALL"]["how"]
    # the replacement calls the original through the still-declared pointer: our code inside still runs
    assert (fn["F_WRAP"]["wrap"], fn["F_WRAP"]["body"], fn["F_WRAP"]["gate"], fn["F_WRAP"]["gates"]) == (
        "wraps original", "wrapped", "option", ["cf->wrap_option"])
    assert "mod_wrap" in fn["F_WRAP"]["wrap_detail"] and "mod.cpp:12" in fn["F_WRAP"]["wrap_detail"]
    # no caller at all, only a pointer slot -- and our DLL names the entry (a hook or a call: the pass cannot tell)
    assert fn["F_SLOT"]["kind"] == "refs_redirected" and f"{SYN_VTBL:#x}" in fn["F_SLOT"]["how"]
    assert (fn["F_SLOT"]["body"], fn["F_SLOT"]["assumes"]) == ("dead-if", ["F_SLOT"])
    # one of two callers redirected: listed apart, with the caller that still enters it
    part = syn_bypass["partial"][0]
    assert (part["taken"], part["restored"], part["total"]) == (1, 0, 2)
    assert [(r["addr"], r["status"], r["in"]) for r in part["leftover"]] == [(F_CALLER + 15, "live", "F_CALLER+0xf")]
    assert part["wrap"] == "full replacement" and "Debug-only" in part["wrap_detail"]


def test_a_call_our_dll_puts_back_keeps_the_engine_body(syn_bypass, syn_run, tmp_path):
    """thinkercompat.cpp kUndo: Thinker redirects the call, uimod.dll restores it -- the callee is not bypassed."""
    undo = syn_bypass["partial"][1]
    assert (undo["name"], undo["taken"], undo["restored"], undo["replacement"]) == ("F_UNDO", 0, 1, ["mod_undo"])
    assert [(r["addr"], r["status"], r["undo"]["file"]) for r in undo["leftover"]] == [(F_CALLER2, "restored", "thinkercompat.cpp")]
    assert syn_bypass["stats"]["restored_by_uimod"] == 1
    assert "| `F_UNDO` 0x7f0080 | 0 (+1 restored by uimod.dll) / 1 |" in T.render_bypass(syn_bypass)
    # without the undo the same function is replaced outright
    plain = syn_run({})
    assert _by_name(plain)["F_UNDO"]["kind"] == "refs_redirected" and [p["name"] for p in plain["partial"]] == ["F_PART"]
    # an undo of a different callee at that site is not this function's
    other = syn_run({F_CALLER2: {**SYN_UNDO[F_CALLER2], "callee": F_ALL}})
    assert "F_UNDO" in _by_name(other)
    # the table is read from the DLL source
    (tmp_path / "thinkercompat.cpp").write_text(
        "struct Undo { uint32_t site, callee; const char* why; };\nconst Undo kUndo[] = {\n"
        "    // { 0x111111, 0x222222, \"commented out\" },\n    { 0x40F1C3, 0x408EB0, \"support view\" },\n};\n", encoding="utf-8")
    assert T.dll_undone_calls(tmp_path) == {0x40F1C3: {"callee": 0x408EB0, "file": "thinkercompat.cpp", "line": 4, "note": "support view"}}
    assert T.dll_undone_calls(tmp_path / "absent") == {}


def test_bypass_lists_our_code_inside_and_at_the_call_sites(syn_bypass):
    fn = _by_name(syn_bypass)
    assert [(s["group"], s["id"], s["where"], s["offset"]) for s in fn["F_ALL"]["inside"]["sites"]] == [("g_all", "in_all", "inside", 3)]
    assert [(r["thunk"], r["kind"], r["offset"]) for r in fn["F_ALL"]["inside"]["code_refs"]] == [("thunk_ret", "push", 6)]
    assert fn["F_ALL"]["lv_count"] == 2
    # ours ON a redirected call is caller code: it still runs, and Thinker rewrites the same call (the overlap list)
    assert [(s["id"], s["call_site"], s["thinker_rewrites"]) for s in fn["F_ALL"]["call_sites"]["sites"]] == [("on_call", F_CALLER, True)]
    assert [(d["file"], d["line"], d["where"]) for d in fn["F_ORPHAN"]["inside"]["dll"]] == [("hook.cpp", 7, "inside")]
    assert [(d["line"], d["where"]) for d in fn["F_SLOT"]["inside"]["dll"]] == [(9, "entry")]
    assert [s["id"] for s in fn["F_WRAP"]["inside"]["sites"]] == ["in_wrap"]
    assert [s["id"] for s in syn_bypass["partial"][0]["inside"]["sites"]] == ["in_part"]
    assert syn_bypass["stats"]["with_lv_inside"] == 4 and syn_bypass["stats"]["bounds_flagged"] == 0
    for r in syn_bypass["functions"]:
        assert r["extent"]["cap_source"] == "thinker" and "capstone" in r["extent"]["method"]
        assert r["extent"]["end"] - r["addr"] == {"F_JUMP": 6, "F_ORPHAN": 3, "F_SLOT": 2}.get(r["name"], 8)


def test_bypass_report_and_json_render(syn_bypass):
    import json
    text = T.render_bypass(syn_bypass)
    assert "### Replaced functions that hold our code (4)" in text
    assert "### Partially redirected functions that hold our code (1)" in text
    assert "### What this pass cannot see" in text
    assert "BYPASSED: patches.yaml `g_all` / `in_all`" in text
    assert "call-site, still runs: patches.yaml `g_call` / `on_call`" in text
    assert json.loads(json.dumps(syn_bypass))["functions"][0]["name"] == "F_JUMP"


# -- pass 3 on a second synthetic exe: orphans reached without a call, weak function starts, skipped stretches

(G_DEAD, G_HELPER, G_TAIL, G_CB, G_CBLIVE, G_TAILLIVE, G_DEAD2, G_LIVE, G_EXIT, G_NEAR, G_SKIP, G_KEEP, G_BYTES, G_BIG,
 G_PTRONLY, G_RUN, G_RUN_LABEL, G_END, G_OPT, SYN2_RDATA) = (
    0x7F2000, 0x7F2020, 0x7F2030, 0x7F2040, 0x7F2050, 0x7F2060, 0x7F2070, 0x7F2090, 0x7F20B0, 0x7F20C0, 0x7F20D0,
    0x7F20E0, 0x7F20F0, 0x7F2100, 0x7F2110, 0x7F2120, 0x7F2130, 0x7F2140, 0x7F2150, 0x7F3000)


def _syn2_text() -> bytes:
    def rel(op: bytes, at: int, to: int) -> bytes:
        return op + ((to - at - len(op) - 4) & 0xFFFFFFFF).to_bytes(4, "little")

    def imm(op: bytes, v: int) -> bytes:
        return op + v.to_bytes(4, "little")
    leaf = bytes.fromhex("40C3")                                       # inc eax; ret
    fns = {
        # replaced at its entry.  It reaches four functions, each in a different way:
        G_DEAD: (rel(b"\xE8", G_DEAD, G_HELPER)                        # call G_HELPER
                 + imm(b"\x68", G_CB) + imm(b"\x68", G_CBLIVE)         # push offset G_CB; push offset G_CBLIVE
                 + bytes.fromhex("83C408")                             # add esp, 8
                 + rel(b"\xE9", G_DEAD + 0x12, G_TAIL)),               # jmp G_TAIL        (base_drones -> drone_riot)
        G_HELPER: leaf, G_TAIL: leaf, G_CB: leaf, G_CBLIVE: leaf, G_TAILLIVE: leaf,
        # replaced at its entry too
        G_DEAD2: (bytes.fromhex("85C0" "7400")                         # test eax,eax; jz $+2   <- Thinker's short_jump
                  + rel(b"\x0F\x84", G_DEAD2 + 4, G_EXIT)              # jz G_EXIT
                  + rel(b"\x0F\x85", G_DEAD2 + 10, G_TAILLIVE)         # jnz G_TAILLIVE
                  + b"\xEB" + bytes([G_NEAR - (G_DEAD2 + 0x12)])),     # jmp short G_NEAR
        # never touched: it keeps G_TAILLIVE and the three functions below alive
        G_LIVE: (rel(b"\xE8", G_LIVE, G_SKIP) + rel(b"\xE8", G_LIVE + 5, G_KEEP) + rel(b"\xE8", G_LIVE + 10, G_BYTES)
                 + rel(b"\xE9", G_LIVE + 15, G_TAILLIVE)),
        G_EXIT: leaf, G_NEAR: leaf,
        # test eax,eax; jz +0E; inc; inc; jnz +0A; inc; inc; dec; nop x3; ret        (short_jump at +2)
        G_SKIP: bytes.fromhex("85C0" "740A" "40" "40" "7502" "40" "40" "48" "909090" "C3"),
        # test eax,eax; jz +08; inc; inc; jmp +0C; test ecx,ecx; jnz +04; ret        (short_jump at +2: +04 stays reached)
        G_KEEP: bytes.fromhex("85C0" "7404" "40" "40" "EB04" "85C9" "75F8" "C3"),
        # test eax,eax; jnz +07; inc x3; dec; dec; ret                                (write_bytes at +2: jmp +09)
        G_BYTES: bytes.fromhex("85C0" "7503" "404040" "48" "48" "C3"),
        G_BIG: leaf,                                                   # replaced; the bytes after its padding are ...
        G_PTRONLY: bytes.fromhex("558BEC5DC3"),                        # ... a function only an .rdata dword knows
        # replaced; its jz lands on the 16-aligned label an .rdata dword also holds: the label is its own code
        G_RUN: bytes.fromhex("85C0" "740C" "40" "C3") + b"\xCC" * 10 + bytes.fromhex("48C3"),
        G_END: b"\xC3",
        G_OPT: bytes.fromhex("558BEC83C0015DC3"),                      # replaced only under an option
    }
    out = bytearray(b"\xCC" * (G_OPT + 16 - G_DEAD))
    for a, b in fns.items():
        out[a - G_DEAD:a - G_DEAD + len(b)] = b
    return bytes(out)


SYN2_TREE = {
    "engine.cpp": "".join(f"fp_void {n} = (fp_void){a:#x};\n" for n, a in (
        ("G_DEAD", G_DEAD), ("G_HELPER", G_HELPER), ("G_TAIL", G_TAIL), ("G_CB", G_CB), ("G_CBLIVE", G_CBLIVE),
        ("G_TAILLIVE", G_TAILLIVE), ("G_DEAD2", G_DEAD2), ("G_LIVE", G_LIVE), ("G_EXIT", G_EXIT), ("G_NEAR", G_NEAR),
        ("G_SKIP", G_SKIP), ("G_KEEP", G_KEEP), ("G_BYTES", G_BYTES), ("G_BIG", G_BIG), ("G_RUN", G_RUN),
        ("G_END", G_END), ("G_OPT", G_OPT))),
    "engine.h": "typedef void (*fp_void)();\n" + "".join(f"extern fp_void {n};\n" for n in (
        "G_HELPER", "G_TAIL", "G_CB", "G_CBLIVE", "G_TAILLIVE", "G_LIVE", "G_EXIT", "G_NEAR", "G_SKIP", "G_KEEP",
        "G_BYTES", "G_END")),
    "mod.cpp": "".join(f"void {n}() {{\n}}\n" for n in ("G_DEAD", "G_DEAD2", "G_BIG", "G_RUN", "G_OPT")),
    "patch.cpp": f"""
bool patch_setup(Config* cf) {{
    write_jump({G_DEAD:#x}, (int)G_DEAD);
    write_jump({G_DEAD2:#x}, (int)G_DEAD2);
    write_jump({G_BIG:#x}, (int)G_BIG);
    write_jump({G_RUN:#x}, (int)G_RUN);
    if (cf->opt_gate > 0) {{
        write_jump({G_OPT:#x}, (int)G_OPT);
    }}
    short_jump({G_DEAD2 + 2:#x}); // in a body that is replaced anyway
    if (cf->skip_option) {{
        short_jump({G_SKIP + 2:#x}); // G_SKIP
    }}
    short_jump({G_KEEP + 2:#x}); // G_KEEP
    const byte old_jnz[] = {{0x75, 0x03}};
    const byte new_jmp[] = {{0xEB, 0x05}};
    write_bytes({G_BYTES + 2:#x}, old_jnz, new_jmp, sizeof(new_jmp)); // G_BYTES
    return true;
}}
""",
}


@pytest.fixture(scope="module")
def syn2(tmp_path_factory) -> dict:
    src = tmp_path_factory.mktemp("syn2_thinker")
    for name, text in SYN2_TREE.items():
        (src / name).write_text(text, encoding="utf-8")
    rdata = b"".join(v.to_bytes(4, "little") for v in (G_CBLIVE, G_PTRONLY, G_RUN_LABEL)) + bytes(4)
    exe = _SynExe(G_DEAD, _syn2_text(), SYN2_RDATA, rdata)
    globals_ = T.parse_pointer_globals(src)
    thinker = {"writes": T.parse_patch_cpp(src / "patch.cpp", globals_), "assigns": [], "globals": globals_}
    lv = _syn_lv(sites=[("g_skip", "in_skipped", G_SKIP + 4, 1), ("g_skip", "at_target", G_SKIP + 0xE, 1),
                        ("g_keep", "between_but_reached", G_KEEP + 4, 2), ("g_bytes", "in_bytes", G_BYTES + 5, 2),
                        ("g_ptr", "in_ptr_only", G_PTRONLY + 1, 2), ("g_run", "past_label", G_RUN_LABEL, 1),
                        ("g_opt", "in_opt", G_OPT + 3, 3)],
                 dll=[("riot.cpp", 3, G_TAIL + 1), ("cb.cpp", 4, G_CB + 1), ("live.cpp", 5, G_CBLIVE + 1),
                      ("near.cpp", 6, G_NEAR + 1), ("skip.cpp", 7, G_SKIP + 8)])
    return T.bypass(thinker, src, exe, lv, T.CodeIndex(exe))


def test_orphans_reached_by_a_tail_jump_or_a_pushed_address(syn2):
    """A dead body keeps a function alive through more than its calls.  base_drones ends in `jmp drone_riot`; the
    engine pushes battle_routine's address as a callback: with the caller replaced, both are dead."""
    fn = _by_name(syn2)
    assert set(fn) == {"G_DEAD", "G_DEAD2", "G_BIG", "G_RUN", "G_OPT", "G_HELPER", "G_TAIL", "G_CB", "G_EXIT", "G_NEAR"}
    for name, by, kinds in (("G_HELPER", "G_DEAD", "1 call(s)"), ("G_TAIL", "G_DEAD", "1 jump(s)"),
                            ("G_CB", "G_DEAD", "1 pushed / stored address(es)"),
                            ("G_EXIT", "G_DEAD2", "1 jump(s)"),          # a conditional branch out of the dead body
                            ("G_NEAR", "G_DEAD2", "1 jump(s)")):         # a rel8 jump: in no rel32 scan
        r = fn[name]
        assert (r["kind"], r["body"], r["gate"]) == ("orphan", "dead", "always"), name
        assert r["how"] == f"orphaned: all 1 reference(s) are inside replaced bodies ({by}): {kinds}", name
    # our code inside each of them is listed as bypassed
    assert [(d["file"], d["where"]) for d in fn["G_TAIL"]["inside"]["dll"]] == [("riot.cpp", "inside")]
    assert [(d["file"], d["where"]) for d in fn["G_CB"]["inside"]["dll"]] == [("cb.cpp", "inside")]
    assert [(d["file"], d["where"]) for d in fn["G_NEAR"]["inside"]["dll"]] == [("near.cpp", "inside")]
    text = T.render_bypass(syn2)
    assert "BYPASSED: DLL `riot.cpp:3`" in text and "BYPASSED: DLL `cb.cpp:4`" in text
    # ONE live reference keeps a function out of the list: a dword in .rdata (a vtable slot, a callback table) ...
    assert "G_CBLIVE" not in fn and "BYPASSED: DLL `live.cpp:5`" not in text
    # ... or a jump from a function that still runs
    assert "G_TAILLIVE" not in fn and "G_LIVE" not in fn


def test_a_start_known_only_from_a_data_pointer_bounds_the_function_in_front(syn2):
    fn = _by_name(syn2)
    big = fn["G_BIG"]["extent"]
    # without it G_BIG's hull would run to G_RUN and the site in the unnamed function would be listed as G_BIG's
    assert (big["cap"], big["cap_source"], big["gap_other"]) == (G_PTRONLY, "data pointer", 0)
    assert fn["G_BIG"]["lv_count"] == 0
    assert all(s["id"] != "in_ptr_only" for r in syn2["functions"] for s in r["inside"]["sites"])
    # a data pointer INTO a function (its own jz lands there) is no bound: the label and our site on it are the function's
    run = fn["G_RUN"]["extent"]
    assert (run["end"], run["cap"], run["cap_source"]) == (G_RUN_LABEL + 2, G_END, "thinker")
    assert [(s["id"], s["where"]) for s in fn["G_RUN"]["inside"]["sites"]] == [("past_label", "inside")]
    st = syn2["stats"]
    assert st["weak_starts"] == {"data pointer": 2, "jump target": 0}
    assert (st["weak_caps_used"], st["weak_starts_refuted"], st["tail_items"], st["tails_not_padding"]) == (1, 1, 0, [])


def test_code_a_thinker_jump_skips_inside_a_running_function(syn2):
    """short_jump(0x4AE66C) under render_high_detail jumps over our SetupWin_draw_item site: on disk, never run."""
    rows = {r["name"]: r for r in syn2["skipped"]}
    assert set(rows) == {"G_SKIP", "G_BYTES"}
    s = rows["G_SKIP"]
    assert (s["kind"], s["gate"], s["gates"], s["function_body"]) == ("write", "option", ["cf->skip_option"], "runs")
    assert s["ranges"] == [[G_SKIP + 4, G_SKIP + 0xE]] and s["bytes"] == 10
    assert [w["kind"] for w in s["writes"]] == ["short_jump"] and s["writes"][0]["addr"] == G_SKIP + 2
    assert [x["id"] for x in s["inside"]["sites"]] == ["in_skipped"], "the jump's target itself still runs"
    assert [d["file"] for d in s["inside"]["dll"]] == ["skip.cpp"] and s["lv_count"] == 2
    b = rows["G_BYTES"]                                     # bytes that install a jmp, unconditional
    assert (b["gate"], b["gates"], b["ranges"]) == ("always", [], [[G_BYTES + 4, G_BYTES + 9]])
    assert [x["id"] for x in b["inside"]["sites"]] == ["in_bytes"]
    # reachability, not "the bytes between the jump and its target": G_KEEP's are re-entered from behind the target
    sk = syn2["stats"]["skip"]
    assert (sk["units"], sk["flow_changing"], sk["no_effect"], sk["with_lv_inside"], sk["combined"]) == (3, 2, 1, 2, 0)
    assert sk["unreached"] == [] and sk["not_literal"] == 0
    # a jump Thinker changes inside a body it replaces anyway is not a second finding
    assert sk["in_replaced_bodies"] == 1 and sk["in_replaced_by_kind"] == {"short_jump": 1}
    census = {(r["write"]["addr"], r["result"]) for r in sk["census"]}
    assert census == {(G_DEAD2 + 2, "replaced body"), (G_SKIP + 2, "skips"), (G_KEEP + 2, "no change"), (G_BYTES + 2, "skips")}
    assert sk["census_counts"]["jumps_by_result"] == {"no change": 1, "replaced body": 1, "skips": 2}
    text = T.render_bypass(syn2)
    assert "### Code a Thinker write makes unreachable inside functions that still run (2)" in text
    assert "SKIPPED when `cf->skip_option`: patches.yaml `g_skip` / `in_skipped`" in text
    assert "SKIPPED: patches.yaml `g_bytes` / `in_bytes`" in text
    assert "between_but_reached" not in text and "at_target" not in text
    import json
    assert json.loads(json.dumps(syn2))["skipped"][0]["name"] == "G_SKIP"


def test_an_option_gated_replacement_is_dead_only_under_its_option(syn2):
    """auto_save is replaced only when autosave_interval > 0: "dead" alone would read as unconditional."""
    r = _by_name(syn2)["G_OPT"]
    assert (r["kind"], r["body"], r["gate"], r["when"]) == ("entry_jump", "dead", "option", "cf->opt_gate > 0")
    assert _by_name(syn2)["G_DEAD"]["when"] == ""
    text = T.render_bypass(syn2)
    assert "- Engine body: **dead when `cf->opt_gate > 0`**" in text
    assert "BYPASSED when `cf->opt_gate > 0`: patches.yaml `g_opt` / `in_opt`" in text
    assert "- Engine body: **dead**" in text and "| dead when `cf->opt_gate > 0` | option-gated |" in text


def test_dll_literals_do_not_read_comments_or_strings(tmp_path):
    """pssphere.cpp:293 and hudmovesfix.cpp:238 print an engine address in a debug line: that is not a hook.  Only
    the TEXT is skipped (string and character literals, comments): a number passed to a logging call is code, and is
    read like any other -- no function is skipped by its name."""
    (tmp_path / "x.cpp").write_text(
        'constexpr uintptr_t kVA_Hook = 0x004F5553;\n'
        'UimodLog("hook at 0x004F0001 failed");\n'
        'UimodDbg("riot 0x004F0002");\n'
        'UimodDbgf("%x at 0x004F0003 (%s)",\n          0x004F0004, Name(")"));\n'
        'Logf("entry 0x004F0005");  HoverDbg("0x004F000A");\n'
        '// a comment 0x004F0006 /* and\n'
        'const char* s = "0x004F0007"; /* 0x004F000B\n   0x004F000C */ char c = \'"\';\n'
        'InstallHook(0x004F0008, fn); // trailing 0x004F0009\n'
        'LogAffinity(0x004F000D); UimodDebugLogOn(0x004F000E);\n'
        'if (!Hook(0x004F000F)) { UimodLog("no"); InstallLog(0x004F0010, "x 0x004F0011"); }\n', encoding="utf-8")
    got = [(ln, va) for _f, ln, va, _t in T.dll_literals(tmp_path)]
    assert got == [(1, 0x4F5553), (5, 0x4F0004), (10, 0x4F0008), (11, 0x4F000D), (11, 0x4F000E),
                   (12, 0x4F000F), (12, 0x4F0010)]


# -- the two release trees against the real exe

def test_562_reads_the_vtable_slot_write(bypass_562):
    th = bypass_562["_thinker"]
    slot = [w for w in th["writes"] if w.kind == "write_word" and w.addr == 0x66A3B8]
    assert len(slot) == 1 and slot[0].old == (0x41DAD0).to_bytes(4, "little"), "BaseWinIfaceVtbl[0] -> BaseWin_on_status"
    assert th["counts"]["write_word"] == 7 and th["counts"]["write_jump"] == 242 and th["counts"]["write_call"] == 615


def test_562_replaces_the_functions_our_code_sits_in(bypass_562):
    """THE pins of the 5.6.2 retarget: each of these engine bodies holds code of ours and no longer runs."""
    fn = {r["addr"]: r for r in bypass_562["functions"]}
    for addr, (name, kind) in NEW_IN_562.items():
        assert addr in fn, f"{name} ({addr:#x}) is replaced by Thinker 5.6.2 and the pass no longer lists it"
        assert (fn[addr]["name"], fn[addr]["kind"]) == (name, kind), fn[addr]["how"]
        assert fn[addr]["wrap"] == "full replacement" and fn[addr]["gate"] == "always", (name, fn[addr]["wrap_detail"])
    by = _by_name(bypass_562)
    assert "all 10 reference(s) taken: 10 call site(s) write_call-redirected" in by["Path_find"]["how"]
    assert "all 5 reference(s) taken: 5 call site(s) write_call-redirected" in by["Path_move"]["how"]
    assert "1 pointer slot(s) repointed (0x66a3b8)" in by["BaseWin_on_status"]["how"]
    # no write names Path_zoc_path: its four callers all sit in Path_find's body
    assert (by["Path_zoc_path"]["kind"], by["Path_zoc_path"]["addr"]) == ("orphan", 0x59A370)
    assert "Path_find" in by["Path_zoc_path"]["how"]


def test_561_does_not_replace_what_562_newly_ports(bypass_561, bypass_562):
    old = {r["addr"]: r["name"] for r in bypass_561["functions"]}
    assert not {name for name, _ in NEW_IN_562.values()} & set(old.values())
    assert not set(NEW_IN_562) & set(old)
    assert "Path_find" not in old.values() and "PickWin_init" not in old.values()
    new = {r["addr"]: r for r in bypass_562["functions"] if r["addr"] not in old}
    stray = {r["name"] for a, r in new.items() if a not in NEW_IN_562 and r["kind"] != "orphan"}
    assert not stray, f"5.6.2 replaces more than the pinned set: {sorted(stray)} -- re-run thinker_overlap.py --bypass"
    assert not set(old) - {r["addr"] for r in bypass_562["functions"]}, "nothing 5.6.1 replaced came back in 5.6.2"
    # 5.6.1 took only some of the callers of these two; 5.6.2 takes the entry
    part = {p["name"] for p in bypass_561["partial"]}
    assert {"MapWin_set_center", "MapWin_focus"} <= part


@pytest.mark.parametrize("which", ["561", "562"])
def test_wrap_labels_are_read_from_thinkers_source(which, request):
    by = _by_name(request.getfixturevalue(f"bypass_{which}"))
    # mod_tech_pick / mod_turn_timer call the engine function through its pointer: our code inside still runs
    assert (by["tech_pick"]["wrap"], by["tech_pick"]["body"]) == ("wraps original", "wrapped")
    assert (by["turn_timer"]["wrap"], by["turn_timer"]["replacement"]) == ("wraps original", ["mod_turn_timer"])
    # mod_battle_fight_2 names the original only in an assert, which the released build compiles out
    assert by["battle_fight_2"]["wrap"] == "full replacement" and "Debug-only" in by["battle_fight_2"]["wrap_detail"]
    # replaced at its callers, yet other Thinker code still calls the original: not decided here
    assert by["design_new_veh"]["wrap"] == "unknown" and by["design_new_veh"]["body"] == "unknown"
    assert by["auto_save"]["gate"] == "option" and by["auto_save"]["kind"] == "entry_jump"


@pytest.mark.parametrize("which", ["561", "562"])
def test_real_extents_are_clean_and_every_listed_item_is_contained(which, request, lv):
    b = request.getfixturevalue(f"bypass_{which}")
    assert b["stats"]["unreadable"] == 0
    flagged = {r["name"]: r["extent"]["flags"] for r in b["functions"] + b["partial"] if r["extent"]["flags"]}
    assert not flagged, f"function bounds the descent could not close: {flagged}"
    spans = sorted((r["extent"]["start"], r["extent"]["end"], r["name"]) for r in b["functions"])
    for (s0, e0, n0), (s1, _e1, n1) in zip(spans, spans[1:]):
        assert e0 <= s1, f"{n0} [{s0:#x},{e0:#x}) runs into {n1} at {s1:#x}"
    listed = 0
    for r in b["functions"] + b["partial"]:
        e = r["extent"]
        assert e["start"] == r["addr"] < e["end"] <= e["cap"]
        for s in r["inside"]["sites"]:
            assert T.where_in(e, s["va"], s["length"]) == s["where"] and s["where"] != "tail", (r["name"], s["id"])
        for d in r["inside"]["dll"]:
            assert e["start"] <= d["literal"] < e["end"], (r["name"], d)
        listed += r["lv_count"]
        if r["kind"] == "refs_redirected":
            assert all(x["status"] in ("redirected", "removed", "dead", "self") for x in r["refs"]), r["name"]
        if r["kind"] == "partial":
            assert r["leftover"] and 0 < r["taken"] + r["restored"] and r["taken"] < r["total"], r["name"]
    assert listed > 0 and b["stats"]["with_lv_inside"] == sum(1 for r in b["functions"] if r["lv_count"])
    # a site of ours lies in at most one replaced body
    seen = [s["id"] for r in b["functions"] for s in r["inside"]["sites"]]
    assert len(seen) == len(set(seen))
    # every call uimod.dll puts back (thinkercompat.cpp kUndo) keeps its callee out of the replaced list
    replaced, part = {r["addr"] for r in b["functions"]}, {r["addr"]: r for r in b["partial"]}
    for site, u in lv["undone"].items():
        assert u["callee"] not in replaced and u["callee"] in part, f"kUndo {site:#x}: {u}"
        assert (site, "restored") in {(x["addr"], x["status"]) for x in part[u["callee"]]["leftover"]}


def test_the_resolvers_empty_index_has_the_shape_of_ours(lv):
    """thinker_resolve asks this pass what THINKER replaces and hands it "nothing of ours": the same keys as load_lv."""
    import thinker_resolve as R
    assert set(R._NO_LV) == set(lv) and not any(R._NO_LV.values()) and any(lv.values())


def test_562_report_renders(bypass_562):
    text = T.render_bypass({k: v for k, v in bypass_562.items() if k != "_thinker"})
    assert text.startswith("## Bypass pass")
    # the report names the two game files the verdicts were read off, each by the hash it was accepted on
    ex, px = bypass_562["exe"], bypass_562["pracx"]
    assert ex["md5"] in T.CLEAN_EXE_MD5 and px["md5"] in T.CLEAN_PRACX_MD5
    assert f"- Engine exe: `{ex['file']}`, MD5 {ex['md5']} (" in text
    assert f"- PRACX's DLL (`{px['file']}`, MD5 {px['md5']}, the clean DLL) holds " in text
    for name in ("Path_find", "Path_move", "PickWin_init", "MapWin_set_center", "Console_veh_turn"):
        assert f"#### `{name}`" in text, name
    assert "### What this pass cannot see" in text


# -- pins of the 5.6.2 code read (work/briefs/thinker-562/SOURCE-READ.md): each item of ours, in the body it is in

#: replaced function -> (patches.yaml group -> number of our sites inside, DLL file -> literals inside)
OURS_IN_562 = {
    "BaseWin_on_status": ({"basewin_slide_rails": 2}, {}),
    "PickWin_init": ({"faction_pickwin_content": 3, "faction_pickwin_geometry": 3}, {}),
    "PickWin_on_button_clicked": ({"faction_listrebuild_scale": 6, "faction_submenu_scale": 1}, {}),
    "Console_human_turn": ({}, {"hudsync.cpp": {0x5140D6}}),
    "Console_veh_turn": ({}, {"hudmovesfix.cpp": {0x513E27}}),
    "MapWin_set_center": ({}, {"modernctl.cpp": {0x46B2A5, 0x46B2F2}}),
    "Path_find": ({}, {"aivis.cpp": {0x59AE58, 0x59B6EF}}),
    "Path_move": ({}, {"aivis.cpp": {0x59BFA6}}),        # kVA_PathMoveOcc: the hook; the `test al, 3` it covers is at 0x59BFAA
    "drone_riot": ({}, {"riotfix.cpp": {0x4F5553, 0x4F55F9, 0x4F561B}}),
}


def test_562_lists_each_of_our_sites_inside_the_right_replaced_body(bypass_562):
    from collections import Counter
    by = _by_name(bypass_562)
    for name, (groups, dll) in OURS_IN_562.items():
        r = by[name]
        assert r["body"] in ("dead", "dead-if") and r["gate"] == "always" and r["when"] == "", (name, r["body"], r["gates"])
        inside = [s for s in r["inside"]["sites"] if s["where"] == "inside"]
        got = Counter(s["group"] for s in inside)
        for g, n in groups.items():
            assert got[g] == n, f"{name}: {g} has {got[g]} site(s) inside, {n} pinned: {[s['id'] for s in inside]}"
        for f, vas in dll.items():
            have = {d["literal"] for d in r["inside"]["dll"] if d["file"] == f and d["where"] == "inside"}
            assert vas <= have, f"{name}: {f} literal(s) {[hex(v) for v in sorted(vas - have)]} not listed inside"
    assert [s["id"] for s in by["BaseWin_on_status"]["inside"]["sites"]] == [
        "BaseWin_on_status.railarm_show", "BaseWin_on_status.railarm_hide"]
    # no item is listed after a function's last reached byte, where it could be another function's code
    assert bypass_562["stats"]["tail_items"] == 0
    text = T.render_bypass({k: v for k, v in bypass_562.items() if k != "_thinker"})
    # (the line is where the literal is declared; hudsync.cpp's and hudmovesfix.cpp's moved with the 5.6.2 comments
    # and includes above them, 57 -> 79 and 52 -> 55; aivis.cpp's moved with the route-finder package, 85 -> 89, and
    # with fixes 2 and 3's include, 89 -> 90)
    for line in ("BYPASSED: DLL `riotfix.cpp:39` literal 0x4f5553", "BYPASSED: DLL `aivis.cpp:90` literal 0x59bfa6",
                 "BYPASSED: DLL `hudsync.cpp:79` literal 0x5140d6", "BYPASSED: DLL `hudmovesfix.cpp:55` literal 0x513e27"):
        assert line in text, line


@pytest.mark.parametrize("which", ["561", "562"])
def test_orphans_reached_without_a_call_on_the_real_exe(which, request):
    """drone_riot's ONLY reference is the `jmp` that ends base_drones (0x4F5E08): Thinker replaces base_drones, so
    drone_riot is dead and uimod.dll's three riot hooks (riotfix.cpp) sit in a body that never runs."""
    b = request.getfixturevalue(f"bypass_{which}")
    by = _by_name(b)
    riot = by["drone_riot"]
    assert (riot["addr"], riot["kind"], riot["body"], riot["wrap"]) == (0x4F4FB0, "orphan", "dead", "full replacement")
    assert riot["how"] == "orphaned: all 1 reference(s) are inside replaced bodies (base_drones): 1 jump(s)"
    assert [(x["addr"], x["type"], x["status"]) for x in riot["refs"]] == [(0x4F5E08, "jump", "dead")]
    assert sorted(d["literal"] for d in riot["inside"]["dll"]) == [0x4F5553, 0x4F55F9, 0x4F561B]
    assert {d["file"] for d in riot["inside"]["dll"]} == {"riotfix.cpp"} and riot["lv_count"] == 3
    # a callback the engine names only by pushing its address, in bodies that are all replaced
    assert by["battle_routine"]["how"].endswith("(battle_plans, proposal_menu): 3 pushed / stored address(es)")
    # ... and what those two alone kept alive
    assert (by["attack_from"]["kind"], by["using_set"]["kind"]) == ("orphan", "orphan")
    assert "drone_riot" in by["using_set"]["how"] and "battle_routine" in by["attack_from"]["how"]
    # PickWin_init is replaced by 5.6.2 only: the double-click handler it stores dies with it
    assert ("list_was_dblclicked" in by) == (which == "562")
    if which == "562":
        assert by["list_was_dblclicked"]["how"].endswith("(PickWin_init): 1 pushed / stored address(es)")
    # every orphan's references are dead ones; none is a data dword
    for r in b["functions"]:
        if r["kind"] == "orphan":
            ext = [x for x in r["refs"] if x["status"] != "self"]
            assert ext and all(x["status"] == "dead" for x in ext), r["name"]
            assert all(x["in"] not in (".rdata", ".data") for x in ext), r["name"]


@pytest.mark.parametrize("which", ["561", "562"])
def test_the_one_site_of_ours_a_thinker_jump_skips(which, request, lv):
    """short_jump(0x4AE66C) (`render_high_detail`) makes 0x4AE66E..0x4AE679 of SetupWin_draw_item unreachable; our
    `cmp eax, 1024 -> cmp eax, eax` at 0x4AE66E is in it.  Nothing else of ours sits in a skipped stretch."""
    b = request.getfixturevalue(f"bypass_{which}")
    sk = b["stats"]["skip"]
    held = [r for r in b["skipped"] if r["lv_count"]]
    assert len(held) == 1 == sk["with_lv_inside"]
    (r,) = held
    assert (r["name"], r["function"], r["kind"], r["function_body"]) == ("SetupWin_draw_item", 0x4AE4D0, "write", "runs")
    assert [(w["kind"], w["addr"]) for w in r["writes"]] == [("short_jump", 0x4AE66C)]
    assert (r["gate"], r["gates"], r["ranges"]) == ("option", ["cf->render_high_detail"], [[0x4AE66E, 0x4AE679]])
    assert [(s["id"], s["va"]) for s in r["inside"]["sites"]] == [("SetupWin_draw_item.decoration_gate.cmp_1024_to_always", 0x4AE66E)]
    assert r["inside"]["dll"] == [] and r["inside"]["code_refs"] == []
    # the census of both trees (re-measure before changing a number): 34 writes leave a jump at their address --
    # 23 short_jump, 3 long_jump, 3 direct, 5 write_bytes; 21 of them in bodies Thinker replaces anyway
    cc = sk["census_counts"]
    assert cc["by_kind"] == {"direct": 3, "long_jump": 3, "short_jump": 23, "write_bytes": 11, "write_call": 9}
    assert (cc["jumps"], cc["jumps_by_result"]) == (34, {"no change": 1, "replaced body": 21, "skips": 12})
    assert (sk["flow_changing"], sk["combined"], sk["not_literal"]) == (12, 0, 1)
    assert sk["by_kind"] == {"direct": 2, "memset": 1, "short_jump": 7, "write_bytes": 2}
    assert len(b["skipped"]) == 12 and sum(r["gate"] == "option" for r in b["skipped"]) == 7
    # each stretch lies in its function and outside every replaced body; each item listed is in a stretch
    dead = [(f["extent"]["start"], f["extent"]["end"]) for f in b["functions"] if f["body"] in ("dead", "dead-if")]
    for r in b["skipped"]:
        for lo, hi in r["ranges"]:
            assert r["function"] < lo < hi and not any(s <= lo < e for s, e in dead), (r["name"], hex(lo))
        for s in r["inside"]["sites"]:
            assert any(s["va"] < hi and lo < s["va"] + s["length"] for lo, hi in r["ranges"])
    text = T.render_bypass({k: v for k, v in b.items() if k != "_thinker"})
    assert "### Code a Thinker write makes unreachable inside functions that still run (12)" in text
    assert ("SKIPPED when `cf->render_high_detail`: patches.yaml `(no group)` / "
            "`SetupWin_draw_item.decoration_gate.cmp_1024_to_always` @ 0x4ae66e+5") in text


def test_562_gated_wording_and_bounds_from_data_pointers(bypass_562):
    by = _by_name(bypass_562)
    assert by["auto_save"]["when"] == "cf->autosave_interval > 0"
    text = T.render_bypass({k: v for k, v in bypass_562.items() if k != "_thinker"})
    assert "| dead when `cf->autosave_interval > 0`" in text and "- Engine body: **dead when `cf->autosave_interval > 0`" in text
    # 0x5BEC40 is a function only the dword at .data 0x682660 names: tech_pick ends there, not at the next named start
    e = by["tech_pick"]["extent"]
    assert (e["cap"], e["cap_source"]) == (0x5BEC40, "data pointer")
    # 0x500380 after drop_range has no reference at all: not a known start, so the bytes are flagged, never attributed
    tails = {t["name"]: t for t in bypass_562["stats"]["tails_not_padding"]}
    assert (tails["drop_range"]["from"], tails["drop_range"]["to"]) == (0x50037C, 0x5004F0)
    assert "`drop_range` 0x50037c..0x5004f0" in text and "### What this pass cannot see" in text


# -- the same facts once more, from the bytes and the source text alone (review 2: a pin read back from the tool's own
# output holds a regression of the tool as firmly as it holds the truth)

@pytest.fixture(scope="module")
def raw_refs(base_img):
    """raw_refs(target) -> ([(address, "call" | "jump")], [file offset of a dword]): every place the clean exe's bytes
    name `target`, without the tool's disassembly or its reference index.  An E8 / E9 / 0F 8x whose rel32 lands on it
    is tried at EVERY byte of .text (one pass over the section, kept for the module); the address as a dword is
    searched in the whole file."""
    import re
    text = base_img.pe.sections[0]
    lo = base_img.base + text.VirtualAddress
    code = base_img.rd(lo, min(text.Misc_VirtualSize, text.SizeOfRawData))
    landing: dict[int, list] = {}
    for m in re.finditer(rb"(?s)(?:(\xE8)|\xE9|\x0F[\x80-\x8F])(?=(....))", code):
        to = (lo + m.end() + 4 + int.from_bytes(m.group(2), "little", signed=True)) & 0xFFFFFFFF
        landing.setdefault(to, []).append((lo + m.start(), "call" if m.group(1) else "jump"))
    data = bytes(base_img.data)

    def refs(target: int) -> tuple[list, list]:
        return sorted(landing.get(target, [])), [m.start() for m in re.finditer(re.escape(target.to_bytes(4, "little")), data)]
    return refs


def _jumps_in_source(text: str) -> dict[int, str]:
    """The writes of a patch.cpp that leave a jump at their own address ({address: kind}), read from the text with
    four regexes -- not with the tool's parser, and not in the tool's instruction context: every short_jump / long_jump,
    a 16-bit store whose low byte is a short jump, and a write_bytes whose new bytes disassemble to one."""
    import re
    import capstone
    out = {}
    for kind in ("short_jump", "long_jump"):
        for m in re.finditer(rf"(?m)^\s*{kind}\(\s*0x([0-9A-Fa-f]+)\s*\)", text):
            out[int(m.group(1), 16)] = kind
    for m in re.finditer(r"(?m)^\s*\*\(uint16_t\*\)0x([0-9A-Fa-f]+)\s*=\s*0x[0-9A-Fa-f]{2}([0-9A-Fa-f]{2});", text):
        if int(m.group(2), 16) == 0xEB or 0x70 <= int(m.group(2), 16) <= 0x7F:
            out[int(m.group(1), 16)] = "direct"
    arrays = [(m.start(), m.group(1), m.group(2))
              for m in re.finditer(r"(?s)(?:byte|uint8_t)\s+(\w+)\[\]\s*=\s*\{(.*?)\}", text)]
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    for m in re.finditer(r"(?m)^\s*write_bytes\(\s*0x([0-9A-Fa-f]+)\s*,\s*\w+\s*,\s*(\w+)\s*,", text):
        body = [b for at, n, b in arrays if n == m.group(2) and at < m.start()]
        try:
            new = bytes(int(t, 16) for t in body[-1].replace("\n", " ").split(",") if t.strip())
        except (IndexError, ValueError):
            continue
        if any(i.mnemonic.startswith("j") for i in md.disasm(new, int(m.group(1), 16))):
            out[int(m.group(1), 16)] = "write_bytes"
    return out


@pytest.mark.parametrize("which", ["561", "562"])
def test_the_census_of_jumps_equals_a_plain_reading_of_patch_cpp(which, request):
    from collections import Counter
    b = request.getfixturevalue(f"bypass_{which}")
    src = Path(b["thinker_src"]) / "patch.cpp"
    want = _jumps_in_source(src.read_text(encoding="utf-8", errors="replace"))
    assert Counter(want.values()) == {"short_jump": 23, "long_jump": 3, "direct": 3, "write_bytes": 5}
    got = {r["write"]["addr"]: r["write"]["kind"] for r in b["stats"]["skip"]["census"] if set(r["carries"]) & {"jmp", "jcc"}}
    assert got == want
    assert b["stats"]["skip"]["census_counts"]["jumps"] == len(want) == 34


def test_drone_riots_one_reference_by_a_raw_scan_of_the_exe(base_img, bypass_562, raw_refs):
    """The pass says drone_riot has ONE reference, the jmp at 0x4F5E08.  So do the bytes: no other E8 / E9 / 0F 8x in
    .text lands on 0x4F4FB0 and no dword in the file equals it.  That jmp is in base_drones, whose own callers
    are raw-scanned the same way and all sit in bodies that no longer run."""
    assert raw_refs(0x4F4FB0) == ([(0x4F5E08, "jump")], [])
    by = _by_name(bypass_562)
    drones = by["base_drones"]
    assert drones["addr"] == 0x4F5CE0 < 0x4F5E08 < drones["extent"]["end"]
    calls, dwords = raw_refs(0x4F5CE0)
    assert dwords == [] and calls and {k for _a, k in calls} == {"call"}
    assert sorted(a for a, _k in calls) == sorted(x["addr"] for x in drones["refs"])
    src = (Path(bypass_562["thinker_src"]) / "patch.cpp").read_text(encoding="utf-8", errors="replace").lower()
    for a, _k in calls:
        (owner,) = [r for r in bypass_562["functions"] if r["extent"]["start"] <= a < r["extent"]["end"]]
        assert (owner["body"], owner["gate"]) == ("dead", "always"), (hex(a), owner["name"])
        if owner["kind"] == "entry_jump":
            assert f"write_jump({owner['addr']:#x}," in src, (hex(a), owner["name"])


@pytest.mark.parametrize("which", ["561", "562"])
def test_elev_at_is_possibly_still_reached_through_pracx(which, request, base_img, prax_bak_path, raw_refs):
    """Thinker redirects the one call the exe makes to elev_at (0x4B72C0) -- and PRACX's DLL holds 0x5919C0 in a
    .data table of engine addresses.  Not dead: a hook of ours inside it would still run when PRACX calls it."""
    import re
    b = request.getfixturevalue(f"bypass_{which}")
    if b["pracx"] is None or b["pracx"]["file"] != prax_bak_path.name:
        pytest.skip("the bypass fixture did not read prax.dll.bak")
    raw = prax_bak_path.read_bytes()
    # by a plain byte search of each file, not through the tool
    assert [m.start() for m in re.finditer(re.escape((0x5919C0).to_bytes(4, "little")), raw)] == [0x458C4]
    assert raw_refs(0x5919C0) == ([(0x4B72C0, "call")], [])
    src = (Path(b["thinker_src"]) / "patch.cpp").read_text(encoding="utf-8", errors="replace")
    assert "write_call(0x4B72C0, (int)elev_at)" in src.replace("mod_elev_at", "elev_at")
    r = _by_name(b)["elev_at"]
    assert (r["addr"], r["kind"], r["body"], r["body_dead"]) == (0x5919C0, "refs_redirected", "pracx", False)
    assert r["pracx"] == [{"offset": 0x458C4, "section": ".data"}]
    assert [(x["addr"], x["type"], x["status"]) for x in r["refs"]] == [(0x4B72C0, "call", "redirected")]
    assert b["stats"]["body"]["pracx"] == 1
    # replaced at the entry: PRACX's call lands on Thinker's jmp, the engine body stays dead
    if which == "562":
        mc = _by_name(b)["MapWin_set_center"]
        assert (mc["addr"], mc["kind"], mc["body"]) == (0x46B1F0, "entry_jump", "dead")
        assert mc["pracx"] == [{"offset": 0x45838, "section": ".data"}]
        assert raw[0x45838:0x4583C] == (0x46B1F0).to_bytes(4, "little")
    text = T.render_bypass({k: v for k, v in b.items() if k != "_thinker"})
    assert "1 possibly still reached through PRACX" in text
    assert "- PRACX's DLL (`prax.dll.bak`, MD5 89a0037b705278f6ead8526ea2dc734d, the clean DLL) holds" in text
    assert ("| `elev_at` 0x5919c0 | all references taken -> `elev_at` | full replacement | "
            "possibly still reached through PRACX | unconditional |") in text
    # what the resolver's port rule takes from this pass: elev_at is not among the dead
    import thinker_resolve as R
    dead = {n for _lo, _hi, n in R._engine_dead_bodies(b)}
    assert "elev_at" not in dead and {"base_drones", "drone_riot"} <= dead


@pytest.mark.parametrize("which", ["561", "562"])
def test_scients_bytes_after_a_replaced_body_are_not_counted_inside_it(which, request, base_img, raw_refs):
    """18 of Scient's bytes (0x52A9BC..0x52A9CD) are in a function at 0x52A9B0 that nothing references, two functions
    past net_control_turn's last instruction; 2 more (0x4F3FD8) are in the padding after base_production's `ret`.
    They were counted as "inside bodies Thinker replaces anyway"."""
    import re
    b = request.getfixturevalue(f"bypass_{which}")
    sk = b["stats"]["skip"]
    got = {g["name"]: (g["end"], g["cap"], [(w["kind"], w["addr"]) for w in g["writes"]]) for g in sk["after_replaced"]}
    assert got == {
        "base_production": (0x4F3FD8, 0x4F3FE0, [("scient", 0x4F3FD8), ("scient", 0x4F3FD9)]),
        "net_control_turn": (0x52A971, 0x52AA30, [("scient", a) for a in range(0x52A9BC, 0x52A9CE)])}
    # the same from the bytes: each function's `ret`, then padding; code again at 0x52A980 and 0x52A9B0, which no
    # call, jump or dword in the exe names
    assert base_img.rd(0x52A970, 0x10) == b"\xC3" + b"\x90" * 15 and base_img.rd(0x4F3FD7, 9) == b"\xC3" + b"\x90" * 8
    assert base_img.rd(0x52A9A4, 15) == b"\xC3" + b"\x90" * 11 + b"\x55\x8B\xEC"
    assert raw_refs(0x52A980) == ([], []) == raw_refs(0x52A9B0)
    # ... and from Scient's table as patchdata.h spells it
    table = (Path(b["thinker_src"]) / "patchdata.h").read_text(encoding="utf-8", errors="replace")
    rows = [int(m.group(1), 16) for m in re.finditer(r"(?m)^\s*\{0x([0-9A-Fa-f]{6}),\s*0x[0-9A-Fa-f]{2},\s*0x[0-9A-Fa-f]{2}\},", table)]
    assert [a for a in rows if 0x52A971 <= a < 0x52AA30] == list(range(0x52A9BC, 0x52A9CE))
    assert [a for a in rows if 0x4F3FD8 <= a < 0x4F3FE0] == [0x4F3FD8, 0x4F3FD9]
    assert sk["in_replaced_by_kind"]["scient"] == {"561": 976, "562": 1307}[which]
    by = _by_name(b)
    dead = [(r["extent"]["start"], r["extent"]["end"]) for r in by.values() if r["body"] in ("dead", "dead-if")]
    assert sum(1 for a in rows if any(lo <= a < hi for lo, hi in dead)) == sk["in_replaced_by_kind"]["scient"]
    text = T.render_bypass({k: v for k, v in b.items() if k != "_thinker"})
    assert ("  - not counted there, nor for any function: scient x18 at 0x52a9bc .. 0x52a9cd, after the last byte a path "
            "from the entry of `net_control_turn` reaches (0x52a971) and before the next known start (0x52aa30)") in text
    assert "scient x2 at 0x4f3fd8 .. 0x4f3fd9, after the last byte a path from the entry of `base_production` reaches" in text


@pytest.mark.parametrize("which", ["561", "562"])
def test_a_call_in_the_bytes_after_buffer_load_pcx_keeps_it_partly_live(which, request, base_img, raw_refs):
    """A real case of a reference from unreached bytes: the call at 0x5D7F74 sits after Buffer_load_pcx's last
    reached byte (0x5D7F1D) and before the next start (0x5D8000).  It is not Buffer_load_pcx calling itself."""
    b = request.getfixturevalue(f"bypass_{which}")
    (p,) = [r for r in b["partial"] if r["name"] == "Buffer_load_pcx"]
    assert (p["extent"]["end"], p["extent"]["cap"]) == (0x5D7F1D, 0x5D8000)
    (gap,) = [x for x in p["leftover"] if x["addr"] == 0x5D7F74]
    assert (gap["status"], gap["origin"], gap["in"]) == (
        "live", "unknown", "unreached bytes after Buffer_load_pcx (+0x194), origin unknown")
    assert (0x5D7F74, "call") in raw_refs(p["addr"])[0]
    # the bytes: Buffer_load_pcx returns at 0x5D7F1A (`ret 0x10`, then padding), and 0x5D7F20 opens a frame of its
    # own that no call, jump or dword in the exe names
    assert base_img.rd(0x5D7F1A, 8) == bytes.fromhex("C21000" "909090" "6AFF")
    assert raw_refs(0x5D7F20) == ([], [])


# -- pass 3 on a third synthetic exe (review 2, 2026-12-20): what several writes do together and in which order, where
# other code enters a function, a write_jump that is not at a function start, references and writes in the bytes after
# a function's last reached byte, and PRACX's DLL as a reference source.  Runs in every checkout, in milliseconds.

H = 0x7F4000
(H_COMB, H_AO, H_ORD, H_SEED, H_OWN, H_IMM, H_RESEED, H_USER, H_USER2, H_MID, H_MIDW, H_FRONT, H_UNNAMED, H_BLOB,
 H_SELF, H_SELFC, H_GAPD, H_PALL, H_PHELP, H_PCALL, H_PJUMP, H_WHEN, H_WHENC, H_REC, H_RECC, H_T, H_D, H_P, H_Q, H_R,
 H_END, SYN3_RDATA) = (
    H + 0x000, H + 0x010, H + 0x020, H + 0x030, H + 0x040, H + 0x050, H + 0x060, H + 0x070, H + 0x080, H + 0x090,
    H + 0x0B0, H + 0x0D0, H + 0x0E0, H + 0x0F0, H + 0x110, H + 0x120, H + 0x130, H + 0x140, H + 0x150, H + 0x160,
    H + 0x170, H + 0x180, H + 0x190, H + 0x1A0, H + 0x1C0, H + 0x1D0, H + 0x200, H + 0x210, H + 0x220, H + 0x230,
    H + 0x240, 0x7F6000)
H_W = H_T + 0x10                    # a plausible entry inside H_T that H_D jumps to, and H_T runs past


def _syn3_text() -> bytes:
    def rel(op: bytes, at: int, to: int) -> bytes:
        return op + ((to - at - len(op) - 4) & 0xFFFFFFFF).to_bytes(4, "little")
    # jz +4; jmp X; jz +8; jmp X; ret; X: inc eax; ret        -- X is reached from two branches (writes at +0 and +4)
    two = bytes.fromhex("7402" "EB05" "7402" "EB01" "C3" "40C3")
    # test eax,eax; jz +0x10; inc eax; ret; pad; +0x10: dec eax; inc eax x4; inc ecx x2; ret   (the write_jump at +0x10)
    mid = bytes.fromhex("85C0" "740C" "40" "C3") + b"\xCC" * 10 + bytes.fromhex("48" "40404040" "4141" "C3")
    fns = {
        H_COMB: two, H_AO: two, H_ORD: two,
        H_SEED: bytes.fromhex("7402" "40C3" "C3"),                     # jz +4; +2: inc eax; ret (H_USER calls +2); ret
        H_OWN: bytes.fromhex("4040404040" "4141" "C3"),                # write_bytes at +0: jmp +7; nop x3
        H_IMM: bytes.fromhex("B800000000" "C3"),                       # mov eax, 0  (write_word on the immediate)
        # jz +4; inc eax; ret; ret; pad; +8: inc ecx; ret   (+8 is entered only by H_USER2's call, which Thinker nops)
        H_RESEED: bytes.fromhex("7402" "40C3" "C3" "CCCCCC" "41C3"),
        H_USER: rel(b"\xE8", H_USER, H_SEED + 2) + b"\xC3",
        H_USER2: rel(b"\xE8", H_USER2, H_RESEED + 8) + b"\xC3",
        H_MID: mid, H_MIDW: mid,
        H_FRONT: bytes.fromhex("40C3"), H_UNNAMED: bytes.fromhex("41C3"),
        H_BLOB: b"\xC3" + b"\x11" * 31,                                # ret, then bytes that are no code and no padding
        # ret; pad; +4: call H_SELF; ret     -- the call sits AFTER the function's last reached byte
        H_SELF: b"\xC3\xCC\xCC\xCC" + rel(b"\xE8", H_SELF + 4, H_SELF) + b"\xC3",
        H_SELFC: rel(b"\xE8", H_SELFC, H_SELF) + b"\xC3",
        H_GAPD: bytes.fromhex("40C3") + b"\xCC" * 6 + bytes.fromhex("4141C3"),   # +8..: code nothing reaches
        H_PALL: rel(b"\xE8", H_PALL, H_PHELP) + b"\xC3", H_PHELP: bytes.fromhex("40C3"),
        H_PCALL: rel(b"\xE8", H_PCALL, H_PALL) + b"\xC3", H_PJUMP: bytes.fromhex("40C3"),
        H_WHEN: bytes.fromhex("40C3"), H_WHENC: rel(b"\xE8", H_WHENC, H_WHEN) + b"\xC3",
        # test eax,eax; jz +0x10; ret; pad; +0x10: call H_REC (itself); ret   -- +0x10 is also held by an .rdata dword
        H_REC: bytes.fromhex("85C0" "740C" "C3") + b"\xCC" * 11 + rel(b"\xE8", H_REC + 0x10, H_REC) + b"\xC3",
        H_RECC: rel(b"\xE8", H_RECC, H_REC) + b"\xC3",
        # jz +0x20; ret; pad; +0x10 (H_W): inc eax; ret; pad; +0x20: inc ecx; ret
        H_T: bytes.fromhex("741E" "C3") + b"\xCC" * 13 + bytes.fromhex("40C3") + b"\xCC" * 14 + bytes.fromhex("41C3"),
        H_D: rel(b"\xE9", H_D, H_W),
        H_P: bytes.fromhex("40C3"), H_Q: bytes.fromhex("41C3"), H_R: rel(b"\xE9", H_R, H_Q),
        H_END: b"\xC3",
    }
    out = bytearray(b"\xCC" * (H_END + 16 - H))
    for a, b in fns.items():
        out[a - H:a - H + len(b)] = b
    return bytes(out)


_SYN3_NAMED = ("H_COMB", "H_AO", "H_ORD", "H_SEED", "H_OWN", "H_IMM", "H_RESEED", "H_USER", "H_USER2", "H_MID",
               "H_MIDW", "H_FRONT", "H_BLOB", "H_SELF", "H_SELFC", "H_GAPD", "H_PALL", "H_PHELP", "H_PCALL", "H_PJUMP",
               "H_WHEN", "H_WHENC", "H_REC", "H_RECC", "H_T", "H_D", "H_P", "H_R", "H_END")        # not H_UNNAMED, H_Q
SYN3_TREE = {
    "engine.cpp": "".join(f"fp_void {n} = (fp_void){globals()[n]:#x};\n" for n in _SYN3_NAMED),
    "engine.h": "typedef void (*fp_void)();\n" + "".join(
        f"extern fp_void {n};\n" for n in _SYN3_NAMED if n not in ("H_GAPD", "H_PJUMP", "H_D", "H_R")),
    "mod.cpp": "".join(f"void {n}() {{\n}}\n" for n in (
        "H_GAPD", "H_PJUMP", "H_D", "H_R", "mod_mid", "mod_unnamed", "mod_blob", "mod_self", "mod_pall", "mod_when",
        "mod_rec")),
    "patch.cpp": f"""
bool patch_setup(Config* cf) {{
    if (cf->opt_a) {{
        short_jump({H_COMB:#x});
    }}
    if (cf->opt_b) {{
        short_jump({H_COMB + 4:#x});
    }}
    short_jump({H_AO:#x});
    if (cf->opt_c) {{
        short_jump({H_AO + 4:#x});
    }}
    short_jump({H_ORD + 4:#x}); // written first, at the higher address
    short_jump({H_ORD:#x});
    short_jump({H_SEED:#x});
    const byte old_own[] = {{0x40, 0x40, 0x40, 0x40, 0x40}};
    const byte new_own[] = {{0xEB, 0x05, 0x90, 0x90, 0x90}};
    write_bytes({H_OWN:#x}, old_own, new_own, sizeof(new_own));
    write_word({H_IMM + 1:#x}, 0, 224);
    const byte old_call[] = {{0xE8, 0xE3, 0xFF, 0xFF, 0xFF}};
    const byte new_nops[] = {{0x90, 0x90, 0x90, 0x90, 0x90}};
    write_bytes({H_USER2:#x}, old_call, new_nops, sizeof(new_nops));
    if (cf->opt_d) {{
        short_jump({H_RESEED:#x});
    }}
    write_jump({H_MID + 0x10:#x}, (int)mod_mid);
    write_jump({H_MIDW + 0x10:#x}, (int)mod_mid);
    write_jump({H_UNNAMED:#x}, (int)mod_unnamed);
    write_jump({H_BLOB + 0x10:#x}, (int)mod_blob);
    write_call({H_SELFC:#x}, (int)mod_self);
    write_jump({H_GAPD:#x}, (int)H_GAPD);
    write_byte({H_GAPD + 9:#x}, 0x41, 0xC3);
    write_call({H_PCALL:#x}, (int)mod_pall);
    write_jump({H_PJUMP:#x}, (int)H_PJUMP);
    if (cf->when_opt) {{
        write_call({H_WHENC:#x}, (int)mod_when);
    }}
    write_call({H_RECC:#x}, (int)mod_rec);
    write_jump({H_D:#x}, (int)H_D);
    write_jump({H_R:#x}, (int)H_R);
    return true;
}}
""",
}


@pytest.fixture(scope="module")
def syn3_run(tmp_path_factory):
    """`run(pracx)`: the bypass measurement of the third synthetic tree, PRACX's DLL being `pracx` (None: not read)."""
    src = tmp_path_factory.mktemp("syn3_thinker")
    for name, text in SYN3_TREE.items():
        (src / name).write_text(text, encoding="utf-8")
    rdata = b"".join(v.to_bytes(4, "little") for v in (H_MIDW + 0x10, H_REC + 0x10)) + bytes(8)
    exe = _SynExe(H, _syn3_text(), SYN3_RDATA, rdata)
    code = T.CodeIndex(exe)
    globals_ = T.parse_pointer_globals(src)
    # Scient's byte patch: one byte inside H_GAPD's reached body, one in the bytes after it
    scient = [T.Write("scient", H_GAPD + 1, 1, (), 0, old=b"\xC3", new=b"\xC3"),
              T.Write("scient", H_GAPD + 8, 1, (), 0, old=b"\x41", new=b"\x90")]
    thinker = {"writes": scient + T.parse_patch_cpp(src / "patch.cpp", globals_), "assigns": [], "globals": globals_}
    lv = _syn_lv(sites=[("g_mid", "after_the_jump", H_MID + 0x15, 1), ("g_q", "in_q", H_Q + 1, 1),
                        ("g_self", "on_the_gap_call", H_SELF + 4, 5)])
    return lambda pracx=None: T.bypass(thinker, src, exe, lv, code, pracx=pracx)


@pytest.fixture(scope="module")
def syn3(syn3_run) -> dict:
    return syn3_run()


def _unit_rows(b: dict, fn: str) -> dict:
    """The skipped records of one function, by the address of the unit's first write ('combined' for that record)."""
    return {("combined" if r["kind"] == "combined" else r["writes"][0]["addr"]): r for r in b["skipped"] if r["name"] == fn}


def test_a_stretch_only_two_writes_together_skip_is_its_own_record(syn3):
    """Two option-gated jumps, each of which leaves the common block reachable through the other branch: neither
    unit alone skips it, both together do.  Measured once more with every unit applied, and listed as `combined`."""
    rows = _unit_rows(syn3, "H_COMB")
    assert set(rows) == {H_COMB, H_COMB + 4, "combined"}
    assert rows[H_COMB]["ranges"] == [[H_COMB + 2, H_COMB + 4]] and rows[H_COMB]["gates"] == ["cf->opt_a"]
    assert rows[H_COMB + 4]["ranges"] == [[H_COMB + 6, H_COMB + 8]] and rows[H_COMB + 4]["gates"] == ["cf->opt_b"]
    c = rows["combined"]
    assert c["ranges"] == [[H_COMB + 9, H_COMB + 11]] and (c["gate"], c["gates"]) == ("option", ["cf->opt_a", "cf->opt_b"])
    assert sorted(w["addr"] for w in c["writes"]) == [H_COMB, H_COMB + 4]
    assert syn3["stats"]["skip"]["combined"] == 1
    assert f"2 writes together ({H_COMB:#x} .. {H_COMB + 4:#x})" in T.render_bypass(syn3)


def test_an_option_write_is_measured_on_the_bytes_the_unconditional_writes_left(syn3):
    """The same code with the first jump unconditional: the option's jump then skips the common block by itself (the
    other way in is already gone), and that is what its row says -- not a `combined` finding against clean bytes."""
    rows = _unit_rows(syn3, "H_AO")
    assert set(rows) == {H_AO, H_AO + 4}
    assert (rows[H_AO]["gate"], rows[H_AO]["ranges"]) == ("always", [[H_AO + 2, H_AO + 4]])
    assert (rows[H_AO + 4]["gate"], rows[H_AO + 4]["gates"]) == ("option", ["cf->opt_c"])
    assert rows[H_AO + 4]["ranges"] == [[H_AO + 6, H_AO + 8], [H_AO + 9, H_AO + 11]]


def test_unconditional_writes_are_applied_in_thinkers_order_not_address_order(syn3):
    """Both jumps unconditional, the one at the HIGHER address written first: the common block goes with the second
    write patch_setup performs (the one at the lower address), because only then is its last way in gone."""
    rows = _unit_rows(syn3, "H_ORD")
    assert set(rows) == {H_ORD, H_ORD + 4}
    assert rows[H_ORD + 4]["ranges"] == [[H_ORD + 6, H_ORD + 8]]
    assert rows[H_ORD]["ranges"] == [[H_ORD + 2, H_ORD + 4], [H_ORD + 9, H_ORD + 11]]
    assert rows[H_ORD + 4]["writes"][0]["line"] < rows[H_ORD]["writes"][0]["line"]


def test_code_another_function_enters_is_not_skipped(syn3):
    """A jump over two bytes that another function CALLS into (a second entry below the function's start): they are
    still reached, so nothing is skipped.  And when Thinker itself removes the only call into such an entry, the
    stretch behind it is not charged to an unrelated option's jump in the same function."""
    names = {r["name"] for r in syn3["skipped"]}
    assert "H_SEED" not in names
    res = {r["write"]["addr"]: r["result"] for r in syn3["stats"]["skip"]["census"]}
    assert res[H_SEED] == "no change"
    rows = _unit_rows(syn3, "H_RESEED")
    assert set(rows) == {H_RESEED} and rows[H_RESEED]["gates"] == ["cf->opt_d"]
    assert rows[H_RESEED]["ranges"] == [[H_RESEED + 2, H_RESEED + 4]], "not the bytes at +8 the removed call entered"


def test_a_writes_own_bytes_are_not_its_stretch_and_an_immediate_is_not_a_branch(syn3):
    rows = _unit_rows(syn3, "H_OWN")
    # jmp +7 written over five reached bytes: the three nops behind the jump are the write's own (an overlap, pass 1)
    assert rows[H_OWN]["ranges"] == [[H_OWN + 5, H_OWN + 7]] and rows[H_OWN]["bytes"] == 2
    # E0 00 00 00 written into `mov eax, imm32` would read `loopne` on its own: in its instruction it is a number
    census = {r["write"]["addr"]: r for r in syn3["stats"]["skip"]["census"]}
    assert H_IMM + 1 not in census and "H_IMM" not in {r["name"] for r in syn3["skipped"]}
    assert census[H_OWN]["carries"] == ["jmp"] and census[H_OWN]["result"] == "skips"


def test_a_write_jump_replaces_a_function_only_at_a_function_start(syn3):
    """A write_jump at a 16-aligned address is a whole-function replacement only where a function starts.  In the
    middle of one (the function's own jz lands there) it is a jump out of that function, measured like every other
    write that changes the flow; the same for an address an .rdata dword holds but the function runs through, and
    for an aligned address in bytes that are no code.  An aligned address no source names IS a start when the code
    before it stops and the function in front never reaches it."""
    fn = _by_name(syn3)
    for a in (H_MID + 0x10, H_MIDW + 0x10, H_BLOB + 0x10):
        assert f"FUN_{a:06X}" not in fn, hex(a)
    assert (fn[f"FUN_{H_UNNAMED:06X}"]["kind"], fn[f"FUN_{H_UNNAMED:06X}"]["body"]) == ("entry_jump", "dead")
    assert syn3["stats"]["entry_jump"] == 5                 # H_UNNAMED, H_GAPD, H_PJUMP, H_D, H_R
    for name, a in (("H_MID", H_MID), ("H_MIDW", H_MIDW)):
        (r,) = _unit_rows(syn3, name).values()
        assert [(w["kind"], w["addr"]) for w in r["writes"]] == [("write_jump", a + 0x10)]
        assert (r["kind"], r["gate"], r["function_body"]) == ("write", "always", "runs")
        assert r["ranges"] == [[a + 0x15, a + 0x18]], "what follows the five bytes of the jmp; the jmp itself is the write"
    assert [s["id"] for s in _unit_rows(syn3, "H_MID")[H_MID + 0x10]["inside"]["sites"]] == ["after_the_jump"]
    census = {r["write"]["addr"]: (r["write"]["kind"], r["carries"], r["result"]) for r in syn3["stats"]["skip"]["census"]}
    assert census[H_MID + 0x10] == census[H_MIDW + 0x10] == ("write_jump", ["jmp"], "skips")
    assert census[H_BLOB + 0x10] == ("write_jump", ["jmp"], "unreached")
    assert [(u["name"], u["writes"][0]["addr"]) for u in syn3["stats"]["skip"]["unreached"]] == [("H_BLOB", H_BLOB + 0x10)]
    st = syn3["stats"]
    assert st["weak_starts"] == {"data pointer": 2, "jump target": 2} and st["weak_starts_refuted"] >= 2


def test_a_reference_from_the_bytes_after_a_function_is_of_unknown_origin(syn3):
    """Every caller of H_SELF that anyone can name is redirected -- but a call to it sits in the bytes after its own
    `ret`, which no path from its entry reaches.  That call is not the function's own: it may be a function nothing
    references, so H_SELF is not dead.  It is listed as partly redirected, the reference marked as of unknown origin,
    and our site on that call as a call site that still runs."""
    fn = _by_name(syn3)
    assert "H_SELF" not in fn
    (p,) = [r for r in syn3["partial"] if r["name"] == "H_SELF"]
    assert (p["taken"], p["total"], p["extent"]["end"], p["extent"]["cap"]) == (1, 2, H_SELF + 1, H_SELFC)
    assert [(r["addr"], r["status"], r.get("origin")) for r in p["leftover"]] == [(H_SELF + 4, "live", "unknown")]
    assert p["leftover"][0]["in"] == "unreached bytes after H_SELF (+0x4), origin unknown"
    assert [(s["id"], s["call_site"]) for s in p["call_sites"]["sites"]] == [("on_the_gap_call", H_SELF + 4)]
    # a call from INSIDE the reached body is the function's own, also past an .rdata-held address it runs through
    rec = fn["H_REC"]
    assert (rec["kind"], rec["body"]) == ("refs_redirected", "dead")
    assert sorted((r["addr"], r["status"]) for r in rec["refs"]) == [(H_REC + 0x10, "self"), (H_RECC, "redirected")]


def test_writes_after_a_replaced_bodys_last_byte_are_not_inside_it(syn3):
    """net_control_turn (5.6.2): 18 of Scient's bytes sit past its last reached instruction, in a function nothing
    references.  Such a write is not "inside a body Thinker replaces anyway"; it is listed apart, for neither side."""
    sk = syn3["stats"]["skip"]
    assert sk["in_replaced_bodies"] == 1 and sk["in_replaced_by_kind"] == {"scient": 1}
    (g,) = sk["after_replaced"]
    assert (g["name"], g["end"], g["cap"]) == ("H_GAPD", H_GAPD + 2, H_PALL)
    assert [(w["kind"], w["addr"]) for w in g["writes"]] == [("scient", H_GAPD + 8), ("write_byte", H_GAPD + 9)]
    census = {r["write"]["addr"]: r["result"] for r in sk["census"]}
    assert census[H_GAPD + 9] == "after a replaced body"
    text = T.render_bypass(syn3)
    assert "- Not measured: 1 write(s) inside bodies Thinker replaces anyway (listed above; scient 1)." in text
    assert (f"  - not counted there, nor for any function: scient x1, write_byte x1 at {H_GAPD + 8:#x} .. {H_GAPD + 9:#x}, "
            f"after the last byte a path from the entry of `H_GAPD` reaches ({H_GAPD + 2:#x})") in text


def test_weak_starts_from_a_jump_bound_a_function_or_are_refuted(syn3):
    """A tail jump from another function makes its target a start (H_Q: nothing else names it), so the function in
    front ends there and the target is orphaned with its only jumper.  The same kind of address INSIDE a function
    that runs past it (H_W in H_T) is refuted: it is that function's code, and never listed as an orphan of its own."""
    fn = _by_name(syn3)
    q = fn[f"FUN_{H_Q:06X}"]
    assert (q["kind"], q["body"], q["extent"]["cap_source"]) == ("orphan", "dead", "thinker")
    assert q["how"] == "orphaned: all 1 reference(s) are inside replaced bodies (H_R): 1 jump(s)"
    assert [(s["id"], s["where"]) for s in q["inside"]["sites"]] == [("in_q", "inside")]
    assert f"FUN_{H_W:06X}" not in fn and "H_T" not in fn
    assert "BYPASSED: patches.yaml `g_q` / `in_q`" in T.render_bypass(syn3)


def test_an_option_gated_redirect_is_dead_only_under_its_option(syn3):
    """The same as an option-gated write_jump, for a function replaced by taking its references: the condition is
    the redirect's, and the report says it."""
    r = _by_name(syn3)["H_WHEN"]
    assert (r["kind"], r["body"], r["gate"], r["gates"], r["when"]) == (
        "refs_redirected", "dead", "option", ["cf->when_opt"], "cf->when_opt")
    assert "| `H_WHEN` 0x7f4180 | all references taken -> `mod_when` | full replacement | dead when `cf->when_opt` |" \
        in T.render_bypass(syn3)


def _blob(*vas: int) -> bytes:
    """A stand-in for PRACX's DLL: no PE at all, the given addresses as dwords at odd offsets among other bytes."""
    return b"".join(b"\xAB" * (3 + i) + v.to_bytes(4, "little") for i, v in enumerate(vas)) + b"\xAB" * 5


def test_a_function_pracx_names_is_not_dead_on_the_exes_references_alone(syn3, syn3_run):
    """elev_at: every reference the exe holds is redirected, and PRACX's DLL holds its address in a table of engine
    functions.  Such a function may still be entered from PRACX: its body is `pracx`, not dead -- and what only that
    body calls is not orphaned with it.  A function replaced at its ENTRY stays dead: a call from PRACX lands on
    Thinker's jmp."""
    plain = _by_name(syn3)
    assert (plain["H_PALL"]["body"], plain["H_PHELP"]["kind"], plain["H_PHELP"]["body"]) == ("dead", "orphan", "dead")
    assert syn3["pracx"] is None and plain["H_PALL"]["pracx"] == []
    assert "- PRACX's DLL was not read" in T.render_bypass(syn3)

    refs = T.pracx_refs(_blob(H_PALL, H_PJUMP, 0x12345678, H - 1, H + 0x10000), "prax.dll", H, H + 0x10000)
    assert sorted(refs["refs"]) == [H_PALL, H_PJUMP] and refs["refs"][H_PALL] == [(3, "?")]
    b = syn3_run(refs)
    fn = _by_name(b)
    assert (fn["H_PALL"]["kind"], fn["H_PALL"]["body"], fn["H_PALL"]["body_dead"]) == ("refs_redirected", "pracx", False)
    assert "H_PHELP" not in fn, "its only caller's body may still run"
    assert (fn["H_PJUMP"]["body"], fn["H_PJUMP"]["pracx"]) == ("dead", [{"offset": 11, "section": "?"}])
    assert b["stats"]["body"]["pracx"] == 1 and b["stats"]["body"]["dead"] == syn3["stats"]["body"]["dead"] - 2
    assert b["pracx"] == {"file": "prax.dll", "md5": refs["md5"], "addresses": 2}
    text = T.render_bypass(b)
    assert "1 possibly still reached through PRACX" in text
    assert f"  - `H_PALL` {H_PALL:#x} (?, file offset 0x3): every reference the exe holds is taken or dead, but PRACX may call" in text
    assert f"  - `H_PJUMP` {H_PJUMP:#x} (?, file offset 0xb): the entry is Thinker's jmp" in text
    assert "| `H_PALL` 0x7f4140 | all references taken -> `mod_pall` | full replacement | possibly still reached through PRACX |" in text
    # an orphan PRACX names: its last engine caller is dead, PRACX may still call it
    c = _by_name(syn3_run(T.pracx_refs(_blob(H_PHELP), lo=H, hi=H + 0x10000)))
    assert (c["H_PALL"]["body"], c["H_PHELP"]["kind"], c["H_PHELP"]["body"]) == ("dead", "orphan", "pracx")


def test_what_thinker_replaces_for_the_resolver_is_only_the_plainly_dead(syn3, syn3_run):
    """thinker_resolve's port rule takes "this engine function no longer runs" from this pass: only a body that is
    dead under every option, that Thinker's replacement does not call through, and that PRACX does not name."""
    import thinker_resolve as R
    b = syn3_run(T.pracx_refs(_blob(H_PALL), lo=H, hi=H + 0x10000))
    dead = {n for _lo, _hi, n in R._engine_dead_bodies(b)}
    fn = _by_name(b)
    assert {"H_GAPD", "H_PJUMP", "H_REC", "H_D", "H_R"} <= dead
    assert not dead & {"H_PALL", "H_WHEN", "H_SELF"}
    assert dead == {r["name"] for r in fn.values() if (r["body"], r["gate"]) == ("dead", "always")}
    assert (fn["H_GAPD"]["extent"]["start"], fn["H_GAPD"]["extent"]["end"], "H_GAPD") in R._engine_dead_bodies(b)


# -- the game files the pass reads are held to their known bytes (joined tooling review, item 1) ------------------
def test_the_accepted_game_file_hashes_are_the_repos_own(patches_path):
    """CLEAN_EXE_MD5 / CLEAN_PRACX_MD5 are literals (the re-pin resolver must not read patches.yaml), so they are
    held HERE to the values the patcher and the installer check: the exe bases of patches.yaml's targets, and the
    prax.dll the companion patch requires -- never the one it produces."""
    import apply_patches as ap
    spec = ap._yaml_load(patches_path.read_text(encoding="utf-8"))
    tg, targets = spec["target"], spec["targets"]
    assert set(T.CLEAN_EXE_MD5) == {tg["md5"], tg["pristine_md5"]} == {t["base_md5"] for t in targets.values()}
    assert ap.PRISTINE_MD5 in T.CLEAN_EXE_MD5 and tg["patched_md5"] not in T.CLEAN_EXE_MD5
    assert not set(T.CLEAN_EXE_MD5) & {t["patched_md5"] for t in targets.values() if t.get("patched_md5")}
    companions = [t["companion"]["prax.dll"] for t in targets.values() if "companion" in t]
    assert len(companions) == 2 and set(T.CLEAN_PRACX_MD5) == {c["base_md5"] for c in companions}
    assert not set(T.CLEAN_PRACX_MD5) & {c["patched_md5"] for c in companions}
    prax = ap._yaml_load((patches_path.parent / "patches_prax.yaml").read_text(encoding="utf-8"))
    assert set(T.CLEAN_PRACX_MD5) == {prax["target"]["md5"]}


def test_the_two_clean_exe_bases_give_the_pass_the_same_index(bak_bytes, pristine_bytes, code_index):
    """Why both exe bases are accepted: what the pass reads from the exe is the same from either. The two differ in
    39 bytes, none of them in .text, and the index built from each (.text, every rel32 call and jump by target,
    every dword of the file that names a .text address) is equal."""
    import hashlib
    a, b = bak_bytes, pristine_bytes
    assert {hashlib.md5(a).hexdigest(), hashlib.md5(b).hexdigest()} == set(T.CLEAN_EXE_MD5) and len(a) == len(b)
    diff = [i for i in range(len(a)) if a[i] != b[i]]
    lo, hi = code_index.text_raw
    assert len(diff) == 39 and not any(lo <= i < hi for i in diff)
    other = T.CodeIndex(T.Image(Path("pristine"), b))
    assert (other.lo, other.hi, other.code) == (code_index.lo, code_index.hi, code_index.code)
    assert dict(other.calls) == dict(code_index.calls) and dict(other.jumps) == dict(code_index.jumps)
    assert dict(other._abs) == dict(code_index._abs)


def test_the_two_clean_exe_bases_give_the_pass_the_same_bytes_outside_the_index(need_local, bak_bytes, pristine_bytes, base_img):
    """The rest of what the pass reads from the exe: the bytes at each address the pinned Thinker writes (Image.rd,
    also under footprint) and which section an address lies in.  Equal from either base; where the two bases DO
    differ is read too, so that an equal answer is not one of a comparison that cannot tell them apart."""
    src = need_local(V562_SRC / "patch.cpp", "the Thinker 5.6.2 source (refs/thinker-pr/_v562)").parent
    other = T.Image(Path("pristine"), pristine_bytes)

    def sections(img: T.Image) -> list[tuple]:
        return [(s.Name, s.VirtualAddress, s.Misc_VirtualSize, s.PointerToRawData, s.SizeOfRawData) for s in img.pe.sections]
    assert sections(other) == sections(base_img) and other.base == base_img.base
    writes = [w for w in T.load_thinker(src)["writes"] if w.addr is not None]
    assert len(writes) > 500
    differ = [hex(w.addr) for w in writes if base_img.rd(w.addr, max(6, w.length)) != other.rd(w.addr, max(6, w.length))]
    assert differ == []
    assert base_img.rd(0x668160, 6) != other.rd(0x668160, 6) and base_img.rd(0x682000, 4) != other.rd(0x682000, 4)


def _fake(monkeypatch, *accepted: bytes) -> None:
    """Accept these (small, synthetic) byte strings as the clean exe and the clean PRACX DLL, by their MD5."""
    import hashlib
    ok = {hashlib.md5(x).hexdigest(): "a synthetic stand-in" for x in accepted}
    monkeypatch.setattr(T, "CLEAN_EXE_MD5", ok)
    monkeypatch.setattr(T, "CLEAN_PRACX_MD5", ok)


def _game(tmp_path: Path, monkeypatch, **files: bytes) -> Path:
    """A game folder of small synthetic files (`prax_dll_bak` -> prax.dll.bak ...), made the configured one."""
    g = tmp_path / "game"
    g.mkdir()
    for name, raw in files.items():
        (g / name.replace("_", ".")).write_bytes(raw)
    monkeypatch.setenv("SMACX_GAME_DIR", str(g))
    monkeypatch.setenv("SMACX_EXE_NAME", "terranx.exe")
    return g


CLEAN_DLL, PATCHED_DLL = _blob(0x5919C0, 0x46B1F0), _blob(0x5919C0, 0x46B1F0) + b"patched by our installer"


def test_pracx_is_read_only_as_the_clean_dll(tmp_path, monkeypatch):
    """PRACX's DLL is the clean one by its bytes, wherever it sits: prax.dll.bak beside an install our installer
    patched, prax.dll in one it never touched. The prax.dll our installer has patched is refused -- as the default
    and when it is named -- with the file, its MD5 and the accepted MD5 in the message."""
    import hashlib
    _fake(monkeypatch, CLEAN_DLL)
    clean, patched = hashlib.md5(CLEAN_DLL).hexdigest(), hashlib.md5(PATCHED_DLL).hexdigest()
    g = _game(tmp_path, monkeypatch, prax_dll_bak=CLEAN_DLL, prax_dll=PATCHED_DLL)
    got = T.load_pracx()
    assert (got["file"], got["md5"]) == ("prax.dll.bak", clean) and sorted(got["refs"]) == [0x46B1F0, 0x5919C0]
    with pytest.raises(T.GameFileError) as e:
        T.load_pracx(g / "prax.dll")                              # named, and not the clean one
    assert f"{g / 'prax.dll'}: MD5 {patched}" in str(e.value) and f"Accepted: MD5 {clean}" in str(e.value)
    (g / "prax.dll.bak").unlink()                                 # only the patched DLL is left
    with pytest.raises(T.GameFileError) as e:
        T.load_pracx()
    assert f"{g / 'prax.dll.bak'}: absent; {g / 'prax.dll'}: MD5 {patched}" in str(e.value)
    assert "PRACX's clean DLL was not found" in str(e.value)
    (g / "prax.dll").write_bytes(CLEAN_DLL)                       # an install our installer never touched
    assert (T.load_pracx()["file"], T.load_pracx()["md5"]) == ("prax.dll", clean)
    (g / "prax.dll.bak").write_bytes(PATCHED_DLL)                 # a .bak that is not the original: the clean one is read
    assert T.load_pracx()["file"] == "prax.dll"
    (g / "prax.dll").unlink()
    (g / "prax.dll.bak").unlink()
    with pytest.raises(T.GameFileError, match=r"prax\.dll\.bak: absent; .*prax\.dll: absent"):
        T.load_pracx()


def test_the_exe_is_read_only_as_a_clean_base(tmp_path, monkeypatch):
    """The engine exe: `<exe name>.bak` of the configured game folder, or the file named -- its MD5 one of the clean
    bases, else GameFileError with the file, its MD5 and every accepted MD5. Absent is the same error."""
    import hashlib
    _fake(monkeypatch, b"the clean exe")
    g = _game(tmp_path, monkeypatch, terranx_exe_bak=b"another exe: our patch set is in it")
    with pytest.raises(T.GameFileError) as e:
        T.clean_exe()
    wrong = hashlib.md5(b"another exe: our patch set is in it").hexdigest()
    assert f"the clean engine exe was not found ({g / 'terranx.exe.bak'}: MD5 {wrong}, 35 bytes)" in str(e.value)
    assert f"Accepted: MD5 {hashlib.md5(b'the clean exe').hexdigest()}, a synthetic stand-in" in str(e.value)
    monkeypatch.setenv("SMACX_EXE_NAME", "terranx_PRACX.exe")     # the exe name is configured, and so is the .bak's
    with pytest.raises(T.GameFileError, match=r"terranx_PRACX\.exe\.bak: absent"):
        T.clean_exe()
    with pytest.raises(T.GameFileError, match=r"elsewhere\.exe: absent"):
        T.clean_exe(g / "elsewhere.exe")
    # the bytes decide, not the name
    (g / "terranx_PRACX.exe.bak").write_bytes(b"the clean exe")
    p, raw, h = T.read_clean_file([g / "terranx_PRACX.exe.bak"], T.CLEAN_EXE_MD5, "the clean engine exe")
    assert (p.name, raw, h) == ("terranx_PRACX.exe.bak", b"the clean exe", hashlib.md5(b"the clean exe").hexdigest())


def test_the_bypass_report_refuses_a_game_folder_it_cannot_trust(tmp_path, monkeypatch, capsys, thinker_clone):
    """The conflict report's bypass pass (run / the CLI with --bypass): an absent or wrong exe, or PRACX DLL, ends
    it before anything is measured -- no report with "PRACX's DLL was not read", no verdict from other bytes."""
    _game(tmp_path, monkeypatch, prax_dll=PATCHED_DLL)
    with pytest.raises(T.GameFileError, match="the clean engine exe was not found"):
        T.run(with_bypass=True)
    assert T.main(["--bypass", "--quiet"]) == 2
    assert "refused: the clean engine exe was not found" in capsys.readouterr().err


@pytest.mark.parametrize("module", ["test_thinker_bypassed_hooks.py", "test_faction_active_exit.py"])
def test_the_other_callers_of_the_pass_read_the_exe_through_the_hash_check(module):
    """The two test modules that run bypass() for themselves on the game folder's .bak take it through clean_exe (a
    .bak that is not a clean base fails, instead of being measured) and say outright that they hand it no PRACX DLL."""
    import ast
    text = (Path(__file__).with_name(module)).read_text(encoding="utf-8")
    callers = [ast.get_source_segment(text, f) for f in ast.walk(ast.parse(text)) if isinstance(f, ast.FunctionDef)
               and any(isinstance(n, ast.Call) and ast.unparse(n.func) == "T.bypass" for n in ast.walk(f))]
    assert len(callers) == 1
    assert "img = T.clean_exe(bak_path)" in callers[0] and "T.Image(" not in callers[0]
    assert ", pracx=None)" in callers[0] and "# no PRACX, deliberately: " in callers[0]


def test_the_live_game_files_are_refused_where_the_clean_ones_are_needed(bak_path, prax_bak_path):
    """On the real game folder (read, never copied): the .bak files are the clean ones; the live exe and the live
    prax.dll, where our installer has patched them, are refused by their MD5."""
    import config
    import hashlib
    assert T.clean_exe(bak_path).checked == {"file": bak_path.name, "md5": hashlib.md5(bak_path.read_bytes()).hexdigest()}
    assert T.load_pracx(prax_bak_path)["md5"] in T.CLEAN_PRACX_MD5
    for live, load in ((config.terranx(required=False), T.clean_exe), (prax_bak_path.with_name("prax.dll"), T.load_pracx)):
        if live.is_file() and hashlib.md5(live.read_bytes()).hexdigest() not in {**T.CLEAN_EXE_MD5, **T.CLEAN_PRACX_MD5}:
            with pytest.raises(T.GameFileError, match="MD5 " + hashlib.md5(live.read_bytes()).hexdigest()):
                load(live)
