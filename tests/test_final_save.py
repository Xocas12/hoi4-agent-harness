"""At the end date the campaign takes one more save, so the benchmark scores the day the run
ended. Live 11-29 the AI arm ended on 1937-06-04 and was scored on its 1937-05-10 monthly save."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness.campaign.progress import ProgressTracker
from hoi4_harness.campaign.runner import CampaignLog, CampaignSupervisor
from hoi4_harness.campaign.saves import SaveTracker
from hoi4_harness.config import HarnessConfig


class _Console:
    def __init__(self, save_dir, name):
        self.save_dir, self.name, self.sent = save_dir, name, []

    def send_lines(self, lines):
        self.sent.extend(lines)
        if self.name:
            (self.save_dir / self.name).write_bytes(b"HOI4txt")


def _sup(tmp_path, name):
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "SPR_1937_05_10_19.hoi4").write_bytes(b"old")
    console = _Console(saves, name)
    env = SimpleNamespace(adapter=SimpleNamespace(
        writer=SimpleNamespace(router=SimpleNamespace(console=console))))
    config = HarnessConfig(country="SPR", dry_run=False, save_dir=str(saves))
    sup = CampaignSupervisor(config, env=env, tracker=ProgressTracker(), log=CampaignLog(None),
                             run_dir=tmp_path, watchdog=None)
    sup.saves = SaveTracker(tmp_path, saves, 12)
    sup.sleep = lambda _s: None
    sup.last_save = "1937-05-10"
    return sup, console


def test_the_end_date_save_is_taken_and_claimed(tmp_path):
    sup, console = _sup(tmp_path, "SPR_1937_06_04_02.hoi4")
    assert sup.final_save("1937-06-04") is True
    assert console.sent == ["savegame"]
    assert sup.saves.data["saves"][-1]["name"] == "SPR_1937_06_04_02.hoi4"
    assert sup.last_save == "1937-06-04"


def test_a_save_that_never_lands_is_said_not_claimed(tmp_path):
    sup, console = _sup(tmp_path, None)
    assert sup.final_save("1937-06-04", wait=6) is False
    assert console.sent == ["savegame"]
    assert sup.saves.data["saves"] == []


def test_a_monthly_save_still_being_written_is_claimed_first(tmp_path):
    """Otherwise the new request replaces its pending record and the file is never pruned."""
    sup, console = _sup(tmp_path, "SPR_1937_06_04_02.hoi4")
    sup.saves.before_send("1937-06-01")
    late = tmp_path / "saves" / "SPR_1937_06_01_02.hoi4"
    sup.sleep = lambda _s: late.write_bytes(b"monthly")
    assert sup.final_save("1937-06-04") is True
    assert [s["name"] for s in sup.saves.data["saves"]] == ["SPR_1937_06_01_02.hoi4",
                                                            "SPR_1937_06_04_02.hoi4"]


def test_no_final_save_when_the_run_takes_no_saves(tmp_path):
    sup, console = _sup(tmp_path, "X.hoi4")
    sup.config.campaign_save_months = 0
    assert sup.final_save("1937-06-04") is False
    assert console.sent == []


def test_no_second_save_on_the_day_of_the_last_one(tmp_path):
    sup, console = _sup(tmp_path, "X.hoi4")
    assert sup.final_save("1937-05-10") is False
    assert console.sent == []
