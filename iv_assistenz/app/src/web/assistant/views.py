"""Mobile Zeiterfassung der Assistenzperson (ERF-*); nur eigene, aktive Anstellungen (MAN-03/06)."""

import io
from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from managers.access import AccessManager
from managers.payroll import PayrollManager
from managers.shift import ShiftManager
from utilities import clock
from utilities.errors import NotFound, RuleViolation
from utilities.periods import get_adjacent_months, get_month_bounds, format_month_label
from web.common.forms import ShiftForm

from .forms import ConfirmPlannedNightForm, SubmitForm


def _manager(request) -> ShiftManager:
    return ShiftManager(AccessManager.get_context(request.user))


def _own_employments(manager):
    """Aktive Anstellungen der Assistenzperson; ohne Profil 404."""
    try:
        return manager.list_own_employments()
    except NotFound:
        raise Http404("Kein Assistenzperson-Profil zu diesem Login.")


def _own_employment(manager, employment_id):
    for employment in _own_employments(manager):
        if employment.id == employment_id:
            return employment
    raise Http404


def _own_shift(manager, shift_id):
    """Einsatz einer eigenen, aktiven Anstellung (Verwaltungen sehen hier nur ihre eigenen Einsätze)."""
    own = {a.id: a for a in _own_employments(manager)}
    try:
        shift = manager.find_shift(shift_id)
    except NotFound:
        raise Http404
    if shift.employment_id not in own:
        raise Http404
    return own[shift.employment_id], shift


@login_required
def current(request):
    """MAN-07: bei mehreren Anstellungen zuerst den Mandanten wählen."""
    employments = _own_employments(_manager(request))
    today = clock.today()
    if len(employments) == 1:
        return redirect("erfassung:monat", employments[0].id, today.year, today.month)
    return render(request, "erfassung/auswahl.html", {"employments": employments, "heute": today})


@login_required
def month(request, employment_id, year, month):
    if not 1 <= month <= 12:
        raise Http404
    manager = _manager(request)
    employment = _own_employment(manager, employment_id)
    view = manager.show_month(employment.id, year, month)
    form = None
    if view.editable:
        if request.method == "POST":
            form = ShiftForm(request.POST, employment=employment)
            if form.is_valid():
                data = form.to_input()
                try:
                    ids = manager.record_shift(employment.id, data)
                except RuleViolation as e:
                    form.apply_errors(e)
                else:
                    text = f"Einsatz vom {data.date:%d.%m.%Y} gespeichert."
                    if len(ids) > 1:
                        text += f" Morgenstunden am {data.date + timedelta(days=1):%d.%m.%Y} ebenfalls gespeichert."
                    messages.success(request, text)
                    return redirect("erfassung:monat", employment.id, data.date.year, data.date.month)
        else:
            suggestion = clock.today()
            if (suggestion.year, suggestion.month) != (year, month):
                first, last = get_month_bounds(year, month)
                suggestion = last if last < suggestion else first
            form = ShiftForm(employment=employment, initial={"date": suggestion})
    previous, following = get_adjacent_months(year, month)
    return render(request, "erfassung/monat.html", {
        "m": view.month, "ansicht": view, "bearbeitbar": view.editable, "employment": employment,
        "mehrere": len(_own_employments(manager)) > 1, "form": form, "shifts": view.shifts,
        "schnellwahl": manager.list_quick_hours(employment.id), "vor": previous, "nach": following, "nach_erlaubt": following <= clock.today(),
        "einreichen_form": SubmitForm(), "vorschlag_form": ConfirmPlannedNightForm(),
        "naechste": (manager.list_upcoming_planned_nights(employment.id)
                     if (year, month) == (clock.today().year, clock.today().month) else []),
    })


@login_required
def edit_shift(request, pk):
    manager = _manager(request)
    employment, shift = _own_shift(manager, pk)
    view = manager.show_month(employment.id, shift.date.year, shift.date.month)
    if not view.editable:
        messages.error(request, view.describe_lock())
        return redirect("erfassung:monat", employment.id, shift.date.year, shift.date.month)
    form = ShiftForm(request.POST or None, employment=employment, shift=shift)
    if request.method == "POST" and form.is_valid():
        data = form.to_input()
        try:
            manager.update_shift(employment.id, shift.id, data)
        except RuleViolation as e:
            form.apply_errors(e)
        else:
            messages.success(request, "Einsatz geändert.")
            return redirect("erfassung:monat", employment.id, data.date.year, data.date.month)
    return render(request, "erfassung/einsatz.html", {"form": form, "shift": shift,
                                                     "schnellwahl": manager.list_quick_hours(employment.id)})


@login_required
@require_POST
def delete_shift(request, pk):
    manager = _manager(request)
    employment, shift = _own_shift(manager, pk)
    try:
        manager.delete_shift(employment.id, shift.id)
        messages.success(request, "Einsatz gelöscht.")
    except RuleViolation:
        pass
    return redirect("erfassung:monat", employment.id, shift.date.year, shift.date.month)


@login_required
@require_POST
def submit_month(request, employment_id, year, month):
    """ERF-07/ERF-12: Monat einreichen mit digitaler Bestätigung."""
    manager = _manager(request)
    _own_employment(manager, employment_id)
    try:
        manager.submit_month(employment_id, year, month, confirmed=SubmitForm(request.POST).is_valid())
    except RuleViolation as e:
        messages.error(request, str(e))
    else:
        messages.success(request, f"{format_month_label(year, month)} eingereicht und bestätigt. Danke!")
    return redirect("erfassung:monat", employment_id, year, month)


@login_required
@require_POST
def planned_night(request, employment_id, year, month, day):
    """PLA-04: geplante Nachtwache bestätigen (`confirm`, mit Morgenstunden) oder verwerfen (`dismiss`)."""
    manager = _manager(request)
    _own_employment(manager, employment_id)
    try:
        night = date(year, month, day)
    except ValueError:
        raise Http404
    form = ConfirmPlannedNightForm(request.POST)
    try:
        if "dismiss" in request.POST:
            manager.dismiss_planned_night(employment_id, night)
            messages.success(request, f"Vorschlag für die Nacht vom {night:%d.%m.%Y} verworfen.")
        elif form.is_valid():
            morning_hours = form.cleaned_data["morning_hours"] or None
            ids = manager.confirm_planned_night(employment_id, night, morning_hours)
            text = f"Nachtwache vom {night:%d.%m.%Y} bestätigt."
            if len(ids) > 1:
                text += f" Morgenstunden am {night + timedelta(days=1):%d.%m.%Y} ebenfalls gespeichert."
            messages.success(request, text)
        else:
            messages.error(request, "Stunden am Morgen: " + " ".join(form.errors.get("morning_hours", [])))
    except RuleViolation as e:
        messages.error(request, str(e))
    return redirect("erfassung:monat", employment_id, year, month)


@login_required
def documents(request):
    """DOS-07: eigene Lohnabrechnungen und Rapporte (freigegebene Monate, neueste Version)."""
    manager = PayrollManager(AccessManager.get_context(request.user))
    return render(request, "erfassung/dokumente.html", {"dokumente": manager.list_own_documents()})


@login_required
def document(request, version_id):
    try:
        doc = PayrollManager(AccessManager.get_context(request.user)).open_own_document(version_id)
    except NotFound:
        raise Http404
    return FileResponse(io.BytesIO(doc.content), content_type="application/pdf", filename=doc.file_name)
