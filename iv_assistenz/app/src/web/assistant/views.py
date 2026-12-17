"""Mobile Zeiterfassung der Assistenzperson (ERF-*); nur eigene, aktive Anstellungen (MAN-03/06)."""

import io
from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.views.decorators.http import require_POST

from managers.access import AccessManager
from managers.payroll import PayrollManager
from managers.shift import ShiftInput, ShiftManager
from utilities import clock
from utilities.errors import NotFound, RuleViolation
from utilities.periods import get_adjacent_months, get_month_bounds, format_month_label
from web.common.forms import ShiftForm
from web.common.responses import download

from .forms import ConfirmPlannedNightForm, GridEntryForm, SubmitForm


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
def month_list(request, employment_id, year, month):
    """Erfassung mit Formular und Liste (zweite Ansicht neben dem Raster, ERF-06)."""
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
                    return redirect("erfassung:liste", employment.id, data.date.year, data.date.month)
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


def _find_day(grid, value):
    """Tag des Rasters aus der Adresse («?tag=15»); unbekannt oder nicht erfassbar → None."""
    return next((d for d in grid.days if str(d.day.day) == value and d.recordable), None)


def _build_sheet(request, manager, grid):
    """ERF-19: Eingabebereich unter dem Raster zur Auswahl in der Adresse; ohne Auswahl None."""
    if "einreichen" in request.GET:
        return {"kind": "submit", "form": SubmitForm(),
                "open_nights": [d.day for d in grid.days if d.night_state == "suggested"]}
    night, day = _find_day(grid, request.GET.get("nacht")), _find_day(grid, request.GET.get("tag"))
    exact = "genau" in request.GET
    if night is not None and night.night:
        hours, choices = night.morning_after_hours, list(manager.MORNING_QUICK_HOURS)
        return {"kind": "night", "day": night, "shift": night.night, "hours": hours, "choices": choices,
                "exact": exact or bool(hours and hours not in choices),
                "morning_possible": night.day < clock.today()}
    if night is not None and night.planned:
        return {"kind": "planned", "day": night, "can_dismiss": night.night_state == "suggested"}
    if day is None:
        return None
    entries = list(day.morning) + list(day.shifts)
    wanted = request.GET.get("einsatz")
    shift = next((e for e in entries if str(e.id) == wanted), None)
    if shift is None and wanted != "neu" and day.shifts:
        shift = day.shifts[0]
    hours, choices = shift.hours if shift else None, manager.list_quick_hours(grid.month.employment.id)
    return {"kind": "day", "day": day, "entries": entries, "shift": shift, "hours": hours, "choices": choices,
            "exact": exact or bool(hours and hours not in choices)}


@login_required
def month_grid(request, employment_id, year, month):
    """ERF-19: Monat als Raster; die Nächte liegen zwischen den Tagen. Die Auswahl steht in der Adresse
    (`?nacht=14`, `?tag=15&einsatz=…`), damit die Seite auch ohne JavaScript funktioniert."""
    if not 1 <= month <= 12:
        raise Http404
    manager = _manager(request)
    employment = _own_employment(manager, employment_id)
    grid = manager.show_grid(employment.id, year, month)
    view = grid.month
    today = clock.today()
    previous, following = get_adjacent_months(year, month)
    context = {
        "raster": grid, "ansicht": view, "m": view.month, "employment": employment,
        "mehrere": len(_own_employments(manager)) > 1, "vor": previous, "nach": following,
        "nach_erlaubt": following <= today,
    }
    if not view.editable:
        documents = PayrollManager(AccessManager.get_context(request.user)).list_own_documents()
        context["dokument"] = next((d for d in documents if view.month.status == "approved" and (
            d.employment_id, d.year, d.month) == (employment.id, year, month)), None)
        return render(request, "erfassung/raster_gesperrt.html", context)
    last = get_month_bounds(year, month)[1]
    context["blatt"] = _build_sheet(request, manager, grid)
    context["spaeter"] = ([p for p in manager.list_upcoming_planned_nights(employment.id) if p.day > last]
                          if (year, month) == (today.year, today.month) else [])
    return render(request, "erfassung/raster.html", context)


def _parse_day(year, month, value):
    try:
        return date(year, month, int(value))
    except (ValueError, OverflowError):
        raise Http404


def _save_entry(manager, employment_id, request, year, month):
    """Eingabebereich speichern; liefert die Auswahl, die danach offen bleibt."""
    form = GridEntryForm(request.POST)
    night = _parse_day(year, month, request.POST["nacht"]) if "nacht" in request.POST else None
    day = None if night else _parse_day(year, month, request.POST.get("tag", ""))
    selection = {"nacht": night.day} if night else {"tag": day.day}
    if not form.is_valid():
        raise RuleViolation(" ".join(e for errors in form.errors.values() for e in errors))
    hours, remark, shift_id = form.get_hours(), form.get_remark(), form.cleaned_data["shift"]
    if night:
        manager.change_night(employment_id, night, hours, remark)
    elif shift_id:
        manager.change_shift(employment_id, shift_id, hours, remark)
        selection["einsatz"] = shift_id
    elif hours:
        selection["einsatz"] = manager.record_shift(employment_id, ShiftInput(day, hours, remark=remark or ""))[0]
    return {} if "fertig" in request.POST else selection


@login_required
@require_POST
def record_in_grid(request, employment_id, year, month):
    """ERF-19: eine Eingabe im Raster speichern. Jeder Tipp gilt sofort; Regeln und Sperren prüft der Manager."""
    manager = _manager(request)
    _own_employment(manager, employment_id)
    post, selection = request.POST, {}
    try:
        if "nacht_erfassen" in post:
            night = _parse_day(year, month, post["nacht_erfassen"])
            manager.record_shift(employment_id, ShiftInput(night, night_shift=True))
            selection = {"nacht": night.day}
        elif "nacht_verwerfen" in post:
            manager.dismiss_planned_night(employment_id, _parse_day(year, month, post["nacht_verwerfen"]))
        elif "nacht_entfernen" in post:
            manager.remove_night(employment_id, _parse_day(year, month, post["nacht_entfernen"]))
        elif "stunden_entfernen" in post:
            form = GridEntryForm({"shift": post["stunden_entfernen"]})
            if not form.is_valid() or form.cleaned_data["shift"] is None:
                raise Http404
            manager.remove_hours(employment_id, form.cleaned_data["shift"])
        else:
            selection = _save_entry(manager, employment_id, request, year, month)
    except NotFound:
        raise Http404
    except RuleViolation as e:
        messages.error(request, str(e))
        selection = {k: post[k] for k in ("nacht", "tag") if post.get(k, "").isdigit()}
    url = reverse("erfassung:monat", args=[employment_id, year, month])
    return redirect(f"{url}?{urlencode(selection)}" if selection else url)


@login_required
def edit_shift(request, pk):
    manager = _manager(request)
    employment, shift = _own_shift(manager, pk)
    view = manager.show_month(employment.id, shift.date.year, shift.date.month)
    if not view.editable:
        messages.error(request, view.describe_lock())
        return redirect("erfassung:liste", employment.id, shift.date.year, shift.date.month)
    form = ShiftForm(request.POST or None, employment=employment, shift=shift)
    if request.method == "POST" and form.is_valid():
        data = form.to_input()
        try:
            manager.update_shift(employment.id, shift.id, data)
        except RuleViolation as e:
            form.apply_errors(e)
        else:
            messages.success(request, "Einsatz geändert.")
            return redirect("erfassung:liste", employment.id, data.date.year, data.date.month)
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
    return redirect("erfassung:liste", employment.id, shift.date.year, shift.date.month)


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
    return redirect("erfassung:liste", employment_id, year, month)


@login_required
def documents(request):
    """DOS-07: eigene Lohnabrechnungen und Rapporte (freigegebene Monate, neueste Version)."""
    manager = PayrollManager(AccessManager.get_context(request.user))
    return render(request, "erfassung/dokumente.html", {"dokumente": manager.list_own_documents()})


@login_required
def documents_package(request):
    """DOS-10: alle eigenen Abrechnungen als ZIP."""
    try:
        package = PayrollManager(AccessManager.get_context(request.user)).create_own_documents_package()
    except RuleViolation as e:
        messages.error(request, str(e))
        return redirect("erfassung:dokumente")
    return download(package)


@login_required
def document(request, version_id):
    try:
        doc = PayrollManager(AccessManager.get_context(request.user)).open_own_document(version_id)
    except NotFound:
        raise Http404
    return FileResponse(io.BytesIO(doc.content), content_type="application/pdf", filename=doc.file_name)
