"""Run goose (AAIF) headless for an in-cluster agent.

goose gets the model and the platform tools through agentgateway with the
agent's key, and nothing else: every bundled extension is off (no shell, no
file editing, no extension manager, no subagents), telemetry is off, and it
runs with its own home and config root per run. From its workspace it reads
AGENTS.md and the skills in .agents/skills/ (Agent Skills format); the recipe
says which skill to load.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

BUNDLED = ("apps", "todo", "analyze", "chatrecall", "summarize", "scheduler", "code_execution", "tom", "skills",
           "extensionmanager", "summon", "developer")
TOOLS = {"catalog_list_products": "catalog.list_products", "catalog_request": "catalog.request",
         "env_status": "env.status", "factory_metrics": "factory.metrics", "signals_query": "signals.query",
         "change_propose": "change.propose"}


def tool_name(name: str) -> str:
    """goose names tools <extension>__<tool>_<hash>, e.g. platform__change_propose_3aea6928."""
    short = re.sub(r"_[0-9a-f]{8}$", "", name.removeprefix("platform__"))
    return TOOLS.get(short, short)


def config(gateway_url: str, key: str, model: str) -> dict[str, Any]:
    gw = gateway_url.rstrip("/")
    extensions: dict[str, Any] = {n: {"enabled": False, "type": "platform", "name": n, "bundled": True}
                                  for n in BUNDLED}
    extensions["platform"] = {"enabled": True, "type": "streamable_http", "name": "platform", "uri": f"{gw}/mcp",
                              "timeout": 120, "headers": {"Authorization": f"Bearer {key}"}}
    return {"GOOSE_PROVIDER": "openai", "GOOSE_MODEL": model, "OPENAI_HOST": gw, "GOOSE_MODE": "auto",
            "GOOSE_TELEMETRY_ENABLED": False, "extensions": extensions}


@dataclass
class RunResult:
    outcome: str = "no_change"  # proposed | no_change | error
    pr_url: str | None = None
    proposal: dict[str, Any] | None = None  # change.propose's answer
    final: str = ""
    calls: list[dict[str, Any]] = field(default_factory=list)
    turns: int = 0
    tokens: int = 0
    trace_id: str = ""
    attempts: int = 1


def parse_stream(lines: list[str], result: RunResult) -> None:
    """goose's stream-json: message events (tool requests, tool results, text
    chunks) and a final complete event. Other lines (the banner) are skipped."""
    pending: dict[str, dict[str, Any]] = {}
    text: list[str] = []
    for line in lines:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "complete":
            result.tokens = int(ev.get("total_tokens") or 0)
            continue
        msg = ev.get("message") or {}
        for part in msg.get("content", []):
            kind = part.get("type")
            if kind == "text" and msg.get("role") == "assistant":
                text.append(part.get("text", ""))
            elif kind == "toolRequest":
                if "".join(text).strip():
                    result.final = "".join(text).strip()
                text.clear()
                result.turns += 1
                value = (part.get("toolCall") or {}).get("value") or {}
                call = {"tool": tool_name(value.get("name", "?")), "args": value.get("arguments") or {}}
                pending[part.get("id")] = call
                result.calls.append(call)
            elif kind == "toolResponse":
                call = pending.pop(part.get("id"), None)
                if call is None:
                    continue
                value = (part.get("toolResult") or {}).get("value") or {}
                data = value.get("structuredContent")
                if data is None:
                    raw = "".join(c.get("text", "") for c in value.get("content") or [] if isinstance(c, dict))
                    try:
                        data = json.loads(raw)
                    except ValueError:
                        data = raw
                if isinstance(data, dict):
                    call["verdict"] = data.get("verdict")
                if value.get("isError"):
                    call["error"] = str(data)[:300]
                if (call["tool"] == "change.propose" and isinstance(data, dict)
                        and data.get("verdict") == "proposed" and not result.pr_url):
                    result.pr_url, result.proposal = data.get("prUrl"), data
    if "".join(text).strip():
        result.final = "".join(text).strip()
    result.turns += 1
    if result.pr_url:
        result.outcome = "proposed"


async def run_recipe(recipe: str, workspace: str, gateway_url: str, key: str, model: str,
                     params: dict[str, str] | None = None, max_turns: int = 12, timeout: float = 600,
                     traceparent: str | None = None, attempts: int = 2) -> RunResult:
    """Run the recipe; a run that ends in an error without proposing anything is
    tried once more. The first model call after the hosted model became
    unreachable fails (503) and takes it out of agentgateway's failover; the
    retry then runs on the local model."""
    result = RunResult()
    for attempt in range(1, attempts + 1):
        result = await _run_once(recipe, workspace, gateway_url, key, model, params, max_turns, timeout, traceparent)
        result.attempts = attempt
        if result.outcome != "error" or result.pr_url:
            break
        await asyncio.sleep(5)
    return result


async def _run_once(recipe: str, workspace: str, gateway_url: str, key: str, model: str,
                    params: dict[str, str] | None, max_turns: int, timeout: float,
                    traceparent: str | None) -> RunResult:
    root = Path(tempfile.mkdtemp(prefix="goose-"))
    result = RunResult()
    try:
        (root / "config").mkdir()
        (root / "home").mkdir()
        # JSON is YAML: goose reads it as its config.yaml.
        (root / "config" / "config.yaml").write_text(json.dumps(config(gateway_url, key, model)))
        args = ["goose", "run", "--recipe", recipe, "--no-session", "--output-format", "stream-json",
                "--max-turns", str(max_turns)]
        for k, v in (params or {}).items():
            args += ["--params", f"{k}={v}"]
        env = {"HOME": str(root / "home"), "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
               "GOOSE_PATH_ROOT": str(root), "GOOSE_DISABLE_KEYRING": "1", "GOOSE_TELEMETRY_OFF": "1",
               "OPENAI_API_KEY": key, "LANG": "C.UTF-8"}
        # goose exports its own spans (model turns, tool calls) to the collector.
        for k in ("OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_PROTOCOL"):
            if os.environ.get(k):
                env[k] = os.environ[k]
        env["OTEL_SERVICE_NAME"] = os.environ.get("GOOSE_SERVICE_NAME", "goose")
        if traceparent:
            env["TRACEPARENT"] = traceparent
        proc = await asyncio.create_subprocess_exec(*args, cwd=workspace, env=env, stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        except asyncio.TimeoutError:
            proc.kill()
            result.outcome, result.final = "error", f"goose did not finish within {timeout:.0f}s"
            return result
        parse_stream(out.decode("utf-8", "replace").splitlines(), result)
        if proc.returncode != 0 and not result.pr_url:
            result.outcome = "error"
            result.final = result.final or out.decode("utf-8", "replace")[-500:]
        return result
    finally:
        shutil.rmtree(root, ignore_errors=True)
