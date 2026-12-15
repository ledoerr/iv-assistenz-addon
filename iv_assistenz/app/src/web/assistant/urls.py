from django.urls import path

from . import views

urlpatterns = [
    path("", views.current, name="aktuell"),
    path("<int:employment_id>/<int:year>/<int:month>/", views.month, name="monat"),
    path("<int:employment_id>/<int:year>/<int:month>/einreichen/", views.submit_month, name="einreichen"),
    path("<int:employment_id>/vorschlag/<int:year>/<int:month>/<int:day>/", views.planned_night,
         name="vorschlag"),
    path("dokumente/", views.documents, name="dokumente"),  # DOS-07
    path("dokumente/<int:version_id>/", views.document, name="dokument"),
    path("einsatz/<int:pk>/", views.edit_shift, name="bearbeiten"),
    path("einsatz/<int:pk>/loeschen/", views.delete_shift, name="loeschen"),
]
