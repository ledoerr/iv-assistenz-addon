"""MAN-15, MAN-18: Systembereich für den Systemadministrator (ersetzt das Django-Admin, NFA-07 Etappe 6).

Mandanten anlegen, IV-Ansätze, Konten, Archiv (nur lesen) und endgültiges Löschen ohne Bewegungsdaten.
SEC-07: Daten eines Mandanten sieht der Systemadministrator nur während einer Freischaltung (Begründung, Dauer
bis 4 Stunden, erneut Passwort und Code); dann bearbeitet er sie wie eine Verwaltung über die Mandantenseiten
(MAN-16). Die erste Verwaltung eines neuen Mandanten ordnet er hier ohne Freischaltung zu.
"""

import json

from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from managers.access import AccessManager
from managers.payroll import PayrollManager
from managers.tenant import TenantManager
from utilities.errors import NotFound, RuleViolation
from web.common.forms import apply_errors
from web.common.responses import download
from web.common.security import system_administrator_required

from .forms import (DisabilityInsuranceRatesForm, ElevationForm, FirstAdministrationForm, NewTenantForm, PasswordForm,
                    SystemAdministratorForm)

DI_RATES = "disability_insurance_rates"
#: MAN-18: Adresse → (Datenart des TenantManagers, Bezeichnung); nur die Assistenzperson heisst dort «person»
DELETABLE = {"insured_person": ("insured_person", "Mandant"), "assistant": ("assistant", "Assistenzperson"),
             "relative": ("relative", "Angehörige Person")}


def _page(request, template, area, **context):
    return render(request, template, {"bereich": area, **context})


@system_administrator_required
def overview(request):
    view = TenantManager(request.context).show_system()
    return _page(request, "system/uebersicht.html", "uebersicht", mandanten=view.tenants, personen=view.assistants,
                 relative=view.relatives, disability_insurance=view.di_rates, freigeschaltet=view.elevated_tenant_ids,
                 backup=view.backup)


@system_administrator_required
def new_tenant(request):
    """MAN-15: Mandant anlegen, danach die Stammdaten des Mandanten erfassen."""
    form = NewTenantForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            tenant_id = TenantManager(request.context).create_tenant(form.to_input())
        except RuleViolation as e:
            apply_errors(form, e)
        else:
            messages.success(request, "Mandant angelegt. Jetzt die Verwaltung zuordnen; sie erfasst Arbeitgeber "
                                      "und Beitragssätze.")
            return redirect("verwaltung:erste_verwaltung", tenant_id)
    return _page(request, "system/formular.html", "uebersicht", title="Mandant anlegen", form=form,
                 zurueck=reverse("verwaltung:system"))


@system_administrator_required
def first_administration(request, insured_person_id):
    """SEC-07 f): erste Verwaltung eines Mandanten zuordnen, ohne Freischaltung."""
    manager = TenantManager(request.context)
    try:
        tenant = manager.get_tenant_name(insured_person_id)
    except NotFound:
        raise Http404
    form = FirstAdministrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            manager.assign_first_administration(tenant.id, form.to_input(), form.cleaned_data["relationship"])
        except RuleViolation as e:
            apply_errors(form, e)
        else:
            messages.success(request, f"Verwaltung für {tenant.full_name} zugeordnet. Den Login-Link fordert sie "
                                      "mit ihrer E-Mail an.")
            return redirect("verwaltung:system")
    return _page(request, "system/formular.html", "uebersicht", title=f"Verwaltung zuordnen: {tenant.full_name}",
                 form=form, zurueck=reverse("verwaltung:system"),
                 hinweis="Nur solange der Mandant keine Verwaltung hat. Weitere Personen ordnet die Verwaltung zu.")


# --- Freischaltung (SEC-07) -----------------------------------------------------------------------

@system_administrator_required
def elevate(request, insured_person_id):
    """Freischaltung für einen Mandanten: Begründung, Dauer, Passwort und Code; danach ins Cockpit."""
    try:
        tenant = TenantManager(request.context).get_tenant_name(insured_person_id)
    except NotFound:
        raise Http404
    form = ElevationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            AccessManager(request.context).elevate(form.to_input(tenant.id))
        except RuleViolation as e:
            apply_errors(form, e)
        else:
            messages.warning(request, f"Freigeschaltet für {tenant.full_name}. Alle Zugriffe gelten als Verwaltung "
                                      "dieses Mandanten und sind protokolliert.")
            return redirect("verwaltung:cockpit", tenant.id)
    return _page(request, "system/freischalten.html", "uebersicht", tenant=tenant, form=form)


@system_administrator_required
@require_POST
def end_elevation(request, elevation_id):
    try:
        AccessManager(request.context).end_elevation(elevation_id)
    except NotFound:
        raise Http404
    messages.success(request, "Freischaltung beendet.")
    return redirect("verwaltung:system")


@system_administrator_required
def elevation_log(request):
    return _page(request, "system/freischaltungen.html", "freischaltungen",
                 eintraege=AccessManager(request.context).list_elevation_log())


# --- IV-Ansätze (STA-05) --------------------------------------------------------------------------

@system_administrator_required
def di_rates(request):
    return _page(request, "system/iv_ansaetze.html", "disability_insurance", rates=TenantManager(request.context).list_di_rates())


@system_administrator_required
def di_rate(request, pk=None):
    manager = TenantManager(request.context)
    try:
        record = manager.get_master_data(DI_RATES, pk)
    except NotFound:
        raise Http404
    form = DisabilityInsuranceRatesForm(request.POST or None, initial=record.values if pk else None)
    back = reverse("verwaltung:iv_ansaetze")
    if request.method == "POST" and form.is_valid():
        try:
            manager.save_master_data(DI_RATES, record.id, form.cleaned_data)
        except RuleViolation as e:
            apply_errors(form, e)
        else:
            messages.success(request, "IV-Ansätze gespeichert.")
            return redirect(back)
    return _page(request, "system/formular.html", "disability_insurance", title="IV-Ansätze " + ("bearbeiten" if pk else "erfassen"),
                 form=form, zurueck=back,
                 loeschen=reverse("verwaltung:iv_ansatz_loeschen", args=[pk]) if pk else None)


@system_administrator_required
@require_POST
def delete_di_rate(request, pk):
    try:
        TenantManager(request.context).delete_master_data(DI_RATES, pk)
    except NotFound:
        raise Http404
    messages.success(request, "IV-Ansätze gelöscht.")
    return redirect("verwaltung:iv_ansaetze")


# --- Konten (MAN-15, SEC-01) ----------------------------------------------------------------------

@system_administrator_required
def accounts(request):
    return _page(request, "system/konten.html", "konten", konten=AccessManager(request.context).list_accounts(),
                 ich=request.context.user_id)


@system_administrator_required
def new_account(request):
    form = SystemAdministratorForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            AccessManager(request.context).create_system_administrator(form.to_input())
        except RuleViolation as e:
            apply_errors(form, e)
        else:
            messages.success(request, f"Systemadministrator {form.cleaned_data['username']} angelegt. Den zweiten "
                                      f"Faktor richtet er bei der ersten Anmeldung ein, innerhalb von 24 Stunden.")
            return redirect("verwaltung:konten")
    return _page(request, "system/formular.html", "konten", title="Systemadministrator anlegen", form=form,
                 zurueck=reverse("verwaltung:konten"))


def _account_action(request, action, success):
    try:
        action()
    except NotFound:
        raise Http404
    except RuleViolation as e:
        messages.error(request, str(e))
    else:
        messages.success(request, success)
    return redirect("verwaltung:konten")


@system_administrator_required
@require_POST
def set_account_active(request, user_id):
    active = request.POST.get("active") == "1"
    return _account_action(request, lambda: AccessManager(request.context).set_account_active(user_id, active),
                           "Konto freigegeben." if active else "Konto gesperrt.")


@system_administrator_required
@require_POST
def reset_second_factor(request, user_id):
    return _account_action(request, lambda: AccessManager(request.context).reset_second_factor(user_id),
                           "Zweiter Faktor zurückgesetzt; die nächste Anmeldung innerhalb von 24 Stunden richtet ihn neu "
                           "ein. Der Inhaber erhält eine E-Mail.")


@system_administrator_required
def set_password(request, user_id):
    form = PasswordForm(request.POST or None, own=user_id == request.context.user_id)
    if request.method == "POST" and form.is_valid():
        try:
            AccessManager(request.context).set_password(user_id, form.cleaned_data["password"],
                                                        form.cleaned_data.get("current_password"))
        except NotFound:
            raise Http404
        except RuleViolation as e:
            apply_errors(form, e)
        else:
            messages.success(request, "Passwort gesetzt.")
            return redirect("verwaltung:konten")
    return _page(request, "system/formular.html", "konten", title="Passwort setzen", form=form,
                 zurueck=reverse("verwaltung:konten"))


# --- Archiv (DOS-06, nur lesen) -------------------------------------------------------------------

@system_administrator_required
@require_POST
def request_backup(request):
    """SEC-04: Sicherung von Hand; das Add-on führt sie innerhalb einer Minute aus."""
    try:
        TenantManager(request.context).request_backup()
        messages.success(request, "Sicherung angefordert. Sie beginnt innerhalb einer Minute; "
                                  "das Ergebnis erscheint hier (Seite neu laden).")
    except RuleViolation as e:
        messages.error(request, str(e))
    return redirect(reverse("verwaltung:system") + "#sicherung")


@system_administrator_required
def archive(request):
    return _page(request, "system/archiv.html", "archiv", eintraege=PayrollManager(request.context).list_archive())


@system_administrator_required
def data_export(request):
    """AUS-05: Export aller Mandanten und Kopie der Datenbankdatei (nur Systemadministrator)."""
    return _page(request, "system/datenexport.html", "datenexport")


@system_administrator_required
def full_data_export(request):
    return download(TenantManager(request.context).create_full_data_export())


@system_administrator_required
def database_copy(request):
    return download(TenantManager(request.context).create_database_copy())


@system_administrator_required
def archived_snapshot(request, version_id):
    try:
        version, snapshot = PayrollManager(request.context).show_archived_snapshot(version_id)
    except NotFound:
        raise Http404
    return _page(request, "system/archiv_version.html", "archiv", version=version,
                 snapshot=json.dumps(snapshot, indent=2, ensure_ascii=False, sort_keys=True))


# --- Personen und Mandanten (MAN-15, MAN-18) ------------------------------------------------------

@system_administrator_required
@require_POST
def set_relative_active(request, pk):
    active = request.POST.get("active") == "1"
    try:
        TenantManager(request.context).set_relative_active(pk, active)
    except NotFound:
        raise Http404
    messages.success(request, "Angehörige Person " + ("freigegeben." if active else "gesperrt."))
    return redirect("verwaltung:system")


@system_administrator_required
@require_POST
def delete_permanently(request, kind, pk):
    if kind not in DELETABLE:
        raise Http404
    kind, title = DELETABLE[kind]
    try:
        TenantManager(request.context).delete_permanently(kind, pk)
    except NotFound:
        raise Http404
    except RuleViolation as e:
        messages.error(request, f"{title}: {e}")
    else:
        messages.success(request, f"{title} endgültig gelöscht.")
    return redirect("verwaltung:system")
