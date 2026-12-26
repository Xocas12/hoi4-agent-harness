"""#722 item 10: an operative killed with no killer is not reported "killed (by [ROOT.GetTag])".

The mod logs ``k=killed|other=[ROOT.GetTag]`` from on_operative_death, whose ROOT the 1.20 install
calls "the killer country (optional)" (common/on_actions/05_lar_on_actions.txt). With no killer
the token may print empty or unexpanded, or fall back to the operative's own country."""

from __future__ import annotations

import pytest

from hoi4_harness import spy_page

DATE = " 1:00, 18 December, 1939"


def alert(other: str):
    line = f"[x] LLMB|v5|spy|date={DATE}|tag=SWE|k=killed|other={other}"
    (got,) = spy_page.detect_lines([line], "SWE")
    return got


def test_722_a_named_killer_is_kept():
    assert "(by GER)" in alert("GER").text


@pytest.mark.parametrize("other", ["", "[ROOT.GetTag]", "?", "SWE", "none"])
def test_722_no_killer_reads_without_by(other):
    got = alert(other)
    assert got.text == "an operative of yours was killed"
    assert "[" not in got.text and "(by" not in got.text
