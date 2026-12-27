"""#807: a plan commit composed every event file under the mod's shared install lock, so a
restarted responder's live install waited 8+ minutes behind it (12-27 rig run)."""

from types import SimpleNamespace

from hoi4_harness import baked, lockfile
from hoi4_harness import event_steer as E
from test_event_steer import _answer, _game


def _count_composes_under_lock(monkeypatch, bridge):
    seen = {"held": 0, "free": 0}
    real = E.mod_files

    def spy(*args, **kwargs):
        seen["held" if lockfile.held(bridge / ".llmb_install.lock") else "free"] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(E, "mod_files", spy)
    return seen


def test_807_a_plan_install_composes_nothing_while_it_holds_the_install_lock(tmp_path, monkeypatch):
    index, bridge = _game(tmp_path)
    compiled = baked.compile_plan(_answer("soviet.1", 2), "SOV", SimpleNamespace(index=index))
    seen = _count_composes_under_lock(monkeypatch, bridge)
    baked.install(compiled, bridge, "SOV")
    assert seen == {"held": 0, "free": 1}
    assert "llmb_ev_soviet_1_o2" in (bridge / "events" / "Soviet.txt").read_text(encoding="utf-8")


def test_807_a_book_changed_between_compose_and_install_is_composed_again(tmp_path, monkeypatch):
    index, bridge = _game(tmp_path)
    channel = SimpleNamespace(index=index)
    sov = baked.compile_plan(_answer("soviet.1", 1), "SOV", channel)
    ger = baked.compile_plan(_answer("news.9", 1), "GER", channel)
    prepared = E.prepare(bridge, index, "SOV", sov.answers)
    baked.install(ger, bridge, "GER")                  # another country writes the book meanwhile
    E.install(bridge, index, "SOV", sov.answers, [], prepared)
    text = (bridge / "events" / "Soviet.txt").read_text(encoding="utf-8")
    assert "llmb_ev_soviet_1_o1" in text and "llmb_ev_news_9_o1" in text
