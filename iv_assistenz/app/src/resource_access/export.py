"""NFA-07 ExportAccess: Daten für den Datenexport (AUS-05) lesen.

Zwei Umfänge:
- Mandant (`read_tenant_data`): alle Daten des Mandanten im Kontext, nur für dessen Verwaltung; dazu die globalen
  IV-Ansätze und Orte, die seine Daten verwenden, und die Logins, auf die seine Daten verweisen (ohne Passwort).
- System (`read_all_data`, `copy_database`): alle Mandanten bzw. die Datenbankdatei, nur für den
  Systemadministrator (Entscheid 15.12.2026). Auch hier ohne Passwörter und Geheimnisse des zweiten Faktors;
  die Datenbankdatei enthält diese naturgemäss.

Spalten werden aus den Modellen abgeleitet (Feldname, Bezeichnung, Typ), damit neue Felder ohne Anpassung im
Export erscheinen; Fremdschlüssel als `<feld>_id`.
"""

import sqlite3
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.db import connection, models
from django.db.models import Q
from django.utils import timezone

from storage.helplessness_allowance import models as db_ha
from storage.master_data import models as db_master
from storage.payroll import models as db_payroll
from storage.planning import models as db_planning
from storage.time_recording import models as db_recording
from utilities.data_export import Column, ExportFile, Table
from utilities.errors import NotFound, RuleViolation
from utilities.security import Context

#: Tabelle → (Modell, Abfrage auf den Mandanten; None = global, «location» = global und eigene)
TABLES = (
    ("insured_person", db_master.InsuredPerson, "pk"),
    ("employer", db_master.Employer, "insured_person"),
    ("contribution_rates", db_master.ContributionRates, "insured_person"),
    ("assistant", db_master.Assistant, "employments__insured_person"),
    ("employment", db_master.Employment, "insured_person"),
    ("wage_rate", db_master.WageRate, "employment__insured_person"),
    ("cost_split", db_master.CostSplit, "employment__insured_person"),
    ("pension_contribution", db_master.PensionContribution, "employment__insured_person"),
    ("provisional_annual_wage", db_master.ProvisionalAnnualWage, "employment__insured_person"),
    ("relative", db_master.Relative, "assignments__insured_person"),
    ("assignment", db_master.Assignment, "insured_person"),
    ("disability_insurance_rates", db_master.DisabilityInsuranceRates, None),
    ("payroll_month", db_recording.PayrollMonth, "employment__insured_person"),
    ("shift", db_recording.Shift, "employment__insured_person"),
    ("shift_change", db_recording.ShiftChange, "employment__insured_person"),
    ("payroll_statement", db_payroll.PayrollStatement, "month__employment__insured_person"),
    ("disability_insurance_invoice", db_payroll.DisabilityInsuranceInvoice, "insured_person"),
    ("uninvoiced_nights", db_payroll.UninvoicedNights, "insured_person"),
    ("helplessness_allowance_rate", db_ha.HelplessnessAllowanceRate, "insured_person"),
    ("location", db_ha.Location, "location"),
    ("stay", db_ha.Stay, "insured_person"),
    ("quarter_submission", db_ha.QuarterSubmission, "insured_person"),
    ("planned_night_shift", db_planning.PlannedNightShift, "insured_person"),
    ("holiday_calendar", db_planning.HolidayCalendar, "insured_person"),
    ("school_holiday", db_planning.SchoolHoliday, "insured_person"),
)
#: nur im Export des Systems: Protokoll der Freischaltungen (SEC-07)
SYSTEM_TABLES = (("access_elevation", db_master.AccessElevation, "insured_person"),)
#: Logins ohne Passwort; zweiter Faktor und Anmeldeversuche werden nie exportiert
USER_FIELDS = ("id", "username", "first_name", "last_name", "email", "is_active", "is_superuser", "last_login",
               "date_joined")

_TYPES = {
    "AutoField": "integer", "BigAutoField": "integer", "IntegerField": "integer", "PositiveIntegerField": "integer",
    "PositiveSmallIntegerField": "integer", "SmallIntegerField": "integer", "BigIntegerField": "integer",
    "DecimalField": "decimal", "BooleanField": "boolean", "DateField": "date", "DateTimeField": "datetime",
    "JSONField": "json", "FileField": "file", "ForeignKey": "reference", "OneToOneField": "reference",
}


def _column(f: models.Field) -> Column:
    label = "Nummer" if f.primary_key else str(f.verbose_name)
    return Column(f.attname, label[:1].upper() + label[1:], _TYPES.get(f.get_internal_type(), "text"))


def _value(obj, f: models.Field):
    value = getattr(obj, f.attname)
    if isinstance(f, models.FileField):
        return value.name or None
    if isinstance(f, models.DateTimeField) and value is not None:
        return timezone.localtime(value)
    return value


def _table(name: str, model, qs, fields=None) -> Table:
    fields = [f for f in model._meta.concrete_fields if fields is None or f.name in fields]
    return Table(name, str(model._meta.verbose_name_plural), tuple(_column(f) for f in fields),
                 [tuple(_value(obj, f) for f in fields) for obj in qs.order_by("pk")])


def _user_references(tables: list[tuple[models.Model, Table]]) -> set[int]:
    user_model = get_user_model()
    ids = set()
    for model, table in tables:
        for i, f in enumerate(model._meta.concrete_fields):
            if f.is_relation and f.related_model is user_model:
                ids |= {row[i] for row in table.rows if row[i] is not None}
    return ids


def _files(tables: list[Table]) -> tuple[list[ExportFile], list[str]]:
    """Archivierte Dateien aller Spalten vom Typ «file» und die Pfade, zu denen keine Datei vorhanden ist."""
    from django.core.files.storage import default_storage

    files, missing = [], []
    for t in tables:
        for i, c in enumerate(t.columns):
            if c.type != "file":
                continue
            for path in sorted({row[i] for row in t.rows if row[i]}):
                try:
                    with default_storage.open(path, "rb") as f:
                        files.append(ExportFile(path, f.read()))
                except FileNotFoundError:
                    missing.append(path)
    return files, missing


class ExportAccess:
    def __init__(self, context: Context):
        self.context = context

    def _read(self, specs, tenant_id: int | None) -> tuple[list[Table], list[ExportFile], list[str]]:
        read = []
        for name, model, lookup in specs:
            qs = model.objects.all()
            if tenant_id is not None and lookup == "location":
                qs = qs.filter(Q(insured_person_id=tenant_id) | Q(insured_person__isnull=True))
            elif tenant_id is not None and lookup is not None:
                qs = qs.filter(**{lookup: tenant_id}).distinct()
            read.append((model, _table(name, model, qs)))
        users = get_user_model().objects.all()
        if tenant_id is not None:
            users = users.filter(pk__in=_user_references(read))
        tables = [t for _, t in read] + [_table("user", get_user_model(), users, USER_FIELDS)]
        return (tables, *_files(tables))

    def read_tenant_data(self) -> tuple[list[Table], list[ExportFile], list[str]]:
        """Tabellen, archivierte Dateien und fehlende Dateien des Mandanten im Kontext (nur Verwaltung)."""
        tenant_id = self.context.tenant_id
        if tenant_id is None or tenant_id not in self.context.get_administered_scope():
            raise NotFound
        return self._read(TABLES, tenant_id)

    def read_all_data(self) -> tuple[list[Table], list[ExportFile], list[str]]:
        """Alle Mandanten (nur Systemadministrator, ohne Freischaltung)."""
        self.context.require_system_administrator()
        return self._read(TABLES + SYSTEM_TABLES, None)

    def copy_database(self) -> bytes:
        """Konsistente Kopie der SQLite-Datei (Backup-Schnittstelle von SQLite, auch während des Betriebs)."""
        self.context.require_system_administrator()
        if connection.in_atomic_block:  # SQLite wartet sonst endlos auf die eigene, offene Transaktion
            raise RuleViolation("Die Datenbank lässt sich innerhalb einer Transaktion nicht kopieren.")
        connection.ensure_connection()
        with tempfile.TemporaryDirectory() as tmp:
            target_path = Path(tmp) / "kopie.sqlite3"
            target = sqlite3.connect(target_path)
            try:
                connection.connection.backup(target)
            finally:
                target.close()
            return target_path.read_bytes()
