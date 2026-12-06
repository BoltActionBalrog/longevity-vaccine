#pragma once

// Drop-in HD unit markers: <game>\terrain\flags_x8.pcx (the 28 markers at 8x, FLAGS.PCX's palette and indices) replaces
// the box with the health bar beside every unit, and the shadow behind it that marks a stack. Byte-checked; installed
// only where the Longevity Preferences tab is and the pack is usable. Switched off, it holds no art. See flaghd.cpp.

constexpr int kFlagHdDefault = 1;     // [UIMod] FlagHD

void InstallFlagHd();
bool FlagHdAvailable();
int  FlagHdGet();
void FlagHdSet(int on);               // live: the map, the HUD and the base screen repaint
void FlagHdSave();
