"""#823: a responder's start recomputed every generated mod file (event and focus copies, op
dispatch, steer_patch files, catalogs) from unchanged inputs, minutes of CPU per country. The
outputs are now cached on disk (gencache.py), shared by every process, and a start says how long
it took (startup_clock.py)."""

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

from hoi4_harness import event_steer as E
from hoi4_harness import gencache, startup_clock

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
GAME = HERE / "fixtures" / "modctx" / "game"
FIXTURE_MOD = HERE / "fixtures" / "surface_mod"

# One responder start, as cmd_baked runs it: the playset index, the plan compiled and installed
# (an event answer, a focus path, a production target), then the live install.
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


def _start(tmp_path: Path, mod: Path, cache: Path | None) -> dict:
    script = tmp_path / "start.py"
    script.write_text(START, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC")}
    env["PYTHONPATH"] = str(SRC)
    if cache is None:
        env[gencache.ENV_OFF] = "0"
    else:
        env.pop(gencache.ENV_OFF, None)
        env[gencache.ENV_DIR] = str(cache)
    mod.mkdir(parents=True, exist_ok=True)
    done = subprocess.run([sys.executable, str(script), str(GAME), str(FIXTURE_MOD), str(mod)],
                          capture_output=True, text=True, env=env, timeout=600)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def _unmarked(data: bytes) -> bytes:
    return re.sub(rb"LLMB\|v5\|click\|[a-z][0-9a-f]{10}\b", b"LLMB|v5|click|*", data)


def _tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file() and not p.name.startswith(".llmb_")}


def test_823_a_restart_with_nothing_changed_reads_every_output_from_the_cache_byte_for_byte(tmp_path):
    cache = tmp_path / "cache"
    _start(tmp_path, tmp_path / "off", None)
    cold = _start(tmp_path, tmp_path / "cold", cache)
    warm = _start(tmp_path, tmp_path / "warm", cache)
    off, first, second = (_tree(tmp_path / d) for d in ("off", "cold", "warm"))
    assert len(off) > 20
    assert first.keys() == off.keys() and second.keys() == off.keys()
    # the warm start's files are the cold start's, byte for byte
    assert sorted(k for k in first if first[k] != second[k]) == []
    # and the uncached path's, but for the click markers the console channel draws at random for
    # each compile (secrets.token_hex: two uncached starts differ there too, so a cached start
    # keeps the markers of the files the running game loaded)
    assert sorted(k for k in off if _unmarked(off[k]) != _unmarked(first[k])) == []
    assert any(_unmarked(v) != v for v in off.values())
    # the cold start filled the cache; the warm one computed nothing. Some kinds are read only
    # while another cached result is computed (#1093), so a warm start, which reads that result
    # from the cache, never asks for them: the English table and the gui index inside the surface
    # items, and the copies kept by file inside steer_patch's set of files
    assert cold["misses"] > 10
    inner = sum(cold["missed"].get(kind, 0)
                for kind in ("english_db", "gui_boxes", "steer_copy", "steer_plan_copy"))
    assert inner < cold["misses"]
    assert warm["misses"] == 0 and warm["hits"] >= cold["misses"] - inner


EVENTS = """
country_event = {{
\tid = {ns}.1
\ttitle = {ns}.1.t
\toption = {{ name = {ns}.1.a }}
\toption = {{ name = {ns}.1.b ai_chance = {{ factor = 3 }} }}
}}
"""


def _events_game(tmp_path: Path):
    from hoi4_harness.identifiers import Playset

    game = tmp_path / "game"
    (game / "events").mkdir(parents=True)
    (game / "common").mkdir()
    for ns in ("alpha", "beta", "gamma"):
        (game / "events" / f"{ns}.txt").write_text(EVENTS.format(ns=ns), encoding="utf-8")
    return SimpleNamespace(playset=Playset.from_paths(game, []), tags={"SOV", "GER"})


def test_823_b_one_changed_answer_recomposes_only_the_event_file_it_touches(tmp_path, monkeypatch):
    monkeypatch.setenv(gencache.ENV_DIR, str(tmp_path / "cache"))
    index = _events_game(tmp_path)
    calls: list[str] = []
    real = E.compose

    def spy(text, answered, rows):
        calls.append(next(n for n in ("alpha", "beta", "gamma") if f"id = {n}.1" in text))
        return real(text, answered, rows)

    monkeypatch.setattr(E, "compose", spy)
    first = E.mod_files(index, {"alpha.1": {"SOV"}}, [], tags=["SOV"])
    assert sorted(calls) == ["alpha", "beta", "gamma"]
    calls.clear()
    again = E.mod_files(index, {"alpha.1": {"SOV"}}, [], tags=["SOV"])
    assert calls == [] and again == first
    # GER answers beta.1: only beta's copy is composed again
    changed = E.mod_files(index, {"alpha.1": {"SOV"}, "beta.1": {"GER"}}, [], tags=["GER", "SOV"])
    assert calls == ["beta"]
    assert "llmb_ev_beta_1_o" in changed["events/beta.txt"]
    monkeypatch.setenv(gencache.ENV_OFF, "0")
    calls.clear()
    assert E.mod_files(index, {"alpha.1": {"SOV"}, "beta.1": {"GER"}}, [], tags=["GER", "SOV"]) == changed
    assert sorted(calls) == ["alpha", "beta", "gamma"]


def test_823_c_two_callers_of_one_entry_compute_it_once(tmp_path, monkeypatch):
    monkeypatch.setenv(gencache.ENV_DIR, str(tmp_path / "cache"))
    computed = []
    got = []

    def slow():
        computed.append(1)
        time.sleep(0.5)
        return {"value": 42}

    key = gencache.digest("two callers")
    threads = [threading.Thread(target=lambda: got.append(gencache.memo("t", key, slow)))
               for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert computed == [1] and got == [{"value": 42}, {"value": 42}]


def test_823_c_a_lease_whose_holder_is_gone_does_not_block(tmp_path, monkeypatch):
    monkeypatch.setenv(gencache.ENV_DIR, str(tmp_path / "cache"))
    key = gencache.digest("dead holder")
    lease = gencache._path("t", key).with_name(gencache._path("t", key).name + ".lease")
    lease.parent.mkdir(parents=True, exist_ok=True)
    gone = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"],
                          capture_output=True, text=True).stdout.strip()
    lease.write_text(gone, encoding="ascii")          # a holder that has exited
    started = time.monotonic()
    assert gencache.memo("t", key, lambda: "mine") == "mine"
    assert time.monotonic() - started < 5
    assert not lease.exists()


def test_823_c_a_live_holder_that_never_finishes_is_waited_for_a_bounded_time(tmp_path, monkeypatch):
    monkeypatch.setenv(gencache.ENV_DIR, str(tmp_path / "cache"))
    monkeypatch.setattr(gencache, "LEASE_WAIT_S", 0.6)
    key = gencache.digest("stuck holder")
    path = gencache._path("t", key)
    lease = path.with_name(path.name + ".lease")
    lease.parent.mkdir(parents=True, exist_ok=True)
    holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        lease.write_text(str(holder.pid), encoding="ascii")
        started = time.monotonic()
        assert gencache.memo("t", key, lambda: "mine") == "mine"
        assert 0.5 <= time.monotonic() - started < 10
    finally:
        holder.kill()
        holder.wait()


def test_823_c_a_damaged_entry_is_a_miss_not_an_error(tmp_path, monkeypatch):
    monkeypatch.setenv(gencache.ENV_DIR, str(tmp_path / "cache"))
    key = gencache.digest("damaged")
    assert gencache.memo("t", key, lambda: [1, 2]) == [1, 2]
    gencache._path("t", key).write_bytes(b"not a pickle")
    assert gencache.memo("t", key, lambda: [3]) == [3]
    assert gencache.memo("t", key, lambda: [4]) == [3]


def test_823_a_key_follows_the_game_files_and_the_harness_code(tmp_path, monkeypatch):
    index = _events_game(tmp_path)
    one = gencache.playset_key(index)
    assert one == gencache.playset_key(index)
    (Path(index.playset.game_dir) / "events" / "alpha.txt").write_text("x = 1\n", encoding="utf-8")
    from hoi4_harness.identifiers import Playset

    fresh = SimpleNamespace(playset=Playset.from_paths(index.playset.game_dir, []))
    assert gencache.playset_key(fresh) != one
    monkeypatch.setitem(gencache._CODE, "v", "one harness")
    before = gencache.digest("same")
    monkeypatch.setitem(gencache._CODE, "v", "an edited harness")
    assert gencache.digest("same") != before


def test_823_d_the_start_log_line_names_each_stage_and_the_target(tmp_path):
    now = [100.0]
    cpu = [0.0]
    clock = startup_clock.Timeline("GER", start=90.0, clock=lambda: now[0], cpu=lambda: cpu[0])
    now[0], cpu[0] = 104.0, 3.0
    clock.mark("playset index")
    now[0], cpu[0] = 112.5, 9.0
    clock.mark("live tables")
    clock.ready()
    line = clock.line(cache={"hits": 7, "misses": 0})
    assert line.startswith("startup: ready in 22.5 s from process start (within the 60 s target")
    assert "playset index 14.0" in line and "live tables 8.5" in line and "cache 7 hit(s)" in line
    clock.save(tmp_path)
    saved = startup_clock.load(tmp_path)[-1]
    assert saved["ready_s"] == 22.5 and saved["target_s"] == startup_clock.TARGET_S
    assert saved["cpu"][-1] == ["live tables", 6.0]
    slow = startup_clock.Timeline("SOV", start=0.0, clock=lambda: 95.0, cpu=lambda: 0.0)
    slow.mark("plan install")
    slow.ready()
    assert "(OVER the 60 s target" in slow.line()


def test_823_d_the_soak_report_lists_each_start_against_the_target(tmp_path):
    for tag, took in (("ger", 12.0), ("sov", 80.0)):
        clock = startup_clock.Timeline(tag.upper(), start=0.0, clock=lambda took=took: took,
                                       cpu=lambda: 0.0)
        clock.mark("live tables")
        clock.ready()
        clock.save(tmp_path / tag)
    lines = startup_clock.report_lines([tmp_path / "ger", tmp_path / "sov"])
    assert len(lines) == 2
    assert "GER start" in lines[0] and "ready in 12.0 s (ok, target 60 s)" in lines[0]
    assert "ready in 80.0 s (OVER, target 60 s)" in lines[1] and "slowest stage live tables" in lines[1]


def test_823_d_the_process_start_is_the_os_creation_time():
    started = startup_clock.process_start()
    assert started <= time.time()
    if sys.platform == "win32" or sys.platform.startswith("linux"):
        assert started != startup_clock._IMPORTED
    else:  # no /proc and no GetProcessTimes (macOS): the documented fallback is the import time
        assert started == startup_clock._IMPORTED


def _saved_start(run_dir: Path, tag: str, ready: float, misses: int, started: float = 2e9) -> None:
    clock = startup_clock.Timeline(tag, start=started, clock=lambda: started + ready, cpu=lambda: 0.0)
    clock.mark("live tables")
    clock.ready()
    clock.save(run_dir, cache={"hits": 50, "misses": misses})


def test_823_d_the_grader_holds_each_warm_start_to_the_target(tmp_path):
    from hoi4_harness import rehearsal_grade as RG

    run = tmp_path / "play-hai-vs-ger-sov"
    run.mkdir()
    (run / "session.json").write_text(json.dumps({"ais": ["GER", "SOV"]}), encoding="utf-8")
    _saved_start(run / "ger", "GER", 14.0, 0)
    _saved_start(run / "sov", "SOV", 400.0, 120)            # the first start after an update
    result = RG.grade(RG.Run(run, span="all"), only=["#823"])[0]
    assert result.verdict == RG.PASS, result.evidence
    assert any("computed 120 output(s) afresh" in e for e in result.evidence)
    _saved_start(run / "ger", "GER", 95.0, 0, started=2e9 + 1)   # a restart with nothing changed
    result = RG.grade(RG.Run(run, span="all"), only=["#823"])[0]
    assert result.verdict == RG.FAIL and "ready in 95.0 s (OVER" in result.evidence[0]
    empty = tmp_path / "none"
    empty.mkdir()
    assert RG.grade(RG.Run(empty, span="all"), only=["#823"])[0].verdict == RG.NOT_EXERCISED


def test_823_d_the_soak_report_has_the_responder_starts(tmp_path):
    from test_654_soak import make

    soak, _game, _said = make(tmp_path)
    _saved_start(soak.session / "ger", "GER", 12.0, 0)
    report = soak.report()
    assert "## Responder starts (target 60 s)" in report
    assert "- GER start" in report and "ready in 12.0 s (ok, target 60 s)" in report


def test_823_a_a_per_file_entry_follows_the_file_and_hands_out_copies(tmp_path, monkeypatch):
    monkeypatch.setenv(gencache.ENV_DIR, str(tmp_path / "cache"))
    source = tmp_path / "x.txt"
    source.write_text("a = 1\n", encoding="utf-8")
    calls = []

    def parse():
        calls.append(1)
        return {"text": source.read_text(encoding="utf-8")}

    first = gencache.of_file("t", source, parse)
    first["text"] = "edited by a caller"
    assert gencache.of_file("t", source, parse) == {"text": "a = 1\n"} and calls == [1]
    gencache.flush()
    source.write_text("a = 22\n", encoding="utf-8")
    assert gencache.of_file("t", source, parse) == {"text": "a = 22\n"} and calls == [1, 1]
