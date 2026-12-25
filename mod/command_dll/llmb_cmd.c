/* llmb_cmd.dll - the command channel (docs/llm-control-design.md, #479).
 *
 * Loaded into a running hoi4.exe from a folder OUTSIDE the install (never the game folder). It
 * does nothing until a message arrives on its pipe, and nothing at all if the image it was built
 * for does not match the one it is loaded into. Its one job: on the game's own render thread,
 * build a CCommand from a baked recipe and hand it to the game's generic post function - exactly
 * what the UI and the game's AI do - so the order is charged and validated by the engine, with no
 * console, click or keypress.
 *
 * It verifies, at load, every address and byte signature in signatures.h (generated from the
 * executable by hoi4_harness.cmdmap, read-only). On ANY mismatch it writes the reason to its log
 * and never touches the game. The person is playing another country; this is single-player only.
 *
 * Runtime behaviour (the Present hook, the command construction, the ack timing) is proven only by
 * the rig probes P2/P3; this file is built offline and its compile is all that is checked here.
 */
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include "signatures.h"

/* --- the game functions we call, by the ABI the command map read off the executable ------------ */
typedef void *(*opnew_t)(uint32_t size);              /* operator new: rcx=size -> ptr            */
typedef void (*generic_post_t)(void *command);        /* post this command as the AI would (rcx)  */

static HINSTANCE g_self;   /* our own module, for our folder */
static HMODULE g_base;          /* the loaded hoi4.exe image base                                  */
static FILE   *g_log;
static volatile LONG g_ready;   /* 1 once signatures matched and the hook is in                    */

#define RVA(x) ((void *)((uintptr_t)g_base + (uintptr_t)(x)))

static void logf(const char *fmt, ...) {
    if (!g_log) return;
    va_list ap; va_start(ap, fmt); vfprintf(g_log, fmt, ap); va_end(ap);
    fputc('\n', g_log); fflush(g_log);
}

/* Compare the first N bytes at an RVA with a baked signature. */
static int sig_ok(uint32_t rva, const uint8_t *want, size_t n, const char *what) {
    if (memcmp(RVA(rva), want, n) == 0) return 1;
    logf("signature mismatch: %s at rva 0x%x", what, rva);
    return 0;
}

static int signatures_match(void) {
    const IMAGE_DOS_HEADER *dos = (const IMAGE_DOS_HEADER *)g_base;
    const IMAGE_NT_HEADERS *nt = (const IMAGE_NT_HEADERS *)((const char *)g_base + dos->e_lfanew);
    if (nt->FileHeader.TimeDateStamp != LLMB_PE_TIMESTAMP) {
        logf("PE timestamp: want %u, got %u", LLMB_PE_TIMESTAMP, nt->FileHeader.TimeDateStamp);
        return 0;
    }
    return sig_ok(LLMB_GENERIC_POST_RVA, LLMB_GENERIC_POST_SIG, sizeof LLMB_GENERIC_POST_SIG,
                  "generic_post")
        && sig_ok(LLMB_SESSION_POST_RVA, LLMB_SESSION_POST_SIG, sizeof LLMB_SESSION_POST_SIG,
                  "session_post")
        && sig_ok(LLMB_OPERATOR_NEW_RVA, LLMB_OPERATOR_NEW_SIG, sizeof LLMB_OPERATOR_NEW_SIG,
                  "operator_new");
}

/* Build a command from a recipe and post it. Runs ONLY on the render thread (from the hook). The
 * recipe's ctor is called with the already-allocated object in rcx and up to four POD arguments the
 * pipe carried; which arguments a command needs is per-kind work verified in the rig. */
typedef struct { uint32_t ctor_rva, size; uint64_t arg[4]; uint32_t argc; } recipe_t;

static void post_command(const recipe_t *r) {
    opnew_t opnew = (opnew_t)RVA(LLMB_OPERATOR_NEW_RVA);
    void *obj = opnew(r->size);
    if (!obj) { logf("operator_new returned null for size %u", r->size); return; }
    /* ctor(obj, arg0, arg1, arg2, arg3) - Microsoft x64: rcx=obj, rdx/r8/r9 then stack. */
    typedef void (*ctor4_t)(void *, uint64_t, uint64_t, uint64_t, uint64_t);
    ((ctor4_t)RVA(r->ctor_rva))(obj, r->arg[0], r->arg[1], r->arg[2], r->arg[3]);
    ((generic_post_t)RVA(LLMB_GENERIC_POST_RVA))(obj);
    logf("LLMB|v5|dll|ack|ctor=0x%x", r->ctor_rva);
}

/* --- the pipe, drained on the render thread via a vtable hook of IDXGISwapChain::Present -------- */
/* The hook install (a dummy swapchain to read Present's vtable slot, then swap it) and the drain
 * are written for the rig run; kept compact here and gated by g_ready. P2 confirms no console
 * appears and the acks land. */

static HANDLE g_pipe = INVALID_HANDLE_VALUE;

static void drain_pipe_once(void) {
    if (!g_ready || g_pipe == INVALID_HANDLE_VALUE) return;
    recipe_t r; DWORD got = 0;
    while (PeekNamedPipe(g_pipe, NULL, 0, NULL, &got, NULL) && got >= sizeof r) {
        if (!ReadFile(g_pipe, &r, sizeof r, &got, NULL) || got != sizeof r) break;
        if (r.argc <= 4) post_command(&r);        /* a malformed message is dropped, not posted */
    }
}

static DWORD WINAPI init_thread(LPVOID unused) {
    (void)unused;
    char path[MAX_PATH];
    GetModuleFileNameA(g_self, path, sizeof path);         /* our own folder, not the game */
    char *slash = strrchr(path, '\\'); if (slash) strcpy(slash + 1, "llmb_cmd.log");
    g_log = fopen(path, "a");
    g_base = GetModuleHandleA(NULL);
    if (!signatures_match()) { logf("signatures did not match; doing nothing"); return 0; }
    char pipe[64]; snprintf(pipe, sizeof pipe, "\\\\.\\pipe\\llmb-cmd-%lu", GetCurrentProcessId());
    g_pipe = CreateNamedPipeA(pipe, PIPE_ACCESS_INBOUND, PIPE_TYPE_MESSAGE | PIPE_WAIT, 1,
                              0, 65536, 0, NULL);
    /* install_present_hook() goes here (rig); it sets g_ready once the hook calls drain_pipe_once */
    (void)drain_pipe_once;
    logf("llmb_cmd ready: signatures matched, pipe %s", pipe);
    return 0;
}

BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, LPVOID reserved) {
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        g_self = inst;
        DisableThreadLibraryCalls(inst);
        CreateThread(NULL, 0, init_thread, NULL, 0, NULL);
    }
    return TRUE;
}
