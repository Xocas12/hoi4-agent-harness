"""#477: the LLM makes five choices itself (focus, events, diplomatic answers, production,
prototypes), each with a setting (llm, the default, or game_ai). The focus pick gate holds every
other focus at 0 and switches off a historical focus list (an AI strategy plan) while the LLM
holds its pick; with the variables unset every weight and plan is the game's own. The decision
desk asks at each decision point and delivers the answer live."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, decisions, focus_steer, live_routes, memchannel
from hoi4_harness import steer_patch as sp
from hoi4_harness.fakememgame import Country, FakeMemory, ScriptVM
from hoi4_harness.identifiers import Focus
from hoi4_harness.modcontext import script as S

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")

FOCUS = """focus_tree = { id = t
\tfocus = { id = f_a ai_will_do = { base = 5 } }
\tfocus = { id = f_b ai_will_do = { base = 1 modifier = { factor = 0 NOT = { has_country_flag = wanted } } } }
\tfocus = { id = f_c }
}
"""

# A strategy plan as 1.20 writes them: the "rule" is a country flag here, for the fake VM.
PLAN = """German_historical = {
\tname = "x"
\tallowed = { original_tag = GER }
\tenable = { has_country_flag = rule_on }
\tabort = {
\t\tOR = { has_country_flag = abort_me }
\t}
\tai_national_focuses = { f_b f_a }
}
no_list_plan = {
\tenable = { has_country_flag = rule_on }
\tresearch = { industry = 5 }
}
bare_plan = {
\tai_national_focuses = { f_a }
\tabort = { # nothing
\t}
}
"""


def weight(vm, country, block):
    from test_417_steer_patch import weight as w

    return w(vm, country, block)


def _focus_block(text: str, fid: str) -> list:
    tree = S.block(S.parse(text), "focus_tree")
    focus = [b for k, _o, b in tree if k == "focus" and S.text(b, "id") == fid][0]
    return S.block(focus, "ai_will_do")


def _vm():
    vm = ScriptVM(FakeMemory())
    return vm, vm.countries.setdefault("GER", Country("GER"))


# --- settings ----------------------------------------------------------------------------------


def test_477_every_kind_is_the_llms_by_default_and_each_can_be_the_game_ai():
    assert decisions.parse(None) == {k: "llm" for k in decisions.KINDS}
    assert decisions.parse("events=game_ai,production=ai") == {
        "focus": "llm", "events": "game_ai", "diplomacy": "llm", "production": "game_ai",
        "prototypes": "llm"}
    assert set(decisions.parse("all=game_ai").values()) == {"game_ai"}
    assert decisions.parse("all=game_ai,focus=llm")["focus"] == "llm"
    assert decisions.from_env({decisions.ENV: "diplomacy=game_ai"})["diplomacy"] == "game_ai"
    for bad in ("weather=llm", "focus=maybe", "focus"):
        with pytest.raises(decisions.DecisionError):
            decisions.parse(bad)
    assert decisions.parse(decisions.text(decisions.parse("focus=game_ai"))) == decisions.parse(
        "focus=game_ai")


def test_477_play_ai_and_baked_take_decide(tmp_path, monkeypatch):
    # The hand-off to every responder's argv: test_688_flag_handoff.py (through a fake spawn).
    from hoi4_harness import cli, play_session

    parser = cli.build_parser() if hasattr(cli, "build_parser") else None
    if parser is not None:
        args = parser.parse_args(["play-ai", "--me", "HAI", "--ai", "GER", "--decide", "events=game_ai"])
        assert args.decide == "events=game_ai"
        args = parser.parse_args(["baked", "--tag", "GER", "--game-dir", "x", "--decide", "all=llm"])
        assert args.decide == "all=llm"
    assert play_session.decisions_text({"focus": "game_ai"}).startswith("focus=game_ai,events=llm")


def test_477_session_json_records_decide_text_guard():
    # A text guard (#688): prepare_playset writes session.json and needs a playset to run.
    import inspect

    from hoi4_harness import play_session

    assert '"decide": self.decide' in inspect.getsource(play_session.Session.prepare_playset)


# --- focus: the pick gate -------------------------------------------------------------------------


def test_477_the_pick_gate_holds_every_other_focus_at_0_and_weighs_the_pick_as_only():
    patched, count = sp.patch_text("focus", FOCUS)
    assert count == 3
    rows = {i.id: i.row for i in sp.scan("focus", FOCUS)}
    vm, ger = _vm()
    blocks = {f: _focus_block(patched, f) for f in rows}
    # nothing set: the game's own weights (f_c has the added block, factor 1)
    assert {f: weight(vm, ger, b) for f, b in blocks.items()} == {"f_a": 5, "f_b": 0, "f_c": 1}
    # the LLM picks f_b, which the game's AI weighs 0: only f_b can be taken
    vm.set(ger, sp.pick_variable("focus"), rows["f_b"])
    vm.set(ger, sp.hold_variable("focus"), 1)
    assert {f: weight(vm, ger, b) for f, b in blocks.items()} == {"f_a": 0, "f_b": 10, "f_c": 0}
    # a want of a path (only on f_a) does not beat the hold
    vm.set(ger, sp.variable("focus", rows["f_a"]), sp.step_number("only"))
    assert weight(vm, ger, blocks["f_a"]) == 0
    # the hold with no pick yet: the slot waits, nothing weighs
    vm.set(ger, sp.variable("focus", rows["f_a"]), 0)
    vm.set(ger, sp.pick_variable("focus"), 0)
    assert {f: weight(vm, ger, b) for f, b in blocks.items()} == {"f_a": 0, "f_b": 0, "f_c": 0}
    # released (row 0, hold 0): the game's own weights again
    vm.set(ger, sp.hold_variable("focus"), 0)
    assert {f: weight(vm, ger, b) for f, b in blocks.items()} == {"f_a": 5, "f_b": 0, "f_c": 1}
    # only focuses get the pick gate, and the gate regex covers it
    assert "llmb_x_" not in sp.patch_text("event", 'country_event = { id = e.1 option = { name = a } '
                                                    'option = { name = b } }')[0]
    assert len(sp.GATE_RE.findall(patched)) == 3


def test_477_historical_focus_plans_are_off_only_while_the_llm_holds_its_pick():
    patched, count = sp.plan_patch(PLAN)
    assert count == 2                                     # no_list_plan has no focus list
    tree = S.parse(patched)
    vm, ger = _vm()

    def state(name):
        plan = S.block(tree, name)
        return vm._all(ger, S.block(plan, "enable")), vm._all(ger, S.block(plan, "abort"))

    ger.flags.add("rule_on")                              # the Historical AI Focuses rule is on
    assert state("German_historical") == (True, False)    # hold unset: the plan runs as before
    vm.set(ger, sp.hold_variable("focus"), 1)             # focus=llm: the LLM holds its pick
    assert state("German_historical") == (False, True)
    vm.set(ger, sp.hold_variable("focus"), 0)
    ger.flags.add("abort_me")
    assert state("German_historical")[1] is True          # its own abort still aborts it
    # a plan without a focus list is untouched; an empty abort becomes the hold alone
    assert "llmb_xh_focus" not in patched[patched.index("no_list_plan"):patched.index("bare_plan")]
    bare = S.block(tree, "bare_plan")
    ger.flags.discard("abort_me")
    assert vm._all(ger, S.block(bare, "abort")) is False
    # the copy is the original plus the inserted pieces and nothing else
    stripped = patched.replace("\tenable = { NOT = { check_variable = { llmb_xh_focus = 1 } } }\n", "")
    stripped = re.sub(r" NOT = \{ check_variable = \{ llmb_xh_focus = 1 \} \} ", "", stripped)
    stripped = re.sub(r" OR = \{ check_variable = \{ llmb_xh_focus = 1 \} AND = \{(.*?)\} \} ",
                      r"\1", stripped, flags=re.S)
    stripped = stripped.replace(" check_variable = { llmb_xh_focus = 1 } ", "")
    assert stripped == PLAN


def test_477_every_historical_plan_of_the_install_is_gated_and_still_parses():
    if not INSTALL.exists():
        pytest.skip("needs the HOI4 install (read only)")
    from hoi4_harness.event_steer import _Doc

    folder = INSTALL / sp.PLAN_FOLDER
    lists = gated = 0
    for path in sorted(folder.glob("*.txt")):
        text = sp.read_text(path)
        patched, count = sp.plan_patch(text)
        lists += len(re.findall(r"ai_national_focuses\s*=\s*\{", text))
        gated += count
        if count:
            _Doc(patched)                                # strict: the braces balance
    assert gated == lists > 300                          # every plan with a list (1.20: 360)
    ger = sp.plan_patch(sp.read_text(folder / "GER_historical_strategy_plan.txt"))[0]
    plan = S.block(S.parse(ger), "German_historical")
    assert "llmb_xh_focus" in json.dumps(S.block(plan, "enable"))
    assert "llmb_xh_focus" in json.dumps(S.block(plan, "abort"))


def test_477_the_install_writes_the_plan_copies_with_the_focus_copies(tmp_path):
    if not INSTALL.exists():
        pytest.skip("needs the HOI4 install (read only)")
    index = baked.offline_channel(INSTALL, "GER").index
    files = sp.generate_files(index, ["GER"], kinds=("focus",))
    plans = [rel for rel in files if rel.startswith(sp.PLAN_FOLDER + "/")]
    assert "common/ai_strategy_plans/GER_historical_strategy_plan.txt" in plans
    assert all(files[rel].startswith(sp.HEADER) for rel in plans)
    assert not [r for r in sp.generate_files(index, ["GER"], kinds=("decision",))
                if r.startswith(sp.PLAN_FOLDER)]
    # owned, so uninstall and a later install remove them
    for rel in plans[:3]:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(files[rel], encoding="utf-8")
    assert len(sp.uninstall(tmp_path)) >= 3


# --- focus: the live op ---------------------------------------------------------------------------


def test_477_pick_focus_is_one_unbranched_leaf_routed_live(monkeypatch):
    op = [o for o in sp.LIVE_OPS if o.name == "want_pick"][0]
    assert op.routes == ("pick_focus",)
    monkeypatch.setattr(sp, "_BOUND", {})
    with pytest.raises(ValueError):
        op.effect_body("GER", {})                        # no copies installed: no leaf
    monkeypatch.setattr(sp, "bound", lambda: True)
    body = op.effect_body("GER", {})
    print("want_pick leaf:", len(body.encode()), "bytes")
    assert len(body.encode()) < 400
    assert "set_variable = { llmb_x_focus = llmb_mb_a1 }" in body
    assert "set_variable = { llmb_xh_focus = llmb_mb_a2 }" in body
    assert "llmb_mb_ok = 2" in body
    assert isinstance(live_routes.route("pick_focus"), live_routes.Live)
    # it sorts after "want": the want op keeps its number (and want_rows, #929, after both)
    names = [o.name for o in sorted(sp.LIVE_OPS, key=lambda o: o.name)]
    assert names == ["want", "want_pick", "want_rows"]


class FakeSession:
    def __init__(self, tmp: Path, rows: dict[str, int], ops=None):
        ops = ops if ops is not None else (sp.PICK_OP_NAME,)
        self.run_dir, self.mod_dir = tmp / "run", tmp / "mod"
        self.mod_dir.mkdir(parents=True, exist_ok=True)
        table = [["focus", r, f] for f, r in rows.items()]
        (self.mod_dir / sp.ROWS_FILE).write_text(json.dumps({"tags": {"GER": table}}), encoding="utf-8")
        self.posts: list = []
        self._ops = {name: {"op": 91, "args": []} for name in ops}

    deliver_order = memchannel.Session.deliver_order

    def tables_for(self, tag):
        return None, self._ops

    def post(self, tag, op_name, args, timeout_s=30.0):
        self.posts.append((op_name, args))
        return memchannel.Ack(len(self.posts), 91, (), 1, 0.1, 1)


def test_477_pick_focus_posts_the_row_and_the_hold_and_release_clears_both(tmp_path):
    s = FakeSession(tmp_path, {"f_a": 11, "f_b": 12})
    got = s.deliver_order("GER", {"name": "pick_focus", "arguments": {"focus": "f_b"}})
    assert got.ok == 1 and s.posts[-1] == (sp.PICK_OP_NAME, {"kind": 1, "row": 12, "hold": 1})
    s.deliver_order("GER", {"name": "pick_focus", "arguments": {"release": True}})
    assert s.posts[-1] == (sp.PICK_OP_NAME, {"kind": 1, "row": 0, "hold": 0})
    s.deliver_order("GER", {"name": "pick_focus", "arguments": {"wait": True}})
    assert s.posts[-1] == (sp.PICK_OP_NAME, {"kind": 1, "row": 0, "hold": 1})      # nothing starts
    refused = s.deliver_order("GER", {"name": "pick_focus", "arguments": {"focus": "zz"}})
    assert isinstance(refused, memchannel.NotReady) and not refused.transient
    old = FakeSession(tmp_path / "old", {"f_a": 11}, ops=(sp.OP_NAME,))
    assert isinstance(old.deliver_order("GER", {"name": "pick_focus", "arguments": {"focus": "f_a"}}),
                      memchannel.NotReady)


# --- the desk ---------------------------------------------------------------------------------


def tree() -> dict:
    return {"a": Focus("a", cost=5), "b": Focus("b", [["a"]], exclusive=["c"]),
            "c": Focus("c", [["a"]], exclusive=["b"]), "d": Focus("d", [["b", "c"]])}


def test_477_focus_candidates_follow_prerequisites_and_exclusions():
    assert decisions.focus_candidates(tree(), [], None) == ["a"]
    assert decisions.focus_candidates(tree(), [], "a") == ["b", "c"]
    assert decisions.focus_candidates(tree(), ["a"], "b") == ["d"]


def line(date: str, body: str) -> str:
    y, m, d = date.split("-")
    return f"[10:00:00][{int(y)}.{int(m)}.{int(d)}.24]: LLMB|v5|{body}"


def make_desk(tmp_path, answers, settings=None, delivered=None, **kw):
    delivered = delivered if delivered is not None else []
    asked: list[str] = []

    def ask(prompt):
        asked.append(prompt)
        return answers.pop(0) if answers else None

    def deliver(order):
        delivered.append(order)
        return SimpleNamespace(channel="live", ok=True, text="ok")

    desk = decisions.Desk("GER", decisions.parse(settings), ask=ask, deliver=deliver,
                          index=SimpleNamespace(focuses_for=lambda tag: tree()), run_dir=tmp_path,
                          **kw)
    return desk, asked, delivered


def _rows(tmp_path) -> list[dict]:
    path = tmp_path / decisions.LOG_FILE
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def test_477_the_next_focus_is_asked_when_one_starts_and_the_pick_is_delivered(tmp_path):
    desk, asked, delivered = make_desk(tmp_path, [{"focus": "c", "why": "x"}],
                                       settings="all=game_ai,focus=llm")
    desk.feed([line("1936-01-02", "focus|tag=GER|id=a")])
    assert desk.step() is True
    assert "when a completes" in asked[0] and "- b" in asked[0] and "- c" in asked[0]
    assert delivered == [{"name": "pick_focus", "arguments": {"focus": "c"}}]
    assert desk.pick == "c" and decisions.load_state(tmp_path)["focus_hold_posted"] is True
    # a completes, the game starts c: followed
    desk.feed([line(f"1936-01-{d:02d}", "focus|tag=GER|id=a") for d in range(3, 32)]
              + [line(f"1936-02-{d:02d}", "focus|tag=GER|id=a") for d in range(1, 7)]
              + [line("1936-02-08", "focus|tag=GER|id=c")])
    started = [r for r in _rows(tmp_path) if r["what"].startswith("c started")]
    assert started and started[0]["followed"] is True


def test_477_a_pick_the_game_does_not_start_is_asked_again_and_failures_release_the_hold(tmp_path):
    desk, asked, delivered = make_desk(tmp_path, [{"focus": "b"}], settings="all=game_ai,focus=llm")
    desk.feed([line("1936-01-02", "focus|tag=GER|id=a")])
    desk.step()
    assert desk.pick == "b"
    # a ends 01-30; no focus line after: b is not started for 4 days
    desk.feed([line(f"1936-01-{d:02d}", "focus|tag=GER|id=a") for d in range(3, 31)]
              + [line(f"1936-02-0{d}", "state|tag=GER") for d in range(1, 6)])
    assert any(r["what"] == "pick not started" for r in _rows(tmp_path))
    assert "focus" in desk.pending()
    # the LLM does not answer three times: the hold is released to the game's AI
    for _ in range(3):
        desk.step()
    assert delivered[-1] == {"name": "pick_focus", "arguments": {"release": True}}
    assert desk.released


def test_477_an_answer_outside_the_tree_or_the_prerequisites_is_refused_and_asked_again(tmp_path):
    desk, _asked, delivered = make_desk(tmp_path, [{"focus": "zz"}, {"focus": "d"}, {"focus": "b"}],
                                        settings="all=game_ai,focus=llm")
    desk.feed([line("1936-01-02", "focus|tag=GER|id=a")])
    desk.step()
    desk.step()
    desk.step()
    assert delivered == [{"name": "pick_focus", "arguments": {"focus": "b"}}]
    assert [r["why"] for r in _rows(tmp_path) if r["what"] == "answer refused"][:2] == [
        "zz is not a focus of GER's tree", "d cannot follow now: a prerequisite is missing or it is closed"]


def test_477_game_ai_asks_nothing_and_only_releases_a_hold_an_earlier_run_left(tmp_path):
    desk, asked, delivered = make_desk(tmp_path, [], settings="all=game_ai")
    desk.begin()
    desk.feed([line("1936-01-02", "focus|tag=GER|id=a"), line("1936-02-02", "event|id=x.1|opt=1|tag=GER")])
    while desk.step():
        pass
    assert asked == [] and delivered == []
    decisions._mark_state(tmp_path, focus_hold_posted=True)
    desk2, asked2, delivered2 = make_desk(tmp_path, [], settings="all=game_ai")
    desk2.begin()
    assert delivered2 == [{"name": "pick_focus", "arguments": {"release": True}}] and asked2 == []
    assert decisions.load_state(tmp_path)["focus_hold_posted"] is False


def test_477_review_the_slot_waits_from_the_start_and_a_pick_after_a_release_is_watched(tmp_path):
    desk, asked, delivered = make_desk(tmp_path, [None, None, None, {"focus": "b"}, None],
                                       settings="all=game_ai,focus=llm")
    desk.begin()
    assert delivered[0] == {"name": "pick_focus", "arguments": {"wait": True}}   # before any answer
    assert decisions.load_state(tmp_path)["focus_hold_posted"] is True
    for _ in range(3):
        desk.step()
    assert desk.released and delivered[-1] == {"name": "pick_focus", "arguments": {"release": True}}
    desk.feed([line("1936-01-02", "focus|tag=GER|id=a")])          # the game's AI starts a
    desk.step()                                                     # the LLM answers again: b
    assert desk.pick == "b" and desk.released is False              # the hold is on: watched again
    desk.feed([line(f"1936-01-{d:02d}", "focus|tag=GER|id=a") for d in range(3, 31)]
              + [line(f"1936-02-0{d}", "state|tag=GER") for d in range(1, 6)])
    assert any(r["what"] == "pick not started" for r in _rows(tmp_path))
    assert "focus" in desk.pending()


def test_477_review_a_loaded_save_forgets_every_answer_of_the_other_timeline(tmp_path):
    desk, _, delivered = make_desk(tmp_path, [], settings="all=game_ai,focus=llm,production=llm")
    desk.feed([line("1937-03-02", "focus|tag=GER|id=a")])
    desk.seen_done.append("b")
    desk.mix, desk.released, desk.focus_failures = {"fighter": 5}, True, 3
    desk.diplo[("SOV", "x")] = "accept"
    desk.feed([line("1936-06-01", "state|tag=GER")])
    assert desk.seen_done == [] and desk.mix == {} and desk.diplo == {}
    assert desk.released is False and desk.focus_failures == 0
    assert delivered[-1] == {"name": "pick_focus", "arguments": {"wait": True}}


def test_477_review_a_focus_running_at_start_is_not_a_choice_against_the_pick(tmp_path):
    # WorldWatch.focus_state before any save is read: ([], None), not a picture of the game
    desk, _, _ = make_desk(tmp_path, [{"focus": "c"}], settings="all=game_ai,focus=llm",
                           focus_state=lambda: ([], None))
    desk.begin()
    desk.step()                                         # picked with nothing known: c
    desk.feed([line("1936-05-02", "focus|tag=GER|id=a")])
    row = [r for r in _rows(tmp_path) if r.get("focus") == "a"][0]
    assert row["what"] == "a was already running" and row["followed"] is None
    assert "focus" in desk.pending()                    # asked again, now knowing a


def test_477_review_the_pick_day_is_read_after_the_call_and_a_queued_release_keeps_the_mark(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("", encoding="utf-8")
    desk, _, _ = make_desk(tmp_path, [{"focus": "b"}], settings="all=game_ai,focus=llm")
    desk._tail = decisions.LogTail(log)
    desk.feed([line("1936-01-02", "focus|tag=GER|id=a")])
    log.write_text("\n".join(line(f"1936-01-{d:02d}", "state|tag=GER") for d in range(3, 9)) + "\n",
                   encoding="utf-8")                   # the game ran on during the call
    desk.step()
    assert desk.pick == "b" and desk.pick_day == "1936-01-08"
    decisions._mark_state(tmp_path, focus_hold_posted=True)
    d2 = decisions.Desk("GER", decisions.parse("all=game_ai"), ask=lambda p: None,
                        deliver=lambda o: SimpleNamespace(channel="queued", ok=True, text=""),
                        run_dir=tmp_path)
    d2.begin()
    assert decisions.load_state(tmp_path)["focus_hold_posted"] is True       # tried again next run


def test_477_review_a_newer_question_replaces_a_waiting_one_and_a_stale_pick_is_refused(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("", encoding="utf-8")
    desk, asked, delivered = make_desk(tmp_path, [{"focus": "b"}, {"focus": "b"}, {"focus": "d"}],
                                       settings="all=game_ai,focus=llm")
    desk._tail = decisions.LogTail(log)
    desk.feed([line("1936-01-02", "focus|tag=GER|id=a")])
    # a completes during the call: the catch-up queues "slot empty", which the pick b answers
    log.write_text("\n".join(line(f"1936-01-{d:02d}", "state|tag=GER") for d in range(3, 6)) + "\n",
                   encoding="utf-8")
    desk.step()
    assert desk.pick == "b" and desk.pending() == []
    # b starts; the question for after b replaces any older one; answering b (running) is refused
    desk.feed([line("1936-01-06", "focus|tag=GER|id=b")])
    desk._put("focus", "focus", "older", lambda a: [], None)
    desk._ask_focus("b has just started")
    assert desk.pending() == ["focus"]
    desk.step()
    assert asked[-1].endswith("Answer with the JSON object {\"focus\": \"<focus id>\", \"why\": \"...\"}.")
    assert any(r["what"] == "answer refused" and "is running now" in r["why"] for r in _rows(tmp_path))
    desk.step()
    assert delivered[-1] == {"name": "pick_focus", "arguments": {"focus": "d"}}


class FakeEvents:
    def __init__(self):
        def opt(n):
            return SimpleNamespace(n=n, whole="", script="", name=None)
        self.catalog = {
            "x.1": SimpleNamespace(id="x.1", hidden=False, options=[opt(n=1), opt(n=2)]),
            "x.2": SimpleNamespace(id="x.2", hidden=False, options=[opt(n=1), opt(n=2)]),
            "h.1": SimpleNamespace(id="h.1", hidden=True, options=[opt(n=1), opt(n=2)]),
        }

    def view(self, ident, known=None):
        return {"id": ident}


def test_477_events_are_answered_ahead_and_each_firing_says_whether_the_llm_was_followed(tmp_path):
    desk, asked, delivered = make_desk(
        tmp_path, [{"answers": [{"event": "x.1", "option": 2, "every_time": True},
                                {"event": "x.2", "option": 1}]}], settings="all=game_ai,events=llm")
    desk.windows.events = FakeEvents()
    desk.windows.expected.update({"x.1": ("1936-03-01", "1936-03-05", "y.1 option 1"),
                                  "h.1": ("1936-03-01", "1936-03-05", "y.1 option 1")})
    tree_ = tree()
    tree_["a"] = Focus("a", cost=5, reward={"country_event": "x.2"})
    desk.index = SimpleNamespace(focuses_for=lambda tag: tree_)
    desk.current = "a"
    desk.expect_events()
    assert desk.step()
    assert "## x.1" in asked[0] and "## x.2" in asked[0] and "h.1" not in asked[0]
    assert delivered == [{"name": "answer_events", "arguments": {"events": {"x.1": 2, "x.2": 1}}}]
    desk.feed([line("1936-03-02", "evopen|id=x.1|tag=GER"), line("1936-03-02", "event|id=x.1|opt=2|tag=GER"),
               line("1936-03-03", "event|id=x.2|opt=2|tag=GER")])
    rows = {r.get("event"): r for r in _rows(tmp_path) if r.get("event")}
    assert rows["x.1"]["followed"] is True and rows["x.2"]["followed"] is False
    # every_time: x.1 is answered again for its next firing
    assert delivered[-1] == {"name": "answer_events", "arguments": {"events": {"x.1": 2}}}


def test_477_diplomacy_production_and_prototypes_turn_answers_into_their_orders(tmp_path):
    view = {"projects": [{"prototype_choices": [{"reward": "r1", "options": ["o1", "o2"]}]}],
            "lines": []}
    desk, asked, delivered = make_desk(
        tmp_path,
        [{"options": {"r1": "o2", "r9": "o1"}},               # asked in priority order
         {"answers": {"SOV": {"non_aggression_pact": "refuse", "bogus": "accept"}, "ZZZ": {}}},
         {"mix": {"infantry_equipment": 20, "fighter": 0}}],
        settings="focus=game_ai,events=game_ai", look=lambda v, i: view, others=["SOV"])
    desk.mix = {"fighter": 5, "cas": 3}
    desk.month()
    while desk.step():
        pass
    assert {"name": "diplomacy_steer", "arguments": {"target": "SOV", "action": "non_aggression_pact",
                                                     "answer": "refuse"}} in delivered
    assert {"name": "production_target", "arguments": {"equipment": "infantry_equipment",
                                                       "factories": 20}} in delivered
    assert {"name": "production_target", "arguments": {"equipment": "fighter", "clear": True}} in delivered
    assert {"name": "production_target", "arguments": {"equipment": "cas", "clear": True}} in delivered
    assert {"name": "prefer_prototype_option", "arguments": {"option": "r1:o2"}} in delivered  # #554
    assert len(delivered) == 5 and desk.mix == {"infantry_equipment": 20}
    assert any(r["what"] == "screen" and r["kind"] == "production" for r in _rows(tmp_path))
    # the order kinds the desk sends all have a live route or a special case
    for name in ("diplomacy_steer", "production_target", "prefer_prototype_option", "answer_events",
                 "pick_focus"):
        assert isinstance(live_routes.route(name), live_routes.Live), name


def test_477_delivery_is_a_route_per_kind_and_only_the_routed_kinds_change(tmp_path):
    view = {"projects": [{"prototype_choices": [{"reward": "r1", "options": ["o1", "o2"]}]}],
            "lines": []}
    posted = []

    def command(order):
        posted.append(order)
        return SimpleNamespace(channel="command", ok=True, text="posted")

    mod = []
    routes = decisions.routes_for(lambda o: mod.append(o), command, use_command=["prototypes"])
    assert routes["prototypes"] is command and routes["production"] is not command
    desk, _, delivered = make_desk(
        tmp_path, [{"options": {"r1": "o1"}}, {"mix": {"fighter": 4}}],
        settings="focus=game_ai,events=game_ai,diplomacy=game_ai", look=lambda v, i: view,
        routes={"prototypes": command})
    desk.month()
    while desk.step():
        pass
    assert posted == [{"name": "prefer_prototype_option", "arguments": {"option": "r1:o1"}}]
    assert delivered == [{"name": "production_target", "arguments": {"equipment": "fighter",
                                                                     "factories": 4}}]
    assert any(r.get("channel") == "command" for r in _rows(tmp_path))
    with pytest.raises(decisions.DecisionError):
        decisions.routes_for(lambda o: None, None, use_command=["focus"])     # no DLL: refused
    with pytest.raises(decisions.DecisionError):
        decisions.routes_for(lambda o: None, command, use_command=["battle"])
    assert set(decisions.COMMAND_CLASSES) == set(decisions.KINDS)


def test_477_the_desk_keeps_to_its_hourly_budget(tmp_path):
    clock = [0.0]
    desk, asked, _ = make_desk(tmp_path, [None] * 10, settings="all=game_ai,focus=llm",
                               clock=lambda: clock[0], calls_per_hour=2)
    desk.feed([line("1936-01-02", "focus|tag=GER|id=a")])
    assert desk.step() and desk.step()                   # two failures, asked again each time
    assert desk.step() is False and len(asked) == 2      # the third waits for the hour
    clock[0] = 3601
    assert desk.step() is True


def test_477_the_wiring_starts_the_desk_only_with_an_llm_kind_and_the_live_channel(tmp_path):
    from hoi4_harness import cli

    said: list[str] = []
    args = SimpleNamespace(decide="all=game_ai", live_channel=True, chat_model="haiku",
                           plan_model="sonnet")
    assert cli._start_decisions(args, "GER", None, None, None, None, tmp_path, tmp_path, None, [], None,
                                said.append) is None
    assert json.loads((tmp_path / decisions.SETTINGS_FILE).read_text())["settings"]["focus"] == "game_ai"
    args.decide, args.live_channel = "focus=llm", False
    assert cli._start_decisions(args, "GER", None, None, None, None, tmp_path, tmp_path, None, [], None,
                                said.append) is None
    assert any("need the live channel" in s for s in said)
    assert focus_steer.deliver_pick is not None
