"""``look`` takes the ids a model means (#618): a country that is gone, ``me`` and tags inside a
comma list, ``economy``, and a list with one unknown part."""

from __future__ import annotations

import pytest

from hoi4_harness import watch, world_sight
from hoi4_harness.memchannel import Ack


class _State:
    def __init__(self, sid, name):
        self.id, self.name, self.provinces = sid, name, ()


class Index:
    tags = ("GER", "BEL", "SOV")
    states = {"6": _State("6", "Brussels"), "88": _State("88", "Krakow")}

    def resolve_state(self, value):
        value = str(value).strip().lower()
        return next((s for s in self.states.values() if value in (s.id, s.name.lower())), None)


def make_sight(alive=("GER", "SOV")):
    """A sight on a channel that answers from ``alive``: a tag not in it sends no country line."""
    blocks = {}

    def post(name, args, timeout_s):
        seq = len(blocks) + 1
        blocks[seq] = (name, args)
        return Ack(seq, 1, (), 1, 0.0, None)

    sight = world_sight.LiveSight("GER", post, lambda seq: {"lines": [seq]}, index=Index())

    def parse(lines):
        name, args = blocks[lines[0]]
        out = {"date": "1940.6.1.12", "states": [], "countries": [], "wars": []}
        if name.endswith("country") and args["of"] in alive:
            out["countries"] = [{"of": args["of"], "stab": "50", "civ": "30"}]
        if name.endswith("states"):
            out["states"] = [{"state": str(v), "ctl": "GER", "owner": "GER"} for v in args.values()]
        return out

    return sight, parse


@pytest.fixture
def sight(monkeypatch):
    made, parse = make_sight()
    monkeypatch.setattr(world_sight, "parse", parse)
    return made


def saved_gone(view, ident):
    return {"view": view, "tag": ident, "exists": False, "save_date": "1940-06-01",
            "note": "Belgium no longer exists; its 1936 land is held by Germany"}


def test_618_a_gone_tag_answers_that_it_does_not_exist_with_the_saves_word(sight):
    out = sight.look("BEL", fallback=saved_gone)
    assert "error" not in out and out["exists"] is False
    assert "does not exist in the game now" in out["note"]
    assert "save of 1940-06-01" in out["last_word"] and "held by Germany" in out["last_word"]


def test_618_a_gone_tag_an_older_save_still_had_says_so(sight):
    out = sight.look("BEL", fallback=lambda view, ident: {"view": view, "save_date": "1940-01-01"})
    assert "save of 1940-01-01 still had it" in out["last_word"]


def test_618_a_gone_tag_inside_a_list_is_answered_too(sight):
    out = sight.look("Krakow, BEL", fallback=saved_gone)
    assert [r["state"] for r in out["states"]] == [88]
    assert out["countries"][0]["exists"] is False and out["countries"][0]["last_word"]


@pytest.mark.parametrize("own", ["me", "us"])
def test_618_me_and_us_in_a_list_are_the_own_country_next_to_the_states(sight, own):
    out = sight.look(f"Krakow, {own}")
    assert "error" not in out
    assert [r["state"] for r in out["states"]] == [88]
    assert [r["country"]["tag"] for r in out["countries"]] == ["GER"]
    assert out["as_of"] and out["source"]


def test_618_a_live_tag_in_a_list_is_looked_up_as_a_country(sight):
    out = sight.look("SOV; state 6, me")
    assert [r["state"] for r in out["states"]] == [6]
    assert [r["country"]["tag"] for r in out["countries"]] == ["SOV", "GER"]


@pytest.mark.parametrize("word", ["economy", "industry", "production", "my economy"])
def test_618_economy_words_are_the_own_country_page(sight, word):
    out = sight.look(word)
    assert out["country"]["tag"] == "GER" and out["country"]["factories"]["civilian"] == 30


def test_618_one_unknown_part_is_reported_and_the_rest_is_answered(sight):
    out = sight.look("Krakow, Atlantis, me")
    assert "error" not in out and "'Atlantis'" in out["not_found"]
    assert out["states"] and out["countries"]
    only_states = sight.look("Krakow, Atlantis")
    assert only_states["states"] and "'Atlantis'" in only_states["not_found"]


def test_618_a_list_with_nothing_known_is_still_refused(sight):
    assert "'Atlantis', 'Mu'" in sight.look("Atlantis, Mu")["error"]


def test_618_a_list_that_did_not_run_live_says_so():
    sight = world_sight.LiveSight("GER", None, None, index=Index(), why_not=lambda: "no channel")
    out = sight.look("me, SOV")
    assert out["live"] is False and "no channel" in out["why"] and out["as_of"]


def test_618_a_watch_takes_a_mixed_list_and_refuses_a_typo_in_it(sight, tmp_path):
    entries = watch.WatchList(tmp_path, resolve=sight.resolve)
    ident = entries.add("Krakow, me")
    assert (entries.entries[ident].posts, entries.entries[ident].lines) == (2, 11)
    with pytest.raises(ValueError, match="Atlantis"):
        entries.add("Krakow, Atlantis")
