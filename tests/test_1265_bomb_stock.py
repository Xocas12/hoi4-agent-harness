"""#1265, corrected by #1332: the save's ``nukes.amount`` is 1000 x bombs + production progress,
so floor(amount / 1000) is the stock, cross-checked with the game's own count (num_of_nukes, kept
by the bridge as ``llmb_nukes``; the lower wins). USA on 1943-08-01 had amount=1018.78664: one bomb
and 18.8 toward the next (#1265 had read it as progress and no bomb; USA planned nuclear raid 529
with it later that year)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import projects_raids, raid_plan
from hoi4_harness import savescan as S

V1B = Path("C:/dev/hoi4-rehearse/start-saves/v1b/V1B_1943-08-02.hoi4")


def _save(date: str, amount: str, llmb: str | None = None, tag: str = "USA") -> str:
    var = f"\t\tvariables={{\n\t\t\tllmb_nukes={llmb}\n\t\t}}\n" if llmb is not None else ""
    return (f'HOI4txt\ndate="{date}"\ncountries={{\n\t{tag}={{\n\t\tnukes={{\n\t\t\t{{\n'
            f"\t\t\t\tamount={amount}\n\t\t\t\tnukes_ready=0\n\t\t\t}}\n\t\t\t{{\n"
            f"\t\t\t\tamount=0\n\t\t\t\tnukes_ready=0\n\t\t\t}}\n\t\t}}\n{var}\t}}\n}}\n")


BEFORE = _save("1943.8.1.2", "1018.78664")
AFTER = _save("1943.8.4.16", "1025.83163")


def _ctx(text):
    return SimpleNamespace(tag="USA", save_text=text)


def test_1265_the_amount_holds_whole_bombs_and_progress():
    scan = S.SaveScan(BEFORE)
    # #1448: the second block (amount 0) is the thermonuclear count
    assert raid_plan.bomb_counts(scan, "USA") == {"nuclear_bomb": 1, "thermonuclear_bomb": 0}
    assert raid_plan.bomb_progress(scan, "USA")["nuclear_bomb"] == pytest.approx(18.78664)
    assert projects_raids.bomb_stock(BEFORE, "USA")["nuclear_bomb"] == 1


def test_1265_rising_progress_raises_no_bomb_alert():
    assert projects_raids.detect_bombs(_ctx(BEFORE), _ctx(AFTER)) == []
    assert projects_raids.detect_bombs(_ctx(_save("1943.8.1.2", "18.78664", "0")),
                                       _ctx(_save("1943.8.4.16", "25.83163", "0"))) == []


def test_1265_the_games_count_is_the_stock_and_its_rise_alerts():
    got = projects_raids.detect_bombs(_ctx(_save("1945.1.1.2", "999", "0")),
                                      _ctx(_save("1945.1.2.2", "1003", "1")))
    assert [a.kind for a in got] == ["bomb_ready"]
    assert "you now hold 1 nuclear bomb (was 0)" in got[0].text


TYPES = {"nuclear_strike": {"launchable": "has_war_with = FROM", "nukes": 1}}
RAID = """raids={
	countries={
		{
			tag="USA"
			raid_instance={
				{
					id={ id=900 type=84 }
					phase="PREPARED"
					type="nuclear_strike"
					target={
						province=13070
					}
				}
			}
		}
	}
}
"""
INDEX = SimpleNamespace(states={"126": SimpleNamespace(provinces=["13070"])})


def _world(text):
    scan = S.SaveScan(text)
    w = raid_plan.World("USA", enemies={"GER"}, nukes=raid_plan.bomb_counts(scan, "USA"),
                        states={126: ("GER", "GER")}, prov_ctl={})
    w.raids = raid_plan.raids_of(S.SaveScan(RAID))
    return w


@pytest.mark.parametrize("amount,llmb", [("18.78664", None), ("18.78664", "0"), ("1018.78664", "0")])
def test_1265_a_nuclear_launch_with_no_bomb_is_refused(amount, llmb):
    w = _world(_save("1943.8.1.2", amount, llmb))
    with pytest.raises(raid_plan.Refused, match="you have 0 in stock"):
        raid_plan.launch({"raid": 900}, w, TYPES, INDEX)
    assert raid_plan.launch({"raid": 900}, _world(_save("1945.1.2.2", "1003", "1")), TYPES,
                            INDEX).id == 900


def test_1265_thermonuclear_has_no_confirmed_count_and_fails_closed():
    assert raid_plan.bomb_short(None, 1, "thermonuclear_bomb").startswith(
        "it drops a thermonuclear bomb and the harness has no confirmed count")
    assert raid_plan.bomb_short(2, 1, "nuclear_bomb") is None


def test_1265_the_nukes_view_shows_bombs_and_progress_apart():
    view = projects_raids.nukes(S.SaveScan(_save("1943.8.1.2", "1018.78664", "0")), None, "USA")
    row = view["bombs"]["nuclear_bomb"]
    assert row["bombs"] == 0                      # the lower of 1 (the amount) and 0 (llmb_nukes)
    assert row["production_progress"] == "18.8 of 1000 toward the next bomb (2%)"
    assert "over 1000" in view["bombs_note"]


def test_1265_the_scale_comes_from_the_defines(tmp_path):
    d = tmp_path / "common" / "defines"
    d.mkdir(parents=True)
    (d / "00_defines.lua").write_text("NUCLEAR_BOMB_PRODUCTION_SCALE = 1000.0,\n"
                                      "THERMONUCLEAR_BOMB_PRODUCTION_SCALE = 3000.0,\n")
    index = SimpleNamespace(playset=SimpleNamespace(
        layered=lambda folder: sorted((tmp_path / folder).glob("*"))))
    got = projects_raids.progress_scales(index)
    assert got == {"nuclear_bomb": 1000.0, "thermonuclear_bomb": 3000.0}


@pytest.mark.skipif(not V1B.exists(), reason="needs the rig's V1-B save (read only)")
def test_1265_the_real_v1b_save_has_one_bomb_and_progress():
    text = V1B.read_text(encoding="utf-8", errors="replace")
    w = raid_plan.world(text, "USA")
    assert w.nukes["nuclear_bomb"] == 1 and w.bomb_progress["nuclear_bomb"] < 1000
    assert raid_plan.bomb_short(w.nukes["nuclear_bomb"], 1, "nuclear_bomb") is None
