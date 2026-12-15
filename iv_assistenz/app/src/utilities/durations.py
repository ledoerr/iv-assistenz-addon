"""ERF-15: Dauer eines Einsatzes in Stunden und Minuten ↔ gespeicherte Dezimalstunden.

Gespeichert und gerechnet wird in Stunden mit zwei Nachkommastellen (wie bisher). Eingegeben wird in Stunden
(auch mit Kommastellen) und Minuten; Kommastellen werden in ganze Minuten umgerechnet. Minuten, die nicht genau in
0,01 h aufgehen (z. B. 10 min = 0,1666… h), werden kaufmännisch auf 0,01 h gerundet (Entscheid 14.12.2026).
"""

from decimal import ROUND_HALF_UP, Decimal

HUNDREDTH = Decimal("0.01")
MINUTES_PER_HOUR = 60


def count_minutes(hours: Decimal, minutes: int = 0) -> int:
    """Ganze Minuten aus Stunden (mit Kommastellen) und Minuten: 1,75 h → 105, 1,7 h + 3 min → 105."""
    return int((Decimal(hours) * MINUTES_PER_HOUR).quantize(Decimal("1"), rounding=ROUND_HALF_UP)) + minutes


def calculate_hours(hours: Decimal, minutes: int = 0) -> Decimal:
    """Dezimalstunden zum Speichern, auf 0,01 h gerundet: (1, 45) → 1.75, (0, 10) → 0.17."""
    total = count_minutes(hours, minutes)
    return (Decimal(total) / MINUTES_PER_HOUR).quantize(HUNDREDTH, rounding=ROUND_HALF_UP)


def split_hours(hours: Decimal) -> tuple[int, int]:
    """Gespeicherte Stunden als (Stunden, Minuten), auf ganze Minuten gerundet: 1.75 → (1, 45), 0.17 → (0, 10)."""
    return divmod(count_minutes(hours), MINUTES_PER_HOUR)


def format_duration(hours: Decimal) -> str:
    """Anzeige «1 h 45 min», «45 min», «2 h»; null Stunden als «0 h»."""
    h, m = split_hours(hours)
    if not m:
        return f"{h} h"
    return f"{h} h {m} min" if h else f"{m} min"
