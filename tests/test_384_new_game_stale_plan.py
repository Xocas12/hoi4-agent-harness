"""A new game never plans from the last campaign (#384).

Rehearsal 4 (12-18): ``play-ai --me HAI --ai GER --start 1939 --new`` over a matchup folder that
held rehearsal 3's 1939 game played to 1940-06. GER's fresh plan said "France, Belgium, Holland,
Luxembourg and Poland are down ... fixed to use named strategic regions" and reused that game's
rule ids (production_targets_v2): ``plans()`` asked baked.plan_request, which read the old
baked_plan.json and the last launch's game.log ("the game is already in progress"), and that
request made it read the newest save (the 1940 autosave). The fixtures below are rehearsal 3's
inputs in small: its plan's rule ids, a GER state line of 1940-06-14, a 1940-06-01 autosave, and
the session chat and run-dir files the chat and speak turns read.
"""

import json
from types import SimpleNamespace

from hoi4_harness import baked, play_session
from hoi4_harness.agent.llm import claude_cli

OLD_IDS = ["focus_path_master", "laws_initial", "air_superiority_england", "production_targets_v2",
           "construction_targets_v2", "pivot_east_prepare"]
OLD_STATE = "[10:12:00][1940.6.14.12]: LLMB|v5|state|date=1940.6.14|tag=GER|civ=60|mil=80|mp=400\n"
OLD_CHAT = {"id": 31, "date": "1940-06-14", "from": "GER", "to": "person",
            "text": "france is wrapped up. now it's just grinding down britain"}
#: Rehearsal 3's run-dir files (per country) and session files, as they were left.
COUNTRY_FILES = ["timeline.jsonl", "deliver.jsonl", "front_history.json", "map_ring.z",
                 "chat_refused.jsonl", "chat_seen.json", "initiative.json", "live_rules.json",
                 "live_queue.jsonl", "memchannel.jsonl", "chat.out", "system_GER_plan.md"]
SESSION_FILES = ["chat.jsonl", "chat_acts.jsonl", "overlay_seen.json", "game_date.json",
                 "hook-20261218-095119.jsonl", "pids.json"]


def channel():
    return SimpleNamespace(config=SimpleNamespace(effect_command="eval_effect"),
                           index=SimpleNamespace(tags={"GER", "HAI"}),
                           plan=lambda call, state: SimpleNamespace(lines=[]))


def rehearsal3(tmp_path, *, played=True):
    """The user folder rehearsal 4 started in: the 1940 autosave and the last launch's game.log;
    with ``played``, the matchup folder of rehearsal 3 as well."""
    user = tmp_path / "user"
    (user / "mod" / "llm_bridge").mkdir(parents=True)
    (user / "logs").mkdir()
    (user / "logs" / "game.log").write_text(OLD_STATE, encoding="utf-8")
    (user / "save games").mkdir()
    (user / "save games" / "autosave.hoi4").write_text('HOI4txt\ndate="1940.6.1.2"\n', encoding="utf-8")
    matchup = user / "harness-runs" / "play-hai-vs-ger"
    if played:
        ger = matchup / "ger"
        ger.mkdir(parents=True)
        (ger / "baked_plan.json").write_text(json.dumps({
            "plan": {"rules": [{"id": i} for i in OLD_IDS],
                     "summary": "France is down; finish Norway; war on the USSR in 1941"},
            "rules": OLD_IDS, "refused": [], "start": "1939"}), encoding="utf-8")
        (ger / "instructions.txt").write_text("play it straight", encoding="utf-8")
        for name in COUNTRY_FILES:
            (ger / name).write_text(f"rehearsal 3 {name}\n", encoding="utf-8")
        for name in SESSION_FILES:
            (matchup / name).write_text(f"rehearsal 3 {name}\n", encoding="utf-8")
        (matchup / "chat.jsonl").write_text(json.dumps(OLD_CHAT) + "\n", encoding="utf-8")
    matchup.mkdir(parents=True, exist_ok=True)
    (matchup / "session.json").write_text(json.dumps({"backup": "this-session"}), encoding="utf-8")
    return user, matchup


def recording(monkeypatch, tmp_path):
    """The model and the save reader, recorded: every prompt the planner was sent and every
    game_context call (the save read)."""
    prompts, reads = [], []

    class Client:
        def __init__(self, *a, **k):
            pass

        def complete(self, system, msgs):
            prompts.append(msgs[-1].text)
            return SimpleNamespace(text=json.dumps({"rules": [], "summary": "a fresh 1939 plan"}))

    def game_context(*a, **k):
        reads.append(a)
        return "The save is from 1940-06-01. France capitulated.", None

    monkeypatch.setattr(claude_cli, "ClaudeCliClient", Client)
    monkeypatch.setattr(baked, "offline_channel", lambda *a: channel())
    monkeypatch.setattr(baked, "game_context", game_context)
    monkeypatch.setenv("HOI4_TREE_ROOT", str(tmp_path / "world"))
    return prompts, reads


def session(user, *, new):
    said = []
    s = play_session.Session("HAI", ["GER"], game_dir=user.parent / "game", user_dir=user,
                             run_root=user / "harness-runs", new=new, start="1939",
                             launch_game=False, out=said.append, running=lambda: False)
    return s, said


def test_384_new_plans_from_the_bookmark_only(tmp_path, monkeypatch):
    user, _ = rehearsal3(tmp_path)
    prompts, reads = recording(monkeypatch, tmp_path)
    s, said = session(user, new=True)
    s.plans()
    assert prompts, "the planner was not asked"
    text = "\n".join(prompts)
    assert "already in progress" not in text
    assert not any(rid in text for rid in ("production_targets_v2", "air_superiority_england"))
    assert "1940" not in text and "France" not in text
    assert reads == [], "a new game's plan read the newest save"
    assert any("GER wrote its plan" in line for line in said)


def test_384_new_sets_aside_the_last_games_matchup_files(tmp_path, monkeypatch):
    user, matchup = rehearsal3(tmp_path)
    recording(monkeypatch, tmp_path)
    s, said = session(user, new=True)
    s.plans()
    asides = [p for p in matchup.parent.iterdir() if p.name.startswith("play-hai-vs-ger.old-")]
    assert len(asides) == 1, "the last game's files stayed in the matchup folder"
    old = asides[0]
    assert "a new game (play-ai --new)" in (old / "SET_ASIDE.txt").read_text(encoding="utf-8")
    # Nothing deleted: every file of the last game is in the set-aside folder, unchanged.
    for name in SESSION_FILES[1:]:
        assert (old / name).read_text(encoding="utf-8") == f"rehearsal 3 {name}\n"
        assert not (matchup / name).exists()
    for name in COUNTRY_FILES:
        assert (old / "ger" / name).read_text(encoding="utf-8") == f"rehearsal 3 {name}\n"
        assert not (matchup / "ger" / name).exists()
    assert json.loads((old / "chat.jsonl").read_text(encoding="utf-8")) == OLD_CHAT
    assert json.loads((old / "ger" / "baked_plan.json").read_text())["rules"] == OLD_IDS
    # The session's own file and what the person told the country stay.
    assert json.loads((matchup / "session.json").read_text())["backup"] == "this-session"
    assert (matchup / "ger" / "instructions.txt").read_text() == "play it straight"
    # The new chat opens empty, and the plan in the folder is the new one.
    assert not (matchup / "chat.jsonl").exists()
    assert baked.load(matchup / "ger", "1939")["summary"] == "a fresh 1939 plan"
    assert any(str(old) in line for line in said)


def test_384_new_on_a_fresh_folder_moves_nothing(tmp_path, monkeypatch):
    user, matchup = rehearsal3(tmp_path, played=False)
    recording(monkeypatch, tmp_path)
    s, _ = session(user, new=True)
    s.plans()
    assert not [p for p in matchup.parent.iterdir() if ".old-" in p.name]


def test_384_first_launch_without_new_never_reads_a_stale_autosave(tmp_path, monkeypatch):
    """No matchup folder yet, an earlier campaign's 1940 autosave and game.log in the user folder:
    the first plan is the bookmark's, and no save is read."""
    user, _ = rehearsal3(tmp_path, played=False)
    prompts, reads = recording(monkeypatch, tmp_path)
    s, _ = session(user, new=False)
    s.plans()
    assert prompts and "already in progress" not in "\n".join(prompts)
    assert "1940" not in "\n".join(prompts)
    assert reads == []


def test_384_baked_new_plans_from_the_bookmark_only(tmp_path, monkeypatch, capsys):
    """``baked --new`` (a responder started by hand): the same, with rehearsal 3's run dir."""
    from hoi4_harness import cli, paths

    user, matchup = rehearsal3(tmp_path)
    reads, asked = [], {}
    monkeypatch.setattr(paths, "find_game_dir", lambda *a, **k: user)
    monkeypatch.setattr(claude_cli, "ClaudeCliClient", lambda **kw: object())
    monkeypatch.setattr(baked, "offline_channel", lambda *a: channel())
    monkeypatch.setattr(baked.GameSight, "build", classmethod(lambda cls, *a, **kw: None))
    monkeypatch.setattr(baked, "game_context", lambda *a, **k: reads.append(a) or ("save", None))

    def make_plan(client, channel, tag, player, **kw):
        asked.update(kw)
        return {"rules": []}, SimpleNamespace(rules=[], refused=[], waiting=[])

    monkeypatch.setattr(baked, "make_plan", make_plan)
    monkeypatch.setattr(baked, "install", lambda *a: [])
    monkeypatch.setattr(baked, "save", lambda *a: tmp_path / "plan.json")
    code = cli.main(["baked", "--tag", "GER", "--player", "HAI", "--game-dir", str(tmp_path / "game"),
                     "--mod-dir", str(user / "mod" / "llm_bridge"), "--run-dir", str(matchup / "ger"),
                     "--start", "1939", "--new"])
    assert code == 0
    assert asked["request"] == "" and asked["world"] is None
    assert reads == []


# --- review of #386 ---------------------------------------------------------------------------

def test_384_new_keeps_the_replaced_plan_as_a_bak_and_says_so(tmp_path, monkeypatch):
    """#327's .bak survives the set-aside: the replaced plan is copied back beside the new one."""
    user, matchup = rehearsal3(tmp_path)
    recording(monkeypatch, tmp_path)
    s, said = session(user, new=True)
    s.plans()
    bak = matchup / "ger" / (baked.PLAN_FILE + ".bak")
    assert json.loads(bak.read_text(encoding="utf-8"))["rules"] == OLD_IDS
    assert any(str(bak) in line and "previous plan (for the 1939 start)" in line for line in said)


def test_384_another_bookmark_without_new_sets_the_last_game_aside(tmp_path, monkeypatch):
    """No --new, but GER's saved plan is for 1936 and this game is 1939: a new game all the same,
    so the chat and the run-dir history of the 1936 game leave the folder."""
    user, matchup = rehearsal3(tmp_path)
    plan = json.loads((matchup / "ger" / "baked_plan.json").read_text(encoding="utf-8"))
    plan["start"] = "1936"
    (matchup / "ger" / "baked_plan.json").write_text(json.dumps(plan), encoding="utf-8")
    prompts, reads = recording(monkeypatch, tmp_path)
    s, said = session(user, new=False)
    s.plans()
    asides = [p for p in matchup.parent.iterdir() if p.name.startswith("play-hai-vs-ger.old-")]
    assert len(asides) == 1, "a game for another bookmark kept the last game's files"
    old = asides[0]
    assert "the 1939 start, not the 1936 one" in (old / "SET_ASIDE.txt").read_text(encoding="utf-8")
    assert not (matchup / "chat.jsonl").exists()
    for name in COUNTRY_FILES:
        assert not (matchup / "ger" / name).exists(), name
        assert (old / "ger" / name).exists(), name
    assert (matchup / "ger" / "instructions.txt").exists()
    assert any("written for the 1936 start, not 1939" in line for line in said)
    assert (matchup / "ger" / (baked.PLAN_FILE + ".bak")).is_file()
    assert baked.saved_start(matchup / "ger") == "1939"
    assert reads == [] and "already in progress" not in "\n".join(prompts)


def test_384_continue_for_the_same_bookmark_moves_nothing(tmp_path, monkeypatch):
    user, matchup = rehearsal3(tmp_path)
    prompts, _ = recording(monkeypatch, tmp_path)
    s, said = session(user, new=False)
    s.plans()
    assert prompts == []
    assert not [p for p in matchup.parent.iterdir() if ".old-" in p.name]
    assert json.loads((matchup / "chat.jsonl").read_text(encoding="utf-8")) == OLD_CHAT
    assert any("kept its plan from last time" in line for line in said)


def test_384_a_file_that_could_not_be_moved_is_named(tmp_path, monkeypatch):
    """chat.jsonl held open by an orphaned overlay: it stays, and the console says so."""
    from hoi4_harness import matchup_aside

    user, matchup = rehearsal3(tmp_path)
    recording(monkeypatch, tmp_path)
    real = matchup_aside._move
    monkeypatch.setattr(matchup_aside, "_move",
                        lambda src, dest, attempts: False if src.name == "chat.jsonl"
                        else real(src, dest, attempts))
    s, said = session(user, new=True)
    s.plans()
    assert (matchup / "chat.jsonl").exists()
    warned = [line for line in said if "could not be moved" in line]
    assert warned and "chat.jsonl" in warned[0]


def _baked_cli(tmp_path, monkeypatch, user, run_dir, *extra):
    from hoi4_harness import cli, paths

    asked = {}
    monkeypatch.setattr(paths, "find_game_dir", lambda *a, **k: user)
    monkeypatch.setattr(claude_cli, "ClaudeCliClient", lambda **kw: object())
    monkeypatch.setattr(baked, "offline_channel", lambda *a: channel())
    monkeypatch.setattr(baked.GameSight, "build", classmethod(lambda cls, *a, **kw: None))

    def make_plan(client, channel, tag, player, **kw):
        asked.update(kw)
        return {"rules": []}, SimpleNamespace(rules=[], refused=[], waiting=[])

    monkeypatch.setattr(baked, "make_plan", make_plan)
    monkeypatch.setattr(baked, "install", lambda *a: [])
    code = cli.main(["baked", "--tag", "GER", "--player", "HAI", "--game-dir", str(tmp_path / "game"),
                     "--mod-dir", str(user / "mod" / "llm_bridge"), "--run-dir", str(run_dir),
                     "--start", "1939", *extra])
    return code, asked


def test_384_baked_new_sets_the_run_dirs_last_game_aside(tmp_path, monkeypatch, capsys):
    user, matchup = rehearsal3(tmp_path)
    run_dir = matchup / "ger"
    code, asked = _baked_cli(tmp_path, monkeypatch, user, run_dir, "--new")
    assert code == 0 and asked["request"] == ""
    asides = [p for p in matchup.iterdir() if p.name.startswith("ger.old-")]
    assert len(asides) == 1
    for name in COUNTRY_FILES:
        assert not (run_dir / name).exists(), name
        assert (asides[0] / name).read_text(encoding="utf-8") == f"rehearsal 3 {name}\n"
    assert json.loads((asides[0] / "baked_plan.json").read_text())["rules"] == OLD_IDS
    assert (run_dir / "instructions.txt").read_text() == "play it straight"
    assert str(asides[0]) in capsys.readouterr().out


def test_384_baked_same_bookmark_without_new_keeps_the_run_dir(tmp_path, monkeypatch):
    user, matchup = rehearsal3(tmp_path)
    run_dir = matchup / "ger"
    code, asked = _baked_cli(tmp_path, monkeypatch, user, run_dir)
    assert code == 0 and asked == {}                 # kept its plan
    assert not [p for p in matchup.iterdir() if ".old-" in p.name]
    assert (run_dir / "chat_refused.jsonl").exists()


def test_384_docs_say_new_is_a_new_game():
    from pathlib import Path

    docs = Path(__file__).resolve().parents[1] / "docs"
    assert "plan afresh from where the game" not in (docs / "play-ai.md").read_text(encoding="utf-8")
    assert ".old-<time>" in (docs / "play-ai.md").read_text(encoding="utf-8")
    assert "throw away last time's plan" not in (docs / "play-vs-llm.md").read_text(encoding="utf-8")
    assert not hasattr(baked, "plan_request")         # the mid-game replan path is gone
    assert "given how the game stands" not in (play_session.__doc__ or "")
