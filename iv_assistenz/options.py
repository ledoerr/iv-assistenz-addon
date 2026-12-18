"""NFA-01: Optionen des Home-Assistant-Add-ons (/data/options.json) → Umgebungsvariablen der App.

`python3 options.py /data/options.json` gibt `export NAME='wert'`-Zeilen aus, die `run.sh` mit `eval` übernimmt.
Nur Standardbibliothek; getestet in tests/test_addon.py.
"""

import json
import re
import shlex
import sys
from urllib.parse import parse_qs, urlsplit

PORT = 8000


def normalize_otp_secret(value: str) -> str:
    """SEC-04: 2FA-Schlüssel für rclone. rclone entfernt nur Leerzeichen am Rand; Proton und Passwortmanager zeigen
    den Schlüssel oft in Vierergruppen oder als otpauth://-Adresse. Übrig bleibt Base32 in Grossbuchstaben ohne
    Auffüllzeichen; ungültige Eingaben (etwa der 6-stellige Code) bleiben stehen und meldet backup.sh."""
    value = (value or "").strip()
    if value.lower().startswith("otpauth://"):
        value = (parse_qs(urlsplit(value).query).get("secret") or [""])[0]
    return re.sub(r"[\s-]", "", value).upper().rstrip("=")


def build_environment(options: dict) -> dict[str, str]:
    base_url = (options.get("base_url") or "").strip().rstrip("/")
    if base_url and urlsplit(base_url).scheme not in ("http", "https"):
        raise ValueError(f"base_url muss mit https:// oder http:// beginnen: {base_url}")
    parts = urlsplit(base_url) if base_url else None
    hosts = ["localhost", "127.0.0.1"]
    origins = []
    if parts:
        hosts.append(parts.hostname)
        origins.append(f"{parts.scheme}://{parts.netloc}")
    home_hosts = [h.strip() for h in options.get("home_network_hosts") or [] if h.strip()]
    for host in home_hosts:
        hosts.append(host)
        origins.append(f"http://{host}:{PORT}")
    env = {
        "IV_DATA_DIR": "/data",
        "IV_BASIS_URL": base_url or f"http://localhost:{PORT}",
        "IV_ALLOWED_HOSTS": ",".join(dict.fromkeys(hosts)),
        "IV_CSRF_TRUSTED_ORIGINS": ",".join(dict.fromkeys(origins)),
        # Sichere Cookies nur, wenn die App über HTTPS erreicht wird (Tailscale Funnel)
        "IV_HTTPS": "1" if parts and parts.scheme == "https" else "0",
        "ADMIN_USERNAME": options.get("admin_username") or "admin",
        "ADMIN_EMAIL": options.get("admin_email") or "",
        "TS_AUTHKEY": options.get("tailscale_authkey") or "",
        "TS_HOSTNAME": options.get("tailscale_hostname") or "iv-assistenz",
        "TS_MODE": options.get("tailscale_mode") or "funnel",
        # SEC-03: Gunicorn nur intern (Tailscale im selben Container), ausser die App soll im Heimnetz oder ohne
        # Tailscale erreichbar sein; sonst kämen andere Add-ons und das Heimnetz per HTTP an TLS vorbei
        "IV_BIND": "0.0.0.0" if home_hosts or (options.get("tailscale_mode") or "funnel") == "off" else "127.0.0.1",
        "BACKUP_TIME": options.get("backup_time") or "02:30",
        "BACKUP_KEEP_DAYS": str(options.get("backup_keep_days") or 14),
        "PROTON_USERNAME": options.get("proton_username") or "",
        "PROTON_PASSWORD": options.get("proton_password") or "",
        "PROTON_OTP_SECRET": normalize_otp_secret(options.get("proton_otp_secret") or ""),
        "PROTON_FOLDER": (options.get("proton_folder") or "IV-Assistenz").strip("/"),
        "PROTON_KEEP_DAYS": str(options.get("proton_keep_days") or 30),
    }
    if options.get("email_host"):
        env.update({
            "IV_EMAIL_HOST": options["email_host"],
            "IV_EMAIL_PORT": str(options.get("email_port") or 587),
            "IV_EMAIL_USER": options.get("email_user") or "",
            "IV_EMAIL_PASSWORD": options.get("email_password") or "",
            "IV_EMAIL_TLS": "1" if options.get("email_tls", True) else "0",
        })
    if options.get("email_from"):
        env["IV_EMAIL_FROM"] = options["email_from"]
    return env


def main(path: str) -> None:
    with open(path, encoding="utf-8") as file:
        env = build_environment(json.load(file))
    for name, value in env.items():
        print(f"export {name}={shlex.quote(value)}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/data/options.json")
