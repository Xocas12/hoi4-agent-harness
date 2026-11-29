"""#219: after a campaign, a model reads the run and writes mistakes and fixes."""

from __future__ import annotations

import json

import pytest

from hoi4_harness.agent.llm.base import LLMResponse, Usage
from hoi4_harness.agent.llm.scripted import ScriptedClient
from hoi4_harness.cli import main
from hoi4_harness.review import REVIEW_SYSTEM, build_digest, review_run


def _row(**kw):
    return json.dumps(kw) + "\n"


def make_run(tmp_path, turns=3, fail_on=(1,), text_len=40):
    run = tmp_path / "run"
    run.mkdir()
    rows, log = [], []
    for i in range(turns):
        date = f"1936-{1 + i % 12:02d}-01"
        rows.append(_row(kind="observe", date=date, wake_reason="scheduled review",
                         brief=f"## GER -- {date}\nNow: PP {10 + i} | stability 80% | war support "
                               f"40% | manpower 1,000,000\nmore"))
        rows.append(_row(kind="llm", text=f"turn {i} reasoning " + "x" * text_len,
                         tool_calls=[{"id": f"c{i}", "name": "note", "arguments": {"text": "plan"}},
                                     {"id": f"d{i}", "name": "advance_time", "arguments": {"days": 30}}]))
        results = [{"call_id": f"c{i}", "name": "note", "content": '{"message": "Noted.", "ok": true}',
                    "is_error": False}]
        if i in fail_on:
            results.append({"call_id": f"d{i}", "name": "change_law", "is_error": True,
                            "content": json.dumps({"ok": False, "error": "refused",
                                                   "message": f"war_economy needs 50% (turn {i})"})})
        rows.append(_row(kind="actions", results=results))
        log.append(f"[2026-11-29 03:00:0{i % 10}] {date}  wake: scheduled review | wars: none")
    log.insert(0, "[2026-11-29 02:59:00] keep-awake: held (the PC will not sleep)")
    (run / "transcript.jsonl").write_text("".join(rows), encoding="utf-8")
    (run / "campaign.log").write_text("\n".join(log) + "\n", encoding="utf-8")
    return run


def test_219_the_digest_has_the_failures_timeline_numbers_and_turns(tmp_path):
    digest = build_digest(make_run(tmp_path))
    assert "3 turns, 6 calls, 1 refused or failed." in digest
    assert "- turn 1 (1936-02-01): change_law: war_economy needs 50% (turn 1)" in digest
    assert "- 1936-01-01 wake: scheduled review" in digest
    assert "keep-awake" not in digest                      # not a turn line
    assert "- 1936-03-01: PP 12 | stability 80% | war support 40% | manpower 1,000,000" in digest
    assert "### Turn 2 - 1936-03-01 (woken: scheduled review)" in digest
    assert 'advance_time({"days": 30})' in digest


def test_219_a_long_run_stays_under_the_budget_and_keeps_every_failure(tmp_path):
    fails = tuple(range(0, 400, 37))
    run = make_run(tmp_path, turns=400, fail_on=fails, text_len=500)
    digest = build_digest(run, budget=30_000)
    assert len(digest) <= 30_000
    for i in fails:
        assert f"war_economy needs 50% (turn {i})" in digest
        assert f"### Turn {i} -" in digest
    assert "### Turn 399 -" in digest and "### Turn 0 -" in digest
    assert "sampled:" in digest


def test_219_with_a_scripted_model_review_md_is_written(tmp_path):
    run = make_run(tmp_path)
    reply = "## What happened\nA.\n## Mistakes\n- B\n## Harness gaps\n- C\n" \
            "## Fixes: guidance\n- D\n## Fixes: harness\n- E"
    client = ScriptedClient([LLMResponse(text=reply, tool_calls=[], stop_reason="end_turn",
                                         usage=Usage(10, 10), model="scripted")])
    paths = review_run(run, client)
    assert [p.name for p in paths] == ["review-digest.md", "review.md"]
    assert (run / "review.md").read_text(encoding="utf-8").startswith("## What happened")
    system, messages = client.calls[0]
    assert system == REVIEW_SYSTEM and "war_economy needs 50%" in messages[0].text
    for section in ("## Mistakes", "## Harness gaps", "## Fixes: guidance", "## Fixes: harness"):
        assert section in REVIEW_SYSTEM


def test_219_digest_only_writes_only_the_digest(tmp_path, capsys):
    run = make_run(tmp_path)
    assert main(["review-run", "--run-dir", str(run), "--digest-only"]) == 0
    assert (run / "review-digest.md").exists() and not (run / "review.md").exists()


def test_219_a_dir_without_a_transcript_is_refused(tmp_path, capsys):
    assert main(["review-run", "--run-dir", str(tmp_path), "--digest-only"]) == 1
    assert "needs a campaign run directory with a transcript" in capsys.readouterr().err
    with pytest.raises(FileNotFoundError):
        build_digest(tmp_path)


def test_219_a_message_the_brief_marked_new_is_in_the_digest(tmp_path):
    run = make_run(tmp_path, turns=2)
    path = run / "transcript.jsonl"
    rows = path.read_text(encoding="utf-8").splitlines()
    first = json.loads(rows[0])
    first["brief"] += "\nMessages (reply with send_message):\n  NEW [person to GER] hold the line"
    rows[0] = json.dumps(first)
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    assert "Heard (new in the brief): [person to GER] hold the line" in build_digest(run)
