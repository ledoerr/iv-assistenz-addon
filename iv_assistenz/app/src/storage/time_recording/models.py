"""Zeiterfassung (ERF-*): Einsätze und Monatsstatus."""

from decimal import Decimal

from django.conf import settings
from django.db import models

from storage.master_data.models import Employment
from utilities import clock
from utilities.periods import get_month_bounds

MONTH_NAMES = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
               "August", "September", "Oktober", "November", "Dezember"]


class PayrollMonth(models.Model):
    """ERF-07/08/12: Statusfluss offen → eingereicht (digital bestätigt) → freigegeben."""

    OPEN, SUBMITTED, APPROVED = "open", "submitted", "approved"
    STATUS = [(OPEN, "offen"), (SUBMITTED, "eingereicht"), (APPROVED, "freigegeben")]

    employment = models.ForeignKey(Employment, verbose_name="anstellung", on_delete=models.CASCADE, related_name="months")
    year = models.PositiveIntegerField("jahr")
    month = models.PositiveSmallIntegerField("monat")
    status = models.CharField(max_length=20, choices=STATUS, default=OPEN)
    confirmed_at = models.DateTimeField("bestätigt am", null=True, blank=True)
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="bestätigt durch", null=True, blank=True,
                                         on_delete=models.SET_NULL, related_name="+")
    approved_at = models.DateTimeField("freigegeben am", null=True, blank=True)
    rejection_reason = models.TextField("Grund der Rückweisung", blank=True)

    class Meta:
        verbose_name = "Monat"
        verbose_name_plural = "Monate"
        ordering = ["-year", "-month", "employment"]
        constraints = [models.UniqueConstraint(fields=["employment", "year", "month"], name="unique_payroll_month")]

    def __str__(self):
        return f"{self.employment}, {self.label}"

    @property
    def assistant(self):
        return self.employment.assistant

    @property
    def insured_person(self):
        return self.employment.insured_person

    @property
    def label(self):
        return f"{MONTH_NAMES[self.month - 1]} {self.year}"

    @property
    def first_day(self):
        return get_month_bounds(self.year, self.month)[0]

    @property
    def last_day(self):
        return get_month_bounds(self.year, self.month)[1]

    def shifts(self):
        return Shift.objects.filter(employment=self.employment, date__year=self.year,
                                      date__month=self.month).order_by("date", "-follows_night", "night_shift", "id")

    def totals(self):
        e = list(self.shifts())
        return {
            "hours": sum((x.hours for x in e), Decimal("0")),
            "nights": len({x.date for x in e if x.night_shift}),
        }

    def submit(self, user):
        self.status = self.SUBMITTED
        self.confirmed_at = clock.now()
        self.confirmed_by = user
        self.rejection_reason = ""
        self.save()

    def reject(self, reason):
        self.status = self.OPEN
        self.confirmed_at = None
        self.confirmed_by = None
        self.rejection_reason = reason
        self.save()

    @classmethod
    def get_or_create_month(cls, employment, year, month):
        obj, _ = cls.objects.get_or_create(employment=employment, year=year, month=month)
        return obj


class Shift(models.Model):
    """ERF-02/03: mehrere Einsätze pro Tag möglich."""

    employment = models.ForeignKey(Employment, verbose_name="anstellung", on_delete=models.CASCADE, related_name="shifts")
    date = models.DateField("datum")
    hours = models.DecimalField("Assistenzstunden", max_digits=5, decimal_places=2, default=Decimal("0"))
    night_shift = models.BooleanField("Nachtwache", default=False)
    remark = models.CharField("bemerkung", max_length=200, blank=True)
    #: ERF-13/18: Stunden am Morgen nach der Nachtwache des Vortags (Zuordnung statt Bemerkung)
    follows_night = models.BooleanField("Morgen nach Nachtwache", default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="erstellt von", null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField("erstellt am", auto_now_add=True)
    changed_at = models.DateTimeField("geändert am", auto_now=True)

    class Meta:
        verbose_name = "Einsatz"
        verbose_name_plural = "Einsätze"
        ordering = ["-date", "-id"]

    def __str__(self):
        parts = []
        if self.hours:
            parts.append(f"{self.hours} h")
        if self.night_shift:
            parts.append("Nacht")
        return f"{self.employment}, {self.date:%d.%m.%Y}: {', '.join(parts)}"

    @property
    def assistant(self):
        return self.employment.assistant

    # ERF-09: Die Plausibilität prüft die RulesEngine (`engines.rules.check_shift`), aufgerufen vom
    # Manager (`ShiftManager`); die Datenschicht hängt nicht von den Engines ab.


class ShiftChange(models.Model):
    """ERF-11: Änderungsprotokoll der Einsätze (erfasst, geändert, gelöscht); bleibt nach dem Löschen bestehen."""

    CREATED, CHANGED, DELETED = "created", "changed", "deleted"
    ACTIONS = [(CREATED, "erfasst"), (CHANGED, "geändert"), (DELETED, "gelöscht")]

    employment = models.ForeignKey(Employment, verbose_name="anstellung", on_delete=models.CASCADE,
                                   related_name="shift_changes")
    shift_id = models.IntegerField("Einsatz")  # kein Fremdschlüssel: gelöschte Einsätze bleiben im Protokoll
    action = models.CharField("Aktion", max_length=10, choices=ACTIONS)
    before = models.JSONField("vorher", null=True, blank=True)
    after = models.JSONField("nachher", null=True, blank=True)
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="von", null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="+")
    changed_by_name = models.CharField("Name", max_length=200, blank=True)
    changed_at = models.DateTimeField("Zeitpunkt")

    class Meta:
        verbose_name = "Änderung eines Einsatzes"
        verbose_name_plural = "Änderungsprotokoll der Einsätze"
        ordering = ["-changed_at", "-id"]
        indexes = [models.Index(fields=["employment", "changed_at"])]
