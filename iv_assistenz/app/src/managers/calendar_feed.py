"""PLA-15 bis PLA-17: Kalender-Abos (ICS) für Assistenzpersonen und Mandanten.

Verwalten im Kontext (Mein Konto bzw. Einstellungen des Mandanten); Abrufen ohne Anmeldung über den geheimen
Schlüssel (`build_feed`). Der Ort jeder Nacht kommt wie in der Planung aus den HE-Aufenthalten (Engine
`helplessness_allowance`), die Termine aus der Engine `calendar_feed`.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

from engines import calendar_feed as feed_engine
from engines import helplessness_allowance as ha_engine
from resource_access import calendar_feed as feeds
from utilities import clock
from utilities.security import Context

ASSISTANT, LOCATIONS, NIGHT_SHIFTS = feeds.ASSISTANT, feeds.LOCATIONS, feeds.NIGHT_SHIFTS
TENANT_KINDS = feeds.TENANT_KINDS
MAX_PAST_MONTHS = feeds.MAX_PAST_MONTHS
TITLES = {ASSISTANT: "Meine Nachtwachen", LOCATIONS: "Orte der betreuten Person", NIGHT_SHIFTS: "Nachtwachen"}

#: Link in einem Termin: (Art des Abos, Mandant, Anstellung, Nacht) → Adresse in der App, vom Client gebaut
LinkBuilder = Callable[[str, int, int, date], str]


@dataclass(frozen=True)
class FeedView:
    kind: str
    title: str
    key: str | None  # None = ausgeschaltet
    past_months: int

    @property
    def enabled(self) -> bool:
        return self.key is not None


@dataclass(frozen=True)
class FeedDocument:
    file_name: str
    content: str


def _new_key() -> str:
    return secrets.token_urlsafe(16)


class CalendarFeedManager:
    def __init__(self, context: Context):
        self.context = context

    def show_feeds(self, kinds: tuple[str, ...]) -> list[FeedView]:
        """Abos der Assistenzperson (`ASSISTANT`) bzw. des Mandanten im Kontext; fremd → `NotFound`."""
        return [FeedView(f.kind, TITLES[f.kind], f.key, f.past_months) for f in feeds.list_feeds(self.context, kinds)]

    def renew_feed(self, kind: str) -> None:
        """Einschalten oder neue Adresse (die bisherige ist sofort ungültig)."""
        feeds.renew_feed(self.context, kind, _new_key())

    def disable_feed(self, kind: str) -> None:
        feeds.disable_feed(self.context, kind)

    def set_past_months(self, kind: str, months: int) -> None:
        feeds.set_past_months(self.context, kind, months)

    @staticmethod
    def build_feed(key: str, link: LinkBuilder | None = None) -> FeedDocument | None:
        """Kalender hinter dem Schlüssel; None = unbekannt, ausgeschaltet oder Besitzer inaktiv."""
        feed = feeds.find_feed(key)
        if feed is None:
            return None
        start = feed_engine.get_feed_start(clock.today(), feed.past_months)
        if feed.kind == ASSISTANT:
            first, last, employments = feeds.list_assistant_employments(feed.assistant_id)
            events = []
            for employment in employments:
                events += _assistant_events(feed.assistant_id, employment, feeds.load_tenant_nights(
                    employment.insured_person_id, start), start, link)
            name = f"Nachtwachen {feed_engine.format_short_name(first, last)}"
        else:
            nights = feeds.load_tenant_nights(feed.insured_person_id, start)
            short = feed_engine.format_short_name(nights.first_name, nights.last_name)
            if feed.kind == LOCATIONS:
                events = feed_engine.build_location_events(nights.insured_person_id, _places(nights, start),
                                                           nights.neutral)
                name = f"Orte {short}"
            else:
                events = _tenant_night_events(nights, start, link)
                name = f"Nachtwachen bei {short}"
        events.sort(key=lambda e: (e.start, e.uid))  # pro Abo entweder nur ganztägig oder nur mit Zeit
        return FeedDocument("nachtwachen.ics" if feed.kind != LOCATIONS else "orte.ics",
                            feed_engine.render_calendar(name, events))


def _places(nights: feeds.TenantNights, start: date) -> dict[date, feed_engine.Place]:
    """Ort jeder Nacht von `start` bis zur letzten bekannten Nacht (Planung, Erfassung, Aufenthalte)."""
    last = max([start, clock.today(), *nights.planned, *nights.recorded,
                *(s.end - timedelta(days=1) for s in nights.stays)])
    by_id = {loc.id: loc for loc in nights.locations}
    engine_locations = {loc.id: ha_engine.Location(loc.id, loc.name, loc.category) for loc in nights.locations}
    default = next(loc for loc in nights.locations if loc.default)
    stays = [ha_engine.Stay(s.start, s.end, engine_locations[s.location_id]) for s in nights.stays]
    try:
        assigned = ha_engine.assign_nights(start, last + timedelta(days=1), stays, engine_locations[default.id])
    except ValueError:  # überschneidende Aufenthalte: Orte weglassen statt das Abo zu verweigern
        return {}
    places = {}
    for night in assigned:
        loc = by_id[night.location.key]
        places[night.day] = feed_engine.Place(loc.name, loc.category, loc.address, loc.default)
    return places


def _shifts(nights: feeds.TenantNights, start: date) -> dict[date, tuple[int, ...]]:
    planned = {day: employment_id for day, (employment_id, _) in nights.planned.items() if day >= start}
    return feed_engine.choose_night_shifts(planned, nights.recorded)


def _remark(nights: feeds.TenantNights, day: date, employment_id: int) -> str:
    planned = nights.planned.get(day)
    return planned[1] if planned and planned[0] == employment_id else ""


def _assistant_events(assistant_id: int, employment: feeds.FeedEmployment, nights: feeds.TenantNights, start: date,
                      link: LinkBuilder | None) -> list[feed_engine.Event]:
    """PLA-15: zu wem die Assistenzperson geht («Nachtwache bei Lena M.»)."""
    places = _places(nights, start)
    summary = f"Nachtwache bei {feed_engine.format_short_name(employment.first_name, employment.last_name)}"
    return [feed_engine.build_night_shift_event(
                f"nachtwache-{nights.insured_person_id}-{day:%Y%m%d}-a{assistant_id}@iv-assistenz", summary, day,
                employment.window, places.get(day), nights.neutral, _remark(nights, day, employment.employment_id),
                link(ASSISTANT, nights.insured_person_id, employment.employment_id, day) if link else "")
            for day, employment_ids in _shifts(nights, start).items() if employment.employment_id in employment_ids]


def _tenant_night_events(nights: feeds.TenantNights, start: date,
                         link: LinkBuilder | None) -> list[feed_engine.Event]:
    """PLA-16 (b): wer kommt («Nachtwache Marta M.»)."""
    places = _places(nights, start)
    events = []
    for day, employment_ids in _shifts(nights, start).items():
        for employment_id in employment_ids:
            employment = nights.employments.get(employment_id)
            if employment is None:
                continue
            events.append(feed_engine.build_night_shift_event(
                f"nachtwache-{nights.insured_person_id}-{day:%Y%m%d}-e{employment_id}@iv-assistenz",
                f"Nachtwache {feed_engine.format_short_name(employment.first_name, employment.last_name)}", day,
                employment.window, places.get(day), nights.neutral, _remark(nights, day, employment_id),
                link(NIGHT_SHIFTS, nights.insured_person_id, employment_id, day) if link else ""))
    return events
