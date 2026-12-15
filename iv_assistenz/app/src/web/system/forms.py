"""MAN-15: Formulare des Systembereichs (reine `forms.Form`, NFA-07).

Sie prüfen nur das Format; Rechte, Eindeutigkeit und Passwortregeln prüfen Manager und ResourceAccess.
Die Feldnamen der IV-Ansätze sind die der Datenschicht (Test in `tests/test_web_clients.py`).
"""

from decimal import Decimal

from django import forms

from managers import access
from managers.access import ElevationInput, SystemAdministratorInput
from managers.tenant import RelativeInput, TenantInput
from web.common.forms import RELATIONSHIPS, date_input


def _amount(label, initial):
    return forms.DecimalField(label=label, max_digits=10, decimal_places=2, initial=Decimal(initial))


class NewTenantForm(forms.Form):
    first_name = forms.CharField(label="Vorname", max_length=100)
    name = forms.CharField(label="Name", max_length=100)

    def to_input(self) -> TenantInput:
        return TenantInput(self.cleaned_data["first_name"], self.cleaned_data["name"])


class DisabilityInsuranceRatesForm(forms.Form):
    """STA-05: IV-Ansätze, für alle Mandanten gleich."""

    valid_from = forms.DateField(label="Gültig ab", widget=date_input())
    hour_standard = _amount("Stunde Standardqualifikation", "35.30")
    hour_special = _amount("Stunde besondere Qualifikation", "52.95")
    night = _amount("Nachtpauschale", "169.10")


def _password(label="Passwort"):
    return forms.CharField(label=label, strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
                           help_text="Mindestens 8 Zeichen, nicht nur Ziffern, nicht zu ähnlich wie der Benutzername.")


class SystemAdministratorForm(forms.Form):
    """MAN-15: weiteres Konto «Systemadministrator» (Anmeldung mit Passwort und zweitem Faktor)."""

    username = forms.CharField(label="Benutzername", max_length=150)
    email = forms.EmailField(label="E-Mail")
    password = _password()

    def to_input(self) -> SystemAdministratorInput:
        return SystemAdministratorInput(self.cleaned_data["username"], self.cleaned_data["email"],
                                        self.cleaned_data["password"])


class PasswordForm(forms.Form):
    """MAN-15, SEC-01: Passwort setzen; beim eigenen Konto zuerst das bisherige (`own`)."""

    current_password = forms.CharField(label="Bisheriges Passwort", strip=False, widget=forms.PasswordInput(
        attrs={"autocomplete": "current-password"}))
    password = _password("Neues Passwort")

    def __init__(self, *args, own: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        if not own:
            del self.fields["current_password"]


class ElevationForm(forms.Form):
    """SEC-07: Freischaltung für einen Mandanten mit Begründung, Dauer und erneuter Anmeldung."""

    reason = forms.CharField(label="Begründung", widget=forms.Textarea(attrs={"rows": 3}),
                             help_text="Wird protokolliert und ist für die Verwaltung des Mandanten sichtbar.")
    minutes = forms.IntegerField(
        label="Dauer", initial=access.ELEVATION_DEFAULT_MINUTES, min_value=access.ELEVATION_STEP_MINUTES,
        max_value=access.ELEVATION_MAX_MINUTES,
        widget=forms.NumberInput(attrs={"type": "range", "step": access.ELEVATION_STEP_MINUTES}),
        help_text="Höchstens 4 Stunden; vorzeitig beenden ist jederzeit möglich.")
    password = forms.CharField(label="Passwort", strip=False,
                               widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))
    code = forms.CharField(label="Code aus der Authenticator-App", max_length=10, widget=forms.TextInput(attrs={
        "autocomplete": "one-time-code", "inputmode": "numeric", "pattern": "[0-9 ]*"}))

    def to_input(self, tenant_id: int) -> ElevationInput:
        d = self.cleaned_data
        return ElevationInput(tenant_id, d["reason"], d["minutes"], d["password"], d["code"])


class FirstAdministrationForm(forms.Form):
    """SEC-07 f): erste Verwaltung eines Mandanten; eine bekannte E-Mail verknüpft die bestehende Person."""

    first_name = forms.CharField(label="Vorname", max_length=100)
    name = forms.CharField(label="Name", max_length=100)
    email = forms.EmailField(label="E-Mail (für Login-Link)", max_length=254)
    relationship = forms.ChoiceField(label="Beziehung", choices=RELATIONSHIPS, initial="parent")

    def to_input(self) -> RelativeInput:
        d = self.cleaned_data
        return RelativeInput(d["first_name"], d["name"], d["email"])
