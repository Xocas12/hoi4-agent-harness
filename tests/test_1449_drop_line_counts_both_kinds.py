"""#1449 (the clause left after PR 1452): the dropper's bombs-left line after a thermonuclear
drop names the kind and gives both kinds' counts. The fission count is the game's line's; the
thermonuclear one is the newest save's, filed by the tree's own alert pass (EDIT-B2: one bomb in
B2_B, none from B2_C on, raid 555 live until the hit)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import alerts, hooks, nuclear, raid_plan
from hoi4_harness.world_news import parse
from test_1332_bomb_count_from_save import _save

THERMO = ("[x][1945.6.16.16]: LLMB|v5|evt|tag=USA|other=SPR|owner=SPR|kind=36|state=790"
          "|detail=Asturias|left=2|nk=2")


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(nuclear, "_STOCK", {}, raising=False)
    monkeypatch.setattr(nuclear, "_SEEN", {})
    raid_plan._BOMB_SEEN.clear()
    hooks.load()


def _build(text: str, prev: str | None = None):
    """What a tree build does with a save (world_file: alerts.run(previous, now))."""
    now = SimpleNamespace(tag="USA", save_text=text, date="1945-06-15")
    before = SimpleNamespace(tag="USA", save_text=prev) if prev else None
    failed = [a.text for a in alerts.run(before, now) if "note_bombs" in a.text]
    assert not failed, failed


def _with_raid(thermo: str, phase: str) -> str:
    text = _save("2586", "2", [(555, "ENDED", 1 if phase != "ENDED" else 0)], thermo=thermo)
    return (text.replace("type=nuclear_strike", "type=thermonuclear_strike")
            .replace("phase=ENDED", f"phase={phase}"))


def test_1449_the_bombs_left_line_gives_both_kinds_counts():
    _build(_with_raid("30.14", "PREPARED"))
    line = parse(THERMO, "USA")[0].text
    assert "you have 2 atomic (fission) bombs left and 0 thermonuclear bombs" in line
    assert "as your save of " in line and "may still count" not in line
    # a newer save replaces the count
    _build(_save("2586", "2", thermo="2030.00"), prev=_with_raid("30.14", "PREPARED"))
    assert "and 2 thermonuclear bombs" in parse(THERMO, "USA")[0].text


def test_1449_a_save_from_before_the_raid_says_it_may_count_the_fallen_bomb():
    _build(_save("2586", "2", thermo="1013.70"))
    line = parse(THERMO, "USA")[0].text
    assert "and 1 thermonuclear bomb (as your save of " in line
    assert "may still count the one that just fell" in line


def test_1449_the_country_hit_still_sees_no_count_and_the_page_keeps_history_clean():
    _build(_save("2586", "2", thermo="1013.70"))
    assert "left" not in parse(THERMO, "SPR")[0].text
    page = nuclear.page("USA", [THERMO])
    assert "2 atomic (fission) bombs left" in page and "as your save of" not in page
