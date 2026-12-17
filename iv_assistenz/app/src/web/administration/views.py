"""Verwaltung mit dem Mandanten als oberster Ebene (MAN-11 bis MAN-14): Auswahl, Cockpit, Assistenz,
Personen, Einstellungen. Die Seiten zeigen Ansichtsdaten des TenantManagers (NFA-07)."""

from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from django import forms

from managers.access import AccessManager
from managers.calendar_feed import MAX_PAST_MONTHS, TENANT_KINDS, CalendarFeedManager
from managers.planning import PlanningManager
from managers.tenant import TenantManager
from utilities import clock
from utilities.errors import InvalidInput, NotFound, RuleViolation
from web.common.calendar import change_calendar_feed, describe_feed
from web.common.responses import download
from web.common.security import administration_required, tenant_administration

#: Ziel einer Pendenz (PendingTasksEngine) → Adresse
TASK_TARGETS = {"month": "verwaltung:monat", "ha_quarter": "verwaltung:he_quartal",
                "settings": "verwaltung:einstellungen", "employment": "verwaltung:anstellung", "ha": "verwaltung:he"}


def _task_url(tenant_id: int, target: tuple) -> str:
    kind, *key = target
    return reverse(TASK_TARGETS[kind], args=[tenant_id, *key])


# --- Einstieg -------------------------------------------------------------------------------------

@administration_required
def start(request):
    """MAN-11: Mandantenauswahl; bei nur einem aktiven Mandanten direkt ins Cockpit."""
    manager = TenantManager(request.context)
    tenants = manager.list_administered_tenants()
    if request.context.is_system_administrator and not tenants:  # SEC-07: Mandanten erst nach Freischaltung
        return redirect("verwaltung:system")
    if len(tenants) == 1:
        return redirect("verwaltung:cockpit", tenants[0].id)
    return render(request, "verwaltung/auswahl.html", {"mandanten": manager.show_tenant_selection()})


@tenant_administration
def cockpit(request, tenant):
    """MAN-12: Pendenzen und Stand des laufenden Monats."""
    view = TenantManager(request.context).show_dashboard()
    year, quarter = view.current_quarter
    tasks = [{"kind": t.kind, "text": t.text, "url": _task_url(tenant.id, t.target), "dringend": t.urgent}
             for t in view.pending_tasks]
    return render(request, "verwaltung/cockpit.html", {
        "insured_person": tenant, "bereich": "cockpit", "pendenzen": tasks, "laufend": view.current_month,
        "heute": view.today, "he_aktiv": view.helplessness_allowance_active, "year": year, "quarter": quarter})


# --- Assistenz ------------------------------------------------------------------------------------

@tenant_administration
def assistance(request, tenant):
    """MAN-13: Anstellungen und Monatsübersicht des Mandanten."""
    view = TenantManager(request.context).show_assistance()
    return render(request, "verwaltung/assistenz.html", {
        "insured_person": tenant, "bereich": "assistenz", "employments": view.employments, "aktive": view.active,
        "zeilen": view.rows, "kann_anstellen": view.can_employ})


@tenant_administration
def employment(request, tenant, employment_id):
    """MAN-13: Monate, Vertrag, Versicherung, BV und Akonto einer Anstellung."""
    try:
        view = TenantManager(request.context).show_employment(employment_id)
    except NotFound:
        raise Http404
    o = view.overview
    return render(request, "verwaltung/anstellung.html", {
        "insured_person": tenant, "bereich": "assistenz", "a": o.employment, "months": view.months, "o": o,
        "heute": view.today})


@tenant_administration
def login_qr(request, tenant, employment_id):
    """SEC-09: Login-QR der Assistenzperson; POST erzeugt einen neuen (der bisherige gilt nicht mehr)."""
    manager = AccessManager(request.context)
    try:
        if request.method == "POST":
            manager.renew_login_qr(employment_id)
            messages.success(request, "Neuer QR-Code erzeugt. Kärtchen und QR-Anzeige mit dem bisherigen gelten nicht mehr.")
            return redirect("verwaltung:login_qr", tenant.id, employment_id)
        qr = manager.show_login_qr(employment_id)
    except NotFound:
        raise Http404
    return render(request, "verwaltung/login_qr.html", {
        "insured_person": tenant, "bereich": "assistenz", "qr": qr, "employment_id": employment_id})


@tenant_administration
def login_qr_card(request, tenant, employment_id):
    """SEC-09: Kärtchen mit dem Login-QR als PDF."""
    try:
        content = AccessManager(request.context).create_login_qr_card(employment_id)
    except NotFound:
        raise Http404
    response = HttpResponse(content, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="login_qr_{employment_id}.pdf"'
    return response


# --- Personen -------------------------------------------------------------------------------------

@tenant_administration
def relatives(request, tenant):
    """MAN-13: Angehörige mit Beziehung und Recht «Verwaltung»."""
    view = TenantManager(request.context).show_relatives()
    return render(request, "verwaltung/personen.html", {
        "insured_person": tenant, "bereich": "personen", "assignments": view.assignments, "kann_zuordnen": view.can_assign})


@tenant_administration
@require_POST
def send_login_link(request, tenant, assignment_id):
    try:
        assignment = TenantManager(request.context).get_assignment(assignment_id)
        email = AccessManager(request.context).send_login_link_to_relative(assignment_id)
    except NotFound:
        raise Http404
    except RuleViolation:
        messages.error(request, f"{assignment.full_name} hat keinen aktiven Login.")
    else:
        messages.success(request, f"Login-Link an {email} gesendet.")
    return redirect("verwaltung:personen", tenant.id)


# --- Einstellungen --------------------------------------------------------------------------------

@tenant_administration
def settings(request, tenant):
    """MAN-13: betreute Person, Arbeitgeber, Beitragssätze, Ferienkalender (PLA-05)."""
    return _render_settings(request, tenant)


@tenant_administration
@require_POST
def qr_display(request, tenant):
    """SEC-09: QR-Anzeige (z. B. Home Assistant) einschalten, neue Adresse erzeugen oder ausschalten."""
    manager = AccessManager(request.context)
    if request.POST.get("action") == "off":
        manager.disable_qr_display()
        messages.success(request, "QR-Anzeige ausgeschaltet.")
    else:
        manager.renew_qr_display()
        messages.success(request, "Neue Adresse der QR-Anzeige erzeugt; die bisherige gilt nicht mehr.")
    return redirect(reverse("verwaltung:einstellungen", args=[tenant.id]) + "#qr-anzeige")


@tenant_administration
@require_POST
def calendar_feed(request, tenant):
    """PLA-16: Kalender-Abos des Mandanten (Orte, Nachtwachen) einschalten, erneuern, ausschalten, Vergangenheit."""
    kind = request.POST.get("kind", "")
    if kind not in TENANT_KINDS:
        raise Http404
    try:
        messages.success(request, change_calendar_feed(CalendarFeedManager(request.context), kind, request.POST))
    except NotFound:
        raise Http404
    except RuleViolation as e:
        messages.error(request, str(e))
    return redirect(reverse("verwaltung:einstellungen", args=[tenant.id]) + f"#abo-{kind}")


@tenant_administration
def data_export(request, tenant):
    """AUS-05: alle Daten des Mandanten als ZIP."""
    return download(TenantManager(request.context).create_data_export())


def _render_settings(request, tenant, holiday_form=None):
    view = TenantManager(request.context).show_settings()
    holidays = PlanningManager(request.context).show_holiday_calendar()
    url = holidays.calendar.url if holidays.calendar else ""
    return render(request, "verwaltung/einstellungen.html", {
        "insured_person": tenant, "bereich": "einstellungen", "heute": clock.today(),
        "employer": view.employer, "saetze": view.contribution_rates,
        "alle_saetze": view.contribution_rate_versions, "disability_insurance": view.di_rates,
        "freischaltungen_protokoll": AccessManager(request.context).list_elevation_log(),
        "qr_anzeige": AccessManager(request.context).show_qr_display_settings(),
        "abos": [describe_feed(v) for v in CalendarFeedManager(request.context).show_feeds(TENANT_KINDS)],
        "monate": range(MAX_PAST_MONTHS + 1),
        "ferien": holidays, "ferien_form": holiday_form or HolidayCalendarForm(initial={"url": url})})


class HolidayCalendarForm(forms.Form):
    """PLA-05: Adresse des Ferienkalenders; leer = Kalender entfernen."""

    url = forms.CharField(label="Adresse des Ferienkalenders (ICS)", required=False, max_length=500,
                          widget=forms.TextInput(attrs={"placeholder": "https://… oder webcal://…", "inputmode": "url"}),
                          help_text="Kalender der Schule oder des Kantons; nur ganztägige Termine gelten als Ferien.")


@tenant_administration
@require_POST
def holiday_calendar(request, tenant):
    """PLA-05: Kalenderadresse speichern (und gleich laden) bzw. auf Knopfdruck neu laden."""
    manager = PlanningManager(request.context)
    if "refresh" in request.POST:
        result = manager.refresh_holidays()
    else:
        form = HolidayCalendarForm(request.POST)
        if not form.is_valid():
            return _render_settings(request, tenant, form)
        try:
            result = manager.save_holiday_calendar(form.cleaned_data["url"])
        except InvalidInput as e:
            form.add_error("url", " ".join(e.errors.get("url", [str(e)])))
            return _render_settings(request, tenant, form)
        if result is None:
            messages.success(request, "Ferienkalender entfernt.")
    if result is True:
        messages.success(request, "Schulferien geladen.")
    elif result is False:
        messages.error(request, "Der Ferienkalender konnte nicht geladen werden; die bisherigen Ferien bleiben.")
    return redirect(reverse("verwaltung:einstellungen", args=[tenant.id]) + "#ferien")
