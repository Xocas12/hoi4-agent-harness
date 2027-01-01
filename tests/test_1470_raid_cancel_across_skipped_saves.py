"""#1470: a raid the game cancels is reported even when the save that first shows it ended is not
one the detectors compare (B3: raid 558 PREPARED on 8.1, ENDED CANCELED in the watch-only save of
8.11, and the detector then compared 8.11 with 8.26, so nothing was said)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import projects_raids as R

TARGET = "province=9764"


def _raid(rid: int, by: str, phase: str, outcome: str = "", victim: str = "",
          typ: str = "thermonuclear_missile_strike", nukes: int = 0, end: str = "") -> str:
    return (f"\t\t\t\t{{\n\t\t\t\t\tid={{ id={rid} type=84 }}\n\t\t\t\t\tphase=\"{phase}\"\n"
            + (f"\t\t\t\t\toutcome=\"{outcome}\"\n" if outcome else "")
            + f"\t\t\t\t\ttype=\"{typ}\"\n\t\t\t\t\ttarget={{ {TARGET} }}\n"
            + f"\t\t\t\t\traid_source={{ type=rocket_site province=11597 tag=\"{by}\" }}\n"
            + (f"\t\t\t\t\tnukes={nukes}\n" if nukes else "")
            + (f"\t\t\t\t\tend_date=\"{end}\"\n" if end else "")
            + (f"\t\t\t\t\tvictim_country=\"{victim}\"\n" if victim else "")
            + "\t\t\t\t}\n")


def _save(date: str, raids: dict[str, list[str]]) -> str:
    body = ""
    for tag, rows in raids.items():
        body += (f"\t\t{{\n\t\t\ttag=\"{tag}\"\n\t\t\tpriority=1\n\t\t\traid_instance={{\n"
                 + "".join(rows) + "\t\t\t}\n\t\t}\n")
    return (f'HOI4txt\ndate="{date}"\nraids={{\n\tcountries={{\n{body}\t}}\n}}\n'
            "countries={\n\tUSA={\n\t\tstability=0.5\n\t}\n}\n")


def _ctx(text: str, tag: str = "USA"):
    return SimpleNamespace(tag=tag, save_text=text)


@pytest.fixture(autouse=True)
def _fresh():
    getattr(R, "_LIVE_SEEN", {}).clear()
    R._RAID_SNAPS.clear()
    getattr(R, "_PAIRS", {}).clear()
    yield
    getattr(R, "_LIVE_SEEN", {}).clear()


LIVE_A = _save("1945.7.18.9", {"USA": [_raid(558, "USA", "PREPARING", nukes=1)]})
LIVE_B = _save("1945.8.1.17", {"USA": [_raid(558, "USA", "PREPARED", nukes=1)]})
# the game cancels it when FRA takes the target; this save is read only to build a watch
ENDED_1 = _save("1945.8.11.5", {"USA": [_raid(558, "USA", "ENDED", "CANCELED", "FRA",
                                              end="1945.8.4.9")]})
ENDED_2 = _save("1945.8.26.4", {"USA": [_raid(558, "USA", "ENDED", "CANCELED", "FRA",
                                              end="1945.8.4.9")]})
ENDED_3 = _save("1945.9.9.1", {"USA": [_raid(558, "USA", "ENDED", "CANCELED", "FRA",
                                             end="1945.8.4.9")]})


def _kinds(alerts) -> list[str]:
    return [a.kind for a in alerts]


def _cancels(prev: str, new: str, tag: str = "USA") -> list:
    return [a for a in R.detect_raids(_ctx(prev, tag), _ctx(new, tag)) if a.kind == "raid_canceled"]


def test_1470_a_cancel_shown_first_in_a_skipped_save_is_reported_on_the_next_comparison():
    assert _kinds(R.detect_raids(_ctx(LIVE_A), _ctx(LIVE_B))) == ["raid_ready"]
    # the 8.11 save is read for a watch only; the next comparison is 8.11 against 8.26
    got = _cancels(ENDED_1, ENDED_2)
    assert len(got) == 1
    assert "raid 558" in got[0].text and "canceled on 1945.8.4.9" in got[0].text


def test_1470_it_is_said_once():
    R.detect_raids(_ctx(LIVE_A), _ctx(LIVE_B))
    assert len(_cancels(ENDED_1, ENDED_2)) == 1
    assert _cancels(ENDED_2, ENDED_3) == []


def test_1470_the_bomb_it_carried_is_back_in_stock():
    R.detect_raids(_ctx(LIVE_A), _ctx(LIVE_B))
    text = _cancels(ENDED_1, ENDED_2)[0].text
    assert "The 1 thermonuclear bomb it carried is back in your stock" in text


def test_1470_a_conventional_raid_says_nothing_about_bombs():
    live = _save("1945.8.1.17", {"USA": [_raid(600, "USA", "PREPARED", typ="facility_strike")]})
    ended = _save("1945.8.26.4", {"USA": [_raid(600, "USA", "ENDED", "CANCELED", "FRA",
                                                typ="facility_strike")]})
    R.detect_raids(_ctx(LIVE_A), _ctx(live))
    text = _cancels(ended, ended.replace("8.26.4", "9.9.1"))[0].text
    assert "bomb" not in text


def test_1470_the_reason_names_the_new_holder_of_the_target():
    R.detect_raids(_ctx(LIVE_A), _ctx(LIVE_B))
    text = _cancels(ENDED_1, ENDED_2)[0].text
    assert "its target is now held by FRA" in text
    assert "changes hands" in text


def test_1470_when_the_holder_was_known_it_says_the_target_passed_from_one_to_the_other():
    live = R.raid_snapshot(LIVE_B, "USA")
    R.raid_alerts({}, live, "USA", "1945.8.1.17", holders={"558": "SPR"})
    ended_1, ended_2 = R.raid_snapshot(ENDED_1, "USA"), R.raid_snapshot(ENDED_2, "USA")
    got = [a for a in R.raid_alerts(ended_1, ended_2, "USA", "1945.8.26.4") if a.kind == "raid_canceled"]
    assert len(got) == 1
    assert "its target passed from SPR to FRA" in got[0].text


def test_1470_an_enemy_raid_cancelled_gives_no_alert():
    live = _save("1945.8.1.17", {"GER": [_raid(700, "GER", "PREPARED", victim="USA")]})
    ended = _save("1945.8.11.5", {"GER": [_raid(700, "GER", "ENDED", "CANCELED", "USA")]})
    R.detect_raids(_ctx(live), _ctx(live.replace("8.1.17", "8.2.1")))
    assert _cancels(ended, ended.replace("8.11.5", "8.26.4")) == []


def test_1470_the_direct_case_still_reports_once():
    R.detect_raids(_ctx(LIVE_A), _ctx(LIVE_B))
    assert len(_cancels(LIVE_B, ENDED_1)) == 1
    assert _cancels(ENDED_1, ENDED_2) == []
