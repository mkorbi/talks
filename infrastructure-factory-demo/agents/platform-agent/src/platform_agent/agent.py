"""The platform agent's job for one alert: goose (AAIF) runs the recipe in
/app/recipe.yaml, which loads the roll-back-a-bad-deploy skill from the
workspace. goose reaches the model and the platform tools only through
agentgateway, with the platform-agent key; it can read signals and propose a
pull request that a human approves, nothing more.
"""

from __future__ import annotations

import os
from typing import Any

from agent_kit.goose import RunResult, run_recipe
from opentelemetry import trace
from opentelemetry.propagate import inject

tracer = trace.get_tracer("platform-agent")
RECIPE = os.environ.get("RECIPE", "/app/recipe.yaml")
WORKSPACE = os.environ.get("WORKSPACE", "/app/workspace")


def alert_prompt(alert: dict[str, Any]) -> str:
    """One line: goose renders recipe parameters into the YAML before parsing
    it, so a line break would end the indented prompt block."""
    labels = alert.get("labels", {})
    annotations = alert.get("annotations", {})
    return " ".join([
        f"Alert {labels.get('alertname')} is firing since {alert.get('startsAt')}.",
        f"Service: {labels.get('service', 'unknown')}, environment: {labels.get('environment', 'unknown')}, "
        f"namespace: {labels.get('namespace', 'unknown')}, severity: {labels.get('severity', 'unknown')}.",
        f"Summary: {annotations.get('summary', '')}",
        "Find the change that caused it and propose its rollback.",
    ])


class PlatformAgent:
    def __init__(self, gateway_url: str, key: str, model: str, max_turns: int = 12):
        self.gateway_url, self.key, self.model, self.max_turns = gateway_url, key, model, max_turns

    async def handle(self, alert: dict[str, Any]) -> RunResult:
        labels = alert.get("labels", {})
        with tracer.start_as_current_span("platform-agent handle alert") as span:
            span.set_attribute("factory.agent", "platform-agent")
            span.set_attribute("alert.name", labels.get("alertname", ""))
            span.set_attribute("alert.namespace", labels.get("namespace", ""))
            span.set_attribute("gen_ai.request.model", self.model)
            carrier: dict[str, str] = {}
            inject(carrier)
            result = await run_recipe(RECIPE, WORKSPACE, self.gateway_url, self.key, self.model,
                                      params={"alert": alert_prompt(alert)}, max_turns=self.max_turns,
                                      traceparent=carrier.get("traceparent"))
            result.trace_id = format(span.get_span_context().trace_id, "032x")
            span.set_attribute("factory.outcome", result.outcome)
            span.set_attribute("factory.tool_calls", ",".join(c["tool"] for c in result.calls))
            if result.pr_url:
                span.set_attribute("factory.pr", result.pr_url)
        return result
