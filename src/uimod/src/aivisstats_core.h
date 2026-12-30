// The AI perception filter's per-turn counters (aivis.cpp / thinkeraivis.cpp count; aivis.cpp writes the lines). Kept
// free of the Windows API and of the engine so a self-test can drive it (work\tests\test_aivis_stats.py).
//
// Why (owner 2026-11-27): the in-game check of the cloak filter (IN-GAME-CHECKS-5.6.md section 9) could not be confirmed
// from uimod.log -- the release build said only that the filter was installed, never that it acted.
//
// What is counted: each answer the filter CHANGED, at the moment it changed it, per acting faction (the AI that plans,
// the firer, the mover) and per family -- the engine planner's four primitives (veh_at / veh_who / anything_at /
// stack_check, the 128 sites), Thinker's planner (non_ally_in_tile, stack_search, allow_combat, the two at_war unit
// loops, allow_airdrop's pact check; the counter-battery call's column is a debug counter, see kPillage), the bump, the pathfinder, zone of control, the airdrop
// diversion, the bombard scan's skips (an undetected stack, for an AI firer and for a human one; a stack that cannot take
// the shot; under Thinker its own columns, passed_*, count every stack the scan passes by, as Thinker's own rule is not re-asked), the repaired duel (fought, blocked, declined) and the hasty-duel question (answered either way). A count
// is one integer increment. Four sites answer WITHOUT asking the original (the engine planner's stack_check, Thinker's
// stack_search and allow_combat, the engine half's bombard scan skips); there the original -- a pure read: a walk of the
// stack and diplomacy lookups, no write, no random number, no message -- is asked too on the filtered path, and the
// answer counted only when the filter changed it (owner 2026-11-27, option A). Under Thinker the scan skip asks nothing
// of Thinker's own rule (no copy of it, owner 2026-12-23): every stack it passes by is counted, with the reason. Nothing
// else is computed for a count.
//
// When: a turn is the game's turn number (CurrentTurn). Every count first compares it with the turn being counted; on a
// change the finished turn's counts go to a small queue and the counters start at zero. A game start or load and a
// desktop teardown close the turn in progress too (a reload of the same turn number must not merge two timelines). The
// queue is written to the log from the game thread's message hook (aivis.cpp AiVisStatsPoll) or at a teardown, never
// from a decision: no I/O, no allocation, no float on any counting path. Observation only: nothing here is read back by
// any decision, so no answer, no random number and no network message changes.
//
// A turn records the filter's state and the human-faction mask when it OPENS (the line describes that turn, not the
// moment it is written); the poll notes a state change seen during the turn, and the status line says so.
#pragma once

#include <climits>
#include <cstdio>
#include <cstring>

namespace aivisstats {

enum Kind {
    kEnginePlanner = 0,   // engine enemy_move: veh_at / veh_who / anything_at / stack_check read "nothing there"
    kNonAlly,             // Thinker non_ally_in_tile: "no non-pact unit here"
    kStackSearch,         // Thinker stack_search: "nothing of that kind here"
    kAllowCombat,         // Thinker allow_combat: "no commlinked neutral forbids it"
    kAtWar,               // Thinker's two at_war unit loops: "not at war" with a unit it has not seen
    kPillage,             // Thinker's counter-battery call, a debug counter: a filtered AI firer's shot at a stack it
                          // has never seen. The 1.0.0 refusal there stays stood down (owner 2026-12-05); fix 2's scan
                          // passes such a stack by first, so this stays 0 (5.6.2 on, owner 2026-12-23). Counted only
                          // while bit 6 (the AI firers' scan rule) is in force: elsewhere Thinker's own rule picks such
                          // a stack by design, which is no leak. It counts what happened, not a changed answer
    kAirdropPact,         // Thinker allow_airdrop: an unseen unit is no obstacle
    kBump,                // order_veh: a step into an unseen hidden stack discovers it (no blind attack)
    kPath,                // the pathfinder: an unseen hidden stack's tile reads unoccupied (each tile weighed: many per route)
    kZoc,                 // zone of control: unseen human hidden units leave none where there was some (each question;
                          // never the natives' row: faction 0 keeps the engine's answer)
    kAirdropDivert,       // action_airdrop: the drop lands beside an unseen defender (the executing call)
    kBombAiHidden,        // bombard scan, AI firer: an undetected stack the scan would have stopped at is passed by
    kBombHumanHidden,     // bombard scan, human firer: the same
    kBombIneligible,      // bombard scan, any firer: a stack the scan would have stopped at that cannot take the shot
                          // (the repaired duel) is passed by
    kDuelFought,          // the repaired counter-battery duel was fought
    kDuelBlocked,         // ... was blocked (no fair duel: no shot, no damage)
    kDuelDeclined,        // ... the human answered the hasty-duel question "Await preparations"
    kHastyAssault,        // the hasty question (#HASTY / DUELHASTY) answered "Order the assault"
    kHastyAwait,          // ... answered "Await preparations"
    // Thinker's own scan (5.6.2 on: thinkeraivis.cpp BombDefendT -> aivis.cpp BombardPass). Thinker's rule is not
    // re-asked, so these count EVERY stack the scan passes by, not a changed answer as the engine half's three do
    kBombPassAiHidden,    // Thinker scan, AI firer: an undetected stack passed by
    kBombPassHumanHidden, // Thinker scan, human firer: the same
    kBombPassUnfit,       // Thinker scan, any firer: a stack that cannot take the shot (the repaired duel) passed by
    kKinds
};

constexpr int kFactions = 8;
constexpr int kQueue = 8;

// The filter's state when a turn ends (aivis.cpp InForceState), for the turn's status line.
enum State { kInForce = 0, kSettingOff, kThinkerOff, kNetHostOff, kNotInstalled, kNoCarrier, kStates };

// The AI filter's own setting ("AI Cannot See Cloaked Units", [UIMod] AiRespectsCloak) and whether it is in force. The
// human rows (path_tiles, bombard hidden_human) and the duel / hasty columns follow their own always-on rules and can
// count while this says NOT in force.
inline const char* StateText(int s)
{
    switch (s) {
    case kInForce:      return "the AI filter was in force (AI Cannot See Cloaked Units: on)";
    case kSettingOff:   return "the AI filter was NOT in force: AI Cannot See Cloaked Units is off";
    case kThinkerOff:   return "the AI filter was NOT in force: Thinker is loaded and the filter's Thinker half did not install (not the supported build, or its checks failed: see the thinker lines)";
    case kNetHostOff:   return "the AI filter was NOT in force: network game, and the host's settings have it off (or none arrived yet)";
    case kNotInstalled: return "the AI filter was NOT in force: it is not installed (see its install line)";
    case kNoCarrier:    return "the AI filter was NOT in force: network game, and the net carrier is not installed";
    default:            return "the AI filter's state is unknown";
    }
}

// What a turn opens with: the state (low byte), the human-faction mask (bits 8..15) and bit 16, set when the
// counter-battery watch (kPillage) does not count this turn: under Thinker with bit 6 not in force.
constexpr unsigned kPackPillageOff = 1u << 16;
inline unsigned Pack(int state, unsigned humans, bool pillageOff = false)
{
    return (static_cast<unsigned>(state) & 0xFF) | ((humans & 0xFF) << 8) | (pillageOff ? kPackPillageOff : 0u);
}

struct Turn {
    int turn;
    int state;                            // when the turn opened
    int lastState;                        // the last state the poll saw during the turn (== state: no change)
    unsigned humans;                      // the human-faction mask when the turn opened
    bool pillageOff;                      // the counter-battery watch did not count (Pack bit 16) when it opened
    bool lastPillageOff;                  // ... the last time the poll looked during the turn
    bool pillageChanged;                  // ... and differed from the opening value at some point during the turn
    int c[kFactions][kKinds];
};

struct Stats {
    int turn = INT_MIN;                   // the turn being counted (INT_MIN: none)
    int openState = kInForce, lastState = kInForce;
    unsigned humans = 0;
    int c[kFactions][kKinds] = {};
    Turn q[kQueue] = {};                  // finished turns not yet written
    int head = 0, n = 0, dropped = 0;     // ring; `dropped` = finished turns the ring had no room for
    bool pillageOff = false;              // the turn in progress opened with the counter-battery watch off (Pack bit 16)
    bool lastPillageOff = false;          // ... and the poll's last view of it
    bool pillageChanged = false;          // ... which differed from the opening value at some point (sticky)

    // The turn in progress (if any) goes to the queue with what it opened with; nothing is counted until Open.
    void Close()
    {
        if (turn != INT_MIN) {
            if (n == kQueue) {            // the oldest unwritten turn gives way (the poll writes long before this)
                head = (head + 1) % kQueue;
                --n;
                ++dropped;
            }
            Turn& t = q[(head + n) % kQueue];
            t.turn = turn;
            t.state = openState;
            t.lastState = lastState;
            t.humans = humans;
            t.pillageOff = pillageOff;
            t.lastPillageOff = lastPillageOff;
            t.pillageChanged = pillageChanged;
            memcpy(t.c, c, sizeof c);
            ++n;
        }
        memset(c, 0, sizeof c);
        turn = INT_MIN;
    }

    // After a desktop teardown the game may still pump messages with the old turn number before it halts or reloads
    // (audit 2026-11-27): the poll must not re-open that turn and write a second, empty line for it. The seal lifts at
    // the next desktop_init (Restart / Resume) or at the main menu; a counted decision opens its turn regardless.
    // `seal` is false when nothing would lift it at a desktop_init (aivis.cpp: the start hook is not armed): then the
    // poll re-opens as before, rather than losing every later turn's status line.
    bool sealed = false;

    void Teardown(bool seal) { Close(); sealed = seal; }   // a desktop teardown (mapwin_system_shutdown)
    void Restart()  { Close(); sealed = false; }    // a game start or load (desktop_init): the old turn stands alone
    void Resume()   { sealed = false; }             // a desktop_init inside the same game (not a start): go on counting

    // The message-hook poll in the game thread: `halted` = GameHalted (the main menu); `open` as in Count; `state` =
    // the filter's state now and the watch's bit, packed as Pack does (aivis.cpp StateNow).
    template <typename OpenFn, typename StateFn> void Poll(int now, bool halted, OpenFn open, StateFn state)
    {
        if (halted) {
            Close();
            sealed = false;
        } else if (turn == INT_MIN) {
            if (!sealed) Open(now, open());     // the first turn of a game: nothing to close
        } else if (now != turn) {
            Roll(now, open());
        } else {
            Observe(state());
        }
    }

    // A turn opens: `open` = Pack(state, humans) now.
    void Open(int now, unsigned open)
    {
        sealed = false;
        turn = now;
        openState = lastState = static_cast<int>(open & 0xFF);
        humans = (open >> 8) & 0xFF;
        pillageOff = lastPillageOff = (open & kPackPillageOff) != 0;
        pillageChanged = false;
    }

    // The turn number changed: the finished turn goes to the queue, the new one opens.
    void Roll(int now, unsigned open)
    {
        Close();
        Open(now, open);
    }

    // The poll's view of the state during the turn (the status line names a change): Pack's state byte and bit 16.
    void Observe(unsigned state)
    {
        if (turn == INT_MIN) return;
        lastState = static_cast<int>(state & 0xFF);
        lastPillageOff = (state & kPackPillageOff) != 0;
        pillageChanged = pillageChanged || lastPillageOff != pillageOff;
    }

    // The hot path: one compare, and one increment. `open` is evaluated only on a roll (a function, so the common
    // case never reads the state).
    template <typename OpenFn> void Count(int now, int f, int k, OpenFn open)
    {
        if (now != turn) Roll(now, open());
        if (f >= 0 && f < kFactions && k >= 0 && k < kKinds) ++c[f][k];
    }

    bool Pop(Turn* out)
    {
        if (n == 0) return false;
        *out = q[head];
        head = (head + 1) % kQueue;
        --n;
        return true;
    }
};

inline bool AnyCount(const int (&row)[kKinds])
{
    for (int k = 0; k < kKinds; ++k) if (row[k]) return true;
    return false;
}

// One turn's lines: the status line, then one line per faction with any count (labelled by the turn's own human mask).
template <typename Emit> void Format(const Turn& t, Emit emit)
{
    char s[900], chg[300] = "";
    int rows = 0;
    for (int f = 0; f < kFactions; ++f) rows += AnyCount(t.c[f]) ? 1 : 0;
    if (t.lastState != t.state)
        _snprintf_s(chg, sizeof chg, _TRUNCATE, " (CHANGED during the turn; last seen: %s)", StateText(t.lastState));
    // audit 2026-11-27: with the AI filter not in force, a nonzero column must not read as a leak
    const char* own = t.state != kInForce
        ? " (path_tiles in a human row, hidden_human, cannot_take_shot, passed_hidden_human, passed_unfit, duel, hasty "
          "and airdrop_diverted follow their own settings and can still count)"
        : "";
    // ... and pillage, the counter-battery watch, counts only while bit 6 is in force (under Thinker it is off without
    // the duel group, and in a network game until the host's mask turns it on: Thinker's own rule may then pick an
    // unseen stack by design, which is not counted as a leak). The note follows what the poll saw during the turn:
    // where the watch opened and ended, and whether it changed in between (a turn can go off -> on -> off). With three
    // or more flips only those endpoints and the one changed bit count: the note does not say how many times.
    const char* pil = t.state != kInForce ? ""
        : !t.pillageChanged ? (t.pillageOff ? " (pillage is not counted this turn: the AI firers' bombard rule, bit 6, is not in force)" : "")
        : t.pillageOff && !t.lastPillageOff ? " (pillage was not counted until the AI firers' bombard rule, bit 6, came into force during the turn)"
        : !t.pillageOff && t.lastPillageOff ? " (pillage stopped counting when the AI firers' bombard rule, bit 6, left force during the turn)"
        : t.pillageOff ? " (pillage was counted only for part of this turn: the AI firers' bombard rule, bit 6, came into force and left it again)"
                       : " (pillage was not counted for part of this turn: the AI firers' bombard rule, bit 6, left force and came back)";
    _snprintf_s(s, sizeof s, _TRUNCATE, "[uimod] aivis stats: turn %d: %s%s%s%s; %d faction%s with counts%s\n", t.turn,
                StateText(t.state), chg, own, pil, rows, rows == 1 ? "" : "s", rows ? " below" : "");
    emit(s);
    for (int f = 0; f < kFactions; ++f) {
        const int* c = t.c[f];
        if (!AnyCount(t.c[f])) continue;
        _snprintf_s(s, sizeof s, _TRUNCATE,
                    "[uimod] aivis stats: turn %d faction %d (%s): planner engine=%d non_ally_in_tile=%d stack_search=%d "
                    "allow_combat=%d at_war_loops=%d pillage=%d airdrop_pact=%d; bump=%d path_tiles=%d zoc_removed=%d "
                    "airdrop_diverted=%d; "
                    "bombard skips: hidden_ai=%d hidden_human=%d cannot_take_shot=%d; "
                    "Thinker scan passed: passed_hidden_ai=%d passed_hidden_human=%d passed_unfit=%d; "
                    "duel fought=%d blocked=%d declined=%d; hasty assault=%d await=%d\n",
                    t.turn, f, f == 0 ? "natives" : ((t.humans >> f) & 1) ? "human" : "AI", c[kEnginePlanner], c[kNonAlly],
                    c[kStackSearch], c[kAllowCombat], c[kAtWar], c[kPillage], c[kAirdropPact], c[kBump], c[kPath],
                    c[kZoc], c[kAirdropDivert], c[kBombAiHidden], c[kBombHumanHidden], c[kBombIneligible],
                    c[kBombPassAiHidden], c[kBombPassHumanHidden], c[kBombPassUnfit], c[kDuelFought], c[kDuelBlocked], c[kDuelDeclined], c[kHastyAssault], c[kHastyAwait]);
        emit(s);
    }
}

} // namespace aivisstats
