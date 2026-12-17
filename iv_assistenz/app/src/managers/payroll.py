"""NFA-07 PayrollManager: Monatsabrechnung berechnen, freigeben, zurückweisen, Dokumente (BER-*, DOS-*, ERF-08),
Import der bisherigen ODS-Tabelle (MIG-01).

Liest über MasterDataAccess, ShiftAccess und ArchiveAccess, rechnet mit PayrollEngine und DossierEngine.
Der Snapshot (DOS-06) behält Schlüssel und Format der Version 1.
"""

import io
import zipfile
from dataclasses import dataclass
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.urls import reverse

from engines import dossier, ods_import
from engines.payroll import (
    CONTRIBUTION_KINDS,
    AssistanceContributionRates,
    EmployeeRates,
    EmployerRates,
    OccupationalPensionInvoice,
    WageRates,
    calculate_month,
)
from resource_access.archive import ArchiveAccess, ArchivedVersion, ArchiveEntry, OwnDocument
from resource_access.master_data import CONTRIBUTION_KINDS as SNAPSHOT_KINDS  # Snapshot-Schlüssel deutsch (DOS-06)
from resource_access.master_data import ContributionRates, CostSplit, Employment, MasterDataAccess
from resource_access.shift import MonthRecord, ShiftAccess, ShiftData
from utilities import clock, notification
from utilities.errors import InvalidInput, NotFound, RuleViolation
from utilities.periods import format_month_label
from utilities.pdf_renderer import render_template_pdf
from utilities.security import Context
from utilities.version import format_version_text

# Monatsstatus (gespeicherte Werte, wie engines.rules)
OPEN, SUBMITTED, APPROVED = "open", "submitted", "approved"

#: DOS-05: Dokumentvarianten (Schlüssel → Bezeichnung) für die Clients
VARIANTS = dossier.VARIANTS


def _s(x) -> str:
    return str(x)


def split_rates(rates: ContributionRates, cost_split: CostSplit) -> tuple[dict, dict]:
    """STA-04 + STA-10: Gesamtsätze gemäss Kostenaufteilung der Person in AN- und AG-Sätze aufteilen.

    NBU, BV bzw. KTV werden auf 0 gesetzt (AN-Abzug, Akonto und AG-Anteil), wenn sie für die Person nicht gerechnet werden. Schlüssel sind die
    Beitragsarten der PayrollEngine (`CONTRIBUTION_KINDS`).
    """
    not_insured = {"noa": not cost_split.noa_insured,
                   "occupational_pension": not cost_split.occupational_pension_insured,
                   "daily_allowance": not cost_split.daily_allowance_insured}
    total = {kind: Decimal("0") if not_insured.get(kind) else rates.totals[kind] for kind in CONTRIBUTION_KINDS}
    employee = {kind: total[kind] * cost_split.employee_share(kind) for kind in CONTRIBUTION_KINDS}
    employer = {k: v - employee[k] for k, v in total.items()}
    return employee, employer


@dataclass(frozen=True)
class MonthStatement:
    """Ansicht der Verwaltung: Monat, berechneter Snapshot (oder Fehler) und Archiv."""

    month: MonthRecord
    snapshot: dict | None
    error: str | None
    versions: tuple[ArchivedVersion, ...]
    editable: bool


@dataclass(frozen=True)
class Document:
    content: bytes
    file_name: str
    draft: bool


@dataclass(frozen=True)
class DocumentsPackage:
    """ZIP mit PDFs: alle eigenen Abrechnungen (DOS-10) oder alle Dokumente eines Monats (DOS-11)."""

    content: bytes
    file_name: str
    content_type: str = "application/zip"


class PayrollManager:
    def __init__(self, context: Context):
        self.context = context
        self._master = MasterDataAccess(context)
        self._shifts = ShiftAccess(context)
        self._archive = ArchiveAccess(context)

    # --- Use Cases ---------------------------------------------------------------------------------

    def get_employment(self, employment_id: int) -> Employment:
        return self._master.get_employment(employment_id)

    def find_tenant_of_employment(self, employment_id: int) -> int:
        """MAN-17: Mandant einer Anstellung für bisherige Adressen; nur mit Verwaltungsrecht."""
        tenant_id = self._master.get_employment(employment_id).tenant_id
        self.context.require_administration(tenant_id)
        return tenant_id

    def find_tenant_of_version(self, version_id: int) -> int:
        """MAN-17: Mandant einer archivierten Version für bisherige Adressen."""
        return self.find_tenant_of_employment(self._archive.get_version(version_id).employment_id)

    def list_archive(self) -> list[ArchiveEntry]:
        """DOS-06, MAN-15: archivierte Abrechnungen aller Mandanten, nur lesen (Systembereich)."""
        self.context.require_system_administrator()
        return self._archive.list_archive()

    def show_archived_snapshot(self, version_id: int) -> tuple[ArchivedVersion, dict]:
        """DOS-06: Berechnungsgrundlagen einer archivierten Version, unverändert wie gespeichert."""
        self.context.require_system_administrator()
        return self._archive.get_snapshot(version_id)

    def list_own_documents(self) -> list[OwnDocument]:
        """DOS-07: Lohnabrechnungen und Rapporte der angemeldeten Assistenzperson (freigegebene Monate)."""
        return self._archive.list_own_documents()

    def open_own_document(self, version_id: int) -> Document:
        """DOS-07: PDF «Assistenzperson» einer eigenen Abrechnung."""
        _, content, snapshot = self._archive.open_own_document(version_id)
        return Document(content, dossier.build_file_name(snapshot, "assistant"), False)

    def create_own_documents_package(self) -> DocumentsPackage:
        """DOS-10: alle eigenen Abrechnungen (wie `list_own_documents`), unverändert in einem ZIP."""
        documents = self._archive.open_own_documents()
        if not documents:
            raise RuleViolation("Noch keine freigegebenen Abrechnungen.")
        buffer, used = io.BytesIO(), set()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for document, content, snapshot in documents:
                name = dossier.build_file_name(snapshot, "assistant")
                if name in used:  # gleichnamige Mandanten oder zweite Anstellung beim selben Mandanten
                    name = name.removesuffix(".pdf") + f"_{document.version_id}.pdf"
                used.add(name)
                archive.writestr(name, content)
        return DocumentsPackage(buffer.getvalue(), f"{clock.today():%Y-%m-%d}_meine-abrechnungen.zip")

    def show_month(self, employment_id: int, year: int, month: int) -> MonthStatement:
        m = self._shifts.get_month(employment_id, year, month)
        try:
            snapshot, error = self.calculate_statement(employment_id, year, month), None
        except RuleViolation as e:
            snapshot, error = None, str(e)
        return MonthStatement(m, snapshot, error, tuple(self._archive.list_versions(employment_id, year, month)),
                              m.status == OPEN)

    def approve_month(self, employment_id: int, year: int, month: int, notify: bool = False,
                      note: str | None = None) -> ArchivedVersion:
        """Freigabe: Snapshot und PDFs werden unveränderlich archiviert (DOS-06); zweimal geht nicht.
        Mit `notify` erhält die Assistenzperson eine Hinweis-Mail mit Link, ohne Anhang (DOS-08).
        `note` erscheint als Hinweis in Snapshot und PDF (z. B. Herkunft aus dem ODS-Import)."""
        m = self._shifts.get_month(employment_id, year, month)
        if m.status == APPROVED:
            raise RuleViolation("Bereits freigegeben.")
        snapshot = self.calculate_statement(employment_id, year, month)
        if note:
            snapshot["notes"].append(note)
        documents = {v: (dossier.build_file_name(snapshot, v), self._render(snapshot, v)) for v in dossier.VARIANTS}
        with transaction.atomic():
            version = self._archive.store_version(employment_id, year, month, snapshot, documents)
            self._shifts.set_month_status(employment_id, year, month, APPROVED)
        if notify:
            self._notify_assistant(employment_id, year, month)
        return version

    def _notify_assistant(self, employment_id: int, year: int, month: int) -> None:
        """DOS-08: nur ein Hinweis; Lohndaten gehen nicht per E-Mail (Entscheid 14.12.2026)."""
        employment = self._master.get_employment(employment_id)
        if not employment.email or employment.placeholder_email or employment.user_id is None:  # SEC-11
            return
        link = settings.BASIS_URL.rstrip("/") + reverse("erfassung:dokumente")
        notification.send_message(
            employment.email, f"Neue Lohnabrechnung {format_month_label(year, month)}",
            f"Guten Tag {employment.first_name}\n\nDie Lohnabrechnung und der Rapport für "
            f"{format_month_label(year, month)} ({employment.tenant_name}) sind freigegeben. Sie finden sie in der "
            f"App unter «Meine Abrechnungen»:\n\n{link}\n")

    def reject_month(self, employment_id: int, year: int, month: int, reason: str = "",
                     correction: bool = False) -> None:
        """Zurückweisen bzw. als Korrektur wieder öffnen (ERF-08); eine neue Freigabe gibt eine neue Version."""
        m = self._shifts.get_month(employment_id, year, month)
        if m.status == APPROVED and not correction:
            raise RuleViolation("Ein freigegebener Monat kann nur als Korrektur wieder geöffnet werden.")
        self._shifts.set_month_status(employment_id, year, month, OPEN,
                                      reason=reason or "Zur Korrektur wieder geöffnet.")

    def create_document(self, employment_id: int, year: int, month: int, variant: str) -> Document:
        """Archiviertes PDF der letzten Version, solange der Monat freigegeben ist, sonst ein Entwurf."""
        if variant not in dossier.VARIANTS:
            raise NotFound
        m = self._shifts.get_month(employment_id, year, month)
        versions = self._archive.list_versions(employment_id, year, month)
        if versions and m.status == APPROVED:
            return self.open_archived_document(versions[0].id, variant, with_version=False)
        snapshot = self.calculate_statement(employment_id, year, month)
        return Document(self._render(snapshot, variant, draft=True),
                        "ENTWURF_" + dossier.build_file_name(snapshot, variant), True)

    def create_month_package(self, employment_id: int, year: int, month: int) -> DocumentsPackage:
        """DOS-11: Dossier, Assistenzperson und IV eines Monats in einem ZIP, Inhalt und Namen wie einzeln."""
        documents = {v: self.create_document(employment_id, year, month, v) for v in dossier.VARIANTS}
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for document in documents.values():
                archive.writestr(document.file_name, document.content)
        base_name = documents["dossier"].file_name.removesuffix(f"_{dossier.FILE_SUFFIXES['dossier']}.pdf")
        return DocumentsPackage(buffer.getvalue(), f"{base_name}_dokumente.zip")

    def open_archived_document(self, version_id: int, variant: str, with_version: bool = True) -> Document:
        """PDF einer archivierten Version; im Archiv mit Versionsnummer im Dateinamen."""
        if variant not in dossier.VARIANTS:
            raise NotFound
        version, snapshot = self._archive.get_snapshot(version_id)
        name = dossier.build_file_name(snapshot, variant)
        if with_version:
            name = name.replace(".pdf", f"_v{version.version}.pdf")
        return Document(self._archive.open_document(version_id, variant), name, False)

    @staticmethod
    def _render(snapshot: dict, variant: str, draft: bool = False) -> bytes:
        title, pages = dossier.select_variant(variant)
        return render_template_pdf("abrechnung/dossier.html",
                                   {"d": snapshot, "pages": pages, "draft": draft, "title": title})

    # --- Import der bisherigen ODS-Tabelle (MIG-01) -----------------------------------------------

    def preview_ods_import(self, employment_id: int, content: bytes) -> "OdsImportPreview":
        """MIG-01: ODS lesen und den Import probehalber durchrechnen (nichts wird gespeichert)."""
        return _run_ods_import(self, employment_id, ods_import.read_workbook(content), None, dry_run=True)[0]

    def import_ods(self, employment_id: int, data: dict, months: list[str]) -> int:
        """MIG-01: gewählte Monate importieren: Stammdaten ergänzen, Stände anlegen, Einsätze erfassen und jeden
        Monat freigeben (Snapshot und PDFs, DOS-06). Alles oder nichts; liefert die Zahl der importierten Monate."""
        selected = {_parse_key(k) for k in months}
        if not selected:
            raise RuleViolation("Keinen Monat gewählt.")
        return _run_ods_import(self, employment_id, ods_import.load_workbook(data), selected, dry_run=False)[1]

    # --- Berechnung (BER-11) -----------------------------------------------------------------------

    def calculate_statement(self, employment_id: int, year: int, month: int) -> dict:
        """Berechnet den Monat mit den am Monatsende gültigen Ansätzen (BER-11).

        Ergebnis ist ein JSON-fähiges Dict (Beträge als Strings), das als unveränderlicher Snapshot archiviert
        wird (DOS-06) und die PDF-Vorlagen speist. Fehlende Grundlagen → `RuleViolation`.
        """
        month_rates = self._master.load_rates_for_month(employment_id, year, month)
        m = self._shifts.get_month(employment_id, year, month)
        if month_rates.missing:
            raise RuleViolation(f"Für {m.label} fehlen gültige Stammdaten: {', '.join(month_rates.missing)}.")
        person = self._master.get_assistant_details(employment_id)
        tenant = self._master.get_tenant(month_rates.employment.tenant_id)
        employer, wage_rate = month_rates.employer, month_rates.wage_rate  # MAN-02: pro Mandant
        rates, di, cost_split = month_rates.contribution_rates, month_rates.di_rates, month_rates.cost_split
        totals = {"hours": sum((e.hours for e in m.shifts), Decimal("0")),
                  "nights": len({e.date for e in m.shifts if e.night_shift})}
        special_qualification = wage_rate.qualification == "special"
        di_hourly_rate = di.hour_special if special_qualification else di.hour_standard

        employee_rates, employer_rates = split_rates(rates, cost_split)

        notes = []
        pension_invoice = None
        pension_quarter = None
        if rates.occupational_pension_method == "invoice" and cost_split.occupational_pension_insured:
            pension_quarter = month_rates.occupational_pension_quarter
            pension_invoice = OccupationalPensionInvoice(pension_quarter,
                                                         cost_split.employee_share("occupational_pension"))
            if month_rates.occupational_pension_estimated:
                notes.append(
                    f"BV: Für Q{(m.month - 1) // 3 + 1}/{m.year} ist noch kein Beitrag erfasst; "
                    f"verwendet wird der letzte bekannte Quartalsbeitrag ({pension_quarter})."
                )
        provisional_wage = month_rates.provisional_annual_wage
        if provisional_wage is None:
            notes.append(f"Keine Akonto-Grundlage (Jahreslohn) für {m.year} erfasst.")

        r = calculate_month(
            hours=totals["hours"],
            nights=totals["nights"],
            wage=WageRates(wage_rate.hourly_wage, wage_rate.night_rate, wage_rate.holiday_pay),
            employee=EmployeeRates(daily_allowance_base_share=rates.daily_allowance_base_share, **employee_rates),
            employer=EmployerRates(daily_allowance_base_share=rates.daily_allowance_base_share, **employer_rates),
            contribution=AssistanceContributionRates(di_hourly_rate, di.night),
            provisional_annual_wage=provisional_wage if provisional_wage is not None else Decimal("0"),
            pension_invoice=pension_invoice,
            rounded=True,
        )

        # Darstellung (DOS-02 bis DOS-04): DossierEngine
        report_days = dossier.build_report_days(
            m.year, m.month, [dossier.ReportShift(e.date, e.hours, e.night_shift, e.remark) for e in m.shifts])
        employee_deduction_rows, contribution_rows = dossier.build_contribution_rows(
            gross_wage=r.gross_wage, daily_allowance_base_share=rates.daily_allowance_base_share,
            employee_rates=employee_rates, employer_rates=employer_rates, employee_deductions=r.employee_deductions,
            provisional_contributions=r.provisional_contributions, employer_contributions=r.employer_contributions,
            pension_quarter=f"Q{(m.month - 1) // 3 + 1}/{m.year}" if pension_invoice else None,
            employee_pension_percent=cost_split.employee_percent["occupational_pension"])
        if not cost_split.noa_insured:
            notes.append("NBU wird für diese Person nicht gerechnet.")
        if not cost_split.occupational_pension_insured:
            notes.append("BV wird für diese Person nicht gerechnet.")
        if not cost_split.daily_allowance_insured:
            notes.append("KTV wird für diese Person nicht gerechnet.")

        return {
            "app_version": format_version_text(),
            "month": {"year": m.year, "month": m.month, "label": m.label,
                      "month_name": m.label.split()[0]},
            "insured_person": {"id": tenant.id, "first_name": tenant.first_name, "name": tenant.last_name},
            "employer": {"first_name": employer.first_name, "name": employer.last_name, "street": employer.street,
                            "postcode_city": employer.postcode_city, "place_of_issue": employer.place_of_issue},
            "assistant": {"first_name": person.first_name, "name": person.last_name, "street": person.street,
                       "postcode_city": person.postcode_city, "ahv_number": person.ahv_number, "iban": person.iban,
                       "canton": person.canton, "settlement_procedure": person.settlement_procedure},
            "confirmation": {
                "at": m.confirmed_at.isoformat() if m.confirmed_at else None,
                "by": m.confirmed_by_name,
            },
            "basis": {
                "hourly_wage": _s(wage_rate.hourly_wage), "night_rate": _s(wage_rate.night_rate),
                "holiday_pay": _s(wage_rate.holiday_pay), "qualification": wage_rate.qualification_label,
                "di_hour": _s(di_hourly_rate), "di_night": _s(di.night),
                "provisional_annual_wage": _s(provisional_wage) if provisional_wage is not None else None,
                "provisional_monthly_wage": (_s((provisional_wage / 12).quantize(Decimal("0.01")))
                                      if provisional_wage is not None else None),
                "occupational_pension_method": rates.occupational_pension_method if cost_split.occupational_pension_insured else "keine",
                "employee_percent": {key: _s(cost_split.employee_percent[kind])
                                          for kind, key in SNAPSHOT_KINDS.items()},
                "noa_insured": cost_split.noa_insured, "occupational_pension_insured": cost_split.occupational_pension_insured,
                "daily_allowance_insured": cost_split.daily_allowance_insured,
                "pension_quarterly_contribution": _s(pension_quarter) if pension_quarter is not None else None,
            },
            "totals": {"hours": _s(totals["hours"]), "nights": totals["nights"]},
            "days": report_days,
            "wage": {
                "hour_rate": _s(wage_rate.hourly_wage),
                "hour_holiday_pay": _s((wage_rate.hourly_wage * wage_rate.holiday_pay).quantize(Decimal("0.01"))),
                "hour_amount": _s(r.wage_hours),
                "night_rate_amount": _s(wage_rate.night_rate),
                "night_holiday_pay": _s((wage_rate.night_rate * wage_rate.holiday_pay).quantize(Decimal("0.01"))),
                "night_amount": _s(r.wage_nights),
                "gross": _s(r.gross_wage),
            },
            "employee_deductions": employee_deduction_rows,
            "total_employee_deductions": _s(r.total_employee_deductions),
            "net": _s(r.net_wage),
            "payout": _s(r.payout),
            "disability_insurance": {"hours": _s(r.contribution_hours), "nights": _s(r.contribution_nights),
                   "total": _s(r.assistance_contribution)},
            "contribution_rows": contribution_rows,
            "total_provisional_contributions": _s(r.total_provisional_contributions),
            "total_employer_contributions": _s(r.total_employer_contributions),
            "shortfall": _s(r.shortfall),
            "payments": dossier.build_payments(r.provisional_contributions, r.payout),
            "notes": notes,
        }


# --- Import der bisherigen ODS-Tabelle (MIG-01) ---------------------------------------------------------

#: Vergleich App ↔ ODS: Schlüssel → (Bezeichnung, Wert im Snapshot)
COMPARED = {
    "gross": ("Bruttolohn", lambda s: s["wage"]["gross"]),
    "employee_total": ("AN-Abzüge", lambda s: s["total_employee_deductions"]),
    "payout": ("Auszahlung", lambda s: s["payout"]),
    "di_total": ("IV-Vergütung", lambda s: s["disability_insurance"]["total"]),
    "employer_total": ("AG-Beiträge", lambda s: s["total_employer_contributions"]),
}
IMPORT, EXISTING, EMPTY, NOT_FINISHED, ERROR = "import", "existing", "empty", "not_finished", "error"
IMPORT_STATUS = {IMPORT: "wird importiert", EXISTING: "übersprungen: in der App vorhanden",
                 EMPTY: "übersprungen: keine Einsätze", NOT_FINISHED: "übersprungen: Monat nicht abgeschlossen",
                 ERROR: "nicht importierbar"}


@dataclass(frozen=True)
class ImportMonth:
    year: int
    month: int
    sheet: str
    hours: Decimal
    nights: int
    status: str
    message: str = ""
    #: (Bezeichnung, App, ODS, Differenz App − ODS) für importierbare Monate
    comparison: tuple[tuple[str, Decimal, Decimal | None, Decimal | None], ...] = ()

    @property
    def label(self) -> str:
        return format_month_label(self.year, self.month)

    @property
    def status_label(self) -> str:
        return IMPORT_STATUS[self.status]

    @property
    def key(self) -> str:
        return f"{self.year}-{self.month:02d}"

    @property
    def deviates(self) -> bool:
        return any(d is not None and abs(d) >= Decimal("0.05") for *_, d in self.comparison)


@dataclass(frozen=True)
class OdsImportPreview:
    """MIG-01: Vorschau; `data` hält die gelesene Datei bis zur Bestätigung (Sitzung des Clients)."""

    data: dict
    months: tuple[ImportMonth, ...]
    changes: tuple[str, ...]
    warnings: tuple[str, ...]
    assistant_ods: str
    assistant_app: str

    @property
    def importable(self) -> tuple[ImportMonth, ...]:
        return tuple(m for m in self.months if m.status == IMPORT)


def _record_values(values: dict, *drop: str) -> dict:
    return {k: v for k, v in values.items() if k not in ("id", *drop)}


def _parse_key(key: str) -> tuple[int, int]:
    year, month = key.split("-")
    return int(year), int(month)


class _OdsImport:
    """Ein Lauf des Imports (Vorschau oder Ausführung) für eine Anstellung."""

    def __init__(self, manager: PayrollManager, employment_id: int, workbook: ods_import.Workbook):
        self.manager, self.employment_id, self.workbook = manager, employment_id, workbook
        self.master = manager._master
        self.changes, self.warnings, self.errors = [], list(workbook.warnings), {}

    def classify(self) -> dict[tuple[int, int], str]:
        today = clock.today()
        status = {}
        for m in self.workbook.months:
            if m.key >= (today.year, today.month):
                status[m.key] = NOT_FINISHED
            elif not m.shifts:
                status[m.key] = EMPTY
            else:
                existing = self.manager._shifts.get_month(self.employment_id, m.year, m.month)
                status[m.key] = EXISTING if existing.status != OPEN or existing.shifts else IMPORT
            if status[m.key] == IMPORT:
                di = self.master.get_di_rates(ods_import.month_end(m.first_day))
                if di is None:
                    self.errors[m.key] = (f"IV-Ansätze für {format_month_label(*m.key)} fehlen; der Systemadministrator "
                                          f"erfasst sie (ODS: Stunde {m.di_hour}, Nacht {m.di_night}).")
                elif (m.di_hour, m.di_night) != (di.hour_standard, di.night) and m.di_hour is not None:
                    self.warnings.append(f"{m.sheet}: IV-Ansätze der ODS ({m.di_hour} / {m.di_night}) weichen von "
                                         f"der App ab ({di.hour_standard} / {di.night}); gerechnet wird mit der App.")
        return status

    def _versions(self, kind: str, employment_id: int | None, months: list[ods_import.OdsMonth], desired,
                  fields: tuple[str, ...], label: str, parent: str) -> None:
        existing = [ods_import.Version(r.values["valid_from"], r.values)
                    for r in self.master.list_records(kind, employment_id)]
        wanted = [(m.first_day, desired(m, existing)) for m in months]
        plan = ods_import.plan_versions(existing, wanted, fields, label)
        for key, message in plan.conflicts.items():
            self.errors.setdefault(key, message)
        for version in plan.new:
            values = {**_record_values(version.values, parent), "valid_from": version.valid_from}
            self.master.save_record(kind, None, values, employment_id)
            self.changes.append(f"{label} ab {version.valid_from:%d.%m.%Y}")

    def apply_master_data(self, months: list[ods_import.OdsMonth]) -> None:
        wb, employment_id = self.workbook, self.employment_id
        employer = self.master.get_record("employer")
        fill = {k: v for k, v in wb.employer.__dict__.items() if v and not employer.values.get(
            "name" if k == "last_name" else k)}
        if fill:
            values = {("name" if k == "last_name" else k): v for k, v in fill.items()}
            try:
                self.master.save_record("employer", None, values)
                self.changes.append("Arbeitgeber: " + ", ".join(sorted(values)) + " ergänzt")
            except InvalidInput:
                self.warnings.append("Arbeitgeber aus der ODS unvollständig; bitte in den Einstellungen erfassen.")
        assistant = self.master.get_record("assistant", employment_id=employment_id).values
        fill = {k: v for k, v in wb.assistant.__dict__.items()
                if v and k not in ("first_name", "last_name") and not assistant.get(k)}
        if fill:
            self.master.save_record("assistant", None, fill, employment_id)
            self.changes.append("Assistenzperson: " + ", ".join(sorted(fill)) + " ergänzt")
        if months:
            self._versions("wage_rate", employment_id, months, lambda m, _: m.wage, ods_import.WAGE_FIELDS,
                           "Vertragsansatz", "employment")
            self._versions("contribution_rates", None, months, lambda m, _: m.contribution_rates(),
                           ods_import.CONTRIBUTION_FIELDS, "Beitragssätze", "insured_person")

            def split(m, existing):
                current = ods_import.valid_on(existing, ods_import.month_end(m.first_day))
                return m.cost_split(current.values if current else None)
            self._versions("cost_split", employment_id, months, split, ods_import.COST_SPLIT_FIELDS,
                           "Versicherung und Kostenaufteilung", "employment")
        wages = {}
        for m in months:
            if m.provisional_annual_wage:
                wages[m.year] = m.provisional_annual_wage
        existing = {r.values["year"]: r.values["annual_wage"]
                    for r in self.master.list_records("provisional_annual_wage", employment_id)}
        for year, wage in sorted(wages.items()):
            if year not in existing:
                self.master.save_record("provisional_annual_wage", None, {"year": year, "annual_wage": wage},
                                        employment_id)
                self.changes.append(f"Akonto-Jahreslohn {year}: {wage}")
            elif existing[year] != wage:
                self.warnings.append(f"Akonto-Jahreslohn {year}: App {existing[year]}, ODS {wage}; der Wert der App "
                                     "bleibt.")
        if any(m.nights for m in months) and not self.master.get_employment(employment_id).night_shifts:
            # ERF-14/PLA-02: wer laut ODS Nachtwachen geleistet hat, leistet sie; sonst fehlt die Person in der
            # Planung und kann keine Nachtwachen erfassen, obwohl die übernommenen Monate welche enthalten.
            self.master.save_record("employment", None, {"night_shifts": True}, employment_id)
            self.changes.append("Anstellung: «Leistet Nachtwachen» gesetzt (die ODS enthält Nachtwachen)")

    def record_shifts(self, m: ods_import.OdsMonth) -> None:
        for s in m.shifts:
            self.manager._shifts.record_shift(self.employment_id, ShiftData(s.date, s.hours, s.night_shift))


def _compare(snapshot: dict, expected: dict) -> tuple:
    rows = []
    for key, (label, read) in COMPARED.items():
        app, ods = Decimal(read(snapshot)), expected.get(key)
        rows.append((label, app, ods, None if ods is None else app - ods))
    return tuple(rows)


def _run_ods_import(manager: PayrollManager, employment_id: int, workbook: ods_import.Workbook,
                    selected: set[tuple[int, int]] | None, dry_run: bool) -> tuple[OdsImportPreview, int]:
    manager.context.require_administration()
    employment = manager._master.get_employment(employment_id)
    if employment.tenant_id != manager.context.tenant_id:
        raise NotFound
    run = _OdsImport(manager, employment_id, workbook)
    status = run.classify()
    chosen = [m for m in workbook.months if status[m.key] == IMPORT and m.key not in run.errors
              and (selected is None or m.key in selected)]
    results, imported = {}, 0
    with transaction.atomic():
        run.apply_master_data(chosen)
        for m in chosen:
            if m.key in run.errors:
                continue
            run.record_shifts(m)
            note = f"Aus der bisherigen Tabelle (ODS) importiert, Blatt «{m.sheet}»."
            try:
                if dry_run:
                    snapshot = manager.calculate_statement(employment_id, m.year, m.month)
                else:
                    manager.approve_month(employment_id, m.year, m.month, note=note)
                    snapshot = None
                    imported += 1
            except RuleViolation as e:
                if not dry_run:
                    raise
                run.errors[m.key] = str(e)
                continue
            if snapshot is not None:
                results[m.key] = _compare(snapshot, m.expected)
        if dry_run:
            transaction.set_rollback(True)
    months = tuple(
        ImportMonth(m.year, m.month, m.sheet, m.hours, m.nights,
                    ERROR if m.key in run.errors and status[m.key] == IMPORT else status[m.key],
                    run.errors.get(m.key, ""), results.get(m.key, ()))
        for m in workbook.months)
    warnings = list(dict.fromkeys(run.warnings + [w for m in workbook.months if m.key in results for w in m.warnings]))
    a = workbook.assistant
    preview = OdsImportPreview(ods_import.dump_workbook(workbook), months, tuple(run.changes), tuple(warnings),
                               f"{a.first_name} {a.last_name}".strip(), employment.full_name)
    return preview, imported
