"""#246 item 30: the brief names the game's difficulty and rules, read once from the first
recovery save's header and kept in the run state."""

from __future__ import annotations

from hoi4_harness.campaign.progress import ProgressTracker
from hoi4_harness.campaign.runner import CampaignLog, CampaignSupervisor, load_state, save_state
from hoi4_harness.config import HarnessConfig
from hoi4_harness.types import GameState


class _Saves:
    def __init__(self, save_dir):
        self.save_dir = save_dir
        self.data = {"saves": [{"name": "SPR_1936_01_01_12.hoi4"}]}


def test_difficulty_and_historical_rule(tmp_path):
    (tmp_path / "SPR_1936_01_01_12.hoi4").write_bytes(
        b'HOI4txt\nplayer="SPR"\nideology=democratic\ndate="1936.1.1.12"\ndifficulty="normal"\n')
    sup = CampaignSupervisor(HarnessConfig(country="SPR", dry_run=False), env=None,
                             tracker=ProgressTracker(), log=CampaignLog(None), run_dir=tmp_path)
    sup.saves = _Saves(tmp_path)
    save_state(tmp_path, historical_ai=False)
    lines = sup.rules_brief_lines(GameState(country="SPR"))
    assert lines == ["Game rules: difficulty normal; historical AI focuses OFF (the other countries "
                     "may go off history)"]
    assert load_state(tmp_path)["difficulty"] == "normal"


def test_nothing_known_nothing_said(tmp_path):
    sup = CampaignSupervisor(HarnessConfig(country="SPR", dry_run=False), env=None,
                             tracker=ProgressTracker(), log=CampaignLog(None), run_dir=tmp_path)
    sup.saves = None
    assert sup.rules_brief_lines(GameState(country="SPR")) == []
