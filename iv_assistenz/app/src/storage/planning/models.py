"""PLA: Einsatzplanung (geplante Nachtwachen)."""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from storage.master_data.models import Employment, InsuredPerson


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
