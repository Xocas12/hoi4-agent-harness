"""#1502: a detected raid on the LLM's country is reported while it is live. The save writes a
raid's victim_country only once it has ended, so a live raid on us was never listed or alerted;
its target's holder is read instead. Said once per raid, across skipped saves; never a raid the
country's intelligence has not detected."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import projects_raids as R
from hoi4_harness.alerts import URGENT, WAKE


@pytest.fixture(autouse=True)
def _fresh():
    def clear():
        for name in ("DETECT_SAID", "_INCOMING_LIVE", "_BASELINED", "_PAIRS", "_LIVE_SEEN",
                     "_SEEN_PREPARING", "_WAITING_SAID", "_RAID_SNAPS", "_STUCK_SAID"):
            getattr(R, name, set()).clear()
    clear()
    yield
    clear()


def _raid(rid: int, by: str, phase: str, detected: bool = False, typ: str = "facility_strike",
          state: int = 126, outcome: str = "", victim: str = "") -> str:
    return (f"\t\t\t\t{{\n\t\t\t\t\tid={{ id={rid} type=84 }}\n\t\t\t\t\tphase=\"{phase}\"\n"
            + (f"\t\t\t\t\toutcome=\"{outcome}\"\n" if outcome else "")
            + f"\t\t\t\t\ttype=\"{typ}\"\n\t\t\t\t\ttarget={{ state={state} }}\n"
            + f"\t\t\t\t\traid_source={{ type=air_base province=6570 tag=\"{by}\" }}\n"
            + ("\t\t\t\t\tdetected=yes\n" if detected else "")
            + (f"\t\t\t\t\tvictim_country=\"{victim}\"\n" if victim else "")
            + "\t\t\t\t}\n")


def _save(date: str, rows: list[str], holder: str = "ENG") -> str:
    body = ("\t\t{\n\t\t\ttag=\"GER\"\n\t\t\tpriority=1\n\t\t\traid_instance={\n" + "".join(rows)
            + "\t\t\t}\n\t\t}\n")
    return (f'HOI4txt\ndate="{date}"\nstates={{\n\t126={{\n\t\towner="{holder}"\n\t\tcontroller='
            f'"{holder}"\n\t}}\n\t127={{\n\t\towner="FRA"\n\t\tcontroller="FRA"\n\t}}\n}}\n'
            f"raids={{\n\tcountries={{\n{body}\t}}\n}}\n"
            "countries={\n\tENG={\n\t\tstability=0.5\n\t}\n}\n")


INDEX = SimpleNamespace(states={})


def _ctx(text):
    return SimpleNamespace(tag="ENG", save_text=text, index=INDEX)


def _said(a, b):
    return [(x.kind, x.severity, x.text) for x in R.detect_raids(_ctx(a), _ctx(b))]


S1 = _save("1940.6.1.12", [])
S2 = _save("1940.6.9.12", [_raid(10, "GER", "PREPARING"), _raid(11, "GER", "PREPARING", state=127)])
S3 = _save("1940.6.17.12", [_raid(10, "GER", "PREPARING", detected=True),
                            _raid(11, "GER", "PREPARING", True, state=127)])
S4 = _save("1940.6.25.12", [_raid(10, "GER", "PREPARED", detected=True),
                            _raid(11, "GER", "PREPARED", True, state=127)])


def test_1502_a_live_detected_raid_on_us_is_said_with_what_the_game_shows():
    got = _said(S2, S3)
    assert [(k, s) for k, s, _t in got] == [("raid_detected", WAKE)]
    assert got[0][2].startswith("incoming raid detected: GER's facility_strike raid 10 on state 126 "
                                "is being prepared. Anti-air in the target's state")
    assert "raid 11" not in got[0][2]          # a raid on France is not ours to hear about


def test_1502_an_undetected_raid_is_never_said():
    assert _said(S1, S2) == []
    view = R.raid_snapshot(S2, "ENG", INDEX)
    assert "10" in view and not view["10"]["detected"]


def test_1502_a_skipped_save_does_not_lose_it_and_a_later_one_does_not_repeat_it():
    _said(S1, S2)
    got = _said(S3, S4)                        # S3, where it was first detected, was not compared
    assert [k for k, _s, _t in got] == ["raid_detected"] and "is ready to launch" in got[0][2]
    assert _said(S4, S4 + "\n") == []


def test_1502_the_first_comparison_takes_what_is_already_detected_as_known():
    assert _said(S3, S4) == []


def test_1502_a_nuclear_raid_is_urgent():
    a = _save("1940.6.1.12", [_raid(12, "GER", "PREPARING", typ="nuclear_missile_strike")])
    b = _save("1940.6.9.12", [_raid(12, "GER", "PREPARING", True, "nuclear_missile_strike")])
    assert [(k, s) for k, s, _t in _said(a, b)] == [("raid_detected", URGENT)]


def test_1502_the_dll_and_the_save_say_it_once_between_them():
    getattr(R, "DETECT_SAID", set()).add(("ENG", "10"))           # the DLL's daily read said it first
    _said(S1, S2)
    assert _said(S2, S3) == []


def test_1502_a_hit_is_said_when_the_save_that_showed_it_ended_was_skipped():
    _said(S2, S3)
    ended = _save("1940.7.1.12", [_raid(10, "GER", "ENDED", True, outcome="SUCCESS", victim="ENG")])
    later = _save("1940.7.9.12", [_raid(10, "GER", "ENDED", True, outcome="SUCCESS", victim="ENG")])
    got = _said(ended, later)                  # the save of 07-01 was read only for a watch
    assert [k for k, _s, _t in got] == ["got_raided"] and "GER's facility_strike" in got[0][2]
    assert _said(later, later + "\n") == []


def test_1502_a_live_raid_s_victim_is_its_target_s_holder():
    scan = R.S.SaveScan(S3)
    victims = R._live_victims(scan, INDEX, "ENG")
    assert victims == {"10": "ENG", "11": "FRA"}
