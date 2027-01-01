"""#437 (parity 2c): answer_events goes live on steer_patch's want op. event_steer's copies carry
steer_patch's gates, an order posts one want per option, taking an option spends the answer, and
the alerts show the windows open now and the events the tooltips announced."""

from __future__ import annotations

import re
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, live_routes, mb_ops, memchannel, mod_docs, world_file
from hoi4_harness import event_steer as E
from hoi4_harness import steer_patch as sp
from hoi4_harness.fakememgame import Country, FakeMemory, ScriptVM
from hoi4_harness.modcontext import script as S

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"

EVENTS = """add_namespace = t
country_event = {
\tid = t.1
\ttitle = t.1.t
\tis_triggered_only = yes
\toption = { name = t.1.a ai_chance = { factor = 50 } }
\toption = {
\t\tname = t.1.b
\t\tai_chance = { factor = 30 modifier = { factor = 2 has_war = yes } }
\t\tcountry_event = { id = t.2 days = 5 random_days = 3 }
\t}
\toption = {
\t\tname = t.1.c ai_chance = { base = 20 } hidden_effect = { country_event = { id = t.3 days = 2 } }
\t}
}
country_event = {
\tid = t.2
\ttitle = t.2.t
\timmediate = { add_stability = 0.01 }
\toption = { name = t.2.a trigger = { has_war = yes } ai_chance = { factor = 1 } }
\toption = { name = t.2.b ai_chance = { factor = 5 } }
}
country_event = {
\tid = t.3
\ttitle = t.3.t
\toption = { name = t.3.a }
\toption = { name = t.3.b ai_chance = { factor = 2 } }
}
country_event = { id = t.4 hidden = yes option = { name = t.4.a ai_chance = { factor = 1 } } }
news_event = { id = t.5 title = t.5.t option = { name = t.5.a } option = { name = t.5.b } }
"""

LOC = {"t.1.t": "Crisis", "t.1.a": "Back down", "t.1.b": "Stand firm", "t.1.c": "Stall",
       "t.2.t": "Ultimatum", "t.2.a": "Fight", "t.2.b": "Yield", "t.3.t": "Quiet deal",
       "t.3.a": "Sign", "t.3.b": "Refuse", "t.5.t": "News", "t.5.a": "Ok", "t.5.b": "Fine"}

# The gate as docs/steer-patch.md writes it (by hand, as test_417 does).
_C = r"check_variable = \{ llmb_w_event_\d+ T \}"
DOC_GATE = (rf" modifier = \{{ factor = 0 {_C.replace('T', '= 1')} \}}"
            rf" modifier = \{{ add = 10 {_C.replace('T', '> 1')} \}}"
            rf" modifier = \{{ factor = 10 {_C.replace('T', '> 1')} \}}"
            rf" modifier = \{{ factor = 10 {_C.replace('T', '> 2')} \}}"
            rf" modifier = \{{ factor = 100 {_C.replace('T', '> 3')} \}}")
OPEN_LINE = (r' if = \{ limit = \{ has_country_flag = llmb_event_watch \} '
             r'log = "LLMB\|v5\|evopen\|id=[^|"]+\|tag=\[ROOT\.GetTag\]" \}')
CLEARS = r" hidden_effect = \{( clear_variable = llmb_w_event_\d+)+ \}"


def strip_live(text: str) -> str:
    """A composed copy without the gates, the open lines and the clears, from their documented
    shapes (not from event_steer's insert list)."""
    text = re.sub(rf" ai_chance = \{{ factor = 1{DOC_GATE} \}} ", "", text)   # added (#451)
    text = re.sub(DOC_GATE + " ", "", text)
    text = re.sub(r" immediate = \{" + OPEN_LINE + r" \} ", "", text)
    text = re.sub(OPEN_LINE, "", text)
    return re.sub(CLEARS, "", text)


def _game(tmp_path):
    from hoi4_harness.identifiers import Playset

    game = tmp_path / "game"
    (game / "common").mkdir(parents=True)
    (game / "events").mkdir()
    (game / "events" / "Test.txt").write_text(EVENTS, encoding="utf-8")
    bridge = tmp_path / "llm_bridge"
    (bridge / "events").mkdir(parents=True)
    (bridge / "descriptor.mod").write_text('name="LLM Bridge"\n', encoding="utf-8")
    index = SimpleNamespace(playset=Playset.from_paths(game, [bridge]), tags={"GER", "ENG"})
    return index, bridge


@pytest.fixture
def live(tmp_path, monkeypatch):
    """The fake playset with event_steer's copies installed and steer_patch bound to the mod."""
    index, bridge = _game(tmp_path)
    refused: list[str] = []
    E.install(bridge, index, "GER", {}, refused)
    assert refused == []
    monkeypatch.setattr(sp, "_BOUND", {"installed": str(bridge), "index": index})
    monkeypatch.setattr(E, "_WINDOWS", {})
    return SimpleNamespace(index=index, bridge=bridge, catalog=sp.build(index),
                           copy=bridge / "events" / "Test.txt")


def rows(index, event: str) -> dict[int, int]:
    return {int(i.id.split("#")[1]): i.row for i in sp.items(index, "event") if i.parent == event}


def order(events: dict) -> dict:
    return {"name": "answer_events", "arguments": {"events": events}}


def steps(posts) -> dict[int, int]:
    """row -> step of the want posts."""
    out = {}
    for post in posts:
        assert post["name"] == "answer_events" and post["arguments"]["kind"] == sp.kind_number("event")
        out[post["arguments"]["row"]] = post["arguments"]["step"]
    return out


# --- clause 1: one composed copy per event file ----------------------------------------------------


def test_437_the_copy_composes_event_steers_lines_with_steer_patchs_gates(live):
    text = live.copy.read_text(encoding="utf-8")
    assert E.owner(live.copy) == ""                       # event_steer's header: one copy
    body = text.split("\n", 1)[1]
    ours, _ = E.patch(EVENTS, {})
    assert strip_live(body) == ours                       # + gates, open lines and clears only
    gated = [i for i in live.catalog.for_kind("event") if i.steerable]
    for item in gated:
        assert f"check_variable = {{ {item.variable} = 1 }}" in body, item.id
    assert body.count("modifier = { factor = 0 check_variable") == len(gated) == 10   # every option
    # hidden t.4 opens no window; t.2 keeps its own immediate and logs first in it
    assert "evopen|id=t.4|" not in body and body.count("evopen|") == 4
    assert re.search(r"immediate = \{" + OPEN_LINE + r" add_stability = 0\.01 \}", body)
    # each option of an event with gates clears every gate of that event, inside hidden_effect
    one = rows(live.index, "t.1")
    clear = (" hidden_effect = {" + "".join(f" clear_variable = llmb_w_event_{one[n]}" for n in (1, 2, 3))
             + " }")
    assert body.count(clear) == 3
    # t.1 3x3, t.2 2x2, t.3 2x2 and t.5 2x2 (every option gated since #451), hidden t.4 1
    assert body.count("clear_variable = llmb_w_event_") == 3 * 3 + 2 * 2 + 2 * 2 + 2 * 2 + 1


def test_437_event_steer_takes_over_a_steer_patch_event_copy(tmp_path):
    index, bridge = _game(tmp_path)
    theirs = bridge / "events" / "Test.txt"
    theirs.write_text(sp.with_header(EVENTS), encoding="utf-8")
    refused: list[str] = []
    E.install(bridge, index, "GER", {}, refused)
    assert refused == [] and E.owner(theirs) == ""
    assert "llmb_w_event_" in theirs.read_text(encoding="utf-8")
    # a file of anyone else is still left alone
    theirs.write_text("# someone's own copy\n" + EVENTS, encoding="utf-8")
    E.install(bridge, index, "GER", {}, refused)
    assert any("not ours" in r for r in refused) and theirs.read_text(encoding="utf-8").startswith("#")


@pytest.fixture(scope="module")
def vanilla(tmp_path_factory):
    if not INSTALL.exists():
        pytest.skip("needs the HOI4 install (read only)")
    index = baked.offline_channel(INSTALL, "GER").index
    return SimpleNamespace(index=index, catalog=sp.build(index))


def test_437_every_vanilla_event_file_composes_and_parses(vanilla):
    started = time.time()
    by_file = E.gate_rows(vanilla.index)
    copies = gates = 0
    for path in E.files(vanilla.index):
        text, _events = E._read(path)
        file_rows = by_file.get(f"events/{path.name}", {})
        both, _count = E.compose(text, {}, file_rows)
        E._Doc(both)                                       # strict: balanced, whole
        ours, _ = E.patch(text, {})
        assert strip_live(both) == ours, path.name
        steered, _ = sp.patch_text("event", ours, file_rows)
        assert both.count("modifier = { factor = 0 check_variable") == steered.count(
            "modifier = { factor = 0 check_variable"), path.name
        copies += 1
        gates += len(file_rows)
    steerable = sum(1 for i in vanilla.catalog.for_kind("event") if i.steerable)
    print(f"{copies} copies, {gates} gated options of {steerable}, {time.time() - started:.1f} s")
    assert copies > 100 and gates == steerable


def test_437_every_effect_and_trigger_the_live_lines_add_is_documented(vanilla):
    one = "if = { limit = { has_country_flag = llmb_event_watch } log = \"x\" }"
    extra = [("common/scripted_effects/llmb_event_live_check.txt",
              f"llmb_event_live_check = {{ {one} hidden_effect = {{ clear_variable = llmb_w_event_7 }} }}")]
    checker = mod_docs.check(MOD, extra=extra, also_defined=mod_docs.playset_defined(INSTALL))
    assert checker.missing == [], checker.missing[:5]
    # immediate is an event's own block: vanilla events use it
    assert any("immediate = {" in E._read(p)[0] for p in E.files(vanilla.index)[:20])


# --- clause 2: the route -------------------------------------------------------------------------


def test_437_the_route_table_lists_answer_events_live():
    live_routes.refresh()
    try:
        assert live_routes.route("answer_events") == live_routes.Live(sp.OP_NAME)
        assert "answer_events" not in live_routes.HIDDEN
        op = next(o for o in mb_ops.all_ops() if o.name == sp.OP_NAME)
        assert "answer_events" in mb_ops.route_kinds(op)
    finally:
        live_routes.refresh()


# --- clause 3: the posts, their refusals, and the game's weights after them ----------------------


def test_437_an_answer_posts_one_want_per_option_with_the_documented_steps(live):
    one, two, three = rows(live.index, "t.1"), rows(live.index, "t.2"), rows(live.index, "t.3")
    posts, notes = E.live_orders(order({"t.1": "t.1.b"}), live.index, "GER")
    assert steps(posts) == {one[2]: 4, one[1]: 1, one[3]: 1}     # only, forbid, forbid
    assert notes == []
    # a chosen option with a trigger: the rest are cleared, never forbidden (it may be greyed out)
    posts, notes = E.live_orders(order({"t.2": 1}), live.index, "GER")
    assert steps(posts) == {two[1]: 4, two[2]: 0} and "condition" in notes[0]
    # a chosen option without ai_chance has the added block since #451: answered like any other
    posts, _ = E.live_orders(order({"t.3": "t.3.a"}), live.index, "GER")
    assert steps(posts) == {three[1]: 4, three[2]: 1}
    posts, _ = E.live_orders(order({"t.3": "t.3.b"}), live.index, "GER")
    assert steps(posts) == {three[2]: 4, three[1]: 1}
    # handing it back to the game's AI clears every option
    posts, _ = E.live_orders(order({"t.1": "ai"}), live.index, "GER")
    assert steps(posts) == {one[1]: 0, one[2]: 0, one[3]: 0}
    # every post encodes to the want op's three numbers
    ops = mb_ops.all_ops(lambda tag, o: ("", 0.0))
    op, args = mb_ops.order_to_op(posts[0])
    assert op == sp.OP_NAME
    number, cells = mb_ops.encode(op, args, ops, mb_ops.Tables())
    assert cells[:3] == [2, one[1], 0]


@pytest.mark.parametrize("events, why", [
    ({"t.4": 1}, "hidden event"),
    ({"nope.1": 1}, "no country or news event"),
    ({"t.1": 9}, "has no option 9"),
])
def test_437_an_answer_that_cannot_go_live_is_refused_with_the_reason(live, events, why):
    with pytest.raises(E.LiveRefused, match=why):
        E.live_orders(order(events), live.index, "GER")


def test_437_no_live_answer_without_the_gates_in_the_mod(live, monkeypatch):
    live.copy.write_text(E.header(["GER"]) + E.patch(EVENTS, {})[0], encoding="utf-8")
    with pytest.raises(E.LiveRefused, match="has no gate"):
        E.live_orders(order({"t.1": 1}), live.index, "GER")
    live.copy.write_text(sp.with_header(sp.patch_text("event", EVENTS, None)[0]), encoding="utf-8")
    with pytest.raises(E.LiveRefused, match="has no gate"):       # steer_patch's copy: no clears
        E.live_orders(order({"t.1": 1}), live.index, "GER")
    monkeypatch.setattr(sp, "_BOUND", {})
    with pytest.raises(E.LiveRefused, match="not installed"):
        E.live_orders(order({"t.1": 1}), live.index, "GER")


def _weights(vm, country, text: str, event: str) -> list[float]:
    tree = S.parse(text)
    block = next(b for k, _o, b in tree if k == "country_event" and S.text(b, "id") == event)
    out = []
    for key, _o, option in block:
        if key != "option":
            continue
        chance = S.block(option, "ai_chance")
        value = 1.0
        for k, _op, raw in chance:
            if k in ("base", "factor"):
                value = float(raw)
        for k, _op, mod in chance:
            if k == "modifier" and vm._all(country, [n for n in mod if n[0] not in ("factor", "add")]):
                for mk, _mo, mv in mod:
                    if mk == "factor":
                        value *= float(mv)
                    elif mk == "add":
                        value += float(mv)
        out.append(value)
    return out


def _take(vm, country, text: str, event: str, n: int) -> None:
    """The option's clears, as the game runs its hidden_effect when the option is taken."""
    tree = S.parse(text)
    block = next(b for k, _o, b in tree if k == "country_event" and S.text(b, "id") == event)
    option = [b for k, _o, b in block if k == "option"][n - 1]
    for var in [v for k, _o, h in option if k == "hidden_effect" for kk, _oo, v in h
                if kk == "clear_variable"]:
        vm.set(country, var, 0)


def test_437_the_posts_make_the_ai_take_the_chosen_option_and_taking_it_spends_them(live):
    vm = ScriptVM(FakeMemory(), [sp.dispatch_text(live.catalog)])
    ger = vm.countries["GER"] = Country("GER")
    eng = vm.countries["ENG"] = Country("ENG")
    text = live.copy.read_text(encoding="utf-8").split("\n", 1)[1]
    assert _weights(vm, ger, text, "t.1") == [50, 30, 20]          # unsteered: the game's own
    posts, _ = E.live_orders(order({"t.1": 2}), live.index, "GER")
    for post in posts:
        a = post["arguments"]
        for var, value in (("llmb_mb_a0", a["kind"]), ("llmb_mb_a1", a["row"]),
                           ("llmb_mb_a2", a["step"]), ("llmb_mb_ok", 1)):
            vm.set(ger, var, value)
        vm.run("GER", sp.DISPATCH_EFFECT)
        assert vm.get(ger, "llmb_mb_ok") == 1
    assert _weights(vm, ger, text, "t.1") == [0, (30 + 10) * 10 * 10 * 100, 0]
    assert _weights(vm, eng, text, "t.1") == [50, 30, 20]          # another country: untouched
    _take(vm, ger, text, "t.1", 2)
    assert _weights(vm, ger, text, "t.1") == [50, 30, 20]          # spent with the window
    assert vm.unknown == []


class _Session:
    def __init__(self, ok=1):
        self.posts, self.ok = [], ok

    def ready(self, tag):
        return True

    def deliver_order(self, tag, order, timeout_s=30.0):
        op, args = mb_ops.order_to_op(order)
        self.posts.append((op, args))
        return memchannel.Ack(len(self.posts), 99, (), self.ok, 0.1, 1)


def test_437_delivery_posts_the_wants_live_and_falls_back_with_the_reason(live, tmp_path):
    session = _Session()
    delivery = baked.Delivery("GER", session, enabled=True, run_dir=tmp_path, index=live.index)
    out = delivery.deliver(order({"t.1": 2}))
    assert out.channel == "live" and out.ok and "3 option weights" in out.text
    one = rows(live.index, "t.1")
    assert session.posts == [(sp.OP_NAME, {"kind": 2, "row": one[n], "step": s})
                             for n, s in ((2, 4), (1, 1), (3, 1))]
    assert E.windows("GER").answered == {"t.1": 2}
    refused = delivery.deliver(order({"t.4": 1}))
    assert refused.channel == "plan" and "hidden event" in delivery.history[-1]["why"]
    bad = baked.Delivery("GER", _Session(ok=0), enabled=True, run_dir=tmp_path, index=live.index)
    out = bad.deliver(order({"t.1": 1}))
    assert out.channel == "plan" and "did not know the op" in bad.history[-1]["why"]


def test_437_a_plan_answer_can_hand_an_event_back_to_the_game():
    known = {e.id: e for e in E.scan(EVENTS)}
    answers: dict[str, int] = {}
    assert baked._event_order(order({"t.1": "ai", "t.2": 2}), known, answers) == E.answer_script("t.2", 2, 2)
    assert answers == {"t.2": 2}


# --- clause 4: the alerts --------------------------------------------------------------------------


def _source(index, save: Path | None = None):
    src = world_file.Sources("GER", "ENG", index=index)
    if save is not None:
        src.observer = SimpleNamespace(world=SimpleNamespace(path=save))
        src.pic = SimpleNamespace(date="1939.01.08", world=None)
    return src


def _bind(index):
    w = E.windows("GER")
    events = w.bind(index)
    events._loc = dict(LOC)
    return w


def test_437_the_alerts_show_an_open_window_and_the_event_its_option_announced(live):
    w = _bind(live.index)
    w.feed(["[1][1939.01.05.01]: LLMB|v5|evopen|id=t.1|tag=GER",
            "[1][1939.01.05.01]: LLMB|v5|evopen|id=t.1|tag=ENG",          # another country's
            "[1][1939.01.05.02]: LLMB|v5|evopen|id=t.4|tag=GER"], live.index)
    found = world_file.alerts(_source(live.index))
    opened = [a for a in found if a.startswith("event window open")]
    assert opened == ["event window open since 1939-01-05: 'Crisis' (t.1): options 1 'Back down', "
                      "2 'Stand firm', 3 'Stall'; answer it with answer_events"]
    E.record_answer("GER", order({"t.1": 2}), live.index)
    w.feed(["[1][1939.01.06.01]: LLMB|v5|event|id=t.1|opt=2|tag=GER"], live.index)
    assert w.open == {"t.4": "1939-01-05"} and w.answered == {}
    found = world_file.alerts(_source(live.index))
    assert not any("open" in a and "t.1" in a for a in found)
    assert not any("t.4" in a for a in found)                     # hidden: no window
    due = [a for a in found if a.startswith("event expected")]
    assert due == ["event expected 1939-01-11 to 1939-01-14 (announced by t.1 option 2): 'Ultimatum' "
                   "(t.2): options 1 'Fight', 2 'Yield'; you can answer it ahead with answer_events"]
    # t.3 is fired from a hidden_effect: no tooltip, so never announced
    assert not any("t.3" in a for a in found)
    w.feed(["[1][1939.01.11.01]: LLMB|v5|evopen|id=t.2|tag=GER"], live.index)
    found = world_file.alerts(_source(live.index))
    assert [a for a in found if "t.2" in a][0].startswith("event window open since 1939-01-11")


def test_437_the_alerts_date_a_save_delayed_event_only_when_a_tooltip_announced_it(live, tmp_path):
    save = tmp_path / "save.hoi4"
    save.write_text('date="1939.01.08.12"\ncountries={\n\tGER={\n'
                    '\t\tdelayed_event={ event="t.2" hours=0 days=3 months=0 }\n'
                    '\t\tdelayed_event={ event="t.3" hours=0 days=1 months=0 }\n'
                    '\t\tdelayed_event={ event="t.4" hours=0 days=1 months=0 }\n\t}\n}\n',
                    encoding="utf-8")
    w = _bind(live.index)
    # nothing this country saw announced t.2 yet: the save's schedule stays fogged
    assert not any(a.startswith("event expected") for a in world_file.alerts(_source(live.index, save)))
    w.feed(["[1][1939.01.06.01]: LLMB|v5|event|id=t.1|opt=2|tag=GER"], live.index)
    found = world_file.alerts(_source(live.index, save))
    due = [a for a in found if a.startswith("event expected")]
    assert len(due) == 1 and due[0].startswith(
        "event expected 1939-01-11 (announced by t.1 option 2): 'Ultimatum' (t.2)")


def test_437_only_this_countrys_shown_tooltips_announce_and_stale_entries_go(live):
    known = {e.id: e for e in E.scan(EVENTS)}
    known["t.4"].options[0].full = "name = t.4.a country_event = { id = t.2 days = 1 }"
    w = _bind(live.index)
    w.events._catalog = known
    w.feed(["[1][1939.01.06.01]: LLMB|v5|event|id=t.4|opt=1|tag=GER"], live.index)
    assert w.expected == {}                                       # a hidden event's chain
    scoped = E.Option(1, None, "", "POL = { country_event = p.1 } every_country = { news_event = n.2 }"
                      " hidden_effect = { country_event = h.1 } country_event = own.1")
    assert E.chains(scoped) == [("own.1", 0.0, 0.0)]
    w.feed(["[1][1939.01.06.01]: LLMB|v5|event|id=t.1|opt=2|tag=GER"], live.index)
    assert set(w.expected) == {"t.2"}
    w.feed(["[1][1939.02.01.01]: LLMB|v5|evopen|id=t.5|tag=GER"], live.index)
    found = world_file.alerts(_source(live.index))
    assert not any("t.2" in a for a in found) and w.expected == {}    # 7 days past its last date
    w.feed(["[1][1938.06.01.01]: LLMB|v5|evopen|id=t.1|tag=GER"], live.index)
    assert w.open == {"t.1": "1938-06-01"}                             # a reload: t.5 is gone


def test_437_world_file_feeds_the_window_from_the_log_lines(live):
    me = SimpleNamespace(me="GER", index=live.index, _log_lines=[], _intelb={}, log_date_any="",
                         refresh=lambda: None)
    world_file.WorldFile.on_log_lines(me, ["[1][1939.02.01.01]: LLMB|v5|evopen|id=t.2|tag=GER"])
    assert E.windows("GER").open == {"t.2": "1939-02-01"}


def test_1357_the_desks_event_lines_carry_no_ai_weight(live):
    w = _bind(live.index)
    w.feed(["[1][1939.01.05.01]: LLMB|v5|evopen|id=t.1|tag=GER"], live.index)
    E.record_answer("GER", order({"t.1": 2}), live.index)
    w.feed(["[1][1939.01.06.01]: LLMB|v5|event|id=t.1|opt=2|tag=GER"], live.index)
    lines = [a for a in world_file.alerts(_source(live.index)) if a.startswith("event ")]
    assert lines, "an open or an expected event is listed"
    for line in lines:
        assert "leans" not in line and "weight" not in line and "game's AI" not in line
    assert not hasattr(E, "ai_default")
