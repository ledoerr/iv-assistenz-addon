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
export RCLONE_CONFIG=${RCLONE_CONFIG:-/data/rclone.conf}
written_conf=$RCLONE_CONFIG  # Zugang und Sitzung von Proton: am Ende immer gelöscht, auch ohne Proton (Rest aus 0.39.1)
finish() {
  local rc=$?
  if [ -n "$written_conf" ]; then rm -f "$written_conf" "$written_conf.tmp"; fi
  if [ $rc -eq 0 ]; then stage=done; write_status ok; else write_status error; fi
}
trap finish EXIT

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
if [ -n "$PROTON_OTP_SECRET" ] && [[ ! "$PROTON_OTP_SECRET" =~ ^[A-Z2-7]{16,}$ ]]; then
  log "FEHLER: proton_otp_secret ist kein 2FA-Schlüssel (Base32: nur Buchstaben A–Z und Ziffern 2–7, mindestens 16 Zeichen)."
  log "Den geheimen Schlüssel aus der Einrichtung der Zwei-Faktor-Anmeldung eintragen, nicht den 6-stelligen Code."
  exit 1
fi
# Benannter Zugang in einer eigenen Konfiguration, bei jedem Lauf neu geschrieben und am Ende gelöscht (keine
# alte Anmeldung, keine gültige Sitzung auf dem Pi oder im Home-Assistant-Backup):
# rclone speichert nach der ersten Anmeldung die Sitzung dort (client_uid, client_access_token …), die weiteren
# Aufrufe dieses Laufs verwenden sie. Zugangsdaten über Umgebungsvariablen würde rclone als «überschriebene»
# Konfiguration nicht speichern; dann meldet sich jeder Aufruf neu an und schickt innerhalb von 30 Sekunden
# denselben 2FA-Code noch einmal, den Proton ablehnt (422, Code 8002 bei /auth/v4/2fa).
unset RCLONE_PROTONDRIVE_USERNAME RCLONE_PROTONDRIVE_PASSWORD RCLONE_PROTONDRIVE_OTP_SECRET_KEY
(
  umask 077
  {
    echo "[proton]"
    echo "type = protondrive"
    echo "username = $PROTON_USERNAME"
    echo "password = $(rclone obscure "$PROTON_PASSWORD")"
    if [ -n "$PROTON_OTP_SECRET" ]; then echo "otp_secret_key = $(rclone obscure "$PROTON_OTP_SECRET")"; fi
  } > "$RCLONE_CONFIG.tmp"
  mv "$RCLONE_CONFIG.tmp" "$RCLONE_CONFIG"
)
log "$(rclone version 2>/dev/null | head -n1)"
remote="proton:$PROTON_FOLDER"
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
