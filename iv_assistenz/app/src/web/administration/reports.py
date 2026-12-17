"""Auswertungen der Verwaltung pro Mandant und Kalenderjahr: Status der IV-Rechnung (IVR-05), Monatsübersicht
(AUS-01), Jahreswerte für den Lohnausweis (AUS-02), Statistik (AUS-03) und Jahresdeklaration (AUS-04).
Ansichtsdaten vom ReportingManager."""

from django import forms
from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from managers.reporting import InvoiceInput, ReportingManager
from utilities import clock
from utilities.errors import NotFound, RuleViolation
from utilities.periods import format_month_label
from web.common.forms import apply_errors, date_input
from web.common.security import tenant_administration


@tenant_administration
def current(request, tenant):
    return redirect("verwaltung:auswertungen", tenant.id, clock.today().year)


@tenant_administration
def overview(request, tenant, year):
    """IVR-05 und AUS-01 bis AUS-03 für ein Kalenderjahr."""
    try:
        view = ReportingManager(request.context).show_reports(year)
    except RuleViolation:
        raise Http404
    return render(request, "verwaltung/auswertungen.html", {
        "insured_person": tenant, "bereich": "auswertungen", "ansicht": view})


class InvoiceForm(forms.Form):
    """IVR-05: eingereicht und erhalten von Hand; der Betrag eingereicht ist aus den Abrechnungen vorgeschlagen."""

    submitted_on = forms.DateField(label="Eingereicht am", required=False, widget=date_input())
    submitted_amount = forms.DecimalField(label="Betrag eingereicht (CHF)", required=False, max_digits=10,
                                          decimal_places=2)
    received_on = forms.DateField(label="Erhalten am", required=False, widget=date_input())
    received_amount = forms.DecimalField(label="Betrag erhalten (CHF)", required=False, max_digits=10,
                                         decimal_places=2)
    remark = forms.CharField(label="Bemerkung", required=False, max_length=200)


@tenant_administration
def invoice(request, tenant, year, month):
    """IVR-05: Status der IV-Rechnung eines Monats erfassen bzw. ändern; ganz leer = Eintrag entfernen."""
    manager = ReportingManager(request.context)
    try:
        row = manager.show_invoice(year, month)
    except RuleViolation:
        raise Http404
    back = reverse("verwaltung:auswertungen", args=[tenant.id, year])
    if request.method == "POST":
        form = InvoiceForm(request.POST)
        if form.is_valid():
            try:
                manager.save_invoice(year, month, InvoiceInput(**form.cleaned_data))
            except RuleViolation as e:
                apply_errors(form, e)
            else:
                messages.success(request, f"IV-Rechnung {format_month_label(year, month)} gespeichert.")
                return redirect(back + "#iv")
    else:
        form = InvoiceForm(initial={
            "submitted_on": row.submitted_on,
            "submitted_amount": row.submitted_amount if row.stored else row.suggested,
            "received_on": row.received_on, "received_amount": row.received_amount, "remark": row.remark})
    if row.suggested is not None:
        hint = (f"Aus {row.approved} freigegebenen Abrechnung(en) ergibt sich eine IV-Vergütung von "
                f"CHF {row.suggested:.2f}; der Betrag eingereicht ist damit vorgeschlagen und änderbar.")
    else:
        hint = "Für diesen Monat ist noch keine Abrechnung freigegeben."
    f = form
    return render(request, "verwaltung/formular.html", {
        "insured_person": tenant, "bereich": "auswertungen", "form": form, "zurueck": back,
        "title": f"IV-Rechnung {format_month_label(year, month)}", "hinweis": hint + " Die Differenz rechnet die App.",
        "gruppen": [("Eingereicht", [f["submitted_on"], f["submitted_amount"]]),
                    ("Erhalten", [f["received_on"], f["received_amount"]]), ("", [f["remark"]])]})


@tenant_administration
def invoice_form(request, tenant, year, month):
    """IVR-01: Werte für das Online-Formular 318.536 zum Übertragen von Hand."""
    manager = ReportingManager(request.context)
    try:
        view, nights = manager.show_invoice_form(year, month), manager.show_uninvoiced_nights(year, month)
    except RuleViolation:
        raise Http404
    return render(request, "verwaltung/iv_formular.html", {
        "insured_person": tenant, "bereich": "auswertungen", "ansicht": view, "year": year, "month": month,
        "naechte": nights})


@tenant_administration
@require_POST
def uninvoiced_nights(request, tenant, year, month):
    """IVR-02: Gründe der nicht fakturierten Nächte speichern bzw. nach dem Einreichen wieder öffnen."""
    manager = ReportingManager(request.context)
    if not 1 <= month <= 12 or not 2000 <= year <= 2100:
        raise Http404
    try:
        if "oeffnen" in request.POST:
            manager.reopen_uninvoiced_nights(year, month)
            messages.success(request, "Nicht fakturierte Nächte wieder geöffnet. Speichern sperrt sie wieder.")
        else:
            reasons = {day: request.POST[f"nacht_{day}"] for day in range(1, 32) if f"nacht_{day}" in request.POST}
            manager.save_uninvoiced_nights(year, month, reasons, request.POST.get("begruendung", "")[:200])
            messages.success(request, "Nicht fakturierte Nächte gespeichert.")
    except RuleViolation as e:
        messages.error(request, str(e))
    return redirect(reverse("verwaltung:iv_formular", args=[tenant.id, year, month]) + "#naechte")


@tenant_administration
def supporting_documents(request, tenant, year, month):
    """IVR-04: Belegpaket (ZIP mit den Lohnabrechnungen «IV») für den Upload ins IV-Portal."""
    try:
        package = ReportingManager(request.context).create_supporting_documents(year, month)
    except RuleViolation as e:
        if not 1 <= month <= 12 or not 2000 <= year <= 2100:
            raise Http404
        messages.error(request, str(e))
        return redirect("verwaltung:iv_formular", tenant.id, year, month)
    response = HttpResponse(package.content, content_type="application/zip")
    response["Content-Disposition"] = f'attachment; filename="{package.file_name}"'
    return response


@tenant_administration
def declaration(request, tenant, year):
    """AUS-04: Jahresdeklaration (Lohnsummen pro Person und Empfänger, Jahresabgleich Akonto vs. effektiv)."""
    try:
        view = ReportingManager(request.context).show_annual_declaration(year)
    except RuleViolation:
        raise Http404
    return render(request, "verwaltung/deklaration.html", {
        "insured_person": tenant, "bereich": "auswertungen", "ansicht": view})


@tenant_administration
def declaration_pdf(request, tenant, year):
    """AUS-04: Jahresdeklaration als PDF."""
    try:
        content = ReportingManager(request.context).create_annual_declaration_document(year)
    except RuleViolation:
        raise Http404
    response = HttpResponse(content, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{year}_jahresdeklaration.pdf"'
    return response


@tenant_administration
def salary_certificate_pdf(request, tenant, year, employment_id):
    """AUS-02: Eintragshilfe für den Lohnausweis (Formular 11) einer Assistenzperson."""
    try:
        content = ReportingManager(request.context).create_salary_certificate_document(year, employment_id)
    except (NotFound, RuleViolation):
        raise Http404
    response = HttpResponse(content, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{year}_lohnausweis_{employment_id}.pdf"'
    return response


@tenant_administration
def salary_declaration_xml(request, tenant, year):
    """AUS-02: Lohnausweise des Jahres als XML zum Hochladen in eLohnausweis SSK."""
    try:
        package = ReportingManager(request.context).create_salary_declaration(year)
    except RuleViolation as e:
        if not 2000 <= year <= 2100:
            raise Http404
        messages.error(request, str(e))
        return redirect("verwaltung:auswertungen", tenant.id, year)
    response = HttpResponse(package.content, content_type="application/xml")
    response["Content-Disposition"] = f'attachment; filename="{package.file_name}"'
    return response
