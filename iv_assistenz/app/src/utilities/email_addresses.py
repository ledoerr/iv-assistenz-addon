"""SEC-11: Platzhalter-Adressen. Die Endung `.invalid` ist reserviert (RFC 2606) und nie zustellbar."""

PLACEHOLDER_TLD = "invalid"
#: Meldung für die Verwaltung, wenn sie trotzdem etwas verschicken will
PLACEHOLDER_NOTICE = "Platzhalter-Adresse, keine E-Mails"


def is_placeholder_email(email: str) -> bool:
    """Adresse mit der Endung `.invalid` (z. B. `vorname.name@assistenz.invalid`): noch keine echte bekannt."""
    domain = email.strip().rpartition("@")[2].rstrip(".").lower()
    return domain.rpartition(".")[2] == PLACEHOLDER_TLD
