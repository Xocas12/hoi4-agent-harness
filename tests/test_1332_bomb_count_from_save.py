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


def _save(amount: str, llmb: str | None, raids: list[tuple[int, str, int]] = (),
          thermo: str = "0") -> str:
    var = f"\t\tvariables={{\n\t\t\tllmb_nukes={llmb}\n\t\t}}\n" if llmb is not None else ""
    rows = "".join(f"\t\t\t\t{{\n\t\t\t\t\tid={{ id={rid} type=84 }}\n\t\t\t\t\tphase=\"{phase}\"\n"
                   "\t\t\t\t\ttype=\"nuclear_strike\"\n\t\t\t\t\ttarget={\n\t\t\t\t\t\tprovince=819\n"
                   f"\t\t\t\t\t}}\n" + (f"\t\t\t\t\tnukes={bombs}\n" if bombs else "") + "\t\t\t\t}\n"
                   for rid, phase, bombs in raids)
    return ('HOI4txt\ndate="1944.8.6.10"\ncountries={\n\tUSA={\n\t\tnukes={\n\t\t\t{\n'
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
    assert "construction_level_target" in how and "sp_nuclear_reactor" in how
