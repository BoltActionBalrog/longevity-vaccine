// netsync.cpp -- the network game's sync diagnostics (owner 2026-11-27, IN-GAME-CHECKS-5.6.md section 10): uimod.log
// lines that let two machines' logs be diffed (work\scripts\compare_net_logs.py). What is hashed, and why the
// engine's own checksum cannot answer the question, is in netsync_core.h.
//
// Observation only: nothing here changes a decision, a random number, a save or a network message, and every line
// is written in a network game only (MultiplayerActive), from the game thread.
//
// Developer diagnostics: only with [UIMod] DebugLog=1 (owner 2026-11-28). With it off nothing here is installed (no
// hook, no install line), and the entries other code calls (the bombard decision, the reveal) return at a flag check.
// The host's "settings mask sent" line (NetSyncLog, aivis.cpp) is not one of them: it is written either way.
//
// Where the fingerprints come from (every one runs on EVERY machine of the game, at the same point of the turn):
//   fp start        do_checksums(1)'s entry: net_control_turn opening the session (a start, a join, a load)   FULL
//   fp upkeep F     after faction F's upkeep (net_upkeep's loop over every living faction)
//   fp ai F         after AI faction F's turn (net_upkeep's enemy_turn loop: every machine runs every AI)
//   fp checksum     after do_checksums(4): the end of the upkeep, where the engine checksums the game (and the     FULL
//                   "engine checksum" line, the 21 values this machine then sends the others)
//   fp end          do_checksums(0)'s entry: net_end_of_turn, after every human move of the turn has been received FULL
//                   (and, first, this machine's checksum against each other human's: "engine checksum vs", and the
//                   turn's event totals)
// The per-faction points follow no barrier (a machine can process network messages inside an upkeep), so they place a
// difference; the FULL points, after a barrier, decide it (compare_net_logs.py). Under the pinned Thinker the turn
// loop is Thinker's own (control_game -> net_control_turn -> net_upkeep ports; the engine's net_upkeep body never runs),
// so the per-faction points are entry detours on Thinker's faction_upkeep and mod_enemy_turn (thinkeraivis.cpp);
// without Thinker they are net_upkeep's two call sites. do_checksums and NetDaemon_synch are the engine's under both
// (Thinker calls them through its engine pointers).
//
// Events, each also counted in its turn's totals (written at fp end, past any line cap):
//   resynch sent     a NetDaemon_synch called from net_upkeep's resynch switch (the host repairing a machine whose
//                    checksum differed; the engine's 0x529827..0x529B43, or Thinker's port, by the caller's address).
//                    Every other synch (synch_veh, synch_base, ... -- 66 call sites) is routine and not written.
//   bombard order    Thinker's action_destroy entry: the firer and the tile it aims at (Thinker only)
//   bombard          each stack the bombard scan considers, and why it is picked or passed by (aivis.cpp BombardScan;
//                    never under Thinker, whose own counter-battery scan decides and is not hooked)
//   combat reveal    Thinker's reveal of a hidden-kind attacker to its defender (veh_combat.cpp:1711): the bit before,
//                    the bit written, and the bit when the battle returns (Thinker only)
// Once per session, at the first checksum difference, every unit as it stood at that turn's checksum.
//
// Lines are buffered and written a block at a time (each uimod.log write opens the file): at each fingerprint, when
// the buffer fills, at the message-hook poll (a quarter-full buffer, or 2 s since the last write) and at a desktop
// teardown. A block's lines all carry its write time: an event line's stamp can be up to 2 s late, and the lines a
// crash interrupts are lost -- the turn, point and sequence number in each line are what place it.
#include <windows.h>

#include <climits>
#include <cstdint>
#include <cstdio>
#include <cstring>

#include "netsync.h"
#include "netsync_core.h"
#include "aivis.h"
#include "aivisstats_core.h"
#include "modernctl.h"
#include "thinkercompat.h"
#include "thinkerversion.h"
#include "version.h"

void UimodLog(const char* msg);   // init.cpp
bool UimodDebugLogOn();            // init.cpp: [UIMod] DebugLog, read once per process

namespace {

constexpr uintptr_t kVA_DoChecksums       = 0x0051E760;   // do_checksums(int when): 0 end of turn, 1 session, 4 upkeep
constexpr uintptr_t kVA_NetDaemonSynch    = 0x00532E00;   // NetDaemon_synch (thiscall, 7 stack args)
constexpr uintptr_t kVA_FactionUpkeep     = 0x00527290;
constexpr uintptr_t kVA_EnemyTurn         = 0x00579510;
constexpr uintptr_t kSiteFactionUpkeep    = 0x0052918F;   // net_upkeep: call faction_upkeep (push ecx = faction)
constexpr uintptr_t kSiteEnemyTurn        = 0x005295C0;   // net_upkeep: call enemy_turn (push esi = faction)
constexpr uintptr_t kVA_ResynchLo         = 0x0052982C;   // net_upkeep's resynch switch: the returns of its 12 synch
constexpr uintptr_t kVA_ResynchHi         = 0x00529B48;   // calls, 0x529827 .. 0x529B43 (call rel32: +5)
constexpr uintptr_t kVA_MasterChecksum    = 0x0093A008;   // GameChecksum (21 dwords): this machine's, at do_checksums(4)
constexpr uintptr_t kVA_RemoteChecksum    = 0x0093A510;   // GameChecksum[8]: what faction f's machine sent
constexpr uintptr_t kVA_MultiplayerActive = 0x0093F660;
constexpr uintptr_t kVA_NetIsServer       = 0x0093E8C0;
constexpr uintptr_t kVA_CurrentTurn       = 0x009A64D4;
constexpr uintptr_t kVA_CurrentPlayer     = 0x00939284;   // MapWin->cOwner
constexpr uintptr_t kVA_FactionStatus     = 0x009A64E8;   // [0] human mask, [1] alive mask
constexpr uintptr_t kVA_VehCount          = 0x009A64C8;
constexpr uintptr_t kVA_BaseCount         = 0x009A64CC;
constexpr uintptr_t kVA_Bases             = 0x0097D040;   // BASE[512] (stride 0x134)
constexpr uintptr_t kVA_MapTiles          = 0x0094A30C;   // MAP* (stride 0x2C)
constexpr uintptr_t kVA_MapAreaTiles      = 0x00949884;
constexpr int kMaxUnits = 8192;                           // Thinker's MaxVehModNum (the engine's 2048 below it)
constexpr int kMaxBases = 512;
constexpr int kDumpMax = 2048;

// The displaced entry heads (test_entry_detours.py checks both on the clean exe).
const BYTE kDoChecksumsHead[9] = { 0x55, 0x8B, 0xEC, 0x81, 0xEC, 0xA0, 0x05, 0x00, 0x00 };   // push ebp ; mov ebp,esp ;
                                                                                             // sub esp,0x5A0
const BYTE kSynchHead[6] = { 0x55, 0x8B, 0xEC, 0x83, 0xEC, 0x7C };                           // ... sub esp,0x7C

BYTE* At(uintptr_t va) { return reinterpret_cast<BYTE*>(GetModuleHandleW(nullptr)) + (va - 0x400000); }
template <typename T> T Rd(uintptr_t va) { T v; memcpy(&v, At(va), sizeof v); return v; }

// Every block goes out through this pointer: an indirect call keeps the standard cdecl convention (LTCG may give a
// direct call to UimodLog a private one), so the executed tests (test_netsync_exec.py, test_artillery_101_exec.py)
// aim it at a recorder. volatile: never folded into a direct call.
void (*volatile g_log)(const char*) = &UimodLog;

// [UIMod] DebugLog=1: set once, at install (NetSyncOn); false until then, so nothing is written before it.
bool g_on = false;

bool Net() { return g_on && Rd<int>(kVA_MultiplayerActive) != 0; }
int  Turn() { return Rd<int>(kVA_CurrentTurn); }
bool IsHuman(int f) { return f >= 0 && f < 8 && ((Rd<BYTE>(kVA_FactionStatus) >> f) & 1) != 0; }
bool IsAlive(int f) { return f >= 0 && f < 8 && ((Rd<BYTE>(kVA_FactionStatus + 1) >> f) & 1) != 0; }
const char* Kind(int f) { return f == 0 ? "natives" : IsHuman(f) ? "human" : "AI"; }

const BYTE* Vehs(int* n)
{
    const BYTE* v = ModernCtlVehs();
    int c = Rd<int>(kVA_VehCount);
    if (!v || c < 0) c = 0;
    if (c > kMaxUnits) c = kMaxUnits;
    *n = c;
    return v;
}

const BYTE* Tiles(int* n)
{
    const BYTE* t = Rd<const BYTE*>(kVA_MapTiles);
    int c = Rd<int>(kVA_MapAreaTiles);
    if (!t || c < 0 || c > (1 << 20)) c = 0;
    *n = c;
    return t;
}

const BYTE* Bases(int* n)
{
    int c = Rd<int>(kVA_BaseCount);
    if (c < 0) c = 0;
    if (c > kMaxBases) c = kMaxBases;
    *n = c;
    return At(kVA_Bases);
}

// ---- the buffered writer -------------------------------------------------------------------------------------------
char g_buf[64 * 1024];
size_t g_len = 0;
ULONGLONG g_flushed = 0;            // GetTickCount64 at the last write (the poll writes at most every 2 s)

void Flush()
{
    if (!g_len) return;
    g_log(g_buf);
    g_len = 0;
    g_buf[0] = 0;
    g_flushed = GetTickCount64();
}

void Emit(const char* s)
{
    const size_t n = strlen(s);
    if (g_len + n + 1 > sizeof g_buf) Flush();
    if (n + 1 > sizeof g_buf) { g_log(s); return; }
    memcpy(g_buf + g_len, s, n + 1);
    g_len += n;
}

// ---- the per-turn events -------------------------------------------------------------------------------------------
constexpr int kLinesPerTurn = 256;     // per kind; past it only counted (the totals line has every event)
struct Turnly {
    int turn = INT_MIN;
    netsync::Tally orders, scans, reveals, resynchs;
};
Turnly g_ev;

void WriteTotals()
{
    if (g_ev.turn == INT_MIN) return;
    const netsync::Tally& o = g_ev.orders; const netsync::Tally& b = g_ev.scans; const netsync::Tally& r = g_ev.reveals;
    const netsync::Tally& y = g_ev.resynchs;
    char s[400];
    _snprintf_s(s, sizeof s, _TRUNCATE,
                "[uimod] netsync: turn %d totals: bombard orders %d (%d shown) digest %08X; bombard decisions %d (%d "
                "shown) digest %08X; combat reveals %d (%d shown) digest %08X; resynchs %d (%d shown) digest %08X\n",
                g_ev.turn, o.n, o.shown, o.digest, b.n, b.shown, b.digest, r.n, r.shown, r.digest, y.n, y.shown, y.digest);
    Emit(s);
}

// The events of a new turn start from zero (a turn that never reaches its end point -- a load, a session's last turn
// -- writes no totals). An event after its turn's end (none is expected under 5.6) goes on numbering in that turn's
// record, so no number is written twice, and is not in the totals already written.
Turnly& Events()
{
    if (Turn() != g_ev.turn) { g_ev = Turnly(); g_ev.turn = Turn(); }   // a closed record of the same turn goes on
    return g_ev;
}

// One event line: "[uimod] netsync: turn T <kind> #k: <body>\n", counted in `t`; written while under the cap.
// `digest` (default: the body) is what the totals hash: a reveal for a human defender hashes its text with that
// player's own bits blanked (compare_net_logs.py compares them apart, so the totals must not hold them either).
void Event(netsync::Tally& t, const char* kind, const char* body, const char* digest = nullptr)
{
    const bool show = t.shown < kLinesPerTurn;
    t.Add(digest ? digest : body, show);
    if (!show) return;
    char s[600];
    _snprintf_s(s, sizeof s, _TRUNCATE, "[uimod] netsync: turn %d %s #%d: %s\n", Turn(), kind, t.n, body);
    Emit(s);
}

// ---- the synch calls: the host's resynch -----------------------------------------------------------------------
uintptr_t g_tResynchLo = 0, g_tResynchHi = 0;    // under the pinned Thinker: its port's resynch returns (thinkeraivis)

bool IsResynch(uintptr_t ret)
{
    const uintptr_t r = ret;
    if (r >= reinterpret_cast<uintptr_t>(At(kVA_ResynchLo)) && r <= reinterpret_cast<uintptr_t>(At(kVA_ResynchHi)))
        return true;
    return g_tResynchLo && r >= g_tResynchLo && r <= g_tResynchHi;
}

void __cdecl OnSynch(int type, int id, uintptr_t ret)
{
    if (!Net()) return;
    if (!IsResynch(ret)) return;                         // synch_veh / synch_base / ...: routine, not written
    const int ty = static_cast<int16_t>(type & 0xFFFF);  // the int16 parameter, pushed as a dword
    char body[160];
    _snprintf_s(body, sizeof body, _TRUNCATE, "%s (type %d, id %d) -- the host repairs a machine whose checksum differed",
                netsync::SynchName(ty), ty, id);
    Event(Events().resynchs, "resynch sent", body);
}

void* g_synchTramp = nullptr;

// NetDaemon_synch's entry (thiscall: ecx = the daemon, [esp] = the caller's return, [esp+4] = the section type,
// [esp+8] = its id). After `push ecx` they sit at +4 / +8 / +12; each push below moves them down by 4.
__declspec(naked) void HookSynch()
{
    __asm {
        push ecx
        push dword ptr [esp + 4]      // the return address
        push dword ptr [esp + 16]     // id
        push dword ptr [esp + 16]     // type
        call OnSynch
        add  esp, 12
        pop  ecx
        jmp  dword ptr [g_synchTramp]
    }
}

// ---- the fingerprints ------------------------------------------------------------------------------------------
void Point(const char* what, int f, bool full)
{
    if (!Net()) return;
    int n = 0, nt = 0, nb = 0;
    const BYTE* v = Vehs(&n);
    const BYTE* t = full ? Tiles(&nt) : nullptr;
    const BYTE* b = full ? Bases(&nb) : nullptr;
    netsync::Print p;
    netsync::Take(v, n, full, t, nt, b, nb, &p);
    char point[32];
    if (f >= 0) _snprintf_s(point, sizeof point, _TRUNCATE, "%s %d", what, f);
    else        _snprintf_s(point, sizeof point, _TRUNCATE, "%s", what);
    char s[800];
    netsync::FormatPrint(s, sizeof s, Turn(), point, p);
    Emit(s);
    Flush();
}

// ---- the engine checksum, its compare, and the one-shot dump ----------------------------------------------------
uint32_t g_master[netsync::kChecksumWords] = {};
int g_masterTurn = INT_MIN;
bool g_haveMaster = false;          // a checksum of this session to compare (none before the first upkeep of a load)
bool g_dumped = false;              // this session's one-shot unit dump
netsync::Unit g_snap[kMaxUnits];
int g_snapN = 0;

void Header()
{
    const int f = Rd<int>(kVA_CurrentPlayer);
    char s[400];
    _snprintf_s(s, sizeof s, _TRUNCATE,
                "[uimod] netsync: network game at turn %d: this machine is %s, playing faction %d; human factions=%02X "
                "alive=%02X; uimod %d.%d.%d; Thinker: %s\n",
                Turn(), Rd<int>(kVA_NetIsServer) ? "the host" : "a client", f, Rd<BYTE>(kVA_FactionStatus),
                Rd<BYTE>(kVA_FactionStatus + 1), UIMOD_VERSION_MAJOR, UIMOD_VERSION_MINOR, UIMOD_VERSION_PATCH,
                !ThinkerPresent() ? "none" : ThinkerOnPin() ? "the supported build" : "loaded, NOT the supported build");
    Emit(s);
}

// Each turn's end: who plays what (the header again: a long session can rotate the log past its first one).
void GoesOn()
{
    char s[300];
    _snprintf_s(s, sizeof s, _TRUNCATE,
                "[uimod] netsync: turn %d: this machine is %s, playing faction %d; human factions=%02X alive=%02X; "
                "uimod %d.%d.%d; Thinker: %s (the network game goes on)\n", Turn(),
                Rd<int>(kVA_NetIsServer) ? "the host" : "a client", Rd<int>(kVA_CurrentPlayer), Rd<BYTE>(kVA_FactionStatus),
                Rd<BYTE>(kVA_FactionStatus + 1), UIMOD_VERSION_MAJOR, UIMOD_VERSION_MINOR, UIMOD_VERSION_PATCH,
                !ThinkerPresent() ? "none" : ThinkerOnPin() ? "the supported build" : "loaded, NOT the supported build");
    Emit(s);
}

// Every hidden-kind unit's seen bits, by id (owner): what the option-B question turns on, spelled out.
void HiddenUnits()
{
    int n = 0;
    const BYTE* v = Vehs(&n);
    char s[1700];
    const int head = _snprintf_s(s, sizeof s, _TRUNCATE, "[uimod] netsync: turn %d hidden units at the checksum:", Turn());
    if (head < 0) return;
    int len = head, inLine = 0, any = 0;
    for (int i = 0; v && i < n; ++i) {
        if (!AiVisHiddenKindVeh(i)) continue;
        const BYTE* a = v + i * netsync::kVehSize;
        const int k = _snprintf_s(s + len, sizeof s - len, _TRUNCATE, " %d(%d)=%02X", i, a[netsync::kVFaction],
                                  a[netsync::kVVis]);
        if (k < 0) break;
        len += k;
        ++any;
        if (++inLine == 120) {                 // 120 to a line; the next line goes on with the same head
            s[len] = '\n'; s[len + 1] = 0;
            Emit(s);
            len = head;
            inLine = 0;
        }
    }
    if (!any) len += _snprintf_s(s + len, sizeof s - len, _TRUNCATE, " none");
    if (!any || inLine) { s[len] = '\n'; s[len + 1] = 0; Emit(s); }
}

void AfterChecksum()
{
    memcpy(g_master, At(kVA_MasterChecksum), sizeof g_master);
    g_masterTurn = Turn();
    g_haveMaster = true;
    char s[400];
    netsync::FormatChecksum(s, sizeof s, g_masterTurn, g_master);
    Emit(s);
    HiddenUnits();
    Point("checksum", -1, true);
    int n = 0;
    const BYTE* v = Vehs(&n);
    g_snapN = v ? n : 0;
    for (int i = 0; i < g_snapN; ++i) netsync::Snap(v + i * netsync::kVehSize, &g_snap[i]);
}

void Dump(int f)
{
    char s[300];
    _snprintf_s(s, sizeof s, _TRUNCATE,
                "[uimod] netsync: turn %d unit dump (one-shot: the first checksum difference this session, against "
                "faction %d's): %d units as they stood at this turn's engine checksum\n", g_masterTurn, f, g_snapN);
    Emit(s);
    const int shown = g_snapN < kDumpMax ? g_snapN : kDumpMax;     // ~0.5 MB at most (the log rotates at 4 MB)
    for (int i = 0; i < shown; ++i) {
        netsync::FormatUnit(s, sizeof s, g_masterTurn, i, g_snap[i]);
        Emit(s);
    }
    if (shown < g_snapN) {
        _snprintf_s(s, sizeof s, _TRUNCATE, "[uimod] netsync: turn %d unit dump: %d more units not shown\n", g_masterTurn,
                    g_snapN - shown);
        Emit(s);
    }
}

void CompareChecksums()
{
    if (!g_haveMaster) return;
    const int me = Rd<int>(kVA_CurrentPlayer);
    for (int f = 1; f < 8; ++f) {
        if (f == me || !IsAlive(f) || !IsHuman(f)) continue;   // the engine compares the same set (0x52974B..0x529769)
        uint32_t theirs[netsync::kChecksumWords];
        memcpy(theirs, At(kVA_RemoteChecksum) + f * sizeof theirs, sizeof theirs);
        char s[1400];
        const bool differs = netsync::FormatCompare(s, sizeof s, g_masterTurn, f, g_master, theirs);
        Emit(s);
        if (differs && !g_dumped) {
            g_dumped = true;
            Dump(f);
        }
    }
}

// ---- the reveal, finished when the battle returns --------------------------------------------------------------
struct Reveal { int atk, def, before, written, unit, faction, x, y, home, twins, depth; };
Reveal g_rev[8];
int g_nrev = 0;
int g_battleDepth = 0;              // nesting of Thinker's mod_battle_fight_2 (0: the wrapper is not installed)

// The units that look like the attacker: same unit, owner, home base and tile (none of these changes in a battle).
// The bit after the battle is read only when the attacker was the one such unit before it -- then one such unit after
// it is the attacker (at its index or, when units below it were deleted, lower), none means it did not survive. With
// two or more identical units on its tile the battle cannot tell them apart: "not measured".
int Twins(const Reveal& r, int* last)
{
    int n = 0, c = 0;
    const BYTE* v = Vehs(&n);
    for (int i = 0; v && i < n; ++i) {
        const BYTE* a = v + i * netsync::kVehSize;
        if (static_cast<int16_t>(netsync::U16(a + netsync::kVUnit)) == r.unit && a[netsync::kVFaction] == r.faction &&
            static_cast<int16_t>(netsync::U16(a + netsync::kVHome)) == r.home &&
            static_cast<int16_t>(netsync::U16(a + netsync::kVX)) == r.x && static_cast<int16_t>(netsync::U16(a + netsync::kVY)) == r.y) {
            ++c;
            if (last) *last = i;
        }
    }
    return c;
}

void WriteReveal(const Reveal& r, bool measured)
{
    char after[96];
    if (!measured) {
        _snprintf_s(after, sizeof after, _TRUNCATE, "not measured");
    } else {
        int i = -1;
        const int c = r.twins == 1 ? Twins(r, &i) : -1;
        int n = 0;
        const BYTE* v = Vehs(&n);
        if (c < 0) _snprintf_s(after, sizeof after, _TRUNCATE, "not measured (%d identical units on its tile)", r.twins);
        else if (c == 0) _snprintf_s(after, sizeof after, _TRUNCATE, "the attacker did not survive");
        else _snprintf_s(after, sizeof after, _TRUNCATE, "%d%s", (v[i * netsync::kVehSize + netsync::kVVis] >> r.def) & 1,
                         i == r.atk ? "" : " (its index changed)");
    }
    char body[400];
    _snprintf_s(body, sizeof body, _TRUNCATE,
                "attacker %d (faction %d, %s, unit %d) at %d,%d, a hidden kind; defender faction %d (%s); the attacker's "
                "seen-by-defender bit before=%d written=%d after the battle=%s",
                r.atk, r.faction, Kind(r.faction), r.unit, r.x, r.y, r.def, Kind(r.def), (r.before >> r.def) & 1,
                (r.written >> r.def) & 1, after);
    if (!IsHuman(r.def)) {
        Event(Events().reveals, "combat reveal", body);
        return;
    }
    char digest[400];
    _snprintf_s(digest, sizeof digest, _TRUNCATE,
                "attacker %d (faction %d, %s, unit %d) at %d,%d, a hidden kind; defender faction %d (%s); the attacker's "
                "seen-by-defender bit before=? written=%d after the battle=?",
                r.atk, r.faction, Kind(r.faction), r.unit, r.x, r.y, r.def, Kind(r.def), (r.written >> r.def) & 1);
    Event(Events().reveals, "combat reveal", body, digest);
}

using FBattle = int(__cdecl*)(int, int, int, int, int, int, int);
FBattle g_battleNext = nullptr;

int __cdecl WrapBattleFight2(int a0, int a1, int a2, int a3, int a4, int a5, int a6)
{
    if (!g_on) return g_battleNext(a0, a1, a2, a3, a4, a5, a6);
    const int depth = ++g_battleDepth;
    const int r = g_battleNext(a0, a1, a2, a3, a4, a5, a6);
    int keep = 0;
    for (int k = 0; k < g_nrev; ++k) {
        if (g_rev[k].depth == depth) WriteReveal(g_rev[k], true);
        else g_rev[keep++] = g_rev[k];
    }
    g_nrev = keep;
    --g_battleDepth;
    return r;
}

// ---- the per-faction points --------------------------------------------------------------------------------------
using FInt = int(__cdecl*)(int);
FInt g_dcTramp = nullptr;
FInt g_upkeepNext = nullptr;      // the engine's faction_upkeep (no Thinker) or Thinker's trampoline
FInt g_enemyTurnNext = nullptr;   // the engine's enemy_turn (no Thinker) or Thinker's trampoline (mod_enemy_turn)

int __cdecl WrapFactionUpkeep(int f)
{
    const int r = g_upkeepNext(f);
    Point("upkeep", f, false);
    return r;
}

int __cdecl WrapEnemyTurn(int f)
{
    const int r = g_enemyTurnNext(f);
    Point("ai", f, false);
    return r;
}

// do_checksums' entry. The engine's early return (not 4, no Multi Debug) is the trampoline's business.
void __cdecl WrapDoChecksums(int when)
{
    if (Net()) {
        if (when == 1) {                       // a new session: nothing of the last one carries over
            g_haveMaster = false;
            g_dumped = false;
            g_ev = Turnly();
            g_nrev = 0;
            g_battleDepth = 0;
            Header();
            Point("start", -1, true);
        } else if (when == 0) {
            CompareChecksums();
            Events();                          // a turn with no event still writes its (zero) totals
            WriteTotals();                     // the record stays: a later event of the same turn goes on numbering
            GoesOn();
            Point("end", -1, true);
        }
    }
    g_dcTramp(when);
    if (when == 4 && Net()) AfterChecksum();
}

using FDestroy = void(__cdecl*)(int, int, int, int);
FDestroy g_destroyNext = nullptr;

void __cdecl WrapActionDestroy(int veh, int item, int tx, int ty)
{
    if (Net()) {
        int n = 0;
        const BYTE* v = Vehs(&n);
        if (v && veh >= 0 && veh < n) {
            const BYTE* a = v + veh * netsync::kVehSize;
            const int f = a[netsync::kVFaction];
            char body[200];
            _snprintf_s(body, sizeof body, _TRUNCATE, "firer %d (faction %d, %s) at %d,%d aims at %d,%d (item %d)", veh, f,
                        Kind(f), static_cast<int16_t>(netsync::U16(a + netsync::kVX)),
                        static_cast<int16_t>(netsync::U16(a + netsync::kVY)), tx, ty, item);
            Event(Events().orders, "bombard order", body);
        }
    }
    g_destroyNext(veh, item, tx, ty);
}

// ---- install helpers -------------------------------------------------------------------------------------------
bool WriteCode(BYTE* p, const void* bytes, size_t n)
{
    DWORD old;
    if (!VirtualProtect(p, n, PAGE_EXECUTE_READWRITE, &old)) return false;
    memcpy(p, bytes, n);
    VirtualProtect(p, n, old, &old);
    FlushInstructionCache(GetCurrentProcess(), p, n);
    return true;
}

// The trampoline is stored in *slot BEFORE the jump goes live (a hook never runs with no continuation).
bool DetourHead(uintptr_t va, const BYTE* head, size_t n, void* hook, void** slot)
{
    BYTE* fn = At(va);
    if (n < 5 || n > 16 || memcmp(fn, head, n) != 0) return false;
    BYTE* tramp = static_cast<BYTE*>(VirtualAlloc(nullptr, 32, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE));
    if (!tramp) return false;
    memcpy(tramp, fn, n);
    tramp[n] = 0xE9;
    const int32_t back = static_cast<int32_t>((fn + n) - (tramp + n + 5));
    memcpy(tramp + n + 1, &back, 4);
    FlushInstructionCache(GetCurrentProcess(), tramp, n + 5);
    *slot = tramp;
    BYTE patch[16];
    memset(patch, 0x90, sizeof patch);
    patch[0] = 0xE9;
    const int32_t fwd = static_cast<int32_t>(static_cast<BYTE*>(hook) - (fn + 5));
    memcpy(patch + 1, &fwd, 4);
    return WriteCode(fn, patch, n);
}

bool CallsTo(uintptr_t site, uintptr_t target)
{
    const BYTE* p = At(site);
    if (p[0] != 0xE8) return false;
    int32_t rel; memcpy(&rel, p + 1, 4);
    return reinterpret_cast<uintptr_t>(p) + 5 + rel == reinterpret_cast<uintptr_t>(At(target));
}

bool Retarget(uintptr_t site, void* fn)
{
    const int32_t rel = static_cast<int32_t>(reinterpret_cast<uintptr_t>(fn) - (reinterpret_cast<uintptr_t>(At(site)) + 5));
    return WriteCode(At(site) + 1, &rel, 4);
}

} // namespace

// ---- exports ---------------------------------------------------------------------------------------------------------
bool NetSyncOn()
{
    g_on = UimodDebugLogOn();
    return g_on;
}

void NetSyncLog(const char* line) { Emit(line); Flush(); }
__declspec(noinline) void NetSyncFlush()   // noinline: test_netsync_exec.py calls it
{
    // the message-hook poll runs at every pumped message: write only a fuller buffer, or every 2 s at most
    if (g_len && (g_len > sizeof g_buf / 4 || GetTickCount64() - g_flushed >= 2000)) Flush();
}
void NetSyncFlushNow() { Flush(); }

void NetSyncBombard(int actor, int stack, int skip, int game)
{
    if (!Net()) return;
    int n = 0;
    const BYTE* v = Vehs(&n);
    if (!v || actor < 0 || actor >= n || stack < 0 || stack >= n) return;
    const BYTE* a = v + actor * netsync::kVehSize;
    const BYTE* s = v + stack * netsync::kVehSize;
    const int f = a[netsync::kVFaction];
    char body[400];
    _snprintf_s(body, sizeof body, _TRUNCATE, "firer %d (faction %d, %s) at %d,%d; stack %d (faction %d) at %d,%d: %s",
                actor, f, Kind(f), static_cast<int16_t>(netsync::U16(a + netsync::kVX)),
                static_cast<int16_t>(netsync::U16(a + netsync::kVY)), stack, s[netsync::kVFaction],
                static_cast<int16_t>(netsync::U16(s + netsync::kVX)), static_cast<int16_t>(netsync::U16(s + netsync::kVY)),
                netsync::BombardOutcome(skip, game, aivisstats::kBombAiHidden, aivisstats::kBombHumanHidden,
                                        aivisstats::kBombIneligible));
    Event(Events().scans, "bombard", body);
}

void NetSyncBombardThinker(int actor, int stack, int skip)
{
    if (!Net()) return;
    int n = 0;
    const BYTE* v = Vehs(&n);
    if (!v || actor < 0 || actor >= n || stack < 0 || stack >= n) return;
    const BYTE* a = v + actor * netsync::kVehSize;
    const BYTE* s = v + stack * netsync::kVehSize;
    const int f = a[netsync::kVFaction];
    char body[400];
    _snprintf_s(body, sizeof body, _TRUNCATE, "firer %d (faction %d, %s) at %d,%d; stack %d (faction %d) at %d,%d: %s",
                actor, f, Kind(f), static_cast<int16_t>(netsync::U16(a + netsync::kVX)),
                static_cast<int16_t>(netsync::U16(a + netsync::kVY)), stack, s[netsync::kVFaction],
                static_cast<int16_t>(netsync::U16(s + netsync::kVX)), static_cast<int16_t>(netsync::U16(s + netsync::kVY)),
                netsync::BombardPassOutcome(skip, aivisstats::kBombPassAiHidden, aivisstats::kBombPassHumanHidden,
                                            aivisstats::kBombPassUnfit));
    Event(Events().scans, "bombard", body);
}

void NetSyncCombatReveal(int atk, int defFaction, int before, int written)
{
    if (!Net()) return;
    int n = 0;
    const BYTE* v = Vehs(&n);
    if (!v || atk < 0 || atk >= n || defFaction < 0 || defFaction >= 8) return;
    if (!AiVisHiddenKindVeh(atk)) return;                  // the hidden kinds only (cloaked, deep pressure, invisible)
    const BYTE* a = v + atk * netsync::kVehSize;
    Reveal r = { atk, defFaction, before & 0xFF, written & 0xFF, static_cast<int16_t>(netsync::U16(a + netsync::kVUnit)),
                 a[netsync::kVFaction], static_cast<int16_t>(netsync::U16(a + netsync::kVX)),
                 static_cast<int16_t>(netsync::U16(a + netsync::kVY)),
                 static_cast<int16_t>(netsync::U16(a + netsync::kVHome)), 0, g_battleDepth };
    r.twins = Twins(r, nullptr);
    if (g_battleDepth == 0 || g_nrev == static_cast<int>(sizeof g_rev / sizeof g_rev[0])) {
        WriteReveal(r, false);                             // no battle wrapper to finish it: written at once
        return;
    }
    g_rev[g_nrev++] = r;
}

void* NetSyncUpkeepWrapper() { return reinterpret_cast<void*>(&WrapFactionUpkeep); }
void* NetSyncEnemyTurnWrapper() { return reinterpret_cast<void*>(&WrapEnemyTurn); }
void* NetSyncBattleWrapper() { return reinterpret_cast<void*>(&WrapBattleFight2); }
void* NetSyncDestroyWrapper() { return reinterpret_cast<void*>(&WrapActionDestroy); }
void** NetSyncUpkeepNext() { return reinterpret_cast<void**>(&g_upkeepNext); }
void** NetSyncEnemyTurnNext() { return reinterpret_cast<void**>(&g_enemyTurnNext); }
void** NetSyncBattleNext() { return reinterpret_cast<void**>(&g_battleNext); }
void** NetSyncDestroyNext() { return reinterpret_cast<void**>(&g_destroyNext); }
void  NetSyncSetThinkerResynch(uintptr_t lo, uintptr_t hi) { g_tResynchLo = lo; g_tResynchHi = hi; }

void InstallNetSync()
{
    if (!NetSyncOn()) return;          // DebugLog off: no hook and no line (see the head of this file)
    const bool dc = DetourHead(kVA_DoChecksums, kDoChecksumsHead, sizeof kDoChecksumsHead,
                               reinterpret_cast<void*>(&WrapDoChecksums), reinterpret_cast<void**>(&g_dcTramp));
    const bool sy = DetourHead(kVA_NetDaemonSynch, kSynchHead, sizeof kSynchHead, reinterpret_cast<void*>(&HookSynch),
                               &g_synchTramp);
    // Without Thinker the engine's net_upkeep runs: its two per-faction calls (each written only with its continuation
    // set). Under Thinker that body is dead (its own port runs) and thinkeraivis.cpp detours Thinker's functions.
    bool up = false, et = false;
    if (!ThinkerLoaded()) {
        if (CallsTo(kSiteFactionUpkeep, kVA_FactionUpkeep)) {
            g_upkeepNext = reinterpret_cast<FInt>(At(kVA_FactionUpkeep));
            up = Retarget(kSiteFactionUpkeep, reinterpret_cast<void*>(&WrapFactionUpkeep));
        }
        if (CallsTo(kSiteEnemyTurn, kVA_EnemyTurn)) {
            g_enemyTurnNext = reinterpret_cast<FInt>(At(kVA_EnemyTurn));
            et = Retarget(kSiteEnemyTurn, reinterpret_cast<void*>(&WrapEnemyTurn));
        }
    }
    char s[600];
    _snprintf_s(s, sizeof s, _TRUNCATE,
                "[uimod] netsync: network-game sync lines: checksum points %s, resynch lines %s%s\n",
                dc ? "installed" : "NOT installed (do_checksums' entry is not the expected bytes)",
                sy ? "installed" : "NOT installed (NetDaemon_synch's entry is not the expected bytes)",
                ThinkerLoaded() ? " (the per-faction points, bombard orders and reveals: see the thinker line)"
                : up && et ? ", per-faction points installed (bombard orders and reveals are written under Thinker only)"
                : up ? ", per-faction points: upkeep installed, ai NOT installed (enemy_turn's call is not the expected bytes)"
                : et ? ", per-faction points: ai installed, upkeep NOT installed (faction_upkeep's call is not the expected bytes)"
                : ", per-faction points NOT installed (net_upkeep's calls are not the expected bytes)");
    UimodLog(s);
}
