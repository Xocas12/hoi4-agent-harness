"""B31: our generals wounded, ill, captured or released, and the enemy generals we capture, reach
the model the way a player gets them: the notification texts it is woken with (through
Responder.line_alerts, the live path) and the captured generals window (view captured_generals)."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import alerts as A
from hoi4_harness import hooks, mod_docs
from hoi4_harness.responder import Responder

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
EFFECT = MOD / "common" / "scripted_effects" / "llm_bridge_generals.txt"
ON_ACTIONS = MOD / "common" / "on_actions" / "llm_bridge_generals_on_actions.txt"


def run(day: int, tag: str = "GER", ours=(), by=(), held=()) -> list[str]:
    """One day's lines: ours = (name, wounded, sick, captured), held = (of, name or None)."""
    head = f"[12:00:00][1941.7.{day}.12]: LLMB|v5|"
    out = [head + f"gn|tag={tag}|name={n}|wounded={w}|sick={s}|captured={c}" for n, w, s, c in ours]
    out += [head + f"gnby|tag={tag}|by={b}" for b in by]
    out += [head + (f"gncap|tag={tag}|of={of}|name=|shared=1" if name is None
                    else f"gncap|tag={tag}|of={of}|name={name}") for of, name in held]
    return out + [head + f"gnend|tag={tag}|n={len(ours)}"]


def _owner(tag: str = "GER"):
    return SimpleNamespace(tag=tag, _date=lambda: "1941-07-01", interest=lambda: {tag},
                           _push=lambda *a, **k: None, _log=lambda *a: None)


def _alerts(owner, lines):
    return [a for a in Responder.line_alerts(owner, list(lines)) if a.kind == "generals"]


def test_b31_the_mod_reads_documented_triggers_daily_for_harness_countries_only():
    text = EFFECT.read_text(encoding="utf-8")
    for token in ("every_army_leader = {", "has_trait = wounded", "has_trait = sick",
                  "is_general_captured = yes", "ROOT = { has_any_general_captured_by = PREV }",
                  "limit = { has_any_general_captured_by = ROOT }",
                  "PREV = { has_any_general_captured_by = PREV }"):
        assert token in text, token
    for kind in ("gn", "gnby", "gncap", "gnend"):
        assert re.search(rf'log = "LLMB\|v5\|{kind}\|tag=\[(ROOT|THIS)\.GetTag\]', text), kind
    hooks_text = ON_ACTIONS.read_text(encoding="utf-8")
    assert "on_daily" in hooks_text and "llm_bridge_is_harness = yes" in hooks_text
    assert "llm_bridge_emit_generals = yes" in hooks_text
    assert mod_docs.check(MOD).missing == []


def test_b31_a_general_wounded_or_ill_wakes_with_the_name_and_what_it_costs():
    owner = _owner()
    assert _alerts(owner, run(1)) == []
    (wounded,) = _alerts(owner, run(2, ours=[("Erwin Rommel", 1, 0, 0)]))
    assert wounded.severity == A.WAKE
    assert wounded.text == ("Notification: our general Erwin Rommel was wounded and is taken to the rear "
                            "to recover: half skill and no abilities until the wound heals (90 days)")
    assert _alerts(owner, run(3, ours=[("Erwin Rommel", 1, 0, 0)])) == []      # said once
    (sick,) = _alerts(owner, run(4, ours=[("Erwin Rommel", 1, 0, 0), ("Walter Model", 0, 1, 0)]))
    assert sick.severity == A.WAKE
    assert sick.text == ("Notification: our general Walter Model has fallen ill: half skill and no "
                         "abilities until recovered (30 days)")
    (healed,) = _alerts(owner, run(5, ours=[("Walter Model", 0, 1, 0)]))
    assert healed.severity == A.NOTE
    assert healed.text == "Our general Erwin Rommel: the wound has healed"


def test_b31_a_general_captured_names_the_captor_and_the_release_wakes():
    owner = _owner()
    _alerts(owner, run(1))
    (taken,) = _alerts(owner, run(2, ours=[("Erwin Rommel", 0, 0, 1)], by=["ENG"]))
    assert taken.severity == A.WAKE
    assert taken.text == ("Notification: our general Erwin Rommel was captured by ENG: taken prisoner "
                          "and cannot lead our troops")
    # a second captor that held one of ours already: the new capture is named by the new captor
    (second,) = _alerts(owner, run(3, ours=[("Erwin Rommel", 0, 0, 1), ("Hans Hube", 0, 0, 1)],
                                   by=["ENG", "SOV"]))
    assert second.text.startswith("Notification: our general Hans Hube was captured by SOV:")
    (free,) = _alerts(owner, run(4, ours=[("Hans Hube", 0, 0, 1)], by=["SOV"]))
    assert free.text == ("Notification: our general Erwin Rommel is free: no longer in captivity, back "
                         "in our ranks and can lead our troops again")


def test_b31_an_enemy_general_we_capture_is_named_only_when_we_alone_hold_their_generals():
    owner = _owner()
    _alerts(owner, run(1))
    (took,) = _alerts(owner, run(2, held=[("ENG", "Bernard Montgomery")]))
    assert took.severity == A.WAKE
    assert took.text == ("Notification: Bernard Montgomery has been captured: our forces overran the ENG "
                         "commander's division and hold the commander prisoner")
    (shared,) = _alerts(owner, run(3, held=[("ENG", "Bernard Montgomery"), ("FRA", None)]))
    assert shared.text == ("Notification: we captured a FRA general (other countries hold FRA generals "
                           "too, so the mod cannot name ours)")
    assert "Montgomery" not in shared.text


def test_b31_another_countrys_lines_and_a_broken_run_say_nothing():
    owner = _owner()
    _alerts(owner, run(1))
    assert _alerts(owner, run(2, tag="ENG", ours=[("Alan Brooke", 1, 0, 0)])) == []
    # the run printed two gn lines but one was lost: no reading, no comparison
    lines = run(3, ours=[("Erwin Rommel", 1, 0, 0), ("Walter Model", 1, 0, 0)])
    assert _alerts(owner, lines[:1] + lines[2:]) == []


def test_b31_the_captured_generals_window_lists_ours_held_by_whom_and_theirs_we_hold():
    me = "GER"
    lines = run(9, tag=me, ours=[("Erwin Rommel", 0, 0, 1), ("Walter Model", 1, 0, 0)], by=["ENG"],
                held=[("SOV", "Georgy Zhukov"), ("FRA", None)])
    for line in lines:                       # the live path: every game.log line through the news parsers
        assert hooks.notes(line, me) == []   # the window's lines say nothing in the chat news
    view = hooks.VIEWS["captured_generals"]  # what look view=captured_generals opens
    got = view.fn(hooks.ViewContext(tag=me), None)
    assert got["view"] == "captured_generals" and got["as_of"]
    assert got["our_generals_captured"] == ["Erwin Rommel"]
    assert got["held_by"] == ["ENG"]
    assert got["enemy_generals_we_hold"] == ["FRA: some (other countries hold FRA generals too)",
                                             "SOV: Georgy Zhukov"]
    assert got["wounded"] == ["Walter Model"] and got["ill"] == "none"
    refused = view.fn(hooks.ViewContext(tag=me), "ENG")
    assert "error" in refused
