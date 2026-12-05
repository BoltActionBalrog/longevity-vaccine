// coastclip.cpp -- uranium / geothermal art leaves half-dots floating in the sea beside a coast (base-game bug).
//
// MapWin_gen_terrain_poly 0x4632D0 (cdecl; tile x, y = its 7th / 8th args, [ebp+0x20] / [ebp+0x24]; the tile's
// diamond is in the global POINT[4] 0x7D3C08, left/top/right/bottom, written by the corner loop from 0x4640BC before
// the calls below and only read by what runs between them; its mean corner lift in the local [ebp-0x40], which the
// territory-border pass reuses as a flag after the overlay, 0x465198 / 0x4652A4) draws a tile with
//   0x464DE3  call Sprite_blit_scaled_core 0x5E4B9A (thiscall, ecx = g_uranium_sprite 0x78A700 or
//             g_geothermal_sprite 0x78A72C; dest, key, x, y; RET 0x10) -- the landmark overlay, unclipped;
//   0x46547C  call Texture_draw_coast_2 0x623F80 (thiscall, ecx = 0x7A7820; dest, polygon, ..., count 4, ...;
//             RET 0x20) -- once per coast quadrant (0..3, the polygon at [ebp-0x2E8] + 0x20 each), after the
//             overlay: the shore water inside the tile.
// Both rel32s are re-pointed at thunks that run the original call between the coastclip_core.h steps (see there for
// the rule; the coast runs twice only where Shore records). Measured on the real engine under Unicorn:
// work\tests\test_coastclip_emu.py. Its 2nd arg [ebp+0xC] is the Console (0 for the callers that draw a lone tile);
// with one, the caller placed the tile by MapWin_tile_to_pixel 0x462F00, whose row term (y - top - 1) * stepY +
// offY is where the view's grid has the tile's flat top (BeforeBlit's gridTop).
// A third rel32 moves the shore records with the canvas when the map scrolls:
//   0x46A93B  call Buffer_copy_4 0x5DFF00 in MapWin_draw_map (thiscall, this = the canvas; dst = the same canvas,
//             srcX, srcY, dstX, dstY, w, h; RET 0x1C) -- the scroll path's self-copy: content moves by
//             (dstX - srcX, dstY - srcY). mapscroll.cpp's own shift (smooth scrolling) calls CoastClipCanvasShifted.
//
// The canvas is read the way the engine's own primitives address it (Buffer: data +0x54, stride +0x4A8, w +0x80,
// h +0x84 negative = top-down). A buffer the rule cannot address that way (a DirectDraw surface at +0x58, a
// bottom-up DIB, no bits) is left exactly as the engine drew it.
#include "coastclip.h"
#include "coastclip_core.h"

#include <windows.h>
#include <cstdint>
#include <cstring>

void UimodLog(const char* msg);

namespace {

constexpr uintptr_t kImageBase = 0x00400000;
BYTE* At(uintptr_t va) { return reinterpret_cast<BYTE*>(GetModuleHandleA(nullptr)) + (va - kImageBase); }
template <typename T> T RdP(const BYTE* p) { T v; memcpy(&v, p, sizeof v); return v; }

constexpr uintptr_t kVA_BlitCall = 0x464DE3, kVA_Blit = 0x5E4B9A;
constexpr uintptr_t kVA_CoastCall = 0x46547C, kVA_Coast = 0x623F80;
constexpr uintptr_t kVA_TileDiamond = 0x7D3C08;           // POINT[4] left, top, right, bottom
constexpr uintptr_t kVA_MapTiles = 0x94A30C, kVA_MapHalfX = 0x68FAF0, kVA_MapWidth = 0x949870, kVA_MapHeight = 0x949874,
                    kVA_MapFlat = 0x94988C;
constexpr int kFrameTileX = 0x20, kFrameTileY = 0x24;     // gen_terrain_poly's x1 / y1 args off its ebp
constexpr int kFrameLift = -0x40;                         // its local: the tile's mean corner lift
constexpr int kFrameMesh = -0x188;                        // its local: the 12-point terrain mesh, (x, y) pairs, centre first
constexpr int kFrameConsole = 0xC;                        // its 2nd arg: the Console (altitudes, the view grid), or 0
constexpr int kFrameQuads = -0x2E8;                       // its local: the 4 coast quadrant polygons, 0x20 bytes each
constexpr size_t kConTop = 0x1DDA8, kConOffY = 0x1DDB0, kConStepY = 0x1DDC0;   // the view's top row, y offset, row step
constexpr uintptr_t kVA_SelfBlitCall = 0x46A93B, kVA_Copy4 = 0x5DFF00;
constexpr size_t kBufClip = 0x20;                         // the clip RECT, half-open
constexpr size_t kBufData = 0x54, kBufSurface = 0x58, kBufW = 0x80, kBufH = 0x84, kBufStride = 0x4A8;

// The bytes the thunk relies on, each checked at install:
// 0x464DDE: mov ecx, g_geothermal_sprite ; call Sprite_blit_scaled_core
const BYTE kBlitSite[10] = { 0xB9, 0x2C, 0xA7, 0x78, 0x00, 0xE8, 0xB2, 0xFD, 0x17, 0x00 };
// 0x464DBA: mov ecx, g_uranium_sprite ; jmp short 0x464DE3 (the uranium path shares the call)
const BYTE kBlitAlt[7] = { 0xB9, 0x00, 0xA7, 0x78, 0x00, 0xEB, 0x22 };
// 0x463301: mov ebx, [ebp+0x24] (y1) ; 0x463313: mov esi, [ebp+0x20] (x1) -- the frame slots the thunk reads
const BYTE kFrameY[3] = { 0x8B, 0x5D, 0x24 };
const BYTE kFrameX[3] = { 0x8B, 0x75, 0x20 };
// 0x4640BC: mov dword [ebp-0x38], 0x7D3C0C -- the corner loop that fills the diamond read here
const BYTE kDiamondFill[7] = { 0xC7, 0x45, 0xC8, 0x0C, 0x3C, 0x7D, 0x00 };
// 0x463488: mov [ebp-0x40], esi -- the tile's mean corner lift (the >> 2 of its four get_alt corners); 0x464D2E:
// mov eax, [ebp-0x40] -- read back to place the overlay (y = flat top - lift)
const BYTE kLiftStore[3] = { 0x89, 0x75, 0xC0 };
const BYTE kLiftRead[3] = { 0x8B, 0x45, 0xC0 };
// 0x463EB8: mov [ebp+edx-0x188], eax -- the mesh points' x (y at -0x184), centre first; 0x4640F1: lea edi,
// [ebp+eax*8-0x184] -- the loop that lifts each point's y by its corner's get_alt
const BYTE kMeshStore[7] = { 0x89, 0x84, 0x15, 0x78, 0xFE, 0xFF, 0xFF };
// 0x463EC6: mov [ebp+edx-0x184], ecx -- the mesh points' y
const BYTE kMeshStoreY[7] = { 0x89, 0x8C, 0x15, 0x7C, 0xFE, 0xFF, 0xFF };
const BYTE kMeshLift[7] = { 0x8D, 0xBC, 0xC5, 0x7C, 0xFE, 0xFF, 0xFF };
// 0x464C28: imul eax, [MapHalfX] ; 0x464C48: and al, 0xE0 ; cmp eax, 0x60 -- the engine's own map index and water test
const BYTE kMapIndex[7] = { 0x0F, 0xAF, 0x05, 0xF0, 0xFA, 0x68, 0x00 };
const BYTE kWaterTest[5] = { 0x24, 0xE0, 0x83, 0xF8, 0x60 };
// 0x46330B: cmp ebx, [MapAreaY] -- the map height global; 0x46331A: cmp esi, [g_map_width_tiles] -- the width;
// 0x464BCB: mov cl, [MapToggleFlat] -- the flat-map flag, ahead of the engine's own east-west wrap
const BYTE kMapHeight[6] = { 0x3B, 0x1D, 0x74, 0x98, 0x94, 0x00 };
const BYTE kMapWidth[6] = { 0x3B, 0x35, 0x70, 0x98, 0x94, 0x00 };
const BYTE kMapFlat[6] = { 0x8A, 0x0D, 0x8C, 0x98, 0x94, 0x00 };

// 0x465477: mov ecx, 0x7A7820 ; call Texture_draw_coast_2 -- and the 8 pushes before it: dest = [ebp+8] (arg 1), the
// quadrant polygon = lea eax, [ebp+esi-0x2E8] (arg 2), the point count 4 (arg 6)
const BYTE kCoastSite[10] = { 0xB9, 0x20, 0x78, 0x7A, 0x00, 0xE8, 0xFF, 0xEA, 0x1B, 0x00 };
const BYTE kCoastPushes[23] = { 0x50, 0x51, 0x8B, 0x4D, 0x08, 0x6A, 0x04, 0x52, 0x68, 0xA0, 0xE8, 0x76, 0x00,
                                0x8D, 0x84, 0x35, 0x18, 0xFD, 0xFF, 0xFF, 0x53, 0x50, 0x51 };
// 0x465360: xor esi, esi ; mov ebx, 0x7F6644 -- 0x46548A: add esi, 0x20 ; cmp ebx, 0x7F6684 -- the quadrant loop: esi =
// 0x20 * quadrant, 4 quadrants
const BYTE kQuadLoop[7] = { 0x33, 0xF6, 0xBB, 0x44, 0x66, 0x7F, 0x00 };
const BYTE kQuadStep[9] = { 0x83, 0xC6, 0x20, 0x81, 0xFB, 0x84, 0x66, 0x7F, 0x00 };
// 0x463349: mov edi, [ebp+0xC] -- the Console, the ecx of the corner get_alt calls (0x463446)
const BYTE kFrameCon[3] = { 0x8B, 0x7D, 0x0C };
// 0x463013 (MapWin_tile_to_pixel): mov eax, [esi+top] ; sub edi, eax ; mov ecx, [esi+offY] ; sar ebx, 2 ; dec edi ;
// mov edx, [ebp+0x14] ; imul edi, [esi+stepY] ; add edi, ecx ; sub edi, ebx ; mov [edx], edi -- py = (y - top - 1) *
// stepY + offY - the corners' mean altitude
const BYTE kGridRow[34] = { 0x8B, 0x86, 0xA8, 0xDD, 0x01, 0x00, 0x2B, 0xF8, 0x8B, 0x8E, 0xB0, 0xDD, 0x01, 0x00, 0xC1, 0xFB,
                            0x02, 0x4F, 0x8B, 0x55, 0x14, 0x0F, 0xAF, 0xBE, 0xC0, 0xDD, 0x01, 0x00, 0x03, 0xF9, 0x2B, 0xFB,
                            0x89, 0x3A };
// 0x46A91C..0x46A93F: the self-copy's pushes -- h, w, [ebp-0x20] (dstY), [ebp-0x24] (dstX), [ebp-0xC] (srcY), [ebp-4]
// (srcX), the canvas (ecx), this = the same canvas (lea ecx, [eax+0x444]) -- and the call
const BYTE kSelfBlit[36] = { 0x52, 0x8B, 0x90, 0xC4, 0x04, 0x00, 0x00, 0x52, 0x8B, 0x55, 0xE0, 0x52, 0x8B, 0x55, 0xDC, 0x52,
                             0x8B, 0x55, 0xF4, 0x52, 0x8B, 0x55, 0xFC, 0x52, 0x51, 0x8D, 0x88, 0x44, 0x04, 0x00, 0x00, 0xE8,
                             0xC0, 0x55, 0x17, 0x00 };

using FBlit = int(__fastcall*)(void* self, void* edx, void* dest, unsigned key, int x, int y);
using FCopy4 = int(__fastcall*)(void* self, void* edx, void* dst, int sx, int sy, int dx, int dy, int w, int h);
using FCoast = int(__fastcall*)(void* self, void* edx, DWORD a1, DWORD a2, DWORD a3, DWORD a4, DWORD a5, DWORD a6,
                                DWORD a7, DWORD a8);
FBlit g_blit = nullptr;
FCoast g_coast = nullptr;
FCopy4 g_copy4 = nullptr;
bool g_installed = false;
coastclip::Clip g_clip;
coastclip::Shore g_shore;

bool CanvasOf(const BYTE* buf, coastclip::Canvas* c)
{
    if (!buf) return false;
    BYTE* data = RdP<BYTE*>(buf + kBufData);
    const int w = RdP<int>(buf + kBufW), h = RdP<int>(buf + kBufH), stride = RdP<int>(buf + kBufStride);
    if (!data || RdP<void*>(buf + kBufSurface) || h >= 0 || w <= 0 || stride < w) return false;
    *c = coastclip::Canvas{ data, stride, w, -h };
    return true;
}

coastclip::Rect ClipOf(const BYTE* buf)
{
    return coastclip::Rect{ RdP<int>(buf + kBufClip), RdP<int>(buf + kBufClip + 4), RdP<int>(buf + kBufClip + 8),
                            RdP<int>(buf + kBufClip + 12) };
}

coastclip::Map TheMap()
{
    return coastclip::Map{ RdP<const uint8_t*>(At(kVA_MapTiles)), RdP<int>(At(kVA_MapHalfX)), RdP<int>(At(kVA_MapWidth)),
                           RdP<int>(At(kVA_MapHeight)), (RdP<int>(At(kVA_MapFlat)) & 1) != 0 };
}

// args -> the call's stack args (dest, key, x, y); frame = gen_terrain_poly's ebp.
int __cdecl OnBlit(void* sprite, const BYTE* frame, const DWORD* args)
{
    g_shore.Break();                                          // a tile's draw: no coast draw continues past it
    BYTE* dest = reinterpret_cast<BYTE*>(args[0]);
    coastclip::Canvas c;
    bool armed = false;
    if (CanvasOf(dest, &c)) {
        const BYTE* d = At(kVA_TileDiamond);
        coastclip::Pt q[4];
        for (int i = 0; i < 4; ++i) q[i] = coastclip::Pt{ RdP<int>(d + 8 * i), RdP<int>(d + 8 * i + 4) };
        const coastclip::Pt centre{ RdP<int>(frame + kFrameMesh), RdP<int>(frame + kFrameMesh + 4) };
        const int ty = RdP<int>(frame + kFrameTileY);
        const BYTE* con = RdP<const BYTE*>(frame + kFrameConsole);
        int grid = 0;
        if (con)
            grid = static_cast<int>((static_cast<int64_t>(ty) - RdP<int>(con + kConTop) - 1) * RdP<int>(con + kConStepY)
                                    + RdP<int>(con + kConOffY));
        armed = g_clip.BeforeBlit(c, q, centre, static_cast<int>(args[3]), RdP<int>(frame + kFrameLift), TheMap(),
                                  RdP<int>(frame + kFrameTileX), ty, con ? &grid : nullptr);
    }
    const int r = g_blit(sprite, nullptr, dest, args[1], static_cast<int>(args[2]), static_cast<int>(args[3]));
    if (armed) g_clip.AfterBlit(c);
    return r;
}

// args -> the coast call's stack args (dest, polygon, ..., count, ...); frame = gen_terrain_poly's ebp. A land tile with
// an overlay tile below it has its quadrant drawn twice so the shore water it paints is known exactly (Shore). Nothing
// here reads the lift slot: by now the border pass may hold its flag there; the record is keyed by the tile's corners.
int __cdecl OnCoast(void* self, const BYTE* frame, const DWORD* args)
{
    coastclip::Canvas c;
    bool twice = false;
    const intptr_t qoff = static_cast<intptr_t>(args[1]) - reinterpret_cast<intptr_t>(frame + kFrameQuads);
    if (CanvasOf(reinterpret_cast<const BYTE*>(args[0]), &c) && args[1] && args[5] >= 3 && args[5] <= 8
        && qoff >= 0 && qoff < 4 * 0x20 && qoff % 0x20 == 0) {
        const BYTE* d = At(kVA_TileDiamond);
        const BYTE* poly = reinterpret_cast<const BYTE*>(args[1]);
        coastclip::Pt pts[8];
        const int n = static_cast<int>(args[5]);
        for (int i = 0; i < n; ++i) pts[i] = coastclip::Pt{ RdP<int>(poly + 8 * i), RdP<int>(poly + 8 * i + 4) };
        coastclip::Pt q[4];
        for (int i = 0; i < 4; ++i) q[i] = coastclip::Pt{ RdP<int>(d + 8 * i), RdP<int>(d + 8 * i + 4) };
        twice = g_shore.BeginCoast(c, ClipOf(reinterpret_cast<const BYTE*>(args[0])), pts, n, q,
                                   static_cast<int>(qoff / 0x20), TheMap(), RdP<int>(frame + kFrameTileX),
                                   RdP<int>(frame + kFrameTileY));
    }
    int r = g_coast(self, nullptr, args[0], args[1], args[2], args[3], args[4], args[5], args[6], args[7]);
    if (twice) {
        g_shore.MidCoast(c);
        r = g_coast(self, nullptr, args[0], args[1], args[2], args[3], args[4], args[5], args[6], args[7]);
        g_shore.EndCoast(c);
    }
    return r;
}

// args -> the self-copy's stack args (dst, srcX, srcY, dstX, dstY, w, h); self = the source canvas.
int __cdecl OnSelfBlit(void* self, const BYTE* /*frame*/, const DWORD* args)
{
    const int r = g_copy4(self, nullptr, reinterpret_cast<void*>(args[0]), static_cast<int>(args[1]),
                          static_cast<int>(args[2]), static_cast<int>(args[3]), static_cast<int>(args[4]),
                          static_cast<int>(args[5]), static_cast<int>(args[6]));
    // Buffer_copy_4 returns 3 (no destination) or 7 (no bits) when it copied nothing, else 0 -- also when it copied
    // nothing because the source offset lies past the canvas or the destination misses the clip (0x5DFF72, 0x5DFF85,
    // 0x5DFFE5 -> 0x5E0790 xor eax, eax). It copies all of the canvas only when the canvas clip (+0x20, which it
    // intersects the destination with) is the whole canvas, as MapWin_draw_map's scroll path leaves it: then the
    // records move with the content (a shift of a whole canvas or more moves them off it, where no tile meets them);
    // under any other clip part of it may have moved, and the canvas's records cannot be trusted: they go.
    coastclip::Canvas c;
    const BYTE* buf = static_cast<const BYTE*>(self);
    if (r == 0 && self == reinterpret_cast<void*>(args[0]) && CanvasOf(buf, &c)) {
        const coastclip::Rect k = ClipOf(buf);
        if (k.l <= 0 && k.t <= 0 && k.r >= c.w && k.b >= c.h)
            g_shore.Shift(c.data, static_cast<int>(args[3]) - static_cast<int>(args[1]),
                          static_cast<int>(args[4]) - static_cast<int>(args[2]));
        else
            g_shore.Forget(c.data);
    }
    return r;
}

// The call sites land here with the engine's ecx / stack / ebp untouched: pass them on, return as the callee would.
void __declspec(naked) ThunkCoast()
{
    __asm {
        lea  eax, [esp + 4]
        push eax
        push ebp
        push ecx
        call OnCoast
        add  esp, 12
        ret  0x20
    }
}

void __declspec(naked) ThunkSelfBlit()
{
    __asm {
        lea  eax, [esp + 4]
        push eax
        push ebp
        push ecx
        call OnSelfBlit
        add  esp, 12
        ret  0x1C
    }
}

void __declspec(naked) ThunkBlit()
{
    __asm {
        lea  eax, [esp + 4]
        push eax
        push ebp
        push ecx
        call OnBlit
        add  esp, 12
        ret  0x10
    }
}

bool Repoint(uintptr_t va, void* to)
{
    BYTE* p = At(va) + 1;
    const int32_t rel = static_cast<int32_t>(reinterpret_cast<uintptr_t>(to) - (reinterpret_cast<uintptr_t>(p) + 4));
    DWORD old;
    if (!VirtualProtect(p, 4, PAGE_EXECUTE_READWRITE, &old)) return false;
    memcpy(p, &rel, 4);
    VirtualProtect(p, 4, old, &old);
    FlushInstructionCache(GetCurrentProcess(), p, 4);
    return true;
}

bool Rel32Call(uintptr_t va, uintptr_t* target)
{
    const BYTE* p = At(va);
    if (p[0] != 0xE8) return false;
    *target = va + 5 + static_cast<uintptr_t>(RdP<int32_t>(p + 1));
    return true;
}

} // namespace

void CoastClipCanvasShifted(const void* buffer, int dx, int dy)
{
    coastclip::Canvas c;
    if (g_installed && CanvasOf(static_cast<const BYTE*>(buffer), &c)) g_shore.Shift(c.data, dx, dy);
}

bool CoastClipOwnsSelfBlit(const BYTE* site)
{
    if (!g_installed || site[0] != 0xE8) return false;
    const uintptr_t to = reinterpret_cast<uintptr_t>(site) + 5 + static_cast<uintptr_t>(RdP<int32_t>(site + 1));
    return to == reinterpret_cast<uintptr_t>(&ThunkSelfBlit);
}

void InstallCoastClip()
{
    uintptr_t blit = 0, coast = 0, copy4 = 0;
    if (memcmp(At(kVA_BlitCall - 5), kBlitSite, sizeof kBlitSite) != 0
        || memcmp(At(0x464DBA), kBlitAlt, sizeof kBlitAlt) != 0
        || memcmp(At(0x463301), kFrameY, sizeof kFrameY) != 0
        || memcmp(At(0x463313), kFrameX, sizeof kFrameX) != 0
        || memcmp(At(0x4640BC), kDiamondFill, sizeof kDiamondFill) != 0
        || memcmp(At(0x463488), kLiftStore, sizeof kLiftStore) != 0
        || memcmp(At(0x463EB8), kMeshStore, sizeof kMeshStore) != 0
        || memcmp(At(0x463EC6), kMeshStoreY, sizeof kMeshStoreY) != 0
        || memcmp(At(0x4640F1), kMeshLift, sizeof kMeshLift) != 0
        || memcmp(At(0x464D2E), kLiftRead, sizeof kLiftRead) != 0
        || memcmp(At(0x464C28), kMapIndex, sizeof kMapIndex) != 0
        || memcmp(At(0x464C48), kWaterTest, sizeof kWaterTest) != 0
        || memcmp(At(0x46330B), kMapHeight, sizeof kMapHeight) != 0
        || memcmp(At(0x46331A), kMapWidth, sizeof kMapWidth) != 0
        || memcmp(At(0x464BCB), kMapFlat, sizeof kMapFlat) != 0
        || memcmp(At(kVA_CoastCall - 5), kCoastSite, sizeof kCoastSite) != 0
        || memcmp(At(0x465460), kCoastPushes, sizeof kCoastPushes) != 0
        || memcmp(At(0x465360), kQuadLoop, sizeof kQuadLoop) != 0
        || memcmp(At(0x46548A), kQuadStep, sizeof kQuadStep) != 0
        || memcmp(At(0x463349), kFrameCon, sizeof kFrameCon) != 0
        || memcmp(At(0x463013), kGridRow, sizeof kGridRow) != 0
        || memcmp(At(kVA_SelfBlitCall - 31), kSelfBlit, sizeof kSelfBlit) != 0
        || !Rel32Call(kVA_BlitCall, &blit) || blit != kVA_Blit
        || !Rel32Call(kVA_CoastCall, &coast) || coast != kVA_Coast
        || !Rel32Call(kVA_SelfBlitCall, &copy4) || copy4 != kVA_Copy4) {
        UimodLog("[uimod] coastclip: unexpected bytes at the terrain overlay call -> coast clip NOT installed\n");
        return;
    }
    g_blit = reinterpret_cast<FBlit>(At(kVA_Blit));
    g_coast = reinterpret_cast<FCoast>(At(kVA_Coast));
    g_copy4 = reinterpret_cast<FCopy4>(At(kVA_Copy4));
    g_clip.UseShore(&g_shore);
    if (!Repoint(kVA_BlitCall, reinterpret_cast<void*>(&ThunkBlit))) {
        UimodLog("[uimod] coastclip: VirtualProtect failed -> coast clip NOT installed\n");
        return;
    }
    if (!Repoint(kVA_CoastCall, reinterpret_cast<void*>(&ThunkCoast))) {
        Repoint(kVA_BlitCall, At(kVA_Blit));          // all or nothing
        UimodLog("[uimod] coastclip: VirtualProtect failed -> coast clip NOT installed\n");
        return;
    }
    if (!Repoint(kVA_SelfBlitCall, reinterpret_cast<void*>(&ThunkSelfBlit))) {
        Repoint(kVA_CoastCall, At(kVA_Coast));
        Repoint(kVA_BlitCall, At(kVA_Blit));
        UimodLog("[uimod] coastclip: VirtualProtect failed -> coast clip NOT installed\n");
        return;
    }
    g_installed = true;
    UimodLog("[uimod] coastclip: uranium / geothermal overhang over sea and shore water is taken back\n");
}
