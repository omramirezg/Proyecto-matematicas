"""
excel_parser.py — Lee el Excel de monitores (disponibilidad) y el de materias.

Estructura confirmada del Excel de disponibilidad (2.xlsx):
  Fila 0: encabezados (se omite)
  Col B (1) : Email
  Col C (2) : Apellidos
  Col D (3) : Nombres
  Col F (5) : Celular  ← NUEVO
  Col K(10) : Franja 8-10
  Col L(11) : Franja 10-12
  Col M(12) : Franja 12-2
  Col N(13) : Franja 2-4
  Col O(14) : Franja 4-6
"""
import io
from typing import Any
import pandas as pd

SLOT_COLUMNS: dict[str, int] = {
    "8-10":  10,
    "10-12": 11,
    "12-2":  12,
    "2-4":   13,
    "4-6":   14,
}
MIN_COLUMNS = 15


def _normalize_days(value: Any) -> list[str]:
    if pd.isna(value) or str(value).strip() == "":
        return []
    return [d.strip() for d in str(value).strip().split(",") if d.strip()]


def _clean_phone(value: Any) -> str:
    """Extrae el número de celular como string limpio."""
    if pd.isna(value) or str(value).strip() == "":
        return ""
    raw = str(value).strip()
    # Quitar decimales si viene como float (ej. 3123456789.0 → "3123456789")
    if raw.endswith(".0"):
        raw = raw[:-2]
    return raw


def parse_excel(file_bytes: bytes) -> list[dict]:
    """Parsea el Excel principal de monitores."""
    try:
        df = pd.read_excel(io.BytesIO(file_bytes), header=None, engine="openpyxl")
    except Exception as e:
        raise ValueError(f"No se pudo abrir el archivo Excel: {e}")

    if df.shape[1] < MIN_COLUMNS:
        raise ValueError(
            f"El Excel tiene solo {df.shape[1]} columnas. "
            f"Se necesitan al menos {MIN_COLUMNS} (A hasta O)."
        )

    results: list[dict] = []
    for _, row in df.iloc[1:].iterrows():  # fila 0 = encabezado
        email_raw = row.iloc[1]
        if pd.isna(email_raw) or "@" not in str(email_raw):
            continue

        email      = str(email_raw).strip().lower()
        last_name  = str(row.iloc[2]).strip() if not pd.isna(row.iloc[2]) else ""
        first_name = str(row.iloc[3]).strip() if not pd.isna(row.iloc[3]) else ""
        phone      = _clean_phone(row.iloc[5]) if len(row) > 5 else ""   # Col F

        availability: list[dict] = []
        for slot_label, col_idx in SLOT_COLUMNS.items():
            for day in _normalize_days(row.iloc[col_idx] if col_idx < len(row) else None):
                availability.append({"day": day, "slot": slot_label})

        results.append({
            "email": email,
            "last_name": last_name,
            "first_name": first_name,
            "phone": phone,
            "availability": availability,
        })

    if not results:
        raise ValueError(
            "No se encontraron monitores válidos. "
            "Verifique que la columna B tenga correos y los datos empiecen en la fila 2."
        )
    return results


def parse_subjects_excel(file_bytes: bytes) -> list[str]:
    """Parsea un Excel de materias (primera columna = nombres)."""
    try:
        df = pd.read_excel(io.BytesIO(file_bytes), header=None, engine="openpyxl")
    except Exception as e:
        raise ValueError(f"No se pudo abrir el archivo de materias: {e}")

    if df.shape[1] < 1:
        raise ValueError("El archivo está vacío.")

    subjects: list[str] = []
    seen: set[str] = set()
    skip_words = {"materia", "materias", "curso", "cursos", "asignatura", "asignaturas"}

    for val in df.iloc[:, 0]:
        if pd.isna(val) or str(val).strip() == "":
            continue
        name = str(val).strip()
        if name.lower() in skip_words:
            continue
        lower = name.lower()
        if lower not in seen:
            seen.add(lower)
            subjects.append(name)

    if not subjects:
        raise ValueError("No se encontraron materias en la primera columna del archivo.")
    return subjects
