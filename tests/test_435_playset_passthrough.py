"""#435 (wave 3d, X4): play-ai loads the person's playset, builds its tables from it, stamps them,
and refuses a start whose installed tables were built for another playset.

Temp folders only: the user folder, the mod folders and the game are built under tmp_path (the
fixture game and the invented surface mod for the index); nothing outside is read or written.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, cli, mb_ops, play_session, playset_files, surface_ops
from hoi4_harness.modcontext.catalog import SurfaceCatalog
from orders_helpers import write_grid_game

HERE = Path(__file__).parent
GAME = HERE / "fixtures" / "modctx" / "game"
FIXTURE_MOD = HERE / "fixtures" / "surface_mod"


def _user_with_mod(tmp_path: Path, folder: Path, entry: str = "mod/ugc_123.mod") -> Path:
    user = tmp_path / "user"
    (user / "mod").mkdir(parents=True)
    (user / entry).write_text(f'name="A Mod"\npath="{folder.as_posix()}"\n', encoding="utf-8")
    (user / "dlc_load.json").write_text(json.dumps({"enabled_mods": [entry], "disabled_dlcs": []}),
                                        encoding="utf-8")
    (user / "settings.txt").write_text('language="l_english"\nsave_as_binary=yes\n', encoding="utf-8")
    return user


def _sea_mod(tmp_path: Path) -> Path:
    folder = tmp_path / "workshop" / "123"
    (folder / "map" / "strategicregions").mkdir(parents=True)
    (folder / "descriptor.mod").write_text('name="Sea Mod"\nsupported_version="1.20.*"\n', encoding="utf-8")
    (folder / "map" / "strategicregions" / "50-New Sea.txt").write_text(
        'strategic_region={\n\tid=50\n\tname="STRATEGICREGION_50"\n\tprovinces={ 1 2 }\n}\n',
        encoding="utf-8")
    return folder


def _session(tmp_path, user, game, **kw):
    return play_session.Session("POL", ["GER"], game_dir=game, user_dir=user,
                                run_root=tmp_path / "runs", out=kw.pop("out", lambda line: None), **kw)


@pytest.fixture
def real_live(monkeypatch):
    live = play_session._live_setup()                       # the real scripts/live_setup.py
    monkeypatch.setattr(live, "list_processes", lambda: [])  # this test's folder is not the game's
    return live


# --- the playset the game loads -------------------------------------------------------------------


def test_435_play_ai_keeps_the_person_mods_with_llm_bridge_last(tmp_path, real_live):
    game = write_grid_game(tmp_path / "game")
    folder = _sea_mod(tmp_path)
    user = _user_with_mod(tmp_path, folder)
    said = []
    session = _session(tmp_path, user, game, out=said.append)
    session.prepare_playset()
    mods = json.loads((user / "dlc_load.json").read_text(encoding="utf-8"))["enabled_mods"]
    assert mods == ["mod/ugc_123.mod", "mod/llm_bridge.mod"]
    assert session.mod_folders == [folder]
    assert session.playset_hash == playset_files.playset_hash(game, [folder])
    stamp = json.loads((user / "mod" / "llm_bridge" / playset_files.STAMP).read_text(encoding="utf-8"))
    assert stamp[playset_files.STAMP_KEY] == session.playset_hash
    assert any("the playset is yours (1 mod(s): 123) with the AI mod loaded last" in s for s in said)
    # the backup holds the person's own file, so the end of the session puts it back
    saved = user / "live_setup_backups" / session.backup / "dlc_load.json"
    assert json.loads(saved.read_text(encoding="utf-8"))["enabled_mods"] == ["mod/ugc_123.mod"]
    session.finish()
    assert json.loads((user / "dlc_load.json").read_text(encoding="utf-8"))["enabled_mods"] == \
        ["mod/ugc_123.mod"]


def test_435_vanilla_flag_plays_vanilla_plus_llm_bridge(tmp_path, real_live):
    game = write_grid_game(tmp_path / "game")
    user = _user_with_mod(tmp_path, _sea_mod(tmp_path))
    session = _session(tmp_path, user, game, vanilla=True)
    session.prepare_playset()
    assert json.loads((user / "dlc_load.json").read_text(encoding="utf-8"))["enabled_mods"] == \
        ["mod/llm_bridge.mod"]
    assert session.mod_folders == []
    assert session.playset_hash == playset_files.playset_hash(game, [])


def test_435_cli_has_the_vanilla_flag():
    args = cli.build_parser().parse_args(["play-ai", "--me", "POL", "--ai", "GER", "--vanilla"])
    assert args.vanilla is True
    assert cli.build_parser().parse_args(["play-ai"]).vanilla is False


def test_435_a_user_dir_session_reads_and_writes_only_that_folder(tmp_path, real_live, monkeypatch):
    """The rig rule: the session and its responders (HOI4_USER_DIR, which start_helpers sets) take
    the mods from --user-dir's own dlc_load.json, never the real folder's, and write nothing there."""
    from hoi4_harness import paths

    game = write_grid_game(tmp_path / "game")
    real = tmp_path / "real-documents"
    (real / "mod").mkdir(parents=True)
    other = tmp_path / "workshop" / "999"
    other.mkdir(parents=True)
    (real / "mod" / "ugc_999.mod").write_text(f'path="{other.as_posix()}"\n', encoding="utf-8")
    (real / "dlc_load.json").write_text(json.dumps({"enabled_mods": ["mod/ugc_999.mod"]}), encoding="utf-8")
    before = {p: p.read_bytes() for p in real.rglob("*") if p.is_file()}
    user = _user_with_mod(tmp_path, _sea_mod(tmp_path))
    session = _session(tmp_path, user, game)
    session.prepare_playset()
    assert [f.name for f in session.mod_folders] == ["123"]
    # a responder: the user folder is found through HOI4_USER_DIR, then its mods read from it
    monkeypatch.setenv(paths.USER_DIR_ENV, str(user))
    found = paths.find_game_dir()
    assert Path(found) == user
    assert [f.name for f in cli._playset_mods(found)] == ["123"]
    assert cli._playset_mods(real) == [other]           # the real folder would have meant another
    assert {p: p.read_bytes() for p in real.rglob("*") if p.is_file()} == before


# --- the index and the tables come from the merged playset -----------------------------------------


def test_435_plans_build_the_index_from_the_person_mods(tmp_path, monkeypatch):
    seen = []

    def channel(game_dir, tag, mod_dirs=()):
        seen.append(list(mod_dirs))
        raise RuntimeError("stop after the channel")

    monkeypatch.setattr(baked, "offline_channel", channel)
    session = _session(tmp_path, tmp_path, tmp_path)
    session.mod_folders = [FIXTURE_MOD]
    with pytest.raises(RuntimeError, match="stop after the channel"):
        session.plans()
    assert seen == [[FIXTURE_MOD]]


def test_435_the_merged_index_holds_mod_only_items_and_regions(tmp_path):
    channel = baked.offline_channel(GAME, "FIN", [FIXTURE_MOD])
    assert surface_ops.catalog_for(channel.index).item("FIN", "FIN_hold_a_vote") is not None
    vanilla = baked.offline_channel(GAME, "FIN")
    assert SurfaceCatalog(vanilla.index.mod_context()).item("FIN", "FIN_hold_a_vote") is None
    game = write_grid_game(tmp_path / "game")
    folder = _sea_mod(tmp_path)
    merged = mb_ops.Tables.from_index(baked.offline_channel(game, "GER", [folder]).index)
    plain = mb_ops.Tables.from_index(baked.offline_channel(game, "GER").index)
    assert 50 in merged.regions and 50 not in plain.regions


def test_435_cmd_baked_reads_the_mods_from_the_user_folder(tmp_path):
    folder = _sea_mod(tmp_path)
    user = _user_with_mod(tmp_path, folder)
    assert cli._playset_mods(user) == [folder]
    assert cli._playset_mods(None) == []
    (user / "dlc_load.json").write_text(json.dumps({"enabled_mods": ["mod/llm_bridge.mod"]}),
                                        encoding="utf-8")
    assert cli._playset_mods(user) == []


# --- the stamp and the refusal ------------------------------------------------------------------


@pytest.fixture(scope="module")
def installed(tmp_path_factory):
    channel = baked.offline_channel(GAME, "FIN", [FIXTURE_MOD])
    mod_dir = tmp_path_factory.mktemp("mod")
    baked.install_live_for(mod_dir, "FIN", channel)
    return mod_dir, playset_files.playset_hash(GAME, [FIXTURE_MOD])


def test_435_every_table_the_live_install_writes_carries_the_playset_hash(installed):
    mod_dir, expected = installed
    for rel in ("llmb_mb_tables_FIN.json", "llmb_mb_tables.json", "llmb_surface_FIN.json",
                "llmb_FIN_surface_layout.txt"):
        raw = json.loads((mod_dir / rel).read_text(encoding="utf-8"))
        assert raw[playset_files.STAMP_KEY] == expected, rel
    tables, op_table = mb_ops.load_installed(mod_dir, "FIN")      # the stamp does not break a load
    assert tables.tags and op_table
    assert playset_files.check_installed(mod_dir, ["FIN"], expected) is None


def test_435_tables_for_another_playset_refuse_the_start(installed, tmp_path):
    mod_dir, expected = installed
    why = playset_files.check_installed(mod_dir, ["FIN"], "0123456789abcdef")
    assert why and "llmb_mb_tables_FIN.json" in why and "start play-ai again" in why
    # the responder's check, from the user folder's dlc_load.json: vanilla here, so a mismatch
    user = tmp_path / "user"
    user.mkdir()
    assert cli.playset_refusal(mod_dir, "FIN", user, GAME, live=True)
    assert cli.playset_refusal(mod_dir, "FIN", None, GAME, live=True) is None
    # an unstamped table (built before 3d) is a mismatch too
    raw = json.loads((mod_dir / "llmb_surface_FIN.json").read_text(encoding="utf-8"))
    raw.pop(playset_files.STAMP_KEY)
    copy = tmp_path / "copy"
    copy.mkdir()
    (copy / "llmb_surface_FIN.json").write_text(json.dumps(raw), encoding="utf-8")
    assert "no stamp" in playset_files.check_installed(copy, ["FIN"], expected)


def test_435_the_hash_follows_mod_changes_and_order(tmp_path):
    game = write_grid_game(tmp_path / "game")
    a, b = _sea_mod(tmp_path), tmp_path / "other"
    (b / "common").mkdir(parents=True)
    (b / "common" / "x.txt").write_text("x = 1\n", encoding="utf-8")
    h = playset_files.playset_hash(game, [a, b])
    assert h == playset_files.playset_hash(game, [a, b])
    assert h != playset_files.playset_hash(game, [b, a])
    assert h != playset_files.playset_hash(game, [a])
    assert playset_files.playset_hash(game, [a, tmp_path / "gone"]) == playset_files.playset_hash(game, [a])
    (b / "common" / "x.txt").write_text("x = 22\n", encoding="utf-8")
    assert h == playset_files.playset_hash(game, [a, b])        # remembered for the process
    playset_files.forget_hashes()
    assert h != playset_files.playset_hash(game, [a, b])


def test_435_play_ai_refuses_to_launch_on_stale_tables_and_puts_the_settings_back(tmp_path, monkeypatch):
    game, user = tmp_path / "game", tmp_path / "user"
    game.mkdir()
    (user / "mod" / "llm_bridge").mkdir(parents=True)
    (user / "mod" / "llm_bridge" / "llmb_mb_tables_GER.json").write_text(
        json.dumps({playset_files.STAMP_KEY: "feedfacefeedface"}), encoding="utf-8")
    restored, launched, said = [], [], []
    session = _session(tmp_path, user, game, out=said.append, live_channel=True,
                       running=lambda: False)

    def prepare():
        session.backup = "b9"
        session.playset_hash = playset_files.running_hash(user, game)

    monkeypatch.setattr(session, "check", lambda: [])
    monkeypatch.setattr(session, "prepare_playset", prepare)
    monkeypatch.setattr(session, "plans", lambda: None)
    monkeypatch.setattr(session, "start_helpers", lambda: None)
    monkeypatch.setattr(session, "wait_ready", lambda **k: None)
    monkeypatch.setattr(session, "launch", lambda: launched.append(1))
    monkeypatch.setattr(play_session, "_live_setup", lambda: SimpleNamespace(
        restore=lambda *a, **k: restored.append(k["backup_name"]), list_processes=lambda: []))
    assert session.run() == 1
    assert launched == [] and restored == ["b9"]
    assert any("Cannot start the game" in s and "llmb_mb_tables_GER.json" in s for s in said)
    # a country whose responder never got ready posts nothing: its leftover tables do not block
    session.check_tables(["GER"])


def test_435_a_stub_install_does_not_restamp_a_leftover_rows_file(tmp_path, monkeypatch):
    channel = baked.offline_channel(GAME, "FIN", [FIXTURE_MOD])
    (tmp_path / "llmb_surface_FIN.json").write_text(
        json.dumps({playset_files.STAMP_KEY: "old0old0old0old0"}), encoding="utf-8")

    def boom(*a, **k):
        raise RuntimeError("no catalog")

    monkeypatch.setattr(surface_ops, "install", boom)
    mb_ops.install_live(tmp_path, ["FIN"], channel)
    raw = json.loads((tmp_path / "llmb_surface_FIN.json").read_text(encoding="utf-8"))
    assert raw[playset_files.STAMP_KEY] == "old0old0old0old0"
    stamp = json.loads((tmp_path / "llmb_mb_tables_FIN.json").read_text(encoding="utf-8"))
    assert stamp[playset_files.STAMP_KEY] == playset_files.playset_hash(GAME, [FIXTURE_MOD])
    assert playset_files.check_installed(tmp_path, ["FIN"], stamp[playset_files.STAMP_KEY])
