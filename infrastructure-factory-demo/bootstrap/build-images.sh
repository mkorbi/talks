#!/usr/bin/env bash
# Build the demo's own images for the host platform:
#   factory.local/checkout:good|faulty      sample service (FAULT=pool for faulty)
#   factory.local/checkout:express-checkout the good build, as CI would have
#                                           pushed it for the Act I branch
#   factory.local/platform-mcp:<hash>       platform MCP server
#   factory.local/merge-bot:<hash>          merge bot
#   factory.local/platform-agent:<hash>     platform agent (Act II)
#   factory.local/optimizer:<hash>          optimizer agent (Act III)
# The platform images are tagged with a hash of their sources, never latest.
# Writes .cache/built-images.env (tags) and .cache/built-images.txt (all refs).
. "$(dirname "$0")/lib.sh"

src_hash() { # src_hash <dir>...: hash of the files that go into the image
  local d
  for d in "$@"; do
    (cd "$d" && find . -type f \( -name '*.py' -o -name '*.toml' -o -name 'uv.lock' -o -name 'Dockerfile' \
      -o -name '*.go' -o -name 'go.*' -o -name '*.md' -o -name 'recipe.yaml' \) \
      -not -path './.venv/*' -not -path './seed/*' | LC_ALL=C sort | xargs shasum -a 256)
  done | shasum -a 256 | cut -c1-12
}

build() { # build <ref> <context> [build args...]
  local ref=$1 ctx=$2; shift 2
  if docker image inspect "$ref" >/dev/null 2>&1 && [[ "$ref" != *checkout* ]]; then ok "$ref (cached)"; return; fi
  docker buildx build --quiet --load --platform "$PLATFORM" "$@" -t "$ref" "$ctx" >/dev/null
  ok "$ref"
}

log "building demo images"
go_args=(--build-arg GO_BUILD_IMAGE="$GO_BUILD_IMAGE" --build-arg RUNTIME_BASE_IMAGE="$RUNTIME_BASE_IMAGE")
build factory.local/checkout:good "$ROOT/apps/checkout" "${go_args[@]}" --build-arg FAULT= --build-arg VERSION=good
build factory.local/checkout:faulty "$ROOT/apps/checkout" "${go_args[@]}" --build-arg FAULT=pool --build-arg VERSION=faulty
# Preview environments deploy the image tag of their branch (catalog contract).
docker tag factory.local/checkout:good factory.local/checkout:express-checkout
ok "factory.local/checkout:express-checkout (branch image of Act I)"

py_args=(--build-arg PYTHON_IMAGE="$PYTHON_IMAGE" --build-arg UV_IMAGE="$UV_IMAGE")
MCP_PLATFORM_IMAGE="factory.local/platform-mcp:$(src_hash "$ROOT/mcp-platform")"
MERGE_BOT_IMAGE="factory.local/merge-bot:$(src_hash "$ROOT/merge-bot")"
build "$MCP_PLATFORM_IMAGE" "$ROOT/mcp-platform" "${py_args[@]}"
build "$MERGE_BOT_IMAGE" "$ROOT/merge-bot" "${py_args[@]}"
# The in-cluster agents run goose (AAIF): the static Linux build of the pinned
# release, checksum-verified, downloaded once (make prepull) into .cache/goose/.
goose_binary() {
  local arch=aarch64 sum=$GOOSE_SHA256_ARM64
  [ "$ARCH" = amd64 ] && { arch=x86_64; sum=$GOOSE_SHA256_AMD64; }
  local tgz="$CACHE_DIR/goose/goose-$arch-unknown-linux-musl.tar.gz" bin="$CACHE_DIR/goose/bin/goose-$ARCH"
  mkdir -p "$CACHE_DIR/goose/bin"
  if [ ! -f "$tgz" ]; then
    curl -fsSL -o "$tgz.tmp" "https://github.com/aaif-goose/goose/releases/download/$GOOSE_VERSION/${tgz##*/}"
    mv "$tgz.tmp" "$tgz"
  fi
  [ "$(shasum -a 256 "$tgz" | cut -d' ' -f1)" = "$sum" ] || die "checksum mismatch for ${tgz##*/}"
  [ -f "$bin" ] || { tar -xzf "$tgz" -C "$CACHE_DIR/goose/bin" ./goose && mv "$CACHE_DIR/goose/bin/goose" "$bin"; }
  ok "goose $GOOSE_VERSION for linux/$ARCH (checksum verified)"
}
goose_binary

# The agents build from agents/ (with the shared kit), their skill from skills/,
# AGENTS.md of the GitOps repo and the goose binary from named contexts.
agent_args=("${py_args[@]}" --build-context "skills=$ROOT/skills" \
  --build-context "gitops=$ROOT/gitops/platform-gitops" --build-context "goose=$CACHE_DIR/goose/bin")
agent_hash() { # agent_hash <agent> <skill>
  printf '%s %s' "$(src_hash "$ROOT/agents/$1" "$ROOT/agents/kit" "$ROOT/skills/$2")" \
    "$(shasum -a 256 "$ROOT/gitops/platform-gitops/AGENTS.md" | cut -c1-12) $GOOSE_VERSION" | shasum -a 256 | cut -c1-12
}
PLATFORM_AGENT_IMAGE="factory.local/platform-agent:$(agent_hash platform-agent roll-back-a-bad-deploy)"
build "$PLATFORM_AGENT_IMAGE" "$ROOT/agents" "${agent_args[@]}" -f "$ROOT/agents/platform-agent/Dockerfile"
OPTIMIZER_IMAGE="factory.local/optimizer:$(agent_hash optimizer improve-the-line)"
build "$OPTIMIZER_IMAGE" "$ROOT/agents" "${agent_args[@]}" -f "$ROOT/agents/optimizer/Dockerfile"

{
  echo "MCP_PLATFORM_IMAGE=$MCP_PLATFORM_IMAGE"
  echo "MERGE_BOT_IMAGE=$MERGE_BOT_IMAGE"
  echo "PLATFORM_AGENT_IMAGE=$PLATFORM_AGENT_IMAGE"
  echo "OPTIMIZER_IMAGE=$OPTIMIZER_IMAGE"
} >"$BUILT_IMAGES_ENV"
printf '%s\n' factory.local/checkout:good factory.local/checkout:faulty factory.local/checkout:express-checkout \
  "$MCP_PLATFORM_IMAGE" "$MERGE_BOT_IMAGE" "$PLATFORM_AGENT_IMAGE" "$OPTIMIZER_IMAGE" \
  >"$CACHE_DIR/built-images.txt"
