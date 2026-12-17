"""Startseite und Anmeldung (SEC-01): Login-Link für alle Personen, Passwort und Code für den Systemadministrator."""

import secrets

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.http import require_POST

from managers.calendar_feed import ASSISTANT, MAX_PAST_MONTHS, CalendarFeedManager
from managers.access import START_ADMINISTRATION, START_ASSISTANT, START_RELATIVE, AccessManager, PendingLogin
from utilities import clock
from utilities.errors import NotFound, RuleViolation
from utilities.security import Context
from web.common.calendar import build_event_link, change_calendar_feed, describe_feed
from web.common.forms import apply_errors
from web.common.security import safe_next

from .forms import CodeForm, EmailChangeForm, LoginLinkForm, PasswordForm

#: Sitzungsschlüssel der begonnenen Anmeldung (Passwort geprüft, Code fehlt)
PENDING = "anmeldung_system"
#: so lange gilt das geprüfte Passwort für die Eingabe des Codes
PENDING_SECONDS = 5 * 60
#: Fehlversuche beim Code, danach wieder mit dem Passwort beginnen
MAX_CODE_ATTEMPTS = 5

#: SEC-10: Cookie mit dem Zufallswert des Browsers, der einen Login-Link angefordert hat
LINK_COOKIE = "login_browser"

START = {START_ADMINISTRATION: "verwaltung:start", START_RELATIVE: "he:aktuell", START_ASSISTANT: "erfassung:aktuell"}


@login_required
def start(request):
    """Verwaltung, sonst HE für Angehörige (HE-05), sonst Erfassung."""
    return redirect(START[AccessManager(AccessManager.get_context(request.user)).get_start_area()])


@login_required
def my_account(request):
    """SEC-08: Name und E-Mail; neue Adresse eintragen (gilt nach Bestätigung per Link)."""
    manager = AccessManager(AccessManager.get_context(request.user))
    try:
        own = manager.show_own_account()
    except NotFound:
        raise Http404
    form = EmailChangeForm(request.POST or None) if not own.system_administrator else None
    if form is not None and request.method == "POST" and form.is_valid():
        try:
            manager.request_email_change(form.cleaned_data["email"])
        except RuleViolation as e:
            apply_errors(form, e)
        else:
            messages.info(request, f"Wir haben einen Bestätigungslink an {form.cleaned_data['email']} geschickt. "
                                   "Bis zur Bestätigung gilt die bisherige Adresse.")
            return redirect("konto:mein")
    login_qr = manager.show_login_qr() if own.assistant else None  # SEC-09
    abos = ([describe_feed(v) for v in CalendarFeedManager(manager.context).show_feeds((ASSISTANT,))]
            if own.assistant else [])  # PLA-15
    return render(request, "registration/mein_konto.html", {
        "konto": own, "form": form, "login_qr": login_qr, "abos": abos, "monate": range(MAX_PAST_MONTHS + 1)})


@login_required
@require_POST
def own_calendar_feed(request):
    """PLA-15: eigenes Kalender-Abo einschalten, erneuern, ausschalten oder die Vergangenheit einstellen."""
    manager = CalendarFeedManager(AccessManager.get_context(request.user))
    try:
        message = change_calendar_feed(manager, ASSISTANT, request.POST)
    except NotFound:
        raise Http404
    except RuleViolation as e:
        messages.error(request, str(e))
    else:
        messages.success(request, message)
    return redirect(reverse("konto:mein") + "#abo-assistant")


def calendar_feed(request, key):
    """PLA-15 bis PLA-17: Kalender-Abo ohne Anmeldung über die geheime Adresse (Google, Apple, Outlook)."""
    document = CalendarFeedManager.build_feed(key, build_event_link)
    if document is None:
        raise Http404
    response = HttpResponse(document.content, content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = f'inline; filename="{document.file_name}"'
    response["Cache-Control"] = "private, max-age=900"
    response["X-Robots-Tag"] = "noindex"
    return response


@login_required
@require_POST
def renew_own_login_qr(request):
    """SEC-09: eigener neuer Login-QR; der bisherige ist sofort ungültig."""
    try:
        AccessManager(AccessManager.get_context(request.user)).renew_login_qr()
    except NotFound:
        raise Http404
    messages.success(request, "Neuer QR-Code erzeugt. Der bisherige gilt nicht mehr.")
    return redirect("konto:mein")


@never_cache
def login_qr(request, key):
    """SEC-09: Seite hinter dem Login-QR. Erst der Knopf (POST) verschickt den Link, damit Vorschauen von
    Messengern oder Scanner-Apps keine E-Mails auslösen."""
    page = AccessManager.show_login_qr_request(key)
    if page is None:
        return render(request, "registration/login_qr.html", {"ungueltig": True}, status=404)
    if request.method == "POST" and page.masked_email:
        browser_key = _browser_key(request)
        try:
            email = AccessManager.send_login_link_by_qr(key, browser_key)
        except RuleViolation as e:
            messages.error(request, str(e))
        except NotFound:
            raise Http404
        else:
            messages.success(request, f"Login-Link an {email} verschickt. Bitte E-Mail öffnen und den Link "
                                      "antippen (15 Minuten gültig).")
        return _remember_browser(redirect("login_qr", key), browser_key)
    return render(request, "registration/login_qr.html", {"page": page})


@never_cache
@xframe_options_exempt
def qr_display(request, key):
    """SEC-09: QR-Codes der aktiven Assistenzpersonen eines Mandanten, z. B. als Webseiten-Karte in Home
    Assistant. Ohne Anmeldung, nur über die geheime Adresse; die Verwaltung erneuert oder schaltet sie aus."""
    codes = AccessManager.show_qr_display(key)
    if codes is None:
        raise Http404
    return render(request, "registration/qr_anzeige.html", {"codes": codes})


def confirm_email(request, token):
    """SEC-08: Bestätigungslink der neuen Adresse (auch ohne Anmeldung, z. B. in einem anderen Browser)."""
    try:
        email = AccessManager.confirm_email_change(token)
    except RuleViolation as e:
        messages.error(request, str(e))
    else:
        messages.success(request, f"Ihre E-Mail-Adresse ist jetzt {email}. Login-Links gehen ab sofort dorthin.")
    return redirect("konto:mein" if request.user.is_authenticated else "login")


def request_login_link(request):
    """Schickt einen einmal verwendbaren Login-Link (15 Minuten gültig)."""
    form = LoginLinkForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        browser_key = _browser_key(request)
        AccessManager(Context.anonymous()).send_login_link(form.cleaned_data["email"], browser_key)
        # Immer dieselbe Antwort, damit nicht erkennbar ist, welche Adressen existieren.
        messages.info(request, "Falls die Adresse bekannt ist, wurde ein Login-Link verschickt.")
        return _remember_browser(redirect("login"), browser_key)
    return render(request, "registration/login.html", {"form": form})


def _browser_key(request) -> str:
    """SEC-10: Zufallswert dieses Browsers (bisheriger aus dem Cookie, sonst neu)."""
    key = request.COOKIES.get(LINK_COOKIE, "")
    return key if 16 <= len(key) <= 64 else secrets.token_urlsafe(16)


def _remember_browser(response, browser_key: str):
    response.set_cookie(LINK_COOKIE, browser_key, max_age=settings.LOGIN_LINK_GUELTIG_SEKUNDEN, httponly=True,
                        secure=settings.SESSION_COOKIE_SECURE, samesite="Lax")
    return response


@never_cache
def log_in_with_link(request, token):
    """SEC-01, SEC-10: Im anfordernden Browser meldet der Link sofort an. Sonst (anderes Gerät, Mail-App mit
    eigenem Browser, Link der Verwaltung, Link-Prüfer eines E-Mail-Diensts) erst der Knopf «Anmelden» (POST)."""
    try:
        if request.method != "POST" and not AccessManager.check_login_link(token, request.COOKIES.get(LINK_COOKIE)):
            return render(request, "registration/login_link.html")
        context = AccessManager.log_in_with_link(token)
    except RuleViolation as e:
        messages.error(request, str(e))
        return redirect("login")
    _start_session(request, context)
    response = redirect("start")
    response.delete_cookie(LINK_COOKIE)
    return response


def _start_session(request, context: Context) -> None:
    login(request, get_user_model().objects.get(pk=context.user_id),
          backend="django.contrib.auth.backends.ModelBackend")


def log_in_with_password(request):
    """SEC-01, Schritt 1: Benutzername und Passwort (nur Systemadministrator)."""
    form = PasswordForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            pending = AccessManager.log_in_with_password(form.cleaned_data["username"], form.cleaned_data["password"])
        except RuleViolation as e:
            form.add_error(None, str(e))
        else:
            request.session.cycle_key()
            request.session[PENDING] = {"u": pending.user_id, "bereit": pending.second_factor_ready,
                                        "t": clock.now().timestamp(), "n": 0, "next": safe_next(request, "")}
            return redirect("konto:code")
    return render(request, "registration/passwort.html", {"form": form, "next": safe_next(request, "")})


def log_in_with_code(request):
    """SEC-01, Schritt 2: Code aus der Authenticator-App; beim ersten Mal zuerst einrichten."""
    data = request.session.get(PENDING)
    if not data or clock.now().timestamp() - data["t"] > PENDING_SECONDS:
        return _restart(request, "Bitte zuerst mit Benutzername und Passwort anmelden.")
    pending = PendingLogin(data["u"], data["bereit"])
    try:
        setup = None if pending.second_factor_ready else AccessManager.show_second_factor_setup(pending)
    except RuleViolation as e:  # Login inzwischen gesperrt
        return _restart(request, str(e))
    form = CodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            context = AccessManager.log_in_with_second_factor(pending, form.cleaned_data["code"])
        except RuleViolation as e:
            data["n"] += 1
            if data["n"] >= MAX_CODE_ATTEMPTS:
                return _restart(request, "Zu viele Fehlversuche. Bitte neu anmelden.")
            request.session[PENDING] = data
            form.add_error(None, str(e))
        else:
            target = data.get("next") or "verwaltung:system"
            request.session.pop(PENDING, None)
            _start_session(request, context)
            return redirect(target)
    return render(request, "registration/code.html", {"form": form, "setup": setup})


def _restart(request, message: str):
    request.session.pop(PENDING, None)
    messages.error(request, message)
    return redirect("konto:passwort")
