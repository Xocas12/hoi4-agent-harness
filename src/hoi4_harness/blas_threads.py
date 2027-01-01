"""One BLAS thread, asked for before numpy is loaded (#1410).

numpy's wheels bring OpenBLAS, and OpenBLAS sets aside a work buffer of about 32 MB for every
thread it may use, one per logical processor, at the moment it is loaded. On a PC with 16 that
is about 480 MB of committed memory in every process that imports numpy, whether or not the
process ever calls BLAS: ``import numpy`` alone took a fresh interpreter from 8 MB of private
bytes to 499 MB there, and to 17 MB with one thread.

The harness never calls BLAS. It uses numpy for the save's brace index (adapters/saveindex.py),
the map modes and the micro model's arrays: sums, sorts and searches, which run in numpy's own
loops on the calling thread, as fast with one BLAS thread as with sixteen. But a play-ai
session with four LLM countries has ten processes that load numpy (each responder, each
responder's save worker, the session itself and the chat overlay), so the buffers nobody used
were about 4.8 GB of the PC's commit limit, held beside the game.

``limit()`` gives ``OPENBLAS_NUM_THREADS`` the value ``1`` in this process's environment,
unless it already has one: whoever wants BLAS threads in a harness process sets the variable,
and it stands. The package calls ``limit()`` before anything else (``hoi4_harness/__init__.py``),
so the variable is in place before the first numpy import on every way into the harness, and
the processes a harness process starts inherit it.

OpenBLAS reads the variable once, when it is loaded. A process that had numpy loaded before
the harness keeps the threads it has: nothing is changed there.
"""

from __future__ import annotations

import os
from collections.abc import MutableMapping

#: The variable OpenBLAS reads when it is loaded: how many threads it may use.
ENV = "OPENBLAS_NUM_THREADS"
#: What the harness asks for where nobody has said.
ONE = "1"


def limit(environ: MutableMapping[str, str] | None = None) -> bool:
    """Ask for one BLAS thread, unless ``ENV`` already has a value in ``environ`` (this
    process's environment when None). True when this call set it."""
    environ = os.environ if environ is None else environ
    if (environ.get(ENV) or "").strip():
        return False
    environ[ENV] = ONE
    return True
