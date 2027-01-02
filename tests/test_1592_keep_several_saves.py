"""#1592: with nobody playing, the memos and brace indexes of the last few saves are kept.

One process reads two or three saves at a time when one lands every 20 to 40 s: the tree's
pages, the watch's pass and an order's read. With room for one save, each reader took the
others' memos and index away. What is kept is bounded, and a person's session keeps what it
kept before (#1418).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import cli, hooks, save_turn, start_warmup
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.adapters import saveindex

try:
    import numpy as np
except Exception:  # noqa: BLE001 - numpy is optional; there is then no index
    np = None


@pytest.fixture(autouse=True)
def own_memos(monkeypatch):
    monkeypatch.setattr(start_warmup, "free_commit_mb", lambda: 60_000, raising=False)
    monkeypatch.setattr(sg, "_TEXT_MEMO", None)
    monkeypatch.setattr(sg, "_OLDER_MEMOS", [], raising=False)
    monkeypatch.setattr(sg, "_MEMO_TEXTS", 1, raising=False)
    monkeypatch.setattr(saveindex, "_KEEP", 2)
    saveindex.forget()
    yield
    saveindex.forget()


def text_of(n: int) -> str:
    return "".join(["save ", str(n), " "]) * 3


def ask(text: str, made: list) -> str:
    def make():
        made.append(text)
        return text.upper()
    return sg.text_memo(text, "key", make)


def test_1592_readers_on_different_saves_do_not_take_each_others_memos():
    sg.keep_several()
    pages, watch, order = text_of(1), text_of(2), text_of(3)
    made: list[str] = []
    for _ in range(3):                          # the three readers, turn about
        for text in (pages, watch, order):
            assert ask(text, made) == text.upper()
    assert made == [pages, watch, order]        # each worked out once
    hooks.settle_texts(watch)                   # the watch's pass is over, the pages are not
    assert ask(pages, made) == pages.upper() and len(made) == 3


def test_1592_what_is_kept_has_a_bound_and_the_least_used_goes_first():
    sg.keep_several()
    texts, made = [text_of(n) for n in range(40)], []
    for text in texts:
        ask(texts[0], made)                     # one reader stays on its save
        ask(text, made)
        assert len(sg._OLDER_MEMOS) + 1 <= sg.SEVERAL_MEMOS
    assert made == texts
    kept = [entry[0] for entry in [*sg._OLDER_MEMOS, sg._TEXT_MEMO]]
    assert any(text is texts[0] for text in kept) and not any(text is texts[20] for text in kept)
    sg.forget()
    assert sg._TEXT_MEMO is None and not sg._OLDER_MEMOS


def test_1592_a_memo_made_while_another_text_was_asked_about_is_kept_with_its_own_text():
    sg.keep_several()
    one, two, made = text_of(1), text_of(2), []
    ask(one, made)

    def slow():
        ask(two, made)                          # another reader, in the middle of the work
        return "one's"
    assert sg.text_memo(one, "slow", slow) == "one's"
    assert sg.text_memo(one, "slow", lambda: "again") == "one's"
    assert sg.text_memo(two, "slow", lambda: "two's") == "two's"
    assert ask(one, made) == one.upper() and made == [one, two]


@pytest.mark.skipif(np is None, reason="the save index needs numpy")
def test_1592_the_indexes_of_three_saves_are_kept_and_no_more():
    sg.keep_several()
    body = b'a={\r\n\tb="c"\r\n}\r\n' * (saveindex.MIN_SIZE // 13 + 10)
    texts = []
    for n in range(5):
        data = b"n=%d\r\n" % n + body
        for crlf in (True, False):              # the two texts a responder decodes of a save
            text = (data.replace(b"\r\n", b"\n") if crlf else data).decode()
            saveindex.adopt(text, data, crlf=crlf, multibyte=True)
            texts.append(text)
    assert all(saveindex.of(text) is not None for text in texts[-6:])
    assert all(saveindex.of(text) is None for text in texts[:-6])


def test_1592_when_memory_runs_short_one_save_is_kept_again_and_it_is_said_once(monkeypatch):
    said: list[str] = []
    sg.keep_several(said.append)
    texts, made = [text_of(n) for n in range(3)], []
    for text in texts:
        ask(text, made)
    hooks.settle_texts(texts[2])
    assert len(sg._OLDER_MEMOS) == 2 and said == []
    for enough in (None, 8192):                 # the system does not say; just enough
        monkeypatch.setattr(start_warmup, "free_commit_mb", lambda free=enough: free)
        hooks.settle_texts(texts[2])
        assert sg._MEMO_TEXTS == sg.SEVERAL_MEMOS
    monkeypatch.setattr(start_warmup, "free_commit_mb", lambda: 8191)
    hooks.settle_texts(texts[2])
    assert sg._MEMO_TEXTS == 1 and not sg._OLDER_MEMOS and saveindex._KEEP == 2
    assert sg._TEXT_MEMO[0] is texts[2]
    assert len(said) == 1 and "8191 MB" in said[0] and "one save" in said[0]
    monkeypatch.setattr(start_warmup, "free_commit_mb", lambda: 60_000)
    hooks.settle_texts(texts[2])
    assert sg._MEMO_TEXTS == 1 and len(said) == 1       # it stays off


def test_1592_only_a_session_nobody_plays_on_a_pc_with_room_keeps_several(tmp_path, monkeypatch):
    monkeypatch.delenv(save_turn.WAIT_ENV, raising=False)
    pids = tmp_path / "responders.pid"
    pids.write_text("", encoding="ascii")
    args = SimpleNamespace(pid_files=[pids])

    def start(at_once: bool, room: bool) -> int:
        monkeypatch.setattr(save_turn, "at_once", lambda: room)
        sight = SimpleNamespace(watch=SimpleNamespace(turn=None, give_early=False))
        cli._save_turn(args, "GER", sight, lambda line: None, at_once=at_once)
        return sg._MEMO_TEXTS

    assert start(at_once=False, room=True) == 1         # a person plays
    assert start(at_once=True, room=False) == 1         # no memory to spare
    one, two, made = text_of(1), text_of(2), []
    for text in (one, two, one):
        ask(text, made)
    assert made == [one, two, one] and not sg._OLDER_MEMOS      # as it was
    assert start(at_once=True, room=True) == sg.SEVERAL_MEMOS
    assert saveindex._KEEP == sg.SEVERAL_INDEXES
