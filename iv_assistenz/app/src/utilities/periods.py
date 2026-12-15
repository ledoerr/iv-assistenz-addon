"""NFA-07: Monate und Quartale (ohne Django, damit auch Engines sie nutzen dürfen)."""

import calendar
from datetime import date


#: Monatsnamen für Anzeigen (Deutsch)
MONTH_NAMES = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
               "November", "Dezember"]


def format_month_label(year: int, month: int) -> str:
    """«November 2026»"""
    return f"{MONTH_NAMES[month - 1]} {year}"


def get_month_bounds(year: int, month: int) -> tuple[date, date]:
    """Erster und letzter Tag des Monats (beide inklusive)."""
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def get_adjacent_months(year: int, month: int) -> tuple[date, date]:
    """Erster Tag des Vor- und des Folgemonats."""
    previous = date(year - (month == 1), 12 if month == 1 else month - 1, 1)
    following = date(year + (month == 12), 1 if month == 12 else month + 1, 1)
    return previous, following


def list_recent_months(day: date, count: int = 12) -> list[tuple[int, int]]:
    """Die letzten `count` Monate bis und mit dem Monat von `day`, neuester zuerst."""
    year, month, result = day.year, day.month, []
    for _ in range(count):
        result.append((year, month))
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    return result


def get_current_quarter(day: date) -> tuple[int, int]:
    return day.year, (day.month - 1) // 3 + 1


def get_last_completed_quarter(day: date) -> tuple[int, int]:
    """(Jahr, Quartal) des letzten Quartals, das vor `day` geendet hat (im Januar: Q4 des Vorjahres)."""
    year, quarter = get_current_quarter(day)
    return (year - 1, 4) if quarter == 1 else (year, quarter - 1)


def get_adjacent_quarters(year: int, quarter: int) -> tuple[tuple[int, int], tuple[int, int]]:
    """Vor- und Folgequartal als (Jahr, Quartal)."""
    previous = (year - 1, 4) if quarter == 1 else (year, quarter - 1)
    following = (year + 1, 1) if quarter == 4 else (year, quarter + 1)
    return previous, following


def get_quarter_bounds(year: int, quarter: int) -> tuple[date, date]:
    """Erster Tag des Quartals und erster Tag nach dem Quartal (exklusiv; bei HE: Morgen nach der letzten Nacht)."""
    if not 1 <= quarter <= 4:
        raise ValueError("Quartal muss 1 bis 4 sein")
    start = date(year, 3 * quarter - 2, 1)
    end = date(year + 1, 1, 1) if quarter == 4 else date(year, 3 * quarter + 1, 1)
    return start, end


def list_quarters_of(start: date, end: date):
    """(Jahr, Quartal) aller Quartale mit mindestens einem Tag in [start, end)."""
    last = date.fromordinal(end.toordinal() - 1)
    year, quarter = get_current_quarter(start)
    while (year, quarter) <= get_current_quarter(last):
        yield year, quarter
        year, quarter = get_adjacent_quarters(year, quarter)[1]
