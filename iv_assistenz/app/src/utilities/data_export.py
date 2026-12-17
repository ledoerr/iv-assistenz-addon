"""AUS-05: Format des Datenexports (ZIP mit CSV, JSON und den archivierten PDFs), ohne Datenbankzugriff.

Aufbau des ZIP (beschrieben in `docs/datenexport.md` und in der Datei `LIESMICH.txt` im ZIP):

- `LIESMICH.txt` – Inhalt, Tabellen und Spalten mit Bezeichnung
- `daten.json` – alle Tabellen mit Beschreibung, Spalten und Zeilen
- `tabellen/<tabelle>.csv` – je Tabelle eine CSV-Datei (UTF-8 mit BOM, Semikolon, erste Zeile = Spaltennamen)
- `archiv/<pfad>` – archivierte PDFs; der Pfad steht in der Spalte der Tabelle (z. B. `pdf_dossier`)

Werte: Datum `JJJJ-MM-TT`, Zeitpunkt ISO 8601 mit Zeitzone, Beträge und Sätze als Dezimalzahl mit Punkt
(in JSON als Zeichenkette, damit nichts gerundet wird), Ja/Nein als `true`/`false`, leer = kein Wert,
Daten-Spalten (z. B. `snapshot`) in der CSV als JSON-Text.
"""

import csv
import io
import json
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal

#: Version des Formats; ändert sich, wenn Tabellen oder Spalten wegfallen oder ihre Bedeutung ändern
FORMAT_VERSION = 1


@dataclass(frozen=True)
class Column:
    name: str
    label: str
    type: str  # text, integer, decimal, boolean, date, datetime, json, file, reference


@dataclass(frozen=True)
class Table:
    name: str
    description: str
    columns: tuple[Column, ...]
    rows: list[tuple] = field(default_factory=list)


@dataclass(frozen=True)
class ExportFile:
    path: str  # relativ zum Archivverzeichnis, wie in der Tabelle
    content: bytes


def _json_value(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime, time)):  # time: Nachtwachen-Zeit (PLA-17)
        return value.isoformat()
    return value


def _csv_value(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(_json_value(value))


def write_csv(table: Table) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";", lineterminator="\r\n")
    writer.writerow([c.name for c in table.columns])
    writer.writerows([_csv_value(v) for v in row] for row in table.rows)
    return ("﻿" + out.getvalue()).encode("utf-8")


def _readme(title: str, created_at: datetime, tables: list[Table], files: list[ExportFile],
            missing: list[str]) -> str:
    lines = [
        f"Datenexport IV-Assistenz – {title}",
        f"Erstellt am {created_at:%d.%m.%Y %H:%M}, Format-Version {FORMAT_VERSION}",
        "",
        "Inhalt",
        "  daten.json              alle Tabellen (Beschreibung, Spalten, Zeilen)",
        "  tabellen/<tabelle>.csv  je Tabelle eine CSV-Datei: UTF-8 mit BOM, Trennzeichen Semikolon,",
        "                          erste Zeile = Spaltennamen; öffnet in Excel und LibreOffice direkt",
        f"  archiv/                 archivierte PDFs ({len(files)} Dateien); der Pfad steht in den Spalten",
        "                          vom Typ «file» (z. B. payroll_statement.pdf_dossier)",
        "",
        "Werte",
        "  date      JJJJ-MM-TT",
        "  datetime  ISO 8601 mit Zeitzone, z. B. 2026-12-15T09:30:00+01:00",
        "  decimal   Dezimalzahl mit Punkt, ungerundet (in daten.json als Zeichenkette)",
        "  boolean   true / false",
        "  json      strukturierte Daten (in der CSV als JSON-Text), z. B. der Snapshot einer Abrechnung",
        "  reference Nummer (id) eines Datensatzes einer anderen Tabelle; Spalte <name>_id",
        "  leer      kein Wert",
        "",
        "Tabellen",
    ]
    for t in tables:
        lines += ["", f"{t.name} – {t.description} ({len(t.rows)} Zeilen)"]
        lines += [f"  {c.name:32} {c.type:9} {c.label}" for c in t.columns]
    if missing:
        lines += ["", "Fehlende Dateien (in der Datenbank genannt, im Archiv nicht gefunden)"]
        lines += [f"  {p}" for p in missing]
    return "\n".join(lines) + "\n"


def write_export_zip(title: str, created_at: datetime, tables: list[Table], files: list[ExportFile],
                     missing: list[str] = ()) -> bytes:
    """ZIP mit LIESMICH.txt, daten.json, einer CSV je Tabelle und den archivierten Dateien."""
    data = {
        "format_version": FORMAT_VERSION,
        "title": title,
        "created_at": created_at.isoformat(),
        "tables": {t.name: {"description": t.description,
                            "columns": [{"name": c.name, "label": c.label, "type": c.type} for c in t.columns],
                            "rows": [{c.name: _json_value(v) for c, v in zip(t.columns, row)} for row in t.rows]}
                   for t in tables},
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("LIESMICH.txt", _readme(title, created_at, tables, files, list(missing)))
        z.writestr("daten.json", json.dumps(data, ensure_ascii=False, indent=1))
        for t in tables:
            z.writestr(f"tabellen/{t.name}.csv", write_csv(t))
        for f in files:
            z.writestr(f"archiv/{f.path}", f.content)
    return buffer.getvalue()
