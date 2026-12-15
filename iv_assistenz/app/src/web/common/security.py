"""Rechteprüfung der Clients (MAN-04 bis MAN-06, MAN-11, MAN-14, SEC-02).

Die Rechte leitet der AccessManager her (`get_context`); hier stehen nur die HTTP-Folgen: ohne Recht zur
Anmeldung, fremder Mandant 404.
"""

from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.http import Http404
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

from managers.access import AccessManager
from managers.tenant import TenantManager
from utilities.errors import NotFound

#: Anmeldung ohne Recht: Login-Link (Verwaltungen) bzw. Passwort und Code (Systembereich, SEC-01)
LOGIN, SYSTEM_LOGIN = "login", "konto:passwort"

#: Bereiche des Mandanten, auf die der Mandantenwechsler springt
TENANT_AREAS = {"cockpit", "assistenz", "he", "personen", "einstellungen"}


def context_of(request, tenant_id: int | None = None):
    return AccessManager.get_context(request.user, tenant_id)


def administration_required(view):
    """Nur mit Verwaltungsrecht (irgendein Mandant); sonst zur Anmeldung. `request.context` ist gesetzt."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        context = context_of(request)
        if not context.is_administration:
            return redirect_to_login(request.get_full_path(), LOGIN)
        request.context = context
        return view(request, *args, **kwargs)

    return wrapper


def system_administrator_required(view):
    """MAN-15: nur der Systemadministrator; sonst zur Anmeldung."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        context = context_of(request)
        if not context.is_system_administrator:
            return redirect_to_login(request.get_full_path(), SYSTEM_LOGIN)
        request.context = context
        return view(request, *args, **kwargs)

    return wrapper


def tenant_administration(view):
    """MAN-14: Mandant aus der Adresse (`mandant_id`) lesen und Verwaltungsrecht prüfen.

    Ohne Verwaltungsrecht zur Anmeldung, fremder Mandant 404. Die View erhält den Mandanten als Datenklasse,
    `request.context` den Sicherheitskontext für diesen Mandanten.
    """

    @wraps(view)
    def wrapper(request, insured_person_id, *args, **kwargs):
        context = context_of(request)
        if not context.is_administration:
            return redirect_to_login(request.get_full_path(), LOGIN)
        try:  # fremder Mandant: kein Kontext bzw. kein Verwaltungsrecht (TenantManager.get_tenant)
            request.context = context.for_tenant(insured_person_id)
            tenant = TenantManager(request.context).get_tenant()
        except NotFound:
            raise Http404
        request.tenant = tenant
        return view(request, tenant, *args, **kwargs)

    return wrapper


def safe_next(request, default=None):
    """Rücksprung (`next`) nur auf Adressen dieser Website."""
    target = request.POST.get("next") or request.GET.get("next")
    if target and url_has_allowed_host_and_scheme(target, {request.get_host()}, require_https=request.is_secure()):
        return target
    return default


# --- Kontextprozessoren ---------------------------------------------------------------------------

def navigation(request):
    """Link «Verwaltung» im Kopf, erst bei Bedarf ausgewertet (MAN-04)."""
    return {"zugang_verwaltung": lambda: context_of(request).is_administration}


def elevation(request):
    """SEC-07: laufende Freischaltungen des Systemadministrators (roter Rand und Hinweis auf jeder Seite)."""
    cache = []

    def active():
        if not cache:
            user = getattr(request, "user", None)
            cache.append(AccessManager(context_of(request)).list_active_elevations()
                         if user is not None and user.is_superuser else [])
        return cache[0]

    return {"freischaltungen": active}


def tenant_switcher(request):
    """MAN-11: Mandantenwechsler im Kopf aller Mandantenseiten."""
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return {}
    match = request.resolver_match
    area = match.url_name if match and match.url_name in TENANT_AREAS else "cockpit"
    others = TenantManager(context_of(request)).list_administered_tenants()
    return {"mandanten_wechsel": [(x, reverse(f"verwaltung:{area}", args=[x.id]), x.id == tenant.id)
                                  for x in others]}
