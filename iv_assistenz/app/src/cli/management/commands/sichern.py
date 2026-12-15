"""SEC-04: tägliche Sicherung mit Wiederherstellungstest (Cron bzw. Add-on).

`manage.py sichern` schreibt `backups/iv-assistenz-<Datum-Zeit>.zip` ins Datenverzeichnis (oder nach `--ziel`),
prüft sie mit einem Wiederherstellungstest und löscht Sicherungen, die älter als `--behalten` Tage sind.
`manage.py sichern --pruefen <datei>` prüft nur eine vorhandene Sicherung. Die erste Zeile der Ausgabe ist der
Pfad der Sicherung (für Skripte); Exit-Code 1, wenn der Test Befunde hat.
`manage.py sichern --wiederherstellen <datei>` prüft die Sicherung und packt sie in das Datenverzeichnis aus,
nur wenn es noch keine Datenbank gibt (Umzug des Add-ons, NFA-01).
"""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from managers.operations import OperationsManager
from utilities.errors import RuleViolation


class Command(BaseCommand):
    help = "Daten sichern und die Sicherung mit einem Wiederherstellungstest prüfen"

    def add_arguments(self, parser):
        parser.add_argument("--ziel", type=Path, help="Verzeichnis für die Sicherungen (Standard: <Daten>/backups)")
        parser.add_argument("--behalten", type=int, default=None, help="Tage, die Sicherungen liegen bleiben")
        parser.add_argument("--pruefen", type=Path, metavar="DATEI", help="nur diese Sicherung prüfen")
        parser.add_argument("--wiederherstellen", type=Path, metavar="DATEI",
                            help="Sicherung in das leere Datenverzeichnis wiederherstellen")

    def handle(self, *args, **opts):
        if opts["wiederherstellen"]:
            try:
                report = OperationsManager.restore_backup(opts["wiederherstellen"])
            except RuleViolation as e:
                raise CommandError(str(e))
            self.stdout.write(f"Wiederhergestellt: {report.path} ({report.rows} Zeilen, {report.files} archivierte Dateien)")
            return
        if opts["pruefen"]:
            report = OperationsManager.verify_backup(opts["pruefen"])
        else:
            extra = {} if opts["behalten"] is None else {"keep_days": opts["behalten"]}
            if extra.get("keep_days", 1) < 1:
                raise CommandError("--behalten: mindestens 1 Tag")
            report = OperationsManager.back_up_data(opts["ziel"], **extra)
        self.stdout.write(str(report.path))
        self.stdout.write(f"{report.size / 1_000_000:.1f} MB, {report.tables} Tabellen, {report.rows} Zeilen, "
                          f"{report.files} archivierte Dateien")
        if not report.ok:
            for problem in report.problems:
                self.stderr.write(f"Befund: {problem}")
            raise CommandError("Wiederherstellungstest fehlgeschlagen.")
        self.stdout.write("Wiederherstellungstest bestanden.")
