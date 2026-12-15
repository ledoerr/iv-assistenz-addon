"""NFA-07 DossierEngine: Inhalt und Aufbau der Dossiers (DOS-01 bis DOS-05), ohne Django und ohne WeasyPrint.

Baut aus den Ergebnissen der Abrechnung die Teile des Snapshots, die nur der Darstellung dienen (Rapport,
Zeilen der Lohnabrechnung und der IV-Abrechnung, Zahlungen), und bestimmt Seiten und Dateinamen der
Versandvarianten. Das Ergebnis der PayrollEngine kommt als Werte herein (Engines rufen einander nicht auf).
Beträge im Snapshot sind Strings (DOS-06); Schlüssel und Texte bleiben wie in Version 1 deutsch.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Iterable, Mapping

from utilities.periods import get_month_bounds

WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]

#: DOS-05: Versandvarianten → (Titel, Seiten)
VARIANTS = {
    "dossier": ("Dossier", ["rapport", "wage", "disability_insurance"]),
    "assistant": ("Assistenzperson", ["rapport", "wage"]),
    "disability_insurance": ("IV", ["wage"]),
}
#: Endung im Dateinamen pro Variante (für die Empfänger unverändert deutsch)
FILE_SUFFIXES = {"dossier": "dossier", "assistant": "assistenzperson", "disability_insurance": "iv"}

#: Zeilen der Lohn- und IV-Abrechnung: Beitragsart (PayrollEngine) → Bezeichnung; Basis siehe `_base`
CONTRIBUTION_LABELS = {
    "oasi_di_eo": "AHV/IV/EO",
    "ui": "ALV",
    "administrative_costs": "Verwaltungskosten (% der AHV-Beiträge)",
    "family_allowance": "Familienzulage",
    "daily_allowance": "KTV",
    "oa": "BU",
    "noa": "NBU",
    "occupational_pension": "BV",
}
#: immer ausgewiesen, auch mit Satz 0
ALWAYS_SHOWN = ("oasi_di_eo", "ui")


@dataclass(frozen=True)
class ReportShift:
    date: date
    hours: Decimal
    night_shift: bool
    remark: str


def format_amount(x) -> str | None:
    """Snapshot-Format: Beträge und Sätze als String, None bleibt None."""
    return None if x is None else (x if isinstance(x, str) else str(x))


def select_variant(variant: str) -> tuple[str, list[str]]:
    """(Titel, Seiten) der Versandvariante; unbekannte Varianten ergeben `KeyError`."""
    return VARIANTS[variant]


def build_file_name(snapshot: dict, variant: str) -> str:
    m, p = snapshot["month"], snapshot["assistant"]
    tenant = snapshot.get("insured_person")  # MAN-03: gleiche Person bei mehreren Mandanten unterscheidbar
    suffix = f"_fuer-{tenant['first_name']}-{tenant['name']}" if tenant else ""
    return f"{m['year']}-{m['month']:02d}_{p['name']}_{p['first_name']}{suffix}_{FILE_SUFFIXES[variant]}.pdf".replace(" ", "-")


def build_report_days(year: int, month: int, shifts: Iterable[ReportShift]) -> list[dict]:
    """DOS-02 Rapport: alle Kalendertage des Monats mit Stunden, Nachtwache und Bemerkungen."""
    shifts = list(shifts)
    days = []
    for day in range(1, get_month_bounds(year, month)[1].day + 1):
        d = date(year, month, day)
        today = [e for e in shifts if e.date == d]
        hours = sum((e.hours for e in today), Decimal("0"))
        days.append({
            "date": d.strftime("%d.%m.%Y"),
            "weekday": WEEKDAYS[d.weekday()],
            "weekend": d.weekday() >= 5,
            "hours": str(hours) if hours else "",
            "night_shift": any(e.night_shift for e in today),
            "remark": "; ".join(e.remark for e in today if e.remark),
        })
    return days


def _base(kind: str, gross_wage: Decimal, daily_allowance_base_share: Decimal, pension_quarter: str | None):
    if kind == "administrative_costs":
        return None  # in % der AHV-Beiträge
    if kind == "daily_allowance":
        return gross_wage * daily_allowance_base_share
    if kind == "occupational_pension" and pension_quarter:
        return pension_quarter
    return gross_wage


def build_contribution_rows(*, gross_wage: Decimal, daily_allowance_base_share: Decimal,
                            employee_rates: Mapping[str, Decimal], employer_rates: Mapping[str, Decimal],
                            employee_deductions: Mapping[str, Decimal],
                            provisional_contributions: Mapping[str, Decimal],
                            employer_contributions: Mapping[str, Decimal],
                            pension_quarter: str | None, employee_pension_percent: Decimal) -> tuple[list, list]:
    """DOS-03/04: Zeilen der Lohnabrechnung [Name, Satz, Basis, Abzug] und der IV-Abrechnung
    [Name, Satz, Basis, AN, Akonto, AG].

    `pension_quarter` ist «Q4/2026», wenn die BV gemäss Rechnung abgerechnet wird (BER-14), sonst None.
    Lohnabrechnung: nur Beitragsarten mit AN-Anteil (AHV/IV/EO und ALV immer). IV-Abrechnung: alle
    Beitragsarten, die überhaupt anfallen; Satz = Gesamtsatz.
    """
    by_invoice = pension_quarter is not None
    total_rates = {k: employee_rates[k] + employer_rates[k] for k in employee_rates}

    def rate_text(rates, kind):
        if kind == "occupational_pension" and by_invoice:
            return "gem. Rechnung"
        return rates[kind]

    def invoiced_pension(kind):
        return kind == "occupational_pension" and by_invoice

    payslip, statement = [], []
    for kind, name in CONTRIBUTION_LABELS.items():
        base = _base(kind, gross_wage, daily_allowance_base_share, pension_quarter)
        if kind in ALWAYS_SHOWN or employee_rates[kind] or (invoiced_pension(kind) and employee_pension_percent):
            payslip.append([name, format_amount(rate_text(employee_rates, kind)), format_amount(base),
                            str(employee_deductions[kind])])
        if total_rates[kind] or invoiced_pension(kind) or kind in ALWAYS_SHOWN:
            employee = employee_deductions[kind] if employee_rates[kind] or invoiced_pension(kind) else None
            employer = employer_contributions[kind] if employer_rates[kind] or invoiced_pension(kind) else None
            statement.append([name, format_amount(rate_text(total_rates, kind)), format_amount(base),
                              format_amount(employee), format_amount(provisional_contributions[kind]),
                              format_amount(employer)])
    return payslip, statement


def build_payments(provisional_contributions: Mapping[str, Decimal], payout: Decimal) -> dict[str, str]:
    """Zahlungen des Monats an Versicherer, Ausgleichskasse, Vorsorgeeinrichtung und Assistenzperson."""
    p = provisional_contributions
    return {
        "insurer": str(p["daily_allowance"] + p["oa"] + p["noa"]),
        "compensation_office": str(p["oasi_di_eo"] + p["ui"] + p["administrative_costs"] + p["family_allowance"]),
        "pension_fund": str(p["occupational_pension"]),
        "assistant": str(payout),
    }
