"""#722 item 3: "Enemy air you met" filters the country's own combat record by its wars.

Seen on a live air.md: "SIA 37 planes on logistics strike" in the Baltic States for GER. The
question was whether air_page.contacts is called without ``foes``. It is not: render passes the
foes from the public world (air_page.py, ``contacts(data, me, foes)``), so a tag the country is
not at war with is never listed. The rows are the country's own ``combat_history`` (wings that
fought its wings there), so a listed SIA was at war with GER and its wings met GER's. The one
case with no filter is an empty foes set (no war read), pinned below as it stands."""

from __future__ import annotations

from hoi4_harness import air_navy as AN
from hoi4_harness import air_page
from test_t9a_navy_air import ctx, make_save
from test_t9a_navy_air import maps as t9a_maps

maps = t9a_maps  # the fixture, under its own name


def _with_sia(text: str) -> str:
    """The synthetic save with a SIA wing in SOV's record next to the GER one."""
    entry = "\t\t\t\tenemy={\n\t\t\t\t\tid=26\n"
    assert entry in text
    sia = "\t\t\t\tenemy={\n\t\t\t\t\tid=99\n\t\t\t\t\ttime=%s\n\t\t\t\t\tmission=512\n" \
          "\t\t\t\t\tcount=37\n\t\t\t\t\ttag=\"SIA\"\n\t\t\t\t}\n"
    hours = text.split(entry, 1)[1].split("time=", 1)[1].split("\n", 1)[0]
    return text.replace(entry, sia % hours + entry, 1)


def _met(page: str) -> str:
    return page.split("## Enemy air you met", 1)[1].split("##", 1)[0]


def test_722_a_wing_of_a_country_not_at_war_is_not_listed():
    text = _with_sia(make_save())
    data = AN.picture(text)
    assert any(r["tag"] == "SIA" for rows in data["contacts"]("SOV").values() for r in rows)
    met = _met(air_page.render(ctx(text)))
    assert "GER 95 planes" in met and "SIA" not in met


def test_722_contacts_with_foes_drops_other_tags_and_without_foes_keeps_them():
    data = AN.picture(_with_sia(make_save()))
    tags = {t for g in air_page.contacts(data, "SOV", {"GER"}).values() for (t, _m) in g}
    assert tags == {"GER"}
    tags = {t for g in air_page.contacts(data, "SOV", set()).values() for (t, _m) in g}
    assert tags == {"GER", "SIA"}
