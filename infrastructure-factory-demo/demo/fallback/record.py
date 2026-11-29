"""Record a command's terminal output as an asciinema v2 cast.

    record.py <out.cast> <title> -- <command...>

Runs the command in a pseudo-terminal (so it prints its colours), echoes it
live, and writes every output chunk with its time. Play it with play.py (or
asciinema play). Standard library only.
"""

from __future__ import annotations

import json
import os
import pty
import select
import subprocess
import sys
import time

COLS, ROWS = 110, 34


def main() -> int:
    if len(sys.argv) < 5 or sys.argv[3] != "--":
        sys.exit(__doc__)
    out, title, cmd = sys.argv[1], sys.argv[2], sys.argv[4:]
    master, slave = pty.openpty()
    env = {**os.environ, "COLUMNS": str(COLS), "LINES": str(ROWS), "TERM": "xterm-256color"}
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=slave, stderr=slave, env=env, close_fds=True)
    os.close(slave)
    start = time.time()
    with open(out, "w") as f:
        f.write(json.dumps({"version": 2, "width": COLS, "height": ROWS, "timestamp": int(start), "title": title,
                            "env": {"TERM": "xterm-256color", "SHELL": "/bin/bash"}}) + "\n")
        while True:
            ready, _, _ = select.select([master], [], [], 0.5)
            if ready:
                try:
                    data = os.read(master, 4096)
                except OSError:  # the command closed its terminal
                    break
                if not data:
                    break
                text = data.decode("utf-8", "replace")
                sys.stdout.write(text)
                sys.stdout.flush()
                f.write(json.dumps([round(time.time() - start, 3), "o", text]) + "\n")
            elif proc.poll() is not None:
                break
    return proc.wait()


if __name__ == "__main__":
    sys.exit(main())
