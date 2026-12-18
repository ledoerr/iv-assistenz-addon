from django.urls import path

from . import views

urlpatterns = [
    path("system/", views.overview, name="system"),
    path("system/sicherung/", views.request_backup, name="sicherung_ausloesen"),  # SEC-04
    path("system/mandant/neu/", views.new_tenant, name="mandant_neu"),
    path("system/mandant/<int:insured_person_id>/verwaltung/", views.first_administration, name="erste_verwaltung"),
    path("system/mandant/<int:insured_person_id>/freischalten/", views.elevate, name="freischalten"),
    path("system/freischaltungen/", views.elevation_log, name="freischaltungen"),
    path("system/freischaltungen/<int:elevation_id>/beenden/", views.end_elevation, name="freischaltung_beenden"),
    path("system/iv-ansaetze/", views.di_rates, name="iv_ansaetze"),
    path("system/iv-ansaetze/neu/", views.di_rate, name="iv_ansatz_neu"),
    path("system/iv-ansaetze/<int:pk>/", views.di_rate, name="iv_ansatz"),
    path("system/iv-ansaetze/<int:pk>/loeschen/", views.delete_di_rate, name="iv_ansatz_loeschen"),
    path("system/konten/", views.accounts, name="konten"),
    path("system/konten/neu/", views.new_account, name="konto_neu"),
    path("system/konten/<int:user_id>/aktiv/", views.set_account_active, name="konto_aktiv"),
    path("system/konten/<int:user_id>/passwort/", views.set_password, name="konto_passwort"),
    path("system/konten/<int:user_id>/zweiter-faktor/", views.reset_second_factor, name="konto_zweiter_faktor"),
    path("system/archiv/", views.archive, name="system_archiv"),
    path("system/datenexport/", views.data_export, name="system_datenexport"),
    path("system/datenexport/alle.zip", views.full_data_export, name="system_datenexport_zip"),
    path("system/datenexport/datenbank.sqlite3", views.database_copy, name="system_datenbank"),
    path("system/archiv/<int:version_id>/", views.archived_snapshot, name="system_archiv_version"),
    path("system/angehoerige/<int:pk>/aktiv/", views.set_relative_active, name="angehoerige_aktiv"),
    path("system/loeschen/<str:kind>/<int:pk>/", views.delete_permanently, name="endgueltig_loeschen"),
]
