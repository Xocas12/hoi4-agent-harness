/* A host for the DLL's template messages, without a game (#1233, tests/test_1233_template_dll.py):
 * CCreateDivisionTemplateCommand and CUpdateDivisionTemplateCommand. It includes llmb_cmd.c whole,
 * so decode, build_template, post_template and template_watch are the shipped code, and feeds them
 * the messages cmdchannel packed from the layout into the folder argv[1]. The engine is a stand-in
 * with the shapes read off hoi4.exe: countries at game+0x310, a country's templates at +0x1b8, a
 * template's data at +0x18 with its name, three grids, owner and lock. The messages carry the real
 * game's RVAs; the host checks them and puts its own in their place. argv[2] is the log. Exit 0 and
 * "ok <n>". */
#include "llmb_cmd.c"
#include <stdlib.h>

extern char __ImageBase;
#define T_RVA32(s) ((uint32_t)((uintptr_t)&(s) - (uintptr_t)&__ImageBase))
uint8_t t_class_byte = 1;
static int g_posts, g_checks, g_valid = 1, g_live, g_datas, g_recomputes;

/* --- the stand-in engine ------------------------------------------------------------------- */
static uint8_t g_state[0x600];
void *t_game = g_state;
void *t_opnew(uint64_t size) { g_live++; return malloc(size); }
static void t_free(void *p) { g_live--; free(p); }

static uint8_t t_units[5][0x20];                /* infantry, artillery_brigade, engineer, recon, at */
static const char *const T_UNIT[5] = {"infantry", "artillery_brigade", "engineer", "recon", "at_battery"};
static int t_table_object;
void *t_table = &t_table_object;
uint32_t *t_symfind(uint32_t *out, const char *name, uint32_t fallback) {
    *out = fallback;
    for (uint32_t i = 0; i < 5; i++) if (strcmp(name, T_UNIT[i]) == 0) *out = 100 + i;
    return out;
}
void *t_unit_find(void *table, uint32_t sym) {
    return table == &t_table_object && sym >= 100 && sym < 105 ? t_units[sym - 100] : NULL;
}

static void d_dtor(void *data, uint32_t free_it);
static void c_dtor(void *cmd, uint32_t free_it);
void *t_data_vtable[4] = {(void *)d_dtor};
static uint8_t t_slot(void *cmd, uint8_t unused) { (void)cmd; (void)unused; return (uint8_t)g_valid; }
void *t_vt_create[10] = {(void *)c_dtor, 0, 0, 0, 0, 0, 0, 0, 0, (void *)t_slot};
void *t_vt_update[10] = {(void *)c_dtor, 0, 0, 0, 0, 0, 0, 0, 0, (void *)t_slot};

static grid_t *grid(uint8_t *data, int k) { return (grid_t *)(data + D_GRID + k * D_GRID_STEP); }
static void set_name(uint8_t *data, const char *name) {
    uint64_t n = strlen(name), cap = n > 15 ? n : 15;
    if (n > 15) { char *p = malloc(n + 1); memcpy(p, name, n + 1); memcpy(data + D_NAME, &p, 8); }
    else { memset(data + D_NAME, 0, 16); memcpy(data + D_NAME, name, n); }
    memcpy(data + D_NAME + 0x10, &n, 8); memcpy(data + D_NAME + 0x18, &cap, 8);
}
static void drop_name(uint8_t *data) {
    uint64_t cap; memcpy(&cap, data + D_NAME + 0x18, 8);
    if (cap > 15) free(*(char **)(data + D_NAME));
}
static const uint16_t T_W[3] = {5, 1, 5}, T_H[3] = {5, 5, 1};
void *t_new(uint8_t *data, int32_t *tag) {
    void *vt = t_data_vtable; memcpy(data, &vt, 8); g_datas++;
    set_name(data, "");
    for (int k = 0; k < 3; k++) {
        grid_t *g = grid(data, k);
        g->w = T_W[k]; g->h = T_H[k]; g->cap = T_W[k] * T_H[k]; g->count = 0;
        g->cell = calloc(g->cap, sizeof(void *));
    }
    memcpy(data + D_OWNER, tag, 4);
    return data;
}
void *t_copy(uint8_t *to, const uint8_t *from) {
    memcpy(to, from, D_SIZE); g_datas++;
    uint64_t n; const char *name = data_name(from, &n);
    char keep[128]; memcpy(keep, name, n); keep[n] = 0; set_name(to, keep);
    for (int k = 0; k < 3; k++) {
        grid_t *g = grid(to, k); const uint8_t **cells = calloc(g->cap, sizeof(void *));
        memcpy(cells, g->cell, g->count * sizeof(void *)); g->cell = cells;
    }
    return to;
}
static void d_end(uint8_t *data) {
    g_datas--; drop_name(data);
    for (int k = 0; k < 3; k++) free(grid(data, k)->cell);
}
static void d_dtor(void *data, uint32_t free_it) { d_end(data); if (free_it) t_free(data); }
static const uint8_t *t_refused_unit;           /* a unit the game's setter does not take */
static void put(uint8_t *data, int k, const uint8_t *unit, uint32_t at) {
    grid_t *g = grid(data, k); int32_t i = (int32_t)(at & 0xffff) * g->h + (int32_t)(at >> 16);
    if (unit == t_refused_unit) return;
    while (g->count <= i) g->cell[g->count++] = NULL;
    g->cell[i] = unit;
}
void t_set_line(uint8_t *d, const uint8_t *u, uint32_t at, uint8_t r) { if (!r) put(d, 0, u, at); }
void t_set_support(uint8_t *d, const uint8_t *u, uint32_t at, uint8_t r) { if (!r) put(d, 1, u, at); }
void t_set_regimental(uint8_t *d, const uint8_t *u, uint32_t at, uint8_t r) { if (!r) put(d, 2, u, at); }
void t_recompute(uint8_t *data) { (void)data; g_recomputes++; }
uint8_t t_modifiable(const uint8_t *data) { return !data[D_LOCKED]; }
void *t_assign(uint8_t *string, const char *text, uint64_t n) {
    char keep[128]; memcpy(keep, text, n); keep[n] = 0;
    drop_name(string - D_NAME); set_name(string - D_NAME, keep); return string;
}
static int cells_of(const uint8_t *data, int k) {
    int n = 0; const grid_t *g = (const grid_t *)(data + D_GRID + k * D_GRID_STEP);
    for (int32_t i = 0; i < g->count; i++) n += g->cell[i] != NULL;
    return n;
}
void *t_cost(int64_t *out, const uint8_t *was, const uint8_t *now, int32_t *tag) {
    (void)tag; *out = 0;
    for (int k = 0; k < 3; k++) *out += abs(cells_of(now, k) - cells_of(was, k)) * 500000ll;
    return out;
}
void *t_ai_cost(int64_t *out, int64_t v, int32_t *tag) { (void)tag; *out = v / 2; return out; }

static uint8_t t_country[0x300], t_other[0x300], t_xp[0x40];
static void *t_countries[8];
void *t_country_of(int32_t *tag) { return *tag > 0 && *tag < 8 ? t_countries[*tag] : NULL; }
void *t_experience(int32_t *tag) { return *tag == 5 ? t_xp : NULL; }
static void xp_set(double v) { int64_t n = (int64_t)(v * 32768); memcpy(t_xp + X_ARMY, &n, 8); }

static struct { int calls; int64_t cost; int32_t tag; void *base; } g_ct;
static void *ctor(void *obj, const uint8_t *design, int64_t cost, int32_t *tag, void *base, void **vt) {
    memcpy(obj, &vt, 8); t_copy((uint8_t *)obj + 0x28, design);
    g_ct.calls++; g_ct.cost = cost; g_ct.tag = *tag; g_ct.base = base;
    return obj;
}
void *t_ctor_create(void *o, const uint8_t *d, int64_t c, int32_t *t, void *b) { return ctor(o, d, c, t, b, t_vt_create); }
void *t_ctor_update(void *o, const uint8_t *d, int64_t c, int32_t *t, void *b) { return ctor(o, d, c, t, b, t_vt_update); }
static void c_dtor(void *cmd, uint32_t free_it) { d_end((uint8_t *)cmd + 0x28); if (free_it) t_free(cmd); }

uint8_t t_wrapper(void *cmd, uint64_t unused) {
    uint8_t saved = t_class_byte; t_class_byte = 0;
    uint8_t ok = (*(valid_t **)cmd)[LLMB_VALID_VTABLE_OFFSET / 8](cmd, (uint8_t)unused);
    t_class_byte = saved;
    return ok;
}
static uint8_t g_main = 1;
uint8_t t_is_main(void) { return g_main; }
static uint8_t *g_posted;                       /* the session holds it until run_posted */
uint8_t t_post(void *sink, void *cmd, uint8_t forced) {
    (void)sink; (void)forced; g_posts++; g_posted = cmd; return 1;
}
static int t_sink_object;
static void *t_get_sink(void *idler) { (void)idler; return &t_sink_object; }
void *t_idler_vtable[0x90 / 8];
void **t_idler_object = t_idler_vtable;
void *t_idler = &t_idler_object;

/* the country's templates: {vtable, handle, data at +0x18} */
static uint8_t t_tpl[4][T_DATA + D_SIZE];
static void *t_list[8];
static int32_t t_count;
static void list_store(uint8_t *country, int32_t n) {
    garray_t a; memset(&a, 0, sizeof a); a.data = t_list; a.cap = 8; a.count = n;
    memcpy(country + C_TEMPLATES, &a, sizeof a);
}
static uint8_t *add_template(uint32_t id, const char *name) {
    uint8_t *t = t_tpl[t_count]; int32_t tag = 5; uint64_t h = 52u | (uint64_t)id << 32;
    memcpy(t + T_HANDLE, &h, 8); t_new(t + T_DATA, &tag); drop_name(t + T_DATA); set_name(t + T_DATA, name);
    t_list[t_count++] = t; list_store(t_country, t_count);
    return t + T_DATA;
}
/* what the game does with the posted command: the design lands, half the price is taken */
static void run_posted(void) {
    int edit = *(void ***)g_posted == t_vt_update;
    uint8_t *design = g_posted + 0x28;
    uint8_t *to = edit ? (uint8_t *)g_ct.base + T_DATA : add_template(90, "");
    d_end(to); t_copy(to, design);
    int64_t xp; memcpy(&xp, t_xp + X_ARMY, 8); xp -= g_ct.cost / 2 * 32768 / 100000; memcpy(t_xp + X_ARMY, &xp, 8);
    c_dtor(g_posted, 1); g_posted = NULL;
}

#define CHECK(cond) do { if (!(cond)) { printf("FAILED line %d: %s\n", __LINE__, #cond); return 1; } \
                         g_checks++; } while (0)

static void load(const char *dir, const char *name, template_msg_t *m) {
    char path[600]; uint8_t buf[2300]; cmd_t c;
    snprintf(path, sizeof path, "%s/%s", dir, name);
    FILE *fh = fopen(path, "rb");
    if (!fh) { printf("missing %s\n", path); exit(2); }
    DWORD got = (DWORD)fread(buf, 1, sizeof buf, fh); fclose(fh);
    decode(buf, got, &c);
    if (c.wire != 5 || got != sizeof *m) { printf("%s is not a v5 message\n", name); exit(2); }
    memcpy(m, buf, sizeof *m);
}
static void fn(template_msg_t *m, int i, void *at) {
    m->fn[i].rva = (uint32_t)((uintptr_t)at - (uintptr_t)&__ImageBase);
    memcpy(m->fn[i].sig, at, TPL_SIG);
}
static void host(const char *dir, const char *name, uint32_t seq, template_msg_t *m) {
    load(dir, name, m);
    m->seq = seq;
    m->command_vtable = m->flags & TPL_EDIT ? T_RVA32(t_vt_update) : T_RVA32(t_vt_create);
    m->data_vtable = T_RVA32(t_data_vtable); m->unit_table = T_RVA32(t_table);
    fn(m, TF_COPY, t_copy); fn(m, TF_NEW, t_new); fn(m, TF_SET_LINE, t_set_line);
    fn(m, TF_SET_SUPPORT, t_set_support); fn(m, TF_SET_REGIMENTAL, t_set_regimental);
    fn(m, TF_RECOMPUTE, t_recompute); fn(m, TF_MODIFIABLE, t_modifiable); fn(m, TF_UNIT_FIND, t_unit_find);
    fn(m, TF_SYMBOL, t_symfind); fn(m, TF_ASSIGN, t_assign); fn(m, TF_COST, t_cost);
    fn(m, TF_AI_COST, t_ai_cost); fn(m, TF_COUNTRY, t_country_of); fn(m, TF_EXPERIENCE, t_experience);
    fn(m, TF_CTOR, m->flags & TPL_EDIT ? (void *)t_ctor_update : (void *)t_ctor_create);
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
    garray_t cs; memset(&cs, 0, sizeof cs); cs.data = t_countries; cs.cap = cs.count = 8;
    memcpy(g_state + G_COUNTRIES, &cs, sizeof cs);
    int32_t five = 5, six = 6;
    memcpy(t_country + C_TAG, &five, 4); memcpy(t_other + C_TAG, &six, 4);
    t_countries[5] = t_country; t_countries[6] = t_other; list_store(t_other, 0);
    for (int i = 0; i < 5; i++) t_units[i][U_VALID] = 1;
    uint8_t *inf = add_template(2, "Infanterie-Division");      /* 3 infantry, an engineer, longer than 15 */
    for (uint32_t y = 0; y < 3; y++) t_set_line(inf, t_units[0], y << 16, 0);
    t_set_support(inf, t_units[2], 0, 0);
    uint8_t *locked = add_template(3, "Locked");
    t_set_line(locked, t_units[0], 0, 0); locked[D_LOCKED] = 1;
    xp_set(100);
    const int datas = g_datas;
    template_msg_t m;

    /* 1: the message is what the layout says */
    load(argv[1], "edit.bin", &m);
    CHECK(m.flags == TPL_EDIT && m.size == 648 && m.country == 5 && m.command_vtable == 0x2a33bb0
          && m.data_vtable == 0x29d8930 && m.unit_table == 0x33ede58 && m.base == (52u | 2ull << 32)
          && m.fn[TF_COPY].rva == 0x13935c0 && m.fn[TF_CTOR].rva == 0x1c353e0
          && m.fn[TF_EXPERIENCE].rva == 0xc0bb40 && m.fn[TF_COPY].sig[0] == 0x48
          && strcmp(m.was_name, "Infanterie-Division") == 0 && m.cells == 6 && m.names == 4);

    /* 2: an edit: built from a copy, the base untouched until the game runs it, one object live */
    host(argv[1], "edit.bin", 1, &m);
    post_template(&m);
    CHECK(g_posts == 1 && g_ct.calls == 1 && g_ct.cost == 1000000 && g_ct.tag == 5 && g_ct.base == t_tpl[0]
          && *(void ***)g_posted == t_vt_update && cells_of(inf, 0) == 3 && g_live == 1
          && g_datas == datas + 1 && g_recomputes == 1);
    CHECK(grid(g_posted + 0x28, 0)->cell[1 * 5 + 0] == t_units[1]
          && grid(g_posted + 0x28, 1)->cell[0] == t_units[2] && grid(g_posted + 0x28, 2)->cell[0] == t_units[4]);
    template_watch();                                   /* not run yet: nothing said */
    CHECK(g_tw.on == 1);
    host(argv[1], "create.bin", 2, &m); post_template(&m);      /* one at a time */
    CHECK(g_posts == 1);
    run_posted(); template_watch();
    CHECK(g_tw.on == 0 && cells_of(inf, 0) == 4 && g_live == 0 && g_datas == datas);

    /* 3: from nothing, and a renamed copy of a template */
    xp_set(100);
    host(argv[1], "create.bin", 3, &m); post_template(&m);
    CHECK(g_posts == 2 && *(void ***)g_posted == t_vt_create && g_ct.base == NULL && g_live == 1
          && g_ct.cost == 1500000 && cells_of(g_posted + 0x28, 0) == 3);
    run_posted(); template_watch();
    CHECK(g_tw.on == 0 && t_count == 3 && g_live == 0);
    host(argv[1], "edit.bin", 4, &m); post_template(&m);        /* the save is behind: it was changed */
    CHECK(g_posts == 2);
    host(argv[1], "copy.bin", 5, &m); post_template(&m);
    uint64_t n; const char *name = data_name(g_posted + 0x28, &n);
    CHECK(g_posts == 3 && g_ct.base == t_tpl[2] && n == 4 && memcmp(name, "Copy", 4) == 0
          && !(g_posted + 0x28)[D_LOCKED] && g_ct.cost == 0);
    c_dtor(g_posted, 1);                                /* the game dropped it: said after the wait */
    g_tw.since -= TPL_WAIT_MS + 1; template_watch();
    CHECK(g_tw.on == 0 && g_live == 0);

    /* 4: refusals: nothing posted, nothing left alive */
    const int live = g_live, all = g_datas, calls = g_ct.calls;
    host(argv[1], "locked.bin", 6, &m); post_template(&m);
    xp_set(9.99);
    host(argv[1], "copy.bin", 7, &m);                   /* 2 more infantry: 10 points */
    m.cell[3] = (tpl_cell_t){0, 1, 0, 0, 1}; m.cell[4] = (tpl_cell_t){0, 1, 1, 0, 1}; m.cells = 5;
    post_template(&m);
    xp_set(100);
    host(argv[1], "copy.bin", 8, &m); m.cell[3] = (tpl_cell_t){0, 5, 0, 0, 1}; m.cells = 4; post_template(&m);
    host(argv[1], "copy.bin", 9, &m); m.base = 52u | 77ull << 32; post_template(&m);
    host(argv[1], "copy.bin", 10, &m); m.country = 6; post_template(&m);
    host(argv[1], "copy.bin", 11, &m); m.fn[TF_COPY].sig[0] ^= 1; post_template(&m);
    host(argv[1], "copy.bin", 12, &m); m.text[0] = 'X'; post_template(&m);
    host(argv[1], "copy.bin", 13, &m); m.cell[1] = m.cell[0]; post_template(&m);
    host(argv[1], "copy.bin", 14, &m); m.cell[0].grid = 3; post_template(&m);
    host(argv[1], "copy.bin", 15, &m); m.flags = 2; post_template(&m);
    host(argv[1], "copy.bin", 16, &m); m.text_len = 4000; post_template(&m);
    host(argv[1], "copy.bin", 17, &m); m.flags = TPL_EDIT; memcpy(m.now_name, m.was_name, TPL_NAME);
    post_template(&m);
    t_refused_unit = t_units[0];
    host(argv[1], "copy.bin", 18, &m); m.cell[3] = (tpl_cell_t){0, 1, 0, 0, 1}; m.cells = 4; post_template(&m);
    t_refused_unit = NULL;
    g_main = 0; host(argv[1], "copy.bin", 19, &m); post_template(&m); g_main = 1;
    host(argv[1], "copy.bin", 20, &m); m.country = 7; post_template(&m);
    host(argv[1], "copy.bin", 21, &m); m.unit_table = T_RVA32(t_symfind) & ~7u; post_template(&m);
    CHECK(g_posts == 3 && g_ct.calls == calls && g_live == live && g_datas == all && g_tw.on == 0);

    /* 5: the constructor's object is another command's: not posted (left alone, one object) */
    host(argv[1], "copy.bin", 22, &m); m.command_vtable = T_RVA32(t_vt_update); post_template(&m);
    CHECK(g_posts == 3 && g_live == live + 1);
    g_live = live; g_datas = all;

    /* 6: the engine's own check refuses: destroyed, not watched */
    g_valid = 0;
    host(argv[1], "copy.bin", 23, &m); post_template(&m);
    CHECK(g_posts == 3 && g_live == live && g_datas == all && g_tw.on == 0);
    fclose(g_log);
    printf("ok %d\n", g_checks);
    return 0;
}
