"""#713: only an editable install from a clone is supported; play-ai refuses a non-clone install
with that sentence, and the docs say so everywhere they show an install."""

from __future__ import annotations

import re
from pathlib import Path

from hoi4_harness import play_session

ROOT = Path(__file__).resolve().parents[1]


def test_713_a_clone_passes_the_check():
    assert play_session.clone_problem() is None


def test_713_a_package_without_the_clone_is_refused_with_the_sentence(tmp_path):
    (tmp_path / "src" / "hoi4_harness").mkdir(parents=True)          # a wheel's site-packages shape
    problem = play_session.clone_problem(tmp_path)
    assert problem and problem.startswith("play-ai runs only from a clone of the repository")
    assert "scripts/live_setup.py" in problem and "mod/llm_bridge" in problem


def test_713_play_ai_check_names_it(monkeypatch, tmp_path):
    monkeypatch.setattr(play_session, "REPO", tmp_path)
    session = play_session.Session("POL", ["GER"], game_dir=tmp_path / "game",
                                   user_dir=tmp_path / "user", run_root=tmp_path / "runs",
                                   out=lambda line: None)
    assert any(p.startswith("play-ai runs only from a clone") for p in session.check())


def test_713_no_doc_shows_a_non_editable_install_of_the_package():
    texts = [ROOT / "README.md", *sorted((ROOT / "docs").rglob("*.md"))]
    bad = [str(p.relative_to(ROOT)) for p in texts
           if re.search(r"pip install ['\"]?hoi4-agent-harness", p.read_text(encoding="utf-8"))]
    assert bad == []
    assert "Only this editable install from a clone is supported" in (ROOT / "README.md").read_text(
        encoding="utf-8")
