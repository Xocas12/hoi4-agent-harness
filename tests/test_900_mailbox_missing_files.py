"""#900: mailbox system / answer --file answer in a sentence when the file is missing."""

from hoi4_harness import cli


def test_900_system_without_system_md(tmp_path, capsys):
    rc = cli.main(["mailbox", "system", "--dir", str(tmp_path / "no run here")])
    out = capsys.readouterr().out
    assert rc == 2
    assert "no system prompt" in out
    assert "Traceback" not in out


def test_900_answer_file_missing(tmp_path, capsys):
    missing = tmp_path / "no such answer.json"
    rc = cli.main(["mailbox", "answer", "--dir", str(tmp_path), "--file", str(missing)])
    out = capsys.readouterr().out
    assert rc == 1
    assert out.startswith("REFUSED: cannot read")
    assert "no such answer.json" in out
