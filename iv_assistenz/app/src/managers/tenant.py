"""NFA-07 TenantManager: Stammdaten eines Mandanten pflegen (MAN-16), Personen anstellen und zuordnen (MAN-08),
Mandanten anlegen (MAN-15), Pendenzen fürs Cockpit (MAN-12), Datenexport (AUS-05) und Stand der Sicherung
im Systembereich (SEC-04).

Gilt für den Mandanten des Kontexts; nur dessen Verwaltung bzw. der Systemadministrator. Die Rechte- und
Sperrregeln kommen aus der RulesEngine, die Pendenzen aus der PendingTasksEngine.
"""

from dataclasses import dataclass, field
from datetime import date, datetime

from django.db import transaction

from engines import pending_tasks, planning, rules
from engines.pending_tasks import PendingTask
from resource_access import account
from resource_access.backup import BackupAccess, BackupRun
from resource_access.export import ExportAccess
from resource_access.helplessness_allowance import HelplessnessAllowanceAccess
from resource_access.master_data import (DELETABLE_KINDS, KIND_ASSISTANT, AssignmentRecord, AssistantEntry,
                                         DisabilityInsuranceRates, Employment, EmploymentOverview, MasterDataAccess,
                                         PersonOption, RecordValues, RelativeEntry, Tenant, TenantName,
                                         TenantSettings)
from resource_access.shift import MonthSummary, ShiftAccess
from utilities import clock
from utilities.data_export import write_export_zip
from utilities.errors import InvalidInput, NotFound, RuleViolation
from utilities.periods import get_current_quarter, list_recent_months
from utilities.security import Context

#: MAN-16: Felder, die nur der Systemadministrator ändert
SYSTEM_ONLY_FIELDS = {"insured_person": ("active",), "assistant": ("active",)}
#: PLA-08: Datenarten mit Kürzel
ABBREVIATED_KINDS = ("insured_person", "location", "employment")


@dataclass(frozen=True)
class TenantInput:
    first_name: str
    last_name: str


@dataclass(frozen=True)
class AssistantInput:
    first_name: str
    last_name: str
    email: str
    street: str = ""
    postcode_city: str = ""
    ahv_number: str = ""
    iban: str = ""
    canton: str = "Zürich"
    settlement_procedure: str = "Ordentliches"
    night_shifts: bool = False
    date_of_birth: date | None = None


@dataclass(frozen=True)
class RelativeInput:
    first_name: str
    last_name: str
    email: str


@dataclass(frozen=True)
class AssignmentInput:
    relationship: str = "parent"
    administration: bool = False


@dataclass(frozen=True)
class Download:
    """AUS-05: Datei zum Herunterladen."""

    content: bytes
    file_name: str
    content_type: str


@dataclass(frozen=True)
class MonthCell:
    """Ein Monat einer Anstellung in einer Übersicht; `summary` None = noch nichts erfasst."""

    employment: Employment
    year: int
    month: int
    summary: MonthSummary | None

    @property
    def label(self) -> str:
        return _format_month_label(self.year, self.month)


@dataclass(frozen=True)
class MonthRow:
    label: str
    year: int
    month: int
    cells: tuple[MonthCell, ...]


@dataclass(frozen=True)
class DashboardView:
    pending_tasks: list[PendingTask] = field(default_factory=list)
    urgent: int = 0
    helplessness_allowance_active: bool = False
    #: laufender Monat pro aktiver Anstellung
    current_month: tuple[MonthCell, ...] = ()
    today: date | None = None
    current_quarter: tuple[int, int] = (0, 0)


@dataclass(frozen=True)
class AssistanceView:
    employments: tuple[Employment, ...]  # alle, aktive zuerst
    active: tuple[Employment, ...]
    rows: tuple[MonthRow, ...]  # letzte Monate × aktive Anstellungen
    can_employ: bool


@dataclass(frozen=True)
class EmploymentView:
    overview: EmploymentOverview
    months: tuple[MonthCell, ...]
    today: date


@dataclass(frozen=True)
class RelativesView:
    assignments: tuple[AssignmentRecord, ...]
    can_assign: bool


@dataclass(frozen=True)
class SystemTenant:
    """SEC-07: Mandant im Systembereich; Pendenzen nur während einer Freischaltung."""

    tenant: TenantName
    elevation: account.Elevation | None = None
    urgent_tasks: int = 0


#: SEC-04: Schritt, in dem eine Sicherung scheiterte (Werte aus backup-status.json)
BACKUP_STAGE_LABELS = {"backup": "Sicherung und Wiederherstellungstest", "upload": "Kopie nach Proton Drive",
                       "cleanup": "Aufräumen in Proton Drive"}


@dataclass(frozen=True)
class BackupView:
    """SEC-04: Zeitplan und letzter Lauf der Sicherung (System › Übersicht)."""

    backup_time: str  # leer = kein Zeitplan (App läuft nicht als Add-on)
    next_run: datetime | None
    due_now: bool  # Termin erreicht, startet innerhalb einer Minute
    run: BackupRun | None
    interrupted: bool  # «läuft» ohne Abschluss seit Stunden
    failed_stage: str  # Beschriftung des Schritts beim Fehler
    offsite_folder: str
    local_count: int
    local_newest: datetime | None
    requested_at: datetime | None = None  # von Hand angefordert, noch nicht begonnen
    can_request: bool = False  # Knopf «Jetzt sichern»


@dataclass(frozen=True)
class SystemView:
    tenants: tuple[SystemTenant, ...]
    assistants: tuple[AssistantEntry, ...]
    di_rates: DisabilityInsuranceRates | None
    relatives: tuple[RelativeEntry, ...] = ()
    elevated_tenant_ids: frozenset[int] = frozenset()
    backup: BackupView | None = None


def _format_month_label(year: int, month: int) -> str:
    return MonthSummary(0, year, month, "", 0, 0).label


class TenantManager:
    def __init__(self, context: Context):
        self.context = context
        self._master = MasterDataAccess(context)

    # --- Cockpit (MAN-12) -----------------------------------------------------------------------

    def get_tenant(self) -> Tenant:
        self.context.require_administration()
        return self._master.get_tenant(self.context.tenant_id)

    def show_dashboard(self) -> DashboardView:
        self.context.require_administration()
        today = clock.today()
        state = self._state(today)
        tasks = pending_tasks.list_pending_tasks(state, today)
        active = self._master.list_employments(self.context.tenant_id, active_only=True)
        return DashboardView(tasks, pending_tasks.count_urgent(tasks),
                             pending_tasks.is_helplessness_allowance_active(state),
                             self._cells(active, [(today.year, today.month)]), today, get_current_quarter(today))

    def _cells(self, employments, months) -> tuple[MonthCell, ...]:
        summaries = ShiftAccess(self.context).list_month_summaries([a.id for a in employments], months)
        return tuple(MonthCell(a, y, m, summaries.get((a.id, y, m))) for y, m in months for a in employments)

    # --- Übersichten (MAN-11, MAN-13, MAN-15) -------------------------------------------------------

    def show_tenant_selection(self) -> list[tuple[Tenant, int]]:
        """MAN-11: aktive verwaltete Mandanten mit der Zahl dringender Pendenzen."""
        return [(m, TenantManager(self.context.for_tenant(m.id)).count_urgent_tasks())
                for m in self._master.list_administered_tenants(active_only=True)]

    def list_administered_tenants(self) -> list[Tenant]:
        """MAN-11: Mandantenwechsler (aktive verwaltete Mandanten)."""
        return self._master.list_administered_tenants(active_only=True)

    def show_assistance(self) -> AssistanceView:
        self.context.require_administration()
        employments = sorted(self._master.list_employments(self.context.tenant_id), key=lambda a: not a.active)
        active = [a for a in employments if a.active and a.assistant_active]
        months = list_recent_months(clock.today())
        cells = self._cells(active, months)
        rows = tuple(MonthRow(_format_month_label(y, m), y, m, tuple(c for c in cells if (c.year, c.month) == (y, m)))
                     for y, m in months)
        return AssistanceView(tuple(employments), tuple(active), rows, bool(self.list_employable_assistants()))

    def show_employment(self, employment_id: int) -> EmploymentView:
        today = clock.today()
        overview = self._master.get_employment_overview(employment_id, today)  # nur Anstellungen des Mandanten
        return EmploymentView(overview, self._cells([overview.employment], list_recent_months(today)), today)

    def show_relatives(self) -> RelativesView:
        return RelativesView(tuple(self._master.list_assignments()), bool(self.list_assignable_relatives()))

    def show_settings(self) -> TenantSettings:
        return self._master.get_tenant_settings(clock.today())

    def show_system(self) -> SystemView:
        """MAN-15: Systembereich (nur Systemadministrator). Ohne Freischaltung nur Namen (SEC-07)."""
        self.context.require_system_administrator()
        elevations = {e.tenant_id: e for e in account.list_own_active_elevations(self.context)}
        tenants = tuple(
            SystemTenant(m, elevations.get(m.id),
                         TenantManager(self.context.for_tenant(m.id)).count_urgent_tasks()
                         if m.active and m.id in elevations else 0)
            for m in self._master.list_all_tenants())
        return SystemView(tenants, tuple(self._master.list_assistants()), self._master.get_di_rates(clock.today()),
                          tuple(self._master.list_relatives()), self.context.elevated_tenant_ids,
                          self.show_backup_status())

    def show_backup_status(self) -> BackupView:
        """SEC-04: wann die letzte Sicherung lief, mit welchem Ergebnis, und wann die nächste läuft
        (nur Systemadministrator)."""
        state = BackupAccess(self.context).read_backup_state()
        now = clock.local_now()
        next_run = rules.calculate_next_backup(now, state.backup_time, state.last_slot) if state.backup_time else None
        run = state.run
        running = run is not None and run.state == "running"
        interrupted = running and rules.is_backup_interrupted(run.started, now)
        return BackupView(
            state.backup_time, next_run, next_run is not None and next_run <= now, run, interrupted,
            BACKUP_STAGE_LABELS.get(run.stage, run.stage) if run and run.state == "error" else "",
            state.offsite_folder, state.local_count, state.local_newest, state.requested_at,
            rules.check_backup_request(state.backup_time, state.requested_at is not None,
                                       running and not interrupted) is None)

    def request_backup(self) -> None:
        """SEC-04: Sicherung von Hand auslösen (nur Systemadministrator). Der Zeitplan des Add-ons übernimmt den
        Auftrag innerhalb einer Minute; Ergebnis wie bei der täglichen Sicherung in System › Übersicht."""
        access = BackupAccess(self.context)
        state = access.read_backup_state()
        now = clock.local_now()
        running = (state.run is not None and state.run.state == "running"
                   and not rules.is_backup_interrupted(state.run.started, now))
        problem = rules.check_backup_request(state.backup_time, state.requested_at is not None, running)
        if problem:
            raise RuleViolation(problem)
        access.request_backup(now)

    def get_tenant_name(self, tenant_id: int) -> TenantName:
        """SEC-07: Mandant im Systembereich (nur Name und Status, ohne Freischaltung)."""
        tenant = next((m for m in self._master.list_all_tenants() if m.id == tenant_id), None)
        if tenant is None:
            raise NotFound
        return tenant

    def assign_first_administration(self, tenant_id: int, person: RelativeInput, relationship: str) -> int:
        """SEC-07 f): erste Verwaltung eines Mandanten im Systembereich, ohne Freischaltung; mit Login."""
        with transaction.atomic():
            relative_id, assignment_id = self._master.assign_first_administration(tenant_id, _relative(person),
                                                                                  relationship)
            account.sync_relative_login(relative_id)
        return assignment_id

    def set_relative_active(self, relative_id: int, active: bool) -> None:
        """MAN-15: angehörige Person samt Login sperren bzw. wieder freigeben (nur Systemadministrator)."""
        with transaction.atomic():
            self._master.set_relative_active(relative_id, active)
            account.sync_relative_login(relative_id)

    def delete_permanently(self, kind: str, record_id: int) -> None:
        """MAN-18: nur der Systemadministrator (prüft der Zugriff) und nur ohne Bewegungsdaten (sonst inaktiv setzen)."""
        if kind not in DELETABLE_KINDS:
            raise RuleViolation("Diese Datenart lässt sich nicht endgültig löschen.")
        reason = rules.describe_deletion_block(self._master.count_dependencies(kind, record_id))
        if reason:
            raise RuleViolation(reason)
        self._master.delete_record_permanently(kind, record_id)

    # --- Datenexport (AUS-05) ---------------------------------------------------------------------------

    def create_data_export(self) -> Download:
        """Alle Daten des Mandanten als ZIP (CSV, JSON, archivierte PDFs); nur dessen Verwaltung."""
        tables, files, missing = ExportAccess(self.context).read_tenant_data()
        tenant = self._master.get_tenant(self.context.tenant_id)
        now = clock.local_now()
        content = write_export_zip(f"Mandant {tenant.full_name}", now, tables, files, missing)
        name = tenant.abbreviation or str(tenant.id)
        return Download(content, f"iv-assistenz-{name}-{now:%Y-%m-%d}.zip", "application/zip")

    def create_full_data_export(self) -> Download:
        """Alle Mandanten als ZIP; nur der Systemadministrator, ohne Freischaltung (Entscheid 15.12.2026)."""
        tables, files, missing = ExportAccess(self.context).read_all_data()
        now = clock.local_now()
        content = write_export_zip("alle Mandanten", now, tables, files, missing)
        return Download(content, f"iv-assistenz-alle-{now:%Y-%m-%d}.zip", "application/zip")

    def create_database_copy(self) -> Download:
        """Kopie der Datenbankdatei (SQLite); nur der Systemadministrator."""
        content = ExportAccess(self.context).copy_database()
        return Download(content, f"iv-assistenz-{clock.local_now():%Y-%m-%d}.sqlite3", "application/vnd.sqlite3")

    def list_di_rates(self) -> list[DisabilityInsuranceRates]:
        """STA-05: IV-Ansätze (global; nur Systemadministrator), neueste zuerst."""
        return self._master.list_di_rates()

    def count_urgent_tasks(self) -> int:
        today = clock.today()
        return pending_tasks.count_urgent(pending_tasks.list_pending_tasks(self._state(today), today))

    def list_expired_quarters(self) -> list[tuple[int, int]]:
        today = clock.today()
        return pending_tasks.list_expired_quarters(self._state(today, ha_only=True), today)

    def _state(self, today: date, ha_only: bool = False) -> pending_tasks.TenantState:
        tenant = self._master.get_tenant(self.context.tenant_id)
        ha = {"helplessness_allowance_from": tenant.helplessness_allowance_from,
              "helplessness_allowance_until": tenant.helplessness_allowance_until,
              "helplessness_allowance_recording_from": tenant.helplessness_allowance_recording_from}
        if ha_only:
            return pending_tasks.TenantState(**ha)
        status = self._master.load_tenant_status(today)
        ha_access = HelplessnessAllowanceAccess(self.context)
        return pending_tasks.TenantState(
            **ha,
            submitted_months=tuple(pending_tasks.SubmittedMonth(m.employment_id, m.assistant_name, m.year, m.month,
                                                                m.label)
                                   for m in ShiftAccess(self.context).list_submitted_months()),
            quarters={(q.year, q.quarter): pending_tasks.QuarterState(q.submitted_on, q.amount_received)
                      for q in ha_access.list_quarter_statuses()},
            has_employer=status.has_employer, has_active_employments=status.has_active_employments,
            has_contribution_rates=status.has_contribution_rates, has_di_rates=status.has_di_rates,
            employments_without_wage_rate=status.employments_without_wage_rate,
            has_ha_rate=ha_access.has_rate_on(today))

    # --- Stammdaten (MAN-16) --------------------------------------------------------------------

    def list_allowed_fields(self, kind: str, fields: list[str]) -> list[str]:
        return rules.list_allowed_fields(fields, SYSTEM_ONLY_FIELDS.get(kind, ()),
                                         system_administrator=self.context.is_system_administrator)

    def get_employment(self, employment_id: int) -> Employment:
        return self._master.get_employment(employment_id)

    def get_master_data(self, kind: str, record_id: int | None = None,
                        employment_id: int | None = None) -> RecordValues:
        return self._master.get_record(kind, record_id, employment_id)

    def save_master_data(self, kind: str, record_id: int | None, values: dict,
                         employment_id: int | None = None) -> int:
        blocked = set(values) - set(self.list_allowed_fields(kind, list(values)))
        if blocked:
            raise RuleViolation(f"Nur der Systemadministrator ändert: {', '.join(sorted(blocked))}.")
        if kind in ABBREVIATED_KINDS and ("abbreviation" in values or (kind == "location" and record_id is None)):
            values = values | {"abbreviation": self._get_abbreviation(kind, record_id, values, employment_id)}
        with transaction.atomic():
            record_id = self._master.save_record(kind, record_id, values, employment_id)
            if kind == KIND_ASSISTANT:
                account.sync_assistant_login(record_id)
        return record_id

    def _get_abbreviation(self, kind: str, record_id: int | None, values: dict, employment_id: int | None) -> str:
        """PLA-08: eingegebenes Kürzel prüfen oder, wenn leer, einen freien Vorschlag bilden."""
        taken = self._master.list_taken_abbreviations(kind, record_id, employment_id)
        value = planning.normalize_abbreviation(values.get("abbreviation"))
        if value:
            message = planning.check_abbreviation(value, taken)
            if message:
                raise InvalidInput({"abbreviation": [message]})
            return value
        if kind == "employment":
            e = self._master.get_employment(employment_id)
            return planning.suggest_abbreviation(e.first_name, taken, e.last_name)
        if kind == "location":
            return planning.suggest_abbreviation(values.get("name", ""), taken)
        return planning.suggest_abbreviation(values.get("first_name", ""), taken, values.get("name", ""))

    def _assign_abbreviation(self, employment_id: int) -> int:
        """PLA-08: neue Anstellung erhält den Vorschlag als Kürzel."""
        self._master.save_record("employment", None, {"abbreviation": self._get_abbreviation(
            "employment", None, {}, employment_id)}, employment_id)
        return employment_id

    def delete_master_data(self, kind: str, record_id: int, employment_id: int | None = None) -> None:
        self._master.delete_record(kind, record_id, employment_id)

    def create_tenant(self, data: TenantInput) -> int:
        """MAN-15: neuen Mandanten anlegen, nur der Systemadministrator."""
        if not self.context.is_system_administrator:
            raise RuleViolation("Mandanten legt nur der Systemadministrator an.")
        return self._master.create_tenant(data.first_name, data.last_name,
                                          planning.suggest_abbreviation(data.first_name, (), data.last_name))

    # --- Assistenzpersonen (MAN-08) -------------------------------------------------------------

    def create_assistant(self, data: AssistantInput) -> int:
        """Neue Assistenzperson mit Login und Anstellung beim Mandanten; liefert die Anstellung."""
        self.context.require_administration()
        if self._master.assistant_email_exists(data.email):
            raise InvalidInput({"email": [
                "Diese Person ist bereits erfasst. Über «Bestehende Person anstellen» verknüpfen; ist sie nur bei "
                "einem anderen Mandanten angestellt, verknüpft sie der Systemadministrator (MAN-08)."]})
        with transaction.atomic():
            assistant_id = self._master.create_assistant(
                {"first_name": data.first_name, "name": data.last_name, "email": data.email, "street": data.street,
                 "postcode_city": data.postcode_city, "ahv_number": data.ahv_number, "iban": data.iban,
                 "canton": data.canton, "settlement_procedure": data.settlement_procedure,
                 "date_of_birth": data.date_of_birth})
            account.sync_assistant_login(assistant_id)
            return self._assign_abbreviation(self._master.create_employment(assistant_id, data.night_shifts))

    def list_employable_assistants(self) -> list[PersonOption]:
        return self._master.list_employable_assistants()

    def employ_assistant(self, assistant_id: int, night_shifts: bool) -> int:
        """MAN-03/08: bestehende Person anstellen; die Verwaltung nur Personen eigener Mandanten."""
        if assistant_id not in {p.id for p in self.list_employable_assistants()}:
            raise RuleViolation("Diese Person kann hier nicht angestellt werden.")
        with transaction.atomic():
            return self._assign_abbreviation(self._master.create_employment(assistant_id, night_shifts))

    # --- Angehörige -----------------------------------------------------------------------------

    def create_relative(self, person: RelativeInput, assignment: AssignmentInput) -> int:
        self.context.require_administration()
        self._check_relative_email(person.email)
        with transaction.atomic():
            relative_id = self._master.save_relative(None, _relative(person))
            account.sync_relative_login(relative_id)
            return self._master.create_assignment(relative_id, assignment.relationship, assignment.administration)

    def list_assignable_relatives(self) -> list[PersonOption]:
        return self._master.list_assignable_relatives()

    def assign_relative(self, relative_id: int, assignment: AssignmentInput) -> int:
        if relative_id not in {p.id for p in self.list_assignable_relatives()}:
            raise RuleViolation("Diese Person kann hier nicht zugeordnet werden.")
        return self._master.create_assignment(relative_id, assignment.relationship, assignment.administration)

    def get_assignment(self, assignment_id: int) -> AssignmentRecord:
        return self._master.get_assignment(assignment_id)

    def can_remove_assignment(self, assignment: AssignmentRecord) -> bool:
        """Die eigene Zuordnung entzieht sich eine Verwaltung nicht selbst (sonst sperrt sie sich aus)."""
        return rules.can_remove_assignment(assignment_user_id=assignment.user_id, user_id=self.context.user_id,
                                           system_administrator=self.context.is_system_administrator)

    def update_assignment(self, assignment_id: int, person: RelativeInput, assignment: AssignmentInput) -> None:
        current = self.get_assignment(assignment_id)
        if current.administration and not assignment.administration and not self.can_remove_assignment(current):
            raise RuleViolation("Das eigene Verwaltungsrecht kann nur eine andere Verwaltung entziehen.")
        self._check_relative_email(person.email, current.relative_id)
        with transaction.atomic():
            self._master.save_relative(current.relative_id, _relative(person))
            account.sync_relative_login(current.relative_id)
            self._master.update_assignment(assignment_id, assignment.relationship, assignment.administration)

    def remove_assignment(self, assignment_id: int) -> None:
        current = self.get_assignment(assignment_id)
        if not self.can_remove_assignment(current):
            raise RuleViolation("Die eigene Zuordnung kann nur eine andere Verwaltung entfernen.")
        self._master.delete_assignment(assignment_id)

    def _check_relative_email(self, email: str, own_id: int | None = None) -> None:
        if self._master.relative_email_exists(email, exclude_id=own_id):
            raise InvalidInput({"email": [
                "Diese Person ist bereits erfasst. Über «Bestehende Person zuordnen» verknüpfen; ist sie nur bei "
                "einem anderen Mandanten erfasst, verknüpft sie der Systemadministrator."]})


def _relative(p: RelativeInput) -> dict:
    return {"first_name": p.first_name, "name": p.last_name, "email": p.email}
