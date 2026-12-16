"""HE der Verwaltung (MAN-13): Quartalsliste und Quartal mit Aufenthalten, Abrechnung, Kontrollblatt,
Einreichen und Korrektur in Versionen (HE-06 bis HE-08, HE-11, HE-12) über den HelplessnessAllowanceManager."""

from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render

from managers.helplessness_allowance import HelplessnessAllowanceManager
from utilities import clock
from utilities.errors import InvalidInput, NotFound, RuleViolation
from utilities.periods import MONTH_NAMES
from web.common.forms import StayForm
from web.common.security import administration_required, tenant_administration

from .forms import ReceiptForm, ReopenForm, SubmissionForm

MONTHS_OF_QUARTER = ["Januar / Februar / März", "April / Mai / Juni", "Juli / August / September",
                     "Oktober / November / Dezember"]


def _saved_message(request, manager, data):
    name = next((o.name for o in manager.list_locations(data.location_id) if o.id == data.location_id), "")
    messages.success(request, f"{name}: {(data.end - data.start).days} Nächte gespeichert "
                              f"({data.start:%d.%m.}–{data.end:%d.%m.%Y}).")


@tenant_administration
def overview(request, tenant):
    """Quartale der letzten zwei Jahre mit Nächten, Kontrollbetrag und Status."""
    view = HelplessnessAllowanceManager(request.context).show_overview()
    return render(request, "verwaltung/he.html", {
        "insured_person": tenant, "bereich": "he", "quarters": view.quarters, "orte": view.locations, "rates": view.rates})


@tenant_administration
def quarter(request, tenant, year, quarter):
    """HE-06/07/08: Aufenthalte, Zusammenstellung für das Formular 318.632.2 und Status auf einer Seite."""
    if not 1 <= quarter <= 4:
        raise Http404
    manager = HelplessnessAllowanceManager(request.context)
    view = manager.show_quarter(year, quarter)
    action = request.POST.get("aktion") if request.method == "POST" else None
    form = StayForm(request.POST if action == "stay" else None, locations=manager.list_locations(),
                    initial={"start": view.start})
    if action == "stay" and form.is_valid():
        data = form.to_input()
        try:
            manager.record_stay(data)
        except RuleViolation as e:
            form.apply_errors(e)
        else:
            _saved_message(request, manager, data)
            return redirect("verwaltung:he_quartal", tenant.id, year, quarter)
    status = view.status
    bound = request.POST if request.method == "POST" else None
    submit_form = SubmissionForm(bound if action == "einreichen" else None, prefix="einreichen",
                                 initial={"submitted_on": clock.today()})
    reopen_form = ReopenForm(bound if action == "korrektur" else None, prefix="korrektur")
    receipt_forms = [(v, ReceiptForm(bound if action == f"erhalten-{v.id}" else None, prefix=f"erhalten-{v.id}",
                                     initial={"amount_received": v.amount_received, "remark": v.remark}))
                     for v in view.versions]
    try:
        if action == "einreichen" and submit_form.is_valid():
            version = manager.submit_quarter(year, quarter, submit_form.to_input())
            messages.success(request, f"Q{quarter} {year} als Version {version.version} eingereicht und archiviert.")
            return redirect("verwaltung:he_quartal", tenant.id, year, quarter)
        if action == "korrektur" and reopen_form.is_valid():
            version = manager.reopen_quarter(year, quarter, reopen_form.cleaned_data["reason"])
            messages.success(request, f"Version {version.version} zur Korrektur geöffnet; "
                                      f"erneutes Einreichen ergibt Version {version.version + 1}.")
            return redirect("verwaltung:he_quartal", tenant.id, year, quarter)
        for v, receipt_form in receipt_forms:
            if action == f"erhalten-{v.id}" and receipt_form.is_valid():
                manager.record_amount_received(v.id, receipt_form.to_input())
                messages.success(request, f"Version {v.version}: Betrag erhalten gespeichert.")
                return redirect("verwaltung:he_quartal", tenant.id, year, quarter)
    except InvalidInput as e:
        target = reopen_form if action == "korrektur" else submit_form
        for field_name, errors in e.errors.items():
            for error in errors:
                target.add_error(field_name if field_name in target.fields else None, error)
    except RuleViolation as e:
        messages.error(request, str(e))
    return render(request, "verwaltung/he_quartal.html", {
        "insured_person": tenant, "bereich": "he", "beneficiary": view.tenant, "year": year, "quarter": quarter,
        "q": view.result, "fehler": view.error, "form": form if not view.locked else None,
        "submit_form": submit_form, "reopen_form": reopen_form, "versions": receipt_forms,
        "status": status, "gesperrt": view.locked, "vor_erfassung": view.before_recording, "vor": view.previous, "nach": view.next, "ansatz": view.rate,
        "stays": view.stays, "months": MONTHS_OF_QUARTER[quarter - 1], "spalten": view.nights_by_column,
        "monate": [(m, MONTH_NAMES[m - 1]) for m in range(3 * quarter - 2, 3 * quarter + 1)],
    })


@tenant_administration
def quarter_version_document(request, tenant, version_id):
    """HE-12: archiviertes Kontrollblatt einer Version; fremde Versionen 404."""
    try:
        document = HelplessnessAllowanceManager(request.context).open_quarter_document(version_id)
    except NotFound:
        raise Http404
    response = HttpResponse(document.content, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{document.file_name}"'
    return response


@tenant_administration
def control_sheet(request, tenant, year, quarter):
    """HE-11: Kontrollblatt als PDF zum Beilegen."""
    if not 1 <= quarter <= 4:
        raise Http404
    try:
        pdf = HelplessnessAllowanceManager(request.context).render_control_sheet(year, quarter)
    except RuleViolation as e:
        messages.error(request, str(e))
        return redirect("verwaltung:he_quartal", tenant.id, year, quarter)
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="kontrollblatt-he-{year}-q{quarter}.pdf"'
    return response


@administration_required
def old_quarter(request, insured_person_id, year, quarter):
    """MAN-17: bisherige Adresse der HE-Abrechnung; fremde Mandanten 404."""
    if not request.context.can_administer(insured_person_id):
        raise Http404
    return redirect("verwaltung:he_quartal", insured_person_id, year, quarter)
