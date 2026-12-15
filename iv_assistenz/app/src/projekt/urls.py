"""URL-Wurzel: setzt die Clients (`web/…`) zu den bisherigen Namensräumen zusammen (Adressen unverändert).

Das Django-Admin gibt es nicht mehr (NFA-07 Etappe 6); alte Lesezeichen unter `/admin/` führen in den Systembereich.
"""

from django.urls import include, path, re_path
from django.views.generic import RedirectView

from web.account import urls as account
from web.administration import urls as administration
from web.assistant import urls as assistant
from web.relative import urls as relative
from web.system import urls as system

urlpatterns = account.urlpatterns + [
    path("erfassung/", include((assistant.urlpatterns, "erfassung"))),
    path("verwaltung/", include((system.urlpatterns + administration.urlpatterns, "verwaltung"))),
    path("he/", include((relative.urlpatterns + administration.ha_patterns, "he"))),
    re_path(r"^admin(?:/.*)?$", RedirectView.as_view(pattern_name="verwaltung:system"), name="admin_start"),
]
