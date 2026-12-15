"""PLA-05: Ferienkalender (ICS) über HTTPS abrufen, mit Schutz.

- nur `https://` auf Port 443, ohne Benutzername/Passwort in der Adresse;
- keine Adressen im eigenen bzw. privaten Netz (Loopback, privat, Link-Local, Tailscale/CGNAT, reserviert):
  der Name wird aufgelöst, geprüft und die Verbindung zur geprüften Adresse aufgebaut (Zertifikat und SNI für den
  Namen), damit eine zweite Auflösung nicht auf eine andere Adresse zeigen kann;
- Weiterleitungen höchstens dreimal, jede wieder mit denselben Prüfungen (kein Wechsel auf HTTP);
- Zeitlimite 10 Sekunden insgesamt, höchstens 1 MB.

Fehler kommen als `CalendarFetchError` mit Meldung für die Oberfläche; die bisher geladenen Ferien bleiben.
"""

from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import time
from urllib.parse import urljoin, urlsplit

from utilities.errors import RuleViolation

TIMEOUT_SECONDS = 10
MAX_BYTES = 1_000_000
MAX_REDIRECTS = 3
REDIRECT_STATUS = {301, 302, 303, 307, 308}


class CalendarFetchError(RuleViolation):
    """Abruf des Ferienkalenders fehlgeschlagen."""


def _check_address(address: str) -> None:
    ip = ipaddress.ip_address(address.split("%")[0])
    if not ip.is_global or ip.is_multicast:
        raise CalendarFetchError("Adressen im eigenen bzw. privaten Netz sind nicht erlaubt.")


def resolve(host: str) -> str:
    """Name auflösen; alle Adressen müssen öffentlich sein. Liefert die Adresse für die Verbindung."""
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise CalendarFetchError(f"Die Adresse {host} wurde nicht gefunden.")
    if not infos:
        raise CalendarFetchError(f"Die Adresse {host} wurde nicht gefunden.")
    for info in infos:
        _check_address(info[4][0])
    return infos[0][4][0]


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS zur geprüften IP-Adresse; Zertifikat und SNI gelten dem Namen."""

    def __init__(self, host: str, address: str, timeout: float):
        self._tls = ssl.create_default_context()
        super().__init__(host, 443, timeout=timeout, context=self._tls)
        self._address = address

    def connect(self):
        sock = socket.create_connection((self._address, 443), self.timeout)
        self.sock = self._tls.wrap_socket(sock, server_hostname=self.host)


#: austauschbar für Tests (ohne Netz)
connection_class = _PinnedHTTPSConnection


def _target(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise CalendarFetchError("Nur Adressen mit https:// sind erlaubt.")
    if parts.username or parts.password:
        raise CalendarFetchError("Die Adresse darf keinen Benutzernamen und kein Passwort enthalten.")
    try:
        port = parts.port
    except ValueError:
        raise CalendarFetchError("Ungültige Adresse.")
    if port not in (None, 443):
        raise CalendarFetchError("Nur der Standard-Port 443 ist erlaubt.")
    return parts.hostname, (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


def fetch_calendar(url: str) -> str:
    """Inhalt des Kalenders als Text (UTF-8)."""
    deadline = time.monotonic() + TIMEOUT_SECONDS
    for _ in range(MAX_REDIRECTS + 1):
        host, path = _target(url)
        conn = connection_class(host, resolve(host), timeout=TIMEOUT_SECONDS)
        try:
            conn.request("GET", path, headers={"User-Agent": "IV-Assistenz", "Accept": "text/calendar, */*"})
            response = conn.getresponse()
            if response.status in REDIRECT_STATUS:
                location = response.getheader("Location")
                if not location:
                    raise CalendarFetchError("Weiterleitung ohne Ziel.")
                url = urljoin(url, location)
                continue
            if response.status != 200:
                raise CalendarFetchError(f"Der Kalender antwortet mit Status {response.status}.")
            data = b""
            while chunk := response.read(64 * 1024):
                data += chunk
                if len(data) > MAX_BYTES:
                    raise CalendarFetchError("Der Kalender ist grösser als 1 MB.")
                if time.monotonic() > deadline:
                    raise CalendarFetchError(f"Der Abruf dauerte länger als {TIMEOUT_SECONDS} Sekunden.")
            return data.decode("utf-8", errors="replace")
        except (OSError, http.client.HTTPException) as e:
            raise CalendarFetchError(f"Der Kalender konnte nicht geladen werden ({type(e).__name__}).")
        finally:
            conn.close()
    raise CalendarFetchError("Zu viele Weiterleitungen.")
