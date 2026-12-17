"""PLA-15 bis PLA-17: Zugriff auf die Kalender-Abos.

Verwalten: die Assistenzperson ihr eigenes Abo (Mein Konto); die Verwaltung die Abos des Mandanten im Kontext,
zugeordnete Angehörige lesen sie. Abrufen: nur über den geheimen Schlüssel, ohne Anmeldung; inaktive Personen,
Mandanten und Logins liefern nichts (None).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time

from django.db.models import Q

from storage.helplessness_allowance import models as db_ha
from storage.master_data import models as db_master
from storage.planning import models as db_planning
from storage.time_recording import models as db_recording
from utilities.errors import InvalidInput, NotFound
from utilities.security import Context

ASSISTANT, LOCATIONS, NIGHT_SHIFTS = (db_planning.CalendarFeed.ASSISTANT, db_planning.CalendarFeed.LOCATIONS,
                                      db_planning.CalendarFeed.NIGHT_SHIFTS)
TENANT_KINDS = (LOCATIONS, NIGHT_SHIFTS)
MAX_PAST_MONTHS = 24


@dataclass(frozen=True)
class FeedSettings:
    kind: str
    key: str | None  # None = ausgeschaltet
    past_months: int


@dataclass(frozen=True)
class Feed:
    """Abo hinter einem Schlüssel: genau eines von `assistant_id` und `insured_person_id`."""

    kind: str
    past_months: int
    assistant_id: int | None = None
    insured_person_id: int | None = None


@dataclass(frozen=True)
class FeedEmployment:
    employment_id: int
    insured_person_id: int
    first_name: str  # betreute Person bzw. Assistenzperson, je nach Abfrage
    last_name: str
    window: tuple[time, time]  # Nachtwachen-Zeit (Anstellung, sonst Mandant)


@dataclass(frozen=True)
class FeedLocation:
    id: int
    name: str
    category: str
    address: str
    default: bool


@dataclass(frozen=True)
class FeedStay:
    location_id: int
    start: date
    end: date


@dataclass(frozen=True)
class TenantNights:
    """Alles, was ein Abo über einen Mandanten ab `start` braucht (keine Stunden, keine Beträge)."""

    insured_person_id: int
    first_name: str
    last_name: str
    neutral: bool
    home_address: str
    window: tuple[time, time]
    employments: dict[int, FeedEmployment]  # alle Anstellungen mit Nachtwachen, mit Name der Assistenzperson
    planned: dict[date, tuple[int, str]]  # Nacht → (Anstellung, Bemerkung)
    recorded: dict[date, list[int]]  # Nacht → Anstellungen mit erfasster Nachtwache
    locations: list[FeedLocation]
    stays: list[FeedStay]


def _owner_filter(context: Context, kind: str, *, write: bool) -> dict:
    """Besitzer des Abos im Kontext; fremde oder fehlende Rechte → `NotFound`."""
    if kind == ASSISTANT:
        assistant = (db_master.Assistant.objects.filter(user_id=context.user_id, active=True).first()
                     if context.user_id else None)
        if assistant is None:
            raise NotFound
        return {"assistant": assistant}
    if kind not in TENANT_KINDS:
        raise NotFound
    tenant_id = context.tenant_id
    if not (context.can_administer(tenant_id) if write else context.can_record_stays(tenant_id)):
        raise NotFound
    return {"insured_person_id": tenant_id}


def list_feeds(context: Context, kinds: tuple[str, ...]) -> list[FeedSettings]:
    result = []
    for kind in kinds:
        feed = db_planning.CalendarFeed.objects.filter(kind=kind, **_owner_filter(context, kind, write=False)).first()
        result.append(FeedSettings(kind, feed.key if feed else None, feed.past_months if feed else 3))
    return result


def renew_feed(context: Context, kind: str, key: str) -> None:
    """Einschalten bzw. neuer Schlüssel; die bisherige Adresse ist sofort ungültig."""
    owner = _owner_filter(context, kind, write=True)
    feed = db_planning.CalendarFeed.objects.filter(kind=kind, **owner).first() or db_planning.CalendarFeed(kind=kind, **owner)
    feed.key = key
    feed.save()


def disable_feed(context: Context, kind: str) -> None:
    db_planning.CalendarFeed.objects.filter(kind=kind, **_owner_filter(context, kind, write=True)).delete()


def set_past_months(context: Context, kind: str, months: int) -> None:
    if not 0 <= months <= MAX_PAST_MONTHS:
        raise InvalidInput({"past_months": [f"0 bis {MAX_PAST_MONTHS} Monate."]})
    updated = db_planning.CalendarFeed.objects.filter(kind=kind, **_owner_filter(context, kind, write=True)).update(
        past_months=months)
    if not updated:
        raise NotFound


def find_feed(key: str) -> Feed | None:
    """Abo hinter dem Schlüssel; None, wenn unbekannt oder der Besitzer inaktiv ist (PLA-17)."""
    if not key:
        return None
    feed = (db_planning.CalendarFeed.objects.filter(key=key)
            .filter(Q(assistant__active=True, assistant__user__is_active=True) | Q(insured_person__active=True))
            .first())
    if feed is None:
        return None
    return Feed(feed.kind, feed.past_months, feed.assistant_id, feed.insured_person_id)


def _window(person, fallback: tuple[time, time]) -> tuple[time, time]:
    if person.night_shift_start is not None and person.night_shift_end is not None:
        return person.night_shift_start, person.night_shift_end
    return fallback


def list_assistant_employments(assistant_id: int) -> tuple[str, str, list[FeedEmployment]]:
    """Name der Assistenzperson und ihre aktiven Anstellungen mit Nachtwachen bei aktiven Mandanten; die Namen
    der Anstellungen sind die der betreuten Personen."""
    assistant = db_master.Assistant.objects.get(pk=assistant_id)
    qs = (db_master.Employment.objects.filter(assistant_id=assistant_id, active=True, night_shifts=True,
                                              insured_person__active=True)
          .select_related("insured_person").order_by("insured_person__first_name"))
    employments = [FeedEmployment(e.pk, e.insured_person_id, e.insured_person.first_name, e.insured_person.name,
                                  _window(e, (e.insured_person.night_shift_start, e.insured_person.night_shift_end)))
                   for e in qs]
    return assistant.first_name, assistant.name, employments


def load_tenant_nights(insured_person_id: int, start: date) -> TenantNights:
    """Nächte des Mandanten ab `start` (ohne Ende: die Zukunft vollständig)."""
    tenant = db_master.InsuredPerson.objects.get(pk=insured_person_id)
    window = (tenant.night_shift_start, tenant.night_shift_end)
    employments = {e.pk: FeedEmployment(e.pk, insured_person_id, e.assistant.first_name, e.assistant.name,
                                        _window(e, window))
                   for e in db_master.Employment.objects.filter(insured_person_id=insured_person_id)
                   .select_related("assistant")}
    planned = {p.date: (p.employment_id, p.remark) for p in db_planning.PlannedNightShift.objects.filter(
        insured_person_id=insured_person_id, date__gte=start)}
    recorded: dict[date, list[int]] = {}
    for day, employment_id in (db_recording.Shift.objects.filter(
            employment__insured_person_id=insured_person_id, night_shift=True, date__gte=start)
            .values_list("date", "employment_id")):
        recorded.setdefault(day, []).append(employment_id)
    db_ha.Location.get_default_location()  # Standardort «Zu Hause» wird beim ersten Gebrauch angelegt
    locations = [FeedLocation(loc.pk, loc.name, loc.category, tenant.home_address if loc.standard else loc.address,
                              loc.standard)
                 for loc in db_ha.Location.objects.filter(Q(insured_person_id=insured_person_id) | Q(standard=True))]
    stays = [FeedStay(s.location_id, s.start, s.end)
             for s in db_ha.Stay.objects.filter(insured_person_id=insured_person_id, end__gt=start)]
    return TenantNights(insured_person_id, tenant.first_name, tenant.name, tenant.calendar_privacy == "neutral",
                        tenant.home_address, window, employments, planned, recorded, locations, stays)
