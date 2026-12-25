"""#418, rehearsal 8: diplomacy_steer improve_relation toward SPR acked ok=1 and the save showed no
effect where it was looked for. It had happened: SPR's diplomacy.active_relations.GER carries
``opinion={ modifier=improve_relation date="1942.8.1.2" }`` in the 1942-09 save (an improve-relations
modifier sits on the target's relation to the sender: SWI's vanilla improve_relation steer toward
GER shows up as GER.active_relations.SWI). The AI picked the day, four months after the steer.

What was wrong is the ack: the click marker came after the action chain, so a post whose action
number matched no branch still acked ok=1 for a steer that stored nothing. The marker is now inside
each branch, after the variable is set."""

from __future__ import annotations

import re

from hoi4_harness import diplo_live, mb_ops


def _acked(tag: str = "GER") -> str:
    """The steer leaf as the dispatch writes it (ok set where the marker is)."""
    return mb_ops.ran_body(diplo_live.live_body("diplomacy_steer", 1)(tag, {}), tag)


def _branches(text: str) -> list[str]:
    """Each ``if``/``else_if`` branch of the action chain, by its brace span."""
    out = []
    head = r"(?:if|else_if) = \{ limit = \{ GER = \{ check_variable = \{ llmb_mb_a0 = \d+"
    for m in re.finditer(head, text):
        depth, i = 0, text.index("{", m.start())
        for j in range(i, len(text)):
            depth += {"{": 1, "}": -1}.get(text[j], 0)
            if depth == 0:
                out.append(text[m.start():j + 1])
                break
    return out


def test_418_every_ok_1_of_the_steer_is_inside_an_action_branch_after_its_variable():
    leaf = _acked()
    ok = "GER = { set_variable = { llmb_mb_ok = 1 } }"
    branches = _branches(leaf)
    assert len(branches) == len(diplo_live.STEER_ACTIONS)
    inside = sum(b.count(ok) for b in branches)
    assert inside == leaf.count(ok) == len(diplo_live.STEER_ACTIONS)
    for action, branch in zip(diplo_live.STEER_ACTIONS, branches, strict=True):
        assert branch.index(f"set_variable = {{ llmb_dl_GER_{action} = GER.llmb_mb_a2 }}") < branch.index(ok)
    # before any branch the leaf answers 2: an unmatched action number acks "no"
    assert leaf.index("set_variable = { llmb_mb_ok = 2 }") < leaf.index(branches[0])


def test_418_the_steer_leaf_still_acts_in_the_numbered_country_only():
    leaf = _acked()
    assert leaf.count("every_other_country") == 1
    assert "check_variable = { llmb_dl_n = GER.llmb_mb_a1 }" in leaf
