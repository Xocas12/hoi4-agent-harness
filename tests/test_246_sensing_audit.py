"""#246 item 28: the sensing audit also checks stability and war support under 50% (said only by a
percentage under 50 in the brief) and fuel under a quarter of capacity."""

from __future__ import annotations

from hoi4_harness import sensing_audit as SA

SAVE = (
    "date=\"1937.3.22.4\"\n"
    "countries={\n"
    "\tSPR={\n"
    "\t\tstability=0.242\n"
    "\t\twar_support=0.6\n"
    "\t\tfuel_status={\n"
    "\t\t\tfuel=9000.0\n"
    "\t\t\tmax_fuel=71250.00000\n"
    "\t\t}\n"
    "\t}\n"
)


def test_low_numbers_become_facts():
    whats = [f.what for f in SA.facts(SAVE, "SPR")]
    assert "stability 24% (under 50%)" in whats
    assert not any(w.startswith("war support") for w in whats)        # 60% is not low
    assert "fuel at 13% of capacity (under 25%)" in whats


def test_a_percentage_says_it_only_when_it_is_low():
    stab = next(f for f in SA.facts(SAVE, "SPR") if f.what.startswith("stability"))
    assert stab.said("Now: PP 30 | stability 24% | war support 60%")
    assert not stab.said("Now: PP 30 | stability 70%")
    assert not stab.said("no numbers at all")


def test_ships_lost_recently_are_a_fact():
    save = ('HOI4txt\ndate="1940.2.8.7"\ncountries={\n\tGER={\n\t\tstability=0.8\n\t}\n}\n'
            '\t\tsunk_ship={\n\t\t\tname="U-41"\n\t\t\tcountry="GER"\n\t\t\tkiller_country="ENG"\n'
            '\t\t\tdefinition=submarine\n\t\t\tdate="1940.2.3.1"\n\t\t\tconvoy=no\n\t\t}\n')
    found = [f for f in SA.facts(save, "GER") if "ships sunk" in f.what]
    assert found and found[0].what == "1 of your ships sunk in the last 60 days"
    assert found[0].said("  Ships sunk, last 60 days: you LOST 1 (U-41 [submarine] to ENG)")
    assert not found[0].said("nothing about the sea")
