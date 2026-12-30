// thinker_pin_trace_main.inc -- the AI half's trace harness, compiled after thinkeraivis.cpp (one translation unit, so
// its anonymous-namespace stubs and globals are visible) with the recorder's macros undone. work\tests\thinker_pin_trace.py
// generates the unit and runs it:
//
//   t.exe <thinker.dll> <airdrop> <order_veh> <mod_enemy_move> <action_destroy> <faction_upkeep> <mod_enemy_turn>
//         <mode> [<poison> ...]
//
// mode: on | netsync_off (NetSyncOn false) | offpin (ThinkerOnPin false) | core_off (AiVisCoreInstalled false) |
// stamp / size (the PE TimeDateStamp / SizeOfImage changed in memory) | nothinker (ThinkerLoaded false). Each poison is `T<hex>` (one byte
// of thinker.dll at that offset with its top bit flipped) or `E<hex>` (an engine host's opcode swapped E8 <-> E9), applied before the
// install: every check of the half must notice it.
//
// The official thinker.dll is mapped with DONT_RESOLVE_DLL_REFERENCES (no imports, no DllMain). The engine's Thinker
// jumps and calls (Thinker's write_jump / write_call; offsets on the command line) are written into a static array that
// this exe -- loaded at 0x400000, the test clears DYNAMIC_BASE -- places over the engine VAs the install reads. Then
// InstallThinkerNetSync() and InstallThinkerAiVis() run in init.cpp's order, and every compare, copy, allocation and
// protection change, every byte check with its result, the detour slots at every write, the globals, the trampolines
// (their heads still the DLL's bytes) and every byte of the image not changed by a recorded write are printed.
#undef VirtualAlloc
#undef VirtualProtect
#undef memcmp
#undef memcpy
#include "thinker_pin_trace_shift.inc"
#include <cstdlib>
#include <string>
#include <vector>

static uintptr_t T_LO = 0, T_HI = 0;
static BYTE* ARENA = nullptr;
static size_t ARENA_USED = 0;
static void* g_slots[4];
static std::vector<BYTE> SHADOW, PRISTINE;     // the image as the recorded writes leave it / as loaded (poison included)
struct HeadCopy { size_t arena; uintptr_t src; size_t n; };
static std::vector<HeadCopy> HEADS;
static BYTE g_engine[0x200000];                // over the engine VAs 0x460000..0x5C2000 inside this exe's own image
static std::string MODE = "on";

static const char* where(uintptr_t a, char* buf)
{
    if (a >= T_LO && a < T_HI) sprintf(buf, "T+%X", (unsigned)(a - T_LO));
    else if (ARENA && a >= (uintptr_t)ARENA && a < (uintptr_t)ARENA + 0x10000) sprintf(buf, "A+%X", (unsigned)(a - (uintptr_t)ARENA));
    else if (a >= 0x460000 && a < 0x600000) sprintf(buf, "E%X", (unsigned)a);
    else if (a >= 0x400000 && a < 0x460000) sprintf(buf, "U");
    else sprintf(buf, "S");
    return buf;
}
static void hexp(const void* p, size_t n) { for (size_t i = 0; i < n; ++i) printf("%02X ", ((const BYTE*)p)[i]); }

void* rec_VirtualAlloc(void*, SIZE_T n, DWORD type, DWORD prot)
{
    void* r = ARENA + ARENA_USED;
    ARENA_USED += (n + 63) & ~63u;
    printf("VALLOC n=%u type=%lX prot=%lX -> A+%X\n", (unsigned)n, type, prot, (unsigned)((BYTE*)r - ARENA));
    return r;
}
BOOL rec_VirtualProtect(void* p, SIZE_T n, DWORD np, PDWORD old)
{
    char b[32];
    printf("VPROT %s n=%u prot=%lX\n", where((uintptr_t)p, b), (unsigned)n, np);
    *old = 0x20;                                   // PAGE_EXECUTE_READ, as thinker.dll's code pages are: a restore asks for it
    return TRUE;
}
int rec_memcmp(const void* a, const void* b, size_t n)
{
    const int r = std::memcmp(a, b, n);
    char w[32];
    printf("CMP %s n=%u exp=", where((uintptr_t)a, w), (unsigned)n);
    hexp(b, n);
    printf("-> %d\n", r != 0);
    return r;
}
void* rec_memcpy(void* d, const void* s, size_t n)
{
    char w1[32], w2[32];
    printf("CPY %s <- %s n=%u data=", where((uintptr_t)d, w1), where((uintptr_t)s, w2), (unsigned)n);
    hexp(s, n);
    if ((uintptr_t)d >= T_LO && (uintptr_t)d + n <= T_HI)
        printf(" slots=%d%d%d%d", g_slots[0] != nullptr, g_slots[1] != nullptr, g_slots[2] != nullptr, g_slots[3] != nullptr);
    printf("\n");
    if ((uintptr_t)d >= T_LO && (uintptr_t)d + n <= T_HI && !SHADOW.empty())
        std::memcpy(SHADOW.data() + ((uintptr_t)d - T_LO), s, n);
    if (ARENA && (uintptr_t)d >= (uintptr_t)ARENA && (uintptr_t)d < (uintptr_t)ARENA + 0x10000 &&
        (uintptr_t)s >= T_LO && (uintptr_t)s < T_HI)
        HEADS.push_back({ (size_t)((BYTE*)d - ARENA), (uintptr_t)s - T_LO, n });
    return std::memcpy(d, s, n);
}
void rec_bytesat(uint32_t off, const char* hex, bool r) { printf("BYTESAT T+%X \"%s\" -> %d\n", off, hex, r ? 1 : 0); }

// ---- what the Thinker half links against
bool ThinkerLoaded() { return MODE != "nothinker"; }
bool ThinkerRange(uintptr_t* lo, uintptr_t* hi) { *lo = T_LO; *hi = T_HI; return true; }
bool ThinkerOnPin() { return MODE != "offpin"; }
void UimodLog(const char* m) { printf("LOG %s", m); }
bool NetSyncOn() { return MODE != "netsync_off"; }
void NetSyncCombatReveal(int, int, int, int) {}
void NetSyncSetThinkerResynch(uintptr_t lo, uintptr_t hi) { char a[32], b[32]; printf("RESYNCH %s %s\n", where(lo, a), where(hi, b)); }
void* NetSyncUpkeepWrapper() { return (void*)0x0BAD0010; }
void* NetSyncEnemyTurnWrapper() { return (void*)0x0BAD0020; }
void* NetSyncBattleWrapper() { return (void*)0x0BAD0030; }
void* NetSyncDestroyWrapper() { return (void*)0x0BAD0040; }
void** NetSyncUpkeepNext() { return &g_slots[0]; }
void** NetSyncEnemyTurnNext() { return &g_slots[1]; }
void** NetSyncBattleNext() { return &g_slots[2]; }
void** NetSyncDestroyNext() { return &g_slots[3]; }
static BYTE g_vehsBuf[0x400];
BYTE* ModernCtlVehs() { return g_vehsBuf; }
void AiVisStat(int, int) {}
bool AiVisCoreInstalled() { return MODE != "core_off"; }
void AiVisThinkerHalfInstalled() { printf("THINKERHALF installed\n"); }
bool AiVisFactionFiltered(int) { return false; }
bool AiVisHiddenStack(int, int) { return false; }
bool AiVisTileHidden(int, int, int) { return false; }
int AiVisBump(int, int) { return 0; }
void* AiVisEnemyMoveWrapper() { return (void*)0x0BAD0050; }
void* AiVisAirdropWrapper() { return (void*)0x0BAD0060; }
void AiVisAirdropSetNext(void* n) { char b[32]; printf("AIRDROPNEXT %s\n", where((uintptr_t)n, b)); }
int AiVisAskHasty(int, int, int, int, int, int) { return 0; }
static int g_mark;
int* AiVisAskHastyMark() { return &g_mark; }
void AiVisSetThinkerGroups(bool a, bool b, bool c, bool d) { printf("GROUPS %d %d %d %d\n", a, b, c, d); }
// fixes 2 and 3 (5.6.2 on): called only when the game runs the hooks, never by an install
int g_aivisInDuel = 0;
int AiVisBombardPass(int, int, int) { return 0; }
bool AiVisDuelActive() { return false; }
void AiVisDuelWatchT(int, int, const int*, const int*, int) {}
int AiVisDuelRun(int, int, int, int, int, void*, void*, const int*, const int*, int) { return 0; }
int AiVisZocAdjust(int, int r, int, int, int) { return r; }
bool AiVisZocRevealSkips(int, int, int) { return false; }
bool AiVisRollRevealSkips(int, int, int) { return false; }
void AiVisRollRevealSquare(int, int, int) {}
void AiVisThinkerZocInstalled() { printf("THINKERZOC installed\n"); }
int AiVisPathTileHidden(const unsigned char*, int) { return 0; }
int AiVisZocPathAdjust(int r, int, int, int) { return r; }
void AiVisThinkerZocPathInstalled() { printf("THINKERZOCPATH installed\n"); }
void AiVisThinkerPathInstalled() { printf("THINKERPATH installed\n"); }
bool AiVisNetCarrierInstalled() { return true; }
bool AiVisAskTablesOk() { return true; }
void AiVisAskTargetSet(int, int, int, int*) {}
void AiVisAskTargetRestore(const int*) {}

static std::vector<std::pair<std::string, uintptr_t>> NAMES;
static void nm(const char* n, const void* p) { NAMES.push_back({n, (uintptr_t)p}); }
static void gl(const char* n, const void* p) { char b[32]; printf("GLOBAL %s = %s\n", n, p ? where((uintptr_t)p, b) : "null"); }
static void put_jmp(uintptr_t at, BYTE op, uintptr_t to)
{
    BYTE* p = (BYTE*)at;
    p[0] = op;
    const int32_t r = (int32_t)(to - (at + 5));
    std::memcpy(p + 1, &r, 4);
}
static std::string tgt(uintptr_t a)
{
    for (auto& n : NAMES) if (n.second == a) return n.first;
    char b[32];
    if (a >= 0x0BAD0000 && a < 0x0BAE0000) { sprintf(b, "EXT%08X", (unsigned)a); return b; }
    where(a, b);
    return b;
}

int main(int argc, char** argv)
{
    setvbuf(stdout, nullptr, _IONBF, 0);
    if (argc < 14) return 2;
    MODE = argv[13];
    if ((uintptr_t)GetModuleHandleW(nullptr) != 0x400000) { printf("exe not at 0x400000\n"); return 4; }
    // (from 0x460000: the engine's Path::find caller at 0x467695 is one of Thinker's hosts since 5.6.2's route group;
    // to 0x5C2000: stack_fix 0x5B8E10 and veh_skip 0x5C1D20, the hosts fixes 2 and 3 check from 5.6.2)
    if ((uintptr_t)g_engine > 0x460000 || (uintptr_t)g_engine + sizeof g_engine < 0x5C2000) { printf("engine array misplaced\n"); return 5; }
    ARENA = (BYTE*)::VirtualAlloc((void*)0x30000000, 0x10000, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE);
    if (ARENA != (BYTE*)0x30000000) { printf("arena alloc failed\n"); return 6; }
    std::memset(ARENA, 0xCC, 0x10000);
    wchar_t path[MAX_PATH];
    MultiByteToWideChar(CP_UTF8, 0, argv[1], -1, path, MAX_PATH);
    HMODULE h = LoadLibraryExW(path, nullptr, DONT_RESOLVE_DLL_REFERENCES);
    if (!h) { printf("load failed %lu\n", GetLastError()); return 3; }
    T_LO = (uintptr_t)h;
    auto nt = (IMAGE_NT_HEADERS32*)(T_LO + ((IMAGE_DOS_HEADER*)T_LO)->e_lfanew);
    T_HI = T_LO + nt->OptionalHeader.SizeOfImage;
    DWORD old;
    ::VirtualProtect((void*)T_LO, T_HI - T_LO, PAGE_EXECUTE_READWRITE, &old);
    printf("T_LO=%p\n", (void*)T_LO);
    if (const uint32_t d = PinShift()) ShiftImage(T_LO, T_HI, d);   // the SHIFT test (thinker_pin_trace_shift.inc)
    ComplementImage(T_LO, T_HI);                                   // the COMPLEMENT run (same file)
    printf("MODE %s\n", MODE.c_str());
    const unsigned long v[11] = { strtoul(argv[2], 0, 16), strtoul(argv[3], 0, 16), strtoul(argv[4], 0, 16),
                                  strtoul(argv[5], 0, 16), strtoul(argv[6], 0, 16), strtoul(argv[7], 0, 16),
                                  strtoul(argv[8], 0, 16), strtoul(argv[9], 0, 16), strtoul(argv[10], 0, 16),
                                  strtoul(argv[11], 0, 16), strtoul(argv[12], 0, 16) };
    put_jmp(0x4CC360, 0xE9, T_LO + v[0]);   // action_airdrop
    put_jmp(0x5947C0, 0xE9, T_LO + v[1]);   // order_veh
    put_jmp(0x579362, 0xE8, T_LO + v[2]);   // enemy_veh -> mod_enemy_move
    put_jmp(0x4CAA50, 0xE9, T_LO + v[3]);   // action_destroy
    put_jmp(0x527290, 0xE9, T_LO + v[4]);   // faction_upkeep
    put_jmp(0x5295C0, 0xE8, T_LO + v[5]);   // mod_enemy_turn
    put_jmp(0x467695, 0xE8, T_LO + v[6]);   // the engine's Path::find caller -> Thinker's Path_find
    put_jmp(0x517B6D, 0xE8, T_LO + v[7]);   // the engine's Path::move caller -> Thinker's Path_move
    put_jmp(0x5B8E10, 0xE9, T_LO + v[8]);   // stack_fix (fix 2's scan stub checks it, 5.6.2 on)
    put_jmp(0x5C1D20, 0xE9, T_LO + v[9]);   // veh_skip (fix 3's BLOCK uses Thinker's only when this lands on it)
    put_jmp(0x579703, 0xE8, T_LO + v[10]);  // enemy_turn -> mod_enemy_veh (the attack flags' detour checks both)
    put_jmp(0x513F08, 0xE8, T_LO + v[10]);  // Console_veh_turn -> mod_enemy_veh
    if (MODE == "stamp") nt->FileHeader.TimeDateStamp ^= 1;
    if (MODE == "size") nt->OptionalHeader.SizeOfImage ^= 0x1000;
    // poison: T one byte's top bit flipped; E a host's opcode swapped; R a host's rel32 moved; L / H the dword at
    // that offset moved below / above the image (a pointer the half range-checks).
    // (T flips 0x80, not every bit: the official thinker.dll is ASLR-enabled, so Windows picks where it loads, and an
    // INVERTED third byte of a relocated in-image pointer moved it by an odd multiple of 64 KB that depends on the load
    // base -- for about one base in seventeen back INTO the image, where a range check passes and the trace names the
    // value T+x instead of `?`. A flipped top bit moves a pointer by 32 KB (still inside, at any base), 8 MB, 2 GB or
    // 128 bytes: the same side of the image's bounds wherever it loads.)
    for (int i = 14; i < argc; ++i) {
        const unsigned long o = strtoul(argv[i] + 1, 0, 16);
        if (argv[i][0] == 'T') ((BYTE*)T_LO)[o] ^= 0x80;
        else if (argv[i][0] == 'E') *(BYTE*)o ^= (0xE8 ^ 0xE9);
        else if (argv[i][0] == 'R') *(int32_t*)(o + 1) += 0x10;
        else if (argv[i][0] == 'L') *(uint32_t*)(T_LO + o) -= 0x00200000;
        else if (argv[i][0] == 'H') *(uint32_t*)(T_LO + o) += 0x00200000;
        printf("POISON %s\n", argv[i]);
    }
    SHADOW.assign((BYTE*)T_LO, (BYTE*)T_HI);
    PRISTINE = SHADOW;
    trace_names(nm, [](const char*, const void*) {});
    for (auto& n : NAMES) printf("NAME %s %08X\n", n.first.c_str(), (unsigned)n.second);
    printf("==== AiVis\n");                 // init.cpp's order: the AI filter's half, then the sync diagnostics
    InstallThinkerAiVis();
    printf("==== NetSync\n");
    InstallThinkerNetSync();
    printf("==== globals\n");
    trace_names([](const char*, const void*) {}, gl);
    for (int i = 0; i < 4; ++i) { char b[32]; printf("SLOT %d = %s\n", i, g_slots[i] ? where((uintptr_t)g_slots[i], b) : "null"); }
    printf("GVEHS %s\n", g_vehs ? std::to_string((long long)(g_vehs - g_vehsBuf)).c_str() : "null");   // the unit array
    // every byte of thinker.dll that changed was changed by a recorded write (none bypasses memcpy)
    printf("==== untraced writes\n");
    const BYTE* cur = (const BYTE*)T_LO;
    int untraced = 0;
    for (size_t i = 0; i < SHADOW.size(); ++i)
        if (cur[i] != SHADOW[i] && untraced++ < 16) printf("UNTRACED T+%X\n", (unsigned)i);
    printf("untraced=%d\n", untraced);
    // every trampoline: its head still the DLL's bytes it was copied from, then a jmp back to just after them
    printf("==== arena (%u used)\n", (unsigned)ARENA_USED);
    for (const HeadCopy& hc : HEADS) {
        const bool intact = std::memcmp(ARENA + hc.arena, PRISTINE.data() + hc.src, hc.n) == 0;
        const BYTE* j = ARENA + hc.arena + hc.n;
        int32_t r = 0;
        std::memcpy(&r, j + 1, 4);
        printf("TRAMP A+%X head T+%X n=%u %s, then %02X -> %s\n", (unsigned)hc.arena, (unsigned)hc.src, (unsigned)hc.n,
               intact ? "intact" : "CHANGED", j[0], tgt((uintptr_t)j + 5 + r).c_str());
    }
    printf("done\n");
    return 0;
}
