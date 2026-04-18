import json
import math
import os
import shutil
import sqlite3
import uuid
from datetime import datetime

import firebase_admin
from firebase_admin import auth, credentials
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen import canvas
import requests

load_dotenv()

BASE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DATA_DIR = os.path.join(BASE, ".protohk_data")
DATA_DIR = os.getenv("PROTOHK_DATA_DIR", DEFAULT_DATA_DIR)
DB_PATH = os.path.join(DATA_DIR, "segurobot.db")
UPLOADS_DIR = os.path.join(DATA_DIR, "uploads")
REPORTS_DIR = os.path.join(UPLOADS_DIR, "reportes")
FIREBASE_CERT = os.path.join(BASE, "firebase-auth.json")
LEGACY_DB_PATH = os.path.join(BASE, "segurobot.db")
LEGACY_UPLOADS_DIR = os.path.join(BASE, "uploads")

os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(UPLOADS_DIR, exist_ok=True)
os.makedirs(REPORTS_DIR, exist_ok=True)

if not os.path.exists(DB_PATH) and os.path.exists(LEGACY_DB_PATH):
    shutil.copy2(LEGACY_DB_PATH, DB_PATH)

if os.path.isdir(LEGACY_UPLOADS_DIR):
    legacy_reports_dir = os.path.join(LEGACY_UPLOADS_DIR, "reportes")
    if os.path.isdir(legacy_reports_dir):
        for filename in os.listdir(legacy_reports_dir):
            src = os.path.join(legacy_reports_dir, filename)
            dst = os.path.join(REPORTS_DIR, filename)
            if os.path.isfile(src) and not os.path.exists(dst):
                shutil.copy2(src, dst)

if not firebase_admin._apps:
    firebase_admin.initialize_app(credentials.Certificate(FIREBASE_CERT))

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
DEFAULT_OPENROUTER_FREE_MODEL = "nvidia/nemotron-3-nano-30b-a3b:free"
OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions"


def get_openrouter_model() -> str:
    model = os.getenv("OPENROUTER_MODEL", DEFAULT_OPENROUTER_FREE_MODEL).strip()
    if not model or not model.endswith(":free"):
        return DEFAULT_OPENROUTER_FREE_MODEL
    return model


def dev_auth_enabled() -> bool:
    return os.getenv("PROTOHK_DEV_AUTH", os.getenv("CRASHLY_DEV_AUTH", "1")) == "1"

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def column_exists(conn, table: str, column: str) -> bool:
    cur = conn.execute(f"PRAGMA table_info({table})")
    return any(row[1] == column for row in cur.fetchall())


def add_column_if_missing(conn, table: str, column: str, definition: str):
    if not column_exists(conn, table, column):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db():
    conn = get_db()

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS mensajes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_uid TEXT NOT NULL,
            rol TEXT NOT NULL,
            contenido TEXT NOT NULL,
            creado_en DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS contactos_emergencia (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_uid TEXT NOT NULL,
            nombre TEXT NOT NULL,
            telefono TEXT NOT NULL,
            relacion TEXT,
            creado_en DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ajustadores (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL,
            telefono TEXT NOT NULL,
            lat REAL NOT NULL,
            lng REAL NOT NULL,
            disponible INTEGER DEFAULT 1,
            zona TEXT
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS emergencias (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_uid TEXT NOT NULL,
            lat REAL,
            lng REAL,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
            estado TEXT DEFAULT 'activa',
            ajustador_id INTEGER,
            g_force_registrado REAL DEFAULT 0,
            reporte_enviado INTEGER DEFAULT 0,
            contacto_notificado INTEGER DEFAULT 0
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS reportes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_uid TEXT NOT NULL,
            emergencia_id INTEGER,
            numero_reporte TEXT UNIQUE,
            descripcion TEXT,
            fotos TEXT,
            cotizacion_estimada REAL,
            estado TEXT DEFAULT 'en_proceso',
            creado_en DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS fotos_siniestro (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_uid TEXT NOT NULL,
            filename TEXT NOT NULL,
            ruta TEXT NOT NULL,
            subido_en DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS planes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL,
            descripcion TEXT
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS clientes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL,
            apellido TEXT NOT NULL,
            telefono TEXT,
            email TEXT
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS autos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            marca TEXT NOT NULL,
            modelo TEXT NOT NULL,
            anio INTEGER NOT NULL,
            placas TEXT NOT NULL
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS polizas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            numero_poliza TEXT UNIQUE NOT NULL,
            cliente_id INTEGER NOT NULL,
            auto_id INTEGER NOT NULL,
            plan_id INTEGER NOT NULL,
            fecha_vencimiento TEXT,
            estado TEXT DEFAULT 'activa'
        )
        """
    )

    add_column_if_missing(conn, "emergencias", "ajustador_id", "INTEGER")
    add_column_if_missing(conn, "emergencias", "g_force_registrado", "REAL DEFAULT 0")
    add_column_if_missing(conn, "emergencias", "reporte_enviado", "INTEGER DEFAULT 0")
    add_column_if_missing(conn, "emergencias", "contacto_notificado", "INTEGER DEFAULT 0")

    cur = conn.execute("SELECT COUNT(*) AS total FROM planes")
    if cur.fetchone()["total"] == 0:
        conn.executemany("INSERT INTO planes (nombre, descripcion) VALUES (?, ?)", [
            ("Básico", "Cobertura de daños a terceros"),
            ("Amplio", "Cobertura amplia con robo total"),
            ("Premium", "Cobertura total con asistencia vial 24/7"),
        ])
        conn.executemany("INSERT INTO clientes (nombre, apellido, telefono, email) VALUES (?, ?, ?, ?)", [
            ("Carlos", "Ramírez López", "5551234567", "carlos.ramirez@gmail.com"),
            ("María", "González Torres", "5559876543", "maria.gonzalez@hotmail.com"),
            ("Jorge", "Hernández Vega", "5554561234", "jorge.hdz@yahoo.com"),
        ])
        conn.executemany("INSERT INTO autos (marca, modelo, anio, placas) VALUES (?, ?, ?, ?)", [
            ("Toyota", "Corolla", 2021, "ABC-123-MX"),
            ("Nissan", "Versa", 2020, "XYZ-789-MX"),
            ("Volkswagen", "Jetta", 2022, "DEF-456-MX"),
        ])
        conn.executemany(
            "INSERT INTO polizas (numero_poliza, cliente_id, auto_id, plan_id, fecha_vencimiento, estado) VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("POL-2024-001", 1, 1, 3, "2025-12-31", "activa"),
                ("POL-2024-002", 2, 2, 2, "2025-06-30", "activa"),
                ("POL-2024-003", 3, 3, 1, "2024-11-15", "vencida"),
            ],
        )

    cur = conn.execute("SELECT COUNT(*) AS total FROM ajustadores")
    if cur.fetchone()["total"] == 0:
        conn.executemany(
            """
            INSERT INTO ajustadores (nombre, telefono, lat, lng, zona)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                ("Carlos Mendoza", "5551234567", 19.4326, -99.1332, "CDMX Centro"),
                ("Ana Ríos", "5559876543", 19.4500, -99.1600, "CDMX Norte"),
                ("Roberto Fuentes", "5554567890", 19.3800, -99.1200, "CDMX Sur"),
            ],
        )

    conn.commit()
    conn.close()


init_db()


def verificar_token(authorization: str):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Token inválido")
    token = authorization.split("Bearer ", 1)[1].strip()
    if token.startswith("dev-") or dev_auth_enabled():
        return token.replace("dev-", "") or "dev-local"
    try:
        decoded = auth.verify_id_token(token)
        return decoded["uid"]
    except Exception:
        if dev_auth_enabled():
            return token.replace("dev-", "") or "dev-local"
        raise HTTPException(status_code=401, detail="Token expirado o inválido")


def get_usuario_email(uid: str):
    try:
        user = auth.get_user(uid)
        return getattr(user, "email", None)
    except Exception:
        return None


def buscar_poliza(numero_poliza: str):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT
            p.numero_poliza,
            c.nombre,
            c.apellido,
            c.telefono,
            a.marca,
            a.modelo,
            a.anio,
            a.placas,
            pl.nombre AS plan_nombre,
            p.fecha_vencimiento,
            p.estado
        FROM polizas p
        JOIN clientes c ON p.cliente_id = c.id
        JOIN autos a ON p.auto_id = a.id
        JOIN planes pl ON p.plan_id = pl.id
        WHERE p.numero_poliza = ?
        """,
        (numero_poliza.upper(),),
    )
    row = cur.fetchone()
    conn.close()
    return row


def construir_contexto_poliza(poliza):
    if not poliza:
        return "No se encontró una póliza con ese número."
    return (
        f"Póliza: {poliza['numero_poliza']}\n"
        f"Cliente: {poliza['nombre']} {poliza['apellido']}\n"
        f"Teléfono: {poliza['telefono']}\n"
        f"Auto: {poliza['marca']} {poliza['modelo']} {poliza['anio']} | Placas: {poliza['placas']}\n"
        f"Plan: {poliza['plan_nombre']}\n"
        f"Vencimiento: {poliza['fecha_vencimiento']}\n"
        f"Estado: {poliza['estado']}"
    )


def cargar_historial(uid: str):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT rol, contenido
        FROM mensajes
        WHERE usuario_uid = ?
        ORDER BY creado_en ASC, id ASC
        LIMIT 20
        """,
        (uid,),
    )
    rows = cur.fetchall()
    conn.close()
    return [{"role": "assistant" if row["rol"] == "model" else row["rol"], "content": row["contenido"]} for row in rows]


def guardar_mensaje(uid: str, rol: str, contenido: str):
    conn = get_db()
    conn.execute(
        """
        INSERT INTO mensajes (usuario_uid, rol, contenido)
        VALUES (?, ?, ?)
        """,
        (uid, rol, contenido),
    )
    conn.commit()
    conn.close()


def guardar_foto(uid: str, filename: str, ruta: str):
    conn = get_db()
    conn.execute(
        """
        INSERT INTO fotos_siniestro (usuario_uid, filename, ruta)
        VALUES (?, ?, ?)
        """,
        (uid, filename, ruta),
    )
    conn.commit()
    conn.close()


def fotos_usuario(uid: str):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT filename, ruta
        FROM fotos_siniestro
        WHERE usuario_uid = ?
        ORDER BY subido_en DESC, id DESC
        """,
        (uid,),
    )
    rows = cur.fetchall()
    conn.close()
    return [dict(row) for row in rows]


def buscar_contacto_emergencia(uid: str):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT nombre, telefono, relacion
        FROM contactos_emergencia
        WHERE usuario_uid = ?
        ORDER BY creado_en ASC, id ASC
        LIMIT 1
        """,
        (uid,),
    )
    row = cur.fetchone()
    conn.close()
    return row


def buscar_ajustador_mas_cercano(lat: float, lng: float, solo_disponible: bool = True):
    conn = get_db()
    cur = conn.cursor()
    query = "SELECT * FROM ajustadores"
    params = []
    if solo_disponible:
        query += " WHERE disponible = 1"
    cur.execute(query, params)
    rows = cur.fetchall()
    conn.close()

    if not rows:
        return None

    best = None
    best_distance = None
    for row in rows:
        distance = math.sqrt((row["lat"] - lat) ** 2 + (row["lng"] - lng) ** 2)
        if best_distance is None or distance < best_distance:
            best = row
            best_distance = distance

    if best is None:
        return None

    eta = max(5, min(45, int(best_distance * 1000)))
    data = dict(best)
    data["distancia"] = best_distance
    data["eta_minutos"] = eta
    return data


def reservar_ajustador(ajustador_id: int):
    conn = get_db()
    conn.execute("UPDATE ajustadores SET disponible = 0 WHERE id = ?", (ajustador_id,))
    conn.commit()
    conn.close()


def guardar_emergencia(uid: str, lat, lng, estado: str, ajustador_id=None, g_force_registrado=0.0, contacto_notificado=0):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO emergencias (
            usuario_uid, lat, lng, estado, ajustador_id, g_force_registrado, reporte_enviado, contacto_notificado
        )
        VALUES (?, ?, ?, ?, ?, ?, 0, ?)
        """,
        (uid, lat, lng, estado, ajustador_id, g_force_registrado, contacto_notificado),
    )
    emergencia_id = cur.lastrowid
    conn.commit()
    conn.close()
    return emergencia_id


def guardar_reporte(uid: str, emergencia_id: int, numero_reporte: str, descripcion: str, fotos, cotizacion_estimada: float):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO reportes (usuario_uid, emergencia_id, numero_reporte, descripcion, fotos, cotizacion_estimada, estado)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (uid, emergencia_id, numero_reporte, descripcion, json.dumps(fotos, ensure_ascii=False), cotizacion_estimada, "en_proceso"),
    )
    reporte_id = cur.lastrowid
    conn.commit()
    conn.close()
    return reporte_id


def actualizar_reporte_numero(reporte_id: int, numero_reporte: str):
    conn = get_db()
    conn.execute("UPDATE reportes SET numero_reporte = ? WHERE id = ?", (numero_reporte, reporte_id))
    conn.commit()
    conn.close()


def obtener_reporte_por_emergencia(emergencia_id: int, uid: str = None):
    conn = get_db()
    cur = conn.cursor()
    if uid is None:
        cur.execute("SELECT * FROM reportes WHERE emergencia_id = ? ORDER BY id DESC LIMIT 1", (emergencia_id,))
    else:
        cur.execute(
            "SELECT * FROM reportes WHERE emergencia_id = ? AND usuario_uid = ? ORDER BY id DESC LIMIT 1",
            (emergencia_id, uid),
        )
    row = cur.fetchone()
    conn.close()
    return row


def obtener_emergencia(emergencia_id: int, uid: str = None):
    conn = get_db()
    cur = conn.cursor()
    if uid is None:
        cur.execute("SELECT * FROM emergencias WHERE id = ?", (emergencia_id,))
    else:
        cur.execute("SELECT * FROM emergencias WHERE id = ? AND usuario_uid = ?", (emergencia_id, uid))
    row = cur.fetchone()
    conn.close()
    return row


def construir_prompt_cotizacion(descripcion: str):
    return (
        "Eres un ajustador de seguros. Basado en esta descripción de accidente: "
        f"'{descripcion}', genera SOLO un número entero en pesos mexicanos como estimado de daños entre 5000 y 150000. "
        "Responde ÚNICAMENTE con el número, sin texto adicional."
    )


def _openai_headers():
    return {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://protohk.app",
        "X-Title": "Proto HK",
    }


def respuesta_local_seguro(mensaje: str, contexto_poliza: str = "") -> str:
    texto = (mensaje or "").strip()
    texto_l = texto.lower()

    if any(palabra in texto_l for palabra in ("choque", "accidente", "siniestro", "emergencia")):
        return (
            "Mantengamos la calma. Confirma si hay lesionados, comparte tu ubicacion y sube fotos del vehiculo. "
            "Si quieres, te ayudo a levantar el reporte ahora."
        )

    if any(palabra in texto_l for palabra in ("cotiza", "cotizacion", "asegurar", "seguro nuevo")):
        return (
            "Puedo darte una cotizacion inicial. Comparte marca, modelo, anio del auto y cobertura deseada "
            "para darte un rango aproximado."
        )

    if "poliza" in texto_l or "pol-" in texto_l:
        if contexto_poliza and "No se encontr" not in contexto_poliza:
            resumen = "\n".join(contexto_poliza.splitlines()[:4])
            return f"Encontre datos de la poliza:\n{resumen}\n¿Quieres que revisemos cobertura, vigencia o estatus?"
        return "No encontre esa poliza en la base local. Verifica el numero y la revisamos otra vez."

    if any(palabra in texto_l for palabra in ("hola", "buenas", "buen dia")):
        return "Hola. Soy Proto HK y puedo ayudarte con accidentes, reportes, fotos y cotizaciones. ¿Que necesitas hoy?"

    return (
        "Puedo ayudarte con reportar un accidente, revisar una poliza o iniciar una cotizacion. "
        "Dime que necesitas y avanzamos paso a paso."
    )


def generar_respuesta_openai(system_prompt: str, historial, mensaje: str) -> str:
    if not OPENROUTER_API_KEY:
        raise HTTPException(status_code=500, detail="Falta OPENROUTER_API_KEY")

    messages = [{"role": "system", "content": system_prompt}]
    for item in historial[-20:]:
        role = item.get("role") if isinstance(item, dict) else None
        content = item.get("content") if isinstance(item, dict) else None
        if role in {"user", "assistant"} and content:
            messages.append({"role": role, "content": str(content)})

    messages.append({"role": "user", "content": mensaje})

    payload = {
        "model": get_openrouter_model(),
        "messages": messages,
        "temperature": 0.7,
        "max_tokens": 256,
    }

    response = requests.post(OPENROUTER_API_URL, json=payload, headers=_openai_headers(), timeout=45)
    if response.status_code >= 400:
        raise HTTPException(
            status_code=502,
            detail=f"OpenRouter error {response.status_code}: {response.text[:300]}",
        )

    texto = response.json()["choices"][0]["message"]["content"].strip()
    if not texto:
        raise HTTPException(status_code=502, detail="OpenRouter no devolvio texto")
    return texto


def generar_respuesta_chat(system_prompt: str, historial, mensaje: str, contexto_poliza: str = "") -> str:
    if OPENROUTER_API_KEY:
        try:
            return generar_respuesta_openai(system_prompt, historial, mensaje)
        except Exception:
            pass
    return respuesta_local_seguro(mensaje, contexto_poliza)


def cotizacion_estimada_por_openai(descripcion: str):
    try:
        respuesta = requests.post(
            OPENROUTER_API_URL,
            json={
                "model": get_openrouter_model(),
                "messages": [
                    {"role": "system", "content": "Eres un ajustador de seguros. Responde solo con números enteros y nada más."},
                    {"role": "user", "content": construir_prompt_cotizacion(descripcion)},
                ],
                "temperature": 0.2,
                "max_tokens": 32,
            },
            headers=_openai_headers(),
            timeout=45,
        )
        if respuesta.status_code >= 400:
            raise ValueError(respuesta.text)
        texto = respuesta.json()["choices"][0]["message"]["content"].strip()
        solo_digitos = "".join(ch for ch in texto if ch.isdigit())
        if not solo_digitos:
            raise ValueError("sin numero")
        monto = int(solo_digitos)
    except Exception:
        monto = 15000
    monto = max(5000, min(150000, monto))
    return float(monto)


def generar_numero_reporte(reporte_id: int):
    return f"PHK-{datetime.now().year}-{reporte_id:05d}"


def pdf_path_for(numero_reporte: str):
    return os.path.join(REPORTS_DIR, f"{numero_reporte}.pdf")


def draw_wrapped_text(pdf, text: str, x: int, y: int, width: int, font_name: str = "Helvetica", font_size: int = 10, leading: int = 13):
    pdf.setFont(font_name, font_size)
    lines = simpleSplit(text or "", font_name, font_size, width)
    for line in lines:
        pdf.drawString(x, y, line)
        y -= leading
    return y


SYSTEM_PROMPT = """
Eres Proto HK, asistente virtual de seguros automotrices mexicano.
Ayudas en tres escenarios:
1. ACCIDENTE: guías paso a paso para reportar un siniestro.
2. COTIZACIÓN: ayudas a cotizar un seguro nuevo.
3. CONSULTA: resuelves dudas sobre póliza, coberturas y pagos.

Reglas:
- Sé empático, claro y directo.
- Máximo 3 líneas por respuesta.
- Siempre termina con una pregunta para avanzar.
- Si detectas un número POL-XXXX, búscalo en la base de datos.
- Si mencionan accidente, entra al flujo 1 inmediatamente.
- Responde siempre en español.
"""


@app.get("/")
def root():
    return {"status": "Proto HK activo"}


@app.post("/chat")
async def chat(Body: str = Form(...), authorization: str = Header(...)):
    uid = verificar_token(authorization)
    mensaje = Body.strip()

    contexto_poliza = ""
    for token in mensaje.replace(",", " ").split():
        token_normalizado = token.upper()
        if token_normalizado.startswith("POL-"):
            poliza = buscar_poliza(token_normalizado)
            contexto_poliza = construir_contexto_poliza(poliza)
            break

    historial = cargar_historial(uid)
    guardar_mensaje(uid, "user", mensaje)

    prompt = SYSTEM_PROMPT
    if contexto_poliza:
        prompt += f"\n\nContexto de póliza:\n{contexto_poliza}"

    texto = generar_respuesta_chat(prompt, historial, mensaje, contexto_poliza)

    guardar_mensaje(uid, "assistant", texto)
    return JSONResponse({"respuesta": texto})


@app.post("/foto")
async def foto(archivo: UploadFile = File(...), authorization: str = Header(...)):
    uid = verificar_token(authorization)
    ext = os.path.splitext(archivo.filename or "")[1].lower()
    filename = f"{uuid.uuid4().hex}{ext}"
    ruta = os.path.join(UPLOADS_DIR, filename)

    with open(ruta, "wb") as f:
        f.write(await archivo.read())

    guardar_foto(uid, filename, ruta)
    return JSONResponse({"ok": True, "filename": filename})


@app.get("/ajustador-cercano")
async def ajustador_cercano(lat: float, lng: float, authorization: str = Header(...)):
    verificar_token(authorization)
    ajustador = buscar_ajustador_mas_cercano(lat, lng, solo_disponible=True)
    if not ajustador:
        raise HTTPException(status_code=404, detail="No hay ajustadores disponibles")
    return JSONResponse(
        {
            "ok": True,
            "nombre": ajustador["nombre"],
            "telefono": ajustador["telefono"],
            "eta_minutos": ajustador["eta_minutos"],
            "zona": ajustador["zona"],
        }
    )


@app.post("/emergencia")
async def emergencia(
    lat: float = Form(...),
    lng: float = Form(...),
    g_force: float = Form(0.0),
    authorization: str = Header(...),
):
    uid = verificar_token(authorization)

    ajustador = buscar_ajustador_mas_cercano(lat, lng, solo_disponible=True)
    if not ajustador:
        raise HTTPException(status_code=503, detail="No hay ajustadores disponibles")

    reservar_ajustador(ajustador["id"])

    contacto = buscar_contacto_emergencia(uid)
    contacto_notificado = 1 if contacto else 0

    emergencia_id = guardar_emergencia(
        uid=uid,
        lat=lat,
        lng=lng,
        estado="activa",
        ajustador_id=ajustador["id"],
        g_force_registrado=g_force,
        contacto_notificado=contacto_notificado,
    )

    return JSONResponse(
        {
            "ok": True,
            "mensaje": "Servicios notificados",
            "ajustador": {
                "nombre": ajustador["nombre"],
                "telefono": ajustador["telefono"],
                "eta_minutos": ajustador["eta_minutos"],
            },
            "contacto_notificado": bool(contacto),
            "numero_emergencia": emergencia_id,
        }
    )


@app.post("/reporte-emergencia")
async def reporte_emergencia(
    emergencia_id: int = Form(...),
    descripcion: str = Form(...),
    authorization: str = Header(...),
):
    uid = verificar_token(authorization)
    emergencia_row = obtener_emergencia(emergencia_id, uid)
    if not emergencia_row:
        raise HTTPException(status_code=404, detail="Emergencia no encontrada")

    fotos = fotos_usuario(uid)
    fotos_rutas = [foto["ruta"] for foto in fotos]
    cotizacion = cotizacion_estimada_por_openai(descripcion)

    conn = get_db()
    cur = conn.cursor()
    temp_numero = f"TMP-{uuid.uuid4().hex[:12]}"
    cur.execute(
        """
        INSERT INTO reportes (usuario_uid, emergencia_id, numero_reporte, descripcion, fotos, cotizacion_estimada, estado)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            uid,
            emergencia_id,
            temp_numero,
            descripcion,
            json.dumps(fotos_rutas, ensure_ascii=False),
            cotizacion,
            "en_proceso",
        ),
    )
    reporte_id = cur.lastrowid
    numero_reporte = generar_numero_reporte(reporte_id)
    cur.execute("UPDATE reportes SET numero_reporte = ? WHERE id = ?", (numero_reporte, reporte_id))
    cur.execute("UPDATE emergencias SET reporte_enviado = 1 WHERE id = ?", (emergencia_id,))
    conn.commit()
    conn.close()

    return JSONResponse(
        {
            "ok": True,
            "numero_reporte": numero_reporte,
            "cotizacion_estimada": cotizacion,
            "mensaje": "Reporte generado exitosamente",
            "emergencia_id": emergencia_id,
            "reporte_id": reporte_id,
        }
    )


@app.get("/reporte/{emergencia_id}")
async def reporte_detalle(emergencia_id: int, authorization: str = Header(...)):
    uid = verificar_token(authorization)
    emergencia_row = obtener_emergencia(emergencia_id, uid)
    reporte_row = obtener_reporte_por_emergencia(emergencia_id, uid)

    if not emergencia_row or not reporte_row:
        raise HTTPException(status_code=404, detail="Reporte no encontrado")

    ajustador = None
    if emergencia_row["ajustador_id"]:
        conn = get_db()
        cur = conn.cursor()
        cur.execute("SELECT * FROM ajustadores WHERE id = ?", (emergencia_row["ajustador_id"],))
        ajustador_row = cur.fetchone()
        conn.close()
        if ajustador_row:
            ajustador = dict(ajustador_row)

    data = dict(reporte_row)
    data["fotos"] = json.loads(data["fotos"]) if data.get("fotos") else []
    return JSONResponse(
        {
            "ok": True,
            "reporte": data,
            "emergencia": dict(emergencia_row),
            "ajustador": ajustador,
        }
    )


@app.get("/reporte/{emergencia_id}/pdf")
async def reporte_pdf(emergencia_id: int, authorization: str = Header(...)):
    uid = verificar_token(authorization)
    emergencia_row = obtener_emergencia(emergencia_id, uid)
    reporte_row = obtener_reporte_por_emergencia(emergencia_id, uid)

    if not emergencia_row or not reporte_row:
        raise HTTPException(status_code=404, detail="Reporte no encontrado")

    data = dict(reporte_row)
    data["fotos"] = json.loads(data["fotos"]) if data.get("fotos") else []

    ajustador = None
    if emergencia_row["ajustador_id"]:
        conn = get_db()
        cur = conn.cursor()
        cur.execute("SELECT * FROM ajustadores WHERE id = ?", (emergencia_row["ajustador_id"],))
        ajustador_row = cur.fetchone()
        conn.close()
        if ajustador_row:
            ajustador = dict(ajustador_row)

    pdf_file_path = pdf_path_for(data["numero_reporte"])
    pdf = canvas.Canvas(pdf_file_path, pagesize=LETTER)
    width, height = LETTER

    pdf.setFillColorRGB(0.04, 0.72, 0.76)
    pdf.rect(0, height - 80, width, 80, fill=1, stroke=0)
    pdf.setFillColorRGB(1, 1, 1)
    pdf.setFont("Helvetica-Bold", 20)
    pdf.drawString(40, height - 45, "PROTO HK - Reporte de Siniestro")

    pdf.setFillColorRGB(0.07, 0.16, 0.17)
    y = height - 110
    y = draw_wrapped_text(pdf, f"Número de reporte: {data['numero_reporte']}", 40, y, 520, "Helvetica-Bold", 12, 16)
    y -= 8
    y = draw_wrapped_text(pdf, f"Fecha: {data.get('creado_en', '')}", 40, y, 520, "Helvetica", 10, 14)
    y = draw_wrapped_text(pdf, f"Usuario UID: {uid}", 40, y - 8, 520, "Helvetica", 10, 14)
    y = draw_wrapped_text(pdf, f"Email: {get_usuario_email(uid) or 'No disponible'}", 40, y - 2, 520, "Helvetica", 10, 14)
    y -= 10
    y = draw_wrapped_text(pdf, f"Ubicación del accidente: lat {emergencia_row['lat']} / lng {emergencia_row['lng']}", 40, y, 520, "Helvetica", 10, 14)
    y -= 4
    y = draw_wrapped_text(pdf, "Descripción del siniestro:", 40, y, 520, "Helvetica-Bold", 11, 15)
    y = draw_wrapped_text(pdf, data["descripcion"] or "", 40, y - 2, 520, "Helvetica", 10, 14)
    y -= 10

    if ajustador:
        y = draw_wrapped_text(pdf, f"Ajustador asignado: {ajustador['nombre']} | Tel: {ajustador['telefono']}", 40, y, 520, "Helvetica", 10, 14)
        y -= 4

    y = draw_wrapped_text(pdf, f"Cotización estimada: ${float(data['cotizacion_estimada']):,.0f} MXN", 40, y, 520, "Helvetica-Bold", 12, 16)
    y -= 8
    y = draw_wrapped_text(pdf, "Fotos adjuntas:", 40, y, 520, "Helvetica-Bold", 11, 15)
    if data["fotos"]:
        for foto in data["fotos"]:
            y = draw_wrapped_text(pdf, f"- {os.path.basename(foto)}", 56, y - 2, 500, "Helvetica", 10, 13)
            if y < 90:
                pdf.showPage()
                y = height - 80
    else:
        y = draw_wrapped_text(pdf, "- Sin fotos adjuntas", 56, y - 2, 500, "Helvetica", 10, 13)

    pdf.setFont("Helvetica-Oblique", 9)
    pdf.drawCentredString(width / 2, 28, "Este reporte fue generado automaticamente por Proto HK")
    pdf.save()

    return FileResponse(
        pdf_file_path,
        media_type="application/pdf",
        filename=f"{data['numero_reporte']}.pdf",
    )


@app.delete("/chat/historial")
async def borrar_historial(authorization: str = Header(...)):
    uid = verificar_token(authorization)
    conn = get_db()
    conn.execute("DELETE FROM mensajes WHERE usuario_uid = ?", (uid,))
    conn.commit()
    conn.close()
    return {"ok": True}
