"""Self-test for the reviewer hook. Run: python .claude/hooks/test_check_only.py
Lives outside tests/ on purpose: it guards agent tooling, not the harness."""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from check_only import check  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


def bash(cmd: str) -> dict:
    return {"tool_name": "Bash", "tool_input": {"command": cmd}}


def skill_block(name: str) -> str:
    text = (ROOT / ".claude/skills" / name / "SKILL.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```bash\n(.*?)```", text, re.S)
    block = next(b for b in blocks if "ruff" in b or "hoi4-harness" in b)
    return block.replace("<repo root>", "C:/dev/hoi4-agentic")


ALLOW = [
    bash(".venv/Scripts/ruff check src tests"),
    bash("unset HOI4_LLM_PROVIDER ANTHROPIC_API_KEY; .venv/Scripts/pytest -q -p no:cacheprovider"),
    bash("git diff --name-only origin/main...HEAD -- src/hoi4_harness/types.py"),
    bash('grep -rnE "^\\s*(import|from) (anthropic|openai)\\b" src | grep -v "agent/llm/"'),
    bash(skill_block("verify-code")),
    bash(skill_block("verify-offline-run")),
    bash(skill_block("verify-cost")),
    {"tool_name": "Edit", "tool_input": {"file_path": "C:\\dev\\x\\docs\\agentic\\lessons.md"}},
    {"tool_name": "Read", "tool_input": {"file_path": "src/hoi4_harness/env.py"}},
]

BLOCK = [
    bash("ruff check --fix src"),
    bash("hoi4-harness play --provider anthropic --turns 3"),
    bash("HOI4_LLM_PROVIDER=openai hoi4-harness play"),
    bash("hoi4-harness play --adapter input"),
    bash("pytest tests/live -q"),
    bash("echo x > src/hoi4_harness/types.py"),
    bash("git commit -am x"),
    bash("git push origin HEAD"),
    bash("rm -rf src"),
    bash('python -c "open(1)"'),
    bash("sed -i s/a/b/ src/x.py"),
    bash("cat x | sh"),
    bash("echo $(rm -rf .)"),
    bash("gh workflow run live-model.yml"),
    {"tool_name": "Edit", "tool_input": {"file_path": "C:\\dev\\x\\src\\hoi4_harness\\env.py"}},
    {"tool_name": "Write", "tool_input": {"file_path": "tests/test_new.py"}},
]

PLAN_OK = {"tool_name": "Write", "tool_input": {"file_path": "C:\\dev\\x\\docs\\agentic\\runs\\r1\\plan.md"}}
PLAN_BAD = {"tool_name": "Write", "tool_input": {"file_path": "C:\\dev\\x\\src\\hoi4_harness\\env.py"}}

failures = [f"should allow, blocked ({check(d)}): {d}" for d in ALLOW if check(d)]
failures += [f"should block, allowed: {d}" for d in BLOCK if not check(d)]
if check(PLAN_OK, "planner"):
    failures.append("planner should write its plan")
if not check(PLAN_BAD, "planner") or not check(PLAN_OK, "reviewer"):
    failures.append("planner/reviewer write scopes leak")
print("\n".join(failures) or f"check_only: PASS ({len(ALLOW)} allowed, {len(BLOCK)} blocked, 3 scope cases)")
sys.exit(1 if failures else 0)
