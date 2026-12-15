"""NFA-07: HTML → PDF mit WeasyPrint (DOS-01 bis DOS-05). Pfade in der Vorlage gelten ab BASE_DIR."""

from django.conf import settings


def render_pdf(html: str) -> bytes:
    from weasyprint import HTML

    return HTML(string=html, base_url=str(settings.BASE_DIR)).write_pdf()


def render_template_pdf(template_name: str, context: dict) -> bytes:
    """Django-Vorlage rendern und als PDF ausgeben."""
    from django.template.loader import render_to_string

    return render_pdf(render_to_string(template_name, context))
