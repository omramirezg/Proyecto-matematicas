"""
database.py
Configuración de SQLAlchemy + SQLite.
"""
import os
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

# Asegura que la carpeta data/ exista
os.makedirs("data", exist_ok=True)

DATABASE_URL = "sqlite:///data/vigilancias.db"

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    """Dependencia FastAPI para obtener sesión de DB."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    """Crea todas las tablas si no existen."""
    from models import Monitor, Availability, Assignment  # noqa: F401
    Base.metadata.create_all(bind=engine)
