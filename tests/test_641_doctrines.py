"""#641: doctrines as a control-profile domain. steer weighs a grand doctrine or subdoctrine for
the game's AI (steer_patch kind ``doctrine``, order ``steer_doctrine``); decide takes one at once
(set_doctrine, #416). Made-up playsets, and the real 1.20 install read only when it is there."""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import baked, baked_effects, live_routes, tools
from hoi4_harness import control_profile as CP
from hoi4_harness import steer_patch as sp
from hoi4_harness.identifiers import IdentifierIndex, Playset
from hoi4_harness.memchannel import Ack, NotReady

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")

GRAND = """mobile_warfare = {
    folder = land
    xp_cost = 100
    xp_type = army
    tracks = { infantry armor }
    ai_will_do = {
        base = 1
        modifier = { factor = 0 is_major = no }
    }
}
superior_firepower = {
    folder = land
    xp_cost = 100
    xp_type = army
    tracks = { infantry }
}
"""
SUB = """mobile_infantry = {
    track = infantry
    xp_cost = 50
    xp_type = army
    ai_will_do = { base = 1 }
}
"""
FOLDER = "land = { allowed = { always = yes } }\n"


def _index(tmp_path: Path):
    g = tmp_path / "game"
    for rel, text in (("common/doctrines/grand_doctrines/land.txt", GRAND),
                      ("common/doctrines/subdoctrines/land/infantry.txt", SUB),
                      ("common/doctrines/folders/doctrine_folders.txt", FOLDER),
                      ("common/doctrines/tracks/land_doctrine_tracks.txt", "infantry = { }\n")):
        path = g / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return IdentifierIndex.build(Playset(g, []))


def test_641_doctrines_domain_levels_and_tools():
    d = CP.DOMAINS["doctrines"]
    assert d.levels == ("ai", "steer", "decide") and d.patch == ("doctrine",)
    steer = CP.parse("advisor,doctrines=steer")
    assert steer.refusal("steer_doctrine") is None
    assert "needs doctrines=decide" in steer.refusal("set_doctrine")
    assert CP.parse("advisor").refusal("steer_doctrine").endswith("you give no orders there")
    names = {s.name for s in tools.order_specs("GER", live=True, profile=steer)}
    assert "steer_doctrine" in names and "set_doctrine" not in names
    # no DLL route is built for the two unlock commands 1.20 has: command is not a level here
    with pytest.raises(CP.ControlError, match="doctrines can be ai, steer, decide"):
        CP.parse("doctrines=command")
    assert live_routes.routes()["steer_doctrine"] == live_routes.Live(sp.OP_NAME)


def test_641_doctrine_entries_are_grand_and_subdoctrines_only(tmp_path):
    index = _index(tmp_path)
    items = {i.id: i for i in sp.items(index, "doctrine")}
    assert set(items) == {"mobile_warfare", "superior_firepower", "mobile_infantry"}
    assert items["mobile_warfare"].steerable and items["mobile_infantry"].steerable
    assert not items["superior_firepower"].steerable            # no ai_will_do: not weighed
    files = sp.generate_files(index, ["GER"], ("doctrine",), plans=False)
    copy = files["common/doctrines/grand_doctrines/land.txt"]
    var = items["mobile_warfare"].variable
    assert f"check_variable = {{ {var} = 1 }}" in copy
    assert "common/doctrines/folders/doctrine_folders.txt" not in files
    # at doctrines=ai no copy is written
    p = CP.parse("advisor")
    assert not any(r.startswith("common/doctrines/") for r in
                   sp.generate_files(index, ["GER"], p.patch_kinds(), plans=p.plan_copies()))


def test_641_steer_doctrine_compiles_to_the_rows_variable_once_installed(tmp_path, monkeypatch):
    index = _index(tmp_path)
    order = {"doctrine": "mobile_infantry", "level": "only"}
    monkeypatch.setattr(sp, "_BOUND", {})
    with pytest.raises(baked_effects.OrderError, match="not installed"):
        baked_effects.compile_order("steer_doctrine", order, "GER", index)
    sp.install(tmp_path / "mod", index, ["GER"], kinds=("doctrine",), plans=False)
    lines = baked_effects.compile_order("steer_doctrine", order, "GER", index)
    row = sp.lookup(index, "doctrine", "mobile_infantry").row
    assert lines[0].startswith(f"set_variable = {{ llmb_w_doctrine_{row} = {sp.STEPS.index('only')} }}")
    with pytest.raises(baked_effects.OrderError, match="cannot be weighed"):
        baked_effects.compile_order("steer_doctrine", {"doctrine": "superior_firepower",
                                                       "level": "more"}, "GER", index)
    with pytest.raises(baked_effects.OrderError, match="no doctrine"):
        baked_effects.compile_order("steer_doctrine", {"doctrine": "nope", "level": "more"},
                                    "GER", index)


def test_641_steer_doctrine_goes_live_as_one_want_post(tmp_path, monkeypatch):
    index = _index(tmp_path)
    sp.install(tmp_path / "mod", index, ["GER"], kinds=("doctrine",), plans=False)
    posts = []

    class Session:
        def tables_for(self, tag):
            return None, {sp.OP_NAME: 1}

        def post(self, tag, op, args, timeout_s=30.0):
            posts.append((tag, op, args))
            return Ack(1, 1, (), 1, 0.0, None)

    s = Session()
    s.index = index
    got = sp.deliver_doctrine(s, "ger", {"name": "steer_doctrine",
                                         "arguments": {"doctrine": "mobile_warfare", "level": "forbid"}})
    row = sp.lookup(index, "doctrine", "mobile_warfare").row
    assert isinstance(got, Ack)
    assert posts == [("GER", sp.OP_NAME, {"kind": sp.kind_number("doctrine"), "row": row,
                                          "step": sp.STEPS.index("forbid")})]
    s.tables_for = lambda tag: (None, {})
    assert isinstance(sp.deliver_doctrine(s, "GER", {"arguments": {"doctrine": "mobile_warfare",
                                                                   "level": "more"}}), NotReady)


def test_641_the_real_install_numbers_every_1_20_doctrine(tmp_path):
    if not INSTALL.exists():
        pytest.skip("needs the HOI4 install (read only)")
    index = baked.offline_channel(INSTALL, "GER").index
    items = sp.items(index, "doctrine")
    known = baked_effects.doctrines(index)
    steerable = {i.id for i in items if i.steerable}
    assert {"new_mobile_warfare", "superior_firepower", "mass_assault"} <= steerable
    # every doctrine set_doctrine can take is numbered here, or sits in a file the strict reader
    # refuses (1.20's navy_submarine_doctrines.txt has unbalanced braces): that file is named
    skipped = sp.build(index).skipped
    missing = set(known) - {i.id for i in items}
    assert not missing or "common/doctrines/subdoctrines/sea/navy_submarine_doctrines.txt" in skipped
    assert len(steerable) >= 90
