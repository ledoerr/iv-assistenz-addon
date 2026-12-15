"""Schweizer Zahlenformat: 1'234.50 und Prozentsätze."""

from datetime import datetime
from decimal import Decimal, InvalidOperation

from django import template
from django.utils import timezone

from utilities import durations

register = template.Library()


def _dec(wert):
    if wert is None or wert == "":
        return None
    try:
        return Decimal(str(wert))
    except InvalidOperation:
        return None


@register.filter
def chf(wert):
    d = _dec(wert)
    if d is None:
        return wert or ""
    d = d.quantize(Decimal("0.01"))
    vorzeichen = "-" if d < 0 else ""
    ganz, _, rest = f"{abs(d):.2f}".partition(".")
    gruppen = []
    while len(ganz) > 3:
        gruppen.insert(0, ganz[-3:])
        ganz = ganz[:-3]
    gruppen.insert(0, ganz)
    return f"{vorzeichen}{chr(39).join(gruppen)}.{rest}"


@register.filter
def franken(wert):
    """Ganze Franken wie im Lohnausweis (Formular 11): 3'001; Rappen werden kaufmännisch gerundet."""
    d = _dec(wert)
    if d is None:
        return wert or ""
    from decimal import ROUND_HALF_UP
    return chf(d.quantize(Decimal("1"), rounding=ROUND_HALF_UP))[:-3]


@register.filter
def prozent(wert):
    d = _dec(wert)
    if d is None:
        return wert or ""
    return f"{(d * 100).normalize():f}".rstrip("0").rstrip(".") + " %" if d else "0 %"


@register.filter
def zahl(wert):
    d = _dec(wert)
    if d is None:
        return wert or ""
    return f"{d.normalize():f}"


@register.filter
def dauer(wert):
    """ERF-15: Stunden als «1 h 45 min»."""
    d = _dec(wert)
    if d is None:
        return wert or ""
    return durations.format_duration(d)


@register.filter
def zeitpunkt(iso):
    if not iso:
        return ""
    dt = datetime.fromisoformat(iso)
    return timezone.localtime(dt).strftime("%d.%m.%Y %H:%M")
