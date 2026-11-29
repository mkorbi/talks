"""The platform agent service: Alertmanager calls POST /alerts.

Each firing alert starts one agent run in the background (Alertmanager does not
wait for it). An alert is handled once until it resolves, so Alertmanager's
repeats never open a second rollback PR.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections import deque
from datetime import datetime, timezone
from typing import Any

import uvicorn
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Route

from agent_kit.isolation import wait_until_isolated

from .agent import PlatformAgent, RunResult

log = logging.getLogger("platform-agent")

RUNS = Counter("factory_agent_runs", "Agent runs by agent and outcome.", ["agent", "outcome"])
TIME_TO_PROPOSAL = Histogram(
    "factory_time_to_rollback_proposal_seconds",
    "Seconds from the alert starting to the platform agent's rollback pull request.",
    buckets=(15, 30, 45, 60, 90, 120, 180, 300, 600))
for _o in ("proposed", "no_change", "error"):
    RUNS.labels(agent="platform-agent", outcome=_o)


class Handler:
    """Decides which alerts start a run and keeps the recent runs."""

    def __init__(self, agent: PlatformAgent | None):
        self.agent = agent
        self.handled: set[str] = set()
        self.tasks: set[asyncio.Task] = set()
        self.recent: deque[dict[str, Any]] = deque(maxlen=20)

    def accept(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        """Firing alerts not handled yet; resolved alerts may fire again later."""
        new = []
        for alert in payload.get("alerts", []):
            fp = alert.get("fingerprint") or json.dumps(alert.get("labels", {}), sort_keys=True)
            if alert.get("status") == "resolved":
                self.handled.discard(fp)
            elif fp not in self.handled:
                self.handled.add(fp)
                new.append(alert)
        return new

    def start(self, alert: dict[str, Any]) -> None:
        task = asyncio.create_task(self.run(alert))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def run(self, alert: dict[str, Any]) -> None:
        labels = alert.get("labels", {})
        log.info(json.dumps({"event": "alert", "alert": labels.get("alertname"),
                             "namespace": labels.get("namespace"), "startsAt": alert.get("startsAt")}))
        result: RunResult = await self.agent.handle(alert)
        RUNS.labels(agent="platform-agent", outcome=result.outcome).inc()
        if result.pr_url and alert.get("startsAt"):
            started = datetime.fromisoformat(alert["startsAt"].replace("Z", "+00:00"))
            TIME_TO_PROPOSAL.observe((datetime.now(timezone.utc) - started).total_seconds())
        record = {"event": "run", "alert": labels.get("alertname"), "namespace": labels.get("namespace"),
                  "outcome": result.outcome, "pr": result.pr_url, "turns": result.turns, "attempts": result.attempts,
                  "calls": [{k: c.get(k) for k in ("tool", "verdict", "error", "refused") if c.get(k)}
                            for c in result.calls],
                  "final": result.final[:400], "traceId": result.trace_id}
        self.recent.appendleft(record)
        log.info(json.dumps(record))


def build_app(handler: Handler) -> Starlette:
    async def alerts(request: Request) -> Response:
        payload = await request.json()
        new = handler.accept(payload)
        for alert in new:
            handler.start(alert)
        return JSONResponse({"accepted": len(new)})

    async def runs(_: Request) -> Response:
        return JSONResponse(list(handler.recent))

    async def metrics(_: Request) -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    async def healthz(_: Request) -> Response:
        return PlainTextResponse("ok")

    return Starlette(routes=[Route("/alerts", alerts, methods=["POST"]), Route("/runs", runs),
                             Route("/metrics", metrics), Route("/healthz", healthz)])


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    provider = TracerProvider(resource=Resource.create({"service.name": "platform-agent"}))
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    # Serve (and become ready) only once the NetworkPolicy isolates this pod.
    asyncio.run(wait_until_isolated())
    agent = PlatformAgent(
        gateway_url=os.environ.get("GATEWAY_URL", "http://agentgateway.factory-platform.svc.cluster.local:8080"),
        key=os.environ["AGENT_KEY"],
        model=os.environ.get("MODEL", "factory-agent"),
        max_turns=int(os.environ.get("MAX_TURNS", "8")),
    )
    uvicorn.run(build_app(Handler(agent)), host="0.0.0.0", port=int(os.environ.get("PORT", "8080")),
                log_level="warning")


if __name__ == "__main__":
    main()
