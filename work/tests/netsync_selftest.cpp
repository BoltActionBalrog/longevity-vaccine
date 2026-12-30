// Executed check of src\uimod\src\netsync_core.h (tests\test_netsync.py builds and runs it). No engine, no Windows
// API: the fingerprint over a unit array, a map and the bases, and every line format, driven by a script on stdin.
//
//   units <n> / tiles <n> / bases <n>   n zeroed units / map squares / bases
//   rand <seed>                       fill all three with pseudo-random bytes (an LCG the test repeats in Python)
//   vb|tb|bb <i> <offset> <byte>      poke one unit / map / base byte
//   hex                               "UNITS <hex>", "TILES <hex>", "BASES <hex>": the buffers, for an independent hash
//   print <turn> <full 0|1> <point...>  the fingerprint line (point = the rest of the line)
//   cmp <turn> <f> <42 hex words>     the compare line (mine x21, theirs x21) and "DIFFERS=0/1"
//   sum <turn> <21 hex words>         the engine checksum line
//   unit <turn> <id>                  the dump line of unit <id>, as Snap reads it
//   synch <type>                      SynchName
//   outcome <skip> <game>             BombardOutcome (skip: -1 or a kind; 11/12/13 = hidden_ai/hidden_human/ineligible)
//   passed <skip>                     BombardPassOutcome (Thinker's scan: no game answer; 19/20/21 = its passed_* kinds)
//   ignored <mask> <thinker> <half> <bombAi> <duel>   IgnoredHostArtyBits ("NONE" when nothing is ignored)
//   tally <show 0|1> <body...>        add an event to one Tally; "TALLY n shown digest" after each
#include "../../src/uimod/src/netsync_core.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

using namespace netsync;

int main()
{
    std::vector<uint8_t> vehs, tiles, bases;
    int n = 0, nt = 0, nb = 0;
    Tally tally;
    char line[4096];
    while (std::fgets(line, sizeof line, stdin)) {
        char cmd[32] = {};
        if (std::sscanf(line, "%31s", cmd) < 1) continue;
        const std::string k = cmd;
        const char* rest = line + strlen(cmd);
        if (k == "units") {
            n = std::atoi(rest);
            vehs.assign(static_cast<size_t>(n) * kVehSize, 0);
        } else if (k == "tiles") {
            nt = std::atoi(rest);
            tiles.assign(static_cast<size_t>(nt) * kMapSize, 0);
        } else if (k == "bases") {
            nb = std::atoi(rest);
            bases.assign(static_cast<size_t>(nb) * kBaseSize, 0);
        } else if (k == "rand") {
            uint32_t x = static_cast<uint32_t>(std::strtoul(rest, nullptr, 10));
            for (auto* buf : { &vehs, &tiles, &bases })
                for (auto& b : *buf) { x = x * 1103515245u + 12345u; b = static_cast<uint8_t>(x >> 16); }
        } else if (k == "vb" || k == "tb" || k == "bb") {
            int i = 0, off = 0, b = 0;
            std::sscanf(rest, "%d %d %d", &i, &off, &b);
            auto& buf = k == "vb" ? vehs : k == "tb" ? tiles : bases;
            const int size = k == "vb" ? kVehSize : k == "tb" ? kMapSize : kBaseSize;
            buf[static_cast<size_t>(i) * size + off] = static_cast<uint8_t>(b);
        } else if (k == "hex") {
            const char* names[3] = { "UNITS", "TILES", "BASES" };
            const std::vector<uint8_t>* bufs[3] = { &vehs, &tiles, &bases };
            for (int j = 0; j < 3; ++j) {
                std::printf("%s ", names[j]);
                for (uint8_t b : *bufs[j]) std::printf("%02X", b);
                std::printf("\n");
            }
        } else if (k == "print") {
            int turn = 0, full = 0, used = 0;
            std::sscanf(rest, "%d %d %n", &turn, &full, &used);
            std::string point = rest + used;
            while (!point.empty() && (point.back() == '\n' || point.back() == '\r')) point.pop_back();
            Print p;
            Take(vehs.empty() ? nullptr : vehs.data(), n, full != 0, tiles.empty() ? nullptr : tiles.data(), nt,
                 bases.empty() ? nullptr : bases.data(), nb, &p);
            char s[800];
            FormatPrint(s, sizeof s, turn, point.c_str(), p);
            std::fputs(s, stdout);
        } else if (k == "cmp" || k == "sum") {
            const char* p = rest;
            char* end = nullptr;
            const int turn = static_cast<int>(std::strtol(p, &end, 10)); p = end;
            int f = 0;
            if (k == "cmp") { f = static_cast<int>(std::strtol(p, &end, 10)); p = end; }
            uint32_t w[42] = {};
            const int words = k == "cmp" ? 42 : 21;
            for (int i = 0; i < words; ++i) { w[i] = static_cast<uint32_t>(std::strtoul(p, &end, 16)); p = end; }
            char s[1400];
            if (k == "cmp") {
                const bool d = FormatCompare(s, sizeof s, turn, f, w, w + 21);
                std::fputs(s, stdout);
                std::printf("DIFFERS=%d\n", d ? 1 : 0);
            } else {
                FormatChecksum(s, sizeof s, turn, w);
                std::fputs(s, stdout);
            }
        } else if (k == "unit") {
            int turn = 0, id = 0;
            std::sscanf(rest, "%d %d", &turn, &id);
            Unit u;
            Snap(vehs.data() + static_cast<size_t>(id) * kVehSize, &u);
            char s[400];
            FormatUnit(s, sizeof s, turn, id, u);
            std::fputs(s, stdout);
        } else if (k == "synch") {
            std::printf("%s\n", SynchName(std::atoi(rest)));
        } else if (k == "outcome") {
            int skip = 0, game = 0;
            std::sscanf(rest, "%d %d", &skip, &game);
            std::printf("%s\n", BombardOutcome(skip, game, 11, 12, 13));
        } else if (k == "passed") {
            int skip = 0;
            std::sscanf(rest, "%d", &skip);
            std::printf("%s\n", BombardPassOutcome(skip, 19, 20, 21));
        } else if (k == "ignored") {
            unsigned mask = 0;
            int th = 0, ha = 0, bo = 0, du = 0;
            std::sscanf(rest, "%x %d %d %d %d", &mask, &th, &ha, &bo, &du);
            char s[400];
            std::fputs(IgnoredHostArtyBits(s, sizeof s, mask, th != 0, ha != 0, bo != 0, du != 0) ? s : "NONE\n", stdout);
        } else if (k == "tally") {
            int show = 0, used = 0;
            std::sscanf(rest, "%d %n", &show, &used);
            std::string body = rest + used;
            while (!body.empty() && (body.back() == '\n' || body.back() == '\r')) body.pop_back();
            tally.Add(body.c_str(), show != 0);
            std::printf("TALLY %d %d %08X\n", tally.n, tally.shown, tally.digest);
        } else {
            std::printf("BAD %s", line);
            return 7;
        }
    }
    return 0;
}
