// Live game state read in-process (PICO PARK build 26070852), one JSON line per request.
//   [image+0xb9a038] SeqManager ->+0x08 current Seq ->(SeqStage)+0x90 SideActionStage ->+0x130 list heads[6]
//   actor: +0x00 vtable, +0x14 name char[], +0x44 x, +0x48 y (float, bottom), +0x60 next (circular)
//   SideActionPlayer: +0x110 vx, +0x114 vy, +0x408 state object (class = state), +0x410 state id
// All reads are guarded: a stale pointer gives a shorter answer, never a crash.
#include "common.h"
#include <cstdio>
#include <string>

std::string mem_class_of(uint64_t vt);  // mem.cpp

static const uint64_t kSeqManagerRva = 0xB9A038;
static const int kGroups = 6;

static bool safe_copy(void* dst, uint64_t src, size_t n) {
    __try { memcpy(dst, (const void*)src, n); return true; }
    __except (EXCEPTION_EXECUTE_HANDLER) { return false; }
}
template <class T> static bool rd(uint64_t a, T& v) { return a > 0x10000 && safe_copy(&v, a, sizeof v); }

static std::string class_of(uint64_t obj) {
    uint64_t vt = 0;
    if (!rd(obj, vt)) return "";
    return mem_class_of(vt);
}

static void json_str(std::string& s, const char* p) {
    s += '"';
    for (; *p; p++) {
        unsigned char c = (unsigned char)*p;
        if (c == '"' || c == '\\') { s += '\\'; s += (char)c; }
        else if (c >= 32 && c < 127) s += (char)c;
    }
    s += '"';
}

static std::string short_class(std::string c) {
    if (c.rfind("SideAction", 0) == 0) c = c.substr(10);
    return c;
}

// The current Seq holds its SideActionStage at a class-specific offset (SeqStage +0x90, SeqTitle +0x1328):
// find it by looking for a pointer to a SideActionStage in the Seq object, cached per Seq class.
uint64_t state_stage(std::string* seq_class) {
    static std::string cached_cls; static uint64_t cached_off = 0;
    uint64_t base = (uint64_t)GetModuleHandleA(nullptr), seqm = 0, seq = 0, stage = 0;
    if (!rd(base + kSeqManagerRva, seqm) || !rd(seqm + 8, seq)) return 0;
    std::string sc = class_of(seq);
    if (seq_class) *seq_class = sc;
    if (sc.empty()) return 0;
    if (sc == cached_cls && rd(seq + cached_off, stage) && class_of(stage) == "SideActionStage") return stage;
    for (uint64_t off = 8; off < 0x2000; off += 8) {
        if (rd(seq + off, stage) && stage > 0x10000 && class_of(stage) == "SideActionStage") {
            cached_cls = sc; cached_off = off;
            return stage;
        }
    }
    return 0;
}

std::string state_actors_json(uint64_t frame) {
    std::string seqc;
    uint64_t stage = state_stage(&seqc);
    char b[256];
    sprintf_s(b, "{\"frame\":%llu,\"seq\":", frame);
    std::string s = b;
    json_str(s, seqc.c_str());
    if (stage) {  // camera: left/top of the view in world units (stage+0xa0, +0xa4)
        float cx = 0, cy = 0; rd(stage + 0xa0, cx); rd(stage + 0xa4, cy);
        sprintf_s(b, ",\"cam\":[%.2f,%.2f]", cx, cy); s += b;
    }
    s += ",\"actors\":[";
    bool first = true;
    uint64_t heads = 0, hd[kGroups] = {};
    if (stage && rd(stage + 0x130, heads) && safe_copy(hd, heads, sizeof hd)) {
        for (int g = 0; g < kGroups; g++) {
            uint64_t node = hd[g];
            for (int n = 0; node && n < 2000; n++) {
                uint8_t d[0x80];
                if (!safe_copy(d, node, sizeof d)) break;
                std::string cls = short_class(mem_class_of(*(uint64_t*)d));
                char name[33] = {};
                memcpy(name, d + 0x14, 32);
                for (char& c : name) { if (!c) break; if (c < 32 || c > 126) { name[0] = 0; break; } }
                float x = *(float*)(d + 0x44), y = *(float*)(d + 0x48);
                if (!first) s += ',';
                first = false;
                sprintf_s(b, "{\"g\":%d,\"a\":\"%llx\",\"c\":", g, node);
                s += b; json_str(s, cls.c_str());
                s += ",\"n\":"; json_str(s, name);
                sprintf_s(b, ",\"x\":%.2f,\"y\":%.2f", x, y);
                s += b;
                if (cls == "Player") {
                    float vx = 0, vy = 0; uint64_t stobj = 0; int stid = 0;
                    rd(node + 0x110, vx); rd(node + 0x114, vy); rd(node + 0x408, stobj); rd(node + 0x410, stid);
                    std::string st = class_of(stobj);
                    if (st.rfind("SideActionPlayerState", 0) == 0) st = st.substr(21);
                    float face = 0; rd(node + 0x370, face);   // sprite x scale: 1 right, -1 left
                    sprintf_s(b, ",\"vx\":%.3f,\"vy\":%.3f,\"face\":%d,\"sid\":%d,\"st\":", vx, vy, face < 0 ? -1 : 1, stid);
                    s += b; json_str(s, st.c_str());
                } else if (cls == "Goal") {
                    int open = 0; rd(node + 0x3f8, open);     // 1 once the key opened it
                    sprintf_s(b, ",\"open\":%d", open ? 1 : 0); s += b;
                } else if (cls == "Switch") {
                    uint32_t fl = 0; rd(node + 0x404, fl);    // bit 2: pressed (the "switch" sound plays when it sets)
                    sprintf_s(b, ",\"on\":%d", (fl & 2) ? 1 : 0); s += b;
                }
                s += '}';
                uint64_t next = *(uint64_t*)(d + 0x60);
                if (next == hd[g]) break;
                node = next;
            }
        }
    }
    s += "]}";
    return s;
}
