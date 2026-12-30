// edgescroll_core.h -- keeps PRACX's edge scroll from running on by itself under Wine / Proton (longevity-vaccine #15;
// the first fix is matikij's, pull request 16). Header-only so work\tests\edgescroll_selftest.cpp runs the shipped code.
//
// PRACXCheckScroll scrolls in a loop that ends with
//   0x055C6  call PRACXGetCursorPos (+0x06490) ; test eax, eax ; jne loop     `while (fScrolled && GetCursorPos(&p))`
// and never touches the message queue. Under Proton (X11) GetCursorPos only knows what the driver has reported, and the
// driver reports only when the thread asks for its events. Three things follow, all handled in PumpGetCursorPos:
//   * No event is ever processed, so the pointer stays at the edge and the game freezes. The loop's call is redirected
//     here and asks for them.
//   * PeekMessage alone is not enough on Proton 9: with a message already waiting (the pointer moved while scrolling)
//     it returns that message and looks at the driver's events only every 200th call, so the map ran on for up to a
//     second. MsgWaitForMultipleObjects processes them on every call, on Proton 9, 10 and 11.
//   * In a window, the driver says nothing once the pointer is outside it, so the last position, at the edge, stands and
//     the map scrolls until the pointer returns. Raw input still reports the mouse's movement there: movement after the
//     last position the game was told of means the pointer has left (Offset lines the two up). Both of
//     PRACXCheckScroll's GetCursorPos calls then answer FALSE, as they do on Windows for a pointer outside the window.
//     (XWayland sends no raw movement either once the pointer is over a Wayland window: there this part does nothing.)
// On Windows none of this is installed.
#pragma once

#include <windows.h>
#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <cstring>

namespace edgescroll {

constexpr uintptr_t kPx_LoopCursorCall = 0x055C6;        // call PRACXGetCursorPos (rel32, not relocated)
constexpr uintptr_t kPx_GetCursorPos   = 0x06490;        // BOOL WINAPI PRACXGetCursorPos(POINT*)
constexpr uintptr_t kPx_FirstCursorCall = 0x0512B;       // the same call before the loop; test eax, eax
constexpr uintptr_t kPx_WindowedRead   = 0x064A3;        // movzx ecx, byte ptr [m_fWindowed]
constexpr uintptr_t kPx_WindowedFlag   = 0x4809C;        // bool m_fWindowed

const BYTE kCleanLoopCall[7]     = { 0xE8, 0xC5, 0x0E, 0x00, 0x00, 0x85, 0xC0 };   // call +0x06490; test eax, eax
const BYTE kCleanFirstCall[7]    = { 0xE8, 0x60, 0x13, 0x00, 0x00, 0x85, 0xC0 };   // call +0x06490; test eax, eax
const BYTE kCleanWindowedRead[3] = { 0x0F, 0xB6, 0x0D };                           // the operand is checked live

using FGetCursorPos = BOOL(WINAPI*)(POINT*);

// Can the pointer not go there? No monitor, or it is confined (ClipCursor).
inline bool Blocked(POINT p)
{
    RECT clip;
    return !MonitorFromPoint(p, MONITOR_DEFAULTTONULL) || (GetClipCursor(&clip) && !PtInRect(&clip, p));
}

// Is the pointer confined to the game's window (scaled Fullscreen's ClipCursor), or does the window cover the whole screen?
// Then it cannot leave. PRACX's "windowed" flag is on in Borderless and scaled Fullscreen too.
inline bool CannotLeave()
{
    RECT clip, wnd;
    HWND game = GetActiveWindow();                       // this thread's; null while another program has the focus
    return game && GetClipCursor(&clip) && GetWindowRect(game, &wnd) && clip.left >= wnd.left && clip.top >= wnd.top &&
           clip.right <= wnd.right && clip.bottom <= wnd.bottom;
}

// Milliseconds, not GetTickCount: Wine's moves only every 16 ms.
inline DWORD Now()
{
    LARGE_INTEGER f, c;
    QueryPerformanceFrequency(&f);
    QueryPerformanceCounter(&c);
    return static_cast<DWORD>(c.QuadPart / f.QuadPart * 1000 + c.QuadPart % f.QuadPart * 1000 / f.QuadPart);
}

// Processes the driver's events; never waits, takes no message.
inline void ProcessDriverEvents() { MsgWaitForMultipleObjects(0, nullptr, FALSE, 0, QS_ALLINPUT); }

inline void Listen();

// The system calls, replaceable so the self-test needs neither the real pointer nor the real mouse.
struct Api {
    BOOL (WINAPI* cursor)(POINT*) = GetCursorPos;
    int (WINAPI* history)(UINT, LPMOUSEMOVEPOINT, LPMOUSEMOVEPOINT, int, DWORD) = GetMouseMovePointsEx;
    DWORD (*now)() = Now;
    bool (*blocked)(POINT) = Blocked;
    bool (*cannotLeave)() = CannotLeave;
    void (*events)() = ProcessDriverEvents;
    void (*listen)() = Listen;
};
inline Api g_api;

inline FGetCursorPos g_getCursorPos = nullptr;
inline void (*g_listenFailed)() = nullptr;               // told once if the mouse cannot be listened to
inline const volatile BYTE* g_windowed = nullptr;        // null: the windowed part is not installed

// One raw mouse movement: its own time stamp, when it reached us, how far.
struct Motion { DWORD stamp, seen; LONG dx, dy; };
constexpr DWORD kMotions = 512;                          // half a second of a 1000 Hz mouse
constexpr DWORD kArrive  = 10;                           // ms for the game's own report of a movement to arrive
constexpr LONG  kLeft    = 16;                           // counts; a slow mouse may move a few without moving the pointer
// While Offset has not learned enough:
constexpr DWORD kSettle  = 20;                           // ms by which raw input may trail the pointer's own report
constexpr LONG  kLeftUnsure = 40;                        // counts

struct Motions {
    SRWLOCK lock = SRWLOCK_INIT;
    Motion m[kMotions] = {};
    DWORD n = 0;                                         // recorded so far
    void Add(const Motion& x)
    {
        AcquireSRWLockExclusive(&lock);
        m[n++ % kMotions] = x;
        ReleaseSRWLockExclusive(&lock);
    }
};
inline Motions g_motions;

// The newest raw movement. False: none yet.
inline bool Newest(Motions& motions, Motion* m)
{
    AcquireSRWLockShared(&motions.lock);
    const bool any = motions.n != 0;
    if (any) *m = motions.m[(motions.n - 1) % kMotions];
    ReleaseSRWLockShared(&motions.lock);
    return any;
}

// The report's time stamp less the raw movement's, for one and the same movement. Different Wine processes make the two, so
// they are a fixed but unknown amount apart. Each time the mouse rests, the newest of each is compared. With the pointer in
// the window that is one movement and the difference is the wanted one; outside, or after a click, it is some other number.
// So: the number that keeps coming back.
struct Offset {
    static constexpr LONG  kSame = 2;                    // ms by which equal ones may differ
    static constexpr DWORD kNeeded = 3;
    static constexpr LONG  kMargin = 3, kScattered = 7, kMaxMargin = 20;   // 7: still under the 8 ms between a mouse's reports
    static constexpr LONG  kStep = 60;                   // Wine moves its clock back for good when an event seems to come from the future
    static constexpr DWORD kRecent = 4;                  // rests
    static constexpr DWORD kDrift = 10000;               // the clocks may drift: 1 ms more margin per 10 s of age
    struct Sample { DWORD at; LONG diff; } r[16] = {};
    DWORD n = 0;
    void Add(LONG diff, DWORD now) { r[n++ % 16] = { now, diff }; }
    const Sample& Back(DWORD i) const { return r[(n - i) % 16]; }        // 1: the newest
    DWORD Agree(LONG diff, LONG* spread) const
    {
        LONG lo = diff, hi = diff;
        DWORD same = 0;
        for (DWORD k = 0; k < (std::min)(n, DWORD(16)); ++k) {
            if (std::labs(r[k].diff - diff) > kSame) continue;
            ++same;
            lo = (std::min)(lo, r[k].diff);
            hi = (std::max)(hi, r[k].diff);
        }
        *spread = hi - lo;
        return same;
    }
    bool Get(DWORD now, LONG* diff, LONG* margin) const
    {
        const DWORD have = (std::min)(n, DWORD(16));
        DWORD most = 0, best = 0;
        LONG spread;
        for (DWORD i = 1; i <= have; ++i)                // newest first; it wins a tie
            if (const DWORD same = Agree(Back(i).diff, &spread); same >= kNeeded && same > most) { most = same; best = i; }
        if (!best) return false;
        // A clock step leaves an old number in the majority that no longer comes up: then the newest lower one. Never a higher
        // one: on Proton 9 many a rest after a scroll is up to 11 ms too high, and such a number would mean "left" falsely.
        bool current = false;
        for (DWORD i = 1; i <= (std::min)(have, kRecent); ++i) current = current || std::labs(Back(i).diff - Back(best).diff) <= kSame;
        for (DWORD i = 1; !current && i <= kRecent; ++i)
            if (Back(i).diff < Back(best).diff && Agree(Back(i).diff, &spread) >= kNeeded) { best = i; current = true; }
        *diff = Back(best).diff;
        Agree(*diff, &spread);
        *margin = (std::min)(kMargin + 2 * spread, kScattered) + static_cast<LONG>((now - Back(best).at) / kDrift);
        // The last rest was a little short of it: that may have been such a step. Until that is settled, allow for it.
        const LONG shortBy = *diff - Back(1).diff;
        if (shortBy > kSame && shortBy <= kStep) *margin = (std::max)(*margin, shortBy + kMargin);
        return *margin <= kMaxMargin;                    // no better than kSettle: that rule then
    }
};

// Did the mouse move on after the movement the game was last told of? `own`: that movement's raw time stamp, give or take
// `margin`; without it (margin < 0) `told` is when it happened, roughly.
// The sum is held where the pointer would be: against the end of the screen, pushing outward goes nowhere, and small
// movements in and out must not add up on one side.
inline bool HasLeft(Motions& motions, DWORD own, LONG margin, DWORD told, DWORD now, const POINT& at)
{
    const bool noLeft = g_api.blocked({ at.x - 1, at.y }), noRight = g_api.blocked({ at.x + 1, at.y });
    const bool noUp = g_api.blocked({ at.x, at.y - 1 }), noDown = g_api.blocked({ at.x, at.y + 1 });
    const LONG left = margin >= 0 ? kLeft : kLeftUnsure;
    bool found = margin < 0;                             // the told movement itself; if it is late, the first one after its time
    LONG x = 0, y = 0;
    AcquireSRWLockShared(&motions.lock);
    for (DWORD i = motions.n - (std::min)(motions.n, kMotions); i != motions.n; ++i) {       // oldest first
        const Motion& m = motions.m[i % kMotions];
        if (margin < 0) {
            if (static_cast<LONG>(m.seen - told) <= static_cast<LONG>(kSettle)) continue;
        } else {
            const LONG after = static_cast<LONG>(m.stamp - own);
            if (after < -margin) continue;
            if (!found && after > margin) own = m.stamp;     // late, and what arrived with it is no newer
            if (after <= margin || !found) { found = true; continue; }
        }
        if (static_cast<LONG>(now - m.seen) < static_cast<LONG>(kArrive)) break;     // the game may be about to be told
        x += m.dx;
        y += m.dy;
        if ((noLeft && x < 0) || (noRight && x > 0)) x = 0;
        if ((noUp && y < 0) || (noDown && y > 0)) y = 0;
    }
    ReleaseSRWLockShared(&motions.lock);
    return std::labs(x) >= left || std::labs(y) >= left;
}

// Wine's ntdll exports wine_get_version; Windows' never does. Wine builds can hide it (HideWineExports), but every Wine
// prefix also has HKLM\Software\Wine, which Windows never has (work\scripts\wine_ddraw.py uses the same two signs).
inline bool IsWine(HMODULE ntdll, const char* key = "Software\\Wine")
{
    if (ntdll && GetProcAddress(ntdll, "wine_get_version")) return true;
    const REGSAM views[] = { KEY_WOW64_64KEY, KEY_WOW64_32KEY };
    for (REGSAM view : views) {
        HKEY h;
        if (RegOpenKeyExA(HKEY_LOCAL_MACHINE, key, 0, KEY_QUERY_VALUE | view, &h) == ERROR_SUCCESS) {
            RegCloseKey(h);
            return true;
        }
    }
    return false;
}

// When was the pointer really at the position the game was last told of? The report's time stamp is in milliseconds but off
// from Now() by a fixed, unknown amount. The report we got soonest after its stamp, within the last half second, bounds
// that amount: the answer is never too early, and late by as much as that report was. With one report only it is "now"
// (movement out of the window during a long redraw then goes unnoticed until the mouse moves on). Used until Offset knows.
struct ToldClock {
    static constexpr DWORD kWindow = 500;
    struct { DWORD at; LONG late; } r[32] = {};
    DWORD n = 0;
    DWORD When(DWORD stamp, DWORD now)
    {
        r[n++ % 32] = { now, static_cast<LONG>(stamp - now) };
        LONG late = static_cast<LONG>(stamp - now);
        for (DWORD i = 0; i < (std::min)(n, DWORD(32)); ++i)
            if (now - r[i].at <= kWindow) late = (std::max)(late, r[i].late);
        return stamp - late;
    }
};

// Is the pointer outside the window without the game having been told? Once it is, it stays so until the game is told
// of a new movement (the pointer came back). Called after the driver's events were processed.
struct Watch {
    static constexpr DWORD kRest = 40;                   // ms without movement: the newest movement has reached both sides
    ToldClock clock;
    Offset offset;
    DWORD stamp = 0, told = 0;
    bool known = false, left = false, compared = false;
    bool PointerLeft()
    {
        MOUSEMOVEPOINT in = {}, last = {};
        POINT at;
        if (!g_api.cursor(&at) || g_api.cannotLeave()) return known = left = false;
        in.x = at.x;
        in.y = at.y;
        if (g_api.history(sizeof in, &in, &last, 1, GMMP_USE_DISPLAY_POINTS) != 1) return known = left = false;
        const DWORD now = g_api.now();
        if (!known || stamp != last.time) {
            known = true;
            left = compared = false;
            stamp = last.time;
            told = clock.When(stamp, now);
        }
        LONG diff = 0, margin = -1;
        if (!offset.Get(now, &diff, &margin)) margin = -1;
        left = left || HasLeft(g_motions, stamp - diff, margin, told, now, at);
        Motion m;
        if (!compared && Newest(g_motions, &m) && static_cast<LONG>(now - m.seen) >= static_cast<LONG>(kRest)) {
            compared = true;                             // once per rest
            offset.Add(static_cast<LONG>(stamp - m.stamp), now);
        }
        return left;
    }
};
inline Watch g_watch;

// One raw report as movement. Absolute positions (a tablet, a virtual machine's mouse) become the step since the last one.
struct RawMouse {
    LONG x = 0, y = 0;
    bool known = false;
    bool Step(const RAWMOUSE& r, SIZE screen, LONG* dx, LONG* dy)
    {
        *dx = r.lLastX;
        *dy = r.lLastY;
        if (r.usFlags & MOUSE_MOVE_ABSOLUTE) {
            *dx = known ? r.lLastX - x : 0;
            *dy = known ? r.lLastY - y : 0;
            x = r.lLastX;
            y = r.lLastY;
            known = true;
            if (r.usFlags & MOUSE_VIRTUAL_DESKTOP) {     // 0..65535 over the whole screen
                *dx = MulDiv(*dx, screen.cx, 65535);
                *dy = MulDiv(*dy, screen.cy, 65535);
            }
        }
        // A movement too small for a whole count still moves the pointer sometimes, and the game is told: keep its time.
        return *dx || *dy || !((r.usFlags & MOUSE_MOVE_ABSOLUTE) || r.usButtonFlags);
    }
};

inline LRESULT CALLBACK SinkProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp)
{
    if (msg == WM_INPUT) {
        static RawMouse s_mouse;
        RAWINPUT r;
        UINT size = sizeof r;
        LONG dx, dy;
        if (GetRawInputData(reinterpret_cast<HRAWINPUT>(lp), RID_INPUT, &r, &size, sizeof(RAWINPUTHEADER)) != UINT(-1) &&
            r.header.dwType == RIM_TYPEMOUSE &&
            s_mouse.Step(r.data.mouse, { GetSystemMetrics(SM_CXVIRTUALSCREEN), GetSystemMetrics(SM_CYVIRTUALSCREEN) }, &dx, &dy))
            g_motions.Add({ static_cast<DWORD>(GetMessageTime()), Now(), dx, dy });
    }
    return DefWindowProcA(hwnd, msg, wp, lp);
}

// Listens to the mouse's movement on a thread of its own, so none of it passes through the game's message queue.
inline DWORD WINAPI SinkThread(void*)
{
    WNDCLASSA wc = {};
    wc.lpfnWndProc = SinkProc;
    wc.hInstance = GetModuleHandleA(nullptr);
    wc.lpszClassName = "LongevityEdgeScroll";
    RegisterClassA(&wc);
    HWND hwnd = CreateWindowExA(0, wc.lpszClassName, "", 0, 0, 0, 0, 0, HWND_MESSAGE, nullptr, wc.hInstance, nullptr);
    const RAWINPUTDEVICE mouse = { 1, 2, RIDEV_INPUTSINK, hwnd };
    if (!hwnd || !RegisterRawInputDevices(&mouse, 1, sizeof mouse)) {
        if (g_listenFailed) g_listenFailed();
        return 1;
    }
    MSG m;
    while (GetMessageA(&m, nullptr, 0, 0) > 0) DispatchMessageA(&m);
    return 0;
}

inline void Listen()
{
    if (HANDLE t = CreateThread(nullptr, 0, SinkThread, nullptr, 0, nullptr)) CloseHandle(t);
    else if (g_listenFailed) g_listenFailed();
}

inline bool Windowed() { return g_windowed && *g_windowed; }

// The loop's call.
inline BOOL WINAPI PumpGetCursorPos(POINT* p)
{
    g_api.events();
    MSG m;
    PeekMessageA(&m, nullptr, 0, 0, PM_NOREMOVE);
    const BOOL inside = g_getCursorPos(p);
    return inside && !(Windowed() && g_watch.PointerLeft());
}

// The call before the loop: PRACX's own, except in a window.
inline BOOL WINAPI FirstGetCursorPos(POINT* p)
{
    if (!Windowed()) return g_getCursorPos(p);
    static bool s_listening = false;
    if (!s_listening) {
        s_listening = true;
        g_api.listen();
    }
    g_api.events();
    const BOOL inside = g_getCursorPos(p);
    return inside && !g_watch.PointerLeft();
}

inline bool WriteCall(BYTE* px, uintptr_t site, const void* target)
{
    BYTE* p = px + site + 1;
    const int32_t rel = static_cast<int32_t>(reinterpret_cast<uintptr_t>(target) - reinterpret_cast<uintptr_t>(p + 4));
    DWORD old;
    if (!VirtualProtect(p, 4, PAGE_EXECUTE_READWRITE, &old)) return false;
    memcpy(p, &rel, 4);
    VirtualProtect(p, 4, old, &old);
    FlushInstructionCache(GetCurrentProcess(), p - 1, 5);
    return true;
}

enum Result { kDone, kNoWindowed, kBytes, kProtect };     // kNoWindowed: the freeze is fixed, the windowed part is not in

// px = prax.dll's base. Checks every site before writing any.
inline Result Install(BYTE* px)
{
    if (memcmp(px + kPx_LoopCursorCall, kCleanLoopCall, sizeof kCleanLoopCall) != 0) return kBytes;
    uint32_t flag;
    memcpy(&flag, px + kPx_WindowedRead + sizeof kCleanWindowedRead, 4);
    const bool windowed = memcmp(px + kPx_FirstCursorCall, kCleanFirstCall, sizeof kCleanFirstCall) == 0 &&
                          memcmp(px + kPx_WindowedRead, kCleanWindowedRead, sizeof kCleanWindowedRead) == 0 &&
                          flag == reinterpret_cast<uint32_t>(px + kPx_WindowedFlag);
    g_getCursorPos = reinterpret_cast<FGetCursorPos>(px + kPx_GetCursorPos);
    if (!WriteCall(px, kPx_LoopCursorCall, reinterpret_cast<const void*>(&PumpGetCursorPos))) return kProtect;
    if (!windowed || !WriteCall(px, kPx_FirstCursorCall, reinterpret_cast<const void*>(&FirstGetCursorPos))) return kNoWindowed;
    g_windowed = px + kPx_WindowedFlag;
    return kDone;
}

} // namespace edgescroll
