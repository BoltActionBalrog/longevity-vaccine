// coastclip_core.h -- the part of a terrain overlay that hangs past its tile's upper edges over an OCEAN tile is taken
// back (pure logic; coastclip.cpp feeds it the engine's canvas, map and frame, the emulator test
// work\tests\test_coastclip_emu.py feeds it the REAL engine's draws).
//
// THE BUG (base game). MapWin_gen_terrain_poly 0x4632D0 draws a land tile's terrain, then the LM_URANIUM /
// LM_GEOTHERMAL overlay -- one 100x62 sprite blitted unclipped (call 0x464DE3) -- and only then the coast, which paints
// shore water inside THIS tile's diamond. The uranium art's top-left dot sits across the diamond's upper-left edge
// (geothermal's art crosses both upper edges a little), so on a coast the water hides the half inside the tile and
// nothing hides the half outside: the tile up there was drawn earlier. Half a dot, cut by a straight diagonal, floats
// in the sea.
//
// WHERE THE SEA IS. An ocean tile is flat at sea level (MapWin_get_alt 0x46FE70 returns 0 for water), and so is every
// corner that touches water (its corner path drops to 0 when a tile around the vertex is water; only crater / volcano
// style landmarks add a shape term). The engine places a tile's flat grid at (x arg, y arg + mean corner lift) -- the
// blit's y is the flat top minus the tile's mean lift ([ebp-0x40], MapWin_gen_terrain_poly 0x463488 / 0x464D2E) --
// so every pixel can be mapped to the flat diamond it lies in, i.e. to the map tile under it where that tile is sea.
//
// THE FIX. Around the overlay blit: save the canvas above the tile's two upper edges (overhang can only survive there;
// overhang below is overwritten by the tiles drawn after). After it: every pixel the blit changed above what the tile
// itself paints (its corner outline, or the lifted centre's spokes where those stand higher), the boundary row
// included, goes back to its saved value when it lies over water: the flat diamond under it is an OCEAN tile on the
// map (the engine's own test: altitude bits < 0x60), or one of the three LAND tiles right above painted that pixel as
// shore water with its own coast (water touching only a corner of it) and the pixel still holds that water. Shore
// water is recorded around the coast call (call 0x46547C, Texture_draw_coast_2, once per quadrant), only for land
// tiles with an overlay tile right below them -- see Shore. Over dry land the overhang stays exactly as the base game
// draws it.
#pragma once

#include <cstdint>
#include <algorithm>
#include <cstring>
#include <deque>
#include <new>
#include <unordered_map>
#include <utility>
#include <vector>

namespace coastclip {

struct Canvas {
    uint8_t* data;      // pixel (x, y) = data[x + y * stride] (8-bit palette index; the map canvas is top-down)
    int stride;
    int w, h;
};

struct Pt { int x, y; };

// A canvas clip (Buffer +0x20), half-open: [l, r) x [t, b) (measured: Buffer_copy_4 under clip (10, 10, 20, 20) writes
// x and y 10..19). The engine's draws, the coast's included, write only inside it.
struct Rect { int l, t, r, b; };

// The engine's tile diamond (0x7D3C08, POINT[4]) is stored left, top, right, bottom.
enum { kLeft = 0, kTop = 1, kRight = 2, kBottom = 3 };

// 64-bit: an edge row is a y difference times an x offset (each bounded by BeforeBlit / Sane, the product is not).
inline int64_t FloorDiv(int64_t a, int64_t b) { int64_t q = a / b; return (a % b != 0 && ((a < 0) != (b < 0))) ? q - 1 : q; }
inline int64_t CeilDiv(int64_t a, int64_t b) { return -FloorDiv(-a, b); }

// The row the line a->b crosses in column x (a.x != b.x), rounded up. Inside the bounds BeforeBlit / Sane enforce
// (coordinates within +-2^20, x within the line's span) the result fits an int.
inline int LineRow(const Pt& a, const Pt& b, int x)
{
    return static_cast<int>(a.y + CeilDiv(static_cast<int64_t>(b.y - a.y) * (x - a.x), b.x - a.x));
}

// The row the tile's upper boundary crosses in column x (left->top edge, then top->right edge), rounded up: rows
// above it are outside the tile. q must be a sane diamond (Sane()).
inline int UpperEdgeRow(const Pt* q, int x)
{
    return x <= q[kTop].x ? LineRow(q[kLeft], q[kTop], x) : LineRow(q[kTop], q[kRight], x);
}

// The top of what the tile itself paints in column x: its terrain is four triangles from the (lifted) centre c to the
// corners (MapWin_gen_terrain_poly's 12-point mesh, centre first), so on a hill the centre can stand above the corner
// outline and the painted top is the higher of the outline edge and the centre's edge. Rounded up.
inline int PaintTopRow(const Pt* q, const Pt& c, int x)
{
    const int edge = UpperEdgeRow(q, x);
    const int spoke = x <= q[kTop].x ? LineRow(q[kLeft], c, x) : LineRow(c, q[kRight], x);
    return spoke < edge ? spoke : edge;
}

inline bool Sane(const Pt* q)
{
    for (int i = 0; i < 4; ++i)
        if (q[i].x < -0x100000 || q[i].x > 0x100000 || q[i].y < -0x100000 || q[i].y > 0x100000) return false;
    // only the x structure is fixed: on a hill any corner can stand higher than the top one (each is lifted on its own)
    const int hw = q[kTop].x - q[kLeft].x;
    return hw > 0 && (hw & 1) == 0 && hw <= 8192 && q[kRight].x - q[kTop].x == hw && q[kBottom].x == q[kTop].x;
}

// ---- the map (MapTiles 0x94A30C: stride 0x2C, index y * MapHalfX + (x >> 1); climate byte +0, altitude in its top
// three bits; < 0x60 = ocean -- MapWin_gen_terrain_poly's own water test)
struct Map {
    const uint8_t* tiles;
    int halfX, width, height;   // MapHalfX 0x68FAF0, g_map_width_tiles 0x949870, MapAreaY 0x949874
    bool flat;                  // MapToggleFlat 0x94988C bit 0: no east-west wrap
};
constexpr int kTileSize = 0x2C;

// 1 = ocean, 0 = land, -1 = no such tile (off the map's top / bottom, or its sides on a flat map).
inline int Ocean(const Map& m, int x, int y)
{
    if (!m.tiles || m.halfX <= 0 || m.width <= 0 || m.width - m.halfX > m.halfX || y < 0 || y >= m.height) return -1;
    if (!m.flat) { if (x < 0) x += m.width; else if (x >= m.width) x -= m.width; }
    if (x < 0 || x >= m.width) return -1;
    return (m.tiles[(static_cast<size_t>(y) * m.halfX + (x >> 1)) * kTileSize] & 0xE0) < 0x60 ? 1 : 0;
}

// x folded onto the map the way the engine wraps a round map (flat maps keep x as it is).
inline int WrapX(const Map& m, int x)
{
    if (!m.flat && m.width > 0) { if (x < 0) x += m.width; else if (x >= m.width) x -= m.width; }
    return x;
}

// True when tile (x, y) carries an overlay MapWin_gen_terrain_poly blits at 0x464DE3: its landmarks dword (+0x0C) has
// LM_URANIUM or LM_GEOTHERMAL without LM_DISABLE (the engine's own tests, 0x464D9C / 0x464DC1).
// True when a tile touching land tile (x, y) -- an edge or a corner: its 8 neighbours -- is water: only then does the
// engine draw a coast in it.
inline bool SeaBeside(const Map& m, int x, int y)
{
    static const int kN[8][2] = { { 0, -2 }, { 1, -1 }, { 2, 0 }, { 1, 1 }, { 0, 2 }, { -1, 1 }, { -2, 0 }, { -1, -1 } };
    for (const auto& d : kN) if (Ocean(m, x + d[0], y + d[1]) == 1) return true;
    return false;
}

inline bool HasOverlay(const Map& m, int x, int y)
{
    if (Ocean(m, x, y) != 0) return false;
    x = WrapX(m, x);
    uint32_t lm;
    memcpy(&lm, m.tiles + (static_cast<size_t>(y) * m.halfX + (x >> 1)) * kTileSize + 0x0C, 4);
    return (lm & 0x80000008u) == 8u || (lm & 0x80000400u) == 0x400u;
}

// The engine's coast draw only writes the canvas (measured: Texture_draw_coast_2 reads no canvas pixel and writes the
// same pixels on a second run), so which pixels it paints can be known exactly: the pixels under the quadrant get
// marker A, the coast runs, they get marker B, it runs again, and a pixel it painted holds its own value after at
// least one of the runs; the rest get their values back.
constexpr uint8_t kMarkA = 0x00, kMarkB = 0xFF;

// Where a LAND tile's coast painted shore water, kept for the overlay tiles below it: their overhang can lie over it
// (water touching only a corner of that tile), and the take-back needs to know that pixel is water, not land.
//
// A record is found again by the SCREEN CORNERS the two tiles share (the same map vertices, so the same lifted points):
// nothing the engine keeps in its frame between the overlay and the coast is trusted (its territory-border pass reuses
// the lift slot, MapWin_gen_terrain_poly 0x465198 / 0x4652A4). Records outlive the pass that made them: a partial
// redraw (gen_map 0x469CA0 under a dirty rect) can redraw an overlay tile without the shore tile above it, and a
// scroll moves the canvas and redraws only the strips it exposed -- Shift() moves the records with it. A tile can have
// a record per copy on screen (a round map seen wider than itself) and per canvas. When its tile is drawn again at that
// place (the engine draws a tile's coast quadrants in order, 0..3: a quadrant that does not follow the last one starts
// a new draw), the record is rewritten inside the canvas clip and kept outside it (a clipped redraw left the canvas
// there as it was). A record is consulted only while its tile still has water beside it (else it draws no coast any
// more). All records of a canvas go when its tile size changes (a zoom: none could match again); each is limited to the
// tile's own box, and all of them together to kBudget bytes (the least recently drawn go first).
class Shore {
public:
    struct Rec {
        uint8_t* data = nullptr;          // the canvas it was drawn on
        int stride = 0, w = 0, h = 0;
        Pt q[4]{};                        // the tile's (lifted) corners when drawn, moved by every Shift since
        int x0 = 0, y0 = 0, x1 = -1, y1 = -1;   // the box marks can be in (the tile's own), moved likewise
        unsigned gen = 0;
        std::vector<uint8_t> val, wr;

        size_t At(int x, int y) const { return static_cast<size_t>(y - y0) * (x1 - x0 + 1) + (x - x0); }
        size_t Bytes() const { return 2 * val.size() + 128; }
        // did this tile's coast paint (x, y) with value v?
        bool Is(int x, int y, uint8_t v) const
        {
            if (x < x0 || x > x1 || y < y0 || y > y1) return false;
            const size_t i = At(x, y);
            return wr[i] && val[i] == v;
        }
    };

    static constexpr size_t kBudget = size_t{ 64 } << 20;
    explicit Shore(size_t budget = kBudget) : budget_(budget) {}
    static constexpr int kPerTile = 4;     // records per tile: copies on screen x canvases
    static constexpr int kCanvases = 4;    // canvases whose tile size is remembered

    // Coast quadrant qi (0..3, the engine's order) of land tile (tx, ty), its corners q (the diamond 0x7D3C08 the
    // engine draws it in), is about to be drawn. Recorded only when an overlay tile sits right below (its upper-left,
    // upper-right or straight-above neighbour is this tile). poly = the quadrant's points. True = run the coast,
    // MidCoast, run it again, EndCoast.
    // clip = the canvas clip the coast draws under.
    bool BeginCoast(const Canvas& c, const Rect& clip, const Pt* poly, int npoly, const Pt* q, int qi, const Map& m,
                    int tx, int ty)
    {
        live_ = nullptr;
        // a coast of a tile that is not recorded ends the draw being recorded (its next quadrant is another draw)
        if (!c.data || c.stride <= 0 || c.w <= 0 || c.h <= 0 || c.stride < c.w || npoly < 3 || npoly > 8 || !Sane(q)
            || qi < 0 || qi > 3 || Ocean(m, tx, ty) != 0
            || (!HasOverlay(m, tx - 1, ty + 1) && !HasOverlay(m, tx + 1, ty + 1) && !HasOverlay(m, tx, ty + 2))) {
            cur_ = nullptr;
            return false;
        }
        int x0 = poly[0].x, x1 = poly[0].x, y0 = poly[0].y, y1 = poly[0].y;
        for (int i = 1; i < npoly; ++i) {
            if (poly[i].x < x0) x0 = poly[i].x; if (poly[i].x > x1) x1 = poly[i].x;
            if (poly[i].y < y0) y0 = poly[i].y; if (poly[i].y > y1) y1 = poly[i].y;
        }
        if (x0 < -0x100000 || x1 > 0x100000 || y0 < -0x100000 || y1 > 0x100000) return false;
        const uint64_t key = Key(WrapX(m, tx), ty);
        Rec* r = nullptr;
        if (cur_ && curKey_ == key && Same(*cur_, c, q) && qi > curQi_) {
            r = cur_;                                          // the next quadrant of the same draw
        } else {
            cur_ = nullptr;
            r = Start(c, clip, q, key);
            if (!r) return false;
        }
        curQi_ = qi;
        // the quadrant, with a pixel of raster slack, inside the record's box
        --x0; --y0; ++x1; ++y1;
        if (x0 < r->x0) x0 = r->x0; if (y0 < r->y0) y0 = r->y0;
        if (x1 > r->x1) x1 = r->x1; if (y1 > r->y1) y1 = r->y1;
        if (x0 > x1 || y0 > y1) return false;
        try {
            const size_t n = static_cast<size_t>(x1 - x0 + 1) * static_cast<size_t>(y1 - y0 + 1);
            keep_.resize(n);
            w1_.assign(n, 0);
        } catch (const std::bad_alloc&) {
            return false;
        }
        c_ = c; qx0_ = x0; qy0_ = y0; qx1_ = x1; qy1_ = y1; live_ = r;
        size_t i = 0;
        for (int y = y0; y <= y1; ++y)
            for (int x = x0; x <= x1; ++x, ++i) { uint8_t& d = Px(x, y); keep_[i] = d; d = kMarkA; }
        return true;
    }

    void MidCoast(const Canvas& c)
    {
        if (!live_) return;
        if (!SameCanvas(c)) { Abandon(); return; }
        size_t i = 0;
        for (int y = qy0_; y <= qy1_; ++y)
            for (int x = qx0_; x <= qx1_; ++x, ++i) { uint8_t& d = Px(x, y); if (d != kMarkA) w1_[i] = 1; d = kMarkB; }
    }

    void EndCoast(const Canvas& c)
    {
        if (!live_) return;
        if (!SameCanvas(c)) { Abandon(); return; }
        size_t i = 0;
        for (int y = qy0_; y <= qy1_; ++y)
            for (int x = qx0_; x <= qx1_; ++x, ++i) {
                uint8_t& d = Px(x, y);
                if (w1_[i] || d != kMarkB) {                    // the coast's own value (the same on both runs)
                    const size_t k = live_->At(x, y);
                    live_->wr[k] = 1; live_->val[k] = d;
                } else {
                    d = keep_[i];
                }
            }
        live_ = nullptr;
    }

    // The canvas's content moved by (dx, dy) (a scroll's self-copy): its records move with it.
    void Shift(const uint8_t* data, int dx, int dy)
    {
        if (!data || (!dx && !dy) || dx < -0x100000 || dx > 0x100000 || dy < -0x100000 || dy > 0x100000) return;
        cur_ = nullptr;
        for (auto& kv : recs_)
            for (Rec& r : kv.second) {
                if (r.data != data) continue;
                for (int i = 0; i < 4; ++i) { r.q[i].x += dx; r.q[i].y += dy; }
                r.x0 += dx; r.x1 += dx; r.y0 += dy; r.y1 += dy;
            }
    }

    // The record of the land tile right above overlay tile (tx, ty) -- upper-left, upper-right, straight above --
    // drawn on this canvas where it meets it: it shares its corners with t (the overlay tile's corners, as drawn;
    // drawn `off` px below its place on the view grid -- see Clip::BeforeBlit -- so compared at that place). Up to 3.
    int Upper(const Canvas& c, const Map& m, const Pt* drawn, int off, int tx, int ty, const Rec** out) const
    {
        Pt t[4];
        for (int i = 0; i < 4; ++i) t[i] = Pt{ drawn[i].x, drawn[i].y - off };
        int n = 0;
        // per neighbour: the most recently drawn of its records that meets t (a terraform moves a tile's other
        // corners: its earlier draws' records may still meet t), and only while the tile is land with sea beside it
        const auto pick = [&](int nx, int ny, int which) {
            if (Ocean(m, nx, ny) != 0 || !SeaBeside(m, nx, ny)) return;
            const Rec* best = nullptr;
            for (const Rec& r : List(Key(WrapX(m, nx), ny))) {
                if (!OnCanvas(r, c)) continue;
                const bool meets = which == 0 ? Eq(r.q[kRight], t[kTop]) && Eq(r.q[kBottom], t[kLeft])
                                 : which == 1 ? Eq(r.q[kLeft], t[kTop]) && Eq(r.q[kBottom], t[kRight])
                                              : Eq(r.q[kBottom], t[kTop]) && Eq(r.q[kLeft].x, t[kLeft].x)
                                                    && Eq(r.q[kRight].x, t[kRight].x);
                if (meets && (!best || r.gen > best->gen)) best = &r;
            }
            if (best) out[n++] = best;
        };
        pick(tx - 1, ty - 1, 0);
        pick(tx + 1, ty - 1, 1);
        pick(tx, ty - 2, 2);
        return n;
    }

    void Clear() { recs_.clear(); order_.clear(); sizes_.clear(); bytes_ = 0; cur_ = nullptr; live_ = nullptr; }
    // Another tile's draw began (the overlay blit of any tile): the next coast quadrant starts a new draw.
    void Break() { cur_ = nullptr; }
    // Every record of this canvas goes (its content moved in a way the records cannot follow).
    void Forget(const uint8_t* data)
    {
        DropCanvas(data);
        for (auto it = sizes_.begin(); it != sizes_.end(); ++it)
            if (it->first == data) { sizes_.erase(it); break; }
    }
    size_t Count() const { size_t n = 0; for (const auto& kv : recs_) n += kv.second.size(); return n; }
    size_t Bytes() const { return bytes_; }

private:
    using Recs = std::vector<Rec>;
    static uint64_t Key(int tx, int ty)
    {
        return (static_cast<uint64_t>(static_cast<uint32_t>(ty)) << 32) | static_cast<uint32_t>(tx);
    }
    static bool Eq(const Pt& a, const Pt& b) { return a.x == b.x && a.y == b.y; }
    static bool Eq(int a, int b) { return a == b; }
    static bool OnCanvas(const Rec& r, const Canvas& c)
    {
        return r.data == c.data && r.stride == c.stride && r.w == c.w && r.h == c.h;
    }
    static bool Same(const Rec& r, const Canvas& c, const Pt* q)
    {
        if (!OnCanvas(r, c)) return false;
        for (int i = 0; i < 4; ++i) if (!Eq(r.q[i], q[i])) return false;
        return true;
    }
    const Recs& List(uint64_t key) const
    {
        static const Recs kNone;
        const auto it = recs_.find(key);
        return it == recs_.end() ? kNone : it->second;
    }
    Recs& List(uint64_t key)
    {
        static Recs none;
        none.clear();
        const auto it = recs_.find(key);
        return it == recs_.end() ? none : it->second;
    }
    void Drop(Recs& list, size_t i)
    {
        if (&list[i] == cur_) cur_ = nullptr;
        bytes_ -= list[i].Bytes();
        list.erase(list.begin() + static_cast<std::ptrdiff_t>(i));
        cur_ = nullptr;                                       // erasing moves the elements after it
    }
    // The tile size this canvas was last drawn at; a change drops every record on it (none could match again).
    void TileSize(const uint8_t* data, int hw)
    {
        for (auto it = sizes_.begin(); it != sizes_.end(); ++it)
            if (it->first == data) {
                if (it->second != hw) DropCanvas(data);
                sizes_.erase(it);                              // to the back: the least recently drawn go first
                sizes_.push_back({ data, hw });
                return;
            }
        if (sizes_.size() >= static_cast<size_t>(kCanvases)) { DropCanvas(sizes_.front().first); sizes_.pop_front(); }
        sizes_.push_back({ data, hw });
    }
    void DropCanvas(const uint8_t* data)
    {
        for (auto it = recs_.begin(); it != recs_.end();) {
            Recs& list = it->second;
            for (size_t i = list.size(); i-- > 0;) if (list[i].data == data) Drop(list, i);
            it = list.empty() ? recs_.erase(it) : std::next(it);
        }
        cur_ = nullptr;
    }
    // A new draw of the tile at this place. Its record at this place, if any, is kept and cleared inside the clip (the
    // draw rewrites it there); else a new one starts empty, sized to the tile's box -- its corners' columns, from a
    // tile's height above its highest corner (room for a raised centre) down to its lowest -- on the canvas, a pixel of
    // slack round.
    Rec* Start(const Canvas& c, const Rect& clip, const Pt* q, uint64_t key)
    {
        const int hw = q[kTop].x - q[kLeft].x;
        try {
            TileSize(c.data, hw);
        } catch (const std::bad_alloc&) {
            Clear();
            return nullptr;
        }
        int top = q[0].y, bottom = q[0].y;
        for (int i = 1; i < 4; ++i) { if (q[i].y < top) top = q[i].y; if (q[i].y > bottom) bottom = q[i].y; }
        int x0 = q[kLeft].x - 1, x1 = q[kRight].x + 1, y0 = top - hw - 1, y1 = bottom + 1;
        if (x0 < 0) x0 = 0; if (y0 < 0) y0 = 0;
        if (x1 > c.w - 1) x1 = c.w - 1; if (y1 > c.h - 1) y1 = c.h - 1;
        if (x0 > x1 || y0 > y1) return nullptr;
        const size_t n = static_cast<size_t>(x1 - x0 + 1) * static_cast<size_t>(y1 - y0 + 1);
        if (2 * n + 128 > budget_ / 4) return nullptr;      // one tile never takes more than a quarter of the budget
        {   // the tile's record at this place on this canvas: this draw rewrites it inside the clip
            const auto it = recs_.find(key);
            if (it != recs_.end()) {
                Recs& list = it->second;
                for (Rec& r : list) {
                    if (!Same(r, c, q)) continue;
                    try {
                        if (r.x0 != x0 || r.y0 != y0 || r.x1 != x1 || r.y1 != y1) {   // moved past an edge: re-box
                            std::vector<uint8_t> nv(n, 0), nw(n, 0);
                            const int ox0 = r.x0 > x0 ? r.x0 : x0, ox1 = r.x1 < x1 ? r.x1 : x1;
                            const int oy0 = r.y0 > y0 ? r.y0 : y0, oy1 = r.y1 < y1 ? r.y1 : y1;
                            for (int y = oy0; y <= oy1; ++y)
                                for (int x = ox0; x <= ox1; ++x) {
                                    const size_t o = r.At(x, y), k = static_cast<size_t>(y - y0) * (x1 - x0 + 1) + (x - x0);
                                    nv[k] = r.val[o]; nw[k] = r.wr[o];
                                }
                            bytes_ -= r.Bytes();
                            r.val.swap(nv); r.wr.swap(nw);
                            r.x0 = x0; r.y0 = y0; r.x1 = x1; r.y1 = y1;
                            bytes_ += r.Bytes();
                        }
                        const int cl = clip.l > x0 ? clip.l : x0, cr = clip.r - 1 < x1 ? clip.r - 1 : x1;
                        const int ct = clip.t > y0 ? clip.t : y0, cb = clip.b - 1 < y1 ? clip.b - 1 : y1;
                        for (int y = ct; y <= cb; ++y)
                            for (int x = cl; x <= cr; ++x) r.wr[r.At(x, y)] = 0;
                        r.gen = ++clock_;
                        order_.push_back({ key, r.gen });
                        if (order_.size() > 2 * Count() + 64) Compact();
                    } catch (const std::bad_alloc&) {
                        Clear();
                        return nullptr;
                    }
                    // a re-box can grow it past the budget: the least recently drawn others go (each Evict may move
                    // this list's elements: the record is found again by its gen)
                    const unsigned g = r.gen;
                    while (bytes_ > budget_ && !order_.empty()
                           && !(order_.front().first == key && order_.front().second == g))
                        Evict();
                    Rec* found = nullptr;
                    for (Rec& f : List(key)) if (f.gen == g) found = &f;
                    cur_ = found; curKey_ = key;
                    return found;
                }
                // a new draw of the tile in the same column of this canvas (its other corners moved: a terraform)
                // replaces its earlier records there
                for (size_t i = list.size(); i-- > 0;)
                    if (OnCanvas(list[i], c) && list[i].q[kLeft].x == q[kLeft].x && list[i].q[kTop].x == q[kTop].x
                        && list[i].q[kRight].x == q[kRight].x)
                        Drop(list, i);
                if (list.size() >= static_cast<size_t>(kPerTile)) {
                    size_t old = 0;
                    for (size_t i = 1; i < list.size(); ++i) if (list[i].gen < list[old].gen) old = i;
                    Drop(list, old);
                }
            }
        }
        while (bytes_ + 2 * n + 128 > budget_ && !order_.empty()) Evict();
        try {
            Recs& list = recs_[key];
            list.reserve(kPerTile);                            // no reallocation below: cur_ stays valid
            list.emplace_back();
            Rec& r = list.back();
            r.data = c.data; r.stride = c.stride; r.w = c.w; r.h = c.h;
            for (int i = 0; i < 4; ++i) r.q[i] = q[i];
            r.x0 = x0; r.y0 = y0; r.x1 = x1; r.y1 = y1; r.gen = ++clock_;
            r.val.assign(n, 0);
            r.wr.assign(n, 0);
            bytes_ += r.Bytes();
            order_.push_back({ key, r.gen });
            if (order_.size() > 2 * Count() + 64) Compact();
            cur_ = &r; curKey_ = key;
            return &r;
        } catch (const std::bad_alloc&) {
            Clear();
            return nullptr;
        }
    }
    void Evict()                 // the least recently drawn record goes
    {
        const auto e = order_.front();
        order_.pop_front();
        const auto it = recs_.find(e.first);
        if (it == recs_.end()) return;
        Recs& list = it->second;
        for (size_t i = 0; i < list.size(); ++i)
            if (list[i].gen == e.second) { Drop(list, i); break; }
        if (list.empty()) recs_.erase(it);
    }
    void Compact()               // drop the order entries of records that are gone
    {
        std::deque<std::pair<uint64_t, unsigned>> keep;
        for (const auto& e : order_)
            for (const Rec& r : List(e.first))
                if (r.gen == e.second) { keep.push_back(e); break; }
        order_.swap(keep);
    }
    bool SameCanvas(const Canvas& c) const { return c.data == c_.data && c.stride == c_.stride && c.w == c_.w && c.h == c_.h; }
    uint8_t& Px(int x, int y) { return c_.data[x + static_cast<size_t>(y) * c_.stride]; }
    void Abandon()             // the canvas changed under a marked quadrant (cannot happen inside one engine call)
    {
        size_t i = 0;
        for (int y = qy0_; y <= qy1_; ++y)
            for (int x = qx0_; x <= qx1_; ++x, ++i) Px(x, y) = keep_[i];
        std::fill(live_->wr.begin(), live_->wr.end(), uint8_t{ 0 });
        live_ = nullptr;
        cur_ = nullptr;
    }

    std::unordered_map<uint64_t, Recs> recs_;
    std::deque<std::pair<uint64_t, unsigned>> order_;   // (tile, gen) in the order drawn; stale entries skipped
    size_t budget_;
    std::deque<std::pair<const uint8_t*, int>> sizes_;  // (canvas, tile half width) last drawn
    size_t bytes_ = 0;
    Rec* cur_ = nullptr;       // the tile whose quadrants are being drawn
    uint64_t curKey_ = 0;
    int curQi_ = -1;
    Rec* live_ = nullptr;
    Canvas c_{};
    int qx0_ = 0, qy0_ = 0, qx1_ = -1, qy1_ = -1;
    unsigned clock_ = 0;
    std::vector<uint8_t> keep_, w1_;
};

// The flat grid's cell under pixel (px, py), as an offset (dm, dn) from the tile whose flat diamond has its top corner
// at (topX, topY) and half width hw (half height hw / 2): tile (tx + dm, ty + dn). Diamond centres sit at
// (topX + hw*dm, topY + hw/2 + hw/2*dn) with dm + dn even. A pixel on a shared edge goes to the diamond whose LEFT edge
// it is (its upper-left or lower-left edge): the engine's raster fills a diamond's left edges and leaves its right
// edges to the neighbour (measured on both edge directions: a coast tile's upper-right edge keeps the ocean tile's
// paint, an ocean tile's upper-left edge keeps its own over the tile drawn before it).
inline void Cell(int topX, int topY, int hw, int px, int py, int* dm, int* dn)
{
    const int dx = px - topX, dy2 = 2 * (py - topY) - hw;          // dy2 = 2 * (py - centre y)
    const int S = static_cast<int>(2 * FloorDiv(int64_t{ dx } + dy2 + hw, 2 * int64_t{ hw }));   // s = dm + dn: a tie (an upper-left edge) goes up
    const int T = static_cast<int>(2 * CeilDiv(int64_t{ dy2 } - dx - hw, 2 * int64_t{ hw }));    // t = dn - dm: a tie (a lower-left edge) goes down
    *dm = (S - T) / 2;
    *dn = (S + T) / 2;
}

class Clip {
public:
    // The shore-water records the take-back consults (none: only ocean tiles count).
    void UseShore(const Shore* s) { shore_ = s; }

    // Before the overlay blit. q = the tile's (lifted) corners; centre = its lifted mesh centre ([ebp-0x188]); sprY =
    // the blit's y; lift = the tile's mean corner lift ([ebp-0x40]), so the flat top corner is (q[top].x, sprY + lift);
    // (tx, ty) = the tile; gridTop = where the view's own grid puts that flat top (MapWin_tile_to_pixel's row term,
    // null when the caller did not place the tile on the view grid). False = nothing to do (no sea nearby, an unusable
    // canvas, diamond or centre, no memory, or the tile drawn off the view grid): run the blit and skip AfterBlit.
    //
    // Off the grid: the caller places a tile with its corners' mean altitude as MapWin_get_alt 0x46FE70 first COMPUTES
    // it, unclamped, while the tile's own mean ([ebp-0x40]) is re-read from the altitude cache, which keeps a corner at
    // most 127 px. On the first draw after the cache is reset (each zoom change) a tile with a corner above 127 px is
    // therefore drawn shifted against its neighbours (the next draw is on the grid again), and sprY + lift is not
    // where the sea is: the view's grid is. A tile further off the grid than half a tile's height was not placed on
    // it (no such caller is known) and is left as the base game draws it.
    bool BeforeBlit(const Canvas& c, const Pt* q, Pt centre, int sprY, int lift, const Map& m, int tx, int ty,
                    const int* gridTop = nullptr)
    {
        armed_ = false;
        if (!c.data || c.stride <= 0 || c.w <= 0 || c.h <= 0 || c.stride < c.w || !Sane(q)) return false;
        if (gridTop) {      // the flat grid is the view's: where the neighbours, and the sea, are
            const int64_t off = static_cast<int64_t>(sprY) + lift - *gridTop;
            if (off < -(q[kTop].x - q[kLeft].x) / 2 || off > (q[kTop].x - q[kLeft].x) / 2) return false;
        }
        if (centre.x != q[kTop].x || centre.y < -0x100000 || centre.y > 0x100000) return false;
        if (lift < -0x100000 || lift > 0x100000 || sprY < -0x100000 || sprY > 0x100000) return false;
        bool sea = false;   // any ocean the overhang can reach or that a neighbour's shore water can come from
        for (int dn = -4; dn <= 1 && !sea; ++dn)
            for (int dm = -3; dm <= 3 && !sea; ++dm)
                if (((dm + dn) & 1) == 0 && !(dm == 0 && dn == 0)) sea = Ocean(m, tx + dm, ty + dn) == 1;
        if (!sea) return false;
        x0_ = q[kLeft].x < 0 ? 0 : q[kLeft].x;
        x1_ = q[kRight].x > c.w - 1 ? c.w - 1 : q[kRight].x;
        if (x0_ > x1_) return false;
        y0_ = (sprY < q[kTop].y ? sprY : q[kTop].y) - 2;      // the scaled blit can round a row up
        if (y0_ < 0) y0_ = 0;
        y1_ = -1;
        for (int x = x0_; x <= x1_; ++x) {                   // rows y0_..paint top are kept: the boundary row too
            const int e = PaintTopRow(q, centre, x);
            if (e > y1_) y1_ = e;
        }
        if (y1_ > c.h - 1) y1_ = c.h - 1;
        if (y1_ < y0_) return false;
        const int cw = x1_ - x0_ + 1;
        try {
            save_.resize(static_cast<size_t>(cw) * static_cast<size_t>(y1_ - y0_ + 1));
        } catch (const std::bad_alloc&) {
            save_.clear();
            return false;
        }
        for (int y = y0_; y <= y1_; ++y)                       // the rectangle above the edges, a row at a time
            memcpy(&save_[static_cast<size_t>(y - y0_) * cw], c.data + x0_ + static_cast<size_t>(y) * c.stride, cw);
        c_ = c;
        for (int i = 0; i < 4; ++i) q_[i] = q[i];
        centre_ = centre;
        topX_ = q[kTop].x; topY_ = gridTop ? *gridTop : sprY + lift; hw_ = q[kTop].x - q[kLeft].x;
        off_ = sprY + lift - topY_;
        m_ = m; tx_ = tx; ty_ = ty;
        armed_ = true;
        return true;
    }

    // After the blit (same canvas): the overlay pixels above the tile's own upper edges that lie over a sea tile go back
    // to what was there before. Returns how many.
    int AfterBlit(const Canvas& c)
    {
        if (!armed_) return 0;
        armed_ = false;
        if (c.data != c_.data || c.stride != c_.stride || c.w != c_.w || c.h != c_.h) return 0;
        const Shore::Rec* up[3];
        const int nup = shore_ ? shore_->Upper(c, m_, q_, off_, tx_, ty_, up) : 0;
        const int cw = x1_ - x0_ + 1;
        int restored = 0;
        for (int x = x0_; x <= x1_; ++x) {
            int last = PaintTopRow(q_, centre_, x);
            if (last > y1_) last = y1_;
            for (int y = y0_; y <= last; ++y) {
                uint8_t& d = c.data[x + static_cast<size_t>(y) * c.stride];
                const uint8_t was = save_[static_cast<size_t>(y - y0_) * cw + (x - x0_)];
                if (d == was) continue;
                int dm, dn;
                Cell(topX_, topY_, hw_, x, y, &dm, &dn);
                bool water = (dm || dn) && Ocean(m_, tx_ + dm, ty_ + dn) == 1;
                for (int i = 0; i < nup && !water; ++i) water = up[i]->Is(x, y, was);
                if (water) {
                    d = was;
                    ++restored;
                }
            }
        }
        return restored;
    }

private:
    Canvas c_{};
    Pt q_[4]{};
    Pt centre_{};
    Map m_{};
    const Shore* shore_ = nullptr;
    int tx_ = 0, ty_ = 0, topX_ = 0, topY_ = 0, hw_ = 2, off_ = 0;
    int x0_ = 0, x1_ = -1, y0_ = 0, y1_ = -1;
    bool armed_ = false;
    std::vector<uint8_t> save_;                                // reused: its capacity stays between tiles
};

} // namespace coastclip
