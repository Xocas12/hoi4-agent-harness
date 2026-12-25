"""say_rules: a line written before launch, shown in the game as an event when its trigger holds."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from hoi4_harness import say_rules
from hoi4_harness.say_rules import compile_say, compile_says, fired

GAME = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


def test_compiles_to_an_event_a_loc_key_and_a_guarded_snippet():
    s = compile_say("SOV", "warn_poland", "GER", "A word from Moscow",
                    "If you cross the Vistula, we march.", "has_war_with = POL")
    assert s.event_id.startswith("llmb_say_sov.")
    assert f"id = {s.event_id}" in s.event_txt and "is_triggered_only = yes" in s.event_txt
    assert "title = llmb_say_sov_warn_poland.t" in s.event_txt
    assert 'llmb_say_sov_warn_poland.d:0 "If you cross the Vistula, we march."' in s.loc_yml
    assert s.on_action_snippet.startswith("if = { limit = { NOT = { has_global_flag = "
                                          "llmb_say_SOV_warn_poland_done }")
    assert "country_exists = GER has_war_with = POL" in s.on_action_snippet
    assert f"GER = {{ country_event = {{ id = {s.event_id} }} }}" in s.on_action_snippet
    assert "set_global_flag = llmb_say_SOV_warn_poland_done" in s.on_action_snippet
    assert s.log_line == "LLMB|v5|say|tag=SOV|id=warn_poland|to=GER"
    assert f'log = "{s.log_line}"' in s.on_action_snippet
    assert s.on_action_snippet.count("{") == s.on_action_snippet.count("}")
    assert fired("[12:00:00][1941.06.22.12] " + s.log_line) == {"tag": "SOV", "id": "warn_poland",
                                                                 "to": "GER"}
    # the same rule keeps its event number across compiles (a saved pending event resolves)
    assert compile_say("SOV", "warn_poland", "GER", "", "other text", "always = yes").event_id == s.event_id


def test_model_text_is_made_safe_for_loc():
    s = compile_say("SOV", "x", "GER", 'He said "no"', 'Pay $100 [GER.GetName] §Rred§! £icon\nline two\r\n',
                    "always = yes")
    assert '"' not in s.loc_yml.split(":0 ", 1)[1].split("\n")[0][1:-1]
    body = s.loc_yml.splitlines()[1]
    assert "$" not in body and "[" not in body and "§" not in body and "£" not in body
    assert "line two" in body and "\\n" in body and "\r" not in body
    assert len(compile_say("SOV", "y", "GER", "", "z" * 5000, "always = yes").loc_yml) < 1400


def test_bad_input_is_refused():
    with pytest.raises(ValueError):
        compile_say("SOV", "a", "person", "", "text", "always = yes")         # caller resolves person
    with pytest.raises(ValueError):
        compile_say("SOV", "a", "GER", "", "   ", "always = yes")
    with pytest.raises(ValueError):
        compile_say("SOV", "a", "GER", "", "text", "has_war_with = { POL")
    with pytest.raises(ValueError):
        compile_say("SOV", "", "GER", "", "text", "always = yes")


def test_loc_file_has_a_bom_and_l_english_and_uninstall_removes_it(tmp_path):
    written, compiled, refused = say_rules.install(tmp_path, "SOV", [
        {"id": "a", "to": "GER", "title": "T", "text": "Hello", "when": "always = yes"},
        {"id": "b", "to": "ENG", "text": "Hold", "when": "has_war_with = GER"},
        {"id": "a", "to": "ENG", "text": "dup", "when": "always = yes"},
        {"id": "c", "to": "person", "text": "unresolved", "when": "always = yes"},
    ])
    assert [s.rule_id for s in compiled] == ["a", "b"] and len(refused) == 2
    loc = tmp_path / "localisation" / "english" / "llm_bridge_say_SOV_l_english.yml"
    raw = loc.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbfl_english:\n") and b"\r\n" not in raw
    events = (tmp_path / "events" / "llm_bridge_say_SOV.txt").read_text(encoding="utf-8")
    assert events.count("country_event = {") == 2 and "add_namespace = llmb_say_sov" in events
    assert not events.startswith("\ufeff")
    assert sorted(p.name for p in written) == ["llm_bridge_say_SOV.txt", "llm_bridge_say_SOV_l_english.yml"]
    gone = say_rules.uninstall(tmp_path, "SOV")
    assert len(gone) == 2 and not loc.exists()
    # a plan with no says leaves no files
    assert say_rules.install(tmp_path, "SOV", [])[0] == []


def test_two_tags_do_not_collide(tmp_path):
    for tag, to, text in (("SOV", "GER", "From Moscow"), ("GER", "SOV", "From Berlin")):
        say_rules.install(tmp_path, tag, [{"id": "a", "to": to, "text": text, "when": "always = yes"}])
    files = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file())
    assert files == ["events/llm_bridge_say_GER.txt", "events/llm_bridge_say_SOV.txt",
                     "localisation/english/llm_bridge_say_GER_l_english.yml",
                     "localisation/english/llm_bridge_say_SOV_l_english.yml"]
    sov = (tmp_path / files[3]).read_text(encoding="utf-8-sig")
    ger = (tmp_path / files[2]).read_text(encoding="utf-8-sig")
    keys = lambda t: {ln.split(":0")[0].strip() for ln in t.splitlines()[1:]}  # noqa: E731
    assert not keys(sov) & keys(ger)
    say_rules.uninstall(tmp_path, "SOV")
    assert (tmp_path / files[0]).exists() and not (tmp_path / files[1]).exists()
    say_rules.uninstall(tmp_path)
    assert not any(p.is_file() for p in tmp_path.rglob("*"))


def test_event_numbers_clash_is_moved(monkeypatch):
    monkeypatch.setattr(say_rules, "_number", lambda tag, rid: 7)
    files, compiled, refused = compile_says("SOV", [
        {"id": "a", "to": "GER", "text": "one", "when": "always = yes"},
        {"id": "b", "to": "GER", "text": "two", "when": "always = yes"}])
    assert [s.event_id for s in compiled] == ["llmb_say_sov.7", "llmb_say_sov.8"] and not refused


@pytest.mark.skipif(not GAME.is_dir(), reason="no game install")
def test_the_keywords_are_in_the_games_documentation():
    """Every effect, trigger and event field the say file uses is documented for 1.20."""
    effects = (GAME / "documentation" / "effects_documentation.md").read_text(encoding="utf-8")
    triggers = (GAME / "documentation" / "triggers_documentation.md").read_text(encoding="utf-8")
    for word in ("country_event", "set_global_flag", "log"):
        assert f"## {word}\n" in effects, word
    for word in ("has_global_flag", "country_exists"):
        assert f"## {word}\n" in triggers, word
    vanilla = (GAME / "events" / "Germany.txt").read_text(encoding="utf-8-sig", errors="replace")
    for field in ("is_triggered_only = yes", "title = ", "desc = ", "picture = ", "option = {"):
        assert field in vanilla
    gfx = "".join(p.read_text(encoding="utf-8-sig", errors="replace")
                  for p in (GAME / "interface").glob("*.gfx"))
    assert f'"{say_rules.PICTURE}"' in gfx


@pytest.mark.skipif(os.environ.get("HOI4_REAL_SAVE") != "1", reason="HOI4_REAL_SAVE=1 not set")
def test_say_line_parse_on_the_real_log_does_not_false_match(tmp_path):
    """A copy of the real game.log has no say line yet; the parser must not invent one."""
    import shutil

    src = (Path(os.path.expanduser("~")) / "OneDrive/Documents/Paradox Interactive"
           / "Hearts of Iron IV/logs/game.log")
    if not src.exists():
        pytest.skip("no game.log")
    copy = tmp_path / "game.log"
    shutil.copyfile(src, copy)
    lines = copy.read_text(encoding="utf-8", errors="replace").splitlines()
    assert len(lines) > 1000
    assert [fired(x) for x in lines if "|say|" in x] == [fired(x) for x in lines if fired(x)]
