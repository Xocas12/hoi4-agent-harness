"""#1624: the count of a run's looks (scripts/look_counts.py).

What a live run is judged on for its looks: no ``tool look`` over 10 s, no turn's looks cut at
the cap, and the number of turns whose looks told the model that something could not be looked
at. The script reads it from each seat's ``chat.out`` and ``timeline.jsonl``."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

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


def test_1624_a_folder_without_seats_is_an_error_and_not_a_table_of_zeros(tmp_path, capsys):
    assert script().main([str(tmp_path)]) == 2
    out = capsys.readouterr()
    assert out.out == "" and "no seat folder" in out.err
