"""Game days per wall second, read from one or more game.log files: what an A/B run on the rig
compares (#1191). Read only.

    python scripts/log_speed.py full.log small.log --from 1936.2.1 --to 1936.8.1

Each line carries the wall clock and the game's hour. Time between two lines counts only while the
date moved and no gap is longer than ``--gap`` seconds, so a pause or a menu is left out. The first
file is the one the others are compared with. A difference under a few percent is noise: repeat
each run, in the order A B B A.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date

_LINE = re.compile(r"^\[(\d\d):(\d\d):(\d\d)\]\[(\d{4})\.(\d{1,2})\.(\d{1,2})\.(\d{1,2})\]")


def day(text: str) -> date:
    y, m, d = (int(x) for x in text.split(".")[:3])
    return date(y, m, d)


def rate(lines, start: date | None = None, end: date | None = None, gap: float = 60.0) -> dict:
    """``{"days", "wall_s", "days_per_s", "left_out_s"}`` over the lines between the two dates."""
    last = None
    days = wall = left_out = 0.0
    for line in lines:
        m = _LINE.match(line)
        if not m:
            continue
        hh, mm, ss, y, mo, d, hour = map(int, m.groups())
        try:
            when = date(y, mo, d)
        except ValueError:                  # the game has no 29 February; a log may
            continue
        if (start and when < start) or (end and when > end):
            continue
        now = (hh * 3600 + mm * 60 + ss, when.toordinal() + hour / 24)
        if last is None or now[1] < last[1]:            # the first line, or a load back in time
            last = now
        elif now[1] > last[1]:
            took = (now[0] - last[0]) % 86400
            if took <= gap:
                days, wall = days + now[1] - last[1], wall + took
            else:
                left_out += took
            last = now
    return {"days": round(days, 1), "wall_s": wall, "left_out_s": left_out,
            "days_per_s": round(days / wall, 3) if wall else None}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("logs", nargs="+")
    p.add_argument("--from", dest="start", type=day)
    p.add_argument("--to", dest="end", type=day)
    p.add_argument("--gap", type=float, default=60.0, help="the longest wall gap that counts (s)")
    args = p.parse_args(argv)
    first = None
    for n, path in enumerate(args.logs):
        with open(path, encoding="utf-8", errors="replace") as handle:
            got = rate(handle, args.start, args.end, args.gap)
        first = got["days_per_s"] if n == 0 else first
        versus = (f", {got['days_per_s'] / first - 1:+.1%} against the first"
                  if n and got["days_per_s"] and first else "")
        print(f"{path}: {got['days_per_s']} days/s ({got['days']} days in {got['wall_s']:.0f} s, "
              f"{got['left_out_s']:.0f} s of pauses left out){versus}")
    return 0 if first else 1


if __name__ == "__main__":
    sys.exit(main())
