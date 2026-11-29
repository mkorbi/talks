"""The optimizer (Act III): one run per Kubernetes Job, nightly in real life,
on demand from make act3. goose (AAIF) runs /app/recipe.yaml, which loads the
improve-the-line skill from the workspace.

It improves the line, the catalog defaults every future request is built on,
never a single request. Its only tools are factory.metrics, change.propose and
catalog.list_products through agentgateway; the change is a pull request that
the platform team approves. Prints one JSON line with the result and exits 0
when it proposed a change or found nothing to improve, 1 on errors.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys

from agent_kit.goose import RunResult, run_recipe
from agent_kit.isolation import wait_until_isolated
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

RECIPE = os.environ.get("RECIPE", "/app/recipe.yaml")
WORKSPACE = os.environ.get("WORKSPACE", "/app/workspace")


def record(result: RunResult) -> dict:
    effect = (result.proposal or {}).get("projectedEffect")
    return {"event": "run", "agent": "optimizer-agent", "outcome": result.outcome, "pr": result.pr_url,
            "projectedEffect": effect, "turns": result.turns, "attempts": result.attempts,
            "calls": [{k: c.get(k) for k in ("tool", "verdict", "error", "refused") if c.get(k)} for c in result.calls],
            "final": result.final[:400], "traceId": result.trace_id}


async def run() -> RunResult:
    await wait_until_isolated()  # fail closed: start only once the NetworkPolicy is in force
    with trace.get_tracer("optimizer").start_as_current_span("optimizer nightly run") as span:
        span.set_attribute("factory.agent", "optimizer-agent")
        result = await run_recipe(
            RECIPE, WORKSPACE,
            os.environ.get("GATEWAY_URL", "http://agentgateway.factory-platform.svc.cluster.local:8080"),
            os.environ["AGENT_KEY"], os.environ.get("MODEL", "factory-agent"),
            max_turns=int(os.environ.get("MAX_TURNS", "12")))
        result.trace_id = format(span.get_span_context().trace_id, "032x")
        span.set_attribute("factory.outcome", result.outcome)
        if result.pr_url:
            span.set_attribute("factory.pr", result.pr_url)
    return result


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    provider = TracerProvider(resource=Resource.create({"service.name": "optimizer-agent"}))
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    try:
        result = asyncio.run(run())
    except RuntimeError as e:  # not isolated: do nothing at all
        result = RunResult(outcome="error", final=str(e))
    print(json.dumps(record(result)), flush=True)
    provider.shutdown()  # flush the trace before the Job's pod ends
    sys.exit(1 if result.outcome == "error" else 0)


if __name__ == "__main__":
    main()
