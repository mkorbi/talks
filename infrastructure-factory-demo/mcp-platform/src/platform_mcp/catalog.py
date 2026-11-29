"""Catalog contracts: products, prices, request rendering, policy verdicts.

Pure functions only, so they are unit-tested without a cluster.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

import yaml

API_VERSION = "catalog.factory.demo/v1alpha1"
PRODUCTS = {
    "PostgresDatabase": "postgres",
    "PreviewEnvironment": "preview",
}
ALIASES = {
    "postgres": "PostgresDatabase", "postgresql": "PostgresDatabase", "postgresdatabase": "PostgresDatabase",
    "database": "PostgresDatabase", "db": "PostgresDatabase",
    "preview": "PreviewEnvironment", "previewenvironment": "PreviewEnvironment", "preview-environment": "PreviewEnvironment",
}
SIZE_ORDER = ["XS", "S", "M", "L"]
DNS_LABEL = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")


class RequestError(ValueError):
    """A request that does not fit the contract. The message tells the agent what to fix."""


def product_kind(product: str) -> str:
    kind = ALIASES.get(product.strip().lower().replace("_", ""), product.strip())
    if kind not in PRODUCTS:
        raise RequestError(f"Unknown product {product!r}. Products: PostgresDatabase, PreviewEnvironment.")
    return kind


def slug(value: str, limit: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return s[:limit].strip("-") or "x"


@dataclass
class Catalog:
    data: dict[str, Any]

    @classmethod
    def from_configmap(cls, cm: dict[str, Any]) -> "Catalog":
        return cls(yaml.safe_load(cm["data"]["catalog.yaml"]))

    @property
    def postgres(self) -> dict[str, Any]:
        return self.data["postgres"]

    @property
    def preview(self) -> dict[str, Any]:
        return self.data["preview"]

    def default_size(self) -> str:
        return self.postgres["defaults"]["size"]

    def size_cost(self, size: str) -> float:
        return float(self.postgres["sizes"][size]["costPerDayEur"])

    def claim_cost(self, claim: dict[str, Any]) -> float:
        if claim["kind"] == "PostgresDatabase":
            return self.size_cost(claim["spec"].get("size") or self.default_size())
        return float(self.preview["costPerDayEur"])

    def products(self) -> list[dict[str, Any]]:
        pg, pv = self.postgres, self.preview
        return [
            {
                "product": "PostgresDatabase",
                "description": pg["description"],
                "sloTarget": pg["slo"],
                "regions": pg["regions"],
                "dataClasses": pg["dataClasses"],
                "defaultSize": pg["defaults"]["size"],
                "sizes": [
                    {"size": s, "costPerDayEur": float(v["costPerDayEur"]), "cpu": v["cpu"],
                     "memory": v["memory"], "storage": v["storage"]}
                    for s, v in sorted(pg["sizes"].items(), key=lambda kv: SIZE_ORDER.index(kv[0]))
                ],
                "params": {
                    "name": "optional, DNS name; defaults to <team>-db",
                    "size": "optional, one of the sizes; defaults to defaultSize",
                    "region": "required, one of regions",
                    "dataClass": "required, one of dataClasses",
                },
            },
            {
                "product": "PreviewEnvironment",
                "description": pv["description"],
                "sloTarget": pv["slo"],
                "regions": pv["regions"],
                "dataClasses": pv["dataClasses"],
                "costPerDayEur": float(pv["costPerDayEur"]),
                "defaultTtlHours": pv["defaults"]["ttlHours"],
                "params": {
                    "name": "optional, DNS name; defaults to <service>-<branch>",
                    "service": "required, the service to deploy, e.g. checkout",
                    "branch": "required, the git branch; the image tag is derived from it",
                    "region": "required, one of regions",
                    "database": "optional, name of a PostgresDatabase of the same team to connect to",
                    "ttlHours": "optional, hours until the environment is removed",
                    "imageTag": "optional, overrides the image tag derived from the branch",
                },
            },
        ]


EXAMPLE_PARAMS = {
    "PostgresDatabase": '{"name": "checkout-db", "size": "<size class>", "region": "eu", "dataClass": "internal"}',
    "PreviewEnvironment": '{"service": "checkout", "branch": "feature-x", "region": "eu", "database": "checkout-db"}',
}


def render_claim(kind: str, params: dict[str, Any], team: str, justification: str,
                 identity: str, requested_at: str, trace_id: str = "") -> dict[str, Any]:
    """Turn an agent's request into the manifest that goes to Git."""
    params = dict(params or {})
    # Enum values are lower case in the contract; agents sometimes shout them.
    for key in ("region", "dataClass"):
        if isinstance(params.get(key), str):
            params[key] = params[key].strip().lower()
    nested = [k for k, v in params.items() if isinstance(v, dict) and k != "database"]
    if nested:
        # Show the agent its own parameters for this product, flattened, so the
        # fix does not change what it asked for (an example size would).
        own = next((params[k] for k in nested if ALIASES.get(k.lower().replace("_", ""), k) == kind), None)
        example = json.dumps(own) if own else EXAMPLE_PARAMS[kind]
        raise RequestError(
            f"params must hold the parameters of one {kind} directly, not objects under "
            f"{', '.join(nested)}. Request one product per catalog.request call: product {kind} "
            f"with params {example}.")
    if not team or not DNS_LABEL.match(team):
        raise RequestError("team must be a DNS label such as 'checkout'.")
    if not justification or len(justification.strip()) < 10:
        raise RequestError("justification must say in one sentence why the team needs this (at least 10 characters).")
    annotations = {
        "factory.demo/requested-at": requested_at,
        "factory.demo/requested-by": identity,
    }
    if trace_id:
        annotations["factory.demo/trace-id"] = trace_id
    labels = {"factory.demo/team": team}

    if kind == "PostgresDatabase":
        missing = [p for p in ("region", "dataClass") if not params.get(p)]
        if missing:
            raise RequestError(f"PostgresDatabase needs params {', '.join(missing)}, "
                               f"for example {EXAMPLE_PARAMS[kind]}.")
        name = params.get("name") or f"{team}-db"
        spec: dict[str, Any] = {"team": team}
        if params.get("size"):
            spec["size"] = str(params["size"]).upper()
        spec.update(region=params["region"], dataClass=params["dataClass"], justification=justification.strip())
        metadata = {"name": name, "namespace": f"team-{team}"}
    else:
        missing = [p for p in ("service", "branch", "region") if not params.get(p)]
        if missing:
            raise RequestError(f"PreviewEnvironment needs params {', '.join(missing)}, "
                               f"for example {EXAMPLE_PARAMS[kind]}.")
        name = params.get("name") or f"{slug(params['service'], 20)}-{slug(params['branch'], 30)}"
        spec = {"team": team, "service": params["service"], "branch": params["branch"], "region": params["region"]}
        for key in ("imageTag", "ttlHours"):
            if params.get(key):
                spec[key] = int(params[key]) if key == "ttlHours" else str(params[key])
        db = params.get("database")
        if isinstance(db, dict):
            db = db.get("name")
        if db:
            spec["database"] = {"name": db}
        spec["justification"] = justification.strip()
        metadata = {"name": name}

    if not DNS_LABEL.match(name):
        raise RequestError(f"name {name!r} must be a DNS label: lowercase letters, digits and '-'.")
    metadata.update(labels=labels, annotations=annotations)
    return {"apiVersion": API_VERSION, "kind": kind, "metadata": metadata, "spec": spec}


def claim_id(claim: dict[str, Any]) -> str:
    m = claim["metadata"]
    return "/".join(p for p in (claim["kind"], m.get("namespace"), m["name"]) if p)


def parse_claim_id(value: str) -> tuple[str, str | None, str]:
    parts = value.strip("/").split("/")
    kind = product_kind(parts[0])
    if kind == "PostgresDatabase" and len(parts) == 3:
        return kind, parts[1], parts[2]
    if kind == "PreviewEnvironment" and len(parts) == 2:
        return kind, None, parts[1]
    raise RequestError("claimId looks like PostgresDatabase/<namespace>/<name> or PreviewEnvironment/<name>, "
                       "as returned by catalog.request.")


def git_path(claim: dict[str, Any]) -> str:
    team = claim["spec"]["team"]
    return f"teams/{team}/{claim['kind'].lower()}-{claim['metadata']['name']}.yaml"


def to_yaml(claim: dict[str, Any]) -> str:
    return yaml.safe_dump(claim, sort_keys=False)


_POLICY_MSG = re.compile(r"Policy (?P<policy>[a-z0-9-]+) failed: ")


def parse_denial(status: int, body: dict[str, Any]) -> list[dict[str, str]]:
    """Admission and schema errors from a dry-run, one entry per reason, verbatim."""
    message = body.get("message") or str(body)
    if "denied the request:" in message:
        rest = message.split("denied the request:", 1)[1].strip()
        parts = list(_POLICY_MSG.finditer(rest))
        if parts:
            out = []
            for i, m in enumerate(parts):
                end = parts[i + 1].start() if i + 1 < len(parts) else len(rest)
                text = rest[m.end():end].strip().rstrip(";,").strip().strip('"')
                out.append({"policy": m.group("policy"), "message": text})
            return out
        return [{"policy": "admission", "message": rest}]
    if status == 422:
        # Schema validation of the product contract (XRD), e.g. an unsupported size.
        causes = body.get("details", {}).get("causes") or []
        msgs = [f"{c.get('field', '')}: {c.get('message', '')}".strip(": ") for c in causes] or [message]
        return [{"policy": "contract", "message": m} for m in msgs]
    return [{"policy": "error", "message": message}]


_ALLOWED_SIZES = re.compile(r"Allowed sizes: (?P<sizes>[A-Z, ]+)\.")
_SET_REGION = re.compile(r"Set region: (?P<region>[a-z]+)")


def suggest_params(params: dict[str, Any], denials: list[dict[str, str]]) -> dict[str, Any] | None:
    """The request with every correction the policy messages spell out applied:
    the largest size that fits the budget, the region the team must use. None
    when the messages leave the choice to the agent (for example no size fits)."""
    fixed = dict(params)
    for d in denials:
        if m := _ALLOWED_SIZES.search(d["message"]):
            sizes = [s.strip() for s in m.group("sizes").split(",") if s.strip()]
            if not sizes:
                return None
            fixed["size"] = sizes[-1]  # listed smallest first
        elif m := _SET_REGION.search(d["message"]):
            fixed["region"] = m.group("region")
        else:
            return None
    return fixed if fixed != params else None


def team_binding_denial(identity: str, bound: str | None, team: str) -> dict[str, str] | None:
    """agentgateway binds every key to a team (key metadata, sent as a header);
    "*" is a platform-wide agent. None when the caller may act for this team."""
    if bound == "*" or (bound and bound == team):
        return None
    if not bound:
        return {"policy": "team-binding", "message": (
            f"Denied by policy team-binding: {identity} has no team binding from agentgateway, so it may "
            "not request for any team.")}
    return {"policy": "team-binding", "message": (
        f"Denied by policy team-binding: {identity} acts for team {bound} and may not request for team "
        f"{team}. Request for team {bound}, or ask team {team} to request it.")}


def money(value: float) -> str:
    return f"{value:.2f}"
