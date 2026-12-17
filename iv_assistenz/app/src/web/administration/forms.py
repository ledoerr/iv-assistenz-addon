"""MAN-16: Formulare der Verwaltung (reine `forms.Form`, NFA-07).

Die Formulare prüfen nur das Format; Datenregeln (Eindeutigkeit, Pflichtangaben je nach Zusammenhang) und
Rechte prüfen Manager und ResourceAccess beim Speichern. Beschriftungen, Hilfetexte und Auswahllisten stehen
hier; die gespeicherten Auswahlwerte entsprechen denen der Datenschicht (Test in `tests/test_web_clients.py`).

`KINDS` beschreibt die Darstellung jeder Datenart der generischen Bearbeiten-Seite: Titel, Formular, Gruppen,
Ebene (Mandant oder Anstellung) und Rücksprung. Lesen, Speichern und den Mandantenfilter übernimmt der
TenantManager über `MasterDataAccess.RECORD_KINDS`. Die Feldnamen sind die der Datenschicht.
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django import forms

from managers.helplessness_allowance import ReceiptInput, SubmissionInput
from managers.tenant import AssignmentInput, AssistantInput, RelativeInput
from utilities import clock
from utilities.periods import get_last_completed_quarter
from web.common.forms import RELATIONSHIPS, date_input

BLANK = [("", "---------")]

# Auswahllisten (gespeicherte Werte wie in der Datenschicht)
QUALIFICATIONS = [("standard", "Standardqualifikation"), ("special", "Besondere Qualifikation")]
PENSION_METHODS = [("invoice", "Gemäss Rechnung der Vorsorgeeinrichtung (BER-14)"),
                   ("gross", "Prozent vom ganzen Bruttolohn (bisherige ODS)")]
LOCATION_CATEGORIES = [
    ("home", "zu Hause in der Familie oder in einer Pflegefamilie"),
    ("hospital", "in einem Spital"),
    ("no_allowance", "keine Entschädigung (Heim, Sonderschule, interne Eingliederung, nicht von den Eltern bezahlt)"),
    ("care_home", "im Heim (wenn die Eltern die Kosten des Aufenthalts tragen)"),
    ("institution", "in einer Institution zur Durchführung von Eingliederungsmassnahmen der IV (Art. 42 Abs. 5 IVG)"),
]
HA_DEGREES = [("mild", "Leicht"), ("moderate", "Mittel"), ("severe", "Schwer")]
INTENSIVE_CARE = [("none", "Ohne"), ("4", "+4 Stunden"), ("6", "+6 Stunden"), ("8", "+8 Stunden")]
QUARTERS = [(1, "Q1 (Januar–März)"), (2, "Q2 (April–Juni)"), (3, "Q3 (Juli–September)"),
            (4, "Q4 (Oktober–Dezember)")]

ADMINISTRATION_HELP = ("Darf diesen Mandanten vollständig verwalten (Stammdaten, Freigaben, Abrechnungen). "
                       "Ohne: nur Aufenthalte erfassen.")


# --- Feldbausteine ------------------------------------------------------------------------------------

def _time(label, required=True, **kwargs):
    """PLA-17: Uhrzeit (Nachtwache von/bis)."""
    return forms.TimeField(label=label, required=required, widget=forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
                           **kwargs)


def _text(label, max_length, required=True, **kwargs):
    return forms.CharField(label=label, max_length=max_length, required=required, **kwargs)


#: SEC-11
PLACEHOLDER_HINT = ("Noch nicht bekannt? Platzhalter mit der Endung .invalid eintragen, z. B. "
                    "vorname.name@assistenz.invalid; die App verschickt nichts dorthin.")


def _email(help_text: str = ""):
    return forms.EmailField(label="E-Mail (für Login-Link)", max_length=254, help_text=help_text)


def _date(label="Gültig ab", required=True, **kwargs):
    return forms.DateField(label=label, required=required, widget=date_input(), **kwargs)


def _rate(label, initial=None, **kwargs):
    """Satz als Bruchteil (z. B. 0.106 = 10.6 %)."""
    return forms.DecimalField(label=label, max_digits=7, decimal_places=5, initial=initial, **kwargs)


def _amount(label, initial=None, max_digits=10, **kwargs):
    return forms.DecimalField(label=label, max_digits=max_digits, decimal_places=2, initial=initial, **kwargs)


def _share(label, initial):
    """AN-Anteil in Prozent."""
    return forms.DecimalField(label=label, max_digits=5, decimal_places=2, initial=Decimal(initial))


def _choice(label, choices, initial=None, coerce=str, help_text="", required=True):
    blank = BLANK if initial is None else []
    return forms.TypedChoiceField(label=label, choices=blank + choices, coerce=coerce, empty_value="",
                                  initial=initial, help_text=help_text, required=required)


def _flag(label, initial=True, **kwargs):
    return forms.BooleanField(label=label, required=False, initial=initial, **kwargs)


def _active():
    return _flag("Aktiv")


def _year():
    """Vorauswahl beim Neuerfassen aus dem Modell (laufendes Jahr bzw. Jahr des letzten abgeschlossenen Quartals)."""
    return forms.IntegerField(label="Jahr", min_value=0)


def _last_quarter():
    return get_last_completed_quarter(clock.today())[1]


# --- Datenarten (MAN-16) ------------------------------------------------------------------------------

#: HE-14: frühestes wählbares Quartal für «HE-Erfassung ab» (bisherige Excel-Abrechnung ab 2014, HE-09)
FIRST_HA_RECORDING_YEAR = 2014


def _ha_recording_choices():
    """HE-14: Quartale von 2014 bis Ende nächstes Jahr, neueste zuerst; gespeichert wird der erste Tag."""
    last = clock.today().year + 1
    return [("", "keine Einschränkung")] + [
        (date(year, 3 * quarter - 2, 1).isoformat(), f"Q{quarter} {year}")
        for year in range(last, FIRST_HA_RECORDING_YEAR - 1, -1) for quarter in (4, 3, 2, 1)]


class TenantForm(forms.Form):
    first_name = _text("Vorname", 100)
    name = _text("Name", 100)
    legal_representative = _text("Gesetzlicher Vertreter", 200, required=False)
    iban = _text("IBAN Auszahlung", 34, required=False)
    decision_number = _text("Verfügungsnummer HE", 50, required=False)
    helplessness_allowance_from = _date("HE ab", required=False, help_text="Erste Nacht mit Anspruch; davor wird nichts abgerechnet.")
    helplessness_allowance_until = _date("HE bis", required=False,
                   help_text="Morgen nach der letzten Nacht mit Anspruch (leer = unbefristet).")
    helplessness_allowance_recording_from = forms.TypedChoiceField(
        label="HE-Erfassung ab", choices=_ha_recording_choices, coerce=date.fromisoformat, empty_value=None,
        required=False,
        help_text="Erstes Quartal, das in der App erfasst und eingereicht wird (HE-14). Frühere Quartale sind "
                  "gesperrt und werden nicht angeboten; «HE ab» bleibt für die Berechnung massgebend.")
    abbreviation = _text("Kürzel", 2, required=False,
                         help_text="Zwei Buchstaben für Planung und Übersicht, eindeutig unter den Mandanten einer Verwaltung; leer = Vorschlag der App.")
    recording_from = _date("Erfassung ab", required=False,
                           help_text="Einsätze vor diesem Datum können nicht in der App erfasst werden, z. B. beim Start "
                                     "mit der App. Leer = keine Einschränkung.")
    active = _active()
    night_shift_start = _time("Nachtwache von", required=False,
                              help_text="Beginn der Nachtwache in den Kalender-Abos; leer = 22:00.")
    night_shift_end = _time("Nachtwache bis", required=False, help_text="Ende am Folgemorgen; leer = 06:00.")
    home_address = _text("Adresse zu Hause", 200, required=False,
                         help_text="Erscheint als Ort der Nachtwachen zu Hause in den Kalender-Abos.")
    calendar_privacy = _choice("Orte in Kalender-Abos", [("full", "voll (Name und Adresse)"),
                                                         ("neutral", "neutral (Spital und Institution als «auswärts»)")],
                               required=False,  # leer = voll, wie im Modell (blank)
                               help_text="Die Abos liegen bei Google, Apple oder Microsoft; «neutral» zeigt Orte mit "
                                         "Gesundheitsbezug nicht; leer = voll.")


class EmployerForm(forms.Form):
    first_name = _text("Vorname", 100)
    name = _text("Name", 100)
    street = _text("Strasse", 200)
    postcode_city = _text("PLZ, Ort", 200)
    place_of_issue = _text("Ausstellungsort", 100, help_text="Ort im Kopf der Dokumente, z. B. Rickenbach Sulz")
    compensation_office = _text("Ausgleichskasse", 200, required=False)
    compensation_office_number = _text("Abrechnungsnummer", 50, required=False)
    insurer = _text("Unfall- und Taggeldversicherer", 200, required=False)
    insurer_number = _text("Policennummer", 50, required=False)
    pension_fund = _text("Vorsorgeeinrichtung", 200, required=False)
    pension_fund_number = _text("Vertragsnummer", 50, required=False)
    contact_person = _text("Ansprechperson", 200, required=False, help_text="Vorname und Name")
    phone = _text("Telefon", 30, required=False)


class ContributionRatesForm(forms.Form):
    valid_from = _date()
    oasi_di_eo = _rate("AHV/IV/EO total", Decimal("0.106"), help_text="Gesetzlich, AN + AG, z. B. 0.106 = 10.6 %")
    ui = _rate("ALV total", Decimal("0.022"), help_text="Gesetzlich, AN + AG, z. B. 0.022 = 2.2 %")
    administrative_costs = _rate("Verwaltungskosten", Decimal("0.05"),
                              help_text="In % der gesamten AHV/IV/EO-Beiträge, gemäss Ausgleichskasse")
    family_allowance = _rate("Familienzulage (FAK)", Decimal("0.0112"), help_text="Gemäss Ausgleichskasse")
    oa = _rate("BU", Decimal("0.00867"), help_text="Berufsunfall gemäss Police")
    noa = _rate("NBU", Decimal("0.02138"), help_text="Nichtberufsunfall gemäss Police")
    daily_allowance = _rate("KTV total", Decimal("0"), help_text="Krankentaggeld gemäss Police, AN + AG")
    daily_allowance_base_share = _rate("KTV Basis-Anteil", Decimal("0.5"),
                             help_text="Anteil des Bruttolohns, auf dem KTV gerechnet wird (bisher 0.5)")
    occupational_pension_method = _choice("BV-Methode", PENSION_METHODS, initial="invoice")
    occupational_pension = _rate("BV total (nur Methode Brutto)", Decimal("0.112"), help_text="AN + AG, z. B. 0.112 = 11.2 %")


class LocationForm(forms.Form):
    name = _text("Name", 100)
    category = _choice("Kategorie im IV-Formular", LOCATION_CATEGORIES, initial="no_allowance",
                       help_text="Bestimmt die Spalte im Kontrollblatt (1a, 1b, –, 1c, 1/4d) und die Vergütung. Spital nur mit Bestätigung vergütet.")
    abbreviation = _text("Kürzel", 2, required=False,
                         help_text="Zwei Buchstaben für Planung und Übersicht, eindeutig unter den Orten des Mandanten; leer = Vorschlag der App.")
    address = _text("Adresse", 200, required=False,
                    help_text="Erscheint in den Kalender-Abos (PLA-17); die Adresse «zu Hause» steht beim Mandanten.")
    active = _active()


class HelplessnessAllowanceRateForm(forms.Form):
    valid_from = _date()
    degree = _choice("Grad der HE", HA_DEGREES)
    intensive_care = _choice("Intensivpflege", INTENSIVE_CARE, initial="none")
    ha_per_night = _amount("HE pro Nacht", help_text="Tagesansatz Hilflosenentschädigung gemäss Verfügung")
    ics_per_night = _amount("IPZ pro Nacht", Decimal("0"), help_text="Tagesansatz Intensivpflegezuschlag")
    institution_per_night = _amount("Institution pro Nacht (1/4d)", required=False,
                                    help_text="Nur falls verfügt: Sonderfall nach Art. 42 Abs. 5 IVG")


class EmploymentForm(forms.Form):
    night_shifts = _flag("Leistet Nachtwachen", initial=False,
                       help_text="Nur wenn gesetzt, kann die Person für diesen Mandanten Nachtwachen erfassen (ERF-14).")
    abbreviation = _text("Kürzel", 2, required=False,
                         help_text="Zwei Buchstaben für die Assistenzperson in Planung und Übersicht, eindeutig beim Mandanten; leer = Vorschlag der App.")
    active = _active()
    night_shift_start = _time("Nachtwache von", required=False, help_text="Nur falls abweichend vom Mandanten.")
    night_shift_end = _time("Nachtwache bis", required=False, help_text="Nur falls abweichend vom Mandanten.")


def _assistant_fields():
    return {"first_name": _text("Vorname", 100), "name": _text("Name", 100), "email": _email(),
            "street": _text("Strasse", 200), "postcode_city": _text("PLZ, Ort", 200),
            "ahv_number": _text("AHV-Nummer", 16),
            "date_of_birth": _date("Geburtsdatum", required=False, help_text="Für den Lohnausweis (Feld C)"),
            "iban": _text("IBAN", 34),
            "canton": _text("Kanton", 50, initial="Zürich"),
            "settlement_procedure": _text("Abrechnungsverfahren", 50, initial="Ordentliches")}


AssistantForm = type("AssistantForm", (forms.Form,), {**_assistant_fields(), "active": _active()})


class WageRateForm(forms.Form):
    valid_from = _date()
    hourly_wage = _amount("Stundenlohn", Decimal("30.00"))
    night_rate = _amount("Nachtpauschale Lohn", Decimal("125.00"))
    holiday_pay = _rate("Ferienzuschlag", Decimal("0.1064"), help_text="z. B. 0.1064 für 10.64 %")
    qualification = _choice("Qualifikation", QUALIFICATIONS, initial="standard")


class CostSplitForm(forms.Form):
    valid_from = _date()
    noa_insured = _flag("NBU rechnen", help_text="Aus, z. B. bei weniger als 8 Stunden pro Woche")
    occupational_pension_insured = _flag("BV rechnen", help_text="Aus, z. B. wenn der Jahreslohn unter der Eintrittsschwelle liegt")
    daily_allowance_insured = _flag("KTV rechnen", help_text="Aus, wenn die Person nicht in der Krankentaggeldversicherung ist")
    employee_oasi_di_eo = _share("AN-Anteil AHV/IV/EO %", "50")
    employee_ui = _share("AN-Anteil ALV %", "50")
    employee_administrative_costs = _share("AN-Anteil Verwaltungskosten %", "0")
    employee_family_allowance = _share("AN-Anteil Familienzulage %", "0")
    employee_daily_allowance = _share("AN-Anteil KTV %", "50")
    employee_oa = _share("AN-Anteil BU %", "0")
    employee_noa = _share("AN-Anteil NBU %", "100")
    employee_occupational_pension = _share("AN-Anteil BV %", "50")


class PensionContributionForm(forms.Form):
    year = _year()
    quarter = _choice("Quartal", QUARTERS, initial=_last_quarter, coerce=int)
    amount = _amount("Betrag", help_text="Beitrag AN + AG laut Rechnung bzw. Kontoauszug")
    remark = _text("Bemerkung", 200, required=False)


class AdvancePaymentForm(forms.Form):
    year = _year()
    annual_wage = _amount("Jahreslohn")


@dataclass
class Kind:
    title: str
    form: type
    level: str  # "insured_person" oder "employment"
    back_to: str  # Bereich nach dem Speichern: "einstellungen", "he", "employment"
    deletable: bool = False
    groups: list = field(default_factory=list)  # [(Titel, [Felder])]; leer = alle Felder ohne Titel
    note: str = ""

    @property
    def fields(self) -> list[str]:
        return list(self.form.base_fields)

    def build_form(self, allowed: list[str], *args, **kwargs):
        """Formular nur mit den erlaubten Feldern (`TenantManager.list_allowed_fields`)."""
        form = self.form(*args, **kwargs)
        for name in list(form.fields):
            if name not in allowed:
                del form.fields[name]
        return form

    def grouped(self, form):
        groups = self.groups or [("", self.fields)]
        return [(title, [form[f] for f in names if f in form.fields]) for title, names in groups]


KINDS = {
    # --- Mandant: Einstellungen ------------------------------------------------
    "insured_person": Kind(
        "Betreute Person", TenantForm, level="insured_person", back_to="einstellungen",
        groups=[("", ["first_name", "name", "abbreviation", "active"]),
                ("Erfassung der Einsätze (ERF-17)", ["recording_from"]),
                ("Kalender-Abos (PLA-17)", ["night_shift_start", "night_shift_end", "home_address",
                                            "calendar_privacy"]),
                ("Hilflosenentschädigung (HE-01)", ["legal_representative", "iban", "decision_number",
                                                    "helplessness_allowance_from", "helplessness_allowance_until",
                                                    "helplessness_allowance_recording_from"])]),
    "employer": Kind(
        "Arbeitgeber", EmployerForm, level="insured_person", back_to="einstellungen",
        groups=[("", ["first_name", "name", "street", "postcode_city", "place_of_issue"]),
                ("Ausgleichskasse (AHV/IV/EO, ALV, FAK)", ["compensation_office", "compensation_office_number"]),
                ("Unfall- und Taggeldversicherung (BU, NBU, KTV)", ["insurer", "insurer_number"]),
                ("Berufliche Vorsorge (BV)", ["pension_fund", "pension_fund_number"]),
                ("Kontakt für Rückfragen zum Lohnausweis", ["contact_person", "phone"])],
        note="Die Versicherer erscheinen in der Jahresdeklaration, Ansprechperson und Telefon im XML für "
             "eLohnausweis SSK (Auswertungen)."),
    "contribution_rates": Kind(
        "Beitragssätze", ContributionRatesForm, level="insured_person", back_to="einstellungen", deletable=True,
        groups=[("", ["valid_from"]),
                ("Ausgleichskasse", ["oasi_di_eo", "ui", "administrative_costs", "family_allowance"]),
                ("Unfall- und Taggeldversicherung", ["oa", "noa", "daily_allowance", "daily_allowance_base_share"]),
                ("Berufliche Vorsorge", ["occupational_pension_method", "occupational_pension"])],
        note="Gesamtsätze (Arbeitnehmer + Arbeitgeber) als Bruchteil, z. B. 0.106 = 10.6 %. Die Aufteilung "
             "steht bei jeder Anstellung unter «Versicherung und Kostenaufteilung»."),
    # --- Mandant: HE -------------------------------------------------------------
    "location": Kind("Aufenthaltsort", LocationForm, level="insured_person", back_to="he", deletable=True),
    "helplessness_allowance_rate": Kind("HE-Ansatz", HelplessnessAllowanceRateForm, level="insured_person", back_to="he", deletable=True),
    # --- Anstellung --------------------------------------------------------------
    "employment": Kind("Anstellung", EmploymentForm, level="employment", back_to="employment"),
    "assistant": Kind(
        "Personendaten", AssistantForm, level="employment", back_to="employment",
        note="Die Personendaten gelten für alle Anstellungen der Person. Für diesen Mandanten allein "
             "beenden: Anstellung auf inaktiv setzen."),
    "wage_rate": Kind("Vertragsansatz", WageRateForm, level="employment", back_to="employment", deletable=True),
    "cost_split": Kind(
        "Versicherung und Kostenaufteilung", CostSplitForm, level="employment", back_to="employment", deletable=True,
        groups=[("", ["valid_from", "noa_insured", "occupational_pension_insured", "daily_allowance_insured"]),
                ("Anteil Arbeitnehmer in % (Rest trägt der Arbeitgeber)",
                 ["employee_oasi_di_eo", "employee_ui", "employee_administrative_costs", "employee_family_allowance", "employee_daily_allowance", "employee_oa",
                  "employee_noa", "employee_occupational_pension"])]),
    "occupational_pension": Kind("BV-Beitrag", PensionContributionForm, level="employment", back_to="employment", deletable=True),
    "provisional_annual_wage": Kind("Akonto-Grundlage", AdvancePaymentForm, level="employment", back_to="employment", deletable=True),
}


# --- Personen anlegen und zuordnen -------------------------------------------------------------------

class NewAssistantForm(forms.Form):
    """MAN-08/16: neue Assistenzperson mit Anstellung beim Mandanten (Doppelte meldet der Manager)."""

    locals().update({**_assistant_fields(), "email": _email(PLACEHOLDER_HINT)})
    night_shifts = forms.BooleanField(label="Leistet Nachtwachen", required=False,
                                    help_text="Nur dann kann die Person Nachtwachen erfassen (ERF-14).")

    def to_input(self) -> AssistantInput:
        d = self.cleaned_data
        return AssistantInput(d["first_name"], d["name"], d["email"], d["street"], d["postcode_city"], d["ahv_number"],
                              d["iban"], d["canton"], d["settlement_procedure"], d["night_shifts"], d["date_of_birth"])


class RelativeForm(forms.Form):
    first_name = _text("Vorname", 100)
    name = _text("Name", 100)
    email = _email(PLACEHOLDER_HINT)

    def __init__(self, *args, assignment=None, **kwargs):
        if assignment is not None:
            kwargs.setdefault("initial", {"first_name": assignment.first_name, "name": assignment.last_name,
                                          "email": assignment.email})
        super().__init__(*args, **kwargs)

    def display_name(self) -> str:
        return f"{self.cleaned_data['first_name']} {self.cleaned_data['name']}"

    def to_input(self) -> RelativeInput:
        return RelativeInput(self.cleaned_data["first_name"], self.cleaned_data["name"], self.cleaned_data["email"])


class AssignmentForm(forms.Form):
    relationship = forms.ChoiceField(choices=RELATIONSHIPS, initial="parent")
    administration = forms.BooleanField(required=False, label="Verwaltung", help_text=ADMINISTRATION_HELP)

    def __init__(self, *args, assignment=None, **kwargs):
        if assignment is not None:
            kwargs.setdefault("initial", {"relationship": assignment.relationship,
                                          "administration": assignment.administration})
        super().__init__(*args, **kwargs)

    def to_input(self) -> AssignmentInput:
        return AssignmentInput(self.cleaned_data["relationship"], self.cleaned_data["administration"])


class LinkPersonForm(forms.Form):
    """Bestehende Person (Assistenzperson oder Angehörige) mit dem Mandanten verknüpfen."""

    assistant = forms.TypedChoiceField(label="Person", coerce=int)

    def __init__(self, *args, options, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assistant"].choices = [(p.id, p.name) for p in options]
        self._names = {p.id: p.name for p in options}

    def display_name(self) -> str:
        return self._names.get(self.cleaned_data["assistant"], "")


class EmployForm(LinkPersonForm):
    night_shifts = forms.BooleanField(label="Leistet Nachtwachen", required=False)


class AssignForm(LinkPersonForm):
    relationship = forms.ChoiceField(choices=RELATIONSHIPS, initial="parent")
    administration = forms.BooleanField(required=False, label="Verwaltung", help_text=ADMINISTRATION_HELP)


# --- HE ---------------------------------------------------------------------------------------------

class SubmissionForm(forms.Form):
    """HE-12: Quartal einreichen (nur Verwaltung)."""

    submitted_on = forms.DateField(label="Eingereicht am", widget=date_input())
    amount_submitted = forms.DecimalField(label="Betrag eingereicht (CHF)", required=False, max_digits=10,
                                          decimal_places=2, min_value=0,
                                          help_text="Betrag gemäss IV-Formular; leer = Total der App.")

    def to_input(self) -> SubmissionInput:
        return SubmissionInput(self.cleaned_data["submitted_on"], self.cleaned_data["amount_submitted"])


class ReopenForm(forms.Form):
    """HE-12: Korrektur öffnen, mit Begründung."""

    reason = forms.CharField(label="Grund der Korrektur", max_length=300,
                             help_text="z. B. Rückweisung durch die IV, falscher Ort in einer Nacht")


class ReceiptForm(forms.Form):
    """HE-08: erhaltener Betrag einer Version."""

    amount_received = forms.DecimalField(label="Betrag erhalten (CHF)", required=False, max_digits=10,
                                         decimal_places=2, min_value=0)
    remark = forms.CharField(label="Bemerkung", max_length=300, required=False)

    def to_input(self) -> ReceiptInput:
        return ReceiptInput(self.cleaned_data["amount_received"], self.cleaned_data["remark"])
