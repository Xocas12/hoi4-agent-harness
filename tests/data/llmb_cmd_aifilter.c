/* A host for the DLL's AI filter, without a game (#1275, tests/test_1275_ai_filter.py).
 * It includes llmb_cmd.c whole, so decode, post_command, ai_filter and af_valid are the shipped
 * code, fed the pipe messages cmdchannel packed from the layout into the folder argv[1]. The
 * engine is a stand-in with the shapes read off hoi4.exe: an AI post whose check call is
 * `call [rax+0x48]; test al, al` (as 0x2b6cd1) with edx = 0, and three command classes whose
 * slot 9 is their own check: one with an array of {type, id} handles at +0x28, one with one handle
 * at +0x28 and one with one handle at +0x40. The install messages carry the real game's RVAs and
 * bytes; the host checks them and puts its own in their place. argv[2] is the log the acks go to.
 * Exit 0 and "ok <n>". */
#include "llmb_cmd.c"
#include <stdlib.h>

extern char __ImageBase;
#define T_RVA32(s) ((uint32_t)((uintptr_t)&(s) - (uintptr_t)&__ImageBase))
uint8_t t_class_byte = 1;
static int g_checks;

static uint8_t g_state[0x600];
void *t_game = g_state;
void *t_opnew(uint64_t size) { return malloc(size); }
uint8_t t_wrapper(void *cmd, void *unused) { (void)cmd; (void)unused; return 1; }
static uint8_t g_main = 1;
uint8_t t_is_main(void) { return g_main; }
uint8_t t_post(void *sink, void *cmd, uint8_t forced) { (void)sink; (void)cmd; (void)forced; return 1; }
static int t_sink_object;
static void *t_get_sink(void *idler) { (void)idler; return &t_sink_object; }
void *t_idler_vtable[0x90 / 8];
void **t_idler_object = t_idler_vtable;
void *t_idler = &t_idler_object;

/* --- the stand-in command classes and the AI's post ------------------------------------- */
static int g_check_calls[3];
static uint64_t g_args[3];
#define CHECKFN(n, ret) __attribute__((noinline)) uint64_t t_check_##n(void *cmd, uint64_t b, \
    uint64_t c, uint64_t d) { (void)cmd; g_check_calls[n]++; g_args[0] = b; g_args[1] = c; g_args[2] = d; \
    return ret; }
CHECKFN(0, 0x1234567800000001ull)
CHECKFN(1, 0x00000000000000a1ull)
CHECKFN(2, 0xfedcba9800000000ull)
static void t_nop(void) {}
#define VT(n) static void *const t_vt##n[12] = {t_nop, t_nop, t_nop, t_nop, t_nop, t_nop, t_nop, \
    t_nop, t_nop, (void *)t_check_##n, t_nop, t_nop};
VT(0) VT(1) VT(2)

/* the AI post: `push rbx; sub rsp, 32; mov rbx, rcx; mov rax, [rbx]; xor edx, edx; mov rcx, rbx;
 * call [rax+0x48]; test al, al; ...; ret`, returning the check's rax */
__asm__(".text\n.p2align 4\n.globl t_ai_post\nt_ai_post:\n\tpushq %rbx\n\tsubq $32, %rsp\n"
        "\tmovq %rcx, %rbx\n\tmovq (%rbx), %rax\n\txorl %edx, %edx\n\tmovq %rbx, %rcx\n"
        ".globl t_ai_site\nt_ai_site:\n\tcall *0x48(%rax)\n\ttestb %al, %al\n\taddq $32, %rsp\n"
        "\tpopq %rbx\n\tret\n");
uint64_t t_ai_post(void *cmd);
extern uint8_t t_ai_site[];
/* the player's screen, our own post, anything else: the same slot from another place */
/* read through volatile: the vtables are const, and the DLL writes them */
#define SLOT9(vt) (((void *const volatile *)(vt))[9])
typedef uint64_t (*slot9_t)(void *, uint64_t, uint64_t, uint64_t);
__attribute__((noinline)) static uint64_t t_other(void *cmd, uint64_t b, uint64_t c, uint64_t d) {
    return ((slot9_t)SLOT9(*(void *const **)cmd))(cmd, b, c, d);
}

typedef struct { const void *vt; uint8_t at[0x78]; } cmd_obj_t;
static uint64_t g_units[8];
static void array_cmd(cmd_obj_t *o, int n, const uint64_t *h) {
    memset(o, 0, sizeof *o); o->vt = t_vt0;
    memcpy(g_units, h, 8 * (size_t)n);
    garray_t a = {n ? g_units : NULL, n, n, NULL};
    memcpy((char *)o + 0x28, &a, sizeof a);
}
static void one_cmd(cmd_obj_t *o, int cls, uint64_t at28, uint64_t at40) {
    memset(o, 0, sizeof *o); o->vt = cls == 1 ? t_vt1 : t_vt2;
    memcpy((char *)o + 0x28, &at28, 8); memcpy((char *)o + 0x40, &at40, 8);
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
/* install0.bin with the host's call site and three classes in place of the game's */
static void install(const char *dir, uint32_t seq, cmd_t *c) {
    load(dir, "install0.bin", seq, c);
    c->r.arg[1] = T_RVA32(t_ai_site);
    memcpy(c->r.blob, t_ai_site, 5);
    void *fns[3] = {(void *)t_check_0, (void *)t_check_1, (void *)t_check_2};
    const void *vts[3] = {t_vt0, t_vt1, t_vt2};
    const uint64_t how[3] = {0x28, 0x28 | 1u << 16, 0x40 | 1u << 16};
    for (int i = 0; i < 3; i++) {
        c->r.arg[2 + 2 * i] = (uint32_t)((uintptr_t)vts[i] - (uintptr_t)&__ImageBase)
                            | (uint64_t)(uint32_t)((uintptr_t)fns[i] - (uintptr_t)&__ImageBase) << 32;
        c->r.arg[3 + 2 * i] = how[i];
        memcpy(c->r.blob + 8 + 8 * i, fns[i], 8);
    }
    c->r.argc = 8;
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
static int ours(void) {
    return SLOT9(t_vt0) == (void *)af_valid && SLOT9(t_vt1) == (void *)af_valid
        && SLOT9(t_vt2) == (void *)af_valid;
}
static int theirs(void) {
    return SLOT9(t_vt0) == (void *)t_check_0 && SLOT9(t_vt1) == (void *)t_check_1
        && SLOT9(t_vt2) == (void *)t_check_2;
}

#define TF(id) (61ull | (uint64_t)(id) << 32)
#define WING(id) (69ull | (uint64_t)(id) << 32)

int main(int argc, char **argv) {
    if (argc < 3) return 2;
    g_log = fopen(argv[2], "w");
    if (!g_log) return 2;
    g_base = (HMODULE)&__ImageBase;
    image();
    t_idler_vtable[0x88 / 8] = (void *)t_get_sink;
    cmd_t c;
    cmd_obj_t o;
    const uint64_t h585 = TF(585), h590 = TF(590), w28 = WING(28);

    /* 1: the messages are what the layout says: v4, the game's post site and its bytes, the
     * first class SetType (array at +0x28); a list of TF 585 and wing 28 for country 5 */
    load(argv[1], "install0.bin", 0, &c);
    static const uint8_t site[5] = {0xff, 0x50, 0x48, 0x84, 0xc0};
    CHECK(c.wire == 4 && c.r.flags == FLAG_AI_FILTER && c.r.argc == 12 && c.r.arg[0] == AIF_INSTALL
          && c.r.arg[1] == 0x2b6cd1 && memcmp(c.r.blob, site, 5) == 0
          && c.r.arg[2] == (0x2a37630u | 0x13f7030ull << 32)
          && c.r.arg[3] == (0x28 | AIF_SPLIT << 24));       /* #1490: SetType is a plain list */
    load(argv[1], "list.bin", 0, &c);
    uint64_t h[2]; memcpy(h, c.r.blob, 16);
    CHECK(c.r.argc == 3 && c.r.arg[0] == (AIF_LIST | 5u << 16) && c.r.arg[1] == 900
          && c.r.arg[2] == (0 | 1u << 8 | 2u << 16 | 1ull << 32) && h[0] == h585 && h[1] == w28);

    /* 2: before anything, the AI's orders go through and the checks are the classes' own */
    array_cmd(&o, 1, &h585);
    CHECK(t_ai_post(&o) == 0x1234567800000001ull && g_check_calls[0] == 1 && theirs());

    /* 3: a list before any class is refused; byte mismatches refuse and take nothing */
    deliver(argv[1], "list.bin", 1);
    install(argv[1], 2, &c); c.r.blob[0] ^= 0xff; post_command(&c);
    install(argv[1], 3, &c); c.r.blob[8] ^= 0xff; post_command(&c);
    install(argv[1], 4, &c); c.r.arg[2] = (uint32_t)c.r.arg[2] | (uint64_t)T_RVA32(t_check_1) << 32;
    memcpy(c.r.blob + 8, (void *)t_check_1, 8); post_command(&c);
    CHECK(g_af.classes == 0 && !g_af.armed && theirs());

    /* 4: installed: the three classes known, nothing swapped until a list arrives */
    install(argv[1], 5, &c); post_command(&c);
    CHECK(g_af.classes == 3 && !g_af.armed && theirs());
    install(argv[1], 6, &c); post_command(&c);          /* again: no class twice */
    CHECK(g_af.classes == 3);

    /* 5: country 5 holds TF 585 and wing 28 */
    deliver(argv[1], "list.bin", 7);
    CHECK(g_af.armed && ours());
    int before = g_check_calls[0];
    array_cmd(&o, 1, &h585);
    CHECK(t_ai_post(&o) == 0 && g_check_calls[0] == before);                 /* held: dropped */
    array_cmd(&o, 1, &h590);
    CHECK(t_ai_post(&o) == 0x1234567800000001ull && g_check_calls[0] == before + 1);  /* not held */
    { const uint64_t two[2] = {h590, h585}; array_cmd(&o, 2, two); }
    CHECK(t_ai_post(&o) == 0 && g_check_calls[0] == before + 1);             /* one of several held */
    array_cmd(&o, 0, NULL);
    CHECK(t_ai_post(&o) == 0x1234567800000001ull && g_check_calls[0] == before + 2);  /* empty list */
    one_cmd(&o, 1, w28, 0);
    CHECK(t_ai_post(&o) == 0 && g_check_calls[1] == 0);                      /* one handle at +0x28 */
    one_cmd(&o, 1, WING(40), w28);
    CHECK(t_ai_post(&o) == 0xa1 && g_check_calls[1] == 1);                   /* +0x40 is not read there */
    one_cmd(&o, 2, w28, h590);
    CHECK(t_ai_post(&o) == 0xfedcba9800000000ull && g_check_calls[2] == 1);  /* class 2 reads +0x40 */
    one_cmd(&o, 2, h590, h585);
    CHECK(t_ai_post(&o) == 0 && g_check_calls[2] == 1);
    /* any other caller: the same arguments through, the same 64-bit return back, held or not */
    array_cmd(&o, 1, &h585);
    CHECK(t_other(&o, 7, 0x1111222233334444ull, 9) == 0x1234567800000001ull
          && g_args[0] == 7 && g_args[1] == 0x1111222233334444ull && g_args[2] == 9);
    one_cmd(&o, 2, 0, h585);
    CHECK(t_other(&o, 0, 0, 0) == 0xfedcba9800000000ull && g_check_calls[2] == 2);
    CHECK(g_af.cls[0].blocked == 2 && g_af.cls[1].blocked == 1 && g_af.cls[2].blocked == 1);

    /* 6: a list in two messages: the first alone changes nothing; with the second the new list
     * is in force all at once (TF 585 is not in it, TF 100..119 are) */
    const af_table_t *t0 = g_af.table;
    deliver(argv[1], "big0.bin", 8);
    array_cmd(&o, 1, &h585);
    CHECK(g_af.table == t0 && t_ai_post(&o) == 0);
    deliver(argv[1], "big1.bin", 9);
    CHECK(g_af.table != t0 && g_af.table->n == 20 && t_ai_post(&o) == 0x1234567800000001ull);
    { const uint64_t x = TF(119); array_cmd(&o, 1, &x); }
    CHECK(t_ai_post(&o) == 0);
    /* a second message of another generation first: the staged half is dropped */
    deliver(argv[1], "list.bin", 10);
    const af_table_t *t1 = g_af.table;
    deliver(argv[1], "big1.bin", 11);
    CHECK(g_af.table == t1);
    /* the same list again (a renewal): no new table */
    deliver(argv[1], "list.bin", 12);
    CHECK(g_af.table == t1);
    /* an empty list: nothing held for country 5, the checks stay ours, passing through */
    deliver(argv[1], "empty.bin", 13);
    array_cmd(&o, 1, &h585);
    CHECK(g_af.table->n == 0 && t_ai_post(&o) == 0x1234567800000001ull);

    /* 7: two countries; releasing one leaves the other held; releasing all gives the checks back */
    deliver(argv[1], "list.bin", 14);
    deliver(argv[1], "list7.bin", 15);
    CHECK(g_af.table->n == 3);
    deliver(argv[1], "release5.bin", 16);
    array_cmd(&o, 1, &h585);
    CHECK(ours() && t_ai_post(&o) == 0x1234567800000001ull);
    array_cmd(&o, 1, &h590);
    CHECK(t_ai_post(&o) == 0);                                          /* country 7's */
    deliver(argv[1], "releaseall.bin", 17);
    CHECK(!g_af.armed && theirs() && t_ai_post(&o) == 0x1234567800000001ull);
    /* releasing the last held country gives them back too */
    deliver(argv[1], "list.bin", 18);
    CHECK(ours());
    deliver(argv[1], "release5.bin", 19);
    CHECK(theirs());

    /* 8: a lease that lapses: held for a second, then the AI's orders go through again */
    deliver(argv[1], "short.bin", 20);
    array_cmd(&o, 1, &h585);
    CHECK(ours() && t_ai_post(&o) == 0);
    Sleep(1300);
    CHECK(t_ai_post(&o) == 0x1234567800000001ull);

    /* 9: unloading gives the checks back */
    deliver(argv[1], "list.bin", 21);
    CHECK(ours());
    DllMain(NULL, DLL_PROCESS_DETACH, NULL);
    CHECK(theirs() && !g_af.armed);

    /* 10: the gates: not the main thread, no game, a bad operation, a list for country 0 */
    g_main = 0;
    deliver(argv[1], "list.bin", 22);
    g_main = 1;
    void *saved = t_game; t_game = NULL;
    deliver(argv[1], "list.bin", 23);
    t_game = saved;
    load(argv[1], "list.bin", 24, &c); c.r.arg[0] = 9; post_command(&c);
    load(argv[1], "list.bin", 25, &c); c.r.arg[0] = AIF_LIST; post_command(&c);
    CHECK(theirs());

    printf("ok %d\n", g_checks);
    return 0;
}
