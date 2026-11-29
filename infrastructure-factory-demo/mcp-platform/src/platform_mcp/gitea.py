"""platform-gitops through the Gitea API, as factory-bot.

Agents never touch Git. The MCP server turns an allowed request into a branch,
a pull request with labels, and a commit status that records the dry-run.
"""

from __future__ import annotations

import base64
from typing import Any

import httpx

DRY_RUN_CONTEXT = "factory/dry-run"


class Gitea:
    def __init__(self, url: str, public_url: str, token: str, repo: str) -> None:
        self.repo = repo
        self.public_url = public_url.rstrip("/")
        self._c = httpx.AsyncClient(
            base_url=f"{url.rstrip('/')}/api/v1",
            headers={"Authorization": f"token {token}"},
            timeout=20,
        )
        self._labels: dict[str, int] = {}

    def pr_url(self, number: int) -> str:
        return f"{self.public_url}/{self.repo}/pulls/{number}"

    def commit_url(self, sha: str) -> str:
        return f"{self.public_url}/{self.repo}/commit/{sha}"

    async def _req(self, method: str, path: str, **kw: Any) -> Any:
        r = await self._c.request(method, path, **kw)
        if r.status_code == 404:
            return None
        if r.status_code >= 400:
            raise RuntimeError(f"Gitea {method} {path}: {r.status_code} {r.text[:300]}")
        return r.json() if r.content else {}

    async def get_file(self, path: str, ref: str = "main") -> tuple[str, str] | None:
        """(content, blob sha) of a file, or None."""
        data = await self._req("GET", f"/repos/{self.repo}/contents/{path}", params={"ref": ref})
        if not data or isinstance(data, list):
            return None
        return base64.b64decode(data["content"]).decode(), data["sha"]

    async def change_files(self, branch: str, message: str, changes: dict[str, str | None]) -> str:
        """One commit on a new branch from main. changes: path -> content, None deletes.
        Returns the commit sha."""
        files = []
        for path, content in changes.items():
            existing = await self.get_file(path)
            if content is None:
                if existing:
                    files.append({"operation": "delete", "path": path, "sha": existing[1]})
                continue
            op = {"operation": "update" if existing else "create", "path": path,
                  "content": base64.b64encode(content.encode()).decode()}
            if existing:
                op["sha"] = existing[1]
            files.append(op)
        if not files:
            raise ValueError("the change does not modify any file")
        data = await self._req("POST", f"/repos/{self.repo}/contents", json={
            "branch": "main", "new_branch": branch, "message": message, "files": files,
        })
        return data["commit"]["sha"]

    async def label_ids(self, names: list[str]) -> list[int]:
        if not self._labels or any(n not in self._labels for n in names):
            for label in await self._req("GET", f"/repos/{self.repo}/labels", params={"limit": 100}) or []:
                self._labels[label["name"]] = label["id"]
        ids = []
        for name in names:
            if name not in self._labels:  # e.g. team/<new team>
                created = await self._req("POST", f"/repos/{self.repo}/labels",
                                          json={"name": name, "color": "#0969da", "exclusive": True})
                self._labels[name] = created["id"]
            ids.append(self._labels[name])
        return ids

    async def open_pr(self, branch: str, title: str, body: str, labels: list[str]) -> int:
        pr = await self._req("POST", f"/repos/{self.repo}/pulls",
                             json={"head": branch, "base": "main", "title": title, "body": body})
        if labels:
            await self._req("POST", f"/repos/{self.repo}/issues/{pr['number']}/labels",
                            json={"labels": await self.label_ids(labels)})
        return pr["number"]

    async def set_status(self, sha: str, state: str, description: str, target_url: str = "") -> None:
        await self._req("POST", f"/repos/{self.repo}/statuses/{sha}", json={
            "state": state, "context": DRY_RUN_CONTEXT, "description": description[:140], "target_url": target_url,
        })

    async def pulls(self, state: str = "open", limit: int = 50) -> list[dict[str, Any]]:
        return await self._req("GET", f"/repos/{self.repo}/pulls", params={"state": state, "limit": limit}) or []

    async def commit(self, sha: str) -> dict[str, Any] | None:
        return await self._req("GET", f"/repos/{self.repo}/git/commits/{sha}",
                               params={"stat": "true", "files": "true"})
