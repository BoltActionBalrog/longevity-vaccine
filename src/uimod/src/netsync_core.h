// The network game's sync diagnostics, the part with no engine and no Windows API (netsync.cpp hooks the game and
// writes the lines; work\tests\netsync_selftest.cpp drives this header; work\scripts\compare_net_logs.py reads the
// lines of two machines and diffs them).
//
// Why (owner 2026-11-27, IN-GAME-CHECKS-5.6.md section 10): a network game must be shown to stay in step on every
// machine with the cloak filter on -- above all the option-B assumption that every machine marks a hidden attacker as
// seen by its defender (Thinker 5.6 veh_combat.cpp:1711), so the AI's bombard scan decides the same everywhere. The
// engine's own check cannot show it: its per-turn checksum (NetDaemon_game_checksum, 0x52F8E0) is an 8-bit XOR per
// faction over a unit's position, unit, owner, damage, morale, moves and home base, and reads no seen bit at all.
//
// A fingerprint is a set of FNV-1a hashes of the state the replicated game must agree on, split so that a difference
// names its owner and its kind:
//   units[o]   every field below of the units faction o owns (o = 0..7)
//   parts      the same over all units, by group: pos (id, owner, unit, x, y, damage, morale, moves, home base),
//              state (id, state word less kStateLocal, flags word -- veh_action.cpp:3275's VSTATE_UNK_8 included),
//              order (id, order, //              its four waypoints, waypoint count, patrol point, movement_turns (terraform progress), order_auto_type)
//   vis[f]     which units faction f sees (the ids whose VEH visibility bit f is set)
// and, at the FULL points only (start, checksum, end: a walk of the whole map costs more than a unit walk):
//   map[f]     which tiles faction f has seen (MAP visibility bit f)
//   items[f]   what faction f remembers of each tile (MAP visible_items[f - 1], f = 1..7)
//   bases[f]   which bases faction f has seen (BASE visibility bit f)
// Some of these differ between machines BY THE BASE GAME'S DESIGN, and compare_net_logs.py reports them apart: a human
// faction's own view (a human's bump discovery and synch_bit, 0x591E50, write only the moving player's machine).
// Left out on purpose (local display or bookkeeping): the rotate angle, the iteration count, the status icon, the
// probe fields, year_end_lurking and the stack links (their order is not part of the game state the rules read).
// Also left out: state bit kStateLocal (0x4000000, Thinker's VSTATE_WORKING). The machine whose player activates a unit
// sets it there alone (the main window's wait for input, Thinker gamewin.cpp:453; also veh_skip on a human's working
// former, veh.cpp:2736), so every simultaneous-moves game differed on it, in step or not (harness 2026-12-23/24: both
// machines agree with it left out; old two-PC logs without the mod show the same). The reader in Thinker's source,
// veh_wake on a working former, acts on movement_turns (hashed in order, and it persists) and moves_spent (hashed in
// pos, but zeroed at the next upkeep, so seen only at a point before it). The UNIT DUMP line keeps the raw word;
// compare_net_logs.py ignores the bit there. Owner 2026-12-24: "Mask it."
// Observation only: nothing here is read by any decision, written to a save or sent to another machine.
#pragma once

#include <cstdint>
#include <cstdio>
#include <cstring>

namespace netsync {

// VEH (0x34 bytes), MAP (0x2C bytes) and BASE (0x134 bytes) offsets; work\tests\test_netsync.py pins them to Thinker's
// packed headers.
constexpr int kVehSize = 0x34, kMapSize = 0x2C, kBaseSize = 0x134;
constexpr int kVX = 0x00, kVY = 0x02, kVState = 0x04, kVFlags = 0x08, kVUnit = 0x0A, kVFaction = 0x0E, kVDamage = 0x10,
              kVOrder = 0x11, kVWpCount = 0x12, kVPatrol = 0x13, kVWpX = 0x14, kVWpY = 0x1C, kVMorale = 0x24,
              kVMoveTurns = 0x25, kVAutoType = 0x26, kVVis = 0x27, kVMoves = 0x28, kVHome = 0x2E;
constexpr uint32_t kStateLocal = 0x4000000u;   // the per-machine state bit left out (see the header)
constexpr int kMVis = 0x04, kMSeenItems = 0x10;
constexpr int kBVis = 0x0A;

struct Hash {
    uint32_t h = 2166136261u;
    void B(uint32_t b) { h ^= b & 0xFF; h *= 16777619u; }
    void W(uint32_t v) { B(v); B(v >> 8); }
    void D(uint32_t v) { W(v); W(v >> 16); }
};

inline uint16_t U16(const uint8_t* p) { uint16_t v; memcpy(&v, p, 2); return v; }
inline uint32_t U32(const uint8_t* p) { uint32_t v; memcpy(&v, p, 4); return v; }

inline uint32_t HashText(const char* s)
{
    Hash h;
    for (; *s; ++s) h.B(static_cast<uint8_t>(*s));
    return h.h;
}

struct Print {
    bool full = false;         // map / items / bases taken
    int n = 0;                 // units
    int tiles = 0, nbases = 0;
    uint32_t all = 0;          // every hash below, combined
    uint32_t units[8] = {};
    uint32_t pos = 0, state = 0, order = 0;
    uint32_t vis[8] = {};
    uint32_t map[8] = {};
    uint32_t items[8] = {};    // [0] unused (the natives keep no memory of tiles)
    uint32_t bases[8] = {};
};

// One unit's fields, by group, into the hash given.
inline void HashPos(Hash* h, int id, const uint8_t* v)
{
    h->D(static_cast<uint32_t>(id)); h->B(v[kVFaction]); h->W(U16(v + kVUnit)); h->W(U16(v + kVX)); h->W(U16(v + kVY));
    h->B(v[kVDamage]); h->B(v[kVMorale]); h->B(v[kVMoves]); h->W(U16(v + kVHome));
}
inline void HashState(Hash* h, int id, const uint8_t* v)
{
    h->D(static_cast<uint32_t>(id)); h->D(U32(v + kVState) & ~kStateLocal); h->W(U16(v + kVFlags));
}
inline void HashOrder(Hash* h, int id, const uint8_t* v)
{
    h->D(static_cast<uint32_t>(id)); h->B(v[kVOrder]);
    for (int k = 0; k < 4; ++k) { h->W(U16(v + kVWpX + 2 * k)); h->W(U16(v + kVWpY + 2 * k)); }
    h->B(v[kVWpCount]); h->B(v[kVPatrol]); h->B(v[kVMoveTurns]); h->B(v[kVAutoType]);
}

// `vehs` = the unit array (n units). With `full`: `tiles` = the map (ntiles squares), `bases` = the base array
// (nbases); null or 0 leaves that part empty.
inline void Take(const uint8_t* vehs, int n, bool full, const uint8_t* tiles, int ntiles, const uint8_t* bases,
                 int nbases, Print* p)
{
    *p = Print();
    p->full = full;
    p->n = n;
    Hash owner[8], pos, state, order, vis[8], map[8], items[8], bs[8];
    for (int i = 0; vehs && i < n; ++i) {
        const uint8_t* v = vehs + i * kVehSize;
        Hash& o = owner[v[kVFaction] & 7];
        HashPos(&o, i, v); HashState(&o, i, v); HashOrder(&o, i, v);
        HashPos(&pos, i, v); HashState(&state, i, v); HashOrder(&order, i, v);
        for (int f = 0; f < 8; ++f)
            if ((v[kVVis] >> f) & 1) vis[f].D(static_cast<uint32_t>(i));
    }
    if (full) {
        p->tiles = tiles ? ntiles : 0;
        p->nbases = bases ? nbases : 0;
        for (int t = 0; t < p->tiles; ++t) {
            const uint8_t* m = tiles + t * kMapSize;
            for (int f = 0; f < 8; ++f)
                if ((m[kMVis] >> f) & 1) map[f].D(static_cast<uint32_t>(t));
            for (int f = 1; f < 8; ++f) items[f].D(U32(m + kMSeenItems + 4 * (f - 1)));
        }
        for (int b = 0; b < p->nbases; ++b)
            for (int f = 0; f < 8; ++f)
                if ((bases[b * kBaseSize + kBVis] >> f) & 1) bs[f].D(static_cast<uint32_t>(b));
    }
    Hash all;
    for (int f = 0; f < 8; ++f) {
        p->units[f] = owner[f].h; p->vis[f] = vis[f].h;
        all.D(p->units[f]); all.D(p->vis[f]);
        if (full) {
            p->map[f] = map[f].h; p->items[f] = f ? items[f].h : 0; p->bases[f] = bs[f].h;
            all.D(p->map[f]); all.D(p->items[f]); all.D(p->bases[f]);
        }
    }
    p->pos = pos.h; p->state = state.h; p->order = order.h;
    all.D(p->pos); all.D(p->state); all.D(p->order); all.D(static_cast<uint32_t>(n));
    all.D(static_cast<uint32_t>(p->tiles)); all.D(static_cast<uint32_t>(p->nbases));
    p->all = all.h;
}

// The fingerprint line. `point` = start | upkeep F | ai F | checksum | end (netsync.cpp says where each is taken).
inline void FormatPrint(char* s, size_t cap, int turn, const char* point, const Print& p)
{
    const uint32_t* u = p.units; const uint32_t* v = p.vis;
    int len = _snprintf_s(s, cap, _TRUNCATE,
                          "[uimod] netsync: turn %d fp %s: n=%d all=%08X units=%08X,%08X,%08X,%08X,%08X,%08X,%08X,%08X "
                          "parts=%08X,%08X,%08X vis=%08X,%08X,%08X,%08X,%08X,%08X,%08X,%08X",
                          turn, point, p.n, p.all, u[0], u[1], u[2], u[3], u[4], u[5], u[6], u[7], p.pos, p.state,
                          p.order, v[0], v[1], v[2], v[3], v[4], v[5], v[6], v[7]);
    if (len < 0) return;
    if (p.full) {
        const uint32_t* m = p.map; const uint32_t* it = p.items; const uint32_t* b = p.bases;
        const int more = _snprintf_s(s + len, cap - len, _TRUNCATE,
                                     " tiles=%d bases=%d map=%08X,%08X,%08X,%08X,%08X,%08X,%08X,%08X "
                                     "items=%08X,%08X,%08X,%08X,%08X,%08X,%08X "
                                     "seenbases=%08X,%08X,%08X,%08X,%08X,%08X,%08X,%08X",
                                     p.tiles, p.nbases, m[0], m[1], m[2], m[3], m[4], m[5], m[6], m[7], it[1], it[2],
                                     it[3], it[4], it[5], it[6], it[7], b[0], b[1], b[2], b[3], b[4], b[5], b[6], b[7]);
        if (more < 0) return;
        len += more;
    }
    if (static_cast<size_t>(len) + 2 <= cap) { s[len] = '\n'; s[len + 1] = 0; }
}

// ---- the engine's own checksum (GameChecksum: 21 dwords, MasterChecksum 0x93A008, RemoteChecksum[8] 0x93A510) ----
constexpr int kChecksumWords = 21;
inline const char* ChecksumName(int k)
{
    static const char* const n[5] = { "game", "leaders", "map", "vehicles", "bases" };
    return k < 5 ? n[k] : "map section";
}

inline void FormatChecksum(char* s, size_t cap, int turn, const uint32_t* c)
{
    _snprintf_s(s, cap, _TRUNCATE,
                "[uimod] netsync: turn %d engine checksum: game=%X leaders=%X map=%X vehicles=%X bases=%X "
                "sections=%X,%X,%X,%X,%X,%X,%X,%X,%X,%X,%X,%X,%X,%X,%X,%X\n",
                turn, c[0], c[1], c[2], c[3], c[4], c[5], c[6], c[7], c[8], c[9], c[10], c[11], c[12], c[13], c[14],
                c[15], c[16], c[17], c[18], c[19], c[20]);
}

inline bool AllZero(const uint32_t* c)
{
    for (int k = 0; k < kChecksumWords; ++k) if (c[k]) return false;
    return true;
}

// This machine's checksum against the one faction `f`'s machine sent (the engine's own compare, net_upkeep
// 0x52972F..: the host resynchs each part that differs). Returns true when they differ. `cap` >= 1400 holds every
// part differing (21 entries of at most 40 characters).
inline bool FormatCompare(char* s, size_t cap, int turn, int f, const uint32_t* mine, const uint32_t* theirs)
{
    if (AllZero(theirs)) {
        _snprintf_s(s, cap, _TRUNCATE, "[uimod] netsync: turn %d engine checksum vs faction %d's: none received yet\n",
                    turn, f);
        return false;
    }
    char diff[1100] = "";
    for (int k = 0; k < kChecksumWords; ++k) {
        if (mine[k] == theirs[k]) continue;
        char one[64];
        if (k < 5) _snprintf_s(one, sizeof one, _TRUNCATE, "%s%s %X/%X", diff[0] ? ", " : "", ChecksumName(k), mine[k], theirs[k]);
        else       _snprintf_s(one, sizeof one, _TRUNCATE, "%smap section %d %X/%X", diff[0] ? ", " : "", k - 5, mine[k], theirs[k]);
        strncat_s(diff, sizeof diff, one, _TRUNCATE);
    }
    if (!diff[0]) {
        _snprintf_s(s, cap, _TRUNCATE, "[uimod] netsync: turn %d engine checksum vs faction %d's: equal\n", turn, f);
        return false;
    }
    _snprintf_s(s, cap, _TRUNCATE, "[uimod] netsync: turn %d engine checksum vs faction %d's: DIFFERS (mine/theirs: %s)\n",
                turn, f, diff);
    return true;
}

// ---- one unit, for the one-shot dump (the units as they were at the turn's engine checksum) ---------------------
struct Unit {
    int16_t x, y, unit, home, wpx[4], wpy[4];
    uint32_t state;
    uint16_t flags;
    uint8_t faction, order, moves, damage, morale, vis, wpn, patrol, moveTurns, autoType;
};

inline void Snap(const uint8_t* v, Unit* u)
{
    memcpy(&u->x, v + kVX, 2); memcpy(&u->y, v + kVY, 2); memcpy(&u->unit, v + kVUnit, 2); memcpy(&u->home, v + kVHome, 2);
    memcpy(u->wpx, v + kVWpX, 8); memcpy(u->wpy, v + kVWpY, 8);
    u->state = U32(v + kVState); u->flags = U16(v + kVFlags);
    u->faction = v[kVFaction]; u->order = v[kVOrder]; u->moves = v[kVMoves]; u->damage = v[kVDamage];
    u->morale = v[kVMorale]; u->vis = v[kVVis]; u->wpn = v[kVWpCount]; u->patrol = v[kVPatrol];
    u->moveTurns = v[kVMoveTurns]; u->autoType = v[kVAutoType];
}

inline void FormatUnit(char* s, size_t cap, int turn, int id, const Unit& u)
{
    _snprintf_s(s, cap, _TRUNCATE,
                "[uimod] netsync: turn %d unit %d: owner=%d unit=%d at %d,%d state=%08X flags=%04X order=%d wp=%d,%d "
                "moves=%d damage=%d morale=%d vis=%02X home=%d waypoints=%d:%d,%d;%d,%d;%d,%d patrol=%d "
                "movement_turns=%d auto=%d\n",
                turn, id, u.faction, u.unit, u.x, u.y, u.state, u.flags, u.order, u.wpx[0], u.wpy[0], u.moves, u.damage,
                u.morale, u.vis, u.home, u.wpn, u.wpx[1], u.wpy[1], u.wpx[2], u.wpy[2], u.wpx[3], u.wpy[3], u.patrol,
                u.moveTurns, u.autoType);
}

// ---- the engine's bulk synch (NetDaemon_synch 0x532E00; the host's resynch after a failed checksum) --------------
// The section names follow net_upkeep's resynch switch (0x5297EF; Thinker's mirror gameturn.cpp ~550).
inline const char* SynchName(int type)
{
    switch (type) {
    case 0: case 36:      return "GAME";
    case 6: case 7: case 15: return "LEADERS";
    case 4098: case 5:    return "MAP";
    case 37: case 18:     return "VEHICLES";
    case 38: case 20:     return "BASES";
    case 48:              return "MAP section";
    default:              return "other";
    }
}

// ---- the bombard scan (aivis.cpp BombardScan: one call per stack the scan meets) ---------------------------------
// skip: -1 = the filter lets the scan see the stack; else why it is passed by (aivisstats::Kind numbers: the caller
// maps them). `game` = the original stack_check's answer (nonzero: that stack would stop the scan).
inline const char* BombardOutcome(int skip, int game, int kBombAiHidden, int kBombHumanHidden, int kBombIneligible)
{
    if (skip < 0) return game ? "picked (the scan stops here: this stack answers the shot)"
                              : "passed (no artillery the scan counts)";
    if (skip == kBombAiHidden)    return game ? "passed (hidden from the firer: hidden_ai; the game alone would have picked it)"
                                              : "passed (hidden from the firer: hidden_ai; the game alone would have passed it too)";
    if (skip == kBombHumanHidden) return game ? "passed (hidden from the firer: hidden_human; the game alone would have picked it)"
                                              : "passed (hidden from the firer: hidden_human; the game alone would have passed it too)";
    if (skip == kBombIneligible)  return game ? "passed (cannot take the shot: cannot_take_shot; the game alone would have picked it)"
                                              : "passed (cannot take the shot: cannot_take_shot; the game alone would have passed it too)";
    return "passed (unknown reason)";
}

// Under Thinker (5.6.1 on: aivis.cpp BombardPass, at the scan's stack_fix call) Thinker's own rule is not re-asked, so
// the line has no "the game alone would have" part: the stack is passed by with its reason, or left to Thinker's rule.
// Its reasons are the Thinker scan's own counter columns (passed_*): every stack passed by, not a changed answer.
inline const char* BombardPassOutcome(int skip, int kPassAiHidden, int kPassHumanHidden, int kPassUnfit)
{
    if (skip < 0) return "seen (Thinker's own rule decides whether it answers the shot)";
    if (skip == kPassAiHidden)    return "passed (hidden from the firer: passed_hidden_ai)";
    if (skip == kPassHumanHidden) return "passed (hidden from the firer: passed_hidden_human)";
    if (skip == kPassUnfit)       return "passed (cannot take the shot: passed_unfit)";
    return "passed (unknown reason)";
}

// A client under Thinker that cannot run a host's counter-fire rule ignores the host's bit for it (a rule this machine
// cannot run is never half-applied: NewRuleActive). The bits that can make a network game diverge are 6 (the AI firers'
// bombard scan: it needs fix 2 and, under Thinker, fix 3's duel group) and 8 (the repaired duel); bit 7 (a human firer's
// scan) runs on no network machine. Its one line, when the host's mask arrives with such a bit (aivis.cpp
// PeekNextUpkeep), written into `out`; false when nothing is ignored or Thinker is not loaded. `half` = this machine's
// Thinker half is installed; `bombAi` / `duel` = it can run bit 6 / bit 8 (BombAiNetInstalled, g_duelOk).
inline bool IgnoredHostArtyBits(char* out, size_t n, uint32_t mask, bool thinker, bool half, bool bombAi, bool duel)
{
    if (!thinker) return false;
    const bool b6 = (mask & (1u << 6)) && !bombAi, b8 = (mask & (1u << 8)) && !duel;
    if (!b6 && !b8) return false;
    const char* which = b6 && b8 ? "the AI firers' bombard scan (bit 6) and the repaired duel (bit 8)"
                      : b6       ? "the AI firers' bombard scan (bit 6)"
                                 : "the repaired duel (bit 8)";
    const char* why = half ? "this machine's Thinker-half install of fixes 2 and 3 did not complete"
                           : "this machine's Thinker half is not installed (not the supported Thinker build, or its checks "
                             "failed)";
    std::snprintf(out, n, "[uimod] aivis: the host has %s on, but %s (see the thinker lines): this machine ignores %s, so "
                  "counter-fire may resolve differently from the host\n", which, why, b6 && b8 ? "them" : "it");
    return true;
}

// ---- the per-turn event tally (one per kind: bombard orders, scan decisions, reveals) ---------------------------
// Every event of a turn is counted and digested, also past the per-turn line cap, so the two machines' totals compare
// in full; the digest is a sum of each event's text hash (the text without its "#k: " number), so it does not depend
// on the order the events ran in.
struct Tally {
    int n = 0, shown = 0;
    uint32_t digest = 0;
    void Add(const char* body, bool show) { ++n; shown += show ? 1 : 0; digest += HashText(body); }
};

} // namespace netsync
