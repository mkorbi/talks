# Infrastructure Factory demo. Every target is a plain bash script.
SHELL := /bin/bash
.DEFAULT_GOAL := help
.PHONY: help tools images prepull build up down reset rehearse-all offline online record play llm gateway-ui status smoke example example-delete guardrails mcp-check skills-check act1 agent rehearse-act1 act2 rehearse-act2 act3 rehearse-act3

help: ## List the targets
	@grep -E '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  \033[1m%-15s\033[0m %s\n", $$1, $$2}'

tools: ## Install the pinned kind and kubectl into .bin/ when the host versions differ
	@bootstrap/tools.sh

images: ## Regenerate bootstrap/images.txt after changing versions.env
	@bootstrap/list-images.sh

prepull: ## Cache every chart and image locally so make up works offline
	@bootstrap/prepull.sh

build: ## Rebuild the demo images, load them into kind, redeploy the platform services
	@bootstrap/build-images.sh && bootstrap/load-images.sh --built && bootstrap/platform-services.sh

up: ## Create the kind cluster and install the platform
	@bootstrap/up.sh

down: ## Delete the cluster (keeps the offline cache and the passwords)
	@bootstrap/down.sh

llm: ## Apply LLM_BACKEND, HOSTED_MODEL, OLLAMA_* and ANTHROPIC_API_KEY from .env to the gateway and agents
	@bootstrap/platform-services.sh

gateway-ui: ## agentgateway's admin UI on http://localhost:15000/ui (port-forward, Ctrl-C to stop)
	@echo "agentgateway admin UI: http://localhost:15000/ui (Ctrl-C to stop)"
	@KUBECONFIG=.state/kubeconfig kubectl -n factory-platform port-forward deploy/agentgateway 15000:15000

status: ## URLs, credentials, Argo CD state, memory
	@bootstrap/status.sh

smoke: ## GitOps round trip: PR, merge, Argo CD sync, cluster
	@bootstrap/smoke-gitops.sh

example: ## Commit the example catalog requests, wait for Postgres and the preview URL
	@bootstrap/example.sh

example-delete: ## Remove the example catalog requests again
	@bootstrap/example.sh delete

guardrails: ## Dry-run catalog requests through the Kyverno policies, compare verdicts
	@bootstrap/guardrails-check.sh

mcp-check: ## Call the platform MCP server through agentgateway as each agent identity
	@bootstrap/mcp-check.sh

reset: ## Back to the demo start state in under a minute (no cluster rebuild)
	@demo/reset.sh

skills-check: ## Check the Agent Skills in skills/ against the specification
	@uv run -q --project mcp-platform python bootstrap/skills_check.py skills

act1: ## Act I: clean team checkout, open Grafana and Gitea, print the developer agent's prompt
	@demo/act1.sh

agent: ## Start the developer agent (Claude Code, platform MCP server only) for Act I
	@agents/developer/run.sh

rehearse-act1: ## Run Act I unattended RUNS times (default 1) and check every step
	@demo/rehearse-act1.sh $(or $(RUNS),1)

act2: ## Act II: CI deploys a faulty build; wait for the alert and the platform agent's rollback PR
	@demo/act2.sh

rehearse-act2: ## Run Act II unattended RUNS times (default 1), approving as the presenter
	@demo/rehearse-act2.sh $(or $(RUNS),1)

act3: ## Act III: run the optimizer; print and open its PR against the catalog defaults
	@demo/act3.sh

rehearse-act3: ## Run Act III unattended RUNS times (default 1), approving as platform-team
	@demo/rehearse-act3.sh $(or $(RUNS),1)

rehearse-all: ## RUNS cycles of reset + Act I + II + III with a summary (OFFLINE=1: without internet)
	@demo/rehearse-all.sh $(or $(RUNS),1)

offline: ## Simulate the venue without internet: the cluster may only reach this Mac
	@bootstrap/offline.sh on

online: ## Undo make offline
	@bootstrap/offline.sh off

record: ## Record all three acts into demo/fallback/act{1,2,3}.cast (starts with make reset)
	@demo/fallback/record-acts.sh

play: ## Replay a recorded act on stage: make play ACT=2
	@uv run -q --project mcp-platform python demo/fallback/play.py demo/fallback/act$(or $(ACT),1).cast
