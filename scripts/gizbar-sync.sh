#!/usr/bin/env bash
set -euo pipefail

REPO="/home/bot/gizbar-docker"
MARKER="$REPO/.deployed_commit"
LOCK="/run/lock/gizbar-sync.lock"

exec 9>"$LOCK"
flock -n 9 || exit 0

cd "$REPO"

REMOTE_SHA="$(sudo -u bot -H git ls-remote origin refs/heads/main | awk 'NR==1 {print $1}')"
if [[ ! "$REMOTE_SHA" =~ ^[0-9a-f]{40}$ ]]; then
  logger -t gizbar-sync "failed to resolve origin/main"
  exit 1
fi

DEPLOYED_SHA="$(cat "$MARKER" 2>/dev/null || true)"
if [[ "$REMOTE_SHA" == "$DEPLOYED_SHA" ]]; then
  exit 0
fi

sudo -u bot -H git fetch -q origin main
sudo -u bot -H git cat-file -e "$REMOTE_SHA^{commit}"

if [[ "$DEPLOYED_SHA" =~ ^[0-9a-f]{40}$ ]] && sudo -u bot -H git cat-file -e "$DEPLOYED_SHA^{commit}" 2>/dev/null; then
  CHANGED="$(sudo -u bot -H git diff --name-only "$DEPLOYED_SHA" "$REMOTE_SHA")"
else
  CHANGED=$'Dockerfile\ncompose.yaml\npackage.json\nindex.js'
fi

# Deploy exactly the tracked files from GitHub. Untracked local backup files and
# Docker volumes are intentionally left untouched.
sudo -u bot -H git checkout "$REMOTE_SHA" -- .

if grep -Eq '^(Dockerfile|compose\.yaml|package\.json|package-lock\.json)$' <<<"$CHANGED"; then
  /usr/bin/docker compose up -d --build
else
  /usr/bin/docker restart gizbar >/dev/null
fi

printf '%s\n' "$REMOTE_SHA" > "$MARKER"
chown bot:bot "$MARKER"
logger -t gizbar-sync "deployed ${REMOTE_SHA:0:12}"
