"""Make the folder a player downloads: Install.cmd, the installer and the built package, zipped.

    python scripts/make_release.py [--out dist]

Nothing is published: the zip is written to ``--out`` for the owner to attach or hand over.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
READ_ME = """HOI4 vs AI

1. Install Hearts of Iron IV from Steam and start it once. In Settings > Video pick borderless or
   windowed.
2. Install Claude Code (https://claude.com/claude-code) and sign in once with your Claude account.
3. Double-click Install.cmd. Read anything it marks PROBLEM and fix it.
4. Double-click "Play HOI4 vs AI" on your desktop.
"""


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=ROOT / "dist")
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        done = subprocess.run([sys.executable, "-m", "pip", "wheel", "--quiet", "--no-deps",
                               "-w", tmp, str(ROOT)])
        if done.returncode:
            return done.returncode
        wheel = next(Path(tmp).glob("hoi4_agent_harness-*.whl"))
        target = a.out / (wheel.name.rsplit("-", 3)[0].replace("_", "-") + "-windows.zip")
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(ROOT / "Install.cmd", "Install.cmd")
            z.write(ROOT / "scripts" / "install.ps1", "scripts/install.ps1")
            z.write(wheel, wheel.name)
            z.write(ROOT / "LICENSE", "LICENSE")
            z.writestr("READ ME FIRST.txt", READ_ME.replace("\n", "\r\n"))
    print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
