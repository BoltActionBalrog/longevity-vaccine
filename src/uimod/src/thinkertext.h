// thinkertext.h -- Thinker's own UI text, placed at our scale (PRACX + Thinker target). See thinkertext.cpp.
#pragma once

// Re-anchor the text Thinker draws itself into the scaled base screen (its satellite / stockpile / pop-size /
// nerve-staple lines sit at native coordinates otherwise). Call after InstallThinkerCompat(). A no-op without
// thinker.dll; self-disables with one log line on any other Thinker build or any unexpected byte.
void InstallThinkerText();

// True when InstallThinkerText will re-anchor Thinker's lines (the pinned build, every byte as expected). Read-only.
// The base-screen font chain sends our scaled font to Thinker's own set_font only then (thinkercompat.cpp). Before the
// install it runs the install's checks (the first answer is kept); after it, it reports what the install did.
bool ThinkerTextWillPlace();
