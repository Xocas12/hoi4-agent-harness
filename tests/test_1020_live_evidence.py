"""Special projects (#1020), requests (#1028) and direct research (#1089) post without the
``unproven`` switch only on the strength of a live run whose saves show the effect. Each check is
its own test and stays red until its evidence is written in, so the gate cannot come off by
accident. A check that failed in the run goes back: its layout to ``static``, its domain to
``control_profile.UNPROVEN``."""

import json
import re
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel, control_profile

ROOT = Path(__file__).resolve().parents[1]
LAY = cmdchannel.load_layouts()["commands"]
ROWS = {r["id"]: r for r in json.loads(
    (ROOT / "docs" / "action-coverage.json").read_text(encoding="utf-8"))["rows"]}
CHECKS = {
    "projects": ("projects", ("CAttachScientistCommand", "CStartProjectCommand"), ("X1",)),
    "requests, refuse": ("diplomacy", ("CDiplomaticActionCommand",), ("D3", "D24")),
    "requests, accept": ("diplomacy", ("CDiplomaticActionCommand",), ("D3", "D24")),
    "requests, refuse a person": ("diplomacy", ("CSetAutoDiplomaticResponseCommand",), ("D34",)),
    "research": ("research", ("CSetResearchCommand",), ("R1",)),
}
DOCS = {"projects": ("control-levels.md",), "research": ("control-levels.md", "research-commands.md"),
        "diplomacy": ("control-levels.md", "llm-decisions.md", "person-requests.md")}


@pytest.mark.parametrize("check", CHECKS)
def test_1020_the_switch_comes_off_only_with_the_live_evidence_written_down(check):
    domain, commands, rows = CHECKS[check]
    if domain in control_profile.UNPROVEN:
        assert all(LAY[c]["status"] == "static" for c in commands), f"{domain} is gated: keep it static"
        return
    for name in commands:
        assert LAY[name]["status"] == "confirmed", name
        assert f"TO FILL ({check})" not in LAY[name]["evidence"], f"{name}: no live run is named yet"
        assert f"({check}): rig run" in LAY[name]["evidence"], f"{name}: write '({check}): rig run ...'"
    for doc in DOCS[domain]:
        text = (ROOT / "docs" / doc).read_text(encoding="utf-8")
        topic = "requests" if domain == "diplomacy" else domain
        assert not re.search(rf"TO FILL \({topic}", text), f"docs/{doc}: the live proof is not written in"
    for row in rows:
        assert ROWS[row]["proof"] == "live", f"{row}: still {ROWS[row]['proof']} in the coverage table"
