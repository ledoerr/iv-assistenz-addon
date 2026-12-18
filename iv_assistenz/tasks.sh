#!/usr/bin/env bash
# Zeitplan im Add-on: tägliche Sicherung zur Option backup_time (SEC-04, wird nach einem Neustart am selben
# Tag nachgeholt), stündlich fällige Ferienkalender (PLA-05).
# backup-last-date hält Tag und Zeit des letzten Termins fest («JJJJ-MM-TT HH:MM»): eine Sicherung pro Termin.
# Eine geänderte backup_time ist ein neuer Termin und läuft nach dem Neustart noch am selben Tag. Die App zeigt
# daraus den nächsten Termin (engines/rules.calculate_next_backup, gleiche Regel wie hier).
# backup-request legt die App ab, wenn der Systemadministrator eine Sicherung von Hand auslöst; sie läuft hier,
# damit nie zwei Sicherungen gleichzeitig laufen und der Upload nicht an der Zeitgrenze einer Anfrage hängt.
# Eine Sicherung von Hand verbraucht den Termin nicht.
set -uo pipefail
cd "${IV_APP_DIR:-/app}"
LAST=${BACKUP_LAST_FILE:-/data/backup-last-date}
REQUEST=${BACKUP_REQUEST_FILE:-/data/backup-request}
BACKUP_SCRIPT=${BACKUP_SCRIPT:-/addon/backup.sh}
last_holidays=0
while true; do
  trigger=""
  slot="$(date +%F) $BACKUP_TIME"
  if [[ ! "$(date +%H:%M)" < "$BACKUP_TIME" ]] && [ "$(cat "$LAST" 2>/dev/null)" != "$slot" ]; then
    echo "$slot" > "$LAST"
    trigger=schedule
  fi
  if [ -f "$REQUEST" ]; then
    rm -f "$REQUEST"
    trigger=${trigger:-manual}
    echo "[sicherung] Von Hand ausgelöst (System › Übersicht)."
  fi
  if [ -n "$trigger" ]; then
    BACKUP_TRIGGER=$trigger "$BACKUP_SCRIPT" || echo "[sicherung] FEHLER: Sicherung oder Upload fehlgeschlagen (siehe oben)."
  fi
  if (( $(date +%s) - last_holidays >= 3600 )); then
    last_holidays=$(date +%s)
    python3 manage.py ferien_laden --faellig || true
  fi
  sleep 30
done
