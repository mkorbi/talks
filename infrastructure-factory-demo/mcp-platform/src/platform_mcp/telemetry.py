"""Every tool call becomes a span that carries the calling agent's identity.

agentgateway authenticates the agent and forwards its identity in a header; it
also propagates the trace context, so gateway and server spans form one trace.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Iterator, Mapping

from opentelemetry import trace
from opentelemetry.propagate import extract
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span, Status, StatusCode

from .metrics import TOOL_CALLS

tracer = trace.get_tracer("platform-mcp")


def setup(service_name: str = "platform-mcp") -> None:
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    global tracer
    tracer = trace.get_tracer("platform-mcp")


def identity_of(headers: Mapping[str, str] | None, header: str) -> str:
    if not headers:
        return "unknown"
    lowered = {k.lower(): v for k, v in headers.items()}
    return lowered.get(header.lower(), "unknown")


def trace_id_hex(span: Span) -> str:
    ctx = span.get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else ""


@contextmanager
def tool_span(tool: str, headers: Mapping[str, str] | None, identity: str, **attrs: object) -> Iterator[Span]:
    parent = extract({k.lower(): v for k, v in (headers or {}).items()})
    with tracer.start_as_current_span(f"tools/call {tool}", context=parent) as span:
        span.set_attribute("mcp.tool.name", tool)
        span.set_attribute("enduser.id", identity)
        span.set_attribute("factory.agent", identity)
        for k, v in attrs.items():
            if v is not None:
                span.set_attribute(f"factory.{k}", str(v))
        try:
            yield span
        except Exception as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, str(exc)))
            TOOL_CALLS.labels(tool=tool, identity=identity, outcome="error").inc()
            raise
        TOOL_CALLS.labels(tool=tool, identity=identity, outcome="ok").inc()
