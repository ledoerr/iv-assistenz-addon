"""NFA-07 PayrollEngine: Berechnung der Monatsabrechnung (BER-*), ohne Django-Importe.

Bildet die Formeln der bisherigen ODS-Lösung ("2026 Abrechnungen Dummy.ods",
Monatsblätter, Spalten J–M = Lohnabrechnung, O–T = Abrechnung IV) nach.
Kommentare verweisen auf die Anforderungen (BER-xx) aus docs/anforderungen.md.

Spesen und Naturallohn sind gestrichen (F-05/F-06) und deshalb nicht enthalten.
Bezeichner nach docs/glossar.md (bis Etappe 3: assistenz/berechnung.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

D = Decimal
ZERO = D("0")
CENTIME = D("0.01")

#: Beitragsarten (Glossar); Schlüssel der Abzüge, Beiträge und Akontobeiträge
CONTRIBUTION_KINDS = ("oasi_di_eo", "ui", "administrative_costs", "family_allowance", "daily_allowance", "oa",
                      "noa", "occupational_pension")

#: BER-08: Lücke aus den effektiven Beiträgen (App) oder wie die ODS bis Juli 2024 aus den Akontobeiträgen
SHORTFALL_EFFECTIVE = "effective"
SHORTFALL_PROVISIONAL = "provisional"


def round_to_centime(amount: Decimal) -> Decimal:
    """BER-10: kaufmännisch auf 1 Rappen runden (F-07)."""
    return amount.quantize(CENTIME, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class WageRates:
    """Vertragliche Ansätze der Assistenzperson (STA-03)."""

    hourly_wage: Decimal  # ODS K23, z. B. 30.00
    night_rate: Decimal  # ODS K24, z. B. 125.00 (ab 2025), vorher 120.00
    holiday_pay: Decimal  # ODS K18, z. B. 0.1064 (= 5 Wochen Ferien)


@dataclass(frozen=True)
class EmployeeRates:
    """Arbeitnehmer-Beitragssätze (ODS K28–K32).

    STA-10: Die Aufteilung AN/AG ist pro Person konfigurierbar. Deshalb kann der
    Arbeitnehmer grundsätzlich an jeder Beitragsart beteiligt sein; oa, family_allowance
    und administrative_costs sind gemäss Vertrag üblicherweise 0.
    """

    oasi_di_eo: Decimal
    ui: Decimal
    daily_allowance: Decimal
    noa: Decimal
    occupational_pension: Decimal
    daily_allowance_base_share: Decimal = D("0.5")  # ODS L30 = Brutto/2
    oa: Decimal = ZERO
    family_allowance: Decimal = ZERO
    administrative_costs: Decimal = ZERO  # in % der gesamten AHV/IV/EO-Beiträge (AN+AG)


@dataclass(frozen=True)
class EmployerRates:
    """Arbeitgeber-Beitragssätze (ODS P30–P40)."""

    oasi_di_eo: Decimal
    ui: Decimal
    administrative_costs: Decimal  # in % der gesamten AHV/IV/EO-Beiträge (AN+AG)
    family_allowance: Decimal
    daily_allowance: Decimal
    oa: Decimal
    occupational_pension: Decimal
    daily_allowance_base_share: Decimal = D("0.5")
    noa: Decimal = ZERO  # STA-10: gemäss Vertrag üblicherweise 100 % AN


@dataclass(frozen=True)
class AssistanceContributionRates:
    """IV-Vergütungsansätze des Assistenzbeitrags, zeitlich versioniert (STA-05)."""

    per_hour: Decimal  # ODS P18, z. B. 35.30
    per_night: Decimal  # ODS P19, Nachtpauschale z. B. 169.10


@dataclass(frozen=True)
class OccupationalPensionInvoice:
    """BER-14: BV-Beitrag gemäss Rechnung der Vorsorgeeinrichtung.

    quarterly_contribution enthält AN- und AG-Anteil. Pro Monat mit Lohn wird
    Beitrag / 3 gerechnet und gemäss employee_share aufgeteilt (STA-10, Standard 50/50).
    """

    quarterly_contribution: Decimal
    employee_share: Decimal = D("0.5")

    @property
    def employee_per_month(self) -> Decimal:
        return self.quarterly_contribution / 3 * self.employee_share

    @property
    def employer_per_month(self) -> Decimal:
        return self.quarterly_contribution / 3 * (1 - self.employee_share)


@dataclass
class MonthlyPayroll:
    hours: Decimal
    nights: int
    wage_hours: Decimal
    wage_nights: Decimal
    gross_wage: Decimal
    employee_deductions: dict[str, Decimal]
    total_employee_deductions: Decimal
    net_wage: Decimal
    payout: Decimal
    contribution_hours: Decimal
    contribution_nights: Decimal
    assistance_contribution: Decimal
    employer_contributions: dict[str, Decimal]
    total_employer_contributions: Decimal
    provisional_contributions: dict[str, Decimal]
    total_provisional_contributions: Decimal
    shortfall: Decimal
    notes: list[str] = field(default_factory=list)


def calculate_month(
    hours: Decimal,
    nights: int,
    wage: WageRates,
    employee: EmployeeRates,
    employer: EmployerRates,
    contribution: AssistanceContributionRates,
    provisional_annual_wage: Decimal = ZERO,
    shortfall_method: str = SHORTFALL_EFFECTIVE,
    pension_invoice: OccupationalPensionInvoice | None = None,
    ods_administrative_costs_formula: bool = False,
    rounded: bool = False,
) -> MonthlyPayroll:
    """Berechnet eine Monatsabrechnung.

    rounded=True rundet jeden ausgewiesenen Einzelbetrag auf 1 Rappen und bildet
    Summen aus den gerundeten Beträgen (BER-10). Die ODS-Referenztests laufen ungerundet.
    """
    r = round_to_centime if rounded else (lambda x: x)
    n = D(nights)

    # BER-02 Bruttolohn inkl. Ferienzuschlag (ODS M23–M25)
    wage_hours = r((wage.hourly_wage + wage.hourly_wage * wage.holiday_pay) * hours)
    wage_nights = r((wage.night_rate + wage.night_rate * wage.holiday_pay) * n)
    gross = wage_hours + wage_nights

    # BER-03 / BER-14 BV: gemäss Rechnung oder % vom Bruttolohn (ODS)
    if pension_invoice is not None:
        pension_employee = r(pension_invoice.employee_per_month) if gross else ZERO
        pension_employer = r(pension_invoice.employer_per_month) if gross else ZERO
    else:
        pension_employee = r(gross * employee.occupational_pension)
        pension_employer = r(gross * employer.occupational_pension)

    # Verwaltungskosten in % der gesamten AHV/IV/EO-Beiträge (AN + AG)
    oasi_total_raw = gross * (employee.oasi_di_eo + employer.oasi_di_eo)

    # BER-03 Abzüge Arbeitnehmer (ODS M28–M33), STA-10: jede Beitragsart kann einen AN-Anteil haben
    deductions = {
        "oasi_di_eo": r(gross * employee.oasi_di_eo),
        "ui": r(gross * employee.ui),
        "administrative_costs": r(oasi_total_raw * employee.administrative_costs),
        "family_allowance": r(gross * employee.family_allowance),
        "daily_allowance": r(gross * employee.daily_allowance_base_share * employee.daily_allowance),
        "oa": r(gross * employee.oa),
        "noa": r(gross * employee.noa),
        "occupational_pension": pension_employee,
    }
    total_deductions = sum(deductions.values(), ZERO)

    # BER-05 Netto/Auszahlung (ODS M43–M45)
    net = gross - total_deductions
    payout = net

    # BER-06 IV-Vergütung (ODS R25–R27): Stunden × Ansatz, Nächte × Pauschale
    contribution_hours = r(hours * contribution.per_hour)
    contribution_nights = r(n * contribution.per_night)
    assistance_contribution = contribution_hours + contribution_nights

    # BER-07 Arbeitgeberbeiträge effektiv (ODS T30–T41)
    employer_contributions = {
        "oasi_di_eo": r(gross * employer.oasi_di_eo),
        "ui": r(gross * employer.ui),
        "administrative_costs": r(oasi_total_raw * employer.administrative_costs),
        "family_allowance": r(gross * employer.family_allowance),
        "daily_allowance": r(gross * employer.daily_allowance_base_share * employer.daily_allowance),
        "oa": r(gross * employer.oa),
        "noa": r(gross * employer.noa),
        "occupational_pension": pension_employer,
    }
    total_employer = sum(employer_contributions.values(), ZERO)

    # BER-09 Akonto-Beiträge auf Basis des deklarierten Jahreslohns (ODS S30–S41)
    monthly_wage = provisional_annual_wage / 12
    provisional_oasi_raw = (employee.oasi_di_eo + employer.oasi_di_eo) * monthly_wage  # AN + AG
    # ODS rechnet die Verwaltungskosten als S30*2*VK, obwohl S30 bereits AN+AG enthält (F-04).
    # In der App wird korrekt AHV-Akonto × VK gerechnet; die ODS-Formel nur für Referenztests.
    admin_factor = 2 if ods_administrative_costs_formula else 1
    provisional = {
        "oasi_di_eo": r(provisional_oasi_raw),
        "ui": r((employee.ui + employer.ui) * monthly_wage),
        "administrative_costs": r(provisional_oasi_raw * admin_factor
                                  * (employee.administrative_costs + employer.administrative_costs)),
        "family_allowance": r((employee.family_allowance + employer.family_allowance) * monthly_wage),
        # KTV: ODS rechnet Monatslohn × AG-Satz; das entspricht (AN + AG) × Basis-Anteil bei 50/50.
        "daily_allowance": r(monthly_wage * (employee.daily_allowance * employee.daily_allowance_base_share
                                             + employer.daily_allowance * employer.daily_allowance_base_share)),
        "oa": r(monthly_wage * (employee.oa + employer.oa)),
        "noa": r(monthly_wage * (employee.noa + employer.noa)),
        "occupational_pension": (r(pension_invoice.quarterly_contribution / 3) if pension_invoice is not None
                                 else r(monthly_wage * (employee.occupational_pension
                                                        + employer.occupational_pension))),
    }
    total_provisional = sum(provisional.values(), ZERO)

    # BER-08 Lücke = IV-Vergütung − AN-Abzüge − AG-Beiträge − Nettolohn (ODS P43–P47)
    #        Bis Juli 2024 rechnete die ODS mit den Akonto-Beiträgen:
    #        Lücke = IV-Vergütung − Akonto total − Auszahlung.
    if shortfall_method == SHORTFALL_EFFECTIVE:
        shortfall = assistance_contribution - total_deductions - total_employer - net
    elif shortfall_method == SHORTFALL_PROVISIONAL:
        shortfall = assistance_contribution - total_provisional - payout
    else:
        raise ValueError(f"Unbekannte Methode: {shortfall_method}")

    return MonthlyPayroll(
        hours=hours,
        nights=nights,
        wage_hours=wage_hours,
        wage_nights=wage_nights,
        gross_wage=gross,
        employee_deductions=deductions,
        total_employee_deductions=total_deductions,
        net_wage=net,
        payout=payout,
        contribution_hours=contribution_hours,
        contribution_nights=contribution_nights,
        assistance_contribution=assistance_contribution,
        employer_contributions=employer_contributions,
        total_employer_contributions=total_employer,
        provisional_contributions=provisional,
        total_provisional_contributions=total_provisional,
        shortfall=shortfall,
    )
