from django import forms

from web.common.forms import HoursField


class SubmitForm(forms.Form):
    """ERF-12: digitale Bestätigung beim Einreichen."""

    confirmation = forms.BooleanField(
        label="Ich bestätige, dass die erfassten Einsätze vollständig und korrekt sind.", required=True)


class ConfirmPlannedNightForm(forms.Form):
    """PLA-04: geplante Nachtwache bestätigen, optional mit Stunden am Morgen danach (ERF-13)."""

    morning_hours = HoursField(label="Stunden am Morgen danach", required=False)
