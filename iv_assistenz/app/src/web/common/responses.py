"""Gemeinsame Antworten der Web-Clients."""

from django.http import HttpResponse


def download(file) -> HttpResponse:
    """Datei mit `content`, `file_name` und `content_type` (z. B. `managers.tenant.Download`) als Anhang."""
    response = HttpResponse(file.content, content_type=file.content_type)
    response["Content-Disposition"] = f'attachment; filename="{file.file_name}"'
    return response
