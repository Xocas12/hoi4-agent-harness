"""``world/nuclear.md`` in the world tree (#818); the page itself is ``nuclear.page``. A module of
its own so that importing ``nuclear`` (perception, world_news) never imports world_file."""

from __future__ import annotations

from . import world_file
from .nuclear import nuclear_page

world_file.register_page("world/nuclear.md", nuclear_page)
