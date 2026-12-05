// mapvis.cpp -- diagnostic: the moment the world map stops counting as visible, and who did it.
//
// Why (owner's scenario-editor run, 2026-11-26): the map stopped redrawing (the selected-tile indicators vanished; a
// deleted stack disappeared only after leaving and re-entering the editor), and Save then opened the Windows dialog
// instead of the game's own: save_game 0x5A9EB0 takes the in-game FileDlg only while Win_is_visible(MapWin_g's
// window) (0x5AA1A8) and !GameHalted and the WindowsFileBox pref is 0 -- the pref was 0, so the map window was not
// "visible". Nothing else in the log said when or why.
//
// Win_is_visible 0x5F7E90 = bit 0 of the window's +0x9C flags, and the same of every parent up the +0xC4 chain. The
// writers (every store to [reg+0x9C] in the exe's .text, swept 2026-11-26 by hand and again by the cold audit -- the
// rest are other objects' fields; test_mapvis_exec pins the Win code's set): Win_show
// 0x5ED9D0 sets bit 0 -- but only while bit 2 ("initialised", set by Win_init 0x5EC604) is set: a closed window's
// Win_show is a no-op (0x5ED9E4); Win_hide 0x5EDCD0 clears bit 0; Win_close 0x5EB640 zeroes the flags and cuts the
// parent link (only Win_init brings the window back); Win_init edits bits 1 and 2; the Win constructor 0x5EB3D0 zeroes
// them; Win_update_back_to_window / Win_update_window_to_buffer (0x5F7EC0 / 0x5F8140) clear / set bit 0 for their own
// call and then store the whole saved +0x9C dword back (0x5F80D5 / 0x5F834C) -- a show / hide / close of the same
// window from inside them would be undone, and its line's "map visible" wrong (no such path found, 2026-11-26). The
// parent link: Win_init (after its own Win_close), Win_close's detach, and an add-child used by menus.
// So the entries of Win_show, Win_hide and Win_close are detoured: when the window is the map's or one of its parents
// and the call changes something, one line says what (shown, hidden, closed, or a Win_show IGNORED because the window is
// closed), from where (module+offset for any code outside the exe -- under Thinker 5.6 the map is shown and hidden
// from thinker.dll), the code addresses on the stack above it, what the map's visibility is after the call, and what the
// editor was doing. No behaviour change: the stub runs the original function on, every register intact.
//
// Lines: a close is always logged (rare by nature: Win_init's own Win_close is the usual one). A show, an ignored show
// or a hide: each (what, depth, caller) the first time and at its 2nd, 4th, 8th ... repeat with the count -- so a long
// session's routine show / hide pairs, or the shows of a closed map, cannot use up the budget before the editor run --
// and in the scenario editor every one, for the first kEditorLines (then a notice and the rule again). A hard cap of
// kMaxLines in all, with a notice; every new (what, depth, caller) costs a logged line, so the key table (kKeys =
// kMaxLines) cannot fill before the cap. Whatever is or is not logged, each window of the chain keeps its LAST change
// (show / hide / close; a hide from inside Win_close -- its virtual hide at 0x5EB725, returning to 0x5EB728 -- is the
// close's own step and does not replace the close) and, apart, the shows ignored since; MapVisDescribe prints them:
// the file-dialog line (comdlg.cpp) always says who last hid or closed the map. Release build: the owner's runs are
// what it is for.
//
// MapVisDescribe: the chain as it is now, each window's last change with it, for the file-dialog line.

#include "mapvis.h"
#include "uimodlog.h"

#include <windows.h>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstring>

void UimodLog(const char* msg);

namespace {

constexpr uintptr_t kImageBase = 0x400000;
constexpr uintptr_t kVA_WinShow  = 0x5ED9D0;   // thiscall(Win*, int) RET 4
constexpr uintptr_t kVA_WinHide  = 0x5EDCD0;   // thiscall(Win*)
constexpr uintptr_t kVA_WinClose = 0x5EB640;   // thiscall(Win*)
constexpr uintptr_t kVA_MapWin   = 0x9156B0;   // MapWin_g: the Console object; its window is its virtual base
constexpr uintptr_t kVA_GameState = 0x9A64C0;  // bit 0x40 = scenario editor
constexpr uintptr_t kVA_EditMode  = 0x945AE0;  // g_editor_edit_mode ("Editing:" index)
constexpr uintptr_t kVA_ConsoleMode = 0x7CD11C;   // g_console_mode_id (0x3EA = the editor palette panel)
constexpr uintptr_t kVA_GameHalted = 0x68F21C;
constexpr uint32_t  kVA_CloseHideRet = 0x5EB728;  // Win_close's `call [edx+8]` (its window's hide) returns here
constexpr uint32_t  kVA_CloseChildRet = 0x5EB889; // Win_close's `call Win_close` on each child (0x5EB884) returns here
constexpr int kOfsFlags = 0x9C, kOfsParent = 0xC4;
constexpr uint32_t kShown = 1, kInited = 4;    // +0x9C bit 0 (Win_is_visible), bit 2 (Win_show acts only with it)
constexpr int kMaxChain = 8;
constexpr int kEditorLines = 256, kMaxLines = 512, kKeys = kMaxLines;
static_assert(kKeys >= kMaxLines, "a new key is always a logged line: the table must hold one per line");

// whole instructions, no relative operand (an absolute address moves unchanged)
const BYTE kShowHead[6]  = { 0x83, 0xEC, 0x14, 0x56, 0x8B, 0xF1 };          // sub esp,14h ; push esi ; mov esi,ecx
const BYTE kHideHead[5]  = { 0x53, 0x8B, 0xD9, 0x56, 0x57 };                // push ebx ; mov ebx,ecx ; push esi ; push edi
const BYTE kCloseHead[6] = { 0x51, 0xA1, 0xCC, 0x7A, 0x9B, 0x00 };          // push ecx ; mov eax,[9B7ACCh]

BYTE* g_showRest = nullptr;
BYTE* g_hideRest = nullptr;
BYTE* g_closeRest = nullptr;
BYTE* g_map = nullptr;                  // the map window, once the Console exists
uintptr_t g_exeLo = 0, g_exeHi = 0;     // the exe's image
int   g_lines = 0, g_editorLines = 0;
bool  g_capSaid = false, g_editorSaid = false;
struct Key { int what, depth; uint32_t ret; int count; };
Key   g_keys[kKeys];                    // 8 KB
int   g_nKeys = 0;
struct Event { bool set; int what; uint32_t ret, flags; int count; bool editor; BYTE* via; uint32_t viaRet; int viaCount; };
struct Last { BYTE* win; Event change, ignored; };   // per depth: the window, its last change, ignored shows since
Last  g_last[kMaxChain];                // logged or not

BYTE* At(uintptr_t va) { return reinterpret_cast<BYTE*>(GetModuleHandleW(nullptr)) + (va - kImageBase); }
template <typename T> T Rd(uintptr_t va) { return *reinterpret_cast<const T*>(At(va)); }

void Log(const char* fmt, ...)
{
    char s[1024];
    va_list ap;
    va_start(ap, fmt);
    _vsnprintf_s(s, sizeof s, _TRUNCATE, fmt, ap);
    va_end(ap);
    UimodLog(s);
}

// The map's window: MapWin_g + the virtual-base offset its vbtable holds (save_game 0x5AA196: mov ecx,[MapWin_g] ;
// mov ecx,[ecx+4] ; add ecx,MapWin_g). The vbtable is the exe's (.rdata); before the Console constructor ran the pointer
// is 0. Kept once found: the Console is a static object.
BYTE* MapWindow()
{
    if (g_map) return g_map;
    BYTE* const con = At(kVA_MapWin);
    const uintptr_t vbt = *reinterpret_cast<const uintptr_t*>(con);
    if (vbt < g_exeLo || vbt + 8 > g_exeHi) return nullptr;
    g_map = con + *reinterpret_cast<const int*>(vbt + 4);
    return g_map;
}

// The map window and its parents, nearest first (the walk Win_is_visible itself makes). Returns the count.
int Chain(BYTE* out[kMaxChain])
{
    int n = 0;
    for (BYTE* w = MapWindow(); w && n < kMaxChain; w = *reinterpret_cast<BYTE**>(w + kOfsParent)) out[n++] = w;
    return n;
}

uint32_t Flags(const BYTE* w) { return *reinterpret_cast<const uint32_t*>(w + kOfsFlags); }

// An address as something that can be looked up later: the exe's as is; another module's as name+0xRVA (thinker.dll
// and the rest load where ASLR puts them); anything else with "(no module)".
void Where(uint32_t a, char* out, size_t n)
{
    if (a >= g_exeLo && a < g_exeHi) { _snprintf_s(out, n, _TRUNCATE, "%08X", a); return; }
    HMODULE m = nullptr;
    char path[MAX_PATH];
    if (GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                           reinterpret_cast<LPCSTR>(static_cast<uintptr_t>(a)), &m) && m &&
        GetModuleFileNameA(m, path, sizeof path)) {
        const char* base = strrchr(path, '\\');
        _snprintf_s(out, n, _TRUNCATE, "%s+0x%X", base ? base + 1 : path,
                    static_cast<unsigned>(a - reinterpret_cast<uintptr_t>(m)));
        return;
    }
    _snprintf_s(out, n, _TRUNCATE, "%08X (no module)", a);
}

// Code: an executable, committed page of a loaded image.
bool IsCode(uint32_t a)
{
    if (a < 0x10000) return false;
    MEMORY_BASIC_INFORMATION mbi{};
    if (!VirtualQuery(reinterpret_cast<const void*>(static_cast<uintptr_t>(a)), &mbi, sizeof mbi)) return false;
    const DWORD exec = PAGE_EXECUTE | PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY;
    return mbi.State == MEM_COMMIT && mbi.Type == MEM_IMAGE && (mbi.Protect & exec);
}

// Up to four code addresses on the stack above the return address: the callers further up (a guess per address --
// any dword that points into loaded code -- but it is what says WHICH path when the direct caller is shared). Never
// reads past the thread's stack base. Only for a line that is logged.
void StackCallers(const uint32_t* sp, char* out, size_t n)
{
    const NT_TIB* tib = reinterpret_cast<const NT_TIB*>(NtCurrentTeb());
    const uint32_t* const top = static_cast<const uint32_t*>(tib->StackBase);
    size_t o = 0;
    int k = 0;
    out[0] = '\0';
    for (const uint32_t* p = sp + 1; p + 1 <= top && p < sp + 48 && k < 4; ++p) {
        if (!IsCode(*p)) continue;
        char w[96];
        Where(*p, w, sizeof w);
        const int r = _snprintf_s(out + o, n - o, _TRUNCATE, "%s%s", k ? " " : "", w);
        if (r < 0) break;
        o += static_cast<size_t>(r);
        ++k;
    }
}

void EditorState(char* out, size_t n)
{
    const int gs = Rd<int>(kVA_GameState);
    _snprintf_s(out, n, _TRUNCATE, "editor %s, edit mode %d, console mode 0x%X, GameHalted=%d",
                (gs & 0x40) ? "on" : "off", Rd<int>(kVA_EditMode), static_cast<unsigned>(Rd<int>(kVA_ConsoleMode)),
                Rd<int>(kVA_GameHalted));
}

enum What { kShow = 0, kIgnored, kHide, kClose };

// Logged? See the header: a close always; a show, an ignored show or a hide at its caller's 1st, 2nd, 4th ...
// occurrence, and in the editor every one for the first kEditorLines. *count = the occurrence (0 = past the cap, not
// counted). A hard cap over all.
bool Admit(What what, int depth, uint32_t ret, bool editor, int* count)
{
    *count = 0;
    if (g_lines >= kMaxLines) {
        if (!g_capSaid) { g_capSaid = true; UimodLog("[uimod] mapvis: line cap reached -> no more mapvis lines this run\n"); }
        return false;
    }
    int i = 0;
    while (i < g_nKeys && !(g_keys[i].what == what && g_keys[i].depth == depth && g_keys[i].ret == ret)) ++i;
    if (i == g_nKeys) {
        if (g_nKeys == kKeys) return false;            // cannot happen before the cap (static_assert above)
        g_keys[g_nKeys++] = { what, depth, ret, 0 };
    }
    *count = ++g_keys[i].count;
    if (what == kClose) return true;
    if (editor) {
        if (g_editorLines < kEditorLines) { ++g_editorLines; return true; }
        if (!g_editorSaid) {
            g_editorSaid = true;
            UimodLog("[uimod] mapvis: the editor's every-change budget is spent -> from here each caller's 1st, 2nd, 4th "
                     "... show / hide only (a close is always logged; the file-dialog line names the last change)\n");
        }
    }
    return (*count & (*count - 1)) == 0;               // 1, 2, 4, 8, ...
}

// The last change of chain[depth], logged or not. A record belongs to its window: a depth whose window changed (the
// chain re-linked to another parent) starts afresh; while a closed window is unlinked the records above it are left
// alone, and stand again when Win_init links it back to the same parent. A close made by a parent's own close (its
// child loop, 0x5EB884) names that parent and the parent's closer.
void Record(BYTE* const chain[], int n, int depth, Event e)
{
    for (int i = 0; i < n && i < kMaxChain; ++i)
        if (g_last[i].win != chain[i]) g_last[i] = { chain[i], {}, {} };
    Last& l = g_last[depth];
    if (e.what == kIgnored) { l.ignored = e; return; }
    if (e.what == kHide && e.ret == kVA_CloseHideRet && l.change.set && l.change.what == kClose) return;   // the close's own step
    if (e.what == kClose && e.ret == kVA_CloseChildRet && depth + 1 < n && g_last[depth + 1].change.set &&
        g_last[depth + 1].change.what == kClose) {
        e.via = chain[depth + 1];
        e.viaRet = g_last[depth + 1].change.ret;
        e.viaCount = g_last[depth + 1].change.count;
    }
    l.change = e;
    l.ignored = {};
}

// kind: 0 = Win_show, 1 = Win_hide, 2 = Win_close. `sp` = the caller's stack as the stub saw it: sp[0] = the return
// address. Runs before the original function, on the game thread. Cheap when the window is not the map's: the map
// window is top-level, so its chain is one or two windows and no system call is made.
void __cdecl OnWinCall(int kind, BYTE* win, const uint32_t* sp)
{
    if (!win) return;
    BYTE* chain[kMaxChain];
    const int n = Chain(chain);
    int depth = -1;
    for (int i = 0; i < n && depth < 0; ++i)
        if (chain[i] == win) depth = i;
    if (depth < 0) return;
    const uint32_t f = Flags(win);
    What what;
    if (kind == 0) {
        if (f & kShown) return;                         // already shown: the engine returns at once
        what = (f & kInited) ? kShow : kIgnored;        // a closed window: Win_show does nothing (0x5ED9E4)
    } else if (kind == 1) {
        if (!(f & kShown)) return;                      // already hidden
        what = kHide;
    } else {
        if (f == 0) return;                             // already closed
        what = kClose;
    }
    // the map's visibility once the call has run (Win_is_visible over the chain, this window's bit as the call leaves it)
    bool after = true;
    for (int i = 0; i < n; ++i) {
        const bool bit = i == depth ? what == kShow : (Flags(chain[i]) & kShown) != 0;
        if (!bit) after = false;
    }
    const bool editor = (Rd<int>(kVA_GameState) & 0x40) != 0;
    int count;
    const bool admit = Admit(what, depth, sp[0], editor, &count);
    Record(chain, n, depth, { true, what, sp[0], f, count, editor, nullptr, 0, 0 });
    if (!admit) return;
    ++g_lines;
    char from[96], up[400], ed[96], rep[64] = "";
    Where(sp[0], from, sizeof from);
    StackCallers(sp, up, sizeof up);
    EditorState(ed, sizeof ed);
    if (count > 1) _snprintf_s(rep, sizeof rep, _TRUNCATE, " (x%d from this caller)", count);
    static const char* const kDid[] = { "SHOWN by Win_show", "Win_show IGNORED (the window is closed: flags %08X)",
                                        "HIDDEN by Win_hide", "CLOSED by Win_close (flags %08X -> 0, parent link cut)" };
    char did[128];
    _snprintf_s(did, sizeof did, _TRUNCATE, kDid[what], static_cast<unsigned>(f));
    const char* const who = depth == 0 ? "the map window" : "a parent of the map window";
    if (what == kHide && sp[0] == kVA_CloseHideRet) strcat_s(did, " (Win_close's own hide step)");
    // the stack list last: a long one is what truncation cuts, never the visibility or the editor state
    Log("[uimod] mapvis: %s %08X (depth %d) %s from %s%s -> map visible=%d; %s; above it: %s\n", who,
        static_cast<unsigned>(reinterpret_cast<uintptr_t>(win)), depth, did, from, rep, after ? 1 : 0, ed,
        up[0] ? up : "none");
}

__declspec(naked) void StubWinShow()
{
    __asm {
        pushad
        lea  eax, [esp + 32]            // the caller's stack: [eax] = its return address
        push eax
        push ecx                        // the window
        push 0
        call OnWinCall
        add  esp, 12
        popad
        jmp  dword ptr [g_showRest]
    }
}

__declspec(naked) void StubWinHide()
{
    __asm {
        pushad
        lea  eax, [esp + 32]
        push eax
        push ecx
        push 1
        call OnWinCall
        add  esp, 12
        popad
        jmp  dword ptr [g_hideRest]
    }
}

__declspec(naked) void StubWinClose()
{
    __asm {
        pushad
        lea  eax, [esp + 32]
        push eax
        push ecx
        push 2
        call OnWinCall
        add  esp, 12
        popad
        jmp  dword ptr [g_closeRest]
    }
}

// The entry's whole-instruction head goes to a trampoline (head + jmp back), the entry becomes jmp stub (+ nops).
bool Detour(uintptr_t va, const BYTE* head, size_t n, void* stub, BYTE** rest)
{
    BYTE* fn = At(va);
    if (memcmp(fn, head, n) != 0) return false;
    BYTE* tramp = static_cast<BYTE*>(VirtualAlloc(nullptr, 32, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE));
    if (!tramp) return false;
    memcpy(tramp, head, n);
    tramp[n] = 0xE9;
    const int32_t back = static_cast<int32_t>((fn + n) - (tramp + n + 5));
    memcpy(tramp + n + 1, &back, 4);
    FlushInstructionCache(GetCurrentProcess(), tramp, n + 5);
    BYTE patch[8] = { 0xE9, 0, 0, 0, 0, 0x90, 0x90, 0x90 };
    const int32_t fwd = static_cast<int32_t>(static_cast<BYTE*>(stub) - (fn + 5));
    memcpy(patch + 1, &fwd, 4);
    DWORD old;
    if (!VirtualProtect(fn, n, PAGE_EXECUTE_READWRITE, &old)) { VirtualFree(tramp, 0, MEM_RELEASE); return false; }
    *rest = tramp;                      // before the entry is live
    memcpy(fn, patch, n);
    VirtualProtect(fn, n, old, &old);
    FlushInstructionCache(GetCurrentProcess(), fn, n);
    return true;
}

void ExeRange()
{
    const BYTE* b = reinterpret_cast<const BYTE*>(GetModuleHandleW(nullptr));
    const IMAGE_NT_HEADERS32* nt = reinterpret_cast<const IMAGE_NT_HEADERS32*>(
        b + reinterpret_cast<const IMAGE_DOS_HEADER*>(b)->e_lfanew);
    g_exeLo = reinterpret_cast<uintptr_t>(b);
    g_exeHi = g_exeLo + nt->OptionalHeader.SizeOfImage;
}

// "closed (flags 00000005) from X x3, in the editor"
void EventText(const Event& e, char* out, size_t n)
{
    static const char* const kName[] = { "shown", "show ignored", "hidden", "closed" };
    char from[96], fl[24] = "", cnt[40] = "";
    Where(e.ret, from, sizeof from);
    if (e.what == kClose) _snprintf_s(fl, sizeof fl, _TRUNCATE, " (flags %08X)", static_cast<unsigned>(e.flags));
    if (e.count > 1) _snprintf_s(cnt, sizeof cnt, _TRUNCATE, " x%d", e.count);
    else if (e.count == 0) _snprintf_s(cnt, sizeof cnt, _TRUNCATE, " (past the line cap)");
    if (e.via) {
        char by[96], vc[24] = "";
        Where(e.viaRet, by, sizeof by);
        if (e.viaCount > 1) _snprintf_s(vc, sizeof vc, _TRUNCATE, " x%d", e.viaCount);
        _snprintf_s(out, n, _TRUNCATE, "%s%s with its parent %08X (closed from %s%s)%s", kName[e.what], fl,
                    static_cast<unsigned>(reinterpret_cast<uintptr_t>(e.via)), by, vc, e.editor ? ", in the editor" : "");
        return;
    }
    _snprintf_s(out, n, _TRUNCATE, "%s%s from %s%s%s", kName[e.what], fl, from, cnt, e.editor ? ", in the editor" : "");
}

} // namespace

bool MapVisDescribe(char* out, size_t n)
{
    if (!g_exeHi) ExeRange();
    BYTE* chain[kMaxChain];
    const int c = Chain(chain);
    if (c == 0) { _snprintf_s(out, n, _TRUNCATE, "map window unknown"); return false; }
    bool visible = true;
    size_t o = 0;
    for (int i = 0; i < c; ++i) {
        const uint32_t f = Flags(chain[i]);
        if (!(f & kShown)) visible = false;
        const int w = _snprintf_s(out + o, n - o, _TRUNCATE, "%s%08X flags %08X%s%s", i ? " <- " : "",
                                  static_cast<unsigned>(reinterpret_cast<uintptr_t>(chain[i])), static_cast<unsigned>(f),
                                  (f & kShown) ? "" : " HIDDEN", (f & kInited) ? "" : " CLOSED");
        if (w < 0) break;
        o += static_cast<size_t>(w);
        if (g_last[i].win == chain[i] && (g_last[i].change.set || g_last[i].ignored.set)) {
            char a[200] = "", b[160] = "";
            if (g_last[i].change.set) EventText(g_last[i].change, a, sizeof a);
            if (g_last[i].ignored.set) EventText(g_last[i].ignored, b, sizeof b);
            const int x = _snprintf_s(out + o, n - o, _TRUNCATE, " [last: %s%s%s]", a,
                                      a[0] && b[0] ? "; then " : "", b);
            if (x < 0) break;
            o += static_cast<size_t>(x);
        }
    }
    char ed[96];
    EditorState(ed, sizeof ed);
    if (o + 2 < n) _snprintf_s(out + o, n - o, _TRUNCATE, "; %s", ed);
    return visible;
}

void InstallMapVisDiag()
{
    // a development diagnostic ([UIMod] DebugLog=1, uimodlog.h): with it off nothing is hooked and nothing written
    // (MapVisDescribe then has no recorded changes to name; its one reader, comdlg's per-dialog line, is gated too)
    if (!UimodDebugLogOn()) return;
    ExeRange();
    const bool s = Detour(kVA_WinShow, kShowHead, sizeof kShowHead, reinterpret_cast<void*>(&StubWinShow), &g_showRest);
    const bool h = Detour(kVA_WinHide, kHideHead, sizeof kHideHead, reinterpret_cast<void*>(&StubWinHide), &g_hideRest);
    const bool c = Detour(kVA_WinClose, kCloseHead, sizeof kCloseHead, reinterpret_cast<void*>(&StubWinClose), &g_closeRest);
    Log("[uimod] mapvis: diagnostic: the map window's show / hide / close are logged (Win_show %s, Win_hide %s, "
        "Win_close %s)\n", s ? "on" : "NOT hooked", h ? "on" : "NOT hooked", c ? "on" : "NOT hooked");
}
