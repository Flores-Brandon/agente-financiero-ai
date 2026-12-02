from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import sqlite3
import json
import re
import ast
import difflib
from datetime import datetime, timedelta
from groq import Groq, RateLimitError

# ==========================================
# 1. CONFIGURACIÓN INICIAL Y GROQ
# ==========================================
app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

import os
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "TU_API_KEY_AQUI")
client = Groq(api_key=GROQ_API_KEY)
MODEL_NAME = "qwen/qwen3.8-27b"

# ==========================================
# 2. BASE DE DATOS
# ==========================================
def init_db():
    conn = sqlite3.connect('finanzas.db')
    c = conn.cursor()
    
    # Tabla de Gastos
    c.execute('''CREATE TABLE IF NOT EXISTS gastos
                 (id INTEGER PRIMARY KEY AUTOINCREMENT, 
                  categoria TEXT, 
                  monto REAL,
                  fecha TEXT)''')
                  
    # Tabla de Ingresos
    c.execute('''CREATE TABLE IF NOT EXISTS ingresos
                 (id INTEGER PRIMARY KEY AUTOINCREMENT, 
                  monto REAL, 
                  fecha TEXT)''')
                  
    # Tabla de Suscripciones / Gastos Fijos
    c.execute('''CREATE TABLE IF NOT EXISTS suscripciones
                 (id INTEGER PRIMARY KEY AUTOINCREMENT, 
                  nombre TEXT, 
                  monto REAL)''')

    # Tabla de Metas de Ahorro
    c.execute('''CREATE TABLE IF NOT EXISTS metas
                 (id INTEGER PRIMARY KEY AUTOINCREMENT, 
                  nombre TEXT, 
                  monto_objetivo REAL,
                  monto_actual REAL DEFAULT 0.0)''')

    # Tabla de Presupuestos por Categoría (límites mensuales)
    c.execute('''CREATE TABLE IF NOT EXISTS presupuestos_categoria
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  categoria TEXT UNIQUE,
                  limite_mensual REAL)''')

    # Tabla de Historial de Abonos a Metas de Ahorro
    c.execute('''CREATE TABLE IF NOT EXISTS abonos_metas
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  meta_id INTEGER,
                  meta_nombre TEXT,
                  monto REAL,
                  fecha TEXT)''')
                  
    # Presupuesto inicial por defecto si está vacío
    c.execute("SELECT COUNT(*) FROM ingresos")
    if c.fetchone()[0] == 0:
        hoy = datetime.now().strftime("%Y-%m-%d")
        c.execute("INSERT INTO ingresos (monto, fecha) VALUES (?, ?)", (2000.0, hoy))
        
    conn.commit()
    conn.close()

init_db()

# ==========================================
# 3. MODELOS DE DATOS (Pydantic)
# ==========================================
class MensajeItem(BaseModel):
    role: str
    content: str
    tipo: str | None = None

class MensajeUsuario(BaseModel):
    texto: str
    historial: list[MensajeItem] = []

class IngresoData(BaseModel):
    monto: float

class GastoUpdate(BaseModel):
    monto: float

class MetaData(BaseModel):
    nombre: str
    monto_objetivo: float

class AbonoMeta(BaseModel):
    monto: float

# ==========================================
# 4. HERRAMIENTAS DEL AGENTE (Tools)
# ==========================================
tools = [
    {
        "type": "function",
        "function": {
            "name": "guardar_gasto",
            "description": "Guarda uno o múltiples gastos en el historial. Detecta si es una suscripción o gasto fijo recurrente.",
            "parameters": {
                "type": "object",
                "properties": {
                    "gastos": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "categoria": {"type": "string"},
                                "monto": {"type": "number"},
                                "fecha": {
                                    "type": "string",
                                    "description": "Fecha del gasto en formato YYYY-MM-DD."
                                },
                                "es_suscripcion": {
                                    "type": "boolean",
                                    "description": "True SOLO si es un gasto fijo o suscripción (Netflix, Spotify, renta, luz, internet, gimnasio)."
                                },
                                "nombre_suscripcion": {
                                    "type": "string",
                                    "description": "Nombre comercial del servicio (ej. 'Netflix', 'Gimnasio'). Solo si es_suscripcion es True."
                                }
                            },
                            "required": ["categoria", "monto", "fecha"]
                        }
                    }
                },
                "required": ["gastos"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "abonar_meta_ahorro",
            "description": "Abona/destina una cantidad de dinero a una meta de ahorro existente del usuario.",
            "parameters": {
                "type": "object",
                "properties": {
                    "nombre_meta": {
                        "type": "string",
                        "description": "Nombre aproximado o exacto de la meta de ahorro (ej. 'Viaje', 'Fondo de Emergencia')."
                    },
                    "monto": {
                        "type": "number",
                        "description": "Monto a abonar a la meta."
                    }
                },
                "required": ["nombre_meta", "monto"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "registrar_ingreso",
            "description": "Registra un ingreso de dinero adicional en la tabla de ingresos cuando el usuario no pide distribución quincenal 50/30/20 (ej. 'Agrega $500 a mi presupuesto', 'Recibí un bono de $1,200').",
            "parameters": {
                "type": "object",
                "properties": {
                    "monto": {
                        "type": "number",
                        "description": "Monto del ingreso recibido."
                    },
                    "fecha": {
                        "type": "string",
                        "description": "Fecha del ingreso en formato YYYY-MM-DD."
                    }
                },
                "required": ["monto"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "distribuir_quincena",
            "description": "Registra una quincena o salario reportado (ej. 'Me llegaron $10,000', 'Distribuye mi quincena de $8,500'), descuenta las suscripciones comprometidas y calcula exactamente la regla 50/30/20 sobre el saldo remanente.",
            "parameters": {
                "type": "object",
                "properties": {
                    "monto_ingreso": {
                        "type": "number",
                        "description": "Monto total de la quincena o salario reportado."
                    },
                    "registrar_en_ingresos": {
                        "type": "boolean",
                        "description": "True (por defecto) para sumar el ingreso a la base de datos y actualizar el saldo disponible. False solo si el usuario pide explícitamente simular sin guardar."
                    }
                },
                "required": ["monto_ingreso"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "configurar_limite_categoria",
            "description": "Configura o actualiza un límite de presupuesto mensual para una categoría de gasto (ej. 'Ponme un límite de $2,500 al mes en comida').",
            "parameters": {
                "type": "object",
                "properties": {
                    "categoria": {
                        "type": "string",
                        "description": "Nombre de la categoría (ej. 'Comida', 'Transporte', 'Entretenimiento', 'Otros')."
                    },
                    "limite_mensual": {
                        "type": "number",
                        "description": "Monto máximo mensual permitido para esa categoría."
                    }
                },
                "required": ["categoria", "limite_mensual"]
            }
        }
    }
]

# ==========================================
# 5. ENDPOINTS DE LA API
# ==========================================

@app.get("/api/presupuesto")
async def obtener_presupuesto():
    conn = sqlite3.connect('finanzas.db')
    c = conn.cursor()
    c.execute("SELECT SUM(monto) FROM ingresos")
    total_ingresos = c.fetchone()[0] or 0.0
    c.execute("SELECT SUM(monto) FROM gastos")
    total_gastos = c.fetchone()[0] or 0.0
    conn.close()
    
    return {
        "presupuesto_total": total_ingresos,
        "gastado": total_gastos,
        "disponible": total_ingresos - total_gastos
    }

@app.get("/api/historial")
async def obtener_historial():
    conn = sqlite3.connect('finanzas.db')
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("SELECT id, categoria, monto, fecha FROM gastos ORDER BY id ASC")
    filas = c.fetchall()
    conn.close()
    return [dict(fila) for fila in filas]

@app.get("/api/movimientos")
async def obtener_movimientos():
    conn = sqlite3.connect('finanzas.db')
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute('''
        SELECT id, 'gasto' AS tipo, categoria AS titulo, monto, fecha
        FROM gastos
        UNION ALL
        SELECT id, 'abono_meta' AS tipo, 'Meta: ' || meta_nombre AS titulo, monto, fecha
        FROM abonos_metas
        UNION ALL
        SELECT id, 'ingreso' AS tipo, 'Ingreso a presupuesto' AS titulo, monto, fecha
        FROM ingresos
        ORDER BY fecha DESC, id DESC
    ''')
    filas = c.fetchall()
    conn.close()
    return [dict(fila) for fila in filas]

@app.post("/api/ingresos")
async def agregar_ingreso(ingreso: IngresoData):
    hoy = datetime.now().strftime("%Y-%m-%d")
    conn = sqlite3.connect('finanzas.db')
    c = conn.cursor()
    c.execute("INSERT INTO ingresos (monto, fecha) VALUES (?, ?)", (ingreso.monto, hoy))
    conn.commit()
    
    c.execute("SELECT SUM(monto) FROM ingresos")
    total_ingresos = c.fetchone()[0] or 0.0
    conn.close()
    return {"status": "ok", "nuevo_presupuesto": total_ingresos}

@app.delete("/api/gastos/{gasto_id}")
async def borrar_gasto(gasto_id: int):
    conn = sqlite3.connect('finanzas.db')
    c = conn.cursor()
    c.execute("DELETE FROM gastos WHERE id = ?", (gasto_id,))
    conn.commit()
    conn.close()
    return {"status": "ok"}

@app.put("/api/gastos/{gasto_id}")
async def editar_gasto(gasto_id: int, gasto: GastoUpdate):
    conn = sqlite3.connect('finanzas.db')
    c = conn.cursor()
    c.execute("UPDATE gastos SET monto = ? WHERE id = ?", (gasto.monto, gasto_id))
    conn.commit()
    conn.close()
    return {"status": "ok"}

# Endpoints Suscripciones
@app.get("/api/suscripciones")
async def obtener_suscripciones():
    conn = sqlite3.connect('finanzas.db')
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("SELECT SUM(monto) FROM suscripciones")
    total_suscripciones = c.fetchone()[0] or 0.0
    c.execute("SELECT id, nombre, monto FROM suscripciones ORDER BY id DESC")
    lista = c.fetchall()
    conn.close()
    return {
        "total_comprometido": total_suscripciones,
        "lista": [dict(fila) for fila in lista]
    }

@app.delete("/api/suscripciones/{subs_id}")
async def borrar_suscripcion(subs_id: int):
    conn = sqlite3.connect('finanzas.db')
    c = conn.cursor()
    c.execute("DELETE FROM suscripciones WHERE id = ?", (subs_id,))
    conn.commit()
    conn.close()
    return {"status": "ok"}

# Endpoints Metas
@app.get("/api/metas")
async def obtener_metas():
    conn = sqlite3.connect('finanzas.db')
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("SELECT SUM(monto_actual) FROM metas")
    total_ahorrado = c.fetchone()[0] or 0.0
    c.execute("SELECT id, nombre, monto_objetivo, monto_actual FROM metas ORDER BY id ASC")
    lista = c.fetchall()
    conn.close()
    return {
        "total_ahorrado": total_ahorrado,
        "lista": [dict(fila) for fila in lista]
    }

@app.post("/api/metas")
async def crear_meta(meta: MetaData):
    conn = sqlite3.connect('finanzas.db')
    c = conn.cursor()
    c.execute("INSERT INTO metas (nombre, monto_objetivo, monto_actual) VALUES (?, ?, 0.0)", 
              (meta.nombre, meta.monto_objetivo))
    conn.commit()
    conn.close()
    return {"status": "ok"}

@app.post("/api/metas/{meta_id}/abonar")
async def abonar_meta(meta_id: int, abono: AbonoMeta):
    hoy = datetime.now().strftime("%Y-%m-%d")
    conn = sqlite3.connect('finanzas.db')
    c = conn.cursor()
    c.execute("SELECT nombre FROM metas WHERE id = ?", (meta_id,))
    fila_meta = c.fetchone()
    if fila_meta:
        c.execute("UPDATE metas SET monto_actual = monto_actual + ? WHERE id = ?", (abono.monto, meta_id))
        c.execute(
            "INSERT INTO abonos_metas (meta_id, meta_nombre, monto, fecha) VALUES (?, ?, ?, ?)",
            (meta_id, fila_meta[0], abono.monto, hoy)
        )
        conn.commit()
    conn.close()
    return {"status": "ok"}

@app.delete("/api/metas/{meta_id}")
async def borrar_meta(meta_id: int):
    conn = sqlite3.connect('finanzas.db')
    c = conn.cursor()
    c.execute("DELETE FROM metas WHERE id = ?", (meta_id,))
    conn.commit()
    conn.close()
    return {"status": "ok"}

# ==========================================
# 6. UTILIDADES DEL CHATBOT Y LÓGICA FINANCIERA
# ==========================================
def extraer_sugerencias(texto: str) -> tuple[str, list[str]]:
    """Extrae el bloque opcional [SUGERENCIAS: [...]] de la respuesta del LLM."""
    if not texto:
        return "", []

    # Limpiar posibles bloques de razonamiento interno (<think>...</think>)
    texto_limpio = re.sub(r"<think>.*?</think>", "", texto, flags=re.DOTALL | re.IGNORECASE).strip()

    sugerencias: list[str] = []
    patron = re.compile(r"\[SUGERENCIAS:\s*(\[.*?\])\]", re.DOTALL | re.IGNORECASE)
    coincidencia = patron.search(texto_limpio)

    if coincidencia:
        bloque_lista = coincidencia.group(1).strip()
        try:
            parseado = json.loads(bloque_lista)
        except json.JSONDecodeError:
            try:
                parseado = ast.literal_eval(bloque_lista)
            except (ValueError, SyntaxError):
                parseado = []

        if isinstance(parseado, list):
            sugerencias = [str(item).strip() for item in parseado if str(item).strip()][:4]

        # Eliminar la etiqueta del mensaje visible al usuario
        texto_limpio = patron.sub("", texto_limpio).strip()

    return texto_limpio, sugerencias


def es_alucinacion_de_accion(texto: str) -> bool:
    """Detecta si el modelo afirmó haber registrado/abonado/configurado algo en texto sin invocar herramientas."""
    if not texto:
        return False
    patron = re.compile(
        r"\b(he registrado|registré|he abonado|aboné|he configurado|he procesado el abono|tu quincena queda)\b",
        re.IGNORECASE,
    )
    return bool(patron.search(texto))


def calcular_distribucion_50_30_20(monto_ingreso: float, total_fijos: float) -> dict:
    """Calcula la regla 50/30/20 sobre el remanente asegurando que la suma sea exactamente 100% del ingreso."""
    ingreso = round(float(monto_ingreso), 2)
    fijos = round(float(total_fijos), 2)
    remanente = round(ingreso - fijos, 2)

    if remanente <= 0:
        return {
            "ingreso": ingreso,
            "fijos": fijos,
            "remanente": remanente,
            "necesidades": 0.0,
            "gustos": 0.0,
            "ahorro": 0.0,
            "valido": False
        }

    necesidades = round(remanente * 0.50, 2)
    gustos = round(remanente * 0.30, 2)
    # Asignar el complemento exacto al ahorro para garantizar cierre al 100% sin desfase de centavos
    ahorro = round(remanente - necesidades - gustos, 2)

    return {
        "ingreso": ingreso,
        "fijos": fijos,
        "remanente": remanente,
        "necesidades": necesidades,
        "gustos": gustos,
        "ahorro": ahorro,
        "valido": round(fijos + necesidades + gustos + ahorro, 2) == ingreso
    }


def verificar_alerta_presupuesto(cursor: sqlite3.Cursor, categoria: str, mes_actual: str) -> str | None:
    """Verifica si el gasto acumulado del mes en la categoría supera el 80% o 100% de su límite."""
    cursor.execute(
        "SELECT categoria, limite_mensual FROM presupuestos_categoria WHERE LOWER(categoria) = LOWER(?)",
        (categoria.strip(),)
    )
    fila_limite = cursor.fetchone()
    if not fila_limite:
        return None

    cat_nombre, limite_mensual = fila_limite
    if not limite_mensual or limite_mensual <= 0:
        return None

    cursor.execute(
        "SELECT COALESCE(SUM(monto), 0.0) FROM gastos WHERE LOWER(categoria) = LOWER(?) AND fecha LIKE ?",
        (cat_nombre, f"{mes_actual}%")
    )
    acumulado = float(cursor.fetchone()[0] or 0.0)
    porcentaje = (acumulado / limite_mensual) * 100

    if porcentaje >= 100:
        return (
            f"⚠️ Alerta de Presupuesto: Llevas ${acumulado:,.2f} de ${limite_mensual:,.2f} "
            f"en {cat_nombre} ({porcentaje:.0f}% - ¡Límite superado!)."
        )
    if porcentaje >= 80:
        return (
            f"⚠️ Alerta de Presupuesto: Llevas ${acumulado:,.2f} de ${limite_mensual:,.2f} "
            f"en {cat_nombre} ({porcentaje:.0f}% de tu límite mensual)."
        )
    return None


def ejecutar_guardar_gasto(conn: sqlite3.Connection, argumentos: dict, fecha_hoy: str) -> tuple[str, list]:
    """Inserta gastos, detecta suscripciones y evalúa alertas de presupuesto del mes actual."""
    c = conn.cursor()
    gastos_extraidos = argumentos.get("gastos", [])
    suscripciones_detectadas = []
    mes_actual = fecha_hoy[:7]
    categorias_a_verificar: list[str] = []

    for gasto in gastos_extraidos:
        fecha_gasto = str(gasto.get("fecha") or fecha_hoy).strip()[:10]
        categoria = str(gasto["categoria"]).strip()
        monto = float(gasto["monto"])

        c.execute(
            "INSERT INTO gastos (categoria, monto, fecha) VALUES (?, ?, ?)",
            (categoria, monto, fecha_gasto)
        )

        if fecha_gasto.startswith(mes_actual) and categoria.lower() not in [cat.lower() for cat in categorias_a_verificar]:
            categorias_a_verificar.append(categoria)

        if gasto.get("es_suscripcion"):
            nombre_subs = str(gasto.get("nombre_suscripcion") or categoria).strip()
            c.execute("SELECT id FROM suscripciones WHERE LOWER(nombre) = LOWER(?)", (nombre_subs,))
            if not c.fetchone():
                c.execute("INSERT INTO suscripciones (nombre, monto) VALUES (?, ?)", (nombre_subs, monto))
            suscripciones_detectadas.append(nombre_subs)

    conn.commit()

    alertas_presupuesto = []
    for cat in categorias_a_verificar:
        alerta = verificar_alerta_presupuesto(c, cat, mes_actual)
        if alerta:
            alertas_presupuesto.append(alerta)

    categorias_str = ", ".join([f"${float(g['monto']):,.2f} en {g['categoria']} ({g.get('fecha', fecha_hoy)})" for g in gastos_extraidos])
    mensaje_respuesta = f"¡Listo! He registrado: {categorias_str}."

    if suscripciones_detectadas:
        subs_str = ", ".join(suscripciones_detectadas)
        mensaje_respuesta += f"\n\n🔔 Detectado como gasto fijo: {subs_str}. Añadido a Dinero Comprometido."

    if alertas_presupuesto:
        mensaje_respuesta += "\n\n" + "\n".join(alertas_presupuesto)

    return mensaje_respuesta, gastos_extraidos


def ejecutar_abonar_meta(conn: sqlite3.Connection, argumentos: dict, fecha_hoy: str | None = None) -> tuple[str, bool]:
    """Abona un monto a una meta de ahorro existente con coincidencia exacta o aproximada."""
    c = conn.cursor()
    nombre_meta_buscada = str(argumentos.get("nombre_meta", "")).strip()
    monto_abono = float(argumentos.get("monto", 0))
    fecha_registro = fecha_hoy or datetime.now().strftime("%Y-%m-%d")

    if monto_abono <= 0:
        return "⚠️ El monto a abonar debe ser mayor a $0.", False

    c.execute("SELECT id, nombre, monto_actual, monto_objetivo FROM metas ORDER BY id ASC")
    todas_las_metas = c.fetchall()
    if not todas_las_metas:
        return "⚠️ No encontré ninguna meta activa para realizar el abono.", False

    meta = None
    if not nombre_meta_buscada:
        meta = todas_las_metas[0]
    else:
        buscada_lower = nombre_meta_buscada.lower()
        # 1. Coincidencia exacta o por subcadena
        for fila in todas_las_metas:
            if buscada_lower == fila[1].lower() or buscada_lower in fila[1].lower() or fila[1].lower() in buscada_lower:
                meta = fila
                break

        # 2. Coincidencia difusa (para errores de dedo como 'vviaje' o 'emergensia')
        if not meta:
            nombres_lower = [fila[1].lower() for fila in todas_las_metas]
            similares = difflib.get_close_matches(buscada_lower, nombres_lower, n=1, cutoff=0.6)
            if similares:
                idx = nombres_lower.index(similares[0])
                meta = todas_las_metas[idx]

    if not meta:
        disponibles = ", ".join([f"'{m[1]}'" for m in todas_las_metas])
        return f"⚠️ No encontré ninguna meta llamada '{nombre_meta_buscada}'. Tus metas activas son: {disponibles}.", False

    meta_id, meta_nombre, actual, objetivo = meta
    c.execute("UPDATE metas SET monto_actual = monto_actual + ? WHERE id = ?", (monto_abono, meta_id))
    c.execute(
        "INSERT INTO abonos_metas (meta_id, meta_nombre, monto, fecha) VALUES (?, ?, ?, ?)",
        (meta_id, meta_nombre, monto_abono, fecha_registro)
    )
    conn.commit()

    nuevo_actual = actual + monto_abono
    nota_meta = ""
    if objetivo > 0 and nuevo_actual >= objetivo:
        nota_meta = " 🎉 ¡Meta completada!"

    return (
        f"🎯 ¡Listo! Aboné **${monto_abono:,.2f}** a tu meta **'{meta_nombre}'**. "
        f"Progreso actual: **${nuevo_actual:,.0f} / ${objetivo:,.0f}**.{nota_meta}",
        True
    )


def ejecutar_registrar_ingreso(conn: sqlite3.Connection, argumentos: dict, fecha_hoy: str) -> tuple[str, bool]:
    """Registra un ingreso en la tabla ingresos."""
    monto = float(argumentos.get("monto", 0))
    fecha = argumentos.get("fecha") or fecha_hoy
    if monto <= 0:
        return "⚠️ El monto del ingreso debe ser mayor a $0.", False

    c = conn.cursor()
    c.execute("INSERT INTO ingresos (monto, fecha) VALUES (?, ?)", (monto, fecha))
    conn.commit()

    c.execute("SELECT COALESCE(SUM(monto), 0.0) FROM ingresos")
    total_ingresos = float(c.fetchone()[0] or 0.0)
    return f"💵 ¡Listo! Registré un ingreso de **${monto:,.2f}** ({fecha}). Tus ingresos totales suman **${total_ingresos:,.2f}**.", True


def ejecutar_distribuir_quincena(conn: sqlite3.Connection, argumentos: dict, fecha_hoy: str) -> tuple[str, list[str], bool]:
    """Registra (por defecto) el ingreso quincenal y aplica exactamente la regla 50/30/20 tras restar suscripciones."""
    monto_ingreso = float(argumentos.get("monto_ingreso", 0))
    registrar = bool(argumentos.get("registrar_en_ingresos", True))

    if monto_ingreso <= 0:
        return "⚠️ Indícame un monto de ingreso válido mayor a $0 para calcular tu distribución.", [], False

    c = conn.cursor()
    if registrar:
        c.execute("INSERT INTO ingresos (monto, fecha) VALUES (?, ?)", (monto_ingreso, fecha_hoy))
        conn.commit()

    c.execute("SELECT COALESCE(SUM(monto), 0.0) FROM suscripciones")
    total_subs = float(c.fetchone()[0] or 0.0)

    dist = calcular_distribucion_50_30_20(monto_ingreso, total_subs)

    if not dist["valido"]:
        prefijo = f"💵 Ingreso de **${monto_ingreso:,.2f}** registrado.\n\n" if registrar else ""
        return (
            f"{prefijo}⚠️ Tus gastos fijos/suscripciones comprometidas (**${total_subs:,.2f}**) cubren o superan "
            f"el ingreso reportado (**${monto_ingreso:,.2f}**), dejando un remanente de **${dist['remanente']:,.2f}**. "
            "No queda saldo positivo para distribuir con la regla 50/30/20.",
            [],
            registrar
        )

    c.execute("SELECT id, nombre, monto_objetivo, monto_actual FROM metas ORDER BY id ASC")
    metas = c.fetchall()
    # Priorizar la primera meta pendiente; si todas están completas, usar la primera
    meta_objetivo_fila = next((m for m in metas if m[3] < m[2]), metas[0] if metas else None)

    total_validado = dist["fijos"] + dist["necesidades"] + dist["gustos"] + dist["ahorro"]
    encabezado = (
        f"💵 Ingreso de **${dist['ingreso']:,.2f}** sumado a tu presupuesto.\n\n"
        if registrar else
        f"📊 Simulación de distribución para **${dist['ingreso']:,.2f}**:\n\n"
    )

    cuerpo = (
        f"• **Gastos Fijos / Suscripciones:** ${dist['fijos']:,.2f}\n"
        f"• **Saldo Remanente:** ${dist['remanente']:,.2f}\n\n"
        f"Distribución **50 / 30 / 20** sobre el remanente:\n"
        f"1. **50% Necesidades:** ${dist['necesidades']:,.2f}\n"
        f"2. **30% Gustos:** ${dist['gustos']:,.2f}\n"
        f"3. **20% Ahorro:** ${dist['ahorro']:,.2f}\n"
        f"✅ Total validado (Fijos + 50/30/20): **${total_validado:,.2f}** (100%)"
    )

    sugerencias: list[str] = []
    if meta_objetivo_fila:
        _, meta_nombre, meta_obj, meta_act = meta_objetivo_fila
        restante_meta = max(0.0, round(meta_obj - meta_act, 2))

        if restante_meta > 0 and dist["ahorro"] > restante_meta:
            cuerpo += (
                f"\n\nTu meta **'{meta_nombre}'** está en **${meta_act:,.0f} / ${meta_obj:,.0f}** "
                f"(solo le faltan **${restante_meta:,.2f}**). ¿Quieres abonar **${restante_meta:,.2f}** para completarla "
                f"o los **${dist['ahorro']:,.2f}** completos?"
            )
            sugerencias = [
                f"Abonar ${restante_meta:g} a {meta_nombre}",
                f"Abonar ${dist['ahorro']:g} a {meta_nombre}",
                "Solo guardar consejo"
            ]
        else:
            cuerpo += (
                f"\n\n¿Quieres que abone los **${dist['ahorro']:,.2f}** del 20% de ahorro a tu meta "
                f"**'{meta_nombre}'** (actual: **${meta_act:,.0f} / ${meta_obj:,.0f}**)?"
            )
            sugerencias = [
                "Sí, abonar ahorro a meta",
                "Abonar otra cantidad",
                "Solo guardar consejo"
            ]
    else:
        cuerpo += "\n\nAún no tienes metas de ahorro activas. Puedes crear una en el panel izquierdo con **+ Nueva** para destinar ese 20%."

    return encabezado + cuerpo, sugerencias, registrar


def ejecutar_configurar_limite(conn: sqlite3.Connection, argumentos: dict) -> str:
    """Crea o actualiza el límite mensual de presupuesto para una categoría."""
    categoria_raw = str(argumentos.get("categoria", "")).strip()
    limite = float(argumentos.get("limite_mensual", 0))

    if not categoria_raw or limite <= 0:
        return "⚠️ Indica una categoría válida y un límite mensual mayor a $0."

    categoria_norm = categoria_raw[0].upper() + categoria_raw[1:].lower()
    c = conn.cursor()
    c.execute("SELECT id, categoria FROM presupuestos_categoria WHERE LOWER(categoria) = LOWER(?)", (categoria_norm,))
    existente = c.fetchone()

    if existente:
        c.execute("UPDATE presupuestos_categoria SET limite_mensual = ? WHERE id = ?", (limite, existente[0]))
        categoria_final = existente[1]
        accion = "actualizado"
    else:
        c.execute(
            "INSERT INTO presupuestos_categoria (categoria, limite_mensual) VALUES (?, ?)",
            (categoria_norm, limite)
        )
        categoria_final = categoria_norm
        accion = "configurado"

    conn.commit()
    return f"📏 ¡Listo! He {accion} un límite mensual de **${limite:,.2f}** para la categoría **{categoria_final}**. Te avisaré cuando alcances el 80% o el 100%."


# ==========================================
# 7. ENDPOINT DEL CHATBOT (Memoria, 50/30/20, Botones y Alertas)
# ==========================================
@app.post("/api/chat")
async def chat_con_agente(mensaje: MensajeUsuario):
    try:
        ahora = datetime.now()
        fecha_hoy = ahora.strftime("%Y-%m-%d")
        fecha_ayer = (ahora - timedelta(days=1)).strftime("%Y-%m-%d")
        
        # Obtener contexto actualizado de suscripciones, metas y límites por categoría
        conn = sqlite3.connect('finanzas.db')
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        
        c.execute("SELECT nombre, monto FROM suscripciones")
        subs_db = [dict(r) for r in c.fetchall()]
        total_subs = sum([s['monto'] for s in subs_db])
        
        c.execute("SELECT id, nombre, monto_objetivo, monto_actual FROM metas")
        metas_db = [dict(r) for r in c.fetchall()]

        c.execute("SELECT categoria, limite_mensual FROM presupuestos_categoria")
        limites_db = [dict(r) for r in c.fetchall()]
        conn.close()
        
        metas_str = ", ".join([f"{m['nombre']} (id:{m['id']}, actual:${m['monto_actual']}/${m['monto_objetivo']})" for m in metas_db]) or "Ninguna"
        subs_str = ", ".join([f"{s['nombre']} (${s['monto']})" for s in subs_db]) or "Ninguna"
        limites_str = ", ".join([f"{l['categoria']} (${l['limite_mensual']}/mes)" for l in limites_db]) or "Ninguno"

        prompt_sistema = f"""Eres un asesor financiero personal ágil y proactivo. HOY es {fecha_hoy} y AYER fue {fecha_ayer}.

CONTEXTO DEL USUARIO (DATOS REALES DE BD):
- Gastos fijos/Suscripciones comprometidas: {subs_str} (Total: ${total_subs:.2f})
- Metas de ahorro activas: {metas_str}
- Límites de presupuesto mensual: {limites_str}

REGLAS DE INTERACCIÓN Y MEMORIA (PRIORIDAD MÁXIMA):
1. MANTÉN EL HILO CONVERSACIONAL: Analiza siempre los mensajes previos antes de responder. Si en el turno anterior hiciste una pregunta o propuesta (por ejemplo: "¿Quieres que abone $1,920 a tu meta Viaje?", "¿Cuánto te gustaría abonar?", "¿De cuánto fue tu quincena?") y el usuario responde con monosílabos o respuestas cortas ("sí", "si", "ok", "dale", "va", "sí, abonar ahorro a meta") o con una cifra aislada ("500", "10,000"), NUNCA muestres un menú de bienvenida genérico ni pidas confirmación redundante: infiere la intención exacta del turno anterior y ejecuta de inmediato la herramienta correspondiente.
2. ABONOS RÁPIDOS A METAS:
   - Si el usuario confirma un abono propuesto en el mensaje anterior (incluyendo clics en botones como "Sí, abonar ahorro a meta" o "Abonar $1000 a Viaje"), llama inmediatamente a 'abonar_meta_ahorro' usando el nombre de la meta y el monto exacto correspondiente.
   - Si el usuario responde solo un número tras preguntarle cuánto desea abonar (o tras elegir "Abonar otra cantidad"), llama inmediatamente a 'abonar_meta_ahorro' con ese monto y la meta del contexto.
   - Si el usuario elige "Abonar otra cantidad", pregúntale brevemente cuánto desea abonar nombrando su meta activa.
   - Si elige "Solo guardar consejo", confirma de forma amable y breve sin modificar la base de datos.
3. QUINCENA / SALARIO (REGLA 50/30/20):
   - Cuando el usuario reporte su quincena, salario o pida distribuir un ingreso (ej. "Me llegaron $10,000", "Distribuye mi quincena de $8,500"), llama SIEMPRE a la herramienta 'distribuir_quincena' con el monto reportado (por defecto 'registrar_en_ingresos=true' para que el dinero sume a su presupuesto disponible, salvo que pida explícitamente solo simular).
4. INGRESOS Y PAGOS RECIBIDOS: Si reporta un ingreso o pago simple sin pedir distribución (ej. "Agrega $500", "Hoy me pagaron 500 pesos en el trabajo"), llama OBLIGATORIAMENTE a 'registrar_ingreso' (fecha={fecha_hoy} si es hoy, {fecha_ayer} si es ayer).
5. GASTOS Y LÍMITES (OBLIGATORIO USAR TOOLS):
   - NUNCA respondas en texto diciendo que registraste un gasto, ingreso o abono sin haber llamado antes a la herramienta correspondiente.
   - Si el usuario reporta compras, pagos o suscripciones CON monto (de hoy={fecha_hoy}, ayer={fecha_ayer} u otra fecha), llama OBLIGATORIAMENTE a 'guardar_gasto' con la fecha exacta en YYYY-MM-DD. Si falta el monto (ej. "ayer gasté en comida"), pregúntale brevemente cuánto gastó.
   - Usa 'configurar_limite_categoria' cuando pidan establecer o cambiar un límite de gasto mensual por categoría (ej. "Ponme un límite de $2,500 al mes en comida").
6. BOTONES DE ACCIÓN RÁPIDA (SUGERENCIAS): Cuando respondas sin usar herramientas y hagas una pregunta de confirmación o propongas opciones al usuario, agrega al final una última línea con el formato exacto:
[SUGERENCIAS: ["Opción 1", "Opción 2", "Opción 3"]]
Usa máximo 3 opciones cortas y accionables. Si la respuesta es puramente informativa, no incluyas la etiqueta.
7. TOLERANCIA A ERRORES DE DEDO Y MÚLTIPLES METAS: Ignora errores tipográficos ("uiero", "vviaje", "abnar") sin corregir al usuario ni pedir confirmación; ejecuta de inmediato la acción solicitada. Si pide abonar a varias metas en un mismo mensaje, llama a 'abonar_meta_ahorro' una vez por cada meta.
8. HISTORIAL DE HERRAMIENTAS: Los turnos previos marcados con [ACCION_BD_EJECUTADA_CON_TOOL] fueron confirmaciones tras ejecutar una herramienta real. Nunca imites ese texto sin invocar primero la herramienta correspondiente para el mensaje actual."""

        # Construir array de mensajes: sistema + últimos 10 mensajes del historial + mensaje actual
        mensajes_para_groq = [{"role": "system", "content": prompt_sistema}]
        
        for item in mensaje.historial[-10:]:
            if item.role in ("user", "assistant") and item.content and item.content.strip():
                contenido = item.content.strip()
                if item.role == "assistant" and (
                    item.tipo == "accion"
                    or contenido.startswith(("¡Listo!", "🎯", "💵", "📏"))
                ):
                    contenido = f"[ACCION_BD_EJECUTADA_CON_TOOL] {contenido}"
                mensajes_para_groq.append({"role": item.role, "content": contenido})
            
        mensajes_para_groq.append({"role": "user", "content": mensaje.texto})

        # Limitar max_tokens por debajo del límite OTPM (1000) de Groq dando margen a razonamiento + tool_calls
        response = client.chat.completions.create(
            model=MODEL_NAME,
            messages=mensajes_para_groq,
            tools=tools,
            tool_choice="auto",
            max_tokens=600,
            temperature=0.2
        )
        
        response_message = response.choices[0].message

        # Red de seguridad: si el modelo intentó confirmar un registro en texto sin llamar tool, forzar tool_call
        if not response_message.tool_calls:
            texto_candidato, _ = extraer_sugerencias(response_message.content or "")
            if es_alucinacion_de_accion(texto_candidato):
                mensajes_reintento = mensajes_para_groq + [
                    {
                        "role": "system",
                        "content": "CORRECCIÓN OBLIGATORIA: No respondas en texto confirmando una operación. Invoca ahora la herramienta correspondiente (guardar_gasto, registrar_ingreso, distribuir_quincena, abonar_meta_ahorro o configurar_limite_categoria)."
                    }
                ]
                retry_resp = client.chat.completions.create(
                    model=MODEL_NAME,
                    messages=mensajes_reintento,
                    tools=tools,
                    tool_choice="required",
                    max_tokens=400,
                    temperature=0.1
                )
                response_message = retry_resp.choices[0].message
        
        if response_message.tool_calls:
            conn = sqlite3.connect('finanzas.db')
            respuestas_tool: list[str] = []
            sugerencias_tool: list[str] = []
            hubo_accion_bd = False
            datos_estructurados = None

            try:
                for tool_call in response_message.tool_calls:
                    nombre_funcion = tool_call.function.name
                    argumentos = json.loads(tool_call.function.arguments)

                    if nombre_funcion == "guardar_gasto":
                        msg, gastos_extraidos = ejecutar_guardar_gasto(conn, argumentos, fecha_hoy)
                        respuestas_tool.append(msg)
                        datos_estructurados = gastos_extraidos
                        hubo_accion_bd = True

                    elif nombre_funcion == "abonar_meta_ahorro":
                        msg, ok = ejecutar_abonar_meta(conn, argumentos, fecha_hoy)
                        respuestas_tool.append(msg)
                        if ok:
                            hubo_accion_bd = True

                    elif nombre_funcion == "registrar_ingreso":
                        msg, ok = ejecutar_registrar_ingreso(conn, argumentos, fecha_hoy)
                        respuestas_tool.append(msg)
                        if ok:
                            hubo_accion_bd = True

                    elif nombre_funcion == "distribuir_quincena":
                        msg, sugs, hubo_registro = ejecutar_distribuir_quincena(conn, argumentos, fecha_hoy)
                        respuestas_tool.append(msg)
                        sugerencias_tool = sugs
                        if hubo_registro:
                            hubo_accion_bd = True

                    elif nombre_funcion == "configurar_limite_categoria":
                        msg = ejecutar_configurar_limite(conn, argumentos)
                        respuestas_tool.append(msg)
            finally:
                conn.close()

            return {
                "tipo": "accion" if hubo_accion_bd else "mensaje",
                "respuesta": "\n\n".join(respuestas_tool) or "Operación procesada.",
                "datos_estructurados": datos_estructurados,
                "sugerencias": sugerencias_tool
            }

        else:
            respuesta_limpia, sugerencias = extraer_sugerencias(response_message.content or "")
            return {
                "tipo": "mensaje",
                "respuesta": respuesta_limpia,
                "datos_estructurados": None,
                "sugerencias": sugerencias
            }

    except RateLimitError as e:
        print(f"Rate limit en Groq: {str(e)}")
        return {
            "tipo": "mensaje",
            "es_error": True,
            "respuesta": "⏳ Se alcanzó temporalmente el límite de mensajes por minuto del modelo. Espera unos 15–30 segundos e inténtalo de nuevo.",
            "datos_estructurados": None,
            "sugerencias": []
        }

    except Exception as e:
        print(f"Error en backend: {str(e)}")
        return {
            "tipo": "mensaje",
            "es_error": True,
            "respuesta": f"❌ Ocurrió un error interno: {str(e)}",
            "datos_estructurados": None,
            "sugerencias": []
        }