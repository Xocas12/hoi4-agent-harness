"""#1553 (e): the desk's readers of a save take the one text the process has of it.

The desk (an order's read of a save), the production route, the projects route, the production
ledger, the raid warning and the requests' outcome each read the 75 MB file and decoded it for
themselves, 0.2 to 0.3 s a time, beside the watch's own read of the same save. They now ask
``savegame.opened_text`` or ``savegame.loose_text``: for a whole text save that is UTF-8
throughout, which the game's own are, that is ``read_text``'s text itself, read from disk once
and decoded once per version of the file in a process.

What they get is what they got, character for character, whatever the file holds: the two
functions are compared here with the two expressions they replace on every kind of file a
saves folder can have. tests/test_1553_real_saves.py does it on whole real saves, and compares
what each of the desk's parsers makes of the two texts.
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from hoi4_harness import save_guard
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.shared_read import read_shared
from test_502_event_diplomacy_commands import Game as EventGame
from test_502_event_diplomacy_commands import events

WHOLE = b'HOI4txt\ndate="1936.1.1.12"\nplayer="GER"\ncountries={\n\tGER={ x=1 }\n}\nchecksum="abc"'


def _big() -> bytes:
    """Nine megabytes of lines, CRLF and LF mixed, with names that are two and three bytes a
    character: more than two of the pieces a save is decoded in (saveindex.PIECE)."""
    line = 'name="Divisi\u00f3n \u2116 {n} \u00fcber"\r\n\tstrength={n}\n'.encode()
    body = b"".join(line.replace(b"{n}", str(n).encode()) for n in range(200_000))
    return b'HOI4txt\r\ndate="1941.6.22.1"\r\nunits={\r\n' + body + b'}\r\nchecksum="0a1b"'


FILES = {
    "a whole save": WHOLE,
    "CRLF line ends": WHOLE.replace(b"\n", b"\r\n"),
    "a CR that stands alone": b'HOI4txt\r\nname="a\rb"\r\nx={ }\r\nchecksum="abc"',
    "CR CR LF": b'HOI4txt\r\r\nx={ }\r\r\nchecksum="abc"',
    "a CR at the very end": b'HOI4txt\nx={ }\nchecksum="abc"\r',
    "a name that is not UTF-8": b'HOI4txt\nname="Divisi\xf3n"\nx={ }\nchecksum="abc"',
    "a multi-byte character cut off": b'HOI4txt\nname="Divisi\xc3"\nx={ }\nchecksum="abc"\xe2\x84',
    "two and three bytes a character": 'HOI4txt\nname="Divisi\u00f3n \u2116 1"\nchecksum="a"'.encode(),
    "cut short": b'HOI4txt\ndate="1936.1.1.12"\ncountries={\n\tGER={\n\t\tx=1\n',
    "cut short, not UTF-8": b'HOI4txt\ncountries={\n\tname="Divisi\xf3n"\n',
    "a binary save": b"HOI4bin\x00\x01\x02\x03\xff\xfe\r\n\x00",
    "a zipped save": b"PK\x03\x04\x14\x00\x00\x00\x08\x00\xb7\xac\r\n",
    "an empty file": b"",
    "a byte order mark": b"\xef\xbb\xbf" + WHOLE,
    "no checksum line, its braces closed": b'HOI4txt\ndate="1936.1.1.12"\nx={ a={ } }\n',
    "not a save at all": b"player=GER\r\nnothing here\r",
    "over the size of one piece": _big(),
}


@pytest.fixture(autouse=True)
def nothing_held(monkeypatch):
    """The save the process holds is process-wide: each test starts with none."""
    monkeypatch.setattr(sg, "_SAVE_BYTES", None)
    monkeypatch.setattr(sg, "_SAVE_TEXT", None)
    monkeypatch.setattr(sg, "_SAVE_UTF8", None, raising=False)


def _as_opened(path: Path) -> str:
    """What the desk, the production route, the projects route and the ledger read."""
    return path.read_text(encoding="utf-8", errors="replace")


def _as_shared_bytes(path: Path) -> str:
    """What the raid warning and the requests' outcome read."""
    return read_shared(path).replace(b"\r\n", b"\n").decode("utf-8", errors="replace")


@pytest.mark.parametrize("name", list(FILES))
def test_1553_the_text_is_what_each_reader_read_before_character_for_character(tmp_path, name):
    path = tmp_path / "autosave.hoi4"
    path.write_bytes(FILES[name])
    for _again in range(2):                                 # the first read, and one served from it
        assert sg.opened_text(path) == _as_opened(path)
        assert sg.loose_text(path) == _as_shared_bytes(path)


def test_1553_a_whole_save_is_read_from_disk_and_decoded_once_whoever_asks(tmp_path):
    path = tmp_path / "autosave.hoi4"
    path.write_bytes(FILES["over the size of one piece"])
    reads, decodes = sg.DISK_READS, sg.DECODES
    first = sg.opened_text(path)                            # the desk, for an order
    assert sg.loose_text(path) is first                     # the raid warning
    assert sg.read_text(path) is first                      # the watch's pass and the tree
    assert sg.opened_text(path) is first                    # the production route
    assert sg.save_bytes(path) is sg.held_bytes()[1]
    assert (sg.DISK_READS - reads, sg.DECODES - decodes) == (1, 1)
    assert sg.held_text()[1] is first


def test_1553_the_watchs_read_first_serves_the_desk(tmp_path):
    path = tmp_path / "autosave.hoi4"
    path.write_bytes(WHOLE.replace(b"\n", b"\r\n"))
    reads, decodes = sg.DISK_READS, sg.DECODES
    first = sg.read_text(path)
    assert sg.opened_text(path) is first and sg.loose_text(path) is first
    assert (sg.DISK_READS - reads, sg.DECODES - decodes) == (1, 1)


def test_1553_the_next_version_of_the_file_is_read_and_decoded_again(tmp_path):
    path = tmp_path / "autosave.hoi4"
    path.write_bytes(WHOLE)
    first = sg.opened_text(path)
    path.write_bytes(WHOLE.replace(b"1936.1.1.12", b"1936.2.1.12"))
    reads, decodes = sg.DISK_READS, sg.DECODES
    second = sg.opened_text(path)
    assert 'date="1936.2.1.12"' in second and 'date="1936.1.1.12"' in first
    assert (sg.DISK_READS - reads, sg.DECODES - decodes) == (1, 1)
    assert sg.read_text(path) is second


def test_1553_two_threads_that_ask_at_once_share_one_decode(tmp_path, monkeypatch):
    path = tmp_path / "autosave.hoi4"
    path.write_bytes(WHOLE)
    inside, let_go = threading.Event(), threading.Event()
    real = sg._joined

    def slow(data, encoding, errors):
        inside.set()
        let_go.wait(20)
        return real(data, encoding, errors)

    monkeypatch.setattr(sg, "_joined", slow)
    got: dict[str, str] = {}
    decodes = sg.DECODES
    desk = threading.Thread(target=lambda: got.update(desk=sg.opened_text(path)), name="desk")
    desk.start()
    assert inside.wait(20)                                  # the desk's decode is under way
    watch = threading.Thread(target=lambda: got.update(watch=sg.read_text(path)), name="watch")
    watch.start()
    watch.join(0.3)
    assert watch.is_alive() and "watch" not in got          # it waits for that text
    let_go.set()
    desk.join(20)
    watch.join(20)
    assert got["watch"] is got["desk"] and sg.DECODES - decodes == 1


def test_1553_a_save_that_is_not_utf8_keeps_each_readers_own_reading(tmp_path):
    path = tmp_path / "autosave.hoi4"
    path.write_bytes(FILES["a name that is not UTF-8"])
    shared = sg.read_text(path)                             # 1.20's single-byte names (cp1252)
    assert 'name="Divisi\u00f3n"' in shared
    desk = sg.opened_text(path)                             # the desk's reading, as before
    assert 'name="Divisi\ufffdn"' in desk and desk == _as_opened(path)
    assert sg.read_text(path) is shared                     # and the shared text is still there


def test_1553_a_save_cut_short_is_still_refused_where_it_was_after_a_desk_read(tmp_path):
    path = tmp_path / "autosave.hoi4"
    path.write_bytes(FILES["cut short"])
    assert sg.opened_text(path) == _as_opened(path)         # the desk judges it itself (whole)
    assert sg.held_text() is None                           # no part of a save is kept as its text
    with pytest.raises(sg.SaveCutShort):
        sg.read_text(path)
    with pytest.raises(sg.SaveCutShort):
        sg.save_bytes(path)


def test_1553_an_orders_read_leaves_the_text_for_the_watchs_pass_on_that_save(tmp_path, monkeypatch):
    game = EventGame(tmp_path)
    route = events(game)
    made: list = []
    real = save_guard.guarded

    def guarded(*args, **kw):
        made.append(real(*args, **kw))
        return made[-1]

    monkeypatch.setattr(save_guard, "guarded", guarded)
    reads, decodes = sg.DISK_READS, sg.DECODES
    text = route._save(game)                                # the game writes the save; read here
    assert text.startswith("HOI4txt") and game.saves == 1
    path = made[0].path                                     # the file the harness's save is read from
    assert sg.read_text(path) is text                       # the pass that follows decodes nothing
    assert sg.save_bytes(path) is sg.held_bytes()[1]
    assert (sg.DISK_READS - reads, sg.DECODES - decodes) == (1, 1)


def test_1553_a_file_that_cannot_be_opened_is_an_oserror_as_it_was(tmp_path):
    with pytest.raises(OSError):
        sg.opened_text(tmp_path / "nothing.hoi4")
    with pytest.raises(OSError):
        sg.loose_text(tmp_path / "nothing.hoi4")
