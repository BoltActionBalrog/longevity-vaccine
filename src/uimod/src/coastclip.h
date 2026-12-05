#pragma once

#include <windows.h>

// Uranium (and geothermal) art no longer leaves cut-off pieces floating in the sea beside a coast tile (base-game
// bug): the overhang past the tile's upper edges is taken back where it lies over sea or a neighbour's shore water.
// Byte-checked, cave-free, both exes. See coastclip.cpp / coastclip_core.h.
void InstallCoastClip();

// A map canvas's content was moved by (dx, dy) outside the engine's own scroll copy (mapscroll.cpp's smooth scroll):
// the shore records move with it. buffer = the canvas Buffer (Console GraphicWin +0x444).
void CoastClipCanvasShifted(const void* buffer, int dx, int dy);

// True when the call at site (MapWin_draw_map's self-copy, 0x46A93B) is the coast clip's re-pointed one.
bool CoastClipOwnsSelfBlit(const BYTE* site);
