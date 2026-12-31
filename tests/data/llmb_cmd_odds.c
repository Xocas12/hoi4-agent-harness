/* A host for the DLL's raid odds query, without a game (#1247, tests/test_1247_raid_odds.py).
 * It includes llmb_cmd.c whole, so decode, post_command and raid_odds are the shipped code, fed
 * the pipe message cmdchannel packed from the layout in the folder argv[1]. The engine is a
 * stand-in with the shapes read off hoi4.exe: a raid whose type sits at +0x98, its risk at +0x40
 * and its phase at +0x38; a type whose success factors sit at +0x9a8; the is-a-raid test, the
 * handle lookup, the three factor functions and the risk modifier. The message carries the real
 * game's RVAs and bytes; the host checks them and puts its own in their place. argv[2] is the
 * log the acks go to. Exit 0 and "ok <n>". */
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
static uint8_t g_main = 1;
uint8_t t_is_main(void) { return g_main; }
uint8_t t_post(void *sink, void *cmd, uint8_t forced) { (void)sink; (void)cmd; (void)forced; return 1; }
static int t_sink_object;
static void *t_get_sink(void *idler) { (void)idler; return &t_sink_object; }
void *t_idler_vtable[0x90 / 8];
void **t_idler_object = t_idler_vtable;
void *t_idler = &t_idler_object;

/* --- the stand-in raid, its type and the game's functions ---------------------------------- */
static uint8_t g_type[0xa00];
static uint8_t g_raid[0x100];
static int g_wrong;   /* a factor function called with the wrong object */

__attribute__((noinline)) uint8_t t_israid(const uint32_t *h) { return h[0] == 84 && h[1] == 491; }  /* { type, id } (#1360) */
__attribute__((noinline)) void *t_resolve(const uint32_t *h) { return h[1] == 491 ? g_raid : NULL; }
static void seen(void *factors, void *raid) {
    if (factors != g_type + 0x9a8 || raid != g_raid) g_wrong++;
}
__attribute__((noinline)) int64_t *t_success(void *f, int64_t *out, void *raid) {
    seen(f, raid); *out = 62000; return out;
}
__attribute__((noinline)) int64_t *t_disaster(void *f, int64_t *out, void *raid) {
    seen(f, raid); *out = 5000 + 1; return out;
}
__attribute__((noinline)) int64_t *t_critical(void *f, int64_t *out, void *raid) {
    seen(f, raid); *out = 10000 + 2; return out;
}
__attribute__((noinline)) int64_t *t_risk(int64_t *out, int32_t risk) {
    *out = risk == 0 ? 0 : risk == 1 ? 10000 : 25000; return out;
}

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
/* The message with the host's functions and their bytes in place of the game's. */
static void odds(const char *dir, uint32_t seq, cmd_t *c) {
    load(dir, "odds.bin", c);
    c->r.seq = seq;
    void *fns[6] = {(void *)t_israid, (void *)t_resolve, (void *)t_success, (void *)t_disaster,
                    (void *)t_critical, (void *)t_risk};
    uint32_t rva[6];
    for (int i = 0; i < 6; i++) {
        rva[i] = (uint32_t)((uintptr_t)fns[i] - (uintptr_t)&__ImageBase);
        memcpy(c->r.blob + i * 8, fns[i], 8);
    }
    c->r.arg[2] = rva[0] | (uint64_t)rva[1] << 32;
    c->r.arg[3] = rva[2] | (uint64_t)rva[3] << 32;
    c->r.arg[4] = rva[4] | (uint64_t)rva[5] << 32;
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
    void *type = g_type; memcpy(g_raid + 0x98, &type, 8);
    int32_t risk = 2, phase = 3;
    memcpy(g_raid + 0x40, &risk, 4); memcpy(g_raid + 0x38, &phase, 4);
    cmd_t c;

    /* 1: the message is what the layout says: v4, read only, the game's RVAs, offsets, bytes */
    load(argv[1], "odds.bin", &c);
    static const uint8_t sig0[8] = {0x40, 0x53, 0x48, 0x83, 0xec, 0x30, 0x48, 0x8b};
    CHECK(c.wire == 4 && c.r.flags == FLAG_ODDS && c.r.argc == 6 && c.r.arg[0] == 491
          && c.r.arg[1] == 84 && c.r.arg[2] == (0x580e30u | 0x228e830ull << 32)
          && c.r.arg[3] == (0x162e670u | 0x162e1c0ull << 32)
          && c.r.arg[4] == (0x162ce70u | 0x1631100ull << 32)
          && c.r.arg[5] == (0x98u | 0x9a8ull << 16 | 0x40ull << 32 | 0x38ull << 48)
          && memcmp(c.r.blob, sig0, 8) == 0);

    /* 2: a raid: the game's figures, each factor function given the type's factors and the raid */
    odds(argv[1], 1, &c);
    post_command(&c);
    CHECK(g_wrong == 0);

    /* 3: a byte mismatch in any function refuses and calls nothing */
    odds(argv[1], 2, &c); c.r.blob[5 * 8] ^= 0xff;
    post_command(&c);

    /* 4: an id that is not a raid */
    odds(argv[1], 3, &c); c.r.arg[0] = 492;
    post_command(&c);

    /* 5: the gates: not the main thread, no game, a bad recipe */
    g_main = 0; odds(argv[1], 4, &c); post_command(&c); g_main = 1;
    void *saved = t_game; t_game = NULL; odds(argv[1], 5, &c); post_command(&c); t_game = saved;
    odds(argv[1], 6, &c); c.r.argc = 4; post_command(&c);
    odds(argv[1], 7, &c); c.r.arg[2] = 0x10; post_command(&c);
    CHECK(g_wrong == 0);

    printf("ok %d\n", g_checks);
    return 0;
}
