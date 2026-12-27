"""#824: the LLM sees the modifiers on states, as a player does by hovering a state.

The save below is laid out as a 1.20 text save writes its ``states`` block (R10_S4e_1942 and
SOAK_ger-1939-42_leg2, checked 12-27): a timed, scoped dynamic modifier; one with variable values;
an ``add_state_modifier`` block; resistance threshold modifiers with the occupation numbers; and
intelligence-network targeted modifiers keyed by the country they apply to.
"""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import state_modifiers as SM
from hoi4_harness import world as W
from hoi4_harness.types import GameState

DYNAMIC = """sabotaged_resources = {
\tremove_trigger = { ROOT = { has_resistance = no } }
\ticon = GFX_modifiers_sabotaged_resource
\ttemporary_state_resource_oil = sabotaged_oil
\ttemporary_state_resource_steel = sabotaged_steel
}

GER_blitzkrieg_modifier_lvl_3 = { #Attack bonuses for Germany in enemy states
\tenable = { always = yes }
\ticon = GFX_modifiers_GER_blitzkrieg
\tbreakthrough_factor = 0.1
\tarmy_armor_attack_factor = 0.15
\tcustom_modifier_tooltip = GER_motor_and_mech_attack_tt
}

dense_rural_infrastructure = { #State Modifier
\tenable = { always = yes }
\tlocal_non_core_supply_impact_factor = 0.4
}
"""

RESISTANCE = """resistance_25 = {
\ttype = state_resistance_modifier
\tthreshold = 25
\tstate_modifier = {
\t\tresistance_garrison_penetration_chance = 0.5
\t}
}
"""

LOC = {"sabotaged_resources": "Sabotaged Resource", "GER_blitzkrieg_modifier": "Blitzkrieg",
       "GER_blitzkrieg_modifier_lvl_3": "$GER_blitzkrieg_modifier$",
       "resistance_25": "Organized Resistance", "dense_rural_infrastructure": "Densely Populated Rural Area"}


def _state(sid: int, owner: str, body: str = "", controller: str | None = None) -> str:
    ctl = f'\t\tcontroller="{controller}"\n' if controller else ""
    return (f"\t{sid}={{\n\t\tbuildings={{\n\t\t\tinfrastructure={{\n\t\t\t\tlevel=2\n\t\t\t}}\n\t\t}}\n"
            f'\t\towner="{owner}"\n{ctl}\t\tresistance={{\n\t\t}}\n\t\tflags={{\n\t\t}}\n'
            f"{body}\t\tvariables={{\n\t\t\trandom={{ 1 2 }}\n\t\t}}\n\t}}\n")


BLITZ = ('\t\tdynamic_modifier={\n\t\t\tmodifier={\n\t\t\t\tmodifier="GER_blitzkrieg_modifier_lvl_3"\n'
         '\t\t\t\ttag="GER"\n\t\t\t\tenabled=yes\n\t\t\t\tdays=43\n\t\t\t}\n\t\t}\n')
SABOTAGE = ('\t\tdynamic_modifier={\n\t\t\tmodifier={\n\t\t\t\tmodifier="sabotaged_resources"\n'
            '\t\t\t\tvalue={\n\t\t\t\t\t0 -12 \n\t\t\t\t}\n\t\t\t\tenabled=yes\n\t\t\t\tdays=117\n'
            '\t\t\t}\n\t\t}\n')
RURAL = ('\t\tdynamic_modifier={\n\t\t\tmodifier={\n\t\t\t\tmodifier="dense_rural_infrastructure"\n'
         '\t\t\t\tenabled=yes\n\t\t\t}\n\t\t}\n')
SCRIPTED = ('\t\tmodifier={\n\t\t\tlocal_non_core_manpower=0.25\n\t\t\tadded_modifier={\n'
            '\t\t\t\tdata=0\n\t\t\t\tlocal_non_core_manpower=0.25\n\t\t\t}\n\t\t}\n')
OCCUPIED = ('\t\tresistance={\n\t\t\tresistance=61.259\n\t\t\tresistance_speed=0.196\n'
            '\t\t\tresistance_target=62.568\n\t\t\tcompliance=15.47595\n\t\t\tcompliance_speed=0.00661\n'
            '\t\t\toccupied_country_tag="LUX"\n\t\t\toperational_status=yes\n'
            '\t\t\tresistance_modifiers={\n\t\t\t\t"resistance_25"\n\t\t\t}\n\t\t}\n')
INTEL = ('\t\tactive_targeted_modifier={\nGER={\n\t\t\t\tmax_planning_factor=-0.3\n'
         '\t\t\t\tadded_modifier={\n\t\t\t\t\tdata=0\n'
         '\t\t\t\t\tname="\x13operative_mission_icons_small|1\x13Enemy Intel Network"\n'
         '\t\t\t\t\tmax_planning_factor=-0.3\n\t\t\t\t}\n\t\t\t}\nENG={\n\t\t\t\tplanning_speed=0.45\n'
         '\t\t\t\tadded_modifier={\n\t\t\t\t\tdata=0\n'
         '\t\t\t\t\tname="\x13operative_mission_icons_small|1\x13Intel Network"\n'
         '\t\t\t\t\tplanning_speed=0.45\n\t\t\t\t}\n\t\t\t}\n\t\t}\n')


def save(*, sabotage=True, rural=True) -> str:
    # The occupied state's own resistance block replaces the empty one _state writes.
    occupied = _state(8, "LUX", "", "GER").replace("\t\tresistance={\n\t\t}\n", OCCUPIED, 1)
    occupied = occupied.replace("\t\tvariables=", INTEL + "\t\tvariables=", 1)
    states = (_state(1, "FRA", SABOTAGE if sabotage else "")
              + _state(5, "POL", BLITZ, "GER")
              + occupied
              + _state(335, "HOL", SCRIPTED)
              + _state(64, "GER", RURAL if rural else ""))
    return ('HOI4txt\ndate="1942.5.1.12"\n'
            "equipments={\n\tx={\n\t\tid={ id=5 type=70 }\n\t}\n}\n"
            f"states={{\n{states}}}\n"
            "division_templates={\n}\ncountries={\n\tGER={\n\t}\n}\n")


def _index(tmp_path):
    dyn, res = tmp_path / "dyn.txt", tmp_path / "res.txt"
    dyn.write_text(DYNAMIC, encoding="utf-8")
    res.write_text(RESISTANCE, encoding="utf-8")
    files = {"common/dynamic_modifiers": [dyn], "common/resistance_compliance_modifiers": [res]}
    index = SimpleNamespace(playset=SimpleNamespace(layered=lambda folder, *a: files.get(folder, [])),
                            states={})
    return index


def _loc(monkeypatch):
    from hoi4_harness import pathchoice

    monkeypatch.setattr(pathchoice, "_localisation",
                        lambda index, wanted: {k: LOC[k] for k in wanted if k in LOC})


def test_824_the_save_gives_each_states_modifiers():
    mods = SM.read(save())
    blitz = mods[5].modifiers[0]
    assert (blitz.id, blitz.kind, blitz.applies_to, blitz.days) == (
        "GER_blitzkrieg_modifier_lvl_3", "dynamic", "GER", 43)
    assert mods[5].owner == "POL" and mods[5].controller == "GER"
    assert mods[1].modifiers[0].values == [0.0, -12.0] and mods[1].modifiers[0].days == 117
    assert mods[335].modifiers[0].kind == "state_modifier"
    assert mods[335].modifiers[0].effects == {"local_non_core_manpower": 0.25}
    kinds = [(m.kind, m.id, m.applies_to) for m in mods[8].modifiers]
    assert kinds == [("resistance", "resistance_25", None),
                     ("intel_network", "Enemy Intel Network", "GER"),
                     ("intel_network", "Intel Network", "ENG")]
    assert mods[8].occupation["compliance"] == "15.47595"
    assert mods[8].occupation["occupied_country_tag"] == "LUX"


def test_824_each_modifier_has_its_localised_name_effects_days_and_scope(tmp_path, monkeypatch):
    _loc(monkeypatch)
    index = _index(tmp_path)
    mods = SM.read(save())
    blitz = SM.describe(mods[5], "GER", index)["modifiers"][0]
    assert blitz == {"name": "Blitzkrieg", "id": "GER_blitzkrieg_modifier_lvl_3", "kind": "dynamic",
                     "effects": "breakthrough_factor = 0.1, army_armor_attack_factor = 0.15",
                     "days_left": 43, "applies_to": "you"}
    assert SM.describe(mods[5], "POL", index)["modifiers"][0]["applies_to"] == "GER"
    sabotage = SM.describe(mods[1], "GER", index)["modifiers"][0]
    assert sabotage["name"] == "Sabotaged Resource" and sabotage["days_left"] == 117
    assert sabotage["effects"] == "now: temporary_state_resource_steel = -12"   # the save's values
    scripted = SM.describe(mods[335], "HOL", index)["modifiers"][0]
    assert scripted["kind"] == "state_modifier" and scripted["effects"] == "local_non_core_manpower = 0.25"
    out = SM.describe(mods[8], "GER", index)
    assert [r["name"] for r in out["modifiers"]] == ["Organized Resistance", "Enemy Intel Network"]
    assert out["modifiers"][0]["effects"] == "resistance_garrison_penetration_chance = 0.5"
    assert out["occupation"]["resistance"] == "61.259"
    assert "does not record" in out["modifiers_note"]


def test_824_only_what_a_player_could_see(tmp_path, monkeypatch):
    _loc(monkeypatch)
    mods = SM.read(save())
    # Someone else's occupation: the resistance modifier and numbers, and GER's network, are not ITA's.
    out = SM.describe(mods[8], "ITA", _index(tmp_path))
    assert out["modifiers"] == [] and "occupation" not in out
    # England sees its own network and no one else's.
    eng = SM.describe(mods[8], "ENG", _index(tmp_path))["modifiers"]
    assert [r["name"] for r in eng] == ["Intel Network"]
    # Dynamic modifiers are on the state view for anyone who opens it.
    assert SM.describe(mods[1], "ITA", _index(tmp_path))["modifiers"][0]["id"] == "sabotaged_resources"


def _pic(tmp_path, text: str, me: str = "GER", borders=None):
    path = tmp_path / "save.hoi4"
    path.write_text(text, encoding="utf-8")
    world = W.World(date="1942.5.1", path=path, player=None)
    world.states = {1: W.StatePicture(1, "FRA"), 5: W.StatePicture(5, "POL", controller="GER"),
                    8: W.StatePicture(8, "LUX", controller="GER"), 335: W.StatePicture(335, "HOL"),
                    64: W.StatePicture(64, "GER")}
    return W.Picture(me=me, date="1942.5.1", own=[], contact={}, foreign={},
                     borders=borders if borders is not None else {1: ("FRA", "plains")}, world=world)


def test_824_view_state_shows_the_modifiers(tmp_path, monkeypatch):
    _loc(monkeypatch)
    pic = _pic(tmp_path, save())
    out = W.query(pic, "state", "5", _index(tmp_path))
    assert out["view"] == "state"
    assert [m["name"] for m in out["modifiers"]] == ["Blitzkrieg"]
    assert out["modifiers"][0]["days_left"] == 43
    occupied = W.query(pic, "state", "8", _index(tmp_path))
    assert occupied["occupation"]["occupied_country_tag"] == "LUX"


def _observer(index):
    obs = SimpleNamespace(me="GER", index=index, _key=None)
    obs.picture = lambda state: None
    return obs


def test_824_the_brief_says_when_an_own_or_front_state_gains_or_loses_one(tmp_path, monkeypatch):
    _loc(monkeypatch)
    index = _index(tmp_path)
    obs = _observer(index)
    run = lambda pic: W.WorldObserver.state_modifier_lines(obs, GameState(country="GER"), pic)  # noqa: E731
    before = tmp_path / "a"
    before.mkdir()
    obs._key = ("a",)
    assert run(_pic(before, save(sabotage=False, rural=False))) == []    # the first save: no change
    after = tmp_path / "b"
    after.mkdir()
    obs._key = ("b",)
    lines = run(_pic(after, save(sabotage=True, rural=True)))
    assert len(lines) == 1
    line = lines[0]
    # state 1 is across the border (pic.borders); state 64 is GER's own.
    assert "state 1 (1) gained Sabotaged Resource (sabotaged_resources)" in line
    assert "state 64 (64) gained Densely Populated Rural Area (dense_rural_infrastructure)" in line
    # A timer counting down, or a state that is neither own nor front (335), is no change.
    third = tmp_path / "c"
    third.mkdir()
    obs._key = ("c",)
    lines = run(_pic(third, save(sabotage=False, rural=True).replace("days=43", "days=13")))
    assert lines == ["  State modifiers since the previous save (your states and the states across "
                     "your borders; view=state id=<n> for effects): state 1 (1) lost Sabotaged "
                     "Resource (sabotaged_resources)"]


def test_824_the_brief_ignores_states_out_of_sight(tmp_path, monkeypatch):
    _loc(monkeypatch)
    obs = _observer(_index(tmp_path))
    run = lambda pic: W.WorldObserver.state_modifier_lines(obs, GameState(country="GER"), pic)  # noqa: E731
    for name, text in (("a", save(sabotage=False)), ("b", save(sabotage=True))):
        folder = tmp_path / name
        folder.mkdir()
        obs._key = (name,)
        lines = run(_pic(folder, text, borders={}))      # state 1 is French and not on a border
    assert lines == []


def test_824_a_save_not_laid_out_by_the_game_reads_the_same(tmp_path):
    """The fast read goes by the save's layout; a compact text falls back to the token pass and
    finds the same modifiers."""
    text = save()
    start = text.index("states={")
    assert SM._scan_layout(text, start) is not None
    compact = text.replace("\n", " ").replace("\t", "")
    laid, flat = SM._read(text, None), SM._read(compact, None)
    assert SM._scan_layout(compact, compact.index("states={")) is None
    assert {s: [(m.kind, m.id, m.days, m.applies_to) for m in v.modifiers] for s, v in laid.items()} == \
        {s: [(m.kind, m.id, m.days, m.applies_to) for m in v.modifiers] for s, v in flat.items()}
