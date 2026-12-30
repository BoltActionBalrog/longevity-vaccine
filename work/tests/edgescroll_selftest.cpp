// Harness for src\uimod\src\edgescroll_core.h (built by test_edgescroll.py). The shipped Install and wrappers run against a
// stand-in prax.dll image: the clean bytes at their real offsets, with this file's functions behind them. The pointer, the
// mouse and the clock are replaced through g_api; the only window is message-only. Prints one `<case>=ok` or
// `<case>=FAIL <detail>` line per case.
#include "../../src/uimod/src/edgescroll_core.h"

#include <cstdio>

#pragma comment(lib, "user32.lib")
#pragma comment(lib, "advapi32.lib")

using namespace edgescroll;

static void Report(const char* name, bool ok, const char* detail = "")
{
    printf("%s=%s%s%s\n", name, ok ? "ok" : "FAIL", ok ? "" : " ", ok ? "" : detail);
}

// ---- the stand-in prax.dll ------------------------------------------------------------------------

constexpr size_t kImage = 0x49000;
static BYTE* g_img = nullptr;
static volatile LONG g_atEdge = TRUE;        // what PRACXGetCursorPos answers
static int g_cursorCalls = 0;

static BOOL WINAPI PraxGetCursorPos(POINT* p)
{
    ++g_cursorCalls;
    p->x = 7;
    p->y = 9;
    return g_atEdge;
}

// A caller around the site: push the argument, <the site's own call; test eax, eax>, ret 4.
static BOOL CallSite(uintptr_t site, POINT* p)
{
    return reinterpret_cast<FGetCursorPos>(g_img + site - 4)(p);
}

static void Fresh()
{
    memset(g_img, 0xCC, kImage);
    const BYTE push[4] = { 0xFF, 0x74, 0x24, 0x04 }, ret[3] = { 0xC2, 0x04, 0x00 };
    memcpy(g_img + kPx_LoopCursorCall - 4, push, 4);
    memcpy(g_img + kPx_LoopCursorCall, kCleanLoopCall, 7);
    memcpy(g_img + kPx_LoopCursorCall + 7, ret, 3);
    memcpy(g_img + kPx_FirstCursorCall - 4, push, 4);
    memcpy(g_img + kPx_FirstCursorCall, kCleanFirstCall, 7);
    memcpy(g_img + kPx_FirstCursorCall + 7, ret, 3);
    memcpy(g_img + kPx_WindowedRead, kCleanWindowedRead, 3);
    const uint32_t flag = reinterpret_cast<uint32_t>(g_img + kPx_WindowedFlag);
    memcpy(g_img + kPx_WindowedRead + 3, &flag, 4);
    g_img[kPx_WindowedFlag] = 0;
    g_img[kPx_GetCursorPos] = 0xE9;
    const int32_t rel = static_cast<int32_t>(reinterpret_cast<uintptr_t>(&PraxGetCursorPos) -
                                             reinterpret_cast<uintptr_t>(g_img + kPx_GetCursorPos + 5));
    memcpy(g_img + kPx_GetCursorPos + 1, &rel, 4);
    g_getCursorPos = nullptr;
    g_windowed = nullptr;
    g_atEdge = TRUE;
    g_cursorCalls = 0;
}

static const void* Target(uintptr_t site)
{
    int32_t rel;
    memcpy(&rel, g_img + site + 1, 4);
    return g_img + site + 5 + rel;
}

// ---- the stand-in pointer, mouse and clock ----------------------------------------------------------

static POINT g_at = { 500, 300 };
static DWORD g_stamp = 0, g_now = 0, g_t0 = 0;   // g_t0: when the case began
static bool g_inHistory = true;
static int g_wall = 0;                       // 1 left, 2 right, 4 up, 8 down: no way through there
static int g_listens = 0, g_events = 0;
static bool g_confined = false;

static BOOL WINAPI Cursor(POINT* p) { *p = g_at; return TRUE; }
static int WINAPI History(UINT size, LPMOUSEMOVEPOINT in, LPMOUSEMOVEPOINT out, int n, DWORD res)
{
    if (!g_inHistory || size != sizeof *in || n < 1 || res != GMMP_USE_DISPLAY_POINTS || in->x != g_at.x || in->y != g_at.y) return -1;
    *out = *in;
    out->time = g_stamp;
    return 1;
}
static DWORD Clock() { return g_now; }
static bool Confined() { return g_confined; }
static void Events() { ++g_events; ProcessDriverEvents(); }
static bool Wall(POINT p)
{
    return (g_wall & 1 && p.x < g_at.x) || (g_wall & 2 && p.x > g_at.x) || (g_wall & 4 && p.y < g_at.y) || (g_wall & 8 && p.y > g_at.y);
}
static void Listens() { ++g_listens; }

static LONG g_rawOff = 0;                    // the raw movements' stamps run this far from the reports'
static Watch g_w;
static void Quiet(DWORD start = 100000)
{
    g_motions.n = 0;
    g_w = Watch();
    g_watch = Watch();
    g_at = { 500, 300 };
    g_now = g_stamp = g_t0 = start;
    g_inHistory = true;
    g_wall = 0;
    g_confined = false;
    g_rawOff = 0;
}
static void Moved(LONG dx, LONG dy, DWORD at) { g_motions.Add({ at - g_rawOff, at, dx, dy }); if (static_cast<LONG>(at + kArrive - g_now) > 0) g_now = at + kArrive; }
// A movement inside the window: raw, and told to the game with its own stamp (`lag` ms of raw delay).
static void Inside(LONG dx, DWORD at, DWORD lag = 0)
{
    g_motions.Add({ at + lag - g_rawOff, at + lag, dx, 0 });
    g_at.x += dx;
    g_stamp = at;
    g_now = at + lag;
}

static LRESULT CALLBACK MoveAway(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
    if (msg == WM_USER) { g_atEdge = FALSE; return 0; }
    return DefWindowProcA(h, msg, wp, lp);
}
static DWORD WINAPI SendsMove(void* hwnd)
{
    Sleep(50);
    DWORD_PTR r;
    SendMessageTimeoutA(static_cast<HWND>(hwnd), WM_USER, 0, 0, SMTO_NORMAL, 3000, &r);
    return 0;
}

// PRACX's loop: `while (GetCursorPos(&p))`, given up after `ms`. True: it ended by itself.
static bool LoopEnds(DWORD ms)
{
    const DWORD t0 = GetTickCount();
    POINT p;
    while (CallSite(kPx_LoopCursorCall, &p))
        if (GetTickCount() - t0 > ms) return false;
    return true;
}

int main()
{
    g_img = static_cast<BYTE*>(VirtualAlloc(nullptr, kImage, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE));
    WNDCLASSA wc = {};
    wc.lpfnWndProc = MoveAway;
    wc.hInstance = GetModuleHandleA(nullptr);
    wc.lpszClassName = "edgescroll_selftest";
    RegisterClassA(&wc);
    HWND hwnd = CreateWindowExA(0, wc.lpszClassName, "", 0, 0, 0, 0, 0, HWND_MESSAGE, nullptr, wc.hInstance, nullptr);
    if (!g_img || !hwnd) { printf("setup=FAIL\n"); return 1; }
    g_api = { Cursor, History, Clock, Wall, Confined, Events, Listens };
    printf("setup=ok\n");
    char d[200];
    POINT p;

    // ---- Install -----------------------------------------------------------------------------------
    {
        Fresh();
        const Result r = Install(g_img);
        Report("install", r == kDone && Target(kPx_LoopCursorCall) == reinterpret_cast<const void*>(&PumpGetCursorPos) &&
                              Target(kPx_FirstCursorCall) == reinterpret_cast<const void*>(&FirstGetCursorPos) &&
                              reinterpret_cast<BYTE*>(g_getCursorPos) == g_img + kPx_GetCursorPos &&
                              g_windowed == g_img + kPx_WindowedFlag);
    }
    static BYTE before[kImage];
    {
        Fresh();
        g_img[kPx_LoopCursorCall + 1] ^= 1;
        memcpy(before, g_img, kImage);
        const Result r = Install(g_img);
        Report("install_other_loop_writes_nothing", r == kBytes && memcmp(before, g_img, kImage) == 0 && !g_windowed);
    }
    {
        bool ok = true;
        const uintptr_t spots[] = { kPx_FirstCursorCall + 1, kPx_WindowedRead, kPx_WindowedRead + 3 };
        for (uintptr_t spot : spots) {
            Fresh();
            g_img[spot] ^= 1;
            memcpy(before, g_img, kImage);
            const Result r = Install(g_img);
            ok = ok && r == kNoWindowed && !g_windowed && Target(kPx_LoopCursorCall) == reinterpret_cast<const void*>(&PumpGetCursorPos);
            memcpy(before + kPx_LoopCursorCall + 1, g_img + kPx_LoopCursorCall + 1, 4);
            ok = ok && memcmp(before, g_img, kImage) == 0;                   // nothing but the loop's call changed
        }
        Report("install_other_window_part_keeps_loop_fix", ok);
    }

    // ---- the loop ----------------------------------------------------------------------------------
    {   // the pointer moves away only when the thread's messages are processed, as under Proton
        Quiet();
        Fresh();
        HANDLE t = CreateThread(nullptr, 0, SendsMove, hwnd, 0, nullptr);
        const bool without = LoopEnds(400);
        MSG m;
        while (g_atEdge && GetTickCount()) PeekMessageA(&m, nullptr, 0, 0, PM_NOREMOVE);
        WaitForSingleObject(t, 5000);
        CloseHandle(t);
        Report("clean_loop_hangs", !without);
        Fresh();
        Install(g_img);
        t = CreateThread(nullptr, 0, SendsMove, hwnd, 0, nullptr);
        const bool with = LoopEnds(3000);
        WaitForSingleObject(t, 5000);
        CloseHandle(t);
        Report("patched_loop_ends", with);
    }
    {   // the game's own messages stay in its queue, in order
        Fresh();
        Install(g_img);
        PostMessageA(hwnd, WM_USER + 1, 11, 0);
        PostMessageA(hwnd, WM_USER + 2, 22, 0);
        const int before2 = g_events;
        const BOOL r = CallSite(kPx_LoopCursorCall, &p) && CallSite(kPx_LoopCursorCall, &p);
        MSG a = {}, b = {};
        PeekMessageA(&a, hwnd, WM_USER + 1, WM_USER + 2, PM_REMOVE);
        PeekMessageA(&b, hwnd, WM_USER + 1, WM_USER + 2, PM_REMOVE);
        Report("loop_processes_driver_events", g_events == before2 + 2);
        Report("loop_takes_no_message", r && a.wParam == 11 && b.wParam == 22 && g_cursorCalls == 2 && p.x == 7 && p.y == 9);
    }

    // ---- fullscreen and windowed ---------------------------------------------------------------------
    {   // fullscreen: movement never counts, nothing listens to the mouse
        Quiet();
        Fresh();
        Install(g_img);
        Moved(900, 0, g_now + 500);
        const BOOL first = CallSite(kPx_FirstCursorCall, &p), loop = CallSite(kPx_LoopCursorCall, &p);
        Report("fullscreen_is_pracx_own", first && loop && g_listens == 0);
    }
    {
        Quiet();
        Fresh();
        Install(g_img);
        g_img[kPx_WindowedFlag] = 1;
        const int before3 = g_events;
        const BOOL f0 = CallSite(kPx_FirstCursorCall, &p);
        Report("window_first_call_processes_driver_events", g_events == before3 + 1);
        const BOOL l0 = CallSite(kPx_LoopCursorCall, &p);
        Report("window_at_edge_scrolls", f0 && l0 && p.x == 7 && p.y == 9);
        Moved(60, 0, g_now + 50);
        const BOOL l1 = CallSite(kPx_LoopCursorCall, &p), f1 = CallSite(kPx_FirstCursorCall, &p);
        Report("window_left_stops", !l1 && !f1);
        g_stamp = g_now += 400;                                             // back at the edge
        const BOOL f2 = CallSite(kPx_FirstCursorCall, &p), l2 = CallSite(kPx_LoopCursorCall, &p);
        Report("window_back_scrolls", f2 && l2);
        g_atEdge = FALSE;
        Report("window_pracx_no_stays_no", !CallSite(kPx_FirstCursorCall, &p) && !CallSite(kPx_LoopCursorCall, &p));
        sprintf(d, "%d", g_listens);
        Report("listens_once", g_listens == 1, d);
    }

    // ---- has the pointer left? ----------------------------------------------------------------------
    {
        Quiet();
        const bool a = g_w.PointerLeft();
        Moved(kLeftUnsure - 1, 0, g_t0 + 100);
        const bool b = g_w.PointerLeft();
        Moved(1, 0, g_t0 + 101);
        const bool c = g_w.PointerLeft();
        Moved(-300, 0, g_t0 + 102);
        Moved(300 - kLeftUnsure, 0, g_t0 + 103);                            // net 0 now, but it was seen outside
        const bool still = g_w.PointerLeft();
        Report("left_at_threshold_and_stays", !a && !b && c && still);
    }
    {
        Quiet();
        g_w.PointerLeft();
        bool any = false;
        for (DWORD i = 0; i < 2000; ++i) { Moved(i % 2 ? 9 : -9, i % 3 - 1, g_t0 + 20 + i); any = any || g_w.PointerLeft(); }
        Report("jitter_is_not_leaving", !any);
    }
    {
        Quiet();
        g_w.PointerLeft();
        Moved(500, 0, g_t0 - 30);                                          // before the report: how it got to the edge
        Moved(500, 0, g_t0 + kSettle);                                     // the reported movement itself, arriving late
        const bool a = g_w.PointerLeft();
        Moved(500, 0, g_t0 + kSettle + 1);
        Report("reported_movement_does_not_count", !a && g_w.PointerLeft());
    }
    {   // against the end of the screen, pushing outward for ever is not leaving; any other way is
        const LONG push[4][2] = { { -30, 0 }, { 30, 0 }, { 0, -30 }, { 0, 30 } };
        bool ok = true;
        for (int i = 0; i < 4; ++i) {
            Quiet();
            g_wall = 1 << i;
            g_w.PointerLeft();
            for (DWORD k = 0; k < 100; ++k) Moved(push[i][0], push[i][1], g_t0 + 50 + k);
            ok = ok && !g_w.PointerLeft();
            Moved(push[i][1] * 2, push[i][0] * 2, g_t0 + 200);
            ok = ok && g_w.PointerLeft();
        }
        Report("pushing_against_the_screen_edge", ok);
    }
    {   // a hand trembling at the end of the screen, by less than a pixel: in and out must not add up on the inward side
        bool any = false;
        for (int i = 0; i < 4; ++i) {
            Quiet();
            g_wall = 1 << i;
            for (DWORD k = 0; k < 1500; ++k) {
                const LONG v = k % 2 ? 3 : -3;
                Moved(i < 2 ? v : 0, i < 2 ? 0 : v, g_t0 + 21 + k);
                any = any || g_w.PointerLeft();
            }
        }
        Report("trembling_against_the_screen_edge", !any);
    }
    {   // the pointer is confined to the window, or the window covers the screen: it cannot leave
        Quiet();
        g_confined = true;
        Moved(500, 0, g_t0 + 100);
        Report("confined_cannot_leave", !g_w.PointerLeft());
    }
    {   // tablets and virtual machines report positions
        RawMouse m;
        RAWMOUSE r = {};
        LONG dx, dy;
        r.lLastX = 5; r.lLastY = -7;
        bool ok = m.Step(r, { 1920, 1080 }, &dx, &dy) && dx == 5 && dy == -7;
        r.lLastX = r.lLastY = 0;
        ok = ok && m.Step(r, { 1920, 1080 }, &dx, &dy) && !dx && !dy;       // less than a count: its time matters
        r.usButtonFlags = RI_MOUSE_WHEEL;
        ok = ok && !m.Step(r, { 1920, 1080 }, &dx, &dy);                    // the wheel or a button is no movement
        r.usButtonFlags = 0;
        r.usFlags = MOUSE_MOVE_ABSOLUTE;
        r.lLastX = 700; r.lLastY = 400;
        ok = ok && !m.Step(r, { 1920, 1080 }, &dx, &dy);                    // the first position is no movement
        r.lLastX = 710;
        ok = ok && m.Step(r, { 1920, 1080 }, &dx, &dy) && dx == 10 && dy == 0 && !m.Step(r, { 1920, 1080 }, &dx, &dy);
        RawMouse v;
        r.usFlags = MOUSE_MOVE_ABSOLUTE | MOUSE_VIRTUAL_DESKTOP;
        r.lLastX = 0; r.lLastY = 65535;
        v.Step(r, { 1920, 1080 }, &dx, &dy);
        r.lLastX = 65535; r.lLastY = 0;
        ok = ok && v.Step(r, { 1920, 1080 }, &dx, &dy) && dx == 1920 && dy == -1080;
        Report("raw_reports_to_movement", ok);
    }
    {
        Quiet();
        g_inHistory = false;
        Moved(500, 0, g_t0 + 100);
        Report("unknown_position_is_pracx_own", !g_w.PointerLeft());
    }
    {   // the tick count wraps
        Quiet(0xFFFFFFF0u);
        const bool a = g_w.PointerLeft();
        Moved(100, 0, g_t0 + 40);
        Report("tick_wrap", !a && g_w.PointerLeft());
    }

    // ---- the two reports lined up ---------------------------------------------------------------------
    // A hand at work: bursts inside the window, a rest after each, the scroll check every 50 ms. Every third burst ends
    // outside, and a click stamps the resting pointer anew now and then.
    auto work = [](LONG off, unsigned seed, DWORD lag) {
        srand(seed);
        Quiet();
        g_rawOff = off;
        bool any = false;
        DWORD t = g_t0;
        for (int burst = 0; burst < 12; ++burst) {
            const int steps = 5 + rand() % 20;
            for (int k = 0; k < steps; ++k) { t += 8; Inside(rand() % 9 - 4, t, lag ? rand() % lag : 0); any = any || g_w.PointerLeft(); }
            const bool out = burst % 3 == 2;
            if (out) for (int k = 5 + rand() % 90; k > 0; --k) { t += 8; Moved(12, 0, t); }
            if (burst % 4 == 3) { t += 20 + rand() % 400; g_stamp = t; g_now = t; }
            for (int k = 2 + rand() % 10; k > 0; --k) { t += 50; g_now = t; const bool l = g_w.PointerLeft(); any = any || (l && !out); }
            if (out) { t += 8; Inside(-5, t); }
        }
        return any;
    };
    {
        bool ok = true, quiet = true;
        d[0] = 0;
        for (LONG off : { 0L, 5L, 64L, -2800L, 70000L })
            for (unsigned seed = 1; seed <= 20; ++seed) {
                quiet = !work(off, seed, 0) && quiet;
                LONG diff = -1, margin = -1;
                if (!g_w.offset.Get(g_now, &diff, &margin) || std::labs(diff - off) > Offset::kSame || margin > 4) { ok = false; sprintf(d, "off %ld seed %u: %ld +- %ld", off, seed, diff, margin); }
            }
        Report("offset_is_learned", ok, d);
        Report("never_left_while_inside", quiet);
    }
    {   // the ways out that end at once: caught on the first check after the movement could have been reported
        struct { const char* name; int n; LONG step; DWORD every, wait; } outs[] = {
            { "one jump 30 ms after", 1, 200, 30, 0 }, { "one jump 8 ms after", 1, 200, 8, 0 }, { "one small step", 1, kLeft, 8, 0 },
            { "100 ms flick", 3, 70, 8, 0 }, { "creep", 8, 2, 8, 0 }, { "1000 Hz flick", 12, 9, 1, 0 }, { "after a long rest", 1, 200, 5000, 0 } };
        bool ok = true;
        d[0] = 0;
        for (LONG off : { 0L, -2800L })
            for (const auto& o : outs) {
                work(off, 3, 0);
                DWORD t = g_now + 300;
                for (int k = 0; k < 12; ++k) { t += 8; Inside(20, t); }
                const bool before3 = g_w.PointerLeft();
                for (int k = 0; k < o.n; ++k) { t += o.every; Moved(o.step, 0, t); }
                const bool after3 = g_w.PointerLeft();
                if (before3 || !after3) { ok = false; sprintf(d, "%s (off %ld): %d %d", o.name, off, before3, after3); }
            }
        Report("fast_exits_are_caught", ok, d);
    }
    {   // raw input of the last movement trails by up to 15 ms (a busy machine): still that movement, not a new one
        bool any = false;
        for (unsigned seed = 1; seed <= 20; ++seed) {
            work(64, seed, 2);
            DWORD t = g_now + 300;
            for (int k = 0; k < 12; ++k) { t += 20; Inside(60, t, k == 11 ? seed % 16 : 0); }
            for (int k = 0; k < 10; ++k) { g_now += 7; any = any || g_w.PointerLeft(); }
        }
        Report("late_raw_input_is_not_leaving", !any);
    }
    {   // a movement the game is about to be told of
        work(5, 4, 0);
        const DWORD t = g_now + 500;
        g_motions.Add({ t - g_rawOff, t, 300, 0 });
        g_now = t + kArrive - 1;
        const bool a = g_w.PointerLeft();
        g_now = t + kArrive;
        Report("waits_for_the_report", !a && g_w.PointerLeft());
    }
    {   // too few agreeing rests, scattered ones, too long ago
        Offset o;
        LONG diff, margin;
        o.Add(7, 1000); o.Add(400, 1100); o.Add(7, 1200); o.Add(-90, 1300);
        bool ok2 = !o.Get(1400, &diff, &margin);
        o.Add(7, 1500);
        ok2 = ok2 && o.Get(1600, &diff, &margin) && diff == 7 && margin == Offset::kMargin;
        ok2 = ok2 && o.Get(1500 + 60000, &diff, &margin) && margin == Offset::kMargin + 6 && !o.Get(1500 + 200000, &diff, &margin);
        o.Add(6, 1600); o.Add(8, 1700);
        ok2 = ok2 && o.Get(1700, &diff, &margin) && diff == 8 && margin == Offset::kScattered;
        Offset apart;
        apart.Add(0, 1); apart.Add(5, 2); apart.Add(10, 3);
        ok2 = ok2 && !apart.Get(4, &diff, &margin);                              // 5 ms apart is not the same
        Offset aged;
        aged.Add(7, 1000); aged.Add(7, 1000); aged.Add(7, 1000); aged.Add(900, 61000);
        ok2 = ok2 && aged.Get(61000, &diff, &margin) && margin == Offset::kMargin + 6;      // of the number's own age
        Report("offset_needs_three_and_ages", ok2);
        // What 112 rests gave in a game on Proton 9 (the right number is 0): it must never be taken for more than it can be off.
        static const signed char seen[] = {
            0, 0, 0, -1, 10, 2, 2, -1, 10, 0, 6, 0, 7, 0, -1, 0, 4, 0, 0, -1, 0, -1, 11, 0, 2, 0, 1, 0,
            9, 0, 1, -1, 4, 0, 0, 0, 1, 0, 9, 0, 2, 0, 10, 0, 0, 0, 1, -1, 1, 0, 1, -1, 0, 0, 10, -1,
            5, 0, 5, 0, 1, -1, 5, 0, 4, 1, 1, 0, 10, -1, 0, 0, 0, 1, 1, 0, 6, 0, 8, 0, 0, 1, 0, 0,
            5, 0, 3, 0, 2, 0, 8, 0, 0, 0, 2, 0, 6, 0, 0, 0, 1, 0, 0, -1, 6, 1, 1, 4, 3, -1, 2, 1,
        };
        Offset real;
        ok2 = true;
        DWORD known = 0;
        for (DWORD k = 0; k < sizeof seen; ++k) {
            real.Add(seen[k], k * 500);
            if (real.Get(k * 500 + 400, &diff, &margin)) { ++known; ok2 = ok2 && std::labs(diff) <= margin && margin <= 20; }
        }
        Report("rests_recorded_on_proton_9", ok2 && known > sizeof seen * 3 / 4);
        Offset stepped;                                                        // eleven old ones, then five after a clock step
        for (DWORD k = 0; k < 16; ++k) stepped.Add(k < 11 ? 0 : -9, k);
        ok2 = stepped.Get(17, &diff, &margin) && diff == -9 && margin == Offset::kMargin;
        Offset upward;                                                         // the same upward: not a clock step
        for (DWORD k = 0; k < 16; ++k) upward.Add(k < 11 ? 0 : 9, k);
        ok2 = ok2 && upward.Get(17, &diff, &margin) && diff == 0;
        Report("old_number_gives_way_to_lower", ok2);
        Offset odd;                                                            // the last rest 40 ms short: the 20 ms rule is better
        for (DWORD k = 0; k < 8; ++k) odd.Add(0, k);
        odd.Add(-10, 8);
        ok2 = odd.Get(9, &diff, &margin) && diff == 0 && margin == 10 + Offset::kMargin;
        odd.Add(-40, 9);
        Report("unsure_falls_back", ok2 && !odd.Get(10, &diff, &margin));
    }
    {   // Wine sets its clock back by a few ms: at most the first rest may go wrong, and the new number is soon learned
        bool ok2 = true;
        d[0] = 0;
        for (LONG step : { 4L, 8L, 16L, 40L }) {
            work(0, 2, 0);
            for (int k = 0; k < 16; ++k) { g_now += 300; Inside(20, g_now); g_now += 60; g_w.PointerLeft(); }
            int wrong = 0;
            for (int rest = 0; rest < 20; ++rest) {
                DWORD t = g_now + 300;
                for (int k = 0; k < 15; ++k) { t += 8; Inside(20, t); g_stamp = t - step; g_w.PointerLeft(); }     // stops dead
                bool l = false;
                for (int k = 0; k < 8; ++k) { g_now += 20; l = g_w.PointerLeft() || l; }
                wrong += l;
            }
            LONG diff = 0, margin = 0;
            const bool got = g_w.offset.Get(g_now, &diff, &margin);
            if (wrong > 1 || !got || diff != -step || margin != Offset::kMargin) { ok2 = false; sprintf(d, "step %ld: %d wrong, %ld +- %ld", step, wrong, diff, margin); }
        }
        Report("clock_step_is_survived", ok2, d);
    }
    {   // Proton 9 stamps raw input when it arrives: the last few movements before a rest may arrive late together
        bool any = false;
        for (unsigned seed = 1; seed <= 20; ++seed) {
            work(64, seed, 3);
            DWORD t = g_now + 300;
            for (int k = 0; k < 40; ++k) { ++t; const DWORD lag = k >= 32 ? 4u : 0u; Inside(3, t, lag); }
            for (int k = 0; k < 10; ++k) { g_now += 7; any = any || g_w.PointerLeft(); }
        }
        // The same after rests without any scatter, and with one arrival time for all of the batch.
        for (DWORD lag : { 4u, 8u, 15u }) {
            Quiet();
            for (int k = 0; k < 16; ++k) { g_now += 300; Inside(20, g_now); g_now += 60; g_w.PointerLeft(); }
            const DWORD t = g_now + 300;
            for (DWORD k = 0; k < 40; ++k) Inside(3, t + k, k >= 32 ? 39 - k + lag : 0);
            for (int k = 0; k < 10; ++k) { g_now += 7; any = any || g_w.PointerLeft(); }
        }
        Report("late_batch_is_not_leaving", !any);
    }
    {   // an event the listener adds while the check runs has a later time than the check's
        work(0, 4, 0);
        const DWORD t = g_now + 500;
        Inside(1, t);
        g_now = t + 60;
        const bool a = g_w.PointerLeft();
        const DWORD n0 = g_w.offset.n;
        g_motions.Add({ g_now + 1, g_now + 1, 300, 0 });
        const bool b2 = g_w.PointerLeft();
        g_w.compared = false;
        g_w.PointerLeft();
        Report("event_during_the_check", !a && !b2 && g_w.offset.n == n0);
    }
    {   // no comparison while the mouse still moves; a tiny movement is not leaving; confining the pointer forgets
        work(0, 5, 0);
        DWORD t = g_now + 300;
        Inside(1, t);
        const DWORD n0 = g_w.offset.n;
        g_now = t + Watch::kRest - 1;
        g_w.PointerLeft();
        bool ok2 = g_w.offset.n == n0 && Watch::kRest >= 40;
        g_now = t + Watch::kRest;
        g_w.PointerLeft();
        ok2 = ok2 && g_w.offset.n == n0 + 1;
        Report("compares_only_at_rest", ok2);
        t += 200;
        Moved(kLeft - 1, 0, t);
        const bool a = g_w.PointerLeft();
        Moved(1, 0, t + 20);
        const bool b2 = g_w.PointerLeft();
        g_confined = true;
        const bool c = g_w.PointerLeft();
        Report("tiny_movement_is_not_leaving", !a && b2 && !c && !g_w.left && !g_w.known && kLeft >= 16);
    }

    // ---- when was the pointer last reported? ---------------------------------------------------------
    {   // stamps run `off` ms away from the tick count; reports are read 2..60 ms after the fact
        const LONG offs[] = { 0, 350, -5000, 100000 };
        const DWORD lag[] = { 2, 60, 17, 33, 60 };
        bool ok = true;
        for (LONG off : offs) {
            ToldClock c;
            DWORD t = 50000;
            ok = ok && c.When(t + off, t + 40) == t + 40;                   // one report: "now"
            for (int i = 0; i < 40; ++i) {
                t += 70;
                const DWORD got = c.When(t + off, t + lag[i % 5]);
                ok = ok && static_cast<LONG>(got - t) >= 0 && got - t <= lag[i % 5] && (i < 5 || got - t == 2);
            }
        }
        Report("told_clock_never_early", ok);
    }
    {   // a bound older than half a second is dropped (clocks may drift)
        ToldClock c;
        c.When(1000 + 500, 1000);
        Report("told_clock_forgets", c.When(1510, 1520) == 1520);
    }

    // ---- Wine or Windows? ---------------------------------------------------------------------------
    HMODULE ntdll = GetModuleHandleA("ntdll.dll");
    Report("windows_is_not_wine", !IsWine(ntdll) && !IsWine(nullptr));
    Report("hidden_wine_by_registry", IsWine(ntdll, "Software\\Microsoft") && !IsWine(ntdll, "Software\\No such key here"));

    {   // Now() counts single milliseconds
        const DWORD t0 = Now(), g0 = GetTickCount();
        int steps = 0;
        for (DWORD last = t0; last - t0 < 60; ) { const DWORD t = Now(); if (t != last) { ++steps; last = t; } }
        const DWORD el = GetTickCount() - g0;
        sprintf(d, "%d steps, tick count says %lu", steps, el);
        Report("clock_is_fine_grained", steps >= 20 && el >= 30 && el < 2000, d);
    }

    // ---- the real "nowhere to go" --------------------------------------------------------------------
    const int left = GetSystemMetrics(SM_XVIRTUALSCREEN), top = GetSystemMetrics(SM_YVIRTUALSCREEN);
    Report("blocked_off_every_monitor", Blocked({ left - 1, top }) && Blocked({ left, top - 1 }) &&
                                            Blocked({ left + GetSystemMetrics(SM_CXVIRTUALSCREEN), top }));
    return 0;
}
