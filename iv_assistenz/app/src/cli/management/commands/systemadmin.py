"""NFA-01, SEC-01: Systemadministrator beim Start des Add-ons anlegen, falls es ihn noch nicht gibt.

`manage.py systemadmin <benutzername> <e-mail>` legt das Login mit einem zufälligen Startpasswort an und gibt es
einmal aus; den zweiten Faktor richtet er bei der ersten Anmeldung innerhalb von 24 Stunden ein. Ein bestehender
Systemadministrator bleibt unverändert (Passwort neu setzen im Systembereich unter Konten › Passwort).
"""

from django.core.management.base import BaseCommand, CommandError

from managers.operations import OperationsManager
from utilities.errors import RuleViolation


class Command(BaseCommand):
    help = "Systemadministrator anlegen, falls es ihn noch nicht gibt"

    def add_arguments(self, parser):
        parser.add_argument("benutzername")
        parser.add_argument("email")

    def handle(self, *args, **opts):
        try:
            _, password = OperationsManager.set_up_system_administrator(opts["benutzername"], opts["email"])
        except RuleViolation as error:
            raise CommandError(str(error)) from error
        if password is None:
            self.stdout.write(f"Systemadministrator {opts['benutzername']} besteht bereits.")
        else:
            self.stdout.write(f"Systemadministrator {opts['benutzername']} angelegt, Startpasswort: {password}")
            self.stdout.write("Bei der ersten Anmeldung (innerhalb von 24 Stunden) den zweiten Faktor einrichten "
                              "und das Passwort ändern (Systembereich › Konten).")
