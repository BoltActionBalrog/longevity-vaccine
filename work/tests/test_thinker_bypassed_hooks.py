r"""uimod.dll hooks that Thinker Mod 5.6.2 bypasses: every one holds a named account (2026-12-20).

THE GAP THIS CLOSES.  Thinker 5.6.2 replaces whole engine functions with its own C++ and calls its own copies
directly.  A hook of uimod.dll at the entry of the engine's function, or inside it, still installs, still passes every
byte check, still logs "on" -- and never runs.  test_faction_active_exit.py holds that for the sites patches.yaml
writes; nothing held it for the hooks the DLL writes at run time, so 5.6.2 took the update prompt's turn start, three
HUD fixes, both camera options and the hover line without a single failing test.

WHAT IS ENUMERATED.  thinker_overlap.py's bypass pass, run on the PINNED Thinker source (refs\thinker, held to the
pin by thinker_source_pin.py), lists every address literal in uimod's sources that lies at the entry of, or inside,
an engine function Thinker replaces, and every one that is a call site Thinker re-points to a wrapper of its own
("calls around").  Each is one item: (engine function, uimod source file, address).

THE ACCOUNTS.  An item the pinned build bypasses and 5.6.1 did not (NEW_562) holds exactly one:

    restored    the hook's work is done on Thinker's path, BY TEST: the account names the test that runs it there
                (Thinker's official bytes with the hook in) and what ties that test to THIS hook -- the hook's
                symbol, which the item's own source file must hold and the test's own source must ask about
                (`m.ran("<object>", "<Symbol>")`: how often execution reached that function), or the item's site,
                which the test's own source must name.  A test that merely exists does not hold an account.
                A hook in ANOTHER file than the item's is accepted only through a declared pairing (PAIRED: the
                engine-side route sites are aivis.cpp's, the stubs inside Thinker's route-finder
                thinkeraivis.cpp's), and the pairing is checked against what no account holds -- see below.
                None of them has been seen in the game yet: the owner's in-game checks come after this round.
    open        nothing does its work under the pinned Thinker; the account names the owner it waits for (OWNERS);
    stood down  not restored under the pinned Thinker by the OWNER'S DECISION; the account names the ruling, which
                is quoted with its date (STAND_DOWNS);
    reads       not a hook: the source only reads or compares the address; the account carries the pattern the line
                must match, so a line that starts WRITING there no longer fits.

A PAIRING (PAIRED) names, for one engine-side item, the ONE hook of another file that restores it and the engine
function that hook's work belongs to.  It holds only when all of this is measured, none of it from the accounts:

    the item    belongs to that engine function: the bypass pass lists the item's address as a CALL of it in the
                clean exe (an item that is such a call is paired through the function it calls, never through the
                one it lies in), or lists the item inside it;
    Thinker's   function that runs in its place (THINKER_FN: the pin table's key for it) is the function the pinned
                thinker.dll's patch_setup installs at every engine call site the pass found re-pointed; for a
                function nothing calls any more (its callers all lie in one replaced body), every call of it in
                the DLL lies in Thinker's replacement of that body;
    the hook    is installed, by the item's Thinker-side file, at a pin-table site INSIDE that function of
                Thinker's (an entry detour: at its entry), by the DLL's own function bounds;
    an entry    detour restores an item the pass lists AT THE ENTRY of the engine function, or one whose pairing
                declares it (`entry=True`: Path_find's four calls of Path::zoc_path, which the detour at the entry of
                the function they call stands for).  For any other item an entry hook is refused: a detour at the
                entry of Thinker's Path_find would otherwise pass for either occupancy test inside it.  A declared
                entry pairing whose hook is not an entry detour is refused too;
    the place   a mid-function item is tied to the hook at ITS OWN place: the n-th item inside the engine function
                (every one the pass lists there, whatever its account says) to the n-th site hooked inside
                Thinker's (every one the Thinker-side file installs there), and as many of the one as of the other
                (Thinker's port keeps the engine's order of the two occupancy tests; which stub DECIDES in which
                search is the route tests' to prove).  It is asked of each pairing alone, so an item cannot take
                the other stub while that stub's own item is open.

The review that asked for this tied the direction pick's occupancy item (0x59AE58, in Path_find) to the
zone-of-control hook and its test, and the file-to-file mapping this replaces accepted it: any thinkeraivis.cpp symbol
some test asked about could "restore" any aivis.cpp item.

Both directions fail: a bypassed item with no account, and an account whose item the pass no longer finds.  An
account whose test does not exist or does not reference its hook, whose owner is not in OWNERS, or whose ruling is
not in STAND_DOWNS, is refused.  Nothing is added here to make a test pass: a hook that newly stops running is a
defect and goes to the owner first.

The functions Thinker replaced BEFORE 5.6.2 (CARRIED) were worked through build by build in the compatibility passes
for 5.5, 5.6 and 5.6.1 (thinkeraivis.cpp, thinkercompat.cpp, pssphere.cpp, hudmovesfix.cpp's action() chain ...); this
module does not re-audit them hook by hook.  It pins the SITES each holds (file and address), so a hook added into
one of those bodies fails here and gets its account -- also when another one left the same body in the same change.
(Measured by diffing the pass over the 5.6.1 and 5.6.2 release sources: 133 items carried, 32 new.)

YIELDS (DECISIONS items 3, 4, 10, 11).  Four places where Thinker carries the same fix and ours stands down; the last
section holds, from both sources, that each is what the notes say.  A yield is final only after the owner's check.

Cost: the pass reads the clean exe once and the Thinker tree once, about 4.5 s, and the pinned thinker.dll is indexed
once for the pairings (thinker_image, about 1.5 s), both module-scoped; every test is a lookup in those two results.
It cannot share test_thinker_overlap.py's (another module, usually another xdist worker).
"""
from __future__ import annotations

import collections
import functools
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "scripts"))

import thinker_overlap as T  # noqa: E402
import version as V  # noqa: E402

import thinker_ports as TP  # noqa: E402

TESTS = Path(__file__).resolve().parent
SRC = ROOT / "src" / "uimod" / "src"
EXEC = "test_thinker_port_exec.py"
ROUTE = "test_thinker_route_exec.py"      # Thinker's official Path_find / Path_move / Path_zoc_path with uimod's install

TABLE = ROOT / "work" / "thinker-repin" / f"thinker_sites_{V.THINKER_SUPPORTED_TAG}.json"     # the pin table

#: an engine-side item restored by a hook that lives in ANOTHER source file: (file, address) -> the one hook a
#: restored account of it may name, and the engine function that hook's work belongs to.  The engine-side sites of
#: the route-finder are aivis.cpp's, their stand-ins inside Thinker's own route-finder thinkeraivis.cpp's.  Declared
#: here, held by `_pairing` against the bypass pass, the pinned thinker.dll and the pin table (the module text).
Pair = collections.namedtuple("Pair", "hook engine entry", defaults=(False,))    # entry: see the module text
PAIRED = {
    ("aivis.cpp", 0x59AE58): Pair("thinkeraivis:StubPathFindOcc1T", "Path_find"),     # the direction pick's occupancy test
    ("aivis.cpp", 0x59B6EF): Pair("thinkeraivis:StubPathFindOcc2T", "Path_find"),     # the search loop's
    ("aivis.cpp", 0x59BFA6): Pair("thinkeraivis:StubPathMoveOccT", "Path_move"),      # Path_move's fallback's
    ("aivis.cpp", 0x59A370): Pair("thinkeraivis:HookThinkerZocPath", "Path_zoc_path"),    # Path::zoc_path's entry
    # Path_find's four calls of Path::zoc_path.  These four were CHECKS, never hooks: the engine-side detour of
    # Path::zoc_path only reads them (each must still call 0x59A370) before it goes in.  One hook restores what all
    # four stood for -- the detour at the entry of Thinker's Path_zoc_path, which every call of Thinker's own
    # Path_find reaches -- so they share its symbol and one test, by design.
    ("aivis.cpp", 0x59A937): Pair("thinkeraivis:HookThinkerZocPath", "Path_zoc_path", entry=True),
    ("aivis.cpp", 0x59AF1A): Pair("thinkeraivis:HookThinkerZocPath", "Path_zoc_path", entry=True),
    ("aivis.cpp", 0x59B45F): Pair("thinkeraivis:HookThinkerZocPath", "Path_zoc_path", entry=True),
    ("aivis.cpp", 0x59B7B1): Pair("thinkeraivis:HookThinkerZocPath", "Path_zoc_path", entry=True),
}
#: engine function -> the pin table's key for Thinker's function that runs in its place (measured: Side.thinker_fn)
THINKER_FN = {"Path_find": "aivis.kThinkerPathFind", "Path_move": "aivis.kThinkerPathMove",
              "Path_zoc_path": "aivis.kThinkerZocPath"}
#: a Thinker-side source file -> the pin table's group its sites are read from (`using namespace thinker_pin::<group>`)
PIN_GROUP = {"thinkeraivis.cpp": "aivis"}
#: said of each of Path_find's four zone-of-control call items, in its account
CHECK_NOT_HOOK = ("a check, not a hook: the engine-side Path::zoc_path detour only read this call before it went in; "
                  "the one detour at the entry of Thinker's Path_zoc_path restores what the four calls stood for, so "
                  "the four share its symbol and one test")

#: who an open item waits for
OWNERS = {
    "owner's visual check":
        "a yield: Thinker 5.6.2 carries the same fix and ours stands down (DECISIONS items 3 and 4); final only "
        "after the owner has seen it in the game",
}

#: the owner's stand-downs: ruling -> (date, the owner's words, what stands down)
STAND_DOWNS = {
    "the stale Moves line after 100 steps in one go":
        ("2026-12-20", "let's just stand down under Thinker. I don't think this is worth it.",
         "hudmovesfix site B, the HUD repaint when a go-to is given up after 100 steps in one go: Thinker's own "
         "Console_veh_turn makes that give-up in the middle of its loop. No hook goes into Thinker's loop and "
         "WrapAction detects no edge; site A (the no-route give-up, at action()'s entry) is untouched"),
}

# `ref` ties a restored account's test to its hook: "<object>:<Symbol>" (a hook function) or an int (the site);
# `note`: what else the account says of its item (CHECK_NOT_HOOK)
Account = collections.namedtuple("Account", "kind what ref note", defaults=(None, None))


def restored(test: str, ref, note: str | None = None) -> Account:
    return Account("restored", test, ref, note)


def open_(owner: str) -> Account:
    return Account("open", owner)


def stood_down(ruling: str) -> Account:
    return Account("stood down", ruling)


def reads(pattern: str) -> Account:
    return Account("reads", pattern)


_TURN = f"{EXEC}::test_the_turn_start_is_raised_for_every_caller"
_MOVE = f"{EXEC}::test_resumed_turn_enters_move_mode"
_PANEL = f"{EXEC}::test_unit_panel_follows_the_unit_at_veh_turn"
_CAMERA = f"{EXEC}::test_click_keeps_view"
_HOVER = f"{EXEC}::test_hover_line_keeps_the_overlay_through_set_center"
_EVERY = f"{EXEC}::test_every_caller_passes_the_hook_once_and_reaches_the_port_untouched"
# the slide rails: the REAL glue (thinkercompat.cpp InstallSlideRails) run on the baked exe and the official DLL;
# restored by test, not yet seen in game
_RAILS = f"{EXEC}::test_the_real_slide_rail_glue_repoints_both_pointers_on_the_baked_exe"
_PORT = "thinkerport:PortEnter"        # the three ports' engine addresses (thinkerport.cpp kPorts): every stub's hook runner
_SITE_B = "the stale Moves line after 100 steps in one go"
# the route-finder (retarget package 1): each engine-side site's stand-in inside Thinker's own route-finder, and the
# test in which that stand-in is the one that decides (restored by test, not yet seen in game)
_OCC1 = (f"{ROUTE}::test_path_find_on_a_cached_table_is_the_direction_picks_stub", "thinkeraivis:StubPathFindOcc1T")
_OCC2 = (f"{ROUTE}::test_path_find_down_a_corridor_is_the_search_loops_stub", "thinkeraivis:StubPathFindOcc2T")
_PMOVE = (f"{ROUTE}::test_path_move_fallback_steps_onto_a_hidden_stack", "thinkeraivis:StubPathMoveOccT")
_ZOCP = (f"{ROUTE}::test_zoc_path_follows_the_owner_rule_for_an_ai_pather", "thinkeraivis:HookThinkerZocPath")
def test_the_attack_flags_call_sites_are_only_compared():
    """The two reads accounts above stand on this: each constant is defined once and used once, in the install's
    compare of the call site with Thinker's call of mod_enemy_veh -- never written, never handed to a writer."""
    code = re.sub(r"//[^\n]*", "", _text(SRC / "thinkeraivis.cpp"))
    for name in ("kVA_EnemyTurnVehCall", "kVA_ConsoleVehTurnCall"):
        uses = re.findall(rf"[^\n]*\b{name}\b[^\n]*", code)
        assert len(uses) == 2 and uses[0].startswith(f"constexpr uintptr_t {name}"), uses
        assert re.fullmatch(rf"\s*(?:const bool chk = )?IsCallTo\(At\({name}\), g_base \+ kModEnemyVeh\) &&", uses[1]), uses


_ZOCCALL = (f"{ROUTE}::test_a_search_follows_the_zoc_path_detour", "thinkeraivis:HookThinkerZocPath")

#: (engine function, uimod source file, address) -> its account.  Measured 2026-12-20 on Thinker 5.6.2.
NEW_562 = {
    # --- BaseWin_on_status 0x41DAD0: Thinker's own handler sits in the base screen's vtable slot
    ("BaseWin_on_status", "rowarrowfix.cpp", 0x41DAD0): open_("owner's visual check"),       # DECISIONS item 3
    # (the two rails accounts: restored BY TEST, not yet seen in game)
    ("BaseWin_on_status", "thinker_sites.h", 0x41DBCB): restored(_RAILS, 0x41DBCB),   # the slide-rail call sites patches.yaml
    ("BaseWin_on_status", "thinker_sites.h", 0x41DC65): restored(_RAILS, 0x41DC65),   # scales: Thinker's two pointers take the thunks
    # --- MapWin_set_center 0x46B1F0
    ("MapWin_set_center", "modernctl.cpp", 0x46B1F0): restored(_CAMERA, "modernctl:OnThinkerSetCenterCamera"),   # the camera options' entry detour
    ("MapWin_set_center", "modernctl.cpp", 0x46B1F5): restored(_CAMERA, "modernctl:OnThinkerSetCenterCamera"),   # ... its resume
    ("MapWin_set_center", "modernctl.cpp", 0x46B2A5): restored(_HOVER, "modernctl:OnThinkerSetCenterHover"),     # the hover line's overlay clear
    ("MapWin_set_center", "modernctl.cpp", 0x46B2F2): restored(_HOVER, "modernctl:OnThinkerSetCenterLeft"),      # ... and its route redraw
    ("MapWin_set_center", "thinkerport.cpp", 0x46B1F0): restored(_EVERY, _PORT),
    # PRACX's table entry is compared, and called through: the engine's entry, which Thinker's jump leads to its own
    ("MapWin_set_center", "mapscroll.cpp", 0x46B1F0): reads(r"RdP<uintptr_t>\(t \+ kTab_MoveMap\) != 0x46B1F0 \|\|"),
    # --- Console_veh_turn 0x513B90
    ("Console_veh_turn", "hudsync.cpp", 0x513B90): restored(_PANEL, "hudsync:OnThinkerVehTurn"),   # hudsync (b): the unit panel follows the unit
    ("Console_veh_turn", "hudsync.cpp", 0x513B96): restored(_PANEL, "hudsync:OnThinkerVehTurn"),
    ("Console_veh_turn", "thinkerport.cpp", 0x513B90): restored(_EVERY, _PORT),
    ("Console_veh_turn", "hudmovesfix.cpp", 0x513E22): stood_down(_SITE_B),   # site B: the go-to given up after
    ("Console_veh_turn", "hudmovesfix.cpp", 0x513E27): stood_down(_SITE_B),   # 100 steps in one go, mid-function
    ("Console_veh_turn", "hudmovesfix.cpp", 0x513E39): stood_down(_SITE_B),
    # the single-player attack flags (owner 2026-12-24) check that enemy_veh's two engine call sites hold Thinker's
    # call of mod_enemy_veh. Both are dead under Thinker (Console_veh_turn is Thinker's own; engine enemy_turn's callers
    # 0x528289 / 0x5295C0 are re-pointed to mod_enemy_turn): the compares prove where Thinker aims them, and the entry
    # detour covers the live callers, Thinker's own. Named constants, compared and never written
    # (test_the_attack_flags_call_sites_are_only_compared holds that)
    ("Console_veh_turn", "thinkeraivis.cpp", 0x513F08): reads(r"^constexpr uintptr_t kVA_ConsoleVehTurnCall = 0x00513F08;"),
    ("enemy_turn", "thinkeraivis.cpp", 0x579703): reads(r"^constexpr uintptr_t kVA_EnemyTurnVehCall   = 0x00579703;"),
    # --- Console_human_turn 0x514050
    ("Console_human_turn", "update.cpp", 0x514050): restored(_TURN, "update:OnThinkerHumanTurn"),   # the update prompt's turn start
    ("Console_human_turn", "thinkerport.cpp", 0x514050): restored(_EVERY, _PORT),
    ("Console_human_turn", "hudsync.cpp", 0x5140B7): restored(_MOVE, "hudsync:OnThinkerHumanTurn"),   # hudsync (a): a resumed turn with a
    ("Console_human_turn", "hudsync.cpp", 0x5140D6): restored(_MOVE, "hudsync:OnThinkerHumanTurn"),   # pending unit enters move mode
    ("Console_human_turn", "hudsync.cpp", 0x5140DE): restored(_MOVE, "hudsync:OnThinkerHumanTurn"),
    ("Console_human_turn", "hudsync.cpp", 0x5140E8): restored(_MOVE, "hudsync:OnThinkerHumanTurn"),
    # --- the breakthrough window: Thinker re-points the three call sites ours re-points (DECISIONS item 4)
    ("StringBox_add_fixup", "techwin.cpp", 0x483F7F): open_("owner's visual check"),
    ("StringBox_add_fixup", "techwin.cpp", 0x48454D): open_("owner's visual check"),
    ("help_tech_info", "techwin.cpp", 0x484447): open_("owner's visual check"),
    # --- the route finder: Thinker 5.6.2 runs its own (Path_find / Path_move / Path_zoc_path, every engine caller
    # re-pointed), so aivis.cpp's engine-side sites never run and are no longer written under Thinker; their work is
    # done by thinkeraivis.cpp's hooks inside Thinker's own functions (restored BY TEST, not yet seen in game)
    ("Path_zoc_path", "aivis.cpp", 0x59A370): restored(*_ZOCP),      # the zone-of-control rule's entry detour
    # Path_find's four calls of Path_zoc_path, which the engine-side detour checks before it goes in: under Thinker
    # its own Path_find's calls reach the hook.  Checks, not hooks -- one symbol and one test for the four (the note)
    ("Path_find", "aivis.cpp", 0x59A937): restored(*_ZOCCALL, CHECK_NOT_HOOK),
    ("Path_find", "aivis.cpp", 0x59AF1A): restored(*_ZOCCALL, CHECK_NOT_HOOK),
    ("Path_find", "aivis.cpp", 0x59B45F): restored(*_ZOCCALL, CHECK_NOT_HOOK),
    ("Path_find", "aivis.cpp", 0x59B7B1): restored(*_ZOCCALL, CHECK_NOT_HOOK),
    ("Path_find", "aivis.cpp", 0x59AE58): restored(*_OCC1),          # the occupancy test of the direction pick ...
    ("Path_find", "aivis.cpp", 0x59B6EF): restored(*_OCC2),          # ... and of the search loop
    ("Path_move", "aivis.cpp", 0x59BFA6): restored(*_PMOVE),         # Path_move's fallback occupancy test
}

#: engine function Thinker replaced (or called around) BEFORE 5.6.2 -> the uimod items the pass lists in it, as
#: "file:ADDRESS" in address order.  Not accounts: the frozen sites, so a hook added into one of these bodies fails
#: here -- and one added while another left the same body, which a count would let through (see the module text).
CARRIED = {
    "Buffer_copy_4": "thinker_sites.h:4AE710",
    "Buffer_set_font": "thinker_sites.h:40F8F8 thinkerchain_core.h:40F8F8",
    "Buffer_write_l_3": "thinker_sites.h:415AD8 thinkerchain_core.h:415AD8",
    "action": "hudmovesfix.cpp:4CF740",
    "action_airdrop": "aivis.cpp:4CC360 thinkeraivis.cpp:4CC360 aivis.cpp:4CCFC3",
    "action_arty": "aivis.cpp:4CD090 aivis.cpp:4CD268 aivis.cpp:4CD272 aivis.cpp:4CD2A3 aivis.cpp:4CD2AD",
    "action_destroy": "aivis.cpp:4CAA50 thinkeraivis.cpp:4CAA50 aivis.cpp:4CAA7C aivis.cpp:4CACB7 aivis.cpp:4CACC2"
                      " aivis.cpp:4CACEF aivis.cpp:4CACF2 aivis.cpp:4CACFD",
    "action_go_to": "hudmovesfix.cpp:4CB548 hudmovesfix.cpp:4CB550 hudmovesfix.cpp:4CB558",
    "amovie_project_2": "movie.cpp:403BE0",
    "auto_save": "update.cpp:5ABD20",
    "base_compute": "pssphere.cpp:4EC3B0",
    "base_energy": "pssphere.cpp:4EB560",
    "battle_fight": "aivis.cpp:4CACFD",
    "battle_fight_2": "aivis.cpp:506AF0 aivis.cpp:506B7B aivis.cpp:506D2B aivis.cpp:50700F aivis.cpp:5070C6"
                      " aivis.cpp:5070CE aivis.cpp:5070DB aivis.cpp:5070E4 aivis.cpp:507121 aivis.cpp:5071A7"
                      " aivis.cpp:5071B0 aivis.cpp:5071BD aivis.cpp:5073BC aivis.cpp:507E72 aivis.cpp:50834C"
                      " aivis.cpp:5083D9 aivis.cpp:5084A8 aivis.cpp:5084AE aivis.cpp:5087F7 aivis.cpp:508B92",
    "can_arty": "aivis.cpp:5C0DB0",
    "communicate": "aivis.cpp:5503E1 aivis.cpp:55046F aivis.cpp:5505EB",
    "control_turn": "update.cpp:527661 update.cpp:52826E update.cpp:5282C9",
    "crt_strcat": "pssphere.cpp:408DBD",
    "desktop_init": "prefs.cpp:58EE60",
    "do_fungal_towers": "aivis.cpp:5230BA",
    "do_withdrawal": "aivis.cpp:548F80 aivis.cpp:5491A3",
    "drone_riot": "riotfix.cpp:4F5553 riotfix.cpp:4F55F9 riotfix.cpp:4F561B",
    "drop_range": "aivis.cpp:500320",
    "enemy_move": "aivis.cpp:579362 thinkeraivis.cpp:579362",
    "enemy_turn": "netsync.cpp:579510",
    "enemy_veh": "aivis.cpp:579362 thinkeraivis.cpp:579362",
    "faction_upkeep": "netsync.cpp:527290 thinkeraivis.cpp:527290",
    "get_noun": "leaderfree.cpp:50B930",
    "goody_box": "aivis.cpp:57B813",
    "is_sensor": "aivis.cpp:5BF010",
    "multiplayer_init": "update.cpp:58DBAA",
    "net_upkeep": "netsync.cpp:52918F netsync.cpp:5295C0 thinkeraivis.cpp:5295C0 netsync.cpp:52982C"
                  " netsync.cpp:529B48",
    "order_veh": "aivis.cpp:5947C0 thinkeraivis.cpp:5947C0 aivis.cpp:595B6E aivis.cpp:595B75 aivis.cpp:595B7C"
                 " aivis.cpp:595B82 aivis.cpp:595B8A aivis.cpp:5969B7 aivis.cpp:5969D2 aivis.cpp:596AC9"
                 " aivis.cpp:5978FB aivis.cpp:59791F aivis.cpp:59793F aivis.cpp:59794D aivis.cpp:598D3E",
    "prefs_get_2": "movie.cpp:59DB40",
    "probe": "leaderfree.cpp:59F120 leaderfree.cpp:5A29B9 leaderfree.cpp:5A2A3E leaderfree.cpp:5A3C74"
             " leaderfree.cpp:5A3C96 leaderfree.cpp:5A3CA0 leaderfree.cpp:5A3CE3 leaderfree.cpp:5A3D36"
             " leaderfree.cpp:5A3D40",
    "setup_player": "leaderfree.cpp:5B0E00 leaderfree.cpp:5B1688 leaderfree.cpp:5B1691 leaderfree.cpp:5B1757"
                    " leaderfree.cpp:5B1AE6",
    "speed": "aivis.cpp:5C1540 thinkeraivis.cpp:5C1540",
    "spot_all": "aivis.cpp:5B6260 aivis.cpp:5B63A1 aivis.cpp:5B743D aivis.cpp:5B7631 aivis.cpp:5B7810"
                " aivis.cpp:5B7FCA aivis.cpp:5B84A0",
    "spot_loc": "aivis.cpp:5B5AD0",
    "spot_stack": "aivis.cpp:5B58E0",
    "stack_fix": "aivis.cpp:5B8E10 thinkeraivis.cpp:5B8E10",
    "synch_bit": "aivis.cpp:591E50",
    "territory": "aivis.cpp:55ED62",
    "top_menu": "update.cpp:58E722",
    "veh_init": "aivis.cpp:5C04EE",
    "veh_skip": "aivis.cpp:5C1D20 thinkeraivis.cpp:5C1D20 aivis.cpp:5C1D39",
    "wake_stack": "aivis.cpp:5B6060",
    "whose_territory": "aivis.cpp:4E3EF0",
    "zoc_any": "aivis.cpp:5C89F0",
}


def _sites(text: str) -> set:
    return {(f, int(va, 16)) for f, va in (x.rsplit(":", 1) for x in text.split())}


# ---------------------------------------------------------------- the measurement

def items(b: dict, lv: dict) -> dict:
    """(engine function, file, address) -> [(where, line, code)] for every uimod literal the pass finds bypassed: at
    the entry of or inside a replaced function, or at a call site Thinker re-points to its own wrapper."""
    out = collections.defaultdict(list)
    for r in b["functions"]:
        for d in r["inside"]["dll"]:
            out[(r["name"], d["file"], d["literal"])].append((d["where"], d["line"], d["code"]))
    by = collections.defaultdict(list)
    for d in lv["dll"]:
        by[d["literal"]].append(d)
    for r in b["partial"]:
        for x in r["refs"]:
            if x["status"] == "redirected":
                for d in by.get(x["addr"], []):
                    out[(r["name"], d["file"], d["literal"])].append(("call site", d["line"], d["code"]))
    return dict(out)


class Side:
    '''What a pairing is checked against, none of it read from an account: the bypass pass's record of every engine
    function Thinker replaces (its call sites in the clean exe, and which of them Thinker re-points), the pinned
    thinker.dll (what its patch_setup installs at an engine site, its functions' bounds and callers: thinker_image),
    the pin table, and the Thinker-side sources' own install statements.  Plain data, so a test can hand `audit` a
    changed copy (`but`) and show which fact a pairing stands on.'''

    def __init__(self, functions: dict, table: dict, im, fn_keys: dict | None = None, sources: Path = SRC):
        self.functions, self.table, self.im, self.sources = functions, table, im, sources
        self.fn_keys = THINKER_FN if fn_keys is None else fn_keys

    def but(self, **kw) -> "Side":
        new = Side(self.functions, self.table, self.im, self.fn_keys, self.sources)
        for k, v in kw.items():
            assert hasattr(new, k), k
            setattr(new, k, v)
        return new

    def engine_of(self, key: tuple) -> str:
        '''The engine function an item's work belongs to: the one it CALLS when the pass lists its address as a call
        of a replaced function, else the one it lies in.'''
        called = sorted(n for n, r in self.functions.items()
                        if any(x["addr"] == key[2] and x["type"] == "call" for x in r.get("refs") or ()))
        return called[0] if len(called) == 1 else key[0]

    def rva(self, key: str) -> int | None:
        v = self.table.get(key)
        return int(v, 16) if isinstance(v, str) and re.fullmatch(r"0x[0-9A-Fa-f]+", v) else None

    def thinker_fn(self, engine: str, _seen: tuple = ()) -> tuple[int | None, str]:
        '''(the RVA of Thinker's function that runs in place of this engine function, "") or (None, why not).'''
        rec, key = self.functions.get(engine), self.fn_keys.get(engine)
        if rec is None:
            return None, f"the bypass pass does not list {engine} as a function Thinker replaces"
        if key is None or self.rva(key) is None:
            return None, f"no pin-table key names Thinker's {engine} (THINKER_FN: {key!r})"
        fn = self.rva(key)
        if fn not in self.im.entries:
            return None, f"{key} = +{fn:X} is not the entry of a function of the pinned thinker.dll"
        refs = rec.get("refs") or []
        if refs and all(x["status"] == "redirected" and x["type"] == "call" for x in refs):
            # every engine call site is re-pointed: what the DLL's patch_setup installs at each of them
            got = {x["addr"]: sorted({f for f, _k in self.im.install_list.get(x["addr"], [])}) for x in refs}
            wrong = {f"0x{a:X}": [f"+{f:X}" for f in fs] for a, fs in got.items() if fs != [fn]}
            if wrong:
                return None, (f"{key} = +{fn:X} is not what the pinned thinker.dll installs at the engine's call "
                              f"site(s) of {engine}: {wrong}")
            return fn, ""
        inside = {x.get("dead_in_name") for x in refs}
        if refs and all(x["status"] == "dead" and x["type"] == "call" for x in refs) and len(inside) == 1:
            # nothing live calls it: every call lies in ONE replaced body, and Thinker's lies in that body's replacement
            outer = next(iter(inside))
            if outer in _seen or outer == engine:
                return None, f"{engine} is called only from itself"
            ofn, why = self.thinker_fn(outer, _seen + (engine,))
            if why:
                return None, why
            callers = self.im.callers(fn)
            out = sorted(c for c in callers if self.im.func_of(c)[0] != ofn)
            if not callers or out:
                return None, (f"{key} = +{fn:X} is not called only from Thinker's {outer} (+{ofn:X}), as the engine's "
                              f"{engine} is called only from its {outer}: {len(callers)} call(s), "
                              f"{[f'+{c:X}' for c in out]} outside")
            return fn, ""
        return None, (f"how Thinker takes {engine} ({rec.get('kind')}) is not one this check measures: neither every "
                      f"call site re-pointed, nor every call inside one replaced body")

    def where(self, key: tuple) -> str:
        '''Where the bypass pass lists the item in the function it lies in ("entry", "inside"; "" when it lists it in
        none, e.g. a re-pointed call site): from the pass, not from an account.'''
        rec = self.functions.get(key[0]) or {}
        return ", ".join(sorted({d["where"] for d in (rec.get("inside") or {}).get("dll", ())
                                 if d["file"] == key[1] and d["literal"] == key[2]}))

    def items_inside(self, engine: str, file: str) -> list[int]:
        '''The addresses of every item of this uimod file inside the engine function (not at its entry, and no call of
        another replaced function), in address order: from the bypass pass, not from an account.'''
        return sorted({d["literal"] for d in self.functions[engine]["inside"]["dll"]
                       if d["file"] == file and d["where"] != "entry"
                       and self.engine_of((engine, file, d["literal"])) == engine})

    def sites_inside(self, obj: str, fn: int) -> list[int]:
        '''The RVAs of every mid-function site the Thinker-side file hooks inside this function of Thinker's, in order.'''
        syms = re.findall(r"\bsiteJmp\(\s*k\w+\s*,\s*\w+\s*,\s*&(\w+)\s*\)", _code(self.sources / f"{obj}.cpp"))
        sites = [rva for rva, entry, _why in (self.hook_site(obj, sym) for sym in syms) if rva is not None and not entry]
        return sorted(rva for rva in sites if self.im.func_of(rva)[0] == fn)

    def hook_site(self, obj: str, sym: str) -> tuple[int | None, bool, str]:
        '''(the RVA the Thinker-side file installs this hook at, is it an entry detour, "") or (None, False, why).'''
        code, group = _code(self.sources / f"{obj}.cpp"), PIN_GROUP.get(f"{obj}.cpp")
        if group is None:
            return None, False, f"{obj}.cpp is not a file whose sites the pin table holds (PIN_GROUP)"
        if len(re.findall(rf"&{re.escape(sym)}\b", code)) != 1:
            return None, False, f"{obj}.cpp does not install `{sym}` exactly once"
        mid = re.search(rf"\bsiteJmp\(\s*(k\w+)\s*,\s*\w+\s*,\s*&{re.escape(sym)}\s*\)", code)
        entry = re.search(rf"\bDetourEntryN\(\s*g_base\s*\+\s*(k\w+)\s*,\s*\w+\s*,\s*&{re.escape(sym)}\s*\)", code)
        m = mid or entry
        if not m:
            return None, False, f"{obj}.cpp installs `{sym}` by neither siteJmp(<site>, ...) nor DetourEntryN(g_base + <fn>, ...)"
        rva = self.rva(f"{group}.{m.group(1)}")
        if rva is None:
            return None, False, f"the pin table holds no offset {group}.{m.group(1)}"
        return rva, bool(entry), ""


#: the Side of this module's one measurement (the `found` fixture's); `audit` reads it when it is handed none.  No
#: Side at all refuses every pairing: an account that cannot be checked is not accepted.
_MEASURED: dict = {}


@pytest.fixture(scope="module")
def found(need_local, bak_path, thinker_clone) -> dict:
    import thinker_image as TI
    src = thinker_clone                # held to the pin by conftest: a clone on another tag fails there, by name
    assert src == T.THINKER_SRC
    img = T.clean_exe(bak_path)        # by its MD5: the account is of the clean engine, not of whatever is in the .bak
    idx = T.CodeIndex(img)
    lv = T.load_lv(idx)
    # no PRACX, deliberately: with its DLL a replaced body whose entry PRACX holds reads "pracx" (may still run), without
    # it "dead"; here every bypassed hook is to be accounted for, so nothing is excused on PRACX's account
    b = T.bypass(T.load_thinker(src), src, img, lv, idx, pracx=None)
    dll = need_local(T.pinned_thinker_dll(), "the pinned Thinker release (refs/thinker-release, or SMACX_THINKER_DLL)")
    _MEASURED["side"] = Side({r["name"]: r for r in b["functions"]},
                             json.loads(TABLE.read_text(encoding="utf-8"))["table"], TI.load(dll))
    return items(b, lv)


@pytest.fixture(scope="module")
def side(found) -> Side:
    return _MEASURED["side"]


@functools.lru_cache(maxsize=None)
def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n") if path.is_file() else ""


def _code(path: Path) -> str:
    """A C++ source without its // comments (a symbol a comment mentions is not a symbol the file holds)."""
    return re.sub(r"//[^\n]*", "", _text(path))


def _test_source(name: str) -> str | None:
    """The named test function's own source (its `def` to the next top-level statement), or None when there is no
    such test."""
    f, _, fn = name.partition("::")
    if not fn:
        return None
    m = re.search(rf"^def {re.escape(fn)}\(.*?(?=^[^\s#)\]}}]|\Z)", _text(TESTS / f), re.M | re.S)
    return m.group(0) if m else None


def _test_exists(name: str) -> bool:
    return _test_source(name) is not None


def _pairing(key: tuple, pair: Pair, side: Side | None) -> str:
    """What is wrong with a declared pairing of an item with a hook of another file ("" when it holds): see PAIRED
    and the module text.  Everything here is measured; nothing is read from the account."""
    if side is None:
        return "its pairing cannot be checked: the Thinker side was not measured"
    obj, _, sym = pair.hook.partition(":")
    engine = side.engine_of(key)
    if engine != pair.engine:
        return (f"is paired through {pair.engine}, but the item " +
                (f"is a call of {engine}: a call's pairing goes through the function it calls" if engine != key[0]
                 else f"lies in {key[0]} and is no call of {pair.engine}"))
    fn, why = side.thinker_fn(engine)
    if why:
        return why
    rva, entry, why = side.hook_site(obj, sym)
    if why:
        return why
    at = side.im.func_of(rva)[0]
    if at != fn or (entry and rva != fn):
        return (f"{sym} is installed at +{rva:X}, in Thinker's function at +{at:X}: not {'at the entry of' if entry else 'inside'} "
                f"its {engine} (+{fn:X}), which runs in place of the engine function the item belongs to")
    where = side.where(key)
    if entry and where != "entry" and not pair.entry:
        return (f"{sym} is an entry detour (of Thinker's {engine}, +{fn:X}), but the pass lists the item "
                f"{repr(where) if where else 'nowhere'} in {key[0]}, not at its entry: an entry hook stands for a "
                f"mid-function item only when the pairing declares it (Pair(..., entry=True))")
    if pair.entry and not entry:
        return f"the pairing declares an entry detour, but {sym} is installed inside Thinker's {engine} (+{rva:X})"
    if not entry and engine == key[0]:                 # a mid-function hook for a mid-function item: at its own place
        items, sites = side.items_inside(engine, key[1]), side.sites_inside(obj, fn)
        if len(items) != len(sites) or len(set(sites)) != len(sites) or key[2] not in items:
            return (f"which hook is its own cannot be told: {key[1]} has {len(items)} item(s) inside {engine} "
                    f"({[f'0x{a:X}' for a in items]}), {obj}.cpp hooks {len(sites)} site(s) inside Thinker's "
                    f"({[f'+{r:X}' for r in sites]})")
        n, own = sites.index(rva) + 1, items.index(key[2]) + 1
        if n != own:
            return (f"{sym} is at site {n} of the {len(sites)} hooked inside Thinker's {engine} (+{rva:X}), and the item is "
                    f"number {own} of the {len(items)} inside the engine's: its own hook is the one at +{sites[own - 1]:X}")
    return ""


def _tie(key: tuple, acc: Account, pairs: dict | None = None, side: Side | None = None) -> str:
    """What is wrong with a restored account's tie between its test and its hook ("" when it holds)."""
    pairs = PAIRED if pairs is None else pairs
    side = _MEASURED.get("side") if side is None else side
    body = _test_source(acc.what)
    if isinstance(acc.ref, int):                       # a site: the item's own address, named by the test itself
        if acc.ref != key[2]:
            return f"names the site 0x{acc.ref:X}, not its own 0x{key[2]:X}"
        return "" if re.search(rf"\b0x0*{acc.ref:X}\b", body, re.I) else f"its test never names the site 0x{acc.ref:X}"
    obj, _, sym = str(acc.ref or "").partition(":")
    if not sym:
        return f"names no hook symbol and no site ({acc.ref!r})"
    pair = pairs.get((key[1], key[2])) if f"{obj}.cpp" != key[1] else None
    if f"{obj}.cpp" != key[1] and (pair is None or pair.hook.partition(":")[0] != obj):
        return f"names a hook of {obj}.cpp, but the item is {key[1]}'s"      # another file's, and no pairing with it
    if not re.search(rf"\b{re.escape(sym)}\b", _code(SRC / f"{obj}.cpp")):
        return f"{obj}.cpp holds no `{sym}`"
    if f'.ran("{obj}", "{sym}")' not in body:
        return f"its test never asks whether {obj}.cpp's {sym} ran"
    if pair is None:
        return ""                                      # the item's own file holds the hook
    if acc.ref != pair.hook:
        return f"names {sym}, but the item's declared pairing (PAIRED) is with {pair.hook.partition(':')[2]}"
    return _pairing(key, pair, side)


def audit(found: dict, new: dict = NEW_562, carried: dict = CARRIED, owners: dict = OWNERS,
          stand_downs: dict = STAND_DOWNS, pairs: dict | None = None, side: Side | None = None) -> list[str]:
    """Everything wrong between what the pass finds and what is accounted for ([] when they agree).  `pairs` /
    `side`: the declared pairings and what they are checked against (PAIRED, and the module's own measurement)."""
    pairs = PAIRED if pairs is None else pairs
    side = _MEASURED.get("side") if side is None else side
    bad = []
    spec = lambda k: f"{k[1]} 0x{k[2]:X} in {k[0]}"  # noqa: E731
    show = lambda sites: sorted(f"{f} 0x{va:X}" for f, va in sites)  # noqa: E731
    inside = collections.defaultdict(set)
    for k in found:
        if k not in new:
            inside[k[0]].add((k[1], k[2]))
    for k in sorted(found, key=lambda k: (k[2], k[1])):
        if k not in new and k[0] not in carried:
            bad.append(f"NO ACCOUNT: {spec(k)} ({found[k][0][0]}, line {found[k][0][1]}) is bypassed by Thinker "
                       f"{V.THINKER_SUPPORTED_VERSION} -- restore it on Thinker's path with a test that runs it "
                       f"there, or bring it to the owner; never add an account to pass")
    for fn, text in sorted(carried.items()):
        want, got = _sites(text), inside.get(fn, set())
        if got != want:
            bad.append(f"CARRIED SITES: {fn}: added {show(got - want)}, gone {show(want - got)} ({len(got)} uimod "
                       f"item(s), {len(want)} pinned) -- a hook added into a body Thinker replaces needs its own "
                       f"account in NEW_562; one that left it is dropped here, with what changed")
    for k, acc in sorted(new.items(), key=lambda kv: (kv[0][2], kv[0][1])):
        if k not in found:
            bad.append(f"STALE ACCOUNT: {spec(k)} is no longer bypassed (or no longer in the source) -- drop it and "
                       f"say what changed")
            continue
        if acc.kind == "restored":
            if not _test_exists(acc.what):
                bad.append(f"NO SUCH TEST: {spec(k)} is accounted as restored by `{acc.what}`, which does not exist")
            elif _tie(k, acc, pairs, side):
                bad.append(f"TEST NOT TIED TO THE HOOK: {spec(k)} is accounted as restored by `{acc.what}`, but "
                           f"{_tie(k, acc, pairs, side)}")
        elif acc.kind == "open":
            if acc.what not in owners:
                bad.append(f"NO SUCH OWNER: {spec(k)} is open with owner {acc.what!r}, not one of {sorted(owners)}")
        elif acc.kind == "stood down":
            date, words, what = stand_downs.get(acc.what, ("", "", ""))
            if not (re.fullmatch(r"\d{4}-\d\d-\d\d", date) and words.strip() and what.strip()):
                bad.append(f"NO SUCH RULING: {spec(k)} stands down by {acc.what!r}, which is not a dated, quoted "
                           f"ruling of the owner's in STAND_DOWNS")
        elif acc.kind == "reads":
            miss = [ln for _w, ln, code in found[k] if not re.search(acc.what, code)]
            if miss:
                bad.append(f"NOT A PLAIN READ: {spec(k)}, line(s) {miss}, no longer match `{acc.what}`")
        else:
            bad.append(f"UNKNOWN KIND: {spec(k)}: {acc.kind!r}")
    for fk in sorted(set(pairs) - {(k[1], k[2]) for k in new}):
        bad.append(f"STALE PAIRING: {fk[0]} 0x{fk[1]:X} is paired with {pairs[fk].hook}, but no account is its")
    return bad


# ---------------------------------------------------------------- the accounts hold

def test_every_bypassed_hook_holds_an_account(found):
    assert len(found) == len(NEW_562) + sum(len(_sites(v)) for v in CARRIED.values()) == 169
    assert all(len(_sites(v)) == len(v.split()) for v in CARRIED.values()), "no site listed twice"
    bad = audit(found)
    assert not bad, "\n".join(bad)


def test_the_route_finder_hooks_are_restored_inside_thinkers_route_finder(found):
    """The three AI perception stubs and the zone-of-control calls: bypassed in the engine, each restored by its own
    stand-in inside Thinker's route-finder, by the test in which that stand-in decides. (The route-finder package,
    joined 2026-12-20; until then all eight were open with that package as their owner.)"""
    route = {k: a for k, a in NEW_562.items() if k[0] in ("Path_find", "Path_move", "Path_zoc_path")}
    assert {k[2] for k in route} >= {0x59AE58, 0x59B6EF, 0x59BFA6, 0x59A370} and len(route) == 8
    assert all(a.kind == "restored" and a.what.startswith(ROUTE + "::") and k[1] == "aivis.cpp" and k in found
               for k, a in route.items())
    # the four zone-of-control call sites inside Path_find, and the function they call
    assert {k[2] for k in route} - {0x59AE58, 0x59B6EF, 0x59BFA6} == {0x59A370, 0x59A937, 0x59AF1A, 0x59B45F, 0x59B7B1}
    # each occupancy site has its OWN stub and its own test; the five zone-of-control items share the one hook
    by_hook = collections.defaultdict(set)
    for k, a in route.items():
        by_hook[a.ref].add(k[2])
    assert by_hook == {"thinkeraivis:StubPathFindOcc1T": {0x59AE58}, "thinkeraivis:StubPathFindOcc2T": {0x59B6EF},
                       "thinkeraivis:StubPathMoveOccT": {0x59BFA6},
                       "thinkeraivis:HookThinkerZocPath": {0x59A370, 0x59A937, 0x59AF1A, 0x59B45F, 0x59B7B1}}
    assert len({a.what for a in route.values()}) == 5
    # each account names exactly the hook its declared pairing does, and all eight are paired (no other item is)
    assert {(k[1], k[2]): a.ref for k, a in route.items()} == {fk: p.hook for fk, p in PAIRED.items()}
    # the four call items say why they share one symbol and one test: they were checks, not hooks
    noted = {k[2] for k, a in NEW_562.items() if a.note}
    assert noted == {0x59A937, 0x59AF1A, 0x59B45F, 0x59B7B1}
    assert all(a.note == CHECK_NOT_HOOK and a.what == _ZOCCALL[0] for k, a in route.items() if k[2] in noted)
    assert CHECK_NOT_HOOK.startswith("a check, not a hook: ") and "share its symbol and one test" in CHECK_NOT_HOOK
    # every one of those hooks is installed over Thinker's code by thinkeraivis.cpp, and nowhere else
    half = _code(SRC / "thinkeraivis.cpp")
    for hook in ("StubPathFindOcc1T", "StubPathFindOcc2T", "StubPathMoveOccT", "HookThinkerZocPath"):
        assert len(re.findall(rf"&{hook}\b", half)) == 1, hook
        assert not re.search(rf"\b{hook}\b", _code(SRC / "aivis.cpp"))
    # ... and under Thinker the engine-side sites these accounts are for are not written at all
    assert _test_exists(f"{ROUTE}::test_the_engine_route_sites_are_never_installed_under_thinker")


def test_what_is_restored_and_what_is_open():
    """The package's result in one place: a change of either set is a change of what a player gets under Thinker."""
    by = collections.defaultdict(set)
    for (fn, f, va), a in NEW_562.items():
        by[(a.kind, a.what.split("::")[-1])].add((f, va))
    assert {k for k in by if k[0] == "open"} == {("open", o) for o in OWNERS}
    assert {k for k in by if k[0] == "stood down"} == {("stood down", r) for r in STAND_DOWNS}
    assert by[("stood down", _SITE_B)] == {("hudmovesfix.cpp", va) for va in (0x513E22, 0x513E27, 0x513E39)}
    assert by[("open", "owner's visual check")] == {("rowarrowfix.cpp", 0x41DAD0), ("techwin.cpp", 0x483F7F),
                                                     ("techwin.cpp", 0x48454D), ("techwin.cpp", 0x484447)}
    # 24 restored: the 16 of the ports package (the entry hooks and the rails) and the route-finder's 8
    assert sum(a.kind == "restored" for a in NEW_562.values()) == 24 and sum(a.kind == "reads" for a in NEW_562.values()) == 3
    assert collections.Counter(a.what.split("::")[0] for a in NEW_562.values() if a.kind == "restored") == {EXEC: 16, ROUTE: 8}
    # every restoring test is one that runs Thinker's official bytes with the hook in
    assert {a.what.split("::")[0] for a in NEW_562.values() if a.kind == "restored"} == {EXEC, ROUTE}


def test_site_b_stands_down_by_the_owners_ruling():
    """hudmovesfix site B under a Thinker that runs its own Console_veh_turn: not written, not hooked anywhere else,
    and both the account and the player's log line say it is the owner's stand-down, with its date -- not "open",
    not "not covered"."""
    date, words, what = STAND_DOWNS[_SITE_B]
    assert (date, words) == ("2026-12-20", "let's just stand down under Thinker. I don't think this is worth it.")
    assert "No hook goes into Thinker's loop" in what and "site A" in what
    src = _code(SRC / "hudmovesfix.cpp")
    assert "const bool thinkerVehTurn = ThinkerOwnsEngineFunction(kPortVehTurn);" in src
    assert "(!thinkerVehTurn && !WriteJmp(At(kVA_SiteB), kSiteBLen, &StubCancelAfterRetries))" in src
    assert src.count("kVA_SiteB") == 2 and "ThinkerPortHook" not in src, "site B: one write, never under Thinker; no port hook"
    lines = re.findall(r'UimodLog\(((?:\s*"[^"\n]*")+)\)', src)
    said = ["".join(re.findall(r'"([^"\n]*)"', ln)) for ln in lines]
    down = [ln for ln in said if "100 steps in one go" in ln]
    assert len(down) == 2 and all("stands down under Thinker Mod" in ln and f"(the owner's decision, {date})" in ln
                                  for ln in down), down
    assert not any("NOT covered" in ln or "not covered" in ln or "open" in ln for ln in said)
    # site A is untouched: the engine's site, or the chain at action()'s entry under the pinned Thinker
    assert "thinkerAction ? WriteJmp(entry, 5, &WrapAction)" in src
    assert ": WriteJmp(At(kVA_SiteA), kSiteALen, &StubGoToGivenUp);" in src


# ---------------------------------------------------------------- ... and the audit fails in both directions

def _one(found):
    return next(k for k in sorted(found) if k in NEW_562 and NEW_562[k].kind == "restored")


def test_a_bypassed_hook_without_an_account_fails(found):
    k = ("Console_human_turn", "update.cpp", 0x514050)
    bad = audit(found, {a: b for a, b in NEW_562.items() if a != k})
    assert len(bad) == 1 and bad[0].startswith("NO ACCOUNT: update.cpp 0x514050 in Console_human_turn (entry, line ")
    # a hook newly written into a body Thinker replaced long ago: its function's pinned count moves
    more = dict(found)
    more[("order_veh", "newfix.cpp", 0x594800)] = [("inside", 12, "constexpr uintptr_t kVA_New = 0x594800;")]
    bad = audit(more)
    assert len(bad) == 1 and bad[0].startswith("CARRIED SITES: order_veh: added ['newfix.cpp 0x594800'], gone [] (16 ")
    # ... the same, while another hook leaves that body: the count stands, the sites do not (the review's case)
    gone = next(a for a in sorted(found) if a[0] == "order_veh")
    swapped = {a: b for a, b in more.items() if a != gone}
    assert sum(a[0] == "order_veh" for a in swapped) == sum(a[0] == "order_veh" for a in found) == 15
    bad = audit(swapped)
    assert len(bad) == 1 and bad[0].startswith(
        f"CARRIED SITES: order_veh: added ['newfix.cpp 0x594800'], gone ['{gone[1]} 0x{gone[2]:X}'] (15 uimod item(s), 15 pinned)")
    # ... and one into a function no account knows at all
    more = dict(found)
    more[("Console_set_view", "newfix.cpp", 0x511480)] = [("entry", 12, "constexpr uintptr_t kVA_SetView = 0x511480;")]
    assert [b[:60] for b in audit(more)] == ["NO ACCOUNT: newfix.cpp 0x511480 in Console_set_view (entry, line 12)"[:60]]


def test_an_account_for_a_hook_that_is_not_bypassed_fails(found):
    k = _one(found)
    bad = audit({a: b for a, b in found.items() if a != k})
    assert len(bad) == 1 and bad[0].startswith("STALE ACCOUNT: ")
    bad = audit(found, {**NEW_562, ("Console_human_turn", "update.cpp", 0x514051): restored(_TURN, "update:OnThinkerHumanTurn")})
    assert len(bad) == 1 and bad[0].startswith("STALE ACCOUNT: update.cpp 0x514051")
    # a carried function that lost a hook, too
    k = next(a for a in sorted(found) if a[0] == "order_veh")
    bad = audit({a: b for a, b in found.items() if a != k})
    assert len(bad) == 1 and bad[0].startswith(f"CARRIED SITES: order_veh: added [], gone ['{k[1]} 0x{k[2]:X}'] (14 ")


def test_an_account_naming_a_test_that_does_not_exist_is_refused(found):
    k = _one(found)
    for name in (f"{EXEC}::test_no_such_test", "test_no_such_module.py::test_the_turn_start_is_raised_for_every_caller",
                 "test_the_turn_start_is_raised_for_every_caller", f"{EXEC}::test_the_turn_start"):
        bad = audit(found, {**NEW_562, k: restored(name, NEW_562[k].ref)})
        assert len(bad) == 1 and bad[0].startswith("NO SUCH TEST: "), (name, bad)
    assert all(_test_exists(a.what) for a in NEW_562.values() if a.kind == "restored")


def test_an_account_whose_test_is_not_tied_to_its_hook_is_refused(found):
    """A test that exists is not enough: it must be the one that runs THIS hook. Each way an account can name a
    real test without being tied to its hook is refused."""
    why = lambda new: [b.split(", but ", 1)[1] for b in audit(found, new) if b.startswith("TEST NOT TIED TO THE HOOK: ")]  # noqa: E731
    k = ("Console_human_turn", "update.cpp", 0x514050)
    assert NEW_562[k] == restored(_TURN, "update:OnThinkerHumanTurn") and why(NEW_562) == []
    for acc, said in (
            # another hook's test (it runs the camera option, and never asks about the turn start's hook)
            (restored(_CAMERA, "update:OnThinkerHumanTurn"), "its test never asks whether update.cpp's OnThinkerHumanTurn ran"),
            # another file's hook of the same name (hudsync has its own OnThinkerHumanTurn)
            (restored(_MOVE, "hudsync:OnThinkerHumanTurn"), "names a hook of hudsync.cpp, but the item is update.cpp's"),
            # a symbol the item's file does not hold
            (restored(_TURN, "update:OnThinkerVehTurn"), "update.cpp holds no `OnThinkerVehTurn`"),
            # no hook named at all, or a site that is not the item's
            (restored(_TURN, None), "names no hook symbol and no site (None)"),
            (restored(_TURN, 0x514051), "names the site 0x514051, not its own 0x514050"),
            # the item's site, which the test never names
            (restored(_TURN, 0x514050), "its test never names the site 0x514050")):
        assert why({**NEW_562, k: acc}) == [said], acc
    # the rails: each account's test names the account's own site
    for site in (0x41DBCB, 0x41DC65):
        rk = ("BaseWin_on_status", "thinker_sites.h", site)
        assert why({**NEW_562, rk: restored(_CAMERA, site)}) == [f"its test never names the site 0x{site:X}"]
    # a hook of another file: accepted only for an item with a declared pairing (PAIRED), and only a symbol that
    # file holds, asked about by the account's own test (the pairing itself: the tests below)
    rk = ("Path_find", "aivis.cpp", 0x59AE58)
    assert {f for f, _a in PAIRED} == {"aivis.cpp"} and {p.hook.partition(":")[0] for p in PAIRED.values()} == {"thinkeraivis"}
    assert NEW_562[rk] == restored(*_OCC1) and _tie(rk, NEW_562[rk]) == ""
    for acc, said in (
            # the other occupancy stub's test asks about this stub too, so the SYMBOL is what tells the two apart:
            # a stub the half does not hold, and a real hook of the half the test never asks about
            (restored(_OCC1[0], "thinkeraivis:StubPathFindOcc3T"), "thinkeraivis.cpp holds no `StubPathFindOcc3T`"),
            (restored(_OCC1[0], "thinkeraivis:StubPathMoveOccT"), "its test never asks whether thinkeraivis.cpp's StubPathMoveOccT ran"),
            (restored(_PMOVE[0], "thinkeraivis:StubPathFindOcc1T"), "its test never asks whether thinkeraivis.cpp's StubPathFindOcc1T ran"),
            # a file that is neither the item's nor its Thinker half
            (restored(_OCC1[0], "thinkerport:PortEnter"), "names a hook of thinkerport.cpp, but the item is aivis.cpp's"),
            # a port test: it never runs the route-finder
            (restored(_CAMERA, "thinkeraivis:StubPathFindOcc1T"), "its test never asks whether thinkeraivis.cpp's StubPathFindOcc1T ran")):
        assert why({**NEW_562, rk: acc}) == [said], acc
    # an item with no pairing may not borrow another file's hook: an update.cpp item, a thinkeraivis.cpp one
    assert why({**NEW_562, k: restored(_OCC1[0], "thinkeraivis:StubPathFindOcc1T")}) == [
        "names a hook of thinkeraivis.cpp, but the item is update.cpp's"]
    mk = ("MapWin_set_center", "modernctl.cpp", 0x46B2A5)
    assert why({**NEW_562, mk: restored(*_ZOCP)}) == ["names a hook of thinkeraivis.cpp, but the item is modernctl.cpp's"]
    # ... nor may a paired item name its own file's symbol through the Thinker half's object, or the reverse
    assert why({**NEW_562, rk: restored(_OCC1[0], "aivis:StubPathFindOcc1T")}) == ["aivis.cpp holds no `StubPathFindOcc1T`"]
    # the three ports' own items: the stubs' hook runner, which the every-caller test counts
    assert "PortEnter" in _code(SRC / "thinkerport.cpp") and _tie(("Console_veh_turn", "thinkerport.cpp", 0x513B90),
                                                                  restored(_EVERY, _PORT)) == ""


# ---------------------------------------------------------------- a pairing with a hook of another file

def _why(found, new=NEW_562, **kw) -> list[str]:
    return [b.split(", but ", 1)[1] for b in audit(found, new, **kw) if b.startswith("TEST NOT TIED TO THE HOOK: ")]


def test_the_pairings_stand_on_what_was_measured(found, side):
    """What each pairing is checked against, read here from the measurement itself -- the bypass pass, the pinned
    thinker.dll and the pin table -- and never from an account."""
    fn = {e: side.thinker_fn(e) for e in THINKER_FN}
    assert all(why == "" for _f, why in fn.values()), fn
    find, move, zoc = (fn[e][0] for e in ("Path_find", "Path_move", "Path_zoc_path"))
    assert len({find, move, zoc}) == 3
    # Thinker re-points every engine call of Path_find and Path_move (the pass), and its DLL installs ONE function at
    # each of them: the pin table's
    for engine, n in (("Path_find", 10), ("Path_move", 5)):
        refs = side.functions[engine]["refs"]
        assert len(refs) == n and {x["status"] for x in refs} == {"redirected"}
        assert {f for x in refs for f, _k in side.im.install_list[x["addr"]]} == {fn[engine][0]}
    # the engine's Path::zoc_path is called from Path_find alone -- the four call items -- and so is Thinker's
    refs = side.functions["Path_zoc_path"]["refs"]
    assert {x["addr"] for x in refs} == {0x59A937, 0x59AF1A, 0x59B45F, 0x59B7B1}
    assert {(x["type"], x["status"], x["dead_in_name"]) for x in refs} == {("call", "dead", "Path_find")}
    assert side.im.callers(zoc) and {side.im.func_of(c)[0] for c in side.im.callers(zoc)} == {find}
    # which engine function each paired item belongs to: the one it calls, else the one it lies in
    assert {(k[1], k[2]): side.engine_of(k) for k in found if (k[1], k[2]) in PAIRED} == {fk: p.engine for fk, p in PAIRED.items()}
    assert side.engine_of(("Path_find", "aivis.cpp", 0x59A937)) == "Path_zoc_path" != "Path_find"
    # where each hook is installed: a pin-table site inside (or, for the detour, at the entry of) that function
    sites = {h: side.hook_site("thinkeraivis", h) for h in ("StubPathFindOcc1T", "StubPathFindOcc2T", "StubPathMoveOccT",
                                                              "HookThinkerZocPath")}
    assert {h: (side.im.func_of(r)[0], e, w) for h, (r, e, w) in sites.items()} == {
        "StubPathFindOcc1T": (find, False, ""), "StubPathFindOcc2T": (find, False, ""),
        "StubPathMoveOccT": (move, False, ""), "HookThinkerZocPath": (zoc, True, "")}
    assert sites["HookThinkerZocPath"][0] == zoc and find < sites["StubPathFindOcc1T"][0] < sites["StubPathFindOcc2T"][0]
    assert all(_pairing(k, PAIRED[(k[1], k[2])], side) == "" for k in found if (k[1], k[2]) in PAIRED)
    # each occupancy item's place in the engine's function, and each stub's in Thinker's: read from the pass and from
    # the installing file's own statements, whatever any account says
    occ = [side.rva(f"aivis.kPathFindOcc{n}Site") for n in (1, 2)]
    assert side.items_inside("Path_find", "aivis.cpp") == [0x59AE58, 0x59B6EF] and side.sites_inside("thinkeraivis", find) == occ
    assert side.items_inside("Path_move", "aivis.cpp") == [0x59BFA6] and len(side.sites_inside("thinkeraivis", move)) == 1


def test_the_reviews_wrong_pairing_is_refused(found, side):
    """The join review's mutant: the direction pick's occupancy item (0x59AE58, inside Path_find) re-tied to the
    zone-of-control hook and its test.  The old file-to-file mapping accepted it.  Refused now -- by the declared
    pairing, and, when the declaration is changed along with the account, by what was measured."""
    k = ("Path_find", "aivis.cpp", 0x59AE58)
    fk = (k[1], k[2])
    assert _why(found) == []
    wrong = {**NEW_562, k: restored(*_ZOCP)}
    assert _why(found, wrong) == ["names HookThinkerZocPath, but the item's declared pairing (PAIRED) is with StubPathFindOcc1T"]
    # the same with the zone-of-control CALL items' test (it asks about the same symbol)
    assert _why(found, {**NEW_562, k: restored(*_ZOCCALL)}) == _why(found, wrong)
    # the declaration changed too, still through Path_find: the hook is not inside Thinker's Path_find
    zoc, find = side.rva("aivis.kThinkerZocPath"), side.rva("aivis.kThinkerPathFind")
    said = _why(found, wrong, pairs={**PAIRED, fk: Pair("thinkeraivis:HookThinkerZocPath", "Path_find")})
    assert said == [f"HookThinkerZocPath is installed at +{zoc:X}, in Thinker's function at +{zoc:X}: not at the entry of "
                    f"its Path_find (+{find:X}), which runs in place of the engine function the item belongs to"]
    # ... and through Path_zoc_path: the item neither lies in that function nor calls it
    said = _why(found, wrong, pairs={**PAIRED, fk: Pair("thinkeraivis:HookThinkerZocPath", "Path_zoc_path")})
    assert said == ["is paired through Path_zoc_path, but the item lies in Path_find and is no call of Path_zoc_path"]
    # without the measurement nothing paired is accepted at all
    assert _pairing(k, PAIRED[fk], None) == "its pairing cannot be checked: the Thinker side was not measured"
    assert len(_why(found, side=Side({}, {}, side.im))) == 8 == len(PAIRED)


def test_a_pairing_across_two_thinker_functions_is_refused(found, side):
    """A wrong pairing of this module's own: Path_move's fallback item (0x59BFA6) tied to the search loop's stub and
    its test -- a real hook, a real test that asks about it, in the wrong function of Thinker's."""
    k = ("Path_move", "aivis.cpp", 0x59BFA6)
    wrong = {**NEW_562, k: restored(*_OCC2)}
    assert _why(found, wrong) == ["names StubPathFindOcc2T, but the item's declared pairing (PAIRED) is with StubPathMoveOccT"]
    occ2, find, move = (side.rva(f"aivis.{n}") for n in ("kPathFindOcc2Site", "kThinkerPathFind", "kThinkerPathMove"))
    said = _why(found, wrong, pairs={**PAIRED, (k[1], k[2]): Pair("thinkeraivis:StubPathFindOcc2T", "Path_move")})
    assert said == [f"StubPathFindOcc2T is installed at +{occ2:X}, in Thinker's function at +{find:X}: not inside its "
                    f"Path_move (+{move:X}), which runs in place of the engine function the item belongs to"]
    # the pairing names the engine function the hook IS in instead: the item does not lie there
    said = _why(found, wrong, pairs={**PAIRED, (k[1], k[2]): Pair("thinkeraivis:StubPathFindOcc2T", "Path_find")})
    assert said == ["is paired through Path_find, but the item lies in Path_move and is no call of Path_find"]


def test_a_pairing_with_the_other_stub_of_the_same_function_is_refused(found, side):
    """A second wrong pairing of this module's own, which the function alone cannot tell: the direction pick's item
    (0x59AE58) tied to the SEARCH LOOP's stub and its test.  Both stubs sit in Thinker's Path_find; each belongs to
    the item at its own place, and that is asked of the one pairing, whatever the other item's account says."""
    k, k2 = ("Path_find", "aivis.cpp", 0x59AE58), ("Path_find", "aivis.cpp", 0x59B6EF)
    occ1, occ2 = side.rva("aivis.kPathFindOcc1Site"), side.rva("aivis.kPathFindOcc2Site")
    assert occ1 < occ2
    both = {**NEW_562, k: restored(*_OCC2)}
    pairs = {**PAIRED, (k[1], k[2]): Pair("thinkeraivis:StubPathFindOcc2T", "Path_find")}
    assert _why(found, both) == ["names StubPathFindOcc2T, but the item's declared pairing (PAIRED) is with StubPathFindOcc1T"]
    first = [f"StubPathFindOcc2T is at site 2 of the 2 hooked inside Thinker's Path_find (+{occ2:X}), and the item is number 1 "
             f"of the 2 inside the engine's: its own hook is the one at +{occ1:X}"]
    assert _why(found, both, pairs=pairs) == first
    # the review's counterexample: the stub's OWN item is open, so no second account names the stub -- nothing to
    # compare an order with. (An order of the restored accounts was all that told the two stubs apart until 2026-12-21.)
    for other in (open_("owner's visual check"), stood_down(_SITE_B)):
        assert _why(found, {**both, k2: other}, pairs=pairs) == first
        assert audit(found, {**NEW_562, k2: other}) == [], "the control: the true pairing stands beside an open one"
    # the mirror image: the search loop's item takes the direction pick's stub while that stub's own item is open
    second = [f"StubPathFindOcc1T is at site 1 of the 2 hooked inside Thinker's Path_find (+{occ1:X}), and the item is number 2 "
              f"of the 2 inside the engine's: its own hook is the one at +{occ2:X}"]
    swap2 = {(k2[1], k2[2]): Pair("thinkeraivis:StubPathFindOcc1T", "Path_find")}
    assert _why(found, {**NEW_562, k: open_("owner's visual check"), k2: restored(*_OCC1)}, pairs={**PAIRED, **swap2}) == second
    # the two stubs swapped between the two items, each with the other's test: both are refused, each on its own
    swapped = {**NEW_562, k: restored(*_OCC2), k2: restored(_OCC2[0], "thinkeraivis:StubPathFindOcc1T")}
    assert _why(found, swapped, pairs={**pairs, **swap2}) == first + second


def test_a_call_items_pairing_goes_through_the_function_it_calls(found, side):
    """One of Path_find's four calls of Path::zoc_path tied to an occupancy stub: the item lies in Path_find, and
    the stub in Thinker's Path_find, but the item is a CALL -- its pairing goes through the function it calls."""
    k = ("Path_find", "aivis.cpp", 0x59A937)
    wrong = {**NEW_562, k: restored(*_OCC1)}
    assert _why(found, wrong) == ["names StubPathFindOcc1T, but the item's declared pairing (PAIRED) is with HookThinkerZocPath"]
    said = _why(found, wrong, pairs={**PAIRED, (k[1], k[2]): Pair("thinkeraivis:StubPathFindOcc1T", "Path_find")})
    assert said == ["is paired through Path_find, but the item is a call of Path_zoc_path: a call's pairing goes through the function it calls"]


def test_an_entry_hook_stands_for_a_mid_function_item_only_when_declared(found, side):
    """The final review's counterexample: kThinkerZocPath moved onto kThinkerPathFind puts HookThinkerZocPath's
    detour at the ENTRY of Thinker's Path_find, and paired through Path_find with either occupancy item -- which the
    pass lists INSIDE Path_find -- it stood on every measured fact.  Refused now: an entry hook stands for an item
    that is not at the entry only when the pairing declares it (the four zone-of-control calls do)."""
    t = side.table
    moved = side.but(table={**t, "aivis.kThinkerZocPath": t["aivis.kThinkerPathFind"]})
    find, occ1 = side.rva("aivis.kThinkerPathFind"), side.rva("aivis.kPathFindOcc1Site")
    assert moved.hook_site("thinkeraivis", "HookThinkerZocPath") == (find, True, "")
    pair = Pair("thinkeraivis:HookThinkerZocPath", "Path_find")
    for a in (0x59AE58, 0x59B6EF):
        k = ("Path_find", "aivis.cpp", a)
        assert side.where(k) == "inside" and side.engine_of(k) == "Path_find"
        refused = (f"HookThinkerZocPath is an entry detour (of Thinker's Path_find, +{find:X}), but the pass lists the "
                   f"item 'inside' in Path_find, not at its entry: an entry hook stands for a mid-function item only "
                   f"when the pairing declares it (Pair(..., entry=True))")
        assert _pairing(k, pair, moved) == refused
        assert _tie(k, restored(*_ZOCP), pairs={**PAIRED, (k[1], k[2]): pair}, side=moved) == refused
        assert _pairing(k, pair._replace(entry=True), moved) == ""        # the declaration is what would let it through
    # the item at Path::zoc_path's entry needs no declaration; each of the four calls of it does
    k = ("Path_zoc_path", "aivis.cpp", 0x59A370)
    assert side.where(k) == "entry" and not PAIRED[(k[1], k[2])].entry and _pairing(k, PAIRED[(k[1], k[2])], side) == ""
    for a in (0x59A937, 0x59AF1A, 0x59B45F, 0x59B7B1):
        k = ("Path_find", "aivis.cpp", a)
        assert side.where(k) == "inside" and PAIRED[(k[1], k[2])].entry and _pairing(k, PAIRED[(k[1], k[2])], side) == ""
        assert _pairing(k, PAIRED[(k[1], k[2])]._replace(entry=False), side).startswith(
            "HookThinkerZocPath is an entry detour (of Thinker's Path_zoc_path, ")
    # a declared entry pairing whose hook is installed mid-function
    k = ("Path_find", "aivis.cpp", 0x59AE58)
    assert _pairing(k, PAIRED[(k[1], k[2])]._replace(entry=True), side) == (
        f"the pairing declares an entry detour, but StubPathFindOcc1T is installed inside Thinker's Path_find (+{occ1:X})")
    assert [fk for fk, p in PAIRED.items() if p.entry] == [(f, a) for f, a in PAIRED if a in (0x59A937, 0x59AF1A, 0x59B45F, 0x59B7B1)]


def test_each_measured_fact_is_one_a_pairing_stands_on(found, side):
    """The check reads the measurement, not the declaration: with one fact changed and every account and pairing as
    they are, the pairings that stand on it are refused."""
    refused = lambda **kw: sorted(int(b.split(" 0x")[1].split(" ")[0], 16) for b in audit(found, side=side.but(**kw))  # noqa: E731
                                  if b.startswith("TEST NOT TIED TO THE HOOK: "))
    PF, PM, ZOC = {0x59AE58, 0x59B6EF}, {0x59BFA6}, {0x59A370, 0x59A937, 0x59AF1A, 0x59B45F, 0x59B7B1}
    assert refused() == []
    # the pin table: a stub's site in another function of Thinker's; Thinker's Path_find somewhere else
    t = side.table
    assert refused(table={**t, "aivis.kPathFindOcc1Site": t["aivis.kPathMoveOccSite"]}) == sorted(PF | PM)
    assert refused(table={**t, "aivis.kPathMoveOccSite": t["aivis.kPathFindOcc2Site"]}) == sorted(PF | PM)
    # ... the two stubs' sites exchanged: each is then at the other's place
    assert refused(table={**t, "aivis.kPathFindOcc1Site": t["aivis.kPathFindOcc2Site"],
                          "aivis.kPathFindOcc2Site": t["aivis.kPathFindOcc1Site"]}) == sorted(PF)
    assert refused(table={**t, "aivis.kThinkerZocPath": t["aivis.kModZocSea"]}) == sorted(ZOC)
    assert refused(table={**t, "aivis.kThinkerPathFind": t["aivis.kThinkerPathMove"]}) == sorted(PF | ZOC)
    assert refused(table={k: v for k, v in t.items() if k != "aivis.kPathFindOcc2Site"}) == sorted(PF)
    # (a stub that left its function, joined another's or has no site leaves the numbers unequal: then no occupancy item
    # of that function can be told its own stub, and each is refused)
    # a third item inside the engine's Path_find: the same
    f = side.functions
    third = dict(f["Path_find"]["inside"]["dll"][0], file="aivis.cpp", literal=0x59B000, where="inside")
    more = dict(f["Path_find"], inside=dict(f["Path_find"]["inside"], dll=f["Path_find"]["inside"]["dll"] + [third]))
    assert refused(functions={**f, "Path_find": more}) == sorted(PF)
    # which key names which function of Thinker's
    swapped = {**THINKER_FN, "Path_find": THINKER_FN["Path_move"], "Path_move": THINKER_FN["Path_find"]}
    assert refused(fn_keys=swapped) == sorted(PF | PM | ZOC)
    assert refused(fn_keys={k: v for k, v in THINKER_FN.items() if k != "Path_move"}) == sorted(PM)
    # the bypass pass: Thinker no longer takes Path_move; one of Path_find's call sites is not re-pointed
    assert refused(functions={k: v for k, v in f.items() if k != "Path_move"}) == sorted(PM)
    live = dict(f["Path_find"], refs=[dict(f["Path_find"]["refs"][0], status="live")] + f["Path_find"]["refs"][1:])
    assert refused(functions={**f, "Path_find": live}) == sorted(PF | ZOC)
    # the Thinker-side source: the hook installed some other way, or twice
    src = _code(SRC / "thinkeraivis.cpp")
    assert side.but(sources=TESTS).hook_site("thinkeraivis", "StubPathFindOcc1T")[2] == "thinkeraivis.cpp does not install `StubPathFindOcc1T` exactly once"
    assert len(re.findall(r"\bsiteJmp\(kPathFindOcc1Site, kPathFindOcc1SiteLen, &StubPathFindOcc1T\)", src)) == 1
    assert len(re.findall(r"\bDetourEntryN\(g_base \+ kThinkerZocPath, kThinkerZocPathLen,\s*&HookThinkerZocPath\)", src)) == 1
    # a pairing nothing uses, and an account that lost its pairing
    k = ("Path_move", "aivis.cpp", 0x59BFA6)
    bad = audit(found, {a: b for a, b in NEW_562.items() if a != k})
    assert len(bad) == 2 and bad[0].startswith("NO ACCOUNT: aivis.cpp 0x59BFA6 in Path_move") and bad[1] == (
        "STALE PAIRING: aivis.cpp 0x59BFA6 is paired with thinkeraivis:StubPathMoveOccT, but no account is its")
    assert _why(found, pairs={fk: p for fk, p in PAIRED.items() if fk != (k[1], k[2])}) == [
        "names a hook of thinkeraivis.cpp, but the item is aivis.cpp's"]


def test_an_open_account_needs_a_known_owner_and_a_read_must_stay_a_read(found):
    k = ("Path_move", "aivis.cpp", 0x59BFA6)
    for owner in ("", "someone", "route finder", "route-finder package"):      # (the last: an owner until its package landed)
        bad = audit(found, {**NEW_562, k: open_(owner)})
        assert len(bad) == 1 and bad[0].startswith("NO SUCH OWNER: aivis.cpp 0x59BFA6 in Path_move"), (owner, bad)
    k = ("MapWin_set_center", "mapscroll.cpp", 0x46B1F0)
    wrote = {**found, k: [("entry", 450, "WriteBranch(0x46B1F0, 0xE9, &Hook, 5);")]}
    bad = audit(wrote)
    assert len(bad) == 1 and bad[0].startswith("NOT A PLAIN READ: mapscroll.cpp 0x46B1F0 in MapWin_set_center, line(s) [450]")
    assert audit(found, {**NEW_562, k: Account("fine", "trust me")})[0].startswith("UNKNOWN KIND: ")


def test_a_stand_down_needs_the_owners_dated_words(found):
    k = ("Console_veh_turn", "hudmovesfix.cpp", 0x513E27)
    assert NEW_562[k] == stood_down(_SITE_B)
    for ruling, table in (("some other ruling", STAND_DOWNS), (_SITE_B, {}),
                          (_SITE_B, {_SITE_B: ("", "stand down", "site B")}),
                          (_SITE_B, {_SITE_B: ("2026-12-20", " ", "site B")}),
                          (_SITE_B, {_SITE_B: ("soon", "stand down", "site B")})):
        bad = audit(found, {**NEW_562, k: stood_down(ruling)}, stand_downs=table)
        assert bad and all(b.startswith("NO SUCH RULING: hudmovesfix.cpp 0x513E") for b in bad), (ruling, bad)
        assert len(bad) == (1 if table is STAND_DOWNS else 3), "the one account moved / all three of the ruling's"
    # an open account may not borrow a ruling's name, nor a stand-down an owner's
    assert audit(found, {**NEW_562, k: open_(_SITE_B)})[0].startswith("NO SUCH OWNER: ")
    assert audit(found, {**NEW_562, k: stood_down("owner's visual check")})[0].startswith("NO SUCH RULING: ")


# ---------------------------------------------------------------- the port design refuses a Thinker that changes it

@pytest.fixture(scope="module")
def thinker_copy(need_local, tmp_path_factory, thinker_clone) -> Path:
    """The three Thinker files `port_design` reads its facts from, copied once (a few hundred KB)."""
    src = need_local(T.THINKER_SRC / "patch.cpp", "the Thinker source clone (refs/thinker)").parent
    d = tmp_path_factory.mktemp("thinker_ports")
    for f in ("patch.cpp", "gamewin.cpp", "mapwin.cpp"):
        (d / f).write_bytes((src / f).read_bytes())
    return d


@pytest.mark.parametrize("va, consumer", [(0x514050, "update.cpp"), (0x514050, "hudsync.cpp"), (0x513B90, "hudsync.cpp"),
                                          (0x46B1F0, "modernctl.cpp")])
def test_the_port_design_holds_for_every_consumer(thinker_copy, va, consumer):
    assert TP.port_design(va, consumer, thinker_copy) == []


@pytest.mark.parametrize("what, old, new, msg", [
    # Thinker stops replacing the function: the engine's runs again and our hook belongs back at its entry
    ("no jump", "    write_jump(0x514050, (int)Console_human_turn);", "", "Thinker's writes at 0x514050 are []"),
    # Thinker re-points callers instead of the entry, or jumps to another function
    ("a call", "write_jump(0x514050, (int)Console_human_turn);", "write_call(0x514050, (int)Console_human_turn);",
     "not the one `write_jump(0x514050, (int)Console_human_turn);`"),
    ("another function", "write_jump(0x514050, (int)Console_human_turn);", "write_jump(0x514050, (int)mod_human_turn);",
     "not the one `write_jump(0x514050, (int)Console_human_turn);`"),
    # a second write lands in the bytes of the entry
    ("a second write", "write_jump(0x514050, (int)Console_human_turn);",
     "write_jump(0x514050, (int)Console_human_turn);\n    write_byte(0x514052, 0x8B, 0x90);", "Thinker's writes at 0x514050 are"),
], ids=lambda v: v if isinstance(v, str) and len(v) < 20 else "")
def test_a_thinker_that_changes_the_entry_fails_the_port_design(thinker_copy, what, old, new, msg):
    p = thinker_copy / "patch.cpp"
    keep = p.read_bytes()
    text = keep.decode("utf-8", errors="replace")
    assert text.count(old) == 1, what
    try:
        p.write_bytes(text.replace(old, new).encode("utf-8"))
        bad = TP.port_design(0x514050, "update.cpp", thinker_copy)
        assert bad and msg in bad[0], (what, bad)
    finally:
        p.write_bytes(keep)


def test_a_port_that_is_no_function_of_thinkers_or_is_not_hooked_fails_the_port_design(thinker_copy):
    p = thinker_copy / "gamewin.cpp"
    keep = p.read_bytes()
    try:
        p.write_bytes(keep.replace(b"void __thiscall Console_human_turn(Console* This) {", b"void __thiscall Console_human_turn_x(Console* This) {"))
        assert TP.port_design(0x514050, "update.cpp", thinker_copy) == ["Thinker defines Console_human_turn in [] (one definition expected)"]
    finally:
        p.write_bytes(keep)
    # a consumer that does not hook the port (rowarrowfix.cpp hooks nothing of Thinker's)
    bad = TP.port_design(0x514050, "rowarrowfix.cpp", thinker_copy)
    assert bad == ["rowarrowfix.cpp does not hook kPortHumanTurn",
                   "rowarrowfix.cpp does not ask whether Thinker owns the engine's function before it hooks the engine's"]


# ---------------------------------------------------------------- yields: Thinker's fix in force, ours stands down
#
# DECISIONS item -> what Thinker does (read from its pinned source) and what ours does.  None is final until the
# owner's check; items 3 and 4 are also `open` accounts above, items 10 and 11 are sites of patches.yaml and hold
# their accounts where those are measured (named below, and required to exist).

def _thinker(need_local, name: str) -> str:
    return need_local(T.THINKER_SRC / name, "the Thinker source clone (refs/thinker)").read_text(encoding="utf-8", errors="replace")


def _fn(text: str, head: str) -> str:
    body = text[text.index(head):]
    return body[:body.index("\n}\n")]


def test_yield_3_the_unit_row_arrows(need_local, thinker_clone):
    """Thinker's own base screen handler hides console buttons 8..10 when the base screen leaves (ours hides the same
    three), and it is installed in the very slot ours wraps.  Ours sees Thinker's function there and stands down,
    saying whose fix is in force on the pin and that it does not know off the pin."""
    leave = _fn(_thinker(need_local, "basewin.cpp"), "void __thiscall BaseWin_on_status(SubInterface* This, int is_visible) {")
    leave = leave[leave.index("// Fix: hide unit row scroll arrows when leaving BaseWin"):]
    assert re.search(r"for \(int i = 8; i <= 10; i\+\+\) \{\s*CallFunc<2, FWin>\(&MainInfc->flatButton\[i\]\);", leave)
    assert "write_word((int32_t)&BaseWinIfaceVtbl[0], 0x41DAD0, (int32_t)BaseWin_on_status);" in _thinker(need_local, "patch.cpp")
    ours = (SRC / "rowarrowfix.cpp").read_text(encoding="utf-8")
    assert re.search(r"kVA_BaseIfaceOnStatusSlot\s*=\s*0x0*66A3B8\b", ours)
    inst = _fn(ours, "void InstallRowArrowFix()")
    gate = inst.index("if (ThinkerRange(&tlo, &thi) && *slot >= tlo && *slot < thi) {")
    pin = inst.index("if (ThinkerOnPin())", gate)
    said = inst.index("rowarrowfix: Thinker's fix in force", pin)
    other = inst.index("not known)", said)                # the line for a build this version was not measured against
    out = inst.index("return;", other)
    assert gate < pin < said < other < inst.index("ThinkerChainWitnessUnavailable(true);", other) < out
    assert "VirtualProtect" not in inst[:out], "nothing is written before ours stands down"


def test_yield_4_the_breakthrough_text(need_local, thinker_clone):
    """Thinker re-points the same three calls of the breakthrough window to wrappers that scroll each text box to its
    first line; ours refuses when all three call into the pinned thinker.dll and says so."""
    patch, gui = _thinker(need_local, "patch.cpp"), _thinker(need_local, "gui.cpp")
    ours = (SRC / "techwin.cpp").read_text(encoding="utf-8")
    finish = {int(x, 16) for x in re.search(r"kFinishSites\[\] = \{([^}]*)\}", ours).group(1).split(",")}
    fill = int(re.search(r"kFillSite\s*=\s*(0x[0-9A-Fa-f]+);", ours).group(1), 16)
    got = {int(a, 16): f for a, f in re.findall(r"write_call\((0x[0-9A-F]+), \(int\)(NewTechWin_\w+)\);", patch)}
    assert got == {**{s: "NewTechWin_add_fixup" for s in finish}, fill: "NewTechWin_tech_info"} and len(got) == 3
    assert "stringbox_scroll_top(This);" in _fn(gui, "int __thiscall NewTechWin_add_fixup(StringBox* This) {")
    assert "stringbox_scroll_top(&NewTechWin->stringBoxes[index]);" in _fn(gui, "void __cdecl NewTechWin_tech_info(")
    inst = _fn(ours, "void InstallTechWinTopAnchor()")
    a = inst.index("bool thinkers = IsCallIntoThinker(kFillSite);")
    b = inst.index("for (uint32_t s : kFinishSites) thinkers = thinkers && IsCallIntoThinker(s);", a)
    c = inst.index("if (thinkers && ThinkerOnPin())", b)
    d = inst.index("techwin: Thinker's fix in force", c)
    assert a < b < c < d < inst.index("return;", d) < inst.index("Retarget(s, FinishAtTop);")


def test_yield_10_the_main_menu_decoration_gate(need_local, loaded, thinker_clone):
    """Thinker's `short_jump(0x4AE66C)` (render_high_detail, on unless the player's ini turns it off) jumps over our `cmp eax, 1024` rewrite at
    0x4AE66E: both force the decoration on at every resolution.  The measurement is test_thinker_overlap.py's."""
    patch = _thinker(need_local, "patch.cpp")
    i = patch.index("short_jump(0x4AE66C); // SetupWin_draw_item resolution checks")
    assert "if (cf->render_high_detail) {" in patch[patch.rindex("\n    if (", 0, i):i]
    # (an unlisted option: no thinker.ini line, the default is the struct's)
    assert re.search(r"^\s*int render_high_detail = 1;", _thinker(need_local, "main.h"), re.M)
    assert "render_high_detail" not in T.load_ini_defaults(T.THINKER_SRC)
    site = next(s for s in loaded["sites"] if s.get("id") == "SetupWin_draw_item.decoration_gate.cmp_1024_to_always")
    assert int(site["virtual_addr"]) == 0x4AE66E
    assert re.search(r"^def test_the_one_site_of_ours_a_thinker_jump_skips\(", (TESTS / "test_thinker_overlap.py").read_text(
        encoding="utf-8"), re.M)


def test_yield_11_the_save_header(need_local, thinker_clone):
    """Thinker's own game_data zero-fills the save header and sets its version: the fix our `save_header_init` site
    makes in the engine's, which never runs under Thinker.  Its account is DEAD_UNDER_THINKER's."""
    body = _fn(_thinker(need_local, "savegame.cpp"), "int __cdecl game_data(FILE* fp, int write_file) {")
    assert "LegacyGamePrefs prefs = {};" in body and "prefs.SaveFileVersion = 12;" in body
    assert body.index("prefs.SaveFileVersion = 12;") < body.index("file_feed(&prefs, 0x31Cu, 1u, fp)")
    accounts = (TESTS / "test_faction_active_exit.py").read_text(encoding="utf-8")
    assert '    "game_data.header_init":\n' in accounts.replace("\r\n", "\n")
