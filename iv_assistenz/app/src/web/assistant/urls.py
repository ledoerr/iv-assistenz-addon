from django.urls import path

from . import views

urlpatterns = [
    path("", views.current, name="aktuell"),
    path("<int:employment_id>/<int:year>/<int:month>/", views.month_grid, name="monat"),  # ERF-19
    path("<int:employment_id>/<int:year>/<int:month>/eintragen/", views.record_in_grid, name="eintragen"),
    path("<int:employment_id>/<int:year>/<int:month>/liste/", views.month_list, name="liste"),
    path("<int:employment_id>/<int:year>/<int:month>/einreichen/", views.submit_month, name="einreichen"),
    path("<int:employment_id>/vorschlag/<int:year>/<int:month>/<int:day>/", views.planned_night,
         name="vorschlag"),
    path("dokumente/", views.documents, name="dokumente"),  # DOS-07
    path("dokumente/alle.zip", views.documents_package, name="dokumente_zip"),  # DOS-10
    path("dokumente/<int:version_id>/", views.document, name="dokument"),
    path("einsatz/<int:pk>/", views.edit_shift, name="bearbeiten"),
    path("einsatz/<int:pk>/loeschen/", views.delete_shift, name="loeschen"),
]
