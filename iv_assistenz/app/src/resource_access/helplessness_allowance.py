"""NFA-07 HelplessnessAllowanceAccess: Aufenthalte, Orte, HE-Ansätze und eingereichte Quartale (Versionen,
HE-08, HE-12) eines Mandanten (HE-*).

Der Zugriff gilt immer für den Mandanten des Kontexts (`context.tenant_id`). Aufenthalte und Orte sehen
Verwaltung und zugeordnete Angehörige (HE-05); Ansätze und Beträge nur die Verwaltung (MAN-04).
Die Sperre nach dem Einreichen (HE-08) prüft der Manager; die Datenregeln eines Aufenthalts (mindestens eine
Nacht, Ort des Mandanten, keine Überschneidung) prüft das Modell beim Speichern.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from storage.helplessness_allowance import models as db_ha
from utilities.errors import InvalidInput, NotFound, RuleViolation
from utilities.security import Context


@dataclass(frozen=True)
class Location:
    id: int
    name: str
    category: str  # Formular-Kategorie: "home" | "hospital" | "no_allowance" | "care_home" | "institution"
    default: bool
    active: bool
    category_label: str = ""
    abbreviation: str = ""  # PLA-08


@dataclass(frozen=True)
class Stay:
    id: int
    location_id: int
    location_name: str
    start: date  # erste Nacht
    end: date  # Morgen nach der letzten Nacht (exklusiv)
    remark: str
    #: Spital: Anwesenheit der Eltern notwendig, Bestätigung liegt vor (HE-04)
    parents_presence_confirmed: bool = False
    location_category: str = ""

    @property
    def nights(self) -> int:
        return (self.end - self.start).days


@dataclass(frozen=True)
class StayData:
    location_id: int
    start: date
    end: date
    remark: str = ""
    parents_presence_confirmed: bool = False


@dataclass(frozen=True)
class HelplessnessAllowanceRate:
    valid_from: date
    degree: str
    degree_label: str
    intensive_care: str
    intensive_care_label: str
    ha_per_night: Decimal
    ics_per_night: Decimal
    id: int | None = None
    institution_per_night: Decimal | None = None


@dataclass(frozen=True)
class QuarterStatus:
    """Stand eines Quartals aus seiner letzten Version (HE-08, HE-12)."""

    year: int
    quarter: int
    #: Datum der gültigen Einreichung; None, solange nicht eingereicht oder zur Korrektur geöffnet
    submitted_on: date | None
    #: Beträge der letzten Version, nur für die Verwaltung, sonst None
    amount_submitted: Decimal | None = None
    amount_received: Decimal | None = None
    remark: str = ""
    #: Nummer der letzten Version (0 = nie eingereicht)
    version: int = 0
    #: letzte Version zur Korrektur geöffnet
    reopened: bool = False

    @property
    def submitted(self) -> bool:
        return self.submitted_on is not None

    @property
    def difference(self) -> Decimal | None:
        if self.amount_submitted is None or self.amount_received is None:
            return None
        return self.amount_received - self.amount_submitted


@dataclass(frozen=True)
class QuarterVersion:
    """HE-12: eingereichte Version eines Quartals (nur Verwaltung)."""

    id: int
    year: int
    quarter: int
    version: int
    submitted_on: date
    amount_submitted: Decimal
    amount_received: Decimal | None
    remark: str
    created_at: datetime
    created_by_id: int | None
    reopened_at: datetime | None = None
    reopen_reason: str = ""
    #: Kontrollblatt archiviert (fehlt bei Quartalen, die vor der Versionierung eingereicht wurden)
    has_document: bool = True

    @property
    def difference(self) -> Decimal | None:
        if self.amount_received is None:
            return None
        return self.amount_received - self.amount_submitted


@dataclass(frozen=True)
class CalculationBasis:
    """Grundlagen der Quartalsberechnung (HE-06). Die Ansätze sind auch für Angehörige dabei, weil die
    Berechnung der Nächte sie braucht; Beträge gibt erst der Manager weiter, und nur an die Verwaltung (MAN-04)."""

    stays: list[Stay]
    #: alle Orte des Mandanten und der Standardort (`default`)
    locations: list[Location]
    rates: list[HelplessnessAllowanceRate]


def _location(o: db_ha.Location) -> Location:
    return Location(o.pk, o.name, o.category, o.standard, o.active, o.get_category_display(), o.abbreviation)


def _stay(a: db_ha.Stay) -> Stay:
    return Stay(a.pk, a.location_id, a.location.name, a.start, a.end, a.remark, a.parents_presence_confirmed,
                a.location.category)


def _rate(a: db_ha.HelplessnessAllowanceRate) -> HelplessnessAllowanceRate:
    return HelplessnessAllowanceRate(a.valid_from, a.degree, a.get_degree_display(), a.intensive_care,
                                     a.get_intensive_care_display(), a.ha_per_night, a.ics_per_night, a.pk,
                                     a.institution_per_night)


def to_invalid_input(e: ValidationError) -> InvalidInput:
    """Prüfmeldungen des Modells als Fehler mit Feldern (`None` = ganzes Formular)."""
    fields = {"location": "location_id", "start": "start", "end": "end", "remark": "remark",
              "parents_presence_confirmed": "parents_presence_confirmed"}
    return InvalidInput({fields.get(k) if k != "__all__" else None: v for k, v in e.message_dict.items()})


def find_stay_tenant(context: Context, stay_id: int) -> int:
    """Mandant eines Aufenthalts, den der Kontext lesen darf (Adresse /he/aufenthalt/<id>/); sonst `NotFound`."""
    qs = db_ha.Stay.objects.filter(pk=stay_id)
    qs = qs.filter(insured_person_id__in=context.list_readable_tenant_ids())
    tenant_id = qs.values_list("insured_person_id", flat=True).first()
    if tenant_id is None:
        raise NotFound
    return tenant_id


class HelplessnessAllowanceAccess:
    def __init__(self, context: Context):
        if not context.can_record_stays(context.tenant_id):
            raise NotFound
        self.context = context
        self.tenant_id = context.tenant_id

    # --- Lesen -----------------------------------------------------------------------------------

    def _stays(self, start: date | None, end: date | None):
        qs = db_ha.Stay.objects.filter(insured_person_id=self.tenant_id).select_related("location")
        if end is not None:
            qs = qs.filter(start__lt=end)
        if start is not None:
            qs = qs.filter(end__gt=start)
        return qs

    def list_stays(self, start: date | None = None, end: date | None = None) -> list[Stay]:
        """Aufenthalte mit mindestens einer Nacht im Zeitraum [start, end), neueste zuerst."""
        return [_stay(a) for a in self._stays(start, end).order_by("-start")]

    def get_stay(self, stay_id: int) -> Stay:
        a = self._stays(None, None).filter(pk=stay_id).first()
        if a is None:
            raise NotFound
        return _stay(a)

    def list_locations(self, active_only: bool = False) -> list[Location]:
        """Standardort («Zu Hause») zuerst, dann die Orte des Mandanten."""
        qs = db_ha.Location.objects.filter(insured_person_id=self.tenant_id)
        if active_only:
            qs = qs.filter(active=True)
        return [_location(db_ha.Location.get_default_location())] + [_location(o) for o in qs.order_by("name")]

    def list_rates(self) -> list[HelplessnessAllowanceRate]:
        self.context.require_administration()
        return [_rate(a) for a in db_ha.HelplessnessAllowanceRate.objects.filter(insured_person_id=self.tenant_id).order_by("valid_from")]

    def load_calculation_basis(self, start: date, end: date) -> CalculationBasis:
        return CalculationBasis(
            [_stay(a) for a in self._stays(start, end)], self.list_locations(),
            [_rate(a) for a in db_ha.HelplessnessAllowanceRate.objects.filter(insured_person_id=self.tenant_id).order_by("valid_from")])

    def _versions(self, year: int, quarter: int):
        return db_ha.QuarterSubmission.objects.filter(insured_person_id=self.tenant_id, year=year, quarter=quarter)

    def get_quarter_status(self, year: int, quarter: int) -> QuarterStatus:
        latest = self._versions(year, quarter).order_by("-version").first()
        return self._status(year, quarter, latest)

    def _status(self, year: int, quarter: int, latest: db_ha.QuarterSubmission | None) -> QuarterStatus:
        if latest is None:
            return QuarterStatus(year, quarter, None)
        reopened = latest.reopened_at is not None
        submitted_on = None if reopened else latest.submitted_on
        if not self.context.can_administer(self.tenant_id):
            return QuarterStatus(year, quarter, submitted_on, version=latest.version, reopened=reopened)
        return QuarterStatus(year, quarter, submitted_on, latest.amount_submitted, latest.amount_received,
                             latest.remark, latest.version, reopened)

    def list_submitted_quarters(self) -> set[tuple[int, int]]:
        return db_ha.QuarterSubmission.list_submitted(self.tenant_id)

    def list_quarter_versions(self, year: int, quarter: int) -> list[QuarterVersion]:
        """HE-12: alle Versionen des Quartals, neueste zuerst (nur Verwaltung)."""
        self.context.require_administration()
        return [_version(v) for v in self._versions(year, quarter).order_by("-version")]

    def _get_version(self, version_id: int) -> db_ha.QuarterSubmission:
        self.context.require_administration()
        v = db_ha.QuarterSubmission.objects.filter(pk=version_id, insured_person_id=self.tenant_id).first()
        if v is None:
            raise NotFound
        return v

    def get_quarter_version(self, version_id: int) -> tuple[QuarterVersion, dict]:
        """Version mit Snapshot; fremde Versionen gibt es nicht (MAN-14)."""
        v = self._get_version(version_id)
        return _version(v), v.snapshot

    def open_quarter_document(self, version_id: int) -> bytes:
        """Archiviertes Kontrollblatt einer Version (HE-12)."""
        v = self._get_version(version_id)
        if not v.pdf_control_sheet:
            raise NotFound
        with v.pdf_control_sheet.open("rb") as f:
            return f.read()

    # --- Schreiben -------------------------------------------------------------------------------

    def _save_stay(self, a: db_ha.Stay, data: StayData) -> int:
        a.location_id, a.start, a.end, a.remark = data.location_id, data.start, data.end, data.remark
        a.parents_presence_confirmed = data.parents_presence_confirmed
        if not db_ha.Location.objects.filter(pk=data.location_id).exists():
            raise InvalidInput({"location_id": ["Unbekannter Ort."]})
        try:
            a.full_clean(exclude=["recorded_by"])
        except ValidationError as e:
            raise to_invalid_input(e)
        a.save()
        return a.pk

    def record_stay(self, data: StayData) -> int:
        return self._save_stay(db_ha.Stay(insured_person_id=self.tenant_id, recorded_by_id=self.context.user_id),
                               data)

    def update_stay(self, stay_id: int, data: StayData) -> None:
        self.get_stay(stay_id)
        self._save_stay(db_ha.Stay.objects.get(pk=stay_id), data)

    def delete_stay(self, stay_id: int) -> None:
        self.get_stay(stay_id)
        db_ha.Stay.objects.filter(pk=stay_id).delete()

    def replace_stays(self, delete_ids: list[int], new: list[StayData]) -> None:
        """HE-10: Aufenthalte in einem Schritt ersetzen (Monatsmaske); alles oder nichts."""
        for stay_id in delete_ids:
            self.get_stay(stay_id)
        with transaction.atomic():
            db_ha.Stay.objects.filter(pk__in=delete_ids, insured_person_id=self.tenant_id).delete()
            for data in new:
                self.record_stay(data)

    def store_quarter_version(self, year: int, quarter: int, submitted_on: date, amount_submitted: Decimal,
                              snapshot: dict, document: tuple[str, bytes]) -> QuarterVersion:
        """HE-12: neue, unveränderliche Version (Einreichen); nur, wenn keine gültige Version besteht."""
        self.context.require_administration()
        with transaction.atomic():
            versions = self._versions(year, quarter).select_for_update()
            if versions.filter(reopened_at__isnull=True).exists():
                raise RuleViolation("Das Quartal ist bereits eingereicht.")
            latest = versions.order_by("-version").values_list("version", flat=True).first() or 0
            v = db_ha.QuarterSubmission(
                insured_person_id=self.tenant_id, year=year, quarter=quarter, version=latest + 1,
                submitted_on=submitted_on, amount_submitted=amount_submitted, snapshot=snapshot,
                created_by_id=self.context.user_id)
            name, content = document
            v.pdf_control_sheet.save(name, ContentFile(content), save=False)
            v.save()
        return _version(v)

    def reopen_quarter(self, year: int, quarter: int, reason: str) -> QuarterVersion:
        """HE-12: gültige Version zur Korrektur öffnen; sie bleibt im Archiv."""
        self.context.require_administration()
        with transaction.atomic():
            v = self._versions(year, quarter).select_for_update().filter(reopened_at__isnull=True).first()
            if v is None:
                raise RuleViolation("Das Quartal ist nicht eingereicht.")
            v.reopened_at, v.reopened_by_id, v.reopen_reason = timezone.now(), self.context.user_id, reason
            v.save(update_fields=["reopened_at", "reopened_by", "reopen_reason"])
        return _version(v)

    def save_amount_received(self, version_id: int, amount_received: Decimal | None, remark: str) -> None:
        """HE-08: erhaltener Betrag und Bemerkung einer Version; der Rest der Version bleibt unverändert."""
        v = self._get_version(version_id)
        v.amount_received, v.remark = amount_received, remark
        v.save(update_fields=["amount_received", "remark"])

    # --- Stand für die Pendenzen (MAN-12) -----------------------------------------------------------

    def list_quarter_statuses(self) -> list[QuarterStatus]:
        """Stand aller Quartale mit mindestens einer Version (letzte Version zählt)."""
        self.context.require_administration()
        latest: dict[tuple[int, int], db_ha.QuarterSubmission] = {}
        for v in db_ha.QuarterSubmission.objects.filter(insured_person_id=self.tenant_id).order_by("version"):
            latest[(v.year, v.quarter)] = v
        return [self._status(year, quarter, v) for (year, quarter), v in latest.items()]

    def has_rate_on(self, day: date) -> bool:
        return db_ha.HelplessnessAllowanceRate.objects.filter(insured_person_id=self.tenant_id).get_valid_on(day) is not None


def _version(v: db_ha.QuarterSubmission) -> QuarterVersion:
    return QuarterVersion(v.pk, v.year, v.quarter, v.version, v.submitted_on, v.amount_submitted, v.amount_received,
                          v.remark, v.created_at, v.created_by_id, v.reopened_at, v.reopen_reason,
                          bool(v.pdf_control_sheet))
