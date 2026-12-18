"""#349 at speed (the rehearsal 3 audit): an op 25 answer aged past RECHECK_HOURS before any
tick judged it, so posture_norway and posture_luxembourg, answered true, never fired and were
asked again; a two-condition rule alternated between its two probes. And war_between could be
asked only of pairs among the first 20 tags alphabetically (AFA..D01), never of the majors."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import live_rules, mb_ops
from hoi4_harness.perception import Perception

ORDER = {"name": "set_ai_posture", "arguments": {"posture": "offensive"}}


def line(day: int, hour: int, evt: bool = False) -> str:
    stamp = f"[12:00:00][1940.4.{day}.{hour}]"
    if evt:     # evt 21 (a country enters a war): many of them in a world war
        return f"{stamp}: LLMB|v5|evt|tag=ITA|other=ENG|kind=21|detail=x"
    return f"{stamp}: LLMB|v5|state|tag=GER|pp=50|stab=60|ws=40"


class Rig:
    def __init__(self, tmp_path):
        self.fired: list[str] = []
        self.probes: list[tuple[str, str]] = []
        self.rules = live_rules.LiveRules("GER", tmp_path, fire=lambda r: self.fired.append(r["id"]),
                                          probe=lambda item, rid: self.probes.append((item, rid)))
        self.perception = Perception(None, "GER")
        self.perception.listeners.append(self.rules.on_batch)

    def lines(self, *lines: str) -> None:
        self.perception.feed(list(lines))


def test_349_an_answer_25_game_hours_old_that_no_tick_judged_still_fires_the_rule(tmp_path):
    rig = Rig(tmp_path)
    rig.rules.add({"id": "posture_norway", "when": {"at_war_with": "NOR"}, "do": [ORDER]})
    rig.lines(line(9, 1))
    rig.rules.tick()
    assert rig.probes == [("at_war_with:NOR", "posture_norway")]
    rig.rules.answer("at_war_with:NOR", 1)          # true, at game hour 1 of the 9th
    rig.lines(line(10, 2), line(10, 2, evt=True))   # the tick held up: 25 game hours, a war evt
    assert rig.rules.tick() == ["posture_norway"]
    assert rig.fired == ["posture_norway"]
    assert len(rig.probes) == 1                     # not asked again


def test_349_a_two_condition_rule_settles_in_two_probes_with_slow_ticks(tmp_path):
    # posture_france_hold: all[at_war_with FRA, not capitulated POL], each answer 25+ game hours
    # older than the tick that judges it, with war evts in between
    rig = Rig(tmp_path)
    rig.rules.add({"id": "posture_france_hold", "when": {"all": [
        {"at_war_with": "FRA"}, {"not": {"capitulated": "POL"}}]}, "do": [ORDER]})
    rig.lines(line(9, 1))
    rig.rules.tick()
    first = rig.probes[-1][0]
    rig.rules.answer(first, 1 if first == "at_war_with:FRA" else 2)
    rig.lines(line(10, 2, evt=True))
    assert rig.rules.tick() == []                   # the other one is asked now
    second = rig.probes[-1][0]
    assert second != first and len(rig.probes) == 2
    rig.rules.answer(second, 1 if second == "at_war_with:FRA" else 2)
    rig.lines(line(11, 4, evt=True))                # the second answer waits 26 hours too
    assert rig.rules.tick() == ["posture_france_hold"]
    assert len(rig.probes) == 2


def test_349_a_false_answer_is_judged_false(tmp_path):
    rig = Rig(tmp_path)
    rig.rules.add({"id": "if_war", "when": {"at_war_with": "NOR"}, "do": [ORDER]})
    rig.rules.add({"id": "if_peace", "when": {"not": {"at_war_with": "NOR"}}, "do": [ORDER]})
    rig.lines(line(9, 1))
    rig.rules.tick()
    assert [i for i, _ in rig.probes] == ["at_war_with:NOR"]    # one probe serves both rules
    rig.rules.answer("at_war_with:NOR", 2)          # ok=2: false
    assert rig.rules.tick() == ["if_peace"]
    assert rig.fired == ["if_peace"]
    assert rig.rules.state["if_war"]["fired"] is False
    assert len(rig.probes) == 1                     # judged, not asked again in the same hour


def test_349_an_answer_waits_only_while_the_other_probe_is_on_its_way(tmp_path):
    # the budget spent: no probe goes out for the other condition, so the first answer is not
    # kept for ever (RECHECK_HOURS ages it out again once a pass has judged with it)
    rig = Rig(tmp_path)
    rig.rules.add({"id": "both", "when": {"all": [{"at_war_with": "FRA"}, {"at_war_with": "NOR"}]},
                   "do": [ORDER]})
    rig.lines(line(9, 1))
    rig.rules.tick()
    first = rig.probes[-1][0]
    rig.rules.answer(first, 1)
    rig.rules.probes_by_day[rig.rules.facts["hour"] // 24] = live_rules.PROBES_PER_DAY
    assert rig.rules.tick() == []
    assert first not in rig.rules.unjudged


# --- war_between: the majors' pairs --------------------------------------------------------------

TAGS = ["AFA", "AFG", "ALB", "ARG", "AST", "AUS", "BEL", "BHU", "BOL", "BRA", "BRM", "BUL", "CAN",
        "CHI", "CHL", "COL", "COS", "CUB", "CZE", "D01", "ENG", "FRA", "GER", "ITA", "JAP", "POL",
        "SOV", "USA", "HUN", "ROM"]


def fake_index():
    return SimpleNamespace(tags=TAGS, technologies={}, states={})


def test_349_war_between_pairs_put_the_model_the_person_and_the_majors_first():
    tables, _ = mb_ops.live_tables(fake_index(), "GER", target_tags=TAGS, first=["POL"])
    items = set(tables.extra["cond.items"])
    for pair in ("POL|SOV", "ENG|ITA", "FRA|GER", "GER|POL", "JAP|SOV", "ENG|USA"):
        assert f"war_between:{pair}" in items, pair
    assert "war_between:AFA|AFG" not in items       # not the alphabet's first 20 tags
    pairs = [i for i in items if i.startswith("war_between:")]
    n = live_rules.PAIR_TAGS
    assert len(pairs) == n * (n - 1) // 2           # the table's size is unchanged
    rule = {"id": "r", "when": {"war_between": ["SOV", "POL"]}, "do": [ORDER]}
    assert live_rules.refusal(rule, items) is None


def test_349_without_a_person_the_pairs_still_take_the_majors_first():
    items = set(live_rules.cond_items(fake_index(), "GER", sorted(TAGS)))
    for pair in ("ENG|ITA", "FRA|GER", "GER|POL", "JAP|USA"):
        assert f"war_between:{pair}" in items, pair


# --- review of #385: the judge thread passes in the probe's own hour; holds do not renew ------------


def test_349_a_same_hour_judge_pass_keeps_the_first_answer_for_the_second_probe(tmp_path):
    # the judge thread runs tick() as soon as an answer lands, usually in the game hour of the
    # probe, when the rule cannot send its next probe yet; an evt line then comes before it can
    rig = Rig(tmp_path)
    rig.rules.add({"id": "posture_france_hold", "when": {"all": [
        {"at_war_with": "FRA"}, {"not": {"capitulated": "POL"}}]}, "do": [ORDER]})
    hour = 1
    rig.lines(line(9, hour))
    rig.rules.tick()
    for _ in range(12):
        item = rig.probes[-1][0]
        rig.rules.answer(item, 1 if item == "at_war_with:FRA" else 2)
        if rig.rules.tick():                        # the judge thread, same game hour
            break
        rig.lines(line(9, hour + 1, evt=True))      # a war evt
        hour += 2
        rig.lines(line(9, hour))
        if rig.rules.tick():                        # the responder's tick
            break
    assert rig.fired == ["posture_france_hold"]
    assert sorted(i for i, _ in rig.probes) == ["at_war_with:FRA", "capitulated:POL"]


def test_349_a_held_answer_is_not_renewed_by_re_asking_the_other_condition(tmp_path):
    # FRA answered true; every NOR probe comes back ok=0 for days, with war evts between: when
    # NOR is finally answered, the rule must not fire on the days-old FRA answer
    rig = Rig(tmp_path)
    rig.rules.add({"id": "both", "when": {"all": [{"at_war_with": "FRA"}, {"at_war_with": "NOR"}]},
                   "do": [ORDER]})
    rig.lines(line(1, 1))
    rig.rules.tick()
    assert rig.probes[-1][0] == "at_war_with:FRA"
    rig.rules.answer("at_war_with:FRA", 1)
    rig.lines(line(1, 2))
    rig.rules.tick()
    assert rig.probes[-1][0] == "at_war_with:NOR"
    for day in range(1, 11):
        for hour in range(3, 24, 6):
            if rig.probes[-1][0] == "at_war_with:NOR" and "at_war_with:NOR" in rig.rules.asked:
                rig.rules.answer("at_war_with:NOR", 0)      # the game did not know
            rig.lines(line(day, hour, evt=True), line(day, hour + 1))
            rig.rules.tick()
    fra = [i for i, _ in rig.probes if i == "at_war_with:FRA"]
    assert len(fra) > 1                             # FRA went stale and was asked again
    if "at_war_with:FRA" in rig.rules.asked:
        rig.rules.answer("at_war_with:FRA", 2)      # no longer at war with France
    rig.rules.answer("at_war_with:NOR", 1)
    rig.lines(line(11, 1))
    rig.rules.tick()
    assert rig.fired == []
