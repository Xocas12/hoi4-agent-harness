"""#1483: our raids' ready, waiting and completed alerts are said once, even when the save that
first showed the change was not one the detector compared. EDIT-B4: the USA's LLM heard 557 ready
and nothing else (557 and 558 completed, 559 ready and waiting 29 days) because the detector's
pairs fell around the saves that showed them."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import projects_raids as R


def _raid(rid: int, phase: str, outcome: str = "", days: int = 0, end: str = "",
          typ: str = "nuclear_missile_strike") -> str:
    return (f"\t\t\t\t{{\n\t\t\t\t\tid={{ id={rid} type=84 }}\n"
            + (f"\t\t\t\t\tnr_days_launchable={days}\n" if days else "")
            + f"\t\t\t\t\tphase=\"{phase}\"\n"
            + (f"\t\t\t\t\toutcome=\"{outcome}\"\n" if outcome else "")
            + f"\t\t\t\t\ttype=\"{typ}\"\n\t\t\t\t\ttarget={{ province=3938 }}\n"
            + "\t\t\t\t\traid_source={ type=rocket_site province=11597 tag=\"USA\" }\n"
            + (f"\t\t\t\t\tend_date=\"{end}\"\n\t\t\t\t\tvictim_country=\"SPR\"\n" if end else "")
            + "\t\t\t\t}\n")


def _save(date: str, rows: list[str]) -> str:
    body = ("\t\t{\n\t\t\ttag=\"USA\"\n\t\t\tpriority=1\n\t\t\traid_instance={\n" + "".join(rows)
            + "\t\t\t}\n\t\t}\n")
    return (f'HOI4txt\ndate="{date}"\nraids={{\n\tcountries={{\n{body}\t}}\n}}\n'
            "countries={\n\tUSA={\n\t\tstability=0.5\n\t}\n}\n")


def _ctx(text):
    return SimpleNamespace(tag="USA", save_text=text)


def _alerts(a, b):
    return [(x.kind, x.text) for x in R.detect_raids(_ctx(a), _ctx(b))]


@pytest.fixture(autouse=True)
def _fresh():
    for name in ("_LIVE_SEEN", "_RAID_SNAPS", "_SEEN_PREPARING", "_WAITING_SAID", "_PAIRS"):
        getattr(R, name, {}).clear()
    yield


# B4's raids at the saves the watch read
S1 = _save("1945.7.5.1", [_raid(557, "PREPARING"), _raid(558, "PREPARING"), _raid(559, "PREPARING")])
S2 = _save("1945.7.11.13", [_raid(557, "PREPARED", days=1), _raid(558, "PREPARING"),
                            _raid(559, "PREPARING")])
S3 = _save("1945.7.31.20", [_raid(557, "ENDED", "SUCCESS", 11, "1945.7.24.10"),
                            _raid(558, "ENDED", "SUCCESS", 8, "1945.7.28.13"),
                            _raid(559, "PREPARED", days=8)])
S4 = _save("1945.8.1.20", [_raid(557, "ENDED", "SUCCESS", 11, "1945.7.24.10"),
                           _raid(558, "ENDED", "SUCCESS", 8, "1945.7.28.13"),
                           _raid(559, "PREPARED", days=9)])
S5 = _save("1945.8.6.23", [_raid(557, "ENDED", "SUCCESS", 11, "1945.7.24.10"),
                           _raid(558, "ENDED", "SUCCESS", 8, "1945.7.28.13"),
                           _raid(559, "PREPARED", days=14)])


def test_1483_a_skipped_save_does_not_lose_completions_the_ready_or_the_waiting_alert():
    assert [k for k, _ in _alerts(S1, S2)] == ["raid_ready"]              # 557
    # S3 is read only for a watch; the detector compares S3 with S4
    got = _alerts(S3, S4)
    kinds = sorted(k for k, _ in got)
    assert kinds == ["raid_completed", "raid_completed", "raid_ready", "raid_waiting"]
    texts = " ".join(t for _, t in got)
    assert "raid 559" in texts and "province 3938 ended in success" in texts


def test_1483_each_is_said_once():
    _alerts(S1, S2)
    _alerts(S3, S4)
    assert _alerts(S4, S5) == []


def test_1483_a_raid_first_seen_prepared_a_week_gets_ready_and_waiting_together():
    _alerts(S1, S2)
    kinds = sorted(k for k, _ in _alerts(S2, S3))
    assert kinds == ["raid_completed", "raid_completed", "raid_ready", "raid_waiting"]


def test_1483_after_a_restart_old_raids_are_not_news_but_a_long_wait_is_said():
    got = _alerts(S4, S5)
    assert [k for k, _ in got] == ["raid_waiting"]
    assert _alerts(S4, S5) == got           # the same pair again: the same alerts
    assert _alerts(S5, S5 + "\n") == []     # the next pair: nothing said twice


def test_1483_the_same_pair_compared_twice_says_the_same():
    # EDIT-B5: S3 -> S4 was compared by the watch's build and again by the next log pass; the
    # first took raid_waiting:558 and was not the one delivered, so the LLM heard only ready
    s3 = _save("1945.7.15.21", [_raid(558, "PREPARING")])
    s4 = _save("1945.7.28.13", [_raid(558, "PREPARED", days=12)])
    first = _alerts(s3, s4)
    again = _alerts(s3, s4)
    assert [k for k, _t in again] == ["raid_ready", "raid_waiting"]
    assert again == first
