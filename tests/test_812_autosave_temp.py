"""#812: every autosave detached the live and command channels, because the half-written
autosave_temp.hoi4 was read as an ironman save (12-27 rig run)."""

from hoi4_harness.cmdchannel import save_changed_refusal


def _save(path, text):
    path.write_bytes(text)
    return path


def test_812_the_games_temp_write_keeps_the_channel(tmp_path):
    gated = _save(tmp_path / "R10_S1_1939.hoi4", b"HOI4txt\ndate=\"1939.8.15.1\"\n")
    temp = _save(tmp_path / "autosave_temp.hoi4", b"")                     # half written
    assert save_changed_refusal(gated, temp) is None


def test_812_a_newest_save_gone_by_the_check_keeps_the_channel(tmp_path):
    gated = _save(tmp_path / "R10_S1_1939.hoi4", b"HOI4txt\n")
    assert save_changed_refusal(gated, tmp_path / "autosave_temp.hoi4") is None
    assert save_changed_refusal(gated, tmp_path / "gone.hoi4") is None


def test_812_a_finished_ironman_or_binary_save_is_still_refused(tmp_path):
    gated = _save(tmp_path / "R10_S1_1939.hoi4", b"HOI4txt\n")
    iron = _save(tmp_path / "autosave.hoi4", b"HOI4txt\nironman=yes\n")
    binary = _save(tmp_path / "other.hoi4", b"HOI4bin\x00\x01")
    assert "ironman" in save_changed_refusal(gated, iron)
    assert "ironman" in save_changed_refusal(gated, binary)
