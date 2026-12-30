// thinkerport.cpp -- hooks at the entry of Thinker's OWN ports of engine functions, and its slide pointers.
//
// From 5.6.2 Thinker replaces whole engine functions with its own C++ (patch.cpp: a write_jump at the engine's
// entry, or the engine's vtable slot rewritten) and CALLS ITS OWN COPIES DIRECTLY from its own code. A hook of ours
// at the engine's entry then runs for the engine's callers only, and one inside the engine's body never runs -- while
// its install still finds the bytes it expects and logs "on" (the update prompt at the start of a turn, three HUD
// fixes, the Modern Control Set's camera options and hover line, the base screen's slide rails: all lost that way
// under 5.6.2 until this file).
//
// So the hook goes on the ENTRY OF THINKER'S PORT. Every caller passes it exactly once: Thinker's direct E8 calls,
// and the engine's callers, which arrive through the engine entry's jump (never chained at the engine's entry as
// well, which would run a hook twice for those). Per port:
//   * the pinned build only (ThinkerOnPin, and the PE identity checked again here);
//   * the engine's entry must jump to exactly the pinned port, and the port must open with the pinned bytes;
//   * those bytes (whole instructions, nothing relocated, nothing branching into them: the resolver's recipe) move
//     to a trampoline followed by a jump back, and the entry becomes a jump to a stub that keeps every register and
//     EFLAGS, runs the hooks, and continues in the trampoline with the stack exactly as the caller left it.
// A hook may ask to be told when its call of the port has returned (`leave`): the stub then swaps the call's return
// address for StubPortLeave, which runs the leave hooks and returns to the real caller with the port's result
// untouched. The pending calls are kept by the address of their return slot, so a call that never returned (an
// unwound stack) is recognised and its leave hooks still run, at the next entry or at the next return above it.
//
// The hooks act on ONE thread: the one that armed the ports, which is the game's main thread (this DLL's installs
// run there). A call of a port from any other thread goes on to the port with no enter hook, no swapped return
// address and no pending call on record, as if the port were not hooked (PortEnter).
//
// Every offset into thinker.dll comes from the generated thinker_pin.h (the re-pin resolver's table, group "ports":
// work\scripts\thinker_resolve.py states what each hook assumes about its port and checks it on the official DLL).
// Off the pin, or without Thinker, nothing here writes anything.
#include "thinkerport.h"

#include <windows.h>
#include <cstdint>
#include <cstring>

#include "thinker_pin.h"
#include "thinkerversion.h"

void UimodLog(const char* msg);   // init.cpp

using namespace thinker_pin::ports;

namespace {

constexpr uint32_t kStamp = UIMOD_THINKER_SUPPORTED_STAMP;
constexpr uint32_t kSizeOfImage = UIMOD_THINKER_SUPPORTED_IMAGE_SIZE;

constexpr uintptr_t kVA_ConsoleHumanTurn = 0x00514050;
constexpr uintptr_t kVA_ConsoleVehTurn   = 0x00513B90;
constexpr uintptr_t kVA_MapWinSetCenter  = 0x0046B1F0;
constexpr uintptr_t kVA_BaseIfaceOnStatusSlot = 0x0066A3B8;   // BaseWin iface vtbl +0: on_status(enter)
constexpr uintptr_t kVA_SlideShow        = 0x0045D440;        // cdecl(win, a2)
constexpr uintptr_t kVA_SlideHide        = 0x0045D970;        // cdecl(win, a2)

constexpr int kMaxHooks = 4;      // hook pairs per port
constexpr int kMaxFrames = 16;    // calls of a port whose return is awaited at one time (nested)

struct Port {
    uintptr_t engine;        // the engine function Thinker replaces
    uint32_t off;            // Thinker's port of it, in thinker.dll
    const uint8_t* head;     // the port's first instructions: what the entry jump displaces
    size_t n;
    int stackArgs;           // the port's stack arguments, which it pops itself (thiscall)
    void* stub;
};

struct Hook { ThinkerPortEnter enter; ThinkerPortLeave leave; };
struct Frame { void** slot; void* ret; int port; unsigned leave; };   // slot: where the caller's return address sits

BYTE*  g_base = nullptr;
void*  g_tramp[kThinkerPortCount] = {};    // the displaced bytes + a jump back: where each stub continues
int    g_state[kThinkerPortCount] = {};    // 0 not asked, 1 the entry detour is in, -1 refused
int    g_owned[kThinkerPortCount] = {};    // 0 not asked; 1 none of Thinker's; 2 a thinker.dll function; 3 the pinned port
Hook   g_hooks[kThinkerPortCount][kMaxHooks] = {};
Frame  g_frames[kMaxFrames] = {};        // the arming thread's pending calls, innermost last
int    g_depth = 0;
DWORD  g_thread = 0;                      // the thread that armed the first port: the only one the hooks act on
int    g_ran[kThinkerPortCount] = {};     // the port's enter hooks have run on that thread (its one log line is out)
const char* g_why[kThinkerPortCount] = { "", "", "" };   // why the port's last refused hook was refused

void StubHumanTurnPort();
void StubVehTurnPort();
void StubSetCenterPort();
void StubPortLeave();

const Port kPorts[kThinkerPortCount] = {
    { kVA_ConsoleHumanTurn, kHumanTurn, kHumanTurnHead, sizeof kHumanTurnHead, 0, &StubHumanTurnPort },
    { kVA_ConsoleVehTurn,   kVehTurn,   kVehTurnHead,   sizeof kVehTurnHead,   0, &StubVehTurnPort },
    { kVA_MapWinSetCenter,  kSetCenter, kSetCenterHead, sizeof kSetCenterHead, 3, &StubSetCenterPort },
};

BYTE* At(uintptr_t va) { return reinterpret_cast<BYTE*>(GetModuleHandleW(nullptr)) + (va - 0x400000); }

void RunLeaves(int port, unsigned leave)
{
    for (int i = 0; i < kMaxHooks; ++i)
        if ((leave & (1u << i)) && g_hooks[port][i].leave) g_hooks[port][i].leave();
}

// One line per port per launch, the first time its enter hooks run: the only thing in a player's log that shows a
// hook on Thinker's OWN function ever ran (the install lines say what was written; if the arming thread were not
// the thread the game calls the port on, every hook would stop without a word). Called from PortEnter, i.e. inside
// the port's prologue, on the arming thread only. What makes a log call safe there:
//   * the stub saved every general register and EFLAGS and cleared DF, and restores them after PortEnter returns;
//   * the float state (x87 / SSE) is NOT saved and need not be: UimodLog is an ordinary cdecl function, which keeps
//     what the ABI says a callee keeps and assumes nothing about the registers it may clobber; the port's callers
//     treat every call-clobbered register as lost across the port (the resolver's recipe checks, per port, that it
//     calls engine functions through pointers, so GCC's -fipa-ra cannot have narrowed that) -- the same ground the
//     consumers' hooks stand on, which run from this same point;
//   * UimodLog calls nothing of the game's or Thinker's, so it cannot re-enter a port, and its lock is taken and
//     released inside it (no code that holds it can reach a port); the flag is set before the call in any case;
//   * the thread's last-error value, which UimodLog's file calls overwrite, is put back.
void FirstRunLine(int port)
{
    static const char* const kLine[kThinkerPortCount] = {
        "[uimod] thinkerport: the entry hook of Thinker's own Console_human_turn has run for the first time (Thinker's "
        "function, not the engine's 0x514050; on the thread the hooks act on)\n",
        "[uimod] thinkerport: the entry hook of Thinker's own Console_veh_turn has run for the first time (Thinker's "
        "function, not the engine's 0x513B90; on the thread the hooks act on)\n",
        "[uimod] thinkerport: the entry hook of Thinker's own MapWin_set_center has run for the first time (Thinker's "
        "function, not the engine's 0x46B1F0; on the thread the hooks act on)\n",
    };
    const DWORD err = GetLastError();
    UimodLog(kLine[port]);
    SetLastError(err);
}

// At a port's entry. slot = where the caller's return address sits; the stack arguments follow it.
void __cdecl PortEnter(int port, void* self, void** slot)
{
    // Only the thread that armed the ports is hooked. Every consumer reads and writes main-thread UI state (the
    // turn-start flag, the HUD's unit panel, the map window and its route overlay), and the pending calls are one
    // list ordered by the addresses of ONE stack: another thread's call compared against it would finish calls
    // that are still running, and its own return would find no call on record. So such a call gets no enter hook,
    // no swapped return address and no frame -- the stub restores every register and EFLAGS and continues in the
    // trampoline, as it does after the hooks.
    if (GetCurrentThreadId() != g_thread) return;
    if (!g_ran[port]) {                   // (this thread only reads and writes it)
        g_ran[port] = 1;
        FirstRunLine(port);
    }
    // a pending call at or below this stack address never returned (its stack was unwound): finish it now
    while (g_depth > 0 && g_frames[g_depth - 1].slot <= slot) {
        --g_depth;
        RunLeaves(g_frames[g_depth].port, g_frames[g_depth].leave);
    }
    unsigned leave = 0;
    for (int i = 0; i < kMaxHooks; ++i) {
        const Hook h = g_hooks[port][i];
        if (h.enter && h.enter(self, reinterpret_cast<int*>(slot + 1)) && h.leave) leave |= 1u << i;
    }
    if (!leave) return;
    if (g_depth == kMaxFrames) {          // no room to await this call's return: its leave hooks run now
        RunLeaves(port, leave);
        return;
    }
    g_frames[g_depth].slot = slot;
    g_frames[g_depth].ret = *slot;
    g_frames[g_depth].port = port;
    g_frames[g_depth].leave = leave;
    ++g_depth;
    *slot = reinterpret_cast<void*>(&StubPortLeave);
}

// A port has returned to StubPortLeave. sp = the stack pointer at that moment (the port popped its return slot
// and its own stack arguments). Runs the call's leave hooks and answers the caller's real return address.
void* __cdecl PortLeave(void** sp)
{
    for (int i = g_depth - 1; i >= 0; --i) {
        if (g_frames[i].slot + 1 + kPorts[g_frames[i].port].stackArgs != sp) continue;
        void* const ret = g_frames[i].ret;
        while (g_depth > i) {             // the calls above it never returned
            --g_depth;
            RunLeaves(g_frames[g_depth].port, g_frames[g_depth].leave);
        }
        return ret;
    }
    // Not reachable: a return address is swapped only on the arming thread and only together with its frame, and
    // a frame leaves the list only here or once that thread's stack is above it. (It would take a port that leaves
    // other than by its own `ret` -- the resolver's recipe refuses a build whose port has any other exit -- or a
    // stack switched under a running port.) There is no address to return to.
    UimodLog("[uimod] thinkerport: a Thinker function returned through a hook whose call is not on record -> the game "
             "cannot continue\n");
    TerminateProcess(GetCurrentProcess(), 3);
    return nullptr;
}

// The port's entry jumps here. ecx = this, [esp] = the caller's return address, [esp+4..] = the stack arguments.
#define THINKER_PORT_STUB(Name, Index)                                                                   \
    __declspec(naked) void Name()                                                                        \
    {                                                                                                    \
        __asm { pushfd }                                                                                 \
        __asm { pushad }                                                                                 \
        __asm { cld }                                                                                    \
        __asm { lea  eax, [esp + 0x24] }         /* the return slot: past pushad (0x20) and pushfd (4) */ \
        __asm { push eax }                                                                               \
        __asm { push ecx }                                                                               \
        __asm { push Index }                                                                             \
        __asm { call PortEnter }                                                                         \
        __asm { add  esp, 12 }                                                                           \
        __asm { popad }                                                                                  \
        __asm { popfd }                                                                                  \
        __asm { jmp  dword ptr [g_tramp + 4 * Index] }                                                   \
    }

THINKER_PORT_STUB(StubHumanTurnPort, 0)
THINKER_PORT_STUB(StubVehTurnPort, 1)
THINKER_PORT_STUB(StubSetCenterPort, 2)

// A port whose call awaits a leave hook returns here instead of to its caller. Every register (the port's result
// in eax) and EFLAGS reach the caller as the port left them.
__declspec(naked) void StubPortLeave()
{
    __asm {
        push eax                         // the slot the real return address goes into
        pushfd
        pushad
        cld
        lea  eax, [esp + 0x28]           // the stack pointer as the port returned: past the three pushes above
        push eax
        call PortLeave
        add  esp, 4
        mov  dword ptr [esp + 0x24], eax
        popad
        popfd
        ret
    }
}

bool WriteCode(BYTE* p, const void* bytes, size_t n)
{
    DWORD old;
    if (!VirtualProtect(p, n, PAGE_EXECUTE_READWRITE, &old)) return false;
    memcpy(p, bytes, n);
    VirtualProtect(p, n, old, &old);
    FlushInstructionCache(GetCurrentProcess(), p, n);
    return memcmp(p, bytes, n) == 0;
}

bool WriteData(void* p, const void* bytes, size_t n)
{
    DWORD old;
    if (!VirtualProtect(p, n, PAGE_READWRITE, &old)) return false;
    memcpy(p, bytes, n);
    VirtualProtect(p, n, old, &old);
    return memcmp(p, bytes, n) == 0;
}

// thinker.dll's base when it is the pinned build; false (and nothing known) otherwise.
bool Locate()
{
    if (g_base) return true;
    uintptr_t lo, hi;
    if (!ThinkerOnPin() || !ThinkerImageRange(&lo, &hi)) return false;
    BYTE* b = reinterpret_cast<BYTE*>(lo);
    const IMAGE_DOS_HEADER* dos = reinterpret_cast<const IMAGE_DOS_HEADER*>(b);
    const IMAGE_NT_HEADERS32* nt = reinterpret_cast<const IMAGE_NT_HEADERS32*>(b + dos->e_lfanew);
    if (nt->FileHeader.TimeDateStamp != kStamp || nt->OptionalHeader.SizeOfImage != kSizeOfImage) return false;
    g_base = b;
    return true;
}

// What the engine's entry led to when first asked (remembered: update.cpp's fallback chain re-points an entry
// that jumps into an unpinned thinker.dll at its own stub afterwards).
int Owner(int i)
{
    if (g_owned[i]) return g_owned[i];
    const Port& p = kPorts[i];
    const BYTE* entry = At(p.engine);
    g_owned[i] = 1;
    uintptr_t lo, hi;
    if (entry[0] != 0xE9 || !ThinkerImageRange(&lo, &hi)) return 1;
    int32_t rel; memcpy(&rel, entry + 1, 4);
    const uintptr_t target = reinterpret_cast<uintptr_t>(entry + 5 + rel);
    if (target < lo || target >= hi) return 1;
    g_owned[i] = Locate() && target == reinterpret_cast<uintptr_t>(g_base + p.off) ? 3 : 2;
    return g_owned[i];
}

// The entry detour of one port, once. The trampoline and its slot are complete before the entry changes.
bool Arm(int i)
{
    if (g_state[i]) return g_state[i] > 0;
    g_state[i] = -1;
    const Port& p = kPorts[i];
    const int owner = Owner(i);
    if (owner != 3) {                     // not the pinned build's port behind the engine's entry
        g_why[i] = owner == 1 ? "the engine's entry does not jump into thinker.dll"
                 : !ThinkerOnPin() ? "not the supported Thinker Mod build"
                 : !g_base ? "thinker.dll's header is not the supported build's"
                 : "the supported build, but the engine's entry jumps to another of its functions";
        return false;
    }
    const DWORD thread = GetCurrentThreadId();
    if (g_thread && g_thread != thread) {
        g_why[i] = "asked for on another thread than the one the hooks act on";
        return false;
    }
    BYTE* fn = g_base + p.off;
    BYTE patch[16];
    if (p.n < 5 || p.n > sizeof patch || memcmp(fn, p.head, p.n) != 0) {
        g_why[i] = "the supported build, but its function does not open with the measured bytes";
        return false;
    }
    BYTE* tramp = static_cast<BYTE*>(VirtualAlloc(nullptr, 32, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE));
    if (!tramp) {
        g_why[i] = "no memory for the hook's trampoline";
        return false;
    }
    memcpy(tramp, fn, p.n);
    tramp[p.n] = 0xE9;
    const int32_t back = static_cast<int32_t>((fn + p.n) - (tramp + p.n + 5));
    memcpy(tramp + p.n + 1, &back, 4);
    DWORD was;
    VirtualProtect(tramp, 32, PAGE_EXECUTE_READ, &was);       // complete (a failed protect leaves it writable, still correct)
    FlushInstructionCache(GetCurrentProcess(), tramp, 32);
    g_tramp[i] = tramp;
    g_thread = thread;                    // in place before the entry changes: the stub may run at once
    memset(patch, 0x90, sizeof patch);
    patch[0] = 0xE9;
    const int32_t fwd = static_cast<int32_t>(static_cast<BYTE*>(p.stub) - (fn + 5));
    memcpy(patch + 1, &fwd, 4);
    // A write Windows refuses leaves the port as it was. The trampoline and its slot stay in either case (one page,
    // never freed): nothing that could have landed at the entry then leads anywhere but through them.
    if (!WriteCode(fn, patch, p.n)) {
        g_why[i] = "Windows refused the write to the function's entry";
        return false;
    }
    g_state[i] = 1;
    return true;
}

} // namespace

bool ThinkerPortHook(ThinkerPort port, ThinkerPortEnter enter, ThinkerPortLeave leave)
{
    if (port < 0 || port >= kThinkerPortCount || !enter) return false;
    int free = -1;
    for (int i = kMaxHooks - 1; i >= 0; --i)
        if (!g_hooks[port][i].enter) free = i;
    if (free < 0) {
        g_why[port] = "every hook slot of the function is taken";
        return false;
    }
    g_hooks[port][free].leave = leave;
    g_hooks[port][free].enter = enter;      // in place before the entry changes: the stub may run at once
    if (Arm(port)) return true;
    g_hooks[port][free].enter = nullptr;
    g_hooks[port][free].leave = nullptr;
    return false;
}

const char* ThinkerPortRefusal(ThinkerPort port)
{
    return port >= 0 && port < kThinkerPortCount ? g_why[port] : "";
}

bool ThinkerOwnsEngineFunction(ThinkerPort port)
{
    return port >= 0 && port < kThinkerPortCount && Owner(port) >= 2;
}

bool ThinkerOwnsBaseStatusHandler()
{
    uintptr_t lo, hi;
    if (!ThinkerImageRange(&lo, &hi)) return false;
    const uintptr_t handler = *reinterpret_cast<const uintptr_t*>(At(kVA_BaseIfaceOnStatusSlot));
    return handler >= lo && handler < hi;
}

int ThinkerSlidePointers(void* show, void* hide)
{
    if (!show || !hide || !ThinkerOwnsBaseStatusHandler()) return 0;   // the engine's own handler runs (or another's)
    const uintptr_t handler = *reinterpret_cast<const uintptr_t*>(At(kVA_BaseIfaceOnStatusSlot));
    if (!Locate() || handler != reinterpret_cast<uintptr_t>(g_base + kBaseWinOnStatus)) return -1;
    uintptr_t* ps = reinterpret_cast<uintptr_t*>(g_base + kSlideShowPtr);
    uintptr_t* ph = reinterpret_cast<uintptr_t*>(g_base + kSlideHidePtr);
    const uintptr_t engShow = reinterpret_cast<uintptr_t>(At(kVA_SlideShow));
    const uintptr_t engHide = reinterpret_cast<uintptr_t>(At(kVA_SlideHide));
    const uintptr_t newShow = reinterpret_cast<uintptr_t>(show), newHide = reinterpret_cast<uintptr_t>(hide);
    if (*ps == newShow && *ph == newHide) return 1;                     // asked again: already re-pointed
    if (*ps != engShow || *ph != engHide) return -2;
    if (!WriteData(ps, &newShow, sizeof newShow)) {
        if (*ps != engShow) WriteData(ps, &engShow, sizeof engShow);
        return -3;
    }
    if (!WriteData(ph, &newHide, sizeof newHide)) {
        if (*ph != engHide) WriteData(ph, &engHide, sizeof engHide);
        WriteData(ps, &engShow, sizeof engShow);
        return -3;
    }
    return 1;
}
