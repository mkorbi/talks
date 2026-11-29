"""Read-only views on Prometheus and Alertmanager."""

from __future__ import annotations

import re
from typing import Any

import httpx

WINDOW = re.compile(r"^\d{1,4}[smhd]$")


def check_window(window: str) -> str:
    if not WINDOW.match(window or ""):
        raise ValueError("window is a Prometheus duration such as 15m, 1h or 7d.")
    return window


class Prometheus:
    def __init__(self, url: str, alertmanager_url: str) -> None:
        self._p = httpx.AsyncClient(base_url=url.rstrip("/"), timeout=10)
        self._a = httpx.AsyncClient(base_url=alertmanager_url.rstrip("/"), timeout=10)

    async def query(self, q: str) -> list[dict[str, Any]]:
        r = await self._p.get("/api/v1/query", params={"query": q})
        r.raise_for_status()
        return r.json()["data"]["result"]

    async def query_range(self, q: str, start: int, end: int, step: int) -> list[dict[str, Any]]:
        r = await self._p.get("/api/v1/query_range", params={"query": q, "start": start, "end": end, "step": step})
        r.raise_for_status()
        return r.json()["data"]["result"]

    async def scalar(self, q: str) -> float | None:
        result = await self.query(q)
        if not result:
            return None
        value = float(result[0]["value"][1])
        return None if value != value else value  # NaN -> None

    async def by_label(self, q: str, label: str) -> dict[str, float]:
        out = {}
        for row in await self.query(q):
            v = float(row["value"][1])
            if v == v:
                out[row["metric"].get(label, "")] = v
        return out

    async def alerts(self, service: str) -> list[dict[str, Any]]:
        r = await self._a.get("/api/v2/alerts", params={"active": "true", "silenced": "false"})
        r.raise_for_status()
        out = []
        for a in r.json():
            labels = a.get("labels", {})
            if service in (labels.get("service"), labels.get("app"), labels.get("container")) or not service:
                out.append({
                    "alert": labels.get("alertname"),
                    "severity": labels.get("severity"),
                    "namespace": labels.get("namespace"),
                    "since": a.get("startsAt"),
                    "summary": a.get("annotations", {}).get("summary") or a.get("annotations", {}).get("description"),
                })
        return out
