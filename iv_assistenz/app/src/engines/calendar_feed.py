"""PLA-15 bis PLA-17: Kalender-Abos (iCalendar, RFC 5545) aus Nächten, Orten und Nachtwachen. Ohne Django.

Regeln (Entscheide 17.12.2026):
- Nachtwache als Termin mit Zeitraum (Abend der Nacht bis Folgemorgen), Zeitzone Europe/Zurich.
- Erfasstes hat Vorrang: Gibt es für eine Nacht erfasste Nachtwachen, zählen nur diese, sonst die geplante.
- Kein sichtbarer Unterschied zwischen geplant und erfasst; feste UID pro Nacht und Abo; keine Erinnerungen
  (VALARM), damit Erfassen im Kalender nichts ändert und keine Meldungen entstehen.
- Orte: ein ganztägiger Termin pro Nacht ausser Haus; «neutral» zeigt Spital und Institution als «auswärts».
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

TIMEZONE = "Europe/Zurich"
PRODUCT = "-//IV-Assistenz//Kalender-Abo//DE"
#: Kategorien mit Gesundheitsbezug, die «neutral» nicht zeigt (Formular 318.632.2)
NEUTRAL_CATEGORIES = frozenset({"hospital", "institution"})
NEUTRAL_LABEL = "auswärts"
HOME_LABEL = "Zu Hause"
#: Vorschlag an den Kalender, wie oft er das Abo neu lädt (Google hält sich nicht daran)
REFRESH = "PT1H"
MAX_PAST_MONTHS = 24

_VTIMEZONE = (
    "BEGIN:VTIMEZONE", f"TZID:{TIMEZONE}",
    "BEGIN:DAYLIGHT", "TZOFFSETFROM:+0100", "TZOFFSETTO:+0200", "TZNAME:CEST", "DTSTART:19700329T020000",
    "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU", "END:DAYLIGHT",
    "BEGIN:STANDARD", "TZOFFSETFROM:+0200", "TZOFFSETTO:+0100", "TZNAME:CET", "DTSTART:19701025T030000",
    "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU", "END:STANDARD",
    "END:VTIMEZONE",
)


@dataclass(frozen=True)
class Event:
    """Ein Termin; `start`/`end` als `date` = ganztägig (Ende exklusiv), als `datetime` = Ortszeit Europe/Zurich."""

    uid: str
    summary: str
    start: date | datetime
    end: date | datetime
    location: str = ""
    description: str = ""


@dataclass(frozen=True)
class Place:
    """Ort einer Nacht für das Abo."""

    name: str
    category: str
    address: str = ""
    home: bool = False  # Standardort «zu Hause»: kein Termin im Abo «Orte»


def get_feed_start(today: date, past_months: int) -> date:
    """Erster Tag des Monats `past_months` Monate vor dem heutigen (0 = Anfang dieses Monats)."""
    months = max(0, min(past_months, MAX_PAST_MONTHS))
    index = today.year * 12 + today.month - 1 - months
    return date(index // 12, index % 12 + 1, 1)


def get_night_window(day: date, start: time, end: time) -> tuple[datetime, datetime]:
    """Nachtwache der Nacht vom `day`: Beginn am Abend, Ende am Folgemorgen (bzw. am selben Tag, falls später)."""
    begin = datetime.combine(day, start)
    finish = datetime.combine(day, end)
    if finish <= begin:
        finish += timedelta(days=1)
    return begin, finish


def format_short_name(first_name: str, last_name: str) -> str:
    """«Lena M.»: Vorname und Anfangsbuchstabe des Namens."""
    initial = last_name.strip()[:1]
    return f"{first_name.strip()} {initial}." if initial else first_name.strip()


def describe_place(place: Place, neutral: bool) -> str:
    """Ort im Termin: Name und Adresse; «neutral» verbirgt Orte mit Gesundheitsbezug."""
    if neutral and place.category in NEUTRAL_CATEGORIES:
        return NEUTRAL_LABEL
    name = HOME_LABEL if place.home else place.name
    return f"{name}, {place.address}" if place.address else name


def choose_night_shifts(planned: Mapping[date, int], recorded: Mapping[date, Iterable[int]]) -> dict[date, tuple[int, ...]]:
    """Anstellungen mit Nachtwache pro Nacht: erfasste haben Vorrang vor der geplanten."""
    result = {day: (employment_id,) for day, employment_id in planned.items()}
    for day, employment_ids in recorded.items():
        ids = tuple(sorted(set(employment_ids)))
        if ids:
            result[day] = ids
    return dict(sorted(result.items()))


def build_location_events(insured_person_id: int, places: Mapping[date, Place], neutral: bool) -> list[Event]:
    """PLA-16 (a): ein ganztägiger Termin pro Nacht ausser Haus; Titel = Ort, Adresse als Ort des Termins."""
    events = []
    for day, place in sorted(places.items()):
        if place.home:
            continue
        hidden = neutral and place.category in NEUTRAL_CATEGORIES
        events.append(Event(f"ort-{insured_person_id}-{day:%Y%m%d}@iv-assistenz",
                            NEUTRAL_LABEL if hidden else place.name, day, day + timedelta(days=1),
                            "" if hidden else place.address))
    return events


def build_night_shift_event(uid: str, summary: str, day: date, window: tuple[time, time], place: Place | None,
                            neutral: bool, remark: str = "", link: str = "") -> Event:
    """PLA-15, PLA-16 (b): Nachtwache mit Zeitraum; Beschreibung mit Bemerkung und Link in die App."""
    start, end = get_night_window(day, *window)
    description = "\n\n".join(part for part in (remark, link) if part)
    return Event(uid, summary, start, end, describe_place(place, neutral) if place else "", description)


# --- iCalendar ---------------------------------------------------------------------------------------

def _escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n"))


def _fold(line: str) -> list[str]:
    """Zeilen höchstens 75 Bytes (UTF-8), Fortsetzung mit einem Leerzeichen; Zeichen werden nie geteilt."""
    parts, current, size = [], "", 0
    for char in line:
        width = len(char.encode("utf-8"))
        limit = 75 if not parts else 74
        if size + width > limit:
            parts.append(current)
            current, size = "", 0
        current += char
        size += width
    parts.append(current)
    return [parts[0]] + [" " + p for p in parts[1:]]


def _when(name: str, value: date | datetime) -> str:
    if isinstance(value, datetime):
        return f"{name};TZID={TIMEZONE}:{value:%Y%m%dT%H%M%S}"
    return f"{name};VALUE=DATE:{value:%Y%m%d}"


def render_calendar(name: str, events: Iterable[Event]) -> str:
    """Kalender als Text mit CRLF. DTSTAMP ist fest pro Termin (Tag des Beginns), damit ein unveränderter Termin
    bei jedem Abruf gleich bleibt."""
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{PRODUCT}", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
             f"X-WR-CALNAME:{_escape(name)}", f"X-WR-TIMEZONE:{TIMEZONE}",
             f"REFRESH-INTERVAL;VALUE=DURATION:{REFRESH}", f"X-PUBLISHED-TTL:{REFRESH}", *_VTIMEZONE]
    for event in events:
        day = event.start.date() if isinstance(event.start, datetime) else event.start
        lines += ["BEGIN:VEVENT", f"UID:{event.uid}", f"DTSTAMP:{day:%Y%m%d}T000000Z",
                  _when("DTSTART", event.start), _when("DTEND", event.end), f"SUMMARY:{_escape(event.summary)}"]
        if event.location:
            lines.append(f"LOCATION:{_escape(event.location)}")
        if event.description:
            lines.append(f"DESCRIPTION:{_escape(event.description)}")
        lines += ["TRANSP:OPAQUE" if isinstance(event.start, datetime) else "TRANSP:TRANSPARENT", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "".join(part + "\r\n" for line in lines for part in _fold(line))
