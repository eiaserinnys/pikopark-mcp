// Control pipe: \\.\pipe\pikoagent, one text command per line, one text reply line per command.
//   ping                 -> "pong"
//   keys <dik> <dik> ... -> hold these DirectInput key codes (decimal or 0x hex); "keys" alone releases all
//   stats                -> counters
//   step <n>             -> run n frames, reply once the game is parked again ("ok frame=N")
//   pause | run          -> park at the next frame / free-run
//   rec <fps> <ffmpeg.exe> | <out.mp4>   -> encode every presented frame from the next one
//   recstop
#include "common.h"
#include "control.h"
#include "frame.h"
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <string>

std::string stats_line();  // hooks_d3d9_time.cpp
std::string steam_input_counts();  // steam_hook.cpp
std::string fake_pads_set_count(int n);  // fake_steam_input.cpp
std::string fake_pad_set(const std::string& args);
std::string fake_pad_clear_all();
std::string fake_input_info();
std::string mem_vtables(const std::string& filter);  // mem.cpp
std::string mem_census(const std::string& path, const std::string& filter);
std::string mem_read(uint64_t addr, size_t len);
std::string mem_findptr(uint64_t value, int max);
std::string fake_pad_bits(const std::string& args);
std::string mem_write(uint64_t addr, const std::string& hex);
std::string state_actors_json(uint64_t frame);  // state.cpp

namespace ctl {
static uint8_t g_keys[256];
static std::atomic<int> g_keys_n{0};
static CRITICAL_SECTION g_cs;

void kb_merge(uint8_t* st) {
    if (!g_keys_n) return;
    EnterCriticalSection(&g_cs);
    for (int i = 0; i < 256; i++) if (g_keys[i]) st[i] = 0x80;
    LeaveCriticalSection(&g_cs);
}
bool kb_active() { return g_keys_n > 0; }

static std::string handle(const std::string& line) {
    char cmd[32] = {};
    sscanf_s(line.c_str(), "%31s", cmd, (unsigned)sizeof cmd);
    std::string c = cmd;
    if (c == "ping") return "pong";
    if (c == "keys") {
        uint8_t k[256] = {}; int n = 0;
        const char* p = line.c_str() + 4;
        while (*p) {
            while (*p == ' ') p++;
            if (!*p) break;
            char* end; long v = strtol(p, &end, 0);
            if (end == p) return "error: bad key code";
            if (v < 0 || v > 255) return "error: key out of range";
            if (!k[v]) { k[v] = 1; n++; }
            p = end;
        }
        EnterCriticalSection(&g_cs);
        memcpy(g_keys, k, 256); g_keys_n = n;
        LeaveCriticalSection(&g_cs);
        return "ok keys=" + std::to_string(n);
    }
    if (c == "step") {
        int n = 1; sscanf_s(line.c_str() + 4, "%d", &n);
        return frame::step(n, 2000 + n * 100);
    }
    if (c == "pause") return frame::pause(3000);
    if (c == "run") return frame::run();
    if (c == "rec") {
        int fps = 60; char rest[1024] = {};
        if (sscanf_s(line.c_str() + 3, "%d %1023[^\n]", &fps, rest, (unsigned)sizeof rest) != 2) return "error: rec <fps> <ffmpeg> | <out>";
        std::string r = rest; size_t bar = r.find(" | ");
        if (bar == std::string::npos) return "error: rec <fps> <ffmpeg> | <out>";
        return frame::rec_start(r.substr(bar + 3), r.substr(0, bar), fps);
    }
    if (c == "recstop") return frame::rec_stop();
    if (c == "steamin") return ::fake_input_info();
    if (c == "pads") { int n = 0; sscanf_s(line.c_str() + 4, "%d", &n); return ::fake_pads_set_count(n); }
    if (c == "pad") return ::fake_pad_set(line.substr(3));
    if (c == "padclear") return ::fake_pad_clear_all();
    if (c == "padbits") return ::fake_pad_bits(line.substr(7));
    if (c == "actors") return ::state_actors_json(frame::count());
    if (c == "vtables") return ::mem_vtables(line.size() > 8 ? line.substr(8) : "");
    if (c == "census") {  // census <outfile> [filter]
        char path[600] = {}, filt[200] = {};
        sscanf_s(line.c_str() + 6, "%599s %199s", path, (unsigned)sizeof path, filt, (unsigned)sizeof filt);
        return ::mem_census(path, filt);
    }
    if (c == "findptr") {  // findptr <hexvalue> [max]
        unsigned long long v = 0; int mx = 200;
        if (sscanf_s(line.c_str() + 7, "%llx %d", &v, &mx) < 1) return "error: findptr <hexvalue> [max]";
        return ::mem_findptr(v, mx);
    }
    if (c == "write") {  // write <hexaddr> <hexbytes>   (discovery only)
        unsigned long long a = 0; char hx[600] = {};
        if (sscanf_s(line.c_str() + 5, "%llx %599s", &a, hx, (unsigned)sizeof hx) != 2) return "error: write <hexaddr> <hexbytes>";
        return ::mem_write(a, hx);
    }
    if (c == "read") {  // read <hexaddr> <len>
        unsigned long long a = 0; size_t n = 0;
        if (sscanf_s(line.c_str() + 4, "%llx %zu", &a, &n) != 2) return "error: read <hexaddr> <len>";
        return ::mem_read(a, n);
    }
    if (c == "shot") {
        std::string path = line.size() > 5 ? line.substr(5) : "";
        if (path.empty()) return "error: shot <path.bmp>";
        return frame::shot(path, 3000);
    }
    if (c == "stats") {
        return ::stats_line();
    }
    return "error: unknown command";
}

// One thread per client: the agent's tools and an observer (a developer reading memory) can be connected
// at the same time. Not serialized: an observer must only read (actors, read, stats); a second client
// stepping or taking shots would interleave with the agent's frames.

static DWORD WINAPI client_thread(LPVOID param) {
    HANDLE h = (HANDLE)param;
    {
        std::string buf;
        char chunk[4096]; DWORD n;
        while (ReadFile(h, chunk, sizeof chunk, &n, nullptr) && n) {
            buf.append(chunk, n);
            size_t pos;
            while ((pos = buf.find('\n')) != std::string::npos) {
                std::string line = buf.substr(0, pos);
                buf.erase(0, pos + 1);
                if (!line.empty() && line.back() == '\r') line.pop_back();
                std::string reply = handle(line) + "\n";
                DWORD w; WriteFile(h, reply.data(), (DWORD)reply.size(), &w, nullptr);
            }
        }
        logf("pipe: client gone");
        // a dropped controller must not leave keys held
        EnterCriticalSection(&g_cs); memset(g_keys, 0, 256); g_keys_n = 0; LeaveCriticalSection(&g_cs);
        DisconnectNamedPipe(h); CloseHandle(h);
    }
    return 0;
}

static DWORD WINAPI pipe_thread(LPVOID) {
    for (;;) {
        HANDLE h = CreateNamedPipeA("\\\\.\\pipe\\pikoagent", PIPE_ACCESS_DUPLEX, PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT,
                                    PIPE_UNLIMITED_INSTANCES, 64 * 1024, 64 * 1024, 0, nullptr);
        if (h == INVALID_HANDLE_VALUE) { logf("pipe: create failed %lu", GetLastError()); return 1; }
        if (!ConnectNamedPipe(h, nullptr) && GetLastError() != ERROR_PIPE_CONNECTED) { CloseHandle(h); continue; }
        logf("pipe: client connected");
        HANDLE t = CreateThread(nullptr, 0, client_thread, h, 0, nullptr);
        if (t) CloseHandle(t); else { DisconnectNamedPipe(h); CloseHandle(h); }
    }
}

void start_pipe_server() {
    InitializeCriticalSection(&g_cs);
    CloseHandle(CreateThread(nullptr, 0, pipe_thread, nullptr, 0, nullptr));
}
}  // namespace ctl
