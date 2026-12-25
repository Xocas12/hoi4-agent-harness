"""#473 (rehearsal 8, 12-25): GER logged ``country names: AttributeError: 'function' object has no
attribute 'get'`` on every save. ``Responder._tag_names`` kept the history's ruling parties in
``self._parties``, the name of the system prompt's method, so ``getattr(self, "_parties", None)``
handed ``world_news.tag_names`` a bound method and the names fell back to ``{}``. The #410 test set
``_names_cache`` by hand and never ran this path; these run it as the live responder does: a sight
whose tree has a game folder and the localisation it read."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import world_news
from test_380_speak_at_key_moments import _ger

RAW = {"SIK": "Sinkiang", "SOV": "Soviet Union", "SOV_communism": "Union of Soviet Socialist Republics",
       "GER": "Germany"}


def _game_dir(tmp_path):
    folder = tmp_path / "game" / "history" / "countries"
    folder.mkdir(parents=True)
    (folder / "SOV - Soviet Union.txt").write_text("set_politics = {\n  ruling_party = communism\n}\n",
                                                   encoding="utf-8")
    return tmp_path / "game"


def _live_ger(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, lambda *a, **k: {"messages": []})
    logged = []
    ger._log = logged.append
    tree = SimpleNamespace(_public=None, game_dir=_game_dir(tmp_path), _names=dict(RAW),
                           read_point=lambda: 0, index_text=lambda role: "", changes_since=lambda role: "")
    ger.sight = SimpleNamespace(tree=tree)
    ger.__dict__.pop("_names_cache", None)
    return ger, logged


def test_473_tag_names_reads_the_games_names_on_the_live_path(tmp_path, monkeypatch):
    ger, logged = _live_ger(tmp_path, monkeypatch)
    names = ger._tag_names()
    assert not [line for line in logged if "country names:" in line], logged
    assert names["SIK"] == "Sinkiang"
    assert names["SOV"] == "Union of Soviet Socialist Republics"     # the history's ruling party
    assert callable(ger._parties)                                    # the prompt's method is untouched
    assert ger._tag_names() is names                                 # cached until the save changes


def test_473_the_chat_prompt_labels_tags_without_a_hand_set_cache(tmp_path, monkeypatch):
    ger, logged = _live_ger(tmp_path, monkeypatch)
    ger.world_news.line("[20:17:30][1941.06.09.01]: LLMB|v5|diplo|k=faction_join|tag=SIK|other=SOV|on=1")
    text = ger._tree_text("chat")
    assert "Sinkiang (SIK)" in text and world_news.NAMES_RULE in text, text
    assert not [line for line in logged if "country names:" in line], logged
