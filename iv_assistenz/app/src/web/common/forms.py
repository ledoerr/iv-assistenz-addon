"""Formulare, die mehrere Clients brauchen: Einsatz (Assistenzperson und Verwaltung) und Aufenthalt
(Angehörige und Verwaltung). Sie prüfen nur das Format; Fachfehler kommen als Ausnahme vom Manager (NFA-07).

Die Feldnamen (`date`, `hours`, …) entsprechen den Modellfeldern (Etappe 7, E3).
"""

from decimal import Decimal, InvalidOperation

from django import forms
from django.core.exceptions import ValidationError
from django.utils.html import format_html

from managers.helplessness_allowance import PatternInput, StayInput
from managers.shift import ShiftInput
from utilities import clock, durations
from utilities.errors import RuleViolation


#: MAN-13: Beziehung einer angehörigen Person (gespeicherte Werte wie `Assignment.RELATIONSHIPS`)
RELATIONSHIPS = [("parent", "Elternteil"), ("guardian", "Vormund/Beistand"), ("self", "Betreute Person selbst")]

def date_input():
    return forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


def apply_errors(form, error: RuleViolation, field_names: dict | None = None) -> None:
    """Fachfehler des Managers an die Formularfelder hängen; unbekannte Felder ans ganze Formular.

    `field_names` übersetzt die Feldnamen des Managers in Formularfelder (ohne: gleiche Namen).
    """
    errors = getattr(error, "errors", None) or {None: [str(error)]}
    for name, messages in errors.items():
        field = field_names.get(name) if field_names is not None else name
        for message in messages if isinstance(messages, list) else [messages]:
            form.add_error(field if field in form.fields else None, message)


class HoursWidget(forms.Widget):
    """ERF-15: zwei Textfelder «h» und «min» (`<name>_0`, `<name>_1`).

    Ein einzelner Wert unter `<name>` (ohne JavaScript gebaute Anfragen, alte Lesezeichen) gilt als Stunden.
    """

    def value_from_datadict(self, data, files, name):
        if f"{name}_0" in data or f"{name}_1" in data:
            return [data.get(f"{name}_0", ""), data.get(f"{name}_1", "")]
        return [data.get(name, ""), ""]

    def value_omitted_from_data(self, data, files, name):
        return not any(key in data for key in (name, f"{name}_0", f"{name}_1"))

    @staticmethod
    def decompress(value) -> list[str]:
        if isinstance(value, (list, tuple)):
            return [str(v) for v in value]
        try:
            hours = Decimal(str(value)) if value not in (None, "") else Decimal("0")
        except InvalidOperation:
            return [str(value), ""]
        if not hours:
            return ["", ""]
        h, m = durations.split_hours(hours)
        return [str(h), str(m)]

    def render(self, name, value, attrs=None, renderer=None):
        h, m = self.decompress(value)
        base = (attrs or {}).get("id") or f"id_{name}"
        return format_html(
            '<div class="dauer"><input type="text" class="dauer-h" name="{0}_0" id="{1}_0" value="{2}" '
            'inputmode="decimal" autocomplete="off" placeholder="0" aria-label="Stunden"><span>h</span>'
            '<input type="text" class="dauer-m" name="{0}_1" id="{1}_1" value="{3}" inputmode="numeric" '
            'autocomplete="off" placeholder="0" aria-label="Minuten"><span>min</span></div>',
            name, base, h, m)

    def id_for_label(self, id_):
        return f"{id_}_0" if id_ else id_


class HoursField(forms.Field):
    """ERF-15: Stunden (auch mit Kommastellen, 1,75 = 1 h 45 min) plus Minuten 0–59 → Dezimalstunden auf 0,01 h."""

    widget = HoursWidget
    default_error_messages = {
        "invalid": "Stunden als Zahl (z. B. 1 oder 1,75), Minuten als ganze Zahl von 0 bis 59.",
    }

    def to_python(self, value):
        h, m = (list(value) + ["", ""])[:2] if isinstance(value, (list, tuple)) else [value, ""]
        h = str(h or "").strip().replace(",", ".")
        m = str(m or "").strip()
        if not h and not m:
            return None
        try:
            hours = Decimal(h) if h else Decimal("0")
            minutes = int(m) if m else 0
        except (InvalidOperation, ValueError):
            raise ValidationError(self.error_messages["invalid"], code="invalid")
        if not hours.is_finite() or hours < 0 or not 0 <= minutes <= 59:
            raise ValidationError(self.error_messages["invalid"], code="invalid")
        return durations.calculate_hours(hours, minutes)  # Höchstwert 24 h prüft die RulesEngine (ERF-09)


class ShiftForm(forms.Form):
    """ERF-02: Nachtwache gilt für die Nacht vom erfassten Datum auf den Folgetag.

    Beim Neuerfassen können die Stunden am Morgen nach der Nacht gleich mit erfasst werden; der Manager
    speichert sie als eigenen Einsatz am Folgetag (ERF-13).
    """

    FIELD_NAMES = {"date": "date", "hours": "hours", "night_shift": "night_shift", "morning_hours": "morning_hours"}

    date = forms.DateField(label="Datum", widget=date_input())
    hours = HoursField(label="Assistenzstunden", required=False, initial=Decimal("0"))
    night_shift = forms.BooleanField(label="Nachtwache (Nacht auf den Folgetag)", required=False, initial=False)
    remark = forms.CharField(label="Bemerkung", max_length=200, required=False,
                                widget=forms.TextInput(attrs={"placeholder": "optional"}))
    morning_hours = HoursField(
        label="Stunden am Morgen danach", required=False,
        help_text="Nur nach einer Nachtwache: wird als Einsatz am Folgetag gespeichert.")

    def __init__(self, *args, employment, shift=None, **kwargs):
        """`employment`: Anstellung (Nachtwache erlaubt?); `shift`: bestehender Einsatz zum Ändern."""
        if shift is not None:
            kwargs.setdefault("initial", {"date": shift.date, "hours": shift.hours, "night_shift": shift.night_shift,
                                          "remark": shift.remark})
        super().__init__(*args, **kwargs)
        if shift is None and not self.initial.get("date"):
            self.initial["date"] = clock.today()
        if shift is not None or not employment.night_shifts:
            del self.fields["morning_hours"]
        if not employment.night_shifts and not (shift is not None and shift.night_shift):
            del self.fields["night_shift"]  # ERF-14: Nachtwache nur anbieten, wenn hinterlegt

    def clean_hours(self):
        return self.cleaned_data.get("hours") or 0

    def to_input(self) -> ShiftInput:
        d = self.cleaned_data
        return ShiftInput(date=d["date"], hours=d.get("hours") or Decimal("0"), night_shift=bool(d.get("night_shift")),
                          remark=d.get("remark", ""), morning_hours=d.get("morning_hours"))

    def apply_errors(self, error: RuleViolation) -> None:
        apply_errors(self, error, self.FIELD_NAMES)


class StayForm(forms.Form):
    """HE-04: Zeitraum ausserhalb des Standardorts; Überschneidungen prüft der Manager beim Speichern."""

    FIELD_NAMES = {"location_id": "location", "start": "start", "end": "end", "remark": "remark",
                   "parents_presence_confirmed": "parents_presence_confirmed"}

    location = forms.TypedChoiceField(label="Wo war die Nacht?", coerce=int)
    start = forms.DateField(label="von (erste Nacht)", widget=date_input())
    end = forms.DateField(label="bis (Rückkehr)", widget=date_input(),
                          help_text="Datum des Morgens nach der letzten Nacht; diese Nacht zählt nicht mehr.")
    remark = forms.CharField(max_length=200, required=False,
                                widget=forms.TextInput(attrs={"placeholder": "optional"}))
    parents_presence_confirmed = forms.BooleanField(
        label="Spital: Anwesenheit der Eltern notwendig, Bestätigung des Spitals liegt vor", required=False,
        help_text="Ohne Bestätigung werden Spitalnächte nicht vergütet.")

    def __init__(self, *args, locations, stay=None, **kwargs):
        """`locations`: wählbare Orte des Managers; `stay`: bestehender Aufenthalt zum Ändern."""
        if stay is not None:
            kwargs.setdefault("initial", {"location": stay.location_id, "start": stay.start, "end": stay.end,
                                          "remark": stay.remark,
                                          "parents_presence_confirmed": stay.parents_presence_confirmed})
        super().__init__(*args, **kwargs)
        self.fields["location"].choices = [(o.id, o.name) for o in locations]

    def to_input(self) -> StayInput:
        d = self.cleaned_data
        return StayInput(d["location"], d["start"], d["end"], d["remark"], d["parents_presence_confirmed"])

    def apply_errors(self, error: RuleViolation) -> None:
        apply_errors(self, error, self.FIELD_NAMES)


class PatternForm(forms.Form):
    """HE-13: Ort nach Muster, z. B. während der Schulwochen die Nächte Mittwoch und Donnerstag im Internat."""

    FIELD_NAMES = {"location_id": "location", "start": "start", "end": "end", "weekdays": "weekdays"}
    WEEKDAYS = [(0, "Mo → Di"), (1, "Di → Mi"), (2, "Mi → Do"), (3, "Do → Fr"), (4, "Fr → Sa"), (5, "Sa → So"),
                (6, "So → Mo")]
    MODES = [("free", "Nur Nächte «zu Hause» füllen; andere Orte bleiben"),
             ("overwrite", "Auch Nächte an anderen Orten überschreiben")]

    location = forms.TypedChoiceField(label="Ort", coerce=int)
    weekdays = forms.TypedMultipleChoiceField(label="Nächte der Woche", choices=WEEKDAYS, coerce=int,
                                              widget=forms.CheckboxSelectMultiple)
    start = forms.DateField(label="von (erste Nacht)", widget=date_input())
    end = forms.DateField(label="bis (Morgen nach der letzten Nacht)", widget=date_input())
    skip_holidays = forms.BooleanField(label="Schulferien auslassen", required=False, initial=True,
                                       help_text="Eine Nacht entfällt, wenn der Morgen danach in den Schulferien liegt.")
    mode = forms.ChoiceField(label="Bestehende Einträge", choices=MODES, initial="free", widget=forms.RadioSelect)

    def __init__(self, *args, locations, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["location"].choices = [(o.id, o.name) for o in locations]

    def to_input(self) -> PatternInput:
        d = self.cleaned_data
        return PatternInput(d["start"], d["end"], frozenset(d["weekdays"]), d["location"], d["skip_holidays"],
                            d["mode"] == "overwrite")

    def apply_errors(self, error: RuleViolation) -> None:
        apply_errors(self, error, self.FIELD_NAMES)


class MonthNightsForm(forms.Form):
    """HE-10: Ort pro Nacht eines Monats; ein Feld `night_<tag>` pro Nacht."""

    def __init__(self, *args, nights, locations, disabled=False, **kwargs):
        """`nights`: Nächte der Ansicht (`MonthNight`), `locations`: wählbare Orte, Standardort zuerst."""
        super().__init__(*args, **kwargs)
        choices = [(o.id, o.name) for o in locations]
        self.days = {}
        for n in nights:
            name = f"night_{n.day.day}"
            self.fields[name] = forms.TypedChoiceField(label=f"{n.day:%d.%m.}", choices=choices, coerce=int,
                                                       initial=n.location_id, disabled=disabled)
            self.days[name] = n

    def rows(self):
        """(Nacht, Feld) für die Vorlage."""
        return [(n, self[name]) for name, n in self.days.items()]

    def to_input(self) -> dict:
        return {n.day: self.cleaned_data[name] for name, n in self.days.items()}

