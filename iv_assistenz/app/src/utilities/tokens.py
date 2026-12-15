"""NFA-07: signierte, zeitlich begrenzte Tokens (Login-Link, SEC-01)."""

from django.core import signing


def sign(data: dict, salt: str) -> str:
    return signing.TimestampSigner(salt=salt).sign_object(data)


def unsign(token: str, salt: str, max_age: int) -> dict | None:
    """Inhalt des Tokens; None, wenn er verändert oder abgelaufen ist."""
    try:
        return signing.TimestampSigner(salt=salt).unsign_object(token, max_age=max_age)
    except signing.BadSignature:
        return None
