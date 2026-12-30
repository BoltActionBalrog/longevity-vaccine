---
name: feedback-repin-read-source-diff
description: A Thinker re-pin whose resolver run is clean can still be wrong -- read the release's source diff for every hooked function; a site can resolve while the code around it changed meaning
type: feedback
---

On a Thinker re-pin, a resolver run with "every site found and second-checked" and "no change in kind" is not the end of the review. Read `git diff <old tag> <new tag>` in `refs\thinker` for every function uimod hooks or wraps, and disassemble the new build around each surviving site.

**Why:** the 5.6 -> 5.6.1 trial run (2026-12-03) reported only the fix 2 / fix 3 failures and "no other change in kind". But `kSitePillageFight` (the one `mod_battle_fight` call in Thinker's `action_destroy`, wrapped by `WrapPillageFight`) resolved cleanly while two things the wrapper relied on had changed: (1) 5.6.1 no longer calls `veh_skip` before that call (it moved after the scan, and the call returns straight to the epilogue), so the wrapper's "no shot" answer would have left the firer with its whole turn; (2) the scan's bound now follows the rules file's artillery range, so the `offset` argument runs to 288, past the wrapper's 25-entry table and its `offset < 25` guard. The resolver measures only what its recipes were taught; neither property had a recipe; both were found only by reading the diff and the disassembly. (The owner then stood that wrapper down for 5.6.1 on 2026-12-05, "It risks future compatibility", so uimod has nothing inside `action_destroy` any more and the temporary recipe went with it.)

**How to apply:** at step 3 of `work\thinker-repin\README.md`, after the report: diff the source of each hooked function, and for each wrapper ask what state it assumes at entry (moves spent, flags zeroed, argument ranges, what runs after it returns). A property the C++ relies on that has no recipe gets one (a table key with `GROUP_SINCE`, so older tables do not change), not just a C++ fix. Related: [[project-smac-thinker-startup-check]], [[feedback-thinker-conflicts-user-decides]].
