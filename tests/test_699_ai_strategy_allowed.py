"""#699: every static llm_bridge ai_strategy entry gets an ``allowed`` naming the harness
countries when the mod is installed for a session, so the game's other AI countries skip their
``enable`` checks. The committed files stay as the generators write them."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from hoi4_harness import ai_allowed

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
ENTRY = re.compile(r"^[A-Za-z0-9_]+ = \{[ \t]*$", re.M)


def _copy(tmp_path) -> Path:
    mod = tmp_path / "llm_bridge"
    shutil.copytree(MOD / "common" / "ai_strategy", mod / "common" / "ai_strategy")
    return mod


def _entries(text: str) -> list[list[str]]:
    lines = text.split("\n")
    return [lines[i:i + 2] for i, line in enumerate(lines) if ENTRY.match(line)]


def test_699_every_static_entry_is_allowed_for_the_harness_countries_only(tmp_path):
    mod = _copy(tmp_path)
    changed = ai_allowed.restrict(mod, ["GER", "SOV"], replace=True)
    assert len(changed) == len(list((mod / "common" / "ai_strategy").glob("llm_bridge_*.txt")))
    want = ("\tallowed = { OR = { tag = GER original_tag = GER tag = SOV original_tag = SOV } } "
            + ai_allowed.ALLOWED_MARK)
    total = 0
    for path in changed:
        for head, second in _entries(path.read_text(encoding="utf-8")):
            assert second == want, (path.name, head)
            total += 1
    assert total > 10_000                                  # all of them, about 11,000
    assert "always = yes" not in (mod / "common/ai_strategy/llm_bridge_spy_strategy.txt").read_text(
        encoding="utf-8").split("allowed", 1)[1].split("\n", 1)[0]


def test_699_a_second_install_adds_its_country_and_replace_starts_over(tmp_path):
    mod = _copy(tmp_path)
    ai_allowed.restrict(mod, ["GER"], replace=True)
    ai_allowed.restrict(mod, ["SOV"])                       # the second responder's install
    text = (mod / "common/ai_strategy/llm_bridge_directives.txt").read_text(encoding="utf-8")
    assert text.count(ai_allowed.ALLOWED_MARK) == len(_entries(text))   # one line an entry
    assert "tag = GER" in text and "tag = SOV" in text
    ai_allowed.restrict(mod, ["ITA"], replace=True)         # the next session
    text = (mod / "common/ai_strategy/llm_bridge_directives.txt").read_text(encoding="utf-8")
    assert "tag = ITA" in text and "tag = GER" not in text


def test_699_the_committed_files_are_untouched_and_the_result_is_documented_script(tmp_path):
    from hoi4_harness import mod_docs

    before = (MOD / "common/ai_strategy/llm_bridge_targets.txt").read_text(encoding="utf-8")
    assert ai_allowed.ALLOWED_MARK not in before
    mod = _copy(tmp_path)
    ai_allowed.restrict(mod, ["GER"], replace=True)
    text = (mod / "common/ai_strategy/llm_bridge_directives.txt").read_text(encoding="utf-8")
    checker = mod_docs.Checker(mod_docs.load_snapshot(), set())
    checker.file("common/ai_strategy/llm_bridge_directives.txt", text)
    assert checker.missing == []


def test_699_play_ai_prepare_writes_the_allowed_blocks_at_install(tmp_path, monkeypatch):
    import json

    from hoi4_harness import play_session

    user = tmp_path / "user"
    user.mkdir()
    (user / "dlc_load.json").write_text(json.dumps({"enabled_mods": [], "disabled_dlcs": []}),
                                        encoding="utf-8")
    (user / "settings.txt").write_text('language="l_english"\n', encoding="utf-8")
    live = play_session._live_setup()
    monkeypatch.setattr(live, "list_processes", lambda: [])
    session = play_session.Session("POL", ["GER", "SOV"], game_dir=tmp_path / "game",
                                   user_dir=user, run_root=tmp_path / "runs",
                                   out=lambda line: None, vanilla=True)
    session.prepare_playset()
    installed = user / "mod" / "llm_bridge" / "common" / "ai_strategy"
    text = (installed / "llm_bridge_directives.txt").read_text(encoding="utf-8")
    assert text.count(ai_allowed.ALLOWED_MARK) == len(_entries(text)) > 0
    assert "tag = GER" in text and "tag = SOV" in text and "tag = POL" not in text


def test_699_a_responder_install_adds_its_country(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from hoi4_harness import baked, production

    # install_live_for marks the country live for the process: keep that out of later tests
    monkeypatch.setattr(production, "LIVE_TAGS", set())
    from hoi4_harness.adapters.console import ConsoleChannel, ConsoleConfig
    from hoi4_harness.identifiers import IdentifierIndex, Playset

    fixtures = Path(__file__).resolve().parent / "fixtures"
    index = IdentifierIndex.build(Playset.from_paths(fixtures / "modctx" / "game",
                                                     [fixtures / "surface_mod"]))
    mod = _copy(tmp_path)
    ai_allowed.restrict(mod, ["GER"], replace=True)
    driver = SimpleNamespace(dry_run=True, _sleep=lambda s: None)
    channel = ConsoleChannel(driver, ConsoleConfig(country="SOV"), index=index,
                             sleep=lambda s: None)
    baked.install_live_for(mod, "SOV", channel)
    text = (mod / "common/ai_strategy/llm_bridge_directives.txt").read_text(encoding="utf-8")
    assert "tag = GER" in text and "tag = SOV" in text
