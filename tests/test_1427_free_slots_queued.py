"""#1427: the construction view's free slots per state subtract the levels queued there, as the
game's slot test does, and show the queued number beside them (EDIT_A_END, USA's 629 Hawaii read
"free 3" with 2 levels queued, so 1 was left)."""

from __future__ import annotations

from hoi4_harness import production
from test_production import _ctx, game  # noqa: F401 - the fixture


def test_1427_a_state_line_reads_free_queued_and_left(game):  # noqa: F811
    # Moskva: city 6 x1.2 = 7, +1 extra = 8; civ 2 + mil 1 built; arms_factory x2 queued there
    # (the naval base queued in its province 11 uses no shared slot)
    out = production.construction_view(_ctx(game), None)
    moskva = next(s for s in out["states"] if s.startswith("1 Moskva"))
    assert moskva.endswith("shared slots 3/8, free 5, queued 2, left 3")
    assert out["free_shared_slots"] == 6               # Moskva 3 left + Kiev 3, was 5 + 3
    assert any("queued" in n and "left" in n for n in out["notes"])


def test_1427_one_state_gives_free_queued_and_left(game):  # noqa: F811
    slots = production.construction_view(_ctx(game), "1")["shared_slots"]
    assert (slots["free"], slots["queued"], slots["left"]) == (5, 2, 3)


def test_1427_a_state_with_nothing_queued_reads_as_before(game):  # noqa: F811
    out = production.construction_view(_ctx(game), None)
    kiev = next(s for s in out["states"] if s.startswith("2 Kiev"))
    assert "queued" not in kiev


def test_1427_a_state_whose_free_slots_are_all_queued_reads_left_0(game):  # noqa: F811
    # 3 more arms factories queued in Moskva: 5 free, 5 queued, 0 left; a new order there would
    # be refused with "slot"
    from test_production import SAVE

    extra = ("\t\t\t\tbuilding={\n\t\t\t\t\tid={ id=3 type=59 }\n\t\t\t\t\tamount=3\n"
             "\t\t\t\t\tcost=7200\n\t\t\t\t\tbuilding={\n\t\t\t\t\t\ttemplate=arms_factory\n"
             "\t\t\t\t\t\tlocation=1\n\t\t\t\t\t}\n\t\t\t\t}\n")
    anchor = "\t\t\tgeneral_lines={\n"
    assert SAVE.count(anchor) == 1
    game.save.write_text(SAVE.replace(anchor, anchor + extra), encoding="utf-8")
    from hoi4_harness import industry_save
    industry_save._CACHE.clear()
    slots = production.construction_view(_ctx(game), "1")["shared_slots"]
    assert (slots["free"], slots["queued"], slots["left"]) == (5, 5, 0)
    moskva = next(s for s in production.construction_view(_ctx(game), None)["states"]
                  if s.startswith("1 Moskva"))
    assert moskva.endswith("free 5, queued 5, left 0")
