/* A host for the DLL's refusal reason (#1302, tests/test_1302_game_reason.py), without a game. It
 * includes llmb_cmd.c whole, so check_and_post, reason_make, reason_free and reason_field are the
 * shipped code. The engine is a stand-in with the shapes read off hoi4.exe 1.20.2.1: a wrapper
 * that passes its second argument to the validity slot (0x22e2ef0), a slot that writes its reason
 * into the MSVC std::string it is given the way the game's string assignment allocates (inline up
 * to 15 bytes; else capacity len|15, capacity + 1 bytes; from 0x1000 bytes an aligned block whose
 * start is kept just before the text, 0x27 bytes larger), and the sized operator delete
 * (0x25aa738), which here checks the block and the size it is given against what was allocated.
 * argv[1] is the log the acks go to. Exit 0 and "ok <n>". */
#include "llmb_cmd.c"
#include <stdlib.h>

uint8_t t_class_byte = 1;
static int g_posts, g_dtors, g_checks, g_allocs, g_frees, g_bad_frees, g_seen_null = -1;
static void *g_block;                   /* the last block allocated, and its size */
static uint64_t g_block_n;
static const char *g_reason;            /* what the next check writes; NULL: nothing */
static int g_valid;

static char *t_alloc(uint64_t n) {
    g_allocs++;
    if (n >= 0x1000) {
        char *block = malloc(n + 0x27);
        char *text = (char *)(((uintptr_t)block + 0x27) & ~(uintptr_t)0x1f);
        ((char **)text)[-1] = block;
        g_block = block; g_block_n = n + 0x27;
        return text;
    }
    g_block = malloc(n); g_block_n = n;
    return g_block;
}
void t_delete(void *block, uint64_t n) {
    g_frees++;
    if (block != g_block || n != g_block_n) g_bad_frees++;
    free(block);
}
/* std::string::assign as MSVC does it, into an empty string */
static void t_assign(game_string_t *s, const char *text) {
    uint64_t len = strlen(text);
    if (len <= 15) { memcpy(s->u.buf, text, len + 1); s->size = len; return; }
    uint64_t cap = len | 15;
    char *p = t_alloc(cap + 1);
    memcpy(p, text, len + 1);
    s->u.ptr = p; s->size = len; s->cap = cap;
}

typedef struct { void **vt; } t_cmd;
static void t_dtor(void *cmd, uint32_t free_it) { (void)cmd; (void)free_it; g_dtors++; }
static uint8_t t_slot(void *cmd, void *reason) {
    (void)cmd;
    g_seen_null = reason == NULL;
    if (reason && g_reason) t_assign((game_string_t *)reason, g_reason);
    return (uint8_t)g_valid;
}
static void *t_vtable[10] = {(void *)t_dtor, 0, 0, 0, 0, 0, 0, 0, 0, (void *)t_slot};

uint8_t t_wrapper(void *cmd, void *reason) {
    return (*(valid_t **)cmd)[LLMB_VALID_VTABLE_OFFSET / 8](cmd, reason);
}
uint8_t t_is_main(void) { return 1; }
uint8_t t_post(void *sink, void *cmd, uint8_t forced) {
    (void)sink; (void)cmd; (void)forced; g_posts++; return 1;
}

#define CHECK(cond) do { if (!(cond)) { printf("FAILED line %d: %s\n", __LINE__, #cond); return 1; } \
                         g_checks++; } while (0)

static void run(uint32_t seq, int valid, const char *reason) {
    t_cmd cmd = {t_vtable};
    recipe3_t r; memset(&r, 0, sizeof r); r.seq = seq; r.ctor_rva = 0x1234;
    LARGE_INTEGER f, t0; QueryPerformanceFrequency(&f); QueryPerformanceCounter(&t0);
    g_valid = valid; g_reason = reason;
    check_and_post(&r, &cmd, NULL, t0, f, 1, 2, "");
}

int main(int argc, char **argv) {
    if (argc < 2) return 2;
    g_log = fopen(argv[1], "w");
    if (!g_log) return 2;
    static char longer[5000];
    memset(longer, 'x', sizeof longer - 1);
    memcpy(longer, "#~ long:", 8);

    /* 1: a short reason (inline, nothing allocated) */
    run(1, 0, "#~ too far");
    CHECK(g_seen_null == !HAVE_REASON_EXPECTED);
    CHECK(g_dtors == 1 && g_posts == 0 && g_allocs == 0 && g_frees == 0);
    /* 2: a heap reason under 0x1000 bytes: freed once, with capacity + 1 */
    run(2, 0, "#~ none of the navies were able to move to the target");
    CHECK(g_frees == g_allocs && g_bad_frees == 0);
    /* 3: no reason at all */
    run(3, 0, NULL);
    /* 4: a very long one: the aligned block, freed from its real start with 0x27 more */
    run(4, 0, longer);
    CHECK(g_frees == g_allocs && g_bad_frees == 0);
    /* 5: pipes, control characters and the game's colour codes */
    run(5, 0, "#~ \xa7Rbad\xa7! | split\r\nline\tend");
    /* 6: a valid command posts, its reason (a tooltip) freed and not acked */
    run(6, 1, "#~ some tooltip text that is long");
    CHECK(g_posts == 1 && g_dtors == 5 && g_frees == g_allocs && g_bad_frees == 0);
    /* 7: a colour code whose marker is a control byte (G3REQ's likely-answer reasons) */
    run(7, 0, "#~ -1 \x11YArgentinean\x11! opinion of \x11YColombia\x11!\nnext");
    fclose(g_log);
    printf("ok %d allocs %d\n", g_checks, g_allocs);
    return 0;
}
