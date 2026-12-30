/* A host for the DLL's validation path, without a game (#542, tests/test_542_validity_wrapper.py).
 * It includes llmb_cmd.c whole, so command_valid and check_and_post are the shipped code. The
 * engine is a stand-in with the shapes read off hoi4.exe: one global byte that is 1 at rest, a
 * typed handle test that only resolves the handle while the byte is 1 and casts to the class
 * when it is 0, a wrapper that saves the byte, writes 0, calls the validity slot and restores it,
 * and a main-thread predicate. signatures.h (written by the test) points the DLL's RVAs at them;
 * the image base stays 0. argv[1] is the log the acks go to. Exit 0 and "ok <n>". */
#include "llmb_cmd.c"
#include <stdlib.h>

uint8_t t_class_byte = 1;               /* the engine's byte: 1 = typed tests only resolve */
static int t_main = 1;                  /* what the engine's main-thread predicate answers */
static int g_posts, g_dtors, g_checks, g_seen_byte = -1;

/* A command with one handle. cls: 0 = it resolves to nothing, 1 = the class the command wants,
 * 2 = another class (an army where a theatre is wanted). */
typedef struct { void **vt; int cls; } t_cmd;
static void t_dtor(void *cmd, uint32_t free_it) { (void)cmd; (void)free_it; g_dtors++; }
static uint8_t t_slot(void *cmd, uint8_t unused) {
    (void)unused;
    int cls = ((t_cmd *)cmd)->cls;
    g_seen_byte = t_class_byte;
    if (cls == 0) return 0;                         /* resolves to nothing: refused either way */
    return t_class_byte ? 1 : (uint8_t)(cls == 1);  /* byte 1: any object passes; 0: the cast */
}
static void *t_vtable[10] = {(void *)t_dtor, 0, 0, 0, 0, 0, 0, 0, 0, (void *)t_slot};

uint8_t t_wrapper(void *cmd, uint64_t unused) {
    uint8_t saved = t_class_byte; t_class_byte = 0;
    uint8_t ok = (*(valid_t **)cmd)[LLMB_VALID_VTABLE_OFFSET / 8](cmd, (uint8_t)unused);
    t_class_byte = saved;
    return ok;
}
uint8_t t_is_main(void) { return (uint8_t)t_main; }
uint8_t t_post(void *sink, void *cmd, uint8_t forced) {
    (void)sink; (void)cmd; (void)forced; g_posts++; return 1;
}

#define CHECK(cond) do { if (!(cond)) { printf("FAILED line %d: %s\n", __LINE__, #cond); return 1; } \
                         g_checks++; } while (0)

static int run(int cls, uint32_t seq) {
    t_cmd cmd = {t_vtable, cls};
    recipe3_t r; memset(&r, 0, sizeof r); r.seq = seq; r.ctor_rva = 0x1234;
    LARGE_INTEGER f, t0; QueryPerformanceFrequency(&f); QueryPerformanceCounter(&t0);
    check_and_post(&r, &cmd, NULL, t0, f, 1, 2, "");
    return 0;
}

int main(int argc, char **argv) {
    if (argc < 2) return 2;
    g_log = fopen(argv[1], "w");
    if (!g_log) return 2;

    /* 1: on the engine's main thread a handle of the wrong class is refused, through the wrapper:
     * the check ran with the byte at 0, the command is destroyed and never reaches the session */
    run(2, 1);
    CHECK(g_posts == 0 && g_dtors == 1 && g_seen_byte == 0 && t_class_byte == 1);
    /* 2: the right class still posts, the byte back at rest */
    run(1, 2);
    CHECK(g_posts == 1 && g_dtors == 1 && g_seen_byte == 0 && t_class_byte == 1);
    /* 3: a handle that resolves to nothing is refused, as before */
    run(0, 3);
    CHECK(g_posts == 1 && g_dtors == 2 && t_class_byte == 1);
    /* 4: negative control - off the main thread the slot is called itself, the byte is never
     * written, and the same wrong-class command goes through: the guard the DLL had before */
    t_main = 0;
    run(2, 4);
    CHECK(g_posts == 2 && g_dtors == 2 && g_seen_byte == 1 && t_class_byte == 1);
    /* 5: there too, a handle that resolves to nothing is still refused */
    run(0, 5);
    CHECK(g_posts == 2 && g_dtors == 3 && g_seen_byte == 1);
    /* 6: a state read names the path a post would take on this thread, and posts nothing */
    cmd_t st; memset(&st, 0, sizeof st); st.wire = 2; st.r.seq = 6; st.r.flags = FLAG_STATE;
    post_command(&st);
    t_main = 1; st.r.seq = 7;
    post_command(&st);
    CHECK(g_posts == 2 && g_dtors == 3 && t_class_byte == 1);
    fclose(g_log);
    printf("ok %d\n", g_checks);
    return 0;
}
