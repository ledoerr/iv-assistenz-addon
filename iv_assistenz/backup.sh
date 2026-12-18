#!/usr/bin/env bash
# SEC-04: Sicherung mit Wiederherstellungstest (manage.py sichern), danach Kopie nach Proton Drive mit rclone
# (Entscheid 15.12.2026: ohne rclone crypt, Proton verschlüsselt Ende-zu-Ende). Nach dem Hochladen wird die
# Kopie heruntergeladen und Byte für Byte verglichen (rclone check --download).
# Ablage: <Ordner>/taeglich (älter als proton_keep_days wird gelöscht), <Ordner>/monatlich (erste Sicherung
# jedes Monats, wird nie automatisch gelöscht: Aufbewahrung der Lohnunterlagen 10 Jahre).
# Status für die App (System › Übersicht): backup-status.json mit state running|ok|error, Beginn, Ende, Schritt
# (backup = Sicherung und Wiederherstellungstest, upload = Kopie nach Proton Drive, cleanup = Aufräumen dort,
# done), proton off|ok und trigger schedule|manual (von Hand ausgelöst). Gelesen von
# resource_access/backup.read_backup_state.
set -euo pipefail
cd "${IV_APP_DIR:-/app}"
log() { echo "[sicherung] $*"; }

STATUS=${BACKUP_STATUS_FILE:-/data/backup-status.json}
started=$(date -Iseconds)
stage=backup
proton=off
name=""
write_status() {  # $1 = running | ok | error
  local finished=""
  [ "$1" = running ] || finished=$(date -Iseconds)
  printf '{"state": "%s", "started": "%s", "finished": "%s", "stage": "%s", "file": "%s", "proton": "%s", "trigger": "%s"}\n' \
    "$1" "$started" "$finished" "$stage" "$name" "$proton" "${BACKUP_TRIGGER:-schedule}" > "$STATUS.tmp" \
    && mv "$STATUS.tmp" "$STATUS"
}
write_status running
trap 'if [ $? -eq 0 ]; then stage=done; write_status ok; else write_status error; fi' EXIT

if ! out=$(python3 manage.py sichern --behalten "$BACKUP_KEEP_DAYS"); then
  echo "$out" | sed 's/^/[sicherung] /'
  exit 1
fi
echo "$out" | sed 's/^/[sicherung] /'
file=$(head -n1 <<<"$out")
name=$(basename "$file")

if [ -z "$PROTON_USERNAME" ]; then
  log "Keine Proton-Zugangsdaten: nur lokale Sicherung."
  exit 0
fi
stage=upload
export RCLONE_CONFIG=/data/rclone.conf
touch "$RCLONE_CONFIG" && chmod 600 "$RCLONE_CONFIG"
export RCLONE_PROTONDRIVE_USERNAME="$PROTON_USERNAME"
RCLONE_PROTONDRIVE_PASSWORD=$(rclone obscure "$PROTON_PASSWORD")
export RCLONE_PROTONDRIVE_PASSWORD
if [ -n "$PROTON_OTP_SECRET" ]; then
  RCLONE_PROTONDRIVE_OTP_SECRET_KEY=$(rclone obscure "$PROTON_OTP_SECRET")
  export RCLONE_PROTONDRIVE_OTP_SECRET_KEY
fi
remote=":protondrive:$PROTON_FOLDER"
opts=(--retries 3 --low-level-retries 10 --stats-one-line -q)

rclone copy "${opts[@]}" "$file" "$remote/taeglich"
rclone check "${opts[@]}" --download --one-way --include "$name" "$(dirname "$file")" "$remote/taeglich"
log "In Proton Drive abgelegt und geprüft: taeglich/$name"
proton=ok

month=${name:13:7}  # iv-assistenz-JJJJ-MM-…
if [ -z "$(rclone lsf "${opts[@]}" --include "iv-assistenz-$month-*" "$remote/monatlich" 2>/dev/null)" ]; then
  rclone copy "${opts[@]}" "$file" "$remote/monatlich"
  rclone check "${opts[@]}" --download --one-way --include "$name" "$(dirname "$file")" "$remote/monatlich"
  log "Monatssicherung abgelegt: monatlich/$name"
fi

# Aufräumen nach dem Datum im Dateinamen (Proton Drive setzt keine Änderungszeiten)
stage=cleanup
cutoff=$(date -d "-$PROTON_KEEP_DAYS days" +%F)
rclone lsf "${opts[@]}" --include "iv-assistenz-*.zip" "$remote/taeglich" | while read -r old; do
  if [[ "${old:13:10}" < "$cutoff" ]]; then
    rclone deletefile "${opts[@]}" "$remote/taeglich/$old" && log "Gelöscht: taeglich/$old"
  fi
done
