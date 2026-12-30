// thinkerport.h -- hooks at the entry of Thinker's OWN ports of engine functions, and its slide pointers.
// See thinkerport.cpp.
#pragma once

// The engine functions the pinned Thinker runs its own C++ port of AND calls that port directly from its own code,
// which this DLL hooks at the port's entry.
enum ThinkerPort {
    kPortHumanTurn = 0,   // Console_human_turn 0x514050   thiscall(Console*)
    kPortVehTurn   = 1,   // Console_veh_turn   0x513B90   thiscall(Console*)
    kPortSetCenter = 2,   // MapWin_set_center  0x46B1F0   thiscall(MapWin*, x, y, flag) RET 0xC
    kThinkerPortCount = 3
};

// enter: runs before the port's first instruction, once per call, for EVERY caller -- Thinker's own direct calls and
// the engine's callers, which arrive through the engine entry's jump. self = the port's `this` (ecx); args = its
// stack arguments (args[0] the first), which the hook may rewrite. Every register and EFLAGS reach the port as the
// caller left them. Returns nonzero to have `leave` called once when THIS call of the port has returned.
// The hooks run on ONE thread, the one that added the first hook (the game's main thread: the installs run there);
// a call of the port from any other thread reaches the port with no hook run.
typedef int  (__cdecl *ThinkerPortEnter)(void* self, int* args);
typedef void (__cdecl *ThinkerPortLeave)();

// Adds a hook pair at the port's entry (`leave` may be null), writing the entry detour the first time a port is
// asked for. True: the hook is in force. False: nothing was written and the hook is not kept -- no thinker.dll,
// not the pinned build, the engine's entry does not jump to the pinned port, the port's first bytes are not the
// pinned ones, or a write failed.
bool ThinkerPortHook(ThinkerPort port, ThinkerPortEnter enter, ThinkerPortLeave leave);

// Why the port's last refused ThinkerPortHook was refused: a clause for the caller's log line, the cause actually
// met ("not the supported Thinker Mod build", "... does not open with the measured bytes", ...). "" when none was.
const char* ThinkerPortRefusal(ThinkerPort port);

// thinker.dll -- ANY build -- runs its own function in place of this engine function: the engine's entry was a jump
// into thinker.dll's image when the port was first asked about (before any chain of ours could re-point it). A hook
// of ours inside the ENGINE original is then dead code, whatever bytes its install finds there. On the pinned build
// ThinkerPortHook covers the function; on another build nothing of ours does, and the caller's log must say so.
bool ThinkerOwnsEngineFunction(ThinkerPort port);

// thinker.dll -- ANY build -- has a function of its own in the base screen's status-handler slot (the BaseWin
// interface vtable's on_status): the engine's BaseWin_on_status, and anything baked into it, is then never entered.
bool ThinkerOwnsBaseStatusHandler();

// Thinker's own BaseWin_on_status makes the base screen's one slide_show and one slide_hide call through its own
// pointers to the engine's functions; this re-points both (cdecl(win, 0), what the engine's own call sites pass).
//    1  both pointers re-pointed
//    0  not applicable: no thinker.dll function is in the handler's slot
//   -1  a thinker.dll function is in the slot, but not the pinned build's BaseWin_on_status
//   -2  a pointer does not hold the engine's function
//   -3  a write failed (both pointers are as they were)
// Nothing is written unless the answer is 1.
int ThinkerSlidePointers(void* show, void* hide);
