"""Hilflosenentschädigung: Aufenthalte erfassen (HE-04/05) für Angehörige und Verwaltung.

Nur zugeordnete Mandanten; fremde ergeben 404 (SEC-02, MAN-06, MAN-14). Bearbeiten und Löschen eines
Aufenthalts nutzt auch die Verwaltung (Rücksprung mit `next`).
"""

from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from managers.access import AccessManager
from managers.calendar_feed import TENANT_KINDS, CalendarFeedManager
from managers.helplessness_allowance import HelplessnessAllowanceManager
from utilities import clock
from utilities.errors import InvalidInput, NotFound, RuleViolation
from utilities.periods import MONTH_NAMES, get_current_quarter
from web.common.calendar import describe_feed
from web.common.forms import MonthNightsForm, PatternForm, StayForm
from web.common.security import safe_next


def _manager(request, tenant_id) -> HelplessnessAllowanceManager:
    try:
        return HelplessnessAllowanceManager(AccessManager.get_context(request.user, tenant_id=tenant_id))
    except NotFound:
        raise Http404


def saved_message(request, manager, data):
    name = next((o.name for o in manager.list_locations(data.location_id) if o.id == data.location_id), "")
    messages.success(request, f"{name}: {(data.end - data.start).days} Nächte gespeichert "
                              f"({data.start:%d.%m.}–{data.end:%d.%m.%Y}).")


def _quarter_of(day):
    return day.year, (day.month - 1) // 3 + 1


@login_required
def current(request):
    """MAN-07: bei mehreren betreuten Personen zuerst wählen."""
    context = AccessManager.get_context(request.user)
    tenants = HelplessnessAllowanceManager.list_tenants(context)
    year, quarter = get_current_quarter(clock.today())
    if not tenants:
        if context.is_system_administrator:  # SEC-07: Aufenthalte erst nach Freischaltung des Mandanten
            messages.info(request, "Für die Daten eines Mandanten zuerst im Systembereich freischalten.")
            return redirect("verwaltung:system")
        raise Http404
    if len(tenants) == 1:
        return redirect("he:quartal", insured_person_id=tenants[0].id, year=year, quarter=quarter)
    return render(request, "he/auswahl.html", {"personen": tenants, "year": year, "quarter": quarter})


@login_required
def quarter(request, insured_person_id, year, quarter):
    if not 1 <= quarter <= 4:
        raise Http404
    manager = _manager(request, insured_person_id)
    view = manager.show_quarter(year, quarter)
    form = None
    if not view.locked:
        form = StayForm(request.POST or None, locations=manager.list_locations(),
                        initial={"start": view.suggested_start})
        if request.method == "POST" and form.is_valid():
            data = form.to_input()
            try:
                manager.record_stay(data)
            except RuleViolation as e:
                form.apply_errors(e)
            else:
                saved_message(request, manager, data)
                return redirect("he:quartal", insured_person_id=insured_person_id, year=year, quarter=quarter)
    first_month = 3 * quarter - 2
    return render(request, "he/quartal.html", {
        "beneficiary": view.tenant, "year": year, "quarter": quarter, "ansicht": view, "fehler": view.error,
        "stays": view.stays, "form": form, "gesperrt": view.locked, "vor_erfassung": view.before_recording,
        "vor": view.previous, "nach": view.next, "administration": view.administration,
        "monate": [(m, MONTH_NAMES[m - 1]) for m in range(first_month, first_month + 3)],
        "abos": [describe_feed(v) for v in CalendarFeedManager(manager.context).show_feeds(TENANT_KINDS)
                 if v.enabled],  # PLA-16: nur lesen, die Verwaltung schaltet sie in den Einstellungen
    })


@login_required
def month(request, insured_person_id, year, month):
    """HE-10: Monatsmaske, eine Zeile pro Nacht; Angehörige und Verwaltung (Rücksprung mit `next`)."""
    if not 1 <= month <= 12:
        raise Http404
    manager = _manager(request, insured_person_id)
    try:
        view = manager.show_month(year, month)
    except RuleViolation as e:
        messages.error(request, str(e))
        return redirect("he:quartal", insured_person_id, *_quarter_of(date(year, month, 1)))
    form = MonthNightsForm(request.POST if request.method == "POST" and not view.locked else None,
                           nights=view.nights, locations=view.locations, disabled=view.locked)
    if form.is_bound and form.is_valid():
        try:
            changes = manager.record_month(year, month, form.to_input())
        except InvalidInput as e:
            form.add_error(None, str(e))
        except RuleViolation as e:
            messages.error(request, str(e))
        else:
            messages.success(request, f"{view.label} gespeichert." if changes else f"{view.label}: keine Änderung.")
            return redirect(request.get_full_path())  # auf der Monatsmaske bleiben, `next` behalten
    return render(request, "he/monat.html", {
        "beneficiary": view.tenant, "ansicht": view, "form": form, "gesperrt": view.locked,
        "weiter": safe_next(request, ""),
    })


def _stay(request, pk):
    """Manager und Aufenthalt; der Mandant ergibt sich aus dem Aufenthalt (fremd → 404)."""
    try:
        tenant_id = HelplessnessAllowanceManager.find_stay_tenant(AccessManager.get_context(request.user), pk)
    except NotFound:
        raise Http404
    manager = _manager(request, tenant_id)
    return manager, manager.get_stay(pk)


def _back(request, tenant_id, year, quarter):
    """Nach Bearbeiten/Löschen zur aufrufenden Seite (Verwaltung) oder zum Quartal der Angehörigen."""
    target = safe_next(request)
    if target:
        return redirect(target)
    return redirect("he:quartal", tenant_id, year, quarter)


@login_required
def edit_stay(request, pk):
    manager, stay = _stay(request, pk)
    tenant_id = manager.context.tenant_id
    if manager.is_stay_locked(stay):
        messages.error(request, manager.describe_lock(stay.start, stay.end))
        return _back(request, tenant_id, *_quarter_of(stay.start))
    form = StayForm(request.POST or None, locations=manager.list_locations(stay.location_id), stay=stay)
    if request.method == "POST" and form.is_valid():
        data = form.to_input()
        try:
            manager.update_stay(pk, data)
        except RuleViolation as e:
            form.apply_errors(e)
        else:
            messages.success(request, "Aufenthalt geändert.")
            return _back(request, tenant_id, *_quarter_of(data.start))
    return render(request, "he/aufenthalt.html", {"form": form, "stay": stay, "insured_person_id": tenant_id,
                                                  "zurueck": _quarter_of(stay.start),
                                                  "weiter": safe_next(request, "")})


@login_required
@require_POST
def delete_stay(request, pk):
    manager, stay = _stay(request, pk)
    try:
        manager.delete_stay(pk)
    except RuleViolation as e:
        messages.error(request, str(e))
    else:
        messages.success(request, "Aufenthalt gelöscht.")
    return _back(request, manager.context.tenant_id, *_quarter_of(stay.start))


@login_required
def pattern(request, insured_person_id):
    """HE-13: Ort nach Muster für Angehörige und Verwaltung; zuerst Vorschau, dann speichern."""
    manager = _manager(request, insured_person_id)
    action = request.POST.get("aktion") if request.method == "POST" else None
    form = PatternForm(request.POST if action else None, locations=manager.list_locations(),
                       initial={"start": clock.today()})
    preview = None
    if action and form.is_valid():
        data = form.to_input()
        try:
            if action == "speichern":
                result = manager.apply_pattern(data)
            else:
                preview = manager.preview_pattern(data)
        except RuleViolation as e:
            form.apply_errors(e)
        else:
            if action == "speichern":
                messages.success(request, f"{result.location.name}: {len(result.changed)} Nächte gespeichert"
                                          + (f", {_skipped(result)} ausgelassen." if _skipped(result) else "."))
                return redirect(safe_next(request, "") or reverse("he:quartal", args=[
                    insured_person_id, *_quarter_of(data.start)]))
    return render(request, "he/muster.html", {
        "beneficiary": manager.get_tenant(), "form": form, "vorschau": preview,
        "weiter": safe_next(request, ""), "quartal": _quarter_of(clock.today()),
    })


def _skipped(result) -> int:
    return len(result.locked) + len(result.holiday) + len(result.occupied)
