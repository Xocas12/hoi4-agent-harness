/* A host for the hold on a person's requests, without a game (#1294, tests/test_1294_requests.py).
 * It includes llmb_cmd.c whole. The engine is a stand-in with the shapes read off hoi4.exe: the
 * AI's post (`call [rax+0x48]`), the acting command (recipient at +0x28, request handle at +0x2c,
 * answer at +0x34), a request that keeps its action at +0x18, and the finder of an object by its
 * handle. argv[1] is the folder of messages, argv[2] the log. Exit 0 and "ok <n>". */
#include "llmb_cmd.c"
#include <stdlib.h>

extern char __ImageBase;
#define T_RVA32(s) ((uint32_t)((uintptr_t)&(s) - (uintptr_t)&__ImageBase))
uint8_t t_class_byte = 1;
static int g_checks;
static uint8_t g_state[0x600];
void *t_game = g_state;
void *t_opnew(uint64_t size) { return malloc(size); }
uint8_t t_wrapper(void *cmd, uint64_t unused) { (void)cmd; (void)unused; return 1; }
uint8_t t_is_main(void) { return 1; }
uint8_t t_post(void *sink, void *cmd, uint8_t forced) { (void)sink; (void)cmd; (void)forced; return 1; }
static int t_sink_object;
static void *t_get_sink(void *idler) { (void)idler; return &t_sink_object; }
void *t_idler_vtable[0x90 / 8];
void **t_idler_object = t_idler_vtable;
void *t_idler = &t_idler_object;

__attribute__((noinline)) uint64_t t_check(void *cmd, uint64_t b, uint64_t c, uint64_t d) {
    (void)b; (void)c; (void)d; return *(int32_t *)((char *)cmd + 0x28) > 0;
}
static void *const t_vt[12] = {t_check, t_check, t_check, t_check, t_check, t_check, t_check, t_check,
                               t_check, (void *)t_check, t_check, t_check};
__asm__(".text\n.p2align 4\n.globl t_ai_post\nt_ai_post:\n\tpushq %rbx\n\tsubq $32, %rsp\n"
        "\tmovq %rcx, %rbx\n\tmovq (%rbx), %rax\n\txorl %edx, %edx\n\tmovq %rbx, %rcx\n"
        ".globl t_ai_site\nt_ai_site:\n\tcall *0x48(%rax)\n\ttestb %al, %al\n\taddq $32, %rsp\n"
        "\tpopq %rbx\n\tret\n");
uint64_t t_ai_post(void *cmd);
extern uint8_t t_ai_site[];

/* requests 1..3: from country 9 (the person) to 5, from 8 to 5, from 9 to 7 */
typedef struct { uint8_t at[0x70]; } action_t;
typedef struct { uint8_t pad[0x18]; action_t *action; } request_t;
static action_t g_action[4];
static request_t g_request[4];
static int g_gone[4];
__attribute__((noinline)) void *t_find(const uint64_t *h) {
    const uint32_t id = (uint32_t)(*h >> 32);
    return (uint32_t)*h == 77 && id && id < 4 && !g_gone[id] ? &g_request[id] : NULL;
}
static void request(int id, int32_t from, int32_t to, int32_t kind) {
    char *a = (char *)&g_action[id];
    memcpy(a + 0x8, &kind, 4); memcpy(a + 0x14, &from, 4); memcpy(a + 0x1c, &to, 4);
    g_request[id].action = &g_action[id];
}
static void answered(int id, int32_t how) { memcpy((char *)&g_action[id] + 0x68, &how, 4); }
typedef struct { const void *vt; uint8_t at[0x38]; } acting_t;
static uint64_t ai_answers(int id, int32_t to) {
    acting_t o; memset(&o, 0, sizeof o); o.vt = t_vt;
    const uint64_t h = 77ull | (uint64_t)id << 32;
    memcpy((char *)&o + 0x28, &to, 4); memcpy((char *)&o + 0x2c, &h, 8);
    return t_ai_post(&o) & 0xff;
}
#define CHECK(cond) do { if (!(cond)) { printf("FAILED line %d: %s\n", __LINE__, #cond); return 1; } \
                         g_checks++; } while (0)
static void load(const char *dir, const char *name, uint32_t seq, cmd_t *c) {
    char path[600]; uint8_t buf[300];
    snprintf(path, sizeof path, "%s/%s", dir, name);
    FILE *fh = fopen(path, "rb");
    if (!fh) { printf("missing %s\n", path); exit(2); }
    DWORD got = (DWORD)fread(buf, 1, sizeof buf, fh); fclose(fh);
    decode(buf, got, c);
    c->r.seq = seq;
}
static void deliver(const char *dir, const char *name, uint32_t seq) {
    cmd_t c; load(dir, name, seq, &c); post_command(&c);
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
static void install(const char *dir, uint32_t seq, cmd_t *c) {
    load(dir, "install.bin", seq, c);
    c->r.arg[1] = T_RVA32(t_ai_site);
    c->r.arg[2] = T_RVA32(t_vt) | (uint64_t)T_RVA32(t_check) << 32;
    c->r.arg[3] = 0x28 | (uint64_t)T_RVA32(t_find) << 32;
    memcpy(c->r.blob, t_ai_site, 5);
    memcpy(c->r.blob + 8, (void *)t_check, 8);
    memcpy(c->r.blob + 16, (void *)t_find, 8);
}

int main(int argc, char **argv) {
    if (argc < 3) return 2;
    g_log = fopen(argv[2], "w");
    if (!g_log) return 2;
    g_base = (HMODULE)&__ImageBase;
    image();
    t_idler_vtable[0x88 / 8] = (void *)t_get_sink;
    request(1, 9, 5, 0x3afa); request(2, 8, 5, 0x2934); request(3, 9, 7, 0x2934);
    cmd_t c;

    /* 1: the message is what the layout says */
    load(argv[1], "install.bin", 0, &c);
    CHECK(c.r.argc == 5 && c.r.arg[0] == AIF_REQUESTS && c.r.arg[1] == 0x2b6cd1
          && c.r.arg[2] == (0x2a20150u | 0x11f7910ull << 32) && c.r.arg[3] == (0x28u | 0x228e830ull << 32)
          && c.r.arg[4] == 0x68081c1418ull);

    /* 2: wrong bytes take nothing */
    install(argv[1], 1, &c); c.r.blob[16] ^= 1; post_command(&c);
    install(argv[1], 2, &c); c.r.blob[8] ^= 1; post_command(&c);
    CHECK(g_af.classes == 0 && !g_rq.find);
    install(argv[1], 3, &c); post_command(&c);
    CHECK(g_af.classes == 1 && !g_af.armed && ai_answers(1, 5) == 1);

    /* 3: country 5 holds the answers to 9: only that one is held, and it is reported once */
    deliver(argv[1], "hold.bin", 4);
    CHECK(g_af.armed && ai_answers(1, 5) == 0 && ai_answers(1, 5) == 0);
    CHECK(ai_answers(2, 5) == 1 && ai_answers(3, 7) == 1);          /* another sender, another country */
    acting_t popup; memset(&popup, 0, sizeof popup); popup.vt = t_vt;
    int32_t five = 5; const uint64_t h1 = 77ull | 1ull << 32;
    memcpy((char *)&popup + 0x28, &five, 4); memcpy((char *)&popup + 0x2c, &h1, 8);
    void *const volatile *slots = (void *const volatile *)t_vt;
    CHECK(((uint64_t (*)(void *, uint64_t, uint64_t, uint64_t))slots[9])(&popup, 0, 0, 0) == 1);  /* ours */
    request_watch(); request_watch();
    ai_answers(1, 5); request_watch();

    /* 4: a renewal says it again; the answer given ends it */
    deliver(argv[1], "hold.bin", 5);
    request_watch();
    answered(1, 2);
    CHECK(ai_answers(1, 5) == 1);                                   /* nothing to hold any more */
    request_watch(); request_watch();
    answered(1, 0);

    /* 5: let go: the AI answers that request */
    deliver(argv[1], "letgo.bin", 6);
    CHECK(ai_answers(1, 5) == 1);

    /* 6: a request that is gone, then a lease that ends */
    deliver(argv[1], "hold.bin", 7);
    CHECK(ai_answers(1, 5) == 0);
    request_watch();
    g_gone[1] = 1;
    request_watch();
    CHECK(ai_answers(1, 5) == 1);
    g_gone[1] = 0;
    deliver(argv[1], "short.bin", 8);
    CHECK(ai_answers(1, 5) == 0);
    Sleep(1200);
    CHECK(ai_answers(1, 5) == 1);

    /* 7: a kind is held whoever sends it, for country 5 alone (#1329); the sender's entry beside it
     * holds the same request once, and the request's own handle lets it through */
    if (argc > 3) {
        request(3, 9, 7, 0x3afa);
        deliver(argv[1], "kind.bin", 9);
        CHECK(ai_answers(1, 5) == 0 && ai_answers(3, 7) == 1);      /* 7 is not run by the harness */
        CHECK(ai_answers(2, 5) == 1);                               /* another kind: the AI's */
        request(2, 8, 5, 0x3afa);
        CHECK(ai_answers(2, 5) == 0);                               /* the same kind from another sender */
        request_watch();
        deliver(argv[1], "both.bin", 10);
        CHECK(ai_answers(1, 5) == 0 && ai_answers(2, 5) == 0);
        request_watch(); request_watch();
        deliver(argv[1], "kindgo.bin", 11);
        CHECK(ai_answers(1, 5) == 1 && ai_answers(2, 5) == 0);
    }
    printf("ok %d\n", g_checks);
    return 0;
}
