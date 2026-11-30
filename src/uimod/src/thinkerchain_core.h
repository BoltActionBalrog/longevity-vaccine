// thinkerchain_core.h -- the two CHAINED base-screen sites of the "apply after Thinker" pass (thinkercompat.cpp
// InstallChain), as pure functions over any view of the image: whether a site is chained, the trampoline image,
// and the witness report. Pure: no windows.h, no writes, no globals. work\tests\thinkerchain_selftest.cpp drives the
// REAL generated table (thinker_sites.h); work\tests\test_thinker_chain.py runs the images it builds under Unicorn.
//
// A chain needs no address inside thinker.dll: Thinker's function is read from the E8 Thinker left at the engine site,
// and the engine call site fixes its contract (thiscall, the same arguments, callee cleanup) -- a Thinker function
// that broke it would crash the game without us. So the chains run beside ANY Thinker build (owner 2026-11-21,
// design A D3 option b, inventory row 7); what a future Thinker can do is stop reaching the site, which the
// witness reports (it cannot be repaired at run time).
//
// Trampoline images (all start with the witness `inc dword ptr [counter]`), by site (owner 2026-11-21):
//   Core          [our thunk minus its final jmp][our core]; every rel32 kept except the tail, which now enters
//                 Thinker's function. The font site where Thinker's function should get our scaled font: the pinned
//                 build (thinkertext.cpp re-anchors Thinker's lines) and builds that place their own lines.
//   CallThenCore  the font site on any other build: call Thinker's function with the engine's own arguments (its
//                 satellite lines keep the native font their native 14-px pitch was made for), then run our thunk
//                 and core into the ENGINE's Buffer_set_font, so the engine's own farm text gets our scaled font.
//   ThunkTail     the eco-damage site: our thunk's call into thunk_bw_xy_core (x, y scaled in place on the stack),
//                 then `jmp` Thinker's function, which returns straight to the engine (callee cleanup). No shared
//                 return-address slot, so nothing Thinker's function calls can disturb it.
#pragma once

#include <cstdint>
#include <cstring>
#include <initializer_list>

#include "thinkercheck_core.h"   // Label, ParseLabel, ParseVersionString, CompareVersions
#include "thinkersites_core.h"   // View, InThinker, Rel32Target (and thinker_sites.h)

namespace thinkerchain {

using namespace thinker_sites;
using thinkersites::View;

enum class Decision {
    Chain,       // the site calls into thinker.dll, its argument setup is the engine's, our thunk + core are present
    Untouched,   // the site still calls our thunk (Thinker left it alone): nothing to do
    NotCall,     // the site is not an E8 (or not readable)
    Foreign,     // the site calls something that is neither our thunk nor thinker.dll
    NoCave,      // our thunk / core are not mapped (an exe without our code cave)
    Drift,       // our thunk / core bytes differ from the generated table
    NoTail,      // the table carries no fixup at tail_off
    Setup,       // the engine's argument setup before the site is not the bytes the contract rests on
};

// The instructions that build the call's arguments right before each chained site (pristine exe = baked exe; no
// Thinker build writes them). The contract our core relies on (which stack slot is x, y, the font) rests on these as
// much as on the E8, so a chain is built only when they are the engine's own. A chain with no entry is not built.
// Deliberately strict: the rows also cover instructions the core does not read (the eco row's strlen call and buffer
// push); a Thinker that rewrote one of them loses the chain, which is the safe outcome.
struct Setup { uint32_t site_va; uint32_t len; uint8_t bytes[19]; };
constexpr Setup kSetups[] = {
    { 0x0040F8F8, 15, { 0x6A, 0x00, 0x6A, 0x00, 0x6A, 0x00, 0x50, 0x8B, 0xCE, 0x83, 0xEF, 0x02, 0x83, 0xC3, 0x02 } },
    { 0x00415AD8, 19, { 0x52, 0xE8, 0x15, 0xF9, 0x22, 0x00, 0x83, 0xC4, 0x04, 0x8B, 0xCE, 0x50, 0x57, 0x53, 0x68,
                        0xA0, 0x86, 0x9B, 0x00 } },
};

inline const Setup* SetupOf(uint32_t siteVa)
{
    for (const Setup& s : kSetups)
        if (s.site_va == siteVa) return &s;
    return nullptr;
}

inline Decision Decide(const Chain& c, const View& v, uint32_t* tail)
{
    const uint8_t* site = v.read(v.ctx, c.site_va, 5);
    if (!site || site[0] != 0xE8) return Decision::NotCall;
    const uint32_t tgt = thinkersites::Rel32Target(site, c.site_va);
    if (tgt == c.thunk_va) return Decision::Untouched;
    if (!thinkersites::InThinker(v, tgt)) return Decision::Foreign;
    const Setup* setup = SetupOf(c.site_va);
    const uint8_t* before = setup ? v.read(v.ctx, c.site_va - setup->len, setup->len) : nullptr;
    if (!before || memcmp(before, setup->bytes, setup->len) != 0) return Decision::Setup;
    const uint8_t* thunk = v.read(v.ctx, c.thunk_va, c.thunk_len);
    const uint8_t* core = v.read(v.ctx, c.core_va, c.core_len);
    if (!thunk || !core) return Decision::NoCave;
    if (memcmp(thunk, c.thunk_bytes, c.thunk_len) != 0 || memcmp(core, c.core_bytes, c.core_len) != 0)
        return Decision::Drift;
    bool tailSeen = false;
    for (uint32_t k = 0; k < c.nfixups; ++k) tailSeen |= c.fixups[k].off == c.tail_off;
    if (!tailSeen) return Decision::NoTail;
    if (tail) *tail = tgt;
    return Decision::Chain;
}

// `inc dword ptr [counter]`: the chain's run count. Entered by a CALL, so no flag is live; no register is touched.
constexpr uint32_t kWitnessLen = 6;

constexpr uint32_t kFontSite = 0x0040F8F8;   // BaseWin_draw_farm: Buffer_set_font(this, font, 0, 0, 0)
constexpr uint32_t kTextSite = 0x00415AD8;   // BaseWin_draw_misc: Buffer_write_l_3(this, str, x, y, len)

enum class Form { Core, CallThenCore, ThunkTail };

inline Form FormOf(const Chain& c, bool fontToThinker)
{
    if (c.site_va == kTextSite) return Form::ThunkTail;
    if (c.site_va == kFontSite && !fontToThinker) return Form::CallThenCore;
    return Form::Core;
}

// CallThenCore's head: push ecx (this); four times `push dword ptr [esp+0x14]` (the four stack arguments, in order);
// call Thinker's function (thiscall, callee cleanup: the copies go); pop ecx. The stack is then as at entry.
constexpr uint8_t kCallHead[] = {
    0x51, 0xFF, 0x74, 0x24, 0x14, 0xFF, 0x74, 0x24, 0x14, 0xFF, 0x74, 0x24, 0x14, 0xFF, 0x74, 0x24, 0x14,
    0xE8, 0x00, 0x00, 0x00, 0x00, 0x59,
};
constexpr uint32_t kCallHeadLen = sizeof kCallHead;
constexpr uint32_t kCallHeadRel = 18;        // the call's rel32

inline uint32_t ImageLen(const Chain& c, Form f)
{
    switch (f) {
    case Form::CallThenCore: return kWitnessLen + kCallHeadLen + c.prelude_len + c.core_len;
    case Form::ThunkTail: return kWitnessLen + c.prelude_len + 5;
    default: return kWitnessLen + c.prelude_len + c.core_len;
    }
}

inline void PutRel(uint8_t* out, uint32_t off, uint32_t base, uint32_t target)
{
    const int32_t rel = static_cast<int32_t>(target - (base + off + 4));
    memcpy(out + off, &rel, 4);
}

// The trampoline as it runs at `base`; `tail` is Thinker's function. False when `cap` is short or the chain does not
// have the shape the form needs (ThunkTail: the eco site, a 5-byte prelude that is one E8 re-aimed by a fixup at
// offset 1, then a 5-byte jmp, the tail fixup outside the prelude; CallThenCore: the font site only).
inline bool BuildImage(const Chain& c, Form form, uint32_t base, uint32_t tail, uint32_t counter, uint8_t* out,
                       uint32_t cap)
{
    if (cap < ImageLen(c, form)) return false;
    if (form == Form::CallThenCore && c.site_va != kFontSite) return false;
    if (form == Form::ThunkTail) {   // the eco site only, whose thunk CALLs the xy core and whose dropped core's only
                                     // work after the call is a descale of an eax the engine never reads (0x415ADD)
        bool callFixed = false;
        for (uint32_t k = 0; k < c.nfixups; ++k) callFixed |= c.fixups[k].off == 1;
        if (c.site_va != kTextSite || c.prelude_len != 5 || c.thunk_bytes[0] != 0xE8 || !callFixed ||
            c.thunk_len != c.prelude_len + 5 || c.thunk_bytes[c.prelude_len] != 0xE9 || c.tail_off < c.prelude_len)
            return false;
    }
    out[0] = 0xFF;
    out[1] = 0x05;
    memcpy(out + 2, &counter, 4);
    uint32_t pos = kWitnessLen;
    if (form == Form::CallThenCore) {
        memcpy(out + pos, kCallHead, kCallHeadLen);
        PutRel(out, pos + kCallHeadRel, base, tail);
        pos += kCallHeadLen;
    }
    memcpy(out + pos, c.thunk_bytes, c.prelude_len);
    if (form == Form::ThunkTail) {
        out[pos + c.prelude_len] = 0xE9;
        PutRel(out, pos + c.prelude_len + 1, base, tail);
        for (uint32_t k = 0; k < c.nfixups; ++k)
            if (c.fixups[k].off < c.prelude_len) PutRel(out, pos + c.fixups[k].off, base, c.fixups[k].target);
        return true;
    }
    memcpy(out + pos + c.prelude_len, c.core_bytes, c.core_len);
    for (uint32_t k = 0; k < c.nfixups; ++k) {
        const Fixup& f = c.fixups[k];
        uint32_t target = f.target;
        if (f.off == c.tail_off) target = form == Form::CallThenCore ? c.native_va : tail;
        PutRel(out, pos + f.off, base, target);
    }
    return true;
}

// ---- does this Thinker place its own base-screen lines? (the base-text PR) -------------------------------------
// Read from Thinker's own two strings in the game (EngineVersion 0x691870 = MOD_VERSION, EngineDate 0x691874 =
// MOD_DATE, both stored at the end of its DllMain). A release counts from the first release that carries the PR;
// a develop build counts when its date is on or after the PR's merge date. NEITHER EXISTS YET: "" and 0 match
// nothing, so every off-pin build is CallThenCore until these are set. MOD_DATE is the compiler's __DATE__: a build
// of old source compiled after the merge date passes (owner accepted: the cost is overlapping satellite lines).
constexpr char kBaseTextFirstRelease[] = "";   // e.g. "5.6"
constexpr int kBaseTextMergeDate = 0;          // yyyymmdd, e.g. 20261205

// "Mmm dd yyyy" (__DATE__; dd space-padded below 10), or that and " hh:mm:ss" (a debug build) -> yyyymmdd, 0 when
// `s` is anything else. `n` bytes may be read; the string must end inside them.
inline int ParseBuildDate(const char* s, size_t n)
{
    if (!s) return 0;
    size_t len = 0;
    while (len < n && s[len]) ++len;
    if (len == n || (len != 11 && len != 20)) return 0;
    if (len == 20 && !(s[11] == ' ' && s[14] == ':' && s[17] == ':')) return 0;
    static const char kMonths[] = "JanFebMarAprMayJunJulAugSepOctNovDec";
    int month = 0;
    for (int m = 0; m < 12; ++m)
        if (memcmp(s, kMonths + 3 * m, 3) == 0) month = m + 1;
    auto digit = [](char ch) { return ch >= '0' && ch <= '9'; };
    if (!month || s[3] != ' ' || !(digit(s[4]) || s[4] == ' ') || !digit(s[5]) || s[6] != ' ') return 0;
    for (int k = 7; k < 11; ++k)
        if (!digit(s[k])) return 0;
    if (len == 20)
        for (int k : { 12, 13, 15, 16, 18, 19 })
            if (!digit(s[k])) return 0;
    const int day = (s[4] == ' ' ? 0 : (s[4] - '0') * 10) + (s[5] - '0');
    const int year = (s[7] - '0') * 1000 + (s[8] - '0') * 100 + (s[9] - '0') * 10 + (s[10] - '0');
    if (day < 1 || day > 31) return 0;
    return year * 10000 + month * 100 + day;
}

// `version` is Thinker's MOD_VERSION as read: a terminated string within its first 65 bytes. A release counts only
// when it is exactly "Thinker Mod v<d>(.<d>)*": a suffix such as "-rc1" or " beta" may predate the PR.
inline bool PlacesBaseText(const char* version, int buildDate, const char* firstRelease, int mergeDate)
{
    const thinkercheck::Label l = thinkercheck::ParseLabel(version, 65);
    if (l.kind == thinkercheck::LabelKind::Version) {
        if (strlen(version) != strlen("Thinker Mod v") + strlen(l.version)) return false;
        const thinkercheck::Label first = thinkercheck::ParseVersionString(firstRelease);
        return first.kind == thinkercheck::LabelKind::Version && thinkercheck::CompareVersions(l, first) >= 0;
    }
    if (l.kind == thinkercheck::LabelKind::Develop) return mergeDate > 0 && buildDate >= mergeDate;
    return false;
}

inline bool PlacesBaseText(const char* version, int buildDate)
{
    return PlacesBaseText(version, buildDate, kBaseTextFirstRelease, kBaseTextMergeDate);
}

// The witness is read when the player leaves a base screen that was drawn ENLARGED (the only state in which the
// chains change anything); never on a draw path.
inline bool Enlarged(int g, int canvasW) { return g > 16 && canvasW > 758; }

struct WitnessState { bool ranReported = false; bool idleReported = false; };
enum class Report { None, Ran, NotYet };

// At most one "ran" and one "has not run yet" line per chain per session: "has not run yet" after the first enlarged
// visit that did not reach it, "ran" the first time it has.
inline Report Witness(uint32_t runs, WitnessState& s)
{
    if (runs > 0) {
        if (s.ranReported) return Report::None;
        s.ranReported = true;
        return Report::Ran;
    }
    if (s.idleReported || s.ranReported) return Report::None;
    s.idleReported = true;
    return Report::NotYet;
}

} // namespace thinkerchain
