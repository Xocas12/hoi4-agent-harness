"""Track 3 call sites: the hourly plan hook, the delivery fallback, and the world tree built from
the session's own save read (docs/baked-plan.md, docs/world-file-design.md)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, memchannel, modgen
from test_baked_plan import FakeChannel

RULE = {"id": "open", "when": {"always": True},
        "do": [{"name": "set_ai_directive", "arguments": {"directive": "protect", "target": "FIN"}}]}


def _install(mod: Path, tag: str) -> None:
    compiled = baked.compile_plan({"rules": [RULE]}, tag, FakeChannel(), ("GER",))
    baked.install(compiled, mod, tag)


def test_two_countries_share_one_hourly_hook_and_uninstall_restores_the_stub(tmp_path):
    mod = tmp_path / "llm_bridge"
    _install(mod, "SOV")
    _install(mod, "GER")
    _install(mod, "SOV")                      # a reinstall adds no second branch
    hook = (mod / modgen.HOURLY_PLAN_PATH).read_text(encoding="utf-8")
    assert hook.count("llm_bridge_plan_rules_SOV = yes") == 1
    assert hook.count("llm_bridge_plan_rules_GER = yes") == 1
    for tag in ("GER", "SOV"):
        assert f"if = {{ limit = {{ is_ai = yes tag = {tag} }}" in hook
    baked.uninstall(mod, "SOV")
    hook = (mod / modgen.HOURLY_PLAN_PATH).read_text(encoding="utf-8")
    assert "SOV" not in hook and "llm_bridge_plan_rules_GER = yes" in hook
    baked.uninstall(mod, "GER")
    assert (mod / modgen.HOURLY_PLAN_PATH).read_text(encoding="utf-8") == modgen.hourly_plan_stub()


def test_say_rules_install_and_uninstall_with_the_plan(tmp_path):
    mod = tmp_path / "llm_bridge"
    plan = {"rules": [RULE], "says": [{"id": "warn", "to": "person", "text": "Stay out of Finland.",
                                       "when": {"always": True}}]}
    compiled = baked.compile_plan(plan, "SOV", FakeChannel(), ("GER",))
    assert compiled.says == ["warn"] and compiled.say_files
    written = baked.install(compiled, mod, "SOV")
    say_paths = [mod / rel for rel in compiled.say_files]
    assert all(p.exists() for p in say_paths) and set(say_paths) <= set(written)
    baked.uninstall(mod, "SOV")
    assert not any(p.exists() for p in say_paths)


# --- delivery ---------------------------------------------------------------------------------


class Live:
    def __init__(self, result, ready=True):
        self.result, self.is_ready, self.sent = result, ready, []

    def ready(self, tag):
        return self.is_ready

    def deliver_order(self, tag, order, timeout_s=30.0):
        self.sent.append((tag, order))
        return self.result


ORDER = {"name": "change_law", "arguments": {"law": "war_economy"}}


@pytest.mark.parametrize("result,channel,pending", [
    (memchannel.Ack(1, 7, (), 1, 0.4, 1), "live", False),
    (memchannel.Ack(1, 7, (), 2, 0.4, 1), "plan", False),          # a guard said no
    (memchannel.Ack(1, 7, (), 0, 0.4, 1), "plan", False),          # unknown op
    (memchannel.Timeout(1, 7, 30.0, retracted=True), "plan", False),
    (memchannel.Timeout(1, 7, 30.0, retracted=False), "live", True),   # may still run: no fallback
    (memchannel.NotReady("no op"), "plan", False),
])
def test_deliver_falls_back_only_when_the_order_cannot_have_run(tmp_path, result, channel, pending):
    live = Live(result)
    delivery = baked.Delivery("SOV", live, enabled=True, run_dir=tmp_path)
    out = delivery.deliver(ORDER)
    assert (out.channel, out.pending) == (channel, pending)
    assert live.sent == [("SOV", ORDER)]
    assert ("next launch" in out.text) == (channel == "plan")
    assert (tmp_path / baked.DELIVER_LOG).read_text(encoding="utf-8").count("\n") == 1


def test_deliver_uses_the_plan_while_the_channel_is_off_or_not_ready(tmp_path):
    live = Live(memchannel.Ack(1, 7, (), 1, 0.4, 1), ready=False)
    for delivery, why in ((baked.Delivery("SOV", live, enabled=False), "off"),
                          (baked.Delivery("SOV", None, enabled=True), "not attached"),
                          (baked.Delivery("SOV", lambda: live, enabled=True), "finding its cells")):
        out = delivery.deliver(ORDER)
        assert out.channel == "plan" and why in out.text
    assert live.sent == []


def test_a_rule_delivered_live_is_kept_but_not_compiled_again(tmp_path):
    delivery = baked.Delivery("SOV", Live(memchannel.Ack(1, 7, (), 1, 0.4, 1)), enabled=True)
    kept, results = baked.deliver_rule(delivery, RULE)
    assert kept["delivered"] == "live" and results[0].live
    compiled = baked.compile_plan({"rules": [kept]}, "SOV", FakeChannel(), ("GER",))
    assert compiled.live == ["open"] and compiled.rules == []
    assert not baked.live_eligible({**RULE, "every_weeks": 2})
    assert not baked.live_eligible({**RULE, "when": {"at_war": True}})


# --- the world tree from the session's own read -----------------------------------------------


def test_gamesight_builds_the_tree_from_its_own_read_with_no_second_parse(tmp_path, monkeypatch):
    from hoi4_harness import world as W
    from hoi4_harness import world_public as WP
    from hoi4_harness.types import GameState
    from orders_helpers import load_layer, write_grid_game
    from test_world_file import full_save, log_lines, with_ledger

    root = tmp_path / "game"
    layer = load_layer(write_grid_game(root))
    saves = tmp_path / "save games"
    saves.mkdir()
    (saves / "autosave.hoi4").write_text(with_ledger(full_save()), encoding="utf-8")
    log = tmp_path / "game.log"
    log.write_text(log_lines(), encoding="utf-8")
    counts = {"public": 0, "own": 0}
    real_public, real_own = WP.read, W.read_world

    def public(path, *a, **k):
        counts["public"] += 1
        return real_public(path, *a, **k)

    def own(path, *a, **k):
        counts["own"] += 1
        return real_own(path, *a, **k)

    monkeypatch.setattr(WP, "read", public)
    monkeypatch.setattr(W, "read_world", own)
    observer = W.WorldObserver("SWE", saves, layer=layer, others=("GER",))
    state = GameState(country="SWE", date="1936-03-05")
    watch = WP.WorldWatch(saves, root, "GER", me="SWE",
                          own=lambda path: (observer.refresh(state), "")[1],
                          observer=lambda: observer)
    sight = baked.GameSight(watch, own=SimpleNamespace(observer=observer))
    sight.wire_tree(tmp_path / "tree", game_dir=root, log_path=log, save_dir=saves, run_dir=tmp_path)
    assert watch.check(settle_seconds=0)
    assert counts == {"public": 1, "own": 1}         # one read per reader, the tree added none
    assert sight.tree is not None and sight.tree.save_reads == 0
    assert sight.tree_error is None, sight.tree_error
    assert (tmp_path / "tree" / "INDEX.md").read_text(encoding="utf-8").startswith("# World file")
    assert (tmp_path / "tree" / "reference" / "orders.md").exists()
    sight.on_log_lines(log_lines(day="1936.03.06").splitlines())
    assert counts == {"public": 1, "own": 1}
