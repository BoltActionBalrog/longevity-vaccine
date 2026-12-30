// Executed check of src\uimod\src\thinkerport.cpp's INSTALL and of thinkercompat.cpp's slide-rail glue
// (tests\test_thinker_port_exec.py builds and runs it).
//
// thinkerport.cpp and thinkercompat.cpp are compiled INTO this file (one translation unit: their anonymous-namespace
// state, stubs and InstallSlideRails are visible here); what they link against is stubbed below. The official
// thinker.dll is mapped with DONT_RESOLVE_DLL_REFERENCES (no imports, no DllMain) at a base other than its preferred
// one, and the stubbed ThinkerImageRange hands that mapping out. This exe loads at 0x400000 (the test clears its
// DYNAMIC_BASE bit) and the FIRST thing in its code section is g_engine, 7 MB from 0x401000: the engine's whole
// address range is this exe's own memory, so At(va) == va, as in the game. A rails mode fills it with an exe image
// (the baked exe, or the clean one), section by section. What Thinker's patch_setup does in game is written here
// first, by mode: the engine entries' jumps to its ports and the base screen's handler slot. The ports' places come
// from the command line (the re-pin table), not from the header the code under test reads.
//
//   thinkerport_selftest <thinker.dll> <mode> <humanTurn> <vehTurn> <setCenter> <onStatus> <showPtr> <hidePtr> [<exe>]
//     onpin      Thinker's writes, the pinned build
//     offpin     Thinker's writes, ThinkerOnPin() false
//     badhead    the pinned build, one byte of each port's opening changed
//     engine     no Thinker writes: the engine's own bytes at the entries and in the slot
//     otherfn    the entries jump into thinker.dll, but not to the pinned ports; the slot holds another function of it
//     badcells   the pinned build, the slide pointers hold something else
//     thread     the pinned build; the first port is hooked on this thread, the second is asked for on another one
//   and with <exe> (an exe image to lay at 0x400000) the REAL InstallSlideRails runs after Thinker's writes:
//     rails / rails_offpin / rails_engine / rails_otherfn / rails_badcells     as the modes above
//     rails_showsite / rails_hidesite     one baked call site holds foreign bytes
//     rails_showthunk / rails_hidethunk   one rail thunk's first bytes are not the baked ones
//
// It prints facts, one `key=value` per line; the pytest module makes the assertions. Exit 0 unless the setup failed.
#include "../../src/uimod/src/thinkerport.cpp"

// thinkercompat.cpp's own helpers that carry a name thinkerport.cpp's also carry (two files, one translation unit here)
#define At CompatAt
#define WriteCode CompatWriteCode
#include "../../src/uimod/src/thinkercompat.cpp"
#undef At
#undef WriteCode

#include <cstdio>
#include <cstdlib>
#include <string>
#include <vector>

// The engine's address range 0x401000..0xB01000. In `.text` and first in this file, so the linker lays it at the
// start of the code section, before every function (checked in main: engine_covered); made writable there.
#pragma warning(disable : 4325)             // "attributes for standard section '.text' ignored": the array is data
#pragma section(".text", read, execute)
__declspec(allocate(".text")) extern const unsigned char g_engine[0x700000] = { 0 };

namespace stub {
uintptr_t lo = 0, hi = 0;
bool onPin = true;
bool dbgNext = false;                       // the line being written passed a DebugLog gate first
}

bool ThinkerPresent() { return stub::lo != 0; }
bool ThinkerOnPin() { return stub::lo != 0 && stub::onPin; }
bool ThinkerImageRange(uintptr_t* lo, uintptr_t* hi)
{
    if (!stub::lo) return false;
    *lo = stub::lo;
    *hi = stub::hi;
    return true;
}
bool ThinkerTextWillPlace() { return false; }
bool UpdateIniPathW(wchar_t*, size_t) { return false; }
[[noreturn]] void ThinkerCannotStart() { std::printf("cannot_start=1\n"); exit(10); }
// A line behind a DebugLog gate is printed as DBG, any other as LOG (what every player's log holds).
bool UimodDebugLogOn() { stub::dbgNext = true; return true; }
void UimodLog(const char* msg)
{
    std::string s(msg);
    while (!s.empty() && (s.back() == '\n' || s.back() == '\r')) s.pop_back();
    std::printf("%s %s\n", stub::dbgNext ? "DBG" : "LOG", s.c_str());
    stub::dbgNext = false;
}

static volatile int g_seen = 0;             // distinct bodies: identical functions would be folded into one address
static volatile int g_enterA = 0, g_leaveA = 0;
static int __cdecl EnterA(void*, int*) { g_enterA += 1; return 1; }
static int __cdecl EnterB(void*, int*) { g_seen += 2; return 0; }
static int __cdecl EnterC(void*, int*) { g_seen += 3; return 0; }
static void __cdecl LeaveA() { g_leaveA += 1; }

// ---- another thread ----
struct OtherThread { int port; void** slot; int hooked; const char* why; };
static DWORD WINAPI OtherEnter(void* p)
{
    OtherThread* o = static_cast<OtherThread*>(p);
    PortEnter(o->port, nullptr, o->slot);
    return 0;
}
static DWORD WINAPI OtherHook(void* p)
{
    OtherThread* o = static_cast<OtherThread*>(p);
    o->hooked = ThinkerPortHook(static_cast<ThinkerPort>(o->port), &EnterB, nullptr) ? 1 : 0;
    o->why = ThinkerPortRefusal(static_cast<ThinkerPort>(o->port));
    return 0;
}
static bool OnOtherThread(LPTHREAD_START_ROUTINE f, OtherThread* o)
{
    const HANDLE h = CreateThread(nullptr, 0, f, o, 0, nullptr);
    if (!h) return false;
    const bool ok = WaitForSingleObject(h, 30000) == WAIT_OBJECT_0;
    CloseHandle(h);
    return ok;
}

// ---- an exe image laid over the engine's range ----
static bool LoadExeImage(const wchar_t* path)
{
    HANDLE f = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, 0, nullptr);
    if (f == INVALID_HANDLE_VALUE) return false;
    const DWORD size = GetFileSize(f, nullptr);
    std::vector<BYTE> raw(size);
    DWORD got = 0;
    const BOOL rd = ReadFile(f, raw.data(), size, &got, nullptr);
    CloseHandle(f);
    if (!rd || got != size || size < 0x400) return false;
    const IMAGE_NT_HEADERS32* nt = reinterpret_cast<const IMAGE_NT_HEADERS32*>(
        raw.data() + reinterpret_cast<const IMAGE_DOS_HEADER*>(raw.data())->e_lfanew);
    if (nt->OptionalHeader.ImageBase != 0x400000) return false;
    const uintptr_t lo = reinterpret_cast<uintptr_t>(g_engine), hi = lo + sizeof g_engine;
    const IMAGE_SECTION_HEADER* s = IMAGE_FIRST_SECTION(nt);
    for (int i = 0; i < nt->FileHeader.NumberOfSections; ++i, ++s) {
        const uintptr_t va = 0x400000 + s->VirtualAddress;
        const DWORD n = s->SizeOfRawData < s->Misc.VirtualSize ? s->SizeOfRawData : s->Misc.VirtualSize;
        if (va < lo || va + s->Misc.VirtualSize > hi || s->PointerToRawData + n > size) return false;
        memcpy(reinterpret_cast<void*>(va), raw.data() + s->PointerToRawData, n);
    }
    std::printf("exe_image_size=0x%08lX\n", nt->OptionalHeader.SizeOfImage);
    return true;
}

// thinker.dll's committed, readable bytes (a page that is neither reads as zeros in both snapshots).
static std::vector<BYTE> SnapshotThinker()
{
    std::vector<BYTE> out(stub::hi - stub::lo, 0);
    for (uintptr_t a = stub::lo; a < stub::hi;) {
        MEMORY_BASIC_INFORMATION mbi{};
        if (!VirtualQuery(reinterpret_cast<void*>(a), &mbi, sizeof mbi)) break;
        uintptr_t end = reinterpret_cast<uintptr_t>(mbi.BaseAddress) + mbi.RegionSize;
        if (end > stub::hi) end = stub::hi;
        if (mbi.State == MEM_COMMIT && !(mbi.Protect & (PAGE_NOACCESS | PAGE_GUARD)) && mbi.Protect != 0)
            memcpy(out.data() + (a - stub::lo), reinterpret_cast<const void*>(a), end - a);
        a = end;
    }
    return out;
}

static void Diff(const char* key, const std::vector<BYTE>& was, const BYTE* now, uintptr_t base)
{
    unsigned n = 0;
    std::string at;
    for (size_t i = 0; i < was.size(); ++i) {
        if (was[i] == now[i]) continue;
        if (++n <= 16) { char b[16]; _snprintf_s(b, sizeof b, _TRUNCATE, "%s%X", at.empty() ? "" : ",", static_cast<unsigned>(i + base)); at += b; }
    }
    std::printf("%s=%u\n%s_at=%s\n", key, n, key, at.c_str());
}

static void Hex(const char* key, int i, const BYTE* p, size_t n)
{
    std::printf("%s_%d=", key, i);
    for (size_t k = 0; k < n; ++k) std::printf("%02X", p[k]);
    std::printf("\n");
}

static void Jump(uintptr_t at, uintptr_t to)
{
    BYTE* p = reinterpret_cast<BYTE*>(at);
    p[0] = 0xE9;
    const int32_t rel = static_cast<int32_t>(to - (at + 5));
    memcpy(p + 1, &rel, 4);
}

static const char* HookName(const Hook& h)
{
    return h.enter == &EnterA ? "A" : h.enter == &EnterB ? "B" : h.enter == &EnterC ? "C" : h.enter ? "?" : "-";
}

int main(int argc, char** argv)
{
    setvbuf(stdout, nullptr, _IONBF, 0);
    if (argc != 9 && argc != 10) return 2;
    std::string mode = argv[2];
    const bool rails = mode.rfind("rails", 0) == 0;
    if (rails != (argc == 10)) return 2;
    const std::string railsMode = mode;
    if (rails) {                          // Thinker's writes are those of the mode named after "rails_"
        mode = mode.size() > 6 ? mode.substr(6) : "onpin";
        if (mode != "offpin" && mode != "engine" && mode != "otherfn" && mode != "badcells") mode = "onpin";
    }
    uint32_t rva[6];
    for (int i = 0; i < 6; ++i) rva[i] = static_cast<uint32_t>(strtoul(argv[3 + i], nullptr, 16));
    stub::onPin = mode != "offpin";
    wchar_t path[MAX_PATH];
    if (!MultiByteToWideChar(CP_UTF8, 0, argv[1], -1, path, MAX_PATH)) return 3;

    const uintptr_t exe = reinterpret_cast<uintptr_t>(GetModuleHandleW(nullptr));
    std::printf("exe_base=0x%08X\n", static_cast<unsigned>(exe));
    // the addresses thinkerport.cpp READS or this file writes; the engine's handler and slide functions are only
    // compared as values
    const uintptr_t padLo = reinterpret_cast<uintptr_t>(g_engine), padHi = padLo + sizeof g_engine;
    const int covered = padLo == 0x401000 ? 1 : 0;      // the whole range the engine's code, data and caves lie in
    std::printf("engine_covered=%d\n", covered);
    if (!covered) { std::printf("pad=0x%08X..0x%08X\n", static_cast<unsigned>(padLo), static_cast<unsigned>(padHi)); return 7; }
    DWORD padOld;
    if (!VirtualProtect(reinterpret_cast<void*>(padLo), sizeof g_engine, PAGE_READWRITE, &padOld)) return 7;
    if (rails) {
        wchar_t exePath[MAX_PATH];
        if (!MultiByteToWideChar(CP_UTF8, 0, argv[9], -1, exePath, MAX_PATH) || !LoadExeImage(exePath)) return 11;
    }

    HANDLE f = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, 0, nullptr);
    if (f == INVALID_HANDLE_VALUE) return 4;
    BYTE hdr[0x400];
    DWORD got = 0;
    const BOOL rd = ReadFile(f, hdr, sizeof hdr, &got, nullptr);
    CloseHandle(f);
    if (!rd || got != sizeof hdr) return 5;
    const IMAGE_NT_HEADERS32* fileNt = reinterpret_cast<const IMAGE_NT_HEADERS32*>(
        hdr + reinterpret_cast<const IMAGE_DOS_HEADER*>(hdr)->e_lfanew);
    const uintptr_t preferred = fileNt->OptionalHeader.ImageBase;
    VirtualAlloc(reinterpret_cast<void*>(preferred), fileNt->OptionalHeader.SizeOfImage, MEM_RESERVE, PAGE_NOACCESS);
    HMODULE dll = LoadLibraryExW(path, nullptr, DONT_RESOLVE_DLL_REFERENCES);
    if (!dll) return 6;
    BYTE* b = reinterpret_cast<BYTE*>(dll);
    const IMAGE_NT_HEADERS32* nt = reinterpret_cast<const IMAGE_NT_HEADERS32*>(
        b + reinterpret_cast<const IMAGE_DOS_HEADER*>(b)->e_lfanew);
    stub::lo = reinterpret_cast<uintptr_t>(b);
    stub::hi = stub::lo + nt->OptionalHeader.SizeOfImage;
    std::printf("preferred_base=0x%08X\n", static_cast<unsigned>(preferred));
    std::printf("dll_base=0x%08X\n", static_cast<unsigned>(stub::lo));
    std::printf("on_pin=%d\n", ThinkerOnPin() ? 1 : 0);

    const uintptr_t engine[3] = { kVA_ConsoleHumanTurn, kVA_ConsoleVehTurn, kVA_MapWinSetCenter };
    const uintptr_t port[3] = { stub::lo + rva[0], stub::lo + rva[1], stub::lo + rva[2] };
    BYTE before[3][16];
    for (int i = 0; i < 3; ++i) memcpy(before[i], reinterpret_cast<const BYTE*>(port[i]), 16);

    // ---- what Thinker's patch_setup wrote before this DLL runs ----
    uintptr_t* slot = reinterpret_cast<uintptr_t*>(kVA_BaseIfaceOnStatusSlot);
    uint32_t* showCell = reinterpret_cast<uint32_t*>(stub::lo + rva[4]);
    uint32_t* hideCell = reinterpret_cast<uint32_t*>(stub::lo + rva[5]);
    std::printf("show_cell_file=0x%08X\n", *showCell);
    std::printf("hide_cell_file=0x%08X\n", *hideCell);
    if (mode == "engine") {
        for (int i = 0; i < 3; ++i) *reinterpret_cast<BYTE*>(engine[i]) = 0x55;
        *slot = 0x0041DAD0;                  // the engine's own BaseWin_on_status
    } else if (mode == "otherfn") {
        for (int i = 0; i < 3; ++i) Jump(engine[i], port[i] + 0x10);
        *slot = stub::lo + rva[3] + 0x10;
    } else {
        for (int i = 0; i < 3; ++i) Jump(engine[i], port[i]);
        *slot = stub::lo + rva[3];
    }
    std::printf("slot=0x%08X\n", static_cast<unsigned>(*slot));
    DWORD old;
    if (mode == "badhead") {
        for (int i = 0; i < 3; ++i) {
            BYTE* p = reinterpret_cast<BYTE*>(port[i]) + kPorts[i].n - 1;
            if (!VirtualProtect(p, 1, PAGE_EXECUTE_READWRITE, &old)) return 8;
            *p ^= 0x01;
            memcpy(before[i], reinterpret_cast<const BYTE*>(port[i]), 16);
        }
    }
    if (mode == "badcells") {
        if (!VirtualProtect(showCell, 4, PAGE_READWRITE, &old)) return 9;
        *showCell = 0x12345678;
    }
    const uint32_t show0 = *showCell, hide0 = *hideCell;

    // ---- the REAL slide-rail glue (thinkercompat.cpp), on an exe image ----
    if (rails) {
        // the rails table's own places, as the code under test reads them (thinker_sites.h)
        const Rail& rs = kSlideRails[kRailShow];
        const Rail& rh = kSlideRails[kRailHide];
        BYTE* poke = railsMode == "rails_showsite" ? reinterpret_cast<BYTE*>(static_cast<uintptr_t>(rs.site_va)) + 1
                   : railsMode == "rails_hidesite" ? reinterpret_cast<BYTE*>(static_cast<uintptr_t>(rh.site_va)) + 1
                   : railsMode == "rails_showthunk" ? reinterpret_cast<BYTE*>(static_cast<uintptr_t>(rs.thunk.va)) + 7
                   : railsMode == "rails_hidethunk" ? reinterpret_cast<BYTE*>(static_cast<uintptr_t>(rh.thunk.va)) + 7
                   : nullptr;
        if (poke) *poke ^= 0x01;
        Hex("show_site", 0, reinterpret_cast<const BYTE*>(static_cast<uintptr_t>(rs.site_va)), 5);
        Hex("hide_site", 0, reinterpret_cast<const BYTE*>(static_cast<uintptr_t>(rh.site_va)), 5);
        Hex("show_thunk", 0, reinterpret_cast<const BYTE*>(static_cast<uintptr_t>(rs.thunk.va)), 8);
        Hex("hide_thunk", 0, reinterpret_cast<const BYTE*>(static_cast<uintptr_t>(rh.thunk.va)), 8);
        std::printf("show_thunk_va=0x%08X\n", rs.thunk.va);
        std::printf("hide_thunk_va=0x%08X\n", rh.thunk.va);
        const std::vector<BYTE> thinkerWas = SnapshotThinker();
        const std::vector<BYTE> engineWas(g_engine, g_engine + sizeof g_engine);
        std::printf("owns_handler=%d\n", ThinkerOwnsBaseStatusHandler() ? 1 : 0);
        const int r = InstallSlideRails();
        std::printf("rails=%d\n", r);
        const std::vector<BYTE> thinkerNow = SnapshotThinker();
        Diff("thinker_changed", thinkerWas, thinkerNow.data(), 0);
        Diff("engine_changed", engineWas, g_engine, 0x1000);
        std::printf("show_cell_rva=0x%08X\n", rva[4]);
        std::printf("hide_cell_rva=0x%08X\n", rva[5]);
        std::printf("show_cell_before=0x%08X\n", show0);
        std::printf("hide_cell_before=0x%08X\n", hide0);
        std::printf("show_cell_after=0x%08X\n", *showCell);
        std::printf("hide_cell_after=0x%08X\n", *hideCell);
        const std::vector<BYTE> thinkerOnce = SnapshotThinker();
        std::printf("again=%d\n", InstallSlideRails());          // asked again: the same answer, nothing more written
        Diff("again_changed", thinkerOnce, SnapshotThinker().data(), 0);
        std::printf("done=1\n");
        return 0;
    }

    // ---- the code under test ----
    void* const stubs[3] = { &StubHumanTurnPort, &StubVehTurnPort, &StubSetCenterPort };
    if (mode == "thread") {
        // the first port is hooked here; the second is asked for on another thread, which is refused and writes nothing
        std::printf("hook_first=%d\n", ThinkerPortHook(kPortHumanTurn, &EnterA, &LeaveA) ? 1 : 0);
        OtherThread o = { kPortVehTurn, nullptr, -1, "" };
        if (!OnOtherThread(&OtherHook, &o)) return 12;
        std::printf("hook_other_thread=%d\n", o.hooked);
        std::printf("why_other_thread=%s\n", o.why);
        Hex("entry", 1, reinterpret_cast<const BYTE*>(port[1]), 16);
        Hex("before", 1, before[1], 16);
        std::printf("hooks_1=%s%s%s%s\n", HookName(g_hooks[1][0]), HookName(g_hooks[1][1]), HookName(g_hooks[1][2]),
                    HookName(g_hooks[1][3]));
        std::printf("hook_third=%d\n", ThinkerPortHook(kPortSetCenter, &EnterA, &LeaveA) ? 1 : 0);
        std::printf("armed_thread_is_this=%d\n", g_thread == GetCurrentThreadId() ? 1 : 0);

        // PortEnter itself, as the stubs call it. A call on this thread whose hook asks for its leave ...
        void* mine[4] = { reinterpret_cast<void*>(0x11111111), nullptr, nullptr, nullptr };   // return slot + 3 arguments
        PortEnter(kPortSetCenter, nullptr, mine);
        std::printf("main_enter=%d\n", g_enterA);
        std::printf("main_swapped=%d\n", mine[0] == reinterpret_cast<void*>(&StubPortLeave) ? 1 : 0);
        std::printf("main_depth=%d\n", g_depth);
        // ... is pending while another thread calls the port: no hook, no swap, no frame, and the pending call stays
        void* theirs[4] = { reinterpret_cast<void*>(0x22222222), nullptr, nullptr, nullptr };
        OtherThread e = { kPortSetCenter, theirs, 0, "" };
        if (!OnOtherThread(&OtherEnter, &e)) return 12;
        std::printf("other_enter=%d\n", g_enterA - 1);
        std::printf("other_slot=0x%08X\n", static_cast<unsigned>(reinterpret_cast<uintptr_t>(theirs[0])));
        std::printf("other_depth=%d\n", g_depth);
        std::printf("other_leave=%d\n", g_leaveA);
        // ... and this thread's call then returns through the leave once
        void* const ret = PortLeave(mine + 1 + kPorts[kPortSetCenter].stackArgs);
        std::printf("main_ret=0x%08X\n", static_cast<unsigned>(reinterpret_cast<uintptr_t>(ret)));
        std::printf("main_leave=%d\n", g_leaveA);
        std::printf("end_depth=%d\n", g_depth);
        std::printf("done=1\n");
        return 0;
    }
    for (int i = 0; i < 3; ++i) {
        const ThinkerPort p = static_cast<ThinkerPort>(i);
        std::printf("owns_%d=%d\n", i, ThinkerOwnsEngineFunction(p) ? 1 : 0);
        std::printf("hook_a_%d=%d\n", i, ThinkerPortHook(p, &EnterA, &LeaveA) ? 1 : 0);
        std::printf("why_%d=%s\n", i, ThinkerPortRefusal(p));
        std::printf("hook_b_%d=%d\n", i, ThinkerPortHook(p, &EnterB, nullptr) ? 1 : 0);
        std::printf("owns_after_%d=%d\n", i, ThinkerOwnsEngineFunction(p) ? 1 : 0);
        std::printf("n_%d=%u\n", i, static_cast<unsigned>(kPorts[i].n));
        std::printf("stack_args_%d=%d\n", i, kPorts[i].stackArgs);
        std::printf("port_%d=0x%08X\n", i, static_cast<unsigned>(port[i]));
        std::printf("stub_%d=0x%08X\n", i, static_cast<unsigned>(reinterpret_cast<uintptr_t>(stubs[i])));
        std::printf("tramp_%d=0x%08X\n", i, static_cast<unsigned>(reinterpret_cast<uintptr_t>(g_tramp[i])));
        Hex("entry", i, reinterpret_cast<const BYTE*>(port[i]), 16);
        Hex("before", i, before[i], 16);
        if (g_tramp[i]) {
            Hex("trampbytes", i, static_cast<const BYTE*>(g_tramp[i]), kPorts[i].n + 5);
            MEMORY_BASIC_INFORMATION mbi{};
            VirtualQuery(g_tramp[i], &mbi, sizeof mbi);
            std::printf("tramp_protect_%d=0x%lX\n", i, mbi.Protect);
        }
        MEMORY_BASIC_INFORMATION mbi{};
        VirtualQuery(reinterpret_cast<void*>(port[i]), &mbi, sizeof mbi);
        std::printf("port_protect_%d=0x%lX\n", i, mbi.Protect);
        std::printf("engine_entry_%d=0x%02X\n", i, *reinterpret_cast<const BYTE*>(engine[i]));
        std::printf("hooks_%d=%s%s%s%s\n", i, HookName(g_hooks[i][0]), HookName(g_hooks[i][1]), HookName(g_hooks[i][2]),
                    HookName(g_hooks[i][3]));
    }
    // a port takes kMaxHooks pairs, in the order asked; one more is refused and changes nothing
    std::printf("hook_c=%d\n", ThinkerPortHook(kPortHumanTurn, &EnterC, nullptr) ? 1 : 0);
    std::printf("hook_d=%d\n", ThinkerPortHook(kPortHumanTurn, &EnterC, nullptr) ? 1 : 0);
    std::printf("hook_e=%d\n", ThinkerPortHook(kPortHumanTurn, &EnterC, nullptr) ? 1 : 0);
    std::printf("why_e=%s\n", ThinkerPortRefusal(kPortHumanTurn));
    std::printf("armed_thread_is_this=%d\n", g_thread == GetCurrentThreadId() ? 1 : 0);
    std::printf("hooks_full=%s%s%s%s\n", HookName(g_hooks[0][0]), HookName(g_hooks[0][1]), HookName(g_hooks[0][2]),
                HookName(g_hooks[0][3]));
    std::printf("hook_null=%d\n", ThinkerPortHook(kPortVehTurn, nullptr, nullptr) ? 1 : 0);
    std::printf("max_hooks=%d\n", kMaxHooks);
    std::printf("max_frames=%d\n", kMaxFrames);

    // ---- the slide pointers ----
    const int r = ThinkerSlidePointers(reinterpret_cast<void*>(0x00A0F550), reinterpret_cast<void*>(0x00A104D0));
    std::printf("slides=%d\n", r);
    std::printf("owns_handler=%d\n", ThinkerOwnsBaseStatusHandler() ? 1 : 0);
    std::printf("show_cell_before=0x%08X\n", show0);
    std::printf("hide_cell_before=0x%08X\n", hide0);
    std::printf("show_cell_after=0x%08X\n", *showCell);
    std::printf("hide_cell_after=0x%08X\n", *hideCell);
    std::printf("slides_null=%d\n", ThinkerSlidePointers(nullptr, reinterpret_cast<void*>(0x00A104D0)));
    std::printf("done=1\n");
    return 0;
}
