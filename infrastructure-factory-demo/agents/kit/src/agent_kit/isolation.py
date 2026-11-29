"""Fail closed: an agent starts work only once its NetworkPolicy is in force.

A new pod's NetworkPolicy is programmed a few seconds after the pod starts
(measured with kindnet: open at 0s, blocked at 5s). Until then the pod could
reach anything in the cluster. So before its first step an agent checks that
a destination the policy forbids (the Kubernetes API by default) is
unreachable, waits while it still is, and refuses to run if it stays reachable.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time

log = logging.getLogger("agent-kit")


async def reachable(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, asyncio.TimeoutError):
        return False
    writer.close()
    return True


async def wait_until_isolated(probe: str | None = None, timeout: float = 30.0) -> float:
    """Seconds it took until the forbidden destination became unreachable."""
    probe = probe or os.environ.get("ISOLATION_PROBE", "kubernetes.default.svc:443")
    host, port = probe.rsplit(":", 1)
    start = time.monotonic()
    while await reachable(host, int(port)):
        if time.monotonic() - start > timeout:
            raise RuntimeError(f"{probe} is still reachable after {timeout:.0f}s: the NetworkPolicy is not in force, "
                               "refusing to run")
        await asyncio.sleep(1)
    waited = time.monotonic() - start
    log.info("isolated: %s unreachable after %.1fs", probe, waited)
    return waited
