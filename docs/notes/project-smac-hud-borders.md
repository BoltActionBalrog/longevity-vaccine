---
name: project-smac-hud-borders
description: HUD console borders (1.0.4, CLOSED): gold rules, box frames, MENU/COMMLINK plates, unit-row arrows, text clips and the HQ-report flush -- laws, tables, tests, the owner's accepted trades
type: project
---

CLOSED 2026-12-29 (shipped in 1.0.4). An owner-requested audit of every console border against vanilla x g/16 at 13 resolutions (findings P1-P12; P1 was not a defect) and three fixes, each one audited by a separate reviewer and confirmed in game at the 13-size sweep (12 common sizes + 1280x832 for g = 17) on PRACX and PRACX + Thinker.

**What was wrong (above native scale only; g <= 16 is a native no-op throughout).** console2_A.pcx frames the panels with 1-px gold rules (dither pair 15 / 139). The strip is the GDI stretch of the pcx, so a 1-px texel lands on 1, 2 or 3 device lines by phase, and MainWin_tile_panels' re-tile (each panel inset by 1 px) covered all but the ring line of a rule on a ring: one screen showed vanilla's equal 1-px rules at 1, 2 and 3 px, some went missing (the centre top line at 1920x1080 in 1.0.3; H188 at g = 17), and pairs were asymmetric. The box frames, MENU / COMMLINK bands and unit-row arrows sat off-centre by rounding. With an HQ report open (F2-F8), ReportIf_console_chrome's green ring (on each panel rect, law report_ring_segments) sat 1 px from the vanilla-flush gold rules at many g: a doubled border (shipped in 1.0.3).

**The laws (scaling_laws.py is the source of truth).**
- Gold rules: hud_rule_bands / hud_rule_axis / hud_rule_bounds / hud_rule_ops / hud_rule_band_restore / hud_rule_right_edge / hud_rule_outer_widths; HUD_GOLD_RULES, HUD_GOLD_MIRROR, HUD_GOLD_FLUSH. Every rule K = stroke_width(g) px; rules flush with a panel edge in vanilla (V3, V245, V763, V768, V778, H172, H252R) are placed from the scaled panel rect (hud_seed_scaled) so they touch the report ring; V260 keeps its one black texel; mirror pairs symmetric.
- Box frames / plates / arrows / clips: hud_box_rects, hud_plate_rects, hud_unit_arrow_edges, hud_box_text_clips; the left panel's channels are measured from the gold rules (_hud_left_gold_edges, _hud_gold_runs).
- Tables in pcave2: g_hb_rules_tbl (+0x48000) read by t_hb_rules (MainWin_build 0x459F65) and t_hb_band (MainWin_tile_panels epilogue 0x45C38D, g >= 25); g_hud_box_tbl (+0x38100, 16 rows x 4 int16 per g) read by thunk_hud_boxframe v5, t_hud_plates / t_hud_plate_pin, thunk_hud_arrowseeds v2, t_hud_clip3 / t_hud_clip4. Assemblers: assemble_hud_rules.py, assemble_hud_box_frames.py.
- Tests: test_scaling_hud_rules.py, test_scaling_hud_seed_mirror.py (test_real_paint: the baked exe's emulated paint, incl. a report-open check that each flush rule touches the ring), test_scaling_hud_box_frames.py (+ hud_box_frames_emu.py; stroke, corner and gold-run pixel checks), test_report_close_ring.py.

**The owner's rulings (2026-12-28 / 29) -- the accepted trades the tests pin.**
- The right panel's outer rule V1019: option b (its right edge up to +1.75 px; RIGHT_EDGE_16THS).
- The outer edge columns: C′ (texels 2 / 1021 pay where any split allows; texture columns only where forced; g35: the dark line 1020 at 1 px).
- MENU / COMMLINK heights as built (1 px apart at 18 g); box 3 / 4 text-clip trades accepted (1.125 px at g17/25/33); x-vs-y insets not equalised at the expense of symmetry; the remaining 1-px residuals kept as built (PINNED).
- Report flush (option A): far edges up to 1.25 px early at g19/22/23/35/38/39 and H172's 1.06 px at g21/37 (K narrower than g/16); the left panel's gold-to-box channels 1 px unequal at g19/22/35/38; V260 / V763 1 px off mirror where V763 moves (the art's own one-texel offset of the centre panel; A3).

**Lessons.** A 1-px rule on a ring line survives a re-tile only if it is placed, not stretched; derive a rule beside a panel from that panel's rect (LAW 5), never from the texel stretch alone -- two independently rounded quantities that touch in vanilla drift 1 px apart at fractional g, and an overlay drawn on one of them (the report ring) shows the gap. A sweep must include every state that draws on the element (here: report screens open), not only the plain screen.

Related: [[project-smac-hud-scaling]], [[project-smac-report-screens]], [[feedback-symmetry-over-1px-scaling]].
