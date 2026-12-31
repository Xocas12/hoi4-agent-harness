/* A host for the DLL's two built commands, without a game (#502,
 * tests/test_502_event_diplomacy_commands.py): the answer to a pending event and a diplomatic
 * action. It includes llmb_cmd.c whole, so decode, post_command, build_event and build_action
 * are the shipped code, and feeds them the pipe messages cmdchannel packed from the layouts
 * into the folder given as argv[1]. The engine is a stand-in with the shapes read off hoi4.exe:
 * a game state with the pending records (0x38 bytes each: id, event, scope) and the date, the
 * lookup by id, the event command's six-argument constructor, an action's constructor and the
 * command's. The messages carry the real game's RVAs; the host checks them and puts its own in
 * their place. argv[2] is the log the acks go to. Exit 0 and "ok <n>". */
#include "llmb_cmd.c"
#include <stdlib.h>

extern char __ImageBase;
#define T_RVA32(s) ((uint32_t)((uintptr_t)&(s) - (uintptr_t)&__ImageBase))
uint8_t t_class_byte = 1;
static int g_posts, g_dtors, g_checks, g_valid = 1;
static uint32_t g_news[8]; static int g_new_n; static void *g_last_new;

/* --- the stand-in engine ------------------------------------------------------------------- */
typedef struct { void *vt; uint64_t handle; } t_event;                  /* handle at +8 */
typedef struct { void *first; int32_t country; int32_t seed[2]; } t_scope;   /* country at +8 */
typedef struct { int32_t id; int32_t pad; t_event *event; t_scope *scope; uint8_t rest[0x20]; } t_record;
_Static_assert(sizeof(t_record) == 0x38, "a pending record is 0x38 bytes");
static t_event ev_a = {NULL, 0x0000007b00000011ull}, ev_empty = {NULL, 0};
static t_scope sc_five = {NULL, 5, {1, 2}}, sc_seven = {NULL, 7, {3, 4}};
static t_record g_records[4] = {
    {191, 0, &ev_a, &sc_five, {0}},        /* country 5's, answerable */
    {192, 0, &ev_a, &sc_seven, {0}},       /* another country's */
    {193, 0, &ev_empty, &sc_five, {0}},    /* an event with no handle: the empty id */
    {194, 0, &ev_a, NULL, {0}},            /* no scope */
};
static uint8_t g_state[0x600];
void *t_game = g_state;

void *t_lookup(void *game, int32_t id) {                /* 0x1f1420's shape */
    t_record *r = *(t_record **)((char *)game + 0x560);
    int32_t n = *(int32_t *)((char *)game + 0x56c);
    for (int i = 0; i < n; i++) if (r[i].id == id) return &r[i];
    return NULL;
}
void *t_opnew(uint64_t size) {
    g_news[g_new_n++ & 7] = (uint32_t)size; return g_last_new = malloc(size);
}

static void t_dtor(void *cmd, uint32_t free_it) { (void)free_it; g_dtors++; free(cmd); }
static uint8_t t_slot(void *cmd, uint8_t unused) { (void)cmd; (void)unused; return (uint8_t)g_valid; }
static void *t_vtable[10] = {(void *)t_dtor, 0, 0, 0, 0, 0, 0, 0, 0, (void *)t_slot};

/* what the constructors were handed */
/* heap: the country came in the last block from operator_new, not off build_event's stack (#709) */
static struct { int calls; uint32_t id; void *event; int32_t tag; void *scope; uint32_t option;
                int heap; } g_ev;
void *t_event_ctor(void *obj, uint32_t id, void *event, int32_t *tag, void *scope, uint32_t option) {
    *(void ***)obj = t_vtable;
    g_ev.calls++; g_ev.id = id; g_ev.event = event; g_ev.tag = *tag; g_ev.scope = scope;
    g_ev.heap = (void *)tag == g_last_new;
    g_ev.option = option;
    return obj;
}
static int t_when_a, t_when_b;
static struct { int calls; int32_t actor, target, date; void *first, *second; void *action;
                int outer; void *owned; uint64_t id; } g_ac;
typedef struct { void *first; int32_t date; int32_t pad; void *second; } t_when;
void *t_action_ctor(void *action, int32_t *actor, int32_t *target, t_when *when, uint64_t id) {
    g_ac.id = id;
    g_ac.calls++; g_ac.actor = *actor; g_ac.target = *target; g_ac.date = when->date;
    g_ac.first = when->first; g_ac.second = when->second; g_ac.action = action;
    return action;
}
void *t_outer_ctor(void *obj, void *action) {
    *(void ***)obj = t_vtable; g_ac.outer++; g_ac.owned = action;
    *(void **)((char *)obj + 0x28) = action;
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
/* An event message with the host's functions in place of the game's. */
static void event(const char *dir, const char *name, uint32_t seq, cmd_t *c) {
    load(dir, name, c);
    c->r.seq = seq; c->r.ctor_rva = T_RVA32(t_event_ctor); c->r.arg[3] = T_RVA32(t_lookup);
}
static void action(const char *dir, const char *name, uint32_t seq, cmd_t *c) {
    load(dir, name, c);
    c->r.seq = seq; c->r.ctor_rva = T_RVA32(t_outer_ctor); c->r.arg[0] = T_RVA32(t_action_ctor);
    c->r.arg[4] = T_RVA32(t_when_a); c->r.arg[5] = T_RVA32(t_when_b);
}

int main(int argc, char **argv) {
    if (argc < 3) return 2;
    g_log = fopen(argv[2], "w");
    if (!g_log) return 2;
    g_base = (HMODULE)&__ImageBase; g_text_lo = 0; g_text_hi = 0xffffffffu;
    t_idler_vtable[0x88 / 8] = (void *)t_get_sink;
    *(t_record **)(g_state + 0x560) = g_records;
    *(int32_t *)(g_state + 0x56c) = 4;
    *(int32_t *)(g_state + 0x468) = 17001234;
    cmd_t c;

    /* 1: the message is what the layout says: v4, the game's constructor and lookup, the
     * record's and the scope's offsets */
    load(argv[1], "event.bin", &c);
    CHECK(c.wire == 4 && c.r.flags == FLAG_EVENT && c.r.ctor_rva == 0x15dcec0 && c.r.size == 0xf0
          && c.r.argc == 8 && c.r.arg[0] == 191 && c.r.arg[1] == 5 && c.r.arg[2] == 1
          && c.r.arg[3] == 0x1f1420 && c.r.arg[4] == 8 && c.r.arg[5] == 0x10 && c.r.arg[6] == 8
          && c.r.arg[7] == 8);
    /* 2: a pending event of the country asked for is built from the game's own record: the id,
     * the record's event and scope, the country, the option; then checked and posted */
    event(argv[1], "event.bin", 1, &c);
    post_command(&c);
    CHECK(g_ev.calls == 1 && g_ev.id == 191 && g_ev.event == &ev_a && g_ev.tag == 5
          && g_ev.scope == &sc_five && g_ev.option == 1 && g_posts == 1 && g_news[0] == 0xf0
          && g_news[1] == 4 && g_ev.heap);
    /* 3: negatives - each is refused by name before anything is allocated or built */
    int news = g_new_n;
    event(argv[1], "event.bin", 2, &c); c.r.arg[0] = 999;            /* no such record */
    post_command(&c);
    event(argv[1], "event.bin", 3, &c); c.r.arg[0] = 192;            /* another country's */
    post_command(&c);
    event(argv[1], "event.bin", 4, &c); c.r.arg[0] = 193;            /* the empty id */
    post_command(&c);
    event(argv[1], "event.bin", 5, &c); c.r.arg[0] = 194;            /* no scope */
    post_command(&c);
    event(argv[1], "event.bin", 6, &c); c.r.arg[1] = 0;              /* no country named */
    post_command(&c);
    event(argv[1], "event.bin", 7, &c); c.r.flags |= FLAG_ACTION;    /* both builders */
    post_command(&c);
    event(argv[1], "event.bin", 8, &c); c.wire = 3;                  /* not sent as v4 */
    post_command(&c);
    g_main = 0;                                  /* not the engine's main thread: not even read */
    event(argv[1], "event.bin", 10, &c);
    post_command(&c);
    g_main = 1;
    CHECK(g_ev.calls == 1 && g_posts == 1 && g_new_n == news && g_dtors == 0);
    /* 4: the engine's own check refuses (the option is out of range, say): destroyed, not posted */
    g_valid = 0;
    event(argv[1], "event.bin", 9, &c);
    post_command(&c);
    CHECK(g_ev.calls == 2 && g_posts == 1 && g_dtors == 1);
    g_valid = 1;

    /* 5: an action message is what the layout says */
    load(argv[1], "action.bin", &c);
    CHECK(c.wire == 4 && c.r.flags == FLAG_ACTION && c.r.ctor_rva == 0x1187440 && c.r.size == 0x30
          && c.r.argc == 7 && c.r.arg[0] == 0x1188110 && c.r.arg[1] == 120 && c.r.arg[2] == 5
          && c.r.arg[3] == 7 && c.r.arg[4] == 0x27a1440 && c.r.arg[5] == 0x27a1470
          && c.r.arg[6] == 0x468);
    /* 6: two stages - the action by its constructor with the actor, the target and the "when"
     * (the two pointers and today's date), then the command that owns it; posted. The action's
     * arguments are a third block from operator_new, not this stack (#709). */
    news = g_new_n;
    action(argv[1], "action.bin", 10, &c);
    post_command(&c);
    CHECK(g_ac.calls == 1 && g_ac.actor == 5 && g_ac.target == 7 && g_ac.date == 17001234
          && g_ac.first == (void *)&t_when_a && g_ac.second == (void *)&t_when_b
          && g_ac.outer == 1 && g_ac.owned == g_ac.action && g_posts == 2
          && g_new_n == news + 3 && g_news[(news) & 7] == 120 && g_news[(news + 1) & 7] == 0x30
          && g_news[(news + 2) & 7] == 32);        /* #709: the arguments' block, last */
    /* 7: negatives - a country to itself, no target, an action size that is no object's */
    news = g_new_n;
    action(argv[1], "action.bin", 11, &c); c.r.arg[3] = 5;
    post_command(&c);
    action(argv[1], "action.bin", 12, &c); c.r.arg[3] = 0;
    post_command(&c);
    action(argv[1], "action.bin", 13, &c); c.r.arg[1] = 8;
    post_command(&c);
    CHECK(g_ac.calls == 1 && g_ac.outer == 1 && g_posts == 2 && g_new_n == news);
    /* 8: the engine's check refuses the send (no political power, say): guard, not posted */
    g_valid = 0;
    action(argv[1], "action.bin", 14, &c);
    post_command(&c);
    CHECK(g_ac.calls == 2 && g_posts == 2 && g_dtors == 2);
    CHECK(g_ac.id == 0);        /* seven arguments: the fifth of the constructor is 0, as ever */
    g_valid = 1;
    /* 9 (#1246): eight arguments - the constructor is given the action's own id as well */
    load(argv[1], "handover.bin", &c);
    CHECK(c.wire == 4 && c.r.flags == FLAG_ACTION && c.r.argc == 8 && c.r.arg[0] == 0x1189670
          && c.r.arg[1] == 120 && c.r.arg[2] == 5 && c.r.arg[3] == 7 && c.r.arg[7] == 0x165);
    action(argv[1], "handover.bin", 15, &c);
    post_command(&c);
    CHECK(g_ac.calls == 3 && g_ac.id == 0x165 && g_ac.actor == 5 && g_ac.target == 7 && g_posts == 3);
    /* 10: the id 0 names no request, and nine arguments are not an action: nothing is built */
    news = g_new_n;
    action(argv[1], "handover.bin", 16, &c); c.r.arg[7] = 0;
    post_command(&c);
    action(argv[1], "handover.bin", 17, &c); c.r.argc = 9;
    post_command(&c);
    CHECK(g_ac.calls == 3 && g_posts == 3 && g_new_n == news);
    fclose(g_log);
    printf("ok %d\n", g_checks);
    return 0;
}
