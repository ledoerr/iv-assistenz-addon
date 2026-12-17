"""Monat prüfen, freigeben, PDFs pro Mandant (ERF-08, DOS-*, MAN-13/14) über den PayrollManager."""

import io

from django.contrib import messages
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from managers.payroll import VARIANTS, Document, PayrollManager
from managers.planning import PlanningManager
from managers.shift import ShiftManager
from utilities.errors import NotFound, RuleViolation
from utilities.periods import format_month_label
from web.common.responses import download
from web.common.security import administration_required, tenant_administration


def _to_month(tenant, employment_id, year, month):
    return redirect("verwaltung:monat", tenant.id, employment_id, year, month)


def _pdf(document: Document):
    """Archivierte PDFs als Datei, Entwürfe zum Anschauen im Browser."""
    if not document.draft:
        return FileResponse(io.BytesIO(document.content), content_type="application/pdf", filename=document.file_name)
    response = HttpResponse(document.content, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{document.file_name}"'
    return response


@tenant_administration
def month_detail(request, tenant, employment_id, year, month):
    manager = PayrollManager(request.context)
    try:
        employment = manager.get_employment(employment_id)
        view = manager.show_month(employment_id, year, month)
        grid = ShiftManager(request.context).show_grid(employment_id, year, month)
    except NotFound:
        raise Http404
    return render(request, "verwaltung/monat.html", {
        "insured_person": tenant, "bereich": "assistenz", "m": view.month, "bearbeitbar": view.editable,
        "employment": employment, "d": view.snapshot, "fehler": view.error, "shifts": view.month.shifts,
        "raster": grid, "archiv": view.versions, "varianten": VARIANTS, "planung": _night_plan(request, employment_id, year, month),
        "protokoll": ShiftManager(request.context).list_changes(employment_id, year, month),
    })


def _night_plan(request, employment_id, year, month):
    """PLA-06: Planung und Erfassung der Nachtwachen zum Prüfen (ohne Nachtwachen und Planung: nichts)."""
    try:
        return PlanningManager(request.context).compare_employment_month(employment_id, year, month)
    except (NotFound, RuleViolation):
        return None


@tenant_administration
@require_POST
def approve(request, tenant, employment_id, year, month):
    """Freigabe: Snapshot und PDFs werden unveränderlich archiviert (DOS-06).

    Mit «Erfasste Nachtwachen in die Planung übernehmen» (vorausgewählt) zuerst die Planung an das Erfasste
    angleichen; nach der Freigabe ist sie für diesen Monat gesperrt (PLA-06, Entscheid 11.12.2026)."""
    try:
        if request.POST.get("adopt_planning"):
            adopted = PlanningManager(request.context).adopt_recorded_nights(year, month, employment_id)
            if adopted:
                messages.success(request, f"{adopted} erfasste Nachtwachen in die Planung übernommen.")
        version = PayrollManager(request.context).approve_month(employment_id, year, month,
                                                                notify=bool(request.POST.get("notify")))
    except NotFound:
        raise Http404
    except RuleViolation as e:
        messages.error(request, str(e))
    else:
        messages.success(request, f"{format_month_label(year, month)} freigegeben, "
                                  f"Dossier Version {version.version} archiviert.")
    return _to_month(tenant, employment_id, year, month)


@tenant_administration
@require_POST
def reject(request, tenant, employment_id, year, month):
    try:
        PayrollManager(request.context).reject_month(employment_id, year, month, request.POST.get("grund", "").strip(),
                                                     correction=bool(request.POST.get("korrektur")))
    except NotFound:
        raise Http404
    except RuleViolation as e:
        messages.error(request, str(e))
    else:
        messages.success(request, f"{format_month_label(year, month)} wieder geöffnet. "
                                  "Eine neue Freigabe erzeugt eine neue Version.")
    return _to_month(tenant, employment_id, year, month)


@tenant_administration
def pdf(request, tenant, employment_id, year, month, variant):
    """Liefert das archivierte PDF bzw. einen Entwurf, solange der Monat nicht freigegeben ist."""
    try:
        document = PayrollManager(request.context).create_document(employment_id, year, month, variant)
    except NotFound:
        raise Http404
    except RuleViolation as e:
        messages.error(request, str(e))
        return _to_month(tenant, employment_id, year, month)
    return _pdf(document)


@tenant_administration
def documents_package(request, tenant, employment_id, year, month):
    """DOS-11: Dossier, Assistenzperson und IV des Monats als ZIP (Entwürfe, solange nicht freigegeben)."""
    try:
        package = PayrollManager(request.context).create_month_package(employment_id, year, month)
    except NotFound:
        raise Http404
    except RuleViolation as e:
        messages.error(request, str(e))
        return _to_month(tenant, employment_id, year, month)
    return download(package)


@tenant_administration
def archived_pdf(request, tenant, pk, variant):
    try:
        return _pdf(PayrollManager(request.context).open_archived_document(pk, variant))
    except NotFound:
        raise Http404


# --- MAN-17: bisherige Adressen -------------------------------------------------------------------

@administration_required
def old_month(request, employment_id, year, month, variant=None):
    try:
        tenant_id = PayrollManager(request.context).find_tenant_of_employment(employment_id)
    except NotFound:
        raise Http404
    if variant:
        return redirect("verwaltung:pdf", tenant_id, employment_id, year, month, variant)
    return redirect("verwaltung:monat", tenant_id, employment_id, year, month)


@administration_required
def old_archive(request, pk, variant):
    try:
        tenant_id = PayrollManager(request.context).find_tenant_of_version(pk)
    except NotFound:
        raise Http404
    return redirect("verwaltung:archiv", tenant_id, pk, variant)
