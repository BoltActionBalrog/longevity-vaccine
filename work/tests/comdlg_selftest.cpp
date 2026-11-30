// Executed check of src\uimod\src\comdlg.cpp (tests\test_comdlg_exec.py builds and runs it).
//
// comdlg.cpp is compiled INTO this file (one translation unit: its anonymous-namespace wrappers are visible here);
// VidModeDialogBegin / End, MapVisDescribe and UimodLog are stubbed below and record what they are asked. The exe
// loads at 0x400000 (the test clears its DYNAMIC_BASE bit), so At(va) == va, and the engine addresses comdlg.cpp reads
// are made real: 64 KB regions are committed at their places and filled with
//   * the engine's OWN two file-dialog wrappers, 0x634C30..0x634DB0, copied from the clean exe (argv[1]: the bytes);
//   * the jmp thunks 0x6501F6 / 0x6501FC and the two import slots 0x669394 / 0x669398 (holding this file's fake
//     dialogs, in PRACX's place);
//   * at each engine call site of the wrappers (save_game 0x5AA1D0, the editor's map save 0x5ABC40, load_game
//     0x5AACD9) a `call <wrapper> ; ret`, so the wrapper's return address is the engine's own;
//   * g_main_hwnd (a window of this thread), GameHalted, and the prefs file / section pointers (a temp ini).
// A fake dialog records what it saw (the owner; whether the safety layer was told first) and returns TRUE, FALSE, or
// raises an SEH exception. Output: `key=value` facts per case, `LOG <line>` for UimodLog. Exit 0 unless setup failed.
//
//   comdlg_selftest <wrappers.bin> <ini path> [badslot]
#include "../../src/uimod/src/comdlg.cpp"

#include <cstdlib>
#include <string>

#pragma comment(lib, "user32.lib")

namespace stub {
int begins = 0, ends = 0, depth = 0;
bool beginRet = true, lastEndArg = false;
bool mapVisible = false;
}

bool VidModeDialogBegin() { ++stub::begins; ++stub::depth; return stub::beginRet; }
void VidModeDialogEnd(bool began) { ++stub::ends; --stub::depth; stub::lastEndArg = began; }
bool MapVisDescribe(char* out, size_t n) { strcpy_s(out, n, "STUBCHAIN"); return stub::mapVisible; }
void UimodLog(const char* msg)
{
    std::string s(msg);
    while (!s.empty() && (s.back() == '\n' || s.back() == '\r')) s.pop_back();
    std::printf("LOG %s\n", s.c_str());
}

// uimodlog.h's DebugLog gate (init.cpp is not in this build): on, unless UIMOD_TEST_DEBUGLOG=0 asks for a player's
// build (the gated lines then must not appear)
bool UimodDebugLogOn()
{
    const char* v = std::getenv("UIMOD_TEST_DEBUGLOG");
    return !(v && v[0] == '0');
}

namespace fake {
enum { kTrue, kFalse, kRaise } result = kTrue;
HWND ownerSeen = nullptr;
int depthSeen = -1, calls = 0;
bool openCalled = false;
}

BOOL WINAPI FakeSave(LPOPENFILENAMEA ofn)
{
    ++fake::calls;
    fake::openCalled = false;
    fake::ownerSeen = ofn->hwndOwner;
    fake::depthSeen = stub::depth;
    if (fake::result == fake::kRaise) RaiseException(0xE0C0D1A1, 0, 0, nullptr);
    return fake::result == fake::kTrue;
}

BOOL WINAPI FakeOpen(LPOPENFILENAMEA ofn)
{
    const BOOL r = FakeSave(ofn);
    fake::openCalled = true;
    return r;
}

namespace {

// The engine's address range, as part of this exe's own image: a 7 MB uninitialised section after the others, so
// 0x5A0000..0x9C0000 is ours whatever else the process loads (a VirtualAlloc there can find the range taken).
#pragma section(".engine", read, write, execute)
__declspec(allocate(".engine")) BYTE g_engine[0x700000];

BYTE* Commit(uintptr_t va)
{
    const uintptr_t lo = reinterpret_cast<uintptr_t>(g_engine), hi = lo + sizeof g_engine;
    if (va < lo || va + 0x10000 > hi) return nullptr;
    DWORD old;
    if (!VirtualProtect(reinterpret_cast<void*>(va), 0x10000, PAGE_EXECUTE_READWRITE, &old)) return nullptr;
    return reinterpret_cast<BYTE*>(va);
}

void CallStub(uintptr_t site, uintptr_t target)
{
    BYTE* p = reinterpret_cast<BYTE*>(site);
    p[0] = 0xE8;
    const int32_t rel = static_cast<int32_t>(target - (site + 5));
    memcpy(p + 1, &rel, 4);
    p[5] = 0xC3;
}

uintptr_t CallEngine(uintptr_t va, void* obj)
{
    uintptr_t r;
    __asm {
        mov ecx, obj
        mov eax, va
        call eax
        mov r, eax
    }
    return r;
}

// 1 = returned, 2 = the fake's exception reached here (after every __finally below it ran)
int Guarded(uintptr_t va, void* obj, uintptr_t* r)
{
    __try {
        *r = CallEngine(va, obj);
        return 1;
    } __except (GetExceptionCode() == 0xE0C0D1A1 ? EXCEPTION_EXECUTE_HANDLER : EXCEPTION_CONTINUE_SEARCH) {
        return 2;
    }
}

int GuardedDirect(LPOPENFILENAMEA ofn, BOOL* r)
{
    __try {
        *r = WrapGetSaveFileNameA(ofn);
        return 1;
    } __except (GetExceptionCode() == 0xE0C0D1A1 ? EXCEPTION_EXECUTE_HANDLER : EXCEPTION_CONTINUE_SEARCH) {
        return 2;
    }
}

BYTE g_obj[0x420];                         // the engine's file-dialog object (the wrappers read and write into it)

void Case(const char* name, uintptr_t site, int result)
{
    fake::result = static_cast<decltype(fake::result)>(result);
    fake::ownerSeen = reinterpret_cast<HWND>(-1);
    fake::depthSeen = -1;
    const int b0 = stub::begins, e0 = stub::ends, c0 = fake::calls;
    memset(g_obj, 0, sizeof g_obj);
    uintptr_t r = 0;
    const int how = Guarded(site, g_obj, &r);
    std::printf("%s.how=%d\n%s.ret_is_obj=%d\n%s.calls=%d\n%s.begins=%d\n%s.ends=%d\n%s.depth_seen=%d\n"
                "%s.owner_seen=%s\n%s.open=%d\n%s.end_arg=%d\n%s.depth_after=%d\n",
                name, how, name, r == reinterpret_cast<uintptr_t>(g_obj) ? 1 : 0, name, fake::calls - c0,
                name, stub::begins - b0, name, stub::ends - e0, name, fake::depthSeen,
                name, fake::ownerSeen == Rd<HWND>(kVA_MainHwnd) ? "game" : fake::ownerSeen ? "other" : "null",
                name, fake::openCalled ? 1 : 0, name, stub::lastEndArg ? 1 : 0, name, stub::depth);
}

void Direct(const char* name, HWND preset, int result)
{
    fake::result = static_cast<decltype(fake::result)>(result);
    fake::ownerSeen = reinterpret_cast<HWND>(-1);
    OPENFILENAMEA ofn{};
    ofn.lStructSize = 0x4C;                // what the engine passes (OPENFILENAME_NT4A)
    ofn.hwndOwner = preset;
    BOOL r = FALSE;
    const int how = GuardedDirect(&ofn, &r);
    std::printf("%s.how=%d\n%s.ret=%d\n%s.owner_seen=%s\n%s.owner_after=%s\n%s.depth_after=%d\n", name, how, name, r,
                name, fake::ownerSeen == Rd<HWND>(kVA_MainHwnd) ? "game" : fake::ownerSeen == preset && preset ? "preset"
                                                                       : fake::ownerSeen ? "other" : "null",
                name, ofn.hwndOwner == preset ? "unchanged" : "CHANGED", name, stub::depth);
}

} // namespace

int main(int argc, char** argv)
{
    setvbuf(stdout, nullptr, _IONBF, 0);
    if (argc < 3) return 2;
    const bool badSlot = argc > 3 && !std::strcmp(argv[3], "badslot");
    std::printf("base=0x%X\n", static_cast<unsigned>(reinterpret_cast<uintptr_t>(GetModuleHandleW(nullptr))));
    if (reinterpret_cast<uintptr_t>(GetModuleHandleW(nullptr)) != kImageBase) return 3;
    for (uintptr_t va : { 0x5A0000u, 0x630000u, 0x640000u, 0x650000u, 0x660000u, 0x680000u, 0x690000u, 0x9B0000u })
        if (!Commit(va)) {
            std::printf("commit failed 0x%X (engine section at 0x%X)\n", static_cast<unsigned>(va),
                        static_cast<unsigned>(reinterpret_cast<uintptr_t>(g_engine)));
            return 4;
        }

    FILE* f = nullptr;
    if (fopen_s(&f, argv[1], "rb") || !f) return 5;
    const size_t got = fread(reinterpret_cast<void*>(kVA_DlgSave), 1, 0x180, f);
    fclose(f);
    if (got != 0x180) return 6;
    memset(reinterpret_cast<void*>(0x645470), 0xCC, 16);       // the wrapper's strcpy: must not be reached
    const BYTE js[6] = { 0xFF, 0x25, 0x94, 0x93, 0x66, 0x00 }, jo[6] = { 0xFF, 0x25, 0x98, 0x93, 0x66, 0x00 };
    memcpy(reinterpret_cast<void*>(kVA_JmpSave), js, 6);
    memcpy(reinterpret_cast<void*>(kVA_JmpOpen), jo, 6);
    *reinterpret_cast<void**>(kVA_SlotSave) = badSlot ? static_cast<void*>(g_obj) : reinterpret_cast<void*>(&FakeSave);
    *reinterpret_cast<void**>(kVA_SlotOpen) = reinterpret_cast<void*>(&FakeOpen);
    CallStub(0x5AA1D0, kVA_DlgSave);       // save_game
    CallStub(0x5ABC40, kVA_DlgSave);       // the editor's map save
    CallStub(0x5AACD9, kVA_DlgOpen);       // load_game
    CallStub(0x5A8000, kVA_DlgSave);       // a caller the table does not know
    static char ini[MAX_PATH];
    strcpy_s(ini, argv[2]);
    static char sect[] = "Alpha Centauri";
    *reinterpret_cast<char**>(kVA_PrefsFile) = ini;
    *reinterpret_cast<char**>(kVA_PrefsSect) = sect;
    *reinterpret_cast<int*>(kVA_GameHalted) = 0;

    const HWND game = CreateWindowExA(0, "STATIC", "comdlg selftest", WS_OVERLAPPEDWINDOW, 0, 0, 200, 100, nullptr,
                                      nullptr, GetModuleHandleW(nullptr), nullptr);
    if (!game) return 7;
    ShowWindow(game, SW_SHOWNOACTIVATE);
    *reinterpret_cast<HWND*>(kVA_MainHwnd) = game;

    InstallComDlg();
    std::printf("slot_save_ours=%d\nslot_open_ours=%d\nprev_save_fake=%d\nframe_save=%d\nframe_open=%d\n",
                *reinterpret_cast<void**>(kVA_SlotSave) == reinterpret_cast<void*>(&WrapGetSaveFileNameA) ? 1 : 0,
                *reinterpret_cast<void**>(kVA_SlotOpen) == reinterpret_cast<void*>(&WrapGetOpenFileNameA) ? 1 : 0,
                g_prevSave == &FakeSave ? 1 : 0, g_saveFrameOk ? 1 : 0, g_openFrameOk ? 1 : 0);
    if (badSlot) { std::printf("done=1\n"); return 0; }

    Case("save", 0x5AA1D0, fake::kTrue);
    Case("mapsave", 0x5ABC40, fake::kTrue);
    Case("load", 0x5AACD9, fake::kTrue);
    Case("unlisted", 0x5A8000, fake::kTrue);
    Case("cancel", 0x5AA1D0, fake::kFalse);
    Case("raise", 0x5AA1D0, fake::kRaise);
    *reinterpret_cast<int*>(kVA_GameHalted) = 1;
    stub::mapVisible = true;
    Case("halted", 0x5AA1D0, fake::kTrue);
    *reinterpret_cast<int*>(kVA_GameHalted) = 0;
    stub::beginRet = false;
    Case("notbegun", 0x5AA1D0, fake::kTrue);
    stub::beginRet = true;
    ShowWindow(game, SW_MINIMIZE);
    std::printf("iconic=%d\n", IsIconic(game) ? 1 : 0);
    Case("minimised", 0x5AA1D0, fake::kTrue);
    ShowWindow(game, SW_HIDE);
    Case("hidden", 0x5AA1D0, fake::kTrue);
    ShowWindow(game, SW_SHOWNOACTIVATE);
    Direct("direct_null", nullptr, fake::kTrue);
    Direct("direct_raise", nullptr, fake::kRaise);
    const HWND other = CreateWindowExA(0, "STATIC", "other", WS_OVERLAPPEDWINDOW, 0, 0, 50, 50, nullptr, nullptr,
                                       GetModuleHandleW(nullptr), nullptr);
    Direct("direct_preset", other, fake::kTrue);
    for (int i = 0; i < 40; ++i) Case("many", 0x5AA1D0, fake::kTrue);
    std::printf("done=1\n");
    return 0;
}
