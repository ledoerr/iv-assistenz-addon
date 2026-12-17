"""NFA-07 ReportingEngine: Auswertungen aus freigegebenen Abrechnungen (AUS-01 bis AUS-04) und Status der
IV-Rechnung (IVR-01, IVR-05), ohne Django.

Grundlage sind nur die archivierten Snapshots freigegebener Monate (DOS-06, Entscheid 14.12.2026): Was in der
Auswertung steht, ist das, was abgerechnet wurde. Gerechnet wird wie im Blatt «Übersicht» der ODS:

- Stunden mit Nachtwache = 8 Stunden (ODS Spalte K),
- Akonto-Differenz = Akonto − AG effektiv − AN-Abzüge (ODS «Zuviel-Akonto», Spalte AM),
- Lohnausweis (Formular 11, ganze Franken): Ziffer 1 = 8 Bruttolohn, Ziffer 9 Beiträge = AHV/IV/EO, ALV, KTV
  und NBU der Arbeitnehmerin bzw. des Arbeitnehmers, Ziffer 10.1 BV, je auf Franken gerundet (ODS A73–F78);
  Ziffer 11 Nettolohn = Ziffer 8 − 9 − 10.1, damit das Formular aufgeht (Entscheid 15.12.2026; die ODS rundete
  den Nettolohn separat),
- Statistik: Durchschnitt und Maximum des Bruttolohns, hochgerechnet mal 12 (ODS A67–C71),
- Jahresdeklaration: Lohnsummen pro Person und Empfänger, Jahresabgleich pro Beitragsart
  Akonto − AG effektiv − AN-Abzug (ODS «Akonto differenz», Spalten AE–AL; ohne AN-Anteil: Akonto − AG).

Naturallohn entfällt (F-05). Beträge sind `Decimal`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Container, Iterable, Mapping

ZERO = Decimal("0")
CENT = Decimal("0.01")
FRANC = Decimal("1")
#: ODS «Übersicht» Spalte K: eine Nachtwache zählt 8 Stunden
NIGHT_SHIFT_HOURS = Decimal("8")
#: AN-Abzüge, die die Übersicht einzeln zeigt (Reihenfolge wie ODS F–J)
EMPLOYEE_DEDUCTION_KINDS = ("oasi_di_eo", "ui", "daily_allowance", "noa", "occupational_pension")
#: Lohnausweis wie ODS E75: AHV/IV/EO + ALV + KTV + NBU (BV separat); KTV zählt, wenn es für die Person
#: gerechnet wird (Entscheid 14.12.2026), sonst ist der Abzug 0
CERTIFICATE_CONTRIBUTION_KINDS = ("oasi_di_eo", "ui", "daily_allowance", "noa")


def _amount(value) -> Decimal:
    """Betrag aus dem Snapshot (String oder None) als Decimal; leer = 0."""
    if value in (None, ""):
        return ZERO
    return Decimal(str(value))


def _franc(value: Decimal) -> Decimal:
    return value.quantize(FRANC, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class MonthFigures:
    """AUS-01: Kennzahlen eines freigegebenen Monats einer Anstellung."""

    year: int
    month: int
    gross: Decimal
    net: Decimal
    payout: Decimal
    deductions: dict[str, Decimal]  # AN-Abzug pro Beitragsart
    total_deductions: Decimal
    hours: Decimal
    nights: int
    provisional: Decimal  # Akonto total
    employer: Decimal  # AG effektiv
    assistance_contribution: Decimal  # IV-Vergütung (Assistenzbeitrag)
    provisional_annual_wage: Decimal | None = None
    version: int = 1
    #: IVR-01: Qualifikation (Bezeichnung) und IV-Ansätze des Monats aus dem Snapshot
    qualification: str = ""
    hour_rate: Decimal = ZERO
    night_rate: Decimal = ZERO
    #: AUS-04: pro Beitragsart, die im Monat anfällt (Zeile der IV-Abrechnung), AN, Akonto und AG
    contributions: dict[str, "ContributionFigures"] = field(default_factory=dict)
    ahv_number: str = ""

    @property
    def hours_with_night_shifts(self) -> Decimal:
        """Stunden, Nachtwache = 8 Stunden (ODS Spalte K)."""
        return self.hours + self.nights * NIGHT_SHIFT_HOURS

    @property
    def provisional_difference(self) -> Decimal:
        """Akonto − AG effektiv − AN-Abzüge: positiv = zu viel Akonto (ODS «Zuviel-Akonto»)."""
        return self.provisional - self.employer - self.total_deductions


@dataclass(frozen=True)
class ContributionFigures:
    """AUS-04: eine Beitragsart in einem Monat bzw. summiert: AN-Abzug, Akonto und AG effektiv."""

    employee: Decimal = ZERO
    provisional: Decimal = ZERO
    employer: Decimal = ZERO

    @property
    def effective(self) -> Decimal:
        """Effektiv geschuldet = AN-Abzug + AG effektiv."""
        return self.employee + self.employer

    @property
    def difference(self) -> Decimal:
        """Akonto − effektiv: positiv = zu viel Akonto bezahlt (ODS «Akonto differenz»)."""
        return self.provisional - self.effective

    def __add__(self, other: "ContributionFigures") -> "ContributionFigures":
        return ContributionFigures(self.employee + other.employee, self.provisional + other.provisional,
                                   self.employer + other.employer)


def read_month(snapshot: Mapping, labels: Mapping[str, str], version: int = 1) -> MonthFigures:
    """Kennzahlen aus einem archivierten Snapshot (DOS-06).

    ``labels`` ordnet die Bezeichnungen der Zeilen («AHV/IV/EO», «ALV» …) den Beitragsarten zu; die Zeilen der
    Lohnabrechnung sind [Bezeichnung, Satz, Basis, Abzug], die der IV-Abrechnung [Bezeichnung, Satz, Basis, AN,
    Akonto, AG]. Fehlt eine Beitragsart, ist ihr Abzug 0; in ``contributions`` stehen nur die Beitragsarten, die im
    Monat anfallen.
    """
    deductions = {kind: ZERO for kind in labels.values()}
    for row in snapshot.get("employee_deductions", []):
        kind = labels.get(row[0])
        if kind is not None:
            deductions[kind] = _amount(row[3])
    contributions = {}
    for row in snapshot.get("contribution_rows", []):
        kind = labels.get(row[0])
        if kind is not None:
            contributions[kind] = ContributionFigures(_amount(row[3]), _amount(row[4]), _amount(row[5]))
    basis = snapshot.get("basis", {})
    provisional_wage = basis.get("provisional_annual_wage")
    return MonthFigures(
        year=int(snapshot["month"]["year"]),
        month=int(snapshot["month"]["month"]),
        gross=_amount(snapshot["wage"]["gross"]),
        net=_amount(snapshot.get("net")),
        payout=_amount(snapshot.get("payout")),
        deductions=deductions,
        total_deductions=_amount(snapshot.get("total_employee_deductions")),
        hours=_amount(snapshot["totals"]["hours"]),
        nights=int(snapshot["totals"]["nights"]),
        provisional=_amount(snapshot.get("total_provisional_contributions")),
        employer=_amount(snapshot.get("total_employer_contributions")),
        assistance_contribution=_amount(snapshot.get("disability_insurance", {}).get("total")),
        provisional_annual_wage=_amount(provisional_wage) if provisional_wage not in (None, "") else None,
        version=version,
        qualification=basis.get("qualification", ""),
        hour_rate=_amount(basis.get("di_hour")),
        night_rate=_amount(basis.get("di_night")),
        contributions=contributions,
        ahv_number=snapshot.get("assistant", {}).get("ahv_number", "") or "",
    )


@dataclass(frozen=True)
class SalaryCertificate:
    """AUS-02: Werte für den Lohnausweis (Formular 11) in ganzen Franken; ``net`` (Ziffer 11) = Ziffer 8 − 9 − 10.1."""

    gross: Decimal  # ungerundet
    gross_rounded: Decimal  # Ziffer 1 und 8
    net: Decimal  # Ziffer 11
    contributions: Decimal  # Ziffer 9: AHV/IV/EO, ALV, KTV, NBU
    occupational_pension: Decimal  # Ziffer 10.1
    ahv_number: str = ""  # Feld C
    first_month: int = 0  # Feld E: Zeitraum (freigegebene Monate mit Lohn)
    last_month: int = 0


@dataclass(frozen=True)
class WageStatistics:
    """AUS-03: Durchschnitts- und Maximallohn, hochgerechnet aufs Jahr (Basis für die Akonto-Deklaration)."""

    months: int
    average: Decimal
    maximum: Decimal
    projected_from_average: Decimal
    projected_from_maximum: Decimal
    #: Akonto-Grundlage (Jahreslohn) des letzten freigegebenen Monats, zum Vergleich
    provisional_annual_wage: Decimal | None

    @property
    def difference(self) -> Decimal:
        """Maximum − Durchschnitt (ODS «Delta Max/Durchschnitt»)."""
        return self.maximum - self.average

    @property
    def projected_difference(self) -> Decimal:
        return self.projected_from_maximum - self.projected_from_average


@dataclass(frozen=True)
class YearFigures:
    """AUS-01 bis AUS-03 für eine Anstellung und ein Kalenderjahr."""

    year: int
    months: list[MonthFigures]
    total: MonthFigures | None
    certificate: SalaryCertificate | None
    statistics: WageStatistics | None


def add_months(months: Iterable[MonthFigures], year: int) -> MonthFigures:
    """Summenzeile über die Monate (Monat 0)."""
    months = list(months)
    kinds = {k for m in months for k in m.deductions}

    def total(attribute: str) -> Decimal:
        return sum((getattr(m, attribute) for m in months), ZERO)

    return MonthFigures(
        year=year, month=0, gross=total("gross"), net=total("net"), payout=total("payout"),
        deductions={k: sum((m.deductions.get(k, ZERO) for m in months), ZERO) for k in kinds},
        total_deductions=total("total_deductions"), hours=total("hours"), nights=sum(m.nights for m in months),
        provisional=total("provisional"), employer=total("employer"),
        assistance_contribution=total("assistance_contribution"))


def summarize_year(year: int, months: Iterable[MonthFigures]) -> YearFigures:
    """AUS-01 bis AUS-03: Monate des Kalenderjahres (nach Monat sortiert), Summen, Lohnausweis und Statistik."""
    months = sorted((m for m in months if m.year == year), key=lambda m: m.month)
    if len(set(m.month for m in months)) != len(months):
        raise ValueError("Jeder Monat darf nur einmal vorkommen.")
    if not months:
        return YearFigures(year, [], None, None, None)
    total = add_months(months, year)
    gross_rounded = _franc(total.gross)
    contributions = _franc(sum((total.deductions.get(k, ZERO) for k in CERTIFICATE_CONTRIBUTION_KINDS), ZERO))
    occupational_pension = _franc(total.deductions.get("occupational_pension", ZERO))
    paid = [m.month for m in months if m.gross] or [m.month for m in months]
    certificate = SalaryCertificate(
        gross=total.gross, gross_rounded=gross_rounded, net=gross_rounded - contributions - occupational_pension,
        contributions=contributions, occupational_pension=occupational_pension, ahv_number=next((m.ahv_number for m in reversed(months) if m.ahv_number), ""),
        first_month=paid[0], last_month=paid[-1])
    average = (total.gross / len(months)).quantize(CENT, rounding=ROUND_HALF_UP)
    maximum = max(m.gross for m in months)
    statistics = WageStatistics(len(months), average, maximum, average * 12, maximum * 12,
                                months[-1].provisional_annual_wage)
    return YearFigures(year, months, total, certificate, statistics)


@dataclass(frozen=True)
class InvoiceRow:
    """IVR-05: IV-Rechnung eines Monats; ``suggested`` = Summe der IV-Vergütungen der freigegebenen Abrechnungen."""

    year: int
    month: int
    suggested: Decimal | None = None
    approved: int = 0  # freigegebene Abrechnungen im Monat
    submitted_on: object = None  # date
    submitted_amount: Decimal | None = None
    received_on: object = None  # date
    received_amount: Decimal | None = None
    remark: str = ""
    stored: bool = False

    @property
    def difference(self) -> Decimal | None:
        """Erhalten − eingereicht; erst wenn beide Beträge bekannt sind."""
        if self.submitted_amount is None or self.received_amount is None:
            return None
        return self.received_amount - self.submitted_amount

    @property
    def deviates_from_suggestion(self) -> bool:
        """Eingereichter Betrag weicht von den freigegebenen Abrechnungen ab (z. B. nach einer Korrektur)."""
        return (self.submitted_amount is not None and self.suggested is not None
                and self.submitted_amount != self.suggested)

    @property
    def status(self) -> str:
        if self.received_on or self.received_amount is not None:
            return "received"
        if self.submitted_on or self.submitted_amount is not None:
            return "submitted"
        return "open"


@dataclass(frozen=True)
class InvoiceTotals:
    suggested: Decimal = ZERO
    submitted: Decimal = ZERO
    received: Decimal = ZERO
    difference: Decimal = ZERO
    rows: list[InvoiceRow] = field(default_factory=list)


def summarize_invoices(rows: Iterable[InvoiceRow]) -> InvoiceTotals:
    """IVR-05: Jahressummen; die Differenz zählt nur Monate, in denen eingereicht und erhalten bekannt sind."""
    rows = list(rows)
    return InvoiceTotals(
        suggested=sum((r.suggested or ZERO for r in rows), ZERO),
        submitted=sum((r.submitted_amount or ZERO for r in rows), ZERO),
        received=sum((r.received_amount or ZERO for r in rows), ZERO),
        difference=sum((r.difference or ZERO for r in rows), ZERO),
        rows=rows)


@dataclass(frozen=True)
class InvoiceLine:
    """IVR-01: eine Zeile für das Formular 318.536: Stunden einer Qualifikation bzw. Nächte, mit Ansatz und Betrag."""

    label: str
    quantity: Decimal
    rate: Decimal
    amount: Decimal
    nights: bool = False


@dataclass(frozen=True)
class InvoicePerson:
    name: str
    hours: Decimal
    nights: int
    qualification: str
    amount: Decimal  # IV-Vergütung der freigegebenen Abrechnung (je Person auf Rappen gerundet)


@dataclass(frozen=True)
class InvoiceSummary:
    """IVR-01: Werte für das Online-Formular «Rechnung für Assistenzbeitrag», summiert über alle Assistenzpersonen.

    Total nach dem Formular (Entscheid 14.12.2026): Stunden je Qualifikation und Ansatz summieren, dann einmal mal
    Ansatz und auf Rappen runden; Nächte × Ansatz. Die Summe der Personenabrechnungen kann um Rundungsrappen
    abweichen (``statements_total``).
    """

    year: int
    month: int
    lines: list[InvoiceLine]
    persons: list[InvoicePerson]
    total: Decimal
    statements_total: Decimal

    @property
    def rounding_difference(self) -> Decimal:
        """Total nach Formular − Summe der Personenabrechnungen."""
        return self.total - self.statements_total


def _cent(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def compile_invoice(year: int, month: int, statements: Iterable[tuple[str, MonthFigures]]) -> InvoiceSummary:
    """IVR-01: Zeilen pro (Qualifikation, Stundenansatz) und pro Nachtansatz; Personen nach Namen."""
    statements = [(name, m) for name, m in statements if (m.year, m.month) == (year, month)]
    hours: dict[tuple[str, Decimal], Decimal] = {}
    nights: dict[Decimal, int] = {}
    for _, m in statements:
        if m.hours:
            key = (m.qualification or "Stunden", m.hour_rate)
            hours[key] = hours.get(key, ZERO) + m.hours
        if m.nights:
            nights[m.night_rate] = nights.get(m.night_rate, 0) + m.nights
    lines = [InvoiceLine(f"Stunden {label}", quantity, rate, _cent(quantity * rate))
             for (label, rate), quantity in sorted(hours.items())]
    lines += [InvoiceLine("Nächte", Decimal(count), rate, _cent(count * rate), nights=True)
              for rate, count in sorted(nights.items())]
    persons = sorted((InvoicePerson(name, m.hours, m.nights, m.qualification, m.assistance_contribution)
                      for name, m in statements), key=lambda p: p.name)
    return InvoiceSummary(year, month, lines, persons, sum((l.amount for l in lines), ZERO),
                          sum((p.amount for p in persons), ZERO))


@dataclass(frozen=True)
class NightReason:
    """IVR-02: Grund einer nicht fakturierten Nacht, Wortlaut und Reihenfolge wie im Formular 318.536."""

    key: str
    label: str
    short: str
    abbreviation: str


OTHER_REASON = "other"
NIGHT_REASONS = (
    NightReason("institution", "Aufenthalt in Institution / Heim / Internat", "Institution / Heim", "Int"),
    NightReason("hospital", "Spitalaufenthalt", "Spital", "Spi"),
    NightReason("home_care", "Erbracht von einer Spitex-Organisation", "Spitex", "Spx"),
    NightReason("relatives", "Unentgeltlich erbracht von Angehörigen", "Angehörige", "Ang"),
    NightReason("shared_assistant", "Von einem anderen Bezüger in Rechnung gestellt (geteilte Assistenzperson)",
                "Geteilte Assistenz", "Get"),
    NightReason("continued_pay", "Lohnfortzahlungspflicht", "Lohnfortzahlung", "LF"),
    NightReason(OTHER_REASON, "Andere Gründe", "Andere", "And"),
)
REASON_BY_KEY = {r.key: r for r in NIGHT_REASONS}
#: HE-Kategorie des Orts → Grund; Spital auch ohne Bestätigung (die zählt nur für die HE)
REASON_OF_CATEGORY = {"home": "relatives", "hospital": "hospital", "no_allowance": "institution",
                      "care_home": "institution", "institution": "institution"}


@dataclass(frozen=True)
class UninvoicedNight:
    """IVR-02: Nacht ab ``day``; ohne Grund = Nachtwache, die verrechnet wird."""

    day: object  # date
    reason: NightReason | None
    suggestion: str = ""


def assign_night_reasons(categories: Mapping[object, str], night_shifts: Container[object],
                         changes: Mapping[int, str]) -> list[UninvoicedNight]:
    """IVR-02: Nächte mit Nachtwache sind verrechnet; für die übrigen gilt der von Hand gewählte Grund, sonst der
    Ort der Nacht (zu Hause = unentgeltlich durch Angehörige, Entscheid 17.12.2026)."""
    nights = []
    for day, category in sorted(categories.items()):
        suggestion = REASON_OF_CATEGORY[category]
        reason = None if day in night_shifts else REASON_BY_KEY[changes.get(day.day, suggestion)]
        nights.append(UninvoicedNight(day, reason, suggestion))
    return nights


def count_night_reasons(nights: Iterable[UninvoicedNight]) -> list[tuple[NightReason, int]]:
    """IVR-02: Anzahl Nächte pro Grund, alle Gründe in der Reihenfolge des Formulars."""
    keys = [n.reason.key for n in nights if n.reason]
    return [(r, keys.count(r.key)) for r in NIGHT_REASONS]


#: AUS-04: Empfänger der Beiträge (wie die Zahlungsaufteilung, BER-09) → Beitragsarten
DECLARATION_RECIPIENTS = (
    ("compensation_office", ("oasi_di_eo", "ui", "administrative_costs", "family_allowance")),
    ("insurer", ("oa", "noa", "daily_allowance")),
    ("pension_fund", ("occupational_pension",)),
)
#: Beitragsarten ohne eigene Lohnsumme (Verwaltungskosten in % der AHV/IV/EO-Beiträge)
KINDS_WITHOUT_WAGE = ("administrative_costs",)


@dataclass(frozen=True)
class DeclarationPerson:
    """AUS-04: eine Assistenzperson bei einem Empfänger: Lohnsummen der Monate, in denen die Beitragsart anfällt,
    und die Beiträge des Jahres."""

    name: str
    ahv_number: str
    first_month: int
    last_month: int
    months: int
    wages: dict[str, Decimal]
    contributions: dict[str, ContributionFigures]

    @property
    def total(self) -> ContributionFigures:
        return sum(self.contributions.values(), ContributionFigures())


@dataclass(frozen=True)
class DeclarationKind:
    """AUS-04: Jahresabgleich einer Beitragsart über alle Personen."""

    kind: str
    label: str
    wage: Decimal | None  # None = keine eigene Lohnsumme (Verwaltungskosten)
    figures: ContributionFigures


@dataclass(frozen=True)
class DeclarationRecipient:
    """AUS-04: Deklaration an die Ausgleichskasse, den Unfall- und Taggeldversicherer bzw. die Vorsorgeeinrichtung."""

    key: str
    kinds: list[DeclarationKind]  # nur Beitragsarten, die im Jahr anfallen
    persons: list[DeclarationPerson]

    @property
    def wage_kinds(self) -> list[DeclarationKind]:
        return [k for k in self.kinds if k.wage is not None]

    @property
    def person_rows(self) -> list[tuple[DeclarationPerson, list[Decimal | None]]]:
        """Pro Person die Lohnsummen in der Reihenfolge von ``wage_kinds`` (None = fällt bei ihr nicht an)."""
        return [(p, [p.wages.get(k.kind) for k in self.wage_kinds]) for p in self.persons]

    @property
    def total(self) -> ContributionFigures:
        return sum((k.figures for k in self.kinds), ContributionFigures())


@dataclass(frozen=True)
class AnnualDeclaration:
    """AUS-04: Jahresdeklaration eines Mandanten aus den freigegebenen Monaten des Kalenderjahres."""

    year: int
    recipients: list[DeclarationRecipient]

    @property
    def total(self) -> ContributionFigures:
        return sum((r.total for r in self.recipients), ContributionFigures())


def compile_annual_declaration(year: int, statements: Iterable[tuple[str, MonthFigures]],
                               labels: Mapping[str, str]) -> AnnualDeclaration:
    """AUS-04: Lohnsummen pro Person und Empfänger, Jahresabgleich Akonto vs. effektiv pro Beitragsart.

    Die Lohnsumme einer Beitragsart ist der Bruttolohn der Monate, in denen sie anfällt (z. B. NBU nur in Monaten,
    in denen NBU gerechnet wird). ``labels`` ordnet den Beitragsarten ihre Bezeichnung zu. Empfänger ohne
    anfallende Beitragsart fehlen.
    """
    by_person: dict[str, list[MonthFigures]] = {}
    for name, m in statements:
        if m.year == year:
            by_person.setdefault(name, []).append(m)
    recipients = []
    for key, kinds in DECLARATION_RECIPIENTS:
        persons = []
        for name, months in sorted(by_person.items()):
            months = sorted((m for m in months if any(k in m.contributions for k in kinds)), key=lambda m: m.month)
            if not months:
                continue
            present = [k for k in kinds if any(k in m.contributions for m in months)]
            persons.append(DeclarationPerson(
                name=name, ahv_number=months[-1].ahv_number, first_month=months[0].month,
                last_month=months[-1].month, months=len(months),
                wages={k: sum((m.gross for m in months if k in m.contributions), ZERO)
                       for k in present if k not in KINDS_WITHOUT_WAGE},
                contributions={k: sum((m.contributions[k] for m in months if k in m.contributions),
                                      ContributionFigures()) for k in present}))
        if not persons:
            continue
        declared = [DeclarationKind(
            k, labels.get(k, k),
            None if k in KINDS_WITHOUT_WAGE else sum((p.wages.get(k, ZERO) for p in persons), ZERO),
            sum((p.contributions[k] for p in persons if k in p.contributions), ContributionFigures()))
            for k in kinds if any(k in p.contributions for p in persons)]
        recipients.append(DeclarationRecipient(key, declared, persons))
    return AnnualDeclaration(year, recipients)
