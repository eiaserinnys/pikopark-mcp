// IDirectInput8A / IDirectInputDevice8A logging wrappers (stage 1: pass-through, observe how the game reads input).
#define DIRECTINPUT_VERSION 0x0800
#include "common.h"
#include "control.h"
#include <dinput.h>
#include <map>
#include <string>

static int g_dev_seq = 0;

static const char* devtype_str(DWORD t) {
    switch (GET_DIDEVICE_TYPE(t)) {
    case DI8DEVTYPE_KEYBOARD: return "keyboard";
    case DI8DEVTYPE_MOUSE: return "mouse";
    case DI8DEVTYPE_JOYSTICK: return "joystick";
    case DI8DEVTYPE_GAMEPAD: return "gamepad";
    case DI8DEVTYPE_DRIVING: return "driving";
    case DI8DEVTYPE_FLIGHT: return "flight";
    case DI8DEVTYPE_1STPERSON: return "1stperson";
    case DI8DEVTYPE_SUPPLEMENTAL: return "supplemental";
    default: return "other";
    }
}

static const char* format_name(LPCDIDATAFORMAT f) {
    // The game links its own copy of the c_dfDI* tables (dinput8.lib), so judge by shape, not address.
    if (!f) return "null";
    if (f->dwDataSize == 256) return "keyboard-like(256)";
    if (f->dwDataSize == sizeof(DIJOYSTATE)) return "DIJOYSTATE-like(80)";
    if (f->dwDataSize == sizeof(DIJOYSTATE2)) return "DIJOYSTATE2-like(272)";
    if (f->dwDataSize == sizeof(DIMOUSESTATE) || f->dwDataSize == sizeof(DIMOUSESTATE2)) return "mouse-like";
    return "custom";
}

class DevWrap : public IDirectInputDevice8A {
    IDirectInputDevice8A* r; ULONG refs = 1; int id; std::string name;
    std::map<std::string, int> counts;
    bool first(const char* m, int n = 3) { return ++counts[m] <= n; }
public:
    bool is_kb;
    DevWrap(IDirectInputDevice8A* real, int id_, const char* nm) : r(real), id(id_), name(nm), is_kb(name == "SysKeyboard") {}
    // IUnknown
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void** o) override {
        logf("dev%d QI %s", id, guid_str(iid));
        if (iid == IID_IUnknown || iid == IID_IDirectInputDevice8A) { *o = this; AddRef(); return S_OK; }
        return r->QueryInterface(iid, o);
    }
    ULONG STDMETHODCALLTYPE AddRef() override { return ++refs; }
    ULONG STDMETHODCALLTYPE Release() override {
        ULONG n = --refs;
        if (n == 0) { logf("dev%d released", id); r->Release(); delete this; }
        return n;
    }
    // IDirectInputDevice8A
    HRESULT STDMETHODCALLTYPE GetCapabilities(LPDIDEVCAPS c) override {
        HRESULT hr = r->GetCapabilities(c);
        if (first("caps")) logf("dev%d GetCapabilities hr=%08x axes=%u buttons=%u povs=%u flags=%08x type=%08x", id, hr, c->dwAxes, c->dwButtons, c->dwPOVs, c->dwFlags, c->dwDevType);
        return hr;
    }
    HRESULT STDMETHODCALLTYPE EnumObjects(LPDIENUMDEVICEOBJECTSCALLBACKA cb, LPVOID ref, DWORD fl) override {
        logf("dev%d EnumObjects flags=%08x", id, fl);
        return r->EnumObjects(cb, ref, fl);
    }
    HRESULT STDMETHODCALLTYPE GetProperty(REFGUID p, LPDIPROPHEADER h) override {
        HRESULT hr = r->GetProperty(p, h);
        if (first("getprop", 10)) logf("dev%d GetProperty %p obj=%u how=%u hr=%08x", id, &p, h->dwObj, h->dwHow, hr);
        return hr;
    }
    HRESULT STDMETHODCALLTYPE SetProperty(REFGUID p, LPCDIPROPHEADER h) override {
        HRESULT hr = r->SetProperty(p, h);
        if (first("setprop", 20)) {
            if (&p == &DIPROP_RANGE) {
                auto rg = (LPCDIPROPRANGE)h; logf("dev%d SetProperty RANGE obj=%u how=%u min=%ld max=%ld hr=%08x", id, h->dwObj, h->dwHow, rg->lMin, rg->lMax, hr);
            } else {
                logf("dev%d SetProperty %p obj=%u how=%u hr=%08x", id, &p, h->dwObj, h->dwHow, hr);
            }
        }
        return hr;
    }
    HRESULT STDMETHODCALLTYPE Acquire() override {
        HRESULT hr = r->Acquire(); if (first("acq")) logf("dev%d Acquire hr=%08x", id, hr);
        // the keyboard is foreground-only: when the window is in the back the controller still drives it
        if (FAILED(hr) && is_kb) return DI_OK;
        return hr;
    }
    HRESULT STDMETHODCALLTYPE Unacquire() override { HRESULT hr = r->Unacquire(); if (first("unacq")) logf("dev%d Unacquire hr=%08x", id, hr); return hr; }
    HRESULT STDMETHODCALLTYPE GetDeviceState(DWORD n, LPVOID d) override {
        HRESULT hr = r->GetDeviceState(n, d);
        if (first("state")) logf("dev%d GetDeviceState size=%u hr=%08x tid=%lu", id, n, hr, GetCurrentThreadId());
        if (is_kb && n == 256) {
            if (FAILED(hr)) { memset(d, 0, 256); hr = DI_OK; }  // not acquired (background): controller keys only
            ctl::kb_merge((uint8_t*)d);
        }
        return hr;
    }
    HRESULT STDMETHODCALLTYPE GetDeviceData(DWORD sz, LPDIDEVICEOBJECTDATA d, LPDWORD n, DWORD fl) override {
        HRESULT hr = r->GetDeviceData(sz, d, n, fl);
        if (first("data")) logf("dev%d GetDeviceData sz=%u n=%u fl=%08x hr=%08x", id, sz, n ? *n : 0, fl, hr);
        return hr;
    }
    HRESULT STDMETHODCALLTYPE SetDataFormat(LPCDIDATAFORMAT f) override {
        HRESULT hr = r->SetDataFormat(f);
        logf("dev%d SetDataFormat %s (dataSize=%u objs=%u) hr=%08x", id, format_name(f), f ? f->dwDataSize : 0, f ? f->dwNumObjs : 0, hr);
        return hr;
    }
    HRESULT STDMETHODCALLTYPE SetEventNotification(HANDLE e) override { logf("dev%d SetEventNotification", id); return r->SetEventNotification(e); }
    HRESULT STDMETHODCALLTYPE SetCooperativeLevel(HWND w, DWORD fl) override {
        HRESULT hr = r->SetCooperativeLevel(w, fl); logf("dev%d SetCooperativeLevel hwnd=%p flags=%08x hr=%08x", id, w, fl, hr); return hr;
    }
    HRESULT STDMETHODCALLTYPE GetObjectInfo(LPDIDEVICEOBJECTINSTANCEA i, DWORD o, DWORD h) override { if (first("objinfo")) logf("dev%d GetObjectInfo", id); return r->GetObjectInfo(i, o, h); }
    HRESULT STDMETHODCALLTYPE GetDeviceInfo(LPDIDEVICEINSTANCEA i) override { if (first("devinfo")) logf("dev%d GetDeviceInfo", id); return r->GetDeviceInfo(i); }
    HRESULT STDMETHODCALLTYPE RunControlPanel(HWND w, DWORD f) override { return r->RunControlPanel(w, f); }
    HRESULT STDMETHODCALLTYPE Initialize(HINSTANCE i, DWORD v, REFGUID g) override { return r->Initialize(i, v, g); }
    HRESULT STDMETHODCALLTYPE CreateEffect(REFGUID g, LPCDIEFFECT e, LPDIRECTINPUTEFFECT* o, LPUNKNOWN u) override { logf("dev%d CreateEffect", id); return r->CreateEffect(g, e, o, u); }
    HRESULT STDMETHODCALLTYPE EnumEffects(LPDIENUMEFFECTSCALLBACKA cb, LPVOID p, DWORD t) override { logf("dev%d EnumEffects", id); return r->EnumEffects(cb, p, t); }
    HRESULT STDMETHODCALLTYPE GetEffectInfo(LPDIEFFECTINFOA i, REFGUID g) override { return r->GetEffectInfo(i, g); }
    HRESULT STDMETHODCALLTYPE GetForceFeedbackState(LPDWORD s) override { return r->GetForceFeedbackState(s); }
    HRESULT STDMETHODCALLTYPE SendForceFeedbackCommand(DWORD f) override { return r->SendForceFeedbackCommand(f); }
    HRESULT STDMETHODCALLTYPE EnumCreatedEffectObjects(LPDIENUMCREATEDEFFECTOBJECTSCALLBACK cb, LPVOID p, DWORD f) override { return r->EnumCreatedEffectObjects(cb, p, f); }
    HRESULT STDMETHODCALLTYPE Escape(LPDIEFFESCAPE e) override { return r->Escape(e); }
    HRESULT STDMETHODCALLTYPE Poll() override { HRESULT hr = r->Poll(); if (first("poll")) logf("dev%d Poll hr=%08x", id, hr); return hr; }
    HRESULT STDMETHODCALLTYPE SendDeviceData(DWORD a, LPCDIDEVICEOBJECTDATA b, LPDWORD c, DWORD d) override { return r->SendDeviceData(a, b, c, d); }
    HRESULT STDMETHODCALLTYPE EnumEffectsInFile(LPCSTR f, LPDIENUMEFFECTSINFILECALLBACK cb, LPVOID p, DWORD fl) override { return r->EnumEffectsInFile(f, cb, p, fl); }
    HRESULT STDMETHODCALLTYPE WriteEffectToFile(LPCSTR f, DWORD n, LPDIFILEEFFECT e, DWORD fl) override { return r->WriteEffectToFile(f, n, e, fl); }
    HRESULT STDMETHODCALLTYPE BuildActionMap(LPDIACTIONFORMATA a, LPCSTR u, DWORD f) override { logf("dev%d BuildActionMap", id); return r->BuildActionMap(a, u, f); }
    HRESULT STDMETHODCALLTYPE SetActionMap(LPDIACTIONFORMATA a, LPCSTR u, DWORD f) override { logf("dev%d SetActionMap", id); return r->SetActionMap(a, u, f); }
    HRESULT STDMETHODCALLTYPE GetImageInfo(LPDIDEVICEIMAGEINFOHEADERA h) override { return r->GetImageInfo(h); }
};

struct EnumCtx { LPDIENUMDEVICESCALLBACKA cb; LPVOID ref; int n; };
static BOOL CALLBACK enum_tap(LPCDIDEVICEINSTANCEA d, LPVOID p) {
    auto c = (EnumCtx*)p; c->n++;
    logf("  enum: \"%s\" / \"%s\" type=%08x(%s) inst=%s prod=%s", d->tszInstanceName, d->tszProductName, d->dwDevType,
         devtype_str(d->dwDevType), guid_str(d->guidInstance), guid_str(d->guidProduct));
    BOOL r = c->cb(d, c->ref);
    if (r == DIENUM_STOP) logf("  enum: game stopped enumeration here");
    return r;
}

class DIWrap : public IDirectInput8A {
    IDirectInput8A* r; ULONG refs = 1;
public:
    explicit DIWrap(IDirectInput8A* real) : r(real) {}
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void** o) override {
        logf("di QI %s", guid_str(iid));
        if (iid == IID_IUnknown || iid == IID_IDirectInput8A) { *o = this; AddRef(); return S_OK; }
        return r->QueryInterface(iid, o);
    }
    ULONG STDMETHODCALLTYPE AddRef() override { return ++refs; }
    ULONG STDMETHODCALLTYPE Release() override {
        ULONG n = --refs;
        if (n == 0) { logf("di released"); r->Release(); delete this; }
        return n;
    }
    HRESULT STDMETHODCALLTYPE CreateDevice(REFGUID g, LPDIRECTINPUTDEVICE8A* o, LPUNKNOWN u) override {
        IDirectInputDevice8A* dev = nullptr;
        HRESULT hr = r->CreateDevice(g, &dev, u);
        const char* nm = g == GUID_SysKeyboard ? "SysKeyboard" : g == GUID_SysMouse ? "SysMouse" : "device";
        int id = ++g_dev_seq;
        logf("di CreateDevice %s (%s) hr=%08x -> dev%d", guid_str(g), nm, hr, id);
        if (FAILED(hr) || !dev) { *o = dev; return hr; }
        *o = new DevWrap(dev, id, nm);
        return hr;
    }
    HRESULT STDMETHODCALLTYPE EnumDevices(DWORD type, LPDIENUMDEVICESCALLBACKA cb, LPVOID ref, DWORD fl) override {
        static int calls = 0;
        bool lg = ++calls <= 5 || calls % 600 == 0;
        if (lg) logf("di EnumDevices #%d type=%u flags=%08x tid=%lu", calls, type, fl, GetCurrentThreadId());
        if (!lg) return r->EnumDevices(type, cb, ref, fl);
        EnumCtx c{cb, ref, 0};
        HRESULT hr = r->EnumDevices(type, enum_tap, &c, fl);
        logf("di EnumDevices #%d -> %d devices hr=%08x", calls, c.n, hr);
        return hr;
    }
    HRESULT STDMETHODCALLTYPE GetDeviceStatus(REFGUID g) override { return r->GetDeviceStatus(g); }
    HRESULT STDMETHODCALLTYPE RunControlPanel(HWND w, DWORD f) override { return r->RunControlPanel(w, f); }
    HRESULT STDMETHODCALLTYPE Initialize(HINSTANCE i, DWORD v) override { return r->Initialize(i, v); }
    HRESULT STDMETHODCALLTYPE FindDevice(REFGUID g, LPCSTR n, LPGUID o) override { return r->FindDevice(g, n, o); }
    HRESULT STDMETHODCALLTYPE EnumDevicesBySemantics(LPCSTR u, LPDIACTIONFORMATA a, LPDIENUMDEVICESBYSEMANTICSCBA cb, LPVOID p, DWORD f) override { logf("di EnumDevicesBySemantics"); return r->EnumDevicesBySemantics(u, a, cb, p, f); }
    HRESULT STDMETHODCALLTYPE ConfigureDevices(LPDICONFIGUREDEVICESCALLBACK cb, LPDICONFIGUREDEVICESPARAMSA p, DWORD f, LPVOID d) override { return r->ConfigureDevices(cb, p, f, d); }
};

HRESULT create_dinput_wrapper(void* real, REFIID riid, void** out) {
    if (riid != IID_IDirectInput8A) { logf("dinput: not the A interface, passing through unwrapped"); *out = real; return S_OK; }
    *out = static_cast<IDirectInput8A*>(new DIWrap((IDirectInput8A*)real));
    return S_OK;
}
