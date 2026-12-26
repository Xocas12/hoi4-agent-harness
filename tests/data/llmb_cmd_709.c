/* A host for #709 (tests/test_709_dll_hardening.py). It includes llmb_cmd.c whole, so
 * install_present_hook and build_action are the shipped code, and puts stand-ins in place of
 * D3D11CreateDeviceAndSwapChain (a swap chain whose vtable is in a page this program owns) and,
 * when argv[1] is "deny", VirtualProtect (which then fails as on a hardened page).
 *
 *   argv[1]  "deny": VirtualProtect fails; the hook must not be installed and the slot must keep
 *            the game's Present. "allow": the real VirtualProtect on a read-only page; the hook is
 *            installed and the page is read-only again after.
 *   argv[2]  the log the DLL writes.
 *
 * Then, either way, build_action with a stand-in action constructor that KEEPS the pointers it
 * is handed: they must point into a block from the game's operator_new that still holds the
 * actor, the target and the date after build_action has returned. Exit 0 and "ok <n>". */
#include <windows.h>
#include <d3d11.h>
#include <dxgi.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int g_deny;
static BOOL WINAPI t_vprotect(LPVOID addr, SIZE_T n, DWORD prot, PDWORD old) {
    if (g_deny) { SetLastError(ERROR_ACCESS_DENIED); return FALSE; }
    return VirtualProtect(addr, n, prot, old);
}
static HRESULT WINAPI t_create(IDXGIAdapter *, D3D_DRIVER_TYPE, HMODULE, UINT,
                               const D3D_FEATURE_LEVEL *, UINT, UINT, const DXGI_SWAP_CHAIN_DESC *,
                               IDXGISwapChain **, ID3D11Device **, D3D_FEATURE_LEVEL *,
                               ID3D11DeviceContext **);
#define VirtualProtect t_vprotect
#define D3D11CreateDeviceAndSwapChain t_create
#include "llmb_cmd.c"
#undef VirtualProtect
#undef D3D11CreateDeviceAndSwapChain

extern char __ImageBase;
#define T_RVA32(s) ((uint32_t)((uintptr_t)&(s) - (uintptr_t)&__ImageBase))
uint8_t t_class_byte = 1;
static int g_checks;

/* --- the stand-in swap chain: three COM objects whose vtables are one read-only page ----------- */
static int g_releases;
static ULONG STDMETHODCALLTYPE t_release(void *self) { (void)self; g_releases++; return 0; }
static HRESULT STDMETHODCALLTYPE t_game_present(IDXGISwapChain *s, UINT a, UINT b) {
    (void)s; (void)a; (void)b; return S_OK;
}
static void **g_vtbl;                       /* the page: slot 2 Release, slot 8 Present */
static void *g_sc[1], *g_dev[1], *g_ctx[1];
static HRESULT WINAPI t_create(IDXGIAdapter *ad, D3D_DRIVER_TYPE dt, HMODULE sw, UINT fl,
                               const D3D_FEATURE_LEVEL *lv, UINT nlv, UINT ver,
                               const DXGI_SWAP_CHAIN_DESC *sd, IDXGISwapChain **sc,
                               ID3D11Device **dev, D3D_FEATURE_LEVEL *got, ID3D11DeviceContext **ctx) {
    (void)ad; (void)dt; (void)sw; (void)fl; (void)lv; (void)nlv; (void)ver; (void)sd; (void)got;
    g_sc[0] = g_vtbl; g_dev[0] = g_vtbl; g_ctx[0] = g_vtbl;
    *sc = (IDXGISwapChain *)g_sc; *dev = (ID3D11Device *)g_dev; *ctx = (ID3D11DeviceContext *)g_ctx;
    return S_OK;
}

/* --- the stand-in engine for build_action ------------------------------------------------------ */
static uint32_t g_news[8]; static void *g_ptrs[8]; static int g_new_n;
void *t_opnew(uint64_t size) {
    void *p = malloc(size);
    g_news[g_new_n & 7] = (uint32_t)size; g_ptrs[g_new_n++ & 7] = p;
    return p;
}
static uint8_t g_state[0x600];
void *t_game = g_state;
static int t_when_a, t_when_b;
typedef struct { void *first; int32_t date; int32_t pad; void *second; } t_when;
static int32_t *g_actor, *g_target; static t_when *g_when;
void *t_action_ctor(void *action, int32_t *actor, int32_t *target, t_when *when) {
    g_actor = actor; g_target = target; g_when = when;          /* kept, not copied */
    return action;
}
void *t_outer_ctor(void *obj, void *action) { *(void **)((char *)obj + 0x28) = action; return obj; }
uint8_t t_post(void *sink, void *cmd, uint8_t forced) { (void)sink; (void)cmd; (void)forced; return 1; }

#define CHECK(cond) do { if (!(cond)) { printf("FAILED line %d: %s\n", __LINE__, #cond); return 1; } \
                         g_checks++; } while (0)

static int inside(const void *p, size_t n, const void *block, size_t size) {
    return (const char *)p >= (const char *)block && (const char *)p + n <= (const char *)block + size;
}
/* Clobber the stack build_action ran on, as the next calls on the render thread would. */
static __attribute__((noinline)) void scribble(void) {
    volatile uint8_t junk[4096];
    for (size_t i = 0; i < sizeof junk; i++) junk[i] = 0xa5;
}

int main(int argc, char **argv) {
    if (argc < 3) return 2;
    g_deny = strcmp(argv[1], "deny") == 0;
    g_log = fopen(argv[2], "w");
    if (!g_log) return 2;
    g_base = (HMODULE)&__ImageBase; g_text_lo = 0; g_text_hi = 0xffffffffu;

    /* 1: the Present slot, in a page the program owns and makes read-only, as dxgi's is */
    g_vtbl = VirtualAlloc(NULL, 4096, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    CHECK(g_vtbl != NULL);
    g_vtbl[2] = (void *)t_release; g_vtbl[8] = (void *)t_game_present;
    DWORD was;
    CHECK(VirtualProtect(g_vtbl, 4096, PAGE_READONLY, &was));
    int failed = install_present_hook();
    MEMORY_BASIC_INFORMATION mbi;
    CHECK(VirtualQuery(&g_vtbl[8], &mbi, sizeof mbi) == sizeof mbi);
    if (g_deny) {
        /* a failed VirtualProtect: reported, nothing written, the slot is the game's */
        CHECK(failed == 1);
        CHECK(g_vtbl[8] == (void *)t_game_present);
        CHECK(g_present_orig == NULL);
    } else {
        CHECK(failed == 0);
        CHECK(g_vtbl[8] == (void *)present_hook && g_present_orig == t_game_present);
    }
    CHECK(mbi.Protect == PAGE_READONLY);          /* read-only after, either way */
    CHECK(g_releases == 3);                       /* the three objects released, either way */

    /* 2: build_action's arguments outlive the call */
    *(int32_t *)(g_state + 0x468) = 17001234;
    cmd_t c;
    memset(&c, 0, sizeof c);
    c.wire = 4; c.r.argc = 7; c.r.size = 0x30; c.r.ctor_rva = T_RVA32(t_outer_ctor);
    c.r.arg[0] = T_RVA32(t_action_ctor); c.r.arg[1] = 120; c.r.arg[2] = 5; c.r.arg[3] = 7;
    c.r.arg[4] = T_RVA32(t_when_a); c.r.arg[5] = T_RVA32(t_when_b); c.r.arg[6] = 0x468;
    const char *why = "";
    int before = g_new_n;
    void *obj = build_action(&c, &why);
    scribble();
    CHECK(obj != NULL);
    CHECK(g_new_n == before + 3 && g_news[(before + 2) & 7] == 32);
    void *block = g_ptrs[(before + 2) & 7];
    CHECK(inside(g_actor, 4, block, 32) && inside(g_target, 4, block, 32)
          && inside(g_when, sizeof *g_when, block, 32));
    CHECK(*g_actor == 5 && *g_target == 7 && g_when->date == 17001234
          && g_when->first == (void *)&t_when_a && g_when->second == (void *)&t_when_b);
    fclose(g_log);
    printf("ok %d\n", g_checks);
    return 0;
}
