/* A host for the DLL's likely answer query, without a game (#1475, tests/test_1475_likely_answer.py).
 * It includes llmb_cmd.c whole, so decode, post_command, build_action and likely_answer are the
 * shipped code, fed the pipe message cmdchannel packed from the layout in the folder argv[1]. The
 * engine is a stand-in with the shapes read off hoi4.exe: an action with its target at +0x1c and the
 * "is the total enough" slot at +0x148, a command that owns it at +0x28, and a sum that fills a list
 * of 0x28-byte entries from the list's own allocator. argv[2] is the log the acks go to. */
#include "llmb_cmd.c"
#include <stdlib.h>

extern char __ImageBase;
#define T_RVA32(s) ((uint32_t)((uintptr_t)&(s) - (uintptr_t)&__ImageBase))
uint8_t t_class_byte = 1;
static int g_checks, g_posts, g_valid = 1, g_human, g_sums, g_cleared, g_freed, g_dtors, g_bad, g_many;
static uint8_t g_state[0x600];
void *t_game = g_state;
void *t_opnew(uint64_t size) { return malloc(size); }
static uint8_t g_main = 1;
uint8_t t_is_main(void) { return g_main; }
uint8_t t_wrapper(void *cmd, void *unused) { (void)cmd; (void)unused; return (uint8_t)g_valid; }
uint8_t t_post(void *sink, void *cmd, uint8_t forced) { (void)sink; (void)cmd; (void)forced; g_posts++; return 1; }
static int t_sink_object;
static void *t_get_sink(void *idler) { (void)idler; return &t_sink_object; }
void *t_idler_vtable[0x90 / 8];
void **t_idler_object = t_idler_vtable;
void *t_idler = &t_idler_object;
static int t_when_a, t_when_b;
static int32_t g_need = 1;

static uint8_t t_enough(void *action, int32_t total) { (void)action; return total >= g_need; }
static void *t_action_vtable[0x148 / 8 + 1];
static void *g_action;
__attribute__((noinline)) void *t_action_ctor(void *a, int32_t *actor, int32_t *target, void *when) {
    (void)when;
    *(void ***)a = t_action_vtable;
    memcpy((char *)a + 0x14, actor, 4); memcpy((char *)a + 0x1c, target, 4);
    return g_action = a;
}
static void t_dtor(void *cmd, uint32_t free_it) { if (free_it != 1) g_bad++; g_dtors++; free(cmd); }
static void *t_vtable[10] = {(void *)t_dtor};
__attribute__((noinline)) void *t_outer_ctor(void *obj, void *action) {
    *(void ***)obj = t_vtable; *(void **)((char *)obj + 0x28) = action; return obj;
}
static void *a_alloc(void *me, uint64_t n) { (void)me; return malloc(n); }
static void a_free(void *me, void *block) { (void)me; g_freed++; free(block); }
static void *t_alloc_vtable[3] = {NULL, (void *)a_alloc, (void *)a_free};
static void **t_alloc = t_alloc_vtable;

static void put(answer_list_t *l, const char *text, int32_t value, uint8_t factor) {
    if (!l->data) { l->data = (*(void *(***)(void *, uint64_t))l->alloc)[1](l->alloc, 64 * 0x28); l->cap = 64; }
    answer_entry_t *e = &l->data[l->count++];
    size_t n = strlen(text);
    memset(e, 0, sizeof *e);
    e->text.size = n; e->text.cap = 15;
    if (n > 15) { e->text.u.ptr = strdup(text); e->text.cap = n; } else memcpy(e->text.u.buf, text, n + 1);
    e->value = value; e->plus = value > -1; e->factor = factor;
}
__attribute__((noinline)) int32_t t_sum(void *action, answer_list_t *l, uint8_t texts, uint8_t strategy) {
    g_sums++;
    if (action != g_action || !texts || !strategy || l->data || l->count || l->alloc != (void *)&t_alloc) g_bad++;
    if (g_many) { for (int i = 0; i < 40; i++) put(l, "x", 1, 0); return 40; }
    put(l, "Opinion", 18, 0);
    put(l, "\xc2\xa7RReluctance\xc2\xa7! | of\nSWE|posted=1", -50, 0);      /* colours, a bar, a new line */
    put(l, "Factor", 150, 1);
    return -32;
}
__attribute__((noinline)) void t_clear(answer_list_t *l) {
    for (int i = 0; i < l->count; i++) if (l->data[i].text.cap > 15) free(l->data[i].text.u.ptr);
    l->count = 0; g_cleared++;
}
__attribute__((noinline)) uint8_t t_is_ai(void *game, int32_t *tag) {
    if (game != (void *)g_state || *tag != 7) g_bad++;
    return !g_human;
}

#define CHECK(cond) do { if (!(cond)) { printf("FAILED line %d: %s\n", __LINE__, #cond); return 1; } \
                         g_checks++; } while (0)

static void load(const char *dir, cmd_t *c) {
    char path[600]; uint8_t buf[300];
    snprintf(path, sizeof path, "%s/answer.bin", dir);
    FILE *fh = fopen(path, "rb");
    if (!fh) { printf("missing %s\n", path); exit(2); }
    DWORD got = (DWORD)fread(buf, 1, sizeof buf, fh); fclose(fh);
    decode(buf, got, c);
}
/* The message with the host's functions and their bytes in place of the game's. */
static void ask(const char *dir, uint32_t seq, cmd_t *c) {
    load(dir, c);
    c->r.seq = seq; c->r.ctor_rva = T_RVA32(t_outer_ctor); c->r.arg[0] = T_RVA32(t_action_ctor);
    c->r.arg[1] = 0x200;
    c->r.arg[4] = T_RVA32(t_when_a); c->r.arg[5] = T_RVA32(t_when_b);
    answer_msg_t m; memcpy(&m, c->r.blob, sizeof m);
    m.sum = T_RVA32(t_sum); m.clear = T_RVA32(t_clear); m.is_ai = T_RVA32(t_is_ai);
    m.list_alloc = T_RVA32(t_alloc); m.need = T_RVA32(g_need);
    memcpy(m.sig[0], (void *)t_sum, 8); memcpy(m.sig[1], (void *)t_clear, 8); memcpy(m.sig[2], (void *)t_is_ai, 8);
    memcpy(c->r.blob, &m, sizeof m);
}
static void image(void) {
    const IMAGE_DOS_HEADER *dos = (const IMAGE_DOS_HEADER *)&__ImageBase;
    const IMAGE_NT_HEADERS *nt = (const IMAGE_NT_HEADERS *)((const char *)dos + dos->e_lfanew);
    g_image_size = nt->OptionalHeader.SizeOfImage;
    const IMAGE_SECTION_HEADER *s = IMAGE_FIRST_SECTION(nt);
    for (unsigned i = 0; i < nt->FileHeader.NumberOfSections; i++, s++)
        if (memcmp(s->Name, ".text", 6) == 0) {
            g_text_lo = s->VirtualAddress; g_text_hi = s->VirtualAddress + s->Misc.VirtualSize;
        }
}

int main(int argc, char **argv) {
    if (argc < 3) return 2;
    g_log = fopen(argv[2], "w");
    if (!g_log) return 2;
    g_base = (HMODULE)&__ImageBase;
    image();
    t_idler_vtable[0x88 / 8] = (void *)t_get_sink;
    t_action_vtable[0x148 / 8] = (void *)t_enough;
    cmd_t c; answer_msg_t m;

    /* the message is what the layout says */
    load(argv[1], &c); memcpy(&m, c.r.blob, sizeof m);
    CHECK(c.wire == 4 && c.r.flags == (FLAG_ANSWER | FLAG_ACTION) && c.r.argc == 7 && c.r.arg[2] == 5
          && c.r.arg[3] == 7 && m.sum == 0x1197d50 && m.clear == 0xb6e140 && m.is_ai == 0x1f8860
          && m.list_alloc == 0x310d000 && m.need == 0x33f2160 && m.enough_slot == 0x148
          && m.action_off == 0x28 && m.target_off == 0x1c);

    /* 1: the reasons; the list and the request are given back, nothing is posted */
    ask(argv[1], 1, &c); post_command(&c);
    CHECK(g_sums == 1 && g_cleared == 1 && g_freed == 1 && g_dtors == 1 && g_bad == 0);
    /* 2: more entries than the line holds */
    g_many = 1; ask(argv[1], 2, &c); post_command(&c); g_many = 0;
    CHECK(g_sums == 2 && g_freed == 2 && g_dtors == 2);
    /* 3: a person's country, 4: a request the game would not let go: no sum */
    g_human = 1; ask(argv[1], 3, &c); post_command(&c); g_human = 0;
    g_valid = 0; ask(argv[1], 4, &c); post_command(&c); g_valid = 1;
    CHECK(g_sums == 2 && g_dtors == 4);
    /* 5 to 9: refused before anything is built */
    ask(argv[1], 5, &c); c.r.blob[32] ^= 0xff; post_command(&c);
    g_main = 0; ask(argv[1], 6, &c); post_command(&c); g_main = 1;
    void *saved = t_game; t_game = NULL; ask(argv[1], 7, &c); post_command(&c); t_game = saved;
    ask(argv[1], 8, &c); c.r.flags = FLAG_ANSWER; post_command(&c);
    ask(argv[1], 9, &c); uint32_t far_off = 0x10; memcpy(c.r.blob, &far_off, 4); post_command(&c);
    CHECK(g_sums == 2 && g_dtors == 4 && g_posts == 0 && g_bad == 0);

    printf("ok %d\n", g_checks);
    return 0;
}
