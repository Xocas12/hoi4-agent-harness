"""#833: the same-hour save probe for refused marches (#805). A refused CMoveCommand asks the game
for an autosave and keeps a copy with a sidecar; a reader compares refused and taken divisions in
it. Fakes only: the desk and transport of test_530, a folder of saves, a hand-written save."""

from __future__ import annotations

import json
import os

from hoi4_harness.micro import probe805, tactical
from test_530_front_intent import Transport, div, make_desk, rows


class Saves:
    """A saves folder whose game writes a new autosave when asked."""

    def __init__(self, folder, write=True):
        self.folder, self.write, self.asked = folder, write, 0
        folder.mkdir(parents=True, exist_ok=True)
        old = folder / "old.hoi4"
        old.write_bytes(b"HOI4txt\nold")
        os.utime(old, (1_000_000, 1_000_000))

    def ask(self):
        self.asked += 1
        if self.write:
            path = self.folder / "autosave.hoi4"
            path.write_bytes(b"HOI4txt\nnew %d" % self.asked)
            os.utime(path, (2_000_000 + self.asked, 2_000_000 + self.asked))
        return self.asked


def probe_for(tmp_path, saves, **kw):
    return probe805.Probe(saves.folder, tmp_path / "probe", saves.ask, sleep=lambda s: None, **kw)


def marching_desk(tmp_path, refuse):
    t = Transport()
    t.guard = set(refuse)
    # 1 and 2 touch: CMoveCommand marches
    desk, _, clock = make_desk(tmp_path / "run", [div(k, 10, org=50 + k) for k in (1, 2, 3)],
                               transport=t)
    return desk, clock, t


def test_833_a_off_unless_the_folder_is_named(tmp_path):
    saves = Saves(tmp_path / "saves")
    assert probe805.Probe.from_env(saves.folder, saves.ask, environ={}) is None
    assert probe805.Probe.from_env(saves.folder, None, environ={probe805.ENV: str(tmp_path)}) is None
    got = probe805.Probe.from_env(saves.folder, saves.ask, environ={probe805.ENV: str(tmp_path / "p")})
    assert isinstance(got, probe805.Probe) and got.out == tmp_path / "p"
    # the desk of a run without the variable has no probe, and a refusal asks for nothing
    desk, _, t = marching_desk(tmp_path, refuse={2})
    assert desk.controller.probe is None
    desk.call({"action": "move", "state": 1, "to_state": 2, "divisions": 3})
    desk.tick()
    assert rows(tmp_path / "run", "refused by the game") and not rows(tmp_path / "run", "probe")


def test_833_b_a_refused_march_copies_a_newer_save_with_its_sidecar(tmp_path):
    saves = Saves(tmp_path / "saves")
    desk, _, t = marching_desk(tmp_path, refuse={2})
    desk.controller.probe = probe_for(tmp_path, saves)
    desk.call({"action": "move", "state": 1, "to_state": 2, "divisions": 3})
    desk.tick()
    (row,) = rows(tmp_path / "run", "probe")
    assert row["probe"] == "copied" and row["division"] == "2:51" and saves.asked == 1
    copy = tmp_path / "probe" / row["file"]
    assert copy.read_bytes() == b"HOI4txt\nnew 1"
    side = json.loads(copy.with_suffix(".json").read_text(encoding="utf-8"))
    assert side["division"] == "2:51" and side["save"] == "autosave.hoi4"
    assert side["hour"] == row["hour"] and isinstance(side["province"], int)
    # the divisions the game took earlier in the same pass (strongest first: 3, then 2 refused)
    assert [d["division"] for d in side["taken"]] == ["3:51"]
    assert side["taken"][0]["command"] == "CMoveCommand"


def test_833_c_at_most_max_copies_gap_hours_apart_and_a_missing_save_is_not_waited_for(tmp_path):
    saves = Saves(tmp_path / "saves")
    probe = probe_for(tmp_path, saves, max_copies=2, gap_hours=24)
    assert probe.refused(100, "1:51", 10, [])["probe"] == "copied"
    assert probe.refused(110, "2:51", 10, []) is None              # 10 hours on: too soon
    assert probe.refused(124, "2:51", 10, [])["probe"] == "copied"
    assert probe.refused(200, "3:51", 10, []) is None              # two copies: done
    assert saves.asked == 2 and probe.max_copies == 2
    assert (probe805.PROBE_MAX, probe805.PROBE_GAP_HOURS) == (4, 24)
    # a game that writes nothing: logged after PROBE_WAIT_S of the clock, nothing copied
    quiet = Saves(tmp_path / "quiet", write=False)
    now = [0.0]

    def tick(seconds):
        now[0] += seconds

    late = probe805.Probe(quiet.folder, tmp_path / "late", quiet.ask, sleep=tick,
                          clock=lambda: now[0])
    got = late.refused(100, "1:51", 10, [])
    assert got["probe"] == "no save" and now[0] <= probe805.PROBE_WAIT_S + 1
    assert not (tmp_path / "late").exists()


SAVE = (
    'HOI4txt\r\nplayer="GER"\r\nuser="SECRET_USER_FIELD"\r\ndate="1942.8.1.12"\r\n'
    "countries={\r\n\tGER={\n\t\tunits={\n"
    "\t\t\tdivision={\n\t\t\t\tid={ id=1 type=51 }\n\t\t\t\tlocation=10\n\t\t\t\tmovement_progress=0.5\n"
    "\t\t\t\tattack_order=yes\n\t\t\t\tpath={ 10 11 }\n\t\t\t}\n"
    "\t\t\tdivision={\n\t\t\t\tid={ id=2 type=51 }\n\t\t\t\tlocation=20\n\t\t\t}\n"
    "\t\t}\n"
    "\t\ttheatres={\n\t\t\ttheatre={\n\t\t\t\tid={ id=1 type=67 }\n"
    "\t\t\t\torders_group={\n\t\t\t\t\tid={ id=7 type=53 }\n\t\t\t\t\tname=\"Army 7\"\n"
    "\t\t\t\t\torder_instance={\n\t\t\t\t\t\ttype=2\n\t\t\t\t\t\tpath={ 10 11 }\n"
    "\t\t\t\t\t\tinstance_id=5\n\t\t\t\t\t\tscheduled_member={ id=1 type=51 }\n\t\t\t\t\t}\n"
    "\t\t\t\t\tmember={\n\t\t\t\t\t\tunit={ id=1 type=51 }\n\t\t\t\t\t}\n"
    "\t\t\t\t\tmember={\n\t\t\t\t\t\tunit={ id=2 type=51 }\n\t\t\t\t\t}\n"
    "\t\t\t\t}\n\t\t\t}\n\t\t}\n"
    "\t}\n}\n"
    "combat={\n\tland_combat={\n\t\tid={ id=9 type=62 }\n\t\tlocation=11\n"
    "\t\tattacker={\n\t\t\tunit={ id=1 type=51 }\n\t\t}\n"
    "\t\tdefender={\n\t\t\tunit={ id=77 type=51 }\n\t\t}\n\t}\n}\n"
)


def test_833_d_the_reader_compares_refused_and_taken_divisions_and_skips_the_header(tmp_path):
    path = tmp_path / "refusal-1-1_51.hoi4"
    path.write_bytes(SAVE.encode("utf-8"))
    got = probe805.compare(path, "GER", refused=["1:51"], taken=["2:51"])
    (r,), (t,) = got["refused"], got["taken"]
    assert r["found"] and r["army"] == "Army 7" and r["plans"] == [2] and r["battle"] == "attacker"
    assert {"attack_order", "movement_progress", "path", "location", "id"} <= set(r["fields"])
    assert t["found"] and t["army"] == "Army 7" and t["plans"] == [] and t["battle"] is None
    assert got["fields_only_refused"] == ["attack_order", "movement_progress", "path"]
    assert got["fields_only_taken"] == []
    assert got["share"]["attack_order"] == (1.0, 0.0)
    assert r["values"]["location"] == "10" and r["values"]["movement_progress"] == "0.5"
    assert got["move_priority"] == {"refused": {None: 1}, "taken": {None: 1}}
    assert "SECRET_USER_FIELD" not in json.dumps(got)
    assert probe805.battle_sides(SAVE.encode())["77:51"] == "defender"


def test_833_the_controller_hook_is_off_on_a_fresh_controller():
    ctl = tactical.Controller("GER", None, post=None, divisions=lambda: None)
    assert ctl.probe is None


def test_833_d_the_folder_reader_prints_one_comparison_a_copy(tmp_path, capsys):
    (tmp_path / "refusal-5-1_51.hoi4").write_bytes(SAVE.encode("utf-8"))
    (tmp_path / "refusal-5-1_51.json").write_text(json.dumps(
        {"hour": 5, "division": "1:51", "taken": [{"division": "2:51"}]}), encoding="utf-8")
    assert probe805.main([str(tmp_path), "GER"]) == 0
    (line,) = capsys.readouterr().out.splitlines()
    got = json.loads(line)
    assert got["copy"] == "refusal-5-1_51" and got["refused"][0]["battle"] == "attacker"
    assert "SECRET_USER_FIELD" not in line
