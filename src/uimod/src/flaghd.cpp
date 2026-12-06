// flaghd.cpp -- drop-in HD unit markers: the faction-coloured box and health slot veh_draw puts beside a unit.
//
// Pack: <game>\terrain\flags_x8.pcx = FLAGS.PCX (169x192) at 8x, 8-bit, its palette and indices. Cells 23x30 at
// (1 + 24 * morale, 1 + 31 * row); rows 0 / 1 = alien factions plain / hatched, rows 2 / 3 = everyone else's.
//
// Engine (byte-checked below):
//  * load_units cuts 14 markers (7 morale levels x plain / hatched, 23x30, key 0x109) from UNITS.PCX y = 0x2BC / 0x2DB
//    (0x453FC5..) and, for factions with flag 0x80 (alien), from FLAGS.PCX y = 1 / 0x20 (0x4540DE..), both loaded with
//    Buffer_load_pcx(.., 10, 236) (index + 10) and recoloured 0x107 / 0x106 -> 0x109. It copies them per faction to
//    0x78B778 + 0x2C * ((faction * 7 + morale) * 2 + hatched) and replaces 0x104 (file 250) with the faction's bright
//    colour [0x68F9F0 + 4f] and 0x103 (file 249) with its dark colour [0x68FA10 + 4f].
//  * veh_draw 0x5594F0 draws them twice: @0x559AE6 as a one-colour silhouette (0x5E3E50: the stack shadow) and
//    @0x559B52 with Sprite_blit_scaled_core 0x5E4B9A, both at SCALE_NUM_G / SCALE_DEN_G. The health bar is a rect it
//    fills at (6,6)-(8,27) of the cell, scaled; the letter is text. Neither is touched here.
//
// So each marker is made from its 8x cell at the size the engine gives the stock cell, in the faction's two colours
// (read at each draw: a faction replaced during a game, as the Lore Mod does, gets its own), cut with the engine's own
// Sprite_extract_2 and drawn with num == den. At or below kMinScale the stock marker is drawn: it is sharp there.
// Anything unusable (no pack, odd scale, a failed cut) is the original call with the original arguments.
// Installed only where the Longevity Preferences tab is and the pack is usable. "HD Unit Markers" there ([UIMod]
// FlagHD) switches it live: off frees every cut marker and the pack, on proves the pack again.

#include "flaghd.h"
#include "basehd_law.h"
#include "hdpack.h"

#include <windows.h>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>

void UimodLog(const char* msg);
bool PrefsTabInstalled();

namespace {

constexpr uintptr_t kVA_Extract2    = 0x5E39A0;
constexpr uintptr_t kVA_BlitCore    = 0x5E4B9A;   // thiscall (Sprite*, Buffer* dst, key, x, y) RET 0x10
constexpr uintptr_t kVA_Silhouette  = 0x5E3E50;   // thiscall (Sprite*, Buffer* dst, key, x, y, colour) RET 0x14
constexpr uintptr_t kVA_SpriteClose = 0x5E3820;
constexpr uintptr_t kVA_BufferCtor  = 0x5D7210;
constexpr uintptr_t kVA_BufferInit  = 0x5D7670;
constexpr uintptr_t kVA_ScaleNum = 0x696D18, kVA_ScaleDen = 0x696D1C;
constexpr uintptr_t kVA_Markers  = 0x78B778;
constexpr uintptr_t kVA_DrawMap = 0x46B190;       // draw_map: cdecl(int)
constexpr uintptr_t kVA_StatusWinRedraw = 0x4B9EA0, kVA_StatusWin = 0x8C5568;
constexpr uintptr_t kVA_GraphicWinRedraw = 0x5D5A70, kVA_BaseWin = 0x6A7628;   // BaseWin +0x9C bit 0: on screen
constexpr uintptr_t kVA_Bright   = 0x68F9F0, kVA_Dark = 0x68FA10;
constexpr uintptr_t kVA_FactionFlags = 0x946F58;  // MFactions[f] rule flags as load_units tests them; stride 0x59C
constexpr uint32_t kShadowSite = 0x559AE6, kMarkerSite = 0x559B52;
constexpr uint32_t kCutSites[] = {0x45401B, 0x454060, 0x454144, 0x454186};   // load_units' four cuts
constexpr int kFactions = 8, kLevels = 7, kCount = kFactions * kLevels * 2;
constexpr int kW = 23, kH = 30, kMaster = 8, kSheetW = 169, kSheetH = 192, kKey = 0x109, kMaxCut = 12, kSizes = 6;
constexpr int kBufData = 0x50, kBufBits = 0x54, kBufW = 0x80, kBufPitch = 0x4A8, kBufSize = 0x588;

struct Sprite { uint8_t raw[0x2C]; };
struct Slot { int w, h, bright, dark, row, state; unsigned used; Sprite spr; };   // state 1 = HD, -1 = stock

int (__thiscall* g_extract)(void*, void*, int, int, int, int, int, void*);
int (__thiscall* g_blit)(void*, void*, int, int, int);
int (__thiscall* g_silhouette)(void*, void*, int, int, int, int);
void (__thiscall* g_close)(void*);
int (__thiscall* g_bufferInit)(void*, int, int, int, void*);

Slot g_slots[kCount][kSizes];
hdpack::Pack g_pack;
uint8_t g_map[256];
uint8_t g_cell[kW * kMaster * kH * kMaster];
alignas(16) uint8_t g_scratch[kBufSize + 0x80];
int g_scratchState = 0;                               // 1 = ready, -1 = failed: stock for good
unsigned g_clock = 0;
bool g_installed = false;
int g_on = kFlagHdDefault;
char g_dir[MAX_PATH];

BYTE* At(uintptr_t va) { return reinterpret_cast<BYTE*>(GetModuleHandleW(nullptr)) + (va - 0x400000); }
int32_t Int(uintptr_t va) { return *reinterpret_cast<int32_t*>(At(va)); }

void Log(const char* fmt, ...)
{
    char buf[512];
    va_list ap;
    va_start(ap, fmt);
    _vsnprintf_s(buf, sizeof buf, _TRUNCATE, fmt, ap);
    va_end(ap);
    UimodLog(buf);
}

bool CallsTo(uint32_t site, uintptr_t target)
{
    const BYTE* p = At(site);
    if (p[0] != 0xE8) return false;
    int32_t rel;
    memcpy(&rel, p + 1, 4);
    return reinterpret_cast<uintptr_t>(p) + 5 + rel == reinterpret_cast<uintptr_t>(At(target));
}

void Retarget(uint32_t site, const void* fn)
{
    BYTE* p = At(site);
    const int32_t rel = static_cast<int32_t>(reinterpret_cast<uintptr_t>(fn) - (reinterpret_cast<uintptr_t>(p) + 5));
    DWORD old;
    VirtualProtect(p + 1, 4, PAGE_EXECUTE_READWRITE, &old);
    memcpy(p + 1, &rel, 4);
    VirtualProtect(p + 1, 4, old, &old);
    FlushInstructionCache(GetCurrentProcess(), p, 5);
}

uint8_t* Pixels(void* buf)
{
    uint8_t* d = *reinterpret_cast<uint8_t**>(static_cast<uint8_t*>(buf) + kBufData);
    return d ? d : *reinterpret_cast<uint8_t**>(static_cast<uint8_t*>(buf) + kBufBits);
}

int Field(void* buf, int off) { return *reinterpret_cast<int*>(static_cast<uint8_t*>(buf) + off); }
bool HasData(const Sprite& s) { return *reinterpret_cast<void* const*>(s.raw + 4) != nullptr; }

// One scratch Buffer, the size of the largest cut, made once.
bool Scratch()
{
    if (g_scratchState != 0) return g_scratchState == 1;
    g_scratchState = -1;
    static bool constructed = false;
    if (!constructed) reinterpret_cast<void(__thiscall*)(void*)>(At(kVA_BufferCtor))(g_scratch);
    constructed = true;
    g_bufferInit(g_scratch, kW * kMaxCut, kH * kMaxCut, 0, nullptr);
    if (Pixels(g_scratch) && Field(g_scratch, kBufW) == kW * kMaxCut && Field(g_scratch, kBufPitch) >= kW * kMaxCut)
        g_scratchState = 1;
    else Log("[flaghd] no scratch Buffer -> stock unit markers\n");
    return g_scratchState == 1;
}

// Each destination pixel takes the most frequent index under its footprint: crisp, never blended.
void Shrink(int w, int h, uint8_t bright, uint8_t dark)
{
    uint8_t* dst = Pixels(g_scratch);
    const int pitch = Field(g_scratch, kBufPitch), sw = kW * kMaster, sh = kH * kMaster;
    for (int ty = 0; ty < h; ++ty) {
        const int y0 = ty * sh / h, y1 = (ty + 1) * sh / h > y0 ? (ty + 1) * sh / h : y0 + 1;
        for (int tx = 0; tx < w; ++tx) {
            const int x0 = tx * sw / w, x1 = (tx + 1) * sw / w > x0 ? (tx + 1) * sw / w : x0 + 1;
            unsigned count[256] = {};
            int best = -1;
            for (int y = y0; y < y1; ++y)
                for (int x = x0; x < x1; ++x) {
                    const int v = g_cell[y * sw + x];
                    ++count[v];
                    if (best < 0 || count[v] > count[best]) best = v;
                }
            dst[ty * pitch + tx] = best == (0x104 & 0xFF) ? bright : best == (0x103 & 0xFF) ? dark : static_cast<uint8_t>(best);
        }
    }
}

// The HD copy of a marker at the current scale, or null.
Sprite* HdFor(void* spr)
{
    const uintptr_t off = reinterpret_cast<uintptr_t>(spr) - reinterpret_cast<uintptr_t>(At(kVA_Markers));
    if (!g_on || !g_pack.bytes) return nullptr;
    if (off >= kCount * sizeof(Sprite) || off % sizeof(Sprite) != 0) return nullptr;
    const int index = static_cast<int>(off / sizeof(Sprite));
    const int n = Int(kVA_ScaleNum), d = Int(kVA_ScaleDen);
    if (n <= 0 || d <= 0 || n * 5LL <= d * 6LL) return nullptr;      // up to 1.2x: the stock marker
    int w = 0, h = 0;
    basehd_law::CellSize(kW, kH, n, d, &w, &h);
    if (w < 1 || h < 1 || w > kW * kMaxCut || h > kH * kMaxCut) return nullptr;
    const int faction = index / (kLevels * 2), level = index / 2 % kLevels;
    const int row = (index & 1) + (At(kVA_FactionFlags + faction * 0x59C)[0] & 0x80 ? 0 : 2);
    const int bright = Int(kVA_Bright + faction * 4) & 0xFF, dark = Int(kVA_Dark + faction * 4) & 0xFF;

    Slot* use = &g_slots[index][0];
    for (Slot& s : g_slots[index]) {
        if (s.state != 0 && s.w == w && s.h == h && s.bright == bright && s.dark == dark && s.row == row) {
            s.used = ++g_clock;
            return s.state == 1 ? &s.spr : nullptr;
        }
        if (s.used < use->used) use = &s;
    }
    if (!Scratch()) return nullptr;
    if (HasData(use->spr)) g_close(&use->spr);
    *use = Slot{w, h, bright, dark, row, -1, ++g_clock, {}};
    if (!hdpack::Expand(g_pack, (1 + 24 * level) * kMaster, (1 + 31 * row) * kMaster, kW * kMaster, kH * kMaster, g_map,
                        g_cell))
        return nullptr;
    Shrink(w, h, static_cast<uint8_t>(bright), static_cast<uint8_t>(dark));
    if (g_extract(&use->spr, g_scratch, kKey, 0, 0, w, h, nullptr) != 0 || !HasData(use->spr)) {
        if (HasData(use->spr)) g_close(&use->spr);
        use->spr = Sprite{};
        return nullptr;
    }
    use->state = 1;
    return &use->spr;
}

struct Unscaled {                                     // SCALE_NUM_G = SCALE_DEN_G for one draw
    int32_t* num;
    int32_t n;
    Unscaled() : num(reinterpret_cast<int32_t*>(At(kVA_ScaleNum))), n(*num) { *num = Int(kVA_ScaleDen); }
    ~Unscaled() { *num = n; }
};

int __fastcall MarkerHook(void* spr, void* /*edx*/, void* dst, int key, int x, int y)
{
    if (Sprite* hd = HdFor(spr)) { Unscaled one; return g_blit(hd, dst, hd->raw[8], x, y); }
    return g_blit(spr, dst, key, x, y);
}

int __fastcall ShadowHook(void* spr, void* /*edx*/, void* dst, int key, int x, int y, int colour)
{
    if (Sprite* hd = HdFor(spr)) { Unscaled one; return g_silhouette(hd, dst, hd->raw[8], x, y, colour); }
    return g_silhouette(spr, dst, key, x, y, colour);
}

void IniPath(char* out, size_t n) { _snprintf_s(out, n, _TRUNCATE, "%sAlpha Centauri.ini", g_dir); }

bool LoadPack()
{
    char path[MAX_PATH], stock[MAX_PATH];
    _snprintf_s(path, sizeof path, _TRUNCATE, "%sterrain\\flags_x%d.pcx", g_dir, kMaster);
    _snprintf_s(stock, sizeof stock, _TRUNCATE, "%sflags.pcx", g_dir);
    uint8_t pal[768];
    if (!hdpack::ReadPalette(stock, pal)) {
        Log("[flaghd] the stock flags.pcx has no readable palette -> stock unit markers\n");
        return false;
    }
    const hdpack::Result r = hdpack::Load(&g_pack, path, kSheetW * kMaster, kSheetH * kMaster, pal);
    if (r != hdpack::kOk)
        Log("[flaghd] terrain\\flags_x%d.pcx %s (want an 8-bit %dx%d PCX in flags.pcx's palette) -> stock unit markers\n",
            kMaster, hdpack::Why(r), kSheetW * kMaster, kSheetH * kMaster);
    return r == hdpack::kOk;
}

// The row is off: hold nothing but the scratch Buffer, shrunk to 4x4.
void ReleaseAll()
{
    for (auto& marker : g_slots)
        for (Slot& s : marker) {
            if (HasData(s.spr)) g_close(&s.spr);
            s = Slot{};
        }
    hdpack::Free(&g_pack);
    if (g_scratchState == 1) {
        g_bufferInit(g_scratch, 4, 4, 0, nullptr);
        g_scratchState = 0;
    }
}

} // namespace

bool FlagHdAvailable() { return g_installed; }
int  FlagHdGet() { return g_on; }

void FlagHdSet(int on)
{
    on = on ? 1 : 0;
    if (!g_installed || on == g_on) return;
    g_on = on;
    if (on) LoadPack();
    else ReleaseAll();
    reinterpret_cast<void(__cdecl*)(int)>(At(kVA_DrawMap))(1);
    reinterpret_cast<int(__thiscall*)(void*)>(At(kVA_StatusWinRedraw))(At(kVA_StatusWin));
    if (Int(kVA_BaseWin + 0x9C) & 1) reinterpret_cast<void(__thiscall*)(void*)>(At(kVA_GraphicWinRedraw))(At(kVA_BaseWin));
}

void FlagHdSave()
{
    if (!g_installed) return;
    char ini[MAX_PATH];
    IniPath(ini, sizeof ini);
    WritePrivateProfileStringA("UIMod", "FlagHD", g_on ? "1" : "0", ini);
}

void InstallFlagHd()
{
    const DWORD len = GetModuleFileNameA(nullptr, g_dir, sizeof g_dir);
    char* slash = len == 0 || len >= sizeof g_dir ? nullptr : strrchr(g_dir, '\\');
    if (!slash) return;
    slash[1] = 0;
    char ini[MAX_PATH], path[MAX_PATH];
    IniPath(ini, sizeof ini);
    _snprintf_s(path, sizeof path, _TRUNCATE, "%sterrain\\flags_x%d.pcx", g_dir, kMaster);
    if (GetFileAttributesA(path) == INVALID_FILE_ATTRIBUTES) return;   // no pack: nothing patched, no Preferences row
    if (!PrefsTabInstalled()) {
        Log("[flaghd] no Longevity Preferences tab on this exe -> HD unit markers NOT installed\n");
        return;
    }
    bool sites = CallsTo(kShadowSite, kVA_Silhouette) && CallsTo(kMarkerSite, kVA_BlitCore);
    for (uint32_t site : kCutSites) sites = sites && CallsTo(site, kVA_Extract2);
    if (!sites) {
        Log("[flaghd] unexpected bytes in veh_draw / load_units -> HD unit markers NOT installed\n");
        return;
    }
    if (!LoadPack()) return;
    for (int i = 0; i < 256; ++i) g_map[i] = static_cast<uint8_t>(i + 10);        // Buffer_load_pcx(.., 10, 236)
    g_map[252] = g_map[253] = 9;                                                  // 0x106 / 0x107 -> the key
    g_extract = reinterpret_cast<decltype(g_extract)>(At(kVA_Extract2));
    g_blit = reinterpret_cast<decltype(g_blit)>(At(kVA_BlitCore));
    g_silhouette = reinterpret_cast<decltype(g_silhouette)>(At(kVA_Silhouette));
    g_close = reinterpret_cast<decltype(g_close)>(At(kVA_SpriteClose));
    g_bufferInit = reinterpret_cast<decltype(g_bufferInit)>(At(kVA_BufferInit));
    g_on = GetPrivateProfileIntA("UIMod", "FlagHD", kFlagHdDefault, ini) != 0 ? 1 : 0;
    if (!g_on) ReleaseAll();                          // the proof decided the row; hold nothing
    Retarget(kShadowSite, reinterpret_cast<const void*>(&ShadowHook));
    Retarget(kMarkerSite, reinterpret_cast<const void*>(&MarkerHook));
    g_installed = true;
    Log("[flaghd] installed: HD unit markers from terrain\\flags_x%d.pcx, %s\n", kMaster,
        g_on ? "on" : "off ([UIMod] FlagHD=0)");
}
