"""The live benchmark (#572); the same as ``hoi4-harness bench-live``. See
src/hoi4_harness/bench_live.py (USAGE) and docs/benchmark.md."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness import bench_live  # noqa: E402

if __name__ == "__main__":
    sys.exit(bench_live.main())
