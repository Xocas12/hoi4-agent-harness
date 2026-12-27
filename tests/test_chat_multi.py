"""Multi-LLM chat (Track 4): unique ids across processes, the length limit, faction and DM fog,
send_many, wakes, typing.json, factions.json and the alerts feed."""

from __future__ import annotations

import json
import logging
import multiprocessing
import time

import pytest

from hoi4_harness.chat import (
    ELLIPSIS,
    MAX_CHARS,
    AlertFeed,
    ChatChannel,
    ChatLog,
    Factions,
    FileLock,
    Refused,
    Sent,
    Typing,
)
from hoi4_harness.chat_policy import Policy


def _writer(path: str, who: str, n: int) -> None:
    log = ChatLog(__import__("pathlib").Path(path))
    for i in range(n):
        log.post(who, "global", f"{who} line {i}")


def test_two_processes_never_share_an_id(tmp_path):
    path = tmp_path / "chat.jsonl"
    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=_writer, args=(str(path), tag, 200)) for tag in ("SOV", "GER")]
    start = time.perf_counter()
    for p in procs:
        p.start()
    for p in procs:
        p.join(120)
        assert p.exitcode == 0
    elapsed = time.perf_counter() - start
    msgs = ChatLog(path).messages()
    ids = [m.id for m in msgs]
    assert len(msgs) == 400
    assert len(set(ids)) == 400 and sorted(ids) == list(range(1, 401))
    assert ids == sorted(ids)                       # appended in id order under the lock
    from hoi4_harness import lockfile

    assert not lockfile.held(tmp_path / "chat.jsonl.lock")      # let go (the file stays, #1189)
    print(f"400 posts from 2 processes in {elapsed:.2f} s")


def test_a_stale_lock_is_broken(tmp_path):
    path = tmp_path / "chat.jsonl"
    lock = tmp_path / "chat.jsonl.lock"
    lock.write_text("99999", encoding="utf-8")
    old = time.time() - 60
    import os

    os.utime(lock, (old, old))
    assert ChatLog(path).post("person", "global", "after a crash").id == 1


def test_a_held_lock_times_out(tmp_path):
    path = tmp_path / "x.json"
    with FileLock(path), pytest.raises(TimeoutError):
        with FileLock(path, timeout=0.2):
            pass


def test_a_cut_message_is_marked_and_logged(tmp_path, caplog):
    log = ChatLog(tmp_path / "chat.jsonl")
    with caplog.at_level(logging.WARNING, logger="hoi4_harness.chat"):
        m = log.post("SOV", "person", "word " * 1000)
    # Cut at a word (#338: never inside one), marked and logged.
    assert len(m.text) <= MAX_CHARS and m.text.endswith(" word" + ELLIPSIS) and m.cut
    assert "cut from 4999 characters" in caplog.text
    raw = json.loads((tmp_path / "chat.jsonl").read_text(encoding="utf-8"))
    assert raw["cut"] is True
    short = log.post("SOV", "person", "x" * 1500)    # 800 used to cut this
    assert len(short.text) == 1500 and not short.cut


def test_dm_hidden_from_person_unless_spectating(tmp_path):
    log = ChatLog(tmp_path / "chat.jsonl")
    log.post("SOV", "GER", "Partition Poland?")
    log.post("GER", "SOV", "Agreed.")
    log.post("SOV", "global", "Peace in our time")
    assert [m.text for m in log.visible_to("person")] == ["Peace in our time"]
    assert len(log.visible_to("person", spectate=True)) == 3
    assert len(log.visible_to("SOV")) == 3 and len(log.visible_to("GER")) == 3
    assert [m.text for m in log.visible_to("ITA")] == ["Peace in our time"]
    assert [m.text for m in log.visible_to("ITA", spectate=True)] == ["Peace in our time"]  # person only


def test_faction_channel_visibility(tmp_path):
    log = ChatLog(tmp_path / "chat.jsonl")
    Factions(tmp_path / "factions.json").write({"axis": {"name": "Axis", "members": ["GER", "ITA"]}})
    log.post("GER", "faction:axis", "Rome, ready?")
    assert [m.members for m in log.messages()] == [("GER", "ITA")]
    assert [m.text for m in log.visible_to("ITA")] == ["Rome, ready?"]
    assert log.visible_to("SOV") == []
    assert log.visible_to("person") == []                          # the person plays ENG
    assert log.visible_to("person", person_tags=("ENG",)) == []
    assert [m.text for m in log.visible_to("person", person_tags=("ITA",))] == ["Rome, ready?"]
    assert len(log.visible_to("person", spectate=True)) == 1
    with pytest.raises(ValueError, match="not a member"):
        log.post("SOV", "faction:axis", "let me in")
    with pytest.raises(ValueError, match="no faction"):
        log.post("GER", "faction:comintern", "hello")
    # ITA leaves: membership is checked at send time, so ITA does not read the next line
    Factions(tmp_path / "factions.json").write({"axis": ["GER", "JAP"]})
    log.post("GER", "faction:axis", "Tokyo, welcome")
    assert [m.text for m in log.visible_to("ITA")] == ["Rome, ready?"]
    assert [m.text for m in log.visible_to("JAP")] == ["Tokyo, welcome"]


def test_send_many_routes_and_returns_refusals_in_place(tmp_path):
    log = ChatLog(tmp_path / "chat.jsonl")
    sov = ChatChannel(log, "SOV")
    policy = Policy(tmp_path / "run", log)
    out = sov.send_many("SOV", [
        {"to": "GER", "text": "Your troops on the border worry me."},
        {"to": "person", "text": "Germany is massing on the border."},
        {"to": "SOV", "text": "note to self"},
        {"to": "faction:none", "text": "comrades"},
        {"text": "no target"},
        "not a dict",
    ], policy, date="1941-06-01")
    assert [type(r).__name__ for r in out] == ["Sent", "Sent", "Refused", "Refused", "Refused",
                                               "Refused"]
    assert isinstance(out[0], Sent) and out[0].message.to == "GER" and out[0].message.date == "1941-06-01"
    assert isinstance(out[2], Refused) and "itself" in out[2].reason
    assert "no faction" in out[3].reason
    with pytest.raises(ValueError):
        sov.send_many("GER", [{"to": "SOV", "text": "spoofed"}], policy)


def test_wakes_direct_and_faction_not_global_not_an_ack(tmp_path):
    log = ChatLog(tmp_path / "chat.jsonl")
    ger = ChatChannel(log, "GER")
    log.post("SOV", "global", "To everyone: we want peace")
    log.post("SOV", "GER", "Agreed.")                                  # an LLM's bare ack
    log.post("SOV", "GER", "Will you withdraw from the Bug river line?")
    log.post("person", "GER", "ok")                                     # the person always wakes
    Factions(tmp_path / "factions.json").write({"axis": ["GER", "ITA"]})
    log.post("ITA", "faction:axis", "Do we strike Greece in the spring, or wait?")
    woke = [m.text for m in ger.wakes()]
    assert woke == ["Will you withdraw from the Bug river line?", "ok",
                    "Do we strike Greece in the spring, or wait?"]
    ita = ChatChannel(log, "ITA", tmp_path / "ita.json")
    ita.seen = 0
    assert [m.text for m in ita.wakes()] == []                          # its own faction line


def test_typing_file_set_clear_and_stale(tmp_path):
    now = [1000.0]
    typing = Typing(tmp_path / "typing.json", clock=lambda: now[0])
    typing.set("sov", "person")
    typing.set("GER", "SOV")
    assert {r["tag"] for r in typing.now()} == {"SOV", "GER"}
    assert [r["tag"] for r in typing.typing("person")] == ["SOV"]
    typing.clear("SOV")
    assert [r["tag"] for r in typing.now()] == ["GER"]
    now[0] += Typing.STALE_SECONDS + 1                                   # a crashed responder
    assert typing.now() == []
    typing.set("ITA", "global")
    typing.clear()
    assert typing.now() == []


def test_alert_feed_dedups_and_respects_spectate(tmp_path):
    now = [100.0]
    feed = AlertFeed(tmp_path / "alerts.jsonl", clock=lambda: now[0])
    a = feed.push("GER", "war", "Germany declared war on you", "urgent", "1941.06.22", key="war:GER")
    assert a is not None and a.id == 1
    assert feed.push("GER", "war", "again", "urgent", key="war:GER") is None
    feed.push("SOV", "plan", "SOV revised its plan: 3 rules", audience="spectate")
    assert [x.kind for x in feed.visible()] == ["war"]
    assert [x.kind for x in feed.visible(spectate=True)] == ["war", "plan"]
    now[0] += AlertFeed.DEDUP_SECONDS + 1
    assert feed.push("GER", "war", "still at war", "urgent", key="war:GER").id == 3
    with pytest.raises(ValueError):
        feed.push("GER", "war", "x", severity="loud")
    with pytest.raises(ValueError):
        feed.push("GER", "war", "x", audience="everyone")


def test_messages_read_incrementally_and_a_half_line_waits(tmp_path):
    path = tmp_path / "chat.jsonl"
    log = ChatLog(path)
    log.post("SOV", "person", "one")
    assert [m.text for m in log.messages()] == ["one"]
    other = ChatLog(path)                                   # another process appends
    other.post("GER", "person", "two")
    with path.open("a", encoding="utf-8") as handle:
        handle.write('{"id": 3, "ts": 0, "from": "SOV", "to": "person", "te')   # half written
    assert [m.text for m in log.messages()] == ["one", "two"]
    with path.open("a", encoding="utf-8") as handle:
        handle.write('xt": "three"}\n')
    assert [m.text for m in log.messages()] == ["one", "two", "three"]
    path.write_text(json.dumps({"id": 1, "ts": 0, "from": "person", "to": "SOV", "text": "new file"})
                    + "\n", encoding="utf-8")                # replaced (shorter): parsed again
    assert [m.text for m in log.messages()] == ["new file"]
    got = log.messages()
    got.append("junk")                                       # callers get a copy
    assert len(log.messages()) == 1
