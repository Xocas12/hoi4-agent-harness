"""#549: front_intent said "the command DLL is not attached" when the DLL was attached and only the
unit route was not asked for (rehearsal 9: ``--command-dll ... --command-route production``).

The reply now names the real reason and the flag that would enable the route; with no DLL in the
session the old wording stays, because then it is true.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cmdchannel, decisions, front_intent
from hoi4_harness.baked import Delivered
from test_530_front_intent import Layer, div

MOVE = {"action": "move", "state": 1, "to_state": 3, "divisions": 2}


def desk_for(tmp_path, no_route=None):
    def deliver(order):
        return Delivered("live", True, text="ack")

    routes = decisions.routes_for(deliver)              # no command route was wired
    return front_intent.FrontDesk.from_routes(
        "GER", tmp_path, routes, deliver, divisions=lambda: [div(n, 10) for n in range(1, 5)],
        layer=Layer(), standing=dict, now=lambda: ("1941.6.22.4", 1000), no_route=no_route)


def _args(tmp_path, **kw):
    base = dict(command_route=None, command_dll=None, pid_files=[], live_save=None,
                live_channel=True, game_dir=str(tmp_path / "game"))
    return SimpleNamespace(**{**base, **kw})


@pytest.fixture
def dll(tmp_path, monkeypatch):
    monkeypatch.delenv(cmdchannel.ENV, raising=False)
    path = tmp_path / "llmb_cmd.dll"
    path.write_bytes(b"MZ")
    return str(path)


def test_549_with_the_dll_and_no_unit_route_the_reply_names_the_flag_not_the_dll(tmp_path, dll):
    from hoi4_harness import cli

    why = cli._front_no_route(_args(tmp_path, command_dll=dll, command_route="production"))
    assert why and "--command-route production,fronts" in why and "not enabled" in why
    ok, text = desk_for(tmp_path, why).call(MOVE)
    assert ok and f"No direct unit orders ({why})" in text
    assert "DLL is not attached" not in text
    ok, text = desk_for(tmp_path, why).call({"action": "list"})
    assert "DLL is not attached" not in text and "--command-route" in text


def test_549_with_no_dll_in_the_session_the_reply_still_says_the_dll_is_not_attached(tmp_path, dll):
    from hoi4_harness import cli

    for args in (_args(tmp_path, command_route="production"), _args(tmp_path),
                 _args(tmp_path, command_dll="build", command_route="production"),
                 _args(tmp_path, command_dll=str(tmp_path / "missing.dll"))):
        assert cli._front_no_route(args) is None
    ok, text = desk_for(tmp_path).call(MOVE)
    assert ok and "No direct unit orders (the command DLL is not attached)" in text


def test_549_a_dll_and_no_route_words_at_all_names_the_flag_alone(tmp_path, dll):
    from hoi4_harness import cli

    why = cli._front_no_route(_args(tmp_path, command_dll=dll))
    assert "(--command-route fronts would enable it)" in why
    # fronts asked: the route is wired, or missing for a reason _front_command says itself
    assert cli._front_no_route(_args(tmp_path, command_dll=dll, command_route="production,fronts")) is None
    assert cli._front_no_route(_args(tmp_path, command_dll=dll, command_route="fronts-unpaired")) is None


def test_549_the_dll_from_the_environment_counts_as_the_sessions_dll(tmp_path, dll, monkeypatch):
    from hoi4_harness import cli

    monkeypatch.setenv(cmdchannel.ENV, dll)
    assert "not enabled" in cli._front_no_route(_args(tmp_path, command_route="production"))


def test_549_the_responder_hands_the_reason_to_its_front_desk(tmp_path, monkeypatch):
    from hoi4_harness import responder as R
    from test_540_fronts_command_route import Tape, _live_responder, six

    made = {}
    real = front_intent.FrontDesk

    def spy(*a, **kw):
        made.update(kw)
        return real(*a, **kw)

    monkeypatch.setattr(front_intent, "FrontDesk", spy)
    init = R.Responder.__init__

    def without_route(self, *a, **kw):
        kw.update(front_command=None, front_no_route="the unit route is not enabled for this game")
        init(self, *a, **kw)

    monkeypatch.setattr(R.Responder, "__init__", without_route)
    from test_530_front_intent import Transport

    r = _live_responder(tmp_path, monkeypatch, Tape(Transport()), six())
    assert made["no_route"] == "the unit route is not enabled for this game"
    assert r.fronts.route(front_intent.Intent(id="i1", action="move", state=1, to_state=3))[1] == \
        "the unit route is not enabled for this game"


def test_549_play_ai_gives_the_front_desk_the_reason_with_the_dll_and_production_only(tmp_path, dll):
    """The wiring rehearsal 9 ran: --command-dll and --command-route production."""
    from hoi4_harness import cli

    said = []
    route, pair, why = cli._front_setup(_args(tmp_path, command_dll=dll, command_route="production"),
                                        "GER", tmp_path, tmp_path, said.append)
    assert route is None and pair is True and "--command-route production,fronts" in why
    route, _pair, why = cli._front_setup(_args(tmp_path, command_route="production"), "GER", tmp_path,
                                         tmp_path, said.append)
    assert route is None and why is None                   # no DLL: the desk says so itself
    route, _pair, why = cli._front_setup(_args(tmp_path, command_dll=dll, command_route="fronts"),
                                         "GER", tmp_path, tmp_path, said.append)
    assert callable(route) and why is None
    src = Path(cli.__file__).read_text(encoding="utf-8")
    assert "front_no_route=front_no_route" in src and "= _front_setup(args, tag, run_dir, user, say)" in src
