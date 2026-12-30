// thinkeraivis.cpp -- the AI perception filter's Thinker half.
//
// Thinker (induktio/thinker) replaces the engine's per-unit AI planner: its mod_enemy_move sends combat units to its
// own combat_move and the rest to colony / former / crawler / artifact / trans / nuclear_move, all compiled into
// thinker.dll and reading the unit array directly, so none of aivis.cpp's 128 engine call sites is reached for them.
// Measured 2026-10-29 (work\scripts\hook_thinker_aivis.js on the "Cloaking Setup" save): Thinker's artillery attacked
// never-seen cloaked stacks blind (mod_battle_fight from combat_move's artillery loop) and its go-tos converged on
// unseen stacks (the threat map move_upkeep builds from EVERY at-war unit). Decision 5 (user, 2026-10-29): option 2,
// version-pinned detours inside thinker.dll (measured on 5.5, re-measured on the official 5.6 2026-11-24, on the
// official 5.6.1 2026-12-03 and on the official 5.6.2 2026-12-20); the upstream fix is backlogged under THINKER FORK.
//
// Where Thinker's planner learns about foreign units (refs\thinker\src\move.cpp, path.cpp; the sites in thinker_pin.h):
//   non_ally_in_tile(x, y, f)   the cached "a non-pact unit stands here" set behind allow_move / allow_civ_move /
//                               choose_defender / TileSearch -- 10 call sites -> a wrapper answers "no" for a tile whose
//                               stack is hidden from f (the unit then walks in and the bump discovers the stack)
//   stack_search(x, y, f, ..)   "an enemy / neutral / non-pact unit of this kind stands here" (probe and artifact
//                               checks) -- 3 sites -> "nothing there" for a hidden stack
//   allow_combat(x, y, f, sq)   "no commlinked neutral forbids attacking here" -- 1 site -> true for a hidden stack
//   combat_move's artillery     scores every at-war unit on a candidate tile: at_war(f, v->faction_id) (kStubEbxSite) with
//   loop                        v in ebx -> a stub answers "not at war" for a hidden v, so the tile scores 0 and is skipped
//   move_upkeep's unit census   mapdata.enemy / enemy_near / safety from every at-war unit: at_war (kStubEsiSite) with the
//                               unit in esi -> the same stub; a hidden unit leaves no mark on the threat map
//   the engine fallback         mod_enemy_move calls the engine's enemy_move through Thinker's own function pointer
//                               (tutorial units, anything its planner declines) -> the pointer is swapped for aivis.cpp's
//                               viewer-setting wrapper, so the engine half's 128 sites filter there too
//   Thinker's order_veh         the engine's order_veh is a write_jump into it, so aivis.cpp's bump detour has no host:
//                               the same reveal-and-cancel (spot_stack, order cleared, no attack) is detoured onto
//                               Thinker's entry instead. Thinker's mod_enemy_veh then sees action() fail and skips the
//                               unit for this turn; it re-plans next turn with the stack now seen.
// Left as Thinker has them (documented residuals, reviewed with the user 2026-10-30): defender_count / garrison_count
// (no faction argument; every caller counts the AI's OWN or a pact partner's tile, where a human's units stand only as
// an ally), nuclear_move's planet-buster tally (missile chassis can carry neither cloak nor pressure hull, so only a
// scenario-invisible buster is ever hidden) and plans_upkeep's mil_strength (every faction's units summed, hidden or
// not -- vanilla's strength estimates are omniscient too). allow_airdrop's pact check IS stubbed (below).
// FIXED 2026-10-30 (user rule): zoc_any / zoc_veh / zoc_sea (mod_zoc_* before 5.6; single player: every non-pact unit exerted ZOC,
// cloaked or not, on humans and AIs alike -- a human mover was refused AND shown the blockers, an AI mover refused
// silently and re-planned the same step until its iteration cap) -- detoured onto aivis.cpp's ZocAdjust: a human
// faction's hidden-kind unit not yet seen by the mover's faction exerts no zone of control on it, and (owner
// 2026-12-06, always on, not the checkbox) no unseen hidden-kind unit of any owner exerts it on a HUMAN mover; order_veh's
// reveal after a refused move (its spot_loc call, kSiteZocReveal) skips a stack of only such units.
// Thinker's action_destroy counter-battery duel (veh_action.cpp: a bombardment of an empty tile is answered by a stack
// with artillery in range, found through its own veh_at): the 1.0.0 refusal at its combat call (a filtered AI firer
// does not shoot a stack it has never seen) stays stood down (owner 2026-12-05: "Let's not keep it. It risks future
// compatibility."). Fix 2's scan stub (below) now passes such a stack by before the call is reached, so the call only
// ever sees a stack the scan accepted (resolver: aivis.kDuelCall's control-flow check); the wrapper there is fix 3's
// duel only, with no refusal.
// Gate: the same as the engine half -- the checkbox / host setting, AI factions only (natives and humans never; a human
// whose units Thinker moves for them under manage_player_units is a documented design point).
// The route-finder (owner 2026-12-20, retarget package 1): Thinker 5.6.2 replaces the engine's Path_find, Path_move and
// Path::zoc_path with its own path.cpp ports at every engine caller, so aivis.cpp's engine-side route sites would never run
// (it no longer installs them under Thinker). The same three rules are carried into Thinker's own functions here:
//   Path_find's two occupancy tests and Path_move's fallback one (`veh_who()` / `anything_at()`: the unit bit and the
//   owner nibble, no visibility test) -> a stub asks aivis.cpp's PathTileHidden, and a tile whose whole stack is hidden
//   from the pathing faction takes Thinker's own "no unit" path (a human's go-to: always in single player, host bit 1;
//   an AI's: the setting);
//   Path_zoc_path -> an entry detour onto aivis.cpp's ZocPathAdjust (the AI branch's owner rule: bit 0 + bit 10).
// Path_move's fallback zone of control calls zoc_sea (detoured above), so it needs nothing of its own.
//
// PINNED to the official thinker.dll 5.6.2 (TimeDateStamp + SizeOfImage from version.h), and every site is
// byte-checked besides (the rel32 to the expected callee, the unit-faction read that proves the stub's register, the
// pointer's value, the entry's prologue). Any mismatch disables the AI half with one log line and leaves Thinker's AI
// exactly as it was; the route-finder's occupancy stubs (the human route fix) stand on their own checks and their own line. Offsets are image-relative: thinker.dll relocates. Every offset, byte check, detour length and
// witness is the re-pin resolver's (thinker_pin.h, generated from work\thinker-repin\thinker_sites_v<X.Y>.json by
// work\scripts\thinker_pin_header.py); this file names the sites and holds no thinker.dll offset of its own
// (work\tests\test_thinker_pin_header.py). work\tests\test_thinker_aivis_sites.py checks the table against the DLL
// (completeness included: every call site of the wrapped functions is listed).

#include "thinkeraivis.h"

#include <windows.h>
#include <cstdint>
#include <cstdio>
#include <cstring>

#include "aivis.h"           // the predicate, the setting, the bump, the engine-side viewer wrapper
#include "aivisstats_core.h" // the per-turn counters' kinds (AiVisStat)
#include "modernctl.h"       // ModernCtlVehs(): the live (relocated) unit array
#include "netsync.h"         // the network game's sync diagnostics (the per-faction points and the reveal line)
#include "thinker_pin.h"     // GENERATED: the pinned build's offsets, byte checks and detour lengths (thinker_pin::aivis)
#include "thinkercompat.h"   // ThinkerLoaded() / ThinkerRange()
#include "thinkerversion.h"  // ThinkerOnPin(): the startup check's one decision
#include "version.h"        // UIMOD_THINKER_SUPPORTED_*: the Thinker build this half is measured on

void UimodLog(const char* msg);   // init.cpp

namespace {

// ---- the pinned thinker.dll (version.h) -------------------------------------------------------------------------
// Every thinker.dll offset below is a thinker_pin::aivis name (thinker_pin.h, the resolver's table); the engine's own
// addresses (kVA_*) are fixed and stay here.
using namespace thinker_pin::aivis;
using thinker_pin::Witness;
constexpr uint32_t kStamp = UIMOD_THINKER_SUPPORTED_STAMP, kSizeOfImage = UIMOD_THINKER_SUPPORTED_IMAGE_SIZE;   // version.h: the one pin
// kAtWar / kHasPact: faction.cpp at_war (Factions[f1].diplo_status[f2] & DIPLO_VENDETTA) / has_pact. kNonAllyInTile,
// kStackSearch, kAllowCombat: move.cpp non_ally_in_tile(x, y, f), stack_search(x, y, f, type, mode), allow_combat(x, y,
// f, sq). kOrderVeh: veh_action.cpp order_veh(veh_id, offset, flag) -- the engine's is a jmp here. kModEnemyMove:
// veh_turn.cpp mod_enemy_move -- enemy_veh's call at 0x579362 lands here. kEnemyMovePtr: .data `Fenemy_move enemy_move =
// (Fenemy_move)0x56B5B0` (engine.h).
constexpr uintptr_t kVA_EngineEnemyMove = 0x0056B5B0;
constexpr uintptr_t kVA_EngineOrderVeh = 0x005947C0;   // Thinker's write_jump -> kOrderVeh
constexpr uintptr_t kVA_EngineAirdrop  = 0x004CC360;   // Thinker's write_jump -> kThinkerAirdrop
constexpr uintptr_t kVA_EnemyVehCallSite = 0x00579362; // Thinker's write_call -> kModEnemyMove
constexpr uintptr_t kVA_EnginePathFindSite = 0x00467695;   // Thinker's write_call -> kThinkerPathFind (5.6.2 on)
constexpr uintptr_t kVA_EnginePathMoveSite = 0x00517B6D;   // Thinker's write_call -> kThinkerPathMove (5.6.2 on)
constexpr int kVehSize = 0x34;
// the single-player attack flags (InstallThinkerAttackFlags): enemy_veh's two engine call sites, which Thinker re-points
// to mod_enemy_veh (compared, never written), and the two engine globals the detour reads and writes (aivis.cpp's own
// copies are local to it)
constexpr uintptr_t kVA_EnemyTurnVehCall   = 0x00579703;   // in enemy_turn
constexpr uintptr_t kVA_ConsoleVehTurnCall = 0x00513F08;   // in Console_veh_turn
constexpr uintptr_t kVA_MultiplayerActiveT = 0x0093F660;
constexpr uintptr_t kVA_VehAttackFlagsT    = 0x0093E904;

// kModBattleFight: veh_combat.cpp mod_battle_fight(veh_id, offset, a3, a4, a5) -- called by fix 4's Long Range Fire
// marks (WrapArtyFightT) and by fix 3's duel wrapper at action_destroy's own call (WrapDuelFightT, kDuelCall).

// allow_airdrop's unit loop (move.cpp ~2374: `veh->faction_id != faction_id && !has_pact(faction_id, veh->faction_id)
// -> false`) declined a drop onto a tile holding a hidden stack, so Thinker's AI never got the diversion the engine
// gives every dropper (aivis.cpp WrapActionAirdrop; user 2026-10-30). The loop keeps the unit INDEX in ebx; the stub
// forwards it and a hidden unit reads as "no obstacle": the AI attempts the drop and is diverted like everyone else.
// kSiteAirdropPact: the call of has_pact inside that loop; kAirdropPactWitness: `imul eax, ebx, 0x34` (ebx is the
// loop index).
// Thinker's own action_airdrop (veh_action.cpp:937; the engine's 0x4CC360 is its write_jump, and Thinker's
// colony_move / airdrop_move call it DIRECTLY), so the airdrop diversion (aivis.cpp WrapActionAirdrop) is detoured on
// THIS entry: kThinkerAirdropDetourLen position-independent bytes, then the next instruction's opcode
// (kThinkerAirdropPrologue; 5.6 opens `push ebp ; push edi ; push esi ; push ebx ; sub esp, 0x5C`, then `mov eax, [abs]`).

// at_war inside a loop over the unit array: the site, where the unit pointer sits, and the instruction that proves it
// (a read of that unit's faction byte, VEH+0x0E, through the same register).
struct StubSite { uint32_t site; const char* reg; void* stub; uint32_t witness; const uint8_t* bytes; size_t n; };

// Thinker's order_veh opens `push ebp ; mov eax, 0x543C` (the stack-probe size): kOrderVehLen relocatable bytes
// (kOrderVehPrologue).

// Thinker's zone-of-control ports (path.cpp zoc_any / zoc_veh / zoc_sea / zoc_move, named mod_zoc_* before 5.6;
// located 2026-10-30 through their shared NearbyTiles table + the call graph: zoc_move is the pair of back-to-back
// calls in order_veh's ZOC gate (kSiteZocMoveGate, the first of them), zoc_sea its only callee besides mapsq, zoc_any
// the one mod_enemy_veh's skip test calls). Thinker's planner and its order_veh call THESE, never the engine's, so the
// hidden-unit exemption (aivis.cpp ZocAdjust, the user's rule) is detoured onto their entries; zoc_move calls zoc_sea
// and needs none. Prologues: `push ebp ; mov ebp, <NearbyTiles>`, `push ebp ; push edi ; push esi ; xor esi,esi ;
// push ebx`, `push ebp ; push edi ; push esi ; push ebx ; mov ebx, <NearbyTiles>` -- position-independent once loaded
// (kZoc*Head up to the immediate at kModZoc*Imm, which is checked to lie inside thinker.dll; kModZoc*Len copied).

// ---- 1.0.1 groups, Thinker halves (work\briefs\cloak-filter-1.0.1-spec.md; audits 2026-11-14/15) -----------------
// mod_battle_fight_2 (kModBattleFight2; realigned, ebp-relative locals). 5.6 re-laid out its frame: every slot a stub
// reads was re-derived from the 5.6 disassembly (moved: MapWin owner -0x120 -> -0x11C, defender unit id word -0x128
// -> -0x148, defending-faction byte -0x125 -> -0xD0; the rest kept their slots); 5.6.1 and 5.6.2 kept that frame
// (5.6.2 compiled the function with other registers, the same slots: the witnesses below name the registers).
// fix 1 (combat reveal): under Thinker fix 1 is not installed (owner 2026-11-24: maximum compatibility). Thinker's own
// attacker reveal runs (veh_combat.cpp, `veh_atk->visibility |= (1 << faction_id_def)`, every machine); the
// stack-wide mark under the cloak rule is not ported. Nothing of fix 1 touches thinker.dll, so no build is detected.
// fix 2 (bombard scan) and fix 3 (duel): stood down under 5.6.1 (owner 2026-12-03, "Stand both down"), back on the
// pinned 5.6.2 (owner 2026-12-23: "Plan it on PR 18. But the issues you identified are ones that we need to solve in
// our plan."; design: contributor matikij's PR 18, work\briefs\thinker-562\ARTY-FIXES-PLAN.md).
//   fix 2: 5.6.1's action_destroy inlines allow_defend_arty where 5.6 called stack_check(stack, 15, owner, -1, -1). The
//   stack it tests comes from stack_fix(veh_at(px, py)) at kBombDefendCall, whose negative answer Thinker's own `js`
//   takes to the next tile (kWBombDefendTest): that call is re-pointed to StubBombDefendT, and a stack the firer must
//   pass by answers -1. The firer is [esp+0x60] in that frame (no ebp frame; push x4 + sub esp,0x4C;
//   kWBombDefendFirer), the territory owner the loop compares with [esp+0x2C] (whose_territory's answer, its one store
//   on the scan's paths: kWBombDefendOwner).
//   fix 3: 5.6.1 runs veh_skip after the scan (the duel path never reaches it), so the firer's moves are its own when
//   the combat call (kDuelCall, WrapDuelFightT) runs, and the moves record / restore that undid the old entry veh_skip
//   yields to Thinker's move (owner 2026-12-23, A3). A BLOCK spends the firer's moves with Thinker's own veh_skip
//   (kThinkerVehSkip, used only when the engine's veh_skip jump lands on it) and marks it HAS_MOVED. The flags are 2
//   around the battle: 5.6.1 never writes VehAttackFlags in action_destroy, so each machine would fight with its own
//   stale value (step 1, A2). The nerve-gas gate in mod_battle_fight_2 (kNerveSite .. kNerveResume, kNerveJoin) is 5.6's.
//   The scan's offsets are Thinker's own 289-entry tables, TableRange[clamp(Rules->artillery_max_rng, 1,
//   MaxTableRange)] of them (path.h; the resolver generates kTableOffsetX / Y, kTableRange and kMaxTableRange into
//   thinker_pin.h and checks them against the bytes the scan reads).
// fix 4 (#HASTY): Thinker's action_arty calls mod_battle_fight at kArtySpCall (single player, flags 3) and kArtyNetCall
// (network check pass, flags 1); the ask point (kAskSite) is the first instruction of mod_battle_fight_2's non-odds
// path, before its treaty question; the cancel (kAskCancel) returns 1 through the odds return's bare epilogue (the
// function has no return-1 one). Long Range Fire's own calls are marked (WrapArtyFightT); the DUELHASTY question for a
// bombardment that turns into a duel rides fix 3's duel (aivis.cpp DuelRun marks it), as it did up to 5.6.
constexpr uintptr_t kVA_EngineDestroy = 0x004CAA50;   // Thinker's write_jump -> kThinkerDestroy
constexpr uintptr_t kVA_EngineVehSkip = 0x005C1D20;   // Thinker's write_jump -> kThinkerVehSkip (checked before use)
constexpr uintptr_t kVA_EngineStackFix = 0x005B8E10;  // Thinker's write_jump -> kThinkerStackFix (checked before use)
constexpr uintptr_t kVA_RulesArtyMaxRng = 0x00949744; // Rules->artillery_max_rng (Rules at 0x949738, +0xC)
// ---- the network game's sync diagnostics (netsync.cpp; owner 2026-11-27, observation only) -------------------------
// Thinker (5.6 and later) runs its own network turn loop (control_game -> net_control_turn -> net_upkeep, gameturn.cpp), so the
// engine's net_upkeep body never runs: the per-faction fingerprint points are entry detours on the two functions its
// loop calls per faction: gameturn.cpp faction_upkeep (kThinkerFactionUpkeep: the engine's 0x527290 jmp lands there)
// and veh_turn.cpp mod_enemy_turn (kThinkerEnemyTurn: Thinker's write_call at 0x5295C0). Both heads are
// position-independent pushes (the xor zeroes a register; EFLAGS are dead at a function entry); test_netsync.py checks
// that nothing in thinker.dll branches into them.
constexpr uintptr_t kVA_EngineFactionUpkeep = 0x00527290, kVA_EngineEnemyTurnSite = 0x005295C0;
// veh_combat.cpp `veh_atk->visibility |= (1 << faction_id_def)` in mod_battle_fight_2: every path converges on
// one store `mov [esi+0x27], al` (esi = veh_atk from [ebp-0xBC], ecx = the defending faction byte from [ebp-0xD0], eax
// = the old byte OR the bit). The stub takes kNetRevealSiteLen bytes from kNetRevealSite (`mov [ebp-0x160], edx ; mov
// [esi+0x27], al`), reports, replays both and resumes at the je (kNetRevealResume), whose flags (the cmp before the
// site) it keeps.
// The line is finished when the battle returns: an entry detour on mod_battle_fight_2 (kModBattleFight2; the engine's
// six combat callers are Thinker's write_calls to it). Its realigned head `lea ecx,[esp+4] ; and esp,-16` is
// position-independent (ecx is taken from the stack pointer the trampoline is called with).
// The bombard order: Thinker's action_destroy entry (kThinkerDestroy, kDestroyHead: four pushes and the frame's sub).
// The host's resynch: Thinker's net_upkeep port calls the engine's NetDaemon_synch through its pointer (.data
// kNetSynchPtr, initialised to 0x532E00) at kNetResynchCalls and nowhere else in that function (`call [ptr]`, 6 bytes):
// its resynch switch (gameturn.cpp ~550). A synch whose return address lies from the first's to the last's is one.
constexpr uintptr_t kVA_NetDaemonSynch = 0x00532E00;
constexpr size_t kNumResynchCalls = sizeof kNetResynchCalls / sizeof kNetResynchCalls[0];
constexpr uintptr_t kVA_EngineVehSpeed = 0x005C1540;

// ---- state ----------------------------------------------------------------------------------------------
using FDiplo       = int(__cdecl*)(int f1, int f2);
using FNonAlly     = int(__cdecl*)(int x, int y, int f);
using FStackSearch = int(__cdecl*)(int x, int y, int f, int type, int mode);
using FAllowCombat = int(__cdecl*)(int x, int y, int f, void* sq);
using FOrder       = int(__cdecl*)(int veh, int dir, int flag);
using FFight       = int(__cdecl*)(int veh, int offset, int a3, int a4, int a5);

BYTE*        g_base = nullptr;
BYTE*        g_vehs = nullptr;
FFight       g_battleFight = nullptr;
FDiplo       g_atWar = nullptr;
FDiplo       g_hasPact = nullptr;
FNonAlly     g_nonAlly = nullptr;
FStackSearch g_stackSearch = nullptr;
FAllowCombat g_allowCombat = nullptr;
FOrder       g_orderVehTramp = nullptr;
using FEnemyVeh = int(__cdecl*)(int);
FEnemyVeh    g_enemyVehTramp = nullptr;                // mod_enemy_veh past its detoured prologue
using FZoc = int(__cdecl*)(int x, int y, int f);
FZoc         g_zocAnyTramp = nullptr, g_zocVehTramp = nullptr, g_zocSeaTramp = nullptr;

void Log(const char* fmt, ...)
{
    char s[768];
    va_list ap;
    va_start(ap, fmt);
    _vsnprintf_s(s, sizeof s, _TRUNCATE, fmt, ap);
    va_end(ap);
    UimodLog(s);
}

BYTE* At(uintptr_t va)   // engine VA -> address (the exe has no relocations, but keep the convention)
{
    return reinterpret_cast<BYTE*>(GetModuleHandleW(nullptr)) + (va - 0x400000);
}

// GCC returns bool in al and leaves the rest of eax as it was: mask before testing.
inline bool B(int r) { return (r & 0xFF) != 0; }

// ---- the wrappers (cdecl, same signatures as Thinker's functions) ------------------------------------------

int __cdecl WrapNonAllyInTile(int x, int y, int f)
{
    const bool r = B(g_nonAlly(x, y, f));
    if (r && AiVisFactionFiltered(f) && AiVisTileHidden(x, y, f)) { AiVisStat(f, aivisstats::kNonAlly); return 0; }
    return r ? 1 : 0;
}

int __cdecl WrapStackSearch(int x, int y, int f, int type, int mode)
{
    // On the filtered path the original is asked too, and the answer counted only when the filter changed it: Thinker's
    // stack_search and allow_combat are pure reads (a scan of the unit array for the tile and diplomacy lookups: no
    // write, no random number, no message), so asking them changes nothing (owner 2026-11-27, option A).
    if (AiVisFactionFiltered(f) && AiVisTileHidden(x, y, f)) {
        if (B(g_stackSearch(x, y, f, type, mode))) AiVisStat(f, aivisstats::kStackSearch);
        return 0;
    }
    return B(g_stackSearch(x, y, f, type, mode)) ? 1 : 0;
}

int __cdecl WrapAllowCombat(int x, int y, int f, void* sq)
{
    if (AiVisFactionFiltered(f) && AiVisTileHidden(x, y, f)) {     // (counted as in WrapStackSearch)
        if (!B(g_allowCombat(x, y, f, sq))) AiVisStat(f, aivisstats::kAllowCombat);
        return 1;
    }
    return B(g_allowCombat(x, y, f, sq)) ? 1 : 0;
}

// ---- 1.0.1 groups: the Thinker halves --------------------------------------------------------------------------
using FStackFixT = int(__cdecl*)(int veh);
using FVehSkipT = int(__cdecl*)(int veh);
FStackFixT g_thinkerStackFix = nullptr;   // Thinker's own stack_fix: the scan's call, answered first by the stub
FVehSkipT  g_thinkerVehSkip = nullptr;    // Thinker's own veh_skip: a BLOCK spends the firer's moves with it
void* g_tNerveResume = nullptr;
void* g_tNerveJoin = nullptr;
void* g_tAskResume = nullptr;
void* g_tAskCancel = nullptr;

// fix 2: the scan's stack_fix(veh_at(px, py)). Thinker's own stack_fix answers first (in a network game it promotes and
// sorts the stack: its side effects are unchanged); a stack the firer must pass by answers -1, Thinker's own "no stack
// here", which its `js` takes to the next tile (aivis.cpp BombardPass decides and counts).
int __cdecl BombDefendT(int veh, int actor, int owner)
{
    const int stack = g_thinkerStackFix(veh);
    if (stack < 0) return stack;
    return AiVisBombardPass(stack, actor, owner) ? -1 : stack;
}

// kBombDefendCall `call stack_fix` -> here. Entering, [esp] is the return address, [esp+4] the call's argument (veh_at's
// answer), [esp+0x30] the owner slot [esp+0x2C], [esp+0x64] action_destroy's veh_id [esp+0x60]. Each push moves the
// next operand by 4: the owner, the firer, the argument. cdecl: eax out; ebx, esi, edi, ebp kept (the scan's index and
// unit pointer ride in them); ecx and edx are dead after the call (the resolver: aivis.StubBombDefendT).
void __declspec(naked) StubBombDefendT()
{
    __asm {
        push dword ptr [esp + 0x30]
        push dword ptr [esp + 0x68]
        push dword ptr [esp + 0xC]
        call BombDefendT
        add  esp, 12
        ret
    }
}

// The offsets Thinker's scan walks: TableRange[clamp(Rules->artillery_max_rng, 1, MaxTableRange)] (veh_action.cpp
// action_destroy). The tables are path.h's, generated into thinker_pin.h.
static_assert(sizeof kTableRange / sizeof kTableRange[0] - kMaxTableRange == 1, "TableRange holds MaxTableRange + 1 counts");
static_assert(sizeof kTableOffsetX == sizeof kTableOffsetY, "the two offset tables have one length");
static_assert(static_cast<size_t>(kTableRange[kMaxTableRange]) <= sizeof kTableOffsetX / sizeof kTableOffsetX[0],
              "the scan's largest count fits the offset tables (the install checks thinker.dll's own too)");
int ArtyScanCount()
{
    int r = *reinterpret_cast<const int*>(At(kVA_RulesArtyMaxRng));
    if (r > static_cast<int>(kMaxTableRange)) r = static_cast<int>(kMaxTableRange);
    if (r < 1) r = 1;
    return kTableRange[r];
}

// fix 3: action_destroy's one mod_battle_fight call (kDuelCall). The repaired duel only (aivis.cpp DuelRun: a fair duel
// or BLOCK, VehAttackFlags = 2 around the battle): no refusal of its own (the 1.0.0 one stays stood down, owner
// 2026-12-05). Without the duel in force (a network host without bit 8) it is Thinker's own call, untouched.
int __cdecl WrapDuelFightT(int veh, int offset, int a3, int a4, int a5)
{
    AiVisDuelWatchT(veh, offset, kTableOffsetX, kTableOffsetY, ArtyScanCount());   // the debug counter (observation only)
    if (!AiVisDuelActive()) return g_battleFight(veh, offset, a3, a4, a5);
    return AiVisDuelRun(veh, offset, a3, a4, a5, reinterpret_cast<void*>(g_battleFight),
                        reinterpret_cast<void*>(g_thinkerVehSkip), kTableOffsetX, kTableOffsetY, ArtyScanCount());
}

// fix 3: the nerve gate. Live on the replay path: eax (the attacker's state word); EFLAGS dead. The stub keeps every
// register except esi, which the replayed instruction loads.
void __declspec(naked) StubNerveGateT()
{
    __asm {
        cmp  dword ptr [g_aivisInDuel], 0
        jne  in_duel
        mov  esi, dword ptr [ebp - 0xBC]
        jmp  dword ptr [g_tNerveResume]
    in_duel:
        jmp  dword ptr [g_tNerveJoin]
    }
}

// fix 4: Long Range Fire marks its mod_battle_fight calls
int __cdecl WrapArtyFightT(int veh, int offset, int a3, int a4, int a5)
{
    int* mark = AiVisAskHastyMark();
    const int saved = *mark;
    *mark = 1;
    int target[2];
    AiVisAskTargetSet(veh, offset, a3, target);       // the #134 rule re-reads this square at ask time (a3: table flag)
    const int r = g_battleFight(veh, offset, a3, a4, a5);
    *mark = saved;
    AiVisAskTargetRestore(target);
    return r;
}

// fix 4: Thinker computes the moves left later than this point, so the stub does it (as its haste block will).
int __cdecl AskHastyT(int atk, int f, int local, int ctype, int defUnitWord)
{
    if (*AiVisAskHastyMark() == 0) return 0;   // the common case: no Long Range Fire / redirect mark, no work
    int left = 0;
    if (atk >= 0 && atk < *reinterpret_cast<const int*>(At(0x009A64C8))) {
        const int speed = reinterpret_cast<int(__cdecl*)(int, int)>(At(kVA_EngineVehSpeed))(atk, 0);
        left = speed - g_vehs[atk * kVehSize + 0x28];
        if (left < 0) left = 0; else if (left > 999) left = 999;
    }
    return AiVisAskHasty(atk, f, local, ctype, left, static_cast<int16_t>(defUnitWord & 0xFFFF));
}

// kAskSite `movzx eax, byte [ebp-0xD0]` (kAskSiteLen bytes) -> here. Slots (5.6 frame, from its disassembly):
// [ebp-0xD8] attacker id (kWBf2AtkIdStore `mov [ebp-0xD8],esi`; from edi before 5.6.2), [ebp-0xF8] attacker faction
// (kWBf2AtkFactionStore, Vehs[atk].faction_id), [ebp-0x11C] MapWin owner (kWBf2MapWinOwnerStore, MapWin+0x23BD4; from
// edx, ecx before 5.6.2), [ebp-0xD4] combat_type (kWBf2CombatTypeLoad), [ebp-0x148] defender unit id (word,
// kWBf2DefUnitWord), [ebp-0xD0] the defending faction byte.
// 5.5 had the owner at -0x120, the unit word at -0x128 and the faction byte at -0x125.
void __declspec(naked) StubPreAttackT()
{
    __asm {
        pushad
        push dword ptr [ebp - 0x148]
        push dword ptr [ebp - 0xD4]
        push dword ptr [ebp - 0x11C]
        push dword ptr [ebp - 0xF8]
        push dword ptr [ebp - 0xD8]
        call AskHastyT
        add  esp, 0x14
        test eax, eax
        popad
        jnz  cancel
        movzx eax, byte ptr [ebp - 0xD0]
        jmp  dword ptr [g_tAskResume]
    cancel:
        mov  eax, 1
        jmp  dword ptr [g_tAskCancel]
    }
}

bool BytesAtT(const Witness& w)   // w.hex ("8B 45 ...") against thinker.dll + w.off
{
    const BYTE* p = g_base + w.off;
    const char* hex = w.hex;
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

// at_war(f1, v->faction_id) with v the unit the loop is looking at: "not at war" when f1 has never seen v's stack.
int __cdecl AtWarUnit(int f1, int f2, const BYTE* veh)
{
    const int r = B(g_atWar(f1, f2)) ? 1 : 0;
    if (!r || !AiVisFactionFiltered(f1)) return r;
    const ptrdiff_t off = veh - g_vehs;
    if (off < 0 || off % kVehSize != 0) return r;
    if (!AiVisHiddenStack(static_cast<int>(off / kVehSize), f1)) return r;
    AiVisStat(f1, aivisstats::kAtWar);
    return 0;
}

// has_pact(f1, Vehs[idx].faction_id) in allow_airdrop's loop: a unit f1 has never seen is no obstacle to a drop.
int __cdecl HasPactUnitIdx(int f1, int f2, int idx)
{
    const int r = B(g_hasPact(f1, f2)) ? 1 : 0;
    if (r || !AiVisFactionFiltered(f1)) return r;
    if (!AiVisHiddenStack(idx, f1)) return 0;
    AiVisStat(f1, aivisstats::kAirdropPact);
    return 1;
}

void __declspec(naked) StubHasPactIdxEbx()
{
    __asm {
        mov  eax, dword ptr [esp + 4]
        mov  edx, dword ptr [esp + 8]
        push ebx
        push edx
        push eax
        call HasPactUnitIdx
        add  esp, 12
        ret
    }
}

// The two stub flavours: the caller's unit pointer rides in a callee-saved register, which the stub forwards as a
// third argument. eax/ecx/edx are caller-saved in Thinker's code as in at_war itself.
void __declspec(naked) StubAtWarEbx()
{
    __asm {
        mov  eax, dword ptr [esp + 4]
        mov  edx, dword ptr [esp + 8]
        push ebx
        push edx
        push eax
        call AtWarUnit
        add  esp, 12
        ret
    }
}

void __declspec(naked) StubAtWarEsi()
{
    __asm {
        mov  eax, dword ptr [esp + 4]
        mov  edx, dword ptr [esp + 8]
        push esi
        push edx
        push eax
        call AtWarUnit
        add  esp, 12
        ret
    }
}

const StubSite kStubs[] = {
    // combat_move's artillery loop: `for (v = Vehs; v < Vehs + *VehCount; ++v)` -- v in ebx, movzx eax, byte [ebx+0xE]
    { kStubEbxSite, "ebx", &StubAtWarEbx, kStubEbxWitness, kStubEbxBytes, sizeof kStubEbxBytes },
    // move_upkeep's census: `veh = &Vehs[i]` in esi -- movzx eax, byte [esi+0xE] (the compare that jumps to this call)
    { kStubEsiSite, "esi", &StubAtWarEsi, kStubEsiWitness, kStubEsiBytes, sizeof kStubEsiBytes },
};

// Thinker's order_veh entry: aivis.cpp's bump, then Thinker's own function through the trampoline.
int __cdecl HookThinkerOrderVeh(int veh, int dir, int flag)
{
    if (AiVisBump(veh, dir)) return 0;
    return g_orderVehTramp(veh, dir, flag);
}

// Thinker's mod_enemy_veh entry (InstallThinkerAttackFlags): the 3 it stores in a network game only, stored in single
// player too, then Thinker's own function. A network game is left to Thinker's own store (the same value).
int __cdecl HookThinkerEnemyVeh(int veh)
{
    if (*reinterpret_cast<volatile int*>(At(kVA_MultiplayerActiveT)) == 0)
        *reinterpret_cast<volatile int*>(At(kVA_VehAttackFlagsT)) = 3;
    return g_enemyVehTramp(veh);
}

// Thinker's zone-of-control ports: Thinker's own function answers first; a nonzero answer is recomputed without the
// human factions' unseen hidden units when the setting is on (aivis.cpp ZocAdjust; same semantics as the engine's).
int __cdecl HookThinkerZocAny(int x, int y, int f) { return AiVisZocAdjust(0, g_zocAnyTramp(x, y, f), x, y, f); }
int __cdecl HookThinkerZocVeh(int x, int y, int f) { return AiVisZocAdjust(1, g_zocVehTramp(x, y, f), x, y, f); }
int __cdecl HookThinkerZocSea(int x, int y, int f) { return AiVisZocAdjust(2, g_zocSeaTramp(x, y, f), x, y, f); }

// Thinker's order_veh, the reveal after a zone-of-control refusal (veh_action.cpp: spot_loc on each unseen non-pact
// stack next to the target): a stack whose units are all exempt for the mover stays unrevealed (aivis.cpp
// ZocRevealSkips, the same rule as the engine's order_veh). GCC passes the three arguments in its outgoing slots
// [esp], [esp+4], [esp+8] and never pops them: a cdecl callee.
using FSpotLoc = void(__cdecl*)(int x, int y, int f);
FSpotLoc g_spotLocNext = nullptr;   // Thinker's spot_loc
void __cdecl WrapThinkerZocReveal(int x, int y, int f)
{
    if (!AiVisZocRevealSkips(x, y, f)) g_spotLocNext(x, y, f);
}
// order_veh's reveal after a failed partial-move roll (kSiteRollReveal, veh_action.cpp's loop over the target's 8
// BaseOffset neighbours after veh_scoot; aivis.cpp RollRevealSkips, the same rule as the engine's): the same cdecl call.
void __cdecl WrapThinkerRollReveal(int x, int y, int f)
{
    if (AiVisRollRevealSkips(x, y, f)) AiVisRollRevealSquare(x, y, f);   // the square explored, its stack left hidden
    else g_spotLocNext(x, y, f);
}

// ---- the route-finder: Thinker's own Path_find / Path_move / Path_zoc_path (5.6.2 on) -----------------------------
// Each occupancy stub replaces Thinker's test of the tile's unit bit and the branch it takes when the bit is clear
// (kPathFindOcc*Site: `test byte [tile+8], 2 ; je <no unit>`), or, in Path_move, the load and store of the tile's items
// in front of its `test al, 3 ; je` (kPathMoveOccSite: `mov eax, [tile+8] ; mov [esp+0x38], eax`; the slot keeps the items
// for the air unit's airbase test, so it holds the real value on every path). A tile with units whose whole stack is
// hidden from the pathing faction goes where Thinker sends a tile with none (kPath*Empty), with ZF set as its own test
// sets it there; every other tile goes on where Thinker's own code does (kPath*Resume), after the replayed instructions.
// Every register is kept. The pathing faction: Path_find's faction_id, the sixth stack argument, read through the
// pointer to its arguments that its realigned frame keeps at [ebp-0x44]; Path_move's veh.faction_id, which it keeps at
// [esp+0x2C] (its body never moves esp: a call of a `ret n` callee is followed by its `sub esp, n`). What each stub
// assumes at entry is measured by the resolver (thinker_resolve.py, group aivis.route) and held equal to this asm by
// test_thinker_pin_header.py: the tile register (the replayed instruction), the frame operands, and that the "no
// unit" target is also where Thinker sends an owner nibble of 8 or more (so it reads no register the stub could change).
void* g_tPathFindOcc1Resume = nullptr; void* g_tPathFindOcc1Empty = nullptr;
void* g_tPathFindOcc2Resume = nullptr; void* g_tPathFindOcc2Empty = nullptr;
void* g_tPathMoveOccResume = nullptr;  void* g_tPathMoveOccEmpty = nullptr;

int __cdecl PathTileHiddenT(const BYTE* tile, int faction) { return AiVisPathTileHidden(tile, faction); }

// Path_find, the final direction pick (tile in ecx)
__declspec(naked) void StubPathFindOcc1T()
{
    __asm {
        test  byte ptr [ecx + 8], 2
        jz    pf1_empty
        pushad
        mov   eax, dword ptr [ebp - 0x44]
        push  dword ptr [eax + 0x14]
        push  ecx
        call  PathTileHiddenT
        add   esp, 8
        test  eax, eax
        popad
        jz    pf1_unit
        cmp   eax, eax
    pf1_empty:
        jmp   dword ptr [g_tPathFindOcc1Empty]
    pf1_unit:
        test  byte ptr [ecx + 8], 2
        jmp   dword ptr [g_tPathFindOcc1Resume]
    }
}

// Path_find, the search loop (tile in edi)
__declspec(naked) void StubPathFindOcc2T()
{
    __asm {
        test  byte ptr [edi + 8], 2
        jz    pf2_empty
        pushad
        mov   eax, dword ptr [ebp - 0x44]
        push  dword ptr [eax + 0x14]
        push  edi
        call  PathTileHiddenT
        add   esp, 8
        test  eax, eax
        popad
        jz    pf2_unit
        cmp   eax, eax
    pf2_empty:
        jmp   dword ptr [g_tPathFindOcc2Empty]
    pf2_unit:
        test  byte ptr [edi + 8], 2
        jmp   dword ptr [g_tPathFindOcc2Resume]
    }
}

// Path_move's fallback (tile in ebx; the faction at [esp+0x2C], read after pushad)
__declspec(naked) void StubPathMoveOccT()
{
    __asm {
        test  byte ptr [ebx + 8], 3
        jz    pm_go
        pushad
        push  dword ptr [esp + 0x4C]
        push  ebx
        call  PathTileHiddenT
        add   esp, 8
        test  eax, eax
        popad
        jz    pm_go
        mov   eax, dword ptr [ebx + 8]
        mov   dword ptr [esp + 0x38], eax
        cmp   eax, eax
        jmp   dword ptr [g_tPathMoveOccEmpty]
    pm_go:
        mov   eax, dword ptr [ebx + 8]
        mov   dword ptr [esp + 0x38], eax
        jmp   dword ptr [g_tPathMoveOccResume]
    }
}

// Thinker's Path_zoc_path (thiscall, three stack arguments, `ret 0xC`): a __fastcall stand-in takes the same frame and
// passes ecx through untouched to the trampoline.
using FZocPathT = int(__fastcall*)(void* self, void* edx, int x, int y, int f);
FZocPathT g_zocPathTrampT = nullptr;
int __fastcall HookThinkerZocPath(void* self, void* edx, int x, int y, int f)
{
    return AiVisZocPathAdjust(g_zocPathTrampT(self, edx, x, y, f), x, y, f);
}

// ---- byte checks and writes ----------------------------------------------------------------------------------

bool TransfersTo(const BYTE* site, BYTE opcode, const BYTE* target)   // E8 call / E9 jmp with a rel32 to exactly target
{
    if (site[0] != opcode) return false;
    int32_t rel; memcpy(&rel, site + 1, 4);
    return site + 5 + rel == target;
}

bool IsCallTo(const BYTE* site, const BYTE* target) { return TransfersTo(site, 0xE8, target); }

bool WriteCode(BYTE* p, const void* bytes, size_t n)
{
    DWORD old;
    if (!VirtualProtect(p, n, PAGE_EXECUTE_READWRITE, &old)) return false;
    memcpy(p, bytes, n);
    VirtualProtect(p, n, old, &old);
    FlushInstructionCache(GetCurrentProcess(), p, n);
    return true;
}

bool Retarget(BYTE* site, void* fn)
{
    BYTE call[5] = { 0xE8 };
    const int32_t rel = static_cast<int32_t>(static_cast<BYTE*>(fn) - (site + 5));
    memcpy(call + 1, &rel, 4);
    return WriteCode(site, call, 5);
}

// Entry detour over `n` relocatable prologue bytes (5 <= n <= 16; the caller checked them): trampoline = those bytes +
// jmp back; entry = jmp hook, nop-filled.
void* DetourEntryN(BYTE* fn, size_t n, void* hook)
{
    if (n < 5 || n > 16) return nullptr;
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

// A mid-function jmp to a stub over `n` bytes at thinker.dll + off (nop-filled).
bool siteJmp(uint32_t off, size_t n, void* stub)
{
    BYTE patch[16];
    if (n < 5 || n > sizeof patch) return false;
    memset(patch, 0x90, sizeof patch);
    patch[0] = 0xE9;
    const int32_t rel = static_cast<int32_t>(static_cast<BYTE*>(stub) - (g_base + off + 5));
    memcpy(patch + 1, &rel, 4);
    return WriteCode(g_base + off, patch, n);
}

// the zoc_* entries hold their pinned prologues (the NearbyTiles immediates inside thinker.dll) and the call graph
// still ties them together: zoc_move -> zoc_sea, and order_veh's gate calls zoc_move twice in a row
bool ZocPortsLookRight(uintptr_t lo, uintptr_t hi)
{
    const BYTE* a = g_base + kModZocAny;
    const BYTE* v = g_base + kModZocVeh;
    const BYTE* s = g_base + kModZocSea;
    uint32_t immA, immS;
    memcpy(&immA, a + kModZocAnyImm, 4);
    memcpy(&immS, s + kModZocSeaImm, 4);
    if (memcmp(a, kZocAnyHead, sizeof kZocAnyHead) != 0 || immA < lo || immA >= hi) return false;
    if (memcmp(v, kZocVehHead, sizeof kZocVehHead) != 0) return false;
    if (memcmp(s, kZocSeaHead, sizeof kZocSeaHead) != 0 || immS < lo || immS >= hi) return false;
    if (!IsCallTo(g_base + kSiteZocMoveGate, g_base + kModZocMove)) return false;
    // zoc_move's body: mapsq, then the base test, then its one call to zoc_sea (scan its first 0xC0 bytes)
    bool seaCall = false;
    for (uint32_t i = 0; i + 5 <= 0xC0; ++i)
        if (IsCallTo(g_base + kModZocMove + i, s)) { seaCall = true; break; }
    return seaCall;
}

// ---- the network game's sync diagnostics: the reveal line ---------------------------------------------------------
void* g_tNetRevealResume = nullptr;

void __cdecl OnNetRevealT(int atk, int def, int before, int after) { NetSyncCombatReveal(atk, def, before, after); }

// kNetRevealSite (kNetRevealSiteLen bytes) -> here. [ebp-0xD8] = the attacker id (kWBf2AtkIdStore, its only write on
// any path to this site; the function rewrites the slot later, after a unit is removed); esi = veh_atk; cl = the
// defending faction; al = the byte Thinker writes; [esi+0x27] still the old one. Every register and EFLAGS kept.
__declspec(naked) void StubNetRevealT()
{
    __asm {
        pushfd
        pushad
        movzx edx, al
        push  edx
        movzx edx, byte ptr [esi + 0x27]
        push  edx
        movzx ecx, cl
        push  ecx
        push  dword ptr [ebp - 0xD8]
        call  OnNetRevealT
        add   esp, 16
        popad
        popfd
        mov   dword ptr [ebp - 0x160], edx
        mov   byte ptr [esi + 0x27], al
        jmp   dword ptr [g_tNetRevealResume]
    }
}

} // namespace

// The network game's sync diagnostics, Thinker side (netsync.cpp). The pinned build only, every site byte-checked;
// independent of the AI filter's groups (observation only), and run before InstallNetSync. Each piece goes in on its
// own and the line names each; a detour's continuation is stored before its jump is written.
namespace {
bool DetourSlot(uint32_t off, const BYTE* head, size_t n, void* hook, void** slot)
{
    BYTE* fn = g_base + off;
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
} // namespace

void InstallThinkerNetSync()
{
    uintptr_t lo, hi;
    if (!ThinkerLoaded()) return;                           // netsync.cpp's own line covers a game without Thinker
    if (!NetSyncOn()) return;                               // [UIMod] DebugLog off: no detour and no line (netsync.cpp)
    static const char kOff[] = "[uimod] thinker: network-game sync lines: NOT installed (not the supported Thinker "
                               "build: no per-faction points, bombard orders, reveals or resynch lines)\n";
    if (!ThinkerRange(&lo, &hi) || !ThinkerOnPin()) { UimodLog(kOff); return; }
    g_base = reinterpret_cast<BYTE*>(lo);
    const IMAGE_DOS_HEADER* dos = reinterpret_cast<const IMAGE_DOS_HEADER*>(g_base);
    const IMAGE_NT_HEADERS32* nt = reinterpret_cast<const IMAGE_NT_HEADERS32*>(g_base + dos->e_lfanew);
    if (nt->FileHeader.TimeDateStamp != kStamp || nt->OptionalHeader.SizeOfImage != kSizeOfImage) { UimodLog(kOff); return; }

    // the per-faction points: Thinker's two functions, as the engine's own hosts reach them
    const bool up = TransfersTo(At(kVA_EngineFactionUpkeep), 0xE9, g_base + kThinkerFactionUpkeep) &&
                    DetourSlot(kThinkerFactionUpkeep, kFactionUpkeepHead, sizeof kFactionUpkeepHead,
                               NetSyncUpkeepWrapper(), NetSyncUpkeepNext());
    const bool et = TransfersTo(At(kVA_EngineEnemyTurnSite), 0xE8, g_base + kThinkerEnemyTurn) &&
                    DetourSlot(kThinkerEnemyTurn, kEnemyTurnHead, sizeof kEnemyTurnHead, NetSyncEnemyTurnWrapper(),
                               NetSyncEnemyTurnNext());
    // the resynch: the 12 calls through Thinker's NetDaemon_synch pointer in its net_upkeep resynch switch
    uint32_t ptr = 0;
    memcpy(&ptr, g_base + kNetSynchPtr, 4);
    bool rs = ptr == reinterpret_cast<uintptr_t>(At(kVA_NetDaemonSynch));
    for (uint32_t site : kNetResynchCalls) {
        uint32_t abs = 0;
        memcpy(&abs, g_base + site + 2, 4);
        rs = rs && g_base[site] == 0xFF && g_base[site + 1] == 0x15 && abs == reinterpret_cast<uintptr_t>(g_base + kNetSynchPtr);
    }
    if (rs) NetSyncSetThinkerResynch(reinterpret_cast<uintptr_t>(g_base + kNetResynchCalls[0] + 6),
                                     reinterpret_cast<uintptr_t>(g_base + kNetResynchCalls[kNumResynchCalls - 1] + 6));
    // the bombard order: Thinker's action_destroy (the engine's is a jmp here)
    const bool od = TransfersTo(At(kVA_EngineDestroy), 0xE9, g_base + kThinkerDestroy) &&
                    DetourSlot(kThinkerDestroy, kDestroyHead, sizeof kDestroyHead, NetSyncDestroyWrapper(),
                               NetSyncDestroyNext());
    // the reveal: the battle wrapper first (it finishes the line), then the stub
    const bool bw = DetourSlot(kModBattleFight2, kBattleFight2Head, sizeof kBattleFight2Head, NetSyncBattleWrapper(),
                               NetSyncBattleNext());
    const bool reveal = BytesAtT(kWBf2AtkIdStore) && BytesAtT(kWNetRevealOldVis) && BytesAtT(kWNetRevealStore);
    bool rv = false;
    if (reveal) {
        static_assert(kNetRevealSiteLen >= 5 && kNetRevealSiteLen <= 16, "the reveal stub's jmp: 5..16 bytes");
        g_tNetRevealResume = g_base + kNetRevealResume;
        BYTE patch[16];
        memset(patch, 0x90, sizeof patch);
        patch[0] = 0xE9;
        const int32_t rel = static_cast<int32_t>(reinterpret_cast<BYTE*>(&StubNetRevealT) - (g_base + kNetRevealSite + 5));
        memcpy(patch + 1, &rel, 4);
        rv = WriteCode(g_base + kNetRevealSite, patch, kNetRevealSiteLen);
    }
    auto ok = [](bool b) { return b ? "installed" : "NOT installed (unexpected bytes)"; };
    Log("[uimod] thinker: network-game sync lines: upkeep points %s, ai points %s, resynch callers %s, bombard orders "
        "%s, combat reveal line %s (after the battle: %s)\n", ok(up), ok(et), ok(rs), ok(od), ok(rv), ok(bw));
}

void InstallThinkerArtilleryGroups();   // below

// The human route fix is off for this game, and why (one line; every state without the stubs says it). Without the
// stubs Thinker's route-finder reads the tile's real unit bit for every faction, so the AI's routes avoid unseen stacks
// too -- in every one of these states, whatever the AI perception filter's own line goes on to say (its planner half
// installs on its own checks, and the route rule is not part of it).
void RouteFixOff(const char* why)
{
    Log("[uimod] thinker: route-finder: the human route fix is OFF for this game (%s) -> a go-to still bends around unseen "
        "hidden units, and AI routes still avoid unseen stacks (the AI perception filter's planner half does not cover "
        "routes)\n", why);
}

// The single-player attack flags' one line when they are not set (InstallThinkerAttackFlags): every state that skips or
// fails the install says so, as the route fix does.
void AttackFlagsOff(const char* why)
{
    Log("[uimod] thinker: mod_enemy_veh's attack flags: NOT set in single player (%s) -> an automated unit's first "
        "attack after a load may not be fought (Thinker's own behaviour)\n", why);
}

// Both fixes that install on their own checks, off for a state the AI half's install leaves before them.
void ThinkerOwnFixesOff(const char* why)
{
    RouteFixOff(why);
    AttackFlagsOff(why);
}

// The human route fix in Thinker's own route-finder (and the AI's occupancy rule with it): three occupancy stubs. Pinned
// build only, and on its OWN checks (owner 2026-12-20): the fix is not part of the AI setting, so a failed check of the AI
// half below never drops it. The AI side follows the AI filter's real state by itself: PathTileHidden asks Enabled(), which
// answers false until the AI half reports itself installed, and the stubs then apply the human rule alone. Every check
// before any write; always exactly one line, which the aivis summary names.
__declspec(noinline) void InstallThinkerRoute()   // (noinline: the emulator tests run it from the built DLL)
{
    // the engine's callers reach Thinker's two functions, and each site holds its bytes
    const bool chk = IsCallTo(At(kVA_EnginePathFindSite), g_base + kThinkerPathFind) &&
                     IsCallTo(At(kVA_EnginePathMoveSite), g_base + kThinkerPathMove) &&
                     BytesAtT(kWPathFindOcc1) && BytesAtT(kWPathFindOcc2) && BytesAtT(kWPathMoveOcc);
    bool occ = false;
    if (chk) {
        g_tPathFindOcc1Resume = g_base + kPathFindOcc1Resume;  g_tPathFindOcc1Empty = g_base + kPathFindOcc1Empty;
        g_tPathFindOcc2Resume = g_base + kPathFindOcc2Resume;  g_tPathFindOcc2Empty = g_base + kPathFindOcc2Empty;
        g_tPathMoveOccResume = g_base + kPathMoveOccResume;    g_tPathMoveOccEmpty = g_base + kPathMoveOccEmpty;
        occ = siteJmp(kPathFindOcc1Site, kPathFindOcc1SiteLen, &StubPathFindOcc1T) &&
              siteJmp(kPathFindOcc2Site, kPathFindOcc2SiteLen, &StubPathFindOcc2T) &&
              siteJmp(kPathMoveOccSite, kPathMoveOccSiteLen, &StubPathMoveOccT);
        if (occ) AiVisThinkerPathInstalled();             // aivis.cpp: the stubs answer, and a host advertises bit 1
    }
    if (occ)
        Log("[uimod] thinker: route-finder (Thinker's own Path_find / Path_move): the human route fix is on (a go-to reads a "
            "tile whose whole stack is hidden from its faction as empty: always in single player, %s); an AI's routes do "
            "so only while the AI perception filter is in force\n",
            AiVisNetCarrierInstalled() ? "host bit 1 in a network game" : "never in a network game (no net carrier)");
    else
        RouteFixOff(chk ? "a write failed" : "a call or an occupancy test does not hold the expected "
                          UIMOD_THINKER_SUPPORTED_VERSION " bytes");
}

// The single-player attack flags under Thinker (owner 2026-12-24; Thinker's bug, the base-game fix's twin). Thinker's
// mod_enemy_veh (veh_turn.cpp) replaces enemy_veh and keeps its network-only `*VehAttackFlags = 3`. After a load in a
// fresh process the flags are 0 until the player gives an order, so an automated unit's attack is not fought
// (mod_battle_fight_2 returns at `!(*VehAttackFlags & 2)`, veh_combat.cpp) and Thinker's loop guard then skips the unit:
// it loses its turn (harness 2026-12-24: manage_player_units=0 through the engine fallback, and Thinker's default
// settings through combat_move's artillery branch, move.cpp). patches.yaml enemy_veh_attack_flags stores the 3 for the engine's enemy_veh; under Thinker that function
// no longer runs, so this entry detour stores it on mod_enemy_veh's way in -- where the engine stores it, before any
// fight on every path through the function (the engine fallback and Thinker's own combat_move both run inside it).
// The readers are the engine's: battle_fight_2's block skip at 0x506CCF and its return sequence from 0x507518 (and
// Thinker's port of them); a single-player order would have left the same 3. A network game is unchanged: Thinker's
// own store runs there and the detour writes nothing. Pinned build only, on its own checks, one line.
__declspec(noinline) void InstallThinkerAttackFlags()   // (noinline: as above)
{
    // enemy_veh's two engine call sites hold Thinker's write_calls to mod_enemy_veh, and its entry holds the bytes the
    // detour copies. Both call sites are dead under Thinker (enemy_turn's callers 0x528289 / 0x5295C0 are re-pointed to
    // mod_enemy_turn, and Console_veh_turn is Thinker's own): the compares prove which function Thinker aims them at,
    // not that they run. The live callers are Thinker's own (its Console_veh_turn and mod_enemy_turn), which the entry
    // detour covers wherever they call from.
    const bool chk = IsCallTo(At(kVA_EnemyTurnVehCall), g_base + kModEnemyVeh) &&
                     IsCallTo(At(kVA_ConsoleVehTurnCall), g_base + kModEnemyVeh) &&
                     memcmp(g_base + kModEnemyVeh, kModEnemyVehPrologue, sizeof kModEnemyVehPrologue) == 0;
    static_assert(kModEnemyVehDetourLen < sizeof kModEnemyVehPrologue, "the mod_enemy_veh check covers the copied bytes");
    if (chk)
        g_enemyVehTramp = reinterpret_cast<FEnemyVeh>(DetourEntryN(g_base + kModEnemyVeh, kModEnemyVehDetourLen,
                                                                   &HookThinkerEnemyVeh));
    if (g_enemyVehTramp)
        Log("[uimod] thinker: mod_enemy_veh's attack flags: set in single player too (an automated unit's first attack "
            "after a load is fought)\n");
    else
        AttackFlagsOff(chk ? "a write failed" : "mod_enemy_veh or its callers do not hold the expected "
                             UIMOD_THINKER_SUPPORTED_VERSION " bytes");
}

// The route-finder's zone of control in Thinker's own Path_zoc_path (the AI branch's owner rule, bits 0 and 10): after the
// AI half's checks, and only with Thinker's zoc_* ports detoured (bit 10 rides bit 9, which needs them: zoc_sea is the last
// of the three, written only after the other two).
__declspec(noinline) void InstallThinkerZocPath()   // (noinline: as above)
{
    const bool zocPorts = g_zocSeaTramp != nullptr;
    // its entry bytes, and every call of it is one of Path_find's
    bool zocChk = zocPorts && memcmp(g_base + kThinkerZocPath, kZocPathHead, sizeof kZocPathHead) == 0;
    for (uint32_t s : kZocPathCalls) zocChk = zocChk && IsCallTo(g_base + s, g_base + kThinkerZocPath);
    static_assert(kThinkerZocPathLen <= sizeof kZocPathHead, "the zoc_path detour copies only bytes it checks");
    if (zocChk) {
        g_zocPathTrampT = reinterpret_cast<FZocPathT>(DetourEntryN(g_base + kThinkerZocPath, kThinkerZocPathLen,
                                                                   &HookThinkerZocPath));
        if (g_zocPathTrampT) AiVisThinkerZocPathInstalled();   // aivis.cpp: bit 10 may now be in force
    }
    Log("[uimod] thinker: route-finder zone of control (Path_zoc_path) %s\n",
        g_zocPathTrampT ? "detoured (the AI rule: the setting, host bits 0 and 10)"
        : !zocPorts     ? "NOT detoured (Thinker's zoc_* ports are not) -> AI routes still avoid the zone of control of unseen hidden units"
                        : "NOT detoured (unexpected bytes or a failed write) -> AI routes still avoid the zone of control of unseen "
                          "hidden units");
}

void InstallThinkerAiVis()
{
    uintptr_t lo, hi;
    if (!ThinkerLoaded()) return;                       // no Thinker: aivis.cpp installed the engine halves
    if (!ThinkerRange(&lo, &hi)) {
        ThinkerOwnFixesOff("thinker.dll could not be read");
        AiVisSetThinkerGroups(false, false, false, false);
        return;
    }
    if (!ThinkerOnPin()) {                                     // reduced mode: nothing of ours touches thinker.dll
        UimodLog("[uimod] thinker: not the supported Thinker Mod build -> the AI perception filter is OFF for this game "
                 "(its Thinker half is measured on one build only; aivis.cpp Enabled() answers false)\n");
        ThinkerOwnFixesOff("not the supported Thinker Mod build");
        AiVisSetThinkerGroups(false, false, false, false);
        return;
    }
    g_base = reinterpret_cast<BYTE*>(lo);
    g_vehs = ModernCtlVehs();

    // the pin: this exact build
    const IMAGE_DOS_HEADER* dos = reinterpret_cast<const IMAGE_DOS_HEADER*>(g_base);
    const IMAGE_NT_HEADERS32* nt = reinterpret_cast<const IMAGE_NT_HEADERS32*>(g_base + dos->e_lfanew);
    if (nt->FileHeader.TimeDateStamp != kStamp || nt->OptionalHeader.SizeOfImage != kSizeOfImage) {
        Log("[uimod] thinker: thinker.dll (stamp 0x%08X, image 0x%X) is not the " UIMOD_THINKER_SUPPORTED_VERSION
            " build this mod was measured on (0x%08X, 0x%X) -> the AI perception filter is OFF for this game\n",
            static_cast<unsigned>(nt->FileHeader.TimeDateStamp), static_cast<unsigned>(nt->OptionalHeader.SizeOfImage),
            kStamp, kSizeOfImage);
        ThinkerOwnFixesOff("not the supported Thinker Mod build");
        AiVisSetThinkerGroups(false, false, false, false);
        return;
    }
    InstallThinkerRoute();                                      // the human route fix: on its own checks, whatever follows
    InstallThinkerAttackFlags();                                // the single-player attack flags: the same

    if (!AiVisCoreInstalled()) {
        UimodLog("[uimod] thinker: the AI perception filter's engine half is not installed -> its Thinker half is skipped too\n");
        AiVisSetThinkerGroups(false, false, false, false);
        return;
    }

    // the AI half: every check before any write
    const char* bad = nullptr;
    for (uint32_t s : kSitesNonAlly)     if (!IsCallTo(g_base + s, g_base + kNonAllyInTile)) bad = "a non_ally_in_tile call site";
    for (uint32_t s : kSitesStackSearch) if (!IsCallTo(g_base + s, g_base + kStackSearch))   bad = "a stack_search call site";
    for (uint32_t s : kSitesAllowCombat) if (!IsCallTo(g_base + s, g_base + kAllowCombat))   bad = "the allow_combat call site";
    for (const StubSite& st : kStubs)
        if (!IsCallTo(g_base + st.site, g_base + kAtWar) || memcmp(g_base + st.witness, st.bytes, st.n) != 0) bad = "a unit-loop at_war site";
    if (!IsCallTo(g_base + kSiteAirdropPact, g_base + kHasPact) ||
        memcmp(g_base + kAirdropPactWitness, kAirdropPactWitnessBytes, sizeof kAirdropPactWitnessBytes) != 0)
        bad = "allow_airdrop's has_pact site";
    // the detoured bytes, then the next opcode: it proves an instruction starts where the copy ends
    if (memcmp(g_base + kThinkerAirdrop, kThinkerAirdropPrologue, sizeof kThinkerAirdropPrologue) != 0)
        bad = "Thinker's action_airdrop prologue";
    if (!TransfersTo(At(kVA_EngineAirdrop), 0xE9, g_base + kThinkerAirdrop)) bad = "the engine's action_airdrop jump (not to Thinker's)";
    uint32_t ptr; memcpy(&ptr, g_base + kEnemyMovePtr, 4);
    if (ptr != reinterpret_cast<uintptr_t>(At(kVA_EngineEnemyMove))) bad = "Thinker's enemy_move pointer";
    if (memcmp(g_base + kOrderVeh, kOrderVehPrologue, sizeof kOrderVehPrologue) != 0) bad = "order_veh's prologue";
    // the engine's two Thinker-owned hosts must land on THESE entries (a third patch jumping elsewhere inside
    // thinker.dll would pass aivis.cpp's range check and leave the bump unreachable while the filter sites run)
    if (!TransfersTo(At(kVA_EngineOrderVeh), 0xE9, g_base + kOrderVeh)) bad = "the engine's order_veh jump (not to Thinker's order_veh)";
    if (!TransfersTo(At(kVA_EnemyVehCallSite), 0xE8, g_base + kModEnemyMove)) bad = "enemy_veh's call (not to Thinker's mod_enemy_move)";
    if (bad) {
        Log("[uimod] thinker: %s does not hold the expected " UIMOD_THINKER_SUPPORTED_VERSION " bytes (another mod on "
            "thinker.dll?) -> the AI perception filter is OFF for this game\n", bad);
        AiVisSetThinkerGroups(false, false, false, false);
        return;
    }

    g_battleFight = reinterpret_cast<FFight>(g_base + kModBattleFight);
    g_atWar       = reinterpret_cast<FDiplo>(g_base + kAtWar);
    g_hasPact     = reinterpret_cast<FDiplo>(g_base + kHasPact);
    g_nonAlly     = reinterpret_cast<FNonAlly>(g_base + kNonAllyInTile);
    g_stackSearch = reinterpret_cast<FStackSearch>(g_base + kStackSearch);
    g_allowCombat = reinterpret_cast<FAllowCombat>(g_base + kAllowCombat);

    // the bump first: without it a filtered unit walking into a hidden stack would attack it blind
    static_assert(kOrderVehLen == sizeof kOrderVehPrologue, "order_veh's detour copies exactly the bytes it checks");
    g_orderVehTramp = reinterpret_cast<FOrder>(DetourEntryN(g_base + kOrderVeh, kOrderVehLen, &HookThinkerOrderVeh));
    if (!g_orderVehTramp) {
        UimodLog("[uimod] thinker: order_veh detour failed -> the AI perception filter is OFF for this game\n");
        AiVisSetThinkerGroups(false, false, false, false);
        return;
    }
    int sites = 0;
    for (uint32_t s : kSitesNonAlly)     sites += Retarget(g_base + s, &WrapNonAllyInTile) ? 1 : 0;
    for (uint32_t s : kSitesStackSearch) sites += Retarget(g_base + s, &WrapStackSearch) ? 1 : 0;
    for (uint32_t s : kSitesAllowCombat) sites += Retarget(g_base + s, &WrapAllowCombat) ? 1 : 0;
    for (const StubSite& st : kStubs)    sites += Retarget(g_base + st.site, st.stub) ? 1 : 0;
    sites += Retarget(g_base + kSiteAirdropPact, &StubHasPactIdxEbx) ? 1 : 0;
    static_assert(kThinkerAirdropDetourLen < sizeof kThinkerAirdropPrologue, "the airdrop check covers the copied bytes");
    void* airdropTramp = DetourEntryN(g_base + kThinkerAirdrop, kThinkerAirdropDetourLen, AiVisAirdropWrapper());
    if (airdropTramp) AiVisAirdropSetNext(airdropTramp);
    else UimodLog("[uimod] thinker: action_airdrop detour failed -> airdrop diversion off under Thinker\n");
    // zone of control: Thinker's three ports onto the hidden-unit exemption (its planner and order_veh use these)
    const char* zocState = "NOT detoured";
    if (ZocPortsLookRight(lo, hi)) {
        static_assert(kModZocAnyImm + 4 <= kModZocAnyLen && kModZocSeaImm + 4 <= kModZocSeaLen &&
                      kModZocVehLen == sizeof kZocVehHead, "the ZOC detours copy the bytes they check");
        g_zocAnyTramp = reinterpret_cast<FZoc>(DetourEntryN(g_base + kModZocAny, kModZocAnyLen, &HookThinkerZocAny));
        if (g_zocAnyTramp) g_zocVehTramp = reinterpret_cast<FZoc>(DetourEntryN(g_base + kModZocVeh, kModZocVehLen, &HookThinkerZocVeh));
        if (g_zocVehTramp) g_zocSeaTramp = reinterpret_cast<FZoc>(DetourEntryN(g_base + kModZocSea, kModZocSeaLen, &HookThinkerZocSea));
        // the three are installed in order and each only after the one before it, so the count names which stand
        const int zocDone = (g_zocAnyTramp ? 1 : 0) + (g_zocVehTramp ? 1 : 0) + (g_zocSeaTramp ? 1 : 0);
        if (zocDone == 3) {
            zocState = "detoured";
            AiVisThinkerZocInstalled();                         // aivis.cpp: the human-mover rule may now be in force
            // order_veh's reveal after a refused move: only with the three ports in (the rule it follows is theirs)
            bool revealOk = false;
            if (IsCallTo(g_base + kSiteZocReveal, g_base + kSpotLoc)) {
                g_spotLocNext = reinterpret_cast<FSpotLoc>(g_base + kSpotLoc);
                revealOk = Retarget(g_base + kSiteZocReveal, &WrapThinkerZocReveal);
            }
            if (revealOk)
                zocState = "detoured, refused-move reveal re-pointed";
            else
                UimodLog("[uimod] thinker: order_veh's zone-of-control reveal does not hold the expected "
                         UIMOD_THINKER_SUPPORTED_VERSION " call -> a refused move still reveals unseen cloaked units next "
                         "to its target\n");
        } else {
            if (zocDone > 0) zocState = "PARTIALLY detoured";
            Log("[uimod] thinker: zoc_* detour failed after %d of 3 (zoc_any %s, zoc_veh %s, zoc_sea %s) -> "
                "undetected hidden units still exert zone of control on Thinker's AI%s\n", zocDone,
                g_zocAnyTramp ? "detoured" : "not", g_zocVehTramp ? "detoured" : "not", g_zocSeaTramp ? "detoured" : "not",
                zocDone > 0 ? " through the ones not detoured" : "");
        }
    } else {
        UimodLog("[uimod] thinker: zoc_* do not hold the expected " UIMOD_THINKER_SUPPORTED_VERSION " bytes -> undetected hidden "
                 "units still exert zone of control on Thinker's AI\n");
    }
    // order_veh's reveal after a failed partial-move roll: independent of the ports above (it reads no zoc_* answer)
    bool rollOk = false;
    if (IsCallTo(g_base + kSiteRollReveal, g_base + kSpotLoc)) {
        g_spotLocNext = reinterpret_cast<FSpotLoc>(g_base + kSpotLoc);
        rollOk = Retarget(g_base + kSiteRollReveal, &WrapThinkerRollReveal);
    }
    if (!rollOk)
        UimodLog("[uimod] thinker: order_veh's failed-move reveal does not hold the expected " UIMOD_THINKER_SUPPORTED_VERSION
                 " call -> a failed partial move still reveals unseen cloaked units around its target\n");
    const uint32_t wrapper = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(AiVisEnemyMoveWrapper()));
    const bool ptrOk = WriteCode(g_base + kEnemyMovePtr, &wrapper, 4);

    const unsigned total = static_cast<unsigned>(sizeof kSitesNonAlly / 4 + sizeof kSitesStackSearch / 4 +
                                                 sizeof kSitesAllowCombat / 4 + sizeof kStubs / sizeof kStubs[0] + 1);
    const bool partial = static_cast<unsigned>(sites) != total || !ptrOk;
    Log("[uimod] thinker: AI perception filter ported into thinker.dll " UIMOD_THINKER_SUPPORTED_VERSION "%s: %d/%u planner sites re-pointed "
        "(non_ally_in_tile, stack_search, allow_combat, two unit-loop at_war stubs, allow_airdrop's pact check), order_veh bump detoured (trampoline %p), "
        "engine enemy_move pointer %s, airdrop diversion on Thinker's action_airdrop %s, zone of control (zoc_any/veh/sea) %s -> Thinker's AI plans against the units it has actually seen\n",
        partial ? " PARTIALLY (a write failed; some planner paths still see hidden units)" : "", sites, total,
        g_orderVehTramp, ptrOk ? "wrapped" : "NOT wrapped (write failed)", airdropTramp ? "detoured" : "NOT detoured",
        zocState);
    InstallThinkerZocPath();                                    // the route-finder's zone of control
    InstallThinkerArtilleryGroups();                            // the 1.0.1 groups: each byte-checked on its own
    AiVisThinkerHalfInstalled();                                // aivis.cpp Enabled(): under Thinker the filter needs this half
}

// The 1.0.1 groups' Thinker halves (pinned to the build by the checks above; each group all-or-nothing; every check of
// every group runs before any of them writes). Under Thinker fix 1 is not installed (owner 2026-11-24): Thinker's own
// attacker reveal runs. Fixes 2 and 3 are back on the pinned 5.6.2 (owner 2026-12-23; design: matikij's PR 18); fix 4
// is as it was.
void InstallThinkerArtilleryGroups()
{
    // fix 2: the scan's stack_fix call, its sign test, the owner and firer slots the stub reads
    const bool chk2 = IsCallTo(g_base + kBombDefendCall, g_base + kThinkerStackFix) &&
                      TransfersTo(At(kVA_EngineStackFix), 0xE9, g_base + kThinkerStackFix) &&
                      BytesAtT(kWBombDefendArg) &&      // the call's one argument: mov [esp], eax (veh_at's answer)
                      BytesAtT(kWBombDefendTest) &&     // its answer's sign test: test eax,eax ; js (the stub's -1 takes it)
                      BytesAtT(kWBombDefendOwner) &&    // the territory owner, [esp+0x2C]
                      BytesAtT(kWBombDefendFirer);      // the firer, [esp+0x60]
    // fix 3: the duel's combat call, Thinker's veh_skip (a BLOCK spends the firer's moves with it: only when the engine's
    // veh_skip jump lands THERE), the offset tables, and the nerve gate
    g_thinkerVehSkip = TransfersTo(At(kVA_EngineVehSkip), 0xE9, g_base + kThinkerVehSkip)
                     ? reinterpret_cast<FVehSkipT>(g_base + kThinkerVehSkip) : nullptr;
    // uimod's copies of path.h's tables are the ones thinker.dll reads: the scan's three (action_destroy) and the two
    // mod_battle_fight turns the duel's offset into its target square with (its own copies: `const int` arrays)
    // ... and the scan's largest count, read from thinker.dll's own TableRange (its MaxTableRange entry), fits uimod's
    // offset arrays: memcmp compares only as many entries as uimod holds, so a short uimod table would pass it alone
    int range[sizeof kTableRange / sizeof kTableRange[0]] = {};
    memcpy(range, g_base + kTableRangeAt, sizeof range);
    const bool fits = range[kMaxTableRange] > 0 &&
                      static_cast<size_t>(range[kMaxTableRange]) <= sizeof kTableOffsetX / sizeof kTableOffsetX[0];
    const bool tables = fits && memcmp(g_base + kTableOffsetXAt, kTableOffsetX, sizeof kTableOffsetX) == 0 &&
                        memcmp(g_base + kTableOffsetYAt, kTableOffsetY, sizeof kTableOffsetY) == 0 &&
                        memcmp(g_base + kTableRangeAt, kTableRange, sizeof kTableRange) == 0 &&
                        memcmp(g_base + kFightOffsetXAt, kTableOffsetX, sizeof kTableOffsetX) == 0 &&
                        memcmp(g_base + kFightOffsetYAt, kTableOffsetY, sizeof kTableOffsetY) == 0;
    const bool chk3 = chk2 && g_thinkerVehSkip != nullptr && IsCallTo(g_base + kDuelCall, g_base + kModBattleFight) &&
                      TransfersTo(At(kVA_EngineDestroy), 0xE9, g_base + kThinkerDestroy) && tables &&
                      BytesAtT(kWNerveSite) && BytesAtT(kWNerveJoin) &&
                      BytesAtT(kWNerveJoinNext);   // the join goes on: mov edx,[eax] ; mov eax,[ebp-0xBC]
    const bool chk4 = IsCallTo(g_base + kArtySpCall, g_base + kModBattleFight) &&
                      IsCallTo(g_base + kArtyNetCall, g_base + kModBattleFight) &&
                      BytesAtT(kWAskSite) && BytesAtT(kWAskJne) &&
                      BytesAtT(kWAskCancel) &&
                      BytesAtT(kWBf2AtkIdStore) &&        // the attacker id, [ebp-0xD8]
                      BytesAtT(kWBf2CombatTypeLoad) &&    // combat_type, [ebp-0xD4] (mov eax,[ebp-0xD4])
                      BytesAtT(kWBf2DefUnitWord) &&       // the defender's unit id word, [ebp-0x148]
                      BytesAtT(kWBf2MapWinOwnerStore) &&  // MapWin's owner, [ebp-0x11C]
                      BytesAtT(kWBf2AtkFactionStore) &&   // the attacker's faction, [ebp-0xF8]
                      AiVisAskTablesOk();                 // the engine offset tables the target square is read from

    bool ok2 = false, ok3 = false, ok4 = false;
    if (chk2) {
        g_thinkerStackFix = reinterpret_cast<FStackFixT>(g_base + kThinkerStackFix);
        ok2 = Retarget(g_base + kBombDefendCall, &StubBombDefendT);
    }
    if (chk3 && ok2) {
        g_tNerveResume = g_base + kNerveResume;
        g_tNerveJoin = g_base + kNerveJoin;
        // the wrapper first (the duel itself runs only once AiVisSetThinkerGroups reports this group on; until then the
        // wrapper is Thinker's own call), the nerve gate last: a failed write leaves nothing half-active
        static_assert(kNerveSiteLen >= 5 && kNerveSiteLen <= 16, "the nerve gate's jmp: 5..16 bytes");
        ok3 = Retarget(g_base + kDuelCall, &WrapDuelFightT) && siteJmp(kNerveSite, kNerveSiteLen, &StubNerveGateT);
    }
    if (chk4) {
        g_tAskResume = g_base + kAskResume;
        g_tAskCancel = g_base + kAskCancel;
        // the marks first (a mark nobody consumes is reset by its own wrapper), the ask stub last
        ok4 = Retarget(g_base + kArtySpCall, &WrapArtyFightT) && Retarget(g_base + kArtyNetCall, &WrapArtyFightT) &&
              siteJmp(kAskSite, kAskSiteLen, &StubPreAttackT);
    }
    if (!chk2 || !chk3 || !chk4)
        Log("[uimod] thinker: 1.0.1 byte checks: bombard scan %s, duel %s, hasty ask %s (a failed group stays as Thinker "
            "has it)\n", chk2 ? "ok" : "FAILED", chk3 ? "ok" : !chk2 ? "skipped (it needs the bombard scan)" :
            !g_thinkerVehSkip ? "FAILED (the engine's veh_skip jump is not to Thinker's veh_skip)" :
            !tables ? "FAILED (thinker.dll's offset tables are not uimod's: the duel would aim at another square)" : "FAILED",
            chk4 ? "ok" : "FAILED");
    if ((chk2 && !ok2) || (chk3 && ok2 && !ok3))
        UimodLog("[uimod] thinker: 1.0.1 groups: a code WRITE failed after the byte checks passed\n");
    AiVisSetThinkerGroups(false, ok2, ok3, ok4);   // fix 1: Thinker's own under Thinker (never installed here)
}
