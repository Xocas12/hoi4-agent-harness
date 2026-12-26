"""#657 Per-mod adapters: one JSON file per mod, loaded, checked against the installed mod, and
shown on you/systems.md only when that mod is loaded."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hoi4_harness import mod_systems
from hoi4_harness.identifiers import Mod, Playset
from hoi4_harness.modcontext import adapters
from hoi4_harness.modcontext.catalog import SurfaceCatalog

HERE = Path(__file__).parent
GAME = HERE / "fixtures" / "modctx" / "game"
WORKSHOP = Path("C:/Program Files (x86)/Steam/steamapps/workshop/content/394360")


def test_657_every_adapter_is_one_json_file_with_every_field():
    loaded = adapters.load_all()
    files = sorted(p.name for p in adapters.HERE.glob("*.json"))
    assert [a.file for a in loaded] == files and files
    for path in adapters.HERE.glob("*.json"):
        raw = json.loads(path.read_text(encoding="utf-8"))
        assert set(adapters.KEYS) <= set(raw), path.name
        assert raw["checks"] and raw["notes"] and raw["match"]["ids"], path.name


def test_657_a_missing_field_is_refused(tmp_path):
    (tmp_path / "broken.json").write_text(json.dumps({"mod": "x"}), encoding="utf-8")
    with pytest.raises(ValueError, match="lacks"):
        adapters.load_all(tmp_path)


def test_657_checks_hold_on_a_copy_of_the_mod_and_fail_when_it_changes(tmp_path):
    plpc = next(a for a in adapters.load_all() if a.workshop_id == "846066944")
    target = tmp_path / "common/peace_conference/ai_peace/000_plpc_peace.txt"
    target.parent.mkdir(parents=True)
    target.write_text("peace_ai_desires = { ai_null_peace = {\n enable = { any_country = {\n"
                      "  is_ai   =  no } }\n ai_desire = -50000 } }\n", encoding="utf-8")
    assert plpc.run_checks(tmp_path) == []
    target.write_text("peace_ai_desires = { ai_null_peace = { ai_desire = -10 } }", encoding="utf-8")
    assert plpc.run_checks(tmp_path)
    gone = plpc.run_checks(tmp_path / "gone")
    assert gone == ["common/peace_conference/ai_peace/000_plpc_peace.txt: missing"]


@pytest.mark.skipif(not WORKSHOP.is_dir(), reason="no Workshop folder on this machine")
def test_657_checks_hold_on_the_installed_mods():
    for adapter in adapters.load_all():
        folder = WORKSHOP / adapter.workshop_id
        if folder.is_dir():
            assert adapter.run_checks(folder) == [], adapter.file


def test_657_notes_show_on_the_systems_page_only_when_the_mod_is_loaded(tmp_path):
    plain = Playset(GAME, [Mod(path=tmp_path, name="Something Else")])
    assert adapters.notes_for(plain) == []
    with_plpc = Playset(GAME, [Mod(path=tmp_path, name="whatever", remote_file_id="846066944")])
    notes = adapters.notes_for(with_plpc)
    assert len(notes) == 1 and "peace_aims" in notes[0]
    data = mod_systems.systems(SurfaceCatalog.from_paths(GAME, [HERE / "fixtures" / "minigame_mod"]), "SWE")
    assert data["adapter_notes"] == []
    page = mod_systems.render({**data, "adapter_notes": notes})
    assert "## Notes on these mods" in page and "peace_aims" in page
