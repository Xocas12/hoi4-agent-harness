"""#1238: a faction intelligence advisor (spymaster, head of operations or cryptology) keeps its
idea, so has_idea is true, but it holds no seat in its slot. V1-B's 1942 autosave: GER's appointed
political advisors are Seldte and Kerrl (2 of 3), while Canaris (spymaster since 1941.2.27) and
Heydrich (head of operations, 1941.2.28) sit in the Axis' intelligence slots. The probe printed
all four as held, and the political count read 4: slot_free said full and a hire would have been refused.

The fixture is that save's GER characters block, the four characters and the Axis' slots block,
copied as the game wrote them (tests/fixtures/v1b_1238/ger_1942.txt)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import picks
from hoi4_harness import politics_live as P
from hoi4_harness import savescan as S
from hoi4_harness.fakememgame import Country, FakeMemory, ScriptVM

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / "mod" / "llm_bridge"
SAVE = ROOT / "tests" / "fixtures" / "v1b_1238" / "ger_1942.txt"
FOUR = ("GER_franz_seldte", "GER_hanns_kerrl", "GER_reinhard_heydrich", "GER_wilhelm_canaris")


def _check_script():
    path = ROOT / "scripts" / "check_1211_picks.py"
    spec = importlib.util.spec_from_file_location("check_1211_picks", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _save():
    text = SAVE.read_text(encoding="utf-8")
    scan = S.SaveScan(text)
    appointed = {}
    for entry in S.items((scan.country("GER", "characters") or {}).get("appointed_advisors")):
        char = scan.characters().get(S.ident(entry.get("character"))) or {}
        if char.get("token"):
            appointed[str(char["token"])] = str(entry.get("slot"))
    return text, appointed


def _ger(appointed) -> Country:
    """GER as the game had it: the four characters recruited, each one's idea active (the probe
    printed has_idea true for all four), hired only the ones the save appoints."""
    ger = Country("GER")
    ger.characters.update(FOUR)
    ger.ideas.update(FOUR)
    ger.hired.update(c for c in FOUR if c in appointed)
    return ger


def _block(text: str, name: str) -> str:
    start = text.index(f"\n{name} = {{") + 1
    return text[start:text.index("\n}\n", start) + 3]


def test_1238_the_save_appoints_two_political_advisors_and_seats_two_in_the_faction_slots():
    text, appointed = _save()
    political = sorted(c for c, slot in appointed.items() if slot == "political_advisor")
    assert political == ["GER_franz_seldte", "GER_hanns_kerrl"]
    assert picks.faction_posts(S.SaveScan(text), "GER") == {"GER_wilhelm_canaris",
                                                           "GER_reinhard_heydrich"}


def test_1238_the_political_count_is_the_saves_two_and_the_slot_is_free():
    _text, appointed = _save()
    effects = (MOD / P.EFFECTS_FILE).read_text(encoding="utf-8")
    triggers = (MOD / P.TRIGGERS_FILE).read_text(encoding="utf-8")
    count = _block(effects, "llm_bridge_pl_slot_count_political_advisor")
    for c in ("GER_wilhelm_canaris", "GER_reinhard_heydrich"):
        hired = f"has_idea = {c} {c} = {{ is_hired_as_advisor = yes }}"
        assert f"has_character = {c} }} if = {{ limit = {{ {hired}" in count
    vm = ScriptVM(FakeMemory(), [count + "\nprobe = {\n\tllm_bridge_pl_slot_count_political_advisor = yes\n"
                                 "\tlog = \"n=[?llmb_pl_sn]\"\n"
                                 "\tif = { limit = { llm_bridge_pl_slot_free_political_advisor = yes } "
                                 'log = "free" }\n}\n'])
    vm.load(_block(triggers, "llm_bridge_pl_slot_free_political_advisor"), triggers=True)
    vm.countries["GER"] = _ger(appointed)
    vm.run("GER", "probe")
    assert [line.split("]: ")[1] for line in vm.log] == ["n=2", "free"]
    assert vm.unknown == []


def test_1238_the_probe_shows_the_faction_advisors_greyed_and_the_hired_ones_held():
    _text, appointed = _save()
    body = []
    for i, c in enumerate(FOUR):
        body += picks._probe(picks.Pick("a", c, "political_advisor", 150.0, "pp", {}, c), i)
    text = "probe = {\n\tset_temp_variable = { llmb_pk_n = 0 }\n" + "\n".join(body) + "\n}\n"
    vm = ScriptVM(FakeMemory(), [text])
    vm.countries["GER"] = _ger(appointed)
    vm.run("GER", "probe")
    states = {line.split("|id=")[1].split("|")[0]: line.rsplit("|s=", 1)[1]
              for line in (entry.split("]: ")[1] for entry in vm.log)}
    assert states == {"GER_franz_seldte": "2", "GER_hanns_kerrl": "2",
                      "GER_reinhard_heydrich": "0", "GER_wilhelm_canaris": "0"}
    assert vm.unknown == []


def _run_check(tmp_path, held: list[str]):
    """The live check over a game.log whose probe printed ``held`` as held (s=2), and the save."""
    logs = tmp_path / "logs"
    logs.mkdir(parents=True)
    stamp = "[03:00:00][1942.12.23.24]: "            # the save's day
    lines = [f"{stamp}LLMB|v5|pick|tag=GER|k=a|id={c}|s={2 if c in held else 0}" for c in FOUR]
    lines.append(f"{stamp}LLMB|v5|pickend|tag=GER|n={len(FOUR)}|full=1|pp=1|army=0|navy=0|air=0")
    (logs / "game.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (logs / "error.log").write_text("", encoding="utf-8")
    save = tmp_path / "save.hoi4"
    save.write_text(SAVE.read_text(encoding="utf-8"), encoding="utf-8")
    return _check_script().main(["--logs", str(logs), "--save", str(save), "GER"])


def test_1238_the_live_check_passes_a_probe_that_reads_the_post_holders_as_held(tmp_path, capsys):
    """The full game's probe said s=2 for a post holder: the game counts him hired."""
    hired = ["GER_franz_seldte", "GER_hanns_kerrl"]
    for run, held in (("a", hired), ("b", list(FOUR))):
        assert _run_check(tmp_path / run, held) == 0
        line = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("2 ")][0]
        assert line.endswith("PASS"), line
    assert _run_check(tmp_path / "c", ["GER_franz_seldte"]) == 1    # Kerrl missing: a real miss
    line = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("2 ")][0]
    assert line.endswith("FAIL") and "GER_hanns_kerrl" in line


def test_1238_the_responders_reader_takes_the_posts_from_each_save():
    """A probe that said all four are held: once the save's posts are read (the per-save detector),
    the picture the view, the seat count and the wakes read holds the two appointed ones only."""
    text, _appointed = _save()
    picks.reset()
    probe = picks.probe_for("GER")
    for c in FOUR:
        probe.feed({"tag": "GER", "_line": "pick", "k": "a", "id": c, "s": "2"})
    probe.feed({"tag": "GER", "_line": "pickend", "n": "4", "full": "1"})
    assert sum(s == 2 for s in probe.state.values()) == 4
    picks.detect_posts(None, SimpleNamespace(tag="GER", save_text=text))
    assert {key[1] for key, s in probe.state.items() if s == 2} == {"GER_franz_seldte",
                                                                   "GER_hanns_kerrl"}
    # a later save without the posts: the picture is what the lines said again
    picks.read_posts("GER", "HOI4txt\n")
    assert sum(s == 2 for s in probe.state.values()) == 4
    picks.reset()


def test_1238_a_character_scope_passes_only_in_the_generated_files_for_tested_tokens():
    """The static check accepts ``<character> = { is_hired_as_advisor = yes }`` only in the
    politics and picks effect files, and only for a token the same file tests with
    ``has_character``: a misspelt token, or the form in a hand-written file, still fails."""
    from hoi4_harness import mod_docs

    body = ("x = {{ if = {{ limit = {{ has_character = GER_wilhelm_canaris "
            "{tok} = {{ is_hired_as_advisor = yes }} }} add_political_power = 1 }} }}\n")

    def missing(rel: str, tok: str) -> set[str]:
        checker = mod_docs.Checker(mod_docs.load_snapshot(), set())
        checker.file(rel, body.format(tok=tok))
        return {key for _f, key, _w in checker.missing}

    gen = "common/scripted_effects/llm_bridge_politics.txt"
    probe = "common/scripted_effects/llmb_GER_picks.txt"
    assert missing(gen, "GER_wilhelm_canaris") == set()
    assert missing(probe, "GER_wilhelm_canaris") == set()
    assert missing(gen, "GER_wilhelm_canariz") == {"GER_wilhelm_canariz"}
    assert missing("common/scripted_effects/hand_written.txt",
                   "GER_wilhelm_canaris") == {"GER_wilhelm_canaris"}
    # a non-character trigger inside the scope is not a character block
    checker = mod_docs.Checker(mod_docs.load_snapshot(), set())
    checker.file(gen, body.format(tok="GER_wilhelm_canaris").replace(
        "is_hired_as_advisor = yes", "has_war_support > 0.5"))
    assert "GER_wilhelm_canaris" in {key for _f, key, _w in checker.missing}
