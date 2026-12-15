"""PLA: Einsatzplanung und Jahresübersicht – reine Regeln ohne Django.

PLA-08: Kürzel aus zwei Grossbuchstaben für Orte, Assistenzpersonen (pro Mandant) und betreute Personen,
von der App vorgeschlagen und eindeutig innerhalb der jeweiligen Art.
PLA-01/03/09: geplante Nachtwachen eines Monats vergleichen, Sperren und Hinweise.
PLA-06/07: Schuljahr, Nächte pro Monat nach Ort (Heim, Spital, zu Hause), Aufteilung von «zu Hause» nach
erfassten Nachtwachen, Abweichungen Plan/Erfassung; Summen geprüft gegen die Tage des Monats.
"""

from __future__ import annotations

import calendar
import re
import string
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date

ABBREVIATION_LENGTH = 2
_ABBREVIATION = re.compile(r"[A-ZÄÖÜ]{2}")


def normalize_abbreviation(value: str | None) -> str:
    """Kürzel wie gespeichert: ohne Leerzeichen, in Grossbuchstaben."""
    return (value or "").strip().upper()


def check_abbreviation(value: str, taken: Iterable[str]) -> str | None:
    """PLA-08: Fehlermeldung zum (normalisierten) Kürzel oder None."""
    if not _ABBREVIATION.fullmatch(value):
        return "Das Kürzel besteht aus genau zwei Buchstaben."
    if value in set(taken):
        return f"Das Kürzel «{value}» ist schon vergeben."
    return None


def _letters(text: str) -> str:
    return "".join(c for c in normalize_abbreviation(text) if c.isalpha())


def suggest_abbreviation(name: str, taken: Iterable[str], last_name: str = "") -> str:
    """PLA-08: leicht verständlicher Vorschlag, der noch frei ist.

    Reihenfolge: die ersten zwei Buchstaben des Namens (Marta → MA); bei Kollision der erste Buchstabe mit dem
    nächsten Buchstaben des Namens (MR, MT …), danach mit dem Anfangsbuchstaben des Nachnamens, zuletzt mit einem
    beliebigen freien Buchstaben. Ohne verwendbaren Namen bzw. wenn alles vergeben ist: leer.
    """
    taken = set(taken)
    letters = _letters(name) or _letters(last_name)
    if not letters:
        return ""
    first = letters[0]
    candidates = [first + c for c in letters[1:]]
    candidates += [first + c for c in _letters(last_name)[:1]]
    candidates += [first + c for c in string.ascii_uppercase]
    for candidate in candidates:
        if candidate not in taken:
            return candidate
    return ""


# --- Geplante Nachtwachen (PLA-01, PLA-03, PLA-09) ---------------------------------------------------

NOT_AT_HOME_HINT = "Nacht nicht zu Hause"


@dataclass(frozen=True)
class PlanChange:
    """Geänderte Nacht: bisher geplante und neue Anstellung (None = keine Nachtwache)."""

    day: date
    old: int | None
    new: int | None


def compare_plans(old: Mapping[date, int], new: Mapping[date, int | None]) -> list[PlanChange]:
    """Änderungen für die Nächte in ``new`` (Nächte ohne Angabe bleiben unverändert)."""
    return [PlanChange(day, old.get(day), employment_id)
            for day, employment_id in sorted(new.items()) if old.get(day) != employment_id]


REMARK_MAX_LENGTH = 200


def find_remark_changes(old: Mapping[date, tuple[int, str]], new: Mapping[date, int | None],
                        remarks: Mapping[date, str]) -> dict[date, str]:
    """PLA-01: geänderte Bemerkungen in Nächten, deren geplante Person gleich bleibt (``old``: Nacht → (Anstellung,
    Bemerkung)); Nächte mit neuer Person erhalten die Bemerkung mit der Änderung der Planung."""
    return {day: remark for day, remark in sorted(remarks.items())
            if day in old and new.get(day, old[day][0]) == old[day][0] and old[day][1] != remark}


def check_remarks(plan: Mapping[date, int | None], remarks: Mapping[date, str]) -> str | None:
    """PLA-01: Bemerkung nur zu einer geplanten Nachtwache und höchstens 200 Zeichen; Fehlermeldung oder None."""
    for day, remark in sorted(remarks.items()):
        if len(remark) > REMARK_MAX_LENGTH:
            return f"Bemerkung zum {day:%d.%m.}: höchstens {REMARK_MAX_LENGTH} Zeichen."
        if remark and plan.get(day) is None:
            return f"Bemerkung zum {day:%d.%m.}: nur zu einer geplanten Nachtwache."
    return None


def find_locked_changes(changes: Iterable[PlanChange], locked: set[tuple[int, int, int]]) -> list[PlanChange]:
    """PLA-01: Änderungen, die eine Anstellung in einem eingereichten oder freigegebenen Monat betreffen.

    ``locked``: (Anstellung, Jahr, Monat) mit gesperrtem Monat; betroffen sind bisherige und neue Anstellung."""
    return [c for c in changes
            if any(e is not None and (e, c.day.year, c.day.month) in locked for e in (c.old, c.new))]


def get_plan_hint(planned: bool, at_home: bool) -> str:
    """PLA-09: Hinweis zu einer Nacht; leer, wenn alles passt."""
    return NOT_AT_HOME_HINT if planned and not at_home else ""


# --- Jahresübersicht und Summen (PLA-06, PLA-07) -----------------------------------------------------

#: Art des Orts für die Summen (PLA-07): Heim/Institution/Internat, Spital, zu Hause
CARE_HOME, HOSPITAL, HOME = "care_home", "hospital", "home"
#: Abweichung zwischen Planung und Erfassung (PLA-06). Erfasst, aber nicht geplant ist keine Abweichung: die
#: Verwaltung kann solche Nächte in die Planung übernehmen (`find_nights_to_adopt`).
PLANNED_NOT_RECORDED = "geplant, nicht erfasst"
SCHOOL_YEAR_FIRST_MONTH = 7  # Schuljahr Juli bis Juni


class TotalsMismatch(ValueError):
    """PLA-07: Summen ergeben nicht die Tage des Monats bzw. die Aufteilung von «zu Hause» stimmt nicht."""


def get_location_kind(category: str, default: bool) -> str:
    """PLA-07: Standardort = zu Hause, Kategorie «hospital» = Spital, alle übrigen Orte = Heim/Institution/Internat."""
    if default:
        return HOME
    return HOSPITAL if category == HOSPITAL else CARE_HOME


def get_school_year(day: date) -> int:
    """Startjahr des Schuljahres (Juli bis Juni), in dem ``day`` liegt."""
    return day.year if day.month >= SCHOOL_YEAR_FIRST_MONTH else day.year - 1


def get_school_year_bounds(start_year: int) -> tuple[date, date]:
    """Erste Nacht des Schuljahres und erster Tag danach (exklusiv)."""
    return date(start_year, SCHOOL_YEAR_FIRST_MONTH, 1), date(start_year + 1, SCHOOL_YEAR_FIRST_MONTH, 1)


def list_school_year_months(start_year: int) -> list[tuple[int, int]]:
    """(Jahr, Monat) von Juli bis Juni."""
    return [(start_year + (m < SCHOOL_YEAR_FIRST_MONTH), m)
            for m in list(range(SCHOOL_YEAR_FIRST_MONTH, 13)) + list(range(1, SCHOOL_YEAR_FIRST_MONTH))]


@dataclass(frozen=True)
class OverviewNight:
    """Eine Nacht der Übersicht: Ort, geplante und erfasste Nachtwachen, Abweichungen und Hinweise."""

    day: date
    location: object  # Schlüssel des Orts (für «Nächte pro Ort»)
    kind: str  # CARE_HOME | HOSPITAL | HOME
    planned: int | None = None  # Anstellung der geplanten Nachtwache
    recorded: tuple[int, ...] = ()  # Anstellungen mit erfasster Nachtwache (nur diese zählen, A-6)
    deviations: tuple[str, ...] = ()
    hint: str = ""
    #: PLA-09: Nachtwache ausser Haus von der Verwaltung bestätigt (z. B. Begleitung im Spital)
    away_confirmed: bool = False

    @property
    def at_home(self) -> bool:
        return self.kind == HOME

    @property
    def unplanned(self) -> bool:
        """Erfasste Nachtwache, die nicht (bzw. für eine andere Person) geplant ist – keine Abweichung."""
        return any(e != self.planned for e in self.recorded)

    @property
    def needs_attention(self) -> bool:
        """Abweichung oder offener Hinweis (Symbol ⚠ in der Übersicht)."""
        return bool(self.deviations or self.hint)

    @property
    def can_confirm_away(self) -> bool:
        """PLA-09: erfasste Nachtwache in einer Nacht ausser Haus, noch nicht bestätigt."""
        return bool(self.recorded) and not self.at_home and not self.away_confirmed


def get_deviations(day: date, planned: int | None, recorded: Iterable[int], today: date) -> tuple[str, ...]:
    """PLA-06: geplant, aber nach der Nacht nicht (bzw. von einer anderen Person) erfasst."""
    if planned is not None and planned not in set(recorded) and day < today:
        return (PLANNED_NOT_RECORDED,)
    return ()


def build_night(day: date, location, kind: str, planned: int | None, recorded: Iterable[int],
                today: date, away_confirmed: bool = False) -> OverviewNight:
    """Eine Nacht der Übersicht; eine bestätigte Nachtwache ausser Haus erhält keinen Hinweis mehr (PLA-09)."""
    recorded = tuple(sorted(set(recorded)))
    hint = "" if away_confirmed else get_plan_hint(planned is not None or bool(recorded), kind == HOME)
    return OverviewNight(day, location, kind, planned, recorded, get_deviations(day, planned, recorded, today),
                         hint, away_confirmed)


def find_night_suggestions(planned: Mapping[date, bool], recorded: Iterable[date], today: date) -> list[date]:
    """PLA-04: geplante Nächte einer Anstellung, die die Assistenzperson bestätigen soll.

    ``planned``: Nacht → Vorschlag verworfen; ``recorded``: Nächte mit erfasster Nachtwache dieser Anstellung.
    Vorgeschlagen wird, wenn die Nacht vorbei ist (Datum vor heute), noch nicht erfasst und nicht verworfen."""
    recorded = set(recorded)
    return sorted(day for day, dismissed in planned.items() if day < today and not dismissed and day not in recorded)


def find_nights_to_adopt(nights: Iterable[OverviewNight], allowed: set[int]) -> dict[date, int]:
    """PLA-06: erfasste, nicht geplante Nachtwachen, die in die Planung übernommen werden können.

    Nur Nächte mit genau einer erfassten Nachtwache (die Planung kennt eine pro Nacht) und nur für Anstellungen in
    ``allowed`` (leisten Nachtwachen, Monat nicht gesperrt)."""
    return {n.day: n.recorded[0] for n in nights
            if n.unplanned and len(n.recorded) == 1 and n.recorded[0] in allowed}


@dataclass(frozen=True)
class NightTotals:
    """PLA-07: Summen eines Monats bzw. Schuljahres; jede Nacht genau einmal."""

    days: int
    care_home: int
    hospital: int
    home: int
    with_night_shift: int  # zu Hause mit erfasster Nachtwache
    by_relatives: int  # zu Hause ohne Nachtwache
    by_location: dict = field(default_factory=dict)  # Ort → Nächte
    by_assistant: dict = field(default_factory=dict)  # Anstellung → erfasste Nachtwachen (alle Orte)
    notices: int = 0  # Nächte mit Abweichung oder offenem Hinweis (⚠)
    #: PLA-07 (12.12.2026): zum Vergleich auch die geplanten Werte; sie zählen nicht in die Summen oben
    planned_with_night_shift: int = 0  # zu Hause mit geplanter Nachtwache
    by_assistant_planned: dict = field(default_factory=dict)  # Anstellung → geplante Nachtwachen (alle Orte)

    @property
    def planned_by_relatives(self) -> int:
        """Zu Hause ohne geplante Nachtwache; mit ``planned_with_night_shift`` zusammen gleich «zu Hause»."""
        return self.home - self.planned_with_night_shift

    def check(self) -> NightTotals:
        """Invariante: Heim + Spital + zu Hause = Tage; mit Nachtwache + durch Angehörige = zu Hause."""
        if self.care_home + self.hospital + self.home != self.days:
            raise TotalsMismatch(f"Heim {self.care_home} + Spital {self.hospital} + zu Hause {self.home} "
                                 f"ergibt nicht {self.days} Tage.")
        if self.with_night_shift + self.by_relatives != self.home:
            raise TotalsMismatch(f"Mit Nachtwache {self.with_night_shift} + durch Angehörige {self.by_relatives} "
                                 f"ergibt nicht zu Hause {self.home}.")
        if sum(self.by_location.values()) != self.days:
            raise TotalsMismatch("Die Nächte pro Ort ergeben nicht die Tage.")
        return self


def _count(nights: Iterable[OverviewNight], days: int) -> NightTotals:
    nights = list(nights)
    kinds = Counter(n.kind for n in nights)
    home_with = sum(1 for n in nights if n.kind == HOME and n.recorded)
    by_assistant = Counter(e for n in nights for e in n.recorded)
    return NightTotals(days, kinds[CARE_HOME], kinds[HOSPITAL], kinds[HOME], home_with, kinds[HOME] - home_with,
                       dict(Counter(n.location for n in nights)), dict(by_assistant),
                       sum(1 for n in nights if n.needs_attention),
                       sum(1 for n in nights if n.kind == HOME and n.planned is not None),
                       dict(Counter(n.planned for n in nights if n.planned is not None)))


def summarize_month(year: int, month: int, nights: Iterable[OverviewNight]) -> NightTotals:
    """PLA-07: Summen eines Monats aus seinen Nächten, geprüft gegen die Tage des Kalenders."""
    nights = [n for n in nights if (n.day.year, n.day.month) == (year, month)]
    return _count(nights, calendar.monthrange(year, month)[1]).check()


def add_totals(totals: Iterable[NightTotals]) -> NightTotals:
    """Summe mehrerer Monate (Schuljahr), wieder geprüft."""
    totals = list(totals)
    by_location, by_assistant, by_assistant_planned = Counter(), Counter(), Counter()
    for t in totals:
        by_location.update(t.by_location)
        by_assistant.update(t.by_assistant)
        by_assistant_planned.update(t.by_assistant_planned)
    return NightTotals(sum(t.days for t in totals), sum(t.care_home for t in totals), sum(t.hospital for t in totals),
                       sum(t.home for t in totals), sum(t.with_night_shift for t in totals),
                       sum(t.by_relatives for t in totals), dict(by_location), dict(by_assistant),
                       sum(t.notices for t in totals), sum(t.planned_with_night_shift for t in totals),
                       dict(by_assistant_planned)).check()


@dataclass(frozen=True)
class SchoolYear:
    start_year: int
    months: list[tuple[int, int, NightTotals]]  # (Jahr, Monat, Summen) Juli bis Juni
    total: NightTotals

    @property
    def label(self) -> str:
        return f"{self.start_year}/{(self.start_year + 1) % 100:02d}"


def summarize_school_year(start_year: int, nights: Iterable[OverviewNight]) -> SchoolYear:
    """PLA-07: Summen pro Monat und für das Schuljahr; jede Nacht des Schuljahres muss genau einmal vorkommen."""
    nights = list(nights)
    first, end = get_school_year_bounds(start_year)
    days = [n.day for n in nights]
    if len(set(days)) != len(days) or any(not first <= d < end for d in days):
        raise TotalsMismatch("Jede Nacht des Schuljahres muss genau einmal vorkommen.")
    months = [(y, m, summarize_month(y, m, nights)) for y, m in list_school_year_months(start_year)]
    return SchoolYear(start_year, months, add_totals(t for _, _, t in months))
