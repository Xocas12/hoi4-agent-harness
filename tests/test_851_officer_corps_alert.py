"""#851, coverage row A53 (the alert strip's officer_corps, "Modify Officer Corps"): the chat hears
an officer-corps spirit that has become possible to take, by the same note as laws and advisors."""

from __future__ import annotations

from hoi4_harness import hooks, picks
from test_851_picks import STAMP, _fresh, index, pick  # noqa: F401 - fixtures


def end(n: int, army: float) -> str:
    return STAMP + f"LLMB|v5|pickend|tag=SWE|n={n}|pp=80.0|army={army}|navy=0.000|air=0.000"


def test_851_an_officer_corps_spirit_that_can_be_taken_is_said(index):  # noqa: F811
    hooks.load()
    picks._INDEX[0] = index
    first = [pick("s", "bold_attack_spirit", 1), end(1, army=10.0)]       # 10 XP of 20: not yet
    assert [n for line in first for n in hooks.notes(line, "SWE")] == []
    second = [pick("s", "bold_attack_spirit", 1), end(1, army=25.0)]
    notes = [n for line in second for n in hooks.notes(line, "SWE")]
    assert notes == ["you can now take: spirit bold_attack_spirit (look view=picks)"]
