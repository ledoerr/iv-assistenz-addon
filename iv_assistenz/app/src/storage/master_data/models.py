"""Stammdaten (STA-*, MAN-*): Mandant (betreute Person), Arbeitgeber, Personen, Anstellungen, Ansätze, Angehörige."""

from datetime import date, time
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from utilities import clock
from utilities.periods import get_last_completed_quarter


def abbreviation_field(help_text: str):
    """PLA-08: Kürzel aus zwei Grossbuchstaben; leer bis zum ersten Speichern über den Manager."""
    return models.CharField("Kürzel", max_length=2, blank=True, help_text=help_text)


def _amount_field(*args, **kw):
    return models.DecimalField(*args, max_digits=10, decimal_places=2, **kw)


def _rate_field(*args, **kw):
    return models.DecimalField(*args, max_digits=7, decimal_places=5, **kw)


class ValidFromQuerySet(models.QuerySet):
    def get_valid_on(self, reference_date: date):
        """Der am Stichtag gültige Eintrag (letzter mit valid_from <= Stichtag)."""
        return self.filter(valid_from__lte=reference_date).order_by("-valid_from").first()


class InsuredPerson(models.Model):
    """MAN-01: Mandant. Anker für Arbeitgeber, Anstellungen, Beitragssätze, HE und Angehörige (HE-01)."""

    first_name = models.CharField("vorname", max_length=100)
    name = models.CharField(max_length=100)
    legal_representative = models.CharField("Gesetzlicher Vertreter", max_length=200, blank=True)
    iban = models.CharField("IBAN Auszahlung", max_length=34, blank=True)
    decision_number = models.CharField("Verfügungsnummer HE", max_length=50, blank=True)
    helplessness_allowance_from = models.DateField("HE ab", null=True, blank=True,
                             help_text="Erste Nacht mit Anspruch; davor wird nichts abgerechnet.")
    helplessness_allowance_until = models.DateField("HE bis", null=True, blank=True,
                              help_text="Morgen nach der letzten Nacht mit Anspruch (leer = unbefristet).")
    helplessness_allowance_recording_from = models.DateField(
        "HE-Erfassung ab", null=True, blank=True,
        help_text="Erstes Quartal, das in der App erfasst und eingereicht wird (HE-14). Frühere Quartale sind "
                  "gesperrt und werden nicht angeboten; «HE ab» bleibt für die Berechnung massgebend.")
    abbreviation = abbreviation_field("Zwei Buchstaben für Planung und Übersicht, eindeutig unter den Mandanten einer Verwaltung; leer = Vorschlag der App.")
    recording_from = models.DateField(
        "Erfassung ab", null=True, blank=True,
        help_text="Einsätze vor diesem Datum können nicht in der App erfasst werden, z. B. beim Start "
                  "mit der App. Leer = keine Einschränkung.")
    active = models.BooleanField("aktiv", default=True)
    #: SEC-09: geheimer Schlüssel der QR-Anzeige (z. B. Home Assistant); leer = ausgeschaltet
    qr_display_key = models.CharField("Schlüssel QR-Anzeige", max_length=32, null=True, blank=True, unique=True)
    #: PLA-17: Kalender-Abos
    night_shift_start = models.TimeField("Nachtwache von", default=time(22, 0), blank=True,
                                         help_text="Beginn der Nachtwache in den Kalender-Abos; leer = 22:00.")
    night_shift_end = models.TimeField("Nachtwache bis", default=time(6, 0), blank=True,
                                       help_text="Ende am Folgemorgen; leer = 06:00.")
    home_address = models.CharField("Adresse zu Hause", max_length=200, blank=True,
                                    help_text="Erscheint als Ort der Nachtwachen zu Hause in den Kalender-Abos.")
    calendar_privacy = models.CharField(
        "Orte in Kalender-Abos", max_length=10, choices=[("full", "voll (Name und Adresse)"),
                                                         ("neutral", "neutral (Spital und Institution als «auswärts»)")],
        default="full", blank=True,
        help_text="Die Abos liegen bei Google, Apple oder Microsoft; «neutral» zeigt Orte mit Gesundheitsbezug nicht; "
                  "leer = voll.")

    class Meta:
        verbose_name = "Betreute Person (Mandant)"
        verbose_name_plural = "Betreute Personen (Mandanten)"
        ordering = ["name", "first_name"]

    def __str__(self):
        return f"{self.first_name} {self.name}"

    def clean(self):
        # PLA-17: leer gespeicherte Nachtwachen-Zeit = Vorgabe 22:00–06:00
        if self.night_shift_start is None:  # nicht «or»: 00:00 ist eine gültige Zeit
            self.night_shift_start = time(22, 0)
        if self.night_shift_end is None:
            self.night_shift_end = time(6, 0)
        self.calendar_privacy = self.calendar_privacy or "full"


class Employer(models.Model):
    """STA-01, MAN-02: Arbeitgeber eines Mandanten (betreute Person bzw. gesetzlicher Vertreter)."""

    insured_person = models.OneToOneField(InsuredPerson, on_delete=models.CASCADE, related_name="employer",
                                   verbose_name="Betreute Person")
    first_name = models.CharField("vorname", max_length=100)
    name = models.CharField(max_length=100)
    street = models.CharField("strasse", max_length=200)
    postcode_city = models.CharField("PLZ, Ort", max_length=200)
    place_of_issue = models.CharField("ausstellungsort", max_length=100, help_text="Ort im Kopf der Dokumente, z. B. Rickenbach Sulz")
    # AUS-04: Empfänger der Jahresdeklaration (F-09)
    compensation_office = models.CharField("Ausgleichskasse", max_length=200, blank=True)
    compensation_office_number = models.CharField("Abrechnungsnummer", max_length=50, blank=True)
    insurer = models.CharField("Unfall- und Taggeldversicherer", max_length=200, blank=True)
    insurer_number = models.CharField("Policennummer", max_length=50, blank=True)
    pension_fund = models.CharField("Vorsorgeeinrichtung", max_length=200, blank=True)
    pension_fund_number = models.CharField("Vertragsnummer", max_length=50, blank=True)
    # AUS-02: Kontakt für Rückfragen zum Lohnausweis (eLohnausweis SSK)
    contact_person = models.CharField("Ansprechperson", max_length=200, blank=True, help_text="Vorname und Name")
    phone = models.CharField("Telefon", max_length=30, blank=True)

    class Meta:
        verbose_name = verbose_name_plural = "Arbeitgeber"

    def __str__(self):
        return f"{self.first_name} {self.name}"


class Assistant(models.Model):
    """STA-02: Personendaten und Login. Arbeitet über Anstellungen für einen oder mehrere Mandanten (MAN-03)."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, verbose_name="benutzer", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="assistant", help_text="Login der Person (wird beim Speichern automatisch angelegt)",
    )
    first_name = models.CharField("vorname", max_length=100)
    name = models.CharField(max_length=100)
    email = models.EmailField("E-Mail (für Login-Link)", unique=True)
    street = models.CharField("strasse", max_length=200)
    postcode_city = models.CharField("PLZ, Ort", max_length=200)
    ahv_number = models.CharField("AHV-Nummer", max_length=16)
    date_of_birth = models.DateField("Geburtsdatum", null=True, blank=True, help_text="Für den Lohnausweis (Feld C)")
    iban = models.CharField("IBAN", max_length=34)
    canton = models.CharField("kanton", max_length=50, default="Zürich")
    settlement_procedure = models.CharField("abrechnungsverfahren", max_length=50, default="Ordentliches")
    active = models.BooleanField("aktiv", default=True)
    #: SEC-09: Schlüssel im Login-QR-Code (leer = noch keiner erzeugt); Zeit der letzten Anfrage über den Code
    login_qr_key = models.CharField("Schlüssel Login-QR", max_length=32, null=True, blank=True, unique=True)
    login_qr_sent_at = models.DateTimeField("Login-QR zuletzt verwendet", null=True, blank=True)

    class Meta:
        verbose_name = "Assistenzperson"
        verbose_name_plural = "Assistenzpersonen"
        ordering = ["name", "first_name"]

    def __str__(self):
        return f"{self.first_name} {self.name}"

    def clean(self):
        """Die E-Mail darf nicht zum Login einer anderen Person (Verwaltung, Angehörige) gehören."""
        from django.contrib.auth import get_user_model

        user = get_user_model().objects.filter(username=(self.email or "").lower()).first()
        if user and user != self.user and (user.is_staff or user.is_superuser
                                               or hasattr(user, "assistant") or hasattr(user, "relative")):
            raise ValidationError({"email": "Diese E-Mail gehört bereits zu einem anderen Login."})


class Employment(models.Model):
    """MAN-03: Assistenzperson × Mandant. Träger von Ansätzen, Einsätzen und Abrechnungen."""

    assistant = models.ForeignKey(Assistant, verbose_name="person", on_delete=models.CASCADE, related_name="employments")
    insured_person = models.ForeignKey(InsuredPerson, on_delete=models.CASCADE, related_name="employments",
                                verbose_name="Betreute Person")
    night_shifts = models.BooleanField(
        "Leistet Nachtwachen", default=False,
        help_text="Nur wenn gesetzt, kann die Person für diesen Mandanten Nachtwachen erfassen (ERF-14).")
    abbreviation = abbreviation_field("Zwei Buchstaben für die Assistenzperson in Planung und Übersicht, eindeutig beim Mandanten; leer = Vorschlag der App.")
    active = models.BooleanField("aktiv", default=True)
    #: PLA-17: abweichende Nachtwachen-Zeit dieser Anstellung; leer = Zeit des Mandanten
    night_shift_start = models.TimeField("Nachtwache von", null=True, blank=True,
                                         help_text="Nur falls abweichend vom Mandanten.")
    night_shift_end = models.TimeField("Nachtwache bis", null=True, blank=True,
                                       help_text="Nur falls abweichend vom Mandanten.")

    def clean(self):
        if (self.night_shift_start is None) != (self.night_shift_end is None):
            raise ValidationError({"night_shift_end": "Beginn und Ende der Nachtwache zusammen angeben oder beide leer lassen."})

    class Meta:
        verbose_name = "Anstellung"
        verbose_name_plural = "Anstellungen"
        ordering = ["insured_person", "assistant"]
        constraints = [models.UniqueConstraint(fields=["assistant", "insured_person"], name="unique_employment"),
                       models.UniqueConstraint(fields=["insured_person", "abbreviation"], condition=~models.Q(abbreviation=""),
                                               name="unique_employment_abbreviation")]

    def __str__(self):
        return f"{self.assistant} bei {self.insured_person}"


class WageRate(models.Model):
    """STA-03 und STA-09: vertragliche Ansätze und Qualifikation mit Gültigkeit."""

    QUALIFICATIONS = [("standard", "Standardqualifikation"), ("special", "Besondere Qualifikation")]

    employment = models.ForeignKey(Employment, verbose_name="anstellung", on_delete=models.CASCADE, related_name="wage_rates")
    valid_from = models.DateField("gültig ab")
    hourly_wage = _amount_field("stundenlohn", default=Decimal("30.00"))
    night_rate = _amount_field("Nachtpauschale Lohn", default=Decimal("125.00"))
    holiday_pay = _rate_field("ferienzuschlag", default=Decimal("0.1064"), help_text="z. B. 0.1064 für 10.64 %")
    qualification = models.CharField("qualifikation", max_length=20, choices=QUALIFICATIONS, default="standard")

    objects = ValidFromQuerySet.as_manager()

    class Meta:
        verbose_name = "Vertragsansatz"
        verbose_name_plural = "Vertragsansätze"
        ordering = ["employment", "-valid_from"]
        constraints = [models.UniqueConstraint(fields=["employment", "valid_from"], name="unique_wage_rate")]

    def __str__(self):
        return f"{self.employment}, ab {self.valid_from:%d.%m.%Y}"


class ContributionRates(models.Model):
    """STA-04, MAN-02: Gesamtsätze (gesetzlich bzw. gemäss Police) pro Mandant, mit Gültigkeit.

    Die Sätze sind Gesamtsätze (AN + AG zusammen). Wie sie zwischen Arbeitnehmer und
    Arbeitgeber aufgeteilt werden, steht pro Person in der Kostenaufteilung (STA-10).
    """

    PENSION_METHODS = [
        ("invoice", "Gemäss Rechnung der Vorsorgeeinrichtung (BER-14)"),
        ("gross", "Prozent vom ganzen Bruttolohn (bisherige ODS)"),
    ]

    insured_person = models.ForeignKey(InsuredPerson, on_delete=models.CASCADE, related_name="contribution_rates",
                                verbose_name="Betreute Person")
    valid_from = models.DateField("gültig ab")
    oasi_di_eo = _rate_field("AHV/IV/EO total", default=Decimal("0.106"), help_text="Gesetzlich, AN + AG, z. B. 0.106 = 10.6 %")
    ui = _rate_field("ALV total", default=Decimal("0.022"), help_text="Gesetzlich, AN + AG, z. B. 0.022 = 2.2 %")
    administrative_costs = _rate_field("Verwaltungskosten", default=Decimal("0.05"),
                             help_text="In % der gesamten AHV/IV/EO-Beiträge, gemäss Ausgleichskasse")
    family_allowance = _rate_field("Familienzulage (FAK)", default=Decimal("0.0112"), help_text="Gemäss Ausgleichskasse")
    daily_allowance = _rate_field("KTV total", default=Decimal("0"), help_text="Krankentaggeld gemäss Police, AN + AG")
    daily_allowance_base_share = _rate_field("KTV Basis-Anteil", default=Decimal("0.5"),
                            help_text="Anteil des Bruttolohns, auf dem KTV gerechnet wird (bisher 0.5)")
    oa = _rate_field("BU", default=Decimal("0.00867"), help_text="Berufsunfall gemäss Police")
    noa = _rate_field("NBU", default=Decimal("0.02138"), help_text="Nichtberufsunfall gemäss Police")
    occupational_pension = _rate_field("BV total (nur Methode Brutto)", default=Decimal("0.112"), help_text="AN + AG, z. B. 0.112 = 11.2 %")
    occupational_pension_method = models.CharField("BV-Methode", max_length=20, choices=PENSION_METHODS, default="invoice")

    objects = ValidFromQuerySet.as_manager()

    class Meta:
        verbose_name = "Beitragssätze (gesetzlich/Police)"
        verbose_name_plural = "Beitragssätze (gesetzlich/Police)"
        ordering = ["insured_person", "-valid_from"]
        constraints = [models.UniqueConstraint(fields=["insured_person", "valid_from"], name="unique_contribution_rates")]

    def __str__(self):
        return f"{self.insured_person}: Beitragssätze ab {self.valid_from:%d.%m.%Y}"


def _percent_field(*args, **kw):
    return models.DecimalField(*args, max_digits=5, decimal_places=2,
                               validators=[MinValueValidator(0), MaxValueValidator(100)], **kw)


class CostSplit(models.Model):
    """STA-10: pro Person und mit Gültigkeit: Aufteilung AN/AG und ob NBU und BV gerechnet werden.

    Die Standardwerte entsprechen dem Arbeitsvertrag (F-03): AHV/IV/EO, ALV, KTV und BV 50/50,
    Verwaltungskosten, Familienzulage und BU 100 % AG, NBU 100 % AN.
    """

    # (Feld, Beschriftung, Standard-AN-Anteil in %)
    KINDS = [
        ("oasi_di_eo", "AHV/IV/EO", Decimal("50")),
        ("ui", "ALV", Decimal("50")),
        ("administrative_costs", "Verwaltungskosten", Decimal("0")),
        ("family_allowance", "Familienzulage", Decimal("0")),
        ("daily_allowance", "KTV", Decimal("50")),
        ("oa", "BU", Decimal("0")),
        ("noa", "NBU", Decimal("100")),
        ("occupational_pension", "BV", Decimal("50")),
    ]

    employment = models.ForeignKey(Employment, verbose_name="anstellung", on_delete=models.CASCADE, related_name="cost_splits")
    valid_from = models.DateField("gültig ab")
    noa_insured = models.BooleanField("NBU rechnen", default=True,
                                         help_text="Aus, z. B. bei weniger als 8 Stunden pro Woche")
    occupational_pension_insured = models.BooleanField("BV rechnen", default=True,
                                        help_text="Aus, z. B. wenn der Jahreslohn unter der Eintrittsschwelle liegt")
    daily_allowance_insured = models.BooleanField("KTV rechnen", default=True,
                                                  help_text="Aus, wenn die Person nicht in der Krankentaggeldversicherung ist")
    employee_oasi_di_eo = _percent_field("AN-Anteil AHV/IV/EO %", default=Decimal("50"))
    employee_ui = _percent_field("AN-Anteil ALV %", default=Decimal("50"))
    employee_administrative_costs = _percent_field("AN-Anteil Verwaltungskosten %", default=Decimal("0"))
    employee_family_allowance = _percent_field("AN-Anteil Familienzulage %", default=Decimal("0"))
    employee_daily_allowance = _percent_field("AN-Anteil KTV %", default=Decimal("50"))
    employee_oa = _percent_field("AN-Anteil BU %", default=Decimal("0"))
    employee_noa = _percent_field("AN-Anteil NBU %", default=Decimal("100"))
    employee_occupational_pension = _percent_field("AN-Anteil BV %", default=Decimal("50"))

    objects = ValidFromQuerySet.as_manager()

    class Meta:
        verbose_name = "Versicherung und Kostenaufteilung"
        verbose_name_plural = "Versicherung und Kostenaufteilung"
        ordering = ["employment", "-valid_from"]
        constraints = [models.UniqueConstraint(fields=["employment", "valid_from"], name="unique_cost_split")]

    def __str__(self):
        return f"{self.employment}, ab {self.valid_from:%d.%m.%Y}"

    @classmethod
    def standard(cls, employment=None):
        """Aufteilung gemäss Arbeitsvertrag, falls für die Anstellung nichts erfasst ist."""
        return cls(employment=employment, valid_from=date(2000, 1, 1))

    @classmethod
    def get_for(cls, employment, reference_date: date):
        return employment.cost_splits.get_valid_on(reference_date) or cls.standard(employment)

    def get_employee_share(self, kind: str) -> Decimal:
        """AN-Anteil als Bruchteil (0–1)."""
        return getattr(self, f"employee_{kind}") / Decimal("100")


class DisabilityInsuranceRates(models.Model):
    """STA-05: IV-Ansätze mit Gültigkeit, für alle Mandanten gleich (gesetzlich)."""

    valid_from = models.DateField("gültig ab")
    hour_standard = _amount_field("Stunde Standardqualifikation", default=Decimal("35.30"))
    hour_special = _amount_field("Stunde besondere Qualifikation", default=Decimal("52.95"))
    night = _amount_field("Nachtpauschale", default=Decimal("169.10"))

    objects = ValidFromQuerySet.as_manager()

    class Meta:
        verbose_name = "IV-Ansatz"
        verbose_name_plural = "IV-Ansätze"
        ordering = ["-valid_from"]

    def __str__(self):
        return f"IV-Ansätze ab {self.valid_from:%d.%m.%Y}"


QUARTERS = [(1, "Q1 (Januar–März)"), (2, "Q2 (April–Juni)"), (3, "Q3 (Juli–September)"),
            (4, "Q4 (Oktober–Dezember)")]


def default_pension_year() -> int:
    """Vorauswahl: Jahr des letzten abgeschlossenen Quartals."""
    return get_last_completed_quarter(clock.today())[0]


def default_current_year() -> int:
    return clock.today().year


def default_pension_quarter() -> int:
    """Vorauswahl: letztes abgeschlossenes Quartal (BV-Rechnung kommt nach Quartalsende)."""
    return get_last_completed_quarter(clock.today())[1]


class PensionContribution(models.Model):
    """BER-14: Quartalsbeitrag (AN+AG) gemäss Rechnung der Vorsorgeeinrichtung."""

    employment = models.ForeignKey(Employment, verbose_name="anstellung", on_delete=models.CASCADE, related_name="pension_contributions")
    year = models.PositiveIntegerField("jahr", default=default_pension_year)
    quarter = models.PositiveSmallIntegerField("quartal", choices=QUARTERS, default=default_pension_quarter)
    amount = _amount_field("betrag", help_text="Beitrag AN + AG laut Rechnung bzw. Kontoauszug")
    remark = models.CharField("bemerkung", max_length=200, blank=True)

    class Meta:
        verbose_name = "BV-Beitrag"
        verbose_name_plural = "BV-Beiträge"
        ordering = ["employment", "-year", "-quarter"]
        constraints = [models.UniqueConstraint(fields=["employment", "year", "quarter"], name="unique_pension_contribution")]

    def __str__(self):
        return f"{self.employment} {self.year}-Q{self.quarter}: {self.amount}"

    @classmethod
    def get_for_month(cls, employment, year: int, month: int):
        """Beitrag des Quartals; fehlt er, gilt der letzte bekannte (Akonto gemäss Vorjahr)."""
        quarter = (month - 1) // 3 + 1
        exact = cls.objects.filter(employment=employment, year=year, quarter=quarter).first()
        if exact:
            return exact.amount, False
        earlier = (
            cls.objects.filter(employment=employment)
            .filter(models.Q(year__lt=year) | models.Q(year=year, quarter__lt=quarter))
            .order_by("-year", "-quarter")
            .first()
        )
        return (earlier.amount, True) if earlier else (Decimal("0"), True)


class ProvisionalAnnualWage(models.Model):
    """STA-07: deklarierter Jahreslohn für die Akontobeiträge."""

    employment = models.ForeignKey(Employment, verbose_name="anstellung", on_delete=models.CASCADE, related_name="provisional_annual_wages")
    year = models.PositiveIntegerField("jahr", default=default_current_year)
    annual_wage = _amount_field("jahreslohn")

    class Meta:
        verbose_name = "Akonto-Grundlage"
        verbose_name_plural = "Akonto-Grundlagen"
        ordering = ["employment", "-year"]
        constraints = [models.UniqueConstraint(fields=["employment", "year"], name="unique_provisional_annual_wage")]

    def __str__(self):
        return f"{self.employment} {self.year}: {self.annual_wage}"


class Relative(models.Model):
    """HE-05, MAN-04: Eltern, Vormund oder die betreute Person selbst, mit Login.

    Über Zuordnungen mit einem oder mehreren Mandanten verbunden.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, verbose_name="benutzer", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="relative", help_text="Login (wird beim Speichern automatisch angelegt)")
    first_name = models.CharField("vorname", max_length=100)
    name = models.CharField(max_length=100)
    email = models.EmailField("E-Mail (für Login-Link)", unique=True)
    active = models.BooleanField("aktiv", default=True)

    class Meta:
        verbose_name = "Angehörige Person (Eltern/Vormund)"
        verbose_name_plural = "Angehörige (Eltern/Vormund)"
        ordering = ["name", "first_name"]

    def __str__(self):
        return f"{self.first_name} {self.name}"

    def clean(self):
        from django.contrib.auth import get_user_model

        user = get_user_model().objects.filter(username=(self.email or "").lower()).first()
        if user and user != self.user and (user.is_staff or user.is_superuser
                                               or hasattr(user, "assistant") or hasattr(user, "relative")):
            raise ValidationError({"email": "Diese E-Mail gehört bereits zu einem anderen Login."})


class Assignment(models.Model):
    """MAN-04: Angehörige Person ↔ Mandant, mit Beziehung und Recht «Verwaltung»."""

    RELATIONSHIPS = [("parent", "Elternteil"), ("guardian", "Vormund/Beistand"), ("self", "Betreute Person selbst")]

    relative = models.ForeignKey(Relative, on_delete=models.CASCADE, related_name="assignments",
                                    verbose_name="Angehörige Person")
    insured_person = models.ForeignKey(InsuredPerson, on_delete=models.CASCADE, related_name="assignments",
                                verbose_name="Betreute Person")
    relationship = models.CharField("beziehung", max_length=20, choices=RELATIONSHIPS, default="parent")
    administration = models.BooleanField(
        "Verwaltung", default=False,
        help_text="Darf diesen Mandanten vollständig verwalten (Stammdaten, Freigaben, Abrechnungen). "
                  "Ohne: nur Aufenthalte erfassen.")

    class Meta:
        verbose_name = "Zuordnung zu betreuter Person"
        verbose_name_plural = "Zuordnungen zu betreuten Personen"
        constraints = [models.UniqueConstraint(fields=["relative", "insured_person"], name="unique_assignment")]

    def __str__(self):
        return f"{self.relative} → {self.insured_person} ({self.get_relationship_display()})"


class SecondFactor(models.Model):
    """SEC-01: Schlüssel für die Einmal-Codes (TOTP) des Systemadministrators.

    Ohne `confirmed_at` ist die Einrichtung offen bzw. begonnen, aber noch nicht mit einem Code bestätigt;
    ein leeres `secret` heisst «noch kein Schlüssel angezeigt». Einrichten lässt sich der Faktor nur bis
    `setup_until` (24 Stunden nach dem Anlegen des Kontos bzw. dem Zurücksetzen, SEC-01).
    `last_step` verhindert, dass ein Code zweimal gilt.
    """

    user = models.OneToOneField(settings.AUTH_USER_MODEL, verbose_name="benutzer", on_delete=models.CASCADE, related_name="second_factor")
    secret = models.CharField("geheimnis", max_length=64, blank=True)
    confirmed_at = models.DateTimeField("eingerichtet am", null=True, blank=True)
    last_step = models.BigIntegerField("letzter schritt", default=0)
    setup_until = models.DateTimeField("einrichtung bis", null=True, blank=True)

    class Meta:
        verbose_name = "Zweiter Faktor"
        verbose_name_plural = "Zweite Faktoren"


class LoginAttempts(models.Model):
    """SEC-01: Fehlversuche bei der Anmeldung des Systemadministrators (Passwort und Code zusammen), pro Konto
    und unabhängig von der Sitzung; nach zu vielen Fehlversuchen ist das Konto bis `locked_until` gesperrt."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, verbose_name="benutzer", on_delete=models.CASCADE, related_name="+")
    failed = models.PositiveIntegerField("fehlversuche", default=0)
    locked_until = models.DateTimeField("gesperrt bis", null=True, blank=True)


class AccessElevation(models.Model):
    """SEC-07: Freischaltung des Systemadministrators für einen Mandanten, zugleich Protokoll.

    Während `started_at` ≤ jetzt < `expires_at` und ohne `ended_at` hat der Systemadministrator die Rechte einer
    Verwaltung dieses Mandanten. Einträge werden nie geändert ausser `ended_at` (vorzeitig beendet); der
    Benutzername bleibt erhalten, auch wenn das Konto später gelöscht wird.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="systemadministrator", null=True,
                             on_delete=models.SET_NULL, related_name="+")
    username = models.CharField("benutzername", max_length=150)
    insured_person = models.ForeignKey(InsuredPerson, verbose_name="mandant", on_delete=models.CASCADE,
                                       related_name="access_elevations")
    reason = models.TextField("begründung")
    started_at = models.DateTimeField("beginn")
    expires_at = models.DateTimeField("ende geplant")
    ended_at = models.DateTimeField("vorzeitig beendet", null=True, blank=True)

    class Meta:
        verbose_name = "Freischaltung"
        verbose_name_plural = "Freischaltungen"
        ordering = ["-started_at", "-pk"]

    def __str__(self):
        return f"{self.username} → {self.insured_person} ({self.started_at:%d.%m.%Y %H:%M})"
