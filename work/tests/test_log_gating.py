r"""uimod.log with [UIMod] DebugLog off -- what every player has -- keeps only what support needs (owner 2026-11-28,
"minimize the development logs"; src\uimod\src\uimodlog.h):

  * KEPT: one install or stand-down line per subsystem at startup, every warning, error and failure, the update
    check's result and the update flow, the Thinker identity and pin, the network settings mask, the player's own
    choices, and the few judgment calls named in JUDGED below;
  * everything else -- per event, per turn, per site, geometry, timing -- is a development diagnostic, written only
    with DebugLog=1 (UimodDbg / UimodDbgf / a module Dbg / an `if (UimodDebugLogOn())` around the line), and with it
    off costs one flag check: nothing is formatted before the check.

The guard: log_gating_scan.py lists every call that writes a line with DebugLog off; each file's list must be
exactly KEPT's. A new UimodLog line fails here until it is gated or added to KEPT (the first ~60 characters of its
first string literal, or its argument in <...>, with a count). Also: no gated line is formatted before its gate, the
gated helpers open with the check, and the families the owner named are gated.
"""
from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "tests"))

import log_gating_scan as L  # noqa: E402

SRC = ROOT / "src" / "uimod" / "src"


def src(name: str) -> str:
    return (SRC / name).read_text(encoding="utf-8").replace("\r\n", "\n")


# The judgment calls: kept although they are not plainly an install / failure / result line (the coordinator's
# rule: a judgment call is kept, and listed).
JUDGED = {
    ("terrainhd.cpp", "[terrainhd] %d textures at %dx (%d from texture_x8.pcx, %d f"):
        "once a game load: the HD terrain level and the memory it took (the 8x level's memory peak)",
    ("prefs.cpp", "[uimod] prefs: Longevity tab built\\n"): "once a process: the only proof the build hook ran",
    ("portrait.cpp", "[uimod] portrait: prewarm started (g=%d, scan mode %d, %d wo"):
        "once a game: the only line with the usable cores and workers (the CPU pin)",
    ("portrait.cpp", "[uimod] portrait: replacement leader portraits armed (load_f"):
        "the only portrait success line on an unscaled exe (the summary is never reached there)",
    ("pracxfocus.cpp", "<buf>"): "the keyboard focus given back: evidence of the PRACX / Wine focus bug (5 at most)",
    ("vidmode.cpp", "backdrop: hidden"): "rare (scaled Fullscreen): a stranded backdrop was an audit finding",
    ("vidmode.cpp", "backdrop: over %ld,%ld %ldx%ld%s"): "rare: where the backdrop went",
    ("vidmode.cpp", "popup: %s at %ld,%ld %ldx%ld on the monitor %ld,%ld %ldx%ld"):
        "a mode apply or refit: the window's placement",
    ("vidmode.cpp", "%s"): "vidsafety.h's display-change records (warnings among them; vidsafety_selftest counts them)",
    ("update.cpp", "check ran on CPUs 0x%llx (created on 0x%llx%s)"):
        "the DDrawCompat affinity widening, proved once a launch (test_win7_paths pins it)",
    ("update.cpp", "hand-off ran on CPUs 0x%llx (created on 0x%llx)"): "the same, for the hand-off",
    ("update.cpp", "main-menu gate: first idle strip, popup label \\\"%s\\\" -> %s"):
        "only with an offer: the trace of a prompt that never showed",
    ("thinkercompat.cpp", "[uimod] thinker: witness: %s has not run during an enlarged "):
        "the only sign a chain is dead on another Thinker build",
    ("thinkercompat.cpp", "[uimod] thinker: PRACX + Thinker compatibility pass (%u site"):
        "names the off-pin rule (the undos off)",
    ("thinkercompat.cpp", "[uimod] thinker: base-screen font decision: %s (Thinker: %s)"):
        "off the pin: the reduced-mode decision",
    ("thinkerversion.cpp", "[uimod] thinker: dialog: app themed %d, theme active %d, com"):
        "the off-pin dialog's look, measured (thinker-ingame-checklist.md)",
    ("aivis.cpp", "[uimod] aivis: Thinker loaded -> the cloaked-transport cargo"): "a stand-down (5.6 checklist)",
    ("aivis.cpp", "[uimod] aivis: Thinker loaded -> the diplomacy half of the p"): "a stand-down (5.6 checklist)",
    ("init.cpp", "<codecLog>"): "the codec check: the OK line names the install folder; install.py reads its failures",
    ("lanjoin.cpp", "router "): "per TCP/IP session: what a LAN-join report needs",
    ("lanjoin.cpp", "no UPnP gateway answered; DirectPlay's own answers stand"): "per session: the negative result",
    ("lanjoin.cpp", "DirectPlay NAT helper: QueryAddress completed for machines b"):
        "the only proof the hook reached DirectPlay",
    ("lanjoin.cpp", "dpwsockx.dll (DirectPlay TCP/IP) hooked"): "per session: the fix is in",
    ("lanjoin.cpp", "<line>"): "each peer's verdict, once per address (256 at most)",
    ("movie.cpp", "re-pinned during the movie, widening again:"): "evidence that DDrawCompat re-pinned, once a movie",
    ("gpuscale.cpp", "[uimod] gpuscale: the new device is out of date (window or d"):
        "explains a late GPU present",
    ("vidwatch.cpp", "the game thread did not answer for %lu ms (nothing released)"):
        "a stall of 10 s or more (a freeze that recovered) is a player's; the routine 1-4 s ones are gated",
    ("vidsafety.h", "converge: dropped (nothing of PRACX's to undo any more)"):
        "the display state machine's records, rare (none in 25 player launches): kept with the warnings they sit "
        "among (gating some would need a severity on Effects::Log; vidsafety_selftest counts them)",
}

# Every ungated writer call, per file: {first literal (or <argument>): count}. Comments name what each file keeps.
KEPT = {
    # failures, stand-downs, the group summaries, the two mask lines and the AiVisDebug tracers (g_debug: DebugLog
    # and AiVisDebug) (<s>); the stats writer (<line>) runs only with g_curTurn set, i.e. DebugLog=1
    "aivis.cpp": {
        '<line>': 1,
        '<r>': 1,
        '<s>': 10,
        '<z>': 1,
        '[uimod] aivis dbg: spot_all site check FAILED -> no spotting': 1,
        '[uimod] aivis dbg: spot_all tracer armed\\n': 1,
        '[uimod] aivis: GETOUT byte check FAILED -> no \\"withdraw und': 1,
        '[uimod] aivis: Thinker loaded -> the cloaked-transport cargo': 1,
        '[uimod] aivis: Thinker loaded -> the diplomacy half of the p': 1,
        '[uimod] aivis: action_airdrop entry byte check FAILED -> a d': 1,
        "[uimod] aivis: action_airdrop entry is neither the engine's ": 1,
        '[uimod] aivis: action_airdrop trampoline alloc failed -> air': 1,
        '[uimod] aivis: action_arty / battle_fight_2 check FAILED -> ': 1,
        '[uimod] aivis: action_destroy scan byte check FAILED -> the ': 1,
        '[uimod] aivis: battle_fight_2 branch-split byte check FAILED': 1,
        '[uimod] aivis: bombard duel: a code WRITE failed after the b': 1,
        '[uimod] aivis: core byte check FAILED (foreign patch on the ': 1,
        '[uimod] aivis: could not build uimod_getout.txt -> stock wit': 1,
        '[uimod] aivis: diplomacy byte check FAILED -> withdrawal dem': 1,
        '[uimod] aivis: hasty ask: a code WRITE failed after the byte': 1,
        '[uimod] aivis: message_data / NetDaemon_process_message byte': 1,
        '[uimod] aivis: pathfinder byte check FAILED -> AI routes wil': 1,
        '[uimod] aivis: spot_all sensor-site byte check FAILED -> Sur': 1,
        '[uimod] aivis: spot_all stack-count byte check FAILED -> clo': 1,
        '[uimod] aivis: the bombard duel stays as in the base game (s': 1,
        '[uimod] aivis: trampoline alloc failed -> AI perception filt': 1,
        '[uimod] aivis: veh_draw tail byte check FAILED -> no spotted': 1,
        '[uimod] aivis: zoc_* prologue byte check FAILED -> undetecte': 1,
        '[uimod] thinker: uimod_duel.txt could not be written -> the ': 1,
    },
    # the install line and its failures
    "blinkfix.cpp": {
        '[uimod] blinkfix: VirtualProtect failed -> unit blink fix NO': 1,
        "[uimod] blinkfix: the selected unit's blink redraws its neig": 1,
        '[uimod] blinkfix: unexpected bytes at a cursor draw site -> ': 1,
    },
    # the install line and its failures
    "coastclip.cpp": {
        '[uimod] coastclip: VirtualProtect failed -> coast clip NOT i': 3,
        '[uimod] coastclip: unexpected bytes at the terrain overlay c': 1,
        '[uimod] coastclip: uranium / geothermal overhang over sea an': 1,
    },
    # the install line, its failure; the helper itself (<s>)
    "comdlg.cpp": {
        '<s>': 1,
        '[uimod] comdlg: Windows file dialogs open in front of the ga': 1,
        '[uimod] comdlg: the file-dialog import slots are not the exp': 1,
    },
    # the install line and its failures
    "cursorscale.cpp": {
        '[uimod] cursorscale: map cursors scale with the UI (Win_set_': 1,
        '[uimod] cursorscale: no patcher cave (unscaled exe) -> map c': 1,
        '[uimod] cursorscale: unexpected bytes at Win_set_cursor / Co': 1,
    },
    # everything: behind its own developer file, uimod_debug.flag (its ON line says it is there)
    "debugdump.cpp": {
        '<line>': 9,
        '[uimod] debugdump: GameState not writable -- developer bit u': 1,
        '[uimod] debugdump: ON (uimod_debug.flag present) -- Pause du': 1,
        'button2(+2744+970)': 1,
        'chat(+A388+970)': 1,
        'edit(+DA7C+970)': 1,
    },
    # the install line and its failures
    "dragdelay.cpp": {
        '<msg>': 1,
        '[uimod] dragdelay: site byte check FAILED @0x46EFAE -> drag-': 1,
    },
    # failures (Fail / Lost and their messages), the 'present up' summary, the late-device line
    "gpuscale.cpp": {
        '<m.what, m.hr>': 1,
        '<msg>': 4,
        '<what, hr>': 1,
        'CreateRenderTargetView': 1,
        'GetBuffer': 1,
        'Present': 1,
        'ResizeBuffers': 1,
        '[uimod] gpuscale: device creation still waiting on the drive': 1,
        '[uimod] gpuscale: the new device is out of date (window or d': 1,
        'creating the frame texture': 1,
        'starting the device thread': 1,
    },
    # the install line and its failures
    "hudmovesfix.cpp": {
        '<buf>': 1,
        '[uimod] hudmovesfix: VirtualProtect failed -> HUD moves fix ': 1,
        "[uimod] hudmovesfix: action()'s entry is not the engine's an": 1,
        '[uimod] hudmovesfix: the HUD unit panel repaints when a go-t': 1,
        '[uimod] hudmovesfix: unexpected bytes in action_go_to / Cons': 1,
    },
    # the install line and its failures
    "hudsync.cpp": {
        '[uimod] hudsync: VirtualProtect failed -> HUD unit-panel syn': 1,
        '[uimod] hudsync: VirtualProtect failed on Console_human_turn': 1,
        '[uimod] hudsync: the HUD unit panel follows the unit awaitin': 1,
        '[uimod] hudsync: unexpected bytes in Console_human_turn -> a': 1,
        '[uimod] hudsync: unexpected bytes in Console_veh_turn / Stat': 1,
    },
    # the version, PreInit, DPI, ghosting, PRACX mode, the movie hook, the codec check; the shared helpers (<msg>,
    # <s>)
    "init.cpp": {
        '<codecLog>': 2,
        '[uimod] DPI: SetProcessDPIAware unavailable\\n': 1,
        '[uimod] DPI: [UIMod] DpiAware=0 -> left to Windows\\n': 1,
        '[uimod] DPI: process set system-DPI-aware\\n': 1,
        '[uimod] Init: PRACX detected -> cooperative mode\\n': 1,
        '[uimod] Init: movie hook NOT installed -> cinematics take th': 1,
        '[uimod] Init: movie hook installed\\n': 1,
        '[uimod] Init: no PRACX -> standalone mode (native Alpha Cent': 1,
        '[uimod] Init: v': 1,
        '[uimod] PreInit: before PRACX init\\n': 1,
        '[uimod] ghosting: DisableProcessWindowsGhosting unavailable\\': 1,
        "[uimod] ghosting: off (a busy game is never swapped for a 'n": 1,
    },
    # the install line and its failures
    "interludekey.cpp": {
        '[uimod] interludekey: InterludeWin class bytes differ -> the': 1,
        '[uimod] interludekey: installed (the keystroke that closes a': 1,
    },
    # install / stand-down / failures, and the per-session LAN-join records (JUDGED)
    "lanjoin.cpp": {
        '<line>': 1,
        '>': 1,
        'DirectPlay NAT helper: QueryAddress completed for machines b': 1,
        'DirectPlay NAT helper: an interface this fix does not know -': 1,
        'DirectPlay NAT helper: no free slot (dpnathlp.dll reloaded t': 1,
        'WSAStartup failed -- dpwsockx.dll left alone': 1,
        '[lanjoin] ': 1,
        '[lanjoin] dplayx.dll not loaded -- not installed\\n': 1,
        '[lanjoin] dplayx.dll: no LoadLibrary import -- not installed': 1,
        '[lanjoin] installed (DirectPlay LAN join behind routers with': 1,
        '[lanjoin] no event -- not installed\\n': 1,
        '[lanjoin] off ([UIMod] DirectPlayLanFix=0)\\n': 1,
        'dpwsockx.dll (DirectPlay TCP/IP) hooked': 1,
        'dpwsockx.dll: no GetProcAddress import -- not hooked': 1,
        "no UPnP gateway answered; DirectPlay's own answers stand": 1,
        'router ': 1,
        '|': 1,
    },
    # the install line and its failures
    "leaderfree.cpp": {
        '[uimod] leaderfree: AI probe teams free the captured leader ': 1,
        '[uimod] leaderfree: VirtualProtect failed -> fix NOT install': 1,
        '[uimod] leaderfree: VirtualProtect failed -> the homeless-pr': 1,
        '[uimod] leaderfree: VirtualProtect failed -> the jailer keep': 1,
        '[uimod] leaderfree: VirtualProtect failed -> the landing sea': 1,
        '[uimod] leaderfree: could not write uimod_leaderfree.txt -> ': 1,
        "[uimod] leaderfree: probe() is not the base game's (Thinker ": 1,
        '[uimod] leaderfree: thinker.dll loaded -> nothing applied: T': 1,
        "[uimod] leaderfree: this map's size is outside the landing s": 1,
        "[uimod] leaderfree: unexpected bytes at the free's message -": 1,
        '[uimod] leaderfree: unexpected bytes at the homeless-probe b': 1,
        "[uimod] leaderfree: unexpected bytes in probe's captured-lea": 1,
        "[uimod] leaderfree: unexpected bytes in setup_player's landi": 1,
    },
    # install, stand-downs, failures; VERIFY and its WARNING need MapScrollVerify=1, which needs DebugLog=1
    "mapscroll.cpp": {
        '<m>': 2,
        '[uimod] mapscroll: VERIFY %d pixels differ (first at %d,%d) ': 1,
        '[uimod] mapscroll: VERIFY frames dumped (uimod_scroll_ours.r': 1,
        '[uimod] mapscroll: VirtualProtect failed\\n': 1,
        '[uimod] mapscroll: WARNING MapScrollVerify=1 -- every scroll': 1,
        "[uimod] mapscroll: installed on PRACX's redraw + move entrie": 1,
        '[uimod] mapscroll: no PRACX -> smooth scrolling n/a\\n': 1,
    },
    # reached only through the hooks InstallMapVisDiag puts in with DebugLog=1 (none without it)
    "mapvis.cpp": {
        '<s>': 1,
        '[uimod] mapvis: %s %08X (depth %d) %s from %s%s -> map visib': 1,
        '[uimod] mapvis: line cap reached -> no more mapvis lines thi': 1,
        "[uimod] mapvis: the editor's every-change budget is spent ->": 1,
    },
    # the install line and its failures
    "modernctl.cpp": {
        '<m>': 1,
        '<msg>': 1,
        '[uimod] modernctl: Console_editor_paints byte check FAILED @': 1,
        '[uimod] modernctl: PRACX drag sites unavailable -> Right-Cli': 1,
        '[uimod] modernctl: Shift-branch byte check FAILED @0x46EF8A ': 1,
        '[uimod] modernctl: byte check FAILED (MapWin_click 0x46E36D/': 1,
        '[uimod] modernctl: pick byte check FAILED (MapWin_click 0x46': 1,
        '[uimod] modernctl: unit array is not writable data -> Modern': 1,
    },
    # the audio verdict, failures, the affinity failures and the re-pin evidence
    "movie.cpp": {
        '<l>': 3,
        '<line>': 3,
        'could NOT be restored': 1,
        'could NOT be widened': 1,
        'gave up widening again': 1,
        'no watchdog thread, a re-pin will stay': 1,
        're-pinned during the movie, widening again:': 1,
    },
    # the install line and its failures
    "mptimefix.cpp": {
        '[uimod] mptimefix: VirtualProtect failed -> time widget fix ': 1,
        '[uimod] mptimefix: the multiplayer time widget no longer fla': 1,
        '[uimod] mptimefix: unexpected bytes in MultiWin_draw_time ->': 1,
    },
    # the install line and its failures
    "musicfix.cpp": {
        '[uimod] musicfix: VirtualProtect failed -> main-menu music f': 1,
        '[uimod] musicfix: the in-game music stops when a game ends\\n': 1,
        '[uimod] musicfix: trampoline alloc failed -> main-menu music': 1,
        '[uimod] musicfix: unexpected bytes at mapwin_system_shutdown': 1,
    },
    # the install summary and failures, the prewarm ring's drain (<line>), JUDGED
    "portrait.cpp": {
        '<line>': 1,
        '<msg>': 1,
        '[uimod] portrait: no patcher cave (unscaled exe) -> nothing ': 1,
        '[uimod] portrait: prewarm started (g=%d, scan mode %d, %d wo': 1,
        '[uimod] portrait: re-blit hooks installed (smooth vanilla po': 1,
        '[uimod] portrait: replacement leader portraits armed (load_f': 1,
        '[uimod] portrait: unexpected bytes at load_faction_art -> no': 1,
        '[uimod] portrait: unexpected bytes at thunk_art_core -> no r': 1,
        '[uimod] portrait: unexpected bytes at thunk_parity_reblit / ': 1,
    },
    # a player's file refused or unreadable; the helper itself (<msg>)
    "portrait_files.cpp": {
        '<msg>': 1,
        '[uimod] portrait: %s %s -> vanilla\\n': 1,
        '[uimod] portrait: %s: out of memory decoding %s -> vanilla\\n': 1,
        '[uimod] portrait: %s: replacement %s could not be reduced ->': 1,
        '[uimod] portrait: %s: replacement %s is not a complete PNG/J': 1,
        '[uimod] portrait: %s: replacement %s unreadable or too large': 1,
    },
    # the install line and its failures
    "pracxfocus.cpp": {
        '<buf>': 1,
        '[uimod] pracxfocus: installed (the game window keeps keyboar': 1,
        '[uimod] pracxfocus: no PRACX -> not needed\\n': 1,
    },
    # the install line and its failures
    "praxdrag.cpp": {
        '[uimod] praxdrag: VirtualProtect failed -> drag button left ': 1,
        "[uimod] praxdrag: bound to PRACX's drag-scroll sites\\n": 1,
        '[uimod] praxdrag: no PRACX -> map drag button not configurab': 1,
        '[uimod] praxdrag: prax.dll byte check FAILED -> map drag but': 1,
    },
    # install / stand-downs; the layout faults (<msg>, in a `fault || DebugLog` block); the helper (<s>)
    "prefs.cpp": {
        '<msg>': 2,
        '<s>': 1,
        '[uimod] Init: prefs tab hook installed (PrefWin_build entry)': 1,
        '[uimod] prefs: Longevity tab built\\n': 1,
        '[uimod] prefs: More button vtable is not the stock FlatButto': 1,
        '[uimod] prefs: desktop_init non-start call check FAILED -- n': 1,
        '[uimod] prefs: drag-hold delay unavailable -> no Drag Hold T': 1,
        '[uimod] prefs: gamma-imm / PrefWin_build byte check FAILED -': 1,
        '[uimod] prefs: no .pcave2 section (unpatched exe) -> Longevi': 1,
        '[uimod] prefs: trampoline alloc failed -- tab not installed\\': 1,
    },
    # failures; <done> is formatted only when the run failed jobs or DebugLog is on
    "prewarm.cpp": {
        '<done>': 1,
        '[uimod] portrait: prewarm stopped after %d failed jobs (sync': 1,
        '[uimod] portrait: prewarm worker %s (synchronous path from h': 1,
        '[uimod] portrait: prewarm worker ended without reporting (sy': 1,
        '[uimod] portrait: prewarm: CreateThread failed (%lu) -> sync': 1,
    },
    # the install line and its failures
    "pssphere.cpp": {
        '<msg>': 1,
        '<s>': 2,
        '[uimod] pssphere: Thinker: 0x408DBD is not a call into think': 1,
        '[uimod] pssphere: Thinker: base_energy 0x4EB560 chained, but': 1,
        '[uimod] pssphere: base_energy 0x4EB560 is neither vanilla no': 1,
        '[uimod] pssphere: no current would-be totals for a sphere / ': 1,
        '[uimod] pssphere: not the supported Thinker Mod build -> Pun': 1,
        '[uimod] pssphere: trampoline alloc FAILED -> Punishment Sphe': 1,
        '[uimod] pssphere: would-be psych totals failed the sanity ch': 1,
    },
    # the install line and its failures
    "riotfix.cpp": {
        '[uimod] riotfix: drone-riot base defection fixed (weights in': 1,
        '[uimod] riotfix: unexpected bytes in drone_riot -> base-defe': 1,
    },
    # the install line and its failures
    "rowarrowfix.cpp": {
        '[uimod] rowarrowfix: VirtualProtect failed -> the unit-row a': 1,
        '[uimod] rowarrowfix: base screen handler bytes differ -> the': 1,
        "[uimod] rowarrowfix: installed (the base screen's unit-row a": 1,
    },
    # the install line and its failures
    "rowindent.cpp": {
        '[uimod] rowindent: reply-row text indent scales with the UI ': 1,
        '[uimod] rowindent: unexpected bytes at 0x60D5FA -> reply lin': 1,
        '[uimod] rowindent: unexpected bytes at 0x60DB8B -> reply-row': 1,
    },
    # the install line and its failures
    "techwin.cpp": {
        '[uimod] techwin: breakthrough text boxes open at the top (3 ': 1,
        '[uimod] techwin: unexpected bytes at the breakthrough-window': 1,
    },
    # the Thinker half's pin and failures, its summary; <kOff> and the sync line behind NetSyncOn
    "thinkeraivis.cpp": {
        '<s>': 1,
        '[uimod] thinker: %s does not hold the expected ': 1,
        '[uimod] thinker: 1.0.1 byte checks: bombard scan %s, duel %s': 1,
        '[uimod] thinker: AI perception filter ported into thinker.dl': 1,
        '[uimod] thinker: action_airdrop detour failed -> airdrop div': 1,
        '[uimod] thinker: not the supported Thinker Mod build -> the ': 1,
        '[uimod] thinker: order_veh detour failed -> the AI perceptio': 1,
        "[uimod] thinker: the AI perception filter's engine half is n": 1,
        '[uimod] thinker: thinker.dll (stamp 0x%08X, image 0x%X) is n': 1,
        '[uimod] thinker: zoc_* detour failed after %d of 3 (zoc_any ': 1,
        '[uimod] thinker: zoc_* do not hold the expected ': 1,
    },
    # the pass summary, every failure, JUDGED; the pinned font decision picks Log or Dbg (Dbg|Log)
    "thinkercompat.cpp": {
        '<buf>': 1,
        '[uimod] thinker: %d site(s) applied, %d already ours, %d fai': 1,
        '[uimod] thinker: %s @ 0x%08X NOT applied: %s\\n': 1,
        '[uimod] thinker: %s @ 0x%08X NOT applied: the write did not ': 1,
        '[uimod] thinker: %s @ 0x%08X calls 0x%08X, neither our thunk': 1,
        '[uimod] thinker: %s @ 0x%08X cannot be applied: %s\\n': 1,
        '[uimod] thinker: %s @ 0x%08X is not a call (%02X) -> not cha': 1,
        '[uimod] thinker: %s @ 0x%08X: re-pointing the site failed ->': 1,
        "[uimod] thinker: %s @ 0x%08X: the engine's argument setup be": 1,
        '[uimod] thinker: %s @ 0x%08X: the re-pointed site did not re': 1,
        "[uimod] thinker: %s @ 0x%08X: thinker.dll's image range is u": 1,
        '[uimod] thinker: %s: VirtualAlloc failed -> not chained\\n': 1,
        '[uimod] thinker: %s: table has no tail fixup -> not chained\\': 1,
        '[uimod] thinker: %s: the cave thunk/core bytes differ from t': 1,
        '[uimod] thinker: %s: the cave thunk/core is not mapped (an e': 1,
        '[uimod] thinker: %s: the table does not have the shape this ': 1,
        '[uimod] thinker: PRACX + Thinker compatibility pass (%u site': 1,
        '[uimod] thinker: base-screen font decision: %s (Thinker: %s)': 1,
        '[uimod] thinker: base-screen font decision: the supported bu': 1,
        '[uimod] thinker: developer setting DevAssumeThinkerBaseText=': 1,
        '[uimod] thinker: undo @ 0x%08X: not a call (%02X) -> left al': 1,
        "[uimod] thinker: undo @ 0x%08X: write failed -> Thinker's ca": 1,
        "[uimod] thinker: witness unavailable: the base screen's leav": 1,
        '[uimod] thinker: witness: %s has not run during an enlarged ': 1,
    },
    # the install line and its failures
    "thinkertext.cpp": {
        '<s>': 1,
        '[uimod] thinker: %s does not hold the expected ': 1,
        '[uimod] thinker: base-screen text: %d Thinker lines re-ancho': 1,
        '[uimod] thinker: not the supported Thinker Mod build -> Thin': 1,
        '[uimod] thinker: the energy-tab painter does not reference l': 1,
        '[uimod] thinker: thinker.dll (stamp 0x%08X, image 0x%X) is n': 1,
    },
    # the Thinker identity and pin, the off-pin dialog and the player's answer, failures
    "thinkerversion.cpp": {
        '<buf>': 1,
        "[uimod] thinker: Don't ask me again: the ini path is unknown": 1,
        '[uimod] thinker: Update now: %s is missing\\n': 1,
        '[uimod] thinker: Update now: refused (a path or the manifest': 1,
        '[uimod] thinker: Update now: the environment could not be re': 1,
        '[uimod] thinker: Update now: the game directory is unknown\\n': 1,
        '[uimod] thinker: Update now: the installer copy (%s) does no': 1,
        '[uimod] thinker: Update now: the installer copy is \\"%s\\", o': 1,
        '[uimod] thinker: Update now: the system directory is unknown': 1,
        '[uimod] thinker: \\"%s\\" (stamp 0x%08X, image 0x%X%s) is not ': 1,
        '[uimod] thinker: a Thinker Mod change is unfinished -> asked': 1,
        '[uimod] thinker: a required memory patch could not be applie': 1,
        '[uimod] thinker: dialog: app themed %d, theme active %d, com': 1,
        '[uimod] thinker: loaded at %p (%u KB), \\"%s\\": the supported': 1,
        '[uimod] thinker: not asked (\\"Don\'t ask me again\\" for %s)\\n': 1,
        '[uimod] thinker: not loaded\\n': 1,
        '[uimod] thinker: one-phase bootstrap -> a box only (no Updat': 1,
        '[uimod] thinker: the dialog could not be created (error %lu)': 1,
        '[uimod] thinker: the installer is running -> the game ends h': 1,
        "[uimod] thinker: the player chose Don't ask me again -> [UIM": 1,
        "[uimod] thinker: the player chose Don't ask me again but %s ": 1,
        '[uimod] thinker: the player chose Not now (asked again next ': 1,
        '[uimod] thinker: the player chose Update now\\n': 1,
        '[uimod] thinker: the player closed the dialog -> the game en': 1,
        '[uimod] thinker: the process is quitting -> no answer\\n': 1,
        '[uimod] thinker: the version string at %p (from 0x%08X): %s ': 1,
    },
    # the update check's result and flow, the player's answers and the ini they write, failures
    "update.cpp": {
        '  item base %s>%s': 1,
        '  item new %s \\"%s\\" %s %llu': 1,
        '  item stale %s \\"%s\\" %s>%s %llu': 1,
        '%d stale pack(s) with ids this build does not know -> left a': 1,
        '<item, lvupd::DeclineVersionFor(true, u.f>': 1,
        '<item, lvupd::kDeclineAny>': 1,
        '<msg>': 1,
        '<u.stale[i].id, lvupd::DeclineVersionFor(>': 1,
        'CreateThread failed (%lu) -> no update check': 1,
        'Esc on reply %d -> read as Not now': 1,
        'PRACX not loaded: this build is not a supported update targe': 1,
        'Thinker consent %s: %s': 1,
        'Thinker consent removed (%s)': 1,
        'a new start: a consent is only ever for the update it was gi': 1,
        'answer refused (%s at line %d) -> treated as could-not-check': 1,
        'base': 1,
        'check disabled ([UIMod] CheckForUpdates=0) -> no update chec': 1,
        'check done: exit %d, %lu bytes, %lu ms%s%s%s%s': 1,
        'check held back %lu s (--lv-delay)': 1,
        'check ran on CPUs 0x%llx (created on 0x%llx%s)': 1,
        'check started': 1,
        'check started (test manifest from --lv-manifest: %ls)': 1,
        'could not build the check command line (a quote in a path?) ': 1,
        'could not check (offline, untrusted manifest or installer er': 1,
        'could not write uimod_update.txt -> prompt not shown': 1,
        'declined -> DeclinedUpdates=%s%s': 1,
        'declines: ini path unknown; nothing written': 1,
        "declines: no version to decline '%s' at; nothing written": 1,
        "declines: refused item '%s' at '%s'": 1,
        'declines: the DeclinedUpdates value could not be read faithf': 1,
        "exit requested (in game) -> ControlTurnA = 1 (the Quit menu'": 1,
        'exit requested (in game) -> game state changed under the pro': 1,
        'exit requested (in game) -> the engine is already leaving (C': 1,
        'exit requested (main menu) -> TOPMENU returns EXIT': 1,
        'exit requested (main menu) -> the menu strip is no longer th': 1,
        'game directory unknown -> no update check': 1,
        'game path too long -> no update check': 1,
        'hand-off failed (ResumeThread error %lu): %ls': 1,
        'hand-off failed (error %lu): %ls': 1,
        'hand-off ran on CPUs 0x%llx (created on 0x%llx)': 1,
        'hand-off: %ls': 1,
        'hand-off: %ls not found': 1,
        'hand-off: module list refused; nothing spawned': 1,
        'hand-off: refused (a path, the manifest value or a module id': 1,
        "kill-on-close job not available (error %lu; a launcher's job": 1,
        'main-menu gate: first idle strip, popup label \\"%s\\" -> %s': 1,
        "main-menu hook: the write to Popup_start's entry failed and ": 1,
        "manual install required (reason '%s') -> the player will be ": 1,
        'nothing to offer (latest %s) -> nothing will be shown': 1,
        'nothing to offer (latest release withheld) -> nothing will b': 1,
        'presenting (%s)': 1,
        'prompt shown (%s) -> reply %d \\"%s\\"': 1,
        'resident updater not found (%ls missing) -> no update check ': 1,
        'result: latest %s -> the player will be asked at the main me': 1,
        'result: latest %s, only packs this version does not know -> ': 1,
        'save cancelled -> update aborted; nothing spawned, the game ': 1,
        'save game dialog -> %s': 1,
        'startup notice NOT shown (popup failed) -> nothing remembere': 1,
        'startup notice already shown for this problem set ([UIMod] %': 1,
        'startup notice queued (shown at the main menu / turn start)': 1,
        'startup notice shown (reply %d) -> [UIMod] %ls=%ls': 1,
        'startup notice: problem set %ls is gone -> [UIMod] %ls clear': 1,
        'subscribe-all: declines cleared%s; Thinker mismatch question': 1,
        'the resident installer is older than this build (or its VERS': 1,
        'the update carries a Thinker step: have \\"%s\\", offered \\"%s': 1,
        'the updater could not be started': 1,
        'turn-begin hook armed (3 control_turn call sites; Console_hu': 1,
        "turn-begin hook: neither Console_human_turn's entry nor call": 1,
        "turn-begin hook: the write to Console_human_turn's entry fai": 1,
        'update declined this launch -> pack offers deferred to the n': 1,
    },
    # the boot mode, the switch policy, mode changes, failures, JUDGED
    "vidmode.cpp": {
        '%s': 1,
        '<line>': 1,
        '<msg>': 2,
        '[uimod] vidmode: Win_window_line_raw 0x5F2AC0 byte check FAI': 1,
        '[uimod] vidmode: [UIMod] FullscreenModeSwitch=1 -> PRACX swi': 1,
        '[uimod] vidmode: bound to PRACX window code\\n': 1,
        '[uimod] vidmode: desktop mode restored (PRACX switched it be': 1,
        '[uimod] vidmode: display-mode switch suppressed (the monitor': 2,
        "[uimod] vidmode: flip site not PRACX's -> PRACX's full-frame": 1,
        '[uimod] vidmode: no PRACX -> display modes disabled\\n': 1,
        '[uimod] vidmode: prax.dll byte check FAILED -> display modes': 1,
        'backdrop: hidden': 1,
        'backdrop: over %ld,%ld %ldx%ld%s': 1,
        'popup: %s at %ld,%ld %ldx%ld on the monitor %ld,%ld %ldx%ld': 1,
        'restore: PRACX refused SetWindowed (movie)': 1,
    },
    # up / stand-down / failures, a release the player asked for; the hotkey and the stall each pick Log or Dbg by
    # their case (Dbg|Log)
    "vidwatch.cpp": {
        '%s ->%s': 1,
        '<line>': 1,
        '[UIMod] EscapeHotkey=%s not understood (e.g. Ctrl+Alt+Shift+': 1,
        'came up after the game thread made its own backdrop -> watch': 1,
        'could not start (%lu) -> backdrop on the game thread, no wat': 1,
        'did not come up in 2 s -> the backdrop stays on the game thr': 1,
        'escape hotkey %s registered (releases the pointer and the ba': 1,
        'escape hotkey off ([UIMod] EscapeHotkey)': 1,
        'the game thread did not answer for %lu ms (nothing released)': 1,
        'up (releases on a display change or the escape hotkey; probe': 1,
    },
    # the install line and its failures
    "viewdragfix.cpp": {
        '[uimod] viewdragfix: VirtualProtect failed -> view-mode drag': 1,
        '[uimod] viewdragfix: a view-mode drag arms no move line (pre': 1,
        '[uimod] viewdragfix: unexpected bytes in go_timer -> view-mo': 1,
    },
    # the install line and its failures
    "wheel.cpp": {
        '[uimod] wheel: modal wheel capture installed\\n': 1,
        '[uimod] wheel: t_wheel_stc not found -> exe wheel heads use ': 1,
        "[uimod] wheel: thinker.dll is loaded but the game window's p": 1,
    },
    # the display records handed to vidmode.cpp's sink (JUDGED)
    "vidsafety.h": {
        '<fx, line>': 6,
        'converge: -> scaled Fullscreen': 1,
        'converge: deferred to the display restore': 1,
        'converge: deferred until the file dialog closes': 1,
        "converge: dropped (nothing of PRACX's to undo any more)": 1,
        'converge: the last one never arrived -> posted again': 1,
        'display:   no monitor': 1,
        'display: restore undecided (no monitor) -> waiting': 1,
        'display: the game was re-activated -> it plays where it is u': 1,
        "display: the game's monitor is gone -> nothing held until it": 1,
        'escape: hotkey -> clip, topmost and backdrop held off until ': 1,
        'escape: the game is active again -> clip / topmost allowed': 1,
    },
    # HD art hooks (hd-terrain-hooks): the install line, its stand-downs and the pack's failures (unusable, no
    # memory, a cell outside it); the helpers that write them (<...>)
    "basehd.cpp": {
        '<*e, FactionFile(f), 1 + size * 101, 1 + >': 1,
        '<*e, FactionFile(f), x, y, w, h>': 1,
        '<buf>': 1,
        '<stem>': 1,
        "[basehd] %s %s (want an 8-bit %dx%d PCX in %s.pcx's palette)": 1,
        '[basehd] %s: no memory to cut a base sprite -> stock at %dx%': 1,
        '[basehd] %s: the cell (%d,%d) %dx%d lies outside the pack ->': 1,
        '[basehd] %s: the faction file %s.pcx has no readable palette': 1,
        '[basehd] all %d pack records are in use -> stock bases for %': 1,
        '[basehd] bases\\\\%s_x%d.pcx has no art in any base cell -> st': 1,
        '[basehd] installed: base sprites from bases\\\\*_x%d.pcx (extr': 1,
        '[basehd] no Longevity Preferences tab on this exe -> HD base': 1,
        '[basehd] no room for a %dx%d scratch -> stock at that size\\n': 1,
        '[basehd] no usable pack in bases\\\\ -> HD bases NOT installed': 1,
        '[basehd] unexpected bytes at draw call %X -> HD bases NOT in': 1,
        '[basehd] unexpected bytes at extract call %X -> HD bases NOT': 1,
    },
    # HD art hooks (hd-terrain-hooks): the install line, its stand-downs, the pack's failures and the pieces it
    # lacks (left empty); the helpers that write them (<...>)
    "menuhd.cpp": {
        '<buf>': 1,
        '<stem, L, rw, rh>': 1,
        '<stem, L.num, L.den, px, rw, rh, rw>': 1,
        'S3L2C2': 1,
        '[menuhd] could not detour Buffer_load_pcx / desktop_init -> ': 1,
        '[menuhd] installed: HD main menu + planet setup from menu\\\\h': 1,
        '[menuhd] menu\\\\hd\\\\%s %s (want an 8-bit %dx%d PCX) -> not sh': 1,
        '[menuhd] menu\\\\hd\\\\%s is not an 8-bit %dx%d RLE PCX -> not s': 1,
        '[menuhd] menu\\\\hd\\\\space_x%d.pcx %s (want an 8-bit %dx%d PCX': 1,
        '[menuhd] menu\\\\hd\\\\space_x%d.pcx %s -> stock menu\\n': 1,
        '[menuhd] no %dx%d drawing surface -> HD pictures not shown u': 1,
        '[menuhd] no Longevity Preferences tab on this exe -> HD menu': 1,
        '[menuhd] no memory for a %dx%d menu -> stock menu\\n': 1,
        '[menuhd] no memory for menu\\\\hd\\\\%s -> not shown\\n': 1,
        '[menuhd] not in the pack (left empty): %s\\n': 1,
        "[menuhd] unexpected bytes at Buffer_load_pcx's entry -> HD m": 1,
        '[menuhd] unexpected bytes at SetupWin_draw_item call %X -> H': 1,
        "[menuhd] unexpected bytes at desktop_init's or Buffer_close'": 1,
        "[menuhd] unexpected bytes at the opening's stretch %X -> HD ": 1,
    },
    # HD art hooks (hd-terrain-hooks): the install line, its stand-downs and the pack's failures; its writer (<buf>)
    "objecthd.cpp": {
        '<buf>': 1,
        "[objecthd] %s %s (want an 8-bit %dx%d PCX in %s.pcx's palett": 1,
        '[objecthd] %s could not be loaded (no memory) -> stock objec': 1,
        '[objecthd] %s has no art in any object cell -> stock objects': 1,
        '[objecthd] %s: no memory to cut an object -> stock at %dx%d\\': 1,
        '[objecthd] %s: the cell (%d,%d) lies outside the pack -> tha': 1,
        '[objecthd] %s: the stock %s.pcx has no readable palette -> s': 1,
        '[objecthd] found %d + %d draw calls in the terrain pass, exp': 1,
        '[objecthd] installed: %d TER1 / TER1WRECK objects from terra': 1,
        '[objecthd] no Longevity Preferences tab on this exe -> HD ob': 1,
        '[objecthd] no room for a %dx%d scratch -> stock at that size': 1,
        '[objecthd] no usable pack in terrain\\\\ -> HD objects NOT ins': 1,
        '[objecthd] unexpected bytes at Datalinks draw %X -> HD objec': 1,
        '[objecthd] unexpected bytes at SpriteBox draw %X -> HD objec': 1,
        '[objecthd] unexpected bytes at popup picture draw %X -> HD o': 1,
        '[objecthd] unexpected bytes at sprite cut %X -> HD objects N': 1,
    },
    # HD art hooks (hd-terrain-hooks): the install line, its stand-downs, the packs' failures and the level cut
    # (JUDGED); the rainfall checks name their piece as an argument (the coast composites, the border)
    "terrainhd.cpp": {
        '<buf>': 1,
        '[terrainhd] %d textures at %dx (%d from texture_x8.pcx, %d f': 1,
        "[terrainhd] RAINFALL's colour lists or palette are not the k": 1,
        '[terrainhd] could not patch the span stores -> HD terrain NO': 1,
        '[terrainhd] could not read the band at row %d of texture_x8.': 1,
        '[terrainhd] installed: terrain\\\\texture_x8.pcx (22 texture c': 1,
        '[terrainhd] no Longevity Preferences tab on this exe -> HD t': 1,
        '[terrainhd] no address room for the %dx level (%u MB) -> sto': 1,
        '[terrainhd] no memory for a %dx code map -> stock terrain un': 1,
        '[terrainhd] no memory for the stock copy -> stock terrain un': 1,
        '[terrainhd] no palette in texture.pcx -> HD terrain NOT inst': 1,
        '[terrainhd] rainfall_x8.pcx: %d texels of %s are not one of ': 1,
        '[terrainhd] terrain\\\\rainfall_x8.pcx is not usable (%s) -> s': 1,
        '[terrainhd] terrain\\\\texture_x8.pcx is not usable (%s) -> st': 1,
        '[terrainhd] texture %d is not a stock %dx%d texture -> stock': 1,
        '[terrainhd] unexpected bytes at a span store -> HD terrain N': 1,
        '[terrainhd] unexpected bytes at engine function %X -> HD ter': 1,
        '[terrainhd] unexpected bytes at terrain pass call %X -> HD t': 1,
        '[terrainhd] unexpected bytes at texture cut %X -> HD terrain': 1,
        'the first coast composite': 1,
        'the territory border': 1,
    },
}


def test_every_ungated_line_is_on_the_kept_list():
    found = L.scan_dir(SRC)
    problems = []
    for name in sorted(set(found) | set(KEPT)):
        have = Counter(lit for _, lit, _ in found.get(name, []))
        want = Counter(KEPT.get(name, {}))
        for lit in sorted(set(have) | set(want)):
            if have[lit] > want[lit]:
                lines = [ln for _, x, ln in found[name] if x == lit]
                problems.append(f"{name}:{lines}: a new ungated uimod.log line {lit!r}: gate it behind DebugLog "
                                f"(UimodDbg / UimodDbgf / a module Dbg / `if (UimodDebugLogOn())`, uimodlog.h) or, if "
                                f"support needs it, add it to KEPT with its reason")
            elif have[lit] < want[lit]:
                problems.append(f"{name}: KEPT lists {lit!r} x{want[lit]}, the source has {have[lit]}: update KEPT")
    assert not problems, "\n".join(problems)


def test_the_judged_lines_are_still_kept():
    for (name, lit), why in JUDGED.items():
        assert KEPT.get(name, {}).get(lit), (name, lit, why)


@pytest.mark.parametrize("name", sorted(p.name for p in SRC.glob("*.cpp")))
def test_no_gated_line_is_formatted_before_its_gate(name):
    assert L.format_before_gate(src(name)) == [], f"{name}: a UimodDbg line is formatted before any DebugLog check"


# the files whose own Dbg is a DebugLog-gated helper (movie.cpp's goes to the debugger only: not a log line)
DBG_GATED = {"vidwatch.cpp", "update.cpp", "thinkercompat.cpp", "mapscroll.cpp"}


@pytest.mark.parametrize("name", sorted(p.name for p in list(SRC.glob("*.cpp")) + list(SRC.glob("*.h"))))
def test_no_gated_line_does_work_in_its_arguments(name):
    """A gated helper's arguments are evaluated before its check: they may read, not work (a file check, a walk)."""
    helpers = L.GATED_HELPERS + (("Dbg",) if name in DBG_GATED else ())
    assert L.work_in_gated_args(src(name), helpers) == [], name


def test_the_shared_gate():
    init = src("init.cpp")
    dbgf = init[init.index("void UimodDbgf(const char* fmt, ...)"):]
    assert dbgf.split("{", 1)[1].lstrip().startswith("if (!UimodDebugLogOn()) return;")
    assert "if (UimodDebugLogOn()) UimodLog(msg);" in init
    assert "g_debugLog = GetPrivateProfileIntA(\"UIMod\", \"DebugLog\", 0, ini) != 0 ? 1 : 0;" in init
    h = src("uimodlog.h")
    for d in ("void UimodLog(const char* msg);", "bool UimodDebugLogOn();", "void UimodDbg(const char* msg);",
              "void UimodDbgf(const char* fmt, ...);"):
        assert d in h


@pytest.mark.parametrize("name,head", [
    ("vidmode.cpp", "void Dbgf(const char* fmt, ...)"),
    ("vidwatch.cpp", "void Dbg(const char* fmt, ...)"),
    ("update.cpp", "void Dbg(const char* fmt, ...)"),
    ("thinkercompat.cpp", "void Dbg(const char* fmt, ...)"),
    ("prewarm.cpp", "void SayDbg(const char* fmt, ...)"),
])
def test_each_gated_helper_opens_with_the_check(name, head):
    text = src(name)
    body = text[text.index(head):].split("{", 1)[1].lstrip()
    assert body.startswith("if (!UimodDebugLogOn()"), (name, body[:60])


@pytest.mark.parametrize("name,needle", [
    # the families the owner named
    ("aivis.cpp", "g_curTurn = UimodDebugLogOn() ? reinterpret_cast<const int*>(At(kVA_CurrentTurn)) : nullptr;"),
    ("mapvis.cpp", "void InstallMapVisDiag()\n{\n"),
    ("comdlg.cpp", "if (!UimodDebugLogOn() || g_lines >= kMaxLines) return;"),
    ("vidwatch.cpp", '(watch.stallMs >= kStallPlayerMs ? Log : Dbg)("the game thread did not answer for %lu ms'),
    ("portrait.cpp", 'UimodDbgf("[uimod] portrait: faction %d (%s): %d of 4 portrait slots replaced'),
    ("prefs.cpp", 'UimodDbg("[uimod] prefs: Longevity tab rebuilt'),
    # the per-event chatter found on the way
    ("vidmode.cpp", 'Dbgf("topmost: %s"'),
    ("vidmode.cpp", 'Dbgf("clip: pointer held in'),
    ("vidmode.cpp", 'Dbgf("clip: released")'),
    ("vidmode.cpp", 'Dbgf("dialog: a Windows file dialog opens'),
    ("thinkercompat.cpp", 'Dbg("[uimod] thinker: undo @ 0x%08X: Thinker\'s'),
    ("thinkercompat.cpp", 'Dbg("[uimod] thinker: witness: %s ran'),
    ("movie.cpp", "if (UimodDebugLogOn()) {                     // per movie"),
    ("praxdrag.cpp", 'UimodDbgf("[uimod] praxdrag: map drag button = %s'),
    ("rowarrowfix.cpp", 'UimodDbg("[uimod] rowarrowfix: hid the base screen'),
    ("interludekey.cpp", 'UimodDbg("[uimod] interludekey: swallowed the character'),
])
def test_the_named_families_are_gated(name, needle):
    text = src(name)
    assert needle in text, (name, needle)
    if name == "mapvis.cpp":
        body = text[text.index(needle) + len(needle):]
        assert re.sub(r"^\s*//[^\n]*\n", "", body, flags=re.M).lstrip().startswith("if (!UimodDebugLogOn()) return;")


def test_the_mask_lines_stay_ungated():
    """compare_net_logs.py reads them, and section 10 of the 5.6 checklist (whatever DebugLog says): the writer call
    after each mask line's format is one the scan reports as ungated."""
    aivis = src("aivis.cpp")
    lines = aivis.split("\n")
    reported = {ln for _, _, ln in L.scan_text("aivis.cpp", aivis)[1]}
    for fmt, writer in (('"[uimod] aivis: settings mask sent to clients=%08X\\n"', "NetSyncLog(s);"),
                        ('"[uimod] aivis: host settings mask=%08X (%s)\\n"', "UimodLog(s);")):
        at = next(i for i, x in enumerate(lines) if fmt in x)
        call = next(i for i in range(at, at + 6) if writer in lines[i]) + 1
        assert call in reported, (fmt, call)


def test_a_long_stall_is_a_players_line():
    """vidwatch: a routine stall (1-4 s) is a development line; one of 10 s or more (a freeze that recovered) is not."""
    w = src("vidwatch.cpp")
    assert "constexpr unsigned long kStallPlayerMs = 10000;" in w
    assert "(watch.stallMs >= kStallPlayerMs ? Log : Dbg)(" in w


def test_the_aivis_tracers_need_debuglog_too():
    """AiVisDebug=1's per-event tracer lines are a developer's: DebugLog=1 as well (they sit in KEPT as <s>/<r>)."""
    assert 'g_debug = UimodDebugLogOn() && GetPrivateProfileIntA("UIMod", "AiVisDebug", 0, ini) != 0;' in src("aivis.cpp")


@pytest.mark.parametrize("body,reported", [
    ('if (UimodDebugLogOn()) UimodLog("x");', 0),
    ('if (a && UimodDebugLogOn()) { UimodLog("x"); }', 0),
    ('if (!UimodDebugLogOn()) return;\n    UimodLog("x");', 0),
    ('if (!(UimodDebugLogOn())) UimodLog("x");', 1),        # writes only with it OFF
    ('if (! UimodDebugLogOn()) UimodLog("x");', 1),
    ('if (UimodDebugLogOn() == false) UimodLog("x");', 1),
    ('if (UimodDebugLogOn() ? 0 : 1) UimodLog("x");', 1),
    ('if (a || UimodDebugLogOn()) { UimodLog("x"); }', 1),    # the other side writes with it off
    ('if (UimodDebugLogOn()) G();\n    UimodLog("x");', 1),   # a positive head gates its one statement only
    ('::UimodLog("x");', 1),
    ('(a ? Dbg : UimodLog)("x");', 1),
])
def test_the_scan_itself(body, reported):
    """The guard's own rules, on small functions: what counts as gated and what does not."""
    assert len(L.scan_text("x.cpp", "void F()\n{\n    " + body + "\n}\n")[1]) == reported, body
