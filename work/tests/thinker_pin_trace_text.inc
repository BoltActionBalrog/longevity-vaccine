// thinker_pin_trace_text.inc -- the text half's trace harness, compiled after thinkertext.cpp (one translation unit)
// with the recorder's macros undone. work\tests\thinker_pin_trace.py generates the unit and runs it:
//
//   t.exe <thinker.dll> <mode> <site> ... -- [<poison> ...]
//
// mode: on | offpin | stamp | size | nothinker. Each <site> is a hand-table row's call site: after the install the harness
// asks the run-time lookup (SiteOf, what Place uses) which row a return address just after that call names, and
// prints its mode. Each poison is `T<hex>` (one byte of thinker.dll with its top bit flipped before the install). Then
// ThinkerTextWillPlace(), InstallThinkerText() and ThinkerTextWillPlace() run in init.cpp's order and every compare,
// copy and protection change, the globals, the rows' modes and every byte of the image not changed by a recorded
// write are printed. The exe loads at 0x400000 (the test clears DYNAMIC_BASE), so At(va) == va: Thinker's two pointers
// hold the engine writers' VAs and compare equal untouched (nothing dereferences an engine address).
#undef VirtualAlloc
#undef VirtualProtect
#undef memcmp
#undef memcpy
#include "thinker_pin_trace_shift.inc"
#include <cstdlib>
#include <string>
#include <vector>

static uintptr_t T_LO = 0, T_HI = 0;
static std::vector<BYTE> SHADOW;
static std::string MODE = "on";

static const char* where(uintptr_t a, char* buf)
{
    if (a >= T_LO && a < T_HI) sprintf(buf, "T+%X", (unsigned)(a - T_LO));
    else if (a >= 0x480000 && a < 0x700000) sprintf(buf, "E%X", (unsigned)a);
    else if (a >= 0x400000 && a < 0x480000) sprintf(buf, "U");
    else sprintf(buf, "S");
    return buf;
}
static void hexp(const void* p, size_t n) { for (size_t i = 0; i < n; ++i) printf("%02X ", ((const BYTE*)p)[i]); }

void* rec_VirtualAlloc(void*, SIZE_T n, DWORD type, DWORD prot)
{
    printf("VALLOC n=%u type=%lX prot=%lX (refused)\n", (unsigned)n, type, prot);
    return nullptr;
}
BOOL rec_VirtualProtect(void* p, SIZE_T n, DWORD np, PDWORD old)
{
    char b[32];
    printf("VPROT %s n=%u prot=%lX\n", where((uintptr_t)p, b), (unsigned)n, np);
    *old = 0x04;                                   // PAGE_READWRITE, as thinker.dll's .data is: a restore asks for it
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
    printf("\n");
    if ((uintptr_t)d >= T_LO && (uintptr_t)d + n <= T_HI && !SHADOW.empty())
        std::memcpy(SHADOW.data() + ((uintptr_t)d - T_LO), s, n);
    return std::memcpy(d, s, n);
}
void rec_bytesat(uint32_t, const char*, bool) {}

bool ThinkerLoaded() { return MODE != "nothinker"; }
bool ThinkerRange(uintptr_t* lo, uintptr_t* hi) { *lo = T_LO; *hi = T_HI; return true; }
bool ThinkerOnPin() { return MODE != "offpin"; }
static bool g_wouldBe = false;   // RenumberPop's input: the would-be talents / workers / drones / specialists
bool PsSphereWouldBePop(int* t, int* w, int* d, int* s)
{
    if (!g_wouldBe) return false;
    *t = 5; *w = 6; *d = 7; *s = 8;
    return true;
}
void UimodLog(const char* m) { printf("LOG %s", m); }

int main(int argc, char** argv)
{
    setvbuf(stdout, nullptr, _IONBF, 0);
    if (argc < 3) return 2;
    MODE = argv[2];
    if ((uintptr_t)GetModuleHandleW(nullptr) != 0x400000) { printf("exe not at 0x400000\n"); return 4; }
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
    std::vector<unsigned long> sites;
    int i = 3;
    for (; i < argc && std::string(argv[i]) != "--"; ++i) sites.push_back(strtoul(argv[i], 0, 16));
    if (MODE == "stamp") nt->FileHeader.TimeDateStamp ^= 1;
    if (MODE == "size") nt->OptionalHeader.SizeOfImage ^= 0x1000;
    for (++i; i < argc; ++i) {              // T one byte's top bit flipped (see the AI harness: independent of the
                                            // load base); L / H the dword there moved below / above the image
        const unsigned long o = strtoul(argv[i] + 1, 0, 16);
        if (argv[i][0] == 'T') ((BYTE*)T_LO)[o] ^= 0x80;
        else if (argv[i][0] == 'L') *(uint32_t*)(T_LO + o) -= 0x00200000;
        else if (argv[i][0] == 'H') *(uint32_t*)(T_LO + o) += 0x00200000;
        printf("POISON %s\n", argv[i]);
    }
    SHADOW.assign((BYTE*)T_LO, (BYTE*)T_HI);
    printf("NAME WrapWriteL3 %08X\n", (unsigned)(uintptr_t)&WrapWriteL3);
    printf("NAME WrapWriteRightL5 %08X\n", (unsigned)(uintptr_t)&WrapWriteRightL5);
    printf("==== text\n");
    printf("WILL before %d\n", ThinkerTextWillPlace() ? 1 : 0);
    InstallThinkerText();
    printf("WILL after %d\n", ThinkerTextWillPlace() ? 1 : 0);
    char b[32];
    printf("GLOBAL g_base = %s\n", g_base ? where((uintptr_t)g_base, b) : "null");
    printf("GLOBAL g_writeL3 = %s\n", g_writeL3 ? where((uintptr_t)g_writeL3, b) : "null");
    printf("GLOBAL g_writeRightL5 = %s\n", g_writeRightL5 ? where((uintptr_t)g_writeRightL5, b) : "null");
    printf("GLOBAL g_popFmtOk = %d\n", g_popFmtOk ? 1 : 0);
    for (unsigned long s : sites) {
        const TextSite* r = g_base ? SiteOf(g_base + s + 6) : nullptr;
        printf("ROW T+%lX -> %c\n", s, r ? r->mode : '-');
    }
    // the run-time reader: the "Pop:" line renumbered from Thinker's own label_pop_size (read where the header says)
    if (g_base && g_popFmtOk) {
        char in[256], out[256];
        _snprintf_s(in, sizeof in, _TRUNCATE, (const char*)(g_base + kLabelPopSize), 1, 2, 3, 4);
        g_wouldBe = true;
        printf("RENUMBER \"%s\" -> \"%s\"\n", in, RenumberPop(in, out, sizeof out));
        g_wouldBe = false;
    }
    printf("==== untraced writes\n");
    const BYTE* cur = (const BYTE*)T_LO;
    int untraced = 0;
    for (size_t k = 0; k < SHADOW.size(); ++k)
        if (cur[k] != SHADOW[k] && untraced++ < 16) printf("UNTRACED T+%X\n", (unsigned)k);
    printf("untraced=%d\n", untraced);
    printf("done\n");
    return 0;
}
