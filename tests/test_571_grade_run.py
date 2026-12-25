"""#571: the rehearsal grader reproduces rehearsal 9's verdicts, and each check can fail.

The fixture (tests/fixtures/r9_grade) is cut from rehearsal 9's scored game: the session folder's
rows around six planning turns and a big apply phase, the chat, the chat.out lines the checks
read, game.log lines at those wall times, error.log and DLL log heads, and the start save's GER
focus block. game.log is stamped in the rig's local time (UTC+1 on 2026-12-25), so the tests
read it with that offset, whatever the machine's time zone.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hoi4_harness import rehearsal_grade as RG

FIX = Path(__file__).parent / "fixtures" / "r9_grade"
ROOT = Path(__file__).resolve().parents[1]


def rig_time(ts: float) -> time.struct_time:
    return time.gmtime(ts + 3600)


@pytest.fixture
def r9(tmp_path) -> Path:
    shutil.copytree(FIX, tmp_path / "r9")
    return tmp_path / "r9"


def grade(folder: Path, **kw) -> dict[str, RG.Result]:
    run = RG.Run(folder / "run", localtime=rig_time, **kw)
    return {r.clause: r for r in RG.grade(run)}


def verdicts(folder: Path, **kw) -> dict[str, str]:
    return {k: v.verdict for k, v in grade(folder, **kw).items()}


#: What rehearsal 9's issue comments said, for the clauses the grader checks. #481a is the one
#: the grader adds to: the comment checked 19 turns (10:31-11:14) and found no game hours passing;
#: over the whole run three turns let the game run, one of them in this fixture.
R9 = {
    "#483": RG.PASS,            # "0 Malformed token lines from any llmb file"
    "#511": RG.PASS,            # "0 such lines"
    "#547a": RG.FAIL,           # #547 was filed from these error.log lines
    "#544d": RG.FAIL,           # "no line command was ever posted"
    "dll": RG.PASS,             # "attached after the 60 s gate, acks posted=1, no crash"
    "#481b": RG.FAIL,           # "plan_start date differs from the decided date in 12 of 19"
    "#564": RG.NOT_EXERCISED,   # no rehearsal 9 apply phase reached 20 orders (#564 came from r9fix-b)
    "#482a": RG.PASS,           # "all six person lines got replies marked as replies"
    "#482b": RG.PASS,           # "0 timeouts, 0 honest fallbacks, 0 STALE pages"
    "#482c": RG.NOT_EXERCISED,  # "Quiet requests ... were not exercised"
    "#545": RG.FAIL,            # "Questions asked during a clock hold got 'I don't know'"
    "#546": RG.FAIL,            # "the desk accepted GER_remilitarize_the_rhineland"
    "#558": RG.FAIL,            # #558 was filed: the first tree build was not the start save's day
    "#477a": RG.PASS,           # "the LLM's pick overrode the historical AI"
    "#477b": RG.NOT_EXERCISED,  # "no LLM event answer was observed taking effect"
    "#510a": RG.PASS,           # "(a)/(b)/(c): exercised ... (e) the live run happened"
    "#510d": RG.FAIL,           # "(d): half met ... no 'how the goals changed' notes"
    "#515a": RG.NOT_EXERCISED,  # "0 kind=30 lines"
    "#515c": RG.PASS,           # "new-front wake alert: seen live"
    "#440f": RG.NOT_EXERCISED,  # "Conference (test F) not run"
    "#435": RG.NOT_EXERCISED,   # "the mods-loaded running-game clause was not run"
}


def test_571_the_grader_reproduces_rehearsal_9s_verdicts(r9):
    got = verdicts(r9, start_save=r9 / "start_1939_08_15.hoi4")
    assert {k: got[k] for k in R9} == R9


def test_571_the_whole_run_check_finds_the_turn_rehearsal_9s_comment_missed(r9):
    res = grade(r9)["#481a"]
    assert res.verdict == RG.FAIL
    assert any("1940-07-17" in e and "455 game hours" in e for e in res.evidence)


def _drop_cycle(folder: Path, date: str) -> None:
    path = folder / "run" / "ger" / "timeline.jsonl"
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    rows = [r for r in rows if not (r["kind"] in ("plan_start", "decided") and r["date"] in
                                    (date, "1940-07-31"))]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def test_571_holds_pass_once_the_unheld_turn_is_gone(r9):
    _drop_cycle(r9, "1940-07-17")
    assert verdicts(r9)["#481a"] == RG.PASS


def test_571_without_game_log_the_hold_check_is_not_exercised(r9):
    (r9 / "game.log").unlink()
    assert verdicts(r9)["#481a"] == RG.NOT_EXERCISED


def test_571_a_malformed_production_token_fails_483_and_errlog(r9):
    with open(r9 / "error.log", "a", encoding="utf-8") as fh:
        fh.write('[10:18:03][no_game_date]: Error: "Malformed token: support_ship" in file: '
                 '"common/ai_strategy/llmb_GER_production.txt" near line: 12\n')
    got = verdicts(r9)
    assert got["#483"] == RG.FAIL and got["errlog"] == RG.FAIL


def test_571_operative_mission_and_peace_file_lines_fail_their_clauses(r9):
    with open(r9 / "error.log", "a", encoding="utf-8") as fh:
        fh.write("Error: propaganda not in script_enum_operative_mission_type in llmb_GER_espionage.txt\n")
        fh.write('Error: "Invalid scope" in file: "common/peace_conference/ai_peace/llmb_GER_peace.txt"\n')
    got = verdicts(r9)
    assert got["#511"] == RG.FAIL and got["#440e"] == RG.FAIL


def test_571_special_project_check_passes_on_a_clean_error_log(r9):
    lines = (r9 / "error.log").read_text(encoding="utf-8").splitlines()
    (r9 / "error.log").write_text("\n".join(x for x in lines if "special_projects" not in x) + "\n",
                                  encoding="utf-8")
    assert verdicts(r9)["#547a"] == RG.PASS


def test_571_a_production_line_post_passes_544(r9):
    names = {v: k for k, v in RG._ctor_names().items()}
    rva = names["CSetProductionLineAmountToProduceCommand"]
    with open(r9 / "llmb_cmd.log", "a", encoding="utf-8") as fh:
        fh.write(f"LLMB|v5|dll|ack|seq=9|ctor={rva:#x}|posted=1|guard=0|us=40|paused=1|speed=5\n")
    res = grade(r9)["#544d"]
    assert res.verdict == RG.PASS
    assert "CSetProductionLineAmountToProduceCommand" in res.evidence[0]


def test_571_a_dll_built_for_another_exe_fails(r9):
    (r9 / "llmb_cmd.log").write_text("llmb_cmd: signatures did not match; nothing posted\n",
                                     encoding="utf-8")
    assert verdicts(r9)["dll"] == RG.FAIL


def _rewrite_chat(folder: Path, edit) -> None:
    path = folder / "run" / "chat.jsonl"
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    rows = edit(rows)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def test_571_a_person_line_with_no_reply_fails_482a(r9):
    _rewrite_chat(r9, lambda rows: [r for r in rows if r.get("reply_to") != 6])
    assert verdicts(r9)["#482a"] == RG.FAIL


def test_571_quiet_asked_and_broken_fails_and_kept_passes(r9):
    def ask(rows, broken):
        base = rows[-1]["ts"]
        rows.append({"id": 90, "ts": base + 10, "date": "1941-07-01", "from": "person", "to": "GER",
                     "text": "hold off messaging me for 5 minutes"})
        rows.append({"id": 91, "ts": base + 12, "date": "1941-07-01", "from": "GER", "to": "person",
                     "reply_to": 90, "text": "sure"})
        if broken:
            rows.append({"id": 92, "ts": base + 100, "date": "1941-07-02", "from": "GER", "to": "person",
                         "text": "anyway, Kiev is next"})
        return rows

    _rewrite_chat(r9, lambda rows: ask(rows, broken=True))
    assert verdicts(r9)["#482c"] == RG.FAIL
    _rewrite_chat(r9, lambda rows: [r for r in rows if r.get("id") != 92])
    assert verdicts(r9)["#482c"] == RG.PASS


def test_571_looks_answered_during_holds_pass_545(r9):
    path = r9 / "run" / "ger" / "chat.out"
    lines = [x for x in path.read_text(encoding="utf-8").splitlines() if "game paused" not in x]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert verdicts(r9)["#545"] == RG.PASS


def test_571_paris_question_needs_a_look_at_state_16(r9):
    def ask(rows):
        rows.append({"id": 95, "ts": rows[-1]["ts"] + 5, "date": "1941-07-01", "from": "person",
                     "to": "GER", "text": "who holds Paris now?"})
        rows.append({"id": 96, "ts": rows[-1]["ts"] + 9, "date": "1941-07-01", "from": "GER",
                     "to": "person", "reply_to": 95, "text": "Paris is ours."})
        return rows

    _rewrite_chat(r9, ask)
    assert verdicts(r9)["#565"] == RG.FAIL
    with open(r9 / "run" / "ger" / "chat.out", "a", encoding="utf-8") as fh:
        fh.write("responder GER: chat looks (1.0 s): states 16, 17 (live, 0.9 s)\n")
    # the look and a reply are there; whether the reply names Paris's controller is read by a person
    assert verdicts(r9)["#565"] == RG.MANUAL


def test_571_a_start_save_without_the_focus_passes_546(r9):
    save = r9 / "start_1939_08_15.hoi4"
    save.write_text(save.read_text(encoding="utf-8").replace("GER_remilitarize_the_rhineland", "GER_x"),
                    encoding="utf-8")
    assert verdicts(r9, start_save=save)["#546"] == RG.PASS


def test_571_first_tree_build_on_the_start_day_passes_558(r9):
    save = r9 / "start_1939_08_15.hoi4"
    save.write_text(save.read_text(encoding="utf-8").replace('date="1939.8.15.1"', 'date="1939.9.1.1"'),
                    encoding="utf-8")
    assert verdicts(r9, start_save=save)["#558"] == RG.PASS


def test_571_debrief_notes_with_the_goals_section_pass_510d(r9):
    with open(r9 / "run" / "ger" / "system_GER_debrief.md", "a", encoding="utf-8") as fh:
        fh.write("\n## How your goals changed: the reviews you scheduled and their outcomes\n- poland_done\n")
    assert verdicts(r9)["#510d"] == RG.PASS


def test_571_a_landing_line_with_an_alert_passes_515a(r9):
    with open(r9 / "game.log", "a", encoding="utf-8") as fh:
        fh.write("[13:00:00][1941.09.01.04]: LLMB|v5|evt|tag=ENG|other=GER|kind=30|detail=Bretagne\n")
    assert verdicts(r9)["#515a"] == RG.FAIL                   # a line, but no alert row
    with open(r9 / "run" / "ger" / "timeline.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": 1798200000.0, "tag": "GER", "kind": "alerts", "date": "1941-09-01",
                             "idents": ["evt|30|ENG|GER"]}) + "\n")
    assert verdicts(r9)["#515a"] == RG.PASS


def test_571_a_won_conference_passes_440f_and_a_world_peace_line_fails_396g(r9):
    with open(r9 / "game.log", "a", encoding="utf-8") as fh:
        for k, d in ((39, "before"), (34, "started"), (35, "ended")):
            fh.write(f"[13:10:00][1941.10.02.01]: LLMB|v5|evt|tag=GER|other=YUG|kind={k}|detail={d}\n")
        fh.write("[13:10:00][1941.10.02.01]: LLMB|v5|pcn|tag=GER|before=1|started=9|ended=9\n")
    got = verdicts(r9)
    assert got["#440f"] == RG.PASS and got["#396g"] == RG.PASS
    with open(r9 / "game.log", "a", encoding="utf-8") as fh:
        fh.write("[13:10:00][1941.10.02.01]: LLMB|v5|diplo|k=peace|tag=GER|other=YUG|on=1\n")
    assert verdicts(r9)["#396g"] == RG.FAIL


def test_571_peace_aims_left_alone_state_taken_fails(r9, tmp_path):
    with open(r9 / "run" / "ger" / "deliver.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": 1.0, "tag": "GER", "channel": "live", "ok": True, "pending": False,
                             "order": {"name": "peace_aims", "arguments": {"leave_states": ["64"]}}}) + "\n")
    save = tmp_path / "after.hoi4"
    save.write_text('HOI4txt\ndate="1941.10.3.1"\nstates={\n\t64={\n\t\towner="GER"\n\t\tvariables={\n'
                    '\t\t\tllmb_pa_ger=2\n\t\t}\n\t}\n}\ncountries={\n\tGER={\n\t}\n}\n', encoding="utf-8")
    assert verdicts(r9, saves=[save])["#440g"] == RG.FAIL
    save.write_text(save.read_text(encoding="utf-8").replace('owner="GER"', 'owner="YUG"'), encoding="utf-8")
    assert verdicts(r9, saves=[save])["#440g"] == RG.MANUAL


def test_571_mods_loaded_with_llm_bridge_last(r9, tmp_path):
    path = r9 / "run" / "session.json"
    s = json.loads(path.read_text(encoding="utf-8"))
    s.update(vanilla=False, mods=["ugc_123.mod"])
    path.write_text(json.dumps(s), encoding="utf-8")
    dlc = tmp_path / "dlc_load.json"
    dlc.write_text(json.dumps({"enabled_mods": ["mod/ugc_123.mod", "mod/llm_bridge.mod"]}), encoding="utf-8")
    assert verdicts(r9, dlc_load=dlc)["#435"] == RG.PASS
    dlc.write_text(json.dumps({"enabled_mods": ["mod/llm_bridge.mod", "mod/ugc_123.mod"]}), encoding="utf-8")
    assert verdicts(r9, dlc_load=dlc)["#435"] == RG.FAIL


def test_571_probe_outputs_pass_and_fail(r9, tmp_path):
    ok, bad = tmp_path / "ok.txt", tmp_path / "bad.txt"
    ok.write_text("tests/live/test_456_scope_probe.py ...\n======= 3 passed in 2.0s =======\n")
    bad.write_text("FAILED tests/live/x.py::y\n======= 2 failed, 1 passed in 2.86s =======\n")
    assert verdicts(r9, probe_pytest=[ok])["probes"] == RG.PASS
    assert verdicts(r9, probe_pytest=[ok, bad])["probes"] == RG.FAIL


def test_571_every_check_returns_a_known_verdict_on_an_empty_folder(tmp_path):
    (tmp_path / "run").mkdir()
    for res in RG.grade(RG.Run(tmp_path / "run")):
        assert res.verdict in (RG.NOT_EXERCISED, RG.MANUAL), (res.clause, res.verdict, res.evidence)


def test_571_markdown_table_has_one_row_per_clause(r9):
    results = RG.grade(RG.Run(r9 / "run", localtime=rig_time))
    md = RG.render_md(results, "Rehearsal 9 scored")
    rows = [x for x in md.splitlines() if x.startswith("| #") or x.startswith("| errlog")
            or x.startswith("| dll") or x.startswith("| clock") or x.startswith("| probes")]
    assert len(rows) == len(results)
    assert md.startswith("## Rehearsal 9 scored")


def test_571_the_script_exits_1_on_a_failure_and_writes_markdown(r9, tmp_path):
    out = tmp_path / "t.md"
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "grade_run.py"), str(r9 / "run"),
                           "--only", "#483,#544", "--md", str(out)], capture_output=True, text=True)
    assert proc.returncode == 1, proc.stderr
    assert "| #544d | fail |" in out.read_text(encoding="utf-8")


def test_571_a_scenario_post_counts_for_440g(r9, tmp_path):
    save = tmp_path / "after.hoi4"
    save.write_text('HOI4txt\ndate="1941.10.3.1"\nstates={\n\t64={\n\t\towner="GER"\n\t\tvariables={\n'
                    '\t\t\tllmb_pa_ger=2\n\t\t}\n\t}\n}\ncountries={\n\tGER={\n\t}\n}\n', encoding="utf-8")
    assert verdicts(r9, saves=[save])["#440g"] == RG.NOT_EXERCISED
    posts = r9 / "run" / "ger" / "r10-posts"
    posts.mkdir(parents=True)
    (posts / "posts.jsonl").write_text(json.dumps(
        {"ts": 2.0, "tag": "GER", "channel": "live", "ok": True, "source": "r10_scenario post",
         "order": {"name": "peace_aims", "arguments": {"leave_states": ["64"]}}}) + "\n", encoding="utf-8")
    assert verdicts(r9, saves=[save])["#440g"] == RG.FAIL


def test_571_a_conference_without_kind_39_passes_but_one_without_35_fails(r9):
    with open(r9 / "game.log", "a", encoding="utf-8") as fh:
        fh.write("[13:10:00][1941.10.02.01]: LLMB|v5|evt|tag=GER|other=YUG|kind=34|detail=started\n")
    assert verdicts(r9)["#440f"] == RG.FAIL        # began, never ended
    with open(r9 / "game.log", "a", encoding="utf-8") as fh:
        fh.write("[13:11:00][1941.10.03.01]: LLMB|v5|evt|tag=GER|other=YUG|kind=35|detail=ended\n")
    assert verdicts(r9)["#440f"] == RG.PASS        # no kind 39: normal (llm_bridge_on_actions.txt)


def _apply_phase(r9, n: int, wall: float, *, acked: bool = True) -> None:
    t0 = 1798300000.0
    with open(r9 / "run" / "ger" / "timeline.jsonl", "a", encoding="utf-8") as fh:
        for step, ts in (("begin", t0 - 5), ("apply", t0), ("end", t0 + wall)):
            fh.write(json.dumps({"ts": ts, "tag": "GER", "kind": "clock_hold", "step": step,
                                 "date": "1942-01-01"}) + "\n")
    with open(r9 / "run" / "ger" / "deliver.jsonl", "a", encoding="utf-8") as fh:
        for i in range(n):
            ts = t0 + (i + 1) * wall / (n + 1)
            fh.write(json.dumps({"ts": ts, "tag": "GER", "channel": "queued", "ok": True,
                                 "order": {"name": "pick_focus"}, "why": "waiting for the ack"}) + "\n")
            fh.write(json.dumps({"ts": ts, "tag": "GER", "channel": "live" if acked or i else "plan",
                                 "ok": True, "pending": False, "order": {"name": "pick_focus"}}) + "\n")


def test_571_apply_phase_counts_orders_not_queue_steps(r9):
    _apply_phase(r9, 12, 30.0)                     # 24 rows, 12 orders: under the 20-order bar
    assert verdicts(r9)["#564"] == RG.NOT_EXERCISED


def test_571_a_fast_acked_apply_passes_564_and_a_slow_one_fails(r9, tmp_path):
    fast = tmp_path / "fast"
    shutil.copytree(r9, fast)
    _apply_phase(fast, 24, 8.0)
    assert verdicts(fast, game_log=None)["#564"] == RG.PASS
    _apply_phase(r9, 24, 52.0)
    assert verdicts(r9)["#564"] == RG.FAIL


def test_571_a_fast_apply_with_an_order_not_acked_fails_564(r9):
    _apply_phase(r9, 24, 8.0, acked=False)
    got = grade(r9)["#564"]
    assert got.verdict == RG.FAIL and "1 with an order not acked live" in got.evidence[0]


def test_571_a_look_missed_for_another_reason_fails_545(r9):
    out = r9 / "run" / "ger" / "chat.out"
    keep = [s for s in out.read_text(encoding="utf-8").splitlines() if "chat looks (" not in s]
    out.write_text("\n".join(keep + ["responder GER: chat looks (1.0 s): states 16 (live, 0.9 s)"]) + "\n",
                   encoding="utf-8")
    assert verdicts(r9)["#545"] == RG.PASS
    with open(out, "a", encoding="utf-8") as fh:
        fh.write("responder GER: chat looks (1.0 s): FRA (not live, 0.0 s); missed: FRA: the live query "
                 "could not run: timeout\n")
    assert verdicts(r9)["#545"] == RG.FAIL


def test_571_an_unreadable_start_save_does_not_pass_546(r9, tmp_path):
    binary = tmp_path / "bin.hoi4"
    binary.write_bytes(b"HOI4bin" + bytes(64))
    assert verdicts(r9, start_save=binary)["#546"] == RG.NOT_EXERCISED


def test_571_a_live_session_finds_the_user_dirs_logs(tmp_path):
    user = tmp_path / "user"
    session = user / "harness-runs" / "play-hai-vs-ger"
    shutil.copytree(FIX / "run", session)
    (user / "logs").mkdir()
    shutil.copy(FIX / "game.log", user / "logs" / "game.log")
    shutil.copy(FIX / "error.log", user / "logs" / "error.log")
    (user / "dlc_load.json").write_text('{"enabled_mods": ["mod/a.mod", "mod/llm_bridge.mod"]}',
                                        encoding="utf-8")
    run = RG.Run(session, localtime=rig_time)
    assert run.game_log == user / "logs" / "game.log"
    assert run.error_log == user / "logs" / "error.log"
    assert run.dlc_load == user / "dlc_load.json"
    got = {r.clause: r.verdict for r in RG.grade(run)}
    assert got["#547a"] == RG.FAIL and got["#483"] == RG.PASS


def test_571_a_missing_log_path_is_refused_not_graded_clean(r9, tmp_path):
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "grade_run.py"), str(r9 / "run"),
                           "--error-log", str(tmp_path / "typo.log")], capture_output=True, text=True)
    assert proc.returncode == 2 and "typo.log" in proc.stderr
    run = RG.Run(r9 / "run", error_log=tmp_path / "typo.log")
    got = {r.clause: r.verdict for r in RG.grade(run, ["errlog", "#483"])}
    assert set(got.values()) == {RG.NOT_EXERCISED}
