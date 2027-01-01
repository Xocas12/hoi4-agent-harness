/* A host for the AI filter's country kind (#1473, tests/test_1473_ai_deploy_hold.py), without a
 * game. It includes llmb_cmd.c whole, so decode, post_command, ai_filter and af_valid are the
 * shipped code, fed the pipe messages cmdchannel packed from the layout into the folder argv[1]:
 * install.bin (the install message that carries CDeployAirWingCommand), own5.bin (country 5's
 * list: af_own(5)), other.bin (country 5's list without it), short.bin (af_own(5) for a second).
 * The engine is a stand-in: an AI post whose check call is `call [rax+0x48]` (as 0x2b6cd1) and one
 * command class whose slot 9 is its own check, with the country's tag index at +0x28 as
 * CDeployAirWingCommand has it. argv[2] is the log the acks go to. Exit 0 and "ok <n>". */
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
uint8_t t_is_main(void) { return 1; }
uint8_t t_post(void *sink, void *cmd, uint8_t forced) { (void)sink; (void)cmd; (void)forced; return 1; }
static int t_sink_object;
static void *t_get_sink(void *idler) { (void)idler; return &t_sink_object; }
void *t_idler_vtable[0x90 / 8];
void **t_idler_object = t_idler_vtable;
void *t_idler = &t_idler_object;

static int t_calls;
__attribute__((noinline)) uint64_t t_check(void *cmd, uint64_t b, uint64_t c, uint64_t d) {
    (void)cmd; (void)b; (void)c; (void)d; t_calls++; return 0x51;
}
static void t_nop(void) {}
static void *const t_vt[12] = {t_nop, t_nop, t_nop, t_nop, t_nop, t_nop, t_nop, t_nop, t_nop,
                               (void *)t_check, t_nop, t_nop};

__asm__(".text\n.p2align 4\n.globl t_ai_post\nt_ai_post:\n\tpushq %rbx\n\tsubq $32, %rsp\n"
        "\tmovq %rcx, %rbx\n\tmovq (%rbx), %rax\n\txorl %edx, %edx\n\tmovq %rbx, %rcx\n"
        ".globl t_ai_site\nt_ai_site:\n\tcall *0x48(%rax)\n\ttestb %al, %al\n\taddq $32, %rsp\n"
        "\tpopq %rbx\n\tret\n");
uint64_t t_ai_post(void *cmd);
extern uint8_t t_ai_site[];
#define SLOT9(vt) (((void *const volatile *)(vt))[9])
typedef uint64_t (*slot9_t)(void *, uint64_t, uint64_t, uint64_t);
/* the air screen, our own post: the same slot from another place */
__attribute__((noinline)) static uint64_t t_other(void *cmd) {
    return ((slot9_t)SLOT9(*(void *const **)cmd))(cmd, 0, 0, 0);
}

typedef struct { const void *vt; uint8_t at[0xa0]; } deploy_t;
static void deploy(deploy_t *o, int32_t tag) {
    memset(o, 0, sizeof *o); o->vt = t_vt;
    memcpy((char *)o + 0x28, &tag, 4);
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

int main(int argc, char **argv) {
    if (argc < 3) return 2;
    g_log = fopen(argv[2], "w");
    if (!g_log) return 2;
    g_base = (HMODULE)&__ImageBase;
    image();
    t_idler_vtable[0x88 / 8] = (void *)t_get_sink;
    cmd_t c;
    deploy_t o;

    /* 1: the install message carries the deploy class as the layout says: the game's vtable and
     * check, its country at +0x28, kind 3; the host puts its own site and class in their place */
    load(argv[1], "install.bin", 1, &c);
    int at = -1;
    for (uint32_t i = 2; i + 1 < c.r.argc; i += 2)
        if (c.r.arg[i] == (0x2a1e1c0u | 0x11f5a90ull << 32)) at = (int)i;
    CHECK(at > 0 && c.r.arg[at + 1] == (0x28 | AIF_COUNTRY << 16));
    c.r.arg[1] = T_RVA32(t_ai_site);
    memcpy(c.r.blob, t_ai_site, 5);
    c.r.arg[2] = (uint32_t)((uintptr_t)t_vt - (uintptr_t)&__ImageBase)
               | (uint64_t)(uint32_t)((uintptr_t)t_check - (uintptr_t)&__ImageBase) << 32;
    c.r.arg[3] = 0x28 | AIF_COUNTRY << 16;
    memcpy(c.r.blob + 8, (void *)t_check, 8);
    c.r.argc = 4;
    post_command(&c);
    CHECK(g_af.classes == 1);
    /* a country kind at an offset the DLL does not take is refused, like any bad class */
    cmd_t bad = c; bad.r.seq = 2; bad.r.arg[3] = 0x20 | AIF_COUNTRY << 16; post_command(&bad);
    bad = c; bad.r.seq = 3; bad.r.arg[3] = 0x28 | 4u << 16; post_command(&bad);

    /* 2: before any list the AI deploys */
    deploy(&o, 5);
    CHECK(t_ai_post(&o) == 0x51 && t_calls == 1);

    /* 3: country 5 holds its own deploys: the AI's is dropped, another country's goes through,
     * and the screen's or ours for country 5 goes through */
    deliver(argv[1], "own5.bin", 4);
    CHECK(g_af.armed);
    CHECK(t_ai_post(&o) == 0 && t_calls == 1);
    deploy(&o, 6);
    CHECK(t_ai_post(&o) == 0x51 && t_calls == 2);
    deploy(&o, 5);
    CHECK(t_other(&o) == 0x51 && t_calls == 3);
    deploy(&o, 0);
    CHECK(t_ai_post(&o) == 0x51 && t_calls == 4);          /* no country: not held */
    deploy(&o, -3);
    CHECK(t_ai_post(&o) == 0x51 && t_calls == 5);
    CHECK(g_af.cls[0].blocked == 1);

    /* 4: a list without af_own(5) (only a wing): country 5's deploys go through again */
    deliver(argv[1], "other.bin", 5);
    deploy(&o, 5);
    CHECK(t_ai_post(&o) == 0x51 && t_calls == 6);

    /* 5: the lease lapses: held for a second, then the AI deploys again */
    deliver(argv[1], "short.bin", 6);
    CHECK(t_ai_post(&o) == 0 && t_calls == 6);
    Sleep(1300);
    CHECK(t_ai_post(&o) == 0x51 && t_calls == 7);

    printf("ok %d\n", g_checks);
    return 0;
}
