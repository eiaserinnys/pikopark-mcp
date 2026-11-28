// Memory discovery helpers (MSVC x64 RTTI):
//   - every CompleteObjectLocator in the exe -> class name, vtable address
//   - census: scan private RW memory for objects whose first qword is a known vtable
//   - read: hex dump
#include "common.h"
#include <cstdio>
#include <map>
#include <string>
#include <unordered_map>
#include <vector>

struct VtInfo { std::string name; uint32_t offset; };
static std::unordered_map<uint64_t, VtInfo> g_vt;   // vtable address -> class
static bool g_vt_built = false;

#pragma pack(push, 4)
struct COL { uint32_t sig, offset, cdOffset, pType, pClass, pSelf; };
#pragma pack(pop)

static void build_vtables() {
    if (g_vt_built) return;
    g_vt_built = true;
    auto base = (uint8_t*)GetModuleHandleA(nullptr);
    auto nt = (IMAGE_NT_HEADERS*)(base + ((IMAGE_DOS_HEADER*)base)->e_lfanew);
    auto sec = IMAGE_FIRST_SECTION(nt);
    uint8_t* rdata = nullptr; size_t rsz = 0;
    for (int i = 0; i < nt->FileHeader.NumberOfSections; i++)
        if (memcmp(sec[i].Name, ".rdata", 6) == 0) { rdata = base + sec[i].VirtualAddress; rsz = sec[i].Misc.VirtualSize; }
    if (!rdata) { logf("mem: no .rdata"); return; }
    std::unordered_map<uint64_t, VtInfo> cols;  // COL address -> info
    for (size_t o = 0; o + sizeof(COL) <= rsz; o += 4) {
        auto c = (COL*)(rdata + o);
        if (c->sig != 1 || c->pSelf != (uint32_t)((uint8_t*)c - base)) continue;
        const char* nm = (const char*)(base + c->pType + 16);
        if (nm[0] != '.' || nm[1] != '?') continue;
        std::string n(nm);
        // ".?AVName@@" / ".?AUName@@" -> Name (templates keep their mangled form)
        if (n.size() > 6 && n.compare(n.size() - 2, 2, "@@") == 0 && n.find('?', 2) == std::string::npos) n = n.substr(4, n.size() - 6);
        cols[(uint64_t)c] = VtInfo{n, c->offset};
    }
    for (size_t o = 0; o + 16 <= rsz; o += 8) {
        uint64_t q = *(uint64_t*)(rdata + o);
        auto it = cols.find(q);
        if (it != cols.end()) g_vt[(uint64_t)(rdata + o + 8)] = it->second;
    }
    logf("mem: %zu COLs, %zu vtables", cols.size(), g_vt.size());
}

std::string mem_vtables(const std::string& filter) {
    build_vtables();
    std::string s; int n = 0;
    for (auto& kv : g_vt)
        if (filter.empty() || kv.second.name.find(filter) != std::string::npos) {
            char b[300]; sprintf_s(b, "%s%s@%llx+%u", n ? " " : "", kv.second.name.c_str(), kv.first, kv.second.offset);
            s += b; if (++n >= 4000) break;
        }
    return "ok " + s;
}

// Scan private committed RW memory. For each object (8-aligned qword == known vtable at offset 0 of the
// complete object) record it. Writes "addr class" lines to `path`; replies with per-class counts.
std::string mem_census(const std::string& path, const std::string& filter) {
    build_vtables();
    FILE* f = nullptr; fopen_s(&f, path.c_str(), "w");
    if (!f) return "error: cannot open " + path;
    std::map<std::string, int> counts;
    uint8_t* p = nullptr; MEMORY_BASIC_INFORMATION mbi; size_t scanned = 0;
    while (VirtualQuery(p, &mbi, sizeof mbi)) {
        uint8_t* next = (uint8_t*)mbi.BaseAddress + mbi.RegionSize;
        if (mbi.State == MEM_COMMIT && mbi.Type == MEM_PRIVATE && (mbi.Protect & (PAGE_READWRITE)) && !(mbi.Protect & PAGE_GUARD)) {
            auto q = (uint64_t*)mbi.BaseAddress; size_t n = mbi.RegionSize / 8;
            scanned += mbi.RegionSize;
            for (size_t i = 0; i < n; i++) {
                auto it = g_vt.find(q[i]);
                if (it == g_vt.end() || it->second.offset != 0) continue;
                if (!filter.empty() && it->second.name.find(filter) == std::string::npos) continue;
                counts[it->second.name]++;
                fprintf(f, "%llx %s\n", (uint64_t)&q[i], it->second.name.c_str());
            }
        }
        if (next <= p) break;
        p = next;
    }
    fclose(f);
    std::string s = "ok scannedMB=" + std::to_string(scanned >> 20);
    for (auto& kv : counts) s += " " + kv.first + "=" + std::to_string(kv.second);
    return s;
}

std::string mem_read(uint64_t addr, size_t len) {
    if (len > 65536) len = 65536;
    MEMORY_BASIC_INFORMATION mbi;
    if (!VirtualQuery((void*)addr, &mbi, sizeof mbi) || mbi.State != MEM_COMMIT ||
        addr + len > (uint64_t)mbi.BaseAddress + mbi.RegionSize || (mbi.Protect & (PAGE_NOACCESS | PAGE_GUARD)))
        return "error: not readable";
    std::string s = "ok ";
    char b[4];
    for (size_t i = 0; i < len; i++) { sprintf_s(b, "%02x", ((uint8_t*)addr)[i]); s += b; }
    return s;
}

// class name for a vtable value (or empty)
std::string mem_class_of(uint64_t vt) {
    build_vtables();
    auto it = g_vt.find(vt);
    return it == g_vt.end() ? "" : it->second.name;
}

// Every 8-aligned location in private RW memory holding `value` (pointer back-references).
std::string mem_findptr(uint64_t value, int max) {
    std::string s = "ok"; int n = 0;
    uint8_t* p = nullptr; MEMORY_BASIC_INFORMATION mbi;
    while (n < max && VirtualQuery(p, &mbi, sizeof mbi)) {
        uint8_t* next = (uint8_t*)mbi.BaseAddress + mbi.RegionSize;
        if (mbi.State == MEM_COMMIT && mbi.Type == MEM_PRIVATE && (mbi.Protect & PAGE_READWRITE) && !(mbi.Protect & PAGE_GUARD)) {
            auto q = (uint64_t*)mbi.BaseAddress; size_t cnt = mbi.RegionSize / 8;
            for (size_t i = 0; i < cnt && n < max; i++)
                if (q[i] == value) { char b[24]; sprintf_s(b, " %llx", (uint64_t)&q[i]); s += b; n++; }
        }
        if (next <= p) break;
        p = next;
    }
    return s;
}

// Discovery only (teleporting actors to trigger states): write raw bytes, guarded.
std::string mem_write(uint64_t addr, const std::string& hex) {
    if (hex.size() % 2 || hex.size() > 512) return "error: hex";
    MEMORY_BASIC_INFORMATION mbi;
    if (!VirtualQuery((void*)addr, &mbi, sizeof mbi) || mbi.State != MEM_COMMIT || !(mbi.Protect & PAGE_READWRITE)) return "error: not writable";
    for (size_t i = 0; i < hex.size(); i += 2) ((uint8_t*)addr)[i / 2] = (uint8_t)strtoul(hex.substr(i, 2).c_str(), nullptr, 16);
    return "ok";
}
