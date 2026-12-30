// thinkercompat.h -- the "apply after Thinker" pass (PRACX + Thinker target). See thinkercompat.cpp.
#pragma once
#include <cstdint>

// Writes the sites the patcher left for run time under Thinker, restores the ones Thinker clobbered where the
// decision is ours, chains our base-screen thunks into Thinker's functions where it is both. Logs one line per
// site. Safe (and needed) without Thinker too: a Thinker-folder exe started directly still gets its bytes.
void InstallThinkerCompat();

// True iff thinker.dll is loaded in this process (decided once, at InstallThinkerCompat).
bool ThinkerLoaded();

// thinker.dll's image range [lo, hi) when loaded; false otherwise.
bool ThinkerRange(uintptr_t* lo, uintptr_t* hi);

// Called as the player leaves the base screen (rowarrowfix.cpp's on_status wrapper): after an ENLARGED visit, logs
// per chained site "has not run yet" (at most once) and "ran" (once, when it has). Reads the run counters, g and
// the base canvas width; never on a draw path.
void ThinkerChainWitness();

// Called when that leave hook could not be installed: logs once that the witness is unavailable (if a chain is in).
// thinkersHandler: the reason is that Thinker's own handler is in the base screen's slot (nothing of ours is wrapped
// around it), as on the supported build; false = the hook's own install failed.
void ThinkerChainWitnessUnavailable(bool thinkersHandler);
