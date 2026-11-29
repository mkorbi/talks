"""Factory metrics. Counters are updated by the tools; cost, capacity and
time to usable capacity come from a watcher over the catalog requests."""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

PRODUCTS = ("postgres", "preview")
OUTCOMES = ("allowed", "denied", "invalid", "error")
POLICIES = ("budget-ceiling", "region-eu-only", "team-binding")  # contract errors count as outcome "invalid"

REQUESTS = Counter("factory_requests", "Catalog requests by product, team and outcome.",
                   ["product", "team", "outcome"])
POLICY_DENIALS = Counter("factory_policy_denials", "Requests denied, by policy.", ["policy"])
TTUC = Histogram("factory_time_to_usable_capacity_seconds",
                 "Seconds from request to usable capacity (readyAt - requestedAt).", ["product"],
                 buckets=(5, 10, 15, 20, 25, 30, 40, 50, 60, 90, 120, 180, 300, 600, 1200))
COST = Gauge("factory_cost_per_day_eur", "Daily cost of active catalog requests in EUR.", ["team", "product"])
BUDGET = Gauge("factory_team_budget_eur", "Daily budget per team in EUR (budget-ceiling policy).", ["team"])
UNITS = Gauge("factory_capacity_units", "Active catalog requests (units of capacity).", ["team", "product"])
KNOWN_SERIES: set[tuple[str, str]] = set()  # (team, product) pairs with a cost series

TOOL_CALLS = Counter("factory_tool_calls", "MCP tool calls by tool, calling identity and outcome.",
                     ["tool", "identity", "outcome"])


def init_series(teams: list[str]) -> None:
    """Create every known series at 0, so increase() also counts the first event."""
    for team in teams:
        for product in PRODUCTS:
            for outcome in OUTCOMES:
                REQUESTS.labels(product=product, team=team, outcome=outcome)
            if (team, product) not in KNOWN_SERIES:
                KNOWN_SERIES.add((team, product))
                COST.labels(team=team, product=product).set(0)
                UNITS.labels(team=team, product=product).set(0)
    for policy in POLICIES:
        POLICY_DENIALS.labels(policy=policy)
    for product in PRODUCTS:
        TTUC.labels(product=product)
