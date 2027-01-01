"""#1502 W1: the raid warning from the responder's own tick to the LLM's turn.

In W1 (livechecks/EDITW1) SPR's LLM was told nothing of raids 557 and 558 on it, though the saves
showed 557 detected from 07-07 and 558 from 07-12 and both hit. Two causes, neither seen by the
earlier tests, which called the pieces directly:

* The save path compared the tree build's save with the previous build's. SPR's builds read one
  save (07-07) for three game weeks, so no pair ever differed and nothing was said.
* The daily read from the game was skipped while no save pair had set TOP_RAID_ID, without a word.

This test goes through the real wiring: saves shaped as W1's land in the save folder, the
responder's tick runs its raid read, and the alert has to reach the LLM's plan turn."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import deskcmd
from hoi4_harness import projects_raids as R

INDEX = SimpleNamespace(states={"41": SimpleNamespace(provinces=["3938"]),
                                "175": SimpleNamespace(provinces=["6832"])})


def _raid(rid: int, phase: str, province: int, detected: bool, prep: int, outcome: str = "",
          end: str = "") -> str:
    return (f"\t\t\t\t{{\n\t\t\t\t\tid={{ id={rid} type=84 }}\n\t\t\t\t\tprep_time={prep}\n"
            f"\t\t\t\t\tphase=\"{phase}\"\n"
            + (f"\t\t\t\t\toutcome=\"{outcome}\"\n" if outcome else "")
            + "\t\t\t\t\ttype=\"nuclear_missile_strike\"\n"
            + f"\t\t\t\t\ttarget={{\n\t\t\t\t\t\tprovince={province}\n\t\t\t\t\t}}\n"
            + "\t\t\t\t\traid_source={ type=rocket_site province=11597 tag=\"USA\" }\n"
            + "\t\t\t\t\tnukes=1\n"
            + ("\t\t\t\t\tdetected=yes\n" if detected else "")
            + (f"\t\t\t\t\tend_date=\"{end}\"\n\t\t\t\t\tvictim_country=\"SPR\"\n" if end else "")
            + "\t\t\t\t}\n")


def _save(date: str, rows: list[str]) -> str:
    body = ("\t\t{\n\t\t\ttag=\"USA\"\n\t\t\tpriority=1\n\t\t\traid_instance={\n" + "".join(rows)
            + "\t\t\t}\n\t\t}\n")
    return (f'HOI4txt\ndate="{date}"\nstates={{\n\t41={{\n\t\towner="SPR"\n\t\tcontroller="SPR"\n'
            f'\t}}\n\t175={{\n\t\towner="SPR"\n\t\tcontroller="SPR"\n\t}}\n}}\n'
            f"raids={{\n\tcountries={{\n{body}\t}}\n}}\n"
            "countries={\n\tSPR={\n\t\tstability=0.5\n\t}\n}\n")


#: W1's saves, raid by raid (livechecks/EDITW1/saves, scan_raids.py)
W1 = [
    ("S0", "1945.7.7.9", [_raid(557, "PREPARING", 3938, True, 223),
                          _raid(558, "PREPARING", 6832, False, 127)]),
    ("S1", "1945.7.12.11", [_raid(557, "PREPARED", 3938, True, 336),
                            _raid(558, "PREPARING", 6832, True, 249)]),
    ("S3", "1945.7.15.19", [_raid(557, "IN_PROGRESS", 3938, True, 336),
                            _raid(558, "PREPARING", 6832, True, 329)]),
    ("S4", "1945.7.21.13", [_raid(557, "ENDED", 3938, True, 336, "SUCCESS", "1945.7.16.15"),
                            _raid(558, "PREPARED", 6832, True, 336)]),
    ("S7", "1945.7.26.9", [_raid(557, "ENDED", 3938, True, 336, "SUCCESS", "1945.7.16.15"),
                           _raid(558, "ENDED", 6832, True, 336, "FAILURE", "1945.7.26.6")]),
]


class _Chan:
    """The command DLL's channel: the daily read answers that no detected raid is aimed at SPR
    (what matters here is the save path, and that the read is asked at all)."""

    def __init__(self):
        self.sent = []

    def post_wait(self, recipe, s):
        self.sent.append(recipe)
        return SimpleNamespace(line="LLMB|v5|dll|ack|seq=1|ctor=0x0|posted=0|guard=0|sweep=1|found=0"
                                    "|raids=|check=wrapper|lax=1|us=12|paused=0|speed=3",
                               refused=None, posted=False)


@pytest.fixture
def spr(tmp_path, monkeypatch):
    from test_baked_chat import World

    R.forget_raids()
    folder = tmp_path / "save games"
    folder.mkdir()
    chan = _Chan()
    route = deskcmd.RaidRoute("SPR", lambda o, r=None: None, lambda: chan, folder / "autosave.hoi4",
                              lambda: {"SPR": 5, "USA": 9}, INDEX, unproven=True)
    # as cli.py registers a country whose raids the LLM runs
    monkeypatch.setitem(deskcmd.RAID_WARNS, "SPR", route.warn)
    if hasattr(R, "SAVE_FED"):
        R.SAVE_FED.add("SPR")
    w = World(tmp_path, monkeypatch, person="HAI", llm=("SPR", "USA"))
    prompts = []

    def plan(text, session, **_):
        prompts.append(text)
        return {"rules": [], "summary": "hold"}

    r = w.responder("SPR", plan=plan)
    logged = []
    monkeypatch.setattr(r, "_log", lambda line: logged.append(line))
    yield SimpleNamespace(r=r, folder=folder, chan=chan, prompts=prompts, logged=logged,
                          monkeypatch=monkeypatch)
    r.close()
    R.forget_raids()
    if hasattr(R, "SAVE_FED"):
        R.SAVE_FED.discard("SPR")


def _step(spr, name: str, date: str, rows: list[str], n: int) -> str:
    """Save ``name`` lands in the folder; the game is on its day; one tick; the plan turn."""
    path = spr.folder / f"llmb_fresh{n}.hoi4"
    path.write_text(_save(date, rows), encoding="utf-8")
    import os
    os.utime(path, ns=(n * 10**9 + 10**18, n * 10**9 + 10**18))   # the newest on disk
    y, m, d = (int(x) for x in date.split(".")[:3])
    spr.monkeypatch.setattr(spr.r, "_now_date", lambda: f"{y:04d}-{m:02d}-{d:02d}")
    spr.r.raid_warn_tick()
    thread = getattr(spr.r, "_raid_warn_thread", None)
    assert thread is not None, "the tick asked no raid read"
    thread.join(30)
    before = len(spr.prompts)
    spr.r.run_pending_job()
    return "\n".join(spr.prompts[before:])


def test_1502_w1_the_alerts_reach_the_llms_turn_from_the_responders_tick(spr):
    said = {name: _step(spr, name, date, rows, n) for n, (name, date, rows) in enumerate(W1, 1)}
    # S0: 557 detected, preparing (the first save this session read says it)
    assert "incoming raid detected: USA's nuclear_missile_strike raid 557" in said["S0"]
    assert "558" not in said["S0"]                        # not detected yet: never named
    # S1 (07-12): 558 detected; 557 not said again
    assert "incoming raid detected: USA's nuclear_missile_strike raid 558" in said["S1"]
    assert "raid 557" not in said["S1"]
    # the hits: 557 by S4, 558 by S7, each once
    assert "enemy raid executed: USA's nuclear_missile_strike raid hit" in said["S4"]
    assert "enemy raid executed" in said["S7"] and "FAILURE" in said["S7"].upper()
    # each told in one turn only
    turns = list(said.values())
    assert [sum(1 for t in turns if key in t) for key in ("raid 557 on", "raid 558 on")] == [1, 1]
    assert sum(1 for t in turns if "enemy raid executed" in t) == 2
    # the daily read from the game was asked each game day, with no save needed for its window
    assert len(spr.chan.sent) == len(W1) and all(rc.args[0] & 0xFFFFFFFF == 0
                                                 for rc in spr.chan.sent)
    assert any("incoming raids read for 1945-07-12: 0 detected on us" in x for x in spr.logged)


def test_1502_w1_every_reason_for_not_reading_is_logged_once_and_again_when_it_changes(spr):
    route_warn = deskcmd.RAID_WARNS["SPR"]
    route = route_warn.__self__
    route.channel = lambda: None
    _a, first = route.warn("1945-07-07")
    _a, second = route.warn("1945-07-08")
    assert "the command DLL is not in the game" in first and second == ""
    route.channel = lambda: spr.chan
    _a, back = route.warn("1945-07-09")
    assert "incoming raids read for 1945-07-09" in back
    route.channel = lambda: None
    _a, again = route.warn("1945-07-10")
    assert "the command DLL is not in the game" in again      # a reason that came back is said


def test_1502_w1_a_save_older_than_the_last_one_read_says_nothing(spr):
    assert "raid 558 on" in _step(spr, *W1[1][:2], W1[1][2], 1)
    # the start save (07-04, nothing detected) written afterwards: older, not compared
    assert "raid" not in _step(spr, "start", "1945.7.4.18", [_raid(557, "PREPARING", 3938, False, 160)], 2)


def test_1502_w1_the_replay_path_is_not_the_trees(spr):
    # the tree's pairs say nothing of raids on a country whose responder reads them itself
    ctx = [SimpleNamespace(tag="SPR", save_text=_save(d, rows), index=INDEX) for _n, d, rows in W1]
    said = [a.kind for x, y in zip(ctx, ctx[1:], strict=False) for a in R.detect_raids(x, y)]
    assert "raid_detected" not in said and "got_raided" not in said
