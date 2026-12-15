"""Legt Dummy-Daten zum Ausprobieren an (keine Echtdaten, SEC-05).

Werte aus der ODS-Referenz: Ansätze 2022–2026, BV-Quartalsbeiträge, Einsätze November 2026.

NFA-07 Client `cli`: alles über die Manager, mit denselben Regeln wie in der Oberfläche. Der Systemadministrator
legt den Mandanten an und ordnet die erste Verwaltung zu (SEC-07); Stammdaten und HE erfasst diese Verwaltung,
die Einsätze erfasst und reicht die Assistenzperson selbst ein. Besteht der
Beispiel-Mandant schon, bleibt alles unverändert (nur das Admin-Passwort wird auf Wunsch neu gesetzt).
"""

from datetime import date
from decimal import Decimal as D

from django.core.management.base import BaseCommand
from django.db import transaction

from managers.helplessness_allowance import HelplessnessAllowanceManager, StayInput
from managers.operations import OperationsManager
from managers.planning import PlanningManager
from managers.shift import ShiftInput, ShiftManager
from managers.tenant import AssignmentInput, AssistantInput, RelativeInput, TenantInput, TenantManager
from utilities.security import Context

TENANT = TenantInput(first_name="Lena", last_name="Beispiel")
ASSISTANT = AssistantInput(first_name="Marta", last_name="Muster", email="marta.muster@example.ch",
                           street="Musterweg 2a", postcode_city="8200 Schaffhausen", ahv_number="756.9999.0000.33",
                           iban="CH00 0000 0000 0000 0000 0", night_shifts=True)
RELATIVE = RelativeInput(first_name="Max", last_name="Beispiel", email="eltern@example.ch")
#: SEC-07 f): erste Verwaltung des Beispiel-Mandanten, vom Systemadministrator zugeordnet
ADMINISTRATION = RelativeInput(first_name="Anna", last_name="Beispiel", email="verwaltung@example.ch")

# November 2026 aus der ODS: (Tag, Stunden, Nacht)
NOVEMBER_2026 = [
    (2, "0", True), (3, "1.5", True), (4, "1.25", False), (8, "0", True), (9, "1.5", True), (10, "1.5", True),
    (11, "1.25", False), (15, "0", True), (16, "1.5", True), (16, "4.5", False), (17, "1.25", True),
    (17, "4", False), (18, "1.5", False), (22, "0", True), (23, "1.5", True), (24, "0", True), (25, "1.25", False),
    (30, "0", True),
]
BV = {(2022, 3): "251.73", (2022, 4): "263.43", (2023, 1): "195.48", (2023, 2): "195.48", (2023, 3): "195.48",
      (2023, 4): "195.48", (2024, 1): "115.76", (2024, 2): "115.76", (2024, 3): "115.76", (2024, 4): "115.76",
      (2025, 1): "0", (2025, 2): "0", (2025, 3): "0", (2025, 4): "0",
      (2026, 1): "99.30", (2026, 2): "99.30", (2026, 3): "99.30"}
#: STA-05: IV-Ansätze (gültig ab, Stunde Standard, Stunde besondere Qualifikation, Nacht)
DI_RATES = [(date(2022, 1, 1), "33.50", "50.20", "160.00"),
            (date(2023, 1, 1), "34.30", "51.45", "164.35"),
            (date(2025, 1, 1), "35.30", "52.95", "169.10")]


#: PLA-05: Schulferien der Beispieldaten (Dummy-Daten im ICS-Format, ganztägig; DTEND = Tag nach dem letzten)
SAMPLE_HOLIDAYS = "\r\n".join([
    "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//IV-Assistenz//Beispieldaten//DE",
    *[line for summary, start, end in [
        ("Herbstferien", "20261003", "20261019"), ("Weihnachtsferien", "20261219", "20270104"),
        ("Sportferien", "20270206", "20270222"), ("Frühlingsferien", "20270417", "20270503"),
        ("Auffahrt", "20270506", "20270507"), ("Sommerferien", "20270710", "20270816")]
      for line in ("BEGIN:VEVENT", f"SUMMARY:{summary}", f"DTSTART;VALUE=DATE:{start}", f"DTEND;VALUE=DATE:{end}",
                   "END:VEVENT")],
    "END:VCALENDAR"])


class Command(BaseCommand):
    help = "Dummy-Daten zum Ausprobieren anlegen"

    def add_arguments(self, parser):
        parser.add_argument("--admin-passwort", default=None)

    @transaction.atomic
    def handle(self, *args, **opts):
        admin, password = OperationsManager.set_up_system_administrator("admin", "admin@example.ch",
                                                                        opts["admin_passwort"])
        if password is not None:
            self.stdout.write(f"Admin: Benutzer 'admin', Passwort '{password}'")
        system = TenantManager(admin)
        if any((t.first_name, t.last_name) == (TENANT.first_name, TENANT.last_name)
               for t in (x.tenant for x in system.show_system().tenants)):
            self.stdout.write("Beispieldaten sind bereits vorhanden.")
            return
        self._create_di_rates(system)
        # MAN-01: Mandant = betreute Person, mit eigenem Arbeitgeber und eigenen Beitragssätzen
        tenant_id = system.create_tenant(TENANT)
        system.assign_first_administration(tenant_id, ADMINISTRATION, "parent")
        tenant = OperationsManager.log_in_for_operations(ADMINISTRATION.email).for_tenant(tenant_id)
        administration = TenantManager(tenant)
        administration.save_master_data("insured_person", None, {
            "legal_representative": "Beispiel Max", "iban": "CH00 0000 0000 0000 0000 0",
            "decision_number": "HE-0000-1"})
        administration.save_master_data("employer", None, {
            "first_name": "Max", "name": "Beispiel", "street": "Musterstrasse 1", "postcode_city": "8000 Zürich",
            "place_of_issue": "Zürich"})
        employment_id = administration.create_assistant(ASSISTANT)  # MAN-03, mit Login (STA-02)
        self._create_wage_basis(administration, employment_id)
        self._record_november(employment_id)
        self._create_helplessness_allowance(administration, tenant)
        # PLA-01: einige geplante Nachtwachen im Januar 2027 (jeden Freitag)
        PlanningManager(tenant).plan_month(2027, 1, {date(2027, 1, d): employment_id for d in (1, 8, 15, 22, 29)})
        # PLA-05: Dummy-Ferien ohne Kalenderabruf
        PlanningManager(tenant).import_holidays(SAMPLE_HOLIDAYS)
        self.stdout.write(self.style.SUCCESS("Beispieldaten angelegt (Marta Muster, November 2026 eingereicht; "
                                             "HE: Lena Beispiel, Login eltern@example.ch; Verwaltung "
                                             "verwaltung@example.ch)."))

    @staticmethod
    def _create_di_rates(system: TenantManager) -> None:
        """STA-05: global; bereits erfasste Daten bleiben unverändert."""
        existing = {r.valid_from for r in system.list_di_rates()}
        for valid_from, standard, special, night in DI_RATES:
            if valid_from not in existing:
                system.save_master_data("disability_insurance_rates", None, {
                    "valid_from": valid_from, "hour_standard": D(standard), "hour_special": D(special),
                    "night": D(night)})

    @staticmethod
    def _create_wage_basis(administration: TenantManager, employment_id: int) -> None:
        """STA-03/04, BER-*: Vertragsansätze, Beitragssätze, Kostenaufteilung, BV und Akonto."""
        def save(kind, values):
            administration.save_master_data(kind, None, values, employment_id)

        save("wage_rate", {"valid_from": date(2022, 7, 1), "night_rate": D("120")})
        save("wage_rate", {"valid_from": date(2025, 1, 1), "night_rate": D("125")})
        administration.save_master_data("contribution_rates", None, {"valid_from": date(2022, 7, 1)})
        save("cost_split", {"valid_from": date(2022, 7, 1)})  # Standard gemäss Vertrag
        for (year, quarter), amount in BV.items():
            save("occupational_pension", {"year": year, "quarter": quarter, "amount": D(amount)})
        for year in range(2022, 2027):
            save("provisional_annual_wage", {"year": year, "annual_wage": D("33458")})

    @staticmethod
    def _record_november(employment_id: int) -> None:
        """ERF-02 bis ERF-07: Die Assistenzperson erfasst den November 2026 und reicht ihn ein."""
        shifts = ShiftManager(OperationsManager.log_in_for_operations(ASSISTANT.email))
        for day, hours, night in NOVEMBER_2026:
            shifts.record_shift(employment_id, ShiftInput(date(2026, 11, day), D(hours), night))
        shifts.submit_month(employment_id, 2026, 11, confirmed=True)

    @staticmethod
    def _create_helplessness_allowance(administration: TenantManager, tenant: Context) -> None:
        """HE-*: Dummy-Ansätze (151.20 pro Nacht wie im Formularbeispiel), Eltern ohne Verwaltungsrecht."""
        administration.save_master_data("helplessness_allowance_rate", None, {
            "valid_from": date(2025, 1, 1), "degree": "severe", "intensive_care": "8", "ha_per_night": D("67.20"),
            "ics_per_night": D("84.00")})
        administration.create_relative(RELATIVE, AssignmentInput(relationship="parent", administration=False))
        hospital = administration.save_master_data("location", None, {"name": "Spital", "category": "hospital"})
        school = administration.save_master_data("location", None, {"name": "Sonderschule (Internat)",
                                                               "category": "no_allowance"})
        stays = HelplessnessAllowanceManager(tenant)
        # Spital mit Bestätigung (wird vergütet), Sonderschule ohne Entschädigung (nur Kontrollblatt)
        for location_id, start, end, remark, confirmed in [
                (hospital, date(2026, 10, 13), date(2026, 10, 16), "Kontrolle", True),
                (school, date(2026, 11, 2), date(2026, 11, 5), "Internatswoche", False),
                (school, date(2026, 11, 16), date(2026, 11, 19), "Internatswoche", False)]:
            stays.record_stay(StayInput(location_id, start, end, remark, confirmed))
