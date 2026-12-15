"""PLA-03: Planung der Nachtwachen pro Monat – Verwaltung plant, Angehörige lesen (PLA-02).
PLA-06/07: Jahresübersicht pro Schuljahr mit Summen, lesend für Verwaltung und Angehörige.

Für das Mobiltelefon im Hochformat gebaut (PLA-12): eine Zeile pro Nacht, Auswahl der Assistenzperson mit einem
Tipp, Speichern unten fixiert. Fremde Mandanten → 404.
"""

from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render

from managers.access import AccessManager
from managers.planning import PlanningManager
from utilities import clock
from utilities.periods import get_current_quarter
from utilities.errors import InvalidInput, NotFound, RuleViolation
from web.common.forms import date_input
from web.common.security import safe_next
from web.common.templatetags.planung import ortfarbe

NONE = ""
REMARK_MAX_LENGTH = 200  # wie das Modell (PLA-01)


def location_label(location) -> str:
    """Beschriftung eines Orts auf dem Chip: Kürzel, «⌂» für zu Hause ohne Kürzel."""
    return location.abbreviation or ("⌂" if location.default else location.name[:2])


class PlanMonthForm(forms.Form):
    """Pro Nacht `night_<tag>`: Kürzel der Assistenzperson oder «–» (keine Nachtwache), dazu `remark_<tag>`:
    Bemerkung zur geplanten Nachtwache (PLA-01) und für die Verwaltung `location_<tag>`: Ort der Nacht (PLA-13)."""

    def __init__(self, *args, view, **kwargs):
        super().__init__(*args, **kwargs)
        options = [(str(a.employment_id), a.abbreviation or a.first_name) for a in view.options]
        places = [(str(loc.id), location_label(loc)) for loc in view.locations]
        self.rows = []
        for n in view.nights:
            if view.editable:
                self.fields[f"location_{n.day.day}"] = forms.TypedChoiceField(
                    label=f"Ort {n.day:%d.%m.}", choices=places, coerce=int, initial=str(n.location.id),
                    required=False, empty_value=None,
                    widget=forms.RadioSelect, disabled=n.location_locked)
            current = str(n.employment_id) if n.employment_id is not None else NONE
            choices = [(NONE, "–")] + options
            if current and current not in {value for value, _ in options}:
                choices.append((current, n.planned_abbreviation or "?"))
            name = f"night_{n.day.day}"
            disabled = not view.editable or n.locked
            self.fields[name] = forms.ChoiceField(
                label=f"{n.day:%d.%m.}", choices=choices, required=False, initial=current,
                widget=forms.RadioSelect, disabled=disabled)
            self.fields[f"remark_{n.day.day}"] = forms.CharField(
                label=f"Bemerkung {n.day:%d.%m.}", required=False, initial=n.remark, max_length=REMARK_MAX_LENGTH,
                disabled=disabled, widget=forms.TextInput(attrs={"placeholder": "z. B. Übergabe 21 Uhr"}))
            self.rows.append((n, name))

    def bound_rows(self):
        return [(n, self[name], self[f"remark_{n.day.day}"],
                 self[f"location_{n.day.day}"] if f"location_{n.day.day}" in self.fields else None)
                for n, name in self.rows]

    def to_input(self) -> dict:
        """Nacht → Anstellung (None = keine Nachtwache); gesperrte Nächte bleiben aussen vor."""
        return {n.day: (int(self.cleaned_data[name]) if self.cleaned_data[name] else None)
                for n, name in self.rows if not self.fields[name].disabled}

    def to_locations(self) -> dict:
        """PLA-13: Nacht → Ort; Nächte in eingereichten HE-Quartalen bleiben aussen vor."""
        chosen = {n.day: self.cleaned_data.get(f"location_{n.day.day}") for n, _ in self.rows
                  if f"location_{n.day.day}" in self.fields and not self.fields[f"location_{n.day.day}"].disabled}
        return {day: location for day, location in chosen.items() if location is not None}  # ohne Angabe: bleibt

    def to_remarks(self) -> dict:
        """PLA-01: Nacht → Bemerkung; gesperrte Nächte bleiben aussen vor."""
        return {n.day: self.cleaned_data[f"remark_{n.day.day}"] for n, name in self.rows
                if not self.fields[name].disabled}


class PlanQuarterForm(forms.Form):
    """PLA-14: pro Nacht `l_<JJJJMMTT>` (Ort) und `n_<JJJJMMTT>` (Anstellung oder leer = keine Nachtwache);
    gesperrte Nächte erhalten kein Feld bzw. ein gesperrtes. Gesetzt werden die Felder im Kalender per Pinsel."""

    def __init__(self, *args, view, **kwargs):
        super().__init__(*args, **kwargs)
        places = [(str(loc.id), location_label(loc)) for loc in view.locations]
        options = [(NONE, "–")] + [(str(a.employment_id), a.abbreviation or a.first_name) for a in view.options]
        self.months = []
        for m in view.months:
            rows = []
            for n in m.nights:
                key = f"{n.day:%Y%m%d}"
                self.fields[f"l_{key}"] = forms.TypedChoiceField(
                    choices=places, coerce=int, initial=str(n.location.id), required=False, empty_value=None,
                    widget=forms.HiddenInput, disabled=not view.editable or n.location_locked)
                current = str(n.employment_id) if n.employment_id is not None else NONE
                choices = options + ([(current, n.planned_abbreviation or "?")]
                                     if current not in {v for v, _ in options} else [])
                self.fields[f"n_{key}"] = forms.ChoiceField(
                    choices=choices, initial=current, required=False, widget=forms.HiddenInput,
                    disabled=not view.editable or n.locked)
                rows.append((n, self[f"l_{key}"], self[f"n_{key}"]))
            self.months.append((m, range(m.nights[0].day.weekday()), rows))

    def _open(self, prefix):
        return [(n.day, f"{prefix}_{n.day:%Y%m%d}") for m, _, rows in self.months for n, _, _ in rows
                if not self.fields[f"{prefix}_{n.day:%Y%m%d}"].disabled]

    def to_input(self) -> dict:
        """Nacht → Anstellung (None = keine Nachtwache); gesperrte Nächte bleiben aussen vor."""
        return {day: int(self.cleaned_data[name]) if self.cleaned_data[name] else None
                for day, name in self._open("n")}

    def to_locations(self) -> dict:
        """Nacht → Ort; Nächte in eingereichten HE-Quartalen und ohne Angabe bleiben aussen vor."""
        return {day: self.cleaned_data[name] for day, name in self._open("l") if self.cleaned_data[name] is not None}


class LocationRangeForm(forms.Form):
    """PLA-13: Ort für mehrere Nächte (wie ein HE-Aufenthalt: erste Nacht bis Morgen nach der letzten Nacht)."""

    start = forms.DateField(label="von (erste Nacht)", widget=date_input())
    end = forms.DateField(label="bis (Rückkehr)", widget=date_input(),
                          help_text="Morgen nach der letzten Nacht; diese Nacht zählt nicht mehr.")
    location = forms.TypedChoiceField(label="Ort", coerce=int, widget=forms.RadioSelect)

    def __init__(self, *args, view, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["location"].choices = [(str(loc.id), f"{location_label(loc)} {loc.name}") for loc in view.locations]


def _manager(request, tenant_id) -> PlanningManager:
    try:
        return PlanningManager(AccessManager.get_context(request.user, tenant_id=tenant_id))
    except NotFound:
        raise Http404


def _keep_next(request, response):
    """Rücksprung (`?next=`) beim Weiterleiten auf den aktuellen Monat bzw. das aktuelle Schuljahr behalten."""
    weiter = safe_next(request, "")
    if weiter:
        response["Location"] += "?" + urlencode({"next": weiter})
    return response


@login_required
def current_month(request, insured_person_id):
    _manager(request, insured_person_id)
    today = clock.today()
    return _keep_next(request, redirect("he:planung", insured_person_id, today.year, today.month))


@login_required
def month_plan(request, insured_person_id, year, month):
    if not 1 <= month <= 12:
        raise Http404
    manager = _manager(request, insured_person_id)
    try:
        view = manager.show_month_plan(year, month)
    except RuleViolation as e:
        messages.error(request, str(e))
        return redirect("he:aktuell")
    if request.method == "POST" and view.editable and ("adopt" in request.POST or "confirm_away" in request.POST):
        return _update_from_recorded(request, manager, view)
    posted = request.method == "POST" and view.editable
    range_form = LocationRangeForm(request.POST if posted and "range" in request.POST else None, view=view,
                                   prefix="range")
    if range_form.is_bound:
        if range_form.is_valid():
            d = range_form.cleaned_data
            try:
                changes = manager.plan_location(d["start"], d["end"], d["location"])
            except RuleViolation as e:  # auch InvalidInput
                range_form.add_error(None, str(e))
            else:
                messages.success(request, f"Ort gespeichert: {changes} Nächte geändert." if changes
                                 else "Ort: keine Änderung.")
                return redirect(request.get_full_path())
        posted = False
    form = PlanMonthForm(request.POST if posted else None, view=view)
    if form.is_bound and form.is_valid():
        try:
            changes = manager.plan_month(year, month, form.to_input(), form.to_remarks(), form.to_locations())
        except InvalidInput as e:
            form.add_error(None, str(e))
        except RuleViolation as e:
            messages.error(request, str(e))
        else:
            messages.success(request, f"Planung {view.label}: {changes} Nächte geändert." if changes
                             else f"Planung {view.label}: keine Änderung.")
            return redirect(request.get_full_path())
    return render(request, "planung/monat.html", {
        "beneficiary": view.tenant, "ansicht": view, "form": form, "weiter": safe_next(request, ""),
        "zeitraum": range_form,
        "assistenz": sorted(view.assistants.values(), key=lambda a: a.abbreviation),
    })


def _update_from_recorded(request, manager, view):
    """PLA-06/09: erfasste Nachtwachen in die Planung übernehmen bzw. eine Nachtwache ausser Haus bestätigen."""
    try:
        if "adopt" in request.POST:
            count = manager.adopt_recorded_nights(view.year, view.month)
            messages.success(request, f"Planung {view.label}: {count} erfasste Nachtwachen übernommen.")
        else:
            try:
                day = view.nights[int(request.POST["confirm_away"]) - 1].day
            except (ValueError, IndexError):
                raise Http404
            manager.confirm_away_night(day)
            messages.success(request, f"Nachtwache in der Nacht vom {day:%d.%m.%Y} ausser Haus bestätigt.")
    except (InvalidInput, RuleViolation) as e:
        messages.error(request, str(e))
    return redirect(safe_next(request, request.get_full_path()))


@login_required
def current_quarter(request, insured_person_id):
    _manager(request, insured_person_id)
    year, quarter = get_current_quarter(clock.today())
    return _keep_next(request, redirect("he:planung_quartal", insured_person_id, year, quarter))


@login_required
def quarter_plan(request, insured_person_id, year, quarter):
    """PLA-14: Quartal als Kalender – Ort bzw. Betreuung pro Nacht mit Pinsel, von–bis und Musterwoche."""
    if not 1 <= quarter <= 4:
        raise Http404
    manager = _manager(request, insured_person_id)
    try:
        view = manager.show_quarter_plan(year, quarter)
    except RuleViolation as e:
        messages.error(request, str(e))
        return redirect("he:aktuell")
    form = PlanQuarterForm(request.POST if request.method == "POST" and view.editable else None, view=view)
    if form.is_bound and form.is_valid():
        try:
            changes = manager.plan_quarter(year, quarter, form.to_input(), form.to_locations())
        except InvalidInput as e:
            form.add_error(None, str(e))
        except RuleViolation as e:
            messages.error(request, str(e))
        else:
            messages.success(request, f"Planung {view.label}: {changes} Nächte geändert." if changes
                             else f"Planung {view.label}: keine Änderung.")
            return redirect(request.get_full_path())
    return render(request, "planung/quartal.html", {
        "beneficiary": view.tenant, "ansicht": view, "form": form, "weiter": safe_next(request, ""),
        "orte": [(loc, location_label(loc), ortfarbe(loc)) for loc in view.locations],
        "daten": {
            "farben": {str(loc.id): ortfarbe(loc) for loc in view.locations},
            "orte": {str(loc.id): location_label(loc) for loc in view.locations},
            "personen": {**{str(n.employment_id): n.planned_abbreviation or "?" for n in view.nights
                            if n.employment_id is not None},
                         **{str(e): a.abbreviation or a.first_name for e, a in view.assistants.items()}},
            "heim": next((str(loc.id) for loc in view.locations if loc.default), ""),
        },
    })


@login_required
def current_year(request, insured_person_id):
    """PLA-06: Jahresübersicht des laufenden Schuljahres."""
    _manager(request, insured_person_id)
    return _keep_next(request, redirect("he:planung_jahr", insured_person_id, PlanningManager.get_current_school_year()))


@login_required
def year_overview(request, insured_person_id, start_year):
    """PLA-06/07: Jahresübersicht eines Schuljahres (Juli bis Juni) mit Summen; lesend."""
    manager = _manager(request, insured_person_id)
    if manager.can_plan:  # PLA-05: Ferienkalender laden, wenn der letzte Abruf 24 Stunden zurückliegt
        manager.refresh_holidays(if_due=True)
    try:
        view = manager.show_year(start_year)
    except RuleViolation as e:
        messages.error(request, str(e))
        return redirect("he:aktuell")
    return render(request, "planung/jahr.html", {
        "beneficiary": view.tenant, "ansicht": view, "weiter": safe_next(request, ""),
        "aktueller_monat": (view.today.year, view.today.month),
    })


@login_required
def year_pdf(request, insured_person_id, start_year):
    """PLA-11: Jahresübersicht als PDF (A4 quer); dieselben Rechte wie die Jahresübersicht."""
    manager = _manager(request, insured_person_id)
    try:
        pdf = manager.create_year_document(start_year)
    except RuleViolation as e:
        messages.error(request, str(e))
        return redirect("he:aktuell")
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="jahresuebersicht-{start_year}-{start_year + 1}.pdf"'
    return response
