"""
main.py — FastAPI: Sistema de Vigilancias de Exámenes
"""
import io
import re
from datetime import datetime

from fastapi import FastAPI, Depends, Form, File, UploadFile, Request, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

# PDF
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib import colors
from reportlab.lib.units import cm
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.enums import TA_LEFT, TA_CENTER

from database import get_db, init_db
from models import Monitor, Availability, Assignment, Subject
from excel_parser import parse_excel, parse_subjects_excel

# ── Constantes ────────────────────────────────────────────────────────────────

app = FastAPI(title="Sistema de Vigilancias")
templates = Jinja2Templates(directory="templates")

DAYS = ["Lu", "Ma", "Mi", "Ju", "Vi", "Sa"]
SLOTS = ["8-10", "10-12", "12-2", "2-4", "4-6"]

SLOT_LABELS: dict[str, str] = {
    "8-10":  "8:00 - 10:00",
    "10-12": "10:00 - 12:00",
    "12-2":  "12:00 - 14:00",
    "2-4":   "14:00 - 16:00",
    "4-6":   "16:00 - 18:00",
}


@app.on_event("startup")
def on_startup():
    init_db()
    _migrate_add_phone_column()


def _migrate_add_phone_column():
    """Agrega columnas nuevas si no existen (migración segura)."""
    from database import engine
    import sqlalchemy as sa
    with engine.connect() as conn:
        for col_def in [
            "ALTER TABLE monitors ADD COLUMN phone VARCHAR DEFAULT ''",
            "ALTER TABLE assignments ADD COLUMN session_key VARCHAR DEFAULT ''",
        ]:
            try:
                conn.execute(sa.text(col_def))
                conn.commit()
            except Exception:
                pass  # columna ya existe


# ── Utilidades ────────────────────────────────────────────────────────────────

def _get_subjects(db: Session) -> list[str]:
    return [s.name for s in db.query(Subject).order_by(Subject.name).all()]


def _get_available_monitors(db: Session, subject="", day="", slot="") -> list[Monitor]:
    query = db.query(Monitor)
    if day or slot:
        query = query.join(Monitor.availabilities)
        if day:
            query = query.filter(Availability.day == day)
        if slot:
            query = query.filter(Availability.slot == slot)
    return query.distinct().order_by(Monitor.current_total_vigilancias.asc(), Monitor.last_name).all()


def _last_10_assignments(db: Session) -> list[Assignment]:
    return db.query(Assignment).order_by(Assignment.assigned_at.desc()).limit(10).all()


def _base_context(request: Request, db: Session, **extra) -> dict:
    ctx = {
        "request": request,
        "days": DAYS,
        "slots": SLOTS,
        "slot_labels": SLOT_LABELS,
        "subjects": _get_subjects(db),
        "total_monitors": db.query(Monitor).count(),
        "import_error": None,
        "import_success": None,
        "filter_subject": "",
        "filter_day": "",
        "filter_slot": "",
        "monitors": [],
        "last_assignments": _last_10_assignments(db),
    }
    ctx.update(extra)
    return ctx


# ── Rutas principales ─────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
def index(request: Request, subject: str = "", day: str = "", slot: str = "",
          db: Session = Depends(get_db)):
    monitors = _get_available_monitors(db, subject, day, slot)
    return templates.TemplateResponse("index.html", _base_context(
        request, db, monitors=monitors,
        filter_subject=subject, filter_day=day, filter_slot=slot,
    ))


# ── Importar Excel de monitores ───────────────────────────────────────────────

@app.post("/import", response_class=HTMLResponse)
async def import_excel_monitors(request: Request, file: UploadFile = File(...),
                                 db: Session = Depends(get_db)):
    error_msg = None
    success_msg = None
    try:
        contents = await file.read()
        monitor_data = parse_excel(contents)
        imported = 0

        # Emails presentes en el archivo → los conservamos
        emails_in_file: set[str] = {d["email"] for d in monitor_data}

        for data in monitor_data:
            existing = db.query(Monitor).filter(Monitor.email == data["email"]).first()
            if existing:
                existing.last_name  = data["last_name"]
                existing.first_name = data["first_name"]
                existing.phone      = data.get("phone", "")
                monitor = existing
                db.query(Availability).filter(Availability.monitor_id == existing.id).delete()
            else:
                monitor = Monitor(
                    email=data["email"], last_name=data["last_name"],
                    first_name=data["first_name"], phone=data.get("phone", ""),
                    current_total_vigilancias=0,
                )
                db.add(monitor)
                db.flush()
            for avail in data["availability"]:
                db.add(Availability(monitor_id=monitor.id, day=avail["day"], slot=avail["slot"]))
            imported += 1

        # Eliminar monitores que ya no están en el Excel
        removed = 0
        orphans = db.query(Monitor).filter(Monitor.email.notin_(emails_in_file)).all()
        for m in orphans:
            db.query(Availability).filter(Availability.monitor_id == m.id).delete()
            db.query(Assignment).filter(Assignment.monitor_id == m.id).delete()
            db.delete(m)
            removed += 1

        db.commit()
        msg_parts = [f"✅ Se importaron/actualizaron {imported} monitores correctamente."]
        if removed:
            msg_parts.append(f"🗑️ Se eliminaron {removed} monitor(es) que ya no estaban en el archivo.")
        success_msg = " ".join(msg_parts)
    except ValueError as e:
        db.rollback(); error_msg = str(e)
    except Exception as e:
        db.rollback(); error_msg = f"Error inesperado: {e}"

    return templates.TemplateResponse("index.html", _base_context(
        request, db, monitors=_get_available_monitors(db),
        import_error=error_msg, import_success=success_msg,
    ))


# ── Gestión de materias ───────────────────────────────────────────────────────

@app.post("/subjects/import", response_class=HTMLResponse)
async def import_subjects(request: Request, file: UploadFile = File(...),
                           db: Session = Depends(get_db)):
    error_msg = None; success_msg = None
    try:
        contents = await file.read()
        names = parse_subjects_excel(contents)
        added = sum(1 for n in names if not db.query(Subject).filter(Subject.name == n).first()
                    and not db.add(Subject(name=n)))
        db.commit()
        success_msg = f"✅ Se importaron {added} materias nuevas ({len(names)} en el archivo)."
    except ValueError as e:
        db.rollback(); error_msg = str(e)
    except Exception as e:
        db.rollback(); error_msg = f"Error inesperado: {e}"
    return templates.TemplateResponse("index.html", _base_context(
        request, db, monitors=_get_available_monitors(db),
        import_error=error_msg, import_success=success_msg,
    ))


@app.post("/subjects/add", response_class=HTMLResponse)
async def add_subject(request: Request, name: str = Form(...), db: Session = Depends(get_db)):
    error_msg = None; success_msg = None
    name = name.strip()
    if name:
        if not db.query(Subject).filter(Subject.name == name).first():
            db.add(Subject(name=name)); db.commit()
            success_msg = f"✅ Materia '{name}' añadida."
        else:
            error_msg = f"La materia '{name}' ya existe."
    return templates.TemplateResponse("index.html", _base_context(
        request, db, monitors=_get_available_monitors(db),
        import_error=error_msg, import_success=success_msg,
    ))


# ── Asignar vigilancia ────────────────────────────────────────────────────────

@app.post("/assign", response_class=HTMLResponse)
def assign(request: Request,
           monitor_id: int = Form(...),
           subject: str = Form(...),
           day: str = Form(...),
           slot: str = Form(...),
           session_key: str = Form(default=""),
           db: Session = Depends(get_db)):
    monitor = db.query(Monitor).filter(Monitor.id == monitor_id).first()
    if not monitor:
        raise HTTPException(status_code=404, detail="Monitor no encontrado")

    # Evitar asignar dos veces al mismo monitor en la misma sesión
    if session_key:
        already = (db.query(Assignment)
                   .filter(
                       Assignment.monitor_id == monitor_id,
                       Assignment.session_key == session_key,
                   ).first())
        if already:
            raise HTTPException(
                status_code=409,
                detail=f"El monitor ya fue asignado en esta sesión.",
            )

    db.add(Assignment(
        monitor_id=monitor_id,
        subject=subject.strip(),
        day=day,
        slot=slot,
        session_key=session_key.strip(),
        assigned_at=datetime.utcnow(),
    ))
    monitor.current_total_vigilancias += 1
    db.commit()
    db.refresh(monitor)

    # Contar cuántos monitores hay en esta sesión
    session_count = 0
    if session_key:
        session_count = (db.query(Assignment)
                         .filter(Assignment.session_key == session_key)
                         .count())

    return templates.TemplateResponse("partials/assign_response.html", {
        "request": request,
        "monitor": monitor,
        "last_assignments": _last_10_assignments(db),
        "slot_labels": SLOT_LABELS,
        "session_key": session_key,
        "session_count": session_count,
    })


# ── Deshacer asignación ───────────────────────────────────────────────────────

@app.delete("/undo/{assignment_id}", response_class=HTMLResponse)
def undo(assignment_id: int, request: Request, db: Session = Depends(get_db)):
    assignment = db.query(Assignment).filter(Assignment.id == assignment_id).first()
    if not assignment:
        raise HTTPException(status_code=404, detail="Asignación no encontrada")
    monitor = assignment.monitor
    db.delete(assignment)
    if monitor.current_total_vigilancias > 0:
        monitor.current_total_vigilancias -= 1
    db.commit(); db.refresh(monitor)
    return templates.TemplateResponse("partials/undo_response.html", {
        "request": request, "monitor": monitor,
        "last_assignments": _last_10_assignments(db), "slot_labels": SLOT_LABELS,
    })


# ── Historial de monitor ──────────────────────────────────────────────────────

@app.get("/monitor/{monitor_id}", response_class=HTMLResponse)
def monitor_history(monitor_id: int, request: Request, db: Session = Depends(get_db)):
    monitor = db.query(Monitor).filter(Monitor.id == monitor_id).first()
    if not monitor:
        raise HTTPException(status_code=404, detail="Monitor no encontrado")
    assignments = (db.query(Assignment)
                   .filter(Assignment.monitor_id == monitor_id)
                   .order_by(Assignment.assigned_at.desc()).all())
    return templates.TemplateResponse("monitor_history.html", {
        "request": request, "monitor": monitor,
        "assignments": assignments, "slot_labels": SLOT_LABELS,
    })


# ── Búsqueda de monitores (nombre O correo) ───────────────────────────────────

@app.get("/search_monitor", response_class=HTMLResponse)
def search_monitor(request: Request, q: str = "", db: Session = Depends(get_db)):
    monitors: list[Monitor] = []
    if q.strip():
        s = f"%{q.strip()}%"
        monitors = (db.query(Monitor)
                    .filter(Monitor.last_name.ilike(s) | Monitor.first_name.ilike(s)
                            | Monitor.email.ilike(s))
                    .order_by(Monitor.last_name).limit(15).all())
    return templates.TemplateResponse("partials/search_results.html",
                                      {"request": request, "monitors": monitors, "query": q})


# ── Generar PDF por materia ───────────────────────────────────────────────────

@app.get("/pdf")
def generate_pdf(session: str = "", db: Session = Depends(get_db)):
    """
    Genera un PDF llamado 'Vigilancia-{materia}.pdf' con los monitores
    asignados en UNA SESIÓN ESPECÍFICA (un parcial), identificada por session_key.
    """
    if not session:
        raise HTTPException(status_code=400, detail="Se requiere el parámetro 'session'.")

    assignments = (db.query(Assignment)
                   .filter(Assignment.session_key == session)
                   .order_by(Assignment.assigned_at)
                   .all())

    if not assignments:
        raise HTTPException(
            status_code=404,
            detail="No se encontraron asignaciones para esta sesión. "
                   "Asegúrese de haber asignado monitores antes de generar el PDF."
        )

    # Datos de la sesión (todos los assignments comparten subject/day/slot)
    subject   = assignments[0].subject
    day       = assignments[0].day
    slot_raw  = assignments[0].slot
    slot_disp = SLOT_LABELS.get(slot_raw, slot_raw)

    # Deduplicar monitores (por si acaso)
    seen_ids: set[int] = set()
    monitors_info: list[tuple] = []
    for a in assignments:
        m = a.monitor
        if m.id not in seen_ids:
            seen_ids.add(m.id)
            monitors_info.append((
                m.last_name.strip(),
                m.first_name.strip(),
                m.email.strip(),
                (m.phone or "").strip(),
            ))

    # ── Construir PDF ──────────────────────────────────────────────────────
    buffer = io.BytesIO()
    fecha_gen = datetime.now().strftime('%d/%m/%Y')
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=1.5 * cm, rightMargin=1.5 * cm,
        topMargin=2 * cm, bottomMargin=1.5 * cm,
        title=f"Vigilancia - {subject}",
    )

    styles = getSampleStyleSheet()
    style_title = ParagraphStyle(
        "Title", parent=styles["Title"], fontSize=16, spaceAfter=2,
        textColor=colors.HexColor("#1a3f6f"), alignment=TA_CENTER,
    )
    style_subtitle = ParagraphStyle(
        "Sub", parent=styles["Normal"], fontSize=9,
        textColor=colors.HexColor("#555555"), alignment=TA_CENTER, spaceAfter=14,
    )
    style_cell_name = ParagraphStyle(
        "CellName", parent=styles["Normal"], fontSize=10, leading=13,
    )
    style_cell_email = ParagraphStyle(
        "CellEmail", parent=styles["Normal"], fontSize=8, leading=11,
        textColor=colors.HexColor("#555555"),
    )
    style_header = ParagraphStyle(
        "Hdr", parent=styles["Normal"], fontSize=10,
        textColor=colors.white, alignment=TA_CENTER,
    )

    col_headers = [
        Paragraph("Nombre y Correo", style_header),
        Paragraph("Celular", style_header),
        Paragraph("Salón", style_header),
        Paragraph("Apertura", style_header),
    ]

    table_data = [col_headers]
    for last_name, first_name, email, phone in monitors_info:
        table_data.append([
            [Paragraph(f"<b>{last_name}, {first_name}</b>", style_cell_name),
             Paragraph(email, style_cell_email)],
            Paragraph(phone if phone else "—", style_cell_email),
            "",   # Salón (vacío para escribir)
            "",   # Apertura (vacío para escribir)
        ])

    page_w = landscape(A4)[0] - 3 * cm
    col_widths = [page_w * 0.40, page_w * 0.18, page_w * 0.21, page_w * 0.21]

    table = Table(table_data, colWidths=col_widths, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND",    (0, 0), (-1, 0), colors.HexColor("#1a3f6f")),
        ("TEXTCOLOR",     (0, 0), (-1, 0), colors.white),
        ("FONTNAME",      (0, 0), (-1, 0), "Helvetica-Bold"),
        ("ALIGN",         (0, 0), (-1, 0), "CENTER"),
        ("VALIGN",        (0, 0), (-1, -1), "MIDDLE"),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 10),
        ("TOPPADDING",    (0, 0), (-1, 0), 10),
        ("TOPPADDING",    (0, 1), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 1), (-1, -1), 8),
        ("LEFTPADDING",   (0, 0), (0, -1), 10),
        ("ALIGN",         (1, 1), (-1, -1), "CENTER"),
        *[("ROWBACKGROUND", (0, i), (-1, i), colors.HexColor("#f0f4f8"))
          for i in range(2, len(table_data), 2)],
        ("GRID",         (0, 0), (-1, -1), 0.5, colors.HexColor("#cccccc")),
        ("LINEBELOW",    (0, 0), (-1, 0), 2,   colors.HexColor("#1a3f6f")),
        ("BACKGROUND",   (2, 1), (3, -1), colors.HexColor("#fafafa")),
    ]))

    story = [
        Paragraph(f"Vigilancia — {subject}", style_title),
        Paragraph(
            f"Día: {day}  ·  Franja: {slot_disp}  ·  "
            f"{len(monitors_info)} monitor{'es' if len(monitors_info)!=1 else ''}  ·  "
            f"Generado el {fecha_gen}",
            style_subtitle,
        ),
        table,
    ]
    doc.build(story)

    buffer.seek(0)
    safe_name = re.sub(r'[^\w\s-]', '', subject).strip().replace(' ', '_')
    filename = f"Vigilancia-{safe_name}.pdf"
    return StreamingResponse(
        buffer, media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# ── Reporte Excel (dos hojas) ─────────────────────────────────────────────────

@app.get("/report")
def report(db: Session = Depends(get_db)):
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment

    HEADER_FILL = PatternFill("solid", fgColor="1A3F6F")
    HEADER_FONT = Font(bold=True, color="FFFFFF")
    HEADER_ALIGN = Alignment(horizontal="center", vertical="center")

    wb = openpyxl.Workbook()

    # ── Hoja 1: Asignaciones ──────────────────────────────────────────────
    ws1 = wb.active
    ws1.title = "Asignaciones"
    headers1 = ["ID", "Apellidos", "Nombres", "Email", "Celular",
                 "Materia", "Día", "Franja", "Fecha Asignación"]
    ws1.append(headers1)
    for cell in ws1[1]:
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = HEADER_ALIGN

    assignments = db.query(Assignment).order_by(Assignment.assigned_at.desc()).all()
    for a in assignments:
        ws1.append([
            a.id,
            a.monitor.last_name,
            a.monitor.first_name,
            a.monitor.email,
            a.monitor.phone or "",
            a.subject,
            a.day,
            SLOT_LABELS.get(a.slot, a.slot),
            a.assigned_at.strftime("%Y-%m-%d %H:%M") if a.assigned_at else "",
        ])

    # Ajustar ancho de columnas automáticamente
    for col in ws1.columns:
        max_len = max((len(str(c.value or "")) for c in col), default=0)
        ws1.column_dimensions[col[0].column_letter].width = min(max_len + 4, 40)

    # ── Hoja 2: Resumen de Monitores ──────────────────────────────────────
    ws2 = wb.create_sheet("Resumen Monitores")
    headers2 = ["Apellidos", "Nombres", "Email", "Celular", "Total Vigilancias"]
    ws2.append(headers2)
    for cell in ws2[1]:
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = HEADER_ALIGN

    monitors = (db.query(Monitor)
                .order_by(Monitor.current_total_vigilancias.asc(), Monitor.last_name)
                .all())
    for m in monitors:
        ws2.append([
            m.last_name,
            m.first_name,
            m.email,
            m.phone or "",
            m.current_total_vigilancias,
        ])

    # Ajustar ancho de columnas
    for col in ws2.columns:
        max_len = max((len(str(c.value or "")) for c in col), default=0)
        ws2.column_dimensions[col[0].column_letter].width = min(max_len + 4, 40)

    # ── Serializar y devolver ─────────────────────────────────────────────
    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    filename = f"vigilancias_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# ── Nuevo semestre: borrar todos los datos ─────────────────────────────────────

@app.post("/reset")
def reset_semester(db: Session = Depends(get_db)):
    """Elimina TODOS los datos del sistema para empezar un semestre nuevo."""
    db.query(Assignment).delete()
    db.query(Availability).delete()
    db.query(Monitor).delete()
    db.query(Subject).delete()
    db.commit()
    return {"ok": True, "message": "Base de datos reiniciada para nuevo semestre."}


# ── Lista de correos por sesión (CSV) ─────────────────────────────────────────

@app.get("/emails")
def email_list(session: str = "", db: Session = Depends(get_db)):
    """Devuelve un CSV con apellidos, nombres y correo de los monitores de la sesión."""
    if not session:
        raise HTTPException(status_code=400, detail="Se requiere el parámetro 'session'.")

    assignments = (db.query(Assignment)
                   .filter(Assignment.session_key == session)
                   .order_by(Assignment.assigned_at)
                   .all())

    if not assignments:
        raise HTTPException(status_code=404,
                            detail="No hay asignaciones para esta sesión.")

    # Deduplicar por email conservando orden de asignación
    seen: set[int] = set()
    rows: list[tuple] = []
    for a in assignments:
        if a.monitor_id not in seen:
            seen.add(a.monitor_id)
            rows.append((a.monitor.last_name, a.monitor.first_name, a.monitor.email))

    first   = assignments[0]
    subject = first.subject
    _safe   = re.sub(r'[^\w]', '_', subject)
    filename = f"correos_{_safe}.csv"

    import csv, io as _io
    buf = _io.StringIO()
    w   = csv.writer(buf, quoting=csv.QUOTE_ALL)
    w.writerow(["Apellidos", "Nombres", "Email"])
    w.writerows(rows)

    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )
