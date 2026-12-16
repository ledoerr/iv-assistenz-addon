"""NFA-07 HelplessnessAllowanceManager: Aufenthalte erfassen (HE-04/05, Monatsmaske HE-10), Quartal
zusammenstellen, Kontrollblatt (HE-06, HE-07, HE-11), einreichen und korrigieren in Versionen (HE-08, HE-12),
Ort nach Muster (HE-13).

Gilt für den Mandanten des Kontexts. Angehörige erfassen Aufenthalte und sehen die Nächte; Beträge, Ansätze
und Versionen bearbeitet nur die Verwaltung (MAN-04). Die Sperre nach dem Einreichen entscheidet die
RulesEngine; sie gilt für alle Rollen, bis die Verwaltung eine Korrektur öffnet (HE-12).
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from engines import helplessness_allowance as engine
from engines import rules, school_holidays
from resource_access.helplessness_allowance import (HelplessnessAllowanceAccess, HelplessnessAllowanceRate,
                                                    Location, QuarterStatus, QuarterVersion, Stay, StayData,
                                                    find_stay_tenant)
from resource_access.master_data import MasterDataAccess, Tenant
from resource_access.planning import PlanningAccess
from utilities import clock
from utilities.errors import InvalidInput, RuleViolation
from utilities.pdf_renderer import render_template_pdf
from utilities.periods import (MONTH_NAMES, get_adjacent_months, get_adjacent_quarters, get_current_quarter,
                               get_month_bounds, get_quarter_bounds, list_quarters_of)
from utilities.security import Context

#: Quartale in der Übersicht der Verwaltung (zwei Jahre)
QUARTERS_IN_OVERVIEW = 8
LOCKED_MESSAGE = "Ein betroffenes Quartal ist bereits eingereicht; bitte die Verwaltung fragen."
#: HE-12: Meldung an die Verwaltung
LOCKED_MESSAGE_ADMINISTRATION = ("Ein betroffenes Quartal ist bereits eingereicht; zuerst auf der HE-Seite des "
                                 "Quartals eine Korrektur öffnen.")


@dataclass(frozen=True)
class StayInput:
    location_id: int
    start: date  # erste Nacht
    end: date  # Morgen nach der letzten Nacht (exklusiv)
    remark: str = ""
    #: Spital: Anwesenheit der Eltern notwendig, Bestätigung liegt vor (HE-04, HE-07)
    parents_presence_confirmed: bool = False


@dataclass(frozen=True)
class PatternInput:
    """HE-13: Ort nach Muster für die Nächte von ``start`` (erste Nacht) bis ``end`` (Morgen nach der letzten)."""

    start: date
    end: date
    #: Wochentag des Abends (0 = Montag); Nacht Mittwoch auf Donnerstag = 2
    weekdays: frozenset[int]
    location_id: int
    skip_holidays: bool = True
    overwrite: bool = False


@dataclass(frozen=True)
class PatternResult:
    """HE-13: Vorschau bzw. Ergebnis; jede Nacht des Musters steht in genau einer Liste."""

    location: Location
    changed: list[date]
    unchanged: list[date]
    locked: list[date]
    holiday: list[date]
    occupied: list[date]
    #: Ferienkalender hinterlegt (PLA-05); ohne Kalender kann die App keine Ferien auslassen
    has_holidays: bool


@dataclass(frozen=True)
class SubmissionInput:
    """HE-12: Einreichen; ohne Betrag gilt das Total der App."""

    submitted_on: date
    amount_submitted: Decimal | None = None


@dataclass(frozen=True)
class ReceiptInput:
    """HE-08: erhaltener Betrag einer Version."""

    amount_received: Decimal | None = None
    remark: str = ""


@dataclass(frozen=True)
class QuarterDocument:
    content: bytes
    file_name: str


@dataclass(frozen=True)
class QuarterView:
    tenant: Tenant
    year: int
    quarter: int
    status: QuarterStatus
    administration: bool
    locked: bool
    stays: list[Stay]
    #: Nächte pro Ort (Name, Nächte); für alle Rollen
    nights_by_location: list[tuple[str, int]] | None
    nights: int | None
    #: Nächte pro Spalte des Kontrollblatts (Spalte, Kategorie, Nächte); für alle Rollen
    nights_by_column: list[tuple[str, str, int]] | None
    #: Berechnung mit Beträgen, nur für die Verwaltung
    result: engine.Quarter | None
    error: str | None
    #: None = vorheriges Quartal liegt vor «HE-Erfassung ab» (HE-14) und wird nicht angeboten
    previous: tuple[int, int] | None
    next: tuple[int, int]
    #: gültiger HE-Ansatz für die letzte Nacht des Quartals, nur für die Verwaltung
    rate: HelplessnessAllowanceRate | None = None
    #: erster Tag des Quartals und Vorschlag für die erste Nacht einer neuen Abwesenheit
    start: date | None = None
    suggested_start: date | None = None
    #: HE-12: Versionen, neueste zuerst; nur für die Verwaltung
    versions: list[QuarterVersion] = field(default_factory=list)
    #: HE-14: Meldung, wenn das Quartal vor «HE-Erfassung ab» liegt (gesperrt, nicht einreichbar)
    before_recording: str = ""


@dataclass(frozen=True)
class QuarterSummary:
    year: int
    quarter: int
    result: engine.Quarter | None
    error: str | None
    status: QuarterStatus


@dataclass(frozen=True)
class MonthNight:
    day: date
    location_id: int
    #: Spitalnacht ohne Bestätigung (wird nicht vergütet)
    unconfirmed: bool = False


@dataclass(frozen=True)
class MonthView:
    """HE-10: Monatsmaske, eine Zeile pro Nacht."""

    tenant: Tenant
    year: int
    month: int
    label: str
    locked: bool
    nights: list[MonthNight]
    #: wählbare Orte, Standardort zuerst
    locations: list[Location]
    #: None = vorheriger Monat liegt vor «HE-Erfassung ab» (HE-14)
    previous: tuple[int, int] | None
    next: tuple[int, int]
    quarter: tuple[int, int]
    #: Spitalaufenthalte im Monat ohne Bestätigung
    unconfirmed_stays: list[Stay] = field(default_factory=list)
    #: HE-14: Meldung, wenn der Monat vor «HE-Erfassung ab» liegt
    before_recording: str = ""


@dataclass(frozen=True)
class ControlSheetView:
    """HE-11: Kontrollblatt eines Quartals (ohne Beträge)."""

    tenant: Tenant
    year: int
    quarter: int
    months: list[tuple[str, engine.ControlSheetMonth]]
    columns: list[str]
    nights_by_column: list[tuple[str, str, int]]
    legend: list[tuple[str, str, str]]


@dataclass(frozen=True)
class OverviewView:
    tenant: Tenant
    quarters: list[QuarterSummary] = field(default_factory=list)
    locations: list[Location] = field(default_factory=list)
    rates: list[HelplessnessAllowanceRate] = field(default_factory=list)


def _location(loc: Location) -> engine.Location:
    return engine.Location(loc.id, loc.name, loc.category)


def _rate(r: HelplessnessAllowanceRate) -> engine.Rate:
    return engine.Rate(r.valid_from, r.ha_per_night, r.ics_per_night, r.degree, r.intensive_care,
                       r.institution_per_night, r.degree_label, r.intensive_care_label)


def _stay(s: Stay, locations: dict[int, engine.Location]) -> engine.Stay:
    return engine.Stay(s.start, s.end, locations[s.location_id], s.id, s.parents_presence_confirmed, s.remark)


class HelplessnessAllowanceManager:
    def __init__(self, context: Context):
        self.context = context
        self._ha = HelplessnessAllowanceAccess(context)
        self._master = MasterDataAccess(context)
        self._planning = PlanningAccess(context)

    # --- Ohne Mandant (Einstieg der Angehörigen) ----------------------------------------------------

    @staticmethod
    def list_tenants(context: Context) -> list[Tenant]:
        """HE-05, MAN-07: aktive Mandanten, deren Aufenthalte der Benutzer erfassen darf."""
        return MasterDataAccess(context).list_tenants(active_only=True)

    @staticmethod
    def find_stay_tenant(context: Context, stay_id: int) -> int:
        """Mandant eines Aufenthalts (fremd → `NotFound`)."""
        return find_stay_tenant(context, stay_id)

    def get_tenant(self) -> Tenant:
        return self._master.get_tenant(self.context.tenant_id)

    @property
    def _administration(self) -> bool:
        return self.context.can_administer(self.context.tenant_id)

    # --- Ansichten ------------------------------------------------------------------------------

    def compile_quarter(self, year: int, quarter: int) -> engine.Quarter:
        """HE-06/07: Zusammenstellung für das Formular 318.632.2; fehlende Ansätze → RuleViolation."""
        _check_quarter(quarter)
        tenant = self._master.get_tenant(self.context.tenant_id)
        start, end = get_quarter_bounds(year, quarter)
        basis = self._ha.load_calculation_basis(start, end)
        locations = {loc.id: _location(loc) for loc in basis.locations}
        default = next(loc for loc in basis.locations if loc.default)
        stays = [_stay(s, locations) for s in basis.stays]
        try:
            return engine.calculate_quarter(year, quarter, stays, locations[default.id],
                                            [_rate(r) for r in basis.rates],
                                            start=tenant.helplessness_allowance_from,
                                            end=tenant.helplessness_allowance_until)
        except ValueError as e:
            raise RuleViolation(str(e))

    def show_quarter(self, year: int, quarter: int) -> QuarterView:
        _check_quarter(quarter)
        tenant = self._master.get_tenant(self.context.tenant_id)
        status = self._ha.get_quarter_status(year, quarter)
        administration = self._administration
        start, end = get_quarter_bounds(year, quarter)
        try:
            result, error = self.compile_quarter(year, quarter), None
        except RuleViolation as e:
            result, error = None, str(e)
        by_location = None if result is None else [(loc.name, n) for loc, n in result.count_nights_by_location()]
        rate = None
        if administration:
            last_night = (result.end if result else end) - timedelta(days=1)
            rate = next((r for r in reversed(self._ha.list_rates()) if r.valid_from <= last_night), None)
        today = clock.today()
        previous, following = get_adjacent_quarters(year, quarter)
        recording_from = self._recording_from
        return QuarterView(
            tenant, year, quarter, status, administration,
            locked=rules.is_quarter_locked([(year, quarter)], [(year, quarter)] if status.submitted else [],
                                           recording_from),
            before_recording=self._describe_before_recording([(year, quarter)]),
            stays=sorted(self._ha.list_stays(start, end), key=lambda s: s.start),
            nights_by_location=by_location, nights=None if result is None else result.nights,
            nights_by_column=None if result is None else result.count_nights_by_column(),
            result=result if administration else None, error=error, previous=None if rules.is_before_ha_recording(previous, recording_from) else previous,
            next=following, rate=rate, start=start, suggested_start=today if get_current_quarter(today) == (year, quarter) else start,
            versions=self._ha.list_quarter_versions(year, quarter) if administration else [])

    def show_overview(self) -> OverviewView:
        """MAN-13: Quartale der letzten zwei Jahre mit Nächten, Kontrollbetrag und Status (nur Verwaltung)."""
        self.context.require_administration()
        tenant = self._master.get_tenant(self.context.tenant_id)
        year, quarter = get_current_quarter(clock.today())
        quarters, ha_from = [], tenant.helplessness_allowance_from
        for _ in range(QUARTERS_IN_OVERVIEW):
            if (ha_from and get_quarter_bounds(year, quarter)[1] <= ha_from
                    or rules.is_before_ha_recording((year, quarter), self._recording_from)):
                break
            try:
                result, error = self.compile_quarter(year, quarter), None
            except RuleViolation as e:
                result, error = None, str(e)
            quarters.append(QuarterSummary(year, quarter, result, error, self._ha.get_quarter_status(year, quarter)))
            year, quarter = get_adjacent_quarters(year, quarter)[0]
        locations = [loc for loc in self._ha.list_locations() if not loc.default]
        locations.sort(key=lambda loc: (not loc.active, loc.name))
        return OverviewView(tenant, quarters, locations, self._ha.list_rates())

    def show_control_sheet(self, year: int, quarter: int) -> ControlSheetView:
        """HE-11: Kontrollblatt (pro Tag die Spalte 1a, 1b, –, 1c, 1/4d); nur für die Verwaltung."""
        self.context.require_administration()
        result = self.compile_quarter(year, quarter)
        months = [(f"{MONTH_NAMES[m.month - 1]} {m.year}", m) for m in engine.build_control_sheet(result)]
        legend = [(engine.CONTROL_SHEET_COLUMNS[c], *engine.CONTROL_SHEET_LEGEND[c]) for c in engine.CONTROL_SHEET_COLUMNS]
        return ControlSheetView(self._master.get_tenant(self.context.tenant_id), year, quarter, months,
                                list(engine.CONTROL_SHEET_COLUMNS.values()), result.count_nights_by_column(), legend)

    def render_control_sheet(self, year: int, quarter: int) -> bytes:
        """HE-11: Kontrollblatt als PDF zum Beilegen; ist das Quartal eingereicht, das archivierte (HE-12)."""
        self.context.require_administration()
        _check_quarter(quarter)
        current = next((v for v in self._ha.list_quarter_versions(year, quarter)
                        if v.reopened_at is None and v.has_document), None)
        if current is not None:
            return self._ha.open_quarter_document(current.id)
        return self._render_control_sheet(self.show_control_sheet(year, quarter))

    @staticmethod
    def _render_control_sheet(sheet: ControlSheetView, version: int | None = None,
                              submitted_on: date | None = None) -> bytes:
        return render_template_pdf("abrechnung/he_kontrollblatt.html",
                                   {"sheet": sheet, "version": version, "submitted_on": submitted_on})

    # --- Monatsmaske (HE-10) -----------------------------------------------------------------------

    def _month(self, year: int, month: int) -> tuple[date, date]:
        if not 1 <= month <= 12:
            raise RuleViolation("Monat 1 bis 12.")
        first, last = get_month_bounds(year, month)
        return first, last + timedelta(days=1)

    def show_month(self, year: int, month: int) -> MonthView:
        start, end = self._month(year, month)
        locations = self._ha.list_locations()
        engine_locations = {loc.id: _location(loc) for loc in locations}
        default = next(loc for loc in locations if loc.default)
        stays = self._ha.list_stays(start, end)
        try:
            nights = engine.assign_nights(start, end, [_stay(s, engine_locations) for s in stays],
                                          engine_locations[default.id])
        except ValueError as e:
            raise RuleViolation(str(e))
        used = {n.location.key for n in nights}
        previous, following = get_adjacent_months(year, month)
        before_previous = rules.is_before_ha_recording(get_current_quarter(previous), self._recording_from)
        return MonthView(
            self._master.get_tenant(self.context.tenant_id), year, month, f"{MONTH_NAMES[month - 1]} {year}",
            locked=self._locked(start, end),
            nights=[MonthNight(n.day, n.location.key,
                               n.location.category == engine.HOSPITAL and n.category == engine.NO_ALLOWANCE)
                    for n in nights],
            locations=[loc for loc in locations if loc.default or loc.active or loc.id in used],
            previous=None if before_previous else (previous.year, previous.month),
            next=(following.year, following.month), quarter=get_current_quarter(start),
            before_recording=self._describe_before_recording([get_current_quarter(start)]),
            unconfirmed_stays=sorted((s for s in stays if s.location_category == engine.HOSPITAL
                                      and not s.parents_presence_confirmed), key=lambda s: s.start))

    def record_month(self, year: int, month: int, nights: dict[date, int]) -> int:
        """HE-10: Ort pro Nacht für einen ganzen Monat speichern; ergibt Aufenthalte nach HE-04.

        Nächte ohne Angabe gelten als zu Hause. Liefert die Zahl der geänderten Aufenthalte."""
        start, end = self._month(year, month)
        if self._locked(start, end):
            raise RuleViolation(self.describe_lock(start, end))
        locations = {loc.id: _location(loc) for loc in self._ha.list_locations()}
        default = next(loc for loc in self._ha.list_locations() if loc.default)
        unknown = {d for d, loc in nights.items() if loc not in locations or not start <= d < end}
        if unknown:
            raise InvalidInput({None: ["Unbekannter Ort oder Tag ausserhalb des Monats."]})
        old = [_stay(s, locations) for s in self._ha.list_stays(start, end)]
        day_before, day_after = start - timedelta(days=1), end
        new = engine.plan_month(old, start, end, {d: locations[loc] for d, loc in nights.items()},
                                locations[default.id],
                                join_before=not self._locked(day_before, start),
                                join_after=not self._locked(day_after, day_after + timedelta(days=1)))
        removed, added = engine.compare_stays(old, new)
        delete_ids = [s.key for s in removed]
        create = [StayData(s.location.key, s.start, s.end, s.remark, s.parents_presence_confirmed) for s in added]
        if delete_ids or create:
            self._ha.replace_stays(delete_ids, create)
        return len(create) + len(delete_ids)

    def get_stay(self, stay_id: int) -> Stay:
        return self._ha.get_stay(stay_id)

    def is_stay_locked(self, stay: Stay) -> bool:
        return self._locked(stay.start, stay.end)

    def list_locations(self, include_id: int | None = None) -> list[Location]:
        """Wählbare Orte für eine Abwesenheit: aktive Orte des Mandanten, beim Ändern auch der bisherige."""
        return [loc for loc in self._ha.list_locations()
                if not loc.default and (loc.active or loc.id == include_id)]

    # --- Aufenthalte ------------------------------------------------------------------------------

    def record_stay(self, data: StayInput) -> int:
        if self._locked(data.start, data.end):
            raise RuleViolation(self.describe_lock(data.start, data.end))
        return self._ha.record_stay(_stay_data(data))

    def update_stay(self, stay_id: int, data: StayInput) -> None:
        old = self._ha.get_stay(stay_id)
        for start, end in ((old.start, old.end), (data.start, data.end)):
            if self._locked(start, end):
                raise RuleViolation(self.describe_lock(start, end))
        self._ha.update_stay(stay_id, _stay_data(data))

    def delete_stay(self, stay_id: int) -> None:
        old = self._ha.get_stay(stay_id)
        if self._locked(old.start, old.end):
            raise RuleViolation(self.describe_lock(old.start, old.end))
        self._ha.delete_stay(stay_id)

    # --- Ort nach Muster (HE-13) -------------------------------------------------------------------

    def preview_pattern(self, data: PatternInput) -> PatternResult:
        """HE-13: welche Nächte das Muster ändert und welche es auslässt, ohne zu speichern."""
        return self._pattern(data)[0]

    def apply_pattern(self, data: PatternInput) -> PatternResult:
        """HE-13: Muster in einem Schritt als Aufenthalte speichern (HE-04: zusammenhängende Nächte am gleichen Ort
        ein Aufenthalt). Nächte in eingereichten Quartalen bleiben unverändert (HE-08/HE-12)."""
        result, plan, basis = self._pattern(data)
        if plan.changes:
            locations, default, submitted = basis
            first = min(plan.changes).replace(day=1)
            last = self._month(max(plan.changes).year, max(plan.changes).month)[1]
            old = [_stay(s, locations) for s in self._ha.list_stays(first - timedelta(days=1), last + timedelta(days=1))]
            new = engine.plan_nights(old, plan.changes, default,
                                     lambda day: rules.is_quarter_locked([get_current_quarter(day)], submitted,
                                                                         self._recording_from))
            removed, added = engine.compare_stays(old, new)
            self._ha.replace_stays([s.key for s in removed],
                                   [StayData(s.location.key, s.start, s.end, s.remark, s.parents_presence_confirmed)
                                    for s in added])
        return result

    def _pattern(self, data: PatternInput):
        if data.end <= data.start:
            raise InvalidInput({"end": ["«bis» muss nach «von» liegen (Morgen nach der letzten Nacht)."]})
        if (data.end - data.start).days > engine.MAX_PATTERN_NIGHTS:
            raise InvalidInput({"end": [f"Höchstens {engine.MAX_PATTERN_NIGHTS} Nächte auf einmal."]})
        if not data.weekdays or not set(data.weekdays) <= set(range(7)):
            raise InvalidInput({"weekdays": ["Bitte mindestens eine Nacht der Woche wählen."]})
        chosen = next((loc for loc in self.list_locations() if loc.id == data.location_id), None)
        if chosen is None:
            raise InvalidInput({"location_id": ["Unbekannter oder nicht mehr aktiver Ort."]})
        all_locations = self._ha.list_locations()
        locations = {loc.id: _location(loc) for loc in all_locations}
        default = locations[next(loc.id for loc in all_locations if loc.default)]
        try:
            current = {n.day: n.location for n in engine.assign_nights(
                data.start, data.end, [_stay(s, locations) for s in self._ha.list_stays(data.start, data.end)],
                default)}
        except ValueError as e:
            raise RuleViolation(str(e))
        submitted = self._ha.list_submitted_quarters()
        locked = {day for day in current
                  if rules.is_quarter_locked([get_current_quarter(day)], submitted, self._recording_from)}
        stored = self._planning.list_school_holidays(data.start, data.end + timedelta(days=1))
        holidays = school_holidays.mark_holidays(
            [school_holidays.Holiday(h.name, h.first_day, h.last_day) for h in stored],
            data.start, data.end + timedelta(days=1)) if data.skip_holidays else {}
        plan = engine.plan_pattern(data.start, data.end, data.weekdays, locations[chosen.id], current, default,
                                   holidays=holidays, locked=locked, overwrite=data.overwrite)
        result = PatternResult(chosen, sorted(plan.changes), plan.unchanged, plan.locked, plan.holiday,
                               plan.occupied, has_holidays=bool(stored) or self._planning.get_holiday_calendar() is not None)
        return result, plan, (locations, default, submitted)

    # --- Einreichen und Korrektur (Verwaltung, HE-08, HE-12) -----------------------------------------

    def submit_quarter(self, year: int, quarter: int, data: SubmissionInput) -> QuarterVersion:
        """HE-12: Quartal einreichen = neue Version mit Snapshot und Kontrollblatt; danach gesperrt für alle."""
        _check_quarter(quarter)
        self.context.require_administration()
        before = self._describe_before_recording([(year, quarter)])
        if before:
            raise RuleViolation(before)
        if data.submitted_on > clock.today():
            raise InvalidInput({"submitted_on": ["Das Datum liegt in der Zukunft."]})
        if data.amount_submitted is not None and data.amount_submitted < 0:
            raise InvalidInput({"amount_submitted": ["Der Betrag darf nicht negativ sein."]})
        result = self.compile_quarter(year, quarter)
        tenant = self._master.get_tenant(self.context.tenant_id)
        version = self._ha.get_quarter_status(year, quarter).version + 1
        snapshot = engine.build_snapshot(result) | {
            "beneficiary": {"last_name": tenant.last_name, "first_name": tenant.first_name,
                            "legal_representative": tenant.legal_representative, "iban": tenant.iban,
                            "decision_number": tenant.decision_number},
            "version": version, "submitted_on": data.submitted_on.isoformat()}
        amount = result.total if data.amount_submitted is None else data.amount_submitted
        pdf = self._render_control_sheet(self.show_control_sheet(year, quarter), version, data.submitted_on)
        return self._ha.store_quarter_version(year, quarter, data.submitted_on, amount, snapshot,
                                              (f"kontrollblatt-he-{year}-q{quarter}-v{version}.pdf", pdf))

    def reopen_quarter(self, year: int, quarter: int, reason: str) -> QuarterVersion:
        """HE-12: eingereichtes Quartal zur Korrektur öffnen (z. B. Rückweisung durch die IV); die Version
        bleibt im Archiv, erneutes Einreichen gibt die nächste Version."""
        _check_quarter(quarter)
        self.context.require_administration()
        reason = reason.strip()
        if not reason:
            raise InvalidInput({"reason": ["Bitte den Grund der Korrektur angeben."]})
        return self._ha.reopen_quarter(year, quarter, reason)

    def record_amount_received(self, version_id: int, data: ReceiptInput) -> None:
        """HE-08: erhaltenen Betrag einer Version nachtragen."""
        self.context.require_administration()
        if data.amount_received is not None and data.amount_received < 0:
            raise InvalidInput({"amount_received": ["Der Betrag darf nicht negativ sein."]})
        self._ha.save_amount_received(version_id, data.amount_received, data.remark)

    def show_quarter_version(self, version_id: int) -> tuple[QuarterVersion, dict]:
        """HE-12: archivierte Version mit Snapshot (nur Verwaltung)."""
        return self._ha.get_quarter_version(version_id)

    def open_quarter_document(self, version_id: int) -> QuarterDocument:
        """HE-12: archiviertes Kontrollblatt einer Version, mit Versionsnummer im Dateinamen."""
        version, _ = self._ha.get_quarter_version(version_id)
        return QuarterDocument(self._ha.open_quarter_document(version_id),
                               f"kontrollblatt-he-{version.year}-q{version.quarter}-v{version.version}.pdf")

    # --- Regeln ----------------------------------------------------------------------------------

    @property
    def locked_message(self) -> str:
        return LOCKED_MESSAGE_ADMINISTRATION if self._administration else LOCKED_MESSAGE

    def describe_lock(self, start: date, end: date) -> str:
        """Meldung zu einem gesperrten Zeitraum: vor «HE-Erfassung ab» (HE-14) oder eingereicht (HE-08/HE-12)."""
        return (self._describe_before_recording(list_quarters_of(start, end)) if end > start else "") \
            or self.locked_message

    @property
    def _recording_from(self) -> tuple[int, int] | None:
        """HE-14: erstes Quartal in der App (Jahr, Quartal), None = keine Einschränkung."""
        if not hasattr(self, "_recording_quarter"):
            first = self._master.get_tenant(self.context.tenant_id).helplessness_allowance_recording_from
            self._recording_quarter = get_current_quarter(first) if first else None
        return self._recording_quarter

    def _describe_before_recording(self, quarters) -> str:
        recording_from = self._recording_from
        if any(rules.is_before_ha_recording(q, recording_from) for q in quarters):
            return rules.describe_ha_recording_start(recording_from)
        return ""

    def _locked(self, start: date, end: date) -> bool:
        if end <= start:
            return False  # ungültiger Zeitraum; meldet die Prüfung beim Speichern
        return rules.is_quarter_locked(list_quarters_of(start, end), self._ha.list_submitted_quarters(),
                                       self._recording_from)


def _check_quarter(quarter: int) -> None:
    if not 1 <= quarter <= 4:
        raise RuleViolation("Quartal 1 bis 4.")


def _stay_data(data: StayInput) -> StayData:
    return StayData(data.location_id, data.start, data.end, data.remark, data.parents_presence_confirmed)
