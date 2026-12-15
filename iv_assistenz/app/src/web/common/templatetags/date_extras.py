from datetime import timedelta

from django import template

register = template.Library()


@register.filter
def add_days(day, days=1):
    return day + timedelta(days=int(days))
