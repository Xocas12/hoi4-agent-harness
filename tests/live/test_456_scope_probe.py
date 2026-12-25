"""#456 live probe: ops 13 and 14 in their scope form, op 24 per province, posted through the
mailbox to a running game.

Only in the rehearsal rig (docs/live-channel.md, "Scope arguments"), with an install made with
``HOI4_MB_SCOPE_ARGS=1``. Opt-in: ``HOI4_SCOPE_PROBE=1`` plus the rig's paths; skipped otherwise.
It posts through the same code a responder uses (memchannel.Session, deliver_order) and sends the
game nothing else.

What it checks, per op: the ack is ok=1 (op 14's is set inside ``var:llmb_mb_a0``'s scope, past
the slot guard, right before its marker), the click line carries the posted id
(``click|o13|a0=<state>``, ``click|o14|a0=<state>``; op 24's is a per-province nonce), and
error.log gained no line naming the op file, a ``var:llmb_mb_a`` scope or a province. What the
order did in the game (the state's front flag, the queued buildings) is read off the next
autosave by hand: the doc says how.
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
    ops = (mod / mb_ops.ops_file(tag)).read_text(encoding="utf-8")
    if "var:llmb_mb_a0 = {" not in ops:
        pytest.fail("the installed op file was not made with HOI4_MB_SCOPE_ARGS=1")
    if "province = var:" in ops:
        pytest.fail("the installed op file puts a variable in province = (the pre-#456-fix form)")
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
           if re.search(r"llm_bridge_mb_ops|var:llmb_mb_a|llmb_mb_a\d|Province id is required", line)]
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


def test_456_construction_runs_in_the_cell_state(rig):
    state = int(_env("HOI4_PROBE_STATE"))
    building = os.environ.get("HOI4_PROBE_BUILDING", "infrastructure")
    report = _post(rig, {"name": "queue_construction",
                         "arguments": {"state": str(state), "building": building, "count": 1}},
                   14, state)
    assert report["passed"], report        # ok=1: set inside var:llmb_mb_a0, past the slot guard
    assert report["click"] and f"|click|o14|a0={state}" in report["click"][0], report
    assert report["new_error_lines"] == [], report


def test_456_province_building_stays_per_province(rig):
    province = int(_env("HOI4_PROBE_PROVINCE"))
    # the table ids are the catalog's (fortification, coastal_fortification, naval_base,
    # supply_hub), not the game's building names (bunker, ...): rehearsal 8 asked for "bunker"
    report = _post(rig, {"name": "queue_province_building",
                         "arguments": {"province": province, "building": "fortification", "count": 1}},
                   mb_ops.OP_PROVINCE_BUILDING, province)
    assert report["passed"], report        # ok=1: set right before the marker, past the slot guard
    assert report["click"], report
    assert report["new_error_lines"] == [], report
