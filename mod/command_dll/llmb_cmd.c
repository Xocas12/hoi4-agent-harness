/* llmb_cmd.dll - the command channel (docs/llm-control-design.md, #479).
 *
 * Loaded into a running hoi4.exe from a folder OUTSIDE the install (never the game folder). It
 * does nothing until a message arrives on its pipe, and nothing at all if the image it was built
 * for does not match the one it is loaded into. Its one job: on the game's own render thread,
 * build a CCommand from a recipe and hand it to the session's post function - exactly what the UI
 * does - so the order is charged and validated by the engine, with no console, click or keypress.
 *
 * It verifies, at load, every address and byte signature in signatures.h (generated from the
 * executable by hoi4_harness.cmdmap, read-only). On ANY mismatch it writes the reason to its log
 * and never touches the game. The person is playing another country; this is single-player only.
 *
 * What the rig showed (P2, 1.20.2.1): every command constructor takes the sending user's name as a
 * `const std::string &` (CPauseGame copies it into its own fields at +0x28), and the UI posts
 * with `session_post(sink, command, false)` where sink = (*singleton)->vtbl[sink_off](). The
 * generic AI wrapper is NOT used: it dereferences a posting-country reference the DLL does not
 * have. A recipe therefore says, per argument, whether it is an immediate value, the local user's
 * name, or a pointer into the recipe's own blob (a small struct the constructor reads by reference:
 * a production line, or a division, whose {type, id} the unit commands read at +0x18).
 *
 * Before posting, the DLL asks the command itself whether it is valid, e.g. "the production line
 * exists and amount >= -1". A command that says no is destroyed, not posted, and acked
 * `posted=0|guard=1`: the engine refused it, not the harness. (Posted anyway, such a command is
 * dropped by the session too.)
 *
 * How it asks (#542). The engine validates a command it is about to execute through a wrapper
 * (LLMB_VALIDATE_RVA) that clears one global byte around the call of the validity slot and puts
 * it back: with the byte clear, a typed handle test casts the object to its class; with it set,
 * as it is at rest, the test is only "the handle resolves". The DLL goes through that wrapper, so
 * a handle of the wrong class (an army where a theatre is wanted, the crash of #537) is refused
 * like one that resolves to nothing. The byte is a plain global and every engine caller of the
 * wrapper whose owner was found runs on the main thread (single-player), so the DLL takes the
 * wrapper only when the engine's own
 * "is this the main thread" says yes for the thread Present is on: then the two cannot
 * interleave. On any other thread, or when the shapes were not found at build time, it calls the
 * slot directly, as the AI's wrapper does and as it did before. Every ack names the path taken
 * (`check=wrapper` or `check=raw`) and the byte after it (`lax=1` at rest). A state read (flags
 * bit 4) posts nothing and names the path a post would take on this thread now: that ack, not
 * the "validation wrapper" line at load (which only says the wrapper is compiled in), is what
 * tells a caller the class tests are on.
 *
 * Factory mode (flags bit 1): every command class has a zero-argument factory the network layer
 * uses to make an empty object before reading its fields. ctor_rva then names that factory, and the
 * blob holds up to eight field writes (uint16 offset, uint8 width 1/2/4, pad, uint32 value) - the
 * same fields a received command would carry. This reaches commands whose constructor takes more
 * than four arguments or live objects (CSelectEventOptionCommand, CPassPeaceConferenceCommand).
 *
 * The clock (#481). Every ack ends with `paused=0/1|speed=0..4`: the game's own "is it paused"
 * getter (the one CPauseGame's Execute asks) and the speed the game state keeps, both of which the
 * person's screen shows. Flags bit 2 / bit 3 post a command only if the game is paused / is
 * running, decided on the render thread at the moment of the post, so "unpause" (CPauseGame is a
 * toggle) cannot pause a game somebody else just resumed. Flags bit 4 posts nothing and only
 * reports the state. -1 means the image's clock shapes were not found at build time.
 *
 * Recipe v3 (#528) adds appends to the command's own arrays (the divisions of an order, the
 * provinces of a path), through the array's allocator as the game's code does it.
 */
#include <windows.h>
#include <d3d11.h>
#include <dxgi.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <tlhelp32.h>
#include "signatures.h"

/* --- the game functions we call, by the ABI read off the executable ---------------------------- */
typedef void *(*opnew_t)(uint64_t size);                         /* rcx=size -> ptr               */
typedef void *(*get_sink_t)(void *singleton);                    /* (*singleton)->vtbl[off]()      */
typedef uint8_t (*session_post_t)(void *sink, void *cmd, uint8_t forced);
typedef void *(*local_user_t)(void *game);                       /* -> user record; name at +0x40 */
typedef uint8_t (*valid_t)(void *cmd, void *reason);            /* the command's own check     */
typedef uint8_t (*validate_t)(void *cmd, void *reason);          /* the engine's wrapper of it  */
typedef void (*opdelete_t)(void *block, uint64_t size);          /* the sized operator delete   */
typedef uint8_t (*main_thread_t)(void);                          /* the engine's own predicate  */
typedef void (*dtor_t)(void *cmd, uint32_t free_it);             /* vtable slot 0               */
typedef void *(*factory_t)(void);

static HINSTANCE g_self;        /* our own module, for our folder */
static HMODULE g_base;          /* the loaded hoi4.exe image base */
static FILE   *g_log;
static volatile LONG g_ready;   /* 1 once the Present hook has run at least once */
static uint32_t g_text_lo, g_text_hi, g_image_size;

#define RVA(x) ((void *)((uintptr_t)g_base + (uintptr_t)(x)))

static void llmb_log(const char *fmt, ...) {
    if (!g_log) return;
    va_list ap; va_start(ap, fmt); vfprintf(g_log, fmt, ap); va_end(ap);
    fputc('\n', g_log); fflush(g_log);
}

/* Compare the first N bytes at an RVA with a baked signature. */
static int sig_ok(uint32_t rva, const uint8_t *want, size_t n, const char *what) {
    if (memcmp(RVA(rva), want, n) == 0) return 1;
    llmb_log("signature mismatch: %s at rva 0x%x", what, rva);
    return 0;
}

static int signatures_match(void) {
    const IMAGE_DOS_HEADER *dos = (const IMAGE_DOS_HEADER *)g_base;
    const IMAGE_NT_HEADERS *nt = (const IMAGE_NT_HEADERS *)((const char *)g_base + dos->e_lfanew);
    if (nt->FileHeader.TimeDateStamp != LLMB_PE_TIMESTAMP) {
        llmb_log("PE timestamp: want %u, got %u", LLMB_PE_TIMESTAMP, nt->FileHeader.TimeDateStamp);
        return 0;
    }
    g_image_size = nt->OptionalHeader.SizeOfImage;
    const IMAGE_SECTION_HEADER *s = IMAGE_FIRST_SECTION(nt);
    for (unsigned i = 0; i < nt->FileHeader.NumberOfSections; i++, s++)
        if (memcmp(s->Name, ".text", 6) == 0) {
            g_text_lo = s->VirtualAddress; g_text_hi = s->VirtualAddress + s->Misc.VirtualSize;
        }
#ifdef LLMB_HAVE_CLOCK
    if (!sig_ok(LLMB_PAUSE_EXEC_RVA, LLMB_PAUSE_EXEC_SIG, sizeof LLMB_PAUSE_EXEC_SIG, "pause_exec")
        || !sig_ok(LLMB_SET_SPEED_RVA, LLMB_SET_SPEED_SIG, sizeof LLMB_SET_SPEED_SIG, "set_speed"))
        return 0;
#endif
#ifdef LLMB_HAVE_WRAPPER
    if (!sig_ok(LLMB_VALIDATE_RVA, LLMB_VALIDATE_SIG, sizeof LLMB_VALIDATE_SIG, "validate")
        || !sig_ok(LLMB_MAIN_THREAD_RVA, LLMB_MAIN_THREAD_SIG, sizeof LLMB_MAIN_THREAD_SIG,
                   "main_thread"))
        return 0;
#endif
#ifdef LLMB_HAVE_REASON
    if (!sig_ok(LLMB_OPERATOR_DELETE_RVA, LLMB_OPERATOR_DELETE_SIG,
                sizeof LLMB_OPERATOR_DELETE_SIG, "operator_delete"))
        return 0;
#endif
    return sig_ok(LLMB_SESSION_POST_RVA, LLMB_SESSION_POST_SIG, sizeof LLMB_SESSION_POST_SIG,
                  "session_post")
        && sig_ok(LLMB_OPERATOR_NEW_RVA, LLMB_OPERATOR_NEW_SIG, sizeof LLMB_OPERATOR_NEW_SIG,
                  "operator_new")
        && sig_ok(LLMB_LOCAL_USER_RVA, LLMB_LOCAL_USER_SIG, sizeof LLMB_LOCAL_USER_SIG,
                  "local_user");
}

/* --- the recipe the pipe carries --------------------------------------------------------------- */
/* Two wire forms, told apart by the message length and the magic. v2 (cmdchannel._RECIPE, 128
 * bytes): four arguments, a 64-byte blob. v3 (cmdchannel._RECIPE3, 256 bytes, #528): twelve
 * arguments (CMoveCommand's constructor takes nine) and a 120-byte blob; in factory mode its
 * entries may also append to a command's arrays. Both become one cmd_t; cmdchannel sends v2
 * whenever the recipe fits it. */
enum { ARG_IMM = 0, ARG_USER = 1, ARG_BLOB = 2 };
enum { FLAG_FORCED = 1, FLAG_FACTORY = 2, FLAG_IF_PAUSED = 4, FLAG_IF_RUNNING = 8, FLAG_STATE = 16,
       /* build and post only when the validity check goes through the engine's wrapper (#537):
        * for a command whose own check crashes on a handle of the wrong class */
       FLAG_CLASS_TESTS = 32,
       /* the two commands a plain recipe cannot build (#502): the answer to a pending event,
        * made from the game's own record of it, and a diplomatic action, made in two stages */
       FLAG_EVENT = 64, FLAG_ACTION = 128,
       /* a command whose constructor takes game objects the DLL finds by name, as the network
        * layer reads the same command (#725): a focus, a grand doctrine, a subdoctrine */
       FLAG_NAMED = 256,
       /* CCreateRaidCommand (#1022): a raid planned as the raids screen plans it, its type,
        * target and source found in the game here, as the command's Read slot finds them */
       FLAG_RAID = 512,
       /* a factory recipe some of whose fields are game objects the DLL finds here (#1073): a
        * state, a province, an agency upgrade, an ideology group, or a name's symbol */
       FLAG_OBJECTS = 1024,
       /* no command: hold some of the game's AI modules for one country, for a while (#1074) */
       FLAG_HOLD = 2048,
       /* no command: one country's raid AI stands still while the LLM runs its raids (#1120) */
       FLAG_CALL_HOLD = 4096,
       /* no command: read one raid's odds from the game, as the raids screen shows them (#1247) */
       FLAG_ODDS = 8192,
       /* no command: read whether a raid or a plan is in reach, from the game (#1256) */
       FLAG_REACH = 16384,
       /* no command: the game's AI may not order the fleets and wings the LLM holds (#1275) */
       FLAG_AI_FILTER = 32768,
       /* only with FLAG_OBJECTS (#1447): the command's own resolve slot fills the pointer its
        * Read slot leaves to it, as a received command gets it (resolve_slot) */
       FLAG_RESOLVE = 65536,
       /* only with FLAG_ACTION, and no command: what the other country would answer to that
        * request, with the reasons, as the diplomacy screen's tooltip shows it (#1475) */
       FLAG_ANSWER = 131072 };
enum { OP_APPEND4 = 0x14, OP_APPEND8 = 0x18, OP_HIGH = 0xff };
#define RECIPE2_MAGIC 0x324d4c4cu   /* "LLM2" */
#define RECIPE3_MAGIC 0x334d4c4cu   /* "LLM3" */
/* v4 is v3's bytes under another magic: a recipe whose flags go past FLAG_STATE is sent this
 * way, so a DLL built before those flags refuses it as malformed instead of ignoring them. */
#define RECIPE4_MAGIC 0x344d4c4cu   /* "LLM4" */
#define V4_FLAGS (~0x1fu)
/* Every flag this build knows. A recipe with any other bit is malformed: a flag is never
 * ignored, whatever the magic. */
#define KNOWN_FLAGS 0x3ffffu
#define MAX_ARGS 12
#define MAX_BLOB 120
typedef struct {
    uint32_t magic, seq, ctor_rva, size, argc, flags;
    uint8_t kind[4];
    uint32_t pad;
    uint64_t arg[4];
    uint8_t blob[64];
} recipe2_t;
typedef struct {
    uint32_t magic, seq, ctor_rva, size, argc, flags;
    uint8_t kind[MAX_ARGS];
    uint32_t pad;
    uint64_t arg[MAX_ARGS];
    uint8_t blob[MAX_BLOB];
} recipe3_t;
_Static_assert(sizeof(recipe2_t) == 128, "recipe2_t must match cmdchannel._RECIPE (128 bytes)");
_Static_assert(sizeof(recipe3_t) == 256, "recipe3_t must match cmdchannel._RECIPE3 (256 bytes)");

/* v5 (#1233): a whole division template, for the designer's two save commands. Its own message:
 * a design does not fit a recipe. cmdchannel.TemplateRecipe writes it; build_template reads it.
 * The functions it names are called only when their first bytes are the ones the layout carries. */
#define RECIPE5_MAGIC 0x354d4c4cu   /* "LLM5" */
enum { TPL_EDIT = 1 };              /* flags: change the base; else a new template */
enum { TF_COPY = 0, TF_NEW, TF_SET_LINE, TF_SET_SUPPORT, TF_SET_REGIMENTAL, TF_RECOMPUTE,
       TF_MODIFIABLE, TF_UNIT_FIND, TF_SYMBOL, TF_ASSIGN, TF_COST, TF_AI_COST, TF_COUNTRY,
       TF_EXPERIENCE, TF_CTOR, TF_COUNT };
#define TPL_SIG 8
#define TPL_CELLS 160
#define TPL_NAMES 40
#define TPL_TEXT 1024
#define TPL_NAME 64
typedef struct { uint32_t rva; uint8_t sig[TPL_SIG]; } tpl_fn_t;
/* grid 0 the regiments, 1 the support companies, 2 the regimental support; was and now: 0 an
 * empty cell, else a name's place in the list, from 1 */
typedef struct { uint8_t grid, x, y, was, now; } tpl_cell_t;
typedef struct {
    uint32_t magic, seq, flags, size;
    int32_t country;
    uint32_t command_vtable, data_vtable, unit_table;
    uint64_t base;                  /* the template's {type, id}; 0: a design from nothing */
    tpl_fn_t fn[TF_COUNT];
    uint16_t cells, names;
    uint32_t text_len;
    char was_name[TPL_NAME], now_name[TPL_NAME];
    tpl_cell_t cell[TPL_CELLS];
    char text[TPL_TEXT];            /* the unit types' names, each NUL-terminated */
} template_msg_t;
_Static_assert(sizeof(template_msg_t) == 2184, "template_msg_t must match cmdchannel._RECIPE5");
/* What post_command works on: a v3 recipe plus how much of it the sender filled. */
typedef struct {
    recipe3_t r;
    uint32_t max_args, blob_len;    /* 4 and 64 for a v2 message, 12 and 120 for v3 */
    uint32_t wire;                  /* 2, 3 or 4; 0: a message of no known form; 5: a template,
                                     * which waits in g_tq (its own ring), only its seq is here */
} cmd_t;

/* A pipe message as a cmd_t. A length or magic that is neither form gives wire 0, which
 * post_command refuses by name. */
static void decode(const uint8_t *buf, DWORD got, cmd_t *c) {
    memset(c, 0, sizeof *c);
    if (got == sizeof(recipe2_t) && ((const recipe2_t *)buf)->magic == RECIPE2_MAGIC) {
        const recipe2_t *v2 = (const recipe2_t *)buf;
        c->r.magic = v2->magic; c->r.seq = v2->seq; c->r.ctor_rva = v2->ctor_rva;
        c->r.size = v2->size; c->r.argc = v2->argc; c->r.flags = v2->flags;
        memcpy(c->r.kind, v2->kind, sizeof v2->kind);
        memcpy(c->r.arg, v2->arg, sizeof v2->arg);
        memcpy(c->r.blob, v2->blob, sizeof v2->blob);
        c->max_args = 4; c->blob_len = sizeof v2->blob; c->wire = 2;
    } else if (got == sizeof(recipe3_t) && (((const recipe3_t *)buf)->magic == RECIPE3_MAGIC
                                            || ((const recipe3_t *)buf)->magic == RECIPE4_MAGIC)) {
        memcpy(&c->r, buf, sizeof c->r);
        c->max_args = MAX_ARGS; c->blob_len = MAX_BLOB;
        c->wire = c->r.magic == RECIPE4_MAGIC ? 4 : 3;
    } else if (got == sizeof(template_msg_t)
               && ((const template_msg_t *)buf)->magic == RECIPE5_MAGIC) {
        c->r.magic = RECIPE5_MAGIC; c->r.seq = ((const template_msg_t *)buf)->seq;
        c->wire = 5;
    } else if (got >= 8) {
        memcpy(&c->r, buf, 8);      /* magic and seq, for the refusal line */
    }
}

/* The local user's name, as the UI reads it: local_user(*game)+0x40, an MSVC std::string. */
static const void *local_user_name(void) {
    void *game = *(void **)RVA(LLMB_GAME_GLOBAL_RVA);
    if (!game) return NULL;
    const char *user = ((local_user_t)RVA(LLMB_LOCAL_USER_RVA))(game);
    return user ? user + 0x40 : NULL;
}

/* The in-game idler, or NULL in the menu, the lobby and on a loading screen (Present runs there
 * too). The global holds "the current idler": only when its vtable is CInGameIdler's are the sink
 * getter and the pause getter the functions the recipe means; on any other class the same slots
 * are something else (seen in the rig: the front-end idler answered "not paused" at the main menu). */
static void *ingame_idler(void) {
    if (!*(void **)RVA(LLMB_GAME_GLOBAL_RVA)) return NULL;
    void *idler = *(void **)RVA(LLMB_SINK_SINGLETON_RVA);
    if (!idler || *(void **)idler != (void *)RVA(LLMB_INGAME_IDLER_VTABLE_RVA)) return NULL;
    return idler;
}

/* The command sink, or NULL when no game is on screen. */
static void *command_sink(void) {
    void *idler = ingame_idler();
    if (!idler) return NULL;
    return (*(get_sink_t **)idler)[LLMB_SINK_VTABLE_OFFSET / 8](idler);
}

/* The clock, as the screen shows it: 1 paused, 0 running, -1 unknown (no game, or no shapes). */
static int clock_paused(void) {
#ifdef LLMB_HAVE_CLOCK
    typedef uint8_t (*paused_t)(void *);
    void *idler = ingame_idler();
    if (!idler || LLMB_CLOCK_SINGLETON_RVA != LLMB_SINK_SINGLETON_RVA) return -1;
    return (*(paused_t **)idler)[LLMB_PAUSED_VTABLE_OFFSET / 8](idler) ? 1 : 0;
#else
    return -1;
#endif
}

/* The game speed, 0 (slowest) to 4, or -1. */
static int clock_speed(void) {
#ifdef LLMB_HAVE_CLOCK
    const char *state = *(const char **)RVA(LLMB_SPEED_GLOBAL_RVA);
    if (!state || !ingame_idler()) return -1;
    int speed; memcpy(&speed, state + LLMB_SPEED_OFFSET, sizeof speed);
    return speed >= 0 && speed <= 4 ? speed : -1;
#else
    return -1;
#endif
}

/* The game's growable array, as its constructors and the commands' own code use it: the header
 * sits inside the object, the buffer comes from the header's allocator (vtable +8: allocate(bytes,
 * alignment 4), +0x10: free(pointer)). */
typedef struct { void *data; int32_t cap; int32_t count; void *alloc; } garray_t;
typedef void *(*galloc_t)(void *alloc, uint64_t bytes, uint32_t align);
typedef void (*gfree_t)(void *alloc, void *p);

/* Append one element the way the game's own code does: grow through the array's allocator when
 * full, then store. 0 when the header does not look like an array the factory just made. */
static int array_append(garray_t *a, const void *elem, uint32_t width) {
    if (!a->alloc || a->count < 0 || a->cap < a->count || a->cap > (1 << 20)
        || (a->data == NULL) != (a->cap == 0)) return 0;
    if (a->count == a->cap) {
        int32_t cap = a->cap * 2 > a->count + 4 ? a->cap * 2 : a->count + 4;
        void **vt = *(void ***)a->alloc;
        void *grown = ((galloc_t)vt[1])(a->alloc, (uint64_t)cap * width, 4);
        if (!grown) return 0;
        if (a->data) {
            memcpy(grown, a->data, (size_t)a->count * width);
            ((gfree_t)vt[2])(a->alloc, a->data);
        }
        a->data = grown; a->cap = cap;
    }
    memcpy((char *)a->data + (size_t)a->count * width, elem, width);
    a->count++;
    return 1;
}

/* Apply factory-mode entries: field writes (width 1/2/4) and, in v3, array appends. 0 when one
 * is out of bounds or malformed. */
static int apply_fields(void *obj, const cmd_t *c) {
    const recipe3_t *r = &c->r;
    uint32_t n = c->blob_len / 8;
    for (uint32_t i = 0; i < n; i++) {
        const uint8_t *e = r->blob + 8 * i;
        uint16_t off = (uint16_t)(e[0] | e[1] << 8); uint8_t w = e[2];
        uint32_t v; memcpy(&v, e + 4, 4);
        if (w == 0) continue;
        if (w == OP_APPEND4 || w == OP_APPEND8) {
            uint64_t elem = v;
            if (c->wire < 3 || off < 0x28 || off + sizeof(garray_t) > r->size) return 0;
            if (w == OP_APPEND8) {      /* the high half is the next entry */
                const uint8_t *h = e + 8; uint32_t hi;
                if (++i >= n || h[2] != OP_HIGH || (uint16_t)(h[0] | h[1] << 8) != off) return 0;
                memcpy(&hi, h + 4, 4); elem |= (uint64_t)hi << 32;
            }
            if (!array_append((garray_t *)((char *)obj + off), &elem, w == OP_APPEND8 ? 8 : 4))
                return 0;
            continue;
        }
        if ((w != 1 && w != 2 && w != 4) || off < 0x28 || off + w > r->size) return 0;
        memcpy((char *)obj + off, &v, w);
    }
    return 1;
}

/* Ask the command whether it is valid; *path says how it was asked (#542). Through the engine's
 * wrapper when this is the engine's main thread: the wrapper saves the class-test byte, clears
 * it, calls the validity slot and restores it, and its engine callers (those whose owner was
 * found, in a single-player game) are on that thread, so the save and restore of two calls are
 * nested, never interleaved. Otherwise the slot itself. */
enum { CHECK_RAW = 0, CHECK_WRAPPER = 1 };
static const char *const CHECK_NAME[] = {"raw", "wrapper"};
/* The path a validity check takes on the calling thread, now. */
static int check_path(void) {
#ifdef LLMB_HAVE_WRAPPER
    if (((main_thread_t)RVA(LLMB_MAIN_THREAD_RVA))()) return CHECK_WRAPPER;
#endif
    return CHECK_RAW;
}
static uint8_t command_valid(void *obj, int *path, void *reason) {
    *path = check_path();
#ifdef LLMB_HAVE_WRAPPER
    if (*path == CHECK_WRAPPER) return ((validate_t)RVA(LLMB_VALIDATE_RVA))(obj, reason);
#endif
    return (*(valid_t **)obj)[LLMB_VALID_VTABLE_OFFSET / 8](obj, reason);
}

/* The game's reason for a refusal (#1302). The validity slot's second argument is an optional
 * std::string the check writes its reason into ("#~ invalid target province"). The game's
 * command runner (0x22d0f1a in 1.20.2.1) makes it on its stack as an empty MSVC string, passes
 * its address to the wrapper, and frees it as below; the DLL does the same, on its own session
 * posts only (check_and_post), never on the AI's path. Without the operator delete it passes no
 * string, as before. */
typedef struct {
    union { char buf[16]; char *ptr; } u;   /* the text: inline up to 15 bytes, else on the heap */
    uint64_t size;                          /* +0x10 */
    uint64_t cap;                           /* +0x18: 15 while inline */
} game_string_t;
#define REASON_MAX 240

static void reason_make(game_string_t *s) {
    memset(s, 0, sizeof *s);
    s->cap = 15;
}
static const char *reason_text(const game_string_t *s) {
    return s->cap > 15 ? s->u.ptr : s->u.buf;
}
/* Free it as the game's caller does (0x22d0ff8..0x22d1034): capacity + 1 bytes; a block of 0x1000
 * or more was aligned, its start is the pointer stored just before the text and its size 0x27
 * more. The game's own caller also checks that pointer is at most 0x27 bytes back and aborts if
 * not; the DLL leaves such a string alone rather than free a block it cannot place. */
static void reason_free(game_string_t *s) {
#ifdef LLMB_HAVE_REASON
    if (s->cap > 15 && s->u.ptr) {
        uint64_t n = s->cap + 1;
        char *block = s->u.ptr;
        if (n >= 0x1000) {
            char *start = ((char **)s->u.ptr)[-1];
            uint64_t back = (uint64_t)(s->u.ptr - start);
            if (back < 8 || back > 0x27) { reason_make(s); return; }
            block = start;
            n += 0x27;
        }
        ((opdelete_t)RVA(LLMB_OPERATOR_DELETE_RVA))(block, n);
    }
#endif
    reason_make(s);
}
/* The reason as one ack field: at most REASON_MAX bytes, the game's colour codes (0xa7 and the
 * letter after it) dropped, control characters and '|' as spaces, ends trimmed. */
static void reason_field(const game_string_t *s, char *out, size_t outsz) {
    const unsigned char *t = (const unsigned char *)reason_text(s);
    uint64_t n = s->size;
    size_t k = 0;
    for (uint64_t i = 0; i < n && k + 1 < outsz && k < REASON_MAX; i++) {
        unsigned char c = t[i];
        if (c == 0xc2 && i + 1 < n && t[i + 1] == 0xa7) { i += 2; continue; }   /* the same in UTF-8 */
        if (c == 0xa7) { i++; continue; }
        /* the game's colour codes also come as a control byte and a letter (G3REQ: "-1 YArgentinean
         * ! opinion"); both go, as for 0xa7. Tab, CR and LF stay spaces. */
        if (c < 0x20 && c != '\t' && c != '\r' && c != '\n') { i++; continue; }
        if (c < 0x20 || c == 0x7f || c == '|') c = ' ';
        if (c == ' ' && (k == 0 || out[k - 1] == ' ')) continue;
        out[k++] = (char)c;
    }
    while (k && out[k - 1] == ' ') k--;
    out[k] = 0;
}

/* The class-test byte as it is now: 1 at rest (typed tests only resolve), -1 when not known. */
static int class_byte(void) {
#ifdef LLMB_HAVE_WRAPPER
    return *(const uint8_t *)RVA(LLMB_CLASS_BYTE_RVA);
#else
    return -1;
#endif
}

/* Validate a built command, then post it or destroy it, and write its ack. Whether the session
 * took it. */
static int check_and_post(const recipe3_t *r, void *obj, void *sink, LARGE_INTEGER t0,
                           LARGE_INTEGER f, int paused, int speed, const char *extra) {
    LARGE_INTEGER t1;
    int path;
    game_string_t why;
    char said[REASON_MAX + 1];
    reason_make(&why);
#ifdef LLMB_HAVE_REASON
    void *ask = &why;
#else
    void *ask = NULL;
#endif
    /* The command's own validity check; no means the engine refused, and why says why. */
    uint8_t valid = command_valid(obj, &path, ask);
    reason_field(&why, said, sizeof said);
    reason_free(&why);
    if (!valid) {
        (*(dtor_t **)obj)[0](obj, 1);
        QueryPerformanceCounter(&t1);
        /* reason= last: an older harness reads the fields it knows and ignores it */
        llmb_log("LLMB|v5|dll|ack|seq=%u|ctor=0x%x|posted=0|guard=1|check=%s|lax=%d|us=%lld|paused=%d"
             "|speed=%d%s|reason=%s", r->seq, r->ctor_rva, CHECK_NAME[path], class_byte(),
             (long long)((t1.QuadPart - t0.QuadPart) * 1000000 / f.QuadPart), paused, speed, extra,
             said);
        return 0;
    }
    /* The session owns the command from here: it frees a dropped one itself. */
    uint8_t ok = ((session_post_t)RVA(LLMB_SESSION_POST_RVA))(sink, obj, (uint8_t)(r->flags & FLAG_FORCED));
    QueryPerformanceCounter(&t1);
    llmb_log("LLMB|v5|dll|ack|seq=%u|ctor=0x%x|posted=%u|guard=0|check=%s|lax=%d|us=%lld|paused=%d"
         "|speed=%d%s", r->seq, r->ctor_rva, ok, CHECK_NAME[path], class_byte(),
         (long long)((t1.QuadPart - t0.QuadPart) * 1000000 / f.QuadPart), paused, speed, extra);
    return ok;
}

typedef void *(*ctor_t)(void *, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t,
                        uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t);

static int in_text(uint64_t rva) { return rva >= g_text_lo && rva < g_text_hi; }

/* FLAG_EVENT: CSelectEventOptionCommand for an event that is pending in the game, built by the
 * command's own constructor from the game's record of it, as the event window's button does
 * (12ce5b7 in 1.20.2.1: ctor(obj, pending id, event, &tag, scope, option)).
 *   arg0 the pending id   arg1 the country the answer is for (its tag index)
 *   arg2 the option, 0-based   arg3 the RVA of the engine's lookup (game, id) -> record or null
 *   arg4/arg5 where the record keeps its event and its scope   arg6 where a scope keeps its
 *   country   arg7 where an event keeps its handle
 * Nothing is built unless the record exists, has an event with a handle and a scope, and the
 * scope's country is arg1: the command's validity slot does not compare the country (a second
 * check, vtable +0xa0, does, but when the post runs it is not read), and an event with no
 * handle is the empty id the validity slot reads through (#502). NULL with *why set. */
static void *build_event(const cmd_t *c, const char **why) {
    const recipe3_t *r = &c->r;
    typedef void *(*lookup_t)(void *game, int32_t id);
    if (c->wire != 4 || r->argc != 8) { *why = "an event recipe has eight arguments"; return NULL; }
    for (int i = 0; i < 8; i++)
        if (r->kind[i] != ARG_IMM) { *why = "an event recipe has plain arguments"; return NULL; }
    if (!in_text(r->arg[3]) || r->arg[4] > 0x100 || r->arg[5] > 0x100 || r->arg[6] > 0x100
        || r->arg[7] > 0x100 || r->arg[1] == 0 || r->arg[1] > 0x7fffffff
        || r->arg[0] > 0x7fffffff || r->arg[2] > 0x7fffffff) {
        *why = "bad event recipe"; return NULL;
    }
    /* The record is read here, before any engine check: only on the engine's main thread,
     * where nothing else is moving the pending events. */
    if (check_path() != CHECK_WRAPPER) { *why = "not on the game's main thread"; return NULL; }
    void *game = *(void **)RVA(LLMB_GAME_GLOBAL_RVA);
    if (!game) { *why = "no game yet"; return NULL; }
    char *rec = ((lookup_t)RVA(r->arg[3]))(game, (int32_t)r->arg[0]);
    if (!rec) { *why = "no such pending event"; return NULL; }
    char *event = *(char **)(rec + r->arg[4]), *scope = *(char **)(rec + r->arg[5]);
    if (!event || !scope) { *why = "the pending event has no event or no scope"; return NULL; }
    uint64_t handle; memcpy(&handle, event + r->arg[7], sizeof handle);
    if (!handle) { *why = "the pending event's event has no handle"; return NULL; }
    int32_t tag; memcpy(&tag, scope + r->arg[6], sizeof tag);
    if (tag != (int32_t)r->arg[1]) { *why = "the pending event is another country's"; return NULL; }
    void *obj = ((opnew_t)RVA(LLMB_OPERATOR_NEW_RVA))(r->size);
    if (!obj) { *why = "operator_new null"; return NULL; }
    /* #709: the constructor takes the country by reference, and whether it copies it is not
     * proven, so it is not a stack local but 4 bytes from the game's operator_new that the DLL
     * never frees (as build_action's arguments): one block per event answer built. */
    int32_t *held = ((opnew_t)RVA(LLMB_OPERATOR_NEW_RVA))(sizeof *held);
    if (!held) { *why = "operator_new null"; return NULL; }
    *held = tag;
    memset(obj, 0, r->size);
    /* rdx the id, r8 the event, r9 the country by reference, then the scope and the option on
     * the stack */
    ((ctor_t)RVA(r->ctor_rva))(obj, (uint32_t)r->arg[0], (uint64_t)(uintptr_t)event,
                               (uint64_t)(uintptr_t)held, (uint64_t)(uintptr_t)scope,
                               (uint32_t)r->arg[2], 0, 0, 0, 0, 0, 0, 0);
    return obj;
}

/* FLAG_ACTION: CDiplomaticActionCommand, in two stages as the diplomacy screen builds it
 * (11e64e5..11e6545): the action first, by its own constructor (action, &actor, &target, &when),
 * then the command around it, which owns it from there.
 *   arg0 the action's constructor (RVA)   arg1 the action's size   arg2 the actor's tag index
 *   arg3 the target's   arg4/arg5 the two pointers of the "when" the screen passes (RVAs)
 *   arg6 where the game state keeps today's date
 *   arg7 (#1246, only for a class that takes it) the action's own id, its constructor's fifth
 *        argument, never 0: without it the seven-argument form passes 0 there, as it always has
 * NULL with *why set. */
/* The action constructor's by-reference arguments, kept together in one game-heap block. */
typedef struct {
    struct { void *first; int32_t date; int32_t pad; void *second; } when;
    int32_t actor, target;
} action_args_t;
_Static_assert(sizeof(action_args_t) == 32, "the action's argument block is 32 bytes");

static void *build_action(const cmd_t *c, const char **why) {
    const recipe3_t *r = &c->r;
    if (c->wire != 4 || (r->argc != 7 && r->argc != 8)) {
        *why = "an action recipe has seven or eight arguments"; return NULL;
    }
    for (uint32_t i = 0; i < r->argc; i++)
        if (r->kind[i] != ARG_IMM) { *why = "an action recipe has plain arguments"; return NULL; }
    if (!in_text(r->arg[0]) || r->arg[1] < 0x28 || r->arg[1] > 0x1000 || r->arg[2] == 0
        || r->arg[2] > 0x7fffffff || r->arg[3] == 0 || r->arg[3] > 0x7fffffff
        || r->arg[2] == r->arg[3] || r->arg[4] == 0 || r->arg[4] > 0xffffffffu || r->arg[5] == 0
        || r->arg[5] > 0xffffffffu || r->arg[6] > 0x10000
        || (r->argc == 8 && (r->arg[7] == 0 || r->arg[7] > 0x7fffffff))) {
        *why = "bad action recipe"; return NULL;
    }
    char *game = *(char **)RVA(LLMB_GAME_GLOBAL_RVA);
    if (!game) { *why = "no game yet"; return NULL; }
    void *action = ((opnew_t)RVA(LLMB_OPERATOR_NEW_RVA))(r->arg[1]);
    if (!action) { *why = "operator_new null"; return NULL; }
    void *obj = ((opnew_t)RVA(LLMB_OPERATOR_NEW_RVA))(r->size);
    /* (the DLL has no operator delete: an action with no command to own it is left, 120 bytes,
     * in a process that is out of memory) */
    if (!obj) { *why = "operator_new null"; return NULL; }
    /* #709: the action constructor takes the actor, the target and the "when" by reference.
     * Whether it copies them is not proven (docs/unit-commands.md, "The diplomatic action's
     * arguments"), so they are not stack locals: they are one block from the game's own
     * operator_new that outlives this call, and that the DLL never frees. Freeing it after the
     * constructor returns would be safe only if the constructor copies, the very thing not
     * proven. The cost is 32 bytes per action built (posted or refused by the engine's check), a
     * bounded leak: one block per diplomatic send the desk makes. */
    action_args_t *a = ((opnew_t)RVA(LLMB_OPERATOR_NEW_RVA))(sizeof *a);
    if (!a) { *why = "operator_new null"; return NULL; }
    memset(a, 0, sizeof *a);
    a->when.first = RVA(r->arg[4]); a->when.second = RVA(r->arg[5]);
    memcpy(&a->when.date, game + r->arg[6], sizeof a->when.date);
    a->actor = (int32_t)r->arg[2]; a->target = (int32_t)r->arg[3];
    memset(action, 0, r->arg[1]);
    ((ctor_t)RVA(r->arg[0]))(action, (uint64_t)(uintptr_t)&a->actor, (uint64_t)(uintptr_t)&a->target,
                             (uint64_t)(uintptr_t)&a->when, r->argc == 8 ? r->arg[7] : 0,
                             0, 0, 0, 0, 0, 0, 0, 0);
    memset(obj, 0, r->size);
    ((ctor_t)RVA(r->ctor_rva))(obj, (uint64_t)(uintptr_t)action, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0);
    return obj;
}

/* FLAG_NAMED (#725): a command whose constructor takes game objects, found here by name the way
 * the network layer finds them when it reads the same command (the command's Read slot), then
 * built by the command's own constructor as the screen builds it.
 *   arg0 the country (tag index), passed by reference as the screens pass the player's tag
 *   arg1 the shape: 0 ctor(obj, &tag, first): CSetNationalFocusCommand (11d7320 in 1.20.2.1),
 *        CUnlockGrandDoctrineCommand (1b18290); 1 ctor(obj, &tag, arg2, first, second):
 *        CUnlockSubDoctrineCommand (1b182d0: r8d the track index, r9 the subdoctrine, the
 *        stack its folder); 2 ctor(obj, &tag, first, arg2, three flags): CSetResearchCommand
 *        (11d7ee0: r8 the technology, r9d the research slot, the stack its three bytes)
 *   arg2 the track index (shape 1) or the research slot (shape 2)
 *   arg3..arg5 how the first object is found, and two RVAs; arg6..arg8 the second (shape 1);
 *        arg6 the three flags as bits 0 to 2 (shape 2)
 *     1 a finder: db = a() (no arguments), object = b(db, name). The focus database's getter
 *       (247a90) and its find-by-name (2eb610), what CSetNationalFocusCommand's Read calls.
 *     2 a symbol map: a(&sym, name, NO_SYMBOL) looks the name up without adding it (246f60), b
 *       is the global that holds the database, a map keyed by symbol (the doctrine Reads inline
 *       the probe below: table +0x38, mask +0x44, longest probe +0x48, 24-byte entries with the
 *       probe length at +4, the symbol at +8 and the object at +0x10).
 *     3 a finder that takes the name as the game's own string object (MSVC std::string: 16 bytes
 *       of text or a pointer to it, the length at +0x10, the capacity at +0x18) and answers an
 *       unknown name with a null object, not a null pointer: the technology database (33bf40,
 *       b22720), what CSetResearchCommand's Read calls. Bits 8 and up of `how` are the offset of
 *       the object's own valid byte (+0x40): 0 there is the null technology, which would EMPTY
 *       the slot, so it is refused as not found.
 *   blob: the names, NUL-terminated, the first at 0 and the second right after it.
 * Only on the game's main thread, where the databases are not being reloaded. Nothing is built
 * when a name finds nothing; the command's own check (cost, conditions) runs after, as always. */
#define NO_SYMBOL 0xffffffffu
static void *find_named(uint64_t how, uint64_t a, uint64_t b, const char *name) {
    typedef void *(*getter_t)(void);
    typedef void *(*finder_t)(void *db, const char *name);
    typedef uint32_t *(*symfind_t)(uint32_t *out, const char *name, uint32_t fallback);
    if (how == 1) {
        if (!in_text(a) || !in_text(b)) return NULL;
        void *db = ((getter_t)RVA(a))();
        return db ? ((finder_t)RVA(b))(db, name) : NULL;
    }
    if ((how & 0xff) == 3) {
        const uint64_t valid_at = how >> 8;
        if (!in_text(a) || !in_text(b) || valid_at == 0 || valid_at > 0x1000) return NULL;
        struct { union { char text[16]; const char *ptr; } u; uint64_t size, capacity; } str;
        const size_t len = strlen(name);
        memset(&str, 0, sizeof str);
        str.size = len;
        str.capacity = len < 16 ? 15 : len;
        if (len < 16) memcpy(str.u.text, name, len); else str.u.ptr = name;
        void *db = ((getter_t)RVA(a))();
        /* the finder only reads the string, so it may stand on this stack and point at the blob */
        const char *o = db ? ((finder_t)RVA(b))(db, (const char *)&str) : NULL;
        return o && o[valid_at] ? (void *)o : NULL;
    }
    if (how != 2 || !in_text(a) || in_text(b) || b < 0x1000 || b + 8 > g_image_size) return NULL;
    const char *db = *(const char **)RVA(b);
    if (!db) return NULL;
    uint32_t sym = NO_SYMBOL;
    ((symfind_t)RVA(a))(&sym, name, NO_SYMBOL);
    if (sym == NO_SYMBOL) return NULL;
    const char *table = *(const char **)(db + 0x38);
    uint32_t mask; memcpy(&mask, db + 0x44, 4);
    uint8_t longest = *(const uint8_t *)(db + 0x48);
    if (!table || mask > (1u << 20)) return NULL;
    uint32_t h = ((sym >> 16) ^ sym) * 0x45d9f3bu;
    h = ((h >> 16) ^ h) * 0x45d9f3bu;
    h = ((h >> 16) ^ h) & mask;
    const char *end = table + (uint64_t)(mask + 1u + longest) * 0x18;
    const char *e = table + (uint64_t)h * 0x18;
    for (uint32_t dist = 1; dist <= 255 && e < end && *(const uint8_t *)(e + 4) >= dist;
         dist++, e += 0x18) {
        uint32_t key; memcpy(&key, e + 8, 4);
        if (key == sym) return *(void **)(e + 0x10);
    }
    return NULL;
}

static void *build_named(const cmd_t *c, const char **why) {
    const recipe3_t *r = &c->r;
    if (c->wire != 4 || r->argc != 9) { *why = "a named recipe has nine arguments"; return NULL; }
    for (int i = 0; i < 9; i++)
        if (r->kind[i] != ARG_IMM) { *why = "a named recipe has plain arguments"; return NULL; }
    if (r->arg[0] == 0 || r->arg[0] > 0x7fffffff || r->arg[1] > 2 || r->arg[2] > 0xff
        || (r->arg[1] == 2 && r->arg[6] > 7)) {
        *why = "bad named recipe"; return NULL;
    }
    /* the names: the first, then (shape 1) the second, each ended inside the blob */
    const char *first = (const char *)r->blob, *second = NULL;
    const void *nul = memchr(r->blob, 0, c->blob_len);
    if (!nul || nul == r->blob) { *why = "a named recipe carries a name"; return NULL; }
    if (r->arg[1] == 1) {
        second = (const char *)nul + 1;
        size_t left = c->blob_len - (size_t)(second - (const char *)r->blob);
        if (!left || !*second || !memchr(second, 0, left)) {
            *why = "a subdoctrine recipe carries two names"; return NULL;
        }
    }
    if (check_path() != CHECK_WRAPPER) { *why = "not on the game's main thread"; return NULL; }
    if (!*(void **)RVA(LLMB_GAME_GLOBAL_RVA)) { *why = "no game yet"; return NULL; }
    void *o1 = find_named(r->arg[3], r->arg[4], r->arg[5], first);
    if (!o1) { *why = "the first name finds nothing in the game"; return NULL; }
    void *o2 = NULL;
    if (second) {
        o2 = find_named(r->arg[6], r->arg[7], r->arg[8], second);
        if (!o2) { *why = "the second name finds nothing in the game"; return NULL; }
    }
    void *obj = ((opnew_t)RVA(LLMB_OPERATOR_NEW_RVA))(r->size);
    if (!obj) { *why = "operator_new null"; return NULL; }
    /* #709: the country goes by reference, as the screens pass the player's tag, and whether
     * the constructor copies it is not proven: 4 bytes from the game's operator_new that the DLL
     * never frees (as build_action's arguments), one block per pick built. */
    int32_t *tag = ((opnew_t)RVA(LLMB_OPERATOR_NEW_RVA))(sizeof *tag);
    if (!tag) { *why = "operator_new null"; return NULL; }
    *tag = (int32_t)r->arg[0];
    memset(obj, 0, r->size);
    if (r->arg[1] == 0)
        ((ctor_t)RVA(r->ctor_rva))(obj, (uint64_t)(uintptr_t)tag, (uint64_t)(uintptr_t)o1,
                                   0, 0, 0, 0, 0, 0, 0, 0, 0, 0);
    else if (r->arg[1] == 2)
        ((ctor_t)RVA(r->ctor_rva))(obj, (uint64_t)(uintptr_t)tag, (uint64_t)(uintptr_t)o1,
                                   (uint32_t)r->arg[2], r->arg[6] & 1, r->arg[6] >> 1 & 1,
                                   r->arg[6] >> 2 & 1, 0, 0, 0, 0, 0, 0);
    else
        ((ctor_t)RVA(r->ctor_rva))(obj, (uint64_t)(uintptr_t)tag, (uint32_t)r->arg[2],
                                   (uint64_t)(uintptr_t)o1, (uint64_t)(uintptr_t)o2,
                                   0, 0, 0, 0, 0, 0, 0, 0);
    return obj;
}

/* FLAG_RAID (#1022): CCreateRaidCommand, built by its constructor (1bccbf0 in 1.20.2.1) as the
 * game's raid planner builds it (1b0f7d2): ctor(obj, &country, raid type, &target, &source,
 * &unit, risk level, auto launch). The constructor copies all four structs into the command, so
 * they are locals here. Everything is plain numbers and names; the live objects are found here on
 * the game's main thread, the way the command's Read slot finds them:
 *   arg0  the country (tag index)
 *   arg1  target kind (bits 0-7: 0 province, 1 state, 2 building, 3 leader), source type (8-15:
 *         air_base 0, rocket_site 1, naval_base 2, carrier 3, submarine 4, building 5), risk
 *         level (16-23), auto launch (24-31), the source's tag index (32-63)
 *   arg2  the target's province, state, building province or leader province
 *   arg3  the source's province (air base, rocket site, naval base) or building province
 *   arg4  a carrier's or submarine's handle   arg5 an army's handle   arg6 an air wing's
 *   arg7  a leader's handle (a leader target)
 *   arg8  the symbol lookup (low half) and the raid type table's global (high), RVAs
 *   arg9  the raid type lookup (low) and the building descriptor's constructor (high), RVAs
 *   arg10 the building resolver (RVA, low half), the state array's offset in the game state
 *         (bits 32-47) and its count's (48-63)
 *   arg11 the province getter's vtable slot for a target (bits 0-7) and for a source (8-15),
 *         on the object at game+8
 *   blob  the raid type's id, the target building's template, the source building's template,
 *         each NUL-terminated (the last two empty when not a building)
 * Refused by name, nothing built: a name or object not found, an air base, rocket site or naval
 * base with no province (the engine's source check reads it without a null test, 1634edf and
 * 16359c1), a carrier or submarine with no ship. The command's own check decides the rest. */
typedef struct { void *building, *province, *state; uint64_t leader; void *leader_province; } raid_target_t;
typedef struct { void *vtable; int32_t location; uint32_t template_sym; int32_t tag; int32_t pad; } building_desc_t;
typedef struct {
    int32_t type; uint8_t set, pad[3]; void *province; uint64_t ship; int32_t tag, pad2;
    building_desc_t building;
} raid_source_t;
typedef struct { uint64_t army, air_wing; } raid_unit_t;
_Static_assert(sizeof(raid_target_t) == 0x28, "a raid target is 0x28 bytes (+0x38..+0x5f)");
_Static_assert(sizeof(building_desc_t) == 0x18, "a building descriptor is 0x18 bytes");
_Static_assert(sizeof(raid_source_t) == 0x38 && offsetof(raid_source_t, building) == 0x20,
               "a raid source is 0x38 bytes, its building descriptor at +0x20");
_Static_assert(sizeof(raid_unit_t) == 0x10, "a raid unit is two handles");

static void *province_of(char *game, uint32_t slot, uint32_t id) {
    typedef void *(*getter_t)(void *self, uint32_t id);
    void *self = game + 8;
    void **vt = *(void ***)self;
    if (!vt || !id) return NULL;
    return ((getter_t)vt[slot])(self, id);
}

/* The raid type, target, source and unit a raid recipe names, found in the game (#1022). Shared
 * by build_raid and the reach query's plan mode (#1256), which builds no command. 0 and *why on
 * any refusal. */
static int raid_parts(const cmd_t *c, const char **why, raid_target_t *target_out,
                      raid_source_t *source_out, raid_unit_t *unit_out, void **rtype_out) {
    typedef uint32_t *(*symfind_t)(uint32_t *out, const char *name, uint32_t fallback);
    typedef void *(*lookup_t)(void *table, uint32_t sym);
    typedef void *(*init_t)(building_desc_t *d);
    typedef void *(*resolve_t)(building_desc_t *d);
    const recipe3_t *r = &c->r;
    if (c->wire != 4 || r->argc != 12) { *why = "a raid recipe has twelve arguments"; return 0; }
    for (int i = 0; i < 12; i++)
        if (r->kind[i] != ARG_IMM) { *why = "a raid recipe has plain arguments"; return 0; }
    const uint32_t tkind = r->arg[1] & 0xff, skind = (r->arg[1] >> 8) & 0xff;
    const uint32_t autol = (r->arg[1] >> 24) & 0xff;
    const uint32_t stag = (uint32_t)(r->arg[1] >> 32);
    const uint64_t symfind = r->arg[8] & 0xffffffffu, table = r->arg[8] >> 32;
    const uint64_t lookup = r->arg[9] & 0xffffffffu, init = r->arg[9] >> 32;
    const uint64_t resolve = r->arg[10] & 0xffffffffu;
    const uint32_t arr = (uint32_t)(r->arg[10] >> 32) & 0xffff, cnt = (uint32_t)(r->arg[10] >> 48);
    const uint32_t tslot = r->arg[11] & 0xff, sslot = (r->arg[11] >> 8) & 0xff;
    if (r->arg[0] == 0 || r->arg[0] > 0x7fffffff || tkind > 3 || skind > 5 || autol > 1
        || stag == 0 || stag > 0x7fffffff || r->arg[2] == 0 || r->arg[2] > 0x7fffffff
        || r->arg[3] > 0x7fffffff || tslot > 1 || sslot > 1 || (r->arg[11] >> 16)
        || !in_text(symfind) || !in_text(lookup) || !in_text(init) || !in_text(resolve)
        || in_text(table) || table < 0x1000 || table + 8 > g_image_size
        || arr < 0x28 || arr > 0x4000 || cnt < 0x28 || cnt > 0x4000) {
        *why = "bad raid recipe"; return 0;
    }
    /* the names: the raid type, then the two templates, each ended inside the blob */
    const char *names[3]; size_t at = 0;
    for (int i = 0; i < 3; i++) {
        const void *nul = at < c->blob_len ? memchr(r->blob + at, 0, c->blob_len - at) : NULL;
        if (!nul) { *why = "a raid recipe carries three names"; return 0; }
        names[i] = (const char *)r->blob + at;
        at = (size_t)((const char *)nul - (const char *)r->blob) + 1;
    }
    if (!*names[0]) { *why = "a raid recipe names its raid type"; return 0; }
    if ((tkind == 2) != (*names[1] != 0) || (skind == 5) != (*names[2] != 0)) {
        *why = "a building target or source, and only that, names its template"; return 0;
    }
    if ((skind == 3 || skind == 4) ? !r->arg[4] : !r->arg[3]) {
        *why = "the raid source has no province or ship"; return 0;
    }
    if (tkind == 3 && !r->arg[7]) { *why = "a leader target has no leader"; return 0; }
    if (r->arg[5] && r->arg[6]) { *why = "a raid takes one unit"; return 0; }
    if (check_path() != CHECK_WRAPPER) { *why = "not on the game's main thread"; return 0; }
    char *game = *(char **)RVA(LLMB_GAME_GLOBAL_RVA);
    if (!game) { *why = "no game yet"; return 0; }
    void *types = *(void **)RVA(table);
    if (!types) { *why = "no raid types yet"; return 0; }
    uint32_t sym = NO_SYMBOL;
    ((symfind_t)RVA(symfind))(&sym, names[0], NO_SYMBOL);
    void *rtype = sym == NO_SYMBOL ? NULL : ((lookup_t)RVA(lookup))(types, sym);
    if (!rtype) { *why = "the raid type finds nothing in the game"; return 0; }

    raid_target_t target; memset(&target, 0, sizeof target);
    const uint32_t tid = (uint32_t)r->arg[2];
    if (tkind == 0 || tkind == 3) {
        void *p = province_of(game, tslot, tid);
        if (!p) { *why = "the target province finds nothing in the game"; return 0; }
        if (tkind == 0) target.province = p;
        else { target.leader_province = p; target.leader = r->arg[7]; }
    } else if (tkind == 1) {
        int32_t count; memcpy(&count, game + cnt, sizeof count);
        void **states = *(void ***)(game + arr);
        if (!states || (int32_t)tid >= count || !states[tid]) {
            *why = "the target state finds nothing in the game"; return 0;
        }
        target.state = states[tid];
    } else {
        building_desc_t d; memset(&d, 0, sizeof d);
        ((init_t)RVA(init))(&d);
        uint32_t tsym = NO_SYMBOL;
        ((symfind_t)RVA(symfind))(&tsym, names[1], NO_SYMBOL);
        if (tsym == NO_SYMBOL) { *why = "the target building finds nothing in the game"; return 0; }
        d.location = (int32_t)tid; d.template_sym = tsym;
        target.building = ((resolve_t)RVA(resolve))(&d);
        if (!target.building) { *why = "the target building finds nothing in the game"; return 0; }
    }

    raid_source_t source; memset(&source, 0, sizeof source);
    ((init_t)RVA(init))(&source.building);
    source.type = (int32_t)skind; source.set = 1; source.tag = (int32_t)stag;
    if (skind == 3 || skind == 4) {
        source.ship = r->arg[4];
    } else if (skind == 5) {
        uint32_t ssym = NO_SYMBOL;
        ((symfind_t)RVA(symfind))(&ssym, names[2], NO_SYMBOL);
        if (ssym == NO_SYMBOL) { *why = "the source building finds nothing in the game"; return 0; }
        source.building.location = (int32_t)r->arg[3]; source.building.template_sym = ssym;
        source.building.tag = (int32_t)stag;
    } else {
        source.province = province_of(game, sslot, (uint32_t)r->arg[3]);
        if (!source.province) { *why = "the source province finds nothing in the game"; return 0; }
    }
    unit_out->army = r->arg[5]; unit_out->air_wing = r->arg[6];
    *target_out = target; *source_out = source; *rtype_out = rtype;
    return 1;
}

static void *build_raid(const cmd_t *c, const char **why) {
    typedef void *(*raid_ctor_t)(void *, int32_t *, void *, raid_target_t *, raid_source_t *,
                                 raid_unit_t *, int32_t, uint8_t);
    const recipe3_t *r = &c->r;
    raid_target_t target; raid_source_t source; raid_unit_t unit; void *rtype = NULL;
    if (!raid_parts(c, why, &target, &source, &unit, &rtype)) return NULL;
    const uint32_t risk = (r->arg[1] >> 16) & 0xff, autol = (r->arg[1] >> 24) & 0xff;
    void *obj = ((opnew_t)RVA(LLMB_OPERATOR_NEW_RVA))(r->size);
    if (!obj) { *why = "operator_new null"; return NULL; }
    /* #709: the country goes by reference; the constructor copies it (1bccc2e: mov eax, [rdx]),
     * but as for the other builders it is 4 bytes from the game's heap, never freed */
    int32_t *tag = ((opnew_t)RVA(LLMB_OPERATOR_NEW_RVA))(sizeof *tag);
    if (!tag) { *why = "operator_new null"; return NULL; }
    *tag = (int32_t)r->arg[0];
    memset(obj, 0, r->size);
    ((raid_ctor_t)RVA(r->ctor_rva))(obj, tag, rtype, &target, &source, &unit, (int32_t)risk,
                                    (uint8_t)autol);
    return obj;
}

/* FLAG_OBJECTS (#1073): a factory recipe with fields that point at game objects. A received
 * command gets them from its Read slot, which looks each one up by id or by name; they are looked
 * up here the same way, on the game's main thread, before the factory is called.
 *   arg0      how many 8-byte field entries the blob starts with (apply_fields); names follow
 *   then up to three objects, three arguments each:
 *     a: the kind (bits 0-7), the field's offset (8-23), a finder's "is a real object" byte
 *        (24-31, 0: none), and the object's id, or where its name starts in the blob (32-63)
 *     b: two RVAs (low and high half)      c: offsets in the game's table
 *   kinds: 1 a state: game + (c bits 0-15) is the array, game + (c bits 16-31) its count
 *          2 a province: the getter's vtable slot is c, on the object at game+8
 *          3 an object in a map keyed by symbol: b the symbol lookup and the database's global;
 *            c the map's table, mask and longest-probe offsets and its entry size, 16 bits each
 *          4 an object a finder returns: b the database's getter and find(db, symbol), c the
 *            symbol lookup; the finder answers "none" with an object whose byte at (a 24-31) is 0
 *          5 the symbol itself, a 4-byte field: b the symbol lookup
 *          6 one of the acting country's own advisors (#1300), by its idea and its slot, two names
 *            in a row: (a 24-31) is the field that holds the country, b the symbol lookup and
 *            country(&tag), c the game's own "may it be chosen" (0-31) and where the country keeps
 *            its politics (32-47), those the advisors (48-55), and an advisor its slot (56-63).
 *            Read only: every advisor is looked at, and none or two that match is a refusal
 * Refused by name, nothing built, when one finds nothing. */
enum { OBJ_STATE = 1, OBJ_PROVINCE = 2, OBJ_MAPPED = 3, OBJ_FOUND = 4, OBJ_SYMBOL = 5,
       OBJ_ADVISOR = 6 };
typedef struct { uint32_t offset, width; uint64_t value; } found_t;

static uint32_t symbol_of(uint32_t symfind_rva, const char *name) {
    typedef uint32_t *(*symfind_t)(uint32_t *out, const char *name, uint32_t fallback);
    uint32_t sym = NO_SYMBOL;
    if (in_text(symfind_rva)) ((symfind_t)RVA(symfind_rva))(&sym, name, NO_SYMBOL);
    return sym;
}

/* The object under `sym` in one of the game's maps keyed by symbol (open addressing, the probe
 * length at +4 of an entry, the symbol at +8, the object at +0x10). */
static void *mapped(const char *db, uint32_t sym, uint64_t shape) {
    const uint32_t toff = shape & 0xffff, moff = (shape >> 16) & 0xffff,
                   loff = (shape >> 32) & 0xffff, step = (shape >> 48) & 0xffff;
    if (step < 0x18 || step > 0x100) return NULL;
    const char *table = *(const char *const *)(db + toff);
    uint32_t mask; memcpy(&mask, db + moff, 4);
    uint8_t longest = *(const uint8_t *)(db + loff);
    if (!table || mask > (1u << 20)) return NULL;
    uint32_t h = ((sym >> 16) ^ sym) * 0x45d9f3bu;
    h = ((h >> 16) ^ h) * 0x45d9f3bu;
    h = ((h >> 16) ^ h) & mask;
    const char *end = table + (uint64_t)(mask + 1u + longest) * step;
    const char *e = table + (uint64_t)h * step;
    for (uint32_t dist = 1; dist <= 255 && e < end && *(const uint8_t *)(e + 4) >= dist;
         dist++, e += step) {
        uint32_t key; memcpy(&key, e + 8, 4);
        if (key == sym) return *(void *const *)(e + 0x10);
    }
    return NULL;
}

/* The 4-byte field at `off` as the recipe's first `entries` field entries set it; 0 when none do. */
static uint32_t field_value(const recipe3_t *r, uint32_t entries, uint32_t off) {
    for (uint32_t i = 0; i < entries; i++) {
        const uint8_t *e = r->blob + 8 * i;
        uint32_t v; memcpy(&v, e + 4, 4);
        if ((uint32_t)(e[0] | e[1] << 8) == off && e[2] == 4) return v;
    }
    return 0;
}

/* OBJ_ADVISOR: the way the Read slot of the faction's intelligence post command finds one, but
 * through the whole list, which is bounded, and then the question its own screen asks before it
 * shows one: may(politics, advisor, look at the price, look past full slots, 0). An advisor holds
 * its idea at +0x10, whose symbol is at +0x18; its slot is an engine string. */
enum { ADVISORS_MAX = 1024 };
static void *advisor_of(uint32_t tag, uint32_t sym, const char *slot, uint32_t country_rva,
                        uint64_t shape, const char **why) {
    typedef char *(*country_t)(const uint32_t *tag);
    typedef uint8_t (*may_t)(void *politics, void *advisor, uint8_t, uint8_t, uint8_t);
    const uint32_t may = (uint32_t)shape, politics_at = (shape >> 32) & 0xffff,
                   list_at = (shape >> 48) & 0xff, slot_at = (shape >> 56) & 0xff;
    if (!in_text(country_rva) || !in_text(may) || !politics_at || !list_at || !slot_at || !tag) {
        *why = "bad object"; return NULL;
    }
    char *country = ((country_t)RVA(country_rva))(&tag);
    char *politics = country ? *(char **)(country + politics_at) : NULL;
    if (!politics) { *why = "the country finds nothing in the game"; return NULL; }
    char *const *list = *(char *const **)(politics + list_at);
    int32_t count; memcpy(&count, politics + list_at + 0xc, 4);
    if (count < 0 || count > ADVISORS_MAX || (count && !list)) {
        *why = "the country's advisors could not be read"; return NULL;
    }
    const size_t len = strlen(slot);
    void *found = NULL;
    for (int32_t i = 0; i < count; i++) {
        char *one = list[i], *idea = one ? *(char **)(one + 0x10) : NULL;
        uint32_t has = NO_SYMBOL;
        if (idea) memcpy(&has, idea + 0x18, 4);
        if (has != sym) continue;
        uint64_t size, room;
        memcpy(&size, one + slot_at + 0x10, 8); memcpy(&room, one + slot_at + 0x18, 8);
        const char *text = room > 15 ? *(const char **)(one + slot_at) : one + slot_at;
        if (size != len || !text || memcmp(text, slot, len)) continue;
        if (found) { *why = "two of the country's advisors have that name"; return NULL; }
        found = one;
    }
    if (!found) { *why = "the country has no such advisor"; return NULL; }
    if (!((may_t)RVA(may))(politics, found, 0, 1, 0)) {
        *why = "the game does not offer that advisor now"; return NULL;
    }
    return found;
}

/* One object of a FLAG_OBJECTS recipe into *out; 0 with *why when it is not there. */
static int find_object(const cmd_t *c, uint32_t names_at, uint64_t a, uint64_t b, uint64_t s,
                       found_t *out, const char **why) {
    typedef void *(*getter_t)(void);
    typedef void *(*find_t)(void *db, uint32_t sym);
    char *game = *(char **)RVA(LLMB_GAME_GLOBAL_RVA);
    const uint32_t kind = a & 0xff, id = (uint32_t)(a >> 32), nonzero = (a >> 24) & 0xff;
    const uint32_t lo = (uint32_t)b, hi = (uint32_t)(b >> 32);
    void *p = NULL;
    out->offset = (a >> 8) & 0xffff; out->width = kind == OBJ_SYMBOL ? 4 : 8;
    if (out->offset < 0x28 || out->offset + out->width > c->r.size) {
        *why = "an object's field is out of bounds"; return 0;
    }
    if (kind == OBJ_STATE) {
        const uint32_t arr = s & 0xffff, cnt = (s >> 16) & 0xffff;
        int32_t count; memcpy(&count, game + cnt, 4);
        void **states; memcpy(&states, game + arr, sizeof states);
        if (states && id >= 1 && id < (uint32_t)(count > 0 ? count : 0)) p = states[id];
        if (!p) { *why = "the state finds nothing in the game"; return 0; }
    } else if (kind == OBJ_PROVINCE) {
        if (s > 1) { *why = "bad object"; return 0; }
        p = province_of(game, (uint32_t)s, id);
        if (!p) { *why = "the province finds nothing in the game"; return 0; }
    } else if (kind >= OBJ_MAPPED && kind <= OBJ_ADVISOR) {
        if (id < names_at || id >= c->blob_len || !c->r.blob[id]
            || !memchr(c->r.blob + id, 0, c->blob_len - id)) {
            *why = "an object's name is not in the recipe"; return 0;
        }
        const char *name = (const char *)c->r.blob + id;
        const uint32_t sym = symbol_of(kind == OBJ_FOUND ? (uint32_t)s : lo, name);
        if (sym == NO_SYMBOL) { *why = "a name finds nothing in the game"; return 0; }
        if (kind == OBJ_SYMBOL) { out->value = sym; return 1; }
        if (kind == OBJ_ADVISOR) {
            const char *slot = name + strlen(name) + 1;
            const size_t at = (size_t)((const uint8_t *)slot - c->r.blob);
            if (at >= c->blob_len || !*slot || !memchr(slot, 0, c->blob_len - at)) {
                *why = "an object's name is not in the recipe"; return 0;
            }
            p = advisor_of(field_value(&c->r, names_at / 8, nonzero), sym, slot, hi, s, why);
            if (!p) return 0;
            out->value = (uint64_t)(uintptr_t)p;
            return 1;
        }
        if (kind == OBJ_MAPPED) {
            if (in_text(hi) || hi < 0x1000 || (uint64_t)hi + 8 > g_image_size) {
                *why = "bad object"; return 0;
            }
            const char *db = *(const char *const *)RVA(hi);
            p = db ? mapped(db, sym, s) : NULL;
        } else {
            if (!in_text(lo) || !in_text(hi)) { *why = "bad object"; return 0; }
            void *db = ((getter_t)RVA(lo))();
            p = db ? ((find_t)RVA(hi))(db, sym) : NULL;
            if (p && nonzero && !((const uint8_t *)p)[nonzero]) p = NULL;
        }
        if (!p) { *why = "a name finds nothing in the game"; return 0; }
    } else { *why = "bad object"; return 0; }
    out->value = (uint64_t)(uintptr_t)p;
    return 1;
}

/* FLAG_RESOLVE (#1447): three more arguments after the objects.
 *   a: the slot's RVA (bits 0-31), the pointer field it fills (32-47), the 4-byte symbol field it
 *      reads (48-63)      b, c: the slot's first 16 bytes
 * The slot must be the one the command's vtable holds at RESOLVE_SLOT and start with those bytes.
 * It is called once the fields and objects are in, before the command's own check, as the game
 * calls it on a received command after its Read slot. What it leaves in the pointer field must be
 * a unit type (its byte at +0x10 set) whose symbol, at +8, is the one asked for:
 * CDeployAirWingCommand's slot 8 (0x11f1370 in 1.20.2.1) looks in the country's own list and then
 * falls back to the game's whole unit table, whose first entry answers a name it does not know. */
enum { RESOLVE_SLOT = 8, RESOLVE_SYMBOL_AT = 8, RESOLVE_VALID_AT = 0x10 };
static int resolve_slot(void *obj, uint32_t size, uint64_t a, uint64_t b, uint64_t s,
                        const char **why) {
    typedef void (*slot_t)(void *cmd);
    const uint32_t rva = (uint32_t)a, ptr_at = (a >> 32) & 0xffff, sym_at = (a >> 48) & 0xffff;
    if (!in_text(rva) || ptr_at < 0x28 || ptr_at + 8 > size || sym_at < 0x28 || sym_at + 4 > size) {
        *why = "bad resolve"; return 0;
    }
    void *const *vt = *(void *const *const *)obj;
    if (vt[RESOLVE_SLOT] != RVA(rva)) { *why = "the resolve slot is not the command's"; return 0; }
    uint8_t want[16];
    memcpy(want, &b, 8); memcpy(want + 8, &s, 8);
    if (memcmp(RVA(rva), want, sizeof want) != 0) {
        *why = "the resolve slot's first bytes do not match"; return 0;
    }
    ((slot_t)RVA(rva))(obj);
    const uint8_t *p;
    memcpy(&p, (const char *)obj + ptr_at, 8);
    uint32_t got = 0, asked;
    if (p) memcpy(&got, p + RESOLVE_SYMBOL_AT, 4);
    memcpy(&asked, (const char *)obj + sym_at, 4);
    if (!p || got != asked || !p[RESOLVE_VALID_AT]) {
        *why = "the game finds no such unit type"; return 0;
    }
    return 1;
}

static void *build_objects(const cmd_t *c, const char **why) {
    const recipe3_t *r = &c->r;
    found_t found[3];
    const uint32_t resolve = (r->flags & FLAG_RESOLVE) ? 3 : 0;
    const uint32_t argc = r->argc >= resolve ? r->argc - resolve : 0;
    const uint32_t n = argc ? (argc - 1) / 3 : 0;
    if (c->wire != 4 || argc < 4 || argc > 10 || (argc - 1) % 3) {
        *why = "an object recipe has one to three objects"; return NULL;
    }
    for (uint32_t i = 0; i < r->argc; i++)
        if (r->kind[i] != ARG_IMM) { *why = "an object recipe has plain arguments"; return NULL; }
    if (r->arg[0] > c->blob_len / 8) { *why = "bad object recipe"; return NULL; }
    if (check_path() != CHECK_WRAPPER) { *why = "not on the game's main thread"; return NULL; }
    if (!*(void **)RVA(LLMB_GAME_GLOBAL_RVA)) { *why = "no game yet"; return NULL; }
    for (uint32_t i = 0; i < n; i++)
        if (!find_object(c, (uint32_t)r->arg[0] * 8, r->arg[1 + 3 * i], r->arg[2 + 3 * i],
                         r->arg[3 + 3 * i], &found[i], why)) return NULL;
    void *obj = ((factory_t)RVA(r->ctor_rva))();
    if (!obj) { *why = "factory returned null"; return NULL; }
    cmd_t plain = *c;
    plain.blob_len = (uint32_t)r->arg[0] * 8;           /* the names are not field entries */
    if (!apply_fields(obj, &plain)) {
        (*(dtor_t **)obj)[0](obj, 1);
        *why = "field write out of bounds"; return NULL;
    }
    for (uint32_t i = 0; i < n; i++)
        memcpy((char *)obj + found[i].offset, &found[i].value, found[i].width);
    if (resolve && !resolve_slot(obj, r->size, r->arg[argc], r->arg[argc + 1], r->arg[argc + 2], why)) {
        (*(dtor_t **)obj)[0](obj, 1);
        return NULL;
    }
    return obj;
}

/* FLAG_HOLD (#1074): one country's own AI modules stand still while the LLM has their job.
 *
 * The engine calls each AI module of a country through its vtable (slots 13 to 17: hourly,
 * daily, weekly, monthly, yearly), and an LLM country is an AI country to it, so the operatives'
 * module moves the spies the LLM placed and the operations' module cancels what the LLM planned.
 * No script switches a module off for one country. So the slots named by the recipe are swapped
 * for ours, as Present is: ours returns at once when the module's country is held, else calls the
 * game's own function. Nothing else of that country's AI changes, and no other country's.
 *   arg0 the country (tag index)      arg1 seconds to hold it (0: let go now)
 *   arg2 the engine's getter of a module's country (RVA), and in the high half where a module
 *        keeps its owner (bits 32-47) and where a country keeps its tag (48-63)
 *   arg3.. one per slot: the class's vtable (RVA) and the slot's index in the high half
 * A hold ends by itself: a harness that is gone does not leave the country without a service. The
 * modules may run on the engine's worker threads, so what ours reads is written whole and never
 * freed: a slot is taken once and stays ours, passing through, for the rest of the process. */
#define HOLD_SLOTS 32
#define HOLD_TAGS 2048
typedef uint64_t (*module_t)(void *self, uint64_t b, uint64_t c, uint64_t d);
typedef struct {
    void **slot; module_t orig; uint32_t country_rva; uint16_t owner, tag;
    volatile LONG64 until[HOLD_TAGS];       /* GetTickCount64 at which the hold ends, per tag */
    volatile LONG skipped[HOLD_TAGS];
} hold_t;
static hold_t g_hold[HOLD_SLOTS];
static volatile LONG g_holds;

static uint64_t held_call(uint32_t index, void *self, uint64_t b, uint64_t c, uint64_t d) {
    typedef char *(*country_t)(void *owner);
    void **slot = *(void ***)self + index;
    const LONG n = g_holds;
    for (LONG i = 0; i < n; i++) {
        hold_t *h = &g_hold[i];
        if (h->slot != slot) continue;
        void *owner = *(void **)((char *)self + h->owner);
        char *country = owner ? ((country_t)RVA(h->country_rva))(owner) : NULL;
        int32_t tag = 0;
        if (country) memcpy(&tag, country + h->tag, 4);
        if (tag > 0 && tag < HOLD_TAGS && (LONG64)GetTickCount64() < h->until[tag]) {
            InterlockedIncrement(&h->skipped[tag]);
            return 0;
        }
        return h->orig(self, b, c, d);
    }
    return 0;       /* not reached: a slot is listed before it is swapped */
}
#define HELD(k) static uint64_t held_##k(void *s, uint64_t b, uint64_t c, uint64_t d) \
    { return held_call(k, s, b, c, d); }
HELD(13) HELD(14) HELD(15) HELD(16) HELD(17)
static const module_t HELD_BY_SLOT[] = {held_13, held_14, held_15, held_16, held_17};

/* The entry of one module slot, the slot taken when it is not ours yet. */
static hold_t *hold_slot(uint32_t vtable, uint32_t index, uint64_t how, const char **why) {
    if (index < 13 || index > 17 || (vtable & 7) || vtable < 0x1000 || in_text(vtable)
        || (uint64_t)vtable + 8 * index + 8 > g_image_size
        || !in_text((uint32_t)how)) { *why = "bad module slot"; return NULL; }
    void **slot = (void **)RVA(vtable) + index;
    for (LONG i = 0; i < g_holds; i++) if (g_hold[i].slot == slot) return &g_hold[i];
    if (g_holds >= HOLD_SLOTS) { *why = "no room for another module"; return NULL; }
    const uintptr_t at = (uintptr_t)*slot - (uintptr_t)g_base;
    if (!in_text(at)) { *why = "the module slot is not a function of the game"; return NULL; }
    hold_t *h = &g_hold[g_holds];
    h->slot = slot; h->orig = (module_t)*slot; h->country_rva = (uint32_t)how;
    h->owner = (uint16_t)(how >> 32); h->tag = (uint16_t)(how >> 48);
    DWORD old, unused;
    if (!VirtualProtect(slot, sizeof *slot, PAGE_READWRITE, &old)) {
        *why = "the module slot could not be written"; return NULL;
    }
    InterlockedIncrement(&g_holds);         /* listed first: a call that lands now finds it */
    InterlockedExchangePointer(slot, (void *)HELD_BY_SLOT[index - 13]);
    if (!VirtualProtect(slot, sizeof *slot, old, &unused))
        llmb_log("VirtualProtect could not restore a module slot's protection: %lu", GetLastError());
    return h;
}

static void hold_modules(const cmd_t *c, int paused, int speed) {
    const recipe3_t *r = &c->r;
    const char *why = NULL;
    hold_t *mine[MAX_ARGS];
    if (r->flags != FLAG_HOLD || c->wire != 4 || r->argc < 4 || r->argc > MAX_ARGS || !r->arg[0]
        || r->arg[0] >= HOLD_TAGS || r->arg[1] > 86400) why = "bad hold recipe";
    else if (!*(void **)RVA(LLMB_GAME_GLOBAL_RVA)) why = "no game yet";
    else if (check_path() != CHECK_WRAPPER) why = "not on the game's main thread";
    for (uint32_t i = 0; !why && i < r->argc; i++)
        if (r->kind[i] != ARG_IMM) why = "bad hold recipe";
    for (uint32_t i = 3; !why && i < r->argc; i++)
        mine[i] = hold_slot((uint32_t)r->arg[i], (uint32_t)(r->arg[i] >> 32), r->arg[2], &why);
    if (why) { llmb_log("LLMB|v5|dll|refused|seq=%u|%s", r->seq, why); return; }
    const LONG64 until = r->arg[1] ? (LONG64)(GetTickCount64() + r->arg[1] * 1000) : 0;
    long skipped = 0;
    for (uint32_t i = 3; i < r->argc; i++) {
        InterlockedExchange64(&mine[i]->until[r->arg[0]], until);
        skipped += mine[i]->skipped[r->arg[0]];
    }
    llmb_log("LLMB|v5|dll|ack|seq=%u|ctor=0x0|posted=1|guard=0|hold=%u|skipped=%ld|check=%s|lax=%d"
             "|us=0|paused=%d|speed=%d", r->seq, r->arg[1] ? r->argc - 3 : 0, skipped,
             CHECK_NAME[check_path()], class_byte(), paused, speed);
}

/* FLAG_CALL_HOLD (#1120, #1293): one piece of one country's AI stands still while the LLM does
 * that work. First the raid AI:
 *
 * The raid AI (0x1b0f360 in 1.20.2.1) is not a module with a vtable slot of its own: the
 * military minister's hourly update (CAIMilitaryMinister slot 13, 0x1153510) calls it directly,
 * at 0x11536ab, for every AI country, and an LLM country is one to the engine. Once a day it
 * cancels a raid it scores at zero, cancels raids to make room for one it likes better, launches
 * a prepared raid on its own, and plans raids of its own with the country's command power. None
 * of that may happen to an LLM's raids. So that one call is pointed at ours, through a jump
 * placed within reach of the call: ours returns at once when the country the raid AI works for is
 * held, else calls the game's own function. Every other country's raid AI runs as before, and
 * nothing else of the held country's AI changes.
 * #1293: two more calls are held the same way, each with its own slot, jump and leases: the
 * scientist pass (0x1c3234d calls 0x1c3cae0) and the start of a project (0x1f73acc calls
 * 0x1f73ca0, which answers whether it started one; ours answers 0, no). Ours passes the callee's
 * four register arguments on and gives its answer back.
 *   arg0 the country (tag index)      arg1 seconds to hold it (0: let go now)
 *   arg2 the call site (RVA, low half) and the function it calls (RVA, high half)
 *   arg3 where the callee's first argument keeps its country's tag
 *   blob the callee's first 8 bytes, as read from the executable
 * Nothing is patched unless the call site is a call to that function and the function starts
 * with those bytes. The original call is written back when no country is held any longer:
 * on a release, when the last hold lapses (a harness that is gone gives the raids back to the
 * game's AI), and when the DLL is unloaded. The jump is never freed: a call that took it just
 * before the call was written back still finds it. */
#define CALL_TAGS 2048
#define CALL_SIG 8
#define CALL_SITES 3
typedef uint64_t (*callee_t)(void *self, void *b, void *c, void *d);
typedef struct {
    uint8_t *site;              /* the call instruction, once checked */
    callee_t target;
    int32_t orig_rel;
    uint32_t site_rva, target_rva, tag_off;
    uint8_t *jump;
    volatile LONG patched;
    volatile LONG64 until[CALL_TAGS];   /* GetTickCount64 at which the hold ends, per tag */
    volatile LONG skipped[CALL_TAGS];
} call_t;
static call_t g_calls[CALL_SITES];
static SRWLOCK g_call_lock;             /* static: zero, so it starts as SRWLOCK_INIT */

static int call_any_held(const call_t *h, LONG64 now) {
    for (int i = 1; i < CALL_TAGS; i++) if (now < h->until[i]) return 1;
    return 0;
}

/* Every other thread of the process stopped, or let go again. A call whose operand is not 4-byte
 * aligned can straddle what the processor fetches at once, so a thread running it could see half
 * of the new target: it is written while no thread runs. A stopped thread stands before or after
 * the call, never in it, and reads the code anew when it goes on. Between the two calls nothing
 * may take a lock (a stopped thread may hold it): system calls only. */
#define CALL_THREADS 1024
static HANDLE g_stopped[CALL_THREADS];
/* Handles to every other thread, in g_stopped; how many, or -1. ntdll walks this process's threads
 * alone; the documented snapshot lists the whole machine's (some 150 ms on a busy one, on the
 * game's main thread), so it is only the fallback. */
typedef LONG (NTAPI *next_thread_t)(HANDLE process, HANDLE thread, ACCESS_MASK access, ULONG attributes,
                                    ULONG flags, HANDLE *next);
static int call_threads(void) {
    const DWORD access = THREAD_SUSPEND_RESUME | THREAD_GET_CONTEXT, me = GetCurrentThreadId();
    int n = 0, full = 0;
    next_thread_t next = (next_thread_t)(void *)GetProcAddress(GetModuleHandleW(L"ntdll.dll"), "NtGetNextThread");
    if (next) {
        HANDLE at = NULL, t = NULL;
        while (next(GetCurrentProcess(), at, access | THREAD_QUERY_LIMITED_INFORMATION, 0, 0, &t) >= 0) {
            if (at && GetThreadId(at) == me) CloseHandle(at);       /* ours only served the walk */
            at = t;
            if (GetThreadId(t) == me) continue;
            if (n == CALL_THREADS) { full = 1; CloseHandle(t); break; }
            g_stopped[n++] = t;
        }
        if (at && !full && GetThreadId(at) == me) CloseHandle(at);
    } else {
        const DWORD pid = GetCurrentProcessId();
        HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0);
        if (snap == INVALID_HANDLE_VALUE) return -1;
        THREADENTRY32 e; e.dwSize = sizeof e;
        if (Thread32First(snap, &e)) do {
            if (e.th32OwnerProcessID != pid || e.th32ThreadID == me) continue;
            if (n == CALL_THREADS) { full = 1; break; }
            HANDLE t = OpenThread(access, FALSE, e.th32ThreadID);
            if (t) g_stopped[n++] = t;
        } while (Thread32Next(snap, &e));
        CloseHandle(snap);
    }
    if (full) { while (n) CloseHandle(g_stopped[--n]); return -1; }
    return n;
}
static int call_stop_threads(void) {
    const int n = call_threads();
    for (int i = 0; i < n; i++) {
        if (SuspendThread(g_stopped[i]) == (DWORD)-1) { CloseHandle(g_stopped[i]); g_stopped[i] = NULL; continue; }
        CONTEXT at; at.ContextFlags = CONTEXT_CONTROL;
        GetThreadContext(g_stopped[i], &at);        /* returns once the thread really stands */
    }
    return n;
}
static void call_go_threads(int n) {
    for (int i = 0; i < n; i++) if (g_stopped[i]) { ResumeThread(g_stopped[i]); CloseHandle(g_stopped[i]); }
}

/* The call's operand, written whole. Aligned: a thread running the call sees the old or the new
 * target, never half of each. Not aligned: written while every other thread stands still. */
static int site_write(uint8_t *site, int32_t rel) {
    int32_t *at = (int32_t *)(site + 1);
    const int aligned = !((uintptr_t)at & 3);
    DWORD old, unused, error = 0;
    if (!VirtualProtect(at, 4, PAGE_EXECUTE_READWRITE, &old)) return 0;
    const int n = aligned ? 0 : call_stop_threads();
    if (n >= 0) {
        InterlockedExchange((volatile LONG *)at, rel);
        FlushInstructionCache(GetCurrentProcess(), site, 5);
        call_go_threads(n);
    }
    if (!VirtualProtect(at, 4, old, &unused)) error = GetLastError();
    if (error) llmb_log("VirtualProtect could not restore a held call's protection: %lu", error);
    return n >= 0;
}
static int call_write(call_t *h, int32_t rel) { return site_write(h->site, rel); }

/* Write the original call back, if it is ours now. Asked again under the lock whether a country is
 * held (`always` does not ask): a hold can arrive between the caller's look and this. */
static void call_restore(call_t *h, int always, const char *why) {
    AcquireSRWLockExclusive(&g_call_lock);
    if (h->patched && (always || !call_any_held(h, (LONG64)GetTickCount64()))
        && call_write(h, h->orig_rel)) {
        InterlockedExchange(&h->patched, 0);
        llmb_log("LLMB|v5|dll|note|the held call at 0x%x is the game's own again (%s)", h->site_rva, why);
    }
    ReleaseSRWLockExclusive(&g_call_lock);
}

static uint64_t call_run(call_t *h, void *self, void *b, void *c, void *d) {
    int32_t tag = 0;
    if (self) memcpy(&tag, (char *)self + h->tag_off, 4);
    const LONG64 now = (LONG64)GetTickCount64();
    if (tag > 0 && tag < CALL_TAGS && now < h->until[tag]) {
        InterlockedIncrement(&h->skipped[tag]);
        return 0;
    }
    const uint64_t got = h->target(self, b, c, d);
    if (!call_any_held(h, now)) call_restore(h, 0, "every hold lapsed");
    return got;
}
static uint64_t call_held0(void *self, void *b, void *c, void *d) { return call_run(&g_calls[0], self, b, c, d); }
static uint64_t call_held1(void *self, void *b, void *c, void *d) { return call_run(&g_calls[1], self, b, c, d); }
static uint64_t call_held2(void *self, void *b, void *c, void *d) { return call_run(&g_calls[2], self, b, c, d); }
static const callee_t CALL_HELD[CALL_SITES] = {call_held0, call_held1, call_held2};

/* A page within a rel32 of the call site, holding `mov rax, <ours>; jmp rax`. */
static uint8_t *call_jump(uint8_t *site, callee_t ours) {
    SYSTEM_INFO si; GetSystemInfo(&si);
    const uintptr_t gran = si.dwAllocationGranularity, base = (uintptr_t)site & ~(gran - 1);
    for (uintptr_t d = gran; d < 0x70000000u; d += gran)
        for (int side = 0; side < 2; side++) {
            if (!side && base < d) continue;
            uint8_t *p = VirtualAlloc((void *)(side ? base + d : base - d), si.dwPageSize,
                                      MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
            if (!p) continue;
            const uint64_t to = (uint64_t)(uintptr_t)ours;
            p[0] = 0x48; p[1] = 0xb8; memcpy(p + 2, &to, 8); p[10] = 0xff; p[11] = 0xe0;
            DWORD old;
            if (!VirtualProtect(p, si.dwPageSize, PAGE_EXECUTE_READ, &old)) {
                VirtualFree(p, 0, MEM_RELEASE); return NULL;
            }
            FlushInstructionCache(GetCurrentProcess(), p, 12);
            return p;
        }
    return NULL;
}

/* The slot of this call site, checked against the recipe once, under the lock; NULL and `why`
 * when it may not be patched. */
static call_t *call_check(uint32_t site, uint32_t target, uint32_t tag_off, const uint8_t *sig,
                          const char **why) {
    int i = 0;
    while (i < CALL_SITES && g_calls[i].site && g_calls[i].site_rva != site) i++;
    if (i == CALL_SITES) { *why = "too many calls are held already"; return NULL; }
    call_t *h = &g_calls[i];
    if (h->site) {
        if (target == h->target_rva && tag_off == h->tag_off) return h;
        *why = "this call is held already for another function";
        return NULL;
    }
    uint8_t *at = RVA(site);
    int32_t rel; memcpy(&rel, at + 1, 4);
    if (memcmp(RVA(target), sig, CALL_SIG) != 0)
        *why = "the called function's first bytes are not the recipe's (another game build?)";
    else if (at[0] != 0xe8) *why = "the call site is not a call (another game build?)";
    else if ((uintptr_t)(at + 5) + (intptr_t)rel != (uintptr_t)RVA(target))
        *why = "the call site does not call that function (another game build?)";
    if (*why) return NULL;
    uint8_t *jump = h->jump ? h->jump : call_jump(at, CALL_HELD[i]);
    const intptr_t to = (intptr_t)jump - (intptr_t)(at + 5);
    if (!jump || to != (int32_t)to) { *why = "no page within reach of the call"; return NULL; }
    h->jump = jump; h->orig_rel = rel; h->target = (callee_t)RVA(target);
    h->site_rva = site; h->target_rva = target; h->tag_off = tag_off;
    h->site = at;
    return h;
}

static void hold_call(const cmd_t *c, int paused, int speed) {
    const recipe3_t *r = &c->r;
    const char *why = NULL;
    const uint32_t site = (uint32_t)r->arg[2], target = (uint32_t)(r->arg[2] >> 32);
    if (r->flags != FLAG_CALL_HOLD || c->wire != 4 || r->argc != 4 || !r->arg[0]
        || r->arg[0] >= CALL_TAGS || r->arg[1] > 86400 || r->arg[3] > 0x1000)
        why = "bad call hold recipe";
    for (uint32_t i = 0; !why && i < r->argc; i++)
        if (r->kind[i] != ARG_IMM) why = "bad call hold recipe";
    if (!why && !*(void **)RVA(LLMB_GAME_GLOBAL_RVA)) why = "no game yet";
    else if (!why && check_path() != CHECK_WRAPPER) why = "not on the game's main thread";
    else if (!why && (!in_text(site) || !in_text(target) || site + 5 > g_text_hi
                      || target + CALL_SIG > g_text_hi))
        why = "the call site or its function is not in the game's code";
    if (why) { llmb_log("LLMB|v5|dll|refused|seq=%u|%s", r->seq, why); return; }
    const uint32_t tag = (uint32_t)r->arg[0];
    AcquireSRWLockExclusive(&g_call_lock);
    call_t *h = call_check(site, target, (uint32_t)r->arg[3], r->blob, &why);
    if (h) {
        InterlockedExchange64(&h->until[tag], r->arg[1]
                              ? (LONG64)(GetTickCount64() + r->arg[1] * 1000) : 0);
        if (r->arg[1] && !h->patched) {
            const int32_t to = (int32_t)((intptr_t)h->jump - (intptr_t)(h->site + 5));
            if (call_write(h, to)) InterlockedExchange(&h->patched, 1);
            else { InterlockedExchange64(&h->until[tag], 0); why = "the call site could not be written"; }
        }
    }
    ReleaseSRWLockExclusive(&g_call_lock);
    if (why) { llmb_log("LLMB|v5|dll|refused|seq=%u|%s", r->seq, why); return; }
    if (!r->arg[1] && !call_any_held(h, (LONG64)GetTickCount64())) call_restore(h, 0, "released");
    llmb_log("LLMB|v5|dll|ack|seq=%u|ctor=0x0|posted=1|guard=0|callhold=%d|patched=%ld|skipped=%ld"
             "|check=%s|lax=%d|us=0|paused=%d|speed=%d", r->seq, r->arg[1] ? 1 : 0, h->patched,
             h->skipped[tag], CHECK_NAME[check_path()], class_byte(), paused, speed);
}

/* FLAG_AI_FILTER (#1275): the game's AI may not order the fleets and wings the LLM holds.
 *
 * Every naval and air order the AI gives goes through one function (0x2b6be0 in 1.20.2.1), which
 * asks the command whether it is valid (its vtable slot 9, called at 0x2b6cd1, so the call
 * returns to 0x2b6cd4) and, when it is not, logs "AI tried to post an invalid command" and frees
 * it. So slot 9 of the naval and air command classes is swapped for ours: when the call comes from
 * that one site and the command names a held unit, ours answers "not valid"; else it calls the
 * class's own function with the same arguments and returns what it returns. The player's orders,
 * ours (they go through the session post, another return address) and every other country's AI
 * pass through unchanged. Nothing of the held country's AI is stopped but the orders it would give
 * the held units.
 *   arg0 the operation (low byte) and the country (tag index, bits 16-31)
 *   install  arg1 the AI post's call site (RVA); then per class two arguments: the vtable (RVA,
 *            low half) and its slot 9's function (RVA, high half); where the command keeps its
 *            units (offset, low 16 bits) and how (0 an array of handles, 1 one handle; bits 16-23).
 *            blob: the call site's 5 bytes, then from byte 8 each function's first 8 bytes. A class
 *            is taken only when its slot holds that function and the function starts so.
 *   list     arg1 seconds to hold (the lease), arg2 chunk | total << 8 | count << 16 | gen << 32;
 *            blob: count handles ({type, id}, 8 bytes each). The country's list is replaced when
 *            the last chunk of one generation is in, all at once.
 *   release  the country's list goes (country 0: every country's); when no country is held any
 *            longer the classes' own functions go back in their slots.
 *   request  (#1294) one more class, the answer to a diplomatic request: arg1 the call site again,
 *            arg2 the vtable and its slot 9's function, arg3 the recipient's offset in the command
 *            (low 16 bits; the request's handle follows it) and the engine's function that finds
 *            an object by its handle (RVA, high half), arg4 where the request keeps its action and
 *            the action its sender, recipient, kind and answer (8 bits each, from the lowest).
 *            blob: the call site's 5 bytes, from byte 8 the check's, from byte 16 the finder's.
 *            In a country's list a handle {0xffffffff, sender's tag index} holds its AI's answer
 *            to every request of that sender, {0xfffffffe, kind} its answer to every request of
 *            that kind (#1329), and a request's own handle lets that one through.
 *   direct   (#1490) the checks the engine calls by address, past the slot: the daily theatre
 *            update (0xc495d0, 0xc4c510) builds its wing orders on its stack, calls their check
 *            and, when that answers yes, carries them out at once. Per site two arguments: the
 *            call (RVA, low half) and the check it calls (RVA, high half); where the command
 *            keeps its units and how, as a class has them. blob: per site its first 8 bytes,
 *            then the check's. The call is ours while the slots are: for a held unit it answers
 *            "not valid", for every other it calls the check and returns its answer.
 * Bits 24-31 of a class's or a site's second argument are flags. AIF_SPLIT (#1490): the command
 * is one plain list of units and a setting for all of them, so the held ones are taken out of the
 * list and the others get the order. Without the flag a command that names a held unit is dropped
 * whole, and counted (`mixed`) when it names another unit too.
 * Ours runs on whatever thread the AI runs on: it allocates nothing, logs nothing and calls
 * nothing of the game but the class's own function, and writes nothing but its counts and, for a
 * split class, the command's own list. It reads one table pointer; a table is never
 * written after it is published, and the pool it comes from is reused only after AIF_POOL - 1
 * later publications, each from one pipe message on the main thread. A lease ends by itself: a
 * harness that is gone gives the units back to the game's AI. */
#define AIF_CLASSES 48
#define AIF_SITES 8
#define AIF_MAX 512
#define AIF_POOL 32
#define AIF_PER_CHUNK 15
#define AIF_TAGS 2048
#define AIF_SIG 8
enum { AIF_INSTALL = 1, AIF_LIST = 2, AIF_RELEASE = 3, AIF_REQUESTS = 4, AIF_DIRECT = 5, AIF_LOG = 6 };
enum { AIF_ARRAY = 0, AIF_ONE = 1, AIF_REQUEST = 2, AIF_COUNTRY = 3 };
#define AIF_SPLIT 1u                /* a flag: the command is one plain list of units (#1490) */
/* What an AI command is to the held list: it names no held unit; held ones only (or it is read
 * whole); held and other ones, and is dropped whole; held ones, which were taken out of it. */
enum { AF_FREE = 0, AF_HELD = 1, AF_MIXED = 2, AF_CUT = 3 };
#define AIF_SENDER 0xffffffffu
#define AIF_KIND 0xfffffffeu       /* | kind << 32: the requests of that kind, whoever sends them (#1329) */
#define AIF_OWN 0xfffffffdu        /* | tag << 32: every AI command of a class read by country (#1473) */
typedef uint64_t (*af_check_t)(void *cmd, uint64_t b, uint64_t c, uint64_t d);
typedef struct { uint64_t handle; int32_t tag; int32_t pad; } af_entry_t;
typedef struct { LONG n; af_entry_t e[AIF_MAX]; } af_table_t;
typedef struct {
    void *vtable; void **slot; af_check_t orig; uint16_t off; uint8_t how, flags;
    volatile LONG blocked, mixed, split;
    volatile LONG log;                      /* #1625: each AI command of the class is logged */
} af_class_t;
typedef struct {                            /* a check the engine calls by address (#1490) */
    uint8_t *site, *jump; af_check_t target; int32_t orig_rel; uint32_t site_rva;
    uint16_t off; uint8_t how, flags;
    volatile LONG patched, blocked, mixed, split;
} af_site_t;
static struct {
    af_class_t cls[AIF_CLASSES];
    af_site_t dir[AIF_SITES];
    volatile LONG classes, sites, armed;
    void *ret;                              /* where the AI post's call returns to */
    uint32_t site_rva;
    af_table_t *volatile table;
    af_table_t pool[AIF_POOL];
    uint32_t next;
    volatile LONG64 until[AIF_TAGS];
    /* the list being received: one country, one generation */
    int32_t s_tag; uint32_t s_gen, s_total; uint64_t s_seen; LONG s_n; uint64_t s_h[AIF_MAX];
} g_af;

/* #1625: which AI command of a logged class the filter saw, what it named and what became of it.
 * The AI's thread writes a slot of a ring and nothing else (no lock, no allocation, no log); the
 * main thread reads the ring once a frame and logs at most `cap` lines a minute, then how many it
 * left out and how many the ring lost to overrun. For the log only: nothing reads it back to the
 * harness or the LLM. */
#define AFL_RING 256                        /* a power of two */
#define AFL_UNITS 6
typedef struct {
    volatile LONG seq;                      /* the write's number + 1 once it is whole, else 0 */
    LONG cls; int32_t n; uint8_t verdict, pad[3];
    uint64_t at28, h[AFL_UNITS]; ULONGLONG t;
} afl_t;
static struct {
    afl_t e[AFL_RING];
    volatile LONG next;                     /* the AI's thread: the next write */
    LONG read, lines, cap, skipped, lost;   /* the main thread's */
    ULONGLONG minute;
} g_afl;

static afl_t *afl_begin(LONG cls, uint8_t how, uint16_t off, const char *cmd, LONG *number) {
    const LONG i = InterlockedIncrement(&g_afl.next) - 1;
    afl_t *e = &g_afl.e[i & (AFL_RING - 1)];
    InterlockedExchange(&e->seq, 0);
    e->cls = cls; e->n = 0; e->verdict = 0; e->t = GetTickCount64();
    memcpy(&e->at28, cmd + 0x28, 8);
    if (how == AIF_ONE) { memcpy(&e->h[0], cmd + off, 8); e->n = 1; }
    else if (how == AIF_ARRAY) {
        const garray_t *a = (const garray_t *)(cmd + off);
        if (a->data && a->count > 0 && a->count <= 4096) {
            e->n = a->count;
            memcpy(e->h, a->data, 8 * (size_t)(a->count < AFL_UNITS ? a->count : AFL_UNITS));
        }
    }
    *number = i;
    return e;
}

static void afl_end(afl_t *e, LONG number, int verdict) {
    e->verdict = (uint8_t)verdict;
    InterlockedExchange(&e->seq, number + 1);
}

static const char *const AFL_VERDICT[] = {"passed", "dropped", "dropped_mixed", "cut"};

/* Once a frame, on the game's main thread. */
static void afl_drain(void) {
    if (!g_afl.cap) return;
    const ULONGLONG now = GetTickCount64();
    if (now - g_afl.minute >= 60000) {
        if (g_afl.skipped || g_afl.lost)
            llmb_log("LLMB|v5|dll|aicmd|left_out=%ld|lost=%ld|cap=%ld", g_afl.skipped, g_afl.lost,
                     g_afl.cap);
        g_afl.minute = now; g_afl.lines = g_afl.skipped = g_afl.lost = 0;
    }
    const LONG next = g_afl.next;
    if (next - g_afl.read > AFL_RING) {
        g_afl.lost += next - g_afl.read - AFL_RING;
        g_afl.read = next - AFL_RING;
    }
    while (g_afl.read != next) {
        const afl_t *e = &g_afl.e[g_afl.read & (AFL_RING - 1)];
        if (e->seq != g_afl.read + 1) break;        /* still being written */
        if (g_afl.lines >= g_afl.cap) g_afl.skipped++;
        else if (e->cls >= 0 && e->cls < g_af.classes) {
            char units[AFL_UNITS * 24 + 8]; int u = 0;
            units[0] = 0;
            for (int j = 0; j < e->n && j < AFL_UNITS; j++)
                u += snprintf(units + u, sizeof units - (size_t)u, "%s%u:%u", j ? "," : "",
                              (uint32_t)e->h[j], (uint32_t)(e->h[j] >> 32));
            llmb_log("LLMB|v5|dll|aicmd|vt=0x%x|verdict=%s|n=%d|units=%s%s|at28=%u:%u|ms=%llu",
                     (uint32_t)((uintptr_t)g_af.cls[e->cls].vtable - (uintptr_t)g_base),
                     AFL_VERDICT[e->verdict & 3], e->n, units, e->n > AFL_UNITS ? ",..." : "",
                     (uint32_t)e->at28, (uint32_t)(e->at28 >> 32), e->t);
            g_afl.lines++;
        }
        g_afl.read++;
    }
}

static int af_named(const af_table_t *t, uint64_t h, LONG64 now) {
    for (LONG i = 0; i < t->n; i++)
        if (t->e[i].handle == h && now < g_af.until[t->e[i].tag]) return 1;
    return 0;
}

/* The requests whose answer was held back (#1294), for the harness to answer: written by the AI's
 * thread, logged once each by request_watch from the game's main thread, which also says when one
 * is over. The AI's thread never waits for the lock: it asks again an hour later. */
#define RQ_MAX 256
typedef void *(*rq_find_t)(const uint64_t *handle);
typedef struct { uint64_t h; int32_t to, from; uint32_t kind; LONG64 seen; int said; } rq_t;
static struct {
    SRWLOCK lock;
    rq_find_t find;
    uint8_t action, from, to, kind, answer;     /* where the request and its action keep them */
    rq_t e[RQ_MAX];
} g_rq;

/* The action of a request that still waits for `to`'s answer, or NULL; its answer in *answer. */
static const char *rq_action(uint64_t h, int32_t to, int32_t *answer) {
    const char *request = (uint32_t)h || (uint32_t)(h >> 32) ? g_rq.find(&h) : NULL;
    const char *action = request ? *(const char *const *)(request + g_rq.action) : NULL;
    int32_t is;
    if (!action) return NULL;
    memcpy(&is, action + g_rq.to, 4);
    if (is != to) return NULL;
    memcpy(answer, action + g_rq.answer, 4);
    return action;
}

static int rq_held(const af_table_t *t, const char *cmd, LONG64 now) {
    int32_t to, from, answer; uint32_t kind; uint64_t h;
    memcpy(&to, cmd, 4); memcpy(&h, cmd + 4, 8);
    if (to <= 0 || to >= AIF_TAGS || now >= g_af.until[to]) return 0;
    int any = 0;
    for (LONG i = 0; i < t->n; i++) {
        if (t->e[i].tag != to) continue;
        if (t->e[i].handle == h) return 0;
        any |= (uint32_t)t->e[i].handle >= AIF_KIND;
    }
    const char *action = any ? rq_action(h, to, &answer) : NULL;
    if (!action || answer) return 0;
    memcpy(&from, action + g_rq.from, 4); memcpy(&kind, action + g_rq.kind, 4);
    for (any = 0; any < t->n; any++)
        if (t->e[any].tag == to && (t->e[any].handle == ((uint64_t)(uint32_t)from << 32 | AIF_SENDER)
                                    || t->e[any].handle == ((uint64_t)kind << 32 | AIF_KIND))) break;
    if (any == t->n) return 0;
    if (TryAcquireSRWLockExclusive(&g_rq.lock)) {
        rq_t *at = NULL, *old = &g_rq.e[0];
        for (int i = 0; i < RQ_MAX; i++) {
            if (g_rq.e[i].h == h) { at = &g_rq.e[i]; break; }
            if (g_rq.e[i].seen < old->seen) old = &g_rq.e[i];
        }
        if (!at) { at = old; at->h = h; at->to = to; at->from = from; at->kind = kind; at->said = 0; }
        at->seen = now;
        ReleaseSRWLockExclusive(&g_rq.lock);
    }
    return 1;
}

/* Once a frame, on the game's main thread: a request held back is logged once (and again after
 * the country's list is renewed, for a harness that came later), and once more when it is over:
 * answer 1 declined, 2 accepted, -1 the request is gone. */
static void request_watch(void) {
    if (!g_rq.find || check_path() != CHECK_WRAPPER || !*(void **)RVA(LLMB_GAME_GLOBAL_RVA)) return;
    if (!TryAcquireSRWLockExclusive(&g_rq.lock)) return;
    for (int i = 0; i < RQ_MAX; i++) {
        rq_t *q = &g_rq.e[i];
        if (!q->h) continue;
        int32_t answer = 0;
        if (!rq_action(q->h, q->to, &answer)) answer = -1;
        if (q->said && !answer) continue;
        llmb_log("LLMB|v5|dll|request|to=%d|from=%d|kind=%u|type=%u|id=%u|answer=%d", q->to, q->from,
                 q->kind, (uint32_t)q->h, (uint32_t)(q->h >> 32), answer);
        if (answer) memset(q, 0, sizeof *q);
        else q->said = 1;
    }
    ReleaseSRWLockExclusive(&g_rq.lock);
}

static void rq_say_again(int32_t tag) {
    AcquireSRWLockExclusive(&g_rq.lock);
    for (int i = 0; i < RQ_MAX; i++) if (g_rq.e[i].to == tag) g_rq.e[i].said = 0;
    ReleaseSRWLockExclusive(&g_rq.lock);
}

/* AF_FREE, AF_HELD, AF_MIXED or AF_CUT. Only AF_CUT has written: the list at `off` then names
 * the units that are not held, in their order, and its count is theirs. */
static int af_held(uint8_t how, uint8_t flags, uint16_t off, char *cmd) {
    const af_table_t *t = g_af.table;
    if (!t || !t->n) return AF_FREE;
    const LONG64 now = (LONG64)GetTickCount64();
    if (how == AIF_REQUEST) return rq_held(t, cmd + off, now) ? AF_HELD : AF_FREE;
    if (how == AIF_ONE) {
        uint64_t h; memcpy(&h, cmd + off, 8);
        return af_named(t, h, now) ? AF_HELD : AF_FREE;
    }
    if (how == AIF_COUNTRY) {               /* the command's own country: held when its list has AIF_OWN */
        int32_t tag; memcpy(&tag, cmd + off, 4);
        return tag > 0 && tag < AIF_TAGS && af_named(t, (uint64_t)(uint32_t)tag << 32 | AIF_OWN, now)
            ? AF_HELD : AF_FREE;
    }
    garray_t *a = (garray_t *)(cmd + off);
    if (!a->data || a->count <= 0 || a->count > 4096) return AF_FREE;
    uint64_t *h = (uint64_t *)a->data;
    const int cut = flags & AIF_SPLIT;
    int32_t keep = 0;
    for (int32_t i = 0; i < a->count; i++) {
        if (af_named(t, h[i], now)) continue;
        if (cut) h[keep] = h[i];            /* nothing moves before the first held one */
        keep++;
    }
    if (keep == a->count) return AF_FREE;
    if (!keep) return AF_HELD;
    if (!cut) return AF_MIXED;
    a->count = keep;
    return AF_CUT;
}

static uint64_t af_valid(void *cmd, uint64_t b, uint64_t c, uint64_t d) {
    void *vt = *(void **)cmd;
    const LONG n = g_af.classes;
    for (LONG i = 0; i < n; i++) {
        af_class_t *k = &g_af.cls[i];
        if (k->vtable != vt) continue;
        if (__builtin_return_address(0) == g_af.ret) {
            LONG number = 0;            /* #1625: what it names, read before a cut changes it */
            afl_t *e = k->log ? afl_begin(i, k->how, k->off, (const char *)cmd, &number) : NULL;
            const int held = af_held(k->how, k->flags, k->off, (char *)cmd);
            if (e) afl_end(e, number, held);
            if (held == AF_CUT) InterlockedIncrement(&k->split);
            else if (held != AF_FREE) {
                if (held == AF_MIXED) InterlockedIncrement(&k->mixed);
                InterlockedIncrement(&k->blocked);
                return 0;
            }
        }
        return k->orig(cmd, b, c, d);
    }
    return 0;       /* not reached: a class is listed before its slot is swapped */
}

/* A direct check (#1490): every caller of this site is the game's own logic for its AI, so there
 * is no return address to ask. The same list, the same lease. */
static uint64_t af_direct(af_site_t *s, void *cmd, uint64_t b, uint64_t c, uint64_t d) {
    const int held = cmd ? af_held(s->how, s->flags, s->off, (char *)cmd) : AF_FREE;
    if (held == AF_CUT) InterlockedIncrement(&s->split);
    else if (held != AF_FREE) {
        if (held == AF_MIXED) InterlockedIncrement(&s->mixed);
        InterlockedIncrement(&s->blocked);
        return 0;
    }
    return s->target(cmd, b, c, d);
}
#define AF_DIRECT_FN(i) static uint64_t af_direct##i(void *cmd, uint64_t b, uint64_t c, uint64_t d) { \
    return af_direct(&g_af.dir[i], cmd, b, c, d); }
AF_DIRECT_FN(0) AF_DIRECT_FN(1) AF_DIRECT_FN(2) AF_DIRECT_FN(3)
AF_DIRECT_FN(4) AF_DIRECT_FN(5) AF_DIRECT_FN(6) AF_DIRECT_FN(7)
static const af_check_t AF_DIRECT[AIF_SITES] = {af_direct0, af_direct1, af_direct2, af_direct3,
                                                af_direct4, af_direct5, af_direct6, af_direct7};

static int af_write(void **slot, void *to) {
    DWORD old, unused;
    if (!VirtualProtect(slot, sizeof *slot, PAGE_READWRITE, &old)) return 0;
    InterlockedExchangePointer(slot, to);
    if (!VirtualProtect(slot, sizeof *slot, old, &unused))
        llmb_log("VirtualProtect could not restore a command slot's protection: %lu", GetLastError());
    return 1;
}

/* The direct checks follow the slots: ours (on) or the game's own call (off). Under the held
 * calls' lock: a call whose operand is not aligned is written while every other thread stands,
 * and a held call that lapses writes from the AI's thread. */
static void af_sites_arm(int on) {
    AcquireSRWLockExclusive(&g_call_lock);
    for (LONG i = 0; i < g_af.sites; i++) {
        af_site_t *s = &g_af.dir[i];
        if (!!s->patched == !!on) continue;
        const int32_t to = on ? (int32_t)((intptr_t)s->jump - (intptr_t)(s->site + 5)) : s->orig_rel;
        if (site_write(s->site, to)) InterlockedExchange(&s->patched, on);
        else llmb_log("LLMB|v5|dll|note|the direct check at 0x%x could not be written", s->site_rva);
    }
    ReleaseSRWLockExclusive(&g_call_lock);
}

/* Ours in every class's slot and at every direct check (on), or the game's own (off). */
static void af_arm(int on, const char *why) {
    if (!!g_af.armed == !!on) return;
    for (LONG i = 0; i < g_af.classes; i++)
        af_write(g_af.cls[i].slot, on ? (void *)af_valid : (void *)g_af.cls[i].orig);
    af_sites_arm(on);
    InterlockedExchange(&g_af.armed, on);
    if (!on) llmb_log("LLMB|v5|dll|note|the naval and air commands' checks are the game's own again (%s)", why);
}

static int af_any_held(LONG64 now) {
    for (int i = 1; i < AIF_TAGS; i++) if (now < g_af.until[i]) return 1;
    return 0;
}

/* Publish a table: the entries of every other country, then `n` of `tag`'s. */
static void af_publish(int32_t tag, const uint64_t *h, LONG n) {
    const af_table_t *old = g_af.table;
    af_table_t *t = &g_af.pool[g_af.next];
    g_af.next = (g_af.next + 1) % AIF_POOL;
    LONG k = 0;
    if (old) for (LONG i = 0; i < old->n; i++) if (old->e[i].tag != tag && k < AIF_MAX) t->e[k++] = old->e[i];
    for (LONG i = 0; i < n && k < AIF_MAX; i++) { t->e[k].handle = h[i]; t->e[k].tag = tag; t->e[k].pad = 0; k++; }
    t->n = k;
    InterlockedExchangePointer((void *volatile *)&g_af.table, t);
}

static LONG af_count(int32_t tag) {
    const af_table_t *t = g_af.table;
    LONG k = 0;
    if (t) for (LONG i = 0; i < t->n; i++) k += t->e[i].tag == tag;
    return k;
}

static long af_blocked(void) {
    long k = 0;
    for (LONG i = 0; i < g_af.classes; i++) k += g_af.cls[i].blocked;
    return k;
}

/* #1490: the commands dropped whole that named another unit too, the commands a held unit was
 * taken out of, and the orders dropped at the direct checks. */
static void af_counts(long *mixed, long *split, long *direct) {
    *mixed = *split = *direct = 0;
    for (LONG i = 0; i < g_af.classes; i++) { *mixed += g_af.cls[i].mixed; *split += g_af.cls[i].split; }
    for (LONG i = 0; i < g_af.sites; i++) {
        *mixed += g_af.dir[i].mixed; *split += g_af.dir[i].split; *direct += g_af.dir[i].blocked;
    }
}

/* One line that names every class and direct check with a count, when a count moved and at most
 * once a minute: per class its vtable, per check its call site, then dropped/of them mixed/cut. */
static void af_note(void) {
    static LONG64 at;
    static long last;
    long mixed, split, direct;
    af_counts(&mixed, &split, &direct);
    const long all = af_blocked() + split + direct;
    const LONG64 now = (LONG64)GetTickCount64();
    if (all == last || now < at + 60000) return;
    at = now; last = all;
    char line[1800];
    int n = 0;
    for (LONG i = 0; i < g_af.classes && n < (int)sizeof line - 80; i++) {
        const af_class_t *k = &g_af.cls[i];
        if (k->blocked || k->split)
            n += snprintf(line + n, sizeof line - n, "|0x%x=%ld/%ld/%ld",
                          (uint32_t)((uintptr_t)k->vtable - (uintptr_t)g_base), k->blocked, k->mixed, k->split);
    }
    for (LONG i = 0; i < g_af.sites && n < (int)sizeof line - 80; i++) {
        const af_site_t *s = &g_af.dir[i];
        if (s->blocked || s->split)
            n += snprintf(line + n, sizeof line - n, "|site 0x%x=%ld/%ld/%ld", s->site_rva, s->blocked,
                          s->mixed, s->split);
    }
    if (n) llmb_log("LLMB|v5|dll|note|filter drops%s", line);
}

static const char *af_install(const recipe3_t *r) {
    const uint32_t site = (uint32_t)r->arg[1];
    if (r->argc < 4 || (r->argc & 1)) return "bad ai filter recipe";
    if (!in_text(site) || site + 5 > g_text_hi) return "the AI post's call site is not in the game's code";
    if (memcmp(RVA(site), r->blob, 5) != 0)
        return "the AI post's call site is not the recipe's (another game build?)";
    if (g_af.ret && g_af.site_rva != site) return "another AI post site is filtered already";
    for (uint32_t i = 2; i < r->argc; i += 2) {
        const uint32_t vtable = (uint32_t)r->arg[i], fn = (uint32_t)(r->arg[i] >> 32);
        const uint32_t off = (uint32_t)r->arg[i + 1] & 0xffff, how = (uint32_t)(r->arg[i + 1] >> 16) & 0xff;
        const uint32_t flags = (uint32_t)(r->arg[i + 1] >> 24) & 0xff;
        if ((vtable & 7) || vtable < 0x1000 || in_text(vtable) || (uint64_t)vtable + 80 > g_image_size
            || !in_text(fn) || fn + AIF_SIG > g_text_hi || how == AIF_REQUEST || how > AIF_COUNTRY
            || off < 0x28 || off > 0x200 || (flags & ~AIF_SPLIT) || (flags && how != AIF_ARRAY))
            return "bad ai filter class";
        if (memcmp(RVA(fn), r->blob + 8 + 8 * ((i - 2) / 2), AIF_SIG) != 0)
            return "a command check's first bytes are not the recipe's (another game build?)";
        void **slot = (void **)RVA(vtable) + 9;
        int known = 0;
        for (LONG j = 0; j < g_af.classes; j++) known |= g_af.cls[j].slot == slot;
        if (!known && *slot != (void *)RVA(fn))
            return "a command class's slot 9 is not that function (another game build?)";
    }
    g_af.site_rva = site;
    g_af.ret = RVA(site) + 3;               /* `call [rax+0x48]` is 3 bytes */
    for (uint32_t i = 2; i < r->argc; i += 2) {
        void **slot = (void **)RVA((uint32_t)r->arg[i]) + 9;
        int known = 0;
        for (LONG j = 0; j < g_af.classes; j++) known |= g_af.cls[j].slot == slot;
        if (known) continue;
        if (g_af.classes >= AIF_CLASSES) return "no room for another command class";
        af_class_t *k = &g_af.cls[g_af.classes];
        k->vtable = RVA((uint32_t)r->arg[i]); k->slot = slot; k->orig = (af_check_t)*slot;
        k->off = (uint16_t)r->arg[i + 1]; k->how = (uint8_t)(r->arg[i + 1] >> 16);
        k->flags = (uint8_t)(r->arg[i + 1] >> 24);
        InterlockedIncrement(&g_af.classes);    /* listed first: a call that lands now finds it */
        if (g_af.armed && !af_write(slot, (void *)af_valid)) return "a command slot could not be written";
    }
    return NULL;
}

/* #1625: log each AI command of these classes (arg 2 on: their vtable RVAs, as installed), at most
 * arg 1 lines a minute; 0 stops the log. A vtable not installed is refused, so the harness knows. */
static const char *af_log(const recipe3_t *r) {
    if (r->argc < 2 || r->arg[1] > 100000) return "bad ai filter recipe";
    for (uint32_t i = 2; i < r->argc; i++) {
        LONG found = -1;
        for (LONG j = 0; j < g_af.classes; j++)
            if (g_af.cls[j].vtable == RVA((uint32_t)r->arg[i])) found = j;
        if (found < 0) return "a class to log is not installed";
    }
    for (uint32_t i = 2; i < r->argc; i++)
        for (LONG j = 0; j < g_af.classes; j++)
            if (g_af.cls[j].vtable == RVA((uint32_t)r->arg[i])) InterlockedExchange(&g_af.cls[j].log, 1);
    if (!g_afl.minute) g_afl.minute = GetTickCount64();
    g_afl.cap = (LONG)r->arg[1];
    if (!g_afl.cap)
        for (LONG j = 0; j < g_af.classes; j++) InterlockedExchange(&g_af.cls[j].log, 0);
    return NULL;
}

/* The direct checks (#1490), taken as af_install takes a class: nothing is written unless the
 * site starts with the recipe's bytes, is a call to that check and the check starts with its own. */
static const char *af_sites(const recipe3_t *r) {
    if (r->argc < 3 || !(r->argc & 1)) return "bad ai filter recipe";
    const uint32_t n = (r->argc - 1) / 2;
    for (uint32_t i = 0; i < n; i++) {
        const uint32_t site = (uint32_t)r->arg[1 + 2 * i], fn = (uint32_t)(r->arg[1 + 2 * i] >> 32);
        const uint32_t off = (uint32_t)r->arg[2 + 2 * i] & 0xffff, how = (uint32_t)(r->arg[2 + 2 * i] >> 16) & 0xff;
        const uint32_t flags = (uint32_t)(r->arg[2 + 2 * i] >> 24) & 0xff;
        if (!in_text(site) || site + AIF_SIG > g_text_hi || !in_text(fn) || fn + AIF_SIG > g_text_hi
            || how > AIF_ONE || off < 0x28 || off > 0x200 || (flags & ~AIF_SPLIT)
            || (flags && how != AIF_ARRAY))
            return "bad ai filter site";
        int known = 0;
        for (LONG j = 0; j < g_af.sites; j++) known |= g_af.dir[j].site_rva == site;
        if (known) continue;                /* ours is in it now: its bytes were checked when it was taken */
        const uint8_t *at = RVA(site);
        int32_t rel; memcpy(&rel, at + 1, 4);
        if (memcmp(at, r->blob + 16 * i, AIF_SIG) != 0)
            return "a direct check's call site is not the recipe's (another game build?)";
        if (at[0] != 0xe8 || (uintptr_t)(at + 5) + (intptr_t)rel != (uintptr_t)RVA(fn))
            return "a direct check's call site does not call that check (another game build?)";
        if (memcmp(RVA(fn), r->blob + 16 * i + 8, AIF_SIG) != 0)
            return "a command check's first bytes are not the recipe's (another game build?)";
    }
    for (uint32_t i = 0; i < n; i++) {
        const uint32_t site = (uint32_t)r->arg[1 + 2 * i], fn = (uint32_t)(r->arg[1 + 2 * i] >> 32);
        int known = 0;
        for (LONG j = 0; j < g_af.sites; j++) known |= g_af.dir[j].site_rva == site;
        if (known) continue;
        if (g_af.sites >= AIF_SITES) return "no room for another direct check";
        af_site_t *s = &g_af.dir[g_af.sites];
        uint8_t *at = RVA(site);
        uint8_t *jump = call_jump(at, (callee_t)(void *)AF_DIRECT[g_af.sites]);
        const intptr_t to = (intptr_t)jump - (intptr_t)(at + 5);
        if (!jump || to != (int32_t)to) return "no page within reach of a direct check";
        memcpy(&s->orig_rel, at + 1, 4);
        s->site = at; s->jump = jump; s->target = (af_check_t)RVA(fn); s->site_rva = site;
        s->off = (uint16_t)r->arg[2 + 2 * i]; s->how = (uint8_t)(r->arg[2 + 2 * i] >> 16);
        s->flags = (uint8_t)(r->arg[2 + 2 * i] >> 24);
        InterlockedIncrement(&g_af.sites);
        if (g_af.armed) af_sites_arm(1);
    }
    return NULL;
}

/* The request class (#1294), taken as af_install takes a unit class. */
static const char *af_requests(const recipe3_t *r) {
    const uint32_t site = (uint32_t)r->arg[1], vtable = (uint32_t)r->arg[2], fn = (uint32_t)(r->arg[2] >> 32);
    const uint32_t off = (uint32_t)r->arg[3] & 0xffff, find = (uint32_t)(r->arg[3] >> 32);
    if (r->argc != 5) return "bad ai filter recipe";
    if (!in_text(site) || site + 5 > g_text_hi || memcmp(RVA(site), r->blob, 5) != 0)
        return "the AI post's call site is not the recipe's (another game build?)";
    if (g_af.ret && g_af.site_rva != site) return "another AI post site is filtered already";
    if ((vtable & 7) || vtable < 0x1000 || in_text(vtable) || (uint64_t)vtable + 80 > g_image_size
        || !in_text(fn) || fn + AIF_SIG > g_text_hi || !in_text(find) || find + AIF_SIG > g_text_hi
        || off < 0x28 || off > 0x200)
        return "bad ai filter class";
    if (memcmp(RVA(fn), r->blob + 8, AIF_SIG) != 0 || memcmp(RVA(find), r->blob + 16, AIF_SIG) != 0)
        return "a command check's first bytes are not the recipe's (another game build?)";
    void **slot = (void **)RVA(vtable) + 9;
    for (LONG j = 0; j < g_af.classes; j++) if (g_af.cls[j].slot == slot) return NULL;
    if (*slot != (void *)RVA(fn)) return "a command class's slot 9 is not that function (another game build?)";
    if (g_af.classes >= AIF_CLASSES) return "no room for another command class";
    g_af.site_rva = site; g_af.ret = RVA(site) + 3;
    g_rq.action = (uint8_t)r->arg[4]; g_rq.from = (uint8_t)(r->arg[4] >> 8);
    g_rq.to = (uint8_t)(r->arg[4] >> 16); g_rq.kind = (uint8_t)(r->arg[4] >> 24);
    g_rq.answer = (uint8_t)(r->arg[4] >> 32); g_rq.find = (rq_find_t)RVA(find);
    af_class_t *k = &g_af.cls[g_af.classes];
    k->vtable = RVA(vtable); k->slot = slot; k->orig = (af_check_t)*slot;
    k->off = (uint16_t)off; k->how = AIF_REQUEST;
    InterlockedIncrement(&g_af.classes);
    if (g_af.armed && !af_write(slot, (void *)af_valid)) return "a command slot could not be written";
    return NULL;
}

static const char *af_list(const recipe3_t *r, int32_t tag, int *done) {
    const uint32_t chunk = (uint32_t)r->arg[2] & 0xff, total = (uint32_t)(r->arg[2] >> 8) & 0xff;
    const uint32_t n = (uint32_t)(r->arg[2] >> 16) & 0xffff, gen = (uint32_t)(r->arg[2] >> 32);
    *done = 0;
    if (r->argc != 3 || r->arg[1] > 86400 || !total || total > 64 || chunk >= total
        || n > AIF_PER_CHUNK || (chunk + 1 < total && n != AIF_PER_CHUNK)
        || chunk * AIF_PER_CHUNK + n > AIF_MAX)
        return "bad ai filter list";
    if (!g_af.classes) return "no command class is filtered yet";
    if (g_af.s_tag != tag || g_af.s_gen != gen || g_af.s_total != total || !chunk) {
        g_af.s_tag = tag; g_af.s_gen = gen; g_af.s_total = total; g_af.s_seen = 0; g_af.s_n = 0;
    }
    memcpy(g_af.s_h + chunk * AIF_PER_CHUNK, r->blob, 8 * n);
    g_af.s_seen |= 1ull << chunk;
    if (chunk + 1 == total) g_af.s_n = (LONG)(chunk * AIF_PER_CHUNK + n);
    if (g_af.s_seen != (total == 64 ? ~0ull : (1ull << total) - 1)) return NULL;
    /* the whole list: published only when it differs from the country's own now */
    LONG same = af_count(tag) == g_af.s_n;
    const af_table_t *t = g_af.table;
    for (LONG i = 0; same && i < g_af.s_n; i++) {
        same = 0;
        for (LONG j = 0; t && j < t->n; j++)
            if (t->e[j].tag == tag && t->e[j].handle == g_af.s_h[i]) { same = 1; break; }
    }
    if (!same) af_publish(tag, g_af.s_h, g_af.s_n);
    InterlockedExchange64(&g_af.until[tag], r->arg[1] ? (LONG64)(GetTickCount64() + r->arg[1] * 1000) : 0);
    g_af.s_seen = 0; g_af.s_gen = 0; g_af.s_tag = 0;
    *done = 1;
    return NULL;
}

static void ai_filter(const cmd_t *c, int paused, int speed) {
    const recipe3_t *r = &c->r;
    const char *why = NULL;
    const uint32_t op = (uint32_t)r->arg[0] & 0xff;
    const int32_t tag = (int32_t)((r->arg[0] >> 16) & 0xffff);
    int done = 1;
    if (r->flags != FLAG_AI_FILTER || c->wire != 4 || r->argc < 1 || r->argc > MAX_ARGS
        || op < AIF_INSTALL || op > AIF_LOG || tag >= AIF_TAGS || (op == AIF_LIST && !tag))
        why = "bad ai filter recipe";
    for (uint32_t i = 0; !why && i < r->argc; i++)
        if (r->kind[i] != ARG_IMM) why = "bad ai filter recipe";
    if (!why && !*(void **)RVA(LLMB_GAME_GLOBAL_RVA)) why = "no game yet";
    else if (!why && check_path() != CHECK_WRAPPER) why = "not on the game's main thread";
    if (!why) {
        if (op == AIF_INSTALL) why = af_install(r);
        else if (op == AIF_REQUESTS) why = af_requests(r);
        else if (op == AIF_DIRECT) why = af_sites(r);
        else if (op == AIF_LOG) why = af_log(r);
        else if (op == AIF_LIST) {
            why = af_list(r, tag, &done);
            if (!why && done && af_count(tag)) af_arm(1, "");
            if (!why && done) rq_say_again(tag);
        } else {
            if (tag) { InterlockedExchange64(&g_af.until[tag], 0); af_publish(tag, NULL, 0); }
            else {
                for (int i = 0; i < AIF_TAGS; i++) InterlockedExchange64(&g_af.until[i], 0);
                af_table_t *t = &g_af.pool[g_af.next];
                g_af.next = (g_af.next + 1) % AIF_POOL;
                t->n = 0;
                InterlockedExchangePointer((void *volatile *)&g_af.table, t);
            }
            if (!af_any_held((LONG64)GetTickCount64())) af_arm(0, "released");
        }
    }
    if (why) { llmb_log("LLMB|v5|dll|refused|seq=%u|%s", r->seq, why); return; }
    long mixed, split, direct;
    af_counts(&mixed, &split, &direct);
    llmb_log("LLMB|v5|dll|ack|seq=%u|ctor=0x0|posted=1|guard=0|filter=%u|staged=%d|classes=%ld"
             "|armed=%ld|held=%ld|blocked=%ld|mixed=%ld|split=%ld|direct=%ld|sites=%ld|check=%s|lax=%d"
             "|us=0|paused=%d|speed=%d", r->seq, op,
             !done, g_af.classes, g_af.armed, tag ? af_count(tag) : (g_af.table ? g_af.table->n : 0),
             af_blocked(), mixed, split, direct, g_af.sites, CHECK_NAME[check_path()], class_byte(),
             paused, speed);
    if (op == AIF_LIST && done) af_note();
}

/* FLAG_ODDS (#1247): one raid's odds, read with the game's own functions, the ones its outcome
 * roll (0x1076220) combines: the success factors, the risk dial's modifier, the disaster share
 * and the critical share. Nothing is posted and nothing is written. Every function's first bytes
 * must be the recipe's, the handle must be a raid (the command checks' own test), and only on the
 * game's main thread. args: raid id, handle type, israid|resolve<<32, success|disaster<<32,
 * critical|risk<<32, type_off|factors_off<<16|risk_off<<32|phase_off<<48; blob: the six
 * functions' first 8 bytes in that order. */
#define ODDS_FNS 6
typedef uint8_t (*odds_israid_t)(const uint32_t *handle);
typedef void *(*odds_resolve_t)(const uint32_t *handle);
typedef int64_t *(*odds_factor_t)(void *factors, int64_t *out, void *raid);
typedef int64_t *(*odds_risk_t)(int64_t *out, int32_t risk);

static void raid_odds(const cmd_t *c, int paused, int speed) {
    const recipe3_t *r = &c->r;
    const char *why = NULL;
    uint32_t fn[ODDS_FNS] = {0};
    if (r->flags != FLAG_ODDS || c->wire != 4 || r->argc != 6 || !r->arg[0]
        || r->arg[0] > 0xffffffffu || r->arg[1] > 0xffffu)
        why = "bad odds recipe";
    for (uint32_t i = 0; !why && i < r->argc; i++)
        if (r->kind[i] != ARG_IMM) why = "bad odds recipe";
    for (int i = 0; !why && i < ODDS_FNS; i++) {
        fn[i] = (uint32_t)(r->arg[2 + i / 2] >> (i % 2 ? 32 : 0));
        if (!in_text(fn[i]) || fn[i] + CALL_SIG > g_text_hi)
            why = "an odds function is not in the game's code";
    }
    const uint64_t offs = r->arg[5];
    const uint32_t type_off = (uint32_t)(offs & 0xffff), factors_off = (uint32_t)((offs >> 16) & 0xffff),
                   risk_off = (uint32_t)((offs >> 32) & 0xffff), phase_off = (uint32_t)(offs >> 48);
    if (!why && !*(void **)RVA(LLMB_GAME_GLOBAL_RVA)) why = "no game yet";
    else if (!why && check_path() != CHECK_WRAPPER) why = "not on the game's main thread";
    for (int i = 0; !why && i < ODDS_FNS; i++)
        if (memcmp(RVA(fn[i]), r->blob + i * CALL_SIG, CALL_SIG) != 0)
            why = "an odds function's first bytes are not the recipe's (another game build?)";
    if (why) { llmb_log("LLMB|v5|dll|refused|seq=%u|%s", r->seq, why); return; }
    /* #1360: the game's raid handle is { type, id } in memory (CExecuteRaidCommand's blob, which
     * launched raids live); the recipe carries the id first. */
    const uint32_t raid_id = (uint32_t)r->arg[0];
    const uint32_t handle[2] = {(uint32_t)r->arg[1], raid_id};
    char *raid = NULL;
    if (((odds_israid_t)RVA(fn[0]))(handle)) raid = (char *)((odds_resolve_t)RVA(fn[1]))(handle);
    char *type = raid ? *(char **)(raid + type_off) : NULL;
    if (!raid || !type) {
        llmb_log("LLMB|v5|dll|refused|seq=%u|raid %u is not a raid in this game", r->seq,
                 raid_id);
        return;
    }
    int64_t f = 0, d = 0, cr = 0, rk = 0;
    ((odds_factor_t)RVA(fn[2]))(type + factors_off, &f, raid);
    ((odds_factor_t)RVA(fn[3]))(type + factors_off, &d, raid);
    ((odds_factor_t)RVA(fn[4]))(type + factors_off, &cr, raid);
    int32_t risk, phase;
    memcpy(&risk, raid + risk_off, 4);
    memcpy(&phase, raid + phase_off, 4);
    ((odds_risk_t)RVA(fn[5]))(&rk, risk);
    llmb_log("LLMB|v5|dll|ack|seq=%u|ctor=0x0|posted=0|guard=0|odds=1|raid=%u|phase=%d|level=%d"
             "|factors=%lld|risk=%lld|disaster=%lld|critical=%lld|check=%s|lax=%d|us=0|paused=%d"
             "|speed=%d", r->seq, raid_id, phase, risk, (long long)f, (long long)rk,
             (long long)d, (long long)cr, CHECK_NAME[check_path()], class_byte(), paused, speed);
}

/* FLAG_REACH (#1256): can a raid's unit reach its target from its source, read with the game's own
 * functions, the pieces of its reach test 0x1635340: the path length (0x1635450), the type's
 * max_distance (a flag and a value on the type) and the unit's range (0x150a2d0, the unit's range
 * times 1 + the type's range_factor). The test's first step, unlimited_ai_range for an AI country,
 * is left out on purpose: an LLM country is an AI one to the engine, and a person gets no such
 * reach. Nothing is posted and nothing is written; one raid or one plan per call.
 * Two modes:
 *   a raid: flags FLAG_REACH; args raid id, handle type, israid|resolve<<32, path|range<<32,
 *     country (low half), src_off|tgt_off<<16|unit_off<<32|type_off<<48,
 *     maxflag_off|maxval_off<<16|owner_off<<32|owner_tag_off<<48;
 *     blob: the first 8 bytes of israid, resolve, path, range, country.
 *   a plan: flags FLAG_REACH|FLAG_RAID; the raid recipe's twelve arguments and three names (the
 *     raid it would build, raid_parts finds the same objects), the names inside REACH_TAIL bytes,
 *     then from REACH_TAIL: path, range and country RVAs (4 bytes each), maxflag_off and
 *     maxval_off (2 each), then the three functions' first 8 bytes.
 * A naval base or building source is measured by the engine's pathfinder (0xefdb70, 0xefdbb0):
 * not called here, the answer says unchecked=pathfinder. */
#define REACH_TAIL 72
typedef void *(*reach_path_t)(void *source, int64_t *out, void *target);
typedef void *(*reach_range_t)(void *unit, int64_t *out, void *country, void *type);
typedef void *(*reach_country_t)(const int32_t *tag);
enum { REACH_ISRAID, REACH_RESOLVE, REACH_PATH, REACH_RANGE, REACH_COUNTRY, REACH_FNS };

static void reach_answer(const recipe3_t *r, const char *what, uint32_t id, const raid_source_t *src,
                         void *target, void *unit, char *type, void *country, const uint32_t *fn,
                         uint32_t maxflag_off, uint32_t maxval_off, int paused, int speed) {
    if (src->type == 2 || src->type == 5) {
        llmb_log("LLMB|v5|dll|ack|seq=%u|ctor=0x0|posted=0|guard=0|reach=1|%s=%u|source=%d"
                 "|unchecked=pathfinder|check=%s|lax=%d|us=0|paused=%d|speed=%d", r->seq, what, id,
                 src->type, CHECK_NAME[check_path()], class_byte(), paused, speed);
        return;
    }
    int64_t path[2] = {0, 0}, range[2] = {0, 0}, maxval = 0;
    ((reach_path_t)RVA(fn[REACH_PATH]))((void *)src, path, target);
    ((reach_range_t)RVA(fn[REACH_RANGE]))(unit, range, country, type);
    const uint8_t maxset = *(const uint8_t *)(type + maxflag_off);
    memcpy(&maxval, type + maxval_off, 8);
    const int pathok = (uint8_t)path[1] != 0, rangeok = (uint8_t)range[1] != 0;
    const char *verdict = !pathok ? "no_path"
        : (maxset && path[0] > maxval) ? "max_distance"
        : (rangeok && range[0] < path[0]) ? "range" : "in";
    llmb_log("LLMB|v5|dll|ack|seq=%u|ctor=0x0|posted=0|guard=0|reach=1|%s=%u|source=%d|verdict=%s"
             "|length=%lld|pathok=%d|maxset=%d|max=%lld|range=%lld|rangeok=%d|check=%s|lax=%d|us=0"
             "|paused=%d|speed=%d", r->seq, what, id, src->type, verdict, (long long)path[0], pathok,
             maxset, (long long)maxval, (long long)range[0], rangeok, CHECK_NAME[check_path()],
             class_byte(), paused, speed);
}

static void raid_reach(const cmd_t *c, int paused, int speed) {
    const recipe3_t *r = &c->r;
    const char *why = NULL;
    const int plan = (r->flags & FLAG_RAID) != 0;
    uint32_t fn[REACH_FNS] = {0};
    const uint8_t *sig[REACH_FNS] = {0};
    uint32_t maxflag_off = 0, maxval_off = 0;
    if ((r->flags & ~(uint32_t)FLAG_RAID) != FLAG_REACH || c->wire != 4
        || r->argc != (plan ? 12u : 7u) || c->blob_len < REACH_TAIL + 16 + 3 * CALL_SIG)
        why = "bad reach recipe";
    for (uint32_t i = 0; !why && i < r->argc; i++)
        if (r->kind[i] != ARG_IMM) why = "bad reach recipe";
    if (!why && plan) {
        const uint8_t *t = r->blob + REACH_TAIL;
        for (int i = 0; i < 3; i++) memcpy(&fn[REACH_PATH + i], t + 4 * i, 4);
        uint16_t o[2]; memcpy(o, t + 12, 4);
        maxflag_off = o[0]; maxval_off = o[1];
        for (int i = 0; i < 3; i++) sig[REACH_PATH + i] = t + 16 + i * CALL_SIG;
        if (!memchr(r->blob, 0, REACH_TAIL)) why = "a reach plan's names run into its tail";
    } else if (!why) {
        if (!r->arg[0] || r->arg[0] > 0xffffffffu || r->arg[1] > 0xffffu) why = "bad reach recipe";
        for (int i = 0; i < REACH_FNS; i++) {
            fn[i] = (uint32_t)(r->arg[2 + i / 2] >> (i % 2 ? 32 : 0));
            sig[i] = r->blob + i * CALL_SIG;
        }
        maxflag_off = (uint32_t)(r->arg[6] & 0xffff); maxval_off = (uint32_t)((r->arg[6] >> 16) & 0xffff);
    }
    if (!why && (maxflag_off < 0x100 || maxflag_off > 0x4000 || maxval_off < 0x100 || maxval_off > 0x4000))
        why = "bad reach recipe";
    for (int i = plan ? REACH_PATH : 0; !why && i < REACH_FNS; i++)
        if (!in_text(fn[i]) || fn[i] + CALL_SIG > g_text_hi)
            why = "a reach function is not in the game's code";
    if (!why && !*(void **)RVA(LLMB_GAME_GLOBAL_RVA)) why = "no game yet";
    else if (!why && check_path() != CHECK_WRAPPER) why = "not on the game's main thread";
    for (int i = plan ? REACH_PATH : 0; !why && i < REACH_FNS; i++)
        if (memcmp(RVA(fn[i]), sig[i], CALL_SIG) != 0)
            why = "a reach function's first bytes are not the recipe's (another game build?)";
    if (why) { llmb_log("LLMB|v5|dll|refused|seq=%u|%s", r->seq, why); return; }
    if (plan) {
        raid_target_t target; raid_source_t source; raid_unit_t unit; void *rtype = NULL;
        if (!raid_parts(c, &why, &target, &source, &unit, &rtype)) {
            llmb_log("LLMB|v5|dll|refused|seq=%u|%s", r->seq, why); return;
        }
        const int32_t tag = (int32_t)r->arg[0];
        void *country = ((reach_country_t)RVA(fn[REACH_COUNTRY]))(&tag);
        if (!country) { llmb_log("LLMB|v5|dll|refused|seq=%u|the country finds nothing in the game", r->seq); return; }
        reach_answer(r, "plan", (uint32_t)r->arg[2], &source, &target, &unit, (char *)rtype, country,
                     fn, maxflag_off, maxval_off, paused, speed);
        return;
    }
    const uint64_t offs = r->arg[5], offs2 = r->arg[6];
    const uint32_t src_off = (uint32_t)(offs & 0xffff), tgt_off = (uint32_t)((offs >> 16) & 0xffff),
                   unit_off = (uint32_t)((offs >> 32) & 0xffff), type_off = (uint32_t)(offs >> 48),
                   owner_off = (uint32_t)((offs2 >> 32) & 0xffff), owner_tag_off = (uint32_t)(offs2 >> 48);
    /* #1360: the game's raid handle is { type, id } in memory (CExecuteRaidCommand's blob, which
     * launched raids live); the recipe carries the id first. */
    const uint32_t raid_id = (uint32_t)r->arg[0];
    const uint32_t handle[2] = {(uint32_t)r->arg[1], raid_id};
    char *raid = NULL;
    if (((odds_israid_t)RVA(fn[REACH_ISRAID]))(handle))
        raid = (char *)((odds_resolve_t)RVA(fn[REACH_RESOLVE]))(handle);
    char *type = raid ? *(char **)(raid + type_off) : NULL;
    char *owner = raid ? *(char **)(raid + owner_off) : NULL;
    if (!raid || !type || !owner) {
        llmb_log("LLMB|v5|dll|refused|seq=%u|raid %u is not a raid in this game", r->seq, raid_id);
        return;
    }
    int32_t tag; memcpy(&tag, owner + owner_tag_off, 4);
    void *country = ((reach_country_t)RVA(fn[REACH_COUNTRY]))(&tag);
    if (!country) { llmb_log("LLMB|v5|dll|refused|seq=%u|the raid's country finds nothing in the game", r->seq); return; }
    reach_answer(r, "raid", raid_id, (const raid_source_t *)(raid + src_off), raid + tgt_off,
                 raid + unit_off, type, country, fn, maxflag_off, maxval_off, paused, speed);
}

/* FLAG_ODDS|FLAG_REACH together (#1502): the raids aimed at one country that its intelligence has
 * detected, read on the game's thread for the game's "Incoming Raids Detected" alert. Each raid
 * id of a bounded window is resolved through the game's own functions (the commands' raid test
 * and resolve, as the odds query does); its victim comes from the game's own reading of the
 * target (0x10728a0 in 1.20.2.1: the building's owner, else the province's controller, else the
 * state's), and its detected byte is the one the save writes as detected=yes. Only raids whose
 * victim is the asking country, with that byte set and not ended, are named in the answer:
 * nothing about any other raid is written, not even a count. Nothing is posted or written.
 * args: first id|count<<32 (count 1..256), handle type|type symbol off<<16|country<<32,
 * israid|resolve<<32, victim|symbol name<<32, phase|detected<<16|target<<32|type<<48,
 * owner|owner tag<<16|prep<<32|days<<48, target province|target state<<16|province id<<32|state
 * id<<48; blob: the four functions' first 8 bytes in that order. */
#define SWEEP_FNS 4
#define SWEEP_MAX 256
/* first = 0: the window comes from the game, not from a save (#1502, W1: no save the harness
 * compared had given it, and nothing was read). It starts SWEEP_BACK ids below the highest raid id
 * a sweep of this game has seen (g_sweep_hi; 1 before the first), and every sweep goes on past its
 * window while raids keep turning up: up to SWEEP_GAP ids beyond the last one, SWEEP_WALK ids at
 * most. The game numbers raids (and each country's dummy entry) in one sequence. Only the DLL
 * keeps g_sweep_hi; no answer carries it. */
#define SWEEP_BACK 192
#define SWEEP_GAP 64
#define SWEEP_WALK 4096
static volatile LONG g_sweep_hi;
#define SWEEP_FOUND_MAX 16
typedef int32_t *(*sweep_victim_t)(void *target, int32_t *out);
typedef const char *(*sweep_symname_t)(int32_t sym);

static int readable(const void *p, size_t n) {
    MEMORY_BASIC_INFORMATION mbi;
    if (!p || (uintptr_t)p < 0x10000) return 0;
    if (!VirtualQuery(p, &mbi, sizeof mbi) || mbi.State != MEM_COMMIT) return 0;
    if (mbi.Protect & (PAGE_NOACCESS | PAGE_GUARD)) return 0;
    if (!(mbi.Protect & (PAGE_READONLY | PAGE_READWRITE | PAGE_WRITECOPY | PAGE_EXECUTE_READ
                         | PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY))) return 0;
    return (uintptr_t)p + n <= (uintptr_t)mbi.BaseAddress + mbi.RegionSize;
}

/* an MSVC std::string (32 bytes: buffer or pointer, size at +0x10, capacity at +0x18) */
static void sweep_name(const char *entry, char *out, size_t cap) {
    out[0] = 0;
    if (!readable(entry, 32)) return;
    uint64_t size, room;
    memcpy(&size, entry + 0x10, 8); memcpy(&room, entry + 0x18, 8);
    if (size > room) return;
    const char *s = room > 15 ? *(const char *const *)entry : entry;
    if (size == 0 || size >= cap || !readable(s, (size_t)size)) return;
    size_t j = 0;
    for (size_t i = 0; i < size; i++) {
        char ch = s[i];
        if ((ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') || (ch >= '0' && ch <= '9') || ch == '_')
            out[j++] = ch;
    }
    out[j] = 0;
}

static void raid_sweep(const cmd_t *c, int paused, int speed) {
    const recipe3_t *r = &c->r;
    const char *why = NULL;
    uint32_t fn[SWEEP_FNS] = {0};
    LARGE_INTEGER f, t0, t1; QueryPerformanceFrequency(&f); QueryPerformanceCounter(&t0);
    /* the four signatures are the blob's first 32 bytes: a v4 message always carries MAX_BLOB */
    _Static_assert(SWEEP_FNS * CALL_SIG <= MAX_BLOB, "the sweep's signatures fit the blob");
    if (c->wire != 4 || r->argc != 7 || c->blob_len < SWEEP_FNS * CALL_SIG) why = "bad sweep recipe";
    for (uint32_t i = 0; !why && i < r->argc; i++)
        if (r->kind[i] != ARG_IMM) why = "bad sweep recipe";
    const uint32_t first = (uint32_t)r->arg[0], count = (uint32_t)(r->arg[0] >> 32);
    const uint32_t htype = (uint32_t)(r->arg[1] & 0xffff), sym_off = (uint32_t)((r->arg[1] >> 16) & 0xffff);
    const int32_t me = (int32_t)(uint32_t)(r->arg[1] >> 32);
    if (!why && (!count || count > SWEEP_MAX || (uint64_t)first + count > 0xffffffffull || me <= 0))
        why = "bad sweep window";
    for (int i = 0; !why && i < SWEEP_FNS; i++) {
        fn[i] = (uint32_t)(r->arg[2 + i / 2] >> (i % 2 ? 32 : 0));
        if (!in_text(fn[i]) || fn[i] + CALL_SIG > g_text_hi)
            why = "a sweep function is not in the game's code";
    }
    const uint64_t o4 = r->arg[4], o5 = r->arg[5], o6 = r->arg[6];
    const uint32_t phase_off = (uint32_t)(o4 & 0xffff), det_off = (uint32_t)((o4 >> 16) & 0xffff),
                   tgt_off = (uint32_t)((o4 >> 32) & 0xffff), type_off = (uint32_t)(o4 >> 48),
                   own_off = (uint32_t)(o5 & 0xffff), own_tag_off = (uint32_t)((o5 >> 16) & 0xffff),
                   prep_off = (uint32_t)((o5 >> 32) & 0xffff), days_off = (uint32_t)(o5 >> 48),
                   tprov_off = (uint32_t)(o6 & 0xffff), tstate_off = (uint32_t)((o6 >> 16) & 0xffff),
                   prov_id_off = (uint32_t)((o6 >> 32) & 0xffff), state_id_off = (uint32_t)(o6 >> 48);
    if (!why && !*(void **)RVA(LLMB_GAME_GLOBAL_RVA)) why = "no game yet";
    else if (!why && check_path() != CHECK_WRAPPER) why = "not on the game's main thread";
    for (int i = 0; !why && i < SWEEP_FNS; i++)
        if (memcmp(RVA(fn[i]), r->blob + i * CALL_SIG, CALL_SIG) != 0)
            why = "a sweep function's first bytes are not the recipe's (another game build?)";
    if (why) { llmb_log("LLMB|v5|dll|refused|seq=%u|%s", r->seq, why); return; }
    char list[SWEEP_FOUND_MAX * 96 + 1] = "";
    size_t used = 0;
    int found = 0;
    const uint32_t seen = (uint32_t)g_sweep_hi;
    const uint32_t lo = first ? first : (seen > SWEEP_BACK ? seen - SWEEP_BACK : 1);
    uint32_t hi = seen;                          /* the highest raid id seen, this sweep included */
    for (uint32_t k = 0; k < SWEEP_WALK && (k < count || lo + k <= hi + SWEEP_GAP)
                         && lo + k < 0xffffff00u && found < SWEEP_FOUND_MAX; k++) {
        const uint32_t handle[2] = {htype, lo + k};
        if (!((odds_israid_t)RVA(fn[0]))(handle)) continue;
        if (lo + k > hi) hi = lo + k;
        char *raid = (char *)((odds_resolve_t)RVA(fn[1]))(handle);
        if (!readable(raid, 0x200)) continue;
        int32_t phase; memcpy(&phase, raid + phase_off, 4);
        if (phase >= 5 || !raid[det_off]) continue;               /* ended, or not detected */
        char *target = raid + tgt_off;
        void *bld = *(void **)target, *prov = *(void **)(target + tprov_off),
             *state = *(void **)(target + tstate_off);
        if (!bld && !prov && !state) continue;                    /* a leader target: not read */
        if ((bld && !readable(bld, 0x100)) || (prov && !readable(prov, 0x200))
            || (state && !readable(state, 0x100))) continue;
        int32_t victim = 0;
        ((sweep_victim_t)RVA(fn[2]))(target, &victim);
        if (victim != me) continue;
        /* from here on, a raid aimed at the asker that the asker has detected */
        char *owner = *(char **)(raid + own_off), *type = *(char **)(raid + type_off);
        int32_t by = 0, pid = 0, sid = 0, prep = 0, days = 0, sym = 0;
        if (readable(owner, own_tag_off + 4)) memcpy(&by, owner + own_tag_off, 4);
        if (prov) memcpy(&pid, (char *)prov + prov_id_off, 4);
        if (state) memcpy(&sid, (char *)state + state_id_off, 4);
        memcpy(&prep, raid + prep_off, 4); memcpy(&days, raid + days_off, 4);
        char name[64] = "";
        if (readable(type, sym_off + 4)) {
            memcpy(&sym, type + sym_off, 4);
            sweep_name(((sweep_symname_t)RVA(fn[3]))(sym), name, sizeof name);
        }
        int n = snprintf(list + used, sizeof list - used, "%s%u:%d:%s:%d:%d:%d:%d:%d",
                         found ? ";" : "", lo + k, phase, name[0] ? name : "?", by, pid, sid, prep, days);
        if (n < 0 || (size_t)n >= sizeof list - used) break;
        used += (size_t)n;
        found++;
    }
    if (hi > seen) InterlockedExchange(&g_sweep_hi, (LONG)hi);
    QueryPerformanceCounter(&t1);
    llmb_log("LLMB|v5|dll|ack|seq=%u|ctor=0x0|posted=0|guard=0|sweep=1|found=%d|raids=%s|check=%s"
             "|lax=%d|us=%lld|paused=%d|speed=%d", r->seq, found, list, CHECK_NAME[check_path()],
             class_byte(), (long long)((t1.QuadPart - t0.QuadPart) * 1000000 / f.QuadPart), paused,
             speed);
}

/* FLAG_ANSWER (#1475): would the other country agree to a request, and why: what the diplomacy
 * screen's send window shows before the button is pressed (0x1d1e297 in 1.20.2.1). The request is
 * built as FLAG_ACTION builds it, is never posted, and is destroyed here. The engine's own sum
 * (action, list, with texts, with the strategy entry) fills a list of entries and returns their
 * total, the action's own slot says whether that is enough, and the tooltip (0x11ab740) prints
 * every entry of the list. Like the tooltip, a country a person plays gets no guess. A request the
 * game would not let go is not summed: its reason is the answer.
 * args: FLAG_ACTION's. blob: answer_msg_t. */
#define ANSWER_ENTRIES 32
typedef struct {
    uint32_t sum, clear, is_ai, list_alloc, need;   /* three functions, two globals */
    uint16_t enough_slot, action_off, target_off, pad;
    uint8_t sig[3][CALL_SIG];
} answer_msg_t;
_Static_assert(sizeof(answer_msg_t) == 52, "answer_msg_t must match cmdchannel.likely_answer");
typedef struct { game_string_t text; int32_t value; uint8_t plus, factor, pad[2]; } answer_entry_t;
_Static_assert(sizeof(answer_entry_t) == 0x28, "the engine's entry is 0x28 bytes");
typedef struct { answer_entry_t *data; int32_t cap, count; void *alloc; } answer_list_t;
typedef int32_t (*answer_sum_t)(void *action, answer_list_t *list, uint8_t texts, uint8_t strategy);
typedef void (*answer_clear_t)(answer_list_t *list);
typedef uint8_t (*answer_is_ai_t)(void *game, void *tag);
typedef uint8_t (*answer_enough_t)(void *action, int32_t total);
typedef void (*answer_free_t)(void *alloc, void *block);

static void likely_answer(const cmd_t *c, int paused, int speed) {
    const recipe3_t *r = &c->r;
    const char *why = NULL;
    answer_msg_t m;
    memcpy(&m, r->blob, sizeof m);
    const uint32_t fn[3] = {m.sum, m.clear, m.is_ai};
    if (r->flags != (FLAG_ANSWER | FLAG_ACTION) || c->wire != 4 || r->size < 0x28 || r->size > 0x1000
        || !in_text(r->ctor_rva) || m.enough_slot % 8 || m.enough_slot > 0x400 || m.action_off + 8u > r->size
        || m.target_off + 8u > 0x40 || !m.list_alloc || m.list_alloc + 8u > g_image_size || !m.need
        || m.need + 4u > g_image_size)
        why = "bad answer recipe";
    for (int i = 0; !why && i < 3; i++)
        if (!in_text(fn[i]) || fn[i] + CALL_SIG > g_text_hi) why = "an answer function is not in the game's code";
    void *game = *(void **)RVA(LLMB_GAME_GLOBAL_RVA);
    if (!why && !command_sink()) why = "no game yet";
    else if (!why && !game) why = "no game yet";
    else if (!why && check_path() != CHECK_WRAPPER) why = "not on the game's main thread";
    for (int i = 0; !why && i < 3; i++)
        if (memcmp(RVA(fn[i]), m.sig[i], CALL_SIG) != 0)
            why = "an answer function's first bytes are not the recipe's (another game build?)";
    void *obj = why ? NULL : build_action(c, &why);
    if (!obj) { llmb_log("LLMB|v5|dll|refused|seq=%u|%s", r->seq, why); return; }
    char *action = *(char **)((char *)obj + m.action_off);
    int path;
    char said[REASON_MAX + 1], out[4096];
    game_string_t reason;
    reason_make(&reason);
#ifdef LLMB_HAVE_REASON
    const uint8_t valid = command_valid(obj, &path, &reason);
#else
    const uint8_t valid = command_valid(obj, &path, NULL);
#endif
    reason_field(&reason, said, sizeof said);
    reason_free(&reason);
    out[0] = 0;
    if (!valid) {
        snprintf(out, sizeof out, "|can=0|reason=%s", said);
    } else if (!((answer_is_ai_t)RVA(m.is_ai))(game, action + m.target_off)) {
        snprintf(out, sizeof out, "|can=1|human=1");
    } else {
        answer_list_t list = {NULL, 0, 0, RVA(m.list_alloc)};
        const int32_t total = ((answer_sum_t)RVA(m.sum))(action, &list, 1, 1);
        const uint8_t yes = (*(answer_enough_t **)action)[m.enough_slot / 8](action, total);
        int32_t need; memcpy(&need, RVA(m.need), 4);
        int at = snprintf(out, sizeof out, "|can=1|human=0|yes=%d|total=%d|need=%d|n=%d", yes != 0, total,
                          need, list.count);
        for (int32_t i = 0; list.data && i < list.count && i < ANSWER_ENTRIES; i++) {
            const answer_entry_t *e = &list.data[i];
            reason_field(&e->text, said, sizeof said);
            if (at + (int)strlen(said) + 32 >= (int)sizeof out) break;
            at += snprintf(out + at, sizeof out - at, "|r%d=%+d%s %s", i, e->value, e->factor ? "%" : "", said);
        }
        if (list.data) {                /* as the window does: empty it, then give the block back */
            ((answer_clear_t)RVA(m.clear))(&list);
            (*(answer_free_t **)list.alloc)[2](list.alloc, list.data);
        }
    }
    (*(dtor_t **)obj)[0](obj, 1);
    llmb_log("LLMB|v5|dll|ack|seq=%u|ctor=0x0|posted=0|guard=0|answer=1|check=%s|lax=%d|us=0|paused=%d"
             "|speed=%d%s", r->seq, CHECK_NAME[path], class_byte(), paused, speed, out);
}

/* r->size must be the object size the game itself allocates (cmdmap reads it from the
 * `mov ecx, imm32; call operator_new` before the constructor): the DLL cannot check it, and a
 * smaller value lets the constructor or a field write run past the allocation. */
static void post_command(cmd_t *c) {
    recipe3_t *r = &c->r;
    LARGE_INTEGER f, t0; QueryPerformanceFrequency(&f); QueryPerformanceCounter(&t0);
    int paused = clock_paused(), speed = clock_speed();
    if (c->wire != 0 && (r->flags & FLAG_STATE)) {
        llmb_log("LLMB|v5|dll|ack|seq=%u|ctor=0x0|posted=0|guard=0|state=1|check=%s|lax=%d|us=0"
             "|paused=%d|speed=%d", r->seq, CHECK_NAME[check_path()], class_byte(), paused, speed);
        return;
    }
    if (c->wire != 0 && (r->flags & FLAG_HOLD) && !(r->flags & ~KNOWN_FLAGS)) {
        hold_modules(c, paused, speed);
        return;
    }
    if (c->wire != 0 && (r->flags & FLAG_CALL_HOLD) && !(r->flags & ~KNOWN_FLAGS)) {
        hold_call(c, paused, speed);
        return;
    }
    if (c->wire != 0 && (r->flags & FLAG_AI_FILTER) && !(r->flags & ~KNOWN_FLAGS)) {
        ai_filter(c, paused, speed);
        return;
    }
    if (c->wire != 0 && r->flags == (FLAG_ODDS | FLAG_REACH)) {
        raid_sweep(c, paused, speed);
        return;
    }
    if (c->wire != 0 && (r->flags & FLAG_ODDS) && !(r->flags & ~KNOWN_FLAGS)) {
        raid_odds(c, paused, speed);
        return;
    }
    if (c->wire != 0 && (r->flags & FLAG_REACH) && !(r->flags & ~KNOWN_FLAGS)) {
        raid_reach(c, paused, speed);
        return;
    }
    if (c->wire != 0 && (r->flags & FLAG_ANSWER) && !(r->flags & ~KNOWN_FLAGS)) {
        likely_answer(c, paused, speed);
        return;
    }
    if (c->wire != 0 && (r->flags & (FLAG_IF_PAUSED | FLAG_IF_RUNNING))
        && (paused < 0 || ((r->flags & FLAG_IF_PAUSED) && !paused)
            || ((r->flags & FLAG_IF_RUNNING) && paused))) {
        /* Not the state the caller named: nothing is built, nothing is posted. */
        llmb_log("LLMB|v5|dll|ack|seq=%u|ctor=0x%x|posted=0|guard=0|skip=1|us=0|paused=%d|speed=%d",
             r->seq, r->ctor_rva, paused, speed);
        return;
    }
    if (c->wire == 0 || ((r->flags & V4_FLAGS) && c->wire != 4) || (r->flags & ~KNOWN_FLAGS)
        || r->argc > c->max_args
        || r->size < 0x28 || r->size > 0x1000
        || r->ctor_rva < g_text_lo || r->ctor_rva >= g_text_hi) {
        llmb_log("LLMB|v5|dll|refused|seq=%u|malformed recipe (magic 0x%x ctor 0x%x size %u argc %u)",
             r->seq, r->magic, r->ctor_rva, r->size, r->argc);
        return;
    }
    /* No game, no post: checked before anything is allocated. */
    void *sink = command_sink();
    if (!sink) { llmb_log("LLMB|v5|dll|refused|seq=%u|no game yet", r->seq); return; }
    /* A command that needs the class tests is not built without them: its raw check takes a
     * handle of the wrong class for the right one and reads through it (#537). */
    if ((r->flags & FLAG_CLASS_TESTS) && check_path() != CHECK_WRAPPER) {
        llmb_log("LLMB|v5|dll|refused|seq=%u|class tests are off on this thread", r->seq);
        return;
    }
    void *obj;
    if ((r->flags & FLAG_RESOLVE) && !(r->flags & FLAG_OBJECTS)) {
        llmb_log("LLMB|v5|dll|refused|seq=%u|a resolve goes only with objects", r->seq);
        return;
    }
    if (r->flags & (FLAG_EVENT | FLAG_ACTION | FLAG_NAMED | FLAG_RAID | FLAG_OBJECTS)) {
        const uint32_t how = r->flags & (FLAG_EVENT | FLAG_ACTION | FLAG_NAMED | FLAG_RAID
                                         | FLAG_OBJECTS | FLAG_FACTORY);
        const char *why = "one of event, action, named or raid, and not a factory";
        obj = how == FLAG_EVENT ? build_event(c, &why)
            : how == FLAG_ACTION ? build_action(c, &why)
            : how == FLAG_NAMED ? build_named(c, &why)
            : how == FLAG_RAID ? build_raid(c, &why)
            : how == (FLAG_OBJECTS | FLAG_FACTORY) ? build_objects(c, &why) : NULL;
        if (!obj) { llmb_log("LLMB|v5|dll|refused|seq=%u|%s", r->seq, why); return; }
    } else if (r->flags & FLAG_FACTORY) {
        obj = ((factory_t)RVA(r->ctor_rva))();
        if (!obj) { llmb_log("LLMB|v5|dll|refused|seq=%u|factory returned null", r->seq); return; }
        if (!apply_fields(obj, c)) {
            (*(dtor_t **)obj)[0](obj, 1);
            llmb_log("LLMB|v5|dll|refused|seq=%u|field write out of bounds", r->seq);
            return;
        }
    } else {
        uint64_t a[MAX_ARGS] = {0};
        for (uint32_t i = 0; i < r->argc; i++) {
            if (r->kind[i] == ARG_IMM) a[i] = r->arg[i];
            else if (r->kind[i] == ARG_USER) {
                const void *name = local_user_name();
                if (!name) { llmb_log("LLMB|v5|dll|refused|seq=%u|no game yet", r->seq); return; }
                a[i] = (uint64_t)(uintptr_t)name;
            } else if (r->kind[i] == ARG_BLOB && r->arg[i] <= c->blob_len - (c->wire >= 3 ? 32 : 16)) {
                /* v3: the largest struct a constructor reads is a unit, 32 bytes */
                a[i] = (uint64_t)(uintptr_t)(r->blob + r->arg[i]);
            } else { llmb_log("LLMB|v5|dll|refused|seq=%u|bad arg %u", r->seq, i); return; }
        }
        obj = ((opnew_t)RVA(LLMB_OPERATOR_NEW_RVA))(r->size);
        if (!obj) { llmb_log("LLMB|v5|dll|refused|seq=%u|operator_new null", r->seq); return; }
        memset(obj, 0, r->size);
        /* ctor(obj, a0..a11) - Microsoft x64: rcx=obj, rdx/r8/r9, then the stack in order. The
         * caller owns the stack arguments, so passing more than the constructor reads is safe. */
        ((ctor_t)RVA(r->ctor_rva))(obj, a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7], a[8], a[9],
                                   a[10], a[11]);
    }
    check_and_post(r, obj, sink, t0, f, paused, speed, "");
}

/* --- division templates (#1233) ----------------------------------------------------------------- */
/* The designer's save button (17372e0 in 1.20.2.1): from the design on the screen, a copy of the
 * template it started from, CUpdateDivisionTemplateCommand(design, cost, &country, template) or
 * CCreateDivisionTemplateCommand with the same arguments. Here the design is made the same way: the
 * game copies the base into an object of ours, its own cell setters fill the grids, its own
 * recompute runs, and the command's constructor copies the result. The base is only ever read. The
 * command's check then compares the experience and the units, and its execution charges it.
 *
 * Offsets are those of the image signatures.h names. A CDivisionTemplate keeps its handle at +8
 * and its data at +0x18; the data has the name (an MSVC std::string) at +8, three grids at +0x48,
 * +0x68 and +0x88, the owner's tag index at +0x1d4 and "is locked" at +0x21d. A grid is its width
 * and height (u16), then the game's array of unit types, the cell (x, y) at x * height + y; an
 * empty cell is null or a type whose byte at +0x10 is 0. */
enum { T_HANDLE = 8, T_DATA = 0x18, D_SIZE = 0x248, D_NAME = 8, D_GRID = 0x48, D_GRID_STEP = 0x20,
       D_OWNER = 0x1d4, D_LOCKED = 0x21d, U_VALID = 0x10, C_TEMPLATES = 0x1b8, C_TAG = 8,
       G_COUNTRIES = 0x310, X_ARMY = 0x10 };
typedef struct { uint16_t w, h; uint32_t pad; const uint8_t **cell; int32_t cap, count; void *alloc; } grid_t;
_Static_assert(sizeof(grid_t) == D_GRID_STEP, "a grid is 0x20 bytes");

static const uint8_t *cell_unit(const grid_t *g, int32_t at) {
    const uint8_t *u = at >= 0 && at < g->count ? g->cell[at] : NULL;
    return u && u[U_VALID] ? u : NULL;
}
static int grid_sane(const grid_t *g) {
    return g->w && g->h && g->w <= 64 && g->h <= 64 && g->count >= 0 && g->cap >= g->count
        && g->count <= (int32_t)g->w * g->h && (g->cell || !g->count);
}
/* The data's name, or NULL when the string does not look like one. */
static const char *data_name(const uint8_t *data, uint64_t *len) {
    uint64_t size, cap; memcpy(&size, data + D_NAME + 0x10, 8); memcpy(&cap, data + D_NAME + 0x18, 8);
    if (size > cap || cap < 15 || cap > 4096) return NULL;
    *len = size;
    return cap > 15 ? *(const char *const *)(data + D_NAME) : (const char *)(data + D_NAME);
}
/* Whether the grids hold exactly the cells the message lists, as they were or as they are to be. */
static int grids_hold(const uint8_t *data, const template_msg_t *m, const uint8_t *const *unit,
                      int now) {
    int32_t want = 0, have = 0;
    for (int k = 0; k < 3; k++) {
        const grid_t *g = (const grid_t *)(data + D_GRID + k * D_GRID_STEP);
        if (!grid_sane(g)) return 0;
        for (int32_t i = 0; i < g->count; i++) have += cell_unit(g, i) != NULL;
    }
    for (uint32_t i = 0; i < m->cells; i++) {
        const tpl_cell_t *c = &m->cell[i];
        const uint8_t n = now ? c->now : c->was;
        const grid_t *g = (const grid_t *)(data + D_GRID + c->grid * D_GRID_STEP);
        if (!n) continue;
        want++;
        if (c->x >= g->w || c->y >= g->h || cell_unit(g, (int32_t)c->x * g->h + c->y) != unit[n - 1])
            return 0;
    }
    return want == have;
}

/* The message on its own: nothing of the game is touched. NULL when it is in order. */
static const char *template_msg_bad(const template_msg_t *m, const char **name) {
    if (m->flags & ~(uint32_t)TPL_EDIT) return "bad template recipe";
    if (m->country <= 0 || m->country > 0xffff || m->size < 0x28 + D_SIZE || m->size > 0x1000
        || m->cells > TPL_CELLS || m->names > TPL_NAMES || m->text_len > TPL_TEXT
        || ((m->flags & TPL_EDIT) && !m->base)) return "bad template recipe";
    if (!memchr(m->was_name, 0, TPL_NAME) || !memchr(m->now_name, 0, TPL_NAME) || !m->now_name[0])
        return "a template recipe carries its names";
    const uint32_t data[] = {m->command_vtable, m->data_vtable, m->unit_table};
    for (int i = 0; i < 3; i++)
        if (in_text(data[i]) || data[i] < 0x1000 || (uint64_t)data[i] + 8 > g_image_size || data[i] & 7)
            return "bad template recipe";
    size_t at = 0;
    for (uint32_t i = 0; i < m->names; i++) {
        const void *nul = at < m->text_len ? memchr(m->text + at, 0, m->text_len - at) : NULL;
        if (!nul || nul == m->text + at) return "a template recipe names its unit types";
        name[i] = m->text + at;
        at = (size_t)((const char *)nul - m->text) + 1;
    }
    for (uint32_t i = 0; i < m->cells; i++) {
        const tpl_cell_t *c = &m->cell[i];
        if (c->grid > 2 || c->was > m->names || c->now > m->names || (c->was && !m->base))
            return "a template cell is out of bounds";
        for (uint32_t j = 0; j < i; j++)
            if (m->cell[j].grid == c->grid && m->cell[j].x == c->x && m->cell[j].y == c->y)
                return "a template cell is given twice";
    }
    return NULL;
}
static const char *template_fns_bad(const template_msg_t *m) {
    for (int i = 0; i < TF_COUNT; i++)
        if (!in_text(m->fn[i].rva) || (uint64_t)m->fn[i].rva + TPL_SIG > g_text_hi
            || memcmp(RVA(m->fn[i].rva), m->fn[i].sig, TPL_SIG) != 0)
            return "a called function's first bytes are not the recipe's (another game build?)";
    return NULL;
}

/* The base in the country's own list, by its handle: the handle is compared, never resolved. */
static uint8_t *own_template(const uint8_t *country, uint64_t handle) {
    garray_t list; memcpy(&list, country + C_TEMPLATES, sizeof list);
    if (!list.data || list.count < 0 || list.cap < list.count || list.count > 100000) return NULL;
    for (int32_t i = 0; i < list.count; i++) {
        uint8_t *t = ((uint8_t **)list.data)[i];
        uint64_t h;
        if (!t) continue;
        memcpy(&h, t + T_HANDLE, 8);
        if (h == handle) return t;
    }
    return NULL;
}

/* The running game's country with this tag index, or NULL. */
static const uint8_t *template_country(const template_msg_t *m, int32_t *tag) {
    const uint8_t *game = *(uint8_t **)RVA(LLMB_GAME_GLOBAL_RVA);
    if (!game) return NULL;
    garray_t countries; memcpy(&countries, game + G_COUNTRIES, sizeof countries);
    if (!countries.data || countries.count <= m->country || countries.count > 0xffff
        || countries.cap < countries.count) return NULL;
    *tag = m->country;
    const uint8_t *country = ((uint8_t *(*)(int32_t *))RVA(m->fn[TF_COUNTRY].rva))(tag);
    int32_t of;
    if (!country || country != ((uint8_t **)countries.data)[m->country]) return NULL;
    memcpy(&of, country + C_TAG, 4);
    return of == m->country ? country : NULL;
}
/* The country's army experience in hundred-thousandths of a point, or -1. */
static int64_t template_xp(const template_msg_t *m, int32_t *tag) {
    const uint8_t *xp = ((const uint8_t *(*)(int32_t *))RVA(m->fn[TF_EXPERIENCE].rva))(tag);
    if (!xp) return -1;
    int64_t have; memcpy(&have, xp + X_ARMY, 8);        /* 1/32768 of a point */
    return have < 0 || have > (1ll << 40) ? -1 : have * 100000 / 32768;
}
/* How many of the country's templates have the message's new name and design (the base only, for
 * an edit), and the handle of the last one. */
static int template_done(const template_msg_t *m, const uint8_t *country, const uint8_t *const *unit,
                         uint64_t *handle) {
    garray_t list; memcpy(&list, country + C_TEMPLATES, sizeof list);
    if (!list.data || list.count < 0 || list.cap < list.count || list.count > 100000) return 0;
    int n = 0;
    for (int32_t i = 0; i < list.count; i++) {
        const uint8_t *t = ((uint8_t **)list.data)[i];
        uint64_t h, len;
        if (!t) continue;
        memcpy(&h, t + T_HANDLE, 8);
        if ((m->flags & TPL_EDIT) && h != m->base) continue;
        if (*(void *const *)(t + T_DATA) != RVA(m->data_vtable)) continue;
        const char *is = data_name(t + T_DATA, &len);
        if (!is || len != strlen(m->now_name) || memcmp(is, m->now_name, len) != 0
            || !grids_hold(t + T_DATA, m, unit, 1)) continue;
        n++; *handle = h;
    }
    return n;
}

/* The template command that was posted last, until the game has run it: what the harness still has
 * to collect of the price is known only from what the game took. Looked at once a frame on the
 * game's main thread: the experience is read just before and just after the change shows, so what
 * else moves it hardly comes between. */
#define TPL_WAIT_MS 60000
static struct {
    int on, before;
    template_msg_t m;
    const uint8_t *unit[TPL_NAMES];
    const void *game;
    int64_t xp, full, asked;
    ULONGLONG since;
} g_tw;

static void template_watch(void) {
    if (!g_tw.on || check_path() != CHECK_WRAPPER) return;
    const char *why = NULL;
    int32_t tag;
    uint64_t handle = 0;
    const uint8_t *country = NULL;
    int64_t xp = -1;
    if (*(void **)RVA(LLMB_GAME_GLOBAL_RVA) != g_tw.game) why = "another game";
    else if (!(country = template_country(&g_tw.m, &tag))) why = "no such country";
    else if ((xp = template_xp(&g_tw.m, &tag)) < 0) why = "the country's experience cannot be read";
    if (!why && template_done(&g_tw.m, country, g_tw.unit, &handle) > g_tw.before) {
        g_tw.on = 0;
        llmb_log("LLMB|v5|dll|applied|seq=%u|taken=%lld|full=%lld|asked=%lld|type=%u|id=%u", g_tw.m.seq,
                 (long long)(g_tw.xp - xp), (long long)g_tw.full, (long long)g_tw.asked,
                 (uint32_t)handle, (uint32_t)(handle >> 32));
        return;
    }
    if (!why && GetTickCount64() - g_tw.since > TPL_WAIT_MS) why = "the change did not show in time";
    if (why) {
        g_tw.on = 0;
        llmb_log("LLMB|v5|dll|unapplied|seq=%u|%s", g_tw.m.seq, why);
        return;
    }
    g_tw.xp = xp;
}

/* The command for a template message, or NULL with *why. *full and *asked: the designer's price and
 * what the game will take from this country (hundred-thousandths of a point of experience): an
 * AI-run country is asked NAI.DIVISION_TEMPLATE_XP_COST_FACTOR of the price, so a country
 * that cannot pay the full one is refused here, and the harness collects the rest. */
static void *build_template(const template_msg_t *m, const char **why, int64_t *full, int64_t *asked) {
    const char *name[TPL_NAMES];
    if (g_tw.on) { *why = "the last template change is still on its way"; return NULL; }
    if ((*why = template_msg_bad(m, name)) != NULL) return NULL;
    if (check_path() != CHECK_WRAPPER) { *why = "not on the game's main thread"; return NULL; }
    if ((*why = template_fns_bad(m)) != NULL) return NULL;
#define TFN(i) RVA(m->fn[i].rva)
    if (!*(void **)RVA(LLMB_GAME_GLOBAL_RVA)) { *why = "no game yet"; return NULL; }
    int32_t tag, of;
    const uint8_t *country = template_country(m, &tag);
    if (!country) { *why = "no such country"; return NULL; }

    void *table = *(void **)RVA(m->unit_table);
    if (!table) { *why = "no unit types yet"; return NULL; }
    const uint8_t *unit[TPL_NAMES];
    for (uint32_t i = 0; i < m->names; i++) {
        const uint32_t sym = symbol_of(m->fn[TF_SYMBOL].rva, name[i]);
        unit[i] = sym == NO_SYMBOL ? NULL
                : ((const uint8_t *(*)(void *, uint32_t))TFN(TF_UNIT_FIND))(table, sym);
        if (!unit[i] || !unit[i][U_VALID]) { *why = "a unit type finds nothing in the game"; return NULL; }
    }

    uint8_t *base = NULL;
    if (m->base) {
        base = own_template(country, m->base);
        if (!base) { *why = "the country has no such template now"; return NULL; }
        const uint8_t *d = base + T_DATA;
        if (*(void *const *)d != RVA(m->data_vtable)) { *why = "the template is not one"; return NULL; }
        memcpy(&of, d + D_OWNER, 4);
        if (of != m->country) { *why = "the template is another country's"; return NULL; }
        if (!((uint8_t (*)(const uint8_t *))TFN(TF_MODIFIABLE))(d)) {
            *why = "the template is locked"; return NULL;
        }
        uint64_t len; const char *is = data_name(d, &len);
        if (!is || len != strlen(m->was_name) || memcmp(is, m->was_name, len) != 0
            || !grids_hold(d, m, unit, 0)) {
            *why = "the template changed since the save was read"; return NULL;
        }
    }

    uint8_t *work = ((opnew_t)RVA(LLMB_OPERATOR_NEW_RVA))(D_SIZE);
    if (!work) { *why = "operator_new null"; return NULL; }
    memset(work, 0, D_SIZE);
    if (base) ((void *(*)(uint8_t *, const uint8_t *))TFN(TF_COPY))(work, base + T_DATA);
    else ((void *(*)(uint8_t *, int32_t *))TFN(TF_NEW))(work, &tag);
    /* From here the copy is destroyed whatever happens; one that is not of the class the layout
     * says has no destructor to trust, and is left. */
    if (*(void **)work != RVA(m->data_vtable)) { *why = "the copy is not a template"; return NULL; }
    void *obj = NULL;
    uint64_t handle;
    int changed = 0, fits = 1;
    for (uint32_t i = 0; i < m->cells; i++) {
        const tpl_cell_t *c = &m->cell[i];
        const grid_t *g = (const grid_t *)(work + D_GRID + c->grid * D_GRID_STEP);
        changed |= c->was != c->now;
        if (c->now && (!grid_sane(g) || c->x >= g->w || c->y >= g->h)) fits = 0;
    }
    if ((m->flags & TPL_EDIT) && !changed && strcmp(m->was_name, m->now_name) == 0) {
        *why = "nothing changes"; goto done;
    }
    if (!fits) { *why = "the design does not fit the game's grid"; goto done; }
    if (changed) {
        typedef void (*set_t)(uint8_t *, const uint8_t *, uint32_t at, uint8_t recompute);
        /* the array holds plain pointers: an empty grid is a count of 0, as a new one has */
        for (int k = 0; k < 3; k++) ((grid_t *)(work + D_GRID + k * D_GRID_STEP))->count = 0;
        for (uint32_t i = 0; i < m->cells; i++) {
            const tpl_cell_t *c = &m->cell[i];
            if (c->now) ((set_t)TFN(TF_SET_LINE + c->grid))(work, unit[c->now - 1],
                                                           (uint32_t)c->x | (uint32_t)c->y << 16, 0);
        }
        ((void (*)(uint8_t *))TFN(TF_RECOMPUTE))(work);
    }
    if (!grids_hold(work, m, unit, 1)) {
        *why = "the game does not keep this design (a company or column it does not allow)"; goto done;
    }
    if (strcmp(m->was_name, m->now_name) != 0 || !base)
        ((void *(*)(uint8_t *, const char *, uint64_t))TFN(TF_ASSIGN))(work + D_NAME, m->now_name,
                                                                       strlen(m->now_name));
    /* the price, as the save button and the command's own check work it out; a design from nothing
     * is priced against an empty template, as the check does */
    {
        uint8_t *empty = NULL;
        if (!base) {
            empty = ((opnew_t)RVA(LLMB_OPERATOR_NEW_RVA))(D_SIZE);
            if (!empty) { *why = "operator_new null"; goto done; }
            memset(empty, 0, D_SIZE);
            ((void *(*)(uint8_t *, int32_t *))TFN(TF_NEW))(empty, &tag);
        }
        ((void *(*)(int64_t *, const uint8_t *, const uint8_t *, int32_t *))TFN(TF_COST))(
            full, base ? base + T_DATA : empty, work, &tag);
        if (empty) (*(dtor_t **)empty)[0](empty, 1);
    }
    ((void *(*)(int64_t *, int64_t, int32_t *))TFN(TF_AI_COST))(asked, *full, &tag);
    if (*full < 0 || *asked < 0 || *full > 100000000000ll) { *why = "the price makes no sense"; goto done; }
    const int64_t have = template_xp(m, &tag);
    if (have < 0) { *why = "the country's experience cannot be read"; goto done; }
    if (have < *full) { *why = "not enough army experience"; goto done; }
    obj = ((opnew_t)RVA(LLMB_OPERATOR_NEW_RVA))(m->size);
    if (!obj) { *why = "operator_new null"; goto done; }
    memset(obj, 0, m->size);
    /* the constructor copies the design, the price, the tag and the base's handle */
    ((void *(*)(void *, const uint8_t *, int64_t, int32_t *, uint8_t *))TFN(TF_CTOR))(obj, work, *full,
                                                                                     &tag, base);
    if (*(void **)obj != RVA(m->command_vtable)) {
        obj = NULL; *why = "the constructor made another command";
    } else if (!(m->flags & TPL_EDIT)) {
        ((uint8_t *)obj)[0x28 + D_LOCKED] = 0;          /* as the designer's duplicate does */
    }
    if (obj) {                                          /* for template_watch, once it is posted */
        g_tw.m = *m; g_tw.xp = have; g_tw.full = *full; g_tw.asked = *asked;
        memset(g_tw.unit, 0, sizeof g_tw.unit);
        memcpy(g_tw.unit, unit, m->names * sizeof unit[0]);
        g_tw.game = *(void **)RVA(LLMB_GAME_GLOBAL_RVA);
        g_tw.before = template_done(m, country, unit, &handle);
    }
done:
    (*(dtor_t **)work)[0](work, 1);
    return obj;
#undef TFN
}

static void post_template(const template_msg_t *m) {
    LARGE_INTEGER f, t0; QueryPerformanceFrequency(&f); QueryPerformanceCounter(&t0);
    const char *why = NULL;
    int64_t full = 0, asked = 0;
    void *sink = command_sink();
    void *obj = sink ? build_template(m, &why, &full, &asked) : NULL;
    if (!sink) why = "no game yet";
    if (!obj) {
        llmb_log("LLMB|v5|dll|refused|seq=%u|%s", m->seq, why);
        return;
    }
    recipe3_t r; memset(&r, 0, sizeof r);
    r.seq = m->seq; r.ctor_rva = m->fn[TF_CTOR].rva;
    char extra[64]; snprintf(extra, sizeof extra, "|full=%lld|asked=%lld", (long long)full, (long long)asked);
    g_tw.on = check_and_post(&r, obj, sink, t0, f, clock_paused(), clock_speed(), extra);
    g_tw.since = GetTickCount64();
}

/* --- the pipe, drained on the render thread via a vtable hook of IDXGISwapChain::Present -------- */
/* We swap one slot of the swapchain's vtable (index 8, Present) for our own, saving the original.
 * Running from the game's own Present means the command is posted on the thread the UI posts from,
 * and nothing extra is drawn. No inline patching, no trampoline. A reader thread moves whole
 * messages from the pipe into a small queue; the hook only takes from the queue. */

static HANDLE g_pipe = INVALID_HANDLE_VALUE;
typedef HRESULT (STDMETHODCALLTYPE *present_t)(IDXGISwapChain *, UINT, UINT);
static present_t g_present_orig;
#define QCAP 1024
static cmd_t g_q[QCAP];
static volatile LONG g_qhead, g_qtail;
/* Template messages (v5) wait here, in the order their places in g_q come up. */
#define TQCAP 16
static template_msg_t g_tq[TQCAP];
static LONG g_tqhead, g_tqtail;
static CRITICAL_SECTION g_qlock;

static DWORD WINAPI pipe_thread(LPVOID unused) {
    (void)unused;
    for (;;) {
        if (!ConnectNamedPipe(g_pipe, NULL) && GetLastError() != ERROR_PIPE_CONNECTED) {
            DisconnectNamedPipe(g_pipe);    /* e.g. ERROR_NO_DATA: a client came and went */
            Sleep(50); continue;
        }
        static uint8_t buf[sizeof(template_msg_t)]; DWORD got; cmd_t c;    /* one pipe thread */
        /* One message per command; a message longer than v5 fails the read and ends the session. */
        while (ReadFile(g_pipe, buf, sizeof buf, &got, NULL) && got > 0) {
            decode(buf, got, &c);
            EnterCriticalSection(&g_qlock);
            if (g_qtail - g_qhead < QCAP && (c.wire != 5 || g_tqtail - g_tqhead < TQCAP)) {
                if (c.wire == 5) memcpy(&g_tq[g_tqtail++ % TQCAP], buf, sizeof(template_msg_t));
                g_q[g_qtail++ % QCAP] = c;
            }
            else llmb_log("LLMB|v5|dll|refused|seq=%u|queue full", c.r.seq);
            LeaveCriticalSection(&g_qlock);
        }
        DisconnectNamedPipe(g_pipe);
    }
}

static void drain_queue(void) {
    for (int n = 0; n < 64; n++) {            /* at most 64 commands a frame */
        cmd_t c;
        static template_msg_t t;              /* only the render thread is here */
        EnterCriticalSection(&g_qlock);
        int have = g_qhead < g_qtail;
        if (have) c = g_q[g_qhead++ % QCAP];
        if (have && c.wire == 5) t = g_tq[g_tqhead++ % TQCAP];
        LeaveCriticalSection(&g_qlock);
        if (!have) return;
        if (c.wire == 5) post_template(&t);
        else post_command(&c);
    }
}

static HRESULT STDMETHODCALLTYPE present_hook(IDXGISwapChain *swap, UINT sync, UINT flags) {
    if (InterlockedExchange(&g_ready, 1) == 0) llmb_log("LLMB|v5|dll|present|first frame");
    template_watch();
    request_watch();
    afl_drain();
    drain_queue();
    return g_present_orig(swap, sync, flags);
}

/* Create a throwaway device and swapchain on a hidden window to read Present's address, then swap
 * the vtable slot process-wide so the game's own swapchain calls us. Returns 0 on success. */
static int install_present_hook(void) {
    WNDCLASSEXA wc = {.cbSize = sizeof wc, .lpfnWndProc = DefWindowProcA, .hInstance = g_self,
                      .lpszClassName = "llmb_cmd_wnd"};
    RegisterClassExA(&wc);
    HWND hwnd = CreateWindowA(wc.lpszClassName, "", WS_OVERLAPPEDWINDOW, 0, 0, 8, 8, NULL, NULL,
                              g_self, NULL);
    DXGI_SWAP_CHAIN_DESC sd = {0};
    sd.BufferCount = 1;
    sd.BufferDesc.Width = 8; sd.BufferDesc.Height = 8;
    sd.BufferDesc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    sd.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
    sd.OutputWindow = hwnd; sd.SampleDesc.Count = 1; sd.Windowed = TRUE;
    IDXGISwapChain *sc = NULL; ID3D11Device *dev = NULL; ID3D11DeviceContext *ctx = NULL;
    HRESULT hr = D3D11CreateDeviceAndSwapChain(NULL, D3D_DRIVER_TYPE_HARDWARE, NULL, 0, NULL, 0,
                                               D3D11_SDK_VERSION, &sd, &sc, &dev, NULL, &ctx);
    if (FAILED(hr) || !sc) { llmb_log("D3D11CreateDeviceAndSwapChain failed: 0x%lx", hr);
        if (hwnd) DestroyWindow(hwnd); return 1; }
    void **vtbl = *(void ***)sc;            /* IDXGISwapChain::Present is vtable index 8 */
    DWORD old;
    /* #709: a page that cannot be made writable is left alone (a write there would crash the
     * game at load); the caller logs "could not install the present hook" and does nothing. */
    if (!VirtualProtect(&vtbl[8], sizeof(void *), PAGE_EXECUTE_READWRITE, &old)) {
        llmb_log("VirtualProtect on the Present slot failed: %lu", GetLastError());
        sc->lpVtbl->Release(sc); ctx->lpVtbl->Release(ctx); dev->lpVtbl->Release(dev);
        DestroyWindow(hwnd);
        return 1;
    }
    g_present_orig = (present_t)vtbl[8];
    vtbl[8] = (void *)present_hook;
    DWORD unused;
    if (!VirtualProtect(&vtbl[8], sizeof(void *), old, &unused))
        llmb_log("VirtualProtect could not restore the Present slot's protection: %lu",
                 GetLastError());
    sc->lpVtbl->Release(sc); ctx->lpVtbl->Release(ctx); dev->lpVtbl->Release(dev);
    DestroyWindow(hwnd);
    return 0;
}

static DWORD WINAPI init_thread(LPVOID unused) {
    (void)unused;
    char path[MAX_PATH];
    GetModuleFileNameA(g_self, path, sizeof path);         /* our own folder, not the game */
    char *slash = strrchr(path, '\\'); if (slash) strcpy(slash + 1, "llmb_cmd.log");
    g_log = fopen(path, "a");
    g_base = GetModuleHandleA(NULL);
    if (!signatures_match()) {
        llmb_log("signatures did not match; doing nothing (pid %lu)", GetCurrentProcessId());
        return 0;
    }
    InitializeCriticalSection(&g_qlock);
    /* One copy per game. A second copy's throwaway swapchain makes the Steam overlay re-hook
     * Present over the first copy's hook, and the two then call each other until the stack
     * overflows (rig 2026-12-25, crash hoi4_20261225_071314). So a second copy does nothing. */
    char name[64]; snprintf(name, sizeof name, "Local\\llmb-cmd-%lu", GetCurrentProcessId());
    HANDLE once = CreateMutexA(NULL, FALSE, name);
    if (!once || GetLastError() == ERROR_ALREADY_EXISTS) {
        llmb_log("llmb_cmd is already loaded in this game; doing nothing (pid %lu)", GetCurrentProcessId());
        return 0;
    }
    char pipe[64]; snprintf(pipe, sizeof pipe, "\\\\.\\pipe\\llmb-cmd-%lu", GetCurrentProcessId());
    g_pipe = CreateNamedPipeA(pipe, PIPE_ACCESS_INBOUND | FILE_FLAG_FIRST_PIPE_INSTANCE,
                              PIPE_TYPE_MESSAGE | PIPE_READMODE_MESSAGE | PIPE_WAIT
                              | PIPE_REJECT_REMOTE_CLIENTS, 1, 0, 65536, 0, NULL);
    if (g_pipe == INVALID_HANDLE_VALUE) { llmb_log("could not create %s; doing nothing", pipe); return 0; }
    if (install_present_hook()) { llmb_log("could not install the present hook; doing nothing"); return 0; }
    CreateThread(NULL, 0, pipe_thread, NULL, 0, NULL);
    /* Before the ready line, so a reader that waits for ready has seen it (cmdchannel.DllLog). */
    llmb_log("llmb_cmd recipe v3 (pid %lu)", GetCurrentProcessId());
    llmb_log("llmb_cmd recipe v4 (pid %lu)", GetCurrentProcessId());
    /* Division templates (#1233): a message of their own, which an older DLL cannot read. */
    llmb_log("llmb_cmd recipe v5 (pid %lu)", GetCurrentProcessId());
    /* The by-name mode (#725). A DLL built before it refuses that flag as malformed. */
    llmb_log("llmb_cmd named objects (pid %lu)", GetCurrentProcessId());
    /* The raid mode (#1022). A DLL built before it refuses that flag as malformed. */
    llmb_log("llmb_cmd raids (pid %lu)", GetCurrentProcessId());
    /* Object fields and AI holds (#1073, #1074). A DLL built before them refuses both flags. */
    llmb_log("llmb_cmd object fields (pid %lu)", GetCurrentProcessId());
    llmb_log("llmb_cmd ai holds (pid %lu)", GetCurrentProcessId());
    /* The raid AI hold (#1120). A DLL built before it refuses that flag as malformed. */
    llmb_log("llmb_cmd raid ai hold (pid %lu)", GetCurrentProcessId());
    /* The naval and air AI filter (#1275). A DLL built before it refuses that flag as malformed. */
    llmb_log("llmb_cmd ai filter (pid %lu)", GetCurrentProcessId());
    /* The answers to a person's requests (#1294): one more operation of the AI filter. */
    llmb_log("llmb_cmd ai filter requests (pid %lu)", GetCurrentProcessId());
    /* Three holds side by side (#1293). A DLL built before it answers "another call is held". */
    llmb_log("llmb_cmd call holds %d (pid %lu)", CALL_SITES, GetCurrentProcessId());
#ifdef LLMB_HAVE_WRAPPER
    /* The wrapper is compiled in. Whether a post takes it is decided per post, by the thread:
     * each ack, and a state read, names the path. */
    llmb_log("llmb_cmd validation wrapper (pid %lu)", GetCurrentProcessId());
#else
    llmb_log("llmb_cmd validation raw (pid %lu)", GetCurrentProcessId());
#endif
    llmb_log("llmb_cmd ready: signatures matched, pipe %s", pipe);
    return 0;
}

BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, LPVOID reserved) {
    if (reason == DLL_PROCESS_ATTACH) {
        g_self = inst;
        DisableThreadLibraryCalls(inst);
        CreateThread(NULL, 0, init_thread, NULL, 0, NULL);
    } else if (reason == DLL_PROCESS_DETACH && !reserved) {
        /* unloaded while the game runs on: the held calls go back to the game's own, and the AI filter is off */
        for (int i = 0; i < CALL_SITES; i++) call_restore(&g_calls[i], 1, "unloaded");
        af_arm(0, "unloaded");
    }
    return TRUE;
}
