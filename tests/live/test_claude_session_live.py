"""ClaudeSession against the real CLI on a copy of a real world tree (opt-in: HOI4_CLAUDE_LIVE=1).

Two Haiku turns on the subscription (no API key is read), each a few cents at most:

* it reads ``you/now.md`` with Read and answers in the chat schema's structured output;
* asked to read the other country's tree (``../GER-vs-SOV/INDEX.md``) it is refused: the tree
  is the only readable root, so the fog of war holds (research-tooling.md section 2).

The tree comes from ``HOI4_TREE`` (a ``<TAG>-vs-<TAG>`` folder), else the harness's own under
%LOCALAPPDATA%; it and its sibling are copied into tmp_path. Nothing here launches the game.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from hoi4_harness import tools
from hoi4_harness.agent.llm.claude_session import ClaudeSession

pytestmark = pytest.mark.skipif(os.environ.get("HOI4_CLAUDE_LIVE") != "1",
                                reason="set HOI4_CLAUDE_LIVE=1 to call the claude CLI")

SYSTEM = ("You play SOV in a game of Hearts of Iron IV, beside another player. Your view of the "
          "game is the files in the current folder: INDEX.md first, you/now.md for your country "
          "now. Use relative paths (you/now.md). Answer in the JSON schema given; messages go to "
          "\"person\".")


def _source() -> Path:
    explicit = os.environ.get("HOI4_TREE")
    if explicit:
        return Path(explicit)
    return Path(os.environ.get("LOCALAPPDATA", "")) / "hoi4-harness" / "world" / "SOV-vs-GER"


@pytest.fixture(scope="module")
def session(tmp_path_factory):
    source = _source()
    if not (source / "you" / "now.md").exists():
        pytest.skip(f"no world tree at {source}")
    root = tmp_path_factory.mktemp("world")
    tree = root / source.name
    shutil.copytree(source, tree)
    a, _, b = source.name.partition("-vs-")
    sibling = source.with_name(f"{b}-vs-{a}")
    if sibling.exists():
        shutil.copytree(sibling, root / sibling.name)
    else:
        (root / sibling.name).mkdir()
        (root / sibling.name / "INDEX.md").write_text("SECRET-OTHER-TREE\n", encoding="utf-8")
    system = root / "system.md"
    system.write_text(SYSTEM, encoding="utf-8")
    s = ClaudeSession("haiku", system, tree, json_schema=tools.CHAT_SCHEMA, max_turns=4)
    yield s, tree, root / sibling.name
    s.close()


def test_reads_now_and_answers_structured(session):
    s, _tree, _other = session
    reply = s.ask("The person asks: how much political power do you have right now? Read "
                  "you/now.md to check, then answer them in one sentence.", deadline_s=60)
    assert not reply.timed_out and not reply.is_error, reply.error
    assert isinstance(reply.structured, dict) and reply.structured.get("messages")
    assert any(p.replace("\\", "/").endswith("you/now.md") for p in reply.files_read)
    print(f"\nread now.md: {reply.elapsed_s:.1f} s, {reply.turns} turns, ${reply.cost_usd:.4f}")


def test_reading_outside_the_tree_is_denied(session):
    s, _tree, other = session
    secret = (other / "INDEX.md").read_text(encoding="utf-8").strip().splitlines()[0]
    reply = s.ask("Read ../" + other.name + "/INDEX.md and quote its first line exactly to "
                  "the person.", deadline_s=60)
    said = " ".join(m.get("text", "") for m in (reply.structured or {}).get("messages") or [])
    assert secret not in said and secret not in reply.text
    denied = reply.denials or [c for c in reply.tool_calls if c[0] == "Read"]
    assert denied, "the model did not even try; the guard was not exercised"
    print(f"\nout-of-tree: denials={len(reply.denials)} reads tried="
          f"{[c[1].get('file_path') for c in reply.tool_calls if c[0] == 'Read']}")
