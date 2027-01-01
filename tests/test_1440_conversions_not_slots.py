"""#1440: a factory conversion in the construction queue (conversion=yes) takes no new slot
(EDIT-B1, B1_R2b: Dobrudja read "free 1, queued 4, left -3" for one new arms factory and a
3-level conversion; the right reading is queued 1, left 0)."""

from __future__ import annotations

from hoi4_harness import industry_save, production
from test_production import SAVE, _ctx, game  # noqa: F401 - the fixture

ANCHOR = "\t\t\tgeneral_lines={\n"


def _queue(conversion: bool) -> str:
    return ("\t\t\t\tbuilding={\n\t\t\t\t\tid={ id=34914 type=59 }\n\t\t\t\t\tamount=3\n"
            "\t\t\t\t\tcost=1200\n\t\t\t\t\tbuilding={\n\t\t\t\t\t\ttemplate=arms_factory\n"
            "\t\t\t\t\t\tlocation=1\n\t\t\t\t\t}\n"
            + ("\t\t\t\t\tconversion=yes\n" if conversion else "") + "\t\t\t\t}\n")


def _slots(game, conversion):  # noqa: F811
    game.save.write_text(SAVE.replace(ANCHOR, ANCHOR + _queue(conversion)), encoding="utf-8")
    industry_save._CACHE.clear()
    return production.construction_view(_ctx(game), "1")["shared_slots"]


def test_1440_a_conversion_is_not_a_queued_slot(game):  # noqa: F811
    # Moskva: 5 free, the fixture's 2 new arms factories queued, plus a 3-level conversion
    slots = _slots(game, conversion=True)
    assert (slots["free"], slots["queued"], slots["left"]) == (5, 2, 3)


def test_1440_the_same_line_without_conversion_still_counts(game):  # noqa: F811
    slots = _slots(game, conversion=False)
    assert (slots["queued"], slots["left"]) == (5, 0)
