"""NFA-07 ShiftAccess: Einsätze und Monatsstatus einer Anstellung als Datenklassen (ERF-*).

Sichtbar sind die Anstellungen der verwalteten Mandanten und die eigenen Anstellungen der Assistenzperson;
fremde gibt es nicht (`NotFound`, MAN-14).
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Count, Q

from storage.time_recording import models as db_recording
from utilities import clock
from storage.master_data import models as db_master
from utilities.errors import NotFound
from utilities.security import Context


#: Automatische Bemerkung bis 0.34; steht noch in freigegebenen Monaten (ERF-18)
AUTOMATIC_MORNING_REMARK = "Morgen nach Nachtwache"


@dataclass(frozen=True)
class ShiftRecord:
    id: int
    date: date
    hours: Decimal
    night_shift: bool
    remark: str
    created_by_id: int | None
    employment_id: int | None = None
    follows_night: bool = False  # ERF-18: Stunden am Morgen nach der Nachtwache des Vortags

    @property
    def visible_remark(self) -> str:
        """Bemerkung zum Anzeigen; die frühere automatische sagt beim zugeordneten Morgen nichts Neues."""
        return "" if self.follows_night and self.remark == AUTOMATIC_MORNING_REMARK else self.remark


def _shift(e: db_recording.Shift) -> ShiftRecord:
    return ShiftRecord(e.pk, e.date, e.hours, e.night_shift, e.remark, e.created_by_id, e.employment_id,
                       e.follows_night)


@dataclass(frozen=True)
class MonthSummary:
    """Stand eines Monats für Übersichten (MAN-12/13); nur Monate mit Status oder Einsätzen."""

    employment_id: int
    year: int
    month: int
    status: str
    hours: Decimal
    nights: int

    @property
    def label(self) -> str:
        return f"{db_recording.MONTH_NAMES[self.month - 1]} {self.year}"

    @property
    def status_label(self) -> str:
        return dict(db_recording.PayrollMonth.STATUS)[self.status]


@dataclass(frozen=True)
class MonthRecord:
    employment_id: int
    year: int
    month: int
    status: str  # gespeicherter Wert: "open" | "submitted" | "approved"
    confirmed_at: datetime | None
    confirmed_by_id: int | None
    approved_at: datetime | None
    rejection_reason: str
    shifts: tuple[ShiftRecord, ...]
    confirmed_by_name: str | None = None

    @property
    def label(self) -> str:
        return f"{db_recording.MONTH_NAMES[self.month - 1]} {self.year}"

    @property
    def status_label(self) -> str:
        return dict(db_recording.PayrollMonth.STATUS)[self.status]


@dataclass(frozen=True)
class SubmittedMonth:
    employment_id: int
    assistant_name: str
    year: int
    month: int
    label: str


@dataclass(frozen=True)
class ShiftData:
    date: date
    hours: Decimal
    night_shift: bool = False
    remark: str = ""
    follows_night: bool = False


@dataclass(frozen=True)
class ShiftChangeRecord:
    """ERF-11: ein Eintrag im Änderungsprotokoll; `before`/`after`: date (ISO), hours, night_shift, remark; `follows_night` nur
    bei Stunden am Morgen nach der Nachtwache (ab 0.35)."""

    changed_at: datetime
    changed_by: str
    action: str
    action_label: str
    before: dict | None
    after: dict | None


def _values(e) -> dict:
    return {"date": e.date.isoformat(), "hours": str(Decimal(e.hours).quantize(Decimal("0.01"))),
            "night_shift": e.night_shift, "remark": e.remark,
            **({"follows_night": True} if e.follows_night else {})}


class ShiftAccess:
    def __init__(self, context: Context):
        self.context = context

    def _employment_ids(self):
        administered = self.context.get_administered_scope()
        qs = db_master.Employment.objects.all()
        if self.context.tenant_id is not None:
            qs = qs.filter(insured_person_id=self.context.tenant_id)
        return qs.filter(Q(insured_person_id__in=administered) | Q(pk__in=self.context.employment_ids))

    def _require_employment(self, employment_id: int) -> None:
        if not self._employment_ids().filter(pk=employment_id).exists():
            raise NotFound

    def get_month(self, employment_id: int, year: int, month: int) -> MonthRecord:
        """Monat mit allen Einsätzen; ohne gespeicherten Status gilt «offen» (es wird nichts angelegt)."""
        self._require_employment(employment_id)
        m = (db_recording.PayrollMonth.objects.filter(employment_id=employment_id, year=year, month=month)
             .select_related("confirmed_by").first())
        # ERF-06: zeitliche Folge am selben Tag (Morgen nach der Nacht, Tagesstunden, Nacht), unabhängig von der
        # Reihenfolge der Erfassung
        records = (db_recording.Shift.objects.filter(employment_id=employment_id, date__year=year, date__month=month)
                   .order_by("date", "-follows_night", "night_shift", "id"))
        shifts = tuple(_shift(e) for e in records)
        if m is None:
            return MonthRecord(employment_id, year, month, db_recording.PayrollMonth.OPEN, None, None, None, "", shifts)
        by = m.confirmed_by
        return MonthRecord(employment_id, year, month, m.status, m.confirmed_at, m.confirmed_by_id,
                           m.approved_at, m.rejection_reason, shifts,
                           (by.get_full_name() or by.email) if by else None)

    def get_shift(self, employment_id: int, shift_id: int) -> ShiftRecord:
        self._require_employment(employment_id)
        e = db_recording.Shift.objects.filter(pk=shift_id, employment_id=employment_id).first()
        if e is None:
            raise NotFound
        return _shift(e)

    def find_shift(self, shift_id: int) -> ShiftRecord:
        """Einsatz einer sichtbaren Anstellung ohne Angabe der Anstellung (Adresse /erfassung/einsatz/<id>/)."""
        e = db_recording.Shift.objects.filter(pk=shift_id, employment__in=self._employment_ids()).first()
        if e is None:
            raise NotFound
        return _shift(e)

    def list_month_summaries(self, employment_ids, months) -> dict[tuple[int, int, int], MonthSummary]:
        """Status, Stunden und Nächte pro (Anstellung, Jahr, Monat); fehlt ein Monat, ist er leer (noch nichts
        erfasst)."""
        ids = set(self._employment_ids().filter(pk__in=list(employment_ids)).values_list("pk", flat=True))
        months = set(months)
        status = {(m.employment_id, m.year, m.month): m.status
                  for m in db_recording.PayrollMonth.objects.filter(employment_id__in=ids) if (m.year, m.month) in months}
        shifts_by_month: dict[tuple[int, int, int], list] = {}
        years = {j for j, _ in months}
        for e in db_recording.Shift.objects.filter(employment_id__in=ids, date__year__in=years):
            key = (e.employment_id, e.date.year, e.date.month)
            if key[1:] in months:
                shifts_by_month.setdefault(key, []).append(e)
        result = {}
        for key in set(status) | set(shifts_by_month):
            e = shifts_by_month.get(key, [])
            result[key] = MonthSummary(*key, status.get(key, db_recording.PayrollMonth.OPEN), sum((x.hours for x in e), Decimal("0")),
                                       len({x.date for x in e if x.night_shift}))
        return result

    def count_hours(self, employment_id: int, since: date) -> dict[Decimal, int]:
        """ERF-16: wie oft welche Stundenzahl seit `since` erfasst wurde (nur Einsätze mit Stunden)."""
        self._require_employment(employment_id)
        rows = (db_recording.Shift.objects.filter(employment_id=employment_id, date__gte=since, hours__gt=0)
                .values("hours").annotate(n=Count("id")))
        return {row["hours"]: row["n"] for row in rows}

    def record_shift(self, employment_id: int, data: ShiftData) -> int:
        self._require_employment(employment_id)
        with transaction.atomic():
            e = db_recording.Shift.objects.create(employment_id=employment_id, date=data.date, hours=data.hours,
                                       night_shift=data.night_shift, remark=data.remark,
                                       follows_night=data.follows_night, created_by_id=self.context.user_id)
            self._log(employment_id, e.pk, db_recording.ShiftChange.CREATED, None, _values(data))
        return e.pk

    def update_shift(self, employment_id: int, shift_id: int, data: ShiftData) -> None:
        old = self.get_shift(employment_id, shift_id)
        with transaction.atomic():
            db_recording.Shift.objects.filter(pk=shift_id).update(date=data.date, hours=data.hours, night_shift=data.night_shift,
                                                       remark=data.remark, follows_night=data.follows_night,
                                                       changed_at=clock.now())
            if _values(old) != _values(data):
                self._log(employment_id, shift_id, db_recording.ShiftChange.CHANGED, _values(old), _values(data))

    def delete_shift(self, employment_id: int, shift_id: int) -> None:
        old = self.get_shift(employment_id, shift_id)
        with transaction.atomic():
            db_recording.Shift.objects.filter(pk=shift_id).delete()
            self._log(employment_id, shift_id, db_recording.ShiftChange.DELETED, _values(old), None)

    def _log(self, employment_id: int, shift_id: int, action: str, before: dict | None, after: dict | None) -> None:
        """ERF-11: Eintrag im Änderungsprotokoll mit Login und Name zum Zeitpunkt der Änderung."""
        user = get_user_model().objects.filter(pk=self.context.user_id).first() if self.context.user_id else None
        name = (user.get_full_name() or user.username) if user else ""
        db_recording.ShiftChange.objects.create(employment_id=employment_id, shift_id=shift_id, action=action,
                                                before=before, after=after, changed_by=user, changed_by_name=name,
                                                changed_at=clock.now())

    def list_changes(self, employment_id: int, first: date, last: date) -> list[ShiftChangeRecord]:
        """ERF-11: Änderungen an Einsätzen, deren Datum (vorher oder nachher) im Zeitraum liegt; neueste zuerst."""
        self._require_employment(employment_id)
        result = []
        for c in db_recording.ShiftChange.objects.filter(employment_id=employment_id):
            days = {date.fromisoformat(v["date"]) for v in (c.before, c.after) if v}
            if any(first <= d <= last for d in days):
                result.append(ShiftChangeRecord(c.changed_at, c.changed_by_name, c.action, c.get_action_display(),
                                                c.before, c.after))
        return result

    def set_month_status(self, employment_id: int, year: int, month: int, status: str, *, reason: str = "") -> None:
        """Statuswechsel (ERF-07/08): eingereicht = bestätigt durch den Benutzer des Kontexts; offen = zurückgewiesen
        mit Grund; freigegeben = Zeitpunkt der Freigabe. Die Regeln prüft der Manager."""
        self._require_employment(employment_id)
        m, _ = db_recording.PayrollMonth.objects.get_or_create(employment_id=employment_id, year=year, month=month)
        m.status = status
        if status == db_recording.PayrollMonth.SUBMITTED:
            m.confirmed_at, m.confirmed_by_id, m.rejection_reason = clock.now(), self.context.user_id, ""
        elif status == db_recording.PayrollMonth.OPEN:
            m.confirmed_at, m.confirmed_by_id, m.rejection_reason = None, None, reason
        elif status == db_recording.PayrollMonth.APPROVED:
            m.approved_at = clock.now()
        m.save()

    def list_submitted_months(self) -> list[SubmittedMonth]:
        """MAN-12: eingereichte Monate der Anstellungen des Mandanten im Kontext, älteste zuerst."""
        self.context.require_administration()
        qs = (db_recording.PayrollMonth.objects.filter(employment__in=self._employment_ids(), employment__insured_person_id=self.context.tenant_id,
                                   status=db_recording.PayrollMonth.SUBMITTED)
              .select_related("employment__assistant").order_by("year", "month"))
        return [SubmittedMonth(m.employment_id, str(m.employment.assistant), m.year, m.month, m.label) for m in qs]
