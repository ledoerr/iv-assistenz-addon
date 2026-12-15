"""SEC-09: QR-Codes als SVG (für Seiten und PDFs, ohne Bilddateien)."""

import segno


def make_svg(text: str, scale: int = 5) -> str:
    """SVG-Element des QR-Codes (Fehlerkorrektur M, mit Ruhezone), passend zum Einbetten in HTML."""
    return segno.make(text, error="m", micro=False).svg_inline(scale=scale, border=2, dark="#000", light="#fff")
