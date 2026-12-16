"""scripts/probe_gui_reload.py (probe P7): file writing, the verdicts, the rig guard. No game."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("probe_gui_reload", ROOT / "scripts" / "probe_gui_reload.py")
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def test_prepare_writes_three_files_and_clean_removes_them(tmp_path):
    written = probe.write(tmp_path, 0)
    assert len(written) == 3
    loc = (tmp_path / probe.LOC).read_bytes()
    assert loc.startswith(b"\xef\xbb\xbfl_english:\n")
    gui = (tmp_path / probe.GUI).read_text(encoding="utf-8")
    assert 'text = "LLMB PROBE B v0"' in gui and f'text = "{probe.LOC_KEY}"' in gui
    assert gui.count("{") == gui.count("}")
    assert "context_type = player_context" in (tmp_path / probe.SCRIPTED).read_text(encoding="utf-8")
    assert len(probe.clean(tmp_path)) == 3 and probe.clean(tmp_path) == []


def test_verdicts():
    assert probe.verdict(probe.GUI, []) == "no reload line"
    assert probe.verdict(probe.GUI, [{"poke": 0, "log": "game.log", "line": "reload interface"}]) \
        == "no reload line"                                         # before the first poke
    assert probe.verdict(probe.GUI, [{"poke": 2, "log": "game.log",
                                      "line": "Reloading interface/llmb_chat_probe.gui"}]) == "reload seen"
    assert probe.verdict(probe.LOC, [{"poke": 1, "log": "error.log",
                                      "line": "Error parsing llmb_chat_probe_l_english.yml"}]) == "error"


def test_poke_reads_new_log_lines_only(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "game.log").write_text("old reload line\n", encoding="utf-8")
    (logs / "error.log").write_text("", encoding="utf-8")

    def fake_sleep(_s):
        with (logs / "game.log").open("a", encoding="utf-8") as h:
            h.write("[12:00][1941.06.01] Reloaded interface/llmb_chat_probe.gui\nunrelated\n")

    result = probe.poke(tmp_path / "mod", logs, pokes=2, gap=0, shots=None, sleep=fake_sleep)
    assert [h["poke"] for h in result["hits"]] == [1, 2]
    assert result["B_gui"] == "reload seen"
    assert 'v2"' in (tmp_path / "mod" / probe.GUI).read_text(encoding="utf-8")


def test_refuses_the_real_user_folder():
    with pytest.raises(SystemExit, match="rig"):
        probe._guard(probe.REAL_USER_DIR / "mod" / "llm_bridge", False)
    probe._guard(probe.REAL_USER_DIR / "mod" / "llm_bridge", True)     # explicit override only


def test_m3_a_reload_line_credits_only_the_route_it_names():
    """Review 12-16: one line naming only the .gui, or any line with 'reload' in it, marked both
    routes 'reload seen'."""
    gui_only = [{"poke": 1, "log": "game.log", "line": "Reloading file: interface/llmb_chat_probe.gui"}]
    assert probe.verdict(probe.GUI, gui_only) == "reload seen"
    assert probe.verdict(probe.LOC, gui_only) == "no reload line"
    music = [{"poke": 2, "log": "game.log", "line": "[12:00] Reloaded music database"}]
    assert probe.verdict(probe.GUI, music) == "no reload line"
    assert probe.verdict(probe.LOC, music) == "no reload line"
    assert probe.unattributed(music) == music and probe.unattributed(gui_only) == []
    loc = [{"poke": 1, "log": "game.log",
            "line": "Reloaded localisation\\english\\llmb_chat_probe_l_english.yml"}]
    assert probe.verdict(probe.LOC, loc) == "reload seen"
    assert probe.verdict(probe.GUI, loc) == "no reload line"


def test_m3_poke_reports_unattributed_reload_lines(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "game.log").write_text("", encoding="utf-8")

    def fake_sleep(_s):
        with (logs / "game.log").open("a", encoding="utf-8") as h:
            h.write("Reloaded music database\n")

    result = probe.poke(tmp_path / "mod", logs, pokes=1, gap=0, shots=None, sleep=fake_sleep)
    assert result["B_gui"] == result["C_loc"] == "no reload line"
    assert [h["line"] for h in result["unattributed"]] == ["Reloaded music database"]


def test_m4_refuses_the_game_install_even_with_the_override(tmp_path, monkeypatch):
    """Review 12-16: a --mod-dir inside the install passed the guard, and prepare/poke would have
    written interface/, common/ and localisation/ files into the game."""
    install = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
    for allow in (False, True):
        with pytest.raises(SystemExit, match="install"):
            probe._guard(install, allow)
        with pytest.raises(SystemExit, match="install"):
            probe._guard(install / "mod" / "llm_bridge", allow)
    other = tmp_path / "Games" / "HOI4"                        # an install HOI4_GAME_DIR names
    (other / "common" / "country_tags").mkdir(parents=True)
    monkeypatch.setenv("HOI4_GAME_DIR", str(other))
    with pytest.raises(SystemExit, match="install"):
        probe._guard(other / "interface", False)
    probe._guard(tmp_path / "rig" / "hoi4user" / "mod" / "llm_bridge", False)   # the rig: fine
