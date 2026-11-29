"""#234 item 7: the sensing audit lists the save facts a brief left out."""

from __future__ import annotations

import json

from hoi4_harness.cli import main
from hoi4_harness.sensing_audit import audit, facts, render

SAVE = (
    'HOI4txt\nplayer="GER"\ndate="1939.9.1.1"\ncountries={\n'
    "\tGER={\n\t\tpolitics={\n\t\t\truling_party=fascism\n"
    "\t\t\tideas={ war_economy extensive_conscription GER_mefo_bills krupp }\n\t\t}\n"
    "\t\tdiplomacy={\n\t\t\tactive_relations={\n\t\t\t\tPOL={\n"
    '\t\t\t\t\twar_relation={ first="GER" second="POL" }\n\t\t\t\t}\n'
    "\t\t\t\tFIN={\n\t\t\t\t\tguarantee={\n\t\t\t\t\t\tfirst=\"GER\"\n\t\t\t\t\t\tsecond=\"FIN\"\n"
    "\t\t\t\t\t}\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n\tPOL={\n\t\tcapital=10\n\t}\n}\n"
)


def test_234_facts_are_wars_laws_and_guarantees_given():
    found = [f.what for f in facts(SAVE, "GER")]
    assert "at war with POL" in found
    assert "law war_economy" in found and "law extensive_conscription" in found
    assert not any("mefo" in f or "krupp" in f for f in found)       # ideas that are not laws
    assert "you guarantee FIN" in found


def run_with(tmp_path, brief):
    run, saves = tmp_path / "run", tmp_path / "saves"
    run.mkdir()
    saves.mkdir()
    (saves / "GER_1939_09_01_01.hoi4").write_text(SAVE, encoding="utf-8")
    (saves / "GER_1939_09_02_01.hoi4").write_text(SAVE.replace("FIN", "NOR"), encoding="utf-8")
    (run / "harness_saves.json").write_text(json.dumps(
        {"saves": [{"name": "GER_1939_09_01_01.hoi4", "date": "1939-09-01"}]}), encoding="utf-8")
    (run / "transcript.jsonl").write_text(json.dumps(
        {"kind": "observe", "date": "1939-09-03", "brief": brief}) + "\n", encoding="utf-8")
    return run, saves


def test_234_a_brief_that_misses_a_fact_is_reported_with_the_runs_own_save(tmp_path):
    run, saves = run_with(tmp_path, "AT WAR with POL. Laws: war_economy, extensive_conscription")
    rows = audit(run, saves, "GER")
    assert rows == [{"date": "1939-09-03", "save": "GER_1939_09_01_01.hoi4", "save_age": 2,
                     "facts": 4, "missed": ["you guarantee FIN"]}]        # not the other run's NOR
    assert "1 of 4 save facts not in the brief" in render(rows)


def test_234_the_command_writes_the_report(tmp_path, capsys):
    run, saves = run_with(tmp_path, "nothing")
    assert main(["sensing-audit", "--run-dir", str(run), "--save-dir", str(saves)]) == 0
    assert "4 of 4 save facts not in the brief" in (run / "sensing-audit.md").read_text(encoding="utf-8")
    assert main(["sensing-audit", "--run-dir", str(tmp_path / "none")]) == 1
