"""NFA-07 InvoiceAccess: Status der IV-Rechnung pro Mandant und Monat (IVR-05).

Gilt für den Mandanten des Kontexts; nur dessen Verwaltung (sonst `NotFound`, MAN-14).
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from storage.payroll import models as db_payroll
from utilities.errors import NotFound
from utilities.security import Context


@dataclass(frozen=True)
class InvoiceRecord:
    year: int
    month: int
    submitted_on: date | None = None
    submitted_amount: Decimal | None = None
    received_on: date | None = None
    received_amount: Decimal | None = None
    remark: str = ""


FIELDS = ("submitted_on", "submitted_amount", "received_on", "received_amount", "remark")


class InvoiceAccess:
    def __init__(self, context: Context):
        self.context = context

    def _tenant_id(self) -> int:
        tenant_id = self.context.tenant_id
        if tenant_id is None or tenant_id not in self.context.get_administered_scope():
            raise NotFound
        return tenant_id

    @staticmethod
    def _record(i: db_payroll.DisabilityInsuranceInvoice) -> InvoiceRecord:
        return InvoiceRecord(i.year, i.month, **{f: getattr(i, f) for f in FIELDS})

    def list_invoices(self, year: int) -> list[InvoiceRecord]:
        qs = db_payroll.DisabilityInsuranceInvoice.objects.filter(insured_person_id=self._tenant_id(), year=year)
        return [self._record(i) for i in qs.order_by("month")]

    def get_invoice(self, year: int, month: int) -> InvoiceRecord | None:
        i = db_payroll.DisabilityInsuranceInvoice.objects.filter(
            insured_person_id=self._tenant_id(), year=year, month=month).first()
        return self._record(i) if i else None

    def save_invoice(self, record: InvoiceRecord) -> InvoiceRecord:
        """Speichert den Status; ganz leer = Eintrag entfernen."""
        tenant_id = self._tenant_id()
        values = {f: getattr(record, f) for f in FIELDS}
        if not any(v not in (None, "") for v in values.values()):
            db_payroll.DisabilityInsuranceInvoice.objects.filter(
                insured_person_id=tenant_id, year=record.year, month=record.month).delete()
            return record
        i, _ = db_payroll.DisabilityInsuranceInvoice.objects.update_or_create(
            insured_person_id=tenant_id, year=record.year, month=record.month, defaults=values)
        return self._record(i)
