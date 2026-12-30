"""#1093: a play-ai start read the game's files in the planning threads, after the model had
answered, and again in each country's helper, with nothing printed for minutes.

Now each country's start is read ahead in its own process while its model plans
(start_warmup.py), a process finds what another wrote to the cache, the steer copies are kept
by file, and the waits say what they wait for. The start's outputs are what they were.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, gencache, play_session, start_warmup, startup_clock, steer_patch
from hoi4_harness.identifiers import IdentifierIndex, Playset

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
GAME = HERE / "fixtures" / "modctx" / "game"
FIXTURE_MOD = HERE / "fixtures" / "surface_mod"


@pytest.fixture
def own_cache(tmp_path, monkeypatch):
    folder = tmp_path / "gencache"
    monkeypatch.setenv(gencache.ENV_DIR, str(folder))
    monkeypatch.delenv(gencache.ENV_OFF, raising=False)
    return folder


@pytest.fixture(autouse=True)
def a_roomy_pc(monkeypatch):
    """How many warm-ups a session starts goes by this machine's free memory and cores
    (start_warmup.process_limit). Here the machine is a big one, whatever runs these tests;
    the tests of the limit say what they have."""
    monkeypatch.setattr(start_warmup, "free_mb", lambda: 64000)
    monkeypatch.setattr(start_warmup, "cores", lambda: 16)
    monkeypatch.delenv(start_warmup.MAX_ENV, raising=False)


def _env(cache: Path | None) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC")}
    env["PYTHONPATH"] = str(SRC)
    if cache is None:
        env[gencache.ENV_OFF] = "0"
    else:
        env.pop(gencache.ENV_OFF, None)
        env[gencache.ENV_DIR] = str(cache)
    return env


# --- a process finds what another wrote ----------------------------------------------------------

OTHER = r'''
import sys
from pathlib import Path
from hoi4_harness import gencache
path = Path(sys.argv[1])
print(gencache.of_file("kind1093", path, lambda: "from the other process: " + path.read_text()))
gencache.flush()
'''


def test_1093_a_process_finds_what_another_process_wrote_to_the_bundle_since(tmp_path, own_cache):
    first, second = tmp_path / "first.txt", tmp_path / "second.txt"
    first.write_text("one", encoding="utf-8")
    second.write_text("two", encoding="utf-8")
    computed: list[str] = []

    def mine(path):
        computed.append(path.name)
        return "mine: " + path.read_text()

    # this process reads the bundle (empty, then with its own entry in it)
    assert gencache.of_file("kind1093", first, lambda: mine(first)) == "mine: one"
    gencache.flush()
    # another process reads the second file and writes it to the bundle
    done = subprocess.run([sys.executable, "-c", OTHER, str(second)], capture_output=True,
                          text=True, env=_env(own_cache), timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    # this process, which had loaded the bundle before, finds the entry and computes nothing
    assert gencache.of_file("kind1093", second, lambda: mine(second)) == "from the other process: two"
    assert computed == ["first.txt"]
    # and keeps its own
    assert gencache.of_file("kind1093", first, lambda: mine(first)) == "mine: one"
    assert computed == ["first.txt"]


def test_1093_an_unchanged_bundle_is_not_read_again_on_a_miss(tmp_path, own_cache, monkeypatch):
    files = [tmp_path / f"f{n}.txt" for n in range(5)]
    for path in files:
        path.write_text(path.name, encoding="utf-8")
    gencache.of_file("kind1093b", files[0], lambda: 0)
    gencache.flush()
    loads: list[str] = []
    real = gencache._load

    def counting(path):
        loads.append(Path(path).name)
        return real(path)

    monkeypatch.setattr(gencache, "_load", counting)
    for n, path in enumerate(files[1:], 1):                 # four misses, nobody else wrote
        assert gencache.of_file("kind1093b", path, lambda n=n: n) == n
    assert [name for name in loads if name.startswith("kind1093b")] == []


# --- the steer copies are kept by file --------------------------------------------------------------


def _index():
    return IdentifierIndex.build(Playset.from_paths(GAME, [FIXTURE_MOD]))


def test_1093_a_steer_copy_is_patched_once_for_any_set_of_countries(own_cache, monkeypatch):
    patched: list[tuple] = []
    real = steer_patch.patch_text

    def counting(kind, text, rows=None):
        patched.append((kind, len(text)))
        return real(kind, text, rows)

    monkeypatch.setattr(steer_patch, "patch_text", counting)
    index = _index()
    one = steer_patch._generate_files(index, ["SWE"])
    assert len(one) > 2 and patched
    first = list(patched)
    # another country in the set: the files of the first are not patched again
    both = steer_patch._generate_files(index, ["FIN", "SWE"])
    assert {rel: text for rel, text in both.items() if rel in one} == one
    again = [p for p in patched[len(first):] if p in first]
    assert again == []
    # the other order, in what a new process holds: nothing is patched at all
    gencache.flush()
    gencache._BUNDLES.clear()
    patched.clear()
    assert steer_patch._generate_files(_index(), ["SWE", "FIN"]) == both
    assert patched == []


def test_1093_the_kept_steer_copies_are_the_uncached_ones(own_cache, monkeypatch):
    index = _index()
    kept = steer_patch._generate_files(index, ["SWE", "FIN"])
    warm = steer_patch._generate_files(index, ["SWE", "FIN"])
    monkeypatch.setenv(gencache.ENV_OFF, "0")
    assert steer_patch._generate_files(_index(), ["SWE", "FIN"]) == kept == warm


def test_1093_a_changed_file_gets_a_new_steer_copy(own_cache, tmp_path, monkeypatch):
    import shutil

    mod = tmp_path / "mod"
    shutil.copytree(FIXTURE_MOD, mod)
    index = IdentifierIndex.build(Playset.from_paths(GAME, [mod]))
    before = steer_patch._generate_files(index, ["SWE"])
    target = next(p for rel in sorted(before) for p in [mod / rel]
                  if p.is_file() and rel != steer_patch.DISPATCH_FILE)    # a copy of a mod file
    text = target.read_text(encoding="utf-8")
    target.write_text(text + "\n# a comment added by the test\n", encoding="utf-8")
    after = steer_patch._generate_files(IdentifierIndex.build(Playset.from_paths(GAME, [mod])), ["SWE"])
    rel = target.relative_to(mod).as_posix()
    assert "# a comment added by the test" in after[rel]
    assert "# a comment added by the test" not in before[rel]


def test_1093_the_copies_of_a_kind_come_from_one_listing_of_its_folders(own_cache, monkeypatch):
    index = _index()
    steer_patch.build(index)                      # the catalog's own listing is not the one meant
    tags = ["FIN", "SWE"]
    wanted = sorted({(i.kind, i.file) for tag in tags for i in steer_patch.tag_rows(index, tag)})
    kinds = [kind for kind, _rel in wanted]
    assert kinds.count("focus") == 2              # a kind with a file for each of the two
    listed: list[str] = []
    real = steer_patch.source_files

    def counting(index, kind):
        listed.append(kind)
        return real(index, kind)

    monkeypatch.setattr(steer_patch, "source_files", counting)
    with_one_listing = steer_patch._generate_files(index, tags)
    assert sorted(listed) == sorted(set(kinds))   # was: once for every file of the kind
    monkeypatch.setattr(steer_patch, "source_files", real)
    monkeypatch.setenv(gencache.ENV_OFF, "0")
    assert steer_patch._generate_files(_index(), tags) == with_one_listing


# --- the warm-up reads what the start asks for ---------------------------------------------------------

# One responder start, as cmd_baked runs it (test_823's): the index, a plan compiled and
# installed, then the live install; the kinds it had to compute are printed.
START = r'''
import json, sys
from pathlib import Path
from types import SimpleNamespace
from hoi4_harness import baked, gencache
from hoi4_harness.adapters.console import ConsoleChannel, ConsoleConfig
from hoi4_harness.identifiers import IdentifierIndex, Playset

game, surface, mod = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
index = IdentifierIndex.build(Playset.from_paths(game, [surface]))
driver = SimpleNamespace(dry_run=True, _sleep=lambda s: None)
channel = ConsoleChannel(driver, ConsoleConfig(country="SWE"), index=index, sleep=lambda s: None)
baked.use_channel("SWE", channel)
plan = {"rules": [{"id": "r", "do": [
    {"name": "answer_events", "arguments": {"events": {"swe.1": 1}}},
    {"name": "production_target", "arguments": {"equipment": "infantry_equipment_1",
                                                 "factories": 5}}]}]}
compiled = baked.compile_plan(plan, "SWE", channel)
baked.install(compiled, mod, "SWE")
baked.install_live_for(mod, "SWE", channel, plan=plan, person="FIN", first=["FIN"])
print(json.dumps(gencache.stats()))
'''

#: What a start still computes after a warm-up: only what depends on the plan it was given (its
#: op dispatch, which holds the plan's rule table, and the one event file its plan answers).
PLAN_KINDS = {"mb_dispatch", "event_compose"}


def _start(tmp_path: Path, mod: Path, cache: Path | None) -> dict:
    script = tmp_path / "start.py"
    script.write_text(START, encoding="utf-8")
    mod.mkdir(parents=True, exist_ok=True)
    done = subprocess.run([sys.executable, str(script), str(GAME), str(FIXTURE_MOD), str(mod)],
                          capture_output=True, text=True, env=_env(cache), timeout=600)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def _warm(tmp_path: Path, tag: str, cache: Path, *more: str) -> dict:
    stage_file = tmp_path / f"warm-{tag}.json"
    argv = start_warmup.command(sys.executable, tag, game_dir=GAME, mod_folders=[FIXTURE_MOD],
                                start="1936", stage_file=stage_file,
                                stages=start_warmup.stages_for(tag), player="FIN",
                                llm_tags=["SWE"], playset_hash="the-fixture")
    done = subprocess.run(argv + list(more), capture_output=True, text=True, env=_env(cache),
                          timeout=600)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(stage_file.read_text(encoding="utf-8"))


def _unmarked(data: bytes) -> bytes:
    return re.sub(rb"LLMB\|v5\|click\|[a-z][0-9a-f]{10}\b", b"LLMB|v5|click|*", data)


def _tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): _unmarked(p.read_bytes())
            for p in sorted(root.rglob("*")) if p.is_file() and not p.name.startswith(".llmb_")}


def test_1093_after_a_warm_up_the_start_computes_only_what_its_plan_decides(tmp_path):
    cache = tmp_path / "cache"
    cold = _start(tmp_path, tmp_path / "unwarmed", tmp_path / "other-cache")
    assert set(cold["missed"]) > PLAN_KINDS                # an unwarmed start computes much more
    shared = _warm(tmp_path, start_warmup.SHARED, cache)
    country = _warm(tmp_path, "SWE", cache)
    # one process reads what is the same for every country: the event files and the steer copies
    assert shared["done"] == ["index", "events", "steer"] and shared["error"] is None
    assert country["done"] == ["index", "texts", "compile", "live"] and country["error"] is None
    assert country["ended"] is not None and country["now"] is None
    warmed = _start(tmp_path, tmp_path / "warmed", cache)
    assert set(warmed.get("missed", {})) <= PLAN_KINDS, warmed.get("missed")
    assert warmed["misses"] < cold["misses"] / 2
    # and it writes the mod an unwarmed start writes, and a start without any cache
    _start(tmp_path, tmp_path / "off", None)
    unwarmed, with_warmup, off = (_tree(tmp_path / d) for d in ("unwarmed", "warmed", "off"))
    assert len(off) > 20
    assert sorted(k for k in off if off[k] != with_warmup.get(k)) == []
    assert unwarmed == with_warmup


def test_1093_a_finished_warm_up_is_not_run_again_for_the_same_playset_and_code(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    monkeypatch.setenv(gencache.ENV_DIR, str(cache))
    stages = start_warmup.stages_for("SWE")
    assert not start_warmup.done_before("the-fixture", "SWE", "1936", stages)
    _warm(tmp_path, "SWE", cache)
    assert start_warmup.done_before("the-fixture", "SWE", "1936", stages)
    # fewer stages (a country that keeps its plan) are covered by the full one
    assert start_warmup.done_before("the-fixture", "SWE", "1936",
                                    start_warmup.stages_for("SWE", texts=False))
    # another playset, bookmark or country, or other code, is not
    assert not start_warmup.done_before("another-playset", "SWE", "1936", stages)
    assert not start_warmup.done_before("the-fixture", "SWE", "1939", stages)
    assert not start_warmup.done_before("the-fixture", "FIN", "1936", stages)
    monkeypatch.setitem(gencache._CODE, "v", "another code version")
    assert not start_warmup.done_before("the-fixture", "SWE", "1936", stages)
    assert not start_warmup.done_before(None, "SWE", "1936", stages)


def test_1093_a_warm_up_that_cannot_read_the_playset_says_so_and_stores_no_marker(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    monkeypatch.setenv(gencache.ENV_DIR, str(cache))
    stage_file = tmp_path / "warm.json"
    argv = start_warmup.command(sys.executable, "SWE", game_dir=tmp_path / "no-such-game",
                                start="1936", stage_file=stage_file,
                                stages=start_warmup.stages_for("SWE"), playset_hash="nothing")
    done = subprocess.run(argv, capture_output=True, text=True, env=_env(cache), timeout=300)
    state = json.loads(stage_file.read_text(encoding="utf-8"))
    assert done.returncode in (0, 1) and state["ended"] is not None
    assert state["error"] or state["done"] == list(start_warmup.stages_for("SWE"))
    if state["error"]:
        assert not start_warmup.done_before("nothing", "SWE", "1936", start_warmup.stages_for("SWE"))


def test_1093_with_the_cache_off_a_warm_up_reads_nothing(tmp_path):
    stage_file = tmp_path / "warm.json"
    argv = start_warmup.command(sys.executable, "SWE", game_dir=GAME, mod_folders=[FIXTURE_MOD],
                                start="1936", stage_file=stage_file,
                                stages=start_warmup.stages_for("SWE"), playset_hash="x")
    done = subprocess.run(argv, capture_output=True, text=True, env=_env(None), timeout=300)
    assert done.returncode == 0, done.stderr[-2000:]
    state = json.loads(stage_file.read_text(encoding="utf-8"))
    assert state["done"] == [] and state["ended"] is not None


# --- play-ai's side: the handle and the waits -----------------------------------------------------------


class Child:
    """A stand-in process."""

    def __init__(self, pid=4242, code=None):
        self.pid, self.code = pid, code

    def poll(self):
        return self.code

    def terminate(self):
        self.code = 1


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def _stage_file(path: Path, pid: int, done, now=None, since=0.0) -> None:
    path.write_text(json.dumps({"pid": pid, "tag": "FRA", "done": list(done), "now": now,
                                "since": since, "started": 0.0, "ended": None, "error": None}),
                    encoding="utf-8")


def test_1093_a_wait_ends_when_the_stage_is_done(tmp_path):
    path, child, clock = tmp_path / "warmup.json", Child(), Clock()
    handle = start_warmup.Handle("FRA", child, path, start_warmup.stages_for("FRA"))
    _stage_file(path, child.pid, ["index"], now="texts")

    def sleep(seconds):
        clock.sleep(seconds)
        if clock.now >= 3:
            _stage_file(path, child.pid, ["index", "texts"], now="compile")

    assert handle.wait("texts", sleep=sleep, clock=clock) is True
    assert 3 <= clock.now < 4


def test_1093_a_wait_does_not_outlive_the_process_or_the_cap(tmp_path):
    path, child, clock = tmp_path / "warmup.json", Child(), Clock()
    handle = start_warmup.Handle("FRA", child, path, start_warmup.stages_for("FRA"))
    _stage_file(path, child.pid, ["index"], now="texts")
    # the cap: the thread goes on and reads for itself
    assert handle.wait("texts", cap=5, sleep=clock.sleep, clock=clock) is False
    assert 5 <= clock.now < 6
    # a process that ended without the stage: at once
    child.code, clock.now = 1, 0.0
    assert handle.wait("texts", sleep=clock.sleep, clock=clock) is False
    assert clock.now == 0.0
    # a stage file left by another process (an earlier session) does not count
    child.code = None
    _stage_file(path, child.pid + 1, ["index", "texts", "compile", "live"])
    assert handle.done("texts") is False
    # a stage this warm-up was not asked for is not waited for
    short = start_warmup.Handle("FRA", child, path, start_warmup.stages_for("FRA", texts=False))
    assert short.wait("texts", sleep=clock.sleep, clock=clock) is False and clock.now == 0.0


def test_1093_after_one_wait_ran_out_nobody_waits_for_that_warm_up_again(tmp_path):
    path, child, clock = tmp_path / "warmup.json", Child(), Clock()
    handle = start_warmup.Handle("FRA", child, path, start_warmup.stages_for("FRA"))
    _stage_file(path, child.pid, ["index"], now="texts")
    assert handle.given_up is False
    assert handle.wait("texts", cap=5, sleep=clock.sleep, clock=clock) is False
    assert handle.given_up is True and 5 <= clock.now < 6
    # the next stage of the same slow process: not one more cap, the thread reads for itself
    clock.now = 0.0
    assert handle.wait("compile", cap=5, sleep=clock.sleep, clock=clock) is False
    assert clock.now == 0.0
    # what it did finish meanwhile still counts (its results are in the cache)
    _stage_file(path, child.pid, ["index", "texts", "compile"], now="live")
    assert handle.wait("compile", cap=5, sleep=clock.sleep, clock=clock) is True
    # the cap is minutes, not the ten it first was: a stage is 20 to 55 s on a total conversion
    assert 120 <= start_warmup.WAIT_CAP_S <= 300


def test_1093_a_running_warm_up_says_what_it_reads(tmp_path):
    path, child = tmp_path / "warmup.json", Child()
    handle = start_warmup.Handle("FRA", child, path, start_warmup.stages_for("FRA"))
    assert handle.doing() == "starting"                      # no stage file yet
    _stage_file(path, child.pid, ["index"], now="texts", since=100.0)
    assert handle.doing(now=112.0) == "reading its focus tree and situation, 12 s"
    child.code = 0
    assert handle.doing() is None


def _session(tmp_path, said, spawned, **more):
    def spawn(argv, **kw):
        child = Child(pid=5000 + len(spawned))
        spawned.append((argv, kw, child))
        return child

    game, user = tmp_path / "game", tmp_path / "user"
    game.mkdir(exist_ok=True)
    (user / "mod" / "llm_bridge").mkdir(parents=True, exist_ok=True)
    return play_session.Session("GER", ["FRA", "RUS"], game_dir=game, user_dir=user,
                                run_root=tmp_path / "runs", out=said.append, spawn=spawn,
                                running=lambda: False, launch_game=False, new=True, **more)


def test_1093_play_ai_starts_one_warm_up_per_country_and_one_shared(tmp_path, own_cache):
    said, spawned = [], []
    session = _session(tmp_path, said, spawned, warmup=True, live_channel=True, control="commander")
    session.playset_hash, session.mod_folders = "abc", [tmp_path / "a mod"]
    session.start_warmups(texts={"FRA"})
    tags = [argv[argv.index("--tag") + 1] for argv, _kw, _child in spawned]
    assert tags == ["shared", "FRA", "RUS"]
    by_tag = {argv[argv.index("--tag") + 1]: argv for argv, _kw, _child in spawned}
    for argv in by_tag.values():
        assert argv[1:3] == ["-m", "hoi4_harness.start_warmup"]
        assert argv[argv.index("--game-dir") + 1] == str(session.game_dir)
        assert argv[argv.index("--mod") + 1] == str(tmp_path / "a mod")
        assert argv[argv.index("--player") + 1] == "GER"
        assert argv[argv.index("--llm-tags") + 1] == "FRA,RUS"
        assert argv[argv.index("--control") + 1] == "commander"
        assert argv[argv.index("--playset-hash") + 1] == "abc"
    assert by_tag["shared"][by_tag["shared"].index("--stages") + 1] == "index,events,steer"
    assert by_tag["FRA"][by_tag["FRA"].index("--stages") + 1] == "index,texts,compile,live"
    # RUS keeps its plan: no model is asked, so its focus tree and situation are not read
    assert by_tag["RUS"][by_tag["RUS"].index("--stages") + 1] == "index,compile,live"
    assert set(session.warm) == {"shared", "FRA", "RUS"}
    assert all(child in session.children for _argv, _kw, child in spawned)   # finish() ends them
    assert Path(by_tag["FRA"][by_tag["FRA"].index("--stage-file") + 1]) == \
        session.dir / "fra" / start_warmup.STAGE_FILE


def test_1093_no_warm_up_when_it_is_off_or_already_done(tmp_path, own_cache, monkeypatch):
    said, spawned = [], []
    session = _session(tmp_path, said, spawned)                # not play-ai: off by default
    session.playset_hash = "abc"
    session.start_warmups()
    assert spawned == []
    monkeypatch.setenv(start_warmup.ENV, "0")                  # play-ai, switched off
    session = _session(tmp_path, said, spawned, warmup=True)
    session.playset_hash = "abc"
    session.start_warmups()
    assert spawned == []
    monkeypatch.delenv(start_warmup.ENV)
    monkeypatch.setenv(gencache.ENV_OFF, "0")                  # no cache to fill
    session = _session(tmp_path, said, spawned, warmup=True)
    session.playset_hash = "abc"
    session.start_warmups()
    assert spawned == []
    monkeypatch.delenv(gencache.ENV_OFF)
    # an earlier start of this playset and code read everything for FRA: only the rest starts
    stages = start_warmup.stages_for("FRA", live=False)
    gencache.memo(start_warmup.KIND, start_warmup.marker_key("abc", "FRA", session.start, stages),
                  lambda: {"at": 0})
    session = _session(tmp_path, said, spawned, warmup=True)
    session.playset_hash = "abc"
    session.start_warmups(texts={"FRA", "RUS"})
    assert [argv[argv.index("--tag") + 1] for argv, _kw, _c in spawned] == ["shared", "RUS"]
    assert said == []


def test_1093_no_more_warm_ups_than_this_pc_has_memory_and_cores_for(monkeypatch):
    def limit(wanted: int, free, cores: int = 16, env: str | None = None) -> int:
        monkeypatch.setattr(start_warmup, "free_mb", lambda: free)
        monkeypatch.setattr(start_warmup, "cores", lambda: cores)
        if env is None:
            monkeypatch.delenv(start_warmup.MAX_ENV, raising=False)
        else:
            monkeypatch.setenv(start_warmup.MAX_ENV, env)
        return start_warmup.process_limit(wanted)

    each, spare = start_warmup.PROCESS_MB, start_warmup.RESERVE_MB
    assert (each, spare, start_warmup.DEFAULT_MAX) == (1600, 2048, 3)
    assert limit(8, 64000) == 8                          # a big PC: one each
    assert limit(8, spare + 3 * each) == 3               # memory for three beside the reserve
    assert limit(8, spare + 3 * each - 1) == 2           # not quite three
    assert limit(8, spare + each - 1) == 0               # not even one: none is started
    assert limit(8, 500) == 0
    assert limit(8, None) == 3                           # the system does not say: a few
    assert limit(2, None) == 2
    assert limit(8, 64000, cores=4) == 3                 # a core is left for the rest
    assert limit(8, 64000, cores=2) == 1
    assert limit(8, 64000, cores=1) == 1
    assert limit(8, 500, env="5") == 5                   # the person's number stands
    assert limit(8, 64000, env="0") == 0
    assert limit(3, 64000, env="99") == 3                # never more than are wanted
    assert limit(8, spare + 2 * each, env="many") == 2   # not a number: as without it


def test_1093_free_memory_is_read_from_the_system_or_not_known():
    free = start_warmup.free_mb()
    assert free is None or (isinstance(free, int) and 0 < free < 64 * 1024 * 1024)
    assert start_warmup.cores() >= 1


def test_1093_past_the_limit_the_countries_read_their_own_and_play_ai_says_which(
        tmp_path, own_cache, monkeypatch):
    each, spare = start_warmup.PROCESS_MB, start_warmup.RESERVE_MB
    monkeypatch.setattr(start_warmup, "free_mb", lambda: spare + 2 * each)      # room for two
    said, spawned = [], []
    session = _session(tmp_path, said, spawned, warmup=True, live_channel=True)
    session.playset_hash = "abc"
    session.start_warmups(texts={"FRA", "RUS"})
    # what the countries share first, then the countries in their order
    assert [argv[argv.index("--tag") + 1] for argv, _kw, _c in spawned] == ["shared", "FRA"]
    assert set(session.warm) == {"shared", "FRA"}
    assert said == ["(This PC has memory and cores free to read the game files ahead for 2 of 3: "
                    "RUS read theirs as they start.)"]
    # RUS's planning thread waits for nothing of its own, and still for what all share
    assert session._warm_wait("RUS", "RUS", start_warmup.TEXTS) is False
    assert "shared" in session.warm

    monkeypatch.setattr(start_warmup, "free_mb", lambda: 900)                   # room for none
    said, spawned = [], []
    session = _session(tmp_path, said, spawned, warmup=True, live_channel=True)
    session.playset_hash = "abc"
    session.start_warmups(texts={"FRA", "RUS"})
    assert spawned == [] and session.warm == {}
    assert said == ["(This PC has memory and cores free to read the game files ahead for 0 of 3: "
                    "every country reads its own as it starts.)"]


def test_1093_a_warm_up_that_cannot_start_leaves_the_start_as_it_was(tmp_path, own_cache):
    said: list[str] = []

    def spawn(argv, **kw):
        raise OSError("no such interpreter")

    session = play_session.Session("GER", ["FRA"], game_dir=tmp_path, user_dir=tmp_path,
                                   run_root=tmp_path / "runs", out=said.append, spawn=spawn,
                                   running=lambda: False, launch_game=False, new=True, warmup=True)
    session.playset_hash = "abc"
    session.start_warmups(texts={"FRA"})                       # never raises
    assert session.warm == {} and any("not read ahead" in line for line in said)
    assert session._warm_wait("FRA", "FRA", start_warmup.TEXTS) is False


def _fake_planning(monkeypatch, tmp_path, said, spawned, replies, **more):
    """A session whose countries plan through the real ``plans()`` with a stand-in model."""
    channel = SimpleNamespace(config=SimpleNamespace(effect_command="eval_effect"),
                              index=SimpleNamespace(tags={"GER", "FRA", "RUS"}),
                              plan=lambda call, state: SimpleNamespace(lines=[]))
    monkeypatch.setattr(baked, "offline_channel", lambda game_dir, tag, *a: channel)
    monkeypatch.setattr(baked, "start_context", lambda *a, **k: (None, None, None))
    order: list[str] = []

    def make_plan(client, channel_, tag, player, **kw):
        order.append(f"{tag} asks")
        client.complete("system", [])                          # the model's answer
        order.append(f"{tag} answered")
        kw["before_compile"]()
        order.append(f"{tag} compiles")
        plan = {"rules": [], "summary": "s"}
        return plan, baked.compile_plan(plan, tag, channel)

    monkeypatch.setattr(baked, "make_plan", make_plan)
    from hoi4_harness.agent.llm import claude_cli

    class Client:
        def __init__(self, *a, **k):
            pass

        def complete(self, system, msgs):
            return replies()

    monkeypatch.setattr(claude_cli, "ClaudeCliClient", Client)
    session = _session(tmp_path, said, spawned, **more)
    return session, order


def test_1093_while_the_countries_plan_a_line_says_what_each_is_doing(tmp_path, monkeypatch):
    said, spawned = [], []
    release = threading.Event()

    def replies():
        release.wait(20)
        return SimpleNamespace(text="{}")

    session, _order = _fake_planning(monkeypatch, tmp_path, said, spawned, replies)
    session.progress_s = 0.2
    threading.Timer(1.0, release.set).start()
    session.plans()
    lines = [line for line in said if line.startswith("Still planning")]
    assert len(lines) >= 2                                     # one every progress_s while it waits
    assert all("FRA is waiting for its model" in line and "RUS is waiting for its model" in line
               for line in lines[:2]), lines
    assert re.search(r"Still planning \(\d+ s\): ", lines[0])
    # the countries' own lines still come, in their order, after the progress lines
    done = [line for line in said if "wrote its plan" in line]
    assert [line.split()[0] for line in done] == ["FRA", "RUS"]
    assert said.index(done[0]) > said.index(lines[-1])


def test_1093_a_planning_thread_waits_for_its_read_ahead_before_it_reads_or_compiles(
        tmp_path, monkeypatch, own_cache):
    said, spawned = [], []
    session, order = _fake_planning(monkeypatch, tmp_path, said, spawned,
                                    lambda: SimpleNamespace(text="{}"), warmup=True)
    session.playset_hash = "abc"
    session.progress_s = 0.2
    waited: list[tuple] = []
    real_wait = start_warmup.Handle.wait

    def wait(self, stage, **kw):
        waited.append((self.tag, stage))
        order.append(f"waited for {self.tag} {stage}")
        return real_wait(self, stage, cap=0.0, **kw)            # the stand-in process never ends

    monkeypatch.setattr(start_warmup.Handle, "wait", wait)
    session.plans()
    assert len(spawned) == 3
    for tag in ("FRA", "RUS"):
        mine = [step for step in order if tag in step]
        assert mine == [f"waited for {tag} texts", f"{tag} asks", f"{tag} answered",
                        f"waited for {tag} compile", f"{tag} compiles"], mine
        # and for the shared event files before its install
        assert ("shared", "events") in waited
    assert [line.split()[0] for line in said if "wrote its plan" in line] == ["FRA", "RUS"]


def test_1093_the_planning_line_names_the_read_ahead_a_thread_waits_for(tmp_path, own_cache):
    said, spawned = [], []
    session = _session(tmp_path, said, spawned, warmup=True)
    session.playset_hash = "abc"
    session.start_warmups(texts={"FRA", "RUS"})
    child = spawned[1][2]
    _stage_file(session.dir / "fra" / start_warmup.STAGE_FILE, child.pid, ["index"], now="texts",
                since=time.time() - 7)
    done = threading.Event()

    def sleep(seconds):
        done.set()
        child.code = 0                                         # the process ends: the wait is over
    session.sleep = sleep
    session._tell("RUS", "waiting for its model")
    # what a thread that waits for the read-ahead leaves for the line: the warm-up's own words
    handle = session.warm["FRA"]
    session._doing["FRA"] = (lambda: handle.doing() or "reading the playset", session.clock())
    text = session.planning_line(session.clock() - 65)
    assert re.search(r"^Still planning \(1 min 0\d s\): FRA is reading its focus tree and situation, "
                     r"\d+ s; RUS is waiting for its model \(\d+ s\)\.$", text), text
    # and the wait itself leaves exactly that, and ends with the process
    session._tell("FRA", "reading the playset")
    thread = threading.Thread(target=session._warm_wait, args=("FRA", "FRA", start_warmup.TEXTS))
    thread.start()
    thread.join(10)
    assert done.is_set() and not thread.is_alive()
    assert callable(session._doing["FRA"][0])
    assert session._doing["FRA"][0]() == "reading the playset"      # the process has ended


def test_1093_make_plan_calls_before_compile_once_between_the_answer_and_the_compile(monkeypatch):
    steps: list[str] = []
    real_compile = baked.compile_plan

    def compile_plan(plan, tag, channel, watch=()):
        steps.append("compile")
        return real_compile(plan, tag, channel, watch)

    monkeypatch.setattr(baked, "compile_plan", compile_plan)

    class Client:
        def complete(self, system, msgs):
            steps.append("answer")
            # a rule that cannot compile, so make_plan asks once more and compiles twice
            return SimpleNamespace(text=json.dumps({"rules": [{"id": "bad id!", "do": []}]}))

    channel = SimpleNamespace(config=SimpleNamespace(effect_command="eval_effect"), index=None,
                              plan=lambda call, state: SimpleNamespace(lines=[]))
    baked.make_plan(Client(), channel, "GER", "POL", instructions="Stay neutral.",
                    before_compile=lambda: steps.append("before"))
    assert steps == ["answer", "before", "compile", "answer", "compile"]
    steps.clear()
    baked.make_plan(Client(), channel, "GER", "POL", instructions="Stay neutral.")     # as before
    assert steps == ["answer", "compile", "answer", "compile"]


# --- the helpers' wait says what it waits for -----------------------------------------------------------


def test_1093_a_responder_writes_the_stage_it_has_reached(tmp_path, monkeypatch):
    path = tmp_path / startup_clock.STAGE_FILE
    monkeypatch.setenv(startup_clock.STAGE_ENV, str(path))
    now = [1000.0]
    clock = startup_clock.Timeline("FRA", start=1000.0, clock=lambda: now[0], cpu=lambda: 0.0)
    assert json.loads(path.read_text(encoding="utf-8"))["last"] is None
    assert startup_clock.stage_now(path, os.getpid(), now=1003.0) == "loading (3 s)"
    now[0] = 1004.0
    clock.mark("imports")
    clock.mark("playset index")
    assert startup_clock.stage_now(path, os.getpid(), now=1010.0) == "reading the world (6 s)"
    now[0] = 1020.0
    for stage in startup_clock.ORDER[2:6]:
        clock.mark(stage)
    assert startup_clock.stage_now(path, os.getpid(), now=1061.0) == \
        "writing its live order tables (one country at a time) (41 s)"
    # another process's file (an earlier session's) says nothing about this one
    assert startup_clock.stage_now(path, os.getpid() + 1) is None
    for stage in startup_clock.ORDER[6:]:
        clock.mark(stage)
    clock.ready()
    assert startup_clock.stage_now(path, os.getpid()) == "ready"
    assert startup_clock.stage_now(tmp_path / "none.json") is None


def test_1093_the_stages_named_are_the_ones_the_responder_marks():
    source = (SRC / "hoi4_harness" / "cli.py").read_text(encoding="utf-8")
    marked = re.findall(r'clock\.mark\("([^"]+)"\)', source)
    assert [m for m in marked if m in startup_clock.ORDER] == list(startup_clock.ORDER)
    assert set(startup_clock.WORDS) == set(startup_clock.ORDER)


def test_1093_without_the_variable_a_timeline_writes_no_stage_file(tmp_path, monkeypatch):
    monkeypatch.delenv(startup_clock.STAGE_ENV, raising=False)
    monkeypatch.chdir(tmp_path)
    clock = startup_clock.Timeline("FRA", start=0.0, clock=lambda: 1.0, cpu=lambda: 0.0)
    clock.mark("imports")
    clock.ready()
    assert clock.stage_file is None and list(tmp_path.iterdir()) == []


def test_1093_while_the_helpers_start_a_line_says_what_each_is_at(tmp_path):
    said, clock = [], Clock()
    children = {}

    def spawn(argv, **kw):
        child = Child(pid=7000 + len(children))
        if "baked" in argv:
            children[argv[argv.index("--tag") + 1]] = (child, kw)
        return child

    session = play_session.Session("POL", ["GER", "SOV"], game_dir=tmp_path, user_dir=tmp_path,
                                   run_root=tmp_path / "runs", out=said.append, spawn=spawn,
                                   running=lambda: False, launch_game=False)
    session.start_helpers()
    # each responder is told where to write its stage
    for tag, (_child, kw) in children.items():
        assert kw["env"][startup_clock.STAGE_ENV] == str(session.dir / tag.lower() / startup_clock.STAGE_FILE)
    with (session.dir / "ger" / "chat.out").open("a", encoding="utf-8") as handle:
        handle.write("chat open: ok\n")
    (session.dir / "sov" / startup_clock.STAGE_FILE).write_text(json.dumps(
        {"pid": children["SOV"][0].pid, "tag": "SOV", "last": "control profile",
         "at": time.time() - 12, "ready": False}), encoding="utf-8")

    def sleep(seconds):
        clock.sleep(seconds)
        if clock.now >= 25:
            with (session.dir / "sov" / "chat.out").open("a", encoding="utf-8") as handle:
                handle.write("chat open: ok\n")

    assert session.wait_ready(cap=300, sleep=sleep, clock=clock) == []
    lines = [line for line in said if line.startswith("Waiting for the countries' helpers")]
    assert len(lines) == 2, said                               # at 10 s and at 20 s
    assert re.search(r"^Waiting for the countries' helpers \(10 s\): GER is ready; SOV is writing its "
                     r"live order tables \(one country at a time\) \(1\d s\)\.$", lines[0]), lines[0]
    # a helper that has not written its stage yet is starting
    (session.dir / "sov" / startup_clock.STAGE_FILE).unlink()
    assert session.helpers_line({"GER"}, set(), 3.0).endswith("GER is ready; SOV is starting.")
    assert session.helpers_line(set(), {"SOV"}, 3.0).endswith("SOV has stopped.")


def test_1093_spans_read_as_a_person_says_them():
    assert play_session._span(0) == "0 s" and play_session._span(59.9) == "59 s"
    assert play_session._span(60) == "1 min 00 s" and play_session._span(125) == "2 min 05 s"
