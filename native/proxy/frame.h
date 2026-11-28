#pragma once
#include <cstdint>
#include <string>
struct IDirect3DSwapChain9;

// Frame clock of the game: one swapchain Present = one frame.
// The game can be gated: it runs only while it has a frame budget, otherwise it waits at the top of
// its main loop (inside PeekMessageA) with the window kept responsive. Time spent waiting is removed
// from QueryPerformanceCounter so the game never sees the gap.
namespace frame {
uint64_t count();                 // frames presented so far
bool gated();
bool waiting();                   // the game is parked at the gate right now

// commands (from the control thread)
std::string step(int n, int timeout_ms);   // run n frames, return once parked again
std::string pause(int timeout_ms);         // park at the next gate
std::string run();                         // free-running (no gate)
std::string rec_start(const std::string& path, const std::string& ffmpeg, int fps);
std::string rec_stop();
std::string shot(const std::string& path, int timeout_ms);  // save the next presented frame as BMP
std::string status();

// hooks
void on_peek();                                   // main thread, top of the loop
void on_present_before(IDirect3DSwapChain9* sc);  // capture
void on_present_after();
int64_t qpc_offset();
int64_t game_qpc(int64_t real);                   // what QueryPerformanceCounter reports to the game
}
