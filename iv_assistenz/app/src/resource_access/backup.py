"""NFA-07 BackupAccess: tägliche Sicherung mit Wiederherstellungstest (SEC-04).

Eine Sicherung ist eine ZIP-Datei im Verzeichnis `backups/` des Datenverzeichnisses:

- `iv_assistenz.sqlite3`: konsistente Kopie über die Backup-Schnittstelle von SQLite (auch im Betrieb),
- `archiv/…`: die archivierten PDFs (MEDIA_ROOT),
- `secret_key`: der Schlüssel der App, falls er als Datei vorliegt (sonst melden sich nach einer
  Wiederherstellung alle neu an),
- `manifest.json`: Zeilen pro Tabelle, angewendete Migrationen und SHA-256 jeder Datei.

Der Wiederherstellungstest (`verify_backup`) packt die Sicherung in ein temporäres Verzeichnis aus, prüft die
Prüfsummen, öffnet die Datenbank (`PRAGMA integrity_check`) und vergleicht Tabellen, Zeilen und Migrationen
mit dem Manifest sowie die Tabellen und Migrationen mit der laufenden Datenbank. Nur der Betrieb
(Systemadministrator-Kontext des OperationsManagers) darf sichern.
"""

import hashlib
import json
import sqlite3
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from django.conf import settings
from django.db import connection

from utilities.errors import RuleViolation
from utilities.security import Context

DATABASE_NAME = "iv_assistenz.sqlite3"
ARCHIVE_FOLDER = "archiv"
SECRET_KEY_NAME = "secret_key"
MANIFEST_NAME = "manifest.json"
PREFIX = "iv-assistenz-"
#: Dateiname: iv-assistenz-2026-12-15-021500.zip
STAMP_FORMAT = "%Y-%m-%d-%H%M%S"


@dataclass(frozen=True)
class BackupReport:
    """Ergebnis einer Sicherung bzw. ihres Wiederherstellungstests; `problems` leer = in Ordnung."""
    path: Path
    size: int
    tables: int
    rows: int
    files: int
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


#: SEC-04: vom Zeitplan des Add-ons geschrieben (addon/iv_assistenz/tasks.sh bzw. backup.sh), im Datenverzeichnis
SLOT_FILE = "backup-last-date"
STATUS_FILE = "backup-status.json"
#: SEC-04: Auftrag für eine Sicherung von Hand; die App legt ihn ab, der Zeitplan des Add-ons führt ihn aus
REQUEST_FILE = "backup-request"


@dataclass(frozen=True)
class BackupRun:
    """Letzter Lauf des Zeitplans laut backup-status.json. `state` running|ok|error; `stage` backup, upload,
    cleanup oder done (Schritt beim Fehler); `offsite` off|ok (Kopie nach Proton Drive geprüft); `trigger`
    schedule|manual (von Hand ausgelöst)."""
    state: str
    started: datetime | None
    finished: datetime | None
    stage: str
    file: str
    offsite: str
    trigger: str = "schedule"


@dataclass(frozen=True)
class BackupState:
    """SEC-04: Zeitplan und Stand der Sicherung zur Anzeige."""
    backup_time: str  # HH:MM, leer = kein Zeitplan (lokal ohne Add-on)
    last_slot: str  # Inhalt von backup-last-date: «JJJJ-MM-TT HH:MM» (bis 0.38 nur das Datum)
    offsite_folder: str  # Ordner in Proton Drive, leer = keine Kopie ausser Haus
    run: BackupRun | None
    local_count: int
    local_newest: datetime | None
    requested_at: datetime | None = None  # Sicherung von Hand angefordert, vom Zeitplan noch nicht übernommen


def _parse_time(value) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _describe(database: Path) -> tuple[dict[str, int], list[str]]:
    """Zeilen pro Tabelle und angewendete Migrationen («app.name») einer SQLite-Datei."""
    db = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        names = [r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        rows = {name: db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in names}
        migrations = [f"{a}.{n}" for a, n in db.execute("SELECT app, name FROM django_migrations ORDER BY app, name")] \
            if "django_migrations" in rows else []
        return rows, migrations
    finally:
        db.close()


class BackupAccess:
    def __init__(self, context: Context, folder: Path | None = None):
        context.require_system_administrator()
        self.context = context
        self.folder = Path(folder) if folder else Path(settings.DATA_DIR) / "backups"

    # --- Sichern -----------------------------------------------------------------------------------

    def create_backup(self, stamp: datetime) -> Path:
        """Sicherung schreiben (zuerst unter einem Zwischennamen, damit nie eine halbe Datei liegen bleibt)."""
        if connection.in_atomic_block:  # SQLite wartet sonst endlos auf die eigene, offene Transaktion
            raise RuleViolation("Die Datenbank lässt sich innerhalb einer Transaktion nicht sichern.")
        self.folder.mkdir(parents=True, exist_ok=True)
        target = self.folder / f"{PREFIX}{stamp.strftime(STAMP_FORMAT)}.zip"
        if target.exists():
            raise RuleViolation(f"Die Sicherung {target.name} gibt es schon.")
        partial = target.with_suffix(".zip.part")
        connection.ensure_connection()
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / DATABASE_NAME
            copy = sqlite3.connect(database)
            try:
                connection.connection.backup(copy)
            finally:
                copy.close()
            rows, migrations = _describe(database)
            files: dict[str, str] = {}
            with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as archive:
                data = database.read_bytes()
                files[DATABASE_NAME] = _sha256(data)
                archive.writestr(DATABASE_NAME, data)
                media = Path(settings.MEDIA_ROOT)
                for path in sorted(p for p in media.rglob("*") if p.is_file()) if media.exists() else ():
                    name = f"{ARCHIVE_FOLDER}/{path.relative_to(media).as_posix()}"
                    data = path.read_bytes()
                    files[name] = _sha256(data)
                    archive.writestr(name, data)
                key = Path(settings.DATA_DIR) / SECRET_KEY_NAME
                if key.is_file():
                    data = key.read_bytes()
                    files[SECRET_KEY_NAME] = _sha256(data)
                    archive.writestr(SECRET_KEY_NAME, data)
                manifest = {"created": stamp.isoformat(), "rows": rows, "migrations": migrations, "files": files}
                archive.writestr(MANIFEST_NAME, json.dumps(manifest, indent=1, ensure_ascii=False))
        partial.rename(target)
        return target

    # --- Wiederherstellungstest --------------------------------------------------------------------

    def verify_backup(self, path: Path, *, live: bool = True) -> BackupReport:
        """Sicherung probeweise wiederherstellen und prüfen; Befunde stehen in `problems`.

        ``live``: auch mit der laufenden Datenbank vergleichen (nicht beim Wiederherstellen in ein leeres
        Datenverzeichnis, dort gibt es noch keine)."""
        path = Path(path)
        problems: list[str] = []
        rows: dict[str, int] = {}
        files: dict[str, str] = {}
        try:
            with zipfile.ZipFile(path) as archive, tempfile.TemporaryDirectory() as tmp:
                broken = archive.testzip()
                if broken:
                    problems.append(f"Beschädigte Datei in der Sicherung: {broken}")
                manifest = json.loads(archive.read(MANIFEST_NAME))
                files = manifest["files"]
                names = set(archive.namelist()) - {MANIFEST_NAME}
                for name in sorted(names - set(files)):
                    problems.append(f"Datei nicht im Manifest: {name}")
                for name, digest in sorted(files.items()):
                    if name not in names:
                        problems.append(f"Datei fehlt: {name}")
                    elif _sha256(archive.read(name)) != digest:
                        problems.append(f"Prüfsumme stimmt nicht: {name}")
                if DATABASE_NAME not in names:
                    return BackupReport(path, path.stat().st_size, 0, 0, len(files), problems)
                database = Path(archive.extract(DATABASE_NAME, tmp))
                problems += self._check_database(database, manifest, live)
                rows = manifest["rows"]
        except (zipfile.BadZipFile, KeyError, ValueError, OSError) as error:
            problems.append(f"Sicherung nicht lesbar: {error}")
        size = path.stat().st_size if path.exists() else 0
        archived = sum(1 for name in files if name.startswith(f"{ARCHIVE_FOLDER}/"))
        return BackupReport(path, size, len(rows), sum(rows.values()), archived, problems)

    @staticmethod
    def _check_database(database: Path, manifest: dict, live: bool = True) -> list[str]:
        problems = []
        db = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
        try:
            result = db.execute("PRAGMA integrity_check").fetchone()[0]
        except sqlite3.DatabaseError as error:
            return [f"Datenbank nicht lesbar: {error}"]
        finally:
            db.close()
        if result != "ok":
            return [f"Datenbank beschädigt: {result}"]
        rows, migrations = _describe(database)
        if rows != manifest["rows"]:
            different = sorted(n for n in set(rows) | set(manifest["rows"]) if rows.get(n) != manifest["rows"].get(n))
            problems.append(f"Zeilen weichen vom Manifest ab: {', '.join(different)}")
        if migrations != manifest["migrations"]:
            problems.append("Migrationen weichen vom Manifest ab")
        if not live:
            return problems
        with connection.cursor() as cursor:
            live_tables = set(connection.introspection.table_names(cursor))
            cursor.execute("SELECT app, name FROM django_migrations ORDER BY app, name")
            live_migrations = [f"{a}.{n}" for a, n in cursor.fetchall()]
        if missing := sorted(live_tables - set(rows)):
            problems.append(f"Tabellen fehlen: {', '.join(missing)}")
        if migrations != live_migrations:
            problems.append("Migrationsstand weicht von der laufenden Datenbank ab")
        return problems

    # --- Wiederherstellen ---------------------------------------------------------------------------

    def restore_backup(self, path: Path, target: Path | None = None) -> BackupReport:
        """SEC-04/NFA-01: geprüfte Sicherung in ein Datenverzeichnis ohne Datenbank auspacken (Datenbank, archivierte
        PDFs, Schlüssel), z. B. beim Umzug des Add-ons. Eine vorhandene Datenbank wird nie überschrieben."""
        target = Path(target) if target else Path(settings.DATA_DIR)
        database = target / DATABASE_NAME
        if database.exists() and database.stat().st_size > 0:
            raise RuleViolation(f"{database} gibt es schon; wiederhergestellt wird nur in ein leeres Datenverzeichnis.")
        report = self.verify_backup(path, live=False)
        if not report.ok:
            raise RuleViolation("Sicherung nicht in Ordnung: " + "; ".join(report.problems))
        root = target.resolve()
        with zipfile.ZipFile(path) as archive:
            names = set(json.loads(archive.read(MANIFEST_NAME))["files"])
            allowed = {DATABASE_NAME, SECRET_KEY_NAME}
            for name in sorted(names):
                destination = (target / name).resolve()
                if not (name in allowed or name.startswith(f"{ARCHIVE_FOLDER}/")) or root not in destination.parents:
                    raise RuleViolation(f"Unerwartete Datei in der Sicherung: {name}")
            for name in sorted(names - {DATABASE_NAME}):
                destination = target / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(archive.read(name))
            partial = database.with_name(DATABASE_NAME + ".part")  # Datenbank zuletzt und ganz oder gar nicht
            partial.write_bytes(archive.read(DATABASE_NAME))
            partial.replace(database)
        return report

    # --- Aufräumen ---------------------------------------------------------------------------------

    def list_backups(self) -> dict[str, date]:
        """Vorhandene Sicherungen: Dateiname → Datum (aus dem Namen)."""
        backups = {}
        for path in self.folder.glob(f"{PREFIX}*.zip") if self.folder.exists() else ():
            try:
                backups[path.name] = datetime.strptime(path.stem[len(PREFIX):], STAMP_FORMAT).date()
            except ValueError:
                continue  # fremde Datei: nicht anfassen
        return backups

    # --- Zeitplan ----------------------------------------------------------------------------------

    def read_backup_state(self) -> BackupState:
        """SEC-04: Zeitplan (Einstellungen des Add-ons), letzter Lauf und Sicherungen im Datenverzeichnis.
        Fehlende oder unlesbare Dateien gelten als «noch kein Lauf»."""
        data_dir = Path(settings.DATA_DIR)
        try:
            last_slot = (data_dir / SLOT_FILE).read_text(encoding="utf-8").strip()
        except OSError:
            last_slot = ""
        run = None
        try:
            raw = json.loads((data_dir / STATUS_FILE).read_text(encoding="utf-8"))
            run = BackupRun(str(raw.get("state", "")), _parse_time(raw.get("started")),
                            _parse_time(raw.get("finished")), str(raw.get("stage", "")), str(raw.get("file", "")),
                            str(raw.get("proton", "")), str(raw.get("trigger") or "schedule"))
        except (OSError, ValueError, AttributeError):
            pass
        stamps = []
        for name in self.list_backups():
            try:
                stamps.append(datetime.strptime(name[len(PREFIX):-len(".zip")], STAMP_FORMAT))
            except ValueError:
                continue
        try:
            requested_at = _parse_time((data_dir / REQUEST_FILE).read_text(encoding="utf-8").strip())
            requested_at = requested_at or datetime.fromtimestamp((data_dir / REQUEST_FILE).stat().st_mtime)
        except OSError:
            requested_at = None
        return BackupState(getattr(settings, "BACKUP_TIME", ""), last_slot,
                           getattr(settings, "BACKUP_OFFSITE_FOLDER", ""), run, len(stamps), max(stamps, default=None),
                           requested_at)

    def request_backup(self, now: datetime) -> None:
        """SEC-04: Auftrag für eine Sicherung von Hand ablegen (Inhalt: Zeitpunkt der Anforderung)."""
        target = Path(settings.DATA_DIR) / REQUEST_FILE
        temporary = target.with_name(REQUEST_FILE + ".tmp")
        temporary.write_text(now.isoformat(timespec="seconds"), encoding="utf-8")
        temporary.replace(target)

    def delete_backups(self, names: list[str]) -> None:
        for name in names:
            if not name.startswith(PREFIX) or "/" in name or "\\" in name:
                raise RuleViolation(f"Keine Sicherung: {name}")
            (self.folder / name).unlink(missing_ok=True)
