---
name: project-smac-proton-edge-scroll-rig
description: Proton 9/10/11 test rig (WSL, Xvfb, off-screen). Issue #15 edge scroll: PR #16 merged locally 2026-12-23, follow-up on fix/wine-edge-scroll-2 fixes the windowed run-on, fast exits and the Proton 9 overshoot; tested with and without Thinker
type: project
---

longevity-vaccine issue #15 / PR #16 (PRACX edge scroll never stops under Wine): reproduced 2026-12-23 with the published 1.0.3 on GE-Proton11-12. Right edge = the map scrolls forever; top edge = frozen screen and dead UI. A no-game probe on the same Wine shows GetCursorPos stays stale without a message peek and updates with PeekMessage(PM_NOREMOVE), which is what PR #16 does.

PR #16: reviewed (nothing serious), merged into local master at the owner's word. Follow-up on branch `fix/wine-edge-scroll-2` (`edgescroll_core.h`): windowed run-on fixed through raw input, Proton 9 overshoot (up to 0.81 s) fixed through MsgWaitForMultipleObjects, hidden Wine recognised by the registry. Fast exits fixed the same day at the owner's word ("Don't merge until we fix very fast exits and everything is tested under Thinker"): the fixed offset between the game's and raw input's time stamps is learned from the mouse's rests. Verified in game on Proton 9, 10 and 11, with and without Thinker 5.6.1; merged into master 2026-12-24 and rechecked there with Thinker 5.6.2. Not tested: Wayland, a real GPU, more than one monitor.

Learned: time stamps made by two Wine processes are a fixed, unknown amount apart (take the number that keeps coming back, replaced only by a lower one; "highest recent" learned a wrong one on Proton 9). WSL's time sync bends CLOCK_MONOTONIC by up to 8 %, so the rig uses `Xvfb-raw` and raw-clock samples; Wine's GetTickCount moves only every 16 ms (use QPC); ClipCursor as a way to see the pointer outside failed on fast exits.

Rig: WSL Ubuntu-24.04 with Proton 9, 10 and 11 copies of plain PRACX, the 1.0.3 release and Thinker builds (since 2026-12-24 the 1.0.4 exe with Thinker 5.6.2); one game at a time. One script runs every check (about an hour); the rig's scripts are private test tooling. The Windows test harness cannot show Wine bugs: it virtualises the mouse.

**Why:** the first way to check a Linux-only bug here.
**How to apply:** a Linux-only bug can now be checked in this rig. Not covered: real GPU, Wayland, Steam Deck. Related: (a private note), (a private note), [[project-smac-pracx-prefs-focus-fix]] (its Linux check could now be run here).
