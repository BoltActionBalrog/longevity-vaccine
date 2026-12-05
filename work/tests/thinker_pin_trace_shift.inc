// thinker_pin_trace_shift.inc -- the SHIFT test's half of both trace harnesses (work\tests\thinker_pin_trace.py).
//
// With PIN_SHIFT=<hex D> in the environment, the loaded thinker.dll's contents from +0x1000 up are moved D bytes
// higher (the PE headers stay: the pin reads them), and every relocated pointer whose target moved is moved with it.
// The DLL is then the same code at offsets + D. The harness is built against a header whose every offset is + D, so
// uimod's half must check, copy and write the same things at + D: any thinker.dll offset the C++ holds of its own,
// however it is spelled, stays where it was and shows in the trace.
#include <cstdlib>
#include <vector>

static void ShiftImage(uintptr_t lo, uintptr_t hi, uint32_t d)
{
    BYTE* b = (BYTE*)lo;
    const size_t size = hi - lo, base = 0x1000;
    auto nt = (IMAGE_NT_HEADERS32*)(b + ((IMAGE_DOS_HEADER*)b)->e_lfanew);
    const IMAGE_DATA_DIRECTORY rd = nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_BASERELOC];
    std::vector<uint32_t> sites;                      // every HIGHLOW relocation (before the move)
    for (uint32_t o = 0; o + sizeof(IMAGE_BASE_RELOCATION) <= rd.Size;) {
        auto blk = (IMAGE_BASE_RELOCATION*)(b + rd.VirtualAddress + o);
        if (blk->SizeOfBlock < sizeof(IMAGE_BASE_RELOCATION)) break;
        const WORD* e = (const WORD*)(blk + 1);
        for (size_t k = 0; k < (blk->SizeOfBlock - sizeof(IMAGE_BASE_RELOCATION)) / 2; ++k)
            if ((e[k] >> 12) == IMAGE_REL_BASED_HIGHLOW) sites.push_back(blk->VirtualAddress + (e[k] & 0xFFF));
        o += blk->SizeOfBlock;
    }
    std::memmove(b + base + d, b + base, size - base - d);
    std::memset(b + base, 0xCC, d);
    int moved = 0;
    for (uint32_t r : sites) {
        const uint32_t at = r >= base ? r + d : r;
        if (at + 4 > size) continue;
        uint32_t v;
        std::memcpy(&v, b + at, 4);
        if (v >= lo + base && v < hi) { v += d; std::memcpy(b + at, &v, 4); ++moved; }
    }
    printf("SHIFT %X (%d pointers moved)\n", d, moved);
}

static uint32_t PinShift()
{
    const char* s = getenv("PIN_SHIFT");
    return s ? (uint32_t)strtoul(s, 0, 16) : 0;
}

// The COMPLEMENT run: with PIN_COMPLEMENT=<file of "start end" hex ranges>, every byte of thinker.dll from +0x1000 up
// that is NOT in those ranges -- the bytes the half is known to read -- is inverted before the install. The trace must
// not change: a byte the half reads without the recorder seeing it (a direct load, an unlisted check) would.
static void ComplementImage(uintptr_t lo, uintptr_t hi)
{
    const char* path = getenv("PIN_COMPLEMENT");
    if (!path) return;
    FILE* f = fopen(path, "r");
    if (!f) { printf("COMPLEMENT no file\n"); return; }
    std::vector<std::pair<unsigned long, unsigned long>> keep;
    unsigned long a, b;
    while (fscanf(f, "%lx %lx", &a, &b) == 2) keep.push_back({a, b});
    fclose(f);
    std::vector<char> k(hi - lo, 0);
    for (auto& r : keep)
        for (unsigned long i = r.first; i < r.second && i < hi - lo; ++i) k[i] = 1;
    int n = 0;
    for (size_t i = 0x1000; i < hi - lo; ++i)
        if (!k[i]) { ((BYTE*)lo)[i] ^= 0xFF; ++n; }
    printf("COMPLEMENT %d bytes\n", n);
}
