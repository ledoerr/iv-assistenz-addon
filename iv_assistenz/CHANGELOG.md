# Änderungen

Aus dem Änderungsprotokoll von `docs/anforderungen.md` (neueste zuerst).

## 0.39.2 (18.12.2026)

- SEC-04 (App-Version 0.39.2): `/data/rclone.conf` (Zugang und Sitzung von Proton) wird nach jedem Lauf gelöscht, auch nach einem Fehler, und gehört nicht mehr zum Home-Assistant-Backup des Add-ons. Die Zugangsdaten stehen weiterhin in den Add-on-Optionen (`/data/options.json`)

## 0.39.1 (18.12.2026)

- SEC-04 (App-Version 0.39.1): Der Proton-2FA-Schlüssel wird für rclone bereinigt (Leerzeichen, Bindestriche, Kleinschreibung, otpauth://-Adresse); ein ungültiger Schlüssel, etwa der 6-stellige Code, bricht die Kopie mit einer verständlichen Meldung ab statt mit «Decoding of secret as base32 failed». rclone erhält den Zugang als benannten Eintrag in `/data/rclone.conf` (bei jedem Lauf neu geschrieben) statt über Umgebungsvariablen: So meldet es sich pro Sicherung nur einmal an. Bisher meldete sich jeder Aufruf neu an und schickte innerhalb von 30 Sekunden denselben 2FA-Code noch einmal, den Proton ablehnte (Code 8002). Das Protokoll zeigt die rclone-Version

## 0.39 (18.12.2026)

- SEC-04 ergänzt und umgesetzt (App-Version 0.39.0, Wunsch 18.12.2026): letzte und nächste Sicherung in System › Übersicht (Statusdatei `backup-status.json` des Add-ons); `backup-last-date` enthält Tag und `backup_time`, eine geänderte Zeit löst nach dem Neustart noch am selben Tag eine Sicherung aus; Knopf «Jetzt sichern» für den Systemadministrator (Auftrag `backup-request`, ausgeführt vom Zeitplan des Add-ons). Nach dem Update läuft am ersten Tag einmal zusätzlich eine Sicherung, sobald die Zeit erreicht ist (bisheriges Format nur mit Datum)

## 0.38.1 (17.12.2026)

- ERF-09 von «umgesetzt» auf «teilweise» korrigiert: Die Warnung bei Überschreitung des IV-Kontingents fehlt, weil das bewilligte Kontingent noch nicht erfasst wird (STA-08, offen). Nur Dokumentation, keine Änderung an der App

## 0.38 (17.12.2026)

- IVR-02 umgesetzt (App-Version 0.38.0, Entscheide 17.12.2026): nicht fakturierte Nächte im Kalender der Seite «IV-Rechnung», vorausgefüllt aus Aufenthalten und Nachtwachen, gesperrt mit dem Einreichen und wieder zu öffnen. IVR-03 zurückgestellt, mit Abklärung: geteilte Assistenzperson ist mandantenübergreifend

## 0.37 (17.12.2026)

- DOS-11 neu und umgesetzt (App-Version 0.37.0, Wunsch 17.12.2026): Monatsseite der Verwaltung mit Knopf «Alle herunterladen (ZIP)» für Dossier, Assistenzperson und IV. BER-09 auf «umgesetzt»: F-04 entschieden (Verdoppelung der Verwaltungskosten im Akonto ist ein Fehler der ODS; die App rechnete bereits richtig)

## 0.36 (17.12.2026)

- DOS-10, SEC-11 umgesetzt (App-Version 0.36.0): Unter «Meine Abrechnungen» lädt ein Knopf alle angezeigten PDFs als ZIP herunter. Adressen mit der Endung `.invalid` gelten als Platzhalter und erhalten nie E-Mails; Vermerk bei der Anstellung und unter «Personen», Kästchen der Hinweis-Mail ausgegraut, Hinweis statt Knopf beim Login-QR; als eigene neue Adresse unter «Mein Konto» abgelehnt

## 0.35.1 (17.12.2026)

- ERF-18, ERF-19: Die frühere automatische Bemerkung «Morgen nach Nachtwache» freigegebener Monate wird in Raster, Liste und Tabelle nicht mehr zusätzlich zum gekennzeichneten Morgen angezeigt (gespeichert bleibt sie). Raster: Wochentag und Tageszahl in festen Spalten, Zeilen über die ganze Breite; die Nacht auf den 1. erscheint nur noch im Vormonat, zu dem sie gehört, ihre Morgenstunden im neuen Monat. Verwaltung: Die Tabelle der Einsätze entfällt in gesperrten Monaten (das Raster zeigt alles); im offenen Monat steht zum Korrigieren dieselbe Liste wie bei der Assistenzperson

## 0.35 (17.12.2026)

- ERF-19 neu und umgesetzt (App-Version 0.35.0): Erfassung im Raster mit den Nächten zwischen den Tagen, Liste als zweite Ansicht, Raster nur lesend für eingereichte und freigegebene Monate und für die Verwaltung. ERF-18 umgesetzt: Morgenstunden sind ihrer Nachtwache zugeordnet statt mit einer Bemerkung beschriftet. ERF-06: Einsätze eines Tages in zeitlicher Folge statt in der Reihenfolge der Erfassung

## 0.34 (17.12.2026)

- PLA-15 bis PLA-17 umgesetzt (App-Version 0.34.0): Kalender-Abos unter «Mein Konto» (Assistenzperson) und in den Einstellungen des Mandanten (Orte, Nachtwachen; Angehörige sehen sie in der HE), Nachtwachen-Zeit beim Mandanten (leer = 22:00–06:00) und bei der Anstellung, Adresse beim Ort und «zu Hause», Datenschutz «voll/neutral»

## 0.33.1 (17.12.2026)

- PLA-15 bis PLA-17 neu (offen, Entscheide 17.12.2026): Kalender-Abos (ICS) für Assistenzpersonen (zu wem, mit Zeitraum und Ort) und für den Mandanten (Orte pro Nacht ohne «zu Hause»; Nachtwachen: wer kommt)

## 0.33 (16.12.2026)

- SEC-03 gehärtet (App-Version 0.33.0, Wunsch 16.12.2026): Port 8000 des Add-ons standardmässig zu, Gunicorn nur auf 127.0.0.1 (ausser `home_network_hosts` oder ohne Tailscale), HSTS über HTTPS. Wer die App bisher per `http://<IP>:8000` öffnete, trägt den Port und die Adresse wieder ein

## 0.32 (16.12.2026)

- SEC-10 neu und umgesetzt (App-Version 0.32.0, Wunsch 16.12.2026): Login-Link meldet nur im anfordernden Browser sofort an, sonst erst mit dem Knopf «Anmelden» (Schutz vor Link-Prüfern der E-Mail-Dienste). ERF-18 (Morgenstunden ohne automatische Bemerkung) DOS-10 (alle Dokumente als ZIP) und SEC-11 (Platzhalter-Adressen `.invalid` erhalten keine E-Mails) neu, offen; NFA-08 neu und umgesetzt: PDFs öffnen in einem neuen Tab; NFA-01, NFA-06: Add-on zeigt den Git-Commit (beim Bauen als IV_GIT_COMMIT gesetzt, vorher «unbekannt») und bringt ein CHANGELOG.md aus diesem Änderungsprotokoll mit

## 0.31 (16.12.2026)

- PLA-03 geändert (App-Version 0.31.0, Wunsch 16.12.2026, Entwurf G): Monatsplanung als Kalender wie das Quartal (PLA-14) mit Umschalter Ort/Betreuung/Details, Pinsel, von–bis und Musterwoche bis Monatsende; Bemerkung, Erfasstes, Abweichungen und Bestätigen in der Ebene «Details»; die Karte «Ort für mehrere Nächte festlegen» entfällt (von–bis im Kalender); PLA-13 entsprechend ergänzt

## 0.30 (15.12.2026)

- HE-14 neu und umgesetzt (App-Version 0.30.0, Wunsch 15.12.2026): «HE-Erfassung ab» pro Mandant (Quartal, nur Verwaltung); frühere Quartale gesperrt, nicht einreichbar, ohne Pendenzen und nicht angeboten

## 0.29.2 (15.12.2026)

- MIG-01, ERF-14, PLA-02: ODS-Import mit Nachtwachen setzt «Leistet Nachtwachen» bei der Anstellung statt nur zu warnen; vorher fehlte die Person in der Planung, bis die Anstellung von Hand gespeichert wurde

## 0.29.1 (15.12.2026)

- NFA-01: Add-on setzt `IV_DATA_DIR=/data` im Image, damit `docker exec … manage.py` die Daten des Add-ons verwendet (vorher leere Datenbank unter `/app/data`)

## 0.29 (15.12.2026)

- NFA-01, SEC-04 (App-Version 0.29.0): Add-on wird aus dem eigenen, öffentlichen Repository `iv-assistenz-addon` (SHA-1, ohne Token) installiert statt aus dem Branch `ha-addon`; Umzug und Wiederherstellung aus einer ZIP-Sicherung über `/share/iv_assistenz/wiederherstellen/` (`manage.py sichern --wiederherstellen`); der Home-Assistant-Supervisor konnte Updates aus dem SHA-256-Repo nicht holen (Clone ok, Fetch mit GitPython scheitert)

## 0.28 (15.12.2026)

- PLA-14 neu und umgesetzt (App-Version 0.28.0, Wunsch 15.12.2026): Quartal im Kalender planen mit Umschalter Ort/Betreuung, Nacht (umschalten), von–bis und Musterwoche; PLA-12 ergänzt: Orte eckig und farbig nach Kategorie, Personen rund und blau

## 0.27 (15.12.2026)

- SEC-09 neu und umgesetzt (App-Version 0.27.0, Entscheid 15.12.2026): Login per QR-Code für Assistenzpersonen mit Kärtchen, «Mein Konto» und QR-Anzeige für Home Assistant

## 0.26 (15.12.2026)

- NFA-01, SEC-03, SEC-04 umgesetzt (App-Version 0.26.0, Entscheid 15.12.2026): Home-Assistant-Add-on mit Gunicorn, Tailscale Funnel im Add-on, tägliche Sicherung mit Wiederherstellungstest und Kopie nach Proton Drive (rclone ohne crypt); `docs/betrieb-home-assistant.md`. NFA-04 auf «umgesetzt» nachgeführt (CI vorhanden)

## 0.25 (15.12.2026)

- MIG-01 umgesetzt (App-Version 0.25.0, Entscheide 15.12.2026): Import der bisherigen ODS-Tabelle pro Anstellung mit Vorschau; Monate werden nachgerechnet und freigegeben, BV wie ausbezahlt (F-03)

## 0.24 (15.12.2026)

- AUS-05 umgesetzt (App-Version 0.24.0, Entscheid 15.12.2026): Datenexport als ZIP (CSV, JSON, archivierte PDFs, LIESMICH.txt) pro Mandant für die Verwaltung; ZIP aller Mandanten und Kopie der Datenbankdatei nur für den Systemadministrator; Format in `docs/datenexport.md`. STA-01, AUS-02: Ansprechperson und Telefon beim Arbeitgeber, im XML für eLohnausweis SSK (ContactPerson, PhoneNumber)

## 0.23 (15.12.2026)

- STA-02 ergänzt (App-Version 0.23.0): Geburtsdatum der Assistenzperson (optional); AUS-02: Eintragshilfe mit Geburtsdatum (Feld C) und Adresse (Feld H); XML aller Lohnausweise eines Jahres zum Hochladen in eLohnausweis SSK

## 0.22 (15.12.2026)

- AUS-04 umgesetzt (App-Version 0.22.0): Jahresdeklaration mit Lohnsummen pro Person und Empfänger, Jahresabgleich Akonto – effektiv pro Beitragsart, Anleitung und PDF; Versicherer (Name, Nummer) beim Arbeitgeber. AUS-02 ergänzt (Entscheid 15.12.2026): Lohnausweis nach Ziffern in ganzen Franken, Ziffer 11 = 8 − 9 − 10.1, Eintragshilfe als PDF pro Person

## 0.21 (14.12.2026)

- IVR-01, IVR-04 umgesetzt (App-Version 0.21.0): Werte fürs Formular 318.536 pro Monat (Total wie im Formular), Belegpaket als ZIP; IVR-05 schlägt dieses Total vor

## 0.20.1 (14.12.2026)

- BER-11 auf «umgesetzt» nachgeführt (Test für den Wechsel von Vertragsansatz, Beitragssätzen und IV-Ansätzen am Monatsende); NFA-07 abgeschlossen (Etappe 8: Dokumentation nachgeführt)

## 0.20 (14.12.2026)

- STA-10 ergänzt (App-Version 0.20.0): «KTV rechnen» pro Anstellung wie NBU und BV, über die Zeit änderbar (Versionen mit «gültig ab»); aus = kein KTV-Abzug, kein KTV-Akonto und kein AG-Anteil; neue Version der Kostenaufteilung mit der neuesten vorbelegt

## 0.19 (14.12.2026)

- IVR-05, AUS-01 bis AUS-03, PLA-11 umgesetzt (App-Version 0.19.0): Seite «Auswertungen» der Verwaltung mit Status der IV-Rechnung, Monatsübersicht, Lohnausweis und Statistik aus freigegebenen Monaten; Jahresübersicht als PDF

## 0.18 (14.12.2026)

- ERF-11, DOS-07, DOS-08 umgesetzt (App-Version 0.18.0): Änderungsprotokoll der Einsätze für die Verwaltung, «Meine Abrechnungen» für Assistenzpersonen, Hinweis-Mail bei Freigabe

## 0.17 (14.12.2026)

- ERF-17 neu und umgesetzt (App-Version 0.17.0): «Erfassung ab» pro Mandant sperrt frühere Tage und Monate für die Erfassung

## 0.16 (14.12.2026)

- SEC-08 neu und umgesetzt (App-Version 0.16.0): Name der angemeldeten Person im Kopf, Seite «Mein Konto», E-Mail-Adresse selbst ändern mit Bestätigungslink

## 0.15 (14.12.2026)

- ERF-15 neu (App-Version 0.15.0): Stunden in «h» und «min», Kommastellen werden in Minuten umgerechnet, Speicherung auf 0,01 h gerundet; ERF-02 angepasst (keine Pflicht mehr zu Viertelstunden). ERF-16 neu: Schnellwahl nach den häufigsten Eingaben der Anstellung

## 0.14.1 (12.12.2026)

- PLA-07 ergänzt (App-Version 0.14.0): geplante Werte zum Vergleich neben den erfassten – Monatsansicht mit Spalten «geplant»/«erfasst», Jahresübersicht «erfasst/geplant»; gezählt wird weiterhin nur Erfasstes

## 0.14 (12.12.2026)

- HE-13 neu und umgesetzt (App-Version 0.14.0): Ort nach Muster (Nächte der Woche in einem Zeitraum, Schulferien wählbar auslassen, bestehende Orte wählbar überschreiben, Vorschau, eingereichte Quartale bleiben unverändert); Angehörige und Verwaltung

## 0.13 (11.12.2026)

- HE-12 umgesetzt (App-Version 0.13.0): Einreichen eines HE-Quartals erzeugt eine unveränderliche Version (Zeilen des Formulars, Nächte, Kontrollblatt als PDF); danach gesperrt für Angehörige und Verwaltung (HE-08 angepasst); Korrektur öffnen nur durch die Verwaltung mit Grund, erneutes Einreichen = nächste Version; Betrag erhalten pro Version; alle Versionen bleiben herunterladbar

## 0.12.4 (11.12.2026)

- HE-12 präzisiert (Entscheid 11.12.2026): Versionen eingereichter HE-Quartale wie bei den Lohnabrechnungen (Einreichen = Version 1, Korrektur öffnen mit Begründung, erneut einreichen = Version 2, Archiv); Grundsatz: Dokumente mit rechtlicher Bedeutung sind versioniert, Planung und Jahresübersicht nicht; ersetzt nach Umsetzung die Ausnahme der Verwaltung in HE-08

## 0.12.3 (11.12.2026)

- PLA-05 umgesetzt (Etappe P5, App-Version 0.12.0): Ferienkalender (ICS) pro Mandant in den Einstellungen, Abruf beim Hinterlegen, auf Knopfdruck, beim Öffnen der Jahresübersicht nach 24 Stunden und mit `manage.py ferien_laden`; Abruf mit Schutz (HTTPS, Port 443, kein privates Netz, 10 s, 1 MB); Ferien in Monatsplanung (Streifen, «F») und Jahresübersicht (Färbung, «F»). PLA-01 bis PLA-09, PLA-12, PLA-13 damit umgesetzt

## 0.12.2 (11.12.2026)

- PLA-04 umgesetzt (Etappe P4): geplante, vergangene und nicht erfasste Nachtwachen erscheinen in der Erfassung der Assistenzperson zum Bestätigen (mit Morgenstunden nach ERF-13) oder Verwerfen; verworfene Vorschläge sind bei der Freigabe vermerkt. PLA-13 umgesetzt: Ort pro Nacht und für einen Zeitraum in der Monatsplanung, gespeichert als HE-Aufenthalt; Entscheid 11.12.2026: in der Planung ist der Ort eines eingereichten HE-Quartals auch für die Verwaltung gesperrt. HE-12 neu (offen): Korrektur und erneutes Einreichen eines Quartals, ursprüngliches Formular bleibt im Archiv

## 0.12.1 (11.12.2026)

- PLA-06, PLA-07 umgesetzt (Etappe P3): Jahresübersicht pro Schuljahr (`/he/<Mandant>/planung/jahr/<Startjahr>/`) mit Jahrestabelle, Monatsansicht mit Abweichungen und Summen, alle Monate nebeneinander ab grossem Bildschirm; Summen im Code geprüft (Heim + Spital + zu Hause = Tage, mit Nachtwache + durch Angehörige = zu Hause). PLA-07 präzisiert: erfasste Nachtwache ausser Haus zählt bei der Assistenzperson, nicht bei «zu Hause». Entscheide 11.12.2026: erfasst, aber nicht geplant ist keine Abweichung, sondern wird zum Übernehmen in die Planung angeboten (PLA-06); Nachtwache ausser Haus bestätigen (PLA-09, z. B. Begleitung im Spital); bei der Freigabe Planung und Erfassung vergleichen und übernehmen (Häkchen); Übernehmen und Bestätigen bis zur Freigabe auch im eingereichten Monat (Ausnahme zu PLA-01). PLA-01: Bemerkung in der Monatsplanung eingebbar (Entscheid 11.12.2026). PLA-13 neu (Ort der Nacht in der Planung, geplant P4). PLA-02 und PLA-12 damit vollständig

## 0.12 (11.12.2026)

- PLA-01 bis PLA-12 neu (offen): Planung von Nachtwachen (ohne Stunden), Vorschlag zum Bestätigen in der Erfassung, Schulferien aus einem Kalender (ICS), Jahresübersicht pro Schuljahr mit Summen gleich Tage des Monats (nur bestätigte Nachtwachen gezählt), Kürzel, Bedienung auf dem Mobiltelefon zuerst (Entscheide 11.12.2026)

## 0.11 (10.12.2026)

- SEC-07 umgesetzt: Systemadministrator ohne ständigen Zugriff auf Mandantendaten; Freischaltung pro Mandant mit Begründung, Passwort und Einmal-Code, 15 Minuten bis 4 Stunden, vorzeitig beendbar, roter Rand, Protokoll im Systembereich und in den Einstellungen der Verwaltung. MAN-05 und MAN-15 angepasst (erste Verwaltung ohne Freischaltung zuordnen, Mandantenliste nur mit Namen). Beispieldaten mit eigener Verwaltung (App-Version 0.11.0)

## 0.10.1 (10.12.2026)

- MAN-19 neu und umgesetzt (Vorauswahl Jahr/Quartal, Quartale mit Monaten, Ort standardmässig „keine Entschädigung“, lesbarere Übersichten, Kostenaufteilung sichtbar). Fehler aus Etappe 7b behoben: Monatsseite der Verwaltung ohne Namen der Assistenzperson („, November 2026“); Seitentest prüft alle Vorlagen auf unbekannte Variablen. SEC-07 neu (geplant): Freischaltung des Systemadministrators pro Mandant; MAN-05 entsprechend vermerkt.

## 0.10 (10.12.2026)

- HE-02 bis HE-04, HE-06, HE-07, HE-10, HE-11 umgesetzt: Kategorien 1a/1b/–/1c/1/4d, Vergütung aus der Kategorie, Spitalbestätigung pro Aufenthalt, Formularzeilen HE und IPZ getrennt mit Tarifziffer, Monatsmaske Übernachtungsorte (`/he/<Mandant>/<Jahr>/monat/<Monat>/`), Kontrollblatt als PDF. Ohne Datenübernahme (wie Etappe 7). Fehler aus Etappe 7b behoben: Formular «Abwesenheit erfassen» der Verwaltung speicherte nicht, Schnellwahl der Stunden, Nachtwache-Schalter und Nächte-Anzeige zeigten auf alte Feld-IDs (App-Version 0.10.0)

## 0.9.2 (10.12.2026)

- Abschnitt 11 nach Abgleich mit einer eingereichten HE-Rechnung (Formular 318.632.2 mit Kontrollblatt): Kategorien 1a, 1b, –, 1c, 1/4d; neue Kategorie „keine Entschädigung“, Institution nur noch Sonderfall Art. 42 Abs. 5 IVG mit eigenem Ansatz (HE-02, HE-03); Vergütung aus der Kategorie statt Anteilen pro Ort; Spital voll nur mit Bestätigung, Heim voll (HE-04, HE-07, F-16 beantwortet); Zusammenstellung wie das Formular, HE und IPZ getrennt (HE-06); HE-10 Monatsmaske und HE-11 Kontrollblatt neu. Noch nicht umgesetzt

## 0.9.1 (09.12.2026)

- NFA-07 Etappe 7: Datenschicht unter `src/storage/`, Modelle, Felder, gespeicherte Auswahlwerte, Datenarten, Formularfelder, URL-Parameter und Snapshot-Schlüssel englisch ([Namensliste](etappe7-namensliste.md), Entscheide E1–E3); Beschriftungen, sichtbare Adressen und PDF-Dateinamen unverändert. Keine Datenübernahme (Nachtrag ADR 0002): Datenbank wird neu angelegt (App-Version 0.9.1)

## 0.9 (09.12.2026)

- NFA-07: Review nach Etappe 6 – englische Namen (Funktionen mit Verb, auch `utilities/periods`; lokale Variablen in Managern und ResourceAccess), einheitliche Datenarten im `TenantManager`, Betriebsverben im eigenen `OperationsManager` (Importvertrag: kein Web-Client). SEC-01 erweitert: Einrichtung des zweiten Faktors nur innerhalb von 24 Stunden nach Anlegen bzw. Zurücksetzen, E-Mail beim Einrichten und Zurücksetzen, eigenes Passwort nur mit dem bisherigen; Notzugang heisst `manage.py reset_second_factor`. MAN-15 entsprechend (App-Version 0.9.0)

## 0.8.1 (08.12.2026)

- SEC-01 präzisiert: Sperre der Anmeldung des Systemadministrators nach 5 Fehlversuchen pro Konto für 15 Minuten (vorher nur pro Sitzung, mit neuer Anmeldung umgehbar) (App-Version 0.8.1)

## 0.8 (08.12.2026)

- NFA-07 Etappe 6: Systembereich ohne Django-Admin (MAN-15 erweitert: Konten, Angehörige, Archiv lesend); MAN-18 neu (endgültig löschen ohne Bewegungsdaten); SEC-01: zweiter Faktor (TOTP) für den Systemadministrator umgesetzt, Login-Link für ihn gesperrt; MAN-16/17 ohne Admin (App-Version 0.8.0)

## 0.7.6 (08.12.2026)

- NFA-07 Etappe 5b: Beispieldaten im neuen Client `cli` über die Manager (gleiche Regeln wie in der Oberfläche); IV-Ansätze (STA-05) als globale Stammdaten nur für den Systemadministrator; Daten unverändert (App-Version 0.7.9)

## 0.7.5 (08.12.2026)

- NFA-07 Etappe 5a: Clients unter `web/`, Seiten nur über Manager und Ansichtsdaten, Formulare ohne Modelle; Adressen unverändert. Seitenaufrufe legen keinen leeren Monat mehr an (Anzeige «noch nichts erfasst» statt «offen, 0 h») (App-Version 0.7.8)

## 0.7.4 (08.12.2026)

- NFA-07 Etappe 4b: HelplessnessAllowanceManager, TenantManager, AccessManager; Verhalten unverändert, Angehörige erhalten vom Manager nur noch Nächte ohne Beträge (MAN-04) (App-Version 0.7.7)

## 0.7.3 (08.12.2026)

- NFA-07 Etappe 4a: PayrollManager (Freigabe, Zurückweisung, Dokumente) und ShiftManager (Einsätze, Einreichen); Verhalten unverändert (App-Version 0.7.6)

## 0.7.2 (08.12.2026)

- NFA-07 Etappe 3: Rechenkerne und Regeln als Engines ohne Django (Lohn, HE, Sperr- und Statusregeln, Pendenzen, Dossier); Verhalten unverändert (App-Version 0.7.5)

## 0.7.1 (08.12.2026)

- NFA-07 Etappe 2: Datenzugriff mit Mandantenfilter und Datenklassen; MAN-04 präzisiert: das Verwaltungsrecht wird bei jeder Anfrage aus der Zuordnung gelesen, nicht mehr als `is_staff` im Login gespeichert (App-Version 0.7.4)

## 0.7 (08.12.2026)

- NFA-07 neu: Schichten nach IDesign, Etappe 0 umgesetzt (ADR 0002, Glossar, Importvertrag, Use-Case-Testgerüst) (App-Version 0.7.1)

## 0.6 (08.12.2026)

- MAN-16 umgesetzt (Etappe 2): eigene Formulare für alle Stammdaten eines Mandanten und Einsätze, Django-Admin nur noch für den Systemadministrator; MAN-08 erweitert (Personen eigener Mandanten anstellen bzw. zuordnen) (App-Version 0.7.0)

## 0.5.2 (08.12.2026)

- F-17 entschieden: Abzüge und AG-Beiträge auf dem ausgewiesenen, gerundeten Bruttolohn (BER-10 präzisiert, App-Verhalten unverändert)

## 0.5.1 (07.12.2026)

- Test-Review: Referenztest gegen die korrigierte ODS (54 Monate, Rechenweg der App), feste Uhr, Mutationsprobe, Mindestabdeckung 90 %; F-17 (Rundungsbasis der Abzüge) neu

## 0.5 (07.12.2026)

- MAN-11 bis MAN-17 neu: Verwaltung mit dem Mandanten als oberster Ebene (Cockpit, Bereiche, Systembereich); Etappe 1 umgesetzt (App-Version 0.6.0), eigene Formulare (MAN-16) offen

## 0.4 (07.12.2026)

- Abschnitt 12 neu: Mandantenfähigkeit (MAN-01 bis MAN-10), Rolle Systemadministrator; Spezifikation `spezifikation-mandanten.md`; umgesetzt (App-Version 0.5.0)

## 0.3 (07.12.2026)

- Abschnitt 11 neu: Hilflosenentschädigung (HE-01 bis HE-09), Rolle Angehörige (App-Version 0.4.0)

## 0.2.4 (07.12.2026)

- STA-04 auf Gesamtsätze umgestellt, STA-10 neu: Aufteilung AN/AG sowie NBU/BV ja/nein pro Person (App-Version 0.3.0)

## 0.2.3 (07.12.2026)

- NFA-06 neu: Versionsanzeige (App-Version 0.2.0 + Git-Commit)

## 0.2.2 (07.12.2026)

- ERF-14 neu: Nachtwache nur für hinterlegte Personen

## 0.2.1 (07.12.2026)

- ERF-02 präzisiert (Nacht auf Folgetag), ERF-13 neu: Morgenstunden nach Nachtwache im selben Schritt

## 0.2 (07.12.2026)

- Etappe 1 umgesetzt: Web-App mit Stammdaten, mobiler Erfassung, Freigabe, PDF-Dossiers

## 0.1.8 (07.12.2026)

- AUS-05 auf Muss: vollständiger Datenexport jederzeit

## 0.1.7 (07.12.2026)

- F-07, F-09 bis F-13 beantwortet: Rundung 1 Rappen (BER-10), Jahresdeklaration Muss (AUS-04), Betrieb auf Raspberry Pi (NFA-01, SEC-03), digitale Bestätigung (ERF-12 neu), keine IV-Schnittstelle (IVR-01)

## 0.1.6 (07.12.2026)

- F-05/F-06: Spesen und Naturallohn gestrichen (STA-06, ERF-04, BER-04, BER-12)

## 0.1.5 (07.12.2026)

- BER-14 ergänzt: Akonto gemäss Rechnung, Jahresendausgleich, Hochrechnung mit Warnung

## 0.1.4 (07.12.2026)

- BER-14 neu: BV gemäss Rechnung der Auffangeinrichtung statt % vom Bruttolohn

## 0.1.3 (07.12.2026)

- F-03 teilweise geklärt: Kostenaufteilung gemäss Vertrag (STA-04), BV-Basis noch offen

## 0.1.2 (07.12.2026)

- F-02 beantwortet: mehrere Personen (STA-02 bestätigt), Qualifikationsstufe vorsehen (STA-09 bestätigt)

## 0.1.1 (07.12.2026)

- F-01 beantwortet: IV-Ansätze 35.30 / 169.10 bleiben gültig (STA-05)

## 0.1 (07.12.2026)

- Erstfassung aus Analyse der ODS-Lösung und des IV-Formulars 318.536
