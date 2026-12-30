---
name: feedback-thinker-identical-fix-yield
description: When Thinker fixes the same bug Longevity fixes, Longevity yields under Thinker only after a code read AND the owner's own visual test both show identical behaviour
type: feedback
---

When a Thinker release patches a bug that Longevity also patches, Longevity stands its fix down under that Thinker build (yields to Thinker) only when BOTH hold: (1) a code read shows Thinker's fix behaves identically, and (2) the owner has visually confirmed in game that Thinker's fix behaves identically. Until the owner's visual check, the yield is a proposal, not done.

**Why:** owner, 2026-12-20, on the Thinker 5.6.2 retarget (5.6.2 fixes the base-screen unit-row arrows and the tech-breakthrough text scroll, both already fixed by Longevity at the same engine sites): "If we find both in a code read and in my own eventual test that Thinker patches a bug identically, we should yield to Thinker in that case. But we need to make sure I visually confirm that Thinker's fix behaves identically."

**The visual check can come from recorded test runs (owner, 2026-12-23):** for the 5.6.2 yields the owner accepted side-by-side captures (Longevity's fix alone vs Thinker's alone, same saves, 4K and 1080p, 0 pixels different; a non-visual fix by a save loading identically), looked at the evidence, then ruled "Yield all four". The owner still rules on the yield itself: recorded runs replace playing it, not the ruling.

**How to apply:** for each same-bug overlap, write the code-read comparison (what each fix does, any difference at any resolution), then give the owner an in-game check for it in the Thinker test copy; record the yield only after that check passes. A fix that differs in any visible way is a conflict the owner rules on: [[feedback-thinker-conflicts-user-decides]]. Related: [[feedback-repin-read-source-diff]], [[project-smac-thinker-compat]].
