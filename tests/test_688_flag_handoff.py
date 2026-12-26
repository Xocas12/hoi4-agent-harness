"""#688: play-ai hands --decide (#477) and the clock flags (#481) to every responder. These were
checked by a substring in play_session's source, which passes on code that names a flag and then
drops it; here the session starts its helpers through a fake spawn and the responder argv is read."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import decisions, play_session


def _responder_argvs(tmp_path, ais=("GER", "SOV"), **session_kw) -> dict[str, list[str]]:
    spawned: list[list[str]] = []

    def spawn(argv, **_kw):
        spawned.append([str(a) for a in argv])
        return SimpleNamespace(poll=lambda: None, terminate=lambda: None, pid=1)

    session = play_session.Session("POL", list(ais), game_dir=tmp_path, user_dir=tmp_path / "user",
                                   run_root=tmp_path / "runs", spawn=spawn, out=lambda line: None,
                                   **session_kw)
    session.start_helpers()
    out = {}
    for argv in spawned:
        if "baked" in argv:
            out[argv[argv.index("--tag") + 1]] = argv
    assert sorted(out) == sorted(ais), spawned       # one responder per AI country
    return out


def _value(argv: list[str], flag: str) -> str | None:
    return argv[argv.index(flag) + 1] if flag in argv else None


def test_688_decide_reaches_every_responder_argv(tmp_path):
    decide = decisions.parse("focus=game_ai,diplomacy=game_ai")
    for tag, argv in _responder_argvs(tmp_path, decide=decide).items():
        assert "--decide" in argv, tag
        assert _value(argv, "--decide") == play_session.decisions_text(decide), tag
        assert decisions.parse(_value(argv, "--decide")) == decide, tag


def test_688_the_default_decide_is_handed_on_too(tmp_path):
    for argv in _responder_argvs(tmp_path).values():
        assert "--decide" in argv
        assert decisions.parse(_value(argv, "--decide")) == decisions.default()


def test_688_clock_owner_hold_and_command_dll_reach_every_responder_argv(tmp_path):
    dll = tmp_path / "llmb_cmd.dll"
    argvs = _responder_argvs(tmp_path, clock_owner="harness", clock_hold="slow", command_dll=dll)
    for tag, argv in argvs.items():
        assert _value(argv, "--clock") == "harness", tag
        assert _value(argv, "--clock-hold") == "slow", tag
        assert _value(argv, "--command-dll") == str(dll), tag


def test_688_no_command_dll_flag_without_a_dll_and_the_person_owns_the_clock(tmp_path, monkeypatch):
    from hoi4_harness import clock

    monkeypatch.delenv(clock.OWNER_ENV, raising=False)
    for argv in _responder_argvs(tmp_path).values():
        assert "--command-dll" not in argv
        assert _value(argv, "--clock") == "player"          # a person plays: their clock
        assert _value(argv, "--clock-hold") == "pause"
