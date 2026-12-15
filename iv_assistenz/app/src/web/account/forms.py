from django import forms


class LoginLinkForm(forms.Form):
    email = forms.EmailField(label="E-Mail", widget=forms.EmailInput(attrs={"autocomplete": "email"}))


class PasswordForm(forms.Form):
    """SEC-01: erster Schritt der Anmeldung des Systemadministrators."""

    username = forms.CharField(label="Benutzername", max_length=150,
                               widget=forms.TextInput(attrs={"autocomplete": "username", "autofocus": True}))
    password = forms.CharField(label="Passwort", strip=False,
                               widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))


class CodeForm(forms.Form):
    """SEC-01: zweiter Schritt, sechsstelliger Code aus der Authenticator-App."""

    code = forms.CharField(label="Code aus der Authenticator-App", max_length=10, widget=forms.TextInput(attrs={
        "autocomplete": "one-time-code", "inputmode": "numeric", "pattern": "[0-9 ]*", "autofocus": True}))


class EmailChangeForm(forms.Form):
    """SEC-08: neue Adresse; sie gilt erst nach Bestätigung per Link."""

    email = forms.EmailField(label="Neue E-Mail-Adresse", widget=forms.EmailInput(attrs={"autocomplete": "email"}))
