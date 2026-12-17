"""Startseite, Login-Link und Passwort-Anmeldung (Adressen unverändert)."""

from django.contrib.auth import views as auth_views
from django.urls import include, path

from . import views

account_patterns = [
    path("link/<str:token>/", views.log_in_with_link, name="link"),
    path("passwort/", views.log_in_with_password, name="passwort"),  # SEC-01: nur Systemadministrator
    path("code/", views.log_in_with_code, name="code"),
    path("abmelden/", auth_views.LogoutView.as_view(), name="abmelden"),
    path("mein/", views.my_account, name="mein"),  # SEC-08
    path("email/<str:token>/", views.confirm_email, name="email"),
    path("qr-neu/", views.renew_own_login_qr, name="qr_neu"),  # SEC-09
    path("kalender/", views.own_calendar_feed, name="kalender"),  # PLA-15
]

urlpatterns = [
    path("", views.start, name="start"),
    path("login/", views.request_login_link, name="login"),
    path("login/qr/<str:key>/", views.login_qr, name="login_qr"),  # SEC-09
    path("qr-anzeige/<str:key>/", views.qr_display, name="qr_anzeige"),  # SEC-09, z. B. Home Assistant
    path("kalender/<str:key>.ics", views.calendar_feed, name="kalender_abo"),  # PLA-15 bis PLA-17
    path("konto/", include((account_patterns, "konto"))),
]
