"""NFA-07 MasterDataAccess: Stammdaten von Mandanten und Anstellungen als Datenklassen (STA-*, MAN-01 bis MAN-03).

Jeder Zugriff ist an einen `Context` gebunden und filtert selbst (MAN-14): Verwaltung und Angehörige lesen
ihre zugeordneten Mandanten, Anstellungen nur die Verwaltung des Mandanten und die Assistenzperson selbst.
Fremde Datensätze gibt es nicht (`NotFound`).
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Callable

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import transaction
from django.db.models import ProtectedError, Q
from django.forms.models import model_to_dict

from storage.time_recording import models as db_recording
from storage.helplessness_allowance import models as db_ha
from storage.master_data import models as db_master
from utilities.email_addresses import is_placeholder_email
from utilities.errors import InvalidInput, NotFound, RuleViolation
from utilities.periods import get_month_bounds
from utilities.security import Context

#: Beitragsarten (englisch, Glossar) → Feldname im Modell
CONTRIBUTION_KINDS = {
    "oasi_di_eo": "oasi_di_eo",
    "ui": "ui",
    "administrative_costs": "administrative_costs",
    "family_allowance": "family_allowance",
    "daily_allowance": "daily_allowance",
    "oa": "oa",
    "noa": "noa",
    "occupational_pension": "occupational_pension",
}


@dataclass(frozen=True)
class Tenant:
    id: int
    first_name: str
    last_name: str
    legal_representative: str
    iban: str
    decision_number: str
    helplessness_allowance_from: date | None
    helplessness_allowance_until: date | None
    active: bool
    abbreviation: str = ""  # PLA-08
    #: HE-14: erster Tag des ersten Quartals, das in der App erfasst wird (None = keine Einschränkung)
    helplessness_allowance_recording_from: date | None = None

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


@dataclass(frozen=True)
class TenantName:
    """SEC-07: Mandant im Systembereich ohne Freischaltung (keine weiteren Daten)."""

    id: int
    first_name: str
    last_name: str
    active: bool
    has_administration: bool

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


@dataclass(frozen=True)
class Employment:
    id: int
    tenant_id: int
    tenant_name: str
    assistant_id: int
    first_name: str
    last_name: str
    email: str
    user_id: int | None
    night_shifts: bool
    active: bool
    assistant_active: bool = True
    abbreviation: str = ""  # PLA-08: Kürzel der Assistenzperson bei diesem Mandanten
    recording_from: date | None = None  # ERF-17: «Erfassung ab» des Mandanten

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"

    @property
    def placeholder_email(self) -> bool:
        """SEC-11: Adresse noch nicht bekannt; die App verschickt nichts dorthin."""
        return is_placeholder_email(self.email)


@dataclass(frozen=True)
class AssistantDetails:
    """Personendaten der Assistenzperson für Lohnabrechnung und Dossier (nur Verwaltung, MAN-04)."""

    first_name: str
    last_name: str
    street: str
    postcode_city: str
    ahv_number: str
    iban: str
    canton: str
    settlement_procedure: str
    date_of_birth: date | None = None


@dataclass(frozen=True)
class Employer:
    first_name: str
    last_name: str
    street: str
    postcode_city: str
    place_of_issue: str
    #: AUS-04: Empfänger der Jahresdeklaration (leer = nicht erfasst)
    compensation_office: str = ""
    compensation_office_number: str = ""
    insurer: str = ""
    insurer_number: str = ""
    pension_fund: str = ""
    pension_fund_number: str = ""
    #: AUS-02: Kontakt für Rückfragen zum Lohnausweis
    contact_person: str = ""
    phone: str = ""


@dataclass(frozen=True)
class WageRate:
    valid_from: date
    hourly_wage: Decimal
    night_rate: Decimal
    holiday_pay: Decimal
    qualification: str  # gespeicherter Wert: "standard" | "special"
    qualification_label: str


@dataclass(frozen=True)
class ContributionRates:
    """STA-04: Gesamtsätze (AN + AG) pro Beitragsart (`CONTRIBUTION_KINDS`)."""

    valid_from: date
    totals: dict[str, Decimal]
    daily_allowance_base_share: Decimal
    occupational_pension_method: str  # gespeicherter Wert: "invoice" | "gross"


@dataclass(frozen=True)
class CostSplit:
    """STA-10: AN-Anteil in Prozent pro Beitragsart; Standard gemäss Arbeitsvertrag, wenn nichts erfasst ist."""

    noa_insured: bool
    occupational_pension_insured: bool
    employee_percent: dict[str, Decimal]
    daily_allowance_insured: bool = True  # STA-10: KTV pro Person aktivierbar (Entscheid 14.12.2026)

    def employee_share(self, kind: str) -> Decimal:
        """AN-Anteil als Bruchteil (0–1)."""
        return self.employee_percent[kind] / Decimal("100")

    @property
    def rows(self) -> list[tuple[str, Decimal, Decimal]]:
        """(Beschriftung, AN-Anteil %, AG-Anteil %) pro Beitragsart in der Reihenfolge des Formulars."""
        return [(label, self.employee_percent[kind], Decimal("100") - self.employee_percent[kind])
                for kind, label, _ in db_master.CostSplit.KINDS]


@dataclass(frozen=True)
class DisabilityInsuranceRates:
    """STA-05: IV-Ansätze, für alle Mandanten gleich."""

    valid_from: date
    hour_standard: Decimal
    hour_special: Decimal
    night: Decimal
    id: int | None = None


@dataclass(frozen=True)
class MonthRates:
    """Alle am Monatsende gültigen Grundlagen der Abrechnung einer Anstellung (BER-11)."""

    employment: Employment
    year: int
    month: int
    employer: Employer | None
    wage_rate: WageRate | None
    contribution_rates: ContributionRates | None
    cost_split: CostSplit
    di_rates: DisabilityInsuranceRates | None
    #: BER-14: Quartalsbeitrag BV (AN + AG); geschätzt = letzter bekannter, weil für das Quartal keiner erfasst ist
    occupational_pension_quarter: Decimal
    occupational_pension_estimated: bool
    #: STA-07: deklarierter Jahreslohn für die Akontobeiträge, None wenn nicht erfasst
    provisional_annual_wage: Decimal | None
    missing: tuple[str, ...] = field(default=())


def _tenant(m: db_master.InsuredPerson) -> Tenant:
    return Tenant(m.pk, m.first_name, m.name, m.legal_representative, m.iban, m.decision_number, m.helplessness_allowance_from,
                  m.helplessness_allowance_until, m.active, m.abbreviation, m.helplessness_allowance_recording_from)


def _employment(a: db_master.Employment) -> Employment:
    p = a.assistant
    return Employment(a.pk, a.insured_person_id, str(a.insured_person), p.pk, p.first_name, p.name, p.email, p.user_id,
                      a.night_shifts, a.active, p.active, a.abbreviation, a.insured_person.recording_from)


# --- Stammdaten bearbeiten (MAN-16) ----------------------------------------------------------------

@dataclass(frozen=True)
class RecordKind:
    """Datenart der generischen Bearbeiten-Seite: Modell, Ebene, Elternfeld und Abfrage über den Eltern-Datensatz.
    Einzelobjekte (`single`) gibt es pro Eltern genau einmal; Listen (`query`) sind löschbar."""

    model: type
    level: str  # "tenant", "employment" oder "global" (für alle Mandanten, nur Systemadministrator)
    parent_field: str | None = None
    single: Callable | None = None
    query: Callable | None = None
    #: neue Version mit den Werten der neuesten bisherigen vorbelegen (ohne «gültig ab»), damit z. B. ein
    #: ausgeschalteter Schalter beim Erfassen einer neuen Version nicht stillschweigend auf den Standard springt
    prefill_from_latest: bool = False


RECORD_KINDS = {
    "insured_person": RecordKind(db_master.InsuredPerson, "tenant", single=lambda m: m),
    "employer": RecordKind(db_master.Employer, "tenant", "insured_person",
                              single=lambda m: db_master.Employer.objects.filter(insured_person=m).first()),
    "contribution_rates": RecordKind(db_master.ContributionRates, "tenant", "insured_person", query=lambda m: m.contribution_rates.all()),
    "location": RecordKind(db_ha.Location, "tenant", "insured_person", query=lambda m: m.locations.filter(standard=False)),
    "helplessness_allowance_rate": RecordKind(db_ha.HelplessnessAllowanceRate, "tenant", "insured_person", query=lambda m: m.rates.all()),
    "employment": RecordKind(db_master.Employment, "employment", single=lambda a: a),
    "assistant": RecordKind(db_master.Assistant, "employment", single=lambda a: a.assistant),
    "wage_rate": RecordKind(db_master.WageRate, "employment", "employment", query=lambda a: a.wage_rates.all()),
    "cost_split": RecordKind(db_master.CostSplit, "employment", "employment", query=lambda a: a.cost_splits.all(),
                             prefill_from_latest=True),
    "occupational_pension": RecordKind(db_master.PensionContribution, "employment", "employment", query=lambda a: a.pension_contributions.all()),
    "provisional_annual_wage": RecordKind(db_master.ProvisionalAnnualWage, "employment", "employment", query=lambda a: a.provisional_annual_wages.all()),
    "disability_insurance_rates": RecordKind(db_master.DisabilityInsuranceRates, "global", query=lambda _: db_master.DisabilityInsuranceRates.objects.all()),
}

#: Datenarten der Personen und Mandanten; Schlüssel wie in `RECORD_KINDS`.
#: Angehörige bearbeitet die Verwaltung über die Zuordnungen, deshalb steht «relative» nicht in `RECORD_KINDS`.
KIND_TENANT, KIND_ASSISTANT, KIND_RELATIVE = "insured_person", "assistant", "relative"
#: MAN-18: endgültig löschbar (Mandant, Assistenzperson, angehörige Person)
DELETABLE_KINDS = (KIND_TENANT, KIND_ASSISTANT, KIND_RELATIVE)


@dataclass(frozen=True)
class RecordValues:
    id: int | None  # None = neu
    values: dict


@dataclass(frozen=True)
class PersonOption:
    id: int
    name: str


@dataclass(frozen=True)
class AssignmentRecord:
    id: int
    relative_id: int
    first_name: str
    last_name: str
    email: str
    user_id: int | None
    relationship: str
    administration: bool
    active: bool = True
    last_login: datetime | None = None
    relationship_label: str = ""

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"

    @property
    def placeholder_email(self) -> bool:
        """SEC-11: Adresse noch nicht bekannt; die App verschickt nichts dorthin."""
        return is_placeholder_email(self.email)


@dataclass(frozen=True)
class TenantDataStatus:
    """Was dem Mandanten am Stichtag fehlt (MAN-12)."""

    has_employer: bool
    has_active_employments: bool
    has_contribution_rates: bool
    has_di_rates: bool
    employments_without_wage_rate: tuple[tuple[int, str], ...]


@dataclass(frozen=True)
class VersionEntry:
    """Stand einer Liste mit Gültigkeit (Vertragsansätze, Kostenaufteilungen, Beitragssätze)."""

    id: int
    valid_from: date


@dataclass(frozen=True)
class WageRateEntry:
    id: int
    valid_from: date
    hourly_wage: Decimal
    night_rate: Decimal


@dataclass(frozen=True)
class PensionContributionEntry:
    id: int
    year: int
    quarter: int
    amount: Decimal


@dataclass(frozen=True)
class AdvancePaymentEntry:
    id: int
    year: int
    annual_wage: Decimal


@dataclass(frozen=True)
class EmploymentOverview:
    """MAN-13: Vertrag, Versicherung, BV und Akonto einer Anstellung an einem Stichtag (nur Verwaltung)."""

    employment: Employment
    wage_rate: WageRate | None
    wage_rates: tuple[WageRateEntry, ...]
    cost_split: CostSplit
    cost_split_stored: bool
    cost_splits: tuple[VersionEntry, ...]
    pension_contributions: tuple[PensionContributionEntry, ...]
    pension_quarter: Decimal
    pension_estimated: bool
    advance_payments: tuple[AdvancePaymentEntry, ...]


@dataclass(frozen=True)
class TenantSettings:
    """MAN-13: Einstellungen des Mandanten an einem Stichtag."""

    tenant: Tenant
    employer: Employer | None
    contribution_rates: ContributionRates | None
    contribution_rate_versions: tuple[VersionEntry, ...]
    di_rates: DisabilityInsuranceRates | None


@dataclass(frozen=True)
class AssistantEntry:
    """MAN-15: Assistenzperson mit ihren Anstellungen (Systembereich)."""

    id: int
    full_name: str
    active: bool
    employments: tuple[Employment, ...]


@dataclass(frozen=True)
class RelativeEntry:
    """MAN-15: angehörige Person mit ihren Mandanten (Systembereich)."""

    id: int
    full_name: str
    email: str
    active: bool
    tenants: tuple[Tenant, ...]


def _wage_rate(v: db_master.WageRate) -> WageRate:
    return WageRate(v.valid_from, v.hourly_wage, v.night_rate, v.holiday_pay, v.qualification,
                    v.get_qualification_display())


def _contribution_rates(s: db_master.ContributionRates) -> ContributionRates:
    return ContributionRates(s.valid_from, {kind: getattr(s, f) for kind, f in CONTRIBUTION_KINDS.items()},
                             s.daily_allowance_base_share, s.occupational_pension_method)


def _cost_split(k: db_master.CostSplit) -> CostSplit:
    return CostSplit(k.noa_insured, k.occupational_pension_insured,
                     {kind: getattr(k, f"employee_{f}") for kind, f in CONTRIBUTION_KINDS.items()},
                     k.daily_allowance_insured)


def _di_rates(di: db_master.DisabilityInsuranceRates) -> DisabilityInsuranceRates:
    return DisabilityInsuranceRates(di.valid_from, di.hour_standard, di.hour_special, di.night, di.pk)


def _employer(employer: db_master.Employer) -> Employer:
    return Employer(employer.first_name, employer.name, employer.street, employer.postcode_city, employer.place_of_issue,
                    employer.compensation_office, employer.compensation_office_number, employer.insurer,
                    employer.insurer_number, employer.pension_fund, employer.pension_fund_number,
                    employer.contact_person, employer.phone)


def _invalid(e: ValidationError) -> InvalidInput:
    return InvalidInput({None if k == NON_FIELD_ERRORS else k: v for k, v in e.message_dict.items()})


def _save(obj, exclude=()) -> int:
    try:
        obj.full_clean(exclude=list(exclude))
    except ValidationError as e:
        raise _invalid(e)
    obj.save()
    return obj.pk


class MasterDataAccess:
    def __init__(self, context: Context):
        self.context = context

    # --- Filter (MAN-14) ---------------------------------------------------------------------------

    def _tenants(self):
        return db_master.InsuredPerson.objects.filter(pk__in=self.context.list_readable_tenant_ids())

    def _employments(self):
        administered = self.context.get_administered_scope()
        qs = db_master.Employment.objects.select_related("assistant", "insured_person")
        own = Q(pk__in=self.context.employment_ids)
        if self.context.tenant_id is not None:
            own &= Q(insured_person_id=self.context.tenant_id)
        return qs.filter(Q(insured_person_id__in=administered) | own)

    # --- Leseverben --------------------------------------------------------------------------------

    def get_tenant(self, tenant_id: int) -> Tenant:
        m = self._tenants().filter(pk=tenant_id).first()
        if m is None:
            raise NotFound
        return _tenant(m)

    def list_tenants(self, active_only: bool = False) -> list[Tenant]:
        qs = self._tenants().filter(active=True) if active_only else self._tenants()
        return [_tenant(m) for m in qs]

    def get_employment(self, employment_id: int) -> Employment:
        a = self._employments().filter(pk=employment_id).first()
        if a is None:
            raise NotFound
        return _employment(a)

    def list_employments(self, tenant_id: int | None = None, active_only: bool = False) -> list[Employment]:
        qs = self._employments()
        if tenant_id is not None:
            qs = qs.filter(insured_person_id=tenant_id)
        if active_only:
            qs = qs.filter(active=True, assistant__active=True)
        return [_employment(a) for a in qs.order_by("assistant__name", "assistant__first_name", "insured_person_id")]

    def get_assistant_details(self, employment_id: int) -> AssistantDetails:
        a = self._employments().filter(pk=employment_id).first()
        if a is None or not self.context.can_administer(a.insured_person_id):
            raise NotFound
        p = a.assistant
        return AssistantDetails(p.first_name, p.name, p.street, p.postcode_city, p.ahv_number, p.iban, p.canton,
                                p.settlement_procedure, p.date_of_birth)

    def load_rates_for_month(self, employment_id: int, year: int, month: int) -> MonthRates:
        """Grundlagen der Abrechnung mit den am Monatsende gültigen Ansätzen (BER-11).

        Fehlende Grundlagen stehen in `missing` (Bezeichnungen für die Meldung an die Verwaltung).
        """
        a = self._employments().filter(pk=employment_id).first()
        if a is None or not self.context.can_administer(a.insured_person_id):
            raise NotFound  # Lohngrundlagen sieht nur die Verwaltung (MAN-04)
        reference_date = get_month_bounds(year, month)[1]
        tenant = a.insured_person
        employer = getattr(tenant, "employer", None)
        wage_rate = a.wage_rates.get_valid_on(reference_date)
        rates = tenant.contribution_rates.get_valid_on(reference_date)
        di = db_master.DisabilityInsuranceRates.objects.get_valid_on(reference_date)
        cost_split = db_master.CostSplit.get_for(a, reference_date)
        pension_quarter, estimated = db_master.PensionContribution.get_for_month(a, year, month)
        provisional_wage = db_master.ProvisionalAnnualWage.objects.filter(employment=a, year=year).first()
        return MonthRates(
            employment=_employment(a), year=year, month=month,
            employer=employer and _employer(employer), wage_rate=wage_rate and _wage_rate(wage_rate),
            contribution_rates=rates and _contribution_rates(rates), cost_split=_cost_split(cost_split),
            di_rates=di and _di_rates(di),
            occupational_pension_quarter=pension_quarter, occupational_pension_estimated=estimated,
            provisional_annual_wage=provisional_wage.annual_wage if provisional_wage else None,
            missing=tuple(n for n, v in [("Arbeitgeber", employer), ("Vertragsansatz", wage_rate),
                                         ("Beitragssätze", rates), ("IV-Ansätze", di)] if v is None),
        )

    def list_own_employments(self) -> list[Employment]:
        """MAN-03/06/07: aktive Anstellungen der angemeldeten Assistenzperson; ohne Profil `NotFound`."""
        person = db_master.Assistant.objects.filter(user_id=self.context.user_id).first()
        if self.context.user_id is None or person is None:
            raise NotFound
        return [_employment(a) for a in person.employments.filter(active=True).select_related("insured_person", "assistant")]

    def list_administered_tenants(self, active_only: bool = False) -> list[Tenant]:
        """MAN-11: Mandanten mit Verwaltungsrecht (Systemadministrator: die freigeschalteten, SEC-07)."""
        qs = db_master.InsuredPerson.objects.filter(pk__in=self.context.get_administered_scope())
        return [_tenant(m) for m in (qs.filter(active=True) if active_only else qs)]

    def get_di_rates(self, day: date) -> DisabilityInsuranceRates | None:
        di = db_master.DisabilityInsuranceRates.objects.get_valid_on(day)
        return di and _di_rates(di)

    def list_di_rates(self) -> list[DisabilityInsuranceRates]:
        """STA-05: alle IV-Ansätze, neueste zuerst (global, nur Systemadministrator)."""
        self.context.require_system_administrator()
        return [_di_rates(di) for di in db_master.DisabilityInsuranceRates.objects.all()]

    def get_employment_overview(self, employment_id: int, day: date) -> EmploymentOverview:
        a = self._employments().filter(pk=employment_id).first()
        if a is None or not self.context.can_administer(a.insured_person_id):
            raise NotFound  # Vertrag und Versicherung sieht nur die Verwaltung (MAN-04)
        wage_rate = a.wage_rates.get_valid_on(day)
        pension_quarter, estimated = db_master.PensionContribution.get_for_month(a, day.year, day.month)
        return EmploymentOverview(
            employment=_employment(a), wage_rate=wage_rate and _wage_rate(wage_rate),
            wage_rates=tuple(WageRateEntry(v.pk, v.valid_from, v.hourly_wage, v.night_rate)
                             for v in a.wage_rates.all()),
            cost_split=_cost_split(db_master.CostSplit.get_for(a, day)), cost_split_stored=a.cost_splits.exists(),
            cost_splits=tuple(VersionEntry(k.pk, k.valid_from) for k in a.cost_splits.all()),
            pension_contributions=tuple(PensionContributionEntry(b.pk, b.year, b.quarter, b.amount)
                                        for b in a.pension_contributions.all()),
            pension_quarter=pension_quarter, pension_estimated=estimated,
            advance_payments=tuple(AdvancePaymentEntry(x.pk, x.year, x.annual_wage) for x in a.provisional_annual_wages.all()))

    def get_tenant_settings(self, day: date) -> TenantSettings:
        m = self._tenant_record()
        employer = db_master.Employer.objects.filter(insured_person=m).first()
        rates = m.contribution_rates.get_valid_on(day)
        return TenantSettings(
            tenant=_tenant(m), employer=employer and _employer(employer),
            contribution_rates=rates and _contribution_rates(rates),
            contribution_rate_versions=tuple(VersionEntry(s.pk, s.valid_from) for s in m.contribution_rates.all()),
            di_rates=self.get_di_rates(day))

    def list_assignments(self) -> list[AssignmentRecord]:
        """MAN-13: Angehörige des Mandanten, Verwaltungen zuerst."""
        labels = dict(db_master.Assignment.RELATIONSHIPS)
        qs = self._assignments().select_related("relative__user").order_by("-administration", "relative__name")
        return [AssignmentRecord(z.pk, z.relative.pk, z.relative.first_name, z.relative.name,
                                 z.relative.email, z.relative.user_id, z.relationship, z.administration,
                                 z.relative.active,
                                 z.relative.user.last_login if z.relative.user else None,
                                 labels.get(z.relationship, z.relationship))
                for z in qs]

    def list_assistants(self) -> list[AssistantEntry]:
        """MAN-15: alle Assistenzpersonen mit Anstellungen (nur Systemadministrator)."""
        self.context.require_system_administrator()
        qs = db_master.Assistant.objects.prefetch_related("employments__insured_person").order_by("-active", "name")
        return [AssistantEntry(p.pk, str(p), p.active, tuple(_employment(a) for a in p.employments.all()))
                for p in qs]

    def list_relatives(self) -> list[RelativeEntry]:
        """MAN-15: alle angehörigen Personen mit ihren Mandanten (nur Systemadministrator)."""
        self.context.require_system_administrator()
        qs = db_master.Relative.objects.prefetch_related("assignments__insured_person").order_by("-active", "name", "first_name")
        return [RelativeEntry(p.pk, str(p), p.email, p.active, tuple(_tenant(z.insured_person) for z in p.assignments.all()))
                for p in qs]

    def list_all_tenants(self) -> list[TenantName]:
        """MAN-15, SEC-07: alle Mandanten nur mit Namen, Status und ob eine Verwaltung zugeordnet ist (nur
        Systemadministrator, ohne Freischaltung)."""
        self.context.require_system_administrator()
        administered = set(db_master.Assignment.objects.filter(administration=True, relative__active=True)
                           .values_list("insured_person_id", flat=True))
        return [TenantName(m.pk, m.first_name, m.name, m.active, m.pk in administered)
                for m in db_master.InsuredPerson.objects.order_by("-active", "name", "first_name")]

    def assign_first_administration(self, tenant_id: int, values: dict, relationship: str) -> tuple[int, int]:
        """SEC-07 f): Der Systemadministrator ordnet einem Mandanten ohne Verwaltung die erste Verwaltung zu,
        ohne Freischaltung. Eine bekannte E-Mail verknüpft die bestehende angehörige Person.
        Liefert (Person, Zuordnung)."""
        self.context.require_system_administrator()
        tenant = db_master.InsuredPerson.objects.filter(pk=tenant_id).first()
        if tenant is None:
            raise NotFound
        if tenant.assignments.filter(administration=True, relative__active=True).exists():
            raise RuleViolation("Der Mandant hat bereits eine Verwaltung; weitere Personen ordnet diese zu "
                                "(oder der Systemadministrator mit Freischaltung).")
        person = db_master.Relative.objects.filter(email__iexact=values["email"]).first()
        if person is None:
            person = db_master.Relative(**values)
            _save(person, exclude=["user"])
        elif not person.active:
            raise RuleViolation("Diese Person ist gesperrt.")
        assignment, _ = db_master.Assignment.objects.update_or_create(
            relative=person, insured_person=tenant, defaults={"relationship": relationship, "administration": True})
        return person.pk, assignment.pk

    def set_relative_active(self, relative_id: int, active: bool) -> None:
        """MAN-15: angehörige Person aktiv/inaktiv (nur Systemadministrator; das Login folgt beim Abgleich)."""
        self.context.require_system_administrator()
        if not db_master.Relative.objects.filter(pk=relative_id).update(active=active):
            raise NotFound

    # --- Endgültig löschen (MAN-18, nur Systemadministrator) ----------------------------------------

    def count_dependencies(self, kind: str, record_id: int) -> dict[str, int]:
        """Bewegungsdaten, die das Löschen verhindern (`kind`: `DELETABLE_KINDS`)."""
        self.context.require_system_administrator()
        if kind == KIND_TENANT:
            m = db_master.InsuredPerson.objects.filter(pk=record_id).first()
            if m is None:
                raise NotFound
            return {"employments": m.employments.count(), "stays": m.stays.count(),
                    "quarters": m.quarters.count()}
        if kind == KIND_ASSISTANT:
            if not db_master.Assistant.objects.filter(pk=record_id).exists():
                raise NotFound
            return {"shifts": db_recording.Shift.objects.filter(employment__assistant_id=record_id).count(),
                    "months": db_recording.PayrollMonth.objects.filter(employment__assistant_id=record_id).count()}
        if kind == KIND_RELATIVE:
            p = db_master.Relative.objects.filter(pk=record_id).first()
            if p is None:
                raise NotFound
            return {"stays": db_ha.Stay.objects.filter(recorded_by_id=p.user_id).count() if p.user_id else 0}
        raise NotFound

    def delete_record_permanently(self, kind: str, record_id: int) -> None:
        """Löscht samt Stammdaten (Anstellungen, Ansätze, Zuordnungen) und dem Login der Person; ob das erlaubt
        ist, prüft der Manager vorher mit `count_dependencies`."""
        self.count_dependencies(kind, record_id)
        model = {KIND_TENANT: db_master.InsuredPerson, KIND_ASSISTANT: db_master.Assistant, KIND_RELATIVE: db_master.Relative}[kind]
        with transaction.atomic():
            record = model.objects.get(pk=record_id)
            user = getattr(record, "user", None)
            record.delete()
            if user is not None and not user.is_superuser:
                user.delete()

    # --- Schreibverben (nur Verwaltung des Mandanten im Kontext, MAN-16) ----------------------------

    def _tenant_record(self) -> db_master.InsuredPerson:
        self.context.require_administration()
        return db_master.InsuredPerson.objects.get(pk=self.context.tenant_id)

    def _employment_record(self, employment_id: int) -> db_master.Employment:
        self.context.require_administration()
        a = self._employments().filter(pk=employment_id, insured_person_id=self.context.tenant_id).first()
        if a is None:
            raise NotFound
        return a

    def _record(self, kind: str, record_id: int | None, employment_id: int | None):
        k = RECORD_KINDS.get(kind)
        if k is None or (k.level == "employment") != (employment_id is not None):
            raise NotFound
        if k.level == "global":
            self.context.require_system_administrator()
            parent = None
        elif k.level == "employment":
            parent = self._employment_record(employment_id)
        else:
            parent = self._tenant_record()
        obj = None
        if k.single is not None:
            obj = k.single(parent)
        elif record_id is not None:
            obj = k.query(parent).filter(pk=record_id).first()
            if obj is None:
                raise NotFound
        if obj is None:
            obj = k.model(**({k.parent_field: parent} if k.parent_field else {}))
        return k, obj

    def get_record(self, kind: str, record_id: int | None = None, employment_id: int | None = None) -> RecordValues:
        k, obj = self._record(kind, record_id, employment_id)
        values = model_to_dict(obj)
        if obj.pk is None and k.prefill_from_latest:
            parent = self._employment_record(employment_id) if k.level == "employment" else self._tenant_record()
            latest = k.query(parent).order_by("-valid_from").first()
            if latest is not None:
                skip = {"id", "valid_from", k.parent_field}
                values |= {name: value for name, value in model_to_dict(latest).items() if name not in skip}
        return RecordValues(obj.pk, values)

    def list_records(self, kind: str, employment_id: int | None = None) -> list[RecordValues]:
        """Alle Stände einer Datenart mit Liste (z. B. «wage_rate») des Mandanten bzw. der Anstellung (MIG-01)."""
        k = RECORD_KINDS.get(kind)
        if k is None or k.query is None or k.level == "global" or (k.level == "employment") != (employment_id is not None):
            raise NotFound
        parent = self._employment_record(employment_id) if k.level == "employment" else self._tenant_record()
        return [RecordValues(obj.pk, model_to_dict(obj)) for obj in k.query(parent)]

    def save_record(self, kind: str, record_id: int | None, values: dict, employment_id: int | None = None) -> int:
        _, obj = self._record(kind, record_id, employment_id)
        for name, value in values.items():
            setattr(obj, name, value)
        return _save(obj)

    def delete_record(self, kind: str, record_id: int, employment_id: int | None = None) -> None:
        k, obj = self._record(kind, record_id, employment_id)
        if k.query is None or obj.pk is None:
            raise NotFound
        try:
            obj.delete()
        except ProtectedError:
            raise RuleViolation("wird noch verwendet und kann nicht gelöscht werden; stattdessen auf inaktiv setzen.")

    def create_tenant(self, first_name: str, last_name: str, abbreviation: str = "") -> int:
        self.context.require_system_administrator()
        return _save(db_master.InsuredPerson(first_name=first_name, name=last_name, abbreviation=abbreviation))

    def list_taken_abbreviations(self, kind: str, record_id: int | None = None,
                                 employment_id: int | None = None) -> frozenset[str]:
        """PLA-08: vergebene Kürzel derselben Art ohne den Datensatz selbst: Orte und Anstellungen des Mandanten im
        Kontext, betreute Personen der Verwaltung im Kontext."""
        if kind == "location":
            qs = db_ha.Location.objects.filter(insured_person=self._tenant_record())
        elif kind == "employment":
            qs = db_master.Employment.objects.filter(insured_person=self._tenant_record())
            record_id = employment_id if record_id is None else record_id
        elif kind == KIND_TENANT:
            qs = db_master.InsuredPerson.objects.filter(pk__in=self.context.administered_tenant_ids)
            record_id = self.context.tenant_id if record_id is None else record_id
        else:
            raise NotFound
        if record_id is not None:
            qs = qs.exclude(pk=record_id)
        return frozenset(qs.exclude(abbreviation="").values_list("abbreviation", flat=True))

    # --- Personen anstellen und zuordnen (MAN-08) ---------------------------------------------------

    def _foreign_scope(self, qs, relation: str):
        """MAN-08: Systemadministrator (freigeschaltet, SEC-07) alle; Verwaltung nur Personen, die bei eigenen Mandanten
        verknüpft sind."""
        if not self.context.is_system_administrator:
            qs = qs.filter(**{f"{relation}__insured_person__in": self.context.administered_tenant_ids})
        return [PersonOption(p.pk, str(p)) for p in qs.distinct().order_by("name", "first_name")]

    def assistant_email_exists(self, email: str) -> bool:
        self.context.require_administration()
        return db_master.Assistant.objects.filter(email__iexact=email).exists()

    def create_assistant(self, values: dict) -> int:
        self.context.require_administration()
        return _save(db_master.Assistant(**values), exclude=["user"])

    def list_employable_assistants(self) -> list[PersonOption]:
        tenant = self._tenant_record()
        qs = db_master.Assistant.objects.filter(active=True).exclude(employments__insured_person=tenant)
        return self._foreign_scope(qs, "employments")

    def create_employment(self, assistant_id: int, night_shifts: bool) -> int:
        tenant = self._tenant_record()
        return db_master.Employment.objects.create(assistant_id=assistant_id, insured_person=tenant, night_shifts=night_shifts).pk

    def relative_email_exists(self, email: str, exclude_id: int | None = None) -> bool:
        self.context.require_administration()
        return db_master.Relative.objects.filter(email__iexact=email).exclude(pk=exclude_id).exists()

    def list_assignable_relatives(self) -> list[PersonOption]:
        tenant = self._tenant_record()
        qs = db_master.Relative.objects.filter(active=True).exclude(assignments__insured_person=tenant)
        return self._foreign_scope(qs, "assignments")

    def _assignments(self):
        return db_master.Assignment.objects.filter(insured_person=self._tenant_record()).select_related("relative")

    def get_assignment(self, assignment_id: int) -> AssignmentRecord:
        z = self._assignments().filter(pk=assignment_id).first()
        if z is None:
            raise NotFound
        p = z.relative
        return AssignmentRecord(z.pk, p.pk, p.first_name, p.name, p.email, p.user_id, z.relationship, z.administration)

    def save_relative(self, relative_id: int | None, values: dict) -> int:
        """Angehörige Person anlegen (`None`) oder ändern; ändern nur, wenn sie dem Mandanten zugeordnet ist."""
        if relative_id is None:
            self.context.require_administration()
            person = db_master.Relative()
        else:
            z = self._assignments().filter(relative_id=relative_id).first()
            if z is None:
                raise NotFound
            person = z.relative
        for name, value in values.items():
            setattr(person, name, value)
        return _save(person, exclude=["user"])

    def create_assignment(self, relative_id: int, relationship: str, administration: bool) -> int:
        return db_master.Assignment.objects.create(relative_id=relative_id, insured_person=self._tenant_record(),
                                        relationship=relationship, administration=administration).pk

    def update_assignment(self, assignment_id: int, relationship: str, administration: bool) -> None:
        self.get_assignment(assignment_id)
        db_master.Assignment.objects.filter(pk=assignment_id).update(relationship=relationship, administration=administration)

    def delete_assignment(self, assignment_id: int) -> None:
        self.get_assignment(assignment_id)
        db_master.Assignment.objects.filter(pk=assignment_id).delete()

    # --- Stand für die Pendenzen (MAN-12) -----------------------------------------------------------

    def load_tenant_status(self, day: date) -> TenantDataStatus:
        tenant = self._tenant_record()
        active = tenant.employments.filter(active=True)
        return TenantDataStatus(
            has_employer=db_master.Employer.objects.filter(insured_person=tenant).exists(),
            has_active_employments=active.exists(),
            has_contribution_rates=tenant.contribution_rates.get_valid_on(day) is not None,
            has_di_rates=db_master.DisabilityInsuranceRates.objects.get_valid_on(day) is not None,
            employments_without_wage_rate=tuple(
                (a.pk, str(a.assistant)) for a in active.filter(assistant__active=True).select_related("assistant")
                if a.wage_rates.get_valid_on(day) is None))
