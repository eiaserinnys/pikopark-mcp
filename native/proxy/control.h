#pragma once
#include <cstdint>

// Shared state between the control pipe thread and the game's hooks.
namespace ctl {
// keyboard: DIK codes held by the controller (OR-ed into the game's keyboard state)
void kb_merge(uint8_t* state256);
bool kb_active();
void start_pipe_server();
}
