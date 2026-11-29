#!/usr/bin/env bash
# Put the catalog defaults (the line) back to the template, through the normal
# GitOps path, and close open proposals against them. Used by make act3.
. "$(dirname "$0")/../bootstrap/lib.sh"
load_creds
load_tokens
repo="/repos/$GITEA_ORG/$GITOPS_REPO"
path="platform/catalog/catalog-defaults.yaml"

closed=0
for n in $(gitea_as "$FACTORY_BOT_TOKEN" GET "$repo/pulls?state=open&limit=50" \
  | jq -r '.[] | select(any(.labels[]; .name == "kind/composition")) | .number'); do
  gitea_as "$FACTORY_BOT_TOKEN" PATCH "$repo/pulls/$n" '{"state":"closed"}' >/dev/null
  closed=$((closed + 1))
done

want="$CACHE_DIR/catalog-defaults.yaml"
render_file "$ROOT/catalog/catalog-defaults.yaml" "$want"
current=$(gitea_as "$FACTORY_BOT_TOKEN" GET "$repo/contents/$path?ref=main")
if [ "$(jq -r '.content | gsub("\n"; "")' <<<"$current")" = "$(base64 <"$want" | tr -d '\n')" ]; then
  ok "catalog defaults are the template's (closed $closed open proposals)"
  exit 0
fi
files=$(jq -nc --arg p "$path" --arg c "$(base64 <"$want" | tr -d '\n')" --arg s "$(jq -r .sha <<<"$current")" \
  '[{operation: "update", path: $p, content: $c, sha: $s}]')
read -r pr sha <<<"$(gitops_change "Restore the catalog defaults to the demo start state" "$files")"
retry 120 "Argo CD platform-config at ${sha:0:12}" app_at_head platform-config "$sha"
ok "catalog defaults restored (PR #$pr), closed $closed open proposals"
