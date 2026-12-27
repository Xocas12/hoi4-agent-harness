"""#1105: the read-only run health report."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("runhealth", ROOT / "scripts" / "runhealth.py")
H = importlib.util.module_from_spec(spec)
spec.loader.exec_module(H)


def _write(path, rows, tail=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows) + tail, encoding="utf-8")


def _session(run):
    s = run / "session" / "play-none-vs-fra-rus"
    s.mkdir(parents=True)
    (s / "session.json").write_text(json.dumps({"ais": ["FRA", "RUS"], "started": 1000.0}))
    (run / "soak.json").write_text(json.dumps({"legs": [{"n": 1, "why": "the game exited at x"}]}))
    (run / "play-ai-leg1.out").write_text("FRA's chat responder exited (exit code 3). Restarting\n")
    ok = {"error": False, "timed_out": False}
    _write(s / "fra" / "usage.jsonl", [{"ts": 1060.0, **ok},
                                       {"ts": 1120.0, "error": True, "timed_out": False},
                                       {"ts": 1180.0, "error": True, "timed_out": True},
                                       {"ts": 1720.0, **ok}], tail='{"ts": 17')       # being written
    _write(s / "fra" / "timeline.jsonl", [
        {"ts": 1060.0, "date": "1936-01-01", "kind": "decided"},
        {"ts": 1720.0, "date": "1936-03-01", "kind": "chat_reply", "timed_out": False}])
    _write(s / "fra" / "memchannel.jsonl", [
        {"kind": "attached"}, {"kind": "ready"},
        {"kind": "post", "echo": True}, {"kind": "ack", "echo": True, "ok": 1},
        {"kind": "post", "echo": False}, {"kind": "ack", "echo": False, "ok": 1},
        {"kind": "post", "echo": False}, {"kind": "ack", "echo": False, "ok": 2},
        {"kind": "post", "echo": False},
        {"kind": "state", "was": "ready", "state": "detached", "reason": "the game exited"}])
    (s / "fra" / "startup.json").write_text(json.dumps({"starts": [{}, {}]}))
    _write(s / "rus" / "memchannel.jsonl", [{"kind": "state", "state": "backoff", "reason": "no beacon"}])
    (s / "rus" / "chat.out").write_text("live channel RUS: attached to PID 1 (2 s after)\n")
    _write(s / "rus" / "usage.jsonl", [{"ts": 1100.0, "error": True, "timed_out": False}])
    return s


def _part(text, tag):
    return text.split(f"== {tag}")[1].split("\n== ")[0]


def test_1105_calls_gaps_channel_orders_and_restarts_per_country(tmp_path):
    session = _session(tmp_path)
    fra = _part(H.report(session), "FRA")
    assert "model calls: 4, errors 1, timeouts 1" in fra
    assert "11.0 real min, 60 game days" in fra
    assert "last chat reply: " in fra and "game 1936-03-01" in fra
    assert "attached 1 time(s), ready 1 time(s), dropped from ready 1 time(s)" in fra
    assert "posted 3, acknowledged ok=1 1, refused by the game (ok=2) 1, no ack 1" in fra
    assert "(restarts 1;" in fra and "responder ending 1" in fra


def test_1105_a_country_that_never_attached_is_said_to_be_never_connected(tmp_path):
    rus = _part(H.report(_session(tmp_path)), "RUS")
    assert "NEVER CONNECTED" in rus and "no beacon" in rus and "NO successful model call" in rus
    assert "last chat reply: none" in rus


def test_1105_a_soak_run_folder_is_taken_and_nothing_is_written(tmp_path, capsys):
    _session(tmp_path)
    before = {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*") if p.is_file()}
    assert H.main([str(tmp_path)]) == 0
    assert "soak: 1 leg(s) ended; leg 1: the game exited at x" in capsys.readouterr().out
    assert {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*") if p.is_file()} == before
    assert H.main([str(tmp_path / "nothing")]) == 2
