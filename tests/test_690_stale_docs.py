"""#690: docs and the model's cannot_do.md that described things that are no longer so."""

from __future__ import annotations

import json
import re
from pathlib import Path

from hoi4_harness import fog, front_orders, tools

ROOT = Path(__file__).resolve().parents[1]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_690_cannot_do_names_no_mouse_action():
    for text in (front_orders.cannot_do_text(), tools.cannot_do_text()):
        assert not re.search(r"\bmouse\b|\bclick", text, re.I)
    assert "assign_army_front" in front_orders.cannot_do_text()


def test_690_dll_channel_says_the_dll_exists():
    text = _read("docs/dll-channel.md")
    assert "No DLL has been written" not in text
    assert "mod/command_dll/llmb_cmd.c" in text and "cmdchannel.py" in text


def test_690_roadmap_no_longer_lists_moving_a_division_or_adding_to_a_line():
    text = _read("docs/roadmap.md")
    table = text[text.index("## Not possible faithfully"):text.index("## Later")]
    rows = [line for line in table.splitlines() if line.startswith("| ")]
    assert not any(row.startswith("| Move or order one division") for row in rows)
    assert not any(row.startswith("| Edit, reorder or cancel production lines") for row in rows)


def test_690_command_dll_readme_layout_is_type_then_id():
    text = _read("mod/command_dll/README.md")
    assert "`{id, type}`" not in text and "`{type, id}`" in text
    intro = text[:text.index("## Build")]
    assert "generic post function" not in intro


def test_690_cmd_layouts_records_the_rehearsal_10_posts():
    commands = json.loads(_read("src/hoi4_harness/data/cmd_layouts.json"))["commands"]
    for name in ("COrderGroupCommand", "CDiplomaticActionCommand"):
        assert "not posted:" not in commands[name]["effect"]
        assert "rehearsal 10" in commands[name]["effect"]


def test_690_armies_doc_names_no_missing_flag():
    assert "--dry-run" not in _read("docs/armies.md")


def test_690_fog_reads_the_install_from_hoi4_game_dir(tmp_path, monkeypatch):
    defines = tmp_path / "common" / "defines"
    defines.mkdir(parents=True)
    (defines / "00_defines.lua").write_text("NDefines = {}\n", encoding="utf-8")
    monkeypatch.delenv("HOI4_INSTALL_DIR", raising=False)
    monkeypatch.delenv("HOI4_GAME_INSTALL", raising=False)
    monkeypatch.setenv("HOI4_GAME_DIR", str(tmp_path))
    assert fog._install() == tmp_path


def test_690_architecture_map_files_the_hubs_under_core():
    text = _read("docs/agentic/architecture-map.md")
    core = text[text.index("## Core"):text.index("## Leaf")]
    for module in ("play_session.py", "responder.py", "baked.py", "tools.py", "cmdchannel.py",
                   "world_file.py"):
        assert f"`{module}`" in core
