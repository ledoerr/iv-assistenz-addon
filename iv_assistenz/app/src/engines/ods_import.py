"""MIG-01: bisherige Abrechnungstabelle (ODS) lesen und den Import planen, ohne Django.

Die ODS hat pro Monat und Person ein Blatt mit festem Aufbau (docs/fachkonzept-berechnung.md):

- Rapport A–H: Zeile 11 = 1. Tag … Zeile 41 = 31. Tag; B Assistenzstunden (Formel `=1.5+4.5` = zwei Einsätze,
  ERF-03), C Nachtwache «x», D Spesen (F-05, nicht ausbezahlt), E–H Naturallohn (F-06, gestrichen)
- J–K: Arbeitgeber (K5 «Vorname, Name», K6 Strasse, K7 PLZ/Ort, D1 Ausstellungsort), Assistenzperson (K10–K13,
  M10 IBAN, K16 Kanton, K17 Verfahren), Ansätze (K18 Ferienzuschlag, K23 Stundenlohn, K24 Nachtlohn),
  AN-Sätze K28–K32
- O–T: IV-Ansätze P18/P19, Akonto-Jahreslohn R16, AG-Sätze P30–P40; zum Abgleich Brutto M25, AN-Abzüge M33,
  Auszahlung M45, IV-Vergütung R27, AG-Beiträge T41

Der Monat folgt aus dem Blattnamen («November 2026», auch englisch «March 2026»). Nur Blätter mit «Rapport» in
A1 gelten als Monatsblätter. Die Datei liest nur die App (lokal); entwickelt und getestet wird mit Dummy-Daten.

BV (F-03, Entscheid 15.12.2026): Die importierten Monate werden wie in der ODS und wie ausbezahlt gerechnet, also
mit der Methode «% vom Bruttolohn» und den Sätzen K32/P40.
"""

from __future__ import annotations

import calendar
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from utilities.errors import RuleViolation

T = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
O = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"

#: Schutz vor übergrossen bzw. gepackten Bomben-Dateien
MAX_CONTENT_SIZE = 50 * 1024 * 1024
MONTHS = {name: i for i, names in enumerate([
    ("januar", "january", "jan"), ("februar", "february", "feb"), ("märz", "maerz", "march", "mär", "mar"),
    ("april", "apr"), ("mai", "may"), ("juni", "june", "jun"), ("juli", "july", "jul"),
    ("august", "aug"), ("september", "sep", "sept"), ("oktober", "october", "okt", "oct"),
    ("november", "nov"), ("dezember", "december", "dez", "dec")], 1) for name in names}
FIRST_DAY_ROW = 11
SUM_FORMULA = re.compile(r"^(?:of:)?=\s*\d+(?:\.\d+)?(?:\s*\+\s*\d+(?:\.\d+)?)+\s*$")
ZERO = Decimal("0")
RATE = Decimal("0.00001")
CENT = Decimal("0.01")
PERCENT = Decimal("0.01")

#: Felder der Stände (wie die Modelle); verglichen wird nur, was der Import setzt
WAGE_FIELDS = ("hourly_wage", "night_rate", "holiday_pay")
CONTRIBUTION_FIELDS = ("oasi_di_eo", "ui", "administrative_costs", "family_allowance", "daily_allowance",
                       "daily_allowance_base_share", "oa", "noa", "occupational_pension", "occupational_pension_method")
COST_SPLIT_FIELDS = ("noa_insured", "occupational_pension_insured", "daily_allowance_insured", "employee_oasi_di_eo",
                     "employee_ui", "employee_administrative_costs", "employee_family_allowance",
                     "employee_daily_allowance", "employee_oa", "employee_noa", "employee_occupational_pension")


@dataclass(frozen=True)
class OdsShift:
    date: date
    hours: Decimal
    night_shift: bool


@dataclass(frozen=True)
class OdsPerson:
    first_name: str = ""
    last_name: str = ""
    street: str = ""
    postcode_city: str = ""
    ahv_number: str = ""
    iban: str = ""
    canton: str = ""
    settlement_procedure: str = ""


@dataclass(frozen=True)
class OdsEmployer:
    first_name: str = ""
    last_name: str = ""
    street: str = ""
    postcode_city: str = ""
    place_of_issue: str = ""


@dataclass(frozen=True)
class OdsMonth:
    year: int
    month: int
    sheet: str
    shifts: tuple[OdsShift, ...]
    wage: dict  # WAGE_FIELDS → Decimal
    employee_rates: dict  # oasi_di_eo, ui, daily_allowance, noa, occupational_pension
    employer_rates: dict  # oasi_di_eo, ui, administrative_costs, family_allowance, daily_allowance, oa, occupational_pension
    provisional_annual_wage: Decimal | None
    di_hour: Decimal | None
    di_night: Decimal | None
    expected: dict  # gross, employee_total, payout, di_total, employer_total (Werte der ODS, auf Rappen)
    warnings: tuple[str, ...] = ()

    @property
    def hours(self) -> Decimal:
        return sum((s.hours for s in self.shifts), ZERO)

    @property
    def nights(self) -> int:
        return len({s.date for s in self.shifts if s.night_shift})

    @property
    def key(self) -> tuple[int, int]:
        return self.year, self.month

    @property
    def first_day(self) -> date:
        return date(self.year, self.month, 1)

    def contribution_rates(self) -> dict:
        """Beitragssätze des Mandanten (AN + AG) für die App; BV wie ODS «% vom Bruttolohn» (F-03)."""
        an, ag = self.employee_rates, self.employer_rates
        return {
            "oasi_di_eo": an["oasi_di_eo"] + ag["oasi_di_eo"], "ui": an["ui"] + ag["ui"],
            "administrative_costs": ag["administrative_costs"], "family_allowance": ag["family_allowance"],
            "daily_allowance": an["daily_allowance"] + ag["daily_allowance"], "daily_allowance_base_share": Decimal("0.5"),
            "oa": ag["oa"], "noa": an["noa"],
            "occupational_pension": an["occupational_pension"] + ag["occupational_pension"],
            "occupational_pension_method": "gross",
        }

    def cost_split(self, current: dict | None) -> dict:
        """AN-Anteile in % aus den Sätzen der ODS; ohne Satz (0 %) bleibt der Anteil der App (`current`)."""
        an, ag, current = self.employee_rates, self.employer_rates, current or {}

        def share(kind: str, default: str) -> Decimal:
            total = an[kind] + ag[kind]
            if not total:
                return Decimal(str(current.get(f"employee_{kind}", default)))
            return (an[kind] / total * 100).quantize(PERCENT)

        rates = self.contribution_rates()
        return {
            "noa_insured": an["noa"] > 0,
            "occupational_pension_insured": rates["occupational_pension"] > 0,
            "daily_allowance_insured": rates["daily_allowance"] > 0 or bool(current.get("daily_allowance_insured", True)),
            "employee_oasi_di_eo": share("oasi_di_eo", "50"), "employee_ui": share("ui", "50"),
            "employee_administrative_costs": Decimal("0"), "employee_family_allowance": Decimal("0"),
            "employee_daily_allowance": share("daily_allowance", "50"), "employee_oa": Decimal("0"),
            "employee_noa": Decimal("100"), "employee_occupational_pension": share("occupational_pension", "50"),
        }


@dataclass(frozen=True)
class Workbook:
    months: tuple[OdsMonth, ...]
    assistant: OdsPerson
    employer: OdsEmployer
    warnings: tuple[str, ...] = ()


# --- Lesen ------------------------------------------------------------------------------------------

def _column_name(index: int) -> str:
    return chr(65 + index) if index < 26 else ""


def _read_sheets(content: bytes) -> dict[str, dict[str, tuple]]:
    """{Blatt: {"B13": (wert, typ, text, formel)}} für die Spalten A–Z."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            info = z.getinfo("content.xml")
            if info.file_size > MAX_CONTENT_SIZE:
                raise RuleViolation("Die Datei ist zu gross.")
            root = ET.fromstring(z.read("content.xml"))
    except (zipfile.BadZipFile, KeyError, ET.ParseError):
        raise RuleViolation("Die Datei ist keine ODS-Tabelle (LibreOffice/OpenOffice, .ods).")
    sheets = {}
    for table in root.iter(T + "table"):
        cells, row_number = {}, 0
        for row in table.iter(T + "table-row"):
            column = 0
            for cell in row:
                if cell.tag not in (T + "table-cell", T + "covered-table-cell"):
                    continue
                repeated = int(cell.get(T + "number-columns-repeated", 1))
                name = _column_name(column)
                if name and row_number < 100:
                    value_type = cell.get(O + "value-type")
                    value = cell.get(O + "value") or cell.get(O + "date-value")
                    text = "".join(cell.itertext()).strip()
                    formula = cell.get(T + "formula") or ""
                    if value_type or text or formula:
                        cells[f"{name}{row_number + 1}"] = (value, value_type, text, formula)
                column += repeated
            row_number += int(row.get(T + "number-rows-repeated", 1))
        sheets[table.get(T + "name")] = cells
    return sheets


def _month_of(name: str) -> tuple[int, int] | None:
    m = re.fullmatch(r"\s*([A-Za-zÄÖÜäöü]+)\.?\s+(\d{4})\s*", name)
    if not m or m.group(1).lower() not in MONTHS:
        return None
    return int(m.group(2)), MONTHS[m.group(1).lower()]


def _number(cells: dict, address: str) -> Decimal | None:
    cell = cells.get(address)
    if cell is None:
        return None
    value, value_type, text, _ = cell
    raw = value if value_type in ("float", "percentage", "currency") else text.replace("'", "").replace(",", ".")
    try:
        return Decimal(str(raw)) if raw not in (None, "") else None
    except InvalidOperation:
        return None


def _text(cells: dict, address: str) -> str:
    cell = cells.get(address)
    return cell[2] if cell else ""


def _rate(cells: dict, address: str) -> Decimal:
    return (_number(cells, address) or ZERO).quantize(RATE)


def _amount(cells: dict, address: str) -> Decimal | None:
    n = _number(cells, address)
    return None if n is None else n.quantize(CENT)


def _split_name(text: str) -> tuple[str, str]:
    """«Vorname, Name» bzw. «Vorname Name» → (Vorname, Name)."""
    if "," in text:
        first, last = text.split(",", 1)
    else:
        first, _, last = text.rpartition(" ")
    return first.strip(), last.strip()


def _postcode_city(text: str) -> str:
    return re.sub(r"^(\d{4}),\s*", r"\1 ", text.strip())


def _hours(cells: dict, address: str) -> list[Decimal]:
    """Stunden eines Tages; eine reine Summe (`=1.5+4.5`) ergibt mehrere Einsätze (ERF-03)."""
    cell = cells.get(address)
    if cell is None:
        return []
    formula = cell[3]
    if formula and SUM_FORMULA.match(formula):
        parts = [Decimal(p) for p in re.findall(r"\d+(?:\.\d+)?", formula.split("=", 1)[1])]
        return [p for p in parts if p]
    n = _number(cells, address)
    return [n] if n else []


def _read_month(year: int, month: int, sheet: str, cells: dict) -> OdsMonth:
    warnings = []
    days = calendar.monthrange(year, month)[1]
    shifts = []
    for day in range(1, 32):
        row = FIRST_DAY_ROW + day - 1
        hours = _hours(cells, f"B{row}")
        night = _text(cells, f"C{row}").lower() == "x"
        if day > days:
            if hours or night:
                warnings.append(f"{sheet}: Eintrag in Zeile {row} nach dem Monatsende übergangen.")
            continue
        if (_number(cells, f"D{row}") or ZERO) != 0:
            warnings.append(f"{sheet}: Spesen am {day}. nicht übernommen (F-05).")
        if any(_text(cells, f"{c}{row}").lower() == "x" for c in "EFGH"):
            warnings.append(f"{sheet}: Naturallohn am {day}. nicht übernommen (F-06).")
        d = date(year, month, day)
        for i, h in enumerate(hours or [ZERO] if night else hours):
            shifts.append(OdsShift(d, h.quantize(CENT), night and i == 0))
    result = OdsMonth(
        year, month, sheet, tuple(shifts),
        wage={"hourly_wage": _amount(cells, "K23") or ZERO, "night_rate": _amount(cells, "K24") or ZERO,
              "holiday_pay": _rate(cells, "K18")},
        employee_rates={"oasi_di_eo": _rate(cells, "K28"), "ui": _rate(cells, "K29"),
                        "daily_allowance": _rate(cells, "K30"), "noa": _rate(cells, "K31"),
                        "occupational_pension": _rate(cells, "K32")},
        employer_rates={"oasi_di_eo": _rate(cells, "P30"), "ui": _rate(cells, "P31"),
                        "administrative_costs": _rate(cells, "P32"), "family_allowance": _rate(cells, "P36"),
                        "daily_allowance": _rate(cells, "P37"), "oa": _rate(cells, "P38"),
                        "occupational_pension": _rate(cells, "P40")},
        provisional_annual_wage=_amount(cells, "R16"),
        di_hour=_amount(cells, "P18"), di_night=_amount(cells, "P19"),
        expected={"gross": _amount(cells, "M25"), "employee_total": _amount(cells, "M33"),
                  "payout": _amount(cells, "M45"), "di_total": _amount(cells, "R27"),
                  "employer_total": _amount(cells, "T41")},
    )
    if "VLOOKUP" in (cells.get("M32") or ("", "", "", ""))[3].upper():
        warnings.append(f"{sheet}: BV aus dem Blatt «BV» (Quartalsbeitrag) wird nicht übernommen; gerechnet wird "
                        "mit dem Satz in K32.")
    total_hours, total_nights = _number(cells, "K19"), _number(cells, "K20")
    if total_hours is not None and total_hours.quantize(CENT) != result.hours:
        warnings.append(f"{sheet}: Summe der Stunden {result.hours} statt {total_hours.quantize(CENT)} (K19).")
    if total_nights is not None and total_nights != result.nights:
        warnings.append(f"{sheet}: {result.nights} Nächte statt {total_nights} (K20).")
    return OdsMonth(**{**result.__dict__, "warnings": tuple(warnings)})


def read_workbook(content: bytes) -> Workbook:
    """Monatsblätter, Assistenzperson und Arbeitgeber (aus dem neuesten Monatsblatt)."""
    sheets = _read_sheets(content)
    months, warnings, latest = {}, [], None
    for name, cells in sheets.items():
        if _text(cells, "A1").lower() != "rapport":
            continue
        key = _month_of(name)
        if key is None:
            warnings.append(f"Blatt «{name}»: Monat nicht erkannt, übergangen.")
            continue
        if key in months:
            warnings.append(f"Blatt «{name}»: Monat doppelt, übergangen.")
            continue
        months[key] = _read_month(*key, name, cells)
        if latest is None or key > latest[0]:
            latest = (key, cells)
    if not months:
        raise RuleViolation("In der Datei wurde kein Monatsblatt gefunden (A1 «Rapport», Name wie «November 2026»).")
    cells = latest[1]
    first, last = _split_name(_text(cells, "K10"))
    assistant = OdsPerson(first, last, _text(cells, "K11"), _postcode_city(_text(cells, "K12")), _text(cells, "K13"),
                          _text(cells, "M10"), _text(cells, "K16"), _text(cells, "K17"))
    first, last = _split_name(_text(cells, "K5"))
    employer = OdsEmployer(first, last, _text(cells, "K6"), _postcode_city(_text(cells, "K7")),
                           _text(cells, "D1").rstrip(", "))
    return Workbook(tuple(months[k] for k in sorted(months)), assistant, employer, tuple(warnings))


# --- Speichern zwischen Vorschau und Import (Sitzung) ----------------------------------------------

def _encode(value):
    if isinstance(value, Decimal):
        return {"d": str(value)}
    if isinstance(value, date):
        return {"t": value.isoformat()}
    if isinstance(value, dict):
        return {"m": {k: _encode(v) for k, v in value.items()}}
    if isinstance(value, (list, tuple)):
        return {"l": [_encode(v) for v in value]}
    return {"v": value}


def _decode(value):
    (kind, raw), = value.items()
    return {"d": Decimal, "t": date.fromisoformat, "m": lambda r: {k: _decode(v) for k, v in r.items()},
            "l": lambda r: [_decode(v) for v in r], "v": lambda r: r}[kind](raw)


def dump_workbook(workbook: Workbook) -> dict:
    """JSON-fähig, um die gelesene Datei bis zur Bestätigung in der Sitzung zu halten."""
    def month(m: OdsMonth) -> dict:
        return {**{k: _encode(v) for k, v in m.__dict__.items() if k != "shifts"},
                "shifts": [[s.date.isoformat(), str(s.hours), s.night_shift] for s in m.shifts]}
    return {"months": [month(m) for m in workbook.months], "assistant": workbook.assistant.__dict__,
            "employer": workbook.employer.__dict__, "warnings": list(workbook.warnings)}


def load_workbook(data: dict) -> Workbook:
    def month(d: dict) -> OdsMonth:
        values = {k: _decode(v) for k, v in d.items() if k != "shifts"}
        values["warnings"] = tuple(values["warnings"])
        shifts = tuple(OdsShift(date.fromisoformat(s[0]), Decimal(s[1]), s[2]) for s in d["shifts"])
        return OdsMonth(shifts=shifts, **values)
    return Workbook(tuple(month(m) for m in data["months"]), OdsPerson(**data["assistant"]),
                    OdsEmployer(**data["employer"]), tuple(data["warnings"]))


# --- Stände planen ----------------------------------------------------------------------------------

@dataclass(frozen=True)
class Version:
    valid_from: date
    values: dict


@dataclass
class VersionPlan:
    new: list[Version] = field(default_factory=list)
    conflicts: dict[tuple[int, int], str] = field(default_factory=dict)


def valid_on(versions: list[Version], day: date) -> Version | None:
    candidates = [v for v in versions if v.valid_from <= day]
    return max(candidates, key=lambda v: v.valid_from) if candidates else None


def _comparable(value):
    """Beträge und Sätze numerisch vergleichen (100 = 100.00), alles andere als Text."""
    if isinstance(value, bool) or value is None:
        return value
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return str(value)


def _same(a: dict, b: dict, fields: tuple[str, ...]) -> bool:
    return all(_comparable(a.get(f)) == _comparable(b.get(f)) for f in fields)


def month_end(day: date) -> date:
    return date(day.year, day.month, calendar.monthrange(day.year, day.month)[1])


def _next_month(day: date) -> date:
    return date(day.year + day.month // 12, day.month % 12 + 1, 1)


def plan_versions(existing: list[Version], desired: list[tuple[date, dict]], fields: tuple[str, ...],
                  label: str) -> VersionPlan:
    """Neue Stände («gültig ab» = 1. des Monats), damit am Monatsende (BER-11) die Werte der ODS gelten.

    Stände der App werden nie geändert: Beginnt im Monat schon ein eigener Stand mit anderen Werten, ist das ein
    Konflikt für diesen Monat. Nach dem letzten importierten Monat gilt wieder, was vorher galt (neuer Stand mit den
    bisherigen Werten), damit offene Monate der App unverändert gerechnet werden.
    """
    plan, versions = VersionPlan(), list(existing)
    for first_day, values in sorted(desired, key=lambda d: d[0]):
        current = valid_on(versions, month_end(first_day))
        if current is not None and _same(current.values, values, fields):
            continue
        if current is not None and current.valid_from >= first_day and current in existing:
            plan.conflicts[(first_day.year, first_day.month)] = (
                f"{label}: In der App gilt ab {current.valid_from:%d.%m.%Y} ein anderer Stand.")
            continue
        version = Version(first_day, {**(current.values if current else {}), **values})
        plan.new.append(version)
        versions.append(version)
    if plan.new and desired:
        after = _next_month(max(d[0] for d in desired))
        before = valid_on(existing, month_end(after))
        now = valid_on(versions, month_end(after))
        if (before is not None and not _same(now.values, before.values, fields)
                and not any(v.valid_from == after for v in versions)):
            restore = Version(after, before.values)
            plan.new.append(restore)
    return plan
