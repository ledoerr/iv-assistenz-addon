"""NFA-07 ArchiveAccess: archivierte Abrechnungen (Snapshot plus PDFs) einer Anstellung (DOS-06).

Das Archiv sieht nur die Verwaltung des Mandanten; fremde Anstellungen gibt es nicht (`NotFound`, MAN-14).
"""

from dataclasses import dataclass
from datetime import datetime

from django.core.files.base import ContentFile

from storage.payroll import models as db_payroll
from storage.time_recording import models as db_recording
from storage.master_data import models as db_master
from utilities.errors import NotFound
from utilities.periods import format_month_label
from utilities.security import Context


@dataclass(frozen=True)
class ArchivedVersion:
    id: int
    employment_id: int
    year: int
    month: int
    version: int
    created_at: datetime
    created_by_id: int | None


@dataclass(frozen=True)
class ArchiveEntry:
    """Archivierte Version mit Namen für Übersichten (Systembereich)."""

    version: ArchivedVersion
    tenant_id: int
    tenant_name: str
    assistant_name: str


@dataclass(frozen=True)
class ArchivedDocument:
    content: bytes
    file_name: str


#: DOS-05: Varianten mit eigenem PDF im Archiv
VARIANTS = ("dossier", "assistant", "disability_insurance")


@dataclass(frozen=True)
class OwnDocument:
    """DOS-07: letzte Version eines freigegebenen Monats einer eigenen Anstellung der Assistenzperson."""

    version_id: int
    employment_id: int
    tenant_name: str
    year: int
    month: int
    version: int
    created_at: datetime

    @property
    def month_label(self) -> str:
        return format_month_label(self.year, self.month)


@dataclass(frozen=True)
class ApprovedStatement:
    """AUS-01, IVR-05: neueste Version eines freigegebenen Monats mit Snapshot (Auswertungen der Verwaltung)."""

    employment_id: int
    assistant_name: str
    year: int
    month: int
    version: int
    snapshot: dict
    version_id: int = 0


def _own_document(a: db_payroll.PayrollStatement) -> OwnDocument:
    m = a.month
    return OwnDocument(a.pk, m.employment_id, str(m.employment.insured_person), m.year, m.month, a.version,
                       a.created_at)


class ArchiveAccess:
    def __init__(self, context: Context):
        self.context = context

    def _require_employment(self, employment_id: int) -> None:
        tenant_id = db_master.Employment.objects.filter(pk=employment_id).values_list("insured_person_id", flat=True).first()
        scope = self.context.get_administered_scope()
        if tenant_id is None or tenant_id not in scope or (
                self.context.tenant_id is not None and tenant_id != self.context.tenant_id):
            raise NotFound

    def _versions(self, employment_id: int, year: int, month: int):
        self._require_employment(employment_id)
        return db_payroll.PayrollStatement.objects.filter(month__employment_id=employment_id, month__year=year, month__month=month)

    def list_versions(self, employment_id: int, year: int, month: int) -> list[ArchivedVersion]:
        """Alle Versionen des Monats, neueste zuerst."""
        return [ArchivedVersion(a.pk, employment_id, year, month, a.version, a.created_at, a.created_by_id)
                for a in self._versions(employment_id, year, month).order_by("-version")]

    def list_archive(self, limit: int = 200) -> list[ArchiveEntry]:
        """Alle Versionen der verwalteten Mandanten, neueste zuerst (Systemadministrator: die freigeschalteten, SEC-07)."""
        qs = db_payroll.PayrollStatement.objects.select_related("month__employment__assistant", "month__employment__insured_person")
        qs = qs.filter(month__employment__insured_person_id__in=self.context.get_administered_scope())
        entries = []
        for a in qs.order_by("-created_at", "-pk")[:limit]:
            m = a.month
            entries.append(ArchiveEntry(
                ArchivedVersion(a.pk, m.employment_id, m.year, m.month, a.version, a.created_at, a.created_by_id),
                m.employment.insured_person_id, str(m.employment.insured_person), str(m.employment.assistant)))
        return entries

    def get_next_version_number(self, employment_id: int, year: int, month: int) -> int:
        latest = self._versions(employment_id, year, month).order_by("-version").values_list("version", flat=True)
        return (latest.first() or 0) + 1

    def _version(self, version_id: int) -> db_payroll.PayrollStatement:
        a = db_payroll.PayrollStatement.objects.select_related("month").filter(pk=version_id).first()
        if a is None:
            raise NotFound
        self._require_employment(a.month.employment_id)
        return a

    def get_version(self, version_id: int) -> ArchivedVersion:
        a = self._version(version_id)
        m = a.month
        return ArchivedVersion(a.pk, m.employment_id, m.year, m.month, a.version, a.created_at, a.created_by_id)

    def get_snapshot(self, version_id: int) -> tuple[ArchivedVersion, dict]:
        return self.get_version(version_id), self._version(version_id).snapshot

    def list_approved_statements(self, year: int) -> list[ApprovedStatement]:
        """AUS-01, IVR-05: je freigegebenem Monat des Jahres die neueste Version, alle Anstellungen des Mandanten
        im Kontext; nur mit Verwaltungsrecht (sonst leer)."""
        tenant_id = self.context.tenant_id
        if tenant_id is None or tenant_id not in self.context.get_administered_scope():
            return []
        qs = (db_payroll.PayrollStatement.objects.select_related("month__employment__assistant")
              .filter(month__employment__insured_person_id=tenant_id, month__year=year,
                      month__status=db_recording.PayrollMonth.APPROVED)
              .order_by("month__employment_id", "month__month", "-version"))
        seen, result = set(), []
        for a in qs:
            if a.month_id not in seen:
                seen.add(a.month_id)
                m = a.month
                result.append(ApprovedStatement(m.employment_id, str(m.employment.assistant), m.year, m.month,
                                                a.version, a.snapshot, a.pk))
        return result

    def _own_latest(self):
        """DOS-07: je freigegebenem Monat der eigenen Anstellungen die neueste Version."""
        qs = (db_payroll.PayrollStatement.objects.select_related("month__employment__insured_person")
              .filter(month__employment_id__in=self.context.employment_ids,
                      month__status=db_recording.PayrollMonth.APPROVED)
              .order_by("-month__year", "-month__month", "month__employment_id", "-version"))
        seen, result = set(), []
        for a in qs:
            key = a.month_id
            if key not in seen:
                seen.add(key)
                result.append(a)
        return result

    def list_own_documents(self) -> list[OwnDocument]:
        return [_own_document(a) for a in self._own_latest()]

    def open_own_document(self, version_id: int) -> tuple[OwnDocument, bytes, dict]:
        """DOS-07: PDF «Assistenzperson» (Rapport und Lohnabrechnung) der eigenen, neuesten Version; sonst `NotFound`."""
        for doc in self.list_own_documents():
            if doc.version_id == version_id:
                a = db_payroll.PayrollStatement.objects.get(pk=version_id)
                with a.pdf_assistant.open("rb") as f:
                    return doc, f.read(), a.snapshot
        raise NotFound

    def open_own_documents(self) -> list[tuple[OwnDocument, bytes, dict]]:
        """DOS-10: alle eigenen Dokumente wie `list_own_documents`, mit PDF «Assistenzperson» und Snapshot."""
        result = []
        for a in self._own_latest():
            with a.pdf_assistant.open("rb") as f:
                result.append((_own_document(a), f.read(), a.snapshot))
        return result

    def open_document(self, version_id: int, variant: str) -> bytes:
        """PDF einer archivierten Version (DOS-06); fremde Versionen gibt es nicht (MAN-14)."""
        if variant not in VARIANTS:
            raise NotFound
        self.get_snapshot(version_id)
        with getattr(db_payroll.PayrollStatement.objects.get(pk=version_id), f"pdf_{variant}").open("rb") as f:
            return f.read()

    def store_version(self, employment_id: int, year: int, month: int, snapshot: dict,
                      documents: dict[str, tuple[str, bytes]]) -> ArchivedVersion:
        """Neue, unveränderliche Version mit Snapshot und PDFs (Variante → (Dateiname, Inhalt))."""
        version = self.get_next_version_number(employment_id, year, month)
        m, _ = db_recording.PayrollMonth.objects.get_or_create(employment_id=employment_id, year=year, month=month)
        a = db_payroll.PayrollStatement(month=m, version=version, created_by_id=self.context.user_id, snapshot=snapshot)
        for variant in VARIANTS:
            name, content = documents[variant]
            getattr(a, f"pdf_{variant}").save(name, ContentFile(content), save=False)
        a.save()
        return ArchivedVersion(a.pk, employment_id, year, month, version, a.created_at, a.created_by_id)
