/* A host for the DLL's by-name mode, without a game (#725,
 * tests/test_725_focus_doctrine_commands.py): CSetNationalFocusCommand,
 * CUnlockGrandDoctrineCommand and CUnlockSubDoctrineCommand. It includes llmb_cmd.c whole, so
 * decode, post_command, build_named and find_named are the shipped code, and feeds them the pipe
 * messages cmdchannel packed from the layouts into the folder given as argv[1]. The engine is a
 * stand-in with the shapes read off hoi4.exe: the focus database's getter and find-by-name, the
 * symbol lookup that adds nothing, two doctrine databases (maps keyed by symbol: table +0x38,
 * mask +0x44, longest probe +0x48, 24-byte entries) held by globals, and the three
 * constructors. The messages carry the real game's RVAs; the host checks them and puts its own
 * in their place. argv[2] is the log the acks go to. Exit 0 and "ok <n>". */
#include "llmb_cmd.c"
#include <stddef.h>
#include <stdlib.h>

extern char __ImageBase;
#define T_RVA32(s) ((uint32_t)((uintptr_t)&(s) - (uintptr_t)&__ImageBase))
uint8_t t_class_byte = 1;
static int g_posts, g_dtors, g_checks, g_valid = 1;
static uint32_t g_news[8]; static int g_new_n; static void *g_last_new;

/* --- the stand-in engine ------------------------------------------------------------------- */
static uint8_t g_state[0x600];
void *t_game = g_state;
void *t_opnew(uint64_t size) {
    g_news[g_new_n++ & 7] = (uint32_t)size; return g_last_new = malloc(size);
}

static void t_dtor(void *cmd, uint32_t free_it) { (void)free_it; g_dtors++; free(cmd); }
static uint8_t t_slot(void *cmd, uint8_t unused) { (void)cmd; (void)unused; return (uint8_t)g_valid; }
static void *t_vtable[10] = {(void *)t_dtor, 0, 0, 0, 0, 0, 0, 0, 0, (void *)t_slot};

/* the focus database: 247a90 (no arguments) and 2eb610(db, name) */
static int t_focus_db_object, t_focus_rhineland;
static int g_db_null;
void *t_focus_db(void) { return g_db_null ? NULL : &t_focus_db_object; }
void *t_focus_find(void *db, const char *name) {
    if (db != &t_focus_db_object) return NULL;
    return strcmp(name, "GER_rhineland") == 0 ? &t_focus_rhineland : NULL;
}

/* 246f60(&out, name, fallback): the symbol, or the fallback for a name it does not know */
static int g_sym_calls;
uint32_t *t_symfind(uint32_t *out, const char *name, uint32_t fallback) {
    g_sym_calls++;
    *out = strcmp(name, "new_mobile_warfare") == 0 ? 101u
         : strcmp(name, "mobile_infantry") == 0 ? 202u
         : strcmp(name, "land") == 0 ? 303u
         : strcmp(name, "naval") == 0 ? 304u : fallback;
    return out;
}

/* a doctrine database: a map keyed by symbol, laid out as the doctrine Reads read it */
typedef struct { uint32_t pad; uint8_t dist; uint8_t pad2[3]; uint32_t key; uint32_t pad3;
                 void *value; } t_entry;
_Static_assert(sizeof(t_entry) == 0x18, "an entry is 24 bytes");
typedef struct { uint8_t head[0x38]; t_entry *table; uint32_t pad; uint32_t mask;
                 uint8_t longest; } t_db;
_Static_assert(offsetof(t_db, table) == 0x38 && offsetof(t_db, mask) == 0x44
               && offsetof(t_db, longest) == 0x48, "the map's fields");
static t_entry t_grand_table[16 + 4], t_sub_table[16 + 4], t_folder_table[16 + 4];
static t_db t_grands = {{0}, t_grand_table, 0, 15, 2}, t_subs = {{0}, t_sub_table, 0, 15, 2},
            t_folders = {{0}, t_folder_table, 0, 15, 2};
t_db *t_grand_db = &t_grands, *t_sub_db = &t_subs, *t_folder_db = &t_folders;
static int t_mobile_warfare, t_mobile_infantry, t_land, t_naval;
static void put(t_db *db, uint32_t sym, void *value, int shift) {
    uint32_t h = ((sym >> 16) ^ sym) * 0x45d9f3bu;
    h = ((h >> 16) ^ h) * 0x45d9f3bu;
    h = ((h >> 16) ^ h) & db->mask;
    t_entry *e = &db->table[h + shift];          /* shift: a second probe, as a collision puts it */
    e->dist = (uint8_t)(1 + shift); e->key = sym; e->value = value;
    if (shift) { db->table[h].dist = 1; db->table[h].key = 999u; db->table[h].value = NULL; }
}

/* heap: the country came in the last block from operator_new, not off build_named's stack (#709) */
static struct { int calls; int32_t tag; void *first; void *second; uint32_t track; int heap; } g_ct;
void *t_ctor2(void *obj, int32_t *tag, void *first) {            /* focus, grand doctrine */
    *(void ***)obj = t_vtable;
    g_ct.calls++; g_ct.tag = *tag; g_ct.heap = (void *)tag == g_last_new; g_ct.first = first; g_ct.second = NULL; g_ct.track = 0;
    return obj;
}
void *t_ctor_sub(void *obj, int32_t *tag, uint32_t track, void *sub, void *folder) {
    *(void ***)obj = t_vtable;
    g_ct.calls++; g_ct.tag = *tag; g_ct.heap = (void *)tag == g_last_new; g_ct.track = track; g_ct.first = sub; g_ct.second = folder;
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
/* The messages with the host's functions and globals in place of the game's. */
static void focus(const char *dir, uint32_t seq, cmd_t *c) {
    load(dir, "focus.bin", c);
    c->r.seq = seq; c->r.ctor_rva = T_RVA32(t_ctor2);
    c->r.arg[4] = T_RVA32(t_focus_db); c->r.arg[5] = T_RVA32(t_focus_find);
}
static void grand(const char *dir, uint32_t seq, cmd_t *c) {
    load(dir, "grand.bin", c);
    c->r.seq = seq; c->r.ctor_rva = T_RVA32(t_ctor2);
    c->r.arg[4] = T_RVA32(t_symfind); c->r.arg[5] = T_RVA32(t_grand_db);
}
static void sub(const char *dir, uint32_t seq, cmd_t *c) {
    load(dir, "sub.bin", c);
    c->r.seq = seq; c->r.ctor_rva = T_RVA32(t_ctor_sub);
    c->r.arg[4] = T_RVA32(t_symfind); c->r.arg[5] = T_RVA32(t_sub_db);
    c->r.arg[7] = T_RVA32(t_symfind); c->r.arg[8] = T_RVA32(t_folder_db);
}
/* the host's own image: .text where the functions are, the size past the data */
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
    put(&t_grands, 101u, &t_mobile_warfare, 1);        /* behind a collision: the probe walks */
    put(&t_subs, 202u, &t_mobile_infantry, 0);
    put(&t_folders, 303u, &t_land, 0);
    put(&t_folders, 304u, &t_naval, 0);
    cmd_t c;

    /* 1: the messages are what the layouts say: v4, the game's constructors, how each object
     * is found (the finder's getter and find; the symbol lookup and the database's global), the
     * names in the blob */
    load(argv[1], "focus.bin", &c);
    CHECK(c.wire == 4 && c.r.flags == FLAG_NAMED && c.r.ctor_rva == 0x11d7320 && c.r.size == 0x38
          && c.r.argc == 9 && c.r.arg[0] == 5 && c.r.arg[1] == 0 && c.r.arg[3] == 1
          && c.r.arg[4] == 0x247a90 && c.r.arg[5] == 0x2eb610 && c.r.arg[6] == 0
          && strcmp((const char *)c.r.blob, "GER_rhineland") == 0);
    load(argv[1], "grand.bin", &c);
    CHECK(c.r.ctor_rva == 0x1b18290 && c.r.size == 0x38 && c.r.arg[1] == 0 && c.r.arg[3] == 2
          && c.r.arg[4] == 0x246f60 && c.r.arg[5] == 0x33edc68
          && strcmp((const char *)c.r.blob, "new_mobile_warfare") == 0);
    load(argv[1], "sub.bin", &c);
    CHECK(c.r.ctor_rva == 0x1b182d0 && c.r.size == 0x40 && c.r.arg[1] == 1 && c.r.arg[2] == 2
          && c.r.arg[3] == 2 && c.r.arg[5] == 0x33edc70 && c.r.arg[6] == 2
          && c.r.arg[8] == 0x33edc60 && strcmp((const char *)c.r.blob, "mobile_infantry") == 0
          && strcmp((const char *)c.r.blob + 16, "land") == 0);

    /* 2: each is built by its constructor with the country by reference and the objects the
     * names find, then checked and posted */
    focus(argv[1], 1, &c);
    post_command(&c);
    CHECK(g_ct.calls == 1 && g_ct.tag == 5 && g_ct.first == &t_focus_rhineland && g_posts == 1
          && g_news[0] == 0x38 && g_news[1] == 4 && g_ct.heap);
    grand(argv[1], 2, &c);
    post_command(&c);
    CHECK(g_ct.calls == 2 && g_ct.tag == 5 && g_ct.first == &t_mobile_warfare && g_posts == 2
          && g_ct.heap);
    sub(argv[1], 3, &c);
    post_command(&c);
    CHECK(g_ct.calls == 3 && g_ct.tag == 5 && g_ct.track == 2 && g_ct.first == &t_mobile_infantry
          && g_ct.second == &t_land && g_posts == 3 && g_news[4] == 0x40 && g_news[5] == 4
          && g_ct.heap);

    /* 3: negatives - each is refused by name before anything is allocated or built */
    int news = g_new_n, calls = g_ct.calls;
    focus(argv[1], 4, &c); memcpy(c.r.blob, "GER_nope\0", 9);            /* no such focus */
    post_command(&c);
    grand(argv[1], 5, &c); memcpy(c.r.blob, "grand_nope\0", 11);         /* no such symbol */
    post_command(&c);
    sub(argv[1], 6, &c); memcpy(c.r.blob + 16, "air\0", 4);              /* no such folder */
    post_command(&c);
    sub(argv[1], 7, &c); memcpy(c.r.blob + 16, "naval", 5);              /* a symbol, wrong map */
    c.r.arg[8] = T_RVA32(t_sub_db);
    post_command(&c);
    grand(argv[1], 8, &c); c.r.arg[5] = T_RVA32(t_symfind);              /* a "global" in .text */
    post_command(&c);
    grand(argv[1], 9, &c); c.r.arg[5] = g_image_size;                    /* past the image */
    post_command(&c);
    focus(argv[1], 10, &c); g_db_null = 1;                               /* no database yet */
    post_command(&c);
    g_db_null = 0;
    sub(argv[1], 11, &c); memset(c.r.blob + 15, 0, 20);                  /* one name only */
    post_command(&c);
    focus(argv[1], 12, &c); c.r.argc = 8;                                /* the wrong count */
    post_command(&c);
    focus(argv[1], 13, &c); c.r.arg[0] = 0;                              /* no country */
    post_command(&c);
    focus(argv[1], 14, &c); c.r.flags |= FLAG_EVENT;                     /* two builders */
    post_command(&c);
    focus(argv[1], 15, &c); c.wire = 3;                                  /* not sent as v4 */
    post_command(&c);
    int syms = g_sym_calls;
    g_main = 0;                                  /* not the engine's main thread: nothing read */
    grand(argv[1], 16, &c);
    post_command(&c);
    g_main = 1;
    CHECK(g_ct.calls == calls && g_posts == 3 && g_new_n == news && g_dtors == 0
          && g_sym_calls == syms);

    /* 4: the engine's own check refuses (no experience, say): destroyed, not posted */
    g_valid = 0;
    sub(argv[1], 17, &c);
    post_command(&c);
    CHECK(g_ct.calls == calls + 1 && g_posts == 3 && g_dtors == 1);
    fclose(g_log);
    printf("ok %d\n", g_checks);
    return 0;
}
