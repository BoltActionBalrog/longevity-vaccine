// thinkeraivis.h -- the AI perception filter's Thinker half (PRACX + Thinker target). See thinkeraivis.cpp.
#pragma once

// Port aivis.cpp's filter and bump into the pinned thinker.dll's own planner. Call after InstallThinkerCompat() (decides
// whether thinker.dll is loaded) and InstallAiVisibility() (the predicate, the setting, the engine half). A no-op
// without thinker.dll; self-disables with one log line on any other Thinker build or any unexpected byte.
void InstallThinkerAiVis();

// The network game's sync diagnostics, Thinker side (netsync.cpp): per-faction fingerprint points on Thinker's
// faction_upkeep / mod_enemy_turn, and the line for its reveal of a hidden attacker. Pinned build only; before
// InstallNetSync().
void InstallThinkerNetSync();
