// Fake ISteamInput ("SteamInput001", Steamworks SDK ~1.47 layout, 35 methods) that pretends N controllers
// are connected and lets the control pipe decide what each one presses. With 0 fake pads every call goes to
// the real interface.
#include "common.h"
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <map>
#include <mutex>
#include <string>
#include <vector>

typedef uint64_t InputHandle_t, InputActionSetHandle_t, InputDigitalActionHandle_t, InputAnalogActionHandle_t;
typedef int EInputActionOrigin, ESteamControllerPad, ESteamInputType, EXboxOrigin, EInputSourceMode;
#pragma pack(push, 8)
struct InputDigitalActionData_t { bool bState; bool bActive; };
struct InputAnalogActionData_t { EInputSourceMode eMode; float x, y; bool bActive; };
struct InputMotionData_t { float rotQuatX, rotQuatY, rotQuatZ, rotQuatW, posAccelX, posAccelY, posAccelZ, rotVelX, rotVelY, rotVelZ; };
#pragma pack(pop)

// The real interface, same layout (only used to forward).
class ISteamInputReal {
public:
    virtual bool Init() = 0;
    virtual bool Shutdown() = 0;
    virtual void RunFrame() = 0;
    virtual int GetConnectedControllers(InputHandle_t* out) = 0;
    virtual InputActionSetHandle_t GetActionSetHandle(const char* name) = 0;
    virtual void ActivateActionSet(InputHandle_t h, InputActionSetHandle_t s) = 0;
    virtual InputActionSetHandle_t GetCurrentActionSet(InputHandle_t h) = 0;
    virtual void ActivateActionSetLayer(InputHandle_t h, InputActionSetHandle_t s) = 0;
    virtual void DeactivateActionSetLayer(InputHandle_t h, InputActionSetHandle_t s) = 0;
    virtual void DeactivateAllActionSetLayers(InputHandle_t h) = 0;
    virtual int GetActiveActionSetLayers(InputHandle_t h, InputActionSetHandle_t* out) = 0;
    virtual InputDigitalActionHandle_t GetDigitalActionHandle(const char* name) = 0;
    virtual InputDigitalActionData_t GetDigitalActionData(InputHandle_t h, InputDigitalActionHandle_t a) = 0;
    virtual int GetDigitalActionOrigins(InputHandle_t h, InputActionSetHandle_t s, InputDigitalActionHandle_t a, EInputActionOrigin* out) = 0;
    virtual InputAnalogActionHandle_t GetAnalogActionHandle(const char* name) = 0;
    virtual InputAnalogActionData_t GetAnalogActionData(InputHandle_t h, InputAnalogActionHandle_t a) = 0;
    virtual int GetAnalogActionOrigins(InputHandle_t h, InputActionSetHandle_t s, InputAnalogActionHandle_t a, EInputActionOrigin* out) = 0;
    virtual const char* GetGlyphForActionOrigin(EInputActionOrigin o) = 0;
    virtual const char* GetStringForActionOrigin(EInputActionOrigin o) = 0;
    virtual void StopAnalogActionMomentum(InputHandle_t h, InputAnalogActionHandle_t a) = 0;
    virtual InputMotionData_t GetMotionData(InputHandle_t h) = 0;
    virtual void TriggerVibration(InputHandle_t h, unsigned short l, unsigned short r) = 0;
    virtual void SetLEDColor(InputHandle_t h, uint8_t r, uint8_t g, uint8_t b, unsigned int f) = 0;
    virtual void TriggerHapticPulse(InputHandle_t h, ESteamControllerPad p, unsigned short us) = 0;
    virtual void TriggerRepeatedHapticPulse(InputHandle_t h, ESteamControllerPad p, unsigned short on, unsigned short off, unsigned short rep, unsigned int f) = 0;
    virtual bool ShowBindingPanel(InputHandle_t h) = 0;
    virtual ESteamInputType GetInputTypeForHandle(InputHandle_t h) = 0;
    virtual InputHandle_t GetControllerForGamepadIndex(int i) = 0;
    virtual int GetGamepadIndexForController(InputHandle_t h) = 0;
    virtual const char* GetStringForXboxOrigin(EXboxOrigin o) = 0;
    virtual const char* GetGlyphForXboxOrigin(EXboxOrigin o) = 0;
    virtual EInputActionOrigin GetActionOriginFromXboxOrigin(InputHandle_t h, EXboxOrigin o) = 0;
    virtual EInputActionOrigin TranslateActionOrigin(ESteamInputType t, EInputActionOrigin o) = 0;
    virtual bool GetDeviceBindingRevision(InputHandle_t h, int* maj, int* min) = 0;
    virtual uint32_t GetRemotePlaySessionID(InputHandle_t h) = 0;
};

static const InputHandle_t kBase = 0x5000;  // fake handle = kBase + pad index
static const int kMaxPads = 16;

struct PadState { std::map<uint64_t, bool> dig; std::map<uint64_t, std::pair<float, float>> ana; };

static std::mutex g_mu;
static int g_pads = 0;
static PadState g_state[kMaxPads];
static std::vector<std::string> g_sets, g_digital, g_analog;   // handle = index + 1
static std::map<InputHandle_t, InputActionSetHandle_t> g_active_set;
static uint64_t g_calls[40];

static std::string safe_str(const char* s) {
    if (!s) return "(null)";
    std::string r;
    for (int i = 0; i < 64; i++) {
        MEMORY_BASIC_INFORMATION mbi;
        if (!VirtualQuery(s + i, &mbi, sizeof mbi) || mbi.State != MEM_COMMIT) return r + "<bad>";
        char c = s[i];
        if (!c) return r;
        r += (c >= 32 && c < 127) ? c : '?';
    }
    return r + "...";
}
static uint64_t intern(std::vector<std::string>& v, const std::string& n) {
    for (size_t i = 0; i < v.size(); i++) if (v[i] == n) return i + 1;
    v.push_back(n); return v.size();
}
static int pad_of(InputHandle_t h) { int i = (int)(h - kBase); return (h >= kBase && i < g_pads) ? i : -1; }

class FakeSteamInput : public ISteamInputReal {
    ISteamInputReal* r;
    bool fake() const { return g_pads > 0; }
public:
    explicit FakeSteamInput(ISteamInputReal* real) : r(real) {}
#define CNT(i) g_calls[i]++
    bool Init() override { CNT(0); bool ok = r->Init(); logf("steaminput: Init -> %d", ok); return ok; }
    bool Shutdown() override { CNT(1); return r->Shutdown(); }
    void RunFrame() override { CNT(2); r->RunFrame(); }
    int GetConnectedControllers(InputHandle_t* out) override {
        CNT(3);
        if (!fake()) return r->GetConnectedControllers(out);
        for (int i = 0; i < g_pads; i++) out[i] = kBase + i;
        return g_pads;
    }
    InputActionSetHandle_t GetActionSetHandle(const char* name) override {
        CNT(4); std::string n = safe_str(name);
        InputActionSetHandle_t real = r->GetActionSetHandle(name);
        std::lock_guard<std::mutex> l(g_mu);
        uint64_t id = intern(g_sets, n);
        logf("steaminput: GetActionSetHandle(\"%s\") real=%llu fake=%llu", n.c_str(), real, id);
        return id;
    }
    void ActivateActionSet(InputHandle_t h, InputActionSetHandle_t s) override {
        CNT(5);
        if (pad_of(h) >= 0) { std::lock_guard<std::mutex> l(g_mu); g_active_set[h] = s; return; }
        r->ActivateActionSet(h, s);
    }
    InputActionSetHandle_t GetCurrentActionSet(InputHandle_t h) override {
        CNT(6);
        if (pad_of(h) >= 0) { std::lock_guard<std::mutex> l(g_mu); return g_active_set[h]; }
        return r->GetCurrentActionSet(h);
    }
    void ActivateActionSetLayer(InputHandle_t h, InputActionSetHandle_t s) override { CNT(7); if (pad_of(h) < 0) r->ActivateActionSetLayer(h, s); }
    void DeactivateActionSetLayer(InputHandle_t h, InputActionSetHandle_t s) override { CNT(8); if (pad_of(h) < 0) r->DeactivateActionSetLayer(h, s); }
    void DeactivateAllActionSetLayers(InputHandle_t h) override { CNT(9); if (pad_of(h) < 0) r->DeactivateAllActionSetLayers(h); }
    int GetActiveActionSetLayers(InputHandle_t h, InputActionSetHandle_t* out) override { CNT(10); return pad_of(h) >= 0 ? 0 : r->GetActiveActionSetLayers(h, out); }
    InputDigitalActionHandle_t GetDigitalActionHandle(const char* name) override {
        CNT(11); std::string n = safe_str(name);
        std::lock_guard<std::mutex> l(g_mu);
        uint64_t id = intern(g_digital, n);
        logf("steaminput: GetDigitalActionHandle(\"%s\") -> %llu", n.c_str(), id);
        return id;
    }
    InputDigitalActionData_t GetDigitalActionData(InputHandle_t h, InputDigitalActionHandle_t a) override {
        CNT(12);
        int p = pad_of(h);
        if (p < 0) return InputDigitalActionData_t{false, false};
        std::lock_guard<std::mutex> l(g_mu);
        auto it = g_state[p].dig.find(a);
        return InputDigitalActionData_t{it != g_state[p].dig.end() && it->second, true};
    }
    int GetDigitalActionOrigins(InputHandle_t h, InputActionSetHandle_t s, InputDigitalActionHandle_t a, EInputActionOrigin* out) override { CNT(13); return 0; }
    InputAnalogActionHandle_t GetAnalogActionHandle(const char* name) override {
        CNT(14); std::string n = safe_str(name);
        std::lock_guard<std::mutex> l(g_mu);
        uint64_t id = intern(g_analog, n);
        logf("steaminput: GetAnalogActionHandle(\"%s\") -> %llu", n.c_str(), id);
        return id;
    }
    InputAnalogActionData_t GetAnalogActionData(InputHandle_t h, InputAnalogActionHandle_t a) override {
        CNT(15);
        int p = pad_of(h);
        if (p < 0) return InputAnalogActionData_t{0, 0.f, 0.f, false};
        std::lock_guard<std::mutex> l(g_mu);
        auto it = g_state[p].ana.find(a);
        float x = 0, y = 0;
        if (it != g_state[p].ana.end()) { x = it->second.first; y = it->second.second; }
        return InputAnalogActionData_t{3 /* joystick move */, x, y, true};
    }
    int GetAnalogActionOrigins(InputHandle_t h, InputActionSetHandle_t s, InputAnalogActionHandle_t a, EInputActionOrigin* out) override { CNT(16); return 0; }
    const char* GetGlyphForActionOrigin(EInputActionOrigin o) override { CNT(17); return r->GetGlyphForActionOrigin(o); }
    const char* GetStringForActionOrigin(EInputActionOrigin o) override { CNT(18); return r->GetStringForActionOrigin(o); }
    void StopAnalogActionMomentum(InputHandle_t h, InputAnalogActionHandle_t a) override { CNT(19); }
    InputMotionData_t GetMotionData(InputHandle_t h) override { CNT(20); InputMotionData_t m{}; m.rotQuatW = 1; return m; }
    void TriggerVibration(InputHandle_t h, unsigned short l, unsigned short rr) override { CNT(21); }
    void SetLEDColor(InputHandle_t h, uint8_t rr, uint8_t g, uint8_t b, unsigned int f) override { CNT(22); }
    void TriggerHapticPulse(InputHandle_t h, ESteamControllerPad p, unsigned short us) override { CNT(23); }
    void TriggerRepeatedHapticPulse(InputHandle_t h, ESteamControllerPad p, unsigned short on, unsigned short off, unsigned short rep, unsigned int f) override { CNT(24); }
    bool ShowBindingPanel(InputHandle_t h) override { CNT(25); return false; }
    ESteamInputType GetInputTypeForHandle(InputHandle_t h) override { CNT(26); return pad_of(h) >= 0 ? 3 /* Xbox One */ : r->GetInputTypeForHandle(h); }
    InputHandle_t GetControllerForGamepadIndex(int i) override { CNT(27); return fake() ? (i >= 0 && i < g_pads ? kBase + i : 0) : r->GetControllerForGamepadIndex(i); }
    int GetGamepadIndexForController(InputHandle_t h) override { CNT(28); int p = pad_of(h); return p >= 0 ? p : r->GetGamepadIndexForController(h); }
    const char* GetStringForXboxOrigin(EXboxOrigin o) override { CNT(29); return r->GetStringForXboxOrigin(o); }
    const char* GetGlyphForXboxOrigin(EXboxOrigin o) override { CNT(30); return r->GetGlyphForXboxOrigin(o); }
    EInputActionOrigin GetActionOriginFromXboxOrigin(InputHandle_t h, EXboxOrigin o) override { CNT(31); return 0; }
    EInputActionOrigin TranslateActionOrigin(ESteamInputType t, EInputActionOrigin o) override { CNT(32); return o; }
    bool GetDeviceBindingRevision(InputHandle_t h, int* maj, int* mn) override { CNT(33); if (maj) *maj = 0; if (mn) *mn = 0; return false; }
    uint32_t GetRemotePlaySessionID(InputHandle_t h) override { CNT(34); return 0; }
#undef CNT
};

void* make_fake_steam_input(void* real) {
    static FakeSteamInput* inst = nullptr;
    if (!inst) {
        inst = new FakeSteamInput((ISteamInputReal*)real);
        g_pads = cfg_int("pads", 0);
        if (g_pads < 0 || g_pads > kMaxPads) g_pads = 0;
        logf("steaminput: fake with %d pads", g_pads);
    }
    return inst;
}

// ---- control pipe side ----
std::string fake_pads_set_count(int n) {
    if (n < 0 || n > kMaxPads) return "error: 0..16";
    std::lock_guard<std::mutex> l(g_mu);
    g_pads = n;
    for (auto& s : g_state) { s.dig.clear(); s.ana.clear(); }
    return "ok pads=" + std::to_string(n);
}

// "pad <i> name=1 name2=0 stick=0.5,-1"  (names as the game registered them; unknown names are an error)
std::string fake_pad_set(const std::string& args) {
    int idx = -1; char rest[1024] = {};
    if (sscanf_s(args.c_str(), "%d %1023[^\n]", &idx, rest, (unsigned)sizeof rest) < 1) return "error: pad <i> name=v ...";
    std::lock_guard<std::mutex> l(g_mu);
    if (idx < 0 || idx >= g_pads) return "error: no such pad";
    PadState& st = g_state[idx];
    std::string r = rest; size_t pos = 0; int changed = 0;
    while (pos < r.size()) {
        while (pos < r.size() && r[pos] == ' ') pos++;
        size_t end = r.find(' ', pos); if (end == std::string::npos) end = r.size();
        std::string tok = r.substr(pos, end - pos); pos = end;
        if (tok.empty()) continue;
        size_t eq = tok.find('=');
        if (eq == std::string::npos) return "error: expected name=value: " + tok;
        std::string name = tok.substr(0, eq), val = tok.substr(eq + 1);
        bool found = false;
        for (size_t i = 0; i < g_digital.size(); i++) if (g_digital[i] == name) { st.dig[i + 1] = atoi(val.c_str()) != 0; found = true; }
        for (size_t i = 0; i < g_analog.size(); i++) if (g_analog[i] == name) {
            float x = 0, y = 0; sscanf_s(val.c_str(), "%f,%f", &x, &y); st.ana[i + 1] = {x, y}; found = true;
        }
        if (!found) return "error: unknown action " + name;
        changed++;
    }
    return "ok set=" + std::to_string(changed);
}

std::string fake_pad_clear_all() {
    std::lock_guard<std::mutex> l(g_mu);
    for (auto& s : g_state) { for (auto& d : s.dig) d.second = false; for (auto& a : s.ana) a.second = {0.f, 0.f}; }
    return "ok";
}

std::string fake_input_info() {
    std::lock_guard<std::mutex> l(g_mu);
    std::string s = "pads=" + std::to_string(g_pads) + " sets:";
    for (auto& n : g_sets) s += " " + n;
    s += " | digital:"; for (auto& n : g_digital) s += " " + n;
    s += " | analog:"; for (auto& n : g_analog) s += " " + n;
    s += " | calls:";
    char b[32];
    for (int i = 0; i < 35; i++) if (g_calls[i]) { sprintf_s(b, " [%d]=%llu", i, g_calls[i]); s += b; }
    return s;
}

// "padbits <m0> <m1> ...": whole digital state of pads 0.. in one go; bit k = digital action handle k+1
// (handles in registration order, see `steamin`). Missing pads keep their state.
std::string fake_pad_bits(const std::string& args) {
    std::lock_guard<std::mutex> l(g_mu);
    const char* p = args.c_str(); int idx = 0;
    while (*p && idx < g_pads) {
        while (*p == ' ') p++;
        if (!*p) break;
        char* end; unsigned long m = strtoul(p, &end, 0);
        if (end == p) return "error: bad mask";
        for (size_t k = 0; k < g_digital.size(); k++) g_state[idx].dig[k + 1] = (m >> k) & 1;
        idx++; p = end;
    }
    return "ok pads=" + std::to_string(idx);
}
