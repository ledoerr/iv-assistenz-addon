"""SEC-01: Notzugang, wenn der Systemadministrator die Authenticator-App verloren hat oder die Frist zum
Einrichten des zweiten Faktors abgelaufen ist.

Die nächste Anmeldung mit Passwort innerhalb von 24 Stunden richtet den zweiten Faktor neu ein; der Inhaber des
Kontos erhält eine E-Mail. Nur auf dem Server aufrufbar (`manage.py reset_second_factor <benutzername>`), also
mit Zugriff auf das System selbst.
"""

from django.core.management.base import BaseCommand, CommandError

from managers.operations import OperationsManager
from utilities.errors import RuleViolation


class Command(BaseCommand):
    help = "Zweiten Faktor eines Systemadministrators zurücksetzen (Neueinrichtung bei der nächsten Anmeldung)"

    def add_arguments(self, parser):
        parser.add_argument("benutzername")

    def handle(self, *args, **opts):
        try:
            OperationsManager.reset_second_factor_for_operations(opts["benutzername"])
        except RuleViolation as e:
            raise CommandError(str(e))
        self.stdout.write(self.style.SUCCESS(
            f"Zweiter Faktor von {opts['benutzername']} zurückgesetzt; die nächste Anmeldung innerhalb von "
            f"24 Stunden richtet ihn neu ein."))
