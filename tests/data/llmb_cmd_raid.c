/* A host for the DLL's raid mode, without a game (#1022, tests/test_1022_raid_commands.py):
 * CCreateRaidCommand. It includes llmb_cmd.c whole, so decode, post_command, build_raid and
 * province_of are the shipped code, and feeds them the pipe messages cmdchannel packed from the
 * layout into the folder given as argv[1]. The engine is a stand-in with the shapes read off
 * hoi4.exe: the symbol lookup that adds nothing, the raid type table and its lookup (table,
 * symbol), the building descriptor's constructor and resolver, the province getter object at
 * game+8 (two vtable slots), the state array at game+0x2c8 counted at game+0x2d4, and the
 * constructor, which records what it was handed. The messages carry the real game's RVAs; the
 * host checks them and puts its own in their place. argv[2] is the log the acks go to. Exit 0
 * and "ok <n>". */
#include "llmb_cmd.c"
#include <stdlib.h>

extern char __ImageBase;
#define T_RVA32(s) ((uint32_t)((uintptr_t)&(s) - (uintptr_t)&__ImageBase))
uint8_t t_class_byte = 1;
static int g_posts, g_dtors, g_checks, g_valid = 1;
static int g_new_n;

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
    return sym == 11u ? (void *)&t_nuclear : sym == 12u ? (void *)&t_facility : NULL;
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
/* A message with the host's functions and globals in place of the game's. */
static void raid(const char *dir, const char *name, uint32_t seq, cmd_t *c) {
    load(dir, name, c);
    c->r.seq = seq; c->r.ctor_rva = T_RVA32(t_ctor);
    c->r.arg[8] = T_RVA32(t_symfind) | (uint64_t)T_RVA32(t_types) << 32;
    c->r.arg[9] = T_RVA32(t_type_lookup) | (uint64_t)T_RVA32(t_building_init) << 32;
    c->r.arg[10] = T_RVA32(t_building_resolve) | (c->r.arg[10] & 0xffffffff00000000ull);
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
    cmd_t c;

    /* 1: the messages are what the layout says: v4, the game's constructor and size, the
     * game's RVAs and offsets, the names in the blob */
    load(argv[1], "nuke.bin", &c);
    CHECK(c.wire == 4 && c.r.flags == FLAG_RAID && c.r.ctor_rva == 0x1bccbf0 && c.r.size == 0xb0
          && c.r.argc == 12 && c.r.arg[0] == 5 && (c.r.arg[1] & 0xffff) == 0x0000
          && ((c.r.arg[1] >> 16) & 0xff) == 1 && (c.r.arg[1] >> 32) == 5 && c.r.arg[2] == 9904
          && c.r.arg[3] == 11751 && c.r.arg[6] == (69u | 864ull << 32) && c.r.arg[5] == 0
          && c.r.arg[8] == (0x246f60u | 0x33eddc8ull << 32)
          && c.r.arg[9] == (0xaf2520u | 0x1463d70ull << 32)
          && c.r.arg[10] == (0x1463e70u | 0x2c8ull << 32 | 0x2d4ull << 48)
          && c.r.arg[11] == (1u | 0u << 8) && strcmp((const char *)c.r.blob, "nuclear_strike") == 0
          && c.r.blob[15] == 0 && c.r.blob[16] == 0);

    /* 2: built by the constructor with the objects found: a nuclear strike on a province from
     * an air base (the province getter's target slot for the target, its source slot for the
     * source), one air wing, the AI's risk level */
    raid(argv[1], "nuke.bin", 1, &c);
    post_command(&c);
    CHECK(g_ct.calls == 1 && g_posts == 1 && g_ct.country == 5 && g_ct.type == &t_nuclear
          && g_ct.target.province == &t_province_9904 && !g_ct.target.building
          && !g_ct.target.state && g_ct.source.type == 0 && g_ct.source.set == 1
          && g_ct.source.province == &t_province_11751 && g_ct.source.tag == 5
          && g_ct.source.building.vtable == &t_desc_vtable && g_ct.source.building.location == -1
          && g_ct.unit.air_wing == (69u | 864ull << 32) && g_ct.unit.army == 0
          && g_ct.risk == 1 && g_ct.autol == 0);
    /* a building target (template and province) from an air base */
    raid(argv[1], "facility.bin", 2, &c);
    post_command(&c);
    CHECK(g_ct.calls == 2 && g_posts == 2 && g_ct.type == &t_facility
          && g_ct.target.building == &t_facility_13070 && !g_ct.target.province);
    /* a state target from a carrier (the ship's handle, no province) */
    raid(argv[1], "carrier.bin", 3, &c);
    post_command(&c);
    CHECK(g_ct.calls == 3 && g_ct.target.state == &t_state_126 && g_ct.source.type == 3
          && g_ct.source.ship == (51u | 2657ull << 32) && !g_ct.source.province);
    /* a building source (supply node), an army, auto launch, an ally's tag */
    raid(argv[1], "land.bin", 4, &c);
    post_command(&c);
    CHECK(g_ct.calls == 4 && g_ct.source.type == 5 && g_ct.source.building.location == 4174
          && g_ct.source.building.template_sym == 22u && g_ct.source.building.tag == 7
          && g_ct.source.tag == 7 && g_ct.unit.army == (4713u | 56764ull << 32)
          && g_ct.autol == 1 && g_ct.target.province == &t_province_9904);

    /* 3: negatives - each refused by name, nothing allocated or built */
    int news = g_new_n, calls = g_ct.calls;
    raid(argv[1], "nuke.bin", 5, &c); memcpy(c.r.blob, "nuclear_nope\0\0\0", 15);  /* no type */
    post_command(&c);
    raid(argv[1], "nuke.bin", 6, &c); c.r.arg[2] = 4;                   /* no such province */
    post_command(&c);
    raid(argv[1], "nuke.bin", 7, &c); c.r.arg[3] = 5;                   /* no source province */
    post_command(&c);
    raid(argv[1], "facility.bin", 8, &c); c.r.arg[2] = 13071;           /* no such building */
    post_command(&c);
    raid(argv[1], "carrier.bin", 9, &c); c.r.arg[2] = 200;              /* past the states */
    post_command(&c);
    raid(argv[1], "carrier.bin", 10, &c); c.r.arg[4] = 0;               /* a carrier, no ship */
    post_command(&c);
    raid(argv[1], "nuke.bin", 11, &c); c.r.arg[3] = 0;                  /* an air base, no province */
    post_command(&c);
    raid(argv[1], "nuke.bin", 12, &c); c.r.arg[5] = 1 | 2ull << 32;     /* two units */
    post_command(&c);
    raid(argv[1], "nuke.bin", 13, &c); c.r.arg[1] |= 6u << 8;           /* no such source kind */
    post_command(&c);
    raid(argv[1], "nuke.bin", 14, &c); c.r.argc = 11;                   /* the wrong count */
    post_command(&c);
    raid(argv[1], "nuke.bin", 15, &c); c.r.arg[8] = T_RVA32(t_symfind) | (uint64_t)T_RVA32(t_symfind) << 32;
    post_command(&c);                                                   /* a table in .text */
    raid(argv[1], "facility.bin", 16, &c); memset(c.r.blob + 16, 0, 20); /* building, no template */
    post_command(&c);
    raid(argv[1], "nuke.bin", 17, &c); c.r.flags |= FLAG_NAMED;         /* two builders */
    post_command(&c);
    raid(argv[1], "nuke.bin", 18, &c); c.wire = 3;                      /* not sent as v4 */
    post_command(&c);
    int syms = g_sym_calls;
    g_main = 0;                                  /* not the engine's main thread: nothing read */
    raid(argv[1], "nuke.bin", 19, &c);
    post_command(&c);
    g_main = 1;
    CHECK(g_ct.calls == calls && g_posts == 4 && g_new_n == news && g_dtors == 0
          && g_sym_calls == syms);

    /* 4: the engine's own check refuses (no command power, say): destroyed, not posted */
    g_valid = 0;
    raid(argv[1], "nuke.bin", 20, &c);
    post_command(&c);
    CHECK(g_ct.calls == calls + 1 && g_posts == 4 && g_dtors == 1);
    fclose(g_log);
    printf("ok %d\n", g_checks);
    return 0;
}
