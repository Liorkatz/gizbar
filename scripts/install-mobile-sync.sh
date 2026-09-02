#!/usr/bin/env bash
set -euo pipefail

REPO="/home/bot/gizbar-docker"

cat >/etc/systemd/system/gizbar-sync.service <<'EOF'
[Unit]
Description=Deploy gizbar from GitHub when main changes
After=network-online.target docker.service
Wants=network-online.target
Requires=docker.service

[Service]
Type=oneshot
ExecStart=/bin/bash /home/bot/gizbar-docker/scripts/gizbar-sync.sh
EOF

cat >/etc/systemd/system/gizbar-sync.timer <<'EOF'
[Unit]
Description=Check gizbar GitHub updates every 15 seconds

[Timer]
OnBootSec=20s
OnUnitActiveSec=15s
AccuracySec=2s
Unit=gizbar-sync.service
Persistent=true

[Install]
WantedBy=timers.target
EOF

systemctl disable --now gizbar-sync.service 2>/dev/null || true
systemctl daemon-reload
systemctl enable --now gizbar-sync.timer
systemctl start gizbar-sync.service

echo
echo "=== gizbar mobile sync ==="
systemctl --no-pager --full status gizbar-sync.timer | sed -n '1,12p'
echo
printf 'deployed commit: '
cat "$REPO/.deployed_commit" 2>/dev/null || echo 'not deployed yet'
echo
printf 'container: '
docker inspect -f '{{.State.Status}}' gizbar 2>/dev/null || echo 'not found'
