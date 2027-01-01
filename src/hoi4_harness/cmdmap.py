"""Map hoi4.exe's player commands, read-only (docs/llm-control-design.md, #474).

Every order a player gives in the UI, and every order the game's own AI gives for a country, is a
``CCommand`` object handed to the session. This module reads the executable as a file and finds,
from MSVC run-time type information and nothing else:

* every class that derives from ``CCommand``, with its vtable and the functions that build one;
* the two functions commands are posted through: the session's (``Dropped command: `` is its log
  text) and the AI's wrapper, which asserts
  ``PostingCountry.GetCountry().GetAI()->IsCommandsAllowed()`` and then calls the session's;
* which classes the game's AI posts and which only the UI does.

Standard library only. Nothing is written, nothing is executed, no process is opened.
"""

from __future__ import annotations

import bisect
import re
import struct
from dataclasses import dataclass, field

AI_POST_ASSERT = b"PostingCountry.GetCountry().GetAI()->IsCommandsAllowed()"
SESSION_POST_LOG = b"Dropped command: "
BASE_CLASS = ".?AVCCommand@@"
#: How far back from a post call the constructor call is looked for, in bytes of the same function.
LOOKBACK = 800
_LEA = re.compile(rb"[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d]")
_NAME = re.compile(rb"\.\?AV[A-Za-z0-9_@?$]{1,200}@@\x00")


class NotAnImage(ValueError):
    """The bytes are not a 64-bit PE image with the sections this needs."""


@dataclass
class Image:
    data: bytes
    base: int
    timestamp: int
    sections: dict[str, tuple[int, int, int, int]]      # name -> (rva, vsize, file offset, raw size)
    funcs: list[tuple[int, int]] = field(default_factory=list)
    _starts: list[int] = field(default_factory=list)

    def off(self, rva: int) -> int | None:
        for va, _vs, ro, rs in self.sections.values():
            if va <= rva < va + rs:
                return rva - va + ro
        return None

    def rva(self, off: int) -> int | None:
        for va, _vs, ro, rs in self.sections.values():
            if ro <= off < ro + rs:
                return off - ro + va
        return None

    def func_of(self, rva: int) -> tuple[int, int] | None:
        i = bisect.bisect_right(self._starts, rva) - 1
        if i >= 0 and self.funcs[i][0] <= rva < self.funcs[i][1]:
            return self.funcs[i]
        return None

    def is_func(self, rva: int) -> bool:
        i = bisect.bisect_left(self._starts, rva)
        return i < len(self._starts) and self._starts[i] == rva

    def in_text(self, rva: int) -> bool:
        va, vs, _ro, _rs = self.sections[".text"]
        return va <= rva < va + vs


def read_image(data: bytes) -> Image:
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise NotAnImage("no MZ header")
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0" or struct.unpack_from("<H", data, pe + 24)[0] != 0x20B:
        raise NotAnImage("not a PE32+ image")
    nsec = struct.unpack_from("<H", data, pe + 6)[0]
    timestamp = struct.unpack_from("<I", data, pe + 8)[0]
    optsz = struct.unpack_from("<H", data, pe + 20)[0]
    base = struct.unpack_from("<Q", data, pe + 24 + 24)[0]
    sections = {}
    o = pe + 24 + optsz
    for _ in range(nsec):
        name = bytes(data[o:o + 8]).rstrip(b"\0").decode("latin-1")
        vs, va, rs, ro = struct.unpack_from("<IIII", data, o + 8)
        sections[name] = (va, vs, ro, rs)
        o += 40
    for need in (".text", ".rdata", ".pdata"):
        if need not in sections:
            raise NotAnImage(f"no {need} section")
    img = Image(data=data, base=base, timestamp=timestamp, sections=sections)
    _va, pvs, pro, prs = sections[".pdata"]
    n = min(pvs, prs)
    for i in range(0, n - n % 12, 12):
        b, e, _u = struct.unpack_from("<III", data, pro + i)
        if b and e > b:
            img.funcs.append((b, e))
    img.funcs.sort()
    img._starts = [b for b, _e in img.funcs]
    return img


def _type_descriptors(img: Image) -> dict[int, str]:
    out = {}
    for m in _NAME.finditer(img.data):
        r = img.rva(m.start())
        if r is not None:
            out[r - 0x10] = m.group(0)[:-1].decode("latin-1")
    return out


def _locators(img: Image, tds: dict[int, str]) -> dict[int, list[tuple[int, int, int]]]:
    """type descriptor rva -> [(locator rva, offset in object, class hierarchy rva)]. A locator is
    recognised by its signature (1) and by pointing at itself, so no symbol is needed."""
    va, _vs, ro, rs = img.sections[".rdata"]
    rd = img.data[ro:ro + rs]
    out: dict[int, list[tuple[int, int, int]]] = {}
    for m in re.finditer(rb"\x01\x00\x00\x00", rd):
        i = m.start()
        if i % 4 or i + 24 > len(rd):
            continue
        _sig, off, _cd, ptd, pcd, pself = struct.unpack_from("<IIIiii", rd, i)
        if pself == va + i and ptd in tds:
            out.setdefault(ptd, []).append((va + i, off, pcd))
    return out


def _bases(img: Image, tds: dict[int, str], pcd: int) -> list[str]:
    o = img.off(pcd)
    if o is None:
        return []
    _sig, _attr, n, parr = struct.unpack_from("<IIIi", img.data, o)
    ao = img.off(parr)
    if ao is None or n > 64:
        return []
    out = []
    for k in range(n):
        bo = img.off(struct.unpack_from("<i", img.data, ao + 4 * k)[0])
        if bo is not None:
            out.append(tds.get(struct.unpack_from("<i", img.data, bo)[0], "?"))
    return out


def _vtables(img: Image, locs: dict[int, list[tuple[int, int, int]]]) -> dict[int, int]:
    """type descriptor rva -> rva of its primary vtable (the one for offset 0)."""
    primary = {loc: td for td, ls in locs.items() for loc, off, _pcd in ls if off == 0}
    va, _vs, ro, rs = img.sections[".rdata"]
    rd = img.data[ro:ro + rs]
    out = {}
    for i in range(0, len(rd) - 15, 8):
        td = primary.get(struct.unpack_from("<Q", rd, i)[0] - img.base)
        if td is not None:
            out[td] = va + i + 8
    return out


def _slots(img: Image, vtable: int, limit: int = 64) -> list[int]:
    out = []
    o = img.off(vtable)
    while o is not None and len(out) < limit and o + 8 <= len(img.data):
        r = struct.unpack_from("<Q", img.data, o)[0] - img.base
        if not img.in_text(r):
            break
        out.append(r)
        o += 8
    return out


def _string_rva(img: Image, text: bytes) -> int | None:
    i = img.data.find(text + b"\0")
    return None if i < 0 else img.rva(i)


def command_map(data: bytes) -> dict:
    """The map, as plain data. Raises NotAnImage for bytes that are not a 64-bit PE image."""
    img = read_image(data)
    tds = _type_descriptors(img)
    locs = _locators(img, tds)
    vts = _vtables(img, locs)
    commands = {}                                   # class name -> vtable rva
    for td, ls in locs.items():
        if td in vts and BASE_CLASS in _bases(img, tds, ls[0][2])[1:]:
            commands[tds[td]] = vts[td]
    by_vtable = {v: n for n, v in commands.items()}
    slots = {n: _slots(img, v) for n, v in commands.items()}
    base_vt = next((vts[td] for td, n in tds.items() if n == BASE_CLASS and td in vts), None)
    base_slots = _slots(img, base_vt) if base_vt is not None else []

    tva, tvs, tro, trs = img.sections[".text"]
    text = img.data[tro:tro + min(tvs, trs)]
    want = {s: k for k, s in (("ai", _string_rva(img, AI_POST_ASSERT)),
                              ("session", _string_rva(img, SESSION_POST_LOG))) if s is not None}
    builders: dict[str, set[int]] = {n: set() for n in commands}
    post: dict[str, set[int]] = {"session": set(), "ai": set()}
    for m in _LEA.finditer(text):
        i = m.start()
        if i + 7 > len(text):
            break
        target = tva + i + 7 + struct.unpack_from("<i", text, i + 3)[0]
        name = by_vtable.get(target)
        fn = img.func_of(tva + i) if (name or target in want) else None
        if fn is None:
            continue
        if name and fn[0] not in slots[name]:
            builders[name].add(fn[0])
        elif target in want:
            post[want[target]].add(fn[0])

    ctor = {b: n for n, bs in builders.items() for b in bs}
    calls: dict[int, list[tuple[int, int]]] = {}    # function start -> [(call rva, target)]
    by_post = {rva: k for k, rvas in post.items() for rva in rvas}
    # A wrapper that only forwards to the session's function is counted with what it wraps.
    interesting = set(ctor) | set(by_post)
    for m in re.finditer(rb"\xe8", text):
        i = m.start()
        if i + 5 > len(text):
            break
        target = tva + i + 5 + struct.unpack_from("<i", text, i + 1)[0]
        if target in interesting:
            fn = img.func_of(tva + i)
            if fn is not None:
                calls.setdefault(fn[0], []).append((tva + i, target))
    posted: dict[str, set[str]] = {n: set() for n in commands}
    for sites in calls.values():
        last = None                                 # (rva, class) of the newest constructor call
        for rva, target in sorted(sites):
            if target in ctor:
                last = (rva, ctor[target])
            elif target in by_post and last and rva - last[0] <= LOOKBACK:
                posted[last[1]].add(by_post[target])

    def describe(rva: int | None) -> dict | None:
        fn = img.func_of(rva) if rva is not None else None
        if fn is None:
            return None
        o = img.off(fn[0])
        return {"rva": fn[0], "end": fn[1], "prologue": bytes(img.data[o:o + 24]).hex()}

    classes = {}
    for name in sorted(commands):
        mine = slots[name]
        classes[plain(name)] = {
            "vtable": commands[name],
            "slots": len(mine),
            "overrides": [k for k, s in enumerate(mine) if k >= len(base_slots) or s != base_slots[k]],
            "builders": sorted(builders[name]),
            "posted_by": sorted(posted[name]),
        }
    return {
        "image": {"size": len(data), "timestamp": img.timestamp, "base": img.base},
        "post": {k: [describe(r) for r in sorted(v)] for k, v in post.items()},
        "base_vtable": base_vt,
        "classes": classes,
    }


def plain(rtti_name: str) -> str:
    """``.?AVCMoveCommand@@`` -> ``CMoveCommand``; ``.?AVCCancelRaidCommand@NNet@NRaids@@`` ->
    ``NRaids::NNet::CCancelRaidCommand``."""
    parts = rtti_name[4:-2].split("@")
    return "::".join(reversed([p for p in parts if p]))


# --- how a command is built and posted, for the command DLL (#479) --------------------------------
#
# The generic post function the game uses for an AI country takes a command object in rcx, checks the
# command's own gate (a virtual call), resolves the command sink from a global singleton
# (``mov rcx, [rip+d]; mov rax, [rcx]; call [rax+off]``) and tail-calls the session post function.
# These byte forms are all the decoder below needs; it does not disassemble.

_MOV_RCX_RIP = bytes.fromhex("488b0d")        # mov rcx, [rip+disp32]
_MOV_RAX_RCX = bytes.fromhex("488b01")        # mov rax, [rcx]
_CALL_RAX_OFF = bytes.fromhex("ff90")         # call qword ptr [rax+disp32]
_MOV_ECX_IMM = 0xB9                           # mov ecx, imm32  (operator new's byte count)
#: xor edx, edx; mov rcx, rbx; call [rax+disp8] - the command's own validity check, which the AI
#: wrapper asks before posting (a command that says no is destroyed, not posted).
_VALID_CALL = bytes.fromhex("33d2488bcbff50")


def _find_generic_post(img: Image, ai_funcs: list[int], session_post: int | None) -> dict | None:
    """The AI post function whose body loads a singleton and tail-calls ``session_post``. Returns the
    function, the singleton's data RVA, the sink vtable offset the call uses, and the vtable offset of
    the command's own validity check it calls first (``None`` when that call is not found)."""
    tva, tvs, tro, trs = img.sections[".text"]
    for start in ai_funcs:
        fn = img.func_of(start)
        if fn is None:
            continue
        b, e = fn
        body = img.data[img.off(b):img.off(b) + (e - b)]
        i = body.find(_MOV_RCX_RIP)
        while i != -1:
            disp = struct.unpack_from("<i", body, i + 3)[0]
            singleton = b + i + 7 + disp
            tail = body[i + 7:i + 7 + 16]
            if (tail.startswith(_MOV_RAX_RCX) and tail[3:5] == _CALL_RAX_OFF):
                off = struct.unpack_from("<i", tail, 5)[0]
                for j in range(i, len(body) - 5):
                    if body[j] == 0xE8:
                        target = b + j + 5 + struct.unpack_from("<i", body, j + 5 - 4)[0]
                        if target == session_post:
                            v = body.find(_VALID_CALL)
                            return {"rva": b, "end": e,
                                    "prologue": bytes(img.data[img.off(b):img.off(b) + 24]).hex(),
                                    "singleton_rva": singleton, "sink_vtable_offset": off,
                                    "valid_vtable_offset": body[v + 7] if v != -1 else None}
            i = body.find(_MOV_RCX_RIP, i + 1)
    return None


def _operator_new(img: Image, builders: dict[str, set[int]], text: bytes, tva: int) -> int | None:
    """The allocator every command is built with: the function most often called right after a
    ``mov ecx, imm32`` and right before a command constructor."""
    ctors = {b for bs in builders.values() for b in bs}
    tally: dict[int, int] = {}
    for m in re.finditer(rb"\xe8", text):
        i = m.start()
        if i + 5 > len(text) or i < 5 or text[i - 5] != _MOV_ECX_IMM:
            continue
        target = tva + i + 5 + struct.unpack_from("<i", text, i + 1)[0]
        nxt = text.find(b"\xe8", i + 5, i + 160)
        if nxt != -1:
            after = tva + nxt + 5 + struct.unpack_from("<i", text, nxt + 1)[0]
            if after in ctors:
                tally[target] = tally.get(target, 0) + 1
    return max(tally, key=tally.get) if tally else None


def _command_recipe(img: Image, ctor: int, opnew: int, text: bytes, tva: int) -> dict | None:
    """For a constructor, the object size the ``mov ecx, <size>; call operator_new`` before a call to
    it passes. ``None`` when no call site uses that idiom (the object is stack-built or inlined)."""
    for m in re.finditer(rb"\xe8", text):
        i = m.start()
        if i + 5 > len(text):
            break
        if tva + i + 5 + struct.unpack_from("<i", text, i + 1)[0] != ctor:
            continue
        fn = img.func_of(tva + i)
        lo = max(fn[0], tva + i - 160) if fn else tva + i - 160
        window = text[lo - tva:i]
        for k in range(len(window) - 10, -1, -1):
            if window[k] == _MOV_ECX_IMM and window[k + 5] == 0xE8:
                if tva + lo - tva + k + 5 + 5 + struct.unpack_from("<i", window, k + 6)[0] == opnew:
                    return {"ctor": ctor, "size": struct.unpack_from("<I", window, k + 1)[0]}
    return None


_LOCAL_USER = re.compile(rb"\x48\x8b\x0d(....)\xe8(....)\x48\x8d\x50\x40", re.S)


def _local_user(img: Image, text: bytes, tva: int, ctors: set[int]) -> dict | None:
    """How the UI reads the local user's name before it builds a command: ``mov rcx, [rip+game];
    call local_user; lea rdx, [rax+0x40]`` and, within 32 bytes, a call to a command constructor
    (rdx is the constructor's ``const std::string &`` sender). The most common (global, function)
    pair at such sites; ``None`` when there is none."""
    tally: dict[tuple[int, int], int] = {}
    for m in _LOCAL_USER.finditer(text):
        i = m.start()
        nxt = text.find(b"\xe8", i + 16, i + 48)
        if nxt == -1 or tva + nxt + 5 + struct.unpack_from("<i", text, nxt + 1)[0] not in ctors:
            continue
        g = tva + i + 7 + struct.unpack("<i", m.group(1))[0]
        f = tva + i + 12 + struct.unpack("<i", m.group(2))[0]
        tally[(g, f)] = tally.get((g, f), 0) + 1
    if not tally:
        return None
    (g, f), _n = max(tally.items(), key=lambda kv: kv[1])
    o = img.off(f)
    return {"game_global_rva": g, "rva": f, "prologue": bytes(img.data[o:o + 24]).hex()}


def post_recipe(data: bytes, commands: tuple[str, ...] = ()) -> dict:
    """What the command DLL bakes to build and post a command, from the file, read-only: the generic
    post function (with the command-sink singleton and its vtable offset), the session post function,
    operator new, the local user's name getter (``local_user``), and for each name in ``commands``
    its constructor and object size. Raises NotAnImage for non-PE bytes; a value that could not be
    found is ``None``."""
    img = read_image(data)
    full = command_map(data)
    session = full["post"]["session"][0]["rva"] if full["post"]["session"] else None
    generic = _find_generic_post(img, [row["rva"] for row in full["post"]["ai"]], session)

    tva, tvs, tro, trs = img.sections[".text"]
    text = img.data[tro:tro + min(tvs, trs)]
    builders = {name: set(full["classes"][name]["builders"]) for name in commands
                if name in full["classes"]}
    # operator new is a global fact; find it from every command's builders, not only the asked ones.
    all_builders = {n: set(c["builders"]) for n, c in full["classes"].items()}
    opnew = _operator_new(img, all_builders, text, tva) if all_builders else None
    recipes = {}
    for name in commands:
        rec = None
        for ctor in sorted(builders.get(name, ())):
            rec = _command_recipe(img, ctor, opnew, text, tva) if opnew else None
            if rec:
                break
        recipes[name] = rec
    ctors = {b for bs in all_builders.values() for b in bs}
    return {
        "image": full["image"],
        "local_user": _local_user(img, text, tva, ctors),
        "generic_post": generic,
        "session_post": full["post"]["session"][0] if full["post"]["session"] else None,
        "operator_new": opnew,
        "commands": recipes,
    }


#: ``cmp byte [rcx+d8], 0`` in the first bytes of CPauseGame's Execute: the "pause only" field.
_PAUSE_ONLY = re.compile(rb"\x80\x79(.)\x00", re.S)
#: ``mov rcx,[rip+d]; mov rax,[rcx]; call [rax+off]``: a virtual call on a global object.
_GLOBAL_VCALL = re.compile(rb"\x48\x8b\x0d(....)\x48\x8b\x01\xff\x90(....)", re.S)
#: ``mov edx,[reg+d8]; mov rcx,[rip+d]`` then, within 16 bytes, ``jmp rel32``: CSetGameSpeedCommand's
#: Execute handing its speed field to the game state's setter.
_SPEED_TAIL = re.compile(rb"\x8b[\x50-\x53\x55-\x57](.)\x48\x8b\x0d(....).{0,16}?\xe9(....)", re.S)
#: ``mov [rcx+d32], edx``: the setter storing the (clamped) speed.
_SPEED_STORE = re.compile(rb"\x89\x91(....)", re.S)
PAUSE_CLASS, SPEED_CLASS = "CPauseGame", "CSetGameSpeedCommand"


#: How many bytes of a vtable function are searched. The unwind table may list one function as
#: several ranges (the real CSetGameSpeedCommand Execute is two), so its first range is not enough.
_SLOT_WINDOW = 0x180


def _class_funcs(img: Image, cls: dict) -> list[tuple[int, bytes]]:
    """The (start, first bytes) of each distinct function in a command class's vtable."""
    out, seen = [], set()
    tva, tvs, _tro, trs = img.sections[".text"]
    for rva in _slots(img, cls["vtable"], cls["slots"]):
        fn = img.func_of(rva)
        if fn is None or fn[0] in seen:
            continue
        seen.add(fn[0])
        o = img.off(fn[0])
        n = min(max(fn[1] - fn[0], _SLOT_WINDOW), tva + min(tvs, trs) - fn[0])
        out.append((fn[0], img.data[o:o + n]))
    return out


def clock_recipe(data: bytes) -> dict:
    """How the game's clock is read, from the file, read-only (#481). Two facts the DLL bakes so an
    ack can say whether the game is paused and at which speed, both things the person's screen shows:

    * ``pause``: CPauseGame's Execute tests its own "pause only" byte and then asks a global object
      whether the game is paused (``mov rcx,[rip+g]; mov rax,[rcx]; call [rax+off]``). Returned: the
      Execute function, the global's RVA, the getter's vtable offset and the field's offset.
    * ``speed``: CSetGameSpeedCommand's Execute loads its speed field and the game-state global and
      jumps to a setter whose first store is ``mov [rcx+off], edx``. Returned: the Execute function,
      the setter, the global's RVA, the offset the speed is kept at and the command's field offset.

    Each is ``None`` when its shape is not found, so nothing wrong is baked."""
    img = read_image(data)
    classes = command_map(data)["classes"]
    out: dict = {"image": {"timestamp": img.timestamp}, "pause": None, "speed": None}

    def describe(rva: int) -> str:
        o = img.off(rva)
        return bytes(img.data[o:o + 24]).hex()

    for start, body in _class_funcs(img, classes[PAUSE_CLASS]) if PAUSE_CLASS in classes else ():
        only = _PAUSE_ONLY.search(body, 0, 16)
        call = _GLOBAL_VCALL.search(body, only.end()) if only else None
        if call is None:
            continue
        i = call.start()
        out["pause"] = {"exec_rva": start, "prologue": describe(start),
                        "singleton_rva": start + i + 7 + struct.unpack("<i", call.group(1))[0],
                        "paused_vtable_offset": struct.unpack("<i", call.group(2))[0],
                        "pause_only_field": only.group(1)[0]}
        break
    for start, body in _class_funcs(img, classes[SPEED_CLASS]) if SPEED_CLASS in classes else ():
        for m in _SPEED_TAIL.finditer(body):
            setter = start + m.end() + struct.unpack("<i", m.group(3))[0]
            fn = img.func_of(setter)
            if fn is None or fn[0] != setter:
                continue
            o = img.off(setter)
            store = _SPEED_STORE.search(img.data[o:o + 0x40])
            if store is None:
                continue
            out["speed"] = {"exec_rva": start, "setter_rva": setter, "prologue": describe(setter),
                            "global_rva": start + m.start(2) + 4 + struct.unpack("<i", m.group(2))[0],
                            "speed_offset": struct.unpack("<i", store.group(1))[0],
                            "field": m.group(1)[0]}
            break
        if out["speed"]:
            break
    return out


#: The engine's validity wrapper (#542): ``call save; nop; mov rax,[rdi]; mov rdx,rbx; mov rcx,rdi;
#: call [rax+slot]; movzx ebx,al; lea rcx,[rsp+d8]; call restore``. ``save`` keeps the "class tests
#: off" byte in a local and writes 0, ``restore`` puts it back, so a typed handle test inside the
#: command's validity check casts to its class instead of only testing that the handle resolves.
_WRAPPER = re.compile(rb"\xe8(....)\x90\x48\x8b\x07\x48\x8b\xd3\x48\x8b\xcf\xff\x50(.)"
                      rb"\x0f\xb6\xd8\x48\x8d\x4c\x24.\xe8(....)", re.S)
#: ``movzx eax, byte [rip+g]; mov [rcx], al; mov rax, rcx; mov byte [rip+g], 0; ret``
_BYTE_SAVE = re.compile(rb"\x0f\xb6\x05(....)\x88\x01\x48\x8b\xc1\xc6\x05(....)\x00\xc3", re.S)
#: ``movzx eax, byte [rcx]; mov [rip+g], al; ret``
_BYTE_RESTORE = re.compile(rb"\x0f\xb6\x01\x88\x05(....)\xc3", re.S)
#: ``call f; test al, al; jne``: how an assertion asks its condition.
_ASSERT_CALL = re.compile(rb"\xe8(....)\x84\xc0\x75", re.S)
#: ``sub rsp,0x28; lea rcx,[rip+d]; call g; movzx eax, byte [rax+d8]; add rsp,0x28; ret``: a
#: thread-local flag read through its accessor.
_TLS_FLAG = re.compile(rb"\x48\x83\xec\x28\x48\x8d\x0d....\xe8....\x0f\xb6\x40.\x48\x83\xc4\x28\xc3", re.S)
MAIN_THREAD_ASSERT = b"ThreadIsMainThread()"


def _main_thread_predicate(img: Image, text: bytes, tva: int) -> int | None:
    """The engine's "is this the main thread" function: the one its ``ThreadIsMainThread()``
    assertions call (``call f; test al, al; jne`` within 64 bytes before the text is loaded) and
    whose body reads one thread-local flag. The most common such target; None when there is none."""
    texts = set()
    pos = img.data.find(MAIN_THREAD_ASSERT)
    while pos != -1:
        rva = img.rva(pos)
        # the whole string, or the start of a longer condition (`ThreadIsMainThread() && "..."`)
        if rva is not None and (pos == 0 or img.data[pos - 1] == 0):
            texts.add(rva)
        pos = img.data.find(MAIN_THREAD_ASSERT, pos + 1)
    tally: dict[int, int] = {}
    for m in _LEA.finditer(text):
        i = m.end()
        if i + 4 > len(text) or tva + i + 4 + struct.unpack_from("<i", text, i)[0] not in texts:
            continue
        calls = list(_ASSERT_CALL.finditer(text, max(0, m.start() - 64), m.start()))
        if calls:
            c = calls[-1]
            target = tva + c.start() + 5 + struct.unpack("<i", c.group(1))[0]
            tally[target] = tally.get(target, 0) + 1
    for target, _n in sorted(tally.items(), key=lambda kv: -kv[1]):
        o = img.off(target)
        if o is not None and img.is_func(target) and _TLS_FLAG.match(img.data, o):
            return target
    return None


def validity_guard(data: bytes) -> dict | None:
    """The engine's own way to ask a command whether it is valid, from the file, read-only (#542).

    A command's typed handle tests (is this handle a theatre, a unit, an army) read one global byte.
    At 1, its value at rest, they only test that the handle resolves; at 0 they cast the object to
    the class. The engine validates a command it is about to execute through a wrapper that writes
    0 around the call of the validity slot and restores the byte after. Returned: the wrapper
    (``rva``, ``prologue``), the slot it calls (``valid_vtable_offset``), the byte (``byte_rva``
    and ``byte_at_rest``, its value in the file), and the engine's main-thread predicate
    (``main_thread_rva``, ``main_thread_prologue``), which the DLL asks before it takes the wrapper:
    the byte is a plain global, and the engine callers of the wrapper whose owner was found are
    on the main thread (docs/unit-commands.md).

    None unless all of it is found and agrees: exactly one function of the wrapper's shape, its
    save and restore callees of theirs and naming one byte, that byte 1 in the file, the slot the
    one the AI's post wrapper calls, and the predicate. The DLL then keeps the raw slot call."""
    img = read_image(data)
    tva, tvs, tro, trs = img.sections[".text"]
    text = img.data[tro:tro + min(tvs, trs)]
    found = []
    for m in _WRAPPER.finditer(text):
        at = tva + m.start()
        fn = img.func_of(at)
        save = at + 5 + struct.unpack("<i", m.group(1))[0]
        restore = tva + m.end() + struct.unpack("<i", m.group(3))[0]
        so, ro = img.off(save), img.off(restore)
        if fn is None or so is None or ro is None:
            continue
        s, r = _BYTE_SAVE.match(img.data, so), _BYTE_RESTORE.match(img.data, ro)
        if s is None or r is None:
            continue
        read = save + 7 + struct.unpack("<i", s.group(1))[0]
        clear = save + 19 + struct.unpack("<i", s.group(2))[0]
        back = restore + 9 + struct.unpack("<i", r.group(1))[0]
        if read == clear == back:
            found.append((fn[0], m.group(2)[0], read))
    if len(set(found)) != 1:
        return None
    rva, slot, byte = found[0]
    full = command_map(data)
    session = full["post"]["session"][0]["rva"] if full["post"]["session"] else None
    generic = _find_generic_post(img, [row["rva"] for row in full["post"]["ai"]], session)
    bo = img.off(byte)
    main = _main_thread_predicate(img, text, tva)
    if generic is None or generic.get("valid_vtable_offset") != slot or bo is None \
            or img.data[bo] != 1 or main is None:
        return None
    return {"rva": rva, "prologue": bytes(img.data[img.off(rva):img.off(rva) + 24]).hex(),
            "valid_vtable_offset": slot, "byte_rva": byte, "byte_at_rest": img.data[bo],
            "main_thread_rva": main,
            "main_thread_prologue": bytes(img.data[img.off(main):img.off(main) + 24]).hex()}


#: The game's command runner asks the wrapper with a string for the reason (#1302): it makes an
#: empty MSVC std::string on its stack (capacity 15 at +0x18, the first byte 0), passes its
#: address in rdx, and frees it with the sized operator delete (capacity + 1 bytes; from 0x1000
#: the block's start is the pointer before the text and the size 0x27 more).
_REASON_MAKE = re.compile(rb"\x48\xc7\x44\x24(.)\x0f\x00\x00\x00.{0,12}?\x48\x8d\x54\x24(.)"
                          rb".{0,8}?\xe8(....)", re.S)
_REASON_FREE = re.compile(rb"\x48\x8b\x4c\x24(.)\x48\x8b\xc1\x48\x81\xfa\x00\x10\x00\x00"
                          rb"\x72(.)\x48\x83\xc2\x27\x48\x8b\x49\xf8", re.S)


def reason_string(data: bytes, wrapper: int | None = None) -> dict | None:
    """How the game asks a command for its reason, from the file, read-only (#1302): the one
    caller of the validity wrapper that passes a string (``site``, 0x22d0f1a in 1.20.2.1) and the
    sized operator delete it frees the string with (``delete_rva``, ``delete_prologue``). None
    unless exactly one call site makes the string, passes it and frees it with one function."""
    img = read_image(data)
    tva, tvs, tro, trs = img.sections[".text"]
    text = img.data[tro:tro + min(tvs, trs)]
    if wrapper is None:
        found = validity_guard(data)
        if found is None:
            return None
        wrapper = found["rva"]
    hits = []
    for m in _REASON_MAKE.finditer(text):
        call = tva + m.end(3) - 5
        if call + 5 + struct.unpack("<i", m.group(3))[0] != wrapper:
            continue
        cap, at = m.group(1)[0], m.group(2)[0]
        if cap != at + 0x18:
            continue
        free = _REASON_FREE.search(text, m.end(), m.end() + 0x200)
        if free is None or free.group(1)[0] != at:
            continue
        jb = tva + free.start(2) + 1 + free.group(2)[0]
        jo = img.off(jb)
        if jo is None or img.data[jo] != 0xE8:
            continue
        delete = jb + 5 + struct.unpack("<i", img.data[jo + 1:jo + 5])[0]
        hits.append((call, delete))
    if len(hits) != 1:
        return None
    site, delete = hits[0]
    do = img.off(delete)
    if do is None:
        return None
    return {"site": site, "delete_rva": delete,
            "delete_prologue": bytes(img.data[do:do + 24]).hex()}


#: The object the command sink and the pause state are asked of is "the current idler": the
#: in-game one while a game is on screen, another class in the menus and on a loading screen.
INGAME_IDLER = ".?AVCInGameIdler@@"


def class_vtable(data: bytes, rtti_name: str) -> int | None:
    """The RVA of a class's primary vtable (the one an object's first pointer holds), by its RTTI
    name; None when the image has no such class."""
    img = read_image(data)
    tds = _type_descriptors(img)
    wanted = [td for td, name in tds.items() if name == rtti_name]
    if len(wanted) != 1:
        return None
    return _vtables(img, _locators(img, tds)).get(wanted[0])


def _factory_size(img: Image, rva: int, opnew: int) -> int | None:
    """The object size a zero-argument factory allocates: ``mov ecx, <size>; call operator_new``
    in its first bytes. ``None`` when ``rva`` is not such a function (a constructor)."""
    o = img.off(rva)
    if o is None:
        return None
    head = img.data[o:o + 24]
    for k in range(len(head) - 9):
        if head[k] == _MOV_ECX_IMM and head[k + 5] == 0xE8 \
                and rva + k + 10 + struct.unpack_from("<i", head, k + 6)[0] == opnew:
            return struct.unpack_from("<I", head, k + 1)[0]
    return None


#: ``mov edx, [reg+0x28]; mov rcx, [rip+game]; call lookup``: how the event command's validity
#: check asks the game for the pending record of the id it carries (#502).
_PENDING_ASK = re.compile(rb"\x8b[\x50-\x57]\x28\x48\x8b\x0d(....)\xe8(....)", re.S)
#: The lookup itself: ``mov rax, [rcx+array]; movsxd rcx, [rcx+count]; imul r8, rcx, stride``,
#: then (after the bounds) ``cmp [rax], edx``: the id is the record's first dword.
_PENDING_LOOKUP = re.compile(rb"\x48\x8b\x81(....)\x48\x63\x89(....)\x4c\x6b\xc1(.)", re.S)
#: How far into a validity check the lookup is searched for.
_CHECK_BYTES = 0x400
_LEA_ANY = re.compile(rb"[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d](....)", re.S)


def pending_event(data: bytes, vtable: int, valid_offset: int = 0x48) -> dict | None:
    """How the event command (its ``vtable``) finds the pending record of its id, read off its
    validity check: ``{"lookup_rva", "game_global_rva", "array_offset", "count_offset",
    "stride"}``. None when the check does not ask that way or the lookup is another shape."""
    img = read_image(data)
    slots = _slots(img, vtable)
    if valid_offset // 8 >= len(slots):
        return None
    start = slots[valid_offset // 8]
    tva, tvs, tro, trs = img.sections[".text"]
    text = img.data[tro:tro + min(tvs, trs)]
    found = set()
    # the check is several unwind chunks long: a fixed window from its start, not one chunk
    for m in _PENDING_ASK.finditer(text, start - tva, start - tva + _CHECK_BYTES):
        at = tva + m.start()
        game = at + 10 + struct.unpack("<i", m.group(1))[0]
        lookup = at + 15 + struct.unpack("<i", m.group(2))[0]
        found.add((lookup, game))
    if len(found) != 1:
        return None
    lookup, game = next(iter(found))
    o = img.off(lookup)
    head = img.data[o:o + 64] if o is not None else b""
    m = _PENDING_LOOKUP.match(head)
    if m is None or b"\x39\x10" not in head[m.end():]:
        return None
    return {"lookup_rva": lookup, "game_global_rva": game,
            "array_offset": struct.unpack("<I", m.group(1))[0],
            "count_offset": struct.unpack("<I", m.group(2))[0], "stride": m.group(3)[0]}


def _check_event(img: Image, data: bytes, name: str, lay: dict, cls: dict) -> list[str]:
    got = pending_event(data, cls["vtable"])
    if got is None:
        return [f"{name}: its validity check does not look a pending record up as the layout says"]
    out = []
    if got["lookup_rva"] != int(lay["lookup_rva"], 16):
        out.append(f"{name}: lookup_rva {lay['lookup_rva']} is not the lookup its check calls "
                   f"({got['lookup_rva']:#x})")
    if got["stride"] != int(lay["record"]["stride"], 16):
        out.append(f"{name}: a pending record is {got['stride']:#x} bytes, not "
                   f"{lay['record']['stride']}")
    return out


def _check_actions(img: Image, data: bytes, name: str, lay: dict, opnew: int | None) -> list[str]:
    """Each action of an ``action`` layout: its constructor writes that class's vtable, a call
    site allocates the layout's size for it, and that site passes the layout's ``when`` pointers
    and reads the date where the layout says."""
    tva, tvs, tro, trs = img.sections[".text"]
    text = img.data[tro:tro + min(tvs, trs)]
    tds = _type_descriptors(img)
    vts = _vtables(img, _locators(img, tds))
    by_name = {n: vts[td] for td, n in tds.items() if td in vts}
    when = [int(v, 16) for v in lay.get("when") or ()]
    date = struct.pack("<I", int(lay.get("date_offset", "0x0"), 16))
    out = []
    for action, made in sorted((lay.get("actions") or {}).items()):
        what = f"{name}: action {action}"
        vtable = by_name.get(f".?AV{made['class']}@@")
        ctor = int(made["ctor_rva"], 16)
        fn = img.func_of(ctor)
        if vtable is None:
            out.append(f"{what}: no class {made['class']} in the image")
            continue
        if fn is None or fn[0] != ctor:
            out.append(f"{what}: ctor_rva {ctor:#x} is not a function")
            continue
        leas = {tva + m.start() + 7 + struct.unpack("<i", m.group(1))[0]
                for m in _LEA_ANY.finditer(text, fn[0] - tva, fn[1] - tva)}
        if vtable not in leas:
            out.append(f"{what}: ctor_rva {ctor:#x} does not build a {made['class']}")
            continue
        sizes, passed = set(), False
        ident = struct.pack("<I", int(made["id"], 16)) if "id" in made else None
        named = ident is None
        for m in re.finditer(rb"\xe8", text):
            i = m.start()
            if i + 5 > len(text) or tva + i + 5 + struct.unpack_from("<i", text, i + 1)[0] != ctor:
                continue
            site = img.func_of(tva + i)
            lo = max(site[0], tva + i - 160) if site else tva + i - 160
            window = text[lo - tva:i]
            for k in range(len(window) - 10, -1, -1):
                if window[k] == _MOV_ECX_IMM and window[k + 5] == 0xE8 and opnew is not None \
                        and lo + k + 10 + struct.unpack_from("<i", window, k + 6)[0] == opnew:
                    sizes.add(struct.unpack_from("<I", window, k + 1)[0])
                    break
            # the two ``when`` pointers may be loaded into registers earlier in the function
            body = text[site[0] - tva:i] if site else window
            seen = {site[0] + n.start() + 7 + struct.unpack("<i", n.group(1))[0]
                    for n in _LEA_ANY.finditer(body)} if site else set()
            passed = passed or (set(when) <= seen and date in window)
            # the fifth argument: mov dword ptr [rsp + 0x20], id
            named = named or b"\xc7\x44\x24\x20" + ident in window
        if not sizes:
            # built on the stack by its callers (#1246, #1287): the class's own copy (operator
            # new, then the vtable) says the size
            alloc = b"\xb9" + struct.pack("<I", int(made["size"])) + b"\xe8"
            for m in re.finditer(re.escape(alloc), text):
                i = m.end()
                if tva + i + 4 + struct.unpack_from("<i", text, i)[0] != opnew:
                    continue
                if any(tva + n.start() + 7 + struct.unpack("<i", n.group(1))[0] == vtable
                       for n in _LEA_ANY.finditer(text, i, i + 64)):
                    sizes.add(int(made["size"]))
                    break
        if int(made["size"]) not in sizes:
            out.append(f"{what}: size {made['size']} is not what a call site allocates "
                       f"({', '.join(str(n) for n in sorted(sizes)) or 'none found'})")
        if not passed:
            out.append(f"{what}: no call site passes the layout's when pointers and date offset")
        if not named:
            out.append(f"{what}: no call site passes the id {made['id']}")
    return out


def _leaf_builds(img: Image, rva: int, vtable: int, limit: int = 0x80) -> bool:
    """Whether ``rva`` starts a leaf constructor of the class with ``vtable``: a function with no
    unwind entry (so the command map cannot name it), after int3 padding, that loads the vtable
    before the ``ret`` that ends it (#725: the focus and doctrine constructors are such leaves)."""
    if img.func_of(rva) is not None or not img.in_text(rva):
        return False
    at = img.off(rva)
    if at is None or at == 0 or img.data[at - 1] != 0xCC:
        return False
    body = img.data[at:at + limit]
    end = body.find(b"\xc3\xcc")
    body = body[:end] if end >= 0 else body
    for m in _LEA.finditer(body):
        if m.start() + 7 <= len(body):
            disp = struct.unpack_from("<i", body, m.start() + 3)[0]
            if rva + m.start() + 7 + disp == vtable:
                return True
    return False


def check_layouts(data: bytes, layouts: dict) -> list[str]:
    """What in ``layouts`` (``cmd_layouts.json``) no longer matches the image ``data``, in words;
    empty when all of it does. Per command: the class exists, ``ctor_rva`` and ``factory_rva`` are
    functions that build that class, and ``size`` is what the class's factory allocates. A
    ``pending_event`` layout's lookup is the one the class's validity check calls, with the
    record size it steps by; an ``action`` layout's actions are built by their constructors at
    the sizes given, with the ``when`` the layout passes (#502). Read-only, and it says nothing
    about the argument layouts, which only a post in the rig can confirm."""
    img = read_image(data)
    out: list[str] = []
    want = (layouts.get("image") or {}).get("pe_timestamp")
    if want != img.timestamp:
        return [f"the layouts are for PE timestamp {want}, the image has {img.timestamp}"]
    full = command_map(data)
    tva, tvs, tro, trs = img.sections[".text"]
    text = img.data[tro:tro + min(tvs, trs)]
    opnew = _operator_new(img, {n: set(c["builders"]) for n, c in full["classes"].items()}, text, tva)
    for name, lay in sorted((layouts.get("commands") or {}).items()):
        cls = full["classes"].get(lay.get("class", name))
        if cls is None:
            out.append(f"{name}: no such command class in the image")
            continue
        builders = set(cls["builders"])
        if "ctor_rva" in lay and _leaf_builds(img, int(lay["ctor_rva"], 16), cls["vtable"]):
            builders.add(int(lay["ctor_rva"], 16))
        if "factory_rva" in lay and _calls_builder(img, int(lay["factory_rva"], 16), builders):
            builders.add(int(lay["factory_rva"], 16))
        sizes = {b: _factory_size(img, b, opnew) for b in builders} if opnew is not None else {}
        factories = {b: n for b, n in sizes.items() if n is not None}
        for key in ("ctor_rva", "factory_rva"):
            if key not in lay:
                continue
            rva = int(lay[key], 16)
            if rva not in builders:
                out.append(f"{name}: {key} {rva:#x} does not build the class "
                           f"(builders: {', '.join(hex(b) for b in sorted(builders))})")
            elif (key == "factory_rva") != (rva in factories):
                out.append(f"{name}: {key} {rva:#x} is {'not ' if key == 'factory_rva' else ''}"
                           "a zero-argument factory")
        if factories and int(lay.get("size", -1)) not in set(factories.values()):
            out.append(f"{name}: size {lay.get('size')} is not what its factory allocates "
                       f"({', '.join(str(n) for n in sorted(set(factories.values())))})")
        if lay.get("mode") == "pending_event":
            out += _check_event(img, data, name, lay, cls)
        elif lay.get("mode") == "action":
            out += _check_actions(img, data, name, lay, opnew)
        elif lay.get("mode") == "raid":
            out += _check_raid(img, name, lay, cls, text, tva)
        elif lay.get("mode") == "template":
            out += _check_template(img, name, lay, cls, text, tva)
        for obj in lay.get("objects") or () if lay.get("mode") == "factory" else ():
            out += _check_object(img, name, obj, cls, text, tva)
        if lay.get("resolve_slot"):        # #1447; CCreateRaidCommand's "resolve" is another thing
            out += _check_resolve(img, name, lay["resolve_slot"], cls)
    for what, mod in sorted((layouts.get("ai_modules") or {}).items()):
        out += _check_modules(img, data, what, mod)
    if layouts.get("ai_filter"):
        out += _check_filter(img, data, layouts["ai_filter"])
    return out


def _check_filter(img: Image, data: bytes, f: dict) -> list[str]:
    """The ``ai_filter`` (#1275): the AI post's call site has its bytes, and each class has the
    vtable given, its slot 9 the check given, and the check the first bytes given. Its direct
    checks (#1490): each site has its bytes, is a call to its command's check whose answer is
    tested right after, and the call that follows is to the command's execute (slot 10)."""
    out = []
    site = int(f["post_site_rva"], 16)
    o = img.off(site)
    if o is None or data[o:o + 5] != bytes.fromhex(f["post_site_sig"]):
        out.append(f"ai_filter: the AI post's call site {site:#x} is not {f['post_site_sig']}")
    # one pass over the image's classes for all of them (class_vtable reads it anew per class)
    tds = _type_descriptors(img)
    vtables = _vtables(img, _locators(img, tds))
    named: dict[str, list[int]] = {}
    for td, rtti in tds.items():
        named.setdefault(rtti, []).append(td)

    def vtable_of(name: str) -> int | None:
        got = named.get(f".?AV{name}@@", [])
        return vtables.get(got[0]) if len(got) == 1 else None

    classes = dict(f["classes"])
    if (q := f.get("requests")) is not None:                                    # #1294
        classes[q["command"]] = q
        o = img.off(int(q["find_rva"], 16))
        if o is None or data[o:o + 8] != bytes.fromhex(q["find_sig"]):
            out.append(f"ai_filter requests: {q['find_rva']} does not start {q['find_sig']}")
    for name, k in sorted(classes.items()):
        vt = vtable_of(name)
        if vt != int(k["vtable_rva"], 16):
            out.append(f"ai_filter {name}: vtable {k['vtable_rva']} is not the class's "
                       f"({vt if vt is None else hex(vt)})")
            continue
        got = _slots(img, vt)
        check = int(k["check_rva"], 16)
        if len(got) <= 9 or got[9] != check:
            out.append(f"ai_filter {name}: slot 9 is not {k['check_rva']}")
            continue
        o = img.off(check)
        if o is None or data[o:o + 8] != bytes.fromhex(k["check_sig"]):
            out.append(f"ai_filter {name}: {k['check_rva']} does not start {k['check_sig']}")
    for site, s in sorted((f.get("direct") or {}).get("sites", {}).items()):
        k = f["classes"].get(s["command"])
        if k is None or k["units"] not in ("array", "one"):
            out.append(f"ai_filter direct {site}: {s['command']} is not a class read by its units")
            continue
        at, execute = int(site, 16), int(s["execute_site_rva"], 16)
        o, eo = img.off(at), img.off(execute)
        code = data[o:o + 8] if o is not None else b""
        if len(code) != 8 or code != bytes.fromhex(s["site_sig"]):
            out.append(f"ai_filter direct {site}: the call site is not {s['site_sig']}")
            continue
        if code[0] != 0xE8 or at + 5 + struct.unpack_from("<i", code, 1)[0] != int(k["check_rva"], 16):
            out.append(f"ai_filter direct {site}: it does not call {s['command']}'s check "
                       f"{k['check_rva']}")
        elif code[5:7] != b"\x84\xc0" or code[7] not in (0x74, 0x0F):
            out.append(f"ai_filter direct {site}: the answer is not tested right after the call")
        slots = _slots(img, int(k["vtable_rva"], 16))
        after = data[eo:eo + 5] if eo is not None else b""
        if (len(after) != 5 or after[0] != 0xE8 or len(slots) <= 10 or not at < execute <= at + 0x20
                or execute + 5 + struct.unpack_from("<i", after, 1)[0] != slots[10]):
            out.append(f"ai_filter direct {site}: {s['execute_site_rva']} is not the call of "
                       f"{s['command']}'s execute")
    return out


def _calls_builder(img: Image, rva: int, builders: set[int], limit: int = 0x30) -> bool:
    """Whether ``rva`` is a factory that leaves the building to one of the class's constructors: a
    function whose first bytes call or jump to one (#1073: CSetOperativeMissionCommand's, which
    the command map does not list because it never loads the vtable itself)."""
    f = img.func_of(rva)
    if f is None or f[0] != rva:
        return False
    o = img.off(rva)
    body = img.data[o:o + min(limit, f[1] - rva)]
    return any(body[i] in (0xE8, 0xE9)
               and rva + i + 5 + struct.unpack_from("<i", body, i + 1)[0] in builders
               for i in range(len(body) - 4))


def _calls(img: Image, rva: int) -> set[int]:
    """The targets of the direct calls in the function at ``rva``."""
    f, o = img.func_of(rva), img.off(rva)
    if f is None or o is None:
        return set()
    body = img.data[o:o + f[1] - rva]
    return {rva + i + 5 + struct.unpack_from("<i", body, i + 1)[0]
            for i in range(len(body) - 4) if body[i] == 0xE8}


#: ``mov reg, [rip+global]``, any register.
_LOAD_GLOBAL = re.compile(rb"[\x48\x4c]\x8b[\x05\x0d\x15\x1d\x25\x2d\x35\x3d](....)", re.S)


def _check_object(img: Image, name: str, obj: dict, cls: dict, text: bytes, tva: int) -> list[str]:
    """How a factory layout's object field is found (#1073): a state array read at the offsets
    given; a finder's getter and find both called by the class's Read slot; a map global that the
    function ``read_by`` loads and then probes at the offsets and entry size given."""
    what, kind = f"{name}: {obj.get('name')}", obj.get("kind")
    if kind == "state":
        arr, cnt = int(obj["array_offset"], 16), int(obj["count_offset"], 16)
        if re.search(re.escape(b"\x3b\x83" + struct.pack("<I", cnt)) + b"\\x7d.\\x48\\x63\\xc8\\x48\\x8b\\x83"
                     + re.escape(struct.pack("<I", arr)), text, re.S) is None:
            return [f"{what}: no state lookup reads game+{arr:#x} below game+{cnt:#x}"]
        return []
    if kind == "province":
        slots = _slots(img, cls["vtable"])
        o = img.off(slots[23]) if len(slots) > 23 else None
        read = img.data[o:o + 0x300] if o is not None else b""
        call = {0: b"\xff\x10", 1: b"\xff\x50\x08"}.get(obj.get("slot"))
        if call is None or b"\x48\x83\xc1\x08\x48\x8b\x01" + call not in read:
            return [f"{what}: slot {obj.get('slot')!r} is not the province getter's its Read slot calls"]
        return []
    if kind == "advisor":
        return _check_advisor(img, what, obj, cls)
    if kind not in ("symbol", "mapped", "found"):
        return [f"{what}: kind {kind!r} is not one the DLL finds"]
    out = []
    if not img.in_text(int(obj["symbol_rva"], 16)):
        out.append(f"{what}: symbol_rva {obj['symbol_rva']} is not code")
    if kind == "found":
        slots = _slots(img, cls["vtable"])
        called = _calls(img, slots[23]) if len(slots) > 23 else set()
        for key in ("getter_rva", "find_rva"):
            if int(obj[key], 16) not in called:
                out.append(f"{what}: {key} {obj[key]} is not called by the class's Read slot")
    elif kind == "mapped":
        table = int(obj["table_rva"], 16)
        want = [bytes([int(obj[k], 16)]) for k in ("map_offset", "mask_offset", "longest_offset")]
        step = int(obj["entry_size"], 16)
        f = img.func_of(int(obj["read_by"], 16))
        lo, hi = (f[0] - tva, f[1] - tva) if f else (0, 0)
        for m in _LOAD_GLOBAL.finditer(text, lo, hi):
            if tva + m.end() + struct.unpack("<i", m.group(1))[0] != table:
                continue
            body = text[m.end():m.end() + 0x100]
            if all(re.search(rb"\x8b[\x40-\x7f]" + re.escape(w) + rb"|\x63[\x40-\x7f]" + re.escape(w)
                             + rb"|\xb6[\x40-\x7f]" + re.escape(w), body, re.S) for w in want) \
                    and re.search(rb"\x6b." + re.escape(bytes([step])), body, re.S):
                break
        else:
            out.append(f"{what}: {obj['read_by']} does not probe a map at [{table:#x}] with these offsets")
    return out


def _check_resolve(img: Image, name: str, res: dict, cls: dict) -> list[str]:
    """#1447: a layout's ``resolve`` slot is the one the class's vtable holds there, starts with
    the bytes given (what the DLL compares before it calls it), and reads the symbol field and
    writes the pointer field the layout names (``mov edx, [rbx+sym]`` ... ``mov [rbx+ptr], rax``)."""
    what = f"{name}: resolve"
    slots = _slots(img, cls["vtable"])
    rva, slot = int(res["rva"], 16), int(res.get("slot", -1))
    if not 0 <= slot < len(slots) or slots[slot] != rva:
        return [f"{what}: vtable slot {slot} is not {rva:#x}"]
    at = img.off(rva)
    body = img.data[at:at + 0x80] if at is not None else b""
    if body[:16].hex() != str(res["sig"]).lower():
        return [f"{what}: {rva:#x} does not start with {res['sig']}"]
    end = body.find(b"\xc3")
    body = body[:end] if end >= 0 else body
    sym = struct.pack("<I", int(res["symbol_offset"], 16))
    ptr = struct.pack("<I", int(res["pointer_offset"], 16))
    out = []
    if re.search(rb"\x8b[\x80-\xbf]" + re.escape(sym), body) is None:
        out.append(f"{what}: {rva:#x} does not read the symbol at {res['symbol_offset']}")
    if re.search(rb"\x48\x89[\x80-\xbf]" + re.escape(ptr), body) is None:
        out.append(f"{what}: {rva:#x} does not write the pointer at {res['pointer_offset']}")
    return out


def _check_advisor(img: Image, what: str, obj: dict, cls: dict) -> list[str]:
    """An advisor of the acting country (#1300): the class's Read slot asks for the symbol, the
    country, its politics, its advisors, each one's idea and slot by the small getters given, which
    read the offsets given, and compares the idea's symbol at +0x18; and the screen's function
    ``asked_by`` asks ``check_rva`` with no price and past full slots, on those same politics."""
    slots = _slots(img, cls["vtable"])
    read = slots[23] if len(slots) > 23 else 0

    def body(rva: int, size: int = 8) -> bytes:
        o = img.off(rva)
        return img.data[o:o + size] if o is not None else b""

    def calls(rva: int, size: int) -> set[int]:         # its unwind record ends before it does
        code = body(rva, size)
        return {rva + i + 5 + struct.unpack_from("<i", code, i + 1)[0]
                for i in range(len(code) - 4) if code[i] == 0xE8}
    called = calls(read, 0x1F0)
    at = {k: int(obj[f"{k}_offset"], 16) for k in ("politics", "list", "idea", "slot")}
    shapes = {"politics": b"\x48\x8b\x81" + struct.pack("<I", at["politics"]),
              "list": b"\x48\x8d\x41" + bytes([at["list"]]), "idea": b"\x48\x8b\x41" + bytes([at["idea"]]),
              "slot": b"\x48\x8d\x81" + struct.pack("<I", at["slot"])}
    out = [f"{what}: {key} {obj[key]} is not called by the class's Read slot"
           for key in ("country_rva", *(f"{k}_getter" for k in shapes))
           if int(obj[key], 16) not in called]
    out += [f"{what}: {k}_getter {obj[f'{k}_getter']} does not read +{at[k]:#x}"
            for k, want in shapes.items()
            if want not in body(int(obj[f"{k}_getter"], 16), 0x80 if k == "politics" else 8)]
    if b"\x39\x58\x18" not in body(read, 0x1F0):
        out.append(f"{what}: its Read slot does not compare the idea's symbol at +0x18")
    asks, politics = int(obj["asked_by"], 16), int(obj["politics_of"], 16)
    if not {int(obj["check_rva"], 16), politics} <= calls(asks, 0xC0) \
            or b"\x41\xb1\x01\xc6\x44\x24\x20\x00\x45\x33\xc0" not in body(asks, 0xC0) \
            or b"\x48\x81\xc1" + struct.pack("<I", at["politics"]) not in body(politics):
        out.append(f"{what}: {obj['asked_by']} does not ask {obj['check_rva']} that way")
    return out


def _check_modules(img: Image, data: bytes, what: str, mod: dict) -> list[str]:
    """An ``ai_modules`` entry (#1074): each class has the vtable given and each slot the function
    given, and that function (or the one it hands on to) asks for its country as the DLL does:
    the owner at ``owner_offset`` of the module, passed to ``country_rva``."""
    out = []
    country, owner = int(mod["country_rva"], 16), int(mod["owner_offset"], 16)
    for row in mod["slots"]:
        where = f"ai_modules {what}: {row['class']} slot {row['slot']}"
        vt = class_vtable(data, f".?AV{row['class']}@@")
        if vt != int(row["vtable_rva"], 16):
            out.append(f"{where}: vtable {row['vtable_rva']} is not the class's "
                       f"({vt if vt is None else hex(vt)})")
            continue
        got = _slots(img, vt)
        if not 13 <= row["slot"] <= 17 or row["slot"] >= len(got) \
                or got[row["slot"]] != int(row["calls"], 16):
            out.append(f"{where}: does not hold {row['calls']}")
    ask = re.compile(rb"\x48\x8b[\x48-\x4f]" + re.escape(bytes([owner])) + rb"\xe8(....)", re.S)
    askers = 0
    for row in mod["slots"]:
        o, f = img.off(int(row["calls"], 16)), img.func_of(int(row["calls"], 16))
        body = data[o:o + f[1] - f[0]] if o is not None and f else b""
        askers += any(int(row["calls"], 16) + m.end() + struct.unpack("<i", m.group(1))[0] == country
                      for m in ask.finditer(body))
    if not askers:
        out.append(f"ai_modules {what}: none of its functions asks {country:#x} for the country at "
                   f"+{owner:#x}")
    return out


#: The raid type's lookup in the create command's Read slot: ``mov rbp, [rip+table]`` and, within
#: 0x60 bytes, ``mov edx, [rsp+0x78]; mov rcx, rbp; call lookup`` (#1022).
_RAID_TYPE_READ = re.compile(rb"\x48\x8b\x2d(....)", re.S)
_RAID_TYPE_CALL = re.compile(rb"\x48\x8b\xcd\xe8(....)", re.S)
#: A building descriptor's constructor: ``lea rax, [rip+vtable]; mov dword [rcx+8], -1;
#: mov [rcx], rax; mov rax, rcx; mov qword [rcx+0xc], undefined; ret``.
_BUILDING_INIT = re.compile(rb"\x48\x8d\x05....\xc7\x41\x08\xff\xff\xff\xff\x48\x89\x01\x48\x8b\xc1"
                            rb"\x48\xc7\x41\x0c....\xc3", re.S)


def _check_raid(img: Image, name: str, lay: dict, cls: dict, text: bytes, tva: int) -> list[str]:
    """A ``raid`` layout (#1022): the raid type table and its lookup are the ones the class's Read
    slot (vtable +0xb8) uses; the building descriptor's constructor has its shape and its resolver
    calls the template lookup the descriptor's own code calls; the state array is read at the
    offsets given (``cmp eax, [rbx+count]; jge; movsxd rcx, eax; mov rax, [rbx+array]``); the
    province getters are the slots given of the object at game+8."""
    res = lay.get("resolve") or {}
    out: list[str] = []
    slots = _slots(img, cls["vtable"])
    if len(slots) <= 23:
        return [f"{name}: its vtable has no Read slot"]
    read = slots[23]
    o = img.off(read)
    body = img.data[o:o + 0x200] if o is not None else b""
    table = lookup = None
    for m in _RAID_TYPE_READ.finditer(body):
        call = _RAID_TYPE_CALL.search(body, m.end(), m.end() + 0x60)
        if call is None:
            continue
        table = read + m.end() + struct.unpack("<i", m.group(1))[0]
        lookup = read + call.end() + struct.unpack("<i", call.group(1))[0]
        break
    if table is None:
        out.append(f"{name}: its Read slot ({read:#x}) does not look a raid type up as read")
    else:
        if table != int(res.get("type_table_rva", "0x0"), 16):
            out.append(f"{name}: type_table_rva {res.get('type_table_rva')} is not the table its "
                       f"Read slot uses ({table:#x})")
        if lookup != int(res.get("type_lookup_rva", "0x0"), 16):
            out.append(f"{name}: type_lookup_rva {res.get('type_lookup_rva')} is not the lookup its "
                       f"Read slot calls ({lookup:#x})")
    init = int(res.get("building_init_rva", "0x0"), 16)
    o = img.off(init)
    if o is None or not _BUILDING_INIT.match(img.data, o):
        out.append(f"{name}: building_init_rva {init:#x} is not a building descriptor's constructor")
    resolve = int(res.get("building_resolve_rva", "0x0"), 16)
    o = img.off(resolve)
    head = img.data[o:o + 0x40] if o is not None else b""
    calls = [resolve + i + 5 + struct.unpack_from("<i", head, i + 1)[0]
             for i in range(len(head) - 5) if head[i] == 0xE8]
    if init + 0x20 not in calls:
        out.append(f"{name}: building_resolve_rva {resolve:#x} does not call the descriptor's "
                   f"template lookup ({init + 0x20:#x})")
    arr = int(res.get("state_array_offset", "0x0"), 16)
    cnt = int(res.get("state_count_offset", "0x0"), 16)
    if re.search(re.escape(b"\x3b\x83" + struct.pack("<I", cnt)) + b"\\x7d.\\x48\\x63\\xc8\\x48\\x8b\\x83"
                 + re.escape(struct.pack("<I", arr)), text, re.S) is None:
        out.append(f"{name}: no state lookup reads game+{arr:#x} below game+{cnt:#x}")
    for key, slot in (("target_province_slot", res.get("target_province_slot")),
                      ("source_province_slot", res.get("source_province_slot"))):
        if slot not in (0, 1):
            out.append(f"{name}: {key} {slot!r} is not one of the province getter's two slots")
    return out


def _table_before(text: bytes, tva: int, lookup: int, table: int) -> bool:
    """Whether some code loads ``table`` (``mov rcx, [rip+table]``) shortly before it calls
    ``lookup``."""
    for m in re.finditer(rb"\xe8(....)", text, re.S):
        if tva + m.end() + struct.unpack("<i", m.group(1))[0] != lookup:
            continue
        lo = max(0, m.start() - 60)
        for g in re.finditer(rb"\x48\x8b\x0d(....)", text[lo:m.start()], re.S):
            if tva + lo + g.end() + struct.unpack("<i", g.group(1))[0] == table:
                return True
    return False


def _check_template(img: Image, name: str, lay: dict, cls: dict, text: bytes, tva: int) -> list[str]:
    """A ``template`` layout (#1233): the vtables are the command's and CDivisionTemplateData's;
    every function starts with the layout's bytes; the constructor copies the design with
    ``copy``; the three cell setters each run ``recompute``; and the image loads the unit table
    before it calls the lookup."""
    from .cmdchannel import TEMPLATE_FNS

    out: list[str] = []
    if int(lay["vtable_rva"], 16) != cls["vtable"]:
        out.append(f"{name}: vtable_rva {lay['vtable_rva']} is not the class's ({cls['vtable']:#x})")
    want = class_vtable(img.data, ".?AVCDivisionTemplateData@@")
    if int(lay["data_vtable_rva"], 16) != want:
        out.append(f"{name}: data_vtable_rva {lay['data_vtable_rva']} is not CDivisionTemplateData's "
                   f"({want and hex(want)})")
    fns = lay.get("functions") or {}
    rva = {k: int((fns.get(k) or {}).get("rva", "0x0"), 16) for k in TEMPLATE_FNS}
    for key in TEMPLATE_FNS:
        o = img.off(rva[key])
        sig = bytes.fromhex((fns.get(key) or {}).get("sig", ""))
        if o is None or len(sig) != 8 or img.data[o:o + 8] != sig:
            out.append(f"{name}: {key} {rva[key]:#x} does not start with the layout's bytes")
    if rva["ctor"] != int(lay["ctor_rva"], 16):
        out.append(f"{name}: functions.ctor is not ctor_rva")
    if rva["copy"] not in _calls(img, rva["ctor"]):
        out.append(f"{name}: the constructor does not call copy {rva['copy']:#x}")
    for key in ("set_line", "set_support", "set_regimental"):
        if rva["recompute"] not in _calls(img, rva[key]):
            out.append(f"{name}: {key} does not call recompute {rva['recompute']:#x}")
    if not _table_before(text, tva, rva["unit_find"], int(lay["unit_table_rva"], 16)):
        out.append(f"{name}: nothing looks a unit up in unit_table_rva {lay['unit_table_rva']}")
    return out


def loaded_timestamp(head: bytes) -> int | None:
    """The PE timestamp in the first bytes of a loaded image, or None when they are not one."""
    if len(head) < 0x40 or head[:2] != b"MZ":
        return None
    pe = struct.unpack_from("<I", head, 0x3C)[0]
    if pe + 12 > len(head) or head[pe:pe + 4] != b"PE\0\0":
        return None
    return struct.unpack_from("<I", head, pe + 8)[0]


def verify_running(data: bytes, read, base: int, sample: int = 0) -> dict:
    """Compare a loaded image with the file, reading only. ``read(address, size) -> bytes`` reads the
    process; ``base`` is where the image is loaded. Checked: the PE timestamp, the first 24 bytes of
    every post function, and each command vtable's slots after relocation (``sample`` > 0 checks
    only that many classes). The report lists every mismatch; ``ok`` is true when there is none and
    at least one post function and one vtable were compared."""
    result = command_map(data)
    img = read_image(data)
    problems: list[str] = []
    stamp = loaded_timestamp(read(base, 0x400))
    if stamp != img.timestamp:
        problems.append(f"PE timestamp: file {img.timestamp}, process {stamp}")
    posts = 0
    for kind, rows in result["post"].items():
        for row in rows:
            got = read(base + row["rva"], 24).hex()
            posts += 1
            if got != row["prologue"]:
                problems.append(f"{kind} post at {row['rva']:#x}: file {row['prologue']}, process {got}")
    names = sorted(result["classes"])
    if sample > 0:
        names = names[::max(1, len(names) // sample)][:sample]
    tables = 0
    for name in names:
        row = result["classes"][name]
        want = _slots(img, row["vtable"])
        raw = read(base + row["vtable"], 8 * len(want))
        got = [q - base for (q,) in struct.iter_unpack("<Q", raw[:len(raw) - len(raw) % 8])]
        tables += 1
        if got != want:
            problems.append(f"{name} vtable at {row['vtable']:#x} differs from the file")
    return {"ok": not problems and posts > 0 and tables > 0, "base": base, "timestamp": stamp,
            "post_functions": posts, "vtables": tables, "problems": problems}
