---
name: project-smac-thinker56-network-desync
description: Thinker 5.6 desyncs network games by itself: its random() and game_random are seeded per machine from the clock; proven 2026-11-28 with a Thinker-only build (no uimod)
type: project
---

Proven 2026-11-28 (an in-game network check, two baseline logs): a Thinker-only baseline (stock PRACX exe, no uimod, Thinker 5.6 built with a netsync logger) shows the same network desync as our full build: engine checksum leaders/bases at turn 7, leaders turns 9-10, game/map/vehicles turn 11; the host resyncs every few turns.

Cause: Thinker's random() (random.cpp setup_random, clock-seeded) and its game_random start different on each machine and are drawn in the shared part of the turn (faction upkeeps, AI turns), so AI orders diverge (turn 10 faction 6 unit 5). The engine's rand() and map seed start identical. Earlier LV runs (section 10) diverged the same way with the cloak filter on, off, and off from a fresh load — so LV was NOT the cause.

A seed-sharing fix belongs upstream in Thinker.

**Why:** LV's section 10 network checks cannot pass cleanly under Thinker 5.6 until Thinker shares its seeds in network games.
**How to apply:** don't chase LV code for 5.6 network desyncs without first checking Thinker's RANDOM lines; a seed-sharing fix is a candidate trivial upstream fix (owner's call). Testing a network game needs UPnP off on the router (or lanjoin) — see [[project-smac-directplay-lan-upnp-hairpin]]. Related: (a private note).
