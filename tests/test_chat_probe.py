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
