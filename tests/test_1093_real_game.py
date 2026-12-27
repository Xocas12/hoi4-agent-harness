"""#1093 on the real game's own files: the English table and the ``.gui`` container index give
what the old readers give (tests/before_1093.py), key for key and in the same order, with the
generated-files cache off, empty and filled, and a filled cache opens no localisation or
``.gui`` file.

Opt-in: it reads the game's install (never writes there) and takes a minute or two with a
total conversion.

    HOI4_REAL_FILES=1
    HOI4_GAME_DIR      the game's install folder
    HOI4_REAL_MODS     optional: mod folders in load order, separated as PATH is

The cache used is the test run's own folder.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
from pathlib import Path
from types import SimpleNamespace

import pytest

import before_1093 as before
from hoi4_harness import gencache
from hoi4_harness.identifiers import Playset
from hoi4_harness.modcontext import catalog as C
from hoi4_harness.modcontext import script as S
from hoi4_harness.modcontext import surface as SF
from hoi4_harness.modcontext.catalog import SurfaceCatalog
from hoi4_harness.modcontext.surface import ModContext
from test_1005_real_game import Opened

GAME = os.environ.get("HOI4_GAME_DIR", "")
MODS = [m for m in os.environ.get("HOI4_REAL_MODS", "").split(os.pathsep) if m]

pytestmark = pytest.mark.skipif(
    not (os.environ.get("HOI4_REAL_FILES") and GAME and Path(GAME, "common").is_dir()),
    reason="needs HOI4_REAL_FILES=1 and HOI4_GAME_DIR (see the module's docstring)")


def mark(pairs) -> str:
    return hashlib.sha256(json.dumps(pairs).encode("utf-8")).hexdigest()[:16]


def boxes(found: dict) -> list:
    return [[name, box.name, box.file, list(box.elements.items()), [list(t) for t in box.texts]]
            for name, box in found.items()]


def container_names(playset) -> list:
    """Every name a ``containerWindowType`` block of the playset carries, read here with the
    parser alone."""
    names: list = []

    def visit(nodes) -> None:
        for key, _op, value in nodes:
            if isinstance(value, list):
                if (key or "").lower() == "containerwindowtype":
                    name = S.text(value, "name")
                    if name is not None:
                        names.append(name)
                visit(value)

    for path in playset.layered("interface", "*.gui"):
        visit(S.parse(path.read_text(encoding="utf-8-sig", errors="replace")))
    return sorted(set(names))


@pytest.fixture(scope="module")
def answers(tmp_path_factory):
    """The old readers' answers, then the new ones with the cache off, empty and filled."""
    cache = tmp_path_factory.mktemp("gencache-1093")
    was_off, was_dir = os.environ.get(gencache.ENV_OFF), os.environ.get(gencache.ENV_DIR)
    os.environ.pop(gencache.ENV_OFF, None)
    os.environ[gencache.ENV_DIR] = str(cache)
    playset = Playset.from_paths(Path(GAME), [Path(m) for m in MODS])
    rng = random.Random(1093)
    raw = lambda value: value  # noqa: E731
    out: dict = {"was": {}, "off": {}, "cold": {}, "warm": {}, "reads": {}}
    try:
        whole = before.english(playset, None, clean=raw)
        keys = list(whole)
        windows = container_names(playset)
        key_sets = [set(rng.sample(keys, size)) | {"no_such_key_1093"}
                    for size in (1, 3, 20, 300, 5000) for _ in range(2)]
        window_sets = [set(windows)] + [set(rng.sample(windows, min(size, len(windows))))
                                        | {"no_such_window_1093"} for size in (1, 2, 5, 40) for _ in range(2)]
        out["sizes"] = (len(keys), len(windows))
        out["was"]["whole"] = mark(list(whole.items()))
        out["was"]["clean"] = mark(list(before.english(playset, None).items()))
        for n, wanted in enumerate(key_sets):
            out["was"][f"keys {n}"] = mark(list(before.english(playset, wanted).items()))
            out["was"][f"raw {n}"] = mark(list(before.english(playset, wanted, clean=raw).items()))
            out["was"][f"names {n}"] = mark(sorted(before.names({}, playset, set(wanted)).items()))
        for n, wanted in enumerate(window_sets):
            out["was"][f"gui {n}"] = mark(boxes(before.gui_containers(playset, wanted)))
            out["was"][f"kept {n}"] = mark(sorted(boxes(before.containers({}, playset, set(wanted)))))

        def new(leg: str) -> None:
            got = out[leg]
            got["whole"] = mark(list(SF.english(playset, None, clean=raw).items()))
            got["clean"] = mark(list(SF.english(playset, None).items()))
            for n, wanted in enumerate(key_sets):
                got[f"keys {n}"] = mark(list(SF.english(playset, wanted).items()))
                got[f"raw {n}"] = mark(list(SF.english(playset, wanted, clean=raw).items()))
                ctx = ModContext(SimpleNamespace(playset=playset))
                got[f"names {n}"] = mark(sorted(ctx.names(set(wanted)).items()))
            for n, wanted in enumerate(window_sets):
                got[f"gui {n}"] = mark(boxes(C.gui_containers(playset, wanted)))
                cat = SurfaceCatalog(ModContext(SimpleNamespace(playset=playset)))
                got[f"kept {n}"] = mark(sorted(boxes(cat.containers(set(wanted)))))

        os.environ[gencache.ENV_OFF] = "0"
        SF._ENGLISH.drop()
        new("off")
        os.environ.pop(gencache.ENV_OFF, None)
        with Opened([GAME, *MODS]) as opened:
            for leg in ("cold", "warm"):
                SF._ENGLISH.drop()             # a new process: no table open, the bundles from disk
                gencache.flush()
                gencache._BUNDLES.clear()
                _none, seen = opened.during(lambda leg=leg: new(leg))
                out["reads"][leg] = [p for p in seen if p.endswith((".yml", ".gui"))]
    finally:
        SF._ENGLISH.drop()
        for key, value in ((gencache.ENV_OFF, was_off), (gencache.ENV_DIR, was_dir)):
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    print(f"\n#1093 real game: {out['sizes'][0]} English keys, {out['sizes'][1]} window names; "
          f"localisation and .gui files opened: {len(out['reads']['cold'])} with an empty cache, "
          f"{len(out['reads']['warm'])} with a filled one")
    return out


@pytest.mark.parametrize("leg", ["off", "cold", "warm"])
def test_1093_real_every_answer_is_the_old_reader_s(leg, answers):
    assert answers["sizes"][0] > 1000 and answers["sizes"][1] > 100
    assert answers[leg] == answers["was"], leg


def test_1093_real_an_empty_cache_opens_each_file_once_and_a_filled_one_none(answers):
    cold = answers["reads"]["cold"]
    assert cold and len(cold) == len(set(cold))
    assert answers["reads"]["warm"] == []
