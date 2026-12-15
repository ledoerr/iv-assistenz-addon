#!/usr/bin/env bash
# Zeitplan im Add-on: tägliche Sicherung zur Option backup_time (SEC-04, wird nach einem Neustart am selben
# Tag nachgeholt, aber nur einmal pro Tag), stündlich fällige Ferienkalender (PLA-05).
set -uo pipefail
cd /app
LAST=/data/backup-last-date
last_holidays=0
while true; do
  today=$(date +%F)
  if [[ ! "$(date +%H:%M)" < "$BACKUP_TIME" ]] && [ "$(cat "$LAST" 2>/dev/null)" != "$today" ]; then
    echo "$today" > "$LAST"
    /addon/backup.sh || echo "[sicherung] FEHLER: Sicherung oder Upload fehlgeschlagen (siehe oben)."
  fi
  if (( $(date +%s) - last_holidays >= 3600 )); then
    last_holidays=$(date +%s)
    python3 manage.py ferien_laden --faellig || true
  fi
  sleep 30
done
