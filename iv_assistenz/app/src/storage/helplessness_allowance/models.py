"""Hilflosenentschädigung (HE-*): Ansätze, Aufenthaltsorte, Aufenthalte, Quartale pro Mandant (MAN-01)."""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from storage.master_data.models import InsuredPerson, ValidFromQuerySet, _amount_field, abbreviation_field
from utilities.periods import list_quarters_of

# Kategorien des Formulars 318.632.2; Werte und Texte wie in engines/helplessness_allowance.CATEGORIES
# (die Datenschicht hängt nicht von den Engines ab, ein Test prüft die Übereinstimmung)
HOME, HOSPITAL, NO_ALLOWANCE, CARE_HOME, INSTITUTION = "home", "hospital", "no_allowance", "care_home", "institution"
CATEGORIES = [
    (HOME, "zu Hause in der Familie oder in einer Pflegefamilie"),
    (HOSPITAL, "in einem Spital"),
    (NO_ALLOWANCE, "keine Entschädigung (Heim, Sonderschule, interne Eingliederung, nicht von den Eltern bezahlt)"),
    (CARE_HOME, "im Heim (wenn die Eltern die Kosten des Aufenthalts tragen)"),
    (INSTITUTION, "in einer Institution zur Durchführung von Eingliederungsmassnahmen der IV (Art. 42 Abs. 5 IVG)"),
]


class HelplessnessAllowanceRate(models.Model):
    """HE-02: Grad, Intensivpflege und Tagesansätze gemäss Verfügung, mit Gültigkeit."""

    DEGREES = [("mild", "Leicht"), ("moderate", "Mittel"), ("severe", "Schwer")]
    INTENSIVE_CARE = [("none", "Ohne"), ("4", "+4 Stunden"), ("6", "+6 Stunden"), ("8", "+8 Stunden")]

    insured_person = models.ForeignKey(InsuredPerson, verbose_name="betreute person", on_delete=models.CASCADE, related_name="rates")
    valid_from = models.DateField("gültig ab")
    degree = models.CharField("Grad der HE", max_length=10, choices=DEGREES)
    intensive_care = models.CharField("intensivpflege", max_length=10, choices=INTENSIVE_CARE, default="none")
    ha_per_night = _amount_field("HE pro Nacht", help_text="Tagesansatz Hilflosenentschädigung gemäss Verfügung")
    ics_per_night = _amount_field("IPZ pro Nacht", default=Decimal("0"), help_text="Tagesansatz Intensivpflegezuschlag")
    institution_per_night = _amount_field("Institution pro Nacht (1/4d)", null=True, blank=True,
                                          help_text="Nur falls verfügt: Sonderfall nach Art. 42 Abs. 5 IVG")

    objects = ValidFromQuerySet.as_manager()

    class Meta:
        verbose_name = "HE-Ansatz"
        verbose_name_plural = "HE-Ansätze"
        ordering = ["insured_person", "-valid_from"]
        constraints = [models.UniqueConstraint(fields=["insured_person", "valid_from"], name="unique_ha_rate")]

    def __str__(self):
        return f"{self.get_degree_display()}, {self.get_intensive_care_display()}, ab {self.valid_from:%d.%m.%Y}"


class Location(models.Model):
    """HE-03, MAN-10: Ort eines Mandanten mit Zuordnung zur Formular-Kategorie, z. B. Spital, Sonderschule.

    Der Standardort «Zu Hause» ist global (ohne Mandant).
    """

    insured_person = models.ForeignKey(InsuredPerson, null=True, blank=True, on_delete=models.CASCADE,
                                related_name="locations", verbose_name="Betreute Person",
                                help_text="Leer nur beim Standardort «Zu Hause».")
    name = models.CharField(max_length=100)
    category = models.CharField("Kategorie im IV-Formular", max_length=20, choices=CATEGORIES, default="no_allowance",
                                help_text="Bestimmt die Spalte im Kontrollblatt (1a, 1b, –, 1c, 1/4d) und die Vergütung. Spital nur mit Bestätigung vergütet.")
    standard = models.BooleanField("Standardort", default=False,
                                   help_text="Gilt für alle Nächte ohne Eintrag (genau ein Ort, normalerweise «Zu Hause»).")
    abbreviation = abbreviation_field("Zwei Buchstaben für Planung und Übersicht, eindeutig unter den Orten des Mandanten; leer = Vorschlag der App.")
    active = models.BooleanField("aktiv", default=True)
    address = models.CharField("Adresse", max_length=200, blank=True,
                               help_text="Erscheint in den Kalender-Abos (PLA-17); die Adresse «zu Hause» steht beim Mandanten.")

    class Meta:
        verbose_name = "Aufenthaltsort"
        verbose_name_plural = "Aufenthaltsorte"
        ordering = ["-standard", "insured_person", "name"]
        constraints = [
            models.UniqueConstraint(fields=["standard"], condition=models.Q(standard=True), name="single_default_location"),
            models.UniqueConstraint(fields=["insured_person", "name"], name="unique_location_name"),
            models.UniqueConstraint(fields=["insured_person", "abbreviation"], condition=~models.Q(abbreviation=""),
                                    name="unique_location_abbreviation"),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        if self.standard and self.category != HOME:
            raise ValidationError({"category": "Der Standardort muss in der Kategorie «zu Hause» sein."})
        if not self.standard and self.insured_person_id is None:
            raise ValidationError({"insured_person": "Bitte die betreute Person angeben."})

    @classmethod
    def get_default_location(cls):
        location = cls.objects.filter(standard=True).first()
        if location is None:
            location, _ = cls.objects.get_or_create(name="Zu Hause", defaults={"category": HOME, "standard": True})
        return location


class Stay(models.Model):
    """HE-04: Nächte ausserhalb des Standardorts. Eine Nacht gehört zu genau einem Ort."""

    insured_person = models.ForeignKey(InsuredPerson, verbose_name="betreute person", on_delete=models.CASCADE, related_name="stays")
    location = models.ForeignKey(Location, verbose_name="ort", on_delete=models.PROTECT, related_name="stays")
    start = models.DateField("von (erste Nacht)")
    end = models.DateField("bis (Rückkehr)", help_text="Datum des Morgens nach der letzten Nacht; diese Nacht zählt nicht mehr.")
    remark = models.CharField("bemerkung", max_length=200, blank=True)
    parents_presence_confirmed = models.BooleanField(
        "Anwesenheit der Eltern notwendig, Bestätigung des Spitals liegt vor", default=False,
        help_text="Nur bei Spitalaufenthalten; ohne Bestätigung werden die Nächte nicht vergütet.")
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="erfasst von", null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="+")
    changed_at = models.DateTimeField("geändert am", auto_now=True)

    class Meta:
        verbose_name = "Aufenthalt"
        verbose_name_plural = "Aufenthalte"
        ordering = ["insured_person", "-start"]

    def __str__(self):
        return f"{self.location}, {self.start:%d.%m.%Y}–{self.end:%d.%m.%Y}"

    @property
    def nights(self):
        return (self.end - self.start).days

    def clean(self):
        if self.start and self.end and self.end <= self.start:
            raise ValidationError({"end": "Die Rückkehr muss nach der ersten Nacht liegen (mindestens eine Nacht)."})
        if self.location_id and self.location.standard:
            raise ValidationError({"location": f"Nächte «{self.location}» müssen nicht erfasst werden; sie gelten automatisch."})
        if self.parents_presence_confirmed and self.location_id and self.location.category != HOSPITAL:
            raise ValidationError({"parents_presence_confirmed": "Die Bestätigung gilt nur für Spitalaufenthalte."})
        if self.location_id and self.insured_person_id and self.location.insured_person_id != self.insured_person_id:
            raise ValidationError({"location": "Dieser Ort gehört zu einer anderen betreuten Person."})
        if self.start and self.end and self.insured_person_id:
            conflict = (Stay.objects.filter(insured_person_id=self.insured_person_id,
                                                  start__lt=self.end, end__gt=self.start)
                        .exclude(pk=self.pk).select_related("location").first())
            if conflict:
                raise ValidationError(
                    f"Überschneidet sich mit «{conflict}». Eine Nacht kann nur an einem Ort verbracht werden.")

    def quarters(self):
        """(year, quarter) aller Quartale, in die eine Nacht des Aufenthalts fällt."""
        return list_quarters_of(self.start, self.end)


def _submission_path(instance, filename):
    return f"he/{instance.insured_person_id}/{instance.year}-q{instance.quarter}/v{instance.version}/{filename}"


class QuarterSubmission(models.Model):
    """HE-08, HE-12: eingereichte Version eines Quartals mit unveränderlichem Snapshot und Kontrollblatt.

    Das Quartal ist eingereicht (gesperrt), solange seine letzte Version nicht zur Korrektur geöffnet ist.
    Snapshot, Datum und Betrag der Einreichung bleiben unverändert; nachgetragen werden nur der erhaltene
    Betrag, die Bemerkung und das Öffnen zur Korrektur.
    """

    insured_person = models.ForeignKey(InsuredPerson, verbose_name="betreute person", on_delete=models.CASCADE, related_name="quarters")
    year = models.PositiveIntegerField("jahr")
    quarter = models.PositiveSmallIntegerField("quartal", choices=[(q, f"Q{q}") for q in range(1, 5)])
    version = models.PositiveIntegerField(default=1)
    submitted_on = models.DateField("eingereicht am")
    amount_submitted = _amount_field("Betrag eingereicht")
    amount_received = _amount_field("Betrag erhalten", null=True, blank=True)
    remark = models.CharField("bemerkung", max_length=300, blank=True)
    snapshot = models.JSONField("daten", default=dict)
    pdf_control_sheet = models.FileField("kontrollblatt", upload_to=_submission_path, blank=True)
    created_at = models.DateTimeField("erstellt am", auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="erstellt von", null=True,
                                   on_delete=models.SET_NULL, related_name="+")
    reopened_at = models.DateTimeField("zur korrektur geöffnet am", null=True, blank=True)
    reopened_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="geöffnet von", null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="+")
    reopen_reason = models.CharField("grund der korrektur", max_length=300, blank=True)

    class Meta:
        verbose_name = "HE-Quartal (Version)"
        verbose_name_plural = "HE-Quartale (Versionen)"
        ordering = ["insured_person", "-year", "-quarter", "-version"]
        constraints = [models.UniqueConstraint(fields=["insured_person", "year", "quarter", "version"],
                                               name="unique_quarter_version")]

    def __str__(self):
        return f"{self.insured_person} {self.year}-Q{self.quarter}, Version {self.version}"

    @classmethod
    def list_submitted(cls, insured_person) -> set[tuple[int, int]]:
        """(year, quarter) aller eingereichten Quartale: Version ohne Korrektur (HE-12); die Sperre entscheidet
        die RulesEngine."""
        return set(cls.objects.filter(insured_person=insured_person, reopened_at__isnull=True)
                   .values_list("year", "quarter"))
