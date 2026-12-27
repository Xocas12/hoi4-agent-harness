"""#713, as #1054 settled it: the mod and live_setup.py ship in the package, so a wheel install runs;
play-ai refuses an install that has lost them, and no doc installs the package from an index."""

from __future__ import annotations

import re
from pathlib import Path

from hoi4_harness import play_session

ROOT = Path(__file__).resolve().parents[1]


def test_713_a_clone_passes_the_check():
    assert play_session.install_problem() is None


def test_713_an_install_that_lost_its_parts_is_refused_with_the_sentence(tmp_path):
    problem = play_session.install_problem(tmp_path)
    assert problem and problem.startswith("this installation of the harness is broken")
    assert "scripts/live_setup.py" in problem and "mod/llm_bridge" in problem


def test_713_play_ai_check_names_it(monkeypatch, tmp_path):
    monkeypatch.setattr(play_session, "REPO", tmp_path)
    session = play_session.Session("POL", ["GER"], game_dir=tmp_path / "game",
                                   user_dir=tmp_path / "user", run_root=tmp_path / "runs",
                                   out=lambda line: None)
    assert any(p.startswith("this installation of the harness is broken") for p in session.check())


def test_713_no_doc_installs_the_package_from_an_index():
    texts = [ROOT / "README.md", *sorted((ROOT / "docs").rglob("*.md"))]
    bad = [str(p.relative_to(ROOT)) for p in texts
           if re.search(r"pip install ['\"]?hoi4-agent-harness", p.read_text(encoding="utf-8"))]
    assert bad == []
    assert "Install.cmd" in (ROOT / "README.md").read_text(encoding="utf-8")
