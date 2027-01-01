"""#1426 (#1235): a split lasts. In P10R3 the game's AI merged the wing split off wing 3 back into it
within a day, AI filter on: a split claimed nothing, so the filter held neither wing. Now the
parent is held at once and the new wing once a save shows it for certain."""

from __future__ import annotations

from hoi4_harness import airnavy_cmd as anc

W = anc.Wing


def world(hour=0, **wings) -> anc.World:
    return anc.World(wings={int(k[1:]): v for k, v in wings.items()}, hour=hour)


def split(book, w, wing=3, planes=50, hour=0):
    plan = anc.plan_wing({"action": "split", "wing": wing, "planes": planes}, w)
    book.claim(plan, hour, w)
    return plan


def held(book):
    return sorted(k[1] for k in book.claims if k[2] == "held")


def test_1426_split_holds_the_parent_at_once_and_the_new_wing_when_a_save_shows_it():
    book = anc.Standing()
    split(book, world(w3=W(3, "", "fighter", 100, 378, 0, 0, 2, 0)))
    assert held(book) == [3]
    assert not book.review(world(1, w3=W(3, "", "fighter", 100, 378, 0, 0, 2, 0)))  # not yet
    after = world(5, w3=W(3, "", "fighter", 50, 378, 1, 188, 2, 0),
                  w469=W(469, "", "fighter", 50, 378, 1, 188, 2, 0))
    assert book.review(after) == []                          # a hold is never posted again
    assert held(book) == [3, 469]
    assert book.splits == []


def test_1426_two_splits_before_one_save_hold_neither_new_wing_and_say_so():
    book = anc.Standing()
    w = world(w3=W(3, "", "fighter", 100, 378, 0, 0, 2, 0))
    split(book, w, planes=25)
    split(book, w, planes=25)
    after = world(5, w3=W(3, "", "fighter", 50, 378, 0, 0, 2, 0),
                  w470=W(470, "", "fighter", 25, 378, 0, 0, 2, 0),
                  w471=W(471, "", "fighter", 25, 378, 0, 0, 2, 0))
    book.review(after)
    assert held(book) == [3]
    notes = " ".join(book.take_notes())
    assert "cannot tell which" in notes and "470" in notes and "471" in notes


def test_1426_a_new_wing_not_identifiable_for_certain_is_not_held():
    """Another new wing of the same size at the same base (the AI's, or a delivery) makes the
    split's wing uncertain: neither is held."""
    book = anc.Standing()
    split(book, world(w3=W(3, "", "fighter", 100, 378, 0, 0, 2, 0)))
    after = world(5, w3=W(3, "", "fighter", 50, 378, 0, 0, 2, 0),
                  w469=W(469, "", "fighter", 50, 378, 0, 0, 2, 0),
                  w480=W(480, "", "fighter", 50, 378, 0, 0, 2, 0))
    book.review(after)
    assert held(book) == [3]
    assert "neither is held" in " ".join(book.take_notes())


def test_1426_a_wing_at_another_base_or_of_another_size_is_not_the_split():
    book = anc.Standing()
    split(book, world(w3=W(3, "", "fighter", 100, 378, 0, 0, 2, 0)))
    after = world(5, w3=W(3, "", "fighter", 50, 378, 0, 0, 2, 0),
                  w500=W(500, "", "fighter", 50, 13, 0, 0, 2, 0),
                  w501=W(501, "", "fighter", 40, 378, 0, 0, 2, 0),
                  w469=W(469, "", "fighter", 50, 378, 0, 0, 2, 0))
    book.review(after)
    assert held(book) == [3, 469]


def test_1426_a_split_wing_destroyed_releases_its_claim():
    book = anc.Standing()
    split(book, world(w3=W(3, "", "fighter", 100, 378, 0, 0, 2, 0)))
    book.review(world(5, w3=W(3, "", "fighter", 50, 378, 0, 0, 2, 0),
                      w469=W(469, "", "fighter", 50, 378, 0, 0, 2, 0)))
    book.review(world(9, w3=W(3, "", "fighter", 50, 378, 0, 0, 2, 0)))   # 469 shot down
    assert held(book) == [3]
    assert "wing 469 is gone" in " ".join(book.take_notes())


def test_1426_a_parent_gone_before_the_save_drops_the_split():
    book = anc.Standing()
    split(book, world(w3=W(3, "", "fighter", 100, 378, 0, 0, 2, 0)))
    book.review(world(5, w469=W(469, "", "fighter", 50, 378, 0, 0, 2, 0)))
    assert held(book) == [] and book.splits == []


def test_1426_a_wing_the_llm_disbands_is_released():
    book = anc.Standing()
    w = world(w3=W(3, "", "fighter", 100, 378, 0, 0, 2, 0))
    split(book, w)
    after = world(5, w3=W(3, "", "fighter", 50, 378, 0, 0, 2, 0),
                  w469=W(469, "", "fighter", 50, 378, 0, 0, 2, 0))
    book.review(after)
    book.claim(anc.plan_wing({"action": "disband", "wing": 469}, after), 6, after)
    assert held(book) == [3]


def test_1426_wings_the_llm_merges_back_keep_only_the_one_left():
    """There is no merge order; when the wings come back together (the LLM releases one and the
    game merges it, or a later order folds it in) the wing that is gone leaves the claims and
    the one left stays held. A release gives both back."""
    book = anc.Standing()
    split(book, world(w3=W(3, "", "fighter", 100, 378, 0, 0, 2, 0)))
    book.review(world(5, w3=W(3, "", "fighter", 50, 378, 0, 0, 2, 0),
                      w469=W(469, "", "fighter", 50, 378, 0, 0, 2, 0)))
    merged = world(9, w3=W(3, "", "fighter", 100, 378, 0, 0, 2, 0))
    book.review(merged)
    assert held(book) == [3]
    book.claim(anc.plan_wing({"action": "release", "wing": 3}, merged), 10, merged)
    assert held(book) == []


def test_1426_the_tool_no_longer_warns_of_a_merge_now_the_hold_is_seen_live():
    """P11 (GER, AI filter on): wing 40 split into 40 and 472 on 1941.2.10.8; both were at base
    131 in every day's save to 1941.2.15.1, past an AI planning cycle (docs/live-check-holds.md)."""
    text = anc.hooks.ORDERS["wing_order"].description
    assert "split (wing, planes)" in text and "merge" not in text
