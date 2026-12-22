from datetime import date, datetime, timezone

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(Base):
    """Compte de l'équipe : un agent (point de vente) ou un administrateur."""
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    email: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(300))
    role: Mapped[str] = mapped_column(String(10), default="agent")  # agent | admin | pompier
    point_of_sale: Mapped[str] = mapped_column(String(80), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"
    @property
    def is_firefighter(self) -> bool:
        return self.role == "pompier"
    @property
    def role_label(self) -> str:
        return {"admin": "Admin", "pompier": "Pompier"}.get(self.role, "Agent")


class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[int] = mapped_column(primary_key=True)
    first_name: Mapped[str] = mapped_column(String(60))
    last_name: Mapped[str] = mapped_column(String(60))
    phone: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    birth_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    id_number: Mapped[str] = mapped_column(String(40), default="")
    photo_path: Mapped[str] = mapped_column(String(60), default="")
    blood_group: Mapped[str] = mapped_column(String(4), default="")
    allergy: Mapped[str] = mapped_column(String(120), default="")
    access_salt: Mapped[str] = mapped_column(String(32), default="")
    access_hash: Mapped[str] = mapped_column(String(64), default="")
    consent_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)

    agent: Mapped["User | None"] = relationship()
    contacts: Mapped[list["Contact"]] = relationship(
        cascade="all, delete-orphan", order_by="Contact.position")
    stickers: Mapped[list["Sticker"]] = relationship(
        cascade="all, delete-orphan", order_by="Sticker.id")
    payments: Mapped[list["Payment"]] = relationship(cascade="all, delete-orphan")

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"

    @property
    def age(self) -> int | None:
        if not self.birth_date:
            return None
        t = now().date()
        return t.year - self.birth_date.year - ((t.month, t.day) < (self.birth_date.month, self.birth_date.day))

    @property
    def sticker(self) -> "Sticker | None":
        """L'autocollant courant : le plus récent."""
        return self.stickers[-1] if self.stickers else None


class Contact(Base):
    __tablename__ = "contacts"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(String(60))
    relation: Mapped[str] = mapped_column(String(30))
    phone: Mapped[str] = mapped_column(String(20))


class Batch(Base):
    """Lot d'autocollants vierges, confié à un agent de terrain."""
    __tablename__ = "batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(80), default="")
    agent_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    agent: Mapped["User"] = relationship(foreign_keys=[agent_id])
    stickers: Mapped[list["Sticker"]] = relationship(back_populates="batch", order_by="Sticker.id")
    @property
    def name(self) -> str:
        return f"Lot {self.id:03d}" + (f" · {self.label}" if self.label else "")
class Sticker(Base):
    __tablename__ = "stickers"
    id: Mapped[int] = mapped_column(primary_key=True)
    token: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    # Vide tant que l'autocollant est « en stock » (imprimé, pas encore activé).
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"), index=True, nullable=True)
    # stock | active | disabled | replaced | void (annulé : perdu ou volé avant activation)
    status: Mapped[str] = mapped_column(String(10), default="active")
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("batches.id"), index=True, nullable=True)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    batch: Mapped["Batch | None"] = relationship(back_populates="stickers")
    events: Mapped[list["StickerEvent"]] = relationship(cascade="all, delete-orphan", order_by="StickerEvent.id")

    @property
    def code(self) -> str:
        return f"VF-{self.id:06d}"


class StickerEvent(Base):
    """Historique des désactivations et réactivations d'un autocollant : quand, et par qui."""
    __tablename__ = "sticker_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    sticker_id: Mapped[int] = mapped_column(ForeignKey("stickers.id"), index=True)
    action: Mapped[str] = mapped_column(String(10))  # disabled | enabled
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)  # vide si c'est le client
    by_client: Mapped[bool] = mapped_column(Boolean, default=False)
    at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    user: Mapped["User | None"] = relationship()
    @property
    def author(self) -> str:
        return "Le client" if self.by_client else (self.user.name if self.user else "—")
class Payment(Base):
    """Trace de l'encaissement fait par l'agent. Aucune donnée bancaire."""
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    amount: Mapped[int] = mapped_column(Integer)
    method: Mapped[str] = mapped_column(String(20))  # especes | mobile_money
    provider: Mapped[str] = mapped_column(String(20), default="")  # orange | moov | telecel | wave | sank
    reference: Mapped[str] = mapped_column(String(40), default="")
    agent_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)

    agent: Mapped["User | None"] = relationship()


class ScanLog(Base):
    __tablename__ = "scan_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    sticker_id: Mapped[int] = mapped_column(ForeignKey("stickers.id", ondelete="CASCADE"), index=True)
    result: Mapped[str] = mapped_column(String(10))  # ok | inactive | restricted (refusé : visiteur non autorisé)
    at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)  # qui a scanné (compte connecté)

    sticker: Mapped["Sticker"] = relationship()
    user: Mapped["User | None"] = relationship()
