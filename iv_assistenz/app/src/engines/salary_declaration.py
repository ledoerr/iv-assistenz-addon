"""AUS-02: Lohnausweise als XML zum Hochladen in eLohnausweis SSK (Schema «SalaryDeclarationElohnOnline», öffentlich
bei elohnausweis-ssk.ch), ohne Django.

Abgebildet ist nur, was die App kennt: Arbeitgeber (Name, Adresse), pro Assistenzperson Sprache, AHV-Nr.,
Name, Geburtsdatum (falls erfasst), Adresse und Lohnausweis mit Zeitraum, Jahr, Ziffer 1 (Income), 8 (GrossIncome),
9 (AHV-ALV-NBUV-AVS-AC-AANP-Contribution), 10.1 (BVG-LPP-Contribution/Regular) und 11 (NetIncome) in ganzen Franken.
Die Reihenfolge der Elemente folgt dem Schema (xs:sequence), ausser beim Geburtsdatum: Es steht wie im Export von
eLohnausweis SSK direkt nach der Sprache (geprüft 15.12.2026 an einer Datei, die das Programm wieder einliest).
Telefon des Arbeitgebers (CompanyDescription/PhoneNumber) und Ansprechperson (GeneralSalaryDeclarationDescription/
ContactPerson mit Name und PhoneNumber, beide Pflicht im Schema) nur, wenn erfasst; sonst ergänzt man sie in
eLohnausweis SSK.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

NAMESPACE = "https://www.elohnausweis-ssk.ch/de/assets/documents/SalaryDeclarationElohnOnline.xsd"
SCHEMA_VERSION = "0.0"
#: AHV-Nr. wie im Schema (SV-AS-NumberType)
AHV_NUMBER = re.compile(r"756\.[0-9]{4}\.[0-9]{4}\.[0-9]{2}")
#: betriebsübliche Wochenarbeitszeit: Pflichtangabe des Schemas, Vorgabe von eLohnausweis SSK
WEEKLY_HOURS = "1.00"


@dataclass(frozen=True)
class Address:
    street: str
    postcode_city: str  # «8000 Zürich»

    @property
    def zip_code(self) -> str:
        return self._split()[0]

    @property
    def city(self) -> str:
        return self._split()[1]

    def _split(self) -> tuple[str, str]:
        """PLZ und Ort aus «8000 Zürich»; ohne führende Zahl steht alles im Ort."""
        text = " ".join(self.postcode_city.split())
        match = re.match(r"^(\d{4,5})\s+(.*)$", text)
        return (match.group(1), match.group(2)) if match else ("", text)


@dataclass(frozen=True)
class CertificateEntry:
    """Ein Lohnausweis (Formular 11) einer Assistenzperson, Beträge in ganzen Franken."""

    first_name: str
    last_name: str
    ahv_number: str
    date_of_birth: date | None
    address: Address
    period_from: date
    period_to: date
    gross: Decimal  # Ziffer 1 und 8
    contributions: Decimal  # Ziffer 9
    occupational_pension: Decimal  # Ziffer 10.1
    net: Decimal  # Ziffer 11


@dataclass(frozen=True)
class CompanyEntry:
    name: str
    address: Address
    contact_person: str = ""
    phone: str = ""


def _franc(value: Decimal) -> str:
    return str(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _add(parent: ET.Element, tag: str, text: str | None = None, **attributes) -> ET.Element:
    element = ET.SubElement(parent, f"{{{NAMESPACE}}}{tag}", attributes)
    if text is not None:
        element.text = text
    return element


def _address(parent: ET.Element, address: Address, country: str | None = None) -> None:
    a = _add(parent, "Address")
    if address.street:
        _add(a, "Street", address.street)
    _add(a, "ZIP-Code", address.zip_code or "-")
    _add(a, "City", address.city or "-")
    if country:
        _add(a, "Country", country)


def build_salary_declaration(year: int, company: CompanyEntry, entries: list[CertificateEntry],
                             created: datetime) -> bytes:
    """XML für den Upload in eLohnausweis SSK; ``created`` wird in UTC angegeben. Ungültige AHV-Nr. → «unbekannt»."""
    if created.tzinfo is not None:
        created = created.astimezone(timezone.utc)
    ET.register_namespace("sd", NAMESPACE)
    root = ET.Element(f"{{{NAMESPACE}}}SalaryDeclaration", {"schemaVersion": SCHEMA_VERSION})
    c = _add(root, "Company")
    description = _add(c, "CompanyDescription")
    _add(description, "AddressPosition", "RIGHT")
    _add(_add(description, "Name"), "HR-RC-Name", company.name)
    _address(description, company.address)
    _add(_add(_add(description, "BUR-REE"), "CompanyWorkingTime", CompanyWorkingTimeID="#1"), "WeeklyHours",
         WEEKLY_HOURS)
    if company.phone:
        _add(description, "PhoneNumber", company.phone)
    staff = _add(c, "Staff")
    for e in entries:
        person = _add(staff, "Person")
        particulars = _add(person, "Particulars")
        _add(particulars, "Language", "de-CH")
        if e.date_of_birth:  # Reihenfolge wie der Export von eLohnausweis SSK (das Schema hätte es nach dem Vornamen)
            _add(particulars, "DateOfBirth", e.date_of_birth.isoformat())
        identification = _add(particulars, "Social-InsuranceIdentification")
        number = e.ahv_number.strip()
        if AHV_NUMBER.fullmatch(number):
            _add(identification, "SV-AS-Number", number)
        else:
            _add(identification, "unknown")
        _add(particulars, "Lastname", e.last_name)
        _add(particulars, "Firstname", e.first_name)
        _address(particulars, e.address, "Schweiz")
        _add(person, "Work")
        salary = _add(_add(person, "TaxSalaries"), "TaxSalary")
        _add(salary, "LohnausweisTyp", "LOHNAUSWEIS")
        period = _add(salary, "Period")
        _add(period, "from", e.period_from.isoformat())
        _add(period, "until", e.period_to.isoformat())
        _add(salary, "Year", str(year))
        _add(salary, "Income", _franc(e.gross))
        _add(salary, "GrossIncome", _franc(e.gross))
        _add(salary, "AHV-ALV-NBUV-AVS-AC-AANP-Contribution", _franc(e.contributions))
        if e.occupational_pension:
            _add(_add(salary, "BVG-LPP-Contribution"), "Regular", _franc(e.occupational_pension))
        _add(salary, "NetIncome", _franc(e.net))
    _add(c, "SalaryCounters")
    general = _add(root, "GeneralSalaryDeclarationDescription")
    _add(general, "CreationDate", created.strftime("%Y-%m-%dT%H:%M:%S.") + f"{created.microsecond // 1000:03d}Z")
    _add(general, "AccountingPeriod", str(year))
    if company.contact_person and company.phone:
        contact = _add(general, "ContactPerson")
        _add(contact, "Name", company.contact_person)
        _add(contact, "PhoneNumber", company.phone)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)
