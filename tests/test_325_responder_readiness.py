"""#325: responder readiness counts only the current responder process's output.

The rig appends each responder's stdout to evidence/baked-<TAG>.out; on 12-18 a relaunch in the
same rig found the previous run's "chat open:" line, called the new responder ready at once, and
the launch was refused because nothing was installed yet."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import test_overnight
from test_overnight import FakeGame, FakeOps, night_args, ov, ready_rig

real_user = test_overnight.real_user        # the fixture: the person's folder, faked

OLD = "wrote plan\nchat open: hoi4-harness chat-overlay (the 12-17 run)\n"


def _night(rig, real_user):
    ops = FakeOps(real_user, FakeGame(hours_per_tick=24))
    return ov.Night(rig, ops, night_args("--responder", "SOV:GER"), ["-continuelastsave"],
                    log=lambda _: None), ops


def _old_output(rig) -> Path:
    rig.evidence.mkdir(parents=True, exist_ok=True)
    out = rig.evidence / "baked-SOV.out"
    out.write_bytes(OLD.encode())
    return out


def test_325_readiness_only_counts_output_written_by_the_current_responder(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    out = _old_output(rig)
    night, _ = _night(rig, real_user)
    night.start_responders()
    assert night.responders_ready() == []                   # the old line is not this process's
    with open(out, "a", encoding="utf-8") as fh:
        fh.write("wrote ...\nchat open: hoi4-harness chat-overlay\n")
    assert night.responders_ready() == ["SOV"]


def test_325_a_relaunch_with_an_old_baked_out_waits_for_the_new_responder(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    _old_output(rig)
    night, _ = _night(rig, real_user)
    night.start_responders()
    started = night.ops.clock()
    not_ready = night.wait_responders(cap_s=120)
    assert not_ready == ["SOV"]                             # it waited, and did not see the old line
    assert night.ops.clock() - started >= 100


def test_325_the_old_output_is_kept_for_evidence(tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user)
    out = _old_output(rig)
    night, _ = _night(rig, real_user)
    night.start_responders()
    kept = sorted(rig.evidence.glob("baked-SOV.*.out"))
    assert len(kept) == 1 and kept[0].read_bytes() == OLD.encode()
    assert not out.exists() or "12-17 run" not in out.read_text(encoding="utf-8")


def test_325_a_file_that_cannot_be_moved_is_read_from_the_recorded_offset(tmp_path, real_user, monkeypatch):
    """A previous responder still holding the file open: the rename fails, the old text stays
    where it is, and readiness reads from the size the file had when the new one started."""
    rig = ready_rig(tmp_path, real_user)
    out = _old_output(rig)

    def refuse(self, target):
        raise PermissionError("in use")

    monkeypatch.setattr(Path, "rename", refuse)
    night, _ = _night(rig, real_user)
    night.start_responders()
    assert night.responder_offsets["SOV"] == len(OLD.encode())
    assert night.responders_ready() == []
    assert out.read_bytes() == OLD.encode()                # nothing lost
    with open(out, "a", encoding="utf-8") as fh:
        fh.write("chat open: new\n")
    assert night.responders_ready() == ["SOV"]


def test_325_two_relaunches_in_one_second_keep_both_old_files():
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "baked-GER.out"
        at = dt.datetime(2026, 12, 18, 2, 0, 0)
        for text in ("first\n", "second\n"):
            path.write_text(text, encoding="utf-8")
            assert ov.fresh_responder_out(path, now=lambda: at) == 0
        kept = sorted(p.read_text(encoding="utf-8") for p in Path(d).glob("baked-GER.*.out"))
        assert kept == ["first\n", "second\n"]
        assert ov.fresh_responder_out(path) == 0            # nothing there: nothing to move
