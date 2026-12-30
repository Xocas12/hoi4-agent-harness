"""The variable-gated patch generator: the game's own AI chooses, the model weighs the choices.

No effect takes a national focus, answers an event window, takes a decision at the AI's
moment, picks a continuous focus, uses a commander ability or sends a scripted diplomatic
action; the console's route for each of them is a click. The game's AI picks among the options
a player could pick by their weights (``ai_will_do``, ``ai_chance``, ``ai_desire``), so the mod
overrides the playset's files with copies where every entry's weight block ends with five
modifiers that answer to one country variable, ``llmb_w_<kind>_<row>`` (:func:`variable`):

* 0 or unset (``clear``): every weight is the game's own; the copy changes nothing;
* 1 (``forbid``): weight times 0, so the AI does not take it;
* 2 (``more``): weight plus 10, then times 10; 3 (``much_more``): times 100; 4 (``only``):
  times 10000.

The modifiers only add to or multiply a weight the game already computes for an option the
country can take (``available``/``allowed``/``trigger`` are untouched), so the AI still chooses
only among what a human player could choose, at the moment the game offers it. Nothing goes
through the console. A focus or event option without its weight block gets one that weighs the
game's default (:data:`DEFAULT_WEIGHT`) until a want is set, so every focus and every option a
player could click can be steered (#451).

The variable is the country's (``check_variable``, triggers_documentation.md:2136, short forms
``varname = 0`` / ``varname > 12``), read in the scope the weight block is evaluated in
(:data:`KIND_SPECS`): the country itself for a focus, an event option, a decision
(common/decisions/_documentation.md: ``THIS = Country``) and a continuous focus; ``FROM`` (the
leader's country) for a commander ability, as vanilla's own ability weights read it
(common/abilities/generic_leader_abilities.txt); ``ROOT`` (the sender) for a scripted
diplomatic action's ``ai_desire`` (common/scripted_diplomatic_actions/*.txt header).

The game overrides a file by its path, and two definitions of one focus, event or decision are
an error, so the copy is the whole file at the same path. Only the files that hold an entry of
the steered countries' tables are copied (:func:`generate_files`), and in each copy every
steerable entry is gated, so a copy is the same whichever country's helper writes it.

One live op, ``steer_patch.want`` (:data:`LIVE_OPS`): a0 = kind, a1 = row, a2 = step. None of
the three is branched on in the country's op file (one leaf, so the 12 MB per-country budget of
docs/live-channel.md is untouched); the leaf calls one shared scripted effect,
``llmb_steer_want`` (:data:`DISPATCH_FILE`), a tree over a0 then a1 that copies a2 into the
row's variable (set_variable with a variable value, effects_documentation.md:7890).

See docs/steer-patch.md for the frozen interface the focus path (2b), event answers (2c) and
peace aims (2d) build on.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Iterable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .event_steer import EDGES, _Doc

# --- constants (frozen) ----------------------------------------------------------------------

#: The kinds; a0 is the 1-based place here. APPEND-ONLY, so a kind added later leaves every
#: earlier number where it was.
KINDS: tuple[str, ...] = ("focus", "event", "decision", "continuous", "ability", "diplo",
                          "doctrine")
#: The weight steps a2 carries (the variable's value): index = value.
STEPS: tuple[str, ...] = ("clear", "forbid", "more", "much_more", "only")
#: Every variable starts with this (``llmb_w_<kind>_<row>``).
VAR_PREFIX = "llmb_w_"
#: The op's name in mb_ops (module + LiveOp name).
OP_NAME = "steer_patch.want"
#: The largest row a1 may carry.
ROW_LIMIT = 200_000
#: The first line of every file this module writes.
HEADER = "# PATCHED by hoi4-harness (steer_patch.py): every weight answers to llmb_w_ variables."
#: The shared scripted effect the op's leaf calls.
DISPATCH_EFFECT = "llmb_steer_want"
DISPATCH_FILE = "common/scripted_effects/llmb_steer_want.txt"
#: The row tables written next to the mod, for the helper (:func:`write_rows`).
ROWS_FILE = "llmb_steer_rows.json"


@dataclass(frozen=True)
class KindSpec:
    """How one kind's entries are found and weighed."""
    kind: str
    #: The playset folder its files are in.
    folder: str
    #: The weight block: ``ai_will_do``, ``ai_chance`` or ``ai_desire``.
    block: str
    #: The scope the variable is read through (``""``: the block's own scope is the country).
    scope: str = ""
    #: The opening of the block written when an entry has none, used only with ``add_missing``:
    #: ``<block> = { factor = <the game's default weight>`` (:data:`DEFAULT_WEIGHT`).
    missing: str = ""
    #: Write ``missing`` into an entry without a weight block, so the entry is steerable too. On
    #: for focuses and event options (#451), whose default weight is taken as 1
    #: (:data:`DEFAULT_WEIGHT`, inferred, unverified live); off for the other kinds, where such an
    #: entry is listed with ``steerable = False``.
    add_missing: bool = False


#: The weight the game is taken to give an entry without its weight block. INFERRED: no install
#: file documents it for focuses or events. The install documents 1 for the same two blocks
#: where special projects use them: an option's ``ai_chance`` "defaults to 1"
#: (common/special_projects/special_projects_documentation.md:322) and an ``ai_will_do``
#: "Default value is 1" (common/special_projects/projects/documentation.md:143). The added block
#: is ``factor = 1`` with the gate, which weighs 1 while no want is set; whether the engine weighs
#: a block-less focus or option 1 too is live test 8 in docs/steer-patch.md (#451).
DEFAULT_WEIGHT = 1

KIND_SPECS: dict[str, KindSpec] = {
    # #451: a focus without ai_will_do gets ai_will_do = { factor = 1 <gate> }
    "focus": KindSpec("focus", "common/national_focus", "ai_will_do",
                      missing=f"ai_will_do = {{ factor = {DEFAULT_WEIGHT}", add_missing=True),
    # #451: an option without ai_chance gets ai_chance = { factor = 1 <gate> }
    "event": KindSpec("event", "events", "ai_chance",
                      missing=f"ai_chance = {{ factor = {DEFAULT_WEIGHT}", add_missing=True),
    "decision": KindSpec("decision", "common/decisions", "ai_will_do"),
    "continuous": KindSpec("continuous", "common/continuous_focus", "ai_will_do"),
    "ability": KindSpec("ability", "common/abilities", "ai_will_do", scope="FROM"),
    "diplo": KindSpec("diplo", "common/scripted_diplomatic_actions", "ai_desire", scope="ROOT"),
    # #641: grand doctrines and subdoctrines (common/doctrines/_documentation.md); their
    # ai_will_do is read in the country's scope (INFERRED: the file's own modifiers test country
    # triggers such as is_major; live clause in docs/rehearsal10.md)
    "doctrine": KindSpec("doctrine", "common/doctrines", "ai_will_do"),
}
#: The doctrine folders whose entries are doctrines (folders/ and tracks/ hold no choice).
DOCTRINE_FOLDERS = ("common/doctrines/grand_doctrines/", "common/doctrines/subdoctrines/")

#: The events whose options are weighed in a country's scope (event_steer.KINDS). State, unit
#: leader and operative events are not listed: their options are weighed in another scope.
EVENT_KINDS = ("country_event", "news_event")


@dataclass(frozen=True)
class Item:
    """One entry: a focus, an event option, a decision, a continuous focus, an ability or a
    scripted diplomatic action."""
    kind: str
    #: focus id; ``<event id>#<option number, 1-based>`` (event_steer's numbering); decision
    #: id; continuous focus id; ability id; diplomatic action key.
    id: str
    #: 1-based within the kind: file path order, then position in the file.
    row: int
    #: The file's path in the playset (``common/national_focus/germany.txt``): the copy's path.
    file: str
    #: The focus tree (``shared``/``joint`` for those blocks), the event id, the decision
    #: category, the continuous palette, the ability's ``type``; ``""`` for a diplomatic action.
    parent: str = ""
    #: The option's ``name`` (events), else ``""``.
    name: str = ""
    #: False: listed but never gated; ``why`` says why.
    steerable: bool = True
    why: str = ""

    @property
    def variable(self) -> str:
        return variable(self.kind, self.row)


@dataclass
class Catalog:
    """Every entry of the playset, numbered (:func:`build`)."""
    items: tuple[Item, ...] = ()
    #: ``rel path: why`` for the files that could not be read or parsed (no rows).
    skipped: dict[str, str] = field(default_factory=dict)
    _tags: dict[str, tuple[tuple[str, int], ...]] = field(default_factory=dict, repr=False)
    _index: object = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self._by_row = {(i.kind, i.row): i for i in self.items}
        self._by_id: dict[tuple[str, str], Item] = {}
        for item in self.items:
            self._by_id.setdefault((item.kind, item.id), item)

    def for_kind(self, kind: str) -> list[Item]:
        return [item for item in self.items if item.kind == kind]

    def lookup(self, kind: str, item_id: str) -> Item | None:
        return self._by_id.get((kind, str(item_id)))

    def by_row(self, kind: str, row: int) -> Item | None:
        return self._by_row.get((kind, int(row)))

    def files(self, kind: str | None = None) -> list[str]:
        return sorted({i.file for i in self.items if kind is None or i.kind == kind})

    def to_json(self) -> str:
        return json.dumps({"kinds": list(KINDS), "steps": list(STEPS),
                           "items": [asdict(i) for i in self.items]}, indent=0, sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> Catalog:
        raw = json.loads(text)
        return cls(tuple(Item(**i) for i in raw.get("items") or ()))


# --- naming and the gate ----------------------------------------------------------------------


def kind_number(kind: str) -> int:
    """a0: the kind's 1-based place in :data:`KINDS`."""
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r}; known: {', '.join(KINDS)}")
    return KINDS.index(kind) + 1


def step_number(step: str | int) -> int:
    """a2: a step name (or its number) as the value the variable takes."""
    if isinstance(step, int) and not isinstance(step, bool):
        if 0 <= step < len(STEPS):
            return step
    elif str(step) in STEPS:
        return STEPS.index(str(step))
    raise ValueError(f"unknown step {step!r}; known: {', '.join(STEPS)}")


def variable(kind: str, row: int) -> str:
    """The country variable that weighs ``row`` of ``kind``: ``llmb_w_<kind>_<row>``."""
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r}")
    return f"{VAR_PREFIX}{kind}_{int(row)}"


def gate(kind: str, row: int) -> str:
    """The five modifiers added at the end of one entry's weight block (one line, leading
    space). Weight blocks apply their modifiers in order, so the gate, last, acts on the
    game's own weight."""
    return _gate_text(variable(kind, row), KIND_SPECS[kind].scope)


def _gate_text(var: str, scope: str) -> str:
    def check(test: str) -> str:
        inner = f"check_variable = {{ {var} {test} }}"
        return f"{scope} = {{ {inner} }}" if scope else inner

    return (f" modifier = {{ factor = 0 {check('= 1')} }}"
            f" modifier = {{ add = 10 {check('> 1')} }}"
            f" modifier = {{ factor = 10 {check('> 1')} }}"
            f" modifier = {{ factor = 10 {check('> 2')} }}"
            f" modifier = {{ factor = 100 {check('> 3')} }}")


# --- the pick gate (#477): the LLM's one choice, and nothing else ------------------------------
#
# A kind in PICK_KINDS gets two more modifiers after the gate, on two country variables:
# ``llmb_x_<kind>`` holds the row the LLM picked and ``llmb_xh_<kind>`` (1) holds every other
# entry of the kind at 0. With the hold on, the game's AI can start only the picked entry, at the
# game's own price and only when its prerequisites and ``available`` hold, as a click would; with
# no pick it starts nothing (the slot waits for the LLM, as it waits for a person). With both
# variables unset (the game-AI setting) the two modifiers are off and the weight is the game's.

#: The kinds the pick gate is written for.
PICK_KINDS: tuple[str, ...] = ("focus",)
#: The live op that sets the pick and the hold (one leaf, no table: a0 kind, a1 row, a2 hold).
PICK_OP_NAME = "steer_patch.want_pick"
#: The order kind that op carries (live only: no plan compile).
PICK_ORDER = "pick_focus"


def pick_variable(kind: str) -> str:
    """``llmb_x_<kind>``: the row the LLM picked (0: none)."""
    return f"llmb_x_{kind}"


def hold_variable(kind: str) -> str:
    """``llmb_xh_<kind>``: 1 while only the picked entry may be taken."""
    return f"llmb_xh_{kind}"


def full_gate(kind: str, row: int) -> str:
    """Everything patch_text appends to one weight block: the steer gate, plus the pick gate (#477)."""
    return gate(kind, row) + (pick_gate(kind, row) if kind in PICK_KINDS else "")


def pick_gate(kind: str, row: int) -> str:
    """The pick gate of one entry (leading space): forbidden while the hold is on and another
    row is picked; the picked row gets 10 added, so it weighs more than 0 whatever its own weight
    (nothing else may be taken, so no factor is needed: a factor on top of the steer gate's
    ``only`` would pass the engine's fixed-point range, #477 review)."""
    pick, hold, row = pick_variable(kind), hold_variable(kind), int(row)
    return (f" modifier = {{ factor = 0 check_variable = {{ {hold} = 1 }} "
            f"NOT = {{ check_variable = {{ {pick} = {row} }} }} }}"
            f" modifier = {{ add = 10 check_variable = {{ {pick} = {row} }} }}")


_PICK_RE = re.escape(pick_gate("KIND", 7)).replace("KIND", "[a-z]+").replace("7", r"\d+")

#: One inserted gate, exactly (the fidelity tests remove these and compare with the original):
#: the five modifiers, and on a PICK_KINDS entry the pick gate right after them.
GATE_RE = re.compile("|".join(
    "(?:" + re.escape(_gate_text("VAR", scope)).replace("VAR", r"llmb_w_[a-z]+_\d+")
    + f"(?:{_PICK_RE})?)"
    for scope in sorted({spec.scope for spec in KIND_SPECS.values()})))


# --- reading the files -----------------------------------------------------------------------

_CHILD = re.compile(r"(?<![A-Za-z0-9_.\-:@])([A-Za-z0-9_.\-:@]+)\s*=\s*\{")


def _children(doc: _Doc, start: int, end: int) -> list[tuple[str, int, int]]:
    """``(key, open brace, close brace)`` of every block directly inside ``[start, end)``."""
    want = doc.depth(start)
    out = []
    for m in _CHILD.finditer(doc.text, start, end):
        brace = m.end() - 1
        if doc.depth_at.get(brace) == want + 1 and not doc.in_comment(m.start()):
            out.append((m.group(1), brace, doc.close[brace]))
    return out


@dataclass(frozen=True)
class _Entry:
    id: str
    parent: str
    name: str
    open: int
    close: int


def _focuses(doc: _Doc, a: int, b: int, parent: str) -> list[_Entry]:
    return [_Entry(fid, parent, "", fa, fb) for fa, fb in doc.blocks(a + 1, b, "focus")
            if (fid := doc.value(fa + 1, fb, "id"))]


def _entries(kind: str, doc: _Doc) -> list[_Entry]:
    """The entries of one file, in file order."""
    end = len(doc.text)
    out: list[_Entry] = []
    top = _children(doc, 0, end)
    if kind == "focus":
        for key, a, b in top:
            if key == "focus_tree":
                out += _focuses(doc, a, b, doc.value(a + 1, b, "id") or "")
            elif key in ("shared_focus", "joint_focus") and (fid := doc.value(a + 1, b, "id")):
                out.append(_Entry(fid, key.split("_")[0], "", a, b))
    elif kind == "event":
        for key, a, b in top:
            if key in EVENT_KINDS and (event := doc.value(a + 1, b, "id")):
                out += [_Entry(f"{event}#{n}", event, doc.value(oa + 1, ob, "name") or "", oa, ob)
                        for n, (oa, ob) in enumerate(doc.blocks(a + 1, b, "option"), start=1)]
    elif kind == "decision":
        for category, a, b in top:
            out += [_Entry(key, category, "", da, db) for key, da, db in _children(doc, a + 1, b)]
    elif kind == "continuous":
        for key, a, b in top:
            if key == "continuous_focus_palette":
                out += _focuses(doc, a, b, doc.value(a + 1, b, "id") or "")
    elif kind == "ability":
        for key, a, b in top:
            if key == "ability":
                out += [_Entry(name, doc.value(aa + 1, ab, "type") or "", "", aa, ab)
                        for name, aa, ab in _children(doc, a + 1, b)]
    elif kind == "diplo":
        for key, a, b in top:
            if key == "scripted_diplomatic_actions":
                out += [_Entry(name, "", "", da, db) for name, da, db in _children(doc, a + 1, b)]
    elif kind == "doctrine":
        out += [_Entry(key, "", "", a, b) for key, a, b in top]
    else:
        raise ValueError(f"unknown kind {kind!r}")
    return sorted(out, key=lambda e: e.open)


def _verdict(kind: str, doc: _Doc, entry: _Entry) -> tuple[str, list[int], bool]:
    """``(why not, insert positions, has block)``: the close brace of every weight block of the
    entry, or the entry's own close brace when the kind may add a missing block. ``why`` is
    empty when the entry is steerable."""
    spec = KIND_SPECS[kind]
    blocks = doc.blocks(entry.open + 1, entry.close, spec.block)
    if blocks:
        # Every block: event_steer found two ai_chance in one option (GOE_RAJ.46); which one the
        # game reads is not known, and a block it ignores is harmless.
        return "", [close for _open, close in blocks], True
    if doc.value(entry.open + 1, entry.close, spec.block) is not None:
        return f"its {spec.block} is a single value, not a block", [], False
    if spec.missing and spec.add_missing:
        return "", [entry.close], False
    return (f"it has no {spec.block}: steer_patch adds one only for focuses and event options, whose "
            "default weight is taken as 1"), [], False


def read_text(path: Path) -> str:
    """A playset file's text exactly: UTF-8, its byte-order mark and line endings kept (the
    parser skips both), so a copy written back with :func:`write_copy` differs from the
    original only by what was inserted."""
    with Path(path).open(encoding="utf-8", newline="") as handle:
        return handle.read()


_BOM = "\ufeff"


def with_header(text: str) -> str:
    """``text`` with :data:`HEADER` as its first line (after the byte-order mark, if any)."""
    bom = _BOM if text.startswith(_BOM) else ""
    newline = "\r\n" if "\r\n" in text[:4096] else "\n"
    return bom + HEADER + newline + text[len(bom):]


def scan(kind: str, text: str, rel: str = "", first_row: int = 1) -> list[Item]:
    """The items of one file's text, numbered from ``first_row``."""
    doc = _Doc(text, strict=EDGES)
    out = []
    for n, entry in enumerate(_entries(kind, doc)):
        why = _verdict(kind, doc, entry)[0]
        row = first_row + n
        if not why and row > ROW_LIMIT:
            why = f"row {row} is past the live op's {ROW_LIMIT}"
        out.append(Item(kind, entry.id, row, rel, entry.parent, entry.name, not why, why))
    return out


def patch_text(kind: str, text: str, rows: Mapping[str, int] | None = None) -> tuple[str, int]:
    """``text`` with the gate added to every steerable entry of ``kind`` whose id is in ``rows``
    (id -> row; None: every entry, numbered from 1 in file order). Pure: nothing is removed or
    moved; the only additions are the gates and, for an entry of a kind that may have one
    added (focuses and event options), a missing block (``<block> = { factor = 1 <gate> }``,
    :data:`DEFAULT_WEIGHT`). Entries are found by id, so it composes with another patcher's
    output (event_steer's option log lines). Returns the text and the number of entries
    gated."""
    doc = _Doc(text, strict=EDGES)
    spec = KIND_SPECS[kind]
    inserts: list[tuple[int, str]] = []
    count = 0
    for n, entry in enumerate(_entries(kind, doc), start=1):
        row = n if rows is None else rows.get(entry.id)
        if row is None:
            continue
        why, at, has_block = _verdict(kind, doc, entry)
        if why:
            continue
        piece = full_gate(kind, row)
        for pos in at:
            inserts.append((pos, piece + " " if has_block else f" {spec.missing}{piece} }} "))
        count += 1
    parts, last = [], 0
    for pos, piece in sorted(inserts, key=lambda item: item[0]):
        parts += [text[last:pos], piece]
        last = pos
    return "".join(parts) + text[last:], count


# --- the playset ------------------------------------------------------------------------------

_CACHE: dict[int, Catalog] = {}
_LOCK = threading.RLock()


def source_files(index, kind: str) -> dict[str, Path]:
    """``rel path -> file`` of one kind, as the game loads them (mods override, the bridge's own
    patched copies left out: industry_files.source_files)."""
    from . import industry_files

    folder = KIND_SPECS[kind].folder
    found = industry_files.source_files(index, folder)
    if kind == "decision":
        found = {rel: p for rel, p in found.items() if not rel.startswith(folder + "/categories/")}
    if kind == "doctrine":
        found = {rel: p for rel, p in found.items() if rel.startswith(DOCTRINE_FOLDERS)}
    return found


def build(index) -> Catalog:
    """Every entry of every kind in the playset, numbered (cached per index). A file that
    cannot be read or parsed adds no rows, so the rows after it shift: the row table is written
    next to the mod at install (:func:`write_rows`) and the helper encodes against that."""
    with _LOCK:
        cached = _CACHE.get(id(index))
        if cached is not None and cached._index is index:
            return cached
        from . import gencache

        def scan_all():
            found: list[Item] = []
            skipped: dict[str, str] = {}
            for kind in KINDS:
                row = 1
                for rel, path in source_files(index, kind).items():
                    try:
                        got = scan(kind, read_text(path), rel, row)
                    except (OSError, UnicodeDecodeError, ValueError) as exc:
                        skipped[rel] = f"{type(exc).__name__}: {exc}"
                        continue
                    found += got
                    row += len(got)
            return tuple(found), skipped

        # #823: the scan is the playset's alone (10 s and more per responder start)
        ps = gencache.playset_key(index)
        found, skipped = gencache.memo("steer_catalog", ps and gencache.digest(ps, list(KINDS)),
                                       scan_all)
        catalog = Catalog(tuple(found), dict(skipped))
        catalog._index = index
        _CACHE[id(index)] = catalog
        return catalog


def items(index, kind: str) -> list[Item]:
    """Every entry of ``kind`` in the playset, steerable or not, in row order."""
    return build(index).for_kind(kind)


def lookup(index, kind: str, item_id: str) -> Item | None:
    """The entry ``item_id`` of ``kind`` (an event option: ``<event id>#<n>``), or None."""
    return build(index).lookup(kind, item_id)


_TAG3 = re.compile(r"(?<![A-Za-z0-9_])([A-Z][A-Z0-9]{2})(?![A-Za-z0-9_])")


def _event_scan(index, catalog: Catalog) -> dict[str, frozenset[str]]:
    """Event id -> the country tags its text names (cached on the catalog)."""
    cached = catalog._tags.get("#events")
    if cached is not None:
        return dict(cached)  # type: ignore[arg-type]
    from . import gencache

    tags = {str(t).upper() for t in getattr(index, "tags", ()) or ()}
    files = source_files(index, "event")
    known = sorted(tags)
    out: dict[str, frozenset[str]] = {}
    for rel in catalog.files("event"):
        try:
            # #1154: kept by file and by the playset's tags. Every helper's desk ranks its start
            # questions behind this scan (decisions.Desk._preanswer_candidates), and each process
            # parsed every event file for it: 13 s of KaiserreduX's 301 files, in every helper
            found = gencache.of_file("steer_event_tags", files[rel],
                                     lambda rel=rel: _file_event_tags(files[rel], tags), known, EDGES)
        except (KeyError, OSError, UnicodeDecodeError):
            continue
        for event, named in found:
            out[event] = frozenset(named)
    gencache.flush()
    catalog._tags["#events"] = tuple(out.items())  # type: ignore[assignment]
    return out


def _file_event_tags(path: Path, tags: set[str]) -> list[tuple[str, tuple[str, ...]]]:
    """``(event id, the tags of ``tags`` its text names)`` for every event of one file, in the
    file's order (an id the file holds twice is there twice: the later one stands)."""
    text = read_text(path)
    doc = _Doc(text, strict=EDGES)
    return [(event, tuple(sorted({m.group(1) for m in _TAG3.finditer(text, a, b)
                                  if m.group(1) in tags})))
            for key, a, b in _children(doc, 0, len(text))
            if key in EVENT_KINDS and (event := doc.value(a + 1, b, "id"))]


def _shared_reach(index, catalog: Catalog, roots: set[str]) -> set[str]:
    """The shared/joint focuses a tree reaches from its ``shared_focus = X`` roots: the roots
    and every shared/joint focus whose prerequisites lead back to them."""
    if not roots:
        return set()
    files = source_files(index, "focus")
    requires: dict[str, set[str]] = {}
    for rel in {i.file for i in catalog.items if i.kind == "focus" and i.parent in ("shared", "joint")}:
        try:
            text = read_text(files[rel])
        except (KeyError, OSError, UnicodeDecodeError):
            continue
        doc = _Doc(text, strict=EDGES)
        for entry in _entries("focus", doc):
            if entry.parent in ("shared", "joint"):
                needs = set()
                for pa, pb in doc.blocks(entry.open + 1, entry.close, "prerequisite"):
                    needs |= set(re.findall(r"focus\s*=\s*([A-Za-z0-9_.\-]+)", text[pa:pb]))
                requires[entry.id] = needs
    reach = set(roots) & set(requires)
    grew = True
    while grew:
        grew = False
        for fid, needs in requires.items():
            if fid not in reach and needs & reach:
                reach.add(fid)
                grew = True
    return reach


def _tree_roots(index, catalog: Catalog, tree_ids: set[str]) -> set[str]:
    """The ``shared_focus = X`` values of the trees ``tree_ids``."""
    files = source_files(index, "focus")
    roots: set[str] = set()
    for rel in {i.file for i in catalog.items if i.kind == "focus" and i.parent in tree_ids}:
        try:
            text = read_text(files[rel])
        except (KeyError, OSError, UnicodeDecodeError):
            continue
        doc = _Doc(text, strict=EDGES)
        for key, a, b in _children(doc, 0, len(text)):
            if key == "focus_tree" and doc.value(a + 1, b, "id") in tree_ids:
                for m in re.finditer(r"(?<![A-Za-z0-9_])shared_focus\s*=\s*([A-Za-z0-9_.\-]+)", text[a:b]):
                    if not doc.in_comment(a + m.start()):
                        roots.add(m.group(1))
    return roots


def tag_rows(index, tag: str) -> list[Item]:
    """The per-country row table: the steerable entries ``tag`` can meet, in (kind, row)
    order. Focuses: the trees the tag can have (``index.trees_for``) and the shared/joint
    focuses those trees reach. Decisions: the mod context's ``decision_for(tag)`` (tag tests in
    ``allowed``/``visible``). Event options: events whose text names the tag or names no
    country. Continuous focuses, abilities and diplomatic actions: all."""
    tag = str(tag).upper()
    catalog = build(index)
    with _LOCK:
        cached = catalog._tags.get(tag)
        if cached is None:
            from . import gencache

            # #823: the row table is the playset's and the tag's alone
            ps = gencache.playset_key(index)
            cached = catalog._tags[tag] = tuple(gencache.memo(
                "steer_tag_rows", ps and gencache.digest(ps, tag),
                lambda: _tag_keep(index, catalog, tag)))
    return [catalog.by_row(k, r) for k, r in cached]  # type: ignore[misc]


def _tag_keep(index, catalog, tag: str) -> tuple:
    """The (kind, row) pairs of :func:`tag_rows` (uncached)."""
    try:
        trees = list(index.trees_for(tag))
    except Exception:  # noqa: BLE001 - an index without trees offers no focus rows
        trees = []
    tree_ids = {t.id for t in trees}
    focus_ids = {f for t in trees for f in t.focuses}
    focus_ids |= _shared_reach(index, catalog, _tree_roots(index, catalog, tree_ids)
                               | {s for t in trees for s in (t.shared or ())})
    try:
        decisions = {d.id for d in index.mod_context().decision_for(tag)}
    except Exception:  # noqa: BLE001
        decisions = set()
    events = _event_scan(index, catalog)
    keep = []
    for item in catalog.items:
        if not item.steerable:
            continue
        if item.kind == "focus":
            ok = item.parent in tree_ids or item.id in focus_ids
        elif item.kind == "decision":
            ok = item.id in decisions
        elif item.kind == "event":
            named = events.get(item.parent, frozenset())
            ok = tag in named or not named
        else:
            ok = True
        if ok:
            keep.append((item.kind, item.row))
    return tuple(keep)


def generate_files(index, tags: Iterable[str], kinds: Sequence[str] = KINDS,
                   refused: list[str] | None = None, plans: bool = True) -> dict[str, str]:
    """:func:`_generate_files` through the disk cache (#823): the playset's, the tags' and the
    kinds' alone (its refusals are kept with it)."""
    from . import gencache

    tags = list(tags)
    ps = gencache.playset_key(index)
    key = ps and gencache.digest(ps, tags, list(kinds), plans)

    def run():
        notes: list[str] = []
        return _generate_files(index, tags, kinds, notes, plans), notes

    out, notes = gencache.memo("steer_files", key, run)
    if refused is not None:
        refused += notes
    return dict(out)


def _generate_files(index, tags: Iterable[str], kinds: Sequence[str] = KINDS,
                    refused: list[str] | None = None, plans: bool = True) -> dict[str, str]:
    """``rel path -> text``: the copy of every file that holds a row of ``tags``' tables, with
    every steerable entry of the file gated (the same copy for any set of tags), first line
    :data:`HEADER`; and :data:`DISPATCH_FILE`. ``refused`` collects the files that could not be
    patched (their weights stay the game's own). Only ``kinds`` get copies (#641: a domain the
    control profile leaves to the game's AI, or an AI mod, gets none, so that mod's files
    stand); ``plans`` False leaves the strategy plan copies out (they serve the focus pick only).
    The row numbering and the dispatch cover every kind whatever is copied."""
    from . import gencache

    catalog = build(index)
    tags = list(tags)
    wanted = {(i.kind, i.file) for t in tags for i in tag_rows(index, t) if i.kind in kinds}
    if refused is not None:
        refused += [f"steer_patch: {rel} was not read ({why}); its entries cannot be weighed"
                    for rel, why in sorted(catalog.skipped.items())]
    out: dict[str, str] = {}
    listed: dict[str, dict[str, Path]] = {}
    for kind, rel in sorted(wanted):
        if kind not in listed:
            # #1093: one walk of a kind's folders for the call, not one for each of its files
            # (KaiserreduX: 4.5 s of every install that asked for a new set of countries)
            listed[kind] = source_files(index, kind)
        path = listed[kind].get(rel)
        if path is None:
            continue
        rows = {i.id: i.row for i in catalog.items if i.kind == kind and i.file == rel and i.steerable}
        try:
            # #1093: a file's copy is the same for any set of countries, so it is kept by file
            # (and by its rows): the second country's install, a start whose helpers install in
            # another order, and a country's warm-up process each patch only what is new
            patched, _count = gencache.of_file(
                "steer_copy", path, lambda kind=kind, path=path, rows=rows: patch_text(
                    kind, read_text(path), rows), kind, rows)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            if refused is not None:
                refused.append(f"steer_patch: {rel} could not be patched ({exc}); its {kind} "
                               "weights stay the game's own")
            continue
        out[rel] = with_header(patched)
    if "focus" in kinds and plans:
        out.update(plan_files(index))      # #477: the LLM's pick outranks a historical focus list
    out[DISPATCH_FILE] = dispatch_text(catalog)
    gencache.flush()
    return out


# --- historical focus lists (#477) ---------------------------------------------------------------
#
# With the Historical AI Focuses rule on (save ``historical=1``), or a country's AI behaviour rule
# set to a path, the game's AI runs an AI strategy plan (common/ai_strategy_plans) whose
# ``ai_national_focuses`` list it takes in order; the list outranks every ``ai_will_do``
# (rehearsal 8: GER took German_historical's list, focus by focus, past an ``only`` want). A
# person with the rule on still picks any focus, so the LLM country must too: in the copy, a plan
# that carries a focus list is not enabled, and is aborted, while the country's focus hold
# (``llmb_xh_focus``) is on. The hold is set only by a pick (focus=llm); with focus=game_ai it is
# never set and every plan runs as before. The plan's other parts (research and idea weights, its
# ai_strategy entries) go with it for that country while the LLM holds its focus.

PLAN_FOLDER = "common/ai_strategy_plans"


def _hold_check() -> str:
    return f"check_variable = {{ {hold_variable('focus')} = 1 }}"


def plan_patch(text: str) -> tuple[str, int]:
    """``text`` with every plan that has ``ai_national_focuses`` gated on the focus hold:
    ``NOT = { <hold> }`` added to its ``enable``, and its ``abort`` made ``OR = { <hold>
    AND = { <the old abort> } }`` (an ``abort`` added when it has none). Returns the text and
    the number of plans gated."""
    doc = _Doc(text, strict=False)
    inserts: list[tuple[int, int, str]] = []        # (start, end, replacement)
    count = 0
    for _key, a, b in _children(doc, -1, len(text)):
        if not doc.blocks(a + 1, b, "ai_national_focuses"):
            continue
        enable = doc.blocks(a + 1, b, "enable")
        if enable:
            pos = enable[0][1]
            inserts.append((pos, pos, f" NOT = {{ {_hold_check()} }} "))
        else:
            inserts.append((b, b, f"\tenable = {{ NOT = {{ {_hold_check()} }} }}\n"))
        abort = doc.blocks(a + 1, b, "abort")
        if abort:
            left, right = abort[0]
            body = text[left + 1:right]
            if _COMMENT_OR_SPACE.fullmatch(body):
                inserts.append((left + 1, left + 1, f" {_hold_check()} "))
            else:
                inserts.append((left + 1, left + 1, f" OR = {{ {_hold_check()} AND = {{"))
                inserts.append((right, right, "} } "))
        else:
            inserts.append((b, b, f"\tabort = {{ {_hold_check()} }}\n"))
        count += 1
    out, last = [], 0
    for start, end, piece in sorted(inserts, key=lambda item: (item[0], item[1])):
        out += [text[last:start], piece]
        last = end
    return "".join(out) + text[last:], count


_COMMENT_OR_SPACE = re.compile(r"(?:\s|#[^\n]*)*")


def plan_files(index) -> dict[str, str]:
    """``rel path -> copy`` of every strategy plan file of the playset with a focus list."""
    from . import gencache, industry_files

    out = {}
    for rel, path in sorted(industry_files.source_files(index, PLAN_FOLDER).items()):
        try:
            patched, count = gencache.of_file("steer_plan_copy", path,
                                              lambda path=path: plan_patch(read_text(path)))
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        if count:
            out[rel] = with_header(patched)
    return out


def dispatch_text(catalog: Catalog) -> str:
    """``llmb_steer_want``: a tree over a0 (the kind) and a1 (the row) that copies a2 into the
    row's variable, for every steerable row of the playset (shared by every country: the
    variable is set on the country that runs the op). A kind or row outside the tree sets
    ``llmb_mb_ok = 2``."""
    from .mb_ops import tree

    kinds = []
    for kind in KINDS:
        rows = [i for i in catalog.for_kind(kind) if i.steerable]
        if not rows:
            continue
        leaves = [(i.row, f"set_variable = {{ {i.variable} = llmb_mb_a2 }}") for i in rows]
        top = max(i.row for i in rows)
        body = [f"\tif = {{ limit = {{ OR = {{ check_variable = {{ llmb_mb_a1 > {top} }} "
                "check_variable = { llmb_mb_a1 < 1 } } } set_variable = { llmb_mb_ok = 2 } }",
                "\telse = {",
                *tree("llmb_mb_a1", leaves, "\t\t"), "\t}"]
        kinds.append((kind_number(kind), "\n".join(body)))
    out = [HEADER, f"{_STAMP}{fingerprint(catalog)}",
           "# The live op steer_patch.want (docs/steer-patch.md): a0 kind, a1 row, a2 step.",
           "# check_variable: triggers_documentation.md:2136; set_variable: effects_documentation.md:7890.",
           "", f"{DISPATCH_EFFECT} = {{"]
    for i, (number, body) in enumerate(kinds):
        word = "if" if i == 0 else "else_if"
        out += [f"\t{word} = {{ limit = {{ check_variable = {{ llmb_mb_a0 = {number} }} }}", body, "\t}"]
    out += ["\telse = { set_variable = { llmb_mb_ok = 2 } }" if kinds
            else "\tset_variable = { llmb_mb_ok = 2 }", "}", ""]
    return "\n".join(out)


_STAMP = "# catalog "


def fingerprint(catalog: Catalog) -> str:
    """12 hex digits naming the catalog's numbering (every kind, row, id and verdict): the
    dispatch and the row table carry it, and the op stays off when the bound playset numbers its
    rows differently from the installed files (:func:`mark_installed`)."""
    digest = hashlib.sha1()
    for i in catalog.items:
        digest.update(f"{i.kind}|{i.row}|{i.id}|{int(i.steerable)}\n".encode())
    return digest.hexdigest()[:12]


def installed_fingerprint(mod_dir: Path) -> str | None:
    """The fingerprint in the installed dispatch file, or None."""
    path = Path(mod_dir) / DISPATCH_FILE
    if not owned(path):
        return None
    with path.open(encoding="utf-8", errors="replace") as handle:
        handle.readline()
        second = handle.readline().strip()
    return second[len(_STAMP):] if second.startswith(_STAMP) else None


def write_rows(mod_dir: Path, index, tags: Iterable[str]) -> Path:
    """Write :data:`ROWS_FILE`: ``{"kinds", "steps", "op", "catalog", "tags": {TAG: [[kind,
    row, id], ...]}}``, the numbers the installed files use, for the helper."""
    body = {"kinds": list(KINDS), "steps": list(STEPS), "op": OP_NAME,
            "catalog": fingerprint(build(index)),
            "tags": {t: [[i.kind, i.row, i.id] for i in tag_rows(index, t)]
                     for t in sorted({str(t).upper() for t in tags})}}
    path = Path(mod_dir) / ROWS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, indent=0, sort_keys=True), encoding="utf-8")
    return path


def install(mod_dir: Path, index, tags: Iterable[str], refused: list[str] | None = None,
            kinds: Sequence[str] = KINDS, plans: bool = True) -> list[Path]:
    """Write the patched copies, the dispatch effect and the row table into ``mod_dir``, and turn
    the op on for this playset (:func:`bind_index`, :func:`mark_installed`). Call before
    ``mb_ops.install_live``, under the same install lock, and before the game starts (the game
    reads these files at launch).

    A file at a copy's path that another patcher wrote is left alone: two whole-file copies of
    one path cannot both load, so the owner of that path composes with :func:`patch_text`.
    ``events/*.txt`` is event_steer's (its copies carry these gates, ``event_steer.compose``);
    such a copy is named in ``refused`` only when it lacks a gate this copy would have (#910).
    A copy of ours the new install does not produce (another set of tags, a changed playset) is
    removed."""
    tags = [str(t).upper() for t in tags]
    root = Path(mod_dir)
    files = generate_files(index, tags, kinds, refused=refused, plans=plans)
    written = []
    for rel, text in files.items():
        path = root / rel
        if path.exists() and not owned(path):
            missing = missing_gates(path, text)
            if missing and refused is not None:
                refused.append(f"steer_patch: {rel} is another patcher's copy without {missing} of "
                               "its gates; it was left alone and those weights do not answer to "
                               "wants until its owner composes it again")
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        written.append(path)
    keep = {(root / rel).resolve() for rel in files}
    for path in _owned_files(root):
        if path.resolve() not in keep:
            path.unlink()
    written.append(write_rows(mod_dir, index, tags))
    bind_index(index)
    mark_installed(mod_dir)
    return written


_GATE_VAR = re.compile(rf"\b{VAR_PREFIX}[a-z_]+?_\d+\b")


def missing_gates(path: Path, text: str) -> int:
    """How many of the gate variables in ``text`` (the copy this module would write) the file at
    ``path`` does not carry; every one when it cannot be read (#910)."""
    wanted = set(_GATE_VAR.findall(text))
    try:
        have = set(_GATE_VAR.findall(Path(path).read_text(encoding="utf-8-sig", errors="replace")))
    except OSError:
        return len(wanted) or 1
    return len(wanted - have)


def owned(path: Path) -> bool:
    """A file this module wrote (its first line is :data:`HEADER`)."""
    try:
        with Path(path).open(encoding="utf-8-sig", errors="replace") as handle:
            return handle.readline().rstrip("\r\n") == HEADER
    except OSError:
        return False


def _owned_files(root: Path) -> list[Path]:
    out = []
    for folder in sorted({spec.folder for spec in KIND_SPECS.values()}
                         | {"common/scripted_effects", PLAN_FOLDER}):
        base = root / folder
        if base.exists():
            out += [p for p in sorted(base.rglob("*.txt")) if owned(p)]
    return out


def uninstall(mod_dir: Path) -> list[Path]:
    """Remove every file :func:`install` wrote (by its header) and the row table; unbind."""
    removed = []
    root = Path(mod_dir)
    for path in _owned_files(root):
        path.unlink()
        removed.append(path)
    rows = root / ROWS_FILE
    if rows.exists():
        rows.unlink()
        removed.append(rows)
    with _LOCK:
        _BOUND.pop("installed", None)
    return removed


# --- the live op ------------------------------------------------------------------------------

_BOUND: dict[str, object] = {}


def bind_index(index) -> None:
    """Record the playset the op's numbers come from. This alone does not turn the op on (a
    generic binder may call every domain module's ``bind_index``): :func:`install` or
    :func:`mark_installed` does, because the op's leaf calls :data:`DISPATCH_EFFECT`, which
    must be in the installed mod. Off, the op has no leaf and a post acks ok=0."""
    with _LOCK:
        _BOUND["index"] = index


def mark_installed(mod_dir: Path) -> bool:
    """Turn the op on when :data:`DISPATCH_FILE` is in ``mod_dir`` (written by :func:`install`,
    possibly by another process) and, with a playset bound, numbers the rows as that playset
    does (:func:`fingerprint`). Returns whether it is on. The switch is per process: the op's
    leaf goes into every op file ``mb_ops.install_live`` writes while it is on, so a process
    installing into two mod folders must install the dispatch into both."""
    stamp = installed_fingerprint(mod_dir)
    index = _BOUND.get("index")
    on = stamp is not None and (index is None or stamp == fingerprint(build(index)))
    with _LOCK:
        if on:
            _BOUND["installed"] = str(mod_dir)
        else:
            _BOUND.pop("installed", None)
    return on


def bound() -> bool:
    """The op has its leaf: the dispatch is installed."""
    return "installed" in _BOUND


@contextmanager
def as_installed(mod_dir: Path):
    """The switch on for the length of the block, as it is once :func:`install` has put the
    dispatch into ``mod_dir``, and after the block as it was before. For what a live install
    computes with the switch on, computed before the install lock is taken
    (mb_ops.bound_as_install, #1264): the ops' leaves are the same text whatever the mod folder
    holds, and nothing in the block reads the folder."""
    with _LOCK:
        had = _BOUND.get("installed")
        _BOUND["installed"] = str(mod_dir)
    try:
        yield
    finally:
        with _LOCK:
            if had is None:
                _BOUND.pop("installed", None)
            else:
                _BOUND["installed"] = had


#: The order that weighs one doctrine (#641): ``{"doctrine": <id>, "level": <step>}``.
DOCTRINE_ORDER = "steer_doctrine"


def doctrine_args(index, args: dict, tag: str | None = None) -> dict:
    """The want op's arguments for a ``steer_doctrine`` order; ValueError says what is wrong."""
    ident = str((args or {}).get("doctrine") or "")
    level = str((args or {}).get("level") or "")
    if level not in STEPS:
        raise ValueError(f"level {level!r}: one of {', '.join(STEPS)}")
    return want_args(index, "doctrine", ident, level, tag)


def deliver_doctrine(session, tag: str, order: dict, timeout_s: float = 30.0):
    """``steer_doctrine`` through the mailbox: one ``steer_patch.want`` post. NotReady (not
    transient: the order stays a plan order) when the weights are not installed."""
    from .memchannel import NotReady

    tag = tag.upper()
    op_table = (session.tables_for(tag) or (None, None))[1] or {}
    if OP_NAME not in op_table:
        return NotReady(f"no live op {OP_NAME} in {tag}'s install", transient=False)
    index = getattr(session, "index", None)
    if index is None or not bound():
        return NotReady("the doctrine weights (steer_patch.py) are not installed for this playset",
                        transient=False)
    try:
        args = doctrine_args(index, (order or {}).get("arguments") or {}, tag)
    except ValueError as exc:
        return NotReady(str(exc), transient=False)
    return session.post(tag, OP_NAME, args, timeout_s=timeout_s)


def want_args(index, kind: str, item_id: str, step: str | int, tag: str | None = None) -> dict:
    """The op's arguments for one want, ``{"kind": a0, "row": a1, "step": a2}`` (numbers), for
    ``mb_ops.encode(OP_NAME, args, ops, tables)``. ValueError names what is wrong: an unknown
    kind, item or step, an entry that is not steerable, or (with ``tag``) one outside that
    country's table (its file is not installed)."""
    number = kind_number(kind)
    item = lookup(index, kind, item_id)
    if item is None:
        raise ValueError(f"no {kind} {item_id!r} in this playset")
    if not item.steerable:
        raise ValueError(f"{kind} {item_id} cannot be weighed: {item.why}")
    if tag is not None and item not in tag_rows(index, tag):
        raise ValueError(f"{kind} {item_id} is not in {str(tag).upper()}'s table")
    return {"kind": number, "row": item.row, "step": step_number(step)}


def want_body(tag: str, args: dict) -> str:
    """The op's one leaf: call the shared dispatch. ValueError (no leaf) while unbound."""
    if not bound():
        raise ValueError("steer_patch: not installed for this playset (install / bind_index)")
    return f"{DISPATCH_EFFECT} = yes"


def pick_body(tag: str, args: dict) -> str:
    """The pick op's one leaf (#477): a0 the kind (only PICK_KINDS), a1 the row (0: none), a2 the
    hold (1 on, 0 off: the game's AI chooses again). Any other kind acks ok=2. ValueError (no
    leaf) while unbound, as for the want op: without the copies the variables gate nothing."""
    if not bound():
        raise ValueError("steer_patch: not installed for this playset (install / bind_index)")
    branches = [f"{'if' if i == 0 else 'else_if'} = {{ limit = {{ check_variable = "
                f"{{ llmb_mb_a0 = {kind_number(kind)} }} }} set_variable = {{ {pick_variable(kind)} = "
                f"llmb_mb_a1 }} set_variable = {{ {hold_variable(kind)} = llmb_mb_a2 }} }}"
                for i, kind in enumerate(PICK_KINDS)]
    return " ".join(branches) + " else = { set_variable = { llmb_mb_ok = 2 } }"


#: The live op that sets up to :data:`ROWS_SLOTS` consecutive rows of one kind in one post (#929):
#: a0 the kind, a1 the first row, a2..a7 the steps of rows a1, a1+1, ... as step + 1 (0: that row
#: is left as it is). An event's option weights were one post each, 2 to 8 per answer, and the
#: queue drained them at about 0.8 s a post (livechecks B3).
ROWS_OP_NAME = "steer_patch.want_rows"
ROWS_SLOTS = 6
_ROW_SLOTS = tuple(f"s{i}" for i in range(ROWS_SLOTS))


def rows_body(tag: str, args: dict) -> str:
    """The want_rows op's one leaf: each slot with a step runs :data:`DISPATCH_EFFECT` on its row,
    through the cells the want op reads (a1 the row, a2 the step), which are put back after, so
    the ack line echoes the post as it was sent. A row outside the tree sets ok=2, as for want.
    ValueError (no leaf) while unbound."""
    if not bound():
        raise ValueError("steer_patch: not installed for this playset (install / bind_index)")
    out = ["set_temp_variable = { llmb_wr_row = llmb_mb_a1 }",
           "set_temp_variable = { llmb_wr_a2 = llmb_mb_a2 }"]
    out += [f"set_temp_variable = {{ llmb_wr_s{i} = llmb_mb_a{i + 2} }}" for i in range(ROWS_SLOTS)]
    for i in range(ROWS_SLOTS):
        step = ["set_variable = { llmb_mb_a1 = llmb_wr_row }"]
        if i:
            step.append(f"add_to_variable = {{ llmb_mb_a1 = {i} }}")
        step += [f"set_variable = {{ llmb_mb_a2 = llmb_wr_s{i} }}",
                 "subtract_from_variable = { llmb_mb_a2 = 1 }", f"{DISPATCH_EFFECT} = yes"]
        out.append(f"if = {{ limit = {{ check_variable = {{ llmb_wr_s{i} > 0 }} }} {' '.join(step)} }}")
    out += ["set_variable = { llmb_mb_a1 = llmb_wr_row }", "set_variable = { llmb_mb_a2 = llmb_wr_a2 }"]
    return " ".join(out)


def batch(posts: list[dict]) -> list[dict]:
    """Single-row want posts (``{"kind", "row", "step"}`` arguments, as event_steer.live_orders
    makes them) as few posts as they fit (#929): the rows of one kind in runs of consecutive rows,
    at most :data:`ROWS_SLOTS` a post, each run one want_rows post (``{"kind", "row", "s0"..}``),
    a run of one row the want post it was. Each row keeps its step: the result is the same in
    the game, in one post per event instead of one per option."""
    singles, others = [], []
    for post in posts:
        args = post.get("arguments") or {}
        (singles if {"kind", "row", "step"} <= set(args) else others).append(post)
    out = []
    ordered = sorted(singles, key=lambda p: (p["arguments"]["kind"], p["arguments"]["row"]))
    run: list[dict] = []

    def flush():
        if len(run) == 1:
            out.append(run[0])
        elif run:
            first = run[0]["arguments"]
            args = {"kind": first["kind"], "row": first["row"]}
            args.update({slot: 0 for slot in _ROW_SLOTS})
            for post in run:
                a = post["arguments"]
                args[f"s{a['row'] - first['row']}"] = step_number(a["step"]) + 1
            out.append({"name": run[0].get("name"), "arguments": args})
        run.clear()

    for post in ordered:
        a = post["arguments"]
        if run and (a["kind"], a["row"]) == (run[-1]["arguments"]["kind"], run[-1]["arguments"]["row"]):
            run[-1] = post                       # the same row twice: the later step stands
            continue
        if run:
            first = run[0]["arguments"]
            if (a["kind"] != first["kind"] or a["row"] != run[-1]["arguments"]["row"] + 1
                    or a["row"] - first["row"] >= ROWS_SLOTS):
                flush()
        run.append(post)
    flush()
    return out + others


def _live_ops():
    from .mb_ops import VALUE_TABLE, Arg, LiveOp

    return [LiveOp("want", (Arg("kind", VALUE_TABLE, len(KINDS)), Arg("row", VALUE_TABLE, ROW_LIMIT),
                            Arg("step", VALUE_TABLE, len(STEPS) - 1)),
                   want_body, routes=("set_focus_path", "answer_events", DOCTRINE_ORDER)),
            # #477: named after "want" so it sorts after it and no earlier op number moves
            LiveOp("want_pick", (Arg("kind", VALUE_TABLE, len(KINDS)), Arg("row", VALUE_TABLE, ROW_LIMIT),
                                 Arg("hold", VALUE_TABLE, 1)),
                   pick_body, routes=(PICK_ORDER,)),
            # #929: sorts after want_pick, so neither of the earlier two op numbers moves
            LiveOp("want_rows", (Arg("kind", VALUE_TABLE, len(KINDS)), Arg("row", VALUE_TABLE, ROW_LIMIT),
                                 *(Arg(s, VALUE_TABLE, len(STEPS)) for s in _ROW_SLOTS)),
                   rows_body, routes=())]


LIVE_OPS = _live_ops()
