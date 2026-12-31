"""#1264: a live install computes its country's own files before it asks for the mod's install lock.

Every LLM country's helper installs into the one mod, one at a time, and all of that install used to
be computed while the lock was held: the helpers of a start waited for each other in a row. Now a
helper computes its op files, its MIO and project files and the steer files first, into the disk
cache, and the install under the lock, which is the code it was, finds them there.

The countries here are the three of the fixture game, each in its own process as in a session, with
the cache of one session between them. A file per step lets the test decide who takes the lock
next, so no test here depends on how fast a process is."""
from __future__ import annotations

import itertools
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, gencache, mb_ops, production, steer_patch

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
GAME = HERE / "fixtures" / "modctx" / "game"
FIXTURE_MOD = HERE / "fixtures" / "surface_mod"
TAGS = ("SWE", "GER", "FIN")
#: What a live install computes from the country's own inputs (the kinds of the disk cache).
OWN = {"mb_dispatch", "mio_live", "project_files", "steer_files"}
WAIT_S = 600.0

# One helper's start, as cli._baked_chat runs it: the playset index, the plan compiled and
# installed, then the live install. It stops at three files of the gate folder: after its plan is
# in the mod (planned_<TAG>, goes on at live_<TAG>), after the compute ahead of the lock
# (computed_<TAG>, goes on at go_<TAG>), and it says when it holds the lock (locked_<TAG>).
HELPER = r'''
import json, os, sys, time
from pathlib import Path
from types import SimpleNamespace
from hoi4_harness import baked, gencache, mb_ops
from hoi4_harness.adapters.console import ConsoleChannel, ConsoleConfig
from hoi4_harness.identifiers import IdentifierIndex, Playset

game, surface, mod, gate = (Path(a) for a in sys.argv[1:5])
tag, peers = sys.argv[5], sys.argv[6].split(",")


def step(done: str, go: str) -> None:
    (gate / f"{done}_{tag}").write_text("x", encoding="utf-8")
    end = time.monotonic() + 600
    while not (gate / f"{go}_{tag}").exists():
        if time.monotonic() > end:
            sys.exit(f"{tag}: {go} never came")
        time.sleep(0.02)


if os.environ.get("LA_BREAK") == "1":
    def broken(*args, **kwargs):
        raise RuntimeError("a compute that fails")
    mb_ops.dispatch_ahead = broken
index = IdentifierIndex.build(Playset.from_paths(game, [surface]))
driver = SimpleNamespace(dry_run=True, _sleep=lambda s: None)
channel = ConsoleChannel(driver, ConsoleConfig(country=tag), index=index, sleep=lambda s: None)
baked.use_channel(tag, channel)
plan = {"rules": [{"id": "r", "do": [
    {"name": "production_target", "arguments": {"equipment": "infantry_equipment_1",
                                                 "factories": 5}}]}]}
baked.install(baked.compile_plan(plan, tag, channel), mod, tag)
step("planned", "live")
seen = {"told": []}


def told(what: str) -> None:
    seen["told"].append(what)
    seen[what] = gencache.stats().get("missed", {})
    if what == "computed":
        step("computed", "go")
    else:
        (gate / f"{what}_{tag}").write_text("x", encoding="utf-8")


baked.install_live_for(mod, tag, channel, plan=plan, person=None,
                       first=[p for p in peers if p != tag], peers=peers, told=told)
seen["end"] = gencache.stats().get("missed", {})
print(json.dumps(seen))
'''


def _unmarked(data: bytes) -> bytes:
    # the console channel draws a click marker at random for each compile (test_823)
    return re.sub(rb"LLMB\|v5\|click\|[a-z][0-9a-f]{10}\b", b"LLMB|v5|click|*", data)


def _tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): _unmarked(p.read_bytes())
            for p in sorted(root.rglob("*")) if p.is_file() and not p.name.startswith(".llmb_")}


def _all_files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and p.name != ".llmb_install.lock"}


class Helpers:
    """The helpers of one session: a process for each country, one mod, one cache."""

    def __init__(self, base: Path, tags=TAGS, *, ahead: bool = True, broken: bool = False,
                 held: bool = True):
        self.mod, self.gate = base / "mod", base / "gate"
        self.mod.mkdir(parents=True)
        self.gate.mkdir()
        script = base / "helper.py"
        script.write_text(HELPER, encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC")}
        env.update(PYTHONPATH=str(SRC), LA_BREAK="1" if broken else "0")
        env[baked.LIVE_AHEAD_ENV] = "1" if ahead else "0"
        env.pop(gencache.ENV_OFF, None)
        env[gencache.ENV_DIR] = str(base / "cache")
        if not held:
            for tag in tags:
                self.let(tag, "live", "go")
        self.procs = {tag: subprocess.Popen(
            [sys.executable, str(script), str(GAME), str(FIXTURE_MOD), str(self.mod), str(self.gate),
             tag, ",".join(tags)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
            for tag in tags}

    def let(self, tag: str, *steps: str) -> None:
        for step in steps:
            (self.gate / f"{step}_{tag}").write_text("x", encoding="utf-8")

    def reached(self, step: str, tag: str) -> bool:
        return (self.gate / f"{step}_{tag}").exists()

    def wait(self, step: str, *tags: str) -> None:
        end = time.monotonic() + WAIT_S
        while not all(self.reached(step, tag) for tag in tags):
            for tag in tags:
                proc = self.procs[tag]
                if proc.poll() is not None and not self.reached(step, tag):
                    raise AssertionError(f"{tag} ended before {step}: {proc.stderr.read()[-3000:]}")
            assert time.monotonic() < end, f"{tags} never reached {step}"
            time.sleep(0.02)

    def end(self, tag: str) -> dict:
        out, err = self.procs[tag].communicate(timeout=WAIT_S)
        assert self.procs[tag].returncode == 0, err[-3000:]
        return json.loads(out.strip().splitlines()[-1])

    def stop(self) -> None:
        for proc in self.procs.values():
            if proc.poll() is None:
                proc.kill()
            proc.communicate()


def _session(base: Path, order, *, ahead: bool = True, broken: bool = False) -> tuple[dict, dict]:
    """Three helpers whose live installs take the lock in ``order``, each after all three have
    computed what they compute before it: ``(the mod's files, what each helper saw)``."""
    helpers = Helpers(base, ahead=ahead, broken=broken)
    try:
        for tag in TAGS:
            helpers.let(tag, "live")
        helpers.wait("computed", *TAGS)
        seen = {}
        for tag in order:
            helpers.let(tag, "go")
            seen[tag] = helpers.end(tag)
        return _tree(helpers.mod), seen
    finally:
        helpers.stop()


def _under_lock(seen: dict) -> dict:
    """The kinds one helper computed between taking the install lock and its end."""
    return {kind: n - seen["locked"].get(kind, 0) for kind, n in seen["end"].items()
            if n != seen["locked"].get(kind, 0)}


@pytest.fixture(scope="module")
def sessions(tmp_path_factory):
    done: dict = {}

    def get(order=TAGS, *, ahead: bool = True, broken: bool = False):
        key = (tuple(order), ahead, broken)
        if key not in done:
            done[key] = _session(tmp_path_factory.mktemp("session"), order, ahead=ahead, broken=broken)
        return done[key]

    return get


@pytest.fixture(scope="module")
def channel():
    return baked.offline_channel(GAME, "SWE", [FIXTURE_MOD])


# --- what the lock is held for -------------------------------------------------------------------


def test_1264_what_was_computed_ahead_is_not_computed_again_under_the_lock(sessions):
    _files, before = sessions(ahead=False)
    for tag in TAGS:
        # the install without it: all of the country's own files are computed while the others wait
        assert OWN <= set(_under_lock(before[tag])), tag
        assert before[tag]["told"] == ["computed", "locked"]
        assert not OWN & set(before[tag]["computed"])
    _files, seen = sessions()
    first, middle, last = TAGS
    for tag in TAGS:
        assert OWN <= set(seen[tag]["computed"]), tag         # computed before the lock was asked for
        assert seen[tag]["told"] == ["computed", "locked"]
    assert _under_lock(seen[first]) == {} and _under_lock(seen[last]) == {}
    # A country that installs between the first and the last finds the op files and its own files,
    # but not the steer files: those are for the set of countries in the mod, and it computed them
    # for itself alone and for all three, not for the two that are in the mod when its turn comes.
    assert _under_lock(seen[middle]) == {"steer_files": 1}


def test_1264_the_compute_does_not_wait_for_the_install_lock_and_writes_nothing(tmp_path):
    helpers = Helpers(tmp_path, ("SWE",))
    try:
        helpers.wait("planned", "SWE")
        with baked.install_lock(helpers.mod):               # another country's install, say
            before = _all_files(helpers.mod)
            helpers.let("SWE", "live", "go")
            helpers.wait("computed", "SWE")                 # reached while the lock is held
            assert _all_files(helpers.mod) == before
            assert not helpers.reached("locked", "SWE")
        seen = helpers.end("SWE")
    finally:
        helpers.stop()
    assert OWN <= set(seen["computed"]) and _under_lock(seen) == {}
    assert helpers.reached("locked", "SWE") and len(_all_files(helpers.mod)) > len(before)


# --- the same files ------------------------------------------------------------------------------


def test_1264_the_files_are_those_of_an_install_without_it_whichever_country_finishes_first(sessions):
    reference, _seen = sessions(ahead=False)
    assert len(reference) > 60
    turned, _seen = sessions(tuple(reversed(TAGS)), ahead=False)
    assert turned == reference              # without it the order of the installs changed no file
    for order in itertools.permutations(TAGS):
        files, _seen = sessions(order)
        assert files.keys() == reference.keys(), order
        assert sorted(rel for rel in files if files[rel] != reference[rel]) == [], order


def test_1264_helpers_that_race_for_the_lock_write_those_files_too(tmp_path, sessions):
    reference, _seen = sessions(ahead=False)
    helpers = Helpers(tmp_path, held=False)
    try:
        seen = {tag: helpers.end(tag) for tag in TAGS}
    finally:
        helpers.stop()
    files = _tree(helpers.mod)
    assert files.keys() == reference.keys()
    assert sorted(rel for rel in files if files[rel] != reference[rel]) == []
    assert all(seen[tag]["told"] == ["computed", "locked"] for tag in TAGS)


def test_1264_a_compute_that_fails_leaves_the_install_what_it_was(sessions):
    reference, _seen = sessions(ahead=False)
    files, seen = sessions(broken=True)
    assert files == reference
    for tag in TAGS:
        # the op files were not computed ahead, so the install computed them as it always did
        assert "mb_dispatch" not in seen[tag]["computed"] and "mb_dispatch" in _under_lock(seen[tag])


# --- off, and the process as it was found --------------------------------------------------------


def _never(*args, **kwargs):
    raise AssertionError("asked to compute ahead")


def test_1264_switched_off_nothing_is_computed_ahead(tmp_path, channel, monkeypatch):
    monkeypatch.setattr(mb_ops, "bound_as_install", _never)
    monkeypatch.setattr(steer_patch, "generate_files", _never)
    monkeypatch.setenv(baked.LIVE_AHEAD_ENV, "0")
    assert baked.live_ahead(tmp_path, "SWE", channel) == []
    monkeypatch.delenv(baked.LIVE_AHEAD_ENV)
    monkeypatch.setenv(gencache.ENV_OFF, "0")           # nothing could be kept for the install
    assert baked.live_ahead(tmp_path, "SWE", channel) == []
    monkeypatch.delenv(gencache.ENV_OFF)
    bare = SimpleNamespace(index=SimpleNamespace(playset=None))     # a playset without a key
    assert baked.live_ahead(tmp_path, "SWE", bare) == []
    assert list(tmp_path.iterdir()) == []


def _holders() -> dict:
    """Everything a live install binds in this process."""
    return {**vars(mb_ops._Bound()), "steer": steer_patch._BOUND.get("installed")}


@pytest.fixture
def another_game(monkeypatch):
    """The process as a session of another game left it: every holder a live install binds holds
    something that is not this playset's, so a holder that is not put back shows."""
    from hoi4_harness import air_navy, diplo_live, faction_detail, modgen, playset_text, politics_live

    elsewhere = Path("another") / "mod"
    monkeypatch.setattr(playset_text, "_current", playset_text.Fitter(SimpleNamespace(name="another")))
    monkeypatch.setattr(diplo_live, "LIVE_OPS", list(diplo_live.LIVE_OPS))
    monkeypatch.setitem(steer_patch._BOUND, "installed", str(elsewhere))
    monkeypatch.setattr(production, "LIVE_TAGS", set())
    cells = [(modgen._SLOT_TABLE, ("AAA", "BBB")), (modgen._PLAYSET_TAGS, frozenset({"AAA", "BBB"})),
             (diplo_live._BOUND, diplo_live.base_table()),
             (air_navy._LIVE_INDEX, SimpleNamespace(name="another index")),
             (faction_detail._INSTALLED, elsewhere), (politics_live._INSTALLED, elsewhere)]
    were = [cell[0] for cell, _value in cells]
    for cell, value in cells:
        cell[0] = value
    yield
    for (cell, _value), was in zip(cells, were):
        cell[0] = was


def test_1264_the_process_is_left_as_it_was_found(tmp_path, channel, another_game):
    from hoi4_harness import diplo_live, faction_detail, modgen

    mod, empty = tmp_path / "mod", tmp_path / "empty"
    (mod / faction_detail.EFFECTS_FILE).parent.mkdir(parents=True)
    (mod / faction_detail.EFFECTS_FILE).write_text("", encoding="utf-8")     # as a session's mod has
    empty.mkdir()
    before = _holders()
    with mb_ops.bound_as_install(mod, channel.index, steer=True):
        inside = _holders()
        # bound as the install binds it: this playset's prices, tables and index, this mod
        assert inside["prices"].playset is channel.index.playset
        assert inside["regions"] is channel.index
        assert inside["slots"] == modgen.slot_tags(channel.index.tags) != before["slots"]
        assert inside["targets"] == frozenset(modgen.target_tags(channel.index.tags))
        assert inside["diplo"] == diplo_live.table_for(channel.index)
        assert inside["diplo_ops"] is not before["diplo_ops"]
        assert inside["faction"] == inside["politics"] == mod
        assert inside["steer"] == str(mod)
    after = _holders()
    assert after == before
    assert after["prices"] is before["prices"] and after["diplo_ops"] is before["diplo_ops"]
    with pytest.raises(RuntimeError), mb_ops.bound_as_install(mod, channel.index, steer=True):
        raise RuntimeError("the compute failed")
    assert _holders() == before
    # without the steer switch it is left as it was, on or off
    with mb_ops.bound_as_install(mod, channel.index):
        assert steer_patch._BOUND.get("installed") == before["steer"]
    del steer_patch._BOUND["installed"]
    with mb_ops.bound_as_install(mod, channel.index, steer=True):
        assert steer_patch.bound()
    assert not steer_patch.bound()
    steer_patch._BOUND["installed"] = before["steer"]
    # the whole compute, as install_live_for runs it: the same holders after it, nothing in the mod
    assert baked.live_ahead(empty, "SWE", channel, peers=TAGS) == ["ops", "files", "steer"]
    assert _holders() == before and list(empty.iterdir()) == []
    assert production.LIVE_TAGS == set()


def test_1264_binding_without_writing_writes_no_file(tmp_path, channel, another_game):
    assert mb_ops._bind_live(tmp_path / "bound", channel.index, write=False) == []
    assert not (tmp_path / "bound").exists()
    bound = _holders()
    # the install's own bind writes its tables, and binds the same
    written = mb_ops._bind_live(tmp_path / "written", channel.index, write=True)
    assert written and all(path.is_file() for path in written)
    assert len([p for p in (tmp_path / "written").rglob("*") if p.is_file()]) > len(written)
    same = _holders()
    for name in ("prices", "slots", "targets", "diplo", "regions"):
        assert same[name] == bound[name], name


def test_1264_a_caller_whose_stopwatch_fails_does_not_stop_the_install():
    def told(what: str) -> None:
        raise RuntimeError(what)

    baked._told(told, "computed")
    baked._told(None, "locked")
