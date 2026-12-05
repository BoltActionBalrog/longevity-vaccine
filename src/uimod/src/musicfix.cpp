// musicfix.cpp -- the base game leaves the in-game music playing after a game ends.
//
// The in-game music is one object (g_music 0x74DAA0, an .amb player made by load_music 0x4457E0). The
// engine destroys it in two places only: at the top of load_music (the NEXT game's desktop_init) and on
// the Music preference toggle (0x491ACF). The quit-to-menu path -- control_turn returns, control_game
// calls desktop_close 0x58EFF0, then top_menu -- never touches it, and soundx.dll plays on its own
// threads, so the faction's music runs on under the main menu (and under "opening menu.wav", which
// top_menu starts on top of it).
// Fix: the ENTRY of mapwin_system_shutdown 0x4710E0 is detoured to a stub that destroys the music object the
// way load_music and the preference toggle do (vtbl+8 with 1, then g_music = 0) and runs the function on.
// Every reader of g_music null-checks it; the next desktop_init -> load_music makes a new one.
// Why that function and not desktop_close itself: Thinker 5.6 replaces desktop_close with its own (its write_jump
// at 0x58EFF0) and its own control_game calls that replacement DIRECTLY (game.cpp control_game), so nothing at
// 0x58EFF0 runs on the quit-to-menu path. mapwin_system_shutdown is still the engine's and is reached by every
// desktop teardown: the engine's desktop_close (0x58F004), the two inline teardowns before a reload (0x58DF99,
// 0x58F46F; the desktop_init that follows each rebuilds the music in load_music, as it always did), and Thinker's
// desktop_close through its pointer (game.cpp desktop_close). It has no other caller.

#include "musicfix.h"

#include "aivis.h"   // AiVisStatsGameEnd: the teardown closes the cloak filter's turn counts too

#include <windows.h>
#include <cstdint>
#include <cstring>

void UimodLog(const char* msg);

namespace {

constexpr uintptr_t kVA_MapwinShutdown = 0x4710E0;   // mapwin_system_shutdown, cdecl, no args
constexpr uintptr_t kVA_Music          = 0x74DAA0;   // g_music
// push esi ; push edi ; mov edi, 0x7D3C3C -- whole instructions, position-independent (an absolute immediate)
const BYTE kExpectHead[7] = { 0x56, 0x57, 0xBF, 0x3C, 0x3C, 0x7D, 0x00 };

BYTE* g_shutdown_rest = nullptr;   // trampoline: the 7 displaced bytes + jmp 0x4710E7

BYTE* At(uintptr_t va)
{
    return reinterpret_cast<BYTE*>(GetModuleHandleW(nullptr)) + (va - 0x400000);
}

void __cdecl StopGameMusic()
{
    void** slot = reinterpret_cast<void**>(At(kVA_Music));
    void* music = *slot;
    if (!music) return;
    typedef void* (__thiscall* FScalarDtor)(void* self, int flags);
    const FScalarDtor dtor = (*reinterpret_cast<FScalarDtor**>(music))[2];   // vtbl+8
    dtor(music, 1);
    *slot = nullptr;
}

__declspec(naked) void StubMapwinShutdown()
{
    __asm {
        pushad                              // no argument, but keep every register as the caller left it
        call StopGameMusic
        call AiVisStatsGameEnd              // the cloak filter's counts for the turn in progress (aivis.cpp)
        popad
        jmp  dword ptr [g_shutdown_rest]    // the displaced head, then the rest of the function
    }
}

} // namespace

void InstallMusicFix()
{
    BYTE* fn = At(kVA_MapwinShutdown);
    if (memcmp(fn, kExpectHead, sizeof kExpectHead) != 0) {
        UimodLog("[uimod] musicfix: unexpected bytes at mapwin_system_shutdown -> main-menu music fix NOT installed\n");
        return;
    }
    BYTE* tramp = static_cast<BYTE*>(VirtualAlloc(nullptr, 16, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE));
    if (!tramp) {
        UimodLog("[uimod] musicfix: trampoline alloc failed -> main-menu music fix NOT installed\n");
        return;
    }
    memcpy(tramp, kExpectHead, sizeof kExpectHead);
    tramp[7] = 0xE9;
    const int32_t back = static_cast<int32_t>((fn + 7) - (tramp + 12));
    memcpy(tramp + 8, &back, 4);
    FlushInstructionCache(GetCurrentProcess(), tramp, 12);
    g_shutdown_rest = tramp;

    BYTE patch[7] = { 0xE9, 0, 0, 0, 0, 0x90, 0x90 };
    const int32_t fwd = static_cast<int32_t>(reinterpret_cast<BYTE*>(&StubMapwinShutdown) - (fn + 5));
    memcpy(patch + 1, &fwd, 4);
    DWORD old;
    if (!VirtualProtect(fn, sizeof patch, PAGE_EXECUTE_READWRITE, &old)) {
        UimodLog("[uimod] musicfix: VirtualProtect failed -> main-menu music fix NOT installed\n");
        return;
    }
    memcpy(fn, patch, sizeof patch);
    VirtualProtect(fn, sizeof patch, old, &old);
    FlushInstructionCache(GetCurrentProcess(), fn, sizeof patch);
    UimodLog("[uimod] musicfix: the in-game music stops when a game ends\n");
}
