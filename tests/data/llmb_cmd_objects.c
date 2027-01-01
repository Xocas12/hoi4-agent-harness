/* A host for the DLL's object fields and AI holds, and the resolve slot (#1447), without a game (#1073, #1074,
 * tests/test_1073_intelligence_commands.py). It includes llmb_cmd.c whole, so decode, post_command,
 * build_objects and hold_modules are the shipped code, and feeds them the pipe messages cmdchannel
 * packed from the layouts into the folder given as argv[1]. The engine is a stand-in with the
 * shapes read off hoi4.exe. argv[2] is the log the acks go to. Exit 0 and "ok <n>". */
#include "llmb_cmd.c"
#include <stdlib.h>

extern char __ImageBase;
#define T_RVA32(s) ((uint32_t)((uintptr_t)&(s) - (uintptr_t)&__ImageBase))
uint8_t t_class_byte = 1;
static int g_posts, g_dtors, g_checks, g_valid = 1;
static int g_new_n;
static uint8_t g_last[0x100];

/* --- the stand-in engine ------------------------------------------------------------------- */
static uint8_t g_state[0x600];
void *t_game = g_state;
void *t_opnew(uint64_t size) { g_new_n++; return malloc(size); }
static void t_dtor(void *cmd, uint32_t free_it) { (void)free_it; g_dtors++; free(cmd); }
static uint8_t t_slot(void *cmd, void *unused) { (void)cmd; (void)unused; return (uint8_t)g_valid; }
static void *t_vtable[10] = {(void *)t_dtor, 0, 0, 0, 0, 0, 0, 0, 0, (void *)t_slot};
static void *t_alloc(void *a, uint64_t n, uint32_t al) { (void)a; (void)al; return malloc(n); }
static void t_free(void *a, void *p) { (void)a; free(p); }
static void *t_alloc_vt[3] = {0, (void *)t_alloc, (void *)t_free};
static void **t_allocator = t_alloc_vt;

static int g_factories;
void *t_factory(void) {             /* 0x68 bytes used (0xa8 made), an empty array at +0x30 */
    char *o = calloc(1, 0xa8); g_factories++;
    *(void ***)o = t_vtable; ((garray_t *)(o + 0x30))->alloc = &t_allocator;
    return o;
}
/* 246f60(&out, name, fallback) */
uint32_t *t_symfind(uint32_t *out, const char *name, uint32_t fallback) {
    *out = strcmp(name, "democratic") == 0 ? 4711u : strcmp(name, "fascism") == 0 ? 4712u
         : strcmp(name, "upgrade_passive_defense") == 0 ? 31u
         : strcmp(name, "operation_steal_tech") == 0 ? 77u
         : strcmp(name, "GER_wilhelm_canaris") == 0 ? 501u
         : strcmp(name, "eng_alan_turing") == 0 ? 502u
         : strcmp(name, "nuclear_missile") == 0 ? 901u : fallback;
    return out;
}
/* the ideology groups: a map keyed by symbol, 0x38-byte entries, table +0x48, mask +0x54,
 * longest +0x58, held by a global */
static uint8_t t_db[0x60], t_entries[(8 + 3) * 0x38];
void *t_ideologies = t_db;
static int t_democratic;
static uint32_t t_hash(uint32_t k) {
    uint32_t h = ((k >> 16) ^ k) * 0x45d9f3bu; h = ((h >> 16) ^ h) * 0x45d9f3bu;
    return (h >> 16) ^ h;
}
static void t_put(uint32_t at, uint8_t dist, uint32_t key, void *obj) {
    uint8_t *e = t_entries + at * 0x38; e[4] = dist; memcpy(e + 8, &key, 4); memcpy(e + 0x10, &obj, 8);
}
/* the agency upgrades: a getter and a find(db, symbol) that answers "none" with an object */
static uint8_t t_upgrade[0x20], t_no_upgrade[0x20];
static int t_updb;
void *t_getter(void) { return &t_updb; }
void *t_find(void *db, uint32_t sym) { return db == &t_updb && sym == 31u ? t_upgrade : t_no_upgrade; }
static int t_province_9904, t_state_282;
static void *t_province1(void *self, uint32_t id) { (void)self; (void)id; return NULL; }
static void *t_province0(void *self, uint32_t id) {
    return self == g_state + 8 && id == 9904 ? (void *)&t_province_9904 : NULL;
}
static void *t_province_vt[2] = {(void *)t_province0, (void *)t_province1};
static void *t_states[300];

/* two AI modules of two countries, on one class with five update slots at 13..17 */
typedef struct { int pad[2]; int32_t tag; } t_country_t;
typedef struct { void **vt; char pad[0x38]; void *owner; } t_module_t;
static t_country_t t_ger = {{0}, 5}, t_jap = {{0}, 9};
char *t_country_of(void *owner) { return (char *)owner; }
static int g_daily, g_weekly;
static uint64_t t_daily(void *s, uint64_t b, uint64_t c, uint64_t d) { (void)s; g_daily++; return b + c + d; }
static uint64_t t_weekly(void *s) { (void)s; g_weekly++; return 0; }
void *t_module_vt[24] __attribute__((aligned(8))) = {[14] = (void *)t_daily, [15] = (void *)t_weekly};

/* #1447: CDeployAirWingCommand's shape: 0xa8 bytes, the unit type's symbol at +0xa4, and slot 8,
 * which fills the unit type at +0x80 from the unit table by symbol and answers an unknown one
 * with the table's first entry, as 0xd786c0 / 0xb1ad00 do */
typedef struct { char pad[8]; uint32_t sym; char gap[4]; uint8_t valid; } t_unit_t;
_Static_assert(offsetof(t_unit_t, valid) == 0x10, "a unit type's valid byte is at +0x10");
static t_unit_t t_units[2] = {{{0}, 555u, {0}, 1}, {{0}, 901u, {0}, 1}};
static int g_resolves, g_resolve_null;
__attribute__((noinline)) void t_resolve(void *cmd) {
    g_resolves++;
    uint32_t sym; memcpy(&sym, (char *)cmd + 0xa4, 4);
    void *u = g_resolve_null ? NULL : sym == t_units[1].sym ? (void *)&t_units[1] : (void *)&t_units[0];
    memcpy((char *)cmd + 0x80, &u, 8);
}
static void *t_deploy_vtable[10] = {(void *)t_dtor, 0, 0, 0, 0, 0, 0, 0, (void *)t_resolve, (void *)t_slot};
void *t_deploy_factory(void) {
    char *o = calloc(1, 0xa8); g_factories++;
    *(void ***)o = t_deploy_vtable;
    return o;
}

uint8_t t_wrapper(void *cmd, void *unused) {
    uint8_t saved = t_class_byte; t_class_byte = 0;
    uint8_t ok = (*(valid_t **)cmd)[LLMB_VALID_VTABLE_OFFSET / 8](cmd, unused);
    t_class_byte = saved;
    return ok;
}
/* #1300: two countries' politics at +0xff0, the advisors at +0x40 of it (count +0x4c), each with
 * its idea at +0x10 (its symbol at +0x18) and its slot, an engine string, at +0x80 */
typedef struct { char pad[0x18]; uint32_t sym; } t_idea_t;
typedef struct { char pad[0x10]; t_idea_t *idea; char gap[0x68]; char *slot; char *in2; uint64_t len, room; } t_adv_t;
_Static_assert(offsetof(t_adv_t, slot) == 0x80, "the slot is at +0x80");
static t_idea_t t_canaris_idea = {{0}, 501u}, t_turing_idea = {{0}, 502u};
static char t_political[] = "political_advisor";
static t_adv_t t_canaris = {{0}, &t_canaris_idea, {0}, t_political, 0, 17, 31},
               t_canaris2 = {{0}, &t_canaris_idea, {0}, t_political, 0, 17, 31},
               t_canaris_theorist = {{0}, &t_canaris_idea, {0}, 0, 0, 8, 15},
               t_turing = {{0}, &t_turing_idea, {0}, t_political, 0, 17, 31};
static t_adv_t *t_ger_list[1100], *t_eng_list[1] = {&t_turing};
static char t_pol[2][0x60], t_land[2][0x1000];
static uint32_t g_asked_tag;
static int g_may = 1, g_may_asked;
char *t_country(const uint32_t *tag) {
    g_asked_tag = *tag;
    return *tag == 5 ? t_land[0] : *tag == 9 ? t_land[1] : NULL;
}
uint8_t t_may(void *pol, void *adv, uint8_t price, uint8_t past, uint8_t last) {
    g_may_asked++;
    return g_may && pol == t_pol[0] && adv == &t_canaris && !price && past == 1 && !last;
}
static void t_roster(t_adv_t **list, int32_t n) {
    memcpy(t_pol[0] + 0x40, &list, 8); memcpy(t_pol[0] + 0x4c, &n, 4);
}
static uint8_t g_main = 1;
uint8_t t_is_main(void) { return g_main; }
uint8_t t_post(void *sink, void *cmd, uint8_t forced) {
    (void)sink; (void)forced; g_posts++; memcpy(g_last, cmd, 0xa8); free(cmd); return 1;
}
static int t_sink_object;
static void *t_get_sink(void *idler) { (void)idler; return &t_sink_object; }
void *t_idler_vtable[0x90 / 8];
void **t_idler_object = t_idler_vtable;
void *t_idler = &t_idler_object;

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

/* The host's functions and globals in place of the game's, per object kind. */
static void objects(const char *dir, const char *name, uint32_t seq, cmd_t *c) {
    load(dir, name, c);
    c->r.seq = seq; c->r.ctor_rva = T_RVA32(t_factory); c->r.size = 0x68;
    for (uint32_t i = 1; i + 2 < c->r.argc; i += 3) {
        const uint32_t kind = c->r.arg[i] & 0xff;
        if (kind == OBJ_ADVISOR) {
            c->r.arg[i + 1] = T_RVA32(t_symfind) | (uint64_t)T_RVA32(t_country) << 32;
            c->r.arg[i + 2] = T_RVA32(t_may) | (c->r.arg[i + 2] & 0xffffffff00000000ull);
        }
        if (kind == OBJ_SYMBOL) c->r.arg[i + 1] = T_RVA32(t_symfind);
        if (kind == OBJ_MAPPED)
            c->r.arg[i + 1] = T_RVA32(t_symfind) | (uint64_t)T_RVA32(t_ideologies) << 32;
        if (kind == OBJ_FOUND) {
            c->r.arg[i + 1] = T_RVA32(t_getter) | (uint64_t)T_RVA32(t_find) << 32;
            c->r.arg[i + 2] = T_RVA32(t_symfind);
        }
    }
}
/* a deploy recipe (#1447) on the host's factory, symbol lookup and resolve slot: the layout's
 * offsets are kept, the RVAs and the slot's first 16 bytes are the host's */
static void deploy(const char *dir, const char *name, uint32_t seq, cmd_t *c) {
    objects(dir, name, seq, c);
    c->r.ctor_rva = T_RVA32(t_deploy_factory); c->r.size = 0xa8;
    const uint32_t at = c->r.argc - 3;
    c->r.arg[at] = (c->r.arg[at] & 0xffffffff00000000ull) | T_RVA32(t_resolve);
    memcpy(&c->r.arg[at + 1], (const void *)t_resolve, 8);
    memcpy(&c->r.arg[at + 2], (const char *)(const void *)t_resolve + 8, 8);
}
static void hold(const char *dir, const char *name, uint32_t seq, cmd_t *c) {
    load(dir, name, c);
    c->r.seq = seq; c->r.argc = 5;
    c->r.arg[2] = T_RVA32(t_country_of) | (c->r.arg[2] & 0xffffffff00000000ull);
    c->r.arg[3] = T_RVA32(t_module_vt) | 14ull << 32;
    c->r.arg[4] = T_RVA32(t_module_vt) | 15ull << 32;
}
static uint64_t run(t_module_t *m, int slot) {
    return ((module_t)m->vt[slot])(m, 1, 2, 3);
}
#define FIELD(off, type) (*(type *)(g_last + (off)))

int main(int argc, char **argv) {
    if (argc < 3) return 2;
    g_log = fopen(argv[2], "w");
    if (!g_log) return 2;
    g_base = (HMODULE)&__ImageBase;
    image();
    t_idler_vtable[0x88 / 8] = (void *)t_get_sink;
    void **vt = t_province_vt; memcpy(g_state + 8, &vt, sizeof vt);
    void **states = t_states; memcpy(g_state + 0x2c8, &states, sizeof states);
    int32_t count = 300; memcpy(g_state + 0x2d4, &count, sizeof count);
    t_states[282] = &t_state_282; t_upgrade[0x10] = 1;
    void *tab = t_entries; uint32_t mask = 7; memcpy(t_db + 0x48, &tab, 8);
    memcpy(t_db + 0x54, &mask, 4); t_db[0x58] = 3;
    uint32_t home = t_hash(4711u) & 7;          /* one step from home: the probe has to walk */
    t_put(home, 1, 999u, &t_updb); t_put(home + 1, 2, 4711u, &t_democratic);
    cmd_t c;

    /* 1: a spy network in a state: v4, class tests, the operatives appended, the state found */
    load(argv[1], "network.bin", &c);
    CHECK(c.wire == 4 && c.r.flags == (FLAG_FACTORY | FLAG_OBJECTS | FLAG_CLASS_TESTS)
          && c.r.ctor_rva == 0x1ac1230 && c.r.size == 0x68 && c.r.argc == 4
          && c.r.arg[1] == (1ull | 0x58ull << 8 | 282ull << 32)
          && c.r.arg[3] == (0x2c8ull | 0x2d4ull << 16));
    objects(argv[1], "network.bin", 1, &c); post_command(&c);
    CHECK(g_posts == 1 && FIELD(0x28, int32_t) == 5 && FIELD(0x3c, int32_t) == 2
          && FIELD(0x50, int32_t) == 1 && FIELD(0x54, int32_t) == 9
          && FIELD(0x58, void *) == &t_state_282 && FIELD(0x60, void *) == NULL);
    uint64_t *ops = FIELD(0x30, uint64_t *);
    CHECK(ops[0] == (4713u | 7372ull << 32) && ops[1] == (4713u | 7373ull << 32));
    /* two objects: a state and an ideology group from the map */
    objects(argv[1], "ideology.bin", 2, &c); post_command(&c);
    CHECK(g_posts == 2 && FIELD(0x58, void *) == &t_state_282 && FIELD(0x60, void *) == &t_democratic);
    /* no objects at all: a plain factory recipe with the class tests */
    load(argv[1], "counter.bin", &c);
    CHECK(c.wire == 4 && c.r.flags == (FLAG_FACTORY | FLAG_CLASS_TESTS) && c.r.argc == 0);
    /* an upgrade by the finder; an operation by its symbol and a province */
    objects(argv[1], "upgrade.bin", 4, &c); post_command(&c);
    CHECK(g_posts == 3 && FIELD(0x30, void *) == t_upgrade && FIELD(0x28, int32_t) == 5);
    objects(argv[1], "operation.bin", 5, &c); post_command(&c);
    CHECK(g_posts == 4 && FIELD(0x2c, uint32_t) == 77u && FIELD(0x50, void *) == &t_province_9904
          && FIELD(0x48, int32_t) == 5 && FIELD(0x4c, int32_t) == 9);

    /* 2: negatives, each refused by name with the factory never called */
    int made = g_factories;
    objects(argv[1], "network.bin", 6, &c); c.r.arg[1] = (c.r.arg[1] & 0xffffffff) | 300ull << 32;
    post_command(&c);                                                    /* past the states */
    objects(argv[1], "network.bin", 7, &c); c.r.arg[1] = (c.r.arg[1] & 0xffffffff) | 281ull << 32;
    post_command(&c);                                                    /* an empty place */
    objects(argv[1], "operation.bin", 8, &c);
    for (int i = 1; i < 7; i += 3) if ((c.r.arg[i] & 0xff) == OBJ_PROVINCE)
        c.r.arg[i] = (c.r.arg[i] & 0xffffffff) | 4ull << 32;
    post_command(&c);
    objects(argv[1], "ideology.bin", 9, &c); memcpy(c.r.blob + c.r.arg[0] * 8, "fascism\0", 8);
    post_command(&c);                                    /* a name the map does not hold */
    objects(argv[1], "upgrade.bin", 10, &c); memcpy(c.r.blob + c.r.arg[0] * 8, "democratic\0", 11);
    post_command(&c);                                    /* the finder's "none" object */
    objects(argv[1], "upgrade.bin", 11, &c); c.r.arg[1] &= 0xffffffff;
    post_command(&c);                                    /* a name inside the field entries */
    objects(argv[1], "upgrade.bin", 12, &c); c.r.arg[1] = (c.r.arg[1] & ~0xffff00ull) | 0x64 << 8;
    post_command(&c);                                    /* a pointer past the object */
    objects(argv[1], "upgrade.bin", 13, &c); c.r.argc = 3;
    post_command(&c);
    objects(argv[1], "upgrade.bin", 14, &c); c.r.flags &= ~FLAG_FACTORY;
    post_command(&c);
    objects(argv[1], "upgrade.bin", 15, &c); c.r.arg[1] = (c.r.arg[1] & ~0xffull) | 9;
    post_command(&c);                                    /* no such kind */
    CHECK(g_factories == made && g_posts == 4 && g_dtors == 0);

    /* 3: holds. Two countries' modules of one class; before any hold both run */
    t_module_t ger = {t_module_vt, {0}, &t_ger}, jap = {t_module_vt, {0}, &t_jap},
               orphan = {t_module_vt, {0}, NULL};
    CHECK(run(&ger, 14) == 6 && g_daily == 1);
    load(argv[1], "hold.bin", &c);
    CHECK(c.wire == 4 && c.r.flags == FLAG_HOLD && c.r.argc == 11 && c.r.arg[0] == 5
          && c.r.arg[1] == 900 && c.r.arg[2] == (0x2c0e40ull | 0x40ull << 32 | 8ull << 48)
          && c.r.arg[3] == (0x2a12a28ull | 14ull << 32));
    hold(argv[1], "hold.bin", 20, &c); post_command(&c);
    CHECK(g_holds == 2 && t_module_vt[14] != (void *)t_daily && t_module_vt[15] != (void *)t_weekly);
    run(&ger, 14); run(&ger, 15);
    CHECK(g_daily == 1 && g_weekly == 0);                       /* held */
    CHECK(run(&jap, 14) == 6 && g_daily == 2);                  /* another country runs as before */
    run(&jap, 15); run(&orphan, 14);
    CHECK(g_weekly == 1 && g_daily == 3);
    hold(argv[1], "hold.bin", 21, &c); post_command(&c);        /* renewed: nothing hooked twice */
    CHECK(g_holds == 2 && g_hold[0].orig == (module_t)t_daily);
    hold(argv[1], "release.bin", 22, &c); post_command(&c);
    run(&ger, 14); run(&ger, 15);
    CHECK(g_daily == 4 && g_weekly == 2);                       /* let go */
    hold(argv[1], "hold.bin", 23, &c); post_command(&c);
    InterlockedExchange64(&g_hold[0].until[5], (LONG64)GetTickCount64() - 1);
    run(&ger, 14);
    CHECK(g_daily == 5);                                        /* a hold ends by itself */
    /* refused: a vtable in .text, a slot that is no update, no such country, not the main thread */
    hold(argv[1], "hold.bin", 24, &c); c.r.arg[3] = T_RVA32(t_daily) | 14ull << 32; post_command(&c);
    hold(argv[1], "hold.bin", 25, &c); c.r.arg[3] = T_RVA32(t_module_vt) | 3ull << 32; post_command(&c);
    hold(argv[1], "hold.bin", 26, &c); c.r.arg[0] = 0; post_command(&c);
    hold(argv[1], "hold.bin", 27, &c); c.r.arg[3] = T_RVA32(t_module_vt) | 16ull << 32; post_command(&c);
    g_main = 0;
    hold(argv[1], "hold.bin", 28, &c); post_command(&c);
    objects(argv[1], "network.bin", 29, &c); post_command(&c);
    g_main = 1;
    CHECK(g_holds == 2 && t_module_vt[16] == NULL && g_posts == 4);

    /* 4: an advisor of the acting country, for a faction post (#1300) */
    for (int i = 0; i < 2; i++) { char *p = t_pol[i]; memcpy(t_land[i] + 0xff0, &p, 8); }
    { t_adv_t **l = t_eng_list; int32_t n = 1; memcpy(t_pol[1] + 0x40, &l, 8); memcpy(t_pol[1] + 0x4c, &n, 4); }
    memcpy(&t_canaris_theorist.slot, "theorist", 8);
    t_ger_list[0] = &t_canaris_theorist; t_ger_list[1] = NULL; t_ger_list[2] = &t_canaris;
    t_roster(t_ger_list, 3);
    load(argv[1], "advisor.bin", &c);
    CHECK(c.r.flags == (FLAG_FACTORY | FLAG_OBJECTS | FLAG_CLASS_TESTS) && c.r.argc == 4
          && c.r.arg[0] == 2 && (c.r.arg[1] & 0xffffffff) == (6u | 0x30u << 8 | 0x28u << 24)
          && c.r.arg[2] == (0x246f60ull | 0xc0b430ull << 32)
          && c.r.arg[3] == (0x1178040ull | 0xff0ull << 32 | 0x40ull << 48 | 0x80ull << 56));
    made = g_factories;
    objects(argv[1], "advisor.bin", 30, &c); post_command(&c);
    CHECK(g_posts == 5 && FIELD(0x30, void *) == &t_canaris && FIELD(0x28, int32_t) == 5
          && g_asked_tag == 5 && g_may_asked == 1);         /* its other role is passed over */
    load(argv[1], "seat.bin", &c);
    CHECK(c.r.argc == 0 && !(c.r.flags & FLAG_OBJECTS));    /* no advisor named: no lookup */
    t_roster(NULL, 0);
    objects(argv[1], "advisor.bin", 31, &c); post_command(&c);          /* an empty list */
    t_ger_list[1] = &t_canaris2; t_roster(t_ger_list, 3);
    objects(argv[1], "advisor.bin", 32, &c); post_command(&c);          /* two of that name */
    t_ger_list[1] = NULL;
    objects(argv[1], "foreign.bin", 33, &c); post_command(&c);          /* ENG's, asked by GER */
    CHECK(g_asked_tag == 5 && g_may_asked == 1);
    g_may = 0;
    objects(argv[1], "advisor.bin", 34, &c); post_command(&c);          /* the game says no */
    CHECK(g_may_asked == 2);
    g_may = 1;
    t_roster(t_ger_list, 1025);
    objects(argv[1], "advisor.bin", 35, &c); post_command(&c);          /* past the bound */
    t_roster(t_ger_list, -1);
    objects(argv[1], "advisor.bin", 36, &c); post_command(&c);
    t_roster(t_ger_list, 3);
    objects(argv[1], "advisor.bin", 37, &c); c.r.blob[4] = 77; post_command(&c);   /* no such country */
    objects(argv[1], "advisor.bin", 38, &c); memset(c.r.blob + 36, 0, 18); post_command(&c); /* no slot name */
    objects(argv[1], "advisor.bin", 39, &c);
    c.r.arg[3] = (c.r.arg[3] & 0xffffffff00000000ull) | T_RVA32(t_pol); post_command(&c); /* not code */
    CHECK(g_posts == 5 && g_factories == made + 1 && g_may_asked == 2);

    /* 5: a deploy (#1447): the resolve slot runs for it alone, after the fields and the symbol */
    CHECK(g_resolves == 0);                          /* no other recipe above called slot 8 */
    load(argv[1], "deploy.bin", &c);
    CHECK(c.wire == 4 && c.r.flags == (FLAG_FACTORY | FLAG_OBJECTS | FLAG_CLASS_TESTS | FLAG_RESOLVE)
          && c.r.ctor_rva == 0x11df0f0 && c.r.size == 0xa8 && c.r.argc == 7
          && (c.r.arg[1] & 0xffffffff) == (5u | 0xa4u << 8) && c.r.arg[2] == 0x246f60
          && c.r.arg[4] == (0x11f1370ull | 0x80ull << 32 | 0xa4ull << 48)
          && c.r.arg[5] == 0x8b4820ec83485340ull && c.r.arg[6] == 0xa60ee828c18348d9ull);
    int dtors = g_dtors;
    deploy(argv[1], "deploy.bin", 40, &c); post_command(&c);
    CHECK(g_posts == 6 && g_resolves == 1 && FIELD(0x80, void *) == &t_units[1]
          && FIELD(0xa4, uint32_t) == 901u && FIELD(0x28, int32_t) == 5
          && FIELD(0x30, int32_t) == 65 && FIELD(0x34, int32_t) == 412);
    deploy(argv[1], "deploy_other.bin", 41, &c); post_command(&c);   /* the table's first entry */
    g_resolve_null = 1;
    deploy(argv[1], "deploy.bin", 42, &c); post_command(&c);         /* nothing found */
    g_resolve_null = 0;
    CHECK(g_resolves == 3 && g_dtors == dtors + 2);
    deploy(argv[1], "deploy.bin", 43, &c); c.r.arg[5] ^= 0xff; post_command(&c);
    deploy(argv[1], "deploy.bin", 44, &c);
    c.r.arg[4] = (c.r.arg[4] & 0xffffffff00000000ull) | T_RVA32(t_slot); post_command(&c);
    deploy(argv[1], "deploy.bin", 45, &c); c.r.flags &= ~FLAG_OBJECTS; post_command(&c);
    t_units[1].valid = 0;
    deploy(argv[1], "deploy.bin", 46, &c); post_command(&c);         /* not a valid unit type */
    t_units[1].valid = 1;
    deploy(argv[1], "deploy.bin", 47, &c);                           /* a pointer past the object */
    c.r.arg[4] = (c.r.arg[4] & ~(0xffffull << 32)) | 0xa4ull << 32; post_command(&c);
    CHECK(g_posts == 6 && g_resolves == 4 && g_dtors == dtors + 6);
    fclose(g_log);
    printf("ok %d\n", g_checks);
    return 0;
}
