"""NFA-07 OperationsManager: Verben für den Betrieb auf dem Server (SEC-01, SEC-04, MAN-15, STA-05).

Nur der Client `cli` (Management-Commands) verwendet diesen Manager; ein Importvertrag in `pyproject.toml`
verbietet ihn den Web-Clients. Die Verben arbeiten ohne Anmeldung, denn wer `manage.py` aufruft, hat Zugriff
auf das System selbst. Der Manager ruft keinen anderen Manager auf.
"""

import secrets
from pathlib import Path

from engines import rules
from resource_access import account
from resource_access.backup import BackupAccess, BackupReport
from resource_access.planning import list_tenants_with_holiday_calendar
from utilities import clock, notification
from utilities.errors import RuleViolation
from utilities.security import Context, Role

#: Kontext des Betriebs für Zugriffe, die einen Systemadministrator verlangen
_OPERATIONS = Context(user_id=None, roles=frozenset({Role.SYSTEM_ADMINISTRATOR}))


class OperationsManager:
    @staticmethod
    def set_up_system_administrator(username: str, email: str,
                                    password: str | None = None) -> tuple[Context, str | None]:
        """Login des Systemadministrators anlegen (neu ohne `password`: zufälliges Passwort) bzw. das Passwort
        neu setzen. Ohne zweiten Faktor beginnt die Frist für seine Einrichtung (SEC-01).
        Liefert den Kontext und das gesetzte Passwort (None = unverändert)."""
        user_id, password = account.set_up_system_administrator(username, email, password,
                                                                initial_password=secrets.token_urlsafe(9))
        if account.get_second_factor(user_id) is None:
            account.reset_second_factor(_OPERATIONS, user_id,
                                        rules.calculate_second_factor_setup_deadline(clock.now()))
        return account.build_context_for_login(user_id), password

    @staticmethod
    def log_in_for_operations(email: str) -> Context:
        """Kontext eines aktiven Logins ohne Nachweis, etwa um Beispieldaten im Namen einer Assistenzperson
        zu erfassen."""
        login = account.find_active_login(email)
        if login is None:
            raise RuleViolation(f"Kein aktives Login mit der Adresse {email}.")
        return account.build_context_for_login(login.user_id)

    @staticmethod
    def reset_second_factor_for_operations(username: str) -> None:
        """Zweiten Faktor eines Systemadministrators zurücksetzen, z. B. nach Verlust des Handys; die nächste
        Anmeldung innerhalb von 24 Stunden richtet ihn neu ein. Der Inhaber erhält eine E-Mail."""
        user_id = account.find_system_administrator(username)
        if user_id is None:
            raise RuleViolation(f"Kein Systemadministrator mit dem Benutzernamen {username}.")
        account.reset_second_factor(_OPERATIONS, user_id, rules.calculate_second_factor_setup_deadline(clock.now()))
        entry = account.get_account(_OPERATIONS, user_id)
        notification.send_second_factor_notice(entry.email, entry.username, notification.SECOND_FACTOR_RESET)

    @staticmethod
    def back_up_data(folder: Path | None = None, keep_days: int = rules.BACKUP_KEEP_DAYS) -> BackupReport:
        """SEC-04: Sicherung schreiben, mit einem Wiederherstellungstest prüfen und ältere Sicherungen löschen.

        Eine Sicherung, die den Test nicht besteht, wird nicht gelöscht (zur Untersuchung) und löst kein
        Aufräumen aus; der Aufrufer meldet den Fehler (`manage.py sichern` endet dann mit Exit-Code 1)."""
        access = BackupAccess(_OPERATIONS, folder)
        path = access.create_backup(clock.local_now())
        report = access.verify_backup(path)
        if report.ok:
            access.delete_backups(rules.select_expired_backups(access.list_backups(), clock.today(), keep_days))
        return report

    @staticmethod
    def restore_backup(path: Path, target: Path | None = None) -> BackupReport:
        """SEC-04/NFA-01: Sicherung prüfen und in ein leeres Datenverzeichnis wiederherstellen (Umzug des Add-ons);
        eine vorhandene Datenbank bleibt unangetastet (RuleViolation)."""
        return BackupAccess(_OPERATIONS).restore_backup(path, target)

    @staticmethod
    def verify_backup(path: Path) -> BackupReport:
        """SEC-04: Wiederherstellungstest für eine vorhandene Sicherung (z. B. eine heruntergeladene Kopie)."""
        return BackupAccess(_OPERATIONS).verify_backup(path)

    @staticmethod
    def list_holiday_refresh_contexts() -> list[Context]:
        """PLA-05: je Mandant mit Ferienkalender ein Kontext für den regelmässigen Abruf (`manage.py ferien_laden`).

        Der Kontext gilt nur für diesen Mandanten und ist an keinen Login gebunden; wer `manage.py` aufruft, hat
        Zugriff auf das System selbst. Der Client ruft damit `PlanningManager.refresh_holidays` auf."""
        return [Context(user_id=None, administered_tenant_ids=frozenset({tenant_id}), tenant_id=tenant_id)
                for tenant_id in list_tenants_with_holiday_calendar(_OPERATIONS)]
