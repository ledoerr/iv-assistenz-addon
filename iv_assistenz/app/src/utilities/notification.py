"""NFA-07: Benachrichtigungen an Benutzer (heute E-Mail über die Django-Mail-Einstellungen)."""

import logging

from django.conf import settings
from django.core.mail import send_mail

from utilities.email_addresses import is_placeholder_email

logger = logging.getLogger(__name__)

#: SEC-01: Ereignisse am zweiten Faktor, über die der Inhaber des Kontos informiert wird
SECOND_FACTOR_SET_UP, SECOND_FACTOR_RESET = "set_up", "reset"
_SECOND_FACTOR_TEXTS = {
    SECOND_FACTOR_SET_UP: ("Zweiter Faktor eingerichtet",
                           "für Ihr Konto «{username}» wurde soeben der zweite Faktor (Authenticator-App) "
                           "eingerichtet."),
    SECOND_FACTOR_RESET: ("Zweiter Faktor zurückgesetzt",
                          "der zweite Faktor Ihres Kontos «{username}» wurde zurückgesetzt. Die nächste Anmeldung "
                          "mit dem Passwort richtet ihn neu ein (innerhalb von 24 Stunden)."),
}


def send_message(recipient: str, subject: str, body: str) -> None:
    """Einziger Weg für E-Mails der App; an Platzhalter-Adressen geht nie etwas (SEC-11)."""
    if is_placeholder_email(recipient):
        return
    send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [recipient])


def send_second_factor_notice(recipient: str, username: str, event: str) -> None:
    """SEC-01: Hinweis an die Adresse des Kontos, ohne Schlüssel oder Code. Ohne Adresse geschieht nichts.

    Ein Fehler beim Versand verhindert die Anmeldung bzw. das Zurücksetzen nicht (sonst sperrte eine falsche
    Mail-Einstellung den Systemadministrator aus); er wird protokolliert.
    """
    if not recipient:
        return
    subject, text = _SECOND_FACTOR_TEXTS[event]
    body = (f"Guten Tag\n\n{text.format(username=username)}\n\nWaren Sie das nicht, melden Sie sich bitte sofort "
            f"bei einem anderen Systemadministrator: Er sperrt das Konto und setzt den zweiten Faktor zurück.\n")
    try:
        send_message(recipient, f"IV-Assistenz: {subject}", body)
    except Exception:  # noqa: BLE001 – jeder Versandfehler, siehe oben
        logger.exception("Hinweis zum zweiten Faktor an %s nicht versandt", recipient)
