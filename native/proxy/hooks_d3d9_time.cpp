// Hooks on the game's main loop: PeekMessageA (frame gate), QueryPerformanceCounter (minus time parked),
// IDirect3DSwapChain9::Present (frame clock + capture).
// Note: the game presents through the swapchain, not IDirect3DDevice9::Present. Launched by Steam, the
// overlay hooks the same slot and the two recurse; run the exe directly (see tools/restart_game.ps1).
#include "common.h"
#include "frame.h"
#include <d3d9.h>
#include <atomic>
#include <string>
#include <cstdio>

typedef BOOL(WINAPI* QPC_t)(LARGE_INTEGER*);
typedef BOOL(WINAPI* Peek_t)(LPMSG, HWND, UINT, UINT, UINT);
static QPC_t o_QPC;
namespace frame { Peek_t g_real_peek = nullptr; }
static DWORD g_main_tid = 0;
static std::atomic<uint64_t> g_peek_calls{0};

static BOOL WINAPI h_QPC(LARGE_INTEGER* c) {
    BOOL r = o_QPC(c);
    if (r && c) c->QuadPart = frame::game_qpc(c->QuadPart);
    return r;
}

static BOOL WINAPI h_Peek(LPMSG m, HWND w, UINT a, UINT b, UINT r) {
    DWORD tid = GetCurrentThreadId();
    if (!g_main_tid) { g_main_tid = tid; logf("main loop thread tid=%lu (first PeekMessageA)", tid); }
    if (tid == g_main_tid) { g_peek_calls++; frame::on_peek(); }
    return frame::g_real_peek(m, w, a, b, r);
}

void install_time_hooks() {
    o_QPC = (QPC_t)iat_hook("KERNEL32.dll", "QueryPerformanceCounter", (void*)h_QPC);
    frame::g_real_peek = (Peek_t)iat_hook("USER32.dll", "PeekMessageA", (void*)h_Peek);
}

// ---------- D3D9 ----------
typedef IDirect3D9*(WINAPI* D3DCreate9_t)(UINT);
typedef HRESULT(STDMETHODCALLTYPE* CreateDevice_t)(IDirect3D9*, UINT, D3DDEVTYPE, HWND, DWORD, D3DPRESENT_PARAMETERS*, IDirect3DDevice9**);
typedef HRESULT(STDMETHODCALLTYPE* Reset_t)(IDirect3DDevice9*, D3DPRESENT_PARAMETERS*);
typedef HRESULT(STDMETHODCALLTYPE* SCPresent_t)(IDirect3DSwapChain9*, const RECT*, const RECT*, HWND, const RGNDATA*, DWORD);
static D3DCreate9_t o_D3DCreate9; static CreateDevice_t o_CreateDevice; static Reset_t o_Reset; static SCPresent_t o_SCPresent;

static void log_pp(const char* tag, D3DPRESENT_PARAMETERS* pp) {
    if (!pp) return;
    logf("%s pp: %ux%u fmt=%d count=%u swap=%d windowed=%d interval=%08x refresh=%u flags=%08x",
         tag, pp->BackBufferWidth, pp->BackBufferHeight, pp->BackBufferFormat, pp->BackBufferCount,
         pp->SwapEffect, pp->Windowed, pp->PresentationInterval, pp->FullScreen_RefreshRateInHz, pp->Flags);
}

static HRESULT STDMETHODCALLTYPE h_SCPresent(IDirect3DSwapChain9* sc, const RECT* a, const RECT* b, HWND w, const RGNDATA* d, DWORD fl) {
    frame::on_present_before(sc);
    HRESULT hr = o_SCPresent(sc, a, b, w, d, fl);
    frame::on_present_after();
    if (frame::count() == 1) logf("first frame (swapchain Present) tid=%lu", GetCurrentThreadId());
    return hr;
}

static void hook_swapchain(IDirect3DDevice9* dev) {
    IDirect3DSwapChain9* sc = nullptr;
    if (SUCCEEDED(dev->GetSwapChain(0, &sc)) && sc) {
        if (auto p = vt_hook(sc, 3, (void*)h_SCPresent)) o_SCPresent = (SCPresent_t)p;
        logf("swapchain0=%p hooked", sc);
        sc->Release();
    }
}

static HRESULT STDMETHODCALLTYPE h_Reset(IDirect3DDevice9* dev, D3DPRESENT_PARAMETERS* pp) {
    log_pp("Reset", pp);
    HRESULT hr = o_Reset(dev, pp);
    logf("Reset hr=%08x", hr);
    if (SUCCEEDED(hr)) hook_swapchain(dev);  // the implicit swapchain may be recreated
    return hr;
}

static HRESULT STDMETHODCALLTYPE h_CreateDevice(IDirect3D9* d3d, UINT ad, D3DDEVTYPE t, HWND w, DWORD fl, D3DPRESENT_PARAMETERS* pp, IDirect3DDevice9** out) {
    log_pp("CreateDevice", pp);
    HRESULT hr = o_CreateDevice(d3d, ad, t, w, fl, pp, out);
    logf("CreateDevice hr=%08x hwnd=%p flags=%08x dev=%p tid=%lu", hr, w, fl, out ? *out : nullptr, GetCurrentThreadId());
    if (SUCCEEDED(hr) && out && *out) {
        if (auto r = vt_hook(*out, 16, (void*)h_Reset)) o_Reset = (Reset_t)r;
        hook_swapchain(*out);
    }
    return hr;
}

static IDirect3D9* WINAPI h_D3DCreate9(UINT sdk) {
    IDirect3D9* d3d = o_D3DCreate9(sdk);
    logf("Direct3DCreate9 sdk=%u -> %p", sdk, d3d);
    if (d3d) if (auto c = vt_hook(d3d, 16, (void*)h_CreateDevice)) o_CreateDevice = (CreateDevice_t)c;
    return d3d;
}

void install_d3d9_hooks() {
    o_D3DCreate9 = (D3DCreate9_t)iat_hook("d3d9.dll", "Direct3DCreate9", (void*)h_D3DCreate9);
}

std::string stats_line() {
    char b[96]; sprintf_s(b, "peek=%llu ", (uint64_t)g_peek_calls);
    return b + frame::status();
}
