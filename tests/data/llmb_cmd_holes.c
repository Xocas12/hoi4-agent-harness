/* A host for what #1490 adds to the DLL's AI filter, without a game
 * (tests/test_1490_filter_holes.py). It includes llmb_cmd.c whole, so decode, post_command,
 * ai_filter, af_valid and the direct checks are the shipped code, fed the pipe messages
 * cmdchannel packed from the layout into the folder argv[1].
 *
 * The engine is a stand-in with the shapes read off hoi4.exe:
 *   - an AI post whose check call is `call [rax+0x48]; test al, al` (as 0x2b6cd1);
 *   - class 0, a list of handles at +0x28 and a setting, split (as CStratAirSetMissionCommand);
 *   - class 1, a list at +0x38 that is not split (as CCreateFleetCommand);
 *   - class 2, one handle at +0x28 (as CStratAirTransferCommand);
 *   - class 3, a list at +0x28, split (as CStratAirEnableMissionCommand);
 *   - a theatre update that builds a class 3 or a class 2 command, calls its check by address
 *     (`call rel32; test al, al; je`) and carries it out when the check says yes (as 0xc4c5e1
 *     and 0xc4c68e). One call's operand is 4-byte aligned, the other's is not.
 * The messages carry the real game's RVAs and bytes; the host checks them and puts its own in
 * their place. argv[2] is the log the acks go to. Exit 0 and "ok <n>". */
#include "llmb_cmd.c"
#include <stdlib.h>

extern char __ImageBase;
#define T_RVA32(s) ((uint32_t)((uintptr_t)&(s) - (uintptr_t)&__ImageBase))
#define T_FN32(f) ((uint32_t)((uintptr_t)(void *)(f) - (uintptr_t)&__ImageBase))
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

/* --- the stand-in command classes, the AI's post and the theatre update ------------------ */
static int g_asked[4];
#define CHECKFN(n) __attribute__((noinline)) uint64_t t_check_##n(void *cmd, uint64_t b, uint64_t c, \
    uint64_t d) { (void)cmd; (void)b; (void)c; (void)d; g_asked[n]++; return 0x100 + n + 1; }
CHECKFN(0) CHECKFN(1) CHECKFN(2) CHECKFN(3)
static void t_nop(void) {}
#define VT(n) static void *const t_vt##n[12] = {t_nop, t_nop, t_nop, t_nop, t_nop, t_nop, t_nop, \
    t_nop, t_nop, (void *)t_check_##n, t_nop, t_nop};
VT(0) VT(1) VT(2) VT(3)

__asm__(".text\n.p2align 4\n.globl t_ai_post\nt_ai_post:\n\tpushq %rbx\n\tsubq $32, %rsp\n"
        "\tmovq %rcx, %rbx\n\tmovq (%rbx), %rax\n\txorl %edx, %edx\n\tmovq %rbx, %rcx\n"
        ".globl t_ai_site\nt_ai_site:\n\tcall *0x48(%rax)\n\ttestb %al, %al\n\taddq $32, %rsp\n"
        "\tpopq %rbx\n\tret\n");
uint64_t t_ai_post(void *cmd);
extern uint8_t t_ai_site[];
/* the theatre update: rcx the command on its caller's stack; 1 when it was carried out. The
 * enable call stands at +6 (operand at +7, not aligned), the transfer call at +7 (operand at
 * +8, aligned). */
__asm__(".text\n.p2align 4\n.globl t_update_enable\nt_update_enable:\n\tsubq $40, %rsp\n"
        "\txorl %edx, %edx\n.globl t_site_enable\nt_site_enable:\n\tcall t_check_3\n"
        "\ttestb %al, %al\n\tje 1f\n\tmovl $1, %eax\n\taddq $40, %rsp\n\tret\n"
        "1:\n\txorl %eax, %eax\n\taddq $40, %rsp\n\tret\n"
        ".p2align 4\n.globl t_update_transfer\nt_update_transfer:\n\tsubq $40, %rsp\n"
        "\txorl %edx, %edx\n\tnop\n.globl t_site_transfer\nt_site_transfer:\n\tcall t_check_2\n"
        "\ttestb %al, %al\n\tje 2f\n\tmovl $1, %eax\n\taddq $40, %rsp\n\tret\n"
        "2:\n\txorl %eax, %eax\n\taddq $40, %rsp\n\tret\n");
uint64_t t_update_enable(void *cmd);
uint64_t t_update_transfer(void *cmd);
extern uint8_t t_site_enable[], t_site_transfer[];
#define SLOT9(vt) (((void *const volatile *)(vt))[9])
typedef uint64_t (*slot9_t)(void *, uint64_t, uint64_t, uint64_t);
/* the player's screen and our own post: the same slot from another place */
__attribute__((noinline)) static uint64_t t_other(void *cmd) {
    return ((slot9_t)SLOT9(*(void *const **)cmd))(cmd, 0, 0, 0);
}

typedef struct { const void *vt; uint8_t at[0x98]; } cmd_obj_t;
static uint64_t g_units[8];
static void list_cmd(cmd_obj_t *o, const void *vt, int off, int n, const uint64_t *h) {
    memset(o, 0, sizeof *o); o->vt = vt;
    memset(g_units, 0, sizeof g_units);
    memcpy(g_units, h, 8 * (size_t)n);
    garray_t a = {n ? g_units : NULL, 8, n, NULL};
    memcpy((char *)o + off, &a, sizeof a);
}
static void one_cmd(cmd_obj_t *o, uint64_t h) {
    memset(o, 0, sizeof *o); o->vt = t_vt2;
    memcpy((char *)o + 0x28, &h, 8);
}
static int32_t count_at(const cmd_obj_t *o, int off) {
    garray_t a; memcpy(&a, (const char *)o + off, sizeof a); return a.count;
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
/* how many of the install messages carry this class with this second argument */
static int carried(const char *dir, uint64_t cls, uint64_t units) {
    int n = 0;
    for (int m = 0; m < 6; m++) {
        char name[32]; cmd_t c;
        snprintf(name, sizeof name, "install%d.bin", m);
        load(dir, name, 0, &c);
        for (uint32_t i = 2; i + 1 < c.r.argc; i += 2) n += c.r.arg[i] == cls && c.r.arg[i + 1] == units;
    }
    return n;
}
/* install0.bin with the host's call site and four classes in place of the game's */
static void install(const char *dir, uint32_t seq, cmd_t *c) {
    load(dir, "install0.bin", seq, c);
    c->r.arg[1] = T_RVA32(t_ai_site);
    memcpy(c->r.blob, t_ai_site, 5);
    void *fns[4] = {(void *)t_check_0, (void *)t_check_1, (void *)t_check_2, (void *)t_check_3};
    const void *vts[4] = {t_vt0, t_vt1, t_vt2, t_vt3};
    const uint64_t how[4] = {0x28 | AIF_SPLIT << 24, 0x38, 0x28 | AIF_ONE << 16, 0x28 | AIF_SPLIT << 24};
    for (int i = 0; i < 4; i++) {
        c->r.arg[2 + 2 * i] = (uint32_t)((uintptr_t)vts[i] - (uintptr_t)&__ImageBase)
                            | (uint64_t)T_FN32(fns[i]) << 32;
        c->r.arg[3 + 2 * i] = how[i];
        memcpy(c->r.blob + 8 + 8 * i, fns[i], 8);
    }
    c->r.argc = 10;
}
/* direct.bin with the host's two sites in place of the game's four */
static void direct(const char *dir, uint32_t seq, cmd_t *c) {
    load(dir, "direct.bin", seq, c);
    c->r.arg[1] = T_RVA32(t_site_enable) | (uint64_t)T_FN32(t_check_3) << 32;
    c->r.arg[2] = 0x28 | AIF_SPLIT << 24;
    memcpy(c->r.blob, t_site_enable, 8); memcpy(c->r.blob + 8, (void *)t_check_3, 8);
    c->r.arg[3] = T_RVA32(t_site_transfer) | (uint64_t)T_FN32(t_check_2) << 32;
    c->r.arg[4] = 0x28 | AIF_ONE << 16;
    memcpy(c->r.blob + 16, t_site_transfer, 8); memcpy(c->r.blob + 24, (void *)t_check_2, 8);
    c->r.argc = 5;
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

#define TF(id) (61ull | (uint64_t)(id) << 32)
#define WING(id) (69ull | (uint64_t)(id) << 32)
static uint8_t g_was_enable[8], g_was_transfer[8];
static int sites_theirs(void) {
    return memcmp(t_site_enable, g_was_enable, 8) == 0 && memcmp(t_site_transfer, g_was_transfer, 8) == 0;
}
static int sites_ours(void) {
    return t_site_enable[0] == 0xe8 && t_site_transfer[0] == 0xe8
        && memcmp(t_site_enable + 1, g_was_enable + 1, 4) != 0
        && memcmp(t_site_transfer + 1, g_was_transfer + 1, 4) != 0
        && memcmp(t_site_enable + 5, g_was_enable + 5, 3) == 0
        && memcmp(t_site_transfer + 5, g_was_transfer + 5, 3) == 0;
}

int main(int argc, char **argv) {
    if (argc < 3) return 2;
    g_log = fopen(argv[2], "w");
    if (!g_log) return 2;
    g_base = (HMODULE)&__ImageBase;
    image();
    t_idler_vtable[0x88 / 8] = (void *)t_get_sink;
    cmd_t c;
    cmd_obj_t o;
    const uint64_t a = WING(28), b = WING(40), d = WING(41), t = TF(585), u = TF(590);
    memcpy(g_was_enable, t_site_enable, 8); memcpy(g_was_transfer, t_site_transfer, 8);
    CHECK(((uintptr_t)(t_site_enable + 1) & 3) != 0 && ((uintptr_t)(t_site_transfer + 1) & 3) == 0);

    /* 1: the messages are what the layout says. The seven naval classes of #1490 with their
     * units, the six split classes with the flag, and the theatre update's four direct checks,
     * each read as its class is */
    CHECK(carried(argv[1], 0x2a37d38u | 0x13f6370ull << 32, 0x38) == 1);                  /* CreateFleet */
    CHECK(carried(argv[1], 0x2a37ec8u | 0x13f7e90ull << 32, 0x30) == 1);                  /* SetFleet */
    CHECK(carried(argv[1], 0x2a38378u | 0x13f7c10ull << 32, 0x30) == 1);                  /* SetAsReserve */
    CHECK(carried(argv[1], 0x2a37a18u | 0x13f6740ull << 32, 0x28) == 1);                  /* MassMove */
    CHECK(carried(argv[1], 0x2a38ff8u | 0x13f6f30ull << 32, 0x28) == 1);                  /* SetTarget */
    CHECK(carried(argv[1], 0x2a38f30u | 0x13f6210ull << 32, 0x28 | AIF_ONE << 16) == 1);  /* AutomateHomebase */
    CHECK(carried(argv[1], 0x2a370b8u | 0x13f7510ull << 32, 0x28 | AIF_ONE << 16) == 1);  /* RepairNow */
    CHECK(carried(argv[1], 0x2aa4010u | 0x19dcd40ull << 32, 0x28 | AIF_SPLIT << 24) == 1); /* SetMission */
    CHECK(carried(argv[1], 0x2aa3f48u | 0x19dc950ull << 32, 0x28 | AIF_SPLIT << 24) == 1); /* EnableMission */
    CHECK(carried(argv[1], 0x2a3acc0u | 0x1408800ull << 32, 0x28) == 1);                  /* MergeNavies: whole */
    load(argv[1], "direct.bin", 0, &c);
    static const uint8_t test_al[2] = {0x84, 0xc0};
    CHECK(c.wire == 4 && c.r.flags == FLAG_AI_FILTER && c.r.argc == 9 && c.r.arg[0] == AIF_DIRECT
          && c.r.arg[1] == (0xc4c5e1u | 0x19dc950ull << 32) && c.r.arg[2] == (0x28 | AIF_SPLIT << 24)
          && c.r.arg[3] == (0xc4c68eu | 0x19dced0ull << 32) && c.r.arg[4] == (0x28 | AIF_ONE << 16)
          && c.r.arg[5] == (0xc49e97u | 0x19dc950ull << 32) && c.r.arg[7] == (0xc4a8f8u | 0x19dc950ull << 32)
          && c.r.blob[0] == 0xe8 && memcmp(c.r.blob + 5, test_al, 2) == 0
          && c.r.blob[16] == 0xe8 && memcmp(c.r.blob + 21, test_al, 2) == 0);

    /* 2: before anything the theatre update orders every wing */
    list_cmd(&o, t_vt3, 0x28, 1, &a);
    CHECK(t_update_enable(&o) == 1 && g_asked[3] == 1);
    one_cmd(&o, a);
    CHECK(t_update_transfer(&o) == 1 && g_asked[2] == 1);

    /* 3: a direct check is refused when the site's bytes, the function it calls, the check's
     * bytes or the way its units are read are not the recipe's; nothing is taken or written */
    direct(argv[1], 1, &c); c.r.blob[6] ^= 0xff; post_command(&c);
    direct(argv[1], 2, &c); c.r.arg[1] = T_RVA32(t_site_enable) | (uint64_t)T_FN32(t_check_2) << 32;
    memcpy(c.r.blob + 8, (void *)t_check_2, 8); post_command(&c);
    direct(argv[1], 3, &c); c.r.blob[24] ^= 0xff; post_command(&c);
    direct(argv[1], 4, &c); c.r.arg[4] = 0x28 | AIF_COUNTRY << 16; post_command(&c);
    direct(argv[1], 5, &c); c.r.arg[4] = 0x28 | AIF_ONE << 16 | AIF_SPLIT << 24; post_command(&c);
    CHECK(g_af.sites == 0 && sites_theirs());
    /* and a class that is one handle cannot be split */
    install(argv[1], 6, &c); c.r.arg[7] = 0x28 | AIF_ONE << 16 | AIF_SPLIT << 24; post_command(&c);
    CHECK(g_af.classes == 0);

    /* 4: installed: four classes and two direct checks known, nothing written until a list */
    install(argv[1], 7, &c); post_command(&c);
    direct(argv[1], 8, &c); post_command(&c);
    CHECK(g_af.classes == 4 && g_af.sites == 2 && !g_af.armed && sites_theirs());
    direct(argv[1], 9, &c); post_command(&c);          /* again: no site twice */
    CHECK(g_af.sites == 2);
    list_cmd(&o, t_vt3, 0x28, 1, &a);
    CHECK(t_update_enable(&o) == 1 && g_asked[3] == 2);

    /* 5: country 5 holds wing 28 and task force 585. The theatre update's order for the held
     * wing is not carried out and its check is not asked; the wing beside it, in the same
     * update, gets its order */
    deliver(argv[1], "list5.bin", 10);
    CHECK(g_af.armed && sites_ours());
    list_cmd(&o, t_vt3, 0x28, 1, &a);
    CHECK(t_update_enable(&o) == 0 && g_asked[3] == 2);
    list_cmd(&o, t_vt3, 0x28, 1, &b);
    CHECK(t_update_enable(&o) == 1 && g_asked[3] == 3);
    one_cmd(&o, a);
    CHECK(t_update_transfer(&o) == 0 && g_asked[2] == 1);
    one_cmd(&o, b);
    CHECK(t_update_transfer(&o) == 1 && g_asked[2] == 2);
    CHECK(g_af.dir[0].blocked == 1 && g_af.dir[1].blocked == 1 && !g_af.dir[0].mixed);

    /* 6: the AI's posted order for a list of wings, one of them held, in a split class: the held
     * one is taken out and the others get the order, in their order */
    { const uint64_t three[3] = {b, a, d}; list_cmd(&o, t_vt0, 0x28, 3, three); }
    CHECK(t_ai_post(&o) == 0x101 && g_asked[0] == 1 && count_at(&o, 0x28) == 2
          && g_units[0] == b && g_units[1] == d);
    { const uint64_t three[3] = {a, b, d}; list_cmd(&o, t_vt0, 0x28, 3, three); }
    CHECK(t_ai_post(&o) == 0x101 && g_asked[0] == 2 && count_at(&o, 0x28) == 2
          && g_units[0] == b && g_units[1] == d);
    CHECK(g_af.cls[0].split == 2 && !g_af.cls[0].blocked && !g_af.cls[0].mixed);
    /* only held ones: dropped, the list as it was; none held: untouched and passed */
    list_cmd(&o, t_vt0, 0x28, 1, &a);
    CHECK(t_ai_post(&o) == 0 && g_asked[0] == 2 && count_at(&o, 0x28) == 1 && g_units[0] == a);
    { const uint64_t two[2] = {b, d}; list_cmd(&o, t_vt0, 0x28, 2, two); }
    CHECK(t_ai_post(&o) == 0x101 && g_asked[0] == 3 && count_at(&o, 0x28) == 2 && g_units[1] == d);
    CHECK(g_af.cls[0].split == 2 && g_af.cls[0].blocked == 1 && !g_af.cls[0].mixed);
    /* the screen's order and ours for the same list are not cut and not dropped */
    { const uint64_t two[2] = {a, b}; list_cmd(&o, t_vt0, 0x28, 2, two); }
    CHECK(t_other(&o) == 0x101 && count_at(&o, 0x28) == 2 && g_units[0] == a && g_af.cls[0].split == 2);

    /* 7: a class that is not split is dropped whole when it names a held unit, its list
     * untouched, and counted as mixed when it names another unit too */
    { const uint64_t two[2] = {u, t}; list_cmd(&o, t_vt1, 0x38, 2, two); }
    CHECK(t_ai_post(&o) == 0 && g_asked[1] == 0 && count_at(&o, 0x38) == 2
          && g_units[0] == u && g_units[1] == t);
    CHECK(g_af.cls[1].blocked == 1 && g_af.cls[1].mixed == 1 && !g_af.cls[1].split);
    list_cmd(&o, t_vt1, 0x38, 1, &t);
    CHECK(t_ai_post(&o) == 0 && g_af.cls[1].blocked == 2 && g_af.cls[1].mixed == 1);
    list_cmd(&o, t_vt1, 0x38, 1, &u);
    CHECK(t_ai_post(&o) == 0x102 && g_asked[1] == 1);
    /* what is at +0x28 of that class is not read */
    list_cmd(&o, t_vt1, 0x38, 1, &u); memcpy((char *)&o + 0x28, &t, 8);
    CHECK(t_ai_post(&o) == 0x102 && g_asked[1] == 2);

    /* 8: a direct check of a split class cuts as the slot does (the game's theatre update names
     * one wing a command, so there it is all or nothing) */
    { const uint64_t two[2] = {a, b}; list_cmd(&o, t_vt3, 0x28, 2, two); }
    CHECK(t_update_enable(&o) == 1 && g_asked[3] == 4 && count_at(&o, 0x28) == 1 && g_units[0] == b);
    CHECK(g_af.dir[0].split == 1 && g_af.dir[0].blocked == 1);

    /* 9: the same lease. Held for a second, then the theatre update orders the wing again,
     * with the call still ours */
    deliver(argv[1], "short5.bin", 11);
    list_cmd(&o, t_vt3, 0x28, 1, &a);
    CHECK(t_update_enable(&o) == 0 && g_asked[3] == 4);
    Sleep(1300);
    CHECK(sites_ours() && t_update_enable(&o) == 1 && g_asked[3] == 5);
    one_cmd(&o, a);
    CHECK(t_update_transfer(&o) == 1 && g_asked[2] == 3);

    /* 10: the same hand-back. Two countries; releasing one leaves the other's wing held;
     * releasing the last writes the game's own calls back */
    deliver(argv[1], "list5.bin", 12);
    deliver(argv[1], "list6.bin", 13);
    deliver(argv[1], "release5.bin", 14);
    CHECK(g_af.armed && sites_ours());
    list_cmd(&o, t_vt3, 0x28, 1, &a);
    CHECK(t_update_enable(&o) == 1 && g_asked[3] == 6);                 /* country 5 let go */
    list_cmd(&o, t_vt3, 0x28, 1, &d);
    CHECK(t_update_enable(&o) == 0 && g_asked[3] == 6);                 /* country 6's */
    deliver(argv[1], "release6.bin", 15);
    CHECK(!g_af.armed && sites_theirs());
    CHECK(t_update_enable(&o) == 1 && g_asked[3] == 7);

    /* 11: unloading writes them back too */
    deliver(argv[1], "list5.bin", 16);
    CHECK(g_af.armed && sites_ours());
    DllMain(NULL, DLL_PROCESS_DETACH, NULL);
    CHECK(!g_af.armed && sites_theirs());
    list_cmd(&o, t_vt3, 0x28, 1, &a);
    CHECK(t_update_enable(&o) == 1 && g_asked[3] == 8);

    /* 12: a direct check that arrives while a list is held is ours at once */
    g_af.sites = 0; memset(g_af.dir, 0, sizeof g_af.dir);
    deliver(argv[1], "list5.bin", 17);
    CHECK(g_af.armed && sites_theirs());
    direct(argv[1], 18, &c); post_command(&c);
    CHECK(g_af.sites == 2 && sites_ours());
    CHECK(t_update_enable(&o) == 0 && g_asked[3] == 8);
    deliver(argv[1], "release5.bin", 19);
    CHECK(sites_theirs());

    printf("ok %d\n", g_checks);
    return 0;
}
