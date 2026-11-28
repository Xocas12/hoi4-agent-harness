"""#139: division names as the army screen shows them, from the save's name_order and the
template's names group (live 11-28, GER 1940: name_order 7 of GER_Inf_01 is
"7. Infanterie-Division")."""

from hoi4_harness import world as W
from hoi4_harness.division_names import DivisionNames, roman

GROUPS = '''
# a comment { with braces }
GER_Inf_01 = {
    name = "Infantry Divisions"
    for_countries = { GER }
    fallback_name = "%d. Infanterie-Division"
    ordered = {
        1 = { "%d. Infanterie-Division" }
        44 = { "%d. Reichsgrenadier-Division Hoch- und Deutschmeister" "desc" }
    }
}
GER_Pz_01 = {
    fallback_name = "%d. Panzer-Division"
}
ITA_Alp_01 = {
    ordered = { 3 = { "%s Divisione Alpina" } }
}
'''


def names():
    return DivisionNames.from_texts([GROUPS])


def test_139_ordered_fallback_roman_and_own_names():
    n = names()
    assert n.name("GER_Inf_01", 7) == "7. Infanterie-Division"           # the fallback
    assert n.name("GER_Inf_01", 44).startswith("44. Reichsgrenadier-Division")
    assert n.name("GER_Pz_01", 2) == "2. Panzer-Division"
    assert n.name("ITA_Alp_01", 3) == "III Divisione Alpina"
    assert n.name("GER_Inf_01", 7, own="Grossdeutschland") == "Grossdeutschland"
    assert n.name("NOPE", 7) is None and n.name("ITA_Alp_01", 9) is None
    assert roman(1940) == "MCMXL"


def test_139_the_save_reader_names_each_division_through_its_template():
    country = {"units": {"division": [
        {"id": {"id": 27, "type": 51}, "location": 6504,
         "division_template_id": {"id": 617, "type": 52},
         "division_name": {"type": 0, "name_order": 7}},
        {"id": {"id": 28, "type": 51}, "location": 6504,
         "division_template_id": {"id": 617, "type": 52},
         "division_name": {"name": "Grossdeutschland"}}]}}
    out = W.read_divisions(country, "GER", {"617": "Infantry 1938 A"}, None,
                           groups={"617": "GER_Inf_01"}, names=names())
    assert [d.name for d in out] == ["7. Infanterie-Division", "Grossdeutschland"]
    assert W._division(out[0], None)["name"] == "7. Infanterie-Division"


def test_139_without_name_lists_the_division_is_unnamed_not_wrong():
    country = {"units": {"division": [{"id": {"id": 27, "type": 51}, "location": 6504,
                                       "division_template_id": {"id": 617, "type": 52},
                                       "division_name": {"name_order": 7}}]}}
    out = W.read_divisions(country, "GER", {"617": "Infantry"}, None)
    assert out[0].name == "" and "name" not in W._division(out[0], None)
