"""Reading TOML on every Python the harness supports.

``tomllib`` is in the standard library from Python 3.11; the harness declares 3.10. On 3.10 a
TOML profile used to die with ``ModuleNotFoundError: No module named 'tomllib'`` (#689). Here it
loads through ``tomli`` when that is installed (the same parser, as a package), and otherwise
fails with a sentence that says what to do.
"""

from __future__ import annotations

import sys


class TomlUnavailable(ValueError):
    """This Python cannot read TOML."""


def loads(text: str) -> dict:
    try:
        import tomllib as parser
    except ImportError:
        try:
            import tomli as parser
        except ImportError:
            version = ".".join(str(part) for part in sys.version_info[:2])
            raise TomlUnavailable(
                f"a .toml file needs Python 3.11 or newer, or the tomli package on Python {version} "
                "(pip install tomli); the same settings can also be given as a .json file") from None
    return parser.loads(text)
