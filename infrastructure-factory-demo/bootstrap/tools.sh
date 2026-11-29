#!/usr/bin/env bash
# Make sure the pinned kind and kubectl are available. Uses the host binary when
# its version matches versions.env, otherwise downloads the pinned release into
# .bin/ and verifies its sha256. Helm and Docker are taken from the host.
. "$(dirname "$0")/lib.sh"

mkdir -p "$BIN_DIR"

fetch_verified() { # fetch_verified <name> <url> <sha256-url>
  local name=$1 url=$2 sum_url=$3 tmp
  tmp="$(mktemp -d)"
  curl -fsSL -o "$tmp/$name" "$url"
  local want; want="$(curl -fsSL "$sum_url" | awk '{print $1}')"
  local got; got="$(shasum -a 256 "$tmp/$name" | awk '{print $1}')"
  [ "$want" = "$got" ] || die "checksum mismatch for $name ($got != $want)"
  install -m 0755 "$tmp/$name" "$BIN_DIR/$name"
  rm -rf "$tmp"
}

have_version() { # have_version <cmd> <version-string>
  command -v "$1" >/dev/null 2>&1 || return 1
  # Capture first: grep -q exits early, and with pipefail the writer's SIGPIPE
  # would make a matching version look like a mismatch.
  local out
  case "$1" in
    kind) out=$(kind version 2>/dev/null) || return 1; grep -q "kind ${2} " <<<"$out" ;;
    kubectl) out=$(kubectl version --client 2>/dev/null) || return 1; grep -q "Client Version: ${2}$" <<<"$out" ;;
  esac
}

if have_version kind "$KIND_VERSION"; then ok "kind $KIND_VERSION"
else
  log "installing kind $KIND_VERSION into .bin/"
  fetch_verified kind \
    "https://kind.sigs.k8s.io/dl/$KIND_VERSION/kind-$OS-$ARCH" \
    "https://kind.sigs.k8s.io/dl/$KIND_VERSION/kind-$OS-$ARCH.sha256sum"
  ok "kind $KIND_VERSION"
fi

if have_version kubectl "$KUBECTL_VERSION"; then ok "kubectl $KUBECTL_VERSION"
else
  log "installing kubectl $KUBECTL_VERSION into .bin/"
  fetch_verified kubectl \
    "https://dl.k8s.io/release/$KUBECTL_VERSION/bin/$OS/$ARCH/kubectl" \
    "https://dl.k8s.io/release/$KUBECTL_VERSION/bin/$OS/$ARCH/kubectl.sha256"
  ok "kubectl $KUBECTL_VERSION"
fi

command -v helm >/dev/null || die "helm is required (tested with $HELM_TESTED_VERSION)"
helm version --short 2>/dev/null | grep -q '^v4\.' || warn "helm $(helm version --short) differs from tested $HELM_TESTED_VERSION"
ok "helm $(helm version --short | cut -d+ -f1)"

command -v docker >/dev/null || die "docker CLI is required (Docker Desktop, OrbStack or Colima)"
docker info >/dev/null 2>&1 || die "docker engine not reachable${DOCKER_CONTEXT:+ in context $DOCKER_CONTEXT}; start OrbStack or Docker Desktop"
ok "docker engine: $(docker info --format '{{.Name}} / {{.OperatingSystem}}')"

for t in git curl jq; do command -v "$t" >/dev/null || die "$t is required"; done
ok "git, curl, jq"
# The host-side scripts (seed generator, MCP calls of the act scripts, checks)
# run in mcp-platform's Python environment, which make prepull installs.
command -v uv >/dev/null || die "uv is required (https://docs.astral.sh/uv/), it runs the demo's host-side scripts"
ok "uv $(uv --version | cut -d' ' -f2)"
