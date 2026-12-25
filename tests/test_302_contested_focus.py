"""#302: with campaign_contested_focus, the model under game_ai gets set_national_focus, and the
prompt says what it is for; nothing else of the AI's is handed back."""

from __future__ import annotations

from hoi4_harness.actions import catalog
from hoi4_harness.agent.prompts import CONTESTED_FOCUS, system_for
from hoi4_harness.config import HarnessConfig

ALL = {a.name for a in catalog.ACTIONS}


def _config(**kw) -> HarnessConfig:
    return HarnessConfig(operational_control="game_ai", campaign=True, campaign_control="game_ai", **kw)


def test_302_the_flag_offers_the_focus_and_nothing_else():
    off, on = _config().allowed_actions(ALL), _config(campaign_contested_focus=True).allowed_actions(ALL)
    assert "set_national_focus" not in off
    assert on - off == {"set_national_focus"}


def test_302_only_where_the_adapter_has_it_and_only_in_a_campaign():
    assert "set_national_focus" not in _config(campaign_contested_focus=True).allowed_actions(
        ALL - {"set_national_focus"})
    single = HarnessConfig(operational_control="game_ai", campaign_contested_focus=True)
    assert "set_national_focus" not in single.allowed_actions(ALL)


def test_302_the_prompt_says_it():
    assert CONTESTED_FOCUS in system_for(_config(campaign_contested_focus=True))
    assert CONTESTED_FOCUS not in system_for(_config())
