"""#234 item 1: the game's AI's plans from the save's ai block, named by a calibrated table."""

from __future__ import annotations

from hoi4_harness import ai_intent as AI


def save(ger_ai: str, tib_ai: str = "") -> str:
    return (
        'HOI4txt\nplayer="GER"\nversion="Operation Postern v1.20.1.0.0fd1 (0976)"\n'
        "countries={\n"
        f"\tGER={{\n\t\tcapital=64\n\t\tai={{\n{ger_ai}\t\t}}\n\t}}\n"
        "\tENG={\n\t\tcapital=126\n\t}\n"
        "\tSOV={\n\t\tcapital=219\n\t}\n"
        f"\tTIB={{\n\t\tai={{\n{tib_ai}\t\t}}\n\t}}\n"
        "\tBHU={\n\t\tcapital=1\n\t}\n"
        "}\n"
    )


ORDER = ["GER", "ENG", "SOV", "TIB", "BHU"]


def test_234_entries_are_read_from_the_countrys_own_ai_block():
    text = save("\t\t\tai_strategy={ type=13 id=2 value=6090 }\n"
                "\t\t\tai_strategy={ type=8 id=3 value=800 }\n",
                "\t\t\tai_strategy={ type=13 id=1 value=5 }\n")
    assert AI.entries(text, "GER") == [(13, 2, 6090), (8, 3, 800)]
    assert AI.entries(text, "TIB") == [(13, 1, 5)]
    assert AI.save_version(text) == "1.20"


def test_234_calibration_names_types_by_their_planted_weights():
    planted = "".join(f"\t\t\tai_strategy={{ type={20 + n} id=5 value={AI.CALIBRATION_BASE + n} }}\n"
                      for n, _ in enumerate(AI.CALIBRATED, 1))
    noise = "\t\t\tai_strategy={ type=99 id=1 value=3101 }\n"    # a weight aimed elsewhere
    table = AI.calibrate(save("", planted + noise), order=ORDER)
    assert table[21] == "alliance" and table[27] == "declare_war"
    assert 99 not in table and len(table) == len(AI.CALIBRATED)
    lines = AI.calibration_lines()
    assert lines[0] == ('eval_effect TIB = { add_ai_strategy = { type = alliance id = "BHU" '
                        f"value = {AI.CALIBRATION_BASE + 1} }} }}")


def test_234_the_brief_puts_war_plans_toward_peaceful_countries_first():
    text = save("\t\t\tai_strategy={ type=27 id=3 value=800 }\n"
                "\t\t\tai_strategy={ type=33 id=2 value=900 }\n"
                "\t\t\tai_strategy={ type=99 id=2 value=5000 }\n")
    types = {27: "declare_war", 33: "protect"}
    found = AI.plans(text, "GER", ORDER, types)
    lines = AI.brief_lines(found, at_war={"ENG"})
    assert lines[1] == "  declare_war SOV 800  <- not at war yet"
    assert lines[2] == "  protect ENG 900"
    assert not any("type 99" in line for line in lines)            # unnamed types stay out
    assert "avoid_war" in lines[-1]


def test_234_without_a_table_the_brief_says_nothing(tmp_path):
    assert AI.load_types("1.20", tmp_path / "none.json") == {}
    found = AI.plans(save("\t\t\tai_strategy={ type=27 id=3 value=800 }\n"), "GER", ORDER, {})
    assert AI.brief_lines(found) == []


def test_234_a_table_round_trips_per_version(tmp_path):
    path = tmp_path / "types.json"
    AI.save_types("1.20", {27: "declare_war"}, path)
    AI.save_types("1.19", {5: "protect"}, path)
    assert AI.load_types("1.20", path) == {27: "declare_war"}
    assert AI.load_types("1.19", path) == {5: "protect"}


def test_234_the_brief_reads_only_the_players_own_ai(tmp_path, monkeypatch):
    # Fair play: another country's plans are hidden from a human player without debug mode.
    # #688: was a substring of intent_lines' source; now the lines intent_lines returns.
    from types import SimpleNamespace

    from hoi4_harness.world import WorldObserver

    path = tmp_path / "autosave.hoi4"
    path.write_text(save("\t\t\tai_strategy={ type=27 id=3 value=800 }\n",
                         "\t\t\tai_strategy={ type=27 id=5 value=5000 }\n"
                         "\t\t\tai_strategy={ type=33 id=1 value=4000 }\n"), encoding="utf-8")
    monkeypatch.setattr(AI, "load_types", lambda version, *a: {27: "declare_war", 33: "protect"})

    def lines_for(me):
        observer = WorldObserver.__new__(WorldObserver)
        observer.me = me
        observer.refresh = lambda state: SimpleNamespace(path=path, enemies=set())
        return observer.intent_lines(None)

    ger = lines_for("GER")
    assert any("declare_war SOV 800" in line for line in ger)
    assert not any("BHU" in line or "protect" in line for line in ger)      # TIB's plans stay out
    tib = lines_for("TIB")
    assert any("declare_war BHU 5000" in line for line in tib) and not any("SOV" in x for x in tib)
