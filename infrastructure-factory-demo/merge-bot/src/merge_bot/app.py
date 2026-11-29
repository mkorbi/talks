"""Merge bot: watches platform-gitops pull requests and merges them by risk class.

Gitea calls /webhook on pull request and review events; a 10 s loop catches up
on anything a webhook missed. The merge happens from inside the cluster, so the
push webhook Gitea sends to Argo CD carries the in-cluster repo URL.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from typing import Any

import httpx
import uvicorn
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

from .rules import decide, product_of

log = logging.getLogger("merge-bot")
REPO = os.environ.get("GITOPS_REPO", "factory/platform-gitops")
ORG = REPO.split("/")[0]
MARKER = "<!-- merge-bot -->"

MERGES = Counter("factory_merges", "Pull requests merged by the merge bot.", ["risk", "approval", "product"])
NO_HUMAN = Counter("factory_fulfilled_without_human", "Requests merged without a human in the loop.", ["product"])
for _p in ("postgres", "preview", "catalog", "other"):
    NO_HUMAN.labels(product=_p)
    for _r, _a in (("low", "none"), ("medium", "human"), ("high", "platform-team")):
        MERGES.labels(risk=_r, approval=_a, product=_p)

gitea = httpx.AsyncClient(
    base_url=os.environ.get("GITEA_URL", "http://gitea-http.gitea.svc.cluster.local:3000").rstrip("/") + "/api/v1",
    headers={"Authorization": f"token {os.environ.get('GITEA_TOKEN', '')}"}, timeout=20)
wake = asyncio.Event()
tracer = trace.get_tracer("merge-bot")


async def api(method: str, path: str, **kw: Any) -> Any:
    r = await gitea.request(method, path, **kw)
    r.raise_for_status()
    return r.json() if r.content else {}


async def comment_once(number: int, text: str) -> None:
    comments = await api("GET", f"/repos/{REPO}/issues/{number}/comments")
    if any(MARKER in c.get("body", "") and text in c.get("body", "") for c in comments):
        return
    await api("POST", f"/repos/{REPO}/issues/{number}/comments", json={"body": f"{MARKER}\n{text}"})


async def add_label(number: int, name: str) -> None:
    labels = {l["name"]: l["id"] for l in await api("GET", f"/repos/{REPO}/labels", params={"limit": 100})}
    if name in labels:
        await api("POST", f"/repos/{REPO}/issues/{number}/labels", json={"labels": [labels[name]]})


async def handle(pr: dict[str, Any]) -> None:
    number, sha = pr["number"], pr["head"]["sha"]
    labels = {l["name"] for l in pr.get("labels", [])}
    status = await api("GET", f"/repos/{REPO}/commits/{sha}/status")
    dry_run = any(s.get("context") == "factory/dry-run" and s.get("status") == "success"
                  for s in status.get("statuses") or [])
    reviews = await api("GET", f"/repos/{REPO}/pulls/{number}/reviews")
    decision = decide(labels, dry_run, reviews)
    if decision.action == "wait":
        await comment_once(number, f"Waiting: {decision.reason}.")
        return
    if not pr.get("mergeable"):
        return  # Gitea is still computing mergeability; the next round merges.
    commit = await api("GET", f"/repos/{REPO}/git/commits/{sha}", params={"files": "true"})
    product = product_of([f["filename"] for f in commit.get("files") or []])
    with tracer.start_as_current_span("merge-bot merge") as span:
        span.set_attribute("factory.pr", number)
        span.set_attribute("factory.risk_class", decision.risk)
        span.set_attribute("factory.approval", decision.approval)
        span.set_attribute("enduser.id", decision.approved_by or "merge-bot")
        await comment_once(number, f"Merging: {decision.reason}.")
        await api("POST", f"/repos/{REPO}/pulls/{number}/merge",
                  json={"Do": "squash", "MergeTitleField": f"{pr['title']} (#{number})",
                        "delete_branch_after_merge": True})
    MERGES.labels(risk=decision.risk, approval=decision.approval, product=product).inc()
    if decision.approval == "none":
        NO_HUMAN.labels(product=product).inc()
        await add_label(number, "fulfilled/no-human")
    log.info("merged #%s (%s, %s)", number, decision.risk, decision.reason)


async def reconcile_loop() -> None:
    while True:
        try:
            for pr in await api("GET", f"/repos/{REPO}/pulls", params={"state": "open", "limit": 50}):
                try:
                    await handle(pr)
                except Exception:
                    log.exception("PR #%s", pr.get("number"))
        except Exception:
            log.exception("listing pull requests")
        wake.clear()
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(wake.wait(), timeout=10)


async def webhook(_: Request) -> Response:
    wake.set()
    return PlainTextResponse("ok")


async def metrics(_: Request) -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


async def healthz(_: Request) -> Response:
    return PlainTextResponse("ok")


@contextlib.asynccontextmanager
async def lifespan(_app: Starlette):
    task = asyncio.create_task(reconcile_loop())
    yield
    task.cancel()


app = Starlette(routes=[Route("/webhook", webhook, methods=["POST"]), Route("/metrics", metrics),
                        Route("/healthz", healthz)], lifespan=lifespan)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    provider = TracerProvider(resource=Resource.create({"service.name": "merge-bot"}))
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    global tracer
    tracer = trace.get_tracer("merge-bot")
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8080")), log_level="warning")


if __name__ == "__main__":
    main()
