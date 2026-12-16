"""PLA: Einsatzplanung – geplante Nachtwachen pro Mandant und Monat (PLA-01 bis PLA-03, PLA-09),
Jahresübersicht pro Schuljahr mit Summen (PLA-06, PLA-07), Ort der Nacht in der Planung (PLA-13) und Schulferien
aus einem Ferienkalender (PLA-05, nur Markierung).

Die Verwaltung plant, Angehörige des Mandanten lesen (PLA-02). Der Ort jeder Nacht kommt aus den
HE-Aufenthalten (ohne Eintrag «zu Hause»); die Verwaltung kann ihn in der Planung setzen, gespeichert wird er als
HE-Aufenthalt nach den Regeln von HE-04/HE-10 (Engine `helplessness_allowance`, kein Manager ruft einen Manager).
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date, timedelta

from django.db import transaction

from engines import helplessness_allowance as ha_engine
from engines import planning, rules, school_holidays
from resource_access.helplessness_allowance import HelplessnessAllowanceAccess, Location, StayData
from resource_access.master_data import MasterDataAccess, Tenant
from resource_access import holiday_calendar
from resource_access.planning import HolidayCalendar, NightShiftAssistant, PlanningAccess, SchoolHoliday
from resource_access.shift import ShiftAccess
from utilities import clock
from utilities.errors import InvalidInput, NotFound, RuleViolation
from utilities.pdf_renderer import render_template_pdf
from utilities.periods import (MONTH_NAMES, get_adjacent_months, get_adjacent_quarters, get_current_quarter,
                               get_month_bounds, get_quarter_bounds, list_quarters_of)
from utilities.security import Context

LOCKED_PLAN_MESSAGE = ("Der Monat ist für {name} bereits eingereicht oder freigegeben; die Planung dieser Nächte "
                       "kann nicht mehr geändert werden.")
#: PLA-13 (Entscheid 11.12.2026): in der Planung ist der Ort in einem eingereichten HE-Quartal gesperrt, auch für
#: die Verwaltung; eine Korrektur geht über die HE-Seite.
LOCKED_QUARTER_MESSAGE = ("Das HE-Quartal {quarter}/{year} ist bereits eingereicht; der Ort dieser Nächte kann in der "
                          "Planung nicht mehr geändert werden. Korrekturen nur über die HE-Seite.")
#: PLA-13: längster Zeitraum, für den der Ort in einem Schritt gesetzt wird
MAX_LOCATION_NIGHTS = 366


@dataclass(frozen=True)
class PlanNight:
    """Eine Nacht der Monatsplanung."""

    day: date
    location: Location
    employment_id: int | None
    #: Nachtwache dieser Nacht kann nicht mehr geändert werden (Monat eingereicht/freigegeben)
    locked: bool = False
    hint: str = ""
    #: PLA-06: Kürzel der erfassten Nachtwachen und Abweichungen Plan/Erfassung
    recorded: tuple[str, ...] = ()
    deviations: tuple[str, ...] = ()
    #: erfasst, aber nicht (bzw. andere Person) geplant – keine Abweichung, kann übernommen werden
    unplanned: bool = False
    #: PLA-09: Nachtwache ausser Haus bestätigt bzw. noch zu bestätigen
    away_confirmed: bool = False
    can_confirm_away: bool = False
    #: PLA-01: Bemerkung und Kürzel der geplanten Person
    remark: str = ""
    planned_abbreviation: str = ""
    #: PLA-13: Ort nicht mehr änderbar (HE-Quartal eingereicht)
    location_locked: bool = False
    #: PLA-04: Vorschlag von der Assistenzperson verworfen
    dismissed: bool = False
    #: PLA-05: Bezeichnung der Schulferien bzw. des Feiertags (leer = keine)
    holiday: str = ""

    @property
    def at_home(self) -> bool:
        return self.location.default


@dataclass(frozen=True)
class MonthPlanView:
    """PLA-03: Planung eines Monats, eine Zeile pro Nacht."""

    tenant: Tenant
    year: int
    month: int
    label: str
    editable: bool
    nights: list[PlanNight]
    #: wählbare Assistenzpersonen (aktiv, leisten Nachtwachen, Monat offen)
    options: list[NightShiftAssistant]
    #: alle Assistenzpersonen mit Nachtwachen (auch für die Anzeige bestehender Planung)
    assistants: dict[int, NightShiftAssistant]
    previous: tuple[int, int]
    next: tuple[int, int]
    today: date
    #: PLA-07: Summen des Monats (nur erfasste Nachtwachen gezählt) und Schuljahr für die Übersicht
    totals: planning.NightTotals | None = None
    school_year: int = 0
    by_location: list[tuple[Location, int]] = field(default_factory=list)
    #: Kürzel, Name, geplante und erfasste Nachtwachen (PLA-07)
    by_assistant: list[tuple[str, str, int, int]] = field(default_factory=list)
    #: PLA-06: Zahl der erfassten, nicht geplanten Nachtwachen, die die Verwaltung übernehmen kann
    to_adopt: int = 0
    #: PLA-13: wählbare Orte (Standardort zuerst, aktive und im Monat verwendete)
    locations: list[Location] = field(default_factory=list)


@dataclass(frozen=True)
class QuarterPlanView:
    """PLA-14: Planung eines Quartals als Kalender (Ort und Nachtwache pro Nacht), drei Monate untereinander."""

    tenant: Tenant
    year: int
    quarter: int
    label: str
    editable: bool
    months: list[MonthPlanView]
    #: wählbare Orte und Assistenzpersonen über alle Monate des Quartals
    locations: list[Location]
    options: list[NightShiftAssistant]
    assistants: dict[int, NightShiftAssistant]
    previous: tuple[int, int]
    next: tuple[int, int]
    today: date

    @property
    def nights(self) -> list[PlanNight]:
        return [n for m in self.months for n in m.nights]


@dataclass(frozen=True)
class NightComparison:
    """Eine Nacht einer Anstellung: geplant und/oder erfasst (Prüfen und Freigeben des Monats)."""

    day: date
    location: Location
    planned: bool  # für diese Person geplant
    recorded: bool  # von dieser Person erfasst
    planned_other: str = ""  # Kürzel, wenn eine andere Person geplant ist
    status: str = ""
    hint: str = ""
    away_confirmed: bool = False
    can_confirm_away: bool = False
    deviation: bool = False  # geplant, aber nicht erfasst (Nacht vorbei)
    remark: str = ""  # PLA-01


@dataclass(frozen=True)
class EmploymentNightsView:
    """PLA-04/06: Planung und Erfassung der Nachtwachen einer Anstellung in einem Monat."""

    nights: list[NightComparison]
    #: erfasste, nicht geplante Nächte dieser Person, die übernommen werden können (bis zur Freigabe)
    to_adopt: int


@dataclass(frozen=True)
class YearCell:
    """PLA-06: eine Nacht der Übersicht über alle Monate (grosser Bildschirm)."""

    night: planning.OverviewNight
    location: Location
    #: Kürzel der erfassten Nachtwachen; sonst das der geplanten (``planned_only``)
    shift: str
    planned_only: bool
    remark: str = ""  # PLA-01
    holiday: str = ""  # PLA-05


@dataclass(frozen=True)
class HolidayCalendarView:
    """PLA-05: Ferienkalender mit Ergebnis des letzten Abrufs und den Ferien ab dem laufenden Schuljahr."""

    calendar: HolidayCalendar | None
    holidays: list[SchoolHoliday]


@dataclass(frozen=True)
class YearMonth:
    year: int
    month: int
    label: str
    totals: planning.NightTotals

    @property
    def short_label(self) -> str:
        """«Sep 26» für die Jahrestabelle auf dem Telefon."""
        return f"{MONTH_NAMES[self.month - 1][:3]} {self.year % 100:02d}"


@dataclass(frozen=True)
class YearView:
    """PLA-06/07: Jahresübersicht eines Schuljahres (Juli bis Juni)."""

    tenant: Tenant
    start_year: int
    label: str
    months: list[YearMonth]
    total: planning.NightTotals
    #: Tag 1–31 mit je einer Zelle pro Monat (None, wenn es den Tag im Monat nicht gibt)
    grid: list[tuple[int, list[YearCell | None]]]
    by_location: list[tuple[Location, int]]
    by_assistant: list[tuple[str, str, int, int]]  # Kürzel, Name, geplante und erfasste Nachtwachen
    previous: int
    next: int
    today: date
    editable: bool


class PlanningManager:
    def __init__(self, context: Context):
        if not context.can_record_stays(context.tenant_id):  # Verwaltung oder zugeordnete Angehörige
            raise NotFound
        self.context = context
        self._planning = PlanningAccess(context)
        self._ha = HelplessnessAllowanceAccess(context)
        self._master = MasterDataAccess(context)
        self._shifts = ShiftAccess(context)

    @property
    def can_plan(self) -> bool:
        return self.context.can_administer(self.context.tenant_id)

    def _month(self, year: int, month: int) -> tuple[date, date]:
        if not 1 <= month <= 12:
            raise RuleViolation("Monat 1 bis 12.")
        first, last = get_month_bounds(year, month)
        return first, last + timedelta(days=1)

    def _night_locations(self, start: date, end: date) -> dict[date, Location]:
        """Ort jeder Nacht in [start, end) aus den HE-Aufenthalten; ohne Eintrag der Standardort."""
        locations = self._ha.list_locations()
        default = next(loc for loc in locations if loc.default)
        by_id = {loc.id: loc for loc in locations}
        engine_locations = {loc.id: ha_engine.Location(loc.id, loc.name, loc.category) for loc in locations}
        stays = [ha_engine.Stay(s.start, s.end, engine_locations[s.location_id], s.id)
                 for s in self._ha.list_stays(start, end)]
        try:
            nights = ha_engine.assign_nights(start, end, stays, engine_locations[default.id])
        except ValueError as e:
            raise RuleViolation(str(e))
        return {n.day: by_id[n.location.key] for n in nights}

    def _ha_recording_from(self) -> tuple[int, int] | None:
        """HE-14: erstes Quartal, dessen Orte in der App erfasst werden (Jahr, Quartal); davor gesperrt."""
        first = self._master.get_tenant(self.context.tenant_id).helplessness_allowance_recording_from
        return get_current_quarter(first) if first else None

    @staticmethod
    def _name(assistants: dict[int, NightShiftAssistant], employment_id: int) -> str:
        return assistants[employment_id].full_name if employment_id in assistants else "diese Person"

    def _locked_months(self, employment_ids, year: int, month: int, *,
                       alignment: bool = False) -> set[tuple[int, int, int]]:
        """(Anstellung, Jahr, Monat), deren Planung gesperrt ist.

        PLA-01: Planen nur, solange der Monat offen ist. ``alignment``: Übernehmen erfasster Nachtwachen und
        Bestätigen «ausser Haus» gleichen die Planung nur an das Erfasste an und sind bis zur Freigabe erlaubt,
        auch im eingereichten Monat (Entscheid 11.12.2026)."""
        if not self.can_plan:
            return set()
        summaries = self._shifts.list_month_summaries(list(employment_ids), [(year, month)])
        if alignment:
            return {key for key, s in summaries.items() if s.status == rules.MONTH_APPROVED}
        return {key for key, s in summaries.items() if not rules.is_month_editable(s.status)}

    def _overview(self, start: date, end: date) -> tuple[list[planning.OverviewNight], dict[int, Location],
                                                         dict[int, tuple[str, str]]]:
        """PLA-06: Nächte in [start, end) mit Ort, geplanter und erfasster Nachtwache.

        Liefert die Nächte, die Orte nach Schlüssel und Kürzel/Name pro Anstellung. Gezählt werden später nur die
        erfassten Nachtwachen (A-6)."""
        locations = self._night_locations(start, end)
        names = {a.employment_id: (a.abbreviation, a.full_name) for a in self._planning.list_night_shift_assistants()}
        planned, confirmed = {}, set()
        self._remarks: dict[date, str] = {}  # PLA-01: Bemerkungen der zuletzt gelesenen Nächte
        self._dismissed: set[date] = set()  # PLA-04: verworfene Vorschläge
        for p in self._planning.list_planned_nights(start, end):
            planned[p.day] = p.employment_id
            if p.remark:
                self._remarks[p.day] = p.remark
            if p.dismissed:
                self._dismissed.add(p.day)
            if p.away_confirmed:
                confirmed.add(p.day)
            names.setdefault(p.employment_id, (p.abbreviation, p.assistant_name))
        recorded: dict[date, list[int]] = {}
        for r in self._planning.list_recorded_nights(start, end):
            recorded.setdefault(r.day, []).append(r.employment_id)
            names.setdefault(r.employment_id, (r.abbreviation, r.assistant_name))
        today = clock.today()
        nights = [planning.build_night(day, loc.id, planning.get_location_kind(loc.category, loc.default),
                                       planned.get(day), recorded.get(day, ()), today, day in confirmed)
                  for day, loc in locations.items()]
        return nights, {loc.id: loc for loc in locations.values()}, names

    @staticmethod
    def _breakdown(totals: planning.NightTotals, locations: dict[int, Location], names: dict[int, tuple[str, str]]):
        """PLA-07: Nächte pro Ort (meiste zuerst) und geplante/erfasste Nachtwachen pro Assistenzperson."""
        by_location = sorted(((locations[key], count) for key, count in totals.by_location.items()),
                             key=lambda item: (not item[0].default, -item[1], item[0].name))
        employments = set(totals.by_assistant) | set(totals.by_assistant_planned)
        by_assistant = sorted((names[e][0], names[e][1], totals.by_assistant_planned.get(e, 0),
                               totals.by_assistant.get(e, 0)) for e in employments)
        return by_location, by_assistant

    def _check(self, compute):
        try:
            return compute()
        except planning.TotalsMismatch as e:  # nur bei einem Fehler im Programm denkbar
            raise RuleViolation(f"Die Summen der Übersicht stimmen nicht: {e}")

    def show_month_plan(self, year: int, month: int) -> MonthPlanView:
        start, end = self._month(year, month)
        assistants = self._planning.list_night_shift_assistants()
        overview, locations, names = self._overview(start, end)
        involved = ({a.employment_id for a in assistants} | {e for n in overview for e in n.recorded}
                    | {n.planned for n in overview if n.planned is not None})
        locked = self._locked_months(involved, year, month)
        approved = self._locked_months(involved, year, month, alignment=True)
        totals = self._check(lambda: planning.summarize_month(year, month, overview))
        submitted = self._ha.list_submitted_quarters()
        holidays = self._holidays(start, end)
        nights = []
        for n in overview:
            nights.append(PlanNight(
                n.day, locations[n.location], n.planned,
                locked=n.planned is not None and (n.planned, year, month) in locked,
                hint=n.hint, recorded=tuple(names[e][0] for e in n.recorded), deviations=n.deviations,
                unplanned=n.unplanned, away_confirmed=n.away_confirmed,
                can_confirm_away=self.can_plan and n.can_confirm_away and not self._confirm_blocked(n, approved),
                remark=self._remarks.get(n.day, ""),
                planned_abbreviation=names[n.planned][0] if n.planned is not None else "",
                location_locked=rules.is_quarter_locked([get_current_quarter(n.day)], submitted,
                                                        self._ha_recording_from()),
                dismissed=n.day in self._dismissed and bool(n.deviations), holiday=holidays.get(n.day, "")))
        previous, following = get_adjacent_months(year, month)
        by_location, by_assistant = self._breakdown(totals, locations, names)
        options = [a for a in assistants if a.active and (a.employment_id, year, month) not in locked]
        to_adopt = self._nights_to_adopt(overview, assistants, approved) if self.can_plan else {}
        return MonthPlanView(
            self._master.get_tenant(self.context.tenant_id), year, month, f"{MONTH_NAMES[month - 1]} {year}",
            editable=self.can_plan, nights=nights,
            options=options,
            assistants={a.employment_id: a for a in assistants},
            previous=(previous.year, previous.month), next=(following.year, following.month), today=clock.today(),
            totals=totals, school_year=planning.get_school_year(start), by_location=by_location,
            by_assistant=by_assistant, to_adopt=len(to_adopt),
            locations=[loc for loc in self._ha.list_locations()
                       if loc.default or loc.active or loc.id in {n.location.id for n in nights}])

    @staticmethod
    def _nights_to_adopt(overview, assistants, approved, employment_id: int | None = None) -> dict[date, int]:
        """Übernehmbare Nächte: Person leistet Nachtwachen, weder ihr noch der bisher geplanten Person Monat ist
        freigegeben; optional nur für eine Anstellung."""
        if not overview:
            return {}
        year, month = overview[0].day.year, overview[0].day.month
        allowed = {a.employment_id for a in assistants
                   if employment_id in (None, a.employment_id) and (a.employment_id, year, month) not in approved}
        nights = planning.find_nights_to_adopt(overview, allowed)
        planned = {n.day: n.planned for n in overview}
        changes = [planning.PlanChange(day, planned[day], e) for day, e in nights.items()]
        blocked = {c.day for c in planning.find_locked_changes(changes, approved)}
        return {day: e for day, e in nights.items() if day not in blocked}

    def adopt_recorded_nights(self, year: int, month: int, employment_id: int | None = None) -> int:
        """PLA-06: erfasste, nicht geplante Nachtwachen eines Monats in die Planung übernehmen (optional nur einer
        Anstellung, z. B. bei der Freigabe). Nur Personen, die Nachtwachen leisten; bis zur Freigabe des Monats
        erlaubt (Entscheid 11.12.2026). Liefert die Zahl der übernommenen Nächte."""
        self.context.require_administration()
        start, end = self._month(year, month)
        overview, _, _ = self._overview(start, end)
        assistants = self._planning.list_night_shift_assistants()
        ids = {a.employment_id for a in assistants} | {n.planned for n in overview if n.planned is not None}
        approved = self._locked_months(ids, year, month, alignment=True)
        nights = self._nights_to_adopt(overview, assistants, approved, employment_id)
        if nights:
            self._planning.replace_planned_nights(nights)
        return len(nights)

    def confirm_away_night(self, day: date) -> None:
        """PLA-09: erfasste Nachtwache in einer Nacht ausser Haus bestätigen (z. B. Begleitung im Spital).

        Die Nacht wird dabei für die erfassende Person geplant; bis zur Freigabe des Monats erlaubt."""
        self.context.require_administration()
        start, end = self._month(day.year, day.month)
        overview, _, _ = self._overview(start, end)
        night = next(n for n in overview if n.day == day)
        if not night.can_confirm_away:
            raise RuleViolation("In dieser Nacht gibt es keine erfasste Nachtwache ausser Haus zu bestätigen.")
        employment_id = self._confirm_target(night)
        locked = self._locked_months({employment_id} | ({night.planned} - {None}), day.year, day.month,
                                     alignment=True)
        if self._confirm_blocked(night, locked):
            assistants = {a.employment_id: a for a in self._planning.list_night_shift_assistants()}
            raise RuleViolation(LOCKED_PLAN_MESSAGE.format(name=self._name(assistants, employment_id)))
        self._planning.replace_planned_nights({day: employment_id}, away_confirmed=True)

    @staticmethod
    def _confirm_target(night: planning.OverviewNight) -> int:
        """Anstellung, für die eine bestätigte Nacht ausser Haus geplant wird: die geplante, wenn sie erfasst hat."""
        return night.planned if night.planned in night.recorded else night.recorded[0]

    def _confirm_blocked(self, night: planning.OverviewNight, locked: set[tuple[int, int, int]]) -> bool:
        """Bestätigen ändert die Planung in einem gesperrten (freigegebenen) Monat."""
        change = planning.PlanChange(night.day, night.planned, self._confirm_target(night))
        return bool(planning.find_locked_changes([change], locked))

    def compare_employment_month(self, employment_id: int, year: int, month: int) -> EmploymentNightsView:
        """Nachtwachen einer Anstellung: geplant, erfasst, Abweichungen; für die Freigabe des Monats (Verwaltung)."""
        self.context.require_administration()
        start, end = self._month(year, month)
        assistants = self._planning.list_night_shift_assistants()
        overview, locations, names = self._overview(start, end)
        ids = {employment_id} | {n.planned for n in overview if n.planned is not None}
        approved = self._locked_months(ids, year, month, alignment=True)
        nights = []
        for n in overview:
            planned, recorded = n.planned == employment_id, employment_id in n.recorded
            if not (planned or recorded):
                continue
            other = names[n.planned][0] if n.planned is not None and not planned else ""
            if planned and recorded:
                status = "geplant und erfasst"
            elif recorded:
                status = f"erfasst, geplant war {other}" if other else "erfasst, nicht geplant"
            else:
                status = planning.PLANNED_NOT_RECORDED if n.deviations else "geplant"
                if n.deviations and n.day in self._dismissed:
                    status += " (Vorschlag verworfen)"
            nights.append(NightComparison(
                n.day, locations[n.location], planned, recorded, other, status, n.hint, n.away_confirmed,
                recorded and n.can_confirm_away and not self._confirm_blocked(n, approved),
                planned and bool(n.deviations), self._remarks.get(n.day, "") if planned else ""))
        to_adopt = self._nights_to_adopt(overview, assistants, approved, employment_id)
        return EmploymentNightsView(nights, len(to_adopt))

    # --- Schulferien (PLA-05) -----------------------------------------------------------------------------

    def _holidays(self, start: date, end: date) -> dict[date, str]:
        holidays = [school_holidays.Holiday(h.name, h.first_day, h.last_day)
                    for h in self._planning.list_school_holidays(start, end)]
        return school_holidays.mark_holidays(holidays, start, end)

    def show_holiday_calendar(self) -> HolidayCalendarView:
        """Kalenderadresse, letzter Abruf und Ferien ab Beginn des laufenden Schuljahres (nur die Verwaltung)."""
        self.context.require_administration()
        start, _ = planning.get_school_year_bounds(self.get_current_school_year())
        holidays = sorted(self._planning.list_school_holidays(start, date(start.year + 3, 1, 1)),
                          key=lambda h: h.first_day)
        return HolidayCalendarView(self._planning.get_holiday_calendar(), holidays)

    def save_holiday_calendar(self, url: str) -> bool | None:
        """Adresse des Ferienkalenders hinterlegen (leer = entfernen) und gleich laden (PLA-05).

        Liefert das Ergebnis des Abrufs (None = kein Kalender)."""
        self.context.require_administration()
        try:
            url = school_holidays.normalize_calendar_url(url)
        except ValueError as e:
            raise InvalidInput({"url": [str(e)]})
        self._planning.save_holiday_calendar_url(url)
        return self.refresh_holidays() if url else None

    def refresh_holidays(self, *, if_due: bool = False) -> bool | None:
        """Ferien neu laden (Knopf, `manage.py ferien_laden`; mit ``if_due`` nur, wenn der letzte Abruf 24 Stunden
        zurückliegt). Ein Fehler wird gespeichert und lässt die bisherigen Ferien stehen.

        Liefert True (geladen), False (Fehler) oder None (kein Kalender bzw. nicht fällig)."""
        self.context.require_administration()
        calendar = self._planning.get_holiday_calendar()
        now = clock.now()
        if calendar is None or not calendar.url or (if_due and not school_holidays.is_refresh_due(calendar.checked_at,
                                                                                                    now)):
            return None
        try:
            holidays = school_holidays.parse_calendar(holiday_calendar.fetch_calendar(calendar.url))
        except (ValueError, RuleViolation) as e:  # kein Kalender bzw. Abruf fehlgeschlagen
            self._planning.save_holiday_result(now, error=str(e))
            return False
        self._planning.save_holiday_result(now, holidays=[SchoolHoliday(h.name, h.first_day, h.last_day)
                                                          for h in holidays])
        return True

    def import_holidays(self, text: str) -> int:
        """Ferien aus einem ICS-Text übernehmen, ohne Abruf (z. B. Beispieldaten); liefert die Zahl der Ferien."""
        self.context.require_administration()
        try:
            holidays = school_holidays.parse_calendar(text)
        except ValueError as e:
            raise InvalidInput({None: [str(e)]})
        self._planning.save_holiday_result(clock.now(), holidays=[SchoolHoliday(h.name, h.first_day, h.last_day)
                                                                  for h in holidays])
        return len(holidays)

    @staticmethod
    def get_current_school_year() -> int:
        """Startjahr des laufenden Schuljahres (Juli bis Juni)."""
        return planning.get_school_year(clock.today())

    def show_year(self, start_year: int) -> YearView:
        """PLA-06/07: Jahresübersicht des Schuljahres ab Juli ``start_year`` mit Summen pro Monat und Schuljahr."""
        if not 2000 <= start_year <= 2100:
            raise RuleViolation("Schuljahr 2000 bis 2100.")
        start, end = planning.get_school_year_bounds(start_year)
        overview, locations, names = self._overview(start, end)
        school_year = self._check(lambda: planning.summarize_school_year(start_year, overview))
        holidays = self._holidays(start, end)
        cells: dict[date, YearCell] = {}
        for n in overview:
            if n.recorded:
                shift, planned_only = " ".join(names[e][0] for e in n.recorded), False
            elif n.planned is not None:
                shift, planned_only = names[n.planned][0], True
            else:
                shift, planned_only = "", False
            cells[n.day] = YearCell(n, locations[n.location], shift, planned_only, self._remarks.get(n.day, ""),
                                    holidays.get(n.day, ""))
        months = planning.list_school_year_months(start_year)
        grid = [(day, [cells.get(date(y, m, day)) if day <= calendar.monthrange(y, m)[1] else None
                       for y, m in months]) for day in range(1, 32)]
        by_location, by_assistant = self._breakdown(school_year.total, locations, names)
        return YearView(
            self._master.get_tenant(self.context.tenant_id), start_year, school_year.label,
            [YearMonth(y, m, f"{MONTH_NAMES[m - 1]} {y}", totals) for y, m, totals in school_year.months],
            school_year.total, grid, by_location, by_assistant,
            previous=start_year - 1, next=start_year + 1, today=clock.today(), editable=self.can_plan)

    def create_year_document(self, start_year: int) -> bytes:
        """PLA-11: Jahresübersicht des Schuljahres als PDF (A4 quer) zum Ausdrucken; lesend wie ``show_year``."""
        return render_template_pdf("planung/jahr_pdf.html",
                                   {"ansicht": self.show_year(start_year), "erstellt": clock.today()})

    def plan_month(self, year: int, month: int, nights: dict[date, int | None],
                   remarks: dict[date, str] | None = None, locations: dict[date, int] | None = None) -> int:
        """PLA-03: Nachtwache pro Nacht eines Monats speichern (None = keine), optional mit Bemerkung (PLA-01) und
        Ort (PLA-13, Schlüssel des Orts); alles oder nichts. Liefert die Zahl der geänderten Nächte."""
        self.context.require_administration()
        start, end = self._month(year, month)
        remarks = {day: (remark or "").strip() for day, remark in (remarks or {}).items()}
        locations = locations or {}
        if any(not start <= day < end for day in [*nights, *remarks, *locations]):
            raise InvalidInput({None: ["Nacht ausserhalb des Monats."]})
        assistants = {a.employment_id: a for a in self._planning.list_night_shift_assistants()}
        planned = self._planning.list_planned_nights(start, end)
        old = {p.day: p.employment_id for p in planned}
        error = planning.check_remarks({**old, **nights}, remarks)
        if error:
            raise InvalidInput({None: [error]})
        changes = planning.compare_plans(old, nights)
        remark_changes = planning.find_remark_changes({p.day: (p.employment_id, p.remark) for p in planned},
                                                      nights, remarks)
        changed_days = {c.day for c in changes}
        for c in changes:
            if c.new is not None and (c.new not in assistants or not assistants[c.new].active):
                raise InvalidInput({None: ["Diese Person leistet keine Nachtwachen für diesen Mandanten."]})
        # auch bisher geplante Personen, die inzwischen keine Nachtwachen mehr leisten (PLA-01)
        locked = self._locked_months(set(assistants) | set(old.values()), year, month)
        blocked = planning.find_locked_changes(
            changes + [planning.PlanChange(day, old[day], old[day]) for day in remark_changes], locked)
        if blocked:
            c = blocked[0]
            employment_id = c.new if (c.new, year, month) in locked else c.old
            raise RuleViolation(LOCKED_PLAN_MESSAGE.format(name=self._name(assistants, employment_id)))
        with transaction.atomic():
            if changes:
                self._planning.replace_planned_nights({c.day: c.new for c in changes},
                                                      remarks={d: r for d, r in remarks.items() if d in changed_days})
            if remark_changes:
                self._planning.update_remarks(remark_changes)
            location_changes = self._record_locations(locations)
        return len(changed_days | set(remark_changes) | location_changes)

    def show_quarter_plan(self, year: int, quarter: int) -> QuarterPlanView:
        """PLA-14: Planung eines Quartals; dieselben Nächte, Sperren und Rechte wie die Monatsplanung (PLA-03)."""
        if not 2000 <= year <= 2100 or not 1 <= quarter <= 4:
            raise RuleViolation("Quartal 1 bis 4 der Jahre 2000 bis 2100.")
        months = [self.show_month_plan(year, month) for month in range(3 * quarter - 2, 3 * quarter + 1)]
        locations, options = {}, {}
        for m in months:
            locations.update((loc.id, loc) for loc in m.locations)
            options.update((a.employment_id, a) for a in m.options)
        previous, following = get_adjacent_quarters(year, quarter)
        return QuarterPlanView(
            months[0].tenant, year, quarter, f"Q{quarter} {year}", self.can_plan, months,
            locations=sorted(locations.values(), key=lambda loc: (not loc.default, loc.abbreviation, loc.name)),
            options=sorted(options.values(), key=lambda a: a.abbreviation),
            assistants={k: v for m in months for k, v in m.assistants.items()},
            previous=previous, next=following, today=clock.today())

    def plan_quarter(self, year: int, quarter: int, nights: dict[date, int | None],
                     locations: dict[date, int]) -> int:
        """PLA-14: Nachtwache (None = keine) und Ort pro Nacht eines Quartals in einem Schritt speichern, Monat für
        Monat mit den Regeln von ``plan_month`` (Sperren PLA-01 und PLA-13); alles oder nichts. Bemerkungen bleiben.
        Liefert die Zahl der geänderten Nächte."""
        self.context.require_administration()
        try:
            start, end = get_quarter_bounds(year, quarter)
        except ValueError as e:
            raise RuleViolation(str(e))
        if any(not start <= day < end for day in [*nights, *locations]):
            raise InvalidInput({None: ["Nacht ausserhalb des Quartals."]})
        changes = 0
        with transaction.atomic():
            for month in range(3 * quarter - 2, 3 * quarter + 1):
                changes += self.plan_month(year, month, {d: e for d, e in nights.items() if d.month == month}, None,
                                           {d: loc for d, loc in locations.items() if d.month == month})
        return changes

    def plan_location(self, start: date, end: date, location_id: int) -> int:
        """PLA-13: Ort für die Nächte von ``start`` (erste Nacht) bis ``end`` (Morgen nach der letzten Nacht) setzen,
        auch über Monatsgrenzen und für künftige Nächte; liefert die Zahl der geänderten Nächte."""
        self.context.require_administration()
        if end <= start:
            raise InvalidInput({None: ["«bis» muss nach «von» liegen (Morgen nach der letzten Nacht)."]})
        if (end - start).days > MAX_LOCATION_NIGHTS:
            raise InvalidInput({None: [f"Höchstens {MAX_LOCATION_NIGHTS} Nächte auf einmal."]})
        with transaction.atomic():
            return len(self._record_locations({start + timedelta(days=i): location_id
                                               for i in range((end - start).days)}))

    def _record_locations(self, chosen: dict[date, int]) -> set[date]:
        """PLA-13: Ort pro Nacht als HE-Aufenthalte speichern (HE-04/HE-10: jede Nacht genau ein Ort, zusammenhängende
        Nächte ein Aufenthalt); nur geänderte Nächte zählen. Gesperrt in eingereichten HE-Quartalen (auch für die
        Verwaltung, Entscheid 11.12.2026). Liefert die geänderten Nächte."""
        if not chosen:
            return set()
        locations = {loc.id: loc for loc in self._ha.list_locations()}
        current = self._night_locations(min(chosen), max(chosen) + timedelta(days=1))
        for day, location_id in chosen.items():
            loc = locations.get(location_id)
            if loc is None or not (loc.default or loc.active or current[day].id == location_id):
                raise InvalidInput({None: ["Unbekannter oder nicht mehr aktiver Ort."]})
        changed = {day: location_id for day, location_id in chosen.items() if current[day].id != location_id}
        if not changed:
            return set()
        submitted = self._ha.list_submitted_quarters()
        recording_from = self._ha_recording_from()
        if any(rules.is_before_ha_recording(get_current_quarter(day), recording_from) for day in changed):
            raise RuleViolation(rules.describe_ha_recording_start(recording_from))  # HE-14
        locked = sorted({get_current_quarter(day) for day in changed} & submitted)
        if locked:
            year, quarter = locked[0]
            raise RuleViolation(LOCKED_QUARTER_MESSAGE.format(year=year, quarter=quarter))
        engine_locations = {key: ha_engine.Location(loc.id, loc.name, loc.category) for key, loc in locations.items()}
        default = next(loc for loc in locations.values() if loc.default)

        def is_locked(day: date) -> bool:
            return rules.is_quarter_locked(list_quarters_of(day, day + timedelta(days=1)), submitted)

        first = min(changed).replace(day=1)
        last = self._month(max(changed).year, max(changed).month)[1]
        old = [ha_engine.Stay(s.start, s.end, engine_locations[s.location_id], s.id, s.parents_presence_confirmed,
                              s.remark)
               for s in self._ha.list_stays(first - timedelta(days=1), last + timedelta(days=1))]
        new = ha_engine.plan_nights(old, {day: engine_locations[loc] for day, loc in changed.items()},
                                    engine_locations[default.id], is_locked)
        removed, added = ha_engine.compare_stays(old, new)
        self._ha.replace_stays([s.key for s in removed],
                               [StayData(s.location.key, s.start, s.end, s.remark, s.parents_presence_confirmed)
                                for s in added])
        return set(changed)

