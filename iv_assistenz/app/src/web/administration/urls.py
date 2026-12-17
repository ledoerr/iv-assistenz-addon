"""MAN-11: Alle Verwaltungsseiten liegen unter dem Mandanten (Namensraum `verwaltung`, Adressen unverändert)."""

from django.urls import path

from . import helplessness_allowance as ha
from . import master_data, ods_import, payroll, reports, views

M = "<int:insured_person_id>/"
A = M + "assistenz/<int:employment_id>/"

urlpatterns = [
    path("", views.start, name="start"),
    path(M, views.cockpit, name="cockpit"),
    path(M + "assistenz/", views.assistance, name="assistenz"),
    path(A, views.employment, name="anstellung"),
    path(A + "ods-import/", ods_import.ods_import, name="ods_import"),
    path(A + "login-qr/", views.login_qr, name="login_qr"),  # SEC-09
    path(A + "login-qr.pdf", views.login_qr_card, name="login_qr_pdf"),
    path(A + "<int:year>/<int:month>/", payroll.month_detail, name="monat"),
    path(A + "<int:year>/<int:month>/freigeben/", payroll.approve, name="freigeben"),
    path(A + "<int:year>/<int:month>/zurueckweisen/", payroll.reject, name="zurueckweisen"),
    path(A + "<int:year>/<int:month>/pdf/<str:variant>/", payroll.pdf, name="pdf"),
    path(A + "<int:year>/<int:month>/dokumente.zip", payroll.documents_package, name="monat_zip"),  # DOS-11
    path(M + "archiv/<int:pk>/<str:variant>/", payroll.archived_pdf, name="archiv"),
    path(M + "he/", ha.overview, name="he"),
    path(M + "he/<int:year>/<int:quarter>/", ha.quarter, name="he_quartal"),
    path(M + "he/<int:year>/<int:quarter>/kontrollblatt.pdf", ha.control_sheet, name="he_kontrollblatt"),
    path(M + "he/version/<int:version_id>/kontrollblatt.pdf", ha.quarter_version_document, name="he_version_pdf"),
    path(M + "auswertungen/", reports.current, name="auswertungen_aktuell"),
    path(M + "auswertungen/<int:year>/", reports.overview, name="auswertungen"),
    path(M + "auswertungen/<int:year>/lohnausweis/<int:employment_id>.pdf", reports.salary_certificate_pdf,
         name="lohnausweis_pdf"),
    path(M + "auswertungen/<int:year>/elohnausweis.xml", reports.salary_declaration_xml, name="elohnausweis_xml"),
    path(M + "auswertungen/<int:year>/deklaration/", reports.declaration, name="deklaration"),
    path(M + "auswertungen/<int:year>/deklaration.pdf", reports.declaration_pdf, name="deklaration_pdf"),
    path(M + "auswertungen/<int:year>/iv/<int:month>/", reports.invoice, name="iv_rechnung"),
    path(M + "auswertungen/<int:year>/iv/<int:month>/formular/", reports.invoice_form, name="iv_formular"),
    path(M + "auswertungen/<int:year>/iv/<int:month>/naechte/", reports.uninvoiced_nights, name="iv_naechte"),  # IVR-02
    path(M + "auswertungen/<int:year>/iv/<int:month>/belege.zip", reports.supporting_documents, name="iv_belege"),
    path(M + "personen/", views.relatives, name="personen"),
    path(M + "personen/<int:assignment_id>/login-link/", views.send_login_link, name="login_link"),
    path(M + "einstellungen/", views.settings, name="einstellungen"),
    path(M + "einstellungen/ferien/", views.holiday_calendar, name="ferienkalender"),
    path(M + "einstellungen/datenexport.zip", views.data_export, name="datenexport"),
    path(M + "einstellungen/qr-anzeige/", views.qr_display, name="qr_anzeige"),  # SEC-09
    path(M + "einstellungen/kalender/", views.calendar_feed, name="kalender"),  # PLA-16
    # MAN-16: eigene Formulare für die Stammdaten
    path(M + "daten/<str:kind>/", master_data.edit, name="bearbeiten"),
    path(M + "daten/<str:kind>/<int:pk>/", master_data.edit, name="bearbeiten"),
    path(M + "daten/<str:kind>/<int:pk>/loeschen/", master_data.delete, name="loeschen"),
    path(A + "daten/<str:kind>/", master_data.edit, name="bearbeiten_a"),
    path(A + "daten/<str:kind>/<int:pk>/", master_data.edit, name="bearbeiten_a"),
    path(A + "daten/<str:kind>/<int:pk>/loeschen/", master_data.delete, name="loeschen_a"),
    path(M + "assistenz/neu/", master_data.new_assistant, name="assistenzperson_neu"),
    path(M + "assistenz/anstellen/", master_data.employ, name="anstellen"),
    path(A + "<int:year>/<int:month>/einsatz/", master_data.new_shift, name="einsatz_neu"),
    path(A + "einsatz/<int:pk>/", master_data.edit_shift, name="einsatz"),
    path(A + "einsatz/<int:pk>/loeschen/", master_data.delete_shift, name="einsatz_loeschen"),
    path(M + "personen/neu/", master_data.new_relative, name="angehoerige_neu"),
    path(M + "personen/zuordnen/", master_data.assign, name="zuordnen"),
    path(M + "personen/<int:assignment_id>/", master_data.edit_assignment, name="zuordnung"),
    path(M + "personen/<int:assignment_id>/entfernen/", master_data.remove_assignment, name="zuordnung_entfernen"),
    # MAN-17: bisherige Adressen
    path("<int:employment_id>/<int:year>/<int:month>/", payroll.old_month),
    path("<int:employment_id>/<int:year>/<int:month>/pdf/<str:variant>/", payroll.old_month),
    path("archiv/<int:pk>/<str:variant>/", payroll.old_archive),
]

#: MAN-17: bisherige Adresse der HE-Abrechnung (Namensraum `he`)
ha_patterns = [
    path("<int:insured_person_id>/<int:year>/<int:quarter>/abrechnung/", ha.old_quarter, name="abrechnung"),
]
