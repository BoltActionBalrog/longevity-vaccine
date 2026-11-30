---
name: feedback-thinker-pr-options-default-on
description: Every option our Thinker PRs add defaults to ON (1); our PRs change the game by default
type: feedback
---

Every thinker.ini option a Thinker PR of ours adds defaults to 1 (on), including rule changes like `survey_pod_sensor` and `cloaked_cargo`. Set to 0 only restores the old behaviour.

**Why:** the Longevity Vaccine owner (2026-11-21): "our PRs have an impact on the game by default." Same as `ai_respect_cloak` in #135.

**How to apply:** when drafting or auditing a PR, set the default to 1 in code, docs/thinker.ini, Details.md and the PR body; don't propose default 0 as the "safe" choice. Also: LV players on mixed mod versions in one network game is unsupported, so don't add protocol bits/handshakes for version skew. See (a private note).
