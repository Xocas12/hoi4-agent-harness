"""#496 live probe (rehearsal 9): the sight query against a running game, through the same code a
responder uses (memchannel.Session, world_sight.LiveSight). Read-only for the game: the sight ops
only log.

Opt-in: ``HOI4_SIGHT_PROBE=1`` plus the rig's paths (docs/live-sight.md, "Rehearsal 9 check");
skipped otherwise. Never on the person's own game unless they ask for it.

What it checks: "who holds Minsk and how many divisions are there" (or ``HOI4_PROBE_STATE``) is
answered with a controller and division counts within 5 s of the post, with an as-of under 5 s; the
state's controller agrees with the owner sweep posted right after (two independent reads of the
same game hour); a country look answers; error.log gained no line naming the sight file or a
``var:llmb_mb_a`` scope. The answer is printed for the person to compare with the screen.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("HOI4_SIGHT_PROBE") != "1",
                                reason="live probe: set HOI4_SIGHT_PROBE=1 and the rig's paths")

from hoi4_harness import baked, memchannel, world_sight  # noqa: E402


def _env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} not set (docs/live-sight.md, Rehearsal 9 check)")
    return value


@pytest.fixture(scope="module")
def rig():
    mod = Path(_env("HOI4_PROBE_MOD"))
    tag = os.environ.get("HOI4_PROBE_TAG", "GER").upper()
    log = Path(_env("HOI4_PROBE_LOG"))
    session = memchannel.Session.start(
        pid=int(_env("HOI4_PROBE_PID")), pid_files=[Path(_env("HOI4_PROBE_PIDS"))],
        save=Path(_env("HOI4_PROBE_SAVE")), game_log=log, tags=[tag], mod_dir=mod,
        run_dir=Path(_env("HOI4_PROBE_RUN")), cache_dir=Path(_env("HOI4_PROBE_PIDS")).parent)
    deadline = time.monotonic() + 600
    while not session.ready(tag) and time.monotonic() < deadline:
        session.poll()
        time.sleep(0.05)
    assert session.ready(tag), session.status(tag)
    index = baked.offline_channel(Path(_env("HOI4_PROBE_GAME")), tag).index

    def post(name, args, timeout_s):
        return session.post(tag, name, args, timeout_s=timeout_s)

    sight = world_sight.LiveSight(tag, post, session.channels[tag].sight, index=index)
    return {"session": session, "tag": tag, "sight": sight, "error_log": log.with_name("error.log")}


def _errors_since(path: Path, start: int) -> list[str]:
    if not path.exists():
        return []
    with open(path, "rb") as fh:
        fh.seek(start)
        text = fh.read().decode("utf-8", "replace")
    return [line for line in text.splitlines() if re.search(r"llm_bridge_sight|var:llmb_mb_a", line)]


def test_496_who_holds_minsk_and_how_many_divisions(rig):
    state = os.environ.get("HOI4_PROBE_STATE", "206")          # Minsk on 1.20
    errors = rig["error_log"]
    start = errors.stat().st_size if errors.exists() else 0
    began = time.monotonic()
    out = rig["sight"].look(state)
    took = time.monotonic() - began
    print(json.dumps({"took_s": round(took, 2), **out}, default=str, indent=1))
    assert out.get("source", "").startswith("live query"), out
    assert took < 5.0, took
    ago = float(re.search(r"asked the game ([\d.]+) s ago", out["as_of"]).group(1))
    assert ago < 5.0, out["as_of"]
    (row,) = out["states"]
    assert re.fullmatch(r"[A-Z][A-Z0-9]{2}", row["controller"] or ""), row
    assert isinstance(row["divisions"]["yours"], int), row
    world = rig["sight"].look("map")
    assert world["complete"], world
    block = rig["session"].channels[rig["tag"]].sights[-1]
    own = [line for line in block["lines"] if f"|own|state={row['state']}|" in line]
    assert own and f"ctl={row['controller']}" in own[0], (own, row)
    assert _errors_since(errors, start) == []


def test_496_a_country_look_answers(rig):
    other = os.environ.get("HOI4_PROBE_OTHER", "SOV")
    out = rig["sight"].look(other)
    print(json.dumps(out, default=str, indent=1))
    assert out["country"]["tag"] == other and out["country"]["stability_pct"] is not None, out
