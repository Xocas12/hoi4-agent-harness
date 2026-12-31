"""#1332: the save's nukes amount is 1000 x bombs + progress. Built from V1-B option B's real
values for USA (livechecks/NB and P): cancelling raid 545 added exactly 1000 (B2 270.44819 ->
B3 1270.44819) and planning raid 549 took exactly 1000 (B5 1284.53820 -> P_1 303.32488 after 4
daily ticks of 4.69667). B5 is the double count: raid 549 already carries nukes=1 while the
amount still holds that bomb."""

from __future__ import annotations

import logging

import pytest

from hoi4_harness import projects_raids, raid_plan
from hoi4_harness import savescan as S


@pytest.fixture(autouse=True)
def _fresh():
    getattr(raid_plan, "_BOMB_SEEN", {}).clear()


def _save(amount: str, llmb: str | None, raids: list[tuple[int, str, int]] = (),
          thermo: str = "0", date: str = "1944.8.6.10") -> str:
    var = f"\t\tvariables={{\n\t\t\tllmb_nukes={llmb}\n\t\t}}\n" if llmb is not None else ""
    rows = "".join(f"\t\t\t\t{{\n\t\t\t\t\tid={{ id={rid} type=84 }}\n\t\t\t\t\tphase=\"{phase}\"\n"
                   "\t\t\t\t\ttype=\"nuclear_strike\"\n\t\t\t\t\ttarget={\n\t\t\t\t\t\tprovince=819\n"
                   f"\t\t\t\t\t}}\n" + (f"\t\t\t\t\tnukes={bombs}\n" if bombs else "") + "\t\t\t\t}\n"
                   for rid, phase, bombs in raids)
    return (f'HOI4txt\ndate="{date}"\ncountries={{\n\tUSA={{\n\t\tnukes={{\n\t\t\t{{\n'
            f"\t\t\t\tamount={amount}\n\t\t\t\tnukes_ready=0\n\t\t\t}}\n\t\t\t{{\n"
            f"\t\t\t\tamount={thermo}\n\t\t\t\tnukes_ready=0\n\t\t\t}}\n\t\t}}\n{var}\t}}\n}}\n"
            'raids={\n\tcountries={\n\t\t{\n\t\t\ttag="USA"\n\t\t\tpriority=1\n'
            f"\t\t\traid_instance={{\n{rows}\t\t\t}}\n\t\t}}\n\t}}\n}}\n")


def _free(text: str) -> int | None:
    return raid_plan.bomb_counts(S.SaveScan(text), "USA")["nuclear_bomb"]


@pytest.mark.parametrize("name,amount,llmb,raids,free", [
    ("B2", "270.44819", "0", [(545, "PREPARED", 1)], 0),
    ("B4 (545 cancelled, its bomb back)", "1284.5382", "1", [(545, "ENDED", 1)], 1),
    ("B5 (549 planned, bomb on it and in the amount)", "1284.5382", "1",
     [(545, "ENDED", 1), (549, "ASSEMBLING", 1)], 0),
    ("P_1 (the amount has given it up)", "303.32488", "0", [(549, "ASSEMBLING", 1)], 0),
    ("no bridge count", "2303.1", None, [], 2),
])
def test_1332_free_bombs_from_the_amount_less_bombs_on_live_raids(name, amount, llmb, raids, free):
    assert _free(_save(amount, llmb, raids)) == free, name


def test_1332_the_b5_double_count_cannot_plan_a_second_strike():
    text = _save("1284.5382", "1", [(549, "ASSEMBLING", 1)])
    assert raid_plan.bomb_short(_free(text), 1, "nuclear_bomb") == \
        "it drops a nuclear bomb and you have 0 in stock"


def test_1332_a_mismatch_with_num_of_nukes_is_logged_and_the_lower_used(caplog):
    with caplog.at_level(logging.WARNING, logger="hoi4_harness.raid_plan"):
        assert _free(_save("1270.44819", "0")) == 0       # B3: the bridge's count lags a refresh
    assert "nukes amount says 1, num_of_nukes (llmb_nukes) 0; using the lower" in caplog.text
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="hoi4_harness.raid_plan"):
        assert _free(_save("3010", "5")) == 3
    assert "says 3" in caplog.text


def test_1332_progress_is_the_part_below_a_whole_bomb():
    scan = S.SaveScan(_save("1284.5382", "1"))
    assert raid_plan.bomb_progress(scan, "USA")["nuclear_bomb"] == pytest.approx(284.5382)
    row = projects_raids.nukes(scan, None, "USA")["bombs"]["nuclear_bomb"]
    assert row["production_progress"] == "284.5 of 1000 toward the next bomb (28%)"


def test_1332_thermonuclear_stays_unconfirmed_but_its_inferred_value_is_shown():
    scan = S.SaveScan(_save("0", "0", thermo="2004.5"))
    assert raid_plan.bomb_counts(scan, "USA")["thermonuclear_bomb"] is None
    row = projects_raids.nukes(scan, None, "USA")["bombs"]["thermonuclear_bomb"]
    assert row["inferred_bombs"] == 2
    assert "never observed" in row["inferred_note"]
    assert "never held a bomb" in row["bombs"]


def test_1332_the_view_says_a_cancel_returns_the_bomb():
    view = projects_raids.nukes(S.SaveScan(_save("1284.5382", "1", [(549, "ASSEMBLING", 1)])),
                                None, "USA")
    assert "Cancelling a nuclear raid that carries a bomb puts it back" in view["bombs_note"]
    assert view["bombs"]["nuclear_bomb"]["bombs_on_your_raids"] == 1


def test_1332_the_nukes_view_says_reactors_make_bombs_and_how_to_build_one():
    how = projects_raids.nukes(S.SaveScan(_save("12.5", "0")), None, "USA")["how"]
    assert "1000 x nuclear_production / NUCLEAR_BOMB_PRODUCTION_SCALE" in how
    assert "nuclear reactors are what make bombs" in how
    # #1356: the order that works while the game runs, not construction_level_target (next launch)
    assert "queue_construction" in how and "sp_nuclear_reactor" in how
    assert "construction_level_target" not in how


def test_1332_with_two_bombs_a_raids_bomb_is_taken_off_only_until_the_amount_drops():
    before = _save("2104.2", "2", date="1945.2.1.10")
    during = _save("2104.2", "2", [(600, "ASSEMBLING", 1)], date="1945.2.1.14")   # B5 window
    after = _save("1108.9", "1", [(600, "ASSEMBLING", 1)], date="1945.2.2.3")     # the tick took it
    later = _save("1113.6", "1", [(600, "PREPARING", 1)], date="1945.2.3.3")
    assert [_free(t) for t in (before, during, after, later)] == [2, 1, 1, 1]


def test_1332_a_raid_first_seen_already_carrying_a_bomb_costs_one_day_only():
    first = _save("1108.9", "1", [(600, "PREPARING", 1)], date="1945.2.2.3")
    assert _free(first) == 0                         # ambiguous: the lower count, today
    assert _free(_save("1113.6", "1", [(600, "PREPARING", 1)], date="1945.2.3.3")) == 1


def test_1332_a_stock_the_harness_cannot_read_is_a_refusal():
    text = 'HOI4txt\ndate="1945.2.1.10"\ncountries={\n\tUSA={\n\t}\n}\n'
    assert raid_plan.bomb_counts(S.SaveScan(text), "USA")["nuclear_bomb"] is None
    why = raid_plan.bomb_short(None, 1, "nuclear_bomb")
    assert why.startswith("it drops a nuclear bomb and the harness cannot read your stock")
    assert "refuses rather than guess" in why


def test_1332_only_the_rig_flag_counts_thermonuclear_bombs(monkeypatch):
    text = _save("0", "0", thermo="1004.2")
    monkeypatch.delenv(raid_plan.INFERRED_THERMO_ENV, raising=False)
    assert raid_plan.bomb_counts(S.SaveScan(text), "USA")["thermonuclear_bomb"] is None
    monkeypatch.setenv(raid_plan.INFERRED_THERMO_ENV, "1")
    assert raid_plan.bomb_counts(S.SaveScan(text), "USA")["thermonuclear_bomb"] == 1


# NB2 (livechecks/NB2, USA): C1 549 cancelled, its bomb back; C2 raid 550 planned with NO nukes
# field while the amount still holds the bomb; C3 550 carries nukes=1 and the amount is down by
# exactly 1000 (1397.25828 + 4 ticks of 4.69667 - 1000 = 416.04496).
@pytest.mark.parametrize("name,date,amount,raids,free,awaiting", [
    ("C1", "1944.8.29.1", "1392.56161", [(549, "ENDED", 0)], 1, []),
    ("C2", "1944.8.30.20", "1397.25828", [(550, "ASSEMBLING", 0)], 0, [550]),
    ("C3", "1944.9.3.1", "416.04496", [(550, "PREPARING", 1)], 0, []),
])
def test_1332_a_nuclear_raid_with_no_bomb_yet_claims_one(name, date, amount, raids, free,
                                                         awaiting):
    scan = S.SaveScan(_save(amount, None, raids, date=date))
    assert raid_plan.bomb_counts(scan, "USA")["nuclear_bomb"] == free, name
    assert raid_plan.bomb_claims(scan, "USA")["nuclear_bomb"]["awaiting"] == awaiting, name


def test_1332_c2_cannot_plan_a_second_strike_on_the_claimed_bomb():
    text = _save("1397.25828", None, [(550, "ASSEMBLING", 0)], date="1944.8.30.20")
    assert raid_plan.bomb_short(_free(text), 1, "nuclear_bomb") == \
        "it drops a nuclear bomb and you have 0 in stock"


def test_1332_a_raid_the_stock_cannot_cover_is_shown_in_the_view():
    # two planned strikes, one bomb in the amount: 551 has nothing left for it
    scan = S.SaveScan(_save("1397.25828", None, [(550, "ASSEMBLING", 0), (551, "ASSEMBLING", 0)],
                            date="1944.8.30.20"))
    assert raid_plan.bomb_claims(scan, "USA")["nuclear_bomb"] == {"awaiting": [550, 551],
                                                                  "uncovered": [551]}
    row = projects_raids.nukes(scan, None, "USA")["bombs"]["nuclear_bomb"]
    assert row["bombs"] == 0 and row["raids_awaiting_a_bomb"] == [550, 551]
    assert row["raids_without_a_bomb"] == [551] and "cancel_raid" in row["without_note"]


def test_1332_a_missile_strike_stays_off_until_seen_live():
    w = raid_plan.World("USA", command_power=99.0, nukes={"nuclear_bomb": 3})
    types = {"nuclear_missile_strike": {"command_power": 5, "nukes": 1, "starts": ["rocket_site"]},
             "nuclear_missile_strike_submarine": {"nukes": 1, "starts": ["submarine"]}}
    for rtype in types:
        with pytest.raises(raid_plan.Refused, match="has not been seen in a running game"):
            raid_plan.plan({"type": rtype}, w, types, None, {}, lambda t: 1)
