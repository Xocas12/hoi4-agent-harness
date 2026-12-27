/* A host for the DLL's research recipe, without a game (#1089, tests/test_1089_set_research.py):
 * CSetResearchCommand, a named recipe of shape 2 whose technology is found by a finder that takes
 * the game's own string object and answers an unknown name with a null object. The stand-in engine
 * and its checks are llmb_cmd_named.c's; argv as there. Exit 0 and "ok <n>". */
#define main named_main
#include "llmb_cmd_named.c"
#undef main

/* a technology as the finder gives it: the valid byte at +0x40 */
static uint8_t t_null_tech[0x80], t_short_tech[0x80], t_long_tech[0x80];
static int t_tech_db_object, g_finds;
void *t_tech_db(void) { return &t_tech_db_object; }
/* b22720(db, std::string const&): the text inside the object up to 15 bytes, else pointed to */
typedef struct { union { char text[16]; const char *ptr; } u; uint64_t size, capacity; } t_string;
void *t_tech_find(void *db, const t_string *name) {
    g_finds++;
    const char *text = name->capacity > 15 ? name->u.ptr : name->u.text;
    if (db != &t_tech_db_object || name->size > name->capacity || strlen(text) != name->size)
        return NULL;
    return strcmp(text, "armor_tech_2") == 0 ? t_short_tech
         : strcmp(text, "improved_infantry_weapons_2") == 0 ? t_long_tech : t_null_tech;
}

static struct { int calls; int32_t tag; void *tech; int32_t slot; uint8_t xp, bonus, quiet; } g_r;
void *t_ctor_research(void *obj, int32_t *tag, void *tech, int32_t slot, uint8_t xp, uint8_t bonus,
                      uint8_t quiet) {
    *(void ***)obj = t_vtable;
    g_r.calls++; g_r.tag = *tag; g_r.tech = tech; g_r.slot = slot;
    g_r.xp = xp; g_r.bonus = bonus; g_r.quiet = quiet;
    return obj;
}
static void research(const char *dir, const char *file, uint32_t seq, cmd_t *c) {
    load(dir, file, c);
    c->r.seq = seq; c->r.ctor_rva = T_RVA32(t_ctor_research);
    c->r.arg[4] = T_RVA32(t_tech_db); c->r.arg[5] = T_RVA32(t_tech_find);
}

int main(int argc, char **argv) {
    if (argc < 3) return 2;
    g_log = fopen(argv[2], "w");
    if (!g_log) return 2;
    g_base = (HMODULE)&__ImageBase;
    image();
    t_idler_vtable[0x88 / 8] = (void *)t_get_sink;
    t_short_tech[0x40] = t_long_tech[0x40] = 1;
    cmd_t c;

    /* 1: the message is what the layout says */
    load(argv[1], "short.bin", &c);
    CHECK(c.wire == 4 && c.r.flags == FLAG_NAMED && c.r.ctor_rva == 0x11d7ee0 && c.r.size == 0x40
          && c.r.arg[0] == 5 && c.r.arg[1] == 2 && c.r.arg[2] == 3 && c.r.arg[3] == 0x4003
          && c.r.arg[4] == 0x33bf40 && c.r.arg[5] == 0xb22720 && c.r.arg[6] == 6);

    /* 2: built with the technology, the slot and each flag in its place; a name inside the
     * string object and one it points to */
    research(argv[1], "short.bin", 1, &c);
    post_command(&c);
    CHECK(g_r.calls == 1 && g_r.tag == 5 && g_r.tech == t_short_tech && g_r.slot == 3
          && g_r.xp == 0 && g_r.bonus == 1 && g_r.quiet == 1 && g_posts == 1);
    research(argv[1], "long.bin", 2, &c);
    post_command(&c);
    CHECK(g_r.calls == 2 && g_r.tech == t_long_tech && g_r.slot == 0 && g_r.bonus == 0
          && g_r.quiet == 1 && g_posts == 2);

    /* 3: the null technology (which would empty the slot) and bad recipes: nothing is built */
    int news = g_new_n;
    research(argv[1], "short.bin", 3, &c); memcpy(c.r.blob, "armor_tech_9", 12);
    post_command(&c);
    CHECK(g_finds == 3);
    research(argv[1], "short.bin", 4, &c); c.r.arg[3] = 3;               /* no valid byte named */
    post_command(&c);
    research(argv[1], "short.bin", 5, &c); c.r.arg[6] = 8;               /* a fourth flag */
    post_command(&c);
    research(argv[1], "short.bin", 6, &c); c.r.arg[1] = 3;               /* no such shape */
    post_command(&c);
    CHECK(g_r.calls == 2 && g_posts == 2 && g_new_n == news && g_finds == 3);

    /* 4: the engine's own check refuses: destroyed, not posted */
    g_valid = 0;
    research(argv[1], "short.bin", 7, &c);
    post_command(&c);
    CHECK(g_r.calls == 3 && g_posts == 2 && g_dtors == 1);
    fclose(g_log);
    printf("ok %d\n", g_checks);
    return 0;
}
