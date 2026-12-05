// thinker_pin_trace_rec.h -- included before thinkeraivis.cpp by the trace harness (work\tests\thinker_pin_trace.py):
// every memcmp / memcpy / VirtualAlloc / VirtualProtect the Thinker half makes is routed to a recorder that prints
// it (and the harness inserts one rec_bytesat call into BytesAtT). The system headers are included first, so their
// declarations are untouched; the macros reach only the code compiled after them.
#pragma once
#include <windows.h>
#include <cstring>
#include <cstdint>
#include <cstdio>
void* rec_VirtualAlloc(void*, SIZE_T, DWORD, DWORD);
BOOL rec_VirtualProtect(void*, SIZE_T, DWORD, PDWORD);
int rec_memcmp(const void*, const void*, size_t);
void* rec_memcpy(void*, const void*, size_t);
void rec_bytesat(uint32_t off, const char* hex, bool result);
#define VirtualAlloc rec_VirtualAlloc
#define VirtualProtect rec_VirtualProtect
#define memcmp rec_memcmp
#define memcpy rec_memcpy
