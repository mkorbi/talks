"""Replay a recorded act in this terminal (asciinema v2 cast).

    play.py <file.cast> [--speed 1.0] [--idle 2.0]

Pauses longer than --idle seconds are shortened to it, so waiting for the
local model does not stall the stage. Press Ctrl-C to stop. Standard library.
"""

from __future__ import annotations

import argparse
import json
import sys
import time


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cast")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--idle", type=float, default=2.0)
    args = ap.parse_args()
    with open(args.cast) as f:
        header = json.loads(f.readline())
        events = [json.loads(line) for line in f if line.strip()]
    sys.stdout.write(f"\033[2m-- recording: {header.get('title', args.cast)} --\033[0m\n")
    last = 0.0
    try:
        for t, kind, data in events:
            if kind != "o":
                continue
            time.sleep(min(t - last, args.idle) / args.speed)
            last = t
            sys.stdout.write(data)
            sys.stdout.flush()
    except KeyboardInterrupt:
        pass
    sys.stdout.write("\033[0m\n")


if __name__ == "__main__":
    main()
