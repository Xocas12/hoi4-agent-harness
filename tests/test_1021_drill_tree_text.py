"""#1021: the drill's tree and timeline checks missed alert texts the model was given. The texts
reach the model as plan reasons, which the per-country timeline records
(<run_dir>/<session>/<tag>/timeline.jsonl); the old tree check read only .md files and the old
timeline check only <run_dir>/timeline.jsonl."""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import perception_drill as D  # noqa: E402

# Three entries copied verbatim from the rig's timeline, drill6 2026-12-27 (main 47ba262c),
# session/play-hai-vs-ger/ger/timeline.jsonl lines 74, 452 and 619.
REAL = (Path(__file__).resolve().parent / "data" / "drill6_timeline_1021.jsonl").read_text(
    encoding="utf-8").splitlines()

# The drill6 runner's patterns, as it ran them
PATTERNS = {"B34_gain": r"Popup: Captured [^\"]{0,40}facility[^\"]{0,40} from SOV",
            "B34_lose": r"Popup: Facility Captured in [^\"]{0,60}: SOV took our",
            "B32_reward": r"Mastery Reward Unlocked"}


def _session(tmp_path: Path) -> Path:
    ger = tmp_path / "session" / "play-hai-vs-ger" / "ger"
    ger.mkdir(parents=True)
    (ger / "timeline.jsonl").write_text("\n".join(REAL) + "\n", encoding="utf-8")
    (ger / "world.md").write_text("# world\nnothing about facilities here\n", encoding="utf-8")
    return tmp_path / "session"


def test_1021_the_tree_check_finds_the_alert_texts_the_planner_was_given(tmp_path):
    text = D._tree_text(_session(tmp_path), 1798385000.0)
    found = {k: bool(re.search(p, text)) for k, p in PATTERNS.items()}
    assert found == {"B34_gain": True, "B34_lose": True, "B32_reward": True}
    assert "nothing about facilities here" in text                    # the .md files still count


def test_1021_the_timeline_check_reads_the_per_country_timeline_since_the_drill_started(tmp_path):
    session = _session(tmp_path)
    text = D._timeline_text(session, 1798385500.0)                    # after line 74's entry
    assert "Facility Captured in Brandenburg (state 64): SOV took our land facility" in text
    assert "fac|64|GER|SOV" in text and "dm|paratroopers_2|2" in text
    assert "Moscow (state 219)" not in text                           # before the drill started
