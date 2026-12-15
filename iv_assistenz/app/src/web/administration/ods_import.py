"""MIG-01: bisherige ODS-Tabelle einer Anstellung importieren (Upload → Vorschau → Bestätigen).

Die Datei liest nur die App; zwischen Vorschau und Bestätigung liegt das Gelesene in der Sitzung.
"""

from django import forms
from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render

from managers.payroll import PayrollManager
from utilities.errors import NotFound, RuleViolation
from web.common.security import tenant_administration

MAX_SIZE = 20 * 1024 * 1024


class UploadForm(forms.Form):
    file = forms.FileField(label="ODS-Datei", help_text="Die bisherige Abrechnungstabelle (.ods), ein Blatt pro Monat.")

    def clean_file(self):
        f = self.cleaned_data["file"]
        if not f.name.lower().endswith(".ods"):
            raise forms.ValidationError("Bitte eine ODS-Datei (.ods) wählen.")
        if f.size > MAX_SIZE:
            raise forms.ValidationError("Die Datei ist grösser als 20 MB.")
        return f


def _key(employment_id: int) -> str:
    return f"ods_import_{employment_id}"


@tenant_administration
def ods_import(request, tenant, employment_id):
    manager = PayrollManager(request.context)
    try:
        employment = manager.get_employment(employment_id)
    except NotFound:
        raise Http404
    if employment.tenant_id != tenant.id:
        raise Http404
    context = {"insured_person": tenant, "bereich": "assistenz", "a": employment}
    if request.method == "POST" and request.POST.get("confirm"):
        data = request.session.get(_key(employment_id))
        if data is None:
            messages.error(request, "Die Vorschau ist abgelaufen; bitte die Datei erneut hochladen.")
            return redirect("verwaltung:ods_import", tenant.id, employment_id)
        try:
            count = manager.import_ods(employment_id, data, request.POST.getlist("months"))
        except RuleViolation as e:
            messages.error(request, str(e))
            return redirect("verwaltung:ods_import", tenant.id, employment_id)
        del request.session[_key(employment_id)]
        messages.success(request, f"{count} Monate aus der ODS importiert und freigegeben.")
        return redirect("verwaltung:anstellung", tenant.id, employment_id)
    form = UploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            preview = manager.preview_ods_import(employment_id, form.cleaned_data["file"].read())
        except RuleViolation as e:
            form.add_error("file", str(e))
        else:
            request.session[_key(employment_id)] = preview.data
            return render(request, "verwaltung/ods_import_vorschau.html", {**context, "p": preview})
    return render(request, "verwaltung/ods_import.html", {**context, "form": form})
