"""Who may merge what. Pure functions, unit-tested.

    low     dry-run passed                       -> merge, no human involved
    medium  dry-run passed + a human approved    -> merge
    high    dry-run passed + platform-team approved -> merge
    Any change to the catalog defaults (kind/composition) or a PR without a risk
    label counts as high.

A platform-team approval is a review Gitea marks "official": the branch
protection of main whitelists platform-team as approvers, so Gitea itself checks
the membership (the bot may not read a team it is not in).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

BOTS = {"factory-bot", "merge-bot", "argocd", "gitea-admin"}


@dataclass
class Decision:
    action: str          # "merge" or "wait"
    risk: str
    approval: str        # "none", "human" or "platform-team"
    reason: str
    approved_by: str = ""


def risk_of(labels: set[str]) -> str:
    if "kind/composition" in labels:
        return "high"
    for risk in ("high", "medium", "low"):
        if f"risk/{risk}" in labels:
            return risk
    return "high"


def decide(labels: set[str], dry_run_passed: bool, reviews: list[dict[str, Any]]) -> Decision:
    risk = risk_of(labels)
    if not dry_run_passed:
        return Decision("wait", risk, "none", "waiting for a passing dry-run (status factory/dry-run)")
    valid = [r for r in reviews
             if r.get("state") == "APPROVED" and not r.get("stale") and not r.get("dismissed")
             and r["user"]["login"] not in BOTS]
    approvals = [r["user"]["login"] for r in valid]
    rejected = any(r.get("state") == "REQUEST_CHANGES" and not r.get("dismissed") for r in reviews)
    if rejected:
        return Decision("wait", risk, "human", "changes were requested")
    if risk == "low":
        return Decision("merge", risk, "none", "risk low and the dry-run passed: merged without a human")
    if risk == "medium":
        if approvals:
            return Decision("merge", risk, "human", f"risk medium, approved by {approvals[0]}", approvals[0])
        return Decision("wait", risk, "human", "risk medium: waiting for an approving review from a human")
    team_approvals = [r["user"]["login"] for r in valid if r.get("official")]
    if team_approvals:
        return Decision("merge", risk, "platform-team", f"risk high, approved by platform-team member "
                        f"{team_approvals[0]}", team_approvals[0])
    return Decision("wait", risk, "platform-team",
                    "risk high: waiting for an approving review from a member of platform-team")


def product_of(paths: list[str]) -> str:
    for p in paths:
        name = p.rsplit("/", 1)[-1]
        if p.startswith("platform/"):
            return "catalog"
        if name.startswith("postgresdatabase-"):
            return "postgres"
        if name.startswith("previewenvironment-"):
            return "preview"
    return "other"
