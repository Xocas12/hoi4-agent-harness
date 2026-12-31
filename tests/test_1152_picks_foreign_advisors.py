"""#1152: the picks probe draws an advisor only when the country has the character. V1-A: 189
lines of has_idea on CZE/PAR characters in SOV, FRA and ENG's picks; V1-B: 11,245 such lines and
false wakes ("you can take something new: advisor CZE_sergej_ingr", ENG held the clock 32 times),
because #1153 guarded has_idea but the row still printed s=1 for a character ENG did not have."""

from hoi4_harness import picks


def _probe(kind: str, character: str) -> str:
    p = picks.Pick(kind, "CZE_vladimir_prikryl", "high_command", 100.0, "pp", {}, character)
    return "\n".join(picks._probe(p))


def test_1152_an_advisor_row_is_drawn_only_with_its_character():
    text = _probe("a", "CZE_vladimir_prikryl")
    drawn = "\tif = { limit = { has_character = CZE_vladimir_prikryl }"
    assert drawn in text
    # has_idea and every printed state sit after the has_character test: without the character
    # the state stays 0 (not drawn), and the row prints nothing or a drop (s=-1)
    assert text.index(drawn) < text.index("has_idea = CZE_vladimir_prikryl")
    assert text.index(drawn) < text.index("set_temp_variable = { llmb_pk_t = 2 }")


def test_1152_laws_and_spirits_have_no_character_test():
    text = _probe("l", "")
    assert "has_idea = CZE_vladimir_prikryl" in text
    assert "has_character" not in text
