"""The command channel: post a game command into a running hoi4.exe through llmb_cmd.dll (#479).

This is the Python side of the command route (docs/llm-control-design.md). It injects the DLL into
a running game, hands it recipes over a named pipe, and reads the DLL's acks from its log. It is the
command-route counterpart of ``memchannel`` (the memory mailbox), and mirrors its shape so the
harness can treat them the same: ``ready()``, ``post(recipe)`` and ``deliver()``.

The injection and the pipe are Windows- and live-only; they go through a ``Transport`` so the
channel's logic is testable offline with a fake. The DLL refuses any image it was not built for and
does nothing until its signatures match, so a stale build is safe; the channel surfaces that as
``NotReady`` and posts nothing. Nothing here is written to the game install.
"""

from __future__ import annotations

import json
import os
import re
import struct
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from . import bundle

#: struct recipe2_t in llmb_cmd.c: magic, seq, ctor_rva, size, argc, flags (uint32 each), kind[4]
#: (uint8), pad, arg[4] (uint64), blob[64]. 128 bytes, one pipe message per command.
_RECIPE = struct.Struct("<6I4B4x4Q64s")
RECIPE_BYTES = _RECIPE.size
RECIPE_MAGIC = 0x324D4C4C          # "LLM2"
BLOB_BYTES = 64
MAX_ARGS = 4
#: struct recipe3_t (#528): the same head, kind[12], pad, arg[12], blob[120]. 256 bytes. Only a
#: recipe that does not fit v2 is sent this way, so a DLL built before v3 keeps taking the rest.
_RECIPE3 = struct.Struct("<6I12B4x12Q120s")
RECIPE3_BYTES = _RECIPE3.size
RECIPE3_MAGIC = 0x334D4C4C         # "LLM3"
BLOB3_BYTES = 120
MAX_ARGS3 = 12
ARG_IMM, ARG_USER, ARG_BLOB = 0, 1, 2
FLAG_FORCED, FLAG_FACTORY = 1, 2
#: Post only if the game is paused / only if it is running, decided by the DLL at the moment of the
#: post (#481); and "report the clock, post nothing".
FLAG_IF_PAUSED, FLAG_IF_RUNNING, FLAG_STATE = 4, 8, 16
#: Build and post only when the DLL's validity check goes through the engine's wrapper, class
#: tests on (#542); refused by name otherwise. Carried by every recipe of a layout that
#: ``"needs": "class_tests"`` (#537): its own check reads through a handle of the wrong class.
FLAG_CLASS_TESTS = 32
#: The two commands a plain recipe cannot build (#502), each made by the DLL in its own way: the
#: answer to an event that is pending in the game, from the game's record of it
#: (``"mode": "pending_event"``), and a diplomatic action, built in two stages
#: (``"mode": "action"``). The arguments are plain numbers; see ``_event_recipe`` and
#: ``_action_recipe``.
FLAG_EVENT, FLAG_ACTION = 64, 128
#: A command whose constructor takes game objects the DLL finds by name, the way the network layer
#: reads the same command (``"mode": "named"``, #725): a focus, a grand doctrine, a subdoctrine and
#: its folder. See ``_named_recipe``.
FLAG_NAMED = 256
#: ``CCreateRaidCommand`` (``"mode": "raid"``, #1022): a raid planned as the raids screen plans it,
#: its type, target and source found in the game by the DLL. See ``_raid_recipe``.
FLAG_RAID = 512
#: A factory recipe some of whose fields point at game objects, which the DLL finds by id or name
#: (#1073: the state of a spy's mission, an agency upgrade). See ``_with_objects``.
FLAG_OBJECTS = 1024
#: Not a command: hold some of one country's own AI modules for a while (#1074). See ``hold``.
FLAG_HOLD = 2048
OBJ_STATE, OBJ_PROVINCE, OBJ_MAPPED, OBJ_FOUND, OBJ_SYMBOL, OBJ_ADVISOR = 1, 2, 3, 4, 5, 6
OBJECTS_MAX = 3
#: No command: hold one country's raid AI by pointing the one call that runs it at the DLL
#: (``call_holds`` in the layouts, #1120). See ``call_hold``.
FLAG_CALL_HOLD = 4096
#: no command: read one raid's odds from the game (#1247)
FLAG_ODDS = 8192
#: no command: read whether one raid or one plan is in reach, from the game (#1256)
FLAG_REACH = 16384
#: no command: the game's AI may not order the fleets and wings the LLM holds (#1275). See
#: ``ai_filter_install`` and ``ai_filter_list``.
FLAG_AI_FILTER = 32768
#: With FLAG_OBJECTS only (#1447): after the fields and objects the DLL calls the command's own
#: resolve slot (vtable slot 8), which fills a pointer its Read slot leaves to it, and refuses
#: unless it found the unit type asked for. A layout opts in with ``resolve``; no other does.
FLAG_RESOLVE = 65536
#: With FLAG_ACTION only, and no command (#1475): what the other country would answer to that
#: request, and why, as the diplomacy screen shows it before sending. See ``likely_answer``.
FLAG_ANSWER = 131072
#: A raid's source, as the command carries it (the token of each is its name in a save).
RAID_SOURCES = {"air_base": 0, "rocket_site": 1, "naval_base": 2, "carrier": 3, "submarine": 4,
                "building": 5}
#: A raid's target: a province, a state, a building (template and province), a captured leader.
RAID_TARGETS = {"province": 0, "state": 1, "building": 2, "leader": 3}
#: How a named object is found (llmb_cmd.c find_named): the database's getter and find-by-name,
#: or a symbol lookup and the global of a map keyed by symbol; or a getter and a finder that
#: takes the name as the game's string object and gives a null object, not a null pointer, for an
#: unknown name (its valid byte's offset rides above the low byte, #1089).
FIND_FINDER, FIND_SYMBOL, FIND_STRING = 1, 2, 3
_NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,100}$")
#: Recipe v4: v3's bytes under another magic. A recipe with a flag past FLAG_STATE goes this way,
#: so a DLL built before the flag refuses it (malformed) instead of ignoring the flag.
RECIPE4_MAGIC = 0x344D4C4C         # "LLM4"
#: What a layout's ``needs`` may ask for.
NEEDS_CLASS_TESTS = "class_tests"
_FIELD = struct.Struct("<HBxI")             # factory mode: offset, op, pad, value
#: Factory ops past the plain widths 1/2/4 (v3 only): append one element to the game array at the
#: offset. An 8-byte element (a {type, id} handle) takes two entries, the second marked OP_HIGH.
OP_APPEND4, OP_APPEND8, OP_HIGH = 0x14, 0x18, 0xFF
#: The game's array header (data pointer, capacity, count, allocator): 24 bytes inside the object.
ARRAY_BYTES = 24


class _User:
    """The local user's name (an MSVC ``const std::string &``), which every command constructor takes
    as its sender. The DLL reads it the way the UI does; the caller never supplies it."""

    def __repr__(self) -> str:
        return "USER"


USER = _User()


@dataclass(frozen=True)
class Blob:
    """A pointer to ``offset`` inside the recipe's blob: a small struct the constructor reads by
    reference (a production line's id, an event id), laid out by the caller."""
    offset: int


@dataclass(frozen=True)
class Recipe:
    """A command to build and post: the constructor's RVA, the object's byte size, up to four
    arguments (an int, ``USER`` or a ``Blob``; twelve as recipe v3, the fifth onward on the
    stack as the constructor expects them), the blob bytes, and ``flags`` (bit 0: post as the
    AI does, past the session's paused-game drop). The argument layout is per command and
    confirmed in the rig (``cmd_layouts.json``); the channel only marshals it."""
    ctor_rva: int
    size: int
    args: tuple = ()
    blob: bytes = b""
    flags: int = 0
    #: Factory mode with an array append: only the v3 DLL does those.
    appends: bool = False
    #: The command's name (recipe_for), for the session's command journal and rate limit (#576).
    name: str = field(default="", compare=False)

    @classmethod
    def from_factory(cls, factory_rva: int, size: int, fields: dict[int, tuple[int, int]],
                     flags: int = 0, appends: tuple = ()) -> Recipe:
        """Factory mode: ``factory_rva`` is the command's zero-argument factory (the one the network
        layer makes an empty command with), and ``fields`` maps an offset in the object to
        ``(width, value)``, the fields a received command would carry. Offsets below 0x28 (the
        CCommand base the session fills) and past ``size`` are refused.

        ``appends`` (v3): ``(array offset, element width 4 or 8, value)`` each, one element added
        to the game array whose 24-byte header sits at that offset, in the order given: the
        divisions of an order (8-byte ``{type, id}`` handles, the type in the low half) or the
        provinces of a path (4 bytes). Eight entries without appends (v2), fifteen with (an 8-byte
        element takes two)."""
        blob = b""
        for off, (width, value) in sorted(fields.items()):
            if width not in (1, 2, 4) or off < 0x28 or off + width > size:
                raise ValueError(f"field at {off:#x} (width {width}) is outside the command's own fields")
            blob += _FIELD.pack(off, width, value & 0xFFFFFFFF)
        for off, width, value in appends:
            if width not in (4, 8) or off < 0x28 or off + ARRAY_BYTES > size:
                raise ValueError(f"array at {off:#x} (element width {width}) is outside the "
                                 "command's own fields")
            if width == 4:
                blob += _FIELD.pack(off, OP_APPEND4, value & 0xFFFFFFFF)
            else:
                blob += _FIELD.pack(off, OP_APPEND8, value & 0xFFFFFFFF)
                blob += _FIELD.pack(off, OP_HIGH, (value >> 32) & 0xFFFFFFFF)
        limit = BLOB3_BYTES if appends else BLOB_BYTES
        if len(blob) > limit:
            raise ValueError(f"a factory recipe {'with appends ' if appends else ''}holds at most "
                             f"{limit // _FIELD.size} entries")
        return cls(factory_rva, size, (), blob, flags | FLAG_FACTORY, bool(appends))

    @property
    def wire(self) -> int:
        """The recipe version this is sent as: 2 when it fits (four arguments, a 64-byte blob, no
        array append), else 3; 4 when it carries a flag past FLAG_STATE."""
        if self.flags >> 5:
            return 4
        return 3 if (len(self.args) > MAX_ARGS or len(self.blob) > BLOB_BYTES or self.appends) else 2

    def pack(self, seq: int = 0) -> bytes:
        v3 = self.wire >= 3
        max_args, blob_bytes = (MAX_ARGS3, BLOB3_BYTES) if v3 else (MAX_ARGS, BLOB_BYTES)
        if len(self.args) > max_args:
            raise ValueError(f"a command recipe carries at most {MAX_ARGS3} arguments")
        if len(self.blob) > blob_bytes:
            raise ValueError(f"a recipe blob is at most {BLOB3_BYTES} bytes")
        kinds, vals = [], []
        for a in self.args:
            if a is USER:
                kinds.append(ARG_USER)
                vals.append(0)
            elif isinstance(a, Blob):
                # the DLL refuses a later one: 16 bytes must fit in v2, a unit's 32 in v3
                if not 0 <= a.offset <= blob_bytes - (32 if v3 else 16):
                    raise ValueError(f"blob offset {a.offset} is outside the blob")
                kinds.append(ARG_BLOB)
                vals.append(a.offset)
            elif isinstance(a, int):
                kinds.append(ARG_IMM)
                vals.append(a & 0xFFFFFFFFFFFFFFFF)
            else:
                raise TypeError(f"a recipe argument is an int, USER or Blob, not {a!r}")
        kinds += [0] * (max_args - len(kinds))
        vals += [0] * (max_args - len(vals))
        if v3:
            magic = RECIPE4_MAGIC if self.wire == 4 else RECIPE3_MAGIC
            return _RECIPE3.pack(magic, seq, self.ctor_rva, self.size, len(self.args),
                                 self.flags, *kinds, *vals, self.blob.ljust(BLOB3_BYTES, b"\0"))
        return _RECIPE.pack(RECIPE_MAGIC, seq, self.ctor_rva, self.size, len(self.args), self.flags,
                            *kinds, *vals, self.blob.ljust(BLOB_BYTES, b"\0"))


#: struct template_msg_t in llmb_cmd.c (#1233): a whole division template for the designer's two save
#: commands, a message of its own (v5). Head; the 15 functions the DLL calls, each with its first
#: bytes; the counts; the base's name and the new one; the cells; the unit types' names.
_RECIPE5 = struct.Struct("<4Ii3IQ" + "I8s" * 15 + "2HI64s64s800s1024s4x")
RECIPE5_BYTES = _RECIPE5.size
RECIPE5_MAGIC = 0x354D4C4C         # "LLM5"
TPL_EDIT = 1
TPL_CELLS, TPL_NAMES, TPL_TEXT, TPL_NAME = 160, 40, 1024, 64
#: The functions of a template layout, in the DLL's order (enum TF_*); the last is ``ctor_rva``.
TEMPLATE_FNS = ("copy", "new", "set_line", "set_support", "set_regimental", "recompute", "modifiable",
                "unit_find", "symbol", "assign", "cost", "ai_cost", "country", "experience", "ctor")
#: A template's three grids, as a cell names them.
GRIDS = ("regiments", "support", "regimental_support")


@dataclass(frozen=True)
class TemplateRecipe:
    """A template command (#1233). ``cells``: ``(grid, x, y, was, now)`` with unit type ids or
    None; every cell the base has must be there, or the DLL refuses the message as out of date.
    ``base``: the template's ``(type, id)``, None for a design from nothing."""
    size: int
    country: int
    now_name: str
    cells: tuple
    fns: tuple                      # ((rva, 8 bytes), ...) in TEMPLATE_FNS' order
    vtables: tuple                  # the command's, the template data's, the unit table's global
    base: tuple | None = None
    was_name: str = ""
    edit: bool = False
    name: str = field(default="", compare=False)
    flags = 0
    wire = 5

    def __post_init__(self):
        if self.edit and self.base is None:
            raise ValueError("an edit names the template it changes")
        for text in (self.was_name, self.now_name):
            if len(text.encode("utf-8")) >= TPL_NAME or "\0" in text:
                raise ValueError(f"a template name is at most {TPL_NAME - 1} bytes")
        if not self.now_name:
            raise ValueError("a template has a name")
        if len(self.cells) > TPL_CELLS or len({c[:3] for c in self.cells}) != len(self.cells):
            raise ValueError("too many template cells, or one given twice")

    def pack(self, seq: int = 0) -> bytes:
        names = sorted({u for c in self.cells for u in c[3:] if u})
        text = b"".join(n.encode("ascii") + b"\0" for n in names)
        if len(names) > TPL_NAMES or len(text) > TPL_TEXT or not all(map(_NAME.match, names)):
            raise ValueError("the template's unit types do not fit a recipe")
        at = {n: i for i, n in enumerate(names, 1)}
        cells = b"".join(struct.pack("<5B", GRIDS.index(g), x, y, at.get(was, 0), at.get(now, 0))
                         for g, x, y, was, now in self.cells)
        kind, ident = self.base or (0, 0)
        fns = [v for rva, sig in self.fns for v in (rva, sig)]
        return _RECIPE5.pack(RECIPE5_MAGIC, seq, TPL_EDIT if self.edit else 0, self.size, self.country,
                             *self.vtables, kind | ident << 32, *fns, len(self.cells), len(names),
                             len(text), self.was_name.encode("utf-8"), self.now_name.encode("utf-8"),
                             cells, text)


LAYOUTS = Path(__file__).resolve().parent / "data" / "cmd_layouts.json"


def load_layouts(path: Path = LAYOUTS) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def not_posted(name: str, kind: str, *, layouts=None, domain: str | None = None,
               can_opt_in: bool = True) -> str:
    """#1359: why ``name`` is not posted in this game, in true words. A layout only read from the
    executable (``static``) is posted only when the game was started with that kind's unproven
    commands allowed (``--command-route <kind>-unproven``); a confirmed layout of a domain still
    on the unproven list is switched off the same way; only a missing layout is a build matter."""
    lay = layouts if layouts is not None else load_layouts()
    status = ((lay.get("commands") or {}).get(name) or {}).get("status")
    if status == "confirmed":
        return (f"{domain or kind} orders are switched off in this setup: {name} is confirmed "
                f"for this game build, but {domain or kind} commands are still posted only when "
                f"the game is started with --command-route {domain or kind}-unproven, and this "
                "one was not")
    if status == "static":
        word = domain or kind
        if not can_opt_in:
            return (f"{kind} commands are not posted: {name} is read from the executable but not "
                    "yet proven in a running game")
        return (f"{word} orders are switched off in this setup: {name} is read from the "
                "executable but not yet proven in a running game, and this game was not started "
                f"with --command-route {word}-unproven")
    return f"{name} has no command layout for this game build"


def confirmed(name: str, *, layouts: dict | None = None) -> bool:
    """Whether ``name``'s layout was posted in the rig and its effect read back."""
    lay = layouts if layouts is not None else load_layouts()
    return (lay["commands"].get(name) or {}).get("status") == "confirmed"


def recipe_for(name: str, *, layouts: dict | None = None, pe_timestamp: int | None = None,
               allow_static: bool = False, flags: int = 0, class_tests: bool = False,
               **values) -> Recipe:
    """:func:`_recipe_for`, the recipe named (``Recipe.name``)."""
    from dataclasses import replace

    return replace(_recipe_for(name, layouts=layouts, pe_timestamp=pe_timestamp,
                               allow_static=allow_static, flags=flags, class_tests=class_tests,
                               **values), name=name)


def _recipe_for(name: str, *, layouts: dict | None = None, pe_timestamp: int | None = None,
                allow_static: bool = False, flags: int = 0, class_tests: bool = False,
                **values) -> Recipe:
    """A Recipe for command ``name`` from ``cmd_layouts.json``. Arguments come from ``values`` by
    the layout's names (an ``imm`` may have a default; a ``blob`` takes its ``fields``; ``user`` is
    filled by the DLL). A layout with ``"mode": "factory"`` is built through the command's factory
    instead: its ``fields`` (offset, width, name or default) and ``appends`` (an array offset and
    the names of an element's values; a value may be a list, one element each).
    ``flags`` are the recipe's (FLAG_IF_PAUSED ...). Refused
    (ValueError): a layout for another game build (``pe_timestamp``), one only read from the
    disassembly unless ``allow_static``, one marked ``unsafe`` (it crashed the game in the rig)
    whatever is asked, and kinds no recipe can carry (``ptr_int``,
    ``ptr_object``, ``owned_object``). A layout that ``"needs": "class_tests"`` (#537) is refused
    unless ``class_tests`` is true, which the caller says only after the DLL answered that its
    check goes through the engine's wrapper (:meth:`CommandChannel.class_tests_on`); its recipe
    carries FLAG_CLASS_TESTS, so the DLL refuses it again if that is not so at the post."""
    lay = layouts if layouts is not None else load_layouts()
    want = lay["image"]["pe_timestamp"]
    if pe_timestamp is not None and pe_timestamp != want:
        raise ValueError(f"the layouts are for PE timestamp {want}, not {pe_timestamp}")
    cmd = lay["commands"].get(name)
    if cmd is None:
        raise ValueError(f"no layout for {name}")
    if cmd["status"] == "unsafe":                # it crashed the game in the rig: never, whoever asks
        raise ValueError(f"{name}'s layout is unsafe: posting it crashed the game in the rig")
    # an action seen in the rig was carried by this command, so it needs no other proof (#1246)
    carried = (cmd.get("mode") == "action" and cmd["status"] == "static"
               and action_status(str(values.get("action")), name, layouts=lay) == "confirmed")
    if cmd["status"] != "confirmed" and not carried and not (allow_static and cmd["status"] == "static"):
        raise ValueError(f"{name}'s layout is {cmd['status']}, not confirmed in the rig")
    needs = cmd.get("needs")
    if needs is not None:
        if needs != NEEDS_CLASS_TESTS:
            raise ValueError(f"{name} needs {needs!r}, which this harness cannot give")
        if not class_tests:
            raise ValueError(f"{name} is only posted with the engine's class tests on (#542): ask "
                             "the DLL first (CommandChannel.class_tests_on)")
        flags |= FLAG_CLASS_TESTS
    if cmd.get("mode") == "factory":
        return _factory_recipe(name, cmd, values, flags)
    if cmd.get("mode") == "pending_event":
        return _event_recipe(name, cmd, values, flags)
    if cmd.get("mode") == "action":
        own = action_status(str(values.get("action")), name, layouts=lay)
        if own != "confirmed" and not (allow_static and own == "static"):
            raise ValueError(f"{name}: the action {values.get('action')} is {own}, not confirmed in "
                             "the rig")
        return _action_recipe(name, cmd, values, flags)
    if cmd.get("mode") == "named":
        return _named_recipe(name, cmd, values, flags)
    if cmd.get("mode") == "raid":
        return _raid_recipe(name, cmd, values, flags)
    if cmd.get("mode") == "template":
        return _template_recipe(name, cmd, values)
    bad = [a["kind"] for a in cmd["args"] if a["kind"] not in ("user", "imm", "blob")]
    if bad:
        raise ValueError(f"{name}: argument kind {bad[0]!r} cannot be carried by a recipe")
    args: list = []
    blob = b""
    for a in cmd["args"]:
        kind = a["kind"]
        if kind == "user":
            args.append(USER)
        elif kind == "imm":
            if a["name"] not in values and "default" not in a:
                raise ValueError(f"{name} needs {a['name']}")
            args.append(int(values.get(a["name"], a.get("default", 0))))
        else:                                           # blob
            missing = [f for f in a["fields"] if f not in values]
            if missing:
                raise ValueError(f"{name} needs {', '.join(missing)}")
            fields = [int(values[f]) for f in a["fields"]]
            args.append(Blob(len(blob)))
            blob += struct.pack(a["struct"], *fields)
            blob += b"\0" * (-len(blob) % 8)            # each struct starts on an 8-byte boundary
    return Recipe(int(cmd["ctor_rva"], 16), int(cmd["size"]), tuple(args), blob, flags)


def _whole(name: str, values: dict, key: str, low: int = 0) -> int:
    if key not in values:
        raise ValueError(f"{name} needs {key}")
    try:
        n = int(values[key])
    except (TypeError, ValueError):
        raise ValueError(f"{name}: {key} is not a number: {values[key]!r}") from None
    if not low <= n <= 0x7FFFFFFF:
        raise ValueError(f"{name}: {key} {n} is out of range")
    return n


def _template_recipe(name: str, cmd: dict, values: dict) -> TemplateRecipe:
    """``"mode": "template"`` (#1233): ``country`` (a tag index), ``now_name``, ``cells``, and for a
    change or a copy ``base`` (the save's ``(type, id)``) and ``was_name``."""
    fns = [(int(f["rva"], 16), bytes.fromhex(f["sig"])) for f in
           (cmd["functions"][k] for k in TEMPLATE_FNS)]
    if any(len(sig) != 8 for _rva, sig in fns) or fns[-1][0] != int(cmd["ctor_rva"], 16):
        raise ValueError(f"{name}: the layout's functions are not whole")
    base = values.get("base")
    if base is not None and not (len(base) == 2 and all(0 < int(v) < 1 << 32 for v in base)):
        raise ValueError(f"{name}: {base!r} is not a template's id")
    return TemplateRecipe(int(cmd["size"]), _whole(name, values, "country", 1), str(values["now_name"]),
                          tuple(tuple(c) for c in values["cells"]), tuple(fns),
                          tuple(int(cmd[k], 16) for k in ("vtable_rva", "data_vtable_rva",
                                                          "unit_table_rva")),
                          None if base is None else tuple(int(v) for v in base),
                          str(values.get("was_name") or ""), bool(cmd["edit"]))


def _event_recipe(name: str, cmd: dict, values: dict, flags: int) -> Recipe:
    """``"mode": "pending_event"``: the answer to an event the game holds as pending. ``values``:
    ``pending_id`` (the save's ``pending_id``, never 0: the empty id is the path the command's
    own check reads through), ``country`` (the tag index of the country the answer is for; the
    DLL refuses a record whose scope is another country's) and ``option`` (0-based). The DLL
    looks the record up with the engine's own function and hands the command's constructor the
    record's event and scope, as the event window's button does."""
    record = cmd["record"]
    args = (_whole(name, values, "pending_id", 1), _whole(name, values, "country", 1),
            _whole(name, values, "option"), int(cmd["lookup_rva"], 16),
            int(record["event"], 16), int(record["scope"], 16), int(cmd["scope_country"], 16),
            int(cmd["event_handle"], 16))
    return Recipe(int(cmd["ctor_rva"], 16), int(cmd["size"]), args, b"", flags | FLAG_EVENT)


def actions(name: str = "CDiplomaticActionCommand", *, layouts: dict | None = None) -> tuple[str, ...]:
    """The diplomatic actions ``name``'s layout can build, by the names diplo_live uses. One that
    names its own ``order`` (#1246: the spy master's seat, asked for by run_agency) is not the
    decision desk's to send, so it is not among them."""
    lay = layouts if layouts is not None else load_layouts()
    made = (lay["commands"].get(name) or {}).get("actions") or {}
    return tuple(action for action, entry in made.items() if "order" not in entry)


def action_status(action: str, name: str = "CDiplomaticActionCommand", *,
                  layouts: dict | None = None) -> str:
    """What proves ``action``'s layout: its own ``status`` when it has one (the command being
    confirmed with another action says nothing about it), else the command's."""
    lay = layouts if layouts is not None else load_layouts()
    cmd = lay["commands"].get(name) or {}
    entry = (cmd.get("actions") or {}).get(action) or {}
    return str(entry.get("status") or cmd.get("status") or "")


def action_off(action: str, name: str = "CDiplomaticActionCommand", *,
               layouts: dict | None = None) -> str:
    """Why ``action`` is not offered, for the LLM: what its live run showed (``off``), or that
    there was none (#1028)."""
    lay = layouts if layouts is not None else load_layouts()
    entry = ((lay["commands"].get(name) or {}).get("actions") or {}).get(action) or {}
    return str(entry.get("off") or "an LLM country sending this request has not been seen in a "
               "running game yet, so it is not sent")


def object_status(name: str, obj: str, *, layouts: dict | None = None) -> str:
    """What proves the layout of ``name``'s object ``obj``: its own status, else the command's."""
    cmd = (layouts if layouts is not None else load_layouts())["commands"].get(name) or {}
    entry = next((o for o in cmd.get("objects") or () if o.get("name") == obj), {})
    return str(entry.get("status") or cmd.get("status") or "")


def _action_recipe(name: str, cmd: dict, values: dict, flags: int) -> Recipe:
    """``"mode": "action"``: a diplomatic action from one country to another, built in two
    stages as the diplomacy screen does (the action by its own constructor, then the command
    that owns it). ``values``: ``action`` (a key of the layout's ``actions``), ``actor`` and
    ``target`` (tag indexes, different)."""
    made = (cmd.get("actions") or {}).get(str(values.get("action")))
    if made is None:
        raise ValueError(f"{name}: no layout for the action {values.get('action')!r} "
                         f"(known: {', '.join(cmd.get('actions') or ()) or 'none'})")
    actor, target = _whole(name, values, "actor", 1), _whole(name, values, "target", 1)
    if actor == target:
        raise ValueError(f"{name}: a country does not send an action to itself")
    first, second = (int(v, 16) for v in cmd["when"])
    args = (int(made["ctor_rva"], 16), int(made["size"]), actor, target, first, second,
            int(cmd["date_offset"], 16))
    if "id" in made:            # #1246: a constructor that takes the action's own id as well
        ident = int(made["id"], 16)
        if not 0 < ident <= 0x7FFFFFFF:
            raise ValueError(f"{name}: the action {values.get('action')} has the id {ident:#x}, "
                             "which names no request")
        args += (ident,)
    return Recipe(int(cmd["ctor_rva"], 16), int(cmd["size"]), args, b"", flags | FLAG_ACTION)


def _found_by(name: str, obj: dict) -> tuple[int, int, int]:
    """``(how, rva a, rva b)`` for one of a named layout's ``objects``."""
    if obj.get("find") == "finder":
        return FIND_FINDER, int(obj["getter_rva"], 16), int(obj["find_rva"], 16)
    if obj.get("find") == "symbol":
        return FIND_SYMBOL, int(obj["symbol_rva"], 16), int(obj["table_rva"], 16)
    if obj.get("find") == "string":
        return (FIND_STRING | int(obj["valid_at"], 16) << 8, int(obj["getter_rva"], 16),
                int(obj["find_rva"], 16))
    raise ValueError(f"{name}: no way to find {obj.get('name')!r} ({obj.get('find')!r})")


def _named_recipe(name: str, cmd: dict, values: dict, flags: int) -> Recipe:
    """``"mode": "named"`` (#725): the command's constructor takes game objects, which the DLL
    finds by name on the game's main thread the way the command's own Read slot finds them, and
    refuses by name when a name finds nothing. ``values``: ``country`` (the tag index), the name
    of each of the layout's ``objects`` (``focus``; ``doctrine``; ``doctrine`` and ``folder``)
    and, for a layout with ``shape`` 1, ``track`` (the index among the grand doctrine's tracks);
    with ``shape`` 2 (#1089) ``slot`` (the research slot, from 0) and the layout's three ``flags``
    (0 or 1 each)."""
    objects = cmd.get("objects") or []
    shape = int(cmd.get("shape", 0))
    if len(objects) != (2 if shape == 1 else 1):
        raise ValueError(f"{name}: shape {shape} takes {2 if shape == 1 else 1} named objects")
    country = _whole(name, values, "country", 1)
    track = _whole(name, values, "track") if shape == 1 else 0
    if track > 0xFF:
        raise ValueError(f"{name}: track {track} is out of range")
    bits = 0
    if shape == 2:
        track = _whole(name, values, "slot")
        if track > 0xFF:
            raise ValueError(f"{name}: slot {track} is out of range")
        for n, key in enumerate(cmd["flags"]):
            bits |= int(bool(_whole(name, values, key))) << n
    blob, found = b"", []
    for obj in objects:
        key = obj["name"]
        text = str(values.get(key) or "")
        if not _NAME.match(text):
            raise ValueError(f"{name}: {key} {text!r} is not a game id")
        blob += text.encode("ascii") + b"\0"
        found += _found_by(name, obj)
    if len(blob) > BLOB3_BYTES:
        raise ValueError(f"{name}: the names take {len(blob)} bytes, more than the {BLOB3_BYTES} "
                         "a recipe carries")
    found += [bits, 0, 0] * (2 - len(objects))
    args = (country, shape, track, *found)
    return Recipe(int(cmd["ctor_rva"], 16), int(cmd["size"]), args, blob, flags | FLAG_NAMED)


def _handle(name: str, values: dict, key: str) -> int:
    """A ``{type, id}`` handle as the game keeps it, the type in the low half: ``values[key]`` is
    ``(type, id)``, or None / missing for no handle."""
    got = values.get(key)
    if got is None:
        return 0
    try:
        typ, ident = (int(x) for x in got)
    except (TypeError, ValueError):
        raise ValueError(f"{name}: {key} is not a (type, id) pair: {got!r}") from None
    if not (0 < typ <= 0xFFFFFFFF and 0 < ident <= 0x7FFFFFFF):
        raise ValueError(f"{name}: {key} {got!r} is out of range")
    return typ | ident << 32


def _raid_recipe(name: str, cmd: dict, values: dict, flags: int) -> Recipe:
    """``"mode": "raid"`` (#1022): ``CCreateRaidCommand``, whose constructor takes the raid type
    and live target and source objects; the DLL finds them on the game's main thread the way the
    command's Read slot does. ``values``: ``country`` (the tag index), ``raid_type`` (its id),
    ``target`` (``province``, ``state``, ``building`` or ``leader``) with ``target_id`` (the
    province, the state, the building's province or the leader's province) and, for a building,
    ``target_template``, for a leader ``leader`` (its handle); ``source`` (``RAID_SOURCES``)
    with ``source_province`` (an air base, rocket site or naval base: the province; a building:
    its province) or ``ship`` (a carrier or submarine: its handle), ``source_template`` for a
    building, ``source_tag`` (the tag index the source belongs to; default the country);
    ``army`` or ``air_wing`` (the unit's handle, ``(type, id)``); ``risk_level`` (default 1, as
    the game's AI) and ``auto_launch`` (default 0)."""
    res = cmd["resolve"]
    country = _whole(name, values, "country", 1)
    rtype = str(values.get("raid_type") or "")
    if not _NAME.match(rtype):
        raise ValueError(f"{name}: raid_type {rtype!r} is not a game id")
    target = RAID_TARGETS.get(str(values.get("target") or ""))
    if target is None:
        raise ValueError(f"{name}: target {values.get('target')!r} is not one of {', '.join(RAID_TARGETS)}")
    source = RAID_SOURCES.get(str(values.get("source") or ""))
    if source is None:
        raise ValueError(f"{name}: source {values.get('source')!r} is not one of {', '.join(RAID_SOURCES)}")
    target_id = _whole(name, values, "target_id", 1)
    ttemplate = str(values.get("target_template") or "") if target == 2 else ""
    if target == 2 and not _NAME.match(ttemplate):
        raise ValueError(f"{name}: a building target needs target_template, a building id")
    leader = _handle(name, values, "leader") if target == 3 else 0
    if target == 3 and not leader:
        raise ValueError(f"{name}: a leader target needs leader, its (type, id)")
    ship = _handle(name, values, "ship") if source in (3, 4) else 0
    if source in (3, 4) and not ship:
        raise ValueError(f"{name}: a {values['source']} source needs ship, its (type, id)")
    sprov = _whole(name, values, "source_province", 1) if source not in (3, 4) else 0
    stemplate = str(values.get("source_template") or "") if source == 5 else ""
    if source == 5 and not _NAME.match(stemplate):
        raise ValueError(f"{name}: a building source needs source_template, a building id")
    stag = _whole(name, values, "source_tag", 1) if "source_tag" in values else country
    army, wing = _handle(name, values, "army"), _handle(name, values, "air_wing")
    if army and wing:
        raise ValueError(f"{name}: a raid takes one unit, an army or an air wing")
    risk = int(values.get("risk_level", 1))
    auto = int(values.get("auto_launch", 0))
    if not (0 <= risk <= 0xFF and auto in (0, 1)):
        raise ValueError(f"{name}: risk_level {risk} or auto_launch {auto} is out of range")
    blob = rtype.encode("ascii") + b"\0" + ttemplate.encode("ascii") + b"\0" \
        + stemplate.encode("ascii") + b"\0"
    if len(blob) > BLOB3_BYTES:
        raise ValueError(f"{name}: the names take {len(blob)} bytes, more than {BLOB3_BYTES}")

    def rva(key: str) -> int:
        return int(res[key], 16)

    args = (country,
            target | source << 8 | risk << 16 | auto << 24 | stag << 32,
            target_id, sprov, ship, army, wing, leader,
            rva("symbol_rva") | rva("type_table_rva") << 32,
            rva("type_lookup_rva") | rva("building_init_rva") << 32,
            rva("building_resolve_rva") | rva("state_array_offset") << 32
            | rva("state_count_offset") << 48,
            int(res["target_province_slot"]) | int(res["source_province_slot"]) << 8)
    return Recipe(int(cmd["ctor_rva"], 16), int(cmd["size"]), args, blob, flags | FLAG_RAID)


#: Report the clock and post nothing (the DLL answers before it looks at the constructor).
STATE = Recipe(0, 0x28, (), b"", FLAG_STATE)


#: Seconds a command without an ack stays pending (#681): posting the same command again within
#: them returns its late ack or Pending, never a second copy. A loading screen can hold the DLL's
#: queue for minutes; past this the command is taken as lost.
PENDING_S = 300.0


@dataclass(frozen=True)
class Pending:
    """``post_wait``'s answer when the command was sent and no ack came in time (#681). Falsy,
    so ``if not ack`` still reads "no ack"; ``seq`` is the command's sequence number (``late``).
    ``repeat``: the same command was already pending, and nothing was posted this time."""
    seq: int
    repeat: bool = False

    def __bool__(self) -> bool:
        return False

    @property
    def text(self) -> str:
        return (f"sent (seq {self.seq}) and not acknowledged yet: the game may still run it, so "
                "it is not posted again")


@dataclass(frozen=True)
class Ack:
    """One ``LLMB|v5|dll|ack|`` or ``|refused|`` line. ``posted``: the session took the command.
    ``guard``: the command's own validity check refused it (the engine, not the harness).
    ``skip``: an only-if-paused / only-if-running post found the other state. ``paused`` and
    ``speed`` (0 slowest .. 4): the clock just before the post; None when the DLL could not tell.
    ``check`` (#542): how the validity check was asked, ``wrapper`` (the engine's own, class tests
    on: a handle of the wrong class is refused) or ``raw`` (the slot itself: only a handle that
    resolves to nothing is); empty from a DLL built before it said. ``lax``: the engine's
    class-test byte read after the check, 1 at rest (on the raw path, off the main thread, it
    can catch the engine's own window and read 0); None when the DLL did not say."""
    seq: int
    posted: bool = False
    guard: bool = False
    skip: bool = False
    refused: str = ""
    paused: bool | None = None
    speed: int | None = None
    line: str = ""
    check: str = ""
    lax: int | None = None
    #: A hold's answer (#1074): how many module slots are held, and how many calls of this
    #: country's modules were held back since the game started. None on any other ack.
    held: int | None = None
    skipped: int | None = None
    #: A template command's price (#1233), in hundred-thousandths of a point of army experience:
    #: the designer's, and what the game asks of this country. None on any other ack.
    full: int | None = None
    asked: int | None = None
    #: The game's own reason when its check refused the command (#1302): the text the check
    #: wrote, the colour codes dropped, '' when it gave none or the DLL is older.
    reason: str = ""


def said(ack) -> str:
    """The game's reason for a refusal as a clause to add to one: '' when there is none.
    "#~ invalid target province" -> " (the game says: invalid target province)"."""
    text = getattr(ack, "reason", "") or ""
    text = " ".join(text.replace("#~", " ").split()).strip(" :.")
    return f" (the game says: {text})" if text else ""


@dataclass(frozen=True)
class Applied:
    """What became of a posted template command (#1233, llmb_cmd.c template_watch): the game ran it
    (``ok``) and the country's army experience fell by ``taken`` meanwhile, or the DLL stopped
    waiting (``why``). ``handle``: the template's ``(type, id)``."""
    seq: int
    ok: bool
    taken: int = 0
    full: int = 0
    asked: int = 0
    handle: tuple = (0, 0)
    why: str = ""


def parse_applied(line: str) -> Applied | None:
    """An Applied from a DLL log line; None for any other line."""
    parts = line.strip().split("|")
    if len(parts) < 6 or parts[:3] != ["LLMB", "v5", "dll"] or parts[3] not in ("applied", "unapplied"):
        return None
    kv = dict(p.split("=", 1) for p in parts[4:] if "=" in p)
    try:
        if parts[3] == "unapplied":
            return Applied(int(kv["seq"]), False, why=parts[-1])
        return Applied(int(kv["seq"]), True, int(kv["taken"]), int(kv["full"]), int(kv["asked"]),
                       (int(kv["type"]), int(kv["id"])))
    except (KeyError, ValueError):
        return None


def parse_ack(line: str) -> Ack | None:
    """An Ack from a DLL log line; None for any other line."""
    parts = line.strip().split("|")
    if len(parts) < 5 or parts[:3] != ["LLMB", "v5", "dll"] or parts[3] not in ("ack", "refused"):
        return None
    kv = dict(p.split("=", 1) for p in parts[4:] if "=" in p)
    try:
        seq = int(kv["seq"])
    except (KeyError, ValueError):
        return None
    if parts[3] == "refused":
        return Ack(seq, refused=parts[-1], line=line.strip())

    def num(key: str) -> int | None:
        try:
            return int(kv[key])
        except (KeyError, ValueError):
            return None

    paused, speed, lax = num("paused"), num("speed"), num("lax")
    check = kv.get("check", "")
    return Ack(seq, posted=num("posted") == 1, guard=num("guard") == 1, skip=num("skip") == 1,
               paused=None if paused is None or paused < 0 else bool(paused),
               speed=None if speed is None or speed < 0 else speed, line=line.strip(),
               check=check if check in VALIDATION_PATHS else "",
               lax=None if lax is None or lax < 0 else lax,
               held=num("hold"), skipped=num("skipped"),
               full=num("full"), asked=num("asked"), reason=kv.get("reason", "").strip())


#: How the DLL asks a command whether it is valid (#542).
VALIDATION_PATHS = ("wrapper", "raw")


#: Ack lines and parsed acks kept: a responder lives for a whole campaign.
ACKS_KEPT = 512


def _factory_recipe(name: str, cmd: dict, values: dict, flags: int = 0) -> Recipe:
    fields: dict[int, tuple[int, int]] = {}
    for f in cmd.get("fields", ()):
        if f.get("name") not in values and "default" not in f:
            raise ValueError(f"{name} needs {f['name']}")
        fields[int(f["offset"], 16)] = (int(f["width"]), int(values.get(f.get("name"), f.get("default", 0))))
    appends: list[tuple[int, int, int]] = []
    for a in cmd.get("appends", ()):
        names = a["fields"]
        missing = [n for n in names if n not in values]
        if missing:
            raise ValueError(f"{name} needs {', '.join(missing)}")
        columns = [v if isinstance(v, (list, tuple)) else [v] for v in (values[n] for n in names)]
        if len({len(c) for c in columns}) != 1:
            raise ValueError(f"{name}: {', '.join(names)} must list the same number of elements")
        for row in zip(*columns, strict=True):
            if len(names) == 1:
                appends.append((int(a["offset"], 16), 4, int(row[0])))
            else:                                       # a handle: {type, id}, the type in the low half
                appends.append((int(a["offset"], 16), 8,
                                (int(row[0]) & 0xFFFFFFFF) | (int(row[1]) & 0xFFFFFFFF) << 32))
    recipe = Recipe.from_factory(int(cmd["factory_rva"], 16), int(cmd["size"]), fields, flags,
                                 appends=tuple(appends))
    if cmd.get("resolve_slot") and not cmd.get("objects"):
        raise ValueError(f"{name}: a resolve goes only with objects (FLAG_RESOLVE)")
    return _with_objects(name, cmd, values, recipe) if cmd.get("objects") else recipe


def _with_objects(name: str, cmd: dict, values: dict, recipe: Recipe) -> Recipe:
    """The factory ``recipe`` with the layout's ``objects`` (#1073): fields that hold a pointer to
    a game object, or a name's symbol, which the DLL finds on the game's main thread before it
    calls the factory (llmb_cmd.c build_objects). An object's value is a state's or province's id
    or a game id (a name). One marked ``optional`` and not given stays empty, as the factory
    leaves it."""
    from dataclasses import replace

    entries = len(recipe.blob) // _FIELD.size
    blob, args = recipe.blob, []
    for obj in cmd["objects"]:
        key, kind = obj["name"], obj["kind"]
        value = values.get(key)
        if value is None or value == "":
            if obj.get("optional"):
                continue
            raise ValueError(f"{name} needs {key}")
        head = int(obj["offset"], 16) << 8
        if kind in ("state", "province"):
            ident = _whole(name, values, key, 1)
            if kind == "state":
                code, where = OBJ_STATE, (int(obj["array_offset"], 16)
                                          | int(obj["count_offset"], 16) << 16)
            else:
                code, where = OBJ_PROVINCE, int(obj["slot"])
            args += [code | head | ident << 32, 0, where]
            continue
        text = str(value)
        if not _NAME.match(text):
            raise ValueError(f"{name}: {key} {text!r} is not a game id")
        at = len(blob)
        blob += text.encode("ascii") + b"\0"
        symbol = int(obj["symbol_rva"], 16)
        if kind == "symbol":
            args += [OBJ_SYMBOL | head | at << 32, symbol, 0]
        elif kind == "mapped":
            shape = [int(obj[k], 16) for k in ("map_offset", "mask_offset", "longest_offset",
                                               "entry_size")]
            args += [OBJ_MAPPED | head | at << 32, symbol | int(obj["table_rva"], 16) << 32,
                     sum(v << 16 * i for i, v in enumerate(shape))]
        elif kind == "found":
            args += [OBJ_FOUND | head | int(obj.get("real_offset", "0x0"), 16) << 24 | at << 32,
                     int(obj["getter_rva"], 16) | int(obj["find_rva"], 16) << 32, symbol]
        elif kind == "advisor":             # #1300: the slot's name follows the advisor's
            blob += str(obj["slot"]).encode("ascii") + b"\0"
            args += [OBJ_ADVISOR | head | int(obj["country_field"], 16) << 24 | at << 32,
                     symbol | int(obj["country_rva"], 16) << 32,
                     int(obj["check_rva"], 16) | int(obj["politics_offset"], 16) << 32
                     | int(obj["list_offset"], 16) << 48 | int(obj["slot_offset"], 16) << 56]
        else:
            raise ValueError(f"{name}: no way to find {key!r} ({kind!r})")
    if not args:
        return recipe
    if len(args) > 3 * OBJECTS_MAX:
        raise ValueError(f"{name}: a recipe carries at most {OBJECTS_MAX} objects")
    if len(blob) > BLOB3_BYTES:
        raise ValueError(f"{name}: the fields and names take {len(blob)} bytes, more than {BLOB3_BYTES}")
    flags = recipe.flags | FLAG_OBJECTS
    if cmd.get("resolve_slot"):
        args += _resolve_args(name, cmd["resolve_slot"])
        flags |= FLAG_RESOLVE
    return replace(recipe, args=(entries, *args), blob=blob, flags=flags)


def _resolve_args(name: str, res: dict) -> list[int]:
    """#1447: the three arguments of FLAG_RESOLVE (llmb_cmd.c resolve_slot): the slot's RVA with
    the pointer field it fills and the symbol field it reads, then its first 16 bytes."""
    if int(res.get("slot", -1)) != RESOLVE_SLOT:
        raise ValueError(f"{name}: the DLL calls only vtable slot {RESOLVE_SLOT} to resolve")
    sig = bytes.fromhex(res["sig"])
    if len(sig) != 16:
        raise ValueError(f"{name}: the resolve slot's signature is its first 16 bytes")
    head = (int(res["rva"], 16) | int(res["pointer_offset"], 16) << 32
            | int(res["symbol_offset"], 16) << 48)
    return [head, int.from_bytes(sig[:8], "little"), int.from_bytes(sig[8:], "little")]


#: The vtable slot FLAG_RESOLVE calls (llmb_cmd.c RESOLVE_SLOT).
RESOLVE_SLOT = 8


def hold(what: str, country: int, seconds: int, *, layouts: dict | None = None,
         pe_timestamp: int | None = None, allow_static: bool = False) -> Recipe:
    """The recipe that holds the AI modules ``what`` (a key of the layouts' ``ai_modules``) of the
    country with tag index ``country`` for ``seconds``, or lets them go (0) (#1074). Nothing is
    posted: the DLL answers with an ack whose line counts the module calls it held back."""
    lay = layouts if layouts is not None else load_layouts()
    want = lay["image"]["pe_timestamp"]
    if pe_timestamp is not None and pe_timestamp != want:
        raise ValueError(f"the layouts are for PE timestamp {want}, not {pe_timestamp}")
    mod = (lay.get("ai_modules") or {}).get(what)
    if mod is None:
        raise ValueError(f"no AI modules known for {what}")
    if mod["status"] != "confirmed" and not (allow_static and mod["status"] == "static"):
        raise ValueError(f"the {what} AI modules are {mod['status']}, not confirmed in the rig")
    if not (0 < country < 2048 and 0 <= seconds <= 86400):
        raise ValueError(f"country {country} or {seconds} seconds is out of range")
    how = (int(mod["country_rva"], 16) | int(mod["owner_offset"], 16) << 32
           | int(mod["tag_offset"], 16) << 48)
    slots = [int(s["vtable_rva"], 16) | int(s["slot"]) << 32 for s in mod["slots"]]
    return Recipe(0, 0x28, (country, seconds, how, *slots), b"", FLAG_HOLD, name=f"hold {what}")


def call_hold(what: str, country: int, seconds: int, *, layouts: dict | None = None,
              allow_static: bool = False) -> Recipe:
    """The recipe that holds the AI behind the call ``what`` (a key of the layouts'
    ``call_holds``: "raids") for the country with tag index ``country`` for ``seconds``, or lets it
    go (0) (#1120). Nothing is posted. The DLL patches the call only when the call site calls that
    function and the function starts with the layout's bytes, writes it back when no country is
    held any longer, and answers with an ack: ``callhold=1|patched=1|skipped=N``."""
    lay = layouts if layouts is not None else load_layouts()
    hold = (lay.get("call_holds") or {}).get(what)
    if hold is None:
        raise ValueError(f"no call hold known for {what}")
    if hold["status"] != "confirmed" and not (allow_static and hold["status"] == "static"):
        raise ValueError(f"the {what} call hold is {hold['status']}, not confirmed in the rig")
    if not (0 < country < 2048 and 0 <= seconds <= 86400):
        raise ValueError(f"country {country} or {seconds} seconds is out of range")
    sig = bytes.fromhex(hold["target_sig"])
    if len(sig) != 8:
        raise ValueError(f"the {what} call hold's target_sig is not 8 bytes")
    where = int(hold["site_rva"], 16) | int(hold["target_rva"], 16) << 32
    return Recipe(0, 0x28, (country, seconds, where, int(hold["tag_offset"], 16)), sig,
                  FLAG_CALL_HOLD, name=f"hold {what} ai")


def call_hold_ack(line: str) -> dict | None:
    """``{"held", "patched", "skipped"}`` from a call hold's ack line, else None."""
    kv = dict(p.split("=", 1) for p in line.strip().split("|") if "=" in p)
    if "callhold" not in kv:
        return None
    try:
        return {"held": kv["callhold"] == "1", "patched": kv.get("patched") == "1",
                "skipped": int(kv.get("skipped", "0"))}
    except ValueError:
        return None


#: The AI filter's operations (#1275) and how many handles one list message carries.
AF_INSTALL, AF_LIST, AF_RELEASE, AF_REQUESTS, AF_DIRECT, AF_LOG = 1, 2, 3, 4, 5, 6
#: #1625: the most AI command lines the DLL writes a minute (the rest are counted)
AF_LOG_CAP = 600
AF_PER_CHUNK, AF_MAX = 15, 512
_AF_UNITS = {"array": 0, "one": 1, "country": 3}
#: A class's flag (#1490): its command is one plain list of units and a setting for all of them,
#: so the DLL takes the held units out of the list and the others get the order. Without it a
#: command that names a held unit is dropped whole.
AF_SPLIT = 1


def _af_units(name: str, k: dict) -> int:
    """A class's second argument: where its command keeps its units, how, and the flags."""
    if k.get("split") and k["units"] != "array":
        raise ValueError(f"{name} is split but its units are not a list")
    return (int(k["units_offset"], 16) | _AF_UNITS[k["units"]] << 16
            | (AF_SPLIT << 24 if k.get("split") else 0))


def _ai_filter_layout(lay: dict | None, allow_static: bool) -> dict:
    lay = lay if lay is not None else load_layouts()
    f = lay.get("ai_filter")
    if f is None:
        raise ValueError("no AI filter in the layouts")
    if f["status"] != "confirmed" and not (allow_static and f["status"] == "static"):
        raise ValueError(f"the AI filter is {f['status']}, not confirmed in the rig")
    return f


def ai_filter_install(*, layouts: dict | None = None, allow_static: bool = False) -> list[Recipe]:
    """The recipes that give the DLL the naval and air command classes to filter (#1275), five a
    message. Nothing is filtered until a list arrives; the DLL takes a class only when its slot 9
    holds the layout's check and the check and the AI post's call site start with its bytes."""
    f = _ai_filter_layout(layouts, allow_static)
    site = bytes.fromhex(f["post_site_sig"])
    if len(site) != 5:
        raise ValueError("the AI filter's post_site_sig is not 5 bytes")
    classes = list(f["classes"].items())
    out = []
    for at in range(0, len(classes), 5):
        args, blob = [AF_INSTALL, int(f["post_site_rva"], 16)], site + bytes(3)
        for name, k in classes[at:at + 5]:
            sig = bytes.fromhex(k["check_sig"])
            if len(sig) != 8:
                raise ValueError(f"{name}'s check_sig is not 8 bytes")
            args += [int(k["vtable_rva"], 16) | int(k["check_rva"], 16) << 32, _af_units(name, k)]
            blob += sig
        out.append(Recipe(0, 0x28, tuple(args), blob, FLAG_AI_FILTER, name="ai filter install"))
    return out


def _af_naval(name: str) -> bool:
    return not name.startswith(("CStratAir", "CDeleteAirWing", "CDeployAirWing"))


def ai_filter_log(cap: int = AF_LOG_CAP, *, classes=None, layouts: dict | None = None,
                  allow_static: bool = False) -> list[Recipe]:
    """#1625: the recipes that have the DLL log each AI command of ``classes`` (default: the naval
    ones) that reaches the filter: its class, what it names and whether it was passed, dropped or
    cut, at most ``cap`` lines a minute (0: off). Sent after the install: the DLL refuses a class it
    has not installed. Ten classes a message."""
    f = _ai_filter_layout(layouts, allow_static)
    names = list(classes) if classes is not None else [n for n in f["classes"] if _af_naval(n)]
    vts = [int(f["classes"][n]["vtable_rva"], 16) for n in names]
    return [Recipe(0, 0x28, (AF_LOG, int(cap), *vts[at:at + 10]), b"", FLAG_AI_FILTER,
                   name="ai filter log") for at in range(0, len(vts), 10)]


def ai_command_line(line: str, layouts: dict | None = None) -> dict | None:
    """#1625: a DLL line ``LLMB|v5|dll|aicmd|vt=..|verdict=..|n=..|units=..|at28=..|ms=..`` as
    ``{"class", "verdict", "n", "units": [(type, id)], "at28": (type, id), "ms"}``; a minute's
    summary ``aicmd|left_out=..|lost=..`` as ``{"left_out", "lost", "cap"}``; else None."""
    if "|aicmd|" not in line:
        return None
    kv = dict(p.split("=", 1) for p in line.strip().split("|") if "=" in p)
    try:
        if "left_out" in kv:
            return {k: int(kv[k]) for k in ("left_out", "lost", "cap")}

        def pair(x: str) -> tuple[int, int]:
            a, b = x.split(":")
            return int(a), int(b)

        vt = int(kv["vt"], 16)
        lay = layouts if layouts is not None else load_layouts()
        name = next((n for n, k in (lay.get("ai_filter") or {}).get("classes", {}).items()
                     if int(k["vtable_rva"], 16) == vt), f"vtable 0x{vt:x}")
        units = [pair(u) for u in kv.get("units", "").split(",") if u and u != "..."]
        return {"class": name, "verdict": kv["verdict"], "n": int(kv["n"]), "units": units,
                "at28": pair(kv["at28"]), "ms": int(kv["ms"])}
    except (KeyError, ValueError):
        return None


def ai_filter_direct(*, layouts: dict | None = None, allow_static: bool = False) -> list[Recipe]:
    """The recipes that give the DLL the checks the engine calls by address, past the class's slot
    (#1490): the daily theatre update's wing orders, five a message. A site is read as its
    command's class is. The DLL takes one only when it starts with the layout's bytes, calls the
    class's check and the check starts with its own; it is the DLL's while a list is held and the
    game's own call again when every country let go. No recipe when the layout has no such site."""
    f = _ai_filter_layout(layouts, allow_static)
    d = f.get("direct")
    if d is None:
        return []
    if d["status"] != "confirmed" and not (allow_static and d["status"] == "static"):
        raise ValueError(f"the AI filter's direct checks are {d['status']}, not confirmed in the rig")
    sites = list(d["sites"].items())
    out = []
    for at in range(0, len(sites), 5):
        args, blob = [AF_DIRECT], b""
        for site, s in sites[at:at + 5]:
            k = f["classes"].get(s["command"])
            if k is None or k["units"] not in ("array", "one"):
                raise ValueError(f"the direct check {site} names no class read by its units")
            sig, check = bytes.fromhex(s["site_sig"]), bytes.fromhex(k["check_sig"])
            if len(sig) != 8 or len(check) != 8:
                raise ValueError(f"the direct check {site}'s site_sig or check_sig is not 8 bytes")
            args += [int(site, 16) | int(k["check_rva"], 16) << 32, _af_units(s["command"], k)]
            blob += sig + check
        out.append(Recipe(0, 0x28, tuple(args), blob, FLAG_AI_FILTER, name="ai filter direct"))
    return out


def ai_filter_requests(*, layouts: dict | None = None, allow_static: bool = False) -> Recipe:
    """The recipe that adds the answer to a diplomatic request to the filtered classes (#1294).
    Nothing is held until a list names a sender (:func:`af_sender`)."""
    f = _ai_filter_layout(layouts, allow_static)
    q = f.get("requests")
    if q is None:
        raise ValueError("no request class in the AI filter's layout")
    if q["status"] != "confirmed" and not (allow_static and q["status"] == "static"):
        raise ValueError(f"the request filter is {q['status']}, not confirmed in the rig")
    where = 0
    for i, key in enumerate(("request_action", "action_from", "action_to", "action_kind", "action_answer")):
        where |= int(q[key], 16) << 8 * i
    return Recipe(0, 0x28, (AF_REQUESTS, int(f["post_site_rva"], 16),
                            int(q["vtable_rva"], 16) | int(q["check_rva"], 16) << 32,
                            int(q["recipient_offset"], 16) | int(q["find_rva"], 16) << 32, where),
                  bytes.fromhex(f["post_site_sig"]) + bytes(3) + bytes.fromhex(q["check_sig"])
                  + bytes.fromhex(q["find_sig"]), FLAG_AI_FILTER, name="ai filter requests")


def af_sender(country: int) -> int:
    """The list entry that holds the AI's answers to every request of the country with this tag
    index; a request's own handle in the same list lets that one through (#1294)."""
    return 0xFFFFFFFF | country << 32


def af_own(country: int) -> int:
    """The list entry that holds every AI command of a class the layout reads by country
    (``units: country``) for the country with this tag index: the AI's deploys from its stock
    (#1473). The country's own posts and the screen's pass."""
    return 0xFFFFFFFD | country << 32


def af_kind(kind: int) -> int:
    """The list entry that holds the AI's answers to every request of this kind, whoever sends it
    (#1329). Like every entry it holds for the list's own country alone."""
    return 0xFFFFFFFE | kind << 32


@dataclass(frozen=True)
class HeldRequest:
    """A diplomatic request whose answer by the game's AI the DLL holds back (#1294)."""
    to: int                      # tag indexes
    sender: int
    kind: int                    # person_requests.RESPONSES
    type: int
    id: int
    #: 0 waiting, 1 declined, 2 accepted, -1 gone
    answer: int = 0


def parse_request(line: str) -> HeldRequest | None:
    """A HeldRequest from a DLL log line; None for any other line."""
    if "|dll|request|" not in line:
        return None
    kv = dict(p.split("=", 1) for p in line.strip().split("|") if "=" in p)
    try:
        return HeldRequest(*(int(kv[k]) for k in ("to", "from", "kind", "type", "id", "answer")))
    except (KeyError, ValueError):
        return None


def ai_filter_list(country: int, handles, seconds: int, generation: int, *,
                   layouts: dict | None = None, allow_static: bool = False) -> list[Recipe]:
    """The recipes that replace country ``country``'s held units with ``handles`` ({type, id} as
    ``type | id << 32``) for ``seconds`` (#1275), fifteen a message; the DLL swaps the list in
    whole when the last message of ``generation`` arrives. An empty list is one message."""
    _ai_filter_layout(layouts, allow_static)
    hs = list(dict.fromkeys(int(h) for h in handles))
    if not (0 < country < 2048 and 0 <= seconds <= 86400 and 0 < generation <= 0xFFFFFFFF):
        raise ValueError(f"country {country}, {seconds} seconds or generation {generation} is out of range")
    if len(hs) > AF_MAX or any(not 0 < h <= 0xFFFFFFFFFFFFFFFF for h in hs):
        raise ValueError(f"at most {AF_MAX} handles, each a {{type, id}}")
    chunks = [hs[i:i + AF_PER_CHUNK] for i in range(0, len(hs), AF_PER_CHUNK)] or [[]]
    return [Recipe(0, 0x28, (AF_LIST | country << 16, seconds,
                             i | len(chunks) << 8 | len(c) << 16 | generation << 32),
                   b"".join(struct.pack("<Q", h) for h in c), FLAG_AI_FILTER, name="ai filter list")
            for i, c in enumerate(chunks)]


def ai_filter_release(country: int = 0, *, layouts: dict | None = None,
                      allow_static: bool = False) -> Recipe:
    """The recipe that gives country ``country``'s units back to the game's AI (0: every
    country's); the DLL puts the classes' own checks back when no country is held (#1275)."""
    _ai_filter_layout(layouts, allow_static)
    if not 0 <= country < 2048:
        raise ValueError(f"country {country} is out of range")
    return Recipe(0, 0x28, (AF_RELEASE | country << 16,), b"", FLAG_AI_FILTER,
                  name="ai filter release")


def ai_filter_ack(line: str) -> dict | None:
    """``{"op", "staged", "classes", "armed", "held", "blocked", "mixed", "split", "direct",
    "sites"}`` from an AI filter ack, else None. ``blocked``: the AI's posted orders dropped;
    ``mixed``: those of them that named a unit the LLM does not hold too; ``split``: the orders a
    held unit was taken out of, which went on for the others; ``direct``: the orders dropped at
    the ``sites`` direct checks (#1490). A DLL from before has none of the last four: 0."""
    kv = dict(p.split("=", 1) for p in line.strip().split("|") if "=" in p)
    if "filter" not in kv:
        return None
    try:
        return {"op": int(kv["filter"]), "staged": kv.get("staged") == "1",
                "classes": int(kv.get("classes", "0")), "armed": kv.get("armed") == "1",
                "held": int(kv.get("held", "0")), "blocked": int(kv.get("blocked", "0")),
                "mixed": int(kv.get("mixed", "0")), "split": int(kv.get("split", "0")),
                "direct": int(kv.get("direct", "0")), "sites": int(kv.get("sites", "0"))}
    except ValueError:
        return None


#: the raid outcomes in the order the game's roll tests them (0x1076220), for the words
ODDS_OUTCOMES = ("critical_success", "success", "failure", "limited_success")
_ODDS_FNS = ("israid", "resolve", "success", "disaster", "critical", "risk")


def raid_odds(raid_id: int, *, layouts: dict | None = None, allow_static: bool = False) -> Recipe:
    """The read-only query for one raid's odds (#1247): the DLL calls the game's own functions
    (the layouts' ``queries.raid_odds``) and answers ``odds=1|factors=F|risk=R|disaster=D|
    critical=C``; nothing is posted."""
    lay = layouts if layouts is not None else load_layouts()
    q = (lay.get("queries") or {}).get("raid_odds")
    if q is None:
        raise ValueError("no raid odds query in the layouts")
    if q["status"] != "confirmed" and not (allow_static and q["status"] == "static"):
        raise ValueError(f"the raid odds query is {q['status']}, not confirmed in the rig")
    if not 0 < int(raid_id) <= 0xFFFFFFFF:
        raise ValueError(f"raid {raid_id} is not an id")
    rva = [int(q[f"{n}_rva"], 16) for n in _ODDS_FNS]
    sig = b"".join(bytes.fromhex(q[f"{n}_sig"]) for n in _ODDS_FNS)
    if len(sig) != 8 * len(_ODDS_FNS):
        raise ValueError("every raid odds signature is 8 bytes")
    offs = (int(q["type_offset"], 16) | int(q["factors_offset"], 16) << 16
            | int(q["risk_offset"], 16) << 32 | int(q["phase_offset"], 16) << 48)
    args = (int(raid_id), int(q["handle_type"]), rva[0] | rva[1] << 32, rva[2] | rva[3] << 32,
            rva[4] | rva[5] << 32, offs)
    return Recipe(0, 0x28, args, sig, FLAG_ODDS, name="raid odds")


def raid_odds_ack(line: str, scale: int = 100000) -> dict | None:
    """The four outcome chances of an odds answer, as the game's roll combines its figures
    (0x1076220): success S = clamp(F + R, 0, 1 - D); critical = S * C; plain success = S - that;
    failure = D; limited success = the rest. None for any other line."""
    kv = dict(p.split("=", 1) for p in line.strip().split("|") if "=" in p)
    if kv.get("odds") != "1":
        return None
    try:
        f, rk, d, c = (int(kv[k]) for k in ("factors", "risk", "disaster", "critical"))
        raid, phase, level = int(kv["raid"]), int(kv["phase"]), int(kv["level"])
    except (KeyError, ValueError):
        return None
    d = min(max(d, 0), scale)
    s = min(max(f + rk, 0), scale - d)
    crit = s * min(max(c, 0), scale) // scale
    out = {"critical_success": crit, "success": s - crit, "failure": d,
           "limited_success": scale - s - d}
    return {"raid": raid, "phase": phase, "risk_level": level,
            "chances": {k: round(v / scale, 4) for k, v in out.items()},
            "success_or_better": round(s / scale, 4),
            "raw": {"factors": f, "risk": rk, "disaster": d, "critical": c}}


#: #1502: the raids' phases as the game numbers them (the odds query reads the same field)
RAID_PHASES = {1: "ASSEMBLING", 2: "PREPARING", 3: "PREPARED", 4: "IN_PROGRESS", 5: "ENDED"}
_SWEEP_FNS = ("israid", "resolve", "victim", "symbol_name")


def raid_sweep(first: int, count: int, country: int, *, layouts: dict | None = None,
               allow_static: bool = False) -> Recipe:
    """#1502: the read-only query for the raids aimed at ``country`` (its index) that it has
    detected, among raid ids ``first`` .. ``first + count - 1`` and on past them while raids keep
    turning up. ``first`` 0: the DLL starts from the highest raid id it has seen in this game (from
    1 before its first read), so the window needs no save. The DLL resolves each id with the
    game's own functions and names only those (``sweep=1|found=N|raids=...``); nothing else, not
    even a count of the others. Nothing is posted."""
    lay = layouts if layouts is not None else load_layouts()
    q = (lay.get("queries") or {}).get("raid_sweep")
    if q is None:
        raise ValueError("no raid sweep query in the layouts")
    if q["status"] != "confirmed" and not (allow_static and q["status"] == "static"):
        raise ValueError(f"the raid sweep query is {q['status']}, not confirmed in the rig")
    first, count, country = int(first), int(count), int(country)
    if first < 0 or not 0 < count <= int(q.get("window", 256)) or first + count > 0xFFFFFFFF:
        raise ValueError(f"raid ids {first} to {first + count - 1} are not a window")
    if not 0 < country <= 0xFFFF:
        raise ValueError(f"country {country} is not a country index")
    rva = [_hex(q, f"{n}_rva") for n in _SWEEP_FNS]
    sig = b"".join(bytes.fromhex(q[f"{n}_sig"]) for n in _SWEEP_FNS)
    if len(sig) != 8 * len(_SWEEP_FNS):
        raise ValueError("every raid sweep signature is 8 bytes")
    args = (first | count << 32,
            int(q["handle_type"]) | _hex(q, "type_symbol_offset") << 16 | country << 32,
            rva[0] | rva[1] << 32, rva[2] | rva[3] << 32,
            _hex(q, "phase_offset") | _hex(q, "detected_offset") << 16
            | _hex(q, "target_offset") << 32 | _hex(q, "type_offset") << 48,
            _hex(q, "owner_offset") | _hex(q, "owner_tag_offset") << 16
            | _hex(q, "prep_offset") << 32 | _hex(q, "days_offset") << 48,
            _hex(q, "target_province_offset") | _hex(q, "target_state_offset") << 16
            | _hex(q, "province_id_offset") << 32 | _hex(q, "state_id_offset") << 48)
    return Recipe(0, 0x28, args, sig, FLAG_ODDS | FLAG_REACH, name="raid sweep")


def raid_sweep_ack(line: str) -> list[dict] | None:
    """#1502: the detected raids on the asker from a sweep answer, each ``{raid, phase, type, by,
    province, state, prep_hours, days_launchable}`` (``by`` a country index); None for any
    other line."""
    kv = dict(p.split("=", 1) for p in line.strip().split("|") if "=" in p)
    if kv.get("sweep") != "1":
        return None
    out = []
    for entry in filter(None, kv.get("raids", "").split(";")):
        parts = entry.split(":")
        if len(parts) != 8:
            return None
        try:
            rid, phase = int(parts[0]), int(parts[1])
            by, prov, state, prep, days = (int(x) for x in parts[3:])
        except ValueError:
            return None
        out.append({"raid": rid, "phase": RAID_PHASES.get(phase, str(phase)), "type": parts[2],
                    "by": by, "province": prov or None, "state": state or None,
                    "prep_hours": prep, "days_launchable": days})
    return out


_ANSWER_FNS = ("sum", "clear", "is_ai")


def likely_answer(request: str, actor: int, target: int, *, layouts: dict | None = None,
                  allow_static: bool = False) -> Recipe:
    """The read-only query for the diplomacy screen's "they will / will not accept" and its reasons
    (#1475): the request as ``CDiplomaticActionCommand`` sends it, never posted, and the engine's
    own functions for the sum (the layouts' ``queries.likely_answer``). Whether the request itself
    may be sent yet (its action's status) does not matter here."""
    lay = layouts if layouts is not None else load_layouts()
    q = (lay.get("queries") or {}).get("likely_answer")
    if q is None:
        raise ValueError("no likely answer query in the layouts")
    if q["status"] != "confirmed" and not (allow_static and q["status"] == "static"):
        raise ValueError(f"the likely answer query is {q['status']}, not confirmed in the rig")
    base = recipe_for("CDiplomaticActionCommand", layouts=lay, allow_static=True, action=request,
                      actor=actor, target=target)
    sig = b"".join(bytes.fromhex(q[f"{n}_sig"]) for n in _ANSWER_FNS)
    if len(sig) != 8 * len(_ANSWER_FNS):
        raise ValueError("every likely answer signature is 8 bytes")
    blob = struct.pack("<5I4H", *(_hex(q, f"{n}_rva") for n in (*_ANSWER_FNS, "list_alloc", "need")),
                       _hex(q, "enough_slot"), _hex(q, "action_offset"), _hex(q, "target_offset"), 0) + sig
    return Recipe(base.ctor_rva, base.size, base.args, blob, FLAG_ACTION | FLAG_ANSWER, name="likely answer")


def likely_answer_ack(line: str) -> dict | None:
    """``{"can", "why", "human", "total", "need", "reasons": [(value, is a factor, text)]}`` from an
    answer to :func:`likely_answer`; None for any other line."""
    kv = dict(p.split("=", 1) for p in line.strip().split("|") if "=" in p)
    if kv.get("answer") != "1":
        return None
    if kv.get("can") != "1":
        return {"can": False, "why": kv.get("reason", "").strip(), "human": False, "reasons": []}
    if kv.get("human") == "1":
        return {"can": True, "why": "", "human": True, "reasons": []}
    try:
        reasons = []
        for i in range(int(kv["n"])):
            if f"r{i}" not in kv:           # the DLL's line holds only so many
                break
            value, _, text = kv[f"r{i}"].partition(" ")
            reasons.append((int(value.rstrip("%")), value.endswith("%"), text.strip()))
        return {"can": True, "why": "", "human": False, "yes": kv["yes"] == "1", "total": int(kv["total"]),
                "need": int(kv["need"]), "reasons": reasons}
    except (KeyError, ValueError):
        return None


#: #1256: where a reach plan's tail starts in the blob (the names must end before it), as in
#: llmb_cmd.c REACH_TAIL; and the reach verdicts the DLL gives, with the words for each
REACH_TAIL = 72
REACH_WHY = {"no_path": "the game finds no path from the source to the target",
             "max_distance": "the path is longer than the raid type's max_distance",
             "range": "the path is longer than the unit's range"}


def _reach_query(layouts: dict | None, allow_static: bool) -> dict:
    lay = layouts if layouts is not None else load_layouts()
    q = (lay.get("queries") or {}).get("raid_reach")
    if q is None:
        raise ValueError("no raid reach query in the layouts")
    if q["status"] != "confirmed" and not (allow_static and q["status"] == "static"):
        raise ValueError(f"the raid reach query is {q['status']}, not confirmed in the rig")
    return q


def _hex(q: dict, key: str) -> int:
    return int(q[key], 16)


def raid_reach(raid_id: int, *, layouts: dict | None = None, allow_static: bool = False) -> Recipe:
    """The read-only reach query for one of the country's raids (#1256): the DLL reads the path
    length, the type's max_distance and the unit's range with the game's functions (the layouts'
    ``queries.raid_reach``) and answers ``reach=1|verdict=...``; nothing is posted."""
    q = _reach_query(layouts, allow_static)
    if not 0 < int(raid_id) <= 0xFFFFFFFF:
        raise ValueError(f"raid {raid_id} is not an id")
    fns = ("israid", "resolve", "path", "range", "country")
    rva = [_hex(q, f"{n}_rva") for n in fns]
    sig = b"".join(bytes.fromhex(q[f"{n}_sig"]) for n in fns)
    if len(sig) != 8 * len(fns):
        raise ValueError("every raid reach signature is 8 bytes")
    offs = (_hex(q, "source_offset") | _hex(q, "target_offset") << 16
            | _hex(q, "unit_offset") << 32 | _hex(q, "type_offset") << 48)
    offs2 = (_hex(q, "max_flag_offset") | _hex(q, "max_value_offset") << 16
             | _hex(q, "owner_offset") << 32 | _hex(q, "owner_tag_offset") << 48)
    args = (int(raid_id), int(q["handle_type"]), rva[0] | rva[1] << 32, rva[2] | rva[3] << 32,
            rva[4], offs, offs2)
    return Recipe(0, 0x28, args, sig, FLAG_REACH, name="raid reach")


def raid_reach_plan(*, layouts: dict | None = None, allow_static: bool = False, **values) -> Recipe:
    """The reach query for a plan not yet posted (#1256): the raid recipe ``values`` make
    (``_raid_recipe``, the same objects the DLL would find for the raid), with the reach
    functions after the names; nothing is built or posted."""
    lay = layouts if layouts is not None else load_layouts()
    q = _reach_query(lay, allow_static)
    raid = recipe_for("CCreateRaidCommand", layouts=lay, allow_static=allow_static, **values)
    if len(raid.blob) > REACH_TAIL:
        raise ValueError(f"the raid's names take {len(raid.blob)} bytes, more than {REACH_TAIL} "
                         "for a reach query")
    tail = struct.pack("<IIIHH", _hex(q, "path_rva"), _hex(q, "range_rva"), _hex(q, "country_rva"),
                       _hex(q, "max_flag_offset"), _hex(q, "max_value_offset"))
    tail += b"".join(bytes.fromhex(q[f"{n}_sig"]) for n in ("path", "range", "country"))
    blob = raid.blob.ljust(REACH_TAIL, b"\0") + tail
    return Recipe(0, 0x28, raid.args, blob, FLAG_REACH | FLAG_RAID, name="raid reach")


def raid_reach_ack(line: str, scale: int = 100000) -> dict | None:
    """A reach answer: ``in_reach`` True or False, or None when not checked (a source the
    pathfinder measures), with the path length, max_distance and the unit's range in the game's
    distance units (the raw fixed-point numbers / ``scale``, the unit max_distance is written in;
    not yet compared with the screen) and why. None for any other line."""
    kv = dict(p.split("=", 1) for p in line.strip().split("|") if "=" in p)
    if kv.get("reach") != "1":
        return None
    try:
        out = {"raid": int(kv["raid"])} if "raid" in kv else {"plan_target": int(kv["plan"])}
        out["source"] = int(kv["source"])
        if kv.get("unchecked"):
            return {**out, "in_reach": None,
                    "why": "not checked: this source's path is measured by the game's pathfinder, "
                           "which the harness does not call"}
        verdict = kv["verdict"]
        length, maxv, rng = int(kv["length"]), int(kv["max"]), int(kv["range"])
        maxset, rangeok, pathok = kv["maxset"] == "1", kv["rangeok"] == "1", kv["pathok"] == "1"
    except (KeyError, ValueError):
        return None
    if verdict not in ("in", *REACH_WHY):
        return None
    out.update(in_reach=verdict == "in", verdict=verdict,
               length=round(length / scale, 1) if pathok else None,
               max_distance=round(maxv / scale, 1) if maxset else None,
               unit_range=round(rng / scale, 1) if rangeok else None,
               raw={"length": length, "max": maxv, "range": rng})
    if verdict != "in":
        out["why"] = REACH_WHY[verdict]
    return out


def recipe_version(transport) -> int:
    """The newest recipe version the DLL behind ``transport`` takes: what it logged (the v3 DLL
    writes ``llmb_cmd recipe v3``), 2 for a DLL or transport that says nothing."""
    ask = getattr(transport, "recipe_version", None)
    return int(ask()) if callable(ask) else 2


def validation(transport) -> str:
    """What the DLL behind ``transport`` was built with (#542): ``wrapper`` when it logged that
    the engine's own validity wrapper is compiled in, else ``raw`` (a DLL built before #542, one
    for an image where the wrapper was not found, or a transport that says nothing). ``wrapper``
    here is necessary, not sufficient: the DLL takes the wrapper only on the engine's main
    thread, decided per post. What tells that a wrong-class handle is refused is an ack with
    ``check == "wrapper"``, which a state read gives without posting
    (:meth:`CommandChannel.class_tests_on`). The raw check refuses only a handle that resolves
    to nothing, and a wrong-class handle can crash the game inside it (#537)."""
    ask = getattr(transport, "validation", None)
    got = ask() if callable(ask) else "raw"
    return got if got in VALIDATION_PATHS else "raw"


class Transport(Protocol):
    def inject(self, dll: Path) -> None: ...
    def signatures_matched(self) -> bool | None: ...   # None: not known yet (no log line)
    # optional: recipe_version() -> int, the newest recipe the injected DLL takes (2 when absent)
    # optional: validation() -> "wrapper" | "raw", how the DLL asks the validity check (#542)
    def send(self, message: bytes) -> None: ...
    def acks(self) -> list[str]: ...                    # new 'LLMB|v5|dll|ack|' / '|refused|' lines


#: Commands the rate limit never holds back: the clock's (a hold must pause and resume on time)
#: and the state query, which posts nothing.
UNGATED = frozenset({"CPauseGame", "CSetGameSpeedCommand"})


def exempt(recipe: Recipe) -> bool:
    return bool(recipe.flags & FLAG_STATE) or recipe.name in UNGATED


def lets_go(recipe: Recipe) -> bool:
    """Whether ``recipe`` gives something back to the game's AI: a hold for 0 seconds, or the AI
    filter's release."""
    if recipe.flags & (FLAG_HOLD | FLAG_CALL_HOLD):
        return len(recipe.args) > 1 and recipe.args[1] == 0
    return bool(recipe.flags & FLAG_AI_FILTER and recipe.args and recipe.args[0] & 0xFFFF == AF_RELEASE)


def unqueued(recipe: Recipe) -> bool:
    """The posts that never wait for the rate limit (#1521), besides the ``exempt`` ones: the
    reads, which a chat turn may be waiting for and which post no command; what gives a hold back,
    at a stop above all; and the save request, which is sent with the session's save lock held
    (save_guard, which also spaces them)."""
    return (exempt(recipe) or bool(recipe.flags & (FLAG_ODDS | FLAG_REACH | FLAG_ANSWER))
            or recipe.name == "CAutosave" or lets_go(recipe))


#: The flags of the recipes that post no command into the game: the state read, the holds and the
#: filter of the game's AI, the raid reads.
NO_COMMAND = FLAG_STATE | FLAG_HOLD | FLAG_CALL_HOLD | FLAG_ODDS | FLAG_REACH | FLAG_AI_FILTER


#: The flags of the posts that keep a hold or the AI filter going: they take turns with the orders
#: (multi_llm.CommandGate).
UPKEEP = FLAG_HOLD | FLAG_CALL_HOLD | FLAG_AI_FILTER


#: #1568: the most blob bytes a journal line carries (a long unit list is cut, and says so)
JOURNAL_BLOB_BYTES = 512


def journal_detail(recipe: Recipe) -> dict:
    """#1568: what a post carried, for the session's command journal, so that a run's record
    says which units and values each command named (U1459T could not tell whether FRA wing
    705's interception came from the harness's own post: the journal kept only the name).
    Factory mode: each field as ``{offset: value}`` (an array append as ``+offset``); else the
    arguments and the blob in hex."""
    out: dict = {"flags": recipe.flags}
    if recipe.flags & FLAG_FACTORY:
        fields: dict[str, list[int] | int] = {}
        for at in range(0, len(recipe.blob) - _FIELD.size + 1, _FIELD.size):
            off, op, value = _FIELD.unpack_from(recipe.blob, at)
            if op in (OP_APPEND4, OP_APPEND8):
                fields.setdefault(f"+{off:#x}", []).append(value)
            elif op == OP_HIGH:
                items = fields.get(f"+{off:#x}")
                if isinstance(items, list) and items:
                    items[-1] |= value << 32
            else:
                fields[f"{off:#x}"] = value
        out["fields"] = fields
        return out
    out["args"] = ["user" if a is USER else f"blob@{a.offset}" if isinstance(a, Blob) else a
                   for a in recipe.args]
    if recipe.blob:
        out["blob"] = recipe.blob[:JOURNAL_BLOB_BYTES].hex()
        if len(recipe.blob) > JOURNAL_BLOB_BYTES:
            out["blob_bytes"] = len(recipe.blob)
    return out


def changes(recipe: Recipe) -> bool:
    """Whether a post of ``recipe`` can change what a save shows of a country's own (#1455): any
    command but the clock's and the save itself, and none of the recipes that post no command."""
    return not recipe.flags & NO_COMMAND and recipe.name not in UNGATED and recipe.name != "CAutosave"


class NotReady(RuntimeError):
    """The channel cannot post yet (not injected, signatures unmatched, or the DLL not ready)."""


class DllRefused(NotReady):
    """The DLL cannot be used in this game at all (#707): it said its signatures did not match,
    or it could not install its hook, or this is not Windows. Loading it again into the same
    process changes nothing, so ``Link`` remembers the verdict for that PID."""


@dataclass
class CommandChannel:
    transport: Transport
    dll: Path
    _injected: bool = False
    _acks: list[str] = field(default_factory=list)
    #: The last sequence number used. ``connect`` starts it at ``seq_base()``, this process's
    #: own, so several processes posting into one game (a responder per LLM country) never read
    #: each other's acks as theirs.
    _seq: int = 0
    _seen: dict[int, Ack] = field(default_factory=dict)
    #: One process posts from several threads (the plan job, the decision desk, a tool call).
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)
    #: The session's rate limit and journal (multi_llm.CommandGate, #576): set by Link for the
    #: responder's country. None: no limit (a probe, a test).
    gate: object = field(default=None, repr=False, compare=False)
    #: Sequence numbers whose ack did not come within the wait and is still wanted (``late``).
    _late: set[int] = field(default_factory=set)
    #: seq -> what became of a posted template command (#1233), until it is asked for.
    _applied: dict[int, Applied] = field(default_factory=dict, repr=False, compare=False)
    #: requests the DLL reported and nobody took yet (#1294), oldest first
    _requests: list[HeldRequest] = field(default_factory=list, repr=False, compare=False)
    #: #681: a command whose ack did not come in time is still queued in the DLL (it drains its
    #: queue on the next frame). The same command (its packed bytes, seq 0) -> (seq, when):
    #: posting it again first asks ``late(seq)``.
    _pending: dict[bytes, tuple[int, float]] = field(default_factory=dict, repr=False,
                                                     compare=False)

    def adopt(self) -> None:
        """The DLL is already in this game (another process loaded it): post without injecting."""
        attach = getattr(self.transport, "attach", None)
        if attach is not None:
            attach()
        self._injected = True

    def open(self) -> None:
        self.transport.inject(self.dll)
        self._injected = True

    def ready(self) -> bool:
        """Injected and the DLL reported its signatures matched the running image."""
        return self._injected and self.transport.signatures_matched() is True

    def post(self, recipe: Recipe) -> int:
        """Send one command and return its sequence number (the ``seq=`` of its ack line) when the
        DLL is ready; otherwise ``NotReady`` is raised and nothing is sent, so the caller can fall
        back to the mod/steer route."""
        if not self._injected:
            raise NotReady("not injected")
        matched = self.transport.signatures_matched()
        if matched is False:
            raise NotReady("the DLL's signatures did not match the running image (stale build)")
        if matched is None:
            raise NotReady("the DLL has not reported ready yet")
        if recipe.wire > recipe_version(self.transport):
            # a DLL built before v3 reads 128 bytes: a longer message ends its pipe session
            raise NotReady(f"the injected DLL takes recipe v{recipe_version(self.transport)}, "
                           f"this command needs v{recipe.wire} (rebuild and relaunch)")
        gate = self.gate if not exempt(recipe) else None
        if gate is not None and not unqueued(recipe):
            from .multi_llm import RateLimited

            try:
                gate.take(recipe.name, upkeep=bool(recipe.flags & UPKEEP))
            except RateLimited as exc:     # held back: the caller keeps the route it had
                raise NotReady(str(exc)) from exc
        with self._lock:
            seq = self._seq = ((self._seq + 1) & 0xFFFFFFFF) or 1      # a uint32 in the recipe
            self.transport.send(recipe.pack(seq))
        if changes(recipe):
            # #1455: the read before an order never takes a save asked for before this post. The
            # DLL takes its messages in order, so a save sent after this one is written after it
            from . import save_guard

            save_guard.posted()
        if gate is not None:
            try:
                gate.record(seq, recipe.name, journal_detail(recipe))
            except OSError:
                pass
        return seq

    def deliver(self) -> list[str]:
        """New ack lines the DLL has logged since the last call."""
        with self._lock:
            fresh = self.transport.acks()
            self._acks.extend(fresh)
            for line in fresh:
                ack = parse_ack(line)
                if ack is not None:
                    self._seen[ack.seq] = ack
                asked = parse_request(line)
                if asked is not None:
                    self._requests = [*self._requests[-ACKS_KEPT:], asked]
                done = parse_applied(line)
                if done is not None:
                    self._applied[done.seq] = done
                    for old in list(self._applied)[:-ACKS_KEPT]:
                        del self._applied[old]
            del self._acks[:-ACKS_KEPT]
            for seq in list(self._seen)[:-ACKS_KEPT]:      # other processes' acks, never asked for
                if seq not in self._late:
                    del self._seen[seq]
        return fresh

    def post_wait(self, recipe: Recipe, timeout: float = 5.0, *, sleep=time.sleep,
                  clock=time.monotonic, lost: list | None = None) -> Ack | Pending:
        """Post one command and wait for its own ack line. ``Pending(seq)`` (falsy) when none came
        within ``timeout`` (the game is in a menu or on a loading screen: the DLL drains its queue
        only while frames are drawn): the command was sent and may still run, so it is not "not
        sent" (#681). Posting the same command again while it is pending asks ``late(seq)``
        first: its late ack is returned, or ``Pending`` again, and nothing is posted twice. After
        PENDING_S with no ack it is taken as lost and posted again. Raises NotReady as ``post``
        does. ``lost``: a list that gets the sequence number of a command whose ack did not come."""
        key = recipe.pack(0) if not exempt(recipe) else None
        if key is not None:
            with self._lock:
                waiting = self._pending.get(key)
            if waiting is not None:
                seq, since = waiting
                ack = self.late(seq)
                if ack is not None:
                    with self._lock:
                        self._pending.pop(key, None)
                    return ack
                if clock() - since < PENDING_S:
                    return Pending(seq, repeat=True)
                self.forget(seq)                 # never taken: post it again
                with self._lock:
                    self._pending.pop(key, None)
        seq = self.post(recipe)
        deadline = clock() + timeout
        while True:
            self.deliver()
            ack = self._seen.pop(seq, None)
            if ack is not None:
                return ack
            if clock() >= deadline:
                with self._lock:
                    self._late.add(seq)
                    if key is not None:
                        self._pending[key] = (seq, clock())
                if lost is not None:
                    lost.append(seq)
                return Pending(seq)
            sleep(0.005)

    def late(self, seq: int) -> Ack | None:
        """The ack of a command ``post_wait`` gave up on, once the DLL has logged it. The DLL
        takes its messages in order: a later command acknowledged while this one is not means
        this one was never taken."""
        self.deliver()
        with self._lock:
            ack = self._seen.pop(seq, None)
            if ack is not None:
                self._late.discard(seq)
        return ack

    def applied(self, seq: int) -> Applied | None:
        """What became of the template command ``seq``, once the DLL has said (#1233)."""
        self.deliver()
        with self._lock:
            return self._applied.pop(seq, None)

    def requests(self, country: int) -> list[HeldRequest]:
        """What the DLL said since the last call of the requests to ``country`` (#1294)."""
        self.deliver()
        with self._lock:
            mine = [r for r in self._requests if r.to == country]
            self._requests = [r for r in self._requests if r.to != country]
        return mine

    def forget(self, seq: int) -> None:
        with self._lock:
            self._late.discard(seq)
            self._seen.pop(seq, None)

    def state(self, timeout: float = 5.0, **kw) -> Ack | None:
        """The clock as the DLL reads it now (``paused``, ``speed``); nothing is posted. None when
        no answer came in time."""
        return self.post_wait(STATE, timeout, **kw) or None

    def class_tests_on(self, timeout: float = 5.0, **kw) -> bool:
        """Whether a post made now is validated through the engine's wrapper, so a handle of the
        wrong class is refused (#542): the DLL's own answer to a state read, which posts nothing.
        False for a DLL that does not say, one on the raw path, and no answer."""
        ack = self.state(timeout, **kw)
        return bool(ack) and ack.check == "wrapper"


# --- the live Windows transport (CreateRemoteThread + named pipe + the DLL log) -------------------
#
# Exercised only in the rig (live probes P2/P3). It reuses memchannel's gate: a PID must be a live
# ``game`` row in a pids.json, and the save must be text and non-ironman, before anything is
# injected. The channel logic above is what the offline tests cover.

_ACK_LINES = ("|dll|ack|", "|dll|refused|", "|dll|applied|", "|dll|unapplied|", "|dll|request|")


class DllLog:
    """The DLL's log, read from where it ended when this object was made: the DLL appends, so a
    'ready' line from an earlier game can never make this one look ready. With ``pid``, only the
    verdict lines for that game count (the ready line names its pipe ``llmb-cmd-<pid>``, a refusal
    ends ``(pid <pid>)``), and the newest one wins."""

    def __init__(self, path: Path, pid: int | None = None):
        self.path = Path(path)
        self.pid = pid
        self.start = self.path.stat().st_size if self.path.exists() else 0
        self.pos = self.start
        # The verdict lines read so far. The log grows by a line per command (263 KB over
        # rehearsal 9) and both answers below are asked before every post: only what was
        # appended since the last call is read (#481).
        self._scan_lock = threading.Lock()
        self._scan_from: int | None = None
        self._scanned = self.start
        self._verdict: bool | None = None
        self._v3 = 0                    # the newest recipe version this game's DLL logged; 0: none

    def _mine(self, line: str) -> bool:
        return self.pid is None or (line.endswith(f"llmb-cmd-{self.pid}")
                                    or line.endswith(f"(pid {self.pid})"))

    def _judge(self, lines, verdict: bool | None, v3: int) -> tuple[bool | None, int]:
        mine = f" (pid {self.pid})" if self.pid is not None else ""
        for line in lines:
            line = line.strip()
            for n in (3, 4, 5):
                if f"llmb_cmd recipe v{n}{mine}" in line:
                    v3 = max(v3, n)
            if not self._mine(line):
                continue
            if "already loaded" in line:
                verdict = verdict is True
            elif "signatures did not match" in line or "doing nothing" in line:
                verdict = False
            elif "ready: signatures matched" in line:
                verdict = True
        return verdict, v3

    def _scan(self) -> tuple[bool | None, int]:
        """``(verdict, recipe version or 0)`` over the log from ``start``: the complete lines are
        judged once and kept, a half-written last line is judged again on every call."""
        with self._scan_lock:
            if self._scan_from != self.start:               # first call, or ``start`` was moved
                self._scan_from, self._scanned = self.start, self.start
                self._verdict, self._v3 = None, 0
            try:
                with open(self.path, "rb") as fh:
                    if fh.seek(0, 2) < self._scanned:       # a shorter file: another log
                        self._scanned, self._verdict, self._v3 = self.start, None, 0
                    fh.seek(self._scanned)
                    chunk = fh.read()
            except OSError:
                return None, 0
            end = chunk.rfind(b"\n") + 1
            self._scanned += end
            self._verdict, self._v3 = self._judge(
                chunk[:end].decode("utf-8", errors="replace").splitlines(), self._verdict, self._v3)
            return self._judge(chunk[end:].decode("utf-8", errors="replace").splitlines(),
                               self._verdict, self._v3)

    def signatures_matched(self) -> bool | None:
        """True once the DLL wrote its ready line, False if it refused (another image), None before
        it said anything. A second copy standing down ("already loaded") is a refusal on its own,
        and changes nothing after the first copy's ready line: that copy is still there (#481,
        two responders attaching to one game)."""
        return self._scan()[0]

    def recipe_version(self) -> int:
        """The newest version this game's DLL logged (``llmb_cmd recipe v3 (pid N)``, ``... v4``),
        else 2."""
        return max(2, self._scan()[1])

    def validation(self) -> str:
        """``wrapper`` when this game's DLL logged ``llmb_cmd validation wrapper (pid N)`` (the
        wrapper is compiled in; whether a post takes it is in each ack), else ``raw`` (it said
        raw, or it is a build from before #542 and said nothing)."""
        if not self.path.exists():
            return "raw"
        with open(self.path, "rb") as fh:
            fh.seek(self.start)
            text = fh.read().decode("utf-8", errors="replace")
        want = "llmb_cmd validation wrapper" + (f" (pid {self.pid})" if self.pid is not None else "")
        return "wrapper" if any(want in line for line in text.splitlines()) else "raw"

    def acks(self) -> list[str]:
        """New complete ``|dll|ack|``, ``|dll|refused|``, ``|dll|applied|``, ``|dll|unapplied|`` and
        ``|dll|request|`` lines since the last call."""
        if not self.path.exists():
            return []
        with open(self.path, "rb") as fh:
            fh.seek(self.pos)
            chunk = fh.read()
        end = chunk.rfind(b"\n") + 1                     # a half-written last line waits
        self.pos += end
        text = chunk[:end].decode("utf-8", errors="replace")
        return [ln.strip() for ln in text.splitlines() if any(w in ln for w in _ACK_LINES)]


class WindowsTransport:
    """Injects llmb_cmd.dll into one game process and talks to it. Windows only."""

    def __init__(self, pid: int, *, pid_files, save, log_dir: Path):
        from . import memchannel

        memchannel.open_game(pid, pid_files=pid_files, save=save).close()  # gate; raises Refused
        self.pid = pid
        self.pipe_name = rf"\\.\pipe\llmb-cmd-{pid}"
        self.log = Path(log_dir) / "llmb_cmd.log"   # the DLL writes it beside itself
        self._log = DllLog(self.log, pid)

    def inject(self, dll: Path, *, kernel32=None, last_error=None) -> None:
        """LoadLibraryW(dll) in the game by a remote thread. ``kernel32`` and ``last_error`` are
        for tests (fakes of the Win32 calls); by default the real kernel32."""
        import ctypes

        if kernel32 is None:
            if not on_windows():
                raise DllRefused("the command DLL is a Windows build: it is injected only into "
                                 "hoi4.exe on Windows (--command-dll does nothing here)")
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            last_error = ctypes.get_last_error
        last_error = last_error or (lambda: 0)
        k = kernel32
        # ctypes' own types, not wintypes (which does not import everywhere): HANDLE and every
        # address are pointer-sized, DWORD 32 bits. Without these, ctypes passes and returns C ints
        # and a 64-bit handle or address is truncated.
        handle, dword, size_t, void_p = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_size_t, ctypes.c_void_p
        k.OpenProcess.restype = handle
        k.OpenProcess.argtypes = (dword, ctypes.c_int, dword)
        k.GetModuleHandleW.restype = handle
        k.GetModuleHandleW.argtypes = (ctypes.c_wchar_p,)
        k.GetProcAddress.restype = void_p
        k.GetProcAddress.argtypes = (handle, ctypes.c_char_p)
        k.VirtualAllocEx.restype = void_p
        k.VirtualAllocEx.argtypes = (handle, void_p, size_t, dword, dword)
        k.VirtualFreeEx.restype = ctypes.c_int
        k.VirtualFreeEx.argtypes = (handle, void_p, size_t, dword)
        k.WriteProcessMemory.restype = ctypes.c_int
        k.WriteProcessMemory.argtypes = (handle, void_p, ctypes.c_char_p, size_t,
                                         ctypes.POINTER(size_t))
        k.CreateRemoteThread.restype = handle
        k.CreateRemoteThread.argtypes = (handle, void_p, size_t, void_p, void_p, dword, void_p)
        k.WaitForSingleObject.restype = dword
        k.WaitForSingleObject.argtypes = (handle, dword)
        k.GetExitCodeThread.restype = ctypes.c_int
        k.GetExitCodeThread.argtypes = (handle, ctypes.POINTER(dword))
        k.CloseHandle.restype = ctypes.c_int
        k.CloseHandle.argtypes = (handle,)
        proc = k.OpenProcess(0x0002 | 0x0008 | 0x0010 | 0x0020 | 0x0400, False, self.pid)
        if not proc:
            raise NotReady(f"OpenProcess({self.pid}) failed: {last_error()}")
        remote = None
        try:
            path = str(dll).encode("utf-16-le") + b"\0\0"
            remote = k.VirtualAllocEx(proc, None, len(path), 0x3000, 0x04)
            if not remote:
                raise NotReady(f"VirtualAllocEx failed: {last_error()}")
            written = size_t(0)
            if (not k.WriteProcessMemory(proc, remote, path, len(path), ctypes.byref(written))
                    or written.value != len(path)):
                raise NotReady(f"WriteProcessMemory wrote {written.value} of {len(path)} bytes: "
                               f"{last_error()}")
            load = k.GetProcAddress(k.GetModuleHandleW("kernel32"), b"LoadLibraryW")
            if not load:
                raise NotReady(f"LoadLibraryW not found: {last_error()}")
            thread = k.CreateRemoteThread(proc, None, 0, load, remote, 0, None)
            if not thread:
                raise NotReady(f"CreateRemoteThread failed: {last_error()}")
            try:
                if k.WaitForSingleObject(thread, 10000) != 0:          # not WAIT_OBJECT_0
                    # LoadLibraryW may still be reading the path: the block stays (one per game)
                    remote = None
                    raise NotReady(f"LoadLibraryW in PID {self.pid} did not finish within 10 s")
                code = dword(0)
                if not k.GetExitCodeThread(thread, ctypes.byref(code)):
                    raise NotReady(f"GetExitCodeThread failed: {last_error()}")
                if code.value == 0:      # the thread's exit code is LoadLibraryW's module, cut to 32 bits
                    raise NotReady(f"LoadLibraryW({dll}) failed in PID {self.pid}")
            finally:
                k.CloseHandle(thread)
        finally:
            if remote:
                k.VirtualFreeEx(proc, remote, 0, 0x8000)              # MEM_RELEASE
            k.CloseHandle(proc)

    def attach(self) -> None:
        """The DLL was injected earlier in this game: judge readiness from its whole log and read
        acks from now on."""
        self._log.start = 0
        self._log.pos = self.log.stat().st_size if self.log.exists() else 0

    def fresh(self) -> None:
        """Judge readiness only from what the DLL logs from now on."""
        self._log.start = self._log.pos = self.log.stat().st_size if self.log.exists() else 0

    def signatures_matched(self) -> bool | None:
        return self._log.signatures_matched()

    def recipe_version(self) -> int:
        return self._log.recipe_version()

    def validation(self) -> str:
        return self._log.validation()

    def send(self, message: bytes) -> None:
        """One message, the pipe opened and closed around it: the DLL's pipe serves one client at a
        time, and a responder per LLM country shares it. Busy (another client, or the DLL between
        two clients) is retried for a second."""
        deadline = time.monotonic() + 1.0
        while True:
            try:
                with open(self.pipe_name, "wb", buffering=0) as pipe:
                    pipe.write(message)
                return
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)

    def acks(self) -> list[str]:
        return self._log.acks()


# --- finding, building and attaching the DLL -------------------------------------------------------

#: Set to a built llmb_cmd.dll, or to ``build`` to compile one for the installed game on demand.
#: Unset (the default): the command route is off and nothing is injected.
ENV = "HOI4_COMMAND_DLL"
DLL_SOURCE = bundle.root() / "mod" / "command_dll"


def build_dll(exe: Path, root: Path, *, cc: str | None = None, run=None) -> Path | None:
    """The DLL for ``exe`` under ``root`` (never the game install): the ready-made one when it was
    built for this exact executable (shipped_dll.py; not when a compiler is named in ``cc``), else
    one built here and reused while the executable and the DLL's source are unchanged. None when it
    cannot be built here (no source tree, no compiler, or the build failed): the caller stays on
    the mod route."""
    import hashlib
    import shutil
    import subprocess
    import sys

    exe, script = Path(exe), DLL_SOURCE / "build.py"
    if exe.is_file() and cc is None:
        from . import shipped_dll

        ready = shipped_dll.install(exe, Path(root))
        if ready is not None:
            return ready
    if not exe.is_file() or not script.is_file():
        return None
    stat = exe.stat()
    digest = hashlib.sha256(f"{stat.st_size}:{stat.st_mtime_ns}".encode())
    for source in dll_sources():
        digest.update(source.read_bytes())
    key = digest.hexdigest()[:16]
    out = Path(root) / "cmd_dll" / key
    dll = out / "llmb_cmd.dll"
    if dll.is_file():
        return dll
    # Built beside its final folder and moved there whole: a build cut short (Ctrl+C, a crash)
    # used to leave a partial llmb_cmd.dll under the key, reused from then on (#707).
    building = out.with_name(f"{key}.building-{os.getpid()}")
    shutil.rmtree(building, ignore_errors=True)
    argv = ([sys.executable, str(script), "--exe", str(exe), "--out", str(building)]
            + (["--cc", cc] if cc else []))
    try:
        done = (run or subprocess.run)(argv, capture_output=True, text=True, timeout=300)
        if getattr(done, "returncode", 1) != 0 or not (building / "llmb_cmd.dll").is_file():
            return None
        shutil.rmtree(out, ignore_errors=True)          # a folder with no DLL in it, if any
        os.replace(building, out)
    except (OSError, subprocess.SubprocessError):
        return dll if dll.is_file() else None           # another process built it meanwhile
    finally:
        shutil.rmtree(building, ignore_errors=True)
    return dll if dll.is_file() else None


def compiler(environ=None) -> str | None:
    """The C compiler build.py would use (its ``locate_cc``: $LLMB_CC, clang on PATH, a common
    llvm-mingw or MSYS2 install), or None: why a build failed, said in one line."""
    import importlib.util

    script = DLL_SOURCE / "build.py"
    if not script.is_file():
        return None
    spec = importlib.util.spec_from_file_location("llmb_dll_build", script)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
        return module.locate_cc(None, environ)
    except Exception:  # noqa: BLE001 - the reason line only
        return None


def dll_sources() -> list[Path]:
    """Every file the built DLL depends on besides the executable. ``cmdmap.py`` is one:
    gen_signatures.py derives each address through it, so a fix there must rebuild (#707)."""
    from . import cmdmap

    return [DLL_SOURCE / "llmb_cmd.c", DLL_SOURCE / "gen_signatures.py", DLL_SOURCE / "build.py",
            Path(cmdmap.__file__)]


def seq_base() -> int:
    """Where a process's sequence numbers start: 12 bits of its PID (Windows PIDs are multiples
    of 4), 8 random bits, 12 to count in (a uint32 in the recipe)."""
    return ((os.getpid() >> 2 & 0xFFF) << 20) | (os.urandom(1)[0] << 12) | 1


#: Seconds a game process must have run before the DLL is loaded into it (:func:`starting`).
SETTLE_S = 60.0
#: The smallest window that counts as the game's own (the DLL's helper window is 8 by 8).
_GAME_WINDOW = (640, 480)


def on_windows() -> bool:
    return os.name == "nt"


def process_started(pid: int) -> float | None:
    """When process ``pid`` was created, in epoch seconds; None when it cannot be read (gone,
    no access, a platform with no answer)."""
    if not on_windows():
        try:
            from .plat import process

            return dict(process.list_games()).get(int(pid))
        except Exception:  # noqa: BLE001 - no process list here: unknown
            return None
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k.GetProcessTimes.argtypes = (wintypes.HANDLE, *(ctypes.POINTER(wintypes.FILETIME),) * 4)
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = k.OpenProcess(0x1000, False, int(pid))            # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        made, a, b, c = (wintypes.FILETIME() for _ in range(4))
        if not k.GetProcessTimes(handle, ctypes.byref(made), ctypes.byref(a), ctypes.byref(b),
                                 ctypes.byref(c)):
            return None
    finally:
        k.CloseHandle(handle)
    return ((made.dwHighDateTime << 32) | made.dwLowDateTime) / 1e7 - 11644473600.0


def newest_first(pids, started=process_started) -> list[int]:
    """``pids`` newest process first, by creation time (#707); a PID whose time cannot be read
    goes after those that have one, and the higher PID first among equals."""
    pids = list(pids)
    if len(pids) < 2:
        return pids                                 # nothing to order: no process is opened
    times = {pid: started(pid) for pid in pids}
    return sorted(times, key=lambda pid: (times[pid] is not None, times[pid] or 0.0, pid),
                  reverse=True)


def starting(pid: int, settle_s: float = SETTLE_S) -> str | None:
    """Why the DLL must not be loaded into game ``pid`` yet, or None when it may be.

    The DLL takes the swapchain's Present slot. Loaded in the first seconds of the process, before
    the game has made its own swapchain, it is hooked over by the Steam overlay when that swapchain
    appears, and the two hooks then call each other until the stack overflows (rig 2026-12-25,
    crash hoi4_20261225_093220, three seconds after launch). So the game must have run for
    ``settle_s`` seconds and own a window of its size. This is a proxy: the game makes its
    swapchain before its loading screen, seconds into the process."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    k, u = ctypes.windll.kernel32, ctypes.windll.user32
    k.OpenProcess.restype = wintypes.HANDLE
    handle = k.OpenProcess(0x1000, False, int(pid))            # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return f"PID {pid} cannot be opened"
    try:
        made, a, b, c = (wintypes.FILETIME() for _ in range(4))
        if not k.GetProcessTimes(wintypes.HANDLE(handle), ctypes.byref(made), ctypes.byref(a),
                                 ctypes.byref(b), ctypes.byref(c)):
            return f"PID {pid}'s start time cannot be read"
    finally:
        k.CloseHandle(wintypes.HANDLE(handle))
    started = ((made.dwHighDateTime << 32) | made.dwLowDateTime) / 1e7 - 11644473600.0
    age = max(0.0, time.time() - started)
    if age < settle_s:
        return f"the game started {age:.0f} s ago; the DLL is loaded after {settle_s:.0f} s"
    sized = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _l):
        owner = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and u.IsWindowVisible(hwnd):
            r = wintypes.RECT()
            u.GetWindowRect(hwnd, ctypes.byref(r))
            if r.right - r.left >= _GAME_WINDOW[0] and r.bottom - r.top >= _GAME_WINDOW[1]:
                sized.append(hwnd)
        return True

    u.EnumWindows(each, 0)
    return None if sized else "the game has no window yet"


def connect(pid: int, *, pid_files, save, dll: Path, wait_s: float = 10.0, transport=None,
            sleep=time.sleep, clock=time.monotonic, starting_fn=None) -> CommandChannel:
    """A ready channel into game ``pid``, through the memchannel gate (a live ``game`` row of the
    pid files, a text non-ironman save). The DLL is loaded once per game: when its log already says
    it is ready in this process (another responder loaded it), the channel only attaches. Raises
    NotReady when the DLL does not report ready within ``wait_s`` (another image, or no frame
    drawn yet), and when the game is still starting (:func:`starting`): nothing is loaded then."""
    if starting_fn is None:
        starting_fn = starting if transport is None else (lambda pid: None)
    dll = Path(dll).resolve()
    t = transport or WindowsTransport(pid, pid_files=pid_files, save=save, log_dir=dll.parent)
    channel = CommandChannel(t, dll, _seq=seq_base())
    channel.adopt()                                   # judge from the whole log first
    prior = t.signatures_matched()
    load = not channel.ready()
    if not load:
        # A ready line for this pid may be an earlier process's (pids are reused): the DLL is
        # here only if its pipe answers.
        try:
            ack = channel.state(2.0, sleep=sleep, clock=clock)
        except OSError:
            ack = False                               # no pipe: the ready line is an earlier game's
        if ack:
            if not ack.refused:
                return channel
            # A copy built before #481 answers a state read with "malformed recipe": it knows
            # neither the clock nor the only-if flags. It cannot be replaced in a running game.
            raise NotReady(f"the llmb_cmd.dll already in PID {pid} is an older build ({ack.refused}); "
                           "it is not posted through, and a new one loads only into a new game")
        if ack is None:
            # The pipe took the message, so the DLL is in this game; it answers when a frame is
            # drawn. Never a second load for that (rig: a 2 s hitch at the main menu).
            raise NotReady(f"llmb_cmd.dll in PID {pid} did not answer within 2 s (no frame drawn?)")
        fresh = getattr(t, "fresh", None)
        if fresh is not None:
            fresh()
        load = True
    if load:
        why = starting_fn(pid)
        if why:
            raise NotReady(f"llmb_cmd.dll is not loaded into PID {pid} yet: {why}")
        fresh = getattr(t, "fresh", None)
        if fresh is not None:
            fresh()                 # the verdict of this load, not an earlier line for this pid
        channel.open()
        deadline = clock() + wait_s
        while t.signatures_matched() is None and clock() < deadline:
            sleep(0.1)
    if not channel.ready():
        verdict = t.signatures_matched()
        if verdict is False or (verdict is None and prior is False):
            # the DLL's own verdict for this process (signatures, the pipe, the present hook):
            # loading it again changes nothing (#707). Silent after a load while the log already
            # had a refusal for this pid: the DLL was in this process already (a second
            # LoadLibraryW does not run it again) and had refused.
            raise DllRefused(f"llmb_cmd.dll is not usable in PID {pid}: it refused this game "
                             "(signatures did not match, or it could not hook; see llmb_cmd.log)")
        raise NotReady(f"llmb_cmd.dll is not usable in PID {pid}: it did not report ready")
    return channel


class FileLock:
    """A cross-process lock for the few things every process of a session must do one at a time
    (load the DLL, count the clock holds, install into
    the mod). Held by the operating system (lockfile.acquire): the system lets it go when its
    holder's process ends, so a dead holder never blocks it and a live one never loses it
    (#1189). ``TimeoutError`` when it cannot be had within ``wait_s``.

    ``stale_s`` and ``alive`` are kept for callers written for the lock files of #708; nothing
    is judged stale any more, so neither is used."""

    def __init__(self, path: Path, stale_s: float = 30.0, wait_s: float = 10.0, alive=None):
        self.path, self.stale_s, self.wait_s = Path(path), stale_s, wait_s
        self._alive = alive
        self._held = None

    def __enter__(self):
        from . import lockfile

        self._held = lockfile.acquire(self.path, self.wait_s, poll=lambda _delay: 0.02)
        if self._held is None:
            raise TimeoutError(f"{self.path.name} is held by another process")
        return self

    def __exit__(self, *exc):
        if self._held is not None:
            self._held.release()
            self._held = None


def save_changed_refusal(gated: Path | None, now: Path | None) -> str | None:
    """Why a channel attached through the ironman gate with save ``gated`` must stop now that
    the newest save is ``now`` (#680): another save that is ironman, binary or unreadable. None
    while it is the same save or another text, non-ironman one."""
    from . import memchannel

    if now is None or gated is None or Path(now) == Path(gated):
        return None
    # #812: the game writes each autosave to autosave_temp.hoi4 first and then moves it over
    # autosave.hoi4, so for a moment the newest save is a half-written file, or one gone a
    # moment later. Neither is a save the game was switched to: keep the channel.
    if Path(now).stem.lower().endswith("_temp") or not Path(now).exists():
        return None
    if memchannel.save_is_ironman(Path(now)):
        return (f"the game's save changed to {Path(now).name}, which is ironman, binary or "
                "unreadable")
    return None


class Link:
    """The command channel into a session's game, made when it is first asked for and made again
    after a relaunch (another PID in the pid files).

    ``channel()`` returns a ready CommandChannel or None, and never raises: None means "not now"
    (no game yet, the DLL refused this image, the gate refused the save), and the caller stays on
    the route it had. Every live PID is tried, the newest process first (#707): a stale row whose
    process has exited does not keep the route off while another game runs. A failed attempt is
    not repeated for that PID for ``retry_s`` seconds, and a PID whose DLL refused the game (its
    signatures, its hook) is not loaded into again while it lives. The DLL is loaded once per
    game: the processes of a session take ``cmd-connect.lock`` next to the pid file in turn, and
    the second one finds the first one's DLL ready and only attaches.

    ``started_fn(pid)`` is a process's creation time (``process_started``); with ``pids_fn`` and
    no ``started_fn`` the PIDs are taken highest first."""

    def __init__(self, pid_files, save, dll: Path, *, log=None, retry_s: float = 15.0,
                 connect_fn=None, pids_fn=None, clock=time.monotonic, gate=None, started_fn=None):
        self.pid_files = [Path(p) for p in pid_files]
        self._save = save if callable(save) else (lambda: save)
        self.dll = Path(dll)
        self._log = log or (lambda message: None)
        self.retry_s = retry_s
        self._connect = connect_fn or connect
        self._pids = pids_fn
        if started_fn is None:
            started_fn = process_started if pids_fn is None else (lambda pid: None)
        self._started = started_fn
        self._clock = clock
        #: multi_llm.CommandGate: put on every channel this link makes (#576).
        self.gate = gate
        self._lock = threading.Lock()
        self._channel: CommandChannel | None = None
        self._attached: int | None = None              # the PID self._channel is in
        self._pid: int | None = None
        #: per PID: no attempt before this time (#707: one PID's failures do not hold up another)
        self._next_try: dict[int, float] = {}
        #: per PID: the DLL's refusal, kept while the process lives (#707: never loaded again)
        self.refused: dict[int, str] = {}
        self.error: str | None = None
        #: The save the ironman gate passed at attach (#680): a newer one is checked again.
        self._gate_save: Path | None = None

    @property
    def pid(self) -> int | None:
        """The game process the channel is in, or was last tried for."""
        return self._pid

    def _save_refused(self) -> str | None:
        try:
            now = self._save()
        except Exception:  # noqa: BLE001 - unreadable folder: keep what was checked
            return None
        refused = save_changed_refusal(self._gate_save, now)
        if refused is None and now is not None:
            self._gate_save = Path(now)
        return refused

    def _live_pids(self) -> list[int]:
        """The live PIDs, newest process first."""
        if self._pids is not None:
            pids = set(self._pids())
        else:
            from . import memchannel

            pids = memchannel.allowed_pids(self.pid_files)
        return newest_first(pids, self._started)

    def channel(self) -> CommandChannel | None:
        with self._lock:
            try:
                pids = self._live_pids()
            except Exception as exc:  # noqa: BLE001
                self.error = f"{type(exc).__name__}: {exc}"
                return None
            live = set(pids)
            for pid in [p for p in self._next_try if p not in live]:
                del self._next_try[pid]
            for pid in [p for p in self.refused if p not in live]:
                del self.refused[pid]                   # gone: a new process may reuse the PID
            if self._attached not in live:
                self._channel, self._attached = None, None
            if not pids:
                self._pid, self.error = None, "no live game in the pid files"
                return None
            for pid in pids:
                if self._channel is not None and pid == self._attached:
                    self._pid = pid
                    refused = self._save_refused()
                    if refused is None:
                        return self._channel
                    # #680: the game loaded another save since attach, and it is ironman, binary
                    # or gone: the cached channel posts nothing more into it.
                    self._channel, self._attached, self.error = None, None, refused
                    self._next_try[pid] = self._clock() + self.retry_s
                    self._log(f"command channel: let go of PID {pid}: {refused}")
                    return None
                if pid in self.refused:
                    continue
                now = self._clock()
                if now < self._next_try.get(pid, 0.0):
                    continue
                self._next_try[pid] = now + self.retry_s
                self._pid = pid
                made = self._attach(pid)
                if made is not None:
                    return made
            if self._pid in self.refused:
                self.error = self.refused[self._pid]
            return None

    def _attach(self, pid: int) -> CommandChannel | None:
        folder = self.pid_files[0].parent if self.pid_files else self.dll.parent
        try:
            save = self._save()
            with FileLock(folder / "cmd-connect.lock", stale_s=60.0, wait_s=20.0):
                channel = self._connect(pid, pid_files=self.pid_files, save=save, dll=self.dll)
        except DllRefused as exc:
            self.error = self.refused[pid] = f"{type(exc).__name__}: {exc}"
            self._log(f"command channel: PID {pid} refused the DLL; not loaded into it again: "
                      f"{exc}")
            return None
        except Exception as exc:  # noqa: BLE001 - refused, not ready, no pipe: the mod route stays
            self.error = f"{type(exc).__name__}: {exc}"
            self._log(f"command channel: not attached to PID {pid}: {self.error}")
            return None
        self._gate_save = Path(save) if save is not None else None
        self._channel, self._attached, self.error = channel, pid, None
        if self.gate is not None and hasattr(channel, "gate"):
            channel.gate = self.gate
        self._log(f"command channel: attached to PID {pid} ({self.dll})")
        return channel
