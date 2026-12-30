// uimod AI perception filter.
//
// VANILLA BUG: the engine keeps a correct per-faction visibility byte on every unit (VEH+0x27; spot_all
// 0x5B6260 classes a mover hidden on ABL_CLOAKED / ABL_DEEP_PRESSURE_HULL / VFLAG_INVISIBLE for AI
// factions too), but the AI's per-unit planner enemy_move (0x56B5B0) never consults it: it finds foreign
// units through veh_at / veh_who / anything_at / stack_check, which report the true tile contents. So a
// cloaked unit is invisible to a human and fully known to every AI.
//
// THE FIX, two halves (prototype: work\scripts\hook_aivis_proto.js):
//   1. FILTER. The 128 E8 call sites to those four primitives INSIDE enemy_move are re-pointed at
//      wrappers. While an AI faction plans, a non-base tile whose WHOLE foreign stack is hidden by
//      ability/flag AND unseen by that faction reads as empty. One seen unit exposes the tile's stack.
//      Census (2026-09-18): enemy_move has no inline unit-presence reads and its 14 inline unit loops
//      scan the planner's OWN faction, so the call sites are the complete surface. zoc_* calls are not
//      re-pointed here on purpose: move legality must agree with what order_veh will actually allow. Zone of
//      control has its own rule instead (2026-10-30, "zone of control: the hidden-unit exemption" below): the
//      three zoc_* primitives are entry-detoured, so planner, order_veh and every other caller get the same answer.
//   2. BUMP. order_veh (0x5947C0) reveals-and-cancels a step into an unseen hidden stack for the LOCAL
//      HUMAN only; an AI mover falls through to a blind attack. Our entry hook gives AI movers the same
//      discovery: spot_stack, clear the order, no attack. action() ignores order_veh's result, so
//      enemy_turn's loop re-enters enemy_move, which now sees the stack and re-plans against it.
//   3. PATHS. Path_find (0x59A530, two copies of the test) and Path_move's greedy fallback (0x59BC10) read
//      the map's unit-present bit + owner nibble INLINE and treat any non-pact occupied tile as
//      impassable -- so an AI's routes bent around stacks it had never seen and it never bumped into them
//      (user test 2026-09-18). Three 6-byte site detours make such a tile read as unoccupied for a
//      filtered AI faction; the route then runs into the stack and half 2 does the discovery.
//      The same inline test leaked hidden units to a HUMAN's go-to routing (the route bent around units
//      the player could not see). That half is closed ALWAYS, independent of the checkbox; order_veh's
//      own human reveal path (the SPOTTED popup) then does the discovery, as vanilla intended.
//      The route-finder's zone-of-control test (Path::zoc_path) counts every unit for an AI pather, so its routes also
//      bent around the zone of control of stacks the zone-of-control rule exempts: detoured onto that rule (below).
//      Without Thinker only: Thinker 5.6.2 replaces Path_find / Path_move at every engine caller (and so orphans
//      Path::zoc_path), so these engine sites are not installed under any Thinker. Its own route-finder carries the same
//      rules through the Thinker half (thinkeraivis.cpp, the pinned build only); off the pin neither half is in.
//   4. ZONE OF CONTROL. A human's move next to an unseen cloaked unit of any owner was refused, and the refusal
//      revealed it: closed ALWAYS (owner 2026-12-06), in the zoc_* primitives and order_veh's reveal (see "zone of
//      control: the hidden-unit exemptions" below).
//   Halves 1-2 never touch humans; the native faction (0) is never filtered anywhere.
//
// NETWORK GAMES. AI turns are REPLICATED: net_upkeep runs enemy_turn on every peer and the host repairs
// divergence by checksum resync. So all peers must agree: the HOST's settings ride in its NEXT-UPKEEP
// broadcast -- net_upkeep_phase's message_data(0x4303, 0, phase, turn, 0, 0), whose last two params no
// receiver reads -- as p3 = settings BITMASK (bit 0 = this filter; the rest reserved for future
// net-critical settings), p4 = kNetMagic. A vanilla host sends 0/0 => every bit off == vanilla.
//
// COMPAT. No cave VAs, no patcher artifacts: byte-checked rel32 rewrites + two entry detours, each group
// all-or-nothing, self-disabling with a log line (unpatched exe, Scient's, Thinker, a GOG update).

#include "aivis.h"
#include "netsync.h"
#include "uimodlog.h"

#include <windows.h>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#include "aivisstats_core.h"   // the per-turn counters (observation only)
#include "netsync_core.h"      // IgnoredHostArtyBits(): the client's line for a host bit it cannot run
#include "prefs.h"   // PrefsGameStartHookArmed(): whether a desktop_init reaches AiVisOnGameStart
#include "modernctl.h"   // ModernCtlVehs(): the live unit array
#include "thinkercompat.h"   // ThinkerLoaded() / ThinkerRange(): the core group installs differently under Thinker
#include "thinkerversion.h"  // ThinkerOnPin(): the summary line says which half carries what

void UimodLog(const char* msg);   // init.cpp

int g_aivisInDuel = 0;            // set while a repaired bombard duel runs (the naked nerve gate below reads it)

namespace {

constexpr uintptr_t kImageBase = 0x00400000;

// ---- engine addresses (work\symbols\terranx.h, "AI unit visibility + net upkeep") ----------------
constexpr uintptr_t kVA_EnemyMove      = 0x0056B5B0;
constexpr uintptr_t kVA_EnemyMoveEnd   = 0x00579208;
constexpr uintptr_t kVA_VehAt          = 0x005BFE90;
constexpr uintptr_t kVA_VehWho         = 0x00500250;
constexpr uintptr_t kVA_AnythingAt     = 0x005798E0;
constexpr uintptr_t kVA_StackCheck     = 0x005B9580;
constexpr uintptr_t kVA_OrderVeh       = 0x005947C0;
constexpr uintptr_t kVA_SpotStack      = 0x005B58E0;
constexpr uintptr_t kVA_MessageData    = 0x00592EE0;
constexpr uintptr_t kVA_ProcessMessage = 0x00534400;
// The carrier rides message_data's ENTRY: the engine's net_upkeep_phase (its call at 0x52902A) and Thinker's own
// (5.6 gameturn.cpp net_upkeep_phase, through its message_data pointer; the engine's is then orphaned) both reach it.
const BYTE kMsgDataPrologue[6] = { 0x55, 0x8B, 0xEC, 0x83, 0xEC, 0x20 };   // push ebp ; mov ebp,esp ; sub esp,0x20
constexpr uintptr_t kVA_PathFindOcc1   = 0x0059AE58;   // Path_find: test byte [eax+8],2 ; jne +5   (eax = tile)
constexpr uintptr_t kVA_PathFindOcc2   = 0x0059B6EF;   // Path_find: the same test, second search loop
constexpr uintptr_t kVA_PathMoveOcc    = 0x0059BFA6;   // Path_move: mov al,[eax+edx*4+8] ; test al,3 (ecx = tile)
constexpr uintptr_t kVA_Vehs           = 0x00952828;
constexpr uintptr_t kVA_VehCount       = 0x009A64C8;
constexpr uintptr_t kVA_Units          = 0x009AB868;
constexpr uintptr_t kVA_MapTiles       = 0x0094A30C;
constexpr uintptr_t kVA_MapHalfX       = 0x0068FAF0;
constexpr uintptr_t kVA_MapAreaX       = 0x00949870;
constexpr uintptr_t kVA_MapAreaY       = 0x00949874;
constexpr uintptr_t kVA_MapToggleFlat  = 0x0094988C;
constexpr uintptr_t kVA_DirDX          = 0x0066EF50;
constexpr uintptr_t kVA_DirDY          = 0x0066EF74;
constexpr uintptr_t kVA_FactionStatus  = 0x009A64E8;   // low byte = human-player mask
constexpr uintptr_t kVA_MultiplayerActive = 0x0093F660;
// zone of control: the three engine primitives (zoc_move 0x5C8D40 = zoc_sea off base tiles, so it needs no detour);
// the relocated prologue bytes are position-independent: zoc_any `push ebp ; mov ebp,esp ; push ecx ; mov ecx,[MapToggleFlat]`
// (10, the mov carries an absolute address), zoc_veh / zoc_sea `push ebp ; mov ebp,esp ; sub esp,8` (6)
constexpr uintptr_t kVA_ZocAny = 0x005C89F0, kVA_ZocVeh = 0x005C8AC0, kVA_ZocSea = 0x005C8BA0;
const BYTE kZocAnyPrologue[10] = { 0x55, 0x8B, 0xEC, 0x51, 0x8B, 0x0D, 0x8C, 0x98, 0x94, 0x00 };
const BYTE kZocVehPrologue[6] = { 0x55, 0x8B, 0xEC, 0x83, 0xEC, 0x08 };
const BYTE kZocSeaPrologue[6] = { 0x55, 0x8B, 0xEC, 0x83, 0xEC, 0x08 };
// the route-finder's own zone-of-control test (Path_find calls it at 0x59A937 / 0x59AF1A / 0x59B45F / 0x59B7B1):
// `push ebp ; mov ebp,esp ; sub esp,8`, RET 0xC, ecx never read (so a __stdcall hook stands in for its thiscall)
constexpr uintptr_t kVA_ZocPath = 0x0059A370;
const BYTE kZocPathPrologue[6] = { 0x55, 0x8B, 0xEC, 0x83, 0xEC, 0x08 };
// order_veh's reveal after a zone-of-control refusal: `push edx(faction) ; push edi(y) ; push esi(x) ; call spot_loc`
// for each unseen non-pact stack next to the target (single player only: a network game leaves before the loop)
constexpr uintptr_t kVA_SpotLoc = 0x005B5AD0;
constexpr uintptr_t kVA_ZocRevealSite = 0x00596AC9;
constexpr uintptr_t kVA_RollRevealSite = 0x0059793F;   // order_veh: spot_loc after a failed partial-move roll
constexpr uintptr_t kVA_QuickZoc = 0x00593830;          // quick_zoc: the ZOCMSG tutorial pointer's square
constexpr uintptr_t kVA_SynchBit = 0x00591E50;          // synch_bit(x, y, f): the square into f's own map copy
constexpr uintptr_t kVA_GameDrawState = 0x0090D91C;     // bit 0: the map needs a redraw (spot_loc sets it)
constexpr uint32_t  kLmNewlySeen = 0x400000;            // MAP +0xC landmarks: spot_loc's "first seen now" mark
constexpr uintptr_t kVA_DrawTile = 0x0046AF40;          // draw_tile(x, y, radius)
constexpr uintptr_t kVA_ZocMove = 0x005C8D40;           // zoc_move(x, y, f)
constexpr uintptr_t kVA_Weapons = 0x0094AE60;           // Weapon[], stride 0x10; +8 offense_value (0: non-combat)
constexpr int kWeaponSize = 0x10, kWeaponOffense = 8, kUnitWeapon = 0x25;
constexpr uintptr_t kVA_SecretProjects = 0x009A6514;    // SecretProjects[]: each project's base, or < 0
constexpr int kSpCloudbase = 105 - 70;                   // FAC_CLOUDBASE_ACADEMY - SP_ID_First
constexpr int kFacAerospace = 29, kBaseName = 0x13, kPlanAirSuperiority = 4;
constexpr uintptr_t kVA_NetIsServer    = 0x0093E8C0;
constexpr uintptr_t kVA_CurrentTurn    = 0x009A64D4;   // the game's turn number (the counters' turn)
constexpr uintptr_t kVA_GameHaltedStat = 0x0068F21C;   // 1 = main menu / setup: no game turn is counted
constexpr uintptr_t kVA_CurrentPlayer  = 0x00939284;

constexpr int kVehSize = 0x34, kUnitSize = 0x34, kMapSize = 0x2C;
constexpr int kVehX = 0x00, kVehY = 0x02, kVehFlags = 0x08, kVehUnit = 0x0A, kVehFaction = 0x0E,
              kVehOrder = 0x11, kVehVisibility = 0x27, kVehNext = 0x30, kVehPrev = 0x32;
constexpr int kUnitAbility = 0x20;
constexpr int kUnitChassis = 0x24, kUnitCarry = 0x28;
constexpr int kVehWaypointX0 = 0x14;                   // int16: for ORDER_SENTRY_BOARD, the transport's veh id
constexpr int kOrderSentryBoard = 1;
constexpr uintptr_t kVA_ChassisTriad = 0x0094A379;     // Chassis[i].triad, stride 0x90
constexpr int kChassisSize = 0x90, kTriadLand = 0;
constexpr uint32_t kAblHidden = 0x04 | 0x40;           // ABL_CLOAKED | ABL_DEEP_PRESSURE_HULL
constexpr uint16_t kVflagInvisible = 0x400;

constexpr uint16_t kMsgNextUpkeep = 0x4303;
constexpr uint32_t kNetMagic      = 0x4C4D0001;        // 'LM' + carrier version 1
constexpr uint32_t kNetBitAiVis   = 1u << 0;           // the checkbox: AI perception filter
constexpr uint32_t kNetBitHumanLeaks = 1u << 1;         // always-on: human routes ignore unseen hidden stacks
constexpr uint32_t kNetBitPodRadius = 1u << 3;         // parent-gated: a Survey Pod base's whole radius counts as sensor tiles
constexpr uint32_t kNetBitCargoOne = 1u << 2;          // checkbox: a hidden transport + its cargo spot as ONE unit
constexpr uint32_t kNetBitAirdrop  = 1u << 4;          // checkbox: air drops divert around unseen defenders
// 1.0.1 (cloak-filter-1.0.1-spec.md): every one of these is advertised only when its group is INSTALLED, and the
// host itself uses the mask it last BROADCAST (NewRuleActive), so host and clients switch at the same NEXT-UPKEEP.
constexpr uint32_t kNetBitReveal   = 1u << 5;          // parent-gated: a real combat reveals a hidden attacker's stack
constexpr uint32_t kNetBitBombAi   = 1u << 6;          // parent-gated: the AI's bombard scan skips undetected stacks
constexpr uint32_t kNetBitBombHuman = 1u << 7;         // always on: a human's bombard scan skips undetected stacks
constexpr uint32_t kNetBitDuel     = 1u << 8;          // always on: the bombard's counter-battery duel is repaired
constexpr uint32_t kNetBitHumanZoc = 1u << 9;          // always on: unseen hidden units exert no zone of control on a
                                                       // human mover (a new bit: bit 1 never meant this, see ZocRules)
constexpr uint32_t kNetBitZocPath  = 1u << 10;         // parent-gated: an AI's routes ignore a human's unseen hidden units
                                                       // (Path::zoc_path; a 1.0.x host sends bit 0 without this hook)
constexpr uint32_t kNetBitAirdropL1 = 1u << 11;        // nested under bit 4: a human's drop onto an unseen stack shows the
                                                       // empty target's refusal, or is spent where no neighbour takes it
                                                       // (L1; a 1.0.x host sends bit 4 without it: the 1.0.x diversion)
                                                       // bits 12..31: future net-critical settings

// ---- call sites inside enemy_move (py _callers.py <fn> --range 0x56B5B0 0x579208, pristine) ------
const uint32_t kSitesVehAt[] = {
    0x56ccbe, 0x56d1c5, 0x56dd52, 0x56e137, 0x56e47a, 0x56e84d, 0x56eabc, 0x56ec8d, 0x56f074, 0x56f5a6,
    0x56fc6d, 0x57024b, 0x571a69, 0x571cfc, 0x57203f, 0x572116, 0x57229b, 0x57253d, 0x57270e, 0x5728ce,
    0x573ac7, 0x573bfd, 0x573d95, 0x57517a, 0x575237, 0x575346, 0x576379, 0x57754a, 0x579157 };
const uint32_t kSitesVehWho[] = {
    0x56e746, 0x574788, 0x575665, 0x5759ed, 0x575a01, 0x575ead, 0x57632a };
const uint32_t kSitesAnythingAt[] = {
    0x56db28, 0x56eb9f, 0x56ee50, 0x56f471, 0x56f7d4, 0x56fbb5, 0x5700a0, 0x5724c9, 0x572bab, 0x572e68,
    0x574507, 0x5773f1, 0x578c5c };
const uint32_t kSitesStackCheck[] = {
    0x56bd35, 0x56ccf2, 0x56d1ce, 0x56dd9f, 0x56e170, 0x56e483, 0x56e570, 0x56e66c, 0x56e856, 0x56ead3,
    0x56eaef, 0x56f186, 0x56f31e, 0x56f602, 0x56f618, 0x56f706, 0x56f868, 0x56fcbf, 0x571159, 0x571236,
    0x57142e, 0x571459, 0x5715ca, 0x5715e2, 0x571640, 0x57166a, 0x571697, 0x57175a, 0x571772, 0x57178e,
    0x5717dd, 0x571aba, 0x571d05, 0x5723d7, 0x5723e8, 0x572554, 0x572564, 0x572751, 0x5728df, 0x5734ea,
    0x57377b, 0x573af5, 0x573c15, 0x573dc4, 0x574d88, 0x574dc5, 0x575183, 0x5751e9, 0x575240, 0x57534f,
    0x576391, 0x576783, 0x57679b, 0x576dda, 0x57779f, 0x5778a9, 0x577b3f, 0x577bae, 0x577be0, 0x577d24,
    0x577d6d, 0x577df1, 0x577e08, 0x577ecb, 0x577edf, 0x577f30, 0x577f44, 0x577f66, 0x577f7d, 0x578056,
    0x57815d, 0x578241, 0x578355, 0x5783e3, 0x578440, 0x57849e, 0x5784c3, 0x578653, 0x5791ce };
const uint32_t kSitesEnemyMove[] = { 0x512842, 0x579362 };   // Console_veh_turn, enemy_veh

// ---- helpers ------------------------------------------------------------------------------------

BYTE* At(uintptr_t va)
{
    return reinterpret_cast<BYTE*>(GetModuleHandleA(nullptr)) + (va - kImageBase);
}
template <typename T> T Rd(uintptr_t va) { return *reinterpret_cast<T*>(At(va)); }

void IniPath(char* out, size_t n)
{
    GetModuleFileNameA(nullptr, out, static_cast<DWORD>(n));
    char* slash = strrchr(out, '\\');
    if (slash) slash[1] = '\0';
    lstrcatA(out, "Alpha Centauri.ini");
}

using FTile2   = int(__cdecl*)(int x, int y);
using FStackCk = int(__cdecl*)(int veh, int type, int a3, int a4, int a5);
using FVeh1    = int(__cdecl*)(int veh);
using FOrder   = int(__cdecl*)(int veh, int dir, int a3);
using FSpot    = void(__cdecl*)(int veh, int faction);
using FMsgData = int(__cdecl*)(int msg, int dest, int p1, int p2, int p3, int p4);   // eax passed through

// ---- state --------------------------------------------------------------------------------------

int  g_local = kAiVisDefault;     // the ini / checkbox value
int  g_cargoOne = kCargoOneDefault; // "Cloaked Transport Hides Its Cargo" ini / checkbox value
bool g_cargoOk = false;           // spot_all's stack-count site installed
int  g_airdropOn = kAirdropDivertDefault;   // "Air Drops Divert Around Unseen Defenders" ini / checkbox value
bool g_airdropOk = false;         // the action_airdrop detour (the engine's entry, or Thinker's function) is installed
bool g_coreOk = false;            // filter + bump installed
bool g_thinkerHalf = false;       // thinkeraivis.cpp ported the filter into Thinker's own planner (pinned build only)
bool g_netOk = false;             // send + receive carrier installed
bool g_netValid = false;          // a host bitmask arrived this network session
uint32_t g_netMask = 0;
uint32_t g_hostSent = 0;          // 1.0.1: the mask this machine last broadcast as host (NewRuleActive)
bool     g_hostSentValid = false;
// Out of a network game (and at every game start / load, AiVisOnGameStart): forget the last session's masks.
void NetMasksReset() { g_netValid = false; g_netMask = 0; g_hostSentValid = false; g_hostSent = 0; }
int  g_viewer = -1;               // AI faction whose enemy_move is running; -1 = no filtering
FOrder g_orderVehTramp = nullptr;
void*  g_procMsgTramp = nullptr;

// The setting in force right now. Single-player / hotseat / PBEM: the local value. Network game: the
// host uses its local value and broadcasts it; a client uses what the host sent (nothing received, or
// no carrier installed => off, i.e. exactly what a vanilla host's peers run).
// Under Thinker the engine half alone filters only what the ENGINE's planner still does; Thinker's own planner would
// keep seeing everything. Half a filter is worse than none (the two planners would disagree about the same tile), so
// with thinker.dll loaded the filter is in force only when its Thinker half is installed -- which happens on the
// pinned build only. On any other Thinker it is OFF, and a host on such a build broadcasts it as off (LocalNetMask).
bool ThinkerAllows()
{
    return !ThinkerLoaded() || g_thinkerHalf;
}

bool Enabled()
{
    // First, whatever else is decided: outside a network game the last host's mask is forgotten. (This reset used to
    // sit behind the checks below; with the filter forced off it would never have run, and the other settings would
    // have kept following a host from an earlier session.)
    const bool single = Rd<int>(kVA_MultiplayerActive) == 0;
    if (single) NetMasksReset();
    if (!g_coreOk || !ThinkerAllows()) return false;
    if (single) return g_local != 0;
    if (!g_netOk) return false;
    if (Rd<int>(kVA_NetIsServer) != 0) return g_local != 0;
    return g_netValid && (g_netMask & kNetBitAiVis) != 0;
}

// The HUMAN half of the pathfinder leak (a player's go-to routes bent around cloaked enemy units they could
// not see) is closed unconditionally -- it is not part of the checkbox (user decision 2026-09-18). Only a
// network game can switch it off: peers execute each other's go-to steps, so they must path identically,
// and a vanilla or pre-fix host (bit absent) means everyone paths the vanilla way.
bool HumanLeakFixActive()
{
    if (Rd<int>(kVA_MultiplayerActive) == 0) return true;
    if (!g_netOk) return false;
    if (Rd<int>(kVA_NetIsServer) != 0) return true;
    return g_netValid && (g_netMask & kNetBitHumanLeaks) != 0;
}

// "Cloaked Transport Hides Its Cargo": changes the ENGINE's spotting for every observer (AI and human), so in
// a network game it follows the host like the other game-logic settings.
bool CargoOneActive()
{
    if (!g_cargoOk || !ThinkerAllows()) return false;        // nested under the AI filter: off when that cannot be in force
    if (Rd<int>(kVA_MultiplayerActive) == 0) return g_cargoOne != 0;
    if (!g_netOk) return false;
    if (Rd<int>(kVA_NetIsServer) != 0) return g_cargoOne != 0;
    return g_netValid && (g_netMask & kNetBitCargoOne) != 0;
}

// The Geosynchronous Survey Pod rule (below, WrapSpotAllMoverSensor) rides the parent setting; it changes the
// ENGINE's spotting for every observer, so in a network game it follows the host.
bool g_podOk = false;
bool PodRadiusActive()
{
    if (!g_podOk || !ThinkerAllows()) return false;          // rides the parent: off when that cannot be in force
    if (Rd<int>(kVA_MultiplayerActive) == 0) return g_local != 0;
    if (!g_netOk) return false;
    if (Rd<int>(kVA_NetIsServer) != 0) return g_local != 0;
    return g_netValid && (g_netMask & kNetBitPodRadius) != 0;
}

// The airdrop diversion changes how a drop resolves for every faction, and action_airdrop runs on every peer, so a
// network game follows the HOST's checkbox (the carrier below); single player follows the local one. The host itself
// follows the mask it LAST BROADCAST, as for bit 11 (owner 2026-12-11, round 5): a host ticking or unticking the box
// mid-turn changes nothing on any machine until the next upkeep carries it to every peer at once.
bool NewRuleActive(uint32_t bit, bool localOn, bool installed);
bool AirdropActive() { return NewRuleActive(kNetBitAirdrop, g_airdropOn != 0, g_airdropOk); }
// L1 (owner 2026-12-11, A1): the fallback changes how a human's drop resolves on every peer, so it rides its own bit 11,
// nested under bit 4 and advertised with it only by a build that has it. A 1.0.x host sends bit 4 alone: every machine
// then runs the 1.0.x diversion (divert, else the engine).
bool AirdropFallbackActive() { return AirdropActive() && NewRuleActive(kNetBitAirdropL1, g_airdropOn != 0, g_airdropOk); }

// 1.0.1 groups: true once the half that runs (the engine's, or Thinker's under Thinker) is fully written.
bool g_revealOk = false;          // fix 1: combat reveal
bool g_bombardOk = false;         // fix 2: bombard scan skips undetected stacks
bool g_duelOk = false;            // fix 3: the repaired counter-battery duel
bool g_askOk = false;             // fix 4: #HASTY before a human's hasty Long Range Fire duel (no net bit)

// Bit 6's precondition (the AI half of the bombard scan reads seen bits, so every machine must hold the same ones).
// Without Thinker: the bombard group AND the combat reveal (fix 1), whose reveal writes the defender's seen bit on every
// machine. Under Thinker (fixes 2 and 3 back on the pinned 5.6.2, owner 2026-12-23; fix 1 is Thinker's own there): the
// Thinker half AND the duel group -- Thinker's own attacker reveal (veh_combat.cpp `visibility |= 1 << defender`) runs
// wherever the battle runs past its `VehAttackFlags & 2` test, and fix 3 sets the flags to 2 around the
// counter-battery battle, so the reveal runs on every machine (5.6 gated it the same way, owner 2026-11-24, option B;
// the duel term is new: 5.6.1 leaves the flags stale per machine). The A1 gate:
bool BombAiInstalled() { return g_bombardOk && (g_revealOk || (g_thinkerHalf && g_duelOk)); }
// A1 RULED ON (owner 2026-12-23, "Approve all"): network games under Thinker run bit 6 too, on the same gate. The basis:
// the in-game harness confirmed that Thinker's attacker reveal writes the same seen bits on both machines when the
// flags agree, which the duel's VehAttackFlags = 2 ensures (work\briefs\thinker-562\ARTY-HARNESS-CLAIMS.md). Without
// the duel group the flags are stale per machine, so bit 6 stays off under Thinker (test_artillery_101.py pins both).
bool BombAiNetInstalled() { return g_bombardOk && (g_revealOk || (g_thinkerHalf && g_duelOk)); }

// The human-mover zone-of-control rule (bit 9) is in force only where a human's move is decided by detoured primitives:
// the engine's three (g_zocOk) and, under Thinker, Thinker's own three as well (its order_veh calls those).
bool g_zocOk = false;             // the engine's zoc_any / zoc_veh / zoc_sea detoured (zone-of-control group below)
bool g_thinkerZocOk = false;      // thinkeraivis.cpp: Thinker's zoc_any / zoc_veh / zoc_sea detoured (pinned build only)
bool HumanZocInstalled() { return g_zocOk && (!ThinkerLoaded() || g_thinkerZocOk); }
bool g_zocPathOk = false;         // the route-finder's Path::zoc_path detoured (bit 10; nested under the checkbox)
bool g_thinkerZocPathOk = false;  // thinkeraivis.cpp: Thinker's own Path_zoc_path detoured instead (pinned build only)
// Bit 10 only together with bit 9 (owner 2026-12-11, A2): the route-finder counts a hidden carrier's cargo as hidden
// (kZocStackRule) and a human's moves do so only under bit 9, so a build whose zone-of-control group failed would plan
// AI routes its moves then refuse. Single player follows the same pairing. Under Thinker the route-finder that runs is
// Thinker's own, so only its detour counts (the engine's is never installed there).
bool ZocPathInstalled() { return (ThinkerLoaded() ? g_thinkerZocPathOk : g_zocPathOk) && HumanZocInstalled(); }
// Bit 1 (the human route fix) is advertised under Thinker only by a machine whose own route-finder applies it: the Thinker
// half's three occupancy stubs (owner 2026-12-20). A client reads an absent bit 1 as vanilla routes, as from a pre-fix host.
bool g_thinkerPathOk = false;     // thinkeraivis.cpp: the occupancy stubs in Thinker's own route-finder (pinned build only)
bool HumanLeaksAdvertised() { return !ThinkerLoaded() || g_thinkerPathOk; }

uint32_t LocalNetMask()
{
    const bool family = ThinkerAllows();                    // the AI filter and the settings nested under it
    return (g_local && family ? kNetBitAiVis : 0) | (HumanLeaksAdvertised() ? kNetBitHumanLeaks : 0) | (g_cargoOne && g_cargoOk && family ? kNetBitCargoOne : 0) |
           (g_local && g_podOk && family ? kNetBitPodRadius : 0) | (g_airdropOn && g_airdropOk ? kNetBitAirdrop : 0) |
           (g_airdropOn && g_airdropOk ? kNetBitAirdropL1 : 0) | (g_revealOk ? kNetBitReveal : 0) | (g_local && BombAiNetInstalled() ? kNetBitBombAi : 0) |
           (g_bombardOk ? kNetBitBombHuman : 0) | (g_duelOk ? kNetBitDuel : 0) |
           (HumanZocInstalled() ? kNetBitHumanZoc : 0) | (g_local && ZocPathInstalled() && family ? kNetBitZocPath : 0);
}

// The 1.0.1 rules (bits 5..8). Single player: the local value. Network game: the host uses the mask it LAST
// BROADCAST (latched in WrapUpkeepSend; off before its first broadcast), a client the mask it received -- so the
// host and its clients change together at a NEXT-UPKEEP, never mid-turn on one machine only. A 1.0.0 host sends no
// such bit, so a 1.0.1 client then runs these rules the vanilla way, as its host does.
// The mask in force on this machine in a network game: a host's last broadcast; otherwise -- a client, or a machine
// that became host mid-session and has not broadcast yet (review 2026-11-15) -- the mask it last received, which is
// what every other peer still runs until the next upkeep.
bool NetBitInForce(uint32_t bit)
{
    if (Rd<int>(kVA_NetIsServer) != 0 && g_hostSentValid) return (g_hostSent & bit) != 0;
    return g_netValid && (g_netMask & bit) != 0;
}

bool NewRuleActive(uint32_t bit, bool localOn, bool installed)
{
    if (!installed) return false;
    if (Rd<int>(kVA_MultiplayerActive) == 0) {
        NetMasksReset();                      // a later network session must not inherit an old mask
        return localOn;
    }
    if (!g_netOk) return false;
    return NetBitInForce(bit);
}

// Bit 6 (the AI firers' bombard scan rule) in force now: BombardSkip's test for an AI firer, and the counter-battery
// watch's (AiVisDuelWatchT counts only while it holds, plan item A4). Single player and network games: the A1 gate
// (ruled on, owner 2026-12-23), a network game through the host's bit.
bool BombAiActive()
{
    return NewRuleActive(kNetBitBombAi, g_local != 0,
                         Rd<int>(kVA_MultiplayerActive) == 0 ? BombAiInstalled() : BombAiNetInstalled());
}

// The same answer without NewRuleActive's single-player mask reset, for the turn's status (a log line changes nothing).
// Keep the two in step.
bool BombAiStateNow()
{
    if (Rd<int>(kVA_MultiplayerActive) == 0) return BombAiInstalled() && g_local != 0;
    return BombAiNetInstalled() && g_netOk && NetBitInForce(kNetBitBombAi);
}

// ---- the per-turn counters (aivisstats_core.h): observation only ---------------------------------------------------
// Enabled()'s answer, and why when it is false -- without Enabled()'s single-player mask reset: reading the state for a
// log line changes nothing. Keep the two in step.
int InForceState()
{
    if (!g_coreOk) return aivisstats::kNotInstalled;
    if (!ThinkerAllows()) return aivisstats::kThinkerOff;
    if (Rd<int>(kVA_MultiplayerActive) == 0) return g_local != 0 ? aivisstats::kInForce : aivisstats::kSettingOff;
    if (!g_netOk) return aivisstats::kNoCarrier;
    if (Rd<int>(kVA_NetIsServer) != 0) return g_local != 0 ? aivisstats::kInForce : aivisstats::kSettingOff;
    return g_netValid && (g_netMask & kNetBitAiVis) != 0 ? aivisstats::kInForce : aivisstats::kNetHostOff;
}

aivisstats::Stats g_stats;
const int* g_curTurn = nullptr;        // CurrentTurn, resolved at install (null: not installed, nothing counted)

// What a turn opens with: the state and the human-faction mask (FactionStatus' low byte) now.
// Under Thinker with bit 6 not in force the counter-battery watch does not count: the status line says so.
unsigned OpenNow() { return aivisstats::Pack(InForceState(), Rd<BYTE>(kVA_FactionStatus), g_thinkerHalf && !BombAiStateNow()); }
// The poll's view during a turn: the state and the watch's bit (a host's mask may turn bit 6 on after the turn opened).
unsigned StateNow() { return aivisstats::Pack(InForceState(), 0, g_thinkerHalf && !BombAiStateNow()); }

// One changed answer: a compare and an increment (aivisstats::Stats::Count).
inline void Stat(int f, int kind)
{
    if (g_curTurn) g_stats.Count(*g_curTurn, f, kind, OpenNow);
}


// ---- the visibility predicate ---------------------------------------------------------------------

// The live unit array: stock 0x952828, or where Thinker's modify_unit_limit moved it (resolved like
// modernctl's veh_selectable operand read). Reading the stock address under Thinker sees a dead copy -- no
// unit is ever hidden-kind there, so the alert mark never drew (user 2026-10-28).
BYTE* g_vehs = nullptr;
inline BYTE* Veh(int id) { return g_vehs + id * kVehSize; }
inline int   VehFaction(int id) { return Veh(id)[kVehFaction]; }
inline bool  IsHuman(int f) { return ((Rd<BYTE>(kVA_FactionStatus) >> f) & 1) != 0; }
inline bool  IsFilteredAi(int f) { return f > 0 && f < 8 && !IsHuman(f); }   // natives (0): vanilla

BYTE* MapSq(int x, int y)
{
    if (x < 0 || y < 0 || x >= Rd<int>(kVA_MapAreaX) || y >= Rd<int>(kVA_MapAreaY)) return nullptr;
    return Rd<BYTE*>(kVA_MapTiles) + (y * Rd<int>(kVA_MapHalfX) + (x >> 1)) * kMapSize;
}

// Is this unit hidden by its own ability or flag (Cloaking Device, Deep Pressure Hull, scenario-invisible)?
bool HiddenKind(const BYTE* v)
{
    const int unit = *reinterpret_cast<const int16_t*>(v + kVehUnit);
    const uint32_t abil = unit >= 0
        ? *reinterpret_cast<const uint32_t*>(At(kVA_Units) + unit * kUnitSize + kUnitAbility) : 0;
    return (abil & kAblHidden) != 0 ||
           (*reinterpret_cast<const uint16_t*>(v + kVehFlags) & kVflagInvisible) != 0;
}

// Is unit `i` (standing at x,y) LOADED in a hidden-kind transport on that tile?
//   Loaded = order ORDER_SENTRY_BOARD (1) with waypoint_x[0] (+0x14) naming a transport on the same tile.
//   Fallback for cargo that carries no board order (scenario-editor placement): a LAND-triad unit on an
//   ocean tile can only be aboard something -- accepted when the stack holds a hidden-kind carrier.
bool RidesHiddenTransport(int i, int n, int x, int y, bool ocean, bool hiddenCarrier)
{
    const BYTE* v = Veh(i);
    if (static_cast<int8_t>(v[kVehOrder]) == kOrderSentryBoard) {
        const int t = *reinterpret_cast<const int16_t*>(v + kVehWaypointX0);
        if (t >= 0 && t < n && t != i &&
            *reinterpret_cast<int16_t*>(Veh(t) + kVehX) == x &&
            *reinterpret_cast<int16_t*>(Veh(t) + kVehY) == y && HiddenKind(Veh(t)))
            return true;
    }
    if (ocean && hiddenCarrier) {
        const int unit = *reinterpret_cast<const int16_t*>(v + kVehUnit);
        if (unit >= 0) {
            const int chassis = At(kVA_Units)[unit * kUnitSize + kUnitChassis];
            if (At(kVA_ChassisTriad)[chassis * kChassisSize] == kTriadLand) return true;
        }
    }
    return false;
}

// Does the stack topped by `top` hold a hidden-kind unit that can carry?
bool StackHasHiddenCarrier(int top, int n)
{
    int guard = 0;
    for (int i = top; i >= 0 && i < n && guard++ < 4096; i = *reinterpret_cast<int16_t*>(Veh(i) + kVehNext)) {
        const BYTE* v = Veh(i);
        const int unit = *reinterpret_cast<const int16_t*>(v + kVehUnit);
        if (unit >= 0 && HiddenKind(v) && At(kVA_Units)[unit * kUnitSize + kUnitCarry] != 0) return true;
    }
    return false;
}

// True iff the stack holding `id` is hidden from `f`. THE RULE (user, 2026-09-18 -- do not relitigate):
// a stack is hidden only if EVERY unit in it is either hidden-kind itself, or LOADED in a transport that
// is hidden-kind (a submarine's cargo rides hidden; a plain unit standing beside a cloaked one exposes the
// tile). On top of that: all foreign to `f`, not on a base tile, and no unit carrying f's seen bit (the
// engine marks the whole stack when it spots it).
// ("Loaded": see RidesHiddenTransport.)
bool HiddenStack(int id, int f)
{
    const int n = Rd<int>(kVA_VehCount);
    if (id < 0 || id >= n) return false;
    const int x = *reinterpret_cast<int16_t*>(Veh(id) + kVehX), y = *reinterpret_cast<int16_t*>(Veh(id) + kVehY);
    const BYTE* sq = MapSq(x, y);
    if (!sq || (*reinterpret_cast<const uint32_t*>(sq + 8) & 1) != 0) return false;   // base tile
    const bool ocean = (sq[0] & 0xE0) < 0x60;

    int top = id, guard = 0;
    for (int p = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev); p >= 0 && p < n && guard++ < 4096;
         p = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev))
        top = p;

    const bool hiddenCarrier = StackHasHiddenCarrier(top, n);

    guard = 0;
    int count = 0;
    for (int i = top; i >= 0 && i < n && guard++ < 4096; i = *reinterpret_cast<int16_t*>(Veh(i) + kVehNext)) {
        const BYTE* v = Veh(i);
        ++count;
        if (v[kVehFaction] == f) return false;
        if ((v[kVehVisibility] >> f) & 1) return false;
        if (HiddenKind(v)) continue;
        // not hidden-kind: only acceptable as cargo of a hidden-kind transport
        const bool ridesHidden = RidesHiddenTransport(i, n, x, y, ocean, hiddenCarrier);
        if (!ridesHidden) return false;
    }
    return count > 0;
}

bool TileHidden(int x, int y, int f)
{
    const int v = reinterpret_cast<FTile2>(At(kVA_VehAt))(x, y);
    return v >= 0 && HiddenStack(v, f);
}

// ---- diagnostics ([UIMod] AiVisDebug=1) -------------------------------------------------------------
// When a planning AI reads a stack that CONTAINS a hidden-kind foreign unit and the filter lets it through,
// say why (once per tile/viewer/reason): the engine's own spotting rules (spot_all 0x5B6260) legitimately
// reveal a hidden stack to a mover within 2 tiles when the stack holds more than one unit, the observer has
// a sensor ability / stands in its own sensor range, or the two factions have no commlink.
bool g_debug = false;

void DebugWhyVisible(const char* via, int id, int f)
{
    if (!g_debug) return;
    const int n = Rd<int>(kVA_VehCount);
    if (id < 0 || id >= n) return;
    int top = id, guard = 0;
    for (int p = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev); p >= 0 && p < n && guard++ < 4096;
         p = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev))
        top = p;
    int count = 0, hiddenKinds = 0, seen = 0, own = 0;
    guard = 0;
    for (int i = top; i >= 0 && i < n && guard++ < 4096;
         i = *reinterpret_cast<int16_t*>(Veh(i) + kVehNext)) {
        const BYTE* v = Veh(i);
        ++count;
        if (v[kVehFaction] == f) ++own;
        const int unit = *reinterpret_cast<const int16_t*>(v + kVehUnit);
        const uint32_t abil = unit >= 0
            ? *reinterpret_cast<const uint32_t*>(At(kVA_Units) + unit * kUnitSize + kUnitAbility) : 0;
        if ((abil & kAblHidden) != 0 ||
            (*reinterpret_cast<const uint16_t*>(v + kVehFlags) & kVflagInvisible) != 0)
            ++hiddenKinds;
        if ((v[kVehVisibility] >> f) & 1) ++seen;
    }
    if (hiddenKinds == 0 || own != 0) return;                   // nothing hidden-kind here: not our business
    const int x = *reinterpret_cast<int16_t*>(Veh(id) + kVehX), y = *reinterpret_cast<int16_t*>(Veh(id) + kVehY);
    const BYTE* sq = MapSq(x, y);
    const bool base = sq && (*reinterpret_cast<const uint32_t*>(sq + 8) & 1) != 0;
    static uint32_t recent[64]; static int next = 0;
    const uint32_t key = (static_cast<uint32_t>(x) << 20) ^ (static_cast<uint32_t>(y) << 8) ^
                         (static_cast<uint32_t>(f) << 4) ^ (seen ? 1u : 0u) ^ (base ? 2u : 0u) ^
                         (static_cast<uint32_t>(count) << 28);
    for (uint32_t k : recent) if (k == key) return;
    recent[next++ & 63] = key;
    char s[200];
    _snprintf_s(s, sizeof s, _TRUNCATE,
                "[uimod] aivis dbg: %s viewer=%d sees (%d,%d): stack=%d hiddenKind=%d seenBits=%d base=%d -> %s\n",
                via, f, x, y, count, hiddenKinds, seen, base ? 1 : 0,
                base ? "in a base (always known)"
                     : seen ? "already marked seen by the engine (see the SPOTTED line for who/why; marks last until the unit moves)"
                            : "exposed by rule: a unit here is neither hidden-kind nor loaded in a hidden-kind transport");
    UimodLog(s);
}

struct FixRec { int x, y, judged; };
FixRec g_fixRec[16]; int g_fixNext = 0;   // debug: what spot_all judged each tile by
int __cdecl WrapSpotAllStackCount(int veh, int type, int a3, int a4, int a5);

// ---- diagnostics: WHO spotted a hidden unit, and by which engine rule (AiVisDebug=1 only) -----------
// spot_all(veh, flag) 0x5B6260 runs for every mover and is where the engine marks nearby stacks seen. Its six
// call sites are re-pointed here ONLY in debug mode: snapshot the seen bytes of hidden-kind units near the
// mover, run the engine, log every bit that appeared together with the inputs of spot_all's reveal test.
using FSpotAll  = void(__cdecl*)(int veh, int flag);
using FIsSensor = int(__cdecl*)(int x, int y);
constexpr uintptr_t kVA_SpotAll  = 0x005B6260;
constexpr uintptr_t kVA_IsSensor = 0x005BF010;
constexpr uintptr_t kVA_DiploStatus = 0x0096C9F8;      // uint32 [observer*0x833 + other] ; bit 8 = commlink
const uint32_t kSitesSpotAll[] = { 0x4ccfc3, 0x511655, 0x5230ba, 0x57b813, 0x598d3e, 0x5c04ee };

// spot_all's FIRST is_sensor call (0x5B63A1) asks "does the MOVER stand on a sensor?" -- with whose_territory ==
// mover right after it, that is the rule that lets a unit without Deep Radar see adjacent cloaked units.
// is_sensor answers 2 for a Geosynchronous Survey Pod base, but only on the base tile and the 8 tiles at
// dx,dy in {0,2}: nine VIRTUAL sensor sites whose radius-2 effects (defence bonus, ordinary detection) blanket
// the base radius. For this one "standing exactly ON a sensor" question the lattice shows through as nine
// arbitrary tiles (user test 2026-09-19: plane at (25,23) saw a cloaked unit, one tile over it did not).
// Here the pod covers its base's whole work radius. ONLY this call site: is_sensor itself has 14 other
// callers (combat bonus, AI terraforming, pathing) that must keep the engine's answer.
constexpr uintptr_t kVA_SpotAllMoverSensorSite = 0x005B63A1;
constexpr uintptr_t kVA_Bases = 0x0097D040, kVA_BaseCount = 0x009A64CC;
constexpr int kBaseSize = 0x134, kBaseFaction = 0x04, kBaseFacilities = 0x8C, kFacSurveyPod = 41;

int __cdecl WrapSpotAllMoverSensor(int x, int y)
{
    const int r = reinterpret_cast<FIsSensor>(At(kVA_IsSensor))(x, y);
    if (r != 0 || !PodRadiusActive()) return r;
    const BYTE* sq = MapSq(x, y);
    if (!sq) return 0;
    const int owner = static_cast<int8_t>(sq[7]);                       // the engine then demands owner == mover
    if (owner < 1 || owner > 7) return 0;
    const int w = Rd<int>(kVA_MapAreaX), nb = Rd<int>(kVA_BaseCount);
    const bool flat = (Rd<uint32_t>(kVA_MapToggleFlat) & 1) != 0;
    for (int i = 0; i < nb && i < 512; ++i) {
        const BYTE* base = At(kVA_Bases) + i * kBaseSize;
        if (base[kBaseFaction] != owner) continue;
        if (!(base[kBaseFacilities + kFacSurveyPod / 8] & (1 << (kFacSurveyPod % 8)))) continue;
        int dx = x - *reinterpret_cast<const int16_t*>(base); if (dx < 0) dx = -dx;
        if (!flat && dx > w / 2) dx = w - dx;
        int dy = y - *reinterpret_cast<const int16_t*>(base + 2); if (dy < 0) dy = -dy;
        if (dx <= 3 && dy <= 3 && dx + dy <= 4) return 2;               // the 21-tile work radius
    }
    return 0;
}

void __cdecl WrapSpotAllDbg(int veh, int flag)
{
    const int n = Rd<int>(kVA_VehCount);
    if (veh < 0 || veh >= n) { reinterpret_cast<FSpotAll>(At(kVA_SpotAll))(veh, flag); return; }
    const int mx = *reinterpret_cast<int16_t*>(Veh(veh) + kVehX), my = *reinterpret_cast<int16_t*>(Veh(veh) + kVehY);
    const int mf = VehFaction(veh);

    struct Snap { int id; BYTE vis; };
    static Snap snap[256];
    int ns = 0;
    const int w = Rd<int>(kVA_MapAreaX);
    for (int i = 0; i < n && ns < 256; ++i) {
        const BYTE* v = Veh(i);
        if (v[kVehFaction] == mf || !HiddenKind(v)) continue;
        int dx = *reinterpret_cast<const int16_t*>(v + kVehX) - mx; if (dx < 0) dx = -dx;
        if ((Rd<uint32_t>(kVA_MapToggleFlat) & 1) == 0 && dx > w / 2) dx = w - dx;
        int dy = *reinterpret_cast<const int16_t*>(v + kVehY) - my; if (dy < 0) dy = -dy;
        if (dx > 8 || dy > 8) continue;
        snap[ns].id = i; snap[ns].vis = v[kVehVisibility]; ++ns;
    }

    const BYTE moverVis = Veh(veh)[kVehVisibility];
    const bool moverHidden = HiddenKind(Veh(veh));

    reinterpret_cast<FSpotAll>(At(kVA_SpotAll))(veh, flag);

    if (mf <= 0 || mf >= 8 || veh >= Rd<int>(kVA_VehCount)) return;
    // the REVERSE rule: a hidden mover reveals ITSELF to an adjacent stack whose judged unit has Deep Radar
    // (or to a faction it has no commlink with) -- its own stack never counts, sensors never count
    if (moverHidden) {
        const BYTE gainedSelf = static_cast<BYTE>(Veh(veh)[kVehVisibility] & ~moverVis & ~(1u << mf));
        if (gainedSelf) {
            char r[200];
            _snprintf_s(r, sizeof r, _TRUNCATE, "[uimod] aivis dbg: REVEALED ITSELF fac %d hidden veh %d moved to (%d,%d) and is now "
                        "seen by faction mask %02X (an adjacent unit of theirs has Deep Radar, or no commlink)\n",
                        mf, veh, mx, my, gainedSelf);
            UimodLog(r);
        }
    }
    for (int k = 0; k < ns; ++k) {
        const int i = snap[k].id;
        if (i >= Rd<int>(kVA_VehCount)) continue;
        const BYTE* v = Veh(i);
        const BYTE gained = static_cast<BYTE>(v[kVehVisibility] & ~snap[k].vis);
        if (!((gained >> mf) & 1)) continue;
        const int tx = *reinterpret_cast<const int16_t*>(v + kVehX), ty = *reinterpret_cast<const int16_t*>(v + kVehY);
        const int munit = *reinterpret_cast<int16_t*>(Veh(veh) + kVehUnit);
        const uint32_t mabil = munit >= 0
            ? *reinterpret_cast<const uint32_t*>(At(kVA_Units) + munit * kUnitSize + kUnitAbility) : 0;
        const int sensorTile = WrapSpotAllMoverSensor(mx, my);      // what spot_all itself was told
        const BYTE* msq = MapSq(mx, my);
        const int terr = msq ? static_cast<int8_t>(msq[7]) : -1;
        const uint32_t diplo = Rd<uint32_t>(kVA_DiploStatus + (mf * 0x833 + v[kVehFaction]) * 4);
        int stack = 0, guard = 0, top = i;
        for (int pv = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev); pv >= 0 && guard++ < 4096;
             pv = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev)) top = pv;
        guard = 0;
        char dump[120]; int dl = 0; dump[0] = 0;
        for (int q = top; q >= 0 && guard++ < 4096; q = *reinterpret_cast<int16_t*>(Veh(q) + kVehNext)) {
            ++stack;
            if (dl < 100)
                dl += _snprintf_s(dump + dl, sizeof dump - dl, _TRUNCATE, " %d:o%02X:w%d:h%d", q,
                                  Veh(q)[kVehOrder] & 0xFF, *reinterpret_cast<int16_t*>(Veh(q) + kVehWaypointX0),
                                  HiddenKind(Veh(q)) ? 1 : 0);
        }
        int ddx = tx - mx; if (ddx < 0) ddx = -ddx;
        if ((Rd<uint32_t>(kVA_MapToggleFlat) & 1) == 0 && ddx > w / 2) ddx = w - ddx;
        int ddy = ty - my; if (ddy < 0) ddy = -ddy;
        const int dist = (ddx + ddy) / 2;
        int tested = -1;                                          // the unit the engine judged the stack by
        for (const FixRec& e : g_fixRec) if (e.x == tx && e.y == ty) tested = e.judged;
        const bool testedHidden = tested < 0 || (tested >= 0 && tested < Rd<int>(kVA_VehCount) && HiddenKind(Veh(tested)));
        const int effCount = WrapSpotAllStackCount(i, 1, -1, -1, -1);
        char s[520];
        _snprintf_s(s, sizeof s, _TRUNCATE,
                    "[uimod] aivis dbg: SPOTTED veh %d of fac %d at (%d,%d) [stack=%d, counts as %d, judged by veh %d hiddenKind=%d] "
                    "by fac %d veh %d \"%.24s\" at (%d,%d) dist=%d: deepRadar=%d sensorTile=%d moverTerritory=%d commlink=%d units[id:order:wp0:hidden]=%s -> %s\n",
                    i, v[kVehFaction], tx, ty, stack, effCount, tested, testedHidden ? 1 : 0, mf, veh,
                    munit >= 0 ? reinterpret_cast<const char*>(At(kVA_Units) + munit * kUnitSize) : "?",
                    mx, my, dist, (mabil & 2) ? 1 : 0, sensorTile, terr, (diplo & 8) ? 1 : 0, dump,
                    !testedHidden ? "the unit the engine judges the stack by is NOT hidden-kind: ordinary sighting (up to 2 squares)"
                    : dist > 1 ? "UNEXPECTED: hidden-kind stack seen beyond 1 square"
                    : effCount > 1 ? "rule: more than one unit in the stack"
                    : (mabil & 2) ? "rule: mover has Deep Radar (adjacent)"
                    : (sensorTile && terr == mf) ? "rule: mover stands ON a sensor in its own territory (adjacent)"
                    : !(diplo & 8) ? "rule: no commlink between the factions"
                    : "UNEXPECTED: no spot_all rule matched");
        UimodLog(s);
    }
}

// ---- spot_all's "more than one unit in the stack" reveal rule -----------------------------------------
// spot_all 0x5B6260 reveals a hidden stack to a nearby mover when `stack_check(stack, 1, -1, -1, -1) != 1`
// (site 0x5B7810): ANY second unit gives the stack away, so a submarine transport is exposed by its own
// cargo. With the option on, units LOADED in a hidden-kind transport are not counted -- the transport and
// its cargo spot as one unit; two subs, or a sub beside a loose unit, still count as several.
constexpr uintptr_t kVA_SpotAllCountSite = 0x005B7810;

// spot_all WAKES the stack it is looking at (wake_stack 0x5B6060, sites 0x5B7631 / 0x5B84A0) BEFORE it counts
// it: a passenger's ORDER_SENTRY_BOARD is cleared, and on LAND nothing else says "aboard" -- so a cloaked
// ground transport next to an enemy unit counted as 2 and was spotted (user trace 2026-09-19, hovertank
// transport at (10,56): "counts as 2 ... rule: more than one unit"). At sea the land-unit-on-ocean fallback
// masked this. Fix: remember who was riding a hidden-kind transport at the moment of the wake; the count that
// follows (same spot_all pass, same tile) still treats them as cargo.
using FWake = void(__cdecl*)(int veh);
constexpr uintptr_t kVA_WakeStack = 0x005B6060;
const uint32_t kSitesSpotAllWake[] = { 0x5b7631, 0x5b84a0 };
int g_wakeX = -1, g_wakeY = -1, g_wakeN = 0;
int g_wakeRiders[48];

bool WasRiderAtWake(int i, int x, int y)
{
    if (x != g_wakeX || y != g_wakeY) return false;
    for (int k = 0; k < g_wakeN; ++k) if (g_wakeRiders[k] == i) return true;
    return false;
}

void __cdecl WrapSpotAllWake(int veh)
{
    const int n = Rd<int>(kVA_VehCount);
    g_wakeN = 0; g_wakeX = g_wakeY = -1;
    if (veh >= 0 && veh < n && CargoOneActive()) {
        const int x = *reinterpret_cast<int16_t*>(Veh(veh) + kVehX), y = *reinterpret_cast<int16_t*>(Veh(veh) + kVehY);
        if (const BYTE* sq = MapSq(x, y)) {
            const bool ocean = (sq[0] & 0xE0) < 0x60;
            int top = veh, guard = 0;
            for (int p = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev); p >= 0 && p < n && guard++ < 4096;
                 p = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev))
                top = p;
            if (StackHasHiddenCarrier(top, n)) {
                g_wakeX = x; g_wakeY = y;
                guard = 0;
                for (int i = top; i >= 0 && i < n && guard++ < 4096 && g_wakeN < 48;
                     i = *reinterpret_cast<int16_t*>(Veh(i) + kVehNext))
                    if (RidesHiddenTransport(i, n, x, y, ocean, true)) g_wakeRiders[g_wakeN++] = i;
            }
        }
    }
    // Passengers of a hidden-kind transport are NOT woken: waking clears the only thing that says "aboard",
    // which would also make the AI filter (HiddenStack) and every later pass see a loose plain unit on the
    // tile. The transport itself still wakes, so a human owner is still alerted. Exact rollback: order + state.
    static BYTE savedOrder[48]; static uint32_t savedState[48];
    for (int k = 0; k < g_wakeN; ++k) {
        savedOrder[k] = Veh(g_wakeRiders[k])[kVehOrder];
        savedState[k] = *reinterpret_cast<uint32_t*>(Veh(g_wakeRiders[k]) + 4);
    }
    reinterpret_cast<FWake>(At(kVA_WakeStack))(veh);
    for (int k = 0; k < g_wakeN; ++k) {
        if (g_wakeRiders[k] >= Rd<int>(kVA_VehCount)) continue;
        Veh(g_wakeRiders[k])[kVehOrder] = savedOrder[k];
        *reinterpret_cast<uint32_t*>(Veh(g_wakeRiders[k]) + 4) = savedState[k];
    }
}

int __cdecl WrapSpotAllStackCount(int veh, int type, int a3, int a4, int a5)
{
    const int r = reinterpret_cast<FStackCk>(At(kVA_StackCheck))(veh, type, a3, a4, a5);
    const int n = Rd<int>(kVA_VehCount);
    if (r <= 1 || type != 1 || a3 >= 0 || veh < 0 || veh >= n || !CargoOneActive()) return r;
    const int x = *reinterpret_cast<int16_t*>(Veh(veh) + kVehX), y = *reinterpret_cast<int16_t*>(Veh(veh) + kVehY);
    const BYTE* sq = MapSq(x, y);
    if (!sq) return r;
    const bool ocean = (sq[0] & 0xE0) < 0x60;
    int top = veh, guard = 0;
    for (int p = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev); p >= 0 && p < n && guard++ < 4096;
         p = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev))
        top = p;
    const bool hiddenCarrier = StackHasHiddenCarrier(top, n);
    int count = 0;
    guard = 0;
    for (int i = top; i >= 0 && i < n && guard++ < 4096; i = *reinterpret_cast<int16_t*>(Veh(i) + kVehNext))
        if (!RidesHiddenTransport(i, n, x, y, ocean, hiddenCarrier) && !(hiddenCarrier && WasRiderAtWake(i, x, y))) ++count;
    return count < 1 ? 1 : count;
}

// The other half of the cargo option. spot_all judges a stack's hiddenness by ONE unit -- the one stack_fix
// 0x5B8E10 returns for the tile (sites 0x5B743D adjacent ring, 0x5B7FCA radius-2 ring). When that unit is a
// plain passenger, the engine treats the whole submarine as an ordinary visible stack (seen from 2 squares:
// user trace 2026-09-18, loaded sub at (79,55) spotted from (79,51)). With the option on, a passenger of a
// hidden-kind transport is answered with the TRANSPORT, so the engine tests the right unit. Everything
// spot_all does with the id afterwards is stack-level (veh_top / wake_stack / want_to_wake).
using FStackFix = int(__cdecl*)(int veh);
constexpr uintptr_t kVA_StackFix = 0x005B8E10;
const uint32_t kSitesSpotAllStackFix[] = { 0x5b743d, 0x5b7fca };

int StackFixAdjusted(int r)      // pure: never calls the engine (stack_fix can reorder the stack)
{
    const int n = Rd<int>(kVA_VehCount);
    if (r < 0 || r >= n || !CargoOneActive() || HiddenKind(Veh(r))) return r;
    const int x = *reinterpret_cast<int16_t*>(Veh(r) + kVehX), y = *reinterpret_cast<int16_t*>(Veh(r) + kVehY);
    const BYTE* sq = MapSq(x, y);
    if (!sq) return r;
    const bool ocean = (sq[0] & 0xE0) < 0x60;
    int top = r, guard = 0;
    for (int p = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev); p >= 0 && p < n && guard++ < 4096;
         p = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev))
        top = p;
    if (!StackHasHiddenCarrier(top, n) || !RidesHiddenTransport(r, n, x, y, ocean, true)) return r;
    // prefer the transport the passenger names; else any hidden-kind carrier in the stack
    if (static_cast<int8_t>(Veh(r)[kVehOrder]) == kOrderSentryBoard) {
        const int t = *reinterpret_cast<const int16_t*>(Veh(r) + kVehWaypointX0);
        if (t >= 0 && t < n && HiddenKind(Veh(t)) &&
            *reinterpret_cast<int16_t*>(Veh(t) + kVehX) == x && *reinterpret_cast<int16_t*>(Veh(t) + kVehY) == y)
            return t;
    }
    guard = 0;
    for (int i = top; i >= 0 && i < n && guard++ < 4096; i = *reinterpret_cast<int16_t*>(Veh(i) + kVehNext)) {
        const int unit = *reinterpret_cast<const int16_t*>(Veh(i) + kVehUnit);
        if (unit >= 0 && HiddenKind(Veh(i)) && At(kVA_Units)[unit * kUnitSize + kUnitCarry] != 0) return i;
    }
    return r;
}

int __cdecl WrapSpotAllStackFix(int veh)
{
    const int r = StackFixAdjusted(reinterpret_cast<FStackFix>(At(kVA_StackFix))(veh));
    if (g_debug && r >= 0 && r < Rd<int>(kVA_VehCount)) {
        FixRec& e = g_fixRec[g_fixNext++ & 15];
        e.x = *reinterpret_cast<int16_t*>(Veh(r) + kVehX); e.y = *reinterpret_cast<int16_t*>(Veh(r) + kVehY); e.judged = r;
    }
    return r;
}

// ---- wrappers the enemy_move call sites land on ---------------------------------------------------

int __cdecl WrapVehAt(int x, int y)
{
    const int r = reinterpret_cast<FTile2>(At(kVA_VehAt))(x, y);
    if (g_viewer < 0 || r < 0) return r;
    if (HiddenStack(r, g_viewer)) { Stat(g_viewer, aivisstats::kEnginePlanner); return -1; }
    DebugWhyVisible("veh_at", r, g_viewer);
    return r;
}

int __cdecl WrapVehWho(int x, int y)
{
    const int r = reinterpret_cast<FTile2>(At(kVA_VehWho))(x, y);
    if (g_viewer >= 0 && r >= 0 && r != g_viewer && TileHidden(x, y, g_viewer)) { Stat(g_viewer, aivisstats::kEnginePlanner); return -1; }
    return r;
}

int __cdecl WrapAnythingAt(int x, int y)
{
    const int r = reinterpret_cast<FTile2>(At(kVA_AnythingAt))(x, y);
    if (g_viewer >= 0 && r >= 0 && r != g_viewer && TileHidden(x, y, g_viewer)) { Stat(g_viewer, aivisstats::kEnginePlanner); return -1; }
    return r;
}

int __cdecl WrapStackCheck(int veh, int type, int a3, int a4, int a5)
{
    if (g_viewer >= 0 && veh >= 0 && veh < Rd<int>(kVA_VehCount) && VehFaction(veh) != g_viewer &&
        HiddenStack(veh, g_viewer)) {
        // counted only when the answer changed: stack_check is a pure read (a walk of the stack; Thinker's port,
        // veh.cpp mod_stack_check, asserts against it), so asking it changes nothing (owner 2026-11-27, option A)
        if (reinterpret_cast<FStackCk>(At(kVA_StackCheck))(veh, type, a3, a4, a5) != 0)
            Stat(g_viewer, aivisstats::kEnginePlanner);
        return 0;
    }
    return reinterpret_cast<FStackCk>(At(kVA_StackCheck))(veh, type, a3, a4, a5);
}

// Both callers of enemy_move land here: establish the planning faction for the wrappers above.
// Debug: after an AI unit has planned, is it HEADING for a stack it has never seen? A go-to whose destination
// is on / next to an unseen hidden stack means some knowledge path is still unfiltered (or an old goal from an
// earlier sighting is being followed) -- this is how "the AI found my sub immediately" gets explained.
void DebugDestination(int veh, int f)
{
    const int n = Rd<int>(kVA_VehCount);
    if (veh < 0 || veh >= n) return;
    const BYTE* m = Veh(veh);
    const int order = static_cast<int8_t>(m[kVehOrder]);
    if (order != 0x18 && order != 0x58) return;                            // go-to family only
    const int wx = *reinterpret_cast<const int16_t*>(m + kVehWaypointX0);
    const int wy = *reinterpret_cast<const int16_t*>(m + 0x1C);             // waypoint_y[0]
    if (wx < 0 || wy < 0) return;
    if (const BYTE* dsq = MapSq(wx, wy))
        if (*reinterpret_cast<const uint32_t*>(dsq + 8) & 1) return;   // going to a BASE (aircraft returning home): not evidence
    const int w = Rd<int>(kVA_MapAreaX);
    for (int i = 0; i < n; ++i) {
        const BYTE* v = Veh(i);
        if (v[kVehFaction] == f || !HiddenKind(v) || ((v[kVehVisibility] >> f) & 1)) continue;
        int dx = *reinterpret_cast<const int16_t*>(v + kVehX) - wx; if (dx < 0) dx = -dx;
        if ((Rd<uint32_t>(kVA_MapToggleFlat) & 1) == 0 && dx > w / 2) dx = w - dx;
        int dy = *reinterpret_cast<const int16_t*>(v + kVehY) - wy; if (dy < 0) dy = -dy;
        if ((dx + dy) / 2 > 1) continue;
        static uint32_t recent[32]; static int next = 0;
        const uint32_t key = (static_cast<uint32_t>(veh) << 16) ^ (static_cast<uint32_t>(wx) << 8) ^ static_cast<uint32_t>(wy);
        for (uint32_t k : recent) if (k == key) return;
        recent[next++ & 31] = key;
        const int unit = *reinterpret_cast<const int16_t*>(m + kVehUnit);
        char s[260];
        _snprintf_s(s, sizeof s, _TRUNCATE,
                    "[uimod] aivis dbg: HEADING fac %d veh %d \"%.24s\" at (%d,%d) order=%02X goes to (%d,%d), which is %s UNSEEN hidden "
                    "veh %d of fac %d at (%d,%d)\n", f, veh,
                    unit >= 0 ? reinterpret_cast<const char*>(At(kVA_Units) + unit * kUnitSize) : "?",
                    *reinterpret_cast<const int16_t*>(m + kVehX), *reinterpret_cast<const int16_t*>(m + kVehY), order & 0xFF,
                    wx, wy, (dx + dy) == 0 ? "ON" : "next to", i, v[kVehFaction],
                    *reinterpret_cast<const int16_t*>(v + kVehX), *reinterpret_cast<const int16_t*>(v + kVehY));
        UimodLog(s);
        return;
    }
}

int __cdecl WrapEnemyMove(int veh)
{
    const int saved = g_viewer;
    g_viewer = -1;
    if (veh >= 0 && veh < Rd<int>(kVA_VehCount) && Enabled()) {
        const int f = VehFaction(veh);
        if (IsFilteredAi(f)) g_viewer = f;
    }
    const int viewer = g_viewer;
    const int r = reinterpret_cast<FVeh1>(At(kVA_EnemyMove))(veh);
    if (g_debug && viewer >= 0) DebugDestination(veh, viewer);
    g_viewer = saved;
    return r;
}

// The bump: a filtered AI unit stepping into an unseen hidden stack discovers it instead of attacking. 1 = handled
// (the stack is spotted, the order cleared; the order_veh caller returns 0), 0 = let order_veh run. Shared with the
// Thinker half, whose order_veh is a different function (thinkeraivis.cpp).
int BumpCheck(int veh, int dir)
{
    if (dir >= 0 && dir < 8 && veh >= 0 && veh < Rd<int>(kVA_VehCount) && Enabled()) {
        const int f = VehFaction(veh);
        if (IsFilteredAi(f)) {
            int tx = *reinterpret_cast<int16_t*>(Veh(veh) + kVehX) + Rd<int>(kVA_DirDX + dir * 4);
            const int ty = *reinterpret_cast<int16_t*>(Veh(veh) + kVehY) + Rd<int>(kVA_DirDY + dir * 4);
            if ((Rd<uint32_t>(kVA_MapToggleFlat) & 1) == 0) {
                const int w = Rd<int>(kVA_MapAreaX);
                if (tx < 0) tx += w; else if (tx >= w) tx -= w;
            }
            const BYTE* sq = MapSq(tx, ty);
            if (sq && (*reinterpret_cast<const uint32_t*>(sq + 8) & 3) == 2) {   // units, no base
                const int tgt = reinterpret_cast<FTile2>(At(kVA_VehAt))(tx, ty);
                if (tgt >= 0 && HiddenStack(tgt, f)) {
                    reinterpret_cast<FSpot>(At(kVA_SpotStack))(tgt, f);
                    Veh(veh)[kVehOrder] = 0;
                    Stat(f, aivisstats::kBump);
                    return 1;
                }
            }
        }
    }
    return 0;
}

// order_veh entry (the engine's; without Thinker).
int __cdecl HookOrderVeh(int veh, int dir, int a3)
{
    if (BumpCheck(veh, dir)) return 0;
    return g_orderVehTramp(veh, dir, a3);
}

// ---- pathfinder sites ------------------------------------------------------------------------------

// Called from the three site stubs with the tile the pathfinder is weighing and the faction it paths
// for. Nonzero = treat the tile as unoccupied. The map stores x>>1; x's parity equals y's.
int __cdecl PathTileHidden(const BYTE* tile, int faction)
{
    if (faction <= 0 || faction >= 8) return 0;                // natives: vanilla
    if (IsHuman(faction) ? !HumanLeakFixActive() : !Enabled()) return 0;
    if ((tile[2] & 0x0F) == faction) return 0;                 // own stack: the common case, no scan
    const int half = Rd<int>(kVA_MapHalfX);
    if (half <= 0) return 0;
    const int idx = static_cast<int>(tile - Rd<BYTE*>(kVA_MapTiles)) / kMapSize;
    const int y = idx / half;
    const int x = (idx % half) * 2 + (y & 1);
    if (!TileHidden(x, y, faction)) return 0;
    Stat(faction, aivisstats::kPath);
    return 1;
}

void* g_pf1Empty = nullptr; void* g_pf1Occupied = nullptr;     // resume addresses, set at install
void* g_pf2Empty = nullptr; void* g_pf2Occupied = nullptr;
void* g_pmResume = nullptr;

// Path_find site 1 (replaces `test byte [eax+8],2 ; jne occupied`): eax = tile, faction = Path_find's
// 7th arg [ebp+0x1C]. Flags are dead on both successor paths.
void __declspec(naked) StubPathFind1()
{
    __asm {
        test byte ptr [eax + 8], 2
        jz   pf1_empty
        pushad
        push dword ptr [ebp + 0x1C]
        push eax
        call PathTileHidden
        add  esp, 8
        test eax, eax
        popad
        jnz  pf1_empty
        jmp  dword ptr [g_pf1Occupied]
    pf1_empty:
        jmp  dword ptr [g_pf1Empty]
    }
}

// Path_find site 2: the same test in the second search loop.
void __declspec(naked) StubPathFind2()
{
    __asm {
        test byte ptr [eax + 8], 2
        jz   pf2_empty
        pushad
        push dword ptr [ebp + 0x1C]
        push eax
        call PathTileHidden
        add  esp, 8
        test eax, eax
        popad
        jnz  pf2_empty
        jmp  dword ptr [g_pf2Occupied]
    pf2_empty:
        jmp  dword ptr [g_pf2Empty]
    }
}

// Path_move site (replaces `mov al,[eax+edx*4+8] ; test al,3`; the `je passable` that follows stays):
// ecx = tile, faction = [ebp-0xC]. Returns to that je with ZF=1 for "nothing in the way".
void __declspec(naked) StubPathMove()
{
    __asm {
        mov  al, byte ptr [ecx + 8]
        test al, 3
        jz   pm_done
        pushad
        push dword ptr [ebp - 0x0C]
        push ecx
        call PathTileHidden
        add  esp, 8
        test eax, eax
        popad
        jz   pm_occupied
        xor  eax, eax
        jmp  pm_done
    pm_occupied:
        mov  al, byte ptr [ecx + 8]
        test al, 3
    pm_done:
        jmp  dword ptr [g_pmResume]
    }
}

// ---- diplomacy: "withdraw your units from my territory" -------------------------------------------
// territory(owner, intruder, ...) 0x55EB80 is the ONE counter behind both directions of the demand (the
// human's commlink "demand withdrawal" reply, the AI's complaints in communicate / enemy_diplomacy /
// make_treaty). It walks the unit array with no visibility test, so a faction could complain about -- and
// get a "we will withdraw" / "we have no units there" answer about -- units it has never seen. Its per-unit
// whose_territory call is the hook: an intruder stack hidden from the territory's owner is reported as
// "not in anyone's territory", i.e. not counted. do_withdrawal 0x548F80 then leaves such stacks where they
// are (its per-unit base_find_2 call finds "no base to go home to"): the owner never knew of them, and the
// intruder's sneaking units are not yanked home by an agreement about the visible ones.

using FWhoseTerr = int(__cdecl*)(int faction, int x, int y, int* base, int flag);
using FBaseFind2 = int(__cdecl*)(int x, int y, int faction);
constexpr uintptr_t kVA_WhoseTerritory   = 0x004E3EF0;
constexpr uintptr_t kVA_BaseFind2        = 0x004E3C60;
constexpr uintptr_t kVA_TerritorySite    = 0x0055ED62;   // territory(): call whose_territory
constexpr uintptr_t kVA_WithdrawSite     = 0x005491A3;   // do_withdrawal(): call base_find_2

// Does `owner` get the corrected (visibility-honouring) answer? Humans always (net: host bit 1), AIs by
// the checkbox.
bool LeakFixAppliesTo(int owner)
{
    if (owner <= 0 || owner >= 8) return false;
    return IsHuman(owner) ? HumanLeakFixActive() : Enabled();
}

int __cdecl WrapTerritoryWhose(int faction, int x, int y, int* base, int flag)
{
    const int owner = reinterpret_cast<FWhoseTerr>(At(kVA_WhoseTerritory))(faction, x, y, base, flag);
    if (owner != faction && LeakFixAppliesTo(owner) && TileHidden(x, y, owner)) return -1;
    return owner;
}

bool g_withdrawAll = false;     // the human chose "also withdraw my undetected cloaked troops" (below)

int __cdecl WrapWithdrawBaseFind(int x, int y, int faction)
{
    if (g_withdrawAll) return reinterpret_cast<FBaseFind2>(At(kVA_BaseFind2))(x, y, faction);
    if (const BYTE* sq = MapSq(x, y)) {
        const int owner = static_cast<int8_t>(sq[7]);              // the tile's territory owner
        if (owner != faction && LeakFixAppliesTo(owner) && TileHidden(x, y, owner)) return -1;
    }
    return reinterpret_cast<FBaseFind2>(At(kVA_BaseFind2))(x, y, faction);
}

// ---- diplomacy: the human's extra reply "also withdraw my undetected cloaked troops" ------------------
// communicate 0x54FFD0 (esi = the AI that speaks, edi = the human) shows #GETOUT<1..5> through X_pops_11 at
// 0x5503E1; reply 0 runs do_withdrawal(ai, human) at 0x55046F, which (above) leaves the human's unseen hidden
// units where they are. Popups have no per-option mask -- every option line of a label is shown -- so, like
// vanilla's #DISBAND/#DISBAND2, the extra reply needs its own label. It is generated from the very block the
// engine would have shown (alien speakers' files included, so translated/modded wording survives): reply 0's
// text + kGetoutSuffix is inserted as reply 1 into a one-label file, shown through X_pops_18 (a filename other
// than SCRIPT goes straight to pops_18). Single player only: in a network game do_withdrawal runs on every
// peer (msg 0x244A) and a local "withdraw all" would desync them.

using FXPops11 = int(__cdecl*)(const char* label, int flags, void* sprite, void* fn);
using FXPops18 = int(__cdecl*)(const char* file, const char* label, int a3, char* a4, int flags, void* sprite,
                               int x, int y, void* fn);
using FDoWithdrawal = int(__cdecl*)(int owner, int intruder);
constexpr uintptr_t kVA_XPops11 = 0x005BF7D0, kVA_XPops18 = 0x005BF930, kVA_DoWithdrawal = 0x00548F80;
constexpr uintptr_t kVA_GetoutPopSite      = 0x005503E1;   // communicate: call X_pops_11("GETOUTn", ...)
constexpr uintptr_t kVA_GetoutWithdrawSite = 0x0055046F;   // communicate: call do_withdrawal (reply 0)
constexpr uintptr_t kVA_GetoutMutualSite   = 0x005505EB;   // communicate: call do_withdrawal(ai, human), reply 1 accepted
constexpr uintptr_t kVA_MFactionFlags = 0x00946F58;        // MFactions[f].rule_flags, stride 0x59C; 0x80 = alien
constexpr uintptr_t kVA_ExpansionOn   = 0x009A6488;
constexpr uintptr_t kVA_DiploSecond   = 0x0093F7CC;
constexpr int kMFactionSize = 0x59C, kUnitPlan = 0x2A, kPlanExempt = 0x0B;
const char kGetoutFile[]   = "uimod_getout";
const char kGetoutSuffix[] = " (Including undetected cloaked troops)";   // fits one line above 1024x768; wraps there
bool g_wantAll = false;             // an "all" reply was chosen; consumed by the next withdrawal in communicate

// Would an agreed withdrawal leave any of `human`'s units behind in `ai`'s territory? (do_withdrawal's own
// filters + WrapWithdrawBaseFind's skip test)
bool HumanHasUnseenIntruders(int ai, int human)
{
    if (!LeakFixAppliesTo(ai)) return false;
    const int n = Rd<int>(kVA_VehCount);
    for (int i = 0; i < n; ++i) {                                         // VehCount bounds the live array (Thinker: up to 8192)
        const BYTE* v = Veh(i);
        if (v[kVehFaction] != human) continue;
        const int unit = *reinterpret_cast<const int16_t*>(v + kVehUnit);
        if (unit >= 0 && At(kVA_Units)[unit * kUnitSize + kUnitPlan] == kPlanExempt) continue;
        const int x = *reinterpret_cast<const int16_t*>(v + kVehX), y = *reinterpret_cast<const int16_t*>(v + kVehY);
        const BYTE* sq = MapSq(x, y);
        if (!sq || (sq[0] & 0xE0) < 0x60 || static_cast<int8_t>(sq[7]) != ai) continue;
        if (TileHidden(x, y, ai)) return true;
    }
    return false;
}

bool GameFilePath(const char* name, char* out, size_t cap)
{
    char exe[MAX_PATH];
    const DWORD n = GetModuleFileNameA(nullptr, exe, MAX_PATH);
    if (n == 0 || n >= MAX_PATH) return false;
    char* slash = strrchr(exe, '\\');
    if (!slash) return false;
    slash[1] = 0;
    return _snprintf_s(out, cap, _TRUNCATE, "%s%s", exe, name) > 0;
}

// Copy `#label`'s block out of script file `name` with the extra reply inserted after reply 0.
bool ExtractGetout(const char* name, const char* label, char* out, size_t cap)
{
    char path[MAX_PATH];
    if (!GameFilePath(name, path, sizeof path)) return false;
    FILE* f = nullptr;
    if (fopen_s(&f, path, "rb") != 0 || !f) return false;
    fseek(f, 0, SEEK_END);
    const long size = ftell(f);
    fseek(f, 0, SEEK_SET);
    char* data = size > 0 && size < (8 << 20) ? static_cast<char*>(malloc(size + 1)) : nullptr;
    const bool read = data && fread(data, 1, size, f) == static_cast<size_t>(size);
    fclose(f);
    if (!read) { free(data); return false; }
    data[size] = 0;

    bool ok = false;
    const size_t ll = strlen(label);
    size_t o = 0;
    auto put = [&](const char* s, size_t n) { if (o + n < cap) { memcpy(out + o, s, n); o += n; return true; } return false; };
    for (const char* p = data; p && *p; ) {
        const char* eol = strchr(p, '\n');
        const char* next = eol ? eol + 1 : p + strlen(p);
        if (p[0] == '#' && strncmp(p + 1, label, ll) == 0 && (p[1 + ll] == '\r' || p[1 + ll] == '\n')) {
            // header + body up to the blank line, the blank line, then the replies:
            // 0 withdraw, 1 withdraw all, 2 likewise, 3 likewise all, 4 refuse
            int stage = 0, replies = 0;                     // stage 0 body, 1 replies
            for (const char* q = p; *q; ) {
                const char* e = strchr(q, '\n');
                const char* qn = e ? e + 1 : q + strlen(q);
                size_t len = (e ? e : qn) - q;
                if (len && q[len - 1] == '\r') --len;
                if (stage == 0) {
                    if (!put(q, len) || !put("\r\n", 2)) break;
                    if (len == 0) stage = 1;
                } else {
                    if (len == 0 || q[0] == '#') { ok = replies == 3; break; }
                    if (!put(q, len)) break;
                    if (replies < 2 &&                      // withdraw / "only if you likewise": + the "all" twin
                        (!put("\r\n", 2) || !put(q, len) || !put(kGetoutSuffix, sizeof kGetoutSuffix - 1))) break;
                    if (!put("\r\n", 2)) break;
                    ++replies;
                }
                q = qn;
                if (!*q) ok = replies == 3;
            }
            break;
        }
        p = next;
    }
    free(data);
    static const char tail[] = "\r\n# ; This line must remain at end of file\r\n\r\n";
    if (ok) ok = put(tail, sizeof tail - 1);
    if (ok) out[o] = 0;
    return ok;
}

// Write uimod_getout.txt for `label`, reading the file X_pops_18 would have used for this conversation.
bool BuildGetoutFile(const char* label)
{
    static char block[8192];
    const auto alien = [](int f) {
        return f > 0 && f < 8 && (At(kVA_MFactionFlags)[f * kMFactionSize] & 0x80) != 0;
    };
    bool ok = false;
    if (Rd<int>(kVA_ExpansionOn) != 0) {
        if (alien(Rd<int>(kVA_CurrentPlayer))) ok = ExtractGetout("alienIscript.txt", label, block, sizeof block);
        else if (alien(Rd<int>(kVA_DiploSecond))) ok = ExtractGetout("alienuscript.txt", label, block, sizeof block);
    }
    if (!ok) ok = ExtractGetout("script.txt", label, block, sizeof block);
    char path[MAX_PATH];
    FILE* f = nullptr;
    if (ok) ok = GameFilePath("uimod_getout.txt", path, sizeof path) && fopen_s(&f, path, "wb") == 0 && f;
    if (ok) {
        static const char head[] = "; generated by uimod.dll (Longevity Mod) -- rewritten on demand, safe to delete\r\n\r\n";
        ok = fwrite(head, 1, sizeof head - 1, f) == sizeof head - 1 && fwrite(block, 1, strlen(block), f) == strlen(block);
        fclose(f);
    }
    if (!ok) {
        static bool said = false;
        if (!said) UimodLog("[uimod] aivis: could not build uimod_getout.txt -> stock withdrawal replies shown\n");
        said = true;
    }
    return ok;
}

int __cdecl WrapGetoutPopup(const int* a, int ai, int human)
{
    const char* label = reinterpret_cast<const char*>(a[0]);
    void* sprite = reinterpret_cast<void*>(a[2]);
    void* fn = reinterpret_cast<void*>(a[3]);
    g_wantAll = false;
    if (Rd<int>(kVA_MultiplayerActive) == 0 && IsHuman(human) && HumanHasUnseenIntruders(ai, human) &&
        BuildGetoutFile(label)) {
        const int r = reinterpret_cast<FXPops18>(At(kVA_XPops18))(kGetoutFile, label, -1, nullptr, a[1], sprite, 1, 1, fn);
        if (r >= 0 && r <= 4) {
            static const int stock[5] = { 0, 0, 1, 1, 2 };
            g_wantAll = (r == 1 || r == 3);
            return stock[r];
        }
    }
    return reinterpret_cast<FXPops11>(At(kVA_XPops11))(label, a[1], sprite, fn);
}

__declspec(naked) void StubGetoutPopup()
{
    __asm {
        lea  eax, [esp + 4]
        push edi
        push esi
        push eax
        call WrapGetoutPopup
        add  esp, 12
        ret
    }
}

int __cdecl WrapGetoutWithdraw(int owner, int intruder)
{
    g_withdrawAll = g_wantAll;          // the human's own withdrawal only; the AI's reciprocal one stays filtered
    g_wantAll = false;
    const int moved = reinterpret_cast<FDoWithdrawal>(At(kVA_DoWithdrawal))(owner, intruder);
    g_withdrawAll = false;
    return moved;
}

// ---- network carrier ------------------------------------------------------------------------------

// message_data's entry jumps here: EVERY message passes, and only the NEXT-UPKEEP broadcast (which only a host sends)
// is stamped. g_msgDataNext = the trampoline (the six displaced prologue bytes + jmp back).
FMsgData g_msgDataNext = nullptr;
int __cdecl WrapUpkeepSend(int msg, int dest, int p1, int p2, int p3, int p4)
{
    if ((msg & 0xFFFF) == kMsgNextUpkeep && Rd<int>(kVA_NetIsServer) != 0) {
        const uint32_t mask = LocalNetMask();
        p3 = static_cast<int>(mask);
        p4 = static_cast<int>(kNetMagic);
        if (!g_hostSentValid || mask != g_hostSent) {   // the host's side of the client's "host settings mask" line
            char s[96];
            _snprintf_s(s, sizeof s, _TRUNCATE, "[uimod] aivis: settings mask sent to clients=%08X\n", mask);
            NetSyncLog(s);
        }
        g_hostSent = mask;                    // the host follows what it told its clients (NewRuleActive)
        g_hostSentValid = true;
    }
    return g_msgDataNext(msg, dest, p1, p2, p3, p4);
}

void __cdecl PeekNextUpkeep(const uint32_t* m)
{
    if (!m || (m[0] & 0xFFFF) != kMsgNextUpkeep) return;
    if (Rd<int>(kVA_NetIsServer) != 0) return;
    // a host without the mod sends 0/0: valid, and every bit off
    const bool ours = m[7] == kNetMagic;
    const uint32_t mask = ours ? m[6] : 0;
    if (!g_netValid || mask != g_netMask) {
        char s[96];
        _snprintf_s(s, sizeof s, _TRUNCATE, "[uimod] aivis: host settings mask=%08X (%s)\n",
                    mask, ours ? "mod host" : "vanilla host");
        UimodLog(s);
        // a host bit 6 / 8 this machine cannot run under Thinker is ignored (NewRuleActive's `installed`); the line says
        // the counter-fire may then resolve differently from the host's
        char ign[400];
        if (netsync::IgnoredHostArtyBits(ign, sizeof ign, mask, ThinkerLoaded(), g_thinkerHalf, BombAiNetInstalled(),
                                         g_duelOk))
            UimodLog(ign);
    }
    g_netMask = mask;
    g_netValid = true;
}

// NetDaemon_process_message entry (thiscall: ecx = daemon, [esp+4] = message). Peek, then run the
// relocated prologue + the rest of the function.
void __declspec(naked) HookProcessMessage()
{
    __asm {
        push ecx
        mov  eax, [esp + 8]
        push eax
        call PeekNextUpkeep
        add  esp, 4
        pop  ecx
        jmp  dword ptr [g_procMsgTramp]
    }
}

// ---- "your cloak is blown" flag mark ---------------------------------------------------------------
// A red exclamation mark with a white stroke on the top-right of the unit's status flag, wherever a flag is
// drawn (map, HUD stack strip, active-unit panel, stack picker, base garrison, battle report, F-report),
// when one of the LOCAL PLAYER's cloaked / submerged units is currently marked seen by another faction, and on a
// foreign cloaked / submerged unit the local player has detected.
//
// Every one of those views draws through veh_draw (0x5594F0). Its entry belongs to the exe patcher
// (thunk_hud_vehargs), so the hook is the function's LAST draw call instead -- the status-letter text out at
// 0x55A11D (call Buffer_write_cent_l_7, thiscall ecx=buf, RET 0xC), reached only when a flag was drawn. At
// that point veh_draw's own frame (ebp) holds everything:
//   [ebp+0x08] Buffer* dest        [ebp+0x10],[ebp+0x14] the flag's final x,y (chassis offset + stack shift)
//   [ebp+0x18] size (s = (size+16)/16 unless g_map_zoom_num > 0: then num/den; HUD views arrive pre-scaled)
//   [ebp-0x14] veh_id * 0x34       ([ebp+0x0C]'s low byte is reused as a temp by then -- do NOT read it)
//   [ebp+0x04] the caller's return address (the map / move-animation callers draw ONE unit for a stack)
// Drawn as clipped Buffer_fill_3 rects, not a sprite: the stroke and the bar/dot gap keep >= 1 px at every
// zoom (the flag is 9x13 at the furthest flag-drawing zoom), and PRACX scrolls units partly off-canvas.
constexpr uintptr_t kVA_VehDrawTailSite = 0x0055A11D;
constexpr uintptr_t kVA_WriteCentL7     = 0x005DD130;
constexpr uintptr_t kVA_BufferFill3     = 0x005DFCD0;   // thiscall (RECT*, color) RET 8; honours the clip
constexpr uintptr_t kVA_MapZoomNum      = 0x00691E6C;
constexpr uintptr_t kVA_MapZoomDen      = 0x00691E70;
constexpr uintptr_t kVA_Factions        = 0x0096C9E0;
constexpr int kFactionSize = 0x20CC, kFactionDiplo = 0x18;
constexpr int kColorRed = 0xF9, kColorWhite = 0xFF;      // static system-palette slots (the HP bar uses 0xF9)
const uint32_t kStackDrawReturns[] = { 0x467183, 0x55AAFF, 0x55ACE0, 0x55AE6D };   // MapWin_draw_vehicles, veh_scoot x3

void* g_writeCent = nullptr;
int   g_markOn = kCloakMarkDefault;

// Is `v` (the local player's) a hidden-kind unit that some other living-or-not faction, not a pact brother,
// has marked seen?
bool CloakBlown(const BYTE* v, int own)
{
    if (!HiddenKind(v)) return false;
    if (v[kVehFaction] != own) return ((v[kVehVisibility] >> own) & 1) != 0;   // a foreign cloaked unit WE have detected
    unsigned seen = v[kVehVisibility] & 0xFEu & ~(1u << own);           // natives (bit 0) do not count
    for (int f = 1; f < 8 && seen; ++f)
        if (((seen >> f) & 1) &&
            (*reinterpret_cast<const uint32_t*>(At(kVA_Factions) + own * kFactionSize + kFactionDiplo + f * 4) & 1))
            seen &= ~(1u << f);                                           // pact brothers see everything anyway
    return seen != 0;
}

void __cdecl DrawCloakMark(BYTE* frame)
{
    if (!g_markOn || !ThinkerAllows()) return;               // nested under the AI filter, like the cargo rule
    const int n = Rd<int>(kVA_VehCount);
    const int off = *reinterpret_cast<int*>(frame - 0x14);
    if (off < 0 || off % kVehSize != 0) return;
    const int veh = off / kVehSize;
    if (veh >= n || !ModernCtlVehOk(veh)) return;                         // veh_fake's scratch slot is >= VehCount in both builds
    const int own = Rd<int>(kVA_CurrentPlayer);
    if (own < 1 || own > 7) return;
    const int x = *reinterpret_cast<int16_t*>(Veh(veh) + kVehX), y = *reinterpret_cast<int16_t*>(Veh(veh) + kVehY);
    const BYTE* sq = MapSq(x, y);
    if (!sq || (*reinterpret_cast<const uint32_t*>(sq + 8) & 1) != 0) return;   // in a base: always known

    bool blown = CloakBlown(Veh(veh), own);
    if (g_debug) {                                                         // AiVisDebug=1: one census line per unit
        static uint32_t said[64]; static int lastOwn = -1;                 // (2048 bits), reset when the viewer changes
        if (lastOwn != own) { memset(said, 0, sizeof said); lastOwn = own; }
        if (veh < 2048 && !((said[veh >> 5] >> (veh & 31)) & 1)) {
            said[veh >> 5] |= 1u << (veh & 31);
            const BYTE* v = Veh(veh);
            if (HiddenKind(v)) {
                char s[200];
                _snprintf_s(s, sizeof s, _TRUNCATE,
                            "[uimod] aivis dbg: mark census veh %d fac %d at (%d,%d) hidden-kind vis=%02X own=%d -> %s\n",
                            veh, v[kVehFaction], x, y, v[kVehVisibility], own, blown ? "BLOWN" : "not blown");
                UimodLog(s);
            }
        }
    }
    if (!blown) {
        const uintptr_t ret = *reinterpret_cast<uintptr_t*>(frame + 4);
        bool wholeStack = false;
        for (uint32_t r : kStackDrawReturns) wholeStack = wholeStack || ret == reinterpret_cast<uintptr_t>(At(r));
        if (!wholeStack) return;                                          // list views: each unit speaks for itself
        int top = veh, guard = 0;
        for (int p = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev); p >= 0 && p < n && guard++ < 4096;
             p = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev))
            top = p;
        guard = 0;
        for (int i = top; i >= 0 && i < n && guard++ < 4096 && !blown; i = *reinterpret_cast<int16_t*>(Veh(i) + kVehNext))
            blown = CloakBlown(Veh(i), own);
        if (!blown) return;
    }

    int num = Rd<int>(kVA_MapZoomNum), den = Rd<int>(kVA_MapZoomDen);
    if (num <= 0 || den <= 0) { num = *reinterpret_cast<int*>(frame + 0x18) + 16; den = 16; }
    if (num <= 0 || num > den * 8) return;
    auto rnd = [&](int v, int lo) { const int r = (2 * v * num + den) / (2 * den); return r < lo ? lo : r; };
    // native mark: 5 x 10 = 1 px white stroke around a 3x5 bar, a 1 px gap, a 3x2 dot
    const int t = rnd(1, 1), cw = rnd(3, 1), bar = rnd(5, 2), dot = rnd(2, 1);
    const int w = cw + 2 * t, h = bar + dot + 3 * t;
    const int fx = *reinterpret_cast<int*>(frame + 0x10), fy = *reinterpret_cast<int*>(frame + 0x14);
    const int left = fx + 19 * num / den, top = fy + 1 * num / den;    // straddles the banner's top-right corner

    void* buf = *reinterpret_cast<void**>(frame + 8);
    if (!buf) return;
    using FFill3 = void(__thiscall*)(void*, RECT*, int);
    const FFill3 fill = reinterpret_cast<FFill3>(At(kVA_BufferFill3));
    RECT r;
    r = { left, top, left + w, top + h };                          fill(buf, &r, kColorWhite);
    r = { left + t, top + t, left + t + cw, top + t + bar };       fill(buf, &r, kColorRed);
    r = { left + t, top + 2 * t + bar, left + t + cw, top + 2 * t + bar + dot }; fill(buf, &r, kColorRed);
}

__declspec(naked) void StubVehDrawTail()
{
    __asm {
        push dword ptr [esp + 0xC]            // re-push (str, RECT*, len); ecx = buf is untouched
        push dword ptr [esp + 0xC]
        push dword ptr [esp + 0xC]
        call dword ptr [g_writeCent]
        push eax
        push ebp                              // veh_draw's frame
        call DrawCloakMark
        add  esp, 4
        pop  eax
        ret  0xC
    }
}

// ---- airdrop diversion ----------------------------------------------------------------------------
// BASE-GAME LEAK (user 2026-10-30): an air drop onto a tile whose cloaked stack the dropping faction has never
// detected was refused with #DROPUNIT ("... an area containing other factions' units"), and the refusal itself
// told the player an enemy stood exactly there. Now (the user's design): the unit is DIVERTED to the first free
// neighbouring tile, the hidden stack is revealed to the dropping faction (the same discovery as walking into it)
// and the local player reads "Our unit was diverted by a cloaked defender occupying the drop zone!". With no free
// neighbour the drop fails exactly as before (DROPUNIT, nothing dropped, nothing revealed); a drop onto an already
// REVEALED cloaked unit is untouched. "Free" = a square the unit could share: on the map, terrain its triad can
// stand on, no units of a faction it has no pact with, no base of such a faction (own and pact squares are fine).
// The neighbours are walked in the engine's own direction order (DirDX/DirDY), so every peer of a network game
// picks the same tile; the group is a Preferences row, "Air Drops Divert Around Unseen Defenders" ([UIMod]
// AirdropDiversion, default on; AirdropActive(): the local value in single player, the HOST's in a network game,
// since action_airdrop runs on every peer). The engine's action_airdrop 0x4CC360 (cdecl veh, tx, ty, flags) is
// entered through one detour that covers the player's drop, the AI's and the network path; under Thinker that
// entry is Thinker's write_jump, which the detour chains instead. The diverted drop runs the original with the
// real flags: its own refusals (range, air defences, ZOC) show their one message and reveal nothing; the AI's
// drops (engine and Thinker) take the same path without a popup.
// SCOPE (engine bytes, 0x4CC5CF..0x4CC5E3): action_airdrop applies zone of control ONLY to a non-combat unit
// (weapon offense 0: colony pods, formers, probes, crawlers -> #NONCOMDROP), and the engine's zoc_sea 0x5C8BA0 lets
// an unseen non-pact unit exert it in single player unless the unit carries VFLAG_INVISIBLE. Every neighbour of
// the target is adjacent to the hidden stack, so a NON-COMBAT drop onto it is refused on all eight squares. The
// diversion is in practice a COMBAT-unit feature, which is how the user describes it (2026-10-30). Since the
// human-mover zone-of-control rule (owner 2026-12-06, "zone of control" below) an unseen CLOAKED stack exerts none on
// a human's non-combat drop either, so such a drop is diverted too; an unseen stack that is merely out of sight
// (fog of war) still exerts it on every neighbour. A HUMAN's drop that no neighbour takes ends in L1 (bit 11; see the
// wrapper): the empty target's own refusal (NONCOMDROP / AIRDEFENSES), or the drop spent and the stack revealed --
// never the base game's #DROPUNIT. An AI's ends in #DROPUNIT, as in 1.0.x.
constexpr uintptr_t kVA_ActionAirdrop = 0x004CC360;
constexpr uintptr_t kVA_Popp          = 0x0048C0A0;   // popp(filename, label, a3, pcx, fn): a script popup with a picture
constexpr uintptr_t kVA_BaseAt        = 0x004E3A50;   // base_at(x, y): base id or -1
constexpr uintptr_t kVA_DropRange     = 0x00500320;   // drop_range(faction): the engine's airdrop limit (orbital insertion /
                                                      // Space Elevator -> unlimited, else Rules->max_airdrop_rng_wo_orbital_insert)
constexpr uintptr_t kVA_AirdropRule   = 0x00949740;   // Rules->max_airdrop_rng_wo_orbital_insert, the finite limit drop_range reads
const BYTE kAirdropPrologue[6] = { 0x55, 0x8B, 0xEC, 0x83, 0xEC, 0x1C };   // push ebp ; mov ebp,esp ; sub esp,0x1C
constexpr uintptr_t kVA_GameState     = 0x009A64C0;
constexpr uint32_t  kStateOmniscient  = 0x80;         // STATE_OMNISCIENT_VIEW: the player sees every unit
const char kAirdropFile[]     = "uimod_airdrop";
constexpr uintptr_t kVA_VehAttackFlags = 0x0093E904;  // bit 0 = local interactive pass, bit 1 = execute
constexpr int kVehState = 0x04, kVehMoves = 0x28;
constexpr uintptr_t kVA_VehSkip        = 0x005C1D20;
const char kAirdropLabel[]    = "DROPDIVERTED";
const char kAirdropText[]     = "Our unit was diverted by a cloaked defender occupying the drop zone!";
const char kAirdropLabelFog[] = "DROPDIVERTEDFOG";    // the defender was merely out of sight (fog of war)
const char kAirdropTextFog[]  = "Our unit was diverted by an unseen defender occupying the drop zone!";
// no square next to it could take the unit either (owner 2026-12-06, L1): the drop is spent where the unit stands
const char kAirdropAbortLabel[]    = "DROPABORTED";
const char kAirdropAbortText[]     = "Drop aborted: a cloaked defender holds the drop zone, and no site next to it was clear!";
const char kAirdropAbortLabelFog[] = "DROPABORTEDFOG";
const char kAirdropAbortTextFog[]  = "Drop aborted: an unseen defender holds the drop zone, and no site next to it was clear!";
constexpr uint32_t kStateMadeAirdrop = 0x20;          // VSTATE_MADE_AIRDROP: this unit has dropped this turn
using FAirdrop = int(__cdecl*)(int veh, int tx, int ty, int flags);
using FPopp    = int(__cdecl*)(const char* file, const char* label, int a3, const char* pcx, void* fn);
using FBaseAt  = int(__cdecl*)(int x, int y);
FAirdrop g_airdropNext = nullptr;

bool HasPact(int f, int other)   // Factions[f].diplo_status[other] & DIPLO_PACT
{
    return f >= 0 && f < 8 && other >= 0 && other < 8 &&
           (*reinterpret_cast<const uint32_t*>(At(kVA_Factions) + f * kFactionSize + kFactionDiplo + other * 4) & 1) != 0;
}

// The engine's tile distance, as action_airdrop computes it (0x4CC388..): (|dx| + |dy|) >> 1, |dx| folded past
// MapHalfX on a round map.
int MapRange(int x1, int y1, int x2, int y2)
{
    int dx = x1 > x2 ? x1 - x2 : x2 - x1;
    const int dy = y1 > y2 ? y1 - y2 : y2 - y1;
    if ((Rd<uint32_t>(kVA_MapToggleFlat) & 1) == 0 && dx > Rd<int>(kVA_MapHalfX)) dx = Rd<int>(kVA_MapAreaX) - dx;
    return (dx + dy) >> 1;
}

// The diverted square is adjacent to a target that was within range, so it may be ONE tile past the limit; the
// engine must not refuse it for that (user 2026-10-30). drop_range's finite limit is raised by one around the call
// (its unlimited branches -- orbital insertion, the Space Elevator -- are unaffected) and put back exactly. The
// executing call runs modal UI (capture, combat and goody popups) and pumps the network, so the restore is a
// destructor: it runs on any C++ unwind out of that call, not only on the normal return.
struct RangeWaiver
{
    int* rule; int old;
    RangeWaiver() : rule(reinterpret_cast<int*>(At(kVA_AirdropRule))), old(*rule) { *rule = old + 1; }
    ~RangeWaiver() { *rule = old; }
};
bool IsCombatUnit(int veh);                                         // below, with the zone-of-control helpers
int  EmptyDropRefusal(int veh, int tx, int ty, int f, int* base);
void ShowDropRefusal(int refusal, int base, int f);
int AirdropWithRangeWaiver(int veh, int x, int y, int flags)
{
    RangeWaiver w;
    return g_airdropNext(veh, x, y, flags);
}
// The target's units bit (MAP +8, bit 1: veh_who's and Thinker's MAP::veh_who's whole test) hidden for one call, so
// the engine judges the square as if empty; put back by a destructor, as RangeWaiver is.
struct UnitsBitHidden
{
    BYTE* sq; bool had;
    explicit UnitsBitHidden(BYTE* s) : sq(s), had(s != nullptr && (s[8] & 2) != 0) { if (had) sq[8] &= ~2; }
    ~UnitsBitHidden() { if (had) sq[8] |= 2; }
};

// Every unit of the stack is one the faction has NO current sight of: its sight bit (Veh +0x27, maintained by the
// engine's spot_all on every move and masked back to the tile's observers) is clear on each, and none is the
// faction's own. This is the per-unit truth of "could not see"; the tile's own byte (MAP +4) is only "ever
// explored" (set-only, copied by map trades) and would miss a tile seen once and now out of sight.
bool UnseenStack(int id, int f)
{
    const int n = Rd<int>(kVA_VehCount);
    if (id < 0 || id >= n) return false;
    int top = id, guard = 0;                      // to the stack top first, as HiddenStack does (veh_at: ANY unit on the tile)
    for (int p = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev); p >= 0 && p < n && guard++ < 4096;
         p = *reinterpret_cast<int16_t*>(Veh(p) + kVehPrev))
        top = p;
    int count = 0;
    guard = 0;
    for (int i = top; i >= 0 && i < n && guard++ < 4096; i = *reinterpret_cast<int16_t*>(Veh(i) + kVehNext)) {
        const BYTE* v = Veh(i);
        if (v[kVehFaction] == f || ((v[kVehVisibility] >> f) & 1)) return false;
        ++count;
    }
    return count > 0;
}

int WrapMapX(int x)
{
    if ((Rd<uint32_t>(kVA_MapToggleFlat) & 1) == 0) {
        const int w = Rd<int>(kVA_MapAreaX);
        if (x < 0) x += w; else if (x >= w) x -= w;
    }
    return x;
}

// A square the dropping unit could share (see the header). The engine refuses every drop into the sea (DROPSEA),
// whatever the unit, so ocean is never free.
bool DropTileFree(int f, int x, int y)
{
    const BYTE* sq = MapSq(x, y);
    if (!sq) return false;
    if ((sq[0] & 0xE0) < 0x60) return false;
    const int owner = reinterpret_cast<FTile2>(At(kVA_VehWho))(x, y);
    if (owner >= 0 && owner != f && !HasPact(f, owner)) return false;
    const int base = reinterpret_cast<FBaseAt>(At(kVA_BaseAt))(x, y);
    if (base >= 0) {
        const int bf = At(kVA_Bases)[base * kBaseSize + kBaseFaction];
        if (bf != f && !HasPact(f, bf)) return false;
    }
    return true;
}

bool BuildAirdropFile();
bool g_airdropFileOk = false;

// flags: bit 0 = interactive (the engine's refusals pop their message), bit 1 = execute (without it the call is a
// CHECK: every refusal still applies, 1 = allowed, nothing moves -- in a network game the local peer checks with
// flags 1, then every peer executes the broadcast with flags 2; single player passes 3). The wrapper therefore
// probes each candidate with flags & ~3 (silent, no execution), runs the first allowed one with the real flags,
// and reveals the stack ONLY on an executing call, so every peer reveals it at the same moment. No diversion unless
// the TARGET itself would have passed the engine's own pre-unit refusals (range, then sea, then units): the target
// must be land and within drop_range of the unit, so an out-of-range or ocean square with a hidden stack still
// says "out of range" / "sea" and reveals nothing. The diverted square is then never refused for range (one tile
// past the limit is allowed: AirdropWithRangeWaiver); a square the engine refuses for any other reason (air
// defences, a zone of control for a non-combat unit, ...) is skipped silently and the next one is tried.
// EXTENDED (user 2026-10-30) to any defender the dropping faction could not SEE: a human faction's drop onto a
// stack none of whose units it currently sees (fog of war; UnseenStack, the omniscient view excepted) is diverted
// the same way, with its own wording; the discovery then comes from the dropped unit's normal vision plus the
// same spot_stack. AI factions keep the cloaked rule only: they have no fog of war in the base game, so extending
// it would turn their refused drops into successful ones.
// ACCEPTED NETWORK RESIDUAL (audit 2026-10-30): the sight bits are kept in step by the replayed moves and the
// engine's synch_bit traffic, but a peer whose copy still differs at the instant of the flags-2 execute runs the
// original (#DROPUNIT, nothing dropped) while the actor's unit has moved -- a desync the base game's own
// visibility traffic can already produce. Noted, not guarded.
int __cdecl WrapActionAirdrop(int veh, int tx, int ty, int flags)
{
    if (AirdropActive() && veh >= 0 && veh < Rd<int>(kVA_VehCount)) {
        const int f = VehFaction(veh);
        const BYTE* tsq = MapSq(tx, ty);
        const int tgt = reinterpret_cast<FTile2>(At(kVA_VehAt))(tx, ty);
        const int owner = reinterpret_cast<FTile2>(At(kVA_VehWho))(tx, ty);
        const bool blocked = owner >= 0 && owner != f && !HasPact(f, owner);         // the engine's DROPUNIT condition
        const bool cloaked = tgt >= 0 && HiddenStack(tgt, f);
        const bool fogged  = f > 0 && f < 8 && IsHuman(f) && tgt >= 0 && UnseenStack(tgt, f) &&
                             (Rd<uint32_t>(kVA_GameState) & kStateOmniscient) == 0;
        if (f > 0 && f < 8 && tsq && (tsq[0] & 0xE0) >= 0x60 && blocked && (cloaked || fogged)) {
            const int vx = *reinterpret_cast<const int16_t*>(Veh(veh) + kVehX);
            const int vy = *reinterpret_cast<const int16_t*>(Veh(veh) + kVehY);
            const bool inRange = MapRange(vx, vy, tx, ty) <= reinterpret_cast<FVeh1>(At(kVA_DropRange))(f);
            // L1 (owner 2026-12-06/07/11; bit 11, nested under bit 4: AirdropFallbackActive): a HUMAN's drop (an AI's
            // is the engine's, as in 1.0.x) onto a land target that is not a base (the engine decides there: its
            // treaty question is modal). BEFORE any diversion the engine is asked silently, with the target's units
            // bit hidden for that one PURE check (flags 0: no UI, no write, no random draw), whether an EMPTY target
            // would take this drop. The bit is back, and VehAttackFlags as the engine's own entry leaves it, before
            // anything else: no message is ever shown while the bit is hidden (a modal pumps the network and redraws).
            //  - no: the refusal the empty square gets (owner 2026-12-11: no diversion then), named by our port of the
            //    engine's next checks (EmptyDropRefusal: NONCOMDROP, or AIRDEFENSES with the base's name) and shown by
            //    the engine's own ticker, text and picture, on the acting player's machine on its interactive pass --
            //    single player and network alike; nothing is spent, and the order is never sent (a network check pass
            //    returns 0, so no peer runs it).
            //  - yes: the diversion below; if no neighbour takes the unit, the drop is spent where the unit stands, as a
            //    drop spends it (VSTATE_MADE_AIRDROP; a non-combat unit's turn ends), the stack is revealed and its
            //    square redrawn, with LV's popup. The check pass returns 1, so a network game sends the order and every
            //    peer's execute reaches this same branch on the same squares. (A refusal our port cannot name -- a port
            //    mismatch -- is treated as a yes: never silent.)
            const bool l1 = inRange && IsHuman(f) && (*reinterpret_cast<const uint32_t*>(tsq + 8) & 1) == 0 &&
                            AirdropFallbackActive();
            if (l1) {
                BYTE* sq = MapSq(tx, ty);
                int empty;
                { UnitsBitHidden h(sq); empty = g_airdropNext(veh, tx, ty, flags & ~3); }
                *reinterpret_cast<int*>(At(kVA_VehAttackFlags)) = flags;     // as the engine's own entry leaves it
                int base = -1;
                const int refusal = empty == 0 ? EmptyDropRefusal(veh, tx, ty, f, &base) : 0;
                if (refusal != 0) {
                    if ((flags & 1) && f == Rd<int>(kVA_CurrentPlayer)) ShowDropRefusal(refusal, base, f);
                    return 0;
                }
            }
            for (int d = 0; inRange && d < 8; ++d) {
                const int ax = WrapMapX(tx + Rd<int>(kVA_DirDX + d * 4));
                const int ay = ty + Rd<int>(kVA_DirDY + d * 4);
                if (!DropTileFree(f, ax, ay)) continue;
                if (AirdropWithRangeWaiver(veh, ax, ay, flags & ~3) == 0) continue;   // silent probe: the engine's own rules
                const int r = AirdropWithRangeWaiver(veh, ax, ay, flags);
                if (r != 0 && (flags & 2)) Stat(f, aivisstats::kAirdropDivert);   // the executing call only
                if (r != 0 && (flags & 2)) {
                    const int now = reinterpret_cast<FTile2>(At(kVA_VehAt))(tx, ty);   // re-resolved: the drop may have killed units
                    if (now >= 0 && VehFaction(now) != f) reinterpret_cast<FSpot>(At(kVA_SpotStack))(now, f);
                }
                // the popup on the EXECUTING call (single player passes 3; a network game executes with 2 after its
                // check with 1, and a peer move in between could change the square) -- the acting player's machine only
                if (r != 0 && (flags & 2) && f == Rd<int>(kVA_CurrentPlayer)) {
                    if (!g_airdropFileOk) g_airdropFileOk = BuildAirdropFile();
                    if (g_airdropFileOk) {
                        const bool alien = (At(kVA_MFactionFlags)[f * kMFactionSize] & 0x80) != 0;
                        reinterpret_cast<FPopp>(At(kVA_Popp))(kAirdropFile, cloaked ? kAirdropLabel : kAirdropLabelFog, 0,
                                                              alien ? "al_drop_sm.pcx" : "airdp_sm.pcx", nullptr);
                    }
                }
                return r;
            }
            // L1, no square next to the target took the human's unit: spent (see above)
            if (l1) {
                if (flags & 2) {
                    *reinterpret_cast<uint32_t*>(Veh(veh) + kVehState) |= kStateMadeAirdrop;
                    if (!IsCombatUnit(veh)) reinterpret_cast<FVeh1>(At(kVA_VehSkip))(veh);
                    reinterpret_cast<FSpot>(At(kVA_SpotStack))(tgt, f);
                    reinterpret_cast<void(__cdecl*)(int, int, int)>(At(kVA_DrawTile))(tx, ty, 2);
                    if (f == Rd<int>(kVA_CurrentPlayer)) {
                        if (!g_airdropFileOk) g_airdropFileOk = BuildAirdropFile();
                        if (g_airdropFileOk) {
                            const bool alien = (At(kVA_MFactionFlags)[f * kMFactionSize] & 0x80) != 0;
                            reinterpret_cast<FPopp>(At(kVA_Popp))(kAirdropFile, cloaked ? kAirdropAbortLabel : kAirdropAbortLabelFog,
                                                                  0, alien ? "al_drop_sm.pcx" : "airdp_sm.pcx", nullptr);
                        }
                    }
                }
                // as the engine's own entry leaves it -- written AFTER the popup, which is modal and pumps messages
                *reinterpret_cast<int*>(At(kVA_VehAttackFlags)) = flags;
                return 1;
            }
        }
    }
    return g_airdropNext(veh, tx, ty, flags);
}

// uimod_airdrop.txt: the one popup label, in the script-file format popp() reads.
bool BuildAirdropFile()
{
    char path[MAX_PATH];
    FILE* fp = nullptr;
    if (!GameFilePath("uimod_airdrop.txt", path, sizeof path) || fopen_s(&fp, path, "wb") != 0 || !fp) return false;
    char block[1280];
    _snprintf_s(block, sizeof block, _TRUNCATE,
                "; generated by uimod.dll (Longevity Mod) -- rewritten at every start, safe to delete\r\n\r\n"
                "#%s\r\n#xs 440\r\n#caption Operations Director\r\n%s\r\n\r\n"
                "#%s\r\n#xs 440\r\n#caption Operations Director\r\n%s\r\n\r\n"
                "#%s\r\n#xs 440\r\n#caption Operations Director\r\n%s\r\n\r\n"
                "#%s\r\n#xs 440\r\n#caption Operations Director\r\n%s\r\n\r\n",
                kAirdropLabel, kAirdropText, kAirdropLabelFog, kAirdropTextFog,
                kAirdropAbortLabel, kAirdropAbortText, kAirdropAbortLabelFog, kAirdropAbortTextFog);
    const size_t n = strlen(block);
    const bool ok = fwrite(block, 1, n, fp) == n;
    fclose(fp);
    return ok;
}

// ===================================================================================================================
// 1.0.1 -- four groups specified in work\briefs\cloak-filter-1.0.1-spec.md (the measurements, the audits and every
// address live there; the history and the reasons in cloak-filter-1.0.1-design.md). Each group has an ENGINE half
// (installed here, never under Thinker). Fixes 2, 3 and 4 have a THINKER half (thinkeraivis.cpp, the pinned build),
// sharing the code below: under Thinker fix 1 is not installed and Thinker's own reveal decides (owner 2026-11-24); fixes 2
// and 3 stood down under Thinker 5.6.1 (owner 2026-12-03) and are back on the pinned 5.6.2 on PR 18's design (owner
// 2026-12-23).
//   fix 1  a real combat reveals a hidden attacker's stack to the defending faction (bit 5)
//   fix 2  the bombard redirect's scan skips stacks the firer has not detected (bits 6 AI, 7 human)
//   fix 3  the redirect's counter-battery duel is repaired: fair, non-interactive, else blocked (bit 8)
//   fix 4  #HASTY before a human's hasty Long Range Fire duel; DUELHASTY for the redirect's duel on one machine (the
//          DUELHASTY half rides fix 3's duel, so it is asked only without Thinker)
// ===================================================================================================================

constexpr uintptr_t kVA_CurrentVehID   = 0x009A64DC;  // the unit battle_fight_2's tail treats as the attacker
constexpr uintptr_t kVA_RoadRate       = 0x00949738;  // Rules->move_rate_roads
constexpr uintptr_t kVA_ScriptFile     = 0x00691B0C;  // the script file name the engine passes to popp
constexpr uintptr_t kVA_VehSpeed       = 0x005C1540;  // veh_speed(veh, a2)
constexpr uintptr_t kVA_CanArty        = 0x005C0DB0;  // can_arty(unit, allow_sea): Thinker write_jumps it to its port
constexpr uintptr_t kVA_BattleFight    = 0x00506A60;
constexpr uintptr_t kVA_ParseSays      = 0x00625EC0;  // parse_says(slot, text, -1, -1)
constexpr uintptr_t kVA_ParseNum       = 0x00625E30;  // parse_num(slot, value)
constexpr uint32_t kStateNoHaste = 0x1000, kStateUsedNerveGas = 0x80000, kStateHasMoved = 0x4;
constexpr uint32_t kDiploPact = 0x1, kDiploTreaty = 0x2, kDiploTruce = 0x4, kDiploVendetta = 0x10;
const int kTableOffsetX[25] = { 0, 1, 2, 1, 0, -1, -2, -1, 0, 2, 2, -2, -2, 1, 3, 3, 1, -1, -3, -3, -1, 4, -4, 0, 0 };
const int kTableOffsetY[25] = { 0, -1, 0, 1, 2, 1, 0, -1, -2, -2, 2, 2, -2, -3, -1, 1, 3, 3, 1, -1, -3, 0, 0, 4, -4 };
using FFight5   = int(__cdecl*)(int veh, int offset, int a3, int a4, int a5);
using FVehSpeed = int(__cdecl*)(int veh, int a2);
using FCanArty  = int(__cdecl*)(int unit, int allowSea);
using FSays     = void(__cdecl*)(int slot, const char* text, int a3, int a4);
using FNum      = void(__cdecl*)(int slot, int value);

inline bool ByteB(int r) { return (r & 0xFF) != 0; }   // a bool return may leave junk in the rest of eax
const char* UnitName(int unit) { return reinterpret_cast<const char*>(At(kVA_Units) + unit * kUnitSize); }

// ---- fix 1: the combat reveal (bit 5, parent-gated) ----------------------------------------------------------------
// Called at the point where battle_fight_2's two branches split -- every EXECUTED combat passes it, never an
// odds-only, check-only or cancelled one (spec fix 1). The engine marks the attacker for the defender only while the
// LOCAL player watches the battle, so an AI hit by another AI's hidden unit stayed blind and machines disagreed.
// Single player: when the filter's own rule calls the attacker's stack hidden from the defender (the cloak setting
// on), every unit of it is marked (as the engine's spot_stack would; HiddenStack reads every unit's bit).
// Network game (review 2026-11-15, M1): the seen bit feeds rules every machine must agree on (the filter, the bombard
// scan skip, ZOC), so bit 5 is carried whenever the group is installed and EVERY machine first makes the engine's own
// render-gated write itself -- the attacker marked for the defender, as the watching machine already does -- and then,
// with the host's cloak setting on, the whole hidden stack. Every machine ends with the same bits.
void __cdecl CombatReveal(int atk, int def)
{
    const bool net = Rd<int>(kVA_MultiplayerActive) != 0;
    if (!NewRuleActive(kNetBitReveal, g_local != 0, g_revealOk)) return;
    const int n = Rd<int>(kVA_VehCount);
    if (atk < 0 || atk >= n || def < 0 || def >= 8 || VehFaction(atk) == def) return;
    const bool hidden = HiddenStack(atk, def);                             // BEFORE the mark below (it reads that bit)
    if (net) Veh(atk)[kVehVisibility] |= static_cast<BYTE>(1u << def);   // what the watching machine writes anyway
    // the whole stack only with the cloak rule on -- in a network game the rule as LAST BROADCAST (host) / received
    // (client), never the host's live checkbox, so every machine marks the same units even after a mid-turn toggle
    if (net && !(g_coreOk && NetBitInForce(kNetBitAiVis)))
        return;
    if (!hidden) return;
    int top = atk, guard = 0;
    for (int p = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev); p >= 0 && p < n && guard++ < 4096;
         p = *reinterpret_cast<int16_t*>(Veh(p) + kVehPrev))
        top = p;
    guard = 0;
    for (int i = top; i >= 0 && i < n && guard++ < 4096; i = *reinterpret_cast<int16_t*>(Veh(i) + kVehNext))
        Veh(i)[kVehVisibility] |= static_cast<BYTE>(1u << def);
}

void* g_revealResume = nullptr;   // 0x5084AE: the untouched jne

// 0x5084A8 `mov eax,[ebp+0x18] ; cmp eax,1` (6 bytes) -> here. [ebp+8] = attacker id, [ebp-0xC] = defending faction.
void __declspec(naked) StubCombatReveal()
{
    __asm {
        pushad
        pushfd
        push dword ptr [ebp - 0x0C]
        push dword ptr [ebp + 0x08]
        call CombatReveal
        add  esp, 8
        popfd
        popad
        mov  eax, dword ptr [ebp + 0x18]
        cmp  eax, 1
        jmp  dword ptr [g_revealResume]
    }
}

// ---- fix 2: the bombard scan skips undetected stacks (bits 6 AI, 7 human) -----------------------------------------
// action_destroy's redirect scan asks stack_check(stack, 15, owner) per neighbour tile; answering "none here" for a
// stack the FIRER has not detected keeps the scan going, so an undetected stack neither takes the shot nor blocks the
// bombardment. AI firers: the cloak setting (parent); human firers: always (the human leaks are closed regardless of
// the setting, user D2); natives: the cloak half is vanilla. The non-war skip below (bit 8) applies to every firer.
bool DuelActive();
bool MutualWar(int f, int g);

bool DuelSafe(int veh, int tx, int ty);

// The stack cannot take the shot, so the scan passes it by as if it were not there (user 2026-11-15: a player must
// never be left with a bombardment that silently does nothing -- the next eligible stack is considered, and with none
// left the bombardment lands). A stack takes the shot only when BOTH hold:
//  - it holds artillery the scan counts that is at war with the firer: stack_check type 15 (0x5B9A72) counts a unit
//    only when `owner < 0 || its faction == owner` (owner = whose_territory at 0x4CABD6 -> a3: -1 on unowned land, or
//    where the firer has no commlink with the owner) and can_arty(unit, 1) holds -- so a peaceful owner's artillery
//    is passed by even beside an unrelated at-war unit (audit 2026-11-15);
//  - the duel against it would be fair (DuelSafe: the firer can bombard, the square is not a base, and EVERY unit on
//    it, artillery or not, is mutually at war with the firer -- the engine picks the defender, so a friendly unit on
//    the square could be the one attacked). Everything DuelRun would BLOCK is passed by here instead; its BLOCK stays
//    as the safety net (a record that no longer matches).
// can_arty is the engine's own predicate (Thinker write_jumps it to its port, which its own stack_check type 15 calls).
bool DuelIneligible(int id, int actor, int owner)
{
    const int n = Rd<int>(kVA_VehCount);
    const int f = VehFaction(actor);
    int top = id, guard = 0;
    for (int p = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev); p >= 0 && p < n && guard++ < 4096;
         p = *reinterpret_cast<int16_t*>(Veh(p) + kVehPrev))
        top = p;
    guard = 0;
    bool answers = false;
    for (int i = top; i >= 0 && i < n && guard++ < 4096 && !answers; i = *reinterpret_cast<int16_t*>(Veh(i) + kVehNext)) {
        const int g = VehFaction(i);
        if (owner >= 0 && g != owner) continue;                       // not counted by type 15
        if (!MutualWar(f, g)) continue;
        const int unit = *reinterpret_cast<const int16_t*>(Veh(i) + kVehUnit);
        if (unit >= 0 && ByteB(reinterpret_cast<FCanArty>(At(kVA_CanArty))(unit, 1))) answers = true;
    }
    if (!answers) return true;   // nothing counted at war (or nothing counted at all: stack_check would answer 0 too)
    return !DuelSafe(actor, *reinterpret_cast<const int16_t*>(Veh(id) + kVehX), *reinterpret_cast<const int16_t*>(Veh(id) + kVehY));
}

// -1: the scan sees the stack; else why it is passed by (an aivisstats::Kind: the caller counts it, see BombardScan).
int BombardSkip(int stack, int actor, int owner)
{
    const int n = Rd<int>(kVA_VehCount);
    if (actor < 0 || actor >= n || stack < 0 || stack >= n) return -1;
    const int f = VehFaction(actor);
    // With the duel repaired (bit 8), a stack that cannot take the shot (DuelIneligible: no counted artillery at war
    // with the firer, or no fair duel against it -- a friendly unit of any kind on it, a base square, a firer that
    // cannot bombard) is passed by: the scan goes on, and with no stack left the bombardment lands (user 2026-11-15).
    // Runs only through the scan's own hook, so it relies on the duel group requiring the scan group
    // (InstallArtilleryGroups, and InstallThinkerArtilleryGroups under Thinker): never decouple them.
    if (DuelActive() && DuelIneligible(stack, actor, owner)) return aivisstats::kBombIneligible;
    // The hidden-stack half reads seen bits, so it may run only where every machine holds the same ones (review
    // 2026-11-15):
    //  - AI firers (bit 6): an AI's own discoveries (BumpCheck) run in the replicated order_veh, and the combat reveal
    //    writes the defender's bit on every machine -- ours (bit 5), or under Thinker Thinker's own with fix 3's
    //    flags: BombAiInstalled() in single player, BombAiNetInstalled() in a network game (A1, ruled on: the same gate);
    //  - human firers (bit 7): single machine only. A human's bump discovery (order_veh 0x595206..0x595219 ->
    //    spot_stack 0x5B58E0, a local or-write at 0x5B5A40, no message) sets the bit on the mover's machine alone,
    //    and the 0x2413 bombard then runs on every machine: one would duel, the others land the shot. A network game
    //    keeps 1.0.0's scan for humans (bit 7 is still advertised; a network peer ignores it).
    const bool on = IsFilteredAi(f) ? BombAiActive()
                  : (f > 0 && f < 8 && IsHuman(f)) ? (Rd<int>(kVA_MultiplayerActive) == 0 &&
                                                      NewRuleActive(kNetBitBombHuman, true, g_bombardOk))
                  : false;
    if (!(on && VehFaction(stack) != f && HiddenStack(stack, f))) return -1;
    return IsFilteredAi(f) ? aivisstats::kBombAiHidden : aivisstats::kBombHumanHidden;
}

// The scan's stack_check, through `next` (the engine's): a stack the scan must not see answers 0.
// Counted only when the skip changed the answer -- `next` would have answered nonzero (a stack with no counted
// artillery is passed by in vanilla too). `next` is a pure read (a walk of the stack and can_arty; owner 2026-11-27,
// option A), so asking it on the skipped path changes nothing.
int BombardScan(int stack, int type, int a3, int a4, int a5, int actor, FStackCk next)
{
    const int skip = BombardSkip(stack, actor, a3);  // a3 = the territory owner the scan passes (type 15's filter)
    const int game = next(stack, type, a3, a4, a5);
    if (skip >= 0 && game != 0) Stat(VehFaction(actor), skip);
    NetSyncBombard(actor, stack, skip, game);         // a network game's decision line (netsync.cpp; observation only)
    return skip < 0 ? game : 0;
}

// Under Thinker (5.6.1 on) the scan is Thinker's own loop: stack_fix(veh_at(px, py)), then its allow_defend_arty
// (inlined). The skip runs on stack_fix's answer instead (thinkeraivis.cpp BombDefendT, design: matikij's PR 18): 1 =
// the scan passes this stack by (the stub answers -1, which Thinker's own `js` takes to the next tile). Thinker's own
// rule is not re-asked (no copy of allow_defend_arty): a stack passed by is counted with its reason, whatever Thinker
// would have answered, and the network line names the firer, the stack and the reason.
int BombardPass(int stack, int actor, int owner)
{
    // the reason in the Thinker scan's own columns (passed_*: every stack passed by, not a changed answer)
    const int why = BombardSkip(stack, actor, owner);
    const int skip = why == aivisstats::kBombAiHidden    ? aivisstats::kBombPassAiHidden
                   : why == aivisstats::kBombHumanHidden ? aivisstats::kBombPassHumanHidden
                   : why == aivisstats::kBombIneligible  ? aivisstats::kBombPassUnfit
                   : why;
    if (skip >= 0) Stat(VehFaction(actor), skip);
    NetSyncBombardThinker(actor, stack, skip);        // a network game's decision line (netsync.cpp; observation only)
    return skip >= 0 ? 1 : 0;
}

int __cdecl BombardStackCheck(int stack, int type, int a3, int a4, int a5, int actor)
{
    return BombardScan(stack, type, a3, a4, a5, actor, reinterpret_cast<FStackCk>(At(kVA_StackCheck)));
}

// 0x4CACC2 `call stack_check` -> here; action_destroy's [ebp+8] (never written in it) is the firer.
void __declspec(naked) StubBombardStackCheck()
{
    __asm {
        push dword ptr [ebp + 0x08]
        push dword ptr [esp + 0x18]
        push dword ptr [esp + 0x18]
        push dword ptr [esp + 0x18]
        push dword ptr [esp + 0x18]
        push dword ptr [esp + 0x18]
        call BombardStackCheck
        add  esp, 0x18
        ret
    }
}

// ---- fix 3: the repaired counter-battery duel (bit 8, always on) ---------------------------------------------------
bool DuelActive() { return NewRuleActive(kNetBitDuel, true, g_duelOk); }

struct DuelRec { int veh, unit, faction, x, y; BYTE moves; };
DuelRec g_duel = { -1, 0, 0, 0, 0, 0 };
int g_askHasty = 0;          // fix 4: 1 = a marked Long Range Fire call, 2 = the redirect's duel on one machine
int g_askTx = -1, g_askTy = -1;   // fix 4: the marked fight's target square (-1: unknown -> no question)
int g_duelDeclined = 0;      // fix 4: the redirect's DUELHASTY was answered "Await preparations and lose the turn"

void DuelRecord(int veh)
{
    g_duel.veh = -1;
    if (veh < 0 || veh >= Rd<int>(kVA_VehCount)) return;
    const BYTE* v = Veh(veh);
    g_duel = { veh, *reinterpret_cast<const int16_t*>(v + kVehUnit), v[kVehFaction],
               *reinterpret_cast<const int16_t*>(v + kVehX), *reinterpret_cast<const int16_t*>(v + kVehY), v[kVehMoves] };
}

bool DuelRecordMatches(int veh)
{
    if (g_duel.veh != veh || veh < 0 || veh >= Rd<int>(kVA_VehCount)) return false;
    const BYTE* v = Veh(veh);
    return g_duel.unit == *reinterpret_cast<const int16_t*>(v + kVehUnit) && g_duel.faction == v[kVehFaction] &&
           g_duel.x == *reinterpret_cast<const int16_t*>(v + kVehX) && g_duel.y == *reinterpret_cast<const int16_t*>(v + kVehY);
}

// f and g are at war in both directions, with no truce / treaty / pact either way; natives are at war with everyone.
bool MutualWar(int f, int g)
{
    if (f == g) return false;
    if (f == 0 || g == 0) return true;
    if (f < 0 || f >= 8 || g < 0 || g >= 8) return false;
    const uint32_t a = *reinterpret_cast<const uint32_t*>(At(kVA_Factions) + f * kFactionSize + kFactionDiplo + g * 4);
    const uint32_t b = *reinterpret_cast<const uint32_t*>(At(kVA_Factions) + g * kFactionSize + kFactionDiplo + f * 4);
    const uint32_t peace = kDiploPact | kDiploTreaty | kDiploTruce;
    return (a & kDiploVendetta) && (b & kDiploVendetta) && !(a & peace) && !(b & peace);
}

// The duel is fought only when the firer can bombard, the square is not a base, and EVERY unit on it is foreign and
// mutually at war with the firer (a pact partner sharing the square, or a treaty, would otherwise be attacked with no
// question asked: act_of_aggression / SURPRISE). Pure: no engine call with side effects, no RNG.
bool DuelSafe(int veh, int tx, int ty)
{
    const int n = Rd<int>(kVA_VehCount);
    if (veh < 0 || veh >= n) return false;
    const BYTE* v = Veh(veh);
    const int unit = *reinterpret_cast<const int16_t*>(v + kVehUnit);
    if (unit < 0 || !ByteB(reinterpret_cast<FCanArty>(At(kVA_CanArty))(unit, 1))) return false;
    const BYTE* sq = MapSq(tx, ty);
    if (!sq || (*reinterpret_cast<const uint32_t*>(sq + 8) & 1) != 0) return false;        // a base square
    const int f = v[kVehFaction];
    int top = reinterpret_cast<FTile2>(At(kVA_VehAt))(tx, ty);
    if (top < 0 || top >= n) return false;
    int guard = 0;
    for (int p = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev); p >= 0 && p < n && guard++ < 4096;
         p = *reinterpret_cast<int16_t*>(Veh(p) + kVehPrev))
        top = p;
    int count = 0;
    guard = 0;
    for (int i = top; i >= 0 && i < n && guard++ < 4096; i = *reinterpret_cast<int16_t*>(Veh(i) + kVehNext)) {
        if (!MutualWar(f, VehFaction(i))) return false;
        ++count;
    }
    return count > 0;
}

// The redirect's combat call: the engine's 0x4CACFD (WrapBombardDuel), or under Thinker its action_destroy's one
// mod_battle_fight call (thinkeraivis.cpp WrapDuelFightT, design: matikij's PR 18). `next` is the original battle_fight
// / mod_battle_fight; VehAttackFlags reads its saved value again afterwards (the engine's stale one; Thinker 5.6.1 on
// never writes it in action_destroy, owner's step 1 finding A2).
// `t` is null for the engine's half. Under Thinker it carries what differs there:
//  - the target: Thinker's scan walks TableRange[clamp(artillery_max_rng, 1, MaxTableRange)] of its own 289-entry
//    offsets (path.h, generated into thinker_pin.h), so the offset is read in those tables and bounded by that count;
//    the engine's half keeps the engine's 25 entries;
//  - no moves record: 5.6.1 runs veh_skip after the scan, so the firer's moves are its own at the call, and the
//    record / restore that undid the old entry veh_skip yields to Thinker's move (owner 2026-12-23, A3);
//  - a BLOCK (and a declined DUELHASTY) spends the firer's moves with Thinker's own veh_skip (t->vehSkip: nothing has
//    spent them yet) and marks it HAS_MOVED, or Thinker's veh_wake hands a skipped human unit its moves back
//    (activate_skipped_units, its default).
struct DuelThinker { const int* tableX; const int* tableY; int count; FVeh1 vehSkip; };

void DuelNotice(int f);   // below, with the duel's script file
// A BLOCK (or a declined duel) under Thinker: the firer's moves are spent and it is marked moved, as Thinker's own path
// past the scan would have done (its veh_skip), so Thinker's veh_wake cannot refund them. HAS_MOVED is set for every
// firer, an AI's included, and on a declined duel too: the engine half sets it on neither (there the engine's own
// veh_skip after the call decides the state).
void DuelSpendT(int veh, const DuelThinker* t)
{
    if (!t || veh < 0 || veh >= Rd<int>(kVA_VehCount)) return;
    if (t->vehSkip) t->vehSkip(veh);
    *reinterpret_cast<uint32_t*>(Veh(veh) + kVehState) |= kStateHasMoved;
}

int DuelRun(int veh, int offset, int a3, int a4, int a5, FFight5 next, const DuelThinker* t = nullptr)
{
    const int n = Rd<int>(kVA_VehCount);
    const int count = t ? t->count : 25;
    if (veh < 0 || veh >= n || offset <= 0 || offset >= count) {         // repair active: a fair duel or BLOCK, never vanilla's
        if (veh >= 0 && veh < n) {
            DuelSpendT(veh, t);
            Stat(VehFaction(veh), aivisstats::kDuelBlocked);
        }
        return 0;
    }
    BYTE* v = Veh(veh);
    const int tx = WrapMapX(*reinterpret_cast<const int16_t*>(v + kVehX) + (t ? t->tableX : kTableOffsetX)[offset]);
    const int ty = *reinterpret_cast<const int16_t*>(v + kVehY) + (t ? t->tableY : kTableOffsetY)[offset];
    if (!DuelSafe(veh, tx, ty) || (!t && !DuelRecordMatches(veh))) {       // BLOCK: no shot, no terrain damage
        g_duel.veh = -1;
        DuelSpendT(veh, t);
        Stat(v[kVehFaction], aivisstats::kDuelBlocked);
        return 0;
    }
    const int savedFlags = Rd<int>(kVA_VehAttackFlags);
    const int savedIn = g_aivisInDuel, savedAsk = g_askHasty, savedTx = g_askTx, savedTy = g_askTy;
    const int f = v[kVehFaction];
    *reinterpret_cast<int*>(At(kVA_VehAttackFlags)) = 2;                     // execute, non-interactive (as 0x536893)
    if (!t) v[kVehMoves] = g_duel.moves;                                     // a direct duel's moves: undo the entry veh_skip
    *reinterpret_cast<uint32_t*>(v + kVehState) &= ~kStateUsedNerveGas;      // no stale "used nerve gas"
    *reinterpret_cast<int*>(At(kVA_CurrentVehID)) = veh;                     // the tail's attacker (as order_veh does)
    g_aivisInDuel = 1;
    // fix 4: on one machine only, the human firer is asked DUELHASTY if the duel would be hasty (the stub decides)
    g_askHasty = (g_askOk && Rd<int>(kVA_MultiplayerActive) == 0 && f > 0 && f < 8 && IsHuman(f) &&
                  f == Rd<int>(kVA_CurrentPlayer)) ? 2 : 0;
    g_askTx = tx; g_askTy = ty;
    g_duelDeclined = 0;
    DuelNotice(f);                                                           // a real duel, never a BLOCK
    const int r = next(veh, offset, a3, a4, a5);
    g_askHasty = savedAsk;
    g_askTx = savedTx; g_askTy = savedTy;
    g_aivisInDuel = savedIn;
    *reinterpret_cast<int*>(At(kVA_VehAttackFlags)) = savedFlags;
    g_duel.veh = -1;
    Stat(f, g_duelDeclined ? aivisstats::kDuelDeclined : aivisstats::kDuelFought);
    if (g_duelDeclined) {                                                    // "lose the turn": nothing happened yet
        g_duelDeclined = 0;
        if (t) DuelSpendT(veh, t);
        else if (veh < Rd<int>(kVA_VehCount)) reinterpret_cast<FVeh1>(At(kVA_VehSkip))(veh);
    }
    return r;
}

int __cdecl WrapDestroySkip(int veh)
{
    DuelRecord(veh);
    return reinterpret_cast<FVeh1>(At(kVA_VehSkip))(veh);
}

int __cdecl WrapBombardDuel(int veh, int offset, int a3, int a4, int a5)
{
    const FFight5 next = reinterpret_cast<FFight5>(At(kVA_BattleFight));
    if (!DuelActive()) return next(veh, offset, a3, a4, a5);
    return DuelRun(veh, offset, a3, a4, a5, next);
}

void* g_ngSingle = nullptr;   // 0x5071BD: single player -> the nerve-gas block
void* g_ngNet    = nullptr;   // 0x5071B0: network -> its flags & 1 test
void* g_ngJoin   = nullptr;   // 0x5073BC: the join (with 0x80000 cleared: no gas, no prompt, no synch_veh)

// 0x5071A7 `mov eax,[MultiplayerActive] ; test eax,eax ; je 0x5071BD` (9 bytes) -> here.
void __declspec(naked) StubNerveGate()
{
    __asm {
        cmp  dword ptr [g_aivisInDuel], 0
        jne  in_duel
        mov  eax, dword ptr ds:[0x0093F660]
        test eax, eax
        jnz  net
        jmp  dword ptr [g_ngSingle]
    net:
        jmp  dword ptr [g_ngNet]
    in_duel:
        jmp  dword ptr [g_ngJoin]
    }
}

// ---- fix 4: #HASTY / DUELHASTY ------------------------------------------------------------------------------------
const char kDuelFile[]  = "uimod_duel";
const char kDuelLabel[] = "DUELHASTY";
const char kDuelNotice[] = "DUELFIRE";               // the ticker line when the bombard turns into a duel
constexpr uintptr_t kVA_NetMsg    = 0x00805338;      // the NetMessage ticker above the HUD (NetMsg_pop_2 passes it)
constexpr uintptr_t kVA_NetMsgPop = 0x0047A890;      // NetMsg_pop(this, label, delay_ms, a4, a5): thiscall, RET 0x10
constexpr uintptr_t kVA_DefFile   = 0x009B8AA8;      // BasePop's default script name, char[13]: NetMsg_pop reads its label
                                                     // from this file (Popup_start 0x47A968); its last argument is unused
constexpr uintptr_t kVA_SetDefFile = 0x006043D0;     // BasePop_set_def_file(name): 0, or 3 when longer than 12 chars
bool g_duelFileOk = false;

// The firer's own machine (display only: nothing every peer must agree on) learns why its bombardment became a duel,
// in the base game's bottom-of-screen ticker, as "Artillery bombardment failed." is told (#ARTYBOMBFAILED, 5000 ms).
// The ticker always reads the default script file, so ours is made the default for this one call and the previous
// name put back at once (the popup loads its text in Popup_start, inside the call).
void DuelNotice(int f)
{
    if (!g_duelFileOk || f <= 0 || f >= 8 || f != Rd<int>(kVA_CurrentPlayer) || !IsHuman(f)) return;
    using FSet = int(__cdecl*)(const char* name);
    using FPop = int(__fastcall*)(void* self, int edx, const char* label, int delayMs, int a4, const char* a5);
    char saved[16] = {};
    memcpy(saved, reinterpret_cast<const char*>(At(kVA_DefFile)), 13);
    if (reinterpret_cast<FSet>(At(kVA_SetDefFile))(kDuelFile) != 0) return;
    reinterpret_cast<FPop>(At(kVA_NetMsgPop))(At(kVA_NetMsg), 0, kDuelNotice, 5000, 0, nullptr);
    reinterpret_cast<FSet>(At(kVA_SetDefFile))(saved);
}

bool BuildDuelFile()
{
    char path[MAX_PATH];
    FILE* fp = nullptr;
    if (!GameFilePath("uimod_duel.txt", path, sizeof path) || fopen_s(&fp, path, "wb") != 0 || !fp) return false;
    const char block[] =
        "; generated by uimod.dll (Longevity Mod) -- rewritten at every start, safe to delete\r\n\r\n"
        "#DUELHASTY\r\n#xs 440\r\n#caption Operations Director\r\n"
        "Enemy artillery is returning fire! A $UNITTYPE1 near the target has\r\n"
        "opened a counter-battery duel, but our $UNITTYPE0 unit is not ready.\r\n"
        "It would fight at only $NUM0/$NUM1 strength.\r\n\r\n"
        "Order the assault.\r\n"
        "Await preparations and lose the turn.\r\n\r\n"
        "#DUELFIRE\r\n#xs 440\r\n#caption Operations Director\r\n"
        "Enemy artillery is returning fire!\r\n\r\n";
    const size_t n = sizeof block - 1;
    const bool ok = fwrite(block, 1, n, fp) == n;
    fclose(fp);
    return ok;
}

// The marked fight's target square, computed as the fight computes it: battle_fight (0x506A60) adds the attacker's
// square and the offset's entry in the engine's own tables -- TableOffset (289 entries, radius 8) when its table flag
// is set, else BaseOffset (9) -- and Thinker's mod_battle_fight does the same with its copies of those tables, equal
// to the engine's entry for entry (test_artillery_101_exec.py). -1 when the offset is outside its table.
constexpr uintptr_t kVA_TableOffsetX = 0x0066EFBC, kVA_TableOffsetY = 0x0066F440;
constexpr uintptr_t kVA_BaseOffsetX = 0x0066EF50, kVA_BaseOffsetY = 0x0066EF74;
constexpr int kTableOffsetCount = 289, kBaseOffsetCount = 9;
bool BytesAt(uintptr_t va, const char* hex);   // below, with the install helpers
bool AskTablesOk()   // battle_fight's four loads name exactly these tables
{
    return BytesAt(0x506A70, "8B 14 BD BC EF 66 00") && BytesAt(0x506A79, "8B 14 BD 50 EF 66 00") &&
           BytesAt(0x506AB8, "8B 14 BD 40 F4 66 00") && BytesAt(0x506AC1, "8B 14 BD 74 EF 66 00");
}
void AskTargetSet(int veh, int offset, int table)
{
    g_askTx = g_askTy = -1;
    if (veh < 0 || veh >= Rd<int>(kVA_VehCount) || offset < 0 || offset >= (table ? kTableOffsetCount : kBaseOffsetCount))
        return;
    const uintptr_t xs = table ? kVA_TableOffsetX : kVA_BaseOffsetX, ys = table ? kVA_TableOffsetY : kVA_BaseOffsetY;
    g_askTx = WrapMapX(*reinterpret_cast<const int16_t*>(Veh(veh) + kVehX) + Rd<int>(xs + offset * 4));
    g_askTy = *reinterpret_cast<const int16_t*>(Veh(veh) + kVehY) + Rd<int>(ys + offset * 4);
}

// The #134 visibility rule (hasty-561, owner 2026-12-06): the question may appear only if it tells the firer nothing
// it cannot see. Any failure: no question, the shot goes ahead as before. Read at ask time on this machine:
//   the target square is known (map value), has no base, is explored by f (its sight bit, or PFLAG_MAP_REVEALED);
//   its stack, re-read now (stack_fix(veh_at)), has f's sight bit on EVERY unit (walked from the top: in a network
//   game stack_fix re-sorts stacks, so the head alone is not enough);
//   the unit the map draws there (pick_top_veh) is of the battle's defender's unit type, and that type can bombard.
// (The battle's defender VEHICLE is not in Thinker's pinned frame; its unit type is. The question can reveal no more
// than that type, so the type is what is compared.)
constexpr uintptr_t kVA_PickTopVeh = 0x005593E0;   // pick_top_veh(veh): the stack member the map draws
constexpr uint32_t  kPflagMapRevealed = 0x200;
bool AskTargetVisible(int f, int defUnit)
{
    const int tx = g_askTx, ty = g_askTy;
    const BYTE* sq = tx >= 0 ? MapSq(tx, ty) : nullptr;
    if (!sq) return false;
    if ((*reinterpret_cast<const uint32_t*>(sq + 8) & 1) != 0) return false;                     // a base
    const bool explored = ((sq[4] >> f) & 1) != 0 ||
        (*reinterpret_cast<const uint32_t*>(At(kVA_Factions) + f * kFactionSize) & kPflagMapRevealed) != 0;
    if (!explored) return false;
    const int n = Rd<int>(kVA_VehCount);
    const int tgt = reinterpret_cast<FVeh1>(At(kVA_StackFix))(reinterpret_cast<FTile2>(At(kVA_VehAt))(tx, ty));
    if (tgt < 0 || tgt >= n) return false;
    int top = tgt, guard = 0;
    for (int p = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev); p >= 0 && p < n && guard++ < 4096;
         p = *reinterpret_cast<int16_t*>(Veh(top) + kVehPrev))
        top = p;
    guard = 0;
    for (int i = top; i >= 0; i = *reinterpret_cast<int16_t*>(Veh(i) + kVehNext)) {
        if (i >= n || guard++ >= 4096) return false;
        if (((Veh(i)[kVehVisibility] >> f) & 1) == 0) return false;
    }
    const int drawn = reinterpret_cast<FVeh1>(At(kVA_PickTopVeh))(tgt);
    if (drawn < 0 || drawn >= n || *reinterpret_cast<const int16_t*>(Veh(drawn) + kVehUnit) != defUnit) return false;
    return ByteB(reinterpret_cast<FCanArty>(At(kVA_CanArty))(defUnit, 1));
}

// The ask, shared by both halves. 1 = cancel ("Await preparations"), 0 = go on. One-shot: the mark is consumed at the
// first non-odds pass, so the fight itself and any nested battle never ask. The haste block's own gates decide
// whether the penalty WILL apply (a duel: combat_type 3; state 0x1000 clear; not natives; unit not 0xF / 0x8; moves
// left below the road rate). #HASTY's first answer ("Order the assault.") returns 0, the second 1 -- order_veh
// cancels on nonzero (0x595B8A); BADIDEA runs the other way, do not copy it.
int AskHastyCore(int atk, int f, int local, int ctype, int movesLeft, int defUnit)
{
    const int ask = g_askHasty;
    g_askHasty = 0;
    if (!ask) return 0;
    const int flags = Rd<int>(kVA_VehAttackFlags);
    if (ask == 1 && !(flags & 1)) return 0;                         // interactive pass only: SP 3, network check pass 1
    if (ask == 2 && Rd<int>(kVA_MultiplayerActive) != 0) return 0;  // the redirect asks on one machine only
    if (atk < 0 || atk >= Rd<int>(kVA_VehCount) || f <= 0 || f >= 8 || f != local || !IsHuman(f)) return 0;
    if (ctype != 3) return 0;                                       // a duel, not a bombardment
    const BYTE* v = Veh(atk);
    const int unit = *reinterpret_cast<const int16_t*>(v + kVehUnit);
    // 0x1000 (no haste): battle_fight_2 clears it on EVERY pass that reaches its haste block (0x5073EF: set, or not
    // executing -> 0x5074F4 `and ch,0xEF`), so in a network game the flags-1 check pass clears it and the execute pass
    // applies the penalty anyway: only single player may skip the question for it (Thinker's mod_battle_fight_2 too)
    if ((Rd<int>(kVA_MultiplayerActive) == 0 && (*reinterpret_cast<const uint32_t*>(v + kVehState) & kStateNoHaste)) ||
        unit == 0xF || unit == 0x8 || unit < 0) return 0;
    const int road = Rd<int>(kVA_RoadRate);
    if (movesLeft >= road) return 0;                                // no penalty: no question
    if (defUnit < 0 || defUnit >= 0x200 || !AskTargetVisible(f, defUnit)) return 0;   // #134: nothing it cannot see
    const char* file;
    const char* label;
    if (ask == 2) {
        if (!g_duelFileOk) g_duelFileOk = BuildDuelFile();
        if (!g_duelFileOk) return 0;                                // no file: fight unasked
        file = kDuelFile; label = kDuelLabel;
    } else {
        file = Rd<const char*>(kVA_ScriptFile); label = "HASTY";
    }
    reinterpret_cast<FSays>(At(kVA_ParseSays))(0, UnitName(unit), -1, -1);
    if (ask == 2) reinterpret_cast<FSays>(At(kVA_ParseSays))(1, UnitName(defUnit), -1, -1);
    reinterpret_cast<FNum>(At(kVA_ParseNum))(0, movesLeft);
    reinterpret_cast<FNum>(At(kVA_ParseNum))(1, road);
    const int saved = Rd<int>(kVA_VehAttackFlags);                  // a modal popup may pump network messages
    const int r = reinterpret_cast<FPopp>(At(kVA_Popp))(file, label, 0, "bad_sm.pcx", nullptr);
    *reinterpret_cast<int*>(At(kVA_VehAttackFlags)) = saved;
    Stat(f, r == 0 ? aivisstats::kHastyAssault : aivisstats::kHastyAwait);
    if (r == 0) return 0;
    if (ask == 2) g_duelDeclined = 1;
    return 1;
}

// Engine: [ebp+8] attacker id, [ebp-0x10] attacker faction, [ebp+0x18] combat_type, [ebp-0x24] moves left,
// esi = defender unit * 0x34.
int __cdecl AskHastyEngine(int atk, int f, int ctype, int movesLeft, int defUnitOff)
{
    return AskHastyCore(atk, f, Rd<int>(kVA_CurrentPlayer), ctype, movesLeft,
                        defUnitOff >= 0 && defUnitOff % kUnitSize == 0 ? defUnitOff / kUnitSize : -1);
}

int __cdecl WrapArtyFight(int veh, int offset, int a3, int a4, int a5)
{
    const int saved = g_askHasty, savedTx = g_askTx, savedTy = g_askTy;
    g_askHasty = 1;
    AskTargetSet(veh, offset, a3);                       // a3: battle_fight's table flag
    const int r = reinterpret_cast<FFight5>(At(kVA_BattleFight))(veh, offset, a3, a4, a5);
    g_askHasty = saved;
    g_askTx = savedTx; g_askTy = savedTy;
    return r;
}

void* g_askResume = nullptr;   // 0x5070CE
void* g_askCancel = nullptr;   // 0x507E72: pop edi ; pop esi ; mov eax,1 ; pop ebx ; mov esp,ebp ; pop ebp ; ret

// 0x5070C6 `mov ecx,[ebp-0x10] ; mov edx,1` (8 bytes) -> here. eax (attacker unit*52), esi (defender unit*52) and
// edi are live; ebx / ecx / edx / flags are free. The cancel leaves esp exactly as at the site.
void __declspec(naked) StubPreAttack()
{
    __asm {
        push eax
        push esi
        push dword ptr [ebp - 0x24]
        push dword ptr [ebp + 0x18]
        push dword ptr [ebp - 0x10]
        push dword ptr [ebp + 0x08]
        call AskHastyEngine
        add  esp, 0x14
        mov  ebx, eax
        pop  eax
        test ebx, ebx
        jnz  cancel
        mov  ecx, dword ptr [ebp - 0x10]
        mov  edx, 1
        jmp  dword ptr [g_askResume]
    cancel:
        jmp  dword ptr [g_askCancel]
    }
}

void InstallArtilleryGroups();   // below, after the shared install helpers

// ---- installation ---------------------------------------------------------------------------------

bool IsCallTo(uintptr_t site, uintptr_t target)
{
    const BYTE* p = At(site);
    if (p[0] != 0xE8) return false;
    int32_t rel; memcpy(&rel, p + 1, 4);
    return reinterpret_cast<uintptr_t>(p) + 5 + rel == reinterpret_cast<uintptr_t>(At(target));
}

template <size_t N> bool CheckSites(const uint32_t (&sites)[N], uintptr_t target)
{
    for (uint32_t s : sites)
        if (!IsCallTo(s, target)) return false;
    return true;
}

// Under Thinker two core hosts are Thinker's by design: enemy_veh's enemy_move call (0x579362) is its write_call to
// mod_enemy_move, and order_veh's entry is its write_jump. Both must then point INTO thinker.dll (anything else is a
// third patch); thinkeraivis.cpp takes them over there.
bool InThinker(uintptr_t a)
{
    uintptr_t lo, hi;
    return ThinkerRange(&lo, &hi) && a >= lo && a < hi;
}

bool TransfersIntoThinker(uintptr_t site, BYTE opcode)   // E8 call / E9 jmp with a rel32 into thinker.dll
{
    const BYTE* p = At(site);
    if (p[0] != opcode) return false;
    int32_t rel; memcpy(&rel, p + 1, 4);
    return InThinker(reinterpret_cast<uintptr_t>(p) + 5 + rel);
}

void Retarget(uintptr_t site, void* fn)
{
    BYTE* p = At(site);
    const int32_t rel = static_cast<int32_t>(reinterpret_cast<uintptr_t>(fn) -
                                             (reinterpret_cast<uintptr_t>(p) + 5));
    DWORD old;
    VirtualProtect(p, 5, PAGE_EXECUTE_READWRITE, &old);
    memcpy(p + 1, &rel, 4);
    VirtualProtect(p, 5, old, &old);
    FlushInstructionCache(GetCurrentProcess(), p, 5);
}

template <size_t N> void RetargetAll(const uint32_t (&sites)[N], void* fn)
{
    for (uint32_t s : sites) Retarget(s, fn);
}

// Both detoured entries open with the same position-independent 9 bytes:
//   55 / 8B EC / 64 A1 00 00 00 00   push ebp ; mov ebp,esp ; mov eax,fs:[0]
const BYTE kSehPrologue[9] = { 0x55, 0x8B, 0xEC, 0x64, 0xA1, 0x00, 0x00, 0x00, 0x00 };

bool HasSehPrologue(uintptr_t va) { return memcmp(At(va), kSehPrologue, sizeof kSehPrologue) == 0; }

// Entry detour: trampoline = the 9 prologue bytes + jmp back; entry = jmp hook (+4 int3 pad).
void* DetourEntry(uintptr_t va, void* hook)
{
    BYTE* fn = At(va);
    BYTE* tramp = static_cast<BYTE*>(VirtualAlloc(nullptr, 32, MEM_COMMIT | MEM_RESERVE,
                                                  PAGE_EXECUTE_READWRITE));
    if (!tramp) return nullptr;
    memcpy(tramp, kSehPrologue, sizeof kSehPrologue);
    tramp[9] = 0xE9;
    const int32_t back = static_cast<int32_t>((fn + 9) - (tramp + 9 + 5));
    memcpy(tramp + 10, &back, 4);

    DWORD old;
    VirtualProtect(fn, 9, PAGE_EXECUTE_READWRITE, &old);
    fn[0] = 0xE9;
    const int32_t fwd = static_cast<int32_t>(static_cast<BYTE*>(hook) - (fn + 5));
    memcpy(fn + 1, &fwd, 4);
    memset(fn + 5, 0xCC, 4);
    VirtualProtect(fn, 9, old, &old);
    FlushInstructionCache(GetCurrentProcess(), fn, 9);
    return tramp;
}

bool WriteCode(BYTE* p, const void* bytes, size_t n)
{
    DWORD old;
    if (!VirtualProtect(p, n, PAGE_EXECUTE_READWRITE, &old)) return false;
    memcpy(p, bytes, n);
    VirtualProtect(p, n, old, &old);
    FlushInstructionCache(GetCurrentProcess(), p, n);
    return true;
}

// Entry detour over `n` position-independent prologue bytes (checked by the caller): trampoline = those bytes +
// jmp back; entry = jmp hook, the rest of the prologue nop-filled.
void* DetourEntryBytes(uintptr_t va, size_t n, void* hook)
{
    BYTE* fn = At(va);
    BYTE* tramp = static_cast<BYTE*>(VirtualAlloc(nullptr, 32, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE));
    if (!tramp) return nullptr;
    memcpy(tramp, fn, n);
    tramp[n] = 0xE9;
    const int32_t back = static_cast<int32_t>((fn + n) - (tramp + n + 5));
    memcpy(tramp + n + 1, &back, 4);
    FlushInstructionCache(GetCurrentProcess(), tramp, n + 5);
    BYTE patch[16];
    memset(patch, 0x90, sizeof patch);
    patch[0] = 0xE9;
    const int32_t fwd = static_cast<int32_t>(static_cast<BYTE*>(hook) - (fn + 5));
    memcpy(patch + 1, &fwd, 4);
    if (!WriteCode(fn, patch, n)) return nullptr;
    return tramp;
}

// 6-byte site -> `jmp stub ; nop`.
void DetourSite6(uintptr_t va, void* stub)
{
    BYTE* p = At(va);
    DWORD old;
    VirtualProtect(p, 6, PAGE_EXECUTE_READWRITE, &old);
    p[0] = 0xE9;
    const int32_t rel = static_cast<int32_t>(static_cast<BYTE*>(stub) - (p + 5));
    memcpy(p + 1, &rel, 4);
    p[5] = 0x90;
    VirtualProtect(p, 6, old, &old);
    FlushInstructionCache(GetCurrentProcess(), p, 6);
}

// E8 rel32 re-point that reports a failed write (the 1.0.1 groups set their Ok flag only when every site is written).
bool RetargetOk(uintptr_t site, void* fn)
{
    const int32_t rel = static_cast<int32_t>(reinterpret_cast<uintptr_t>(fn) - (reinterpret_cast<uintptr_t>(At(site)) + 5));
    return WriteCode(At(site) + 1, &rel, 4);
}

// n-byte site -> `jmp stub` + NOP fill (5 <= n <= 16; the caller checked the bytes).
bool DetourSiteN(uintptr_t va, size_t n, void* stub)
{
    if (n < 5 || n > 16) return false;
    BYTE patch[16];
    memset(patch, 0x90, sizeof patch);
    patch[0] = 0xE9;
    const int32_t rel = static_cast<int32_t>(static_cast<BYTE*>(stub) - (At(va) + 5));
    memcpy(patch + 1, &rel, 4);
    return WriteCode(At(va), patch, n);
}

bool BytesAt(uintptr_t va, const char* hex)   // "8B 45 18 ..." against the live image
{
    const BYTE* p = At(va);
    auto nib = [](char c) -> int {
        return c >= '0' && c <= '9' ? c - '0' : c >= 'A' && c <= 'F' ? c - 'A' + 10 : c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1;
    };
    for (size_t i = 0;; ++i) {
        while (*hex == ' ') ++hex;
        if (!hex[0]) return true;
        const int hi = nib(hex[0]), lo = hex[1] ? nib(hex[1]) : -1;
        if (hi < 0 || lo < 0) return false;
        if (p[i] != static_cast<BYTE>(hi * 16 + lo)) return false;
        hex += 2;
    }
}

// The four 1.0.1 groups' ENGINE halves (cloak-filter-1.0.1-spec.md). Never under Thinker: there the engine's
// battle_fight_2 / action_destroy / action_arty are dead code; thinkeraivis.cpp installs the Thinker halves of fixes 2, 3
// and 4 (5.6.2), and fix 1 is Thinker's own.
void InstallArtilleryGroups()
{
    char s[640];
    // fix 1: the reveal at battle_fight_2's branch split
    {
        const bool ok = BytesAt(0x5084A8, "8B 45 18 83 F8 01 0F 85 9C 06 00 00") && BytesAt(0x5083D9, "8B 75 F4") &&
                        BytesAt(0x506B7B, "89 7D FC") && BytesAt(0x506D2B, "89 55 F4") && BytesAt(0x5087F7, "8B 4D F4") &&
                        BytesAt(0x508B92, "8B 45 FC B2 01 8B CE") && BytesAt(0x506AF0, "55 8B EC 81 EC 38 01 00 00");
        if (ok) {
            g_revealResume = At(0x5084AE);
            g_revealOk = DetourSiteN(0x5084A8, 6, &StubCombatReveal);
        }
        if (g_revealOk) UimodDbg("[uimod] aivis: combat reveal installed (a real combat marks a hidden attacker's stack for the defender, on every machine)\n");
        else UimodLog("[uimod] aivis: battle_fight_2 branch-split byte check FAILED -> combat reveal off\n");
    }
    // fix 2: the bombard scan's stack_check
    {
        const bool ok = IsCallTo(0x4CACC2, kVA_StackCheck) && BytesAt(0x4CACB7, "8B 4D E4 6A FF 6A FF 51 6A 0F 50") &&
                        BytesAt(0x4CACF2, "8B 45 08") && BytesAt(0x4CAA50, "55 8B EC 83 EC 1C 8B 45 08");
        if (ok) g_bombardOk = RetargetOk(0x4CACC2, &StubBombardStackCheck);
        if (g_bombardOk) UimodDbg("[uimod] aivis: bombard scan skips undetected stacks (AI: the cloak setting; humans: always)\n");
        else UimodLog("[uimod] aivis: action_destroy scan byte check FAILED -> the bombard scan still sees undetected stacks\n");
    }
    // fix 3: the repaired duel (entry veh_skip, the redirect's combat call, the nerve gate)
    {
        const bool ok = BytesAt(0x4CAA50, "55 8B EC 83 EC 1C 8B 45 08") && IsCallTo(0x4CAA7C, kVA_VehSkip) &&
                        IsCallTo(0x4CACFD, kVA_BattleFight) &&
                        BytesAt(0x4CACEF, "8B 55 EC 8B 45 08 6A 00 6A 01 6A 01 52 50") &&
                        BytesAt(0x5071A7, "A1 60 F6 93 00 85 C0 74 0D") &&
                        BytesAt(0x5071B0, "F6 05 04 E9 93 00 01 0F 84 FF 01 00 00") &&
                        BytesAt(0x5073BC, "F6 05 04 E9 93 00 02") && BytesAt(0x5C1D39, "88 04 95 50 28 95 00");
        if (ok) {
            g_ngSingle = At(0x5071BD); g_ngNet = At(0x5071B0); g_ngJoin = At(0x5073BC);
            // the duel needs the scan skip (else a human could duel a stack it never saw); the record and the nerve
            // gate first, the combat call -- the only active part -- last, so a failed write leaves nothing half-active
            g_duelOk = g_bombardOk && RetargetOk(0x4CAA7C, &WrapDestroySkip) &&
                       DetourSiteN(0x5071A7, 9, &StubNerveGate) && RetargetOk(0x4CACFD, &WrapBombardDuel);
            if (!g_duelOk) UimodLog(g_bombardOk ? "[uimod] aivis: bombard duel: a code WRITE failed after the byte checks passed\n"
                                                : "[uimod] aivis: bombard duel off: it needs the bombard-scan group, which is off\n");
        }
        if (g_duelOk) UimodDbg("[uimod] aivis: bombard counter-battery duel repaired (fair, no questions, at war and off-base only; else no effect)\n");
        else UimodLog(ok ? "[uimod] aivis: the bombard duel stays as in the base game (see the line above)\n"
                         : "[uimod] aivis: action_destroy / nerve-gas byte check FAILED -> the bombard duel stays as in the base game\n");
    }
    // fix 4: #HASTY before a human's hasty Long Range Fire duel (+ DUELHASTY for the redirect, through fix 3)
    {
        const bool ok = BytesAt(0x4CD268, "C7 05 04 E9 93 00 03 00 00 00") && IsCallTo(0x4CD272, kVA_BattleFight) &&
                        BytesAt(0x4CD2A3, "C7 05 04 E9 93 00 01 00 00 00") && IsCallTo(0x4CD2AD, kVA_BattleFight) &&
                        BytesAt(0x4CD090, "55 8B EC 8B 45 08") && IsCallTo(0x506ADE, 0x506AF0) &&
                        BytesAt(0x5070C6, "8B 4D F0 BA 01 00 00 00") && BytesAt(0x50700F, "0F 85 B1 00 00 00") &&
                        BytesAt(0x507E72, "5F 5E B8 01 00 00 00 5B 8B E5 5D C3") &&
                        BytesAt(0x50834C, "5F 5E B8 01 00 00 00 5B 8B E5 5D C3") &&
                        BytesAt(0x5070DB, "80 B8 92 B8 9A 00 0B") && BytesAt(0x5070E4, "80 BE 92 B8 9A 00 0C") &&
                        BytesAt(0x507121, "74 0F") &&
                        IsCallTo(0x595B82, kVA_Popp) && BytesAt(0x595B8A, "85 C0 0F 85") &&
                        BytesAt(0x595B6E, "A1 0C 1B 69 00") && BytesAt(0x595B75, "68 40 FE 68 00") &&
                        BytesAt(0x595B7C, "68 4C FE 68 00") && BytesAt(0x68FE4C, "48 41 53 54 59 00") &&
                        BytesAt(0x68FE40, "62 61 64 5F 73 6D 2E 70 63 78 00") &&
                        AskTablesOk();
        if (ok) {
            g_askResume = At(0x5070CE);
            g_askCancel = At(0x507E72);
            // the marks first (a mark nobody consumes is reset by its own wrapper), the ask stub last
            g_askOk = RetargetOk(0x4CD272, &WrapArtyFight) && RetargetOk(0x4CD2AD, &WrapArtyFight) &&
                      DetourSiteN(0x5070C6, 8, &StubPreAttack);
            if (!g_askOk) UimodLog("[uimod] aivis: hasty ask: a code WRITE failed after the byte checks passed\n");
        }
        if (g_askOk || g_duelOk) g_duelFileOk = BuildDuelFile();   // DUELHASTY + the DUELFIRE ticker
        if (g_askOk && g_duelOk && g_duelFileOk)        // all well: the summary below says so to a player
            UimodDbg("[uimod] aivis: Long Range Fire asks #HASTY before a hasty artillery duel; DUELHASTY for the bombard's duel\n");
        else
            UimodLog(!g_askOk ? "[uimod] aivis: action_arty / battle_fight_2 check FAILED -> no hasty question for Long Range Fire\n"
                     : !g_duelOk ? "[uimod] aivis: Long Range Fire asks #HASTY before a hasty artillery duel (no DUELHASTY: the duel repair is off)\n"
                     : "[uimod] aivis: Long Range Fire asks #HASTY; uimod_duel.txt could not be written -> the bombard's hasty duel is fought unasked\n");
    }
    _snprintf_s(s, sizeof s, _TRUNCATE, "[uimod] aivis: 1.0.1 engine groups: reveal %s, bombard scan %s, duel %s, hasty ask %s\n",
                g_revealOk ? "on" : "OFF", g_bombardOk ? "on" : "OFF", g_duelOk ? "on" : "OFF", g_askOk ? "on" : "OFF");
    UimodLog(s);
}

// ---- zone of control: the hidden-unit exemptions (THE RULES, user 2026-10-30 and owner 2026-12-06) ------------------
// zoc_any / zoc_veh / zoc_sea decide whether faction X faces a zone of control at (x,y) from the eight neighbours.
// zoc_sea tests each unit of a neighbour stack: X's sight bit, else (single player only) any unit without
// VFLAG_INVISIBLE exerts; zoc_any / zoc_veh test only the tile's owner nibble, so even in multiplayer a stack X has
// never seen exerts. A human player's boxed-in unit is refused and SHOWN the blockers (order_veh reveals them); an
// AI's is refused silently and re-plans the same step until its iteration cap (probe 2026-10-30).
// Two rules exempt a unit that is hidden-kind (Cloaking Device, Deep Pressure Hull, scenario-invisible), not yet
// revealed to X, and not on a base tile (a base's garrison always exerts). Never for the natives as X (faction 0 keeps
// the engine's answer: owner 2026-11-27, "maximum compatibility"); once X has seen the unit, it exerts as before.
//   OWNER rule (user 2026-10-30; the AI-perception checkbox / host bit 0): the unit's owner is HUMAN -- X human or AI.
//   MOVER rule (owner 2026-12-06, the Thinker fix ported back; always on, host bit 9): X is HUMAN -- any owner. Before
//     it a player's move between two tiles next to an AI's unseen cloaked unit was refused, and the refusal showed it.
//     Bit 9 is new on purpose: bit 1 (the always-on path fix) is sent by every 1.0.x host, which does NOT apply this
//     rule, so a new client reading bit 1 would allow moves its host refuses.
// Each primitive is entry-detoured: the ORIGINAL answers first, and only a nonzero answer with a rule in force is
// recomputed by the ports below, which repeat the original's tests and add the exemption -- so they can turn a zone
// of control into none, never the reverse, and with neither rule in force the engine's bytes decide alone.
// The Thinker half detours Thinker's own ports (path.cpp zoc_any / _veh / _sea) onto the same adjustment.
// order_veh's reveal after a refused move skips a neighbour stack whose units are ALL exempt for the mover (both
// halves: the engine's spot_loc call here, Thinker's in thinkeraivis.cpp), and the route-finder's own test
// (Path::zoc_path) applies the owner rule to an AI's routes (it already counts only seen units for a human's).
using FZoc = int(__cdecl*)(int x, int y, int f);
FZoc g_zocAnyTramp = nullptr, g_zocVehTramp = nullptr, g_zocSeaTramp = nullptr;
constexpr int kZocOwnerRule = 1, kZocMoverRule = 2;
// kZocStackRule (owner 2026-12-07, F): "hidden" is LV's one stack definition (HiddenStack): a hidden-kind unit, or a
// unit riding a hidden-kind carrier on its square. It rides bit 9 (in force with the mover rule's group): a 1.0.x host
// sends no bit 9, and its owner rule counted each unit's own kind only, so every machine keeps that under such a host.
constexpr int kZocStackRule = 4;

// the mover rule in force: single player always (once installed); a network game per the host's bit 9 (NewRuleActive)
bool HumanZocActive() { return NewRuleActive(kNetBitHumanZoc, true, HumanZocInstalled()); }
// the rules in force for a mover of faction f (0 = neither: the engine's answer stands)
int ZocRules(int f)
{
    if (f <= 0 || f >= 8) return 0;                                    // natives (0): vanilla
    const bool v11 = HumanZocActive();                                 // bit 9: the 1.1 zone-of-control rules
    const int r = (Enabled() ? kZocOwnerRule : 0) | (IsHuman(f) && v11 ? kZocMoverRule : 0);
    return r != 0 && v11 ? r | kZocStackRule : r;
}

inline uint32_t Diplo(int f, int g)
{
    return *reinterpret_cast<const uint32_t*>(At(kVA_Factions) + f * kFactionSize + kFactionDiplo + g * 4);
}
inline bool PactWith(int f, int g) { return (Diplo(f, g) & 1) != 0; }   // DIPLO_PACT
// The stack a zone-of-control rule looks at: its top, and what HiddenStack's cargo test needs.
struct ZocStack { int top, n, x, y; bool ocean, carrier; };
ZocStack ZocStackAt(int x, int y, const BYTE* sq, int k)
{
    ZocStack s{ -1, Rd<int>(kVA_VehCount), x, y, (sq[0] & 0xE0) < 0x60, false };
    if (k < 0 || k >= s.n) return s;
    int guard = 0;
    for (int p = *reinterpret_cast<int16_t*>(Veh(k) + kVehPrev); p >= 0 && p < s.n && guard++ < 4096;
         p = *reinterpret_cast<int16_t*>(Veh(k) + kVehPrev))
        k = p;
    s.top = k;
    s.carrier = StackHasHiddenCarrier(k, s.n);
    return s;
}
// unit i of stack s exerts no zone of control on f under `rules`
bool ZocExempt(int i, int f, int rules, const ZocStack& s)
{
    const BYTE* v = Veh(i);
    if (((v[kVehVisibility] >> f) & 1) != 0) return false;
    const bool hidden = HiddenKind(v) ||
        ((rules & kZocStackRule) != 0 && RidesHiddenTransport(i, s.n, s.x, s.y, s.ocean, s.carrier));
    if (!hidden) return false;
    return ((rules & kZocOwnerRule) && IsHuman(v[kVehFaction])) || (rules & kZocMoverRule) != 0;
}
// every unit standing on (x,y) is exempt for f. Never on a base tile (a base is in plain view, and the stack rule
// never hides a base's garrison -- all three ports agree, audit 2026-10-30); never when the engine's veh_at finds
// nothing (the caller saw the tile's unit bit, so the engine's own answer stands then); never on a broken stack link.
bool StackAllExempt(int x, int y, int f, const BYTE* sq, int rules)
{
    if ((*reinterpret_cast<const uint32_t*>(sq + 8) & 1) != 0) return false;
    const ZocStack s = ZocStackAt(x, y, sq, reinterpret_cast<FTile2>(At(kVA_VehAt))(x, y));
    if (s.top < 0) return false;
    int guard = 0;
    for (int k = s.top; k >= 0; k = *reinterpret_cast<int16_t*>(Veh(k) + kVehNext)) {
        if (k >= s.n || guard++ >= 4096) return false;
        if (!ZocExempt(k, f, rules, s)) return false;
    }
    return true;
}
// the neighbour (x,y)+dir with the engine's x wrap; null when off the map
const BYTE* ZocNeighbour(int x, int y, int d, int* nx, int* ny)
{
    int tx = x + Rd<int>(kVA_DirDX + d * 4);
    const int ty = y + Rd<int>(kVA_DirDY + d * 4);
    if ((Rd<uint32_t>(kVA_MapToggleFlat) & 1) == 0) {
        const int w = Rd<int>(kVA_MapAreaX);
        if (tx < 0) tx += w; else if (tx >= w) tx -= w;
    }
    *nx = tx; *ny = ty;
    return MapSq(tx, ty);
}
inline bool ForeignOwner(int owner, int f) { return owner >= 0 && owner < 8 && owner != f && !PactWith(f, owner); }

int ZocAnyRule(int x, int y, int f, int rules)   // zoc_any: units or a base on the neighbour; first foreign non-pact owner -> owner+1
{
    for (int d = 0; d < 8; ++d) {
        int nx, ny;
        const BYTE* sq = ZocNeighbour(x, y, d, &nx, &ny);
        if (!sq) continue;
        const uint32_t items = *reinterpret_cast<const uint32_t*>(sq + 8);
        if ((items & 3) == 0) continue;
        const int owner = sq[2] & 0xF;
        if (!ForeignOwner(owner, f)) continue;
        if ((items & 2) != 0 && StackAllExempt(nx, ny, f, sq, rules)) continue;
        return owner + 1;
    }
    return 0;
}
int ZocVehRule(int x, int y, int f, int rules)   // zoc_veh: units on the neighbour; the highest foreign non-pact owner+1
{
    int value = 0;
    for (int d = 0; d < 8; ++d) {
        int nx, ny;
        const BYTE* sq = ZocNeighbour(x, y, d, &nx, &ny);
        if (!sq) continue;
        if ((*reinterpret_cast<const uint32_t*>(sq + 8) & 2) == 0) continue;
        const int owner = sq[2] & 0xF;
        if (!ForeignOwner(owner, f)) continue;
        if (StackAllExempt(nx, ny, f, sq, rules)) continue;
        if (owner + 1 > value) value = owner + 1;
    }
    return value;
}
int ZocSeaRule(int x, int y, int f, int rules)   // zoc_sea: neighbours on the same land/sea; per unit: seen, or (single player) not invisible -- and not exempt
{
    const BYTE* here = MapSq(x, y);
    if (!here) return 0;
    const bool ocean = (here[0] & 0xE0) < 0x60;
    const bool mp = Rd<int>(kVA_MultiplayerActive) != 0;
    const int n = Rd<int>(kVA_VehCount);
    for (int d = 0; d < 8; ++d) {
        int nx, ny;
        const BYTE* sq = ZocNeighbour(x, y, d, &nx, &ny);
        if (!sq) continue;
        const uint32_t items = *reinterpret_cast<const uint32_t*>(sq + 8);
        if ((items & 2) == 0) continue;
        const int owner = sq[2] & 0xF;
        if (owner >= 8 || owner == f) continue;
        if (((sq[0] & 0xE0) < 0x60) != ocean) continue;
        if (PactWith(f, owner)) continue;
        const bool baseTile = (items & 1) != 0;          // a base's garrison always exerts (see StackAllExempt)
        const ZocStack s = ZocStackAt(nx, ny, sq, reinterpret_cast<FTile2>(At(kVA_VehAt))(nx, ny));
        int guard = 0;
        for (int k = s.top; k >= 0 && k < n && guard++ < 4096; k = *reinterpret_cast<int16_t*>(Veh(k) + kVehNext)) {
            const BYTE* v = Veh(k);
            if (v[kVehFaction] == f) continue;
            if ((v[kVehVisibility] >> f) & 1) return owner + 1;
            if (!mp && (*reinterpret_cast<const uint16_t*>(v + kVehFlags) & kVflagInvisible) == 0 && (baseTile || !ZocExempt(k, f, rules, s))) return owner + 1;
        }
    }
    return 0;
}
// > 0 while a zone-of-control question is asked a second time about one decision (EmptyDropRefusal): not counted again
int g_zocStatMute = 0;
// `r` = the original's answer; recomputed only when it says ZOC and a rule is in force
int ZocAdjust(int kind, int r, int x, int y, int f)
{
    if (r == 0) return r;
    const int rules = ZocRules(f);
    if (rules == 0) return r;                                           // natives (0), or neither rule in force: vanilla
    const int a = kind == 0 ? ZocAnyRule(x, y, f, rules) : kind == 1 ? ZocVehRule(x, y, f, rules) : ZocSeaRule(x, y, f, rules);
    if (a == 0 && g_zocStatMute == 0) Stat(f, aivisstats::kZoc);   // removed (r was nonzero); another owner still exerts it
    return a;
}
int __cdecl HookZocAny(int x, int y, int f) { return ZocAdjust(0, g_zocAnyTramp(x, y, f), x, y, f); }
int __cdecl HookZocVeh(int x, int y, int f) { return ZocAdjust(1, g_zocVehTramp(x, y, f), x, y, f); }
int __cdecl HookZocSea(int x, int y, int f) { return ZocAdjust(2, g_zocSeaTramp(x, y, f), x, y, f); }

// order_veh's reveal after a refused move (spot_loc on each unseen non-pact stack next to the target): a stack whose
// units are ALL exempt for the mover under the rules in force is left unrevealed -- it exerted no zone of control, so
// revealing it would show the player units the refusal was not about. A stack with one unit that is not exempt (seen,
// or not hidden-kind) is revealed as before: that unit may be the cause. Base tiles: revealed as before.
bool ZocRevealSkips(int x, int y, int f)
{
    const int rules = ZocRules(f);
    if (rules == 0) return false;
    const BYTE* sq = MapSq(x, y);
    if (!sq || (*reinterpret_cast<const uint32_t*>(sq + 8) & 2) == 0) return false;
    return StackAllExempt(x, y, f, sq, rules);
}
using FSpotLoc = void(__cdecl*)(int x, int y, int f);
FSpotLoc g_zocRevealNext = nullptr;   // the engine's spot_loc
bool g_zocRevealOk = false;
void __cdecl WrapZocRevealSpot(int x, int y, int f)
{
    if (!ZocRevealSkips(x, y, f)) g_zocRevealNext(x, y, f);
}

// order_veh's reveal after a FAILED partial move (owner 2026-12-06, R3): a human's land unit with less than a full move
// (or entering fungus) loses the engine's roll (random(cost) >= moves left), lurches back, and spot_loc reveals every
// stack on the target's 8 neighbours -- up to two tiles from the unit, cloaked units included, which adjacency reveals
// only in spot_all's cases (deep radar, a stack of more than one unit, or no commlink). A hidden stack (LV's one
// definition: every unit an unseen hidden-kind unit or the cargo of one), outside a base, is now left unrevealed, but its
// SQUARE is still explored as spot_loc explores it (owner 2026-12-07, A: else the one black square among eight explored
// ones would mark the stack); any other stack is revealed as before. The branch runs on the mover's machine only, on
// its check / interactive pass (the local player, VehAttackFlags & 1), and what it writes -- sight bits and the invisible/lurker flags of the revealed
// units -- is never sent (synch_bit copies the square's bits into that faction's own map copy; the network game then
// synchs only the mover's vehicle), so skipping it changes nothing another machine holds: no net bit.
bool RollRevealSkips(int x, int y, int f)
{
    if (f <= 0 || f >= 8 || !IsHuman(f)) return false;
    const BYTE* sq = MapSq(x, y);
    if (!sq || (*reinterpret_cast<const uint32_t*>(sq + 8) & 2) == 0) return false;
    return StackAllExempt(x, y, f, sq, kZocMoverRule | kZocStackRule);
}
// spot_loc's SQUARE half (0x5B5AD0..0x5B5B92; Thinker 5.6.1's spot_loc does the same): for the local player a square
// it had not explored gets the "newly seen" landmark and the redraw flag (not in the omniscient view, nor with the map
// revealed); then f's explored bit, and synch_bit copies the square into f's own map copy. Its STACK half (spot_stack)
// is what a skip leaves out.
void SpotLocSquare(int x, int y, int f)
{
    BYTE* sq = MapSq(x, y);
    if (!sq || f < 0 || f >= 8) return;
    if (f == Rd<int>(kVA_CurrentPlayer) && ((sq[4] >> f) & 1) == 0 && (Rd<uint32_t>(kVA_GameState) & kStateOmniscient) == 0 &&
        (Rd<uint32_t>(kVA_Factions + f * kFactionSize) & kPflagMapRevealed) == 0) {
        *reinterpret_cast<uint32_t*>(sq + 0xC) |= kLmNewlySeen;
        *reinterpret_cast<uint32_t*>(At(kVA_GameDrawState)) |= 1;
    }
    sq[4] = static_cast<BYTE>(sq[4] | (1 << f));
    reinterpret_cast<void(__cdecl*)(int, int, int)>(At(kVA_SynchBit))(x, y, f);
}
FSpotLoc g_rollRevealNext = nullptr;  // the engine's spot_loc
bool g_rollRevealOk = false;
void __cdecl WrapRollRevealSpot(int x, int y, int f)
{
    if (RollRevealSkips(x, y, f)) SpotLocSquare(x, y, f);
    else g_rollRevealNext(x, y, f);
}

// ---- the air drop's empty-square refusal (owner 2026-12-07, B) ----------------------------------------------------
bool IsCombatUnit(int veh)   // Weapon[Units[unit].weapon].offense_value != 0, the test action_airdrop makes (0x4CC5B6)
{
    const int unit = *reinterpret_cast<const int16_t*>(Veh(veh) + kVehUnit);
    if (unit < 0) return true;
    const int w = At(kVA_Units)[unit * kUnitSize + kUnitWeapon];
    return static_cast<int8_t>(At(kVA_Weapons)[w * kWeaponSize + kWeaponOffense]) != 0;
}
// The refusal action_airdrop gives an EMPTY target after its DROPUNIT test (engine 0x4CC5B6..0x4CC95F; Thinker 5.6.1
// veh_action.cpp action_airdrop), in its order: 1 = NONCOMDROP, a non-combat unit whose target is in zone of control
// (zoc_move); 2 = AIRDEFENSES, the first base in TableOffset's 25 squares of radius 2 of a faction at vendetta with f
// (the engine counts factions 1..7; Thinker 5.6.1 natives' bases too) holding an Aerospace Complex -- built, or its owner
// holding the Cloudbase Academy -- or an air-superiority unit (stack_check(veh_at, 2, PLAN_AIR_SUPERIORITY)); 0 = none.
// (The enemy-base check between the two never applies: L1 leaves a base target to the engine.) Called only after the
// engine's own silent check refused the empty target, so it names a reason and never refuses a square the engine takes.
int EmptyDropRefusal(int veh, int tx, int ty, int f, int* baseOut)
{
    if (!IsCombatUnit(veh)) {
        ++g_zocStatMute;                                   // the silent check already asked (and counted) this question
        const int zoc = reinterpret_cast<int(__cdecl*)(int, int, int)>(At(kVA_ZocMove))(tx, ty, f);
        --g_zocStatMute;
        if (zoc != 0) return 1;
    }
    const int lowest = ThinkerLoaded() ? 0 : 1;
    for (int i = 0; i < 25; ++i) {
        const int px = WrapMapX(tx + Rd<int>(kVA_TableOffsetX + i * 4));
        const int py = ty + Rd<int>(kVA_TableOffsetY + i * 4);
        const BYTE* sq = MapSq(px, py);
        if (!sq || (*reinterpret_cast<const uint32_t*>(sq + 8) & 1) == 0) continue;
        const int owner = sq[2] & 0xF;
        if (owner < lowest || owner >= 8 || owner == f || (Diplo(f, owner) & 0x10) == 0) continue;   // DIPLO_VENDETTA
        const int base = reinterpret_cast<FBaseAt>(At(kVA_BaseAt))(px, py);
        if (base < 0) continue;
        const int proj = Rd<int>(kVA_SecretProjects + kSpCloudbase * 4);
        const bool complex = (At(kVA_Bases)[base * kBaseSize + kBaseFacilities + kFacAerospace / 8] & (1 << (kFacAerospace % 8))) != 0 ||
                             (proj >= 0 && At(kVA_Bases)[proj * kBaseSize + kBaseFaction] == owner);
        const int air = complex ? 0 : reinterpret_cast<int(__cdecl*)(int, int, int, int, int)>(At(kVA_StackCheck))(
            reinterpret_cast<FTile2>(At(kVA_VehAt))(px, py), 2, kPlanAirSuperiority, -1, -1);
        if (complex || air != 0) { *baseOut = base; return 2; }
    }
    return 0;
}
// The engine's own ticker line for that refusal, as action_airdrop shows it (NetMsg_pop, 5000 ms, its picture).
void ShowDropRefusal(int refusal, int base, int f)
{
    const bool alien = (At(kVA_MFactionFlags)[f * kMFactionSize] & 0x80) != 0;
    if (refusal == 2) reinterpret_cast<FSays>(At(kVA_ParseSays))(0, reinterpret_cast<const char*>(At(kVA_Bases) + base * kBaseSize + kBaseName), -1, -1);
    using FPop = int(__fastcall*)(void* self, int edx, const char* label, int delayMs, int a4, const char* pcx);
    reinterpret_cast<FPop>(At(kVA_NetMsgPop))(At(kVA_NetMsg), 0, refusal == 1 ? "NONCOMDROP" : "AIRDEFENSES", -5000, 0,
        refusal == 1 ? (alien ? "al_drop_sm.pcx" : "airdp_sm.pcx") : (alien ? "alair_sm.pcx" : "air_sm.pcx"));
}

// quick_zoc (0x593830; owner 2026-12-06, R4): after a refused move the ZOCMSG tutorial (tutorial messages on, or
// difficulty <= 1 every 4th refusal; single player only -- a network game leaves before it) points the map at the unit
// exerting zone of control on each side. quick_zoc picks, among (x,y)'s 8 neighbours, a square holding a non-pact
// foreign unit on the same land/sea, the one farthest from the other square -- with no sight test, so the pointer could
// land on an unseen cloaked stack the refusal never counted. For a mover under the rules in force, the port below skips
// a neighbour whose stack is all exempt (the same test as the refusal and its reveal); otherwise the engine's answer.
// Port of 0x593830..0x5939FB: BaseOffset neighbours (x wrapped unless the map is flat), units bit, owner < 8 and != f,
// the same ocean flag as (x,y), no DIPLO_PACT, then the engine's vector distance to (ox,oy); ties go to the LATER
// neighbour (>=). The outputs are written only on a pick, as the original does.
int VectorDist(int x1, int y1, int x2, int y2)
{
    int dx = x1 - x2;
    dx = dx < 0 ? -dx : dx;
    if ((Rd<uint32_t>(kVA_MapToggleFlat) & 1) == 0 && dx > Rd<int>(kVA_MapHalfX)) dx = Rd<int>(kVA_MapAreaX) - dx;
    int dy = y1 - y2;
    dy = dy < 0 ? -dy : dy;
    const int hi = dx > dy ? dx : dy, lo = dx < dy ? dx : dy;
    return hi - ((((dx + dy) >> 1) - lo + 1) >> 1);
}
using FQuickZoc = void(__cdecl*)(int x, int y, int f, int ox, int oy, int* px, int* py);
FQuickZoc g_quickZocTramp = nullptr;
bool g_quickZocOk = false;
constexpr BYTE kQuickZocPrologue[6] = { 0x55, 0x8B, 0xEC, 0x83, 0xEC, 0x10 };   // push ebp ; mov ebp,esp ; sub esp,0x10
void __cdecl HookQuickZoc(int x, int y, int f, int ox, int oy, int* px, int* py)
{
    const int rules = f > 0 && f < 8 && IsHuman(f) ? ZocRules(f) : 0;
    const BYTE* here = rules ? MapSq(x, y) : nullptr;
    if (!here) { g_quickZocTramp(x, y, f, ox, oy, px, py); return; }
    const bool ocean = (here[0] & 0xE0) < 0x60;
    int best = -1;
    for (int d = 0; d < 8; ++d) {
        int nx, ny;
        const BYTE* sq = ZocNeighbour(x, y, d, &nx, &ny);
        if (!sq || (*reinterpret_cast<const uint32_t*>(sq + 8) & 2) == 0) continue;
        const int owner = sq[2] & 0xF;
        if (owner >= 8 || owner == f) continue;
        if (((sq[0] & 0xE0) < 0x60) != ocean) continue;
        if ((Diplo(f, owner) & 1) != 0) continue;                          // DIPLO_PACT
        if (StackAllExempt(nx, ny, f, sq, rules)) continue;                // exerted nothing on this mover
        const int dist = VectorDist(nx, ny, ox, oy);
        if (dist >= best) { best = dist; *px = nx; *py = ny; }
    }
}

// The route-finder's zone-of-control test, Path::zoc_path (Path_find's four calls). Its rule differs from zoc_sea's:
// no zone of control on a base tile; a neighbour stack of a faction at pact OR vendetta with X never counts; for a
// HUMAN X only units X has seen count (so neither exemption can remove anything there: an unseen unit never counts);
// for an AI X every unit counts. So the AI's routes bent around a human's unseen cloaked units that the owner rule
// lets it walk past -- a planner leak, and routes order_veh would allow differently. With the owner rule in force the
// AI branch is recomputed with that exemption; the human branch and the natives keep the engine's answer.
using FZocPath = int(__stdcall*)(int x, int y, int f);
FZocPath g_zocPathTramp = nullptr;
int ZocPathRule(int x, int y, int f)     // zoc_path's AI branch, with the owner rule's exemption
{
    const BYTE* here = MapSq(x, y);
    if (!here) return 0;
    if ((*reinterpret_cast<const uint32_t*>(here + 8) & 1) != 0 && (here[2] & 0xF) < 8) return 0;   // a base tile
    const bool ocean = (here[0] & 0xE0) < 0x60;
    for (int d = 0; d < 8; ++d) {
        int nx, ny;
        const BYTE* sq = ZocNeighbour(x, y, d, &nx, &ny);
        if (!sq) continue;
        if ((*reinterpret_cast<const uint32_t*>(sq + 8) & 2) == 0) continue;
        const int owner = sq[2] & 0xF;
        if (owner >= 8 || owner == f) continue;
        if (((sq[0] & 0xE0) < 0x60) != ocean) continue;
        if ((Diplo(f, owner) & 0x11) != 0) continue;                    // DIPLO_PACT | DIPLO_VENDETTA
        if (StackAllExempt(nx, ny, f, sq, kZocOwnerRule | kZocStackRule)) continue;   // bit 10 is new: LV's stack rule
        return owner + 1;
    }
    return 0;
}
int ZocPathAdjust(int r, int x, int y, int f)
{
    // the owner rule's AI half (the checkbox: bit 0 in a network game) AND this hook's own bit 10, which a host advertises
    // only with its checkbox on, the hook installed and bit 9 -- so a 1.0.x host (bit 0, no hook) keeps every machine vanilla
    if (r == 0 || f <= 0 || f >= 8 || IsHuman(f) || !Enabled() ||
        !NewRuleActive(kNetBitZocPath, g_local != 0, ZocPathInstalled())) return r;
    const int a = ZocPathRule(x, y, f);
    if (a == 0) Stat(f, aivisstats::kPath);
    return a;
}
int __stdcall HookZocPath(int x, int y, int f) { return ZocPathAdjust(g_zocPathTramp(x, y, f), x, y, f); }

} // namespace

int  AiVisZocAdjust(int kind, int r, int x, int y, int f) { return ZocAdjust(kind, r, x, y, f); }
bool AiVisZocRevealSkips(int x, int y, int f) { return ZocRevealSkips(x, y, f); }
bool AiVisRollRevealSkips(int x, int y, int f) { return RollRevealSkips(x, y, f); }
void AiVisRollRevealSquare(int x, int y, int f) { SpotLocSquare(x, y, f); }
void AiVisThinkerZocInstalled() { g_thinkerZocOk = true; }
// (the flag: a stub written before a later write failed answers "not hidden" -- the rule is in at all three sites or off)
int  AiVisPathTileHidden(const unsigned char* tile, int faction) { return g_thinkerPathOk ? PathTileHidden(tile, faction) : 0; }
void AiVisThinkerPathInstalled() { g_thinkerPathOk = true; }
bool AiVisNetCarrierInstalled() { return g_netOk; }
int  AiVisZocPathAdjust(int r, int x, int y, int f) { return ZocPathAdjust(r, x, y, f); }
void AiVisThinkerZocPathInstalled() { g_thinkerZocPathOk = true; }

int AiVisGetLocal() { return g_local; }

int  AiVisGetCargoOne() { return g_cargoOne; }
void AiVisSetCargoOne(int on) { g_cargoOne = on ? 1 : 0; }
void AiVisSaveCargoOne()
{
    char ini[MAX_PATH]; IniPath(ini, sizeof ini);
    WritePrivateProfileStringA("UIMod", "CloakedTransportHidesCargo", g_cargoOne ? "1" : "0", ini);
}

void AiVisSetLocal(int on) { g_local = on ? 1 : 0; }

int  AiVisGetAirdrop() { return g_airdropOn; }
void AiVisSetAirdrop(int on) { g_airdropOn = on ? 1 : 0; }
void AiVisSaveAirdrop()
{
    char ini[MAX_PATH]; IniPath(ini, sizeof ini);
    WritePrivateProfileStringA("UIMod", "AirdropDiversion", g_airdropOn ? "1" : "0", ini);
}

int  AiVisGetMark() { return g_markOn; }
void AiVisSetMark(int on) { g_markOn = on ? 1 : 0; }
void AiVisSaveMark()
{
    char ini[MAX_PATH]; IniPath(ini, sizeof ini);
    WritePrivateProfileStringA("UIMod", "CloakAlertIcon", g_markOn ? "1" : "0", ini);
}

void AiVisSaveLocal()
{
    char ini[MAX_PATH]; IniPath(ini, sizeof ini);
    WritePrivateProfileStringA("UIMod", "AiRespectsCloak", g_local ? "1" : "0", ini);
}

void InstallAiVisibility()
{
    g_vehs = ModernCtlVehs();
    // the per-turn "aivis stats" lines are a development diagnostic ([UIMod] DebugLog=1, uimodlog.h): with it off
    // g_curTurn stays null, so Stat() is one null test and the poll, the game start and the teardown skip them
    g_curTurn = UimodDebugLogOn() ? reinterpret_cast<const int*>(At(kVA_CurrentTurn)) : nullptr;
    if (g_vehs != At(kVA_Vehs))
        UimodDbgf("[uimod] aivis: unit array relocated to 0x%08X (Thinker) -> every unit read follows it\n",
                  static_cast<unsigned>(reinterpret_cast<uintptr_t>(g_vehs)));
    {
        char ini[MAX_PATH]; IniPath(ini, sizeof ini);
        g_local = GetPrivateProfileIntA("UIMod", "AiRespectsCloak", kAiVisDefault, ini) != 0 ? 1 : 0;
        // a developer's tracer: AiVisDebug=1, and DebugLog=1 like every development line (uimodlog.h)
        g_debug = UimodDebugLogOn() && GetPrivateProfileIntA("UIMod", "AiVisDebug", 0, ini) != 0;
        g_cargoOne = GetPrivateProfileIntA("UIMod", "CloakedTransportHidesCargo", kCargoOneDefault, ini) != 0 ? 1 : 0;
        g_markOn = GetPrivateProfileIntA("UIMod", "CloakAlertIcon", kCloakMarkDefault, ini) != 0 ? 1 : 0;
        if (!g_local) g_cargoOne = g_markOn = 0;                  // nested under AiRespectsCloak (prefs page)
        g_airdropOn = GetPrivateProfileIntA("UIMod", "AirdropDiversion", kAirdropDivertDefault, ini) != 0 ? 1 : 0;   // top-level row
    }

    // cargo + Survey Pod groups: they sit in the engine's spot_all, which Thinker 5.6 replaces with its own (the sites
    // would install into dead code and the rows read available). Owner 2026-11-24: under Thinker the pod rule is
    // dropped and the cargo row is greyed out ("Unavailable under Thinker"); neither is ported into Thinker's spot_all.
    if (ThinkerLoaded()) {
        UimodLog("[uimod] aivis: Thinker loaded -> the cloaked-transport cargo rule is unavailable and the Survey Pod "
                 "keeps Thinker's spotting under Thinker (owner ruling; both live in spot_all, which Thinker 5.6 replaces)\n");
    } else if (IsCallTo(kVA_SpotAllCountSite, kVA_StackCheck) && CheckSites(kSitesSpotAllStackFix, kVA_StackFix) &&
        CheckSites(kSitesSpotAllWake, kVA_WakeStack)) {
        RetargetAll(kSitesSpotAllWake, &WrapSpotAllWake);
        Retarget(kVA_SpotAllCountSite, &WrapSpotAllStackCount);
        RetargetAll(kSitesSpotAllStackFix, &WrapSpotAllStackFix);
        g_cargoOk = true;
    } else {
        UimodLog("[uimod] aivis: spot_all stack-count byte check FAILED -> cloaked-transport cargo option disabled\n");
    }

    // survey-pod group: one call site in spot_all
    if (ThinkerLoaded()) {
        // logged with the cargo group above
    } else if (IsCallTo(kVA_SpotAllMoverSensorSite, kVA_IsSensor)) {
        Retarget(kVA_SpotAllMoverSensorSite, &WrapSpotAllMoverSensor);
        g_podOk = true;
    } else {
        UimodLog("[uimod] aivis: spot_all sensor-site byte check FAILED -> Survey Pod keeps the engine's 9-tile pattern\n");
    }

    // flag-mark group: one call site inside veh_draw (identical bytes on the vanilla and PRACX exes)
    if (IsCallTo(kVA_VehDrawTailSite, kVA_WriteCentL7)) {
        g_writeCent = At(kVA_WriteCentL7);
        Retarget(kVA_VehDrawTailSite, &StubVehDrawTail);
        UimodDbg("[uimod] aivis: spotted-cloak flag mark installed\n");          // its failure, below, is the player's
    } else {
        UimodLog("[uimod] aivis: veh_draw tail byte check FAILED -> no spotted-cloak flag mark\n");
    }

    // core group: the filter's call sites + both enemy_move callers + order_veh's entry. Under Thinker the second
    // enemy_move caller and order_veh's entry are Thinker's (see TransfersIntoThinker): the engine's enemy_move is then
    // entered through Thinker's own function pointer and its order_veh never runs, so thinkeraivis.cpp wraps the
    // pointer and detours Thinker's order_veh instead; here only Console_veh_turn's call is re-pointed.
    const bool thinker = ThinkerLoaded();
    const bool onPin = thinker && ThinkerOnPin();
    // the human route fix goes in after the core group (its engine half, without Thinker): an early return says it is off
    auto routeFixOff = [thinker] {
        if (!thinker) UimodLog("[uimod] aivis: the human route fix is OFF too (it installs after the group that failed): routes "
                               "still bend around unseen hidden units\n");
    };
    // 1.0.1 groups (reveal, bombard scan, duel, hasty ask): the engine halves, independent of the filter's core sites
    // below; under Thinker, thinkeraivis.cpp installs the Thinker halves of fixes 2..4 instead (fix 1 is Thinker's own)
    if (!thinker) InstallArtilleryGroups();
    const bool hostsOk = thinker
        ? (IsCallTo(kSitesEnemyMove[0], kVA_EnemyMove) && TransfersIntoThinker(kSitesEnemyMove[1], 0xE8) &&
           TransfersIntoThinker(kVA_OrderVeh, 0xE9))
        : (CheckSites(kSitesEnemyMove, kVA_EnemyMove) && HasSehPrologue(kVA_OrderVeh));
    if (!CheckSites(kSitesVehAt, kVA_VehAt) || !CheckSites(kSitesVehWho, kVA_VehWho) ||
        !CheckSites(kSitesAnythingAt, kVA_AnythingAt) || !CheckSites(kSitesStackCheck, kVA_StackCheck) || !hostsOk) {
        UimodLog("[uimod] aivis: core byte check FAILED (foreign patch on the AI move code?) -> "
                 "AI perception filter disabled\n");
        routeFixOff();
        return;
    }
    if (!thinker) {
        g_orderVehTramp = reinterpret_cast<FOrder>(DetourEntry(kVA_OrderVeh, &HookOrderVeh));
        if (!g_orderVehTramp) {
            UimodLog("[uimod] aivis: trampoline alloc failed -> AI perception filter disabled\n");
            routeFixOff();
            return;
        }
    }
    RetargetAll(kSitesVehAt, &WrapVehAt);
    RetargetAll(kSitesVehWho, &WrapVehWho);
    RetargetAll(kSitesAnythingAt, &WrapAnythingAt);
    RetargetAll(kSitesStackCheck, &WrapStackCheck);
    if (thinker) Retarget(kSitesEnemyMove[0], &WrapEnemyMove);
    else RetargetAll(kSitesEnemyMove, &WrapEnemyMove);
    g_coreOk = true;

    // debug tracer: spot_all's call sites (AiVisDebug=1 only; never installed otherwise)
    if (g_debug) {
        if (CheckSites(kSitesSpotAll, kVA_SpotAll)) {
            RetargetAll(kSitesSpotAll, &WrapSpotAllDbg);
            UimodLog("[uimod] aivis dbg: spot_all tracer armed\n");
        } else {
            UimodLog("[uimod] aivis dbg: spot_all site check FAILED -> no spotting trace\n");
        }
    }

    // path group: the pathfinder's inline occupied-tile tests (see header, half 3). Without Thinker only: under Thinker
    // 5.6.2 no engine caller reaches Path_find / Path_move (Thinker's own route-finder runs, and the Thinker half carries
    // the rule there), and off the pin nothing of the route rule is installed (neither half).
    static const BYTE pfExpect[11] = { 0xF6, 0x40, 0x08, 0x02, 0x75, 0x05, 0x83, 0xCB, 0xFF, 0xEB, 0x3D };
    static const BYTE pmExpect[8]  = { 0x8A, 0x44, 0x90, 0x08, 0xA8, 0x03, 0x74, 0x39 };
    bool pathOk = false;
    if (thinker) {
        // nothing written: the summary line below names the Thinker half's line (the pin) or says the fix is off
    } else if (memcmp(At(kVA_PathFindOcc1), pfExpect, sizeof pfExpect) == 0 &&
        memcmp(At(kVA_PathFindOcc2), pfExpect, sizeof pfExpect) == 0 &&
        memcmp(At(kVA_PathMoveOcc), pmExpect, sizeof pmExpect) == 0) {
        g_pf1Empty = At(kVA_PathFindOcc1 + 6);  g_pf1Occupied = At(kVA_PathFindOcc1 + 11);
        g_pf2Empty = At(kVA_PathFindOcc2 + 6);  g_pf2Occupied = At(kVA_PathFindOcc2 + 11);
        g_pmResume = At(kVA_PathMoveOcc + 6);
        DetourSite6(kVA_PathFindOcc1, &StubPathFind1);
        DetourSite6(kVA_PathFindOcc2, &StubPathFind2);
        DetourSite6(kVA_PathMoveOcc, &StubPathMove);
        pathOk = true;
    } else {
        UimodLog("[uimod] aivis: pathfinder byte check FAILED -> the human route fix is OFF and AI routes will still avoid "
                 "unseen stacks\n");
    }

    // diplomacy group: territory()'s intruder count + do_withdrawal's teleport. Thinker 5.6 replaces territory and
    // do_withdrawal and orphans the engine's communicate (all its callers are re-pointed at Thinker's own), so these
    // sites would install into code that never runs. Owner 2026-11-24 (option A): under Thinker the diplomacy half of
    // the human path-leak fix and the GETOUT reply stand down -- what the game does there is Thinker's.
    bool diploOk = false;
    if (thinker) {
        UimodLog("[uimod] aivis: Thinker loaded -> the diplomacy half of the path-leak fix and the GETOUT reply stand down "
                 "under Thinker (owner ruling): withdrawal demands are Thinker's own (Thinker 5.6 replaces territory / "
                 "do_withdrawal and orphans communicate)\n");
    } else if (IsCallTo(kVA_TerritorySite, kVA_WhoseTerritory) && IsCallTo(kVA_WithdrawSite, kVA_BaseFind2)) {
        Retarget(kVA_TerritorySite, &WrapTerritoryWhose);
        Retarget(kVA_WithdrawSite, &WrapWithdrawBaseFind);
        diploOk = true;
        // the human's "also withdraw my undetected troops" reply rides on the group above
        if (IsCallTo(kVA_GetoutPopSite, kVA_XPops11) && IsCallTo(kVA_GetoutWithdrawSite, kVA_DoWithdrawal) &&
            IsCallTo(kVA_GetoutMutualSite, kVA_DoWithdrawal)) {
            Retarget(kVA_GetoutMutualSite, &WrapGetoutWithdraw);
            Retarget(kVA_GetoutPopSite, &StubGetoutPopup);
            Retarget(kVA_GetoutWithdrawSite, &WrapGetoutWithdraw);
        } else {
            UimodLog("[uimod] aivis: GETOUT byte check FAILED -> no \"withdraw undetected troops\" reply\n");
        }
    } else {
        UimodLog("[uimod] aivis: diplomacy byte check FAILED -> withdrawal demands still count unseen units\n");
    }

    // airdrop diversion group: the engine's action_airdrop entry (its 6-byte prologue). Under Thinker that entry is
    // Thinker's write_jump AND Thinker's planner calls its own action_airdrop directly, so the Thinker half detours
    // Thinker's function instead (thinkeraivis.cpp -> AiVisAirdropSetNext); nothing is done here then.
    {
        BYTE* e = At(kVA_ActionAirdrop);
        g_airdropFileOk = BuildAirdropFile();                          // retried at popup time if it failed
        if (thinker) {
            if (TransfersIntoThinker(kVA_ActionAirdrop, 0xE9))
                UimodDbg("[uimod] aivis: airdrop diversion: Thinker replaces action_airdrop -> left to the thinker half (its line says whether Thinker's entry was detoured)\n");
            else
                UimodLog("[uimod] aivis: action_airdrop entry is neither the engine's prologue nor Thinker's jump -> airdrop diversion off\n");
        } else if (memcmp(e, kAirdropPrologue, sizeof kAirdropPrologue) == 0) {
            g_airdropNext = reinterpret_cast<FAirdrop>(DetourEntryBytes(kVA_ActionAirdrop, sizeof kAirdropPrologue, &WrapActionAirdrop));
            g_airdropOk = g_airdropNext != nullptr;
            if (g_airdropOk)
                UimodDbg("[uimod] aivis: airdrop diversion installed (a combat unit dropped onto a stack its faction cannot "
                         "see -- cloaked and undetected, or out of sight -- lands beside it and reveals it; the Preferences "
                         "row decides whether it is on)\n");
            else
                UimodLog("[uimod] aivis: action_airdrop trampoline alloc failed -> airdrop diversion off\n");
        } else {
            UimodLog("[uimod] aivis: action_airdrop entry byte check FAILED -> a drop onto an undetected cloaked unit is "
                     "refused as in the base game\n");
        }
    }

    // zone-of-control group: the three engine primitives, entry-detoured (the originals answer first; see ZocAdjust).
    // Installed under Thinker too: Thinker keeps its own ports for its planner (the Thinker half detours those) but
    // Path_move, base_compute, alien_move and the engine's enemy_move still call these.
    if (memcmp(At(kVA_ZocAny), kZocAnyPrologue, sizeof kZocAnyPrologue) == 0 &&
        memcmp(At(kVA_ZocVeh), kZocVehPrologue, sizeof kZocVehPrologue) == 0 &&
        memcmp(At(kVA_ZocSea), kZocSeaPrologue, sizeof kZocSeaPrologue) == 0) {
        g_zocAnyTramp = reinterpret_cast<FZoc>(DetourEntryBytes(kVA_ZocAny, sizeof kZocAnyPrologue, &HookZocAny));
        if (g_zocAnyTramp) g_zocVehTramp = reinterpret_cast<FZoc>(DetourEntryBytes(kVA_ZocVeh, sizeof kZocVehPrologue, &HookZocVeh));
        if (g_zocVehTramp) g_zocSeaTramp = reinterpret_cast<FZoc>(DetourEntryBytes(kVA_ZocSea, sizeof kZocSeaPrologue, &HookZocSea));
        // installed in order, each only after the one before it, so the count names which stand
        const int zocDone = (g_zocAnyTramp ? 1 : 0) + (g_zocVehTramp ? 1 : 0) + (g_zocSeaTramp ? 1 : 0);
        g_zocOk = zocDone == 3;
        if (g_zocOk) {
            UimodDbg("[uimod] aivis: zone of control: a human faction's cloaked / submerged unit exerts none on a faction that has "
                     "not yet detected it (zoc_any, zoc_veh, zoc_sea detoured; the setting gates it)\n");
        } else {
            char z[256];
            _snprintf_s(z, sizeof z, _TRUNCATE,
                        "[uimod] aivis: zoc_* detour failed after %d of 3 (zoc_any %s, zoc_veh %s, zoc_sea %s) -> "
                        "undetected hidden units still exert zone of control%s\n", zocDone,
                        g_zocAnyTramp ? "detoured" : "not", g_zocVehTramp ? "detoured" : "not", g_zocSeaTramp ? "detoured" : "not",
                        zocDone > 0 ? " through the ones not detoured" : "");
            UimodLog(z);
        }
    } else {
        UimodLog("[uimod] aivis: zoc_* prologue byte check FAILED -> undetected hidden units still exert zone of control\n");
    }

    // zone of control, the two consumers that must agree with the primitives above (so only once those are in):
    //  - order_veh's reveal after a refused move (engine only: under Thinker the engine's order_veh never runs, and
    //    thinkeraivis.cpp re-points Thinker's own reveal call): its one spot_loc call, in the loop over the target's
    //    neighbours -- `mov cl,[ebp-0x38] ; mov bl,[eax+Vehs+0x27] ; test cl,bl ; jne skip ; push edx ; push edi ;
    //    push esi ; call spot_loc` (the top unit's sight bit, then spot_loc(x, y, faction));
    //  - the route-finder's own test, Path::zoc_path (engine only: its callers sit in the engine's Path_find, which never
    //    runs under Thinker 5.6.2; thinkeraivis.cpp detours Thinker's own Path_zoc_path), entry-detoured over its 6-byte
    //    prologue, its four Path_find calls checked.
    // order_veh's reveal after a failed partial-move roll (engine only: under Thinker thinkeraivis.cpp re-points
    // Thinker's own call). Its loop over the target's 8 BaseOffset neighbours: `mov eax,[esi+BaseOffsetX]` ... `mov
    // ecx,[esi+BaseOffsetY]` ... `mov edx,[ebp+0x10] ; push edx ; push ecx ; push eax ; call spot_loc` ... `add esi,4 ;
    // cmp esi,0x20 ; jl`. Independent of the zone-of-control group: it reads no zoc_* answer.
    if (!thinker) {
        if (IsCallTo(kVA_RollRevealSite, kVA_SpotLoc) && BytesAt(0x5978FB, "8B 86 50 EF 66 00") &&
            BytesAt(0x59791F, "8B 8E 74 EF 66 00") && BytesAt(kVA_RollRevealSite - 6, "8B 55 10 52 51 50") &&
            BytesAt(0x59794D, "83 C6 04 83 FE 20 7C A6")) {
            g_rollRevealNext = reinterpret_cast<FSpotLoc>(At(kVA_SpotLoc));
            g_rollRevealOk = RetargetOk(kVA_RollRevealSite, &WrapRollRevealSpot);
        }
        if (!g_rollRevealOk)
            UimodLog("[uimod] aivis: order_veh's failed-move reveal byte check FAILED -> a failed partial move still "
                     "reveals unseen cloaked units around its target\n");
    }
    if (g_zocOk) {
        if (!thinker) {
            if (IsCallTo(kVA_ZocRevealSite, kVA_SpotLoc) &&
                BytesAt(kVA_ZocRevealSite - 0x10, "8A 4D C8 8A 98 4F 28 95 00 84 D9 75 1D 52 57 56")) {
                g_zocRevealNext = reinterpret_cast<FSpotLoc>(At(kVA_SpotLoc));
                g_zocRevealOk = RetargetOk(kVA_ZocRevealSite, &WrapZocRevealSpot);
            }
            if (!g_zocRevealOk)
                UimodLog("[uimod] aivis: order_veh's zone-of-control reveal byte check FAILED -> a refused move still reveals "
                         "unseen cloaked units next to its target\n");
        }
        // (without Thinker only: under Thinker its four callers, in the engine's Path_find, never run; the Thinker half
        // detours Thinker's own Path_zoc_path instead)
        if (!thinker && memcmp(At(kVA_ZocPath), kZocPathPrologue, sizeof kZocPathPrologue) == 0 && IsCallTo(0x59A937, kVA_ZocPath) &&
            IsCallTo(0x59AF1A, kVA_ZocPath) && IsCallTo(0x59B45F, kVA_ZocPath) && IsCallTo(0x59B7B1, kVA_ZocPath)) {
            g_zocPathTramp = reinterpret_cast<FZocPath>(DetourEntryBytes(kVA_ZocPath, sizeof kZocPathPrologue, &HookZocPath));
            g_zocPathOk = g_zocPathTramp != nullptr;
        }
        if (!thinker && !g_zocPathOk)
            UimodLog("[uimod] aivis: Path::zoc_path byte check FAILED -> AI routes still avoid the zone of control of "
                     "unseen hidden units the setting exempts\n");
        // the ZOCMSG tutorial pointer (both halves: Thinker's order_veh calls the engine's quick_zoc): entry-detoured
        // over its 6-byte prologue, the engine order_veh's two calls checked when the engine's order_veh runs
        if (memcmp(At(kVA_QuickZoc), kQuickZocPrologue, sizeof kQuickZocPrologue) == 0 &&
            (thinker || (IsCallTo(0x5969B7, kVA_QuickZoc) && IsCallTo(0x5969D2, kVA_QuickZoc)))) {
            g_quickZocTramp = reinterpret_cast<FQuickZoc>(DetourEntryBytes(kVA_QuickZoc, sizeof kQuickZocPrologue, &HookQuickZoc));
            g_quickZocOk = g_quickZocTramp != nullptr;
        }
        if (!g_quickZocOk)
            UimodLog("[uimod] aivis: quick_zoc byte check FAILED -> the zone-of-control tutorial may point at an unseen "
                     "cloaked unit\n");
        UimodDbg(thinker
                     ? (onPin ? "[uimod] aivis: zone of control: the engine primitives' half of the hidden-unit exemptions is in; they "
                                "are in force only with the Thinker half's (its lines say whether Thinker's own zoc_*, "
                                "order_veh reveal and Path_zoc_path are detoured)\n"
                              : "[uimod] aivis: zone of control: the engine primitives are detoured, but no hidden-unit exemption is in "
                                "force (not the supported Thinker build)\n")
                     : g_zocRevealOk
                     ? "[uimod] aivis: zone of control: unseen hidden units exert none on a human mover (any owner; host bit 9 "
                       "in a network game); a refused move no longer reveals a stack of only such units; Path::zoc_path follows "
                       "the AI rule\n"
                     : "[uimod] aivis: zone of control: unseen hidden units exert none on a human mover (any owner; host bit 9 "
                       "in a network game)\n");
    }

    // net group: without it the filter stays OFF in network games (peers could not agree)
    // Both halves or neither: a send without the receive (or the reverse) would leave host and clients disagreeing.
    if (memcmp(At(kVA_MessageData), kMsgDataPrologue, sizeof kMsgDataPrologue) == 0 && HasSehPrologue(kVA_ProcessMessage)) {
        g_procMsgTramp = DetourEntry(kVA_ProcessMessage, &HookProcessMessage);
        if (g_procMsgTramp) {
            g_msgDataNext = reinterpret_cast<FMsgData>(DetourEntryBytes(kVA_MessageData, sizeof kMsgDataPrologue, &WrapUpkeepSend));
            if (g_msgDataNext) {
                g_netOk = true;
            } else {                                   // undo the receive half: no carrier at all
                WriteCode(At(kVA_ProcessMessage), kSehPrologue, sizeof kSehPrologue);
                g_procMsgTramp = nullptr;
            }
        }
    }
    if (!g_netOk) UimodLog("[uimod] aivis: message_data / NetDaemon_process_message byte check FAILED -> no net carrier\n");

    char s[768];                             // at most 599 chars incl. the newline, + NUL (each field's longest text together)
    _snprintf_s(s, sizeof s, _TRUNCATE,
                "[uimod] aivis: AI perception filter installed (128 sites%s; paths %s; diplomacy %s; airdrop diversion %s; "
                "hidden units exert no ZOC until seen %s; net carrier %s; setting %s)\n",
                thinker ? "; bump + Thinker's planner: see the thinker lines -- under Thinker the filter and the settings "
                          "nested under it are in force only when that half installs" : " + bump",
                onPin ? "left to the Thinker half (its route-finder line says whether the human route fix is on)"
                      : thinker ? "OFF, the human route fix is OFF (not the supported Thinker build)"
                                : (pathOk ? "on" : "OFF, the human route fix is OFF"),
                diploOk ? "on" : thinker ? "left to Thinker" : "OFF",
                onPin ? "left to the Thinker half (on only if its line says Thinker's entry was detoured)"
                      : thinker ? "OFF (not the supported Thinker build)"
                        : (g_airdropOk ? (g_airdropOn ? "on" : "installed, setting off") : "OFF"),
                g_zocOk ? (onPin ? "on only if the thinker line says Thinker's own ports are detoured too"
                                 : thinker ? "OFF (not the supported Thinker build)" : "on")
                        : (g_zocAnyTramp ? "PARTIAL (see the zoc_* line)" : "OFF"),
                g_netOk ? "on" : "OFF -> disabled in network games", g_local ? "on" : "off");
    UimodLog(s);
}

// ---- for the Thinker half (thinkeraivis.cpp) ----------------------------------------------------------

bool  AiVisCoreInstalled() { return g_coreOk; }
bool  AiVisHiddenKindVeh(int id) { return g_vehs && id >= 0 && id < Rd<int>(kVA_VehCount) && HiddenKind(Veh(id)); }
void  AiVisStat(int f, int kind) { Stat(f, kind); }

static void WriteStats();   // below: the queued turns to the log

// The game thread's message hook (wheel.cpp): a finished turn's counts are written here, never on a counting path.
// Outside a game (the main menu) the turn in progress is closed (its counts written) and nothing opens.
void AiVisStatsPoll()
{
    NetSyncFlush();                     // the network sync lines (netsync.cpp) buffered since the last write
    if (!g_curTurn) return;
    g_stats.Poll(*g_curTurn, Rd<int>(kVA_GameHaltedStat) != 0, OpenNow, StateNow);
    WriteStats();
}

// A game start or load (desktop_init, AiVisOnGameStart) and a desktop teardown (mapwin_system_shutdown, musicfix.cpp's
// stub): the turn in progress is closed -- a reload of the same turn number must not add two timelines together -- and
// written at once (after a teardown the game may be leaving: no poll would follow).
void AiVisStatsGameEnd()
{
    NetSyncFlushNow();                  // the network sync lines (netsync.cpp) buffered since the last write
    if (!g_curTurn) return;
    g_stats.Teardown(PrefsGameStartHookArmed());   // sealed only if AiVisOnGameStart will lift it (prefs.cpp's hook)
    WriteStats();
}

static void WriteStats()
{
    aivisstats::Turn t;
    while (g_stats.Pop(&t)) aivisstats::Format(t, [](const char* line) { UimodLog(line); });
    if (g_stats.dropped) {
        char s[160];
        _snprintf_s(s, sizeof s, _TRUNCATE, "[uimod] aivis stats: %d finished turn%s not logged (the queue was full)\n",
                    g_stats.dropped, g_stats.dropped == 1 ? "" : "s");
        UimodLog(s);
        g_stats.dropped = 0;
    }
}
void  AiVisThinkerHalfInstalled() { g_thinkerHalf = true; }
bool  AiVisForcedOff() { return !g_coreOk || !ThinkerAllows(); }
bool  AiVisAirdropInstalled() { return g_airdropOk; }
bool  AiVisFactionFiltered(int f) { return Enabled() && IsFilteredAi(f); }
bool  AiVisHiddenStack(int vehId, int f) { return HiddenStack(vehId, f); }
bool  AiVisTileHidden(int x, int y, int f) { return TileHidden(x, y, f); }
int   AiVisBump(int veh, int dir) { return BumpCheck(veh, dir); }
void* AiVisEnemyMoveWrapper() { return reinterpret_cast<void*>(&WrapEnemyMove); }
void* AiVisAirdropWrapper() { return reinterpret_cast<void*>(&WrapActionAirdrop); }
void  AiVisAirdropSetNext(void* next)
{
    g_airdropNext = reinterpret_cast<FAirdrop>(next);
    g_airdropOk = next != nullptr;
}

// ---- 1.0.1 groups, for the Thinker half (thinkeraivis.cpp: fixes 2, 3 and 4; fix 1 is Thinker's own there) ----------
int   AiVisBombardPass(int stack, int actor, int owner) { return BombardPass(stack, actor, owner); }
bool  AiVisDuelActive() { return DuelActive(); }
// The debug counter at Thinker's counter-battery call (plan item 2): a call for a filtered AI firer whose target stack
// it has never seen. Counted only while bit 6 is in force (plan item A4): then fix 2's scan passes such a stack by
// before the call, so a count is a leak. Elsewhere -- under Thinker without the duel group bit 6 is off -- Thinker's own
// rule may pick such a stack by design, and nothing is counted (the status line says so). In the kPillage column, the
// 1.0.0 refusal's (that refusal stays stood down); nothing reads it back.
void  AiVisDuelWatchT(int veh, int offset, const int* tableX, const int* tableY, int count)
{
    if (veh < 0 || veh >= Rd<int>(kVA_VehCount) || offset <= 0 || offset >= count) return;
    if (!BombAiActive()) return;
    const int f = VehFaction(veh);
    if (!AiVisFactionFiltered(f)) return;
    const int tx = WrapMapX(*reinterpret_cast<const int16_t*>(Veh(veh) + kVehX) + tableX[offset]);
    const int ty = *reinterpret_cast<const int16_t*>(Veh(veh) + kVehY) + tableY[offset];
    if (TileHidden(tx, ty, f)) Stat(f, aivisstats::kPillage);
}
int   AiVisDuelRun(int veh, int offset, int a3, int a4, int a5, void* next, void* vehSkip, const int* tableX,
                   const int* tableY, int count)
{
    const DuelThinker t = { tableX, tableY, count, reinterpret_cast<FVeh1>(vehSkip) };
    return DuelRun(veh, offset, a3, a4, a5, reinterpret_cast<FFight5>(next), &t);
}
int   AiVisAskHasty(int atk, int f, int local, int ctype, int movesLeft, int defUnit)
{
    return AskHastyCore(atk, f, local, ctype, movesLeft, defUnit);
}
int*  AiVisAskHastyMark() { return &g_askHasty; }
bool  AiVisAskTablesOk() { return AskTablesOk(); }
void  AiVisAskTargetSet(int veh, int offset, int table, int saved[2])
{
    saved[0] = g_askTx; saved[1] = g_askTy;
    AskTargetSet(veh, offset, table);
}
void  AiVisAskTargetRestore(const int saved[2]) { g_askTx = saved[0]; g_askTy = saved[1]; }
void  AiVisSetThinkerGroups(bool reveal, bool bombard, bool duel, bool ask)
{
    g_revealOk = reveal;
    g_bombardOk = bombard;
    g_duelOk = duel;
    g_askOk = ask;
    // uimod_duel.txt (DUELHASTY + the DUELFIRE ticker) belongs to the repaired duel: written only when it installed
    if (duel && !g_duelFileOk) g_duelFileOk = BuildDuelFile();
    if (ask && duel && !g_duelFileOk)
        UimodLog("[uimod] thinker: uimod_duel.txt could not be written -> the bombard's hasty duel is fought unasked\n");
    char s[400];
    // under Thinker fix 1 is not installed (owner 2026-11-24): the combat reveal is Thinker's own, never a failure.
    // Fixes 2 and 3 are back on the pinned 5.6.2 (owner 2026-12-23); OFF there means their checks or writes failed
    // (thinkeraivis.cpp says which), or another Thinker build. Called on every Thinker path, so it names no build.
    _snprintf_s(s, sizeof s, _TRUNCATE, "[uimod] thinker: 1.0.1 groups under Thinker: combat reveal %s, bombard scan %s "
                "(AI firers: %s), duel %s, hasty ask %s\n",
                reveal ? "on" : "Thinker's own (not installed under Thinker)", bombard ? "on" : "OFF",
                !bombard ? "OFF" : duel ? "on (single player and network games)"
                                        : "OFF (it needs the duel group)",
                duel ? "on" : "OFF", ask ? "on" : "OFF");
    UimodLog(s);
}

// desktop_init (prefs.cpp's build hook) runs at every new game and load -- but also from two places that are not a
// game start (Console_menu_proc's menu id 0x20D, return 0x51C5D9; 0x515430, return 0x515441), where a reset on ONE
// machine would switch its network rules off until the next upkeep. `ret` is desktop_init's return address.
void  __cdecl AiVisOnGameStart(unsigned ret)
{
    if (ret == 0x0051C5D9 || ret == 0x00515441) {   // not a game start: the same game goes on counting
        if (g_curTurn) g_stats.Resume();
        return;
    }
    if (g_curTurn) {                             // the previous game's (or the reloaded turn's) counts stand alone
        g_stats.Restart();
        WriteStats();
    }
    NetMasksReset();
}
