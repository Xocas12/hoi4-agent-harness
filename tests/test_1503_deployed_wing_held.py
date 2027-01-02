"""#1503: a wing the LLM deploys is held from the game's AI once a save shows it for certain.

In a live check of 2027-01-01 the USA's deploy order made tac_bomber wing 1290 on air base 283.
Eleven game days later the game's AI had rebased it and given it a mission: a deploy claimed
nothing, so the AI filter never held the wing. Now a deploy is followed the way a split is: the
wing that was not the country's before the order, with an id above every wing's there was, of the
ordered unit type, on the ordered base, with that type's wing size, is held. When more such wings
show than were deployed, which is the LLM's cannot be told, and none is held."""

from __future__ import annotations

import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import airnavy_cmd as anc
from hoi4_harness import cmdchannel, deskcmd

W = anc.Wing
DEPLOY = "CDeployAirWingCommand"
TAC = {"name": "wing_order", "arguments": {"action": "deploy", "unit": "tac_bomber", "base": 283}}


def wing(i, kind="tac_bomber", planes=100, base=283):
    return W(i, "", kind, planes, base, 0, 0, 2, 0)


def world(hour=0, top=1286, **wings) -> anc.World:
    """The country's wings in a save, and the highest wing id of any country in it."""
    own = {3: wing(3, "fighter", 100, 93), 1285: wing(1285)}
    own.update({int(k[1:]): v for k, v in wings.items()})
    return anc.World(wings={i: x for i, x in own.items() if x is not None}, hour=hour, top_wing=top)


def deploy(book, w, unit="tac_bomber", base=283, size=100, hour=0):
    plan = anc.Plan(DEPLOY, {"base_id": base, "sub_unit": unit}, f"a {unit} wing deployed", "wing",
                    (), ("deploy", (unit, base, size)))
    book.claim(plan, hour, w)
    return plan


def held(book):
    return sorted(k[1] for k in book.claims if k[2] == "held")


# --- the standing book ----------------------------------------------------------------------------

def test_1503_a_deployed_wing_is_held_once_a_save_shows_it():
    """The live case: the country's highest wing was 1285, another country's 1286; the deploy
    made wing 1290 on base 283."""
    book = anc.Standing()
    deploy(book, world())
    assert held(book) == [] and len(book.deploys) == 1
    assert book.follow_deploys(world(1)) == [] and len(book.deploys) == 1     # not shown yet
    assert book.follow_deploys(world(3, w1290=wing(1290))) == [1290]
    assert held(book) == [1290] and book.deploys == []
    assert book.text() == ["wing 1290, the tac_bomber wing you deployed onto base 283, kept as "
                           "deployed (the AI may not move it or give it a mission): holding"]
    assert book.take_notes() == []


def test_1503_two_deploys_of_one_type_onto_one_base_are_both_held():
    """The same live check: two nuclear missiles onto rocket site 412 and the bombers, one save."""
    book = anc.Standing()
    before = world()
    deploy(book, before, "nuclear_missile", 412, 1)
    deploy(book, before, "nuclear_missile", 412, 1)
    deploy(book, before)
    after = world(2, w1288=wing(1288, "nuclear_missile", 1, 412),
                  w1289=wing(1289, "nuclear_missile", 1, 412), w1290=wing(1290))
    assert book.follow_deploys(after) == [1288, 1289, 1290]
    assert held(book) == [1288, 1289, 1290] and book.deploys == []


def test_1503_more_new_wings_than_deploys_hold_none_and_say_so():
    """Another new wing of that type and size on that base (the game's AI deployed it, or it was
    delivered) leaves the LLM's own uncertain: neither is held, and it is told which they are."""
    book = anc.Standing()
    deploy(book, world())
    assert book.follow_deploys(world(2, w1290=wing(1290), w1291=wing(1291))) == []
    assert held(book) == [] and book.deploys == []
    notes = " ".join(book.take_notes())
    assert "your deploy of tac_bomber onto base 283" in notes
    assert "2 new wings (1290, 1291)" in notes and "where 1 was deployed" in notes
    assert "cannot tell which is yours: none is held" in notes


@pytest.mark.parametrize("what,new", [
    ("an id below the highest there was", {"w900": wing(900)}),
    ("another base", {"w1290": wing(1290, base=94)}),
    ("another unit type", {"w1290": wing(1290, "fighter")}),
    ("another size", {"w1290": wing(1290, planes=60)}),
    ("no new wing at all", {}),
])
def test_1503_a_wing_that_does_not_fit_the_order_is_not_the_deploy(what, new):
    """Never by guess: the wing the country already had there (1285, the same type, base and
    size) is not a candidate either."""
    book = anc.Standing()
    deploy(book, world())
    assert book.follow_deploys(world(2, **new)) == [], what
    assert held(book) == [] and len(book.deploys) == 1, what
    assert book.take_notes() == [], what


def test_1503_fewer_new_wings_than_deploys_hold_those_and_wait_for_the_rest():
    book = anc.Standing()
    before = world()
    deploy(book, before)
    deploy(book, before)
    assert book.follow_deploys(world(2, w1290=wing(1290))) == [1290]
    assert held(book) == [1290] and len(book.deploys) == 1
    assert book.follow_deploys(world(4, w1290=wing(1290), w1295=wing(1295))) == [1295]
    assert held(book) == [1290, 1295] and book.deploys == []


def test_1503_a_second_deploy_after_the_first_wing_shows_takes_only_its_own():
    """The first deploy's wing is in the save the second order was planned from: it is not the
    second's, and the wing the second made is not the first's (its order is already answered)."""
    book = anc.Standing()
    deploy(book, world())
    shown = world(2, top=1290, w1290=wing(1290))
    deploy(book, shown, hour=2)                     # planned from a save no follow has read yet
    assert book.follow_deploys(world(3, top=1293, w1290=wing(1290), w1293=wing(1293))) == [1290, 1293]
    assert book.deploys == []


def test_1503_a_deploy_no_save_shows_is_given_up_after_ten_game_days():
    book = anc.Standing()
    deploy(book, world(hour=1000), hour=1000)
    assert book.follow_deploys(world(1000 + anc.Standing.DEPLOY_WAIT_HOURS)) == []
    assert len(book.deploys) == 1 and book.take_notes() == []
    assert book.follow_deploys(world(1001 + anc.Standing.DEPLOY_WAIT_HOURS)) == []
    assert book.deploys == [] and held(book) == []
    assert "no save shows the new wing, so it is not held" in " ".join(book.take_notes())
    assert anc.Standing.DEPLOY_WAIT_HOURS == 240


def test_1503_a_deploy_with_no_save_to_compare_is_not_followed():
    book = anc.Standing()
    plan = anc.Plan(DEPLOY, {}, "a wing deployed", "wing", (), ("deploy", ("tac_bomber", 283, 100)))
    book.claim(plan, 0, None)
    assert book.follow_deploys(world(1, w1290=wing(1290))) == []
    assert held(book) == [] and book.deploys == []
    assert "no save shows the new wing" in " ".join(book.take_notes())


def test_1503_release_disband_and_a_wing_that_is_gone_end_the_hold():
    after = world(2, w1290=wing(1290))
    for action in ("release", "disband"):
        book = anc.Standing()
        deploy(book, world())
        book.follow_deploys(after)
        book.claim(anc.plan_wing({"action": action, "wing": 1290}, after), 3, after)
        assert held(book) == [], action
    book = anc.Standing()
    deploy(book, world())
    book.follow_deploys(after)
    assert book.review(world(9)) == [] and held(book) == []        # shot down, or disbanded by hand
    assert "wing 1290 is gone" in " ".join(book.take_notes())


def test_1503_the_standing_pass_follows_a_deploy_and_tells_the_llm():
    """A save later than the order's own showed the wing: held from then, and said."""
    book = anc.Standing()
    deploy(book, world())
    assert book.review(world(30, w1290=wing(1290))) == []          # a hold is never posted again
    assert held(book) == [1290]
    notes = book.take_notes()
    assert len(notes) == 1 and notes[0].startswith("your deploy shows now: wing 1290, the tac_bomber")
    assert notes[0].endswith("its mission and region are yours to give")


# --- the order and the save -----------------------------------------------------------------------

class _Index:
    def equipment_archetype(self, equipment):
        return {"tac_bomber_equipment_1": "tac_bomber_equipment"}.get(equipment)


@pytest.fixture
def index():
    ix = _Index()
    anc._AIR_UNITS[id(ix)] = {                                       # noqa: SLF001
        "tac_bomber": anc.AirUnit("tac_bomber", "tac_bomber", {"tac_bomber_equipment": 1}, 100)}
    yield ix
    anc._AIR_UNITS.pop(id(ix), None)                                 # noqa: SLF001


def save(date="1945.6.21.12", wings=((1285, "tac_bomber", 100, 283),), other=1286) -> str:
    """A save of the USA's: 300 bombers in stock, air base 283, its wings (id, type, planes,
    base) and one wing of England's."""
    def pool(i, kind, planes, base):
        return (f"\t\tair_wing_pool={{\n\t\t\tid={{ id={i + 9000} type=4713 }}\n"
                f"\t\t\tdefinition={kind}\n\t\t\tair_base={{ id={base} type=65 }}\n"
                f"\t\t\tair_wings={{\n\t\t\t\tid={{ id={i} type=69 }}\n\t\t\t\tcount={planes}\n"
                f"\t\t\t\tname=\"w{i}\"\n\t\t\t}}\n\t\t}}\n")

    return (f'HOI4txt\ndate="{date}"\n'
            "equipments={\n\ttac_bomber_equipment_1={\n\t\tid={ id=6493 type=70 }\n\t}\n}\n"
            "countries={\n\tUSA={\n\t\tproduction={\n\t\t\tequipments={\n\t\t\t\tequipment={\n"
            "\t\t\t\t\tid={ id=6493 type=70 }\n\t\t\t\t\tamount=300\n\t\t\t\t}\n\t\t\t}\n"
            "\t\t}\n\t}\n}\n"
            "strategic_air={\n"
            "\tair_base={\n\t\tid={ id=283 type=65 }\n\t\tstate=361\n\t\tcapacity=2000\n"
            '\t\tcountries={\n\t\t\tcountry="USA"\n\t\t}\n\t}\n'
            "\tair_base={\n\t\tid={ id=94 type=65 }\n\t\tstate=12\n\t\tcapacity=2000\n"
            '\t\tcountries={\n\t\t\tcountry="ENG"\n\t\t}\n\t}\n'
            f"\tENG={{\n{pool(other, 'fighter', 100, 94)}\t}}\n"
            f"\tUSA={{\n{''.join(pool(*x) for x in wings)}\t}}\n}}\n")


SHOWN = ((1285, "tac_bomber", 100, 283), (1290, "tac_bomber", 100, 283))


def test_1503_the_save_gives_the_highest_wing_id_of_any_country():
    w = anc.world(save(), "USA")
    assert sorted(w.wings) == [1285] and w.wings[1285].kind == "tac_bomber"
    assert w.top_wing == 1286                                       # England's, above the USA's own
    assert anc.world(save(other=7), "USA").top_wing == 1285
    assert anc.world('HOI4txt\ndate="1945.6.21.12"\n', "USA").top_wing == 0


def test_1503_a_deploy_plan_names_what_a_later_save_must_show(index):
    text = save()
    plan = anc.plan_wing(TAC["arguments"], anc.world(text, "USA"), index, text, "USA")
    assert plan.command == DEPLOY and plan.kind == "wing" and plan.ids == ()
    assert plan.check == ("deploy", ("tac_bomber", 283, 100))
    book = anc.Standing()
    book.claim(plan, 5, anc.world(text, "USA"))
    assert book.deploys == [{"unit": "tac_bomber", "base": 283, "size": 100, "hour": 5,
                             "before": {1285}, "top": 1286}]
    assert book.follow_deploys(anc.world(save(wings=SHOWN, other=1287), "USA")) == [1290]


# --- the route ------------------------------------------------------------------------------------

class Game:
    """The command DLL's side: it takes every post."""

    def __init__(self):
        self.sent = []

    def class_tests_on(self):
        return True

    def post_wait(self, recipe, timeout=5.0, **_kw):
        self.sent.append(recipe)
        line = (f"LLMB|v5|dll|ack|seq={len(self.sent)}|ctor=0x0|posted=1|guard=0|filter=1|staged=0"
                "|classes=27|armed=1|held=0|blocked=0|check=wrapper|lax=1|us=0|paused=0|speed=2")
        return cmdchannel.Ack(len(self.sent), posted=True, refused="", line=line)

    def lists(self):
        """The unit handles of each filter list sent, in the order sent."""
        out: dict[int, list[int]] = {}
        for r in self.sent:
            if r.name == "ai filter list":
                out.setdefault(r.args[2] >> 32, []).extend(
                    struct.unpack_from("<Q", r.blob, i)[0] for i in range(0, len(r.blob), 8))
        return list(out.values())


def make(index, texts, filtered=("air", "navy")):
    """A route of the USA's, a made-up clock, and the saves the game would write, one per read."""
    game, t, log = Game(), [0.0], []
    r = deskcmd.AirNavyRoute("USA", lambda order, rule=None: SimpleNamespace(ok=True),
                             lambda: game, Path("x"), lambda: {"USA": 52}, index,
                             unproven=("air", "navy"), filtered=filtered, keep_every_s=0,
                             clock=lambda: t[0], sleep=lambda s: None, log=log.append,
                             hold_deploys=False)
    reads = iter(texts)
    r._save = lambda channel: next(reads)          # noqa: SLF001 - the save the game would write
    return r, game, t, log


def test_1503_the_order_answers_with_the_wing_and_the_filter_holds_it(index):
    r, game, _t, log = make(index, [save(), save("1945.6.21.15", SHOWN, 1287)])
    got = r(TAC)
    assert got.ok and "posted as the air screen's own command" in got.text
    assert "the next save shows it as wing 1290, held from the game's AI while its filter is on" \
        in got.text
    assert "give it its mission and region yourself" in got.text
    assert r.held_units() == [("wing", 1290)]
    assert r.filter_handles() == [anc.WING_TYPE | 1290 << 32]
    assert any("may not order: wing 1290" in x for x in log)         # sent in the call (#1519)
    assert game.lists()[-1] == [anc.WING_TYPE | 1290 << 32]
    assert any("deployed onto air base 283" in x and "wing 1290" in x for x in log)
    view = " ".join(anc.filter_text(r))
    assert "you do: wing 1290" in view


def test_1503_without_the_air_filter_a_deploy_is_not_followed(index):
    """Nothing could hold the wing, so no claim waits for it and no second save is asked for."""
    r, _game, _t, _log = make(index, [save()], filtered=("navy",))
    got = r(TAC)
    assert got.ok and got.text.endswith("the next save is not read for this one")
    assert r.book.deploys == [] and r.book.claims == {} and r.held_units() == []


def test_1503_a_deploy_the_next_save_does_not_show_is_followed_by_the_standing_pass(index):
    """The pass runs for a deploy that waits, with no other claim, and the LLM is told."""
    r, _game, t, log = make(index, [save(), save("1945.6.21.15"),
                                    save("1945.6.26.12", SHOWN, 1287)])
    got = r(TAC)
    assert got.ok and "the next save does not show the new wing yet (it is held once a save " \
        "shows it)" in got.text
    assert r.held_units() == [] and len(r.book.deploys) == 1
    t[0] += 200
    assert r.keep() == []                                            # nothing was posted again
    assert r.held_units() == [("wing", 1290)]
    news = r.take_news()
    assert len(news) == 1 and news[0].startswith("Your deploy shows now: wing 1290, the tac_bomber")
    assert any("Your deploy shows now: wing 1290" in x for x in log)


def test_1503_a_save_that_cannot_be_read_leaves_the_deploy_to_the_standing_pass(index):
    r, _game, _t, _log = make(index, [save()])                       # the read after it fails
    got = r(TAC)
    assert got.ok and "the save after it could not be read" in got.text
    assert "the new wing is held from the game's AI once a save shows it" in got.text
    assert len(r.book.deploys) == 1


def test_1503_the_order_text_says_a_deployed_wing_is_kept_from_the_ai():
    text = anc.hooks.ORDERS["wing_order"].description
    assert "the wing you deploy is kept from it too once a save shows it" in text
    assert "the answer gives its id" in text
