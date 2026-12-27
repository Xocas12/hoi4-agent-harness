"""live_front.py: the live front tier's reader, on real-format game.log lines.

tests/fixtures/live_front/real_1941_game_log.txt is copied from a real 1.20 game.log (SOV and GER as harness
tags, May 1941): state, army, war, div, divend, evt 26/27, intel, dyn and research lines. The new
ctl / own / ownbegin / ownend lines and the extended div line are written here in the same format
the mod prints (llm_bridge_on_actions.txt, llm_bridge_live.txt, llm_bridge_divisions.txt)."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

from hoi4_harness.live_front import (
    MAX_CHANGES,
    ControlChange,
    LiveFrontReader,
    parse_line,
)

FIXTURE = Path(__file__).parent / "fixtures" / "live_front" / "real_1941_game_log.txt"
#: A real game.log to time the reader on: named by the person (HOI4_REAL_LOG), never found.
#: The path used to be this PC's Documents folder, read by every local test run (#683).
REAL_LOG = Path(os.environ.get("HOI4_REAL_LOG") or "no-real-log-named")


def stamp(day: str, hour: int = 12) -> str:
    """The engine's prefix for a game date "1941.05.02"."""
    return f"[22:03:31][{day}.{hour:02d}]: "


def ctl(day: str, state: int, to: str, frm: str, owner: str = "", hour: int = 12) -> str:
    return f"{stamp(day, hour)}LLMB|v5|ctl|state={state}|to={to}|from={frm}|owner={owner or frm}"


def sweep(day: str, rows: list[tuple[int, str, str]], n: int | None = None, hour: int = 12) -> list[str]:
    lines = [f"{stamp(day, hour)}LLMB|v5|ownbegin|n=0"]
    lines += [f"{stamp(day, hour)}LLMB|v5|own|state={s}|owner={o}|ctl={c}" for s, o, c in rows]
    lines.append(f"{stamp(day, hour)}LLMB|v5|ownend|n={len(rows) if n is None else n}")
    return lines


def write(path: Path, lines: list[str], *, end: str = "\n") -> None:
    with path.open("a", encoding="utf-8", newline="") as handle:
        handle.write("\n".join(lines) + end)


@pytest.fixture
def log(tmp_path: Path) -> Path:
    path = tmp_path / "game.log"
    path.write_text("[16:29:10][1936.01.01.12]: [game.cpp:1] Starting game\n", encoding="utf-8")
    return path


# --- parse_line ----------------------------------------------------------------------------------

def test_parse_line_every_kind():
    lines = FIXTURE.read_text(encoding="utf-8").splitlines()
    kinds = {parse_line(line)[0] for line in lines}
    assert {"state", "army", "war", "div", "divend", "evt", "intel", "dyn", "research"} <= kinds
    kind, iso, fields = parse_line(
        "[17:17:52][1937.08.18.22]: LLMB|v5|div|tag=SOV|state=137|ctl=SOV|own=3|own_weak=0|foe=0|foe_weak=0")
    assert (kind, iso) == ("div", "1937-08-18")
    assert fields == {"tag": "SOV", "state": "137", "ctl": "SOV", "own": "3", "own_weak": "0",
                      "foe": "0", "foe_weak": "0"}
    assert parse_line(ctl("1941.05.02", 242, "GER", "SOV")) == (
        "ctl", "1941-05-02", {"state": "242", "to": "GER", "from": "SOV", "owner": "SOV"})
    assert parse_line(sweep("1941.05.02", [(1, "FRA", "GER")])[1])[2] == {
        "state": "1", "owner": "FRA", "ctl": "GER"}
    assert parse_line(sweep("1941.05.02", [])[0])[:2] == ("ownbegin", "1941-05-02")
    assert parse_line(sweep("1941.05.02", [], n=1081)[-1])[2] == {"n": "1081"}
    # hour 24 is the end of the day it names
    assert parse_line(lines[-1])[1] == "1941-05-13"


def test_parse_line_drops_unexpanded_and_foreign_lines():
    kind, _, fields = parse_line(
        f"{stamp('1941.05.02')}LLMB|v5|state|tag=SOV|pp=12|cthreat=[?llmb_cthreat]|fuel_k=[?llmb_fuel_k]")
    assert kind == "state" and fields == {"tag": "SOV", "pp": "12"}
    _, _, fields = parse_line(
        f"{stamp('1941.05.02')}LLMB|v5|ctl|state=[FROM.FROM.GetID]|to=GER|from=SOV|owner=[FROM.FROM.Owner.GetTag]")
    assert fields == {"to": "GER", "from": "SOV"}
    assert parse_line("[22:03:31][1941.05.02.22]: [game.cpp:1] not ours") is None
    assert parse_line(f"{stamp('1941.05.02')}LLMB|v4|state|tag=SOV") is None
    assert parse_line("LLMB|v5|state|tag=SOV|pp=1")[1] is None       # no engine prefix: no date


# --- the country ---------------------------------------------------------------------------------

def test_real_lines_sov(tmp_path):
    path = tmp_path / "game.log"
    path.write_bytes(FIXTURE.read_bytes())
    front = LiveFrontReader(path, "sov").poll()
    assert front.tag == "SOV" and front.date == "1941-05-02"
    n = front.numbers
    assert (n.date, n.pp, n.stab, n.ws, n.civ, n.mil, n.divisions) == (
        "1941-05-02", 121.27682, 76.92, 64.731, 2.0, 2.0, 10)
    assert n.manpower_k == pytest.approx(738.572)          # the old mod: mp / 1000
    # Fields this log's mod did not print yet are None, never 0.
    assert (n.fuel_k, n.max_fuel_k, n.convoys, n.convoy_threat, n.casualties_k, n.command_power,
            n.avail_civ, n.controlled_states, n.occupied_states) == (None,) * 9
    assert [e.tag for e in front.enemies] == ["GER", "HOL", "SPR", "ITA", "GRE", "NOR", "POR", "FIN", "D11"]
    assert front.enemies[0].border and front.enemies[0].divs == 546 and front.enemies[0].surr == 0.0
    assert [f.state for f in front.front] == [214, 567, 572, 573, 583, 590]
    s572 = front.front[2]
    # #1150: SOV's own state: the enemy in it stands in or next to its provinces, count kept
    assert (s572.controller, s572.own, s572.foe, s572.owner, s572.core, s572.contested) == (
        "SOV", 0, 26, None, None, None)
    assert s572.foe_basis == "exact"
    # Old-format evt 26/27 lines name a state, not an id: they never touch the map.
    assert dict(front.control) == {} and front.seq == 0 and front.changes_since(0) == []


def test_real_lines_ger_ignores_sov(tmp_path):
    path = tmp_path / "game.log"
    path.write_bytes(FIXTURE.read_bytes())
    front = LiveFrontReader(path, "GER").poll()
    assert front.date == "1941-05-13" and front.numbers.divisions == 555 and front.numbers.pp == 959.695
    assert [(e.tag, e.divs, e.border, e.surr) for e in front.enemies] == [("D04", 13, False, 20.683)]
    assert front.front == ()                                  # divend n=0: a real, empty answer


def test_new_state_fields_and_extended_div_line(log):
    write(log, [
        f"{stamp('1941.05.13', 24)}LLMB|v5|state|date= 24:00, 13 May, 1941|tag=GER|pp=959.695|stab=100|ws=100"
        "|civ=406|mil=369|doc=60|owned=691|mp=3301129|ai=0|techs=132|built_civ=41|built_mil=69|built_dock=0"
        "|built_infra=10|rslots=5|surr=0|fuel_k=21.4|max_fuel_k=48|convoys=310|cthreat=0.12|mp_k=1204.5"
        "|cas_k=410.2|cp=120|avail_civ=34|cstates=312|ostates=88",
        f"{stamp('1941.05.13', 24)}LLMB|v5|army|tag=GER|divisions=546|delegated=0",
        f"{stamp('1941.05.13', 24)}LLMB|v5|war|tag=GER|enemy=SOV|divs=81|border=1|surr=81.5",
        f"{stamp('1941.05.13', 24)}LLMB|v5|div|tag=GER|state=242|ctl=GER|own=12|own_weak=1|foe=4|foe_weak=0"
        "|owner=SOV|core=0|cont=1",
        f"{stamp('1941.05.13', 24)}LLMB|v5|div|tag=GER|state=64|ctl=GER|own=3|own_weak=0|foe=0|foe_weak=0"
        "|owner=GER|core=1|cont=0",
        f"{stamp('1941.05.13', 24)}LLMB|v5|divend|tag=GER|n=2",
    ])
    front = LiveFrontReader(log, "GER").poll()
    n = front.numbers
    assert (n.fuel_k, n.max_fuel_k, n.convoys, n.convoy_threat, n.manpower_k, n.casualties_k,
            n.command_power, n.avail_civ, n.controlled_states, n.occupied_states, n.divisions) == (
        21.4, 48.0, 310.0, 0.12, 1204.5, 410.2, 120.0, 34.0, 312, 88, 546)
    assert front.enemies[0].surr == 81.5
    s64, s242 = front.front
    assert (s242.owner, s242.core, s242.contested, s242.own_weak) == ("SOV", False, True, 1)
    assert (s64.owner, s64.core, s64.contested) == ("GER", True, False)


def test_partial_div_run_keeps_last_complete_front(log):
    write(log, [
        f"{stamp('1941.05.13')}LLMB|v5|div|tag=GER|state=1|ctl=GER|own=1|own_weak=0|foe=0|foe_weak=0",
        f"{stamp('1941.05.13')}LLMB|v5|divend|tag=GER|n=1",
        f"{stamp('1941.05.14')}LLMB|v5|div|tag=GER|state=2|ctl=GER|own=1|own_weak=0|foe=0|foe_weak=0",
        f"{stamp('1941.05.14')}LLMB|v5|div|tag=GER|state=[THIS.GetID]|ctl=GER|own=1|own_weak=0|foe=0|foe_weak=0",
        f"{stamp('1941.05.14')}LLMB|v5|divend|tag=GER|n=2",
    ])
    assert [f.state for f in LiveFrontReader(log, "GER").poll().front] == [1]


# --- the map -------------------------------------------------------------------------------------

SEED_CTL = {1: "SOV", 2: "SOV", 3: "GER"}
SEED_OWN = {1: "SOV", 2: "SOV", 3: "GER"}


def test_seed_and_overlay_drop_changes_on_or_before_the_save(log):
    write(log, [ctl("1941.04.30", 1, "GER", "SOV"), ctl("1941.05.01", 2, "GER", "SOV"),
                ctl("1941.05.02", 3, "SOV", "GER", owner="GER")])
    reader = LiveFrontReader(log, "GER")
    reader.seed(SEED_CTL, SEED_OWN, "1941-05-01")
    front = reader.poll()
    assert front.seed_date == "1941-05-01"
    c = front.control
    assert (c[1].controller, c[1].source, c[1].since) == ("SOV", "save", None)
    assert (c[2].controller, c[2].source) == ("SOV", "save")
    assert (c[3].controller, c[3].owner, c[3].source, c[3].since) == ("SOV", "GER", "live", "1941-05-02")
    # The history keeps all three, whatever the seed hides.
    assert [ch.state for ch in front.changes_since(0)] == [1, 2, 3]
    with pytest.raises(TypeError):
        front.control[1] = c[1]          # a read-only copy


def test_seed_takes_the_saves_own_date_format(log):
    write(log, [ctl("1941.05.01", 1, "GER", "SOV", hour=23), ctl("1941.05.02", 2, "GER", "SOV")])
    reader = LiveFrontReader(log, "GER")
    reader.seed(SEED_CTL, SEED_OWN, "1941.5.1.1")             # PublicWorld.date, as the save writes it
    front = reader.poll()
    assert front.seed_date == "1941-05-01" and front.seed_stamp == (1941, 5, 1, 1)
    # Hour 23 of the save's day is after a save written at hour 1 (the review of f2831ab).
    assert front.control[1].source == "live" and front.control[2].source == "live"
    # A controller the save does not give (not occupied) is the owner.
    reader.seed({}, {5: "ITA"}, "1941-05-01")
    assert reader.snapshot().control[5].controller == "ITA"


def test_a_flip_later_on_the_saves_own_day_is_laid_on_the_map(log):
    """Review of f2831ab: the autosave is written at hour 1; a flip at hour 12 that day is after it
    and must reach the map and the changes since the save."""
    write(log, [ctl("1941.05.01", 1, "GER", "SOV", hour=0), ctl("1941.05.01", 2, "GER", "SOV", hour=12)])
    reader = LiveFrontReader(log, "GER")
    reader.seed(SEED_CTL, SEED_OWN, "1941.5.1.1")
    front = reader.poll()
    assert front.control[1].source == "save"              # hour 0: before the save was written
    assert (front.control[2].controller, front.control[2].source) == ("GER", "live")
    assert [c.state for c in front.since_seed(front.changes_since(0))] == [2]


def _ticked(day: str) -> str:
    return f"{stamp(day)}LLMB|v5|army|tag=GER|divisions=500|delegated=0"


def test_a_reload_to_before_the_save_takes_the_sweep_after_it(log):
    """Review of f2831ab: loading a save older than the seeded one kept the abandoned timeline,
    because the post-load sweep (dated before the save) and the flips after it were thrown away."""
    reader = LiveFrontReader(log, "GER")
    reader.seed({5: "GER", 6: "GER", 7: "SOV"}, {5: "GER", 6: "GER", 7: "SOV"}, "1941.5.1.1")
    write(log, [_ticked("1941.05.20")])
    reader.poll()
    write(log, sweep("1941.04.10", [(5, "SOV", "SOV"), (6, "GER", "GER"), (7, "SOV", "SOV")])
          + [ctl("1941.04.11", 6, "SOV", "GER", owner="GER")])
    front = reader.poll()
    assert reader.reloads == 1 and front.seed_stale
    assert (front.control[5].controller, front.control[5].source) == ("SOV", "sweep")
    assert (front.control[6].controller, front.control[6].source) == ("SOV", "live")
    assert [c.state for c in front.since_seed(front.changes_since(0))] == [6]


def test_a_reload_to_before_the_save_with_no_sweep_lays_every_later_flip(log):
    reader = LiveFrontReader(log, "GER")
    reader.seed({5: "GER", 6: "GER"}, {5: "GER", 6: "GER"}, "1941.5.1.1")
    write(log, [_ticked("1941.05.20"), _ticked("1941.04.10"), ctl("1941.04.11", 6, "SOV", "GER")])
    front = reader.poll()
    assert front.seed_stale and front.control[6].controller == "SOV"
    assert front.control[5].source == "save"                # no sweep: the save is all there is
    # Once the log passes the save's stamp, the save is taken as this timeline's again.
    write(log, [_ticked("1941.05.02")])
    front = reader.poll()
    assert not front.seed_stale and front.control[6].source == "save"


def test_a_reload_that_stays_after_the_save_keeps_the_save(log):
    reader = LiveFrontReader(log, "GER")
    reader.seed({5: "GER"}, {5: "GER"}, "1941.5.1.1")
    write(log, [_ticked("1941.05.20"), _ticked("1941.05.10"), ctl("1941.05.11", 5, "SOV", "GER")])
    front = reader.poll()
    assert reader.reloads == 1 and not front.seed_stale
    assert front.control[5].controller == "SOV"


def test_reseed_replays_newer_changes_and_keeps_history(log):
    write(log, [ctl("1941.05.02", 1, "GER", "SOV"), ctl("1941.05.07", 2, "GER", "SOV")])
    reader = LiveFrontReader(log, "GER")
    reader.seed(SEED_CTL, SEED_OWN, "1941-05-01")
    first = reader.poll()
    assert first.control[1].controller == "GER" and first.control[2].controller == "GER"
    reader.seed({1: "SOV", 2: "SOV", 3: "GER", 4: "ITA"}, {1: "SOV", 2: "SOV", 3: "GER", 4: "ITA"},
                "1941-05-05")
    again = reader.snapshot()
    assert again.seq > first.seq
    assert again.control[1].source == "save" and again.control[1].controller == "SOV"
    assert again.control[2].source == "live" and again.control[2].controller == "GER"
    assert again.control[4].controller == "ITA"
    assert len(again.changes_since(0)) == 2


def test_complete_sweep_replaces_the_map_and_later_changes_apply(log):
    write(log, sweep("1941.05.03", [(1, "SOV", "GER"), (2, "SOV", "SOV"), (3, "GER", "GER")])
          + [ctl("1941.05.03", 2, "GER", "SOV", hour=13)])
    reader = LiveFrontReader(log, "GER")
    reader.seed({1: "SOV", 2: "SOV", 3: "GER", 9: "ENG"}, {9: "ENG"}, "1941-05-01")
    front = reader.poll()
    assert front.sweep_date == "1941-05-03"
    assert set(front.control) == {1, 2, 3}                    # the sweep is the whole map
    assert (front.control[1].controller, front.control[1].owner, front.control[1].source,
            front.control[1].since) == ("GER", "SOV", "sweep", "1941-05-03")
    assert (front.control[2].controller, front.control[2].source) == ("GER", "live")


def test_sweep_older_than_the_seed_loses(log):
    write(log, sweep("1941.04.20", [(1, "SOV", "GER")]))
    reader = LiveFrontReader(log, "GER")
    reader.seed(SEED_CTL, SEED_OWN, "1941-05-01")
    front = reader.poll()
    assert front.control[1].source == "save" and front.control[1].controller == "SOV"
    assert set(front.control) == {1, 2, 3}


def test_partial_sweep_is_ignored(log):
    write(log, sweep("1941.05.03", [(1, "SOV", "GER"), (2, "SOV", "GER")], n=3))
    write(log, [f"{stamp('1941.05.04')}LLMB|v5|ownbegin|n=0",
                f"{stamp('1941.05.04')}LLMB|v5|own|state=1|owner=SOV|ctl=[THIS.Controller.GetTag]",
                f"{stamp('1941.05.04')}LLMB|v5|ownend|n=1"])
    write(log, [f"{stamp('1941.05.05')}LLMB|v5|own|state=1|owner=SOV|ctl=ITA",     # no ownbegin
                f"{stamp('1941.05.05')}LLMB|v5|ownend|n=1"])
    reader = LiveFrontReader(log, "GER")
    reader.seed(SEED_CTL, SEED_OWN, "1941-05-01")
    front = reader.poll()
    assert front.sweep_date is None
    assert front.control[1].controller == "SOV" and front.control[1].source == "save"


def test_reload_trims_changes_and_seq_keeps_rising(log):
    write(log, [f"{stamp('1941.05.05')}LLMB|v5|army|tag=GER|divisions=500|delegated=0",
                ctl("1941.05.06", 1, "GER", "SOV"), ctl("1941.05.08", 2, "GER", "SOV"),
                f"{stamp('1941.05.10')}LLMB|v5|army|tag=GER|divisions=510|delegated=0"])
    reader = LiveFrontReader(log, "GER")
    reader.seed(SEED_CTL, SEED_OWN, "1941-05-01")
    before = reader.poll()
    assert before.control[2].controller == "GER" and before.date == "1941-05-10"
    # The player loads a save from 05-07: the log goes back in time.
    write(log, [f"{stamp('1941.05.07')}LLMB|v5|army|tag=GER|divisions=505|delegated=0",
                ctl("1941.05.07", 3, "SOV", "GER", hour=13)])
    after = reader.poll()
    assert reader.reloads == 1
    assert after.seq > before.seq
    assert after.date == "1941-05-07"
    assert after.control[1].controller == "GER"                # 05-06: before the reload, kept
    assert after.control[2].controller == "SOV"                # 05-08: the abandoned timeline
    assert after.control[3].controller == "SOV"
    seqs = [ch.seq for ch in after.changes_since(0)]
    assert [ch.state for ch in after.changes_since(0)] == [1, 3]
    assert seqs == sorted(seqs) and seqs[-1] > max(ch.seq for ch in before.changes_since(0))


def test_changes_since_cursor_and_cap(log):
    write(log, [ctl("1941.05.02", s, "GER", "SOV") for s in range(1, 6001)])
    reader = LiveFrontReader(log, "GER")
    front = reader.poll()
    everything = front.changes_since(0)
    assert len(everything) == 5000 and everything[-1].state == 6000     # the newest 5,000
    assert everything == sorted(everything, key=lambda ch: ch.seq)
    cursor = front.seq
    assert front.changes_since(cursor) == []
    write(log, [ctl("1941.05.03", 7, "ITA", "GER")])
    newer = reader.poll().changes_since(cursor)
    assert [(ch.state, ch.to, ch.frm, ch.date) for ch in newer] == [(7, "ITA", "GER", "1941-05-03")]
    assert isinstance(newer[0], ControlChange) and newer[0].seq > cursor


def test_history_is_bounded(log):
    write(log, [ctl("1941.05.02", s % 1000, "GER", "SOV") for s in range(MAX_CHANGES + 50)])
    front = LiveFrontReader(log, "GER").poll()
    history = front.changes_since(-1)
    assert len(front._history) == MAX_CHANGES and len(history) == 5000


def test_partial_last_line_waits(log):
    write(log, [ctl("1941.05.02", 1, "GER", "SOV")])
    write(log, ["[22:03:31][1941.05.02.12]: LLMB|v5|ctl|state=2|to=GER|from=SOV|owner=S"], end="")
    reader = LiveFrontReader(log, "GER")
    front = reader.poll()
    assert [ch.state for ch in front.changes_since(0)] == [1]
    write(log, ["OV"])
    front = reader.poll()
    assert [(ch.state, ch.owner) for ch in front.changes_since(0)] == [(1, "SOV"), (2, "SOV")]


def test_snapshot_does_no_io_and_poll_is_thread_safe(log):
    reader = LiveFrontReader(log, "GER")
    first = reader.poll()
    write(log, [ctl("1941.05.02", 1, "GER", "SOV")])
    assert reader.snapshot() is first
    errors: list[BaseException] = []

    def hammer():
        try:
            for _ in range(20):
                reader.poll()
        except BaseException as exc:   # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=hammer) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and len(reader.snapshot().changes_since(0)) == 1


def test_new_log_file_starts_over_but_keeps_the_save(log):
    write(log, [ctl("1941.05.02", 1, "GER", "SOV")])
    reader = LiveFrontReader(log, "GER")
    reader.seed(SEED_CTL, SEED_OWN, "1941-05-01")
    before = reader.poll()
    log.write_text("[10:00:00][1936.01.01.12]: [game.cpp:1] A new session\n", encoding="utf-8")
    after = reader.poll()
    assert after.seq > before.seq and after.changes_since(0) == []
    assert after.control[1].source == "save"


def test_missing_log_is_an_empty_picture(tmp_path):
    front = LiveFrontReader(tmp_path / "nope.log", "GER").poll()
    assert front.numbers is None and front.date is None and dict(front.control) == {}


# --- the real log --------------------------------------------------------------------------------

@pytest.mark.skipif(not REAL_LOG.exists(),
                    reason="set HOI4_REAL_LOG to a copy of a real game.log to time the reader on it")
@pytest.mark.parametrize("tag", ["SOV", "GER"])
def test_real_log_first_poll_under_2s(tag):
    import hoi4_harness.baked  # noqa: F401 - imported by the harness already; not part of a poll

    reader = LiveFrontReader(REAL_LOG, tag)
    started = time.perf_counter()
    front = reader.poll()
    first = time.perf_counter() - started
    started = time.perf_counter()
    reader.poll()
    again = time.perf_counter() - started
    assert front.numbers is not None and front.numbers.tag == tag
    assert first < 2.0, f"first poll took {first:.2f} s"
    assert again < 0.05, f"a poll with nothing new took {again * 1000:.0f} ms"
