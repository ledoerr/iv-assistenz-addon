"""NFA-07: Uhr der App (Zeitzone Europe/Zurich). In Tests steuert freezegun die Zeit (Fixture `uhr`)."""

from datetime import date, datetime

from django.utils import timezone


def today() -> date:
    return timezone.localdate()


def now() -> datetime:
    return timezone.now()


def local_now() -> datetime:
    """Jetzt in Ortszeit (für Zeitangaben in Dateien und Dateinamen)."""
    return timezone.localtime()
