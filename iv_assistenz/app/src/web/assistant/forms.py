from decimal import Decimal

from django import forms

from web.common.forms import HoursField


class SubmitForm(forms.Form):
    """ERF-12: digitale Bestätigung beim Einreichen."""

    confirmation = forms.BooleanField(
        label="Ich bestätige, dass die erfassten Einsätze vollständig und korrekt sind.", required=True)


class GridEntryForm(forms.Form):
    """ERF-19: Eingabe im Raster. `quick` ist die Schnellwahl (Knopf) und geht den Feldern «h» und «min» vor;
    fehlende Felder lassen den bisherigen Wert stehen."""

    shift = forms.IntegerField(required=False, min_value=1, max_value=2**63 - 1)
    quick = forms.DecimalField(required=False, min_value=0, max_digits=5, decimal_places=2)
    hours = HoursField(label="Stunden", required=False)
    remark = forms.CharField(label="Bemerkung", max_length=200, required=False)

    def get_hours(self):
        """Neue Stunden; None = nicht angegeben (unverändert)."""
        if self.cleaned_data["quick"] is not None:
            return self.cleaned_data["quick"]
        return (self.cleaned_data["hours"] or Decimal("0")) if "hours_0" in self.data else None

    def get_remark(self):
        return self.cleaned_data["remark"] if "remark" in self.data else None


class ConfirmPlannedNightForm(forms.Form):
    """PLA-04: geplante Nachtwache bestätigen, optional mit Stunden am Morgen danach (ERF-13)."""

    morning_hours = HoursField(label="Stunden am Morgen danach", required=False)
