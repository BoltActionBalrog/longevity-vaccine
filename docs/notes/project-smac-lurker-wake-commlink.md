---
name: project-smac-lurker-wake-commlink
description: Lurker not woken next to a unit = the STOCK rule (commlink with natives from any past fight), not an LV bug; no change made
type: project
---

2026-11-29: a report of LV 1.0.3 failing to wake a lurking native (scenario-editor Mind Worm in fungus) next to a rover; vanilla woke it. Measured cause: the GAME STATE. The LV test save ("Aliens Setup, 2109") had Factions[human].diplo_status[0] = 0x80008118. Stock battle_fight_2 calls act_of_aggression (0x5077DE -> 0x50C2E0) on EVERY combat, natives included; treaty_on adds 0x80000108 (COMMLINK) to any vendetta (0x55B95E). spot_all's hidden-stack test (0x5B782A `test [diplo],8`) then withholds the wake for a hidden-class target: VFLAG_INVISIBLE / cloak / DPH, or a native on land FUNGUS (0x5B77E1), unless mover radar or stack > 1. Fresh games in both builds wake it. No code changed.

**Why:** "always wake" would have changed a stock rule for any faction that has fought native life.
**How to apply:** a "lurker/cloaked native not revealed" report -> read Factions[f].diplo_status[0] in the save first (FAC block at file 0x6C4, stride 0x20CC, diplo +0x18). See [[project-smac-ai-cloak-visibility]].
