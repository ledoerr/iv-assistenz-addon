"""NFA-07 RulesEngine: Sperr- und Statusregeln (ERF-07 bis ERF-09, ERF-13/14, HE-08, MAN-16, SEC-01), ohne Django.

Die Regeln bekommen alle nötigen Daten als Werte; sie lesen nichts selbst. Meldungen sind die Texte der
Oberfläche. Fehler einzelner Felder kommen als Dict Feld → Meldung zurück; Feldnamen englisch
(`date`, `hours`, `night_shift`, `morning_hours`), der Client ordnet sie seinen Formularfeldern zu.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Iterable, Mapping, Sequence

# Monatsstatus (gespeicherte Werte englisch, Beschriftungen deutsch)
MONTH_OPEN = "open"
MONTH_SUBMITTED = "submitted"
MONTH_APPROVED = "approved"
MONTH_STATUS_LABELS = {MONTH_OPEN: "offen", MONTH_SUBMITTED: "eingereicht", MONTH_APPROVED: "freigegeben"}

MAX_HOURS_PER_DAY = Decimal("24")
#: ERF-15: gespeichert wird auf 0,01 h (Minuten werden umgerechnet und gerundet)
HOURS_PRECISION = Decimal("0.01")

#: ERF-19: Schnellwahl der Stunden am Morgen nach der Nachtwache
MORNING_QUICK_HOURS = tuple(Decimal(h) for h in ("1", "1.5", "2"))

# ERF-19: Stand einer Nacht im Raster
NIGHT_RECORDED = "recorded"  # Nachtwache erfasst
NIGHT_SUGGESTED = "suggested"  # geplant, vorbei, noch nicht bestätigt (PLA-04)
NIGHT_PLANNED = "planned"  # geplant, heute oder später
NIGHT_FREE = "free"  # kann erfasst werden
NIGHT_CLOSED = "closed"  # Zukunft oder vor «Erfassung ab»

#: ERF-16: Schnellwahl ohne (genügend) eigene Einsätze
DEFAULT_QUICK_HOURS = tuple(Decimal(h) for h in ("1", "1.5", "2", "3", "4", "6", "8"))
QUICK_HOURS_SIZE = 7
#: ERF-16: berücksichtigte Zeitspanne für die häufigsten Eingaben
QUICK_HOURS_PERIOD = timedelta(days=180)


def choose_quick_hours(counts: Mapping[Decimal, int], *, size: int = QUICK_HOURS_SIZE,
                       defaults: Sequence[Decimal] = DEFAULT_QUICK_HOURS) -> list[Decimal]:
    """ERF-16: Schnellwahl = die häufigsten Stunden der Person (bei Gleichstand die kleineren zuerst), aufgefüllt
    mit den Standardwerten, aufsteigend sortiert; null Stunden (reine Nachtwache) zählen nicht."""
    chosen = [h for h, _ in sorted(((h, n) for h, n in counts.items() if h > 0 and n > 0),
                                   key=lambda item: (-item[1], item[0]))][:size]
    for h in defaults:
        if len(chosen) >= size:
            break
        if h not in chosen:
            chosen.append(h)
    return sorted(chosen)


def is_before_recording(day: date, recording_from: date | None) -> bool:
    """ERF-17: Tag liegt vor «Erfassung ab» des Mandanten (dort wird nichts in der App erfasst)."""
    return recording_from is not None and day < recording_from


def is_day_recordable(day: date, today: date, recording_from: date | None) -> bool:
    """ERF-09/ERF-17: Für diesen Tag (bzw. die Nacht ab diesem Tag) kann heute etwas erfasst werden."""
    return day <= today and not is_before_recording(day, recording_from)


def classify_night(day: date, *, recorded: bool, planned: bool, today: date, recording_from: date | None) -> str:
    """ERF-19: Stand einer Nacht im Raster; `planned` ohne verworfene Vorschläge. Erfasst geht vor geplant."""
    if recorded:
        return NIGHT_RECORDED
    if is_before_recording(day, recording_from):
        return NIGHT_CLOSED
    if planned:
        return NIGHT_SUGGESTED if day < today else NIGHT_PLANNED
    return NIGHT_FREE if day <= today else NIGHT_CLOSED


def describe_recording_start(recording_from: date) -> str:
    return f"Einsätze vor dem {recording_from:%d.%m.%Y} werden nicht in der App erfasst (Erfassung ab)."


def is_month_editable(status: str) -> bool:
    """ERF-08: Einsätze ändern nur, solange der Monat offen ist (nach Rückweisung wieder offen)."""
    return status == MONTH_OPEN


def describe_month_lock(month_label: str, status: str, hint: str = "") -> str:
    """Meldung für einen gesperrten Monat, z. B. «November 2026 ist bereits eingereicht; zuerst wieder öffnen.»"""
    return f"{month_label} ist bereits {MONTH_STATUS_LABELS.get(status, status)}{'; ' + hint if hint else ''}."


def check_submission(*, status: str, has_shifts: bool, year: int, month: int, today: date,
                     confirmed: bool) -> str | None:
    """ERF-07/ERF-12: Grund, warum der Monat nicht eingereicht werden kann, sonst None."""
    if not is_month_editable(status):
        return "Dieser Monat wurde bereits eingereicht."
    if not has_shifts:
        return "Es sind keine Einsätze erfasst."
    if date(year, month, 1) > today.replace(day=1):
        return "Ein zukünftiger Monat kann nicht eingereicht werden."
    if not confirmed:
        return "Bitte die Bestätigung ankreuzen."
    return None


@dataclass(frozen=True)
class ShiftEntry:
    """Ein Einsatz, wie er geprüft wird (neu oder bereits gespeichert)."""

    date: date
    hours: Decimal
    night_shift: bool


@dataclass(frozen=True)
class MonthState:
    label: str  # z. B. «November 2026»
    status: str


def check_shift(shift: ShiftEntry, *, today: date, night_shifts_allowed: bool,
                same_day: Sequence[ShiftEntry] = (), month: MonthState | None = None,
                recording_from: date | None = None) -> dict[str, str]:
    """ERF-09 Plausibilität eines Einsatzes; `same_day` sind die anderen Einsätze desselben Tages der
    Anstellung, `month` der gespeicherte Monat des Datums (None = noch keiner, also offen),
    `recording_from` das Datum «Erfassung ab» des Mandanten (ERF-17)."""
    errors: dict[str, str] = {}
    if shift.date > today:
        errors["date"] = "Einsätze in der Zukunft können nicht erfasst werden."
    elif is_before_recording(shift.date, recording_from):
        errors["date"] = describe_recording_start(recording_from)
    hours = shift.hours or Decimal("0")
    if hours < 0 or hours > MAX_HOURS_PER_DAY:
        errors["hours"] = "Stunden müssen zwischen 0 und 24 liegen."
    elif hours != hours.quantize(HOURS_PRECISION):
        errors["hours"] = "Stunden höchstens auf 0.01 genau (Minuten werden umgerechnet)."
    if shift.night_shift and not night_shifts_allowed:
        errors["night_shift"] = "Für diese Person sind keine Nachtwachen hinterlegt."  # ERF-14
    if not hours and not shift.night_shift:
        errors["hours"] = "Bitte Stunden oder eine Nachtwache erfassen."
    if errors:
        return errors
    if shift.night_shift and any(e.night_shift for e in same_day):
        errors["night_shift"] = "Für dieses Datum ist bereits eine Nachtwache erfasst."
    if sum((e.hours for e in same_day), Decimal("0")) + hours > MAX_HOURS_PER_DAY:
        errors["hours"] = "Mehr als 24 Stunden an einem Tag."
    if month is not None and not is_month_editable(month.status):
        errors["date"] = describe_month_lock(month.label, month.status)
    return errors


def plan_follow_up_shift(shift_date: date, night_shift: bool, morning_hours: Decimal | None) -> ShiftEntry | None:
    """ERF-13: Stunden am Morgen nach einer Nachtwache werden ein eigener Einsatz am Folgetag.

    Ohne Morgenstunden None; Morgenstunden ohne Nachtwache sind ein Fehler (`ValueError` mit Meldung).
    Der Folge-Einsatz wird danach wie jeder andere mit `check_shift` geprüft.
    """
    if not morning_hours:
        return None
    if not night_shift:
        raise ValueError("Morgenstunden nur zusammen mit einer Nachtwache erfassen.")
    return ShiftEntry(shift_date + timedelta(days=1), morning_hours, False)


def describe_follow_up_errors(errors: dict[str, str]) -> str:
    return f"Folgetag: {' '.join(errors.values())}"


def is_quarter_locked(quarters: Iterable[tuple[int, int]], submitted: Iterable[tuple[int, int]],
                      recording_from: tuple[int, int] | None = None) -> bool:
    """HE-08, HE-12: Nach dem Einreichen eines Quartals ändert niemand dessen Aufenthalte, auch die Verwaltung
    nicht; sie öffnet dafür eine Korrektur (neue Version). `quarters` sind die Quartale, in die eine Nacht des
    Aufenthalts fällt. HE-14: Quartale vor `recording_from` (Jahr, Quartal) sind ebenso gesperrt."""
    quarters = set(quarters)
    return bool(quarters & set(submitted)) or any(is_before_ha_recording(q, recording_from) for q in quarters)


def is_before_ha_recording(quarter: tuple[int, int], recording_from: tuple[int, int] | None) -> bool:
    """HE-14: Quartal liegt vor «HE-Erfassung ab» (Jahr, Quartal) und wird nicht in der App erfasst."""
    return recording_from is not None and quarter < recording_from


def describe_ha_recording_start(recording_from: tuple[int, int]) -> str:
    return (f"Quartale vor Q{recording_from[1]} {recording_from[0]} werden nicht in der App erfasst "
            "(HE-Erfassung ab).")


def list_allowed_fields(fields: Sequence[str], system_only: Iterable[str], *,
                        system_administrator: bool) -> list[str]:
    """MAN-16: Felder, die nur der Systemadministrator ändert (z. B. aktiv), bekommt die Verwaltung nicht."""
    if system_administrator:
        return list(fields)
    blocked = set(system_only)
    return [f for f in fields if f not in blocked]


def can_remove_assignment(*, assignment_user_id: int | None, user_id: int, system_administrator: bool) -> bool:
    """MAN-16: Die eigene Zuordnung (und damit das eigene Verwaltungsrecht) entzieht nur eine andere Verwaltung
    oder der Systemadministrator; sonst könnte sich eine Verwaltung aussperren."""
    return system_administrator or assignment_user_id != user_id


# --- Systembereich (MAN-15, MAN-18) ---------------------------------------------------------------

#: Bewegungsdaten, die ein endgültiges Löschen verhindern (Schlüssel → Bezeichnung)
DEPENDENCY_LABELS = {"employments": "Anstellungen", "shifts": "Einsätze", "months": "Monate",
                     "stays": "Aufenthalte", "quarters": "HE-Quartale"}


def describe_deletion_block(dependencies: dict[str, int]) -> str | None:
    """MAN-18: Endgültig löschen nur ohne Bewegungsdaten; sonst die Begründung (stattdessen inaktiv setzen)."""
    found = [f"{n} {DEPENDENCY_LABELS[k]}" for k, n in dependencies.items() if n]
    if not found:
        return None
    return f"Kann nicht gelöscht werden, es bestehen noch {', '.join(found)}. Stattdessen auf inaktiv setzen."


def can_lock_account(*, account_user_id: int, user_id: int | None) -> bool:
    """MAN-15: Das eigene Login sperrt bzw. den eigenen zweiten Faktor setzt der Systemadministrator nicht
    selbst zurück (sonst sperrt er sich aus); das tut ein anderer Systemadministrator."""
    return account_user_id != user_id


# --- Anmeldung des Systemadministrators (SEC-01) --------------------------------------------------

#: Fehlversuche (Passwort und Code zusammen), danach ist das Konto gesperrt
MAX_FAILED_LOGINS = 5
LOGIN_LOCK = timedelta(minutes=15)


def is_login_locked(locked_until: datetime | None, now: datetime) -> bool:
    return locked_until is not None and now < locked_until


def register_failed_login(failed: int, now: datetime) -> tuple[int, datetime | None]:
    """Neuer Stand nach einem Fehlversuch: (Fehlversuche, gesperrt bis). Beim Sperren beginnt die Zählung neu."""
    failed += 1
    if failed >= MAX_FAILED_LOGINS:
        return 0, now + LOGIN_LOCK
    return failed, None


#: Frist für die Einrichtung des zweiten Faktors nach dem Anlegen des Kontos bzw. dem Zurücksetzen
SECOND_FACTOR_SETUP_PERIOD = timedelta(hours=24)


def calculate_second_factor_setup_deadline(now: datetime) -> datetime:
    return now + SECOND_FACTOR_SETUP_PERIOD


def is_second_factor_setup_open(setup_until: datetime | None, now: datetime) -> bool:
    """SEC-01: Mit dem Passwort allein richtet man den zweiten Faktor nur innerhalb der Frist ein; danach setzt
    ihn ein anderer Systemadministrator oder der Betrieb zurück (neue Frist)."""
    return setup_until is not None and now < setup_until


# --- Freischaltung des Systemadministrators (SEC-07) ----------------------------------------------

#: Dauer einer Freischaltung: Schieberegler in Schritten von 15 Minuten bis höchstens 4 Stunden
ELEVATION_STEP_MINUTES = 15
ELEVATION_MAX_MINUTES = 240
ELEVATION_DEFAULT_MINUTES = 60
#: Mindestlänge der Begründung (Zeichen ohne Leerraum am Rand)
ELEVATION_REASON_MIN_LENGTH = 10


def calculate_elevation_end(start: datetime, minutes: int) -> datetime:
    """SEC-07: Ende einer Freischaltung; die Dauer liegt zwischen einem Schritt und dem Höchstwert."""
    if not ELEVATION_STEP_MINUTES <= minutes <= ELEVATION_MAX_MINUTES:
        raise ValueError(f"Dauer {ELEVATION_STEP_MINUTES} bis {ELEVATION_MAX_MINUTES} Minuten")
    return start + timedelta(minutes=minutes)


def check_elevation_reason(reason: str) -> str | None:
    """SEC-07: Fehlermeldung zur Begründung oder None."""
    if len(reason.strip()) < ELEVATION_REASON_MIN_LENGTH:
        return f"Bitte begründen (mindestens {ELEVATION_REASON_MIN_LENGTH} Zeichen)."
    return None



#: SEC-04: so viele Tage bleiben die täglichen Sicherungen im Datenverzeichnis liegen
BACKUP_KEEP_DAYS = 14


def select_expired_backups(backups: Mapping[str, date], today: date, keep_days: int) -> list[str]:
    """SEC-04: Sicherungen (Name → Datum), die älter als `keep_days` Tage sind. Die neueste bleibt immer,
    auch wenn sie älter ist (etwa nach einem längeren Ausfall)."""
    if keep_days < 1:
        raise ValueError("Mindestens ein Tag")
    newest = max(backups, key=lambda name: (backups[name], name), default=None)
    return sorted(name for name, day in backups.items()
                  if name != newest and (today - day).days >= keep_days)


#: SEC-04: läuft eine Sicherung länger, gilt sie als unterbrochen (z. B. Neustart des Add-ons mitten im Lauf)
BACKUP_RUNNING_HOURS_MAX = 6


def calculate_next_backup(now: datetime, backup_time: str, last_slot: str) -> datetime | None:
    """SEC-04: nächster Termin der täglichen Sicherung, nach derselben Regel wie der Zeitplan des Add-ons
    (addon/iv_assistenz/tasks.sh): ein Lauf pro Termin «Tag Zeit»; ist die Zeit heute erreicht und der Termin
    noch nicht gelaufen, startet er sofort (Ergebnis ≤ now). `now` in Ortszeit; None ohne gültige Zeit."""
    try:
        hour, minute = (int(part) for part in backup_time.split(":"))
        today_slot = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    except ValueError:
        return None
    if now < today_slot or last_slot.strip() != f"{now:%Y-%m-%d} {backup_time}":
        return today_slot
    return today_slot + timedelta(days=1)


def is_backup_interrupted(started: datetime | None, now: datetime) -> bool:
    """SEC-04: «läuft» ohne Abschluss seit mehr als BACKUP_RUNNING_HOURS_MAX Stunden."""
    return started is None or now - started > timedelta(hours=BACKUP_RUNNING_HOURS_MAX)


def check_backup_request(backup_time: str, requested: bool, running: bool) -> str | None:
    """SEC-04: Sicherung von Hand nur mit dem Zeitplan des Add-ons (er führt den Auftrag aus), und nicht, solange
    eine angefordert ist oder läuft. Meldung oder None."""
    if not backup_time:
        return "Eine Sicherung von Hand gibt es nur im Home-Assistant-Add-on."
    if running:
        return "Es läuft bereits eine Sicherung."
    if requested:
        return "Die Sicherung ist schon angefordert und beginnt innerhalb einer Minute."
    return None


#: SEC-09: so lange nach einer Anfrage über den Login-QR verschickt der Code keine weitere E-Mail
LOGIN_QR_RESEND_SECONDS = 120


def can_send_login_qr_link(last_sent: datetime | None, now: datetime) -> bool:
    """SEC-09: Ein abfotografierter Code kann die Person nicht mit E-Mails überhäufen."""
    return last_sent is None or (now - last_sent).total_seconds() >= LOGIN_QR_RESEND_SECONDS


def mask_email(email: str) -> str:
    """SEC-09: Adresse andeuten, ohne sie preiszugeben: «m***@example.ch»."""
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}" if domain else "***"
