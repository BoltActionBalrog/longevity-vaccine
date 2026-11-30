// uimod.log (init.cpp). Two kinds of line (owner 2026-11-28, "minimize the development logs"):
//
//   UimodLog       what support needs, in every player's log: one install or stand-down line per subsystem at
//                  startup, every warning, error and failure, the update check's result, the Thinker identity and
//                  pin, the network settings mask.
//   UimodDbg(f)    the development diagnostics (per event, per turn, per site, geometry): written only with
//                  [UIMod] DebugLog=1 in Alpha Centauri.ini. With it off they cost one flag check: UimodDbgf
//                  formats only after it, and a caller that builds its line itself asks UimodDebugLogOn() first.
//
// work\tests\test_log_gating.py holds every ungated call site on an allowlist: a new UimodLog line is a
// development diagnostic unless it is added there with its reason.
#pragma once

void UimodLog(const char* msg);
bool UimodDebugLogOn();
void UimodDbg(const char* msg);
void UimodDbgf(const char* fmt, ...);
