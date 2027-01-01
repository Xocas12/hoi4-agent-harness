"""#1495: a request the game's AI answered while the hold was off is told to the LLM, once. The saves are
made here, in the shape of the rig run of 2027-01-01; nothing touches a game."""

import os
import time

import pytest

import test_1294_requests as T
from hoi4_harness import deskcmd, requestcmd, unasked


def save(date, *senders, waits=()):
    """SOV's world on ``date``: ``senders`` are (tag, last_send_diplomat, a relation or '')."""
    rows = "".join(
        f"\t{who}={{\n\t\tinstances_counter=1\n\t\tdiplomacy={{\n\t\t\tactive_relations={{\n\t\t\t\tSOV={{\n"
        f'\t\t\t\t\tcached_sum=10\n\t\t\t\t\tlast_send_diplomat="{sent}"\n'
        + (f'\t\t\t\t\t{rel}={{\n\t\t\t\t\t\tfirst="{who}"\n\t\t\t\t\t\tsecond="SOV"\n'
           f'\t\t\t\t\t\tstart_date="{date}.1"\n\t\t\t\t\t}}\n' if rel else "")
        + "\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n" for who, sent, rel in senders)
    asks = "".join(f"\t\t\t{i}={{\n\t\t\t\tid={{\n\t\t\t\t\tid={90 + i}\n\t\t\t\t\ttype=4713\n\t\t\t\t}}\n"
                   f'\t\t\t\tdocking_rights={{\n\t\t\t\t\tactor="{who}"\n\t\t\t\t\trecipient="SOV"\n'
                   f'\t\t\t\t\tdate="{date}.1"\n\t\t\t\t}}\n\t\t\t}}\n' for i, who in enumerate(waits))
    return (f'HOI4txt\nplayer="ENG"\ndate="{date}.5"\ncountries={{\n{rows}\tSOV={{\n\t\tinstances_counter=1\n'
            f'\t\tincoming_diplomatic_action={{\n{asks}\t\t}}\n\t}}\n}}\nchecksum="0"\n')


@pytest.fixture
def rig(tmp_path, monkeypatch):
    """``(game, route, put a save)``; the route is not holding yet."""
    game = T.Game()
    r = T.route(tmp_path, game, person=None)
    monkeypatch.setattr(deskcmd, "REQUEST_HOLDS", {"SOV": r})
    monkeypatch.setattr(r, "_save", lambda _c: (_ for _ in ()).throw(requestcmd.NotNow("no save")))

    def put(*a, **kw):
        path = tmp_path / "autosave.hoi4"
        path.write_text(save(*a, **kw), encoding="utf-8")
        os.utime(path, (time.time() + 5,) * 2)
    return game, r, put


def said(news):
    return [n.text for n in news if "Without you being asked" in n.text]


def test_1495_one_sent_before_the_hold_was_on_is_told_once(rig):
    _game, r, put = rig
    assert r.watch("1942-09-07") == [] and not r.exact          # the save loads
    r.keep_filter()
    r.watch("1942-09-08")
    put("1942.9.13", ("FRA", "1942.9.8.5", ""), ("GER", "1942.9.9.5", "docking_rights"))
    line, = said(r.watch("1942-09-14"))
    assert "FRA on 1942-09-07 (the save does not say for what" in line
    assert "GER on 1942-09-08 (docking_rights: in force since)" in line
    put("1942.9.19", ("FRA", "1942.9.8.5", ""), ("GER", "1942.9.9.5", "docking_rights"))
    assert said(r.watch("1942-09-20")) == []


def test_1495_one_sent_while_nothing_is_held_is_told(rig):
    _game, r, put = rig                                         # the DLL never takes the hold
    r.watch("1942-09-07")
    put("1942.9.13", ("FRA", "1942.9.11.5", ""))
    assert "FRA on 1942-09-10" in said(r.watch("1942-09-14"))[0] and not r.exact


def test_1495_one_sent_while_the_responder_was_stopped_is_told(rig, tmp_path):
    game, r, put = rig
    r.keep_filter()
    r.watch("1942-09-07")
    game.sends("docking_rights", 7, sender=3)
    assert r.watch("1942-09-08")[0].wake
    game.sends("docking_rights", 7, sender=3, answer=-1)
    r.watch("1942-09-09")
    again = T.route(tmp_path, T.Game(), person=None)            # the same run, started again
    again.keep_filter()
    again.watch("1942-09-20")
    put("1942.9.24", ("FRA", "1942.9.9.5", ""), ("GER", "1942.9.16.5", ""))
    line, = said(again.watch("1942-09-26"))
    assert "GER on 1942-09-15" in line and "FRA" not in line


def test_1495_told_waiting_and_earlier_ones_are_not_told_this_way(rig):
    game, r, put = rig
    r.keep_filter()
    r.watch("1942-09-07")
    game.sends("docking_rights", 7, sender=3)
    assert r.watch("1942-09-08")[0].wake                        # France's: the LLM was asked
    put("1942.9.13", ("FRA", "1942.9.9.5", ""), ("GER", "1942.9.13.5", ""), ("ITA", "1942.9.5.5", ""),
        waits=("GER",))
    assert said(r.watch("1942-09-14")) == []


def test_1495_one_that_came_and_went_in_one_look_is_said_to_be_the_ais(rig):
    game, r, _put = rig
    r.keep_filter()
    r.watch("1942-09-07")
    game.sends("military_access", 7, sender=3)
    game.sends("military_access", 7, sender=3, answer=-1)
    news, = r.watch("1942-09-11")
    assert "over before you could be asked: your country's AI answered it" in news.text


def test_1495_after_an_earlier_save_is_loaded_the_count_begins_again():
    u = unasked.Unasked("SOV")
    u.begin("1942-09-07")
    u.heard("FRA", "1942-12-01")
    u.begin("1942-10-01")
    assert u.since == "1942-09-07"
    u.begin("1942-09-10", earlier=True)
    assert "FRA on 1942-09-11" in u.check(save("1942.9.13", ("FRA", "1942.9.12.5", "")), set())
