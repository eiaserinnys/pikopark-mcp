// Steam interface instrumentation: which Steam interfaces the game asks for, and (for SteamInput) which
// vtable slots it calls how often. The game gets a proxy object whose vtable entries are tiny stubs:
//   mov rcx, <real this> ; mov rax, &count[i] ; lock inc qword [rax] ; mov rax, <real fn i> ; jmp rax
#include "common.h"
#include <atomic>
#include <cstdio>
#include <cstring>
#include <string>

typedef void*(__cdecl* FindOrCreateUser_t)(int hSteamUser, const char* version);
typedef void*(__cdecl* CreateIface_t)(const char* version);
static FindOrCreateUser_t o_FindOrCreateUser;
static CreateIface_t o_CreateIface;

static const int kMaxSlots = 96;
struct CountingProxy {
    void** vtbl;              // the game sees this object; first field = our stub table
    void* real;
    int slots;
    std::string name;
    volatile uint64_t counts[kMaxSlots];
    void* stubs[kMaxSlots];
};
static CountingProxy* g_input_proxy = nullptr;

static int count_slots(void* obj) {
    void** vt = *(void***)obj;
    HMODULE mod = nullptr;
    GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT, (LPCSTR)vt[0], &mod);
    int n = 0;
    for (; n < kMaxSlots; n++) {
        MEMORY_BASIC_INFORMATION mbi;
        if (!VirtualQuery(&vt[n], &mbi, sizeof mbi) || mbi.State != MEM_COMMIT) break;
        HMODULE m2 = nullptr;
        if (!GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT, (LPCSTR)vt[n], &m2) || m2 != mod) break;
    }
    return n;
}

static CountingProxy* make_counting_proxy(void* real, const char* name) {
    auto p = new CountingProxy();
    p->real = real; p->name = name; p->slots = count_slots(real);
    void** rvt = *(void***)real;
    uint8_t* code = (uint8_t*)VirtualAlloc(nullptr, 64 * p->slots, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    for (int i = 0; i < p->slots; i++) {
        uint8_t* s = code + 64 * i; uint8_t* c = s;
        *c++ = 0x48; *c++ = 0xB9; *(uint64_t*)c = (uint64_t)real; c += 8;                 // mov rcx, real
        *c++ = 0x48; *c++ = 0xB8; *(uint64_t*)c = (uint64_t)&p->counts[i]; c += 8;      // mov rax, &count
        *c++ = 0xF0; *c++ = 0x48; *c++ = 0xFF; *c++ = 0x00;                               // lock inc qword [rax]
        *c++ = 0x48; *c++ = 0xB8; *(uint64_t*)c = (uint64_t)rvt[i]; c += 8;               // mov rax, fn
        *c++ = 0xFF; *c++ = 0xE0;                                                         // jmp rax
        p->stubs[i] = s;
    }
    DWORD old; VirtualProtect(code, 64 * p->slots, PAGE_EXECUTE_READ, &old);
    FlushInstructionCache(GetCurrentProcess(), code, 64 * p->slots);
    p->vtbl = p->stubs;
    logf("steam: counting proxy for %s real=%p slots=%d", name, real, p->slots);
    return p;
}

static void* wrap_if_wanted(void* iface, const char* version) {
    if (!iface || !version) return iface;
    if (strcmp(version, "SteamInput001") == 0) {
        extern void* make_fake_steam_input(void* real);
        if (cfg_int("fake_input", 1)) { logf("steam: SteamInput001 -> fake"); return make_fake_steam_input(iface); }
        if (!g_input_proxy) g_input_proxy = make_counting_proxy(iface, version);
        return g_input_proxy;
    }
    return iface;
}

static void* __cdecl h_FindOrCreateUser(int user, const char* version) {
    void* r = o_FindOrCreateUser(user, version);
    logf("steam: FindOrCreateUserInterface(%d, %s) -> %p", user, version ? version : "(null)", r);
    return wrap_if_wanted(r, version);
}
static void* __cdecl h_CreateIface(const char* version) {
    void* r = o_CreateIface(version);
    logf("steam: CreateInterface(%s) -> %p", version ? version : "(null)", r);
    return wrap_if_wanted(r, version);
}

void install_steam_hooks() {
    o_FindOrCreateUser = (FindOrCreateUser_t)iat_hook("steam_api64.dll", "SteamInternal_FindOrCreateUserInterface", (void*)h_FindOrCreateUser);
    o_CreateIface = (CreateIface_t)iat_hook("steam_api64.dll", "SteamInternal_CreateInterface", (void*)h_CreateIface);
}

std::string steam_input_counts() {
    if (!g_input_proxy) return "no SteamInput proxy";
    std::string s = "SteamInput calls:";
    char b[48];
    for (int i = 0; i < g_input_proxy->slots; i++)
        if (g_input_proxy->counts[i]) { sprintf_s(b, " [%d]=%llu", i, (uint64_t)g_input_proxy->counts[i]); s += b; }
    return s;
}
