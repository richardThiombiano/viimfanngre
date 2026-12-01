"""Copie une base SQLite de QR VIIM FAANGRÉ vers la base de DATABASE_URL (PostgreSQL).

Usage : DATABASE_URL=postgresql+psycopg://... python scripts/sqlite_to_postgres.py viim.db
La base cible doit être vide. La base SQLite n'est pas modifiée.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import create_engine, func, select, text  # noqa: E402

from app import config, models  # noqa: E402,F401
from app.db import Base, engine  # noqa: E402

ORDER = ["users", "customers", "contacts", "stickers", "payments", "scan_logs"]


def main(path: str) -> None:
    if config.DATABASE_URL.startswith("sqlite"):
        sys.exit("DATABASE_URL doit pointer vers PostgreSQL.")
    if not Path(path).is_file():
        sys.exit(f"Fichier introuvable : {path}")
    src = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with engine.begin() as dst:
        for name in ORDER:
            if dst.scalar(select(func.count()).select_from(Base.metadata.tables[name])):
                sys.exit(f"La table {name} n'est pas vide dans la base cible : abandon, rien n'a été copié.")
        for name in ORDER:
            table = Base.metadata.tables[name]
            with src.connect() as s:
                cols = {c["name"] for c in __import__("sqlalchemy").inspect(s).get_columns(name)}
                rows = [dict(r._mapping) for r in s.execute(select(*[c for c in table.c if c.name in cols]))]
            if rows:
                dst.execute(table.insert(), rows)
            if "id" in table.c:
                dst.execute(text(
                    f"SELECT setval(pg_get_serial_sequence('{name}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM {name}), 1), (SELECT MAX(id) FROM {name}) IS NOT NULL)"))
            print(f"{name:10} {len(rows):5} ligne(s) copiée(s)")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
