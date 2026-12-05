#pragma once

// An AI probe team freeing a captured faction leader reset a LIVING faction to a colony pod (base-game bug: the AI's
// pick read slot index + 1 as the faction), and the jailer was told "you liberated" them. Byte-checked, cave-free, both
// exes. Under Thinker Mod nothing is applied: Thinker owns probe() and its message, and fixes the pick and, from 5.6,
// the message itself. Call after InstallThinkerCompat(). See leaderfree.cpp.
void InstallLeaderFreeFix();
