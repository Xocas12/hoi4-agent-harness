"""#1211: the pick probe prints a row only when its state changes, plus a full set on the country's
first run, every 30 days, and when the responder asks (live op picks.picks_full: a responder that
starts or attaches, a reload it sees, a run it rejected). V1-B logged 1,053,872 pick lines in five
game years, about 565 a day, nearly all the same as the day before. #1152 rides along: an advisor
row is drawn only while the country has the character, so a foreign advisor wakes no one.

The probe runs in the fake game's script VM over the same generator the install writes; the
playset is test_851's synthetic one (1.20 layout), and KX's shape (#1168 offices, a mod's own
characters) is test_1164's kx_playset and office_mod fixture."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import hooks, mod_docs, picks
from hoi4_harness.fakememgame import Country, FakeMemory, ScriptVM
from hoi4_harness.identifiers import IdentifierIndex, Mod, Playset
from test_851_picks import FILES

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
KX = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture(autouse=True)
def _fresh():
    picks.reset()
    picks._INDEX[0] = None
    yield
    picks.reset()
    picks._INDEX[0] = None


@pytest.fixture
def index(tmp_path):
    for rel, body in FILES.items():
        path = tmp_path / "game" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8-sig" if rel.endswith(".yml") else "utf-8")
    return IdentifierIndex(playset=Playset.from_paths(tmp_path / "game"))


class Game:
    """One country's probe, run a game day at a time; ``day()`` returns that day's log lines."""

    def __init__(self, text: str, tag: str = "SWE", triggers: str = ""):
        self.tag = tag
        self.vm = ScriptVM(FakeMemory(), [text])
        if triggers:
            self.vm.load(triggers, triggers=True)
        self.country = self.vm.countries[tag] = Country(tag)

    def day(self) -> list[str]:
        self.vm.log.clear()
        self.vm.run(self.tag, picks.effect_name(self.tag))
        return [line.split("]: ", 1)[1] for line in self.vm.log]


def _swe(index) -> Game:
    text = picks.mod_texts(index, "SWE")[picks.effect_file("SWE")]
    game = Game(text, triggers=FILES["common/scripted_triggers/swe_triggers.txt"])
    game.country.characters.add("SWE_per_edvin_skold")
    return game


def _picks(lines):
    return [line for line in lines if "|pick|" in line]


def _end(lines) -> str:
    [end] = [line for line in lines if "|pickend|" in line]
    return end


def test_1211_a_day_with_no_change_prints_only_the_end_line_and_a_change_prints_once(index):
    game = _swe(index)
    first = game.day()
    assert len(_picks(first)) == 4 and "|n=4|full=1|" in _end(first)
    for _ in range(5):
        assert game.day() == ["LLMB|v5|pickend|tag=SWE|n=0|full=0|pp=500|army=0|navy=0|air=0"]
    game.country.stats["war_support"] = 0.6                 # war_economy and the spirit open up
    changed = game.day()
    assert sorted(_picks(changed)) == ["LLMB|v5|pick|tag=SWE|k=l|id=war_economy|s=1",
                                       "LLMB|v5|pick|tag=SWE|k=s|id=bold_attack_spirit|s=1"]
    assert "|n=2|full=0|" in _end(changed)
    assert _picks(game.day()) == []                         # printed once
    game.country.ideas.add("war_economy")                   # taken: held
    assert _picks(game.day()) == ["LLMB|v5|pick|tag=SWE|k=l|id=war_economy|s=2"]
    game.country.characters.discard("SWE_per_edvin_skold")  # gone: no longer drawn
    assert _picks(game.day()) == ["LLMB|v5|pick|tag=SWE|k=a|id=SWE_per_edvin_skold|s=-1"]
    assert game.vm.unknown == []


def test_1211_a_full_set_on_the_first_run_every_30_days_and_when_asked(index):
    game = _swe(index)
    days = [game.day() for _ in range(61)]
    full = [i for i, lines in enumerate(days) if "|full=1|" in _end(lines)]
    assert full == [0, 29, 59]
    assert all(len(_picks(days[i])) == 4 for i in full)
    # the live op the responder posts sets the flag; the next run prints every drawn row once
    op = picks.LIVE_OPS[0]
    assert f"{op.name}" == picks.FULL_OP.split(".", 1)[1] and op.args_schema == ()
    assert op.effect_body("SWE", {}) == f"set_country_flag = {picks.FULL_FLAG}"
    game.country.flags.add(picks.FULL_FLAG)
    asked = game.day()
    assert len(_picks(asked)) == 4 and "|full=1|" in _end(asked)
    assert picks.FULL_FLAG not in game.country.flags
    assert _picks(game.day()) == []


def test_1211_a_late_reader_waits_for_a_full_set_then_lays_changes_on_it(index):
    hooks.load()
    picks._INDEX[0] = index
    game = _swe(index)
    probe = picks.probe_for("SWE")

    def feed(lines):
        for line in lines:
            hooks.notes(f"[12:00:00][1936.1.2.12]: {line}", "SWE")

    game.day()                                              # the first, full, run: missed
    feed(game.day())                                        # attached here: a run of changes
    assert probe.runs == 0 and probe.state == {}            # nothing to lay it on yet
    game.country.flags.add(picks.FULL_FLAG)                 # the responder's picks_full
    feed(game.day())
    assert probe.full_runs == 1 and len(probe.state) == 4
    game.country.stats["war_support"] = 0.6
    feed(game.day())
    assert probe.state[("l", "war_economy")] == 1 and probe.state[("l", "civilian_economy")] == 1
    game.country.characters.discard("SWE_per_edvin_skold")
    feed(game.day())
    assert ("a", "SWE_per_edvin_skold") not in probe.state and len(probe.state) == 3


def test_1211_the_end_line_count_still_rejects_a_run_with_a_line_lost(index):
    hooks.load()
    picks._INDEX[0] = index
    game = _swe(index)
    probe = picks.probe_for("SWE")
    full = game.day()
    for line in full[1:]:                                   # the first pick line lost
        hooks.notes(f"[12:00:00][1936.1.2.12]: {line}", "SWE")
    assert probe.runs == 0 and probe.gaps == 1
    game.country.stats["war_support"] = 0.6
    changes = game.day()
    for line in [changes[0], changes[-1]]:                  # one of two changes lost
        hooks.notes(f"[12:00:00][1936.1.3.12]: {line}", "SWE")
    assert probe.runs == 0 and probe.gaps == 2


def _session(pid: int):
    return SimpleNamespace(mem=SimpleNamespace(pid=pid, create_time=1.0))


class _Delivery:
    def __init__(self):
        self.session = _session(100)
        self.posted: list[tuple] = []

    def probe(self, op, args, key):
        self.posted.append((op, args, key))
        return key


def test_1211_the_responder_asks_once_per_attach_reload_and_rejected_run():
    asker, delivery = picks.FullRequester(), _Delivery()
    assert asker.tick(delivery) and not asker.tick(delivery)
    assert asker.tick(delivery, rewinds=1) and not asker.tick(delivery, rewinds=1)
    assert asker.tick(delivery, rewinds=1, gaps=1) and not asker.tick(delivery, rewinds=1, gaps=1)
    delivery.session = _session(200)                        # a new game process: ask again
    assert asker.tick(delivery, rewinds=1, gaps=1)
    assert [p[0] for p in delivery.posted] == [picks.FULL_OP] * 4
    assert asker.tick(type("Offline", (), {"session": None})()) is False
    assert asker.tick(type("Unattached", (), {"session": _session(0)})()) is False


def test_1211_the_responder_tick_posts_the_full_set_request():
    from hoi4_harness import responder

    src = Path(responder.__file__).read_text(encoding="utf-8")
    tick = src[src.index("    def tick(self"):]
    tick = tick[:tick.index("\n    def ", 10)]
    assert "self.ask_picks_full()" in tick


def test_1211_lines_a_day_before_and_after_on_the_fake_game(index):
    """365 days, two changes: the old probe printed every drawn row and the end line each day."""
    game = _swe(index)
    after = 0
    for d in range(365):
        if d == 100:
            game.country.stats["war_support"] = 0.6
        if d == 200:
            game.country.ideas.add("war_economy")
        after += len(game.day())
    drawn = 4
    before = (drawn + 1) * 365
    # 365 end lines, 13 full sets (day 1 and every 30 days) of 4, 3 changed rows
    assert after == 365 + 13 * drawn + 3
    assert after / 365 < 1.2 < before / 365 == 5


def test_1211_an_advisor_of_another_country_prints_nothing_and_wakes_no_one(index):
    """#1152 V1-B: ENG held the clock 32 times for "you can take something new: advisor
    CZE_sergej_ingr". A role whose character the country lacks is never drawn."""
    hooks.load()
    picks._INDEX[0] = index
    game = _swe(index)
    game.country.characters.clear()
    lines = game.day()
    assert not [line for line in lines if "SWE_per_edvin_skold" in line]
    for line in lines:
        hooks.notes(f"[12:00:00][1936.1.2.12]: {line}", "SWE")
    assert ("a", "SWE_per_edvin_skold") not in picks.probe_for("SWE").state
    assert "has_idea" not in " ".join(game.vm.unknown)


def test_1211_kx_offices_print_only_when_held_and_the_mod_checks_clean():
    """KX shape: the #1168 offices (288 office rows in GER's probe for the real mod) print a line
    only when one is taken or let go, never in a full set while empty."""
    index = SimpleNamespace(playset=Playset(KX / "kx_playset" / "game", [Mod.load(KX / "office_mod")]))
    text = picks.mod_texts(index, "GER")[picks.effect_file("GER")]
    import re

    offices = sorted(set(re.findall(r"\|k=i\|id=(\w+)\|", text)))
    assert offices
    game = Game(text, tag="GER")
    first = game.day()
    assert not [line for line in first if "|k=i|" in line]  # none held: none printed
    held = offices[0]
    game.country.ideas.add(held)
    assert [line for line in _picks(game.day()) if "|k=i|" in line] == \
        [f"LLMB|v5|pick|tag=GER|k=i|id={held}|s=2"]
    assert _picks(game.day()) == []
    game.country.flags.add(picks.FULL_FLAG)
    assert [line for line in _picks(game.day()) if "|k=i|" in line] == \
        [f"LLMB|v5|pick|tag=GER|k=i|id={held}|s=2"]
    checker = mod_docs.check(MOD, extra=list(picks.mod_texts(index, "GER").items()),
                             also_defined=mod_docs.playset_defined(KX / "kx_playset" / "game"))
    mine = [m for m in checker.missing if "picks" in str(m[0])]
    assert mine == [], mine[:5]



def _block(text: str, name: str) -> str:
    start = text.index(f"\n{name} = {{") + 1
    return text[start:text.index("\n}\n", start) + 3]


def test_1152_slot_free_counts_only_the_countrys_own_advisors():
    """V1-B: the same "not a valid Idea" lines came from slot_free, which tested has_idea on every
    advisor idea in the world. The committed file now counts in an effect, has_idea behind
    has_character, and the trigger reads the count."""
    from hoi4_harness import politics_live as P

    effects = (MOD / P.EFFECTS_FILE).read_text(encoding="utf-8")
    triggers = (MOD / P.TRIGGERS_FILE).read_text(encoding="utf-8")
    body = [line for line in triggers.splitlines() if line and not line.startswith("#")]
    assert body and not [line for line in body if "has_idea" in line or "count_triggers" in line]
    count = _block(effects, "llm_bridge_pl_slot_count_air_chief")
    rows = [line for line in count.splitlines() if "has_idea" in line]
    assert rows and all(line.lstrip().startswith("if = { limit = { has_character = ") for line in rows)
    hire = _block(effects, "llm_bridge_pl_hire_albert_kesselring")
    assert hire.index("llm_bridge_pl_slot_count_air_chief = yes") < hire.index(
        "llm_bridge_pl_slot_free_air_chief = yes")
    vm = ScriptVM(FakeMemory(), [count + "\nprobe = {\n\tllm_bridge_pl_slot_count_air_chief = yes\n"
                                 "\tif = { limit = { llm_bridge_pl_slot_free_air_chief = yes } "
                                 'log = "free" }\n}\n'])
    vm.load(_block(triggers, "llm_bridge_pl_slot_free_air_chief"), triggers=True)
    ger = vm.countries["GER"] = Country("GER")
    ger.ideas.add("goering")                     # the idea alone: not GER's character, not counted
    vm.run("GER", "probe")
    assert [line.split("]: ")[1] for line in vm.log] == ["free"]
    ger.characters.add("GER_hermann_goring")
    ger.hired.add("GER_hermann_goring")
    vm.log.clear()
    vm.run("GER", "probe")
    assert vm.log == [] and vm.unknown == []
