"""#1512: countries with the same war score came out of dlc/peace.md in hash order, so two
processes wrote different pages from one save."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

BUILD = """
import json
from hoi4_harness import peace
facts = peace.SaveFacts(wars=[peace.War(t, "SOV") for t in
                              "GER MON RNG PSR MAN MEN TAN ITA HUN ROM BUL FIN".split()])
facts.wars[0].score = {"GER": {"casualties": 5.0}}
print(json.dumps(peace.overview(None, facts, "GER", own=False)))
"""


def _view(seed: str) -> str:
    src = str(Path(__file__).resolve().parents[1] / "src")
    env = dict(os.environ, PYTHONHASHSEED=seed,
               PYTHONPATH=os.pathsep.join([src, os.environ.get("PYTHONPATH", "")]))
    return subprocess.run([sys.executable, "-c", BUILD], env=env, capture_output=True, text=True,
                          check=True, timeout=120).stdout


def test_1512_tied_war_scores_are_in_one_order_in_every_process():
    import json

    first = _view("1")
    assert first == _view("2") == _view("3")
    scores = json.loads(first)["your_side"]["war_score_vs_your_enemies"]
    assert list(scores) == ["GER", "BUL", "FIN", "HUN", "ITA", "MAN", "MEN", "MON", "PSR", "RNG",
                            "ROM", "TAN"]
