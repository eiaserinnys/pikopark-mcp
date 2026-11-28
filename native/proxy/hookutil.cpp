#include "common.h"
#include <cstring>

void* iat_hook(const char* dll, const char* func, void* replacement) {
    auto base = (uint8_t*)GetModuleHandleA(nullptr);
    auto dos = (IMAGE_DOS_HEADER*)base;
    auto nt = (IMAGE_NT_HEADERS*)(base + dos->e_lfanew);
    auto& dir = nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT];
    if (!dir.VirtualAddress) return nullptr;
    for (auto imp = (IMAGE_IMPORT_DESCRIPTOR*)(base + dir.VirtualAddress); imp->Name; ++imp) {
        if (_stricmp((char*)(base + imp->Name), dll) != 0) continue;
        auto names = (IMAGE_THUNK_DATA*)(base + (imp->OriginalFirstThunk ? imp->OriginalFirstThunk : imp->FirstThunk));
        auto addrs = (IMAGE_THUNK_DATA*)(base + imp->FirstThunk);
        for (; names->u1.AddressOfData; ++names, ++addrs) {
            if (IMAGE_SNAP_BY_ORDINAL(names->u1.Ordinal)) continue;
            auto ibn = (IMAGE_IMPORT_BY_NAME*)(base + names->u1.AddressOfData);
            if (strcmp((char*)ibn->Name, func) != 0) continue;
            void* orig = (void*)addrs->u1.Function;
            DWORD old;
            VirtualProtect(&addrs->u1.Function, sizeof(void*), PAGE_READWRITE, &old);
            addrs->u1.Function = (ULONG_PTR)replacement;
            VirtualProtect(&addrs->u1.Function, sizeof(void*), old, &old);
            logf("iat hook %s!%s orig=%p", dll, func, orig);
            return orig;
        }
    }
    logf("iat hook %s!%s NOT FOUND", dll, func);
    return nullptr;
}

void* vt_hook(void* obj, int index, void* replacement) {
    void** vt = *(void***)obj;
    void* orig = vt[index];
    if (orig == replacement) return nullptr;  // already hooked (shared vtable)
    DWORD old;
    VirtualProtect(&vt[index], sizeof(void*), PAGE_READWRITE, &old);
    vt[index] = replacement;
    VirtualProtect(&vt[index], sizeof(void*), old, &old);
    return orig;
}
