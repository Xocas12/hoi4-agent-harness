"""#929 clause 1: an event's option weights go to the game in one post, and every steer variable
of a harness country is made at once, so later posts do not move the mailbox cells.

In livechecks B3 each option weight was one post (184 to 194 a country, about 0.8 s each), and 29
of GER's 31 channel re-finds came within a second of one: the post made a new country variable.
"""

from __future__ import annotations

from hoi4_harness import baked, mb_ops, memchannel, steer_make
from hoi4_harness import event_steer as E
from hoi4_harness import steer_patch as sp
from hoi4_harness.fakememgame import Country, FakeMemory, ScriptVM
from test_437_answer_events_live import live, order, rows  # noqa: F401 - the fixture


def _want(row, step, kind=2):
    return {"name": "answer_events", "arguments": {"kind": kind, "row": row, "step": step}}


def test_929_an_events_option_weights_go_in_one_post():
    got = sp.batch([_want(101, "forbid"), _want(100, "only"), _want(102, "forbid")])
    assert got == [{"name": "answer_events",
                    "arguments": {"kind": 2, "row": 100, "s0": 5, "s1": 2, "s2": 2,
                                  "s3": 0, "s4": 0, "s5": 0}}]
    assert mb_ops.order_to_op(got[0]) == (sp.ROWS_OP_NAME, got[0]["arguments"])
    eight = sp.batch([_want(200 + i, "clear") for i in range(8)])
    assert [(p["arguments"]["row"], "s0" in p["arguments"]) for p in eight] == [(200, True),
                                                                               (206, True)]
    assert [p["arguments"].get(f"s{i}") for p in eight[1:] for i in range(6)] == [1, 1, 0, 0, 0, 0]
    apart = sp.batch([_want(10, "only"), _want(12, "forbid"), _want(13, "forbid", kind=1)])
    # sorted by kind and row; a run of one stays the want post it was
    assert apart == [_want(13, "forbid", kind=1), _want(10, "only"), _want(12, "forbid")]
    assert sp.batch([_want(5, "more"), _want(5, "only")]) == [_want(5, "only")]  # later stands


def _registers(vm, country, args):
    schema = next(op for op in sp.LIVE_OPS if op.name == "want_rows").args_schema
    for i, arg in enumerate(schema):
        vm.set(country, f"llmb_mb_a{i}", args[arg.name])
    vm.set(country, "llmb_mb_ok", 1)


def test_929_the_rows_op_weighs_each_option_as_the_single_posts_did(live):  # noqa: F811
    posts, _ = E.live_orders(order({"t.1": 2}), live.index, "GER")
    singles = ScriptVM(FakeMemory(), [sp.dispatch_text(live.catalog)])
    ger1 = singles.countries["GER"] = Country("GER")
    for post in posts:
        a = post["arguments"]
        for var, value in (("llmb_mb_a0", a["kind"]), ("llmb_mb_a1", a["row"]),
                           ("llmb_mb_a2", a["step"]), ("llmb_mb_ok", 1)):
            singles.set(ger1, var, value)
        singles.run("GER", sp.DISPATCH_EFFECT)
    batched = sp.batch(posts)
    assert len(posts) == 3 and len(batched) == 1
    vm = ScriptVM(FakeMemory(), [sp.dispatch_text(live.catalog),
                                 f"llmb_test_rows = {{ {sp.rows_body('GER', {})} }}"])
    ger = vm.countries["GER"] = Country("GER")
    _registers(vm, ger, batched[0]["arguments"])
    vm.run("GER", "llmb_test_rows")
    one = rows(live.index, "t.1")
    for n in (1, 2, 3):
        var = sp.variable("event", one[n])
        assert vm.get(ger, var) == singles.get(ger1, var)
    assert [vm.get(ger, sp.variable("event", one[n])) for n in (1, 2, 3)] == [1, 4, 1]
    # the cells are put back: the ack line echoes the post as it was sent
    assert vm.get(ger, "llmb_mb_a1") == batched[0]["arguments"]["row"]
    assert vm.get(ger, "llmb_mb_a2") == batched[0]["arguments"]["s0"]
    assert vm.get(ger, "llmb_mb_ok") == 1 and vm.unknown == []


class _Session:
    def __init__(self, ops):
        self.posts, self.ops = [], ops

    def ready(self, tag):
        return True

    def tables_for(self, tag):
        return None, {name: {} for name in self.ops}

    def deliver_order(self, tag, order, timeout_s=30.0):
        self.posts.append(mb_ops.order_to_op(order))
        return memchannel.Ack(len(self.posts), 99, (), 1, 0.1, 1)


def test_929_delivery_posts_an_answer_once_where_the_mod_has_the_rows_op(live, tmp_path):  # noqa: F811
    session = _Session({sp.OP_NAME, sp.ROWS_OP_NAME})
    delivery = baked.Delivery("GER", session, enabled=True, run_dir=tmp_path, index=live.index)
    out = delivery.deliver(order({"t.1": 2}))
    assert out.channel == "live" and out.ok and "3 option weights" in out.text
    assert [op for op, _a in session.posts] == [sp.ROWS_OP_NAME]
    old = _Session({sp.OP_NAME})                     # a mod installed before the rows op
    baked.Delivery("GER", old, enabled=True, run_dir=tmp_path / "o",
                   index=live.index).deliver(order({"t.1": 2}))
    assert [op for op, _a in old.posts] == [sp.OP_NAME] * 3


def test_929_every_steer_variable_is_made_once_and_a_standing_answer_kept(live):  # noqa: F811
    tag_rows = sp.tag_rows(live.index, "GER")
    assert tag_rows
    files = steer_make.mod_texts(live.index, "GER")
    effect = files[steer_make.effect_file("GER")]
    on_daily = files[steer_make.on_actions_file("GER")]
    mark = steer_make.stamp(live.index)
    assert f"NOT = {{ check_variable = {{ {steer_make.MADE} = {mark} }} }}" in on_daily
    assert "llm_bridge_is_harness = yes" in on_daily and steer_make.effect_name("GER") in on_daily
    vm = ScriptVM(FakeMemory(), [effect])
    ger = vm.countries["GER"] = Country("GER")
    standing = tag_rows[0].variable
    vm.set(ger, standing, 4)                         # an answer the loaded save holds
    vm.run("GER", steer_make.effect_name("GER"))
    assert vm.get(ger, standing) == 4
    made = vm.saved(ger)
    assert {i.variable for i in tag_rows} <= set(made)
    assert all(made[i.variable] == 0 for i in tag_rows if i.variable != standing)
    assert vm.get(ger, steer_make.MADE) == mark and vm.unknown == []
    assert steer_make.files(live.index, "GER", None, []) == files
