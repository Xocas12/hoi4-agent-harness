"""#1139: the alert strip's recruit and deploy, doctrine and raid icons in the game's words, on the
views a model reads (rows A10, A45, A52, A54). The saves are small and synthetic, in the layout a
1.20 save writes (the deployment block as training_view's docstring, the doctrine block as
test_847's)."""

from __future__ import annotations

from pathlib import Path

from hoi4_harness import country_screens as C
from hoi4_harness import projects_raids as PR
from hoi4_harness import savescan as S
from hoi4_harness import training_view as T
from hoi4_harness.identifiers import IdentifierIndex, Playset


def _deployment(lines: str) -> str:
    return ("HOI4txt\ndate=\"1938.5.1.12\"\ncountries={\n\tSWE={\n\t\tdeployment={\n"
            "\t\t\tmilitary_deployment_conveyor={\n\t\t\t\tname=\"Infantry Division\"\n"
            "\t\t\t\tamount=4\n\t\t\t\tpriority=1\n" + lines + "\t\t\t}\n\t\t}\n\t}\n}\n")


def _line(training: float, amount: int = 1) -> str:
    return (f"\t\t\t\tmilitary_deployment_line={{\n\t\t\t\t\tamount={amount}\n"
            f"\t\t\t\t\tmilitary_deployment={{\n\t\t\t\t\t\ttraining={training}\n"
            "\t\t\t\t\t\tmax_manpower=10000\n\t\t\t\t\t}\n\t\t\t\t}\n")


def test_1139_a10_a_division_with_a_full_bar_reads_as_deploy_units():
    out = T.view(S.SaveScan(_deployment(_line(1.0, 2) + _line(0.4))), "SWE", None)
    assert out["alert_strip"] == ["Deploy Units: you have units ready for deployment: 2 x Infantry "
                                  "Division (training done, waiting in the queue)"]


def test_1139_a10_a45_no_icon_while_divisions_train_short_of_a_full_bar():
    out = T.view(S.SaveScan(_deployment(_line(0.99))), "SWE", None)
    assert "alert_strip" not in out


def test_1139_a45_an_empty_queue_reads_as_no_divisions_in_basic_training():
    out = T.view(S.SaveScan(_deployment("")), "SWE", None)
    assert out["alert_strip"] == ["No Divisions in basic training: you are currently not training "
                                  "any new divisions"]


DOCTRINE_FILES = {
    "common/doctrines/grand_doctrines/land.txt": """mobile_warfare = {
    folder = land
    xp_cost = 100
    xp_type = army
    tracks = { infantry armor }
}
""",
    "common/doctrines/grand_doctrines/air.txt": """strategic_destruction = {
    folder = air
    xp_cost = 100
    xp_type = air
    tracks = { bombers }
}
battlefield_support = {
    folder = air
    xp_cost = 100
    xp_type = air
    tracks = { bombers }
    available = { has_tech = cas1 }
}
""",
    "common/doctrines/subdoctrines/land/infantry.txt": """mobile_infantry = {
    track = infantry
    xp_cost = 50
    xp_type = army
}
mass_infantry = {
    track = infantry
    xp_cost = 30
    xp_type = army
    xor = { massed_armor }
}
""",
    "common/doctrines/subdoctrines/land/armor.txt": """blitz_armor = {
    track = armor
    xp_cost = 80
    xp_type = army
}
massed_armor = {
    track = armor
    xp_cost = 20
    xp_type = army
    xor = { blitz_armor }
}
""",
    "common/doctrines/folders/doctrine_folders.txt": "land = { allowed = { always = yes } }\n"
                                                     "air = { allowed = { always = yes } }\n",
    "localisation/english/d_l_english.yml": "l_english:\n mobile_infantry:0 \"Mobile Infantry\"\n"
                                            " strategic_destruction:0 \"Strategic Destruction\"\n",
}

DOCTRINE_SAVE = """HOI4txt
date="1938.5.1.12"
countries={
\tSWE={
\t\tpolitics={
\t\t}
\t}
}
doctrine={
\tcountries={
\t\t{
\t\t}
\t\t{
\t\t\tfolder={
\t\t\t\t{
\t\t\t\t\tgrand_doctrine="mobile_warfare"
\t\t\t\t\tfolder="land"
\t\t\t\t\ttracks={
\t\t\t\t\t\t{
\t\t\t\t\t\t\tmastery=0
\t\t\t\t\t\t}
\t\t\t\t\t\t{
\t\t\t\t\t\t\tsub_doctrine="massed_armor"
\t\t\t\t\t\t\tmastery=10
\t\t\t\t\t\t}
\t\t\t\t\t}
\t\t\t\t}
\t\t\t\t{
\t\t\t\t\tfolder="air"
\t\t\t\t}
\t\t\t}
\t\t}
\t}
}
"""


def _doctrine_index(tmp_path: Path):
    for rel, text in DOCTRINE_FILES.items():
        path = tmp_path / "game" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8-sig" if rel.endswith(".yml") else "utf-8")
    return IdentifierIndex(playset=Playset.from_paths(tmp_path / "game"))


def test_1139_a52_doctrines_the_pools_cover_in_an_empty_folder_or_track(tmp_path):
    index = _doctrine_index(tmp_path)
    scan = S.SaveScan(DOCTRINE_SAVE)
    text = C.doctrine_unlock(scan, index, "SWE", {"army": {"now": 60.0}, "air": {"now": 150.0}})
    # the infantry track is empty: Mobile Infantry (50 <= 60), not mass_infantry (xor with the held
    # massed armor); the armor track holds massed armor;
    # the air folder has no grand doctrine: both air grands (150 >= 100), one with a condition
    assert text == ("Doctrines available: you can unlock new doctrines: battlefield_support (100 air "
                    "experience; its conditions not checked), Mobile Infantry (50 army experience), "
                    "Strategic Destruction (100 air experience)")


def test_1139_a52_a_filled_track_offers_nothing_however_rich_the_pool(tmp_path):
    index = _doctrine_index(tmp_path)
    text = C.doctrine_unlock(S.SaveScan(DOCTRINE_SAVE), index, "SWE", {"army": {"now": 500.0}})
    assert text == "Doctrines available: you can unlock new doctrines: Mobile Infantry (50 army experience)"


def test_1139_a52_no_icon_when_the_pools_are_short(tmp_path):
    index = _doctrine_index(tmp_path)
    scan = S.SaveScan(DOCTRINE_SAVE)
    assert C.doctrine_unlock(scan, index, "SWE", {"army": {"now": 49.0}, "air": {"now": 99.0}}) is None


def test_1139_a54_raids_available_and_ready_to_launch():
    screen = {"types_with_a_unit_of_yours": [
        {"id": "facility_strike", "command_power": 10.0, "units": 2},
        {"id": "nuclear_strike", "command_power": 30.0, "units": 1, "short_of": "a nuclear bomb"}]}
    mine = [{"id": 7, "type": "facility_strike", "phase": "PREPARED", "victim": "GER",
             "target": "naval_facility at province 13070"},
            {"id": 8, "type": "facility_strike", "phase": "PREPARING", "victim": "GER", "target": "?"}]
    assert PR.raid_strip(None, screen, mine) == [
        "Raids available: the following raids can be created: facility_strike",
        "Raids ready to launch: the following raids are ready to launch: facility_strike against "
        "GER (naval_facility at province 13070, id 7)"]


def test_1139_a54_no_icon_when_every_type_is_short_and_no_raid_is_prepared():
    screen = {"types_with_a_unit_of_yours": [{"id": "x", "short_of": "5.0 command power"}]}
    assert PR.raid_strip(None, screen, [{"phase": "IN_PROGRESS"}]) == []
