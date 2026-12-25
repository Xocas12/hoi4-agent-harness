"""#571: the scenario steps and the save edits run without a game, and refuse what cannot work."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from hoi4_harness import r10_scenarios as SC
from hoi4_harness import save_prep as SP

ROOT = Path(__file__).resolve().parents[1]


def make_save(path: Path, *, player="GER", historical=1, ironman=0, eth_states=("271", "550", "843"),
              magic="HOI4txt") -> Path:
    states = "".join(f'\t{s}={{\n\t\towner="ETH"\n\t}}\n' for s in eth_states)
    states += '\t2={\n\t\towner="ITA"\n\t}\n'
    path.write_text(
        f'{magic}\nplayer="{player}"\nideology=fascism\ndate="1936.1.1.12"\n'
        "game_unique_seed=294622043\nmultiplayer_random_seed=538179775\nmultiplayer_random_count=1\n"
        f"flags={{\n}}\ngameplaysettings={{\n\tdifficulty=\"normal\"\n\tironman={ironman}\n"
        f"\thistorical={historical}\n}}\nstart_date=\"1936.1.1.12\"\nstates={{\n{states}}}\n"
        'countries={\n\tGER={\n\t}\n}\nchecksum="abc"\n', encoding="utf-8")
    return path


def test_571_save_edits_change_only_the_rule_and_the_seed(tmp_path):
    src = make_save(tmp_path / "s.hoi4")
    out = tmp_path / "rig" / "c.hoi4"
    head = SP.prepare(src, out, historical=False, seed=12345, clock=lambda: 2_000_000_000)
    text = out.read_text(encoding="utf-8")
    assert "multiplayer_random_seed=12345" in text and "\thistorical=0" in text
    assert head["historical"] == "0" and head["multiplayer_random_seed"] == "12345"
    before = src.read_text(encoding="utf-8").splitlines()
    after = text.splitlines()
    assert len(before) == len(after)
    assert sum(a != b for a, b in zip(before, after, strict=True)) == 2
    assert int(os.path.getmtime(out)) == 2_000_000_000


def test_571_a_plain_copy_is_byte_identical(tmp_path):
    src = make_save(tmp_path / "s.hoi4")
    out = tmp_path / "c.hoi4"
    SP.prepare(src, out)
    assert out.read_bytes() == src.read_bytes()


def test_571_binary_and_ironman_saves_are_refused(tmp_path):
    with pytest.raises(SP.SaveRefused, match="not a text save"):
        SP.prepare(make_save(tmp_path / "b.hoi4", magic="HOI4bin"), tmp_path / "x.hoi4")
    with pytest.raises(SP.SaveRefused, match="ironman"):
        SP.prepare(make_save(tmp_path / "i.hoi4", ironman=1), tmp_path / "y.hoi4", seed=1)


def test_571_peace_prepare_leaves_one_eth_state_and_writes_the_plan(tmp_path):
    save = make_save(tmp_path / "GER_1936_01_01_12.hoi4")
    rig, out = tmp_path / "rig", tmp_path / "out"
    state = SC.prepare("peace", save=save, rig=rig, out=out, dll="D:/x.dll")
    assert state["orders"] == [{"name": "peace_aims", "arguments": {"leave_states": ["843"]}}]
    assert (rig / "user" / "save games" / "R10_peace.hoi4").is_file()
    plan = (out / "peace" / "plan.md").read_text(encoding="utf-8")
    assert "--continue-save R10_peace.hoi4" in plan and "--clock harness" in plan
    assert "--ai ITA" in plan and "--me GER" in plan
    assert state["session"].endswith("play-ger-vs-ita")


def test_571_peace_refuses_a_save_whose_player_is_the_llm_country(tmp_path):
    save = make_save(tmp_path / "ITA.hoi4", player="ITA")
    with pytest.raises(SP.SaveRefused, match="player seat"):
        SC.prepare("peace", save=save, rig=tmp_path / "rig", out=tmp_path / "out")


def test_571_peace_refuses_a_save_where_eth_has_one_state(tmp_path):
    save = make_save(tmp_path / "s.hoi4", eth_states=("271",))
    with pytest.raises(SP.SaveRefused, match="two"):
        SC.prepare("peace", save=save, rig=tmp_path / "rig", out=tmp_path / "out")


def _decisions(folder: Path, ids: list[str]) -> Path:
    d = folder / "common" / "decisions"
    d.mkdir(parents=True)
    body = "".join(f"\t{i} = {{\n\t\tcost = 25\n\t\tavailable = {{ always = yes }}\n\t}}\n" for i in ids)
    (d / "x.txt").write_text(f"# a comment = {{\nsome_category = {{\n{body}}}\n", encoding="utf-8")
    return folder


def test_571_mods_prepare_presses_a_decision_only_the_mod_has(tmp_path):
    game = _decisions(tmp_path / "game", ["vanilla_one", "shared_one"])
    mod = _decisions(tmp_path / "mod", ["shared_one", "mod_only_one"])
    state = SC.prepare("mods", save=make_save(tmp_path / "s.hoi4", player="HAI"), rig=tmp_path / "rig",
                       out=tmp_path / "out", game_dir=game, mod_folders=[mod])
    assert state["orders"] == [{"name": "press", "arguments": {"item": "mod_only_one"}}]
    assert "--vanilla" not in " ".join(state["launch"])


def test_571_mods_prepare_refuses_when_the_mod_adds_no_decision(tmp_path):
    game = _decisions(tmp_path / "game", ["a"])
    mod = _decisions(tmp_path / "mod", ["a"])
    with pytest.raises(SP.SaveRefused, match="only by the loaded mod"):
        SC.prepare("mods", save=make_save(tmp_path / "s.hoi4", player="HAI"), rig=tmp_path / "rig",
                   out=tmp_path / "out", game_dir=game, mod_folders=[mod])


def test_571_post_marks_the_responder_stopped_and_fills_in_the_pid(tmp_path):
    save = make_save(tmp_path / "s.hoi4")
    rig, out = tmp_path / "rig", tmp_path / "out"
    state = SC.prepare("peace", save=save, rig=rig, out=out)
    session = Path(state["session"])
    session.mkdir(parents=True)
    (session / "pids.json").write_text(json.dumps([{"pid": 4242, "role": "game"}]), encoding="utf-8")
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "r10_scenario.py"), "peace", "post",
                           "--rig", str(rig), "--out", str(out)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert (session / "ita" / "responder.stop").is_file()
    assert "--pid 4242" in proc.stdout and "memchannel order" in proc.stdout and "peace_aims" in proc.stdout


def test_571_scenario_check_reads_the_left_state_owner(tmp_path):
    state = {"llm": "ITA", "leave_state": "843"}
    kept = make_save(tmp_path / "a.hoi4")
    taken = tmp_path / "b.hoi4"
    taken.write_text(kept.read_text(encoding="utf-8").replace('843={\n\t\towner="ETH"',
                                                              '843={\n\t\towner="ITA"'), encoding="utf-8")
    lines = SC.scenario_check(state, [kept, taken])
    assert lines[0].startswith("ok:") and lines[1].startswith("FAIL:")


def test_571_scenario_check_says_when_there_is_nothing_to_read(tmp_path):
    state = {"llm": "ITA", "leave_state": "999"}
    assert SC.scenario_check(state, [])[0].startswith("not-exercised")
    assert SC.scenario_check(state, [make_save(tmp_path / "a.hoi4")])[0].startswith("not-exercised")


def test_571_game_pid_skips_a_game_that_is_gone(tmp_path):
    (tmp_path / "pids.json").write_text(json.dumps([{"pid": 1, "status": "running"},
                                                    {"pid": 2, "status": "gone"}]), encoding="utf-8")
    assert SC.game_pid(tmp_path) == 1


def _peace_rig(tmp_path: Path, *, error_line: str = "", kinds=(34, 35)) -> tuple[Path, Path, dict]:
    rig, out = tmp_path / "rig", tmp_path / "out"
    state = SC.prepare("peace", save=make_save(tmp_path / "s.hoi4"), rig=rig, out=out)
    session = Path(state["session"])
    (session / "ita").mkdir(parents=True)
    (session / "session.json").write_text(json.dumps({"me": "GER", "ais": ["ITA"], "vanilla": True}),
                                          encoding="utf-8")
    logs = rig / "user" / "logs"
    logs.mkdir(parents=True)
    (logs / "error.log").write_text("[10:00:00][no_game_date]: Info: loaded\n" + error_line, encoding="utf-8")
    (logs / "game.log").write_text("".join(
        f"[10:0{i}:00][1936.5.{i + 1}.12]: LLMB|v5|evt|tag=ITA|other=ETH|kind={k}|detail=x\n"
        for i, k in enumerate(kinds)), encoding="utf-8")
    return rig, out, state


def _check(rig: Path, out: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "r10_scenario.py"), "peace", "check",
                           "--rig", str(rig), "--out", str(out)], capture_output=True, text=True)


def test_571_peace_check_grades_the_rigs_own_logs(tmp_path):
    rig, out, _state = _peace_rig(tmp_path)
    proc = _check(rig, out)
    grade = (out / "peace" / "grade.md").read_text(encoding="utf-8")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "| #440f | pass |" in grade and "| #440e | pass |" in grade and "| errlog | pass |" in grade


def test_571_peace_check_fails_on_a_peace_file_error_in_the_rig(tmp_path):
    rig, out, _state = _peace_rig(
        tmp_path, error_line='[10:00:01][no_game_date]: Error: "x" in file: "common/llmb_ITA_peace.txt"\n')
    proc = _check(rig, out)
    assert proc.returncode == 1
    assert "| #440e | fail |" in (out / "peace" / "grade.md").read_text(encoding="utf-8")


def test_571_a_journalled_post_is_what_440g_reads(tmp_path):
    from hoi4_harness import rehearsal_grade as RG

    rig, out, state = _peace_rig(tmp_path)
    session = Path(state["session"])
    run = RG.Run(session)
    assert {r.verdict for r in RG.grade(run, ["#440g"])} == {RG.NOT_EXERCISED}
    SC.journal_post(session / "ita" / RG.POSTS_LOG, tag="ITA", order=state["orders"][0], rc=0,
                    report={"passed": True, "result": "Ack(ok=1)"})
    got = RG.grade(RG.Run(session), ["#440g"])[0]
    assert got.verdict == RG.MANUAL and "1 peace_aims orders, 1 live and acked" in got.evidence[0]


def test_571_a_guard_refused_ack_still_counts_as_arrived(tmp_path):
    journal = tmp_path / "posts.jsonl"
    SC.journal_post(journal, tag="ITA", order={"name": "press"}, rc=1,
                    report={"passed": False, "result": "Ack(seq=3, op=9, args=(1,), ok=2, wall_s=0.4, "
                                                       "game_hours=1, line='')"})
    SC.journal_post(journal, tag="ITA", order={"name": "press"}, rc=1,
                    report={"passed": False, "result": "Timeout(retracted=True)"})
    rows = [json.loads(x) for x in journal.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["ok"] is True and rows[0]["ack_ok"] == 2
    assert rows[1]["ok"] is False and rows[1]["ack_ok"] is None
