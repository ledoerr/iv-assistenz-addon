"""PLA-05: Schulferien aller Mandanten mit Ferienkalender neu laden, für den regelmässigen Abruf (Cron bzw. Add-on).

`manage.py ferien_laden` lädt jeden Kalender; mit `--faellig` nur jene, deren letzter Abruf 24 Stunden zurückliegt.
Ein Fehler lässt die bisher geladenen Ferien stehen und erscheint in den Einstellungen des Mandanten.
"""

from django.core.management.base import BaseCommand

from managers.operations import OperationsManager
from managers.planning import PlanningManager


class Command(BaseCommand):
    help = "Schulferien aus den Ferienkalendern der Mandanten laden"

    def add_arguments(self, parser):
        parser.add_argument("--faellig", action="store_true", help="nur Kalender, deren letzter Abruf 24 h zurückliegt")

    def handle(self, *args, **opts):
        loaded = failed = 0
        for context in OperationsManager.list_holiday_refresh_contexts():
            result = PlanningManager(context).refresh_holidays(if_due=opts["faellig"])
            loaded += result is True
            failed += result is False
        self.stdout.write(f"Ferienkalender: {loaded} geladen, {failed} mit Fehler.")
