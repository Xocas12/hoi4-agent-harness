"""#456 live probe: ops 13 and 24 in their scope form, posted through the mailbox to a running game.

Only in the rehearsal rig (docs/live-channel.md, "Scope arguments"), with an install made with
``HOI4_MB_SCOPE_ARGS=1``. Opt-in: ``HOI4_SCOPE_PROBE=1`` plus the rig's paths; skipped otherwise.
It posts through the same code a responder uses (memchannel.Session, deliver_order) and sends the
game nothing else.

What it checks, per op: the ack is ok=1 (op 24's ok=1 is set inside ``var:llmb_mb_a3``'s scope
and past a guard that reads ``province = var:ROOT.llmb_mb_a0``, so it proves both resolved), the
click line carries the posted id (``click|o13|a0=<state>``), and error.log gained no line naming
the op file or a ``var:llmb_mb_a`` scope. What the order did in the game (the state's front flag,
the bunker in the construction queue) is read off the next autosave by hand: the doc says how.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("HOI4_SCOPE_PROBE") != "1",
                                reason="live probe: set HOI4_SCOPE_PROBE=1 and the rig's paths")

from hoi4_harness import mb_ops, memchannel  # noqa: E402


def _env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} not set (docs/live-channel.md, Scope arguments)")
    return value


@pytest.fixture(scope="module")
def rig():
    mod = Path(_env("HOI4_PROBE_MOD"))
    tag = os.environ.get("HOI4_PROBE_TAG", "GER").upper()
    tables, op_table = mb_ops.load_installed(mod, tag)
    if len(op_table["province_building"]["args"]) != 4:
        pytest.fail("the installed op tables were not made with HOI4_MB_SCOPE_ARGS=1")
    log = Path(_env("HOI4_PROBE_LOG"))
    error_log = log.with_name("error.log")
    session = memchannel.Session.start(
        pid=int(_env("HOI4_PROBE_PID")), pid_files=[Path(_env("HOI4_PROBE_PIDS"))],
        save=Path(_env("HOI4_PROBE_SAVE")), game_log=log, tags=[tag], mod_dir=mod,
        run_dir=Path(_env("HOI4_PROBE_RUN")), cache_dir=Path(_env("HOI4_PROBE_PIDS")).parent)
    return {"session": session, "tag": tag, "tables": tables, "error_log": error_log}


def _post(rig, order: dict, op: int, ident: int) -> dict:
    errors = rig["error_log"]
    start = errors.stat().st_size if errors.exists() else 0
    ch = rig["session"].channels[rig["tag"]]
    report = memchannel.run_stage(rig["session"], "order", tag=rig["tag"], order=order)
    clicks = [line for line in ch.clicks if f"|click|o{op}|" in line]
    new_errors = ""
    if errors.exists():
        with open(errors, "rb") as fh:
            fh.seek(start)
            new_errors = fh.read().decode("utf-8", "replace")
    bad = [line for line in new_errors.splitlines()
           if re.search(r"llm_bridge_mb_ops|var:llmb_mb_a|llmb_mb_a\d", line)]
    report.update(op=op, id=ident, click=clicks[-1:] or None, new_error_lines=bad[:5])
    print(json.dumps(report, default=str))
    return report


def test_456_front_order_runs_in_the_cell_state(rig):
    state = int(_env("HOI4_PROBE_STATE"))
    report = _post(rig, {"name": "set_front_order", "arguments": {"state": str(state), "order": "hold"}},
                   13, state)
    assert report["passed"], report
    assert report["click"] and f"|click|o13|a0={state}" in report["click"][0], report
    assert report["new_error_lines"] == [], report


def test_456_province_building_runs_in_the_province_state(rig):
    province = int(_env("HOI4_PROBE_PROVINCE"))
    expected_state = rig["tables"].province_state(province)
    report = _post(rig, {"name": "queue_province_building",
                         "arguments": {"province": province, "building": "bunker", "count": 1}},
                   mb_ops.OP_PROVINCE_BUILDING, province)
    assert report["passed"], report        # ok=1: set inside var:llmb_mb_a3, past the province guard
    assert report["click"] and f"|click|o24|a0={province}" in report["click"][0], report
    assert report["new_error_lines"] == [], report
    report["expected_state"] = expected_state
    print(json.dumps({"province": province, "state_in_a3": expected_state}))
