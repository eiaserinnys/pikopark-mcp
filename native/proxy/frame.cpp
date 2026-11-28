#include "common.h"
#include "frame.h"
#include <d3d9.h>
#include <atomic>
#include <cstdio>
#include <vector>

namespace frame {
static std::atomic<uint64_t> g_count{0};
static std::atomic<bool> g_gated{false};
static std::atomic<int64_t> g_budget{0};
static std::atomic<bool> g_waiting{false};
// Game clock. Free-running: real QPC minus the time spent parked. Gated: a virtual clock that advances
// exactly one 1/60 s per presented frame, so every stepped frame gets exactly one logic tick (the game
// accumulates QPC time and ticks per 1/60 s; with real time the vsync wait made ticks skip).
static std::atomic<int64_t> g_offset{0};       // free-run: game = real - offset
static std::atomic<int64_t> g_vbase{0};        // gated: game time at the start of this frame
static std::atomic<int64_t> g_frame_real{0};   // gated: real time at the start of this frame
static std::atomic<bool> g_clock_virtual{false};
static std::atomic<bool> g_frame_pending{false};  // a frame was presented; the next peek starts a new one
static int64_t g_period = [] { LARGE_INTEGER f; QueryPerformanceFrequency(&f); return f.QuadPart / 60; }();
static HANDLE g_wake = CreateEventA(nullptr, FALSE, FALSE, nullptr);   // control -> game: budget changed
static HANDLE g_parked = CreateEventA(nullptr, TRUE, FALSE, nullptr);  // game -> control: waiting at the gate

uint64_t count() { return g_count; }
bool gated() { return g_gated; }
bool waiting() { return g_waiting; }
static int64_t real_qpc() { LARGE_INTEGER t; QueryPerformanceCounter(&t); return t.QuadPart; }

int64_t game_qpc(int64_t real) {
    if (!g_clock_virtual) return real - g_offset;
    int64_t in = real - g_frame_real;
    if (in < 0) in = 0;
    if (in > g_period - 1) in = g_period - 1;   // never let a stepped frame look longer than one tick
    return g_vbase + in;
}

int64_t qpc_offset() { return g_offset; }

static std::string park_reply(const char* what, int timeout_ms) {
    if (WaitForSingleObject(g_parked, timeout_ms) != WAIT_OBJECT_0) {
        char b[96]; sprintf_s(b, "error: %s timed out (frame=%llu)", what, (uint64_t)g_count); return b;
    }
    char b[96]; sprintf_s(b, "ok frame=%llu", (uint64_t)g_count); return b;
}

std::string step(int n, int timeout_ms) {
    if (n < 1) return "error: n must be >= 1";
    ResetEvent(g_parked);
    g_budget = n;
    g_gated = true;
    SetEvent(g_wake);
    return park_reply("step", timeout_ms);
}

std::string pause(int timeout_ms) {
    if (g_gated && g_waiting) { char b[64]; sprintf_s(b, "ok frame=%llu", (uint64_t)g_count); return b; }
    ResetEvent(g_parked);
    g_budget = 0;
    g_gated = true;
    return park_reply("pause", timeout_ms);
}

std::string run() {
    g_gated = false;
    SetEvent(g_wake);
    return "ok";
}

// ---------- gate (main thread) ----------
typedef BOOL(WINAPI* Peek_t)(LPMSG, HWND, UINT, UINT, UINT);
extern Peek_t g_real_peek;  // set by the time hooks

void on_peek() {
    int64_t now = real_qpc();
    if (g_gated && !g_clock_virtual) {            // entering gated mode: continue from the current game time
        g_vbase = game_qpc(now); g_frame_real = now; g_frame_pending = false; g_clock_virtual = true;
    } else if (!g_gated && g_clock_virtual) {     // leaving: real clock continues from the virtual time
        g_offset = now - game_qpc(now); g_clock_virtual = false;
    }
    if (!g_gated) return;
    if (g_budget <= 0) {
        g_waiting = true;
        SetEvent(g_parked);
        bool quit = false; WPARAM quit_code = 0;
        while (g_gated && g_budget <= 0) {
            MSG m;
            while (g_real_peek(&m, nullptr, 0, 0, PM_REMOVE)) {
                if (m.message == WM_QUIT) { quit = true; quit_code = m.wParam; break; }
                TranslateMessage(&m);
                DispatchMessageA(&m);
            }
            if (quit) break;
            MsgWaitForMultipleObjects(1, &g_wake, FALSE, 50, QS_ALLINPUT);
        }
        g_waiting = false;
        ResetEvent(g_parked);
        if (quit) { logf("gate: WM_QUIT while parked, ungating"); g_gated = false; PostQuitMessage((int)quit_code); }
        if (!g_gated) {  // "run" while parked: hand over to the real clock without a jump
            now = real_qpc();
            g_offset = now - (g_vbase + (g_frame_pending ? g_period : 0)); g_clock_virtual = false;
            return;
        }
    }
    if (g_frame_pending) { g_frame_pending = false; g_vbase += g_period; g_frame_real = real_qpc(); }
}

// ---------- recorder ----------
static CRITICAL_SECTION g_rec_cs;
static bool g_rec_cs_init = [] { InitializeCriticalSection(&g_rec_cs); return true; }();
static HANDLE g_rec_pipe = nullptr, g_rec_proc = nullptr;
static std::string g_rec_path; static std::string g_rec_ffmpeg; static int g_rec_fps = 60;
static bool g_rec_on = false, g_rec_started = false;
static UINT g_w = 0, g_h = 0; static D3DFORMAT g_fmt = D3DFMT_UNKNOWN;
static IDirect3DSurface9* g_sys = nullptr;
static uint64_t g_rec_frames = 0, g_rec_first = 0;
static std::vector<uint8_t> g_row;

static bool spawn_ffmpeg(UINT w, UINT h) {
    SECURITY_ATTRIBUTES sa{sizeof sa, nullptr, TRUE};
    HANDLE rd, wr;
    if (!CreatePipe(&rd, &wr, &sa, 8 * 1024 * 1024)) return false;
    SetHandleInformation(wr, HANDLE_FLAG_INHERIT, 0);
    char cmd[2048];
    sprintf_s(cmd, "\"%s\" -hide_banner -loglevel error -y -f rawvideo -pix_fmt bgr0 -s %ux%u -r %d -i - "
                   "-c:v libx264 -preset veryfast -crf 16 -pix_fmt yuv420p \"%s\"",
              g_rec_ffmpeg.c_str(), w, h, g_rec_fps, g_rec_path.c_str());
    STARTUPINFOA si{sizeof si}; si.dwFlags = STARTF_USESTDHANDLES; si.hStdInput = rd;
    si.hStdOutput = GetStdHandle(STD_OUTPUT_HANDLE); si.hStdError = GetStdHandle(STD_ERROR_HANDLE);
    PROCESS_INFORMATION pi{};
    BOOL ok = CreateProcessA(nullptr, cmd, nullptr, nullptr, TRUE, CREATE_NO_WINDOW, nullptr, nullptr, &si, &pi);
    CloseHandle(rd);
    if (!ok) { logf("rec: ffmpeg start failed %lu: %s", GetLastError(), cmd); CloseHandle(wr); return false; }
    CloseHandle(pi.hThread);
    g_rec_pipe = wr; g_rec_proc = pi.hProcess;
    logf("rec: ffmpeg started %ux%u -> %s", w, h, g_rec_path.c_str());
    return true;
}

static void finish_ffmpeg() {
    if (g_rec_pipe) { CloseHandle(g_rec_pipe); g_rec_pipe = nullptr; }
    if (g_rec_proc) {
        DWORD r = WaitForSingleObject(g_rec_proc, 30000);
        DWORD code = 0; GetExitCodeProcess(g_rec_proc, &code);
        logf("rec: ffmpeg finished wait=%lu exit=%lu", r, code);
        CloseHandle(g_rec_proc); g_rec_proc = nullptr;
    }
}

std::string rec_start(const std::string& path, const std::string& ffmpeg, int fps) {
    EnterCriticalSection(&g_rec_cs);
    if (g_rec_on) { LeaveCriticalSection(&g_rec_cs); return "error: already recording"; }
    g_rec_path = path; g_rec_ffmpeg = ffmpeg; g_rec_fps = fps;
    g_rec_on = true; g_rec_started = false; g_rec_frames = 0;
    LeaveCriticalSection(&g_rec_cs);
    return "ok recording from the next frame";
}

std::string rec_stop() {
    EnterCriticalSection(&g_rec_cs);
    bool was = g_rec_on;
    g_rec_on = false;
    uint64_t n = g_rec_frames, first = g_rec_first;
    finish_ffmpeg();
    g_rec_started = false;
    LeaveCriticalSection(&g_rec_cs);
    if (!was) return "error: not recording";
    char b[160]; sprintf_s(b, "ok frames=%llu first_game_frame=%llu", n, first); return b;
}

static std::string g_shot_path;
static std::atomic<bool> g_shot_armed{false};
static HANDLE g_shot_done = CreateEventA(nullptr, TRUE, FALSE, nullptr);

std::string shot(const std::string& path, int timeout_ms) {
    if (g_shot_armed) return "error: shot pending";
    g_shot_path = path;
    ResetEvent(g_shot_done);
    g_shot_armed = true;
    // parked: let exactly one frame through so there is something to capture
    if (g_gated && g_budget <= 0) { ResetEvent(g_parked); g_budget = 1; SetEvent(g_wake); }
    if (WaitForSingleObject(g_shot_done, timeout_ms) != WAIT_OBJECT_0) { g_shot_armed = false; return "error: shot timed out"; }
    if (g_gated) WaitForSingleObject(g_parked, timeout_ms);
    char b[64]; sprintf_s(b, "ok frame=%llu", (uint64_t)g_count); return b;
}

static void write_bmp(const std::string& path, const uint8_t* bits, int pitch, UINT w, UINT h) {
    FILE* f = nullptr; fopen_s(&f, path.c_str(), "wb");
    if (!f) { logf("shot: cannot open %s", path.c_str()); return; }
    BITMAPFILEHEADER fh{}; BITMAPINFOHEADER ih{};
    ih.biSize = sizeof ih; ih.biWidth = (LONG)w; ih.biHeight = -(LONG)h; ih.biPlanes = 1; ih.biBitCount = 32; ih.biCompression = BI_RGB;
    fh.bfType = 0x4D42; fh.bfOffBits = sizeof fh + sizeof ih; fh.bfSize = fh.bfOffBits + w * h * 4;
    fwrite(&fh, sizeof fh, 1, f); fwrite(&ih, sizeof ih, 1, f);
    for (UINT y = 0; y < h; y++) fwrite(bits + (size_t)y * pitch, 4, w, f);
    fclose(f);
}

std::string status() {
    char b[200];
    sprintf_s(b, "frame=%llu gated=%d waiting=%d budget=%lld rec=%d rec_frames=%llu qpc_offset_ms=%.1f clock=%s",
              (uint64_t)g_count, (int)g_gated, (int)g_waiting, (long long)g_budget, (int)g_rec_on, g_rec_frames,
              [] { LARGE_INTEGER f; QueryPerformanceFrequency(&f); return 1000.0 * g_offset / f.QuadPart; }(), g_clock_virtual ? "virtual" : "real");
    return b;
}

void on_present_before(IDirect3DSwapChain9* sc) {
    if (!g_rec_on && !g_shot_armed) return;
    EnterCriticalSection(&g_rec_cs);
    if (!g_rec_on && !g_shot_armed) { LeaveCriticalSection(&g_rec_cs); return; }
    IDirect3DSurface9* bb = nullptr;
    if (SUCCEEDED(sc->GetBackBuffer(0, D3DBACKBUFFER_TYPE_MONO, &bb)) && bb) {
        D3DSURFACE_DESC d; bb->GetDesc(&d);
        if (!g_sys || d.Width != g_w || d.Height != g_h || d.Format != g_fmt) {
            if (g_sys) { g_sys->Release(); g_sys = nullptr; }
            IDirect3DDevice9* dev = nullptr; sc->GetDevice(&dev);
            if (dev) { dev->CreateOffscreenPlainSurface(d.Width, d.Height, d.Format, D3DPOOL_SYSTEMMEM, &g_sys, nullptr); dev->Release(); }
            g_w = d.Width; g_h = d.Height; g_fmt = d.Format;
            logf("rec: backbuffer %ux%u fmt=%d ms=%d", d.Width, d.Height, d.Format, d.MultiSampleType);
            if (g_rec_started) { logf("rec: size changed mid-recording, stopping"); finish_ffmpeg(); g_rec_on = false; }
        }
        IDirect3DDevice9* dev = nullptr; sc->GetDevice(&dev);
        if ((g_rec_on || g_shot_armed) && g_sys && dev && SUCCEEDED(dev->GetRenderTargetData(bb, g_sys))) {
            if (g_shot_armed) {
                D3DLOCKED_RECT lr;
                if (SUCCEEDED(g_sys->LockRect(&lr, nullptr, D3DLOCK_READONLY))) {
                    write_bmp(g_shot_path, (uint8_t*)lr.pBits, lr.Pitch, g_w, g_h);
                    g_sys->UnlockRect();
                }
                g_shot_armed = false; SetEvent(g_shot_done);
            }
            if (g_rec_on && !g_rec_started) {
                if (!spawn_ffmpeg(g_w, g_h)) g_rec_on = false;
                else { g_rec_started = true; g_rec_first = g_count; }
            }
            D3DLOCKED_RECT lr;
            if (g_rec_on && SUCCEEDED(g_sys->LockRect(&lr, nullptr, D3DLOCK_READONLY))) {
                bool ok = true;
                for (UINT y = 0; y < g_h && ok; y++) {
                    DWORD w;
                    ok = WriteFile(g_rec_pipe, (uint8_t*)lr.pBits + (size_t)y * lr.Pitch, g_w * 4, &w, nullptr) && w == g_w * 4;
                }
                g_sys->UnlockRect();
                if (ok) g_rec_frames++;
                else { logf("rec: write failed (%lu), stopping", GetLastError()); finish_ffmpeg(); g_rec_on = false; }
            }
        }
        if (dev) dev->Release();
        bb->Release();
    }
    LeaveCriticalSection(&g_rec_cs);
}

void on_present_after() {
    g_count++;
    g_frame_pending = true;
    if (g_gated && g_budget > 0) g_budget--;
}
}  // namespace frame
