"""#335: the responders and the overlay play-ai starts use the session's user folder."""

from types import SimpleNamespace

from hoi4_harness import play_session


def test_335_responders_get_the_sessions_mod_and_user_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("HOI4_USER_DIR", str(tmp_path / "somewhere-else"))
    spawned = []

    def spawn(argv, **kw):
        spawned.append((argv, kw["env"]))
        return SimpleNamespace(poll=lambda: None, terminate=lambda: None)

    user = tmp_path / "user"
    session = play_session.Session("POL", ["GER", "SOV"], game_dir=tmp_path, user_dir=user,
                                   run_root=tmp_path / "runs", spawn=spawn, out=lambda line: None)
    session.start_helpers()
    responders = [(a, e) for a, e in spawned if "baked" in a]
    assert len(responders) == 2
    for argv, _env in responders:
        assert argv[argv.index("--mod-dir") + 1] == str(user / "mod" / "llm_bridge")
    for _, env in spawned:                       # the overlay too
        assert env["HOI4_USER_DIR"] == str(user)
