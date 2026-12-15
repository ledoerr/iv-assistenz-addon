"""NFA-07: Sicherheitskontext und Rollen (MAN-04 bis MAN-06, SEC-02), ohne Datenbankzugriff.

Der Kontext wird pro Anfrage aus den Zuordnungen aufgebaut (ab Etappe 2 im AccountAccess) und an Manager
und ResourceAccess weitergegeben. Prüfungen auf dem Kontext stehen hier, damit alle Schichten dieselben
Regeln verwenden. Fremde Mandanten behandeln die Prüfungen wie nicht vorhanden (`NotFound`).

SEC-07: Der Systemadministrator hat keine ständigen Rechte auf die Daten eines Mandanten. Nur während einer
Freischaltung gilt er als Verwaltung dieses Mandanten (`elevated_tenant_ids` ⊆ `administered_tenant_ids`).
"""

from dataclasses import dataclass
from enum import Enum

from .errors import NotFound


class Role(Enum):
    SYSTEM_ADMINISTRATOR = "system_administrator"
    ADMINISTRATION = "administration"  # Angehörige mit Zuordnung «Verwaltung»
    RELATIVE = "relative"  # Angehörige ohne Verwaltung: nur Aufenthalte
    ASSISTANT = "assistant"


@dataclass(frozen=True)
class Context:
    user_id: int | None
    roles: frozenset[Role] = frozenset()
    #: Mandanten mit Verwaltungsrecht (Systemadministrator: die freigeschalteten, SEC-07)
    administered_tenant_ids: frozenset[int] = frozenset()
    #: Mandanten, denen der Benutzer als Angehörige zugeordnet ist (mit oder ohne Verwaltung)
    assigned_tenant_ids: frozenset[int] = frozenset()
    #: Assistenzperson: eigene aktive Anstellungen
    employment_ids: frozenset[int] = frozenset()
    #: Mandant der aktuellen Anfrage (Adresse /verwaltung/<mandant>/…), sonst None
    tenant_id: int | None = None
    #: SEC-07: Mandanten, für die sich der Systemadministrator freigeschaltet hat
    elevated_tenant_ids: frozenset[int] = frozenset()

    @classmethod
    def anonymous(cls) -> "Context":
        return cls(user_id=None)

    @property
    def is_authenticated(self) -> bool:
        return self.user_id is not None

    @property
    def is_system_administrator(self) -> bool:
        return Role.SYSTEM_ADMINISTRATOR in self.roles

    @property
    def is_administration(self) -> bool:
        """Zugang zur Verwaltung: Verwaltungsrecht bei einem Mandanten; der Systemadministrator kommt über die
        Mandantenauswahl in den Systembereich bzw. zu seinen Freischaltungen."""
        return self.is_system_administrator or bool(self.administered_tenant_ids)

    @property
    def is_elevated(self) -> bool:
        """SEC-07: mindestens eine aktive Freischaltung (roter Rand)."""
        return bool(self.elevated_tenant_ids)

    def can_administer(self, tenant_id: int | None) -> bool:
        return tenant_id is not None and tenant_id in self.administered_tenant_ids

    def can_record_stays(self, tenant_id: int | None) -> bool:
        """HE-05: Aufenthalte erfassen dürfen Verwaltung und zugeordnete Angehörige."""
        return self.can_administer(tenant_id) or (tenant_id is not None and tenant_id in self.assigned_tenant_ids)

    def can_access_employment(self, employment_id: int) -> bool:
        return employment_id in self.employment_ids

    def list_readable_tenant_ids(self) -> frozenset[int]:
        """Mandanten, deren Daten der Kontext lesen darf (Verwaltung und Angehörige)."""
        if self.tenant_id is not None:
            return frozenset({self.tenant_id})
        return self.administered_tenant_ids | self.assigned_tenant_ids

    def get_administered_scope(self) -> frozenset[int]:
        """Mandanten mit Verwaltungsrecht, beschränkt auf den Mandanten der Anfrage."""
        if self.tenant_id is not None:
            return frozenset({self.tenant_id}) if self.can_administer(self.tenant_id) else frozenset()
        return self.administered_tenant_ids

    def for_tenant(self, tenant_id: int) -> "Context":
        """Kontext für einen Mandanten der Adresse; fremde Mandanten sind nicht vorhanden."""
        if not self.can_record_stays(tenant_id):
            raise NotFound
        return Context(self.user_id, self.roles, self.administered_tenant_ids, self.assigned_tenant_ids,
                       self.employment_ids, tenant_id, self.elevated_tenant_ids)

    def require_administration(self, tenant_id: int | None = None) -> None:
        if not self.can_administer(self.tenant_id if tenant_id is None else tenant_id):
            raise NotFound

    def require_system_administrator(self) -> None:
        if not self.is_system_administrator:
            raise NotFound
