"""#692: "X has as a subject Y" does not back a claim that X fell.

The world lines print "ENG has as a subject RAJ, CAN, AST" for every country with subjects, and
the fall check took the word "subject" on a line naming the country as backing: "britain
surrendered last month" passed the guard.
"""

from __future__ import annotations

import pytest

from hoi4_harness import chat_facts as cf


@pytest.mark.parametrize("claim, facts", [
    ("britain surrendered last month", "- ENG has as a subject RAJ, CAN, AST"),
    ("japan has fallen", "- JAP has as a subject MAN, MEN"),
    ("britain capitulated", "- Britain has subjects: RAJ, CAN"),
])
def test_692_an_overlords_subject_line_does_not_back_its_fall(claim, facts):
    found = cf.unsupported(claim, facts, "GER")
    assert [kind for _name, kind in found] == ["fall"], found


@pytest.mark.parametrize("claim, facts", [
    ("manchukuo has fallen", "- JAP has as a subject MAN, MEN"),      # the subject did go under
    ("manchukuo has fallen", "- MAN became a subject of JAP"),
    ("france surrendered", "- FRA capitulated to GER on 1940-06-22"),
])
def test_692_what_backed_a_fall_before_still_does(claim, facts):
    assert cf.unsupported(claim, facts, "GER") == []


def test_692_the_unsupported_sentence_is_dropped_from_a_reply():
    facts = "- ENG has as a subject RAJ, CAN, AST\n- ENG at war with GER since 1939-09-03"
    assert cf.unsupported("heard britain surrendered. good riddance", facts, "GER")
    assert cf.unsupported("we are at war with britain", facts, "GER") == []
