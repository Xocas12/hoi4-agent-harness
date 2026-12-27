"""#991: the log reader takes what was appended as bytes, in blocks, and cuts the lines itself.

Before, ``LogTailAdapter.poll`` asked a text file where it stood before every line (a ``tell()``
decodes the file's chunk again each time), matched a line's stamp twice and parsed its date for
every line: 15 s of CPU for a session's log when a responder starts. ``before`` below is that
reading loop as it was; these tests hold the new one to the same lines, the same state and the
same offset, at every cut of the log, with every way a line can end and every block size."""
from __future__ import annotations

import random
from pathlib import Path

import pytest

from hoi4_harness.adapters import logtail
from hoi4_harness.adapters.logtail import LogTailAdapter, engine_date, engine_hour


def before(self) -> int:
    """The reading loop of ``poll`` before #991 (286ea497), on a reader of a log that only grew."""
    applied = 0
    with self.log_path.open("r", encoding="utf-8", errors="replace") as handle:
        handle.seek(self._offset)
        while True:
            start = handle.tell()
            line = handle.readline()
            if not line:
                break
            if not line.endswith("\n"):
                handle.seek(start)
                break
            if logtail.PREFIX not in line:
                continue
            parsed = logtail.parse_line(line)
            if parsed:
                kind, fields = parsed
                stamped = engine_date(line)
                if stamped:
                    fields.setdefault("_engine_date", stamped)
                    fields.setdefault("_engine_hour", str(engine_hour(line)))
                self._apply(kind, fields)
                applied += 1
        self._offset = handle.tell()
    return applied


def held(adapter, but: tuple = ()) -> list:
    """Everything a reader holds, but which file it reads (its path, and what the part of ``poll``
    that was not changed knows it by)."""
    out = []
    for name, value in sorted(vars(adapter).items()):
        if name in ("log_path", "_identity", "_head") or name in but:
            continue
        if isinstance(value, (set, frozenset)):
            value = sorted(value, key=repr)
        out.append((name, repr(value)))
    return out


def stamp(day: int, hour: int = 1, month: int = 9) -> str:
    return f"[02:54:{day:02d}][1939.{month:02d}.{day:02d}.{hour:02d}]: "


def mod_lines(tag: str = "GER") -> list[str]:
    """Lines of the kinds a session's log is made of, for two countries over four days."""
    out = ["[graphics.cpp:12]: some engine chatter with an umlaut \u00fc and a euro \u20ac"]
    for day in (1, 2, 3, 4):
        s, other = stamp(day, 24), "ENG" if tag != "ENG" else "GER"
        out += [
            s + f"LLMB|v5|state|date= 24:00, {day} September, 1939|tag={tag}|pp={100 + day}.5|stab=87.5"
                f"|ws=100|civ=79|mil=75|doc=13|owned=160|mp=27536{day}3|ai=0|techs=90|convoys=168",
            s + f"LLMB|v5|army|tag={tag}|divisions={120 + day}|delegated=0",
            s + f"LLMB|v5|focus|tag={tag}|id=GER_establish_production_targets",
            s + f"LLMB|v5|research|tag={tag}|id=armor_tech_{day}",
            s + f"LLMB|v5|war|tag={tag}|enemy={other}|divs={50 + day}|border=0|surr=0",
            s + f"LLMB|v5|div|tag={tag}|state=5|ctl={tag}|own=14|own_weak=0|foe=0|foe_weak=0|core=1",
            s + f"LLMB|v5|divend|tag={tag}|n=1",
            s + f"LLMB|v5|state|date= 24:00, {day} September, 1939|tag={other}|pp=5{day}|stab=60|ws=40"
                f"|civ=40|mil=30|doc=20|mp=99{day}00|ai=1",
            s + f"LLMB|v5|intelb|tag={tag}|of={other}|civ=5|army=2|navy=4|air=2",
            s + f"LLMB|v5|res|tag={tag}|r=steel|prod=386|cons=149|imp=0|exp=58|net=179",
            stamp(day, 3) + f"LLMB|v5|evt|tag={tag}|kind=3|detail=focus {day} \u00e9t\u00e9",
            "[" + "x" * day + "] a line of no mod",
        ]
    out.append(stamp(4, 5) + f"LLMB|v5|evt|tag={tag}|kind=1|detail=war")
    return out


def as_bytes(lines: list[str], ends: tuple[bytes, ...]) -> bytes:
    """The lines with the given line ends, in turn."""
    return b"".join(line.encode("utf-8") + ends[i % len(ends)] for i, line in enumerate(lines))


def read_by(read, log: Path, tag: str = "GER"):
    adapter = LogTailAdapter(log, country=tag)
    return adapter, read(adapter)


def new(adapter) -> int:
    return adapter.poll()


def both(log: Path, tag: str = "GER"):
    """A reader of each kind after one read of ``log``: (new, old, lines applied by each)."""
    a, n = read_by(new, log, tag)
    b, m = read_by(before, log, tag)
    return a, b, n, m


def whole(data: bytes) -> int:
    """Where the last whole line of ``data`` ends."""
    return max(data.rfind(b"\n"), data.rfind(b"\r")) + 1


# --- the same lines, state and offset ---------------------------------------------------------

@pytest.mark.parametrize("ends", [(b"\n",), (b"\r\n",), (b"\r",), (b"\r\n", b"\n"), (b"\n", b"\r", b"\r\n")])
@pytest.mark.parametrize("tag", ["GER", "ENG", "SOV"])
def test_991_one_read_leaves_the_same_state_and_offset_whatever_ends_a_line(tmp_path, ends, tag):
    log = tmp_path / "game.log"
    data = as_bytes(mod_lines(), ends)
    log.write_bytes(data)
    a, b, n, m = both(log, tag)
    assert (n, a._offset) == (m, b._offset) == (n, len(data))
    assert n == sum(1 for line in mod_lines() if "LLMB|" in line)
    assert held(a) == held(b)
    assert a.poll() == 0 and a._offset == len(data)          # nothing new: nothing read


def test_991_the_state_is_the_country_s(tmp_path):
    log = tmp_path / "game.log"
    log.write_bytes(as_bytes(mod_lines(), (b"\r\n",)))
    state = LogTailAdapter(log, country="GER").read_state()
    assert (state.date, state.political_power, state.manpower) == ("1939-09-04", 104.5, 2753643)


def test_991_every_cut_of_a_log_reads_as_before(tmp_path):
    """The log cut at every byte, read, and read again once the rest was appended: a line the
    game has not finished waits, also one cut inside a character or between its \\r and \\n."""
    lines = mod_lines()
    data = as_bytes(lines[:2] + lines[11:12], (b"\r\n", b"\r\n", b"\n")) \
        + b"\xff bytes that are no UTF-8 \xe2\x82\r\n" \
        + (stamp(5) + "LLMB|v5|army|tag=GER|divisions=140|delegated=0").encode() + b"\r\n"
    log = tmp_path / "cut.log"
    for cut in range(len(data) + 1):
        log.write_bytes(data[:cut])
        a, b, n, m = both(log)
        assert (n, a._offset) == (m, b._offset), cut
        assert a._offset == whole(data[:cut]), cut
        assert held(a) == held(b), cut
        with log.open("ab") as handle:
            handle.write(data[cut:])
        assert (a.poll(), a._offset) == (before(b), b._offset), cut
        assert a._offset == len(data), cut
        assert held(a) == held(b), cut


def test_991_every_cut_with_lone_carriage_returns(tmp_path):
    """With a lone \\r as a line end too. The reader before kept a text file's cookie, not a byte
    count, when a \\r stood right before an unfinished line, and then started over; wherever its
    offset was a byte count the two agree, and the new one reads each line once at every cut."""
    lines = mod_lines()
    data = as_bytes(lines[:2] + lines[10:13], (b"\r", b"\r\n", b"\n", b"\r"))
    log = tmp_path / "all.log"
    log.write_bytes(data)
    once, total = read_by(new, log)
    compared = 0
    log = tmp_path / "cut.log"
    for cut in range(len(data) + 1):
        log.write_bytes(data[:cut])
        a, b, n, m = both(log)
        assert n == m and held(a, ("_offset",)) == held(b, ("_offset",)), cut   # the same lines
        assert a._offset == whole(data[:cut]), cut
        with log.open("ab") as handle:
            handle.write(data[cut:])
        more = a.poll()
        assert (n + more, a._offset) == (total, len(data)), cut
        assert held(a) == held(once), cut
        end = whole(data[:cut])
        cookie = end < cut and data[end - 1:end] == b"\r"       # a lone \r, then an unfinished line
        assert (b._offset > cut) == cookie, cut
        if not cookie:                                           # a byte count
            assert b._offset == end, cut
            assert (before(b), held(b)) == (more, held(a)), cut
            compared += 1
    assert len(data) * 0.4 < compared < len(data)


@pytest.mark.parametrize("block", [1, 2, 3, 5, 8, 64, 1000])
def test_991_every_block_size_reads_the_same(tmp_path, monkeypatch, block):
    data = as_bytes(mod_lines(), (b"\r\n", b"\n", b"\r", b"\r\n"))
    log = tmp_path / "game.log"
    log.write_bytes(data)
    want, total = read_by(before, log)
    monkeypatch.setattr(logtail, "BLOCK_BYTES", block)
    a, n = read_by(new, log)
    assert (n, a._offset, held(a)) == (total, len(data), held(want))
    step = tmp_path / "step.log"
    step.write_bytes(b"")
    b = LogTailAdapter(step, country="GER")
    got = 0
    for at in range(0, len(data), 37):
        with step.open("ab") as handle:
            handle.write(data[at:at + 37])
        got += b.poll()
        assert b._offset == whole(data[:at + 37])
    assert (got, held(b)) == (total, held(want))


def test_991_the_edges_of_the_chunks_a_text_file_read_in(tmp_path):
    """A text file reads 8192 bytes at a time: a \\r\\n, a character and a byte that is no UTF-8
    astride those edges, in a log read whole and cut around them."""
    body = mod_lines()
    data = b""
    for edge in (8192, 16384, 24576):
        for fill in (b"\r\n", "\u20ac".encode(), b"\xe2\x82", b"\xff"):
            data = b""
            i = 0
            while len(data) < edge - 400:
                data += body[i % len(body)].encode("utf-8") + b"\r\n"
                i += 1
            pad = edge - len(data) - 1 - len(stamp(6) + "LLMB|v5|evt|tag=GER|kind=3|detail=")
            data += (stamp(6) + "LLMB|v5|evt|tag=GER|kind=3|detail=" + "p" * pad).encode() + fill \
                + b" after the edge\r\n" + as_bytes(body[:6], (b"\r\n",))
            assert data[edge - 1:edge + 1] == fill[:2] or len(fill) == 1 or fill[:1] == data[edge - 1:edge]
            log = tmp_path / "game.log"
            log.write_bytes(data)
            a, b, n, m = both(log)
            assert (n, a._offset, held(a)) == (m, b._offset, held(b)), (edge, fill)
            for cut in range(edge - 3, edge + 4):
                part = tmp_path / "part.log"
                part.write_bytes(data[:cut])
                c, d, n, m = both(part)
                assert (n, c._offset, held(c)) == (m, d._offset, held(d)), (edge, fill, cut)
                with part.open("ab") as handle:
                    handle.write(data[cut:])
                assert (c.poll(), c._offset, held(c)) == (before(d), d._offset, held(d)), (edge, fill, cut)
                assert held(c) == held(a), (edge, fill, cut)


def test_991_a_lone_carriage_return_before_an_unfinished_line_is_no_new_start(tmp_path):
    log = tmp_path / "game.log"
    first = (stamp(1) + "LLMB|v5|state|tag=GER|pp=29").encode() + b"\r"
    log.write_bytes(first + (stamp(2) + "LLMB|v5|state|tag=GER|pp=3").encode())
    adapter = LogTailAdapter(log, country="GER")
    assert (adapter.poll(), adapter._offset, adapter.state_lines) == (1, len(first), 1)
    with log.open("ab") as handle:
        handle.write(b"0\r")
    assert (adapter.poll(), adapter.state_lines) == (1, 2)      # the first line is not read again
    assert adapter._offset == log.stat().st_size
    assert adapter.read_state().political_power == 30


def test_991_a_line_end_that_arrives_in_two_parts(tmp_path):
    log = tmp_path / "game.log"
    line = (stamp(1) + "LLMB|v5|state|tag=GER|pp=29").encode()
    log.write_bytes(line + b"\r")
    a, b, n, m = both(log)
    assert (n, a._offset) == (m, b._offset) == (1, len(line) + 1)   # a \r ends a line, as before
    with log.open("ab") as handle:
        handle.write(b"\n" + (stamp(2) + "LLMB|v5|state|tag=GER|pp=31").encode() + b"\r\n")
    assert (a.poll(), a._offset, held(a)) == (before(b), b._offset, held(b))
    assert (a.state_lines, a.read_state().political_power) == (2, 31)


def test_991_a_line_that_raises_leaves_the_offset_where_it_was(tmp_path):
    log = tmp_path / "game.log"
    good = as_bytes(mod_lines()[:5], (b"\r\n",))
    log.write_bytes(good)
    a, b, n, m = both(log)
    with log.open("ab") as handle:
        handle.write((stamp(5) + "LLMB|v5|army|tag=GER|divisions=150|delegated=0").encode() + b"\r\n"
                     + (stamp(5) + "LLMB|v4|state|tag=GER|pp=1").encode() + b"\r\n"
                     + (stamp(5) + "LLMB|v5|army|tag=GER|divisions=160|delegated=0").encode() + b"\r\n")
    for reader, read in ((a, new), (b, before)):
        with pytest.raises(ValueError, match="do not run mismatched"):
            read(reader)
    assert a._offset == b._offset == len(good)
    assert held(a) == held(b)                                    # the line before it was applied


# --- how it reads -----------------------------------------------------------------------------

def test_991_the_log_is_read_as_bytes(tmp_path, monkeypatch):
    log = tmp_path / "game.log"
    log.write_bytes(as_bytes(mod_lines(), (b"\r\n",)))
    opened, real = [], Path.open

    def spy(self, mode="r", *args, **kwargs):
        if self == log:
            opened.append(mode)
        return real(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", spy)
    adapter = LogTailAdapter(log, country="GER")
    assert adapter.poll() > 40
    assert opened and set(opened) == {"rb"}                     # no text file, so no tell() a line


def test_991_a_date_is_parsed_once_per_text(tmp_path, monkeypatch):
    log = tmp_path / "game.log"
    lines = [stamp(day, hour, month=11) + f"LLMB|v5|state|tag=GER|pp={day}{hour}"
             for day in (7, 8, 9) for hour in range(1, 25) for _ in range(4)]
    log.write_bytes(as_bytes(lines, (b"\r\n",)))
    parsed, real = [], logtail.parse_date

    def counted(raw):
        parsed.append(raw)
        return real(raw)

    monkeypatch.setattr(logtail, "parse_date", counted)
    if hasattr(logtail, "_stamp_date"):
        logtail._stamp_date.cache_clear()
    adapter = LogTailAdapter(log, country="GER")
    assert adapter.poll() == len(lines) == 288
    assert sorted(parsed) == ["1939.11.07", "1939.11.08", "1939.11.09"]
    assert adapter._state.date == "1939-11-09"


@pytest.mark.parametrize("line", [
    "[02:53:35][1939.08.16.24]: LLMB|v5|army|tag=GER|divisions=122|delegated=0",
    "[02:53:35][1939.8.6.7]: LLMB|v5|army|tag=GER",
    "  [02:53:35][1939.08.16.07][effect.cpp:1] LLMB|v5|army|tag=GER  ",
    "[02:53:35][1939.02.30.12]: a day that is none",
    "[02:53:35][1939.13.01.12]: a month that is none",
    "[messagehandler.cpp:290]: LLMB|v5|state|date=1936.2.14|tag=SWE",
    "[2:53:35][1939.08.16.24]: a clock of another shape",
    "[02:53:35][1939.08.16]: no hour",
    "LLMB|v5|army|tag=GER",
    "",
])
def test_991_a_stamp_is_read_as_the_two_functions_read_it(line):
    date, hour = logtail._stamp(line)
    assert date == engine_date(line)
    assert hour == (None if engine_hour(line) is None else str(engine_hour(line)))
    assert logtail._stamp(line + "\n") == (date, hour)          # a line's break changes nothing


def test_991_lines_are_cut_where_a_text_file_cut_them(tmp_path):
    """Bytes of every troublesome kind in a random order: the lines are those a text file opened
    with errors="replace" and universal newlines gives."""
    pieces = [b"a", b"LLMB|", b" ", b"\n", b"\r", b"\r\n", "\u00e9".encode(), "\u20ac".encode(),
              "\U0001d11e".encode(), b"\xe2", b"\x82", b"\xff", b"\xc3", b"\x0b", b"\x0c", b"\x1c",
              "\u2028".encode(), "\x85".encode(), b"\x85", b"\x00", b"\xef\xbb\xbf"]
    rng = random.Random(991)
    path = tmp_path / "bytes.log"
    for case in range(400):
        data = b"".join(rng.choice(pieces) for _ in range(rng.randrange(0, 60)))
        data += rng.choice((b"\n", b"\r", b"\r\n"))
        path.write_bytes(data)
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            want = handle.readlines()
        assert all(line.endswith("\n") for line in want), case
        assert logtail._lines(data) == [line[:-1] for line in want], (case, data)
    assert logtail._lines(b"") == []


def test_991_an_empty_log_and_one_with_no_whole_line(tmp_path):
    log = tmp_path / "game.log"
    log.write_bytes(b"")
    adapter = LogTailAdapter(log, country="GER")
    assert (adapter.poll(), adapter._offset) == (0, 0)
    log.write_bytes((stamp(1) + "LLMB|v5|state|tag=GER|pp=2").encode())
    assert (adapter.poll(), adapter._offset, adapter.state_lines) == (0, 0, 0)
    with log.open("ab") as handle:
        handle.write(b"9\n")
    assert (adapter.poll(), adapter.state_lines, adapter._offset) == (1, 1, log.stat().st_size)
