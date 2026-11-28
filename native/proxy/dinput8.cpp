// pikopark agent bridge: dinput8.dll proxy loaded by pico_park.exe from its own folder.
// Stage 1: instrumentation. Logs how the game uses DirectInput, D3D9 Present, the message loop and time.
#include "common.h"
#include "control.h"
#include <cstdio>
#include <cstdarg>
#include <share.h>
#define DIRECTINPUT_VERSION 0x0800
#include <dinput.h>

static HMODULE g_real = nullptr;
static FILE* g_log = nullptr;
static CRITICAL_SECTION g_log_cs;

void logf(const char* fmt, ...) {
    if (!g_log) return;
    EnterCriticalSection(&g_log_cs);
    SYSTEMTIME t; GetLocalTime(&t);
    fprintf(g_log, "[%02d:%02d:%02d.%03d] ", t.wHour, t.wMinute, t.wSecond, t.wMilliseconds);
    va_list ap; va_start(ap, fmt); vfprintf(g_log, fmt, ap); va_end(ap);
    fputc('\n', g_log); fflush(g_log);
    LeaveCriticalSection(&g_log_cs);
}

const char* guid_str(REFGUID g) {
    static char bufs[8][40]; static int slot = 0;
    char* b = bufs[slot++ & 7];
    sprintf_s(b, 40, "%08lX-%04X-%04X-%02X%02X-%02X%02X%02X%02X%02X%02X", g.Data1, g.Data2, g.Data3,
              g.Data4[0], g.Data4[1], g.Data4[2], g.Data4[3], g.Data4[4], g.Data4[5], g.Data4[6], g.Data4[7]);
    return b;
}

static char g_ini[MAX_PATH];
int cfg_int(const char* key, int def) { return (int)GetPrivateProfileIntA("hooks", key, def, g_ini); }

static void open_log(HMODULE self) {
    char path[MAX_PATH];
    GetModuleFileNameA(self, path, MAX_PATH);
    char* slash = strrchr(path, '\\');
    if (slash) strcpy_s(slash + 1, MAX_PATH - (slash + 1 - path), "pikoagent.log");
    g_log = _fsopen(path, "w", _SH_DENYNO);
    strcpy_s(g_ini, path);
    char* s2 = strrchr(g_ini, '\\');
    if (s2) strcpy_s(s2 + 1, MAX_PATH - (s2 + 1 - g_ini), "pikoagent.ini");
}

static bool load_real() {
    if (g_real) return true;
    char sys[MAX_PATH];
    GetSystemDirectoryA(sys, MAX_PATH);
    strcat_s(sys, "\\dinput8.dll");
    g_real = LoadLibraryA(sys);
    logf("load real dinput8: %s -> %p", sys, g_real);
    return g_real != nullptr;
}

typedef HRESULT(WINAPI* DirectInput8Create_t)(HINSTANCE, DWORD, REFIID, LPVOID*, LPUNKNOWN);

extern "C" HRESULT WINAPI Proxy_DirectInput8Create(HINSTANCE inst, DWORD ver, REFIID riid, LPVOID* out, LPUNKNOWN outer) {
    if (!load_real()) return E_FAIL;
    auto fn = (DirectInput8Create_t)GetProcAddress(g_real, "DirectInput8Create");
    void* real = nullptr;
    HRESULT hr = fn(inst, ver, riid, &real, outer);
    const char* which = riid == IID_IDirectInput8A ? "A" : riid == IID_IDirectInput8W ? "W" : "?";
    logf("DirectInput8Create ver=%08x iid=%s(%s) hr=%08x", ver, guid_str(riid), which, hr);
    if (FAILED(hr) || !real) { if (out) *out = real; return hr; }
    return create_dinput_wrapper(real, riid, out);
}

BOOL WINAPI DllMain(HMODULE self, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(self);
        InitializeCriticalSection(&g_log_cs);
        open_log(self);
        char exe[MAX_PATH]; GetModuleFileNameA(nullptr, exe, MAX_PATH);
        logf("attach pid=%lu tid=%lu exe=%s", GetCurrentProcessId(), GetCurrentThreadId(), exe);
        install_crash_logger();
        logf("config: time=%d d3d9=%d dev_present=%d sc_present=%d endscene=%d", cfg_int("time", 1), cfg_int("d3d9", 1),
             cfg_int("dev_present", 1), cfg_int("sc_present", 1), cfg_int("endscene", 1));
        if (cfg_int("time", 1)) install_time_hooks();
        if (cfg_int("d3d9", 1)) install_d3d9_hooks();
        if (cfg_int("steam", 1)) install_steam_hooks();
        ctl::start_pipe_server();
    } else if (reason == DLL_PROCESS_DETACH) {
        logf("detach");
    }
    return TRUE;
}
