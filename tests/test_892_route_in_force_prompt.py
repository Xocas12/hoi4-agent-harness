"""#892: the "Who runs what" block names a command-DLL route only where one is in force. With no
DLL, or a command layout not confirmed, it says the domain goes by the mod route and why."""

from __future__ import annotations

import copy
import inspect
import re

from hoi4_harness import cli, cmdchannel, postable
from hoi4_harness import control_profile as CP
from test_baked_chat import World

COMMANDER = CP.parse("commander")
#: the domains the commander profile puts at command
COMMAND = [n for n, lv in COMMANDER.levels.items() if lv == CP.COMMAND]


def _all_static() -> dict:
    """The shipped layouts with every status static: nothing is confirmed (#1248)."""
    lay = copy.deepcopy(cmdchannel.load_layouts())
    for section in ("commands", "ai_modules"):
        for entry in (lay.get(section) or {}).values():
            if entry.get("status") == "confirmed":
                entry["status"] = "static"
    return lay


def _lines(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        m = re.match(r"- .*?\((\w+)=command\): (.*)", line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def test_892_no_dll_no_domain_claims_the_command_dll():
    lines = _lines(COMMANDER.prompt_text(dll=False))
    assert sorted(lines) == sorted(COMMAND)
    for name, text in lines.items():
        assert "(DLL" not in text and "through the command DLL" not in text, (name, text)
        assert "no command DLL is loaded in this game" in text, name
    for name in ("focus", "events", "diplomacy", "doctrines", "production"):
        assert "by the mod's route" in lines[name], name
    assert lines["micro"].startswith("no unit order is given")
    assert lines["timing"].startswith("you have no clock tool")


def test_892_with_the_dll_unconfirmed_layouts_say_so_and_confirmed_ones_keep_their_text(
        monkeypatch):
    # #1248: the gap follows the layouts' status; here every layout is static, as the test sets
    monkeypatch.setattr(postable, "layouts", lambda path=None: _all_static())
    lines = _lines(COMMANDER.prompt_text(dll=True))
    assert lines["production"] == CP.DOMAINS["production"].does[CP.COMMAND]
    assert lines["micro"] == CP.DOMAINS["micro"].does[CP.COMMAND]
    # #1348: unproven=production gates only the line orders; the target's lines are confirmed
    for name in set(CP.UNPROVEN) - {"production"}:
        # raids (#1023), research (#1089), intelligence (#1075), air and navy (#1084) have no
        # mod route: their steer stands and the commands are not posted
        steered = name in ("raids", "research", "intelligence", "air", "navy")
        route = ("its commands are not posted" if steered
                 else "the game's AI buys" if name == "trade" else "by the mod's route")
        assert "command layout is not confirmed" in lines[name] and route in lines[name]
    proven = CP.parse("commander,unproven=events,unproven=focus")
    lines = _lines(proven.prompt_text(dll=True))
    assert lines["events"] == CP.DOMAINS["events"].does[CP.COMMAND]
    assert lines["focus"] == CP.DOMAINS["focus"].does[CP.COMMAND]
    assert "not confirmed" in lines["doctrines"]
    # not known: as written, as before
    assert _lines(COMMANDER.prompt_text()) == {n: CP.DOMAINS[n].does[CP.COMMAND] for n in COMMAND}


def test_892_what_was_seen_live_needs_no_switch():
    """The shipped layouts: diplomacy (#1028), projects (#1020) and research (#1089)."""
    lines = _lines(COMMANDER.prompt_text(dll=True))
    for name in ("diplomacy", "projects", "research"):
        assert lines[name] == CP.DOMAINS[name].does[CP.COMMAND], name


def test_892_every_responder_role_gets_the_route_in_force(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=("SOV",))
    ger = w.responder("GER", profile=COMMANDER, command_dll=False)
    for session in (ger.chat_session, ger.speak_session, ger.plan_session, ger.quick_session):
        block = session.system.split("Who runs what", 1)[1]
        assert "through the command DLL" not in block and "(DLL" not in block, session.role
        assert "no command DLL is loaded in this game" in block, session.role
    with_dll = w.responder("SOV", profile=COMMANDER, command_dll=True)
    assert CP.DOMAINS["production"].does[CP.COMMAND] in with_dll.plan_session.system


def test_892_baked_hands_the_responder_its_dll_state():
    src = inspect.getsource(cli)
    assert "command_dll=_command_link(args, run_dir, user, say) is not None" in src
