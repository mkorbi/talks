"""Settings from the environment. Defaults match the in-cluster deployment."""

import os
from dataclasses import dataclass, field


def _env(key: str, default: str) -> str:
    return os.environ.get(key, default)


@dataclass(frozen=True)
class Settings:
    gitea_url: str = field(default_factory=lambda: _env("GITEA_URL", "http://gitea-http.gitea.svc.cluster.local:3000"))
    gitea_public_url: str = field(default_factory=lambda: _env("GITEA_PUBLIC_URL", "http://localhost:30030"))
    gitea_token: str = field(default_factory=lambda: _env("GITEA_TOKEN", ""))
    gitops_repo: str = field(default_factory=lambda: _env("GITOPS_REPO", "factory/platform-gitops"))
    prometheus_url: str = field(default_factory=lambda: _env("PROMETHEUS_URL", "http://prometheus-server.observability.svc.cluster.local"))
    alertmanager_url: str = field(default_factory=lambda: _env("ALERTMANAGER_URL", "http://prometheus-alertmanager.observability.svc.cluster.local:9093"))
    jaeger_public_url: str = field(default_factory=lambda: _env("JAEGER_PUBLIC_URL", "http://localhost:30686"))
    identity_header: str = field(default_factory=lambda: _env("IDENTITY_HEADER", "x-factory-agent"))
    team_header: str = field(default_factory=lambda: _env("TEAM_HEADER", "x-factory-team"))
    catalog_namespace: str = "factory-system"
    port: int = field(default_factory=lambda: int(_env("PORT", "8080")))


settings = Settings()
