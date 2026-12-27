"""#895: run-check refuses a missing folder and says which checks had nothing to read."""

import json

from hoi4_harness import cli


def test_895_a_missing_folder_is_refused_with_a_message(tmp_path, capsys):
    gone = tmp_path / "no such run"
    assert cli.main(["run-check", str(gone)]) == 1
    err = capsys.readouterr().err
    assert "is not a folder" in err and "no such run" in err and "Traceback" not in err


def test_895_a_folder_without_inputs_names_the_checks_that_did_not_run(tmp_path, capsys):
    run = tmp_path / "play session"
    run.mkdir()
    assert cli.main(["run-check", str(run)]) == 0
    text = (run / "review-checks.md").read_text(encoding="utf-8")
    assert "Checks that could not run:" in text
    assert "no transcript.jsonl" in text and "no bench result" in text


def test_895_a_folder_with_a_transcript_reports_as_before(tmp_path, capsys):
    run = tmp_path / "campaign"
    run.mkdir()
    rows = [{"turn": i, "tool_calls": [{"name": "change_law", "arguments": {"law": "x"}}],
             "results": [{"ok": False, "message": "refused"}]} for i in range(3)]
    (run / "transcript.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    assert cli.main(["run-check", str(run)]) == 0
    text = (run / "review-checks.md").read_text(encoding="utf-8")
    assert "no transcript.jsonl" not in text
    assert "no bench result" in text          # still no bench row for this folder
