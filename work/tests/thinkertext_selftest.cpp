// Executed check of src\uimod\src\thinkertext.cpp (tests\test_thinker_text_exec.py builds and runs it).
//
// thinkertext.cpp is compiled INTO this file (one translation unit, so its anonymous-namespace wrappers and g_base are
// visible here); what it links against is stubbed below. The official thinker.dll is mapped with
// DONT_RESOLVE_DLL_REFERENCES (no imports resolved, no DllMain) at a base other than its preferred one (that range is
// reserved first, so the loader must relocate), and the stubbed ThinkerRange hands that mapping out -- the same view
// InstallThinkerCompat gives the real DLL. This exe must load at 0x400000 (the test clears its DYNAMIC_BASE bit), so
// that At(va) == va and Thinker's two pointers, which hold the engine writers' absolute VAs, compare equal untouched.
// Nothing here dereferences an engine address: CheckText only compares pointer VALUES against At(...).
//
//   thinkertext_selftest <thinker.dll> <onpin|offpin>
//
// It runs the calls in init.cpp's order -- the font chain's ThinkerTextWillPlace() first, then InstallThinkerText(),
// then ThinkerTextWillPlace() again -- and prints facts, one `key=value` per line (UimodLog lines as `LOG <text>`);
// the pytest module makes the assertions. Exit 0 unless the setup itself failed.
#include "../../src/uimod/src/thinkertext.cpp"

#include <string>

namespace stub {
uintptr_t lo = 0, hi = 0;
bool onPin = true;
int logLines = 0;
}

bool ThinkerLoaded() { return stub::lo != 0; }
bool ThinkerRange(uintptr_t* lo, uintptr_t* hi)
{
    if (!stub::lo) return false;
    *lo = stub::lo;
    *hi = stub::hi;
    return true;
}
bool ThinkerOnPin() { return stub::onPin; }
bool PsSphereWouldBePop(int*, int*, int*, int*) { return false; }
void UimodLog(const char* msg)
{
    ++stub::logLines;
    std::string s(msg);
    while (!s.empty() && (s.back() == '\n' || s.back() == '\r')) s.pop_back();
    std::printf("LOG %s\n", s.c_str());
}

static uint32_t Slot(uint32_t off)
{
    uint32_t v;
    memcpy(&v, reinterpret_cast<const BYTE*>(stub::lo) + off, 4);
    return v;
}

int main(int argc, char** argv)
{
    setvbuf(stdout, nullptr, _IONBF, 0);
    if (argc != 3) return 2;
    stub::onPin = std::strcmp(argv[2], "offpin") != 0;
    wchar_t path[MAX_PATH];
    if (!MultiByteToWideChar(CP_UTF8, 0, argv[1], -1, path, MAX_PATH)) return 3;

    const BYTE* exe = reinterpret_cast<const BYTE*>(GetModuleHandleW(nullptr));
    const IMAGE_NT_HEADERS32* exeNt = reinterpret_cast<const IMAGE_NT_HEADERS32*>(
        exe + reinterpret_cast<const IMAGE_DOS_HEADER*>(exe)->e_lfanew);
    std::printf("exe_base=0x%08X\n", static_cast<unsigned>(reinterpret_cast<uintptr_t>(exe)));
    std::printf("exe_end=0x%08X\n", static_cast<unsigned>(reinterpret_cast<uintptr_t>(exe) + exeNt->OptionalHeader.SizeOfImage));

    // The DLL's preferred range, reserved so the mapping cannot land there.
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
    void* hold = VirtualAlloc(reinterpret_cast<void*>(preferred), fileNt->OptionalHeader.SizeOfImage, MEM_RESERVE, PAGE_NOACCESS);
    std::printf("preferred_base=0x%08X\n", static_cast<unsigned>(preferred));
    std::printf("preferred_reserved=%d\n", hold != nullptr ? 1 : 0);

    HMODULE dll = LoadLibraryExW(path, nullptr, DONT_RESOLVE_DLL_REFERENCES);
    if (!dll) {
        std::printf("load_error=%lu\n", GetLastError());
        return 6;
    }
    const BYTE* b = reinterpret_cast<const BYTE*>(dll);
    const IMAGE_NT_HEADERS32* nt = reinterpret_cast<const IMAGE_NT_HEADERS32*>(
        b + reinterpret_cast<const IMAGE_DOS_HEADER*>(b)->e_lfanew);
    stub::lo = reinterpret_cast<uintptr_t>(b);
    stub::hi = stub::lo + nt->OptionalHeader.SizeOfImage;
    std::printf("dll_base=0x%08X\n", static_cast<unsigned>(stub::lo));
    std::printf("dll_end=0x%08X\n", static_cast<unsigned>(stub::hi));
    std::printf("on_pin=%d\n", stub::onPin ? 1 : 0);

    const uint32_t s3 = Slot(kPtrWriteL3), s5 = Slot(kPtrWriteRightL5);
    std::printf("slot3_before=0x%08X\n", s3);
    std::printf("slot5_before=0x%08X\n", s5);

    // (1) the font chain's question, asked before the install (InstallThinkerCompat runs first in init.cpp)
    std::printf("g_base_before=0x%08X\n", static_cast<unsigned>(reinterpret_cast<uintptr_t>(g_base)));
    const int logsBefore = stub::logLines;
    const bool willBefore = ThinkerTextWillPlace();
    std::printf("will_before=%d\n", willBefore ? 1 : 0);
    std::printf("will_before_logged=%d\n", stub::logLines - logsBefore);

    // (2) the install
    std::printf("install=begin\n");
    InstallThinkerText();
    std::printf("install=end\n");
    std::printf("g_base_after=0x%08X\n", static_cast<unsigned>(reinterpret_cast<uintptr_t>(g_base)));
    std::printf("slot3_after=0x%08X\n", Slot(kPtrWriteL3));
    std::printf("slot5_after=0x%08X\n", Slot(kPtrWriteRightL5));
    std::printf("wrap3=0x%08X\n", static_cast<unsigned>(reinterpret_cast<uintptr_t>(&WrapWriteL3)));
    std::printf("wrap5=0x%08X\n", static_cast<unsigned>(reinterpret_cast<uintptr_t>(&WrapWriteRightL5)));

    // (3) asked again after the install (the wrappers now sit in the pointers, so the checks alone would say no)
    std::printf("will_after=%d\n", ThinkerTextWillPlace() ? 1 : 0);
    std::printf("done=1\n");
    return 0;
}
