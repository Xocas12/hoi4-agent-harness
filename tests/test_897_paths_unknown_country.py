"""#897: paths refuses a country tag the playset does not define, as mod-actions does."""

from types import SimpleNamespace

from hoi4_harness import cli, pathchoice
from hoi4_harness.config import HarnessConfig


def _run(monkeypatch, tmp_path, tag):
    monkeypatch.setattr(HarnessConfig, "build_index", lambda self: SimpleNamespace(tags={"GER", "SOV"}))
    monkeypatch.setattr(pathchoice, "build_menu", lambda index, country: {"tag": country})
    monkeypatch.setattr(pathchoice, "render_menu", lambda menu: f"Paths open to {menu['tag']}")
    return cli.main(["paths", "--game-dir", str(tmp_path), "--country", tag])


def test_897_an_undefined_tag_is_refused(monkeypatch, tmp_path, capsys):
    assert _run(monkeypatch, tmp_path, "XXQ") == 1
    out, err = capsys.readouterr()
    assert "there is no country 'XXQ' in this playset" in err and "Paths open" not in out


def test_897_a_defined_tag_prints_its_menu(monkeypatch, tmp_path, capsys):
    assert _run(monkeypatch, tmp_path, "ger") == 0
    assert "Paths open to ger" in capsys.readouterr().out
