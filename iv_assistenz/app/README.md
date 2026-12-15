# IV-Assistenz

Applikation zur Erfassung von Assistenzeinsätzen (Stunden und Nächte) und zur automatischen
Monatsabrechnung für den IV-Assistenzbeitrag: Arbeitsrapport, Lohnabrechnung und interne IV-Abrechnung
pro Assistenzperson und Monat.

## Dokumentation

| Dokument | Inhalt |
|---|---|
| [docs/anforderungen.md](docs/anforderungen.md) | Nummerierte Anforderungen (Single Source of Truth) |
| [docs/fachkonzept-berechnung.md](docs/fachkonzept-berechnung.md) | Formeln und Erkenntnisse aus der bisherigen ODS-Lösung |
| [docs/architektur.md](docs/architektur.md) | Architektur, Datenmodell, Ablauf |
| [docs/betrieb-home-assistant.md](docs/betrieb-home-assistant.md) | Betrieb als Home-Assistant-Add-on, Tailscale Funnel, Sicherung |
| [docs/adr/](docs/adr/) | Architekturentscheide |
| [docs/offene-fragen.md](docs/offene-fragen.md) | Offene fachliche Fragen |

## Stand

- Etappe 1 umgesetzt: Web-App (Django) mit Stammdaten, mobiler Zeiterfassung, digitaler Bestätigung,
  Freigabe mit Archiv und PDF-Dossiers (Rapport, Lohnabrechnung, Abrechnung IV).
- Berechnungskern `src/engines/payroll.py`, getestet gegen 52 Monate der ODS-Referenz.
- Etappe 2 umgesetzt (0.26.0): Home-Assistant-Add-on mit Tailscale Funnel und täglicher Sicherung nach Proton Drive
  (`docs/betrieb-home-assistant.md`; Home Assistant baut es aus dem eigenen Repository `iv-assistenz-addon` (SHA-1), erzeugt mit
  `tools/addon_bauen.sh --veroeffentlichen`); auf dem Pi noch zu erproben.
- Etappe 3 umgesetzt: IV-Formular, Jahresdeklaration, Lohnausweise, Datenexport, ODS-Import (0.21.0–0.25.0).

## Lokal ausprobieren

Voraussetzungen macOS: Python 3.12+ und für die PDF-Erzeugung `brew install pango`. `start-lokal.sh` setzt `DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib`, damit WeasyPrint die Bibliotheken findet; für `pytest` auf dem Mac dieselbe Variable setzen.

```bash
./start-lokal.sh
```

Dann http://localhost:8000 öffnen. Verwaltung: Benutzer `admin`, Passwort aus `IV_ADMIN_PASSWORT`
(Standard `bitte-aendern-123`). Die Beispieldaten enthalten die Dummy-Person Marta Muster mit dem eingereichten
November 2026. Login als Assistenzperson: auf der Startseite `marta.muster@example.ch` eingeben, der Login-Link
erscheint im Terminal.

## Aufbau

| Pfad | Inhalt |
|---|---|
| `src/engines/` | Rechenkerne (Lohn, HE) und Regeln ohne Django |
| `src/stammdaten/` | Arbeitgeber, Assistenzpersonen, versionierte Ansätze, BV-Beiträge |
| `src/erfassung/` | Einsätze, Monatsstatus, mobile Erfassung, Login-Link |
| `src/abrechnung/` | Berechnung aus der Datenbank, Freigabe, Archiv, PDF |
| `src/templates/` | Oberfläche und PDF-Vorlage |

## Entwicklung

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest          # Berechnungskern, ODS-Referenz und Web-Tests
```

## Versionierung

Die App-Version (Major.Minor.Patch) steht nur in `pyproject.toml` und wird zusammen mit dem
Git-Commit in der Fusszeile und auf freigegebenen PDFs angezeigt (NFA-06).

- **Patch** (0.2.0 → 0.2.1): Fehlerkorrektur ohne neue Funktion
- **Minor** (0.2.x → 0.3.0): neue Funktion, bestehende Daten bleiben gültig
- **Major** (0.x → 1.0.0): erster produktiver Einsatz bzw. inkompatible Änderung

Steht hinter dem Commit «-geändert», läuft die App mit nicht committeten Änderungen.

## Arbeitsweise

1. Neue oder geänderte Anforderung als Issue (Vorlage „Anforderung“) erfassen.
2. Anforderung in `docs/anforderungen.md` aufnehmen bzw. anpassen (ID, Priorität, Quelle).
3. Umsetzung in einem Branch, Commits und Pull Request referenzieren die ID (z. B. `ERF-01`).
4. CI muss grün sein (inkl. ODS-Referenztests), dann Merge und Status in `anforderungen.md` nachführen.

Keine Echtdaten im Repository (SEC-05).
