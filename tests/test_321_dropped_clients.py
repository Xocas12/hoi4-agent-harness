"""#321 item 4: the ConnectionResetError tracebacks. A game-month change closed the plan session
while a plan job was running in it, so the job ended with "the claude session ended" and the
claude process took its MCP client down mid-call; the tool server then printed socketserver's
traceback for the reply it could no longer send. The month change now waits for the turn, and a
client that drops its connection is one log line."""

from __future__ import annotations

import socket
import struct
import threading
import time

from hoi4_harness import tools
from test_claude_session import fake, session, tree  # noqa: F401 - fake and tree are fixtures


def test_321_a_month_change_during_a_turn_waits_for_the_turn(fake, tree):  # noqa: F811
    said: list[str] = []
    s = session(fake, tree, log=said.append, label="GER plan")
    out: list = []
    try:
        s.new_month("1941-05")
        assert not s.ask("warm up", deadline_s=20).is_error
        job = threading.Thread(target=lambda: out.append(s.ask("SLOW 4", deadline_s=30)))
        job.start()
        time.sleep(0.8)                                  # the plan job is mid-turn
        t0 = time.monotonic()
        assert s.new_month("1941-06") is True
        assert time.monotonic() - t0 < 1.0               # the tick thread is not held up
        job.join(30)
        assert not out[0].is_error, out[0].error
        assert out[0].structured["reply"] == "echo:SLOW 4"
        assert s.starts == 1
        assert not any("rebuilt" in line for line in said), said     # nothing rebuilt yet
        assert any("1941-05 -> 1941-06 (GER plan); the rebuild waits for the running turn" in line
                   for line in said), said
        assert s.ask("next", deadline_s=20).structured["reply"] == "echo:next"
        assert s.starts == 2                             # rebuilt before the next turn
    finally:
        s.close()
    rebuilt = [line for line in said if "rebuilt" in line]
    assert rebuilt == ["claude session rebuilt: game month 1941-05 -> 1941-06 (GER plan), "
                       "after the turn that was running"], said


def test_321_an_idle_session_still_rebuilds_at_once(fake, tree):  # noqa: F811
    s = session(fake, tree)
    try:
        s.new_month("1941-05")
        s.ask("one", deadline_s=20)
        assert s.new_month("1941-06") is True and s.proc is None
        s.ask("two", deadline_s=20)
        assert s.starts == 2
    finally:
        s.close()


def test_321_ajv_schema_warnings_are_not_quoted_as_why_the_session_ended(fake, tree):  # noqa: F811
    s = session(fake, tree)
    try:
        s.ask("one", deadline_s=20)
        s._stderr.append('strict mode: use allowUnionTypes to allow union type keyword at "#/x" '
                         "(strictTypes)\n")
        reply = s.ask("DIE", deadline_s=20)
    finally:
        s.close()
    assert reply.is_error and reply.error == "the claude session ended", reply.error


def _host(release: threading.Event, said: list[str]):
    def compile_fn(tag, order):
        release.wait(10)
        return {"accepted": True}

    return tools.ToolHost("GER", compile_fn, plan={"rules": []}, log=said.append)


def _reset_close(conn: socket.socket) -> None:
    """Close with a reset (SO_LINGER 0), as Windows does when the MCP child's process dies."""
    conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    conn.close()


def test_321_a_client_that_drops_mid_call_is_one_line_not_a_traceback(capfd):
    release, said = threading.Event(), []
    server = tools.ToolServer(_host(release, said))
    try:
        host, _, port = server.endpoint.rpartition(":")
        conn = socket.create_connection((host, int(port)), timeout=10)
        conn.sendall((tools.json.dumps({"token": server.token, "name": "check_order", "arguments": {
            "name": "change_law", "arguments": {"law": "x"}}}) + "\n").encode("utf-8"))
        time.sleep(0.3)
        _reset_close(conn)
        release.set()
        deadline = time.monotonic() + 5
        while not any("went away" in line for line in said) and time.monotonic() < deadline:
            time.sleep(0.05)
    finally:
        server.close()
    err = capfd.readouterr().err
    assert "Traceback" not in err, err
    gone = [line for line in said if "went away" in line]
    assert len(gone) == 1, said
    assert gone[0].startswith("tool server GER: the MCP client went away before the reply to check_order")


def test_321_a_real_error_in_the_server_keeps_its_traceback(capfd, monkeypatch):
    said: list[str] = []
    server = tools.ToolServer(tools.ToolHost("GER", lambda t, o: {"accepted": True}, log=said.append))

    def boom(request):
        raise RuntimeError("a real bug")

    monkeypatch.setattr(server, "answer", boom)
    try:
        host, _, port = server.endpoint.rpartition(":")
        with socket.create_connection((host, int(port)), timeout=10) as conn:
            conn.sendall(b'{"token": "x", "name": "plan"}\n')
            conn.settimeout(5)
            try:
                conn.recv(100)
            except OSError:
                pass
        time.sleep(0.3)
    finally:
        server.close()
    err = capfd.readouterr().err
    assert "Traceback" in err and "RuntimeError: a real bug" in err
    assert not any("went away" in line for line in said)
