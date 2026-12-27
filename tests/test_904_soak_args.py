"""#904: soak refuses a speed the game does not have and an --ai with no country."""

from __future__ import annotations

import pytest

from hoi4_harness import soak as SK

BASE = ["plan", "--save", "S.hoi4", "--me", "HAI", "--end", "1940-01-01"]


@pytest.mark.parametrize("extra", [["--ai", "GER", "--speed", "9"], ["--ai", "GER", "--speed", "0"],
                                   ["--ai", ",,"], ["--ai", " "]])
def test_904_refused_before_anything_runs(tmp_path, extra, capsys):
    with pytest.raises(SystemExit) as stop:
        SK.main(BASE + ["--rig", str(tmp_path)] + extra)
    assert stop.value.code == 2
    assert "play-ai" not in capsys.readouterr().out


@pytest.mark.parametrize("extra", [["--ai", "GER", "--speed", "1"], ["--ai", "GER,SOV", "--speed", "5"],
                                   ["--ai", "GER"]])
def test_904_accepted_as_before(tmp_path, extra, capsys):
    assert SK.main(BASE + ["--rig", str(tmp_path)] + extra) == 0
    assert "play-ai" in capsys.readouterr().out
