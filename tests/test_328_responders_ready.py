"""#328: play-ai launches the game only once every responder has installed its plan and opened
its chat, reading only what this session's responder wrote."""

from types import SimpleNamespace

from hoi4_harness import play_session


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def _session(tmp_path, said, exit_code=None):
    children = {}

    def spawn(argv, **kw):
        child = SimpleNamespace(code=exit_code, argv=argv, terminate=lambda: None)
        child.poll = lambda: child.code
        if "baked" in argv:
            children[argv[argv.index("--tag") + 1]] = child
        return child

    session = play_session.Session("POL", ["GER", "SOV"], game_dir=tmp_path, user_dir=tmp_path,
                                   run_root=tmp_path / "runs", out=said.append, spawn=spawn,
                                   running=lambda: False, launch_game=False)
    return session, children


def _write(session, tag, text):
    with (session.dir / tag.lower() / "chat.out").open("a", encoding="utf-8") as handle:
        handle.write(text)


def test_328_waits_until_every_responder_opened_its_chat(tmp_path):
    said, clock = [], Clock()
    session, _ = _session(tmp_path, said)
    session.start_helpers()
    _write(session, "GER", "wrote x\nchat open: hoi4-harness chat-overlay\n")

    def sleep(seconds):
        clock.sleep(seconds)
        if clock.now >= 10:
            _write(session, "SOV", "chat open: hoi4-harness chat-overlay\n")

    assert session.wait_ready(cap=300, sleep=sleep, clock=clock) == []
    assert 10 <= clock.now < 20 and not said


def test_328_a_responder_that_exits_is_named_with_its_last_lines(tmp_path):
    said, clock = [], Clock()
    session, children = _session(tmp_path, said)
    session.start_helpers()
    _write(session, "GER", "chat open: ok\n")
    _write(session, "SOV", "Traceback\nhoi4-harness: error: invalid choice: 'baked'\n")
    children["SOV"].code = 2
    assert session.wait_ready(cap=300, sleep=clock.sleep, clock=clock) == ["SOV"]
    assert clock.now < 5                       # no waiting out the cap for a dead responder
    text = "\n".join(said)
    assert "SOV's chat stopped before its chat opened" in text and "invalid choice: 'baked'" in text


def test_328_output_from_an_earlier_session_does_not_count(tmp_path):
    said, clock = [], Clock()
    session, _ = _session(tmp_path, said)
    for tag in ("GER", "SOV"):                 # last night's session left its line behind
        (session.dir / tag.lower()).mkdir(parents=True, exist_ok=True)
        _write(session, tag, "chat open: from last night\n")
    session.start_helpers()
    _write(session, "GER", "chat open: now\n")
    assert session.wait_ready(cap=60, sleep=clock.sleep, clock=clock) == ["SOV"]
    assert clock.now >= 60
    assert any("SOV's chat was not ready after 60 s" in s for s in said)


def test_328_run_waits_before_it_launches(tmp_path, monkeypatch):
    steps = []
    session, _ = _session(tmp_path, [])
    monkeypatch.setattr(session, "check", lambda: [])
    for name in ("prepare_playset", "plans", "start_helpers", "wait_ready", "launch", "wait", "finish"):
        monkeypatch.setattr(session, name, lambda name=name: steps.append(name))
    assert session.run() == 0
    assert steps.index("start_helpers") < steps.index("wait_ready") < steps.index("launch")
