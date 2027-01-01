/* A host for the DLL's raid sweep (#1502, tests/test_1502_raid_sweep.py), without a game. It
 * includes llmb_cmd.c whole, so decode, post_command and raid_sweep are the shipped code, fed the
 * message cmdchannel packed from the layout in argv[1]. The stand-in engine has the shapes read
 * off hoi4.exe: raids with the phase at +0x38, prep +0x44, days +0x48, the owner at +0x58 (its
 * tag at +8), the type at +0x98 (its symbol at +8), the target at +0xa0 (building +0, province
 * +8, state +0x10) and the detected byte at +0x190; a province's id at +0xa4. The game's victim
 * reading (0x10728a0) is stood in by the province's "controller" at +0x188. argv[2] is the log.
 * Exit 0 and "ok <n>". */
#include "llmb_cmd.c"
#include <stdlib.h>

extern char __ImageBase;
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

/* --- the stand-in raids ---------------------------------------------------------------------- */
#define NRAID 6
static uint8_t g_raids[NRAID][0x200];
static uint8_t g_prov[NRAID][0x200];
static uint8_t g_owner[0x20];
static uint8_t g_type[0x20];
static const uint32_t FIRST = 500;
static int g_victim_calls;

/* the symbol table's entry: an MSVC std::string with the name in its buffer */
static uint8_t g_name[32];

/* two raids beyond the window (#1502 W1): 560 within SWEEP_GAP of the last one, 700 not */
static uint8_t g_late[2][0x200], g_late_prov[2][0x200];
static uint8_t *at(uint32_t id) {
    if (id >= FIRST && id < FIRST + NRAID) return g_raids[id - FIRST];
    return id == 560 ? g_late[0] : id == 700 ? g_late[1] : NULL;
}
static int g_ids_asked;
__attribute__((noinline)) uint8_t t_israid(const uint32_t *h) { g_ids_asked++; return h[0] == 84 && at(h[1]) != NULL; }
__attribute__((noinline)) void *t_resolve(const uint32_t *h) { return at(h[1]); }
__attribute__((noinline)) int32_t *t_victim(void *target, int32_t *out) {
    g_victim_calls++;
    void *prov = *(void **)((char *)target + 8);
    int32_t tag = 0;
    if (prov) memcpy(&tag, (char *)prov + 0x188, 4);
    *out = tag; return out;
}
__attribute__((noinline)) const char *t_symname(int32_t sym) { return sym == 77 ? (const char *)g_name : NULL; }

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
static void sweep(const char *dir, uint32_t seq, cmd_t *c) {
    load(dir, "sweep.bin", c);
    c->r.seq = seq;
    void *fns[4] = {(void *)t_israid, (void *)t_resolve, (void *)t_victim, (void *)t_symname};
    uint32_t rva[4];
    for (int i = 0; i < 4; i++) {
        rva[i] = (uint32_t)((uintptr_t)fns[i] - (uintptr_t)&__ImageBase);
        memcpy(c->r.blob + i * 8, fns[i], 8);
    }
    c->r.arg[2] = rva[0] | (uint64_t)rva[1] << 32;
    c->r.arg[3] = rva[2] | (uint64_t)rva[3] << 32;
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
/* raid i: phase, detected, the target province's controller (0: no target at all) */
static void raid(int i, int32_t phase, uint8_t detected, int32_t victim) {
    uint8_t *r = i < NRAID ? g_raids[i] : g_late[i - NRAID];
    uint8_t *provb = i < NRAID ? g_prov[i] : g_late_prov[i - NRAID];
    memset(r, 0, 0x200);
    int32_t prep = 100 + i, days = i, pid = 3900 + i;
    memcpy(r + 0x38, &phase, 4); memcpy(r + 0x44, &prep, 4); memcpy(r + 0x48, &days, 4);
    void *owner = g_owner, *type = g_type; memcpy(r + 0x58, &owner, 8); memcpy(r + 0x98, &type, 8);
    if (victim) {
        void *prov = provb; memcpy(r + 0xa0 + 8, &prov, 8);
        memcpy(provb + 0xa4, &pid, 4); memcpy(provb + 0x188, &victim, 4);
    }
    r[0x190] = detected;
}

int main(int argc, char **argv) {
    if (argc < 3) return 2;
    g_log = fopen(argv[2], "w");
    if (!g_log) return 2;
    g_base = (HMODULE)&__ImageBase;
    image();
    t_idler_vtable[0x88 / 8] = (void *)t_get_sink;
    int32_t ger = 9, sym = 77; memcpy(g_owner + 8, &ger, 4); memcpy(g_type + 8, &sym, 4);
    static char heap[32] = "nuclear_missile_strike";   /* longer than 15: on the heap */
    char *at = heap; memcpy(g_name, &at, 8); uint64_t len = 22, cap = 31;
    memcpy(g_name + 0x10, &len, 8); memcpy(g_name + 0x18, &cap, 8);
    const int32_t ME = 5, OTHER = 7;
    raid(0, 2, 1, ME);       /* detected, preparing, on us: named */
    raid(1, 3, 0, ME);       /* on us, not detected: never named */
    raid(2, 2, 1, OTHER);    /* detected by someone else, on another country: never named */
    raid(3, 5, 1, ME);       /* ended: not named */
    raid(4, 4, 1, ME);       /* launched, detected, on us: named */
    raid(5, 2, 1, 0);        /* a target with none of building, province or state: skipped */
    raid(NRAID, 2, 1, ME);   /* 560: beyond the window, 55 ids past the last raid: named */
    raid(NRAID + 1, 2, 1, ME);  /* 700: 140 ids past 560: not reached */
    cmd_t c;

    /* 1: the message is the layout's: v4, the combined flag, the game's RVAs, offsets, bytes */
    load(argv[1], "sweep.bin", &c);
    CHECK(c.wire == 4 && c.r.flags == (FLAG_ODDS | FLAG_REACH) && c.r.argc == 7
          && c.r.arg[0] == (FIRST | (uint64_t)NRAID << 32)
          && c.r.arg[1] == (84u | 0x8u << 16 | (uint64_t)ME << 32)
          && c.r.arg[2] == (0x580e30u | 0x228e830ull << 32)
          && c.r.arg[3] == (0x10728a0u | 0x2549250ull << 32)
          && c.r.arg[4] == (0x38u | 0x190u << 16 | 0xa0ull << 32 | 0x98ull << 48)
          && c.r.arg[5] == (0x58u | 0x8u << 16 | 0x44ull << 32 | 0x48ull << 48)
          && c.r.arg[6] == (0x8u | 0x10u << 16 | 0xa4ull << 32 | 0x58ull << 48));

    /* 2: the sweep: only the raids on us that we detected and that have not ended */
    sweep(argv[1], 1, &c);
    post_command(&c);
    CHECK(g_victim_calls == 4);          /* not for the undetected, the ended, the empty; 560 too */

    /* 3: a byte mismatch refuses and reads nothing */
    g_victim_calls = 0;
    sweep(argv[1], 2, &c); c.r.blob[2 * 8] ^= 0xff; post_command(&c);
    CHECK(g_victim_calls == 0);

    /* 4: the gates: not the main thread, no game, a window too wide, a bad recipe */
    g_main = 0; sweep(argv[1], 3, &c); post_command(&c); g_main = 1;
    void *saved = t_game; t_game = NULL; sweep(argv[1], 4, &c); post_command(&c); t_game = saved;
    sweep(argv[1], 5, &c); c.r.arg[0] = FIRST | (uint64_t)300 << 32; post_command(&c);
    sweep(argv[1], 6, &c); c.r.argc = 6; post_command(&c);
    sweep(argv[1], 7, &c); c.r.arg[2] = 0x10; post_command(&c);
    CHECK(g_victim_calls == 0);

    /* 5: another asker sees only the raid aimed at it */
    sweep(argv[1], 8, &c); c.r.arg[1] = 84u | 0x8u << 16 | (uint64_t)OTHER << 32; post_command(&c);

    /* 6: first 0, the window from the game: SWEEP_BACK below the highest raid seen (560, found by
     * sweep 1 past its window), on to SWEEP_GAP past it: 700 is not reached */
    g_ids_asked = 0;
    sweep(argv[1], 9, &c); c.r.arg[0] = 0 | (uint64_t)NRAID << 32; post_command(&c);
    CHECK(g_ids_asked == 560 + 64 - (560 - 192) + 1);

    printf("ok %d\n", g_checks);
    return 0;
}
