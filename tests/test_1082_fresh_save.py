"""#1082: a fresh save when the LLM is about to decide on an old one. Nobody playing: on demand.
A person playing: the fresh_save setting (off by default), their autosave put back byte for byte
and the harness's copy kept as one reused file. At most one save a game week."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import fresh_save as F
from hoi4_harness.cli import build_parser
from hoi4_harness.responder import Responder

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import measure_save_freeze as M  # noqa: E402


def _asker(tmp_path: Path, **kw) -> tuple[F.FreshSave, list]:
    posts: list = []
    saves = tmp_path / "save games"
    saves.mkdir(exist_ok=True)
    auto = saves / "autosave.hoi4"

    def post():
        posts.append(1)
        auto.write_text(f'HOI4txt\ndate="1942.8.{len(posts)}.12"\nfresh {len(posts)}\n', encoding="utf-8")
        return True

    kw.setdefault("sleep", lambda s: None)
    return F.FreshSave(auto, post=post, **kw), posts


def test_1082_when_a_save_is_due_by_setting_person_age_and_week(tmp_path):
    nobody, _ = _asker(tmp_path, mode="off", person=False)
    assert nobody.effective == "off"                      # #1199: off in every game by default
    nobody, _ = _asker(tmp_path, mode="on_demand", person=False)
    assert nobody.due("1942-07-01", "1942-07-20", demand=True) == ""
    assert "on demand only" in nobody.due("1942-07-01", "1942-07-20", demand=False)
    assert "6 game days old" in nobody.due("1942-07-14", "1942-07-20", demand=True)
    person_off, _ = _asker(tmp_path, mode="off", person=True)
    assert "setting is off" in person_off.due("1942-01-01", "1942-07-20", demand=True)
    weekly, _ = _asker(tmp_path, mode="weekly", person=True)
    assert weekly.due("1942-07-01", "1942-07-20", demand=False) == ""
    weekly.asked_on = "1942-07-16"
    assert "asked for 4 game days ago" in weekly.due("1942-07-01", "1942-07-20", demand=True)
    weekly.asked_on, weekly.busy = "", True
    assert "still being written" in weekly.due("1942-07-01", "1942-07-20", demand=True)
    weekly.busy, weekly.reading = False, lambda: True
    assert "still being read" in weekly.due("1942-07-01", "1942-07-20", demand=True)


def test_1082_one_save_a_week_for_the_game_across_responders(tmp_path):
    shared = tmp_path / "fresh_save.date"
    ger, ger_posts = _asker(tmp_path, person=False, shared=shared, mode="on_demand")
    ita, ita_posts = _asker(tmp_path, person=False, shared=shared, mode="on_demand")
    assert ger.maybe("1942-07-01", "1942-07-20", demand=True, wait=True)
    assert not ita.maybe("1942-07-01", "1942-07-22", demand=True, wait=True)
    assert (len(ger_posts), len(ita_posts)) == (1, 0)
    assert ita.maybe("1942-07-01", "1942-07-27", demand=True, wait=True)


def test_1082_with_a_person_their_autosave_is_put_back_and_the_harness_keeps_its_copy(tmp_path):
    asker, posts = _asker(tmp_path, mode="on_demand", person=True)
    auto = asker.autosave
    auto.write_bytes(b'HOI4txt\ndate="1942.7.1.12"\nTHE PERSON\'S\n')
    os.utime(auto, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    before = auto.read_bytes(), auto.stat().st_mtime_ns
    kept = asker.request()
    assert kept == auto.parent / F.KEEP_NAME and posts == [1]
    assert b"fresh 1" in kept.read_bytes()
    assert (auto.read_bytes(), auto.stat().st_mtime_ns) == before
    assert kept.stat().st_mtime_ns > auto.stat().st_mtime_ns            # the newest save on disk
    assert sorted(p.name for p in auto.parent.iterdir()) == [".llmb_save.lock", "autosave.hoi4", F.KEEP_NAME]
    asker.request()                                                    # one file, reused
    assert b"fresh 2" in kept.read_bytes() and len(list(auto.parent.iterdir())) == 3


def test_1082_nobody_playing_uses_the_autosave_and_keeps_no_copy(tmp_path):
    asker, posts = _asker(tmp_path, person=False)
    assert asker.request() == asker.autosave and posts == [1]
    assert not (asker.autosave.parent / F.KEEP_NAME).exists()


def test_1082_the_responder_asks_at_a_planning_turn_and_weekly_once_a_day(tmp_path):
    calls = []
    fake = SimpleNamespace(effective="on_demand", newest_date=lambda: "1942-07-01",
                           maybe=lambda s, g, demand: calls.append((s, g, demand)) or True)
    owner = SimpleNamespace(fresh_save=fake, tag="GER", _now_date=lambda: "1942-07-20",
                            _date=lambda: "1942-07-20", _log=lambda t: None)
    assert Responder._fresh(owner, demand=True) is True
    assert Responder._fresh(owner, demand=False) is False              # on demand: no daily look
    fake.effective = "weekly"
    Responder._fresh(owner, demand=False)
    Responder._fresh(owner, demand=False)                               # same game day: once
    assert calls == [("1942-07-01", "1942-07-20", True), ("1942-07-01", "1942-07-20", False)]
    fake.effective = "off"
    assert Responder._fresh(owner, demand=True) is False and len(calls) == 2


def test_1082_the_setting_reaches_play_ai_and_the_responders():
    parser = build_parser()
    assert parser.parse_args(["play-ai", "--fresh-save", "weekly"]).fresh_save == "weekly"
    baked = ["baked", "--tag", "GER", "--game-dir", ".", "--fresh-save", "on_demand"]
    assert parser.parse_args(baked).fresh_save == "on_demand"
    assert parser.parse_args(["play-ai"]).fresh_save is None
    src = (Path(F.__file__).parent / "play_session.py").read_text(encoding="utf-8")
    assert '+ (["--fresh-save", self.fresh_save] if self.fresh_save else [])' in src


def test_1082_the_freeze_is_the_longest_stretch_without_a_log_line():
    assert M.longest_gap([1.0, 1.2, 3.5, 3.6], 1.0, 4.0) == 2.3
    assert M.longest_gap([], 0.0, 0.7) == 0.7
