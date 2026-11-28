// Vectored exception handler: log fatal-looking exceptions with a module+offset stack (x64 unwind, no dbghelp).
#include "common.h"
#include <cstdio>

static void describe(DWORD64 addr, char* out, size_t n) {
    HMODULE mod = nullptr;
    if (GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT, (LPCSTR)addr, &mod) && mod) {
        char name[MAX_PATH]; GetModuleFileNameA(mod, name, MAX_PATH);
        const char* base = strrchr(name, '\\'); base = base ? base + 1 : name;
        sprintf_s(out, n, "%s+0x%llx", base, addr - (DWORD64)mod);
    } else {
        sprintf_s(out, n, "0x%llx", addr);
    }
}

static LONG CALLBACK veh(EXCEPTION_POINTERS* ep) {
    DWORD code = ep->ExceptionRecord->ExceptionCode;
    if (code != EXCEPTION_ACCESS_VIOLATION && code != EXCEPTION_STACK_OVERFLOW && code != 0xC0000374 && code != EXCEPTION_ILLEGAL_INSTRUCTION)
        return EXCEPTION_CONTINUE_SEARCH;
    static volatile LONG reported = 0;
    if (InterlockedIncrement(&reported) > 3) return EXCEPTION_CONTINUE_SEARCH;
    char where[300]; describe((DWORD64)ep->ExceptionRecord->ExceptionAddress, where, sizeof where);
    ULONG_PTR info0 = ep->ExceptionRecord->NumberParameters > 0 ? ep->ExceptionRecord->ExceptionInformation[0] : 0;
    ULONG_PTR info1 = ep->ExceptionRecord->NumberParameters > 1 ? ep->ExceptionRecord->ExceptionInformation[1] : 0;
    logf("EXCEPTION %08lx at %s (op=%llu addr=%p) tid=%lu", code, where, (uint64_t)info0, (void*)info1, GetCurrentThreadId());
    if (code == EXCEPTION_STACK_OVERFLOW) return EXCEPTION_CONTINUE_SEARCH;  // no room to walk
    CONTEXT ctx = *ep->ContextRecord;
    for (int i = 0; i < 24 && ctx.Rip; i++) {
        describe(ctx.Rip, where, sizeof where);
        logf("  #%02d %s", i, where);
        DWORD64 imgbase = 0;
        PRUNTIME_FUNCTION fn = RtlLookupFunctionEntry(ctx.Rip, &imgbase, nullptr);
        if (!fn) {  // leaf function: return address is at [rsp]
            ctx.Rip = *(DWORD64*)ctx.Rsp; ctx.Rsp += 8;
        } else {
            PVOID hd; DWORD64 est;
            RtlVirtualUnwind(UNW_FLAG_NHANDLER, imgbase, ctx.Rip, fn, &ctx, &hd, &est, nullptr);
        }
    }
    return EXCEPTION_CONTINUE_SEARCH;
}

void install_crash_logger() {
    AddVectoredExceptionHandler(1, veh);
}
