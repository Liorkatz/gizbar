#!/usr/bin/env bash
set -euo pipefail

REPO="/home/bot/gizbar-docker"
MARKER="$REPO/.deployed_commit"
LOCK="/run/lock/gizbar-sync.lock"
RECOVERY_MARKER="/var/lib/gizbar-recovery-20260906.done"

exec 9>"$LOCK"
flock -n 9 || exit 0

# One-time host recovery. This deliberately touches only disposable package
# cache and the two GitHub runner services. WhatsApp auth/data and Docker
# volumes are never removed or pruned here.
if [[ ! -f "$RECOVERY_MARKER" ]]; then
  logger -t gizbar-sync "starting one-time safe host recovery"

  if [[ "$(id -u)" -eq 0 ]]; then
    /usr/bin/apt-get clean || true

    /usr/bin/systemctl restart actions.runner.Liorkatz-bets_bot.bets-bot-pi.service || true
    /usr/bin/systemctl restart actions.runner.Liorkatz-gizbar.gizbar-pi.service || true

    sleep 3
    BETS_STATE="$(/usr/bin/systemctl is-active actions.runner.Liorkatz-bets_bot.bets-bot-pi.service 2>/dev/null || true)"
    GIZBAR_STATE="$(/usr/bin/systemctl is-active actions.runner.Liorkatz-gizbar.gizbar-pi.service 2>/dev/null || true)"
    FREE_KB="$(df -Pk / | awk 'NR==2 {print $4}')"

    logger -t gizbar-sync "recovery result free_kb=${FREE_KB:-unknown} bets=${BETS_STATE:-unknown} gizbar=${GIZBAR_STATE:-unknown}"

    if [[ "$BETS_STATE" == "active" && "$GIZBAR_STATE" == "active" ]]; then
      printf 'completed=%s\nfree_kb=%s\n' "$(date -Is)" "${FREE_KB:-unknown}" > "$RECOVERY_MARKER"
    fi
  else
    logger -t gizbar-sync "recovery skipped because service is not running as root"
  fi
fi

cd "$REPO"

REMOTE_SHA="$(runuser -u bot -- env HOME=/home/bot git ls-remote origin refs/heads/main | awk 'NR==1 {print $1}')"
if [[ ! "$REMOTE_SHA" =~ ^[0-9a-f]{40}$ ]]; then
  logger -t gizbar-sync "failed to resolve origin/main"
  exit 1
fi

DEPLOYED_SHA="$(cat "$MARKER" 2>/dev/null || true)"
if [[ "$REMOTE_SHA" == "$DEPLOYED_SHA" ]]; then
  exit 0
fi

runuser -u bot -- env HOME=/home/bot git fetch -q origin main
runuser -u bot -- env HOME=/home/bot git cat-file -e "$REMOTE_SHA^{commit}"

if [[ "$DEPLOYED_SHA" =~ ^[0-9a-f]{40}$ ]] && runuser -u bot -- env HOME=/home/bot git cat-file -e "$DEPLOYED_SHA^{commit}" 2>/dev/null; then
  CHANGED="$(runuser -u bot -- env HOME=/home/bot git diff --name-only "$DEPLOYED_SHA" "$REMOTE_SHA" || true)"
else
  CHANGED=$'Dockerfile\ncompose.yaml\npackage.json\nindex.js'
fi

# Deploy exactly tracked files. Untracked backups and Docker volumes remain.
runuser -u bot -- env HOME=/home/bot git checkout "$REMOTE_SHA" -- .

if grep -Eq '^(Dockerfile|compose\.yaml|package\.json|package-lock\.json)$' <<<"$CHANGED"; then
  FREE_KB="$(df -Pk / | awk 'NR==2 {print $4}')"
  if [[ -z "$FREE_KB" || "$FREE_KB" -lt 716800 ]]; then
    logger -t gizbar-sync "refusing Docker build: free_kb=${FREE_KB:-unknown}"
    exit 1
  fi
  /usr/bin/docker compose up -d --build
else
  /usr/bin/docker restart gizbar >/dev/null
fi

printf '%s\n' "$REMOTE_SHA" > "$MARKER"
chown bot:bot "$MARKER"
logger -t gizbar-sync "deployed ${REMOTE_SHA:0:12}"
