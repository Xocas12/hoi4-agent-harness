"""A held request that nobody hears of goes back to the game's AI, or is told from a save (#1395).
The DLL's lines are read from its log file, as in a game."""

import os
import re
import time
from pathlib import Path

import pytest

import test_1294_requests as T
from hoi4_harness import cmdchannel, deskcmd, person_requests, requestcmd
from test_1391_request_lines import LINE, _channel

ROOT = Path(__file__).resolve().parents[1]
HANDLE = 4713 | 65386 << 32
#: a save's own words for the request of the rig run of 2027-01-01 (SOV here for GER)
SAVE = """HOI4txt
player="ENG"
date="{date}"
countries={{
	SOV={{
		instances_counter=1
		incoming_diplomatic_action={{
			0={{
				id={{ id=65386 type=4713 }}
				transfert_spymaster={{
					type=0
					actor="ITA"
					original_actor="ITA"
					recipient="SOV"
					original_recipient="SOV"
					date="{sent}"
					value=yes
				}}
			}}
		}}
	}}
}}
checksum="0"
"""


@pytest.fixture
def rig(tmp_path, monkeypatch):
    """``(game, route, log file, write a save)``: 1942-07-20, nobody plays, no save can be had."""
    log = tmp_path / "llmb_cmd.log"
    channel = _channel(log)
    game = T.Game()
    game.requests, game.tried = channel.requests, 0
    r = T.route(tmp_path, game, person=None)
    monkeypatch.setattr(r, "indexes", lambda: {**T.INDEXES, "ITA": 16})
    monkeypatch.setattr(deskcmd, "REQUEST_HOLDS", {"SOV": r})

    def no_save(_channel):
        game.tried += 1
        raise requestcmd.NotNow("the game did not write the save", later=True)
    monkeypatch.setattr(r, "_save", no_save)

    def save(date, sent="1942.7.23.12", age=0.0):
        path = tmp_path / "autosave.hoi4"
        path.write_text(SAVE.format(date=date, sent=sent), encoding="utf-8")
        os.utime(path, (time.time() + 5 - age,) * 2)
    r.keep_filter()
    assert r.watch("1942-07-20") == [] and r.exact
    return game, r, log, save


def test_1395_the_hold_ends_when_the_watch_stops_and_comes_back_with_it(rig):
    game, r, _log, _save = rig
    for game.now in (60.0, 120.0, 180.0):
        r.keep_filter()
        assert r.exact and r._filter_sent
    game.now = 240.0                                        # four minutes and nobody looked
    r.keep_filter()
    assert not r.exact and not r._filter_sent
    r.watch("1942-07-21")
    game.now = 241.0
    r.keep_filter()
    assert r.exact and r._filter_sent


def test_1395_a_watch_that_fails_each_time_does_not_count(rig, monkeypatch):
    game, r, _log, _save = rig
    monkeypatch.setattr(r, "_collect", lambda *_a: 1 / 0)
    for game.now in (60.0, 120.0, 180.0, 240.0):
        with pytest.raises(ZeroDivisionError):
            r.watch("1942-07-21")
        r.keep_filter()
    assert not r.exact and not r._filter_sent


def test_1395_a_request_no_line_told_of_is_told_from_the_save_and_answered(rig):
    game, r, _log, save = rig
    assert r.watch("1942-07-26") == []
    save("1942.7.27.1")
    r.watch("1942-07-27")
    (news,) = r.watch("1942-07-27") or [None]
    assert news.wake and "transfer_spy_master" in news.text and "id 65386" in news.text
    assert "before 1942-08-17" in news.text                 # 25 days from the day it was sent
    got = r({"name": "answer_request", "arguments": {"country": "ITA", "id": 65386, "answer": "refuse"}})
    assert got.ok and [a[2:] for a in game.answers] == [(65386, 1)] and game.tried == 0


def test_1395_what_a_line_told_of_is_not_told_again_from_a_save(rig):
    game, r, log, save = rig
    with log.open("a", encoding="utf-8") as f:
        f.write(LINE)
    assert len(r.watch("1942-07-23")) == 1
    with log.open("a", encoding="utf-8") as f:
        f.write(LINE.replace("answer=0", "answer=1"))
    assert len(r.watch("1942-07-28")) == 1                  # it is over; the save is from before
    save("1942.7.27.1")
    assert r.watch("1942-07-29") == r.watch("1942-07-30") == [] and not r.waiting


@pytest.mark.parametrize("why", ["another game's", "just sent", "from later"])
def test_1395_a_save_that_says_nothing_of_a_miss_tells_nothing(rig, why):
    game, r, _log, save = rig
    if why == "another game's":
        save("1942.7.27.1", age=3600)
    elif why == "just sent":
        save("1942.7.27.1", sent="1942.7.26.12")
    else:
        save("1942.8.27.1")
    assert r.watch("1942-07-27") == r.watch("1942-07-28") == [] and not r.waiting


def test_1395_with_no_save_to_compare_the_ai_answers_until_there_is_one(rig):
    game, r, _log, save = rig
    assert r.watch("1942-08-06") == [] and game.tried == 0
    assert r.watch("1942-08-07") == [] and game.tried == 1   # 18 days: one is asked for
    assert r.watch("1942-08-08") == [] and game.tried == 1   # not at every look
    (ended,) = r.watch("1942-08-12")                         # 23 days
    assert "the game's AI answers requests again" in ended.text and not ended.wake
    r.keep_filter()
    assert not r.exact and not r._filter_sent
    save("1942.8.13.1")
    said = [n.text for n in r.watch("1942-08-13")]
    assert "requests are held for you again" in said
    r.keep_filter()
    assert r.exact and r._filter_sent


def test_1395_an_llm_that_answers_nothing_leaves_the_request_to_the_ai_in_time(rig):
    game, r, log, save = rig
    with log.open("a", encoding="utf-8") as f:
        f.write(LINE)
    r.watch("1942-07-23")
    save("1942.7.30.1")
    r.watch("1942-07-30")
    r.keep_filter()
    assert HANDLE not in r._filter_sent
    save("1942.8.10.1")
    assert "Last call" in r.watch("1942-08-10")[0].text
    assert "the game's AI answers it now" in r.watch("1942-08-17")[0].text     # day 25 of 30
    r.keep_filter()
    assert HANDLE in r._filter_sent                         # the list names it: the DLL lets it through


#: what the DLL writes for a person reading its log, and nothing acts on
FOR_THE_EYE = {"note", "present", "aicmd"}   # aicmd: #1625, read by cmdchannel.ai_command_line


def test_1395_every_kind_of_line_the_dll_writes_is_read():
    source = (ROOT / "mod" / "command_dll" / "llmb_cmd.c").read_text(encoding="utf-8")
    kinds = set(re.findall(r"LLMB\|v\d+\|dll\|([a-z_]+)", source))
    read = {w.split("|")[2] for w in cmdchannel._ACK_LINES}
    assert {"ack", "refused", "applied", "unapplied", "request"} <= kinds
    assert kinds - read == FOR_THE_EYE, "a line kind that DllLog.acks() drops"
    assert read <= kinds


def test_1395_the_saves_names_of_the_kinds():
    (row,) = person_requests.incoming(SAVE.format(date="1942.7.27.1", sent="1942.7.23.12"), "SOV")
    assert (row.id, row.type, row.kind, row.sender, row.date) == (
        65386, 4713, "transfert_spymaster", "ITA", "1942-07-23")
    assert set(requestcmd.SAVE_NAMES.values()) <= set(person_requests.RESPONSES) | set(
        person_requests.KINDS.values())


#: what the mod writes only to be read by a person looking into game.log
MOD_FOR_THE_EYE = {"dtable", "start_answers", "steer_made"}


def test_1395_every_kind_of_line_the_mod_writes_has_a_reader():
    """A kind counts as read when the harness names it anywhere but in the line that writes it: this
    finds a kind nobody knows, not a reader that is wrong."""
    writes = re.compile(r'log\s*=\s*\\?"LLMB\|v5\|([a-z_0-9]+)')
    names = re.compile(r"""\\?\|([a-z_0-9]+)\b|["']([a-z_0-9]+)["']|\(([a-z_0-9|]+)\)""")
    sources = [p.read_text(encoding="utf-8") for p in (ROOT / "src" / "hoi4_harness").rglob("*.py")]
    mod = [p.read_text(encoding="utf-8", errors="replace")
           for p in (ROOT / "mod" / "llm_bridge").rglob("*.txt")]
    written = {k for text in [*sources, *mod] for k in writes.findall(text)}
    known = set()
    for text in sources:
        code = "\n".join(ln for ln in writes.sub("", text).splitlines() if not ln.lstrip().startswith("#"))
        for found in names.findall(code):
            known.update(word for part in found if part for word in part.split("|"))
    assert len(written) > 60 and written - known == MOD_FOR_THE_EYE
