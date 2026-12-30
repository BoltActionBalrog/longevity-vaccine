// Executed check of src\uimod\src\aivisstats_core.h (tests\test_aivis_stats.py builds and runs it). No engine, no
// Windows API: the counters, the turn roll, the queue and the line format, driven by a script on stdin, through the
// same entry points aivis.cpp calls (Stat -> Count; AiVisStatsPoll -> Poll; AiVisStatsGameEnd -> Teardown;
// AiVisOnGameStart -> Restart / Resume).
//
//   count <turn> <faction> <kind>    one changed answer
//   poll <turn>                      the message-hook poll in a running game
//   halt                             the poll at the main menu (GameHalted set)
//   end                              a desktop teardown (AiVisStatsGameEnd)
//   end_unarmed                      ... when no desktop_init would reach AiVisOnGameStart (no seal)
//   start                            a desktop_init that is a game start or load (AiVisOnGameStart: Restart)
//   resume                           a desktop_init inside the same game (AiVisOnGameStart's excluded calls: Resume)
//   state <s>                        what InForceState answers from now on
//   humans <mask>                    the human-faction mask from now on
//   pillage_off <0|1>                whether the counter-battery watch counts from now on (Pack bit 16)
//   flush                            the writing: every queued turn as lines ("LINE <text>")
//   dump                             "turn=<t> n=<queued> dropped=<d> stateCalls=<k>"
#include "../../src/uimod/src/aivisstats_core.h"

#include <cstdio>
#include <cstring>
#include <string>

using namespace aivisstats;

namespace {
int g_state = kInForce;
unsigned g_humans = 0x02;   // faction 1 is the human
int g_stateCalls = 0;
bool g_pillageOff = false;
unsigned OpenNow() { ++g_stateCalls; return Pack(g_state, g_humans, g_pillageOff); }
unsigned StateNow() { return Pack(g_state, 0, g_pillageOff); }
}

int main()
{
    Stats st;
    char line[256];
    while (std::fgets(line, sizeof line, stdin)) {
        char cmd[32] = {};
        int a = 0, b = 0, c = 0;
        if (std::sscanf(line, "%31s %d %d %d", cmd, &a, &b, &c) < 1) continue;
        const std::string k = cmd;
        if (k == "count") {
            st.Count(a, b, c, OpenNow);
        } else if (k == "poll") {
            st.Poll(a, false, OpenNow, StateNow);
        } else if (k == "halt") {
            st.Poll(a, true, OpenNow, StateNow);
        } else if (k == "end") {
            st.Teardown(true);
        } else if (k == "end_unarmed") {
            st.Teardown(false);
        } else if (k == "start") {
            st.Restart();
        } else if (k == "resume") {
            st.Resume();
        } else if (k == "state") {
            g_state = a;
        } else if (k == "humans") {
            g_humans = static_cast<unsigned>(a);
        } else if (k == "pillage_off") {
            g_pillageOff = a != 0;
        } else if (k == "flush") {
            Turn t;
            while (st.Pop(&t))
                Format(t, [](const char* s) { std::string x(s); if (!x.empty() && x.back() == '\n') x.pop_back();
                                              std::printf("LINE %s\n", x.c_str()); });
        } else if (k == "dump") {
            std::printf("turn=%d n=%d dropped=%d stateCalls=%d\n", st.turn == INT_MIN ? -999 : st.turn, st.n, st.dropped,
                        g_stateCalls);
        } else {
            std::printf("BAD %s", line);
            return 7;
        }
    }
    return 0;
}
