/* A host for the DLL's reach query, without a game (#1256, tests/test_1256_raid_reach.py). It
 * includes llmb_cmd.c whole, so decode, post_command, raid_parts and raid_reach are the shipped
 * code, fed the pipe messages cmdchannel packed from the layout into the folder argv[1]. The
 * engine is llmb_cmd_raid.c's stand-in (symbol lookup, raid types, buildings, provinces, states)
 * plus a raid (source +0xd8, target +0xa0, unit +0xc8, type at +0x98, owner at +0x58 with its tag
 * at +8), the is-a-raid test and the handle lookup, the path length, the unit's range and the
 * country lookup, each answering from the objects it is handed. The messages carry the real
 * game's RVAs and bytes; the host checks them and puts its own in their place. argv[2] is the log
 * the acks go to. Exit 0 and "ok <n>". */
#include "llmb_cmd.c"
#include <stdlib.h>

extern char __ImageBase;
#define T_RVA32(s) ((uint32_t)((uintptr_t)&(s) - (uintptr_t)&__ImageBase))
uint8_t t_class_byte = 1;
static int g_posts, g_dtors, g_checks, g_valid = 1;
static int g_new_n;

/* the nuclear strike's type, big enough for its max_distance at +0xbb8/+0xbc0 */
static uint8_t g_ntype[0xc00];

/* --- the stand-in engine ------------------------------------------------------------------- */
static uint8_t g_state[0x600];
void *t_game = g_state;
void *t_opnew(uint64_t size) { g_new_n++; return malloc(size); }
static void t_dtor(void *cmd, uint32_t free_it) { (void)free_it; g_dtors++; free(cmd); }
static uint8_t t_slot(void *cmd, uint8_t unused) { (void)cmd; (void)unused; return (uint8_t)g_valid; }
static void *t_vtable[10] = {(void *)t_dtor, 0, 0, 0, 0, 0, 0, 0, 0, (void *)t_slot};

/* 246f60(&out, name, fallback) */
static int g_sym_calls;
uint32_t *t_symfind(uint32_t *out, const char *name, uint32_t fallback) {
    g_sym_calls++;
    *out = strcmp(name, "nuclear_strike") == 0 ? 11u
         : strcmp(name, "facility_strike") == 0 ? 12u
         : strcmp(name, "naval_facility") == 0 ? 21u
         : strcmp(name, "supply_node") == 0 ? 22u
         : strcmp(name, "dam") == 0 ? 23u : fallback;
    return out;
}
/* the raid type table: held by a global; 0xaf2520(table, symbol) */
static int t_types_object, t_nuclear, t_facility;
void *t_types = &t_types_object;
void *t_type_lookup(void *table, uint32_t sym) {
    if (table != &t_types_object) return NULL;
    return sym == 11u ? (void *)g_ntype : sym == 12u ? (void *)&t_facility : NULL;
}
/* building descriptors: 0x1463d70 fills the defaults, 0x1463e70 finds the building */
static int t_desc_vtable, t_facility_13070;
void *t_building_init(building_desc_t *d) {
    d->vtable = &t_desc_vtable; d->location = -1; d->template_sym = 0x4c17; d->tag = 0;
    return d;
}
void *t_building_resolve(building_desc_t *d) {
    if (d->vtable != &t_desc_vtable) return NULL;
    return d->location == 13070 && d->template_sym == 21u ? &t_facility_13070 : NULL;
}
/* the province getter at game+8: slot 0 (a source's) and slot 1 (a target's). Each knows only
 * the provinces of its own role here, so a slot taken for the other role finds nothing. */
static int t_province_9904, t_province_11751;
static void *t_province0(void *self, uint32_t id) {
    if (self != g_state + 8) return NULL;
    return id == 11751 ? (void *)&t_province_11751 : NULL;      /* only sources here */
}
static void *t_province1(void *self, uint32_t id) {
    if (self != g_state + 8) return NULL;
    return id == 9904 ? (void *)&t_province_9904 : NULL;        /* only targets here */
}
static void *t_province_vt[2] = {(void *)t_province0, (void *)t_province1};
static int t_state_126;
static void *t_states[200];

/* what the constructor was handed */
static struct {
    int calls; int32_t country; void *type; raid_target_t target; raid_source_t source;
    raid_unit_t unit; int32_t risk; uint8_t autol;
} g_ct;
void *t_ctor(void *obj, int32_t *tag, void *type, raid_target_t *target, raid_source_t *source,
             raid_unit_t *unit, int32_t risk, uint8_t autol) {
    *(void ***)obj = t_vtable;
    g_ct.calls++; g_ct.country = *tag; g_ct.type = type; g_ct.target = *target;
    g_ct.source = *source; g_ct.unit = *unit; g_ct.risk = risk; g_ct.autol = autol;
    return obj;
}
uint8_t t_wrapper(void *cmd, uint64_t unused) {
    uint8_t saved = t_class_byte; t_class_byte = 0;
    uint8_t ok = (*(valid_t **)cmd)[LLMB_VALID_VTABLE_OFFSET / 8](cmd, (uint8_t)unused);
    t_class_byte = saved;
    return ok;
}
static uint8_t g_main = 1;
uint8_t t_is_main(void) { return g_main; }
uint8_t t_post(void *sink, void *cmd, uint8_t forced) {
    (void)sink; (void)forced; g_posts++; free(cmd); return 1;
}
static int t_sink_object;
static void *t_get_sink(void *idler) { (void)idler; return &t_sink_object; }
void *t_idler_vtable[0x90 / 8];
void **t_idler_object = t_idler_vtable;
void *t_idler = &t_idler_object;

/* --- the reach pieces ------------------------------------------------------------------------ */
static uint8_t g_raid[0x120], g_owner[0x10];
static int g_country5, g_wrong, g_path_calls;
static int64_t g_len = 150000000, g_range = 120000000;
__attribute__((noinline)) uint8_t t_israid(const uint32_t *h) { return h[0] == 84 && h[1] == 491; }  /* { type, id } (#1360) */
__attribute__((noinline)) void *t_resolve(const uint32_t *h) { return h[1] == 491 ? g_raid : NULL; }
/* 0x1635450(source, out{len, valid}, target): the raid's, or a plan's built from the recipe */
__attribute__((noinline)) void *t_path(void *source, int64_t *out, void *target) {
    g_path_calls++;
    const raid_source_t *s = source;
    int plan_ok = s->province == &t_province_11751 && ((raid_target_t *)target)->province == &t_province_9904;
    int raid_ok = source == g_raid + 0xd8 && target == g_raid + 0xa0;
    if (!plan_ok && !raid_ok) g_wrong++;
    out[0] = g_len; out[1] = g_len >= 0; return out;
}
/* 0x150a2d0(unit, out{range, valid}, country, type) */
__attribute__((noinline)) void *t_range(void *unit, int64_t *out, void *country, void *type) {
    const raid_unit_t *u = unit;
    if (country != &g_country5 || type != g_ntype
        || u->air_wing != (69u | 864ull << 32)) g_wrong++;
    out[0] = g_range; out[1] = 1; return out;
}
__attribute__((noinline)) void *t_country(const int32_t *tag) { return *tag == 5 ? &g_country5 : NULL; }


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
static uint32_t rva_of(void *f) { return (uint32_t)((uintptr_t)f - (uintptr_t)&__ImageBase); }
/* a raid's query with the host's functions and their bytes */
static void by_raid(const char *dir, uint32_t seq, cmd_t *c) {
    load(dir, "raid.bin", c);
    c->r.seq = seq;
    void *fns[5] = {(void *)t_israid, (void *)t_resolve, (void *)t_path, (void *)t_range, (void *)t_country};
    for (int i = 0; i < 5; i++) memcpy(c->r.blob + i * 8, fns[i], 8);
    c->r.arg[2] = rva_of(fns[0]) | (uint64_t)rva_of(fns[1]) << 32;
    c->r.arg[3] = rva_of(fns[2]) | (uint64_t)rva_of(fns[3]) << 32;
    c->r.arg[4] = rva_of(fns[4]);
}
/* a plan's: the raid recipe's lookups and the tail's functions */
static void by_plan(const char *dir, const char *name, uint32_t seq, cmd_t *c) {
    load(dir, name, c);
    c->r.seq = seq;
    c->r.arg[8] = T_RVA32(t_symfind) | (uint64_t)T_RVA32(t_types) << 32;
    c->r.arg[9] = T_RVA32(t_type_lookup) | (uint64_t)T_RVA32(t_building_init) << 32;
    c->r.arg[10] = T_RVA32(t_building_resolve) | (c->r.arg[10] & 0xffffffff00000000ull);
    uint8_t *t = c->r.blob + REACH_TAIL;
    void *fns[3] = {(void *)t_path, (void *)t_range, (void *)t_country};
    for (int i = 0; i < 3; i++) {
        uint32_t r = rva_of(fns[i]); memcpy(t + 4 * i, &r, 4);
        memcpy(t + 16 + 8 * i, fns[i], 8);
    }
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
    void **vt = t_province_vt; memcpy(g_state + 8, &vt, sizeof vt);
    void **states = t_states; memcpy(g_state + 0x2c8, &states, sizeof states);
    int32_t count = 200; memcpy(g_state + 0x2d4, &count, sizeof count);
    t_states[126] = &t_state_126;
    /* the raid: an air base source, a province target, an air wing, its type and owner */
    raid_source_t src; memset(&src, 0, sizeof src); src.type = 0; src.set = 1;
    src.province = &t_province_11751; memcpy(g_raid + 0xd8, &src, sizeof src);
    raid_unit_t unit = {0, 69u | 864ull << 32}; memcpy(g_raid + 0xc8, &unit, sizeof unit);
    void *type = g_ntype; memcpy(g_raid + 0x98, &type, 8);
    void *owner = g_owner; memcpy(g_raid + 0x58, &owner, 8);
    int32_t five = 5; memcpy(g_owner + 8, &five, 4);
    cmd_t c;

    /* 1: the messages are what the layout says: v4, read only, the game's RVAs and offsets */
    load(argv[1], "raid.bin", &c);
    CHECK(c.wire == 4 && c.r.flags == FLAG_REACH && c.r.argc == 7 && c.r.arg[0] == 491
          && c.r.arg[2] == (0x580e30u | 0x228e830ull << 32)
          && c.r.arg[3] == (0x1635450u | 0x150a2d0ull << 32) && c.r.arg[4] == 0xc0b990u
          && c.r.arg[5] == (0xd8u | 0xa0ull << 16 | 0xc8ull << 32 | 0x98ull << 48)
          && c.r.arg[6] == (0xbc0u | 0xbb8ull << 16 | 0x58ull << 32 | 0x8ull << 48));
    load(argv[1], "plan.bin", &c);
    CHECK(c.wire == 4 && c.r.flags == (FLAG_REACH | FLAG_RAID) && c.r.argc == 12
          && strcmp((const char *)c.r.blob, "nuclear_strike") == 0);

    /* 2: a raid, out of the unit's range (1500 against 1200); then in range */
    by_raid(argv[1], 1, &c); post_command(&c);
    g_range = 200000000; by_raid(argv[1], 2, &c); post_command(&c);
    /* 3: the type's max_distance caps it whatever the range */
    g_ntype[0xbc0] = 1; int64_t cap = 100000000; memcpy(g_ntype + 0xbb8, &cap, 8);
    by_raid(argv[1], 3, &c); post_command(&c);
    g_ntype[0xbc0] = 0;
    /* 4: no path */
    g_len = -1; by_raid(argv[1], 4, &c); post_command(&c); g_len = 150000000;
    /* 5: a plan, in range; then out of it */
    by_plan(argv[1], "plan.bin", 5, &c); post_command(&c);
    g_range = 120000000; by_plan(argv[1], "plan.bin", 6, &c); post_command(&c);
    CHECK(g_wrong == 0 && g_posts == 0 && g_new_n == 0);
    /* 7: a naval base source: the pathfinder's, not called */
    int calls = g_path_calls;
    by_plan(argv[1], "naval.bin", 7, &c); post_command(&c);
    src.type = 5; memcpy(g_raid + 0xd8, &src, sizeof src);
    by_raid(argv[1], 8, &c); post_command(&c);
    src.type = 0; memcpy(g_raid + 0xd8, &src, sizeof src);
    CHECK(g_path_calls == calls);

    /* 9..: refusals, nothing read */
    by_raid(argv[1], 9, &c); c.r.blob[2 * 8] ^= 0xff; post_command(&c);           /* path bytes */
    by_plan(argv[1], "plan.bin", 10, &c); c.r.blob[REACH_TAIL + 16 + 8] ^= 0xff;    /* range bytes */
    post_command(&c);
    by_raid(argv[1], 11, &c); c.r.arg[0] = 492; post_command(&c);                  /* not a raid */
    g_main = 0; by_raid(argv[1], 12, &c); post_command(&c); g_main = 1;           /* off thread */
    void *saved = t_game; t_game = NULL; by_raid(argv[1], 13, &c); post_command(&c); t_game = saved;
    by_raid(argv[1], 14, &c); c.r.argc = 6; post_command(&c);                      /* bad recipe */
    by_raid(argv[1], 15, &c); c.r.arg[3] = 0x10; post_command(&c);                 /* not code */
    by_plan(argv[1], "plan.bin", 16, &c); c.r.arg[2] = 4; post_command(&c);        /* no target */
    by_plan(argv[1], "plan.bin", 17, &c); c.r.arg[0] = 6; post_command(&c);        /* no country */
    by_raid(argv[1], 18, &c); c.r.arg[6] = 0x10 | 0xbb8ull << 16 | 0x58ull << 32 | 8ull << 48;
    post_command(&c);                                                              /* bad offset */
    CHECK(g_path_calls == calls && g_posts == 0 && g_new_n == 0);
    fclose(g_log);
    printf("ok %d\n", g_checks);
    return 0;
}
