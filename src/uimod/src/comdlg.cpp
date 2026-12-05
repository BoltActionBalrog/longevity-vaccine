// comdlg.cpp -- the game's Windows file dialogs open in front of the game, and work.
//
// The defect (owner's scenario-editor run, 2026-11-26, Fullscreen at 4K): Save opened the Windows "Save As" dialog
// BEHIND the game. The game sat in the dialog's modal loop -- the screen frozen, clicks on it doing nothing -- until
// Alt+F4 dropped the game out of the topmost band and showed the dialog. Every player can meet it: save_game takes the
// Windows dialog whenever the map window is not "visible", the game is halted, or the WindowsFileBox pref is 1;
// load_game whenever WindowsFileBox is 1; the editor's map save (0x5ABB90) always.
//
// Why it was behind: the engine's two wrappers (0x634C30 save, 0x634CF0 open) fill an OPENFILENAMEA with
// hwndOwner = NULL, so the dialog is an unowned top-level window, created below any topmost window -- and in
// Fullscreen ours is topmost (PRACX's own, or the safety layer's for the scaled popup, with the letterbox backdrop and
// the pointer clip). The safety layer drops topmost when the game stops being the foreground window, but the game
// never stopped: the dialog belongs to the game's own thread, so no WM_ACTIVATEAPP came, and on its WM_ACTIVATE
// (inactive) the game was still the foreground window.
//
// The fix, at the two import slots both wrappers call through (0x6501F6 jmp [0x669394] GetSaveFileNameA, 0x6501FC
// jmp [0x669398] GetOpenFileNameA -- the exe's only comdlg32 imports): our wrapper runs whatever the slot held, which
// under PRACX is PRACX's own wrapper (pracx.cpp PRACXGetSaveFileName: it sets m_fShowingCommDialog, which keeps its
// Fullscreen from minimising on focus loss, and posts WM_COMMON_DIALOG_DONE, which nothing handles), so PRACX's part
// still runs, inside ours. Around the call, on the game window's thread:
//   * the safety layer holds nothing (vidmode.cpp VidModeDialogBegin / End -> vidsafety.h World::dialog): topmost,
//     the clip and the backdrop are released before the dialog exists, nothing is re-placed while it is open, our
//     scaled Fullscreen does not minimise on focus loss (as PRACX's does not), and everything is re-stated when it
//     returns -- OK, Cancel or an error alike (__finally);
//   * an unowned dialog gets the game window as its owner (only while that window is visible and not minimised): an
//     owned window always stays above its owner, the game window is disabled while the dialog is modal over it (a
//     click on it brings the dialog forward instead of hiding it), and Windows places the dialog over the game's
//     monitor. The field is put back after the call.
// Fullscreen, Borderless and Windowed alike (in Windowed nothing is held anyway); no resolution enters into it.
//
// Diagnostic (the owner's run, same day): one line per dialog -- which engine path asked for it (the return address
// of 0x634C30 / 0x634CF0, read only when those functions' bytes are the expected ones) and the three conditions
// save_game decides by (the map window's visibility, with its chain; GameHalted; WindowsFileBox as the engine reads
// it). Rate-limited.

#include "comdlg.h"

#include <windows.h>
#include <commdlg.h>
#include <intrin.h>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#include "mapvis.h"
#include "vidmode.h"
#include "uimodlog.h"

#pragma intrinsic(_ReturnAddress, _AddressOfReturnAddress)

void UimodLog(const char* msg);

namespace {

constexpr uintptr_t kImageBase = 0x400000;
constexpr uintptr_t kVA_SlotSave = 0x669394;   // IAT: comdlg32!GetSaveFileNameA
constexpr uintptr_t kVA_SlotOpen = 0x669398;   // IAT: comdlg32!GetOpenFileNameA
constexpr uintptr_t kVA_JmpSave  = 0x6501F6;   // jmp dword ptr [0x669394]
constexpr uintptr_t kVA_JmpOpen  = 0x6501FC;   // jmp dword ptr [0x669398]
constexpr uintptr_t kVA_DlgSave  = 0x634C30;   // the engine's save wrapper (thiscall, the file-dialog object)
constexpr uintptr_t kVA_DlgOpen  = 0x634CF0;   // the engine's open wrapper
constexpr uintptr_t kVA_MainHwnd = 0x9B7B28;   // g_main_hwnd
constexpr uintptr_t kVA_GameHalted = 0x68F21C;
constexpr uintptr_t kVA_PrefsFile = 0x6900CC;  // char*: the prefs file prefs_get_2 reads (GetPrivateProfileStringA)
constexpr uintptr_t kVA_PrefsSect = 0x6900D0;  // char*: its section
// each wrapper: sub esp,4Ch ; push ebx ; push esi ; mov esi,ecx ; push edi -- then movs and one balanced
// `push ; push ; call ; add esp,8` (the strcpy at +0x38) until `push eax ; ... call <jmp thunk>`: at our entry the
// wrapper's own return address is 0x4C + 3*4 + 4 (the argument) + 4 (ours) above
const BYTE kDlgHead[8] = { 0x83, 0xEC, 0x4C, 0x53, 0x56, 0x8B, 0xF1, 0x57 };
constexpr uint32_t kOuterRetOfs = 0x60;
struct Wrapper { uintptr_t fn, push, call, thunk; };
constexpr Wrapper kSave = { kVA_DlgSave, 0x634CB1, 0x634CDC, kVA_JmpSave };
constexpr Wrapper kOpen = { kVA_DlgOpen, 0x634D71, 0x634D9C, kVA_JmpOpen };
// each engine path and the rule it took the Windows dialog by (save_game 0x5AA1A8..0x5AA1BB, load_game
// 0x5AACB2..0x5AACD1, the map save always)
struct Caller { uint32_t ret; const char* name; const char* rule; };
const Caller kCallers[] = {
    { 0x5AA1D5, "save_game", "save_game uses the game's own dialog only with map visible=1, GameHalted=0, WindowsFileBox=0" },
    { 0x5ABC45, "the scenario editor's map save (save_map 0x5ABB90)", "the map save always uses the Windows dialog" },
    { 0x5AACDE, "load_game", "load_game uses the game's own dialog only with WindowsFileBox=0" },
};
constexpr int kMaxLines = 32;


using FFileDlg = BOOL(WINAPI*)(LPOPENFILENAMEA);
FFileDlg g_prevSave = nullptr;
FFileDlg g_prevOpen = nullptr;
bool g_saveFrameOk = false, g_openFrameOk = false;
int  g_lines = 0;

BYTE* At(uintptr_t va) { return reinterpret_cast<BYTE*>(GetModuleHandleW(nullptr)) + (va - kImageBase); }
template <typename T> T Rd(uintptr_t va) { return *reinterpret_cast<const T*>(At(va)); }

void Log(const char* fmt, ...)
{
    char s[1400];
    va_list ap;
    va_start(ap, fmt);
    _vsnprintf_s(s, sizeof s, _TRUNCATE, fmt, ap);
    va_end(ap);
    UimodLog(s);
}

// The wrapper's bytes are the measured ones: the frame offset to its own return address holds.
bool FrameOk(const Wrapper& w)
{
    if (memcmp(At(w.fn), kDlgHead, sizeof kDlgHead) != 0 || *At(w.push) != 0x50 || *At(w.call) != 0xE8) return false;
    int32_t rel;
    memcpy(&rel, At(w.call) + 1, 4);
    return w.call + 5 + rel == w.thunk;
}

// The game window, when it can own a dialog: it exists, is this thread's, is visible and is not minimised (an owned
// window is hidden with a minimised owner).
HWND GameOwner()
{
    const HWND h = Rd<HWND>(kVA_MainHwnd);
    if (!h || !IsWindow(h) || GetWindowThreadProcessId(h, nullptr) != GetCurrentThreadId()) return nullptr;
    if (!IsWindowVisible(h) || IsIconic(h)) return nullptr;
    return h;
}

// The pref as vanilla's prefs_get_2 reads it: the string from its file and section (default "0"), then atoi -- with
// the raw text beside it. Thinker 5.6 (the supported target) replaces prefs_get_2 with GetPrivateProfileIntA over the
// same file and section; the two differ only for a value like "0x1", which the raw text shows.
void WindowsFileBox(char* out, size_t n)
{
    const char* const file = Rd<const char*>(kVA_PrefsFile);
    const char* const sect = Rd<const char*>(kVA_PrefsSect);
    if (!file || !sect) { _snprintf_s(out, n, _TRUNCATE, "?"); return; }
    char v[64];
    GetPrivateProfileStringA(sect, "WindowsFileBox", "0", v, sizeof v, file);
    _snprintf_s(out, n, _TRUNCATE, "%d (raw '%s')", atoi(v), v);
}

void Diagnose(bool save, const void* ret, void* const* frame, bool owned)
{
    // each dialog's line is a development diagnostic ([UIMod] DebugLog=1, uimodlog.h): nothing read or formatted off
    if (!UimodDebugLogOn() || g_lines >= kMaxLines) return;
    ++g_lines;
    const Wrapper& w = save ? kSave : kOpen;
    const bool frameOk = save ? g_saveFrameOk : g_openFrameOk;
    char from[96];
    const char* rule = "an engine path this module does not know";
    const uintptr_t r = reinterpret_cast<uintptr_t>(ret);
    if (frameOk && r == w.call + 5) {
        const uint32_t outer = *reinterpret_cast<const uint32_t*>(reinterpret_cast<const BYTE*>(frame) + kOuterRetOfs);
        const char* name = nullptr;
        for (const Caller& c : kCallers)
            if (c.ret == outer) { name = c.name; rule = c.rule; }
        if (name) _snprintf_s(from, sizeof from, _TRUNCATE, "%s (%08X)", name, static_cast<unsigned>(outer));
        else _snprintf_s(from, sizeof from, _TRUNCATE, "an unlisted caller of %08X (%08X)", static_cast<unsigned>(w.fn),
                         static_cast<unsigned>(outer));
    } else {
        _snprintf_s(from, sizeof from, _TRUNCATE, "%08X", static_cast<unsigned>(r));
    }
    char chain[640], wfb[96];
    const bool vis = MapVisDescribe(chain, sizeof chain);
    WindowsFileBox(wfb, sizeof wfb);
    Log("[uimod] comdlg: the Windows %s dialog, asked for by %s: map window visible=%d, GameHalted=%d, WindowsFileBox=%s "
        "(%s); map chain: %s; owner %s%s\n",
        save ? "Save" : "Open", from, vis ? 1 : 0, Rd<int>(kVA_GameHalted), wfb, rule, chain,
        owned ? "set to the game window" : "left as the engine set it",
        g_lines == kMaxLines ? " (last comdlg line this run)" : "");
}

// Only the call: __finally may not share a function with C++ objects that unwind.
BOOL CallDialog(FFileDlg fn, LPOPENFILENAMEA ofn, bool began, HWND setOwner)
{
    BOOL r = FALSE;
    __try {
        r = fn(ofn);
    } __finally {
        if (setOwner && ofn->hwndOwner == setOwner) ofn->hwndOwner = nullptr;
        VidModeDialogEnd(began);
    }
    return r;
}

BOOL Run(bool save, LPOPENFILENAMEA ofn, const void* ret, void* const* frame)
{
    const FFileDlg fn = save ? g_prevSave : g_prevOpen;
    HWND owner = nullptr;
    if (ofn && ofn->lStructSize >= sizeof(OPENFILENAME_NT4A) && !ofn->hwndOwner) owner = GameOwner();
    Diagnose(save, ret, frame, owner != nullptr);
    if (owner) ofn->hwndOwner = owner;
    const bool began = VidModeDialogBegin();
    return CallDialog(fn, ofn, began, owner);
}

BOOL WINAPI WrapGetSaveFileNameA(LPOPENFILENAMEA ofn)
{
    return Run(true, ofn, _ReturnAddress(), static_cast<void* const*>(_AddressOfReturnAddress()));
}

BOOL WINAPI WrapGetOpenFileNameA(LPOPENFILENAMEA ofn)
{
    return Run(false, ofn, _ReturnAddress(), static_cast<void* const*>(_AddressOfReturnAddress()));
}

// The slot is the one the jmp thunk reads, and it holds a function (PRACX's wrapper or comdlg32's own).
bool Wrap(uintptr_t slotVa, uintptr_t thunkVa, void* ours, FFileDlg* prev)
{
    const BYTE* t = At(thunkVa);
    uint32_t abs;
    memcpy(&abs, t + 2, 4);
    if (t[0] != 0xFF || t[1] != 0x25 || abs != static_cast<uint32_t>(reinterpret_cast<uintptr_t>(At(slotVa)))) return false;
    FFileDlg* slot = reinterpret_cast<FFileDlg*>(At(slotVa));
    const FFileDlg cur = *slot;
    MEMORY_BASIC_INFORMATION mbi{};
    const DWORD exec = PAGE_EXECUTE | PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY;
    if (!cur || !VirtualQuery(reinterpret_cast<const void*>(cur), &mbi, sizeof mbi) || mbi.State != MEM_COMMIT ||
        !(mbi.Protect & exec))
        return false;
    DWORD old;
    if (!VirtualProtect(slot, sizeof *slot, PAGE_READWRITE, &old)) return false;
    *prev = cur;                                   // before the slot is live
    *slot = reinterpret_cast<FFileDlg>(ours);
    VirtualProtect(slot, sizeof *slot, old, &old);
    return true;
}

const char* Holder(FFileDlg f)
{
    HMODULE m = nullptr;
    if (!GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                            reinterpret_cast<LPCSTR>(f), &m) || !m)
        return "?";
    static char name[2][MAX_PATH];
    static int k = 0;
    char* const out = name[k++ & 1];
    if (!GetModuleFileNameA(m, out, MAX_PATH)) return "?";
    const char* base = strrchr(out, '\\');
    return base ? base + 1 : out;
}

} // namespace

void InstallComDlg()
{
    g_saveFrameOk = FrameOk(kSave);
    g_openFrameOk = FrameOk(kOpen);
    const bool s = Wrap(kVA_SlotSave, kVA_JmpSave, reinterpret_cast<void*>(&WrapGetSaveFileNameA), &g_prevSave);
    const bool o = Wrap(kVA_SlotOpen, kVA_JmpOpen, reinterpret_cast<void*>(&WrapGetOpenFileNameA), &g_prevOpen);
    if (!s && !o) {
        UimodLog("[uimod] comdlg: the file-dialog import slots are not the expected ones -> Windows file dialogs left as "
                 "they are (they can open behind a Fullscreen game)\n");
        return;
    }
    Log("[uimod] comdlg: Windows file dialogs open in front of the game (Save %s, Open %s; around %s / %s); the "
        "engine's wrapper frames %s/%s\n",
        s ? "wrapped" : "NOT wrapped", o ? "wrapped" : "NOT wrapped", s ? Holder(g_prevSave) : "-",
        o ? Holder(g_prevOpen) : "-", g_saveFrameOk ? "ok" : "unexpected", g_openFrameOk ? "ok" : "unexpected");
}
