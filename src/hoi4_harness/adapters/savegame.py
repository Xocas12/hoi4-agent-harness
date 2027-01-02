"""Read-only state from HOI4 save files.

Maps the player's numbers from a text save onto :class:`GameState`; what each
field reads from, and what is still unknown, is in docs/adapters.md. Fields the
save does not hold stay in ``unknown_fields``.

Constraints worth knowing before you build on this:

* Ironman saves are binary and compressed, and so are ordinary saves unless
  settings.txt has ``save_as_binary=no``. This adapter reads **text saves** only;
  non-ironman is also the only mode where an autosave cadence you control is
  realistic.
* A save is a snapshot, not a stream. Pair it with an autosave-every-N-days
  setting, or with :mod:`hoi4_harness.adapters.screen` for anything live.
* It is read-only. Compose it with a write-capable sink (see
  :mod:`hoi4_harness.adapters.input_driver`) via :class:`CompositeAdapter`.
"""

from __future__ import annotations

import math
import re
import threading
from pathlib import Path

from ..paths import find_in_game_dir
from ..shared_read import open_shared, read_shared
from ..types import (
    ActionCall,
    ActionResult,
    ConstructionItem,
    DivisionGroup,
    GameState,
    ProductionLine,
    ResearchSlot,
)
from . import saveindex
from .base import AdapterInfo, GameAdapter

# Strings and comments must be consumed together so their braces are inert.
_QUOTED = r'"(?:\\.|[^"\\])*(?:"|\\?$)'
TOKEN = re.compile(rf'{_QUOTED}|\#[^\r\n]*|[{{}}=]|[^\s{{}}="\#]+')
# Scan structure without allocating a token for every number in the world save.
_STRUCTURE = re.compile(rf'(?P<key>{_QUOTED}|[^\s{{}}="\#]+)\s*=|{_QUOTED}|\#[^\r\n]*|[{{}}]')
# Inside a nested block only braces count: keys and values are skipped unmatched, and a block with
# nothing nested in it (a number array) is one match. A third of the time on a 75 MB save (#637).
#: #637: a block up to four deep, strings inside included, is one match too: most of a save's
#: nesting is shallow (a division, a relation, a modifier) and every match is a Python step.
#: A block with a comment in it, or nested deeper, falls back to the single braces.
_PLAIN = r'[^{}"\#]*'
_CLOSED = r'"[^"\\]*(?:\\.[^"\\]*)*"'
_RUN = rf'{_PLAIN}(?:{_CLOSED}{_PLAIN})*'


def _shallow(depth: int) -> str:
    """A balanced block at most ``depth`` deep with no comment in it, as a pattern."""
    pattern = rf'\{{{_RUN}\}}'
    for _ in range(depth - 1):
        pattern = rf'\{{{_RUN}(?:{pattern}{_RUN})*\}}'
    return pattern


_SHALLOW = _shallow(4)
_NESTED = re.compile(rf'{_SHALLOW}|[{{}}]|{_QUOTED}|\#[^\r\n]*')


def _unquote(token: str) -> str:
    if token[:1] == '"' and token[-1:] == '"' and len(token) > 1:
        body = token[1:-1]
        return re.sub(r'\\(["\\])', r'\1', body) if "\\" in body else body
    return token


#: The newest save read in this process, as (key, bytes) and (key, text): every reader of one
#: save (world_public, world, fog, save_events, ai_intent, mapmodes, the world file) shares one
#: read from disk. 12-17 review: one new save was read whole from disk 7 times per responder.
_SAVE_BYTES: tuple | None = None
_SAVE_TEXT: tuple | None = None
_SAVE_LOCK = threading.Lock()
#: ``(text, whether it is UTF-8 throughout)`` of the text _SAVE_TEXT holds (loose_text).
_SAVE_UTF8: tuple | None = None
#: One decode of a file version in a process: who asks while it is made waits for it (#1553).
_DECODE_LOCK = threading.Lock()
#: Decodes made (the test counts them).
DECODES = 0
#: Disk reads made through save_bytes (the test counts them).
DISK_READS = 0


def _save_key(path: Path) -> tuple:
    """Which version of the file: name, mtime, size, and its first and last 4 kB (a rewrite of
    the same size inside one mtime tick still differs in its header date)."""
    path = Path(path)
    stat = path.stat()
    with open_shared(path) as handle:                    # never in the game's way (#1467)
        head = handle.read(4096)
        if stat.st_size > 8192:
            handle.seek(-4096, 2)
        tail = handle.read(4096)
    return (str(path.resolve()), stat.st_mtime_ns, stat.st_size, head, tail)


class SaveCutShort(OSError, ValueError):
    """The file holds the first part of a text save and no more (#891): what a crash or a full
    disk in the middle of a save leaves behind. An OSError for the readers that keep what they
    have when the newest file cannot be read yet, and a ValueError for the ones that refuse a
    save they cannot use: either way the last whole save stands."""

    def __init__(self, name: str, why: str):
        super().__init__(f"{name} is cut short: {why}")
        #: The file's name, and what says so without it (cut_short).
        self.name, self.why = name, why

    def __reduce__(self):
        # by its two arguments: the default (the message alone) cannot be read back
        return (type(self), (self.name, self.why))


#: The last line of a text save the game finished: written after every block has closed (#544).
_CHECKSUM_LINE = re.compile(rb'(?:\A|\s)checksum="[0-9A-Fa-f]+"\s*\Z')
_QUOTED_BYTES = re.compile(rb'"(?:\\.|[^"\\])*"')
#: The bytes judged last and what was found (cut_short): the readers of one save ask in turn.
_CUT: tuple | None = None


def cut_short(data: bytes) -> str | None:
    """What says ``data`` is only the first part of a text save, or None for a whole one (#891).

    A save cut off mid-write stops inside a block. Read as it stood it gave a world with fewer
    countries, air wings and factions, and nothing said so. The game ends a save with its
    checksum line once every block has closed, so a text that ends with one is whole. Without
    that line (a hand-made save, another version's) the braces decide: more opened than closed,
    counted outside strings whenever the plain counts differ, is a save that stops inside a block.
    A zipped or binary save is not judged here."""
    global _CUT
    held = _CUT
    if held is not None and held[0] is data:
        return held[1]
    found = _cut_short(data)
    _CUT = (data, found)
    return found


def _cut_short(data: bytes) -> str | None:
    if data[:2] == b"PK" or data.startswith(b"HOI4bin") or bytes(1) in data[:8]:
        return None
    if _CHECKSUM_LINE.search(data, max(0, len(data) - 512)):
        return None
    opened, closed = data.count(b"{"), data.count(b"}")
    if opened != closed and b'"' in data:       # a name may hold a brace: count outside strings
        bare = _QUOTED_BYTES.sub(b"", data)
        opened, closed = bare.count(b"{"), bare.count(b"}")
    if opened <= closed:
        return None
    left = opened - closed
    return (f"it stops inside {left} open block{'s' if left != 1 else ''}, "
            f"{len(data) / 1e6:.1f} MB on disk")


def _file_bytes(path: Path) -> tuple[tuple, bytes]:
    """``(key, bytes)`` of a save file, read from disk once per version of the file (name,
    mtime, size), whatever the bytes are: save_bytes refuses a save cut short, loose_text's
    readers judge that themselves."""
    global _SAVE_BYTES, DISK_READS
    key = _save_key(path)
    with _SAVE_LOCK:
        held = _SAVE_BYTES
        if held is not None and held[0] == key:
            data = held[1]
        else:
            data = read_shared(Path(path))       # never in the game's way (#1467)
            DISK_READS += 1
            if len(data) == key[2]:          # a file still being written is not kept
                _SAVE_BYTES = (key, data)
    return key, data


def save_bytes(path: Path) -> bytes:
    """A save file's bytes, read from disk once per version of the file (name, mtime, size).
    SaveCutShort for a text save that stops before its end (cut_short, #891): no reader takes
    the first part of a save for the whole of it."""
    _key, data = _file_bytes(path)
    why = cut_short(data)
    if why:
        raise SaveCutShort(Path(path).name, why)
    return data


def read_text(path: Path) -> str:
    """A save's text. 1.20 writes some names in a single-byte code page (a live Spanish save had
    "Divisi\xf3n"), so UTF-8 is tried strictly first and Windows-1252 is the fallback. Decoded
    once per version of the file (save_bytes)."""
    key = _save_key(path)
    held = _SAVE_TEXT
    if held is not None and held[0] == key:
        return held[1]
    return _decoded(key, save_bytes(path))


def _joined(data: bytes, encoding: str, errors: str) -> str:
    """``data`` with every CRLF made LF, decoded: piece by piece (saveindex.pieces), joined."""
    return "".join(piece.replace(b"\r\n", b"\n").decode(encoding, errors)
                   for piece in saveindex.pieces(data))


def _decoded(key: tuple, data: bytes) -> str:
    """read_text's text of ``data``, the bytes of the file version ``key`` names. One decode
    per version in a process (#1553): a thread that asks while another decodes the same
    version waits for that text. Two decodes side by side took twice as long each, and left
    two texts of one save, each with an index and memos of its own."""
    global _SAVE_TEXT, _SAVE_UTF8, DECODES
    with _DECODE_LOCK:
        held = _SAVE_TEXT
        if held is not None and held[0] == key:
            return held[1]
        # CRLF becomes LF, as read_text's newline translation did. On the bytes, before
        # decoding: the same text (neither byte is part of a longer sequence in either
        # encoding) in a third of the time. A few megabytes at a time (saveindex.pieces,
        # #957): the same text again, and the interpreter lock is let go between the pieces
        # instead of being held for the whole save.
        try:
            text, multibyte = _joined(data, "utf-8", "strict"), True
        except UnicodeDecodeError:
            text, multibyte = _joined(data, "cp1252", "replace"), False
        DECODES += 1
        saveindex.adopt(text, data, crlf=True, multibyte=multibyte)
        with _SAVE_LOCK:
            _SAVE_TEXT, _SAVE_UTF8 = (key, text), (text, multibyte)
    return text


def _loose(data: bytes) -> str:
    return data.replace(b"\r\n", b"\n").decode("utf-8", errors="replace")


def loose_text(path: Path) -> str:
    """A save file's text as UTF-8, with what is not UTF-8 replaced (U+FFFD) and every CRLF
    made LF: ``read_shared(path).replace(b"\\r\\n", b"\\n").decode("utf-8", errors="replace")``,
    character for character, whatever the file holds. It is what the desk's readers of a save
    take (the raid warning, the requests' outcome; opened_text for the ones that opened the
    file as text), and they judge the file themselves: a save cut short is not refused here
    (prodcmd.whole says so to them).

    For a whole text save that is UTF-8 throughout, which the game's own are, this is
    read_text's text itself (#1553): the file is read from disk once and decoded once per
    version in a process, whoever asks first, and the readers share one text, its index and
    the memos kept over it. Each of those readers read and decoded the 75 MB file again for
    itself, 0.2 to 0.3 s a time. Any other file is decoded here, for this caller alone."""
    key, data = _file_bytes(path)
    if len(data) == key[2] and data.startswith(b"HOI4txt") and cut_short(data) is None:
        text = text_of(key, data)
        flag = _SAVE_UTF8
        if flag is not None and flag[0] is text and flag[1]:
            return text
    return _loose(data)


def opened_text(path: Path) -> str:
    """A save file's text as ``Path(path).read_text(encoding="utf-8", errors="replace")`` gives
    it, character for character: loose_text with a CR that stands alone made LF as well, which
    is what opening a file as text does. Read through a shared handle (#1554): that call
    opened the file without delete sharing, and the game could neither remove nor rename a
    save while one of our readers had it open."""
    text = loose_text(path)
    return text.replace("\r", "\n") if "\r" in text else text


def held_bytes() -> tuple | None:
    """``(key, bytes)`` of the file version save_bytes holds, or None (save_worker: the bytes a
    process already has are not sent to it again)."""
    return _SAVE_BYTES


def held_text() -> tuple | None:
    """``(key, text)`` of the file version read_text decoded last, or None."""
    return _SAVE_TEXT


def forget() -> None:
    """Let go of the save held: its bytes, its text and the memos made over the text (the
    save_worker's child, once it has answered and nobody asks again)."""
    global _SAVE_BYTES, _SAVE_TEXT, _SAVE_UTF8, _TEXT_MEMO, _CUT
    with _SAVE_LOCK:
        _SAVE_BYTES = _SAVE_TEXT = _SAVE_UTF8 = _CUT = None
    with _MEMO_LOCK:
        _TEXT_MEMO = None
        _OLDER_MEMOS.clear()


def adopt(key: tuple, data: bytes) -> bytes:
    """Take ``data`` as the bytes of the file version ``key`` names (_save_key), read by another
    process of this harness (save_worker, #930): save_bytes and read_text answer from them as
    they do after their own read, with no second read of the file. Returns the bytes held for
    ``key`` (these, or the same ones this process had already)."""
    global _SAVE_BYTES
    with _SAVE_LOCK:
        kept = _SAVE_BYTES
        if kept is not None and kept[0] == key:
            return kept[1]
        _SAVE_BYTES = (key, data)
    return data


def text_of(key: tuple, data: bytes) -> str:
    """read_text's text for the file version ``key`` whose bytes are ``data``, whatever the file
    holds by now: the text a parse made from those bytes in another process is offsets into
    exactly this one (save_worker)."""
    kept = _SAVE_TEXT
    if kept is not None and kept[0] == key:
        return kept[1]
    return _decoded(key, data)


def as_written(data: bytes) -> str:
    """A save's bytes as text with the line ends the game wrote (read_text makes them LF): what
    the views and the detectors read (world_public.WorldWatch.save_text)."""
    # A few megabytes at a time (#957): the same text as one decode of the whole save, with the
    # interpreter lock let go between the pieces.
    try:
        text = "".join(piece.decode("utf-8") for piece in saveindex.pieces(data))
        # #637: the views and pages that scan this text look blocks and lines up in the index of
        # the bytes it came from (one character per UTF-8 sequence, CRLF kept)
        saveindex.adopt(text, data, crlf=False, multibyte=True)
        return text
    except UnicodeDecodeError:
        return "".join(piece.decode("utf-8", errors="replace") for piece in saveindex.pieces(data))


def unix_text(text: str) -> str:
    """``text`` with every CRLF made LF. When ``text`` is the copy of a save the plugin views
    decode (world_public.WorldWatch.save_text keeps the CRLFs the game writes) and this process
    also holds read_text's text of the same bytes, that one is returned: the same string
    without a second 75 MB copy, and with the index and the memos it already has (#637)."""
    twin = saveindex.sibling(text, crlf=True)
    return twin if twin is not None else text.replace("\r\n", "\n")


#: Indexes of one save's text that several readers ask for (top_level_spans, the column-0
#: blocks, the countries' offsets): kept for the last text seen, by identity, since every reader
#: of a save shares one decoded text (read_text). #637: in one tree build the countries'
#: container was searched for 36 times, from its start each time.
_TEXT_MEMO: tuple | None = None
_MEMO_LOCK = threading.Lock()
#: #1592: ``(text, table)`` of the texts asked about before the last one, newest last, at most
#: ``_MEMO_TEXTS - 1`` of them. None are kept unless keep_several asked for it.
_OLDER_MEMOS: list[tuple] = []
_MEMO_TEXTS = 1
#: What keep_several keeps: the memos of this many texts, and the brace indexes of this many
#: (a save can have two texts, its CRLFs kept or not).
SEVERAL_MEMOS = 4
SEVERAL_INDEXES = 4
#: With less than this left for the processes to ask for (start_warmup.free_commit_mb), one
#: save's are kept again, for the rest of the session.
SEVERAL_COMMIT_MB = 8192
_several_log = None


def keep_several(log=None) -> None:
    """#1592: keep the memos and the brace indexes of the last few saves' texts, not of one.

    With a save every 20 to 40 s the readers of one process are on two or three saves at a
    time: the tree's pages on one, the watch's pass on the next, an order's read on the one
    after. With room for one, each took the others' memos and index away, and every one of
    them was made again or done without (a scan of the whole text). Costs memory, so it is
    asked for only where nobody plays and the PC has room (cli._save_turn). What is kept is
    bounded by the two numbers above, whatever is read, and it ends by itself when memory
    runs short (_room_for_several). ``log``: where that is said."""
    global _MEMO_TEXTS, _several_log
    _MEMO_TEXTS, _several_log = SEVERAL_MEMOS, log
    saveindex.keep_at_most(SEVERAL_INDEXES)


def keep_one() -> None:
    """One save's memos and indexes again, as without keep_several: the others go now."""
    global _MEMO_TEXTS
    with _MEMO_LOCK:
        _MEMO_TEXTS = 1
        _OLDER_MEMOS.clear()
    saveindex.keep_at_most(2)


def _room_for_several() -> bool:
    """Looked at after each save pass: whether the PC still has the memory for several. When
    it has not, one save's are kept from here on (no way back: it would come and go)."""
    from ..start_warmup import free_commit_mb

    free = free_commit_mb()
    if free is None or free >= SEVERAL_COMMIT_MB:
        return True
    keep_one()
    if _several_log is not None:
        _several_log(f"saves: {free} MB of memory left to ask for, under {SEVERAL_COMMIT_MB}: the "
                     "memos and indexes of one save are kept from now on, not of several")
    return False


def _older_to_front(text: str) -> None:
    """Make ``text``'s memos, when they are among the older ones, the last text's."""
    global _TEXT_MEMO
    with _MEMO_LOCK:
        for at, entry in enumerate(_OLDER_MEMOS):
            if entry[0] is text:
                del _OLDER_MEMOS[at]
                _set_aside()
                _TEXT_MEMO = entry
                return


def _set_aside() -> None:
    """Under the lock: the last text's memos go among the older ones, where any are kept."""
    if _TEXT_MEMO is not None and _MEMO_TEXTS > 1:
        _OLDER_MEMOS.append(_TEXT_MEMO)
        del _OLDER_MEMOS[:-(_MEMO_TEXTS - 1)]


def text_memo(text: str, key, make):
    """``make()`` for ``text``, computed once per text object (the last text only, or the last
    few: keep_several). The value is shared: callers must not change it."""
    global _TEXT_MEMO
    held = _TEXT_MEMO
    if _OLDER_MEMOS and (held is None or held[0] is not text):
        _older_to_front(text)
        held = _TEXT_MEMO
    if held is not None and held[0] is text:
        table = held[1]
        if key in table:
            return table[key]
    else:
        table = {}
    value = make()
    with _MEMO_LOCK:
        held = _TEXT_MEMO
        if held is not None and held[0] is text:
            held[1][key] = value
            return value
        for entry in _OLDER_MEMOS:              # another text was asked about meanwhile
            if entry[0] is text:
                entry[1][key] = value
                return value
        table[key] = value
        _set_aside()
        _TEXT_MEMO = (text, table)
    return value


def memo_held(text: str, key, default=None):
    """The value ``text_memo`` holds for ``text`` and ``key`` now, ``default`` without one.
    Nothing is made and no text's memos are moved."""
    held = _TEXT_MEMO
    if held is not None and held[0] is text:
        return held[1].get(key, default)
    for entry in list(_OLDER_MEMOS):
        if entry[0] is text:
            return entry[1].get(key, default)
    return default


#: #1634: the values text_memo_once is making: ``(id of the text, key)`` -> ``[its lock, how
#: many threads are at it]``, under _MEMO_LOCK. An entry is there only while a thread is at it,
#: and that thread holds the text, so the id names no other text meanwhile.
_MAKING: dict[tuple, list] = {}


def text_memo_once(text: str, key, make):
    """``text_memo`` for a value that takes long to make and that several threads ask for at
    the same time (#1634: the reading of a save an order is placed by). The first to ask makes
    it. The others wait for that one and take its value, and make none of their own: a memo
    alone lets each of them make it.

    The wait is only for the making itself, which the one who waits would else do as well, so
    nobody waits longer than before. For that ``make`` must wait for nothing: it asks for no
    heavy turn (a caller that wants one for the making takes it before it calls this, and a
    thread with a turn in its hand may then wait here for a maker that never needs it), and
    it does not ask for the same value itself. When ``make`` raises, nothing is kept, and the
    next to ask makes the value again."""
    slot = (id(text), key)
    with _MEMO_LOCK:
        entry = _MAKING.get(slot)
        if entry is None:
            entry = _MAKING[slot] = [threading.Lock(), 0]
        entry[1] += 1
    try:
        with entry[0]:
            return text_memo(text, key, make)
    finally:
        with _MEMO_LOCK:
            entry[1] -= 1
            if not entry[1]:
                _MAKING.pop(slot, None)


def keep_memos_of(*texts: str) -> None:
    """Let go of the memos kept over a text that is none of ``texts``, and of that text with
    them (hooks.settle_texts, #1418). Not where the last few are kept (keep_several): readers
    are still on them, and their number is the bound."""
    global _TEXT_MEMO
    if _MEMO_TEXTS > 1 and _room_for_several():
        return
    with _MEMO_LOCK:
        held = _TEXT_MEMO
        if held is not None and not any(held[0] is text for text in texts):
            _TEXT_MEMO = None


def find_save_dir(explicit: Path | None = None) -> Path | None:
    """Locate the save folder, including a Documents redirected into OneDrive."""
    return find_in_game_dir("save games", explicit=explicit)


def save_files(save_dir: Path) -> list[tuple[Path, float]]:
    """The finished saves in a folder with their mtimes, newest first. A save the game is still
    writing is ``<name>_temp.hoi4`` until it is renamed: live 12-15 the micro controller picked
    one up and it was gone before it could be read. A file that vanishes while listed is left out."""
    out = []
    for path in Path(save_dir).glob("*.hoi4"):
        if path.stem.endswith("_temp"):
            continue
        try:
            out.append((path, path.stat().st_mtime))
        except OSError:
            continue
    out.sort(key=lambda pm: pm[1], reverse=True)
    return out


def latest_save(save_dir: Path) -> Path | None:
    saves = save_files(save_dir)
    return saves[0][0] if saves else None


def _entry_spans(text: str, start: int = 0, end: int | None = None, *,
                 root: bool = True) -> dict[str, list[tuple[int, int]]]:
    """Index direct assignments in a container, skipping nested data in one pass.

    ``root`` is the whole text; otherwise ``start`` is just inside a container, whose own
    closing brace ends the index.

    #637: with the save's brace index (saveindex) the nested blocks are stepped over, not
    scanned, and only the text between them is read; _entry_spans_scan is the scan it must
    match, and what answers when there is no index."""
    end = len(text) if end is None else end
    index = saveindex.of(text)
    if index is not None:
        spans = _entry_spans_indexed(index, text, start, end, root)
        if spans is not None:
            return spans
    return _entry_spans_scan(text, start, end, root=root)


def _entry_spans_indexed(index, text: str, start: int, end: int, root: bool):
    """_entry_spans read off the brace index, or None when the scan has to decide (a start
    inside a string, a block still open where the text ends)."""
    if start < 0 or end > len(text) or not index.outside(start):
        return None
    pos, mate, opens, count = index.pos, index.mate, index.opens, index.count
    spans: dict[str, list[tuple[int, int]]] = {}
    pending: tuple[str, int] | None = None
    k = index.first(start)
    at = start
    while True:
        brace = int(pos[k]) if k < count else end
        for match in _STRUCTURE.finditer(text, at, min(brace, end)):
            key = match.group("key")
            if key is not None:
                if pending is not None:
                    spans.setdefault(pending[0], []).append((pending[1], match.start()))
                pending = (_unquote(key), match.start())
        if brace >= end:
            break
        if opens[k]:
            close = int(mate[k])
            after = int(pos[close]) + 1
            if after > end:
                return None           # the text ends inside this block
            at, k = after, close + 1
        elif root:
            at, k = brace + 1, k + 1  # a stray closer at the root closes nothing
        else:
            if pending is not None:
                spans.setdefault(pending[0], []).append((pending[1], brace))
            return spans              # a nested container's own closing brace ends it
    if pending is not None:
        spans.setdefault(pending[0], []).append((pending[1], end))
    return spans


def _entry_spans_scan(text: str, start: int = 0, end: int | None = None, *,
                      root: bool = True) -> dict[str, list[tuple[int, int]]]:
    """_entry_spans by scanning the text: nested blocks are read to find where they end."""
    end = len(text) if end is None else end
    depth = 0
    spans: dict[str, list[tuple[int, int]]] = {}
    pending: tuple[str, int] | None = None

    def finish(stop: int) -> None:
        if pending is not None:
            key, begin = pending
            spans.setdefault(key, []).append((begin, stop))

    pos = start
    while True:
        if depth:
            for match in _NESTED.finditer(text, pos, end):
                token = match.group()
                if token == "{":
                    depth += 1
                elif token == "}":
                    depth -= 1
                    if not depth:
                        break
            if depth:
                break             # the text ends inside a block: its entry never closed
            pos = match.end()
            continue
        for match in _STRUCTURE.finditer(text, pos, end):
            token = match.group()
            if token == "{":
                depth = 1
                pos = match.end()
                break
            if token == "}":
                if root:
                    continue      # a stray closer at the root closes nothing; keep indexing
                finish(match.start())
                return spans      # a nested container's own closing brace ends it
            if match.group("key") is not None:
                finish(match.start())
                pending = (_unquote(match.group("key")), match.start())
        if not depth:
            break
    if depth == 0:
        finish(end)
    return spans


def top_level_spans(text: str) -> dict[str, list[tuple[int, int]]]:
    """Index top-level entries by brace depth, independent of indentation.

    Only assignments, braces, strings and comments are scanned. Nested blocks
    are never materialized; numeric arrays do not become Python token lists.
    """
    return text_memo(text, "top_level_spans", lambda: _entry_spans(text))


def extract(text: str, keys: set[str], *, spans: dict | None = None) -> dict:
    """Parse selected entries only. Missing keys never trigger a whole-save parse."""
    if spans is None:
        spans = top_level_spans(text)
    parsed: dict = {}
    for key in keys:
        values = []
        for start, end in spans.get(key, []):
            chunk = parse_clausewitz(text[start:end])
            if key in chunk:
                values.append(chunk[key])
        if values:
            parsed[key] = values[0] if len(values) == 1 else values
    return parsed


def _children(text: str, span: tuple[int, int]) -> dict[str, list[tuple[int, int]]]:
    start, end = span
    tokens = (m for m in TOKEN.finditer(text, start, end) if not m.group().startswith("#"))
    prefix = [next(tokens, None) for _ in range(3)]
    if prefix[2] is None or prefix[2].group() != "{":
        return {}
    return _entry_spans(text, prefix[2].end(), end, root=False)


def _root_blocks(text: str, key: str) -> list[tuple[int, int]]:
    """``(line start, index of the brace)`` for every ``key={`` that opens at column 0. Found
    with ``str.find``, not an index of the whole save: indexing 95 MB by structure took 10 s,
    and a regex over every line 1.6 s; this is milliseconds."""
    return text_memo(text, ("root_blocks", key), lambda: _find_root_blocks(text, key))


def line_matches(text: str, body: re.Pattern, indent: str, start: int = 0, end: int | None = None,
                 *, lead: int = 0, limit: int | None = None) -> list[re.Match] | None:
    """The matches of a pattern anchored at the start of a line, or None when the text has no
    index (the caller then runs its regex).

    ``body`` is the pattern from the line's first character on, and must begin with exactly
    ``indent`` (tabs and spaces) and then something that is neither. With ``lead=0`` the result
    is what ``re.compile("^" + body, re.M).finditer(text, start, end)`` yields; with ``lead=1``
    what ``re.compile("\\n" + body).finditer(text, start, end)`` yields, each match one character
    short at its start (the newline). Only the lines with that indentation are tried
    (saveindex.Index.lines): a ``^`` pattern tries every line of the save, five million of them
    (#637: 2 s a pattern on a 1941 save, 4 s of a tree build in the country order alone)."""
    index = saveindex.of(text)
    if index is None:
        return None
    end = len(text) if end is None else min(end, len(text))
    out: list[re.Match] = []
    resume = start
    for line in index.lines_between(indent, start + lead, end):
        if line - lead < resume:
            continue                  # inside the match before it
        match = body.match(text, line, end)
        if match is not None:
            out.append(match)
            if limit is not None and len(out) >= limit:
                break
            resume = match.end()
    return out


def line_search(text: str, body: re.Pattern, pattern: re.Pattern, start: int = 0,
                end: int | None = None, indent: str = "") -> re.Match | None:
    """``pattern.search(text, start, end)`` for a ``pattern`` that is ``^`` + ``body`` in
    multiline mode, where ``body`` begins with ``indent`` and then a character that is neither
    tab nor space: looked up among the lines with that indentation when the text has an index
    (line_matches), searched for by the pattern otherwise."""
    found = line_matches(text, body, indent, start, end, limit=1)
    if found is None:
        return pattern.search(text, start, len(text) if end is None else end)
    return found[0] if found else None


def brace_close(text: str, open_at: int) -> int | None:
    """Where the ``}`` is that closes the ``{`` at ``open_at``, when the save's brace index
    knows that brace; None when it does not (no index, a brace inside a string) and the caller
    counts braces itself."""
    index = saveindex.of(text)
    if index is None or text[open_at:open_at + 1] != "{":
        return None
    end = index.closing(text, open_at)
    return end - 1 if isinstance(end, int) else None


def brace_closes(text: str, opens: list[int]) -> list[int] | None:
    """brace_close for each offset of ``opens`` (ascending), in one lookup. None when the text
    has no index or one of the offsets is not a brace the index knows (inside a string, not a
    ``{``): the caller then asks one at a time, or counts."""
    index = saveindex.of(text)
    if index is None:
        return None
    return index.closes(opens)


_ASSIGNS_BLOCK = re.compile(r"[ \t]*=[ \t]*\{")


def _find_root_blocks(text: str, key: str) -> list[tuple[int, int]]:
    after = _ASSIGNS_BLOCK
    index = saveindex.of(text)
    if index is not None and key and key[0] not in " \t":
        size = len(key)
        return [(begin, m.end() - 1) for begin in index.lines_between("", 0, len(text))
                if text.startswith(key, begin) and (m := after.match(text, begin + size))]
    needle = "\n" + key
    starts = [0] if text.startswith(key) else []
    pos = text.find(needle)
    while pos != -1:
        starts.append(pos + 1)
        pos = text.find(needle, pos + 1)
    return [(begin, m.end() - 1) for begin in starts
            if (m := after.match(text, begin + len(key)))]


#: What the search by layout returns when the text is not laid out the way a real save is
#: (compact, quoted keys, everything on one line): the caller then indexes by structure.
_UNSURE = object()


def _country_by_layout(text: str, tag: str):
    """The player's country found the way a real save lays it out, or ``_UNSURE``.

    Countries sit at the indentation of the first key inside ``countries`` (one tab). Anything
    deeper is nested in another country (``GER={ SWE={opinion=...} }``), and a country written
    at column 0 cannot be told from a nested block at column 0 (``CAN={`` inside ENG's), so
    that layout is ``_UNSURE``. The tag is searched for on from the start of ``countries``
    instead of brace-matching the whole container first: on a 66 MB save it is 3 million
    lines, and walking its braces was 1.8 s of the 4 s a read took. One country is 0.3 MB.
    """
    containers = _root_blocks(text, "countries")
    if len(containers) > 1:
        return None                      # the same root block twice: ambiguous
    if not containers:
        return _UNSURE if "countries" in text else None
    start = containers[0][1]
    first = re.compile(r"^([ \t]*)[A-Za-z0-9_\-]+[ \t]*=", re.M).search(text, start + 1)
    if not first or not first.group(1):
        return _UNSURE if first else None
    indent = first.group(1)
    if _TAG_LIKE.fullmatch(tag):
        offsets = text_memo(text, ("countries", start, indent),
                            lambda: _country_offsets(text, start, indent))
        found = offsets.get(tag)
        if found is None:
            return None
        begin, brace = found
    else:
        match = re.compile(rf"^{re.escape(indent)}{re.escape(tag)}[ \t]*=[ \t]*\{{",
                           re.M).search(text, start)
        if not match:
            return None
        begin, brace = match.start(), match.end() - 1
    end = _closing_brace(text, brace)
    if end is None:
        return None
    block = parse_clausewitz(text[begin:end]).get(tag)
    return block if isinstance(block, dict) else None


#: A tag the countries index (_country_offsets) can hold: what its pattern reads as a key.
_TAG_LIKE = re.compile(r"[A-Za-z0-9_\-]+")


def _country_offsets(text: str, start: int, indent: str) -> dict[str, tuple[int, int]]:
    """``tag -> (line start, index of its brace)`` of the first ``<indent>TAG = {`` line from
    ``start`` on, for every tag at once: the search _country_by_layout made per tag, from the
    start of ``countries`` each time (#637), made once for the save."""
    out: dict[str, tuple[int, int]] = {}
    body = rf"{re.escape(indent)}([A-Za-z0-9_\-]+)[ \t]*=[ \t]*\{{"
    found = line_matches(text, re.compile(body), indent, start) if indent.strip(" \t") == "" else None
    if found is None:
        found = re.compile("^" + body, re.M).finditer(text, start)
    for match in found:
        out.setdefault(match.group(1), (match.start(), match.end() - 1))
    return out


def country_block(text: str, tag: str, *, spans: dict | None = None) -> dict | None:
    """Parse only countries' direct TAG child, never another country's reference.

    A save laid out as the game writes it is searched by layout (:func:`_country_by_layout`,
    fast); any other text, or a caller that passes the index it already built, uses the direct
    children of ``countries`` found by structure. Either way a country that appears twice, or
    whose block never closes, is withheld.
    """
    if spans is None:
        found = _country_by_layout(text, tag)
        if found is not _UNSURE:
            return found
        spans = top_level_spans(text)
    ranges = []
    for container in spans.get("countries", []):
        ranges.extend(_children(text, container).get(tag, []))
    # Duplicates anywhere in the countries containers are ambiguous.
    if len(ranges) != 1:
        return None
    start, end = ranges[0]
    block = parse_clausewitz(text[start:end]).get(tag)
    return block if isinstance(block, dict) else None


def save_date(raw: str) -> str | None:
    """``1936.1.1.12`` -> ``1936-01-01``. The hour is noise here."""
    from .logtail import parse_date

    return parse_date(str(raw).strip('"'))


_BRACE_SCAN = re.compile(rf'([{{}}])|{_QUOTED}|\#[^\r\n]*')
_BRACE_SKIP = re.compile(rf'{_SHALLOW}|([{{}}])|{_QUOTED}|\#[^\r\n]*')


def _closing_brace(text: str, open_at: int) -> int | None:
    """Index just past the ``}`` that closes the ``{`` at ``open_at``, or None when it never
    closes (a save being written). Strings and comments are skipped, so their braces are inert.

    #637: looked up in the save's brace index when it has one; _closing_brace_scan otherwise."""
    index = saveindex.of(text)
    if index is not None:
        end = index.closing(text, open_at)
        if end is not saveindex.UNSURE:
            return end
    return _closing_brace_scan(text, open_at)


def _closing_brace_scan(text: str, open_at: int) -> int | None:
    """_closing_brace by counting the braces from ``open_at`` on."""
    depth = 0
    scan = _BRACE_SCAN
    if text[open_at:open_at + 1] == "{":
        depth, open_at, scan = 1, open_at + 1, _BRACE_SKIP     # inside it: whole blocks skip
    for match in scan.finditer(text, open_at):
        brace = match.group(1)
        if brace is None:
            continue
        if brace == "{":
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                return match.end()
    return None


def matching_brace(text: str, open_at: int) -> int:
    """Index just past the ``}`` that closes the ``{`` at ``open_at``.

    Counts braces and skips strings and comments; this is what finds a block's end, because
    indentation cannot: a real save writes some nested blocks at column 0 (``CAN={`` inside
    ENG's country block). Returns ``len(text)`` for a block that never closes, which is how a
    save being written looks.
    """
    end = _closing_brace(text, open_at)
    return len(text) if end is None else end


def top_block(text: str, key: str, *, spans: dict | None = None) -> dict | None:
    """Parse one complete root block, withholding absent, duplicate or unfinished entries.

    A block at column 0 (every real save) is found by searching; a text laid out otherwise
    (compact, quoted keys) is indexed by structure."""
    if spans is None:
        found = _root_blocks(text, key)
        if len(found) > 1:
            return None
        if found:
            end = _closing_brace(text, found[0][1])
            if end is None:
                return None
            value = parse_clausewitz(text[found[0][0]:end]).get(key)
            return value if isinstance(value, dict) else None
        if key not in text:
            return None
    value = extract(text, {key}, spans=spans).get(key)
    return value if isinstance(value, dict) else None


def parse_clausewitz(text: str) -> dict:
    """Parse Paradox's key=value / key={...} format into nested dicts.

    Repeated keys become lists. Bare values inside a block are collected under
    the ``"_items"`` key. This handles text saves; binary ironman is out of scope.

    One loop with a stack of open blocks, not a call per block (#637: a 1941 save's tree build
    spent about a third of its parse time in the recursion); _parse_clausewitz_recursive is the
    reading it must match, kept for the test that compares them.

    #637 again: a text with no escape, comment or unclosed string (every block of a real save)
    is split into tokens without the regex and its plain runs are taken whole (_plain_tokens,
    _assemble); _parse_clausewitz_loop reads any other text, one token at a time as before.
    """
    tokens = _plain_tokens(text)
    if tokens is not None:
        return _assemble(tokens)
    return _parse_clausewitz_loop(text)


#: Stands for a string while the text around it is split (_plain_tokens).
_STRING = "\x00"


def _plain_tokens(text: str) -> list[str] | None:
    """``TOKEN.findall(text)`` with every string already unquoted, or None when the text is
    not plain: an escape, a comment, a string that never closes, a NUL, or a string that would
    read as a brace or an equals sign once its quotes are off.

    Without an escape a string runs from one quote to the next, so splitting on the quote
    gives the text outside strings and the strings by turns; outside them a token ends at
    white space, a brace or ``=``, which is what ``str.split`` cuts on once those three have
    spaces around them (``\\s`` and ``str.split`` agree on what white space is)."""
    if "\\" in text or "#" in text or _STRING in text:
        return None
    parts = text.split('"')
    if not len(parts) & 1:
        return None
    if len(parts) == 1:
        return text.replace("{", " { ").replace("}", " } ").replace("=", " = ").split()
    bodies = parts[1::2]
    if "{" in bodies or "}" in bodies or "=" in bodies:
        return None
    tokens = (" \x00 ".join(parts[0::2]).replace("{", " { ").replace("}", " } ")
              .replace("=", " = ").split())
    find = tokens.index
    at = -1
    for body in bodies:
        at = find(_STRING, at + 1)
        tokens[at] = body
    return tokens


def _assemble(tokens: list[str]) -> dict:
    """The parse loop over _plain_tokens: _parse_clausewitz_loop with nothing left to unquote,
    and a run of bare values (a number array: half the tokens of the air and weather blocks)
    put into its block in one step instead of one value at a time."""
    root: dict = {}
    block = root
    stack: list[dict] = []
    n = len(tokens)
    find = tokens.index
    slow_to = 0                   # a run that was not all bare values: no second look before here
    i = 0
    while i < n:
        tok = tokens[i]
        i += 1
        if tok == "}":
            if not stack:
                return root           # a closer at the root ends the parse, as it always has
            block = stack.pop()
            continue
        if tok == "{":
            child: dict = {}
            items = block.get("_items")
            if items is None:
                block["_items"] = [child]
            else:
                items.append(child)
            stack.append(block)
            block = child
            continue
        if i < n and tokens[i] == "=":
            i += 1
            if i >= n:
                return root
            value: object = tokens[i]
            i += 1
            if value == "}":          # `key=}`: no value, and the brace closes THIS block, once
                if not stack:
                    return root
                block = stack.pop()
                continue
            if value == "{":
                value = {}
                if tok in block:
                    held = block[tok]
                    if not isinstance(held, list):
                        block[tok] = held = [held]
                    held.append(value)
                else:
                    block[tok] = value
                stack.append(block)
                block = value       # type: ignore[assignment]
            elif tok in block:
                held = block[tok]
                if not isinstance(held, list):
                    block[tok] = held = [held]
                held.append(value)
            else:
                block[tok] = value
        else:
            items = block.get("_items")
            if items is None:
                block["_items"] = items = [tok]
            else:
                items.append(tok)
            # More bare values behind it: up to the closing brace they go in together, when
            # nothing among them is an entry or a block.
            if i >= slow_to and i + 1 < n and tokens[i] != "}" and type(items) is list:
                try:
                    end = find("}", i)
                except ValueError:
                    end = n
                run = tokens[i:end]
                if "=" in run or "{" in run:
                    slow_to = end
                else:
                    items.extend(run)
                    i = end
    return root


def _parse_clausewitz_loop(text: str) -> dict:
    """parse_clausewitz one token at a time, for any text: the reading _assemble must match."""
    tokens = TOKEN.findall(text)
    if "#" in text:      # comments are matched so their braces are inert, then dropped
        tokens = [t for t in tokens if t[0] != "#"]
    root: dict = {}
    block = root
    stack: list[dict] = []
    n = len(tokens)
    i = 0
    while i < n:
        tok = tokens[i]
        i += 1
        if tok == "}":
            if not stack:
                return root           # a closer at the root ends the parse, as it always has
            block = stack.pop()
            continue
        if tok == "{":
            child: dict = {}
            items = block.get("_items")
            if items is None:
                block["_items"] = [child]
            else:
                items.append(child)
            stack.append(block)
            block = child
            continue
        if i < n and tokens[i] == "=":
            i += 1
            if i >= n:
                return root
            value_tok = tokens[i]
            i += 1
            if value_tok == "}":      # `key=}`: no value, and the brace closes THIS block, once
                if not stack:
                    return root
                block = stack.pop()
                continue
            if value_tok == "{":
                value: object = {}
            else:
                value = _unquote(value_tok) if value_tok[0] == '"' else value_tok
            key = _unquote(tok) if tok[0] == '"' else tok
            if key in block:
                held = block[key]
                if not isinstance(held, list):
                    block[key] = held = [held]
                held.append(value)
            else:
                block[key] = value
            if value_tok == "{":
                stack.append(block)
                block = value       # type: ignore[assignment]
        else:
            items = block.get("_items")
            got = _unquote(tok) if tok[0] == '"' else tok
            if items is None:
                block["_items"] = [got]
            else:
                items.append(got)
    return root


def _parse_clausewitz_recursive(text: str) -> dict:
    """parse_clausewitz as it was before #637, one call per block: the reference its test reads
    real and odd texts with."""
    tokens = TOKEN.findall(text)
    if "#" in text:
        tokens = [t for t in tokens if t[0] != "#"]
    pos = 0

    def parse_block() -> dict:
        nonlocal pos
        block: dict = {}
        while pos < len(tokens):
            tok = tokens[pos]
            if tok == "}":
                pos += 1
                return block
            pos += 1
            if tok == "{":
                block.setdefault("_items", []).append(parse_block())
                continue
            if pos < len(tokens) and tokens[pos] == "=":
                pos += 1
                if pos >= len(tokens):
                    return block
                if tokens[pos] == "}":
                    pos += 1
                    return block
                value_tok = tokens[pos]
                if value_tok == "{":
                    pos += 1
                    value: object = parse_block()
                else:
                    pos += 1
                    value = _unquote(value_tok)
                key = _unquote(tok)
                if key in block:
                    if not isinstance(block[key], list):
                        block[key] = [block[key]]
                    block[key].append(value)
                else:
                    block[key] = value
            else:
                block.setdefault("_items", []).append(_unquote(tok))
        return block

    return parse_block()


#: The order unknown_fields is reported in (and its complete vocabulary).
_FIELD_ORDER = [
    "political_power", "stability", "war_support", "manpower",
    "civilian_factories", "military_factories", "dockyards", "fuel", "convoys",
    "research", "production", "construction", "divisions", "fronts", "wars",
    "completed_focuses", "national_focus", "delegated_armies", "ai_directives",
    "posture", "theater_postures",
]


def read_save(path: Path) -> dict:
    """Read the pieces of a text save the mapping needs, and nothing else.

    Returns ``{date, player, country, owned_states, division_templates,
    equipment_names}``. The save is ~60 MB, of which the player's country is
    ~0.3 MB; each block is cut out by brace matching and parsed alone. A binary
    save (the game's default) is refused with the setting that fixes it.
    """
    path = Path(path)
    magic = read_shared(path, 8)
    if magic.startswith(b"HOI4bin") or bytes(1) in magic:
        raise ValueError(
            f"{path.name} is a binary save (starts {magic[:7]!r}). Set save_as_binary=no in "
            "settings.txt and save again: this adapter reads text saves only."
        )
    text = read_text(path)
    raw = _head(text)
    player = raw.get("player")
    if not isinstance(player, str):
        return raw
    raw["country"] = country_block(text, player)
    raw["historical"] = historical_ai(text)
    states = top_block(text, "states") or {}
    raw["owned_states"] = {
        sid: state for sid, state in states.items()
        if isinstance(state, dict) and state.get("owner") == player
    }
    templates = top_block(text, "division_templates") or {}
    raw["division_templates"] = _reference_names([
        t for t in _as_list(templates.get("division_template"))
        if isinstance(t, dict) and t.get("country") == player
    ], "name")
    raw["equipment_names"] = _equipment_names_fast(text, typed=True) or _equipment_names(
        top_block(text, "equipments") or {})
    return raw


#: The new-game screen's "Historical AI Focuses" box, as a save writes it: ``historical=0``
#: or ``=1`` one tab deep in the top-level ``gameplaysettings`` block of the header. (A
#: ``historical={`` block further down, in ``character_manager``, is something else.)
GAMEPLAY_SETTINGS = re.compile(r"^gameplaysettings[ \t]*=[ \t]*\{(.*?)^\}", re.M | re.S)
HISTORICAL = re.compile(r"^[ \t]*historical[ \t]*=[ \t]*(0|1|yes|no)\b", re.M)


def historical_ai(text: str) -> bool | None:
    """The Historical AI Focuses rule from a save's text: True (on), False (off), or
    None when the save does not say (an older layout, or a trimmed fixture)."""
    block = GAMEPLAY_SETTINGS.search(text)
    found = HISTORICAL.search(block.group(1)) if block else None
    return None if found is None else found.group(1) in ("1", "yes")


def read_historical_ai(path: Path, head_bytes: int = 262144) -> bool | None:
    """:func:`historical_ai` for a save file, reading only its first ``head_bytes``: the
    setting sits in the header (line ~95 of 157k), so a 66 MB save is not read whole.
    A binary save, or one that cannot be opened, reads as None."""
    try:
        data = read_shared(Path(path), head_bytes)       # never in the game's way (#1467)
    except OSError:
        return None
    if data.startswith(b"HOI4bin") or bytes(1) in data[:8]:
        return None
    return historical_ai(data.decode("utf-8", errors="replace"))


def game_rule(text: str, token: str) -> str | None:
    """The option a save's text records for the game rule ``token`` (``GER_ai_behavior``), or
    None. The harness has not yet seen where a real save writes its rules, so this looks for
    ``token = "OPTION"`` (or a bare word) anywhere in the text it is given; #160's live check
    confirms the spot."""
    found = re.search(r"^[ \t]*" + re.escape(token) + r'[ \t]*=[ \t]*"?([A-Za-z0-9_]+)"?', text, re.M)
    if found:
        return found.group(1)
    # A real 1.20 save has a top-level ``game_rules={ }`` block about 34 kB in, and it was empty
    # in a game started with every rule at its default (GER_1948_03_27_01, 2026-11-22): a rule
    # missing from a block that is there is at its default.
    if re.search(r"^game_rules[ \t]*=[ \t]*\{", text, re.M):
        return "DEFAULT"
    return None


def read_game_rule(path: Path, token: str, head_bytes: int = 262144) -> str | None:
    """:func:`game_rule` for a save file's header (see :func:`read_historical_ai`)."""
    try:
        data = read_shared(Path(path), head_bytes)       # never in the game's way (#1467)
    except OSError:
        return None
    if data.startswith(b"HOI4bin") or bytes(1) in data[:8]:
        return None
    return game_rule(data.decode("utf-8", errors="replace"), token)


def _head(text: str) -> dict:
    """``date`` and ``player``, which a save writes in its first few lines.

    ``extract`` finds them too, but only after indexing every top-level key of
    the file (a second of regex over 66 MB). They are at the top, so the first
    4 kB is enough; a save laid out differently falls back to ``extract``.
    """
    head = text[:4096]
    found = {m.group(1): m.group(2) for m in re.finditer(r'^(date|player)="([^"]*)"', head, re.M)}
    return found if {"date", "player"} <= set(found) else extract(text, {"date", "player"})


def _as_list(value) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _ident(value) -> str:
    """``{ id=21 type=52 }`` -> ``"21"``. The plain id, for the readers that key on it alone
    (world, contested); the save mapping below keeps the type too (:func:`_typed_ref`)."""
    if isinstance(value, dict):
        value = value.get("id")
    return str(value) if value is not None else ""


def _typed_ref(value) -> tuple[str, str] | None:
    """Keep both parts of a typed save reference, never just its numeric id."""
    if isinstance(value, dict) and all(isinstance(value.get(k), str) for k in ("id", "type")):
        return value["id"], value["type"]
    return None


class _Refs(dict):
    """Typed reference ``(id, type)`` -> name. ``by_id`` lists every name an id was given,
    including those of references withheld as duplicates, so a bare id can be matched only
    when exactly one record carries it."""

    def __init__(self):
        super().__init__()
        self.by_id: dict[str, list[str]] = {}
        self._dropped: set = set()

    def add(self, ref: tuple[str, str], name: str) -> None:
        self.by_id.setdefault(ref[0], []).append(name)
        if ref in self._dropped:
            return
        if ref in self:
            del self[ref]            # the same reference twice is ambiguous: neither is trusted
            self._dropped.add(ref)
            return
        self[ref] = name

    def resolve(self, value) -> str | None:
        """The name a save's reference points at: a typed ``{ id= type= }``, or a bare id
        (``division_template_id=21``) when that id is unique among the records."""
        ref = _typed_ref(value)
        if ref is not None:
            return self.get(ref)
        if isinstance(value, str) and value.isdigit():
            found = self.by_id.get(value, [])
            if len(found) == 1:
                return found[0]
        return None


def _resolve(names, value) -> str | None:
    """:meth:`_Refs.resolve` for a typed index; a mapping keyed on the plain id (what the
    world reader builds) is looked up by the plain id."""
    if isinstance(names, _Refs):
        return names.resolve(value)
    return names.get(_ident(value))


def _reference_names(records: list, name_key: str) -> _Refs:
    """Records ``{ id={ id= type= } <name_key>=... }`` -> a reference index. A malformed
    record is skipped and a duplicated reference withheld; neither costs the others."""
    names = _Refs()
    for record in records:
        if not isinstance(record, dict):
            continue
        ref, name = _typed_ref(record.get("id")), record.get(name_key)
        if ref is None or not isinstance(name, str) or not name:
            continue
        names.add(ref, name)
    return names


def _equipment_names(equipments: dict) -> _Refs:
    """Equipment reference -> its name (``infantry_equipment_1``), from the parsed block."""
    records = []
    for name, entries in equipments.items():
        for entry in _as_list(entries):
            if isinstance(entry, dict):
                records.append({"id": entry.get("id"), "name": name})
    return _reference_names(records, "name")


def _equipment_ids(equipments: dict) -> dict[str, str]:
    """Equipment variant id -> its name, keyed on the plain id (what the world reader uses)."""
    names: dict[str, str] = {}
    for name, entries in equipments.items():
        for entry in _as_list(entries):
            if isinstance(entry, dict) and "id" in entry:
                names[_ident(entry["id"])] = name
    return names


_EQUIPMENT_ENTRY = re.compile(
    r"^\t([A-Za-z0-9_]+)=\{[ \t\r]*\n\t\tid=\{ id=(\d+)(?: type=(\d+))?", re.M)
_COLUMN_ZERO_KEY = re.compile(r"^[A-Za-z_]", re.M)


def _equipment_names_fast(text: str, typed: bool = False) -> dict:
    """``_equipment_names`` without parsing the block: 72,000 lines in the checked
    save, of which only the name and id of each entry matter. Empty when the
    layout is not the one a real save has, so the caller parses instead. Keyed on the
    plain id, or with ``typed`` on ``(id, type)`` as :func:`_equipment_names` is."""
    start = re.search(r"^equipments=\{", text, re.M)
    if not start:
        return {}
    end = _COLUMN_ZERO_KEY.search(text, start.end())
    found = _EQUIPMENT_ENTRY.finditer(text, start.end(), end.start() if end else len(text))
    if not typed:
        return {m.group(2): m.group(1) for m in found}
    names = _Refs()
    for m in found:
        if m.group(3) is not None:
            names.add((m.group(2), m.group(3)), m.group(1))
    return names


def _number(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _integer(value) -> int | None:
    number = _number(value)
    return int(number) if number is not None and number.is_integer() else None


def _read_country(state: GameState, country: dict, raw: dict, unknown: set[str]) -> None:
    politics = country.get("politics")
    if isinstance(politics, dict):
        pp = _number(politics.get("political_power"))
        if pp is not None:
            state.political_power = pp
            unknown.discard("political_power")
        ruling = politics.get("ruling_party")
        if isinstance(ruling, str):
            state.ideology = ruling

    # Stability and war support: the country block stores only the BASE value
    # (stability=0.47 where the game showed 82.6%); the modifiers are applied at
    # read time and are not in the save. The bridge mod writes the computed
    # figures into country variables (llmb_stab, llmb_ws, in percent). Without
    # the mod these stay unknown rather than report the base as the figure.
    variables = country.get("variables")
    if isinstance(variables, dict):
        stab, ws = _number(variables.get("llmb_stab")), _number(variables.get("llmb_ws"))
        if stab is not None:
            state.stability = stab / 100.0
            unknown.discard("stability")
        if ws is not None:
            state.war_support = ws / 100.0
            unknown.discard("war_support")

    _read_states(state, raw.get("owned_states"), unknown)
    _read_focus(state, country.get("focus"), unknown)
    _read_fuel(state, country.get("fuel_status"), unknown)
    _read_research(state, country.get("technology"), unknown)
    _read_production(state, country.get("production"), raw.get("equipment_names") or {}, unknown)
    _read_divisions(state, country.get("units"), raw.get("division_templates") or {}, unknown)
    from ..armies import read_army_groups

    state.army_groups = read_army_groups(country)


def _read_states(state: GameState, owned, unknown: set[str]) -> None:
    """Factories and manpower are not country fields: they are the sum over the
    states the country owns. Manpower is the sum of each state's
    ``manpower_pool.available`` (32,980 in the checked save, the top bar's
    "32.98K"); ``locked`` is population not yet recruitable. That sum is the POOL
    (#517): it equals the top bar only while nothing draws on it. Rehearsal 8's
    1943-07-01 save summed 1,119,587 over the states GER owned (1,133,875 over
    those it controlled, which is what the mod's mp_k matches) while the bar read about 260k
    three weeks later, garrisons and training having taken the rest."""
    if not isinstance(owned, dict) or not owned:
        return
    if not all(isinstance(entry, dict) for entry in owned.values()):
        return
    amounts = []
    for entry in owned.values():
        pool = entry.get("manpower_pool")
        amount = _integer(pool.get("available")) if isinstance(pool, dict) else None
        if amount is None or amount < 0:
            break
        amounts.append(amount)
    if len(amounts) == len(owned):
        state.manpower = sum(amounts)
        state.manpower_source = "pool"
        unknown.discard("manpower")
    for building, field in (
        ("industrial_complex", "civilian_factories"),
        ("arms_factory", "military_factories"),
        ("dockyard", "dockyards"),
    ):
        levels = []
        for entry in owned.values():
            buildings = entry.get("buildings")
            if not isinstance(buildings, dict):
                break
            if building not in buildings:
                # A complete buildings object enumerates present buildings.
                levels.append(0)
            else:
                data = buildings[building]
                level = _integer(data.get("level")) if isinstance(data, dict) else None
                if level is None or level < 0:
                    break
                levels.append(level)
        if len(levels) == len(owned):
            setattr(state, field, sum(levels))
            unknown.discard(field)


def _read_focus(state: GameState, focus, unknown: set[str]) -> None:
    """The running focus (``current``) and the finished ones (``completed``, one
    entry per focus, or a single string when there is one). Progress is not read:
    its unit is not established.

    A country block with no ``focus`` entry could mean "none running" or "this
    save does not say", so the running focus stays unknown then. ``completed``
    only exists once a focus has finished, and a country that has finished none
    has no ``focus`` block, so no block is not "none completed" either.
    """
    if not isinstance(focus, dict):
        return
    current = focus.get("current")
    if isinstance(current, str) and current:
        state.national_focus = current
        unknown.discard("national_focus")
    if "completed" in focus:
        state.completed_focuses = [str(f) for f in _as_list(focus["completed"])]
        unknown.discard("completed_focuses")


def _read_fuel(state: GameState, fuel_status, unknown: set[str]) -> None:
    """``fuel_status.fuel``: the stockpile the top bar shows."""
    fuel = _number(fuel_status.get("fuel")) if isinstance(fuel_status, dict) else None
    if fuel is not None:
        state.fuel = fuel
        unknown.discard("fuel")


def _read_research(state: GameState, technology, unknown: set[str]) -> None:
    """``technology.slots`` holds one entry per busy slot, keyed by the
    technology, plus ``empty`` entries for the free ones. Days remaining is not
    stored (only points so far), so it stays None."""
    slots = technology.get("slots") if isinstance(technology, dict) else None
    if not isinstance(slots, dict):
        return
    busy = []
    free = 0
    for name, value in slots.items():
        records = _as_list(value)
        if not records or not all(isinstance(record, dict) for record in records):
            return
        if name == "empty":
            free += len(records)
        else:
            busy.extend([name] * len(records))
    state.research = [ResearchSlot(index=i + 1, technology=name) for i, name in enumerate(busy)]
    state.research += [ResearchSlot(index=len(busy) + i + 1) for i in range(free)]
    unknown.discard("research")


def _read_production(state: GameState, production, names: dict, unknown: set[str]) -> None:
    """One line per ``military_lines`` and ``naval_lines`` entry, and the construction queue.

    Efficiency is the mean of the first ``active_factories`` of the line's
    per-factory ``factory_efficiencies`` (percent); output per day is
    ``speed / cost``, the line's daily IC divided by one unit's IC cost. Those two have
    not been checked for naval lines, which carry neither.

    A line the player (or ``add_equipment_production``) has just opened carries
    ``queued_factories`` and no ``active_factories``, no ``produced``, no
    ``speed``: it has asked for factories and not been given any yet. It is a
    line all the same -- skipping it hid the very line a ``set_production`` had
    made -- so ``factories`` is what the line *requested*, which is also what the
    UI's counter shows.

    Nothing is invented: a line whose equipment cannot be named, or whose factory count is
    not a count, makes the whole set unknown (an incomplete list read as complete would have
    the reflex hand the idle factories to the wrong line). A line that says nothing about
    factories at all keeps ``factories=None``. A production block with no line list is the
    country's empty production, which is known: a country that builds nothing writes none.
    """
    if not isinstance(production, dict):
        return
    lines: list[ProductionLine] = []
    for key, kind in (("military_lines", "military"), ("naval_lines", "naval")):
        for line in _as_list(production.get(key)):
            if not isinstance(line, dict):
                return
            equipment = _resolve(names, line.get("equipment_variant_index"))
            if equipment is None:
                return
            counts = {k: _integer(line.get(k)) for k in
                      ("requested_factories", "active_factories", "queued_factories")
                      if k in line}
            if any(v is None or v < 0 for v in counts.values()):
                return
            active = counts.get("active_factories")
            factories = next((counts[k] for k in
                              ("requested_factories", "active_factories", "queued_factories")
                              if k in counts), None)
            efficiency = output = None
            if kind == "military":
                speed, cost = _number(line.get("speed")), _number(line.get("cost"))
                if speed is not None and speed >= 0 and cost is not None and cost > 0:
                    output = round(speed / cost, 3)
                per_factory = line.get("factory_efficiencies")
                items = per_factory.get("_items") if isinstance(per_factory, dict) else None
                values = [_number(v) for v in _as_list(items)]
                if active is None and factories is not None:
                    efficiency, output = 0.0, output or 0.0   # opened, nothing running yet
                elif active == 0:
                    efficiency = 0.0
                elif (active is not None and len(values) >= active
                        and all(v is not None and 0 <= v <= 100 for v in values[:active])):
                    efficiency = round(sum(values[:active]) / active / 100.0, 4)
            lines.append(ProductionLine(
                equipment=equipment, factories=factories, efficiency=efficiency,
                output_per_day=output, kind=kind,
            ))
    state.production = lines
    unknown.discard("production")
    _read_construction(state, production.get("general_lines"), unknown)


#: The game's building ids -> the harness's names (``console.BUILDING_IDS``, inverted).
BUILDING_NAMES = {
    "industrial_complex": "civilian_factory", "arms_factory": "military_factory",
    "dockyard": "dockyard", "infrastructure": "infrastructure", "air_base": "air_base",
    "anti_air_building": "anti_air", "radar_station": "radar",
    "synthetic_refinery": "synthetic_refinery",
}


def _read_construction(state: GameState, general_lines, unknown: set[str]) -> None:
    """The construction queue: ``production.general_lines`` holds one ``building``
    entry per queued line (and ``rail_way`` ones, which are not buildings).

    Found in a 1.20.0 save by queueing a civilian factory in state 38 and
    looking for it: ``building={ produced=4076.4 cost=10800 speed=120.75
    amount=2 building={ template=industrial_complex location=38 } }``.
    ``cost`` is one level's, ``amount`` the levels still to build, ``produced``
    the progress on the level being built and ``speed`` the points added a day,
    so each level becomes one item, the first carrying the progress. ``state`` is
    the id; whoever has the game's files can turn it into a name.
    """
    if not isinstance(general_lines, dict):
        # No general_lines at all: an empty queue is written as nothing, so a
        # production block that has military lines but no queue means empty.
        general_lines = {}
    items: list[ConstructionItem] = []
    for entry in _as_list(general_lines.get("building")):
        what = entry.get("building") if isinstance(entry, dict) else None
        if not isinstance(what, dict):
            continue
        template = str(what.get("template", ""))
        building = BUILDING_NAMES.get(template, template)
        cost, produced = _number(entry.get("cost")), _number(entry.get("produced")) or 0.0
        speed = _number(entry.get("speed"))
        levels = max(int(_number(entry.get("amount")) or 1), 1)
        for level in range(levels):
            done = produced if level == 0 else 0.0
            items.append(ConstructionItem(
                building=building, state=str(what.get("location", "")),
                progress=round(min(done / cost, 1.0), 4) if cost else 0.0,
                days_remaining=(round((cost - done) / speed) if cost and speed else None)))
    state.construction = items
    unknown.discard("construction")


def _read_divisions(state: GameState, units, templates: dict, unknown: set[str]) -> None:
    """Divisions counted by template name. Location and strength are not read:
    the save gives a province id and raw strength figures, neither in the units
    :class:`DivisionGroup` documents."""
    if not isinstance(units, dict):
        return
    counts: dict[str, int] = {}
    for division in _as_list(units.get("division")):
        if not isinstance(division, dict):
            return
        name = _resolve(templates, division.get("division_template_id"))
        if not name:
            return  # a template we cannot name: say nothing, not a partial count
        counts[name] = counts.get(name, 0) + 1
    state.divisions = [
        DivisionGroup(template=name, count=n, location="unknown", strength=None)
        for name, n in counts.items()
    ]
    unknown.discard("divisions")


class SaveGameAdapter(GameAdapter):
    """Observes the most recent autosave. Writes nothing."""

    supported_actions = frozenset()

    def __init__(self, save_dir: Path | None = None):
        self.save_dir = find_save_dir(save_dir)
        self._last_path: Path | None = None
        self._last_mtime: float = 0.0

    def info(self) -> AdapterInfo:
        return AdapterInfo(
            name="savegame",
            readable=True,
            writable=False,
            clock_control=False,
            notes=f"save_dir={self.save_dir or 'not found'}; non-ironman text saves only",
        )

    def read_state(self) -> GameState:
        if not self.save_dir:
            raise FileNotFoundError(
                "No HOI4 save directory found. Set HOI4_SAVE_DIR to the folder holding *.hoi4."
            )
        path = latest_save(self.save_dir)
        if not path:
            raise FileNotFoundError(f"No *.hoi4 saves in {self.save_dir}.")
        self._last_path, self._last_mtime = path, path.stat().st_mtime
        return self._to_state(read_save(path))

    def _to_state(self, raw: dict) -> GameState:
        """Map what :func:`read_save` collected onto GameState.

        Every field read below was checked against a live game (docs/adapters.md,
        tests/test_savegame_mapping.py). What a save does not hold stays in
        ``unknown_fields`` rather than defaulting to a confident zero: wars and
        fronts, convoys and the native AI's standing orders are not in the
        country block. The construction queue is: ``production.general_lines``,
        and an empty queue is the absence of that key (439 production blocks in
        the checked 1.20.0 save, 102 with the key, none with it empty).
        """
        state = GameState(raw=raw)
        # This used to keep only the year: '1936.1.1.12'.split('.')[0].
        state.date = save_date(raw.get("date", "")) or state.date
        player = raw.get("player")
        if isinstance(player, str):
            state.country = player
        # Everything is unknown until a read below says otherwise. This also
        # covers what is never read here: "construction", "fronts", "wars",
        # "completed_focuses", and the hybrid-control fields, which must not
        # pass for "no directive standing" or "no focus running".
        unknown = set(_FIELD_ORDER)
        country = raw.get("country")
        if isinstance(country, dict):
            _read_country(state, country, raw, unknown)
        state.unknown_fields = [name for name in _FIELD_ORDER if name in unknown]
        return state

    def apply(self, call: ActionCall) -> ActionResult:
        return self.unsupported(call)

    def advance(self, days: int) -> GameState:
        """Saves cannot be driven forward. Poll until a newer autosave appears."""
        raise NotImplementedError(
            "SaveGameAdapter is read-only. Wrap it in CompositeAdapter with a "
            "clock-capable sink, or poll wait_for_new_save()."
        )

    def wait_for_new_save(self, timeout_s: float = 300.0, poll_s: float = 5.0) -> GameState:
        """Block until the autosave file changes, then return the new snapshot."""
        import time

        deadline = time.monotonic() + timeout_s
        previous = self._last_mtime
        while time.monotonic() < deadline:
            if self.save_dir:
                path = latest_save(self.save_dir)
                if path and path.stat().st_mtime > previous:
                    return self.read_state()
            time.sleep(poll_s)
        raise TimeoutError(f"No new save within {timeout_s}s.")


def inspect(path: Path, limit: int = 100) -> str:
    """What a real save actually contains, for finishing the mapping (#6).

    The mapping from save blocks to GameState has to be checked against a real
    save, not written from a wiki: block names move between patches. This
    prints what there is to map -- the top-level entries by size, and the
    player country's own keys with a sample of each value -- so that work
    starts from the file rather than from memory.
    """
    text = read_text(Path(path))
    spans = top_level_spans(text)
    head = extract(text, {"date", "player"}, spans=spans)
    lines = [
        f"{path}  ({len(text) / 1_000_000:.1f} MB)",
        f"date     {head.get('date', '?')}  -> {save_date(head.get('date', '')) or 'unparsed'}",
        f"player   {head.get('player', '?')}",
    ]
    if not spans:
        lines.append("no top-level layout found (one-line or binary save?); nothing more to show")
        return "\n".join(lines)
    sizes = sorted(
        ((key, sum(end - start for start, end in ranges), len(ranges)) for key, ranges in spans.items()),
        key=lambda item: -item[1],
    )
    lines.append("")
    lines.append(f"top-level entries ({len(sizes)}), largest first:")
    for key, size, count in sizes[:25]:
        lines.append(f"  {key:<32} {size / 1000:>10,.0f} kB" + (f"  x{count}" if count > 1 else ""))
    player = head.get("player")
    if not isinstance(player, str):
        return "\n".join(lines)
    block = country_block(text, player, spans=spans)
    lines.append("")
    if block is None:
        lines.append(f"no countries={{ {player}={{...}} }} block: the player country lives somewhere "
                     "else in this version. Look for it among the entries above.")
        return "\n".join(lines)
    lines.append(f"{player}'s block: {len(block)} keys")
    for key, value in list(block.items())[:limit]:
        lines.append(f"  {key:<32} {_sample(value)}")
    if len(block) > limit:
        lines.append(f"  ... and {len(block) - limit} more")
    return "\n".join(lines)


def _sample(value) -> str:
    if isinstance(value, dict):
        keys = [k for k in value if k != "_items"]
        return "{ " + " ".join(keys[:6]) + (" ..." if len(keys) > 6 else "") + " }"
    if isinstance(value, list):
        return f"[{len(value)} entries] first: {_sample(value[0])}"
    return str(value)[:60]
