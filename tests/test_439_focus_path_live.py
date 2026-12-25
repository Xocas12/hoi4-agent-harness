"""#439 (parity 2b): set_focus_path goes live on steer_patch's wants. The live install puts
steer_patch in the mod for every LLM country; a live order becomes want posts (only / much_more
for the path, forbid for avoid, clear for what the new path drops); a plan copy of a focus file
carries the plan's flags and steer_patch's gates in one copy; the focus view shows the steer."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, focus_steer, live_routes, mb_ops, memchannel
from hoi4_harness import steer_patch as sp
from hoi4_harness.fakememgame import Country, FakeMemory, ScriptVM
from hoi4_harness.identifiers import Focus
from hoi4_harness.modcontext import script as S

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
RHINE = "GER_remilitarize_the_rhineland"


def tree() -> dict:
    """a -> (b | c) -> d; b and c exclude each other; e needs d and a."""
    return {"a": Focus("a"), "b": Focus("b", [["a"]], exclusive=["c"]),
            "c": Focus("c", [["a"]], exclusive=["b"]), "d": Focus("d", [["b", "c"]]),
            "e": Focus("e", [["d"], ["a"]]), "x": Focus("x")}


# --- clause 2: the order's path and its wants ----------------------------------------------------


def test_439_a_goal_is_its_prerequisites_then_itself_and_avoid_picks_the_other_branch():
    assert focus_steer.path_to(tree(), "e") == ["a", "b", "d", "e"]
    assert focus_steer.path_to(tree(), "e", avoid=["b"]) == ["a", "c", "d", "e"]
    with pytest.raises(focus_steer.PathError, match="cannot be reached"):
        focus_steer.path_to(tree(), "d", avoid=["b", "c"])
    path, avoid = focus_steer.order_path({"focuses": ["x"], "goal": "d", "avoid": ["b"]}, tree())
    assert path == ["x", "a", "c", "d"] and avoid == ["b"]
    with pytest.raises(focus_steer.PathError, match="no focus 'zz'"):
        focus_steer.order_path({"focuses": ["zz"]}, tree())
    with pytest.raises(focus_steer.PathError, match="both on the path and in avoid"):
        focus_steer.order_path({"focuses": ["a"], "avoid": ["a"]}, tree())


def test_439_wants_are_only_forbid_for_avoid_and_clear_for_what_the_path_drops():
    rows = {"a": 11, "b": 12, "c": 13, "d": 14}                 # x and e have no ai_will_do
    posts, wanted, left = focus_steer.wants(["a", "b", "x"], ["c"], rows, {})
    assert posts == [("c", "forbid"), ("a", "only"), ("b", "only")]
    assert wanted == {"a": "only", "b": "only", "c": "forbid"} and left == ["x"]
    # the next path: a stays (not posted again), b and c are cleared, d is raised
    posts, wanted, _ = focus_steer.wants(["a", "d"], [], rows, wanted)
    assert posts == [("b", "clear"), ("c", "clear"), ("d", "only")]
    assert wanted == {"a": "only", "d": "only"}


def test_439_a_later_live_focus_outweighs_an_older_plan_paths_flags():
    """Review of #439: the plan's flags (+1000 for its path, x0.05 for the rest) stay set in the
    game; every live path focus must still outweigh a focus of the old plan path."""
    from test_417_steer_patch import weight

    text = ("focus_tree = { id = t focus = { id = old ai_will_do = { base = 1 } } "
            "focus = { id = new ai_will_do = { base = 1 } } }")
    composed, _ = focus_steer.compose(text, {"old": 1, "new": 2}, {"old": 0})
    vm = ScriptVM(FakeMemory())
    c = vm.countries["GER"] = Country("GER")
    for flag in ("llmb_focus_plan", "llmb_focus_old"):
        c.flags.add(flag)
    posts, _wanted, _ = focus_steer.wants(["x0", "new"], [], {"x0": 3, "new": 2}, {})
    step = dict(posts)["new"]
    vm.set(c, sp.variable("focus", 2), sp.step_number(step))
    old = weight(vm, c, _focus_block(composed, "old"))
    new = weight(vm, c, _focus_block(composed, "new"))
    assert new > 10 * old, (old, new)


def test_439_a_named_focus_closes_its_exclusions_for_the_goal():
    path, _ = focus_steer.order_path({"focuses": ["b"], "goal": "d"}, tree())
    assert path == ["b", "d"]
    with pytest.raises(focus_steer.PathError, match="closed"):
        focus_steer.order_path({"focuses": ["b"], "goal": "c"}, tree())


class FakeSession:
    """The Session surface deliver_live uses: run_dir, mod_dir, index, tables_for, post."""

    def __init__(self, tmp: Path, rows: dict[str, int], ok: int = 1, fail_at: int | None = None):
        self.run_dir = tmp / "run"
        self.mod_dir = tmp / "mod"
        self.mod_dir.mkdir(parents=True, exist_ok=True)
        table = [["focus", r, f] for f, r in rows.items()] + [["event", 5, "e.1#1"]]
        (self.mod_dir / sp.ROWS_FILE).write_text(json.dumps({"tags": {"GER": table}}), encoding="utf-8")
        self.index = SimpleNamespace(focuses_for=lambda tag: tree())
        self.posts: list[tuple[str, str, dict]] = []
        self.ok, self.fail_at = ok, fail_at

    def ready(self, tag):
        return True

    deliver_order = memchannel.Session.deliver_order      # the real one, on the fake's state

    def tables_for(self, tag):
        return None, {sp.OP_NAME: {"op": 90, "args": []}}

    def post(self, tag, op_name, args, timeout_s=30.0):
        self.posts.append((tag, op_name, args))
        bad = self.fail_at is not None and len(self.posts) == self.fail_at
        return memchannel.Ack(len(self.posts), 90, (), 2 if bad else self.ok, 0.1, 1)


@pytest.fixture(autouse=True)
def _fresh_state(monkeypatch):
    monkeypatch.setattr(focus_steer, "_STATE", {})


def _steps(session) -> list[tuple[int, int]]:
    return [(a["row"], a["step"]) for _t, op, a in session.posts if op == sp.OP_NAME]


def test_439_session_deliver_order_posts_the_wants_and_the_next_path_clears_the_old(tmp_path):
    rows = {"a": 11, "b": 12, "c": 13, "d": 14}
    session = FakeSession(tmp_path, rows)
    # the real Session.deliver_order, on the fake's state: set_focus_path never reaches order_to_op
    deliver = memchannel.Session.deliver_order
    got = deliver(session, "GER", {"name": "set_focus_path", "arguments": {"goal": "d", "avoid": ["c"]}})
    assert isinstance(got, memchannel.Ack) and got.ok == 1
    assert all(t == "GER" and a["kind"] == sp.kind_number("focus") for t, _o, a in session.posts)
    assert _steps(session) == [(13, 1), (11, 4), (12, 4), (14, 4)]   # forbid c; only a, b, d
    saved = json.loads((session.run_dir / "focus_steer_GER.json").read_text(encoding="utf-8"))
    assert saved["path"] == ["a", "b", "d"] and saved["wanted"]["c"] == "forbid"
    session.posts.clear()
    focus_steer._STATE.clear()                   # a restarted harness reads the run folder
    deliver(session, "GER", {"name": "set_focus_path", "arguments": {"focuses": ["a", "e"]}})
    assert sorted(_steps(session)) == [(12, 0), (13, 0), (14, 0)]  # a kept; b, c, d cleared
    assert "e cannot be weighed live" in focus_steer.note("GER", session.run_dir)
    # the same path again posts nothing and still acks ok
    session.posts.clear()
    got = deliver(session, "GER", {"name": "set_focus_path", "arguments": {"focuses": ["a", "e"]}})
    assert got.ok == 1 and session.posts == []
    # a fresh launch: the save may not hold a; the same order posts it again, nothing skipped
    focus_steer.reset_at_install(session.run_dir, "GER")
    focus_steer._STATE.clear()
    deliver(session, "GER", {"name": "set_focus_path", "arguments": {"focuses": ["b"]}})
    assert _steps(session) == [(11, 0), (12, 4)]
    session.posts.clear()
    focus_steer.reset_at_install(session.run_dir, "GER")
    deliver(session, "GER", {"name": "set_focus_path", "arguments": {"focuses": ["b"]}})
    assert _steps(session) == [(12, 4)]

def test_439_a_refused_want_stops_the_posts_and_keeps_what_was_set(tmp_path):
    session = FakeSession(tmp_path, {"a": 11, "b": 12, "d": 14}, fail_at=2)
    got = memchannel.Session.deliver_order(session, "GER", {"name": "set_focus_path",
                                                            "arguments": {"focuses": ["a", "b", "d"]}})
    assert got.ok == 2 and len(session.posts) == 2
    got = focus_steer.state("GER", session.run_dir)
    assert got["wanted"] == {"a": "only"} and got["incomplete"]


def _path(*focuses: str) -> dict:
    return {"name": "set_focus_path", "arguments": {"focuses": list(focuses)}}


def test_439_no_steer_install_or_no_weighable_focus_falls_back_to_the_plan(tmp_path):
    session = FakeSession(tmp_path, {"a": 11})
    (session.mod_dir / sp.ROWS_FILE).unlink()
    got = focus_steer.deliver_live(session, "GER", _path("a"))
    assert isinstance(got, memchannel.NotReady) and not got.transient and "not installed" in got.reason
    session = FakeSession(tmp_path, {"a": 11})
    focus_steer.deliver_live(session, "GER", {"name": "set_focus_path", "arguments": {"focuses": ["a"]}})
    session.posts.clear()
    got = focus_steer.deliver_live(session, "GER", _path("x"))
    assert isinstance(got, memchannel.NotReady) and not got.transient and "ai_will_do" in got.reason
    assert _steps(session) == [(11, 0)]           # the old live path does not outlast the order
    assert focus_steer.state("GER", session.run_dir) == {}


def test_439_delivery_says_which_focuses_the_game_weighs_alone(tmp_path):
    session = FakeSession(tmp_path, {"a": 11})
    delivery = baked.Delivery("GER", session, enabled=True)
    out = delivery.deliver({"name": "set_focus_path", "arguments": {"focuses": ["a", "x"]}})
    assert out.channel == "live" and out.ok
    assert "x cannot be weighed live" in out.text


# --- clause 4: the route table ------------------------------------------------------------------


def test_439_route_table_lists_set_focus_path_live_on_the_want_op():
    live_routes.refresh()
    assert live_routes.route("set_focus_path") == live_routes.Live(sp.OP_NAME)
    assert "set_focus_path" not in live_routes.HIDDEN
    op = next(o for o in sp.LIVE_OPS)
    assert "set_focus_path" in mb_ops.route_kinds(op)          # 2c appends answer_events


# --- clause 3: plan-time behaviour ----------------------------------------------------------------


def test_439_plan_time_set_focus_path_still_compiles_to_the_flags_and_takes_a_goal():
    lines = baked._focus_order({"name": "set_focus_path", "arguments": {"goal": "d"}}, tree(), ["x"])
    assert lines == ["clr_country_flag = llmb_focus_x", "set_country_flag = llmb_focus_a",
                     "set_country_flag = llmb_focus_b", "set_country_flag = llmb_focus_d",
                     "set_country_flag = llmb_focus_plan"]
    plan = {"rules": [{"id": "r", "do": [{"name": "set_focus_path", "arguments": {"goal": "d"}}]}]}
    assert baked._focus_ids(plan, tree()) == ["a", "b", "d"]
    with pytest.raises(baked.PlanError, match="live only"):
        baked._focus_order({"name": "set_focus_path", "arguments": {"avoid": ["a"]}}, tree(), [])


# --- clause 5: the focus view ---------------------------------------------------------------------


def test_439_focus_view_shows_the_steer_in_force(tmp_path, monkeypatch):
    from hoi4_harness import focus_info

    monkeypatch.setattr(focus_info, "view", lambda index, tag, ident, done, current: {"view": "focus"})
    view = baked.focus_view(None, "GER", tmp_path)
    assert view(None, [])["steer"]["live"] is None
    (tmp_path / "focus_steer_GER.json").write_text(json.dumps(
        {"path": ["a", "b"], "avoid": ["c"], "wanted": {"a": "only", "b": "much_more", "c": "forbid"},
         "unsteerable": ["x"]}), encoding="utf-8")
    focus_steer._STATE.clear()                   # as a restarted harness: read from the run folder
    steer = view(None, [])["steer"]
    assert steer["path"] == ["a", "b"] and steer["weights"]["c"] == "forbid"
    assert steer["avoid"] == ["c"] and steer["not_weighed"] == ["x"]


# --- clause 1 and 3 on the real install -----------------------------------------------------------


@pytest.fixture(scope="module")
def ger():
    if not INSTALL.exists():
        pytest.skip("needs the HOI4 install (read only)")
    channel = baked.offline_channel(INSTALL, "GER")
    return SimpleNamespace(index=channel.index, channel=channel, catalog=sp.build(channel.index))


def _focus_block(text: str, focus: str) -> list:
    """The parsed ai_will_do of ``focus`` in a focus file's text."""
    for t_open, t_close in focus_steer._blocks(text, 0, len(text), "focus_tree"):
        for f_open, f_close in focus_steer._blocks(text, t_open + 1, t_close, "focus"):
            if focus_steer._value(text, f_open + 1, f_close, "id") == focus:
                a, b = focus_steer._blocks(text, f_open + 1, f_close, "ai_will_do")[0]
                return S.parse(text[a + 1:b])
    raise AssertionError(focus)


def _weigh(block: list, var: str, value: int) -> float:
    from test_417_steer_patch import weight

    vm = ScriptVM(FakeMemory())
    country = vm.countries["GER"] = Country("GER")
    vm.set(country, var, value)
    return weight(vm, country, block)


def test_439_live_install_puts_steer_patch_in_before_the_op_files_and_gates_a_plan_copy(ger, tmp_path,
                                                                                       monkeypatch):
    monkeypatch.setattr(sp, "_BOUND", {})
    item = sp.lookup(ger.index, "focus", RHINE)
    rel = item.file
    # a plan's focus copy is already there (focus_steer's header, flags only)
    refused: list[str] = []
    files = baked._focus_files(ger.index, "GER", [RHINE], refused)
    assert rel in files and not focus_steer.gated(files[rel])     # steer not installed yet: flags only
    (tmp_path / rel).parent.mkdir(parents=True)
    (tmp_path / rel).write_text(files[rel], encoding="utf-8")
    order = []
    real = mb_ops.install_live

    def install_live(*a, **k):
        order.append(("ops", sp.bound()))
        return real(*a, **k)

    monkeypatch.setattr(mb_ops, "install_live", install_live)
    written = baked.install_live_for(tmp_path, "GER", ger.channel)
    assert order == [("ops", True)]                       # the want op had its leaf when compiled
    assert (tmp_path / sp.DISPATCH_FILE) in written and sp.bound()
    rows = json.loads((tmp_path / sp.ROWS_FILE).read_text(encoding="utf-8"))
    from hoi4_harness.playset_files import STAMP_KEY, STAMPED, playset_stamp

    assert rows[STAMP_KEY] == playset_stamp(ger.index.playset) and sp.ROWS_FILE in STAMPED
    ops = (tmp_path / mb_ops.ops_file("GER")).read_text(encoding="utf-8")
    assert f"{sp.DISPATCH_EFFECT} = yes" in ops
    # the plan's copy kept its owner and flags and got the gates in place: one copy, both patchers
    copy = (tmp_path / rel).read_text(encoding="utf-8")
    assert copy.startswith(baked.FOCUS_HEADER) and "llmb_focus_plan" in copy
    assert item.variable in copy
    block = _focus_block(copy, RHINE)
    assert _weigh(block, item.variable, 4) >= 10_000 * _weigh(block, item.variable, 0)
    assert _weigh(block, item.variable, 1) == 0
    # a second country's install keeps the first one's copies (the tags are the op files present)
    baked._install_steer(tmp_path, "ITA", ger.index)
    assert (tmp_path / rel).exists() and sp.owned(tmp_path / sp.DISPATCH_FILE)
    assert set(json.loads((tmp_path / sp.ROWS_FILE).read_text(encoding="utf-8"))["tags"]) == {"GER", "ITA"}


def test_439_a_plan_copy_composes_over_steer_patchs_and_a_dropped_one_goes_back(ger, tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "_BOUND", {})
    sp.install(tmp_path, ger.index, ["GER"])
    rel = sp.lookup(ger.index, "focus", RHINE).file
    assert sp.owned(tmp_path / rel)
    compiled = baked.Compiled(files={}, refused=[], index=ger.index)
    files = baked._focus_files(ger.index, "GER", [RHINE], compiled.refused)
    assert focus_steer.gated(files[rel]) and "llmb_focus_plan" in files[rel]
    compiled.files.update(files)
    baked._install(compiled, tmp_path, "GER")
    text = (tmp_path / rel).read_text(encoding="utf-8")
    assert text.startswith(baked.FOCUS_HEADER) and not any("steered by" in r for r in compiled.refused)
    # the gates on a composed copy are exactly steer_patch's over focus_steer's patch
    source = sp.source_files(ger.index, "focus")[rel].read_text(encoding="utf-8-sig")
    flags, _ = focus_steer.patch(source, {RHINE: 0})
    rows = focus_steer.gate_rows(ger.index, rel)
    assert files[rel] == baked.focus_header("GER") + sp.patch_text("focus", flags, rows)[0]
    # the next plan drops the path: steer_patch's gated copy goes back, not the bare original
    empty = baked.Compiled(files={}, refused=[], index=ger.index)
    baked._install(empty, tmp_path, "GER")
    assert sp.owned(tmp_path / rel) and focus_steer.gated((tmp_path / rel).read_text(encoding="utf-8"))
