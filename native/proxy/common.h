#pragma once
#include <windows.h>
#include <cstdint>

void logf(const char* fmt, ...);

// Replace an imported function in the main exe's IAT. Returns the original pointer (or null).
void* iat_hook(const char* dll, const char* func, void* replacement);
// Overwrite a vtable slot. Returns the original pointer.
void* vt_hook(void* obj, int index, void* replacement);

void install_d3d9_hooks();
void install_crash_logger();
void install_steam_hooks();
// pikoagent.ini next to the DLL, section [hooks]: key=0/1 (default given)
int cfg_int(const char* key, int def);
void install_time_hooks();
HRESULT create_dinput_wrapper(void* real, REFIID riid, void** out);

const char* guid_str(REFGUID g);  // static buffer per call slot (rotating)
