#!/usr/bin/env bash
# NFA-01: Start des Add-ons. Optionen übernehmen, Datenbank migrieren, Systemadministrator anlegen,
# Tailscale (Funnel/Serve) starten, Zeitplan (Sicherung SEC-04, Schulferien PLA-05) und Gunicorn.
set -euo pipefail
environment=$(python3 /addon/options.py /data/options.json)  # bricht bei ungültigen Optionen ab (set -e)
eval "$environment"
cd /app

echo "[iv-assistenz] Version $(python3 -c 'import importlib.metadata as m; print(m.version("iv-assistenz"))')"
# Umzug (NFA-01/SEC-04): ohne Datenbank eine Sicherung aus /share übernehmen; nie über vorhandene Daten
umzug=/share/iv_assistenz/wiederherstellen
if [ ! -s /data/iv_assistenz.sqlite3 ] && [ -d "$umzug" ]; then
  sicherung=$(ls -1 "$umzug"/*.zip 2>/dev/null | sort | tail -n1 || true)
  if [ -n "$sicherung" ]; then
    echo "[iv-assistenz] Übernehme Sicherung $sicherung"
    python3 manage.py sichern --wiederherstellen "$sicherung"  # bricht bei einem Befund ab (set -e)
    mv "$sicherung" "$sicherung.uebernommen"
  fi
fi
python3 manage.py migrate --noinput -v0
python3 manage.py collectstatic --noinput -v0
if [ -n "$ADMIN_EMAIL" ]; then
  python3 manage.py systemadmin "$ADMIN_USERNAME" "$ADMIN_EMAIL" || echo "[iv-assistenz] Systemadministrator nicht angelegt."
else
  echo "[iv-assistenz] Hinweis: Option admin_email fehlt, kein Systemadministrator angelegt."
fi

if [ "$TS_MODE" != "off" ]; then
  mkdir -p /data/tailscale
  # Userspace-Netz: kein /dev/net/tun und keine Zusatzrechte nötig; eigener Knoten nur für die App
  tailscaled --tun=userspace-networking --statedir=/data/tailscale --socket=/run/tailscaled.sock &
  for _ in $(seq 1 50); do [ -S /run/tailscaled.sock ] && break; sleep 0.2; done
  ts() { tailscale --socket=/run/tailscaled.sock "$@"; }
  if ts up --hostname="$TS_HOSTNAME" ${TS_AUTHKEY:+--authkey="$TS_AUTHKEY"} --timeout=60s; then
    ts serve reset || true
    if [ "$TS_MODE" = "funnel" ]; then
      ts funnel --bg 8000
    else
      ts serve --bg 8000
    fi
    ts serve status || true
  else
    echo "[iv-assistenz] Tailscale nicht angemeldet: Option tailscale_authkey setzen (siehe Dokumentation)."
  fi
fi

/addon/tasks.sh &

echo "[iv-assistenz] Gunicorn auf $IV_BIND:8000 (127.0.0.1 = nur über Tailscale)"
# --forwarded-allow-ips: X-Forwarded-Proto (HTTPS des Funnels) gilt nur von Tailscale im selben Container
exec gunicorn projekt.wsgi:application --chdir /app/src --bind "$IV_BIND:8000" \
  --workers 2 --threads 4 --timeout 120 --access-logfile - --forwarded-allow-ips 127.0.0.1
