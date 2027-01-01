"""#855: the raid icons of the alert strip (raid_detected, got_raided, raid_completed) wake the LLM
when a new one appears in a save: a raid detected against it, a raid that hit it (the raider named
only when detected), its own raid ended."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import alerts, hooks, projects_raids
from hoi4_harness.alerts import WAKE

DOCK = "building={ template=naval_facility location=13070 }"


def _raid(rid: int, by: str, victim: str, phase: str, outcome: str = "", detected: bool = False,
          typ: str = "facility_strike", where: str = DOCK) -> str:
    return (f"\t\t\t\t{{\n\t\t\t\t\tid={{ id={rid} type=84 }}\n\t\t\t\t\tphase=\"{phase}\"\n"
            + (f"\t\t\t\t\toutcome=\"{outcome}\"\n" if outcome else "")
            + f"\t\t\t\t\ttype=\"{typ}\"\n\t\t\t\t\ttarget={{ {where} }}\n"
            + f"\t\t\t\t\traid_source={{ type=air_base province=6570 tag=\"{by}\" }}\n"
            + ("\t\t\t\t\tdetected=yes\n" if detected else "")
            + f"\t\t\t\t\tvictim_country=\"{victim}\"\n\t\t\t\t}}\n")


def _save(date: str, raids: dict[str, list[str]]) -> str:
    body = ""
    for tag, rows in raids.items():
        body += (f"\t\t{{\n\t\t\ttag=\"{tag}\"\n\t\t\tpriority=1\n\t\t\traid_instance={{\n"
                 + "".join(rows) + "\t\t\t}\n\t\t}\n")
    return (f'HOI4txt\ndate="{date}"\nraids={{\n\tcountries={{\n{body}\t}}\n}}\n'
            "countries={\n\tENG={\n\t\tstability=0.5\n\t}\n}\n")


@pytest.fixture(autouse=True)
def _fresh():
    projects_raids.forget_raids()
    yield
    projects_raids.forget_raids()


def _ctx(text: str, tag: str = "ENG"):
    return SimpleNamespace(tag=tag, save_text=text)


BEFORE = _save("1940.6.1.12", {
    "GER": [_raid(1, "GER", "ENG", "PREPARING", detected=True),           # already known
            _raid(2, "GER", "ENG", "PREPARING"),                           # not detected yet
            _raid(3, "GER", "ENG", "PREPARING"),
            _raid(4, "GER", "ENG", "PREPARING", detected=True)],
    "ENG": [_raid(5, "ENG", "ITA", "PREPARING", detected=True),
            _raid(6, "ENG", "ITA", "ENDED", "SUCCESS", True)],              # ended before: old news
    "SOV": [_raid(7, "SOV", "ROM", "PREPARING")]})
AFTER = _save("1940.7.1.12", {
    "GER": [_raid(1, "GER", "ENG", "PREPARING", detected=True),
            _raid(2, "GER", "ENG", "PREPARING", detected=True),            # newly detected
            _raid(3, "GER", "ENG", "ENDED", "LIMITED_SUCCESS"),            # hit us, never detected
            _raid(4, "GER", "ENG", "ENDED", "CANCELED", True),             # called off
            _raid(8, "GER", "ENG", "ENDED", "CRITICAL_SUCCESS", True, "oilfield_raid",
                  "state=126")],                                           # planned and done between
    "ENG": [_raid(5, "ENG", "ITA", "ENDED", "FAILURE", True),              # ours, ended
            _raid(6, "ENG", "ITA", "ENDED", "SUCCESS", True)],
    "SOV": [_raid(7, "SOV", "ROM", "ENDED", "SUCCESS", True)]})             # not ours


def test_855_new_raids_against_us_and_ours_ended_wake_with_what_a_player_is_shown():
    got = projects_raids.detect_raids(_ctx(BEFORE), _ctx(AFTER))
    assert all(a.severity == WAKE and a.tag == "ENG" and a.game_date == "1940-07-01" for a in got)
    assert sorted((a.kind, a.text) for a in got) == [
        ("got_raided", "enemy raid executed: GER's oilfield_raid raid hit state 126, ending in "
                       "critical success (raids view)"),
        ("got_raided", "enemy raid executed: an enemy facility_strike raid hit naval_facility at "
                       "province 13070, ending in limited success (raids view)"),
        ("raid_completed", "your facility_strike raid on naval_facility at province 13070 ended in "
                           "failure (raids view)"),
        ("raid_detected", "incoming raid detected: GER's facility_strike raid 2 on naval_facility "
                          "at province 13070 is being prepared. Anti-air in the target's state and "
                          "fighters on interception or air superiority over its region raise the "
                          "chance to repel it (raids view)"),
    ]
    texts = " | ".join(a.text for a in got)
    assert "SOV" not in texts and "ROM" not in texts            # another country's raid
    assert "CANCELED" not in texts and "canceled" not in texts  # a raid called off is no alert


def test_855_the_undetected_raider_is_never_named():
    got = projects_raids.detect_raids(_ctx(BEFORE), _ctx(AFTER))
    hit = [a for a in got if a.kind == "got_raided" and "limited success" in a.text]
    assert len(hit) == 1 and "GER" not in hit[0].text


def test_855_nothing_on_the_first_save_an_unchanged_save_or_twice_for_one_raid():
    assert projects_raids.detect_raids(None, _ctx(AFTER)) == []
    assert projects_raids.detect_raids(_ctx(AFTER), _ctx(AFTER)) == []
    later = AFTER.replace('date="1940.7.1.12"', 'date="1940.8.1.12"')
    assert projects_raids.detect_raids(_ctx(AFTER), _ctx(later)) == []


def test_855_the_detector_is_registered_and_its_wakes_pass_the_debounce():
    hooks.load()
    assert any(name.endswith("projects_raids.detect_raids") for name in alerts.detectors())
    found = alerts.run(_ctx(BEFORE), _ctx(AFTER))
    woke = alerts.Debounce(600.0).wake([a for a in found if a.kind in (
        "raid_detected", "got_raided", "raid_completed")], WAKE)
    assert len(woke) == 4


REAL = Path("C:/dev/hoi4-rehearse/dll/autosave-1944-12-01.hoi4")


@pytest.mark.skipif(not REAL.exists(), reason="the rig's 1944 autosave is not on this machine")
def test_855_a_real_save_reads_without_error_and_its_raids_are_old_news_against_themselves():
    text = REAL.read_text(encoding="utf-8", errors="replace")
    snap = projects_raids.raid_snapshot(text, "GER")
    assert snap and all(row["by"] == "GER" or row["victim"] == "GER" for row in snap.values())
    # From an empty raids list to this save: every carried-out raid on GER and by GER is news.
    empty = projects_raids.raid_alerts({}, snap, "GER", "1944-12-01")
    done = [r for r in snap.values() if r["phase"] == "ENDED" and r["outcome"] != "CANCELED"]
    assert len([a for a in empty if a.kind in ("got_raided", "raid_completed")]) == len(done)
    assert projects_raids.raid_alerts(snap, snap, "GER") == []
