/* A host for the DLL's AI command log (#1625, tests/test_1625_ai_command_log.py), without a game.
 * It includes llmb_cmd.c whole, so af_valid, af_log and afl_drain are the shipped code, fed the
 * pipe messages cmdchannel packed into the folder argv[1]. The stand-in engine is the one of
 * tests/data/llmb_cmd_aifilter.c: an AI post whose check call is `call [rax+0x48]`, and three
 * classes (an array of handles at +0x28 that may be cut, one handle at +0x28, one at +0x40).
 * argv[2] is the log. Exit 0 and "ok <n>". */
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
    const uint64_t h585 = TF(585), h590 = TF(590), h600 = TF(600);

    /* 1: installed, class 0 splits (a plain list), a list holds TF 585 for country 5 */
    install(argv[1], 1, &c);
    c.r.arg[3] |= (uint64_t)AIF_SPLIT << 24;
    post_command(&c);
    deliver(argv[1], "list.bin", 2);
    CHECK(g_af.classes == 3 && g_af.armed && ours());

    /* 2: no log asked for: nothing is written to the ring or the log */
    array_cmd(&o, 1, &h590);
    CHECK(t_ai_post(&o) != 0 && g_afl.next == 0);

    /* 3: the log op for a class that is not installed is refused, and turns nothing on */
    load(argv[1], "log.bin", 3, &c);
    c.r.arg[2] = 0x1234560;
    c.r.argc = 3;
    post_command(&c);
    CHECK(!g_af.cls[0].log && !g_af.cls[1].log && g_afl.cap == 0);

    /* 4: on for classes 0 and 1 (the host's vtables in the recipe's places), 3 lines a minute */
    load(argv[1], "log.bin", 4, &c);
    CHECK(c.r.arg[0] == 6 && c.r.arg[1] == 3);
    c.r.arg[2] = T_RVA32(t_vt0); c.r.arg[3] = T_RVA32(t_vt1); c.r.argc = 4;
    post_command(&c);
    CHECK(g_af.cls[0].log && g_af.cls[1].log && !g_af.cls[2].log && g_afl.cap == 3);

    /* 5: a plain list with a held TF is cut: logged with the units as the AI gave them */
    { const uint64_t two[2] = {h590, h585}; array_cmd(&o, 2, two); }
    t_ai_post(&o);
    CHECK(g_afl.next == 1);
    /* a passed one, a dropped one-handle order, and class 2, which is not logged */
    array_cmd(&o, 1, &h600);
    t_ai_post(&o);
    one_cmd(&o, 1, h585, 0);
    CHECK(t_ai_post(&o) == 0);
    one_cmd(&o, 2, h590, h585);
    t_ai_post(&o);
    CHECK(g_afl.next == 3);
    /* the player's own screen (another caller): not the AI's, not logged */
    one_cmd(&o, 1, h585, 0);
    t_other(&o, 0, 0, 0);
    CHECK(g_afl.next == 3);
    afl_drain();
    /* 6: over the cap: two more in the same minute are counted, not written */
    array_cmd(&o, 1, &h600);
    t_ai_post(&o);
    t_ai_post(&o);
    afl_drain();
    CHECK(g_afl.lines == 3 && g_afl.skipped == 2);
    /* a minute later the count is said, and the cap is new */
    g_afl.minute -= 61000;
    afl_drain();
    CHECK(g_afl.skipped == 0 && g_afl.lines == 0);
    /* 7: a ring overrun is counted as lost, the newest kept */
    for (int i = 0; i < AFL_RING + 10; i++) t_ai_post(&o);
    afl_drain();
    CHECK(g_afl.lost == 10 && g_afl.lines == 3);
    /* 8: cap 0 turns it off */
    load(argv[1], "log0.bin", 5, &c);
    c.r.arg[2] = T_RVA32(t_vt0); c.r.argc = 3;
    post_command(&c);
    const LONG at = g_afl.next;
    t_ai_post(&o);
    CHECK(!g_af.cls[0].log && !g_af.cls[1].log && g_afl.next == at);
    printf("ok %d\n", g_checks);
    return 0;
}
