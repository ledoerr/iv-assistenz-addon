"""PLA-15 bis PLA-17: Adressen der Kalender-Abos und Links in den Terminen (gemeinsam für alle Clients)."""

from datetime import date
from urllib.parse import quote

from django.conf import settings
from django.urls import reverse

from managers.calendar_feed import ASSISTANT, CalendarFeedManager, FeedView
from utilities.errors import RuleViolation


def _absolute(path: str) -> str:
    return settings.BASIS_URL.rstrip("/") + path


def describe_feed(view: FeedView) -> dict:
    """Abo mit Adresse (https), webcal-Adresse (Apple, Outlook) und Link für Google Kalender."""
    url = _absolute(reverse("kalender_abo", args=[view.key])) if view.key else ""
    webcal = "webcal://" + url.split("://", 1)[1] if url else ""
    google = "https://calendar.google.com/calendar/r?cid=" + quote(webcal, safe="") if url else ""
    return {"view": view, "url": url, "webcal": webcal, "google": google}


def build_event_link(kind: str, insured_person_id: int, employment_id: int, day: date) -> str:
    """Erfassung des Monats (Abo der Assistenzperson) bzw. Planung des Monats (Abos des Mandanten)."""
    if kind == ASSISTANT:
        return _absolute(reverse("erfassung:monat", args=[employment_id, day.year, day.month]))
    return _absolute(reverse("he:planung", args=[insured_person_id, day.year, day.month]))


def change_calendar_feed(manager: CalendarFeedManager, kind: str, data) -> str:
    """Gemeinsame Aktionen der Abo-Formulare; liefert die Meldung."""
    action = data.get("action")
    if action == "off":
        manager.disable_feed(kind)
        return "Kalender-Abo ausgeschaltet; die Adresse gilt nicht mehr."
    if action == "past":
        try:
            months = int(data.get("past_months", ""))
        except ValueError:
            raise RuleViolation("Bitte die Monate wählen.")
        manager.set_past_months(kind, months)
        return "Gespeichert. Der Kalender übernimmt es beim nächsten Abruf."
    manager.renew_feed(kind)
    return "Kalender-Abo eingeschaltet bzw. neue Adresse erzeugt; eine bisherige Adresse gilt nicht mehr."
