"""Call one platform tool through agentgateway as one identity; print the JSON.

    platform_call.py <developer|platform|optimizer|ci> <tool> '<json args>'

The act scripts use it for the steps that are not the agent's job (the CI
pipeline's deploy, preparing Act I's end state), so those go through the same
contract, policies, pull requests and traces as everything else.
Exits 1 when the tool reports an error.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

import httpx2
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client

KEY_NAMES = {"developer": "DEVELOPER_AGENT_KEY", "platform": "PLATFORM_AGENT_KEY",
             "optimizer": "OPTIMIZER_AGENT_KEY", "ci": "CI_PIPELINE_KEY"}


async def main(identity: str, tool: str, args: dict) -> int:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, ".state", "agent-keys.env")) as f:
        keys = dict(line.strip().split("=", 1) for line in f if "=" in line)
    gateway = os.environ.get("GATEWAY_URL", "http://localhost:30400")
    client = httpx2.AsyncClient(headers={"Authorization": f"Bearer {keys[KEY_NAMES[identity]]}"}, timeout=120)
    async with Client(streamable_http_client(f"{gateway}/mcp", http_client=client)) as c:
        r = await c.call_tool(tool, args)
    data = r.structured_content
    if data is None:
        data = {"text": "".join(getattr(p, "text", "") for p in r.content)}
    print(json.dumps(data))
    return 1 if r.is_error else 0


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] not in KEY_NAMES:
        sys.exit(__doc__)
    sys.exit(asyncio.run(main(sys.argv[1], sys.argv[2], json.loads(sys.argv[3]))))
