"""scripts/clock_hold_check.py: the rehearsal check for #481 (where a hold landed) and #545 (what a
look under a hold got). A made-up session whose numbers are known by construction."""

from __future__ import annotations

import importlib.util
import json
import time
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "clock_hold_check.py"
spec = importlib.util.spec_from_file_location("clock_hold_check", SCRIPT)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

T0 = time.mktime((2026, 12, 25, 14, 0, 0, 0, 0, -1))


def session(tmp_path, *, hold_hour="1939.09.09.19", decided_hour="1939.09.09.19", held_ms=120,
            look=None, peek_hours=None):
    """One plan cycle: Katowice changes hands at 1939.09.09.18, the hold lands at ``hold_hour``."""
    log = tmp_path / "game.log"
    log.write_text(
        "[14:00:00][1939.09.09.17]: nothing\n"
        "[14:00:01][1939.09.09.18]: LLMB|v5|ctl|state=83|to=GER|from=POL\n"
        "[14:00:02][1939.09.09.19]: nothing\n", encoding="utf-8")
    rows = [
        {"ts": T0 + 1.2, "kind": "clock_hold", "step": "begin", "early": True, "pre_ms": 12,
         "post_ms": held_ms - 60, "held_ms": held_ms, "hour": hold_hour},
        {"ts": T0 + 1.3, "kind": "wake", "idents": ["ctl|POL|GER|83"], "hour": "1939.09.09.18"},
        {"ts": T0 + 1.5, "kind": "plan_start", "hour": hold_hour, "date": "1939.09.09"},
    ]
    if peek_hours is not None:
        y, m, d, h = hold_hour.split(".")
        rows += [{"ts": T0 + 3, "kind": "clock_hold", "step": "peek", "hour": hold_hour},
                 {"ts": T0 + 4, "kind": "clock_hold", "step": "peek_end", "seconds": 0.9,
                  "hour": f"{y}.{m}.{d}.{int(h) + peek_hours:02d}"}]
    if look is not None:
        rows.append({"ts": T0 + 4.5, "kind": "looks", "role": "chat", "looks": [look]})
    rows += [{"ts": T0 + 30, "kind": "decided", "hour": decided_hour, "date": "1939.09.09", "seconds": 28},
             {"ts": T0 + 40, "kind": "clock_hold", "step": "end"}]
    timeline = tmp_path / "timeline.jsonl"
    timeline.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return [str(timeline), str(log)]


LIVE = {"what": "states 83", "live": True, "s": 0.3, "as_of": "game hour 1939.09.09.20 (live)"}


def test_481_check_a_hold_within_the_hour_and_a_live_look_pass(tmp_path, capsys):
    argv = session(tmp_path, look=LIVE, peek_hours=1, decided_hour="1939.09.09.20")
    assert check.main([*argv, "--max-lag", "1", "--max-post-ms", "150", "--min-live", "0.9"]) == 0
    out = capsys.readouterr().out
    assert "within 1 h: 1 of 1" in out and "looks under a hold: 1, live 1" in out
    assert "1 of 1" in out.splitlines()[1]                         # the look's own hour is not a late landing
    summary = check.report(check.analyse(Path(argv[0]), Path(argv[1])))
    assert summary["lag_max"] == 1 and summary["post_ms_p90"] == 60 and summary["held_ms_p90"] == 120
    assert summary["held_share"] > 0.9


def test_481_check_negative_a_late_hold_fails(tmp_path, capsys):
    argv = session(tmp_path, hold_hour="1939.09.10.04", decided_hour="1939.09.10.04", held_ms=714)
    assert check.main([*argv, "--max-lag", "1"]) == 1
    assert "landed 10 game hours after its trigger (limit 1)" in capsys.readouterr().out
    assert check.main([*argv, "--max-post-ms", "150"]) == 1
    assert "acknowledged 654 ms after the trigger" in capsys.readouterr().out


def test_481_check_negative_a_cycle_that_moved_without_a_look_fails(tmp_path, capsys):
    argv = session(tmp_path, decided_hour="1939.09.09.23")
    assert check.main([*argv, "--max-lag", "1"]) == 1
    assert "1 cycles moved between plan_start and decided" in capsys.readouterr().out
    # more hours than the cycle's looks let run is still a move
    argv = session(tmp_path, decided_hour="1939.09.09.23", peek_hours=1, look=LIVE)
    assert check.main([*argv, "--max-lag", "1"]) == 1


def test_481_check_negative_a_look_that_failed_silently_fails(tmp_path, capsys):
    silent = {"what": "states 83", "live": False, "s": 0.0, "as_of": None}
    assert check.main([*session(tmp_path, look=silent), "--min-live", "0"]) == 1
    assert "1 looks under a hold failed without an as-of" in capsys.readouterr().out
    saved = {"what": "states 83", "live": False, "s": 0.0, "as_of": "the save of 1939-09-01 (not live)"}
    assert check.main([*session(tmp_path, look=saved), "--min-live", "0"]) == 0     # said so: allowed
    assert check.main([*session(tmp_path, look=saved), "--min-live", "0.9"]) == 1   # but not live
