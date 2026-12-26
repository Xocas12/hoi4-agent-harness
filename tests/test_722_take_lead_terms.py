"""#722 item 7: the faction view names everything the screen's "Take over faction" asks, not only
the 40% influence share: 200 political power (ASSUME_FACTION_LEADERSHIP_PP_COST), the leader's
wars, no capitulation, not a subject, and the 180-day cooldown
(diplomacy_l_english.yml DIPLOMACY_ASSUME_FACTION_LEADERSHIP_*, 1.20 install)."""

from __future__ import annotations

from hoi4_harness import faction_detail
from test_misc_projects import ctx
from test_misc_projects import index as misc_index

index = misc_index  # the fixture, under its own name


def test_722_a_member_sees_every_take_lead_term(index):
    out = faction_detail.faction_detail_view(ctx(index, "ITA"), None)
    you = out["you"]
    assert not you["lead"] and you["take_lead_needs_share_pct"] == 40
    also = " | ".join(you["take_lead_also_needs"])
    for words in ("200 political power", "wars", "capitulated", "subject", "180 days",
                  "change-leader rule"):
        assert words in also


def test_722_the_leader_is_not_told_how_to_take_the_lead(index):
    out = faction_detail.faction_detail_view(ctx(index), None)
    assert out["you"]["lead"] and "take_lead_also_needs" not in out["you"]
