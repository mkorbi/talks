"""A minimal async Kubernetes client: just what the platform needs, nothing more.

The MCP server runs with its own service account. It can read catalog requests,
dry-run them (so Kyverno evaluates them), read Argo CD history and events, but
it cannot create anything for real: requests reach the cluster only through Git.
"""

from __future__ import annotations

import os
from typing import Any

import httpx
import yaml

SA_DIR = "/var/run/secrets/kubernetes.io/serviceaccount"
GROUP = "catalog.factory.demo"
VERSION = "v1alpha1"

# kind -> (plural, namespaced)
CATALOG_KINDS = {
    "PostgresDatabase": ("postgresdatabases", True),
    "PreviewEnvironment": ("previewenvironments", False),
}


def catalog_path(kind: str, namespace: str | None = None, name: str | None = None) -> str:
    plural, namespaced = CATALOG_KINDS[kind]
    path = f"/apis/{GROUP}/{VERSION}"
    if namespaced and namespace:
        path += f"/namespaces/{namespace}"
    path += f"/{plural}"
    if name:
        path += f"/{name}"
    return path


class Kube:
    def __init__(self) -> None:
        host = os.environ.get("KUBERNETES_SERVICE_HOST", "kubernetes.default.svc")
        port = os.environ.get("KUBERNETES_SERVICE_PORT", "443")
        ca = f"{SA_DIR}/ca.crt"
        self._client = httpx.AsyncClient(
            base_url=f"https://{host}:{port}",
            verify=ca if os.path.exists(ca) else True,
            timeout=20,
        )

    def _headers(self) -> dict[str, str]:
        # Re-read every time: projected service account tokens rotate.
        with open(f"{SA_DIR}/token") as f:
            return {"Authorization": f"Bearer {f.read().strip()}"}

    async def get(self, path: str) -> dict[str, Any] | None:
        r = await self._client.get(path, headers=self._headers())
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()

    async def list(self, path: str, label_selector: str | None = None, field_selector: str | None = None) -> list[dict[str, Any]]:
        params = {}
        if label_selector:
            params["labelSelector"] = label_selector
        if field_selector:
            params["fieldSelector"] = field_selector
        r = await self._client.get(path, headers=self._headers(), params=params)
        if r.status_code == 404:
            return []
        r.raise_for_status()
        return r.json().get("items", [])

    async def dry_run_apply(self, path: str, obj: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Server-side apply with dryRun=All: admission webhooks (Kyverno) run,
        nothing is stored. Works for new and existing objects alike."""
        r = await self._client.patch(
            path,
            headers={**self._headers(), "Content-Type": "application/apply-patch+yaml"},
            params={"dryRun": "All", "fieldManager": "platform-mcp", "force": "true"},
            content=yaml.safe_dump(obj).encode(),
        )
        try:
            body = r.json()
        except ValueError:
            body = {"message": r.text}
        return r.status_code, body
