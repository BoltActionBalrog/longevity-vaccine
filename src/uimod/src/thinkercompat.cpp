// thinkercompat.cpp -- the "apply after Thinker" pass for the PRACX + Thinker target (user decisions 2026-10-28,
// ACTION_ITEMS "THINKER" block; the table is GENERATED into thinker_sites.h by work\scripts\gen_thinker_sites.py).
//
// Thinker (thinker.dll, injected by thinker.exe) patches terranx.exe IN MEMORY before the game's first instruction
// and verifies every write of its own against the bytes it expects; a failed guard is exit_fail and the game never
// starts. uimod.dll initialises later (the CRT-initterm / PRACX startup chain), so anything of ours that Thinker's
// guards would reject is left clean on disk by the patcher (target pracx_thinker, `exclude_sites`) and written HERE,
// after Thinker has verified and patched. Last writer wins:
//   kExcluded  the four sites whose bytes would fail Thinker's guard: Thinker's call / Scient byte is now inside the
//              span; we overwrite the whole span with ours (decisions 1-3: dw_scale, menu strip, credits subwin).
//   kRestore   our E8 passed Thinker's guard and Thinker's call replaced its rel32; ours goes back (decision 2).
//   kMinImm32  the Design Workshop's z-plane allocation size: an imm32 that must be AT LEAST ours (a baked sibling
//              site fills 2 MB of it). Read, and raised only when smaller -- whatever value was there.
//   Chain      both: a trampoline runs our call-redirect code and enters Thinker's function (read from the E8 Thinker
//              left at the site), and the site's E8 is re-pointed at it (decision 4: base-screen set_font / eco-damage
//              line). Its three forms (Core / CallThenCore / ThunkTail) are in thinkerchain_core.h.
// The kExcluded sites are written WITHOUT Thinker too: a player who starts terranx.exe directly in a Thinker folder
// runs the Thinker overlay with the rest of each group on disk, and e.g. the Design Workshop's 54 other sites assume
// the 2 MB depth buffer this pass sets.
//
// WHICH sites are written is decided by thinkersites_core.h (pure; tests\test_thinker_sites.py drives it through
// every state an exe can be in): a site only when it matches AND our code is at the other end of every call it
// makes, the sites of one patches.yaml group together or not at all. This file performs the plan and reads it back.
// The two chains run beside ANY Thinker build (owner 2026-11-21, design A D3 option b): they hold no address inside
// thinker.dll, Thinker's function is read from the E8 it left at the engine site, and that site fixes the contract
// (thiscall, same arguments, callee cleanup) for whatever Thinker puts there (thinkerchain_core.h). Each trampoline
// counts its runs; the first enlarged base-screen visit logs whether each chain ran (ThinkerChainWitness). On a
// Thinker that is not the pinned build (reduced mode) the SUPPORT-tab undos stay out; the engine-byte sites above
// follow the same structural rule, which does not depend on the build.
#include "thinkercompat.h"
#include "thinkertext.h"   // ThinkerTextWillPlace(): the font form must agree with the text placement
#include "thinker_sites.h"
#include "thinkersites_core.h"   // SiteMatches / DestsPresent / MinImm32 / Plan
#include "thinkerchain_core.h"   // Decide / BuildImage / Witness: the chained sites
#include "thinkerversion.h"   // the ONE detection: ThinkerPresent / ThinkerOnPin / ThinkerImageRange
#include "thinkerport.h"      // ThinkerSlidePointers: the base screen's slide rails under Thinker's own BaseWin_on_status
#include "thinkerlive.h"      // ReadLabel: Thinker's MOD_VERSION, read only inside thinker.dll
#include "update.h"           // UpdateIniPathW: the developer switch
#include "uimodlog.h"

#include <windows.h>
#include <cstdint>
#include <cstdio>
#include <cstring>

void UimodLog(const char* msg);

namespace {

using namespace thinker_sites;

// thinker.dll's image, from the startup check's detection (thinkerversion.cpp). Zero when Thinker is absent or its
// header is unreadable: then no address is "inside thinker.dll" and a site that Thinker rewrote does not match.
uintptr_t g_thLo = 0, g_thHi = 0;

BYTE* At(uint32_t va)
{
    return reinterpret_cast<BYTE*>(GetModuleHandleW(nullptr)) + (va - 0x400000);
}

void Log(const char* fmt, ...)
{
    char buf[512];
    va_list ap;
    va_start(ap, fmt);
    _vsnprintf_s(buf, sizeof buf, _TRUNCATE, fmt, ap);
    va_end(ap);
    UimodLog(buf);
}

// A per-site / per-chain success line: a development diagnostic, written (and formatted) only with [UIMod] DebugLog=1.
// Its failures, and the pass's summary line, are Log's: a player's report needs them (uimodlog.h).
void Dbg(const char* fmt, ...)
{
    if (!UimodDebugLogOn()) return;
    char buf[512];
    va_list ap;
    va_start(ap, fmt);
    _vsnprintf_s(buf, sizeof buf, _TRUNCATE, fmt, ap);
    va_end(ap);
    UimodLog(buf);
}

bool InThinker(uintptr_t a)
{
    return g_thHi != 0 && g_thLo <= a && a < g_thHi;
}

uintptr_t CallTarget(const BYTE* e8)
{
    int32_t rel;
    memcpy(&rel, e8 + 1, 4);
    return reinterpret_cast<uintptr_t>(e8) + 5 + rel;
}

// Write and READ BACK: a write that did not land is reported, never assumed (the rest of a group is on disk and
// assumes these bytes).
bool WriteCode(BYTE* p, const BYTE* bytes, size_t n)
{
    DWORD old;
    if (!VirtualProtect(p, n, PAGE_EXECUTE_READWRITE, &old)) return false;
    memcpy(p, bytes, n);
    VirtualProtect(p, n, old, &old);
    FlushInstructionCache(GetCurrentProcess(), p, n);
    return memcmp(p, bytes, n) == 0;
}

// The live image as thinkersites_core.h reads it: `len` bytes at `va`, or null when they are not committed, readable
// memory (a destination beyond an exe that carries no code cave must not fault).
const uint8_t* ReadLive(void*, uint32_t va, uint32_t len)
{
    const BYTE* p = At(va);
    const uintptr_t end = reinterpret_cast<uintptr_t>(p) + len;
    for (uintptr_t a = reinterpret_cast<uintptr_t>(p); a < end;) {      // every region the span touches
        MEMORY_BASIC_INFORMATION mbi;
        if (VirtualQuery(reinterpret_cast<LPCVOID>(a), &mbi, sizeof mbi) != sizeof mbi || mbi.State != MEM_COMMIT ||
            mbi.Protect == 0 || (mbi.Protect & (PAGE_NOACCESS | PAGE_GUARD)))
            return nullptr;
        const uintptr_t next = reinterpret_cast<uintptr_t>(mbi.BaseAddress) + mbi.RegionSize;
        if (next <= a) return nullptr;
        a = next;
    }
    return p;
}

// A span can be made writable (and is put back as it was). Asked for EVERY site of a group before the first byte of
// the group is written: "all or nothing" must hold when a write is refused, not only when a site does not match.
bool CanWrite(BYTE* p, size_t n)
{
    DWORD old;
    if (!VirtualProtect(p, n, PAGE_EXECUTE_READWRITE, &old)) return false;
    VirtualProtect(p, n, old, &old);
    return true;
}

// The witness: each trampoline's run count (the `inc` it starts with), whether it was built, what was reported.
volatile uint32_t g_chainRuns[kNumChains] = {};
bool g_chained[kNumChains] = {};
thinkerchain::WitnessState g_witness[kNumChains];

// Returns 1 chained, 0 nothing to do (Thinker left the site alone), -1 failed.
int InstallChain(uint32_t i, bool fontToThinker)
{
    const Chain& c = kChains[i];
    const thinkerchain::Form form = thinkerchain::FormOf(c, fontToThinker);
    thinkersites::View view;
    view.read = &ReadLive;
    view.thinkerLo = static_cast<uint32_t>(g_thLo);
    view.thinkerHi = static_cast<uint32_t>(g_thHi);
    uint32_t tgt = 0;
    switch (thinkerchain::Decide(c, view, &tgt)) {
    case thinkerchain::Decision::Chain: break;
    case thinkerchain::Decision::Untouched:
        Dbg("[uimod] thinker: %s @ 0x%08X untouched by Thinker -> our thunk stands\n", c.id, c.site_va);
        return 0;
    case thinkerchain::Decision::NotCall: {
        const uint8_t* site = ReadLive(nullptr, c.site_va, 1);
        Log("[uimod] thinker: %s @ 0x%08X is not a call (%02X) -> not chained\n", c.id, c.site_va, site ? site[0] : 0u);
        return -1;
    }
    case thinkerchain::Decision::Setup:
        Log("[uimod] thinker: %s @ 0x%08X: the engine's argument setup before the call is not the expected bytes -> "
            "not chained\n", c.id, c.site_va);
        return -1;
    case thinkerchain::Decision::Foreign: {
        if (g_thHi == 0) {
            Log("[uimod] thinker: %s @ 0x%08X: thinker.dll's image range is unreadable -> not chained\n", c.id, c.site_va);
            return -1;
        }
        const uint8_t* site = At(c.site_va);
        Log("[uimod] thinker: %s @ 0x%08X calls 0x%08X, neither our thunk nor thinker.dll -> not chained\n", c.id, c.site_va,
            static_cast<unsigned>(thinkersites::Rel32Target(site, c.site_va)));
        return -1;
    }
    case thinkerchain::Decision::NoCave:                    // an exe without our code cave: nothing to chain
        Log("[uimod] thinker: %s: the cave thunk/core is not mapped (an exe without our code) -> not chained\n", c.id);
        return -1;
    case thinkerchain::Decision::Drift:
        Log("[uimod] thinker: %s: the cave thunk/core bytes differ from the generated table (regenerate thinker_sites.h) -> not chained\n", c.id);
        return -1;
    case thinkerchain::Decision::NoTail:
        Log("[uimod] thinker: %s: table has no tail fixup -> not chained\n", c.id);
        return -1;
    }
    const uint32_t sz = thinkerchain::ImageLen(c, form);
    BYTE* tr = static_cast<BYTE*>(VirtualAlloc(nullptr, sz, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE));
    if (!tr) {
        Log("[uimod] thinker: %s: VirtualAlloc failed -> not chained\n", c.id);
        return -1;
    }
    const uint32_t counter = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(&g_chainRuns[i]));
    if (!thinkerchain::BuildImage(c, form, static_cast<uint32_t>(reinterpret_cast<uintptr_t>(tr)), tgt, counter, tr, sz)) {
        VirtualFree(tr, 0, MEM_RELEASE);
        Log("[uimod] thinker: %s: the table does not have the shape this trampoline needs -> not chained\n", c.id);
        return -1;
    }
    FlushInstructionCache(GetCurrentProcess(), tr, sz);
    BYTE* site = At(c.site_va);
    BYTE before[5];
    memcpy(before, site, 5);
    BYTE patch[5] = { 0xE8, 0, 0, 0, 0 };
    const int32_t rel = static_cast<int32_t>(reinterpret_cast<uintptr_t>(tr) - (reinterpret_cast<uintptr_t>(site) + 5));
    memcpy(patch + 1, &rel, 4);
    if (!WriteCode(site, patch, 5)) {
        if (memcmp(site, before, 5) == 0) {
            VirtualFree(tr, 0, MEM_RELEASE);
            Log("[uimod] thinker: %s @ 0x%08X: re-pointing the site failed -> Thinker's call stands alone\n", c.id, c.site_va);
        } else {                                              // the site may enter the trampoline: keep it, and
            g_chained[i] = true;                                  // let the witness say whether it runs
            Log("[uimod] thinker: %s @ 0x%08X: the re-pointed site did not read back as written -> state unknown, "
                "trampoline kept (the witness will say whether it runs)\n", c.id, c.site_va);
        }
        return -1;
    }
    g_chained[i] = true;
    const char* how = form == thinkerchain::Form::CallThenCore ? "Thinker's function with the engine's font, then our scaled font for the engine's text"
                    : form == thinkerchain::Form::ThunkTail ? "our x,y scaling, then Thinker's function"
                    : "our thunk, then Thinker's function";
    Dbg("[uimod] thinker: %s @ 0x%08X -> %s (Thinker's 0x%08X%s 0x%08X; trampoline %p, %u bytes)\n",
        c.id, c.site_va, how, static_cast<unsigned>(tgt),
        form == thinkerchain::Form::CallThenCore ? ", then the engine's" : " in place of the engine's",
        c.native_va, tr, static_cast<unsigned>(sz));
    return 1;
}

// ---- Thinker calls we UNDO (user decisions; engine bytes only) ----------------------------------------------
// A Thinker write_call that replaces an engine function we scale: the site goes back to the engine's own callee
// (the clean exe's E8 target), so our scaling applies and Thinker's replacement never runs. Only when the site
// holds an E8 into thinker.dll; anything else (engine, ours, unknown) is left alone and reported.
struct Undo { uint32_t site_va; uint32_t engine_va; const char* why; };
const Undo kUndo[] = {
    // SUPPORT tab (user 2026-10-29): Thinker's render_high_detail replaces draw_farm's two calls to the engine's
    // support-view draw 0x408EB0 with its own zoomable BaseWin_draw_support, drawn at Thinker's zoom and
    // bypassing our scaled support map (basewin_support_mapzoom) -> a tiny unit in an empty panel at 4K.
    // Thinker's support zoom (wheel / Ctrl+Up/Down) then only redraws.
    { 0x40F1C3, 0x408EB0, "SUPPORT tab: the engine's support view (ours scales it), not Thinker's zoomable one" },
    { 0x40F1EB, 0x408EB0, "SUPPORT tab: the engine's support view (ours scales it), not Thinker's zoomable one" },
};

int UndoThinkerCall(const Undo& u)
{
    BYTE* p = At(u.site_va);
    if (p[0] != 0xE8) { Log("[uimod] thinker: undo @ 0x%08X: not a call (%02X) -> left alone\n", u.site_va, p[0]); return 0; }
    const uintptr_t tgt = CallTarget(p);
    if (!InThinker(tgt)) return 0;                                   // the engine's (or ours) already
    BYTE call[5] = { 0xE8 };
    const int32_t rel = static_cast<int32_t>(reinterpret_cast<uintptr_t>(At(u.engine_va)) - reinterpret_cast<uintptr_t>(p + 5));
    memcpy(call + 1, &rel, 4);
    if (!WriteCode(p, call, 5)) { Log("[uimod] thinker: undo @ 0x%08X: write failed -> Thinker's call stands\n", u.site_va); return -1; }
    Dbg("[uimod] thinker: undo @ 0x%08X: Thinker's 0x%08X -> the engine's 0x%08X (%s)\n", u.site_va,
        static_cast<unsigned>(tgt), u.engine_va, u.why);
    return 1;
}

// The base screen's slide rails (patches.yaml group basewin_slide_rails) under a Thinker that runs its own
// BaseWin_on_status (5.6.2 on). The two baked call sites sit in the ENGINE's function, which that Thinker never
// enters; its own function makes the same two calls -- slide_show(win, 0) / slide_hide(win, 0), the same window --
// through its own pointers to the engine's functions. Both pointers are re-pointed at the same two rail thunks, on
// the pinned build only (the pointers' places are measured there), and only in an exe that was baked with the
// rails: our call at both dead sites and both thunks' first bytes. Every way the rails are NOT in force under a
// Thinker that runs its own handler is a line in the player's log, with its cause.
// Returns ThinkerSlidePointers' answer; 0 also when nothing was asked of it.
int InstallSlideRails()
{
    if (!ThinkerOwnsBaseStatusHandler()) {
        Dbg("[uimod] thinker: slide rails: no thinker.dll function is in the base screen's handler slot -> the baked "
            "call sites run\n");
        return 0;
    }
    if (!ThinkerOnPin()) {
        Log("[uimod] thinker: slide rails NOT restored: this Thinker Mod build runs its own base screen handler and is "
            "not the supported build -> its slide pointers are left alone; the base screen slides with unscaled rails\n");
        return 0;
    }
    for (const Rail& r : kSlideRails) {
        if (memcmp(At(r.site_va), r.ours, sizeof r.ours) == 0 &&
            memcmp(At(r.thunk.va), r.thunk.bytes, sizeof r.thunk.bytes) == 0) continue;
        Log("[uimod] thinker: slide rails: %s @ 0x%08X or its thunk is not baked into this exe -> Thinker's slide pointers "
            "are left alone\n", r.id, r.site_va);
        return 0;
    }
    const int r = ThinkerSlidePointers(At(kSlideRails[kRailShow].thunk.va), At(kSlideRails[kRailHide].thunk.va));
    if (r > 0)
        Dbg("[uimod] thinker: slide rails: Thinker runs its own BaseWin_on_status -> its slide_show / slide_hide pointers "
            "now enter our rail thunks 0x%08X / 0x%08X (the baked call sites 0x%08X / 0x%08X are dead code under it)\n",
            kSlideRails[kRailShow].thunk.va, kSlideRails[kRailHide].thunk.va, kSlideRails[kRailShow].site_va,
            kSlideRails[kRailHide].site_va);
    else
        Log("[uimod] thinker: slide rails NOT restored: %s -> the base screen slides with unscaled rails\n",
            r == -1 ? "the function in the base screen's handler slot is not the supported build's BaseWin_on_status"
            : r == -2 ? "Thinker's slide pointers do not hold the engine's slide_show / slide_hide"
            : r == -3 ? "Windows refused a write to Thinker's slide pointers (both are as they were)"
                      : "the handler slot changed while it was read");
    return r;
}

} // namespace

// Both answers come from the startup check's one detection (thinkerversion.cpp). A thinker.dll that attaches later
// than that is not looked for: it would meet our bytes at its own guards and stop itself.
bool ThinkerLoaded()
{
    return ThinkerPresent();
}

bool ThinkerRange(uintptr_t* lo, uintptr_t* hi)
{
    return ThinkerImageRange(lo, hi);
}

void ThinkerChainWitness()
{
    bool any = false;
    for (uint32_t i = 0; i < kNumChains; ++i) any |= g_chained[i];
    if (!any) return;
    const int g = *reinterpret_cast<const int*>(At(0x00668740));        // g_popup_scale_num
    const int canvasW = *reinterpret_cast<const int*>(At(0x006A7AEC));  // BaseWin canvas width (+0x80)
    if (!thinkerchain::Enlarged(g, canvasW)) return;
    for (uint32_t i = 0; i < kNumChains; ++i) {
        if (!g_chained[i]) continue;
        const uint32_t runs = g_chainRuns[i];
        switch (thinkerchain::Witness(runs, g_witness[i])) {
        case thinkerchain::Report::Ran:
            Dbg("[uimod] thinker: witness: %s ran (%u times so far) -> the engine reaches Thinker's function through our chain\n",
                kChains[i].id, static_cast<unsigned>(runs));
            break;
        case thinkerchain::Report::NotYet:
            Log("[uimod] thinker: witness: %s has not run during an enlarged base-screen visit (this base may not draw it; "
                "a Thinker build that no longer calls this engine site would also show this) -> logged again if it runs\n",
                kChains[i].id);
            break;
        case thinkerchain::Report::None: break;
        }
    }
}

void ThinkerChainWitnessUnavailable(bool thinkersHandler)
{
    for (uint32_t i = 0; i < kNumChains; ++i) {
        if (!g_chained[i]) continue;
        if (thinkersHandler)
            UimodLog("[uimod] thinker: witness unavailable under this Thinker build: it runs its own base screen "
                     "handler, so the leave hook the witness reports from (rowarrowfix) is not installed -> whether "
                     "the chains run is not logged\n");
        else
            UimodLog("[uimod] thinker: witness unavailable: the base screen's leave hook (rowarrowfix) is not installed "
                     "-> whether the chains run is not logged\n");
        return;
    }
}

// A NUL-terminated string Thinker left a pointer to at `ptrVa`, copied only when it lies wholly inside thinker.dll's
// readable memory (thinkerlive::ReadString). False otherwise; `out` is then "".
static bool ReadThinkerString(uint32_t ptrVa, char* out, size_t cap)
{
    if (cap) out[0] = '\0';
    if (g_thHi == 0) return false;
    const char* p = nullptr;
    memcpy(&p, At(ptrVa), sizeof p);
    return thinkerlive::ReadString(p, g_thLo, g_thHi, out, cap);
}

// Off the pin: does this Thinker place its own base-screen lines (the base-text PR)? Then its farm function gets our
// scaled font; otherwise the engine's, with ours re-issued after it (thinkerchain_core.h). [UIMod]
// DevAssumeThinkerBaseText=1 is a developer setting for test copies: not in Preferences, not for players. With
// ThinkerMismatchTest on 5.5 it gives Thinker's function our font while thinkertext.cpp stands down: 5.5's own lines
// then overlap (5.5 does not place them itself). Expected; the setting is for builds that carry the PR.
static bool ThinkerPlacesBaseText()
{
    wchar_t ini[MAX_PATH + 32];
    if (UpdateIniPathW(ini, MAX_PATH + 32) && GetPrivateProfileIntW(L"UIMod", L"DevAssumeThinkerBaseText", 0, ini) == 1) {
        UimodLog("[uimod] thinker: developer setting DevAssumeThinkerBaseText=1 -> this Thinker is treated as placing its "
                 "own base-screen lines\n");
        return true;
    }
    char version[65], date[48];
    ReadThinkerString(0x00691870, version, sizeof version);  // EngineVersion: Thinker's MOD_VERSION
    ReadThinkerString(0x00691874, date, sizeof date);        // EngineDate: Thinker's MOD_DATE
    const int ymd = thinkerchain::ParseBuildDate(date, sizeof date);
    const bool yes = thinkerchain::PlacesBaseText(version, ymd);
    const thinkercheck::Label label = thinkercheck::ParseLabel(version, sizeof version);
    char which[96];
    if (label.kind == thinkercheck::LabelKind::Develop)
        _snprintf_s(which, sizeof which, _TRUNCATE, ymd ? "a develop build of %d" : "a develop build, date unreadable", ymd);
    else if (label.kind == thinkercheck::LabelKind::Version)
        _snprintf_s(which, sizeof which, _TRUNCATE, "'%s'", version);
    else
        _snprintf_s(which, sizeof which, _TRUNCATE, "an unrecognised version string");
    Log("[uimod] thinker: base-screen font decision: %s (Thinker: %s)\n",
        yes ? "this build places its own base-screen lines -> Thinker's farm function is to get our scaled font"
            : "this build is not known to place its own base-screen lines -> Thinker's farm function is to keep the "
              "engine's font, ours set after it for the engine's text",
        which);
    return yes;
}

void InstallThinkerCompat()
{
    const bool present = ThinkerPresent();
    // Undos replace Thinker's calls: measured on the pinned build only, not installed on any other (reduced mode).
    // Chains hold no address inside thinker.dll and run beside any build (thinkerchain_core.h).
    const bool onPin = ThinkerOnPin();
    if (!ThinkerImageRange(&g_thLo, &g_thHi)) g_thLo = g_thHi = 0;
    if (present) {
        Log("[uimod] thinker: PRACX + Thinker compatibility pass (%u sites, %u chains)%s\n", kNumSites, kNumChains,
            onPin ? "" : " -- not the supported build: the SUPPORT-tab undos are NOT installed (the chains are still tried)");
    }

    thinkersites::View view;
    view.read = &ReadLive;
    view.thinkerLo = static_cast<uint32_t>(g_thLo);
    view.thinkerHi = static_cast<uint32_t>(g_thHi);
    thinkersites::Action plan[thinkersites::kMaxSites];
    char why[thinkersites::kMaxSites][thinkersites::kWhyLen];
    thinkersites::Plan(kSites, kNumSites, view, plan, why);
    // A site the plan writes but Windows will not let us write takes its whole group out BEFORE anything is written.
    for (uint32_t i = 0; i < kNumSites; ++i) {
        if (plan[i] != thinkersites::Action::Write || CanWrite(At(kSites[i].va), kSites[i].len)) continue;
        for (uint32_t j = 0; j < kNumSites; ++j) {
            if (kSites[j].mode == kMinImm32 || strcmp(kSites[j].group, kSites[i].group) != 0) continue;
            if (plan[j] != thinkersites::Action::Write) continue;
            plan[j] = thinkersites::Action::SkipGroup;
            _snprintf_s(why[j], thinkersites::kWhyLen, _TRUNCATE, "its group %s is not applied: %s cannot be made writable",
                        kSites[i].group, kSites[i].id);
        }
    }

    int applied = 0, already = 0, failed = 0;
    bool cannotStart = false;
    for (uint32_t i = 0; i < kNumSites; ++i) {
        const Site& s = kSites[i];
        BYTE* p = At(s.va);
        switch (plan[i]) {
        case thinkersites::Action::AlreadyOurs:
            Dbg("[uimod] thinker: %s @ 0x%08X already carries our bytes\n", s.id, s.va);
            ++already;
            break;
        case thinkersites::Action::MinEnough:
            Dbg("[uimod] thinker: %s @ 0x%08X already holds 0x%08X, at least the 0x%08X we need -> left as it is\n", s.id, s.va,
                thinkersites::Imm32(p), thinkersites::Imm32(s.ours));
            ++already;
            break;
        case thinkersites::Action::Write:
        case thinkersites::Action::MinWrite: {
            // Judged over the whole window: Thinker's write_call rewrites only the rel32 of a call the clean base already has.
            bool hadThinker = false;
            for (uint32_t k = 0; k < s.nwindows; ++k)
                hadThinker |= memcmp(p + s.windows[k].off, s.clean + s.windows[k].off, s.windows[k].len) != 0;
            if (!WriteCode(p, s.ours, s.len)) {
                Log("[uimod] thinker: %s @ 0x%08X NOT applied: the write did not land\n", s.id, s.va);
                ++failed;
                cannotStart |= s.mode == kMinImm32;
                break;
            }
            Dbg("[uimod] thinker: %s @ 0x%08X applied (%u bytes%s)\n", s.id, s.va, s.len,
                hadThinker ? ", over Thinker's write" : s.mode == kExcluded ? ", clean on disk, no Thinker write there" : "");
            ++applied;
            break;
        }
        case thinkersites::Action::SkipGroup:
            Log("[uimod] thinker: %s @ 0x%08X NOT applied: %s\n", s.id, s.va, why[i]);
            ++failed;
            break;
        case thinkersites::Action::Fatal:
            Log("[uimod] thinker: %s @ 0x%08X cannot be applied: %s\n", s.id, s.va, why[i]);
            ++failed;
            cannotStart = true;
            break;
        }
    }
    int chained = 0, chainFailed = 0;
    if (present) {                                           // any Thinker build: no address inside thinker.dll
        // the pin: thinkertext.cpp re-anchors Thinker's lines -- asked, not assumed (its byte checks can fail)
        const bool placed = onPin && ThinkerTextWillPlace();
        const char* const pinned = !onPin ? nullptr
            : placed ? "and thinkertext re-anchors Thinker's lines -> Thinker's farm function is to get our scaled font"
                     : "but thinkertext's checks fail (it will not re-anchor Thinker's lines) -> the off-pin rule decides";
        if (pinned) (placed ? Dbg : Log)("[uimod] thinker: base-screen font decision: the supported build, %s\n", pinned);
        const bool fontToThinker = placed || ThinkerPlacesBaseText();
        for (uint32_t i = 0; i < kNumChains; ++i) {
            const int r = InstallChain(i, fontToThinker);
            if (r > 0) ++chained;
            else if (r < 0) ++chainFailed;
        }
    }
    int undone = 0, undoFailed = 0;
    if (onPin) {
        for (const Undo& u : kUndo) {
            const int r = UndoThinkerCall(u);
            if (r > 0) ++undone; else if (r < 0) ++undoFailed;
        }
    }
    Log("[uimod] thinker: %d site(s) applied, %d already ours, %d failed; %d chain(s) installed, %d failed; %d Thinker call(s) undone, %d failed\n",
        applied, already, failed, chained, chainFailed, undone, undoFailed);
    if (present) InstallSlideRails();                        // any build: off the pin it says what is not in force

    // The one failure the game cannot run with: a baked sibling site fills 2 MB of the buffer this size allocates, so
    // a smaller size is a heap overrun whenever that code runs -- not something a player avoids by staying out of one
    // screen (user 2026-11-14). Say so and stop.
    if (cannotStart) ThinkerCannotStart();
}
