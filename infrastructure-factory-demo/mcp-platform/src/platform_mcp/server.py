"""The platform MCP server: the only interface agents get.

Six tools, each traced with the calling identity and counted in factory
metrics. Agents never get kubectl or Git: an allowed request becomes a pull
request in platform-gitops, and the merge bot decides who has to approve it.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import time
from datetime import datetime, timezone
from typing import Annotated, Any, Literal

import uvicorn
import yaml
from pydantic import Field
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import ToolAnnotations
from prometheus_client import start_http_server
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Mount

from . import telemetry
from .catalog import (
    PRODUCTS, Catalog, RequestError, claim_id, git_path, money, parse_claim_id, parse_denial, product_kind,
    render_claim, suggest_params, team_binding_denial, to_yaml,
)
from .config import settings
from .gitea import Gitea
from .kube import CATALOG_KINDS, Kube, catalog_path
from .metrics import BUDGET, COST, KNOWN_SERIES, POLICY_DENIALS, REQUESTS, TTUC, UNITS, init_series
from . import optimize
from .signals import Prometheus, check_window

log = logging.getLogger("platform-mcp")

INSTRUCTIONS = """\
The platform API of the Infrastructure Factory. It is the only way to get
infrastructure, change it, or look at its health: there is no kubectl and no
Git access, and you do not need them.

Getting infrastructure: catalog.request with what the developer asked for,
then env.status with the returned claimId until phase is Ready.
catalog.list_products shows products, parameters, prices and budgets when you
need to look something up.

Policy decides, not you. Request what the developer asked for, even when it
looks over budget or against a rule: the dry-run applies the live policies,
nothing is created when it denies, and the denial is recorded as demand the
platform team can see. A denial is an expected answer, not an error. Its
policyMessages say exactly what to change: change the request accordingly and
call catalog.request again without asking the developer first, then tell them
what you changed and why.

Each call is traced with your identity, and every change lands in Git as a pull
request that the merge bot or a human approves according to its risk class.
"""

mcp = MCPServer("factory-platform", title="Infrastructure Factory platform", instructions=INSTRUCTIONS,
                version="0.1.0")
kube = Kube()
gitea = Gitea(settings.gitea_url, settings.gitea_public_url, settings.gitea_token, settings.gitops_repo)
prom = Prometheus(settings.prometheus_url, settings.alertmanager_url)

Team = Annotated[str, Field(description="The team you work for, for example 'checkout'.")]
Window = Annotated[str, Field(description="Time window as a Prometheus duration, for example 15m, 1h or 7d.")]

READ_ONLY = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False)
WRITES = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
AGENT_LABELS = {"developer-agent": "agent/developer", "platform-agent": "agent/platform",
                "optimizer-agent": "agent/optimizer", "ci-pipeline": "agent/ci"}
APPROVERS = {"low": "nobody: the merge bot merges it once the dry-run passed",
             "medium": "a human reviewer",
             "high": "a member of platform-team"}


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def caller(ctx: Context) -> tuple[dict[str, str], str]:
    headers = dict(ctx.headers or {})
    return headers, telemetry.identity_of(headers, settings.identity_header)


def bound_team(headers: dict[str, str]) -> str | None:
    """The team agentgateway bound the caller's key to, or None."""
    lowered = {k.lower(): v for k, v in headers.items()}
    return lowered.get(settings.team_header.lower()) or None


def trace_url(trace_id: str) -> str:
    return f"{settings.jaeger_public_url}/trace/{trace_id}" if trace_id else ""


# --- shared lookups -------------------------------------------------------------------------

async def load_catalog() -> Catalog:
    cm = await kube.get(f"/api/v1/namespaces/{settings.catalog_namespace}/configmaps/catalog-defaults")
    if not cm:
        raise RuntimeError("catalog-defaults is missing in factory-system")
    return Catalog.from_configmap(cm)


async def all_claims() -> list[dict[str, Any]]:
    out = []
    for kind in CATALOG_KINDS:
        out += await kube.list(catalog_path(kind))
    return out


async def team_budget(team: str) -> float | None:
    cms = await kube.list(f"/api/v1/namespaces/{settings.catalog_namespace}/configmaps",
                          label_selector=f"factory.demo/budget-for={team}")
    return float(cms[0]["data"]["dailyBudgetEur"]) if cms else None


async def pending_requests(team: str, catalog: Catalog, existing: set[str]) -> list[dict[str, Any]]:
    """Open request PRs of the team that are not in the cluster yet."""
    out = []
    for pr in await gitea.pulls("open"):
        labels = {l["name"] for l in pr.get("labels", [])}
        if f"team/{team}" not in labels or "kind/claim" not in labels:
            continue
        for path in await pr_files(pr):
            f = await gitea.get_file(path, pr["head"]["ref"])
            if not f:
                continue
            claim = yaml.safe_load(f[0])
            if claim_id(claim) in existing:
                continue
            out.append({"claimId": claim_id(claim), "prUrl": gitea.pr_url(pr["number"]),
                        "costPerDayEur": catalog.claim_cost(claim)})
    return out


async def pr_files(pr: dict[str, Any]) -> list[str]:
    commit = await gitea.commit(pr["head"]["sha"])
    return [f["filename"] for f in (commit or {}).get("files") or [] if f["filename"].startswith("teams/")]


# --- tools --------------------------------------------------------------------------------------

@mcp.tool(
    name="catalog.list_products",
    description=(
        "List what the platform can provide to a team: every product with its parameters, size classes, "
        "daily cost in EUR, SLO, allowed regions and data classes, plus the team's daily budget, what it "
        "already uses, and what is left. Use it to look up products and parameters. Read only. "
        "The figures are for orientation only: catalog.request checks the live policies and decides, so do "
        "not pre-check or downgrade a request against them yourself."
    ),
    annotations=READ_ONLY,
)
async def list_products(team: Team, ctx: Context) -> dict[str, Any]:
    headers, identity = caller(ctx)
    with telemetry.tool_span("catalog.list_products", headers, identity, team=team):
        catalog = await load_catalog()
        budget = await team_budget(team)
        claims = [c for c in await all_claims() if c["spec"].get("team") == team]
        used = sum(catalog.claim_cost(c) for c in claims)
        pending = await pending_requests(team, catalog, {claim_id(c) for c in claims})
        pending_cost = sum(p["costPerDayEur"] for p in pending)
        ns = await kube.get(f"/api/v1/namespaces/team-{team}")
        eu_only = bool(ns) and ns["metadata"].get("labels", {}).get("factory.demo/eu-only") == "true"
        products = catalog.products()
        for p in products:
            p["allowedRegionsForTeam"] = ["eu"] if eu_only else p["regions"]
        return {
            "team": team,
            "currency": "EUR",
            "budget": None if budget is None else {
                "dailyBudgetEur": money(budget),
                "usedEur": money(used),
                "pendingInOpenPullRequestsEur": money(pending_cost),
                "remainingEur": money(budget - used - pending_cost),
            },
            "euOnly": eu_only,
            "products": products,
            "existingRequests": [
                {"claimId": claim_id(c), "phase": c.get("status", {}).get("phase", "Pending"),
                 "costPerDayEur": catalog.claim_cost(c)} for c in claims
            ],
            "pendingRequests": pending,
        }


@mcp.tool(
    name="catalog.request",
    description=(
        "Request a product from the catalog for a team. The platform renders the request, checks it against "
        "policy (budget, region, data class) with a dry-run, and only if it is allowed opens a pull request in "
        "platform-gitops. Nothing is created directly.\n"
        "Send the developer's requirements as stated, even if they look over budget or against a rule: the "
        "dry-run applies the live policies, creates nothing when it denies, and records the denial as demand "
        "the platform team can see.\n"
        "Returns verdict 'allowed', 'denied' or 'invalid'. A denial is not an error to report: policyMessages "
        "say exactly what to change (for example a smaller size that fits the budget, or region eu). Change "
        "params accordingly and call catalog.request again without asking the developer first; tell them "
        "afterwards what changed and why. When allowed, low-risk requests are merged automatically; call "
        "env.status with the returned claimId until phase is Ready."
    ),
    annotations=WRITES,
)
async def request(
    product: Annotated[Literal["PostgresDatabase", "PreviewEnvironment"], Field(description="The product to request.")],
    params: Annotated[dict[str, Any], Field(description=(
        "Product parameters as listed by catalog.list_products. PostgresDatabase: "
        '{"name": "checkout-db", "size": "<size class>", "region": "eu", "dataClass": "internal"}. PreviewEnvironment: '
        '{"service": "checkout", "branch": "feature/x", "region": "eu", "database": "checkout-db"}.'))],
    team: Team,
    justification: Annotated[str, Field(description="One sentence on why the team needs it. Shown to reviewers.")],
    ctx: Context,
) -> dict[str, Any]:
    headers, identity = caller(ctx)
    try:
        kind = product_kind(product)
    except RequestError as e:
        return {"verdict": "invalid", "policyMessages": [{"policy": "contract", "message": str(e)}]}
    label = PRODUCTS[kind]
    with telemetry.tool_span("catalog.request", headers, identity, team=team, product=kind) as span:
        if denial := team_binding_denial(identity, bound_team(headers), team):
            REQUESTS.labels(product=label, team=team, outcome="denied").inc()
            POLICY_DENIALS.labels(policy="team-binding").inc()
            span.set_attribute("factory.verdict", "denied")
            span.set_attribute("factory.policies", "team-binding")
            return {"verdict": "denied", "policyMessages": [denial],
                    "next": "Nothing was created. Request for the team you act for."}
        try:
            claim = render_claim(kind, params, team, justification, identity, now_iso(),
                                 telemetry.trace_id_hex(span))
        except (RequestError, ValueError) as e:
            REQUESTS.labels(product=label, team=team, outcome="invalid").inc()
            span.set_attribute("factory.verdict", "invalid")
            return {"verdict": "invalid", "policyMessages": [{"policy": "contract", "message": str(e)}],
                    "next": "Fix the params as the message says and call catalog.request again."}

        # A preview that names a database nobody has or requested would wait for
        # it forever: say so now, while the agent can still fix it.
        db = (claim["spec"].get("database") or {}).get("name") if kind == "PreviewEnvironment" else None
        if db:
            db_status = await claim_status(f"PostgresDatabase/team-{team}/{db}")
            if db_status["phase"] in FINAL_PHASES - {"Degraded"}:
                REQUESTS.labels(product=label, team=team, outcome="invalid").inc()
                span.set_attribute("factory.verdict", "invalid")
                return {"verdict": "invalid", "policyMessages": [{"policy": "contract", "message": (
                    f"PreviewEnvironment references database {db}, which team {team} neither has nor has "
                    f"requested (status {db_status['phase']}). Request the PostgresDatabase {db} first with "
                    "catalog.request until it is allowed, then request this PreviewEnvironment again.")}],
                    "next": f"Call catalog.request for PostgresDatabase {db} now (if it was denied, use its "
                            "suggestedParams), then call catalog.request for this PreviewEnvironment again."}

        cid = claim_id(claim)
        meta = claim["metadata"]
        status, body = await kube.dry_run_apply(catalog_path(kind, meta.get("namespace"), meta["name"]), claim)
        span.set_attribute("factory.claim_id", cid)
        if status >= 400:
            denials = parse_denial(status, body)
            if all(d["policy"] == "error" for d in denials):
                REQUESTS.labels(product=label, team=team, outcome="error").inc()
                raise RuntimeError(f"dry-run failed: {denials[0]['message']}")
            if all(d["policy"] == "contract" for d in denials):
                # The product schema rejected a value: a malformed request, not a policy decision.
                REQUESTS.labels(product=label, team=team, outcome="invalid").inc()
                span.set_attribute("factory.verdict", "invalid")
                return {"verdict": "invalid", "policyMessages": denials,
                        "next": "Fix the params as the message says and call catalog.request again."}
            REQUESTS.labels(product=label, team=team, outcome="denied").inc()
            for d in denials:
                POLICY_DENIALS.labels(policy=d["policy"]).inc()
            span.set_attribute("factory.verdict", "denied")
            span.set_attribute("factory.policies", ",".join(d["policy"] for d in denials))
            out = {"verdict": "denied", "claimId": cid, "policyMessages": denials}
            suggested = suggest_params(params, denials)
            if suggested:
                changes = ", ".join(f"{k} {suggested[k]}" for k in suggested if suggested[k] != params.get(k))
                out["suggestedParams"] = suggested
                out["next"] = (f"Nothing was created. Call catalog.request for {kind} again now with "
                               f"suggestedParams ({changes} fits the policies), then continue with the rest "
                               "of the developer's request.")
            else:
                out["next"] = ("Nothing was created. Change the request as policyMessages say and call "
                               "catalog.request again.")
            return out

        annotations = body.get("metadata", {}).get("annotations", {})
        risk = annotations.get("factory.demo/risk-class", "high")
        reason = annotations.get("factory.demo/risk-reason", "")
        meta["annotations"].update({"factory.demo/risk-class": risk, "factory.demo/risk-reason": reason})
        catalog = await load_catalog()
        cost = catalog.claim_cost(claim)
        tid = telemetry.trace_id_hex(span)

        spec = claim["spec"]
        if kind == "PostgresDatabase":
            summary = f"size {spec.get('size', catalog.default_size() + ' (default)')}, region {spec['region']}, dataClass {spec['dataClass']}"
        else:
            summary = f"service {spec['service']} at branch {spec['branch']}, region {spec['region']}" + (
                f", database {spec['database']['name']}" if spec.get("database") else "") + (
                f", image tag {spec['imageTag']}" if spec.get("imageTag") else "")
        existing = await kube.get(catalog_path(kind, meta.get("namespace"), meta["name"]))
        detail = f"image tag {spec['imageTag']}" if spec.get("imageTag") else summary.split(",")[0]
        title = f"{'Update ' if existing else ''}{kind} {meta['name']} for team {team} ({detail})"
        pr_body = "\n".join([
            f"Catalog request opened by the platform MCP server on behalf of `{identity}`.",
            "",
            "| | |", "| --- | --- |",
            f"| Product | {kind} `{meta['name']}` |",
            f"| Team | {team} |",
            f"| Parameters | {summary} |",
            f"| Cost | {money(cost)} EUR/day |",
            f"| Risk class | **{risk}**: {reason} |",
            "| Dry-run | passed: budget-ceiling, region-eu-only, risk-class |",
            f"| Approval | {APPROVERS.get(risk, APPROVERS['high'])} |",
            f"| Requested by | {identity} |",
            f"| Trace | {trace_url(tid) or 'n/a'} |",
            "", f"> {justification.strip()}",
        ])
        branch = f"request/{team}/{meta['name']}-{int(time.time())}"
        sha = await gitea.change_files(branch, title, {git_path(claim): to_yaml(claim)})
        await gitea.set_status(sha, "success", f"Kyverno dry-run passed, risk {risk}", trace_url(tid))
        number = await gitea.open_pr(branch, title, pr_body, [
            f"team/{team}", f"risk/{risk}", "kind/claim", AGENT_LABELS.get(identity, "agent/developer"),
        ])
        REQUESTS.labels(product=label, team=team, outcome="allowed").inc()
        span.set_attribute("factory.verdict", "allowed")
        span.set_attribute("factory.risk_class", risk)
        span.set_attribute("factory.pr", gitea.pr_url(number))
        out = {
            "verdict": "allowed",
            "policyMessages": [],
            "claimId": cid,
            "riskClass": risk,
            "costPerDayEur": money(cost),
            "prUrl": gitea.pr_url(number),
            "requiredApprover": APPROVERS.get(risk, APPROVERS["high"]),
            "next": f"Call env.status with claimId {cid} and waitForReadySeconds 60 until phase is Ready.",
        }
        if kind == "PreviewEnvironment":
            # The address is known now; it serves once env.status says Ready.
            out["url"] = catalog.preview.get("urlTemplate", "").replace("{name}", meta["name"]) or None
            out["next"] = (f"The environment will serve at {out['url']} once Ready: call env.status with claimId "
                           f"{cid} and waitForReadySeconds 60 until phase is Ready, then give the developer that URL.")
        return out


@mcp.tool(
    name="env.status",
    description=(
        "Status of a catalog request by the claimId that catalog.request returned: phase (AwaitingMerge, "
        "Syncing, Pending, Provisioning, WaitingForDatabase, Ready, Degraded), the URL of a preview "
        "environment, SLO target, daily cost, and time to usable capacity in seconds once Ready. "
        "Set waitForReadySeconds to let the platform wait for Ready instead of polling. Read only."
    ),
    annotations=READ_ONLY,
)
async def env_status(
    claimId: Annotated[str, Field(description=(
        "The claimId returned by catalog.request, for example PostgresDatabase/team-checkout/checkout-db "
        "or PreviewEnvironment/checkout-feature-x."))],
    ctx: Context,
    waitForReadySeconds: Annotated[int, Field(ge=0, le=60, description=(
        "Wait up to this many seconds (at most 60) until phase is Ready or the request failed, then return. "
        "0 returns the current status right away."))] = 0,
) -> dict[str, Any]:
    headers, identity = caller(ctx)
    with telemetry.tool_span("env.status", headers, identity, claim_id=claimId) as span:
        deadline = time.monotonic() + max(0, min(waitForReadySeconds, 60))
        while True:
            out = await claim_status(claimId)
            if out["ready"] or out["phase"] in FINAL_PHASES or time.monotonic() >= deadline:
                break
            await asyncio.sleep(3)
        span.set_attribute("factory.phase", out["phase"])
        if not out["ready"] and out["phase"] not in FINAL_PHASES:
            out["next"] = "Not ready yet: call env.status again (waitForReadySeconds up to 60)."
        return out


FINAL_PHASES = {"Rejected", "NotFound", "Degraded"}


def pr_branch(pr: dict[str, Any]) -> str:
    """Head branch of a PR. Once the branch is deleted after the merge, Gitea
    reports ref as refs/pull/<n>/head and keeps the branch name in label."""
    ref = pr["head"].get("ref") or ""
    return pr["head"].get("label") or ref if ref.startswith("refs/pull/") else ref


async def claim_status(claimId: str) -> dict[str, Any]:
    kind, ns, name = parse_claim_id(claimId)
    obj = await kube.get(catalog_path(kind, ns, name))
    if obj:
        st = obj.get("status", {})
        out = {
            "claimId": claimId,
            "phase": st.get("phase", "Pending"),
            "message": st.get("message"),
            "ready": st.get("phase") == "Ready",
            "sloTarget": st.get("sloTarget"),
            "costPerDay": st.get("costPerDay"),
            "requestedAt": st.get("requestedAt"),
            "readyAt": st.get("readyAt"),
            "timeToUsableCapacitySeconds": st.get("timeToUsableCapacitySeconds"),
            "riskClass": obj["metadata"].get("annotations", {}).get("factory.demo/risk-class"),
        }
        if kind == "PreviewEnvironment":
            out.update(url=st.get("url"), image=st.get("image"), expiresAt=st.get("expiresAt"))
        else:
            out.update(connectionSecret=st.get("connectionSecret"), size=st.get("size"))
        return out

    # Not in the cluster yet: where is its pull request? The newest one wins, so
    # an older closed request with the same name does not hide a new one.
    # Request branches are request/<team>/<name>-<unix time>.
    prs = [pr for pr in await gitea.pulls("all") if pr_branch(pr).startswith("request/")
           and pr_branch(pr).rsplit("/", 1)[-1].rsplit("-", 1)[0] == name]
    if prs:
        pr = max(prs, key=lambda p: p["number"])
        labels = {l["name"] for l in pr.get("labels", [])}
        risk = next((l.split("/")[1] for l in labels if l.startswith("risk/")), "high")
        if pr["state"] == "open":
            return {"claimId": claimId, "phase": "AwaitingMerge", "ready": False,
                    "prUrl": gitea.pr_url(pr["number"]), "riskClass": risk,
                    "waitingFor": APPROVERS.get(risk, APPROVERS["high"])}
        if pr.get("merged"):
            # Still on main: Argo CD is about to apply it. Gone from main: a
            # later change removed the request again.
            on_main = [p for p in await pr_files(pr) if await gitea.get_file(p, "main")]
            if on_main:
                return {"claimId": claimId, "phase": "Syncing", "ready": False,
                        "prUrl": gitea.pr_url(pr["number"]),
                        "message": "merged; Argo CD is applying it to the cluster"}
            return {"claimId": claimId, "phase": "NotFound", "ready": False, "prUrl": gitea.pr_url(pr["number"]),
                    "message": "merged earlier, then removed from platform-gitops by a later change"}
        return {"claimId": claimId, "phase": "Rejected", "ready": False,
                "prUrl": gitea.pr_url(pr["number"]), "message": "the pull request was closed without merge"}
    return {"claimId": claimId, "phase": "NotFound", "ready": False,
            "message": "no such request in the cluster or in open pull requests"}


@mcp.tool(
    name="signals.query",
    description=(
        "Health of a service across its preview environments for a time window: SLO state (readiness and "
        "error ratio), active alerts, the most recent Argo CD syncs with their commit SHAs and pull requests, "
        "the top errors and failing probes, and trace links. Use it to correlate an alert with the change "
        "that caused it before proposing a fix with change.propose. Read only."
    ),
    annotations=READ_ONLY,
)
async def signals_query(
    service: Annotated[str, Field(description="The service to inspect, for example 'checkout'.")],
    ctx: Context,
    window: Window = "15m",
) -> dict[str, Any]:
    headers, identity = caller(ctx)
    with telemetry.tool_span("signals.query", headers, identity, service=service, window=window):
        check_window(window)
        envs = [c for c in await kube.list(catalog_path("PreviewEnvironment")) if c["spec"].get("service") == service]
        environments = []
        for env in envs:
            ns = env.get("status", {}).get("namespace") or f"preview-{env['metadata']['name']}"
            sel = f'namespace="{ns}"'
            ready = await prom.scalar(f"min(kube_pod_container_status_ready{{{sel},container=\"{service}\"}})")
            err = await prom.scalar(
                f'sum(rate({service}_http_requests_total{{{sel},code=~"5.."}}[2m])) / '
                f"sum(rate({service}_http_requests_total{{{sel}}}[2m]))")
            errors = await prom.query(
                f'topk(5, sum by (route, code) (increase({service}_http_requests_total{{{sel},code!~"2..|3.."}}[{window}])))')
            pool = await prom.scalar(f"sum(increase({service}_db_pool_acquire_errors_total{{{sel}}}[{window}]))")
            events = await kube.list(f"/api/v1/namespaces/{ns}/events")
            probes = sorted((e for e in events if e.get("type") == "Warning"),
                            key=lambda e: e.get("lastTimestamp") or e.get("eventTime") or "", reverse=True)[:3]
            team = env["spec"]["team"]
            environments.append({
                "claimId": f"PreviewEnvironment/{env['metadata']['name']}",
                "namespace": ns,
                "image": env.get("status", {}).get("image"),
                "phase": env.get("status", {}).get("phase"),
                "slo": {
                    "ready": None if ready is None else ready >= 1,
                    "errorRatio": None if err is None else round(err, 3),
                    "state": "violated" if (ready is not None and ready < 1) or (err or 0) > 0.05 else "ok",
                },
                "topErrors": [{"route": e["metric"].get("route"), "code": e["metric"].get("code"),
                               "count": round(float(e["value"][1]))} for e in errors]
                + ([{"route": "db pool", "code": "acquire timeout", "count": round(pool)}] if pool else []),
                "warnings": [f"{e.get('reason')}: {e.get('message', '')[:200]}" for e in probes],
                "team": team,
            })

        teams = sorted({e["team"] for e in environments})
        syncs = []
        for team in teams:
            app = await kube.get(f"/apis/argoproj.io/v1alpha1/namespaces/argocd/applications/team-{team}")
            for h in reversed((app or {}).get("status", {}).get("history", [])[-5:]):
                sha = h.get("revision", "")
                commit = await gitea.commit(sha) if sha else None
                message = (commit or {}).get("commit", {}).get("message", "").strip().splitlines()
                syncs.append({
                    "app": f"team-{team}",
                    "deployedAt": h.get("deployedAt"),
                    "commit": sha,
                    "commitUrl": gitea.commit_url(sha) if sha else None,
                    "title": message[0] if message else None,
                    "author": (commit or {}).get("commit", {}).get("author", {}).get("name"),
                    "files": [f["filename"] for f in (commit or {}).get("files") or []],
                })
        alerts = await prom.alerts(service)
        for env in environments:
            env["suspectedChange"] = suspected_change(env, syncs, alerts)
        return {
            "service": service,
            "window": window,
            "environments": environments,
            "activeAlerts": alerts,
            "recentSyncs": syncs,
            "traces": f"{settings.jaeger_public_url}/search?service={service}&lookback={window}",
        }


def suspected_change(env: dict[str, Any], syncs: list[dict[str, Any]],
                     alerts: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The most recent sync that changed this environment's request before its
    first active alert started (or before now, without an alert)."""
    name = env["claimId"].split("/", 1)[1]
    path = f"teams/{env['team']}/previewenvironment-{name}.yaml"
    since = min((a["since"] for a in alerts if a.get("namespace") == env["namespace"] and a.get("since")),
                default=None)
    for sync in syncs:  # newest first
        if path not in sync["files"] or not sync.get("deployedAt"):
            continue
        if since and parse_time(sync["deployedAt"]) > parse_time(since):
            continue  # deployed after the alert started: not the cause
        out = {k: sync[k] for k in ("commit", "commitUrl", "title", "deployedAt")}
        if m := re.search(r"\(#(\d+)\)\s*$", sync.get("title") or ""):
            out["prUrl"] = gitea.pr_url(int(m.group(1)))
        if since:
            out["alertSince"] = since
            out["secondsBeforeAlert"] = round((parse_time(since) - parse_time(sync["deployedAt"])).total_seconds())
        return out
    return None


def parse_time(value: str) -> datetime:
    """RFC 3339 from Argo CD (seconds) or Alertmanager (up to nanoseconds)."""
    value = re.sub(r"(\.\d{6})\d+", r"\1", value.replace("Z", "+00:00"))
    return datetime.fromisoformat(value)


@mcp.tool(
    name="change.propose",
    description=(
        "Propose a change to platform-gitops as a pull request. target 'instance' changes requests under "
        "teams/ (for example a rollback of a bad deploy) and needs a human approval; target 'composition' "
        "changes the catalog defaults under platform/catalog/ (the line every future request is built on) "
        "and always needs the platform-team. Give either revertCommit (a commit SHA from signals.query to "
        "undo) or diff (a list of edits {path, old, new}, where old must match exactly once, or {path, "
        "content} to replace a file). The rationale goes on the pull request: say what broke or what improves, "
        "which commit, and which signal or data shows it."
    ),
    annotations=WRITES,
)
async def change_propose(
    target: Annotated[Literal["instance", "composition"], Field(description=(
        "instance: requests under teams/ (rollbacks, fixes). composition: catalog defaults under platform/catalog/."))],
    rationale: Annotated[str, Field(description=(
        "Why: what broke or what improves, which commit, and the signal or data that shows it. "
        "Goes on the pull request."))],
    ctx: Context,
    diff: Annotated[list[dict[str, Any]] | None, Field(description=(
        'Edits to apply: [{"path": "...", "old": "exact text", "new": "replacement"}] or '
        '[{"path": "...", "content": "whole new file"}]. Omit when using revertCommit.'))] = None,
    revertCommit: Annotated[str | None, Field(description=(
        "SHA of a platform-gitops commit to undo, as listed in signals.query recentSyncs. Omit when using diff."))] = None,
) -> dict[str, Any]:
    headers, identity = caller(ctx)
    with telemetry.tool_span("change.propose", headers, identity, target=target,
                             revert=revertCommit) as span:
        if target not in ("instance", "composition"):
            raise ValueError("target is 'instance' or 'composition'.")
        if bool(diff) == bool(revertCommit):
            raise ValueError("give exactly one of diff or revertCommit.")
        if len((rationale or "").strip()) < 20:
            raise ValueError("rationale must explain what broke or what improves, and the evidence.")
        allowed_prefix = "teams/" if target == "instance" else "platform/catalog/"
        changes: dict[str, str | None] = {}
        title_hint = ""
        if revertCommit:
            commit = await gitea.commit(revertCommit)
            if not commit:
                raise ValueError(f"commit {revertCommit} not found in platform-gitops")
            parent = commit["parents"][0]["sha"]
            title_hint = commit["commit"]["message"].strip().splitlines()[0]
            for f in commit.get("files") or []:
                path = f["filename"]
                if f.get("status") == "added":
                    changes[path] = None
                else:
                    old = await gitea.get_file(path, parent)
                    changes[path] = old[0] if old else None
        else:
            for edit in diff or []:
                path = edit.get("path", "")
                current = await gitea.get_file(path)
                if "content" in edit:
                    changes[path] = edit["content"]
                    continue
                if not current:
                    raise ValueError(f"{path} does not exist on main")
                text = changes.get(path) or current[0]
                if text.count(edit.get("old", "")) != 1 or not edit.get("old"):
                    raise ValueError(f"'old' must match exactly once in {path}; read the file content first "
                                     "or replace the whole file with {path, content}.")
                changes[path] = text.replace(edit["old"], edit["new"], 1)
        for t in sorted({p.split("/")[1] for p in changes if p.startswith("teams/")}):
            if denial := team_binding_denial(identity, bound_team(headers), t):
                POLICY_DENIALS.labels(policy="team-binding").inc()
                return {"verdict": "denied", "policyMessages": [denial],
                        "next": "No pull request was opened."}
        bad = [p for p in changes if not p.startswith(allowed_prefix)]
        if bad:
            raise ValueError(f"target {target} may only change files under {allowed_prefix}; got {', '.join(bad)}")

        # Dry-run the resulting catalog requests, so policy still has the last word.
        for path, content in changes.items():
            if content is None or target != "instance":
                continue
            obj = yaml.safe_load(content)
            if obj.get("kind") in CATALOG_KINDS:
                status, body = await kube.dry_run_apply(
                    catalog_path(obj["kind"], obj["metadata"].get("namespace"), obj["metadata"]["name"]), obj)
                if status >= 400:
                    return {"verdict": "denied", "policyMessages": parse_denial(status, body),
                            "next": "The change would break policy; no pull request was opened."}

        # A change of the catalog defaults carries its projected effect, computed by
        # the platform from the same data the optimizer saw.
        projection = None
        if target == "composition" and optimize.DEFAULTS_FILE in changes:
            new_defaults = optimize.defaults_from_file(changes[optimize.DEFAULTS_FILE] or "")
            if new_defaults is None:
                raise ValueError(f"the change leaves {optimize.DEFAULTS_FILE} unreadable; keep it valid YAML")
            catalog = await load_catalog()
            if new_defaults[0] not in catalog.postgres["sizes"]:
                raise ValueError(f"default size {new_defaults[0]} is not a size of the catalog")
            dbs = await optimize.load(prom, "7d")
            if dbs:
                projection = optimize.report(dbs, catalog, "7d", {"defaultSize": new_defaults[0],
                                                                 "scaleToZeroAfterIdleMinutes": new_defaults[1]})

        risk = "high" if target == "composition" else "medium"
        teams = sorted({p.split("/")[1] for p in changes if p.startswith("teams/")})
        kind_label = "kind/composition" if target == "composition" else ("kind/rollback" if revertCommit else "kind/claim")
        tid = telemetry.trace_id_hex(span)
        if revertCommit:
            title = f"Revert {revertCommit[:10]}: {title_hint}"[:120]
        else:
            title = f"{'Catalog defaults' if target == 'composition' else 'Change'}: {rationale.strip().splitlines()[0]}"[:120]
        approver = "platform-team" if target == "composition" else "a human reviewer"
        body = "\n".join([
            f"Proposed by `{identity}` through the platform MCP server.", "",
            rationale.strip(), "",
            "| | |", "| --- | --- |",
            f"| Target | {target} |",
            f"| Files | {', '.join(f'`{p}`' for p in changes)} |",
            *( [f"| Reverts | {gitea.commit_url(revertCommit)} |"] if revertCommit else [] ),
            f"| Risk class | **{risk}** |",
            f"| Approval | {approver} |",
            f"| Trace | {trace_url(tid) or 'n/a'} |",
        ])
        if projection:
            cur, new, summ = projection["current"], projection["projected"], projection["summary"]
            body += "\n".join([
                "", "", "### Projected effect (platform calculation, last 7 days)", "",
                f"{summ['databases']} preview databases, {summ['usingDefaultSize']} of them on the default size; "
                f"{summ['idleMostOfTheTime']} were idle more than 90% of the time.", "",
                "| | Now | With this change |", "| --- | --- | --- |",
                f"| Default size | {cur['defaultSize']} | {new['defaultSize']} |",
                f"| Scale to zero after idle (minutes) | {cur['scaleToZeroAfterIdleMinutes'] or 'never'} | "
                f"{new['scaleToZeroAfterIdleMinutes'] or 'never'} |",
                f"| Cost per unit (one database, one day) | {cur['costPerUnitEur']} EUR | {new['costPerUnitEur']} EUR "
                f"({projection['costPerUnitChange']}) |",
                f"| Fleet cost per day | {cur['fleetCostPerDayEur']} EUR | {new['fleetCostPerDayEur']} EUR |",
                "", "Requests that name a size keep it. Applies to new requests once merged.",
            ])
        branch = f"change/{target}/{int(time.time())}"
        sha = await gitea.change_files(branch, title, changes)
        await gitea.set_status(sha, "success", f"dry-run passed, needs {approver}", trace_url(tid))
        labels = [f"risk/{risk}", kind_label, AGENT_LABELS.get(identity, "agent/platform")] + [f"team/{t}" for t in teams]
        number = await gitea.open_pr(branch, title, body, labels)
        span.set_attribute("factory.pr", gitea.pr_url(number))
        out = {"verdict": "proposed", "prUrl": gitea.pr_url(number), "requiredApprover": approver,
               "riskClass": risk, "files": list(changes)}
        if projection:
            out["projectedEffect"] = {"costPerUnitEur": {"now": projection["current"]["costPerUnitEur"],
                                                         "after": projection["projected"]["costPerUnitEur"]},
                                      "change": projection["costPerUnitChange"]}
        return out


@mcp.tool(
    name="factory.metrics",
    description=(
        "Factory floor metrics for a time window: catalog requests by outcome, policy denials, share of "
        "requests fulfilled without a human, median time to usable capacity, daily cost, cost per unit of "
        "capacity, and utilization. With fleet=true it adds every preview database's utilization over the "
        "window, the current catalog defaults (with the exact lines in platform/catalog/catalog-defaults.yaml), "
        "the cost per unit (one database for one day), and the projected cost per unit of the common "
        "alternative defaults (alternatives, cheapest first). With whatIf it also projects the cost per unit under "
        "other defaults, for example {\"defaultSize\": \"XS\", \"scaleToZeroAfterIdleMinutes\": 30}. Read only."
    ),
    annotations=READ_ONLY,
)
async def factory_metrics(
    ctx: Context,
    window: Window = "1h",
    fleet: Annotated[bool, Field(description=(
        "Add the preview databases' utilization, the current catalog defaults and the cost per unit."))] = False,
    whatIf: Annotated[dict[str, Any] | None, Field(description=(
        'Project the cost per unit under other catalog defaults: {"defaultSize": "XS", '
        '"scaleToZeroAfterIdleMinutes": 30}. Implies fleet.'))] = None,
) -> dict[str, Any]:
    headers, identity = caller(ctx)
    with telemetry.tool_span("factory.metrics", headers, identity, window=window):
        check_window(window)
        fleet_report = None
        if fleet or whatIf:
            fleet_report = optimize.report(await optimize.load(prom, window), await load_catalog(), window, whatIf)
        # Exact counts, the same expression as the Factory floor dashboard: increase()
        # extrapolates and turns one event into "2" on young series.
        def delta(metric: str, by: str = "") -> str:
            agg = f"sum by ({by})" if by else "sum"
            missing = f"{agg} ({metric}) * 0" if by else "vector(0)"
            return f"clamp_min({agg} ({metric}) - ({agg} ({metric} offset {window}) or {missing}), 0)"
        by_outcome = await prom.by_label(delta("factory_requests_total", "outcome"), "outcome")
        denials = await prom.by_label(delta("factory_policy_denials_total", "policy"), "policy")
        no_human = await prom.scalar(delta("factory_fulfilled_without_human_total")) or 0.0
        merged = await prom.scalar(delta("factory_merges_total")) or 0.0
        median = await prom.scalar("histogram_quantile(0.5, sum by (le) "
                                   f"(increase(factory_time_to_usable_capacity_seconds_bucket[{window}])))")
        cost = await prom.scalar("sum(factory_cost_per_day_eur)")
        units = await prom.scalar("sum(factory_capacity_units)")
        utilization = await prom.scalar(f"avg(avg_over_time(factory_utilization_ratio[{window}]))")
        return {
            "window": window,
            "requests": {k: round(v) for k, v in by_outcome.items()},
            "policyDenials": {k: round(v) for k, v in denials.items() if round(v)},
            "mergedChanges": round(merged),
            "fulfilledWithoutHuman": round(no_human),
            "shareFulfilledWithoutHuman": round(no_human / merged, 2) if merged else None,
            "medianTimeToUsableCapacitySeconds": None if median is None else round(median),
            "costPerDayEur": None if cost is None else money(cost),
            "costPerUnitEur": money(cost / units) if cost and units else None,
            "utilization": None if utilization is None else round(utilization, 2),
            **({"fleet": fleet_report} if fleet_report else {}),
        }


# --- background: cost, capacity and time to usable capacity ------------------------------------

async def watch_claims() -> None:
    seen: set[str] | None = None
    while True:
        try:
            # Teams appear when Argo CD syncs their budgets, possibly after start:
            # create their series at 0 before the first request arrives.
            cms = await kube.list(f"/api/v1/namespaces/{settings.catalog_namespace}/configmaps",
                                  label_selector="factory.demo/budget-for")
            init_series([cm["metadata"]["labels"]["factory.demo/budget-for"] for cm in cms])
            for cm in cms:
                BUDGET.labels(team=cm["metadata"]["labels"]["factory.demo/budget-for"]).set(
                    float(cm["data"]["dailyBudgetEur"]))
            catalog = await load_catalog()
            claims = await all_claims()
            totals: dict[tuple[str, str], tuple[float, int]] = {}
            for key in KNOWN_SERIES:  # series of teams without requests go back to 0
                totals[key] = (0.0, 0)
            ready_now: set[str] = set()
            for c in claims:
                key = (c["spec"]["team"], PRODUCTS[c["kind"]])
                cost, n = totals.get(key, (0.0, 0))
                totals[key] = (cost + catalog.claim_cost(c), n + 1)
                st = c.get("status", {})
                if st.get("timeToUsableCapacitySeconds") is not None:
                    uid = f"{c['metadata']['uid']}@{st.get('readyAt')}"
                    ready_now.add(uid)
                    if seen is not None and uid not in seen:
                        TTUC.labels(product=PRODUCTS[c["kind"]]).observe(st["timeToUsableCapacitySeconds"])
            seen = ready_now if seen is None else seen | ready_now
            KNOWN_SERIES.update(totals)
            for (team, product), (cost, n) in totals.items():
                COST.labels(team=team, product=product).set(round(cost, 2))
                UNITS.labels(team=team, product=product).set(n)
        except Exception:  # keep watching; the next round will catch up
            log.exception("claim watcher")
        await asyncio.sleep(5)


@mcp.custom_route("/healthz", methods=["GET"])
async def healthz(_: Request) -> Response:
    return PlainTextResponse("ok")


def build_app() -> Starlette:
    inner = mcp.streamable_http_app(
        stateless_http=True, json_response=True, host="0.0.0.0",
        # Reached only through agentgateway inside the cluster (NetworkPolicy).
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette):
        teams = []
        with contextlib.suppress(Exception):
            cms = await kube.list(f"/api/v1/namespaces/{settings.catalog_namespace}/configmaps",
                                  label_selector="factory.demo/budget-for")
            teams = [cm["metadata"]["labels"]["factory.demo/budget-for"] for cm in cms]
        init_series(teams)
        task = asyncio.create_task(watch_claims())
        async with inner.router.lifespan_context(inner):
            yield
        task.cancel()

    return Starlette(routes=[Mount("/", app=inner)], lifespan=lifespan)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    telemetry.setup("platform-mcp")
    # Metrics on their own port: the NetworkPolicy lets Prometheus reach 9090
    # while /mcp on 8080 stays reachable from agentgateway only.
    start_http_server(int(os.environ.get("METRICS_PORT", "9090")))
    uvicorn.run(build_app(), host="0.0.0.0", port=settings.port, log_level="warning")


if __name__ == "__main__":
    main()
