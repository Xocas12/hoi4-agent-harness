"""#396: the mod lines rehearsal 6 (12-19) got wrong. The inputs are copied from that run's game.log
(C:/dev/hoi4-rehearse/rehearsal6-copy/game.log), word for word where a line is quoted.

Kind 27 lives in llm_bridge_on_actions.txt, which world_vm does not run, so a small evaluator below
runs the on_state_control_changed block itself. The world-diplomacy lines run through world_vm."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import pytest

from hoi4_harness import world_news
from hoi4_harness.modcontext.script import parse
from world_vm import MOD, World

ON_ACTIONS = MOD / "common" / "on_actions" / "llm_bridge_on_actions.txt"
WORLD_ON_ACTIONS = MOD / "common" / "on_actions" / "llm_bridge_world_on_actions.txt"


# --- 1. kind 27: a core of the OLD controller, not of whoever the inner FROM turns out to be ---------

@dataclass
class Country:
    tag: str
    harness: bool = False


@dataclass
class State:
    id: int
    name: str
    owner: str
    cores: set[str] = field(default_factory=set)


def _hook(name: str) -> list:
    for key, _, value in parse(ON_ACTIONS.read_text(encoding="utf-8-sig")):
        if key == "on_actions":
            for on, _, body in value:
                if on == name:
                    return next(v for k, _, v in body if k == "effect")
    raise KeyError(name)


class ControlHook:
    """on_state_control_changed: ROOT the new controller, FROM the old, FROM.FROM the state
    (vanilla 00_on_actions.txt:5205). ``inner_from`` says what FROM names once the state scope is
    entered: the documented reading ("old"), the new controller ("root") or the state's owner
    ("owner"). Rehearsal 6 is only consistent with one of the last two."""

    def __init__(self, countries: dict[str, Country], inner_from: str):
        self.countries, self.inner_from = countries, inner_from
        self.targets: dict[str, Country] = {}
        self.log: list[str] = []

    def run(self, root: str, old: str, state: State) -> list[str]:
        self.root, self.old, self.state = self.countries[root], self.countries[old], state
        self.targets, self.log = {}, []
        self._block(self.root, _hook("on_state_control_changed"))
        return self.log

    # scopes
    def _scope(self, this, key):
        if key == "ROOT":
            return self.root
        if key == "FROM.FROM":
            return self.state
        if key == "FROM":
            if isinstance(this, State):
                return {"old": self.old, "root": self.root,
                        "owner": self.countries[self.state.owner]}[self.inner_from]
            return self.old
        if key.startswith("event_target:"):
            return self.targets[key.split(":", 1)[1]]
        raise KeyError(key)

    def _block(self, this, nodes) -> None:
        done = None
        for key, _, value in nodes:
            if key in ("if", "else_if", "else"):
                if key == "if":
                    done = False
                if done:
                    continue
                limit = next((v for k, _, v in value if k == "limit"), []) if key != "else" else []
                if all(self._trigger(this, *n) for n in limit):
                    done = True
                    self._block(this, [n for n in value if n[0] != "limit"])
                continue
            done = None
            if key == "log":
                self.log.append(self._expand(value))
            elif key == "save_event_target_as":
                self.targets[value] = this
            elif key in ("ROOT", "FROM", "FROM.FROM"):
                self._block(self._scope(this, key), value)
            else:
                raise KeyError(f"effect {key}")

    def _trigger(self, this, key, _op, value) -> bool:
        if key == "OR":
            return any(self._trigger(this, *n) for n in value)
        if key == "NOT":
            return not any(self._trigger(this, *n) for n in value)
        if key == "llm_bridge_is_harness":
            return this.harness == (value == "yes")
        if key == "is_core_of":
            return self._scope(this, value).tag in this.cores
        if key in ("ROOT", "FROM", "FROM.FROM"):
            inner = self._scope(this, key)
            return all(self._trigger(inner, *n) for n in value)
        raise KeyError(f"trigger {key}")

    def _expand(self, text: str) -> str:
        values = {"ROOT.GetTag": self.root.tag, "FROM.GetTag": self.old.tag,
                  "FROM.FROM.GetName": self.state.name, "FROM.FROM.GetID": str(self.state.id),
                  "FROM.FROM.Owner.GetTag": self.state.owner}
        return re.sub(r"\[([\w.]+)\]", lambda m: values[m[1]], text)


def _cast() -> dict[str, Country]:
    tags = ("GER", "FRA", "D04", "SOV", "YUG", "ROM", "CRO", "ALB", "POL")
    return {t: Country(t, harness=t == "GER") for t in tags}


#: (game.log ctl line of rehearsal 6, word for word; the state's name; its cores)
HANDED_BACK = [
    ("LLMB|v5|ctl|state=14|to=FRA|from=GER|owner=FRA", "Brittany", {"FRA"}),
    ("LLMB|v5|ctl|state=20|to=D04|from=GER|owner=D04", "Rhone", {"FRA", "D04"}),
    ("LLMB|v5|ctl|state=21|to=D04|from=GER|owner=D04", "Bouches-du-Rhône", {"FRA", "D04"}),
    ("LLMB|v5|ctl|state=108|to=ROM|from=GER|owner=YUG", "Morava", {"YUG"}),
    ("LLMB|v5|ctl|state=107|to=CRO|from=GER|owner=YUG", "Serbia", {"YUG"}),
]


def _ctl(line: str):
    f = dict(p.split("=", 1) for p in line.split("|")[3:])
    return f["to"], f["from"], int(f["state"]), f["owner"]


@pytest.mark.parametrize("inner_from", ["old", "root", "owner"])
@pytest.mark.parametrize("line,name,cores", HANDED_BACK)
def test_396_a_state_germany_only_occupied_going_back_is_not_a_lost_core(inner_from, line, name, cores):
    """Clause 1. Rehearsal 6 printed `tag=FRA|other=GER|kind=27|detail=Brittany` at FRA's
    capitulation (1940.04.19.01): Brittany is no German core. Whatever the inner FROM names, the
    hook must say kind 26."""
    to, frm, sid, owner = _ctl(line)
    hook = ControlHook(_cast(), inner_from)
    out = hook.run(to, frm, State(sid, name, owner, cores))
    assert f"LLMB|v5|evt|tag={to}|other=GER|kind=26|detail={name}" in out
    assert not any("kind=27" in x for x in out), out
    assert line in out                  # the ctl line itself is unchanged


@pytest.mark.parametrize("inner_from", ["old", "root", "owner"])
def test_396_a_real_german_core_lost_still_prints_kind_27(inner_from):
    """Clause 1, the positive side: a GER core taken by SOV."""
    hook = ControlHook(_cast(), inner_from)
    out = hook.run("SOV", "GER", State(5, "Ostpreussen", "GER", {"GER"}))
    assert "LLMB|v5|evt|tag=SOV|other=GER|kind=27|detail=Ostpreussen" in out


def test_396_a_polish_state_handed_to_the_soviets_stays_kind_26():
    """Rehearsal 6 1939.10.29.01: `ctl|state=96|to=SOV|from=GER|owner=SOV`, a Polish state."""
    to, frm, sid, owner = _ctl("LLMB|v5|ctl|state=96|to=SOV|from=GER|owner=SOV")
    for inner_from in ("old", "root", "owner"):
        out = ControlHook(_cast(), inner_from).run(to, frm, State(sid, "Lwów", owner, {"POL"}))
        assert [x for x in out if "|evt|" in x] == ["LLMB|v5|evt|tag=SOV|other=GER|kind=26|detail=Lwów"]


# --- world diplomacy (world_vm) ---------------------------------------------------------------------

def _world() -> World:
    w = World()
    w.add("GER", harness=True, major=True, leader="GER")
    w.add("ITA", major=True, leader="GER")
    w.add("ENG", major=True, leader="ENG")
    w.add("FRA", major=True, leader="ENG")
    w.add("SOV", major=True)
    for tag in ("POL", "GRE", "ROM", "DEN", "ECU", "PRU", "YUG", "BUL"):
        w.add(tag)
    for a, b in (("GER", "POL"), ("GER", "FRA"), ("GER", "DEN"), ("POL", "ROM"), ("PRU", "ECU")):
        w.border(a, b)
    w.countries["ENG"].guarantees.add("POL")
    w.countries["FRA"].guarantees.add("POL")
    w.countries["FRA"].guarantees.add("ROM")
    w.countries["ENG"].guarantees.add("GRE")
    w.tick(7)
    assert w.lines() == [] and w.unknown == []
    return w


def _diplo(w: World) -> list[str]:
    return [x for x in w.lines() if "|diplo|" in x]


def test_396_the_italy_greece_pair_of_a_conference_germany_is_in_prints_no_world_line():
    """Clause 2. game.log 63036-63042 (1941.02.19.01): kinds 39/34/35 GER-GRE, and beside them
    `LLMB|v5|diplo|k=peace|tag=ITA|other=GRE|on=1` / `on=0` for the same conference."""
    w = _world()
    w.war("GER", "GRE")
    w.war("ITA", "GRE")
    w.fire("on_peaceconference_started", "ITA", "GRE")
    w.fire("on_peaceconference_ended", "ITA", "GRE")
    assert _diplo(w) == []
    # When the war is already gone by the hook, the flag kind 39/34 put on the loser still holds.
    w.peace("GER", "GRE")
    w.peace("ITA", "GRE")
    w.countries["GRE"].flags.add("llmb_pc_harness")
    w.fire("on_peaceconference_started", "ITA", "GRE")
    w.fire("on_peaceconference_ended", "ITA", "GRE")
    assert _diplo(w) == [] and w.unknown == []


def test_396_a_conference_with_no_harness_country_still_prints():
    """Clause 2, the other side: ECU-PRU, 1941.03.12.14, word for word."""
    w = _world()
    w.war("ECU", "PRU")
    w.fire("on_peaceconference_started", "ECU", "PRU")
    w.fire("on_peaceconference_ended", "ECU", "PRU")
    assert _diplo(w) == ["LLMB|v5|diplo|k=peace|tag=ECU|other=PRU|on=1",
                         "LLMB|v5|diplo|k=peace|tag=ECU|other=PRU|on=0"]


def test_396_the_harness_winner_flags_the_loser_and_kind_35_clears_it():
    """Clause 2: the flag the world line reads is set by the kind 39 and 34 hooks for a harness
    winner and cleared by kind 35 (llm_bridge_on_actions.txt; world_vm does not run that file)."""
    for hook, effect in (("on_before_peace_conference_start", "set_country_flag"),
                         ("on_peaceconference_started", "set_country_flag"),
                         ("on_peaceconference_ended", "clr_country_flag")):
        body = _hook(hook)
        flagged = [v for k, _, v in body if k == "if"
                   and ("llm_bridge_is_harness", "=", "yes") in next(x for kk, _, x in v if kk == "limit")
                   and any(kk == "FROM" and (effect, "=", "llmb_pc_harness") in x for kk, _, x in v)]
        assert flagged, hook


def test_396_guarantees_ended_by_a_faction_join_print_nothing():
    """Clause 3. Rehearsal 6 1939.09.03.01: `k=guarantee|tag=ENG|other=POL|on=0` and
    `k=guarantee|tag=FRA|other=POL|on=0` two days after POL joined ENG's faction."""
    w = _world()
    w.countries["POL"].leader = "ENG"
    w.countries["ENG"].guarantees.discard("POL")
    w.countries["FRA"].guarantees.discard("POL")
    w.tick(7)
    out = _diplo(w)
    assert "LLMB|v5|diplo|k=faction_join|tag=POL|other=ENG|on=1" in out
    assert not any("k=guarantee" in x for x in out), out
    assert w.unknown == []


def test_396_a_guarantee_ended_by_joining_the_other_side_or_by_war():
    """Clause 3. `k=guarantee|tag=FRA|other=ROM|on=0` (1939.10.29.01) after ROM joined GER's
    faction: still news, printed bare. A guarantee voided by a war between the two says why."""
    w = _world()
    w.countries["ROM"].leader = "GER"
    w.countries["FRA"].guarantees.discard("ROM")
    w.tick(7)
    assert "LLMB|v5|diplo|k=guarantee|tag=FRA|other=ROM|on=0" in _diplo(w)
    w.war("ENG", "GRE")
    w.countries["ENG"].guarantees.discard("GRE")
    w.tick(7)
    assert _diplo(w) == ["LLMB|v5|diplo|k=guarantee|tag=ENG|other=GRE|on=0|why=war"]
    assert w.unknown == []


def test_396_a_pact_between_co_belligerents_says_ally():
    """Clause 4. Rehearsal 6 1939.09.03.01: `LLMB|v5|diplo|k=nap|tag=FRA|other=POL|on=1`, FRA and
    POL both at war with GER (and in ENG's faction). A pact between strangers stays plain."""
    w = _world()
    for tag in ("ENG", "FRA", "POL"):
        w.war("GER", tag)
    w.nap("FRA", "POL")
    w.nap("SOV", "YUG")
    w.tick(7)
    out = _diplo(w)
    assert "LLMB|v5|diplo|k=nap|tag=FRA|other=POL|on=1|ally=1" in out
    assert "LLMB|v5|diplo|k=nap|tag=SOV|other=YUG|on=1" in out
    # Only a faction, no shared war: GER-BUL at 1941.07.14.24, a day after BUL joined the Axis.
    w.countries["BUL"].leader = "GER"
    w.tick()
    w.lines()
    w.nap("GER", "BUL")
    w.tick()
    assert _diplo(w) == ["LLMB|v5|diplo|k=nap|tag=GER|other=BUL|on=1|ally=1"]
    assert w.unknown == []


def test_396_the_new_fields_leave_the_harness_reading_the_same_kind():
    """The contract's "any other field is ignored" (docs/llmb-diplo.md): the parser on main reads
    the lines with why= and ally= as the same item."""
    for line in ("LLMB|v5|diplo|k=guarantee|tag=ENG|other=GRE|on=0|why=war",
                 "LLMB|v5|diplo|k=nap|tag=FRA|other=POL|on=1|ally=1"):
        items = world_news.parse(f"[03:25:00][1939.09.03.01]: {line}", "GER")
        assert len(items) == 1, line


def test_396_a_join_and_leave_in_one_tick_prints_no_join():
    """Clause 5. game.log 22822-22823, 1940.02.21.20:
    `LLMB|v5|dlc|date= 20:00, 21 February, 1940|tag=GER|k=left_faction|who=DEN|other=GER` then
    `LLMB|v5|diplo|k=faction_join|tag=DEN|other=GER|on=1`; on_leave_faction runs while DEN is still
    a member it had not recorded (added by add_to_faction, which fires no hook)."""
    w = _world()
    w.countries["DEN"].leader = "GER"            # add_to_faction: no hook
    w.fire("on_leave_faction", "DEN", "GER")     # fires before the membership changes
    w.countries["DEN"].leader = None
    w.tick(2)
    assert _diplo(w) == [] and w.unknown == []
    hooks = re.findall(r"^\t(on_\w+) = \{", WORLD_ON_ACTIONS.read_text(encoding="utf-8-sig"), re.M)
    assert "on_leave_faction" not in hooks


def test_396_the_kind_39_comment_says_what_rehearsal_6_measured():
    """Clause 6: the hook fired for one conference of five; the comment no longer claims every pair."""
    text = ON_ACTIONS.read_text(encoding="utf-8-sig")
    block = text.split("# on_before_peace_conference_start")[1]
    block = block.split("on_before_peace_conference_start = {")[0]
    assert "called for every pair before the conference opens" not in block
    assert "never wait for 39" in block and "before=0" in block
    # The counter stays outside the filter: the pcn line counts every call.
    body = text.split("on_before_peace_conference_start = {")[1]
    assert body.index("add_to_variable = { global.llmb_pc_before = 1 }") < body.index("if = {")


# --- review of #399 -----------------------------------------------------------------------------

def test_396_a_separate_war_of_the_harness_country_with_the_loser_does_not_hide_the_conference():
    """Clause 2, review of #399: GER at war with SOV must not hide a JAP-SOV conference of another
    war. Only a harness country on the winner's side (or the kind 39/34 flag) leaves it out."""
    w = _world()
    w.add("JAP", major=True)
    w.war("GER", "SOV", "barbarossa")
    w.war("JAP", "SOV", "manchuria")
    w.fire("on_peaceconference_started", "JAP", "SOV")
    w.fire("on_peaceconference_ended", "JAP", "SOV")
    assert _diplo(w) == ["LLMB|v5|diplo|k=peace|tag=JAP|other=SOV|on=1",
                         "LLMB|v5|diplo|k=peace|tag=JAP|other=SOV|on=0"]
    # One war, GER and JAP on its one side: GER is in that conference, no world line.
    w = _world()
    w.add("JAP", major=True)
    w.war("GER", "SOV", "barbarossa")
    w.war("JAP", "SOV", "barbarossa")
    w.fire("on_peaceconference_started", "JAP", "SOV")
    w.fire("on_peaceconference_ended", "JAP", "SOV")
    assert _diplo(w) == [] and w.unknown == []


def test_396_a_world_peace_line_that_slips_through_is_one_conference_item_with_kind_34():
    """Review of #399: when the GER-GRE war is gone by _started and kind 39 did not fire, the mod
    still prints ITA-GRE (rehearsal 6 game.log 63036-63042 order: 39, the world line, then 34).
    The harness folds it and GER's kinds 34/35 into one conference item over GRE."""
    w = _world()
    w.fire("on_peaceconference_started", "ITA", "GRE")
    assert _diplo(w) == ["LLMB|v5|diplo|k=peace|tag=ITA|other=GRE|on=1"]
    feed = world_news.WorldNews("GER")
    stamp = "[03:25:00][1941.02.19.01]: "
    for line in ("LLMB|v5|diplo|k=peace|tag=ITA|other=GRE|on=1",
                 "LLMB|v5|evt|tag=GER|other=GRE|kind=34|detail=started",
                 "LLMB|v5|evt|tag=GER|other=GRE|kind=35|detail=ended",
                 "LLMB|v5|diplo|k=peace|tag=ITA|other=GRE|on=0"):
        feed.line(stamp + line)
    peace = [it for it in feed.items.values() if it.kind == "peace"]
    assert len(peace) == 1, [it.text for it in peace]
    assert peace[0].text.startswith("peace conference over GRE: winners ITA, you")


def test_396_the_harness_reads_ally_and_why():
    """Review of #399: nothing read the new fields. A pact the mod marks ally=1 is no news (even
    when the lines alone cannot tell the two are allies), and a guarantee ended by war says so."""
    stamp = "[03:25:00][1939.09.03.01]: "
    feed = world_news.WorldNews("GER")
    assert feed.line(stamp + "LLMB|v5|diplo|k=nap|tag=FRA|other=POL|on=1|ally=1") == []
    assert feed.line(stamp + "LLMB|v5|diplo|k=nap|tag=FRA|other=POL|on=0") == []
    got = feed.line(stamp + "LLMB|v5|diplo|k=nap|tag=SOV|other=YUG|on=1")
    assert [it.text for it in got] == ["SOV and YUG signed a non-aggression pact"]
    got = feed.line(stamp + "LLMB|v5|diplo|k=guarantee|tag=ENG|other=GRE|on=0|why=war")
    assert [it.text for it in got] == ["ENG's guarantee of GRE ended: ENG is at war with GRE"]
    got = feed.line(stamp + "LLMB|v5|diplo|k=guarantee|tag=GER|other=ROM|on=0|why=war")
    assert [it.text for it in got] == ["your guarantee of ROM ended: you are at war with ROM"]
    assert world_news.note_text(stamp + "LLMB|v5|diplo|k=nap|tag=GER|other=BUL|on=1|ally=1", "GER") is None
    assert world_news.note_text(stamp + "LLMB|v5|diplo|k=nap|tag=GER|other=BUL|on=1", "GER")
