"""Planche PDF d'autocollants vierges (QR en vectoriel, nets à l'impression)."""
import io
import qrcode
from reportlab.lib.colors import Color, black, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from .models import Sticker
from .services import scan_url
# autocollants par page -> (colonnes, lignes)
LAYOUTS = {6: (2, 3), 8: (2, 4), 12: (3, 4), 20: (4, 5), 24: (4, 6)}
DEFAULT_PER_PAGE = 12
RED = Color(0.78, 0.09, 0.12)
def _qr_matrix(url: str) -> list[list[bool]]:
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_H, border=0)
    qr.add_data(url)
    qr.make(fit=True)
    return qr.get_matrix()
def _draw_sticker(c: canvas.Canvas, x: float, y: float, w: float, h: float, st: Sticker) -> None:
    c.setStrokeColor(black); c.setLineWidth(0.6); c.setFillColor(white)
    c.roundRect(x, y, w, h, 3 * mm, stroke=1, fill=1)
    band = min(8 * mm, h * 0.14)
    c.setFillColor(RED)
    c.roundRect(x, y + h - band, w, band, 3 * mm, stroke=0, fill=1)
    c.rect(x, y + h - band, w, band / 2, stroke=0, fill=1)  # coins du bas de la bande carrés
    c.setFillColor(white); c.setFont("Helvetica-Bold", min(11, band * 1.05))
    c.drawCentredString(x + w / 2, y + h - band * 0.68, "EN CAS D'ACCIDENT")
    foot = min(11 * mm, h * 0.2)
    side = min(w * 0.86, h - band - foot - 3 * mm)
    matrix = _qr_matrix(scan_url(st.token))
    n = len(matrix)
    quiet = 2  # modules de marge blanche
    mod = side / (n + 2 * quiet)
    qx, qy = x + (w - side) / 2, y + foot + (h - band - foot - side) / 2
    c.setFillColor(black)
    for r, row in enumerate(matrix):
        for k, on in enumerate(row):
            if on:
                c.rect(qx + (k + quiet) * mod, qy + side - (r + quiet + 1) * mod, mod + 0.05, mod + 0.05,
                       stroke=0, fill=1)
    c.setFillColor(black); c.setFont("Helvetica-Bold", min(8, foot * 0.36))
    c.drawCentredString(x + w / 2, y + foot * 0.62, "Scannez · Appelez ses proches")
    c.setFont("Helvetica", min(7, foot * 0.3))
    c.drawCentredString(x + w / 2, y + foot * 0.34, "QR VIIM FAANGRÉ")
    c.setFont("Courier-Bold", min(9, foot * 0.4))
    c.drawCentredString(x + w / 2, y + foot * 0.09, st.code)
def sticker_sheet(stickers: list[Sticker], per_page: int = DEFAULT_PER_PAGE, title: str = "") -> bytes:
    cols, rows = LAYOUTS.get(per_page, LAYOUTS[DEFAULT_PER_PAGE])
    pw, ph = A4
    margin, gap = 10 * mm, 4 * mm
    w = (pw - 2 * margin - (cols - 1) * gap) / cols
    h = (ph - 2 * margin - (rows - 1) * gap) / rows
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(title or "Autocollants QR VIIM FAANGRÉ")
    size = cols * rows
    for i, st in enumerate(stickers):
        pos = i % size
        if i and pos == 0:
            c.showPage()
        col, row = pos % cols, pos // cols
        _draw_sticker(c, margin + col * (w + gap), ph - margin - (row + 1) * h - row * gap, w, h, st)
    c.showPage()
    c.save()
    return buf.getvalue()
