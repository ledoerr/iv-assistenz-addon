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


@dataclass(frozen=True)
class GridDay:
    """ERF-19: ein Tag im Raster mit der Nacht, die an diesem Tag beginnt."""

    day: date
    #: Tagesstunden (ohne die Stunden am Morgen nach einer Nachtwache)
    shifts: tuple[ShiftRecord, ...]
    #: Stunden am Morgen nach der Nachtwache des Vortags (ERF-13)
    morning: tuple[ShiftRecord, ...]
    night: ShiftRecord | None
    #: Stand der Nacht, siehe `engines.rules.classify_night`
    night_state: str
    planned: PlannedNight | None
    #: Morgen des Folgetags, auch im nächsten Monat
    morning_after: tuple[ShiftRecord, ...]
    recordable: bool
    today: bool

    @property
    def hours(self) -> Decimal:
        return sum((e.hours for e in self.shifts), Decimal("0"))

    @property
    def morning_hours(self) -> Decimal:
        return sum((e.hours for e in self.morning), Decimal("0"))

    @property
    def morning_after_hours(self) -> Decimal:
        return sum((e.hours for e in self.morning_after), Decimal("0"))

    @property
    def row(self) -> int:
        """Zeile im Raster: pro Tag zwei halbe Zeilen; die Nacht beginnt eine halbe Zeile später."""
        return 2 * self.day.day - 1

    @property
    def night_row(self) -> int:
        return 2 * self.day.day


@dataclass(frozen=True)
class GridView:
    """ERF-19: Monat als Raster; die Nächte liegen zwischen den Tagen."""

    month: MonthView
    days: tuple[GridDay, ...]
    #: Nachtwache vom letzten Tag des Vormonats auf den 1. (ragt in den Monat)
    night_before: ShiftRecord | None
    #: Spalte der Nächte nur, wenn Nachtwachen hinterlegt oder erfasst sind (ERF-14)
    show_nights: bool


class ShiftManager:
    #: ERF-19: Schnellwahl der Morgenstunden
    MORNING_QUICK_HOURS = rules.MORNING_QUICK_HOURS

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

    def show_grid(self, employment_id: int, year: int, month: int) -> GridView:
        """ERF-19: Monat als Raster, für die Assistenzperson und (nur lesend) für die Verwaltung."""
        view = self.show_month(employment_id, year, month)
        first, last = get_month_bounds(year, month)
        today, recording_from = clock.today(), view.employment.recording_from
        night_before = self._find_night(employment_id, first - timedelta(days=1))
        nights = {e.date: e for e in view.shifts if e.night_shift}
        planned = {p.day: p for p in view.planned_nights if not p.dismissed}

        def is_morning(e: ShiftRecord) -> bool:
            return e.follows_night and (e.date - timedelta(days=1) in nights or (e.date == first and bool(night_before)))

        mornings: dict[date, list[ShiftRecord]] = {}
        for e in view.shifts:
            if is_morning(e):
                mornings.setdefault(e.date, []).append(e)
        if last in nights:
            mornings[last + timedelta(days=1)] = self._list_mornings(employment_id, last)
        days = []
        for number in range(last.day):
            day = first + timedelta(days=number)
            days.append(GridDay(
                day, tuple(e for e in view.shifts if e.date == day and e.hours and not is_morning(e)),
                tuple(mornings.get(day, ())), nights.get(day),
                rules.classify_night(day, recorded=day in nights, planned=day in planned, today=today,
                                     recording_from=recording_from),
                planned.get(day), tuple(mornings.get(day + timedelta(days=1), ())),
                rules.is_day_recordable(day, today, recording_from), day == today))
        return GridView(view, tuple(days), night_before,
                        bool(view.employment.night_shifts or nights or night_before))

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
                    follow_up.date, follow_up.hours, follows_night=True)))
        return ids

    def update_shift(self, employment_id: int, shift_id: int, data: ShiftInput) -> None:
        employment = self._master.get_employment(employment_id)
        old = self._shifts.get_shift(employment_id, shift_id)
        self._require_editable(employment_id, old.date)
        self._check(employment, data, exclude_id=shift_id)
        follows_night = old.follows_night and data.date == old.date and not data.night_shift
        with transaction.atomic():
            self._shifts.update_shift(employment_id, shift_id, ShiftData(data.date, data.hours, data.night_shift,
                                                                         data.remark, follows_night))
            if old.night_shift and (data.date != old.date or not data.night_shift):
                self._release_mornings(employment_id, old.date)

    def delete_shift(self, employment_id: int, shift_id: int) -> None:
        old = self._shifts.get_shift(employment_id, shift_id)
        self._require_editable(employment_id, old.date)
        with transaction.atomic():
            self._shifts.delete_shift(employment_id, shift_id)
            if old.night_shift:
                self._release_mornings(employment_id, old.date)

    # --- Erfassen im Raster (ERF-19) -----------------------------------------------------------------

    def change_shift(self, employment_id: int, shift_id: int, hours: Decimal | None = None,
                     remark: str | None = None) -> None:
        """Nur Stunden und/oder Bemerkung eines Einsatzes ändern; `None` lässt den Wert stehen."""
        old = self._shifts.get_shift(employment_id, shift_id)
        new = ShiftInput(old.date, old.hours if hours is None else hours, old.night_shift,
                         old.remark if remark is None else remark)
        if (new.hours, new.remark) != (old.hours, old.remark):
            self.update_shift(employment_id, shift_id, new)

    def change_night(self, employment_id: int, night: date, morning_hours: Decimal | None = None,
                     remark: str | None = None) -> None:
        """Bemerkung der Nachtwache und Stunden am Morgen danach ändern (ERF-13); `None` lässt den Wert stehen,
        0 Stunden entfernen den Morgen. Die Morgenstunden sind ein eigener Einsatz am Folgetag mit allen Regeln."""
        shift = self._get_night(employment_id, night)
        with transaction.atomic():
            if remark is not None:
                self.change_shift(employment_id, shift.id, remark=remark)
            if morning_hours is not None:
                self._set_morning_hours(employment_id, night, morning_hours)

    def _set_morning_hours(self, employment_id: int, night: date, hours: Decimal) -> None:
        mornings = self._list_mornings(employment_id, night)
        if not hours or len(mornings) > 1:
            for e in mornings[1:] if hours else mornings:
                self.delete_shift(employment_id, e.id)
        if not hours:
            return
        if mornings:
            self.change_shift(employment_id, mornings[0].id, hours=hours)
            return
        day = night + timedelta(days=1)
        self._check(self._master.get_employment(employment_id), ShiftInput(day, hours))
        self._shifts.record_shift(employment_id, ShiftData(day, hours, follows_night=True))

    def remove_night(self, employment_id: int, night: date) -> None:
        """Nachtwache samt Stunden am Morgen danach entfernen; Tagesstunden im selben Einsatz bleiben.
        Ist einer der beiden Monate gesperrt, bleibt alles stehen."""
        shift = self._get_night(employment_id, night)
        with transaction.atomic():
            for e in self._list_mornings(employment_id, night):
                self.delete_shift(employment_id, e.id)
            if shift.hours:
                self.update_shift(employment_id, shift.id, ShiftInput(shift.date, shift.hours, False, shift.remark))
            else:
                self.delete_shift(employment_id, shift.id)

    def remove_hours(self, employment_id: int, shift_id: int) -> None:
        """Tages- oder Morgenstunden entfernen; eine Nachtwache im selben Einsatz bleibt."""
        shift = self._shifts.get_shift(employment_id, shift_id)
        if shift.night_shift:
            self.change_shift(employment_id, shift_id, hours=Decimal("0"))
        else:
            self.delete_shift(employment_id, shift_id)

    def _find_night(self, employment_id: int, night: date) -> ShiftRecord | None:
        m = self._shifts.get_month(employment_id, night.year, night.month)
        return next((e for e in m.shifts if e.date == night and e.night_shift), None)

    def _get_night(self, employment_id: int, night: date) -> ShiftRecord:
        shift = self._find_night(employment_id, night)
        if shift is None:
            raise RuleViolation(f"Für die Nacht vom {night:%d.%m.%Y} ist keine Nachtwache erfasst.")
        return shift

    def _list_mornings(self, employment_id: int, night: date) -> list[ShiftRecord]:
        """Stunden am Morgen nach dieser Nacht (normalerweise höchstens ein Einsatz)."""
        day = night + timedelta(days=1)
        return [e for e in self._shifts.get_month(employment_id, day.year, day.month).shifts
                if e.date == day and e.follows_night]

    def _release_mornings(self, employment_id: int, night: date) -> None:
        """Ohne die Nachtwache bleiben ihre Morgenstunden als gewöhnlicher Einsatz stehen (ERF-18)."""
        for e in self._list_mornings(employment_id, night):
            self._shifts.update_shift(employment_id, e.id, ShiftData(e.date, e.hours, e.night_shift, e.remark))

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
