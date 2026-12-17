"""#321 item 1: the rig's children run the code of the checkout that launched them, and the wait
for the responders ends as soon as every one that is not ready has exited."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import test_overnight
from test_overnight import FakeOps, night_args, ov, ready_rig

real_user = test_overnight.real_user        # the fixture: the person's folder, faked

BAKED_GONE = ("usage: hoi4-harness [-h] ...\n"
              "hoi4-harness: error: argument command: invalid choice: 'baked' (choose from doctor, ...)\n")


def test_321_rig_env_puts_the_launching_checkouts_src_first_on_pythonpath(tmp_path):
    elsewhere = str(tmp_path / "elsewhere")
    env = ov.Rig(tmp_path / "rig").env({"PYTHONPATH": os.pathsep.join([elsewhere, str(ov.REPO / "src")])})
    parts = env["PYTHONPATH"].split(os.pathsep)
    assert parts[0] == str(ov.REPO / "src")
    assert elsewhere in parts and parts.count(str(ov.REPO / "src")) == 1


def test_321_responder_and_overlay_children_get_this_checkouts_src(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user)
    started: list[tuple[list, dict]] = []
    ops.start_child = lambda argv, env, cwd, log: started.append((argv, env)) or ops._spawn("python.exe")
    args = ov.build_parser().parse_args(["--rig", str(rig.root), "stack", "--tag", "GER", "--vs", "none",
                                         "--llm-tags", "GER,POL", "--overlay"])
    assert ov.run_stack(rig, ops, args, real_user=real_user, log=lambda _: None) == 0
    assert len(started) == 2
    for argv, env in started:
        assert argv[1:3] == ["-m", "hoi4_harness.cli"]
        assert env["PYTHONPATH"].split(os.pathsep)[0] == str(ov.REPO / "src")


def test_321_a_child_in_the_rig_env_imports_this_checkout(tmp_path):
    """A real interpreter, as the rig starts it: the package comes from this checkout's src even
    when another copy is installed (on the 12-17 PC, an editable install of an old checkout).
    The parent's PYTHONPATH is dropped first (the test command sets PYTHONPATH=src, which would
    hide a missing fix) and the child runs outside the checkout, as a scheduled rig may."""
    base = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    out = subprocess.run([sys.executable, "-c", "import hoi4_harness; print(hoi4_harness.__file__)"],
                         env=ov.Rig(tmp_path / "rig").env(base), cwd=str(tmp_path), capture_output=True,
                         text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert Path(out.stdout.strip()).resolve().is_relative_to((ov.REPO / "src").resolve())


def _dying_children(rig, ops, *, alive=()):
    """Responders that print the 12-17 argparse error and exit, except the tags in ``alive``,
    which keep running without ever opening their chat."""
    def start_child(argv, env, cwd, log):
        tag = argv[argv.index("--tag") + 1]
        log.parent.mkdir(parents=True, exist_ok=True)
        pid = ops._spawn(Path(sys.executable).name)                # the image the rig books
        if tag in alive:
            log.write_text("asking sonnet for the plan...\n", encoding="utf-8")
        else:
            log.write_text(BAKED_GONE, encoding="utf-8")
            ops.procs.pop(pid)
        return pid

    return start_child


def test_321_wait_responders_returns_once_every_responder_has_exited(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user)
    ops.start_child = _dying_children(rig, ops)
    logs: list[str] = []
    night = ov.Night(rig, ops, night_args("--responder", "GER:none", "--responder", "POL:none"),
                     ["-continuelastsave"], log=logs.append)
    night.start_responders()
    assert night.wait_responders(cap_s=1800) == ["GER", "POL"]
    assert ops.t < 60, ops.t                                        # not the 1800 s cap
    said = "\n".join(logs)
    for tag in ("GER", "POL"):
        assert f"responder {tag} (pid {night.responder_pids[tag]}) exited before its chat opened" in said
    assert said.count("invalid choice: 'baked'") == 2
    assert not ov.PidBook(rig.pids).live("responder")


def test_321_one_dead_responder_does_not_end_the_wait_for_a_live_one(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user)
    ops.start_child = _dying_children(rig, ops, alive=("POL",))
    logs: list[str] = []
    night = ov.Night(rig, ops, night_args("--responder", "GER:none", "--responder", "POL:none"),
                     ["-continuelastsave"], log=logs.append)
    night.start_responders()
    assert night.wait_responders(cap_s=300) == ["GER", "POL"]
    assert ops.t >= 300                                             # POL was still starting
    said = "\n".join(logs)
    assert "responder GER" in said and "exited before" in said and "responder POL (pid" not in said


def test_321_an_unreadable_process_list_is_not_an_exited_responder(tmp_path, real_user):
    """tasklist failing or timing out under load is not proof the responder exited: it stays
    'live' in pids.json, so teardown still kills it and its claude sessions."""
    rig = ready_rig(tmp_path, real_user)
    ops = FakeOps(real_user)
    ops.start_child = _dying_children(rig, ops, alive=("POL",))
    logs: list[str] = []
    night = ov.Night(rig, ops, night_args("--responder", "GER:none", "--responder", "POL:none"),
                     ["-continuelastsave"], log=logs.append)
    night.start_responders()
    pol = night.responder_pids["POL"]
    ops.unreadable.add(pol)                                         # tasklist fails for POL
    assert night.wait_responders(cap_s=300) == ["GER", "POL"]
    assert ops.t >= 300                                             # the wait was not cut short
    assert "responder POL (pid" not in "\n".join(logs)
    book = ov.PidBook(rig.pids)
    assert [r["pid"] for r in book.live("responder")] == [pol]
    ops.unreadable.clear()                                          # the machine calms down
    assert book.kill_all(ops, roles=["responder"])["killed"] == [pol]
    assert pol not in ops.procs


def test_321_system_ops_exited_reads_the_child_handle_and_trusts_only_a_tasklist_that_ran(
        tmp_path, monkeypatch):
    ops = ov.SystemOps.__new__(ov.SystemOps)                       # no input watch: not needed here
    ops._children = {}
    pid = ops.start_child([sys.executable, "-c", "import time; time.sleep(30)"], dict(os.environ),
                          tmp_path, tmp_path / "child.out")
    try:
        monkeypatch.setattr(ov, "_quiet", lambda *a, **k: None)     # every tasklist fails
        assert ops.image_of(pid) is None                            # what the old check read as gone
        assert ops.exited(pid) is False                             # the handle knows better
        assert ops.exited(999_999_999) is None                      # not ours, unreadable: unknown
    finally:
        ops._children[pid].kill()
        ops._children[pid].wait(30)
    assert ops.exited(pid) is True
    monkeypatch.setattr(ov, "_quiet", lambda *a, **k: subprocess.CompletedProcess(
        a[0], 0, stdout="INFO: No tasks are running which match the specified criteria.\n", stderr=""))
    assert ops.exited(999_999_999) is True                          # tasklist ran, no such row
