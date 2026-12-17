"""NFA-07 ReportingManager: Auswertungen eines Mandanten (AUS-01 bis AUS-04) und IV-Rechnung (IVR-01, IVR-04, IVR-05).

Nur für die Verwaltung des Mandanten im Kontext. Grundlage der Auswertungen sind die archivierten Snapshots
freigegebener Monate (ArchiveAccess, DOS-06); gerechnet wird in der ReportingEngine. Den Status der IV-Rechnung
hält der InvoiceAccess; der eingereichte Betrag wird aus den freigegebenen Abrechnungen vorgeschlagen.
"""

import io
import zipfile
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction

from engines import dossier, reporting, salary_declaration
from engines import helplessness_allowance as ha_engine
from engines.reporting import AnnualDeclaration, InvoiceRow, InvoiceSummary, InvoiceTotals, YearFigures
from resource_access.archive import ArchiveAccess
from resource_access.helplessness_allowance import HelplessnessAllowanceAccess
from resource_access.invoice import InvoiceAccess, InvoiceRecord, UninvoicedNightsRecord
from resource_access.master_data import AssistantDetails, Employer, MasterDataAccess
from resource_access.planning import PlanningAccess
from resource_access.shift import ShiftAccess
from utilities import clock
from utilities.errors import InvalidInput, NotFound, RuleViolation
from utilities.pdf_renderer import render_template_pdf
from utilities.periods import format_month_label, get_month_bounds
from utilities.security import Context

#: Bezeichnung der Zeile im Snapshot → Beitragsart (DossierEngine)
LABELS = {label: kind for kind, label in dossier.CONTRIBUTION_LABELS.items()}


@dataclass(frozen=True)
class EmploymentYear:
    """AUS-01 bis AUS-03 einer Anstellung im Kalenderjahr."""

    employment_id: int
    name: str
    figures: YearFigures


@dataclass(frozen=True)
class ReportsView:
    year: int
    previous: int
    next: int
    invoices: InvoiceTotals
    employments: list[EmploymentYear]
    today: date


@dataclass(frozen=True)
class InvoiceFormView:
    """IVR-01: Werte fürs Formular 318.536 und Anstellungen mit Einsätzen, deren Monat noch nicht freigegeben ist."""

    summary: InvoiceSummary
    not_approved: list[str]
    label: str


@dataclass(frozen=True)
class UninvoicedNightsView:
    """IVR-02: jede Nacht des Monats mit Grund bzw. Nachtwache und die Anzahl pro Grund fürs Formular."""

    nights: list[reporting.UninvoicedNight]
    counts: list[tuple[reporting.NightReason, int]]
    other_reason: str
    locked: bool
    submitted: bool
    #: HE-14: Monat vor «HE-Erfassung ab», Aufenthalte fehlen
    without_stays: bool

    @property
    def total(self) -> int:
        return sum(count for _, count in self.counts)

    @property
    def night_shifts(self) -> int:
        return len(self.nights) - self.total

    @property
    def leading_blanks(self) -> range:
        return range(self.nights[0].day.weekday())


@dataclass(frozen=True)
class DeclarationView:
    """AUS-04: Jahresdeklaration mit den Versicherern aus den Stammdaten des Arbeitgebers und den Monaten mit
    Einsätzen, die noch nicht freigegeben sind (sie fehlen in den Lohnsummen)."""

    year: int
    previous: int
    next: int
    tenant_name: str
    declaration: AnnualDeclaration
    employer: Employer | None
    not_approved: list[str]
    today: date

    @property
    def recipients(self) -> list[tuple[str, str, str, reporting.DeclarationRecipient]]:
        """(Titel, Name, Nummer, Empfänger) in der Reihenfolge der Deklaration."""
        e = self.employer
        names = {
            "compensation_office": ("Ausgleichskasse", e and e.compensation_office, e and e.compensation_office_number),
            "insurer": ("Unfall- und Taggeldversicherer", e and e.insurer, e and e.insurer_number),
            "pension_fund": ("Vorsorgeeinrichtung", e and e.pension_fund, e and e.pension_fund_number),
        }
        return [(*names[r.key], r) for r in self.declaration.recipients]


@dataclass(frozen=True)
class CertificateView:
    """AUS-02: Eintragshilfe für den Lohnausweis (Formular 11) einer Assistenzperson, ganze Franken."""

    year: int
    name: str
    certificate: reporting.SalaryCertificate
    assistant: AssistantDetails  # Feld H (Adresse) und C (Geburtsdatum), aktuelle Personendaten
    period_from: date  # Feld E
    period_to: date
    employer: Employer | None
    tenant_name: str
    today: date


@dataclass(frozen=True)
class SupportingDocuments:
    """IVR-04: Belegpaket (ZIP mit den archivierten Lohnabrechnungen «IV»)."""

    content: bytes
    file_name: str
    count: int


@dataclass(frozen=True)
class InvoiceInput:
    submitted_on: date | None = None
    submitted_amount: Decimal | None = None
    received_on: date | None = None
    received_amount: Decimal | None = None
    remark: str = ""


def _check_period(year: int, month: int | None = None) -> None:
    if not 2000 <= year <= 2100:
        raise RuleViolation("Jahr 2000 bis 2100.")
    if month is not None and not 1 <= month <= 12:
        raise RuleViolation("Monat 1 bis 12.")


class ReportingManager:
    def __init__(self, context: Context):
        self.context = context
        self._archive = ArchiveAccess(context)
        self._invoices = InvoiceAccess(context)
        self._master = MasterDataAccess(context)
        self._shifts = ShiftAccess(context)

    def _approved_months(self, year: int) -> tuple[dict[int, list[reporting.MonthFigures]], dict[int, str]]:
        """(Anstellung → Kennzahlen der freigegebenen Monate des Jahres, Anstellung → Name)."""
        by_employment: dict[int, list[reporting.MonthFigures]] = {}
        names: dict[int, str] = {}
        for s in self._archive.list_approved_statements(year):
            by_employment.setdefault(s.employment_id, []).append(reporting.read_month(s.snapshot, LABELS, s.version))
            names[s.employment_id] = s.assistant_name
        return by_employment, names

    @staticmethod
    def _summaries(year: int, approved: dict[int, list[reporting.MonthFigures]],
                   names: dict[int, str]) -> dict[int, InvoiceSummary]:
        """IVR-01: pro Monat mit freigegebenen Abrechnungen die Werte fürs Formular (Total nach Formel B)."""
        months = sorted({m.month for ms in approved.values() for m in ms})
        statements = [(names[e], m) for e, ms in approved.items() for m in ms]
        return {month: reporting.compile_invoice(year, month, statements) for month in months}

    def _invoice_rows(self, year: int, approved: dict[int, list[reporting.MonthFigures]],
                      names: dict[int, str]) -> list[InvoiceRow]:
        summaries = self._summaries(year, approved, names)
        suggested = {month: s.total for month, s in summaries.items()}
        counts = {month: len(s.persons) for month, s in summaries.items()}
        stored = {r.month: r for r in self._invoices.list_invoices(year)}
        today = clock.today()
        last = 12 if year < today.year else (today.month if year == today.year else 0)
        months = sorted(set(range(1, last + 1)) | set(suggested) | set(stored))
        return [self._row(year, month, suggested.get(month), counts.get(month, 0), stored.get(month))
                for month in months]

    @staticmethod
    def _row(year: int, month: int, suggested: Decimal | None, approved: int,
             record: InvoiceRecord | None) -> InvoiceRow:
        if record is None:
            return InvoiceRow(year, month, suggested, approved)
        return InvoiceRow(year, month, suggested, approved, record.submitted_on, record.submitted_amount,
                          record.received_on, record.received_amount, record.remark, stored=True)

    # --- Use Cases ---------------------------------------------------------------------------------

    def show_reports(self, year: int) -> ReportsView:
        """AUS-01 bis AUS-03 pro Anstellung und IVR-05 pro Monat für das Kalenderjahr."""
        self.context.require_administration()
        _check_period(year)
        approved, names = self._approved_months(year)
        employments = [EmploymentYear(e, names[e], reporting.summarize_year(year, months))
                       for e, months in approved.items()]
        employments.sort(key=lambda e: e.name)
        invoices = reporting.summarize_invoices(self._invoice_rows(year, approved, names))
        return ReportsView(year, year - 1, year + 1, invoices, employments, clock.today())

    def show_invoice(self, year: int, month: int) -> InvoiceRow:
        """IVR-05: Status der IV-Rechnung eines Monats; vorgeschlagen wird das Total nach dem Formular (IVR-01)."""
        self.context.require_administration()
        _check_period(year, month)
        approved, names = self._approved_months(year)
        summary = self._summaries(year, approved, names).get(month)
        return self._row(year, month, summary.total if summary else None, len(summary.persons) if summary else 0,
                         self._invoices.get_invoice(year, month))

    def show_invoice_form(self, year: int, month: int) -> InvoiceFormView:
        """IVR-01: Werte für das Online-Formular 318.536 aus den freigegebenen Abrechnungen des Monats, summiert
        über alle Assistenzpersonen; dazu die Anstellungen mit Einsätzen, deren Monat noch nicht freigegeben ist."""
        self.context.require_administration()
        _check_period(year, month)
        approved, names = self._approved_months(year)
        summary = self._summaries(year, approved, names).get(month) or reporting.compile_invoice(year, month, [])
        employments = self._master.list_employments(self.context.tenant_id)
        states = self._shifts.list_month_summaries([e.id for e in employments], [(year, month)])
        done = {e for e, ms in approved.items() if any(m.month == month for m in ms)}
        not_approved = sorted(e.full_name for e in employments
                              if e.id not in done and (st := states.get((e.id, year, month))) is not None
                              and (st.hours or st.nights or st.status != "open"))
        return InvoiceFormView(summary, not_approved, format_month_label(year, month))

    def create_supporting_documents(self, year: int, month: int) -> SupportingDocuments:
        """IVR-04: Belegpaket für den Upload: die archivierten Lohnabrechnungen «IV» (DOS-05) aller freigegebenen
        Abrechnungen des Monats, unverändert in einem ZIP (Entscheid 14.12.2026)."""
        self.context.require_administration()
        _check_period(year, month)
        statements = [s for s in self._archive.list_approved_statements(year) if s.month == month]
        if not statements:
            raise RuleViolation(f"Für {format_month_label(year, month)} ist noch keine Abrechnung freigegeben.")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for s in sorted(statements, key=lambda s: s.assistant_name):
                archive.writestr(dossier.build_file_name(s.snapshot, "disability_insurance"),
                                 self._archive.open_document(s.version_id, "disability_insurance"))
        return SupportingDocuments(buffer.getvalue(), f"{year}-{month:02d}_belege_iv.zip", len(statements))

    def show_annual_declaration(self, year: int) -> DeclarationView:
        """AUS-04: Lohnsummen pro Person für Ausgleichskasse, Unfall- und Taggeldversicherer und Vorsorgeeinrichtung
        sowie Jahresabgleich Akonto vs. effektiv pro Beitragsart, aus den freigegebenen Monaten des Kalenderjahres."""
        self.context.require_administration()
        _check_period(year)
        approved, names = self._approved_months(year)
        statements = [(names[e], m) for e, ms in approved.items() for m in ms]
        declaration = reporting.compile_annual_declaration(year, statements, dossier.CONTRIBUTION_LABELS)
        employments = self._master.list_employments(self.context.tenant_id)
        periods = [(year, month) for month in range(1, 13)]
        states = self._shifts.list_month_summaries([e.id for e in employments], periods)
        done = {(e, m.month) for e, ms in approved.items() for m in ms}
        not_approved = [f"{e.full_name}: {format_month_label(y, month)}"
                        for e in sorted(employments, key=lambda e: e.full_name) for y, month in periods
                        if (e.id, month) not in done and (st := states.get((e.id, y, month))) is not None
                        and (st.hours or st.nights or st.status != "open")]
        settings = self._master.get_tenant_settings(clock.today())
        tenant = f"{settings.tenant.first_name} {settings.tenant.last_name}"
        return DeclarationView(year, year - 1, year + 1, tenant, declaration, settings.employer, not_approved,
                               clock.today())

    def create_annual_declaration_document(self, year: int) -> bytes:
        """AUS-04: Jahresdeklaration als PDF (A4 quer) zum Ausfüllen der Formulare der Versicherer."""
        return render_template_pdf("verwaltung/deklaration_pdf.html", {"ansicht": self.show_annual_declaration(year)})

    def show_salary_certificate(self, year: int, employment_id: int) -> CertificateView:
        """AUS-02: Werte für den Lohnausweis einer Anstellung nach Ziffern des Formulars 11; ohne freigegebenen Monat
        im Jahr bzw. für eine fremde Anstellung `NotFound`."""
        self.context.require_administration()
        _check_period(year)
        approved, names = self._approved_months(year)
        if employment_id not in approved:
            raise NotFound
        c = reporting.summarize_year(year, approved[employment_id]).certificate
        settings = self._master.get_tenant_settings(clock.today())
        return CertificateView(year, names[employment_id], c, self._master.get_assistant_details(employment_id),
                               get_month_bounds(year, c.first_month)[0],
                               get_month_bounds(year, c.last_month)[1], settings.employer,
                               f"{settings.tenant.first_name} {settings.tenant.last_name}", clock.today())

    def create_salary_certificate_document(self, year: int, employment_id: int) -> bytes:
        """AUS-02: Eintragshilfe für den Lohnausweis als PDF (A4 hoch)."""
        return render_template_pdf("verwaltung/lohnausweis_pdf.html",
                                   {"ansicht": self.show_salary_certificate(year, employment_id)})

    def create_salary_declaration(self, year: int) -> SupportingDocuments:
        """AUS-02: Lohnausweise aller Assistenzpersonen mit freigegebenen Monaten im Jahr als XML für den Upload in
        eLohnausweis SSK; ohne Arbeitgeber bzw. ohne freigegebenen Monat `RuleViolation`."""
        self.context.require_administration()
        _check_period(year)
        approved, names = self._approved_months(year)
        if not approved:
            raise RuleViolation(f"Im Jahr {year} ist noch kein Monat freigegeben.")
        employer = self._master.get_tenant_settings(clock.today()).employer
        if employer is None:
            raise RuleViolation("Zuerst den Arbeitgeber erfassen (Einstellungen).")
        entries = []
        for employment_id in sorted(approved, key=lambda e: names[e]):
            view = self.show_salary_certificate(year, employment_id)
            p, c = view.assistant, view.certificate
            entries.append(salary_declaration.CertificateEntry(
                p.first_name, p.last_name, c.ahv_number or p.ahv_number, p.date_of_birth,
                salary_declaration.Address(p.street, p.postcode_city), view.period_from, view.period_to,
                c.gross_rounded, c.contributions, c.occupational_pension, c.net))
        company = salary_declaration.CompanyEntry(f"{employer.first_name} {employer.last_name}",
                                                  salary_declaration.Address(employer.street, employer.postcode_city),
                                                  employer.contact_person, employer.phone)
        content = salary_declaration.build_salary_declaration(year, company, entries, clock.now())
        return SupportingDocuments(content, f"{year}_LA_elohnausweis.xml", len(entries))

    def save_invoice(self, year: int, month: int, data: InvoiceInput) -> InvoiceRow:
        """IVR-05: Eingereicht (Datum, Betrag) und erhalten (Datum, Betrag) von Hand; die Differenz rechnet die App.
        Ganz leer entfernt den Eintrag."""
        self.context.require_administration()
        _check_period(year, month)
        errors: dict[str | None, list[str]] = {}
        today = clock.today()
        for name in ("submitted_amount", "received_amount"):
            value = getattr(data, name)
            if value is not None and value < 0:
                errors.setdefault(name, []).append("Der Betrag darf nicht negativ sein.")
        for name in ("submitted_on", "received_on"):
            value = getattr(data, name)
            if value is not None and value > today:
                errors.setdefault(name, []).append("Das Datum darf nicht in der Zukunft liegen.")
        if data.submitted_on and data.received_on and data.received_on < data.submitted_on:
            errors.setdefault("received_on", []).append("Erhalten kann nicht vor dem Einreichen liegen.")
        if (data.received_on or data.received_amount is not None) and not (
                data.submitted_on or data.submitted_amount is not None):
            errors.setdefault(None, []).append(
                f"Für {format_month_label(year, month)} zuerst «eingereicht» erfassen.")
        if errors:
            raise InvalidInput(errors)
        with transaction.atomic():
            before = self.show_invoice(year, month)
            self._invoices.save_invoice(InvoiceRecord(year, month, data.submitted_on, data.submitted_amount,
                                                      data.received_on, data.received_amount, data.remark.strip()))
            after = self.show_invoice(year, month)
            self._lock_with_invoice(before.status != "open", after.status != "open", year, month)
        return after

    # --- Nicht fakturierte Nächte (IVR-02) -----------------------------------------------------------

    def _lock_with_invoice(self, was_submitted: bool, submitted: bool, year: int, month: int) -> None:
        """Beim Einreichen alle Nächte festhalten; Einreichen zurückgenommen = wieder offen. Spätere Änderungen an
        der Rechnung (z. B. erhalten) lassen wieder geöffnete Angaben offen."""
        record = self._invoices.get_uninvoiced_nights(year, month)
        if submitted and not was_submitted:
            self._store_nights(record, lock=True)
        elif not submitted and record.locked_reasons is not None:
            self._store_nights(record, lock=False)

    def _store_nights(self, record: UninvoicedNightsRecord, *, lock: bool) -> None:
        nights = self._assign_nights(record)
        locked = {n.day.day: n.reason.key for n in nights if n.reason} if lock else None
        self._invoices.save_uninvoiced_nights(replace(record, locked_reasons=locked))

    def _assign_nights(self, record: UninvoicedNightsRecord) -> list[reporting.UninvoicedNight]:
        """Aktueller Stand aus Aufenthalten (HE), erfassten Nachtwachen und den Änderungen von Hand."""
        first, last = get_month_bounds(record.year, record.month)
        end = last + timedelta(days=1)
        basis = HelplessnessAllowanceAccess(self.context).load_calculation_basis(first, end)
        locations = {o.id: ha_engine.Location(o.id, o.name, o.category) for o in basis.locations}
        default = next(locations[o.id] for o in basis.locations if o.default)
        stays = [ha_engine.Stay(s.start, s.end, locations[s.location_id], s.id) for s in basis.stays]
        # Kategorie des Orts, nicht der Nacht: Spital ohne Bestätigung bleibt Spital
        categories = {n.day: n.location.category for n in ha_engine.assign_nights(first, end, stays, default)}
        recorded = {n.day for n in PlanningAccess(self.context).list_recorded_nights(first, end)}
        return reporting.assign_night_reasons(categories, recorded, record.reasons)

    def show_uninvoiced_nights(self, year: int, month: int) -> UninvoicedNightsView:
        """IVR-02: Gründe der nicht fakturierten Nächte, vorausgefüllt; eingereicht = festgehaltener Stand."""
        self.context.require_administration()
        _check_period(year, month)
        record = self._invoices.get_uninvoiced_nights(year, month)
        nights = self._assign_nights(record)
        locked = record.locked_reasons
        if locked is not None:
            nights = [replace(n, reason=reporting.REASON_BY_KEY[locked[n.day.day]] if n.day.day in locked else None)
                      for n in nights]
        recording_from = self._master.get_tenant(self.context.tenant_id).helplessness_allowance_recording_from
        return UninvoicedNightsView(
            nights, reporting.count_night_reasons(nights), record.other_reason, locked is not None,
            self.show_invoice(year, month).status != "open",
            recording_from is not None and get_month_bounds(year, month)[0] < recording_from)

    def save_uninvoiced_nights(self, year: int, month: int, reasons: dict[int, str],
                               other_reason: str = "") -> UninvoicedNightsView:
        """IVR-02: Gründe von Hand ändern; gespeichert wird nur, was vom Vorschlag abweicht. Ist die Rechnung schon
        eingereicht (wieder geöffnet), sperrt das Speichern die Angaben wieder."""
        view = self.show_uninvoiced_nights(year, month)
        if view.locked:
            raise RuleViolation("Die IV-Rechnung ist eingereicht; die Nächte zuerst wieder öffnen.")
        if any(r not in reporting.REASON_BY_KEY for r in reasons.values()):
            raise RuleViolation("Unbekannter Grund.")
        open_nights = {n.day.day: n.suggestion for n in view.nights if n.reason}
        changes = {d: r for d, r in reasons.items() if d in open_nights and r != open_nights[d]}
        other_reason = other_reason.strip()
        if reporting.OTHER_REASON not in changes.values():
            other_reason = ""
        elif not other_reason:
            raise RuleViolation("Bitte «Andere Gründe» begründen.")
        with transaction.atomic():
            self._store_nights(UninvoicedNightsRecord(year, month, changes, other_reason), lock=view.submitted)
        return self.show_uninvoiced_nights(year, month)

    def reopen_uninvoiced_nights(self, year: int, month: int) -> None:
        """IVR-02: Angaben einer eingereichten Rechnung wieder öffnen (Entscheid 17.12.2026); sie folgen danach
        wieder den aktuellen Aufenthalten und Nachtwachen. Die Rechnung selbst bleibt eingereicht."""
        self.context.require_administration()
        _check_period(year, month)
        record = self._invoices.get_uninvoiced_nights(year, month)
        if record.locked_reasons is None:
            raise RuleViolation("Die Nächte sind bereits offen.")
        self._store_nights(record, lock=False)
