"""Planche PDF d'autocollants vierges : même design que l'écran (QR en vectoriel, net à l'impression)."""
import io
import qrcode
from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas
from .models import Sticker
from .services import scan_url
# autocollants par page -> (colonnes, lignes). Le QR code garde au moins ~3,4 cm de côté.
LAYOUTS = {4: (2, 2), 6: (2, 3), 9: (3, 3), 12: (3, 4), 20: (4, 5)}
DEFAULT_PER_PAGE = 9
ASPECT = 746 / 1024  # largeur / hauteur de l'autocollant
NAVY, MINT, BLUE = HexColor("#0a2145"), HexColor("#3dd6a0"), HexColor("#1e63e6")
GREY, EDGE = HexColor("#5a6a85"), HexColor("#cbd5e1")
FLAG_RED, FLAG_GREEN, FLAG_GOLD = HexColor("#ef2b2d"), HexColor("#009e49"), HexColor("#fcd116")
def _qr_matrix(url: str) -> list[list[bool]]:
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_H, border=0)
    qr.add_data(url)
    qr.make(fit=True)
    return qr.get_matrix()
def _fit(font: str, text: str, width: float) -> float:
    """Taille de police pour que `text` occupe exactement `width`."""
    return width / stringWidth(text, font, 1)
def _flag(c: canvas.Canvas, x: float, y: float, w: float, h: float) -> None:
    c.setFillColor(FLAG_RED); c.rect(x, y + h / 2, w, h / 2, stroke=0, fill=1)
    c.setFillColor(FLAG_GREEN); c.rect(x, y, w, h / 2, stroke=0, fill=1)
    import math
    cx, cy, R = x + w / 2, y + h / 2, h * 0.25
    pts = [(cx + (R if i % 2 == 0 else R * 0.382) * math.cos(math.pi / 2 + i * math.pi / 5),
            cy + (R if i % 2 == 0 else R * 0.382) * math.sin(math.pi / 2 + i * math.pi / 5)) for i in range(10)]
    p = c.beginPath(); p.moveTo(*pts[0])
    for pt in pts[1:]:
        p.lineTo(*pt)
    p.close()
    c.setFillColor(FLAG_GOLD); c.drawPath(p, stroke=0, fill=1)
def _draw_sticker(c: canvas.Canvas, x: float, y: float, W: float, H: float, st: Sticker) -> None:
    """(x, y) : coin bas gauche. Toutes les proportions viennent de la maquette 746 x 1024."""
    radius = W * 0.04
    c.saveState()
    clip = c.beginPath(); clip.roundRect(x, y, W, H, radius)
    c.clipPath(clip, stroke=0, fill=0)
    c.setFillColor(white); c.rect(x, y, W, H, stroke=0, fill=1)
    # bandeau marine
    head = H * 0.156
    c.setFillColor(NAVY); c.rect(x, y + H - head, W, head, stroke=0, fill=1)
    title = "EN CAS D'ACCIDENT"
    c.setFillColor(white); size = _fit("Helvetica-Bold", title, W * 0.75); c.setFont("Helvetica-Bold", size)
    c.drawCentredString(x + W / 2, y + H - head * 0.52, title)
    sub = "Scannez ce code"
    c.setFillColor(MINT); size = _fit("Helvetica-Bold", sub, W * 0.40); c.setFont("Helvetica-Bold", size)
    c.drawCentredString(x + W / 2, y + H - head * 0.86, sub)
    # QR code marine
    matrix = _qr_matrix(scan_url(st.token))
    n = len(matrix)
    side = W * 0.714
    mod = side / n
    qx, qy_top = x + (W - side) / 2, y + H - H * 0.2236
    c.setFillColor(NAVY)
    for r, row in enumerate(matrix):
        for k, on in enumerate(row):
            if on:
                c.rect(qx + k * mod, qy_top - (r + 1) * mod, mod + 0.03, mod + 0.03, stroke=0, fill=1)
    # code lisible, espacé
    size = H * 0.0465
    c.setFillColor(NAVY)
    t = c.beginText(); t.setFont("Helvetica-Bold", size); t.setCharSpace(size * 0.24)
    code = st.code
    width = stringWidth(code, "Helvetica-Bold", size) + size * 0.24 * (len(code) - 1)
    t.setTextOrigin(x + (W - width) / 2, y + H * (1 - 0.845))
    t.textOut(code)
    c.saveState(); c.drawText(t); c.restoreState()  # l'espacement des lettres ne doit pas déborder sur la suite
    legend = "Contacts d'urgence du conducteur"
    c.setFillColor(GREY); size = _fit("Helvetica", legend, W * 0.60); c.setFont("Helvetica", size)
    c.drawCentredString(x + W / 2, y + H * (1 - 0.895), legend)
    # pied bleu avec le drapeau du Burkina Faso
    foot = H * 0.0703
    c.setFillColor(BLUE); c.rect(x, y, W, foot, stroke=0, fill=1)
    label = "Avira Labs"
    fsize = foot * 0.46
    lw = stringWidth(label, "Helvetica-Bold", fsize)
    fw, fh, gap = W * 0.094, W * 0.094 / 1.46, W * 0.03
    start = x + (W - (lw + gap + fw)) / 2
    c.setFillColor(white); c.setFont("Helvetica-Bold", fsize)
    c.drawString(start, y + foot / 2 - fsize * 0.33, label)
    _flag(c, start + lw + gap, y + (foot - fh) / 2, fw, fh)
    c.restoreState()
    c.setStrokeColor(EDGE); c.setLineWidth(0.4)
    c.roundRect(x, y, W, H, radius, stroke=1, fill=0)
def sticker_sheet(stickers: list[Sticker], per_page: int = DEFAULT_PER_PAGE, title: str = "") -> bytes:
    cols, rows = LAYOUTS.get(per_page, LAYOUTS[DEFAULT_PER_PAGE])
    pw, ph = A4
    margin, gap = 10 * mm, 4 * mm
    cw = (pw - 2 * margin - (cols - 1) * gap) / cols
    ch = (ph - 2 * margin - (rows - 1) * gap) / rows
    W, H = (cw, cw / ASPECT) if cw / ASPECT <= ch else (ch * ASPECT, ch)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(title or "Autocollants QR VIIM FAANGRÉ")
    size = cols * rows
    for i, st in enumerate(stickers):
        pos = i % size
        if i and pos == 0:
            c.showPage()
        col, row = pos % cols, pos // cols
        cx = margin + col * (cw + gap) + (cw - W) / 2
        cy = ph - margin - (row + 1) * ch - row * gap + (ch - H) / 2
        _draw_sticker(c, cx, cy, W, H, st)
    c.showPage()
    c.save()
    return buf.getvalue()
