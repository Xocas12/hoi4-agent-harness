"""Where a save's braces are (#637).

Finding the end of a block, or the entries of a container, was a regex scan of the text from the
block's start: 56 MB for the ``countries`` container of a 1941 save, and again for each reader.
One pass over the save's bytes with numpy finds every brace that is not inside a string and pairs
it with its mate, so those questions become lookups. The pass takes 1.5 to 2 s of CPU for a
75 MB save (measured beside a running game), once per save and process.

numpy is optional (the ``maps`` extra). Without it, or for a text this reading cannot be sure of
(a backslash, a comment outside a string, a string or a block that never closes), there is no
index and every caller keeps the scan it had: an index is only ever a faster way to the same
answer, never a different one.
"""

from __future__ import annotations

import threading
import weakref

try:  # numpy is optional
    import numpy as np
except Exception:  # noqa: BLE001 - whatever stops the import, the answer is "no index"
    np = None

#: A text shorter than this is scanned as before: the scan is cheap there, and every small text
#: (a game file, a test's save) would otherwise push the real save's index out of the two kept.
MIN_SIZE = 1 << 20
#: Switch for the tests that read a save both ways.
ENABLED = True
#: How many indexes were built in this process (the tests count them).
BUILDS = 0
#: The calls that run over a whole save (the decode, the marks of the index) take it this many
#: bytes at a time (#957). One call over 75 MB holds the interpreter lock for 0.2 to 0.5 s, and
#: for that long no other thread of the process runs: not a chat reply, not a look.
PIECE = 4 << 20

#: What a lookup returns when the index cannot answer and the caller must scan.
UNSURE = object()

_QUOTE, _OPEN, _CLOSE, _HASH, _CR, _LF = 0x22, 0x7B, 0x7D, 0x23, 0x0D, 0x0A


def _table(multibyte: bool) -> bytes:
    """1 for every byte the pass looks at: quotes, braces, ``#``, line feeds, and the bytes a
    decoded text may not have (the CR of a CRLF, UTF-8 continuation bytes)."""
    marked = {_QUOTE, _OPEN, _CLOSE, _HASH, _LF, _CR}
    if multibyte:
        marked.update(range(0x80, 0xC0))
    return bytes(1 if c in marked else 0 for c in range(256))


_TABLES = {multi: _table(multi) for multi in (False, True)}


def pieces(data: bytes, size: int | None = None):
    """``data`` as consecutive slices of about ``size`` bytes (PIECE), each but the last ending
    after a line feed. No CRLF pair and no multi-byte sequence of UTF-8 lies across two of
    them, so a text decoded slice by slice and joined is the text decoded in one call (#957)."""
    size = max(1, PIECE if size is None else size)
    start, end = 0, len(data)
    while start < end:
        stop = start + size
        if stop < end:
            feed = data.find(b"\n", stop - 1)
            stop = end if feed < 0 else feed + 1
        else:
            stop = end
        yield data[start:stop]
        start = stop


def _marks(data: bytes, table: bytes):
    """``data.translate(table)`` as an array of booleans, made PIECE bytes at a time (#957)."""
    marks = np.empty(len(data), dtype=np.bool_)
    for start in range(0, len(data), PIECE):
        part = data[start:start + PIECE].translate(table)
        marks[start:start + len(part)] = np.frombuffer(part, dtype=np.bool_)
    return marks


def _below(array, value: int) -> int:
    """How many entries of the sorted int32 ``array`` are below ``value``. The needle is given
    the array's own type: with a Python int numpy converts the whole array, at every call
    (34 ms a lookup on a 1941 save)."""
    if value <= 0:
        return 0
    if value > 2147483647:
        return int(array.size)
    return int(array.searchsorted(np.int32(value)))


def _before(marks, at):
    """For each of the sorted offsets ``at``, how many of the sorted offsets ``marks`` lie
    before it (a mark at the offset itself, the CR an empty line starts with, is not before
    it). Counted from the marks' side: they are the fewer (a save's CRLFs, its non-ASCII
    characters), and a search per brace or per line of the save is what made this slow."""
    if not marks.size:
        return 0
    steps = np.bincount(at.searchsorted(marks, side="right"), minlength=at.size + 1)[:at.size]
    return np.cumsum(steps, dtype=np.int32)


class Index:
    """Every brace outside a string, in order.

    ``pos`` is its offset in the decoded text, ``raw`` its offset in the bytes, ``mate`` the
    number of the brace that closes or opens it, ``opens`` whether it is a ``{``, ``level`` how
    many blocks are open around it, ``quotes`` the text offsets of every ``"``.

    And every line: ``line_raw`` and ``line_text`` are the offsets, in the bytes and in the
    text, of each line's first character (lines())."""

    __slots__ = ("pos", "raw", "mate", "opens", "level", "quotes", "count", "line_raw",
                 "line_text", "source", "_lines", "origin", "crlf", "multibyte", "quote_raw",
                 "returns", "continued", "_twin", "_picked", "__weakref__")

    def __init__(self, pos, raw, mate, opens, level, quotes, line_raw, line_text, source):
        self.pos, self.raw, self.mate, self.opens = pos, raw, mate, opens
        self.level, self.quotes = level, quotes
        self.count = int(pos.size)
        self.line_raw, self.line_text, self.source = line_raw, line_text, source
        self._lines: dict = {}
        #: indentation -> the numbers of the lines that begin with it (lines()). The bytes say
        #: which they are, so an index and its twin share this: the plugin views' text and the
        #: readers' text of one save each asked for the same indentations, a tenth of a second
        #: of numpy apiece over five million lines.
        self._picked: dict = {}
        #: The bytes this is the index of, and which text of them ``pos``, ``quotes`` and
        #: ``line_text`` are offsets in: the one with every CRLF made LF (``crlf``), decoded as
        #: UTF-8 (``multibyte``).
        self.origin, self.crlf, self.multibyte = None, False, True
        #: For twin(): the byte offsets of every quote, of every CR that a line feed follows,
        #: and of every UTF-8 continuation byte.
        self.quote_raw = self.returns = self.continued = None
        #: The index twin() made from this one, or a weak reference to the one this was made
        #: from. Never each other: two indexes holding each other were a ring that only a full
        #: pass of the collector could free, with the save's bytes and some 100 MB of arrays
        #: behind it (#957).
        self._twin = None

    def twin(self, crlf: bool) -> Index:
        """The index of the other text of the same bytes: the one that kept its CRLFs
        (``crlf=False``) or the one that had them made LF. The braces, their mates and the
        lines are shared; only the text offsets are worked out again, from the byte offsets
        (a few hundredths of a second where a second pass over a 75 MB save is one or two)."""
        crlf = bool(crlf)
        if crlf == self.crlf:
            return self
        held = self._twin
        if isinstance(held, weakref.ref):
            held = held()                    # the index this one was made from, while it lives
        if held is None:
            def in_text(raw):
                less = _before(self.continued, raw) if self.multibyte else 0
                if crlf:
                    less = less + _before(self.returns, raw)
                return (raw - less).astype(np.int32)

            held = Index(in_text(self.raw), self.raw, self.mate, self.opens, self.level,
                         in_text(self.quote_raw), self.line_raw, in_text(self.line_raw), self.source)
            held.origin, held.crlf, held.multibyte = self.origin, crlf, self.multibyte
            held.quote_raw, held.returns, held.continued = self.quote_raw, self.returns, self.continued
            held._picked = self._picked
            held._twin = weakref.ref(self)
            self._twin = held
        return held

    def lines(self, indent: str = ""):
        """The text offset of every line that begins with exactly ``indent`` (tabs, spaces)
        and then a character that is neither: where a pattern anchored at a line start with
        that indentation can match at all. A regex with ``^`` tries all five million lines of
        a save, one Python-speed step each; this is a few comparisons over them in numpy, kept
        per indentation."""
        held = self._lines.get(indent)
        if held is None:
            picked = self._picked.get(indent)
            if picked is None:
                source, size = self.source, int(self.source.size)
                keep = np.ones(self.line_raw.size, dtype=np.bool_)
                for offset, byte in enumerate(indent.encode("ascii")):
                    at = self.line_raw + offset
                    keep &= at < size
                    keep &= source[np.minimum(at, size - 1)] == byte
                at = self.line_raw + len(indent)
                keep &= at < size
                after = source[np.minimum(at, size - 1)]
                keep &= (after != 0x09) & (after != 0x20)
                picked = self._picked[indent] = np.flatnonzero(keep).astype(np.int32)
            held = self._lines[indent] = self.line_text[picked]
        return held

    def lines_between(self, indent: str, start: int, end: int) -> list[int]:
        """lines(indent) from text offset ``start`` up to ``end``, as a list."""
        held = self.lines(indent)
        if start <= 0 and end > 2147483647:
            return held.tolist()
        return held[_below(held, start):_below(held, end)].tolist()

    def outside(self, at: int) -> bool:
        """Whether text offset ``at`` is not inside a string (a scan from it sees what the scan
        of the whole text sees)."""
        return not _below(self.quotes, at) & 1

    def first(self, at: int) -> int:
        """The number of the first brace at or after text offset ``at`` (``count`` when none)."""
        return _below(self.pos, at)

    def closing(self, text: str, open_at: int):
        """savegame._closing_brace: the offset just past the ``}`` that closes the block opening
        at or after ``open_at``, None when there is no block, UNSURE when the scan must say."""
        if open_at < 0:
            return UNSURE
        k = _below(self.pos, open_at)
        if text[open_at:open_at + 1] == "{":
            if k < self.count and int(self.pos[k]) == open_at:
                return int(self.pos[int(self.mate[k])]) + 1
            return UNSURE                    # a brace inside a string
        if not self.outside(open_at):
            return UNSURE
        if k >= self.count:
            return None
        if not self.opens[k]:
            return UNSURE                    # a closer first: the scan counts it its own way
        return int(self.pos[int(self.mate[k])]) + 1

    def closes(self, opens: list[int]) -> list[int] | None:
        """For each text offset of ``opens`` (ascending), where the ``}`` is that closes the
        ``{`` there: one lookup for all of them, where one each is a step of numpy apiece.
        None when one of them is not a ``{`` this index knows."""
        if not opens:
            return []
        if opens[-1] > 2147483647:
            return None
        at = np.asarray(opens, dtype=np.int32)
        k = self.pos.searchsorted(at)
        if int(k.max()) >= self.count:
            return None
        if not bool(np.array_equal(self.pos[k], at)) or not bool(self.opens[k].all()):
            return None
        return self.pos[self.mate[k]].tolist()

    def raw_close(self, raw_open: int) -> int:
        """The byte offset of the ``}`` closing the ``{`` at byte offset ``raw_open``, -1 when
        that byte is not a brace this index knows."""
        k = _below(self.raw, raw_open)
        if k >= self.count or int(self.raw[k]) != raw_open or not self.opens[k]:
            return -1
        return int(self.raw[int(self.mate[k])])


def build(data: bytes, *, crlf: bool = False, multibyte: bool = True) -> Index | None:
    """The index of ``data``, or None. ``crlf``: the text read from these bytes had every CRLF
    made LF; ``multibyte``: it was decoded as UTF-8 (one character per lead byte)."""
    global BUILDS
    if np is None or not ENABLED or len(data) >= 2**31 - 2 or b"\\" in data:
        return None
    crlf, multibyte = bool(crlf), bool(multibyte)
    marks = _marks(data, _TABLES[multibyte])
    at = np.flatnonzero(marks)
    del marks
    source = np.frombuffer(data, dtype=np.uint8)
    kind = source[at]
    # The line feeds go their own way: they are half of what was marked, and nothing below
    # needs them among the quotes and braces.
    feed = kind == _LF
    feeds = at[feed]
    np.logical_not(feed, out=feed)
    at, kind = at[feed], kind[feed]
    del feed
    quote = kind == _QUOTE
    inside = np.cumsum(quote, dtype=np.int32) & 1          # 1 from a string's first quote on
    if at.size and int(inside[-1]):
        return None                                         # a string that never closes
    free = inside == 0
    if bool(np.any((kind == _HASH) & free)):
        return None                                         # a comment: its braces are inert
    brace = ((kind == _OPEN) | (kind == _CLOSE)) & free
    where = at.astype(np.int32)
    text_at = where
    line_raw = feeds.astype(np.int32) + 1
    line_text = line_raw
    # What a decoded text lacks: the CR of every CRLF when they were made LF, and every UTF-8
    # continuation byte (one character per sequence).
    carriage = np.flatnonzero(kind == _CR)
    after = at[carriage] + 1
    inside_data = after < len(data)
    followed = np.zeros(carriage.size, dtype=np.bool_)
    followed[inside_data] = source[after[inside_data]] == _LF
    paired_at = carriage[followed]                          # among the marked bytes
    returns = where[paired_at]
    gone = (kind & 0xC0) == 0x80 if multibyte else np.zeros(at.size, dtype=np.bool_)
    continued = where[gone]
    if crlf or multibyte:
        lost = None                                         # bytes the text lacks, before each line
        if multibyte and continued.size:
            lost = _before(continued, line_raw)
        if crlf:
            gone[paired_at] = True
            # a CR the text lacks sits right before its line feed
            paired = source[np.maximum(feeds - 1, 0)] == _CR
            if feeds.size and int(feeds[0]) == 0:
                paired[0] = False
            pairs = np.cumsum(paired, dtype=np.int32)
            lost = pairs if lost is None else lost + pairs
        text_at = where - np.cumsum(gone, dtype=np.int32)
        if lost is not None:
            line_text = line_raw - lost
    opens = kind[brace] == _OPEN
    step = np.where(opens, 1, -1).astype(np.int32)
    depth = np.cumsum(step, dtype=np.int32)
    if depth.size and (int(depth[-1]) != 0 or int(depth.min()) < 0 or int(depth.max()) > 32000):
        return None                                         # a block that never closes, or opens
    level = (depth - opens).astype(np.int16)               # the same for a brace and its mate
    order = np.argsort(level, kind="stable")               # per level: open, close, open, close
    mate = np.empty(order.size, dtype=np.int32)
    mate[order[0::2]] = order[1::2]
    mate[order[1::2]] = order[0::2]
    BUILDS += 1
    first = np.zeros(1, dtype=np.int32)                    # the first line starts the text
    index = Index(text_at[brace], where[brace], mate, opens, level, text_at[quote],
                  np.concatenate((first, line_raw)), np.concatenate((first, line_text)), source)
    index.origin, index.crlf, index.multibyte = data, crlf, multibyte
    index.quote_raw, index.returns, index.continued = where[quote], returns, continued
    return index


# --- which text has which index -----------------------------------------------------------------
#
# Only a text a save reader decoded has one (adopt): savegame.read_text's, and the copy the
# plugin views decode (world_public.WorldWatch.save_text). The two alternate in a live game, so
# the two newest are kept, by identity; they come from the same bytes, so the second is the
# first one's twin and no second pass. Any other text (a caller that read the file itself, a
# game file, a test's string) has no index and is scanned as before: building one for a text
# that is looked at once would cost a pass over the whole save and push a kept one out.


class _Held:
    """One adopted text: the bytes it was decoded from and how, and its index once built."""

    __slots__ = ("text", "data", "crlf", "multibyte", "index", "built")

    def __init__(self, text, data, crlf, multibyte):
        self.text, self.data, self.crlf, self.multibyte = text, data, crlf, multibyte
        self.index: Index | None = None
        self.built = False


_HELD: list[_Held] = []         # newest last
_BYTES: list[list] = []         # [data, index or None] of_bytes built without a text, newest last
_LOCK = threading.Lock()
_KEEP = 2


def keep_at_most(texts: int) -> None:
    """#1592: keep the indexes of the last ``texts`` texts (savegame.keep_several), and let go
    of any over that now."""
    global _KEEP
    with _LOCK:
        _KEEP = max(2, int(texts))
        del _HELD[:-_KEEP]
        del _BYTES[:-_KEEP]


def _known(data, multibyte: bool):
    """An index already built over these very bytes, with this decoding; None when there is
    none. Called with the lock held."""
    if data is None:
        return None
    for held in _HELD:
        if held.built and held.data is data and held.index is not None and held.multibyte == multibyte:
            return held.index
    for entry in _BYTES:
        if entry[0] is data and entry[1] is not None and entry[1].multibyte == multibyte:
            return entry[1]
    return None


def adopt(text: str, data: bytes | None = None, *, crlf: bool = False, multibyte: bool = True) -> None:
    """Note that ``text`` was decoded from ``data``: its index is built from those bytes, when
    someone first asks for it. Without ``data`` it is built from the text's own UTF-8."""
    if np is None or not ENABLED or len(text) < MIN_SIZE:
        return
    with _LOCK:
        for held in _HELD:
            if held.text is text:
                return
        _HELD.append(_Held(text, data, bool(crlf), bool(multibyte)))
        del _HELD[:-_KEEP]


def of(text: str) -> Index | None:
    """The index of a text that was adopted, built on the first call; None for any other text,
    a short one, without numpy, or when the text cannot be indexed."""
    if np is None or not ENABLED or len(text) < MIN_SIZE:
        return None
    for held in _HELD:
        if held.text is text and held.built:
            return held.index
    with _LOCK:
        found = None
        for held in _HELD:
            if held.text is text:
                found = held
                break
        if found is None:
            return None
        if not found.built:                      # built under the lock: two readers, one pass
            try:
                if found.data is None:
                    found.data = text.encode("utf-8", "surrogatepass")
                known = _known(found.data, found.multibyte)
                found.index = (known.twin(found.crlf) if known is not None else
                               build(found.data, crlf=found.crlf, multibyte=found.multibyte))
            except Exception:  # noqa: BLE001 - no index: the callers scan
                found.index = None
            found.built = True
        return found.index


def sibling(text: str, *, crlf: bool) -> str | None:
    """The other adopted text decoded from the same bytes as ``text``: the one with its CRLFs
    made LF (``crlf=True``) or the one that kept them. None when this process holds none."""
    for held in list(_HELD):
        if held.text is text:
            if held.crlf == bool(crlf):
                return text
            for other in list(_HELD):
                if (other.data is held.data and held.data is not None and other.crlf == bool(crlf)
                        and other.multibyte == held.multibyte):
                    return other.text
            return None
    return None


def written_from(data: bytes) -> str | None:
    """The adopted text that is ``data`` itself decoded as UTF-8, its CRLFs kept
    (savegame.as_written), or None when this process holds none."""
    for held in list(_HELD):
        if held.data is data and not held.crlf and held.multibyte:
            return held.text
    return None


def of_bytes(data: bytes) -> Index | None:
    """The index of a save's raw bytes (``raw`` offsets only are meaningful to the caller): the
    one a text decoded from them has when there is one, else built here."""
    if np is None or not ENABLED or len(data) < MIN_SIZE:
        return None
    with _LOCK:
        for entry in _BYTES:
            if entry[0] is data:
                return entry[1]
        for held in _HELD:
            if held.data is data and held.built and held.index is not None:
                return held.index
        for held in _HELD:
            if held.data is data and not held.built:
                try:
                    held.index = build(data, crlf=held.crlf, multibyte=held.multibyte)
                except Exception:  # noqa: BLE001
                    held.index = None
                held.built = True
                if held.index is not None:
                    return held.index
        try:
            index = build(data, crlf=True, multibyte=True)
        except Exception:  # noqa: BLE001
            index = None
        _BYTES.append([data, index])
        del _BYTES[:-_KEEP]
        return index


#: The arrays of an Index that are not worked out from its bytes on demand.
_PARTS = ("pos", "raw", "mate", "opens", "level", "quotes", "line_raw", "line_text", "quote_raw",
          "returns", "continued")


def export(index: Index) -> dict:
    """What ``install`` needs to stand ``index`` up over the same bytes in another process
    (save_worker, #930): its arrays and how the text was decoded. Not the bytes."""
    out = {name: getattr(index, name) for name in _PARTS}
    out["crlf"], out["multibyte"] = bool(index.crlf), bool(index.multibyte)
    # which lines begin with the indentations asked for so far (#962): the process that takes
    # the index asks for the same ones, a tenth of a second each to work out again
    out["picked"] = dict(index._picked)
    return out


def install(data: bytes, parts: dict) -> Index | None:
    """Take the index another process built over ``data`` (export) as this process's index of
    those bytes: a text decoded from them here finds it (of, through adopt) and no pass is
    made. None, and nothing kept, without numpy or when the parts do not fit the bytes; the
    index is then built here when it is first asked for, as before."""
    if np is None or not ENABLED or len(data) < MIN_SIZE:
        return None
    try:
        arrays = {name: parts[name] for name in _PARTS}
        if not all(isinstance(a, np.ndarray) for a in arrays.values()):
            return None
        count = int(arrays["pos"].size)
        if any(int(arrays[name].size) != count for name in ("raw", "mate", "opens", "level")):
            return None
        if count and int(arrays["raw"][-1]) >= len(data):
            return None
        if int(arrays["line_raw"].size) != int(arrays["line_text"].size):
            return None
        index = Index(arrays["pos"], arrays["raw"], arrays["mate"], arrays["opens"], arrays["level"],
                      arrays["quotes"], arrays["line_raw"], arrays["line_text"],
                      np.frombuffer(data, dtype=np.uint8))
        index.origin, index.crlf, index.multibyte = data, bool(parts["crlf"]), bool(parts["multibyte"])
        index.quote_raw, index.returns = arrays["quote_raw"], arrays["returns"]
        index.continued = arrays["continued"]
        picked = parts.get("picked")
        lines = int(arrays["line_raw"].size)
        for indent, rows in (picked.items() if isinstance(picked, dict) else ()):
            # line numbers, ascending; anything else is left out and worked out here
            if (isinstance(indent, str) and isinstance(rows, np.ndarray) and rows.dtype == np.int32
                    and rows.ndim == 1 and (not rows.size or (int(rows[0]) >= 0 and int(rows[-1]) < lines))):
                index._picked[indent] = rows
    except Exception:  # noqa: BLE001 - parts that cannot be read: no index is taken
        return None
    with _LOCK:
        for held in _HELD:
            if held.data is data and held.built and held.index is not None:
                return held.index
        for entry in _BYTES:
            if entry[0] is data:
                if entry[1] is None:
                    entry[1] = index
                return entry[1]
        _BYTES.append([data, index])
        del _BYTES[:-_KEEP]
    return index


def settle(data: bytes | None) -> None:
    """The readers answer from the save whose bytes are ``data`` now: the texts and the bytes
    kept before it go, with their indexes (#1418). The two newest were kept whatever they were
    of, so the bytes of the save before and the index over them (190 MB for a 75 MB save)
    stayed until the next save's index came. What was stored after ``data`` (a reader that is
    ahead of the watch) stays, and so does everything when ``data`` is not held here."""
    if data is None:
        return
    with _LOCK:
        for at, entry in enumerate(_BYTES):
            if entry[0] is data:
                del _BYTES[:at]
                break
        for at, held in enumerate(_HELD):
            if held.data is data:
                del _HELD[:at]
                break


def forget() -> None:
    """Drop every index held (tests)."""
    with _LOCK:
        _HELD.clear()
        _BYTES.clear()
