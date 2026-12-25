"""Print the colour of the screen pixel under the mouse (for the event-window probe).

    PYTHONPATH=src python scripts/sample_pixel.py --wait 5

Aim the mouse at the pixel while the window is open; after the wait it prints ``x,y`` and
``r,g,b``. Reads one pixel; sends no input and never touches the game
(docs/live-session.md section 14c).
"""

from __future__ import annotations

import argparse
import time


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wait", type=float, default=5.0, help="seconds to aim (default 5)")
    args = parser.parse_args()
    try:
        import mss
    except ImportError:
        print("pip install 'hoi4-agent-harness[screen]' first")
        return 1
    from hoi4_harness.adapters.window import pointer_position

    time.sleep(args.wait)
    where = pointer_position()
    if where is None:
        print("the pointer's position can only be read on Windows")
        return 1
    x, y = where
    with mss.mss() as sct:
        pixel = sct.grab({"left": x, "top": y, "width": 1, "height": 1}).pixel(0, 0)
    print(f"x,y = {x},{y}   rgb = {pixel[0]},{pixel[1]},{pixel[2]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
