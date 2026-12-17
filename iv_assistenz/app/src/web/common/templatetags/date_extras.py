from datetime import timedelta

from django import template
from django.utils.formats import date_format

register = template.Library()


@register.filter
def add_days(day, days=1):
    return day + timedelta(days=int(days))


@register.filter
def night_label(day):
    """ERF-19: Nacht mit beiden Tagen, z. B. «Nacht Mo 14./15.12.», am Monatsende «Nacht Mo 30.11./1.12.»."""
    after = day + timedelta(days=1)
    start = f"{day.day}." if day.month == after.month else f"{day.day}.{day.month}."
    return f"Nacht {date_format(day, 'D')} {start}/{after.day}.{after.month}."
