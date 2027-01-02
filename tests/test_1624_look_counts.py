"""#1624: the count of a run's looks (scripts/look_counts.py).

What a live run is judged on for its looks: no ``tool look`` over 10 s, no turn's looks cut at
the cap, and the number of turns whose looks told the model that something could not be looked
at. The script reads it from each seat's ``chat.out`` and ``timeline.jsonl``. #1630: it also
says how long each seat's heavy jobs stood still for looks, which is what answering looks first
costs the builds: read from the log's turns lines as heavy.py writes them."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from hoi4_harness import heavy

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "look_counts.py"
CUT = "the turn's looks are capped at 10 s and this one was not back"


def script():
    spec = importlib.util.spec_from_file_location("look_counts_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def seat(folder: Path, tag: str, chat: list[str], rows: list[dict]) -> None:
    where = folder / tag
    where.mkdir(parents=True)
    (where / "chat.out").write_text("\n".join(chat) + "\n", encoding="utf-8")
    (where / "timeline.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\nnot a row\n",
                                          encoding="utf-8")


def run(tmp_path: Path) -> Path:
    """A run folder as the rig leaves it: ``session/play-<stamp>/<seat>``."""
    play = tmp_path / "session" / "play-20270102-101500"
    (tmp_path / "session" / "play-ai-leg1.out").parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / "session" / "play-ai-leg1.out").write_text("a log beside the folder\n", encoding="utf-8")
    seat(play, "ger", [
        "[ger] tool look: ok in 0.41 s (view=now id=206)",
        "[ger] tool look: ok in 14.14 s (view=now id=SOV)",
        "[ger] tool look: refused in 20.54 s (view=production)",
        "[ger] looks (10.00 s): FRA (live, 0.40 s); missed: ENG: " + CUT,
        "[ger] looks (0.52 s): FRA (live, 0.52 s); 3 earlier order(s) not yet run by the game",
        "[ger] look now: where its 2.41 s went: 1.90 s in line for the channel, 0.00 s besides",
    ], [
        {"kind": "looks", "role": "speak", "missed": [f"ENG: {CUT}"]},
        {"kind": "looks", "role": "speak", "missed": []},
        {"kind": "looks", "role": "chat", "missed": ["states [206]: the live channel is not ready"]},
        {"kind": "turn", "role": "chat"},
    ])
    seat(play, "sov", [
        "[sov] tool look: ok in 10.00 s (view=now id=GER)",
        "[sov] tool look: ok in 12.03 s (view=now id=GER)",
    ], [
        {"kind": "looks", "role": "chat", "missed": [f"GER: {CUT}", f"states 206: {CUT}"]},
    ])
    return tmp_path


def test_1624_the_looks_of_a_run_are_counted_per_seat_and_in_all(tmp_path, capsys):
    counts = script()
    assert counts.main([str(run(tmp_path)), "--json"]) == 0
    ger, sov, both = json.loads(capsys.readouterr().out)
    assert (ger["seat"], sov["seat"], both["seat"]) == ("GER", "SOV", "all")
    assert (ger["model_looks"], ger["over_10s"], ger["worst_s"], ger["refused"]) == (2, 1, 14.14, 1)
    assert (ger["turns_with_looks"], ger["told_of_a_miss"], ger["cut_at_the_cap"]) == (3, 2, 1)
    assert ger["lines"] == 1, "only the line the grade counts: the two new ones are not such lines"
    assert ger["by_role"] == {
        "speak": {"turns_with_looks": 2, "told_of_a_miss": 1, "cut_at_the_cap": 1},
        "chat": {"turns_with_looks": 1, "told_of_a_miss": 1, "cut_at_the_cap": 0}}
    assert (sov["model_looks"], sov["over_10s"], sov["worst_s"]) == (2, 1, 12.03), "10.00 s is not over"
    assert (both["model_looks"], both["over_10s"], both["worst_s"], both["refused"]) == (4, 2, 14.14, 1)
    assert (both["turns_with_looks"], both["told_of_a_miss"], both["cut_at_the_cap"]) == (4, 3, 2)
    assert both["by_role"]["chat"] == {"turns_with_looks": 2, "told_of_a_miss": 2, "cut_at_the_cap": 1}


def test_1624_the_table_names_the_turns_by_role(tmp_path, capsys):
    counts = script()
    assert counts.main([str(run(tmp_path))]) == 0
    text = capsys.readouterr().out.splitlines()
    assert text[0].split("  ")[0] == "seat" and "told of a miss" in text[0]
    assert text[3].split() == ["all", "4", "2", "14.14", "1", "4", "3", "2", "1"]
    assert text[4] == "chat turns with looks: 2, told of a miss 2, cut at the cap 1"
    assert text[5] == "speak turns with looks: 2, told of a miss 1, cut at the cap 1"


def test_1624_a_seat_folder_or_a_play_folder_can_be_given_too(tmp_path, capsys):
    counts = script()
    root = run(tmp_path)
    play = root / "session" / "play-20270102-101500"
    for folder in (root / "session", play):
        assert counts.main([str(folder), "--json"]) == 0
        assert [row["seat"] for row in json.loads(capsys.readouterr().out)] == ["GER", "SOV", "all"]


def turns_line(tag: str, times: int, seconds: float, for_turns: float) -> str:
    """A turns line of a responder's log, as heavy.py writes it."""
    stood = {"times": times, "s": seconds, "of": {"": seconds - for_turns, heavy.FOR_A_TURN: for_turns}}
    return f"responder {tag}: " + heavy.stats_line({**heavy.Turns._zero(), "taken": 3, "stood": stood})


def test_1630_the_seconds_jobs_stood_still_for_looks_are_read_from_the_turns_lines(tmp_path, capsys):
    counts = script()
    play = tmp_path / "session" / "play-20270102-101500"
    seat(play, "ger", [
        turns_line("GER", 4, 2.5, 1.0),
        "[ger] tool look: ok in 0.41 s (view=now id=206)",
        turns_line("GER", 9, 6.1, 2.4),             # the last line of the responder's first start
        turns_line("GER", 2, 0.8, 0.3),             # it started again: the figures begin anew
        turns_line("GER", 5, 3.0, 1.1),
    ], [])
    seat(play, "sov", [
        "[sov] tool look: ok in 1.00 s (view=now id=GER)",
        "responder SOV: " + heavy.stats_line({**heavy.Turns._zero(), "taken": 3}),   # an older log
    ], [])
    assert counts.main([str(tmp_path), "--json"]) == 0
    ger, sov, both = json.loads(capsys.readouterr().out)
    assert (ger["jobs_stood_times"], ger["jobs_stood_s"], ger["jobs_stood_for_turns_s"]) == (14, 9.1, 3.5)
    assert (sov["jobs_stood_times"], sov["jobs_stood_s"], sov["jobs_stood_for_turns_s"]) == (None,) * 3
    assert (both["jobs_stood_times"], both["jobs_stood_s"], both["jobs_stood_for_turns_s"]) == (14, 9.1, 3.5)
    assert ger["lines"] == 0, "a turns line is not a look that missed or was cut"
    assert counts.main([str(tmp_path)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == (
        "jobs stood still for looks: GER 9.1 s in 14 stands (3.5 s for turns' looks); "
        "all 9.1 s in 14 stands (3.5 s for turns' looks)")


def test_1630_a_log_that_does_not_say_how_long_jobs_stood_still_is_not_read_as_no_time(tmp_path, capsys):
    counts = script()
    assert counts.main([str(run(tmp_path))]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == (
        "jobs stood still for looks: these logs do not say (a run before the turns line said it)")


def test_1624_a_folder_without_seats_is_an_error_and_not_a_table_of_zeros(tmp_path, capsys):
    assert script().main([str(tmp_path)]) == 2
    out = capsys.readouterr()
    assert out.out == "" and "no seat folder" in out.err
