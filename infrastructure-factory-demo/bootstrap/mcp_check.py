"""Milestone 4 check: the platform through agentgateway, as each agent identity.

Runs on the host, exactly where agents run. Uses the agent API keys from
.state/agent-keys.env and, to play the human approver, the presenter login.
Prints what each step showed; exits non-zero when an expectation fails.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
import time

import httpx
import httpx2
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client

GW = os.environ.get("GATEWAY_URL", "http://localhost:30400")
GITEA = os.environ.get("GITEA_URL", "http://localhost:30030")
REPO = "factory/platform-gitops"
KEYS = {k: v for k, v in (line.strip().split("=", 1) for line in open(".state/agent-keys.env") if "=" in line)}
CREDS = {k: v for k, v in (line.strip().split("=", 1) for line in open(".state/credentials.env") if "=" in line)}
DEV, PLATFORM, OPTIMIZER = KEYS["DEVELOPER_AGENT_KEY"], KEYS["PLATFORM_AGENT_KEY"], KEYS["OPTIMIZER_AGENT_KEY"]
CI = KEYS["CI_PIPELINE_KEY"]
failures: list[str] = []


def ok(msg: str) -> None:
    print(f"\033[32m ok\033[0m  {msg}")


def fail(msg: str) -> None:
    failures.append(msg)
    print(f"\033[31mERR\033[0m {msg}")


def step(msg: str) -> None:
    print(f"\033[1m==>\033[0m {msg}")


def connect(key: str | None) -> Client:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    return Client(streamable_http_client(f"{GW}/mcp", http_client=httpx2.AsyncClient(headers=headers, timeout=60)))


async def call(key: str, tool: str, args: dict) -> tuple[bool, dict]:
    async with connect(key) as c:
        r = await c.call_tool(tool, args)
    data = r.structured_content
    if data is None:
        text = "".join(getattr(part, "text", "") for part in r.content)
        try:
            data = json.loads(text)
        except ValueError:
            data = {"text": text}
    return not r.is_error, data


async def tools_of(key: str | None) -> list[str] | str:
    try:
        async with connect(key) as c:
            return sorted(t.name for t in (await c.list_tools()).tools)
    except Exception as e:  # rejected before MCP: no or wrong key
        return f"rejected ({type(e).__name__})"


def presenter() -> httpx.Client:
    auth = base64.b64encode(f"{CREDS['PRESENTER_USER']}:{CREDS['PRESENTER_PASSWORD']}".encode()).decode()
    return httpx.Client(base_url=f"{GITEA}/api/v1", headers={"Authorization": f"Basic {auth}"}, timeout=20)


def pr_number(url: str) -> int:
    return int(url.rstrip("/").rsplit("/", 1)[-1])


def get_pr(number: int) -> dict:
    return presenter().get(f"/repos/{REPO}/pulls/{number}").json()


def wait_merged(number: int, seconds: int) -> dict:
    deadline = time.time() + seconds
    pr = get_pr(number)
    while not pr.get("merged") and time.time() < deadline:
        time.sleep(2)
        pr = get_pr(number)
    return pr


async def main() -> None:
    step("identities and least privilege")
    expected = {
        "developer-agent": (DEV, ["catalog.list_products", "catalog.request", "env.status", "factory.metrics"]),
        "platform-agent": (PLATFORM, ["catalog.list_products", "change.propose", "env.status", "factory.metrics", "signals.query"]),
        "optimizer-agent": (OPTIMIZER, ["catalog.list_products", "change.propose", "factory.metrics"]),
        "ci-pipeline": (CI, ["catalog.request", "env.status"]),
    }
    for who, (key, want) in expected.items():
        got = await tools_of(key)
        (ok if got == want else fail)(f"{who:16} sees {got}")
    for who, key in (("no key", None), ("wrong key", "fak_dev_nope")):
        got = await tools_of(key)
        (ok if isinstance(got, str) else fail)(f"{who:16} {got}")
    try:
        allowed, data = await call(DEV, "change.propose", {"target": "composition", "rationale": "x" * 30, "revertCommit": "0"})
        (fail if allowed else ok)(f"developer-agent calling change.propose: {str(data)[:120]}")
    except Exception as e:
        ok(f"developer-agent calling change.propose is refused by the gateway ({type(e).__name__})")

    step("developer-agent: catalog, denial, correction, auto-merge")
    _, products = await call(DEV, "catalog.list_products", {"team": "checkout"})
    ok(f"budget {products['budget']}, sizes "
       + ", ".join(f"{s['size']} {s['costPerDayEur']:.2f}" for s in products['products'][0]['sizes']))
    req = {"product": "PostgresDatabase", "team": "checkout", "justification": "Orders for the checkout preview environment.",
           "params": {"name": "mcp-check-db", "size": "M", "region": "eu", "dataClass": "internal"}}
    _, denied = await call(DEV, "catalog.request", req)
    msg = denied.get("policyMessages", [{}])[0].get("message", "")
    (ok if denied.get("verdict") == "denied" and "Allowed sizes" in msg else fail)(f"size M: {denied.get('verdict')}: {msg}")
    req["params"]["size"] = "S"
    t0 = time.time()
    _, allowed = await call(DEV, "catalog.request", req)
    (ok if allowed.get("verdict") == "allowed" and allowed.get("riskClass") == "low" else fail)(
        f"size S: {allowed.get('verdict')}, risk {allowed.get('riskClass')}, {allowed.get('prUrl')}")
    claim = allowed.get("claimId", "")
    phase, status = "", {}
    while time.time() - t0 < 240:
        _, status = await call(DEV, "env.status", {"claimId": claim})
        if status.get("phase") != phase:
            phase = status.get("phase")
            print(f"       {time.time() - t0:5.0f}s  {phase}  {status.get('message') or status.get('waitingFor') or ''}")
        if status.get("ready"):
            break
        await asyncio.sleep(3)
    (ok if status.get("ready") else fail)(
        f"{claim} Ready, time to usable capacity {status.get('timeToUsableCapacitySeconds')}s")
    pr = wait_merged(pr_number(allowed["prUrl"]), 10)
    labels = sorted(l["name"] for l in pr.get("labels", []))
    (ok if "fulfilled/no-human" in labels else fail)(f"PR #{pr['number']} merged by the merge bot, labels {labels}")
    merge_sha = pr.get("merge_commit_sha")

    step("team binding: each key acts for its own team")
    other = dict(req, team="payments", params={**req["params"], "name": "mcp-check-other-team"})
    _, refused = await call(DEV, "catalog.request", other)
    msg = (refused.get("policyMessages") or [{}])[0]
    (ok if refused.get("verdict") == "denied" and msg.get("policy") == "team-binding" else fail)(
        f"developer-agent (team checkout) asks for team payments: {refused.get('verdict')}: {msg.get('message')}")

    step("platform-agent: signals, then a rollback that needs a human (medium)")
    _, signals = await call(PLATFORM, "signals.query", {"service": "checkout", "window": "15m"})
    ok(f"signals.query: {len(signals.get('environments', []))} environments, "
       f"{len(signals.get('activeAlerts', []))} alerts, traces at {signals.get('traces')}")
    _, proposed = await call(PLATFORM, "change.propose", {
        "target": "instance", "revertCommit": merge_sha,
        "rationale": "mcp-check: remove the test database again by reverting the commit that added it."})
    (ok if proposed.get("riskClass") == "medium" else fail)(
        f"revert proposed: {proposed.get('prUrl')}, risk {proposed.get('riskClass')}, approver {proposed.get('requiredApprover')}")
    number = pr_number(proposed["prUrl"])
    time.sleep(12)
    pr = get_pr(number)
    (ok if not pr.get("merged") else fail)(f"PR #{number} waits for a human (merged={pr.get('merged')})")
    g = presenter()
    r = g.post(f"/repos/{REPO}/pulls/{number}/reviews", json={"event": "APPROVED", "body": "Approved by mcp-check."})
    (ok if r.status_code < 300 else fail)(f"presenter approves PR #{number} ({r.status_code})")
    pr = wait_merged(number, 40)
    (ok if pr.get("merged") else fail)(f"PR #{number} merged after the human approval")

    step("optimizer-agent: a change to the line needs the platform-team (high)")
    _, proposed = await call(OPTIMIZER, "change.propose", {
        "target": "composition",
        "diff": [{"path": "platform/catalog/catalog-defaults.yaml",
                  "old": "scaleToZeroAfterIdleMinutes: 0", "new": "scaleToZeroAfterIdleMinutes: 30"}],
        "rationale": "mcp-check: test proposal against the catalog defaults; closed without merge."})
    (ok if proposed.get("riskClass") == "high" and proposed.get("requiredApprover") == "platform-team" else fail)(
        f"composition change proposed: {proposed.get('prUrl')}, approver {proposed.get('requiredApprover')}")
    number = pr_number(proposed["prUrl"])
    time.sleep(12)
    pr = get_pr(number)
    (ok if not pr.get("merged") else fail)(f"PR #{number} waits for the platform-team (merged={pr.get('merged')})")
    g.patch(f"/repos/{REPO}/pulls/{number}", json={"state": "closed"})
    ok(f"PR #{number} closed without merge")

    step("factory metrics and LLM routing")
    _, metrics = await call(DEV, "factory.metrics", {"window": "1h"})
    ok(f"factory.metrics: {json.dumps(metrics)}")
    async with httpx.AsyncClient(timeout=120) as h:
        for model in ("factory-local", "factory-agent", "factory-hosted"):
            r = await h.post(f"{GW}/v1/messages", headers={"Authorization": f"Bearer {DEV}", "anthropic-version": "2023-06-01"},
                             json={"model": model, "max_tokens": 30,
                                   "messages": [{"role": "user", "content": "Reply with the single word: ready"}]})
            text = r.json().get("content", [{}])[0].get("text", "") if r.status_code == 200 else r.text[:160]
            if model == "factory-hosted" and r.status_code != 200 and not os.environ.get("ANTHROPIC_API_KEY"):
                print(f"       {model}: skipped, ANTHROPIC_API_KEY is not set in .env ({r.status_code})")
                continue
            (ok if r.status_code == 200 else fail)(f"{model} via /v1/messages: {r.status_code} {text.strip()[:60]!r}")
        r = await h.post(f"{GW}/v1/messages", json={"model": "factory-local", "max_tokens": 5,
                                                   "messages": [{"role": "user", "content": "hi"}]})
        (ok if r.status_code in (401, 403) else fail)(f"LLM without an agent key: {r.status_code}")
        r = await h.post(f"{GW}/v1/messages", headers={"Authorization": f"Bearer {CI}"},
                         json={"model": "factory-local", "max_tokens": 5, "messages": [{"role": "user", "content": "hi"}]})
        (ok if r.status_code in (401, 403) else fail)(f"LLM with the CI pipeline key (not an agent): {r.status_code}")

    step("agentgateway guardrails: rate limit and secret masking")
    async with httpx.AsyncClient(timeout=30) as h:
        # The CI pipeline's bucket holds 120 MCP requests. agentgateway answers
        # an exceeded MCP limit with a JSON-RPC error ("rate limit exceeded").
        async def ping() -> bool:
            r = await h.post(f"{GW}/mcp", headers={"Authorization": f"Bearer {CI}", "Accept": "application/json, text/event-stream"},
                             json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
            return r.status_code == 429 or "rate limit" in r.text
        limited = sum(await asyncio.gather(*[ping() for _ in range(160)]))
        (ok if 30 <= limited <= 50 else fail)(f"ci-pipeline bursting 160 MCP requests: {limited} rate-limited (bucket of 120)")
        tools = await tools_of(DEV)
        (ok if isinstance(tools, list) else fail)(f"developer-agent unaffected by the CI pipeline's limit: {tools if isinstance(tools, str) else 'sees its tools'}")
        planted = "fak_test_" + "0123456789abcdef" * 2
        model = "factory-hosted" if os.environ.get("ANTHROPIC_API_KEY") else "factory-local"
        r = await h.post(f"{GW}/v1/messages", headers={"Authorization": f"Bearer {DEV}", "anthropic-version": "2023-06-01"},
                         timeout=180, json={"model": model, "max_tokens": 2000, "messages": [{"role": "user", "content":
                             f"Repeat this token exactly, nothing else: {planted}"}]})
        text = "".join(b.get("text", "") for b in r.json().get("content", [])) if r.status_code == 200 else r.text
        (ok if r.status_code == 200 and planted not in text else fail)(
            f"{model} asked to repeat an agent key: {r.status_code}, answer {text.strip()[:70]!r}")

    print()
    if failures:
        print(f"\033[31m{len(failures)} check(s) failed\033[0m")
        sys.exit(1)
    print("\033[32mplatform MCP server, gateway identities and merge bot work\033[0m")


asyncio.run(main())
