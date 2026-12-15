"""PLA: Zugriff auf die Einsatzplanung (geplante Nachtwachen).

Lesen dürfen Verwaltung und zugeordnete Angehörige des Mandanten im Kontext (PLA-02), schreiben nur die
Verwaltung; die Assistenzperson liest ihre eigenen Anstellungen. Fremde Mandanten → `NotFound`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from django.db import transaction

from storage.master_data import models as db_master
from storage.planning import models as db_planning
from storage.time_recording import models as db_recording
from utilities.errors import NotFound
from utilities.security import Context


@dataclass(frozen=True)
class NightShiftAssistant:
    """Anstellung, die Nachtwachen leistet (Auswahl in der Planung)."""

    employment_id: int
    abbreviation: str
    first_name: str
    last_name: str
    active: bool

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


@dataclass(frozen=True)
class PlannedNight:
    day: date
    employment_id: int
    abbreviation: str
    assistant_name: str
    away_confirmed: bool = False  # PLA-09
    remark: str = ""  # PLA-01
    dismissed: bool = False  # PLA-04: Vorschlag von der Assistenzperson verworfen


@dataclass(frozen=True)
class RecordedNight:
    """PLA-06/07: erfasste Nachtwache, nur Datum und Anstellung (keine Stunden, PLA-02)."""

    day: date
    employment_id: int
    abbreviation: str
    assistant_name: str


@dataclass(frozen=True)
class HolidayCalendar:
    """PLA-05: Ferienkalender eines Mandanten und Ergebnis des letzten Abrufs."""

    url: str
    checked_at: datetime | None
    loaded_at: datetime | None
    error: str
    holidays: int  # Zahl der gespeicherten Ferien


@dataclass(frozen=True)
class SchoolHoliday:
    name: str
    first_day: date
    last_day: date


def _planned(p: db_planning.PlannedNightShift) -> PlannedNight:
    a = p.employment.assistant
    return PlannedNight(p.date, p.employment_id, p.employment.abbreviation, f"{a.first_name} {a.name}",
                        p.away_confirmed, p.remark, p.dismissed)


class PlanningAccess:
    def __init__(self, context: Context):
        self.context = context

    def _tenant_id(self) -> int:
        """Mandant im Kontext, den der Kontext lesen darf (Verwaltung oder Angehörige)."""
        tenant_id = self.context.tenant_id
        if not self.context.can_record_stays(tenant_id):
            raise NotFound
        return tenant_id

    def list_night_shift_assistants(self) -> list[NightShiftAssistant]:
        """Anstellungen des Mandanten mit Nachtwachen (auch inaktive, für bestehende Planung)."""
        qs = (db_master.Employment.objects.filter(insured_person_id=self._tenant_id(), night_shifts=True)
              .select_related("assistant").order_by("abbreviation", "assistant__first_name"))
        return [NightShiftAssistant(e.pk, e.abbreviation, e.assistant.first_name, e.assistant.name,
                                    e.active and e.assistant.active) for e in qs]

    def list_planned_nights(self, start: date, end: date) -> list[PlannedNight]:
        """Geplante Nachtwachen des Mandanten in [start, end)."""
        qs = (db_planning.PlannedNightShift.objects
              .filter(insured_person_id=self._tenant_id(), date__gte=start, date__lt=end)
              .select_related("employment__assistant"))
        return [_planned(p) for p in qs]

    def replace_planned_nights(self, changes: dict[date, int | None], *, away_confirmed: bool = False,
                               remarks: dict[date, str] | None = None) -> None:
        """PLA-03: geplante Nachtwache pro Nacht setzen (None = keine); nur die Verwaltung.

        Eine geänderte Nacht verliert die Bestätigung «ausser Haus», ausser ``away_confirmed`` (PLA-09), und einen
        verworfenen Vorschlag (PLA-04: neu geplant = neuer Vorschlag). Die
        Bemerkung (PLA-01) wird nur für Nächte in ``remarks`` gesetzt, sonst bleibt sie."""
        tenant_id = self._tenant_id()
        self.context.require_administration(tenant_id)
        valid = set(db_master.Employment.objects.filter(insured_person_id=tenant_id).values_list("pk", flat=True))
        if any(e is not None and e not in valid for e in changes.values()):
            raise NotFound
        with transaction.atomic():
            for day, employment_id in changes.items():
                qs = db_planning.PlannedNightShift.objects.filter(insured_person_id=tenant_id, date=day)
                if employment_id is None:
                    qs.delete()
                else:
                    defaults = {"employment_id": employment_id, "away_confirmed": away_confirmed,
                                "dismissed": False, "changed_by_id": self.context.user_id}
                    if remarks is not None and day in remarks:
                        defaults["remark"] = remarks[day]
                    db_planning.PlannedNightShift.objects.update_or_create(
                        insured_person_id=tenant_id, date=day, defaults=defaults)

    def update_remarks(self, remarks: dict[date, str]) -> None:
        """PLA-01: nur die Bemerkung bestehender geplanter Nachtwachen ändern; nur die Verwaltung."""
        tenant_id = self._tenant_id()
        self.context.require_administration(tenant_id)
        with transaction.atomic():
            for day, remark in remarks.items():
                db_planning.PlannedNightShift.objects.filter(insured_person_id=tenant_id, date=day).update(
                    remark=remark, changed_by_id=self.context.user_id)

    def list_own_planned_nights(self, employment_id: int, start: date, end: date) -> list[PlannedNight]:
        """PLA-02: geplante Nachtwachen einer eigenen Anstellung (Assistenzperson) bzw. einer verwalteten."""
        e = db_master.Employment.objects.filter(pk=employment_id).first()
        if e is None or not (self.context.can_access_employment(employment_id)
                             or e.insured_person_id in self.context.get_administered_scope()):
            raise NotFound
        qs = (db_planning.PlannedNightShift.objects.filter(employment_id=employment_id, date__gte=start, date__lt=end)
              .select_related("employment__assistant"))
        return [_planned(p) for p in qs]

    def dismiss_planned_night(self, employment_id: int, day: date) -> None:
        """PLA-04: Vorschlag zum Bestätigen verwerfen; nur die Assistenzperson der eigenen Anstellung.

        Die Planung bleibt (Abweichung in der Übersicht); fehlt die geplante Nacht → `NotFound`."""
        if not self.context.can_access_employment(employment_id):
            raise NotFound
        if not db_planning.PlannedNightShift.objects.filter(employment_id=employment_id, date=day).update(dismissed=True):
            raise NotFound

    def list_recorded_nights(self, start: date, end: date) -> list[RecordedNight]:
        """PLA-06/07: erfasste Nachtwachen aller Anstellungen des Mandanten in [start, end).

        Auch für Angehörige lesbar, die sonst keine Einsätze sehen; deshalb nur Datum und Anstellung."""
        qs = (db_recording.Shift.objects
              .filter(employment__insured_person_id=self._tenant_id(), night_shift=True, date__gte=start, date__lt=end)
              .values_list("date", "employment_id", "employment__abbreviation", "employment__assistant__first_name",
                           "employment__assistant__name").distinct().order_by("date", "employment_id"))
        return [RecordedNight(day, e, abbreviation, f"{first} {last}") for day, e, abbreviation, first, last in qs]

    # --- Ferienkalender (PLA-05) ------------------------------------------------------------------------

    def get_holiday_calendar(self) -> HolidayCalendar | None:
        tenant_id = self._tenant_id()
        c = db_planning.HolidayCalendar.objects.filter(insured_person_id=tenant_id).first()
        if c is None:
            return None
        count = db_planning.SchoolHoliday.objects.filter(insured_person_id=tenant_id).count()
        return HolidayCalendar(c.url, c.checked_at, c.loaded_at, c.error, count)

    def save_holiday_calendar_url(self, url: str) -> None:
        """Adresse setzen; leer = Kalender und geladene Ferien entfernen. Nur die Verwaltung."""
        tenant_id = self._tenant_id()
        self.context.require_administration(tenant_id)
        with transaction.atomic():
            if not url:
                db_planning.HolidayCalendar.objects.filter(insured_person_id=tenant_id).delete()
                db_planning.SchoolHoliday.objects.filter(insured_person_id=tenant_id).delete()
                return
            c, _ = db_planning.HolidayCalendar.objects.get_or_create(insured_person_id=tenant_id)
            if c.url != url:
                c.url, c.checked_at, c.error = url, None, ""
                c.save()

    def save_holiday_result(self, checked_at: datetime, *, error: str = "",
                            holidays: list[SchoolHoliday] | None = None) -> None:
        """Ergebnis eines Abrufs: mit ``holidays`` ersetzen sie die bisherigen Ferien, sonst bleiben diese (Fehler)."""
        tenant_id = self._tenant_id()
        self.context.require_administration(tenant_id)
        with transaction.atomic():
            c, _ = db_planning.HolidayCalendar.objects.get_or_create(insured_person_id=tenant_id)
            c.checked_at, c.error = checked_at, error[:300]
            if holidays is not None:
                c.loaded_at = checked_at
                db_planning.SchoolHoliday.objects.filter(insured_person_id=tenant_id).delete()
                db_planning.SchoolHoliday.objects.bulk_create(
                    db_planning.SchoolHoliday(insured_person_id=tenant_id, name=h.name, first_day=h.first_day,
                                              last_day=h.last_day) for h in holidays)
            c.save()

    def list_school_holidays(self, start: date, end: date) -> list[SchoolHoliday]:
        """Ferien mit mindestens einem Tag in [start, end); lesen auch Angehörige."""
        qs = db_planning.SchoolHoliday.objects.filter(insured_person_id=self._tenant_id(), first_day__lt=end,
                                                      last_day__gte=start)
        return [SchoolHoliday(h.name, h.first_day, h.last_day) for h in qs]


def list_tenants_with_holiday_calendar(context: Context) -> list[int]:
    """PLA-05: Mandanten mit Kalenderadresse für den regelmässigen Abruf (nur der Betrieb, ohne Mandantendaten)."""
    context.require_system_administrator()
    return list(db_planning.HolidayCalendar.objects.exclude(url="").order_by("insured_person_id")
                .values_list("insured_person_id", flat=True))
