"""MAN-16: Stammdaten eines Mandanten in eigenen Formularen bearbeiten, Personen anstellen und zuordnen,
Einsätze korrigieren.

Die Views rufen den TenantManager bzw. ShiftManager (NFA-07); der Datenzugriff filtert auf den Mandanten der
Adresse, fremde Objekte ergeben 404 (MAN-14).
"""

from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from managers.shift import ShiftManager
from managers.tenant import AssignmentInput, TenantManager
from utilities import clock
from utilities.errors import NotFound, RuleViolation
from utilities.periods import get_month_bounds
from web.common.forms import ShiftForm, apply_errors
from web.common.security import safe_next, tenant_administration

from .forms import KINDS, AssignForm, AssignmentForm, EmployForm, NewAssistantForm, RelativeForm


def _area_url(kind, tenant, employment_id):
    if kind.back_to == "employment":
        return reverse("verwaltung:anstellung", args=[tenant.id, employment_id])
    return reverse(f"verwaltung:{kind.back_to}", args=[tenant.id])


def _kind(name, employment_id):
    kind = KINDS.get(name)
    if kind is None or (kind.level == "employment") != (employment_id is not None):
        raise Http404
    return kind


@tenant_administration
def edit(request, tenant, kind, pk=None, employment_id=None):
    """Ein Objekt der Art anlegen (ohne pk) oder ändern."""
    name, kind = kind, _kind(kind, employment_id)
    manager = TenantManager(request.context)
    try:
        employment = manager.get_employment(employment_id) if employment_id is not None else None
        record = manager.get_master_data(name, pk, employment_id)
    except NotFound:
        raise Http404
    new = record.id is None
    back = safe_next(request, _area_url(kind, tenant, employment_id))
    form = kind.build_form(manager.list_allowed_fields(name, kind.fields), request.POST or None, initial=record.values)
    if request.method == "POST" and form.is_valid():
        try:
            manager.save_master_data(name, record.id, form.cleaned_data, employment_id)
        except RuleViolation as e:
            apply_errors(form, e)
        else:
            messages.success(request, f"{kind.title} {'erfasst' if new else 'gespeichert'}.")
            return redirect(back)
    delete_url = None
    if kind.deletable and not new:
        args = [tenant.id] + ([employment_id] if employment else []) + [name, record.id]
        delete_url = reverse("verwaltung:loeschen_a" if employment else "verwaltung:loeschen", args=args)
    return render(request, "verwaltung/formular.html", {
        "insured_person": tenant, "bereich": "assistenz" if kind.level == "employment" else kind.back_to,
        "title": f"{kind.title} {'erfassen' if new else 'bearbeiten'}",
        "untertitel": employment.full_name if employment else None,
        "form": form, "gruppen": kind.grouped(form), "hinweis": kind.note, "zurueck": back,
        "loeschen": delete_url})


@tenant_administration
@require_POST
def delete(request, tenant, kind, pk, employment_id=None):
    name, kind = kind, _kind(kind, employment_id)
    if not kind.deletable:
        raise Http404
    try:
        TenantManager(request.context).delete_master_data(name, pk, employment_id)
    except NotFound:
        raise Http404
    except RuleViolation as e:
        messages.error(request, f"{kind.title} {e}")
    else:
        messages.success(request, f"{kind.title} gelöscht.")
    return redirect(safe_next(request, _area_url(kind, tenant, employment_id)))


# --- Assistenzpersonen ------------------------------------------------------------------------------

def _to_wage_rate(tenant, employment_id):
    return redirect(reverse("verwaltung:bearbeiten_a", args=[tenant.id, employment_id, "wage_rate"])
                    + "?next=" + reverse("verwaltung:anstellung", args=[tenant.id, employment_id]))


@tenant_administration
def new_assistant(request, tenant):
    form = NewAssistantForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            employment_id = TenantManager(request.context).create_assistant(form.to_input())
        except RuleViolation as e:
            apply_errors(form, e)
        else:
            messages.success(request, f"{form.cleaned_data['first_name']} {form.cleaned_data['name']} erfasst. "
                                      f"Jetzt den Vertragsansatz erfassen.")
            return _to_wage_rate(tenant, employment_id)
    return render(request, "verwaltung/formular.html", {
        "insured_person": tenant, "bereich": "assistenz", "title": "Neue Assistenzperson", "form": form,
        "gruppen": [("", list(form))], "zurueck": reverse("verwaltung:assistenz", args=[tenant.id]),
        "hinweis": "Die Person erhält ein Login für die Erfassung; den Login-Link fordert sie mit ihrer E-Mail an."})


@tenant_administration
def employ(request, tenant):
    """Bestehende Assistenzperson beim Mandanten anstellen (MAN-03, MAN-08)."""
    manager = TenantManager(request.context)
    form = EmployForm(request.POST or None, options=manager.list_employable_assistants())
    if request.method == "POST" and form.is_valid():
        try:
            employment_id = manager.employ_assistant(form.cleaned_data["assistant"], form.cleaned_data["night_shifts"])
        except RuleViolation as e:
            apply_errors(form, e)
        else:
            messages.success(request, f"{form.display_name()} angestellt. Jetzt den Vertragsansatz erfassen.")
            return _to_wage_rate(tenant, employment_id)
    return render(request, "verwaltung/formular.html", {
        "insured_person": tenant, "bereich": "assistenz", "title": "Bestehende Person anstellen", "form": form,
        "gruppen": [("", list(form))], "zurueck": reverse("verwaltung:assistenz", args=[tenant.id])})


# --- Angehörige -------------------------------------------------------------------------------------

def _to_relatives(tenant):
    return redirect("verwaltung:personen", tenant.id)


@tenant_administration
def new_relative(request, tenant):
    person = RelativeForm(request.POST or None, prefix="p")
    right = AssignmentForm(request.POST or None, prefix="z")
    if request.method == "POST" and person.is_valid() and right.is_valid():
        try:
            TenantManager(request.context).create_relative(person.to_input(), right.to_input())
        except RuleViolation as e:
            apply_errors(person, e)
        else:
            messages.success(request, f"{person.display_name()} erfasst.")
            return _to_relatives(tenant)
    return render(request, "verwaltung/formular.html", {
        "insured_person": tenant, "bereich": "personen", "title": "Angehörige Person erfassen", "form": person,
        "gruppen": [("", list(person)), ("Für diesen Mandanten", list(right))], "formulare": [person, right],
        "zurueck": reverse("verwaltung:personen", args=[tenant.id])})


@tenant_administration
def assign(request, tenant):
    manager = TenantManager(request.context)
    form = AssignForm(request.POST or None, options=manager.list_assignable_relatives())
    if request.method == "POST" and form.is_valid():
        try:
            manager.assign_relative(form.cleaned_data["assistant"], AssignmentInput(
                form.cleaned_data["relationship"], form.cleaned_data["administration"]))
        except RuleViolation as e:
            apply_errors(form, e)
        else:
            messages.success(request, f"{form.display_name()} zugeordnet.")
            return _to_relatives(tenant)
    return render(request, "verwaltung/formular.html", {
        "insured_person": tenant, "bereich": "personen", "title": "Bestehende Person zuordnen", "form": form,
        "gruppen": [("", list(form))], "zurueck": reverse("verwaltung:personen", args=[tenant.id])})


@tenant_administration
def edit_assignment(request, tenant, assignment_id):
    manager = TenantManager(request.context)
    try:
        assignment = manager.get_assignment(assignment_id)
    except NotFound:
        raise Http404
    person = RelativeForm(request.POST or None, prefix="p", assignment=assignment)
    right = AssignmentForm(request.POST or None, prefix="z", assignment=assignment)
    own = not manager.can_remove_assignment(assignment)
    if own:
        right.fields["administration"].disabled = True
        right.fields["administration"].help_text = "Das eigene Verwaltungsrecht kann nur eine andere Verwaltung entziehen."
    if request.method == "POST" and person.is_valid() and right.is_valid():
        try:
            manager.update_assignment(assignment.id, person.to_input(), right.to_input())
        except RuleViolation as e:
            apply_errors(person, e)
        else:
            messages.success(request, f"{person.display_name()} gespeichert.")
            return _to_relatives(tenant)
    return render(request, "verwaltung/formular.html", {
        "insured_person": tenant, "bereich": "personen", "title": f"{assignment.full_name} bearbeiten", "form": person,
        "gruppen": [("", list(person)), ("Für diesen Mandanten", list(right))], "formulare": [person, right],
        "zurueck": reverse("verwaltung:personen", args=[tenant.id]),
        "loeschen": None if own else reverse("verwaltung:zuordnung_entfernen", args=[tenant.id, assignment.id]),
        "loeschen_text": "Vom Mandanten entfernen",
        "hinweis": "Name und E-Mail gelten für alle Mandanten, denen die Person zugeordnet ist."})


@tenant_administration
@require_POST
def remove_assignment(request, tenant, assignment_id):
    manager = TenantManager(request.context)
    try:
        assignment = manager.get_assignment(assignment_id)
        manager.remove_assignment(assignment_id)
    except NotFound:
        raise Http404
    except RuleViolation as e:
        messages.error(request, str(e))
    else:
        messages.success(request, f"{assignment.full_name} vom Mandanten entfernt.")
    return _to_relatives(tenant)


# --- Einsätze (Korrektur durch die Verwaltung) ------------------------------------------------------

def _shift_page(request, tenant, employment, month, form, shift=None):
    quick_hours = ShiftManager(request.context).list_quick_hours(employment.id)
    return render(request, "verwaltung/einsatz.html", {
        "insured_person": tenant, "bereich": "assistenz", "employment": employment, "m": month, "form": form,
        "shift": shift, "schnellwahl": quick_hours})


def _month_of(manager, tenant, employment_id, year, month):
    """Monatsansicht einer Anstellung dieses Mandanten (fremd → 404; der Kontext gilt nur für den Mandanten)."""
    try:
        return manager.show_month(employment_id, year, month)
    except NotFound:
        raise Http404


@tenant_administration
def new_shift(request, tenant, employment_id, year, month):
    if not 1 <= month <= 12:
        raise Http404
    manager = ShiftManager(request.context)
    view = _month_of(manager, tenant, employment_id, year, month)
    if not view.editable:
        messages.error(request, view.describe_lock("zuerst wieder öffnen"))
        return redirect("verwaltung:monat", tenant.id, employment_id, year, month)
    form = ShiftForm(request.POST or None, employment=view.employment,
                     initial={"date": min(get_month_bounds(year, month)[1], clock.today())})
    if request.method == "POST" and form.is_valid():
        data = form.to_input()
        try:
            manager.record_shift(employment_id, data)
        except RuleViolation as e:
            form.apply_errors(e)
        else:
            messages.success(request, f"Einsatz vom {data.date:%d.%m.%Y} gespeichert.")
            return redirect("verwaltung:monat", tenant.id, employment_id, data.date.year, data.date.month)
    return _shift_page(request, tenant, view.employment, view.month, form)


def _shift(manager, tenant, employment_id, shift_id):
    try:
        shift = manager.find_shift(shift_id)
    except NotFound:
        raise Http404
    if shift.employment_id != employment_id:
        raise Http404
    return shift, _month_of(manager, tenant, employment_id, shift.date.year, shift.date.month)


@tenant_administration
def edit_shift(request, tenant, employment_id, pk):
    manager = ShiftManager(request.context)
    shift, view = _shift(manager, tenant, employment_id, pk)
    if not view.editable:
        messages.error(request, view.describe_lock("zuerst wieder öffnen"))
        return redirect("verwaltung:monat", tenant.id, employment_id, view.month.year, view.month.month)
    form = ShiftForm(request.POST or None, employment=view.employment, shift=shift)
    if request.method == "POST" and form.is_valid():
        data = form.to_input()
        try:
            manager.update_shift(employment_id, shift.id, data)
        except RuleViolation as e:
            form.apply_errors(e)
        else:
            messages.success(request, "Einsatz geändert.")
            return redirect("verwaltung:monat", tenant.id, employment_id, data.date.year, data.date.month)
    return _shift_page(request, tenant, view.employment, view.month, form, shift)


@tenant_administration
@require_POST
def delete_shift(request, tenant, employment_id, pk):
    manager = ShiftManager(request.context)
    shift, view = _shift(manager, tenant, employment_id, pk)
    try:
        manager.delete_shift(employment_id, shift.id)
    except RuleViolation as e:
        messages.error(request, str(e))
    else:
        messages.success(request, "Einsatz gelöscht.")
    return redirect("verwaltung:monat", tenant.id, employment_id, view.month.year, view.month.month)
