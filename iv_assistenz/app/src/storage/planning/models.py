"""PLA: Einsatzplanung (geplante Nachtwachen)."""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator
from django.db import models

from storage.master_data.models import Assistant, Employment, InsuredPerson


class PlannedNightShift(models.Model):
    """PLA-01: geplante Nachtwache für die Nacht vom Datum auf den Folgetag; höchstens eine pro Nacht und Mandant.

    Erzeugt nie selbst einen Einsatz (PLA-04); abgerechnet wird nur, was erfasst ist.
    """

    insured_person = models.ForeignKey(InsuredPerson, on_delete=models.CASCADE, related_name="planned_night_shifts",
                                       verbose_name="Betreute Person")
    employment = models.ForeignKey(Employment, on_delete=models.CASCADE, related_name="planned_night_shifts",
                                   verbose_name="Anstellung")
    date = models.DateField("Nacht vom")
    remark = models.CharField("Bemerkung", max_length=200, blank=True)
    away_confirmed = models.BooleanField(
        "Nachtwache ausser Haus bestätigt", default=False,
        help_text="PLA-09: Die Verwaltung bestätigt eine Nachtwache in einer Nacht, die nicht zu Hause verbracht "
                  "wird (z. B. Begleitung im Spital).")
    dismissed = models.BooleanField(
        "Vorschlag verworfen", default=False,
        help_text="PLA-04: Die Assistenzperson hat den Vorschlag zum Bestätigen verworfen; die Planung bleibt.")
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+", verbose_name="geändert von")
    changed_at = models.DateTimeField("geändert am", auto_now=True)

    class Meta:
        verbose_name = "Geplante Nachtwache"
        verbose_name_plural = "Geplante Nachtwachen"
        ordering = ["date"]
        constraints = [models.UniqueConstraint(fields=["insured_person", "date"], name="unique_planned_night")]

    def __str__(self):
        return f"{self.employment}: Nacht vom {self.date:%d.%m.%Y}"

    def clean(self):
        if self.employment_id and self.insured_person_id and self.employment.insured_person_id != self.insured_person_id:
            raise ValidationError({"employment": "Die Anstellung gehört zu einem anderen Mandanten."})


class HolidayCalendar(models.Model):
    """PLA-05: Adresse des Ferienkalenders (ICS) eines Mandanten und Ergebnis des letzten Abrufs."""

    insured_person = models.OneToOneField(InsuredPerson, on_delete=models.CASCADE, related_name="holiday_calendar",
                                          verbose_name="Betreute Person")
    url = models.CharField("Adresse des Ferienkalenders", max_length=500, blank=True,
                           help_text="iCalendar (ICS) über HTTPS, z. B. der Schule oder des Kantons.")
    checked_at = models.DateTimeField("letzter Abruf", null=True, blank=True)
    loaded_at = models.DateTimeField("letzter erfolgreicher Abruf", null=True, blank=True)
    error = models.CharField("Fehler beim letzten Abruf", max_length=300, blank=True)

    class Meta:
        verbose_name = "Ferienkalender"
        verbose_name_plural = "Ferienkalender"

    def __str__(self):
        return f"Ferienkalender {self.insured_person}"


class SchoolHoliday(models.Model):
    """PLA-05: Schulferien bzw. Feiertag (ganztägig, A-3); nur Markierung in Planung und Übersicht."""

    insured_person = models.ForeignKey(InsuredPerson, on_delete=models.CASCADE, related_name="school_holidays",
                                       verbose_name="Betreute Person")
    name = models.CharField("Bezeichnung", max_length=200, blank=True)
    first_day = models.DateField("erster Tag")
    last_day = models.DateField("letzter Tag")

    class Meta:
        verbose_name = "Schulferien"
        verbose_name_plural = "Schulferien"
        ordering = ["first_day"]

    def __str__(self):
        return f"{self.name} {self.first_day:%d.%m.%Y}–{self.last_day:%d.%m.%Y}"


class CalendarFeed(models.Model):
    """PLA-15, PLA-16: Kalender-Abo (ICS) mit geheimem Schlüssel; ohne Datensatz ausgeschaltet.

    Art «assistant» gehört einer Assistenzperson (alle Anstellungen), «locations» und «night_shifts» einem Mandanten.
    """

    ASSISTANT, LOCATIONS, NIGHT_SHIFTS = "assistant", "locations", "night_shifts"
    KINDS = [(ASSISTANT, "Nachtwachen der Assistenzperson"), (LOCATIONS, "Orte der betreuten Person"),
             (NIGHT_SHIFTS, "Nachtwachen beim Mandanten")]

    kind = models.CharField("Art", max_length=20, choices=KINDS)
    key = models.CharField("Schlüssel", max_length=32, unique=True)
    assistant = models.ForeignKey(Assistant, null=True, blank=True, on_delete=models.CASCADE,
                                  related_name="calendar_feeds", verbose_name="Assistenzperson")
    insured_person = models.ForeignKey(InsuredPerson, null=True, blank=True, on_delete=models.CASCADE,
                                       related_name="calendar_feeds", verbose_name="Betreute Person")
    past_months = models.PositiveSmallIntegerField(
        "Vergangenheit (Monate)", default=3, validators=[MaxValueValidator(24)],
        help_text="So viele Monate zurück erscheinen Termine; die Zukunft immer vollständig.")
    created_at = models.DateTimeField("erstellt am", auto_now_add=True)

    class Meta:
        verbose_name = "Kalender-Abo"
        verbose_name_plural = "Kalender-Abos"
        constraints = [
            models.UniqueConstraint(fields=["assistant", "kind"], condition=models.Q(assistant__isnull=False),
                                    name="unique_assistant_feed"),
            models.UniqueConstraint(fields=["insured_person", "kind"], condition=models.Q(insured_person__isnull=False),
                                    name="unique_tenant_feed"),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} ({self.assistant or self.insured_person})"

