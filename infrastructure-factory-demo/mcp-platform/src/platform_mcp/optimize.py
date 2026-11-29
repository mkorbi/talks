"""The economics of the line: how the preview databases were used over a
window, and what they would have cost under other catalog defaults.

factory.metrics shows it (fleet, whatIf), and change.propose adds the same
projection to every proposed change of the catalog defaults, so the number on
the pull request comes from the platform, not from the agent's arithmetic.

Unit of capacity: one database for one day. Cost per unit is the fleet's daily
cost divided by the number of databases.
"""

from __future__ import annotations

import math
import statistics
import time
from dataclasses import dataclass
from typing import Any

import yaml

from .catalog import Catalog, money

STEP = 300  # seconds per utilization sample (5 minutes)
DEFAULTS_FILE = "platform/catalog/catalog-defaults.yaml"
UNITS = {"m": 60, "h": 3600, "d": 86400}
ALTERNATIVE_IDLE_MINUTES = (0, 15, 30, 60)


@dataclass
class Database:
    labels: dict[str, str]
    samples: list[float]

    @property
    def size(self) -> str:
        return self.labels.get("size", "S")

    @property
    def uses_default_size(self) -> bool:
        return self.labels.get("size_from") == "default"

    @property
    def utilization(self) -> float:
        return statistics.fmean(self.samples) if self.samples else 0.0

    @property
    def active_share(self) -> float:
        return sum(1 for v in self.samples if v > 0) / len(self.samples) if self.samples else 0.0


def on_fraction(samples: list[float], idle_minutes: int) -> float:
    """Share of time a database runs when it scales to zero after idle_minutes
    without activity (0: it always runs). It starts again on the next query."""
    if idle_minutes <= 0 or not samples:
        return 1.0
    tail = math.ceil(idle_minutes * 60 / STEP)
    last_active, running = -(10**9), 0
    for i, value in enumerate(samples):
        if value > 0:
            last_active = i
        if i - last_active <= tail:
            running += 1
    return running / len(samples)


def project(dbs: list[Database], catalog: Catalog, default_size: str, idle_minutes: int) -> dict[str, Any]:
    """Daily cost of the fleet if these defaults had applied. Databases whose
    request named a size keep it; the others get default_size."""
    total = sum(catalog.size_cost(default_size if db.uses_default_size else db.size) * on_fraction(db.samples, idle_minutes)
                for db in dbs)
    return {"defaultSize": default_size, "scaleToZeroAfterIdleMinutes": idle_minutes,
            "costPerUnitEur": money(total / len(dbs)) if dbs else None,
            "fleetCostPerDayEur": money(total)}


def defaults_of(catalog: Catalog) -> tuple[str, int]:
    d = catalog.postgres.get("defaults", {})
    return str(d.get("size", "S")), int(d.get("scaleToZeroAfterIdleMinutes", 0))


def window_seconds(window: str) -> int:
    return int(window[:-1]) * UNITS.get(window[-1], 1) if window[-1] in UNITS else int(window[:-1])


async def load(prom: Any, window: str) -> list[Database]:
    end = int(time.time())
    rows = await prom.query_range('factory_utilization_ratio{product="postgres"}',
                                  end - window_seconds(window), end, STEP)
    return [Database(r["metric"], [float(v) for _, v in r["values"]]) for r in rows]


def change_in_percent(before: str | None, after: str | None) -> str | None:
    if not before or not after or float(before) == 0:
        return None
    return f"{(float(after) - float(before)) / float(before) * 100:+.0f}%"


def report(dbs: list[Database], catalog: Catalog, window: str,
           what_if: dict[str, Any] | None = None) -> dict[str, Any]:
    size, idle = defaults_of(catalog)
    current = project(dbs, catalog, size, idle)
    on_default = [db for db in dbs if db.uses_default_size]
    out: dict[str, Any] = {
        "window": window,
        "unit": "one preview database for one day",
        "summary": {
            "databases": len(dbs),
            "usingDefaultSize": len(on_default),
            "idleMostOfTheTime": sum(1 for db in dbs if db.active_share < 0.1),
            "idleMostOfTheTimeOnDefaultSize": sum(1 for db in on_default if db.active_share < 0.1),
            "medianActiveShare": round(statistics.median(db.active_share for db in dbs), 3) if dbs else None,
        },
        "databases": sorted(({
            "environment": db.labels.get("environment"), "team": db.labels.get("team"),
            "size": db.size, "sizeFrom": db.labels.get("size_from"),
            "activeShare": round(db.active_share, 3), "utilization": round(db.utilization, 3),
        } for db in dbs), key=lambda d: d["activeShare"]),
        "currentDefaults": {
            "size": size, "scaleToZeroAfterIdleMinutes": idle, "file": DEFAULTS_FILE,
            "lines": {"size": f"size: {size}", "scaleToZeroAfterIdleMinutes": f"scaleToZeroAfterIdleMinutes: {idle}"},
        },
        "current": current,
    }
    # The common alternatives, so an agent compares data instead of guessing:
    # every size not above the current default, with and without scale to zero.
    current_cost = catalog.size_cost(size)
    sizes = [s for s in catalog.postgres["sizes"] if catalog.size_cost(s) <= current_cost]
    alternatives = [project(dbs, catalog, s, m) for s in sizes for m in ALTERNATIVE_IDLE_MINUTES]
    for a in alternatives:
        a["costPerUnitChange"] = change_in_percent(current["costPerUnitEur"], a["costPerUnitEur"])
    out["alternatives"] = sorted(alternatives, key=lambda a: float(a["costPerUnitEur"] or 0))
    if what_if:
        new_size = str(what_if.get("defaultSize") or size).upper()
        if new_size not in catalog.postgres["sizes"]:
            raise ValueError(f"defaultSize must be one of {', '.join(catalog.postgres['sizes'])}")
        new_idle = int(what_if.get("scaleToZeroAfterIdleMinutes", idle))
        projected = project(dbs, catalog, new_size, new_idle)
        out["projected"] = projected
        out["costPerUnitChange"] = change_in_percent(current["costPerUnitEur"], projected["costPerUnitEur"])
    return out


def defaults_from_file(content: str) -> tuple[str, int] | None:
    """The postgres defaults in a catalog-defaults.yaml (a ConfigMap)."""
    try:
        cm = yaml.safe_load(content)
        return defaults_of(Catalog(yaml.safe_load(cm["data"]["catalog.yaml"])))
    except Exception:
        return None
