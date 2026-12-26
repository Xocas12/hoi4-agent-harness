"""#676: a responder the watchdog starts again while the session's game keeps running keeps its
queued live orders and its live-held rules. Only a fresh launch clears them (#349)."""

from __future__ import annotations

from hoi4_harness import cli
from hoi4_harness.live_queue import LiveQueue
from hoi4_harness.live_rules import LiveRules


def _mid_game(run_dir):
    rules = LiveRules("GER", run_dir, fire=lambda rule: None, probe=lambda item, rid: None)
    rules.rules["hold_east"] = {"id": "hold_east", "when": [], "do": []}
    rules.save()
    queue = LiveQueue("GER", lambda: None, run_dir=run_dir)
    queue.put_order({"name": "send_volunteers", "target": "SPR"})
    return rules, queue


def _held(run_dir):
    return (sorted(LiveRules("GER", run_dir, fire=lambda rule: None, probe=lambda i, r: None).rules),
            len(LiveQueue("GER", lambda: None, run_dir=run_dir).pending()))


def test_676_a_restart_keeps_the_held_rule_and_the_queued_order(tmp_path):
    _mid_game(tmp_path)
    assert _held(tmp_path) == (["hold_east"], 1)
    said = []
    cli._live_reset(tmp_path, {"rules": []}, "GER", restarted=True, say=said.append)
    assert _held(tmp_path) == (["hold_east"], 1)
    assert said == ["restarted while the game runs: kept 1 queued live order(s) and 1 live-held "
                    "rule(s) (#676)"]


def test_676_a_fresh_launch_still_clears_both(tmp_path):
    _mid_game(tmp_path)
    cli._live_reset(tmp_path, {"rules": []}, "GER", restarted=False, say=lambda line: None)
    assert _held(tmp_path) == ([], 0)


def test_676_the_watchdog_restarts_with_the_restart_flag_and_the_launch_does_not(tmp_path):
    from hoi4_harness.responder_watch import BACKOFF_S
    from test_473_responder_watchdog import _cleanup, _responders, _session, _until_exited

    session, t = _session(tmp_path)
    try:
        session.start_helpers()
        _until_exited(t.procs[-1])
        (t.ctl / "mode").write_text("live")
        session.check_responders()
        t.clock.now += BACKOFF_S[0]
        session.check_responders()
        first, again = _responders(t.spawned)
        assert "--restarted" not in first[0] and again[0][-1] == "--restarted"
        args = cli.build_parser().parse_args(again[0][again[0].index("baked"):])
        assert args.restarted is True
    finally:
        _cleanup(t)
