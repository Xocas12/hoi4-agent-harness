"""#1519: the wing a deploy or a split makes is on the AI filter's list in the order's own call.

In game U1459R the save after FRA's deploy showed wing 537 and the answer said it was held, but the
list that names it went to the command DLL only at the responder's next pass, 39 seconds after the
deploy, and five game days later the wing flew a mission the LLM never gave. Now the order's own call
sends the list: first, right after the post, with the likely ids of the new wing (the next ones
above the highest wing id of the save the order was planned from), then, once the save shows the
wing, with the wing alone, before the answer goes back."""

from __future__ import annotations

import re
import threading
import time

from hoi4_harness import airnavy_cmd as anc
from hoi4_harness import cmdchannel, deskcmd
from test_1503_deployed_wing_held import SHOWN, TAC, Game, index, make, save

__all__ = ["index"]                                     # the fixture

SPLIT = {"name": "wing_order", "arguments": {"action": "split", "wing": 1285, "planes": 40}}
BEFORE_SPLIT = ((1285, "tac_bomber", 100, 283),)
AFTER_SPLIT = ((1285, "tac_bomber", 60, 283), (1288, "tac_bomber", 40, 283))


def h(*ids):
    return [anc.WING_TYPE | i << 32 for i in ids]


def flying(text: str, wing: int, mission: int, region: int | None = None) -> str:
    """``text`` with ``wing`` on a mission."""
    where = f"\t\t\t\t\tstrategic_region={region}\n" if region else ""
    got = re.sub(rf'(id={wing} type=69 \}}\n)', lambda m: (
        f"{m[1]}\t\t\t\tmission={{\n\t\t\t\t\ttype={mission}\n{where}\t\t\t\t}}\n"), text)
    assert got != text
    return got


def seen(r, game):
    """The lists the DLL had at each save the route asked for."""
    at, read = [], r._save                              # noqa: SLF001

    def asked(channel):
        at.append(list(game.lists()))
        return read(channel)

    r._save = asked                                     # noqa: SLF001
    return at


def names(game):
    return [x.name for x in game.sent]


def test_1519_a_deployed_wing_is_on_the_dlls_list_before_the_answer_goes_back(index):
    r, game, _t, _log = make(index, [save(), save("1945.6.21.15", SHOWN, 1287)])
    got = r(TAC)
    assert "shows it as wing 1290, held from the game's AI while its filter is on" in got.text
    assert game.lists()[-1] == h(1290)                  # nobody called keep_filter for it
    assert r.keep_filter() == ""                        # and the responder's pass has nothing new


def test_1519_a_split_off_wing_is_on_the_dlls_list_before_the_answer_goes_back(index):
    r, game, _t, _log = make(index, [save(wings=BEFORE_SPLIT), save(wings=AFTER_SPLIT, other=1287)])
    got = r(SPLIT)
    assert "shows wing(s) 1288 split off; both wings are held from the game's AI" in got.text, got.text
    assert game.lists()[-1] == h(1285, 1288)


def test_1519_before_a_save_shows_it_the_next_wing_ids_are_held(index):
    """1286, England's, is the highest id before the order: the new wing is one of the next."""
    r, game, _t, log = make(index, [save(), save("1945.6.21.15", SHOWN, 1287)])
    at = seen(r, game)
    r(TAC)
    assert at[0] == [] and at[1] == [h(*range(1287, 1295))]
    posted = names(game)
    assert posted.index("ai filter list") > posted.index("CDeployAirWingCommand")
    assert any("by its likely number (1287 to 1294) until a save shows it" in x for x in log)
    assert r.book.claims.keys() == {("wing", 1290, "held")}              # entries, never claims


def test_1519_a_splits_parent_and_its_next_ids_are_held_before_the_save(index):
    r, game, _t, _log = make(index, [save(wings=BEFORE_SPLIT), save(wings=AFTER_SPLIT, other=1287)])
    at = seen(r, game)
    r(SPLIT)
    # #1622: the parent is listed before the split is posted, its next ids right after it
    assert at[1] == [h(1285), h(1285, *range(1287, 1295))]


def test_1519_the_likely_ids_are_dropped_after_two_minutes_without_a_save(index):
    r, game, t, _log = make(index, [save()])            # the save after it cannot be read
    got = r(TAC)
    assert "the save after it could not be read" in got.text
    assert game.lists()[-1] == h(*range(1287, 1295))
    t[0] += r.EXPECT_S - 1
    assert r.filter_handles() == h(*range(1287, 1295))
    t[0] += 1
    assert r.filter_handles() == [] and len(r.book.deploys) == 1
    r.keep_filter()
    assert names(game)[-1] == "ai filter list" and game.sent[-1].blob == b""


def test_1519_a_second_deploy_does_not_bring_back_the_firsts_likely_ids(index):
    more = (*SHOWN, (1299, "tac_bomber", 100, 283))
    r, game, _t, _log = make(index, [save(), save(wings=SHOWN, other=1287),
                                     save(wings=SHOWN, other=1296), save(wings=more, other=1296)])
    at = seen(r, game)
    r(TAC)
    r(TAC)
    assert at[3][-1] == h(1290, *range(1297, 1305))
    assert game.lists()[-1] == h(1290, 1299)


def test_1519_no_likely_ids_while_the_llm_is_offline_or_air_is_not_held(index):
    r, _game, _t, _log = make(index, [save()])
    r(TAC)
    r.away = "no answer"
    assert r.filter_handles() == []
    r, game, _t, _log = make(index, [save()], filtered=("navy",))
    r(TAC)
    assert r.filter_handles() == [] and game.lists() == []


def test_1519_a_wing_the_standing_pass_finds_is_on_the_list_in_that_pass(index):
    r, game, t, _log = make(index, [save(), save("1945.6.21.15"),
                                    flying(save("1945.6.26.12", SHOWN, 1287), 1290, 2, 20)])
    r(TAC)
    t[0] += 200
    r.keep()
    assert game.lists()[-1] == h(1290)
    assert "wing 1290 is already on close air support in region 20, which you did not order" \
        in r.take_news()[0]


def test_1519_a_mission_the_save_already_shows_is_named(index):
    r, game, _t, _log = make(index, [save(), flying(save(wings=SHOWN, other=1287), 1290, 2, 20)])
    got = r(TAC)
    assert "wing 1290 is already on close air support in region 20, which you did not order" in got.text
    assert "the AI gives it no mission" not in got.text
    assert game.lists()[-1] == h(1290)


def test_1519_a_split_wings_unordered_mission_is_named_and_its_parents_own_is_not(index):
    texts = [save(wings=BEFORE_SPLIT), flying(save(wings=AFTER_SPLIT, other=1287), 1288, 2, 20)]
    r, _game, _t, _log = make(index, texts)
    assert "wing 1288 is already on close air support in region 20" in r(SPLIT).text
    r, _game, _t, _log = make(index, texts)
    r.book.claim(anc.Plan("CStratAirSetMissionCommand", {"wing_type": [69], "wing_id": [1285],
                                                         "mission": 2},
                          "wing 1285 on close air support", "wing", (1285,), ("mission", 2)), 0)
    assert "did not order" not in r(SPLIT).text


class Refusing(Game):
    """A DLL that takes the orders and refuses the lists."""

    def post_wait(self, recipe, timeout=5.0, **kw):
        ack = super().post_wait(recipe, timeout, **kw)
        if recipe.name == "ai filter list":
            return cmdchannel.Ack(ack.seq, posted=False, refused="no game yet", line=ack.line)
        return ack


def test_1519_a_list_that_did_not_reach_the_game_is_not_called_a_hold(index):
    r, _game, _t, _log = make(index, [save(), save(wings=SHOWN, other=1287)])
    bad = Refusing()
    r._channel = r.channel = lambda: bad                # noqa: SLF001
    got = r(TAC)
    assert got.ok and "wing 1290, not held from the game's AI yet" in got.text
    assert r.held_units() == [("wing", 1290)]


def test_1519_two_lists_of_one_country_never_mix(index):
    """The responder's side thread renews while an order sends its own: one after the other, each
    with a generation of its own."""
    r, game, t, _log = make(index, [])
    for i in range(1, 41):
        r.book._hold(i, "held", 0)                      # noqa: SLF001 - three messages a list
    post = game.post_wait

    def slow(recipe, *a, **kw):
        time.sleep(0.01)
        return post(recipe, *a, **kw)

    game.post_wait = slow
    r.keep_filter()
    game.sent.clear()
    r._filter_sent = None                               # noqa: SLF001
    r.book._hold(41, "held", 0)                         # noqa: SLF001
    t[0] += deskcmd._Filter.FILTER_RENEW_S + 1          # noqa: SLF001
    threads = [threading.Thread(target=r.keep_filter)]
    threads[0].start()
    time.sleep(0.005)
    r.book._hold(42, "held", 0)                         # noqa: SLF001
    r.keep_filter()
    threads[0].join()
    gens = [x.args[2] >> 32 for x in game.sent if x.name == "ai filter list"]
    assert gens == sorted(gens) and len(set(gens)) == 2 and all(gens.count(g) == 3 for g in gens)
    assert game.lists()[-1] == h(*range(1, 43))
