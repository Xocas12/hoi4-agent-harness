"""#678: a transcript whose last line a crash cut off. The resumed run's records start on a line
of their own, and rebuild skips the one unreadable line instead of stopping there, so a second
resume still sees every turn and every token after it."""

from __future__ import annotations

from hoi4_harness.agent.loop import Transcript
from hoi4_harness.agent.resume import rebuild


def _turn(transcript: Transcript, n: int, date: str) -> None:
    transcript.write("observe", turn=n, date=date)
    transcript.write("llm", usage={"input_tokens": 1000, "output_tokens": 10})
    transcript.write("turn_end", turn=n)


def test_678_truncate_resume_twice_and_find_the_second_segments_turns_and_usage(tmp_path):
    path = tmp_path / "transcript.jsonl"
    first = Transcript(path)
    _turn(first, 1, "1936.1.1")
    _turn(first, 2, "1936.1.2")
    with path.open("a", encoding="utf-8") as handle:
        handle.write('{"t": 1, "kind": "observe", "turn": 3, "da')       # the crash
    one = rebuild(path)
    assert (one.turns, one.usage.input_tokens, one.truncated) == (2, 2000, True)
    second = Transcript(path, append=True)                                # resume 1
    for n, date in ((3, "1936.1.3"), (4, "1936.1.4"), (5, "1936.1.5")):
        _turn(second, n, date)
    two = rebuild(path)                                                   # resume 2
    assert two.turns == 5 and two.usage.input_tokens == 5000
    assert two.last_date == "1936.1.5" and two.truncated


def test_678_appending_to_a_terminated_transcript_adds_no_blank_line(tmp_path):
    path = tmp_path / "transcript.jsonl"
    _turn(Transcript(path), 1, "1936.1.1")
    before = path.read_text(encoding="utf-8")
    Transcript(path, append=True)
    assert path.read_text(encoding="utf-8") == before
