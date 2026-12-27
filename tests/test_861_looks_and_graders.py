"""#861: what a look shows when the save has it, the model's own looks in the timeline, and the
graders that read the looks (#545, #565). Found in the 12-27 live checks."""

from __future__ import annotations

import json

from hoi4_harness import prelook, rehearsal_grade
from test_496_live_sight import Index
from test_816_chat_latency import _ger, _timeline


class _Saved:
    """A sight whose channel is not ready: every look comes back with the newest save's screens."""

    peek = None

    def __init__(self, screens=None, country=None):
        self.screens, self.country = screens or [], country

    def look(self, ident, fallback=None, peek=False):
        base = {"view": "now", "live": False,
                "why": "the live query could not run: the live channel is not ready: game paused",
                "as_of": "the save of 1940-05-01 (not live)"}
        if str(ident).isalpha():
            return {**base, "screen": self.country}
        return {**base, "screen": self.screens[0], "screens": list(self.screens)}


def test_861_a_country_the_save_screen_does_not_know_is_shown_from_the_public_facts():
    asked = []

    def fallback(view, ident):
        asked.append((view, ident))
        return {"view": "public", "id": ident, "save_date": "1940-05-01",
                "facts": ["Soviet Union (SOV) is at war with Finland (FIN)",
                          "Soviet Union (SOV) and Germany (GER) have a non-aggression pact"]}

    unknown = {"view": "country", "tag": "SOV", "known": False, "save_date": "1940-05-01",
               "note": "not a neighbour, an enemy or the person's country in this save"}
    looks = prelook.TurnLooks(_Saved(country=unknown), "ENG", index=Index(), fallback=fallback)
    looks.look_country("SOV")
    look = looks.looks[-1]
    assert ("public", "SOV") in asked
    assert look.lines and "at war with Finland" in look.lines[0]
    assert look.as_of == "the save of 1940-05-01 (not live)"
    assert "NOT LIVE, from the save of 1940-05-01" in looks.prompt()


def test_861_states_whose_save_screen_came_back_late_are_not_called_absent_from_the_save():
    screens = [{"view": "state", "state": 318, "name": "Haiti", "held_by": "HAI", "save_date": "1940-05-01"},
               {"error": "the newest save's screen was not ready within 3 s (the save is still being read)",
                "late": True}]
    looks = prelook.TurnLooks(_Saved(screens), "ENG", index=Index())
    looks.look_states([318, 219])
    by_what = {look.what: look.as_of for look in looks.looks}
    assert by_what["states 219"] == "nothing: no live answer, and the save was not read in time"
    assert 318 in looks.saved
    assert not any("nothing in the newest save" in a for a in by_what.values())


def test_861_the_models_own_look_is_written_to_the_timeline(tmp_path, monkeypatch):
    _w, r = _ger(tmp_path, monkeypatch, lambda *a, **k: {"messages": []})
    out = r.live_sight.look("Minsk")              # what the look tool's closure gets back
    assert out.get("states")
    r._mark_tool_look("Minsk", out)
    rows = [x for x in _timeline(r) if x.get("kind") == "tool_look"]
    assert rows and rows[-1]["states"] == [206] and rows[-1]["live"] is True
    assert rows[-1]["ident"] == "Minsk" and "game hour" in rows[-1]["as_of"]


# --- the graders -----------------------------------------------------------------------------------


def _run(tmp_path, timeline, chat=()):
    folder = tmp_path / "play-hai-vs-ger"
    (folder / "ger").mkdir(parents=True)
    (folder / "session.json").write_text(json.dumps({"ais": ["GER"]}), encoding="utf-8")
    (folder / "chat.jsonl").write_text("".join(json.dumps(x) + "\n" for x in chat), encoding="utf-8")
    (folder / "ger" / "timeline.jsonl").write_text("".join(json.dumps(x) + "\n" for x in timeline),
                                                   encoding="utf-8")
    return rehearsal_grade.Run(folder, span="all")


def _clause(ident):
    return next(run for i, _t, run in rehearsal_grade.CHECKS if i == ident)


HOLD = [{"ts": 100.0, "kind": "clock_hold", "step": "begin", "date": "1940-07-07"},
        {"ts": 130.0, "kind": "clock_hold", "step": "end"}]
SAVED = {"what": "states 318", "live": False, "as_of": "the save of 1940-05-01 (not live)"}
NOTHING = {"what": "states 219", "live": False,
           "as_of": "nothing: no live answer, and the save was not read in time"}


def test_861_the_persons_pause_answered_from_the_save_with_its_date_passes_545(tmp_path):
    rows = HOLD + [{"ts": 300.0, "kind": "looks", "role": "chat", "date": "1940-07-09", "looks": [SAVED],
                    "missed": ["states [318]: the live query could not run: the live channel is not "
                               "ready: game paused"]},
                   {"ts": 110.0, "kind": "looks", "role": "chat", "date": "1940-07-07",
                    "looks": [{"what": "SOV", "live": True, "as_of": "game hour 1940.07.07.03"}]}]
    got = _clause("#545")(_run(tmp_path, rows))
    assert got.verdict == rehearsal_grade.PASS, got.evidence
    assert "1 looks answered from the newest save with its date" in got.evidence[0]


def test_861_a_look_with_nothing_during_a_clock_hold_fails_545(tmp_path):
    rows = HOLD + [{"ts": 120.0, "kind": "looks", "role": "chat", "date": "1940-07-07", "looks": [NOTHING]}]
    got = _clause("#545")(_run(tmp_path, rows))
    assert got.verdict == rehearsal_grade.FAIL and "states 219" in " ".join(got.evidence)
    # the same look outside every hold (the person's pause) is for a person to read, not a fail
    rows = HOLD + [{"ts": 200.0, "kind": "looks", "role": "chat", "date": "1940-07-08", "looks": [NOTHING]}]
    assert _clause("#545")(_run(tmp_path / "b", rows)).verdict == rehearsal_grade.MANUAL


def test_861_grader_565_counts_the_models_own_look_at_paris(tmp_path):
    chat = [{"id": 1, "ts": 10.0, "from": "person", "to": "global", "text": "who holds paris now?"},
            {"id": 2, "ts": 20.0, "from": "GER", "to": "person", "text": "Italy holds Paris.", "reply_to": 1}]
    tool = {"ts": 15.0, "kind": "tool_look", "ident": "Paris", "states": [16], "live": True}
    got = _clause("#565")(_run(tmp_path, [tool], chat))
    assert got.verdict == rehearsal_grade.MANUAL, got.evidence
    assert "1 look tool call(s)" in got.evidence[0]
    turn = {"ts": 12.0, "kind": "looks", "role": "chat",
            "looks": [{"what": "states 16, 64", "live": True, "as_of": "game hour 1940.11.19.2"}]}
    assert _clause("#565")(_run(tmp_path / "b", [turn], chat)).verdict == rehearsal_grade.MANUAL
    assert _clause("#565")(_run(tmp_path / "c", [], chat)).verdict == rehearsal_grade.FAIL
