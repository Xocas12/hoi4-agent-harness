"""Where the files beside the package are: the mod, the command DLL's source, live_setup.py (#1054).

A wheel carries them under ``hoi4_harness/_bundle`` (pyproject.toml); in a checkout they are at the
repository root, two folders up from the package.
"""

from __future__ import annotations

from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
#: The folder that holds the package (``src`` or ``site-packages``): for a child's PYTHONPATH.
SRC = PACKAGE.parent


def root(package: Path = PACKAGE) -> Path:
    """The folder that holds ``mod/`` and ``scripts/``."""
    carried = Path(package) / "_bundle"
    return carried if carried.is_dir() else Path(package).parents[1]
