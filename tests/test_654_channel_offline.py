"""#654: "LLM online" is judged on each country's live channel over the whole run.

The fixture is V1-A (2026-12-27): SOV attached, lost its channel after 11 acks and never got it
back, and the report said "no criterion lost"."""

from __future__ import annotations

import json
from pathlib import Path

from hoi4_harness import soak as SK
from hoi4_harness import soak_channel as CH
from test_654_soak import FAST
from test_1063_soak_v1 import Watched, make

V1A = json.loads((Path(__file__).parent / "fixtures" / "soak_channel_v1a.json").read_text(encoding="utf-8"))


def _append(folder, rows):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "memchannel.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("".join(json.dumps(r) + "\n" for r in rows))


def _replay(tmp_path, tags=("GER", "SOV", "ENG", "FRA")):
    records, lost = [], []
    health = CH.ChannelHealth(tmp_path, list(tags), records)
    health.start_leg(1, V1A["samples"][0][0])
    left = {tag: list(V1A["rows"][tag]) for tag in tags}
    for now, date in V1A["samples"]:
        for tag in tags:
            due = [r for r in left[tag] if r["t"] <= now]
            left[tag] = left[tag][len(due):]
            _append(tmp_path / tag.lower(), due)
            (tmp_path / tag.lower() / "live_queue.jsonl").write_text("{}\n" * V1A["queued"][tag])
        lost += health.sample(now, date)
    return health, records, lost


def test_654_v1a_sov_offline_loses_llm_online_and_is_named(tmp_path):
    health, records, lost = _replay(tmp_path)
    assert [r["tag"] for r in lost] == ["SOV"]
    sov = lost[0]
    assert sov["run_s"] >= CH.LIMIT_S and "llmb_mb_h no longer carries its name" in sov["why"]
    checks = SK.v1_verdict({"legs": [], "channel": records}, [], tmp_path, SK.Timing())["checks"]
    assert not checks["LLM online"]["ok"] and "SOV offline from" in checks["LLM online"]["detail"]
    table = "\n".join(health.table())
    assert "| SOV | **LOCATING**" in table and "| 169 |" in table and "| GER | ready |" in table


def test_654_v1a_countries_whose_refinds_recover_pass_and_are_listed(tmp_path):
    _health, records, lost = _replay(tmp_path, ("GER", "ENG", "FRA"))
    assert not lost and records and not any(r["failed"] for r in records)
    assert {"GER"} <= {r["tag"] for r in records}
    assert SK.v1_verdict({"legs": [], "channel": records}, [], tmp_path,
                         SK.Timing())["checks"]["LLM online"]["ok"]
    assert any("GER offline from" in line for line in CH.stretch_lines(records))


def _state(t, state, reason="r"):
    return {"t": t, "kind": "state", "state": state, "reason": reason}


def _drive(tmp_path, events, dates, *, queued=0):
    """``events``: {second: rows}; ``dates``: a second to the game day. One look every 20 s."""
    health = CH.ChannelHealth(tmp_path, ["GER"], [])
    health.start_leg(1, 0.0)
    lost = []
    for now in range(0, 1001, 20):
        _append(tmp_path / "ger", events.get(now, []))
        (tmp_path / "ger" / "live_queue.jsonl").write_text("{}\n" * queued)
        lost += health.sample(float(now), f"1936-01-{1 + dates(now):02d}" if dates(now) < 28 else
                              f"1936-{2 + dates(now) // 28:02d}-{1 + dates(now) % 28:02d}")
    return health, lost


def test_654_a_pause_is_not_offline_time(tmp_path):
    events = {0: [_state(0, "ready")], 100: [_state(100, "locating")]}
    _health, lost = _drive(tmp_path, events, lambda now: min(now, 100) // 20)      # paused at 100 s
    assert not lost
    _health, lost = _drive(tmp_path / "running", events, lambda now: now // 20)
    assert [r["tag"] for r in lost] == ["GER"]


def test_654_a_normal_first_attach_passes_and_a_channel_that_never_attaches_fails(tmp_path):
    events = {0: [_state(0, "waiting")], 200: [_state(200, "ready")]}
    _health, lost = _drive(tmp_path, events, lambda now: now // 20)
    assert not lost
    _health, lost = _drive(tmp_path / "never", {0: [_state(0, "waiting")]}, lambda now: now // 20)
    assert [r["tag"] for r in lost] == ["GER"] and lost[0]["run_s"] >= CH.FIRST_S


def test_654_orders_queued_and_none_acknowledged_loses_it_while_ready(tmp_path):
    events = {0: [_state(0, "ready")]}
    _health, lost = _drive(tmp_path, events, lambda now: now // 20, queued=5)
    assert lost and "5 queued" in lost[0]["why"]
    acked = {t: [{"t": t, "kind": "ack", "echo": False}] for t in range(20, 1001, 60)}
    acked[0] = [_state(0, "ready")]
    _health, lost = _drive(tmp_path / "acked", acked, lambda now: now // 20, queued=5)
    assert not lost


class Channelled(Watched):
    """The fake rig with a live channel: ready, then lost at ``drop_at`` game days."""

    def mono(self):
        return self.t

    def sleep(self, seconds):
        super().sleep(seconds)
        if self.session is None or self.dead:
            return
        if not getattr(self, "said_ready", False):
            _append(self.session / "ger", [_state(self.t, "ready")])
            self.said_ready = True
        elif self.day > 60 and not getattr(self, "said_lost", False):
            _append(self.session / "ger", [_state(self.t, "locating", "re-finding: a load?")])
            self.said_lost = True


def test_654_a_strict_run_fails_and_its_running_report_names_the_country(tmp_path):
    plan = SK.Plan(save="START.hoi4", ais=["GER"], seat=None, end_date="1940-06-01", name="t", strict=True)
    soak, game, said = make(tmp_path, plan=plan, timing=FAST)
    rig = Channelled(game.user)
    soak.driver = rig
    seen = []
    plain = rig.sleep

    def sleep(seconds):
        plain(seconds)
        report = tmp_path / "out" / SK.REPORT_FILE
        if report.is_file():
            seen.append(report.read_text(encoding="utf-8"))

    rig.sleep = sleep
    state = soak.run()
    assert state["status"] == SK.FAILED and "LLM online" in state["why"]
    running = [r for r in seen if "Running: leg 1" in r and "LLM online: GER offline from" in r]
    assert running and "| GER | **LOCATING**" in running[-1]
    assert running[-1].index("| country |") < running[-1].index("| leg |")
    assert any("LLM online LOST" in line for line in said)
    assert "- FAIL GER offline from" in (tmp_path / "out" / SK.REPORT_FILE).read_text(encoding="utf-8")
