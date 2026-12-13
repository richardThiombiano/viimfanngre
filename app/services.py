import io
import os
import re
import secrets
from datetime import date
from pathlib import Path

import qrcode
import qrcode.image.svg
from markupsafe import Markup
from PIL import Image, ImageOps
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from . import config
from .models import Batch, Contact, Customer, Payment, Sticker, StickerEvent, User, now
from .security import hash_code, new_access_code, new_token

BLOOD_GROUPS = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]
RELATION_GROUPS = [
    ("Famille proche", ["Père", "Mère", "Époux", "Épouse", "Fils", "Fille", "Frère", "Sœur"]),
    ("Famille élargie", [
        "Grand-père", "Grand-mère", "Petit-fils", "Petite-fille", "Oncle", "Tante", "Neveu", "Nièce",
        "Cousin", "Cousine", "Beau-père", "Belle-mère", "Beau-frère", "Belle-sœur", "Gendre", "Belle-fille",
        "Demi-frère", "Demi-sœur", "Parrain", "Marraine", "Filleul", "Filleule", "Tuteur", "Tutrice"]),
    ("Autres liens", [
        "Conjoint(e) / Partenaire", "Fiancé(e)", "Ami(e)", "Voisin(e)", "Camarade de classe", "Collègue",
        "Employeur / Patron", "Employé(e)", "Responsable", "Logeur / Propriétaire", "Locataire",
        "Chef de quartier", "Chef religieux", "Autre"]),
]
RELATIONS = [r for _, items in RELATION_GROUPS for r in items]
PAYMENT_METHODS = {"especes": "Espèces", "mobile_money": "Mobile Money"}
PAYMENT_PROVIDERS = {"orange": "Orange Money", "moov": "Moov Money", "telecel": "Telecel Money",
                     "wave": "Wave Money", "sank": "Sank Money"}


# --- téléphones -------------------------------------------------------------
def normalize_phone(raw: str) -> str | None:
    """+226XXXXXXXX pour un numéro local à 8 chiffres, sinon format international."""
    s = re.sub(r"[\s.\-()]", "", raw or "")
    if s.startswith("00"):
        s = "+" + s[2:]
    if re.fullmatch(r"\d{8}", s):
        return "+226" + s
    if re.fullmatch(r"226\d{8}", s):
        return "+" + s
    if re.fullmatch(r"\+\d{8,15}", s):
        return s
    return None


def fmt_phone(p: str) -> str:
    if p and p.startswith("+226") and len(p) == 12:
        d = p[4:]
        return f"+226 {d[0:2]} {d[2:4]} {d[4:6]} {d[6:8]}"
    return p or ""


def now_date() -> date:
    from .models import now
    return now().date()


# --- photo ------------------------------------------------------------------
Image.MAX_IMAGE_PIXELS = 40_000_000


async def read_photo(form, errors: list[str]) -> bytes | None:
    f = form.get("photo")
    if f is None or not getattr(f, "filename", ""):
        return None
    data = await f.read(config.MAX_PHOTO_BYTES + 1)
    if not data:
        return None
    if len(data) > config.MAX_PHOTO_BYTES:
        errors.append("La photo est trop lourde (5 Mo maximum).")
        return None
    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.format not in ("JPEG", "PNG", "WEBP"):
                raise ValueError
            img.verify()
    except Exception:
        errors.append("La photo n'est pas une image valide (JPEG, PNG ou WebP).")
        return None
    return data


def save_photo(data: bytes) -> str:
    """Redimensionne (800 px), corrige l'orientation, supprime les métadonnées, enregistre en JPEG."""
    with Image.open(io.BytesIO(data)) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")
        img.thumbnail((800, 800))
        name = secrets.token_urlsafe(16) + ".jpg"
        Path(config.PHOTOS_DIR).mkdir(parents=True, exist_ok=True)
        img.save(Path(config.PHOTOS_DIR) / name, "JPEG", quality=85)
    return name


def photo_file(name: str) -> Path | None:
    if not name or "/" in name or "\\" in name:
        return None
    p = Path(config.PHOTOS_DIR) / name
    return p if p.is_file() else None


def delete_photo(name: str) -> None:
    p = photo_file(name)
    if p:
        p.unlink(missing_ok=True)


# --- validation du formulaire client ---------------------------------------
def clean_person(form, errors: list[str], with_identity: bool = True) -> dict:
    g = lambda k: (form.get(k) or "").strip()
    data = {"blood_group": g("blood_group"), "allergy": g("allergy")}
    if data["blood_group"] and data["blood_group"] not in BLOOD_GROUPS:
        errors.append("Groupe sanguin invalide.")
        data["blood_group"] = ""
    if len(data["allergy"]) > 120:
        errors.append("L'allergie est trop longue (120 caractères maximum).")
    if with_identity:
        data["first_name"], data["last_name"] = g("first_name"), g("last_name")
        if not data["first_name"] or not data["last_name"]:
            errors.append("Le prénom et le nom du client sont obligatoires.")
        if len(data["first_name"]) > 60 or len(data["last_name"]) > 60:
            errors.append("Le prénom ou le nom est trop long.")
        data["phone"] = normalize_phone(g("phone")) or ""
        if not data["phone"]:
            errors.append("Le numéro de téléphone du client est invalide.")
        data["phone_raw"] = g("phone")
        data["birth_raw"] = g("birth_date")
        data["birth_date"] = None
        try:
            bd = date.fromisoformat(data["birth_raw"])
            if bd > now_date() or bd.year < 1900:
                raise ValueError
            data["birth_date"] = bd
        except ValueError:
            errors.append("La date de naissance est obligatoire et doit être valide.")
        data["id_number"] = g("id_number")
        if data["id_number"] and not re.fullmatch(r"[\w\-/ ]{3,40}", data["id_number"]):
            errors.append("Le numéro de pièce d'identité est invalide (3 à 40 caractères, lettres, chiffres, - et /).")
    return data


def clean_contacts(form, errors: list[str], own_phone: str = "") -> list[dict]:
    names = form.getlist("contact_name")
    rels = form.getlist("contact_relation")
    phones = form.getlist("contact_phone")
    out, seen = [], set()
    for i in range(max(len(names), len(rels), len(phones))):
        n = (names[i] if i < len(names) else "").strip()
        r = (rels[i] if i < len(rels) else "").strip()
        p = (phones[i] if i < len(phones) else "").strip()
        if not (n or r or p):
            continue
        norm = normalize_phone(p)
        label = n or f"contact {len(out) + 1}"
        if not n:
            errors.append(f"Le nom du contact {len(out) + 1} est obligatoire.")
        if not r:
            errors.append(f"Le lien avec le client est obligatoire pour {label}.")
        if not norm:
            errors.append(f"Le numéro de {label} est invalide.")
        elif norm in seen:
            errors.append(f"Le numéro de {label} est en double.")
        elif norm == own_phone:
            errors.append(f"{label} ne peut pas avoir le même numéro que le client.")
        if norm:
            seen.add(norm)
        out.append({"name": n[:60], "relation": r[:30], "phone": norm or p})
    if not out:
        errors.append("Ajoutez au moins un contact d'urgence.")
    if len(out) > config.MAX_CONTACTS:
        errors.append(f"{config.MAX_CONTACTS} contacts au maximum.")
    return out


async def parse_registration(form, db: Session) -> dict:
    """Valide un enregistrement client complet (site et application mobile). Renvoie les données et les erreurs."""
    errors: list[str] = []
    person = clean_person(form, errors)
    photo = await read_photo(form, errors)
    contacts = clean_contacts(form, errors, own_phone=person.get("phone", ""))
    method = str(form.get("method", ""))
    reference = str(form.get("reference", "")).strip()
    if method not in PAYMENT_METHODS:
        errors.append("Choisissez le mode de paiement.")
    provider = str(form.get("provider", "")) if method == "mobile_money" else ""
    if method == "mobile_money":
        if provider not in PAYMENT_PROVIDERS:
            errors.append("Choisissez l'opérateur Mobile Money.")
        if not reference:
            errors.append("Saisissez la référence de la transaction Mobile Money.")
    if not form.get("consent"):
        errors.append("Le consentement du client est nécessaire pour continuer.")
    if person.get("phone") and db.scalar(select(Customer).where(Customer.phone == person["phone"])):
        errors.append("Ce numéro est déjà enregistré. Ouvrez la fiche du client existante.")
    return {"errors": errors, "person": person, "photo": photo, "contacts": contacts,
            "method": method, "reference": reference, "provider": provider}
# --- opérations -------------------------------------------------------------
def set_access_code(customer: Customer) -> str:
    from secrets import token_hex
    code = new_access_code()
    customer.access_salt = token_hex(8)
    customer.access_hash = hash_code(code, customer.access_salt)
    return code


def set_contacts(customer: Customer, contacts: list[dict]) -> None:
    customer.contacts.clear()
    for i, c in enumerate(contacts):
        customer.contacts.append(Contact(position=i, **c))


class StickerTaken(Exception):
    """L'autocollant n'est plus en stock (activé, annulé ou pris par un autre agent)."""
MAX_BATCH = 500
def can_activate(user: User, sticker: Sticker) -> bool:
    return bool(sticker.status == "stock" and sticker.batch
                and (user.is_admin or sticker.batch.agent_id == user.id))
def create_batch(db: Session, admin: User, agent: User, quantity: int, label: str = "") -> Batch:
    batch = Batch(agent_id=agent.id, created_by=admin.id, label=label[:80])
    batch.stickers = [Sticker(token=new_token(), status="stock") for _ in range(quantity)]
    db.add(batch)
    db.commit()
    return batch
def void_stickers(db: Session, stickers: list[Sticker]) -> int:
    """Annule les autocollants encore en stock (perdus ou volés). Les autres ne sont pas touchés."""
    n = 0
    for st in stickers:
        if st.status == "stock":
            st.status = "void"
            n += 1
    db.commit()
    return n
def register_customer(db: Session, agent: User, person: dict, contacts: list[dict],
                      method: str, reference: str, provider: str = "",
                      stock: Sticker | None = None) -> tuple[Customer, str]:
    customer = Customer(first_name=person["first_name"], last_name=person["last_name"],
                        phone=person["phone"], birth_date=person["birth_date"],
                        id_number=person["id_number"], photo_path=person.get("photo_path", ""),
                        blood_group=person["blood_group"],
                        allergy=person["allergy"], created_by=agent.id)
    code = set_access_code(customer)
    set_contacts(customer, contacts)
    if stock is None:
        customer.stickers.append(Sticker(token=new_token()))
    else:
        # Réservation atomique : un seul agent peut activer cet autocollant.
        claimed = db.execute(update(Sticker).where(Sticker.id == stock.id, Sticker.status == "stock")
                             .values(status="active", activated_at=now()))
        if claimed.rowcount != 1:
            db.rollback()
            raise StickerTaken()
    customer.payments.append(Payment(amount=config.PRICE_FCFA, method=method, provider=provider,
                                     reference=reference[:40], agent_id=agent.id))
    db.add(customer)
    if stock is not None:
        db.flush()
        db.execute(update(Sticker).where(Sticker.id == stock.id).values(customer_id=customer.id))
    db.commit()
    return customer, code


def toggle_sticker(db: Session, sticker: Sticker, user: User | None = None, by_client: bool = False) -> bool:
    """Active ou désactive l'autocollant et garde la trace (date et auteur). Renvoie False si ce n'est pas possible."""
    if sticker.status not in ("active", "disabled"):
        return False
    sticker.status = "disabled" if sticker.status == "active" else "active"
    sticker.events.append(StickerEvent(action="disabled" if sticker.status == "disabled" else "enabled",
                                       user_id=None if by_client else (user.id if user else None), by_client=by_client))
    db.commit()
    return True
def replace_sticker(db: Session, customer: Customer) -> Sticker:
    for s in customer.stickers:
        if s.status != "replaced":
            s.status = "replaced"
    new = Sticker(token=new_token())
    customer.stickers.append(new)
    db.commit()
    return new


def _customer_filter(q: str):
    q = (q or "").strip()
    if not q:
        return []
    like = f"%{q}%"
    digits = re.sub(r"\D", "", q)
    cond = (Customer.first_name.ilike(like)) | (Customer.last_name.ilike(like))
    if digits:
        cond = cond | Customer.phone.contains(digits)
    return [cond]
def search_customers(db: Session, q: str, page: int = 1, per_page: int = 25) -> tuple[list[Customer], int, int]:
    """Clients les plus récents d'abord. Renvoie (clients de la page, total, page effective)."""
    where = _customer_filter(q)
    total = db.scalar(select(func.count(Customer.id)).where(*where)) or 0
    pages = max(1, -(-total // per_page))
    page = min(max(page, 1), pages)
    rows = list(db.scalars(select(Customer).where(*where).order_by(Customer.id.desc())
                           .limit(per_page).offset((page - 1) * per_page)))
    return rows, total, page
# --- QR code ----------------------------------------------------------------
def scan_url(token: str) -> str:
    return f"{config.BASE_URL}/s/{token}"


def qr_svg(url: str) -> Markup:
    """QR code en SVG, niveau de correction d'erreur le plus élevé (H)."""
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_H, border=2, box_size=10)
    qr.add_data(url)
    qr.make(fit=True)
    buf = io.BytesIO()
    qr.make_image(image_factory=qrcode.image.svg.SvgPathImage).save(buf)
    svg = buf.getvalue().decode()
    svg = svg[svg.index("<svg"):]
    svg = re.sub(r'\s(width|height)="[^"]*"', "", svg, count=2)
    return Markup(svg)


def csv_safe(v) -> str:
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s
