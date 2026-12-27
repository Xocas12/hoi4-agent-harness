"""#577: coasts with none of the country's divisions, its divisions off the front line, its front
states per enemy, and the enemy navies it sees; the live look composed from existing ops; the
``coast_unguarded`` and ``front_with`` conditions.

Rehearsal 8 (review 4.4, 4.6): the Allies landed at Antwerp behind an empty coast; Kaluga (an
enemy-held state) held 36-52 German divisions while the west had 1 to 4."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import (
    baked,
    coast_reserve,
    hooks,
    live_rules,
    modgen,
    reflex_conditions,
    tools,
    world_file,
    world_sight,
)
from hoi4_harness.live_front import FrontState
from hoi4_harness.mapdata import Province, State
from hoi4_harness.perception import Perception
from hoi4_harness.world import Division, StatePicture

MOD = Path(__file__).parent.parent / "mod" / "llm_bridge"
DOCS = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV/documentation/"
            "triggers_documentation.md")


class Layer:
    """Six states, two provinces each (state n: n*10, n*10+1). Borders: 1-2, 2-3, 3-4, 1-5, 5-6.
    Coastal: 2, 5 and 6 (one coastal province each). GER holds 1, 2, 5, 6; SOV holds 3, 4."""

    EDGES = {(1, 2), (2, 3), (3, 4), (1, 5), (5, 6)}

    def __init__(self):
        self.states = {n: State(n, f"S{n}", [n * 10, n * 10 + 1]) for n in range(1, 7)}
        self.provinces = {p: Province(p, "land", "plains", p in (21, 51, 61), p)
                          for s in self.states.values() for p in s.provinces}

    def neighbours(self, province, straits=True):
        sid, out = province // 10, [province ^ 1]
        for a, b in self.EDGES:
            if sid in (a, b):
                other = b if sid == a else a
                out.append(other * 10)
        return out


def division(n: int, state: int, country: str = "GER", key: str | None = None) -> Division:
    return Division(id=str(n), country=country, template="Infanterie", province=state * 10,
                    state=state, key=key or f"{n}:51")


def picture(fighting=()):
    own = ([division(i, 2) for i in range(3)] + [division(10, 1)]
           + [division(20 + i, 6) for i in range(2)] + [division(30 + i, 3) for i in range(4)])
    states = {s: StatePicture(s, "GER") for s in (1, 2, 5, 6)}
    states.update({s: StatePicture(s, "SOV") for s in (3, 4)})
    world = SimpleNamespace(states=states, enemies={"SOV"}, ports={51: 4, 61: 1})
    return SimpleNamespace(date="1943.8.1", own=own, fighting=set(fighting),
                           contact={"SOV": [division(90 + i, 3, "SOV") for i in range(5)]},
                           world=world)


def names(sid):
    return f"S{sid}"


def front_state(state, ctl, own, foe=0):
    return FrontState(state, ctl, ctl, False, False, own, 0, foe, 0)


def live(own2=0, foe5=0, total=12, rows=None, day="1943-09-01"):
    """A complete div run as the mod prints it: a line only for a state holding a division of
    either side (S2 with none of ours and no enemy prints no line)."""
    if rows is None:
        rows = (front_state(3, "SOV", 4, foe=37),)
        if own2:
            rows = (front_state(2, "GER", own2),) + rows
        if foe5:
            rows += (front_state(5, "GER", 0, foe=foe5),)
    return SimpleNamespace(date=day, front_date=day, front=tuple(rows),
                           numbers=SimpleNamespace(divisions=total), control={}, enemies=())


def numbers(value) -> list:
    if isinstance(value, dict):
        return [n for v in value.values() for n in numbers(v)]
    if isinstance(value, list | tuple):
        return [n for v in value for n in numbers(v)]
    return [value] if isinstance(value, int | float) and not isinstance(value, bool) else []


# --- (a) what the page and the screen show -----------------------------------------------------------


def test_577_empty_coasts_reserves_and_front_states_from_the_save():
    f = coast_reserve.facts("GER", pic=picture(fighting={"0:51"}), layer=Layer(), name_of=names,
                            intents=[SimpleNamespace(id="i3", action="reserve", state=6, date="1943-07-01"),
                                     SimpleNamespace(id="i4", action="hold", state=2, date=None)])
    assert f["save_date"] == "1943.8.1" and f["live_date"] is None
    coast = f["coast"]
    assert coast["coastal_states_held"] == 3 and coast["with_none_of_your_divisions"] == 1
    assert coast["states"] == [{"state": 5, "name": "S5", "naval_base": 4, "source": "save"}]
    r = f["reserves"]
    # 1 in S1 and 2 in S6 stand off the line; 2 in S2 on it, 1 of S2's in battle, 4 in SOV-held S3
    assert r["divisions_total"] == 10 and r["not_on_a_front_line"] == 3 and r["in_battle"] == 1
    assert r["where"] == [{"state": 6, "name": "S6", "divisions": 2, "coastal": True},
                          {"state": 1, "name": "S1", "divisions": 1}]
    (sov,) = f["fronts"]
    assert sov["enemy"] == "SOV" and sov["your_front_states"] == 1 and sov["your_divisions"] == 3
    assert sov["your_divisions_in_their_land"] == 4 and sov["in_their_land"][0]["state"] == 3
    assert sov["enemy_divisions_seen_next_to_you"] == 5
    assert f["reserve_intents"] == [{"id": "i3", "state": 6, "name": "S6", "since": "1943-07-01"}]
    page = coast_reserve.text(f)
    assert "with none of your divisions: 1 of 3" in page and "S5 (5): naval base 4; save" in page
    assert "3 of 10 divisions" in page and "Standing front_intent reserve: S6 (6)" in page
    assert "in SOV-held states: 4 divisions" in page and "As of: save of 1943.8.1" in page


def test_577_newer_live_div_lines_replace_the_front_counts_and_say_so():
    # S2 holds 3 of ours in the save; the newer run has no S2 line: none of ours there now
    f = coast_reserve.facts("GER", pic=picture(), layer=Layer(), live=live(foe5=2, total=12),
                            name_of=names)
    assert f["live_date"] == "1943-09-01"
    coast = {r["state"]: r for r in f["coast"]["states"]}
    # S2's three divisions left (live), and an enemy division stands in S5 (a landing)
    assert coast[2]["source"] == "live" and coast[2]["borders_enemy"] == ["SOV"]
    assert coast[5]["enemy_divisions_in_it"] is True and coast[5]["source"] == "live"
    (sov,) = f["fronts"]
    assert sov["states"] == [{"state": 2, "name": "S2", "your_divisions": 0, "source": "live"}]
    assert sov["states_with_none"] == 1
    assert f["reserves"]["live"] == {"source": "div lines of 1943-09-01", "divisions_on_front_states": 4,
                                     "divisions_total": 12, "not_on_front_states": 8}
    assert "live div lines of 1943-09-01" in coast_reserve.text(f)
    # an older live picture than the save is not used
    old = live(day="1943-07-01")
    assert coast_reserve.facts("GER", pic=picture(), layer=Layer(), live=old)["live_date"] is None
    # with the old run the save's 3 divisions in S2 stand, labelled save
    (sov,) = coast_reserve.facts("GER", pic=picture(), layer=Layer(), live=old, name_of=names)["fronts"]
    assert sov["states"][0] == {"state": 2, "name": "S2", "your_divisions": 3, "source": "save"}


def test_577_a_complete_run_with_no_lines_is_live_too():
    """At peace, or with nobody on the line, the run is complete with n=0: it is still the newest
    word on the front states (live_front.LiveFront.front_date), not a reason to use the save."""
    f = coast_reserve.facts("GER", pic=picture(), layer=Layer(), live=live(rows=(), total=10), name_of=names)
    assert f["live_date"] == "1943-09-01"
    (sov,) = f["fronts"]
    assert sov["states"][0]["your_divisions"] == 0 and sov["states"][0]["source"] == "live"
    assert sov["your_divisions_in_their_land"] == 0
    # no complete run yet: the save
    none_yet = live(rows=())
    none_yet.front_date = None
    assert coast_reserve.facts("GER", pic=picture(), layer=Layer(), live=none_yet)["live_date"] is None


def test_577_live_front_records_the_date_of_the_last_complete_run(tmp_path):
    from hoi4_harness.live_front import LiveFrontReader

    log = tmp_path / "game.log"
    log.write_text("[x][1943.9.1.1]: LLMB|v5|state|date=1943.9.1|tag=GER|pp=1\n"
                   "[x][1943.9.1.1]: LLMB|v5|divend|tag=GER|n=0\n", encoding="utf-8")
    snap = LiveFrontReader(log, "GER").poll()
    assert snap.front == () and snap.front_date == "1943-09-01"


def test_577_the_page_and_the_screen_are_registered():
    world_file.load_pages()
    hooks.load()
    assert coast_reserve.PAGE in world_file._PAGES
    assert coast_reserve.VIEW in hooks.VIEWS
    observer = SimpleNamespace(world=None, layer=Layer(), run_dir=None)
    got = hooks.VIEWS["coast"].fn(hooks.ViewContext(tag="GER", observer=observer), None)
    assert "error" in got
    observer = SimpleNamespace(_pic_memo=(None, picture()), world=object(), layer=Layer(), run_dir=None)
    ctx = hooks.ViewContext(tag="GER", observer=observer)
    ctx._text = ""
    got = hooks.VIEWS["coast"].fn(ctx, None)
    assert got["view"] == "coast" and got["coast"]["with_none_of_your_divisions"] == 1
    assert "not known" in got["enemy_navy"]["note"]
    # the screen has no live div lines and says so
    assert got["live_date"] is None and got["source"].startswith("the newest save only")


# --- (b) fog -------------------------------------------------------------------------------------------


def test_577_enemy_numbers_only_through_fog_and_never_in_enemy_held_states(monkeypatch):
    from hoi4_harness import air_navy as AN

    fleets = [{"tag": "ENG", "count": 31, "ships": {"destroyer": 31}, "mission": "hold",
               "mission_regions": [], "location": 1, "id": 7}]
    monkeypatch.setattr(AN, "picture", lambda text: {"date": "1943.8.1", "fleets": fleets, "air": {},
                                                     "combats": []})
    monkeypatch.setattr(AN, "region_map", lambda index: ({}, {}, set()))
    monkeypatch.setattr(AN, "sides", lambda world, me: (set(), {"ENG"}))
    navy = coast_reserve.enemy_navy("a save", "GER", None, None, lambda tag: None)
    assert navy["enemy_ships"] == [{"tag": "ENG", "ships": "???"}]
    assert navy["spotted_task_forces"] == []
    f = coast_reserve.facts("GER", pic=picture(), layer=Layer(), live=live(), navy=navy)
    assert 31 not in numbers(f)
    # 37 SOV divisions stand in SOV-held S3 on the live line: never counted
    assert 37 not in numbers(f) and "37" not in coast_reserve.text(f)
    assert "convoys" in f["enemy_navy"]["not_visible"] and "not counted" in f["enemy_navy"]["not_visible"]
    assert "Not shown: enemy convoys" in coast_reserve.text(f)


# --- (c) the live look ----------------------------------------------------------------------------------


class Ack:
    def __init__(self, seq):
        self.ok, self.seq = 1, seq


def sight_for(answers: dict):
    posted: list[tuple[str, dict]] = []
    blocks: dict[int, dict] = {}

    def post(name, args, timeout_s):
        posted.append((name, dict(args)))
        seq = len(posted)
        got = answers[name.split(".", 1)[1]](args)
        if not isinstance(got, list):
            return got                      # a refusal (NotReady, a timeout) as the channel gives it
        blocks[seq] = {"lines": got}
        return Ack(seq)

    sight = world_sight.LiveSight("GER", post, blocks.get, clock=lambda: 100.0)
    return sight, posted


HEAD = "[x][1943.9.2.14]: LLMB|v5|sight|k={k}"


def front_lines(args):
    return [HEAD.format(k="front"),
            "LLMB|v5|div|tag=GER|state=2|ctl=GER|own=0|own_weak=0|foe=0|foe_weak=0",
            "LLMB|v5|div|tag=GER|state=7|ctl=GER|own=6|own_weak=0|foe=1|foe_weak=0|cont=0",
            "LLMB|v5|div|tag=GER|state=3|ctl=SOV|own=4|own_weak=0|foe=37|foe_weak=0",
            "LLMB|v5|divend|tag=GER|n=3"]


def country_lines(args):
    return [HEAD.format(k="country"), "LLMB|v5|sightc|of=GER|divs=40|stab=50|ws=60"]


def states_lines(args):
    rows = {5: "own=0|foe=2|vis=1|cont=0", 6: "own=3|foe=0|vis=1", 8: "own=0|foe=0|vis=1"}
    out = [HEAD.format(k="states")]
    for sid in args.values():
        ctl = "ENG" if sid == 8 else "GER"
        out.append(f"LLMB|v5|sights|state={sid}|ctl={ctl}|{rows.get(sid, 'own=0|foe=0|vis=1')}")
    return out


def test_577_look_now_coast_is_composed_from_the_existing_ops():
    sight, posted = sight_for({"front": front_lines, "country": country_lines, "states": states_lines})
    saved = {"view": "coast", "save_date": "1943-08-01",
             "coast": {"with_none_of_your_divisions": 3, "more": 0,
                       "states": [{"state": 5}, {"state": 6}, {"state": 8}]}}
    got = sight.look("coast", fallback=lambda view, ident: saved if view == "coast" else {"error": view})
    assert {name for name, _a in posted} <= {"world_sight.front", "world_sight.country", "world_sight.states"}
    assert {"world_sight.front", "world_sight.country", "world_sight.states"} == {n for n, _a in posted}
    assert got["as_of"].startswith("game hour 1943.09.02.14 (live") and got["source"].startswith("live query")
    assert got["divisions_in_front_states"] == 10 and got["divisions_total"] == 40
    assert got["divisions_not_in_front_states"] == 30
    assert [r["state"] for r in got["front_states_yours_fewest_first"]] == [2, 7]
    assert got["your_states_with_enemy_divisions_in_them"] == [
        {"state": 7, "enemy_divisions_in_it": 1, "your_divisions": 6}]
    assert got["coast_with_none_of_your_divisions_now"] == [{"state": 5, "enemy_divisions_in_it": 2}]
    assert got["coast_with_your_divisions_now"] == [{"state": 6, "your_divisions": 3}]
    assert got["coast_no_longer_yours"] == [8]
    assert got["save_screen"] is saved and "own date" in got["save_screen_note"]
    assert 37 not in numbers(got)
    for word in ("coast", "reserves", "thin"):
        assert sight.resolve(word)[0] == "coast"


def test_577_look_now_coast_falls_back_to_the_save_screen_when_the_channel_is_not_ready():
    class NotReady:
        transient, reason = False, "the channel is not attached yet"

    sight = world_sight.LiveSight("GER", lambda *a: NotReady(), lambda seq: None)
    got = sight.look("coast", fallback=lambda view, ident: {"view": view, "save_date": "1943-08-01"})
    assert got["live"] is False and "not attached" in got["why"]
    assert got["screen"] == {"view": "coast", "save_date": "1943-08-01"}


# --- (d), (e), (f) the conditions ------------------------------------------------------------------------


def test_577_coast_unguarded_compiles_with_is_coastal_and_is_launch_plan_only():
    assert reflex_conditions.trigger("coast_unguarded", True) == "llmb_cond_coast_unguarded = yes"
    assert baked.trigger({"coast_unguarded": 977}) == (
        "977 = { is_controlled_by = ROOT is_coastal = yes "
        "NOT = { any_state_division = { OWNER = { tag = ROOT } } } }")
    text = reflex_conditions.scripted_triggers_text()
    block = text.split("llmb_cond_coast_unguarded = {")[1].split("\n}")[0]
    assert "any_controlled_state" in block and "is_coastal = yes" in block
    assert "OWNER = { tag = ROOT }" in block
    committed = (MOD / reflex_conditions.SCRIPTED_TRIGGERS_PATH).read_text(encoding="utf-8")
    assert "llmb_cond_coast_unguarded = {" in committed
    assert modgen.drift(MOD) == []
    with pytest.raises(baked.PlanError):
        baked.trigger({"coast_unguarded": "yes"})
    assert "launch plan only" in baked.CONDITIONS["coast_unguarded"]
    why = live_rules.refusal({"id": "c", "when": {"coast_unguarded": True}}, None)
    assert why and "coast_unguarded" in why
    if DOCS.exists():
        lines = DOCS.read_text(encoding="utf-8").splitlines()
        assert lines[5420] == "## is_coastal" and "STATE" in lines[5422]


def test_577_front_with_compiles_and_is_judged_live_from_the_front_picture(tmp_path):
    assert baked.trigger({"front_with": "ENG"}) == (
        "has_war_with = ENG any_controlled_state = { any_neighbor_state = { is_controlled_by = ENG } }")
    assert "CONTROLLER = { has_war_with = ROOT }" in baked.trigger({"front_with": True})
    assert "launch plan only" not in baked.CONDITIONS["front_with"]
    assert live_rules.refusal({"id": "f", "when": {"front_with": "ENG"}}, None) is None
    assert "tag or true" in live_rules.refusal({"id": "f", "when": {"front_with": 5}}, None)

    fired: list[str] = []
    rules = live_rules.LiveRules("GER", tmp_path, fire=lambda r: fired.append(r["id"]),
                                 probe=lambda item, rid: None)
    p = Perception(None, "GER")
    p.listeners.append(rules.on_batch)
    do = [{"name": "set_ai_posture", "arguments": {"posture": "defensive"}}]
    rules.add({"id": "west", "when": {"front_with": "ENG"}, "do": do})
    rules.add({"id": "anyone", "when": {"front_with": True}, "do": do})
    assert rules.tick() == []                    # no picture yet: unknown, no fire
    assert live_rules.evaluate({"front_with": "ENG"}, rules.facts, {}) == (None, set())

    def div(day, state, ctl, own, foe):
        return (f"[x][{day}.24]: LLMB|v5|div|tag=GER|state={state}|ctl={ctl}|own={own}|own_weak=0|"
                f"foe={foe}|foe_weak=0|owner={ctl}|core=0|cont=0")

    p.feed([div("1943.08.30", 200, "GER", 10, 0), "[x][1943.08.30.24]: LLMB|v5|divend|tag=GER|n=1"])
    assert rules.tick() == []                    # a picture with no enemy-held state on the line
    p.feed([div("1943.08.31", 200, "GER", 10, 0), div("1943.08.31", 201, "SOV", 0, 8),
            "[x][1943.08.31.24]: LLMB|v5|divend|tag=GER|n=2"])
    assert rules.tick() == ["anyone"]            # SOV holds a state on the line; ENG not yet
    p.feed([div("1943.09.01", 200, "GER", 10, 0), div("1943.09.01", 201, "SOV", 0, 8),
            div("1943.09.01", 977, "ENG", 0, 3), "[x][1943.09.01.24]: LLMB|v5|divend|tag=GER|n=3"])
    assert rules.tick() == ["west"]


def test_577_the_conditions_reference_lists_both():
    text = tools.conditions_text()
    assert "- `coast_unguarded`: true or state id: a coastal state this country controls" in text
    assert "- `front_with`: TAG or true: TAG (true: any country), at war with this country" in text
    assert "(judged live: only such states with a division of either side in them count)" in text
    for key in ("coast_unguarded", "front_with"):
        description = reflex_conditions.CONDITIONS[key]
        assert "should" not in description and len(description) < 200


def test_577_the_page_renders_from_a_world_tree_context(tmp_path):
    from hoi4_harness import front_intent

    book = front_intent.Book(tmp_path)
    book.put({"action": "reserve", "state": 6}, date="1943-07-01")
    book.save()
    ctx = SimpleNamespace(tag="GER", pic=picture(), layer=Layer(), live=live(own2=3), run_dir=tmp_path,
                          index=None, intel={}, save_text="", public=None)
    page = coast_reserve.render(ctx)
    assert page.startswith("# Coasts, reserves and fronts: GER")
    assert "live div lines of 1943-09-01" in page and "state 5 (5): naval base 4; save" in page
    assert "Standing front_intent reserve: state 6 (6) since 1943-07-01" in page
    assert "(no save text read: not known)" in page


def test_577_a_recheck_cut_short_counts_only_the_states_answered():
    class Busy:
        transient, reason = False, "another op is pending"

    calls = []

    def states_then_busy(args):
        calls.append(args)
        return states_lines(args) if len(calls) == 1 else Busy()

    sight, _posted = sight_for({"front": front_lines, "country": country_lines, "states": states_then_busy})
    listed = [{"state": s} for s in (5, 6, 8, 11, 12, 13, 14, 15, 16, 17)]
    saved = {"coast": {"with_none_of_your_divisions": 10, "more": 0, "states": listed}}
    got = sight.look("coast", fallback=lambda view, ident: saved)
    assert got["coast_rechecked"] == "8 of the save's 10 listed"
    assert got["coast_recheck_stopped"] == "another op is pending"
    # nothing answered at all: no *_now list, and 0 rechecked
    sight, _posted = sight_for({"front": front_lines, "country": country_lines, "states": lambda a: Busy()})
    got = sight.look("coast", fallback=lambda view, ident: saved)
    assert got["coast_rechecked"] == "0 of the save's 10 listed"
    assert not [k for k in got if k.endswith("_now") or k == "coast_no_longer_yours"]


def test_577_front_with_refuses_a_tag_the_playset_does_not_have():
    items = ["exists:GER", "exists:ENG", "at_war:yes"]
    rule = {"id": "w", "when": {"front_with": "ENG"}}
    assert live_rules.refusal(rule, items) is None
    for bad in ("EGN", "1AB", "en"):
        why = live_rules.refusal({"id": "w", "when": {"front_with": bad}}, items)
        assert why and "front_with" in why, bad
    assert live_rules.refusal({"id": "w", "when": {"front_with": True}}, items) is None


def test_577_the_navy_reading_is_cached_by_save_file_only(monkeypatch, tmp_path):
    from hoi4_harness import air_navy as AN

    reads = []
    monkeypatch.setattr(AN, "picture", lambda text: reads.append(text) or {"date": "", "fleets": [],
                                                                           "air": {}, "combats": []})
    monkeypatch.setattr(AN, "region_map", lambda index: ({}, {}, set()))
    monkeypatch.setattr(AN, "sides", lambda world, me: (set(), set()))
    coast_reserve.enemy_navy("one", "GER", None, None, lambda t: None)
    coast_reserve.enemy_navy("two", "GER", None, None, lambda t: None)
    assert reads == ["one", "two"]                     # no key: read every time
    save = tmp_path / "autosave.hoi4"
    save.write_text("x", encoding="utf-8")
    key = coast_reserve._save_key(save)
    coast_reserve.enemy_navy("three", "GER", None, None, lambda t: None, key=key)
    coast_reserve.enemy_navy("three", "GER", None, None, lambda t: None, key=key)
    assert reads == ["one", "two", "three"]
