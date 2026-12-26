"""#558, rehearsal 10 S1: the grader failed with "build 1 for 1939-09-12, start save 1939-08-15".
The build had read the start save (looks in timeline.jsonl answered from it from 08-28). The
line's date is the newer of the log's and the save's, and the game had run to 09-12 by the time
the first build was made. The line now names the save the build read, and the grader reads that.
"""

import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import rehearsal_grade as RG
from hoi4_harness import world_file as WF
from hoi4_harness.responder import Responder
from test_world_file import game, log_lines  # noqa: F401 - the fixture

FIX = Path(__file__).parent / "fixtures" / "r10_s1"
START = FIX / "start_1939_8_15.hoi4"
OLD = "responder GER: world tree: build 1 for 1939-09-12 in 169.0 s (156 files written)"


@pytest.fixture
def s1(tmp_path) -> Path:
    shutil.copytree(FIX / "run", tmp_path / "run")
    return tmp_path / "run"


def clause(run: Path) -> RG.Result:
    return next(r for r in RG.grade(RG.Run(run, start_save=START)) if r.clause == "#558")


def said(run: Path, line: str) -> None:
    (run / "ger" / "chat.out").write_text(line + "\n", encoding="utf-8")


def with_save(day: str, build: int = 1) -> str:
    return (f"responder GER: world tree: build {build} for 1939-09-12 (save of {day}) in 169.0 s "
            "(156 files written)")


def test_558_the_report_and_the_log_line_name_the_save_the_build_read(game):  # noqa: F811
    game["log"].write_text(log_lines("1936.04.12"), encoding="utf-8")
    tree = WF.WorldFile(game["out"], "SWE", "GER", save_dir=game["saves"], log_path=game["log"],
                        game_dir=game["root"], layer=game["layer"])
    report = tree.refresh()
    assert (report.date, report.save_date) == ("1936-04-12", "1936-03-01")
    lines: list[str] = []
    me = SimpleNamespace(tag="SWE", _log=lines.append, _now_date=lambda: "1936-04-12",
                         sight=SimpleNamespace(tree=tree, tree_error=None, watch=None))
    Responder._tree_health(me)
    assert "world tree: build 1 for 1936-04-12 (save of 1936-03-01) in" in lines[0]


def test_558_the_first_build_is_judged_by_its_saves_date(s1):
    said(s1, with_save("1939-08-15"))
    assert clause(s1).verdict == RG.PASS
    said(s1, with_save("1939-09-01"))
    assert clause(s1).verdict == RG.FAIL
    said(s1, with_save("1939-09-01", build=3))          # build 1's own line was not logged
    assert clause(s1).verdict == RG.MANUAL


def test_558_the_rehearsal_10_line_without_a_save_date_is_left_to_a_person(s1):
    assert (s1 / "ger" / "chat.out").read_text(encoding="utf-8").strip() == OLD
    got = clause(s1)
    assert got.verdict == RG.MANUAL
    assert "read the save of 1939-08-15" in " ".join(got.evidence)
    (s1 / "ger" / "timeline.jsonl").unlink()            # nothing shows the start save was read
    assert clause(s1).verdict == RG.FAIL
