"""#1031: docs/meta-verification-1.20.2.md holds each claim with a verdict, a file and line and the real
value, and scripts/meta_verification.py rebuilds it from the install."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("meta_verification", ROOT / "scripts" / "meta_verification.py")
MV = importlib.util.module_from_spec(spec)
sys.modules["meta_verification"] = MV
spec.loader.exec_module(MV)
DATA = json.loads(MV.JSON_PATH.read_text(encoding="utf-8"))
needs_game = pytest.mark.skipif(not (MV.GAME / MV.DEFINES).is_file(), reason="needs the 1.20 install")


def test_1031_every_claim_has_a_verdict_and_a_confirmed_or_wrong_one_names_its_line():
    assert len(DATA["claims"]) == len(MV.CLAIMS) > 90
    for claim in DATA["claims"]:
        assert claim["verdict"] in MV.VERDICTS, claim
        if claim["verdict"] in ("confirmed", "wrong"):
            assert claim["facts"], claim
        for fact in claim["facts"]:
            assert DATA["facts"][fact]["file"] and DATA["facts"][fact]["value"], fact


def test_1031_the_ten_open_questions_are_answered():
    assert len(MV.OPEN_QUESTIONS) == 10
    page = MV.MD_PATH.read_text(encoding="utf-8")
    assert all(answer.replace("|", "\\|") in page for _q, answer in MV.OPEN_QUESTIONS)


def test_1031_the_page_is_the_tables():
    assert MV.MD_PATH.read_text(encoding="utf-8") == MV.markdown(DATA)


@needs_game
def test_1031_the_committed_table_is_what_the_install_says():
    assert MV.build() == DATA, "run python scripts/meta_verification.py --write and read the diff"


@needs_game
@pytest.mark.parametrize("verdict, claimed", [("confirmed", "MASTERY_BANK_MAX=999"),
                                              ("wrong", "MASTERY_BANK_MAX=200")])
def test_1031_a_verdict_the_files_contradict_is_refused(monkeypatch, verdict, claimed):
    monkeypatch.setattr(MV, "CLAIMS", (("x", "a claim", verdict, claimed, ""),))
    with pytest.raises(SystemExit, match="a claim"):
        MV.build()
