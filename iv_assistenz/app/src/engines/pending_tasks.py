"""NFA-07 PendingTasksEngine: Pendenzen eines Mandanten für Cockpit und Mandantenauswahl (MAN-12), ohne Django.

Die Engine bekommt den Stand des Mandanten als Datenklasse und liefert die Pendenzen mit einem Ziel
(`target`: Art und Schlüssel); die Adresse dazu baut der Client.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from utilities.periods import get_adjacent_quarters, get_current_quarter, get_quarter_bounds

#: Wie viele abgelaufene HE-Quartale geprüft werden
HA_QUARTERS_BACK = 4

# Arten (Gruppierung im Cockpit)
REVIEW = "pruefen"
HELPLESSNESS_ALLOWANCE = "he"
DATA = "daten"


@dataclass(frozen=True)
class SubmittedMonth:
    employment_id: int
    assistant_name: str
    year: int
    month: int
    label: str  # z. B. «November 2026»


@dataclass(frozen=True)
class QuarterState:
    submitted_on: date | None
    amount_received: Decimal | None


@dataclass(frozen=True)
class TenantState:
    """Stand eines Mandanten am Stichtag, wie ihn der Client bzw. Manager aus dem ResourceAccess liest."""

    helplessness_allowance_from: date | None = None
    helplessness_allowance_until: date | None = None
    #: HE-14: erster Tag des ersten Quartals in der App; frühere Quartale melden keine Pendenz
    helplessness_allowance_recording_from: date | None = None
    #: eingereichte Monate, älteste zuerst
    submitted_months: tuple[SubmittedMonth, ...] = ()
    #: HE-Quartale mit gespeichertem Status, Schlüssel (Jahr, Quartal)
    quarters: dict[tuple[int, int], QuarterState] = field(default_factory=dict)
    has_employer: bool = True
    has_active_employments: bool = False
    has_contribution_rates: bool = True
    has_di_rates: bool = True
    #: aktive Anstellungen ohne gültigen Vertragsansatz: (Anstellung, Name der Assistenzperson)
    employments_without_wage_rate: tuple[tuple[int, str], ...] = ()
    has_ha_rate: bool = True


@dataclass(frozen=True)
class PendingTask:
    kind: str  # REVIEW, HELPLESSNESS_ALLOWANCE, DATA
    text: str
    #: Ziel für den Client: ("month", Anstellung, Jahr, Monat), ("ha_quarter", Jahr, Quartal), ("settings",),
    #: ("employment", Anstellung), ("ha",)
    target: tuple
    urgent: bool = True


def is_helplessness_allowance_active(state: TenantState) -> bool:
    return state.helplessness_allowance_from is not None


def list_expired_quarters(state: TenantState, today: date) -> list[tuple[int, int]]:
    """Die letzten abgelaufenen Quartale innerhalb des HE-Anspruchs, neuestes zuerst."""
    if not is_helplessness_allowance_active(state):
        return []
    year, quarter = get_adjacent_quarters(*get_current_quarter(today))[0]
    result = []
    for _ in range(HA_QUARTERS_BACK):
        start, end = get_quarter_bounds(year, quarter)
        if end <= state.helplessness_allowance_from or (
                state.helplessness_allowance_recording_from is not None
                and end <= state.helplessness_allowance_recording_from):
            break
        if state.helplessness_allowance_until is None or start < state.helplessness_allowance_until:
            result.append((year, quarter))
        year, quarter = get_adjacent_quarters(year, quarter)[0]
    return result


def list_pending_tasks(state: TenantState, today: date) -> list[PendingTask]:
    tasks = []
    # Monate zum Prüfen
    for m in state.submitted_months:
        tasks.append(PendingTask(REVIEW, f"{m.assistant_name}: {m.label} prüfen und freigeben",
                                 ("month", m.employment_id, m.year, m.month)))
    # HE-Quartale
    for year, quarter in reversed(list_expired_quarters(state, today)):
        target = ("ha_quarter", year, quarter)
        q = state.quarters.get((year, quarter))
        if q is None or q.submitted_on is None:
            tasks.append(PendingTask(HELPLESSNESS_ALLOWANCE, f"HE Q{quarter} {year} einreichen", target))
        elif q.amount_received is None:
            tasks.append(PendingTask(HELPLESSNESS_ALLOWANCE,
                                     f"HE Q{quarter} {year}: Zahlung erfassen (eingereicht {q.submitted_on:%d.%m.%Y})",
                                     target, urgent=False))
    # Fehlende Daten für den laufenden Monat
    if not state.has_employer:
        tasks.append(PendingTask(DATA, "Arbeitgeber fehlt", ("settings",)))
    if state.has_active_employments:
        if not state.has_contribution_rates:
            tasks.append(PendingTask(DATA, f"Keine Beitragssätze gültig am {today:%d.%m.%Y}", ("settings",)))
        if not state.has_di_rates:
            tasks.append(PendingTask(DATA, f"Keine IV-Ansätze gültig am {today:%d.%m.%Y} (Systemadministrator)",
                                     ("settings",)))
    for employment_id, name in state.employments_without_wage_rate:
        tasks.append(PendingTask(DATA, f"{name}: kein Vertragsansatz gültig am {today:%d.%m.%Y}",
                                 ("employment", employment_id)))
    ha_running = (state.helplessness_allowance_until is None or today < state.helplessness_allowance_until)
    if is_helplessness_allowance_active(state) and ha_running and not state.has_ha_rate:
        tasks.append(PendingTask(DATA, f"Kein HE-Ansatz gültig am {today:%d.%m.%Y}", ("ha",)))
    return tasks


def count_urgent(tasks: list[PendingTask]) -> int:
    return sum(1 for t in tasks if t.urgent)
