"""#633: the debrief writes the notes it gives the model beside its system prompt, and the
grader's #510d reads those notes, not the system prompt."""

import shutil
from pathlib import Path

import pytest

from hoi4_harness import debrief
from hoi4_harness import rehearsal_grade as RG
from test_571_grade_run import verdicts
from test_debrief import FIXTURE, FakeFactory

R9 = Path(__file__).parent / "fixtures" / "r9_grade"


@pytest.fixture
def run_dir(tmp_path) -> Path:
    target = tmp_path / "runs" / "play-hai-vs-ger"
    shutil.copytree(FIXTURE, target)
    return target


def test_633_the_debrief_writes_the_notes_it_asks_with(run_dir):
    fake = FakeFactory()
    assert debrief.run(run_dir, factory=fake, out=lambda s: None) is not None
    notes = run_dir / "ger" / "notes_GER_debrief.md"
    assert notes.is_file()
    assert notes.read_text(encoding="utf-8") == fake.prompts[0]
    assert "## How your goals changed" in fake.prompts[0]
    # The system file stays the system prompt alone.
    assert "## How your goals changed" not in (run_dir / "ger" / "system_GER_debrief.md").read_text(
        encoding="utf-8")


@pytest.fixture
def r9(tmp_path) -> Path:
    shutil.copytree(R9, tmp_path / "r9")
    return tmp_path / "r9"


def test_633_510d_passes_on_the_notes_with_the_goals_heading(r9):
    with open(r9 / "run" / "ger" / "notes_GER_debrief.md", "a", encoding="utf-8") as fh:
        fh.write("\n## How your goals changed: the reviews you scheduled and their outcomes\n- x\n")
    assert verdicts(r9)["#510d"] == RG.PASS


def test_633_510d_ignores_the_heading_in_the_system_prompt(r9):
    with open(r9 / "run" / "ger" / "system_GER_debrief.md", "a", encoding="utf-8") as fh:
        fh.write("\n## How your goals changed: the reviews you scheduled and their outcomes\n- x\n")
    assert verdicts(r9)["#510d"] == RG.FAIL


def test_633_510d_not_exercised_without_notes(r9):
    (r9 / "run" / "ger" / "notes_GER_debrief.md").unlink()
    assert verdicts(r9)["#510d"] == RG.NOT_EXERCISED
