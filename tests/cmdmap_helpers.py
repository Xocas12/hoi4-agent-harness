"""A tiny 64-bit PE image with MSVC-style RTTI, built in memory for the command-map tests (#474).

Three sections (.text, .rdata, .pdata). ``build()`` lays out a ``CCommand`` base, the command
classes asked for, one class that is not a command, the session's post function and the AI's
wrapper, and one caller per (class, path) that builds the command and posts it."""

from __future__ import annotations

import struct

from hoi4_harness import cmdmap

BASE = 0x140000000
TEXT, RDATA, PDATA = 0x1000, 0x4000, 0x8000
TEXT_RAW, RDATA_RAW, PDATA_RAW = 0x400, 0x3400, 0x7400
TEXT_SIZE, RDATA_SIZE, PDATA_SIZE = 0x3000, 0x4000, 0x400


class Builder:
    def __init__(self):
        self.text = bytearray()
        self.rdata = bytearray()
        self.funcs: list[tuple[int, int]] = []

    # --- .text ------------------------------------------------------------------------------
    def func(self, body: bytes = b"\xc3") -> int:
        """Append a function (padded to 16 bytes) and return its rva."""
        start = TEXT + len(self.text)
        self.text += body
        self.funcs.append((start, TEXT + len(self.text)))
        self.text += b"\xcc" * (-len(self.text) % 16)
        return start

    def here(self) -> int:
        return TEXT + len(self.text)

    @staticmethod
    def lea(at: int, target: int) -> bytes:
        return b"\x48\x8d\x05" + struct.pack("<i", target - (at + 7))

    @staticmethod
    def call(at: int, target: int) -> bytes:
        return b"\xe8" + struct.pack("<i", target - (at + 5))

    @staticmethod
    def mov_rcx_rip(at: int, target: int) -> bytes:        # mov rcx, [rip+disp32]  (7 bytes)
        return b"\x48\x8b\x0d" + struct.pack("<i", target - (at + 7))

    @staticmethod
    def call_rax_off(off: int) -> bytes:                   # call qword ptr [rax+disp32]
        return b"\xff\x90" + struct.pack("<i", off)

    @staticmethod
    def mov_ecx(size: int) -> bytes:                       # mov ecx, imm32  (5 bytes)
        return b"\xb9" + struct.pack("<I", size)

    # --- .rdata -----------------------------------------------------------------------------
    def blob(self, data: bytes, align: int = 8) -> int:
        self.rdata += b"\0" * (-len(self.rdata) % align)
        rva = RDATA + len(self.rdata)
        self.rdata += data
        return rva

    def klass(self, name: str, slots: list[int], bases: list[int] = ()) -> tuple[int, int]:
        """RTTI and a vtable for one class. Returns (type descriptor rva, vtable rva)."""
        td = self.blob(b"\0" * 16 + name.encode() + b"\0")
        bcds = [self.blob(struct.pack("<iIiiiI", t, 0, 0, -1, 0, 0), 4) for t in (td, *bases)]
        arr = self.blob(b"".join(struct.pack("<i", b) for b in bcds), 4)
        chd = self.blob(struct.pack("<IIIi", 0, 0, len(bcds), arr), 4)
        col = self.blob(b"", 4)
        self.blob(struct.pack("<IIIiii", 1, 0, 0, td, chd, col), 4)
        self.blob(struct.pack("<Q", BASE + col))
        vtable = self.blob(b"".join(struct.pack("<Q", BASE + s) for s in slots) + struct.pack("<Q", 0))
        return td, vtable

    # --- the file ---------------------------------------------------------------------------
    def image(self, timestamp: int = 1234) -> bytes:
        pdata = b"".join(struct.pack("<III", b, e, 0) for b, e in sorted(self.funcs))
        assert len(self.text) <= TEXT_SIZE and len(self.rdata) <= RDATA_SIZE and len(pdata) <= PDATA_SIZE
        head = bytearray(0x400)
        head[:2] = b"MZ"
        struct.pack_into("<I", head, 0x3C, 0x80)
        pe = 0x80
        head[pe:pe + 4] = b"PE\0\0"
        struct.pack_into("<HHI", head, pe + 4, 0x8664, 3, timestamp)
        struct.pack_into("<H", head, pe + 20, 240)
        struct.pack_into("<H", head, pe + 24, 0x20B)
        struct.pack_into("<Q", head, pe + 24 + 24, BASE)
        o = pe + 24 + 240
        for name, rva, vsize, raw in ((b".text", TEXT, TEXT_SIZE, TEXT_RAW),
                                      (b".rdata", RDATA, RDATA_SIZE, RDATA_RAW),
                                      (b".pdata", PDATA, len(pdata), PDATA_RAW)):
            head[o:o + 8] = name.ljust(8, b"\0")
            size = {TEXT: TEXT_SIZE, RDATA: RDATA_SIZE, PDATA: PDATA_SIZE}[rva]
            struct.pack_into("<IIII", head, o + 8, vsize, rva, size, raw)
            o += 40
        return (bytes(head) + bytes(self.text).ljust(TEXT_SIZE, b"\xcc")
                + bytes(self.rdata).ljust(RDATA_SIZE, b"\0") + pdata.ljust(PDATA_SIZE, b"\0"))


#: The sink vtable offset the generic post uses (mirrors the real `call [rax+0x88]`).
SINK_OFFSET = 0x88
#: The vtable offset of the command's own validity check the generic post calls (the real `+0x48`).
VALID_OFFSET = 0x48


def build(commands: dict[str, tuple[str, ...]], *, timestamp: int = 1234,
          ai_assert: bytes = cmdmap.AI_POST_ASSERT, sizes: dict[str, int] | None = None,
          no_opnew: tuple[str, ...] = (), local_user: str | None = None,
          local_user_ctor: bool = True, valid_call: bool = True,
          extra_slots: dict | None = None, also=None) -> bytes:
    """``commands``: class name -> the paths that post it, of "ai" and "session".

    The "ai" path is the real generic-post shape: it loads a command-sink singleton
    (``mov rcx,[rip+d]; mov rax,[rcx]; call [rax+SINK_OFFSET]``) and tail-calls the session post.
    A command in ``sizes`` is built through the ``mov ecx,<size>; call operator_new; call ctor``
    idiom; one named in ``no_opnew`` is built without it (stack-built), so its recipe is ``None``.
    With ``local_user`` (a class name), that class is also built the UI's way: ``mov rcx,[rip+game];
    call local_user; lea rdx,[rax+0x40]; call ctor`` (with ``local_user_ctor=False`` the last call
    goes to a non-constructor). Also built: ``CNotACommand`` (no CCommand base) posted through the
    session. ``extra_slots``: class name -> ``fn(builder) -> rva``, one more virtual function for
    that class (its Execute, for the shapes cmdmap.clock_recipe reads, #481). ``more``:
    ``fn(builder)``, called last, to add anything else to the image (#542)."""
    sizes = sizes or {}
    extra_slots = extra_slots or {}
    b = Builder()
    s0, s1, s2 = b.func(), b.func(b"\x32\xc0\xc3"), b.func(b"\xb0\x01\xc3")
    log = b.blob(cmdmap.SESSION_POST_LOG + b"\0", 1)
    check = b.blob(ai_assert + b"\0", 1)
    singleton = b.blob(struct.pack("<Q", 0))            # the sink-singleton pointer slot
    at = b.here()
    session = b.func(b.lea(at, log) + b"\xc3")
    opnew = b.func(b"\x48\x83\xec\x28\x48\x83\xc4\x28\xc3")   # a distinct allocator stub
    game = b.blob(struct.pack("<Q", 0))                 # the game-state pointer slot
    user_fn = b.func(b"\x40\x53\x48\x83\xec\x20\xc3")   # local_user(game) stub
    at = b.here()
    # [xor edx,edx; mov rcx,rbx; call [rax+VALID_OFFSET] (8)] | mov rcx,[rip+singleton] (7) |
    # mov rax,[rcx] (3) | call [rax+off] (6) | lea rax,check (7) | call session (5)
    pre = bytes.fromhex("33d2488bcbff50") + bytes([VALID_OFFSET]) if valid_call else b""
    at2 = at + len(pre)
    ai = b.func(pre + b.mov_rcx_rip(at2, singleton) + b"\x48\x8b\x01" + b.call_rax_off(SINK_OFFSET)
                + b.lea(at2 + 16, check) + b.call(at2 + 23, session) + b"\xc3")
    base_td, _base_vt = b.klass(".?AVCCommand@@", [s0, s1, s2])
    plan = [(f".?AV{n}@@", [base_td], paths) for n, paths in commands.items()]
    plan.append((".?AVCNotACommand@@", [], ("session",)))
    for name, bases, paths in plan:
        own = b.func(b"\x90\xc3")                       # this class's slot 0
        more = [extra_slots[name[4:-2]](b)] if name[4:-2] in extra_slots else []
        _td, vtable = b.klass(name, [own, s1, s2, *more], bases)
        at = b.here()
        ctor = b.func(b.lea(at, vtable) + b"\xc3")
        short = name[4:-2]
        if short == local_user:
            at = b.here()
            # mov rcx,[rip+game] (7) | call user_fn (5) | lea rdx,[rax+0x40] (4) | call ctor (5)
            b.func(b.mov_rcx_rip(at, game) + b.call(at + 7, user_fn) + b"\x48\x8d\x50\x40"
                   + b.call(at + 16, ctor if local_user_ctor else s1) + b"\xc3")
        for path in paths:
            at = b.here()
            pre = b""
            if short in sizes and short not in no_opnew:
                pre = b.mov_ecx(sizes[short]) + b.call(at + 5, opnew)
            b.func(pre + b.call(at + len(pre), ctor)
                   + b.call(at + len(pre) + 5, ai if path == "ai" else session) + b"\xc3")
    if also is not None:
        also(b)
    return b.image(timestamp)


def loader(data: bytes, base: int):
    """``read(address, size)`` over the image as the loader would map it at ``base``: sections at
    their rvas, and every vtable slot rebased."""
    img = cmdmap.read_image(data)
    size = max(va + rs for va, _vs, _ro, rs in img.sections.values())
    mem = bytearray(size)
    mem[:0x400] = data[:0x400]
    for va, _vs, ro, rs in img.sections.values():
        mem[va:va + rs] = data[ro:ro + rs]
    rva, _vs, _ro, rs = img.sections[".rdata"]
    for o in range(rva, rva + rs - 7, 8):
        q = struct.unpack_from("<Q", mem, o)[0]
        if img.base <= q < img.base + size:
            struct.pack_into("<Q", mem, o, q - img.base + base)

    def read(address: int, n: int) -> bytes:
        return bytes(mem[address - base:address - base + n])

    read.mem = mem
    read.base = base
    return read
