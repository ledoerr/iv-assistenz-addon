from django.urls import path

from . import planning, views

urlpatterns = [
    path("", views.current, name="aktuell"),
    path("<int:insured_person_id>/<int:year>/<int:quarter>/", views.quarter, name="quartal"),
    path("<int:insured_person_id>/<int:year>/monat/<int:month>/", views.month, name="monat"),
    path("<int:insured_person_id>/muster/", views.pattern, name="muster"),
    path("<int:insured_person_id>/planung/", planning.current_month, name="planung_aktuell"),
    path("<int:insured_person_id>/planung/<int:year>/<int:month>/", planning.month_plan, name="planung"),
    path("<int:insured_person_id>/planung/quartal/", planning.current_quarter, name="planung_quartal_aktuell"),
    path("<int:insured_person_id>/planung/quartal/<int:year>/<int:quarter>/", planning.quarter_plan,
         name="planung_quartal"),
    path("<int:insured_person_id>/planung/jahr/", planning.current_year, name="planung_jahr_aktuell"),
    path("<int:insured_person_id>/planung/jahr/<int:start_year>/", planning.year_overview, name="planung_jahr"),
    path("<int:insured_person_id>/planung/jahr/<int:start_year>/pdf/", planning.year_pdf, name="planung_jahr_pdf"),
    path("aufenthalt/<int:pk>/", views.edit_stay, name="bearbeiten"),
    path("aufenthalt/<int:pk>/loeschen/", views.delete_stay, name="loeschen"),
]
