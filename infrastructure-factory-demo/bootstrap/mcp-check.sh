#!/usr/bin/env bash
# Milestone 4 check, run from the host like the agents: see bootstrap/mcp_check.py.
. "$(dirname "$0")/lib.sh"
cd "$ROOT"
uv run -q --project "$ROOT/mcp-platform" python "$ROOT/bootstrap/mcp_check.py"
