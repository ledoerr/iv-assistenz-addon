"""Archiv freigegebener Abrechnungen (DOS-06): unveränderlicher Snapshot plus PDFs."""

from django.conf import settings
from django.db import models

from storage.time_recording.models import PayrollMonth


def _upload_path(instance, filename):
    m = instance.month
    return f"{m.year}/{m.month:02d}/a{m.employment_id}/v{instance.version}/{filename}"


class PayrollStatement(models.Model):
    month = models.ForeignKey(PayrollMonth, verbose_name="monat", on_delete=models.PROTECT, related_name="statements")
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField("erstellt am", auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="erstellt von", null=True, on_delete=models.SET_NULL, related_name="+")
    snapshot = models.JSONField("daten")
    pdf_dossier = models.FileField(upload_to=_upload_path)
    pdf_assistant = models.FileField("pdf assistenzperson", upload_to=_upload_path)
    pdf_disability_insurance = models.FileField("pdf iv", upload_to=_upload_path)

    class Meta:
        verbose_name = "Abrechnung"
        verbose_name_plural = "Abrechnungen (Archiv)"
        ordering = ["-month__year", "-month__month", "month__employment", "-version"]
        constraints = [models.UniqueConstraint(fields=["month", "version"], name="unique_statement_version")]

    def __str__(self):
        return f"{self.month}, Version {self.version}"


class DisabilityInsuranceInvoice(models.Model):
    """IVR-05: Status der IV-Rechnung (Formular 318.536) pro Mandant und Monat: eingereicht und erhalten.

    Der eingereichte Betrag wird aus den freigegebenen Abrechnungen vorgeschlagen und ist änderbar; Datum
    eingereicht sowie Betrag und Datum erhalten trägt die Verwaltung von Hand ein (Entscheid 14.12.2026).
    """

    insured_person = models.ForeignKey("master_data.InsuredPerson", verbose_name="betreute Person",
                                       on_delete=models.CASCADE, related_name="invoices")
    year = models.PositiveIntegerField("jahr")
    month = models.PositiveSmallIntegerField("monat")
    submitted_on = models.DateField("eingereicht am", null=True, blank=True)
    submitted_amount = models.DecimalField("betrag eingereicht", max_digits=10, decimal_places=2, null=True, blank=True)
    received_on = models.DateField("erhalten am", null=True, blank=True)
    received_amount = models.DecimalField("betrag erhalten", max_digits=10, decimal_places=2, null=True, blank=True)
    remark = models.CharField("bemerkung", max_length=200, blank=True)
    updated_at = models.DateTimeField("geändert am", auto_now=True)

    class Meta:
        verbose_name = "IV-Rechnung"
        verbose_name_plural = "IV-Rechnungen"
        ordering = ["insured_person", "year", "month"]
        constraints = [models.UniqueConstraint(fields=["insured_person", "year", "month"],
                                               name="unique_invoice_month")]

    def __str__(self):
        return f"IV-Rechnung {self.month:02d}/{self.year}"


class UninvoicedNights(models.Model):
    """IVR-02: Gründe der nicht fakturierten Nächte (Formular 318.536) pro Mandant und Monat.

    ``reasons`` enthält nur die von Hand geänderten Nächte (Tag des Monats → Grund), die übrigen folgen dem
    Vorschlag aus Aufenthalten und Nachtwachen. ``locked_reasons`` hält beim Einreichen alle Nächte fest
    (leer = offen).
    """

    insured_person = models.ForeignKey("master_data.InsuredPerson", verbose_name="betreute Person",
                                       on_delete=models.CASCADE, related_name="uninvoiced_nights")
    year = models.PositiveIntegerField("jahr")
    month = models.PositiveSmallIntegerField("monat")
    reasons = models.JSONField("gründe von Hand", default=dict, blank=True)
    other_reason = models.CharField("begründung andere Gründe", max_length=200, blank=True)
    locked_reasons = models.JSONField("gründe beim Einreichen", null=True, blank=True)
    updated_at = models.DateTimeField("geändert am", auto_now=True)

    class Meta:
        verbose_name = "Nicht fakturierte Nächte"
        verbose_name_plural = "Nicht fakturierte Nächte"
        ordering = ["insured_person", "year", "month"]
        constraints = [models.UniqueConstraint(fields=["insured_person", "year", "month"],
                                               name="unique_uninvoiced_nights_month")]

    def __str__(self):
        return f"Nicht fakturierte Nächte {self.month:02d}/{self.year}"
