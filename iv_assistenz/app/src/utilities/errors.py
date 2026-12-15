"""NFA-07: Fachliche Fehler, die Manager und ResourceAccess an die Clients melden.

Clients übersetzen sie: `NotFound` → 404 (fremde Daten wie nicht vorhanden, MAN-14),
`RuleViolation` → Meldung bzw. Formularfehler.
"""


class NotFound(Exception):
    """Objekt existiert nicht oder gehört nicht zum Kontext des Benutzers."""


class RuleViolation(Exception):
    """Eine Geschäftsregel verbietet die Aktion; der Text ist für den Benutzer bestimmt (Deutsch)."""


class InvalidInput(RuleViolation):
    """Eingabe verletzt Datenregeln; `errors` ordnet die Meldungen den Feldern zu (`None` = ganze Eingabe)."""

    def __init__(self, errors: dict[str | None, list[str]]):
        super().__init__(" ".join(m for messages in errors.values() for m in messages))
        self.errors = errors
