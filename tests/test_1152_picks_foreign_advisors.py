"""#1152: the picks probe tests has_idea on an advisor's idea only when the country has the
character (V1-A: 189 lines of has_idea on CZE/PAR characters in SOV, FRA and ENG's picks)."""

from hoi4_harness import picks


def _probe(kind: str, character: str) -> str:
    p = picks.Pick(kind, "CZE_vladimir_prikryl", "high_command", 100.0, "pp", {}, character)
    return "\n".join(picks._probe(p))


def test_1152_an_advisor_tests_has_idea_only_behind_has_character():
    text = _probe("a", "CZE_vladimir_prikryl")
    assert ("if = { limit = { has_character = CZE_vladimir_prikryl } if = { limit = { "
            "has_idea = CZE_vladimir_prikryl } set_temp_variable = { llmb_pk_h = 1 } } }") in text
    assert "limit = { has_idea = CZE_vladimir_prikryl } log" not in text
    assert 'check_variable = { llmb_pk_h = 1 } } log = "LLMB|v5|pick|' in text


def test_1152_laws_and_spirits_keep_their_has_idea():
    text = _probe("l", "")
    assert 'if = { limit = { has_idea = CZE_vladimir_prikryl } log = "LLMB|v5|pick|' in text
    assert "has_character" not in text
