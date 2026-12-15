"""NFA-07 HelplessnessAllowanceEngine: Hilflosenentschädigung (HE) und Intensivpflegezuschlag (IPZ) bei
Minderjährigen (HE-*), ohne Django-Importe.

Abgerechnet wird pro Nacht und Quartal (IV-Formular 318.632.2 mit Kontrollblatt). Konvention wie in der
bisherigen Excel-Abrechnung: ``start`` ist das Datum der ersten Nacht, ``end`` das Datum des Morgens nach der
letzten Nacht (diese Nacht zählt nicht mehr). Nächte = end - start.

Jede Nacht ist genau einem Ort zugeordnet: Nächte ohne erfassten Aufenthalt gelten als "zu Hause"
(Standardort). Aufenthalte dürfen sich nicht überschneiden (HE-04). Die Kategorie des Formulars folgt aus dem
Ort (HE-03); eine Spitalnacht ohne Bestätigung zählt als "keine Entschädigung" (HE-07).
Bezeichner nach docs/glossar.md.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable, Container, Hashable, Iterable, Mapping, Sequence

from utilities.periods import get_quarter_bounds

CENTIME = Decimal("0.01")
ONE_DAY = timedelta(days=1)

# Kategorien des Formulars 318.632.2 ("Nacht wurde verbracht"); gespeicherte Werte englisch, Texte deutsch
HOME = "home"
HOSPITAL = "hospital"
NO_ALLOWANCE = "no_allowance"
CARE_HOME = "care_home"
INSTITUTION = "institution"

CATEGORIES = {
    HOME: "zu Hause in der Familie oder in einer Pflegefamilie",
    HOSPITAL: "in einem Spital",
    NO_ALLOWANCE: "keine Entschädigung (Heim, Sonderschule, interne Eingliederung, nicht von den Eltern bezahlt)",
    CARE_HOME: "im Heim (wenn die Eltern die Kosten des Aufenthalts tragen)",
    INSTITUTION: "in einer Institution zur Durchführung von Eingliederungsmassnahmen der IV (Art. 42 Abs. 5 IVG)",
}

#: Spalten des Kontrollblatts in der Reihenfolge des Formulars (HE-11)
CONTROL_SHEET_COLUMNS = {HOME: "1a", HOSPITAL: "1b", NO_ALLOWANCE: "–", CARE_HOME: "1c", INSTITUTION: "1/4d"}

CONTROL_SHEET_LEGEND = {
    HOME: ("Wohnt zu Hause", "Tage, an denen das Kind zu Hause oder in der Pflegefamilie übernachtet."),
    HOSPITAL: ("Spitalaufenthalte", "Mit Bestätigung des Spitals, dass die Anwesenheit der Eltern notwendig war "
                                    "und tatsächlich täglich erfolgte (die Bestätigung ist beizulegen)."),
    NO_ALLOWANCE: ("Keine Entschädigung", "Interne Eingliederungsmassnahmen zu Lasten der IV, Heim- und "
                                          "Sonderschulaufenthalt (inkl. Entlastungsaufenthalt nicht vollständig zu "
                                          "Lasten der Eltern), Spitalaufenthalt ohne Bestätigung."),
    CARE_HOME: ("Heimaufenthalt/Entlastungsaufenthalt", "Tage, an denen das Kind die Nacht in einem Heim oder "
                                                         "Entlastungsaufenthalt verbringt und für die die Eltern die "
                                                         "vollständigen Kosten tragen (die Rechnung ist beizulegen)."),
    INSTITUTION: ("Sonderfall bei interner Unterbringung nach Art. 42 Abs. 5 IVG", ""),
}

SUPPORTING_DOCUMENTS = {
    HOSPITAL: "Bestätigung des Spitals beilegen",
    CARE_HOME: "Rechnung des Heims beilegen",
}

#: Tarifziffern des Formulars 318.632.2 (Tarif 923): HE nach Grad, IPZ nach Stunden Intensivpflege
HA_TARIFFS = {
    HOME: {"mild": "671", "moderate": "672", "severe": "673"},
    HOSPITAL: {"mild": "681", "moderate": "682", "severe": "683"},
    CARE_HOME: {"mild": "674", "moderate": "675", "severe": "676"},
}
ICS_TARIFFS = {
    HOME: {"4": "670.4", "6": "670.6", "8": "670.8"},
    HOSPITAL: {"4": "680.4", "6": "680.6", "8": "680.8"},
    CARE_HOME: {"4": "690.4", "6": "690.6", "8": "690.8"},
}
INSTITUTION_TARIFF = "671.4"

#: Kategorien mit Formularzeilen, in der Reihenfolge des Formulars
BILLED_CATEGORIES = [HOME, HOSPITAL, CARE_HOME, INSTITUTION]

HA = "ha"  # Zeile Hilflosenentschädigung
ICS = "ics"  # Zeile Intensivpflegezuschlag


def round_to_centime(amount: Decimal) -> Decimal:
    return amount.quantize(CENTIME, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Location:
    """Aufenthaltsort mit Formular-Kategorie (HE-03)."""

    key: Hashable
    name: str
    category: str


@dataclass(frozen=True)
class Stay:
    start: date
    end: date
    location: Location
    key: Hashable = None
    #: Spital: Anwesenheit der Eltern notwendig, Bestätigung des Spitals liegt vor (HE-04)
    parents_presence_confirmed: bool = False
    remark: str = ""

    def __post_init__(self):
        if self.end <= self.start:
            raise ValueError("'end' muss nach 'start' liegen (mindestens eine Nacht)")


@dataclass(frozen=True)
class Rate:
    """Tagesansätze gemäss Verfügung, gültig ab einem Datum (HE-02)."""

    valid_from: date
    ha_per_night: Decimal
    ics_per_night: Decimal
    degree: str = ""  # "mild" | "moderate" | "severe"
    intensive_care: str = "none"  # "none" | "4" | "6" | "8"
    institution_per_night: Decimal | None = None  # Sonderfall 1/4d
    degree_label: str = ""
    intensive_care_label: str = ""


@dataclass(frozen=True)
class Night:
    """Eine Nacht mit Ort und massgebender Kategorie (Spital ohne Bestätigung → keine Entschädigung)."""

    day: date
    location: Location
    category: str

    @property
    def column(self) -> str:
        return CONTROL_SHEET_COLUMNS[self.category]


@dataclass
class Line:
    """Eine Zeile im Formular: Nächte einer Kategorie mit gleichem Ansatz, getrennt für HE und IPZ (HE-06)."""

    category: str
    kind: str  # HA | ICS
    start: date  # erste Nacht des Zeitraums
    end: date  # Morgen nach der letzten Nacht des Zeitraums (exklusiv)
    rate: Rate | None
    nights: int = 0
    rate_per_night: Decimal = Decimal("0")
    tariff_code: str = ""
    amount: Decimal = Decimal("0")

    @property
    def last_night(self) -> date:
        return self.end - ONE_DAY

    @property
    def category_text(self) -> str:
        return CATEGORIES[self.category]

    @property
    def label(self) -> str:
        """Spalte «Grad HE / IPZ» des Formulars, z. B. «HE Schwer» oder «IPZ + 8 Stunden»."""
        if self.rate is None:
            return "kein Ansatz"
        if self.kind == ICS:
            return f"IPZ + {self.rate.intensive_care} Stunden"
        if self.category == INSTITUTION:
            return "HE Leicht"
        return f"HE {self.rate.degree_label}".strip()

    @property
    def supporting_document(self) -> str:
        return SUPPORTING_DOCUMENTS.get(self.category, "")


@dataclass
class Quarter:
    year: int
    quarter: int
    start: date
    end: date
    nights_list: list[Night] = field(default_factory=list)
    lines: list[Line] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def nights(self) -> int:
        return len(self.nights_list)

    @property
    def nights_away(self) -> int:
        """Nächte ausserhalb von zu Hause (Übersicht der Verwaltung)."""
        return sum(1 for n in self.nights_list if n.category != HOME)

    @property
    def total(self) -> Decimal:
        return sum((z.amount for z in self.lines), Decimal("0"))

    def count_nights_by_column(self) -> list[tuple[str, str, int]]:
        """(Spalte des Kontrollblatts, Kategorie-Text, Nächte) für alle Spalten (HE-11)."""
        counts = {c: 0 for c in CONTROL_SHEET_COLUMNS}
        for n in self.nights_list:
            counts[n.category] += 1
        return [(CONTROL_SHEET_COLUMNS[c], CATEGORIES[c], counts[c]) for c in CONTROL_SHEET_COLUMNS]

    def count_nights_by_location(self) -> list[tuple[Location, int]]:
        """Nächte pro Ort in der Reihenfolge des ersten Auftretens (Angehörige, HE-05)."""
        counts: dict[Hashable, list] = {}
        for n in self.nights_list:
            counts.setdefault(n.location.key, [n.location, 0])[1] += 1
        return [tuple(e) for e in counts.values()]

    @property
    def supporting_documents(self) -> list[str]:
        return [SUPPORTING_DOCUMENTS[c] for c in SUPPORTING_DOCUMENTS
                if any(n.category == c for n in self.nights_list)]


@dataclass(frozen=True)
class ControlSheetMonth:
    """Ein Monat des Kontrollblatts: pro Tag die Spalte der Nacht oder None ausserhalb des Anspruchs."""

    year: int
    month: int
    days: list[tuple[int, str | None]]


def find_overlaps(stays: Iterable[Stay]) -> list[tuple[Stay, Stay]]:
    """Paare von Aufenthalten, die mindestens eine gemeinsame Nacht haben."""
    ordered = sorted(stays, key=lambda a: (a.start, a.end))
    pairs = []
    for i, a in enumerate(ordered):
        for b in ordered[i + 1:]:
            if b.start >= a.end:
                break
            pairs.append((a, b))
    return pairs


def find_rate(rates: Sequence[Rate], day: date) -> Rate | None:
    valid = [a for a in rates if a.valid_from <= day]
    return max(valid, key=lambda a: a.valid_from) if valid else None


def get_category(stay: Stay | None, default_location: Location) -> str:
    """Massgebende Kategorie einer Nacht: Spital nur mit Bestätigung, sonst keine Entschädigung (HE-07)."""
    if stay is None:
        return default_location.category
    if stay.location.category == HOSPITAL and not stay.parents_presence_confirmed:
        return NO_ALLOWANCE
    return stay.location.category


def assign_nights(start: date, end: date, stays: Iterable[Stay], default_location: Location) -> list[Night]:
    """Jede Nacht in [start, end) mit Ort und Kategorie; Nächte ohne Aufenthalt am Standardort."""
    stays = list(stays)
    if find_overlaps(stays):
        raise ValueError("Aufenthalte überschneiden sich; eine Nacht kann nur an einem Ort verbracht werden.")
    stay_per_night: dict[date, Stay] = {}
    for a in stays:
        day = max(a.start, start)
        while day < min(a.end, end):
            stay_per_night[day] = a
            day += ONE_DAY
    nights, day = [], start
    while day < end:
        stay = stay_per_night.get(day)
        nights.append(Night(day, stay.location if stay else default_location, get_category(stay, default_location)))
        day += ONE_DAY
    return nights


def _rate_for(category: str, kind: str, rate: Rate | None) -> tuple[Decimal | None, str]:
    """Tagesansatz und Tarifziffer einer Formularzeile; (None, "") wenn der Ansatz fehlt."""
    if rate is None:
        return None, ""
    if category == INSTITUTION:
        return rate.institution_per_night, INSTITUTION_TARIFF
    if kind == ICS:
        return rate.ics_per_night, ICS_TARIFFS[category].get(rate.intensive_care, "")
    return rate.ha_per_night, HA_TARIFFS[category].get(rate.degree, "")


def calculate_quarter(year: int, quarter: int, stays: Iterable[Stay], default_location: Location,
                      rates: Sequence[Rate], *, start: date | None = None, end: date | None = None) -> Quarter:
    """Zeilen für das Formular 318.632.2 (HE-06) mit Kontrollbetrag (HE-07).

    ``start``/``end`` schränken die Periode innerhalb des Quartals ein (Beginn/Ende des Anspruchs). Pro
    Ansatzperiode und Kategorie gibt es eine HE-Zeile und, wenn ein IPZ-Ansatz besteht, eine IPZ-Zeile; der
    Zeitraum ist die Ansatzperiode im Quartal. Der Betrag wird pro Zeile auf 1 Rappen gerundet. Nächte ohne
    Entschädigung erscheinen nur im Kontrollblatt.
    """
    q_start, q_end = get_quarter_bounds(year, quarter)
    start = max(start or q_start, q_start)
    end = min(end or q_end, q_end)
    result = Quarter(year, quarter, start, end)
    if end <= start:
        return result
    result.nights_list = assign_nights(start, end, stays, default_location)

    # Ansatzperioden im Quartal: (erste Nacht, Morgen nach der letzten Nacht, Ansatz)
    periods: list[list] = []
    for n in result.nights_list:
        rate = find_rate(rates, n.day)
        if periods and periods[-1][2] == rate:
            periods[-1][1] = n.day + ONE_DAY
        else:
            periods.append([n.day, n.day + ONE_DAY, rate])

    missing_institution_rate = False
    for p_start, p_end, rate in periods:
        counts = {c: 0 for c in BILLED_CATEGORIES}
        for n in result.nights_list:
            if p_start <= n.day < p_end and n.category in counts:
                counts[n.category] += 1
        for category in BILLED_CATEGORIES:
            if not counts[category]:
                continue
            kinds = [HA] if category == INSTITUTION or (rate and not rate.ics_per_night) else [HA, ICS]
            if rate is None:
                kinds = [HA]
            for kind in kinds:
                per_night, tariff = _rate_for(category, kind, rate)
                if category == INSTITUTION and rate is not None and per_night is None:
                    missing_institution_rate = True
                per_night = per_night or Decimal("0")
                result.lines.append(Line(category, kind, p_start, p_end, rate, counts[category], per_night, tariff,
                                         round_to_centime(counts[category] * per_night)))

    without_rate = sum(1 for n in result.nights_list
                       if n.category in BILLED_CATEGORIES and find_rate(rates, n.day) is None)
    if without_rate:
        result.notes.append(f"Für {without_rate} Nächte ist kein HE-Ansatz erfasst; Betrag 0.")
    if missing_institution_rate:
        result.notes.append("Für Nächte in einer Institution (1/4d) ist kein Ansatz erfasst; Betrag 0. "
                            "Den Ansatz gemäss Verfügung beim HE-Ansatz eintragen.")
    unconfirmed = sum(1 for n in result.nights_list if n.location.category == HOSPITAL and n.category == NO_ALLOWANCE)
    if unconfirmed:
        result.notes.append(
            f"{unconfirmed} Spitalnächte ohne Bestätigung werden nicht vergütet («keine Entschädigung»). "
            "Liegt die Bestätigung vor, dass die Anwesenheit der Eltern notwendig war, beim Aufenthalt eintragen.")
    return result


def build_snapshot(result: Quarter) -> dict:
    """HE-12: JSON-fähiger, unveränderlicher Stand eines Quartals beim Einreichen (Beträge und Daten als
    Text): Zeilen des Formulars 318.632.2, Nächte pro Spalte und Ort, Nächte pro Tag, Hinweise."""
    return {
        "year": result.year, "quarter": result.quarter,
        "start": result.start.isoformat(), "end": result.end.isoformat(),
        "lines": [{"category": z.category, "category_text": z.category_text, "kind": z.kind, "label": z.label,
                   "start": z.start.isoformat(), "last_night": z.last_night.isoformat(), "nights": z.nights,
                   "rate_per_night": str(z.rate_per_night), "tariff_code": z.tariff_code,
                   "amount": str(z.amount), "supporting_document": z.supporting_document}
                  for z in result.lines],
        "total": str(result.total),
        "nights": result.nights,
        "nights_by_column": [{"column": c, "category_text": t, "nights": n}
                             for c, t, n in result.count_nights_by_column()],
        "nights_by_location": [{"location": loc.name, "nights": n} for loc, n in result.count_nights_by_location()],
        "night_list": [{"day": n.day.isoformat(), "location": n.location.name, "column": n.column}
                       for n in result.nights_list],
        "notes": list(result.notes),
        "supporting_documents": result.supporting_documents,
    }


def build_control_sheet(result: Quarter) -> list[ControlSheetMonth]:
    """HE-11: pro Monat des Quartals jeder Tag mit der Spalte seiner Nacht (None ausserhalb des Anspruchs)."""
    column_per_day = {n.day: n.column for n in result.nights_list}
    q_start, _ = get_quarter_bounds(result.year, result.quarter)
    months = []
    for month in range(q_start.month, q_start.month + 3):
        last = calendar.monthrange(result.year, month)[1]
        months.append(ControlSheetMonth(result.year, month, [
            (d, column_per_day.get(date(result.year, month, d))) for d in range(1, last + 1)]))
    return months


# --- Monatsmaske (HE-10) --------------------------------------------------------------------------

def plan_month(stays: Iterable[Stay], month_start: date, month_end: date, nights: Mapping[date, Location],
               default_location: Location, *, join_before: bool = True, join_after: bool = True) -> list[Stay]:
    """Aufenthalte nach dem Speichern der Monatsmaske.

    ``stays``: bestehende Aufenthalte mit Nächten im Monat; ``nights``: gewählter Ort pro Nacht in
    [month_start, month_end), fehlende Nächte am Standardort. Ergebnis: die Aufenthalte, die an die Stelle von
    ``stays`` treten. Teile ausserhalb des Monats bleiben erhalten; aufeinanderfolgende Nächte am gleichen Ort
    ergeben einen Aufenthalt, am Monatsrand zusammen mit dem Nachbarstück, wenn ``join_before``/``join_after``
    (nicht über ein gesperrtes Quartal hinweg). Bemerkung und Spitalbestätigung gehen auf einen neuen Aufenthalt
    über, der einen bisherigen am gleichen Ort überdeckt; ``key`` bleibt beim ersten solchen Aufenthalt
    (``key`` None = neu anlegen).
    """
    stays = sorted(stays, key=lambda a: a.start)
    runs: list[list] = []  # [start, end, location]
    day = month_start
    while day < month_end:
        location = nights.get(day, default_location)
        if runs and runs[-1][2] == location and runs[-1][1] == day:
            runs[-1][1] = day + ONE_DAY
        elif location != default_location:
            runs.append([day, day + ONE_DAY, location])
        day += ONE_DAY

    before = [a for a in stays if a.start < month_start]
    after = [a for a in stays if a.end > month_end]
    result: list[Stay] = []
    used_keys: set = set()

    def inherit(start: date, end: date, location: Location) -> tuple:
        """(key, Bestätigung, Bemerkung) des ersten bisherigen Aufenthalts am gleichen Ort mit gemeinsamer Nacht."""
        for a in stays:
            if a.location == location and a.start < end and a.end > start:
                key = a.key if a.key is not None and a.key not in used_keys else None
                used_keys.add(key)
                return key, a.parents_presence_confirmed, a.remark
        return None, False, ""

    for a in before:  # Teil vor dem Monat
        piece_end = min(a.end, month_start)
        if join_before and runs and runs[0][0] == month_start and runs[0][2] == a.location and piece_end == month_start:
            runs[0][0] = a.start
            continue
        result.append(Stay(a.start, piece_end, a.location, a.key, a.parents_presence_confirmed, a.remark))
        used_keys.add(a.key)
    tail = []
    for a in after:  # Teil nach dem Monat
        piece_start = max(a.start, month_end)
        if join_after and runs and runs[-1][1] == month_end and runs[-1][2] == a.location and piece_start == month_end:
            runs[-1][1] = a.end
            continue
        tail.append(a)
    for start, end, location in runs:
        key, confirmed, remark = inherit(start, end, location)
        result.append(Stay(start, end, location, key, confirmed, remark))
    for a in tail:
        key = a.key if a.key not in used_keys else None
        used_keys.add(a.key)
        result.append(Stay(max(a.start, month_end), a.end, a.location, key, a.parents_presence_confirmed, a.remark))
    return sorted(result, key=lambda a: a.start)


def compare_stays(old: Iterable[Stay], new: Iterable[Stay]) -> tuple[list[Stay], list[Stay]]:
    """HE-10/PLA-13: (zu löschende, neu anzulegende) Aufenthalte, wenn ``new`` an die Stelle von ``old`` tritt;
    unveränderte Aufenthalte bleiben."""
    old, new = list(old), list(new)
    unchanged = set(old) & set(new)
    return [s for s in old if s not in unchanged], [s for s in new if s not in unchanged]


def plan_nights(stays: Iterable[Stay], changes: Mapping[date, Location], default_location: Location,
                is_locked: Callable[[date], bool]) -> list[Stay]:
    """PLA-13/HE-13: Aufenthalte, nachdem für einzelne Nächte (auch über Monatsgrenzen) ein neuer Ort gilt.

    ``stays``: alle Aufenthalte, die eine geänderte Nacht enthalten oder an eine angrenzen; ``changes``: neuer Ort
    pro Nacht. Monat für Monat wie die Monatsmaske (``plan_month``); jeder Monat sieht das Ergebnis des
    vorherigen. ``is_locked(day)``: Nacht in einem eingereichten Quartal; über eine solche Nacht hinweg wird nicht
    zusammengefügt. Ergebnis: die Aufenthalte, die an die Stelle von ``stays`` treten (``compare_stays``).
    """
    current = list(stays)
    for year, month in sorted({(day.year, day.month) for day in changes}):
        start = date(year, month, 1)
        end = date(year, month, calendar.monthrange(year, month)[1]) + ONE_DAY
        # mit einem Tag Rand: ein Aufenthalt, der genau am Monatsrand endet bzw. beginnt, wird angefügt
        old = [s for s in current if s.start < end + ONE_DAY and s.end > start - ONE_DAY]
        nights = {n.day: n.location for n in assign_nights(start, end, old, default_location)}
        nights.update({day: loc for day, loc in changes.items() if start <= day < end})
        new = plan_month(old, start, end, nights, default_location,
                         join_before=not is_locked(start - ONE_DAY), join_after=not is_locked(end))
        current = [s for s in current if s not in old] + new
    return sorted(current, key=lambda s: s.start)


# --- Ort nach Muster (HE-13) -----------------------------------------------------------------------

#: HE-13: höchstens so viele Nächte auf einmal (ein Jahr wie PLA-13)
MAX_PATTERN_NIGHTS = 366


@dataclass(frozen=True)
class PatternPlan:
    """HE-13: Ergebnis eines Musters; jede Nacht des Musters steht in genau einer Liste."""

    changes: dict[date, Location]
    #: schon am gewählten Ort
    unchanged: list[date] = field(default_factory=list)
    #: in einem eingereichten Quartal (gesperrt)
    locked: list[date] = field(default_factory=list)
    #: der Morgen danach liegt in den Schulferien
    holiday: list[date] = field(default_factory=list)
    #: schon an einem anderen Ort als zu Hause (ohne «überschreiben»)
    occupied: list[date] = field(default_factory=list)


def plan_pattern(start: date, end: date, weekdays: Container[int], location: Location,
                 current: Mapping[date, Location], default_location: Location, *,
                 holidays: Container[date] = (), locked: Container[date] = (), overwrite: bool = False) -> PatternPlan:
    """HE-13: Ort für die Nächte in [start, end), deren Abend auf einen der ``weekdays`` fällt (0 = Montag; Nacht
    Mittwoch auf Donnerstag = 2).

    ``current``: bisheriger Ort pro Nacht; ``holidays``: Ferientage (eine Nacht entfällt, wenn der Morgen danach
    ein Ferientag ist, also kein Schultag folgt; leer = Ferien nicht auslassen); ``locked``: Nächte in
    eingereichten Quartalen; ``overwrite``: auch Nächte an einem anderen Ort als zu Hause ändern.
    """
    plan = PatternPlan({})
    day = start
    while day < end:
        if day.weekday() in weekdays:
            if current[day] == location:
                plan.unchanged.append(day)
            elif day in locked:
                plan.locked.append(day)
            elif day + ONE_DAY in holidays:
                plan.holiday.append(day)
            elif current[day] != default_location and not overwrite:
                plan.occupied.append(day)
            else:
                plan.changes[day] = location
        day += ONE_DAY
    return plan
