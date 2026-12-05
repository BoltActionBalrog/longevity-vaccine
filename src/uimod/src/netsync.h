// uimod network-game sync diagnostics: uimod.log lines that two machines' logs can be diffed by
// (work\scripts\compare_net_logs.py). Observation only, network games only. See netsync.cpp, netsync_core.h.
#pragma once

#include <cstdint>

// [UIMod] DebugLog=1 (read once per process): the only switch of these lines. Off, nothing is installed and nothing
// is written (the host's settings-mask line through NetSyncLog excepted). Both installers ask it before any detour,
// byte check or line (InstallThinkerNetSync after its own "is thinker.dll loaded" test).
bool NetSyncOn();

// Install the engine-side hooks (do_checksums, NetDaemon_synch; without Thinker also net_upkeep's two per-faction
// calls). After InstallThinkerNetSync: under the pinned Thinker the per-faction points are its detours.
void InstallNetSync();

// The buffered lines out to uimod.log: NetSyncFlush from the message-hook poll (a fuller buffer, or 2 s since the
// last write), NetSyncFlushNow at a desktop teardown.
void NetSyncFlush();
void NetSyncFlushNow();

// ---- for aivis.cpp ----
// A line of the network diagnostics written elsewhere (the host's "settings mask sent" line): through the same log.
void NetSyncLog(const char* line);
// One bombard-scan decision (aivis.cpp BombardScan): `skip` = -1 or the aivisstats::Kind the stack is passed by
// for; `game` = the original stack_check's answer.
void NetSyncBombard(int actor, int stack, int skip, int game);

// ---- for thinkeraivis.cpp (the pinned Thinker 5.6) ----
// Thinker's reveal of an attacker to its defender (5.6 veh_combat.cpp:1711): the attacker's visibility byte
// before the write and the byte written. The line is finished when mod_battle_fight_2 returns (the battle wrapper).
void NetSyncCombatReveal(int atk, int defFaction, int before, int written);
// Entry-detour wrappers (cdecl, the detoured function's own arguments) and the slots their continuations go in --
// filled BEFORE the jump is written: faction_upkeep(f), mod_enemy_turn(f), mod_battle_fight_2 (7 args),
// action_destroy(veh, item, x, y).
void*  NetSyncUpkeepWrapper();
void*  NetSyncEnemyTurnWrapper();
void*  NetSyncBattleWrapper();
void*  NetSyncDestroyWrapper();
void** NetSyncUpkeepNext();
void** NetSyncEnemyTurnNext();
void** NetSyncBattleNext();
void** NetSyncDestroyNext();
// The return addresses of the 12 NetDaemon_synch calls of Thinker's net_upkeep resynch switch (process addresses).
void   NetSyncSetThinkerResynch(uintptr_t lo, uintptr_t hi);
