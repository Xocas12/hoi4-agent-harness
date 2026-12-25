"""Map hoi4.exe's player commands, read-only (docs/llm-control-design.md).

    python scripts/hoi4_command_map.py "<install>/hoi4.exe"                 # summary
    python scripts/hoi4_command_map.py "<install>/hoi4.exe" --json out.json # the whole map
    python scripts/hoi4_command_map.py "<install>/hoi4.exe" --recipe        # the DLL post recipe

Reads the file and prints which CCommand classes exist, where each one's vtable is, and which of
them the game's own AI posts. Standard library only; the executable is opened for reading and
nothing is written except the --json file you name.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness import cmdmap  # noqa: E402


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 2
    out = None
    if "--json" in argv:
        i = argv.index("--json")
        out = Path(argv[i + 1])
        del argv[i:i + 2]
    if "--recipe" in argv:
        argv.remove("--recipe")
        recipe = cmdmap.post_recipe(Path(argv[0]).read_bytes())
        print(json.dumps(recipe, indent=1, default=lambda v: v))
        return 0
    result = cmdmap.command_map(Path(argv[0]).read_bytes())
    if out is not None:
        out.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    classes = result["classes"]
    ai = [n for n, c in classes.items() if "ai" in c["posted_by"]]
    summary = {
        "image": result["image"],
        "post": result["post"],
        "classes": len(classes),
        "posted_by_ai": len(ai),
        "posted_by_session_only": sum(1 for c in classes.values() if c["posted_by"] == ["session"]),
        "not_attributed": sum(1 for c in classes.values() if not c["posted_by"]),
    }
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
