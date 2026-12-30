"""#1282: with several LLM countries every one of them keeps its per-target strategies.

A live install writes ``common/ai_strategy/llm_bridge_targets.txt`` again from its generator and
then allowed its own country "and the ones the file names", which by then was nobody: the file
ended up allowed for the last country to install alone, and every other LLM country's orders with a
target (invade, protect, avoid_war, the theatre postures...) were filtered out for the whole game.

Now a helper that knows the session's LLM countries (play-ai names them to every helper) allows
exactly those, and one that does not (a responder started by hand) reads the countries the files
name before it writes anything. Both ways are run here: ``session`` and ``by hand``."""
from __future__ import annotations

import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import ai_allowed, baked, cli, modgen, production

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
GAME = HERE / "fixtures" / "modctx" / "game"
FIXTURE_MOD = HERE / "fixtures" / "surface_mod"
COMMITTED = HERE.parent / "mod" / "llm_bridge"
TAGS = ("SWE", "GER", "FIN")
TARGETS = "llm_bridge_targets.txt"
DIRECTIVES = "llm_bridge_directives.txt"
HOW = ("session", "by hand")


@pytest.fixture(scope="module")
def channels():
    return {tag: baked.offline_channel(GAME, tag, [FIXTURE_MOD]) for tag in TAGS}


@pytest.fixture(autouse=True)
def _no_country_left_live(monkeypatch):
    # install_live_for marks the country live for the process: keep that out of later tests
    monkeypatch.setattr(production, "LIVE_TAGS", set())


def _mod(tmp_path: Path, name: str = "llm_bridge") -> Path:
    """An installed mod's static strategies: the committed files, as a session copies them."""
    mod = tmp_path / name
    shutil.copytree(COMMITTED / "common" / "ai_strategy", mod / "common" / "ai_strategy")
    return mod


def _prepare(mod: Path, index, countries) -> None:
    """What play-ai's prepare does to the strategy files: the playset's targets, then the
    session's countries allowed in every file (play_session.Session.prepare_playset)."""
    modgen.write_playset_tags(mod, index.tags)
    ai_allowed.restrict(mod, countries, replace=True)


def _install(mod: Path, tag: str, channels, how: str, session) -> None:
    """One helper's live install. ``session``: the helper was told the session's countries
    (cli passes --llm-tags on); ``by hand``: it was not."""
    if how == "session":
        baked.install_live_for(mod, tag, channels[tag], llm=list(session))
    else:
        baked.install_live_for(mod, tag, channels[tag])


def _allowed_by_file(mod: Path) -> dict[str, set[frozenset[str]]]:
    """The countries each shared strategy file's own lines name. Read here, not through
    ``ai_allowed.by_file``: these tests have to be able to fail by what the files hold on the
    code before the fix, which has no such reader."""
    out = {}
    for path in sorted((mod / ai_allowed.FOLDER).glob(ai_allowed.GLOB)):
        found = {frozenset(re.findall(r"\btag = ([A-Z0-9]{3})\b", line))
                 for line in path.read_text(encoding="utf-8").split("\n")
                 if line.endswith(ai_allowed.ALLOWED_MARK)}
        if found:
            out[path.name] = found
    return out


def _every_file_allows(mod: Path, countries) -> None:
    allowed = _allowed_by_file(mod)
    assert {TARGETS, DIRECTIVES} <= set(allowed)
    for name, named in allowed.items():
        assert named == {frozenset(countries)}, name
    text = (mod / ai_allowed.FOLDER / TARGETS).read_text(encoding="utf-8")
    entries = len(re.findall(r"^[A-Za-z0-9_]+ = \{[ \t]*$", text, re.M))
    assert text.count(ai_allowed.ALLOWED_MARK) == entries > 100       # every entry, not a few


# --- every country, in any order, at once, and after a restart ----------------------------------


@pytest.mark.parametrize("how", HOW)
@pytest.mark.parametrize("count", [2, 3])
def test_1282_every_llm_country_keeps_its_per_target_strategies_in_any_install_order(
        count, how, tmp_path, channels):
    session = TAGS[:count]
    for n, order in enumerate(itertools.permutations(session)):
        mod = _mod(tmp_path, f"mod{n}")
        _prepare(mod, channels[order[0]].index, session)
        for tag in order:
            _install(mod, tag, channels, how, session)
        _every_file_allows(mod, session)


@pytest.mark.parametrize("how", HOW)
def test_1282_a_country_that_installs_again_keeps_the_others(how, tmp_path, channels):
    session = ("SWE", "GER")
    mod = _mod(tmp_path)
    _prepare(mod, channels["SWE"].index, session)
    for tag in (*session, "SWE"):           # SWE's responder restarts in the middle of the game
        _install(mod, tag, channels, how, session)
        _every_file_allows(mod, session)


# One helper as a process of its own: it builds its index, waits for the others, and installs.
HELPER = r'''
import sys, time
from pathlib import Path
from hoi4_harness import baked

game, surface, mod, gate = (Path(a) for a in sys.argv[1:5])
tag, session = sys.argv[5], [t for t in sys.argv[6].split(",") if t]
channel = baked.offline_channel(game, tag, [surface])
(gate / f"ready_{tag}").write_text("x", encoding="utf-8")
end = time.monotonic() + 600
while not (gate / "go").exists():
    if time.monotonic() > end:
        sys.exit(f"{tag}: go never came")
    time.sleep(0.01)
baked.install_live_for(mod, tag, channel, **({"llm": session} if session else {}))
'''


@pytest.mark.parametrize("how", HOW)
def test_1282_three_helpers_installing_at_the_same_time_all_stay_allowed(how, tmp_path, channels):
    mod, gate = _mod(tmp_path), tmp_path / "gate"
    gate.mkdir()
    _prepare(mod, channels["SWE"].index, TAGS)
    script = tmp_path / "helper.py"
    script.write_text(HELPER, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC")}
    # each computes its own files: what is under test is the mod's files, not the shared cache
    env.update(PYTHONPATH=str(SRC), HOI4_GENCACHE="0")
    procs = {tag: subprocess.Popen(
        [sys.executable, str(script), str(GAME), str(FIXTURE_MOD), str(mod), str(gate), tag,
         ",".join(TAGS) if how == "session" else ""],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env) for tag in TAGS}
    try:
        end = time.monotonic() + 600
        while not all((gate / f"ready_{tag}").exists() for tag in TAGS):
            for tag, proc in procs.items():
                assert proc.poll() is None, (tag, proc.stderr.read()[-3000:])
            assert time.monotonic() < end, "the helpers never got ready"
            time.sleep(0.02)
        (gate / "go").write_text("x", encoding="utf-8")       # all three ask for the lock now
        for tag, proc in procs.items():
            _out, err = proc.communicate(timeout=600)
            assert proc.returncode == 0, (tag, err[-3000:])
    finally:
        for proc in procs.values():
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
    _every_file_allows(mod, TAGS)


# --- nobody else ---------------------------------------------------------------------------------


def test_1282_a_country_of_an_earlier_session_is_not_left_allowed(tmp_path, channels, caplog):
    mod = _mod(tmp_path)
    # what an earlier session left in the folder (its prepare and its installs); this session's
    # helper is started on it without a prepare of its own
    _prepare(mod, channels["SWE"].index, ("ITA", "GER"))
    _every_file_allows(mod, ("ITA", "GER"))
    with caplog.at_level("WARNING", logger="hoi4_harness.baked"):
        _install(mod, "SWE", channels, "session", ("SWE", "FIN"))
        said = [r.getMessage() for r in caplog.records if "no longer allowed" in r.getMessage()]
        assert said == ["ai strategies: GER, ITA no longer allowed; this session's LLM countries "
                        "are FIN, SWE"]
        caplog.clear()
        _install(mod, "FIN", channels, "session", ("SWE", "FIN"))     # nobody dropped: not a word
        assert not [r for r in caplog.records if "no longer allowed" in r.getMessage()]
    _every_file_allows(mod, ("SWE", "FIN"))
    assert ai_allowed.named(mod) == {"SWE", "FIN"}


def test_1282_a_country_that_is_no_llm_country_any_more_is_dropped(tmp_path, channels):
    mod = _mod(tmp_path)
    _prepare(mod, channels["SWE"].index, TAGS)
    for tag in TAGS:
        _install(mod, tag, channels, "session", TAGS)
    _every_file_allows(mod, TAGS)
    _install(mod, "SWE", channels, "session", ("SWE", "GER"))     # the session goes on without FIN
    _every_file_allows(mod, ("SWE", "GER"))


def test_1282_a_session_of_one_llm_country_allows_that_country_alone(tmp_path, channels):
    mod = _mod(tmp_path)
    _prepare(mod, channels["SWE"].index, ("SWE",))                # play-ai with one LLM country
    for _again in range(2):                     # its helper, told of nobody else, and its restart
        _install(mod, "SWE", channels, "by hand", ())
        _every_file_allows(mod, ("SWE",))
    # the install itself, given a list, allows exactly that list and the installer
    _install(mod, "GER", channels, "session", ())
    _every_file_allows(mod, ("GER",))


def test_1282_a_responder_started_by_hand_adds_itself_to_the_ones_before(tmp_path, channels):
    mod = _mod(tmp_path)                                          # no prepare: nobody is named yet
    assert _allowed_by_file(mod) == {}
    _install(mod, "SWE", channels, "by hand", ())
    _every_file_allows(mod, ("SWE",))
    _install(mod, "GER", channels, "by hand", ())
    _every_file_allows(mod, ("SWE", "GER"))


@pytest.mark.parametrize("how", HOW)
def test_1282_the_countries_play_ai_allowed_are_kept_by_the_first_helper(how, tmp_path, monkeypatch,
                                                                        channels):
    from hoi4_harness import play_session

    user = tmp_path / "user"
    user.mkdir()
    (user / "dlc_load.json").write_text(json.dumps({"enabled_mods": [], "disabled_dlcs": []}),
                                        encoding="utf-8")
    (user / "settings.txt").write_text('language="l_english"\n', encoding="utf-8")
    live = play_session._live_setup()
    monkeypatch.setattr(live, "list_processes", lambda: [])
    session = play_session.Session("POL", list(TAGS), game_dir=tmp_path / "game", user_dir=user,
                                   run_root=tmp_path / "runs", out=lambda line: None, vanilla=True)
    session.prepare_playset()
    mod = user / "mod" / "llm_bridge"
    _every_file_allows(mod, TAGS)                                 # as play-ai left it
    _install(mod, "SWE", channels, how, TAGS)                     # the first helper of three
    _every_file_allows(mod, TAGS)


# --- the list is shared, the orders are not ------------------------------------------------------


def _entries(text: str) -> list[tuple[str, str, str]]:
    """``(name, allowed line, enable line)`` of every entry of a strategy file."""
    lines = text.split("\n")
    return [(lines[i].split(" = ")[0], lines[i + 1], lines[i + 2])
            for i, line in enumerate(lines) if re.match(r"^[A-Za-z0-9_]+ = \{[ \t]*$", line)]


def test_1282_an_order_acts_only_for_the_country_that_gave_it(tmp_path, channels):
    mod = _mod(tmp_path)
    _prepare(mod, channels["SWE"].index, TAGS)
    for tag in TAGS:
        _install(mod, tag, channels, "session", TAGS)
    entries = _entries((mod / ai_allowed.FOLDER / TARGETS).read_text(encoding="utf-8"))
    assert len(entries) > 100
    needs: dict[str, set[str]] = {}
    for name, allowed, enable in entries:
        assert set(re.findall(r"\btag = ([A-Z0-9]{3})\b", allowed)) == set(TAGS), name
        assert enable.startswith("\tenable = {"), name
        flag = name[:-len("_strong")] if name.endswith("_strong") else name
        # on only where the country itself carries the entry's own flag
        assert f"has_country_flag = {flag} " in enable, name
        needs[name] = set(re.findall(r"has_(?:country|global)_flag = (\w+)", enable))
    # and the effects an order runs set that flag on the country that runs them, never for all
    effects = (mod / "common" / "scripted_effects" / TARGETS).read_text(encoding="utf-8")
    kinds = {kind for kind, flag in re.findall(r"\bset_(\w+)_flag = (llmb_\w+)", effects)
             if flag in needs}
    assert kinds == {"country"}
    # nor does any of them leave the country it runs on (no other scope is entered)
    assert not re.search(r"\b(?:every|random)_\w+ = \{|\b(?:[A-Z][A-Z0-9]{2}|ROOT|PREV|FROM) = \{",
                         effects)
    # SWE tells its AI to invade GER (with the strong weights on for the session): of the three
    # countries the one line allows, the entries are on for SWE alone
    flags = {"SWE": {"llmb_invade_GER"}, "GER": set(), "FIN": set()}
    on = {tag: sorted(name for name, need in needs.items()
                      if need <= flags[tag] | {modgen.STRONG_FLAG}) for tag in TAGS}
    assert on == {"SWE": ["llmb_invade_GER", "llmb_invade_GER_strong"], "GER": [], "FIN": []}


# --- reading the files ---------------------------------------------------------------------------


def test_1282_the_countries_named_are_read_over_all_the_files(tmp_path):
    assert ai_allowed.named(tmp_path / "no such mod") == set()
    assert ai_allowed.by_file(tmp_path / "no such mod") == {}
    mod = _mod(tmp_path)
    folder = mod / ai_allowed.FOLDER
    ai_allowed.restrict(mod, ["GER", "SOV"], replace=True)
    assert ai_allowed.named(mod) == {"GER", "SOV"}
    assert ai_allowed.by_file(mod) == _allowed_by_file(mod)        # the tests' own reader agrees
    # one file was written again without its lines (a live install's targets file): the others
    # still name the session's countries
    shutil.copyfile(COMMITTED / "common" / "ai_strategy" / TARGETS, folder / TARGETS)
    assert TARGETS not in ai_allowed.by_file(mod)
    assert ai_allowed.named(mod) == {"GER", "SOV"}
    # a file that names more is counted, one that cannot be read is passed over, and an
    # ``allowed`` that is not this module's (a per-country file's own) names nobody
    text, _names = ai_allowed.restrict_text((folder / DIRECTIVES).read_text(encoding="utf-8"), ["ITA"])
    (folder / DIRECTIVES).write_text(text, encoding="utf-8", newline="\n")
    (folder / "llm_bridge_unreadable.txt").write_bytes(b"\xff\xfe\x00 not utf-8 \xff")
    (folder / "llm_bridge_own.txt").write_text("x = {\n\tallowed = { tag = JAP }\n}\n", encoding="utf-8")
    assert ai_allowed.named(mod) == {"GER", "SOV", "ITA"}
    found = ai_allowed.by_file(mod)
    assert found[DIRECTIVES] == {frozenset({"GER", "SOV", "ITA"})}
    assert "llm_bridge_unreadable.txt" not in found and "llm_bridge_own.txt" not in found
    # a file whose entries are not all allowed for the same countries shows both sets
    lines = (folder / DIRECTIVES).read_text(encoding="utf-8").split("\n")
    first = next(i for i, line in enumerate(lines) if ai_allowed.ALLOWED_MARK in line)
    lines[first] = ai_allowed.allowed_line(["GER"])
    (folder / DIRECTIVES).write_text("\n".join(lines), encoding="utf-8", newline="\n")
    assert ai_allowed.by_file(mod)[DIRECTIVES] == {frozenset({"GER"}), frozenset({"GER", "SOV", "ITA"})}


# --- the helper is told ----------------------------------------------------------------------------


class _Reached(BaseException):
    """The install was reached: nothing after it is run (not an Exception, so that no handler
    on the way takes it for a failed install)."""


@pytest.mark.parametrize("told, expected", [(["GER", "FIN"], ["FIN", "GER", "SWE"]),
                                            (["SWE", "GER"], ["GER", "SWE"]),
                                            (["SWE"], None),         # told of nobody else: adds itself
                                            ([], None)])
def test_1282_a_helper_passes_the_session_s_countries_to_its_install(told, expected, tmp_path,
                                                                    monkeypatch):
    seen: dict = {}

    def install(mod_dir, tag, channel, **kwargs):
        seen.update(kwargs, tag=tag)
        raise _Reached

    monkeypatch.setattr(baked, "install_live_for", install)
    monkeypatch.setattr(cli, "_ai_mods_report", lambda profile, user, say: ([], None))
    monkeypatch.setattr(cli, "say_line", lambda line: None)
    args = SimpleNamespace(chat_file=None, live_channel=True, talk=None)
    with pytest.raises(_Reached):
        cli._baked_chat(args, "SWE", None, "NONE", told, {"rules": []}, None, tmp_path / "mod",
                        tmp_path, "", None, tmp_path, None, None)
    assert seen["tag"] == "SWE" and seen["llm"] == expected


# --- the real game ---------------------------------------------------------------------------------


def _install_dir():
    from hoi4_harness.setup_model import find_install

    return find_install()


REAL = pytest.mark.skipif(os.environ.get("CI") == "true" or _install_dir() is None,
                          reason="needs the installed game (read only)")


@pytest.fixture(scope="module")
def real_channels():
    game = _install_dir()
    return {tag: baked.offline_channel(game, tag) for tag in ("GER", "SOV", "FRA")}


@REAL
@pytest.mark.parametrize("order", [("GER", "SOV", "FRA"), ("FRA", "SOV", "GER")])
def test_1282_real_vanilla_three_countries_all_stay_allowed(order, tmp_path, monkeypatch,
                                                           real_channels):
    from hoi4_harness import play_session

    game = _install_dir()
    user = tmp_path / "user"
    user.mkdir()
    (user / "dlc_load.json").write_text(json.dumps({"enabled_mods": [], "disabled_dlcs": []}),
                                        encoding="utf-8")
    (user / "settings.txt").write_text('language="l_english"\n', encoding="utf-8")
    live = play_session._live_setup()
    monkeypatch.setattr(live, "list_processes", lambda: [])
    session = play_session.Session("ENG", sorted(order), game_dir=game, user_dir=user,
                                   run_root=tmp_path / "runs", out=lambda line: None, vanilla=True)
    session.prepare_playset()
    mod = user / "mod" / "llm_bridge"
    _every_file_allows(mod, order)
    for tag in order:
        baked.install_live_for(mod, tag, real_channels[tag], llm=sorted(order))
        _every_file_allows(mod, order)
