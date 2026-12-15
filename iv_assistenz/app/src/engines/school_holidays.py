"""PLA-05: Schulferien aus einem Ferienkalender (iCalendar/ICS, RFC 5545), ohne Django und ohne Zusatzbibliothek.

Gelesen werden nur ganztägige Termine (`DTSTART` als Datum): Ferien, Feiertage und schulfreie Tage (A-3).
`DTEND` ist bei ganztägigen Terminen der Tag nach dem letzten Ferientag; fehlt es, dauert der Termin einen Tag.
Termine mit Uhrzeit, abgesagte Termine und Wiederholungen (`RRULE`, nur das erste Vorkommen) bleiben aussen vor.
Ferien sind nur Markierung; für die Summen ohne Bedeutung (PLA-05, PLA-07).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Iterable

#: Abruf höchstens einmal in diesem Abstand beim Öffnen der Übersicht (PLA-05)
REFRESH_INTERVAL = timedelta(hours=24)
URL_MAX_LENGTH = 500
#: Schutz vor übergrossen Kalendern
MAX_HOLIDAYS = 2000
NAME_MAX_LENGTH = 200

_DATE = re.compile(r"\d{8}")


@dataclass(frozen=True)
class Holiday:
    name: str
    first_day: date
    last_day: date  # einschliesslich


def normalize_calendar_url(url: str) -> str:
    """Adresse des Kalenders prüfen; `webcal://` wird zu `https://`. Leer = kein Kalender.

    Fehler → `ValueError` mit Meldung für die Oberfläche."""
    url = (url or "").strip()
    if not url:
        return ""
    if url.lower().startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    if len(url) > URL_MAX_LENGTH:
        raise ValueError(f"Die Adresse ist zu lang (höchstens {URL_MAX_LENGTH} Zeichen).")
    if not url.lower().startswith("https://") or len(url) <= len("https://"):
        raise ValueError("Nur Adressen mit https:// (oder webcal://) sind erlaubt.")
    if any(c.isspace() for c in url):
        raise ValueError("Die Adresse darf keine Leerzeichen enthalten.")
    return url


def is_refresh_due(checked_at: datetime | None, now: datetime) -> bool:
    """Abruf fällig: noch nie oder vor mindestens 24 Stunden."""
    return checked_at is None or now - checked_at >= REFRESH_INTERVAL


def _unfold(text: str) -> list[str]:
    """Zeilen entfalten: eine Zeile, die mit Leerzeichen oder Tab beginnt, setzt die vorherige fort."""
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    return lines


def _split(line: str) -> tuple[str, dict[str, str], str]:
    """«NAME;PARAM=WERT:Inhalt» → (NAME, Parameter, Inhalt); Doppelpunkte in Anführungszeichen zählen nicht."""
    quoted, colon = False, -1
    for i, c in enumerate(line):
        if c == '"':
            quoted = not quoted
        elif c == ":" and not quoted:
            colon = i
            break
    if colon < 0:
        return line.upper(), {}, ""
    head, value = line[:colon], line[colon + 1:]
    name, *params = head.split(";")
    parameters = {}
    for p in params:
        key, _, val = p.partition("=")
        parameters[key.upper()] = val.strip('"').upper()
    return name.upper(), parameters, value


def _unescape(value: str) -> str:
    return re.sub(r"\\([\\;,nN])", lambda m: "\n" if m.group(1) in "nN" else m.group(1), value).strip()


def _date(value: str, parameters: dict[str, str]) -> date | None:
    """Datum eines ganztägigen Termins; Termine mit Uhrzeit → None."""
    value = value.strip()
    if parameters.get("VALUE", "DATE") != "DATE" or not _DATE.fullmatch(value):
        return None
    try:
        return date(int(value[:4]), int(value[4:6]), int(value[6:]))
    except ValueError:
        return None


def parse_calendar(text: str) -> list[Holiday]:
    """Ganztägige Termine eines ICS-Kalenders als Ferien, nach erstem Tag sortiert, ohne Doppel.

    Kein Kalender → `ValueError` mit Meldung für die Oberfläche."""
    lines = _unfold(text or "")
    if not any(_split(line)[:1] == ("BEGIN",) and _split(line)[2].upper() == "VCALENDAR" for line in lines[:5]):
        raise ValueError("Die Adresse liefert keinen Kalender (iCalendar/ICS).")
    holidays: set[Holiday] = set()
    event: dict | None = None
    for line in lines:
        name, parameters, value = _split(line)
        if name == "BEGIN" and value.upper() == "VEVENT":
            event = {}
        elif name == "END" and value.upper() == "VEVENT" and event is not None:
            holiday = _to_holiday(event)
            if holiday is not None:
                holidays.add(holiday)
                if len(holidays) > MAX_HOLIDAYS:
                    raise ValueError(f"Der Kalender enthält mehr als {MAX_HOLIDAYS} Termine.")
            event = None
        elif event is not None and name in ("DTSTART", "DTEND", "SUMMARY", "STATUS"):
            event.setdefault(name, (parameters, value))
    return sorted(holidays, key=lambda h: (h.first_day, h.last_day, h.name))


def _to_holiday(event: dict) -> Holiday | None:
    if "DTSTART" not in event or event.get("STATUS", ({}, ""))[1].strip().upper() == "CANCELLED":
        return None
    first = _date(event["DTSTART"][1], event["DTSTART"][0])
    if first is None:
        return None
    end = _date(event["DTEND"][1], event["DTEND"][0]) if "DTEND" in event else None
    last = end - timedelta(days=1) if end is not None and end > first else first
    name = _unescape(event.get("SUMMARY", ({}, ""))[1])[:NAME_MAX_LENGTH]
    return Holiday(name, first, last)


def mark_holidays(holidays: Iterable[Holiday], start: date, end: date) -> dict[date, str]:
    """Tage in [start, end) in den Ferien → Bezeichnung (bei Überschneidung die erste)."""
    days: dict[date, str] = {}
    for h in sorted(holidays, key=lambda h: h.first_day):
        day = max(h.first_day, start)
        while day <= h.last_day and day < end:
            days.setdefault(day, h.name or "Ferien")
            day += timedelta(days=1)
    return days
