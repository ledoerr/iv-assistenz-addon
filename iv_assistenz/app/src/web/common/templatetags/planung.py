"""PLA-12/14: Farbe eines Orts in Planung und Übersicht (Orte eckig und farbig, Personen rund und blau)."""

from django import template

register = template.Library()


@register.filter
def ortfarbe(location) -> str:
    """CSS-Klasse aus der Kategorie des Orts; der Standardort ist «zu Hause»."""
    return "ort-home" if location.default else f"ort-{location.category}"
