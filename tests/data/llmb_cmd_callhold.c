/* A host for the DLL's raid AI hold, without a game (#1120, tests/test_1120_raid_ai_hold.py).
 * It includes llmb_cmd.c whole, so decode, post_command, hold_call and call_held are the shipped
 * code, fed the pipe messages cmdchannel packed from the layout into the folder argv[1]. The
 * engine is a stand-in with the shapes read off hoi4.exe: a "minister" whose code calls the raid
 * AI with a 5-byte call whose operand is 4-byte aligned (as 0x11536ab), and a raid AI that keeps
 * its country's tag at +8 and counts its runs per country. The messages carry the real game's
 * RVAs and bytes; the host checks them and puts its own in their place. argv[2] is the log the
 * acks go to. Exit 0 and "ok <n>". */
#include "llmb_cmd.c"
#define g_ch g_calls[0]
#include <stdlib.h>

extern char __ImageBase;
#define T_RVA32(s) ((uint32_t)((uintptr_t)&(s) - (uintptr_t)&__ImageBase))
uint8_t t_class_byte = 1;
static int g_checks;

static uint8_t g_state[0x600];
void *t_game = g_state;
void *t_opnew(uint64_t size) { return malloc(size); }
uint8_t t_wrapper(void *cmd, uint64_t unused) { (void)cmd; (void)unused; return 1; }
static uint8_t g_main = 1;
uint8_t t_is_main(void) { return g_main; }
uint8_t t_post(void *sink, void *cmd, uint8_t forced) { (void)sink; (void)cmd; (void)forced; return 1; }
static int t_sink_object;
static void *t_get_sink(void *idler) { (void)idler; return &t_sink_object; }
void *t_idler_vtable[0x90 / 8];
void **t_idler_object = t_idler_vtable;
void *t_idler = &t_idler_object;

/* --- the stand-in raid AI and its caller ------------------------------------------------- */
static int g_runs[16];
__attribute__((noinline)) void t_raid_ai(void *self) {
    int32_t tag; memcpy(&tag, (char *)self + 8, 4);
    if (tag >= 0 && tag < 16) g_runs[tag]++;
}
/* the minister: `sub rsp, 40; nop x3; call t_raid_ai; add rsp, 40; ret`, aligned so that the
 * call's operand is too */
__asm__(".text\n.p2align 4\n.globl t_minister\nt_minister:\n\tsubq $40, %rsp\n\tnop\n\tnop\n\tnop\n"
        ".globl t_site\nt_site:\n\tcall t_raid_ai\n\taddq $40, %rsp\n\tret\n");
void t_minister(void *self);
extern uint8_t t_site[];

/* --- #1293: the two project calls: operands that are not aligned (as the game's), the tag in
 * the first field, a second argument and an answer ------------------------------------------ */
static int g_sci[16], g_started[16];
__attribute__((noinline)) void t_scientists(int32_t *self) { if (*self < 16) g_sci[*self]++; }
__attribute__((noinline)) uint8_t t_start(int32_t *self, void *program) {
    if (*self < 16) g_started[*self] += *(int *)program;
    return 1;
}
__asm__(".text\n.p2align 6\n.skip 5, 0x90\n.globl t_sci_pass\nt_sci_pass:\n\tsubq $40, %rsp\n\tnop\n\tnop\n\tnop\n\tnop\n"
        ".globl t_sci_site\nt_sci_site:\n\tcall t_scientists\n\taddq $40, %rsp\n\tret\n"
        ".p2align 6\n.skip 5, 0x90\n.globl t_start_pass\nt_start_pass:\n\tsubq $40, %rsp\n\tnop\n\tnop\n\tnop\n\tnop\n"
        ".globl t_start_site\nt_start_site:\n\tcall t_start\n\tmovzbl %al, %eax\n\taddq $40, %rsp\n\tret\n");
void t_sci_pass(int32_t *self);
int t_start_pass(int32_t *self, void *program);
extern uint8_t t_sci_site[], t_start_site[];
static int32_t g_p5[4] = {5}, g_p7[4] = {7};
static volatile LONG g_spin = 1, g_spun;
static DWORD WINAPI spin(LPVOID unused) {      /* a thread that runs the call while it is written */
    int one = 1; (void)unused;
    while (g_spin) { t_start_pass(g_p7, &one); InterlockedIncrement(&g_spun); }
    return 0;
}

typedef struct { void *vtable; int32_t tag; int32_t pad; } raid_ai_t;
static raid_ai_t g_ai5 = {0, 5, 0}, g_ai7 = {0, 7, 0};

#define CHECK(cond) do { if (!(cond)) { printf("FAILED line %d: %s\n", __LINE__, #cond); return 1; } \
                         g_checks++; } while (0)

static void load(const char *dir, const char *name, cmd_t *c) {
    char path[600]; uint8_t buf[300];
    snprintf(path, sizeof path, "%s/%s", dir, name);
    FILE *fh = fopen(path, "rb");
    if (!fh) { printf("missing %s\n", path); exit(2); }
    DWORD got = (DWORD)fread(buf, 1, sizeof buf, fh); fclose(fh);
    decode(buf, got, c);
}
/* A message with the host's call site, raid AI and bytes in place of the game's. */
static void hold(const char *dir, const char *name, uint32_t seq, cmd_t *c) {
    load(dir, name, c);
    c->r.seq = seq;
    c->r.arg[2] = T_RVA32(t_site) | (uint64_t)T_RVA32(t_raid_ai) << 32;
    memcpy(c->r.blob, (const void *)t_raid_ai, CALL_SIG);
}
static void project(const char *dir, const char *name, uint32_t seq, cmd_t *c, uint8_t *site, void *fn) {
    load(dir, name, c);
    c->r.seq = seq;
    c->r.arg[2] = T_RVA32(*site) | (uint64_t)T_RVA32(*(uint8_t *)fn) << 32;
    memcpy(c->r.blob, fn, CALL_SIG);
}
static int32_t operand(void) { int32_t rel; memcpy(&rel, t_site + 1, 4); return rel; }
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
    const int32_t orig = operand();

    /* 1: the message is what the layout says: v4, the game's call site and raid AI, the tag at
     * +8, the raid AI's first bytes */
    load(argv[1], "hold.bin", &c);
    static const uint8_t sig[8] = {0x4c, 0x8b, 0xdc, 0x57, 0x48, 0x83, 0xec, 0x50};
    CHECK(c.wire == 4 && c.r.flags == FLAG_CALL_HOLD && c.r.argc == 4 && c.r.arg[0] == 5
          && c.r.arg[1] == 900 && c.r.arg[2] == (0x11536abu | 0x1b0f360ull << 32)
          && c.r.arg[3] == 8 && memcmp(c.r.blob, sig, 8) == 0);

    /* 2: before any hold, every country's raid AI runs, and the call is the game's own */
    t_minister(&g_ai5); t_minister(&g_ai7);
    CHECK(g_runs[5] == 1 && g_runs[7] == 1 && operand() == orig);

    /* 3: a byte mismatch refuses and patches nothing: the function's bytes, then the call's
     * target, then a call site that is not a call */
    hold(argv[1], "hold.bin", 1, &c); c.r.blob[0] ^= 0xff;
    post_command(&c);
    hold(argv[1], "hold.bin", 2, &c); c.r.arg[2] = T_RVA32(t_site) | (uint64_t)T_RVA32(t_post) << 32;
    memcpy(c.r.blob, (const void *)t_post, CALL_SIG);
    post_command(&c);
    hold(argv[1], "hold.bin", 3, &c); c.r.arg[2] = T_RVA32(t_minister) | (uint64_t)T_RVA32(t_raid_ai) << 32;
    post_command(&c);
    CHECK(operand() == orig && !g_ch.patched && !g_ch.site);
    t_minister(&g_ai5);
    CHECK(g_runs[5] == 2);

    /* 4: held: country 5's raid AI is skipped and counted, country 7's runs as before */
    hold(argv[1], "hold.bin", 4, &c);
    post_command(&c);
    CHECK(g_ch.patched && operand() != orig);
    t_minister(&g_ai5); t_minister(&g_ai5); t_minister(&g_ai7);
    CHECK(g_runs[5] == 2 && g_runs[7] == 2 && g_ch.skipped[5] == 2 && g_ch.skipped[7] == 0);
    /* a renewal is the same call site: no second patch, still held */
    hold(argv[1], "hold.bin", 5, &c);
    post_command(&c);
    t_minister(&g_ai5);
    CHECK(g_runs[5] == 2 && g_ch.skipped[5] == 3);

    /* 5: released: the call is the game's own again, and country 5's raid AI runs */
    hold(argv[1], "release.bin", 6, &c);
    post_command(&c);
    CHECK(!g_ch.patched && operand() == orig);
    t_minister(&g_ai5);
    CHECK(g_runs[5] == 3);

    /* 6: a lease that lapses: held for a second, then the raid AI runs again and the call is
     * written back by the first call that finds no country held */
    hold(argv[1], "short.bin", 7, &c);
    post_command(&c);
    CHECK(g_ch.patched && operand() != orig);
    t_minister(&g_ai5);
    CHECK(g_runs[5] == 3);
    Sleep(1300);
    t_minister(&g_ai5);
    CHECK(g_runs[5] == 4 && !g_ch.patched && operand() == orig);

    /* 7: unloading writes the call back */
    hold(argv[1], "hold.bin", 8, &c);
    post_command(&c);
    CHECK(g_ch.patched && operand() != orig);
    DllMain(NULL, DLL_PROCESS_DETACH, NULL);
    CHECK(!g_ch.patched && operand() == orig);

    /* 8: the gates: not the main thread, no game, a bad recipe; nothing patched */
    g_main = 0;
    hold(argv[1], "hold.bin", 9, &c);
    post_command(&c);
    g_main = 1;
    void *saved = t_game; t_game = NULL;
    hold(argv[1], "hold.bin", 10, &c);
    post_command(&c);
    t_game = saved;
    hold(argv[1], "hold.bin", 11, &c); c.r.arg[0] = 0;
    post_command(&c);
    CHECK(!g_ch.patched && operand() == orig);

    /* 9 (#1293): the project calls beside the raid one: the layout's sites, not aligned; the
     * country held is skipped with the answer 0, another's runs with both arguments; the raid
     * call is left alone; a thread runs the call all the while */
    load(argv[1], "sci.bin", &c);
    CHECK(c.r.arg[2] == (0x1c3234du | 0x1c3cae0ull << 32) && c.r.arg[3] == 0);
    load(argv[1], "start.bin", &c);
    CHECK(c.r.arg[2] == (0x1f73accu | 0x1f73ca0ull << 32) && c.r.arg[3] == 0);
    CHECK(((uintptr_t)(t_sci_site + 1) & 3) && ((uintptr_t)(t_start_site + 1) & 3));
    int three = 3;
    const int32_t sci0 = *(int32_t *)(t_sci_site + 1), start0 = *(int32_t *)(t_start_site + 1);
    HANDLE spinner = CreateThread(NULL, 0, spin, NULL, 0, NULL);
    while (!g_spun) Sleep(1);
    project(argv[1], "sci.bin", 12, &c, t_sci_site, (void *)t_scientists);
    post_command(&c);
    project(argv[1], "start.bin", 13, &c, t_start_site, (void *)t_start);
    post_command(&c);
    CHECK(g_calls[1].patched && g_calls[2].patched && !g_ch.patched && operand() == orig);
    t_sci_pass(g_p5); t_sci_pass(g_p7);
    CHECK(g_sci[5] == 0 && g_sci[7] == 1);
    CHECK(t_start_pass(g_p5, &three) == 0 && g_started[5] == 0);
    for (int i = 0; i < 200; i++) {             /* written again and again under the running thread */
        project(argv[1], "start.bin", 100, &c, t_start_site, (void *)t_start);
        c.r.arg[1] = (i & 1) ? 900 : 0;
        post_command(&c);
    }
    CHECK(g_calls[2].patched);
    const LONG before = g_spun;
    while (g_spun < before + 1000) Sleep(1);
    InterlockedExchange(&g_spin, 0);
    WaitForSingleObject(spinner, INFINITE);
    CHECK(t_start_pass(g_p7, &three) == 1);
    /* one is let go, the other stays */
    project(argv[1], "start.bin", 14, &c, t_start_site, (void *)t_start); c.r.arg[1] = 0;
    post_command(&c);
    CHECK(!g_calls[2].patched && g_calls[1].patched && *(int32_t *)(t_start_site + 1) == start0);
    CHECK(t_start_pass(g_p5, &three) == 1 && g_started[5] == 3);
    /* a call beyond the slots is refused, and the unload gives the held one back */
    hold(argv[1], "hold.bin", 15, &c);
    c.r.arg[2] = T_RVA32(t_minister) | (uint64_t)T_RVA32(t_raid_ai) << 32;
    post_command(&c);
    DllMain(NULL, DLL_PROCESS_DETACH, NULL);
    CHECK(!g_calls[1].patched && *(int32_t *)(t_sci_site + 1) == sci0);
    t_sci_pass(g_p5);
    CHECK(g_sci[5] == 1);

    printf("ok %d\n", g_checks);
    return 0;
}
