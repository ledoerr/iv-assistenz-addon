"""NFA-07 AccessManager: Anmeldung mit Login-Link (SEC-01), Anmeldung des Systemadministrators mit Passwort und
zweitem Faktor (SEC-01, MAN-15) sowie die Konten im Systembereich.

Der Login-Link ist 15 Minuten gültig und nach einer Anmeldung verbraucht (er enthält den Stand der letzten
Anmeldung). Im Browser, der ihn angefordert hat (Cookie mit Zufallswert, im Link als Hashwert), meldet er
sofort an; sonst erst nach dem Knopf «Anmelden», damit Link-Prüfer von E-Mail-Diensten ihn nicht verbrauchen
(SEC-10). Ob eine Adresse bekannt ist, verrät die Anfrage nicht (gleiche Antwort für alle Adressen).
Der Systemadministrator meldet sich nur mit Passwort und Einmal-Code (TOTP) an, nie mit dem Link. Den zweiten
Faktor richtet er innerhalb von 24 Stunden nach dem Anlegen bzw. Zurücksetzen ein; Einrichten und Zurücksetzen
meldet eine E-Mail an die Adresse des Kontos. Die Verben für den Betrieb stehen im `OperationsManager`.
"""

import hashlib
import hmac
import secrets
from dataclasses import dataclass

from django.conf import settings
from django.template.loader import render_to_string
from django.urls import reverse

from engines import rules
from resource_access import account
from resource_access.account import AccountEntry, OwnAccount
from utilities import clock, notification, pdf_renderer, qr, tokens, totp
from utilities.email_addresses import PLACEHOLDER_NOTICE, is_placeholder_email
from utilities.errors import InvalidInput, NotFound, RuleViolation
from utilities.security import Context

SALT = "iv-assistenz-login-link"
INVALID_LINK = "Der Link ist ungültig oder abgelaufen. Bitte neuen Link anfordern."
INVALID_PASSWORD = "Benutzername oder Passwort ist falsch."
INVALID_CODE = "Der Code stimmt nicht. Bitte den aktuellen Code aus der Authenticator-App eingeben."
LOCKED = "Zu viele Fehlversuche. Die Anmeldung ist für 15 Minuten gesperrt."
SETUP_EXPIRED = ("Die Frist zum Einrichten des zweiten Faktors (24 Stunden) ist abgelaufen. Ein anderer "
                 "Systemadministrator setzt ihn zurück, sonst auf dem Server: manage.py reset_second_factor.")
INVALID_CURRENT_PASSWORD = "Das bisherige Passwort stimmt nicht."
#: SEC-08: Bestätigung einer neuen E-Mail-Adresse
EMAIL_SALT = "iv-assistenz-email-aendern"
EMAIL_LINK_SECONDS = 24 * 60 * 60
INVALID_EMAIL_LINK = "Der Bestätigungslink ist ungültig, abgelaufen oder schon verwendet."
#: SEC-11: Adresse mit der Endung .invalid
EMAIL_PLACEHOLDER = "An diese Adresse können keine E-Mails zugestellt werden."
QR_PLACEHOLDER = "Für Sie ist noch keine E-Mail-Adresse hinterlegt. Bitte bei der Verwaltung melden."
EMAIL_TAKEN = "Diese Adresse wird bereits für ein anderes Konto verwendet."
#: Name in der Authenticator-App
ISSUER = "IV-Assistenz"
#: SEC-07: Schieberegler der Freischaltung (Minuten)
ELEVATION_STEP_MINUTES = rules.ELEVATION_STEP_MINUTES
ELEVATION_MAX_MINUTES = rules.ELEVATION_MAX_MINUTES
ELEVATION_DEFAULT_MINUTES = rules.ELEVATION_DEFAULT_MINUTES


#: SEC-09: Sperre nach einer Anfrage über den Login-QR
QR_RESEND = ("Der Login-Link wurde eben verschickt. Bitte E-Mail (auch den Spam-Ordner) prüfen oder in "
             "2 Minuten erneut versuchen.")


@dataclass(frozen=True)
class LoginQr:
    """SEC-09: Login-QR einer Assistenzperson: Adresse und Code als SVG."""

    full_name: str
    url: str
    svg: str


@dataclass(frozen=True)
class LoginQrRequest:
    """SEC-09: Seite hinter dem Code; `masked_email` None = Person oder Login inaktiv oder nur eine
    Platzhalter-Adresse hinterlegt (`placeholder`, SEC-11)."""

    first_name: str
    masked_email: str | None
    placeholder: bool = False


def _new_key() -> str:
    return secrets.token_urlsafe(16)


def _absolute(path: str) -> str:
    return settings.BASIS_URL.rstrip("/") + path


def _login_qr(name: str, key: str) -> LoginQr:
    url = _absolute(reverse("login_qr", args=[key]))
    return LoginQr(name, url, qr.make_svg(url))


@dataclass(frozen=True)
class PendingLogin:
    """Passwort stimmt; die Anmeldung braucht noch den Code (`second_factor_ready` False: erst einrichten)."""

    user_id: int
    second_factor_ready: bool


@dataclass(frozen=True)
class SecondFactorSetup:
    key: str  # in Vierergruppen zum Abtippen
    uri: str  # otpauth://… für Authenticator-Apps


@dataclass(frozen=True)
class ElevationInput:
    """SEC-07: Freischaltung für einen Mandanten; Passwort und Code bestätigen die Person erneut."""

    tenant_id: int
    reason: str
    minutes: int
    password: str
    code: str


@dataclass(frozen=True)
class SystemAdministratorInput:
    username: str
    email: str
    password: str


def _state(login: account.Login) -> str:
    return login.last_login.isoformat() if login.last_login else "nie"


#: Bereich nach der Anmeldung
START_ADMINISTRATION, START_RELATIVE, START_ASSISTANT = "administration", "relative", "assistant"


class AccessManager:
    def __init__(self, context: Context):
        self.context = context

    @staticmethod
    def get_context(user, tenant_id: int | None = None) -> Context:
        """Rechte eines Logins (MAN-04 bis MAN-06); mit `tenant_id` für den Mandanten der Adresse
        (fremd → `NotFound`)."""
        return account.build_context(user, tenant_id)

    def get_start_area(self) -> str:
        """Bereich der Startseite: Verwaltung, sonst HE für Angehörige (HE-05), sonst Erfassung."""
        if self.context.is_administration:
            return START_ADMINISTRATION
        if account.has_relative_profile(self.context.user_id):
            return START_RELATIVE
        return START_ASSISTANT

    def send_login_link(self, email: str, browser_key: str | None = None) -> None:
        """Schickt den Link, falls ein aktives Login mit dieser Adresse besteht; sonst geschieht nichts.
        Der Systemadministrator erhält keinen Link (SEC-01: Passwort und Code). `browser_key`: Zufallswert des
        anfordernden Browsers; dort meldet der Link ohne Knopf an (SEC-10)."""
        login = account.find_active_login(email)
        if login is not None and not login.system_administrator:
            _send(login, browser_key)

    def send_login_link_to_relative(self, assignment_id: int) -> str:
        """MAN-13: Die Verwaltung schickt einer angehörigen Person den Link; liefert die Adresse."""
        login = account.get_assignment_login(self.context, assignment_id)
        if login is None:
            raise RuleViolation("Die Person hat keinen aktiven Login.")
        if is_placeholder_email(login.email):
            raise RuleViolation(f"{PLACEHOLDER_NOTICE}.")
        _send(login)
        return login.email

    # --- Login per QR-Code (SEC-09) ---------------------------------------------------------------

    def show_login_qr(self, employment_id: int | None = None) -> LoginQr:
        """Login-QR einer Anstellung des Mandanten (Verwaltung) bzw. ohne Anstellung der eigene (Mein Konto)."""
        key, name = account.get_login_qr_key(self.context, employment_id, _new_key)
        return _login_qr(name, key)

    def renew_login_qr(self, employment_id: int | None = None) -> None:
        """Neuer Code; der bisherige (Kärtchen, Anzeige) ist sofort ungültig."""
        account.renew_login_qr_key(self.context, employment_id, _new_key)

    def create_login_qr_card(self, employment_id: int | None = None) -> bytes:
        """Kärtchen mit dem Login-QR als PDF zum Ausdrucken oder Weiterleiten."""
        qr = self.show_login_qr(employment_id)
        return pdf_renderer.render_pdf(render_to_string("verwaltung/login_qr_pdf.html", {"qr": qr}))

    @staticmethod
    def show_login_qr_request(key: str) -> LoginQrRequest | None:
        """Seite hinter dem Code: Vorname und angedeutete Adresse; None = unbekannter Code."""
        found = account.find_login_qr(key)
        if found is None:
            return None
        if found.login and is_placeholder_email(found.login.email):
            return LoginQrRequest(found.first_name, None, placeholder=True)
        return LoginQrRequest(found.first_name, rules.mask_email(found.login.email) if found.login else None)

    @staticmethod
    def send_login_link_by_qr(key: str, browser_key: str | None = None) -> str:
        """Schickt den Login-Link an die Adresse der Person hinter dem Code; liefert die angedeutete Adresse.
        Inaktive Person oder unbekannter Code → `NotFound`; innerhalb von 2 Minuten erneut oder nur eine
        Platzhalter-Adresse (SEC-11) → `RuleViolation`."""
        found = account.find_login_qr(key)
        if found is None or found.login is None:
            raise NotFound
        if is_placeholder_email(found.login.email):
            raise RuleViolation(QR_PLACEHOLDER)
        now = clock.now()
        if not rules.can_send_login_qr_link(found.sent_at, now):
            raise RuleViolation(QR_RESEND)
        account.mark_login_qr_used(found.assistant_id, now)
        _send(found.login, browser_key)
        return rules.mask_email(found.login.email)

    def show_qr_display_settings(self) -> str | None:
        """Adresse der QR-Anzeige des Mandanten (für Home Assistant); None = ausgeschaltet."""
        key = account.get_qr_display_key(self.context)
        return _absolute(reverse("qr_anzeige", args=[key])) if key else None

    def renew_qr_display(self) -> str:
        """QR-Anzeige einschalten bzw. neue Adresse (die bisherige ist sofort ungültig)."""
        account.set_qr_display_key(self.context, _new_key())
        return self.show_qr_display_settings()

    def disable_qr_display(self) -> None:
        account.set_qr_display_key(self.context, None)

    @staticmethod
    def show_qr_display(key: str) -> list[LoginQr] | None:
        """Codes aller aktiven Assistenzpersonen des Mandanten; None = unbekannte oder ausgeschaltete Anzeige."""
        entries = account.list_qr_display(key, _new_key)
        return None if entries is None else [_login_qr(name, k) for name, k in entries]

    @staticmethod
    def check_login_link(token: str, browser_key: str | None) -> bool:
        """SEC-10: True = der Link wird im Browser geöffnet, der ihn angefordert hat, und meldet sofort an;
        False = erst nach dem Knopf «Anmelden». Ungültig, abgelaufen oder verbraucht → `RuleViolation`."""
        expected = _check_link(token)[0].get("b")
        return bool(expected and browser_key) and hmac.compare_digest(expected, _browser_hash(browser_key))

    @staticmethod
    def log_in_with_link(token: str) -> Context:
        return Context(user_id=_check_link(token)[1].user_id)

    def show_own_account(self) -> OwnAccount:
        """SEC-08: Name und E-Mail des angemeldeten Logins."""
        return account.get_own_account(self.context.user_id)

    def request_email_change(self, email: str) -> None:
        """SEC-08: neue Adresse eintragen; sie gilt erst, wenn der Link an die neue Adresse bestätigt ist (24 Stunden
        gültig, einmal verwendbar). Die bisherige Adresse erhält einen Hinweis. Nicht für den Systemadministrator."""
        own = self.show_own_account()
        if own.system_administrator:
            raise RuleViolation("Die Adresse des Systemadministrators wird im Systembereich gepflegt.")
        email = email.strip()
        if email.lower() == own.email.lower():
            raise InvalidInput({"email": ["Das ist bereits Ihre Adresse."]})
        if is_placeholder_email(email):  # SEC-11: liesse sich nie bestätigen
            raise InvalidInput({"email": [EMAIL_PLACEHOLDER]})
        if account.is_email_taken(email, own.user_id):
            raise InvalidInput({"email": [EMAIL_TAKEN]})
        token = tokens.sign({"u": own.user_id, "o": own.email, "n": email}, EMAIL_SALT)
        link = settings.BASIS_URL.rstrip("/") + reverse("konto:email", args=[token])
        notification.send_message(
            email, "Neue E-Mail-Adresse bestätigen",
            f"Guten Tag\n\nBitte bestätigen Sie Ihre neue Adresse für die Assistenz-Zeiterfassung (24 Stunden gültig):"
            f"\n\n{link}\n\nErst danach gehen Login-Links an diese Adresse.\n")
        notification.send_message(
            own.email, "Änderung Ihrer E-Mail-Adresse",
            f"Guten Tag\n\nFür Ihr Konto wurde die neue Adresse {email} eingetragen. Sie gilt, sobald sie bestätigt "
            f"ist. Falls Sie das nicht waren, melden Sie sich bitte bei der Verwaltung.\n")

    @staticmethod
    def confirm_email_change(token: str) -> str:
        """SEC-08: neue Adresse bestätigen; liefert sie. Ungültig, abgelaufen oder verbraucht → `RuleViolation`."""
        data = tokens.unsign(token, EMAIL_SALT, EMAIL_LINK_SECONDS)
        if not data:
            raise RuleViolation(INVALID_EMAIL_LINK)
        if account.is_email_taken(data["n"], data["u"]):
            raise RuleViolation(EMAIL_TAKEN)
        if not account.change_email(data["u"], data["o"], data["n"]):
            raise RuleViolation(INVALID_EMAIL_LINK)
        return data["n"]

    @staticmethod
    def log_in_with_password(username: str, password: str) -> PendingLogin:
        """Erster Schritt, nur für den Systemadministrator; alle anderen melden sich mit dem Link an.
        Fehlversuche zählen pro Konto (zusammen mit dem Code); ein gesperrtes Konto prüft kein Passwort."""
        user_id = account.find_system_administrator(username)
        if user_id is not None:
            _require_not_locked(user_id)
        login = account.check_password(username, password)
        if login is None or not login.system_administrator:
            if user_id is not None:
                _register_failure(user_id)
            raise RuleViolation(INVALID_PASSWORD)
        factor = account.get_second_factor(login.user_id)
        return PendingLogin(login.user_id, factor is not None and factor.confirmed)

    @staticmethod
    def show_second_factor_setup(pending: PendingLogin) -> SecondFactorSetup:
        """Schlüssel für die Authenticator-App, solange der zweite Faktor noch nicht eingerichtet ist."""
        login = _pending_login(pending)
        factor = account.get_second_factor(login.user_id)
        if factor is not None and factor.confirmed:
            raise RuleViolation("Der zweite Faktor ist bereits eingerichtet.")
        _require_setup_open(factor)
        account.start_second_factor(login.user_id, totp.new_secret())
        secret = account.get_second_factor(login.user_id).secret
        return SecondFactorSetup(totp.format_secret(secret), totp.provisioning_uri(secret, login.email or str(
            login.user_id), ISSUER))

    @staticmethod
    def log_in_with_second_factor(pending: PendingLogin, code: str) -> Context:
        """Zweiter Schritt: Code aus der App; der erste gültige Code schliesst auch die Einrichtung ab (nur
        innerhalb der Frist) und meldet sie per E-Mail."""
        login = _pending_login(pending)
        _require_not_locked(login.user_id)
        factor = account.get_second_factor(login.user_id)
        if factor is not None and not factor.confirmed:
            _require_setup_open(factor)
        step = None if factor is None or factor.secret is None else totp.verify(
            factor.secret, code, clock.now().timestamp(), factor.last_step)
        if step is None:
            _register_failure(login.user_id)
            raise RuleViolation(INVALID_CODE)
        account.record_second_factor_use(login.user_id, step)
        account.save_login_attempts(login.user_id, account.LoginAttempts(0, None))
        if not factor.confirmed:
            notification.send_second_factor_notice(login.email, login.username, notification.SECOND_FACTOR_SET_UP)
        return account.build_context_for_login(login.user_id)

    # --- Freischaltung (SEC-07) -------------------------------------------------------------------

    def elevate(self, data: ElevationInput) -> int:
        """Freischaltung für einen Mandanten: Begründung, Dauer bis 4 Stunden, erneut Passwort und Einmal-Code.
        Falsches Passwort oder falscher Code zählen als Fehlversuch der Anmeldung (SEC-01)."""
        self.context.require_system_administrator()
        problem = rules.check_elevation_reason(data.reason)
        if problem:
            raise InvalidInput({"reason": [problem]})
        try:
            expires_at = rules.calculate_elevation_end(clock.now(), data.minutes)
        except ValueError as e:
            raise InvalidInput({"minutes": [str(e)]})
        user_id = self.context.user_id
        _require_not_locked(user_id)
        if not account.verify_password(user_id, data.password):
            _register_failure(user_id)
            raise InvalidInput({"password": [INVALID_CURRENT_PASSWORD]})
        factor = account.get_second_factor(user_id)
        step = None if factor is None or not factor.confirmed or not factor.secret else totp.verify(
            factor.secret, data.code, clock.now().timestamp(), factor.last_step)
        if step is None:
            _register_failure(user_id)
            raise InvalidInput({"code": [INVALID_CODE]})
        account.record_second_factor_use(user_id, step)
        account.save_login_attempts(user_id, account.LoginAttempts(0, None))
        return account.start_elevation(self.context, data.tenant_id, data.reason, expires_at)

    def end_elevation(self, elevation_id: int) -> None:
        account.end_elevation(self.context, elevation_id)

    def list_active_elevations(self) -> list[account.Elevation]:
        """Laufende eigene Freischaltungen (leer für alle anderen Rollen)."""
        return account.list_own_active_elevations(self.context)

    def list_elevation_log(self) -> list[account.Elevation]:
        """Protokoll der Freischaltungen: im Mandanten für dessen Verwaltung, sonst für den Systemadministrator."""
        return account.list_elevations(self.context)

    # --- Konten (Systembereich, MAN-15) ------------------------------------------------------------

    def list_accounts(self) -> list[AccountEntry]:
        return account.list_accounts(self.context)

    def create_system_administrator(self, data: SystemAdministratorInput) -> int:
        """Den zweiten Faktor richtet das neue Konto innerhalb von 24 Stunden bei der ersten Anmeldung ein."""
        return account.create_system_administrator(self.context, data.username, data.email, data.password,
                                                   rules.calculate_second_factor_setup_deadline(clock.now()))

    def _require_other(self, user_id: int) -> None:
        account.get_account(self.context, user_id)  # nur Systemadministrator, unbekannt → NotFound
        if not rules.can_lock_account(account_user_id=user_id, user_id=self.context.user_id):
            raise RuleViolation("Das eigene Login ändert ein anderer Systemadministrator.")

    def set_account_active(self, user_id: int, active: bool) -> None:
        self._require_other(user_id)
        account.set_account_active(self.context, user_id, active)

    def set_password(self, user_id: int, password: str, current_password: str | None = None) -> None:
        """Das eigene Passwort ändert nur, wer das bisherige kennt (SEC-01); ein falsches zählt als Fehlversuch
        der Anmeldung. Anderen Systemadministratoren setzt man das Passwort ohne ihr bisheriges."""
        if user_id == self.context.user_id:
            _require_not_locked(user_id)
            if not account.verify_password(user_id, current_password or ""):
                _register_failure(user_id)
                raise RuleViolation(INVALID_CURRENT_PASSWORD)
        account.set_password(self.context, user_id, password)

    def reset_second_factor(self, user_id: int) -> None:
        """Die nächste Anmeldung des Kontos richtet den zweiten Faktor innerhalb von 24 Stunden neu ein; der
        Inhaber erhält eine E-Mail."""
        self._require_other(user_id)
        account.reset_second_factor(self.context, user_id, rules.calculate_second_factor_setup_deadline(clock.now()))
        entry = account.get_account(self.context, user_id)
        notification.send_second_factor_notice(entry.email, entry.username, notification.SECOND_FACTOR_RESET)


def _require_not_locked(user_id: int) -> None:
    if rules.is_login_locked(account.get_login_attempts(user_id).locked_until, clock.now()):
        raise RuleViolation(LOCKED)


def _register_failure(user_id: int) -> None:
    failed, locked_until = rules.register_failed_login(account.get_login_attempts(user_id).failed, clock.now())
    account.save_login_attempts(user_id, account.LoginAttempts(failed, locked_until))


def _require_setup_open(factor: account.SecondFactor | None) -> None:
    if not rules.is_second_factor_setup_open(factor and factor.setup_until, clock.now()):
        raise RuleViolation(SETUP_EXPIRED)


def _pending_login(pending: PendingLogin) -> account.Login:
    """Login der begonnenen Anmeldung, nur solange es ein aktiver Systemadministrator ist."""
    login = account.get_active_login(pending.user_id)
    if login is None or not login.system_administrator:
        raise RuleViolation(INVALID_PASSWORD)
    return login


def _check_link(token: str) -> tuple[dict, account.Login]:
    data = tokens.unsign(token, SALT, settings.LOGIN_LINK_GUELTIG_SEKUNDEN)
    login = account.get_active_login(data.get("u")) if data else None
    if login is None or data.get("s") != _state(login):  # nach einer Anmeldung ist der Link verbraucht
        raise RuleViolation(INVALID_LINK)
    if login.system_administrator:  # SEC-01: nur mit Passwort und zweitem Faktor
        raise RuleViolation(INVALID_LINK)
    return data, login


def _browser_hash(browser_key: str) -> str:
    """Im Link steht nur der Hashwert; der Zufallswert selbst bleibt im Cookie des Browsers."""
    return hashlib.sha256(browser_key.encode()).hexdigest()[:32]


def _send(login: account.Login, browser_key: str | None = None) -> None:
    payload = {"u": login.user_id, "s": _state(login)}
    if browser_key:
        payload["b"] = _browser_hash(browser_key)
    token = tokens.sign(payload, SALT)
    link = _absolute(reverse("konto:link", args=[token]))
    notification.send_message(
        login.email, "Ihr Login-Link für die Assistenz-Zeiterfassung",
        f"Guten Tag\n\nMit diesem Link melden Sie sich an (15 Minuten gültig, einmal verwendbar):\n\n{link}\n")
