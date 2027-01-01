"""Special projects (#1020), requests (#1028) and direct research (#1089) post without the
``unproven`` switch only on the strength of a live run whose saves show the effect, each command on
its own. A command of these domains is ``confirmed`` with its rig run written in, or ``static`` and
then no order that needs it is offered."""

import copy
import json
from pathlib import Path

import pytest

from hoi4_harness import (
    cmdchannel,
    control_profile,
    deskcmd,
    projectcmd,
    requestcmd,
    researchcmd,
    send_request,
)

ROOT = Path(__file__).resolve().parents[1]
LAY = cmdchannel.load_layouts()
COMMANDS = LAY["commands"]
ROWS = {r["id"]: r for r in json.loads(
    (ROOT / "docs" / "action-coverage.json").read_text(encoding="utf-8"))["rows"]}
PROJECTS = {c for needs in projectcmd.ORDERS.values() for c in needs}
MINE = sorted(PROJECTS | {deskcmd.ACTION, deskcmd.RESPONSE, requestcmd.ANSWER, researchcmd.RESEARCH})
#: coverage row -> the commands it stands for
LIVE_ROWS = {"D3": [deskcmd.ACTION], "D34": [deskcmd.RESPONSE], "D24": [requestcmd.ANSWER],
             "R1": [researchcmd.RESEARCH],
             "X1": ["CStartProjectCommand"], "X3": ["CStopProjectCommand"],
             "X2": ["CAttachScientistCommand", "CUnattachScientistCommand"],
             "G10": ["CRecruitScientistCommand"],
             "C7": ["CDismantleFacilityCommand", "CAbortDismantleFacilityCommand"],
             "D35": ["CAddFactionProgramCommand", "CRemoveFactionProgramCommand"],
             "D36": ["CFactionAttachScientistCommand", "CFactionUnattachScientistCommand"]}


def _seen(entry) -> bool:
    text = entry.get("evidence", "")
    return "rig run" in text and "TO FILL" not in text


@pytest.mark.parametrize("name", MINE)
def test_1020_a_command_is_confirmed_only_with_its_live_run_written_down(name):
    entry = COMMANDS[name]
    assert entry["status"] in ("static", "confirmed")
    if entry["status"] == "confirmed":
        assert _seen(entry), f"{name}: no live run is named"


def test_1020_a_hold_is_confirmed_only_with_its_live_run_written_down():
    for entry in (LAY["call_holds"]["scientists"], LAY["call_holds"]["project_start"],
                  LAY["ai_filter"]["requests"]):
        assert entry["status"] == "static" or _seen(entry)


def _project_route(tmp_path, **kw):
    return projectcmd.ProjectRoute("USA", lambda: None, tmp_path / "a.hoi4", dict, dict, **kw)


def test_1020_an_order_is_offered_by_itself_when_every_command_it_needs_is_confirmed(tmp_path):
    route, asked = _project_route(tmp_path), _project_route(tmp_path, unproven=True)
    for order, needs in projectcmd.ORDERS.items():
        assert route.offers(order) is all(COMMANDS[c]["status"] == "confirmed" for c in needs), order
        assert asked.offers(order), order


def test_1403_the_recall_is_offered_since_a_recalled_scientist_was_seen_gone(tmp_path):
    assert _project_route(tmp_path).offers("recall_scientist")
    evidence = COMMANDS["CFactionUnattachScientistCommand"]["evidence"]
    assert "gone by 09-20" in evidence and "rig run" in evidence.lower()


def test_1028_only_requests_seen_live_are_sent_without_the_switch(tmp_path):
    actions = COMMANDS[deskcmd.ACTION]["actions"]
    route = deskcmd.DiplomacyRoute("SWE", lambda order: None, lambda: None, dict)
    assert route.sendable == tuple(
        a for a, e in actions.items() if "order" not in e and e.get("status", "confirmed") == "confirmed")
    assert {"non_aggression_pact", "offer_join_faction"} <= set(route.sendable)
    sends = send_request.SendRoute("SWE", lambda: None, tmp_path / "a.hoi4", dict)
    withheld = sends.withheld(send_request.ORDER).get("request", {})
    assert set(withheld) == {k for k in send_request.KINDS if actions[k]["status"] != "confirmed"}


def test_1496_every_request_is_offered_by_itself_since_each_was_seen_live(tmp_path):
    """Rig run G3REQ: what is proven is on, and the evidence says what was not seen."""
    actions = COMMANDS[deskcmd.ACTION]["actions"]
    for name in ("docking_rights", "offer_join_faction", "join_faction"):
        assert actions[name]["status"] == "confirmed" and "G3REQ" in actions[name]["evidence"]
    for name in ("offer_join_faction", "join_faction"):
        assert "Not seen: " in actions[name]["evidence"]
    sends = send_request.SendRoute("SWE", lambda: None, tmp_path / "a.hoi4", dict)
    assert not sends.withheld(send_request.ORDER)
    query = LAY["queries"]["likely_answer"]
    assert query["status"] == "confirmed" and _seen({"evidence": query["evidence"].replace("Rig", "rig")})


def test_1028_what_is_not_sent_is_named_with_what_its_live_run_showed(tmp_path):
    lay = copy.deepcopy(LAY)
    actions = lay["commands"][deskcmd.ACTION]["actions"]
    for name in ("docking_rights", "offer_join_faction"):
        actions[name].update(status="static", off=f"{name} was refused by the game's own check")
    sends = send_request.SendRoute("SWE", lambda: None, tmp_path / "a.hoi4", dict, layouts=lay)
    assert sends.withheld(send_request.ORDER) == {"request": {
        "docking_rights": actions["docking_rights"]["off"]}}
    desk = deskcmd.DiplomacyRoute("SWE", lambda order: None, lambda: None, dict, layouts=lay)
    assert desk.unsendable["offer_join_faction"] == actions["offer_join_faction"]["off"]
    assert not set(desk.unsendable) & set(desk.sendable)


def test_1028_an_action_of_its_own_status_is_confirmed_only_with_its_live_run_written_down():
    for name, entry in COMMANDS[deskcmd.ACTION]["actions"].items():
        if "order" not in entry and entry.get("status") == "confirmed":
            assert "rig" in entry["evidence"].lower() and "Not yet" not in entry["evidence"], name
            assert "off" not in entry, name


def test_1020_the_domains_need_no_switch_and_old_words_still_parse():
    for domain in ("projects", "diplomacy", "research"):
        assert domain not in control_profile.UNPROVEN
        assert control_profile.parse(f"commander,unproven={domain}")


@pytest.mark.parametrize("row", sorted(LIVE_ROWS))
def test_1020_the_coverage_table_says_live_only_where_it_was_seen(row):
    seen = all(COMMANDS[c]["status"] == "confirmed" for c in LIVE_ROWS[row])
    assert (ROWS[row]["proof"] == "live") is seen, row
