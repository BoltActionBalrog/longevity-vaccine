// Diagnostic: the world map's window shown / hidden / closed, with the caller. See mapvis.cpp.
#pragma once

#include <cstddef>

void InstallMapVisDiag();
// The map window and its parents as they are now ("<addr> flags <f> [HIDDEN] <- ..."), plus the editor state.
// True = Win_is_visible would say visible.
bool MapVisDescribe(char* out, size_t n);
