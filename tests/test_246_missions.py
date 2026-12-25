"""#246 item 27: a mission about to time out wakes the model (once), and running missions are in
the brief with the days left counted from the game's date, not the save's."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import missions as MI
from hoi4_harness.campaign.progress import ProgressTracker
from hoi4_harness.campaign.runner import CampaignLog, CampaignSupervisor
from hoi4_harness.config import HarnessConfig
from hoi4_harness.types import GameState
from hoi4_harness.world_full import read_decisions

BLOCK = {"decision_status": {"active_timed_decision": [
    {"decision": "GER_mefo_bills_mission", "days": "96", "state": "active"},
    {"decision": "SOV_the_stalin_constitution_mission", "days": "0", "state": "re_enable_cooldown"},
    {"decision": "GER_some_timed_decision", "days": "5", "state": "active"},
]}}


def test_running_keeps_active_missions_and_ages_them_by_the_save():
    decisions = read_decisions(BLOCK)
    assert MI.running(decisions, "1937-03-01", "1937-03-11") == [("GER_mefo_bills_mission", 86)]


def test_alerts_once_per_mission_under_the_warning():
    seen: set[str] = set()
    assert MI.alerts([("GER_mefo_bills_mission", 30)], "1937-01-01", seen) == []
    first = MI.alerts([("GER_mefo_bills_mission", 12)], "1937-01-19", seen)
    assert len(first) == 1 and first[0].severity == "critical" and "12 days" in first[0].text
    assert MI.alerts([("GER_mefo_bills_mission", 5)], "1937-01-26", seen) == []


def test_brief_line():
    assert MI.brief_lines([]) == []
    line = MI.brief_lines([("GER_mefo_bills_mission", 9), ("X_mission", -2)])[0]
    assert "GER_mefo_bills_mission 9 days left" in line and "X_mission EXPIRED" in line


def _sup(tmp_path, decisions, save_date):
    full = SimpleNamespace(countries={"GER": SimpleNamespace(decisions=decisions)})
    world = SimpleNamespace(world=SimpleNamespace(full=full, date=save_date))
    reader = SimpleNamespace(country="GER", _pending=[])
    env = SimpleNamespace(world=world, adapter=SimpleNamespace(reader=reader))
    sup = CampaignSupervisor(HarnessConfig(country="GER", dry_run=False), env=env,
                             tracker=ProgressTracker(), log=CampaignLog(None), run_dir=tmp_path)
    return sup, reader


def test_the_runner_queues_one_critical_event_and_the_brief_line(tmp_path):
    sup, reader = _sup(tmp_path, read_decisions(BLOCK), "1937-03-01")
    state = GameState(country="GER", date="1937-05-25")       # 96 - 85 = 11 days left
    sup._mission_alerts(state)
    assert [e.kind for e in state.events] == ["mission_expiring"]
    assert reader._pending == state.events                     # the brief's re-read shows it
    again = GameState(country="GER", date="1937-05-26")
    sup._mission_alerts(again)
    assert again.events == []
    assert "10 days left" in sup.mission_brief_lines(again)[0]


def test_a_mission_a_focus_ends_names_the_focus_and_warns_early():
    from hoi4_harness import missions as MI

    text = """
    SPR_anarchist_uprising_mission = {
        available = { hidden_trigger = { always = no } }
        days_mission_timeout = 246
        cancel_if_not_visible = yes
        visible = { tag = SPD NOT = { has_completed_focus = SPR_crush_the_revolution } }
    }
    OTHER_mission = {
        available = { has_completed_focus = OTHER_reform }
        cancel_trigger = { has_completed_focus = OTHER_give_up }
    }
    PLAIN_mission = { available = { always = no } days_mission_timeout = 14
                      visible = { NOT = { has_completed_focus = X } } }
    LONG_mission = { available = { always = no } days_mission_timeout = 180 }
    """
    ends = MI.escapes_from_text(text, {"SPR_anarchist_uprising_mission", "OTHER_mission", "PLAIN_mission",
                                       "LONG_mission"})
    # PLAIN is short, not cancelled when hidden and cannot be met: nothing ends it. LONG (MEFO-like)
    # is left out, so it keeps the ordinary warning
    assert ends == {"SPR_anarchist_uprising_mission": ["SPR_crush_the_revolution"],
                    "OTHER_mission": ["OTHER_reform", "OTHER_give_up"], "PLAIN_mission": []}
    running = [("SPR_anarchist_uprising_mission", 90), ("PLAIN_mission", 90)]
    line = MI.brief_lines(running, ends)[0]
    assert "completing focus SPR_crush_the_revolution ends it" in line
    assert "PLAIN_mission 90 days left (nothing you do ends it)" in line
    seen: set[str] = set()
    got = MI.alerts(running, "1937-01-01", seen, ends)
    assert [e.text.split()[1] for e in got] == ["SPR_anarchist_uprising_mission"]
    # a mission nothing ends never wakes the model; one the files do not describe still does at 14
    assert MI.alerts([("PLAIN_mission", 3)], "1937-01-01", set(), ends) == []
    assert len(MI.alerts([("UNKNOWN_mission", 3)], "1937-01-01", set(), ends)) == 1
    assert "put it first in the focus tree" in got[0].text


def test_the_brief_says_what_the_ending_focus_does():
    # live 12-15 round 1: the brief said SPR_crush_the_revolution "ends" the anarchist mission; the
    # focus's own tooltip says it starts the civil war the mission's failure would start
    from hoi4_harness import missions as MI

    focus_file = """
    focus_tree = { id = spain
        focus = {
            id = SPR_crush_the_revolution
            prerequisite = { focus = SPR_reaffirm_the_popular_front_strategy }
            completion_reward = {
                custom_effect_tooltip = remove_political_advisor
                add_timed_idea = { idea = SPR_crush_the_revolution days = 60 }
                custom_effect_tooltip = SPR_crush_the_revolution_tt
            }
        }
        focus = { id = SPR_other completion_reward = { custom_effect_tooltip = other_tt } }
    }"""
    loc = {"SPR_crush_the_revolution_tt": "§RThe Non-Aligned supporters will start a civil war!§!\\n",
           "remove_political_advisor": "Remove as Political Advisor:", "other_tt": "Other."}
    says = MI.focus_says_from_text(focus_file, loc, {"SPR_crush_the_revolution"})
    assert says == {"SPR_crush_the_revolution": "The Non-Aligned supporters will start a civil war!"}
    ends = {"SPR_anarchist_uprising_mission": ["SPR_crush_the_revolution"]}
    line = MI.brief_lines([("SPR_anarchist_uprising_mission", 95)], ends, says)[0]
    assert 'SPR_crush_the_revolution says: "The Non-Aligned supporters will start a civil war!"' in line
    alert = MI.alerts([("SPR_anarchist_uprising_mission", 95)], "1937-01-31", set(), ends, says)[0]
    assert "Decide when to take it" in alert.text and "put it first" not in alert.text
    plain = MI.alerts([("SPR_anarchist_uprising_mission", 95)], "1937-01-31", set(), ends)[0]
    assert "put it first in the focus tree now" in plain.text
