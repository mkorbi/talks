"""Write 7 days of seeded utilization as OpenMetrics, for promtool's backfill.

    generate.py fleet.yaml [days] > seed.om

One sample per database and 5-minute slot: the share of the slot with active
queries. Each value depends only on the database and the slot's absolute time
(a hash, no random state), so loading again later adds identical samples for
the overlapping slots, which Prometheus de-duplicates.
"""

from __future__ import annotations

import hashlib
import sys
import time

import yaml

STEP = 300  # seconds


def noise(*parts: object) -> float:
    """Deterministic uniform value in [0, 1) for these parts."""
    digest = hashlib.sha256("/".join(map(str, parts)).encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


def work_hours(ts: int, offset: int) -> bool:
    local = time.gmtime(ts + offset * 3600)
    return local.tm_wday < 5 and 9 <= local.tm_hour < 18


def utilization(profile: str, name: str, ts: int, offset: int) -> float:
    r = noise(name, ts)
    if profile == "load-test":    # load tests through the working day, some nightly runs
        p = 0.75 if work_hours(ts, offset) else 0.08
        return round(0.4 + 0.6 * noise(name, ts, "load"), 2) if r < p else 0.0
    if profile == "workday":      # a developer clicking through the preview during the day
        p = 0.3 if work_hours(ts, offset) else 0.01
        return round(0.1 + 0.3 * noise(name, ts, "load"), 2) if r < p else 0.0
    if profile == "ci":           # integration tests on every push, a few minutes each
        p = 0.07 if work_hours(ts, offset) else 0.01
        return round(0.2 + 0.5 * noise(name, ts, "load"), 2) if r < p else 0.0
    if profile == "forgotten":    # created once, almost never used again
        return 0.15 if r < 0.004 else 0.0
    raise ValueError(f"unknown profile {profile}")


def main() -> None:
    fleet = yaml.safe_load(open(sys.argv[1]))
    days = int(sys.argv[2]) if len(sys.argv) > 2 else 7
    offset = int(fleet.get("timezone_offset_hours", 0))
    end = int(time.time()) // STEP * STEP - STEP  # the last complete slot
    start = end - days * 86400
    out = sys.stdout
    out.write("# HELP factory_utilization_ratio Share of time a preview environment or its database was in use.\n")
    out.write("# TYPE factory_utilization_ratio gauge\n")
    for db in fleet["databases"]:
        env = db["environment"]
        labels = (f'database="{env}-db",environment="{env}",product="postgres",size="{db["size"]}",'
                  f'size_from="{db["sizeFrom"]}",source="seed",team="{db["team"]}"')
        for ts in range(start, end + 1, STEP):
            out.write(f"factory_utilization_ratio{{{labels}}} {utilization(db['profile'], env, ts, offset)} {ts}\n")
    out.write("# EOF\n")


if __name__ == "__main__":
    main()
