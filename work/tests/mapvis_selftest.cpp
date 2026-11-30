// Executed check of src\uimod\src\mapvis.cpp (tests\test_mapvis_exec.py builds and runs it).
//
// mapvis.cpp is compiled INTO this file; UimodLog is stubbed. The exe loads at 0x400000 (DYNAMIC_BASE cleared) and
// carries the engine's address range as a 12 MB uninitialised section of its own image, so At(va) == va and every
// engine address mapvis.cpp touches is real memory here:
//   * at Win_show 0x5ED9D0, Win_hide 0x5EDCD0 and Win_close 0x5EB640: the engine's exact entry bytes (the heads the
//     detours displace), followed by a short body of ours that does what the engine's does to +0x9C (set bit 0 /
//     clear it / zero the flags), returns a marker in eax and cleans the stack the way the engine's does (RET 4 for
//     Win_show);
//   * MapWin_g 0x9156B0 with a vbtable whose +4 offset leads to a fake map window, and two parents up its +0xC4 chain;
//     the editor globals and GameHalted;
//   * at 0x5E8000 / 0x5E8010 / 0x5E8020: a forwarder (`push [esp+4] ; call ; ret 4` for Win_show, `call ; ret`
//     for the others), so the logged return address is a known one.
// The checks: the detours install, each call reaches the original body with every callee-saved register and the
// stack intact, and the log says exactly what changed. Output: `key=value` facts, `LOG <line>`.
#include "../../src/uimod/src/mapvis.cpp"

#include <cstdlib>
#include <string>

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

namespace {

#pragma section(".engine", read, write, execute)
__declspec(allocate(".engine")) BYTE g_engine[0xC00000];

bool Commit(uintptr_t va, size_t n)
{
    const uintptr_t lo = reinterpret_cast<uintptr_t>(g_engine), hi = lo + sizeof g_engine;
    if (va < lo || va + n > hi) return false;
    DWORD old;
    return VirtualProtect(reinterpret_cast<void*>(va), n, PAGE_EXECUTE_READWRITE, &old) != 0;
}

void Put(uintptr_t va, std::initializer_list<BYTE> b) { memcpy(reinterpret_cast<void*>(va), b.begin(), b.size()); }

void CallStub(uintptr_t site, uintptr_t target)
{
    BYTE* p = reinterpret_cast<BYTE*>(site);
    p[0] = 0xE8;
    const int32_t rel = static_cast<int32_t>(target - (site + 5));
    memcpy(p + 1, &rel, 4);
    p[5] = 0xC3;
}

struct Regs { uint32_t eax, ebx, esi, edi, ebp, espDelta; };

#pragma warning(disable : 4731)   // the helper loads ebp with a sentinel and restores it itself

// Between the sentinels and ebp's restore only globals are touched (absolute addresses: no frame pointer needed).
uint32_t g_site, g_win, g_arg, g_before, g_after, g_eax, g_ebx, g_esi, g_edi, g_ebp;

// thiscall through `site` with ecx = win (and one stack argument when `arg`); the callee-saved registers loaded with
// sentinels first and read back after.
Regs Call(uintptr_t site, void* win, bool arg)
{
    g_site = static_cast<uint32_t>(site);
    g_win = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(win));
    g_arg = arg ? 1 : 0;
    __asm {
        push ebx
        push esi
        push edi
        push ebp
        mov  g_before, esp
        mov  ecx, g_win
        mov  eax, g_site
        cmp  g_arg, 0
        je   noarg
        push 7
    noarg:
        mov  ebx, 0xB1B1B1B1
        mov  esi, 0x51515151
        mov  edi, 0xD1D1D1D1
        mov  ebp, 0xBEBEBEBE
        call eax
        mov  g_eax, eax
        mov  g_ebx, ebx
        mov  g_esi, esi
        mov  g_edi, edi
        mov  g_ebp, ebp
        mov  g_after, esp
        pop  ebp
        pop  edi
        pop  esi
        pop  ebx
    }
    return Regs{ g_eax, g_ebx, g_esi, g_edi, g_ebp, g_before - g_after };
}

constexpr uintptr_t kSiteShow = 0x5E8000, kSiteHide = 0x5E8010, kSiteClose = 0x5E8020;
constexpr uintptr_t kSiteMany = 0x5F0000;      // 400 more Win_hide forwarders, 16 bytes apart: distinct callers
constexpr uintptr_t kWin0 = 0x916000, kWin1 = 0x917000, kWin2 = 0x918000, kOther = 0x919000, kVbt = 0x915800;
constexpr uintptr_t kVt = 0x915900;            // the windows' vtable

// Win_init's re-link after a close of the map (the engine's Win_init sets +0xC4 again)
void Relink() { *reinterpret_cast<uintptr_t*>(kWin0 + 0xC4) = kWin1; }

uint32_t& Flags(uintptr_t w) { return *reinterpret_cast<uint32_t*>(w + 0x9C); }

void Fact(const char* k, const Regs& r)
{
    std::printf("%s.eax=0x%X\n%s.saved=%d\n%s.esp=%d\n", k, r.eax, k,
                r.ebx == 0xB1B1B1B1 && r.esi == 0x51515151 && r.edi == 0xD1D1D1D1 && r.ebp == 0xBEBEBEBE ? 1 : 0, k,
                static_cast<int>(r.espDelta));
}

} // namespace

int main()
{
    setvbuf(stdout, nullptr, _IONBF, 0);
    std::printf("base=0x%X\n", static_cast<unsigned>(reinterpret_cast<uintptr_t>(GetModuleHandleW(nullptr))));
    if (reinterpret_cast<uintptr_t>(GetModuleHandleW(nullptr)) != kImageBase) return 3;
    if (!Commit(0x5E0000, 0x20000) || !Commit(0x680000, 0x10000) || !Commit(0x7C0000, 0x20000) ||
        !Commit(0x910000, 0x10000) || !Commit(0x940000, 0x10000) || !Commit(0x9A0000, 0x20000)) {
        std::printf("commit failed (engine section at 0x%X)\n", static_cast<unsigned>(reinterpret_cast<uintptr_t>(g_engine)));
        return 4;
    }
    // Win_show: the ENGINE's first 0x1C bytes (test_mapvis_exec checks them against the clean exe) -- the head, then
    // `mov eax,[esi+9Ch] ; test al,1 ; jne exit ; test al,4 ; je exit`: an already-shown or a CLOSED window returns at
    // once -- and the engine's shared exit at 0x5EDCC4 (pop esi ; add esp,14h ; ret 4). Past the two tests, ours:
    // or dword [esi+9Ch],1 ; mov eax,5150h ; jmp exit.
    Put(0x5ED9D0, { 0x83, 0xEC, 0x14, 0x56, 0x8B, 0xF1, 0x8B, 0x86, 0x9C, 0x00, 0x00, 0x00, 0xA8, 0x01, 0x0F, 0x85, 0xE0, 0x02,
                    0x00, 0x00, 0xA8, 0x04, 0x0F, 0x84, 0xD8, 0x02, 0x00, 0x00 });
    Put(0x5ED9EC, { 0x83, 0x8E, 0x9C, 0x00, 0x00, 0x00, 0x01, 0xB8, 0x50, 0x51, 0x00, 0x00, 0xE9 });
    {
        const int32_t rel = static_cast<int32_t>(0x5EDCC4 - (0x5ED9F8 + 5));
        memcpy(reinterpret_cast<void*>(0x5ED9F9), &rel, 4);
    }
    Put(0x5EDCC4, { 0x5E, 0x83, 0xC4, 0x14, 0xC2, 0x04, 0x00 });
    // Win_hide: head ; mov ecx,[ebx+9Ch] ; and ecx,-2 ; mov [ebx+9Ch],ecx ; mov eax,4849h ; pop edi ; pop esi ; pop ebx ; ret
    Put(0x5EDCD0, { 0x53, 0x8B, 0xD9, 0x56, 0x57, 0x8B, 0x8B, 0x9C, 0, 0, 0, 0x83, 0xE1, 0xFE, 0x89, 0x8B, 0x9C, 0, 0, 0,
                    0xB8, 0x49, 0x48, 0, 0, 0x5F, 0x5E, 0x5B, 0xC3 });
    // Win_close as the engine's does it to its own window: head (push ecx ; mov eax,[9B7ACCh]) ; jmp 0x5EB721 ;
    // there mov edx,[ecx] ; nop ; nop ; call [edx+8] -- the window's hide through its vtable, AT 0x5EB725 like the
    // engine's, so it returns to 0x5EB728 -- then mov ecx,[esp] ; zero +0x9C ; cut +0xC4 ; mov eax,4343h ; pop ecx ; ret
    Put(0x5EB640, { 0x51, 0xA1, 0xCC, 0x7A, 0x9B, 0x00, 0xE9 });
    {
        const int32_t rel = static_cast<int32_t>(0x5EB721 - (0x5EB646 + 5));
        memcpy(reinterpret_cast<void*>(0x5EB647), &rel, 4);
    }
    // ... then, like the engine's child loop, Win_close on its child (this harness keeps one at +0x10) by a call AT
    // 0x5EB884 (returning to 0x5EB889): mov ecx,[esp] ; mov eax,[ecx+10h] ; test eax,eax ; jz tail ; jmp 0x5EB882 ;
    // 0x5EB882: mov ecx,eax ; call 0x5EB640 ; jmp tail. tail (0x5EB740): mov ecx,[esp] ; zero +0x9C ; cut +0xC4 ;
    // mov eax,4343h ; pop ecx ; ret
    Put(0x5EB721, { 0x8B, 0x11, 0x90, 0x90, 0xFF, 0x52, 0x08, 0x8B, 0x0C, 0x24, 0x8B, 0x41, 0x10, 0x85, 0xC0, 0x74, 0x0F,
                    0xE9 });
    {
        const int32_t toLoop = static_cast<int32_t>(0x5EB882 - (0x5EB732 + 5));
        memcpy(reinterpret_cast<void*>(0x5EB733), &toLoop, 4);
    }
    Put(0x5EB740, { 0x8B, 0x0C, 0x24, 0xC7, 0x81, 0x9C, 0, 0, 0, 0, 0, 0, 0, 0xC7, 0x81, 0xC4, 0, 0, 0, 0, 0, 0, 0,
                    0xB8, 0x43, 0x43, 0, 0, 0x59, 0xC3 });
    Put(0x5EB882, { 0x8B, 0xC8, 0xE8 });
    {
        const int32_t toClose = static_cast<int32_t>(0x5EB640 - (0x5EB884 + 5));
        memcpy(reinterpret_cast<void*>(0x5EB885), &toClose, 4);
        Put(0x5EB889, { 0xE9 });
        const int32_t toTail = static_cast<int32_t>(0x5EB740 - (0x5EB889 + 5));
        memcpy(reinterpret_cast<void*>(0x5EB88A), &toTail, 4);
    }
    // Win_show takes one stack argument (RET 4): its forwarder passes it on -- push [esp+4] ; call ; ret 4
    Put(kSiteShow, { 0xFF, 0x74, 0x24, 0x04 });
    CallStub(kSiteShow + 4, 0x5ED9D0);
    Put(kSiteShow + 9, { 0xC2, 0x04, 0x00 });
    CallStub(kSiteHide, 0x5EDCD0);
    CallStub(kSiteClose, 0x5EB640);
    // MapWin_g: vbptr -> vbtable, [vbt+4] = the window's offset from the Console
    *reinterpret_cast<uintptr_t*>(0x9156B0) = kVbt;
    *reinterpret_cast<int*>(kVbt + 4) = static_cast<int>(kWin0 - 0x9156B0);
    *reinterpret_cast<uintptr_t*>(kWin0 + 0xC4) = kWin1;
    *reinterpret_cast<uintptr_t*>(kWin1 + 0xC4) = kWin2;
    *reinterpret_cast<uintptr_t*>(kWin2 + 0xC4) = 0;
    Flags(kWin0) = Flags(kWin1) = Flags(kWin2) = Flags(kOther) = 0x5;
    // every window's vtable: +8 = the hide (Win_hide, as the map window's own vtable 0x66EC18 has it)
    *reinterpret_cast<uintptr_t*>(kVt + 8) = 0x5EDCD0;
    for (uintptr_t w : { kWin0, kWin1, kWin2, kOther }) *reinterpret_cast<uintptr_t*>(w) = kVt;
    *reinterpret_cast<int*>(0x9A64C0) = 0;         // GameState: not the editor (the editor phase sets 0x40)
    *reinterpret_cast<int*>(0x945AE0) = 3;         // edit mode
    *reinterpret_cast<int*>(0x7CD11C) = 0x3EA;     // the editor palette panel
    *reinterpret_cast<int*>(0x68F21C) = 0;
    // Win_close's head reads [0x9B7ACC]: inside the section
    if (!Commit(0x9B0000, 0x10000)) return 5;

    char d[400];
    std::printf("describe0.visible=%d\ndescribe0=%s\n", MapVisDescribe(d, sizeof d) ? 1 : 0, d);

    InstallMapVisDiag();
    std::printf("show_head_jmp=%d\nhide_head_jmp=%d\nclose_head_jmp=%d\n", *reinterpret_cast<BYTE*>(0x5ED9D0) == 0xE9,
                *reinterpret_cast<BYTE*>(0x5EDCD0) == 0xE9, *reinterpret_cast<BYTE*>(0x5EB640) == 0xE9);

    std::printf("mark=hide_map\n");
    Fact("hide_map", Call(kSiteHide, reinterpret_cast<void*>(kWin0), false));
    std::printf("flags_after_hide=0x%X\n", Flags(kWin0));
    std::printf("describe1.visible=%d\ndescribe1=%s\n", MapVisDescribe(d, sizeof d) ? 1 : 0, d);
    std::printf("mark=hide_again\n");
    Fact("hide_again", Call(kSiteHide, reinterpret_cast<void*>(kWin0), false));
    std::printf("mark=show_map\n");
    Fact("show_map", Call(kSiteShow, reinterpret_cast<void*>(kWin0), true));
    std::printf("flags_after_show=0x%X\n", Flags(kWin0));
    std::printf("mark=show_again\n");
    Fact("show_again", Call(kSiteShow, reinterpret_cast<void*>(kWin0), true));
    std::printf("mark=hide_other\n");
    Fact("hide_other", Call(kSiteHide, reinterpret_cast<void*>(kOther), false));
    std::printf("mark=hide_parent\n");
    Fact("hide_parent", Call(kSiteHide, reinterpret_cast<void*>(kWin1), false));
    std::printf("mark=close_root\n");
    Fact("close_root", Call(kSiteClose, reinterpret_cast<void*>(kWin2), false));
    std::printf("flags_after_close=0x%X\n", Flags(kWin2));
    Flags(kWin1) = Flags(kWin2) = 0x5;
    std::printf("mark=close_hidden_map\n");
    Flags(kWin0) = 0x4;                            // hidden, still initialised
    Fact("close_hidden_map", Call(kSiteClose, reinterpret_cast<void*>(kWin0), false));
    std::printf("parent_after_close=0x%X\n", *reinterpret_cast<uint32_t*>(kWin0 + 0xC4));
    std::printf("mark=show_closed\n");
    Fact("show_closed", Call(kSiteShow, reinterpret_cast<void*>(kWin0), true));
    std::printf("flags_after_show_closed=0x%X\n", Flags(kWin0));
    std::printf("describe2=%s\n", (MapVisDescribe(d, sizeof d), d));   // the map still unlinked: its chain is itself
    Relink();
    std::printf("mark=close_closed\n");
    Fact("close_closed", Call(kSiteClose, reinterpret_cast<void*>(kWin0), false));    // flags 0: nothing to close
    Relink();
    std::printf("mark=show_under_hidden_parent\n");
    Flags(kWin0) = 0x4;                            // hidden, initialised
    Flags(kWin1) = 0x4;                            // the parent hidden
    Fact("show_under_hidden_parent", Call(kSiteShow, reinterpret_cast<void*>(kWin0), true));
    Flags(kWin1) = 0x5;
    std::printf("engine_lo=0x%X\n", static_cast<unsigned>(reinterpret_cast<uintptr_t>(g_engine)));
    Flags(kWin0) = 0x5;
    // a parent's close closes the map through its child loop; then Win_init links both back
    std::printf("mark=parent_close\n");
    Flags(kWin0) = Flags(kWin1) = Flags(kWin2) = 0x5;
    *reinterpret_cast<uintptr_t*>(kWin1 + 0x10) = kWin0;
    Call(kSiteClose, reinterpret_cast<void*>(kWin1), false);
    *reinterpret_cast<uintptr_t*>(kWin1 + 0x10) = 0;
    std::printf("describe_parent_close=%s\n", (MapVisDescribe(d, sizeof d), d));
    Relink();
    *reinterpret_cast<uintptr_t*>(kWin1 + 0xC4) = kWin2;
    std::printf("describe_relinked=%s\n", (MapVisDescribe(d, sizeof d), d));   // the parent's record stands again
    // the map re-linked to ANOTHER parent: that depth starts afresh
    *reinterpret_cast<uintptr_t*>(kWin0 + 0xC4) = kOther;
    *reinterpret_cast<uintptr_t*>(kOther + 0xC4) = 0;
    std::printf("describe_other_parent=%s\n", (MapVisDescribe(d, sizeof d), d));
    Relink();
    Flags(kWin0) = Flags(kWin1) = Flags(kWin2) = 0x5;
    std::printf("mark=many\n");
    for (int i = 0; i < 200; ++i) {
        Call(kSiteHide, reinterpret_cast<void*>(kWin0), false);
        Call(kSiteShow, reinterpret_cast<void*>(kWin0), true);
    }
    std::printf("mark=editor\n");
    *reinterpret_cast<int*>(0x9A64C0) = 0x40;
    for (int i = 0; i < 10; ++i) {
        Call(kSiteHide, reinterpret_cast<void*>(kWin0), false);
        Call(kSiteShow, reinterpret_cast<void*>(kWin0), true);
    }
    // the editor's every-change budget (256 in all; 20 spent above): 150 more pairs, then a new caller and a close
    std::printf("mark=editor_budget\n");
    for (int i = 0; i < 150; ++i) {
        Call(kSiteHide, reinterpret_cast<void*>(kWin0), false);
        Call(kSiteShow, reinterpret_cast<void*>(kWin0), true);
    }
    std::printf("describe_budget=%s\n", (MapVisDescribe(d, sizeof d), d));   // the last show was not logged
    std::printf("mark=editor_new_caller\n");
    for (int i = 0; i < 400; ++i) CallStub(kSiteMany + 16 * i, 0x5EDCD0);
    Call(kSiteMany, reinterpret_cast<void*>(kWin0), false);
    std::printf("describe_new=%s\n", (MapVisDescribe(d, sizeof d), d));
    std::printf("mark=editor_close\n");
    Call(kSiteClose, reinterpret_cast<void*>(kWin0), false);
    std::printf("describe_closed=%s\n", (MapVisDescribe(d, sizeof d), d));
    Relink();
    std::printf("mark=editor_closes\n");             // repeat closes from one caller (Win_init's own Win_close)
    for (int i = 0; i < 5; ++i) {
        Flags(kWin0) = 0x5;                        // shown: the close hides it first (its own hide step)
        Call(kSiteClose, reinterpret_cast<void*>(kWin0), false);
        Relink();
    }
    std::printf("describe_closes=%s\n", (MapVisDescribe(d, sizeof d), d));
    Flags(kWin0) = 0x5;
    // outside the editor: more distinct callers than the key table holds
    *reinterpret_cast<int*>(0x9A64C0) = 0;
    std::printf("mark=cap\n");                        // new callers, each a logged line, until the cap
    for (int i = 1; i < 400; ++i) {
        Call(kSiteMany + 16 * i, reinterpret_cast<void*>(kWin0), false);
        Flags(kWin0) = 0x5;                        // shown again without a Win_show line
    }
    std::printf("mark=where\n");
    {
        char w[96];
        Where(static_cast<uint32_t>(reinterpret_cast<uintptr_t>(GetProcAddress(GetModuleHandleA("kernel32.dll"), "Sleep"))),
              w, sizeof w);
        std::printf("where_sleep=%s\n", w);
        Where(0x5E8015, w, sizeof w);
        std::printf("where_exe=%s\n", w);
    }
    std::printf("done=1\n");
    return 0;
}
