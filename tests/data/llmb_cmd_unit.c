/* A host for the DLL's own recipe handling, without a game (#528, tests/test_528_unit_commands.py).
 * It includes llmb_cmd.c whole, so decode, apply_fields and array_append are the shipped code, and
 * feeds them the pipe messages cmdchannel packed into the folder given as argv[1]. The array's
 * allocator is a stand-in with the game's vtable shape (+8 allocate, +0x10 free). Exit 0 and
 * "ok <n>" when every check holds. */
#include "llmb_cmd.c"
#include <stdlib.h>

static int g_allocs, g_frees, g_checks;
static void *t_alloc(void *self, uint64_t bytes, uint32_t align) {
    (void)self; (void)align; g_allocs++; return malloc(bytes);
}
static void t_free(void *self, void *p) { (void)self; g_frees++; free(p); }
static void *g_vtable[3] = {NULL, (void *)t_alloc, (void *)t_free};
static void **g_allocator = g_vtable;        /* an object whose first word is its vtable */

static DWORD load(const char *dir, const char *name, uint8_t *buf) {
    char path[600]; snprintf(path, sizeof path, "%s/%s", dir, name);
    FILE *fh = fopen(path, "rb");
    if (!fh) { printf("missing %s\n", path); exit(2); }
    DWORD got = (DWORD)fread(buf, 1, 300, fh); fclose(fh);
    return got;
}

#define CHECK(cond) do { if (!(cond)) { printf("FAILED line %d: %s\n", __LINE__, #cond); return 1; } \
                         g_checks++; } while (0)

/* A zeroed command object with empty game arrays at the given offsets. */
static uint8_t *object(uint32_t size, const uint32_t *arrays, int n) {
    uint8_t *obj = calloc(1, size);
    for (int i = 0; i < n; i++) ((garray_t *)(obj + arrays[i]))->alloc = &g_allocator;
    return obj;
}

int main(int argc, char **argv) {
    if (argc < 2) return 2;
    uint8_t buf[300]; cmd_t c; DWORD got;

    /* 1: a v2 message keeps its four arguments and its 64-byte blob */
    got = load(argv[1], "v2.bin", buf); decode(buf, got, &c);
    CHECK(got == 128 && c.wire == 2 && c.max_args == 4 && c.blob_len == 64 && c.r.seq == 7
          && c.r.argc == 4 && c.r.kind[0] == ARG_BLOB && c.r.arg[1] == 2493 && c.r.arg[2] == 1
          && c.r.arg[3] == 2 && *(uint32_t *)(c.r.blob + 0x18) == 51
          && *(uint32_t *)(c.r.blob + 0x1c) == 256);

    /* 2: a v3 message carries nine arguments in order */
    got = load(argv[1], "v3.bin", buf); decode(buf, got, &c);
    CHECK(got == 256 && c.wire == 3 && c.max_args == 12 && c.blob_len == 120 && c.r.argc == 9
          && c.r.ctor_rva == 0x13ff3a0 && c.r.size == 136 && c.r.arg[1] == 2493 && c.r.arg[3] == 2
          && c.r.arg[8] == 0 && *(uint32_t *)(c.r.blob + 0x18) == 51);

    /* 3: negatives - a relabelled v2 message and a truncated one are neither form */
    got = load(argv[1], "relabel.bin", buf); decode(buf, got, &c);
    CHECK(c.wire == 0 && c.r.seq == 7);
    got = load(argv[1], "short.bin", buf); decode(buf, got, &c);
    CHECK(c.wire == 0);

    /* 4: factory fields and two 8-byte handles appended to the array at +0x30 */
    got = load(argv[1], "fac.bin", buf); decode(buf, got, &c);
    CHECK(c.wire == 3 && (c.r.flags & FLAG_FACTORY) && c.r.size == 0x60);
    uint32_t at30[] = {0x30};
    uint8_t *obj = object(c.r.size, at30, 1);
    obj[0x28] = 9;
    CHECK(apply_fields(obj, &c) == 1);
    garray_t *units = (garray_t *)(obj + 0x30);
    CHECK(obj[0x28] == 0 && *(uint32_t *)(obj + 0x48) == 67 && *(uint32_t *)(obj + 0x4c) == 42
          && units->count == 2 && units->cap >= 2
          && ((uint32_t *)units->data)[0] == 51 && ((uint32_t *)units->data)[1] == 256
          && ((uint32_t *)units->data)[2] == 4713 && ((uint32_t *)units->data)[3] == 133371);

    /* 5: nine 4-byte provinces grow the array through the allocator, freeing the old buffer */
    got = load(argv[1], "path.bin", buf); decode(buf, got, &c);
    uint32_t at28[] = {0x28};
    uint8_t *mv = object(c.r.size, at28, 1);
    int frees = g_frees;
    CHECK(apply_fields(mv, &c) == 1);
    garray_t *path = (garray_t *)(mv + 0x28);
    CHECK(path->count == 9 && path->cap >= 9 && g_frees > frees && *(uint32_t *)(mv + 0x58) == 3);
    for (int i = 0; i < 9; i++) CHECK(((uint32_t *)path->data)[i] == (uint32_t)(100 + i));

    /* 6: negative - an offset that holds no array (no allocator) is refused, the bytes there untouched */
    uint8_t *bare = calloc(1, c.r.size);
    CHECK(apply_fields(bare, &c) == 0 && ((garray_t *)(bare + 0x28))->data == NULL);

    /* 7: negative - an append inside a v2 message is refused (v2 never had the op) */
    got = load(argv[1], "smuggled.bin", buf); decode(buf, got, &c);
    uint8_t *v2obj = object(c.r.size, at28, 1);
    CHECK(c.wire == 2 && apply_fields(v2obj, &c) == 0 && ((garray_t *)(v2obj + 0x28))->count == 0);

    /* 8: a v2 factory message still writes its fields */
    got = load(argv[1], "old.bin", buf); decode(buf, got, &c);
    uint8_t *plain = calloc(1, c.r.size);
    CHECK(c.wire == 2 && apply_fields(plain, &c) == 1 && *(uint32_t *)(plain + 0x58) == 3);

    /* 9: negative - an append whose array header would overrun the object */
    cmd_t bad; memset(&bad, 0, sizeof bad);
    bad.wire = 3; bad.blob_len = 120; bad.r.size = 0x40;
    bad.r.blob[0] = 0x30; bad.r.blob[2] = OP_APPEND4;
    uint8_t *small = object(0x60, at30, 1);
    CHECK(apply_fields(small, &bad) == 0);

    /* 10: negatives - a handle with no high half, a high half alone, one for another array */
    cmd_t h; uint8_t *ho;
    memset(&h, 0, sizeof h); h.wire = 3; h.blob_len = 120; h.r.size = 0x60;
    h.r.blob[8 * 14] = 0x30; h.r.blob[8 * 14 + 2] = OP_APPEND8;           /* the last entry */
    ho = object(0x60, at30, 1);
    CHECK(apply_fields(ho, &h) == 0 && ((garray_t *)(ho + 0x30))->count == 0);
    memset(h.r.blob, 0, sizeof h.r.blob);
    h.r.blob[0] = 0x30; h.r.blob[2] = OP_HIGH;
    CHECK(apply_fields(ho, &h) == 0);
    h.r.blob[2] = OP_APPEND8; h.r.blob[8] = 0x38; h.r.blob[10] = OP_HIGH;
    CHECK(apply_fields(ho, &h) == 0 && ((garray_t *)(ho + 0x30))->count == 0);

    /* 11: negative - a header with room claimed and no buffer is not an array */
    garray_t odd = {NULL, 4, 0, &g_allocator}; uint32_t one = 1;
    CHECK(array_append(&odd, &one, 4) == 0 && odd.count == 0);

    printf("ok %d\n", g_checks);
    return 0;
}
