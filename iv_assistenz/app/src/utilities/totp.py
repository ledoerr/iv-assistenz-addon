"""SEC-01: Zeitbasierte Einmal-Codes (TOTP, RFC 6238) für den zweiten Faktor des Systemadministrators.

Kompatibel mit den üblichen Authenticator-Apps: SHA-1, 6 Ziffern, 30 Sekunden. Ohne Datenbank und ohne Django.
"""

import base64
import hashlib
import hmac
import secrets
import struct
from urllib.parse import quote, urlencode

STEP_SECONDS = 30
DIGITS = 6
#: erlaubte Abweichung der Uhr in Zeitschritten (je 30 Sekunden vor und zurück)
WINDOW = 1


def new_secret() -> str:
    """Zufälliger Schlüssel (160 Bit) in Base32, ohne Füllzeichen."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def calculate_step(timestamp: float) -> int:
    return int(timestamp // STEP_SECONDS)


def calculate_code(secret: str, step: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10 ** DIGITS).zfill(DIGITS)


def verify(secret: str, code: str, timestamp: float, last_step: int = 0) -> int | None:
    """Zeitschritt des passenden Codes oder None. Ein Code gilt nur einmal: Schritte bis und mit `last_step`
    (zuletzt verwendet) werden abgelehnt."""
    code = "".join(code.split())
    if len(code) != DIGITS or not code.isdigit():
        return None
    now = calculate_step(timestamp)
    for step in range(now - WINDOW, now + WINDOW + 1):
        if step > last_step and hmac.compare_digest(calculate_code(secret, step), code):
            return step
    return None


def format_secret(secret: str) -> str:
    """Schlüssel in Vierergruppen zum Abtippen."""
    return " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))


def provisioning_uri(secret: str, account: str, issuer: str) -> str:
    """`otpauth://`-Adresse für Authenticator-Apps."""
    label = quote(f"{issuer}:{account}")
    return f"otpauth://totp/{label}?" + urlencode({"secret": secret, "issuer": issuer, "digits": DIGITS,
                                                    "period": STEP_SECONDS})
