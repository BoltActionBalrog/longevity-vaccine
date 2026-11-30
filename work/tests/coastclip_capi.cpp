// coastclip_capi.cpp -- a C ABI over uimod's coastclip_core.h, built for the test interpreter (cpp_harness.build_host_dll)
// so test_coastclip_emu.py runs the SHIPPED clip logic from inside Unicorn hooks on the real engine's canvas and map.
#include "../../src/uimod/src/coastclip_core.h"

#define API extern "C" __declspec(dllexport)

namespace {
coastclip::Canvas Cv(uint8_t* data, int stride, int w, int h) { return coastclip::Canvas{ data, stride, w, h }; }
void Q(const int* q8, coastclip::Pt* q) { for (int i = 0; i < 4; ++i) q[i] = coastclip::Pt{ q8[2 * i], q8[2 * i + 1] }; }
coastclip::Clip* C(void* h) { return static_cast<coastclip::Clip*>(h); }
}

API void* cc_new() { return new coastclip::Clip; }
API void cc_free(void* h) { delete C(h); }

// The map as coastclip.cpp reads it: tiles = a copy of MapTiles' block (kept alive by the caller until AfterBlit).
API int cc_ocean(const uint8_t* tiles, int halfX, int width, int height, int flat, int x, int y)
{
    return coastclip::Ocean(coastclip::Map{ tiles, halfX, width, height, flat != 0 }, x, y);
}

API void cc_cell(int topX, int topY, int hw, int px, int py, int* dm, int* dn) { coastclip::Cell(topX, topY, hw, px, py, dm, dn); }

API int cc_before_blit(void* h, uint8_t* data, int stride, int w, int hh, const int* q8, int cx, int cy, int sprY,
                       int lift, const uint8_t* tiles, int halfX, int width, int height, int flat, int tx, int ty,
                       int haveGrid, int grid)
{
    coastclip::Pt q[4]; Q(q8, q);
    return C(h)->BeforeBlit(Cv(data, stride, w, hh), q, coastclip::Pt{ cx, cy }, sprY, lift,
                            coastclip::Map{ tiles, halfX, width, height, flat != 0 }, tx, ty,
                            haveGrid ? &grid : nullptr) ? 1 : 0;
}

API void* cc_shore_new() { return new coastclip::Shore; }
API void* cc_shore_new_budget(unsigned long long budget) { return new coastclip::Shore(static_cast<size_t>(budget)); }
API void cc_shore_forget(void* sh, const uint8_t* data) { static_cast<coastclip::Shore*>(sh)->Forget(data); }
API void cc_use_shore(void* h, void* shore) { C(h)->UseShore(static_cast<const coastclip::Shore*>(shore)); }

API int cc_shore_begin(void* sh, uint8_t* data, int stride, int w, int hh, const int* clip4, const int* poly, int n,
                       const int* q8, int qi, const uint8_t* tiles, int halfX, int width, int height, int flat, int tx, int ty)
{
    coastclip::Pt pts[8], q[4];
    if (n < 0 || n > 8) return 0;
    for (int i = 0; i < n; ++i) pts[i] = coastclip::Pt{ poly[2 * i], poly[2 * i + 1] };
    Q(q8, q);
    const coastclip::Rect clip{ clip4[0], clip4[1], clip4[2], clip4[3] };
    return static_cast<coastclip::Shore*>(sh)->BeginCoast(Cv(data, stride, w, hh), clip, pts, n, q, qi,
                                                           coastclip::Map{ tiles, halfX, width, height, flat != 0 },
                                                           tx, ty) ? 1 : 0;
}
API void cc_shore_mid(void* sh, uint8_t* data, int stride, int w, int hh) { static_cast<coastclip::Shore*>(sh)->MidCoast(Cv(data, stride, w, hh)); }
API void cc_shore_end(void* sh, uint8_t* data, int stride, int w, int hh) { static_cast<coastclip::Shore*>(sh)->EndCoast(Cv(data, stride, w, hh)); }
API void cc_shore_clear(void* sh) { static_cast<coastclip::Shore*>(sh)->Clear(); }
API void cc_shore_break(void* sh) { static_cast<coastclip::Shore*>(sh)->Break(); }
API void cc_shore_shift(void* sh, const uint8_t* data, int dx, int dy) { static_cast<coastclip::Shore*>(sh)->Shift(data, dx, dy); }
API int cc_shore_count(void* sh) { return static_cast<int>(static_cast<coastclip::Shore*>(sh)->Count()); }
API long long cc_shore_bytes(void* sh) { return static_cast<long long>(static_cast<coastclip::Shore*>(sh)->Bytes()); }

API int cc_after_blit(void* h, uint8_t* data, int stride, int w, int hh) { return C(h)->AfterBlit(Cv(data, stride, w, hh)); }

API int cc_upper_edge_row(const int* q8, int x) { coastclip::Pt q[4]; Q(q8, q); return coastclip::UpperEdgeRow(q, x); }
