// uimod AI perception filter -- the AI no longer knows where cloaked / deep-pressure-hull /
// scenario-invisible units are unless it has actually spotted them. See aivis.cpp.
#pragma once

// The per-turn counters (aivisstats_core.h): one changed answer of `kind` (aivisstats::Kind) by faction f; and the
// message-hook poll that writes a finished turn's lines (wheel.cpp). Observation only.
void AiVisStat(int f, int kind);
void AiVisStatsPoll();
void AiVisStatsGameEnd();   // a desktop teardown: close the turn in progress, write it, and open no turn until the
                            // next desktop_init (AiVisOnGameStart), the main menu, or a counted decision

// Install the hooks. Call once from Init(). Touches no patcher artifact (works on the PRACX-patched
// and the unpatched exe alike); every site is byte-checked and the feature self-disables on a mismatch.
void InstallAiVisibility();

// The LOCAL setting ([UIMod] AiRespectsCloak in Alpha Centauri.ini; default 1). In a network game the
// host's value, carried in its NEXT-UPKEEP broadcast, overrides this for the session.
int  AiVisGetLocal();
void AiVisSetLocal(int on);      // live-apply (no persist)
void AiVisSaveLocal();           // persist the current local value
constexpr int kAiVisDefault = 1;

// "Cloaked Transport Hides Its Cargo" ([UIMod] CloakedTransportHidesCargo; default 1): the engine reveals a
// hidden stack that holds more than one unit; with this on, units loaded in a cloaked / deep-pressure-hull
// transport are not counted, so the transport and its cargo are spotted (or not) as a single unit. Changes
// spotting for every observer; in a network game the host's value applies.
int  AiVisGetCargoOne();
void AiVisSetCargoOne(int on);   // live-apply (no persist)
void AiVisSaveCargoOne();
constexpr int kCargoOneDefault = 1;

// "Show Alert Icon on Detected Cloaked Units" ([UIMod] CloakAlertIcon; default 1): the red exclamation mark on
// the unit flag -- your own cloaked units another faction has spotted, and foreign cloaked units you have.
// Display only: nothing to agree on in network games.
int  AiVisGetMark();
void AiVisSetMark(int on);       // live-apply (no persist)
void AiVisSaveMark();
constexpr int kCloakMarkDefault = 1;

// "Air Drops Divert Around Unseen Defenders" ([UIMod] AirdropDiversion; default 1; a top-level row, not under the
// cloak parent: it covers fog of war too). A combat unit air-dropped onto a stack its faction cannot see lands on a
// free neighbouring square and reveals the stack, instead of the base game's refusal that gave the stack away. It
// changes how a drop resolves for every faction, so a network game follows the host's value.
int  AiVisGetAirdrop();
void AiVisSetAirdrop(int on);    // live-apply (no persist)
void AiVisSaveAirdrop();
constexpr int kAirdropDivertDefault = 1;

// ---- for the Thinker half (thinkeraivis.cpp) -------------------------------------------------------
bool  AiVisCoreInstalled();                 // the engine half (filter sites) installed
bool  AiVisHiddenKindVeh(int id);           // the unit is a hidden kind (cloak, deep pressure hull, scenario-invisible)
void  AiVisThinkerHalfInstalled();          // thinkeraivis.cpp: the Thinker half is in (pinned build only)
bool  AiVisForcedOff();                     // the filter cannot be in force this session, whatever the checkbox says
bool  AiVisAirdropInstalled();              // the air-drop diversion's detour is in (not under an unsupported Thinker)
bool  AiVisFactionFiltered(int f);          // the setting in force says ON and f is an AI faction the filter applies to
bool  AiVisHiddenStack(int vehId, int f);   // the stack holding vehId is hidden from f (the user's rule; see aivis.cpp)
bool  AiVisTileHidden(int x, int y, int f); // the stack on (x, y) is hidden from f; false for an empty tile
int   AiVisBump(int veh, int dir);          // a filtered AI unit stepping into an unseen hidden stack: spot it and clear the
                                            // order; 1 = handled (the caller returns 0 from order_veh), 0 = proceed
void* AiVisEnemyMoveWrapper();              // the viewer-setting wrapper around the engine's enemy_move
void* AiVisAirdropWrapper();                // the airdrop-diversion wrapper (cdecl veh, tx, ty, flags), for a detour on
                                            // Thinker's own action_airdrop
void  AiVisAirdropSetNext(void* next);      // the function the wrapper continues to (Thinker's trampoline); arms the group
// ---- 1.0.1 groups (work\briefs\cloak-filter-1.0.1-spec.md); the Thinker halves in thinkeraivis.cpp call these ----
int   AiVisBombardPass(int stack, int actor, int owner);   // fix 2 under Thinker 5.6.1 on: 1 = the counter-battery scan
                                            // passes this stack by (an undetected one, or one that cannot take a fair
                                            // duel); owner = the territory owner the scan compares with, -1 = any
bool  AiVisDuelActive();                    // fix 3: the duel repair is in force (bit 8, installed)
void  AiVisDuelWatchT(int veh, int offset, const int* tableX, const int* tableY, int count);   // the counter-battery
                                            // call's debug counter (aivisstats kPillage): a filtered AI firer's shot at a
                                            // stack it has never seen -- 0 while bit 6 is in force (observation only)
extern int g_aivisInDuel;                   // nonzero while a repaired bombard duel runs (the naked nerve gates read it)
int   AiVisDuelRun(int veh, int offset, int a3, int a4, int a5, void* next, void* vehSkip, const int* tableX,
                   const int* tableY, int count);   // fix 3 under Thinker: a fair duel or BLOCK through `next` (Thinker's
                                            // mod_battle_fight); the target from Thinker's offset tables, offsets 1..count-1;
                                            // a BLOCK spends the firer's moves with vehSkip (Thinker's veh_skip) and marks
                                            // it HAS_MOVED
int   AiVisAskHasty(int atk, int f, int local, int ctype, int movesLeft, int defUnit);   // fix 4: 1 = cancel
int*  AiVisAskHastyMark();                           // fix 4: the one-shot mark (1 = Long Range Fire, 2 = redirect)
bool  AiVisAskTablesOk();                      // fix 4: battle_fight reads the engine's offset tables the target uses
void  AiVisAskTargetSet(int veh, int offset, int table, int saved[2]);   // fix 4: the marked fight's target square
                                                     // (attacker + battle_fight's offset/table flag); `saved` = old one
void  AiVisAskTargetRestore(const int saved[2]);      // fix 4: put the saved target back after the fight
void  AiVisSetThinkerGroups(bool reveal, bool bombard, bool duel, bool ask);   // the Thinker halves that installed
                                                     // (reveal is always false: fix 1 is Thinker's own under Thinker)
void  __cdecl AiVisOnGameStart(unsigned ret);        // desktop_init (prefs.cpp's build hook; ret = its return address):
                                                     // forget the last session's masks at a real game start / load
int   AiVisZocAdjust(int kind, int r, int x, int y, int f);   // zone of control, the hidden-unit exemption: `r` is the original
                                            // zoc function's answer (kind 0 = zoc_any, 1 = zoc_veh, 2 = zoc_sea semantics);
                                            // a nonzero r is recomputed without the unseen hidden units a rule in force
                                            // exempts (aivis.cpp ZocRules: the owner rule rides the cloak setting's net bit,
                                            // the human-mover rule host bit 9)
bool  AiVisZocRevealSkips(int x, int y, int f);   // order_veh's reveal after a refused move: true = leave the stack on
                                            // (x, y) unrevealed (all its units are exempt for the mover f)
bool  AiVisRollRevealSkips(int x, int y, int f);  // order_veh's reveal after a failed partial-move roll: true = leave
                                            // (x, y)'s stack unrevealed (a hidden stack; human f; no base)
void  AiVisRollRevealSquare(int x, int y, int f); // ... and then explore its square as spot_loc does (not its stack)
void  AiVisThinkerZocInstalled();            // thinkeraivis.cpp: Thinker's zoc_* ports are detoured (the human-mover
                                            // rule needs them under Thinker: its order_veh calls those)
// The route-finder's rules, for Thinker's own route-finder (thinkeraivis.cpp; Thinker 5.6.2 replaces the engine's):
int   AiVisPathTileHidden(const unsigned char* tile, int faction);   // nonzero = the occupancy test reads this tile as
                                            // empty (its whole stack hidden from the pathing faction, whose rule is in force)
int   AiVisZocPathAdjust(int r, int x, int y, int f);   // Path::zoc_path's answer r, with the AI branch's owner rule
                                            // (bit 0 + bit 10) applied, as the engine's hook does
void  AiVisThinkerZocPathInstalled();        // thinkeraivis.cpp: Thinker's Path_zoc_path is detoured (bit 10 may be in force)
void  AiVisThinkerPathInstalled();           // thinkeraivis.cpp: all three occupancy stubs are in: AiVisPathTileHidden answers,
                                            // and a host advertises bit 1
bool  AiVisNetCarrierInstalled();            // the host's settings reach the other machines (without it bit 1 is off there)
