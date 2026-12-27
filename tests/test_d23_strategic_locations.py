"""D23: the map's strategic locations reach the model as view ``strategic_locations``: which province
holds which location, in which state, and the building limits it raises (the map icon and the
province tooltip). The playset is synthetic, in the layout of the 1.20 install
(common/strategic_locations/strategic_locations.txt, history/states/116-Malta.txt)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import hooks
from hoi4_harness.identifiers import Playset

FILES = {
    "common/strategic_locations/strategic_locations.txt": (
        "## Just an example\nnatural_harbor = {\n\tnaval_base = 2\n}\n\n"
        "defensible_coastline = {\n\tcoastal_bunker = 2\n}\n"),
    "history/states/116-Malta.txt": (
        "state=\n{\n\tid=116\n\tname=\"STATE_116\"\n\thistory= {\n\t\towner = ENG\n"
        "\t\tstrategic_province_location = {\n\t\t\tdefensible_coastline = 12003\n\t\t}\n\t}\n"
        "\tprovinces= { 12003 }\n}\n"),
    "history/states/178-Canary islands.txt": (
        "state={\n\tid=178\n\thistory={\n\t\tstrategic_province_location = {\n"
        "\t\t\tnatural_harbor = 13071\n\t\t\tdefensible_coastline = 13072\n\t\t}\n\t}\n}\n"),
    "history/states/1-France.txt": "state={\n\tid=1\n\thistory={ owner = FRA }\n}\n",
    "localisation/english/strategic_locations_l_english.yml": (
        "l_english:\n natural_harbor: \"§YNatural Harbor§!\"\n defensible_coastline: "
        "\"§YDefensible Coastline§!\"\n"),
}


def _ctx(tmp_path):
    for rel, body in FILES.items():
        path = tmp_path / "game" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8-sig" if rel.endswith(".yml") else "utf-8")
    states = {116: SimpleNamespace(id=116, name="Malta"), 178: SimpleNamespace(id=178, name="Canary Islands")}
    index = SimpleNamespace(playset=Playset.from_paths(Path(tmp_path / "game")), states=states)
    return hooks.ViewContext(index, "GER", "GER", None, None)


def _ask(ctx, ident=None) -> dict:
    hooks.load()
    out = hooks.VIEWS["strategic_locations"].fn(ctx, ident)
    json.dumps(out)                    # what the model is sent
    return out


def test_d23_the_view_names_each_location_its_province_state_and_the_limits_it_raises(tmp_path):
    out = _ask(_ctx(tmp_path))
    assert out["locations"] == [
        "Defensible Coastline at province 12003 in Malta (116): coastal bunker max level +2",
        "Natural Harbor at province 13071 in Canary Islands (178): naval base max level +2",
        "Defensible Coastline at province 13072 in Canary Islands (178): coastal bunker max level +2",
    ]


def test_d23_one_state_and_a_state_without_any(tmp_path):
    ctx = _ctx(tmp_path)
    assert _ask(ctx, "116")["locations"] == [
        "Defensible Coastline at province 12003 in Malta (116): coastal bunker max level +2"]
    assert _ask(ctx, "1")["locations"] == "none"
    assert "error" in _ask(ctx, "Malta")
