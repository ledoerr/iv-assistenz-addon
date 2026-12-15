"""NFA-07 ShiftManager: Einsätze erfassen, ändern, löschen und den Monat einreichen (ERF-02 bis ERF-14).

Gilt für die Assistenzperson (eigene, aktive Anstellungen) und die Verwaltung des Mandanten (Korrektur, MAN-16);
welche Anstellungen sichtbar sind, entscheidet der ResourceAccess mit dem Kontext. Die Regeln kommen aus der
RulesEngine.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction

from engines import planning, rules
from resource_access.master_data import Employment, MasterDataAccess
from resource_access.planning import PlannedNight, PlanningAccess
from resource_access.shift import MonthRecord, ShiftAccess, ShiftChangeRecord, ShiftData, ShiftRecord
from utilities import clock
from utilities.errors import NotFound, RuleViolation
from utilities.periods import get_month_bounds
from utilities.security import Context


@dataclass(frozen=True)
class ShiftInput:
    date: date
    hours: Decimal = Decimal("0")
    night_shift: bool = False
    remark: str = ""
    #: ERF-13: Stunden am Morgen nach der Nachtwache, nur beim Neuerfassen
    morning_hours: Decimal | None = None


class ShiftRuleViolation(RuleViolation):
    """Einsatz verletzt eine Regel; `errors` ordnet die Meldungen den Feldern zu (date, hours, night_shift,
    morning_hours)."""

    def __init__(self, errors: dict[str, str]):
        super().__init__(" ".join(errors.values()))
        self.errors = errors


@dataclass(frozen=True)
class MonthView:
    employment: Employment
    month: MonthRecord
    editable: bool
    hours: Decimal
    nights: int
    shifts: tuple[ShiftRecord, ...] = field(default=())
    #: PLA-02: geplante Nachtwachen dieser Anstellung im Monat (nur lesend)
    planned_nights: tuple[PlannedNight, ...] = field(default=())
    #: PLA-04: geplante, vergangene und noch nicht erfasste Nachtwachen zum Bestätigen oder Verwerfen
    suggestions: tuple[PlannedNight, ...] = field(default=())
    #: ERF-17: der ganze Monat liegt vor «Erfassung ab» des Mandanten
    before_recording: bool = False

    def describe_lock(self, hint: str = "") -> str:
        """Meldung, wenn der Monat nicht mehr bearbeitbar ist."""
        if self.before_recording:
            return rules.describe_recording_start(self.employment.recording_from)
        return rules.describe_month_lock(self.month.label, self.month.status, hint)


class ShiftManager:
    def __init__(self, context: Context):
        self.context = context
        self._shifts = ShiftAccess(context)
        self._master = MasterDataAccess(context)

    def list_own_employments(self) -> list[Employment]:
        """MAN-07: aktive Anstellungen der angemeldeten Assistenzperson (ohne Profil `NotFound`)."""
        return self._master.list_own_employments()

    def find_shift(self, shift_id: int) -> ShiftRecord:
        """Einsatz einer sichtbaren Anstellung; `employment_id` steht im Ergebnis."""
        return self._shifts.find_shift(shift_id)

    def show_month(self, employment_id: int, year: int, month: int) -> MonthView:
        employment = self._master.get_employment(employment_id)
        m = self._shifts.get_month(employment_id, year, month)
        first, last = get_month_bounds(year, month)
        planned = PlanningAccess(self.context).list_own_planned_nights(employment_id, first, last + timedelta(days=1))
        before_recording = rules.is_before_recording(last, employment.recording_from)
        editable = rules.is_month_editable(m.status) and not before_recording
        suggestions = [p for p in self._suggestions(planned, m)
                       if not rules.is_before_recording(p.day, employment.recording_from)] if editable else []
        return MonthView(employment, m, editable,
                         sum((e.hours for e in m.shifts), Decimal("0")),
                         len({e.date for e in m.shifts if e.night_shift}), m.shifts, tuple(planned),
                         tuple(suggestions), before_recording)

    @staticmethod
    def _suggestions(planned: list[PlannedNight], month: MonthRecord) -> list[PlannedNight]:
        """PLA-04: Vorschläge aus der Planung (ohne verworfene und bereits erfasste Nachtwachen)."""
        days = planning.find_night_suggestions({p.day: p.dismissed for p in planned},
                                               [e.date for e in month.shifts if e.night_shift], clock.today())
        return [p for p in planned if p.day in set(days)]

    def _find_suggestion(self, employment_id: int, day: date) -> PlannedNight:
        """Offener Vorschlag dieser Nacht; gesperrter Monat bzw. keiner → `RuleViolation`."""
        self._require_editable(employment_id, day)
        planned = PlanningAccess(self.context).list_own_planned_nights(employment_id, day, day + timedelta(days=1))
        m = self._shifts.get_month(employment_id, day.year, day.month)
        found = self._suggestions(planned, m)
        if not found:
            raise RuleViolation(f"Für die Nacht vom {day:%d.%m.%Y} gibt es keinen offenen Vorschlag.")
        return found[0]

    def confirm_planned_night(self, employment_id: int, day: date, morning_hours: Decimal | None = None) -> list[int]:
        """PLA-04: geplante Nachtwache bestätigen = als Einsatz erfassen (A-4: Datum der geplanten Nacht), mit
        Morgenstunden am Folgetag nach ERF-13; es gelten alle Regeln der Erfassung (ERF-09, ERF-14)."""
        self._find_suggestion(employment_id, day)
        return self.record_shift(employment_id, ShiftInput(day, Decimal("0"), True, morning_hours=morning_hours))

    def dismiss_planned_night(self, employment_id: int, day: date) -> None:
        """PLA-04: Vorschlag verwerfen; er erscheint nicht mehr, die Planung bleibt (Abweichung in der Übersicht)."""
        self._find_suggestion(employment_id, day)
        PlanningAccess(self.context).dismiss_planned_night(employment_id, day)

    def list_upcoming_planned_nights(self, employment_id: int, weeks: int = 6) -> list[PlannedNight]:
        """PLA-02: nächste geplante Nachtwachen einer Anstellung ab heute (Assistenzperson, nur lesend)."""
        today = clock.today()
        return PlanningAccess(self.context).list_own_planned_nights(employment_id, today, today + timedelta(weeks=weeks))

    def list_changes(self, employment_id: int, year: int, month: int) -> list[ShiftChangeRecord]:
        """ERF-11: Änderungsprotokoll der Einsätze eines Monats; nur für die Verwaltung des Mandanten."""
        if not self.context.is_administration:
            raise NotFound
        first, last = get_month_bounds(year, month)
        return self._shifts.list_changes(employment_id, first, last)

    def list_quick_hours(self, employment_id: int) -> list[Decimal]:
        """ERF-16: Schnellwahl der Stunden nach den häufigsten Eingaben dieser Anstellung (letzte 180 Tage)."""
        counts = self._shifts.count_hours(employment_id, clock.today() - rules.QUICK_HOURS_PERIOD)
        return rules.choose_quick_hours(counts)

    def record_shift(self, employment_id: int, data: ShiftInput) -> list[int]:
        """Neuer Einsatz, bei Morgenstunden zusätzlich der Folge-Einsatz am nächsten Tag (ERF-13)."""
        employment = self._master.get_employment(employment_id)
        self._check(employment, data)
        try:
            follow_up = rules.plan_follow_up_shift(data.date, data.night_shift, data.morning_hours)
        except ValueError as e:
            raise ShiftRuleViolation({"morning_hours": str(e)})
        if follow_up is not None:
            errors = self._errors(employment, follow_up, extra=[rules.ShiftEntry(data.date, data.hours,
                                                                                 data.night_shift)])
            if errors:
                raise ShiftRuleViolation({"morning_hours": rules.describe_follow_up_errors(errors)})
        with transaction.atomic():
            ids = [self._shifts.record_shift(employment_id, ShiftData(data.date, data.hours, data.night_shift,
                                                                      data.remark))]
            if follow_up is not None:
                ids.append(self._shifts.record_shift(employment_id, ShiftData(
                    follow_up.date, follow_up.hours, False, rules.FOLLOW_UP_REMARK)))
        return ids

    def update_shift(self, employment_id: int, shift_id: int, data: ShiftInput) -> None:
        employment = self._master.get_employment(employment_id)
        old = self._shifts.get_shift(employment_id, shift_id)
        self._require_editable(employment_id, old.date)
        self._check(employment, data, exclude_id=shift_id)
        self._shifts.update_shift(employment_id, shift_id, ShiftData(data.date, data.hours, data.night_shift,
                                                                     data.remark))

    def delete_shift(self, employment_id: int, shift_id: int) -> None:
        old = self._shifts.get_shift(employment_id, shift_id)
        self._require_editable(employment_id, old.date)
        self._shifts.delete_shift(employment_id, shift_id)

    def submit_month(self, employment_id: int, year: int, month: int, confirmed: bool) -> None:
        """ERF-07/ERF-12: einreichen mit digitaler Bestätigung."""
        m = self._shifts.get_month(employment_id, year, month)
        reason = rules.check_submission(status=m.status, has_shifts=bool(m.shifts), year=year, month=month,
                                        today=clock.today(), confirmed=confirmed)
        if reason:
            raise RuleViolation(reason)
        self._shifts.set_month_status(employment_id, year, month, rules.MONTH_SUBMITTED)

    # --- Regeln --------------------------------------------------------------------------------------

    def _require_editable(self, employment_id: int, day: date) -> None:
        recording_from = self._master.get_employment(employment_id).recording_from
        if rules.is_before_recording(day, recording_from):  # ERF-17
            raise RuleViolation(rules.describe_recording_start(recording_from))
        m = self._shifts.get_month(employment_id, day.year, day.month)
        if not rules.is_month_editable(m.status):
            raise RuleViolation(rules.describe_month_lock(m.label, m.status))

    def _errors(self, employment: Employment, entry: rules.ShiftEntry, exclude_id: int | None = None,
                extra: list[rules.ShiftEntry] = ()) -> dict[str, str]:
        m = self._shifts.get_month(employment.id, entry.date.year, entry.date.month)
        same_day = [rules.ShiftEntry(e.date, e.hours, e.night_shift) for e in m.shifts
                    if e.date == entry.date and e.id != exclude_id]
        same_day += [e for e in extra if e.date == entry.date]
        return rules.check_shift(entry, today=clock.today(), night_shifts_allowed=employment.night_shifts,
                                 same_day=same_day, month=rules.MonthState(m.label, m.status),
                                 recording_from=employment.recording_from)

    def _check(self, employment: Employment, data: ShiftInput, exclude_id: int | None = None) -> None:
        errors = self._errors(employment, rules.ShiftEntry(data.date, data.hours or Decimal("0"), data.night_shift),
                              exclude_id)
        if errors:
            raise ShiftRuleViolation(errors)
