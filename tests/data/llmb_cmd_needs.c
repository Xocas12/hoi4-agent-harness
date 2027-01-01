/* A host for post_command's FLAG_CLASS_TESTS gate, without a game (#537,
 * tests/test_537_order_group_guarded.py). It includes llmb_cmd.c whole, so post_command is the
 * shipped code. The engine is a stand-in: a game global, an in-game idler whose vtable hands out
 * the sink, a factory that makes a command with one handle, the class-test byte, the wrapper
 * and the main-thread predicate (as in llmb_cmd_guard.c). signatures.h (written by the test)
 * gives every address as an RVA from this program's own image base. argv[1] is the log the
 * acks go to. Exit 0 and "ok <n>". */
#include "llmb_cmd.c"
#include <stdlib.h>

extern char __ImageBase;
uint8_t t_class_byte = 1;
static int t_main = 1;
static int g_posts, g_dtors, g_made, g_checks;

/* cls at +0x28: 0 resolves to nothing, 1 the class wanted, 2 another class */
typedef struct { void **vt; uint8_t base[0x20]; uint8_t cls; } t_cmd;
static void t_dtor(void *cmd, uint32_t free_it) { (void)free_it; g_dtors++; free(cmd); }
static uint8_t t_slot(void *cmd, void *unused) {
    (void)unused;
    int cls = ((t_cmd *)cmd)->cls;
    if (cls == 0) return 0;
    return t_class_byte ? 1 : (uint8_t)(cls == 1);
}
static void *t_vtable[10] = {(void *)t_dtor, 0, 0, 0, 0, 0, 0, 0, 0, (void *)t_slot};
void *t_factory(void) {
    t_cmd *c = calloc(1, sizeof *c); c->vt = t_vtable; g_made++; return c;
}
uint8_t t_wrapper(void *cmd, void *unused) {
    uint8_t saved = t_class_byte; t_class_byte = 0;
    uint8_t ok = (*(valid_t **)cmd)[LLMB_VALID_VTABLE_OFFSET / 8](cmd, unused);
    t_class_byte = saved;
    return ok;
}
uint8_t t_is_main(void) { return (uint8_t)t_main; }
uint8_t t_post(void *sink, void *cmd, uint8_t forced) {
    (void)sink; (void)forced; g_posts++; free(cmd); return 1;
}

/* the idler: its vtable's slot 0x88/8 hands out the sink */
static int t_sink_object;
static void *t_get_sink(void *idler) { (void)idler; return &t_sink_object; }
void *t_idler_vtable[0x90 / 8];
void **t_idler_object = t_idler_vtable;     /* an object whose first word is its vtable */
void *t_idler = &t_idler_object;            /* the global that holds the current idler */
void *t_game = &t_sink_object;              /* the game global: not null */

#define CHECK(cond) do { if (!(cond)) { printf("FAILED line %d: %s\n", __LINE__, #cond); return 1; } \
                         g_checks++; } while (0)

/* The pipe message cmdchannel would send, through decode as the pipe thread does. */
static void t_send_as(uint32_t magic, uint32_t seq, uint32_t flags, uint8_t cls) {
    recipe3_t m; memset(&m, 0, sizeof m);
    cmd_t c;
    m.magic = magic; m.seq = seq; m.size = sizeof(t_cmd); m.flags = flags;
    m.ctor_rva = (uint32_t)((uintptr_t)&t_factory - (uintptr_t)&__ImageBase);
    m.blob[0] = 0x28; m.blob[2] = 1; m.blob[4] = cls;            /* one byte at +0x28 */
    decode((const uint8_t *)&m, sizeof m, &c);
    post_command(&c);
}
static void t_send(uint32_t seq, uint32_t flags, uint8_t cls) {
    t_send_as((flags & V4_FLAGS) ? RECIPE4_MAGIC : RECIPE3_MAGIC, seq, flags, cls);
}
int main(int argc, char **argv) {
    if (argc < 2) return 2;
    g_log = fopen(argv[1], "w");
    if (!g_log) return 2;
    g_base = (HMODULE)&__ImageBase; g_text_lo = 0; g_text_hi = 0xffffffffu;
    t_idler_vtable[0x88 / 8] = (void *)t_get_sink;
    const uint32_t need = FLAG_FACTORY | FLAG_CLASS_TESTS;

    /* 1: on the main thread the flagged command is built and checked through the wrapper: a
     * handle of the wrong class is refused by the engine's check, not posted */
    t_send(1, need, 2);
    CHECK(g_made == 1 && g_dtors == 1 && g_posts == 0 && t_class_byte == 1);
    /* 2: the right class posts */
    t_send(2, need, 1);
    CHECK(g_made == 2 && g_dtors == 1 && g_posts == 1);
    /* 3: off the main thread the flagged command is not even built */
    t_main = 0;
    t_send(3, need, 2);
    CHECK(g_made == 2 && g_dtors == 1 && g_posts == 1);
    t_send(4, need, 1);                        /* the right class neither: the gate is the path */
    CHECK(g_made == 2 && g_posts == 1);
    /* 5: negative control - without the flag the same wrong-class command is built there and
     * goes through the raw check to the session: the flag is what stops it */
    t_send(5, FLAG_FACTORY, 2);
    CHECK(g_made == 3 && g_dtors == 1 && g_posts == 2);
    /* 6: the flag under v3's magic is malformed, on either thread: what a DLL that knows the
     * flag does with a sender that did not mark it, and nothing is built */
    t_main = 1;
    t_send_as(RECIPE3_MAGIC, 6, need, 1);
    CHECK(g_made == 3 && g_posts == 2);
    /* 7: a flag bit this build does not know is malformed too, under v4's magic: never ignored */
    t_send_as(RECIPE4_MAGIC, 7, FLAG_FACTORY | 0x20000, 1);   /* 0x10000 is FLAG_RESOLVE (#1447) */
    CHECK(g_made == 3 && g_posts == 2);
    fclose(g_log);
    printf("ok %d\n", g_checks);
    return 0;
}
