"""Render the developer agent's headless run: goose or Claude Code stream-json
on stdin (lines that are not JSON, like goose's banner, are skipped).

Prints each platform tool call and its answer in one or two lines, the agent's
own text, and the result. With --summary FILE also writes every call with its
parsed input and output, so a rehearsal can check what happened.
Standard library only.
"""

from __future__ import annotations

import json
import re
import sys
import textwrap
import time

TTY = sys.stdout.isatty()
B, DIM, G, Y, R, C, X = (("\033[1m", "\033[2m", "\033[32m", "\033[33m", "\033[31m", "\033[36m", "\033[0m")
                         if TTY else ("",) * 7)
TOOLS = {"catalog_list_products": "catalog.list_products", "catalog_request": "catalog.request",
         "env_status": "env.status", "factory_metrics": "factory.metrics", "signals_query": "signals.query",
         "change_propose": "change.propose"}


def tool_name(name: str) -> str:
    """mcp__platform__catalog_request (Claude Code) or platform__catalog_request_dc770f5b (goose)."""
    short = re.sub(r"_[0-9a-f]{8}$", "", name.removeprefix("mcp__platform__").removeprefix("platform__"))
    return TOOLS.get(short, short)


def parse(content) -> object:
    if isinstance(content, list):
        content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    try:
        return json.loads(content)
    except (TypeError, ValueError):
        return content


def describe_call(tool: str, args: dict) -> str:
    if tool == "catalog.request":
        params = " ".join(f"{k}={v}" for k, v in (args.get("params") or {}).items())
        return f"{args.get('product')}  {params}  team={args.get('team')}"
    if tool == "env.status":
        wait = args.get("waitForReadySeconds")
        return f"{args.get('claimId')}" + (f"  (wait up to {wait}s)" if wait else "")
    return " ".join(f"{k}={v}" for k, v in args.items())


def describe_result(tool: str, out: object, is_error: bool) -> str:
    if is_error or not isinstance(out, dict):
        return f"{R}error{X}  {str(out)[:300]}"
    if tool == "catalog.request":
        verdict = out.get("verdict")
        if verdict == "denied":
            msgs = " ".join(m.get("message", "") for m in out.get("policyMessages", []))
            return f"{Y}denied{X}   {msgs}"
        if verdict == "allowed":
            return (f"{G}allowed{X}  risk {out.get('riskClass')}, {out.get('costPerDayEur')} EUR/day, "
                    f"{out.get('prUrl')}")
        return f"{Y}{verdict}{X}  {json.dumps(out.get('policyMessages'))[:300]}"
    if tool == "env.status":
        phase = out.get("phase")
        color = G if out.get("ready") else Y
        extra = [out.get("url"), out.get("message") or out.get("waitingFor")]
        if out.get("timeToUsableCapacitySeconds") is not None:
            extra.append(f"usable after {out['timeToUsableCapacitySeconds']}s")
        return f"{color}{phase}{X}  " + "  ".join(str(e) for e in extra if e)
    if tool == "catalog.list_products":
        b = out.get("budget") or {}
        sizes = ", ".join(f"{s['size']} {s['costPerDayEur']:.2f}" for s in out["products"][0].get("sizes", []))
        return f"budget left {b.get('remainingEur')} of {b.get('dailyBudgetEur')} EUR/day; postgres sizes {sizes}"
    return json.dumps(out)[:300]


def main() -> None:
    summary_path = sys.argv[sys.argv.index("--summary") + 1] if "--summary" in sys.argv else None
    calls: list[dict] = []
    pending: dict[str, dict] = {}
    final: dict = {}
    start = time.time()

    def stamp() -> str:
        return f"{DIM}{time.time() - start:5.0f}s{X}"

    text = []  # goose streams the agent's text in chunks
    header_shown = False
    turns = 0
    last_text = ""

    def say(chunk: str) -> None:
        for para in chunk.strip().splitlines():
            for row in textwrap.wrap(para, 100) or [""]:
                print(f"{stamp()}  {C}agent{X}  {row}", flush=True)

    def flush_text() -> None:
        nonlocal last_text
        joined = "".join(text).strip()
        if joined:
            say(joined)
            last_text = joined
        text.clear()

    for line in sys.stdin:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        kind = ev.get("type")
        if kind == "message":  # goose
            msg = ev.get("message", {})
            if not header_shown:
                header_shown = True
                print(f"{stamp()}  {DIM}developer agent (goose){X}", flush=True)
            for part in msg.get("content", []):
                ptype = part.get("type")
                if ptype == "text" and msg.get("role") == "assistant":
                    text.append(part.get("text", ""))
                elif ptype == "toolRequest":
                    flush_text()
                    turns += 1
                    value = (part.get("toolCall") or {}).get("value") or {}
                    tool = tool_name(value.get("name", "?"))
                    call = {"tool": tool, "input": value.get("arguments") or {}, "t": round(time.time() - start, 1)}
                    pending[part.get("id")] = call
                    calls.append(call)
                    print(f"{stamp()}  {B}-> {tool}{X}  {describe_call(tool, call['input'])}", flush=True)
                elif ptype == "toolResponse":
                    call = pending.pop(part.get("id"), None)
                    if call is None:
                        continue
                    result = part.get("toolResult") or {}
                    value = result.get("value") or {}
                    call["output"] = value.get("structuredContent") or parse(value.get("content") or [])
                    call["isError"] = result.get("status") != "success" or bool(value.get("isError"))
                    print(f"{stamp()}     {describe_result(call['tool'], call['output'], call['isError'])}", flush=True)
            continue
        if kind == "complete":  # goose
            flush_text()
            final = {"result": last_text, "is_error": False, "num_turns": turns + 1}
            print(f"{stamp()}  {G}done{X} after {turns + 1} turns, {ev.get('total_tokens', 0)} tokens", flush=True)
            continue
        if kind == "system" and ev.get("subtype") == "init":
            tools = ", ".join(tool_name(t) for t in ev.get("tools", []))
            print(f"{stamp()}  {DIM}developer agent ({ev.get('model')}), tools: {tools}{X}", flush=True)
        elif kind == "assistant":
            for part in ev["message"].get("content", []):
                if part.get("type") == "text" and part.get("text", "").strip():
                    for para in part["text"].strip().splitlines():
                        for row in textwrap.wrap(para, 100) or [""]:
                            print(f"{stamp()}  {C}agent{X}  {row}", flush=True)
                elif part.get("type") == "tool_use":
                    tool = tool_name(part["name"])
                    call = {"tool": tool, "input": part.get("input", {}), "t": round(time.time() - start, 1)}
                    pending[part["id"]] = call
                    calls.append(call)
                    print(f"{stamp()}  {B}-> {tool}{X}  {describe_call(tool, call['input'])}", flush=True)
        elif kind == "user":
            content = ev.get("message", {}).get("content", [])
            for part in content if isinstance(content, list) else []:
                if part.get("type") != "tool_result":
                    continue
                call = pending.pop(part.get("tool_use_id"), None)
                if call is None:
                    continue
                call["output"] = parse(part.get("content"))
                call["isError"] = bool(part.get("is_error"))
                print(f"{stamp()}     {describe_result(call['tool'], call['output'], call['isError'])}", flush=True)
        elif kind == "result":
            final = ev
            status = f"{G}done{X}" if not ev.get("is_error") else f"{R}{ev.get('subtype')}{X}"
            print(f"{stamp()}  {status} after {ev.get('num_turns')} turns, {ev.get('duration_ms', 0) / 1000:.0f}s",
                  flush=True)

    if summary_path:
        with open(summary_path, "w") as f:
            json.dump({"calls": calls, "final": final.get("result"), "isError": final.get("is_error", True),
                       "turns": final.get("num_turns"), "seconds": round(time.time() - start)}, f, indent=2)


if __name__ == "__main__":
    main()
