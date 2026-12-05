// Self-test harness for thinkerchain_core.h (tests\test_thinker_chain.py builds and runs it once per module).
// Drives the REAL generated chain table (thinker_sites.h) through every state a chained site can be in, over a fake
// image -- no process memory, no writes. Prints "PASS <name>" / "FAIL <name> <detail>" per check, and one
// "IMAGE <id> <base> <tail> <counter> <hex>" line per chain: the trampoline exactly as InstallChain builds it, which the
// Python side runs under Unicorn.
#include <cstdio>
#include <map>
#include <string>
#include <vector>

#include "../../src/uimod/src/thinkerchain_core.h"

namespace {

using namespace thinkerchain;

constexpr uint32_t kThLo = 0x10000000, kThHi = 0x10200000;
constexpr uint32_t kThinkerFn = 0x10012340;        // "Thinker's function" inside the fake thinker.dll
constexpr uint32_t kOutside = 0x20000000;          // a call target in neither our cave nor thinker.dll

struct Image {
    std::map<uint32_t, std::vector<uint8_t>> regions;
    uint8_t* At(uint32_t va, uint32_t len)
    {
        auto it = regions.upper_bound(va);
        if (it == regions.begin()) return nullptr;
        --it;
        if (va < it->first || va + len > it->first + it->second.size()) return nullptr;
        return it->second.data() + (va - it->first);
    }
    void Put(uint32_t va, const uint8_t* b, uint32_t n) { regions[va].assign(b, b + n); }
};

const uint8_t* Read(void* ctx, uint32_t va, uint32_t len) { return static_cast<Image*>(ctx)->At(va, len); }

void Check(const std::string& name, bool ok, const std::string& detail = "")
{
    std::printf("%s %s %s\n", ok ? "PASS" : "FAIL", name.c_str(), ok ? "" : detail.c_str());
}

const char* Name(Decision d)
{
    switch (d) {
    case Decision::Chain: return "chain";
    case Decision::Untouched: return "untouched";
    case Decision::NotCall: return "notcall";
    case Decision::Foreign: return "foreign";
    case Decision::NoCave: return "nocave";
    case Decision::Drift: return "drift";
    case Decision::Setup: return "setup";
    default: return "notail";
    }
}

// The site region (the engine's argument setup, then a call to `target`), plus (when `cave`) our thunk and core.
Image Build(const Chain& c, uint32_t target, bool cave, bool drift = false, uint8_t opcode = 0xE8, int setupDrift = 0)
{
    Image img;
    const Setup* st = SetupOf(c.site_va);
    std::vector<uint8_t> site(st ? st->bytes : nullptr, st ? st->bytes + st->len : nullptr);
    if (setupDrift == 1 && !site.empty()) site[site.size() - 3] ^= 0xFF;   // e.g. a rewritten push
    if (setupDrift == 2 && !site.empty()) site[0] ^= 0xFF;                 // the first byte the row covers
    const uint32_t start = c.site_va - static_cast<uint32_t>(site.size());
    site.push_back(opcode);
    const int32_t rel = static_cast<int32_t>(target - (c.site_va + 5));
    const uint8_t* r = reinterpret_cast<const uint8_t*>(&rel);
    site.insert(site.end(), r, r + 4);
    img.Put(start, site.data(), static_cast<uint32_t>(site.size()));
    if (cave) {
        img.Put(c.thunk_va, c.thunk_bytes, c.thunk_len);
        std::vector<uint8_t> core(c.core_bytes, c.core_bytes + c.core_len);
        if (drift) core[0] ^= 0xFF;
        img.Put(c.core_va, core.data(), c.core_len);
    }
    return img;
}

Decision Run(const Chain& c, Image& img, bool thinkerLoaded, uint32_t* tail)
{
    View v;
    v.read = &Read;
    v.ctx = &img;
    v.thinkerLo = thinkerLoaded ? kThLo : 0;
    v.thinkerHi = thinkerLoaded ? kThHi : 0;
    return Decide(c, v, tail);
}

void Expect(const Chain& c, const char* state, Decision got, Decision want)
{
    Check(std::string("decide_") + c.id + "_" + state, got == want, std::string("got ") + Name(got) + " want " + Name(want));
}

} // namespace

int main()
{
    for (uint32_t i = 0; i < kNumChains; ++i) {
        const Chain& c = kChains[i];
        uint32_t tail = 0;
        {   // any Thinker build: Thinker's call at the site, our cave present
            Image img = Build(c, kThinkerFn, true);
            Expect(c, "thinker_call", Run(c, img, true, &tail), Decision::Chain);
            Check(std::string("tail_is_thinkers_") + c.id, tail == kThinkerFn);
        }
        {   // the site still calls our thunk (Thinker left it alone, or no Thinker at all)
            Image img = Build(c, c.thunk_va, true);
            Expect(c, "untouched", Run(c, img, true, nullptr), Decision::Untouched);
            Image img2 = Build(c, c.thunk_va, true);
            Expect(c, "no_thinker_untouched", Run(c, img2, false, nullptr), Decision::Untouched);
        }
        {   // no thinker.dll loaded: a call that would be Thinker's is foreign
            Image img = Build(c, kThinkerFn, true);
            Expect(c, "no_thinker_foreign", Run(c, img, false, nullptr), Decision::Foreign);
        }
        {   // a call target outside thinker.dll and our cave (another mod)
            Image img = Build(c, kOutside, true);
            Expect(c, "outside_target", Run(c, img, true, nullptr), Decision::Foreign);
            Image img2 = Build(c, c.native_va, true);       // the engine's own callee (no patch of ours on disk)
            Expect(c, "engine_target", Run(c, img2, true, nullptr), Decision::Foreign);
        }
        {   // not a call
            Image img = Build(c, kThinkerFn, true, false, 0xE9);
            Expect(c, "jmp_not_call", Run(c, img, true, nullptr), Decision::NotCall);
        }
        {   // an exe without our cave; a cave whose bytes drifted from the table
            Image img = Build(c, kThinkerFn, false);
            Expect(c, "no_cave", Run(c, img, true, nullptr), Decision::NoCave);
            Image img2 = Build(c, kThinkerFn, true, true);
            Expect(c, "drift", Run(c, img2, true, nullptr), Decision::Drift);
        }
        {   // the engine's argument setup before the call rewritten
            Image img = Build(c, kThinkerFn, true, false, 0xE8, 1);
            Expect(c, "setup_rewritten", Run(c, img, true, nullptr), Decision::Setup);
            Image img2 = Build(c, kThinkerFn, true, false, 0xE8, 2);
            Expect(c, "setup_first_byte", Run(c, img2, true, nullptr), Decision::Setup);
            Check(std::string("setup_entry_") + c.id, SetupOf(c.site_va) != nullptr);
        }
        {   // a table whose tail offset matches no fixup
            Chain bad = c;
            bad.tail_off = 0xFFFF;
            Image img = Build(bad, kThinkerFn, true);
            Expect(bad, "no_tail", Run(bad, img, true, nullptr), Decision::NoTail);
        }
        {   // the images: witness first; every rel32 re-aimed for the form
            const uint32_t base = 0x05000000, tl = 0x06000000, counter = 0x07000000;
            const bool font = c.site_va == kFontSite;
            const Form forms[2] = { font ? Form::Core : Form::ThunkTail, Form::CallThenCore };
            for (int fi = 0; fi < (font ? 2 : 1); ++fi) {
                const Form f = forms[fi];
                const char* fname = f == Form::Core ? "core" : f == Form::CallThenCore ? "callcore" : "tail";
                const std::string tag = std::string(c.id) + "." + fname;
                std::vector<uint8_t> out(ImageLen(c, f));
                Check("short_buffer_refused_" + tag, !BuildImage(c, f, base, tl, counter, out.data(), ImageLen(c, f) - 1));
                Check("image_built_" + tag, BuildImage(c, f, base, tl, counter, out.data(), static_cast<uint32_t>(out.size())));
                uint32_t ctr;
                memcpy(&ctr, out.data() + 2, 4);
                Check("witness_prefix_" + tag, out[0] == 0xFF && out[1] == 0x05 && ctr == counter);
                auto dest = [&](uint32_t off) {
                    int32_t rel;
                    memcpy(&rel, out.data() + off, 4);
                    return base + off + 4 + static_cast<uint32_t>(rel);
                };
                bool fixOk = true;
                const uint32_t pre = kWitnessLen + (f == Form::CallThenCore ? kCallHeadLen : 0);
                if (f == Form::CallThenCore) fixOk &= dest(kWitnessLen + kCallHeadRel) == tl;
                for (uint32_t k = 0; k < c.nfixups; ++k) {
                    const Fixup& x = c.fixups[k];
                    if (f == Form::ThunkTail) {
                        if (x.off < c.prelude_len) fixOk &= dest(pre + x.off) == x.target;
                        continue;
                    }
                    const uint32_t want = x.off != c.tail_off ? x.target : f == Form::CallThenCore ? c.native_va : tl;
                    fixOk &= dest(pre + x.off) == want;
                }
                if (f == Form::ThunkTail) fixOk &= out[pre + c.prelude_len] == 0xE9 && dest(pre + c.prelude_len + 1) == tl;
                Check("fixups_reaimed_" + tag, fixOk);
                std::printf("IMAGE %s %08X %08X %08X ", tag.c_str(), base, tl, counter);
                for (uint8_t b : out) std::printf("%02X", b);
                std::printf("\n");
            }
            if (!font) {   // the ThunkTail shape: each copy of the eco chain breaks exactly ONE clause and is refused
                std::vector<uint8_t> out(ImageLen(c, Form::ThunkTail) + 1);
                const uint32_t cap = static_cast<uint32_t>(out.size());
                Check(std::string("tail_shape_real_chain_accepted_") + c.id,
                      BuildImage(c, Form::ThunkTail, base, tl, counter, out.data(), cap));
                auto refused = [&](const char* clause, const Chain& x) {
                    Check(std::string("tail_shape_refuses_") + clause + "_" + c.id,
                          !BuildImage(x, Form::ThunkTail, base, tl, counter, out.data(), cap));
                };
                std::vector<uint8_t> t0(c.thunk_bytes, c.thunk_bytes + c.thunk_len);
                t0[0] = 0x90;                                        // not a call
                Chain notCall = c;
                notCall.thunk_bytes = t0.data();
                refused("not_a_call", notCall);
                std::vector<uint8_t> t1(c.thunk_bytes, c.thunk_bytes + c.prelude_len);   // a 6-byte prelude, the
                t1.push_back(0x90);                                                   // jmp after it as before
                t1.insert(t1.end(), c.thunk_bytes + c.prelude_len, c.thunk_bytes + c.thunk_len);
                Chain longPrelude = c;
                longPrelude.thunk_bytes = t1.data();
                longPrelude.prelude_len = c.prelude_len + 1;
                longPrelude.thunk_len = c.thunk_len + 1;
                refused("prelude_not_5", longPrelude);
                Fixup noCallFix[8];
                uint32_t nf = 0;
                for (uint32_t k = 0; k < c.nfixups && nf < 8; ++k)
                    if (c.fixups[k].off != 1) noCallFix[nf++] = c.fixups[k];
                Chain unfixed = c;
                unfixed.fixups = noCallFix;
                unfixed.nfixups = nf;
                refused("call_not_reaimed", unfixed);
                std::vector<uint8_t> t2(c.thunk_bytes, c.thunk_bytes + c.thunk_len);
                t2[c.prelude_len] = 0x90;                            // no jmp after the prelude
                Chain noJmp = c;
                noJmp.thunk_bytes = t2.data();
                refused("no_jmp", noJmp);
                Chain longThunk = c;
                longThunk.thunk_len = c.thunk_len + 1;               // the bytes stay; only the length disagrees
                refused("thunk_len", longThunk);
                Chain offSite = c;
                offSite.site_va = kFontSite;
                refused("off_the_text_site", offSite);
                Chain tailInPrelude = c;
                tailInPrelude.tail_off = 1;
                refused("tail_in_prelude", tailInPrelude);
            }
            if (font) {
                std::vector<uint8_t> out(ImageLen(c, Form::ThunkTail));
                Check(std::string("tail_refused_off_the_text_site_") + c.id,
                      !BuildImage(c, Form::ThunkTail, base, tl, counter, out.data(), static_cast<uint32_t>(out.size())));
            }
            if (!font) {
                std::vector<uint8_t> out(ImageLen(c, Form::CallThenCore));
                Check(std::string("callcore_refused_off_the_font_site_") + c.id,
                      !BuildImage(c, Form::CallThenCore, base, tl, counter, out.data(), static_cast<uint32_t>(out.size())));
            }
            Check(std::string("form_") + c.id, font ? FormOf(c, true) == Form::Core && FormOf(c, false) == Form::CallThenCore
                                                    : FormOf(c, true) == Form::ThunkTail && FormOf(c, false) == Form::ThunkTail);
        }
    }
    {   // the build date: __DATE__, optionally with __TIME__; anything else is 0
        const char* bad[] = { "", "Nov 21 2026x", "Nvv 21 2026", "Nov 32 2026", "Nov  0 2026", "Nov 21 20x6", "Nov21 2026",
                              "November 21 2026", "21 Nov 2026", "Nov 21 2026 junk", "Nov 21 2026 12:34:5x",
                              "Nov 21 2026 12-34-56", "Nov 21 2026 " };
        bool ok = ParseBuildDate("Nov 21 2026", 64) == 20261121 && ParseBuildDate("Dec  1 2026", 64) == 20261201 &&
                  ParseBuildDate("Jan 31 2027 23:59:59", 64) == 20270131;
        for (const char* s : bad) ok &= ParseBuildDate(s, 64) == 0;
        const char unterminated[11] = { 'N', 'o', 'v', ' ', '2', '1', ' ', '2', '0', '2', '6' };
        ok &= ParseBuildDate(unterminated, sizeof unterminated) == 0 && ParseBuildDate(nullptr, 64) == 0;
        Check("build_date", ok);
    }
    {   // recognition: releases from the first that carries the PR, develop builds from its merge date
        const auto rel = [](const char* s) { return s; };
        const bool rules =
            PlacesBaseText(rel("Thinker Mod v5.6"), 0, "5.6", 20261205) && PlacesBaseText(rel("Thinker Mod v5.7"), 0, "5.6", 0) &&
            PlacesBaseText(rel("Thinker Mod v6.0"), 0, "5.6", 0) && !PlacesBaseText(rel("Thinker Mod v5.5"), 20991231, "5.6", 20261205) &&
            PlacesBaseText(rel("Thinker Mod develop build"), 20261205, "5.6", 20261205) &&
            !PlacesBaseText(rel("Thinker Mod develop build"), 20261204, "5.6", 20261205) &&
            !PlacesBaseText(rel("Thinker Mod develop build"), 0, "5.6", 20261205) &&
            !PlacesBaseText(rel("Something else"), 20991231, "5.6", 20261205);
        Check("recognition_rules", rules);
        Check("recognition_plain_releases_only", !PlacesBaseText("Thinker Mod v5.6-rc1", 0, "5.6", 0) &&
                                                  !PlacesBaseText("Thinker Mod v5.6 beta", 0, "5.6", 0) &&
                                                  PlacesBaseText("Thinker Mod v5.6.1", 0, "5.6", 0) &&
                                                  !PlacesBaseText(nullptr, 20991231, "5.6", 20261205));
        const bool none = !PlacesBaseText(rel("Thinker Mod v99.9"), 20991231) &&
                          !PlacesBaseText(rel("Thinker Mod develop build"), 20991231) &&
                          !PlacesBaseText(rel("Thinker Mod v5.5"), 0);
        Check("recognition_matches_nothing_today", none);
    }
    {   // the witness: one "has not run yet" after an idle visit, one "ran" when it has, nothing more
        WitnessState s;
        const bool a = Witness(0, s) == Report::NotYet;
        const bool b = Witness(0, s) == Report::None;
        const bool c = Witness(3, s) == Report::Ran;
        const bool d = Witness(9, s) == Report::None && Witness(0, s) == Report::None;
        Check("witness_idle_then_ran", a && b && c && d);
        WitnessState t;
        const bool e = Witness(1, t) == Report::Ran && Witness(0, t) == Report::None && Witness(5, t) == Report::None;
        Check("witness_ran_first_never_idle", e);
        Check("enlarged_gate", Enlarged(17, 805) && !Enlarged(16, 758) && !Enlarged(16, 900) && !Enlarged(40, 758) &&
                                   !Enlarged(25, 0));
    }
    return 0;
}
