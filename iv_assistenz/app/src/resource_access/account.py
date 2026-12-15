"""NFA-07 AccountAccess: Logins und der daraus abgeleitete Sicherheitskontext (MAN-04 bis MAN-06, SEC-02).

`build_context` ist die einzige Stelle, die aus Logins, Zuordnungen und Anstellungen die Rechte herleitet.
Das Verwaltungsrecht wird nicht mehr im Login gespeichert (früher `is_staff`), sondern bei jeder Anfrage
aus den Zuordnungen gelesen; `is_staff` hat nur noch der Systemadministrator (Django-Admin bis Etappe 6).

Logins von Assistenzpersonen und Angehörigen legen `sync_assistant_login` bzw. `sync_relative_login` an
und führen E-Mail und Aktiv-Status nach (früher Seiteneffekt von `save()`).
"""

from dataclasses import dataclass
from datetime import datetime

from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from storage.master_data import models as db_master
from utilities import clock
from utilities.errors import InvalidInput, NotFound, RuleViolation
from utilities.security import Context, Role


def build_context(user, tenant_id: int | None = None) -> Context:
    """Kontext eines Logins; mit `tenant_id` für einen Mandanten der Adresse (fremd → `NotFound`)."""
    if user is None or not getattr(user, "is_authenticated", False) or not user.is_active:
        context = Context.anonymous()
    elif user.is_superuser:  # SEC-07: Mandantenrechte nur während einer Freischaltung
        elevated = frozenset(_active_elevations().filter(user=user).values_list("insured_person_id", flat=True))
        context = Context(user_id=user.pk, roles=frozenset({Role.SYSTEM_ADMINISTRATOR}),
                          administered_tenant_ids=elevated, elevated_tenant_ids=elevated)
    else:
        assignments = list(db_master.Assignment.objects.filter(relative__user=user, relative__active=True)
                           .values_list("insured_person_id", "administration"))
        administered = frozenset(m for m, administration in assignments if administration)
        assigned = frozenset(m for m, _ in assignments)
        employments = frozenset(db_master.Employment.objects.filter(assistant__user=user, active=True)
                                .values_list("pk", flat=True))
        roles = {role for role, present in [(Role.ADMINISTRATION, administered), (Role.RELATIVE, assigned),
                                             (Role.ASSISTANT, employments)] if present}
        context = Context(user_id=user.pk, roles=frozenset(roles), administered_tenant_ids=administered,
                          assigned_tenant_ids=assigned, employment_ids=employments)
    return context if tenant_id is None else context.for_tenant(tenant_id)


def _sync_login(record, first_name: str, last_name: str) -> int:
    """Login zum Datensatz anlegen bzw. E-Mail, Name und Aktiv-Status nachführen; ohne Passwort (Login-Link)."""
    user, new = record.user, False
    if user is None:
        user, _ = get_user_model().objects.get_or_create(username=record.email.lower(),
                                                         defaults={"email": record.email})
        new = True
        user.set_unusable_password()
        type(record).objects.filter(pk=record.pk).update(user=user)
        record.user = user
    changes = {"email": record.email, "first_name": first_name, "last_name": last_name, "is_active": record.active}
    changed = [field for field, value in changes.items() if getattr(user, field) != value]
    for field in changed:
        setattr(user, field, changes[field])
    if new or changed:
        user.save()
    return user.pk


def sync_assistant_login(assistant_id: int) -> int:
    """STA-02: Login der Assistenzperson (Benutzername = E-Mail); liefert die Benutzer-ID."""
    person = db_master.Assistant.objects.select_related("user").get(pk=assistant_id)
    return _sync_login(person, person.first_name, person.name)


def sync_relative_login(relative_id: int) -> int:
    """HE-05, MAN-04: Login der angehörigen Person; liefert die Benutzer-ID."""
    person = db_master.Relative.objects.select_related("user").get(pk=relative_id)
    return _sync_login(person, person.first_name, person.name)


def build_context_for_login(user_id: int, tenant_id: int | None = None) -> Context:
    """Kontext eines Logins ohne Anfrage (Betrieb, `cli`); unbekanntes Login → anonym."""
    return build_context(get_user_model().objects.filter(pk=user_id).first(), tenant_id)


def set_up_system_administrator(username: str, email: str, password: str | None,
                                initial_password: str) -> tuple[int, str | None]:
    """Login des Systemadministrators anlegen; ein bestehendes bleibt bis auf ein ausdrücklich gegebenes
    `password` unverändert, ein neues ohne `password` erhält `initial_password`.
    Liefert die Benutzer-ID und das gesetzte Passwort (None = unverändert)."""
    user, new = get_user_model().objects.get_or_create(username=username, defaults={
        "is_staff": True, "is_superuser": True, "email": email})
    if not user.is_superuser:  # nie ein anderes Login übernehmen (z. B. eine Assistenzperson)
        raise RuleViolation(f"Der Benutzername {username} gehört zu einem anderen Login.")
    if password is None and new:
        password = initial_password
    if password is not None:
        user.set_password(password)
        user.save()
    return user.pk, password


# --- Anmeldung (AccessManager) ------------------------------------------------------------------

@dataclass(frozen=True)
class Login:
    user_id: int
    email: str
    last_login: datetime | None
    system_administrator: bool
    username: str = ""


def _login(user) -> Login:
    return Login(user.pk, user.email, user.last_login, user.is_superuser, user.username)


def find_active_login(email: str) -> Login | None:
    user = get_user_model().objects.filter(email__iexact=email, is_active=True).first()
    return None if user is None else _login(user)


def get_active_login(user_id) -> Login | None:
    user = get_user_model().objects.filter(pk=user_id, is_active=True).first() if isinstance(user_id, int) else None
    return None if user is None else _login(user)


# --- Eigenes Konto (SEC-08) -----------------------------------------------------------------------

@dataclass(frozen=True)
class OwnAccount:
    user_id: int
    full_name: str
    email: str
    system_administrator: bool
    assistant: bool
    relative: bool


def get_own_account(user_id: int | None) -> OwnAccount:
    """SEC-08: eigenes, aktives Login mit seinen Profilen; sonst `NotFound`."""
    user = get_user_model().objects.filter(pk=user_id, is_active=True).first() if user_id else None
    if user is None:
        raise NotFound
    return OwnAccount(user.pk, user.get_full_name(), user.email, user.is_superuser,
                      db_master.Assistant.objects.filter(user=user).exists(),
                      db_master.Relative.objects.filter(user=user).exists())


def is_email_taken(email: str, user_id: int) -> bool:
    """SEC-08: Adresse (oder Benutzername) gehört schon einem anderen Login bzw. einer anderen Person."""
    others = get_user_model().objects.exclude(pk=user_id)
    return (others.filter(Q(email__iexact=email) | Q(username__iexact=email)).exists()
            or db_master.Assistant.objects.filter(email__iexact=email).exclude(user_id=user_id).exists()
            or db_master.Relative.objects.filter(email__iexact=email).exclude(user_id=user_id).exists())


def change_email(user_id: int, old_email: str, new_email: str) -> bool:
    """SEC-08: E-Mail des Logins und seiner Profile (Assistenzperson, angehörige Person) ändern; der Benutzername
    folgt der Adresse. Nur wenn das Login noch aktiv ist und die bisherige Adresse hat (Link einmal verwendbar)."""
    with transaction.atomic():
        user = (get_user_model().objects.select_for_update()
                .filter(pk=user_id, is_active=True, is_superuser=False, email__iexact=old_email).first())
        if user is None:
            return False
        user.email, user.username = new_email, new_email.lower()
        user.save(update_fields=["email", "username"])
        db_master.Assistant.objects.filter(user=user).update(email=new_email)
        db_master.Relative.objects.filter(user=user).update(email=new_email)
    return True


def check_password(username: str, password: str) -> Login | None:
    user = authenticate(username=username, password=password)
    return None if user is None or not user.is_active else _login(user)


def verify_password(user_id: int, password: str) -> bool:
    """SEC-01: bisheriges Passwort eines Logins prüfen (eigenes Passwort ändern)."""
    user = get_user_model().objects.filter(pk=user_id).first()
    return user is not None and user.check_password(password)


def get_assignment_login(context: Context, assignment_id: int) -> Login | None:
    """Aktives Login der angehörigen Person einer Zuordnung des Mandanten (fremde Zuordnung → `NotFound`)."""
    context.require_administration()
    z = (db_master.Assignment.objects.filter(pk=assignment_id, insured_person_id=context.tenant_id)
         .select_related("relative__user").first())
    if z is None:
        raise NotFound
    user = z.relative.user
    if user is None or not user.is_active or not z.relative.active:
        return None
    return _login(user)


def has_relative_profile(user_id: int | None) -> bool:
    """Login gehört einer angehörigen Person (auch ohne Zuordnung)."""
    return user_id is not None and db_master.Relative.objects.filter(user_id=user_id).exists()


# --- Zweiter Faktor (SEC-01) --------------------------------------------------------------------

@dataclass(frozen=True)
class SecondFactor:
    secret: str | None  # None: Einrichtung offen, noch kein Schlüssel angezeigt
    confirmed: bool
    last_step: int
    setup_until: datetime | None = None  # Frist für die Einrichtung (nur solange nicht bestätigt)


def get_second_factor(user_id: int) -> SecondFactor | None:
    """None: kein zweiter Faktor und keine offene Einrichtung (Einrichtung erst nach dem Zurücksetzen)."""
    z = db_master.SecondFactor.objects.filter(user_id=user_id).first()
    return None if z is None else SecondFactor(z.secret or None, z.confirmed_at is not None,
                                               z.last_step, z.setup_until)


def start_second_factor(user_id: int, secret: str) -> None:
    """Schlüssel einer offenen Einrichtung festlegen; ein bereits angezeigter (noch nicht bestätigter) bleibt."""
    db_master.SecondFactor.objects.filter(user_id=user_id, secret="", confirmed_at=None).update(secret=secret)


def _open_second_factor_setup(user, setup_until: datetime) -> None:
    """Bisherigen Schlüssel verwerfen; die nächste Anmeldung richtet den zweiten Faktor bis `setup_until` neu ein."""
    db_master.SecondFactor.objects.update_or_create(user=user, defaults={
        "secret": "", "confirmed_at": None, "last_step": 0, "setup_until": setup_until})


def record_second_factor_use(user_id: int, step: int) -> None:
    """Code mit Zeitschritt `step` verbraucht; beim ersten Mal gilt der Faktor als eingerichtet."""
    z = db_master.SecondFactor.objects.get(user_id=user_id)
    z.last_step = step
    if z.confirmed_at is None:
        z.confirmed_at = clock.now()
    z.save()


# --- Konten (Systembereich, MAN-15) -------------------------------------------------------------

ROLE_SYSTEM, ROLE_ASSISTANT, ROLE_RELATIVE, ROLE_NONE = "system", "assistant", "relative", ""


@dataclass(frozen=True)
class AccountEntry:
    user_id: int
    username: str
    email: str
    name: str
    role: str  # ROLE_*
    administration: bool  # angehörige Person mit Verwaltungsrecht bei mindestens einem Mandanten
    active: bool
    last_login: datetime | None
    second_factor: bool  # eingerichtet

    @property
    def system_account(self) -> bool:
        return self.role == ROLE_SYSTEM


def _account(user) -> AccountEntry:
    if user.is_superuser:
        role = ROLE_SYSTEM
    elif hasattr(user, "assistant"):
        role = ROLE_ASSISTANT
    elif hasattr(user, "relative"):
        role = ROLE_RELATIVE
    else:
        role = ROLE_NONE
    administration = role == ROLE_RELATIVE and user.relative.assignments.filter(administration=True).exists()
    z = getattr(user, "second_factor", None)
    return AccountEntry(user.pk, user.username, user.email, user.get_full_name(), role, administration,
                        user.is_active, user.last_login, z is not None and z.confirmed_at is not None)


def _users(context: Context):
    context.require_system_administrator()
    return get_user_model().objects.select_related("assistant", "relative", "second_factor")


def list_accounts(context: Context) -> list[AccountEntry]:
    """Alle Logins, Systemadministratoren zuerst (nur Systemadministrator)."""
    return sorted((_account(u) for u in _users(context)),
                  key=lambda a: (not a.system_account, not a.active, a.username))


def get_account(context: Context, user_id: int) -> AccountEntry:
    user = _users(context).filter(pk=user_id).first()
    if user is None:
        raise NotFound
    return _account(user)


def _check_password(password: str, user=None) -> None:
    try:
        validate_password(password, user)
    except ValidationError as e:
        raise InvalidInput({"password": list(e.messages)})


def create_system_administrator(context: Context, username: str, email: str, password: str,
                                setup_until: datetime) -> int:
    """Neues Konto; den zweiten Faktor richtet es bis `setup_until` bei der ersten Anmeldung ein."""
    users = _users(context)
    if users.filter(username__iexact=username).exists():
        raise InvalidInput({"username": ["Dieser Benutzername ist bereits vergeben."]})
    _check_password(password)
    user = users.create(username=username, email=email, is_staff=True, is_superuser=True)
    user.set_password(password)
    user.save()
    _open_second_factor_setup(user, setup_until)
    return user.pk


def _system_user(context: Context, user_id: int):
    """Login eines Systemadministrators; Logins von Personen folgen dem Aktiv-Status der Person."""
    user = _users(context).filter(pk=user_id, is_superuser=True).first()
    if user is None:
        raise NotFound
    return user


def set_account_active(context: Context, user_id: int, active: bool) -> None:
    user = _system_user(context, user_id)
    user.is_active = active
    user.save(update_fields=["is_active"])


def set_password(context: Context, user_id: int, password: str) -> None:
    user = _system_user(context, user_id)
    _check_password(password, user)
    user.set_password(password)
    user.save()


def reset_second_factor(context: Context, user_id: int, setup_until: datetime) -> None:
    """Nächste Anmeldung richtet den zweiten Faktor neu ein (bis `setup_until`)."""
    _open_second_factor_setup(_system_user(context, user_id), setup_until)


def find_system_administrator(username: str) -> int | None:
    """Betrieb: Benutzer-ID eines Systemadministrators (auch inaktiv)."""
    return get_user_model().objects.filter(username=username, is_superuser=True).values_list("pk", flat=True).first()


# --- Fehlversuche (SEC-01) ----------------------------------------------------------------------

@dataclass(frozen=True)
class LoginAttempts:
    failed: int
    locked_until: datetime | None


def get_login_attempts(user_id: int) -> LoginAttempts:
    a = db_master.LoginAttempts.objects.filter(user_id=user_id).first()
    return LoginAttempts(0, None) if a is None else LoginAttempts(a.failed, a.locked_until)


def save_login_attempts(user_id: int, attempts: LoginAttempts) -> None:
    db_master.LoginAttempts.objects.update_or_create(user_id=user_id, defaults={
        "failed": attempts.failed, "locked_until": attempts.locked_until})


# --- Freischaltung des Systemadministrators (SEC-07) ---------------------------------------------

@dataclass(frozen=True)
class Elevation:
    id: int
    tenant_id: int
    tenant_name: str
    username: str
    reason: str
    started_at: datetime
    expires_at: datetime
    ended_at: datetime | None

    @property
    def end(self) -> datetime:
        """Tatsächliches bzw. geplantes Ende."""
        return self.ended_at or self.expires_at

    @property
    def active(self) -> bool:
        return self.ended_at is None and clock.now() < self.expires_at


def _active_elevations():
    return db_master.AccessElevation.objects.filter(ended_at__isnull=True, expires_at__gt=clock.now())


def _elevation(e) -> Elevation:
    return Elevation(e.pk, e.insured_person_id, str(e.insured_person), e.username, e.reason, e.started_at,
                     e.expires_at, e.ended_at)


def start_elevation(context: Context, tenant_id: int, reason: str, expires_at: datetime) -> int:
    """Neue Freischaltung des angemeldeten Systemadministrators; eine laufende für denselben Mandanten endet."""
    context.require_system_administrator()
    tenant = db_master.InsuredPerson.objects.filter(pk=tenant_id).first()  # auch inaktive (wieder aktivieren)
    if tenant is None:
        raise NotFound
    user = get_user_model().objects.get(pk=context.user_id)
    now = clock.now()
    _active_elevations().filter(user=user, insured_person=tenant).update(ended_at=now)
    return db_master.AccessElevation.objects.create(user=user, username=user.username, insured_person=tenant,
                                                    reason=reason.strip(), started_at=now, expires_at=expires_at).pk


def end_elevation(context: Context, elevation_id: int) -> None:
    """Eigene laufende Freischaltung vorzeitig beenden."""
    context.require_system_administrator()
    if not _active_elevations().filter(pk=elevation_id, user_id=context.user_id).update(ended_at=clock.now()):
        raise NotFound


def list_own_active_elevations(context: Context) -> list[Elevation]:
    """Laufende Freischaltungen des angemeldeten Systemadministrators (roter Rand, Systembereich)."""
    if not context.is_system_administrator:
        return []
    qs = _active_elevations().filter(user_id=context.user_id).select_related("insured_person")
    return [_elevation(e) for e in qs.order_by("expires_at")]


def list_elevations(context: Context, limit: int = 200) -> list[Elevation]:
    """Protokoll: in einem Mandanten dessen Freischaltungen (Verwaltung), im Systembereich alle."""
    qs = db_master.AccessElevation.objects.select_related("insured_person")
    if context.tenant_id is not None:
        context.require_administration()
        qs = qs.filter(insured_person_id=context.tenant_id)
    else:
        context.require_system_administrator()
    return [_elevation(e) for e in qs[:limit]]


# --- Login per QR-Code (SEC-09) -------------------------------------------------------------------

@dataclass(frozen=True)
class QrLogin:
    """Assistenzperson hinter einem Login-QR; `login` None = Person oder Login inaktiv."""
    assistant_id: int
    first_name: str
    login: Login | None
    sent_at: datetime | None


def _qr_assistant(context: Context, employment_id: int | None):
    """Verwaltung: Person einer Anstellung des Mandanten; ohne Anstellung: die eigene Person (Mein Konto)."""
    if employment_id is None:
        assistant = db_master.Assistant.objects.filter(user_id=context.user_id, active=True).first() \
            if context.user_id else None
    else:
        context.require_administration()
        employment = (db_master.Employment.objects.filter(pk=employment_id, insured_person_id=context.tenant_id)
                      .select_related("assistant").first())
        assistant = employment.assistant if employment else None
    if assistant is None:
        raise NotFound
    return assistant


def get_login_qr_key(context: Context, employment_id: int | None, make_key) -> tuple[str, str]:
    """Schlüssel und Name; fehlt der Schlüssel, wird er mit `make_key()` erzeugt."""
    assistant = _qr_assistant(context, employment_id)
    if not assistant.login_qr_key:
        assistant.login_qr_key = make_key()
        assistant.save(update_fields=["login_qr_key"])
    return assistant.login_qr_key, str(assistant)


def renew_login_qr_key(context: Context, employment_id: int | None, make_key) -> None:
    """Neuer Schlüssel; der bisherige Code ist sofort ungültig."""
    assistant = _qr_assistant(context, employment_id)
    assistant.login_qr_key = make_key()
    assistant.save(update_fields=["login_qr_key"])


def find_login_qr(key: str) -> QrLogin | None:
    assistant = db_master.Assistant.objects.filter(login_qr_key=key).select_related("user").first() if key else None
    if assistant is None:
        return None
    user = assistant.user
    active = assistant.active and user is not None and user.is_active
    return QrLogin(assistant.pk, assistant.first_name, _login(user) if active else None, assistant.login_qr_sent_at)


def mark_login_qr_used(assistant_id: int, now: datetime) -> None:
    db_master.Assistant.objects.filter(pk=assistant_id).update(login_qr_sent_at=now)


def get_qr_display_key(context: Context) -> str | None:
    """SEC-09: Schlüssel der QR-Anzeige des Mandanten (nur Verwaltung)."""
    context.require_administration()
    return db_master.InsuredPerson.objects.filter(pk=context.tenant_id).values_list("qr_display_key", flat=True).first()


def set_qr_display_key(context: Context, key: str | None) -> None:
    context.require_administration()
    db_master.InsuredPerson.objects.filter(pk=context.tenant_id).update(qr_display_key=key)


def list_qr_display(key: str, make_key) -> list[tuple[str, str]] | None:
    """SEC-09: (Name, Login-QR-Schlüssel) der aktiven Assistenzpersonen des Mandanten mit diesem Anzeige-Schlüssel;
    None = unbekannter Schlüssel. Fehlende Login-QR-Schlüssel werden erzeugt."""
    tenant = db_master.InsuredPerson.objects.filter(qr_display_key=key, active=True).first() if key else None
    if tenant is None:
        return None
    assistants = (db_master.Assistant.objects.filter(
        employments__insured_person=tenant, employments__active=True, active=True, user__is_active=True)
        .distinct().order_by("first_name", "name"))
    result = []
    for assistant in assistants:
        if not assistant.login_qr_key:
            assistant.login_qr_key = make_key()
            assistant.save(update_fields=["login_qr_key"])
        result.append((str(assistant), assistant.login_qr_key))
    return result
