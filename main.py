from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response, JSONResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel
import os, json, base64, hmac, hashlib, secrets, time, re

app = FastAPI()

# ── PostgreSQL via psycopg2 ───────────────────────────────────────────────────
import psycopg2
from psycopg2.extras import RealDictCursor

def get_conn():
    url = os.environ.get("DATABASE_URL","")
    if not url:
        raise Exception("DATABASE_URL no configurada en Railway")
    if url.startswith("postgres://"):
        url = url.replace("postgres://","postgresql://",1)
    return psycopg2.connect(url, cursor_factory=RealDictCursor)

def init_db():
    try:
        conn = get_conn()
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS tecnicos (
                id SERIAL PRIMARY KEY,
                nombre TEXT NOT NULL,
                cargo TEXT NOT NULL
            )
        """)
        cur.execute("ALTER TABLE tecnicos ADD COLUMN IF NOT EXISTS activo BOOLEAN DEFAULT TRUE")
        cur.execute("""
            CREATE TABLE IF NOT EXISTS registros (
                id BIGINT PRIMARY KEY,
                equipo_id BIGINT NOT NULL,
                area_id TEXT NOT NULL,
                equipo_nombre TEXT,
                frecuencia TEXT,
                fecha TEXT,
                tecnico TEXT,
                obs TEXT,
                fotos JSONB DEFAULT '[]'
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS equipos (
                id BIGINT PRIMARY KEY,
                area_id TEXT NOT NULL,
                categoria TEXT NOT NULL,
                descripcion TEXT NOT NULL,
                codigo TEXT,
                intervenciones JSONB DEFAULT '[]'
            )
        """)
        cur.execute("ALTER TABLE equipos ADD COLUMN IF NOT EXISTS planta TEXT")
        conn.commit(); cur.close(); conn.close()
        seed_equipos_lb()
        seed_equipos_extra()
        migrar_ds_excel()
        migrar_log_excel()
        migrar_log_fechas()
        migrar_lb_fechas_pedido()
        migrar_lb_fix_despernancador()
        quitar_transformador_ptap()
        migrar_amb_excel()
        migrar_co_serv()
        migrar_amb_planta()
        migrar_separar_unidades()
        migrar_lb_excel()
        quitar_lb_9()
        migrar_codificacion()
        init_actividades()
        seed_tecnicos_actividades()
        init_hojas()
        migrar_hojas_drive()
        migrar_repuestos()
        migrar_repuestos_plan()
        init_usuarios()
    except Exception as e:
        print("DB init error:", e)

class TecnicoIn(BaseModel):
    nombre: str
    cargo: str = ""

class TecnicoUpd(BaseModel):
    nombre: str | None = None
    cargo: str | None = None
    activo: bool | None = None

@app.get("/api/tecnicos")
def get_tecnicos():
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("SELECT * FROM tecnicos ORDER BY id")
        rows = cur.fetchall(); cur.close(); conn.close()
        return [dict(r) for r in rows]
    except Exception as e:
        return []

@app.post("/api/tecnicos")
def create_tecnico(data: TecnicoIn):
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("INSERT INTO tecnicos (nombre, cargo) VALUES (%s, %s) RETURNING *",
                    (data.nombre, data.cargo))
        row = dict(cur.fetchone()); conn.commit(); cur.close(); conn.close()
        return row
    except Exception as e:
        print("ERROR crear tecnico:", str(e))
        raise HTTPException(500, detail=str(e))

@app.post("/api/tecnicos/{tec_id}/editar")
def editar_tecnico(tec_id: int, d: TecnicoUpd):
    try:
        sets, vals = [], []
        if d.nombre is not None: sets.append("nombre=%s"); vals.append(d.nombre.strip())
        if d.cargo is not None: sets.append("cargo=%s"); vals.append(d.cargo.strip())
        if d.activo is not None: sets.append("activo=%s"); vals.append(d.activo)
        if not sets: return {"ok": True}
        conn = get_conn(); cur = conn.cursor()
        cur.execute("UPDATE tecnicos SET " + ", ".join(sets) + " WHERE id=%s RETURNING *", vals + [tec_id])
        row = cur.fetchone(); conn.commit(); cur.close(); conn.close()
        return dict(row) if row else {"ok": False}
    except Exception as e:
        raise HTTPException(500, str(e))

@app.delete("/api/tecnicos/{tec_id}")
def delete_tecnico(tec_id: int):
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("DELETE FROM tecnicos WHERE id=%s", (tec_id,))
        conn.commit(); cur.close(); conn.close()
        return {"ok": True}
    except Exception as e:
        raise HTTPException(500, str(e))


class RegistroIn(BaseModel):
    id: int
    equipo_id: int
    area_id: str
    equipo_nombre: str = ""
    frecuencia: str
    fecha: str
    tecnico: str = ""
    obs: str = ""
    fotos: list = []

@app.get("/api/registros")
def get_registros():
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("SELECT * FROM registros ORDER BY id DESC")
        rows = cur.fetchall(); cur.close(); conn.close()
        return [dict(r) for r in rows]
    except Exception:
        return []

@app.post("/api/registros")
def create_registro(data: RegistroIn):
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("""INSERT INTO registros (id,equipo_id,area_id,equipo_nombre,frecuencia,fecha,tecnico,obs,fotos)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (id) DO UPDATE SET
                         equipo_id=EXCLUDED.equipo_id, area_id=EXCLUDED.area_id, equipo_nombre=EXCLUDED.equipo_nombre,
                         frecuencia=EXCLUDED.frecuencia, fecha=EXCLUDED.fecha, tecnico=EXCLUDED.tecnico,
                         obs=EXCLUDED.obs, fotos=EXCLUDED.fotos
                       RETURNING *""",
                    (data.id, data.equipo_id, data.area_id, data.equipo_nombre, data.frecuencia,
                     data.fecha, data.tecnico, data.obs, json.dumps(data.fotos)))
        row = dict(cur.fetchone()); conn.commit(); cur.close(); conn.close()
        return row
    except Exception as e:
        raise HTTPException(500, str(e))

@app.delete("/api/registros/{reg_id}")
def delete_registro(reg_id: int):
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("DELETE FROM registros WHERE id=%s", (reg_id,))
        conn.commit(); cur.close(); conn.close()
        return {"ok": True}
    except Exception as e:
        raise HTTPException(500, str(e))


LB_EQUIPOS_SEED = [{"id": 1, "categoria": "ALTO", "descripcion": "AFILADOR DE CUCHILLAS JARVIS 102901 115 V [LI-AFI-01]", "codigo": "LI-AFI-01", "intervenciones": [{"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-01-25"}]}, {"id": 2, "categoria": "ALTO", "descripcion": "BOMBA MULTIETAPAS VSE 5 16-50 BARNES [LI-BOM-05]", "codigo": "LI-BOM-05", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-02-24"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2026-02-26"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2024-06-05"}]}, {"id": 3, "categoria": "ALTO", "descripcion": "BOMBA SANGRE NEUMATICA 002 HUSKY [LI-BOM-04]", "codigo": "LI-BOM-04", "intervenciones": [{"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-03-12"}]}, {"id": 4, "categoria": "ALTO", "descripcion": "CAJON DE NOQUEO MIXTO BOX GS INGENIERIA [LI-NOQ-01]", "codigo": "LI-NOQ-01", "intervenciones": []}, {"id": 5, "categoria": "ALTO", "descripcion": "CALDERA 1 TERMO VAPOR 005-12 / 150 BHP [LI-CAL-01]", "codigo": "LI-CAL-01", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2026-04-02"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-06-09"}]}, {"id": 6, "categoria": "ALTO", "descripcion": "COMPRESOR KAESER 1 AS20 125 PSI [LI-COM-01]", "codigo": "LI-COM-01", "intervenciones": [{"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-04-15"}]}, {"id": 7, "categoria": "ALTO", "descripcion": "COMPRESOR KAESER 2 AS20 125 PSI [LI-COM-02]", "codigo": "LI-COM-02", "intervenciones": [{"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-04-15"}]}, {"id": 8, "categoria": "ALTO", "descripcion": "COMPRESOR Y SECADOR KAESER SMT10 T [LI-COM-04]", "codigo": "LI-COM-04", "intervenciones": [{"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-02-25"}]}, {"id": 9, "categoria": "ALTO", "descripcion": "CORTA PATAS 1 JARVIS 102879 [LI-COP-01]", "codigo": "LI-COP-01", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-10-03"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-10-03"}]}, {"id": 10, "categoria": "ALTO", "descripcion": "CORTA PATAS 2 JARVIS 102877 [LI-COP-02]", "codigo": "LI-COP-02", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-10-04"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2024-10-04"}]}, {"id": 11, "categoria": "ALTO", "descripcion": "CUCHILLO NEUMATICO 10 JARVIS 161984 [LI-CUN-10]", "codigo": "LI-CUN-10", "intervenciones": [{"frecuencia": "MENSUAL", "dias_ciclo": 30, "ultima_fecha": "2026-05-13"}, {"frecuencia": "BIMENSUAL", "dias_ciclo": 60, "ultima_fecha": "2026-03-07"}]}, {"id": 12, "categoria": "ALTO", "descripcion": "CUCHILLO NEUMATICO 9 JARVIS 161947 [LI-CUN-09]", "codigo": "LI-CUN-09", "intervenciones": [{"frecuencia": "MENSUAL", "dias_ciclo": 30, "ultima_fecha": "2026-05-13"}, {"frecuencia": "BIMENSUAL", "dias_ciclo": 60, "ultima_fecha": "2026-03-16"}]}, {"id": 13, "categoria": "ALTO", "descripcion": "DESCENSOR DE CABEZAS [LI-DEC-01]", "codigo": "LI-DEC-01", "intervenciones": [{"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-02-03"}]}, {"id": 14, "categoria": "ALTO", "descripcion": "DESCENSOR DE GRILLETES 1 [LI-DEC-02]", "codigo": "LI-DEC-02", "intervenciones": [{"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-04-02"}]}, {"id": 15, "categoria": "ALTO", "descripcion": "DESCORNADORA JARVIS [LI-DES-01]", "codigo": "LI-DES-01", "intervenciones": [{"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-11-18"}]}, {"id": 16, "categoria": "ALTO", "descripcion": "DESOLLADORA [LI-MDE-01]", "codigo": "LI-MDE-01", "intervenciones": [{"frecuencia": "MENSUAL", "dias_ciclo": 30, "ultima_fecha": "2026-05-22"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2026-01-24"}, {"frecuencia": "BIANUAL", "dias_ciclo": 730, "ultima_fecha": "2026-04-04"}, {"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2025-08-25"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-11-19"}]}, {"id": 17, "categoria": "ALTO", "descripcion": "DESPERNANCADOR [B2SCA-DES-01]", "codigo": "B2SCA-DES-01", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-01-01"}]}, {"id": 18, "categoria": "ALTO", "descripcion": "DESPEZUNADORA ELECTRICA ASERAGRO [DS-DES-03]", "codigo": "DS-DES-03", "intervenciones": [{"frecuencia": "BIMENSUAL", "dias_ciclo": 60, "ultima_fecha": "2025-04-01"}, {"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2025-04-01"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-04-01"}, {"frecuencia": "BIANUAL", "dias_ciclo": 730, "ultima_fecha": "2025-04-01"}]}, {"id": 19, "categoria": "ALTO", "descripcion": "DIFERENCIAL ELECTRICA DE CONTINGENCIA 2 TON [LI-DIF-03]", "codigo": "LI-DIF-03", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-02-01"}]}, {"id": 20, "categoria": "ALTO", "descripcion": "ELEVADOR DE POLEAS PLATAFORMA 01 [LI-ELP-01]", "codigo": "LI-ELP-01", "intervenciones": [{"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2013-01-01"}, {"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-04-22"}]}, {"id": 21, "categoria": "ALTO", "descripcion": "ELEVADOR DE POLEAS PLATAFORMA 02 [LI-ELP-02]", "codigo": "LI-ELP-02", "intervenciones": [{"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2013-01-01"}, {"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-04-23"}]}, {"id": 22, "categoria": "ALTO", "descripcion": "FRENOS AUTOMATICOS DE RIEL [FA-LBE-01]", "codigo": "FA-LBE-01", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2025-12-23"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-09-24"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-05-09"}]}, {"id": 23, "categoria": "ALTO", "descripcion": "INTERCAMBIADOR DE CALOR 02 ALFA LAVAL [LI-INT-02]", "codigo": "LI-INT-02", "intervenciones": [{"frecuencia": "BIANUAL", "dias_ciclo": 730, "ultima_fecha": "2026-05-17"}]}, {"id": 24, "categoria": "ALTO", "descripcion": "IZADO DE BOVINOS MOTOREDUCTOR SEW 9.2 KW [LI-IZA-01]", "codigo": "LI-IZA-01", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-04-22"}, {"frecuencia": "BIANUAL", "dias_ciclo": 730, "ultima_fecha": "2013-01-01"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-04-02"}]}, {"id": 25, "categoria": "ALTO", "descripcion": "IZADO EMERGENCIA [EM-IZA-01]", "codigo": "EM-IZA-01", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-24"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-03-24"}]}, {"id": 26, "categoria": "ALTO", "descripcion": "MAQUINA CORTA CABEZAS [LI-CAB-01]", "codigo": "LI-CAB-01", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2025-06-10"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2026-03-18"}]}, {"id": 27, "categoria": "ALTO", "descripcion": "MAQUINA LAVA LIBROS 02 CUAJOS ASERAGRO [VB-MLV-05]", "codigo": "VB-MLV-05", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-04-17"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-04-03"}]}, {"id": 28, "categoria": "ALTO", "descripcion": "MAQUINA LAVA LIBROS 01 FRINOX [VB-MLV-02]", "codigo": "VB-MLV-02", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-04-17"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-04-03"}]}, {"id": 29, "categoria": "ALTO", "descripcion": "MAQUINA LAVA OREJAS GUALDRON [VB-MLV-03]", "codigo": "VB-MLV-03", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2025-06-06"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-04-06"}]}, {"id": 30, "categoria": "ALTO", "descripcion": "MAQUINA LAVAPANZAS 01 FRINOX [VB-MLV-01]", "codigo": "VB-MLV-01", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-04-17"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-04-03"}]}, {"id": 31, "categoria": "ALTO", "descripcion": "MAQUINA LAVAPANZAS 02 FRIGOTEC [VB-MLV-04]", "codigo": "VB-MLV-04", "intervenciones": []}, {"id": 32, "categoria": "ALTO", "descripcion": "MULTIPLICADOR BOOSTER REGULADOR SMC 230PSI [LI-MUL-02]", "codigo": "LI-MUL-02", "intervenciones": [{"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2024-07-04"}]}, {"id": 33, "categoria": "ALTO", "descripcion": "PELADORA DE PATAS 1 FROGOTEC [PA-PEL-01]", "codigo": "PA-PEL-01", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-04-17"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-04-03"}]}, {"id": 34, "categoria": "ALTO", "descripcion": "PELADORA DE PATAS 3 FRIGOTEC [PA-PEL-03]", "codigo": "PA-PEL-03", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2026-04-02"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-04-02"}]}, {"id": 35, "categoria": "ALTO", "descripcion": "PISTOLA ATURDIDORA 01 ACCLES Y SHELVOKE [LI-PIA-01]", "codigo": "LI-PIA-01", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-06-01"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2026-06-01"}]}, {"id": 36, "categoria": "ALTO", "descripcion": "PISTOLA ATURDIDORA CORRALES ACCLES Y SHELVOKE [CO-PIA-02]", "codigo": "CO-PIA-02", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-26"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2026-03-26"}]}, {"id": 37, "categoria": "ALTO", "descripcion": "PISTOLA DE NOQUEO 002 JARVIS USSS-1 [LI-PIS-04]", "codigo": "LI-PIS-04", "intervenciones": [{"frecuencia": "MENSUAL", "dias_ciclo": 30, "ultima_fecha": "2026-05-17"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-08-22"}]}, {"id": 38, "categoria": "ALTO", "descripcion": "PLANTA ELECTRICA DE EMERGENCIA 1 DAEWOO 750KVA [SU-PDE-01]", "codigo": "SU-PDE-01", "intervenciones": []}, {"id": 39, "categoria": "ALTO", "descripcion": "PLATAFORMA EMERGENCIA 01 SIERRA CANAL [EM-PLA-01]", "codigo": "EM-PLA-01", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-01-10"}, {"frecuencia": "BIANUAL", "dias_ciclo": 730, "ultima_fecha": "2025-03-10"}]}, {"id": 40, "categoria": "ALTO", "descripcion": "PLATAFORMA EMERGENCIA 02 SIERRA PECHO [EM-PLA-02]", "codigo": "EM-PLA-02", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-20"}, {"frecuencia": "BIANUAL", "dias_ciclo": 730, "ultima_fecha": "2026-03-20"}]}, {"id": 41, "categoria": "ALTO", "descripcion": "PLATAFORMA NO.04 CUCHILLOS NEUMATICOS [LI-PLA-04]", "codigo": "LI-PLA-04", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-01"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-02-02"}, {"frecuencia": "BIANUAL", "dias_ciclo": 730, "ultima_fecha": "2013-01-01"}]}, {"id": 42, "categoria": "ALTO", "descripcion": "PLATAFORMA NO.05 LA VUELTA [LI-PLA-05]", "codigo": "LI-PLA-05", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-01"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-02-02"}, {"frecuencia": "BIANUAL", "dias_ciclo": 730, "ultima_fecha": "2013-01-01"}]}, {"id": 43, "categoria": "ALTO", "descripcion": "PLATAFORMA NO.06 ANUDADO O MARCACION DE CANALES [LI-PLA-06]", "codigo": "LI-PLA-06", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-01"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-02-02"}, {"frecuencia": "BIANUAL", "dias_ciclo": 730, "ultima_fecha": "2013-01-01"}]}, {"id": 44, "categoria": "ALTO", "descripcion": "PLATAFORMA NO.08-01 DESOLLADORA [LI-PLA-08]", "codigo": "LI-PLA-08", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-01"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-02-02"}, {"frecuencia": "BIANUAL", "dias_ciclo": 730, "ultima_fecha": "2013-01-01"}]}, {"id": 45, "categoria": "ALTO", "descripcion": "PLATAFORMA NO.08-02 DESOLLADORA [LI-PLA-08B]", "codigo": "LI-PLA-08B", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-01"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-02-02"}, {"frecuencia": "BIANUAL", "dias_ciclo": 730, "ultima_fecha": "2013-01-01"}]}, {"id": 46, "categoria": "ALTO", "descripcion": "PLATAFORMA NO.09 SIERRA PECHO [LI-PLA-09]", "codigo": "LI-PLA-09", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-01"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-02-02"}, {"frecuencia": "BIANUAL", "dias_ciclo": 730, "ultima_fecha": "2013-01-01"}]}, {"id": 47, "categoria": "ALTO", "descripcion": "PLATAFORMA NO.10 VISCERAS BLANCAS [LI-PLA-10]", "codigo": "LI-PLA-10", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-01"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-02-02"}, {"frecuencia": "BIANUAL", "dias_ciclo": 730, "ultima_fecha": "2013-01-01"}]}, {"id": 48, "categoria": "ALTO", "descripcion": "PLATAFORMA NO.11 INSPECCION DE CALCULO [LI-PLA-11]", "codigo": "LI-PLA-11", "intervenciones": []}, {"id": 49, "categoria": "ALTO", "descripcion": "PLATAFORMA NO.12 VISCERAS ROJAS [LI-PLA-12]", "codigo": "LI-PLA-12", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-01"}, {"frecuencia": "BIANUAL", "dias_ciclo": 730, "ultima_fecha": "2013-01-01"}]}, {"id": 50, "categoria": "ALTO", "descripcion": "PLATAFORMA NO.13 SIERRA CANAL [LI-PLA-13]", "codigo": "LI-PLA-13", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-01"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-02-02"}, {"frecuencia": "BIANUAL", "dias_ciclo": 730, "ultima_fecha": "2013-01-01"}]}, {"id": 51, "categoria": "ALTO", "descripcion": "POLIPASTO LAVADO DE POLEAS KAIXUN [LI-PLP-02]", "codigo": "LI-PLP-02", "intervenciones": [{"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-10-10"}]}, {"id": 52, "categoria": "ALTO", "descripcion": "POLIPASTO PATAS BISONTE 500/1000KG [PA-PLP-04]", "codigo": "PA-PLP-04", "intervenciones": [{"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-05-28"}]}, {"id": 53, "categoria": "ALTO", "descripcion": "POLIPASTO RECIBO EMERGENCIA BISONTE [EM-PLP-02]", "codigo": "EM-PLP-02", "intervenciones": []}, {"id": 54, "categoria": "ALTO", "descripcion": "SECADORA DE AIRE COMPRIMIDO KAESER [LI-SAC-01]", "codigo": "LI-SAC-01", "intervenciones": [{"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-04-15"}]}, {"id": 55, "categoria": "ALTO", "descripcion": "SECADORA INDUSTRIAL BYC TECHNOLOGIES [LI-SEC-01]", "codigo": "LI-SEC-01", "intervenciones": [{"frecuencia": "BIMENSUAL", "dias_ciclo": 60, "ultima_fecha": "2026-04-01"}, {"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-04-01"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-04-29"}]}, {"id": 56, "categoria": "ALTO", "descripcion": "SECADORA INDUSTRIAL DANUBE [LI-SEC-02]", "codigo": "LI-SEC-02", "intervenciones": [{"frecuencia": "BIMENSUAL", "dias_ciclo": 60, "ultima_fecha": "2025-01-01"}, {"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2025-01-01"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-01-01"}]}, {"id": 57, "categoria": "ALTO", "descripcion": "SIERRA DE CANALES 001 JARVIS 121203 [LI-SIE-04]", "codigo": "LI-SIE-04", "intervenciones": [{"frecuencia": "MENSUAL", "dias_ciclo": 30, "ultima_fecha": "2026-05-20"}, {"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-05-20"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2026-03-11"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-05-20"}]}, {"id": 58, "categoria": "ALTO", "descripcion": "SIERRA PECHO 001 JARVIS 102712 [LI-SIE-03]", "codigo": "LI-SIE-03", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2025-12-12"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-12-12"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-12-12"}]}, {"id": 59, "categoria": "ALTO", "descripcion": "SIERRA PECHO 4 KENTMASTER 11041 [EM-SIE-01]", "codigo": "EM-SIE-01", "intervenciones": [{"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-12-01"}]}, {"id": 60, "categoria": "ALTO", "descripcion": "TANQUE CANON CONTENIDO RUMINAL 1 [VB-TAN-01]", "codigo": "VB-TAN-01", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2024-01-01"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2024-01-01"}]}, {"id": 61, "categoria": "ALTO", "descripcion": "TANQUE CANON CONTENIDO RUMINAL 2 [VB-TAN-02]", "codigo": "VB-TAN-02", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2024-01-01"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2024-01-01"}]}, {"id": 62, "categoria": "ALTO", "descripcion": "TANQUE CANON PIELES [LI-TPI-01]", "codigo": "LI-TPI-01", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-04-26"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-04-26"}]}, {"id": 63, "categoria": "ALTO", "descripcion": "TRANSFERENCIA MECANICA 1 MOTOREDUCTOR SEW-EURODRIVE [LI-TRA-01]", "codigo": "LI-TRA-01", "intervenciones": [{"frecuencia": "MENSUAL", "dias_ciclo": 30, "ultima_fecha": "2026-05-22"}, {"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-02-24"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2013-01-01"}]}, {"id": 64, "categoria": "ALTO", "descripcion": "TRANSFERENCIA MECANICA 2 MOTOREDUCTOR SEW-EURODRIVE [LI-TRA-02]", "codigo": "LI-TRA-02", "intervenciones": [{"frecuencia": "MENSUAL", "dias_ciclo": 30, "ultima_fecha": "2026-05-22"}, {"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-02-24"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2013-01-01"}]}, {"id": 65, "categoria": "ALTO", "descripcion": "UNIDAD POTENCIA 1 HIDRAULICA DESOLLADO [LI-UPO-01]", "codigo": "LI-UPO-01", "intervenciones": [{"frecuencia": "CUATRIMESTRAL", "dias_ciclo": 120, "ultima_fecha": "2026-04-08"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2026-04-08"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-04-08"}]}, {"id": 66, "categoria": "ALTO", "descripcion": "UNIDAD POTENCIA 2 HIDRAULICA TIJERAS CORTAPATAS [LI-UPO-02]", "codigo": "LI-UPO-02", "intervenciones": [{"frecuencia": "CUATRIMESTRAL", "dias_ciclo": 120, "ultima_fecha": "2025-12-22"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-12-10"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-12-23"}]}, {"id": 67, "categoria": "ALTO", "descripcion": "UNIDAD POTENCIA 3 HIDRAULICA DESCORNADORA [LI-UPO-03]", "codigo": "LI-UPO-03", "intervenciones": [{"frecuencia": "CUATRIMESTRAL", "dias_ciclo": 120, "ultima_fecha": "2026-02-17"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2026-02-17"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-02-17"}]}, {"id": 68, "categoria": "ALTO", "descripcion": "UNIDAD POTENCIA 5 HIDRAULICA MAQUINA CORTA CABEZAS [LI-UPO-05]", "codigo": "LI-UPO-05", "intervenciones": [{"frecuencia": "CUATRIMESTRAL", "dias_ciclo": 120, "ultima_fecha": "2025-11-23"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-11-26"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-11-23"}]}, {"id": 69, "categoria": "MEDIO", "descripcion": "DESCORNADORA KENTMASTER 24243 [LI-DES-02]", "codigo": "LI-DES-02", "intervenciones": []}, {"id": 70, "categoria": "MEDIO", "descripcion": "ESMERIL DE AFILADO DEWALT 2 HP [LI-ESA-01]", "codigo": "LI-ESA-01", "intervenciones": []}, {"id": 71, "categoria": "MEDIO", "descripcion": "EXTRACTOR DE AIRE 1 AIRMAX 1.5 HP [LI-EXT-01]", "codigo": "LI-EXT-01", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-06-27"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-02-22"}, {"frecuencia": "BIANUAL", "dias_ciclo": 730, "ultima_fecha": "2023-04-27"}]}, {"id": 72, "categoria": "MEDIO", "descripcion": "EXTRACTOR DE AIRE 10 DE PATAS AIRMAX [PA-EXT-10]", "codigo": "PA-EXT-10", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-06-28"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-02-23"}]}, {"id": 73, "categoria": "MEDIO", "descripcion": "EXTRACTOR DE AIRE 11 DE CABEZAS AIRMAX [CA-EXT-11]", "codigo": "CA-EXT-11", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-06-29"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-02-24"}]}, {"id": 74, "categoria": "MEDIO", "descripcion": "EXTRACTOR DE AIRE 12 VISERAS B. AIRMAX [VB-EXT-12]", "codigo": "VB-EXT-12", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-06-30"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-02-25"}]}, {"id": 75, "categoria": "MEDIO", "descripcion": "EXTRACTOR DE AIRE 13 VISERAS R. AIRMAX [VR-EXT-13]", "codigo": "VR-EXT-13", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-07-01"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-02-26"}]}, {"id": 76, "categoria": "MEDIO", "descripcion": "EXTRACTOR DE AIRE 14 PASILLO AIRMAX [VR-INY-14]", "codigo": "VR-INY-14", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-07-02"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-02-27"}]}, {"id": 77, "categoria": "MEDIO", "descripcion": "EXTRACTOR DE AIRE 15 VISCERAS BL. AIRMAX [VB-EXT-15]", "codigo": "VB-EXT-15", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-07-03"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-02-28"}]}, {"id": 78, "categoria": "MEDIO", "descripcion": "EXTRACTOR DE AIRE 2 AIRMAX 1.5 HP [LI-EXT-02]", "codigo": "LI-EXT-02", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-07-04"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-01"}]}, {"id": 79, "categoria": "MEDIO", "descripcion": "EXTRACTOR DE AIRE 3 AIRMAX 1.5 HP [LI-EXT-03]", "codigo": "LI-EXT-03", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-07-05"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-02"}]}, {"id": 80, "categoria": "MEDIO", "descripcion": "EXTRACTOR DE AIRE 4 AIRMAX 1.5 [LI-EXT-04]", "codigo": "LI-EXT-04", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-07-06"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-03"}]}, {"id": 81, "categoria": "MEDIO", "descripcion": "EXTRACTOR DE AIRE 5 LATERAL AIRMAX 1.5 [LI-EXT-05]", "codigo": "LI-EXT-05", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-07-07"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-04"}]}, {"id": 82, "categoria": "MEDIO", "descripcion": "EXTRACTOR DE AIRE 6 LATERAL AIRMAX 1.5 [LI-EXT-06]", "codigo": "LI-EXT-06", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-07-08"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-05"}]}, {"id": 83, "categoria": "MEDIO", "descripcion": "EXTRACTOR DE AIRE 7 SALON MULTIPLE AIRMAX [LI-EXT-07]", "codigo": "LI-EXT-07", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-07-09"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-06"}]}, {"id": 84, "categoria": "MEDIO", "descripcion": "EXTRACTOR DE AIRE 8 BANO HOMBRES AIRMAX [LI-EXT-08]", "codigo": "LI-EXT-08", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-07-10"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-07"}]}, {"id": 85, "categoria": "MEDIO", "descripcion": "EXTRACTOR DE AIRE 9 BANO MUJERES AIRMAX [LI-EXT-09]", "codigo": "LI-EXT-09", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-07-11"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-08"}]}, {"id": 86, "categoria": "MEDIO", "descripcion": "INYECTOR DE AIRE 1 FIN DE LINEA VAXA 3 HP [LI-INY-01]", "codigo": "LI-INY-01", "intervenciones": [{"frecuencia": "BIMENSUAL", "dias_ciclo": 60, "ultima_fecha": "2026-02-03"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-09"}]}, {"id": 87, "categoria": "MEDIO", "descripcion": "INYECTOR DE AIRE 10 DE CABEZAS VAXA [CA-INY-10]", "codigo": "CA-INY-10", "intervenciones": [{"frecuencia": "BIMENSUAL", "dias_ciclo": 60, "ultima_fecha": "2026-02-04"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-10"}]}, {"id": 88, "categoria": "MEDIO", "descripcion": "INYECTOR DE AIRE 11 VISERAS B. VAXA [VB-INY-11]", "codigo": "VB-INY-11", "intervenciones": [{"frecuencia": "BIMENSUAL", "dias_ciclo": 60, "ultima_fecha": "2026-02-05"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-11"}]}, {"id": 89, "categoria": "MEDIO", "descripcion": "INYECTOR DE AIRE 12 VISERAS R. VAXA [VR-INY-12]", "codigo": "VR-INY-12", "intervenciones": [{"frecuencia": "BIMENSUAL", "dias_ciclo": 60, "ultima_fecha": "2026-02-06"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-12"}]}, {"id": 90, "categoria": "MEDIO", "descripcion": "INYECTOR DE AIRE 2 FIN DE LINEA VAXA [LI-INY-02]", "codigo": "LI-INY-02", "intervenciones": [{"frecuencia": "BIMENSUAL", "dias_ciclo": 60, "ultima_fecha": "2026-02-07"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-13"}]}, {"id": 91, "categoria": "MEDIO", "descripcion": "INYECTOR DE AIRE 3 FIN DE LINEA VAXA [LI-INY-03]", "codigo": "LI-INY-03", "intervenciones": [{"frecuencia": "BIMENSUAL", "dias_ciclo": 60, "ultima_fecha": "2026-02-08"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-14"}]}, {"id": 92, "categoria": "MEDIO", "descripcion": "INYECTOR DE AIRE 4 FIN DE LINEA VAXA [LI-INY-04]", "codigo": "LI-INY-04", "intervenciones": [{"frecuencia": "BIMENSUAL", "dias_ciclo": 60, "ultima_fecha": "2026-02-09"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-15"}]}, {"id": 93, "categoria": "MEDIO", "descripcion": "INYECTOR DE AIRE 5 LATERAL VAXA [LI-INY-05]", "codigo": "LI-INY-05", "intervenciones": [{"frecuencia": "BIMENSUAL", "dias_ciclo": 60, "ultima_fecha": "2026-02-10"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-16"}]}, {"id": 94, "categoria": "MEDIO", "descripcion": "INYECTOR DE AIRE 6 LATERAL VAXA [LI-INY-06]", "codigo": "LI-INY-06", "intervenciones": [{"frecuencia": "BIMENSUAL", "dias_ciclo": 60, "ultima_fecha": "2026-02-11"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-17"}]}, {"id": 95, "categoria": "MEDIO", "descripcion": "INYECTOR DE AIRE 7 VAXA [LI-INY-07]", "codigo": "LI-INY-07", "intervenciones": [{"frecuencia": "BIMENSUAL", "dias_ciclo": 60, "ultima_fecha": "2026-02-12"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-18"}]}, {"id": 96, "categoria": "MEDIO", "descripcion": "INYECTOR DE AIRE 8 VAXA [LI-INY-08]", "codigo": "LI-INY-08", "intervenciones": [{"frecuencia": "BIMENSUAL", "dias_ciclo": 60, "ultima_fecha": "2026-02-13"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-19"}]}, {"id": 97, "categoria": "MEDIO", "descripcion": "INYECTOR DE AIRE 9 DE PATAS VAXA [PA-INY-09]", "codigo": "PA-INY-09", "intervenciones": [{"frecuencia": "BIMENSUAL", "dias_ciclo": 60, "ultima_fecha": "2026-02-14"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-03-20"}]}, {"id": 98, "categoria": "BAJO", "descripcion": "BOMBA CENTRIGUGA CALDERA 01 WEG [ZDC-BOM-01]", "codigo": "ZDC-BOM-01", "intervenciones": [{"frecuencia": "MENSUAL", "dias_ciclo": 30, "ultima_fecha": "2026-05-22"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-06-09"}]}, {"id": 99, "categoria": "BAJO", "descripcion": "BOMBA CENTRIGUGA CALDERA 02 WEG [ZDC-BOM-02]", "codigo": "ZDC-BOM-02", "intervenciones": [{"frecuencia": "MENSUAL", "dias_ciclo": 30, "ultima_fecha": "2026-05-22"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-05-18"}]}, {"id": 100, "categoria": "BAJO", "descripcion": "BOMBA SANGRE NEUMATICA 001 HUSKY [LI-BOM-02]", "codigo": "LI-BOM-02", "intervenciones": [{"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-03-12"}]}, {"id": 101, "categoria": "BAJO", "descripcion": "CALDERA 2 TERMO VAPOR 100 BHP [LI-CAL-02]", "codigo": "LI-CAL-02", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2026-04-25"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-04-25"}]}, {"id": 102, "categoria": "BAJO", "descripcion": "CORTA PATAS KENMASTER 24469 [LI-COP-04]", "codigo": "LI-COP-04", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2026-01-22"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-01-22"}]}, {"id": 103, "categoria": "BAJO", "descripcion": "CUCHILLO NEUMATICO 11 KENMASTER [LI-CUN-11]", "codigo": "LI-CUN-11", "intervenciones": [{"frecuencia": "BIMENSUAL", "dias_ciclo": 60, "ultima_fecha": "2026-03-06"}]}, {"id": 104, "categoria": "BAJO", "descripcion": "CUCHILLO NEUMATICO 7 JARVIS [LI-CUN-07]", "codigo": "LI-CUN-07", "intervenciones": [{"frecuencia": "MENSUAL", "dias_ciclo": 30, "ultima_fecha": "2026-04-13"}, {"frecuencia": "BIMENSUAL", "dias_ciclo": 60, "ultima_fecha": "2026-03-07"}]}, {"id": 105, "categoria": "BAJO", "descripcion": "IZADO DE BOVINOS SEW 9.2 KW [LI-IZA-O2]", "codigo": "LI-IZA-O2", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-04-22"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-04-02"}]}, {"id": 106, "categoria": "BAJO", "descripcion": "LAVABOTAS 1 5 PUESTOS [LI-LVB-01]", "codigo": "LI-LVB-01", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2024-04-22"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2024-04-02"}]}, {"id": 107, "categoria": "BAJO", "descripcion": "LAVABOTAS 2 5 PUESTOS [VS-LVB-02]", "codigo": "VS-LVB-02", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2024-04-22"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2024-04-02"}]}, {"id": 108, "categoria": "BAJO", "descripcion": "LAVADORA INDUSTRIAL DANUBE 25 KG [LI-LAV-02]", "codigo": "LI-LAV-02", "intervenciones": [{"frecuencia": "MENSUAL", "dias_ciclo": 30, "ultima_fecha": "2026-01-01"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2026-01-01"}]}, {"id": 109, "categoria": "BAJO", "descripcion": "PISTOLA ATURDIDORA 02 ACCLES Y SHELVOKE [LI-PIA-02]", "codigo": "LI-PIA-02", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-04-06"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2026-01-06"}]}, {"id": 110, "categoria": "BAJO", "descripcion": "PISTOLA DE NOQUEO 001 JARVIS USSS-1 [LI-PIS-01]", "codigo": "LI-PIS-01", "intervenciones": [{"frecuencia": "MENSUAL", "dias_ciclo": 30, "ultima_fecha": "2026-04-22"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2024-08-22"}]}, {"id": 111, "categoria": "BAJO", "descripcion": "PISTOLA DE NOQUEO 003 JARVIS USSS-21 [LI-PIS-03]", "codigo": "LI-PIS-03", "intervenciones": [{"frecuencia": "MENSUAL", "dias_ciclo": 30, "ultima_fecha": "2026-03-23"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2023-08-23"}]}, {"id": 112, "categoria": "BAJO", "descripcion": "PLATAFORMA NO.01 SANGRIA 6 PUESTOS [LI-PLA-01]", "codigo": "LI-PLA-01", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-01"}]}, {"id": 113, "categoria": "BAJO", "descripcion": "PLATAFORMA NO.02 PRIMERA PATA [LI-PLA-02]", "codigo": "LI-PLA-02", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-02"}]}, {"id": 114, "categoria": "BAJO", "descripcion": "PLATAFORMA NO.03 SEGUNDA PATA [LI-PLA-03]", "codigo": "LI-PLA-03", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-03"}]}, {"id": 115, "categoria": "BAJO", "descripcion": "PLATAFORMA NO.07 DESPEJE FIJA DE CADERA [LI-PLA-07]", "codigo": "LI-PLA-07", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-04"}]}, {"id": 116, "categoria": "BAJO", "descripcion": "PLATAFORMA NO.14 EXTRACCION MEDULAR [LI-PLA-14]", "codigo": "LI-PLA-14", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-01"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-02-02"}]}, {"id": 117, "categoria": "BAJO", "descripcion": "PLATAFORMA NO.15 INSPECCION VETERINARIA [LI-PLA-15]", "codigo": "LI-PLA-15", "intervenciones": [{"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-03-24"}, {"frecuencia": "BIANUAL", "dias_ciclo": 730, "ultima_fecha": "2026-03-24"}]}, {"id": 118, "categoria": "BAJO", "descripcion": "PLATAFORMA NO.16 CONTROL CERO SUPERIOR [LI-PLA-16]", "codigo": "LI-PLA-16", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-02"}]}, {"id": 119, "categoria": "BAJO", "descripcion": "PLATAFORMA NO.17 CONTROL CERO INFERIOR [LI-PLA-17]", "codigo": "LI-PLA-17", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-02"}]}, {"id": 120, "categoria": "BAJO", "descripcion": "PLATAFORMA NO.18 DOBLE LAVADO SUPERIOR [LI-PLA-18]", "codigo": "LI-PLA-18", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-01"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-02-02"}]}, {"id": 121, "categoria": "BAJO", "descripcion": "PLATAFORMA NO.19 APLICACION ACIDO LACTICO [LI-PLA-19]", "codigo": "LI-PLA-19", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-03-02"}]}, {"id": 122, "categoria": "BAJO", "descripcion": "PLATAFORMA NO.20 DECOMISO [LI-PLA-20]", "codigo": "LI-PLA-20", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2013-01-01"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2013-01-01"}]}, {"id": 123, "categoria": "BAJO", "descripcion": "POLIPASTO PATAS KAIXUN 999 LB [PA-PLP-03]", "codigo": "PA-PLP-03", "intervenciones": [{"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2024-01-25"}]}, {"id": 124, "categoria": "BAJO", "descripcion": "POLIPASTO RECIBO EMERGENCIA KAIXUN [EM-PLP-01]", "codigo": "EM-PLP-01", "intervenciones": [{"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2024-01-25"}]}, {"id": 125, "categoria": "BAJO", "descripcion": "SECADOR BOTAS N0.01 [LI-SCB-01]", "codigo": "LI-SCB-01", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2024-01-06"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2024-01-26"}]}, {"id": 126, "categoria": "BAJO", "descripcion": "SECADOR BOTAS N0.02 [LI-SCB-02]", "codigo": "LI-SCB-02", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2024-01-07"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2024-01-27"}]}, {"id": 127, "categoria": "BAJO", "descripcion": "SECADOR BOTAS N0.03 [LI-SCB-03]", "codigo": "LI-SCB-03", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2024-01-08"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2024-01-28"}]}, {"id": 128, "categoria": "BAJO", "descripcion": "SECADOR BOTAS N0.04 [LI-SCB-04]", "codigo": "LI-SCB-04", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2024-01-09"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2024-01-29"}]}, {"id": 129, "categoria": "BAJO", "descripcion": "SECADOR BOTAS N0.05 [LI-SCB-05]", "codigo": "LI-SCB-05", "intervenciones": [{"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2024-01-10"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2024-01-30"}]}, {"id": 130, "categoria": "BAJO", "descripcion": "SIERRA DE CANALES 002 JARVIS 121201 [LI-SIE-05]", "codigo": "LI-SIE-05", "intervenciones": [{"frecuencia": "MENSUAL", "dias_ciclo": 30, "ultima_fecha": "2026-05-20"}, {"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-05-20"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2026-03-11"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-05-20"}]}, {"id": 131, "categoria": "BAJO", "descripcion": "SIERRA DE CANALES 003 JARVIS 121281 [EM-SIE-2]", "codigo": "EM-SIE-2", "intervenciones": [{"frecuencia": "MENSUAL", "dias_ciclo": 30, "ultima_fecha": "2026-05-20"}, {"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2026-05-20"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2026-03-11"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2026-05-20"}]}, {"id": 132, "categoria": "BAJO", "descripcion": "SIERRA PECHO 002 JARVIS 103051 [LI-SIE-02]", "codigo": "LI-SIE-02", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2025-08-04"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-08-04"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-08-04"}]}, {"id": 133, "categoria": "BAJO", "descripcion": "SIERRA PECHO 003 JARVIS [LI-SIE-10]", "codigo": "LI-SIE-10", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2025-08-02"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-08-02"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-08-02"}]}, {"id": 134, "categoria": "BAJO", "descripcion": "SIERRA PECHO 3 JARVIS 102819 [LI-SIE-01]", "codigo": "LI-SIE-01", "intervenciones": [{"frecuencia": "TRIMESTRAL", "dias_ciclo": 90, "ultima_fecha": "2025-12-12"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-12-12"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-12-12"}]}, {"id": 135, "categoria": "BAJO", "descripcion": "TANQUE PULMON KAESER 11 BAR [LI-TAN-01]", "codigo": "LI-TAN-01", "intervenciones": [{"frecuencia": "MENSUAL", "dias_ciclo": 30, "ultima_fecha": "2026-05-20"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2026-05-20"}]}, {"id": 136, "categoria": "BAJO", "descripcion": "UNIDAD POTENCIA 4 HIDRAULICA CONTINGENCIA [LI-UPO-04]", "codigo": "LI-UPO-04", "intervenciones": [{"frecuencia": "CUATRIMESTRAL", "dias_ciclo": 120, "ultima_fecha": "2025-12-22"}, {"frecuencia": "SEMESTRAL", "dias_ciclo": 180, "ultima_fecha": "2025-12-10"}, {"frecuencia": "ANUAL", "dias_ciclo": 365, "ultima_fecha": "2025-12-23"}]}]

def seed_equipos_lb():
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("SELECT COUNT(*) as c FROM equipos WHERE area_id='LB'")
        if cur.fetchone()["c"] == 0:
            for e in LB_EQUIPOS_SEED:
                cur.execute("INSERT INTO equipos (id,area_id,categoria,descripcion,codigo,intervenciones) VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (id) DO NOTHING",
                    (e["id"],"LB",e["categoria"],e["descripcion"],e.get("codigo",""),json.dumps(e.get("intervenciones",[]))))
            conn.commit()
        cur.close(); conn.close()
    except Exception as ex:
        print("seed_equipos_lb error:", ex)

EQUIPOS_EXTRA_SEED = {"DS": [{"categoria": "ALTO", "descripcion": "BANDA TRANSPORTADORA 01 PRINCIPAL GM STEEL 16.9 METROS [DS-BND-01]", "codigo": "DS-BND-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BANDA TRANSPORTADORA 03 CEBO GM STEEL 10,15 METROS [DS-BND-03]", "codigo": "DS-BND-03", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BANDA TRANSPORTADORA 04 CEBO GM STEEL 9,7 METROS [DS-BND-04]", "codigo": "DS-BND-04", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BANDA TRANSPORTADORA 05 CEBO GM STEEL 10,15 METROS [DS-BND-05]", "codigo": "DS-BND-05", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BANDA TRANSPORTADORA 06 CEBO GM STEEL 9.7 METROS [DS-BND-06]", "codigo": "DS-BND-06", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BANDA TRANSPORTADORA 09 CEBO GM STEEL 10,15 METROS [DS-BND-09]", "codigo": "DS-BND-09", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BANDA TRANSPORTADORA 10 CEBO GM STEEL 9,7 METROS [DS-BND-10]", "codigo": "DS-BND-10", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BANDA TRANSPORTADORA 12 HUESO GM STEEL 7,6 METROS [DS-BND-13]", "codigo": "DS-BND-13", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BANDA TRANSPORTADORA 18 VIDEO JET GM STEEL 2,1 METROS [DS-BND-16]", "codigo": "DS-BND-16", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BANDA TRANSPORTADORA 19 SALIDA TERMOFORMADORA GM STEEL 2,45 METROS [DS-BND-17]", "codigo": "DS-BND-17", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "CADENA TRANSMISION GM STELL CONTINUO EN MEDIAS CANALES [DS-GSM-01]", "codigo": "DS-GSM-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "CALDERA 15 BHP PIRUTUBOLAR VERTICAL TERMALTEC 1-64 2KW/H / 80 BHP [DS-CAL-01]", "codigo": "DS-CAL-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "COMPRESOR KAESER 3 KAESER COMPRESORS SK15 - 1201 * 6509369* 125PSI [DS-COM-03]", "codigo": "DS-COM-03", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "EMPACADORA AL VACIO - CRYOVAC 630 A 1000 M3/H [DS-EMP-01]", "codigo": "DS-EMP-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "FORMADORA HAMBURGUESAS DEIGHTON R 2200/19/05/120 2200 UNIDADES /HORA [DS-FHA-01]", "codigo": "DS-FHA-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "MOLINO BRAHER 491.289 5.5 HP [DES-MO-01]", "codigo": "DES-MO-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "MOLINO BRAHER 499.095 7.5 HP 1500 KILOS/HORA [DES-MO-02]", "codigo": "DES-MO-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "PLANTA ELECTRICA DE EMERGENCIA 2 DAEWOO EAYOA700411 750 KVA [SU-PDE-02] 8010-00082", "codigo": "SU-PDE-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "PLANTA ELECTRICA DE EMERGENCIA CUMMINS DESPOSTE CUMMINS POWER GENERATION H17K235652 500 KVA [DS-PDE-01]", "codigo": "DS-PDE-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "SECADOR AIRE COMPRIMIDO KRYOSEC TCH 27 KAESER 1222 1430 POTENCIA [DS-SAC-02]", "codigo": "DS-SAC-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "SIERRA CIRCULAR 04 JARVIS JARVIS 174419 1700 W [DS-SIE-02]", "codigo": "DS-SIE-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "SIERRA SIN FIN BIRO 54051 [DS-SIF-02]", "codigo": "DS-SIF-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "SIERRA SIN FIN ( C.I TALSA) C.I TALSA 392.708 2014 2 HP [DS-SIF-01]", "codigo": "DS-SIF-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TERMOENCOGIDO CRYOVAC 9107506RE54 STE98-800 [DS-TER-01]", "codigo": "DS-TER-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TERMOFORMADORA MULTIVAC 293798 [DS-TRF-01]", "codigo": "DS-TRF-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "VIDEO JET 1435029C22ZH 1 PH 120W [DS-VJE-01]", "codigo": "DS-VJE-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BANDA TRANSPORTADORA 11 GM STEEL 7,7 METROS [DS-BND-11]", "codigo": "DS-BND-11", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BANDA TRANSPORTADORA 11A GM STEEL 4,6 METROS [DS-BND-12]", "codigo": "DS-BND-12", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BANDA TRANSPORTADORA 14 HUESO GM STEEL 7,6 METROS [DS-BND-14]", "codigo": "DS-BND-14", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BANDA TRANSPORTADORA 17 GM STEEL 10,4 METROS [DS-BND-15]", "codigo": "DS-BND-15", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BANDA TRANSPORTADORA 25 GM STEEL 2.3 METROS [DS-BND-18]", "codigo": "DS-BND-18", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BANDA TRANSPORTADORA 26 GM STEEL 2,2 METROS [DS-BND-19]", "codigo": "DS-BND-19", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "SIERRA CIRCULAR 03 JARVIS 115166 1700W [DS-SIE-01]", "codigo": "DS-SIE-01", "intervenciones": []}, {"categoria": "BAJO", "descripcion": "ESTIBADOR HIDRAULICO 2.5 TONELADAS [DS-EST-03]", "codigo": "DS-EST-03", "intervenciones": []}, {"categoria": "BAJO", "descripcion": "ESTIBADOR HIDRAULICO 2.5 TONELADS [DS-EST-04]", "codigo": "DS-EST-04", "intervenciones": []}, {"categoria": "BAJO", "descripcion": "SECADOR BOTAS NO.06 LAMINA INOXIDABLE [DS-SCB-01]", "codigo": "DS-SCB-01", "intervenciones": []}, {"categoria": "BAJO", "descripcion": "SECADOR BOTAS NO.07 LAMINA INOXIDABLE [DS-SCB-02]", "codigo": "DS-SCB-02", "intervenciones": []}, {"categoria": "BAJO", "descripcion": "INYECTOR DE SALMUERA (PÖKELINJEKTOR / BRINE INJECTOR)", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "BANDA TRANSPORTADORA 07 CEBO GM STEEL 10,15 METROS [DS-BND-07]", "codigo": "DS-BND-07", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "BANDA TRANSPORTADORA 08 CEBO GM STEEL 9,7 METROS [DS-BND-08]", "codigo": "DS-BND-08", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "BANDA TRANSPORTADORA 02 PRINCIPAL GM STEEL 15,45 METROS [DS-BND-02]", "codigo": "DS-BND-02", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "BASCULA DE PLATAFORMA KILOGRAMOS [DS-BAS-02]", "codigo": "DS-BAS-02", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "BASCULA DE PLATAFORMA KILOGRAMOS [DS-BAS-04]", "codigo": "DS-BAS-04", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "BASCULA DE PLATAFORMA KILOGRAMOS [DS-BAS-07]", "codigo": "DS-BAS-07", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "EMPACADORA AL VACIO HENKELMAN HOP50183064 [DS-EMP-02]", "codigo": "DS-EMP-02", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "DESCADERADORA BONING MACHINE 0,63KW [DS-DES-01]", "codigo": "DS-DES-01", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "TANQUE DE TERMOENCOJIDO WEBOMATIC A 70 ZC133 [DS-TER-02]", "codigo": "DS-TER-02", "intervenciones": []}], "CO": [{"categoria": "ALTO", "descripcion": "BASCULA PARA GANADO EN PIE 1 TRU TEST [CO-BAS-01] 8010-00291", "codigo": "CO-BAS-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BASCULA PARA GANADO EN PIE 2 TRU TEST [CO-BAS-02] 8010-00291", "codigo": "CO-BAS-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BOMBA HIDROFLOW (BAÑADERA) BARNES 15 HP [CO-BOM-01]", "codigo": "CO-BOM-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BOMBA HIDROFLOW (BAÑADERA) BARNES 15 HP [CO-BOM-02]", "codigo": "CO-BOM-02", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "PESA DE CORRALES 20 KG [CO-PEP-01] 8080-00058", "codigo": "CO-PEP-01", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "TABANO DE CORRALES [CO-TAB-01]", "codigo": "CO-TAB-01", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "TABANO DE LINEA [LI-TAB-01]", "codigo": "LI-TAB-01", "intervenciones": []}, {"categoria": "BAJO", "descripcion": "BOMBA CENTRIFUGA ARCO DESINFECCION 5-1 PEDROLLO 231132 0.85 HP [CO-BOM-04]", "codigo": "CO-BOM-04", "intervenciones": []}, {"categoria": "BAJO", "descripcion": "BOMBA HIDROFLOW (BAÑADERA) BARNES 15 HP [CO-BOM-03]", "codigo": "CO-BOM-03", "intervenciones": []}], "AMB": [{"categoria": "ALTO", "descripcion": "01_DISCOS DIFUSORES", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "02_BOMBA AGUA TK R-V 2 UNDS", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "03_BOMBA SUMERGIBLE RUMEN", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "04_BOMBA 2 UNDS HOMOGENIZACION -DAF", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "05_MEDIDORES CAUDAL ELECTROMAGNETICOS", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "06_DAF SUKO ENVITECH [AR-DAF-01]", "codigo": "AR-DAF-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "07_BOMBA CENTRIGUFA_LODOS DAF", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "08_BOMBA DAF - BIOLOGICO", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "09_AIREADORES KAESER", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "10_BOMBA PULMON BIO - FQ", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "14_TABLERO PRINCIPAL", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "20_TAMIZ ROTATIVO RETENCION SOLIDOS PROTON 2145153 2HP [AR-TAM-01] 8010-00286", "codigo": "AR-TAM-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "23_BOMBA AUTOCEBANTE FILTROS", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "29_AIREADORES SUMERGIBLES 2 UNDS HOMOGENIZACION", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "31_SCREW PRESS", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "32_TORNILLO PRENSA", "codigo": "", "intervenciones": []}, {"categoria": "BAJO", "descripcion": "17_BOMBA MULTIETAPAS -", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "11_COAGULANTE FQ", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "12_FLOCULANTE FQ", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "13_ACTUADOR ELECTRICO FQ", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "15_SONDA PORTATIL", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "16_FLOCULADOR", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "18_BOMBA TRITURADORA PIELES", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "19_CRIBA AUTOLIMPIANTE", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "21_SONDA DE OXIGENO", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "22_BOMBA LAVADO", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "24_BOMBA DOSIFICADORA COAGUALANTE DAF", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "25_SISTEMA ACTUADORES NEUMUTICOS_FILTRACION", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "26_COMPRESOR NUEVO", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "28_TRANSMISOR DE PRESION", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "30_ HOMOGENIZADOR DE LODOS", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "HIDROLAVADORA ELÉCTRICA ECOMAX 3WZ-1522-3S2-220V", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "ELECTROBOMBA CENTRIFUGA CAPTACION TITULAR - 15HP", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "ELECTROBOMBA CENTRIFUGA CLORO - sin datos", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "ELECTROBOMBA CENTRIFUGA DESARENADOR TITULAR - 25Hp", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "ELECTROBOMBA CENTRIFUGA PLANTA # 1 - 7.5HP", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "ELECTROBOMBA CENTRIFUGA PLANTA # 2 - 7.5HP", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "ELECTROBOMBA SUMERGIBLE [AP-BSL-02]", "codigo": "AP-BSL-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TRANSFORMADOR PTAP MAGNETRON 45 KVA [AP-TRA-01] 8010-00161", "codigo": "AP-TRA-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BASCULA PTAP TRUMAX 100 KL [AP-BAS-01] 8010-00294", "codigo": "AP-BAS-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TABLERO DE POTENCIA DESARENADOR 70*50*20 10 AMP, 440 -220 VOL [DES-TPD-01]", "codigo": "DES-TPD-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "PLANTA DE EMERGENCIA PTAP PERKINS 75 KVA [AP-PDE-01] 8010-00099", "codigo": "AP-PDE-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BOMBA DOSIFICADORA CONCEPT PLUS [AP-DOS -01]", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BOMBA DOSIFICADORA CONCEPT PLUS [AP-DOS -02]", "codigo": "", "intervenciones": []}, {"categoria": "BAJO", "descripcion": "COMPRESOR DE PISTON HANSHIN 60 PSI [AP-CDP-02]", "codigo": "AP-CDP-02", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "ELECTROBOMBA CENTRIFUGA CAPTACION CONTINGENCIA - 25Hp -", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "ELECTROBOMBA CENTRIFUGA CONTINGENCIA - 7.5 HP", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "ELECTROBOMBA CENTRIFUGA DESARENADOR CONTINGENCIA - 25Hp", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "FILTRO 1 - [AP-FLT-01]", "codigo": "AP-FLT-01", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "FILTRO 2 - [AP-FLT-02]", "codigo": "AP-FLT-02", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "FILTRO 3 - [AP-FLT-03]", "codigo": "AP-FLT-03", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "FILTRO 4 - [AP-FLT-04]", "codigo": "AP-FLT-04", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "FILTRO 5 - [AP-FLT-05]", "codigo": "AP-FLT-05", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "FILTRO 6 -[AP-FLT-06]", "codigo": "AP-FLT-06", "intervenciones": []}], "LOG": [{"categoria": "ALTO", "descripcion": "BOMBA CENTRIFUGA GLICOL PREDOLLO 11/2\" [DS-BOM-01]", "codigo": "DS-BOM-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BOMBA CENTRIFUGA GLICOL PREDOLLO 11/2\" [DS-BOM-02]", "codigo": "DS-BOM-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BOMBA DE ENFRIAMIENTO DE COMPRESORES 1 PREDOLLO 1 HP", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BOMBA DE ENFRIAMIENTO DE COMPRESORES 2 PREDOLLO 1 HP", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BOMBA DE ENFRIAMIENTO DE COMPRESORES 3 PREDOLLO 1 HP", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BOMBA DE ENFRIAMIENTO DE COMPRESORES 4 PREDOLLO 1 HP", "codigo": "", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BOMBA RECIRCULADORA DE AMONIACO 1 OREO [RE-BRA-01] 8010-00027", "codigo": "RE-BRA-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BOMBA RECIRCULADORA DE AMONIACO 2 OREO [RE-BRA-02] 8010-00028", "codigo": "RE-BRA-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BOMBA RECIRCULADORA DE AMONIACO 3 CAVAS [RE-BRA-03] 8010-00029", "codigo": "RE-BRA-03", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BOMBA RECIRCULADORA DE AMONIACO 4 CAVAS (GARANTIA) [RE-BRA-04] 8010-00030", "codigo": "RE-BRA-04", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BOMBA RECIRCULADORA DE AMONIACO 5 CAVAS 5-7 WITT 5.40 M³/H [RE-BRA-05]", "codigo": "RE-BRA-05", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "BOMBA RECIRCULADORA DE AMONIACO 6 CAVAS 5-7 WITT 5.40 M³/H [RE-BRA-06]", "codigo": "RE-BRA-06", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "COMPRESOR DE MONOTORNILLO VILTER 984 M3/H [RE-COMR-01] 8010-00004", "codigo": "RE-COMR-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "COMPRESOR RECIPROCANTE 01 VILTER 82862 85 M3/H [RE-COMR-02] 8010-00005", "codigo": "RE-COMR-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "COMPRESOR RECIPROCANTE 02 VILTER 84505 150HP [DS-COMR-03]", "codigo": "DS-COMR-03", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "COMPRESOR RECIPROCANTE 03 VILTER 123,8 TR ;150 HP;1750 RPM [RE-COMR-04]", "codigo": "RE-COMR-04", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "CONDENSADOR EVAPORATIVO 1 BAUER 17085761 1.85 MPA MOTOR 440V [RE-CON-02]", "codigo": "RE-CON-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "CONDENSADOR EVAPORATIVO 2 BAUER 300 PSIG ;200 TR [RE-CON-03]", "codigo": "RE-CON-03", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "INTERCAMBIADOR TIPO PLACA AMONIACO SONDEX 55 TR [DS-INT-01]", "codigo": "DS-INT-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "PUERTAS SECCIONALES MUELLE BODEGA ALMACEN METECNO 8 SECCIONAL [DS-PUS-09]", "codigo": "DS-PUS-09", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "PUERTAS SECCIONALES MUELLE CANALES 1 METECNO 5 SECCIONES [CA-PUS-01]", "codigo": "CA-PUS-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "PUERTAS SECCIONALES MUELLE CANALES 2 METECNO 5 SECCIONES [CA-PUS-02]", "codigo": "CA-PUS-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "PUERTAS SECCIONALES MUELLE CANALES 3 METECNO 5 SECCIONES [CA-PUS-03]", "codigo": "CA-PUS-03", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "PUERTAS SECCIONALES MUELLE CANALES 4 METECNO 5 SECCIONES [CA-PUS-04]", "codigo": "CA-PUS-04", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "PUERTAS SECCIONALES MUELLE CANALES 5 METECNO 8 SECCIONAL [DS-PUS-05]", "codigo": "DS-PUS-05", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "PUERTAS SECCIONALES MUELLE CANALES 6 METECNO 8 SECCIONAL [DS-PUS-06]", "codigo": "DS-PUS-06", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "PUERTAS SECCIONALES MUELLE CANALES 7 METECNO 8 SECCIONAL [DS-PUS-07]", "codigo": "DS-PUS-07", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "PUERTAS SECCIONALES MUELLE CAVA #12 METECNO 8 SECCIONAL [DS-PUS-11]", "codigo": "DS-PUS-11", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "PUERTAS SECCIONALES MUELLE HUESO METECNO 8 SECCIONES [DS-PUS-08]", "codigo": "DS-PUS-08", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "PUERTAS SECCIONALES MUELLE PICKING METECNO 8 SECCIONAL [DS-PUS-10]", "codigo": "DS-PUS-10", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 1 METECNO 4 SECCIONES [VS-PUS-01]", "codigo": "VS-PUS-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 2 METECNO 4 SECCIONES [VS-PUS-02]", "codigo": "VS-PUS-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 3 METECNO 4 SECCIONES [VS-PUS-03]", "codigo": "VS-PUS-03", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 4 METECNO 4 SECCIONES [VS-PUS-04]", "codigo": "VS-PUS-04", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA 1 EVAPORADOR 1 KRACK 1/2 HP [RE-EVA-05] 8010-00007", "codigo": "RE-EVA-05", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA 1 EVAPORADOR 2 KRACK 1/2 HP [RE-EVA-06] 8010-00008", "codigo": "RE-EVA-06", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA 2 EVAPORADOR 1 KRACK 22 TR - TEM EVAP 22 °F- [RE-EVA-07] 8010-00009", "codigo": "RE-EVA-07", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA 2 EVAPORADOR 2 KRACK 1/2 HP [RE-EVA-08] 8010-00010", "codigo": "RE-EVA-08", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA 3 EVAPORADOR 1 KRACK 1/2 HP [RE-EVA-09] 8010-00011", "codigo": "RE-EVA-09", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA 3 EVAPORADOR 2 KRACK 22 TR - 22°F [RE-EVA-10] 8010-00012", "codigo": "RE-EVA-10", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA 4 EVAPORADOR 1 KRACK 1/2 HP [RE-EVA-11] 8010-00013", "codigo": "RE-EVA-11", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA 4 EVAPORADOR 2 KRACK 22 TR - 22 °F [RE-EVA-12] 8010-00014", "codigo": "RE-EVA-12", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA 5 CON 4 EVAPORADORES CABERO (A21-ES-2801-01-1-4) Y (A21-ES-2801-01-5-8) 38 TR- 169 BOBIBNOS DE 250 KG C/U DE 40 °C A 7°C [RE-EVA-20]", "codigo": "RE-EVA-20", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA 6A CON 4 EVAPORADORES CABERO (A21-ES-2801-02-1-4) Y (A21-ES-2801-02-5-8) 22 TR - 84 BOBIBNOS DE 250 KG C/U DE 40 °C A 7°C [RE-EVA-22]", "codigo": "RE-EVA-22", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA 6B CON 4 EVAPORADORES CABERO (A21-ES-2801-02-1-4) Y (A21-ES-2801-02-5-8) 22 TR - 84 BOBIBNOS DE 250 KG C/U DE 40°C A 7°C [RE-EVA-24]", "codigo": "RE-EVA-24", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA 7 CON 4 EVAPORADORES CABERO (A21-ES-2801-01-1-4) Y (A21-ES-2801-01-5-8) 36 TR - 147 BOBIBNOS DE 250 KG C/U DE 40 °C A 7°C [RE-EVA-26]", "codigo": "RE-EVA-26", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA 8 CON DOS EQUIPOS CABERO 28.2 KW C/U CON EVAPORACION A -4 °C [DS-CAV-08]", "codigo": "DS-CAV-08", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA 9 CON DOS EQUIPOS CABERO 28.2KW C/U CON EVAPORADOR -4°C [DS-CAV-09]", "codigo": "DS-CAV-09", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA 10 CON 2 EQUIPOS CABERO 28.2KW C/U CON EVAPORADOR -4°C [DS-CAV-10]", "codigo": "DS-CAV-10", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA DE PATAS Y CABEZAS EVAPORADOR KRACK 1/3 HP [RE-EVA-19] 8010-00019", "codigo": "RE-EVA-19", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA DE RETENIDOS EVAPORADOR KRACK 1/3 HP [RE-EVA-17] 8010-00021", "codigo": "RE-EVA-17", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA DE VISCERAS BLANCAS EVAPORADOR KRACK 8 TR- [RE-EVA-18] 8010-00020", "codigo": "RE-EVA-18", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA OREO EVAPORADOR 1 KRACK 2 HP [RE-EVA-01] 8010-00015", "codigo": "RE-EVA-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA OREO EVAPORADOR 2 KRACK 2 HP [RE-EVA-02] 8010-00016", "codigo": "RE-EVA-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA OREO EVAPORADOR 3 KRACK 2 HP [RE-EVA-03] 8010-00017", "codigo": "RE-EVA-03", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION CAVA OREO EVAPORADOR 4 KRACK 2 HP [RE-EVA-04] 8010-00018", "codigo": "RE-EVA-04", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION FREON CAVA 12 EVAPORADOR 1 BAUER FMA400C44A 3.8 TR [DS-CAV-12]", "codigo": "DS-CAV-12", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION FREON CAVA 12 EVAPORADOR 2 BAUER 3.8 TR [DS-CAV-13]", "codigo": "DS-CAV-13", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION FREON CAVA DE ACONDICIONAMIENTO DE VISCERAS HISPANIA EVAPORADOR 1- 24.75 KW [RE-EVA-28]", "codigo": "RE-EVA-28", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION FREON CAVA DE LENGUAS VISCERAS#3 COPELAND SCROLL 17CA2564D 23.84 METROS CUBICOS/ HORA [VS-CAV-02]", "codigo": "VS-CAV-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION FREON CAVA DE PRODUCTOS NO COMESTIBLES DANFOSS GD1007489195 16.5L [NC-CAV-01]", "codigo": "NC-CAV-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION FREON CAVA DE RECEPCION DE VISCERAS ROJAS HISPANIA 24.75 KW [RE-EVA-29]", "codigo": "RE-EVA-29", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION FREON CAVA ENFRIAMIENTO RAPIDO INTEC EQUIPO 1 80000 BTU/H [DS-TUN-01]", "codigo": "DS-TUN-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION FREON CAVA ENFRIAMIENTO RAPIDO INTEC EQUIPO 2 80000 BTU/H [DS-TUN-03]", "codigo": "DS-TUN-03", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION FREON CAVA TUNEL CONGELACION BITZER US 2594646602 464 HP MAX [DS-TUN-02]", "codigo": "DS-TUN-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION MUELLE 1 KRACK 1/3 HP [RE-EVA-13] 8010-00022", "codigo": "RE-EVA-13", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION MUELLE 2 KRACK 1/3 HP [RE-EVA-14] 8010-00023", "codigo": "RE-EVA-14", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION MUELLE 3 KRACK 1/3 HP [RE-EVA-15] 8010-00024", "codigo": "RE-EVA-15", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION MUELLE 4 KRACK 1/3 HP [RE-EVA-16] 8010-00025", "codigo": "RE-EVA-16", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION MUELLE 7 FREON COPELAND RNA-0025924 [DS-FMU-01]", "codigo": "DS-FMU-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION PASILLO CAVAS GLICOL CON 2 EQUIPOS CABERO 11 KWC/U CON 0°C [DS-FPC-01]", "codigo": "DS-FPC-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION PASILLO CUARTEO GLICOL CON 2 EQUIPOS CABRERO 11 KWC/U CON 0°C [DS-FPC-02]", "codigo": "DS-FPC-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION PASILLO MUELLES FREON COPELAND 17CE384M [DS-FPM-01]", "codigo": "DS-FPM-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION SALA ALISTAMIENTO PICKING GLICOL CON 1 EQUIPO CABERO 10.7KW CON 0°C [DS-ALI-01]", "codigo": "DS-ALI-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION SALA DE EMPAQUE ETIQUEADO GLICOL EVAP 1 CABERO 35 KWC/UCON0°C [DS-SMP-01]", "codigo": "DS-SMP-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION SALA DE EMPAQUE ETIQUEADO GLICOL EVAP 2 CABERO 35 KWC/UCON0°C [DS-SMP-02]", "codigo": "DS-SMP-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION SALA DE PROCESO DESPOSTE GLICOL EVAP 1 CABERO 35 KW C/U CON 0°C [DS-SDP-01]", "codigo": "DS-SDP-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION SALA DE PROCESO DESPOSTE GLICOL EVAP 2 CABERO 35 KW C/U CON 0°C [DS-SDP-02]", "codigo": "DS-SDP-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "REFRIGERACION SALA DE PROCESO DESPOSTE GLICOL EVAP 3 CABERO 35 KW C/U CON 0°C [DS-SDP-03]", "codigo": "DS-SDP-03", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TABLERO DE POTENCIA Y CONTROL PUERTA MUELLE SUBPRODUCTOS 3 220 V. [MS3-TPC-03]", "codigo": "MS3-TPC-03", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TABLERO ELECTRICO REFRIGERACION CAVA 12 EVAP 1 220V, 40 AMP [ZPD-TER-01]", "codigo": "ZPD-TER-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TABLERO ELECTRICO REFRIGERACION CAVA 12 EVAP 2 220V, 40 AMP [ZPD-TER-01]", "codigo": "ZPD-TER-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TABLERO ELECTRICO REFRIGERACION CAVA CER 220 V ,150 AMP [ZPD-TER-03]", "codigo": "ZPD-TER-03", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TABLERO ELECTRICO REFRIGERACION COMPRESOR RECIPROCANTE#2 250AMP; 440V [ZSA-TER-02]", "codigo": "ZSA-TER-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TABLERO ELECTRICO REFRIGERACION MUELLE 5 Y 6 220V; 1AMP [ZPB-TER-01]", "codigo": "ZPB-TER-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TABLERO ELECTRICO REFRIGERACION MUELLE 7 Y PASILLO 220V; 50AMP [ZPB-TER-02]", "codigo": "ZPB-TER-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TABLERO ELECTRICO REFRIGERACION SISTEMA AMONIACO #1 800 AMP; 440V [ZSA-TER-01]", "codigo": "ZSA-TER-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TABLERO ELECTRICO REFRIGERACION SISTEMA DESPOSTE 440V [CCD-TER-01]", "codigo": "CCD-TER-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TABLERO ELECTRICO REFRIGERACION 03 SISTEMA DE AMONIACO#2 440V; 500 AMP [ZSA-TER-03]", "codigo": "ZSA-TER-03", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TABLERO ELECTRICO REFRIGERACION FREON CAVA LENGUAS VISCERAS 3 220V [PSB-TER-03]", "codigo": "PSB-TER-03", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TABLERO ELECTRICO REFRIGERACION FREON CAVA NO COMESTIBLES 220V; 40AMP [CPN-TER-01]", "codigo": "CPN-TER-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TABLERO ELECTRICO REFRIGERACION FREON TUNEL DE CONGELACION 440V, 100 AMP [ZPD-TER-04]", "codigo": "ZPD-TER-04", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TABLERO ELECTRICO REFRIGERACION FREON CAVA ACONDICIONAMIENTO DE BLANCAS 50 AMP; 440V [PSB-TER-01]", "codigo": "PSB-TER-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TABLERO ELECTRICO REFRIGERACION FREON CAVA RECEPCION VISCERAS ROJAS 80 AMP; 440V [PSB-TER-02]", "codigo": "PSB-TER-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TANQUE ACOMULADOR VERTICAL ACUMULADOR AMONIACO 0 250 PSI [DS-ACU-01]", "codigo": "DS-ACU-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TANQUE ECONOMEIZER [RE-TEC-01]", "codigo": "RE-TEC-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TANQUE RECIBIDOR HORIZONTAL AMONIACO 80 T.R [RE-TRE-04]", "codigo": "RE-TRE-04", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TANQUE RECIRCULADOR DE AMONIACO 1 OREO [RE-TRE-01] 8010-00036", "codigo": "RE-TRE-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TANQUE RECIRCULADOR DE AMONIACO 3 300 TR [RE-TRE-03]", "codigo": "RE-TRE-03", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "TANQUE RECIRCULADOR DE AMONIACO 2 CAVAS [RE-TRE-02] 8010-00037", "codigo": "RE-TRE-02", "intervenciones": []}], "SERV": [{"categoria": "ALTO", "descripcion": "CAMPO FOTOVOLTAICO SSCR-93 ( 1363 PANELES SOLARES ) TRINA SOLAR 729,205 KW [SU-FOT-01]", "codigo": "SU-FOT-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "CELDA DE SECCIONAMIENTO DEMITAS [SU-CEL-01] 8010-00150", "codigo": "SU-CEL-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TRANSFORMADOR MAGNETRON 150 KVA [AD-TRA-01] 8010-00094", "codigo": "AD-TRA-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TRANSFORMADOR EL WATTIO 242911 112.5 KVA [SU-TRA-02] 8010-00297", "codigo": "SU-TRA-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TRANSFORMADOR DE 75 KVA TPL 735550 75 KVA [AD-TRA-02]", "codigo": "AD-TRA-02", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TRANSFORMADOR PRINCIPAL MAGNETRON 1600 KVA [SU-TRA-01] 8010-00096", "codigo": "SU-TRA-01", "intervenciones": []}, {"categoria": "ALTO", "descripcion": "TRANSFORMADOR EL WATTIO 112.5 KVA DESPOSTE", "codigo": "", "intervenciones": []}, {"categoria": "MEDIO", "descripcion": "TRANSFORMADOR (CONTINGENCIA) MAGNETRON- TPL 507501 112.5 KVA [MA-TRA-01] 8010-00095", "codigo": "MA-TRA-01", "intervenciones": []}]}
LB_NUEVOS_SEED = [{"categoria": "ALTO", "descripcion": "CUCHILLO NEUAMTICO 12 JARVIS 183229 0.7 HP 522 W ; 55 PSI [BS-CUN-12]", "codigo": "BS-CUN-12", "intervenciones": []}]

def seed_equipos_extra():
    try:
        conn = get_conn(); cur = conn.cursor()
        for area, lista in EQUIPOS_EXTRA_SEED.items():
            cur.execute("SELECT COUNT(*) as c FROM equipos WHERE area_id=%s", (area,))
            if cur.fetchone()["c"] == 0:
                for e in lista:
                    cur.execute("SELECT COALESCE(MAX(id),0)+1 as n FROM equipos")
                    nid = cur.fetchone()["n"]
                    cur.execute("INSERT INTO equipos (id,area_id,categoria,descripcion,codigo,intervenciones) VALUES (%s,%s,%s,%s,%s,%s)",
                        (nid, area, e["categoria"], e["descripcion"], e.get("codigo",""), json.dumps(e.get("intervenciones",[]))))
        for e in LB_NUEVOS_SEED:
            cur.execute("SELECT COUNT(*) as c FROM equipos WHERE area_id='LB' AND codigo=%s", (e["codigo"],))
            if cur.fetchone()["c"] == 0:
                cur.execute("SELECT COALESCE(MAX(id),0)+1 as n FROM equipos")
                nid = cur.fetchone()["n"]
                cur.execute("INSERT INTO equipos (id,area_id,categoria,descripcion,codigo,intervenciones) VALUES (%s,'LB',%s,%s,%s,%s)",
                    (nid, e["categoria"], e["descripcion"], e["codigo"], json.dumps([])))
        conn.commit()
        cur.close(); conn.close()
    except Exception as ex:
        print("seed_equipos_extra error:", ex)

LB_EXCEL_2026 = [{'categoria': 'ALTO', 'descripcion': 'AFILADOR DE CUCHILLAS JARVIS 102901 115 V [BS-AFI-01] 8010-00050', 'codigo': 'BS-AFI-01', 'intervenciones': [{'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-01-25'}]}, {'categoria': 'ALTO', 'descripcion': 'BOMBA MULTIETAPAS VSE 5 16-50 BARNES 1G0179 158 M.C.A [BS-BOM-05]', 'codigo': 'BS-BOM-05', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-20'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-08-18'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2024-06-05'}]}, {'categoria': 'ALTO', 'descripcion': 'BOMBA MULTIETAPAS VSE 5 16-50 BARNES 1G0179 158 M.C.A [BS-BOM-06]', 'codigo': 'BS-BOM-06', 'intervenciones': [{'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-02-27'}]}, {'categoria': 'ALTO', 'descripcion': 'BOMBA SANGRE NEUMATICA 002 HUSKY 2150 AK21E6382 150 GPM [BS-BOM-04]', 'codigo': 'BS-BOM-04', 'intervenciones': [{'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-03-12'}]}, {'categoria': 'ALTO', 'descripcion': 'CAJON DE NOQUEO MIXTO BOX GS INGENIERIA 80 RESES POR HORA EL TRADICIONAL [BS-NOQ-01]', 'codigo': 'BS-NOQ-01', 'intervenciones': []}, {'categoria': 'ALTO', 'descripcion': 'CALDERA 1 TERMO VAPOR 005-12 / 150 BHP [BS-CAL-01] 8010-00001', 'codigo': 'BS-CAL-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-12-22'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-04-02'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-06-09'}]}, {'categoria': 'ALTO', 'descripcion': 'COMPRESOR KAESER 1 KAESER AS20 EMR -1056- 3995322 125 PSI [BS-COM-01] 8010-00139', 'codigo': 'BS-COM-01', 'intervenciones': [{'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-04-15'}]}, {'categoria': 'ALTO', 'descripcion': 'COMPRESOR KAESER 2 KAESER AS20 EMR - 1056 * 4537262 * 125 PSI [BS-COM-02] 8010-00141', 'codigo': 'BS-COM-02', 'intervenciones': [{'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-04-15'}]}, {'categoria': 'ALTO', 'descripcion': 'COMPRESOR Y SECADOR KAESER TODO EN UNO KAESER SMT10 T 1120- * 7388546* 125PSI / 46 CFM [BS-COM-04]', 'codigo': 'BS-COM-04', 'intervenciones': [{'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-02-25'}]}, {'categoria': 'ALTO', 'descripcion': 'CORTA PATAS 1 JARVIS 102879 1.5 SEC TIEMPO DE CORTE CIRCULAR [BS-COP-01] 8010-00052', 'codigo': 'BS-COP-01', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-07-06'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-10-03'}]}, {'categoria': 'ALTO', 'descripcion': 'CORTA PATAS 2 JARVIS 102877 1.5 SEC TIEMPO DE CORTE CIRCULAR [BS-COP-02] 8010-00053', 'codigo': 'BS-COP-02', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-07-06'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-09-10'}]}, {'categoria': 'ALTO', 'descripcion': 'CUCHILLO NEUAMTICO 10 JARVIS 161984 0.55 HP/140 W ; 90 PSI [BS-CUN-10]', 'codigo': 'BS-CUN-10', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-26'}, {'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-11-26'}, {'frecuencia': 'CUATRIMESTRAL', 'dias_ciclo': 120, 'ultima_fecha': '2026-09-18'}]}, {'categoria': 'ALTO', 'descripcion': 'CUCHILLO NEUMATICO 9 JARVIS 161947 0.55 HP / 140W ; 90 PSI [BS-CUN-09]', 'codigo': 'BS-CUN-09', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-12-15'}, {'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-11-23'}, {'frecuencia': 'CUATRIMESTRAL', 'dias_ciclo': 120, 'ultima_fecha': '2026-09-23'}]}, {'categoria': 'ALTO', 'descripcion': 'CUCHILLO NEUAMTICO 12 JARVIS 183229 0.7 HP 522 W ; 55 PSI [BS-CUN-12]', 'codigo': 'BS-CUN-12', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-10'}, {'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-11-10'}]}, {'categoria': 'ALTO', 'descripcion': 'DESCENSOR DE CABEZAS [BS-DEC-01] 8020-00004', 'codigo': 'BS-DEC-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-12-22'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-02-03'}]}, {'categoria': 'ALTO', 'descripcion': 'DESCENSOR DE GRILLETES 1 GRILLETE [BS-DEC-02]', 'codigo': 'BS-DEC-02', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-12-22'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-04-02'}]}, {'categoria': 'ALTO', 'descripcion': 'DESCORNADORA JARVIS 1,5 SEC POR CORTE CIRCULAR [BS-DES-01] 8010-00056', 'codigo': 'BS-DES-01', 'intervenciones': [{'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-11-18'}]}, {'categoria': 'ALTO', 'descripcion': 'DESOLLADORA [BS-MDE-01] 8020-00036', 'codigo': 'BS-MDE-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-20'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-19'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-11-22'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2026-04-04'}]}, {'categoria': 'ALTO', 'descripcion': 'DESPERNANCADOR [BS-DES-01]', 'codigo': 'BS-DES-01', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-09-11'}], 'hint': 'DESPERNANCADOR', 'keep_code': True}, {'categoria': 'ALTO', 'descripcion': 'DESPEZUÑADORA ELECTRICA ASERAGRO 101 500 PATAS * HORA (2 HP - 220 V- 90 PSI) [DS-DES-03]', 'codigo': 'DS-DES-03', 'intervenciones': [{'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-10-22'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-20'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-06-16'}]}, {'categoria': 'ALTO', 'descripcion': 'DIFERENCIAL ELECTRICA DE CONTINGENCIA NN - GRADE M4 - 200185 2 TON [BS-DIF-03]', 'codigo': 'BS-DIF-03', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-12-09'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-12-22'}]}, {'categoria': 'ALTO', 'descripcion': 'ELEVADOR DE POLEAS PLATAFORMA 01 [BS-ELP-01]', 'codigo': 'BS-ELP-01', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-12-22'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-06-20'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2013-01-01'}]}, {'categoria': 'ALTO', 'descripcion': 'ELEVADOR DE POLEAS PLATAFORMA 02 [BS-ELP-02]', 'codigo': 'BS-ELP-02', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-12-22'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-06-20'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2013-01-01'}]}, {'categoria': 'ALTO', 'descripcion': 'FRENOS AUTOMATICOS DE RIEL [FA-LBE-01] 8020-00005', 'codigo': 'FA-LBE-01', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-10-06'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-07-06'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-10-25'}]}, {'categoria': 'ALTO', 'descripcion': 'INTERCAMBIADOR DE CALOR 02 ALFA LAVAL 12.50 M3/H [BS-INT-02]', 'codigo': 'BS-INT-02', 'intervenciones': [{'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2026-05-17'}]}, {'categoria': 'ALTO', 'descripcion': 'IZADO DE BOVINOS MOTOREDUCTOR SEW 9.2 KW [BS-IZA-01] 8020-00002', 'codigo': 'BS-IZA-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-12-15'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-10-21'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2020-01-01'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2013-01-01'}]}, {'categoria': 'ALTO', 'descripcion': 'IZADO EMERGENCIA [EM-IZA-01]', 'codigo': 'EM-IZA-01', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-06-20'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-03-24'}]}, {'categoria': 'ALTO', 'descripcion': 'MAQUINA CORTA CABEZAS [BS-CAB-01] 8010-00282', 'codigo': 'BS-CAB-01', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-08'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-08-22'}]}, {'categoria': 'ALTO', 'descripcion': 'MAQUINA LAVA LIBROS (02) "CUAJOS" ASERAGRO 0033 100 LIBRILLOS HORA [VB-MLV-05]', 'codigo': 'VB-MLV-05', 'intervenciones': [{'frecuencia': 'CUATRIMESTRAL', 'dias_ciclo': 120, 'ultima_fecha': '2026-11-20'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-06-15'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-04-03'}]}, {'categoria': 'ALTO', 'descripcion': 'MAQUINA LAVA LIBROS(01) FRINOX [VB-MLV-02] 8010-00003', 'codigo': 'VB-MLV-02', 'intervenciones': [{'frecuencia': 'CUATRIMESTRAL', 'dias_ciclo': 120, 'ultima_fecha': '2026-09-17'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-10-14'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-04-03'}]}, {'categoria': 'ALTO', 'descripcion': 'MAQUINA LAVA OREJAS GUALDRON [VB-MLV-03] 8010-00187', 'codigo': 'VB-MLV-03', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-10-13'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-04-06'}]}, {'categoria': 'ALTO', 'descripcion': 'MAQUINA LAVAPANZAS (PANDOS) 01 FRINOX 100 PANZAS HORA [VB-MLV-01] 8020-00038', 'codigo': 'VB-MLV-01', 'intervenciones': [{'frecuencia': 'CUATRIMESTRAL', 'dias_ciclo': 120, 'ultima_fecha': '2026-09-28'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-10-14'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-04-03'}]}, {'categoria': 'ALTO', 'descripcion': 'MAQUINA LAVAPANZAS (PANDOS) 02 FRIGOTEC 120 PANZAS POR HORA [VB-MLV-04]', 'codigo': 'VB-MLV-04', 'intervenciones': [{'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-12-22'}]}, {'categoria': 'ALTO', 'descripcion': 'MULTIPLICADOR BOOSTER REGULADOR SMC 230PSI [BS-MUL-02]', 'codigo': 'BS-MUL-02', 'intervenciones': [{'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-10-25'}]}, {'categoria': 'ALTO', 'descripcion': 'PELADORA DE PATAS 1 FROGOTEC 100 UNIDADES- 15 HP [LS-PEL-01] 8010-00280', 'codigo': 'LS-PEL-01', 'intervenciones': [{'frecuencia': 'CUATRIMESTRAL', 'dias_ciclo': 120, 'ultima_fecha': '2026-04-03'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-07-14'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-04-03'}]}, {'categoria': 'ALTO', 'descripcion': 'PELADORA DE PATAS 3 FRIGOTEC 120 UNIDADES 20 HP [LS-PEL-03]', 'codigo': 'LS-PEL-03', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-09-23'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-04-02'}]}, {'categoria': 'ALTO', 'descripcion': 'PISTOLA ATURDIDORA 01 ACCLES Y SHELVOKE 37883 1 CARTUCHO [BS-PIA-01] 8010-00296', 'codigo': 'BS-PIA-01', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-06-01'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-06-01'}]}, {'categoria': 'ALTO', 'descripcion': 'PISTOLA ATURDIDORA CORRALES ACCLES Y SHELVOKE 37527 1 CARTUCHO [CO-PIA-02]', 'codigo': 'CO-PIA-02', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-03-26'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-03-26'}]}, {'categoria': 'ALTO', 'descripcion': 'PISTOLA DE NOQUEO 002 (LOCAL) JARVIS USSS-1 LOCAL 160-190 PSI [BS-PIS-04]', 'codigo': 'BS-PIS-04', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-12-15'}, {'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-12-15'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-07-31'}]}, {'categoria': 'ALTO', 'descripcion': 'PLANTA ELECTRICA DE EMERGENCIA 1 DAEWOO EAYOA700410 750KVA [SU-PDE-01] 8010-00081', 'codigo': 'SU-PDE-01', 'intervenciones': []}, {'categoria': 'ALTO', 'descripcion': 'PLATAFORMA EMERGENCIA 01 SIERRA CANAL [EM-PLA-01]', 'codigo': 'EM-PLA-01', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-12-22'}]}, {'categoria': 'ALTO', 'descripcion': 'PLATAFORMA EMERGENCIA 02 SIERRA PECHO [EM-PLA-02]', 'codigo': 'EM-PLA-02', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-12-22'}]}, {'categoria': 'ALTO', 'descripcion': 'PLATAFORMA HIDRAULICA MUELLE #1 DE SUBPRODUCTO [BS-PHS-01]', 'codigo': 'BS-PHS-01', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-08-18'}]}, {'categoria': 'ALTO', 'descripcion': 'PLATAFORMA NO.04 CUCHILLOS NEUMATICOS S/N MOTOREDUCTOR: 2 680203629606 - 000711 DOBLE [BS-PLA-04] 8020-00008', 'codigo': 'BS-PLA-04', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-06-20'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2013-01-01'}]}, {'categoria': 'ALTO', 'descripcion': 'PLATAFORMA NO.05 LA VUELTA S/N MOTOREDUCTOR: 1 680203629606 - 000211 SENCILLA [BS-PLA-05] 8020-00012', 'codigo': 'BS-PLA-05', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-08-18'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2013-01-01'}]}, {'categoria': 'ALTO', 'descripcion': 'PLATAFORMA NO.06 ANUDADO O MARCACION DE CANALES S/N MOTOREDUCTOR: 1 680203629606 - 001511 SENCILLA [BS-PLA-06] 8020-00009', 'codigo': 'BS-PLA-06', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-19'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-08-11'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2013-01-01'}]}, {'categoria': 'ALTO', 'descripcion': 'PLATAFORMA NO.08- 01 DESOLLADORA S/N MOTOREDUCTOR: 1 680203629606 - 000111 SENCILLA [BS-PLA-08] 8020-00011', 'codigo': 'BS-PLA-08', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-19'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-08-02'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2013-01-01'}]}, {'categoria': 'ALTO', 'descripcion': 'PLATAFORMA NO.08-02 DESOLLADORA S/N MOTOREDUCTOR: 1 680203629606 - 000411 SENCILLA [BS-PLA-08B] 8020-00010', 'codigo': '', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-19'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-08-02'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2013-01-01'}], 'hint': 'PLA-08B'}, {'categoria': 'ALTO', 'descripcion': 'PLATAFORMA NO.09 SIERRA PECHO S/N MOTOREDUCTOR: 1 680203629606 - 00081 DOBLE [BS-PLA-09] 8020-00013', 'codigo': 'BS-PLA-09', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-02-02'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2013-01-01'}]}, {'categoria': 'ALTO', 'descripcion': 'PLATAFORMA NO.10 VISCERAS BLANCAS S/N MOTOREDUCTOR: 1 680203629606 - SENCILLA [BS-PLA-10] 8020-00014', 'codigo': 'BS-PLA-10', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-02-02'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2013-01-01'}]}, {'categoria': 'ALTO', 'descripcion': 'PLATAFORMA NO.11 INSPECCION DE CALCULO SENCILLA [BS-PLA-11]', 'codigo': 'BS-PLA-11', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-12-22'}]}, {'categoria': 'ALTO', 'descripcion': 'PLATAFORMA NO.12 VISCERAS ROJAS S/N MOTOREDUCTOR: 1 680203629606 - 00051 SENCILLA [BS-PLA-12] 8020-00017', 'codigo': 'BS-PLA-12', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-12-22'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2013-01-01'}]}, {'categoria': 'ALTO', 'descripcion': 'PLATAFORMA NO.13 SIERRA CANAL S/N MOTOREDUCTOR: 1 680203629606 - 00061 SENCILLA [BS-PLA-13] 8020-00016', 'codigo': 'BS-PLA-13', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-19'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-08-12'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2013-01-01'}]}, {'categoria': 'ALTO', 'descripcion': 'POLIPASTO LAVADO DE POLEAS KAIXUN [BS-PLP-02]', 'codigo': 'BS-PLP-02', 'intervenciones': [{'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-10-10'}]}, {'categoria': 'ALTO', 'descripcion': 'POLIPASTO PATAS BISONTE 500/1000KG [BS-PLP-04]', 'codigo': 'BS-PLP-04', 'intervenciones': [{'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-05-28'}]}, {'categoria': 'ALTO', 'descripcion': 'POLIPASTO RECIBO EMERGENCIA BISONTE 500/1000 KG [EM-PLP-02]', 'codigo': 'EM-PLP-02', 'intervenciones': []}, {'categoria': 'ALTO', 'descripcion': 'SECADORA DE AIRE COMPRIMIDO KAESER 1239 200 CFM [BS-SAC-01] 8010-00142', 'codigo': 'BS-SAC-01', 'intervenciones': [{'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-04-15'}]}, {'categoria': 'ALTO', 'descripcion': 'SECADORA INDUSTRIAL BYC TECHNOLOGIES 009262 50 LIBRAS [BS-SEC-01]', 'codigo': 'BS-SEC-01', 'intervenciones': [{'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-11-20'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-20'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-11-12'}]}, {'categoria': 'ALTO', 'descripcion': 'SECADORA INDUSTRIAL DANUBE B102144724 550 L [BS-SEC-02]', 'codigo': 'BS-SEC-02', 'intervenciones': [{'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-11-20'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-20'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-01-01'}]}, {'categoria': 'ALTO', 'descripcion': 'SIERRA DE CANALES 001 JARVIS 121203 400-600 CORTES CUERPOS POR CUCHILLA [BS-SIE-04] 8010-00042', 'codigo': 'BS-SIE-04', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-20'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-10-19'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-08-21'}]}, {'categoria': 'ALTO', 'descripcion': 'SIERRA PECHO 001 JARVIS 102712 750 FT/MIN [BS-SIE-03] 8010-00047', 'codigo': 'BS-SIE-03', 'intervenciones': [{'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-10-15'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-10-15'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-06-23'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-12-12'}]}, {'categoria': 'ALTO', 'descripcion': 'SIERRA PECHO 4 KENTMASTER 11041 1 HP [EM-SIE-01] 8010-00097', 'codigo': 'EM-SIE-01', 'intervenciones': [{'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-08-10'}]}, {'categoria': 'ALTO', 'descripcion': 'TANQUE CAÑON CONTENIDO RUMINAL 1 [VB-TAN-01] 8020-00028', 'codigo': 'VB-TAN-01', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2024-01-01'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-08-27'}]}, {'categoria': 'ALTO', 'descripcion': 'TANQUE CAÑON CONTENIDO RUMINAL 2 [VB-TAN-02] 8020-00029', 'codigo': 'VB-TAN-02', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2024-01-01'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2024-01-01'}]}, {'categoria': 'ALTO', 'descripcion': 'TANQUE CAÑON PIELES [BS-TPI-01] 8020-00037', 'codigo': 'BS-TPI-01', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-04-26'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-04-26'}]}, {'categoria': 'ALTO', 'descripcion': 'TRANSFERENCIA MECANICA 1 "MOTOREDUCTOR SEW-EURODRIVE [BS-TRA-01]', 'codigo': 'BS-TRA-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-17'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-08-19'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2013-01-01'}]}, {'categoria': 'ALTO', 'descripcion': 'TRANSFERENCIA MECANICA 2 MOTOREDUCTOR SEW-EURODRIVE [BS-TRA-02]', 'codigo': 'BS-TRA-02', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-17'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-08-18'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2013-01-01'}]}, {'categoria': 'ALTO', 'descripcion': 'UNIDAD POTENCIA 1 HIDRAULICA DESOLLADO PIELADORA [BS-UPO-01] 8010-00146', 'codigo': 'BS-UPO-01', 'intervenciones': [{'frecuencia': 'CUATRIMESTRAL', 'dias_ciclo': 120, 'ultima_fecha': '2026-08-22'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-10-25'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-04-08'}]}, {'categoria': 'ALTO', 'descripcion': 'UNIDAD POTENCIA 2 HIDRAULICA TIJERAS CORTAPATAS MOTOR 15 HP ,132 M [BS-UPO-02] 8010-00145', 'codigo': 'BS-UPO-02', 'intervenciones': [{'frecuencia': 'CUATRIMESTRAL', 'dias_ciclo': 120, 'ultima_fecha': '2026-11-22'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-08-04'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-12-23'}]}, {'categoria': 'ALTO', 'descripcion': 'UNIDAD POTENCIA 3 HIDRAULICA DESCORNADORA MOTOR 3 HP [BS-UPO-03]', 'codigo': 'BS-UPO-03', 'intervenciones': [{'frecuencia': 'CUATRIMESTRAL', 'dias_ciclo': 120, 'ultima_fecha': '2026-11-22'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-07-26'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-07-26'}]}, {'categoria': 'ALTO', 'descripcion': 'UNIDAD POTENCIA 5 HIDRAULICA MAQUINA CORTA CABEZAS', 'codigo': '', 'intervenciones': [{'frecuencia': 'CUATRIMESTRAL', 'dias_ciclo': 120, 'ultima_fecha': '2026-11-08'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-07-29'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-11-23'}], 'hint': 'UPO-05'}, {'categoria': 'MEDIO', 'descripcion': 'DESCORNADORA KENTMASTER 24243 [BS-DES-02]', 'codigo': 'BS-DES-02', 'intervenciones': [{'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-01-28'}]}, {'categoria': 'MEDIO', 'descripcion': 'ESMERIL DE AFILADO DEWALT 2 HP [BS-ESA-01]', 'codigo': 'BS-ESA-01', 'intervenciones': []}, {'categoria': 'MEDIO', 'descripcion': 'EXTRACTOR DE AIRE 1 INICIO DE LINEA AIRMAX 1.5 HP [BS-EXT-01] 8010-00198', 'codigo': 'BS-EXT-01', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2025-06-27'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-02-22'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-04-27'}]}, {'categoria': 'MEDIO', 'descripcion': 'EXTRACTOR DE AIRE 10 DE PATAS AIRMAX 0.5 HP [PA-EXT-10] 8010-00208', 'codigo': 'PA-EXT-10', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2025-06-28'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-02-23'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-04-28'}]}, {'categoria': 'MEDIO', 'descripcion': 'EXTRACTOR DE AIRE 11 DE CABEZAS AIRMAX 0.5 HP [CA-EXT-11] 8010-00209', 'codigo': 'CA-EXT-11', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2025-06-29'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-02-24'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-04-29'}]}, {'categoria': 'MEDIO', 'descripcion': 'EXTRACTOR DE AIRE 12 VISERAS B. AIRMAX 3/4 HP [VB-EXT-12] 8010-00221', 'codigo': 'VB-EXT-12', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2025-06-30'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-02-25'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-04-30'}]}, {'categoria': 'MEDIO', 'descripcion': 'EXTRACTOR DE AIRE 13 VISERAS R. AIRMAX 3/4 HP [VR-EXT-13] 8010-00222', 'codigo': 'VR-EXT-13', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2025-07-01'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-02-26'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-01'}]}, {'categoria': 'MEDIO', 'descripcion': 'EXTRACTOR DE AIRE 14 PASILLO SUBP AIRMAX 3/4 HP [VR-INY-14] 8010-00223', 'codigo': 'VR-INY-14', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2025-07-02'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-02-27'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-02'}]}, {'categoria': 'MEDIO', 'descripcion': 'EXTRACTOR DE AIRE 15 VISCERAS BL. AIRMAX 1.5 HP [VB-EXT-15]', 'codigo': 'VB-EXT-15', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2025-07-03'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-02-28'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-03'}]}, {'categoria': 'MEDIO', 'descripcion': 'EXTRACTOR DE AIRE 2 INICIO DE LINEA AIRMAX 1.5 HP [BS-EXT-02] 8010-00199', 'codigo': 'BS-EXT-02', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2025-07-04'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-01'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-04'}]}, {'categoria': 'MEDIO', 'descripcion': 'EXTRACTOR DE AIRE 3 INICIO DE LINEA AIRMAX 1.5 HP [BS-EXT-03] 8010-00200', 'codigo': 'BS-EXT-03', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2025-07-05'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-02'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-05'}]}, {'categoria': 'MEDIO', 'descripcion': 'EXTRACTOR DE AIRE 4 INICIO DE LINEA AIRMAX 1.5 [BS-EXT-04] 8010-00201', 'codigo': 'BS-EXT-04', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2025-07-06'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-03'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-06'}]}, {'categoria': 'MEDIO', 'descripcion': 'EXTRACTOR DE AIRE 5 LATERAL LINEA AIRMAX 1.5 [BS-EXT-05] 8010-00202', 'codigo': 'BS-EXT-05', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2025-07-07'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-04'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-07'}]}, {'categoria': 'MEDIO', 'descripcion': 'EXTRACTOR DE AIRE 6 LATERAL LINEA AIRMAX 1.5 [BS-EXT-06] 8010-00203', 'codigo': 'BS-EXT-06', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2025-07-08'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-05'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-08'}]}, {'categoria': 'MEDIO', 'descripcion': 'EXTRACTOR DE AIRE 7 SALON MULTIPLE AIRMAX 3/4 HP [BS-EXT-07] 8010-00205', 'codigo': 'BS-EXT-07', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2025-07-09'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-06'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-09'}]}, {'categoria': 'MEDIO', 'descripcion': 'EXTRACTOR DE AIRE 8 BAÑO HOMBRES AIRMAX 3/4 HP [BS-EXT-08] 8010-00206', 'codigo': 'BS-EXT-08', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2025-07-10'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-07'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-10'}]}, {'categoria': 'MEDIO', 'descripcion': 'EXTRACTOR DE AIRE 9 BAÑO MUJERES AIRMAX 3/4 HP [BS-EXT-09] 8010-00207', 'codigo': 'BS-EXT-09', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2025-07-11'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-08'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-11'}]}, {'categoria': 'MEDIO', 'descripcion': 'INYECTOR DE AIRE 1 FIN DE LINEA VAXA 3 HP [BS-INY-01] 8010-00085', 'codigo': 'BS-INY-01', 'intervenciones': [{'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-02-03'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-09'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-12'}]}, {'categoria': 'MEDIO', 'descripcion': 'INYECTOR DE AIRE 10 DE CABEZAS VAXA 2 HP [CA-INY-10] 8010-00195', 'codigo': 'CA-INY-10', 'intervenciones': [{'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-02-04'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-10'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-13'}]}, {'categoria': 'MEDIO', 'descripcion': 'INYECTOR DE AIRE 11 VISERAS B. VAXA 2 HP [VB-INY-11] 8010-00196', 'codigo': 'VB-INY-11', 'intervenciones': [{'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-02-05'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-11'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-14'}]}, {'categoria': 'MEDIO', 'descripcion': 'INYECTOR DE AIRE 12 VISERAS R. VAXA 2 HP [VR-INY-12] 8010-00193', 'codigo': 'VR-INY-12', 'intervenciones': [{'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-02-06'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-12'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-15'}]}, {'categoria': 'MEDIO', 'descripcion': 'INYECTOR DE AIRE 2 FIN DE LINEA VAXA 3 HP [BS-INY-02] 8010-00188', 'codigo': 'BS-INY-02', 'intervenciones': [{'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-02-07'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-13'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-16'}]}, {'categoria': 'MEDIO', 'descripcion': 'INYECTOR DE AIRE 3 FIN DE LINEA VAXA 3 HP [BS-INY-03] 8010-00189', 'codigo': 'BS-INY-03', 'intervenciones': [{'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-02-08'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-14'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-17'}]}, {'categoria': 'MEDIO', 'descripcion': 'INYECTOR DE AIRE 4 FIN DE LINEA VAXA 3 HP [BS-INY-04] 8010-00190', 'codigo': 'BS-INY-04', 'intervenciones': [{'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-02-09'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-15'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-18'}]}, {'categoria': 'MEDIO', 'descripcion': 'INYECTOR DE AIRE 5 LATERAL LINEA VAXA 3 HP [BS-INY-05] 8010-00191', 'codigo': 'BS-INY-05', 'intervenciones': [{'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-02-10'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-16'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-19'}]}, {'categoria': 'MEDIO', 'descripcion': 'INYECTOR DE AIRE 6 LATERAL LINEA VAXA 3 HP [BS-INY-06] 8010-00192', 'codigo': 'BS-INY-06', 'intervenciones': [{'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-02-11'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-17'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-20'}]}, {'categoria': 'MEDIO', 'descripcion': 'INYECTOR DE AIRE 7 VAXA 2 HP [BS-INY-07] 8010-00086', 'codigo': 'BS-INY-07', 'intervenciones': [{'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-02-12'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-18'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-21'}]}, {'categoria': 'MEDIO', 'descripcion': 'INYECTOR DE AIRE 8 VAXA 2 HP [BS-INY-08] 8010-00197', 'codigo': 'BS-INY-08', 'intervenciones': [{'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-02-13'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-19'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-22'}]}, {'categoria': 'MEDIO', 'descripcion': 'INYECTOR DE AIRE 9 DE PATAS VAXA 2 HP [PA-INY-09] 8010-00194', 'codigo': 'PA-INY-09', 'intervenciones': [{'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-02-14'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-03-20'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2023-05-23'}]}, {'categoria': 'BAJO', 'descripcion': 'BOMBA CENTRIGUGA CALDERA 01 WEG 1056286329 4.5 KW; 6HP [ZDC-BOM-01]', 'codigo': 'ZDC-BOM-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-17'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-06-09'}]}, {'categoria': 'BAJO', 'descripcion': 'BOMBA CENTRIGUGA CALDERA 02 WEG 1017851264 4.5KW; 6HP [ZDC-BOM-02]', 'codigo': 'ZDC-BOM-02', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-17'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-05-18'}]}, {'categoria': 'BAJO', 'descripcion': 'BOMBA SANGRE NEUMATICA 001 HUSKY A0215327 150GPM/568MIN [BS-BOM-02]', 'codigo': 'BS-BOM-02', 'intervenciones': [{'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-03-12'}]}, {'categoria': 'BAJO', 'descripcion': 'CALDERA 2 TERMO VAPOR R 022-13 / 100 BHP [BS-CAL-02] 8010-00102', 'codigo': 'BS-CAL-02', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-12-22'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-04-25'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-04-25'}]}, {'categoria': 'BAJO', 'descripcion': 'CORTA PATAS KENMASTER 24469 [BS-COP-04]', 'codigo': 'BS-COP-04', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-22'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-07-08'}]}, {'categoria': 'BAJO', 'descripcion': 'CUCHILLO NEUMATICO 11 KENMASTER 10578 90 PSI (6 BARS) [BS-CUN-11]', 'codigo': 'BS-CUN-11', 'intervenciones': [{'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-03-06'}]}, {'categoria': 'BAJO', 'descripcion': 'CUCHILLO NEUMATICO 7 JARVIS 153172 0.55 HP/ 410 W [BS-CUN-07]', 'codigo': 'BS-CUN-07', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-08-03'}, {'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-08-03'}]}, {'categoria': 'BAJO', 'descripcion': 'IZADO DE BOVINOS SEW S/N MOTOREDUCTOR: 1 589293629605 - 000211 9.2 KW [BS-IZA-O2] 8010-00114', 'codigo': '', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-04-22'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2013-01-01'}], 'hint': 'IZA-O2'}, {'categoria': 'BAJO', 'descripcion': 'LAVABOTAS 1 5 PUESTOS [BS-LVB-01] 8010-00226', 'codigo': 'BS-LVB-01', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2024-04-22'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2024-04-02'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2024-04-02'}]}, {'categoria': 'BAJO', 'descripcion': 'LAVABOTAS 2 5 PUESTOS [VS-LVB-02] 8010-00227', 'codigo': 'VS-LVB-02', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2024-04-22'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2024-04-02'}]}, {'categoria': 'BAJO', 'descripcion': 'LAVADORA INDUSTRIAL DANUBE 19061952 25 KG [BS-LAV-02]', 'codigo': 'BS-LAV-02', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-08-26'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-06-22'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2023-04-10'}]}, {'categoria': 'BAJO', 'descripcion': 'PISTOLA ATURDIDORA 02 ACCLES Y SHELVOKE 3218 1 CARTUCHO .22 [BS-PIA-02]', 'codigo': 'BS-PIA-02', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-09-29'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-06-29'}]}, {'categoria': 'BAJO', 'descripcion': 'PISTOLA DE NOQUEO 001 JARVIS USSS-1 ; 102424 160-190 PSI [BS-PIS-01] 8010-00064', 'codigo': 'BS-PIS-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-04-22'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2024-08-22'}]}, {'categoria': 'BAJO', 'descripcion': 'PISTOLA DE NOQUEO 003 JARVIS USSS-21 ; 9,750,263 -------10,258,051 175-240 PSI [BS-PIS-03]', 'codigo': 'BS-PIS-03', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-03-23'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2023-08-23'}]}, {'categoria': 'BAJO', 'descripcion': 'PLATAFORMA NO.01 SANGRIA 6 PUESTOS [BS-PLA-01]', 'codigo': 'BS-PLA-01', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-18'}]}, {'categoria': 'BAJO', 'descripcion': 'PLATAFORMA NO.02 PRIMERA PATA FIJA DOBLE [BS-PLA-02] 8020-00006', 'codigo': 'BS-PLA-02', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-18'}]}, {'categoria': 'BAJO', 'descripcion': 'PLATAFORMA NO.03 SEGUNDA PATA FIJA DOBLE [BS-PLA-03] 8020-00007', 'codigo': 'BS-PLA-03', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-12-09'}]}, {'categoria': 'BAJO', 'descripcion': 'PLATAFORMA NO.07 DESPEJE FIJA DE CADERA SENCILLA [BS-PLA-07]', 'codigo': 'BS-PLA-07', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-12-09'}]}, {'categoria': 'BAJO', 'descripcion': 'PLATAFORMA NO.14 EXTRACCION MEDULAR O LIMPIEZA POR DEBAJO S/N MOTOREDUCTOR: 1 680203629606 - SENCILLA [BS-PLA-14] 8020-00018', 'codigo': 'BS-PLA-14', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-19'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-02-02'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2013-01-01'}]}, {'categoria': 'BAJO', 'descripcion': 'PLATAFORMA NO.15 INSPECCION VETERINARIA Y SANITARIA S/N MREDUCTOR: 2 680203629606 - 00021 DOBLE [BS-PLA-15] 8020-00019 8020-00015', 'codigo': 'BS-PLA-15', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-19'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-03-24'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2013-01-01'}]}, {'categoria': 'BAJO', 'descripcion': 'PLATAFORMA NO.16 CONTROL CERO SUPERIOR S/N MOTOREDUCTOR: 1 680203629606 - 00091 SENCILLA [BS-PLA-16] 8020-00021', 'codigo': 'BS-PLA-16', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-12-09'}]}, {'categoria': 'BAJO', 'descripcion': 'PLATAFORMA NO.17 CONTROL CERO INFERIOR FIJA SENCILLA [BS-PLA-17] 8020-00022', 'codigo': 'BS-PLA-17', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-12-09'}]}, {'categoria': 'BAJO', 'descripcion': 'PLATAFORMA NO.18 DOBLE LAVADO SUPERIOR S/N MREDUCTOR: 2 680203629606 - 000611 SENCILLA [BS-PLA-18] 8020-00020', 'codigo': 'BS-PLA-18', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-19'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-02-02'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2013-01-01'}]}, {'categoria': 'BAJO', 'descripcion': 'PLATAFORMA NO.19 FIJA APLICACION ACIDO LACTICO FIJA SENCILLA [BS-PLA-19] 8020-00023', 'codigo': 'BS-PLA-19', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-09-24'}]}, {'categoria': 'BAJO', 'descripcion': 'PLATAFORMA NO.20 DECOMISO SENCILLA [BS-PLA-20] 8020-00024', 'codigo': 'BS-PLA-20', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-12-09'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2013-01-01'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2013-01-01'}]}, {'categoria': 'BAJO', 'descripcion': 'POLIPASTO PATAS KAIXUN 999 LB/500 KG [PA-PLP-03]', 'codigo': 'PA-PLP-03', 'intervenciones': [{'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2024-01-25'}]}, {'categoria': 'BAJO', 'descripcion': 'POLIPASTO RECIBO EMERGENCIA KAIXUN [EM-PLP-01]', 'codigo': 'EM-PLP-01', 'intervenciones': [{'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2024-01-25'}]}, {'categoria': 'BAJO', 'descripcion': 'SECADOR BOTAS N0.01 LAMINA INOXIDABLE [BS-SCB-01]', 'codigo': 'BS-SCB-01', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-10-24'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-10-24'}]}, {'categoria': 'BAJO', 'descripcion': 'SECADOR BOTAS N0.02 LAMINA INOXIDABLE [BS-SCB-02]', 'codigo': 'BS-SCB-02', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-10-24'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-10-24'}]}, {'categoria': 'BAJO', 'descripcion': 'SECADOR BOTAS N0.03 LAMINA INOXIDABLE [BS-SCB-03]', 'codigo': 'BS-SCB-03', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-10-24'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-10-24'}]}, {'categoria': 'BAJO', 'descripcion': 'SECADOR BOTAS N0.04 LAMINA INOXIDABLE [BS-SCB-04]', 'codigo': 'BS-SCB-04', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-10-24'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-10-24'}]}, {'categoria': 'BAJO', 'descripcion': 'SECADOR BOTAS N0.05 LAMINA INOXIDABLE [BS-SCB-05]', 'codigo': 'BS-SCB-05', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-10-24'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-10-24'}]}, {'categoria': 'BAJO', 'descripcion': 'SECADOR BOTAS N0.05 LAMINA INOXIDABLE [BS-SCB-06]', 'codigo': 'BS-SCB-06', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-10-24'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-10-24'}]}, {'categoria': 'BAJO', 'descripcion': 'SIERRA DE CANALES 002 JARVIS 121201 400-600 CORTES CUERPOS POR CUCHILLA [BS-SIE-05] 8010-00048', 'codigo': 'BS-SIE-05', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-08-26'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-10-23'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-08-26'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-05-20'}]}, {'categoria': 'BAJO', 'descripcion': 'SIERRA DE CANALES 003 JARVIS 121281 400-600 CORTES CUERPOS POR CUCHILLA [EM-SIE-2] 8010-00049', 'codigo': 'EM-SIE-2', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-12-17'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-07-02'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-06-30'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-06-30'}]}, {'categoria': 'BAJO', 'descripcion': 'SIERRA PECHO 002 JARVIS 103051 750 FT / MIN [BS-SIE-02] 8010-00041', 'codigo': 'BS-SIE-02', 'intervenciones': [{'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-11-16'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-10-05'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-08-14'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-08-14'}]}, {'categoria': 'BAJO', 'descripcion': 'SIERRA PECHO 003 JARVIS 750 FT/MN [BS-SIE-10]', 'codigo': 'BS-SIE-10', 'intervenciones': [{'frecuencia': 'BIMENSUAL', 'dias_ciclo': 60, 'ultima_fecha': '2026-11-12'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-10-05'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-11-12'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-11-12'}]}, {'categoria': 'BAJO', 'descripcion': 'TANQUE PULMON KAESER 11 BAR [BS-TAN-01]', 'codigo': 'BS-TAN-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-12-10'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-11-12'}]}, {'categoria': 'BAJO', 'descripcion': 'UNIDAD POTENCIA 4 HIDRAULICA CONTINGENCIA DESOLLADORA DXN2018082001 15 GPM ; 7.5 HP BS-UPO-]', 'codigo': '', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-11-25'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-11-25'}], 'hint': 'UPO-04'}]

def migrar_lb_excel():
    nombre = "lb_excel_2026_12_22"
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS migraciones (nombre TEXT PRIMARY KEY)")
        cur.execute("SELECT 1 FROM migraciones WHERE nombre=%s", (nombre,))
        if cur.fetchone():
            cur.close(); conn.close(); return
        cur.execute("SELECT id,codigo,descripcion,intervenciones FROM equipos WHERE area_id='LB'")
        existing = cur.fetchall()
        claimed = set()
        def suf(c): return c.split('-',1)[1] if c and '-' in c else None
        pares = []
        pend = []
        for e in LB_EXCEL_2026:
            h = e.get("hint")
            if h:
                c = [q for q in existing if q["id"] not in claimed and (h in (q["codigo"] or "") or h in q["descripcion"])]
                if len(c) == 1:
                    claimed.add(c[0]["id"]); pares.append((e, c[0]))
                else:
                    pares.append((e, None))
            else:
                pend.append(e)
        pend2 = []
        for e in pend:
            c = [q for q in existing if q["id"] not in claimed and e["codigo"] and q["codigo"] == e["codigo"]]
            if len(c) == 1:
                claimed.add(c[0]["id"]); pares.append((e, c[0]))
            else:
                pend2.append(e)
        for e in pend2:
            c = [q for q in existing if q["id"] not in claimed and e["codigo"] and suf(q["codigo"]) == suf(e["codigo"])]
            if len(c) == 1:
                claimed.add(c[0]["id"]); pares.append((e, c[0]))
            else:
                pares.append((e, None))
        for e, q in pares:
            if q:
                viejas = q["intervenciones"] if isinstance(q["intervenciones"], list) else json.loads(q["intervenciones"] or "[]")
                tareas = {i.get("frecuencia"): i.get("tarea") for i in viejas if i.get("tarea")}
                nuevas = []
                for i in e["intervenciones"]:
                    ni = dict(i)
                    if tareas.get(i["frecuencia"]): ni["tarea"] = tareas[i["frecuencia"]]
                    nuevas.append(ni)
                cod = q["codigo"] if (e.get("keep_code") or not e["codigo"]) else e["codigo"]
                cur.execute("UPDATE equipos SET categoria=%s, descripcion=%s, codigo=%s, intervenciones=%s WHERE id=%s",
                    (e["categoria"], e["descripcion"], cod, json.dumps(nuevas), q["id"]))
            else:
                cur.execute("SELECT COALESCE(MAX(id),0)+1 as n FROM equipos")
                nid = cur.fetchone()["n"]
                cur.execute("INSERT INTO equipos (id,area_id,categoria,descripcion,codigo,intervenciones) VALUES (%s,'LB',%s,%s,%s,%s)",
                    (nid, e["categoria"], e["descripcion"], e["codigo"], json.dumps(e["intervenciones"])))
        cur.execute("INSERT INTO migraciones (nombre) VALUES (%s)", (nombre,))
        conn.commit()
        cur.close(); conn.close()
    except Exception as ex:
        print("migrar_lb_excel error:", ex)

DS_EXCEL_2026 = [{'categoria': 'ALTO', 'descripcion': 'BANDA TRANSPORTADORA 01 PRINCIPAL GM STEEL 16.9 METROS [DS-BND-01]', 'codigo': 'DS-BND-01', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-07-01'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-03'}]}, {'categoria': 'ALTO', 'descripcion': 'BANDA TRANSPORTADORA 03 CEBO GM STEEL 10,15 METROS [DS-BND-03]', 'codigo': 'DS-BND-03', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-07-01'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-03'}]}, {'categoria': 'ALTO', 'descripcion': 'BANDA TRANSPORTADORA 04 CEBO GM STEEL 9,7 METROS [DS-BND-04]', 'codigo': 'DS-BND-04', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-07-01'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-03'}]}, {'categoria': 'ALTO', 'descripcion': 'BANDA TRANSPORTADORA 05 CEBO GM STEEL 10,15 METROS [DS-BND-05]', 'codigo': 'DS-BND-05', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-07-03'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-05'}]}, {'categoria': 'ALTO', 'descripcion': 'BANDA TRANSPORTADORA 06 CEBO GM STEEL 9.7 METROS [DS-BND-06]', 'codigo': 'DS-BND-06', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-07-03'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-05'}]}, {'categoria': 'ALTO', 'descripcion': 'BANDA TRANSPORTADORA 12 HUESO GM STEEL 7,6 METROS [DS-BND-13]', 'codigo': 'DS-BND-13', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-07-03'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-05'}]}, {'categoria': 'ALTO', 'descripcion': 'BANDA TRANSPORTADORA 18 VIDEO JET GM STEEL 2,1 METROS [DS-BND-16]', 'codigo': 'DS-BND-16', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-07-06'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-08'}]}, {'categoria': 'ALTO', 'descripcion': 'BANDA TRANSPORTADORA 19 SALIDA TERMOFORMADORA GM STEEL 2,45 METROS [DS-BND-17]', 'codigo': 'DS-BND-17', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-07-06'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-08'}]}, {'categoria': 'ALTO', 'descripcion': 'CADENA TRANSMISION GM STELL CONTINUO EN MEDIAS CANALES [DS-GSM-01]', 'codigo': 'DS-GSM-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-08'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-10'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2024-12-01'}]}, {'categoria': 'ALTO', 'descripcion': 'CALDERA 15 BHP PIRUTUBOLAR VERTICAL TERMALTEC 1-64 2KW/H / 80 BHP [DS-CAL-01]', 'codigo': 'DS-CAL-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-10'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-12'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2024-12-03'}]}, {'categoria': 'ALTO', 'descripcion': 'COMPRESOR KAESER 3 KAESER COMPRESORS SK15 - 1201 * 6509369* 125PSI [DS-COM-03]', 'codigo': 'DS-COM-03', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-10-06'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-10-06'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-10-06'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2026-10-06'}]}, {'categoria': 'ALTO', 'descripcion': 'EMPACADORA AL VACIO - CRYOVAC 630 A 1000 M3/H [DS-EMP-01]', 'codigo': 'DS-EMP-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-15', 'tarea': 'Componentes: BOMBA + MOTOR GENERAL (15/11/2026); MOTOR ELÉCTRICO BALDOR (17/11/2026); TRANSMISIÓN (CORREAS / ACOPLE) (19/11/2026)'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-14', 'tarea': 'Componentes: FILTROS DE ADMISIÓN (14/01/2026); SISTEMA DE VACÍO (MANGUERAS Y CONEXIONES) (16/01/2026); MOTOR ELÉCTRICO BALDOR (17/01/2026); BOMBA DE VACÍO BUSCH (18/01/2026)'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-12-17', 'tarea': 'Componentes: BOMBA DE VACÍO BUSCH (17/12/2025); EQUIPO COMPLETO (19/12/2025)'}]}, {'categoria': 'ALTO', 'descripcion': 'FORMADORA HAMBURGUESAS DEIGHTON R 2200/19/05/120 2200 UNIDADES /HORA [DS-FHA-01]', 'codigo': 'DS-FHA-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-10-07'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-02-07'}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730, 'ultima_fecha': '2024-02-07'}]}, {'categoria': 'ALTO', 'descripcion': 'MOLINO BRAHER 491.289 5.5 HP [DES-MO-01]', 'codigo': 'DES-MO-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-11'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-05-13'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-05-15'}]}, {'categoria': 'ALTO', 'descripcion': 'MOLINO BRAHER 499.095 10 HP 1500 KILOS/HORA [DES-MO-02]', 'codigo': 'DES-MO-02', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-13'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-05-15'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-05-17'}]}, {'categoria': 'ALTO', 'descripcion': 'PLANTA ELECTRICA DE EMERGENCIA 2 DAEWOO EAYOA700411 750 KVA [SU-PDE-02] 8010-00082', 'codigo': 'SU-PDE-02', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-15'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-05-17'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-05-19'}]}, {'categoria': 'ALTO', 'descripcion': 'PLANTA ELECTRICA DE EMERGENCIA CUMMINS DESPOSTE CUMMINS POWER GENERATION H17K235652 500 KVA [DS-PDE-01]', 'codigo': 'DS-PDE-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-17'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-05-19'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-05-21'}]}, {'categoria': 'ALTO', 'descripcion': 'SECADOR AIRE COMPRIMIDO KRYOSEC TCH 27 KAESER 1222 1430 POTENCIA [DS-SAC-02]', 'codigo': 'DS-SAC-02', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-02'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-05-02'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-05-04'}]}, {'categoria': 'ALTO', 'descripcion': 'SIERRA CIRCULAR 04 JARVIS JARVIS 174419 1700 W [DS-SIE-02]', 'codigo': 'DS-SIE-02', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-23'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-21'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-01-19'}]}, {'categoria': 'ALTO', 'descripcion': 'SIERRA SIN FIN BIRO 54051 [DS-SIF-02]', 'codigo': 'DS-SIF-02', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-25'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-23'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-01-21'}]}, {'categoria': 'ALTO', 'descripcion': 'SIERRA SIN FIN ( C.I TALSA) C.I TALSA 392.708 2014 2 HP [DS-SIF-01]', 'codigo': 'DS-SIF-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-27'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-25'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-01-23'}]}, {'categoria': 'ALTO', 'descripcion': 'TERMOENCOGIDO CRYOVAC 9107506RE54 STE98-800 [DS-TER-01]', 'codigo': 'DS-TER-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-29'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-05-27'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-25'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-01-23'}]}, {'categoria': 'ALTO', 'descripcion': 'TERMOFORMADORA MULTIVAC 293798 [DS-TRF-01]', 'codigo': 'DS-TRF-01', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-06-30'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-06-30'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-06-30'}]}, {'categoria': 'ALTO', 'descripcion': 'VIDEO JET VIDEO JET 1435029C22ZH 1 PH 120W [DS-VJE-01]', 'codigo': 'DS-VJE-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-04-16'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-04-16'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-04-16', 'tarea': 'Cambio de modulo cada año o al cumplirse las 5000 h'}]}, {'categoria': 'ALTO', 'descripcion': 'BANDA TRANSPORTADORA 11 GM STEEL 7,7 METROS [DS-BND-11]', 'codigo': 'DS-BND-11', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-07-06'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-08'}]}, {'categoria': 'ALTO', 'descripcion': 'BANDA TRANSPORTADORA 11A GM STEEL 4,6 METROS [DS-BND-12]', 'codigo': 'DS-BND-12', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-07-08'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-10'}]}, {'categoria': 'ALTO', 'descripcion': 'BANDA TRANSPORTADORA 14 HUESO GM STEEL 7,6 METROS [DS-BND-14]', 'codigo': 'DS-BND-14', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-07-08'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-10'}]}, {'categoria': 'ALTO', 'descripcion': 'BANDA TRANSPORTADORA 17 GM STEEL 10,4 METROS [DS-BND-15]', 'codigo': 'DS-BND-15', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-07-08'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-10'}]}, {'categoria': 'ALTO', 'descripcion': 'BANDA TRANSPORTADORA 25 GM STEEL 2.3 METROS [DS-BND-18]', 'codigo': 'DS-BND-18', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-07-10'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-12'}]}, {'categoria': 'ALTO', 'descripcion': 'BANDA TRANSPORTADORA 26 GM STEEL 2,2 METROS [DS-BND-19]', 'codigo': 'DS-BND-19', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-07-10'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-12'}]}, {'categoria': 'ALTO', 'descripcion': 'SIERRA CIRCULAR 03 JARVIS 115166 1700W [DS-SIE-01]', 'codigo': 'DS-SIE-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-25'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-23'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-01-21'}]}, {'categoria': 'MEDIO', 'descripcion': 'EMPACADORA AL VACIO HENKELMAN HOP50183064 [DS-EMP-02]', 'codigo': 'DS-EMP-02', 'intervenciones': []}, {'categoria': 'MEDIO', 'descripcion': 'DESCADERADORA BONING MACHINE 0,63KW [DS-DES-01]', 'codigo': 'DS-DES-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-12', 'tarea': 'Mantenimiento general del motorreductor'}]}, {'categoria': 'MEDIO', 'descripcion': 'TANQUE DE TERMOENCOJIDO WEBOMATIC A 70 ZC133 [DS-TER-02]', 'codigo': 'DS-TER-02', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-29'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-25'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-01-23'}]}, {'categoria': 'MEDIO', 'descripcion': 'INYECTOR DE SALMUERA (PÖKELINJEKTOR / BRINE INJECTOR)', 'codigo': '', 'intervenciones': []}, {'categoria': 'MEDIO', 'descripcion': 'BASCULA DE PLATAFORMA KILOGRAMOS [DS-BAS-04]', 'codigo': 'DS-BAS-04', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-10-03'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-05'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-01-03'}]}, {'categoria': 'MEDIO', 'descripcion': 'BASCULA DE PLATAFORMA KILOGRAMOS [DS-BAS-07]', 'codigo': 'DS-BAS-07', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-10-05'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-07'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-01-05'}]}, {'categoria': 'MEDIO', 'descripcion': 'BASCULA DE PLATAFORMA KILOGRAMOS [DS-BAS-02]', 'codigo': 'DS-BAS-02', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-10-07'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-09'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-01-07'}]}, {'categoria': 'MEDIO', 'descripcion': 'BANDA TRANSPORTADORA 07 CEBO GM STEEL 10,15 METROS [DS-BND-07]', 'codigo': 'DS-BND-07', 'intervenciones': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-07-13'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-15'}]}, {'categoria': 'BAJO', 'descripcion': 'ESTIBADOR HIDRAULICO 3 TONELADAS [DS-EST-01]', 'codigo': 'DS-EST-01', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-15'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-01-15'}]}, {'categoria': 'BAJO', 'descripcion': 'ESTIBADOR HIDRAULICO 3 TONELADS [DS-EST-02]', 'codigo': 'DS-EST-02', 'intervenciones': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-17'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2025-01-17'}]}, {'categoria': 'BAJO', 'descripcion': 'SECADOR BOTAS NO.06 LAMINA INOXIDABLE [DS-SCB-01]', 'codigo': 'DS-SCB-01', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-17'}]}, {'categoria': 'BAJO', 'descripcion': 'SECADOR BOTAS NO.07 LAMINA INOXIDABLE [DS-SCB-02]', 'codigo': 'DS-SCB-02', 'intervenciones': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-01-19'}]}]

def migrar_ds_excel():
    nombre = "ds_excel_2026_12_28"
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS migraciones (nombre TEXT PRIMARY KEY)")
        cur.execute("SELECT 1 FROM migraciones WHERE nombre=%s", (nombre,))
        if cur.fetchone():
            cur.close(); conn.close(); return
        cur.execute("SELECT id,codigo,descripcion,intervenciones FROM equipos WHERE area_id='DS'")
        existing = cur.fetchall()
        for e in DS_EXCEL_2026:
            if e["codigo"]:
                q = next((x for x in existing if x["codigo"] == e["codigo"]), None)
            else:
                q = next((x for x in existing if not x["codigo"] and x["descripcion"].startswith(e["descripcion"][:20])), None)
            if q:
                if not e["intervenciones"]: continue
                viejas = q["intervenciones"] if isinstance(q["intervenciones"], list) else json.loads(q["intervenciones"] or "[]")
                nuevas = {i["frecuencia"]: dict(i) for i in e["intervenciones"]}
                for v in viejas:
                    f = v.get("frecuencia")
                    if f in nuevas:
                        if v.get("tarea") and not nuevas[f].get("tarea"): nuevas[f]["tarea"] = v["tarea"]
                    else:
                        nuevas[f] = v
                cur.execute("UPDATE equipos SET intervenciones=%s WHERE id=%s", (json.dumps(list(nuevas.values())), q["id"]))
            else:
                cur.execute("SELECT COALESCE(MAX(id),0)+1 as n FROM equipos")
                nid = cur.fetchone()["n"]
                cur.execute("INSERT INTO equipos (id,area_id,categoria,descripcion,codigo,intervenciones) VALUES (%s,'DS',%s,%s,%s,%s)",
                    (nid, e["categoria"], e["descripcion"], e["codigo"], json.dumps(e["intervenciones"])))
        cur.execute("INSERT INTO migraciones (nombre) VALUES (%s)", (nombre,))
        conn.commit(); cur.close(); conn.close()
    except Exception as ex:
        print("migrar_ds_excel error:", ex)

LOG_EXCEL_2026 = [{'apps': ['BOMBA CENTRIFUGA GLICOL PREDOLLO 11/2" [DS-BOM-01]'], 'codigo': 'LO-BOM-01', 'descripcion': 'BOMBA CENTRIFUGA GLICOL PREDOLLO 11/2" [LO-BOM-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['BOMBA CENTRIFUGA GLICOL PREDOLLO 11/2" [DS-BOM-02]'], 'codigo': 'LO-BOM-02', 'descripcion': 'BOMBA CENTRIFUGA GLICOL PREDOLLO 11/2" [LO-BOM-02]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['BOMBA DE ENFRIAMIENTO DE COMPRESORES 1 PREDOLLO 1 HP'], 'codigo': 'LO-BEC-01', 'descripcion': 'BOMBA DE ENFRIAMIENTO DE COMPRESORES 1 PREDOLLO 1 HP [LO-BEC-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['BOMBA DE ENFRIAMIENTO DE COMPRESORES 2 PREDOLLO 1 HP'], 'codigo': 'LO-BEC-02', 'descripcion': 'BOMBA DE ENFRIAMIENTO DE COMPRESORES 2 PREDOLLO 1 HP [LO-BEC-02]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['BOMBA DE ENFRIAMIENTO DE COMPRESORES 3 PREDOLLO 1 HP'], 'codigo': 'LO-BEC-03', 'descripcion': 'BOMBA DE ENFRIAMIENTO DE COMPRESORES 3 PREDOLLO 1 HP [LO-BEC-03]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['BOMBA DE ENFRIAMIENTO DE COMPRESORES 4 PREDOLLO 1 HP'], 'codigo': 'LO-BEC-04', 'descripcion': 'BOMBA DE ENFRIAMIENTO DE COMPRESORES 4 PREDOLLO 1 HP [LO-BEC-04]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['BOMBA RECIRCULADORA DE AMONIACO 1 OREO [RE-BRA-01] 8010-00027'], 'codigo': 'LO-BRA-01', 'descripcion': 'BOMBA RECIRCULADORA DE AMONIACO 1  OREO [LO-BRA-01] 8010-00027', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['BOMBA RECIRCULADORA DE AMONIACO 2 OREO [RE-BRA-02] 8010-00028'], 'codigo': 'LO-BRA-02', 'descripcion': 'BOMBA RECIRCULADORA DE AMONIACO 2 OREO [LO-BRA-02] 8010-00028', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['BOMBA RECIRCULADORA DE AMONIACO 3 CAVAS [RE-BRA-03] 8010-00029'], 'codigo': 'LO-BRA-03', 'descripcion': 'BOMBA RECIRCULADORA DE AMONIACO 3 CAVAS [LO-BRA-03] 8010-00029', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['BOMBA RECIRCULADORA DE AMONIACO 4 CAVAS (GARANTIA) [RE-BRA-04] 8010-00030'], 'codigo': 'LO-BRA-04', 'descripcion': 'BOMBA RECIRCULADORA DE AMONIACO 4 CAVAS (GARANTIA) [LO-BRA-04] 8010-00030', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['BOMBA RECIRCULADORA DE AMONIACO 5 CAVAS 5-7 WITT 5.40 M³/H [RE-BRA-05]'], 'codigo': 'LO-BRA-05', 'descripcion': 'BOMBA RECIRCULADORA DE AMONIACO 5 CAVAS 5-7 WITT 5.40 M³/H [LO-BRA-05]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['BOMBA RECIRCULADORA DE AMONIACO 6 CAVAS 5-7 WITT 5.40 M³/H [RE-BRA-06]'], 'codigo': 'LO-BRA-06', 'descripcion': 'BOMBA RECIRCULADORA DE AMONIACO 6 CAVAS 5-7 WITT 5.40 M³/H [LO-BRA-06]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['COMPRESOR DE MONOTORNILLO VILTER 984 M3/H [RE-COMR-01] 8010-00004'], 'codigo': 'LO-COMR-01', 'descripcion': 'COMPRESOR DE MONOTORNILLO VILTER 984 M3/H [LO-COMR-01] 8010-00004', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['COMPRESOR RECIPROCANTE 01 VILTER 82862 85 M3/H [RE-COMR-02] 8010-00005'], 'codigo': 'LO-COMR-02', 'descripcion': 'COMPRESOR RECIPROCANTE 01 VILTER 82862 85 M3/H [LO-COMR-02] 8010-00005', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['COMPRESOR RECIPROCANTE 02 VILTER 84505 150HP [DS-COMR-03]'], 'codigo': 'LO-COMR-03', 'descripcion': 'COMPRESOR RECIPROCANTE 02 VILTER 84505 150HP [LO-COMR-03]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['COMPRESOR RECIPROCANTE 03 VILTER 123,8 TR ;150 HP;1750 RPM [RE-COMR-04]'], 'codigo': 'LO-COMR-04', 'descripcion': 'COMPRESOR RECIPROCANTE 03 VILTER 123,8 TR ;150 HP;1750 RPM [LO-COMR-04]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730}]}, {'apps': ['CONDENSADOR EVAPORATIVO 1 BAUER 17085761 1.85 MPA MOTOR 440V [RE-CON-02]'], 'codigo': 'LO-CON-02', 'descripcion': 'CONDENSADOR EVAPORATIVO 1 BAUER 17085761 1.85 MPA MOTOR 440V [LO-CON-02]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730}]}, {'apps': ['CONDENSADOR EVAPORATIVO 2 BAUER 300 PSIG ;200 TR [RE-CON-03]'], 'codigo': 'LO-CON-03', 'descripcion': 'CONDENSADOR EVAPORATIVO 2 BAUER 300 PSIG ;200 TR [LO-CON-03]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730}]}, {'apps': ['INTERCAMBIADOR TIPO PLACA AMONIACO SONDEX 55 TR [DS-INT-01]'], 'codigo': 'LO-INT-01', 'descripcion': 'INTERCAMBIADOR TIPO PLACA AMONIACO SONDEX 55 TR [LO-INT-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}, {'frecuencia': 'BIANUAL', 'dias_ciclo': 730}]}, {'apps': ['PUERTAS SECCIONALES MUELLE BODEGA ALMACEN METECNO 8 SECCIONAL [DS-PUS-09]'], 'codigo': 'LO-PUS-09', 'descripcion': 'PUERTAS SECCIONALES MUELLE BODEGA ALMACEN METECNO 8 SECCIONAL [LO-PUS-09]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['PUERTAS SECCIONALES MUELLE CANALES 1 METECNO 5 SECCIONES [CA-PUS-01]'], 'codigo': 'LO-PUS-01', 'descripcion': 'PUERTAS SECCIONALES MUELLE CANALES 1 METECNO 5 SECCIONES [LO-PUS-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['PUERTAS SECCIONALES MUELLE CANALES 2 METECNO 5 SECCIONES [CA-PUS-02]'], 'codigo': 'LO-PUS-02', 'descripcion': 'PUERTAS SECCIONALES MUELLE CANALES 2 METECNO 5 SECCIONES [LO-PUS-02]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-11-18'}]}, {'apps': ['PUERTAS SECCIONALES MUELLE CANALES 3 METECNO 5 SECCIONES [CA-PUS-03]'], 'codigo': 'LO-PUS-03', 'descripcion': 'PUERTAS SECCIONALES MUELLE CANALES 3 METECNO 5 SECCIONES [LO-PUS-03]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['PUERTAS SECCIONALES MUELLE CANALES 4 METECNO 5 SECCIONES [CA-PUS-04]'], 'codigo': 'LO-PUS-04', 'descripcion': 'PUERTAS SECCIONALES MUELLE CANALES 4 METECNO 5 SECCIONES [LO-PUS-04]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['PUERTAS SECCIONALES MUELLE CANALES 5 METECNO 8 SECCIONAL [DS-PUS-05]'], 'codigo': 'LO-PUS-05', 'descripcion': 'PUERTAS SECCIONALES MUELLE CANALES 5 METECNO 8 SECCIONAL [LO-PUS-05]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['PUERTAS SECCIONALES MUELLE CANALES 6 METECNO 8 SECCIONAL [DS-PUS-06]'], 'codigo': 'LO-PUS-06', 'descripcion': 'PUERTAS SECCIONALES MUELLE CANALES 6 METECNO 8 SECCIONAL [LO-PUS-06]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-11-18'}]}, {'apps': ['PUERTAS SECCIONALES MUELLE CANALES 7 METECNO 8 SECCIONAL [DS-PUS-07]'], 'codigo': 'LO-PUS-07', 'descripcion': 'PUERTAS SECCIONALES MUELLE CANALES 7 METECNO 8 SECCIONAL [LO-PUS-07]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-11-18'}]}, {'apps': ['PUERTAS SECCIONALES MUELLE CAVA #12 METECNO 8 SECCIONAL [DS-PUS-11]'], 'codigo': 'LO-PUS-11', 'descripcion': 'PUERTAS SECCIONALES MUELLE CAVA #12 METECNO 8 SECCIONAL [LO-PUS-11]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['PUERTAS SECCIONALES MUELLE HUESO METECNO 8 SECCIONES [DS-PUS-08]'], 'codigo': 'LO-PUS-08', 'descripcion': 'PUERTAS SECCIONALES MUELLE HUESO METECNO 8 SECCIONES [LO-PUS-08]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['PUERTAS SECCIONALES MUELLE PICKING METECNO 8 SECCIONAL [DS-PUS-10]'], 'codigo': 'LO-PUS-10', 'descripcion': 'PUERTAS SECCIONALES MUELLE PICKING METECNO 8 SECCIONAL [LO-PUS-10]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 1 METECNO 4 SECCIONES [VS-PUS-01]'], 'codigo': 'LO-PUS-01', 'descripcion': 'PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 1 METECNO 4 SECCIONES [LO-PUS-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 2 METECNO 4 SECCIONES [VS-PUS-02]'], 'codigo': 'LO-PUS-02', 'descripcion': 'PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 2 METECNO 4 SECCIONES [LO-PUS-02]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-11-18'}]}, {'apps': ['PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 3 METECNO 4 SECCIONES [VS-PUS-03]'], 'codigo': 'LO-PUS-03', 'descripcion': 'PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 3 METECNO 4 SECCIONES [LO-PUS-03]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180, 'ultima_fecha': '2026-11-18'}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365, 'ultima_fecha': '2026-11-18'}]}, {'apps': ['PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 4 METECNO 4 SECCIONES [VS-PUS-04]'], 'codigo': 'LO-PUS-04', 'descripcion': 'PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 4 METECNO 4 SECCIONES [LO-PUS-04]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['REFRIGERACION CAVA 1 EVAPORADOR 1 KRACK 1/2 HP [RE-EVA-05] 8010-00007'], 'codigo': 'LO-EVA-05', 'descripcion': 'REFRIGERACION CAVA  1 EVAPORADOR 1 KRACK 1/2 HP [LO-EVA-05] 8010-00007', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA 1 EVAPORADOR 2 KRACK 1/2 HP [RE-EVA-06] 8010-00008'], 'codigo': 'LO-EVA-06', 'descripcion': 'REFRIGERACION CAVA  1 EVAPORADOR 2 KRACK 1/2 HP [LO-EVA-06] 8010-00008', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA 2 EVAPORADOR 1 KRACK 22 TR - TEM EVAP 22 °F- [RE-EVA-07] 8010-00009'], 'codigo': 'LO-EVA-07', 'descripcion': 'REFRIGERACION CAVA  2 EVAPORADOR 1 KRACK 22 TR - TEM EVAP 22 °F- [LO-EVA-07] 8010-00009', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA 2 EVAPORADOR 2 KRACK 1/2 HP [RE-EVA-08] 8010-00010'], 'codigo': 'LO-EVA-08', 'descripcion': 'REFRIGERACION CAVA  2 EVAPORADOR 2 KRACK 1/2 HP [LO-EVA-08] 8010-00010', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA 3 EVAPORADOR 1 KRACK 1/2 HP [RE-EVA-09] 8010-00011'], 'codigo': 'LO-EVA-09', 'descripcion': 'REFRIGERACION CAVA  3 EVAPORADOR 1 KRACK 1/2 HP [LO-EVA-09] 8010-00011', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA 3 EVAPORADOR 2 KRACK 22 TR - 22°F [RE-EVA-10] 8010-00012'], 'codigo': 'LO-EVA-10', 'descripcion': 'REFRIGERACION CAVA  3 EVAPORADOR 2 KRACK 22 TR - 22°F [LO-EVA-10] 8010-00012', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA 4 EVAPORADOR 1 KRACK 1/2 HP [RE-EVA-11] 8010-00013'], 'codigo': 'LO-EVA-11', 'descripcion': 'REFRIGERACION CAVA  4 EVAPORADOR 1 KRACK 1/2 HP [LO-EVA-11] 8010-00013', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA 4 EVAPORADOR 2 KRACK 22 TR - 22 °F [RE-EVA-12] 8010-00014'], 'codigo': 'LO-EVA-12', 'descripcion': 'REFRIGERACION CAVA  4 EVAPORADOR 2 KRACK 22 TR - 22 °F [LO-EVA-12] 8010-00014', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA 5 CON 4 EVAPORADORES CABERO (A21-ES-2801-01-1-4) Y (A21-ES-2801-01-5-8) 38 TR- 169 BOBIBNOS DE 250 KG C/U DE 40 °C A 7°C [RE-EVA-20]'], 'codigo': 'LO-EVA-20', 'descripcion': 'REFRIGERACION CAVA  5 CON 4 EVAPORADORES CABERO (A21-ES-2801-01-1-4) Y (A21-ES-2801-01-5-8) 38 TR- 169 BOBIBNOS DE 250 KG C/U DE 40 °C A 7°C [LO-EVA-20]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA 6A CON 4 EVAPORADORES CABERO (A21-ES-2801-02-1-4) Y (A21-ES-2801-02-5-8) 22 TR - 84 BOBIBNOS DE 250 KG C/U DE 40 °C A 7°C [RE-EVA-22]'], 'codigo': 'LO-EVA-22', 'descripcion': 'REFRIGERACION CAVA  6A CON 4 EVAPORADORES CABERO (A21-ES-2801-02-1-4)  Y (A21-ES-2801-02-5-8) 22 TR - 84 BOBIBNOS DE 250 KG C/U DE 40 °C A 7°C [LO-EVA-22]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA 6B CON 4 EVAPORADORES CABERO (A21-ES-2801-02-1-4) Y (A21-ES-2801-02-5-8) 22 TR - 84 BOBIBNOS DE 250 KG C/U DE 40°C A 7°C [RE-EVA-24]'], 'codigo': 'LO-EVA-24', 'descripcion': 'REFRIGERACION CAVA  6B CON 4 EVAPORADORES CABERO (A21-ES-2801-02-1-4) Y (A21-ES-2801-02-5-8) 22 TR - 84 BOBIBNOS DE 250 KG C/U DE 40°C A 7°C [LO-EVA-24]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA 7 CON 4 EVAPORADORES CABERO (A21-ES-2801-01-1-4) Y (A21-ES-2801-01-5-8) 36 TR - 147 BOBIBNOS DE 250 KG C/U DE 40 °C A 7°C [RE-EVA-26]'], 'codigo': 'LO-EVA-26', 'descripcion': 'REFRIGERACION CAVA  7 CON 4 EVAPORADORES CABERO (A21-ES-2801-01-1-4) Y (A21-ES-2801-01-5-8) 36 TR - 147 BOBIBNOS DE 250 KG C/U DE 40 °C A 7°C [LO-EVA-26]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA 8 CON DOS EQUIPOS CABERO 28.2 KW C/U CON EVAPORACION A -4 °C [DS-CAV-08]'], 'codigo': 'LO-CAV-08', 'descripcion': 'REFRIGERACION CAVA  8 CON DOS EQUIPOS CABERO 28.2 KW C/U CON EVAPORACION A -4 °C [LO-CAV-08]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA 9 CON DOS EQUIPOS CABERO 28.2KW C/U CON EVAPORADOR -4°C [DS-CAV-09]'], 'codigo': 'LO-CAV-09', 'descripcion': 'REFRIGERACION CAVA  9 CON DOS EQUIPOS CABERO 28.2KW C/U CON EVAPORADOR -4°C [LO-CAV-09]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA 10 CON 2 EQUIPOS CABERO 28.2KW C/U CON EVAPORADOR -4°C [DS-CAV-10]'], 'codigo': 'LO-CAV-10', 'descripcion': 'REFRIGERACION CAVA 10 CON 2 EQUIPOS CABERO 28.2KW C/U CON EVAPORADOR -4°C [LO-CAV-10]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA DE PATAS Y CABEZAS EVAPORADOR KRACK 1/3 HP [RE-EVA-19] 8010-00019'], 'codigo': 'LO-EVA-19', 'descripcion': 'REFRIGERACION CAVA DE PATAS Y CABEZAS EVAPORADOR KRACK 1/3 HP [LO-EVA-19] 8010-00019', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA DE RETENIDOS EVAPORADOR KRACK 1/3 HP [RE-EVA-17] 8010-00021'], 'codigo': 'LO-EVA-17', 'descripcion': 'REFRIGERACION CAVA DE RETENIDOS EVAPORADOR KRACK 1/3 HP [LO-EVA-17] 8010-00021', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA DE VISCERAS BLANCAS EVAPORADOR KRACK 8 TR- [RE-EVA-18] 8010-00020'], 'codigo': 'LO-EVA-18', 'descripcion': 'REFRIGERACION CAVA DE VISCERAS BLANCAS EVAPORADOR KRACK 8 TR- [LO-EVA-18] 8010-00020', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA OREO EVAPORADOR 1 KRACK 2 HP [RE-EVA-01] 8010-00015'], 'codigo': 'LO-EVA-01', 'descripcion': 'REFRIGERACION CAVA OREO EVAPORADOR 1 KRACK 2 HP [LO-EVA-01] 8010-00015', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA OREO EVAPORADOR 2 KRACK 2 HP [RE-EVA-02] 8010-00016'], 'codigo': 'LO-EVA-02', 'descripcion': 'REFRIGERACION CAVA OREO EVAPORADOR 2 KRACK 2 HP [LO-EVA-02] 8010-00016', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA OREO EVAPORADOR 3 KRACK 2 HP [RE-EVA-03] 8010-00017'], 'codigo': 'LO-EVA-03', 'descripcion': 'REFRIGERACION CAVA OREO EVAPORADOR 3 KRACK 2 HP [LO-EVA-03] 8010-00017', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION CAVA OREO EVAPORADOR 4 KRACK 2 HP [RE-EVA-04] 8010-00018'], 'codigo': 'LO-EVA-04', 'descripcion': 'REFRIGERACION CAVA OREO EVAPORADOR 4 KRACK 2 HP [LO-EVA-04] 8010-00018', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION FREON CAVA 12 EVAPORADOR 1 BAUER FMA400C44A 3.8 TR [DS-CAV-12]'], 'codigo': 'LO-CAV-12', 'descripcion': 'REFRIGERACION FREON CAVA 12 EVAPORADOR 1 BAUER FMA400C44A 3.8 TR [LO-CAV-12]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION FREON CAVA 12 EVAPORADOR 2 BAUER 3.8 TR [DS-CAV-13]'], 'codigo': 'LO-CAV-13', 'descripcion': 'REFRIGERACION FREON CAVA 12 EVAPORADOR 2 BAUER 3.8 TR [LO-CAV-13]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION FREON CAVA DE ACONDICIONAMIENTO DE VISCERAS HISPANIA EVAPORADOR 1- 24.75 KW [RE-EVA-28]'], 'codigo': 'LO-EVA-28', 'descripcion': 'REFRIGERACION FREON CAVA DE ACONDICIONAMIENTO DE VISCERAS HISPANIA 24.75 KW [LO-EVA-28]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION FREON CAVA DE LENGUAS VISCERAS#3 COPELAND SCROLL 17CA2564D 23.84 METROS CUBICOS/ HORA [VS-CAV-02]'], 'codigo': 'LO-CAV-02', 'descripcion': 'REFRIGERACION FREON CAVA DE LENGUAS VISCERAS#3 COPELAND SCROLL 17CA2564D 23.84 METROS CUBICOS/ HORA [LO-CAV-02]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION FREON CAVA DE PRODUCTOS NO COMESTIBLES DANFOSS GD1007489195 16.5L [NC-CAV-01]'], 'codigo': 'LO-CAV-01', 'descripcion': 'REFRIGERACION FREON CAVA DE PRODUCTOS NO COMESTIBLES DANFOSS GD1007489195 16.5L [LO-CAV-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION FREON CAVA DE RECEPCION DE VISCERAS ROJAS HISPANIA 24.75 KW [RE-EVA-29]'], 'codigo': 'LO-EVA-29', 'descripcion': 'REFRIGERACION FREON CAVA DE RECEPCION DE VISCERAS ROJAS HISPANIA 24.75 KW [LO-EVA-29]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION FREON CAVA ENFRIAMIENTO RAPIDO INTEC EQUIPO 1 80000 BTU/H [DS-TUN-01]'], 'codigo': 'LO-TUN-01', 'descripcion': 'REFRIGERACION FREON CAVA ENFRIAMIENTO RAPIDO INTEC EQUIPO 1 80000 BTU/H [LO-TUN-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION FREON CAVA ENFRIAMIENTO RAPIDO INTEC EQUIPO 2 80000 BTU/H [DS-TUN-03]'], 'codigo': 'LO-TUN-03', 'descripcion': 'REFRIGERACION FREON CAVA ENFRIAMIENTO RAPIDO INTEC EQUIPO 2 80000 BTU/H [LO-TUN-03]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION FREON CAVA TUNEL CONGELACION BITZER US 2594646602 464 HP MAX [DS-TUN-02]'], 'codigo': 'LO-TUN-02', 'descripcion': 'REFRIGERACION FREON CAVA TUNEL CONGELACION BITZER US 2594646602 464 HP MAX [LO-TUN-02]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION MUELLE 1 KRACK 1/3 HP [RE-EVA-13] 8010-00022'], 'codigo': 'LO-EVA-13', 'descripcion': 'REFRIGERACION MUELLE 1 KRACK 1/3 HP [LO-EVA-13] 8010-00022', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION MUELLE 2 KRACK 1/3 HP [RE-EVA-14] 8010-00023'], 'codigo': 'LO-EVA-14', 'descripcion': 'REFRIGERACION MUELLE 2 KRACK 1/3 HP [LO-EVA-14] 8010-00023', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION MUELLE 3 KRACK 1/3 HP [RE-EVA-15] 8010-00024'], 'codigo': 'LO-EVA-15', 'descripcion': 'REFRIGERACION MUELLE 3 KRACK 1/3 HP [LO-EVA-15] 8010-00024', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION MUELLE 4 KRACK 1/3 HP [RE-EVA-16] 8010-00025'], 'codigo': 'LO-EVA-16', 'descripcion': 'REFRIGERACION MUELLE 4 KRACK 1/3 HP [LO-EVA-16] 8010-00025', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION MUELLE 7 FREON COPELAND RNA-0025924 [DS-FMU-01]'], 'codigo': 'LO-FMU-01', 'descripcion': 'REFRIGERACION MUELLE 7 FREON COPELAND RNA-0025924 [LO-FMU-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION PASILLO CAVAS GLICOL CON 2 EQUIPOS CABERO 11 KWC/U CON 0°C [DS-FPC-01]'], 'codigo': 'LO-FPC-01', 'descripcion': 'REFRIGERACION PASILLO CAVAS GLICOL CON 2 EQUIPOS CABERO 11 KWC/U CON 0°C [LO-FPC-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION PASILLO CUARTEO GLICOL CON 2 EQUIPOS CABRERO 11 KWC/U CON 0°C [DS-FPC-02]'], 'codigo': 'LO-FPC-02', 'descripcion': 'REFRIGERACION PASILLO CUARTEO GLICOL CON 2 EQUIPOS CABRERO 11 KWC/U CON 0°C [LO-FPC-02]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION PASILLO MUELLES FREON COPELAND 17CE384M [DS-FPM-01]'], 'codigo': 'LO-FPM-01', 'descripcion': 'REFRIGERACION PASILLO MUELLES FREON COPELAND 17CE384M [LO-FPM-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION SALA ALISTAMIENTO PICKING GLICOL CON 1 EQUIPO CABERO 10.7KW CON 0°C [DS-ALI-01]'], 'codigo': 'LO-ALI-01', 'descripcion': 'REFRIGERACION SALA ALISTAMIENTO PICKING GLICOL CON 1 EQUIPO CABERO 10.7KW CON 0°C [LO-ALI-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION SALA DE EMPAQUE ETIQUEADO GLICOL EVAP 1 CABERO 35 KWC/UCON0°C [DS-SMP-01]', 'REFRIGERACION SALA DE EMPAQUE ETIQUEADO GLICOL EVAP 2 CABERO 35 KWC/UCON0°C [DS-SMP-02]'], 'codigo': 'LO-SMP-01', 'descripcion': 'REFRIGERACION SALA DE EMPAQUE ETIQUEADO GLICOL CON 2 EQUIPOS CABERO 35 KWC/UCON0°C [LO-SMP-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': ['REFRIGERACION SALA DE PROCESO DESPOSTE GLICOL EVAP 1 CABERO 35 KW C/U CON 0°C [DS-SDP-01]', 'REFRIGERACION SALA DE PROCESO DESPOSTE GLICOL EVAP 2 CABERO 35 KW C/U CON 0°C [DS-SDP-02]', 'REFRIGERACION SALA DE PROCESO DESPOSTE GLICOL EVAP 3 CABERO 35 KW C/U CON 0°C [DS-SDP-03]'], 'codigo': 'LO-SDP-01', 'descripcion': 'REFRIGERACION SALA DE PROCESO DESPOSTE GLICOL CON 3 EQUIPOS CABERO 35 KW C/U CON 0°C [LO-SDP-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}]}, {'apps': [], 'codigo': 'LO-SIE-06', 'descripcion': 'SIERRA CIRCULAR 01 JARVIS 102842 2.25 HP PROFUNDIDAD DE CORTE 4 IN [LO-SIE-06] 8010-00043', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': [], 'codigo': 'LO-SIE-07', 'descripcion': 'SIERRA CIRCULAR 02 JARVIS 102841 2.25 HP PROFUNDIDAD DE CORTE 4 IN [LO-SIE-07] 8010-00044', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TABLERO DE POTENCIA Y CONTROL PUERTA MUELLE SUBPRODUCTOS 3 220 V. [MS3-TPC-03]'], 'codigo': 'LO-TPC-03', 'descripcion': 'TABLERO DE POTENCIA Y CONTROL PUERTA MUELLE SUBPRODUCTOS 3 220 V. [LO-TPC-03]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TABLERO ELECTRICO REFRIGERACION CAVA 12 EVAP 1 220V, 40 AMP [ZPD-TER-01]', 'TABLERO ELECTRICO REFRIGERACION CAVA 12 EVAP 2 220V, 40 AMP [ZPD-TER-01]'], 'codigo': 'LO-TER-01', 'descripcion': 'TABLERO ELECTRICO REFRIGERACION CAVA 12 EVAP 1 220V,  40 AMP [LO-TER-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TABLERO ELECTRICO REFRIGERACION CAVA CER 220 V ,150 AMP [ZPD-TER-03]'], 'codigo': 'LO-TER-03', 'descripcion': 'TABLERO ELECTRICO REFRIGERACION CAVA CER 220 V ,150 AMP [LO-TER-03]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TABLERO ELECTRICO REFRIGERACION COMPRESOR RECIPROCANTE#2 250AMP; 440V [ZSA-TER-02]'], 'codigo': 'LO-TER-02', 'descripcion': 'TABLERO ELECTRICO REFRIGERACION COMPRESOR RECIPROCANTE#2 250AMP; 440V [LO-TER-02]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TABLERO ELECTRICO REFRIGERACION MUELLE 5 Y 6 220V; 1AMP [ZPB-TER-01]'], 'codigo': 'LO-TER-01', 'descripcion': 'TABLERO ELECTRICO REFRIGERACION MUELLE 5 Y 6 220V; 1AMP [LO-TER-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TABLERO ELECTRICO REFRIGERACION MUELLE 7 Y PASILLO 220V; 50AMP [ZPB-TER-02]'], 'codigo': 'LO-TER-02', 'descripcion': 'TABLERO ELECTRICO REFRIGERACION MUELLE 7 Y PASILLO 220V; 50AMP [LO-TER-02]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TABLERO ELECTRICO REFRIGERACION SISTEMA AMONIACO #1 800 AMP; 440V [ZSA-TER-01]'], 'codigo': 'LO-TER-01', 'descripcion': 'TABLERO ELECTRICO REFRIGERACION SISTEMA AMONIACO #1 800 AMP; 440V [LO-TER-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TABLERO ELECTRICO REFRIGERACION SISTEMA DESPOSTE 440V [CCD-TER-01]'], 'codigo': 'LO-TER-01', 'descripcion': 'TABLERO ELECTRICO REFRIGERACION SISTEMA DESPOSTE 440V [LO-TER-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TABLERO ELECTRICO REFRIGERACION 03 SISTEMA DE AMONIACO#2 440V; 500 AMP [ZSA-TER-03]'], 'codigo': 'LO-TER-03', 'descripcion': 'TABLERO ELECTRICO REFRIGERACION 03 SISTEMA DE AMONIACO#2 440V; 500 AMP [LO-TER-03]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TABLERO ELECTRICO REFRIGERACION FREON CAVA LENGUAS VISCERAS 3 220V [PSB-TER-03]'], 'codigo': 'LO-TER-03', 'descripcion': 'TABLERO ELECTRICO REFRIGERACION FREON CAVA LENGUAS VISCERAS 3 220V [LO-TER-03]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TABLERO ELECTRICO REFRIGERACION FREON CAVA NO COMESTIBLES 220V; 40AMP [CPN-TER-01]'], 'codigo': 'LO-TER-01', 'descripcion': 'TABLERO ELECTRICO REFRIGERACION FREON CAVA NO COMESTIBLES 220V; 40AMP [LO-TER-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TABLERO ELECTRICO REFRIGERACION FREON TUNEL DE CONGELACION 440V, 100 AMP [ZPD-TER-04]'], 'codigo': 'LO-TER-04', 'descripcion': 'TABLERO ELECTRICO REFRIGERACION FREON TUNEL DE CONGELACION 440V, 100 AMP [LO-TER-04]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TABLERO ELECTRICO REFRIGERACION FREON CAVA ACONDICIONAMIENTO DE BLANCAS 50 AMP; 440V [PSB-TER-01]'], 'codigo': 'LO-TER-01', 'descripcion': 'TABLERO ELECTRICO REFRIGERACION FREON CAVA ACONDICIONAMIENTO DE BLANCAS 50 AMP; 440V [LO-TER-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TABLERO ELECTRICO REFRIGERACION FREON CAVA RECEPCION VISCERAS ROJAS 80 AMP; 440V [PSB-TER-02]'], 'codigo': 'LO-TER-02', 'descripcion': 'TABLERO ELECTRICO REFRIGERACION FREON CAVA RECEPCION VISCERAS ROJAS 80 AMP; 440V [LO-TER-02]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TANQUE ACOMULADOR VERTICAL ACUMULADOR AMONIACO 0 250 PSI [DS-ACU-01]'], 'codigo': 'LO-ACU-01', 'descripcion': 'TANQUE ACOMULADOR VERTICAL ACUMULADOR AMONIACO 0 250 PSI [LO-ACU-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TANQUE ECONOMEIZER [RE-TEC-01]'], 'codigo': 'LO-TEC-01', 'descripcion': 'TANQUE ECONOMEIZER [LO-TEC-01]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TANQUE RECIBIDOR HORIZONTAL AMONIACO 80 T.R [RE-TRE-04]'], 'codigo': 'LO-TRE-04', 'descripcion': 'TANQUE RECIBIDOR HORIZONTAL AMONIACO 80 T.R [LO-TRE-04]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TANQUE RECIRCULADOR DE AMONIACO 1 OREO [RE-TRE-01] 8010-00036'], 'codigo': 'LO-TRE-01', 'descripcion': 'TANQUE RECIRCULADOR DE AMONIACO 1 OREO [LO-TRE-01] 8010-00036', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TANQUE RECIRCULADOR DE AMONIACO 3 300 TR [RE-TRE-03]'], 'codigo': 'LO-TRE-03', 'descripcion': 'TANQUE RECIRCULADOR DE AMONIACO 3 300 TR [LO-TRE-03]', 'categoria': 'ALTO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': ['TANQUE RECIRCULADOR DE AMONIACO 2 CAVAS [RE-TRE-02] 8010-00037'], 'codigo': 'LO-TRE-02', 'descripcion': 'TANQUE RECIRCULADOR DE AMONIACO 2  CAVAS [LO-TRE-02] 8010-00037', 'categoria': 'MEDIO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'TRIMESTRAL', 'dias_ciclo': 90}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': [], 'codigo': 'LO-SIE-01', 'descripcion': 'SIERRA CIRCULAR 03 JARVIS 115166 1700W [LO-SIE-01]', 'categoria': 'BAJO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}, {'apps': [], 'codigo': 'LO-SIE-02', 'descripcion': 'SIERRA CIRCULAR 04 JARVIS JARVIS 174419 1700 W [LO-SIE-02]', 'categoria': 'BAJO', 'iv': [{'frecuencia': 'MENSUAL', 'dias_ciclo': 30}, {'frecuencia': 'SEMESTRAL', 'dias_ciclo': 180}, {'frecuencia': 'ANUAL', 'dias_ciclo': 365}]}]

def migrar_log_excel():
    nombre = "log_excel_2026_12_29"
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS migraciones (nombre TEXT PRIMARY KEY)")
        cur.execute("SELECT 1 FROM migraciones WHERE nombre=%s", (nombre,))
        if cur.fetchone():
            cur.close(); conn.close(); return
        cur.execute("SELECT id,descripcion,intervenciones FROM equipos WHERE area_id='LOG'")
        existing = cur.fetchall()
        for e in LOG_EXCEL_2026:
            objetivos = []
            for d in e["apps"]:
                q = next((x for x in existing if x["descripcion"] == d), None)
                if q: objetivos.append(q)
            if not objetivos and not e["apps"]:
                objetivos = [None]
            for q in objetivos:
                nuevas = {i["frecuencia"]: dict(i) for i in e["iv"]}
                if q is None:
                    cur.execute("SELECT COALESCE(MAX(id),0)+1 as n FROM equipos")
                    nid = cur.fetchone()["n"]
                    cur.execute("INSERT INTO equipos (id,area_id,categoria,descripcion,codigo,intervenciones) VALUES (%s,'LOG',%s,%s,%s,%s)",
                        (nid, e["categoria"], e["descripcion"], e["codigo"], json.dumps(list(nuevas.values()))))
                    continue
                viejas = q["intervenciones"] if isinstance(q["intervenciones"], list) else json.loads(q["intervenciones"] or "[]")
                for v in viejas:
                    f = v.get("frecuencia")
                    if f in nuevas:
                        for k in ("ultima_fecha", "tarea"):
                            if v.get(k) and not nuevas[f].get(k): nuevas[f][k] = v[k]
                    else:
                        nuevas[f] = v
                cur.execute("UPDATE equipos SET intervenciones=%s WHERE id=%s", (json.dumps(list(nuevas.values())), q["id"]))
        cur.execute("INSERT INTO migraciones (nombre) VALUES (%s)", (nombre,))
        conn.commit(); cur.close(); conn.close()
    except Exception as ex:
        print("migrar_log_excel error:", ex)

LOG_FECHAS_2027 = [['BOMBA DE ENFRIAMIENTO DE COMPRESORES 1 PREDOLLO 1 HP', 'MENSUAL', '2026-12-02'], ['BOMBA DE ENFRIAMIENTO DE COMPRESORES 2 PREDOLLO 1 HP', 'MENSUAL', '2026-12-05'], ['BOMBA DE ENFRIAMIENTO DE COMPRESORES 3 PREDOLLO 1 HP', 'MENSUAL', '2026-12-06'], ['BOMBA DE ENFRIAMIENTO DE COMPRESORES 4 PREDOLLO 1 HP', 'MENSUAL', '2026-12-07'], ['PUERTAS SECCIONALES MUELLE CANALES 1 METECNO 5 SECCIONES [CA-PUS-01]', 'MENSUAL', '2026-12-08'], ['PUERTAS SECCIONALES MUELLE CANALES 3 METECNO 5 SECCIONES [CA-PUS-03]', 'MENSUAL', '2026-12-09'], ['PUERTAS SECCIONALES MUELLE CANALES 4 METECNO 5 SECCIONES [CA-PUS-04]', 'MENSUAL', '2026-12-12'], ['TANQUE ACOMULADOR VERTICAL ACUMULADOR AMONIACO 0 250 PSI [DS-ACU-01]', 'MENSUAL', '2026-12-15'], ['REFRIGERACION SALA ALISTAMIENTO PICKING GLICOL CON 1 EQUIPO CABERO 10.7KW CON 0°C [DS-ALI-01]', 'MENSUAL', '2026-12-16'], ['BOMBA CENTRIFUGA GLICOL PREDOLLO 11/2" [DS-BOM-01]', 'MENSUAL', '2026-12-27'], ['BOMBA CENTRIFUGA GLICOL PREDOLLO 11/2" [DS-BOM-02]', 'MENSUAL', '2026-12-28'], ['REFRIGERACION CAVA 8 CON DOS EQUIPOS CABERO 28.2 KW C/U CON EVAPORACION A -4 °C [DS-CAV-08]', 'MENSUAL', '2026-12-29'], ['REFRIGERACION CAVA 9 CON DOS EQUIPOS CABERO 28.2KW C/U CON EVAPORADOR -4°C [DS-CAV-09]', 'MENSUAL', '2026-12-02'], ['REFRIGERACION CAVA 10 CON 2 EQUIPOS CABERO 28.2KW C/U CON EVAPORADOR -4°C [DS-CAV-10]', 'MENSUAL', '2026-12-05'], ['REFRIGERACION FREON CAVA 12 EVAPORADOR 1 BAUER FMA400C44A 3.8 TR [DS-CAV-12]', 'MENSUAL', '2026-12-06'], ['REFRIGERACION FREON CAVA 12 EVAPORADOR 2 BAUER 3.8 TR [DS-CAV-13]', 'MENSUAL', '2026-12-07'], ['COMPRESOR RECIPROCANTE 02 VILTER 84505 150HP [DS-COMR-03]', 'MENSUAL', '2026-12-13'], ['REFRIGERACION MUELLE 7 FREON COPELAND RNA-0025924 [DS-FMU-01]', 'MENSUAL', '2026-12-09'], ['REFRIGERACION PASILLO CAVAS GLICOL CON 2 EQUIPOS CABERO 11 KWC/U CON 0°C [DS-FPC-01]', 'MENSUAL', '2026-12-15'], ['REFRIGERACION PASILLO CUARTEO GLICOL CON 2 EQUIPOS CABRERO 11 KWC/U CON 0°C [DS-FPC-02]', 'MENSUAL', '2026-12-19'], ['REFRIGERACION PASILLO MUELLES FREON COPELAND 17CE384M [DS-FPM-01]', 'MENSUAL', '2026-12-20'], ['INTERCAMBIADOR TIPO PLACA AMONIACO SONDEX 55 TR [DS-INT-01]', 'MENSUAL', '2026-12-21'], ['PUERTAS SECCIONALES MUELLE CANALES 5 METECNO 8 SECCIONAL [DS-PUS-05]', 'MENSUAL', '2026-12-22'], ['PUERTAS SECCIONALES MUELLE HUESO METECNO 8 SECCIONES [DS-PUS-08]', 'MENSUAL', '2026-12-23'], ['PUERTAS SECCIONALES MUELLE BODEGA ALMACEN METECNO 8 SECCIONAL [DS-PUS-09]', 'MENSUAL', '2026-12-26'], ['PUERTAS SECCIONALES MUELLE PICKING METECNO 8 SECCIONAL [DS-PUS-10]', 'MENSUAL', '2026-12-29'], ['PUERTAS SECCIONALES MUELLE CAVA #12 METECNO 8 SECCIONAL [DS-PUS-11]', 'MENSUAL', '2026-12-02'], ['REFRIGERACION SALA DE PROCESO DESPOSTE GLICOL EVAP 1 CABERO 35 KW C/U CON 0°C [DS-SDP-01]', 'MENSUAL', '2026-12-05'], ['REFRIGERACION SALA DE PROCESO DESPOSTE GLICOL EVAP 2 CABERO 35 KW C/U CON 0°C [DS-SDP-02]', 'MENSUAL', '2026-12-06'], ['REFRIGERACION SALA DE PROCESO DESPOSTE GLICOL EVAP 3 CABERO 35 KW C/U CON 0°C [DS-SDP-03]', 'MENSUAL', '2026-12-27'], ['REFRIGERACION SALA DE EMPAQUE ETIQUEADO GLICOL EVAP 1 CABERO 35 KWC/UCON0°C [DS-SMP-01]', 'MENSUAL', '2026-12-14'], ['REFRIGERACION SALA DE EMPAQUE ETIQUEADO GLICOL EVAP 2 CABERO 35 KWC/UCON0°C [DS-SMP-02]', 'MENSUAL', '2026-12-15'], ['REFRIGERACION FREON CAVA ENFRIAMIENTO RAPIDO INTEC EQUIPO 1 80000 BTU/H [DS-TUN-01]', 'MENSUAL', '2026-12-05'], ['REFRIGERACION FREON CAVA TUNEL CONGELACION BITZER US 2594646602 464 HP MAX [DS-TUN-02]', 'MENSUAL', '2026-12-06'], ['REFRIGERACION FREON CAVA ENFRIAMIENTO RAPIDO INTEC EQUIPO 2 80000 BTU/H [DS-TUN-03]', 'MENSUAL', '2026-12-08'], ['SIERRA CIRCULAR 01 JARVIS 102842 2.25 HP PROFUNDIDAD DE CORTE 4 IN [LO-SIE-06] 8010-00043', 'MENSUAL', '2026-12-12'], ['SIERRA CIRCULAR 02 JARVIS 102841 2.25 HP PROFUNDIDAD DE CORTE 4 IN [LO-SIE-07] 8010-00044', 'MENSUAL', '2026-12-13'], ['REFRIGERACION FREON CAVA DE PRODUCTOS NO COMESTIBLES DANFOSS GD1007489195 16.5L [NC-CAV-01]', 'MENSUAL', '2026-12-27'], ['BOMBA RECIRCULADORA DE AMONIACO 1 OREO [RE-BRA-01] 8010-00027', 'MENSUAL', '2026-12-22'], ['BOMBA RECIRCULADORA DE AMONIACO 2 OREO [RE-BRA-02] 8010-00028', 'MENSUAL', '2026-12-23'], ['BOMBA RECIRCULADORA DE AMONIACO 3 CAVAS [RE-BRA-03] 8010-00029', 'MENSUAL', '2026-12-28'], ['BOMBA RECIRCULADORA DE AMONIACO 4 CAVAS (GARANTIA) [RE-BRA-04] 8010-00030', 'MENSUAL', '2026-12-29'], ['BOMBA RECIRCULADORA DE AMONIACO 5 CAVAS 5-7 WITT 5.40 M³/H [RE-BRA-05]', 'MENSUAL', '2026-12-02'], ['BOMBA RECIRCULADORA DE AMONIACO 6 CAVAS 5-7 WITT 5.40 M³/H [RE-BRA-06]', 'MENSUAL', '2026-12-05'], ['COMPRESOR DE MONOTORNILLO VILTER 984 M3/H [RE-COMR-01] 8010-00004', 'MENSUAL', '2026-12-06'], ['COMPRESOR RECIPROCANTE 01 VILTER 82862 85 M3/H [RE-COMR-02] 8010-00005', 'MENSUAL', '2026-12-07'], ['COMPRESOR RECIPROCANTE 03 VILTER 123,8 TR ;150 HP;1750 RPM [RE-COMR-04]', 'MENSUAL', '2026-12-08'], ['REFRIGERACION CAVA OREO EVAPORADOR 1 KRACK 2 HP [RE-EVA-01] 8010-00015', 'MENSUAL', '2026-12-27'], ['REFRIGERACION CAVA OREO EVAPORADOR 2 KRACK 2 HP [RE-EVA-02] 8010-00016', 'MENSUAL', '2026-12-12'], ['REFRIGERACION CAVA OREO EVAPORADOR 3 KRACK 2 HP [RE-EVA-03] 8010-00017', 'MENSUAL', '2026-12-13'], ['REFRIGERACION CAVA OREO EVAPORADOR 4 KRACK 2 HP [RE-EVA-04] 8010-00018', 'MENSUAL', '2026-12-16'], ['REFRIGERACION CAVA 1 EVAPORADOR 1 KRACK 1/2 HP [RE-EVA-05] 8010-00007', 'MENSUAL', '2026-12-09'], ['REFRIGERACION CAVA 1 EVAPORADOR 2 KRACK 1/2 HP [RE-EVA-06] 8010-00008', 'MENSUAL', '2026-12-14'], ['REFRIGERACION CAVA 2 EVAPORADOR 1 KRACK 22 TR - TEM EVAP 22 °F- [RE-EVA-07] 8010-00009', 'MENSUAL', '2026-12-15'], ['REFRIGERACION CAVA 2 EVAPORADOR 2 KRACK 1/2 HP [RE-EVA-08] 8010-00010', 'MENSUAL', '2026-12-20'], ['REFRIGERACION CAVA 3 EVAPORADOR 1 KRACK 1/2 HP [RE-EVA-09] 8010-00011', 'MENSUAL', '2026-12-21'], ['REFRIGERACION CAVA 3 EVAPORADOR 2 KRACK 22 TR - 22°F [RE-EVA-10] 8010-00012', 'MENSUAL', '2026-12-22'], ['REFRIGERACION CAVA 4 EVAPORADOR 1 KRACK 1/2 HP [RE-EVA-11] 8010-00013', 'MENSUAL', '2026-12-23'], ['REFRIGERACION CAVA 4 EVAPORADOR 2 KRACK 22 TR - 22 °F [RE-EVA-12] 8010-00014', 'MENSUAL', '2026-12-27'], ['REFRIGERACION MUELLE 1 KRACK 1/3 HP [RE-EVA-13] 8010-00022', 'MENSUAL', '2026-12-28'], ['REFRIGERACION MUELLE 2 KRACK 1/3 HP [RE-EVA-14] 8010-00023', 'MENSUAL', '2026-12-29'], ['REFRIGERACION MUELLE 3 KRACK 1/3 HP [RE-EVA-15] 8010-00024', 'MENSUAL', '2026-12-02'], ['REFRIGERACION MUELLE 4 KRACK 1/3 HP [RE-EVA-16] 8010-00025', 'MENSUAL', '2026-12-05'], ['REFRIGERACION CAVA DE RETENIDOS EVAPORADOR KRACK 1/3 HP [RE-EVA-17] 8010-00021', 'MENSUAL', '2026-12-12'], ['REFRIGERACION CAVA DE VISCERAS BLANCAS EVAPORADOR KRACK 8 TR- [RE-EVA-18] 8010-00020', 'MENSUAL', '2026-12-13'], ['REFRIGERACION CAVA DE PATAS Y CABEZAS EVAPORADOR KRACK 1/3 HP [RE-EVA-19] 8010-00019', 'MENSUAL', '2026-12-16'], ['REFRIGERACION CAVA 5 CON 4 EVAPORADORES CABERO (A21-ES-2801-01-1-4) Y (A21-ES-2801-01-5-8) 38 TR- 169 BOBIBNOS DE 250 KG C/U DE 40 °C A 7°C [RE-EVA-20]', 'MENSUAL', '2026-12-06'], ['REFRIGERACION CAVA 6A CON 4 EVAPORADORES CABERO (A21-ES-2801-02-1-4) Y (A21-ES-2801-02-5-8) 22 TR - 84 BOBIBNOS DE 250 KG C/U DE 40 °C A 7°C [RE-EVA-22]', 'MENSUAL', '2026-12-07'], ['REFRIGERACION CAVA 6B CON 4 EVAPORADORES CABERO (A21-ES-2801-02-1-4) Y (A21-ES-2801-02-5-8) 22 TR - 84 BOBIBNOS DE 250 KG C/U DE 40°C A 7°C [RE-EVA-24]', 'MENSUAL', '2026-12-09'], ['REFRIGERACION CAVA 7 CON 4 EVAPORADORES CABERO (A21-ES-2801-01-1-4) Y (A21-ES-2801-01-5-8) 36 TR - 147 BOBIBNOS DE 250 KG C/U DE 40 °C A 7°C [RE-EVA-26]', 'MENSUAL', '2026-12-14'], ['REFRIGERACION FREON CAVA DE ACONDICIONAMIENTO DE VISCERAS HISPANIA EVAPORADOR 1- 24.75 KW [RE-EVA-28]', 'MENSUAL', '2026-12-15'], ['REFRIGERACION FREON CAVA DE RECEPCION DE VISCERAS ROJAS HISPANIA 24.75 KW [RE-EVA-29]', 'MENSUAL', '2026-12-20'], ['TANQUE ECONOMEIZER [RE-TEC-01]', 'MENSUAL', '2026-12-21'], ['TANQUE RECIRCULADOR DE AMONIACO 1 OREO [RE-TRE-01] 8010-00036', 'MENSUAL', '2026-12-22'], ['TANQUE RECIRCULADOR DE AMONIACO 3 300 TR [RE-TRE-03]', 'MENSUAL', '2026-12-23'], ['TANQUE RECIBIDOR HORIZONTAL AMONIACO 80 T.R [RE-TRE-04]', 'MENSUAL', '2026-12-27'], ['REFRIGERACION FREON CAVA DE LENGUAS VISCERAS#3 COPELAND SCROLL 17CA2564D 23.84 METROS CUBICOS/ HORA [VS-CAV-02]', 'MENSUAL', '2026-12-28'], ['PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 1 METECNO 4 SECCIONES [VS-PUS-01]', 'MENSUAL', '2026-12-29'], ['PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 4 METECNO 4 SECCIONES [VS-PUS-04]', 'MENSUAL', '2026-12-02'], ['TANQUE RECIRCULADOR DE AMONIACO 2 CAVAS [RE-TRE-02] 8010-00037', 'MENSUAL', '2026-12-20'], ['SIERRA CIRCULAR 03 JARVIS 115166 1700W [LO-SIE-01]', 'MENSUAL', '2026-12-05'], ['SIERRA CIRCULAR 04 JARVIS JARVIS 174419 1700 W [LO-SIE-02]', 'MENSUAL', '2026-12-12'], ['BOMBA DE ENFRIAMIENTO DE COMPRESORES 1 PREDOLLO 1 HP', 'ANUAL', '2026-03-01'], ['BOMBA DE ENFRIAMIENTO DE COMPRESORES 1 PREDOLLO 1 HP', 'SEMESTRAL', '2026-09-02'], ['BOMBA DE ENFRIAMIENTO DE COMPRESORES 2 PREDOLLO 1 HP', 'ANUAL', '2026-12-06'], ['BOMBA DE ENFRIAMIENTO DE COMPRESORES 2 PREDOLLO 1 HP', 'SEMESTRAL', '2026-12-06'], ['BOMBA DE ENFRIAMIENTO DE COMPRESORES 3 PREDOLLO 1 HP', 'ANUAL', '2026-09-06'], ['BOMBA DE ENFRIAMIENTO DE COMPRESORES 3 PREDOLLO 1 HP', 'SEMESTRAL', '2026-09-06'], ['BOMBA DE ENFRIAMIENTO DE COMPRESORES 4 PREDOLLO 1 HP', 'ANUAL', '2026-06-07'], ['BOMBA DE ENFRIAMIENTO DE COMPRESORES 4 PREDOLLO 1 HP', 'SEMESTRAL', '2026-12-09'], ['PUERTAS SECCIONALES MUELLE CANALES 1 METECNO 5 SECCIONES [CA-PUS-01]', 'ANUAL', '2026-03-08'], ['PUERTAS SECCIONALES MUELLE CANALES 1 METECNO 5 SECCIONES [CA-PUS-01]', 'SEMESTRAL', '2026-09-09'], ['PUERTAS SECCIONALES MUELLE CANALES 1 METECNO 5 SECCIONES [CA-PUS-01]', 'TRIMESTRAL', '2026-12-08'], ['PUERTAS SECCIONALES MUELLE CANALES 3 METECNO 5 SECCIONES [CA-PUS-03]', 'ANUAL', '2026-12-08'], ['PUERTAS SECCIONALES MUELLE CANALES 3 METECNO 5 SECCIONES [CA-PUS-03]', 'SEMESTRAL', '2026-08-12'], ['PUERTAS SECCIONALES MUELLE CANALES 3 METECNO 5 SECCIONES [CA-PUS-03]', 'TRIMESTRAL', '2026-12-08'], ['PUERTAS SECCIONALES MUELLE CANALES 4 METECNO 5 SECCIONES [CA-PUS-04]', 'ANUAL', '2026-02-11'], ['PUERTAS SECCIONALES MUELLE CANALES 4 METECNO 5 SECCIONES [CA-PUS-04]', 'SEMESTRAL', '2026-12-13'], ['PUERTAS SECCIONALES MUELLE CANALES 4 METECNO 5 SECCIONES [CA-PUS-04]', 'TRIMESTRAL', '2026-12-11'], ['TABLERO ELECTRICO REFRIGERACION SISTEMA DESPOSTE 440V [CCD-TER-01]', 'ANUAL', '2026-08-12'], ['TABLERO ELECTRICO REFRIGERACION SISTEMA DESPOSTE 440V [CCD-TER-01]', 'SEMESTRAL', '2026-08-16'], ['TABLERO ELECTRICO REFRIGERACION SISTEMA DESPOSTE 440V [CCD-TER-01]', 'TRIMESTRAL', '2026-12-12'], ['TABLERO ELECTRICO REFRIGERACION FREON CAVA NO COMESTIBLES 220V; 40AMP [CPN-TER-01]', 'ANUAL', '2026-02-15'], ['TABLERO ELECTRICO REFRIGERACION FREON CAVA NO COMESTIBLES 220V; 40AMP [CPN-TER-01]', 'SEMESTRAL', '2026-08-19'], ['TABLERO ELECTRICO REFRIGERACION FREON CAVA NO COMESTIBLES 220V; 40AMP [CPN-TER-01]', 'TRIMESTRAL', '2026-12-15'], ['TANQUE ACOMULADOR VERTICAL ACUMULADOR AMONIACO 0 250 PSI [DS-ACU-01]', 'ANUAL', '2026-08-16'], ['TANQUE ACOMULADOR VERTICAL ACUMULADOR AMONIACO 0 250 PSI [DS-ACU-01]', 'SEMESTRAL', '2026-09-16'], ['TANQUE ACOMULADOR VERTICAL ACUMULADOR AMONIACO 0 250 PSI [DS-ACU-01]', 'TRIMESTRAL', '2026-12-15'], ['REFRIGERACION SALA ALISTAMIENTO PICKING GLICOL CON 1 EQUIPO CABERO 10.7KW CON 0°C [DS-ALI-01]', 'TRIMESTRAL', '2026-12-15'], ['BOMBA CENTRIFUGA GLICOL PREDOLLO 11/2" [DS-BOM-01]', 'ANUAL', '2026-02-26'], ['BOMBA CENTRIFUGA GLICOL PREDOLLO 11/2" [DS-BOM-01]', 'SEMESTRAL', '2026-08-30'], ['BOMBA CENTRIFUGA GLICOL PREDOLLO 11/2" [DS-BOM-02]', 'ANUAL', '2026-08-27'], ['BOMBA CENTRIFUGA GLICOL PREDOLLO 11/2" [DS-BOM-02]', 'SEMESTRAL', '2026-09-02'], ['REFRIGERACION CAVA 8 CON DOS EQUIPOS CABERO 28.2 KW C/U CON EVAPORACION A -4 °C [DS-CAV-08]', 'TRIMESTRAL', '2026-12-29'], ['REFRIGERACION CAVA 9 CON DOS EQUIPOS CABERO 28.2KW C/U CON EVAPORADOR -4°C [DS-CAV-09]', 'TRIMESTRAL', '2026-12-01'], ['REFRIGERACION CAVA 10 CON 2 EQUIPOS CABERO 28.2KW C/U CON EVAPORADOR -4°C [DS-CAV-10]', 'TRIMESTRAL', '2026-11-06'], ['REFRIGERACION FREON CAVA 12 EVAPORADOR 1 BAUER FMA400C44A 3.8 TR [DS-CAV-12]', 'TRIMESTRAL', '2026-12-05'], ['REFRIGERACION FREON CAVA 12 EVAPORADOR 2 BAUER 3.8 TR [DS-CAV-13]', 'TRIMESTRAL', '2026-11-10'], ['COMPRESOR RECIPROCANTE 02 VILTER 84505 150HP [DS-COMR-03]', 'ANUAL', '2026-02-12'], ['COMPRESOR RECIPROCANTE 02 VILTER 84505 150HP [DS-COMR-03]', 'SEMESTRAL', '2026-12-16'], ['COMPRESOR RECIPROCANTE 02 VILTER 84505 150HP [DS-COMR-03]', 'TRIMESTRAL', '2026-12-12'], ['REFRIGERACION MUELLE 7 FREON COPELAND RNA-0025924 [DS-FMU-01]', 'TRIMESTRAL', '2026-11-10'], ['REFRIGERACION PASILLO CAVAS GLICOL CON 2 EQUIPOS CABERO 11 KWC/U CON 0°C [DS-FPC-01]', 'TRIMESTRAL', '2026-12-15'], ['REFRIGERACION PASILLO CUARTEO GLICOL CON 2 EQUIPOS CABRERO 11 KWC/U CON 0°C [DS-FPC-02]', 'TRIMESTRAL', '2026-11-20'], ['REFRIGERACION PASILLO MUELLES FREON COPELAND 17CE384M [DS-FPM-01]', 'TRIMESTRAL', '2026-12-19'], ['INTERCAMBIADOR TIPO PLACA AMONIACO SONDEX 55 TR [DS-INT-01]', 'BIANUAL', '2025-05-20'], ['INTERCAMBIADOR TIPO PLACA AMONIACO SONDEX 55 TR [DS-INT-01]', 'ANUAL', '2026-08-20'], ['INTERCAMBIADOR TIPO PLACA AMONIACO SONDEX 55 TR [DS-INT-01]', 'SEMESTRAL', '2026-08-26'], ['PUERTAS SECCIONALES MUELLE CANALES 5 METECNO 8 SECCIONAL [DS-PUS-05]', 'ANUAL', '2026-05-21'], ['PUERTAS SECCIONALES MUELLE CANALES 5 METECNO 8 SECCIONAL [DS-PUS-05]', 'SEMESTRAL', '2026-09-23'], ['PUERTAS SECCIONALES MUELLE CANALES 5 METECNO 8 SECCIONAL [DS-PUS-05]', 'TRIMESTRAL', '2026-11-24'], ['PUERTAS SECCIONALES MUELLE HUESO METECNO 8 SECCIONES [DS-PUS-08]', 'ANUAL', '2026-06-22'], ['PUERTAS SECCIONALES MUELLE HUESO METECNO 8 SECCIONES [DS-PUS-08]', 'SEMESTRAL', '2026-09-23'], ['PUERTAS SECCIONALES MUELLE HUESO METECNO 8 SECCIONES [DS-PUS-08]', 'TRIMESTRAL', '2026-11-24'], ['PUERTAS SECCIONALES MUELLE BODEGA ALMACEN METECNO 8 SECCIONAL [DS-PUS-09]', 'ANUAL', '2026-12-27'], ['PUERTAS SECCIONALES MUELLE BODEGA ALMACEN METECNO 8 SECCIONAL [DS-PUS-09]', 'SEMESTRAL', '2026-12-27'], ['PUERTAS SECCIONALES MUELLE BODEGA ALMACEN METECNO 8 SECCIONAL [DS-PUS-09]', 'TRIMESTRAL', '2026-12-25'], ['PUERTAS SECCIONALES MUELLE PICKING METECNO 8 SECCIONAL [DS-PUS-10]', 'ANUAL', '2026-05-28'], ['PUERTAS SECCIONALES MUELLE PICKING METECNO 8 SECCIONAL [DS-PUS-10]', 'SEMESTRAL', '2026-09-02'], ['PUERTAS SECCIONALES MUELLE PICKING METECNO 8 SECCIONAL [DS-PUS-10]', 'TRIMESTRAL', '2026-12-01'], ['PUERTAS SECCIONALES MUELLE CAVA #12 METECNO 8 SECCIONAL [DS-PUS-11]', 'ANUAL', '2026-09-01'], ['PUERTAS SECCIONALES MUELLE CAVA #12 METECNO 8 SECCIONAL [DS-PUS-11]', 'SEMESTRAL', '2026-09-02'], ['PUERTAS SECCIONALES MUELLE CAVA #12 METECNO 8 SECCIONAL [DS-PUS-11]', 'TRIMESTRAL', '2026-12-01'], ['REFRIGERACION SALA DE PROCESO DESPOSTE GLICOL EVAP 1 CABERO 35 KW C/U CON 0°C [DS-SDP-01]', 'TRIMESTRAL', '2026-11-06'], ['REFRIGERACION SALA DE PROCESO DESPOSTE GLICOL EVAP 2 CABERO 35 KW C/U CON 0°C [DS-SDP-02]', 'TRIMESTRAL', '2026-12-05'], ['REFRIGERACION SALA DE PROCESO DESPOSTE GLICOL EVAP 3 CABERO 35 KW C/U CON 0°C [DS-SDP-03]', 'TRIMESTRAL', '2026-11-28'], ['REFRIGERACION SALA DE EMPAQUE ETIQUEADO GLICOL EVAP 1 CABERO 35 KWC/UCON0°C [DS-SMP-01]', 'TRIMESTRAL', '2026-12-15'], ['REFRIGERACION SALA DE EMPAQUE ETIQUEADO GLICOL EVAP 2 CABERO 35 KWC/UCON0°C [DS-SMP-02]', 'TRIMESTRAL', '2026-11-17'], ['REFRIGERACION FREON CAVA ENFRIAMIENTO RAPIDO INTEC EQUIPO 1 80000 BTU/H [DS-TUN-01]', 'TRIMESTRAL', '2026-12-04'], ['REFRIGERACION FREON CAVA TUNEL CONGELACION BITZER US 2594646602 464 HP MAX [DS-TUN-02]', 'TRIMESTRAL', '2026-11-07'], ['REFRIGERACION FREON CAVA ENFRIAMIENTO RAPIDO INTEC EQUIPO 2 80000 BTU/H [DS-TUN-03]', 'TRIMESTRAL', '2026-12-08'], ['SIERRA CIRCULAR 01 JARVIS 102842 2.25 HP PROFUNDIDAD DE CORTE 4 IN [LO-SIE-06] 8010-00043', 'ANUAL', '2026-10-11'], ['SIERRA CIRCULAR 01 JARVIS 102842 2.25 HP PROFUNDIDAD DE CORTE 4 IN [LO-SIE-06] 8010-00043', 'SEMESTRAL', '2026-10-14'], ['SIERRA CIRCULAR 02 JARVIS 102841 2.25 HP PROFUNDIDAD DE CORTE 4 IN [LO-SIE-07] 8010-00044', 'ANUAL', '2026-04-12'], ['SIERRA CIRCULAR 02 JARVIS 102841 2.25 HP PROFUNDIDAD DE CORTE 4 IN [LO-SIE-07] 8010-00044', 'SEMESTRAL', '2026-11-13'], ['TABLERO DE POTENCIA Y CONTROL PUERTA MUELLE SUBPRODUCTOS 3 220 V. [MS3-TPC-03]', 'ANUAL', '2026-10-15'], ['TABLERO DE POTENCIA Y CONTROL PUERTA MUELLE SUBPRODUCTOS 3 220 V. [MS3-TPC-03]', 'SEMESTRAL', '2026-08-19'], ['TABLERO DE POTENCIA Y CONTROL PUERTA MUELLE SUBPRODUCTOS 3 220 V. [MS3-TPC-03]', 'TRIMESTRAL', '2026-12-15'], ['REFRIGERACION FREON CAVA DE PRODUCTOS NO COMESTIBLES DANFOSS GD1007489195 16.5L [NC-CAV-01]', 'TRIMESTRAL', '2026-11-28'], ['TABLERO ELECTRICO REFRIGERACION FREON CAVA ACONDICIONAMIENTO DE BLANCAS 50 AMP; 440V [PSB-TER-01]', 'ANUAL', '2026-04-13'], ['TABLERO ELECTRICO REFRIGERACION FREON CAVA ACONDICIONAMIENTO DE BLANCAS 50 AMP; 440V [PSB-TER-01]', 'SEMESTRAL', '2026-10-15'], ['TABLERO ELECTRICO REFRIGERACION FREON CAVA ACONDICIONAMIENTO DE BLANCAS 50 AMP; 440V [PSB-TER-01]', 'TRIMESTRAL', '2026-12-15'], ['TABLERO ELECTRICO REFRIGERACION FREON CAVA RECEPCION VISCERAS ROJAS 80 AMP; 440V [PSB-TER-02]', 'ANUAL', '2026-11-15'], ['TABLERO ELECTRICO REFRIGERACION FREON CAVA RECEPCION VISCERAS ROJAS 80 AMP; 440V [PSB-TER-02]', 'SEMESTRAL', '2026-10-16'], ['TABLERO ELECTRICO REFRIGERACION FREON CAVA RECEPCION VISCERAS ROJAS 80 AMP; 440V [PSB-TER-02]', 'TRIMESTRAL', '2026-11-17'], ['TABLERO ELECTRICO REFRIGERACION FREON CAVA LENGUAS VISCERAS 3 220V [PSB-TER-03]', 'ANUAL', '2026-06-21'], ['TABLERO ELECTRICO REFRIGERACION FREON CAVA LENGUAS VISCERAS 3 220V [PSB-TER-03]', 'SEMESTRAL', '2026-12-23'], ['TABLERO ELECTRICO REFRIGERACION FREON CAVA LENGUAS VISCERAS 3 220V [PSB-TER-03]', 'TRIMESTRAL', '2026-11-24'], ['BOMBA RECIRCULADORA DE AMONIACO 1 OREO [RE-BRA-01] 8010-00027', 'ANUAL', '2026-10-21'], ['BOMBA RECIRCULADORA DE AMONIACO 1 OREO [RE-BRA-01] 8010-00027', 'SEMESTRAL', '2026-09-23'], ['BOMBA RECIRCULADORA DE AMONIACO 2 OREO [RE-BRA-02] 8010-00028', 'ANUAL', '2026-04-22'], ['BOMBA RECIRCULADORA DE AMONIACO 2 OREO [RE-BRA-02] 8010-00028', 'SEMESTRAL', '2026-12-24'], ['BOMBA RECIRCULADORA DE AMONIACO 3 CAVAS [RE-BRA-03] 8010-00029', 'ANUAL', '2026-05-27'], ['BOMBA RECIRCULADORA DE AMONIACO 3 CAVAS [RE-BRA-03] 8010-00029', 'SEMESTRAL', '2026-10-29'], ['BOMBA RECIRCULADORA DE AMONIACO 4 CAVAS (GARANTIA) [RE-BRA-04] 8010-00030', 'ANUAL', '2026-03-01'], ['BOMBA RECIRCULADORA DE AMONIACO 4 CAVAS (GARANTIA) [RE-BRA-04] 8010-00030', 'SEMESTRAL', '2026-09-30'], ['BOMBA RECIRCULADORA DE AMONIACO 5 CAVAS 5-7 WITT 5.40 M³/H [RE-BRA-05]', 'ANUAL', '2026-08-02'], ['BOMBA RECIRCULADORA DE AMONIACO 5 CAVAS 5-7 WITT 5.40 M³/H [RE-BRA-05]', 'SEMESTRAL', '2026-11-04'], ['BOMBA RECIRCULADORA DE AMONIACO 6 CAVAS 5-7 WITT 5.40 M³/H [RE-BRA-06]', 'ANUAL', '2026-12-06'], ['BOMBA RECIRCULADORA DE AMONIACO 6 CAVAS 5-7 WITT 5.40 M³/H [RE-BRA-06]', 'SEMESTRAL', '2026-10-07'], ['COMPRESOR DE MONOTORNILLO VILTER 984 M3/H [RE-COMR-01] 8010-00004', 'ANUAL', '2026-02-05'], ['COMPRESOR DE MONOTORNILLO VILTER 984 M3/H [RE-COMR-01] 8010-00004', 'SEMESTRAL', '2026-09-06'], ['COMPRESOR DE MONOTORNILLO VILTER 984 M3/H [RE-COMR-01] 8010-00004', 'TRIMESTRAL', '2026-11-07'], ['COMPRESOR RECIPROCANTE 01 VILTER 82862 85 M3/H [RE-COMR-02] 8010-00005', 'ANUAL', '2026-06-07'], ['COMPRESOR RECIPROCANTE 01 VILTER 82862 85 M3/H [RE-COMR-02] 8010-00005', 'SEMESTRAL', '2026-12-09'], ['COMPRESOR RECIPROCANTE 01 VILTER 82862 85 M3/H [RE-COMR-02] 8010-00005', 'TRIMESTRAL', '2026-12-08'], ['COMPRESOR RECIPROCANTE 03 VILTER 123,8 TR ;150 HP;1750 RPM [RE-COMR-04]', 'BIANUAL', '2025-10-07'], ['COMPRESOR RECIPROCANTE 03 VILTER 123,8 TR ;150 HP;1750 RPM [RE-COMR-04]', 'ANUAL', '2026-04-07'], ['COMPRESOR RECIPROCANTE 03 VILTER 123,8 TR ;150 HP;1750 RPM [RE-COMR-04]', 'SEMESTRAL', '2026-11-08'], ['COMPRESOR RECIPROCANTE 03 VILTER 123,8 TR ;150 HP;1750 RPM [RE-COMR-04]', 'TRIMESTRAL', '2026-11-10'], ['CONDENSADOR EVAPORATIVO 1 BAUER 17085761 1.85 MPA MOTOR 440V [RE-CON-02]', 'BIANUAL', '2025-10-08'], ['CONDENSADOR EVAPORATIVO 1 BAUER 17085761 1.85 MPA MOTOR 440V [RE-CON-02]', 'SEMESTRAL', '2026-10-10'], ['CONDENSADOR EVAPORATIVO 2 BAUER 300 PSIG ;200 TR [RE-CON-03]', 'BIANUAL', '2025-03-19'], ['CONDENSADOR EVAPORATIVO 2 BAUER 300 PSIG ;200 TR [RE-CON-03]', 'SEMESTRAL', '2026-09-20'], ['REFRIGERACION CAVA OREO EVAPORADOR 1 KRACK 2 HP [RE-EVA-01] 8010-00015', 'TRIMESTRAL', '2026-11-28'], ['REFRIGERACION CAVA OREO EVAPORADOR 2 KRACK 2 HP [RE-EVA-02] 8010-00016', 'TRIMESTRAL', '2026-12-11'], ['REFRIGERACION CAVA OREO EVAPORADOR 3 KRACK 2 HP [RE-EVA-03] 8010-00017', 'TRIMESTRAL', '2026-11-14'], ['REFRIGERACION CAVA OREO EVAPORADOR 4 KRACK 2 HP [RE-EVA-04] 8010-00018', 'TRIMESTRAL', '2026-12-15'], ['REFRIGERACION CAVA 1 EVAPORADOR 1 KRACK 1/2 HP [RE-EVA-05] 8010-00007', 'TRIMESTRAL', '2026-11-10'], ['REFRIGERACION CAVA 1 EVAPORADOR 2 KRACK 1/2 HP [RE-EVA-06] 8010-00008', 'TRIMESTRAL', '2026-12-15'], ['REFRIGERACION CAVA 2 EVAPORADOR 1 KRACK 22 TR - TEM EVAP 22 °F- [RE-EVA-07] 8010-00009', 'TRIMESTRAL', '2026-11-17'], ['REFRIGERACION CAVA 2 EVAPORADOR 2 KRACK 1/2 HP [RE-EVA-08] 8010-00010', 'TRIMESTRAL', '2026-12-19'], ['REFRIGERACION CAVA 3 EVAPORADOR 1 KRACK 1/2 HP [RE-EVA-09] 8010-00011', 'TRIMESTRAL', '2026-11-24'], ['REFRIGERACION CAVA 3 EVAPORADOR 2 KRACK 22 TR - 22°F [RE-EVA-10] 8010-00012', 'TRIMESTRAL', '2026-12-22'], ['REFRIGERACION CAVA 4 EVAPORADOR 1 KRACK 1/2 HP [RE-EVA-11] 8010-00013', 'TRIMESTRAL', '2026-11-24'], ['REFRIGERACION CAVA 4 EVAPORADOR 2 KRACK 22 TR - 22 °F [RE-EVA-12] 8010-00014', 'TRIMESTRAL', '2026-12-26'], ['REFRIGERACION MUELLE 1 KRACK 1/3 HP [RE-EVA-13] 8010-00022', 'TRIMESTRAL', '2026-12-01'], ['REFRIGERACION MUELLE 2 KRACK 1/3 HP [RE-EVA-14] 8010-00023', 'TRIMESTRAL', '2026-12-29'], ['REFRIGERACION MUELLE 3 KRACK 1/3 HP [RE-EVA-15] 8010-00024', 'TRIMESTRAL', '2026-11-03'], ['REFRIGERACION MUELLE 4 KRACK 1/3 HP [RE-EVA-16] 8010-00025', 'TRIMESTRAL', '2026-12-04'], ['REFRIGERACION CAVA DE RETENIDOS EVAPORADOR KRACK 1/3 HP [RE-EVA-17] 8010-00021', 'TRIMESTRAL', '2026-11-13'], ['REFRIGERACION CAVA DE VISCERAS BLANCAS EVAPORADOR KRACK 8 TR- [RE-EVA-18] 8010-00020', 'TRIMESTRAL', '2026-12-12'], ['REFRIGERACION CAVA DE PATAS Y CABEZAS EVAPORADOR KRACK 1/3 HP [RE-EVA-19] 8010-00019', 'TRIMESTRAL', '2026-11-17'], ['REFRIGERACION CAVA 5 CON 4 EVAPORADORES CABERO (A21-ES-2801-01-1-4) Y (A21-ES-2801-01-5-8) 38 TR- 169 BOBIBNOS DE 250 KG C/U DE 40 °C A 7°C [RE-EVA-20]', 'TRIMESTRAL', '2026-12-05'], ['REFRIGERACION CAVA 6A CON 4 EVAPORADORES CABERO (A21-ES-2801-02-1-4) Y (A21-ES-2801-02-5-8) 22 TR - 84 BOBIBNOS DE 250 KG C/U DE 40 °C A 7°C [RE-EVA-22]', 'TRIMESTRAL', '2026-11-10'], ['REFRIGERACION CAVA 6B CON 4 EVAPORADORES CABERO (A21-ES-2801-02-1-4) Y (A21-ES-2801-02-5-8) 22 TR - 84 BOBIBNOS DE 250 KG C/U DE 40°C A 7°C [RE-EVA-24]', 'TRIMESTRAL', '2026-12-08'], ['REFRIGERACION CAVA 7 CON 4 EVAPORADORES CABERO (A21-ES-2801-01-1-4) Y (A21-ES-2801-01-5-8) 36 TR - 147 BOBIBNOS DE 250 KG C/U DE 40 °C A 7°C [RE-EVA-26]', 'TRIMESTRAL', '2026-11-17'], ['REFRIGERACION FREON CAVA DE ACONDICIONAMIENTO DE VISCERAS HISPANIA EVAPORADOR 1- 24.75 KW [RE-EVA-28]', 'TRIMESTRAL', '2026-12-15'], ['REFRIGERACION FREON CAVA DE RECEPCION DE VISCERAS ROJAS HISPANIA 24.75 KW [RE-EVA-29]', 'TRIMESTRAL', '2026-11-21'], ['TANQUE ECONOMEIZER [RE-TEC-01]', 'ANUAL', '2026-10-20'], ['TANQUE ECONOMEIZER [RE-TEC-01]', 'SEMESTRAL', '2026-10-22'], ['TANQUE ECONOMEIZER [RE-TEC-01]', 'TRIMESTRAL', '2026-12-22'], ['TANQUE RECIRCULADOR DE AMONIACO 1 OREO [RE-TRE-01] 8010-00036', 'ANUAL', '2026-04-21'], ['TANQUE RECIRCULADOR DE AMONIACO 1 OREO [RE-TRE-01] 8010-00036', 'SEMESTRAL', '2026-10-23'], ['TANQUE RECIRCULADOR DE AMONIACO 1 OREO [RE-TRE-01] 8010-00036', 'TRIMESTRAL', '2026-11-24'], ['TANQUE RECIRCULADOR DE AMONIACO 3 300 TR [RE-TRE-03]', 'ANUAL', '2026-10-22'], ['TANQUE RECIRCULADOR DE AMONIACO 3 300 TR [RE-TRE-03]', 'SEMESTRAL', '2026-10-24'], ['TANQUE RECIRCULADOR DE AMONIACO 3 300 TR [RE-TRE-03]', 'TRIMESTRAL', '2026-12-22'], ['TANQUE RECIBIDOR HORIZONTAL AMONIACO 80 T.R [RE-TRE-04]', 'ANUAL', '2026-04-26'], ['TANQUE RECIBIDOR HORIZONTAL AMONIACO 80 T.R [RE-TRE-04]', 'SEMESTRAL', '2026-10-28'], ['TANQUE RECIBIDOR HORIZONTAL AMONIACO 80 T.R [RE-TRE-04]', 'TRIMESTRAL', '2026-11-28'], ['REFRIGERACION FREON CAVA DE LENGUAS VISCERAS#3 COPELAND SCROLL 17CA2564D 23.84 METROS CUBICOS/ HORA [VS-CAV-02]', 'TRIMESTRAL', '2026-12-29'], ['PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 1 METECNO 4 SECCIONES [VS-PUS-01]', 'ANUAL', '2026-10-28'], ['PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 1 METECNO 4 SECCIONES [VS-PUS-01]', 'SEMESTRAL', '2026-10-30'], ['PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 1 METECNO 4 SECCIONES [VS-PUS-01]', 'TRIMESTRAL', '2026-12-01'], ['PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 4 METECNO 4 SECCIONES [VS-PUS-04]', 'ANUAL', '2026-04-01'], ['PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 4 METECNO 4 SECCIONES [VS-PUS-04]', 'SEMESTRAL', '2026-10-03'], ['PUERTAS SECCIONALES MUELLE SUBPRODUCTOS 4 METECNO 4 SECCIONES [VS-PUS-04]', 'TRIMESTRAL', '2026-12-01'], ['TABLERO ELECTRICO REFRIGERACION MUELLE 5 Y 6 220V; 1AMP [ZPB-TER-01]', 'ANUAL', '2026-10-04'], ['TABLERO ELECTRICO REFRIGERACION MUELLE 5 Y 6 220V; 1AMP [ZPB-TER-01]', 'SEMESTRAL', '2026-10-07'], ['TABLERO ELECTRICO REFRIGERACION MUELLE 5 Y 6 220V; 1AMP [ZPB-TER-01]', 'TRIMESTRAL', '2026-11-06'], ['TABLERO ELECTRICO REFRIGERACION MUELLE 7 Y PASILLO 220V; 50AMP [ZPB-TER-02]', 'ANUAL', '2026-04-07'], ['TABLERO ELECTRICO REFRIGERACION MUELLE 7 Y PASILLO 220V; 50AMP [ZPB-TER-02]', 'SEMESTRAL', '2026-10-09'], ['TABLERO ELECTRICO REFRIGERACION MUELLE 7 Y PASILLO 220V; 50AMP [ZPB-TER-02]', 'TRIMESTRAL', '2026-12-08'], ['TABLERO ELECTRICO REFRIGERACION CAVA 12 EVAP 1 220V, 40 AMP [ZPD-TER-01]', 'ANUAL', '2026-10-11'], ['TABLERO ELECTRICO REFRIGERACION CAVA 12 EVAP 1 220V, 40 AMP [ZPD-TER-01]', 'SEMESTRAL', '2026-10-14'], ['TABLERO ELECTRICO REFRIGERACION CAVA 12 EVAP 1 220V, 40 AMP [ZPD-TER-01]', 'TRIMESTRAL', '2026-11-13'], ['TABLERO ELECTRICO REFRIGERACION CAVA 12 EVAP 2 220V, 40 AMP [ZPD-TER-01]', 'ANUAL', '2026-04-12'], ['TABLERO ELECTRICO REFRIGERACION CAVA 12 EVAP 2 220V, 40 AMP [ZPD-TER-01]', 'SEMESTRAL', '2026-10-14'], ['TABLERO ELECTRICO REFRIGERACION CAVA 12 EVAP 2 220V, 40 AMP [ZPD-TER-01]', 'TRIMESTRAL', '2026-12-12'], ['TABLERO ELECTRICO REFRIGERACION CAVA CER 220 V ,150 AMP [ZPD-TER-03]', 'ANUAL', '2026-10-25'], ['TABLERO ELECTRICO REFRIGERACION CAVA CER 220 V ,150 AMP [ZPD-TER-03]', 'SEMESTRAL', '2026-10-28'], ['TABLERO ELECTRICO REFRIGERACION CAVA CER 220 V ,150 AMP [ZPD-TER-03]', 'TRIMESTRAL', '2026-11-27'], ['TABLERO ELECTRICO REFRIGERACION FREON TUNEL DE CONGELACION 440V, 100 AMP [ZPD-TER-04]', 'ANUAL', '2026-04-05'], ['TABLERO ELECTRICO REFRIGERACION FREON TUNEL DE CONGELACION 440V, 100 AMP [ZPD-TER-04]', 'SEMESTRAL', '2026-10-07'], ['TABLERO ELECTRICO REFRIGERACION FREON TUNEL DE CONGELACION 440V, 100 AMP [ZPD-TER-04]', 'TRIMESTRAL', '2026-12-05'], ['TABLERO ELECTRICO REFRIGERACION SISTEMA AMONIACO #1 800 AMP; 440V [ZSA-TER-01]', 'ANUAL', '2026-10-06'], ['TABLERO ELECTRICO REFRIGERACION SISTEMA AMONIACO #1 800 AMP; 440V [ZSA-TER-01]', 'SEMESTRAL', '2026-10-08'], ['TABLERO ELECTRICO REFRIGERACION SISTEMA AMONIACO #1 800 AMP; 440V [ZSA-TER-01]', 'TRIMESTRAL', '2026-11-10'], ['TABLERO ELECTRICO REFRIGERACION COMPRESOR RECIPROCANTE#2 250AMP; 440V [ZSA-TER-02]', 'ANUAL', '2026-12-08'], ['TABLERO ELECTRICO REFRIGERACION COMPRESOR RECIPROCANTE#2 250AMP; 440V [ZSA-TER-02]', 'SEMESTRAL', '2026-12-10'], ['TABLERO ELECTRICO REFRIGERACION COMPRESOR RECIPROCANTE#2 250AMP; 440V [ZSA-TER-02]', 'TRIMESTRAL', '2026-12-08'], ['TABLERO ELECTRICO REFRIGERACION 03 SISTEMA DE AMONIACO#2 440V; 500 AMP [ZSA-TER-03]', 'ANUAL', '2026-04-13'], ['TABLERO ELECTRICO REFRIGERACION 03 SISTEMA DE AMONIACO#2 440V; 500 AMP [ZSA-TER-03]', 'SEMESTRAL', '2026-08-19'], ['TABLERO ELECTRICO REFRIGERACION 03 SISTEMA DE AMONIACO#2 440V; 500 AMP [ZSA-TER-03]', 'TRIMESTRAL', '2026-11-17'], ['TANQUE RECIRCULADOR DE AMONIACO 2 CAVAS [RE-TRE-02] 8010-00037', 'ANUAL', '2026-07-19'], ['TANQUE RECIRCULADOR DE AMONIACO 2 CAVAS [RE-TRE-02] 8010-00037', 'SEMESTRAL', '2026-10-21'], ['TANQUE RECIRCULADOR DE AMONIACO 2 CAVAS [RE-TRE-02] 8010-00037', 'TRIMESTRAL', '2026-12-19'], ['SIERRA CIRCULAR 03 JARVIS 115166 1700W [LO-SIE-01]', 'ANUAL', '2026-07-05'], ['SIERRA CIRCULAR 03 JARVIS 115166 1700W [LO-SIE-01]', 'SEMESTRAL', '2026-10-07'], ['SIERRA CIRCULAR 04 JARVIS JARVIS 174419 1700 W [LO-SIE-02]', 'ANUAL', '2026-07-12'], ['SIERRA CIRCULAR 04 JARVIS JARVIS 174419 1700 W [LO-SIE-02]', 'SEMESTRAL', '2026-09-12']]

def migrar_log_fechas():
    nombre = "log_fechas_2027_12_29"
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS migraciones (nombre TEXT PRIMARY KEY)")
        cur.execute("SELECT 1 FROM migraciones WHERE nombre=%s", (nombre,))
        if cur.fetchone():
            cur.close(); conn.close(); return
        cur.execute("SELECT id,descripcion,intervenciones FROM equipos WHERE area_id='LOG'")
        existing = {x["descripcion"]: x for x in cur.fetchall()}
        cambios = {}
        for desc, frec, fecha in LOG_FECHAS_2027:
            q = existing.get(desc)
            if not q: continue
            ivs = cambios.setdefault(q["id"], q["intervenciones"] if isinstance(q["intervenciones"], list) else json.loads(q["intervenciones"] or "[]"))
            for iv in ivs:
                if iv.get("frecuencia") == frec and not iv.get("ultima_fecha"):
                    iv["ultima_fecha"] = fecha
        for eid, ivs in cambios.items():
            cur.execute("UPDATE equipos SET intervenciones=%s WHERE id=%s", (json.dumps(ivs), eid))
        cur.execute("INSERT INTO migraciones (nombre) VALUES (%s)", (nombre,))
        conn.commit(); cur.close(); conn.close()
    except Exception as ex:
        print("migrar_log_fechas error:", ex)

LB_FECHAS_PEDIDO = [['CORTA PATAS 1 JARVIS 102879 1.5 SEC TIEMPO DE CORTE CIRCULAR [BS-COP-01] 8010-00052', 'ANUAL', '2025-10-03'], ['POLIPASTO LAVADO DE POLEAS KAIXUN [BS-PLP-02]', 'ANUAL', '2025-10-10'], ['UNIDAD POTENCIA 5 HIDRAULICA MAQUINA CORTA CABEZAS', 'ANUAL', '2025-11-23'], ['UNIDAD POTENCIA 2 HIDRAULICA TIJERAS CORTAPATAS MOTOR 15 HP ,132 M [BS-UPO-02] 8010-00145', 'ANUAL', '2025-12-23'], ['CUCHILLO NEUMATICO 7 JARVIS 153172 0.55 HP/ 410 W [BS-CUN-07]', 'BIMENSUAL', '2026-08-03'], ['SIERRA PECHO 001 JARVIS 102712 750 FT/MIN [BS-SIE-03] 8010-00047', 'BIMENSUAL', '2026-10-05'], ['PISTOLA DE NOQUEO 002 (LOCAL) JARVIS USSS-1 LOCAL 160-190 PSI [BS-PIS-04]', 'BIMENSUAL', '2026-10-13'], ['DESPEZUÑADORA ELECTRICA ASERAGRO 101 500 PATAS * HORA (2 HP - 220 V- 90 PSI) [DS-DES-03]', 'BIMENSUAL', '2026-10-22'], ['UNIDAD POTENCIA 1 HIDRAULICA DESOLLADO PIELADORA [BS-UPO-01] 8010-00146', 'CUATRIMESTRAL', '2026-08-22'], ['PISTOLA DE NOQUEO 002 (LOCAL) JARVIS USSS-1 LOCAL 160-190 PSI [BS-PIS-04]', 'MENSUAL', '2026-10-13'], ['CUCHILLO NEUAMTICO 12 JARVIS 183229 0.7 HP 522 W ; 55 PSI [BS-CUN-12]', 'MENSUAL', '2026-11-10'], ['BOMBA CENTRIGUGA CALDERA 01 WEG 1056286329 4.5 KW; 6HP [ZDC-BOM-01]', 'MENSUAL', '2026-11-17'], ['BOMBA CENTRIGUGA CALDERA 02 WEG 1017851264 4.5KW; 6HP [ZDC-BOM-02]', 'MENSUAL', '2026-11-17'], ['TRANSFERENCIA MECANICA 1 "MOTOREDUCTOR SEW-EURODRIVE [BS-TRA-01]', 'MENSUAL', '2026-11-17'], ['TRANSFERENCIA MECANICA 2 MOTOREDUCTOR SEW-EURODRIVE [BS-TRA-02]', 'MENSUAL', '2026-11-17'], ['DESOLLADORA [BS-MDE-01] 8020-00036', 'MENSUAL', '2026-11-20'], ['IZADO DE BOVINOS MOTOREDUCTOR SEW 9.2 KW [BS-IZA-01] 8020-00002', 'MENSUAL', '2026-11-20'], ['SIERRA DE CANALES 001 JARVIS 121203 400-600 CORTES CUERPOS POR CUCHILLA [BS-SIE-04] 8010-00042', 'MENSUAL', '2026-11-20'], ['SIERRA DE CANALES 003 JARVIS 121281 400-600 CORTES CUERPOS POR CUCHILLA [EM-SIE-2] 8010-00049', 'MENSUAL', '2026-11-20'], ['CUCHILLO NEUMATICO 9 JARVIS 161947 0.55 HP / 140W ; 90 PSI [BS-CUN-09]', 'MENSUAL', '2026-11-23'], ['CUCHILLO NEUAMTICO 10 JARVIS 161984 0.55 HP/140 W ; 90 PSI [BS-CUN-10]', 'MENSUAL', '2026-11-26'], ['CALDERA 1 TERMO VAPOR 005-12 / 150 BHP [BS-CAL-01] 8010-00001', 'SEMESTRAL', '2026-04-02'], ['PISTOLA ATURDIDORA 01 ACCLES Y SHELVOKE 37883 1 CARTUCHO [BS-PIA-01] 8010-00296', 'SEMESTRAL', '2026-06-01'], ['MAQUINA LAVA LIBROS (02) "CUAJOS" ASERAGRO 0033 100 LIBRILLOS HORA [VB-MLV-05]', 'SEMESTRAL', '2026-06-15'], ['LAVADORA INDUSTRIAL DANUBE 19061952 25 KG [BS-LAV-02]', 'SEMESTRAL', '2026-06-22'], ['PISTOLA ATURDIDORA 02 ACCLES Y SHELVOKE 3218 1 CARTUCHO .22 [BS-PIA-02]', 'SEMESTRAL', '2026-06-29'], ['SIERRA DE CANALES 003 JARVIS 121281 400-600 CORTES CUERPOS POR CUCHILLA [EM-SIE-2] 8010-00049', 'SEMESTRAL', '2026-06-30'], ['SIERRA DE CANALES 003 JARVIS 121281 400-600 CORTES CUERPOS POR CUCHILLA [EM-SIE-2] 8010-00049', 'TRIMESTRAL', '2026-07-02'], ['PLATAFORMA EMERGENCIA 01 SIERRA CANAL [EM-PLA-01]', 'TRIMESTRAL', '2026-09-04'], ['PLATAFORMA EMERGENCIA 02 SIERRA PECHO [EM-PLA-02]', 'TRIMESTRAL', '2026-09-04'], ['DESCORNADORA JARVIS 1,5 SEC POR CORTE CIRCULAR [BS-DES-01] 8010-00056', 'TRIMESTRAL', '2026-10-22'], ['PLATAFORMA NO.19 FIJA APLICACION ACIDO LACTICO FIJA SENCILLA [BS-PLA-19] 8020-00023', 'TRIMESTRAL', '2026-09-24'], ['PISTOLA ATURDIDORA 02 ACCLES Y SHELVOKE 3218 1 CARTUCHO .22 [BS-PIA-02]', 'TRIMESTRAL', '2026-09-29'], ['AFILADOR DE CUCHILLAS JARVIS 102901 115 V [BS-AFI-01] 8010-00050', 'ANUAL', '2026-01-25'], ['DESCORNADORA KENTMASTER 24243 [BS-DES-02]', 'ANUAL', '2026-01-28'], ['CUCHILLO NEUAMTICO 12 JARVIS 183229 0.7 HP 522 W ; 55 PSI [BS-CUN-12]', 'BIMENSUAL', '2026-11-10'], ['SIERRA PECHO 002 JARVIS 103051 750 FT / MIN [BS-SIE-02] 8010-00041', 'BIMENSUAL', '2026-11-16'], ['SECADORA INDUSTRIAL BYC TECHNOLOGIES 009262 50 LIBRAS [BS-SEC-01]', 'BIMENSUAL', '2026-11-20'], ['SECADORA INDUSTRIAL DANUBE B102144724 550 L [BS-SEC-02]', 'BIMENSUAL', '2026-11-20'], ['CUCHILLO NEUMATICO 9 JARVIS 161947 0.55 HP / 140W ; 90 PSI [BS-CUN-09]', 'BIMENSUAL', '2026-11-23'], ['CUCHILLO NEUAMTICO 10 JARVIS 161984 0.55 HP/140 W ; 90 PSI [BS-CUN-10]', 'BIMENSUAL', '2026-11-26'], ['MAQUINA LAVA LIBROS(01) FRINOX [VB-MLV-02] 8010-00003', 'CUATRIMESTRAL', '2026-09-17'], ['CUCHILLO NEUAMTICO 10 JARVIS 161984 0.55 HP/140 W ; 90 PSI [BS-CUN-10]', 'CUATRIMESTRAL', '2026-09-18'], ['CUCHILLO NEUMATICO 9 JARVIS 161947 0.55 HP / 140W ; 90 PSI [BS-CUN-09]', 'CUATRIMESTRAL', '2026-09-23'], ['MAQUINA LAVAPANZAS (PANDOS) 01 FRINOX 100 PANZAS HORA [VB-MLV-01] 8020-00038', 'CUATRIMESTRAL', '2026-09-28'], ['CALDERA 1 TERMO VAPOR 005-12 / 150 BHP [BS-CAL-01] 8010-00001', 'MENSUAL', '2026-12-10'], ['CALDERA 2 TERMO VAPOR R 022-13 / 100 BHP [BS-CAL-02] 8010-00102', 'MENSUAL', '2026-12-10'], ['DESCENSOR DE CABEZAS [BS-DEC-01] 8020-00004', 'MENSUAL', '2026-12-10'], ['DESCENSOR DE GRILLETES 1 GRILLETE [BS-DEC-02]', 'MENSUAL', '2026-12-10'], ['CORTA PATAS 1 JARVIS 102879 1.5 SEC TIEMPO DE CORTE CIRCULAR [BS-COP-01] 8010-00052', 'SEMESTRAL', '2026-07-06'], ['CORTA PATAS 2 JARVIS 102877 1.5 SEC TIEMPO DE CORTE CIRCULAR [BS-COP-02] 8010-00053', 'SEMESTRAL', '2026-07-06'], ['FRENOS AUTOMATICOS DE RIEL [FA-LBE-01] 8020-00005', 'SEMESTRAL', '2026-07-06'], ['PELADORA DE PATAS 1 FROGOTEC 100 UNIDADES- 15 HP [LS-PEL-01] 8010-00280', 'SEMESTRAL', '2026-07-14'], ['DESOLLADORA [BS-MDE-01] 8020-00036', 'SEMESTRAL', '2026-07-22'], ['UNIDAD POTENCIA 3 HIDRAULICA DESCORNADORA MOTOR 3 HP [BS-UPO-03]', 'SEMESTRAL', '2026-07-26'], ['UNIDAD POTENCIA 5 HIDRAULICA MAQUINA CORTA CABEZAS', 'SEMESTRAL', '2026-07-29'], ['SIERRA PECHO 001 JARVIS 102712 750 FT/MIN [BS-SIE-03] 8010-00047', 'TRIMESTRAL', '2026-10-05'], ['SIERRA PECHO 002 JARVIS 103051 750 FT / MIN [BS-SIE-02] 8010-00041', 'TRIMESTRAL', '2026-10-05'], ['SIERRA PECHO 003 JARVIS 750 FT/MN [BS-SIE-10]', 'TRIMESTRAL', '2026-10-05'], ['FRENOS AUTOMATICOS DE RIEL [FA-LBE-01] 8020-00005', 'TRIMESTRAL', '2026-10-06'], ['MAQUINA LAVA OREJAS GUALDRON [VB-MLV-03] 8010-00187', 'TRIMESTRAL', '2026-10-13'], ['IZADO DE BOVINOS MOTOREDUCTOR SEW 9.2 KW [BS-IZA-01] 8020-00002', 'TRIMESTRAL', '2026-10-21'], ['SIERRA DE CANALES 002 JARVIS 121201 400-600 CORTES CUERPOS POR CUCHILLA [BS-SIE-05] 8010-00048', 'TRIMESTRAL', '2026-10-23']]
LB_DIAS_FREC = {'MENSUAL': 30, 'BIMENSUAL': 60, 'TRIMESTRAL': 90, 'CUATRIMESTRAL': 120, 'SEMESTRAL': 180, 'ANUAL': 365, 'BIANUAL': 730}

def migrar_lb_fechas_pedido():
    nombre = "lb_fechas_pedido_2026_12_29"
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS migraciones (nombre TEXT PRIMARY KEY)")
        cur.execute("SELECT 1 FROM migraciones WHERE nombre=%s", (nombre,))
        if cur.fetchone():
            cur.close(); conn.close(); return
        cur.execute("SELECT id,descripcion,intervenciones FROM equipos WHERE area_id='LB'")
        existing = {x["descripcion"]: x for x in cur.fetchall()}
        cambios = {}
        for desc, frec, fecha in LB_FECHAS_PEDIDO:
            q = existing.get(desc)
            if not q: continue
            ivs = cambios.setdefault(q["id"], q["intervenciones"] if isinstance(q["intervenciones"], list) else json.loads(q["intervenciones"] or "[]"))
            iv = next((x for x in ivs if x.get("frecuencia") == frec), None)
            if iv is None:
                ivs.append({"frecuencia": frec, "dias_ciclo": LB_DIAS_FREC[frec], "ultima_fecha": fecha})
            else:
                iv["ultima_fecha"] = fecha
        for eid, ivs in cambios.items():
            cur.execute("UPDATE equipos SET intervenciones=%s WHERE id=%s", (json.dumps(ivs), eid))
        cur.execute("INSERT INTO migraciones (nombre) VALUES (%s)", (nombre,))
        conn.commit(); cur.close(); conn.close()
    except Exception as ex:
        print("migrar_lb_fechas_pedido error:", ex)

def migrar_lb_fix_despernancador():
    nombre = "lb_fix_despernancador_2026_12_29"
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS migraciones (nombre TEXT PRIMARY KEY)")
        cur.execute("SELECT 1 FROM migraciones WHERE nombre=%s", (nombre,))
        if cur.fetchone():
            cur.close(); conn.close(); return
        cur.execute("SELECT id,descripcion,intervenciones FROM equipos WHERE area_id='LB' AND (descripcion LIKE 'DESPERNANCADOR%' OR descripcion LIKE 'DESCORNADORA JARVIS%')")
        for q in cur.fetchall():
            ivs = q["intervenciones"] if isinstance(q["intervenciones"], list) else json.loads(q["intervenciones"] or "[]")
            if q["descripcion"].startswith("DESCORNADORA"):
                ivs = [i for i in ivs if not (i.get("frecuencia") == "TRIMESTRAL" and i.get("ultima_fecha") == "2026-10-22")]
            else:
                for i in ivs:
                    if i.get("frecuencia") == "TRIMESTRAL": i["ultima_fecha"] = "2026-10-22"
            cur.execute("UPDATE equipos SET intervenciones=%s WHERE id=%s", (json.dumps(ivs), q["id"]))
        cur.execute("INSERT INTO migraciones (nombre) VALUES (%s)", (nombre,))
        conn.commit(); cur.close(); conn.close()
    except Exception as ex:
        print("migrar_lb_fix_despernancador error:", ex)

def quitar_transformador_ptap():
    nombre = "quitar_transformador_ptap_2026_12_30"
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS migraciones (nombre TEXT PRIMARY KEY)")
        cur.execute("SELECT 1 FROM migraciones WHERE nombre=%s", (nombre,))
        if cur.fetchone():
            cur.close(); conn.close(); return
        cur.execute("SELECT id FROM equipos WHERE area_id='AMB' AND descripcion LIKE 'TRANSFORMADOR PTAP MAGNETRON%'")
        ids = [r["id"] for r in cur.fetchall()]
        for i in ids:
            try: cur.execute("DELETE FROM hojas_vida WHERE equipo_id=%s", (i,))
            except Exception: conn.rollback()
            cur.execute("DELETE FROM equipos WHERE id=%s", (i,))
        cur.execute("INSERT INTO migraciones (nombre) VALUES (%s)", (nombre,))
        conn.commit(); cur.close(); conn.close()
    except Exception as ex:
        print("quitar_transformador_ptap error:", ex)

AMB_EXCEL_2026 = [['01_DISCOS DIFUSORES', [['MENSUAL', '2026-12-05'], ['ANUAL', '2026-12-01']]], ['02_BOMBA AGUA TK R-V 2 UNDS', [['MENSUAL', '2026-12-05'], ['ANUAL', '2026-06-04']]], ['03_BOMBA SUMERGIBLE RUMEN', [['MENSUAL', '2026-12-06'], ['ANUAL', '2026-12-06']]], ['04_BOMBA 2 UNDS HOMOGENIZACION -DAF', [['MENSUAL', '2026-12-07'], ['ANUAL', '2026-06-07']]], ['05_MEDIDORES CAUDAL ELECTROMAGNETICOS', [['MENSUAL', '2026-12-08'], ['SEMESTRAL', '2026-12-09'], ['ANUAL', '2026-12-07']]], ['06_DAF SUKO ENVITECH [AR-DAF-01]', [['MENSUAL', '2026-12-29'], ['TRIMESTRAL', '2026-12-29'], ['SEMESTRAL', '2026-10-30'], ['ANUAL', '2026-10-28']]], ['07_BOMBA CENTRIGUFA_LODOS DAF', [['MENSUAL', '2026-12-09'], ['SEMESTRAL', '2026-12-10']]], ['08_BOMBA DAF - BIOLOGICO', [['MENSUAL', '2026-12-12'], ['ANUAL', '2026-06-11']]], ['09_AIREADORES KAESER', [['ANUAL', '2026-12-13']]], ['10_BOMBA PULMON BIO - FQ', [['MENSUAL', '2026-12-14'], ['ANUAL', '2026-06-14']]], ['14_TABLERO PRINCIPAL', [['TRIMESTRAL', '2026-12-15']]], ['20_TAMIZ ROTATIVO RETENCION SOLIDOS PROTON 2145153 2HP [AR-TAM-01] 8010-00286', [['TRIMESTRAL', '2026-12-12'], ['SEMESTRAL', '2026-08-16'], ['ANUAL', '2026-02-12']]], ['23_BOMBA AUTOCEBANTE FILTROS', [['MENSUAL', '2026-12-16'], ['SEMESTRAL', '2026-12-17']]], ['29_AIREADORES SUMERGIBLES 2 UNDS HOMOGENIZACION', [['MENSUAL', '2026-12-19'], ['SEMESTRAL', '2026-12-20'], ['ANUAL', '2026-12-20'], ['BIANUAL', '2025-12-20']]], ['31_SCREW PRESS', [['MENSUAL', '2026-12-20'], ['TRIMESTRAL', '2026-12-19'], ['SEMESTRAL', '2026-12-23'], ['ANUAL', '2026-02-19']]], ['32_TORNILLO PRENSA', [['MENSUAL', '2026-12-21'], ['TRIMESTRAL', '2026-12-22'], ['SEMESTRAL', '2026-12-23'], ['ANUAL', '2026-02-22']]], ['17_BOMBA MULTIETAPAS -', [['MENSUAL', '2026-12-12'], ['SEMESTRAL', '2026-11-12'], ['ANUAL', '2026-01-11']]], ['11_COAGULANTE FQ', [['MENSUAL', '2026-12-26'], ['TRIMESTRAL', '2026-10-27'], ['ANUAL', '2026-09-27']]], ['12_FLOCULANTE FQ', [['MENSUAL', '2026-12-05'], ['TRIMESTRAL', '2026-11-06'], ['ANUAL', '2026-09-06']]], ['13_ACTUADOR ELECTRICO FQ', [['TRIMESTRAL', '2026-12-08']]], ['15_SONDA PORTATIL', [['ANUAL', '2026-07-14']]], ['16_FLOCULADOR', [['TRIMESTRAL', '2026-10-21']]], ['18_BOMBA TRITURADORA PIELES', [['MENSUAL', '2026-12-29'], ['TRIMESTRAL', '2026-12-01'], ['ANUAL', '2026-03-01']]], ['19_CRIBA AUTOLIMPIANTE', [['MENSUAL', '2026-12-05'], ['SEMESTRAL', '2026-10-03'], ['ANUAL', '2026-09-01']]], ['21_SONDA DE OXIGENO', [['MENSUAL', '2026-12-08'], ['TRIMESTRAL', '2026-12-08'], ['ANUAL', '2026-03-08']]], ['22_BOMBA LAVADO', [['MENSUAL', '2026-12-09'], ['SEMESTRAL', '2026-11-11'], ['ANUAL', '2026-07-08']]], ['24_BOMBA DOSIFICADORA COAGUALANTE DAF', [['MENSUAL', '2026-12-12'], ['TRIMESTRAL', '2026-10-13'], ['ANUAL', '2026-10-11']]], ['25_SISTEMA ACTUADORES NEUMUTICOS_FILTRACION', [['MENSUAL', '2026-12-13'], ['ANUAL', '2026-12-13']]], ['26_COMPRESOR NUEVO', [['MENSUAL', '2026-12-15'], ['BIMENSUAL', '2026-11-15']]], ['28_TRANSMISOR DE PRESION', [['SEMESTRAL', '2026-12-23'], ['ANUAL', '2026-02-19']]], ['30_ HOMOGENIZADOR DE LODOS', [['MENSUAL', '2026-12-22'], ['SEMESTRAL', '2026-08-26']]], ['HIDROLAVADORA ELÉCTRICA ECOMAX 3WZ-1522-3S2-220V', [['MENSUAL', '2026-12-06'], ['SEMESTRAL', '2026-09-06'], ['ANUAL', '2026-05-05']]], ['ELECTROBOMBA CENTRIFUGA CAPTACION TITULAR - 15HP', [['MENSUAL', '2026-10-29'], ['SEMESTRAL', '2026-10-29']]], ['ELECTROBOMBA CENTRIFUGA CLORO - sin datos', [['MENSUAL', '2026-11-20'], ['SEMESTRAL', '2026-11-20']]], ['ELECTROBOMBA CENTRIFUGA DESARENADOR TITULAR - 25Hp', [['MENSUAL', '2026-11-29'], ['SEMESTRAL', '2026-11-29']]], ['ELECTROBOMBA CENTRIFUGA PLANTA # 1 - 7.5HP', [['MENSUAL', '2026-12-26'], ['SEMESTRAL', '2026-12-27']]], ['ELECTROBOMBA CENTRIFUGA PLANTA # 2 - 7.5HP', [['MENSUAL', '2026-12-27'], ['SEMESTRAL', '2026-08-30']]], ['ELECTROBOMBA SUMERGIBLE [AP-BSL-02]', [['MENSUAL', '2026-12-28'], ['SEMESTRAL', '2026-12-30']]], ['BOMBA DOSIFICADORA CONCEPT PLUS [AP-DOS -01]', [['MENSUAL', '2026-12-22'], ['TRIMESTRAL', '2026-12-22'], ['ANUAL', '2026-02-22']]], ['BOMBA DOSIFICADORA CONCEPT PLUS [AP-DOS -02]', [['MENSUAL', '2026-12-23'], ['TRIMESTRAL', '2026-12-22'], ['ANUAL', '2026-02-22']]], ['COMPRESOR DE PISTON HANSHIN 60 PSI [AP-CDP-02]', [['MENSUAL', '2026-12-14'], ['ANUAL', '2026-02-15']]], ['ELECTROBOMBA CENTRIFUGA CAPTACION CONTINGENCIA - 25Hp -', [['MENSUAL', '2026-10-28'], ['SEMESTRAL', '2026-10-28']]], ['ELECTROBOMBA CENTRIFUGA CONTINGENCIA - 7.5 HP', [['MENSUAL', '2026-12-27'], ['SEMESTRAL', '2026-10-28']]], ['ELECTROBOMBA CENTRIFUGA DESARENADOR CONTINGENCIA - 25Hp', [['MENSUAL', '2026-11-29'], ['SEMESTRAL', '2026-11-29']]], ['FILTRO 1 - [AP-FLT-01]', [['MENSUAL', '2026-12-14']]], ['FILTRO 2 - [AP-FLT-02]', [['MENSUAL', '2026-12-21']]], ['FILTRO 3 - [AP-FLT-03]', [['MENSUAL', '2026-12-26']]], ['FILTRO 4 - [AP-FLT-04]', [['MENSUAL', '2026-12-05']]], ['FILTRO 5 - [AP-FLT-05]', [['MENSUAL', '2026-12-13']]], ['FILTRO 6 -[AP-FLT-06]', [['MENSUAL', '2026-12-14']]]]

AMB_DIAS = {'MENSUAL': 30, 'BIMENSUAL': 60, 'TRIMESTRAL': 90, 'CUATRIMESTRAL': 120, 'SEMESTRAL': 180, 'ANUAL': 365, 'BIANUAL': 730}

def migrar_amb_excel():
    nombre = "amb_excel_2026_12_30"
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS migraciones (nombre TEXT PRIMARY KEY)")
        cur.execute("SELECT 1 FROM migraciones WHERE nombre=%s", (nombre,))
        if cur.fetchone():
            cur.close(); conn.close(); return
        cur.execute("SELECT id,descripcion,intervenciones FROM equipos WHERE area_id='AMB'")
        existing = cur.fetchall()
        for desc, ivs in AMB_EXCEL_2026:
            for q in [x for x in existing if x["descripcion"] == desc]:
                viejas = q["intervenciones"] if isinstance(q["intervenciones"], list) else json.loads(q["intervenciones"] or "[]")
                nuevas = {i["frecuencia"]: i for i in viejas}
                for frec, fecha in ivs:
                    iv = nuevas.get(frec) or {"frecuencia": frec, "dias_ciclo": AMB_DIAS[frec]}
                    if fecha and not iv.get("ultima_fecha"): iv["ultima_fecha"] = fecha
                    nuevas[frec] = iv
                cur.execute("UPDATE equipos SET intervenciones=%s WHERE id=%s", (json.dumps(list(nuevas.values())), q["id"]))
        cur.execute("INSERT INTO migraciones (nombre) VALUES (%s)", (nombre,))
        conn.commit(); cur.close(); conn.close()
    except Exception as ex:
        print("migrar_amb_excel error:", ex)

CO_SERV_2026 = [['BASCULA PARA GANADO EN PIE 1 TRU TEST [CO-BAS-01] 8010-00291', [['MENSUAL', '2026-12-27'], ['SEMESTRAL', '2026-10-28'], ['ANUAL', '2026-09-27']]], ['BASCULA PARA GANADO EN PIE 2 TRU TEST [CO-BAS-02] 8010-00291', [['MENSUAL', '2026-12-28'], ['SEMESTRAL', '2026-11-28'], ['ANUAL', '2026-06-28']]], ['BOMBA HIDROFLOW (BAÑADERA) BARNES 15 HP [CO-BOM-01]', [['MENSUAL', '2026-12-05'], ['SEMESTRAL', '2026-08-05']]], ['BOMBA HIDROFLOW (BAÑADERA) BARNES 15 HP [CO-BOM-02]', [['MENSUAL', '2026-12-05'], ['SEMESTRAL', '2026-12-06']]], ['PESA DE CORRALES 20 KG [CO-PEP-01] 8080-00058', [['ANUAL', '2026-06-14']]], ['BOMBA CENTRIFUGA ARCO DESINFECCION 5-1 PEDROLLO 231132 0.85 HP [CO-BOM-04]', [['ANUAL', '2026-07-12']]], ['BOMBA HIDROFLOW (BAÑADERA) BARNES 15 HP [CO-BOM-03]', [['MENSUAL', '2026-12-12'], ['SEMESTRAL', '2026-12-13']]], ['CAMPO FOTOVOLTAICO SSCR-93 ( 1363 PANELES SOLARES ) TRINA SOLAR 729,205 KW [SU-FOT-01]', [['TRIMESTRAL', '2026-10-21'], ['SEMESTRAL', '2026-12-23'], ['ANUAL', '2026-09-20']]], ['CELDA DE SECCIONAMIENTO DEMITAS [SU-CEL-01] 8010-00150', [['SEMESTRAL', '2026-10-14'], ['ANUAL', '2026-09-13']]], ['TRANSFORMADOR MAGNETRON 150 KVA [AD-TRA-01] 8010-00094', [['MENSUAL', '2026-12-14'], ['SEMESTRAL', '2026-08-19'], ['ANUAL', '2026-10-13']]], ['TRANSFORMADOR EL WATTIO 242911 112.5 KVA [SU-TRA-02] 8010-00297', [['MENSUAL', '2026-12-26'], ['SEMESTRAL', '2026-09-26'], ['ANUAL', '2026-10-25']]], ['TRANSFORMADOR DE 75 KVA TPL 735550 75 KVA [AD-TRA-02]', [['MENSUAL', '2026-12-16'], ['SEMESTRAL', '2026-08-19'], ['ANUAL', '2026-07-15']]], ['TRANSFORMADOR PRINCIPAL MAGNETRON 1600 KVA [SU-TRA-01] 8010-00096', [['MENSUAL', '2026-12-27'], ['SEMESTRAL', '2026-11-27'], ['ANUAL', '2026-09-27']]], ['TRANSFORMADOR EL WATTIO 112.5 KVA DESPOSTE', [['MENSUAL', '2026-12-12'], ['SEMESTRAL', '2026-08-15'], ['ANUAL', '2026-02-11']]], ['TRANSFORMADOR (CONTINGENCIA) MAGNETRON- TPL 507501 112.5 KVA [MA-TRA-01] 8010-00095', [['MENSUAL', '2026-12-19'], ['SEMESTRAL', '2026-08-22'], ['ANUAL', '2026-12-20']]]]

def migrar_co_serv():
    nombre = "co_serv_2026_12_30"
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS migraciones (nombre TEXT PRIMARY KEY)")
        cur.execute("SELECT 1 FROM migraciones WHERE nombre=%s", (nombre,))
        if cur.fetchone():
            cur.close(); conn.close(); return
        cur.execute("SELECT id,descripcion,intervenciones FROM equipos WHERE area_id IN ('CO','SERV')")
        existing = cur.fetchall()
        for desc, ivs in CO_SERV_2026:
            for q in [x for x in existing if x["descripcion"] == desc]:
                viejas = q["intervenciones"] if isinstance(q["intervenciones"], list) else json.loads(q["intervenciones"] or "[]")
                nuevas = {i["frecuencia"]: i for i in viejas}
                for frec, fecha in ivs:
                    iv = nuevas.get(frec) or {"frecuencia": frec, "dias_ciclo": AMB_DIAS[frec]}
                    if fecha and not iv.get("ultima_fecha"): iv["ultima_fecha"] = fecha
                    nuevas[frec] = iv
                cur.execute("UPDATE equipos SET intervenciones=%s WHERE id=%s", (json.dumps(list(nuevas.values())), q["id"]))
        cur.execute("INSERT INTO migraciones (nombre) VALUES (%s)", (nombre,))
        conn.commit(); cur.close(); conn.close()
    except Exception as ex:
        print("migrar_co_serv error:", ex)

AMB_PTAP = ['ELECTROBOMBA CENTRIFUGA CAPTACION TITULAR - 15HP', 'ELECTROBOMBA CENTRIFUGA CLORO - sin datos', 'ELECTROBOMBA CENTRIFUGA DESARENADOR TITULAR - 25Hp', 'ELECTROBOMBA CENTRIFUGA PLANTA # 1 - 7.5HP', 'ELECTROBOMBA CENTRIFUGA PLANTA # 2 - 7.5HP', 'ELECTROBOMBA SUMERGIBLE [AP-BSL-02]', 'BASCULA PTAP TRUMAX 100 KL [AP-BAS-01] 8010-00294', 'TABLERO DE POTENCIA DESARENADOR 70*50*20 10 AMP, 440 -220 VOL [DES-TPD-01]', 'PLANTA DE EMERGENCIA PTAP PERKINS 75 KVA [AP-PDE-01] 8010-00099', 'BOMBA DOSIFICADORA CONCEPT PLUS [AP-DOS -01]', 'BOMBA DOSIFICADORA CONCEPT PLUS [AP-DOS -02]', 'ELECTROBOMBA CENTRIFUGA CAPTACION CONTINGENCIA - 25Hp -', 'ELECTROBOMBA CENTRIFUGA CONTINGENCIA - 7.5 HP', 'ELECTROBOMBA CENTRIFUGA DESARENADOR CONTINGENCIA - 25Hp', 'FILTRO 1 - [AP-FLT-01]', 'FILTRO 2 - [AP-FLT-02]', 'FILTRO 3 - [AP-FLT-03]', 'FILTRO 4 - [AP-FLT-04]', 'FILTRO 5 - [AP-FLT-05]', 'FILTRO 6 -[AP-FLT-06]', 'COMPRESOR DE PISTON HANSHIN 60 PSI [AP-CDP-02]']

def migrar_amb_planta():
    nombre = "amb_planta_2026_12_30"
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS migraciones (nombre TEXT PRIMARY KEY)")
        cur.execute("SELECT 1 FROM migraciones WHERE nombre=%s", (nombre,))
        if cur.fetchone():
            cur.close(); conn.close(); return
        cur.execute("UPDATE equipos SET planta='PTAR' WHERE area_id='AMB'")
        cur.execute("UPDATE equipos SET planta='PTAP' WHERE area_id='AMB' AND descripcion = ANY(%s)", (AMB_PTAP,))
        cur.execute("INSERT INTO migraciones (nombre) VALUES (%s)", (nombre,))
        conn.commit(); cur.close(); conn.close()
    except Exception as ex:
        print("migrar_amb_planta error:", ex)

SEP_UNIDADES = [
    # (id, [(descripcion, codigo)])  -> la primera unidad conserva el id original
    (289, [("REFRIGERACION CAVA 5 EVAPORADOR %d CABERO [RE-EVA-20-E%d]" % (n, n), "RE-EVA-20-E%d" % n) for n in range(1, 5)]),
    (290, [("REFRIGERACION CAVA 6A EVAPORADOR %d CABERO [RE-EVA-22-E%d]" % (n, n), "RE-EVA-22-E%d" % n) for n in range(1, 5)]),
    (291, [("REFRIGERACION CAVA 6B EVAPORADOR %d CABERO [RE-EVA-24-E%d]" % (n, n), "RE-EVA-24-E%d" % n) for n in range(1, 5)]),
    (292, [("REFRIGERACION CAVA 7 EVAPORADOR %d CABERO [RE-EVA-26-E%d]" % (n, n), "RE-EVA-26-E%d" % n) for n in range(1, 5)]),
    (293, [("REFRIGERACION CAVA 8 EVAPORADOR %d CABERO 28.2 KW [DS-CAV-08-E%d]" % (n, n), "DS-CAV-08-E%d" % n) for n in range(1, 3)]),
    (294, [("REFRIGERACION CAVA 9 EVAPORADOR %d CABERO 28.2KW [DS-CAV-09-E%d]" % (n, n), "DS-CAV-09-E%d" % n) for n in range(1, 3)]),
    (295, [("REFRIGERACION CAVA 10 EVAPORADOR %d CABERO 28.2KW [DS-CAV-10-E%d]" % (n, n), "DS-CAV-10-E%d" % n) for n in range(1, 3)]),
    (194, [("02_BOMBA AGUA TK ROJAS", None), ("02_BOMBA AGUA TK VERDES", None)]),
    (196, [("04_BOMBA 1 HOMOGENIZACION -DAF", None), ("04_BOMBA 2 HOMOGENIZACION -DAF", None)]),
    (197, [("05_MEDIDOR CAUDAL ELECTROMAGNETICO HOMOGENIZACION", None), ("05_MEDIDOR CAUDAL ELECTROMAGNETICO FISICOQUIMICO", None)]),
    (206, [("29_AIREADOR SUMERGIBLE 1 HOMOGENIZACION", None), ("29_AIREADOR SUMERGIBLE 2 HOMOGENIZACION", None)]),
    # evaporador 2 de la cava de visceras: el equipo 305 ya es el evaporador 1
    (305, [(None, None), ("REFRIGERACION FREON CAVA DE ACONDICIONAMIENTO DE VISCERAS HISPANIA EVAPORADOR 2- 24.75 KW [RE-EVA-28-E2]", "RE-EVA-28-E2")]),
]

def migrar_separar_unidades():
    nombre = "separar_unidades_2026_12_30"
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS migraciones (nombre TEXT PRIMARY KEY)")
        cur.execute("SELECT 1 FROM migraciones WHERE nombre=%s", (nombre,))
        if cur.fetchone():
            cur.close(); conn.close(); return
        for eid, unidades in SEP_UNIDADES:
            cur.execute("SELECT * FROM equipos WHERE id=%s", (eid,))
            orig = cur.fetchone()
            if not orig: continue
            for i, (desc, cod) in enumerate(unidades):
                if i == 0:
                    if desc:
                        cur.execute("UPDATE equipos SET descripcion=%s, codigo=%s WHERE id=%s", (desc, cod, eid))
                    continue
                cur.execute("SELECT COALESCE(MAX(id),0)+1 AS nid FROM equipos")
                nid = cur.fetchone()["nid"]
                cur.execute("INSERT INTO equipos (id,area_id,categoria,descripcion,codigo,intervenciones,planta) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                            (nid, orig["area_id"], orig["categoria"], desc, cod if cod else orig["codigo"], json.dumps(orig["intervenciones"]), orig.get("planta")))
        cur.execute("INSERT INTO migraciones (nombre) VALUES (%s)", (nombre,))
        conn.commit(); cur.close(); conn.close()
    except Exception as ex:
        print("migrar_separar_unidades error:", ex)

CODIGOS_NUEVOS = [[1,"BS-AFI-01","BN-AFI-01"],[2,"BS-BOM-05","BN-BOM-05"],[3,"BS-BOM-04","BN-BOS-02"],[4,"BS-NOQ-01","BN-NOQ-01"],[5,"BS-CAL-01","BN-CAL-01"],[6,"BS-COM-01","BN-COM-01"],[7,"BS-COM-02","BN-COM-02"],[8,"BS-COM-04","BN-COM-04"],[9,"BS-COP-01","BN-COP-01"],[10,"BS-COP-02","BN-COP-02"],[11,"BS-CUN-10","BN-CUN-10"],[12,"BS-CUN-09","BN-CUN-09"],[13,"BS-DEC-01","BN-DEC-01"],[14,"BS-DEC-02","BN-DEC-02"],[15,"BS-DES-01","BN-DES-01"],[16,"BS-MDE-01","BN-MDE-01"],[17,"B2SCA-DES-01","BN-DEP-01"],[18,"DS-DES-03","BN-DEZ-01"],[19,"BS-DIF-03","BN-DIF-03"],[20,"BS-ELP-01","BN-ELP-01"],[21,"BS-ELP-02","BN-ELP-02"],[22,"FA-LBE-01","BN-LBE-01"],[23,"BS-INT-02","BN-INT-02"],[24,"BS-IZA-01","BN-IZA-01"],[25,"EM-IZA-01","BN-IZE-01"],[26,"BS-CAB-01","BN-CAB-01"],[27,"VB-MLV-05","BN-MLV-05"],[28,"VB-MLV-02","BN-MLV-02"],[29,"VB-MLV-03","BN-MLV-03"],[30,"VB-MLV-01","BN-MLV-01"],[31,"VB-MLV-04","BN-MLV-04"],[32,"BS-MUL-02","BN-MUL-02"],[33,"LS-PEL-01","BN-PEL-01"],[34,"LS-PEL-03","BN-PEL-03"],[35,"BS-PIA-01","BN-PIA-01"],[36,"CO-PIA-02","BN-PIA-03"],[37,"BS-PIS-04","BN-PIS-04"],[38,"SU-PDE-01","BN-PDE-01"],[39,"EM-PLA-01","BN-PLE-01"],[40,"EM-PLA-02","BN-PLE-02"],[41,"BS-PLA-04","BN-PLA-04"],[42,"BS-PLA-05","BN-PLA-05"],[43,"BS-PLA-06","BN-PLA-06"],[44,"BS-PLA-08","BN-PLA-08"],[45,"LI-PLA-08B","BN-PLA-21"],[46,"BS-PLA-09","BN-PLA-09"],[47,"BS-PLA-10","BN-PLA-10"],[48,"BS-PLA-11","BN-PLA-11"],[49,"BS-PLA-12","BN-PLA-12"],[50,"BS-PLA-13","BN-PLA-13"],[51,"BS-PLP-02","BN-PLP-02"],[52,"BS-PLP-04","BN-PLP-04"],[53,"EM-PLP-02","BN-PLP-05"],[54,"BS-SAC-01","BN-SAC-01"],[55,"BS-SEC-01","BN-SEC-01"],[56,"BS-SEC-02","BN-SEC-02"],[57,"BS-SIE-04","BN-SIE-04"],[58,"BS-SIE-03","BN-SIP-01"],[59,"EM-SIE-01","BN-SIP-02"],[60,"VB-TAN-01","BN-TAN-01"],[61,"VB-TAN-02","BN-TAN-02"],[62,"BS-TPI-01","BN-TPI-01"],[63,"BS-TRA-01","BN-TRA-01"],[64,"BS-TRA-02","BN-TRA-02"],[65,"BS-UPO-01","BN-UPO-01"],[66,"BS-UPO-02","BN-UPO-02"],[67,"BS-UPO-03","BN-UPO-03"],[68,"LI-UPO-05","BN-UPO-05"],[69,"BS-DES-02","BN-DES-02"],[70,"BS-ESA-01","BN-ESA-01"],[71,"BS-EXT-01","BN-EXT-01"],[72,"PA-EXT-10","BN-EXT-10"],[73,"CA-EXT-11","BN-EXT-11"],[74,"VB-EXT-12","BN-EXT-12"],[75,"VR-EXT-13","BN-EXT-13"],[76,"VR-INY-14","BN-INY-14"],[77,"VB-EXT-15","BN-EXT-15"],[78,"BS-EXT-02","BN-EXT-02"],[79,"BS-EXT-03","BN-EXT-03"],[80,"BS-EXT-04","BN-EXT-04"],[81,"BS-EXT-05","BN-EXT-05"],[82,"BS-EXT-06","BN-EXT-06"],[83,"BS-EXT-07","BN-EXT-07"],[84,"BS-EXT-08","BN-EXT-08"],[85,"BS-EXT-09","BN-EXT-09"],[86,"BS-INY-01","BN-INY-01"],[87,"CA-INY-10","BN-INY-10"],[88,"VB-INY-11","BN-INY-11"],[89,"VR-INY-12","BN-INY-12"],[90,"BS-INY-02","BN-INY-02"],[91,"BS-INY-03","BN-INY-03"],[92,"BS-INY-04","BN-INY-04"],[93,"BS-INY-05","BN-INY-05"],[94,"BS-INY-06","BN-INY-06"],[95,"BS-INY-07","BN-INY-07"],[96,"BS-INY-08","BN-INY-08"],[97,"PA-INY-09","BN-INY-09"],[98,"ZDC-BOM-01","BN-BOM-01"],[99,"ZDC-BOM-02","BN-BOM-02"],[100,"BS-BOM-02","BN-BOS-01"],[101,"BS-CAL-02","BN-CAL-02"],[102,"BS-COP-04","BN-COP-04"],[103,"BS-CUN-11","BN-CUN-11"],[104,"BS-CUN-07","BN-CUN-07"],[105,"LI-IZA-O2","BN-IZA-02"],[106,"BS-LVB-01","BN-LVB-01"],[107,"VS-LVB-02","BN-LVB-02"],[108,"BS-LAV-02","BN-LAV-02"],[109,"BS-PIA-02","BN-PIA-02"],[110,"BS-PIS-01","BN-PIS-01"],[111,"BS-PIS-03","BN-PIS-03"],[112,"BS-PLA-01","BN-PLA-01"],[113,"BS-PLA-02","BN-PLA-02"],[114,"BS-PLA-03","BN-PLA-03"],[115,"BS-PLA-07","BN-PLA-07"],[116,"BS-PLA-14","BN-PLA-14"],[117,"BS-PLA-15","BN-PLA-15"],[118,"BS-PLA-16","BN-PLA-16"],[119,"BS-PLA-17","BN-PLA-17"],[120,"BS-PLA-18","BN-PLA-18"],[121,"BS-PLA-19","BN-PLA-19"],[122,"BS-PLA-20","BN-PLA-20"],[123,"PA-PLP-03","BN-PLP-03"],[124,"EM-PLP-01","BN-PLP-01"],[125,"BS-SCB-01","BN-SCB-01"],[126,"BS-SCB-02","BN-SCB-02"],[127,"BS-SCB-03","BN-SCB-03"],[128,"BS-SCB-04","BN-SCB-04"],[129,"BS-SCB-05","BN-SCB-05"],[130,"BS-SIE-05","BN-SIC-01"],[131,"EM-SIE-2","BN-SIC-02"],[132,"BS-SIE-02","BN-SIP-03"],[133,"BS-SIE-10","BN-SIP-04"],[134,"LI-SIE-01","BN-SIP-05"],[135,"BS-TAN-01","BN-TAP-01"],[136,"LI-UPO-04","BN-UPO-04"],[137,"DS-BND-01","DS-BND-01"],[138,"DS-BND-03","DS-BND-03"],[139,"DS-BND-04","DS-BND-04"],[140,"DS-BND-05","DS-BND-05"],[141,"DS-BND-06","DS-BND-06"],[142,"DS-BND-09","DS-BND-09"],[143,"DS-BND-10","DS-BND-10"],[144,"DS-BND-13","DS-BND-13"],[145,"DS-BND-16","DS-BND-16"],[146,"DS-BND-17","DS-BND-17"],[147,"DS-GSM-01","DS-GSM-01"],[148,"DS-CAL-01","DS-CAL-01"],[149,"DS-COM-03","DS-COM-03"],[150,"DS-EMP-01","DS-EMP-01"],[151,"DS-FHA-01","DS-FHA-01"],[152,"DES-MO-01","DS-MO-01"],[153,"DES-MO-02","DS-MO-02"],[154,"SU-PDE-02","DS-PDE-02"],[155,"DS-PDE-01","DS-PDE-01"],[156,"DS-SAC-02","DS-SAC-02"],[157,"DS-SIE-02","DS-SIE-02"],[158,"DS-SIF-02","DS-SIF-02"],[159,"DS-SIF-01","DS-SIF-01"],[160,"DS-TER-01","DS-TER-01"],[161,"DS-TRF-01","DS-TRF-01"],[162,"DS-VJE-01","DS-VJE-01"],[163,"DS-BND-11","DS-BND-11"],[164,"DS-BND-12","DS-BND-12"],[165,"DS-BND-14","DS-BND-14"],[166,"DS-BND-15","DS-BND-15"],[167,"DS-BND-18","DS-BND-18"],[168,"DS-BND-19","DS-BND-19"],[169,"DS-SIE-01","DS-SIE-01"],[170,"DS-EST-03","DS-EST-03"],[171,"DS-EST-04","DS-EST-04"],[172,"DS-SCB-01","DS-SCB-01"],[173,"DS-SCB-02","DS-SCB-02"],[174,"","DS-INY-01"],[175,"DS-BND-07","DS-BND-07"],[176,"DS-BND-08","DS-BND-08"],[177,"DS-BND-02","DS-BND-02"],[178,"DS-BAS-02","DS-BAS-02"],[179,"DS-BAS-04","DS-BAS-04"],[180,"DS-BAS-07","DS-BAS-07"],[181,"DS-EMP-02","DS-EMP-02"],[182,"DS-DES-01","DS-DES-01"],[183,"DS-TER-02","DS-TER-02"],[184,"CO-BAS-01","RP-BAS-01"],[185,"CO-BAS-02","RP-BAS-02"],[186,"CO-BOM-01","RP-BOM-01"],[187,"CO-BOM-02","RP-BOM-02"],[188,"CO-PEP-01","RP-PEP-01"],[189,"CO-TAB-01","RP-TAB-01"],[190,"LI-TAB-01","RP-TAB-02"],[191,"CO-BOM-04","RP-BOM-04"],[192,"CO-BOM-03","RP-BOM-03"],[193,"","AR-DIF-01"],[194,"","AR-BOM-01"],[195,"","AR-BOM-02"],[196,"","AR-BOM-03"],[197,"","AR-MED-01"],[198,"AR-DAF-01","AR-DAF-01"],[199,"","AR-BOM-04"],[200,"","AR-BOM-05"],[201,"","AR-AIR-01"],[202,"","AR-BOM-06"],[203,"","AR-TAB-01"],[204,"AR-TAM-01","AR-TAM-01"],[205,"","AR-BOM-07"],[206,"","AR-AIR-02"],[207,"","AR-PRE-01"],[208,"","AR-PRE-02"],[209,"","AR-BOM-08"],[210,"","AR-DOS-01"],[211,"","AR-DOS-02"],[212,"","AR-ACT-01"],[213,"","AR-SON-01"],[214,"","AR-FLO-01"],[215,"","AR-BOM-09"],[216,"","AR-CRI-01"],[217,"","AR-SON-02"],[218,"","AR-BOM-10"],[219,"","AR-DOS-03"],[220,"","AR-ACT-02"],[221,"","AR-COM-01"],[222,"","AR-TRM-01"],[223,"","AR-HOM-01"],[224,"","AR-HID-01"],[225,"","AP-BOM-01"],[226,"","AP-BOM-02"],[227,"","AP-BOM-03"],[228,"","AP-BOM-04"],[229,"","AP-BOM-05"],[230,"AP-BSL-02","AP-BSL-02"],[232,"AP-BAS-01","AP-BAS-01"],[233,"DES-TPD-01","AP-TPD-01"],[234,"AP-PDE-01","AP-PDE-01"],[235,"","AP-DOS-01"],[236,"","AP-DOS-02"],[237,"AP-CDP-02","AP-CDP-02"],[238,"","AP-BOM-06"],[239,"","AP-BOM-07"],[240,"","AP-BOM-08"],[241,"AP-FLT-01","AP-FLT-01"],[242,"AP-FLT-02","AP-FLT-02"],[243,"AP-FLT-03","AP-FLT-03"],[244,"AP-FLT-04","AP-FLT-04"],[245,"AP-FLT-05","AP-FLT-05"],[246,"AP-FLT-06","AP-FLT-06"],[247,"DS-BOM-01","LO-BOM-01"],[248,"DS-BOM-02","LO-BOM-02"],[249,"","LO-BOM-03"],[250,"","LO-BOM-04"],[251,"","LO-BOM-05"],[252,"","LO-BOM-06"],[253,"RE-BRA-01","LO-BRA-01"],[254,"RE-BRA-02","LO-BRA-02"],[255,"RE-BRA-03","LO-BRA-03"],[256,"RE-BRA-04","LO-BRA-04"],[257,"RE-BRA-05","LO-BRA-05"],[258,"RE-BRA-06","LO-BRA-06"],[259,"RE-COMR-01","LO-COMR-01"],[260,"RE-COMR-02","LO-COMR-02"],[261,"DS-COMR-03","LO-COMR-03"],[262,"RE-COMR-04","LO-COMR-04"],[263,"RE-CON-02","LO-CON-02"],[264,"RE-CON-03","LO-CON-03"],[265,"DS-INT-01","LO-INT-01"],[266,"DS-PUS-09","LO-PUS-09"],[267,"CA-PUS-01","LO-PUS-01"],[268,"CA-PUS-02","LO-PUS-02"],[269,"CA-PUS-03","LO-PUS-03"],[270,"CA-PUS-04","LO-PUS-04"],[271,"DS-PUS-05","LO-PUS-05"],[272,"DS-PUS-06","LO-PUS-06"],[273,"DS-PUS-07","LO-PUS-07"],[274,"DS-PUS-11","LO-PUS-11"],[275,"DS-PUS-08","LO-PUS-08"],[276,"DS-PUS-10","LO-PUS-10"],[277,"VS-PUS-01","LO-PUP-01"],[278,"VS-PUS-02","LO-PUP-02"],[279,"VS-PUS-03","LO-PUP-03"],[280,"VS-PUS-04","LO-PUP-04"],[281,"RE-EVA-05","LO-EVA-05"],[282,"RE-EVA-06","LO-EVA-06"],[283,"RE-EVA-07","LO-EVA-07"],[284,"RE-EVA-08","LO-EVA-08"],[285,"RE-EVA-09","LO-EVA-09"],[286,"RE-EVA-10","LO-EVA-10"],[287,"RE-EVA-11","LO-EVA-11"],[288,"RE-EVA-12","LO-EVA-12"],[289,"RE-EVA-20-E1","LO-EVA-20-E1"],[290,"RE-EVA-22-E1","LO-EVA-22-E1"],[291,"RE-EVA-24-E1","LO-EVA-24-E1"],[292,"RE-EVA-26-E1","LO-EVA-26-E1"],[293,"DS-CAV-08-E1","LO-CAV-08-E1"],[294,"DS-CAV-09-E1","LO-CAV-09-E1"],[295,"DS-CAV-10-E1","LO-CAV-10-E1"],[296,"RE-EVA-19","LO-EVA-19"],[297,"RE-EVA-17","LO-EVA-17"],[298,"RE-EVA-18","LO-EVA-18"],[299,"RE-EVA-01","LO-EVA-01"],[300,"RE-EVA-02","LO-EVA-02"],[301,"RE-EVA-03","LO-EVA-03"],[302,"RE-EVA-04","LO-EVA-04"],[303,"DS-CAV-12","LO-CAV-12"],[304,"DS-CAV-13","LO-CAV-13"],[305,"RE-EVA-28","LO-EVA-28"],[306,"VS-CAV-02","LO-CAV-02"],[307,"NC-CAV-01","LO-CAV-01"],[308,"RE-EVA-29","LO-EVA-29"],[309,"DS-TUN-01","LO-TUN-01"],[310,"DS-TUN-03","LO-TUN-03"],[311,"DS-TUN-02","LO-TUN-02"],[312,"RE-EVA-13","LO-EVA-13"],[313,"RE-EVA-14","LO-EVA-14"],[314,"RE-EVA-15","LO-EVA-15"],[315,"RE-EVA-16","LO-EVA-16"],[316,"DS-FMU-01","LO-FMU-01"],[317,"DS-FPC-01","LO-FPC-01"],[318,"DS-FPC-02","LO-FPC-02"],[319,"DS-FPM-01","LO-FPM-01"],[320,"DS-ALI-01","LO-ALI-01"],[321,"DS-SMP-01","LO-SMP-01"],[322,"DS-SMP-02","LO-SMP-02"],[323,"DS-SDP-01","LO-SDP-01"],[324,"DS-SDP-02","LO-SDP-02"],[325,"DS-SDP-03","LO-SDP-03"],[326,"MS3-TPC-03","LO-TPC-03"],[327,"ZPD-TER-01","LO-TER-01"],[328,"ZPD-TER-01","LO-TER-02"],[329,"ZPD-TER-03","LO-TER-03"],[330,"ZSA-TER-02","LO-TER-04"],[331,"ZPB-TER-01","LO-TER-05"],[332,"ZPB-TER-02","LO-TER-06"],[333,"ZSA-TER-01","LO-TER-07"],[334,"CCD-TER-01","LO-TER-08"],[335,"ZSA-TER-03","LO-TER-09"],[336,"PSB-TER-03","LO-TER-10"],[337,"CPN-TER-01","LO-TER-11"],[338,"ZPD-TER-04","LO-TER-12"],[339,"PSB-TER-01","LO-TER-13"],[340,"PSB-TER-02","LO-TER-14"],[341,"DS-ACU-01","LO-ACU-01"],[342,"RE-TEC-01","LO-TEC-01"],[343,"RE-TRE-04","LO-TRE-04"],[344,"RE-TRE-01","LO-TRE-01"],[345,"RE-TRE-03","LO-TRE-03"],[346,"RE-TRE-02","LO-TRE-02"],[347,"SU-FOT-01","SG-FOT-01"],[348,"SU-CEL-01","SG-CEL-01"],[349,"AD-TRA-01","SG-TRA-01"],[350,"SU-TRA-02","SG-TRA-02"],[351,"AD-TRA-02","SG-TRA-03"],[352,"SU-TRA-01","SG-TRA-04"],[353,"","SG-TRA-05"],[354,"MA-TRA-01","SG-TRA-06"],[355,"BS-CUN-12","BN-CUN-12"],[356,"BS-BOM-06","BN-BOM-06"],[357,"BS-PHS-01","BN-PHS-01"],[358,"BS-SCB-06","BN-SCB-06"],[359,"DS-EST-01","DS-EST-01"],[360,"DS-EST-02","DS-EST-02"],[361,"LO-SIE-06","LO-SIE-06"],[362,"LO-SIE-07","LO-SIE-07"],[363,"LO-SIE-01","LO-SIE-01"],[364,"LO-SIE-02","LO-SIE-02"],[365,"RE-EVA-20-E2","LO-EVA-20-E2"],[366,"RE-EVA-20-E3","LO-EVA-20-E3"],[367,"RE-EVA-20-E4","LO-EVA-20-E4"],[368,"RE-EVA-22-E2","LO-EVA-22-E2"],[369,"RE-EVA-22-E3","LO-EVA-22-E3"],[370,"RE-EVA-22-E4","LO-EVA-22-E4"],[371,"RE-EVA-24-E2","LO-EVA-24-E2"],[372,"RE-EVA-24-E3","LO-EVA-24-E3"],[373,"RE-EVA-24-E4","LO-EVA-24-E4"],[374,"RE-EVA-26-E2","LO-EVA-26-E2"],[375,"RE-EVA-26-E3","LO-EVA-26-E3"],[376,"RE-EVA-26-E4","LO-EVA-26-E4"],[377,"DS-CAV-08-E2","LO-CAV-08-E2"],[378,"DS-CAV-09-E2","LO-CAV-09-E2"],[379,"DS-CAV-10-E2","LO-CAV-10-E2"],[380,"","AR-BOM-11"],[381,"","AR-BOM-12"],[382,"","AR-MED-02"],[383,"","AR-AIR-03"],[384,"RE-EVA-28-E2","LO-EVA-28-E2"]]

def migrar_codificacion():
    """Codificacion AREA-EQUIPO-NUMERO. Solo cambia el codigo si el actual coincide con el esperado (no pisa cambios hechos en la app)."""
    nombre = "codificacion_2026_12_30"
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS migraciones (nombre TEXT PRIMARY KEY)")
        cur.execute("SELECT 1 FROM migraciones WHERE nombre=%s", (nombre,))
        if cur.fetchone():
            cur.close(); conn.close(); return
        ok = 0; saltados = 0
        for eid, viejo, nuevo in CODIGOS_NUEVOS:
            cur.execute("SELECT codigo, descripcion FROM equipos WHERE id=%s", (eid,))
            r = cur.fetchone()
            if not r or (r["codigo"] or "").strip() != viejo:
                saltados += 1; continue
            desc = r["descripcion"] or ""
            if viejo and ("[" + viejo + "]") in desc:
                desc = desc.replace("[" + viejo + "]", "[" + nuevo + "]")
            else:
                desc = re.sub(r"\[[A-Z0-9]{1,5}-[A-Z]{2,4}[- ]*\d+[A-Z]?\]", "[" + nuevo + "]", desc, count=1)
            cur.execute("UPDATE equipos SET codigo=%s, descripcion=%s WHERE id=%s", (nuevo, desc, eid))
            ok += 1
        cur.execute("INSERT INTO migraciones (nombre) VALUES (%s)", (nombre,))
        conn.commit(); cur.close(); conn.close()
        print("migrar_codificacion: %d cambiados, %d saltados" % (ok, saltados))
    except Exception as e:
        print("migrar_codificacion error:", e)


PLAN_DIAS = {"MENSUAL": 30, "BIMENSUAL": 60, "TRIMESTRAL": 90, "CUATRIMESTRAL": 120, "SEMESTRAL": 180, "ANUAL": 365, "BIANUAL": 730}

def _frec_hoja(txt):
    f = (txt or "").strip().lower()
    for pref, v in (("bimens", "BIMENSUAL"), ("bimest", "BIMENSUAL"), ("mensual", "MENSUAL"), ("trimen", "TRIMESTRAL"), ("trimes", "TRIMESTRAL"),
                    ("cuatrim", "CUATRIMESTRAL"), ("semestr", "SEMESTRAL"), ("bianual", "BIANUAL"), ("cada 2 a", "BIANUAL"), ("anual", "ANUAL")):
        if f.startswith(pref): return v
    return None

def _fecha_enero(n, dias):
    """Fecha de ultima ejecucion tal que la proxima caiga en dias habiles de enero 2027, repartida."""
    import datetime
    d = datetime.date(2027, 1, 4); k = n % 20
    while k > 0:
        d += datetime.timedelta(days=1)
        if d.weekday() < 5: k -= 1
    return (d - datetime.timedelta(days=dias)).isoformat()

def migrar_hojas_drive():
    """Carga las hojas de vida del Drive (ficha + plan) y ajusta las frecuencias del calendario a ellas. Respalda lo que cambia."""
    nombre = "hojas_drive_2026_12_30"
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS migraciones (nombre TEXT PRIMARY KEY)")
        cur.execute("SELECT 1 FROM migraciones WHERE nombre=%s", (nombre,))
        if cur.fetchone():
            cur.close(); conn.close(); return
        cur.execute("CREATE TABLE IF NOT EXISTS intervenciones_respaldo (equipo_id BIGINT, codigo TEXT, intervenciones JSONB, motivo TEXT, fecha TEXT)")
        ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "planes_data.json")
        with open(ruta, encoding="utf-8") as fh: items = json.load(fh)
        cargadas = 0; sin_equipo = 0; freq_add = 0; freq_quitadas = 0; n = 0
        for it in items:
            cur.execute("SELECT id, codigo, intervenciones FROM equipos WHERE codigo=%s", (it["codigo"],))
            q = cur.fetchone()
            if not q: sin_equipo += 1; continue
            datos = it["datos"]
            cur.execute("SELECT datos FROM hojas_vida WHERE equipo_id=%s", (q["id"],))
            hv = cur.fetchone()
            if not hv:
                cur.execute("INSERT INTO hojas_vida (equipo_id, datos, subido) VALUES (%s,%s,%s)", (q["id"], json.dumps(datos), time.strftime("%Y-%m-%d %H:%M")))
                cargadas += 1
            elif not hv["datos"] or not (hv["datos"] or {}).get("plan"):
                cur.execute("UPDATE hojas_vida SET datos=%s WHERE equipo_id=%s", (json.dumps(datos), q["id"]))
                cargadas += 1
            frs = []
            for fila in datos.get("plan", []):
                f = _frec_hoja(fila[2] if len(fila) > 2 else "")
                if f and f not in frs: frs.append(f)
            if not frs: continue
            ivs = q["intervenciones"] if isinstance(q["intervenciones"], list) else json.loads(q["intervenciones"] or "[]")
            actuales = {i.get("frecuencia") for i in ivs}
            if actuales == set(frs): continue
            cur.execute("INSERT INTO intervenciones_respaldo (equipo_id, codigo, intervenciones, motivo, fecha) VALUES (%s,%s,%s,%s,%s)",
                        (q["id"], q["codigo"], json.dumps(ivs), "ajuste a hoja de vida", time.strftime("%Y-%m-%d %H:%M")))
            nuevas = []
            for i in ivs:
                if i.get("frecuencia") in frs: nuevas.append(i)
                else: freq_quitadas += 1
            for f in frs:
                if f not in {i.get("frecuencia") for i in nuevas}:
                    nuevas.append({"frecuencia": f, "dias_ciclo": PLAN_DIAS[f], "ultima_fecha": _fecha_enero(n, PLAN_DIAS[f])}); freq_add += 1; n += 1
            cur.execute("UPDATE equipos SET intervenciones=%s WHERE id=%s", (json.dumps(nuevas), q["id"]))
        cur.execute("INSERT INTO migraciones (nombre) VALUES (%s)", (nombre,))
        conn.commit(); cur.close(); conn.close()
        print("migrar_hojas_drive: hojas %d, sin equipo %d, frecuencias agregadas %d, quitadas %d" % (cargadas, sin_equipo, freq_add, freq_quitadas))
    except Exception as e:
        print("migrar_hojas_drive error:", e)


def migrar_repuestos():
    """Carga los repuestos del Excel REPUESTOS_EQUIPOS por equipo. No pisa repuestos ya existentes de un equipo."""
    nombre = "repuestos_2026_12_30"
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS repuestos_equipo (equipo_id BIGINT PRIMARY KEY, items JSONB)")
        cur.execute("CREATE TABLE IF NOT EXISTS migraciones (nombre TEXT PRIMARY KEY)")
        cur.execute("SELECT 1 FROM migraciones WHERE nombre=%s", (nombre,))
        if cur.fetchone():
            conn.commit(); cur.close(); conn.close(); return
        ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "repuestos_data.json")
        with open(ruta, encoding="utf-8") as fh: data = json.load(fh)
        ok = 0; sin_equipo = 0
        for d in data:
            cur.execute("SELECT id FROM equipos WHERE codigo=%s", (d["codigo"],))
            q = cur.fetchone()
            if not q: sin_equipo += 1; continue
            cur.execute("INSERT INTO repuestos_equipo (equipo_id, items) VALUES (%s,%s) ON CONFLICT (equipo_id) DO NOTHING", (q["id"], json.dumps(d["items"])))
            ok += 1
        cur.execute("INSERT INTO migraciones (nombre) VALUES (%s)", (nombre,))
        conn.commit(); cur.close(); conn.close()
        print("migrar_repuestos: %d equipos, %d sin equipo" % (ok, sin_equipo))
    except Exception as e:
        print("migrar_repuestos error:", e)

def migrar_repuestos_plan():
    """Agrega a la lista de repuestos de cada equipo los repuestos nombrados en la columna Recursos del plan. No borra nada ni duplica."""
    nombre = "repuestos_plan_2027_01_02"
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS repuestos_equipo (equipo_id BIGINT PRIMARY KEY, items JSONB)")
        cur.execute("CREATE TABLE IF NOT EXISTS migraciones (nombre TEXT PRIMARY KEY)")
        cur.execute("SELECT 1 FROM migraciones WHERE nombre=%s", (nombre,))
        if cur.fetchone():
            conn.commit(); cur.close(); conn.close(); return
        ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "repuestos_plan_data.json")
        with open(ruta, encoding="utf-8") as fh: data = json.load(fh)
        nz = lambda t: re.sub(r"[^a-z0-9]+", " ", str(t).lower()).strip()
        eq = 0; agregados = 0; sin_equipo = 0
        for d in data:
            cur.execute("SELECT id FROM equipos WHERE codigo=%s", (d["codigo"],))
            q = cur.fetchone()
            if not q: sin_equipo += 1; continue
            cur.execute("SELECT items FROM repuestos_equipo WHERE equipo_id=%s", (q["id"],))
            r = cur.fetchone()
            items = list(r["items"]) if r and r["items"] else []
            ya = {nz(i.get("repuesto", "")) for i in items}
            nuevos = [i for i in d["items"] if nz(i["repuesto"]) not in ya]
            if not nuevos: continue
            cur.execute("INSERT INTO repuestos_equipo (equipo_id, items) VALUES (%s,%s) ON CONFLICT (equipo_id) DO UPDATE SET items=EXCLUDED.items",
                        (q["id"], json.dumps(items + nuevos)))
            eq += 1; agregados += len(nuevos)
        cur.execute("INSERT INTO migraciones (nombre) VALUES (%s)", (nombre,))
        conn.commit(); cur.close(); conn.close()
        print("migrar_repuestos_plan: %d equipos, %d repuestos agregados, %d sin equipo" % (eq, agregados, sin_equipo))
    except Exception as e:
        print("migrar_repuestos_plan error:", e)

LB_QUITAR_9 = ['BASCULA DE PLATAFORMA SUBPRODUCTOS', 'BOMBA AUTOCEBANTE TANQUE FISICO QUIMICO', 'BOMBA AZUL 01 DE LA CONDENSADORA GRANDE', 'BASCULA MUELLE 2 DE CANALES', 'MUELLE 6 DE CANALES', 'BOMBA DE CAPTCION DE 15 HP', 'BOMBA DE CAPTACION DE 25 HP', 'MOTORREDUCTOR DEL CEPILLO DEL TAMIZ ROTATIVO', 'BOMBA DE CLORACION PTAP']

def quitar_lb_9():
    nombre = "lb_quitar_9_2026_12_22"
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS migraciones (nombre TEXT PRIMARY KEY)")
        cur.execute("SELECT 1 FROM migraciones WHERE nombre=%s", (nombre,))
        if cur.fetchone():
            cur.close(); conn.close(); return
        cur.execute("DELETE FROM equipos WHERE area_id='LB' AND descripcion = ANY(%s)", (LB_QUITAR_9,))
        cur.execute("INSERT INTO migraciones (nombre) VALUES (%s)", (nombre,))
        conn.commit()
        cur.close(); conn.close()
    except Exception as ex:
        print("quitar_lb_9 error:", ex)

class EquipoIn(BaseModel):
    id: int = 0
    area_id: str
    categoria: str
    descripcion: str
    codigo: str = ""
    intervenciones: list = []

@app.get("/api/equipos/{area_id}")
def get_equipos(area_id: str):
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("SELECT * FROM equipos WHERE area_id=%s ORDER BY id", (area_id,))
        rows = cur.fetchall(); cur.close(); conn.close()
        return [dict(r) for r in rows]
    except Exception:
        return []

@app.post("/api/equipos")
def create_equipo(data: EquipoIn):
    try:
        conn = get_conn(); cur = conn.cursor()
        if data.id and data.id > 0:
            new_id = data.id
        else:
            cur.execute("SELECT COALESCE(MAX(id),0)+1 as nid FROM equipos")
            new_id = cur.fetchone()["nid"]
        cur.execute("""INSERT INTO equipos (id,area_id,categoria,descripcion,codigo,intervenciones)
                       VALUES (%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (id) DO UPDATE SET
                         area_id=EXCLUDED.area_id, categoria=EXCLUDED.categoria, descripcion=EXCLUDED.descripcion,
                         codigo=EXCLUDED.codigo, intervenciones=EXCLUDED.intervenciones
                       RETURNING *""",
                    (new_id, data.area_id, data.categoria, data.descripcion, data.codigo, json.dumps(data.intervenciones)))
        row = dict(cur.fetchone()); conn.commit(); cur.close(); conn.close()
        return row
    except Exception as e:
        raise HTTPException(500, str(e))

@app.delete("/api/equipos/{eq_id}")
def delete_equipo(eq_id: int):
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("DELETE FROM equipos WHERE id=%s", (eq_id,))
        conn.commit(); cur.close(); conn.close()
        return {"ok": True}
    except Exception as e:
        raise HTTPException(500, str(e))

@app.get("/api/debug/seed")
def debug_seed():
    init_db()
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("SELECT COUNT(*) as c FROM equipos")
        c1 = cur.fetchone()["c"]
        cur.execute("SELECT COUNT(*) as c FROM equipos WHERE area_id='LB'")
        c2 = cur.fetchone()["c"]
        cur.close(); conn.close()
        return {"total_equipos": c1, "lb_equipos": c2}
    except Exception as e:
        return {"error": str(e)}

ACTIVIDADES_SEED = [{'fecha': '2026-06-09', 'equipo': 'MAQUINA OREJAS', 'actividad': 'TABLERO ELECTRICO', 'criticidad': 'ALTA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-07-14', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 1}, {'fecha': '2026-06-17', 'equipo': 'PLATAFORMA NO.04 CUCHILLOS NEUMATICOS', 'actividad': 'MTTO AL TABLERO ELECTRICO', 'criticidad': 'ALTA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-06-20', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 2}, {'fecha': '2026-06-17', 'equipo': 'IZADO DE EMERGENCIA', 'actividad': 'MTTO AL TABLERO ELECTRICO', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-23', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 3}, {'fecha': '2026-06-17', 'equipo': 'PLATAFORMA NO.06 ANUDADO O MARCACION DE CANALES', 'actividad': 'MTTO AL TABLERO ELECTRICO', 'criticidad': 'ALTA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-06-20', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 4}, {'fecha': '2026-06-17', 'equipo': 'PLATAFORMA EMERGENCIA 02 SIERRA PECHO', 'actividad': 'MTTO AL TABLERO ELECTRICO', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-06-23', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 5}, {'fecha': '2026-06-17', 'equipo': 'TAMIZ ROTATIVO', 'actividad': 'INSTALACION DE LAMINAS', 'criticidad': 'MEDIA', 'rime': '', 'area': 'AMBIENTAL', 'clasificacion': '', 'especialidad': 'METALMECANICO', 'responsable': 'ALBERTO GIRALDO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-06-19', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 6}, {'fecha': '2026-06-17', 'equipo': 'DESOLLADORA', 'actividad': 'LUBRICACION CHUMACERAS\nALINEACION CADENA', 'criticidad': 'ALTA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JOHAN PEREZ', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-06-22', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 7}, {'fecha': '2026-06-17', 'equipo': 'SECADORA INDUSTRIAL DANUBE [LI-SEC-02]', 'actividad': 'LIMPIEZA DE FILTROS\nREVISION DEL EXTRACTOR Y MTTO AL MOTOR\nBATERIA CALEFACTORA', 'criticidad': 'ALTA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JHONNYS MENA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-06-23', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 8}, {'fecha': '2026-06-17', 'equipo': 'PLATAFORMA NO.04 CUCHILLOS NEUMATICOS', 'actividad': 'MTTO GENERAL CABLEADO Y CONTACTOS', 'criticidad': 'ALTA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-06-20', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 9}, {'fecha': '2026-06-17', 'equipo': 'CUCHILLO NEUMATICO 10 JARVIS', 'actividad': 'MTTO GENERAL BIMENSUAL', 'criticidad': 'ALTA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JOHN SOLANO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-06-20', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 10}, {'fecha': '2026-06-17', 'equipo': 'PLATAFORMA NO.08-02 DESOLLADORA', 'actividad': 'MTTO AL TABLERO ELECTRICO', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-07-01', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 11}, {'fecha': '2026-06-17', 'equipo': 'SIERRA CANAL', 'actividad': 'CLAVIJAS Y TOMAS', 'criticidad': 'MEDIA', 'rime': '5', 'area': 'BENEFICIO', 'clasificacion': 'PLAN DE ACCION', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-07-02', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 12}, {'fecha': '2026-06-17', 'equipo': 'SIERRA CANAL 003', 'actividad': 'MANTENIMIENTO GENERAL', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-06-29', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 13}, {'fecha': '2026-06-17', 'equipo': 'FILTRO DE CARBON ACTIVADO', 'actividad': 'SOLDAR PORO EN TANQUE', 'criticidad': 'ALTA', 'rime': '8', 'area': 'AMBIENTAL', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'METALMECANICO', 'responsable': 'ANGEL VEGA', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-26', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 14}, {'fecha': '2026-06-17', 'equipo': 'SALA DE EMERGENCIA', 'actividad': 'INSTLACION MANGUERA Y VALVULA', 'criticidad': 'MEDIA', 'rime': '5', 'area': 'BENEFICIO', 'clasificacion': '', 'especialidad': 'ELECTROMECANICO', 'responsable': 'ALBERTO', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-23', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 15}, {'fecha': '2026-06-17', 'equipo': 'TANQUE DE ALMACENAMIENTO 1', 'actividad': 'CAMBIAR VISOR DE TANQUE', 'criticidad': 'BAJA', 'rime': '', 'area': 'AMBIENTAL', 'clasificacion': '', 'especialidad': 'REFRIGERACION', 'responsable': 'JAIRO LOPEZ', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-24', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 16}, {'fecha': '2026-06-17', 'equipo': 'CAPTACION', 'actividad': 'INSTALAR ILUMINACION', 'criticidad': 'ALTA', 'rime': '6', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-07-15', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 17}, {'fecha': '2026-06-17', 'equipo': 'BOMBA DE CLORO GAEOSO', 'actividad': 'REVISAR EFICIENCIA', 'criticidad': 'MEDIA', 'rime': '5', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'ERIK', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-07-25', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 18}, {'fecha': '2026-06-17', 'equipo': 'PLATAFORMA NO.08- 01 DESOLLADORA', 'actividad': 'MTTO AL TABLERO ELECTRICO', 'criticidad': 'PDTE RECURSO', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 19}, {'fecha': '2026-06-17', 'equipo': 'BASCULA DE PICKING', 'actividad': 'FABRICACION PIE DE AMIGO', 'criticidad': 'ALTA', 'rime': '8', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'JHONNYS MENA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-06-25', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 20}, {'fecha': '2026-08-28', 'equipo': 'LAVANDERIA - 3971', 'actividad': 'SE REQUIERE REVISAR Y HABILITAR LOS EXTRACTORES', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 21}, {'fecha': '2026-06-17', 'equipo': 'BASCULA DE PLATAFORMA', 'actividad': 'FABRICACION PIE DE AMIGO', 'criticidad': 'ALTA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': '', 'especialidad': 'METALMECANICO', 'responsable': 'Angel y Don Alberto', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-06-19', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 22}, {'fecha': '2026-06-18', 'equipo': 'CRIBA AUTOLIMPIANTE', 'actividad': 'CAMBIO DE CHUMACERAS', 'criticidad': 'ALTA', 'rime': '8', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'LEONEL', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-26', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 23}, {'fecha': '2026-06-18', 'equipo': 'LINEA DE BENEFICIO', 'actividad': 'FABRICACION TECHO CAIDA DE GRILLETES', 'criticidad': 'MEDIA', 'rime': '5', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'METALMECANICO', 'responsable': 'ANGEL VEGA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-10', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 24}, {'fecha': '2026-08-04', 'equipo': 'PISTOLA DE NOQUEO USSS21', 'actividad': 'REVISAR', 'criticidad': 'PDTE RECURSO', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 25}, {'fecha': '2026-06-19', 'equipo': 'LUMINARIA ZONA EXTRACCION DE BILIS', 'actividad': 'INSTALACION DE LUMINARIA', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-03', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 26}, {'fecha': '2026-06-22', 'equipo': 'VISCERAS BLANCAS', 'actividad': 'SOLDAR TUBO DE VAPOR', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'Angel y Don Alberto', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-06-23', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 27}, {'fecha': '2026-06-22', 'equipo': 'TRANSFERENCIA MECANICA 1', 'actividad': 'CONTROL ELECTRICO', 'criticidad': 'ALTA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-25', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 28}, {'fecha': '2026-06-22', 'equipo': 'SIERRA DE CANALES 001 JARVIS', 'actividad': 'CALIBRACION TENSOR', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JAIRO LOPEZ', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-24', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 29}, {'fecha': '2026-06-22', 'equipo': 'SECADORA INDUSTRIAL BYC TECHNOLOGIES', 'actividad': 'LIMPIEZA FILTROS', 'criticidad': 'ALTA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JHONNYS MENA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-06-23', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 30}, {'fecha': '2026-06-22', 'equipo': 'TRANSFERENCIA MECANICA 2', 'actividad': 'CONTROL ELECTRICO', 'criticidad': 'ALTA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-25', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 31}, {'fecha': '2026-06-22', 'equipo': 'SECADORA INDUSTRIAL BYC TECHNOLOGIES', 'actividad': 'BATERIA CALEFACTORA', 'criticidad': 'ALTA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JHONNIS MENA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-06-23', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 32}, {'fecha': '2026-06-22', 'equipo': 'TRANSFERENCIA MECANICA 1', 'actividad': 'LUBRICACION Y AJUSTE', 'criticidad': 'ALTA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JAIRO LOPEZ', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-25', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 33}, {'fecha': '2026-06-22', 'equipo': 'TRANSFERENCIA MECANICA 2', 'actividad': 'LUBRICACION Y AJUSTE', 'criticidad': 'ALTA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JAIRO LOPEZ', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-25', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 34}, {'fecha': '2026-06-22', 'equipo': 'BOMBA CENTRIGUGA CALDERA 01', 'actividad': 'REVISION Y AJUSTE', 'criticidad': 'ALTA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JAIRO LOPEZ', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-25', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 35}, {'fecha': '2026-06-22', 'equipo': 'BOMBA CENTRIGUGA CALDERA 02', 'actividad': 'REVISION Y AJUSTE', 'criticidad': 'ALTA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JAIRO LOPEZ', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-25', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 36}, {'fecha': '2026-06-22', 'equipo': 'PLATAFORMA NO.13 SIERRA CANAL', 'actividad': 'TABLERO ELECTRICO', 'criticidad': 'ALTA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-03', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 37}, {'fecha': '2026-06-23', 'equipo': 'CAJON DE NOQUEO', 'actividad': 'SOLDADURA COMPUERTA INGRESO LADO DERECHO', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PDTES PROCESO', 'especialidad': 'METALMECANICO', 'responsable': 'ANGEL', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-24', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 38}, {'fecha': '2026-06-23', 'equipo': 'TIJERA CORTA PATAS KENMASTER', 'actividad': 'MANTENIMIENTO GENERAL', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-02', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 39}, {'fecha': '2026-06-23', 'equipo': 'TUBERIA VAPOR TECHO', 'actividad': 'SOLDAR BASE', 'criticidad': 'MEDIA', 'rime': '5', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'METALMECANICO', 'responsable': 'ANGEL VEGA', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-29', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 40}, {'fecha': '2026-06-23', 'equipo': 'MANGA NOQUEO', 'actividad': 'INSTALAR POLIPASTO', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-10', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 41}, {'fecha': '2026-06-23', 'equipo': 'CORRALES', 'actividad': 'ILUMINACION MARCACION DE GANADO', 'criticidad': 'MEDIA', 'rime': '5', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-07-09', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 42}, {'fecha': '2026-06-23', 'equipo': 'EXTRACTOR AREA CABEZAS', 'actividad': 'REVISION POR PERDIDA DE EFICIENCIA', 'criticidad': 'MEDIA', 'rime': '5', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'ALBERTO GIRALDO', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-29', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 43}, {'fecha': '2026-06-23', 'equipo': 'CAVA 4', 'actividad': 'CAMBIO RIEL 3 A LA SALIDA', 'criticidad': 'MEDIA', 'rime': '5', 'area': 'LOGISTICA', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'METALMECANICO', 'responsable': 'ANGEL VEGA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-06', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 44}, {'fecha': '2026-06-23', 'equipo': 'LANDER DE PATAS', 'actividad': 'REFUERZO ESTRUCTURA', 'criticidad': 'MEDIA', 'rime': '5', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'METALMECANICO', 'responsable': 'ALBERTO GIRALDO', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-07-12', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 45}, {'fecha': '2026-06-23', 'equipo': 'FRENO MANUAL PLATF # 1', 'actividad': 'SOLDAR BASE DE GUAYA', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'METALMECANICO', 'responsable': 'ANGEL', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-25', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 46}, {'fecha': '2026-06-23', 'equipo': 'CUARTO DE CABEZAS', 'actividad': 'PERFIL DE PUERTA', 'criticidad': 'MEDIA', 'rime': '5', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'METALMECANICO', 'responsable': 'EDINSON', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-24', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 47}, {'fecha': '2026-06-24', 'equipo': 'BOMBA FILTRACION # 1', 'actividad': 'CONEXION TUBERIA Y ELECTRICA', 'criticidad': 'ALTA', 'rime': '8', 'area': 'AMBIENTAL', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'ERIK', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-28', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 48}, {'fecha': '2026-06-24', 'equipo': 'TRASLADO MUEBLE CARTERA', 'actividad': 'AREA ADMINISTRATIVA', 'criticidad': 'BAJA', 'rime': '', 'area': 'ADMINISTRATIVO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'LOCATIVO', 'responsable': 'ALBERTO GIRALDO', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-29', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 49}, {'fecha': '2026-06-25', 'equipo': 'PORTERIA 5/2', 'actividad': 'INSTALACION LUMINARIAS', 'criticidad': 'PDTE RECURSO', 'rime': '5', 'area': 'ADMINISTRATIVO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': 'JHONNIS MENA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-06-26', 'observaciones': 'LUMINARIAS MAL PEDIDASLLEGARON DE 18 Y SON 24', 'origen': 'PROGRAMACION', 'id': 50}, {'fecha': '2026-06-25', 'equipo': 'CALDERA 01', 'actividad': 'CORRECCION CONEXION BY PASS BOMBAS 01 Y 02', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-26', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 51}, {'fecha': '2026-06-25', 'equipo': 'CAJON DE NOQUEO', 'actividad': 'CHUMACERAS SUJETADOR', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JAIRO LOPEZ', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-06-26', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 52}, {'fecha': '2026-06-30', 'equipo': 'EMPACADORA HENKELMAN', 'actividad': 'INSTALAR DISPLAY Y PROGRAMAR', 'criticidad': 'ALTA', 'rime': '8', 'area': 'DESPOSTE', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-14', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 53}, {'fecha': '2026-06-30', 'equipo': 'CONDENSADORA 01', 'actividad': 'SUBIR BOMBA A LA PLATAFORMA', 'criticidad': 'MEDIA', 'rime': '5', 'area': 'LOGISTICA', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'REFRIGERACION', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-05', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 54}, {'fecha': '2026-06-30', 'equipo': 'DESCADERADORA', 'actividad': 'PRUEBA DE FUNCIONAMIENTO', 'criticidad': 'ALTA', 'rime': '8', 'area': 'DESPOSTE', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'YEISON', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-08-01', 'observaciones': 'PDTE LLEGADA DE CHUMACERAS', 'origen': 'PROGRAMACION', 'id': 55}, {'fecha': '2026-06-30', 'equipo': 'SIERRA PECHO KENMASTER', 'actividad': 'ENSAMBLAR Y HACER PRUEBAS', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 56}, {'fecha': '2026-07-01', 'equipo': 'INYECTOR # 6', 'actividad': 'MANTENIMEINTO MOTOR', 'criticidad': 'ALTA', 'rime': '6.1', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-10', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 57}, {'fecha': '2026-07-01', 'equipo': 'MAQUINA LAVA LIBROS(01) FRINOX [VB-MLV-02', 'actividad': 'cambio de valvula de 3 "', 'criticidad': 'MEDIA', 'rime': '4', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'METALMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-03', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 58}, {'fecha': '2026-07-02', 'equipo': 'MAQUINA DE PANDOS', 'actividad': 'INSTALAR TOTALIZADOR', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-03', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 59}, {'fecha': '2026-07-02', 'equipo': 'CUCHILLO NEUMATICOS', 'actividad': 'CAMBIO DE MANGUERAS', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'YEISON', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-03', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 60}, {'fecha': '2026-07-02', 'equipo': 'PLATAFORMA CONDENSADORA 01', 'actividad': 'FABRICACION ESTRUCTURA DE IZADO', 'criticidad': 'ALTA', 'rime': '8', 'area': 'LOGISTICA', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'METALMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-05', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 61}, {'fecha': '2026-07-03', 'equipo': 'UNIDAD HIUDRAULICA TIJERAS', 'actividad': 'CAMBIO DE MANHUERAS TIJERA 1', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JOHN SOLANO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 62}, {'fecha': '2026-07-03', 'equipo': 'CAVA 4', 'actividad': 'SOLDAR SOPORTE DE RIEL', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'ANGEL VEGA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-06', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 63}, {'fecha': '2026-07-03', 'equipo': 'FRENOS AUTOMATICOS DE RIEL', 'actividad': 'MTTO AL TABLERO ELECTRICO', 'criticidad': 'ALTA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-06', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 64}, {'fecha': '2026-07-03', 'equipo': 'DESPERNANCADOR', 'actividad': 'MTTO A LA VALVULA DE PEDAL', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-06', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 65}, {'fecha': '2026-07-03', 'equipo': 'FRENOS AUTOMATICOS DE RIEL', 'actividad': 'MTTO A LA UNIDAD DE MTTO', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-06', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 66}, {'fecha': '2026-07-03', 'equipo': 'CORTAPATAS 02', 'actividad': 'MTTO A PULSADORES NEUMATICOS', 'criticidad': 'ALTA', 'rime': '6.3', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'YEISON', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-10', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 67}, {'fecha': '2026-07-03', 'equipo': 'CORTAPATAS 01', 'actividad': 'MTTO A PULSADORES NEUMATICOS', 'criticidad': 'ALTA', 'rime': '6.2', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'YEISON', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-10', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 68}, {'fecha': '2026-07-03', 'equipo': 'FILTRO PRENSA PTAR', 'actividad': 'TRASLADAR UNIDAD AL TALLER Y REALIZAR MTTO PARA FABRICAR UN BANCO DE PRUEBAS', 'criticidad': 'BAJA', 'rime': '', 'area': 'OTRO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-09', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 69}, {'fecha': '2026-07-03', 'equipo': 'UNIDAD HIDRAULICO MAQUINA DE CABEZAS', 'actividad': 'MANTENIMIENTO AL DEPOSITO Y CAMBIO DE ACEITE', 'criticidad': 'ALTA', 'rime': '7.1', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-29', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 70}, {'fecha': '2026-07-03', 'equipo': 'UNIDAD HIDRAULICO MAQUINA DE CABEZAS', 'actividad': 'CAMBIO DE MANGUERAS', 'criticidad': 'ALTA', 'rime': '7.1', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-29', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 71}, {'fecha': '2026-07-03', 'equipo': 'UNIDAD HIDRAULICA TIJERAS CORTA PATAS', 'actividad': 'MTTO AL DEPOSITO', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JHON SOLANO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-26', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 72}, {'fecha': '2026-07-03', 'equipo': 'IZADO DE BOBINOS', 'actividad': 'CAMBIO DE CHUMACERAS DE LA POLEA', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'CAMILO NIEVES', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-08-26', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 73}, {'fecha': '2026-07-04', 'equipo': 'BOMBA CAPTACION', 'actividad': 'INSTALACION DE SELLO MECANICO', 'criticidad': 'ALTA', 'rime': '8', 'area': 'AMBIENTAL', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JOHN SOLANO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-04', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 74}, {'fecha': '2026-08-18', 'equipo': 'CUCHILLO NEUMATICO 9', 'actividad': 'MTTO MENSUAL 24 AGOSTO', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JOHN SOLANO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 75}, {'fecha': '2026-07-06', 'equipo': 'BOMBA CALDERA DESPOSTE', 'actividad': 'INSTALAR BOMBA', 'criticidad': 'ALTA', 'rime': '6', 'area': 'DESPOSTE', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-22', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 76}, {'fecha': '2026-07-07', 'equipo': 'LAVABOTAS BENEFICIO', 'actividad': 'REVISAR, NO FUNCIONA', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': '', 'especialidad': 'ELECTRICO', 'responsable': 'ALBERTO GIRALDO', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-08', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 77}, {'fecha': '2026-07-07', 'equipo': 'COMPUERTA BASCULA CORRALES', 'actividad': 'REFORZAR 4 PUNTOS', 'criticidad': 'ALTA', 'rime': '6', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'ALBERTO GIRALDO', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-07-14', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 78}, {'fecha': '2026-07-07', 'equipo': 'FILTRO DE CARBON PTAP', 'actividad': 'AJUSTAR GUAYAS', 'criticidad': 'ALTA', 'rime': '8', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'MIGUEL ANGEL', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-10', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 79}, {'fecha': '2026-07-07', 'equipo': 'BRETES BASCULAS', 'actividad': 'LUBRICACION', 'criticidad': 'ALTA', 'rime': '8', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'MIGUEL ANGEL', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-10', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 80}, {'fecha': '2026-07-07', 'equipo': 'PUERTAS CORRAL DE RECIBO', 'actividad': 'LUBRICACION', 'criticidad': 'ALTA', 'rime': '8', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'MIGUEL ANGEL', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-10', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 81}, {'fecha': '2026-07-07', 'equipo': 'DESCORNADORAS', 'actividad': 'PONER A PUNTO', 'criticidad': 'ALTA', 'rime': '6', 'area': 'OTRO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-28', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 82}, {'fecha': '2026-07-07', 'equipo': 'PUERTAS CORRALES', 'actividad': 'ARREGLAR PASADORES', 'criticidad': 'MEDIA', 'rime': '6', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'CARLOS', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-08-03', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 83}, {'fecha': '2026-07-07', 'equipo': 'OFICINA BASCULA DE CORRALES', 'actividad': 'REVISAR POR QUE NO LLEGA AGUA', 'criticidad': 'MEDIA', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': 'MIGUEL ANGEL', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-10', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 84}, {'fecha': '2026-07-07', 'equipo': 'BAÑO OFICINA CORRALES', 'actividad': 'FUGA DE AGUA', 'criticidad': 'MEDIA', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': 'MIGUEL ANGEL', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-10', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 85}, {'fecha': '2026-07-07', 'equipo': 'BAÑO DE CLIENTES DE CORRALES', 'actividad': 'FUGA DE AGUA', 'criticidad': 'MEDIA', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': 'MIGUEL ANGEL', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-10', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 86}, {'fecha': '2026-07-07', 'equipo': 'LAVANDERIA', 'actividad': 'INSTALAR COLGADOR DE TRAPEROS', 'criticidad': 'BAJA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': 'ANGEL VEGA', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-07-14', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 87}, {'fecha': '2026-07-07', 'equipo': 'VESTIER DE CORRALES', 'actividad': 'INSTALAR REJILLA EN SIFON DEL PISO', 'criticidad': 'BAJA', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': 'MIGUEL ANGEL', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-07-15', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 88}, {'fecha': '2026-07-07', 'equipo': 'PLATAFORMA DE VIDEOS', 'actividad': 'DESPLAZAR 35 CM HACIA ABAJO', 'criticidad': 'BAJA', 'rime': '5', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'CARLOS', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 89}, {'fecha': '2026-08-21', 'equipo': 'MANGA DE CORRALES - 3956', 'actividad': 'RETIRAR MALLA DETERIORADA, POSIBLE RIESGO DE CORTE EN LA VENTANA DE LA PUERTA QUE DIVIDE LA MANGA DE LA LINEA', 'criticidad': 'ALTA', 'rime': '9', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 90}, {'fecha': '2026-08-18', 'equipo': 'CUCHILLO NEUMATICO 10', 'actividad': 'MTTO BIMENSUAL 30 AGOSTO', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JOHN SOLANO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 91}, {'fecha': '2026-07-10', 'equipo': 'BAÑADERA', 'actividad': 'INSTALACION ELECTROVALVULA', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-11', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 92}, {'fecha': '2026-07-10', 'equipo': 'PELADORA DE PATAS 02', 'actividad': 'INSTALACION DE SOPORTES Y PLATO', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 93}, {'fecha': '2026-08-28', 'equipo': 'PUERTA MUELLE 1 SUBPRODUCTOS', 'actividad': 'AJUSTE DE GUIAS Y RUEDAS (YA LLEGARON RUEDAS)', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 94}, {'fecha': '2026-07-29', 'equipo': 'CUARTO DE PIELES - 3746', 'actividad': 'REVISION Y REPARACION LUMINARIA', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': 'JOHAN', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-07-30', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 95}, {'fecha': '2026-07-10', 'equipo': 'TUBERIA TECHO BENEFICIO', 'actividad': 'FUGA TECHO SALA ADMINISTRACION', 'criticidad': 'ALTA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': 'ALBERTO GIRALDO', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-07-15', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 96}, {'fecha': '2026-07-14', 'equipo': 'SIERRA CANAL 001', 'actividad': 'CALIBRACION DEL TENSOR', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'Brayan', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-07-15', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 97}, {'fecha': '2026-07-14', 'equipo': 'SIERRA CANAL 002', 'actividad': 'CALIBRACION DEL TENSOR', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'Brayan', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-07-09', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 98}, {'fecha': '2026-07-14', 'equipo': 'SIERRA CANAL 003', 'actividad': 'CALIBRACION DEL TENSOR', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'Brayan', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-07-09', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 99}, {'fecha': '2026-07-14', 'equipo': 'TRANSFERENCIA 1', 'actividad': 'CAMBIO DE CONTACTOS Y REVISION DE CABLEADO DE CONTROL', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-17', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 100}, {'fecha': '2026-07-14', 'equipo': 'TRANSFERENCIA 1', 'actividad': 'CAMBIO DE CONTACTOS Y REVISION DE CABLEADO DE CONTROL', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-17', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 101}, {'fecha': '2026-07-14', 'equipo': 'TRANSFERENCIA 2', 'actividad': 'REVISION Y ENGRAASE DE CADENA', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'MIGUEL ANGEL', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-07-17', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 102}, {'fecha': '2026-07-14', 'equipo': 'TRANSFERENCIA 2', 'actividad': 'REVISION Y ENGRAASE DE CADENA', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'MIGUEL ANGEL', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-07-17', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 103}, {'fecha': '2026-07-14', 'equipo': 'DESOLLADORA', 'actividad': 'CAMBIO DE CILINDRO HIDRAULICO', 'criticidad': 'ALTA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JOHN SOLANO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-22', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 104}, {'fecha': '2026-07-14', 'equipo': 'TUBERIA DE VAPOR BENEFICIO', 'actividad': 'CORRECCION DE FUGAS', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'METALMECANICO', 'responsable': 'ANGEL VEGA', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-07-15', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 105}, {'fecha': '2026-07-14', 'equipo': 'TUBERIA LINEA BENEFICIO', 'actividad': 'RETIRAR BASE DE LINEA', 'criticidad': 'MEDIA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'ALBERTO GIRALDO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-24', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 106}, {'fecha': '2026-07-14', 'equipo': 'DESOLLADORA', 'actividad': 'LUBRICACION CHUMACERAS Y AJUSTE CADENA', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JOHN SOLANO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-24', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 107}, {'fecha': '2026-07-14', 'equipo': 'CHAPA OFICINA JURIDICA', 'actividad': 'INSTALACION DE CHAPA', 'criticidad': 'ALTA', 'rime': '6', 'area': 'ADMINISTRATIVO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': 'MIGUEL ANGEL', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-07-15', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 108}, {'fecha': '2026-07-16', 'equipo': 'TUBO PEDESTAL FRENTE A DESOLLADORA', 'actividad': 'RETIRAR E INSTALAR UNA LAMINA', 'criticidad': 'MEDIA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'METALMECANICO', 'responsable': 'ALBERTO GIRALDO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-24', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 109}, {'fecha': '2026-08-21', 'equipo': 'ENMANGADO - 3958', 'actividad': 'PULIR HUECOS EN LAMINAS LATERALES DE LA MANGA DEL CAJON DE NOQUEO', 'criticidad': 'ALTA', 'rime': '9', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 110}, {'fecha': '2026-07-17', 'equipo': 'DESCENSOR DE GRILLETES', 'actividad': 'FABRICACION DE GUARDA A LAS 2 POLEAS', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PLAN DE ACCION', 'especialidad': 'METALMECANICO', 'responsable': 'ALBERTO GIRALDO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-24', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 111}, {'fecha': '2026-07-17', 'equipo': 'DESCENSOR DE GRILLETES', 'actividad': 'INSTALACION DE TEFLONES', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PLAN DE ACCION', 'especialidad': 'ELECTROMECANICO', 'responsable': 'CAMILO NIEVES', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-07-18', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 112}, {'fecha': '2026-07-17', 'equipo': 'SIERRA PECHO 02', 'actividad': 'LIMPIEZA, LUBRICACION Y ALMACENAMIENTO', 'criticidad': 'ALTA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 113}, {'fecha': '2026-08-28', 'equipo': 'PUERTA MUELLE 4 SUBPRODUCTOS', 'actividad': 'AJUSTE DE GUIAS Y RUEDAS (YA LLEGARON RUEDAS)', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 114}, {'fecha': '2026-07-21', 'equipo': 'CIRCUITOS DE TUBERIA PVC EN PTAP', 'actividad': 'REPARACION DE TUBERIA', 'criticidad': 'ALTA', 'rime': '9', 'area': 'AMBIENTAL', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'LOCATIVO', 'responsable': 'MIGUEL ANGEL', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-08-03', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 115}, {'fecha': '2026-07-21', 'equipo': 'RIEL DE IZADO', 'actividad': 'SOLDAR SOPORTE DE RIEL', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'JOHN SOLANO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-24', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 116}, {'fecha': '2026-07-21', 'equipo': 'PRIMER FRENO MANUAL PLATAFORMA 1', 'actividad': 'REALIZAR AJUSTE, QUEDA UN POCO ABIERTO Y DEJA PASAR LAS CANALES', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'JOHN SOLANO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-24', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 117}, {'fecha': '2026-07-21', 'equipo': 'FRENO MANUAL ESTIMULADOR', 'actividad': 'ALARGAR SOPORTE DEL FRENO PARA QUE LOS ANIMALES CON LAS PATAS NO ALCANCEN A ACCIONAR LA GUAYA Y LO ABRAN.', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'JOHN SOLANO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-24', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 118}, {'fecha': '2026-07-21', 'equipo': 'DESCENSOR DE GRILLETES', 'actividad': 'MODIFICAR TOPES', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'METALMECANICO', 'responsable': 'ALBERTO GIRALDO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-27', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 119}, {'fecha': '2026-07-21', 'equipo': 'PLATAFORMA #1', 'actividad': 'INSTALAR TRAVESAÑO EN BARANDA DE PLATAFORMA', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'ANGEL VEGA', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-24', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 120}, {'fecha': '2026-07-21', 'equipo': 'TINA DE PANDOS', 'actividad': 'ALARGAR LAS PATAS 20 CM.', 'criticidad': 'MEDIA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'CARLOS', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-08-01', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 121}, {'fecha': '2026-07-22', 'equipo': 'CAMBIO ENTRE LA CAVA 6A Y 6B', 'actividad': 'REVISAR Y ENDEREZAR', 'criticidad': 'ALTA', 'rime': '8', 'area': 'LOGISTICA', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'METALMECANICO', 'responsable': 'CARLOS', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-29', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 122}, {'fecha': '2026-07-22', 'equipo': 'CUCHILLO NEUMTICO #10', 'actividad': 'MTTO GENERAL', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JHON SOLANO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-08-01', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 123}, {'fecha': '2026-07-22', 'equipo': 'DESPERNANCADOR', 'actividad': 'MANTENIMIENTO A UNIDAD DE MANTNIMIENTO', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JOHN SOLANO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-24', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 124}, {'fecha': '2026-07-22', 'equipo': 'TABLERO BAÑADERA', 'actividad': 'INSTALAR PROTECCION', 'criticidad': 'ALTA', 'rime': '8', 'area': 'CORRALES', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-24', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 125}, {'fecha': '2026-07-22', 'equipo': 'CUCHILLO NEUMTICO #9', 'actividad': 'MTTO GENERAL', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JHON SOLANO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-24', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 126}, {'fecha': '2026-07-22', 'equipo': 'DIFERENCIAL MUELLE #7', 'actividad': 'INSTALACION', 'criticidad': 'ALTA', 'rime': '9', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JOHN SOLANO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-25', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 127}, {'fecha': '2026-07-22', 'equipo': 'TABLERO SIERRA PECHO', 'actividad': 'INSTALAR PROTECCION', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-24', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 128}, {'fecha': '2026-07-22', 'equipo': 'UNIDAD HIDRAULICA DE CABEZAS', 'actividad': 'MTTO AL DEPOSITO, CAMBIO DE ACEIE HIDRAULICO', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-29', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 129}, {'fecha': '2026-07-22', 'equipo': 'CUARTO DE OREO', 'actividad': 'REPOTENCIAR CIRCUITO ILUMINACION', 'criticidad': 'ALTA', 'rime': '', 'area': 'LOGISTICA', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-07-05', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 130}, {'fecha': '2026-08-21', 'equipo': 'ESCALERA DE NOQUEO - 3959', 'actividad': 'RETIRAR VARILLA QUE SUJETA EL PASAMANOS', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 131}, {'fecha': '2026-07-23', 'equipo': 'AGITADOR DEL POLIMERO PTAR', 'actividad': 'INSTALACION DEL MOTOR', 'criticidad': 'ALTA', 'rime': '8', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-24', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 132}, {'fecha': '2026-07-24', 'equipo': 'FILTRO DE SANGRE EN LA BATEA', 'actividad': 'ENDEREZAR LA BASE PORQUE NO ENCAJA', 'criticidad': 'MEDIA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': '', 'especialidad': 'ELECTROMECANICO', 'responsable': 'ALBERTO GIRALDO', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 133}, {'fecha': '2026-07-24', 'equipo': 'CUCHILLO NEUMATICO #9', 'actividad': 'MANTENIMIENTO BIMENSSUAL', 'criticidad': 'ALTA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JOHN SOLANO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-07-24', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 134}, {'fecha': '2026-07-27', 'equipo': 'CAMBIA VIAS MUELLE #7', 'actividad': 'CAMBIA VIAS FRENTE A CAVA 6B, SE QUEDA ABIERTO', 'criticidad': 'ALTA', 'rime': '8', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'CARLOS', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-08-01', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 135}, {'fecha': '2026-07-27', 'equipo': 'DESCADERADORA', 'actividad': 'INSTALAR CHUMACERAS Y BANDA', 'criticidad': 'ALTA', 'rime': '8', 'area': 'DESPOSTE', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'LEONEL', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-30', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 136}, {'fecha': '2026-07-27', 'equipo': 'CAVA RECEPCION DE VISCERAS', 'actividad': 'CARGUE DE REFRIGERANTE', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'REFRIGERACION', 'responsable': 'LEONEL', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-08-01', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 137}, {'fecha': '2026-08-28', 'equipo': 'PUERTA MUELLE 1 CANALES', 'actividad': 'AJUSTE DE GUIAS Y RUEDAS (YA LLEGARON RUEDAS)', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 138}, {'fecha': '2026-07-29', 'equipo': 'CORRAL DESEMBARCO - 3745', 'actividad': 'SOLDAR PARRILAS ANTIDESLIZANTES', 'criticidad': 'ALTA', 'rime': '8', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'CARLOS', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-07-31', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 139}, {'fecha': '2026-08-28', 'equipo': 'PUERTA MUELLE 3 CANALES', 'actividad': 'AJUSTE DE GUIAS Y RUEDAS (YA LLEGARON RUEDAS)', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 140}, {'fecha': '2026-07-29', 'equipo': 'COMPUERTAS DE LOS DESEMBARCOS Y MANGA DESDE DESEMBARCO HASTA CORRALES DE RECIBO', 'actividad': 'LUBRICACION', 'criticidad': 'MEDIA', 'rime': '5', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'CARLOS', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-08-06', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 141}, {'fecha': '2026-08-28', 'equipo': 'PUERTA MUELLE 4 CANALES', 'actividad': 'AJUSTE DE GUIAS Y RUEDAS (YA LLEGARON RUEDAS)', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 142}, {'fecha': '2026-07-31', 'equipo': 'RIEL DE BENEFICIO', 'actividad': 'RELLENAR RIEL ZONA DE SANGRIA', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'METALMECANICO', 'responsable': 'CARLOS', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-08-01', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 143}, {'fecha': '2026-08-05', 'equipo': 'SECABOTAS DE BENEFICIO - 3785', 'actividad': 'REVISAR, PASA CORRIENTE (SECABOTAS DEL MEDIO)', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 144}, {'fecha': '2026-07-31', 'equipo': 'REGISTRO DE MEDIDORES', 'actividad': 'TOMA DE EVIDENCIA A MEDIDORES, ACPM Y BOILER', 'criticidad': 'ALTA', 'rime': '10', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JOHAN PEREZ', 'supervisor': 'JAIRO LOPEZ', 'fecha_ejec': '2026-08-01', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 145}, {'fecha': '2026-08-03', 'equipo': 'MAQUINA CORTA CABEZAS', 'actividad': 'TABLERO ELECTRICO, PEDALES Y PULSADORES DE CONTROL', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'BRAYAN', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 146}, {'fecha': '2026-08-03', 'equipo': 'DESEMBARCO - 3752', 'actividad': 'ARREGLAR PUERTA', 'criticidad': 'ALTA', 'rime': '8', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'CARLOS', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-08-03', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 147}, {'fecha': '2026-08-03', 'equipo': 'PLATAFORMA NO.05 LA VUELTA S/N MOTOREDUCTOR', 'actividad': 'CONTROL, CABLEADO Y CONTACTOS', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 148}, {'fecha': '2026-08-03', 'equipo': 'DESOLLADORA', 'actividad': 'CAMBIO DE CHUMACERAS DEL TAMBOR', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 149}, {'fecha': '2026-08-03', 'equipo': 'PLATAFORMA NO.13 SIERRA CANAL S/N MOTOREDUCTOR', 'actividad': 'CONTROL, CABLEADO Y CONTACTOS', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 150}, {'fecha': '2026-08-03', 'equipo': 'PLATAFORMA NO.06 ANUDADO O MARCACION DE CANALES', 'actividad': 'CONTROL, CABLEADO Y CONTACTOS', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 151}, {'fecha': '2026-08-03', 'equipo': 'CUARTO DE POLEAS - 3770', 'actividad': 'REVISAR INTERRUPTOR', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 152}, {'fecha': '2026-08-03', 'equipo': 'PLATAFORMA NO.09 SIERRA PECHO S/N MOTOREDUCTOR', 'actividad': 'CONTROL, CABLEADO Y CONTACTOS', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'CAMILO N', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-08-08', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 153}, {'fecha': '2026-08-03', 'equipo': 'PLATAFORMA NO.10 VISCERAS BLANCAS S/N MOTOREDUCTOR', 'actividad': 'CONTROL, CABLEADO Y CONTACTOS', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'CAMILO N', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-08-08', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 154}, {'fecha': '2026-08-03', 'equipo': 'SIERRA CANAL - 3764', 'actividad': 'INSTALAR MANGUERA DESAGUE', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'CAMILO N', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-08-08', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 155}, {'fecha': '2026-08-03', 'equipo': 'PLATAFORMA NO.08- 01 DESOLLADORA S/N MOTOREDUCTOR', 'actividad': 'CONTROL, CABLEADO Y CONTACTOS', 'criticidad': 'ALTA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 156}, {'fecha': '2026-08-03', 'equipo': 'PLATAFORMA NO.08-02 DESOLLADORA S/N MOTOREDUCTOR', 'actividad': 'CONTROL, CABLEADO Y CONTACTOS', 'criticidad': 'ALTA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 157}, {'fecha': '2026-08-03', 'equipo': 'PLATAFORMA NO.08- 01 DESOLLADORA', 'actividad': 'TABLERO ELECTRICO', 'criticidad': 'ALTA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 158}, {'fecha': '2026-08-03', 'equipo': 'TRANSFERENCIA MECANICA 1', 'actividad': 'TABLERO ELECTRICO', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 159}, {'fecha': '2026-08-11', 'equipo': 'CUARTO DE QUIMICO DE PTAR - 3871', 'actividad': 'ADECUAR ILUMINACION Y CABLEADO', 'criticidad': 'ALTA', 'rime': '8', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 160}, {'fecha': '2026-08-11', 'equipo': 'PTAR - 3874', 'actividad': 'ADECUAR TABLERO ELECTRICO DE LOS EQUIPOS QUE NO HACEN PARTE DEL PROYECTO GYR', 'criticidad': 'ALTA', 'rime': '8', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 161}, {'fecha': '2026-08-28', 'equipo': 'PUERTA MUELLE 5 CANALES', 'actividad': 'AJUSTE DE GUIAS Y RUEDAS (YA LLEGARON RUEDAS)', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 162}, {'fecha': '2026-08-03', 'equipo': 'CAJON DE NOQUEO - 3682', 'actividad': 'TAPAR HUECO EN LA ENTRADA, LOS ANIMALES METEN LAS PATAS', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'CARLOS', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-08-03', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 163}, {'fecha': '2026-08-28', 'equipo': 'PLATAFORMA DE SANGRIA - 3962', 'actividad': 'INSTALAR LAMINA RODAPIE', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 164}, {'fecha': '2026-08-03', 'equipo': 'PUERTA DE OREO - 3754', 'actividad': 'AJUSTAR PUERTA Y LAMINAS SUELTAS DE LA PUERTA', 'criticidad': 'MEDIA', 'rime': '', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': 'MIGUEL ANGEL', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 165}, {'fecha': '2026-07-31', 'equipo': 'MAQUINA DE PANDOS', 'actividad': 'ADECUAR TABLERO ELECTRICO', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 166}, {'fecha': '2026-08-14', 'equipo': 'PLATAFORMA NO.05 LA VUELTA', 'actividad': 'CABLEADO CONTROL GENERAL', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-08-18', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 167}, {'fecha': '2026-08-03', 'equipo': 'RIEL DE OREO - 3767', 'actividad': 'REVISAR EL RIEL, SE ATASCAN LAS POLEAS', 'criticidad': 'ALTA', 'rime': '', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'CARLOS', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 168}, {'fecha': '2026-08-14', 'equipo': 'BOMBA MULTIETAPAS VSE 5 16-50 BARNES', 'actividad': 'INSPECCION CONEXIONES ELECTRICAS DEL MOTOR', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-08-18', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 169}, {'fecha': '2026-07-22', 'equipo': 'CAMBIA VIAS CAVA 9, RIEL 2 HACIA EL PASILLO', 'actividad': 'REVISAR Y ENDEREZAR', 'criticidad': 'ALTA', 'rime': '8', 'area': 'LOGISTICA', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'METALMECANICO', 'responsable': 'CARLOS FLOREZ', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-09-15', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 170}, {'fecha': '2026-08-28', 'equipo': 'ZONA SUCIA - 3974', 'actividad': 'LAMPARA DE EMERGENCIA COLGANDO', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 171}, {'fecha': '2026-08-04', 'equipo': 'FRENO MANUAL LIMPIEZA SUPERIOR', 'actividad': 'CAMBIO DE POLEA', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PLAN DE ACCION', 'especialidad': 'METALMECANICO', 'responsable': 'CARLOS', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-08-08', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 172}, {'fecha': '2026-08-04', 'equipo': 'FRENO MANUAL CORTE DE MANOS', 'actividad': 'CAMBIO DE POLEA', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'PLAN DE ACCION', 'especialidad': 'METALMECANICO', 'responsable': 'CARLOS FLOREZ', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 173}, {'fecha': '2026-08-04', 'equipo': 'FRENO MANUAL CORTE DE CABEZA', 'actividad': 'CAMBIO DE POLEA', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'PLAN DE ACCION', 'especialidad': 'METALMECANICO', 'responsable': 'JOHNNYS MENA', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 174}, {'fecha': '2026-08-04', 'equipo': 'MAQUINA TERMOENCOGIDO WEBOMATIC', 'actividad': 'INSPECCION Y PRUEBAS, NO LEVANTA PRESION', 'criticidad': 'ALTA', 'rime': '8', 'area': 'DESPOSTE', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 175}, {'fecha': '2026-08-04', 'equipo': 'INDICADORES DE BASCULAS', 'actividad': 'MUELLE 3, 4 Y PASILLO CAVA 8', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-08-10', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 176}, {'fecha': '2026-08-04', 'equipo': 'CUCHILLO NEUMATICO CONTINGENCIA JARVIS', 'actividad': 'ENSAMBLE DEL EQUIPO', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JHON SOLANO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-08-06', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 177}, {'fecha': '2026-08-04', 'equipo': 'COMPRESOR DAF', 'actividad': 'ADECUACION BASE DE MOTOR', 'criticidad': 'ALTA', 'rime': '8', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'ALBERTO GIRALDO', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-08-08', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 178}, {'fecha': '2026-08-04', 'equipo': 'PASILLO DE LINEA - 3779', 'actividad': 'REPARAR O CAMBIAR LAMPARA', 'criticidad': 'ALTA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 179}, {'fecha': '2026-08-04', 'equipo': 'ETIQUETADO', 'actividad': 'CAMBIAR LAMPARA', 'criticidad': 'MEDIA', 'rime': '', 'area': 'DESPOSTE', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTRICO', 'responsable': 'YEISON', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-08-05', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 180}, {'fecha': '2026-08-04', 'equipo': 'PLATAFORMA HIDRAULICA', 'actividad': 'INSTALACION PUNTO ELECTRICO', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 181}, {'fecha': '2026-07-04', 'equipo': 'CALDERA 01', 'actividad': 'CORRECCION FUGA MANHOLE SUPERIOR', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 182}, {'fecha': '2026-08-11', 'equipo': 'PTAR - 3869', 'actividad': 'REVISAR BOMBA AUTOCEBANTE DEL DAF, ESTA FRENADA Y SE DISPARA LA PROTECCION', 'criticidad': 'ALTA', 'rime': '6', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'JOHN SOLANO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 183}, {'fecha': '2026-07-10', 'equipo': 'PELADORA DE PATAS 02', 'actividad': 'TRASLADO DE MOTOR', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 184}, {'fecha': '2026-08-05', 'equipo': 'AREA DE CABEZAS - 3784', 'actividad': 'CAMBIAR VALVULA', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'CAMILO', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '2026-08-06', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 185}, {'fecha': '2026-08-28', 'equipo': 'PUERTAS DE DESEMBARCO - 4009', 'actividad': 'LUBRICACION DE LAS PUERTAS', 'criticidad': 'ALTA', 'rime': '9', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 186}, {'fecha': '2026-08-06', 'equipo': 'AREA DE SANGRIA - 3848', 'actividad': 'ASEGURAR CABLE PARA QUE LOS ANIMALES NO LO REVIENTEN CON LAS PATAS', 'criticidad': 'ALTA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 187}, {'fecha': '2026-08-21', 'equipo': 'SANGRIA (PICADO) - 3961', 'actividad': 'PULIR BORDES FILOSOS EN EL PASAMANOS DONDE QUITAN LAS MANOS', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 188}, {'fecha': '2026-08-11', 'equipo': 'PLANTA DE BENEFICIO - 3870', 'actividad': 'CORREGIR FUGAS DE AGUA EN TODA LA PLANTA', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 189}, {'fecha': '2026-08-12', 'equipo': 'ETIQUETADO - 3899', 'actividad': 'CAMBIO DE SILICONA POR HONGOS', 'criticidad': 'ALTA', 'rime': '8', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 190}, {'fecha': '2026-08-13', 'equipo': 'LAVAMANOS DESPOSTE - 3903', 'actividad': 'ASEGURAR VALVULAS DE LAVAMANOS', 'criticidad': 'ALTA', 'rime': '8', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 191}, {'fecha': '2026-08-13', 'equipo': 'SALA DE LACTANCIA - 3907', 'actividad': 'INSTALACION DE VENTILADOR', 'criticidad': 'MEDIA', 'rime': '8', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 192}, {'fecha': '2026-08-13', 'equipo': 'LAVADO DE EPPS - 3896', 'actividad': 'ANCLAR TUBO QUE SE SOLTO DEL PANEL', 'criticidad': 'ALTA', 'rime': '8', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 193}, {'fecha': '2026-08-14', 'equipo': 'CAVA 6B - 3924', 'actividad': 'ARREGLAR PERFIL, LAMINA SUELTA EN LA PUERTA DE INGRESO', 'criticidad': 'ALTA', 'rime': '8', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 194}, {'fecha': '2026-07-01', 'equipo': 'MESSANINI VICERAS ROJAS', 'actividad': 'TUBERIA INOX DE 3/4', 'criticidad': 'MEDIA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 195}, {'fecha': '2026-07-10', 'equipo': 'MAQUINA DE CABEZAS', 'actividad': 'TABLERO ELECTRICO', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '2026-08-05', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 196}, {'fecha': '2026-08-03', 'equipo': 'PELADORA DE PATAS 1 FRIGOTEC 100 UNIDADES- 15 HP', 'actividad': 'TABLERO ELECTRICO', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-14', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 197}, {'fecha': '2026-08-11', 'equipo': 'RAMPA ENTRE RECEPCION - COMERCIALIZACION Y DE COMERCIALIZACION - BENEFICIO - 3795', 'actividad': 'HABILITAR PARRILLAS MOVIBLES EN LAS RAMPAS', 'criticidad': 'ALTA', 'rime': '8', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'CARLOS FLOREZ', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 198}, {'fecha': '2026-08-12', 'equipo': 'PORCIONADO - 3897', 'actividad': 'REALIZAR CAMBIO DE REFLECTOR QUEMADO', 'criticidad': 'ALTA', 'rime': '7', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 199}, {'fecha': '2026-08-12', 'equipo': 'CANASTILLAS SUCIAS DESPOSTE - 3898', 'actividad': 'CAMBIAR LAMPARAS Y TOMA DAÑADO', 'criticidad': 'ALTA', 'rime': '7', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 200}, {'fecha': '2026-08-14', 'equipo': 'VISCERAS BLANCAS - 3936', 'actividad': 'ASEGURAR LAMINA SUERTA EN EL PANEL', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 201}, {'fecha': '2026-08-14', 'equipo': 'MAQUINA DE PANDOS - 3937', 'actividad': 'ASEGURAR BASE DEL SOPORTE DE LA TUBERIA', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 202}, {'fecha': '2026-08-25', 'equipo': 'FILTRO SANITARIO DE LINEA - 3985', 'actividad': 'FUGA DE AGUA POR LA VALVULA PUSH', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 203}, {'fecha': '2026-08-11', 'equipo': 'CAPTACION - 3884', 'actividad': 'NO SE CUENTA CON ILUMINACION EN CAPTACION', 'criticidad': 'ALTA', 'rime': '7', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-07-15', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 204}, {'fecha': '2026-08-28', 'equipo': 'CORRAL DE OBSERVACION - 4010', 'actividad': 'LUBRICAR EL BRETE DE INMOVILIZACION DE ANIMALES', 'criticidad': 'ALTA', 'rime': '9', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 205}, {'fecha': '2026-08-12', 'equipo': 'BANDA DEL CEBO - 3901', 'actividad': 'CUBRIR CABLEADO EXPUESTO', 'criticidad': 'ALTA', 'rime': '7', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 206}, {'fecha': '2026-08-13', 'equipo': 'PASILLO PESAJE - 3904', 'actividad': 'CAMBIO DE REFLECTOR', 'criticidad': 'ALTA', 'rime': '7', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 207}, {'fecha': '2026-08-18', 'equipo': 'PUERTA CAVA DE PATAS - 3950', 'actividad': 'INSTALAR TAPA A CAJA DE INTERRUPTOR EXTERIOR DE LA CAVA DE CABEZAS', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 208}, {'fecha': '2026-08-19', 'equipo': 'CUARTO DE INSUMOS LYD - 3953', 'actividad': 'REVISAR EXTRACTOR, NO FUNCIONA', 'criticidad': 'PDTE RECURSO', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 209}, {'fecha': '2026-08-25', 'equipo': 'SANGRIA - 3985', 'actividad': 'FUGA DE AGUA POR LA VALVULA PUSH', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 210}, {'fecha': '2026-08-14', 'equipo': 'OFICINA DE GESTION HUMANA - 3927', 'actividad': 'CAMBIO DE LUMINARIA', 'criticidad': 'ALTA', 'rime': '7', 'area': 'ADMINISTRATIVO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 211}, {'fecha': '2026-08-26', 'equipo': 'LUCES DE EMERGENCIA - 3997', 'actividad': 'INSTALAR ESTAS LUCES ENCIMA DE LAS PUERTAS DE SALIDA DE EMERGENCIA', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 212}, {'fecha': '2026-08-28', 'equipo': 'ENTRE EL CUARTO DE PIELES Y EL LAVADERO DE TRANSCARNES - 3968', 'actividad': 'SE REQUIERE ASEGURAR LOS CABLES QUE ESTAN EXPUESTOS', 'criticidad': 'ALTA', 'rime': '7', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 213}, {'fecha': '2026-08-04', 'equipo': 'SALA DE EMERGENCIA', 'actividad': 'REVISAR ILUMINACION EN EL LADO DEL BAÑO', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 214}, {'fecha': '2026-08-18', 'equipo': 'TIJERA CORTA PATAS 02', 'actividad': 'MTTO GENERAL', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-09-12', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 215}, {'fecha': '2026-08-13', 'equipo': 'DESCENSOR DE GRILLETES - 3910', 'actividad': 'REVISAR TOPE, SE ESTA PASANDP Y SE CAEN LOS GRILLETES', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'JOHN SOLANO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 216}, {'fecha': '2026-08-13', 'equipo': 'BANDA DE LOS BAJADORES - 3906', 'actividad': 'ASEGURAR TAPA DEL MOTOR DE LA BANDA, SE SUELTA MUY SEGUIDO', 'criticidad': 'ALTA', 'rime': '7', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'CAMILO NIEVES', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 217}, {'fecha': '2026-07-14', 'equipo': 'LAMAPRA ANTIPLAGA', 'actividad': 'INSTALACION ADMINISTRACION', 'criticidad': 'ALTA', 'rime': '6', 'area': 'ADMINISTRATIVO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 218}, {'fecha': '2026-07-29', 'equipo': 'BAÑO DE DESEMBARCO - 3692', 'actividad': 'FUGA DE AGUYA', 'criticidad': 'MEDIA', 'rime': '6', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 219}, {'fecha': '2026-07-22', 'equipo': 'TRASLADO DE MUEBLE', 'actividad': 'COMERCIAL', 'criticidad': 'BAJA', 'rime': '5', 'area': 'ADMINISTRATIVO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 220}, {'fecha': '2026-08-28', 'equipo': 'FILTRO SANITARIO DE HOMBRES - 3969', 'actividad': 'REVISION DE EXTRACTOR', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 221}, {'fecha': '2026-08-28', 'equipo': 'FILTRO SANITARIO DE HOMBRES - 3970', 'actividad': 'ARREGLO DE LAMPARAS', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 222}, {'fecha': '2026-08-14', 'equipo': 'CUARTO DE POLEAS - 3935', 'actividad': 'RETIRAR CABLE EXPUESTO', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': 'ERIK FLOREZ', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 223}, {'fecha': '2026-08-14', 'equipo': 'SIERRA DE CANALES 001 JARVIS', 'actividad': 'CALIBRACION DEL TENSOR', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'CAMILO NIEVES', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 224}, {'fecha': '2026-08-14', 'equipo': 'PLATAFORMA DE ANGRIA - 3929', 'actividad': 'INSTALAR UNA BARANDA O UNA BARRERA PARA QUE LOS OPERARIOS NO SE CAIGAN', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'CARLOS FLOREZ', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 225}, {'fecha': '2026-08-14', 'equipo': 'VENTANA DECOMISOS VISCERAS ROJAS - 3931', 'actividad': 'ASEGURAR A LA PUERTA DE TAL MANERA QUE NO SE ABRA SOLA', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'ALBERTO', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 226}, {'fecha': '2026-08-14', 'equipo': 'PLATAFORMA DE LAVADO SUPERIOR - 3932', 'actividad': 'GIRAR LA ARGOLLA DE ENGANCHE DE LA CADENA', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'ALBERTO', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 227}, {'fecha': '2026-07-29', 'equipo': 'ILUMINACION CORRALES - 3744', 'actividad': 'Reflector del corral R2 y del pasillo , R21, R45, R46.\nCorrales C1 ,C2, C22, C37.\nCorrales B8 y B9', 'criticidad': 'ALTA', 'rime': '6', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 228}, {'fecha': '2026-08-13', 'equipo': 'PASILLO LLEGANDO A LA ZONA VIP EN CORRALES - 3921', 'actividad': 'MODIFICAR POSICION DEL REFLECTOR, QUE APUNTE HACIA DONDE SUBEN LOS GANADOS', 'criticidad': 'ALTA', 'rime': '6', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 229}, {'fecha': '2026-08-14', 'equipo': 'CALDERA 1 TERMO VAPOR', 'actividad': 'PRUEBA DE FUNCIONAMIENTO', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'CAMILO NIEVES', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 230}, {'fecha': '2026-08-14', 'equipo': 'SECADORA INDUSTRIAL DANUBE', 'actividad': 'LIMPIEZA DE FILTROS', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'BRAYAN', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 231}, {'fecha': '2026-08-25', 'equipo': 'SALON MULTIPLE BENEFICIO - 3993', 'actividad': 'HABILITAR EXTRCTORES', 'criticidad': 'MEDIA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 232}, {'fecha': '2026-08-25', 'equipo': 'BAÑOS DE HOMBRES BENEFICIO - 3992', 'actividad': 'HABILITAR EXTRCTORES', 'criticidad': 'MEDIA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 233}, {'fecha': '2026-08-03', 'equipo': 'OFICINA DE TIC - 3685', 'actividad': 'CAMBIAR LAMPARA', 'criticidad': 'MEDIA', 'rime': '5', 'area': 'ADMINISTRATIVO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 234}, {'fecha': '2026-08-14', 'equipo': 'SECADORA INDUSTRIAL BYC TECHNOLOGIES', 'actividad': 'LIMPIEZA DE FILTROS', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'BRAYAN', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 235}, {'fecha': '2026-08-14', 'equipo': 'TINA DE PATAS - 3938', 'actividad': 'ARREGLAR ESQUINAS Y PULIR FILOS', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'ALBERTO', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 236}, {'fecha': '2026-08-03', 'equipo': 'SALON DE OREO - 3753', 'actividad': 'RETIRAR 4 REFLECORES QUE NO PRENDEN', 'criticidad': 'MEDIA', 'rime': '5', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 237}, {'fecha': '2026-08-14', 'equipo': 'DESOLLADORA', 'actividad': 'LUBRICACION CHUMACERAS Y ALINEACION Y TENSION DE CADENA', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 238}, {'fecha': '2026-08-14', 'equipo': 'TRANSFERENCIA MECANICA 1', 'actividad': 'CAMBIO DE CONTACTOS', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 239}, {'fecha': '2026-08-14', 'equipo': 'TRANSFERENCIA MECANICA 1', 'actividad': 'LUBRICACION CHUMACERAS Y CADENA', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 240}, {'fecha': '2026-08-14', 'equipo': 'TRANSFERENCIA MECANICA 2', 'actividad': 'CAMBIO DE CONTACTOS', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 241}, {'fecha': '2026-08-14', 'equipo': 'TRANSFERENCIA MECANICA 2', 'actividad': 'LUBRICACION CHUMACERAS Y CADENA', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 242}, {'fecha': '2026-08-14', 'equipo': 'DESPEZUÑADORA ELECTRICA ASERAGRO', 'actividad': 'LUBRICACION DE CADENA', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 243}, {'fecha': '2026-06-18', 'equipo': 'LINEA DE BENEFICIO', 'actividad': 'ALINEAR DIFERENCIAL DE CONTINGENCIA', 'criticidad': 'ALTA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 244}, {'fecha': '2026-08-11', 'equipo': 'PTAR - 3868', 'actividad': 'REVISAR BOMBA AUTOCEBANTE DEL TANQUE FISICO-QUIMICO Y SI SE VA A QUITAR TOCA ADECUAR LA TUBERIA PARA REALIZAR LAS PURGAS', 'criticidad': 'ALTA', 'rime': '6', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 245}, {'fecha': '2026-08-13', 'equipo': 'BANDA DEL HUESO - 3905', 'actividad': 'CAMBIO DE FRAGMENTOS PARTIDOS', 'criticidad': 'ALTA', 'rime': '6', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 246}, {'fecha': '2026-08-18', 'equipo': 'TANQUE CAÑON DE VISCERAS BLANCAS', 'actividad': 'CAMBIO DE CILINDRO NEUMATICO', 'criticidad': 'ALTA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'BRAYAN', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 247}, {'fecha': '2026-07-16', 'equipo': 'TUBO PVC DEBAJO DE RAMPA CORRALES 3640', 'actividad': 'ADECUACION', 'criticidad': 'MEDIA', 'rime': '6', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 248}, {'fecha': '2026-08-18', 'equipo': 'UNIDAD HIDRAULICA DESOLLADORA', 'actividad': 'MTTO GENERAL AL DEPOSITO', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 249}, {'fecha': '2026-08-18', 'equipo': 'PATAS Y MANOS - 3945', 'actividad': 'REVISAR SUPERFICIE FILOSA DE TINA DEL AREA DE PATAS', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'ALBERTO', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 250}, {'fecha': '2026-08-03', 'equipo': 'ANTIGUA CAJA DE PESAJE - 3755', 'actividad': 'RETIRARLA Y TAPAR EL HUECO', 'criticidad': 'BAJA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 251}, {'fecha': '2026-08-18', 'equipo': 'TRANSFERENCIA 1', 'actividad': 'CAMBIO DE CHUMACERAS DE LA POLEA', 'criticidad': 'ALTA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 252}, {'fecha': '2026-08-18', 'equipo': 'TRANSFERENCIA 2', 'actividad': 'CAMBIO DE CHUMACERAS DE LA POLEA', 'criticidad': 'ALTA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 253}, {'fecha': '2026-08-28', 'equipo': 'VALVULA DE PURGA DE CONDENSADOS DEL DISTRIBUIDOR DE LA CALDERA - 3965', 'actividad': 'TIENE FUGA', 'criticidad': 'ALTA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 254}, {'fecha': '2026-08-03', 'equipo': 'BASCULA 1 CORRALES - 3689', 'actividad': 'RETIRAR LA ULTIMA TABLA DE ARRIBA , NO DEJA VER LOS CODIGOS DE LOS ANIMAES', 'criticidad': 'MEDIA', 'rime': '5', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 255}, {'fecha': '2026-08-19', 'equipo': 'EXTRACTOR E INYECTOR AREA DE CABEZAS - 3951', 'actividad': 'INSPECCIONAR SI SE ENCUENTRAN DESPRENDIDOS DE LA BASE, FAVOR SOLDAR', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'CARLOS FLOREZ', 'supervisor': 'CAMILO NIEVES', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 256}, {'fecha': '2026-06-17', 'equipo': 'TANQUE DE HOMOGENIZACION', 'actividad': 'ADECUAR CABLEADO', 'criticidad': 'BAJA', 'rime': '', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 257}, {'fecha': '2026-08-21', 'equipo': 'CAJON DE NOQUEO - 3955', 'actividad': 'REVISAR SEGUROS, QUEDAN MUY RALES Y EL PESO HACE QUE SE ABRAN Y SE SALGAN LOS ANIMALES VIVOS', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'CARLOS FLOREZ', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 258}, {'fecha': '2026-08-14', 'equipo': 'PLATAFORMA DE ACIDO LACTICO - 3933', 'actividad': 'CAMBIAR LOS FRENOS DE LAS RUEDAS', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 259}, {'fecha': '2026-08-05', 'equipo': 'INYECTOR # 5', 'actividad': 'REALIZAR MTTO AL MOTOR', 'criticidad': 'ALTA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'SERGIO TORRA', 'supervisor': 'SERGIO TORRA', 'fecha_ejec': '2026-09-15', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 260}, {'fecha': '2026-07-16', 'equipo': 'PUERTAS DE TODOS LOS CORRALES', 'actividad': 'REPARAR PASADORES DE LAS PUERTAS Y REALIZAR PEDIDO DE LO QUE SE NECESITE DE MAS.', 'criticidad': 'BAJA', 'rime': '5', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 261}, {'fecha': '2026-07-07', 'equipo': 'DESEMBARCO - 3613', 'actividad': 'CAMBIO DE APERTUA DE PUERTA', 'criticidad': 'BAJA', 'rime': '4', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 262}, {'fecha': '2026-07-07', 'equipo': 'CORRAL RETENIDOS - 3613', 'actividad': 'CAMBIO DE APERTUA DE PUERTA', 'criticidad': 'BAJA', 'rime': '4', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 263}, {'fecha': '2026-08-21', 'equipo': 'IZADO - 3960', 'actividad': 'GIRAR GANCHO DE LA CADENA DE POCISION VERTICAL A POCISION HORIZONTAL EN EL POSTE AL LADO DEL SIFON DE SANGRIA', 'criticidad': 'ALTA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 264}, {'fecha': '2026-08-25', 'equipo': 'SIERRA CANAL 02', 'actividad': '* CAMBIO DE SWITHCES\n* CALIBRACION DEL TENSOR\n* VOLTEAR Y AJUSTAR LAS GUIAS\n* CAMBIO DE RODAMIENTOS DE LA VOLANTA DELANTERA\n* CAMBIO DEL RETENEDOR AVERIADO', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': 'CAMILO NIEVES', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 265}, {'fecha': '2026-06-17', 'equipo': 'TANQUE DE ROJAS', 'actividad': 'ADECUAR CABLEADO', 'criticidad': 'BAJA', 'rime': '', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 266}, {'fecha': '2026-08-03', 'equipo': 'PUERTA CAVA RETENIDOS - 3763', 'actividad': 'RETIRAR O CAMBIAR E INSTALAR TAPA', 'criticidad': 'BAJA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 267}, {'fecha': '2026-08-03', 'equipo': 'DETRAS DE PLATAFORMA VISCERAS ROJAS - 3765', 'actividad': 'TAPAR HUECO EN EL PANEL', 'criticidad': 'BAJA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 268}, {'fecha': '2026-08-03', 'equipo': 'DETRAS DE PLATAFORMA DE PESAJE - 3762', 'actividad': 'QUITAR GANCHOS Y TAPAR HUECOS EN EL PANEL', 'criticidad': 'BAJA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 269}, {'fecha': '2026-08-03', 'equipo': 'PUERTA CAVA RETENIDOS - 3761', 'actividad': 'REVISAR CAJA TERMOPLASTICA QUE ESTA AL LADO DE LA PUERTA DE LA CAVA Y SI NO ESTA EN USO, RETIRAR', 'criticidad': 'BAJA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 270}, {'fecha': '2026-08-03', 'equipo': 'MARCO PUERTA DEL CUARTO DE POLEAS - 3757', 'actividad': 'AJUSTAR PERFIL', 'criticidad': 'BAJA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 271}, {'fecha': '2026-08-04', 'equipo': 'CORRALES - 3778', 'actividad': 'RECOGER MATERIAL EN DESUSO EN ZONA DE DESEMBARCO Y DEBAJO DE LA RAMPA', 'criticidad': 'BAJA', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 272}, {'fecha': '2026-08-11', 'equipo': 'PTAR - 3879', 'actividad': 'TUBERIA DE AGUA QUE PASA POR LA PTAR Y VA HACIA LA BAÑADERA ESTA DESPEGADA', 'criticidad': 'ALTA', 'rime': '5', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 273}, {'fecha': '2026-08-11', 'equipo': 'BOMBA DE CLORO GASEOSO - PTAP - 3886', 'actividad': 'NO ESTA LEVANTANDO PRESION', 'criticidad': 'ALTA', 'rime': '5', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 274}, {'fecha': '2026-08-11', 'equipo': 'PLANTA TRATAMIENTO 1, PTAP - 3887', 'actividad': 'REALIZAR MANTENIMIENTO DE LA BOMBA DE FILTRACIÓN QUE ACTUA COMO BACKUP', 'criticidad': 'ALTA', 'rime': '5', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 275}, {'fecha': '2026-08-12', 'equipo': 'ETIQUETADO - 3900', 'actividad': 'RETIRAR SOPORTE EN DESUSO Y AJUSTE DE TAPAS DE TOMAS ELECTRICOS', 'criticidad': 'ALTA', 'rime': '5', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 276}, {'fecha': '2026-08-03', 'equipo': 'LINEA - FRENTE A PRIMERA PLATAFORMA - 3768', 'actividad': 'AJUSTE DE LAMINA SUELTA', 'criticidad': 'BAJA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 277}, {'fecha': '2026-08-03', 'equipo': 'PLATAFORMA DE LIMPIEZA SUPERIOR - 3766', 'actividad': 'ARREGLO DE VALVULA DEL AGUA', 'criticidad': 'BAJA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 278}, {'fecha': '2026-06-23', 'equipo': 'CAVA 5', 'actividad': 'ACOPLAR TUBERIA LUZ', 'criticidad': 'MEDIA', 'rime': '4', 'area': 'LOGISTICA', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 279}, {'fecha': '2026-08-28', 'equipo': 'PLATAFORMA DE SANGRIA - 3963', 'actividad': 'INSTALAR LAMINA RODAPIE', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 280}, {'fecha': '2026-08-18', 'equipo': 'VISCERAS BLANCAS - 3942', 'actividad': 'ASEGURAR PERFIL EN LA PUERTA DE INGRESO', 'criticidad': 'ALTA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 281}, {'fecha': '2026-08-03', 'equipo': 'FIN DE LINA, EN LA PARTE ALTA DE LA PUERTA DE VIDRIO - 3759', 'actividad': 'REVISAR TIBO OXIDADO Y SI ESTA SIN USO, QUITARLO', 'criticidad': 'BAJA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 282}, {'fecha': '2026-08-03', 'equipo': 'CUARTO DE POLEAS - 3760', 'actividad': 'ADECUAR LUCES DEL AREA', 'criticidad': 'BAJA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 283}, {'fecha': '2026-08-11', 'equipo': 'BOMBAS DE PTAR - 3880', 'actividad': 'ADECUAR CABLEADO DE LAS BOMBAS DE HOMOGENIZACION, ROJAS, VERDES Y TAMIZ', 'criticidad': 'ALTA', 'rime': '', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 284}, {'fecha': '2026-08-11', 'equipo': 'TABLERO PTAP - 3883', 'actividad': 'CAMBIAR TABLERO ELECTRICO, YA QUE TIENE TODOS LOS PUESTOS QUEMADOS', 'criticidad': 'ALTA', 'rime': '', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 285}, {'fecha': '2026-08-14', 'equipo': 'VISCERAS BLANCAS - 3939', 'actividad': 'LAMPARAS EN MAL ESTADO', 'criticidad': 'MEDIA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 286}, {'fecha': '2026-08-19', 'equipo': 'CABLEADO AREA DE CABEZAS - 3952', 'actividad': 'SE REQUIERE MANTENIMIENTO AL CABLEADO QUE ESTA EN MAL ESTADO', 'criticidad': 'ALTA', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 287}, {'fecha': '2026-08-28', 'equipo': 'PUERTA ENTRE PASILLO DE LINEA Y PASILLO DE CAVAS - 3975', 'actividad': 'INSTALAR MANIJA A LA PUERTA', 'criticidad': 'ALTA', 'rime': '6', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': 'EDGAR MIGUEL', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 288}, {'fecha': '2026-08-11', 'equipo': 'AGITADOR RAPIDO DEL DAF PTAR - 3873', 'actividad': 'MTTO AL MOTORREDUCTOR', 'criticidad': 'PDTE RECURSO', 'rime': '', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 289}, {'fecha': '2026-08-11', 'equipo': 'CAPTACION - 3877', 'actividad': 'SELLO MECANICO A BOMBA DE 25 HP\nREVISAR BOMBA DE 15 HP DEBIDO A QUE DIFICULTA EL CARGEUE Y POR CONSIGUIENTE EL BOMBEO', 'criticidad': 'ALTA', 'rime': '', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 290}, {'fecha': '2026-09-18', 'equipo': 'DAFF', 'actividad': 'ARMAR E INSTALAR CAJA REDUCTORA DEL MEZCLADOR', 'criticidad': 'ALTA', 'rime': '8', 'area': 'AMBIENTAL', 'clasificacion': 'MANTENIMIENTO', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 291}, {'fecha': '2026-09-18', 'equipo': 'FRENO AUTOMATICO', 'actividad': 'MTTO CILINDRO 1', 'criticidad': 'ALTA', 'rime': '8', 'area': 'OTRO', 'clasificacion': '', 'especialidad': '', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 292}, {'fecha': '2026-09-18', 'equipo': 'FRENO AUTOMATICO', 'actividad': 'MTTO CILINDRO 2', 'criticidad': 'ALTA', 'rime': '8', 'area': 'OTRO', 'clasificacion': '', 'especialidad': '', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 293}, {'fecha': '2026-09-18', 'equipo': 'FRENO AUTOMATICO', 'actividad': 'MTTO CILINDRO 3', 'criticidad': 'ALTA', 'rime': '8', 'area': 'OTRO', 'clasificacion': '', 'especialidad': '', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 294}, {'fecha': '2026-09-18', 'equipo': 'FRENO AUTOMATICO', 'actividad': 'MTTO CILIUNDRO 4', 'criticidad': 'ALTA', 'rime': '8', 'area': 'OTRO', 'clasificacion': '', 'especialidad': '', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 295}, {'fecha': '2026-09-18', 'equipo': 'FRENO AUTOMATICO', 'actividad': 'CAMBIO ELECTROVALVULAS 2 UND', 'criticidad': 'ALTA', 'rime': '8', 'area': 'OTRO', 'clasificacion': '', 'especialidad': '', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 296}, {'fecha': '2026-09-21', 'equipo': 'CAVA DE PATAS - 4015', 'actividad': 'LAMPARA CON RIESGO DE CAIDA', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 297}, {'fecha': '2026-09-21', 'equipo': 'CORRAL DE APRETAMIENTO - 4017', 'actividad': 'INSTALAR CADENA AL PORTON YA QUE LOS ANIMALES REVIENTAN LOS LAZOS', 'criticidad': 'MEDIA', 'rime': '7', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 298}, {'fecha': '2026-09-21', 'equipo': 'AREA DE CRIBADO - 4024', 'actividad': 'RETIRAR O REUBICAR CABLE 440V', 'criticidad': 'ALTA', 'rime': '9', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 299}, {'fecha': '2026-09-21', 'equipo': 'CAVA DE RETENIDOS - 4030', 'actividad': 'REPARAR LAMINA DE LA COLUMNA Y COMPLETAR PERFIL PLASTICO', 'criticidad': 'MEDIA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 300}, {'fecha': '2026-09-21', 'equipo': 'CAVA DE RETENIDOS - 4037', 'actividad': 'REPARAR ENCHAPE AL LADO DE LA PUERTA POR FUERA LADO MUELLE', 'criticidad': 'MEDIA', 'rime': '7', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 301}, {'fecha': '2026-09-21', 'equipo': 'CAVA DE RETENIDOS - 4038', 'actividad': 'RETIRAR CORTINA, TAPAR HUECOS Y DAR ACABDO SANITARIO', 'criticidad': 'BAJA', 'rime': '5', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 302}, {'fecha': '2026-09-21', 'equipo': 'CAVA DE ACONDICIONAMIENTO - 4040', 'actividad': 'CAMBIO DE CAJA DE CONTROL', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 303}, {'fecha': '2026-09-21', 'equipo': 'PORTERIA 5-2 - 4025', 'actividad': 'REVISAR Y RETIRAR CABLEADO EN DESUSO', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 304}, {'fecha': '2026-09-21', 'equipo': 'PLATAFORMA CONDENSADORA - 4055', 'actividad': 'SOLDAR PASAMANOS', 'criticidad': 'ALTA', 'rime': '9', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 305}, {'fecha': '2026-09-21', 'equipo': 'PLATAFORMA CONDENSADORA - 4056', 'actividad': 'PLATAFORMA MUY DETERIORADA', 'criticidad': 'ALTA', 'rime': '9', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 306}, {'fecha': '2026-09-21', 'equipo': 'ESCALERAS CASINO - 4057', 'actividad': 'RETIRAR OBJETOS CORTOPUNZANTES', 'criticidad': 'MEDIA', 'rime': '7', 'area': 'ADMINISTRATIVO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 307}, {'fecha': '2026-09-21', 'equipo': 'PASILLO OFICINAS DESPOSTE - 4058', 'actividad': 'REPARAR LAMPARA FRENTE A OFICINA CALIDAD', 'criticidad': 'ALTA', 'rime': '9', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 308}, {'fecha': '2026-09-21', 'equipo': 'CORRAL DE APRETAMIENTO - 4062', 'actividad': 'RESTRINGIR ACCESO', 'criticidad': 'BAJA', 'rime': '5', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 309}, {'fecha': '2026-07-16', 'equipo': 'CAJA DE TACOS DEBAJO DE CASETA DE PESAJE CORRALES - 4060', 'actividad': 'REALIZAR MTTO A CAJA DE TACOS', 'criticidad': 'MEDIA', 'rime': '6', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 310}, {'fecha': '2026-09-21', 'equipo': 'PATAS Y VISCERAS BLANCAS - 4064', 'actividad': 'REEMPLAZAR LAMPARAS QUEMADAS', 'criticidad': 'ALTA', 'rime': '8', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 311}, {'fecha': '2026-09-21', 'equipo': 'PTAR - 4066', 'actividad': 'ADECUAR TUBERIA DE LODOS ACUOSOS', 'criticidad': 'MEDIA', 'rime': '7', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 312}, {'fecha': '2026-09-21', 'equipo': 'PTAR - 4067', 'actividad': 'ADECUAR LUCES PARA TRABAJAR', 'criticidad': 'ALTA', 'rime': '9', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 313}, {'fecha': '2026-09-21', 'equipo': 'PTAP - 4068', 'actividad': 'ALIMENTAR REFLECTORES QUE INSTALARON EN PTAP', 'criticidad': 'MEDIA', 'rime': '7', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 314}, {'fecha': '2026-09-21', 'equipo': 'PTAP - 4069', 'actividad': 'CAMBIAR EMPQUES DE LOS FILTTROS', 'criticidad': 'ALTA', 'rime': '9', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 315}, {'fecha': '2026-09-21', 'equipo': 'PTAP - 4075', 'actividad': 'SOLDADURA DE PASAMANOS PLANTA 2', 'criticidad': 'ALTA', 'rime': '9', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 316}, {'fecha': '2026-09-21', 'equipo': 'CAPTACION - 4076', 'actividad': 'SOLDAR LAS BASES Y CAMBIAR PARTES PODRIDAS', 'criticidad': 'MEDIA', 'rime': '7', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 317}, {'fecha': '2026-09-21', 'equipo': 'DESAENADOR - 4080', 'actividad': 'HABILITAR PARTE ELECTRICA DEL MOTOR QUE ESTA DESCONECTAADO', 'criticidad': 'ALTA', 'rime': '8', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 318}, {'fecha': '2026-09-21', 'equipo': 'PELADORA DE PATAS 3, FRIGOTES', 'actividad': 'MTTO AL TABLERO ELECTRICO', 'criticidad': 'ALTA', 'rime': '9', 'area': 'BENEFICIO', 'clasificacion': 'PREVENTIVO', 'especialidad': 'ELECTRICO', 'responsable': 'FERNEY NIÑO', 'supervisor': 'JOHN SOLANO', 'fecha_ejec': '2026-09-23', 'observaciones': '', 'origen': 'PROGRAMACION', 'id': 319}, {'fecha': '2026-12-22', 'equipo': '4221 OFICINA DE BASCULA Y DESEMBARCO', 'actividad': 'REVISAR GOTERAS DE LA OFICINA DE BASCULA Y DESEMBARCO, REVISAR EL TECHO Y LA PERMEABILIZACION DE LAS OFICINAS', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 320}, {'fecha': '2026-12-22', 'equipo': '4234 BASCULA DE CORRALES', 'actividad': 'REVISION DEL AIRE ACONDICIONADO Y PARTE ELECTRICAQ DEL AIRE EN BASCULA DE CORRALES', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'EXTERNO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 321}, {'fecha': '2026-12-22', 'equipo': '4258 MUELLES DE SUBPRODUCTOS', 'actividad': 'Revisión de la lampara atrapa insectos del muelle de subproductos. no funciona, si se requieren tubos se pueden solicitar en calidad para cambiarlos (Andrea Rubiano)', 'criticidad': '', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 322}, {'fecha': '2026-12-22', 'equipo': '4265 AREA DE VISCERAS', 'actividad': 'Por favor revisar las cortinas instaladas en las áreas de vísceras (cavas y proceso) y la de paso a subproductos, están deterioradas y requieren el cambio por nuevas para la atención de próximas auditorias.\n\nREVISAR: Frecuencia de cambio para establecer en cronograma de mtto', 'criticidad': '', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 323}, {'fecha': '2026-12-22', 'equipo': '4266 LABORATORIO', 'actividad': 'revisar las cajas (toma corriente) de conexión de luz del laboratorio, están sueltas, deterioradas o no funcionan de manera correcta.', 'criticidad': '', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 324}, {'fecha': '2026-12-22', 'equipo': '4289 CARRO TINA', 'actividad': 'Cambiar llantas a carro identificado', 'criticidad': '', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 325}, {'fecha': '2026-12-22', 'equipo': '4291 MUELLE 7 DESPACHO', 'actividad': 'Arreglar acometida en el muelle de despacho 7 de beneficio', 'criticidad': '', 'rime': '', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 326}, {'fecha': '2026-12-22', 'equipo': '4292 MUELLE 7 DESPACHO', 'actividad': 'Tapar acometida en el muelle de despacho 7 de beneficio', 'criticidad': '', 'rime': '', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 327}, {'fecha': '2026-12-22', 'equipo': '4297 CARROS DE TRANSPORTE DE PATAS', 'actividad': 'Revisar estas llantas de carros para patas, se identifica dificultad al movilizar', 'criticidad': '', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 328}, {'fecha': '2026-12-22', 'equipo': '4305 CUARTO DE INSUMOS LYD', 'actividad': 'Retirar la rejilla anterior que esta deteriorada e instalar una nueva rejilla antiplagas en el cuarto de insumos de LyD de beneficio, la que tiene por el transito de personal y peso de los implementos de aseo se esta partiendo.', 'criticidad': '', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 329}, {'fecha': '2026-12-22', 'equipo': '4309 PORTERIA 5-1', 'actividad': 'Arreglar peldaños de la escalera de inspeccion estan muy inclinados hacia adelante', 'criticidad': '', 'rime': '', 'area': 'ADMINISTRATIVO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 330}, {'fecha': '2026-12-22', 'equipo': '4321 AREA DE SUBPRODUCTOS', 'actividad': 'Instalar mesa según requerimientos entregados', 'criticidad': '', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 331}, {'fecha': '2026-12-22', 'equipo': '4323 RAYADO Y CORTE DE MANOS HASTA IZADO', 'actividad': 'se solicita preventivamente ampliar el techo que se encuentra en el área de rayado y corte de manos y dejarlo hasta donde conecta el sistema doble riel de iZADO verificar que no afecte el flujo del grillete.', 'criticidad': '', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 332}, {'fecha': '2026-12-22', 'equipo': '4324 PLATAFORMA DESOLLADORA', 'actividad': 'Se requiere recubrir esta tuberia que conecta con el deseterizados, tenemos riesgo de quemaduras en ese punto, recubrir con material.', 'criticidad': '', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'EXTERNO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 333}, {'fecha': '2026-12-22', 'equipo': '4328 CABLE DESCADERADORA', 'actividad': 'Mantenimiento también me colabora levantando o asegurando este cable en el mismo lugar DESPOSTE', 'criticidad': '', 'rime': '', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 334}, {'fecha': '2026-12-22', 'equipo': '4330 BANDA DESPOSTE', 'actividad': 'podrían por favor cubrir estas conexiones de cables, se encuentran expuestas DESPOSTE', 'criticidad': '', 'rime': '', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 335}, {'fecha': '2026-12-22', 'equipo': '4338 PORTON DEL CORRAL DE APRETAMIENTO', 'actividad': 'Por favor agradezco el arreglo del pin o tranca del portón del corral de apretamiento y colocar 3 bases de frenado en el reloj en los puntos ilustrados en el grupo de solicitudes mto, tambien la puerta por favor nivelarla y soldar las láminas', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 336}, {'fecha': '2026-12-22', 'equipo': '4345 tanque # 4 - PTAP', 'actividad': 'Se despego la fibra del tanque de llenado # 3', 'criticidad': '', 'rime': '', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'EXTERNO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 337}, {'fecha': '2026-12-22', 'equipo': '4349 RODILUVIO DE LA PORTERIA DE CORRALES', 'actividad': 'Instalar manguera para el lavado del rodiluvio y zonas aledañas', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 338}, {'fecha': '2026-12-22', 'equipo': '4350 PORTERIA DE CORRALES', 'actividad': 'Realizar sanga desde el borde del anden hasta el otro extremo para evitar que el agua, tierra y residuos cuando llueve , se ingresen a rodiluvio de la porteria de camiones', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 339}, {'fecha': '2026-12-22', 'equipo': '4351 CASETA DE PORTERIA DE CORRALES', 'actividad': 'Esta muy deteriorada las ventanas y malla de la porteria de corrales, se requiero muy urgente ya que la presencia de hectoparasitos esta invadiendo la porteria', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 340}, {'fecha': '2026-12-22', 'equipo': '4362 BEBEDERO R4 DE PESAJE EN CORRALES', 'actividad': 'ARREGLAR FUGA DE AGUA DEL BEBEDERO R4 DE PESAJE', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 341}, {'fecha': '2026-12-22', 'equipo': '4361 MUELLE 1 SUBPRODUCTOS', 'actividad': 'Realizar instalación de mesa desplegable en muelle 1 de subproductos, medidas de 50x80 cm', 'criticidad': '', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 342}, {'fecha': '2026-12-22', 'equipo': '4364 RECEPCIÓN CABEZAS', 'actividad': 'Su colaboración con el fin de fabricar 5 ganchos de recepción de cabezas.', 'criticidad': '', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 343}, {'fecha': '2026-12-22', 'equipo': '4366 CORRAL DE APRETAMIENTO', 'actividad': 'ARREGLAR REFLECTOR EN LA MANGA DEL CORRAL DE APRETAMIENTO', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 344}, {'fecha': '2026-12-22', 'equipo': '4378 VESTIER DE HOMBRES', 'actividad': 'Por favor fabricar un soporte para colocar lockers en el vestier de hombres. Revisar según el espacio el tamaño del mismo, si se puede para 12 lockers (linea verde)o 16 lockers (linea roja). Ubicación de instalación en la foto adjunta.', 'criticidad': '', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 345}, {'fecha': '2026-12-22', 'equipo': '4382 a un lado del pasillo de recepción #6 de corrales', 'actividad': 'Arreglar una lamina salida a un lado del pasillo de recepción #6 de corrales, riesgo de accidentes', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 346}, {'fecha': '2026-12-22', 'equipo': '4385 BASCULA CORRALES', 'actividad': 'Revisar goteras ya que se estan mojando los computadores y documentos cada vez que llueve, considero colocar cielo razo drewall para evitar el paso de agua y tambien salida del aire acondicionado, predisponiendo al daño del AC', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 347}, {'fecha': '2026-12-22', 'equipo': '4386 OFICINA DE DESEMBARCO CORRALES', 'actividad': 'Revisar goteras ya que se estan mojando el computador y documentos cada vez que llueve', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 348}, {'fecha': '2026-12-22', 'equipo': '4387 CAJAS DE AGUA RESIDUAL EN CORRALES', 'actividad': 'Ajustar rejillas de filtración de agua para evitar que se pasen particulas grandes a las cajas, actualmente tiene unas pero agradezco por favor ajustarlas, corral de apretamiento, corral de beneficio y conductos entre naves', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 349}, {'fecha': '2026-12-22', 'equipo': '4389 MUELLES DE DESPACHO 1 - 7', 'actividad': 'Por favor su apoyo revisando y ajustado todos los soportes de los muelles de canales del 1 al 7', 'criticidad': '', 'rime': '', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 350}, {'fecha': '2026-12-22', 'equipo': '4398 CUARTO CANASTILLAS LIMPIAS', 'actividad': 'Buenas tardes, solicito apoyo con reparación de la puerta de cuarto de canastillas limpias por entrada de sala desposte. Ya que, se encuentra salida del riel y soporte inferior partido', 'criticidad': '', 'rime': '', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 351}, {'fecha': '2026-12-22', 'equipo': '4403 PRIORITARIO-Cortinas', 'actividad': 'Por favor instalar cortinas plásticas en el proceso de PC Comestibles\n-Ingreso a la salida de emergencia de vísceras (salida sangre)\n-Ingreso al proceso de VB\n-Salida de productos de VB (puerta de amarrado)\n-Ingreso al área de subproductos (pasillo)', 'criticidad': '', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 352}, {'fecha': '2026-12-22', 'equipo': '4404 Cambio angeos', 'actividad': 'Revisión de estructura (soporte) y angeos de:\n-Ventanas oficina operaciones, incluida ventana de logística\n-Puertas de ingreso vestier: administración, hombres, mujeres.\n-Ventanas del salón múltiple beneficio\n-Puerta externa de primeros auxilios beneficio.', 'criticidad': '', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 353}, {'fecha': '2026-12-22', 'equipo': '4411 REVISION DE PRESION DE LA BAÑADERA', 'actividad': 'Adecuar la salida de la tubería de la bomba directamente al corral de apretamiento, anular el resto de recorrido que realizan las mangueras, se explico en el grupo de mto', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 354}, {'fecha': '2026-12-22', 'equipo': '4417 MUELLE 7', 'actividad': 'Revisar perfil de la puerta de muelle 7 de canales, la lamina esta suelta. Revisar todos los lados, superior, inferior, laterales. Que no queden laminas sueltas para evitar accidentes.', 'criticidad': '', 'rime': '', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 355}, {'fecha': '2026-12-22', 'equipo': '4420 MUELLE 6', 'actividad': 'Revisión de perfiles (superior, laterales) del muelle 6, retirar oxido y asegurar las laminas que están sueltas.', 'criticidad': '', 'rime': '', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 356}, {'fecha': '2026-12-22', 'equipo': '4421 Muelle 7', 'actividad': 'Revisión de soporte del acople externo del muelle 7, la estructura presenta oxido, se debe pintar. Adicional revisar la lona del muelle 7, se desprende constantemente para asegurarla.', 'criticidad': '', 'rime': '', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 357}, {'fecha': '2026-12-22', 'equipo': '4423 MALLA PTAR', 'actividad': 'Realizar corte de la tubería y adecuar tubería de agua\nRealizar o reacomodar tubería con cableado electrico \nTodo esto, debido a que se va a realizar una puerta de acceso a la planta', 'criticidad': '', 'rime': '', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 358}, {'fecha': '2026-12-22', 'equipo': '4425 FRENOS RIELES DESPACHOS CAVAS', 'actividad': 'mantenimiento y ajuste de los frenos de los rieles de los muelles de desposte 1-2-3 y 5 ya que estos no estan cumpliendo con su debida funcion y requieren un ajuste de manera urgente', 'criticidad': '', 'rime': '', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 359}, {'fecha': '2026-12-22', 'equipo': '4428 CAVA 2', 'actividad': 'Mantenimiento esta puerta en cava número 2 no tiene manija de cerrado', 'criticidad': '', 'rime': '', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 360}, {'fecha': '2026-12-22', 'equipo': '4429 PUERTA CAVA DE OREO', 'actividad': 'se solicita arreglo para puerta de cierre de cava de oreo, se esta atascando en momentos y la apertura esta dificil', 'criticidad': '', 'rime': '', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 361}, {'fecha': '2026-12-22', 'equipo': '4433 SOPORTES PARA PESAS DE BASCULA', 'actividad': 'Fabricar con los tubos que estan en desembarco, dos estructuras que permitan facilitar el alzado de pesas para la calibracion de las basculas , tambien mejora que no queden sobre el suelo. se necesita urgente este tema', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 362}, {'fecha': '2026-12-22', 'equipo': '4438 Panel externo pasillo cavas', 'actividad': 'Revisar (parte externa) el panel que queda externamente del pasillo de cavas, frente a la ventana de logística, la humedad lo esta deteriorando y presenta oxido y hongos', 'criticidad': '', 'rime': '', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 363}, {'fecha': '2026-12-22', 'equipo': '4439 Cava no comestibles', 'actividad': 'Se presenta salida constante de lixiviados de la cava de no comestibles por favor revisar que intervención se requiere para garantizar que no lleguen a la parte externa', 'criticidad': '', 'rime': '', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 364}, {'fecha': '2026-12-22', 'equipo': '4440 LAVAMANOS MUELLE 2 Y 3', 'actividad': 'Por favor revisar fugas de agua, lavamanos abiertos y sueltos del panel', 'criticidad': '', 'rime': '', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 365}, {'fecha': '2026-12-22', 'equipo': '4441 AJUSTE DE FRENOS EN MUELLE 5 Y 6', 'actividad': 'Por favor su apoyo ajustando el doble riel de descenso de las piernas en el muelle 5 y 6, al bajar golpea los portones nuevos y puede generar daño en la estructura de los mismos.', 'criticidad': '', 'rime': '', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 366}, {'fecha': '2026-12-22', 'equipo': '4442 Antiretornos salón de oreo', 'actividad': 'Por favor su apoyo con los antiretornos de los rieles en el salón de oreo, se ingresó con el tecnico para verificar cuales son los rieles', 'criticidad': '', 'rime': '', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 367}, {'fecha': '2026-12-22', 'equipo': '4443 Puerta de ingreso a oreo', 'actividad': 'Revisar puerta y rieles, video en el grupo de solicitudes', 'criticidad': '', 'rime': '', 'area': 'LOGISTICA', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 368}, {'fecha': '2026-12-22', 'equipo': '4451 BANDAS DESPOSTE', 'actividad': 'Buenas tardes, por favor agradezco su colaboración cubriendo cableado expuesto en banda del sebo', 'criticidad': '', 'rime': '', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 369}, {'fecha': '2026-12-22', 'equipo': '4452 TAPAR CON POLISOMBRA CORRAL B-0 (PARTE LATERAL)', 'actividad': 'Tapar luz con polisombra la parte lateral del corral, para evitar que los animales se devuelvan cuando van en marcha hacia el corral de apretamiento. se envio por el grupo de mto la solicitud', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 370}, {'fecha': '2026-12-22', 'equipo': '4455 REVISAR LA ILUMINARIA DE CORRALES', 'actividad': 'Revisar la iluminaria de todos los corrales, muy poca iluminacion para operar de noche. por favor se requiere revisar y fortalecer la iluminacion en todos los corrales', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 371}, {'fecha': '2026-12-22', 'equipo': '4456 INSTALACIÓN LAMINAS ZONA DE CORRALES', 'actividad': 'Me colaboran instalando lámina en el área de videos de corrales en estas 2 zonas, puntos de golpes por patadas o cachos de animales, riesgos de atrapamiento y golpes', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 372}, {'fecha': '2026-12-22', 'equipo': '4457 COLOCAR TUBOS EN ZONA CORRALES BASCULA 2', 'actividad': 'Colocar tubos en estas dos zonas para evitar el ingreso de cachos de los animales y que el personal se expongas riesgos de atrapamiento en báscula 2', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 373}, {'fecha': '2026-12-22', 'equipo': '4460 SOLDAR EL SOPORTE O BURRO DE PORTERIA CORRALES', 'actividad': 'Soldar el burro de porteria corrales', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 374}, {'fecha': '2026-12-22', 'equipo': '4461 REVISAR GOTERAS EN EL TECHO DE BASCULA', 'actividad': 'Revisar el flotador del tanque de la oficina de bascula corrales y revisar el desague del Aire acondicionado de la bascula', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 375}, {'fecha': '2026-12-22', 'equipo': '4469 CAMBIO DE LUGAR REFLECTOR CORRAL APRETAMIENTO', 'actividad': 'Cambiar de lugar el reflector de que esta en el corral de apretamiento, por debajo de la polisombra', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 376}, {'fecha': '2026-12-22', 'equipo': '4471 ARREGLO DE TUBO TUNEL LAVABOTAS CORRALES', 'actividad': 'Arreglar por favor el tubo del lavabotas que esta en el ingreso del tunel en la manga de desembarco', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 377}, {'fecha': '2026-12-22', 'equipo': '4473 Luz sanitario mujeres desposte', 'actividad': 'Se realizaron trabajos de electricidad en el baño de mujeres en desposte y no organizaron los cables, se dejaron expuestos y pegados al techo con cinta negra. Revisar y pulir el trabajo.', 'criticidad': '', 'rime': '', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 378}, {'fecha': '2026-12-22', 'equipo': '4483 Instalar bomba de lodos nueva (screw press)', 'actividad': 'Bomba de lodos nueva, instalar', 'criticidad': '', 'rime': '', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 379}, {'fecha': '2026-12-22', 'equipo': '4485 Mantenimiento Bomba backup de filtración # 1 - PTAP', 'actividad': 'Realizar mtto preventivo, una vez instale la bomba nueva del DAF', 'criticidad': '', 'rime': '', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 380}, {'fecha': '2026-12-22', 'equipo': '4486 Bomba filtración #2', 'actividad': 'Realizar mtto preventivo', 'criticidad': '', 'rime': '', 'area': 'AMBIENTAL', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 381}, {'fecha': '2026-12-22', 'equipo': '4493 ARREGLAR PIN DIVISORIO DE LA PUERTA EN DESEMBARCO', 'actividad': 'ARREGLAR PIN DIVISORIO DE LA PUERTA EN DESEMBARCO, SE PASA Y SE PREDISPONE A QUE LOS ANIMALES DE REVUELVAN DE LOTES', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 382}, {'fecha': '2026-12-22', 'equipo': '4508 SOLDAR PIN DE LA PUERTA DIVISORIA DE APATRTADO DE ANIMALES EN EL CORRAL O DE RECEPCION', 'actividad': 'SOLDAR PIN DE LA PUERTA DIVISORIA DE APATRTADO DE ANIMALES EN EL CORRAL O DE RECEPCION', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 383}, {'fecha': '2026-12-22', 'equipo': '4512 REJILLA DE DESAGÜE OFICINA DE IMPRESIÓN DE BRAZALETES pccom', 'actividad': 'En la oficina de subproductos se encuentra el desagüe sin tapa y precisamente en ese lugar se coloca una silla plástica, esta generando riesgo de caída de la colaboradora que se posiciona en ese lugar, en su momento de coloco la de zona de afilado para dar solución temporal. remplazar lo mas pronto posible', 'criticidad': '', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 384}, {'fecha': '2026-12-22', 'equipo': '4521 REVISAR PARADA DE EMERGENCIA EMPUJADOR', 'actividad': 'Por favor revisar la parada de emergencias del empujador del boxx está haciendo corto', 'criticidad': '', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 385}, {'fecha': '2026-12-22', 'equipo': '4522 Puerta ingreso administración', 'actividad': 'Revisar el gato de la puerta de ingreso al área administrativa, devuelve muy rápido y se golpea.', 'criticidad': '', 'rime': '', 'area': 'ADMINISTRATIVO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 386}, {'fecha': '2026-12-22', 'equipo': '4523 Angeo puerta administración', 'actividad': 'Cambiar la parte inferior del angeo de la puerta de ingreso administrativa de beneficio, se encuentra cortada o deteriorada', 'criticidad': '', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 387}, {'fecha': '2026-12-22', 'equipo': '4525 BEBEDEROS DE CORRALES', 'actividad': 'Arreglar 55 bebederos las llaves, los desagues, y el empañetamiento de la superficie interna, evaluar la extension de la apertura de agua desde las plataformas.', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'EXTERNO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 388}, {'fecha': '2026-12-22', 'equipo': '4526 INSTALAR CAJAS METALICAS PROTECTORAS BEBEDEROS', 'actividad': 'Instalar cajas metalicas para proteccion de los flotadores de los bebederos de corrales', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'EXTERNO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 389}, {'fecha': '2026-12-22', 'equipo': '4527 ARREGLAR BARANDAS DE LA MANGA DE MARCACION', 'actividad': 'Arreglar barandas, pines y visagras de las puertas de la manga de la zona de marcacion.', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 390}, {'fecha': '2026-12-22', 'equipo': '4528 REUBICAR REFLECTOR DEL CORRAL DE RETENIDOS', 'actividad': 'Reubicar reflector del corral de retenidos colocarlo por debajo de la polisombra como se indico en el grupo de solicitudes de mto', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 391}, {'fecha': '2026-12-22', 'equipo': '4530 ORIENTACION DE PUERTAS', 'actividad': 'Cambiar la orientacion de las puertas de los corrales de retenidos y de desembarco, estan actualmente de forma vertical, cambiarlas de forma lateral con pin para ajustar.', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 392}, {'fecha': '2026-12-22', 'equipo': '4531 AMBULANCIAS', 'actividad': 'Arreglar las laminas podridas de la ambulancia de descarge de corrales, cambiarle llantas y revisar su sistema giratorio', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 393}, {'fecha': '2026-12-22', 'equipo': '4532 REALIZAR BASE PARA LA BOMBA DE LA BAÑADERA', 'actividad': 'Realizar base y recorte de tubería para darle mayor presion a las mangueras. La base es para aislar la bomba del piso y evitar la humedad con el equipo.', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 394}, {'fecha': '2026-12-22', 'equipo': '4533 CUNETA EN PORTERIA DE CORRALES', 'actividad': 'Elaborar cuneta en la entrada de porteria para evitar que la tierra se valla directamente al rodiluvio. esta cuneta servirá para hacerle disminuir velocidad a los carros y darle dirección a los residuos que llegan del barranco cuando llueve.', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'EXTERNO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 395}, {'fecha': '2026-12-22', 'equipo': '4534 FILTRACION DE AGUA RODILUVIO DE CORRALES', 'actividad': 'Revisar filtracion de agua en el rodiluvio de la porteria de corrales', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'EXTERNO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 396}, {'fecha': '2026-12-22', 'equipo': '4535 REVISAR FUGAS DE AGUA DE LOS BAÑOS DE BASCULA Y DESEMBAERCO', 'actividad': 'Revisar los arboles de los baños por que poseen fugas', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 397}, {'fecha': '2026-12-22', 'equipo': '4536 ARREGLAR LOS BURROS O SOPORTES DE TOPE EN DESEMBARCO', 'actividad': 'Cambiar e instalar los topes donde el camión pega para descargar los animales', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 398}, {'fecha': '2026-12-22', 'equipo': '4537 CAMBIAR TUBERIA PODRIDA DE LAS PUERTAS DE DESEMBARCO', 'actividad': 'CAMBIAR TUBERIA PODRIDA DE LAS PUERTAS DE DESEMBARCO', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'METALMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 399}, {'fecha': '2026-12-22', 'equipo': '4538 ADICIONAR 25 METROS DE CABLE AL TABANO DE ZONA DE MARCACION EN CORRALES', 'actividad': 'Adicionar 20 metros de cable al tabano de la zona de marcacion en corrales', 'criticidad': '', 'rime': '', 'area': 'CORRALES', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 400}, {'fecha': '2026-12-22', 'equipo': '4540 ARREGLO DE TOMACORRIENTE/ LUMINARIA OFICINA SST', 'actividad': 'Se solicita el arreglo de la tomacorriente de la oficina sst en desposte, ya que si no se encuentra conectada la luminaria empieza parpadear, se solicita revision y pronta solución a eso.', 'criticidad': '', 'rime': '', 'area': 'ADMINISTRATIVO', 'clasificacion': 'GLPI', 'especialidad': 'ELECTRICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 401}, {'fecha': '2026-12-22', 'equipo': '4541 Tuberia de desague de agua sangre partida', 'actividad': 'Se requiere arreglar la tubería por, ya que genera vertimiento al suelo.', 'criticidad': '', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 402}, {'fecha': '2026-12-22', 'equipo': '4542 ARREGLAR MARCO DE PUERTA AREA CAJAS', 'actividad': 'Mantenimiento ajustar la puerta en área de cajas de desposte, ya se había enviado anteriormente esa solicitud', 'criticidad': '', 'rime': '', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 403}, {'fecha': '2026-12-22', 'equipo': '4543 PROTECION TOMACORRIENTE DESPOSTE', 'actividad': 'Colaborar con esa protección a ese tomacorriente cerca al lavamanos antes del cuarto técnico en Desposte', 'criticidad': '', 'rime': '', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 404}, {'fecha': '2026-12-22', 'equipo': '4544 RETIRO DE LAMINA EN PUERTA DE CUARTO DE CONGELACION', 'actividad': 'Mantenimiento colaborar con esa lámina en el cuarto de congelación 1 en desposte', 'criticidad': '', 'rime': '', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 405}, {'fecha': '2026-12-22', 'equipo': '4545 ARREGLO DE PUERTA ZONA AFILADO DESPOSTE', 'actividad': 'Mantenimiento me colabora con Ajustar marco de puerta de zona de afilado desposte', 'criticidad': '', 'rime': '', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 406}, {'fecha': '2026-12-22', 'equipo': '4546 ARREGLO TOMACORRIENTE DESPOSTE', 'actividad': 'Colaborar con ese toma corriente en la zona de lavado de herramientas antes de laboratorio en desposte', 'criticidad': '', 'rime': '', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 407}, {'fecha': '2026-12-22', 'equipo': '4547 ASEGURAR INTERRUPTOR DE BANDA', 'actividad': 'Mantenimiento asegurar este interruptor banda de productos empacados listo para sellar en desposte', 'criticidad': '', 'rime': '', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 408}, {'fecha': '2026-12-22', 'equipo': '4548 reubicar cable electrico', 'actividad': 'Mantenimiento ese cable al final de la cryovac, reubicarlo o levantarlo porque está sobre superficie húmeda.', 'criticidad': '', 'rime': '', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 409}, {'fecha': '2026-12-22', 'equipo': '4549 REPARACION DE MARCO DE PUERTA', 'actividad': 'Mantenimiento esa lámina superior del marco de la puerta se encuentra desoldada, asegurar. ZONA ETIQUETADO DESPOSTE', 'criticidad': '', 'rime': '', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 410}, {'fecha': '2026-12-22', 'equipo': '4550 REEMPLAZO DE BOTON PARADA DE EMERGENCIA', 'actividad': 'Mantenimiento botón de parada de emergencia en Mal estado hacer remplazo. Frente a sierra sinfín Desposte', 'criticidad': '', 'rime': '', 'area': 'DESPOSTE', 'clasificacion': 'GLPI', 'especialidad': 'ELECTROMECANICO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 411}, {'fecha': '2026-12-22', 'equipo': '4551 Silicona de paneles', 'actividad': 'Revisar y reforzar la aplicación de silicona en las uniones de perfil y paneles de las siguientes áreas:\n1. Zona intermedia (Desolladora hasta sierra canal)\n2. Zona sucia (Sangría hasta primera)\n3. Pasillo línea (Ingreso filtro sanitario hasta última puerta)\n4. Pasillo PC Comestibles (ingreso filtro sanitario hasta retenidos)', 'criticidad': '', 'rime': '', 'area': 'BENEFICIO', 'clasificacion': 'GLPI', 'especialidad': 'LOCATIVO', 'responsable': '', 'supervisor': '', 'fecha_ejec': '', 'observaciones': '', 'origen': 'GLPI', 'id': 412}]

def init_actividades():
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("""CREATE TABLE IF NOT EXISTS actividades (
            id BIGINT PRIMARY KEY, fecha TEXT, equipo TEXT, actividad TEXT, criticidad TEXT, rime TEXT,
            area TEXT, clasificacion TEXT, especialidad TEXT, responsable TEXT, supervisor TEXT,
            fecha_ejec TEXT, observaciones TEXT, origen TEXT)""")
        cur.execute("CREATE TABLE IF NOT EXISTS migraciones (nombre TEXT PRIMARY KEY)")
        cur.execute("SELECT 1 FROM migraciones WHERE nombre=%s", ("actividades_excel_2026_12_22",))
        if not cur.fetchone():
            cur.execute("SELECT COUNT(*) as c FROM actividades")
            if cur.fetchone()["c"] == 0:
                for a in ACTIVIDADES_SEED:
                    cur.execute("INSERT INTO actividades (id,fecha,equipo,actividad,criticidad,rime,area,clasificacion,especialidad,responsable,supervisor,fecha_ejec,observaciones,origen) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (a["id"],a["fecha"],a["equipo"],a["actividad"],a["criticidad"],a["rime"],a["area"],a["clasificacion"],a["especialidad"],a["responsable"],a["supervisor"],a["fecha_ejec"],a["observaciones"],a["origen"]))
            cur.execute("INSERT INTO migraciones (nombre) VALUES (%s)", ("actividades_excel_2026_12_22",))
        conn.commit()
        cur.close(); conn.close()
    except Exception as ex:
        print("init_actividades error:", ex)

TECNICOS_ACT_SEED = ["ERIK FLOREZ", "SERGIO TORRA", "EDGAR FLORES", "JOHN SOLANO", "ALBERTO GIRALDO", "MIGUEL GUTIERREZ", "CARLOS FLOREZ", "ANGEL VEGA", "JAIRO LOPEZ", "CAMILO NIEVES", "YEISON", "BRAYAN", "JHONNYS MENA", "LEONEL", "JOHAN PEREZ", "EDINSON", "FERNEY NIÑO"]

def seed_tecnicos_actividades():
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS tecnicos (id SERIAL PRIMARY KEY, nombre TEXT NOT NULL, cargo TEXT NOT NULL)")
        cur.execute("ALTER TABLE tecnicos ADD COLUMN IF NOT EXISTS activo BOOLEAN DEFAULT TRUE")
        cur.execute("CREATE TABLE IF NOT EXISTS migraciones (nombre TEXT PRIMARY KEY)")
        cur.execute("SELECT 1 FROM migraciones WHERE nombre=%s", ("tecnicos_actividades_2026_12_23",))
        if not cur.fetchone():
            cur.execute("SELECT nombre FROM tecnicos")
            ya = set(str(r["nombre"]).strip().upper() for r in cur.fetchall())
            for n in TECNICOS_ACT_SEED:
                if n.upper() not in ya:
                    cur.execute("INSERT INTO tecnicos (nombre, cargo, activo) VALUES (%s, %s, TRUE)", (n, ""))
            cur.execute("INSERT INTO migraciones (nombre) VALUES (%s)", ("tecnicos_actividades_2026_12_23",))
        conn.commit(); cur.close(); conn.close()
    except Exception as ex:
        print("seed_tecnicos_actividades error:", ex)


# ── USUARIOS, ACCESOS Y PERMISOS POR CARGO ───────────────
SECRET = (os.environ.get("SECRET_KEY") or hashlib.sha256((os.environ.get("DATABASE_URL", "") + "mtto-auth").encode()).hexdigest()).encode()
ADMIN_PASS = os.environ.get("ADMIN_PASS", "cielo1112")
DEMO_PASS = "demo1234"
DEMO_ACTIVO = os.environ.get("DEMO_ACTIVO", "0") == "1"
SECCIONES = ["dashboard", "alertas", "equipos", "calendario", "registro", "glpi", "actividades", "graficas", "reportes", "informe"]
RANGO = {"ver": 1, "editar": 2, "total": 3}
_intentos = {}

def hash_pw(pw, salt=None):
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 150000).hex()
    return salt + "$" + h

def check_pw(pw, almacenado):
    try:
        salt, h = almacenado.split("$")
        return hmac.compare_digest(hash_pw(pw, salt).split("$")[1], h)
    except Exception:
        return False

def make_token(payload):
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode()
    return body + "." + hmac.new(SECRET, body.encode(), hashlib.sha256).hexdigest()

def read_token(t):
    try:
        body, sig = t.split(".")
        if not hmac.compare_digest(sig, hmac.new(SECRET, body.encode(), hashlib.sha256).hexdigest()):
            return None
        p = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        return p if p.get("e", 0) > time.time() else None
    except Exception:
        return None

def info_usuario(p):
    """Devuelve los datos vigentes del usuario del token, o None si ya no tiene acceso."""
    rol = p.get("r")
    if rol == "admin":
        return {"usuario": "Admin", "rol": "admin", "permisos": {s: "editar" for s in SECCIONES}, "tecnico": None}
    if rol == "demo":
        if not DEMO_ACTIVO: return None
        return {"usuario": "Demo", "rol": "demo", "permisos": {s: "ver" for s in SECCIONES if s != "registro"}, "tecnico": None}
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("""SELECT u.id, u.usuario, u.estado, u.tecnico_id, t.nombre AS tn, t.cargo AS tc, t.activo AS ta
                       FROM usuarios u LEFT JOIN tecnicos t ON t.id = u.tecnico_id WHERE u.id=%s""", (p.get("id"),))
        u = cur.fetchone()
        if not u or u["estado"] != "activo" or not u["tecnico_id"] or u["ta"] is False:
            cur.close(); conn.close(); return None
        perms = {}
        cargo = str(u["tc"] or "").strip().upper()
        if cargo:
            cur.execute("SELECT seccion, nivel FROM permisos_cargo WHERE cargo=%s", (cargo,))
            perms = {r["seccion"]: r["nivel"] for r in cur.fetchall() if r["seccion"] in SECCIONES and r["nivel"] in RANGO}
        cur.close(); conn.close()
        return {"usuario": u["usuario"], "rol": "user", "permisos": perms, "tecnico": {"id": u["tecnico_id"], "nombre": u["tn"], "cargo": u["tc"]}}
    except Exception:
        return None

def tiene(info, secs, nivel):
    return any(RANGO.get(info["permisos"].get(s, ""), 0) >= RANGO[nivel] for s in secs)

def puede_bajar(info):
    """Descargas: admin, demo, o usuario con editar en secciones distintas de Registro/Actividades/GLPI, o con total."""
    if info["rol"] == "admin": return True
    if info["rol"] == "demo": return False
    return any((RANGO.get(n, 0) >= RANGO["editar"] and s not in ("registro", "actividades", "glpi")) or n == "total"
               for s, n in info["permisos"].items())

def regla(m, p, info):
    if info["rol"] == "admin": return True
    if p.startswith("/api/usuarios") or p.startswith("/api/permisos") or p.startswith("/api/debug"): return False
    if p == "/api/me": return True
    if p.endswith("/archivo") and p.startswith("/api/hojas-vida") and not puede_bajar(info): return False
    if p.startswith("/api/hojas-vida"):
        if m == "GET": return tiene(info, ["equipos"], "ver")
        return m == "POST" and p.endswith("/datos") and tiene(info, ["equipos"], "editar")
    if p.startswith("/api/repuestos") and m == "POST": return tiene(info, ["equipos"], "editar")
    if p == "/api/calendario-excel" and m == "POST": return bool(info["permisos"]) and puede_bajar(info)
    if m == "GET":
        if p.startswith("/api/actividades"): return tiene(info, ["actividades", "glpi", "informe"], "ver")
        return bool(info["permisos"])
    if p.startswith("/api/registros"): return tiene(info, ["registro"], "editar")
    if p == "/api/equipos" and m == "POST": return tiene(info, ["equipos", "registro"], "editar")
    if p.startswith("/api/equipos"): return tiene(info, ["equipos"], "editar")
    if p.startswith("/api/actividades"): return tiene(info, ["actividades", "glpi"], "editar")
    return False

PRESENCIA = {}

@app.get("/api/usuarios-en-linea")
def usuarios_en_linea():
    ahora = time.time()
    return sorted([{"usuario": k, "rol": v["rol"], "tecnico": v["tecnico"], "hace": int(ahora - v["ts"])}
                   for k, v in PRESENCIA.items() if ahora - v["ts"] <= 180], key=lambda x: x["hace"])

@app.middleware("http")
async def auth_mw(request: Request, call_next):
    path = request.url.path
    if not path.startswith("/api/") or path in ("/api/login", "/api/registro-usuario"):
        return await call_next(request)
    h = request.headers.get("authorization", "")
    p = read_token(h[7:]) if h.lower().startswith("bearer ") else None
    info = await run_in_threadpool(info_usuario, p) if p else None
    if not info:
        return JSONResponse({"detail": "Sesión no válida"}, status_code=401)
    if not regla(request.method, path, info):
        return JSONResponse({"detail": "Sin permiso para esta acción"}, status_code=403)
    request.state.info = info
    PRESENCIA[info["usuario"]] = {"rol": info["rol"], "tecnico": (info.get("tecnico") or {}).get("nombre", ""), "ts": time.time()}
    return await call_next(request)

class LoginIn(BaseModel):
    usuario: str
    password: str

class RegistroUsuarioIn(BaseModel):
    usuario: str
    password: str

class UsuarioUpd(BaseModel):
    estado: str | None = None
    tecnico_id: int | None = None
    password: str | None = None

class PermisoIn(BaseModel):
    cargo: str
    seccion: str
    nivel: str

def respuesta_sesion(info, token):
    return {"token": token, "usuario": info["usuario"], "rol": info["rol"], "permisos": info["permisos"], "tecnico": info["tecnico"]}

@app.post("/api/login")
def login(d: LoginIn, request: Request):
    u = d.usuario.strip(); k = (u.lower(), request.client.host if request.client else "")
    ahora = time.time()
    fallos = [t for t in _intentos.get(k, []) if ahora - t < 600]
    if len(fallos) >= 8:
        raise HTTPException(429, "Demasiados intentos. Espera 10 minutos e intenta de nuevo.")
    exp = ahora + 30 * 86400
    p = None
    if u.lower() == "admin" and hmac.compare_digest(d.password, ADMIN_PASS):
        p = {"r": "admin", "e": exp}
    elif DEMO_ACTIVO and u.lower() == "demo" and hmac.compare_digest(d.password, DEMO_PASS):
        p = {"r": "demo", "e": exp}
    elif u.lower() not in ("admin", "demo"):
        try:
            conn = get_conn(); cur = conn.cursor()
            cur.execute("SELECT * FROM usuarios WHERE usuario=%s", (u.lower(),))
            row = cur.fetchone(); cur.close(); conn.close()
        except Exception:
            raise HTTPException(503, "No se pudo consultar la base de datos.")
        if row and check_pw(d.password, row["pass_hash"]):
            if row["estado"] == "pendiente":
                raise HTTPException(403, "Acceso creado, falta la activación por el administrador.")
            if row["estado"] != "activo":
                raise HTTPException(403, "Tu cuenta está desactivada. Habla con el administrador.")
            p = {"r": "user", "id": row["id"], "e": exp}
    if not p:
        fallos.append(ahora); _intentos[k] = fallos
        raise HTTPException(401, "Usuario o contraseña incorrectos.")
    _intentos.pop(k, None)
    info = info_usuario(p)
    if not info:
        raise HTTPException(403, "Tu cuenta no tiene un técnico vinculado o está dada de baja. Habla con el administrador.")
    if info["rol"] == "user" and not info["permisos"]:
        raise HTTPException(403, "Tu cargo aún no tiene secciones asignadas. Habla con el administrador.")
    return respuesta_sesion(info, make_token(p))

@app.get("/api/me")
def me(request: Request):
    i = request.state.info
    return {"usuario": i["usuario"], "rol": i["rol"], "permisos": i["permisos"], "tecnico": i["tecnico"]}

@app.post("/api/registro-usuario")
def registro_usuario(d: RegistroUsuarioIn):
    u = d.usuario.strip().lower()
    if not re.fullmatch(r"[a-z0-9._-]{3,30}", u):
        raise HTTPException(400, "El usuario debe tener de 3 a 30 caracteres: letras, números, punto, guion o guion bajo.")
    if u in ("admin", "demo"):
        raise HTTPException(400, "Ese usuario no está disponible.")
    if len(d.password) < 6 or len(d.password) > 100:
        raise HTTPException(400, "La contraseña debe tener al menos 6 caracteres.")
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("SELECT COUNT(*) AS c FROM usuarios WHERE estado='pendiente'")
        if cur.fetchone()["c"] >= 30:
            cur.close(); conn.close(); raise HTTPException(429, "Hay demasiadas solicitudes pendientes. Intenta más tarde.")
        cur.execute("SELECT 1 FROM usuarios WHERE usuario=%s", (u,))
        if cur.fetchone():
            cur.close(); conn.close(); raise HTTPException(409, "Ese usuario ya existe.")
        cur.execute("INSERT INTO usuarios (usuario, pass_hash, estado, creado) VALUES (%s,%s,'pendiente',%s)",
                    (u, hash_pw(d.password), time.strftime("%Y-%m-%d %H:%M")))
        conn.commit(); cur.close(); conn.close()
        return {"ok": True}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "No se pudo registrar. Intenta de nuevo.")

@app.get("/api/usuarios")
def listar_usuarios():
    conn = get_conn(); cur = conn.cursor()
    cur.execute("""SELECT u.id, u.usuario, u.estado, u.tecnico_id, u.creado, t.nombre AS tecnico, t.cargo AS cargo
                   FROM usuarios u LEFT JOIN tecnicos t ON t.id = u.tecnico_id ORDER BY (u.estado='pendiente') DESC, u.id""")
    rows = [dict(r) for r in cur.fetchall()]; cur.close(); conn.close()
    return rows

@app.post("/api/usuarios/{uid}/editar")
def editar_usuario(uid: int, d: UsuarioUpd):
    sets, vals = [], []
    if d.estado is not None:
        if d.estado not in ("pendiente", "activo", "inactivo"): raise HTTPException(400, "Estado no válido")
        sets.append("estado=%s"); vals.append(d.estado)
    if d.tecnico_id is not None:
        sets.append("tecnico_id=%s"); vals.append(d.tecnico_id if d.tecnico_id > 0 else None)
    if d.password is not None:
        if len(d.password) < 6: raise HTTPException(400, "La contraseña debe tener al menos 6 caracteres.")
        sets.append("pass_hash=%s"); vals.append(hash_pw(d.password))
    if not sets: return {"ok": True}
    conn = get_conn(); cur = conn.cursor()
    cur.execute("UPDATE usuarios SET " + ", ".join(sets) + " WHERE id=%s", vals + [uid])
    conn.commit(); cur.close(); conn.close()
    return {"ok": True}

@app.delete("/api/usuarios/{uid}")
def borrar_usuario(uid: int):
    conn = get_conn(); cur = conn.cursor()
    cur.execute("DELETE FROM usuarios WHERE id=%s", (uid,))
    conn.commit(); cur.close(); conn.close()
    return {"ok": True}

@app.get("/api/permisos")
def listar_permisos():
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT DISTINCT UPPER(TRIM(cargo)) AS c FROM tecnicos WHERE TRIM(COALESCE(cargo,'')) <> '' AND COALESCE(activo, TRUE)")
    cargos = set(r["c"] for r in cur.fetchall())
    cur.execute("SELECT cargo, seccion, nivel FROM permisos_cargo")
    perms = {}
    for r in cur.fetchall():
        perms.setdefault(r["cargo"], {})[r["seccion"]] = r["nivel"]; cargos.add(r["cargo"])
    cur.close(); conn.close()
    return {"secciones": SECCIONES, "cargos": sorted(cargos), "permisos": perms}

@app.post("/api/permisos")
def guardar_permiso(d: PermisoIn):
    cargo = d.cargo.strip().upper()
    if not cargo or d.seccion not in SECCIONES or d.nivel not in ("none", "ver", "editar", "total"):
        raise HTTPException(400, "Datos no válidos")
    if d.nivel == "total" and d.seccion not in ("actividades", "glpi"):
        raise HTTPException(400, "Datos no válidos")
    conn = get_conn(); cur = conn.cursor()
    if d.nivel == "none":
        cur.execute("DELETE FROM permisos_cargo WHERE cargo=%s AND seccion=%s", (cargo, d.seccion))
    else:
        cur.execute("""INSERT INTO permisos_cargo (cargo, seccion, nivel) VALUES (%s,%s,%s)
                       ON CONFLICT (cargo, seccion) DO UPDATE SET nivel=EXCLUDED.nivel""", (cargo, d.seccion, d.nivel))
    conn.commit(); cur.close(); conn.close()
    return {"ok": True}

# ── HOJA DE VIDA DE EQUIPOS (Excel) ──────────────────────
def init_hojas():
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("""CREATE TABLE IF NOT EXISTS hojas_vida (
            equipo_id BIGINT PRIMARY KEY, nombre TEXT, archivo BYTEA, datos JSONB, subido TEXT)""")
        cur.execute("ALTER TABLE hojas_vida ADD COLUMN IF NOT EXISTS foto TEXT")
        cur.execute("ALTER TABLE hojas_vida ADD COLUMN IF NOT EXISTS editado TEXT")
        conn.commit(); cur.close(); conn.close()
    except Exception as ex:
        print("init_hojas error:", ex)

def _txt(v):
    return "" if v is None else str(v).strip()

def extraer_foto(ws):
    """Imagen anclada en el recuadro de la foto (columna E en adelante, fila 14 en adelante)."""
    try:
        for im in getattr(ws, "_images", []):
            a = im.anchor._from
            if a.col >= 4 and a.row >= 13:
                data = im._data()
                mime = "image/png" if data[:4] == b"\x89PNG" else "image/jpeg"
                if len(data) > 3 * 1024 * 1024: return ""
                return "data:%s;base64,%s" % (mime, base64.b64encode(data).decode())
    except Exception:
        pass
    return ""

def leer_hoja_vida(raw: bytes):
    import io, openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True)
    fi = next((w for w in wb.worksheets if "FICHA" in w.title.upper()), None)
    pl = next((w for w in wb.worksheets if "PLAN" in w.title.upper()), None)
    if fi is None:
        raise ValueError("No encontré la hoja FICHA TECNICA en el Excel.")
    c = lambda ws, a: _txt(ws[a].value)
    juntar = lambda ws, col, r1, r2: [x for x in (_txt(ws[f"{col}{r}"].value) for r in range(r1, r2 + 1)) if x]
    datos = {
        "equipo": c(fi, "C5"), "serie": c(fi, "C6"), "modelo": c(fi, "C7"), "marca": c(fi, "C8"), "criticidad": c(fi, "C9"),
        "ubicacion": c(fi, "G5"), "codigo_mtto": c(fi, "G6"), "codigo_contable": c(fi, "G7"), "centro_costo": c(fi, "G9"),
        "generales": c(fi, "B12"), "tecnicas": juntar(fi, "B", 14, 19), "funcion": c(fi, "B21"),
        "seguridad": juntar(fi, "B", 23, 27), "mtto_frecuencia": juntar(fi, "B", 30, 36), "plan": [],
    }
    if pl is not None:
        for r in range(14, min(pl.max_row, 60) + 1):
            fila = [_txt(pl.cell(row=r, column=k).value) for k in range(2, 8)]
            if any(x.lower().startswith("realiz") for x in fila): break
            if any(fila): datos["plan"].append(fila)
    if not any([datos["equipo"], datos["serie"], datos["modelo"], datos["marca"], datos["funcion"], datos["plan"]]):
        raise ValueError("El Excel no tiene datos en las celdas de la plantilla de hoja de vida.")
    datos["_foto"] = extraer_foto(fi)
    return datos

@app.post("/api/hojas-vida/{equipo_id}")
async def subir_hoja_vida(equipo_id: int, request: Request):
    try:
        d = await request.json()
        raw = base64.b64decode(str(d.get("base64", "")).split(",")[-1])
    except Exception:
        raise HTTPException(400, "Archivo no válido")
    if len(raw) > 8 * 1024 * 1024: raise HTTPException(400, "El archivo supera 8 MB")
    if raw[:2] != b"PK": raise HTTPException(400, "Sube un archivo Excel .xlsx")
    try:
        datos = await run_in_threadpool(leer_hoja_vida, raw)
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    except Exception:
        raise HTTPException(400, "No se pudo leer el Excel. Revisa que sea .xlsx con el formato de la hoja de vida.")
    nombre = re.sub(r"[^A-Za-z0-9 ._-]", "_", str(d.get("nombre", "hoja_de_vida.xlsx")))[:120] or "hoja_de_vida.xlsx"
    foto = datos.pop("_foto", "") or None
    conn = get_conn(); cur = conn.cursor()
    cur.execute("""INSERT INTO hojas_vida (equipo_id, nombre, archivo, datos, subido, foto, editado) VALUES (%s,%s,%s,%s,%s,%s,NULL)
                   ON CONFLICT (equipo_id) DO UPDATE SET nombre=EXCLUDED.nombre, archivo=EXCLUDED.archivo, datos=EXCLUDED.datos, subido=EXCLUDED.subido,
                   foto=COALESCE(EXCLUDED.foto, hojas_vida.foto), editado=NULL""",
                (equipo_id, nombre, psycopg2.Binary(raw), json.dumps(datos), time.strftime("%Y-%m-%d %H:%M"), foto))
    conn.commit(); cur.close(); conn.close()
    return {"ok": True, "datos": datos}

def _lim(v, n=2000): return str(v or "").strip()[:n]
def _lista(v, n=60): return [x for x in (_lim(i, 500) for i in (v if isinstance(v, list) else [])[:n]) if x]

@app.post("/api/hojas-vida/{equipo_id}/datos")
async def guardar_datos_hoja(equipo_id: int, request: Request):
    try: d = await request.json()
    except Exception: raise HTTPException(400, "Datos no válidos")
    x = d.get("datos") if isinstance(d.get("datos"), dict) else {}
    datos = {k: _lim(x.get(k), 300) for k in ("equipo", "serie", "modelo", "marca", "criticidad", "ubicacion", "codigo_mtto", "codigo_contable", "centro_costo")}
    datos["generales"] = _lim(x.get("generales"), 3000); datos["funcion"] = _lim(x.get("funcion"), 3000)
    for k in ("tecnicas", "seguridad", "mtto_frecuencia"): datos[k] = _lista(x.get(k))
    plan = []
    for f in (x.get("plan") if isinstance(x.get("plan"), list) else [])[:60]:
        fila = [_lim(c, 1000) for c in (f if isinstance(f, list) else [])[:6]]
        fila += [""] * (6 - len(fila))
        if any(fila): plan.append(fila)
    datos["plan"] = plan
    foto = d.get("foto", None)
    if foto is not None:
        foto = str(foto)
        if foto and not foto.startswith("data:image/"): raise HTTPException(400, "Foto no válida")
        if len(foto) > 3 * 1024 * 1024: raise HTTPException(400, "La foto es muy pesada")
    usuario = getattr(request.state, "info", {}).get("usuario", "")
    marca = time.strftime("%Y-%m-%d %H:%M") + (" por " + usuario if usuario else "")
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT 1 FROM hojas_vida WHERE equipo_id=%s", (equipo_id,))
    if cur.fetchone():
        if foto is None: cur.execute("UPDATE hojas_vida SET datos=%s, editado=%s WHERE equipo_id=%s", (json.dumps(datos), marca, equipo_id))
        else: cur.execute("UPDATE hojas_vida SET datos=%s, editado=%s, foto=%s WHERE equipo_id=%s", (json.dumps(datos), marca, foto or None, equipo_id))
    else:
        cur.execute("INSERT INTO hojas_vida (equipo_id, datos, subido, foto, editado) VALUES (%s,%s,%s,%s,%s)", (equipo_id, json.dumps(datos), time.strftime("%Y-%m-%d %H:%M"), foto or None, marca))
    conn.commit(); cur.close(); conn.close()
    return {"ok": True}

@app.get("/api/hojas-vida/{equipo_id}")
def ver_hoja_vida(equipo_id: int):
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT nombre, datos, subido, foto, editado, (archivo IS NOT NULL) AS tiene FROM hojas_vida WHERE equipo_id=%s", (equipo_id,))
    r = cur.fetchone(); cur.close(); conn.close()
    if not r: return {"existe": False}
    return {"existe": True, "nombre": r["nombre"], "datos": r["datos"], "subido": r["subido"], "foto": r["foto"], "editado": r["editado"], "tiene_archivo": r["tiene"]}

@app.get("/api/repuestos/{equipo_id}")
def ver_repuestos(equipo_id: int):
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("SELECT items FROM repuestos_equipo WHERE equipo_id=%s", (equipo_id,))
        r = cur.fetchone(); cur.close(); conn.close()
        return {"items": (r["items"] if r else []) or []}
    except Exception:
        return {"items": []}

@app.post("/api/repuestos/{equipo_id}")
async def guardar_repuestos(equipo_id: int, request: Request):
    try: d = await request.json()
    except Exception: raise HTTPException(400, "Datos no válidos")
    items = []
    for x in (d.get("items") if isinstance(d.get("items"), list) else [])[:300]:
        if not isinstance(x, dict): continue
        it = {k: _lim(x.get(k), 600 if k == "detalle" else 200) for k in ("repuesto", "ingles", "codigo", "codigo_colbeef", "cantidad", "unidad", "grupo", "detalle")}
        it = {k: v for k, v in it.items() if v}
        if it.get("repuesto"): items.append(it)
    conn = get_conn(); cur = conn.cursor()
    cur.execute("CREATE TABLE IF NOT EXISTS repuestos_equipo (equipo_id BIGINT PRIMARY KEY, items JSONB)")
    if items:
        cur.execute("INSERT INTO repuestos_equipo (equipo_id, items) VALUES (%s,%s) ON CONFLICT (equipo_id) DO UPDATE SET items=EXCLUDED.items", (equipo_id, json.dumps(items)))
    else:
        cur.execute("DELETE FROM repuestos_equipo WHERE equipo_id=%s", (equipo_id,))
    conn.commit(); cur.close(); conn.close()
    return {"ok": True, "items": items}

ESP_REFRIG = ("REFRIGERACION", "EVAPORADOR", "COMPRESOR", "AMONIACO", "CONDENSADOR", "GLICOL", "FREON", "CAVA")
ESP_ELEC = ("TABLERO", "TRANSFORMADOR", "CELDA", "PLANTA ELECTRICA", "PLANTA DE EMERGENCIA", "FOTOVOLTAICO", "SONDA", "TRANSMISOR", "MEDIDOR")
ESP_MECA = ("PLATAFORMA", "POLIPASTO", "BANDA", "ESTIBADOR", "GRILLETE", "FRENOS", "IZADO", "TRANSFERENCIA", "TANQUE", "DESCENSOR", "PUERTAS")

def _esp_equipo(desc):
    d = (desc or "").upper()
    if any(k in d for k in ESP_ELEC): return "ELECTRICO"
    if any(k in d for k in ESP_REFRIG): return "REFRIGERACION"
    if any(k in d for k in ESP_MECA): return "METALMECANICO"
    return "ELECTROMECANICO"

def _area_equipo(area_id, planta):
    if area_id == "AMB": return "PTAP" if (planta or "").upper() == "PTAP" else "PTAR"
    return {"LB": "BENEFICIO", "DS": "DESPOSTE", "LOG": "LOGISTICA", "CO": "CORRALES", "SERV": "MANTENIMIENTO"}.get(area_id, "MANTENIMIENTO")

@app.post("/api/calendario-excel")
async def calendario_excel(request: Request):
    try: d = await request.json()
    except Exception: raise HTTPException(400, "Datos no válidos")
    rows = [r for r in (d.get("rows") if isinstance(d.get("rows"), list) else [])[:5000] if isinstance(r, dict)]
    if not rows: raise HTTPException(400, "Sin mantenimientos")
    ids = sorted({int(r.get("eid")) for r in rows if str(r.get("eid", "")).lstrip("-").isdigit()})
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT id, area_id, planta, descripcion FROM equipos WHERE id = ANY(%s)", (ids,))
    eqs = {x["id"]: x for x in cur.fetchall()}
    cur.execute("SELECT equipo_id, datos FROM hojas_vida WHERE equipo_id = ANY(%s)", (ids,))
    planes = {x["equipo_id"]: ((x["datos"] or {}).get("plan") or []) for x in cur.fetchall()}
    cur.close(); conn.close()
    import io, datetime
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = Workbook(); ws = wb.active; ws.title = "PLANEACION MTTO PREV"
    head = ["FECHA ", "EQUIPO O DEPENDENCIA", "FRECUENCIA", "ACTIVIDAD", "JURICOM", "AREA", "ESPECIALIDAD", "MATERIALES", "RESPONSABLE"]
    thin = Side(style="thin", color="FFBFBFBF"); borde = Border(left=thin, right=thin, top=thin, bottom=thin)
    for i, h in enumerate(head, 1):
        c = ws.cell(row=2, column=i, value=h)
        c.font = Font(bold=True, color="FFFFFFFF"); c.fill = PatternFill("solid", fgColor="FF356854")
        c.alignment = Alignment(horizontal="center", vertical="center"); c.border = borde
    ws.row_dimensions[2].height = 22.5
    rows.sort(key=lambda r: (str(r.get("f", "")), int(r.get("eid") or 0)))
    n = 2
    for r in rows:
        try: eid = int(r.get("eid"))
        except Exception: continue
        e = eqs.get(eid)
        if not e: continue
        frec = str(r.get("frec", "")).upper()
        acts = []
        for fila in planes.get(eid, []):
            if len(fila) > 2 and _frec_hoja(fila[2]) == frec and fila[1] and fila[1] not in acts: acts.append(fila[1])
        actividad = "; ".join(acts) if acts else "MANTENIMIENTO PREVENTIVO " + frec
        try: fecha = datetime.date.fromisoformat(str(r.get("f", ""))[:10])
        except Exception: fecha = None
        n += 1
        vals = [fecha, e["descripcion"], frec, actividad, None, _area_equipo(e["area_id"], e.get("planta")), _esp_equipo(e["descripcion"]), None, None]
        for i, v in enumerate(vals, 1):
            c = ws.cell(row=n, column=i, value=v); c.border = borde
            c.alignment = Alignment(vertical="center", wrap_text=i in (2, 4))
            if i == 1: c.number_format = "dd/mm/yyyy"
    for col, w in zip("ABCDEFGHI", (13.7, 48.4, 21.7, 40, 15.3, 25, 26.3, 22, 25.7)): ws.column_dimensions[col].width = w
    ws.freeze_panes = "A3"; ws.auto_filter.ref = "A2:I%d" % max(n, 3)
    last = max(n, 3) + 200
    for col, lista in (("F", "BENEFICIO,CORRALES,PTAR,PTAP,DESPOSTE,LOGISTICA,ADMINSITRATIVO,MANTENIMIENTO"), ("G", "ELECTRICO,METALMECANICO,REFRIGERACION,ELECTROMECANICO,LOCATIVO,EXTERNO"), ("I", "JAIRO LOPEZ,EDGAR FLOREZ,MIGUEL GUTIERREZ,JOHN SOLANO,CAMILO NIEVES,SERGIO TORRA")):
        dv = DataValidation(type="list", formula1='"%s"' % lista, allow_blank=True); ws.add_data_validation(dv); dv.add("%s3:%s%d" % (col, col, last))
    buf = io.BytesIO(); wb.save(buf)
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

@app.get("/api/hojas-vida/{equipo_id}/archivo")
def bajar_hoja_vida(equipo_id: int):
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT nombre, archivo FROM hojas_vida WHERE equipo_id=%s", (equipo_id,))
    r = cur.fetchone(); cur.close(); conn.close()
    if not r or r["archivo"] is None: raise HTTPException(404, "Sin hoja de vida")
    return Response(bytes(r["archivo"]), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="%s"' % r["nombre"]})

def init_usuarios():
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("""CREATE TABLE IF NOT EXISTS usuarios (
            id SERIAL PRIMARY KEY, usuario TEXT UNIQUE NOT NULL, pass_hash TEXT NOT NULL,
            estado TEXT DEFAULT 'pendiente', tecnico_id INTEGER, creado TEXT)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS permisos_cargo (
            cargo TEXT NOT NULL, seccion TEXT NOT NULL, nivel TEXT NOT NULL, PRIMARY KEY (cargo, seccion))""")
        conn.commit(); cur.close(); conn.close()
    except Exception as ex:
        print("init_usuarios error:", ex)

init_db()

class ActividadIn(BaseModel):
    id: int = 0
    fecha: str = ""
    equipo: str = ""
    actividad: str = ""
    criticidad: str = ""
    rime: str = ""
    area: str = ""
    clasificacion: str = ""
    especialidad: str = ""
    responsable: str = ""
    supervisor: str = ""
    fecha_ejec: str = ""
    observaciones: str = ""
    origen: str = "MANUAL"

@app.get("/api/actividades")
def get_actividades():
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT * FROM actividades ORDER BY fecha DESC, id DESC")
    rows = cur.fetchall(); cur.close(); conn.close()
    return rows

@app.post("/api/actividades")
def save_actividad(a: ActividadIn, request: Request):
    conn = get_conn(); cur = conn.cursor()
    info = getattr(request.state, "info", None)
    if info and info["rol"] != "admin" and not tiene(info, ["actividades", "glpi"], "total") and a.id:
        cur.execute("SELECT * FROM actividades WHERE id=%s", (a.id,))
        ex = cur.fetchone()
        if ex:
            for k in ("fecha", "equipo", "actividad", "criticidad", "rime", "area", "clasificacion", "especialidad", "supervisor", "origen"):
                setattr(a, k, ex[k] if ex[k] is not None else "")
    aid = a.id
    if not aid:
        cur.execute("SELECT COALESCE(MAX(id),0)+1 as n FROM actividades")
        aid = cur.fetchone()["n"]
    cur.execute("""INSERT INTO actividades (id,fecha,equipo,actividad,criticidad,rime,area,clasificacion,especialidad,responsable,supervisor,fecha_ejec,observaciones,origen)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (id) DO UPDATE SET fecha=EXCLUDED.fecha, equipo=EXCLUDED.equipo, actividad=EXCLUDED.actividad, criticidad=EXCLUDED.criticidad, rime=EXCLUDED.rime,
        area=EXCLUDED.area, clasificacion=EXCLUDED.clasificacion, especialidad=EXCLUDED.especialidad, responsable=EXCLUDED.responsable, supervisor=EXCLUDED.supervisor,
        fecha_ejec=EXCLUDED.fecha_ejec, observaciones=EXCLUDED.observaciones""",
        (aid,a.fecha,a.equipo,a.actividad,a.criticidad,a.rime,a.area,a.clasificacion,a.especialidad,a.responsable,a.supervisor,a.fecha_ejec,a.observaciones,a.origen))
    conn.commit(); cur.close(); conn.close()
    return {"ok": True, "id": aid}

@app.delete("/api/actividades/{act_id}")
def delete_actividad(act_id: int):
    conn = get_conn(); cur = conn.cursor()
    cur.execute("DELETE FROM actividades WHERE id=%s", (act_id,))
    conn.commit(); cur.close(); conn.close()
    return {"ok": True}

HTML = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<link rel="manifest" href="/manifest.json">
<meta name="theme-color" content="#2563eb">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<link rel="apple-touch-icon" href="/icon-192.png">
<title>Mantenimiento Preventivo 2026</title>
<link rel="icon" type="image/png" href="data:image/png;base64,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">
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800&family=JetBrains+Mono:wght@400;500&display=swap');
*{margin:0;padding:0;box-sizing:border-box;}
:root{
  --bg:#0a0c10;--s1:#0f1218;--s2:#151922;--s3:#1c2130;
  --bd:#1e2535;--bd2:#252d40;
  --t:#d4dded;--td:#6b7a8d;--tb:#f0f4ff;
  --red:#ef4444;--yellow:#f59e0b;--green:#10b981;--blue:#3b82f6;--purple:#8b5cf6;--cyan:#06b6d4;
  --f:'Inter',sans-serif;--mono:'JetBrains Mono',monospace;
}
html,body{height:100%;background:var(--bg);font-family:var(--f);color:var(--t);font-size:14px;font-weight:500;}
.app{display:flex;height:100vh;overflow:hidden;}

/* SIDEBAR */
.sidebar{width:250px;background:var(--s1);border-right:1px solid var(--bd);display:flex;flex-direction:column;flex-shrink:0;transition:width .2s;}
.sb-logo{padding:16px;border-bottom:1px solid var(--bd);}
.sb-logo h1{font-size:14px;font-weight:700;color:var(--tb);line-height:1.3;}
.sb-logo p{font-size:11px;color:var(--td);margin-top:2px;}
body.light{--bg:#eef2f8;--s1:#ffffff;--s2:#f4f7fb;--s3:#e6ecf5;--bd:#d3dbe8;--bd2:#c0cadb;--t:#26344a;--td:#5b6a80;--tb:#0f1a2e;}
body.light .login-overlay{--bg:#0a0c10;}
.sb-logo .year{display:inline-block;background:var(--blue);color:#fff;font-size:10px;font-weight:700;padding:2px 7px;border-radius:10px;margin-top:5px;}

/* AREA SELECTOR */
.area-selector{padding:10px 12px;border-bottom:1px solid var(--bd);}
.area-selector label{font-size:10px;font-weight:600;color:var(--td);text-transform:uppercase;letter-spacing:.5px;display:block;margin-bottom:5px;}
.area-select{width:100%;background:var(--s2);border:1px solid var(--bd);border-radius:6px;color:var(--tb);font-family:var(--f);font-size:12px;padding:6px 8px;outline:none;cursor:pointer;}
.area-select:focus{border-color:var(--blue);}
.area-select option{background:var(--s2);}

.sb-nav{flex:1;padding:8px 0;overflow-y:auto;}
.nav-item{display:flex;align-items:center;gap:10px;padding:9px 16px;cursor:pointer;font-size:13px;font-weight:600;color:var(--td);transition:all .15s;border-left:3px solid transparent;user-select:none;}
.nav-item:hover{background:var(--s2);color:var(--t);}
.nav-item.on{background:var(--s2);color:var(--tb);border-left-color:var(--blue);}
.nav-item .ico{font-size:15px;width:20px;text-align:center;}
.nav-sep{height:1px;background:var(--bd);margin:6px 12px;}
.nav-badge{margin-left:auto;font-size:10px;font-weight:700;padding:2px 6px;border-radius:8px;}
.nb-red{background:rgba(239,68,68,.2);color:var(--red);}
.nb-yellow{background:rgba(245,158,11,.2);color:var(--yellow);}
.sb-footer{padding:10px 16px;border-top:1px solid var(--bd);font-size:11px;color:var(--td);}
.sb-footer span{color:var(--green);}
.sidebar.collapsed{width:52px;}
.sidebar.collapsed .sb-logo h1,.sidebar.collapsed .sb-logo p,.sidebar.collapsed .sb-logo .year,.sidebar.collapsed #sb-empresa{display:none;}
.sidebar.collapsed .sb-logo img{display:none;}
.sidebar.collapsed .area-selector{display:none;}
.sidebar.collapsed .nav-item span:not(.ico){display:none;}
.sidebar.collapsed .nav-badge{display:none;}
.sidebar.collapsed .nav-sep{margin:4px 6px;}
.sidebar.collapsed .sb-footer{display:none!important;}
.sidebar.collapsed .nav-item{padding:10px;justify-content:center;}
.sidebar.collapsed .ico{width:auto;}
.sidebar.collapsed{overflow:hidden;}
.sidebar.collapsed .sb-logo{padding:12px 4px;justify-content:center;}
.sidebar.collapsed .sb-logo>div{display:none;}
.sidebar.collapsed .sb-toggle{margin-left:0;}
.sidebar.collapsed .nav-item{font-size:0;gap:0;border-left-width:3px;}
.sidebar.collapsed .nav-item .ico{font-size:18px;}
.sb-toggle{background:transparent;border:none;color:var(--td);cursor:pointer;font-size:13px;padding:4px 8px;border-radius:4px;transition:all .15s;margin-left:auto;}
.sb-toggle:hover{background:var(--s2);color:var(--tb);}

/* MAIN */
.main{flex:1;display:flex;flex-direction:column;overflow:hidden;}
.topbar{height:52px;border-bottom:1px solid var(--bd);display:flex;align-items:center;padding:0 20px;gap:12px;flex-shrink:0;background:var(--s1);}
.topbar h2{font-size:16px;font-weight:600;color:var(--tb);}
.topbar-sp{flex:1;}
.search-box{display:flex;align-items:center;gap:8px;background:var(--s2);border:1px solid var(--bd);border-radius:8px;padding:6px 12px;width:240px;}
.search-box input{background:none;border:none;outline:none;color:var(--tb);font-family:var(--f);font-size:13px;width:100%;}
.search-box input::placeholder{color:var(--td);}

/* NOTIF BELL */
.notif-btn{position:relative;background:transparent;border:none;color:var(--td);font-size:18px;cursor:pointer;padding:4px 8px;border-radius:6px;transition:all .15s;}
.notif-btn:hover{background:var(--s2);color:var(--t);}
.notif-dot{position:absolute;top:2px;right:4px;width:8px;height:8px;border-radius:50%;background:var(--red);border:2px solid var(--s1);display:none;}
.notif-dot.on{display:block;}

/* NOTIF PANEL */
.notif-panel{position:fixed;top:60px;right:16px;width:360px;background:var(--s1);border:1px solid var(--bd);border-radius:12px;z-index:500;display:none;box-shadow:0 8px 32px rgba(0,0,0,.5);max-height:480px;overflow:hidden;flex-direction:column;}
.notif-panel.on{display:flex;}
.notif-hdr{padding:14px 16px;border-bottom:1px solid var(--bd);display:flex;align-items:center;justify-content:space-between;}
.notif-hdr h4{font-size:13px;font-weight:600;color:var(--tb);}
.notif-list{flex:1;overflow-y:auto;padding:8px;}
.notif-item{padding:10px 12px;border-radius:8px;margin-bottom:6px;cursor:pointer;transition:all .15s;border-left:3px solid;}
.notif-item:hover{background:var(--s2);}
.notif-item.ni-red{border-left-color:var(--red);background:rgba(239,68,68,.05);}
.notif-item.ni-yellow{border-left-color:var(--yellow);background:rgba(245,158,11,.05);}
.notif-title{font-size:12px;font-weight:600;color:var(--tb);margin-bottom:3px;}
.notif-sub{font-size:11px;color:var(--td);}

.content{flex:1;overflow-y:auto;padding:20px;}
.content::-webkit-scrollbar{width:5px;}
.content::-webkit-scrollbar-thumb{background:var(--bd2);border-radius:3px;}

/* PAGES */
.page{display:none;}
.page.on{display:block;}

/* STAT CARDS */
.stat-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-bottom:24px;}
.stat-card{background:var(--s1);border:1px solid var(--bd);border-radius:10px;padding:16px 20px;position:relative;overflow:hidden;}
.stat-card::before{content:'';position:absolute;top:0;left:0;right:0;height:3px;}
.stat-card.red::before{background:var(--red);}
.stat-card.yellow::before{background:var(--yellow);}
.stat-card.green::before{background:var(--green);}
.stat-card.blue::before{background:var(--blue);}
.stat-card.purple::before{background:var(--purple);}
.stat-val{font-size:32px;font-weight:800;color:var(--tb);line-height:1;margin-bottom:4px;}
.stat-lbl{font-size:12px;color:var(--td);font-weight:500;}
#act-kpis{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin-bottom:14px;}
@media(max-width:700px){
  #act-kpis{grid-template-columns:repeat(3,1fr);gap:8px;}
  #act-kpis .stat-card{padding:10px 8px;text-align:center;}
  #act-kpis .stat-val{font-size:24px;}
  #act-kpis .stat-lbl{font-size:10px;}
}
.stat-sub{font-size:11px;color:var(--td);margin-top:6px;}
.stat-icon{position:absolute;right:16px;top:16px;font-size:28px;opacity:.15;}

/* SECTION */
.section-title{font-size:14px;font-weight:600;color:var(--tb);margin-bottom:12px;display:flex;align-items:center;gap:8px;}
.section-title span{font-size:12px;color:var(--td);font-weight:400;}

/* FILTER BAR */
.filter-bar{display:flex;gap:8px;margin-bottom:16px;flex-wrap:wrap;align-items:center;}
.filt{padding:5px 12px;border-radius:6px;border:1px solid var(--bd);background:var(--s2);color:var(--td);font-size:12px;cursor:pointer;transition:all .15s;font-family:var(--f);}
.filt:hover{border-color:var(--bd2);color:var(--t);}
.filt.on{background:var(--blue);border-color:var(--blue);color:#fff;}
.filt.red.on{background:var(--red);border-color:var(--red);}
.filt.yellow.on{background:var(--yellow);border-color:var(--yellow);color:#000;}
.filt.green.on{background:var(--green);border-color:var(--green);}
select.filt{padding:5px 8px;}

/* TABLE */
.table-wrap{background:var(--s1);border:1px solid var(--bd);border-radius:10px;overflow:hidden;}
table{width:100%;border-collapse:collapse;}
thead tr{background:var(--s2);}
th{padding:10px 14px;text-align:left;font-size:11px;font-weight:600;color:var(--td);text-transform:uppercase;letter-spacing:.5px;white-space:nowrap;}
td{padding:10px 14px;font-size:12px;font-weight:500;border-top:1px solid var(--bd);vertical-align:middle;}
tr:hover td{background:rgba(255,255,255,.02);}
.eq-name{font-weight:500;color:var(--tb);max-width:280px;}
.eq-name small{display:block;font-size:11px;color:var(--td);font-family:var(--mono);margin-top:1px;}
.cat-badge{display:inline-block;font-size:10px;font-weight:600;padding:2px 7px;border-radius:8px;}
.cat-alto{background:rgba(239,68,68,.15);color:var(--red);}
.cat-medio{background:rgba(245,158,11,.15);color:var(--yellow);}
.cat-bajo{background:rgba(16,185,129,.15);color:var(--green);}
.status-badge{display:inline-flex;align-items:center;gap:4px;font-size:11px;font-weight:600;padding:3px 8px;border-radius:6px;}
.st-vencido{background:rgba(239,68,68,.15);color:var(--red);}
.st-proximo{background:rgba(245,158,11,.15);color:var(--yellow);}
.st-ok{background:rgba(16,185,129,.15);color:var(--green);}
.st-sin{background:rgba(74,85,104,.2);color:var(--td);}
.freq-tag{display:inline-block;font-size:10px;padding:2px 6px;border-radius:4px;background:var(--s3);color:var(--t);font-family:var(--mono);}
.dias-num{font-family:var(--mono);font-weight:600;}
.dias-red{color:var(--red);}
.dias-yellow{color:var(--yellow);}
.dias-green{color:var(--green);}
.btn-det{background:transparent;border:1px solid var(--bd);color:var(--td);font-size:11px;padding:3px 8px;border-radius:4px;cursor:pointer;transition:all .15s;font-family:var(--f);}
.btn-det:hover{border-color:var(--blue);color:var(--blue);}
.btn-icon{background:transparent;border:1px solid var(--bd);color:var(--td);font-size:12px;padding:3px 7px;border-radius:4px;cursor:pointer;transition:all .15s;font-family:var(--f);}
.btn-icon:hover{border-color:var(--yellow);color:var(--yellow);}
.btn-icon.del:hover{border-color:var(--red);color:var(--red);}
.pagination{display:flex;align-items:center;justify-content:space-between;padding:12px 16px;border-top:1px solid var(--bd);font-size:12px;color:var(--td);}
.pg-btns{display:flex;gap:4px;}
.pg-btn{padding:4px 10px;border:1px solid var(--bd);border-radius:4px;background:var(--s2);color:var(--td);cursor:pointer;font-size:12px;font-family:var(--f);}
.pg-btn:hover{border-color:var(--blue);color:var(--blue);}
.pg-btn.on{background:var(--blue);border-color:var(--blue);color:#fff;}

/* ALERT CARDS */
.alert-list{display:flex;flex-direction:column;gap:10px;}
.alert-card{background:var(--s1);border:1px solid var(--bd);border-radius:8px;padding:14px 16px;border-left:4px solid var(--red);cursor:pointer;transition:all .15s;}
.alert-card:hover{background:var(--s2);}
.alert-card.yellow{border-left-color:var(--yellow);}
.alert-card.green{border-left-color:var(--green);}
.alert-header{display:flex;align-items:center;gap:10px;margin-bottom:6px;}
.alert-title{font-size:13px;font-weight:600;color:var(--tb);flex:1;}
.alert-meta{display:flex;gap:12px;font-size:11px;color:var(--td);flex-wrap:wrap;}
.alert-meta span{display:flex;align-items:center;gap:4px;}

/* CALENDAR */
.cal-grid{display:grid;grid-template-columns:repeat(7,1fr);gap:4px;margin-bottom:8px;}
.cal-header{display:grid;grid-template-columns:repeat(7,1fr);gap:4px;margin-bottom:4px;}
.cal-day-name{text-align:center;font-size:11px;color:var(--td);font-weight:600;padding:4px;}
.cal-day{background:var(--s1);border:1px solid var(--bd);border-radius:6px;min-height:70px;padding:6px;cursor:pointer;transition:all .15s;}
.cal-day:hover{border-color:var(--bd2);}
.cal-day.other-month{opacity:.3;}
.cal-day.today{border-color:var(--blue);}
.cal-day-num{font-size:12px;font-weight:600;color:var(--tb);margin-bottom:4px;}
.cal-event{font-size:9px;padding:2px 4px;border-radius:3px;margin-bottom:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.ce-red{background:rgba(239,68,68,.2);color:var(--red);}
.ce-yellow{background:rgba(245,158,11,.2);color:var(--yellow);}
.ce-green{background:rgba(16,185,129,.2);color:var(--green);}
.ce-proy{background:rgba(148,163,184,.18);color:var(--text2,#94a3b8);}
.cal-nav{display:flex;align-items:center;gap:12px;margin-bottom:16px;}
.cal-nav h3{font-size:15px;font-weight:600;color:var(--tb);flex:1;text-align:center;}
.cal-nav button{background:var(--s2);border:1px solid var(--bd);color:var(--t);padding:5px 12px;border-radius:6px;cursor:pointer;font-family:var(--f);}
.cal-nav button:hover{border-color:var(--blue);color:var(--blue);}

/* CHARTS */
.chart-grid{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:24px;}
.chart-grid-3{display:grid;grid-template-columns:1fr 1fr 1fr;gap:14px;margin-bottom:24px;}
.chart-card{background:var(--s1);border:1px solid var(--bd);border-radius:10px;padding:16px;}
.chart-title{font-size:13px;font-weight:600;color:var(--tb);margin-bottom:14px;}
.bar-chart{display:flex;flex-direction:column;gap:8px;}
.bar-row{display:flex;align-items:center;gap:10px;}
.bar-label{width:110px;font-size:11px;color:var(--td);text-align:right;flex-shrink:0;}
.bar-track{flex:1;height:20px;background:var(--s3);border-radius:4px;overflow:hidden;}
.bar-fill{height:100%;border-radius:4px;transition:width .6s ease;display:flex;align-items:center;padding:0 8px;}
.bar-fill span{font-size:10px;font-weight:700;color:#fff;white-space:nowrap;}

/* MODAL */
.modal-overlay{position:fixed;inset:0;background:rgba(0,0,0,.7);z-index:1000;display:none;align-items:center;justify-content:center;}
.modal-overlay.on{display:flex;}
.modal{background:var(--s1);border:1px solid var(--bd);border-radius:12px;width:620px;max-width:92vw;max-height:88vh;overflow:hidden;display:flex;flex-direction:column;}
.modal-header{padding:16px 20px;border-bottom:1px solid var(--bd);display:flex;align-items:flex-start;gap:12px;}
.modal-title{flex:1;}
.modal-title h3{font-size:15px;font-weight:700;color:var(--tb);}
.modal-title p{font-size:11px;color:var(--td);font-family:var(--mono);margin-top:2px;}
.modal-close{background:transparent;border:none;color:var(--td);font-size:20px;cursor:pointer;padding:0 4px;}
.modal-close:hover{color:var(--red);}
.modal-body{flex:1;overflow-y:auto;padding:20px;}
.modal-body::-webkit-scrollbar{width:4px;}
.modal-body::-webkit-scrollbar-thumb{background:var(--bd2);}
.interv-row{background:var(--s2);border:1px solid var(--bd);border-radius:8px;padding:12px 14px;margin-bottom:8px;display:flex;align-items:center;gap:12px;}
.interv-freq{font-size:11px;font-weight:700;color:var(--tb);width:130px;font-family:var(--mono);}
.interv-info{flex:1;}
.interv-fecha{font-size:12px;color:var(--t);}
.interv-prox{font-size:11px;color:var(--td);margin-top:2px;}
.interv-days{font-size:18px;font-weight:800;width:60px;text-align:right;}

/* FORMS */
.reg-form{background:var(--s1);border:1px solid var(--bd);border-radius:10px;padding:20px;margin-bottom:20px;}
.form-row{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:14px;}
.form-row-3{display:grid;grid-template-columns:1fr 1fr 1fr;gap:14px;margin-bottom:14px;}
.form-group{display:flex;flex-direction:column;gap:5px;}
.form-group label{font-size:11px;font-weight:600;color:var(--td);text-transform:uppercase;letter-spacing:.5px;}
.form-control{background:var(--s2);border:1px solid var(--bd);border-radius:6px;padding:8px 12px;color:var(--tb);font-family:var(--f);font-size:13px;outline:none;}
.form-control:focus{border-color:var(--blue);}
select.form-control option{background:var(--s2);}
textarea.form-control{resize:vertical;}

/* FOTO UPLOAD */
.foto-upload{background:var(--s2);border:2px dashed var(--bd);border-radius:8px;padding:20px;text-align:center;cursor:pointer;transition:all .15s;}
.foto-upload:hover{border-color:var(--blue);}
.foto-upload input{display:none;}
.foto-preview{display:grid;grid-template-columns:repeat(auto-fill,minmax(80px,1fr));gap:8px;margin-top:10px;}
.foto-thumb{position:relative;width:80px;height:80px;border-radius:6px;overflow:hidden;border:1px solid var(--bd);}
.foto-thumb img{width:100%;height:100%;object-fit:cover;}
.foto-del{position:absolute;top:2px;right:2px;background:rgba(239,68,68,.8);border:none;color:#fff;font-size:10px;cursor:pointer;border-radius:3px;padding:1px 4px;}

/* BUTTONS */
.btn-primary{padding:9px 20px;background:var(--blue);border:none;border-radius:6px;color:#fff;font-size:13px;font-weight:600;cursor:pointer;font-family:var(--f);transition:all .15s;}
.btn-primary:hover{background:#2563eb;}
.btn-secondary{padding:9px 20px;background:var(--s2);border:1px solid var(--bd);border-radius:6px;color:var(--t);font-size:13px;cursor:pointer;font-family:var(--f);transition:all .15s;}
.btn-secondary:hover{border-color:var(--bd2);}
.btn-danger{padding:9px 20px;background:transparent;border:1px solid var(--red);border-radius:6px;color:var(--red);font-size:13px;cursor:pointer;font-family:var(--f);transition:all .15s;}
.btn-danger:hover{background:rgba(239,68,68,.1);}
.btn-green{padding:9px 20px;background:var(--green);border:none;border-radius:6px;color:#fff;font-size:13px;font-weight:600;cursor:pointer;font-family:var(--f);transition:all .15s;}
.btn-green:hover{background:#059669;}

/* REGISTRO HISTORY */
.reg-history{background:var(--s1);border:1px solid var(--bd);border-radius:10px;overflow:hidden;}

/* EMPTY */
.empty{text-align:center;padding:40px;color:var(--td);}
.empty-icon{font-size:40px;margin-bottom:10px;}

/* TAGS */
.tag{font-size:10px;padding:2px 7px;border-radius:8px;background:var(--s3);color:var(--td);}
.area-tag{font-size:10px;padding:2px 8px;border-radius:8px;font-weight:600;}

/* AREAS PAGE */
.areas-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:14px;margin-bottom:24px;}
.area-card{background:var(--s1);border:1px solid var(--bd);border-radius:10px;padding:16px;cursor:pointer;transition:all .2s;position:relative;}
.area-card:hover{border-color:var(--bd2);transform:translateY(-1px);}
.area-card.active-area{border-color:var(--blue);}
.area-card-icon{font-size:28px;margin-bottom:10px;}
.area-card-name{font-size:14px;font-weight:600;color:var(--tb);margin-bottom:4px;}
.area-card-count{font-size:11px;color:var(--td);}
.area-card-actions{position:absolute;top:10px;right:10px;display:flex;gap:4px;opacity:0;transition:opacity .15s;}
.area-card:hover .area-card-actions{opacity:1;}

/* EQUIPO CRUD MODAL */
.eq-form-section{margin-bottom:16px;}
.freq-list{display:flex;flex-direction:column;gap:8px;}
.freq-item{background:var(--s2);border:1px solid var(--bd);border-radius:8px;padding:10px 12px;display:flex;gap:10px;align-items:flex-end;flex-wrap:wrap;}
.freq-item .freq-tarea-wrap{flex-basis:100%;}
.freq-item .form-group{flex:1;}
.add-freq-btn{background:transparent;border:1px dashed var(--bd);color:var(--td);border-radius:6px;padding:8px;width:100%;cursor:pointer;font-family:var(--f);font-size:12px;transition:all .15s;margin-top:6px;}
.add-freq-btn:hover{border-color:var(--blue);color:var(--blue);}

/* CONFIG PAGE */
.config-section{background:var(--s1);border:1px solid var(--bd);border-radius:10px;padding:20px;margin-bottom:16px;}
.config-section h3{font-size:13px;font-weight:600;color:var(--tb);margin-bottom:14px;display:flex;align-items:center;gap:8px;}

/* PRINT */
.login-overlay{position:fixed;inset:0;background:#0a0c10;z-index:9999;display:flex;align-items:center;justify-content:center;}
.login-overlay.hidden{display:none;}
.login-box{width:340px;display:flex;flex-direction:column;align-items:center;}
.login-logo{width:120px;height:120px;object-fit:contain;margin-bottom:16px;}
.login-title{font-size:18px;font-weight:700;color:#e8edf8;text-align:center;line-height:1.3;}
.login-year{font-size:13px;color:#3b82f6;font-weight:600;margin-top:4px;}
.login-empresa{font-size:11px;color:#4a5568;margin:4px 0 24px;}
.login-card{width:100%;background:#0f1218;border:1px solid #1e2535;border-radius:12px;padding:24px;}
.login-card .form-group{margin-bottom:14px;}
.login-card label{font-size:11px;font-weight:600;color:#4a5568;text-transform:uppercase;letter-spacing:.5px;display:block;margin-bottom:5px;}
.login-card input{width:100%;background:#151922;border:1px solid #1e2535;border-radius:6px;padding:9px 12px;color:#e8edf8;font-size:13px;outline:none;font-family:var(--f);box-sizing:border-box;}
.login-card input:focus{border-color:#3b82f6;}
.login-btn{width:100%;padding:10px;background:#3b82f6;border:none;border-radius:6px;color:#fff;font-size:13px;font-weight:600;cursor:pointer;font-family:var(--f);margin-top:4px;}
.login-btn:hover{background:#2563eb;}
.login-error{font-size:12px;color:#ef4444;text-align:center;margin-top:8px;min-height:18px;}
.login-footer{margin-top:24px;text-align:center;}
.login-footer p{font-size:10px;color:#252d40;margin:0;}
.login-footer span{font-size:11px;color:#4a5568;font-weight:600;}
@media(max-width:768px){
  .main{min-width:0;}
  .content{padding:12px;}
  .topbar{padding:0 8px;gap:6px;}
  .topbar h2{font-size:14px;}
  .area-indicator{max-width:130px;padding:4px 8px;}
  .area-indicator span{font-size:11px;line-height:1.2;}
  .stat-grid{grid-template-columns:repeat(2,1fr);gap:10px;}
  .stat-card{padding:12px;}
  .stat-val{font-size:24px;}
  .chart-grid,.chart-grid-3,.form-row,.form-row-3{grid-template-columns:1fr;}
  .config-section{padding:14px;}
  .tec-add{flex-wrap:wrap;}
  .tec-add input{flex:1 1 100%!important;}
  .tec-add button{flex:1 1 100%;}
  .table-wrap{overflow-x:auto;-webkit-overflow-scrolling:touch;}
  .table-wrap table{min-width:640px;}
  .filter-bar .filt,.filter-bar select{max-width:100%;}
  .modal{width:96vw;max-width:96vw;max-height:92vh;}
  .modal-body{padding:14px;}
  .pagination{flex-wrap:wrap;gap:8px;}
}
@media print{
  .sidebar,.topbar,.filter-bar,.btn-primary,.btn-secondary,.btn-danger,.notif-btn,.search-box{display:none!important;}
  .app{display:block;}
  .main{overflow:visible;}
  .content{overflow:visible;padding:10px;}
  .page{display:block!important;}
  .page:not(.on){display:none!important;}
  body{background:#fff;color:#000;}
  .table-wrap,.stat-card,.chart-card,.reg-form{border:1px solid #ccc;background:#fff;}
  th,td{color:#000;border-color:#ccc;}
  .modal-overlay{display:none!important;}
}

/* TENDENCIAS */
.trend-canvas-wrap{width:100%;height:180px;position:relative;}
.trend-svg{width:100%;height:100%;}

/* CUMPLIMIENTO */
.cumpl-bar-wrap{display:flex;flex-direction:column;gap:6px;}
.cumpl-row{display:flex;align-items:center;gap:10px;}
.cumpl-label{width:90px;font-size:11px;color:var(--td);text-align:right;flex-shrink:0;}
.cumpl-track{flex:1;height:24px;background:var(--s3);border-radius:4px;overflow:hidden;position:relative;}
.cumpl-fill{height:100%;border-radius:4px;transition:width .6s ease;display:flex;align-items:center;justify-content:flex-end;padding:0 8px;}
.cumpl-fill span{font-size:10px;font-weight:700;color:#fff;}

/* AREA INDICATOR */
.area-indicator{display:flex;align-items:center;gap:8px;padding:6px 12px;background:var(--s2);border:1px solid var(--bd);border-radius:8px;font-size:12px;color:var(--t);}
.area-dot{width:8px;height:8px;border-radius:50%;}
body.sindesc [onclick*="calDescargarCSV"],body.sindesc [onclick*="descargarActsCSV"],body.sindesc [onclick*="descargarActsPDF"],body.sindesc [onclick*="descargarInformePDF"],body.sindesc [onclick*="exportCSV"],body.sindesc [onclick*="exportPDF"],body.sindesc [onclick*="exportarDatos"],body.sindesc [onclick*="bajarHV"]{display:none!important;}
body.demo [onclick*="act-file"],body.demo [onclick*="openActModal"],body.demo [onclick*="eliminarActividad"],body.demo [onclick*="openEqModal"],body.demo [onclick*="eliminarEquipo"],body.demo [onclick*="eliminarRegistro"],body.demo [onclick*="editarRegistro"],body.demo [onclick*="irRegistrar"],body.demo-rol [onclick*="goPage('registro'"]{display:none !important;}
</style>
</head>
<body>
<div class="app">

<!-- SIDEBAR -->
<div class="sidebar">
  <div class="sb-logo" style="display:flex;align-items:flex-start;gap:6px;">
    <img src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAABCGlDQ1BJQ0MgUHJvZmlsZQAAeJxjYGA8wQAELAYMDLl5JUVB7k4KEZFRCuwPGBiBEAwSk4sLGHADoKpv1yBqL+viUYcLcKakFicD6Q9ArFIEtBxopAiQLZIOYWuA2EkQtg2IXV5SUAJkB4DYRSFBzkB2CpCtkY7ETkJiJxcUgdT3ANk2uTmlyQh3M/Ck5oUGA2kOIJZhKGYIYnBncAL5H6IkfxEDg8VXBgbmCQixpJkMDNtbGRgkbiHEVBYwMPC3MDBsO48QQ4RJQWJRIliIBYiZ0tIYGD4tZ2DgjWRgEL7AwMAVDQsIHG5TALvNnSEfCNMZchhSgSKeDHkMyQx6QJYRgwGDIYMZAKbWPz9HbOBQAAAFuUlEQVR42u1Wa2wUZRS9d2Z2OrOPdpeWFvowUF61RYpCsQpii4Apr6iwBqOCKKnGYBrUhBjE3ZJIoxFDjIkgyjOALCgCFTUC7VZebeTRstCFltL3lt2WPrYz+5qZ6582IdQCPuKvnuT7Ofec+e4957sAQxjCv4DNZmNsNhvzf3Ki1WplAQDvJLbZbAwRocPhYAEA/xMmIsKSkhKOiAYtuHjxsxmLFs1Kv18dIhr0lvABxTCISPn5+dGiaHz61Cmn86233k/slvw7gFg2fULGsqam0pb4kekzozjOmZeX50dEICJARLpXbe6vFAMANjQ0pImimCPL8l5E7AIAMBii5+t4bs/8hc+5pmU/dHrSqIrbILnVumDGKk54cmasWZ/hbfctQ8TdDoeDR8RwVVVVghwMLglI0pacnBz1bkEDrsZutyMiakajsTkcicwFhAq32z2diFDRlPmeNp8655lpDZNS9k4O3PxyhuTaMstc+XyWibtRV+osj5j0xoVExFqt1ojL5TJKgcD39Y2Ncbm5uYq9tJS9m2+AgMTERNbn823wer0GjdSqW772cd729lfz33z7jNfb9kLqhOx3nxxf1RpxH3yc1bp0yArUVO7JTA6duNXaqa45e+7sgmO//lyxoajo0PDhwz/3+TrKli5ZUuhwONjC3Fzlnr3um2K4fPXK4ZbWljPnKir2b9y06T2vz3dw7bqPWjOnTFlFRNltzkd29lalVUlX0qRAhbG9dR93oXp35k4iejrzsazX3ilYTaWlzotlp09/l5ycLPYNId53BqxWq0ZEGJ+R8fL2jRt/uVnfGDsiISH5SPFPT+WvfONw5pjUQwAQRfGbXFLz1pOs4sVwSK1jgzXXLU98shQAPDu3bQ36OjoOJIwcQc6ysj3Nzc2BAwcOsACgPbDXERHWFxVNqa2tXXHt2rXl9vUfN27bsesqEX24fHuJIIfkV5Ty9ZXh3wp8x46diyYiIeCre/PYdYomooKiTz/bsapg9VfBYHAeADD3siE7WMLZ161rtVgsXbGxsXMnjB/7R0nZ7zm17mp+w8rZlrP+aE1qO3sqDv0Pj+bOl7CRCR2VZM6emarM2r/vh7SKCxddoiB0NDU2vVhdfbWioKDgNgAwTqeT7mvDPieA3W5nENETicDRtR99MLLD03ykXmdm11xUJ24rLk+aETuaO5RZsw9Gj2sxfu0pNN2unr4ib8z17LHpMa/HmXHGnDz35s2bT8XHxzf/rRzo64HWF7fo8XiqlM622BN8xuVNJ7tnQ89FE7Q0lv0Ya6nOb42q3XqoLQYmtrikHgmKtoemQlKCZFuYqj3qqSeDwXAlK+slrc/7dN8kJCJERHK73ZMAwAQAiaIoJhmNoqe+U4sxo5L+0DBTL2eOkgGi/LIKmhYKJxj1fB0AiJHeXq6pXUppDyk3JyWbA509PeM1DWsBVJmIzqekpNT0cwwmgEFETZblYkScGJDl4wyLowKBUBfHYg6C9g1wvNnvl1hV1Z4wGfRGnucvSYHgLATy8TpdDcdhVxTPy5IcXKDX63eFQuEYURQtHMc16XS61f0cf9kCu90OAAAtbR6/pmr14YgmhsORoEbQTUjFpEGDIPA3OFTS5N6u3VIvF6fjeGQ4PNrdE0jkBVOcTifyEUXzIWmnAbo94XDwttHAMywDpv7/HHQGCgsLNQLA6xHl2/bm32uMXHCyqeN4F6tIwwW/S40RGJMcClj8qkUVqHsYav5QIMQKiqammliBzCLXqI9JCvcovIQMey5kSqduNborkmINEG+5BgBgBzveKeJeryECAJbYgE8qBxLmAJPSA+oXYWvMTX/0+AgJUyMqZF2qvKyoinJeL1DlwzHhq1uKz3desQJrSAdmlAfUnxuBmfcLhP7uLsD08d9xBsJqtbIDNyIccIiI6Y/5f7QP3P2NzWbD/pbd9agNarchDGEIQxgMfwJgPt1XoKsvgQAAAABJRU5ErkJggg==" style="width:38px;height:38px;object-fit:contain;border-radius:6px;flex-shrink:0;" alt="Logo">
    <div style="flex:1;">
      <h1 style="font-size:12px;line-height:1.4;">Mantenimiento Preventivo <span id="sb-year" style="color:var(--blue);">2026</span></h1>
      <p id="sb-empresa" style="font-size:10px;color:var(--td);margin-top:2px;">Planta de Beneficio</p>
    </div>
    <button class="sb-toggle" onclick="toggleSidebar()" id="sb-toggle-btn" title="Colapsar menú">&#10094;</button>
  </div>
  <div class="area-selector">
    <label>&#127970; Área activa</label>
    <select class="area-select" id="area-select" onchange="cambiarArea(this.value)"></select>
  </div>
  <div class="sb-nav">
    <div class="nav-item on" onclick="goPage('dashboard',this)"><span class="ico">&#128202;</span> Dashboard</div>
    <div class="nav-item" onclick="goPage('alertas',this)"><span class="ico">&#128276;</span> Alertas <span class="nav-badge nb-red" id="nb-alertas">0</span></div>
    <div class="nav-item" onclick="goPage('equipos',this)"><span class="ico">&#9881;</span> Equipos</div>
    <div class="nav-item" onclick="goPage('calendario',this)"><span class="ico">&#128197;</span> Calendario</div>
    <div class="nav-item" onclick="goPage('registro',this)"><span class="ico">&#128221;</span> Registrar</div>
    <div class="nav-item" onclick="goPage('glpi',this)"><span class="ico">&#128221;</span> GLPI</div>
    <div class="nav-item" onclick="goPage('actividades',this)"><span class="ico">&#128295;</span> Actividades</div>
    <div class="nav-sep"></div>
    <div class="nav-item" onclick="goPage('graficas',this)"><span class="ico">&#128200;</span> Gráficas</div>
    <div class="nav-item" onclick="goPage('reportes',this)"><span class="ico">&#128196;</span> Reportes</div>
    <div class="nav-item" onclick="goPage('informe',this)"><span class="ico">&#128202;</span> Informe</div>
    <div class="nav-sep"></div>
    <div class="nav-item nav-admin" onclick="goPage('areas',this)"><span class="ico">&#127970;</span> Áreas</div>
    <div class="nav-item nav-admin" onclick="goPage('tecnicos',this)"><span class="ico">&#128100;</span> Técnicos</div>
    <div class="nav-item nav-admin" onclick="goPage('accesos',this)"><span class="ico">&#128273;</span> Accesos</div>
    <div class="nav-item nav-admin" onclick="goPage('config',this)"><span class="ico">&#9881;</span> Config</div>
  </div>
  <div class="sb-footer" style="display:flex;align-items:center;justify-content:space-between;">
    <div><span id="sf-total">0</span> equipos &bull; <span id="sf-fecha">--</span></div>
    <button onclick="cerrarSesion()" title="Cerrar sesión" style="background:transparent;border:none;color:var(--td);cursor:pointer;font-size:13px;padding:2px 4px;" onmouseover="this.style.color='var(--red)'" onmouseout="this.style.color='var(--td)'">&#128682;</button>
  </div>
</div>

<!-- MAIN -->
<div class="main">
  <div class="topbar">
    <h2 id="page-title">Dashboard</h2>
    <div class="topbar-sp"></div>
    <div class="area-indicator" id="topbar-area">
      <div class="area-dot" id="topbar-area-dot" style="background:var(--blue)"></div>
      <span id="topbar-area-name">Línea de Beneficio</span>
    </div>

    <button class="notif-btn" onclick="toggleTema()" id="tema-btn" title="Modo claro / oscuro" style="margin-right:8px;">&#9728;&#65039;</button>
    <button class="notif-btn" onclick="toggleNotif()" id="notif-btn">
      &#128276;
      <div class="notif-dot" id="notif-dot"></div>
    </button>
  </div>

  <!-- NOTIF PANEL -->
  <div class="notif-panel" id="notif-panel">
    <div class="notif-hdr">
      <h4>&#128276; Alertas de vencimiento</h4>
      <button class="modal-close" onclick="toggleNotif()">&#10005;</button>
    </div>
    <div class="notif-list" id="notif-list"></div>
  </div>

  <div class="content">

    <!-- DASHBOARD -->
    <div class="page on" id="page-dashboard">
      <div class="stat-grid">
        <div class="stat-card red">
          <div class="stat-val" id="st-vencidos">0</div>
          <div class="stat-lbl">Vencidas</div>
          <div class="stat-sub" id="st-vencidos-sub"></div>
          <div class="stat-icon">&#128308;</div>
        </div>
        <div class="stat-card yellow">
          <div class="stat-val" id="st-proximos">0</div>
          <div class="stat-lbl">Próximas (≤30 días)</div>
          <div class="stat-sub" id="st-proximos-sub"></div>
          <div class="stat-icon">&#9888;</div>
        </div>
        <div class="stat-card green">
          <div class="stat-val" id="st-ok">0</div>
          <div class="stat-lbl">En Orden</div>
          <div class="stat-sub" id="st-ok-sub"></div>
          <div class="stat-icon">&#9989;</div>
        </div>
        <div class="stat-card blue">
          <div class="stat-val" id="st-total">0</div>
          <div class="stat-lbl">Total Equipos</div>
          <div class="stat-sub" id="st-total-sub"></div>
          <div class="stat-icon">&#9881;</div>
        </div>
      </div>
      <div class="chart-grid">
        <div class="chart-card">
          <div class="chart-title">Estado por Categoría</div>
          <div class="bar-chart" id="chart-cat"></div>
        </div>
        <div class="chart-card">
          <div class="chart-title">Intervenciones por Frecuencia</div>
          <div class="bar-chart" id="chart-freq"></div>
        </div>
      </div>
      <div class="section-title">&#128308; Urgentes — Vencidos <span>más críticos primero</span></div>
      <div class="alert-list" id="dash-urgent"></div>
    </div>

    <!-- ALERTAS -->
    <div class="page" id="page-alertas">
      <div class="filter-bar">
        <button class="filt red on" onclick="filtAlerta('VENCIDO',this)">&#128308; Vencidos</button>
        <button class="filt yellow" onclick="filtAlerta('PROXIMO',this)">&#9888; Próximos</button>
        <button class="filt" onclick="filtAlerta('TODOS',this)">Todos</button>
        <select class="filt" id="alerta-cat" onchange="renderAlertas()">
          <option value="">Todas las categorías</option>
          <option value="ALTO">Alto Impacto</option>
          <option value="MEDIO">Medio Impacto</option>
          <option value="BAJO">Bajo Impacto</option>
        </select>
      </div>
      <div class="alert-list" id="alert-list"></div>
    </div>

    <!-- EQUIPOS -->
    <div class="page" id="page-equipos">
      <div class="filter-bar">
        <button class="filt on" onclick="filtEq('TODOS',this)">Todos</button>
        <button class="filt red" onclick="filtEq('ALTO',this)">&#128308; Alto</button>
        <button class="filt yellow" onclick="filtEq('MEDIO',this)">&#9888; Medio</button>
        <button class="filt green" onclick="filtEq('BAJO',this)">&#9989; Bajo</button>
        <select class="filt" id="eq-planta" style="display:none" onchange="eqPage=1;renderEquipos()"><option value="">PTAP y PTAR</option><option value="PTAP">PTAP</option><option value="PTAR">PTAR</option></select>
        <select class="filt" id="eq-freq" onchange="renderEquipos()">
          <option value="">Toda frecuencia</option>
          <option value="MENSUAL">Mensual</option>
          <option value="BIMENSUAL">Bimensual</option>
          <option value="TRIMESTRAL">Trimestral</option>
          <option value="CUATRIMESTRAL">Cuatrimestral</option>
          <option value="SEMESTRAL">Semestral</option>
          <option value="ANUAL">Anual</option>
          <option value="BIANUAL">Bianual</option>
        </select>
        <select class="filt" id="eq-estado" onchange="renderEquipos()">
          <option value="">Todo estado</option>
          <option value="VENCIDO">Vencido</option>
          <option value="PROXIMO">Próximo</option>
          <option value="OK">OK</option>
        </select>
        <button class="btn-primary" style="margin-left:auto;font-size:12px;padding:5px 14px;" onclick="openEqModal()">+ Nuevo Equipo</button>
        <div class="search-box" style="width:200px;">
          <span>&#128269;</span>
          <input type="text" id="search-input" placeholder="Buscar equipo..." oninput="doSearch(this.value)">
        </div>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr>
            <th>Equipo</th><th>Categoría</th><th>Frecuencia</th>
            <th>Última Interv.</th><th>Próxima</th><th>Días</th><th>Estado</th><th></th>
          </tr></thead>
          <tbody id="eq-tbody"></tbody>
        </table>
        <div class="pagination">
          <span id="eq-info">0 equipos</span>
          <div class="pg-btns" id="eq-pages"></div>
        </div>
      </div>
    </div>

    <!-- CALENDARIO -->
    <div class="page" id="page-calendario">
      <div class="cal-nav">
        <button onclick="calPrev()">&#8592; Anterior</button>
        <h3 id="cal-title">Junio 2026</h3>
        <button onclick="calNext()">Siguiente &#8594;</button>
      </div>
      <div class="filter-bar">
        <button class="filt red on" id="cal-f-vencido" onclick="calFilt('VENCIDO')">&#128308; Vencidos</button>
        <button class="filt yellow on" id="cal-f-proximo" onclick="calFilt('PROXIMO')">&#9888; Próximos</button>
        <button class="filt green on" id="cal-f-ok" onclick="calFilt('OK')">&#9989; OK</button>
        <button class="filt" onclick="calDescargarCSV()">&#128229; Descargar Excel</button>
      </div>
      <div class="cal-header" id="cal-header"></div>
      <div class="cal-grid" id="cal-grid"></div>
      <div id="cal-day-detail" style="margin-top:16px;"></div>
    </div>

    <!-- REGISTRO -->
    <div class="page" id="page-registro">
      <div class="reg-form">
        <div class="section-title" style="margin-bottom:16px;">&#128221; Registrar Intervención</div>
        <div class="form-row">
          <div class="form-group">
            <label>Área</label>
            <select class="form-control" id="reg-area" onchange="populateRegEquipos()"></select>
          </div>
          <div class="form-group">
            <label>Equipo *</label>
            <select class="form-control" id="reg-equipo">
              <option value="">-- Seleccionar equipo --</option>
            </select>
          </div>
        </div>
        <div class="form-row">
          <div class="form-group">
            <label>Frecuencia *</label>
            <select class="form-control" id="reg-freq" onchange="mostrarTareaFreq()">
              <option value="">-- Seleccionar --</option>
              <option value="MENSUAL">Mensual (30 días)</option>
              <option value="BIMENSUAL">Bimensual (60 días)</option>
              <option value="TRIMESTRAL">Trimestral (90 días)</option>
              <option value="CUATRIMESTRAL">Cuatrimestral (120 días)</option>
              <option value="SEMESTRAL">Semestral (180 días)</option>
              <option value="ANUAL">Anual (365 días)</option>
              <option value="BIANUAL">Bianual (730 días)</option>
            </select>
            <div id="reg-tarea-hint" style="font-size:11px;color:var(--blue);margin-top:4px;display:none;"></div>
          </div>
          <div class="form-group">
            <label>Fecha de Intervención *</label>
            <input type="date" class="form-control" id="reg-fecha">
          </div>
        </div>
        <div class="form-row">
          <div class="form-group">
            <label>Técnico Responsable</label>
            <select class="form-control" id="reg-tecnico">
              <option value="">-- Seleccionar técnico --</option>
            </select>
          </div>
          <div class="form-group">
            <label>Observaciones</label>
            <input type="text" class="form-control" id="reg-obs" placeholder="Descripción breve del trabajo...">
          </div>
        </div>
        <!-- FOTOS -->
        <div class="form-group" style="margin-bottom:14px;">
          <label>&#128247; Evidencia Fotográfica</label>
          <div class="foto-upload" onclick="document.getElementById('foto-input').click()">
            <div>&#128247; Clic para agregar fotos</div>
            <div style="font-size:11px;color:var(--td);margin-top:4px;">JPG, PNG — máx. 3 fotos</div>
            <input type="file" id="foto-input" accept="image/*" multiple onchange="handleFotos(this)">
          </div>
          <div class="foto-preview" id="foto-preview"></div>
        </div>
        <div style="display:flex;gap:8px;">
          <button class="btn-primary" onclick="guardarRegistro()">&#128190; Guardar Registro</button>
          <button class="btn-secondary" onclick="limpiarForm()">&#10005; Limpiar</button>
        </div>
      </div>
      <div class="section-title">&#128203; Historial de Registros <span id="hist-area-label"></span></div>
      <div class="reg-history">
        <table style="width:100%;border-collapse:collapse;">
          <thead><tr style="background:var(--s2);">
            <th style="padding:10px 14px;font-size:11px;color:var(--td);text-align:left;">Fecha</th>
            <th style="padding:10px 14px;font-size:11px;color:var(--td);text-align:left;">Equipo</th>
            <th style="padding:10px 14px;font-size:11px;color:var(--td);text-align:left;">Frec.</th>
            <th style="padding:10px 14px;font-size:11px;color:var(--td);text-align:left;">Técnico</th>
            <th style="padding:10px 14px;font-size:11px;color:var(--td);text-align:left;">Obs.</th>
            <th style="padding:10px 14px;font-size:11px;color:var(--td);text-align:left;">Fotos</th>
            <th style="padding:10px 14px;font-size:11px;color:var(--td);text-align:left;"></th>
          </tr></thead>
          <tbody id="reg-tbody"></tbody>
        </table>
      </div>
    </div>

    <!-- GRAFICAS -->
    <div class="page" id="page-graficas">
      <div class="filter-bar">
        <select class="filt" id="graf-area" onchange="renderGraficas()">
          <option value="">Todas las áreas</option>
        </select>
      </div>
      <div class="chart-grid">
        <div class="chart-card">
          <div class="chart-title">&#128308; Estado Global por Área</div>
          <div id="chart-areas"></div>
        </div>
        <div class="chart-card">
          <div class="chart-title">&#128200; Cumplimiento por Categoría</div>
          <div class="cumpl-bar-wrap" id="chart-cumpl"></div>
        </div>
      </div>
      <div class="chart-grid">
        <div class="chart-card">
          <div class="chart-title">&#128197; Intervenciones por Mes (registradas)</div>
          <div class="bar-chart" id="chart-meses"></div>
        </div>
        <div class="chart-card">
          <div class="chart-title">&#128338; Próximas 30 días</div>
          <div class="bar-chart" id="chart-proximas30"></div>
        </div>
      </div>
      <div class="chart-card" style="margin-bottom:20px;">
        <div class="chart-title">&#128203; Resumen por Área</div>
        <div id="chart-tabla-areas"></div>
      </div>
    </div>

    <!-- REPORTES -->
    <div class="page" id="page-actividades">
      <div id="act-kpis"></div>
      <div class="filter-bar">
        <button class="filt on" id="act-v-lista" onclick="setActVista('lista')">&#128203; Lista</button>
        <button class="filt" id="act-v-mes" onclick="setActVista('mes')">&#128197; Mes a mes</button>
        <select class="filt" id="act-area" onchange="actPage=1;renderActTabla()"><option value="">Todas las áreas</option></select>
        <select class="filt" id="act-estado" onchange="actPage=1;renderActTabla()">
          <option value="">Todo estado</option><option value="ATRASADA">Atrasada</option><option value="PENDIENTE">Pendiente</option><option value="EJECUTADA">Ejecutada</option>
        </select>
        <select class="filt" id="act-clas" onchange="actPage=1;renderActTabla()"><option value="">Toda clasificación</option></select>
        <select class="filt" id="act-resp" onchange="actPage=1;renderActTabla()"><option value="">Todo responsable</option></select>
        <select class="filt" id="act-mes" onchange="actPage=1;renderActTabla()"><option value="">Todos los meses</option></select>
        <button class="btn-secondary" style="margin-left:auto;font-size:12px;padding:5px 12px;" onclick="descargarActsCSV()" title="Descargar en Excel">&#11015; Excel</button>
        <button class="btn-secondary" style="font-size:12px;padding:5px 12px;" onclick="descargarActsPDF()" title="Descargar en PDF">&#11015; PDF</button>
        <button class="btn-secondary" style="font-size:12px;padding:5px 12px;" onclick="document.getElementById(&#39;act-file&#39;).click()" title="Subir el Excel descargado con los cambios">&#11014; Subir Excel</button>
        <input type="file" id="act-file" accept=".csv,text/csv" style="display:none" onchange="subirActs(this)">
        <button class="btn-primary" style="font-size:12px;padding:5px 14px;" onclick="openActModal()">+ Nueva actividad</button>
        <div class="search-box" style="width:200px;"><span>&#128269;</span><input type="text" id="act-q" placeholder="Buscar equipo o actividad..." oninput="actPage=1;renderActTabla()"></div>
      </div>
      <div id="act-mes-box" style="display:none;margin-bottom:14px;">
        <div class="cal-nav" style="margin-bottom:10px;"><button onclick="actMesNav(-1)">&#8592; Anterior</button><h3 id="act-mes-title">Mes</h3><button onclick="actMesNav(1)">Siguiente &#8594;</button></div>
        <div id="act-semanas" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;"></div>
        <div style="font-size:10px;color:var(--td);margin-top:6px;">Cuenta las actividades programadas y los vencimientos del plan de cada semana (lunes a domingo). Toca una semana para ver solo sus actividades.</div>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Fecha prog.</th><th>Equipo / dependencia</th><th>Actividad</th><th>Área</th><th>Clasif.</th><th>Criticidad</th><th>Responsable</th><th>Ejecución</th><th>Estado</th><th></th></tr></thead>
          <tbody id="act-tbody"></tbody>
        </table>
        <div class="pagination"><span id="act-info">0 actividades</span><div class="pg-btns" id="act-pages"></div></div>
      </div>
    </div>

    <div class="page" id="page-informe">
      <div class="filter-bar"><select class="filt" id="inf-tipo" onchange="infTipo=this.value;pintarInforme()"><option value="mtto">Mantenimiento</option><option value="glpi">GLPI</option></select><select class="filt" id="inf-anio" onchange="infAnio=this.value;pintarInforme()"></select><button class="btn-primary" onclick="descargarInformePDF()">&#11015; Descargar PDF</button></div>
      <div id="informe-content" style="padding:4px 2px 24px;"></div>
    </div>
    <div class="page" id="page-reportes">
      <div class="stat-grid">
        <div class="stat-card blue"><div class="stat-val" id="rp-total-eq">0</div><div class="stat-lbl">Total Equipos</div></div>
        <div class="stat-card red"><div class="stat-val" id="rp-vencidos">0</div><div class="stat-lbl">Vencidos</div></div>
        <div class="stat-card yellow"><div class="stat-val" id="rp-proximos">0</div><div class="stat-lbl">Próximos</div></div>
        <div class="stat-card green"><div class="stat-val" id="rp-ok">0</div><div class="stat-lbl">OK</div></div>
      </div>
      <div style="display:flex;gap:10px;margin-bottom:20px;flex-wrap:wrap;">
        <button class="btn-primary" onclick="exportCSV()">&#128196; Exportar CSV</button>
        <button class="btn-secondary" onclick="exportPDF()">&#128203; Imprimir / PDF</button>
      </div>
      <div class="section-title">Equipos sin intervención registrada</div>
      <div class="table-wrap" id="rp-sin-tabla"></div>
    </div>

    <!-- AREAS -->
    <div class="page" id="page-areas">
      <div style="display:flex;align-items:center;gap:10px;margin-bottom:20px;">
        <div class="section-title" style="margin-bottom:0;">&#127970; Gestión de Áreas</div>
        <button class="btn-primary" style="font-size:12px;padding:5px 14px;margin-left:auto;" onclick="openAreaModal()">+ Nueva Área</button>
      </div>
      <div class="areas-grid" id="areas-grid"></div>
    </div>

    <!-- TECNICOS -->
    <div class="page" id="page-tecnicos">
      <div style="display:flex;align-items:center;gap:10px;margin-bottom:20px;">
        <div class="section-title" style="margin-bottom:0;">&#128100; Técnicos</div>
      </div>
      <div class="config-section">
        <h3>&#128100; Agregar Técnico</h3>
        <p style="font-size:12px;color:var(--td);margin-bottom:12px;">Gestiona el personal que realiza las intervenciones.</p>
        <div class="tec-add" style="display:flex;gap:8px;margin-bottom:14px;">
          <input type="text" class="form-control" id="tec-nombre" placeholder="Nombre completo" style="flex:2;">
          <input type="text" class="form-control" id="tec-cargo" placeholder="Cargo (ej: Técnico, Supervisor...)" style="flex:1;">
          <button class="btn-primary" onclick="agregarTecnico()" style="white-space:nowrap;">+ Agregar</button>
        </div>
        <div id="tec-lista"></div>
      </div>
    </div>

    <div class="page" id="page-accesos">
      <div class="config-section">
        <h3>&#128065; Simulador de vista</h3>
        <p style="font-size:12px;color:var(--td);margin-bottom:12px;">Mira la app tal como la ve un cargo (o el usuario Demo). Es solo para ver: en la simulación no se guardan cambios.</p>
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
          <select class="filt" id="sim-sel" style="max-width:260px;"></select>
          <button class="btn-primary" onclick="simularVista()">Ver como</button>
        </div>
      </div>
      <div class="config-section">
        <h3>&#128273; Usuarios</h3>
        <p style="font-size:12px;color:var(--td);margin-bottom:12px;">Aprueba las solicitudes y vincula cada usuario con su técnico. El acceso depende del cargo de ese técnico.</p>
        <div id="acc-online" style="margin-bottom:14px;"></div>
        <div id="acc-usuarios"></div>
      </div>
      <div class="config-section">
        <h3>&#128274; Permisos por cargo</h3>
        <p style="font-size:12px;color:var(--td);margin-bottom:12px;">Para cada cargo elige qué secciones puede ver o editar. Los cargos salen de la lista de Técnicos.</p>
        <div id="acc-permisos" style="overflow-x:auto;"></div>
      </div>
    </div>

    <!-- CONFIG -->
    <div class="page" id="page-config">
      <div class="config-section">
        <h3>&#127970; Información de la Empresa</h3>
        <div class="form-row">
          <div class="form-group">
            <label>Nombre de la empresa</label>
            <input type="text" class="form-control" id="cfg-empresa" placeholder="Nombre de la planta...">
          </div>
          <div class="form-group">
            <label>Año del plan</label>
            <input type="text" class="form-control" id="cfg-year" value="2026" readonly title="Se actualiza solo con el año actual">
          </div>
        </div>
        <button class="btn-primary" onclick="guardarConfig()">&#128190; Guardar</button>
      </div>
      <div class="config-section">
        <h3>&#128190; Datos y Respaldo</h3>
        <p style="font-size:12px;color:var(--td);margin-bottom:12px;">Exporta todos los datos de la app o impórtalos desde un respaldo.</p>
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <button class="btn-secondary" onclick="exportarDatos()">&#128229; Exportar datos (JSON)</button>
          <button class="btn-secondary" onclick="document.getElementById('import-file').click()">&#128228; Importar datos</button>
          <input type="file" id="import-file" accept=".json" style="display:none" onchange="importarDatos(this)">
        </div>
      </div>
    </div>

  </div><!-- /content -->
</div><!-- /main -->
</div><!-- /app -->

<!-- LOGIN -->
<div class="login-overlay" id="login-overlay">
  <div class="login-box">
    <img src="data:image/png;base64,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" class="login-logo" alt="Logo Mantenimiento">
    <div class="login-title">Mantenimiento Preventivo</div>
    <div class="login-year" id="login-year">2026</div>
    <div class="login-empresa" id="login-empresa">Planta de Beneficio</div>
    <div class="login-card">
      <div class="form-group">
        <label>Usuario</label>
        <input type="text" id="login-user" placeholder="Usuario" autocomplete="off">
      </div>
      <div class="form-group">
        <label>Contraseña</label>
        <input type="password" id="login-pass" placeholder="Contraseña" onkeydown="if(event.key==='Enter')doLogin()">
      </div>
      <button class="login-btn" onclick="doLogin()">🔐 Ingresar</button>
      <div class="login-error" id="login-error"></div>
      <div style="text-align:center;margin-top:12px;"><a href="#" onclick="mostrarRegistro(true);return false;" style="font-size:12px;color:#3b82f6;text-decoration:none;font-weight:600;">Crear cuenta</a></div>
    </div>
    <div class="login-card" id="reg-card" style="display:none;">
      <div style="font-size:13px;font-weight:700;color:#e8edf8;margin-bottom:12px;">Solicitar acceso</div>
      <div class="form-group"><label>Usuario</label><input type="text" id="reg-user" placeholder="Ej: jperez" autocomplete="off"></div>
      <div class="form-group"><label>Contraseña</label><input type="password" id="reg-pass" placeholder="Mínimo 6 caracteres"></div>
      <div class="form-group"><label>Repetir contraseña</label><input type="password" id="reg-pass2" placeholder="Repite la contraseña" onkeydown="if(event.key==='Enter')enviarRegistro()"></div>
      <button class="login-btn" onclick="enviarRegistro()">Enviar solicitud</button>
      <div class="login-error" id="reg-msg"></div>
      <div style="text-align:center;margin-top:12px;"><a href="#" onclick="mostrarRegistro(false);return false;" style="font-size:12px;color:#3b82f6;text-decoration:none;font-weight:600;">Volver a ingresar</a></div>
    </div>
    <div class="login-footer">
      <p>Desarrollado por</p>
      <span>Miguel Gutiérrez</span>
      <p style="margin-top:6px;"><a href="https://creacionproyectosia.com" target="_blank" rel="noopener" style="font-size:11px;color:#3b82f6;text-decoration:none;font-weight:600;">creacionproyectosia.com</a></p>
    </div>
  </div>
</div>

<!-- MODAL DETALLE EQUIPO -->
<div class="modal-overlay" id="hv-overlay" style="z-index:2000;" onclick="if(event.target===this)cerrarHV()">
  <div class="modal">
    <div class="modal-header">
      <div class="modal-title"><h3 id="hv-title">Hoja de vida</h3><p id="hv-sub"></p></div>
      <button class="modal-close" onclick="cerrarHV()">&#10005;</button>
    </div>
    <div class="modal-body" id="hv-body"></div>
  </div>
</div>
<input type="file" id="hv-file" accept=".xlsx" style="display:none" onchange="subirHV(this)">
<div class="modal-overlay" id="modal-overlay" onclick="closeModal(event)">
  <div class="modal">
    <div class="modal-header">
      <div class="modal-title">
        <h3 id="modal-title">Equipo</h3>
        <p id="modal-code"></p>
      </div>
      <button class="modal-close" onclick="closeModal()">&#10005;</button>
    </div>
    <div class="modal-body" id="modal-body"></div>
  </div>
</div>

<!-- MODAL EQUIPO CRUD -->
<div class="modal-overlay" id="eq-modal-overlay">
  <div class="modal" style="width:680px;">
    <div class="modal-header">
      <div class="modal-title">
        <h3 id="eq-modal-title">Nuevo Equipo</h3>
        <p id="eq-modal-sub">Completa los datos del equipo</p>
      </div>
      <button class="modal-close" onclick="closeEqModal()">&#10005;</button>
    </div>
    <div class="modal-body">
      <div class="form-row">
        <div class="form-group" style="grid-column:1/-1;">
          <label>Descripción del equipo *</label>
          <input type="text" class="form-control" id="eq-desc" placeholder="Nombre completo del equipo...">
        </div>
      </div>
      <div class="form-row">
        <div class="form-group">
          <label>Código</label>
          <input type="text" class="form-control" id="eq-codigo" placeholder="LI-BOM-01">
        </div>
        <div class="form-group">
          <label>Categoría *</label>
          <select class="form-control" id="eq-cat">
            <option value="ALTO">ALTO — Impacto crítico</option>
            <option value="MEDIO">MEDIO — Impacto moderado</option>
            <option value="BAJO">BAJO — Impacto leve</option>
          </select>
        </div>
      </div>
      <div class="form-group" style="margin-bottom:14px;">
        <label>Área *</label>
        <select class="form-control" id="eq-area-sel"></select>
      </div>
      <div style="font-size:11px;font-weight:600;color:var(--td);text-transform:uppercase;letter-spacing:.5px;margin-bottom:8px;">Plan de mantenimiento</div>
      <div class="freq-list" id="eq-freq-list"></div>
      <button class="add-freq-btn" onclick="addFreqRow()">+ Agregar frecuencia</button>
      <input type="hidden" id="eq-edit-id" value="">
      <div style="display:flex;gap:8px;margin-top:16px;">
        <button class="btn-primary" onclick="guardarEquipo()">&#128190; Guardar Equipo</button>
        <button class="btn-secondary" onclick="closeEqModal()">Cancelar</button>
        <button class="btn-danger" id="eq-delete-btn" style="margin-left:auto;display:none;" onclick="eliminarEquipo()">&#128465; Eliminar</button>
      </div>
    </div>
  </div>
</div>

<!-- MODAL ACTIVIDAD -->
<div class="modal-overlay" id="act-modal-overlay">
  <div class="modal" style="width:720px;">
    <div class="modal-header">
      <div class="modal-title"><h3 id="act-modal-title">Nueva actividad</h3><p>Programación y ejecución de la actividad</p></div>
      <button class="modal-close" onclick="closeActModal()">&#10005;</button>
    </div>
    <div class="modal-body">
      <input type="hidden" id="act-id"><input type="hidden" id="act-origen">
      <div class="form-row">
        <div class="form-group"><label>Fecha programada *</label><input type="date" class="form-control" id="act-f-fecha"></div>
        <div class="form-group"><label>Fecha de ejecución</label><input type="date" class="form-control" id="act-f-ejec"></div>
      </div>
      <div class="form-group" style="margin-bottom:14px;"><label>Equipo o dependencia *</label><input type="text" class="form-control" id="act-f-equipo" placeholder="Equipo o dependencia..."></div>
      <div class="form-group" style="margin-bottom:14px;"><label>Actividad *</label><textarea class="form-control" id="act-f-actividad" rows="3" placeholder="Descripción de la actividad..."></textarea></div>
      <div class="form-row">
        <div class="form-group"><label>Área</label><select class="form-control" id="act-f-area"><option>BENEFICIO</option><option>CORRALES</option><option>DESPOSTE</option><option>AMBIENTAL</option><option>LOGISTICA</option><option>ADMINISTRATIVO</option><option>OTRO</option></select></div>
        <div class="form-group"><label>Clasificación</label><select class="form-control" id="act-f-clas"><option value="">--</option><option>PREVENTIVO</option><option>MANTENIMIENTO</option><option>GLPI</option><option>PLAN DE ACCION</option></select></div>
      </div>
      <div class="form-row">
        <div class="form-group"><label>Criticidad</label><select class="form-control" id="act-f-crit"><option value="">--</option><option>ALTA</option><option>MEDIA</option><option>BAJA</option><option>PDTE RECURSO</option></select></div>
        <div class="form-group"><label>RIME (4 a 10)</label><select class="form-control" id="act-f-rime"><option value="">--</option><option>4</option><option>5</option><option>6</option><option>7</option><option>8</option><option>9</option><option>10</option></select></div>
      </div>
      <div class="form-row">
        <div class="form-group"><label>Especialidad</label><select class="form-control" id="act-f-esp"><option value="">--</option><option>ELECTROMECANICO</option><option>ELECTRICO</option><option>METALMECANICO</option><option>LOCATIVO</option><option>REFRIGERACION</option><option>EXTERNO</option></select></div>
        <div class="form-group"><label>Responsable(s)</label><div id="act-resp-chips" style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:6px;"></div><div style="display:flex;gap:6px;"><select class="form-control" id="act-resp-sel"></select><button type="button" class="btn-secondary" style="white-space:nowrap;" onclick="addResp()">+ Agregar</button></div><input type="hidden" id="act-f-resp"></div>
      </div>
      <div class="form-row">
        <div class="form-group"><label>Supervisor</label><select class="form-control" id="act-f-sup"></select></div>
        <div class="form-group"><label>Observaciones</label><input type="text" class="form-control" id="act-f-obs" placeholder="Observaciones..."></div>
      </div>
      <datalist id="act-dl-resp"></datalist>
      <div class="modal-footer-row" style="display:flex;gap:8px;margin-top:6px;">
        <button class="btn-primary" onclick="guardarActividad()">&#128190; Guardar</button>
        <button class="btn-secondary" onclick="closeActModal()">Cancelar</button>
        <button class="btn-danger" id="act-delete-btn" style="margin-left:auto;display:none;" onclick="eliminarActividad()">&#128465; Eliminar</button>
      </div>
    </div>
  </div>
</div>

<!-- MODAL AREA CRUD -->
<div class="modal-overlay" id="area-modal-overlay" onclick="closeAreaModal(event)">
  <div class="modal" style="width:460px;">
    <div class="modal-header">
      <div class="modal-title"><h3 id="area-modal-title">Nueva Área</h3></div>
      <button class="modal-close" onclick="closeAreaModal()">&#10005;</button>
    </div>
    <div class="modal-body">
      <div class="form-group" style="margin-bottom:14px;">
        <label>Nombre del área *</label>
        <input type="text" class="form-control" id="area-nombre" placeholder="Ej: Sala de Proceso">
      </div>
      <div class="form-row">
        <div class="form-group">
          <label>Ícono (emoji)</label>
          <input type="text" class="form-control" id="area-icono" placeholder="🏭" maxlength="4">
        </div>
        <div class="form-group">
          <label>Color</label>
          <input type="color" class="form-control" id="area-color" value="#3b82f6" style="padding:4px;height:38px;">
        </div>
      </div>
      <input type="hidden" id="area-edit-id" value="">
      <div style="display:flex;gap:8px;margin-top:16px;">
        <button class="btn-primary" onclick="guardarArea()">&#128190; Guardar</button>
        <button class="btn-secondary" onclick="closeAreaModal()">Cancelar</button>
        <button class="btn-danger" id="area-delete-btn" style="margin-left:auto;display:none;" onclick="eliminarArea()">&#128465; Eliminar</button>
      </div>
    </div>
  </div>
</div>

<!-- MODAL EDITAR REGISTRO -->
<div class="modal-overlay" id="reg-edit-overlay" onclick="closeRegEdit(event)">
  <div class="modal" style="width:520px;">
    <div class="modal-header">
      <div class="modal-title"><h3>✏️ Editar Registro</h3></div>
      <button class="modal-close" onclick="closeRegEdit()">&#10005;</button>
    </div>
    <div class="modal-body">
      <input type="hidden" id="reg-edit-id">
      <div class="form-row">
        <div class="form-group">
          <label>Fecha *</label>
          <input type="date" class="form-control" id="reg-edit-fecha">
        </div>
        <div class="form-group">
          <label>Frecuencia *</label>
          <select class="form-control" id="reg-edit-freq">
            <option value="MENSUAL">Mensual</option>
            <option value="BIMENSUAL">Bimensual</option>
            <option value="TRIMESTRAL">Trimestral</option>
            <option value="CUATRIMESTRAL">Cuatrimestral</option>
            <option value="SEMESTRAL">Semestral</option>
            <option value="ANUAL">Anual</option>
            <option value="BIANUAL">Bianual</option>
          </select>
        </div>
      </div>
      <div class="form-row">
        <div class="form-group">
          <label>Técnico</label>
          <input type="text" class="form-control" id="reg-edit-tecnico" placeholder="Nombre del técnico">
        </div>
        <div class="form-group">
          <label>Observaciones</label>
          <input type="text" class="form-control" id="reg-edit-obs" placeholder="Descripción del trabajo...">
        </div>
      </div>
      <div style="display:flex;gap:8px;margin-top:8px;">
        <button class="btn-primary" onclick="guardarEditReg()">&#128190; Guardar</button>
        <button class="btn-secondary" onclick="closeRegEdit()">Cancelar</button>
        <button class="btn-danger" style="margin-left:auto;" onclick="eliminarRegistro()">&#128465; Eliminar</button>
      </div>
    </div>
  </div>
</div>

<!-- MODAL FOTO VIEWER -->
<div class="modal-overlay" id="foto-modal-overlay" onclick="closeFotoModal(event)" style="z-index:2000;">
  <div style="max-width:90vw;max-height:90vh;position:relative;">
    <button class="modal-close" onclick="closeFotoModal()" style="position:absolute;top:-30px;right:0;color:#fff;font-size:24px;">&#10005;</button>
    <img id="foto-modal-img" style="max-width:90vw;max-height:85vh;border-radius:8px;" src="">
  </div>
</div>


<script>
const LB_DATA = [{"id":1,"categoria":"ALTO","descripcion":"AFILADOR DE CUCHILLAS JARVIS 102901 115 V [LI-AFI-01]","codigo":"LI-AFI-01","intervenciones":[{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-01-25"}]},{"id":2,"categoria":"ALTO","descripcion":"BOMBA MULTIETAPAS VSE 5 16-50 BARNES [LI-BOM-05]","codigo":"LI-BOM-05","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-02-24"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2026-02-26"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2024-06-05"}]},{"id":3,"categoria":"ALTO","descripcion":"BOMBA SANGRE NEUMATICA 002 HUSKY [LI-BOM-04]","codigo":"LI-BOM-04","intervenciones":[{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-03-12"}]},{"id":4,"categoria":"ALTO","descripcion":"CAJON DE NOQUEO MIXTO BOX GS INGENIERIA [LI-NOQ-01]","codigo":"LI-NOQ-01","intervenciones":[]},{"id":5,"categoria":"ALTO","descripcion":"CALDERA 1 TERMO VAPOR 005-12 / 150 BHP [LI-CAL-01]","codigo":"LI-CAL-01","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2026-04-02"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-06-09"}]},{"id":6,"categoria":"ALTO","descripcion":"COMPRESOR KAESER 1 AS20 125 PSI [LI-COM-01]","codigo":"LI-COM-01","intervenciones":[{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-04-15"}]},{"id":7,"categoria":"ALTO","descripcion":"COMPRESOR KAESER 2 AS20 125 PSI [LI-COM-02]","codigo":"LI-COM-02","intervenciones":[{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-04-15"}]},{"id":8,"categoria":"ALTO","descripcion":"COMPRESOR Y SECADOR KAESER SMT10 T [LI-COM-04]","codigo":"LI-COM-04","intervenciones":[{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-02-25"}]},{"id":9,"categoria":"ALTO","descripcion":"CORTA PATAS 1 JARVIS 102879 [LI-COP-01]","codigo":"LI-COP-01","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-10-03"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-10-03"}]},{"id":10,"categoria":"ALTO","descripcion":"CORTA PATAS 2 JARVIS 102877 [LI-COP-02]","codigo":"LI-COP-02","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-10-04"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2024-10-04"}]},{"id":11,"categoria":"ALTO","descripcion":"CUCHILLO NEUMATICO 10 JARVIS 161984 [LI-CUN-10]","codigo":"LI-CUN-10","intervenciones":[{"frecuencia":"MENSUAL","dias_ciclo":30,"ultima_fecha":"2026-05-13"},{"frecuencia":"BIMENSUAL","dias_ciclo":60,"ultima_fecha":"2026-03-07"}]},{"id":12,"categoria":"ALTO","descripcion":"CUCHILLO NEUMATICO 9 JARVIS 161947 [LI-CUN-09]","codigo":"LI-CUN-09","intervenciones":[{"frecuencia":"MENSUAL","dias_ciclo":30,"ultima_fecha":"2026-05-13"},{"frecuencia":"BIMENSUAL","dias_ciclo":60,"ultima_fecha":"2026-03-16"}]},{"id":13,"categoria":"ALTO","descripcion":"DESCENSOR DE CABEZAS [LI-DEC-01]","codigo":"LI-DEC-01","intervenciones":[{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-02-03"}]},{"id":14,"categoria":"ALTO","descripcion":"DESCENSOR DE GRILLETES 1 [LI-DEC-02]","codigo":"LI-DEC-02","intervenciones":[{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-04-02"}]},{"id":15,"categoria":"ALTO","descripcion":"DESCORNADORA JARVIS [LI-DES-01]","codigo":"LI-DES-01","intervenciones":[{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-11-18"}]},{"id":16,"categoria":"ALTO","descripcion":"DESOLLADORA [LI-MDE-01]","codigo":"LI-MDE-01","intervenciones":[{"frecuencia":"MENSUAL","dias_ciclo":30,"ultima_fecha":"2026-05-22"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2026-01-24"},{"frecuencia":"BIANUAL","dias_ciclo":730,"ultima_fecha":"2026-04-04"},{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2025-08-25"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-11-19"}]},{"id":17,"categoria":"ALTO","descripcion":"DESPERNANCADOR [B2SCA-DES-01]","codigo":"B2SCA-DES-01","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-01-01"}]},{"id":18,"categoria":"ALTO","descripcion":"DESPEZUNADORA ELECTRICA ASERAGRO [DS-DES-03]","codigo":"DS-DES-03","intervenciones":[{"frecuencia":"BIMENSUAL","dias_ciclo":60,"ultima_fecha":"2025-04-01"},{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2025-04-01"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-04-01"},{"frecuencia":"BIANUAL","dias_ciclo":730,"ultima_fecha":"2025-04-01"}]},{"id":19,"categoria":"ALTO","descripcion":"DIFERENCIAL ELECTRICA DE CONTINGENCIA 2 TON [LI-DIF-03]","codigo":"LI-DIF-03","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-02-01"}]},{"id":20,"categoria":"ALTO","descripcion":"ELEVADOR DE POLEAS PLATAFORMA 01 [LI-ELP-01]","codigo":"LI-ELP-01","intervenciones":[{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2013-01-01"},{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-04-22"}]},{"id":21,"categoria":"ALTO","descripcion":"ELEVADOR DE POLEAS PLATAFORMA 02 [LI-ELP-02]","codigo":"LI-ELP-02","intervenciones":[{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2013-01-01"},{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-04-23"}]},{"id":22,"categoria":"ALTO","descripcion":"FRENOS AUTOMATICOS DE RIEL [FA-LBE-01]","codigo":"FA-LBE-01","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2025-12-23"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-09-24"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-05-09"}]},{"id":23,"categoria":"ALTO","descripcion":"INTERCAMBIADOR DE CALOR 02 ALFA LAVAL [LI-INT-02]","codigo":"LI-INT-02","intervenciones":[{"frecuencia":"BIANUAL","dias_ciclo":730,"ultima_fecha":"2026-05-17"}]},{"id":24,"categoria":"ALTO","descripcion":"IZADO DE BOVINOS MOTOREDUCTOR SEW 9.2 KW [LI-IZA-01]","codigo":"LI-IZA-01","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-04-22"},{"frecuencia":"BIANUAL","dias_ciclo":730,"ultima_fecha":"2013-01-01"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-04-02"}]},{"id":25,"categoria":"ALTO","descripcion":"IZADO EMERGENCIA [EM-IZA-01]","codigo":"EM-IZA-01","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-24"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-03-24"}]},{"id":26,"categoria":"ALTO","descripcion":"MAQUINA CORTA CABEZAS [LI-CAB-01]","codigo":"LI-CAB-01","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2025-06-10"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2026-03-18"}]},{"id":27,"categoria":"ALTO","descripcion":"MAQUINA LAVA LIBROS 02 CUAJOS ASERAGRO [VB-MLV-05]","codigo":"VB-MLV-05","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-04-17"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-04-03"}]},{"id":28,"categoria":"ALTO","descripcion":"MAQUINA LAVA LIBROS 01 FRINOX [VB-MLV-02]","codigo":"VB-MLV-02","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-04-17"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-04-03"}]},{"id":29,"categoria":"ALTO","descripcion":"MAQUINA LAVA OREJAS GUALDRON [VB-MLV-03]","codigo":"VB-MLV-03","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2025-06-06"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-04-06"}]},{"id":30,"categoria":"ALTO","descripcion":"MAQUINA LAVAPANZAS 01 FRINOX [VB-MLV-01]","codigo":"VB-MLV-01","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-04-17"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-04-03"}]},{"id":31,"categoria":"ALTO","descripcion":"MAQUINA LAVAPANZAS 02 FRIGOTEC [VB-MLV-04]","codigo":"VB-MLV-04","intervenciones":[]},{"id":32,"categoria":"ALTO","descripcion":"MULTIPLICADOR BOOSTER REGULADOR SMC 230PSI [LI-MUL-02]","codigo":"LI-MUL-02","intervenciones":[{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2024-07-04"}]},{"id":33,"categoria":"ALTO","descripcion":"PELADORA DE PATAS 1 FROGOTEC [PA-PEL-01]","codigo":"PA-PEL-01","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-04-17"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-04-03"}]},{"id":34,"categoria":"ALTO","descripcion":"PELADORA DE PATAS 3 FRIGOTEC [PA-PEL-03]","codigo":"PA-PEL-03","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2026-04-02"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-04-02"}]},{"id":35,"categoria":"ALTO","descripcion":"PISTOLA ATURDIDORA 01 ACCLES Y SHELVOKE [LI-PIA-01]","codigo":"LI-PIA-01","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-06-01"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2026-06-01"}]},{"id":36,"categoria":"ALTO","descripcion":"PISTOLA ATURDIDORA CORRALES ACCLES Y SHELVOKE [CO-PIA-02]","codigo":"CO-PIA-02","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-26"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2026-03-26"}]},{"id":37,"categoria":"ALTO","descripcion":"PISTOLA DE NOQUEO 002 JARVIS USSS-1 [LI-PIS-04]","codigo":"LI-PIS-04","intervenciones":[{"frecuencia":"MENSUAL","dias_ciclo":30,"ultima_fecha":"2026-05-17"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-08-22"}]},{"id":38,"categoria":"ALTO","descripcion":"PLANTA ELECTRICA DE EMERGENCIA 1 DAEWOO 750KVA [SU-PDE-01]","codigo":"SU-PDE-01","intervenciones":[]},{"id":39,"categoria":"ALTO","descripcion":"PLATAFORMA EMERGENCIA 01 SIERRA CANAL [EM-PLA-01]","codigo":"EM-PLA-01","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-01-10"},{"frecuencia":"BIANUAL","dias_ciclo":730,"ultima_fecha":"2025-03-10"}]},{"id":40,"categoria":"ALTO","descripcion":"PLATAFORMA EMERGENCIA 02 SIERRA PECHO [EM-PLA-02]","codigo":"EM-PLA-02","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-20"},{"frecuencia":"BIANUAL","dias_ciclo":730,"ultima_fecha":"2026-03-20"}]},{"id":41,"categoria":"ALTO","descripcion":"PLATAFORMA NO.04 CUCHILLOS NEUMATICOS [LI-PLA-04]","codigo":"LI-PLA-04","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-01"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-02-02"},{"frecuencia":"BIANUAL","dias_ciclo":730,"ultima_fecha":"2013-01-01"}]},{"id":42,"categoria":"ALTO","descripcion":"PLATAFORMA NO.05 LA VUELTA [LI-PLA-05]","codigo":"LI-PLA-05","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-01"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-02-02"},{"frecuencia":"BIANUAL","dias_ciclo":730,"ultima_fecha":"2013-01-01"}]},{"id":43,"categoria":"ALTO","descripcion":"PLATAFORMA NO.06 ANUDADO O MARCACION DE CANALES [LI-PLA-06]","codigo":"LI-PLA-06","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-01"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-02-02"},{"frecuencia":"BIANUAL","dias_ciclo":730,"ultima_fecha":"2013-01-01"}]},{"id":44,"categoria":"ALTO","descripcion":"PLATAFORMA NO.08-01 DESOLLADORA [LI-PLA-08]","codigo":"LI-PLA-08","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-01"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-02-02"},{"frecuencia":"BIANUAL","dias_ciclo":730,"ultima_fecha":"2013-01-01"}]},{"id":45,"categoria":"ALTO","descripcion":"PLATAFORMA NO.08-02 DESOLLADORA [LI-PLA-08B]","codigo":"LI-PLA-08B","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-01"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-02-02"},{"frecuencia":"BIANUAL","dias_ciclo":730,"ultima_fecha":"2013-01-01"}]},{"id":46,"categoria":"ALTO","descripcion":"PLATAFORMA NO.09 SIERRA PECHO [LI-PLA-09]","codigo":"LI-PLA-09","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-01"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-02-02"},{"frecuencia":"BIANUAL","dias_ciclo":730,"ultima_fecha":"2013-01-01"}]},{"id":47,"categoria":"ALTO","descripcion":"PLATAFORMA NO.10 VISCERAS BLANCAS [LI-PLA-10]","codigo":"LI-PLA-10","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-01"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-02-02"},{"frecuencia":"BIANUAL","dias_ciclo":730,"ultima_fecha":"2013-01-01"}]},{"id":48,"categoria":"ALTO","descripcion":"PLATAFORMA NO.11 INSPECCION DE CALCULO [LI-PLA-11]","codigo":"LI-PLA-11","intervenciones":[]},{"id":49,"categoria":"ALTO","descripcion":"PLATAFORMA NO.12 VISCERAS ROJAS [LI-PLA-12]","codigo":"LI-PLA-12","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-01"},{"frecuencia":"BIANUAL","dias_ciclo":730,"ultima_fecha":"2013-01-01"}]},{"id":50,"categoria":"ALTO","descripcion":"PLATAFORMA NO.13 SIERRA CANAL [LI-PLA-13]","codigo":"LI-PLA-13","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-01"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-02-02"},{"frecuencia":"BIANUAL","dias_ciclo":730,"ultima_fecha":"2013-01-01"}]},{"id":51,"categoria":"ALTO","descripcion":"POLIPASTO LAVADO DE POLEAS KAIXUN [LI-PLP-02]","codigo":"LI-PLP-02","intervenciones":[{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-10-10"}]},{"id":52,"categoria":"ALTO","descripcion":"POLIPASTO PATAS BISONTE 500/1000KG [PA-PLP-04]","codigo":"PA-PLP-04","intervenciones":[{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-05-28"}]},{"id":53,"categoria":"ALTO","descripcion":"POLIPASTO RECIBO EMERGENCIA BISONTE [EM-PLP-02]","codigo":"EM-PLP-02","intervenciones":[]},{"id":54,"categoria":"ALTO","descripcion":"SECADORA DE AIRE COMPRIMIDO KAESER [LI-SAC-01]","codigo":"LI-SAC-01","intervenciones":[{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-04-15"}]},{"id":55,"categoria":"ALTO","descripcion":"SECADORA INDUSTRIAL BYC TECHNOLOGIES [LI-SEC-01]","codigo":"LI-SEC-01","intervenciones":[{"frecuencia":"BIMENSUAL","dias_ciclo":60,"ultima_fecha":"2026-04-01"},{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-04-01"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-04-29"}]},{"id":56,"categoria":"ALTO","descripcion":"SECADORA INDUSTRIAL DANUBE [LI-SEC-02]","codigo":"LI-SEC-02","intervenciones":[{"frecuencia":"BIMENSUAL","dias_ciclo":60,"ultima_fecha":"2025-01-01"},{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2025-01-01"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-01-01"}]},{"id":57,"categoria":"ALTO","descripcion":"SIERRA DE CANALES 001 JARVIS 121203 [LI-SIE-04]","codigo":"LI-SIE-04","intervenciones":[{"frecuencia":"MENSUAL","dias_ciclo":30,"ultima_fecha":"2026-05-20"},{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-05-20"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2026-03-11"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-05-20"}]},{"id":58,"categoria":"ALTO","descripcion":"SIERRA PECHO 001 JARVIS 102712 [LI-SIE-03]","codigo":"LI-SIE-03","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2025-12-12"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-12-12"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-12-12"}]},{"id":59,"categoria":"ALTO","descripcion":"SIERRA PECHO 4 KENTMASTER 11041 [EM-SIE-01]","codigo":"EM-SIE-01","intervenciones":[{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-12-01"}]},{"id":60,"categoria":"ALTO","descripcion":"TANQUE CANON CONTENIDO RUMINAL 1 [VB-TAN-01]","codigo":"VB-TAN-01","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2024-01-01"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2024-01-01"}]},{"id":61,"categoria":"ALTO","descripcion":"TANQUE CANON CONTENIDO RUMINAL 2 [VB-TAN-02]","codigo":"VB-TAN-02","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2024-01-01"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2024-01-01"}]},{"id":62,"categoria":"ALTO","descripcion":"TANQUE CANON PIELES [LI-TPI-01]","codigo":"LI-TPI-01","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-04-26"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-04-26"}]},{"id":63,"categoria":"ALTO","descripcion":"TRANSFERENCIA MECANICA 1 MOTOREDUCTOR SEW-EURODRIVE [LI-TRA-01]","codigo":"LI-TRA-01","intervenciones":[{"frecuencia":"MENSUAL","dias_ciclo":30,"ultima_fecha":"2026-05-22"},{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-02-24"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2013-01-01"}]},{"id":64,"categoria":"ALTO","descripcion":"TRANSFERENCIA MECANICA 2 MOTOREDUCTOR SEW-EURODRIVE [LI-TRA-02]","codigo":"LI-TRA-02","intervenciones":[{"frecuencia":"MENSUAL","dias_ciclo":30,"ultima_fecha":"2026-05-22"},{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-02-24"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2013-01-01"}]},{"id":65,"categoria":"ALTO","descripcion":"UNIDAD POTENCIA 1 HIDRAULICA DESOLLADO [LI-UPO-01]","codigo":"LI-UPO-01","intervenciones":[{"frecuencia":"CUATRIMESTRAL","dias_ciclo":120,"ultima_fecha":"2026-04-08"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2026-04-08"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-04-08"}]},{"id":66,"categoria":"ALTO","descripcion":"UNIDAD POTENCIA 2 HIDRAULICA TIJERAS CORTAPATAS [LI-UPO-02]","codigo":"LI-UPO-02","intervenciones":[{"frecuencia":"CUATRIMESTRAL","dias_ciclo":120,"ultima_fecha":"2025-12-22"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-12-10"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-12-23"}]},{"id":67,"categoria":"ALTO","descripcion":"UNIDAD POTENCIA 3 HIDRAULICA DESCORNADORA [LI-UPO-03]","codigo":"LI-UPO-03","intervenciones":[{"frecuencia":"CUATRIMESTRAL","dias_ciclo":120,"ultima_fecha":"2026-02-17"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2026-02-17"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-02-17"}]},{"id":68,"categoria":"ALTO","descripcion":"UNIDAD POTENCIA 5 HIDRAULICA MAQUINA CORTA CABEZAS [LI-UPO-05]","codigo":"LI-UPO-05","intervenciones":[{"frecuencia":"CUATRIMESTRAL","dias_ciclo":120,"ultima_fecha":"2025-11-23"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-11-26"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-11-23"}]},{"id":69,"categoria":"MEDIO","descripcion":"DESCORNADORA KENTMASTER 24243 [LI-DES-02]","codigo":"LI-DES-02","intervenciones":[]},{"id":70,"categoria":"MEDIO","descripcion":"ESMERIL DE AFILADO DEWALT 2 HP [LI-ESA-01]","codigo":"LI-ESA-01","intervenciones":[]},{"id":71,"categoria":"MEDIO","descripcion":"EXTRACTOR DE AIRE 1 AIRMAX 1.5 HP [LI-EXT-01]","codigo":"LI-EXT-01","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-06-27"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-02-22"},{"frecuencia":"BIANUAL","dias_ciclo":730,"ultima_fecha":"2023-04-27"}]},{"id":72,"categoria":"MEDIO","descripcion":"EXTRACTOR DE AIRE 10 DE PATAS AIRMAX [PA-EXT-10]","codigo":"PA-EXT-10","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-06-28"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-02-23"}]},{"id":73,"categoria":"MEDIO","descripcion":"EXTRACTOR DE AIRE 11 DE CABEZAS AIRMAX [CA-EXT-11]","codigo":"CA-EXT-11","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-06-29"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-02-24"}]},{"id":74,"categoria":"MEDIO","descripcion":"EXTRACTOR DE AIRE 12 VISERAS B. AIRMAX [VB-EXT-12]","codigo":"VB-EXT-12","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-06-30"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-02-25"}]},{"id":75,"categoria":"MEDIO","descripcion":"EXTRACTOR DE AIRE 13 VISERAS R. AIRMAX [VR-EXT-13]","codigo":"VR-EXT-13","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-07-01"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-02-26"}]},{"id":76,"categoria":"MEDIO","descripcion":"EXTRACTOR DE AIRE 14 PASILLO AIRMAX [VR-INY-14]","codigo":"VR-INY-14","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-07-02"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-02-27"}]},{"id":77,"categoria":"MEDIO","descripcion":"EXTRACTOR DE AIRE 15 VISCERAS BL. AIRMAX [VB-EXT-15]","codigo":"VB-EXT-15","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-07-03"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-02-28"}]},{"id":78,"categoria":"MEDIO","descripcion":"EXTRACTOR DE AIRE 2 AIRMAX 1.5 HP [LI-EXT-02]","codigo":"LI-EXT-02","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-07-04"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-01"}]},{"id":79,"categoria":"MEDIO","descripcion":"EXTRACTOR DE AIRE 3 AIRMAX 1.5 HP [LI-EXT-03]","codigo":"LI-EXT-03","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-07-05"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-02"}]},{"id":80,"categoria":"MEDIO","descripcion":"EXTRACTOR DE AIRE 4 AIRMAX 1.5 [LI-EXT-04]","codigo":"LI-EXT-04","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-07-06"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-03"}]},{"id":81,"categoria":"MEDIO","descripcion":"EXTRACTOR DE AIRE 5 LATERAL AIRMAX 1.5 [LI-EXT-05]","codigo":"LI-EXT-05","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-07-07"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-04"}]},{"id":82,"categoria":"MEDIO","descripcion":"EXTRACTOR DE AIRE 6 LATERAL AIRMAX 1.5 [LI-EXT-06]","codigo":"LI-EXT-06","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-07-08"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-05"}]},{"id":83,"categoria":"MEDIO","descripcion":"EXTRACTOR DE AIRE 7 SALON MULTIPLE AIRMAX [LI-EXT-07]","codigo":"LI-EXT-07","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-07-09"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-06"}]},{"id":84,"categoria":"MEDIO","descripcion":"EXTRACTOR DE AIRE 8 BANO HOMBRES AIRMAX [LI-EXT-08]","codigo":"LI-EXT-08","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-07-10"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-07"}]},{"id":85,"categoria":"MEDIO","descripcion":"EXTRACTOR DE AIRE 9 BANO MUJERES AIRMAX [LI-EXT-09]","codigo":"LI-EXT-09","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-07-11"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-08"}]},{"id":86,"categoria":"MEDIO","descripcion":"INYECTOR DE AIRE 1 FIN DE LINEA VAXA 3 HP [LI-INY-01]","codigo":"LI-INY-01","intervenciones":[{"frecuencia":"BIMENSUAL","dias_ciclo":60,"ultima_fecha":"2026-02-03"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-09"}]},{"id":87,"categoria":"MEDIO","descripcion":"INYECTOR DE AIRE 10 DE CABEZAS VAXA [CA-INY-10]","codigo":"CA-INY-10","intervenciones":[{"frecuencia":"BIMENSUAL","dias_ciclo":60,"ultima_fecha":"2026-02-04"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-10"}]},{"id":88,"categoria":"MEDIO","descripcion":"INYECTOR DE AIRE 11 VISERAS B. VAXA [VB-INY-11]","codigo":"VB-INY-11","intervenciones":[{"frecuencia":"BIMENSUAL","dias_ciclo":60,"ultima_fecha":"2026-02-05"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-11"}]},{"id":89,"categoria":"MEDIO","descripcion":"INYECTOR DE AIRE 12 VISERAS R. VAXA [VR-INY-12]","codigo":"VR-INY-12","intervenciones":[{"frecuencia":"BIMENSUAL","dias_ciclo":60,"ultima_fecha":"2026-02-06"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-12"}]},{"id":90,"categoria":"MEDIO","descripcion":"INYECTOR DE AIRE 2 FIN DE LINEA VAXA [LI-INY-02]","codigo":"LI-INY-02","intervenciones":[{"frecuencia":"BIMENSUAL","dias_ciclo":60,"ultima_fecha":"2026-02-07"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-13"}]},{"id":91,"categoria":"MEDIO","descripcion":"INYECTOR DE AIRE 3 FIN DE LINEA VAXA [LI-INY-03]","codigo":"LI-INY-03","intervenciones":[{"frecuencia":"BIMENSUAL","dias_ciclo":60,"ultima_fecha":"2026-02-08"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-14"}]},{"id":92,"categoria":"MEDIO","descripcion":"INYECTOR DE AIRE 4 FIN DE LINEA VAXA [LI-INY-04]","codigo":"LI-INY-04","intervenciones":[{"frecuencia":"BIMENSUAL","dias_ciclo":60,"ultima_fecha":"2026-02-09"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-15"}]},{"id":93,"categoria":"MEDIO","descripcion":"INYECTOR DE AIRE 5 LATERAL VAXA [LI-INY-05]","codigo":"LI-INY-05","intervenciones":[{"frecuencia":"BIMENSUAL","dias_ciclo":60,"ultima_fecha":"2026-02-10"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-16"}]},{"id":94,"categoria":"MEDIO","descripcion":"INYECTOR DE AIRE 6 LATERAL VAXA [LI-INY-06]","codigo":"LI-INY-06","intervenciones":[{"frecuencia":"BIMENSUAL","dias_ciclo":60,"ultima_fecha":"2026-02-11"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-17"}]},{"id":95,"categoria":"MEDIO","descripcion":"INYECTOR DE AIRE 7 VAXA [LI-INY-07]","codigo":"LI-INY-07","intervenciones":[{"frecuencia":"BIMENSUAL","dias_ciclo":60,"ultima_fecha":"2026-02-12"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-18"}]},{"id":96,"categoria":"MEDIO","descripcion":"INYECTOR DE AIRE 8 VAXA [LI-INY-08]","codigo":"LI-INY-08","intervenciones":[{"frecuencia":"BIMENSUAL","dias_ciclo":60,"ultima_fecha":"2026-02-13"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-19"}]},{"id":97,"categoria":"MEDIO","descripcion":"INYECTOR DE AIRE 9 DE PATAS VAXA [PA-INY-09]","codigo":"PA-INY-09","intervenciones":[{"frecuencia":"BIMENSUAL","dias_ciclo":60,"ultima_fecha":"2026-02-14"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-03-20"}]},{"id":98,"categoria":"BAJO","descripcion":"BOMBA CENTRIGUGA CALDERA 01 WEG [ZDC-BOM-01]","codigo":"ZDC-BOM-01","intervenciones":[{"frecuencia":"MENSUAL","dias_ciclo":30,"ultima_fecha":"2026-05-22"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-06-09"}]},{"id":99,"categoria":"BAJO","descripcion":"BOMBA CENTRIGUGA CALDERA 02 WEG [ZDC-BOM-02]","codigo":"ZDC-BOM-02","intervenciones":[{"frecuencia":"MENSUAL","dias_ciclo":30,"ultima_fecha":"2026-05-22"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-05-18"}]},{"id":100,"categoria":"BAJO","descripcion":"BOMBA SANGRE NEUMATICA 001 HUSKY [LI-BOM-02]","codigo":"LI-BOM-02","intervenciones":[{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-03-12"}]},{"id":101,"categoria":"BAJO","descripcion":"CALDERA 2 TERMO VAPOR 100 BHP [LI-CAL-02]","codigo":"LI-CAL-02","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2026-04-25"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-04-25"}]},{"id":102,"categoria":"BAJO","descripcion":"CORTA PATAS KENMASTER 24469 [LI-COP-04]","codigo":"LI-COP-04","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2026-01-22"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-01-22"}]},{"id":103,"categoria":"BAJO","descripcion":"CUCHILLO NEUMATICO 11 KENMASTER [LI-CUN-11]","codigo":"LI-CUN-11","intervenciones":[{"frecuencia":"BIMENSUAL","dias_ciclo":60,"ultima_fecha":"2026-03-06"}]},{"id":104,"categoria":"BAJO","descripcion":"CUCHILLO NEUMATICO 7 JARVIS [LI-CUN-07]","codigo":"LI-CUN-07","intervenciones":[{"frecuencia":"MENSUAL","dias_ciclo":30,"ultima_fecha":"2026-04-13"},{"frecuencia":"BIMENSUAL","dias_ciclo":60,"ultima_fecha":"2026-03-07"}]},{"id":105,"categoria":"BAJO","descripcion":"IZADO DE BOVINOS SEW 9.2 KW [LI-IZA-O2]","codigo":"LI-IZA-O2","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-04-22"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-04-02"}]},{"id":106,"categoria":"BAJO","descripcion":"LAVABOTAS 1 5 PUESTOS [LI-LVB-01]","codigo":"LI-LVB-01","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2024-04-22"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2024-04-02"}]},{"id":107,"categoria":"BAJO","descripcion":"LAVABOTAS 2 5 PUESTOS [VS-LVB-02]","codigo":"VS-LVB-02","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2024-04-22"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2024-04-02"}]},{"id":108,"categoria":"BAJO","descripcion":"LAVADORA INDUSTRIAL DANUBE 25 KG [LI-LAV-02]","codigo":"LI-LAV-02","intervenciones":[{"frecuencia":"MENSUAL","dias_ciclo":30,"ultima_fecha":"2026-01-01"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2026-01-01"}]},{"id":109,"categoria":"BAJO","descripcion":"PISTOLA ATURDIDORA 02 ACCLES Y SHELVOKE [LI-PIA-02]","codigo":"LI-PIA-02","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-04-06"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2026-01-06"}]},{"id":110,"categoria":"BAJO","descripcion":"PISTOLA DE NOQUEO 001 JARVIS USSS-1 [LI-PIS-01]","codigo":"LI-PIS-01","intervenciones":[{"frecuencia":"MENSUAL","dias_ciclo":30,"ultima_fecha":"2026-04-22"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2024-08-22"}]},{"id":111,"categoria":"BAJO","descripcion":"PISTOLA DE NOQUEO 003 JARVIS USSS-21 [LI-PIS-03]","codigo":"LI-PIS-03","intervenciones":[{"frecuencia":"MENSUAL","dias_ciclo":30,"ultima_fecha":"2026-03-23"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2023-08-23"}]},{"id":112,"categoria":"BAJO","descripcion":"PLATAFORMA NO.01 SANGRIA 6 PUESTOS [LI-PLA-01]","codigo":"LI-PLA-01","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-01"}]},{"id":113,"categoria":"BAJO","descripcion":"PLATAFORMA NO.02 PRIMERA PATA [LI-PLA-02]","codigo":"LI-PLA-02","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-02"}]},{"id":114,"categoria":"BAJO","descripcion":"PLATAFORMA NO.03 SEGUNDA PATA [LI-PLA-03]","codigo":"LI-PLA-03","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-03"}]},{"id":115,"categoria":"BAJO","descripcion":"PLATAFORMA NO.07 DESPEJE FIJA DE CADERA [LI-PLA-07]","codigo":"LI-PLA-07","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-04"}]},{"id":116,"categoria":"BAJO","descripcion":"PLATAFORMA NO.14 EXTRACCION MEDULAR [LI-PLA-14]","codigo":"LI-PLA-14","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-01"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-02-02"}]},{"id":117,"categoria":"BAJO","descripcion":"PLATAFORMA NO.15 INSPECCION VETERINARIA [LI-PLA-15]","codigo":"LI-PLA-15","intervenciones":[{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-03-24"},{"frecuencia":"BIANUAL","dias_ciclo":730,"ultima_fecha":"2026-03-24"}]},{"id":118,"categoria":"BAJO","descripcion":"PLATAFORMA NO.16 CONTROL CERO SUPERIOR [LI-PLA-16]","codigo":"LI-PLA-16","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-02"}]},{"id":119,"categoria":"BAJO","descripcion":"PLATAFORMA NO.17 CONTROL CERO INFERIOR [LI-PLA-17]","codigo":"LI-PLA-17","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-02"}]},{"id":120,"categoria":"BAJO","descripcion":"PLATAFORMA NO.18 DOBLE LAVADO SUPERIOR [LI-PLA-18]","codigo":"LI-PLA-18","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-01"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-02-02"}]},{"id":121,"categoria":"BAJO","descripcion":"PLATAFORMA NO.19 APLICACION ACIDO LACTICO [LI-PLA-19]","codigo":"LI-PLA-19","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-03-02"}]},{"id":122,"categoria":"BAJO","descripcion":"PLATAFORMA NO.20 DECOMISO [LI-PLA-20]","codigo":"LI-PLA-20","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2013-01-01"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2013-01-01"}]},{"id":123,"categoria":"BAJO","descripcion":"POLIPASTO PATAS KAIXUN 999 LB [PA-PLP-03]","codigo":"PA-PLP-03","intervenciones":[{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2024-01-25"}]},{"id":124,"categoria":"BAJO","descripcion":"POLIPASTO RECIBO EMERGENCIA KAIXUN [EM-PLP-01]","codigo":"EM-PLP-01","intervenciones":[{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2024-01-25"}]},{"id":125,"categoria":"BAJO","descripcion":"SECADOR BOTAS N0.01 [LI-SCB-01]","codigo":"LI-SCB-01","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2024-01-06"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2024-01-26"}]},{"id":126,"categoria":"BAJO","descripcion":"SECADOR BOTAS N0.02 [LI-SCB-02]","codigo":"LI-SCB-02","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2024-01-07"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2024-01-27"}]},{"id":127,"categoria":"BAJO","descripcion":"SECADOR BOTAS N0.03 [LI-SCB-03]","codigo":"LI-SCB-03","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2024-01-08"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2024-01-28"}]},{"id":128,"categoria":"BAJO","descripcion":"SECADOR BOTAS N0.04 [LI-SCB-04]","codigo":"LI-SCB-04","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2024-01-09"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2024-01-29"}]},{"id":129,"categoria":"BAJO","descripcion":"SECADOR BOTAS N0.05 [LI-SCB-05]","codigo":"LI-SCB-05","intervenciones":[{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2024-01-10"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2024-01-30"}]},{"id":130,"categoria":"BAJO","descripcion":"SIERRA DE CANALES 002 JARVIS 121201 [LI-SIE-05]","codigo":"LI-SIE-05","intervenciones":[{"frecuencia":"MENSUAL","dias_ciclo":30,"ultima_fecha":"2026-05-20"},{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-05-20"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2026-03-11"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-05-20"}]},{"id":131,"categoria":"BAJO","descripcion":"SIERRA DE CANALES 003 JARVIS 121281 [EM-SIE-2]","codigo":"EM-SIE-2","intervenciones":[{"frecuencia":"MENSUAL","dias_ciclo":30,"ultima_fecha":"2026-05-20"},{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2026-05-20"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2026-03-11"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2026-05-20"}]},{"id":132,"categoria":"BAJO","descripcion":"SIERRA PECHO 002 JARVIS 103051 [LI-SIE-02]","codigo":"LI-SIE-02","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2025-08-04"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-08-04"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-08-04"}]},{"id":133,"categoria":"BAJO","descripcion":"SIERRA PECHO 003 JARVIS [LI-SIE-10]","codigo":"LI-SIE-10","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2025-08-02"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-08-02"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-08-02"}]},{"id":134,"categoria":"BAJO","descripcion":"SIERRA PECHO 3 JARVIS 102819 [LI-SIE-01]","codigo":"LI-SIE-01","intervenciones":[{"frecuencia":"TRIMESTRAL","dias_ciclo":90,"ultima_fecha":"2025-12-12"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-12-12"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-12-12"}]},{"id":135,"categoria":"BAJO","descripcion":"TANQUE PULMON KAESER 11 BAR [LI-TAN-01]","codigo":"LI-TAN-01","intervenciones":[{"frecuencia":"MENSUAL","dias_ciclo":30,"ultima_fecha":"2026-05-20"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2026-05-20"}]},{"id":136,"categoria":"BAJO","descripcion":"UNIDAD POTENCIA 4 HIDRAULICA CONTINGENCIA [LI-UPO-04]","codigo":"LI-UPO-04","intervenciones":[{"frecuencia":"CUATRIMESTRAL","dias_ciclo":120,"ultima_fecha":"2025-12-22"},{"frecuencia":"SEMESTRAL","dias_ciclo":180,"ultima_fecha":"2025-12-10"},{"frecuencia":"ANUAL","dias_ciclo":365,"ultima_fecha":"2025-12-23"}]}];

const TODAY = (function(){ const d=new Date(); d.setHours(0,0,0,0); return d; })();
const FREQ_DIAS = {MENSUAL:30,BIMENSUAL:60,TRIMESTRAL:90,CUATRIMESTRAL:120,SEMESTRAL:180,ANUAL:365,BIANUAL:730};

function ls(k){ try{ return JSON.parse(localStorage.getItem(k)); }catch(e){ return null; } }
function lsSet(k,v){ try{ localStorage.setItem(k,JSON.stringify(v)); }catch(e){} }

function getAreas(){
  let a=ls('mtto_areas');
  if(!a){
    a=[{id:'LB',nombre:'Línea de Beneficio',icono:'🏭',color:'#3b82f6'},
       {id:'DS',nombre:'Desposte',icono:'🔪',color:'#8b5cf6'},
       {id:'CO',nombre:'Corrales',icono:'🐄',color:'#10b981'}];
    lsSet('mtto_areas',a);
  }
  const _nuevas=[{id:'AMB',nombre:'Ambiental',icono:'💧',color:'#06b6d4'},{id:'LOG',nombre:'Logística',icono:'🚚',color:'#ef4444'},{id:'SERV',nombre:'Servicios',icono:'⚡',color:'#eab308'}];
  let _ch=false;
  _nuevas.forEach(n=>{ if(!a.some(x=>x.id===n.id)){ a.push(n); _ch=true; } });
  if(a.some(x=>x.id==='PTAR'||x.id==='PTAP')){ a=a.filter(x=>x.id!=='PTAR'&&x.id!=='PTAP'); _ch=true; }
  if(_ch) lsSet('mtto_areas',a);
  return a;
}
async function fetchAreas(){ return getAreas(); }

let _equiposCache = {};

function getEquipos(areaId){
  return _equiposCache[areaId] || [];
}

async function fetchEquipos(areaId){
  try{
    const r = await fetch('/api/equipos/'+areaId);
    const d = await r.json();
    _equiposCache[areaId] = Array.isArray(d) ? d : [];
  }catch(e){ _equiposCache[areaId] = _equiposCache[areaId] || []; }
  return _equiposCache[areaId];
}

async function saveEquipo(areaId,eq){
  try{
    const r = await fetch('/api/equipos',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...eq,area_id:areaId})});
    if(!r.ok) throw new Error('Error al guardar equipo');
  }catch(e){ alert('Error: '+e.message); throw e; }
  await fetchEquipos(areaId);
}

async function deleteEquipo(areaId,eqId){
  try{
    await fetch('/api/equipos/'+eqId,{method:'DELETE'});
  }catch(e){ alert('Error: '+e.message); }
  await fetchEquipos(areaId);
}

let _registrosCache = null;
async function getRegistros(){
  try{ const r=await fetch('/api/registros'); const d=await r.json(); _registrosCache=Array.isArray(d)?d:[]; return _registrosCache; }
  catch(e){ return ls('mtto_registros')||[]; }
}
function getRegistrosSync(){ return _registrosCache || ls('mtto_registros') || []; }
function getConfig(){ const c=ls('mtto_config')||{empresa:'Planta de Beneficio',pass:''}; c.year=String(new Date().getFullYear()); return c; }

let currentArea='LB', DATA=[], eqFilter='TODOS', alertFilter='VENCIDO';
let eqPage=1; const PER_PAGE=20;
let calYear=TODAY.getFullYear(), calMonth=TODAY.getMonth()+1;
let calFilters={VENCIDO:true,PROXIMO:true,OK:true};
let searchQ='', fotosPendientes=[];

(async function init(){
  const cfg=getConfig();
  document.getElementById('sb-empresa').textContent=cfg.empresa;
  document.getElementById('cfg-empresa').value=cfg.empresa;
  document.getElementById('cfg-year').value=cfg.year||'2026';
  document.getElementById('sf-fecha').textContent=TODAY.toLocaleDateString('es-CO',{day:'2-digit',month:'short'});
  document.getElementById('sb-year').textContent=cfg.year||'2026';
  await fetchAreas();
  buildAreaSelectors();
  await cambiarArea('LB');
  await renderAreas();
  document.getElementById('reg-fecha').value=TODAY.toISOString().split('T')[0];
  renderTecLista().then(()=>populateTecnicoSelect());
  getRegistros().then(()=>{ renderRegistros(); });
  checkLogin();
})();

function buildAreaSelectors(){
  const areas=getAreas();
  ['area-select','reg-area'].forEach(id=>{
    const s=document.getElementById(id);
    s.innerHTML='';
    areas.forEach(a=>{ const o=document.createElement('option'); o.value=a.id; o.textContent=a.icono+' '+a.nombre; s.appendChild(o); });
  });
  const gs=document.getElementById('graf-area');
  gs.innerHTML='<option value="">Todas las áreas</option>';
  areas.forEach(a=>{ const o=document.createElement('option'); o.value=a.id; o.textContent=a.icono+' '+a.nombre; gs.appendChild(o); });
  document.getElementById('area-select').value=currentArea;
  document.getElementById('reg-area').value=currentArea;
}

async function cambiarArea(areaId){
  currentArea=areaId;
  await fetchEquipos(areaId);
  DATA=getEquipos(areaId);
  const selP=document.getElementById('eq-planta'); selP.value=''; selP.style.display=(areaId==='AMB')?'':'none';
  const area=getAreas().find(a=>a.id===areaId);
  if(area){
    document.getElementById('topbar-area-name').textContent=area.icono+' '+area.nombre;
    document.getElementById('topbar-area-dot').style.background=area.color;
  }
  document.getElementById('sf-total').textContent=DATA.length;
  document.getElementById('area-select').value=areaId;
  eqPage=1; searchQ='';
  document.getElementById('search-input').value='';
  renderAll();
}

function renderAll(){
  renderDashboard(); renderAlertas(); renderEquipos();
  renderCalendar(); renderReportes(); renderRegistros(); renderNotifs();
  populateRegEquipos();
}

function goPage(id,el){
  if(!puedeVer(id)) return;
  document.querySelectorAll('.page').forEach(p=>p.classList.remove('on'));
  document.querySelectorAll('.nav-item').forEach(n=>n.classList.remove('on'));
  const tit0=id; if(id==='glpi'){ actTipo='glpi'; actPage=1; actSemSel=null; id='actividades'; } else if(id==='actividades'){ actTipo='mtto'; actPage=1; actSemSel=null; }
  document.getElementById('page-'+id).classList.add('on');
  const titles={accesos:'Accesos',dashboard:'Dashboard',alertas:'Alertas',equipos:'Equipos',calendario:'Calendario',registro:'Registrar Intervención',graficas:'Gráficas',reportes:'Reportes',informe:'Informe',actividades:'Actividades de Mantenimiento',areas:'Áreas',tecnicos:'Técnicos',config:'Configuración'};
  document.getElementById('page-title').textContent=(tit0==='glpi')?'GLPI - Solicitudes':(titles[id]||id);
  if(el) el.classList.add('on');
  ajustarSoloLectura(tit0);
  if(id==='graficas') renderGraficas();
  if(id==='areas') renderAreas();
  if(id==='reportes') renderReportes();
  if(id==='informe') renderInforme();
  if(id==='actividades') renderActividades();
  if(id==='config'){ const cfg=getConfig(); document.getElementById('cfg-usuario').value=cfg.usuario||''; }
  if(id==='tecnicos'){ renderTecLista(); populateTecnicoSelect(); }
  if(id==='accesos') renderAccesos();
}

function doSearch(q){ searchQ=q.toLowerCase(); renderEquipos(); }

function fmtDate(d){
  if(!d) return '--';
  const dt=new Date(d+'T00:00:00');
  return dt.toLocaleDateString('es-CO',{day:'2-digit',month:'short',year:'numeric'});
}

function calcIntervenciones(plans){
  return (plans||[]).map(iv=>{
    if(!iv.ultima_fecha) return {...iv,dias_para_proxima:null,proxima_fecha:null,estado:'SIN'};
    const ultima=new Date(iv.ultima_fecha+'T00:00:00');
    const ciclo=FREQ_DIAS[iv.frecuencia]||iv.dias_ciclo||30;
    const proxima=new Date(ultima); proxima.setDate(proxima.getDate()+ciclo);
    const dias=Math.round((proxima-TODAY)/(864e5));
    const estado=dias<0?'VENCIDO':dias<=30?'PROXIMO':'OK';
    return {...iv,dias_ciclo:ciclo,proxima_fecha:proxima.toISOString().split('T')[0],dias_para_proxima:dias,estado};
  });
}

function countVencidos(d){ let n=0; (d||DATA).forEach(e=>calcIntervenciones(e.intervenciones).forEach(i=>{ if(i.estado==='VENCIDO')n++; })); return n; }

function toggleNotif(){
  document.getElementById('notif-panel').classList.toggle('on');
}
document.addEventListener('click',e=>{
  const p=document.getElementById('notif-panel'),b=document.getElementById('notif-btn');
  if(p.classList.contains('on')&&!p.contains(e.target)&&!b.contains(e.target)) p.classList.remove('on');
});

function renderNotifs(){
  let items=[];
  DATA.forEach(e=>calcIntervenciones(e.intervenciones).forEach(iv=>{
    if(iv.estado==='VENCIDO'||iv.estado==='PROXIMO') items.push({eq:e,iv});
  }));
  items.sort((a,b)=>a.iv.dias_para_proxima-b.iv.dias_para_proxima);
  document.getElementById('notif-dot').classList.toggle('on',items.length>0);
  document.getElementById('nb-alertas').textContent=items.filter(i=>i.iv.estado==='VENCIDO').length;
  const html=items.slice(0,15).map(({eq,iv})=>`
    <div class="notif-item ${iv.estado==='VENCIDO'?'ni-red':'ni-yellow'}" onclick="showModal_area('${currentArea}',${eq.id});toggleNotif();">
      <div class="notif-title">${eq.descripcion.substring(0,52)}${eq.descripcion.length>52?'...':''}</div>
      <div class="notif-sub">${iv.frecuencia} · ${iv.estado==='VENCIDO'?Math.abs(iv.dias_para_proxima)+'d VENCIDO':iv.dias_para_proxima+'d restantes'}</div>
    </div>`).join('');
  document.getElementById('notif-list').innerHTML=html||'<div style="padding:16px;text-align:center;color:var(--td);font-size:12px;">Sin alertas ✅</div>';
}

function renderDashboard(){
  let venc=0,prox=0,ok=0;
  const recalc=DATA.map(e=>({...e,intervenciones:calcIntervenciones(e.intervenciones)}));
  recalc.forEach(e=>e.intervenciones.forEach(i=>{
    if(i.estado==='VENCIDO')venc++;else if(i.estado==='PROXIMO')prox++;else if(i.estado==='OK')ok++;
  }));
  document.getElementById('st-vencidos').textContent=venc;
  document.getElementById('st-proximos').textContent=prox;
  document.getElementById('st-ok').textContent=ok;
  document.getElementById('st-total').textContent=DATA.length;
  const alto=DATA.filter(e=>e.categoria==='ALTO').length, medio=DATA.filter(e=>e.categoria==='MEDIO').length, bajo=DATA.filter(e=>e.categoria==='BAJO').length;
  document.getElementById('st-vencidos-sub').textContent=`Alto:${alto} Medio:${medio} Bajo:${bajo}`;
  document.getElementById('st-total-sub').textContent=`Alto:${alto} | Medio:${medio} | Bajo:${bajo}`;
  const cats=['ALTO','MEDIO','BAJO'], catColors={ALTO:'var(--red)',MEDIO:'var(--yellow)',BAJO:'var(--green)'};
  document.getElementById('chart-cat').innerHTML=cats.map(c=>{
    const eqs=recalc.filter(e=>e.categoria===c);
    const v=eqs.reduce((a,e)=>a+e.intervenciones.filter(i=>i.estado==='VENCIDO').length,0);
    const tot=eqs.reduce((a,e)=>a+e.intervenciones.length,0);
    const pct=tot>0?Math.round(v/tot*100):0;
    return `<div class="bar-row"><div class="bar-label">${c}</div><div class="bar-track"><div class="bar-fill" style="width:${pct}%;background:${catColors[c]};"><span>${v}v</span></div></div><span style="font-size:11px;color:var(--td);width:28px;">${tot}</span></div>`;
  }).join('');
  const freqs=['MENSUAL','BIMENSUAL','TRIMESTRAL','CUATRIMESTRAL','SEMESTRAL','ANUAL'];
  const fColors=['#ef4444','#f59e0b','#8b5cf6','#3b82f6','#10b981','#06b6d4'];
  const fCnts=freqs.map(f=>recalc.reduce((a,e)=>a+e.intervenciones.filter(i=>i.frecuencia===f).length,0));
  const maxF=Math.max(...fCnts,1);
  document.getElementById('chart-freq').innerHTML=freqs.map((f,i)=>`<div class="bar-row"><div class="bar-label" style="font-size:10px;">${f}</div><div class="bar-track"><div class="bar-fill" style="width:${Math.round(fCnts[i]/maxF*100)}%;background:${fColors[i]};"><span>${fCnts[i]}</span></div></div></div>`).join('');
  let urg=[];
  recalc.forEach(e=>e.intervenciones.forEach(i=>{ if(i.estado==='VENCIDO') urg.push({eq:e,iv:i}); }));
  urg.sort((a,b)=>a.iv.dias_para_proxima-b.iv.dias_para_proxima);
  document.getElementById('dash-urgent').innerHTML=urg.slice(0,8).map(({eq,iv})=>`
    <div class="alert-card" onclick="showModal_area('${currentArea}',${eq.id})">
      <div class="alert-header"><span class="cat-badge cat-${eq.categoria.toLowerCase()}">${eq.categoria}</span>
      <div class="alert-title">${eq.descripcion.substring(0,68)}${eq.descripcion.length>68?'...':''}</div>
      <span class="dias-num dias-red">${Math.abs(iv.dias_para_proxima)}d vencido</span></div>
      <div class="alert-meta"><span>⏱ ${iv.frecuencia}</span><span>📅 ${fmtDate(iv.ultima_fecha)}</span><span>⚠ ${fmtDate(iv.proxima_fecha)}</span></div>
    </div>`).join('')||'<div class="empty"><div class="empty-icon">🎉</div>Sin vencidos críticos</div>';
}

function filtAlerta(f,el){ alertFilter=f; document.querySelectorAll('#page-alertas .filt').forEach(b=>b.classList.remove('on')); if(el)el.classList.add('on'); renderAlertas(); }
function renderAlertas(){
  const cat=document.getElementById('alerta-cat').value;
  let items=[];
  DATA.forEach(e=>{
    if(cat&&e.categoria!==cat) return;
    calcIntervenciones(e.intervenciones).forEach(i=>{
      if(alertFilter==='TODOS'||i.estado===alertFilter) items.push({eq:e,iv:i});
    });
  });
  // No searchQ filter in alertas
  items.sort((a,b)=>a.iv.dias_para_proxima-b.iv.dias_para_proxima);
  const colors={VENCIDO:'',PROXIMO:'yellow',OK:'green'};
  document.getElementById('alert-list').innerHTML=items.map(({eq,iv})=>`
    <div class="alert-card ${colors[iv.estado]||''}" onclick="showModal_area('${currentArea}',${eq.id})">
      <div class="alert-header"><span class="cat-badge cat-${eq.categoria.toLowerCase()}">${eq.categoria}</span>
      <div class="alert-title">${eq.descripcion.substring(0,62)}${eq.descripcion.length>62?'...':''}</div>
      <span class="status-badge st-${iv.estado.toLowerCase()}">${iv.estado}</span></div>
      <div class="alert-meta"><span>⏱ ${iv.frecuencia}</span><span>📅 ${fmtDate(iv.ultima_fecha)}</span><span>→ ${fmtDate(iv.proxima_fecha)}</span>
      <span class="dias-num ${iv.dias_para_proxima<0?'dias-red':iv.dias_para_proxima<=30?'dias-yellow':'dias-green'}">${iv.dias_para_proxima<0?Math.abs(iv.dias_para_proxima)+'d VENCIDO':iv.dias_para_proxima+'d'}</span></div>
    </div>`).join('')||'<div class="empty"><div class="empty-icon">✅</div>Sin alertas</div>';
}

function filtEq(f,el){ eqFilter=f; eqPage=1; document.querySelectorAll('#page-equipos .filt[onclick*="filtEq"]').forEach(b=>b.classList.remove('on')); if(el)el.classList.add('on'); renderEquipos(); }
function renderEquipos(){
  const freqF=document.getElementById('eq-freq').value, estadoF=document.getElementById('eq-estado').value;
  let rows=[];
  DATA.forEach(e=>{
    if(eqFilter!=='TODOS'&&e.categoria!==eqFilter) return;
    const pF=document.getElementById('eq-planta').value; if(pF&&e.planta!==pF) return;
    if(searchQ&&!e.descripcion.toLowerCase().includes(searchQ)&&!(e.codigo||'').toLowerCase().includes(searchQ)) return;
    const intervs=calcIntervenciones(e.intervenciones);
    if(!intervs.length){ if(!estadoF) rows.push({eq:e,iv:null}); return; }
    intervs.forEach(iv=>{ if(freqF&&iv.frecuencia!==freqF) return; if(estadoF&&iv.estado!==estadoF) return; rows.push({eq:e,iv}); });
  });
  const total=rows.length, pages=Math.ceil(total/PER_PAGE)||1;
  const slice=rows.slice((eqPage-1)*PER_PAGE,eqPage*PER_PAGE);
  document.getElementById('eq-tbody').innerHTML=slice.map(({eq,iv})=>{
    const st=iv?iv.estado:'SIN';
    const stC={VENCIDO:'st-vencido',PROXIMO:'st-proximo',OK:'st-ok',SIN:'st-sin'}[st];
    const stL={VENCIDO:'🔴 Vencido',PROXIMO:'⚠ Próximo',OK:'✅ OK',SIN:'Sin datos'}[st];
    const dias=iv?(iv.dias_para_proxima<0?`<span class="dias-num dias-red">${Math.abs(iv.dias_para_proxima)}d</span>`:`<span class="dias-num ${iv.dias_para_proxima<=30?'dias-yellow':'dias-green'}">${iv.dias_para_proxima}d</span>`):'--';
    return `<tr><td><div class="eq-name">${eq.descripcion.substring(0,48)}${eq.descripcion.length>48?'...':''}<small>${eq.codigo||''}${eq.planta?' · '+eq.planta:''}</small></div></td>
      <td><span class="cat-badge cat-${eq.categoria.toLowerCase()}">${eq.categoria}</span></td>
      <td>${iv?`<span class="freq-tag">${iv.frecuencia}</span>`:'--'}</td>
      <td style="font-size:11px;">${iv?fmtDate(iv.ultima_fecha):'--'}</td>
      <td style="font-size:11px;">${iv?fmtDate(iv.proxima_fecha):'--'}</td>
      <td>${dias}</td><td><span class="status-badge ${stC}">${stL}</span></td>
      <td style="white-space:nowrap;"><button class="btn-det" onclick="showModal_area('${currentArea}',${eq.id})">Ver</button> <button class="btn-icon" onclick="openEqModal(${eq.id})" title="Editar">✏️</button></td>
    </tr>`;
  }).join('')||'<tr><td colspan="8" class="empty">Sin resultados</td></tr>';
  document.getElementById('eq-info').textContent=`${total} registros (pág ${eqPage}/${pages})`;
  let pg='';
  if(eqPage>1) pg+=`<button class="pg-btn" onclick="eqPage=${eqPage-1};renderEquipos()">←</button>`;
  for(let p=Math.max(1,eqPage-2);p<=Math.min(pages,eqPage+2);p++) pg+=`<button class="pg-btn ${p===eqPage?'on':''}" onclick="eqPage=${p};renderEquipos()">${p}</button>`;
  if(eqPage<pages) pg+=`<button class="pg-btn" onclick="eqPage=${eqPage+1};renderEquipos()">→</button>`;
  document.getElementById('eq-pages').innerHTML=pg;
}

function calFilt(f){ calFilters[f]=!calFilters[f]; document.getElementById('cal-f-'+f.toLowerCase()).classList.toggle('on',calFilters[f]); renderCalendar(); }
function calPrev(){ calMonth--; if(calMonth<1){calMonth=12;calYear--;} renderCalendar(); }
function calNext(){ calMonth++; if(calMonth>12){calMonth=1;calYear++;} renderCalendar(); }
function calOcurr(e){
  const out=[], lim=new Date(2029,0,1);
  calcIntervenciones(e.intervenciones).forEach(iv=>{
    if(!iv.proxima_fecha) return;
    out.push({iv,f:iv.proxima_fecha,estado:iv.estado,proy:false});
    const ciclo=iv.dias_ciclo||30; let d=new Date(iv.proxima_fecha+'T00:00:00');
    for(let k=0;k<400;k++){
      d=new Date(d); d.setDate(d.getDate()+ciclo); if(d>=lim) break; if(d<TODAY) continue;
      const dias=Math.round((d-TODAY)/(864e5));
      out.push({iv,f:d.toISOString().split('T')[0],estado:dias<=30?'PROXIMO':'OK',proy:true});
    }
  });
  return out;
}
let _calCargando=false;
function calItems(){
  const out=[]; getAreas().forEach(a=>{ getEquipos(a.id).forEach(e=>out.push({e,ar:a})); }); return out;
}
function calCargarAreas(){
  if(_calCargando) return; const faltan=getAreas().filter(a=>!_equiposCache[a.id]); if(!faltan.length) return;
  _calCargando=true; Promise.all(faltan.map(a=>fetchEquipos(a.id))).then(()=>{ _calCargando=false; renderCalendar(); }).catch(()=>{ _calCargando=false; });
}
function renderCalendar(){
  calCargarAreas();
  const months=['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre'];
  document.getElementById('cal-title').textContent=`${months[calMonth-1]} ${calYear}`;
  const events={};
  calItems().forEach(({e})=>calOcurr(e).forEach(o=>{
    if(!calFilters[o.estado]) return;
    const d=new Date(o.f+'T00:00:00');
    if(d.getFullYear()===calYear&&d.getMonth()===calMonth-1){
      const k=d.getDate(); if(!events[k]) events[k]={VENCIDO:[],PROXIMO:[],OK:[],PROY:[]};
      (o.proy?events[k].PROY:events[k][o.estado]).push({eq:e,iv:o.iv});
    }
  }));
  document.getElementById('cal-header').innerHTML=['Dom','Lun','Mar','Mié','Jue','Vie','Sáb'].map(d=>`<div class="cal-day-name">${d}</div>`).join('');
  const firstDay=new Date(calYear,calMonth-1,1).getDay(), dIM=new Date(calYear,calMonth,0).getDate(), dPrev=new Date(calYear,calMonth-1,0).getDate();
  let cells=[];
  for(let i=firstDay-1;i>=0;i--) cells.push({day:dPrev-i,other:true});
  for(let i=1;i<=dIM;i++) cells.push({day:i,other:false});
  while(cells.length%7!==0) cells.push({day:cells.length-dIM-firstDay+1,other:true});
  document.getElementById('cal-grid').innerHTML=cells.map(c=>{
    const ev=!c.other&&events[c.day]; let evH='';
    if(ev){ if(ev.VENCIDO.length) evH+=`<div class="cal-event ce-red">🔴 ${ev.VENCIDO.length}</div>`; if(ev.PROXIMO.length) evH+=`<div class="cal-event ce-yellow">⚠ ${ev.PROXIMO.length}</div>`; if(ev.OK.length) evH+=`<div class="cal-event ce-green">✅ ${ev.OK.length}</div>`; if(ev.PROY.length) evH+=`<div class="cal-event ce-proy">↻ ${ev.PROY.length}</div>`; }
    const isToday=c.day===TODAY.getDate()&&calMonth===(TODAY.getMonth()+1)&&calYear===TODAY.getFullYear()&&!c.other;
    return `<div class="cal-day ${c.other?'other-month':''} ${isToday?'today':''}" onclick="${!c.other?`showCalDay(${c.day},${calMonth},${calYear})`:''}"><div class="cal-day-num">${c.day}</div>${evH}</div>`;
  }).join('');
  document.getElementById('cal-day-detail').innerHTML='';
}
async function calDescargarCSV(){
  const rows=[];
  calItems().forEach(({e,ar})=>calOcurr(e).forEach(o=>{
    if(!calFilters[o.estado]) return;
    const d=new Date(o.f+'T00:00:00');
    if(d.getFullYear()===calYear&&d.getMonth()===calMonth-1) rows.push({f:o.f,eid:e.id,frec:o.iv.frecuencia});
  }));
  if(!rows.length){ alert('No hay mantenimientos en este mes con los filtros activos.'); return; }
  const meses=['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre'];
  try{
    const r=await fetch('/api/calendario-excel',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({rows:rows})});
    if(!r.ok){ alert('No se pudo generar el Excel. Intenta de nuevo.'); return; }
    const blob=await r.blob(), url=URL.createObjectURL(blob), l=document.createElement('a');
    l.href=url; l.download='PLANEACION_MTTO_PREV_'+meses[calMonth-1]+'_'+calYear+'.xlsx';
    document.body.appendChild(l); l.click(); document.body.removeChild(l); setTimeout(()=>URL.revokeObjectURL(url),1000);
  }catch(e){ alert('Sin conexión. Intenta cuando tengas señal.'); }
}
function showCalDay(day,month,year){
  const items=[]; calItems().forEach(({e,ar})=>calOcurr(e).forEach(o=>{
    const d=new Date(o.f+'T00:00:00');
    if(d.getDate()===day&&d.getMonth()===month-1&&d.getFullYear()===year&&calFilters[o.estado]) items.push({eq:e,iv:{...o.iv,estado:o.estado,proy:o.proy},ar});
  }));
  if(!items.length) return;
  const ms=['Ene','Feb','Mar','Abr','May','Jun','Jul','Ago','Sep','Oct','Nov','Dic'];
  document.getElementById('cal-day-detail').innerHTML=`<div class="section-title">📅 ${day} ${ms[month-1]} ${year} — ${items.length} intervención${items.length>1?'es':''}</div>
  <div class="alert-list">${items.map(({eq,iv,ar})=>`<div class="alert-card ${iv.estado==='PROXIMO'?'yellow':iv.estado==='OK'?'green':''}" onclick="showModal_area('${ar.id}',${eq.id})">
    <div class="alert-header"><span class="cat-badge cat-${eq.categoria.toLowerCase()}">${eq.categoria}</span><div class="alert-title"><b>${ar.icono||''} ${ar.id}${eq.planta?' '+eq.planta:''}</b> · ${eq.descripcion.substring(0,52)}</div><span class="status-badge st-${iv.estado.toLowerCase()}">${iv.proy?'↻ PROYECTADO':iv.estado}</span></div>
    <div class="alert-meta"><span>⏱ ${iv.frecuencia}</span>${iv.proy?'':`<span>📅 ${fmtDate(iv.ultima_fecha)}</span>`}</div></div>`).join('')}</div>`;
}

async function showModal_area(areaId,eqId){
  if(!_equiposCache[areaId]) await fetchEquipos(areaId);
  const eq=getEquipos(areaId).find(e=>e.id===eqId); if(!eq) return;
  const eqR={...eq,intervenciones:calcIntervenciones(eq.intervenciones)};
  document.getElementById('modal-title').textContent=eqR.descripcion;
  document.getElementById('modal-code').textContent=eqR.codigo||'Sin código';
  const catC={ALTO:'cat-alto',MEDIO:'cat-medio',BAJO:'cat-bajo'}[eqR.categoria];
  let html=`<div style="display:flex;gap:8px;margin-bottom:16px;"><span class="cat-badge ${catC}">${eqR.categoria} IMPACTO</span>${eqR.codigo?`<span class="tag">${eqR.codigo}</span>`:''}</div>`;
  if(!eqR.intervenciones.length){ html+='<div class="empty"><div class="empty-icon">📅</div>Sin intervenciones registradas</div>'; }
  else {
    html+='<div style="font-size:12px;font-weight:600;color:var(--td);margin-bottom:8px;text-transform:uppercase;letter-spacing:.5px;">Plan de Mantenimiento</div>';
    eqR.intervenciones.forEach(iv=>{
      const stC={VENCIDO:'st-vencido',PROXIMO:'st-proximo',OK:'st-ok',SIN:'st-sin'}[iv.estado];
      const dC=iv.dias_para_proxima<0?'dias-red':iv.dias_para_proxima<=30?'dias-yellow':'dias-green';
      html+=`<div class="interv-row"><div class="interv-freq">${iv.frecuencia}</div><div class="interv-info"><div class="interv-fecha">Última: <b>${fmtDate(iv.ultima_fecha)}</b></div><div class="interv-prox">Próxima: ${fmtDate(iv.proxima_fecha)} · Ciclo: ${iv.dias_ciclo}d</div>${iv.tarea?`<div style="font-size:11px;color:var(--blue);margin-top:3px;">📋 ${iv.tarea}</div>`:''}</div><span class="status-badge ${stC}" style="margin-right:8px;">${iv.estado}</span><div class="interv-days ${dC}">${iv.dias_para_proxima<0?'-'+Math.abs(iv.dias_para_proxima):'+'+iv.dias_para_proxima}d</div></div>`;
    });
  }
  const regs=getRegistrosSync().filter(r=>r.equipo_id==eqId&&r.area_id===areaId);
  if(regs.length){
    html+=`<div style="font-size:12px;font-weight:600;color:var(--td);margin:16px 0 8px;text-transform:uppercase;letter-spacing:.5px;">Historial (${regs.length})</div>`;
    html+=regs.slice(-3).reverse().map(r=>`<div style="background:var(--s3);border-radius:6px;padding:10px 12px;margin-bottom:6px;font-size:12px;">
      <b style="color:var(--tb);">${fmtDate(r.fecha)}</b> · <span class="freq-tag">${r.frecuencia}</span> · ${r.tecnico||'Sin técnico'}
      ${r.obs?`<div style="color:var(--td);margin-top:4px;">${r.obs}</div>`:''}
      ${r.fotos&&r.fotos.length?`<div style="margin-top:6px;display:flex;gap:4px;flex-wrap:wrap;">${r.fotos.map(f=>`<img src="${f}" style="width:44px;height:44px;object-fit:cover;border-radius:4px;cursor:pointer;border:1px solid var(--bd);" onclick="openFotoModal('${f}')">`).join('')}</div>`:''}
    </div>`).join('');
  }
  html+=`<div style="margin-top:16px;display:flex;gap:8px;">
    <button class="btn-primary" onclick="irRegistrar('${areaId}',${eqId})">📝 Registrar</button>
    <button class="btn-secondary" onclick="openEqModal(${eqId})">✏️ Editar</button>
    <button class="btn-secondary" onclick="abrirHV(${eqId})">📄 Hoja de vida</button>
  </div>`;
  document.getElementById('modal-body').innerHTML=html;
  document.getElementById('modal-overlay').classList.add('on');
}
let _hvEq=0, _hvData=null, _hvFoto;
function cerrarHV(){ document.getElementById('hv-overlay').classList.remove('on'); }
function _escA(t){ return _esc(t).replace(/"/g,'&quot;'); }
function _hvLista(a){ return a&&a.length?'<ul style="margin:4px 0 0 18px;padding:0;">'+a.map(x=>'<li>'+_esc(x)+'</li>').join('')+'</ul>':'<span style="color:var(--td);">-</span>'; }
function _hvAdmin(){ const s=window._ses||{}; return s.rol==='admin'; }
function _hvPuedeEditar(){ const s=window._ses||{}; return s.rol==='admin'||nivelSec('equipos')==='editar'||nivelSec('equipos')==='total'; }
function _hvEquipo(){ try{ return getEquipos(currentArea).find(x=>x.id==_hvEq)||null; }catch(e){ return null; } }
var _hvRep=[];
async function _hvRepuestos(eqId){
  try{
    const r=await fetch('/api/repuestos/'+eqId); if(!r.ok) return;
    const d=await r.json(); if(_hvEq!==eqId) return;
    _hvRep=d.items||[]; _hvRepPintar(false);
  }catch(e){}
}
function _hvRepPintar(edit){
  const b=document.getElementById('hv-body'); if(!b) return;
  let box=document.getElementById('hv-rep'); if(!box){ box=document.createElement('div'); box.id='hv-rep'; b.appendChild(box); }
  const it=_hvRep, puede=_hvPuedeEditar();
  const cab=(t,btn)=>'<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin:16px 0 6px;"><div style="font-size:11px;font-weight:700;color:var(--td);text-transform:uppercase;letter-spacing:.5px;">'+t+'</div>'+(btn||'')+'</div>';
  if(edit){
    const campos=[['repuesto','Repuesto'],['ingles','Inglés'],['codigo','Código'],['codigo_colbeef','Cód. Colbeef'],['cantidad','Cant.'],['unidad','Unidad'],['grupo','Grupo / componente'],['detalle','Detalle']];
    let h=cab('Editar repuestos','')+'<div id="hvr-lista"></div><div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;"><button class="btn-secondary" onclick="_hvRepAgregar()">+ Agregar repuesto</button><button class="btn-primary" onclick="_hvRepGuardar()">Guardar repuestos</button><button class="btn-secondary" onclick="_hvRepPintar(false)">Cancelar</button></div><div id="hvr-msg" style="font-size:12px;color:var(--red);margin-top:6px;"></div>';
    box.innerHTML=h; box._campos=campos;
    const lista=document.getElementById('hvr-lista'); lista.innerHTML=''; (it.length?it:[{}]).forEach(x=>_hvRepFila(x));
    return;
  }
  const btn=puede?'<button class="btn-secondary" onclick="_hvRepPintar(true)">'+(it.length?'Editar repuestos':'Agregar repuestos')+'</button>':'';
  if(!it.length){ box.innerHTML=puede?cab('Repuestos',btn)+'<div style="font-size:12px;color:var(--td);">Este equipo aún no tiene repuestos cargados.</div>':''; return; }
  const th='padding:6px 8px;font-size:11px;color:var(--td);text-align:left;', td='padding:6px 8px;font-size:12px;border-top:1px solid var(--bd);vertical-align:top;';
  const grupos=[]; it.forEach(x=>{ const g=x.grupo||''; let o=grupos.find(y=>y.g===g); if(!o){ o={g:g,l:[]}; grupos.push(o); } o.l.push(x); });
  let h=cab('Repuestos ('+it.length+')',btn);
  grupos.forEach(o=>{
    if(o.g) h+='<div style="font-size:12px;font-weight:600;color:var(--tb);margin:8px 0 4px;">'+_esc(o.g)+'</div>';
    h+='<div style="overflow-x:auto;margin-bottom:8px;"><table style="width:100%;border-collapse:collapse;min-width:520px;"><thead><tr style="background:var(--s3);"><th style="'+th+'">Repuesto</th><th style="'+th+'">Inglés</th><th style="'+th+'">Código</th><th style="'+th+'">Cód. Colbeef</th><th style="'+th+'">Cant.</th></tr></thead><tbody>'
      +o.l.map(x=>'<tr><td style="'+td+'">'+_esc(x.repuesto)+(x.detalle?'<div style="color:var(--td);margin-top:3px;">'+_esc(x.detalle)+'</div>':'')+'</td><td style="'+td+'">'+_esc(x.ingles||'')+'</td><td style="'+td+'">'+_esc(x.codigo||'')+'</td><td style="'+td+'">'+_esc(x.codigo_colbeef||'')+'</td><td style="'+td+'">'+_esc((x.cantidad||'')+(x.unidad?' '+x.unidad:''))+'</td></tr>').join('')
      +'</tbody></table></div>';
  });
  box.innerHTML=h;
}
function _hvRepFila(x){
  const lista=document.getElementById('hvr-lista'); if(!lista) return;
  const campos=document.getElementById('hv-rep')._campos;
  const d=document.createElement('div'); d.className='hvr-row'; d.style.cssText='display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:6px;padding:8px;margin-bottom:6px;background:var(--s3);border-radius:6px;position:relative;';
  d.innerHTML=campos.map(c=>'<input type="text" class="form-control" data-k="'+c[0]+'" placeholder="'+c[1]+'" value="'+_escA(x[c[0]]||'')+'">').join('')+'<button class="btn-secondary" style="padding:4px 8px;" onclick="this.parentNode.remove()">Quitar</button>';
  lista.appendChild(d);
}
function _hvRepAgregar(){ _hvRepFila({}); }
async function _hvRepGuardar(){
  const items=[...document.querySelectorAll('#hvr-lista .hvr-row')].map(r=>{ const o={}; r.querySelectorAll('input').forEach(i=>{ const v=i.value.trim(); if(v) o[i.dataset.k]=v; }); return o; }).filter(o=>o.repuesto);
  const m=document.getElementById('hvr-msg');
  try{
    const r=await fetch('/api/repuestos/'+_hvEq,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({items:items})});
    if(!r.ok){ m.textContent=r.status===403?'No tienes permiso para editar repuestos.':'No se pudo guardar. Intenta de nuevo.'; return; }
    _hvRep=items; _hvRepPintar(false);
  }catch(e){ m.textContent='Sin conexión. Intenta cuando tengas señal.'; }
}
async function abrirHV(eqId){
  _hvEq=eqId; _hvFoto=undefined;
  const e0=_hvEquipo();
  document.getElementById('hv-title').textContent='Hoja de vida'; document.getElementById('hv-sub').textContent=e0?e0.descripcion:'';
  const b=document.getElementById('hv-body'); b.innerHTML='<div style="color:var(--td);font-size:12px;">Cargando...</div>';
  document.getElementById('hv-overlay').classList.add('on');
  let d={existe:false};
  try{ const r=await fetch('/api/hojas-vida/'+eqId); if(r.ok) d=await r.json(); else if(r.status===403){ b.innerHTML='<div style="color:var(--red);font-size:12px;">No tienes permiso para ver la hoja de vida.</div>'; return; } }catch(e){ b.innerHTML='<div style="color:var(--red);font-size:12px;">Sin conexión. Intenta cuando tengas internet.</div>'; return; }
  _hvData=d;
  const bEdit=_hvPuedeEditar()?'<button class="btn-primary" onclick="editarHV()">'+(d.existe?'Editar':'Crear hoja de vida')+'</button>':'';
  const bXls=_hvAdmin()?'<button class="btn-secondary" onclick="document.getElementById(&#39;hv-file&#39;).click()">'+(d.tiene_archivo?'Reemplazar Excel':'Subir Excel')+'</button>':'';
  if(!d.existe){ b.innerHTML='<div style="font-size:13px;color:var(--td);margin-bottom:14px;">Este equipo aún no tiene hoja de vida.'+((bEdit||bXls)?'':' La crea quien tenga permiso de editar equipos.')+'</div><div style="display:flex;gap:8px;flex-wrap:wrap;">'+bEdit+bXls+'</div>'; _hvRepuestos(eqId); return; }
  const x=d.datos||{}, th='padding:6px 8px;font-size:11px;color:var(--td);text-align:left;', td='padding:6px 8px;font-size:12px;border-top:1px solid var(--bd);vertical-align:top;';
  const fila=(a,v)=>'<div style="font-size:12px;"><span style="color:var(--td);">'+a+':</span> <b style="color:var(--tb);">'+(_esc(v)||'-')+'</b></div>';
  let h='<div style="display:flex;gap:16px;flex-wrap:wrap;align-items:flex-start;margin-bottom:14px;"><div style="flex:1;min-width:220px;display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:6px 16px;">'
    +fila('Máquina o equipo',x.equipo)+fila('Ubicación',x.ubicacion)+fila('Serie',x.serie)+fila('Código mtto',x.codigo_mtto)+fila('Modelo',x.modelo)+fila('Código contable',x.codigo_contable)+fila('Marca',x.marca)+fila('Centro de costo',x.centro_costo)+fila('Criticidad',x.criticidad)+'</div>'
    +(d.foto?'<img src="'+d.foto+'" alt="Foto del equipo" style="max-width:240px;width:100%;border-radius:8px;border:1px solid var(--bd);cursor:pointer;" onclick="openFotoModal(this.src)">':'')+'</div>';
  const sec=(t,c)=>'<div style="margin-bottom:12px;"><div style="font-size:11px;font-weight:700;color:var(--td);text-transform:uppercase;letter-spacing:.5px;">'+t+'</div><div style="font-size:12px;color:var(--tb);">'+c+'</div></div>';
  h+=sec('Características generales',_esc(x.generales)||'-')+sec('Características técnicas',_hvLista(x.tecnicas))+sec('Función',_esc(x.funcion)||'-')+sec('Ficha de seguridad',_hvLista(x.seguridad))+sec('Descripción mantenimiento - frecuencia',_hvLista(x.mtto_frecuencia));
  if((x.plan||[]).length) h+='<div style="font-size:11px;font-weight:700;color:var(--td);text-transform:uppercase;letter-spacing:.5px;margin-bottom:6px;">Plan de mantenimiento preventivo</div><div style="overflow-x:auto;margin-bottom:14px;"><table style="width:100%;border-collapse:collapse;min-width:560px;"><thead><tr style="background:var(--s2);"><th style="'+th+'">Parte o sistema</th><th style="'+th+'">Actividad</th><th style="'+th+'">Frecuencia</th><th style="'+th+'">Duración</th><th style="'+th+'">Descripción</th><th style="'+th+'">Recursos</th></tr></thead><tbody>'+x.plan.map(f=>'<tr>'+f.map(v=>'<td style="'+td+'">'+_esc(v)+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';
  h+='<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">'+bEdit+(d.tiene_archivo?'<button class="btn-secondary" onclick="bajarHV()">Descargar Excel original</button>':'')+bXls+'</div>'
    +'<div style="font-size:11px;color:var(--td);margin-top:8px;">'+(d.tiene_archivo?'Excel: '+_esc(d.nombre)+' · subido '+_esc(d.subido):'Creada en la app · '+_esc(d.subido))+(d.editado?' · Editada '+_esc(d.editado)+(d.tiene_archivo?' (el Excel original no incluye estos cambios)':''):'')+'</div>';
  b.innerHTML=h; _hvRepuestos(eqId);
}
function editarHV(){
  const d=_hvData||{}, x=d.datos||{}, e0=_hvEquipo(), NL=String.fromCharCode(10);
  const v=(k,def)=>(x[k]!==undefined&&x[k]!==''?x[k]:(def||''));
  const inp=(k,t,def)=>'<div class="form-group"><label>'+t+'</label><input type="text" class="form-control" id="hvf-'+k+'" value="'+_escA(v(k,def))+'"></div>';
  const ta=(k,t,rows,lista)=>'<div class="form-group" style="margin-bottom:12px;"><label>'+t+(lista?' (una por línea)':'')+'</label><textarea class="form-control" id="hvf-'+k+'" rows="'+rows+'">'+_esc(lista?(x[k]||[]).join(NL):(x[k]||''))+'</textarea></div>';
  let h='<div class="form-row">'+inp('equipo','Máquina o equipo',e0?e0.descripcion:'')+inp('ubicacion','Ubicación')+'</div>'
    +'<div class="form-row">'+inp('serie','Serie')+inp('codigo_mtto','Código mtto',e0?e0.codigo:'')+'</div>'
    +'<div class="form-row">'+inp('modelo','Modelo')+inp('codigo_contable','Código contable')+'</div>'
    +'<div class="form-row">'+inp('marca','Marca')+inp('centro_costo','Centro de costo')+'</div>'
    +'<div class="form-row">'+inp('criticidad','Criticidad')+'<div class="form-group"></div></div>'
    +'<div class="form-group" style="margin-bottom:12px;"><label>Foto de la máquina o equipo</label><div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;"><img id="hvf-foto-prev" src="'+(d.foto?d.foto:'')+'" alt="" style="max-width:140px;max-height:100px;border-radius:6px;border:1px solid var(--bd);'+(d.foto?'':'display:none;')+'"><input type="file" accept="image/*" onchange="cargarFotoHV(this)"><button type="button" class="btn-secondary" onclick="quitarFotoHV()">Quitar foto</button></div></div>'
    +ta('generales','Características generales',3)+ta('tecnicas','Características técnicas',4,true)+ta('funcion','Función',3)+ta('seguridad','Ficha de seguridad',3,true)+ta('mtto_frecuencia','Descripción mantenimiento - frecuencia',4,true)
    +'<div style="font-size:11px;font-weight:700;color:var(--td);text-transform:uppercase;letter-spacing:.5px;margin:6px 0;">Plan de mantenimiento preventivo</div><div id="hvf-plan"></div>'
    +'<button type="button" class="btn-secondary" style="margin:6px 0 16px;" onclick="planHVAgregar()">+ Agregar fila</button>'
    +'<div style="display:flex;gap:8px;"><button class="btn-primary" onclick="guardarHV()">Guardar</button><button class="btn-secondary" onclick="abrirHV(_hvEq)">Cancelar</button></div>';
  document.getElementById('hv-body').innerHTML=h;
  pintarPlanHV((x.plan&&x.plan.length)?x.plan:[['','','','','','']]);
}
const _HV_COLS=['Parte o sistema','Actividad','Frecuencia','Duración','Descripción','Recursos'];
function pintarPlanHV(rows){
  document.getElementById('hvf-plan').innerHTML=rows.map((f,i)=>'<div style="border:1px solid var(--bd);border-radius:8px;padding:10px;margin-bottom:8px;background:var(--s2);"><div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;">'
    +_HV_COLS.map((c,k)=>'<div><div style="font-size:10px;color:var(--td);margin-bottom:2px;">'+c+'</div><input type="text" class="form-control hvp-c" data-f="'+i+'" value="'+_escA(f[k]||'')+'"></div>').join('')
    +'</div><div style="text-align:right;margin-top:6px;"><button type="button" class="btn-icon del" onclick="planHVQuitar('+i+')" title="Quitar fila">&#128465;</button></div></div>').join('');
}
function leerPlanHV(){
  const filas=[]; document.querySelectorAll('#hvf-plan .hvp-c').forEach(i=>{ const n=parseInt(i.getAttribute('data-f')); (filas[n]=filas[n]||[]).push(i.value.trim()); });
  return filas.filter(Boolean);
}
function planHVAgregar(){ const f=leerPlanHV(); f.push(['','','','','','']); pintarPlanHV(f); }
function planHVQuitar(i){ const f=leerPlanHV(); f.splice(i,1); pintarPlanHV(f.length?f:[['','','','','','']]); }
function cargarFotoHV(inp){
  const f=inp.files[0]; if(!f) return;
  const rd=new FileReader();
  rd.onload=function(e){
    const im=new Image();
    im.onload=function(){
      const m=900, k=Math.min(1,m/Math.max(im.width,im.height)), c=document.createElement('canvas');
      c.width=Math.round(im.width*k); c.height=Math.round(im.height*k);
      c.getContext('2d').drawImage(im,0,0,c.width,c.height);
      _hvFoto=c.toDataURL('image/jpeg',0.8);
      const p=document.getElementById('hvf-foto-prev'); p.src=_hvFoto; p.style.display='';
    };
    im.onerror=function(){ alert('No se pudo leer la imagen'); };
    im.src=e.target.result;
  };
  rd.readAsDataURL(f);
}
function quitarFotoHV(){ _hvFoto=''; const p=document.getElementById('hvf-foto-prev'); p.removeAttribute('src'); p.style.display='none'; }
async function guardarHV(){
  const NL=String.fromCharCode(10), g=k=>document.getElementById('hvf-'+k).value.trim(), L=k=>g(k).split(NL).map(t=>t.trim()).filter(Boolean);
  const datos={equipo:g('equipo'),ubicacion:g('ubicacion'),serie:g('serie'),codigo_mtto:g('codigo_mtto'),modelo:g('modelo'),codigo_contable:g('codigo_contable'),marca:g('marca'),centro_costo:g('centro_costo'),criticidad:g('criticidad'),generales:g('generales'),funcion:g('funcion'),tecnicas:L('tecnicas'),seguridad:L('seguridad'),mtto_frecuencia:L('mtto_frecuencia'),plan:leerPlanHV()};
  try{
    const r=await fetch('/api/hojas-vida/'+_hvEq+'/datos',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({datos:datos,foto:_hvFoto})});
    if(!r.ok){ const d=await r.json().catch(()=>({})); alert(typeof d.detail==='string'?d.detail:'No se pudo guardar'); return; }
    abrirHV(_hvEq);
  }catch(e){ alert('Sin conexión. Intenta cuando tengas internet.'); }
}
async function bajarHV(){
  try{
    const r=await fetch('/api/hojas-vida/'+_hvEq+'/archivo'); if(!r.ok) throw new Error('Error '+r.status);
    const bl=await r.blob(), a=document.createElement('a'); a.href=URL.createObjectURL(bl); a.download='hoja_de_vida_'+_hvEq+'.xlsx'; document.body.appendChild(a); a.click(); a.remove();
  }catch(e){ alert('No se pudo descargar: '+e.message); }
}
function subirHV(inp){
  const f=inp.files[0]; inp.value=''; if(!f) return;
  if(!/[.]xlsx$/i.test(f.name)){ alert('Sube un archivo Excel .xlsx'); return; }
  if(f.size>8*1024*1024){ alert('El archivo supera 8 MB'); return; }
  const rd=new FileReader();
  rd.onload=async function(e){
    try{
      const r=await fetch('/api/hojas-vida/'+_hvEq,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({nombre:f.name,base64:e.target.result})});
      const d=await r.json().catch(()=>({}));
      if(!r.ok){ alert(typeof d.detail==='string'?d.detail:'No se pudo subir'); return; }
      abrirHV(_hvEq);
    }catch(x){ alert('Sin conexión. Intenta cuando tengas internet.'); }
  };
  rd.readAsDataURL(f);
}
function closeModal(e){ if(!e||e.target===document.getElementById('modal-overlay')) document.getElementById('modal-overlay').classList.remove('on'); }
function openFotoModal(src){ document.getElementById('foto-modal-img').src=src; document.getElementById('foto-modal-overlay').classList.add('on'); }
function closeFotoModal(e){ if(!e||e.target===document.getElementById('foto-modal-overlay')) document.getElementById('foto-modal-overlay').classList.remove('on'); }
function freqLimitada(){ const ses=window._ses||{}; return ses.rol==='user'&&nivelSec('actividades')!=='total'&&nivelSec('glpi')!=='total'; }
function aplicarLockFreq(){
  const l=freqLimitada(), f=document.getElementById('reg-freq'), e=document.getElementById('reg-edit-freq');
  if(f) f.disabled=l; if(e) e.disabled=l;
}
async function irRegistrar(areaId,eqId,freq){ closeModal(); document.getElementById('reg-area').value=areaId; await populateRegEquipos(); setTimeout(()=>{ document.getElementById('reg-equipo').value=eqId; if(freq){ document.getElementById('reg-freq').value=freq; mostrarTareaFreq(); } },80); aplicarLockFreq(); document.querySelectorAll('.nav-item').forEach(n=>n.classList.remove('on')); goPage('registro',document.querySelectorAll('.nav-item')[4]); }

async function cargarEquiposReg(){
  const aId = document.getElementById('reg-area').value || currentArea;
  if(!_equiposCache[aId]) await fetchEquipos(aId);
  _equiposReg = getEquipos(aId);
  const q = document.getElementById('reg-equipo-search').value;
  if(!q) filtrarEquipos('');
}

async function populateRegEquipos(){
  populateTecnicoSelect();
  const aId=document.getElementById('reg-area').value||currentArea;
  if(!_equiposCache[aId]) await fetchEquipos(aId);
  const s=document.getElementById('reg-equipo'); s.innerHTML='<option value="">-- Seleccionar equipo --</option>';
  getEquipos(aId).forEach(e=>{ const o=document.createElement('option'); o.value=e.id; o.textContent=e.codigo?`[${e.codigo}] ${e.descripcion.substring(0,44)}`:e.descripcion.substring(0,52); s.appendChild(o); });
}
function handleFotos(input){
  const files=Array.from(input.files);
  if(fotosPendientes.length+files.length>3){ alert('Máximo 3 fotos'); return; }
  files.forEach(file=>{ const r=new FileReader(); r.onload=e=>{ fotosPendientes.push(e.target.result); renderFotoPreview(); }; r.readAsDataURL(file); });
  input.value='';
}
function renderFotoPreview(){ document.getElementById('foto-preview').innerHTML=fotosPendientes.map((f,i)=>`<div class="foto-thumb"><img src="${f}" onclick="openFotoModal('${f}')"><button class="foto-del" onclick="removeFoto(${i})">✕</button></div>`).join(''); }
function removeFoto(i){ fotosPendientes.splice(i,1); renderFotoPreview(); }
async function guardarRegistro(){
  const aId=document.getElementById('reg-area').value||currentArea;
  const eqId=document.getElementById('reg-equipo').value, freq=document.getElementById('reg-freq').value, fecha=document.getElementById('reg-fecha').value;
  if(!eqId||!freq||!fecha){ alert((freqLimitada()&&!freq)?'La frecuencia la define la actividad: registra desde Actividades con el botón 📝.':'Completa los campos requeridos (*)'); return; }
  const eq=getEquipos(aId).find(e=>e.id==eqId);
  const nuevo={id:Date.now(),equipo_id:parseInt(eqId),area_id:aId,equipo_nombre:eq?eq.descripcion.substring(0,60):'',frecuencia:freq,fecha,tecnico:document.getElementById('reg-tecnico').value,obs:document.getElementById('reg-obs').value,fotos:[...fotosPendientes]};
  try{
    await fetch('/api/registros',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(nuevo)});
  }catch(e){ alert('Error al guardar registro: '+e.message); return; }
  if(eq){
    const intervs=(eq.intervenciones||[]).map(iv=>iv.frecuencia===freq?{...iv,ultima_fecha:fecha}:iv);
    if(!intervs.find(iv=>iv.frecuencia===freq)) intervs.push({frecuencia:freq,dias_ciclo:FREQ_DIAS[freq],ultima_fecha:fecha});
    saveEquipo(aId,{...eq,intervenciones:intervs});
    cambiarArea(currentArea);
  }
  fotosPendientes=[]; renderFotoPreview(); limpiarForm();
  await renderRegistros();
  alert('✅ Registro guardado');
}
function limpiarForm(){ ['reg-equipo','reg-freq','reg-obs'].forEach(id=>document.getElementById(id).value=''); document.getElementById('reg-tecnico').value=''; document.getElementById('reg-fecha').value=TODAY.toISOString().split('T')[0]; fotosPendientes=[]; renderFotoPreview(); }
async function renderRegistros(){
  const regs = await getRegistros();
  document.getElementById('reg-tbody').innerHTML=regs.slice().reverse().map(r=>`<tr>
    <td style="font-size:11px;padding:8px 14px;border-top:1px solid var(--bd);">${fmtDate(r.fecha)}</td>
    <td style="font-size:11px;padding:8px 14px;border-top:1px solid var(--bd);">${r.equipo_nombre||'--'}</td>
    <td style="padding:8px 14px;border-top:1px solid var(--bd);"><span class="freq-tag">${r.frecuencia}</span></td>
    <td style="font-size:11px;padding:8px 14px;border-top:1px solid var(--bd);">${r.tecnico||'--'}</td>
    <td style="font-size:11px;padding:8px 14px;border-top:1px solid var(--bd);color:var(--td);">${r.obs||'--'}</td>
    <td style="padding:8px 14px;border-top:1px solid var(--bd);">${r.fotos&&r.fotos.length?r.fotos.map(f=>`<img src="${f}" style="width:30px;height:30px;object-fit:cover;border-radius:3px;cursor:pointer;border:1px solid var(--bd);margin-right:2px;" onclick="openFotoModal('${f}')">`).join(''):'--'}</td>
    <td style="padding:8px 14px;border-top:1px solid var(--bd);"><button class="btn-icon" onclick="editarRegistro(${r.id})" title="Editar">✏️</button></td>
  </tr>`).join('')||'<tr><td colspan="6" class="empty" style="padding:20px;">Sin registros</td></tr>';
}

function openEqModal(eqId){
  const areas=getAreas();
  document.getElementById('eq-area-sel').innerHTML=areas.map(a=>`<option value="${a.id}">${a.icono} ${a.nombre}</option>`).join('');
  document.getElementById('eq-area-sel').value=currentArea;
  document.getElementById('eq-freq-list').innerHTML='';
  document.getElementById('eq-edit-id').value='';
  document.getElementById('eq-delete-btn').style.display='none';
  document.getElementById('eq-modal-title').textContent='Nuevo Equipo';
  if(eqId){
    const eq=DATA.find(e=>e.id===eqId); if(!eq){alert('No encontrado');return;}
    document.getElementById('eq-modal-title').textContent='Editar Equipo';
    document.getElementById('eq-desc').value=eq.descripcion;
    document.getElementById('eq-codigo').value=eq.codigo||'';
    document.getElementById('eq-cat').value=eq.categoria;
    document.getElementById('eq-edit-id').value=eqId;
    document.getElementById('eq-delete-btn').style.display='';
    (eq.intervenciones||[]).forEach(iv=>addFreqRow(iv.frecuencia,iv.ultima_fecha,iv.tarea||''));
  } else { document.getElementById('eq-desc').value=''; document.getElementById('eq-codigo').value=''; document.getElementById('eq-cat').value='ALTO'; addFreqRow(); }
  document.getElementById('eq-modal-overlay').classList.add('on');
}
function addFreqRow(freq='',fecha='',tarea=''){
  const wrap=document.getElementById('eq-freq-list'), div=document.createElement('div');
  div.className='freq-item';
  div.innerHTML=`<div class="form-group"><label>Frecuencia</label><select class="form-control freq-sel">${['MENSUAL','BIMENSUAL','TRIMESTRAL','CUATRIMESTRAL','SEMESTRAL','ANUAL','BIANUAL'].map(f=>`<option value="${f}" ${f===freq?'selected':''}>${f}</option>`).join('')}</select></div>
  <div class="form-group"><label>Última intervención</label><input type="date" class="form-control freq-fecha" value="${fecha||''}"></div>
  <button type="button" style="background:transparent;border:none;color:var(--red);cursor:pointer;font-size:18px;padding:0 4px;margin-bottom:2px;" onclick="this.parentElement.remove()">✕</button>
  <div class="form-group freq-tarea-wrap"><label>Tarea a realizar</label><input type="text" class="form-control freq-tarea" placeholder="Ej: Lubricación de rodamientos, cambio de filtros..." value="${tarea||''}"></div>`;
  wrap.appendChild(div);
}
function guardarEquipo(){
  const desc=document.getElementById('eq-desc').value.trim(), codigo=document.getElementById('eq-codigo').value.trim();
  const cat=document.getElementById('eq-cat').value, aId=document.getElementById('eq-area-sel').value;
  const editId=document.getElementById('eq-edit-id').value;
  if(!desc){ alert('La descripción es requerida'); return; }
  const intervenciones=[...document.querySelectorAll('#eq-freq-list .freq-item')].map(row=>({ frecuencia:row.querySelector('.freq-sel').value, dias_ciclo:FREQ_DIAS[row.querySelector('.freq-sel').value]||30, ultima_fecha:row.querySelector('.freq-fecha').value||null, tarea:row.querySelector('.freq-tarea').value||'' })).filter(iv=>iv.frecuencia);
  const eq={id:editId?parseInt(editId):Date.now(),categoria:cat,descripcion:desc,codigo,intervenciones};
  saveEquipo(aId,eq); cambiarArea(currentArea); closeEqModal(); alert('✅ Equipo guardado');
}
function eliminarEquipo(){ const editId=document.getElementById('eq-edit-id').value; if(!editId) return; if(!confirm('¿Eliminar este equipo?')) return; deleteEquipo(currentArea,parseInt(editId)); cambiarArea(currentArea); closeEqModal(); }
function closeEqModal(e){ if(!e) document.getElementById('eq-modal-overlay').classList.remove('on'); }

async function renderAreas(){
  const areas=getAreas();
  for(const a of areas){ if(!_equiposCache[a.id]) await fetchEquipos(a.id); }
  document.getElementById('areas-grid').innerHTML=areas.map(a=>{
    const eqs=getEquipos(a.id), v=countVencidos(eqs);
    return `<div class="area-card ${a.id===currentArea?'active-area':''}" style="border-top:3px solid ${a.color};" onclick="cambiarArea('${a.id}');goPage('dashboard',document.querySelector('.nav-item'))">
      <div class="area-card-actions"><button class="btn-icon" onclick="event.stopPropagation();openAreaModal('${a.id}')" title="Editar">✏️</button></div>
      <div class="area-card-icon">${a.icono}</div><div class="area-card-name">${a.nombre}</div>
      <div class="area-card-count">${eqs.length} equipos${v>0?` · <span style="color:var(--red);">${v} vencidos</span>`:''}</div>
    </div>`;
  }).join('');
}
function openAreaModal(aId){
  document.getElementById('area-nombre').value=''; document.getElementById('area-icono').value='🏭'; document.getElementById('area-color').value='#3b82f6';
  document.getElementById('area-edit-id').value=''; document.getElementById('area-delete-btn').style.display='none'; document.getElementById('area-modal-title').textContent='Nueva Área';
  if(aId){ const a=getAreas().find(x=>x.id===aId); if(!a) return; document.getElementById('area-nombre').value=a.nombre; document.getElementById('area-icono').value=a.icono; document.getElementById('area-color').value=a.color; document.getElementById('area-edit-id').value=aId; document.getElementById('area-delete-btn').style.display=''; document.getElementById('area-modal-title').textContent='Editar Área'; }
  document.getElementById('area-modal-overlay').classList.add('on');
}
async function guardarArea(){
  const nombre=document.getElementById('area-nombre').value.trim(), icono=document.getElementById('area-icono').value.trim()||'🏭', color=document.getElementById('area-color').value, editId=document.getElementById('area-edit-id').value;
  if(!nombre){ alert('Nombre requerido'); return; }
  let areas=getAreas();
  if(editId) areas=areas.map(a=>a.id===editId?{...a,nombre,icono,color}:a);
  else areas.push({id:'AREA_'+Date.now(),nombre,icono,color});
  lsSet('mtto_areas',areas);
  buildAreaSelectors(); await renderAreas(); closeAreaModal();
}

async function eliminarArea(){ const editId=document.getElementById('area-edit-id').value; if(!editId||editId==='LB'){alert('No se puede eliminar el área base.');return;} if(!confirm('¿Eliminar esta área y todos sus equipos?')) return; let areas=getAreas().filter(a=>a.id!==editId); lsSet('mtto_areas',areas); buildAreaSelectors(); if(currentArea===editId) await cambiarArea('LB'); await renderAreas(); closeAreaModal(); }

async function renderGraficas(){
  const filtArea=document.getElementById('graf-area').value, areas=getAreas();
  for(const a of areas){ if(!_equiposCache[a.id]) await fetchEquipos(a.id); }
  const aStats=areas.map(a=>{ const eqs=getEquipos(a.id); let v=0,p=0,ok=0; eqs.forEach(e=>calcIntervenciones(e.intervenciones).forEach(i=>{ if(i.estado==='VENCIDO')v++;else if(i.estado==='PROXIMO')p++;else if(i.estado==='OK')ok++; })); return {a,v,p,ok,tot:v+p+ok}; });
  document.getElementById('chart-areas').innerHTML=aStats.map(s=>{
    const pV=s.tot>0?Math.round(s.v/s.tot*100):0, pP=s.tot>0?Math.round(s.p/s.tot*100):0, pOk=s.tot>0?Math.round(s.ok/s.tot*100):0;
    return `<div class="bar-row" style="margin-bottom:8px;"><div class="bar-label" style="width:120px;font-size:10px;">${s.a.icono} ${s.a.nombre.substring(0,14)}</div>
      <div style="flex:1;"><div style="display:flex;height:20px;border-radius:4px;overflow:hidden;background:var(--s3);">
        ${s.v>0?`<div style="width:${pV}%;background:var(--red);display:flex;align-items:center;justify-content:center;"><span style="font-size:9px;color:#fff;font-weight:700;">${s.v}</span></div>`:''}
        ${s.p>0?`<div style="width:${pP}%;background:var(--yellow);display:flex;align-items:center;justify-content:center;"><span style="font-size:9px;color:#000;font-weight:700;">${s.p}</span></div>`:''}
        ${s.ok>0?`<div style="width:${pOk}%;background:var(--green);display:flex;align-items:center;justify-content:center;"><span style="font-size:9px;color:#fff;font-weight:700;">${s.ok}</span></div>`:''}
      </div></div></div>`;
  }).join('')+`<div style="display:flex;gap:12px;margin-top:8px;font-size:11px;color:var(--td);">
    <span><span style="display:inline-block;width:10px;height:10px;background:var(--red);border-radius:2px;margin-right:4px;"></span>Vencido</span>
    <span><span style="display:inline-block;width:10px;height:10px;background:var(--yellow);border-radius:2px;margin-right:4px;"></span>Próximo</span>
    <span><span style="display:inline-block;width:10px;height:10px;background:var(--green);border-radius:2px;margin-right:4px;"></span>OK</span></div>`;
  const td=filtArea?getEquipos(filtArea):DATA;
  document.getElementById('chart-cumpl').innerHTML=['ALTO','MEDIO','BAJO'].map(c=>{
    const eqs=td.filter(e=>e.categoria===c); let tot=0,ok=0;
    eqs.forEach(e=>calcIntervenciones(e.intervenciones).forEach(i=>{ tot++; if(i.estado==='OK')ok++; }));
    const pct=tot>0?Math.round(ok/tot*100):0;
    const col={ALTO:'var(--red)',MEDIO:'var(--yellow)',BAJO:'var(--green)'}[c];
    return `<div class="cumpl-row"><div class="cumpl-label">${c}</div><div class="cumpl-track"><div class="cumpl-fill" style="width:${pct}%;background:${col};"><span>${pct}%</span></div></div><span style="font-size:11px;color:var(--td);width:50px;">${ok}/${tot}</span></div>`;
  }).join('');
  const regs=getRegistrosSync(); const cntM=new Array(12).fill(0);
  regs.forEach(r=>{ if(r.fecha) cntM[new Date(r.fecha+'T00:00:00').getMonth()]++; });
  const maxM=Math.max(...cntM,1);
  document.getElementById('chart-meses').innerHTML=['Ene','Feb','Mar','Abr','May','Jun','Jul','Ago','Sep','Oct','Nov','Dic'].map((m,i)=>`<div class="bar-row"><div class="bar-label">${m}</div><div class="bar-track"><div class="bar-fill" style="width:${Math.round(cntM[i]/maxM*100)}%;background:var(--blue);"><span>${cntM[i]}</span></div></div></div>`).join('');
  const prx30=[]; (filtArea?getEquipos(filtArea):DATA).forEach(e=>calcIntervenciones(e.intervenciones).forEach(iv=>{ if(iv.dias_para_proxima>=0&&iv.dias_para_proxima<=30) prx30.push(iv.dias_para_proxima); }));
  const cs=[0,0,0,0]; prx30.forEach(d=>{ if(d<=7)cs[0]++;else if(d<=14)cs[1]++;else if(d<=21)cs[2]++;else cs[3]++; });
  const maxS=Math.max(...cs,1);
  document.getElementById('chart-proximas30').innerHTML=['Sem 1 (1-7d)','Sem 2 (8-14d)','Sem 3 (15-21d)','Sem 4 (22-30d)'].map((s,i)=>`<div class="bar-row"><div class="bar-label" style="width:120px;font-size:10px;">${s}</div><div class="bar-track"><div class="bar-fill" style="width:${Math.round(cs[i]/maxS*100)}%;background:${'#ef4444,#f59e0b,#8b5cf6,#3b82f6'.split(',')[i]};"><span>${cs[i]}</span></div></div></div>`).join('');
  document.getElementById('chart-tabla-areas').innerHTML=`<table style="width:100%;border-collapse:collapse;"><thead><tr style="background:var(--s2);"><th style="padding:8px 12px;font-size:11px;color:var(--td);text-align:left;">Área</th><th style="padding:8px 12px;font-size:11px;color:var(--td);text-align:center;">Equipos</th><th style="padding:8px 12px;font-size:11px;color:var(--td);text-align:center;color:var(--red);">Venc.</th><th style="padding:8px 12px;font-size:11px;color:var(--td);text-align:center;color:var(--yellow);">Próx.</th><th style="padding:8px 12px;font-size:11px;color:var(--td);text-align:center;color:var(--green);">OK</th><th style="padding:8px 12px;font-size:11px;color:var(--td);text-align:center;">Cumplim.</th></tr></thead><tbody>${aStats.map(s=>{ const tot=s.v+s.p+s.ok; const pct=tot>0?Math.round(s.ok/tot*100):0; const col=pct>=80?'var(--green)':pct>=50?'var(--yellow)':'var(--red)'; return `<tr><td style="padding:8px 12px;border-top:1px solid var(--bd);font-size:12px;">${s.a.icono} <b style="color:var(--tb);">${s.a.nombre}</b></td><td style="padding:8px 12px;border-top:1px solid var(--bd);text-align:center;font-size:12px;">${getEquipos(s.a.id).length}</td><td style="padding:8px 12px;border-top:1px solid var(--bd);text-align:center;font-size:12px;color:var(--red);">${s.v}</td><td style="padding:8px 12px;border-top:1px solid var(--bd);text-align:center;font-size:12px;color:var(--yellow);">${s.p}</td><td style="padding:8px 12px;border-top:1px solid var(--bd);text-align:center;font-size:12px;color:var(--green);">${s.ok}</td><td style="padding:8px 12px;border-top:1px solid var(--bd);text-align:center;"><span style="font-size:12px;font-weight:700;color:${col};">${pct}%</span></td></tr>`; }).join('')}</tbody></table>`;
}

let _actRows=[], _actCache=[], _actView=[], actPage=1, actVista='lista', actSemSel=null, actTipo='mtto'; const ACT_PER=25;
let actMesSel=(function(){ const d=new Date(); return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0'); })();
async function fetchActs(){
  try{ const r=await fetch('/api/actividades'); const d=await r.json(); _actCache=Array.isArray(d)?d:[]; }
  catch(e){ _actCache=[]; }
  return _actCache;
}
function actEstado(a){
  if(a.fecha_ejec) return 'EJECUTADA';
  return (a.fecha && new Date(a.fecha+'T00:00:00')<TODAY)?'ATRASADA':'PENDIENTE';
}
function _fillSel(id,vals,first){
  const el=document.getElementById(id), cur=el.value;
  el.innerHTML='<option value="">'+first+'</option>'+vals.map(v=>'<option value="'+_esc(v.v)+'">'+_esc(v.l)+'</option>').join('');
  el.value=vals.some(v=>v.v===cur)?cur:'';
}
async function planVencidas(){
  const areas=getAreas(), out=[], mapA={LB:'BENEFICIO',CO:'CORRALES',DS:'DESPOSTE',AMB:'AMBIENTAL',LOG:'LOGISTICA',SERV:'SERVICIOS'};
  for(const a of areas){ if(!_equiposCache[a.id]) await fetchEquipos(a.id); }
  areas.forEach(a=>getEquipos(a.id).forEach(e=>{
    calcIntervenciones(e.intervenciones).forEach(iv=>{
      if(iv.estado==='SIN'||!iv.proxima_fecha) return;
      const c=String(e.categoria||'').toUpperCase();
      out.push({id:'P-'+a.id+'-'+e.id+'-'+iv.frecuencia,origen:'PLAN',fecha:iv.proxima_fecha,equipo:e.descripcion,actividad:'Plan preventivo '+iv.frecuencia+(iv.tarea?': '+iv.tarea:''),criticidad:c==='ALTO'?'ALTA':c==='MEDIO'?'MEDIA':'BAJA',rime:'',area:mapA[a.id]||String(a.nombre).toUpperCase(),clasificacion:'PLAN PREVENTIVO',especialidad:'',responsable:'',supervisor:'',fecha_ejec:'',observaciones:'',area_id:a.id,eq_id:e.id});
    });
  }));
  return out;
}
function _actEstadoTxt(a){ const e=actEstado(a); return e==='EJECUTADA'?'Ejecutada':e==='ATRASADA'?'Atrasada ('+actDiasAtraso(a)+' d)':'Pendiente'; }
function _actTituloVista(){
  if(actTipo==='glpi'&&actVista!=='mes') return 'Solicitudes GLPI';
  if(actVista!=='mes') return 'Lista de actividades';
  let t='Actividades de '+new Date(parseInt(actMesSel.slice(0,4)),parseInt(actMesSel.slice(5,7))-1,1).toLocaleDateString('es-CO',{month:'long',year:'numeric'});
  if(actSemSel) t+=' (semana desde el '+fmtDate(actSemSel)+')';
  return t;
}
function descargarActsCSV(){
  const rows=_actRows; if(!rows.length){ alert('No hay actividades para descargar con estos filtros.'); return; }
  const NL=String.fromCharCode(10), CR=String.fromCharCode(13);
  const q=v=>'"'+String(v==null?'':v).split(CR).join(' ').split(NL).join(' ').split('"').join('""')+'"';
  const head=['ID','Fecha programada','Equipo o dependencia','Actividad','Area','Clasificacion','Criticidad','RIME','Especialidad','Responsable','Supervisor','Fecha ejecucion','Estado','Observaciones'];
  const lines=['sep=;',head.map(q).join(';')];
  rows.forEach(a=>lines.push([(a.origen==='PLAN'?'':a.id),a.fecha,a.equipo,a.actividad,a.area,a.clasificacion,a.criticidad,a.rime,a.especialidad,a.responsable,a.supervisor,a.fecha_ejec,_actEstadoTxt(a),a.observaciones].map(q).join(';')));
  const blob=new Blob([String.fromCharCode(65279)+lines.join(NL)],{type:'text/csv;charset=utf-8;'});
  const url=URL.createObjectURL(blob), l=document.createElement('a');
  l.href=url; l.download=(actTipo==='glpi'?'GLPI_':'Actividades_')+(actVista==='mes'?(actSemSel?'semana_'+actSemSel:'mes_'+actMesSel):'lista')+'_'+rows.length+'_actividades.csv';
  document.body.appendChild(l); l.click(); document.body.removeChild(l); setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function descargarActsPDF(){
  const rows=_actRows; if(!rows.length){ alert('No hay actividades para descargar con estos filtros.'); return; }
  const win=window.open('','_blank');
  if(!win){ alert('El navegador bloqueó la ventana. Permite ventanas emergentes e intenta de nuevo.'); return; }
  const cfg=getConfig();
  const tr=rows.map(a=>'<tr><td>'+fmtDate(a.fecha)+'</td><td>'+_esc(a.equipo)+'</td><td>'+_esc(a.actividad)+'</td><td>'+_esc(a.area)+'</td><td>'+_esc(a.clasificacion)+'</td><td>'+_esc(a.criticidad)+(a.rime?' '+_esc(a.rime):'')+'</td><td>'+_esc(a.responsable)+'</td><td>'+(a.fecha_ejec?fmtDate(a.fecha_ejec):'')+'</td><td>'+_actEstadoTxt(a)+'</td></tr>').join('');
  win.document.write('<!DOCTYPE html><html><head><meta charset="UTF-8"><title>Actividades de mantenimiento</title><style>body{font-family:Arial,sans-serif;margin:0;padding:16px;color:#1a2233;}h1{font-size:16px;margin:0 0 4px;}p{font-size:10px;color:#5b6678;margin:0 0 10px;}table{width:100%;border-collapse:collapse;}th{background:#e8edf5;text-align:left;font-size:9px;padding:5px;border:1px solid #c9d2e0;}td{font-size:9px;padding:4px 5px;border:1px solid #d5dce8;vertical-align:top;}tr{page-break-inside:avoid;}@page{size:A4 landscape;margin:10mm;}</style></head><body><h1>'+_esc(_actTituloVista())+'</h1><p>'+_esc(cfg.empresa||'Planta de Beneficio')+' · '+rows.length+' actividades · Generado el '+fmtDate(TODAY.toISOString().split('T')[0])+'</p><table><thead><tr><th>Fecha prog.</th><th>Equipo</th><th>Actividad</th><th>Área</th><th>Clasif.</th><th>Criticidad / RIME</th><th>Responsable</th><th>Ejecución</th><th>Estado</th></tr></thead><tbody>'+tr+'</tbody></table></body></html>');
  win.document.close();
  setTimeout(()=>{ win.focus(); win.print(); },500);
}
function _parseCSV(txt){
  const NL=String.fromCharCode(10), CR=String.fromCharCode(13);
  if(txt.charCodeAt(0)===65279) txt=txt.slice(1);
  const ls0=txt.split(NL);
  let sk=0; if(ls0[0].toLowerCase().indexOf('sep=')===0) sk=1;
  const hdr=(ls0[sk]||'').split(CR).join('');
  const delim=(hdr.split(';').length>=hdr.split(',').length)?';':',';
  const body=ls0.slice(sk).join(NL);
  const rows=[]; let row=[], cur='', q=false;
  for(let i=0;i<body.length;i++){
    const c=body[i];
    if(q){ if(c==='"'){ if(body[i+1]==='"'){ cur+='"'; i++; } else q=false; } else cur+=c; }
    else if(c==='"') q=true;
    else if(c===delim){ row.push(cur); cur=''; }
    else if(c===NL){ row.push(cur); rows.push(row); row=[]; cur=''; }
    else if(c!==CR) cur+=c;
  }
  if(cur!==''||row.length){ row.push(cur); rows.push(row); }
  return rows;
}
function _normFecha(v){
  v=String(v||'').trim(); if(!v) return '';
  const p=v.split(' ')[0].split('/').join('-').split('.').join('-').split('-');
  if(p.length!==3||p.some(x=>x===''||isNaN(x))) return null;
  let y,m,d;
  if(p[0].length===4){ y=+p[0]; m=+p[1]; d=+p[2]; } else if(p[2].length===4){ d=+p[0]; m=+p[1]; y=+p[2]; } else return null;
  if(m<1||m>12||d<1||d>31) return null;
  return y+'-'+String(m).padStart(2,'0')+'-'+String(d).padStart(2,'0');
}
async function subirActs(inp){
  const f=inp.files[0]; inp.value=''; if(!f) return;
  const nm=f.name.toLowerCase();
  if(nm.endsWith('.xlsx')||nm.endsWith('.xls')){ alert('Guarda el archivo como CSV (Archivo > Guardar como > CSV) y súbelo de nuevo.'); return; }
  const t=_parseCSV(await f.text());
  if(!t.length){ alert('El archivo está vacío.'); return; }
  const H=t[0].map(h=>String(h).trim().toLowerCase());
  const iId=H.indexOf('id');
  if(iId<0){ alert('El archivo no tiene la columna ID. Usa el Excel descargado desde Actividades.'); return; }
  const cols={fecha_ejec:H.indexOf('fecha ejecucion'),responsable:H.indexOf('responsable'),supervisor:H.indexOf('supervisor'),observaciones:H.indexOf('observaciones')};
  await fetchActs();
  const cambios=[], errores=[]; let sinId=0, noEnc=0, igual=0;
  t.slice(1).forEach((r,n)=>{
    if(r.every(c=>String(c).trim()==='')) return;
    const id=parseInt(r[iId]); if(!id){ sinId++; return; }
    const a=_actCache.find(x=>x.id===id); if(!a){ noEnc++; return; }
    const nuevo={}; let ok=true;
    if(cols.fecha_ejec>=0){ const d=_normFecha(r[cols.fecha_ejec]); if(d===null){ errores.push('Fila '+(n+2)+': fecha de ejecución no válida'); ok=false; } else nuevo.fecha_ejec=d; }
    ['responsable','supervisor','observaciones'].forEach(k=>{ if(cols[k]>=0) nuevo[k]=String(r[cols[k]]||'').trim(); });
    if(!ok) return;
    const dif=Object.keys(nuevo).filter(k=>String(a[k]||'')!==nuevo[k]);
    if(dif.length) cambios.push({a,nuevo,dif}); else igual++;
  });
  const NL=String.fromCharCode(10);
  if(!cambios.length){ alert('No hay cambios para guardar.'+NL+'Sin cambios: '+igual+(errores.length?NL+'Con error: '+errores.length+NL+errores.slice(0,5).join(NL):'')); return; }
  const conEj=cambios.filter(c=>c.dif.includes('fecha_ejec')&&c.nuevo.fecha_ejec).length;
  let msg='Se actualizarán '+cambios.length+' actividades ('+conEj+' con fecha de ejecución).'+NL+'Sin cambios: '+igual;
  if(sinId||noEnc) msg+=NL+'Omitidas (sin ID o no encontradas): '+(sinId+noEnc);
  if(errores.length) msg+=NL+'Con error (no se guardan): '+errores.length+NL+errores.slice(0,5).join(NL);
  msg+=NL+NL+'¿Guardar los cambios?';
  if(!confirm(msg)) return;
  let okN=0, failN=0;
  for(let i=0;i<cambios.length;i+=10){
    await Promise.all(cambios.slice(i,i+10).map(async c=>{
      try{ const r=await fetch('/api/actividades',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(Object.assign({},c.a,c.nuevo))}); if(r.ok) okN++; else failN++; }
      catch(e){ failN++; }
    }));
  }
  await renderActividades();
  alert('Actividades actualizadas: '+okN+(failN?NL+'No se pudieron guardar: '+failN:''));
}
function setActVista(v){
  actVista=v; actPage=1; actSemSel=null;
  document.getElementById('act-v-lista').classList.toggle('on',v==='lista');
  document.getElementById('act-v-mes').classList.toggle('on',v==='mes');
  document.getElementById('act-mes').style.display=v==='mes'?'none':'';
  renderActTabla();
}
function actMesNav(d){
  const y=parseInt(actMesSel.slice(0,4)), m=parseInt(actMesSel.slice(5,7))-1+d, dt=new Date(y,m,1);
  actMesSel=dt.getFullYear()+'-'+String(dt.getMonth()+1).padStart(2,'0'); actSemSel=null; actPage=1; renderActTabla();
}
function actSelSem(k){ actSemSel=(actSemSel===k)?null:k; actPage=1; renderActTabla(); }
function actDiasAtraso(a){ return Math.round((TODAY-new Date(a.fecha+'T00:00:00'))/864e5); }
async function renderActividades(){
  await fetchActs();
  let plan=[]; try{ plan=await planVencidas(); }catch(e){ plan=[]; }
  _actView=_actCache.concat(plan);
  const uniq=k=>Array.from(new Set(_actView.map(a=>a[k]).filter(Boolean))).sort();
  _fillSel('act-area',uniq('area').map(v=>({v,l:v})),'Todas las áreas');
  _fillSel('act-clas',uniq('clasificacion').map(v=>({v,l:v})),'Toda clasificación');
  _fillSel('act-resp',uniq('responsable').map(v=>({v,l:v})),'Todo responsable');
  const meses=Array.from(new Set(_actView.map(a=>String(a.fecha||'').slice(0,7)).filter(Boolean))).sort().reverse();
  _fillSel('act-mes',meses.map(m=>({v:m,l:new Date(m+'-01T00:00:00').toLocaleDateString('es-CO',{month:'long',year:'numeric'})})),'Todos los meses');
  document.getElementById('act-dl-resp').innerHTML=Array.from(new Set(_actCache.flatMap(a=>[a.responsable,a.supervisor]).filter(Boolean))).sort().map(n=>'<option value="'+_esc(n)+'">').join('');
  renderActTabla();
}
function renderActTabla(){
  const fa=document.getElementById('act-area').value, fe=document.getElementById('act-estado').value, fc=document.getElementById('act-clas').value, fr=document.getElementById('act-resp').value, fm=document.getElementById('act-mes').value, q=document.getElementById('act-q').value.toLowerCase();
  let rows=_actView.filter(a=>{
    if((a.origen==='GLPI')!==(actTipo==='glpi')) return false;
    if(fa&&a.area!==fa) return false;
    if(fc&&a.clasificacion!==fc) return false;
    if(fr&&a.responsable!==fr) return false;
    if(actVista==='lista'&&fm&&String(a.fecha||'').slice(0,7)!==fm) return false;
    if(fe&&actEstado(a)!==fe) return false;
    if(actVista==='lista'&&a.origen==='PLAN'&&actEstado(a)!=='ATRASADA') return false;
    if(q&&!(String(a.equipo).toLowerCase().includes(q)||String(a.actividad).toLowerCase().includes(q))) return false;
    return true;
  });
  document.getElementById('act-mes-box').style.display=actVista==='mes'?'block':'none';
  if(actVista==='mes'){
    const ym=actMesSel, y=parseInt(ym.slice(0,4)), m=parseInt(ym.slice(5,7))-1;
    document.getElementById('act-mes-title').textContent=new Date(y,m,1).toLocaleDateString('es-CO',{month:'long',year:'numeric'});
    const delMes=rows.filter(a=>String(a.fecha||'').slice(0,7)===ym);
    const iso=d=>d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
    const ini=new Date(y,m,1), fin=new Date(y,m+1,0);
    let cur=new Date(ini); while(cur.getDay()!==1) cur.setDate(cur.getDate()-1);
    const sems=[]; let n=1;
    while(cur<=fin){
      const a0=new Date(cur), b0=new Date(cur); b0.setDate(b0.getDate()+6);
      const d1=a0<ini?ini:a0, d2=b0>fin?fin:b0;
      const li=delMes.filter(a=>a.fecha>=iso(d1)&&a.fecha<=iso(d2));
      sems.push({n:n++,k:iso(d1),d1,d2,li});
      cur.setDate(cur.getDate()+7);
    }
    const mxs=Math.max(1,...sems.map(w=>w.li.length));
    document.getElementById('act-semanas').innerHTML=sems.map(w=>{
      let e=0,p=0,t=0; w.li.forEach(a=>{ const st=actEstado(a); if(st==='EJECUTADA')e++; else if(st==='ATRASADA')t++; else p++; });
      const por={}; w.li.forEach(a=>{ por[a.area]=(por[a.area]||0)+1; });
      const top=Object.entries(por).sort((x,y)=>y[1]-x[1]).slice(0,3).map(x=>x[0].substring(0,9)+' '+x[1]).join(' · ');
      const sel=actSemSel===w.k;
      return '<div onclick="actSelSem(&#39;'+w.k+'&#39;)" style="cursor:pointer;background:var(--s1);border:1px solid '+(sel?'var(--blue)':'var(--bd)')+';border-top:3px solid '+(sel?'var(--blue)':'var(--bd2)')+';border-radius:10px;padding:12px;">'
        +'<div style="font-size:11px;font-weight:700;color:var(--blue);">Semana '+w.n+'</div>'
        +'<div style="font-size:10px;color:var(--td);margin-bottom:4px;">'+w.d1.getDate()+' - '+w.d2.getDate()+' '+w.d2.toLocaleDateString('es-CO',{month:'short'})+'</div>'
        +'<div style="font-size:26px;font-weight:800;color:var(--tb);">'+w.li.length+' <span style="font-size:10px;font-weight:400;color:var(--td);">actividades</span></div>'
        +'<div style="height:6px;background:var(--s3);border-radius:3px;margin:6px 0;overflow:hidden;"><div style="width:'+Math.round(w.li.length/mxs*100)+'%;height:100%;background:var(--blue);"></div></div>'
        +'<div style="font-size:10px;color:var(--td);">✅ '+e+' · ⚠ '+p+' · 🔴 '+t+'</div>'
        +'<div style="font-size:10px;color:var(--td);margin-top:3px;min-height:12px;">'+_esc(top)+'</div></div>';
    }).join('');
    rows=delMes;
    if(actSemSel){ const w=sems.find(x=>x.k===actSemSel); if(w) rows=w.li; else actSemSel=null; }
  }
  const rk={ATRASADA:0,PENDIENTE:1,EJECUTADA:2};
  rows.sort((x,y)=>{ const sx=actEstado(x), sy=actEstado(y); if(rk[sx]!==rk[sy]) return rk[sx]-rk[sy]; if(sx==='EJECUTADA') return String(y.fecha_ejec).localeCompare(String(x.fecha_ejec)); return String(x.fecha).localeCompare(String(y.fecha)); });
  _actRows=rows;
  let ej=0,pe=0,at=0; rows.forEach(a=>{ const s=actEstado(a); if(s==='EJECUTADA')ej++; else if(s==='ATRASADA')at++; else pe++; });
  const prg=rows.filter(a=>a.origen!=='PLAN'&&(actTipo==='glpi'||a.origen!=='GLPI')), prgEj=prg.filter(a=>actEstado(a)==='EJECUTADA').length;
  const pct=prg.length?Math.round(prgEj/prg.length*100):0;
  const kp=(v,l,c)=>'<div class="stat-card '+c+'"><div class="stat-val">'+v+'</div><div class="stat-lbl">'+l+'</div></div>';
  document.getElementById('act-kpis').innerHTML=kp(rows.length,'Actividades','blue')+kp(ej,'Ejecutadas','green')+kp(pe,'Pendientes','yellow')+kp(at,'Atrasadas','red')+kp(pct+'%','Cumplimiento','blue');
  const pages=Math.ceil(rows.length/ACT_PER)||1; if(actPage>pages) actPage=pages;
  const slice=rows.slice((actPage-1)*ACT_PER,actPage*ACT_PER);
  const stC={EJECUTADA:'st-ok',PENDIENTE:'st-proximo',ATRASADA:'st-vencido'}, stL={EJECUTADA:'✅ Ejecutada',PENDIENTE:'⚠ Pendiente',ATRASADA:'🔴 Atrasada'};
  const crC={ALTA:'cat-alto',MEDIA:'cat-medio',BAJA:'cat-bajo'};
  document.getElementById('act-tbody').innerHTML=slice.map(a=>{
    const s=actEstado(a), eq=String(a.equipo||''), ac=String(a.actividad||'');
    return '<tr><td style="font-size:11px;white-space:nowrap;">'+fmtDate(a.fecha)+'</td>'
      +'<td><div class="eq-name" title="'+_esc(eq)+'">'+_esc(eq.substring(0,38))+(eq.length>38?'...':'')+'</div></td>'
      +'<td style="font-size:11px;" title="'+_esc(ac)+'">'+_esc(ac.substring(0,60))+(ac.length>60?'...':'')+'</td>'
      +'<td style="font-size:11px;">'+_esc(a.area)+'</td>'
      +'<td><span class="freq-tag">'+_esc(a.clasificacion||'--')+'</span></td>'
      +'<td>'+(a.criticidad?'<span class="cat-badge '+(crC[a.criticidad]||'')+'">'+_esc(a.criticidad)+(a.rime?' · '+_esc(a.rime):'')+'</span>':'--')+'</td>'
      +'<td style="font-size:11px;">'+_esc(a.responsable||'--')+'</td>'
      +'<td style="font-size:11px;white-space:nowrap;">'+(a.fecha_ejec?fmtDate(a.fecha_ejec):'--')+'</td>'
      +'<td><span class="status-badge '+stC[s]+'">'+stL[s]+(s==='ATRASADA'?' · '+actDiasAtraso(a)+' d':'')+'</span></td>'
      +'<td>'+(a.origen==='PLAN'?'<button class="btn-icon" onclick="irRegistrar(&#39;'+a.area_id+'&#39;,'+a.eq_id+',&#39;'+String(a.id).split('-').pop()+'&#39;)" title="Registrar ejecución">📝</button>':'<button class="btn-icon" onclick="openActModal('+a.id+')" title="Editar">✏️</button>')+'</td></tr>';
  }).join('')||'<tr><td colspan="10" class="empty">Sin resultados</td></tr>';
  document.getElementById('act-info').textContent=rows.length+' actividades (pág '+actPage+'/'+pages+')';
  let pg='';
  if(actPage>1) pg+='<button class="pg-btn" onclick="actPage='+(actPage-1)+';renderActTabla()">←</button>';
  for(let p=Math.max(1,actPage-2);p<=Math.min(pages,actPage+2);p++) pg+='<button class="pg-btn '+(p===actPage?'on':'')+'" onclick="actPage='+p+';renderActTabla()">'+p+'</button>';
  if(actPage<pages) pg+='<button class="pg-btn" onclick="actPage='+(actPage+1)+';renderActTabla()">→</button>';
  document.getElementById('act-pages').innerHTML=pg;
}
let _actResp=[];
function pintarResp(){
  document.getElementById('act-resp-chips').innerHTML=_actResp.map((n,i)=>'<span style="font-size:11px;padding:3px 8px;border-radius:10px;background:rgba(59,130,246,.15);color:var(--tb);">'+_esc(n)+' <a href="#" style="color:var(--red);text-decoration:none;font-weight:700;" onclick="quitarResp('+i+');return false;">&times;</a></span>').join('');
  document.getElementById('act-f-resp').value=_actResp.join(' / ');
}
function addResp(){ const s=document.getElementById('act-resp-sel'); if(s.value&&_actResp.indexOf(s.value)<0){ _actResp.push(s.value); pintarResp(); } s.value=''; }
function quitarResp(i){ _actResp.splice(i,1); pintarResp(); }
async function openActModal(id){
  const a=id?_actCache.find(x=>x.id===id):null, g=k=>document.getElementById(k);
  let nombres=[]; try{ nombres=(await getTecnicos()).filter(t=>t.activo!==false).map(t=>t.nombre); }catch(e){}
  g('act-resp-sel').innerHTML='<option value="">-- Seleccionar técnico --</option>'+nombres.map(n=>'<option>'+_esc(n)+'</option>').join('');
  const supV=a?(a.supervisor||''):''; const supN=(supV&&nombres.indexOf(supV)<0)?nombres.concat([supV]):nombres;
  g('act-f-sup').innerHTML='<option value="">-- Sin supervisor --</option>'+supN.map(n=>'<option'+(n===supV?' selected':'')+'>'+_esc(n)+'</option>').join('');
  _actResp=a&&a.responsable?String(a.responsable).split(' / ').map(x=>x.trim()).filter(Boolean):[]; pintarResp();
  const _ses0=window._ses||{}, _total=(_ses0.rol==='admin')||(nivelSec('actividades')==='total')||(nivelSec('glpi')==='total');
  ['act-f-fecha','act-f-equipo','act-f-actividad','act-f-area','act-f-clas','act-f-crit','act-f-rime','act-f-esp','act-f-sup'].forEach(k=>{ g(k).disabled=!!a&&!_total; });
  g('act-modal-title').textContent=a?'Editar actividad':'Nueva actividad';
  g('act-id').value=a?a.id:''; g('act-origen').value=a?(a.origen||'MANUAL'):(actTipo==='glpi'?'GLPI':'MANUAL');
  g('act-f-fecha').value=a?a.fecha:TODAY.toISOString().split('T')[0]; g('act-f-ejec').value=a?a.fecha_ejec:'';
  g('act-f-equipo').value=a?a.equipo:''; g('act-f-actividad').value=a?a.actividad:'';
  g('act-f-area').value=a?a.area:'BENEFICIO'; g('act-f-clas').value=a?a.clasificacion:(actTipo==='glpi'?'GLPI':'');
  g('act-f-crit').value=a?a.criticidad:''; g('act-f-rime').value=a?a.rime:'';
  g('act-f-esp').value=a?a.especialidad:'';
  g('act-f-obs').value=a?a.observaciones:'';
  g('act-delete-btn').style.display=a?'block':'none';
  g('act-modal-overlay').classList.add('on');
}
function closeActModal(){ document.getElementById('act-modal-overlay').classList.remove('on'); }
async function guardarActividad(){
  const g=k=>document.getElementById(k).value.trim();
  if(!g('act-f-fecha')||!g('act-f-equipo')||!g('act-f-actividad')){ alert('Completa fecha, equipo y actividad (*)'); return; }
  const body={id:parseInt(g('act-id'))||0,fecha:g('act-f-fecha'),equipo:g('act-f-equipo'),actividad:g('act-f-actividad'),criticidad:g('act-f-crit'),rime:g('act-f-rime'),area:g('act-f-area'),clasificacion:g('act-f-clas'),especialidad:g('act-f-esp'),responsable:g('act-f-resp'),supervisor:g('act-f-sup'),fecha_ejec:g('act-f-ejec'),observaciones:g('act-f-obs'),origen:g('act-origen')||'MANUAL'};
  try{
    const r=await fetch('/api/actividades',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    if(!r.ok) throw new Error('Error '+r.status);
  }catch(e){ alert('Error al guardar: '+e.message); return; }
  closeActModal(); await renderActividades();
}
async function eliminarActividad(){
  const id=document.getElementById('act-id').value; if(!id) return;
  if(!confirm('¿Eliminar esta actividad?')) return;
  try{ await fetch('/api/actividades/'+id,{method:'DELETE'}); }catch(e){ alert('Error al eliminar'); return; }
  closeActModal(); await renderActividades();
}

let _informeD=null, infTipo='mtto', infAnio=String(new Date().getFullYear());
function _esc(t){ return String(t==null?'':t).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }
async function datosInforme(){
  const areas=getAreas();
  for(const a of areas){ if(!_equiposCache[a.id]) await fetchEquipos(a.id); }
  const regs=await getRegistros();
  const acts=await fetchActs();
  const items=[]; let totEq=0;
  areas.forEach(a=>getEquipos(a.id).forEach(e=>{
    totEq++;
    const ivs=calcIntervenciones(e.intervenciones);
    const cat=String(e.categoria||'').toUpperCase();
    if(!ivs.length) items.push({a,e,cat,iv:{estado:'SIN',frecuencia:'-'}});
    else ivs.forEach(iv=>items.push({a,e,cat,iv}));
  }));
  return {areas,regs:Array.isArray(regs)?regs:[],acts,items,totEq};
}
function _st(list){
  let v=0,p=0,ok=0,sin=0;
  list.forEach(x=>{ const s=x.iv.estado; if(s==='VENCIDO')v++; else if(s==='PROXIMO')p++; else if(s==='OK')ok++; else sin++; });
  const con=v+p+ok;
  return {v,p,ok,sin,con,pct:con?Math.round((ok+p)/con*100):0};
}
function informeHTML(D,light){
  const C=light?{card:'#f3f6fb',tx:'#1a2233',mut:'#5b6678',bd:'#d5dce8',blue:'#2563eb',red:'#dc2626',yel:'#d97706',grn:'#16a34a',bar:'#e3e8f1'}:{card:'#151922',tx:'#e8edf8',mut:'#8a97ad',bd:'#232b3d',blue:'#3b82f6',red:'#ef4444',yel:'#f59e0b',grn:'#10b981',bar:'#1c2130'};
  const cfg=getConfig(), all=_st(D.items), anio=String(infAnio);
  D=Object.assign({},D,{regs:D.regs.filter(r=>String(r.fecha||'').slice(0,4)===anio),acts:(D.acts||[]).filter(x=>String(x.fecha||'').slice(0,4)===anio)});
  const box='background:'+C.card+';border:1px solid '+C.bd+';border-radius:10px;padding:14px;';
  const h2=(n,t)=>'<h2 style="font-size:14px;color:'+C.blue+';margin:22px 0 10px;border-bottom:1px solid '+C.bd+';padding-bottom:6px;">'+n+'. '+t+'</h2>';
  const kpi=(val,lab,col)=>'<div style="'+box+'flex:1;min-width:110px;text-align:center;"><div style="font-size:26px;font-weight:800;color:'+col+';">'+val+'</div><div style="font-size:10px;color:'+C.mut+';margin-top:2px;">'+lab+'</div></div>';
  const th='text-align:left;padding:6px 8px;font-size:10px;color:'+C.mut+';border-bottom:1px solid '+C.bd+';';
  const td='padding:6px 8px;font-size:11px;border-bottom:1px solid '+C.bd+';';
  const bar=(pct,col)=>'<div style="background:'+C.bar+';border-radius:4px;height:10px;overflow:hidden;min-width:70px;"><div style="width:'+pct+'%;height:100%;background:'+col+';"></div></div>';
  const colPct=p=>p>=80?C.grn:p>=50?C.yel:C.red;
  // 1 resumen
  let html='<div style="color:'+C.tx+';font-family:Arial,sans-serif;">';
  html+='<div style="margin-bottom:14px;"><div style="font-size:20px;font-weight:800;">'+(infTipo==='glpi'?'Informe de Solicitudes GLPI ':'Informe de Mantenimiento Preventivo ')+_esc(anio)+'</div><div style="font-size:11px;color:'+C.mut+';margin-top:4px;">'+_esc(cfg.empresa||'Planta de Beneficio')+' · Generado el '+new Date().toLocaleDateString('es-CO',{day:'2-digit',month:'long',year:'numeric'})+'</div></div>';
  const head=html; html='';
  html+=h2(1,'Resumen general');
  html+='<div style="font-size:10px;color:'+C.mut+';margin-bottom:8px;">Las secciones 1 a 3 muestran el estado actual de los equipos. Las secciones 4 y 5 corresponden al año '+_esc(anio)+'.</div>';
  html+='<div style="display:flex;gap:10px;flex-wrap:wrap;">'+kpi(D.totEq,'Equipos',C.blue)+kpi(all.con,'Actividades con fecha',C.tx)+kpi(all.pct+'%','Al día',colPct(all.pct))+kpi(all.v,'Vencidas',C.red)+kpi(all.p,'Próximas (30 d)',C.yel)+kpi(all.ok,'Vigentes',C.grn)+'</div>';
  html+='<div style="font-size:10px;color:'+C.mut+';margin-top:6px;">Al día = actividades vigentes o próximas sobre el total de actividades con fecha registrada. Equipos o frecuencias sin fecha: '+all.sin+'.</div>';
  html+='<table style="width:100%;border-collapse:collapse;margin-top:12px;"><thead><tr><th style="'+th+'">Área</th><th style="'+th+'">Equipos</th><th style="'+th+'">Vencidas</th><th style="'+th+'">Próximas</th><th style="'+th+'">Vigentes</th><th style="'+th+'">Sin datos</th><th style="'+th+'width:25%;">Al día</th></tr></thead><tbody>';
  D.areas.forEach(a=>{
    const li=D.items.filter(x=>x.a.id===a.id), s=_st(li), ne=getEquipos(a.id).length;
    html+='<tr><td style="'+td+'">'+_esc(a.nombre)+'</td><td style="'+td+'">'+ne+'</td><td style="'+td+'color:'+C.red+';font-weight:700;">'+s.v+'</td><td style="'+td+'color:'+C.yel+';font-weight:700;">'+s.p+'</td><td style="'+td+'color:'+C.grn+';font-weight:700;">'+s.ok+'</td><td style="'+td+'">'+s.sin+'</td><td style="'+td+'">'+(s.con?'<div style="display:flex;align-items:center;gap:6px;"><div style="flex:1;">'+bar(s.pct,colPct(s.pct))+'</div><b style="font-size:10px;">'+s.pct+'%</b></div>':'<span style="color:'+C.mut+';">Sin datos</span>')+'</td></tr>';
  });
  html+='</tbody></table>';
  // 2 criticidad
  html+=h2(2,'Criticidad');
  const cats=[['ALTO','Alto impacto',C.red],['MEDIO','Medio impacto',C.yel],['BAJO','Bajo impacto',C.grn]];
  html+='<div style="display:flex;gap:10px;flex-wrap:wrap;">';
  cats.forEach(([k,lab,col])=>{
    const li=D.items.filter(x=>x.cat===k), s=_st(li), neq=new Set(li.map(x=>x.a.id+'-'+x.e.id)).size;
    html+='<div style="'+box+'flex:1;min-width:170px;border-top:3px solid '+col+';"><div style="font-size:12px;font-weight:700;color:'+col+';">'+lab+'</div><div style="font-size:22px;font-weight:800;margin:4px 0;">'+neq+' <span style="font-size:11px;font-weight:400;color:'+C.mut+';">equipos</span></div><div style="font-size:11px;color:'+C.mut+';line-height:1.6;">Vencidas: <b style="color:'+C.red+';">'+s.v+'</b> · Próximas: <b style="color:'+C.yel+';">'+s.p+'</b> · Vigentes: <b style="color:'+C.grn+';">'+s.ok+'</b></div><div style="margin-top:6px;">'+bar(s.pct,colPct(s.pct))+'<div style="font-size:10px;color:'+C.mut+';margin-top:2px;">'+s.pct+'% al día</div></div></div>';
  });
  html+='</div>';
  const crit=D.items.filter(x=>x.cat==='ALTO'&&x.iv.estado==='VENCIDO').sort((a,b)=>a.iv.dias_para_proxima-b.iv.dias_para_proxima);
  html+='<div style="font-size:12px;font-weight:700;margin:14px 0 6px;">Equipos de alto impacto con actividades vencidas ('+crit.length+')'+(crit.length>15?' · se muestran las 15 más atrasadas':'')+'</div>';
  if(!crit.length) html+='<div style="font-size:11px;color:'+C.grn+';">Ninguno. Todos los equipos de alto impacto están al día.</div>';
  else{
    html+='<table style="width:100%;border-collapse:collapse;"><thead><tr><th style="'+th+'">Área</th><th style="'+th+'">Equipo</th><th style="'+th+'">Frecuencia</th><th style="'+th+'">Venció</th><th style="'+th+'">Atraso</th></tr></thead><tbody>';
    crit.slice(0,15).forEach(x=>{ html+='<tr><td style="'+td+'">'+_esc(x.a.nombre)+'</td><td style="'+td+'">'+_esc(String(x.e.descripcion).substring(0,70))+'</td><td style="'+td+'">'+_esc(x.iv.frecuencia)+'</td><td style="'+td+'">'+fmtDate(x.iv.proxima_fecha)+'</td><td style="'+td+'color:'+C.red+';font-weight:700;">'+Math.abs(x.iv.dias_para_proxima)+' d</td></tr>'; });
    html+='</tbody></table>';
  }
  // 3 planeacion
  html+=h2(3,'Planeación: próximos vencimientos');
  const meses=[], base=new Date(TODAY.getFullYear(),TODAY.getMonth(),1);
  for(let i=0;i<12;i++){ const d=new Date(base.getFullYear(),base.getMonth()+i,1); meses.push({k:d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0'),lab:d.toLocaleDateString('es-CO',{month:'short',year:'2-digit'}),n:0,alto:0}); }
  let atras=0, atrasAlto=0;
  D.items.forEach(x=>{
    if(x.iv.estado==='VENCIDO'){ atras++; if(x.cat==='ALTO')atrasAlto++; return; }
    if(x.iv.estado!=='PROXIMO'&&x.iv.estado!=='OK') return;
    const m=meses.find(m=>m.k===String(x.iv.proxima_fecha).slice(0,7));
    if(m){ m.n++; if(x.cat==='ALTO')m.alto++; }
  });
  const filas=[{lab:'Atrasadas',n:atras,alto:atrasAlto,col:C.red}].concat(meses.map(m=>({lab:m.lab,n:m.n,alto:m.alto,col:C.blue})));
  const mx=Math.max(1,...filas.map(f=>f.n));
  html+='<div style="'+box+'">';
  filas.forEach(f=>{ html+='<div style="display:flex;align-items:center;gap:8px;margin-bottom:5px;"><div style="width:62px;font-size:10px;color:'+C.mut+';">'+f.lab+'</div><div style="flex:1;">'+bar(Math.round(f.n/mx*100),f.col)+'</div><div style="width:92px;font-size:10px;text-align:right;"><b>'+f.n+'</b> <span style="color:'+C.mut+';">('+f.alto+' alto)</span></div></div>'; });
  html+='</div><div style="font-size:10px;color:'+C.mut+';margin-top:6px;">Cada actividad se cuenta en el mes de su próximo vencimiento (última fecha + ciclo de la frecuencia).</div>';
  // 4 ejecucion
  html+=h2(4,'Revisión de ejecución');
  const regsAnio=D.regs.filter(r=>String(r.fecha||'').slice(0,4)===anio);
  const m6=[]; for(let i=5;i>=0;i--){ const bm=(anio===String(TODAY.getFullYear()))?base:new Date(+anio,11,1); const d=new Date(bm.getFullYear(),bm.getMonth()-i,1); m6.push({k:d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0'),lab:d.toLocaleDateString('es-CO',{month:'short',year:'2-digit'}),n:0}); }
  D.regs.forEach(r=>{ const m=m6.find(m=>m.k===String(r.fecha||'').slice(0,7)); if(m)m.n++; });
  const mx6=Math.max(1,...m6.map(m=>m.n));
  html+='<div style="display:flex;gap:10px;flex-wrap:wrap;">'+kpi(regsAnio.length,'Intervenciones registradas en '+_esc(anio),C.blue)+kpi(new Set(regsAnio.map(r=>r.equipo_id+'-'+r.area_id)).size,'Equipos intervenidos',C.grn)+kpi(new Set(regsAnio.map(r=>r.tecnico).filter(Boolean)).size,'Técnicos activos',C.tx)+'</div>';
  html+='<div style="'+box+'margin-top:10px;"><div style="font-size:12px;font-weight:700;margin-bottom:8px;">Intervenciones por mes (últimos 6)</div>';
  m6.forEach(m=>{ html+='<div style="display:flex;align-items:center;gap:8px;margin-bottom:5px;"><div style="width:62px;font-size:10px;color:'+C.mut+';">'+m.lab+'</div><div style="flex:1;">'+bar(Math.round(m.n/mx6*100),C.blue)+'</div><div style="width:30px;font-size:10px;text-align:right;"><b>'+m.n+'</b></div></div>'; });
  html+='</div>';
  const porTec={}; regsAnio.forEach(r=>{ const t=r.tecnico||'Sin técnico'; porTec[t]=(porTec[t]||0)+1; });
  const tecs=Object.entries(porTec).sort((a,b)=>b[1]-a[1]).slice(0,8);
  if(tecs.length){ html+='<div style="font-size:12px;font-weight:700;margin:14px 0 6px;">Intervenciones por técnico</div><table style="width:100%;border-collapse:collapse;"><tbody>'+tecs.map(t=>'<tr><td style="'+td+'">'+_esc(t[0])+'</td><td style="'+td+'text-align:right;font-weight:700;">'+t[1]+'</td></tr>').join('')+'</tbody></table>'; }
  const ult=D.regs.slice().sort((a,b)=>String(b.fecha).localeCompare(String(a.fecha))).slice(0,10);
  html+='<div style="font-size:12px;font-weight:700;margin:14px 0 6px;">Últimas intervenciones registradas</div>';
  if(!ult.length) html+='<div style="font-size:11px;color:'+C.mut+';">Aún no hay registros.</div>';
  else html+='<table style="width:100%;border-collapse:collapse;"><thead><tr><th style="'+th+'">Fecha</th><th style="'+th+'">Equipo</th><th style="'+th+'">Frecuencia</th><th style="'+th+'">Técnico</th></tr></thead><tbody>'+ult.map(r=>'<tr><td style="'+td+'">'+fmtDate(r.fecha)+'</td><td style="'+td+'">'+_esc(r.equipo_nombre)+'</td><td style="'+td+'">'+_esc(r.frecuencia)+'</td><td style="'+td+'">'+_esc(r.tecnico||'-')+'</td></tr>').join('')+'</tbody></table>';
  // 5 actividades programadas
  const prog=(D.acts||[]).filter(x=>x.origen!=='GLPI'), glpi=(D.acts||[]).filter(x=>x.origen==='GLPI');
  if(prog.length||glpi.length){
    html+=h2(5,'Cumplimiento de actividades de mantenimiento');
    const cnt=l=>{ let e=0,at=0,pe=0; l.forEach(x=>{ const s=actEstado(x); if(s==='EJECUTADA')e++; else if(s==='ATRASADA')at++; else pe++; }); return {e,at,pe,n:l.length,pct:l.length?Math.round(e/l.length*100):0}; };
    const tp=cnt(prog);
    html+='<div style="display:flex;gap:10px;flex-wrap:wrap;">'+kpi(tp.n,'Programadas',C.blue)+kpi(tp.e,'Ejecutadas',C.grn)+kpi(tp.pct+'%','Cumplimiento',colPct(tp.pct))+kpi(tp.at,'Atrasadas',C.red)+kpi(tp.pe,'Pendientes',C.yel)+kpi(glpi.length,'Solicitudes GLPI',C.tx)+'</div>';
    html+='<div style="font-size:10px;color:'+C.mut+';margin-top:6px;">Cumplimiento = actividades programadas con fecha de ejecución sobre el total programado. Las solicitudes GLPI se muestran aparte.</div>';
    const grupo=(key,titulo,maxN)=>{
      const m={}; prog.forEach(x=>{ const k=x[key]||'Sin asignar'; (m[k]=m[k]||[]).push(x); });
      const filas=Object.entries(m).map(([k,l])=>[k,cnt(l)]).sort((a,b)=>b[1].n-a[1].n).slice(0,maxN);
      return '<div style="font-size:12px;font-weight:700;margin:14px 0 6px;">'+titulo+'</div><table style="width:100%;border-collapse:collapse;"><thead><tr><th style="'+th+'">'+(key==='area'?'Área':'Responsable')+'</th><th style="'+th+'">Programadas</th><th style="'+th+'">Ejecutadas</th><th style="'+th+'">Atrasadas</th><th style="'+th+'width:25%;">Cumplimiento</th></tr></thead><tbody>'+filas.map(([k,c])=>'<tr><td style="'+td+'">'+_esc(k)+'</td><td style="'+td+'">'+c.n+'</td><td style="'+td+'color:'+C.grn+';font-weight:700;">'+c.e+'</td><td style="'+td+'color:'+C.red+';font-weight:700;">'+c.at+'</td><td style="'+td+'"><div style="display:flex;align-items:center;gap:6px;"><div style="flex:1;">'+bar(c.pct,colPct(c.pct))+'</div><b style="font-size:10px;">'+c.pct+'%</b></div></td></tr>').join('')+'</tbody></table>';
    };
    html+=grupo('area','Cumplimiento por área',10)+grupo('responsable','Cumplimiento por responsable (los 10 con más actividades)',10);
    const pm={}; prog.forEach(x=>{ const k=String(x.fecha||'').slice(0,7); (pm[k]=pm[k]||[]).push(x); });
    const mk=Object.keys(pm).sort();
    html+='<div style="font-size:12px;font-weight:700;margin:14px 0 6px;">Cumplimiento por mes</div><div style="'+box+'">'+mk.map(k=>{ const c=cnt(pm[k]); return '<div style="display:flex;align-items:center;gap:8px;margin-bottom:5px;"><div style="width:70px;font-size:10px;color:'+C.mut+';">'+new Date(k+'-01T00:00:00').toLocaleDateString('es-CO',{month:'short',year:'2-digit'})+'</div><div style="flex:1;">'+bar(c.pct,colPct(c.pct))+'</div><div style="width:110px;font-size:10px;text-align:right;"><b>'+c.e+'/'+c.n+'</b> <span style="color:'+C.mut+';">('+c.pct+'%)</span></div></div>'; }).join('')+'</div>';
  }
  const bodyM=html; html='';
  if(!glpi.length) html+='<div style="font-size:12px;color:'+C.mut+';margin-top:14px;">No hay solicitudes GLPI en '+_esc(anio)+'.</div>';
  if(glpi.length){
    html+=h2(1,'Solicitudes GLPI');
    const cg=l=>{ let e=0,at=0,pe=0; l.forEach(x=>{ const s=actEstado(x); if(s==='EJECUTADA')e++; else if(s==='ATRASADA')at++; else pe++; }); return {e,at,pe,n:l.length,pct:l.length?Math.round(e/l.length*100):0}; };
    const tg=cg(glpi);
    html+='<div style="display:flex;gap:10px;flex-wrap:wrap;">'+kpi(tg.n,'Solicitudes',C.blue)+kpi(tg.e,'Atendidas',C.grn)+kpi(tg.pct+'%','Atención',colPct(tg.pct))+kpi(tg.at,'Atrasadas',C.red)+kpi(tg.pe,'Pendientes',C.yel)+'</div>';
    html+='<div style="font-size:10px;color:'+C.mut+';margin-top:6px;">Atención = solicitudes GLPI con fecha de ejecución sobre el total de solicitudes.</div>';
    const grupoG=(key,titulo,col)=>{
      const m={}; glpi.forEach(x=>{ const k=x[key]||'Sin asignar'; (m[k]=m[k]||[]).push(x); });
      const filas=Object.entries(m).map(([k,l])=>[k,cg(l)]).sort((a,b)=>b[1].n-a[1].n);
      return '<div style="font-size:12px;font-weight:700;margin:14px 0 6px;">'+titulo+'</div><table style="width:100%;border-collapse:collapse;"><thead><tr><th style="'+th+'">'+col+'</th><th style="'+th+'">Solicitudes</th><th style="'+th+'">Atendidas</th><th style="'+th+'">Atrasadas</th><th style="'+th+'width:25%;">Atención</th></tr></thead><tbody>'+filas.map(([k,c])=>'<tr><td style="'+td+'">'+_esc(k)+'</td><td style="'+td+'">'+c.n+'</td><td style="'+td+'color:'+C.grn+';font-weight:700;">'+c.e+'</td><td style="'+td+'color:'+C.red+';font-weight:700;">'+c.at+'</td><td style="'+td+'"><div style="display:flex;align-items:center;gap:6px;"><div style="flex:1;">'+bar(c.pct,colPct(c.pct))+'</div><b style="font-size:10px;">'+c.pct+'%</b></div></td></tr>').join('')+'</tbody></table>';
    };
    html+=grupoG('area','Solicitudes por área','Área')+grupoG('especialidad','Solicitudes por especialidad','Especialidad');
  }
  return head+(infTipo==='glpi'?html:bodyM)+'</div>';
}
function pintarInforme(){
  const el=document.getElementById('informe-content'); if(!_informeD) return;
  const ys=new Set([String(new Date().getFullYear()),String(infAnio)]);
  _informeD.regs.forEach(r=>{ const y=String(r.fecha||'').slice(0,4); if(y.length===4) ys.add(y); });
  (_informeD.acts||[]).forEach(x=>{ const y=String(x.fecha||'').slice(0,4); if(y.length===4) ys.add(y); });
  const sa=document.getElementById('inf-anio'); sa.innerHTML=Array.from(ys).sort().reverse().map(y=>'<option value="'+y+'"'+(y===String(infAnio)?' selected':'')+'>'+y+'</option>').join('');
  document.getElementById('inf-tipo').value=infTipo;
  el.innerHTML=informeHTML(_informeD,document.body.classList.contains('light'));
}
async function renderInforme(){
  const el=document.getElementById('informe-content');
  el.innerHTML='<div style="padding:20px;color:var(--td);">Generando informe...</div>';
  try{ _informeD=await datosInforme(); pintarInforme(); }
  catch(e){ el.innerHTML='<div style="padding:20px;color:var(--red);">No se pudo generar el informe: '+_esc(e.message)+'</div>'; }
}
async function descargarInformePDF(){
  if(!_informeD) _informeD=await datosInforme();
  const win=window.open('','_blank');
  if(!win){ alert('El navegador bloqueó la ventana. Permite ventanas emergentes e intenta de nuevo.'); return; }
  win.document.write('<!DOCTYPE html><html><head><meta charset="UTF-8"><title>Informe '+(infTipo==='glpi'?'GLPI':'Mantenimiento')+' '+_esc(infAnio)+'</title><style>body{margin:0;padding:22px;background:#fff;}@page{size:A4;margin:12mm;}table{page-break-inside:auto;}tr{page-break-inside:avoid;}</style></head><body>'+informeHTML(_informeD,true)+'</body></html>');
  win.document.close();
  setTimeout(()=>{ win.focus(); win.print(); },500);
}

function renderReportes(){
  let v=0,p=0,ok=0;
  DATA.forEach(e=>calcIntervenciones(e.intervenciones).forEach(i=>{ if(i.estado==='VENCIDO')v++;else if(i.estado==='PROXIMO')p++;else if(i.estado==='OK')ok++; }));
  document.getElementById('rp-total-eq').textContent=DATA.length; document.getElementById('rp-vencidos').textContent=v; document.getElementById('rp-proximos').textContent=p; document.getElementById('rp-ok').textContent=ok;
  const sinEq=DATA.filter(e=>!e.intervenciones||!e.intervenciones.length);
  document.getElementById('rp-sin-tabla').innerHTML=sinEq.length?`<table style="width:100%;border-collapse:collapse;"><thead><tr style="background:var(--s2);"><th style="padding:10px 14px;font-size:11px;color:var(--td);text-align:left;">Equipo</th><th>Categoría</th><th>Código</th></tr></thead><tbody>${sinEq.map(e=>`<tr><td style="padding:8px 14px;font-size:12px;border-top:1px solid var(--bd);">${e.descripcion.substring(0,60)}</td><td style="padding:8px 14px;border-top:1px solid var(--bd);"><span class="cat-badge cat-${e.categoria.toLowerCase()}">${e.categoria}</span></td><td style="padding:8px 14px;font-size:11px;border-top:1px solid var(--bd);font-family:var(--mono);">${e.codigo||'--'}</td></tr>`).join('')}</tbody></table>`:'<div class="empty">Todos los equipos tienen intervenciones</div>';
}

async function exportCSV(){
  const areas=getAreas();
  for(const a of areas){ if(!_equiposCache[a.id]) await fetchEquipos(a.id); }
  const rows=[['Área','Categoría','Equipo','Código','Frecuencia','Última','Próxima','Días','Estado']];
  areas.forEach(a=>getEquipos(a.id).forEach(e=>{ const ivs=calcIntervenciones(e.intervenciones); if(!ivs.length){ rows.push([a.nombre,e.categoria,e.descripcion,e.codigo||'','--','--','--','--','SIN DATOS']); } else { ivs.forEach(iv=>rows.push([a.nombre,e.categoria,e.descripcion,e.codigo||'',iv.frecuencia,iv.ultima_fecha||'',iv.proxima_fecha||'',iv.dias_para_proxima,iv.estado])); } }));
  const csv=rows.map(r=>r.map(v=>'"'+String(v).replace(/"/g,'""')+'"').join(',')).join('\\n');
  const a=document.createElement('a'); a.href='data:text/csv;charset=utf-8,\\uFEFF'+encodeURIComponent(csv); a.download='mantenimiento_'+new Date().getFullYear()+'.csv'; a.click();
}

async function exportPDF(){
  const areas=getAreas(), cfg=getConfig(); let v=0,p=0,ok=0,totalEq=0;
  for(const a of areas){ if(!_equiposCache[a.id]) await fetchEquipos(a.id); }
  const rows=areas.map(a=>{ const eqs=getEquipos(a.id); totalEq+=eqs.length; return eqs.map(e=>{ const ivs=calcIntervenciones(e.intervenciones); if(!ivs.length) return `<tr><td>${a.nombre}</td><td>${e.categoria}</td><td>${e.descripcion.substring(0,52)}</td><td>--</td><td>--</td><td>--</td><td>SIN DATOS</td></tr>`; return ivs.map(iv=>{ if(iv.estado==='VENCIDO')v++;else if(iv.estado==='PROXIMO')p++;else if(iv.estado==='OK')ok++; return `<tr><td>${a.nombre}</td><td>${e.categoria}</td><td style="font-size:10px;">${e.descripcion.substring(0,52)}</td><td>${iv.frecuencia}</td><td>${iv.ultima_fecha||'--'}</td><td>${iv.proxima_fecha||'--'}</td><td style="color:${iv.estado==='VENCIDO'?'red':iv.estado==='PROXIMO'?'orange':'green'};font-weight:bold;">${iv.estado}</td></tr>`; }).join(''); }).join(''); }).join('');
  const win=window.open('','_blank');
  win.document.write(`<!DOCTYPE html><html><head><meta charset="UTF-8"><title>Reporte Mantenimiento ${cfg.year||2026}</title><style>body{font-family:Arial,sans-serif;padding:16px;font-size:11px;}h1{color:#1e3a5f;font-size:16px;}table{width:100%;border-collapse:collapse;margin-top:10px;}th{background:#1e3a5f;color:#fff;padding:5px 7px;font-size:10px;text-align:left;}td{border:1px solid #ddd;padding:4px 7px;}.st{display:flex;gap:16px;margin:8px 0;padding:8px;background:#f5f5f5;border-radius:4px;}.sv{text-align:center;}.sv b{font-size:20px;display:block;}.login-overlay{position:fixed;inset:0;background:#0a0c10;z-index:9999;display:flex;align-items:center;justify-content:center;}
.login-overlay.hidden{display:none;}
.login-box{width:340px;display:flex;flex-direction:column;align-items:center;}
.login-logo{width:120px;height:120px;object-fit:contain;margin-bottom:16px;}
.login-title{font-size:18px;font-weight:700;color:#e8edf8;text-align:center;line-height:1.3;}
.login-year{font-size:13px;color:#3b82f6;font-weight:600;margin-top:4px;}
.login-empresa{font-size:11px;color:#4a5568;margin:4px 0 24px;}
.login-card{width:100%;background:#0f1218;border:1px solid #1e2535;border-radius:12px;padding:24px;}
.login-card .form-group{margin-bottom:14px;}
.login-card label{font-size:11px;font-weight:600;color:#4a5568;text-transform:uppercase;letter-spacing:.5px;display:block;margin-bottom:5px;}
.login-card input{width:100%;background:#151922;border:1px solid #1e2535;border-radius:6px;padding:9px 12px;color:#e8edf8;font-size:13px;outline:none;font-family:var(--f);box-sizing:border-box;}
.login-card input:focus{border-color:#3b82f6;}
.login-btn{width:100%;padding:10px;background:#3b82f6;border:none;border-radius:6px;color:#fff;font-size:13px;font-weight:600;cursor:pointer;font-family:var(--f);margin-top:4px;}
.login-btn:hover{background:#2563eb;}
.login-error{font-size:12px;color:#ef4444;text-align:center;margin-top:8px;min-height:18px;}
.login-footer{margin-top:24px;text-align:center;}
.login-footer p{font-size:10px;color:#252d40;margin:0;}
.login-footer span{font-size:11px;color:#4a5568;font-weight:600;}
@media print{button{display:none;}}</style></head><body>
  <h1>📋 Plan de Mantenimiento Preventivo ${cfg.year||2026}</h1>
  <p><b>${cfg.empresa||'Planta'}</b> | Fecha: ${new Date().toLocaleDateString('es-CO')} | ${areas.length} áreas | ${totalEq} equipos</p>
  <div class="st"><div class="sv"><b style="color:red;">${v}</b>Vencidos</div><div class="sv"><b style="color:orange;">${p}</b>Próximos</div><div class="sv"><b style="color:green;">${ok}</b>OK</div></div>
  <table><thead><tr><th>Área</th><th>Cat.</th><th>Equipo</th><th>Frecuencia</th><th>Última</th><th>Próxima</th><th>Estado</th></tr></thead><tbody>${rows}</tbody></table>
  <p style="margin-top:14px;font-size:9px;color:#888;">Generado: ${new Date().toLocaleString('es-CO')}</p></body></html>`);
  win.document.close(); setTimeout(()=>win.print(),400);
}

function guardarConfig(){ const cfg=getConfig(); cfg.empresa=document.getElementById('cfg-empresa').value.trim()||'Planta de Beneficio'; cfg.year=document.getElementById('cfg-year').value.trim()||'2026'; lsSet('mtto_config',cfg); document.getElementById('sb-empresa').textContent=cfg.empresa; alert('✅ Guardado'); }
function confirmarPin(){
  const pin = prompt('Ingresa la clave de administrador para continuar:');
  if(pin===null) return;
  if(pin!=='123456'){ alert('Clave incorrecta'); return; }
  cambiarPassword();
}

function cambiarPassword(){
  const cfg=getConfig();
  const usuario=document.getElementById('cfg-usuario').value.trim();
  const actual=document.getElementById('cfg-pass-actual').value, nueva=document.getElementById('cfg-pass-nueva').value, conf=document.getElementById('cfg-pass-confirm').value;
  if(cfg.pass&&actual!==cfg.pass){alert('Contraseña actual incorrecta');return;}
  if(nueva||conf){
    if(!nueva||nueva.length<4){alert('Mínimo 4 caracteres');return;}
    if(nueva!==conf){alert('Las contraseñas no coinciden');return;}
    cfg.pass=nueva;
  }
  if(usuario) cfg.usuario=usuario;
  lsSet('mtto_config',cfg);
  ['cfg-pass-actual','cfg-pass-nueva','cfg-pass-confirm'].forEach(id=>document.getElementById(id).value='');
  alert('✅ Actualizado');
}

function exportarDatos(){
  const bk={version:2,fecha:new Date().toISOString(),areas:getAreas(),registros:getRegistrosSync(),config:getConfig(),tecnicos:getTecnicos(),equipos_custom:{},deleted_LB:ls('mtto_deleted_LB')||[]};
  getAreas().forEach(a=>{ const c=ls('mtto_equipos_'+a.id); if(c) bk.equipos_custom[a.id]=c; });
  const a=document.createElement('a'); a.href=URL.createObjectURL(new Blob([JSON.stringify(bk,null,2)],{type:'application/json'})); a.download='mtto_backup_'+new Date().toISOString().split('T')[0]+'.json'; a.click();
}
function importarDatos(input){ const f=input.files[0]; if(!f) return; const r=new FileReader(); r.onload=e=>{ try{ const d=JSON.parse(e.target.result); if(!confirm('¿Importar? Esto reemplazará datos actuales.')) return; if(d.areas)lsSet('mtto_areas',d.areas); if(d.registros)lsSet('mtto_registros',d.registros); if(d.config)lsSet('mtto_config',d.config); if(d.equipos_custom) Object.entries(d.equipos_custom).forEach(([k,v])=>lsSet('mtto_equipos_'+k,v)); if(d.deleted_LB)lsSet('mtto_deleted_LB',d.deleted_LB); if(d.tecnicos)lsSet('mtto_tecnicos',d.tecnicos); alert('✅ Importado. Recargando...'); location.reload(); }catch(err){alert('Error: '+err.message);} }; r.readAsText(f); }

// ═══════════════════════════════════════════════════════
// TÉCNICOS
// ═══════════════════════════════════════════════════════
async function getTecnicos(){
  try{ const r=await fetch('/api/tecnicos'); const d=await r.json(); return Array.isArray(d)?d:[]; }
  catch(e){ return ls('mtto_tecnicos')||[]; }
}

let _tecCache=[];
async function renderTecLista(){
  const tecs = await getTecnicos(); _tecCache = tecs;
  if(!tecs.length){
    document.getElementById('tec-lista').innerHTML = '<div style="font-size:12px;color:var(--td);padding:8px 0;">Sin técnicos registrados.</div>';
    return;
  }
  const act = tecs.filter(t=>t.activo!==false), baja = tecs.filter(t=>t.activo===false);
  const fila = (t,b)=>`<tr style="${b?'opacity:.55;':''}">
        <td style="padding:8px 12px;font-size:12px;border-top:1px solid var(--bd);color:var(--tb);">${t.nombre}</td>
        <td style="padding:8px 12px;font-size:12px;border-top:1px solid var(--bd);">
          <span style="font-size:10px;font-weight:600;padding:2px 8px;border-radius:8px;background:${!t.cargo?'var(--s3)':t.cargo==='Supervisor'?'rgba(139,92,246,.15)':'rgba(59,130,246,.15)'};color:${!t.cargo?'var(--td)':t.cargo==='Supervisor'?'var(--purple)':'var(--blue)'};">${t.cargo||'Sin cargo'}</span>
        </td>
        <td style="padding:8px 12px;border-top:1px solid var(--bd);text-align:center;white-space:nowrap;">
          <button class="btn-icon" onclick="editarTecnico(${t.id})" title="Editar nombre y cargo">&#9998;</button>
          <button class="btn-icon" onclick="bajaTecnico(${t.id},${b?'true':'false'})" title="${b?'Reactivar':'Dar de baja'}">${b?'&#8617;':'&#128683;'}</button>
          ${b?`<button class="btn-icon del" onclick="eliminarTecnico(${t.id})" title="Eliminar definitivamente">🗑</button>`:''}
        </td>
      </tr>`;
  const cab = '<thead><tr style="background:var(--s2);"><th style="padding:8px 12px;font-size:11px;color:var(--td);text-align:left;">Nombre</th><th style="padding:8px 12px;font-size:11px;color:var(--td);text-align:left;">Cargo</th><th style="padding:8px 12px;font-size:11px;color:var(--td);text-align:center;">Acción</th></tr></thead>';
  let h = '<table style="width:100%;border-collapse:collapse;">'+cab+'<tbody>'+act.map(t=>fila(t,false)).join('')+'</tbody></table>';
  if(baja.length) h += '<div style="font-size:12px;font-weight:700;margin:16px 0 6px;color:var(--td);">Dados de baja ('+baja.length+') - se mantienen para los informes</div><table style="width:100%;border-collapse:collapse;"><tbody>'+baja.map(t=>fila(t,true)).join('')+'</tbody></table>';
  document.getElementById('tec-lista').innerHTML = h;
}

async function editarTecnico(id){
  const t=_tecCache.find(x=>x.id===id); if(!t) return;
  const n=prompt('Nombre:',t.nombre); if(n===null) return;
  const c=prompt('Cargo (ej: Técnico, Supervisor):',t.cargo||''); if(c===null) return;
  try{
    const r=await fetch('/api/tecnicos/'+id+'/editar',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({nombre:n.trim()||t.nombre,cargo:c.trim()})});
    if(!r.ok) throw new Error('Error al guardar');
    await renderTecLista(); await populateTecnicoSelect();
  }catch(e){alert('Error: '+e.message);}
}

async function bajaTecnico(id,reactivar){
  const t=_tecCache.find(x=>x.id===id); if(!t) return;
  if(!reactivar && !confirm('¿Dar de baja a '+t.nombre+'? Ya no saldrá al registrar, pero se mantiene para los informes.')) return;
  try{
    const r=await fetch('/api/tecnicos/'+id+'/editar',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({activo:!!reactivar})});
    if(!r.ok) throw new Error('Error al guardar');
    await renderTecLista(); await populateTecnicoSelect();
  }catch(e){alert('Error: '+e.message);}
}

async function agregarTecnico(){
  const nombre=document.getElementById('tec-nombre').value.trim();
  const cargo=document.getElementById('tec-cargo').value.trim();
  if(!nombre){alert('Ingresa el nombre del técnico.');return;}
  try{
    const r=await fetch('/api/tecnicos',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({nombre,cargo})});
    if(!r.ok) throw new Error('Error al guardar');
    document.getElementById('tec-nombre').value='';
    document.getElementById('tec-cargo').value='';
    await renderTecLista();
    await populateTecnicoSelect();
  }catch(e){alert('Error: '+e.message);}
}

async function eliminarTecnico(id){
  if(!confirm('¿Eliminar este técnico?')) return;
  try{
    await fetch('/api/tecnicos/'+id,{method:'DELETE'});
    await renderTecLista();
    await populateTecnicoSelect();
  }catch(e){alert('Error: '+e.message);}
}

async function populateTecnicoSelect(){
  const sel = document.getElementById('reg-tecnico');
  if(!sel) return;
  const current = sel.value;
  const tecs = (await getTecnicos()).filter(t=>t.activo!==false);
  sel.innerHTML = '<option value="">-- Seleccionar técnico --</option>';
  tecs.forEach(t=>{
    const op = document.createElement('option');
    op.value = t.nombre;
    op.textContent = t.nombre;
    sel.appendChild(op);
  });
  if(current) sel.value = current;
  else if(window._ses && window._ses.tecnico) sel.value = window._ses.tecnico.nombre;
}

// ── SIDEBAR TOGGLE ───────────────────────────────────
if(window.innerWidth<768) window.addEventListener('load',()=>{ try{ toggleSidebar(); }catch(e){} });
function toggleSidebar(){
  const sb = document.querySelector('.sidebar');
  const btn = document.getElementById('sb-toggle-btn');
  sb.classList.toggle('collapsed');
  btn.textContent = sb.classList.contains('collapsed') ? '❯' : '❮';
  btn.title = sb.classList.contains('collapsed') ? 'Expandir menú' : 'Colapsar menú';
  const col = sb.classList.contains('collapsed');
  document.querySelectorAll('.sidebar .nav-item').forEach(n=>{
    if(col) n.title = Array.from(n.childNodes).filter(x=>x.nodeType===3).map(x=>x.textContent).join('').trim();
    else n.removeAttribute('title');
  });
}

// ── LOGIN ────────────────────────────────────────────
const SECCIONES_APP=['dashboard','alertas','equipos','calendario','registro','glpi','actividades','graficas','reportes','informe'];
const SEC_LAB={dashboard:'Dashboard',alertas:'Alertas',equipos:'Equipos',calendario:'Calendario',registro:'Registrar',glpi:'GLPI',actividades:'Actividades',graficas:'Gráficas',reportes:'Reportes',informe:'Informe'};
function nivelSec(k){ const ses=window._ses; if(!ses) return ''; if(ses.rol==='admin') return 'editar'; return (ses.permisos||{})[k]||''; }
function puedeVer(k){
  const ses=window._ses; if(!ses) return true;
  if(k==='actividades'||k==='glpi'||SECCIONES_APP.indexOf(k)>=0) return !!nivelSec(k);
  return ses.rol==='admin';
}
function ajustarSoloLectura(k){
  const ses=window._ses||{};
  const ro=(ses.rol==='demo')||(ses.rol==='user'&&SECCIONES_APP.indexOf(k)>=0&&nivelSec(k)!=='editar'&&nivelSec(k)!=='total');
  document.body.classList.toggle('demo',!!ro);
  document.body.classList.toggle('demo-rol',ses.rol==='demo');
}
function irInicio(){
  const ses=window._ses||{}; if(ses.rol==='admin'||!ses.rol) return;
  const k=SECCIONES_APP.find(x=>nivelSec(x)); if(!k) return;
  const nav=Array.from(document.querySelectorAll('.nav-item')).find(n=>(n.getAttribute('onclick')||'').indexOf("goPage('"+k+"'")===0);
  if(nav) goPage(k,nav);
}
function mostrarRegistro(v){
  document.getElementById('reg-card').style.display=v?'block':'none';
  document.querySelector('.login-card').style.display=v?'none':'block';
  document.getElementById('reg-msg').textContent=''; document.getElementById('login-error').textContent='';
}
async function enviarRegistro(){
  const u=document.getElementById('reg-user').value.trim(), p1=document.getElementById('reg-pass').value, p2=document.getElementById('reg-pass2').value;
  const m=document.getElementById('reg-msg'); m.style.color='';
  if(!u||!p1){ m.textContent='Escribe usuario y contraseña.'; return; }
  if(p1!==p2){ m.textContent='Las contraseñas no coinciden.'; return; }
  m.textContent='Enviando...';
  try{
    const r=await fetch('/api/registro-usuario',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({usuario:u,password:p1})});
    const d=await r.json().catch(()=>({}));
    if(!r.ok){ m.textContent=(typeof d.detail==='string')?d.detail:'Revisa los datos e intenta de nuevo.'; return; }
    m.style.color='#10b981'; m.textContent='Acceso creado. Falta la activación por el administrador.';
    ['reg-user','reg-pass','reg-pass2'].forEach(i=>document.getElementById(i).value='');
  }catch(e){ m.textContent='Sin conexión. Intenta cuando tengas internet.'; }
}
async function doLogin(){
  const user=document.getElementById('login-user').value.trim();
  const pass=document.getElementById('login-pass').value;
  const err=document.getElementById('login-error');
  if(!user||!pass){ err.textContent='Ingresa usuario y contraseña.'; return; }
  err.textContent='Verificando...';
  try{
    const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({usuario:user,password:pass})});
    const d=await r.json().catch(()=>({}));
    if(!r.ok){ err.textContent=(typeof d.detail==='string')?d.detail:'No se pudo iniciar sesión.'; document.getElementById('login-pass').value=''; return; }
    lsSet('mtto_sesion',d);
    location.reload();
  }catch(e){ err.textContent='Sin conexión. Para iniciar sesión por primera vez en este aparato se necesita internet.'; }
}
let _sesExp=false;
function sesionExpirada(){
  if(_sesExp) return; const ses=ls('mtto_sesion'); if(!ses||!ses.token) return; _sesExp=true;
  try{ localStorage.removeItem('mtto_sesion'); }catch(e){}
  window._ses=null; window._esDemo=false; aplicarRol();
  const e=document.getElementById('login-error'); if(e) e.textContent='Tu sesión expiró o fue desactivada. Ingresa de nuevo.';
  document.getElementById('login-overlay').classList.remove('hidden');
  setTimeout(()=>{ _sesExp=false; },1500);
}
async function refrescarSesion(){
  if(window._sim) return;
  try{
    const r=await fetch('/api/me'); if(!r.ok) return; const d=await r.json();
    const ses=Object.assign({},window._ses||{},{permisos:d.permisos,tecnico:d.tecnico,rol:d.rol});
    window._ses=ses; lsSet('mtto_sesion',ses); aplicarRol();
  }catch(e){}
}

(function(){
  const _f=window.fetch.bind(window);
  window.fetch=function(u,o){
    const m=((o&&o.method)||'GET').toUpperCase();
    if(window._esDemo && m!=='GET' && String(u).indexOf('/api/')===0){
      alert(window._sim?'Simulación de vista: no se guardan cambios.':'Modo demo: solo lectura, no se pueden guardar cambios.');
      return Promise.resolve(new Response('{"detail":"demo"}',{status:403,headers:{'Content-Type':'application/json'}}));
    }
    if(String(u).indexOf('/api/')===0&&String(u).indexOf('/api/login')!==0&&String(u).indexOf('/api/registro-usuario')!==0){
      let t=''; try{ t=(JSON.parse(localStorage.getItem('mtto_sesion')||'null')||{}).token||''; }catch(e){}
      if(t){ o=Object.assign({},o||{}); o.headers=Object.assign({},o.headers||{},{Authorization:'Bearer '+t}); }
      return _f(u,o).then(r=>{ if(r.status===401) sesionExpirada(); return r; });
    }
    return _f(u,o);
  };
})();


(function(){
  const f0=window.fetch.bind(window), QK='mtto_cola';
  const getQ=()=>{ try{ return JSON.parse(localStorage.getItem(QK)||'[]'); }catch(e){ return []; } };
  const setQ=q=>{ try{ localStorage.setItem(QK,JSON.stringify(q)); return true; }catch(e){ return false; } };
  const J=(o,st)=>new Response(JSON.stringify(o),{status:st||200,headers:{'Content-Type':'application/json'}});
  function colable(u,m,body){
    if(m==='POST'){
      if(u==='/api/registros') return true;
      if(u==='/api/actividades'||u==='/api/equipos'){ try{ return parseInt(JSON.parse(body).id)>0; }catch(e){ return false; } }
      return false;
    }
    if(m==='DELETE'&&(u.indexOf('/api/registros/')===0||u.indexOf('/api/actividades/')===0)) return !isNaN(parseInt(u.split('/')[3]));
    return false;
  }
  function overlay(u,data){
    const q=getQ(); if(!q.length||!Array.isArray(data)) return data;
    const path=u.split('?')[0]; let res=data.slice();
    q.forEach(it=>{
      const b=it.b||{}, iu=it.u, id=String(iu.split('/')[3]);
      if(path==='/api/registros'){
        if(it.m==='POST'&&iu==='/api/registros'){ res=res.filter(x=>String(x.id)!==String(b.id)); res.unshift(b); }
        else if(it.m==='DELETE'&&iu.indexOf('/api/registros/')===0) res=res.filter(x=>String(x.id)!==id);
      }else if(path==='/api/actividades'){
        if(it.m==='POST'&&iu==='/api/actividades') res=res.map(x=>String(x.id)===String(b.id)?Object.assign({},x,b):x);
        else if(it.m==='DELETE'&&iu.indexOf('/api/actividades/')===0) res=res.filter(x=>String(x.id)!==id);
      }else if(path.indexOf('/api/equipos/')===0&&it.m==='POST'&&iu==='/api/equipos'){
        res=res.map(x=>String(x.id)===String(b.id)?Object.assign({},x,b):x);
      }
    });
    return res;
  }
  let msgT=null;
  function barra(msg,color){
    let el=document.getElementById('net-bar');
    if(!el){ if(!document.body) return; el=document.createElement('div'); el.id='net-bar'; el.style.cssText='position:fixed;left:0;right:0;bottom:0;z-index:99999;padding:8px 12px;font-size:12px;font-weight:700;text-align:center;color:#fff;display:none;'; document.body.appendChild(el); }
    const n=getQ().length, off=!navigator.onLine;
    if(msg){ el.style.display='block'; el.style.background=color||'#15803d'; el.textContent=msg; clearTimeout(msgT); msgT=setTimeout(()=>barra(),4000); return; }
    if(off){ el.style.display='block'; el.style.background='#b45309'; el.textContent='Sin internet. Puedes seguir trabajando; los cambios se envían solos al volver la conexión. Pendientes: '+n; }
    else if(n){ el.style.display='block'; el.style.background='#1d4ed8'; el.textContent='Enviando '+n+' cambios pendientes...'; }
    else el.style.display='none';
  }
  function refrescar(){
    try{ _registrosCache=null; }catch(e){}
    try{ Promise.all(getAreas().map(a=>fetchEquipos(a.id))).then(()=>{ try{ cambiarArea(currentArea); }catch(e){} }); }catch(e){}
    try{ const p=document.querySelector('.page.on'); if(p&&p.id==='page-actividades') renderActividades(); }catch(e){}
  }
  let flushing=false;
  async function flush(){
    if(flushing) return; flushing=true; let n=0, bad=0;
    try{
      while(true){
        const q=getQ(); if(!q.length) break; const it=q[0]; let r;
        try{ r=await f0(it.u,{method:it.m,headers:{'Content-Type':'application/json'},body:it.b?JSON.stringify(it.b):undefined}); }catch(e){ break; }
        if(r.status>=500||r.status===401) break;
        if(r.ok) n++; else bad++;
        const q2=getQ(); q2.shift(); setQ(q2);
      }
    }finally{ flushing=false; }
    barra();
    if(n||bad){ refrescar(); barra(bad?('Sincronizado: '+n+'. No se pudieron enviar: '+bad):('Sincronizado: '+n+' cambios enviados'),bad?'#b91c1c':'#15803d'); }
  }
  window.fetch=async function(u,o){
    const url=String(u), m=((o&&o.method)||'GET').toUpperCase();
    if(url.indexOf('/api/')!==0) return f0(u,o);
    if(m==='GET'){
      const r=await f0(u,o);
      if(r.ok&&getQ().length&&(url.indexOf('/api/registros')===0||url.indexOf('/api/actividades')===0||url.indexOf('/api/equipos/')===0)){
        try{ const d=await r.clone().json(); return J(overlay(url,d)); }catch(e){ return r; }
      }
      return r;
    }
    const body=(o&&o.body)||'';
    if(!colable(url,m,body)) return f0(u,o);
    if(getQ().length===0){ try{ return await f0(u,o); }catch(e){} }
    let b=null; try{ b=body?JSON.parse(body):null; }catch(e){}
    const q=getQ(); q.push({u:url,m:m,b:b,t:Date.now()});
    if(!setQ(q)){
      if(b&&b.fotos&&b.fotos.length){ b.fotos=[]; q[q.length-1].b=b; if(!setQ(q)) throw new TypeError('Sin espacio para guardar sin internet'); barra('Sin espacio: se guardó sin fotos','#b45309'); }
      else throw new TypeError('Sin espacio para guardar sin internet');
    }
    barra(); if(navigator.onLine) flush();
    return J({ok:true,offline:true,id:b&&b.id});
  };
  function init(){
    barra();
    if(navigator.onLine){
      ['/api/registros','/api/actividades','/api/tecnicos'].forEach(p=>f0(p).catch(()=>{}));
      try{ getAreas().forEach(a=>f0('/api/equipos/'+a.id).catch(()=>{})); }catch(e){}
      flush();
    }
  }
  window.addEventListener('online',()=>{ barra(); flush(); });
  window.addEventListener('offline',()=>barra());
  setInterval(()=>{ if(navigator.onLine&&getQ().length) flush(); },30000);
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',()=>setTimeout(init,1500)); else setTimeout(init,1500);
  if('serviceWorker' in navigator) window.addEventListener('load',()=>{ navigator.serviceWorker.register('/sw.js').catch(()=>{}); });
})();

function puedeBajar(){
  const ses=window._ses||{}; if(ses.rol==='demo') return false; if(ses.rol!=='user') return true;
  return Object.keys(ses.permisos||{}).some(k=>(ses.permisos[k]==='total')||(ses.permisos[k]==='editar'&&k!=='registro'&&k!=='actividades'&&k!=='glpi'));
}
function aplicarRol(){
  const ses=window._ses||{}, admin=ses.rol==='admin';
  document.body.classList.toggle('sindesc',!puedeBajar());
  { const pp=document.querySelector('.page.on'); const kk=pp?pp.id.replace('page-',''):'dashboard'; ajustarSoloLectura(kk==='actividades'&&actTipo==='glpi'?'glpi':kk); }
  document.querySelectorAll('.nav-admin').forEach(n=>{ n.style.display = admin ? '' : 'none'; });
  document.querySelectorAll('.nav-item').forEach(n=>{
    const k=((n.getAttribute('onclick')||'').split("'")[1])||'';
    if(SECCIONES_APP.indexOf(k)>=0) n.style.display=(admin||nivelSec(k))?'':'none';
  });
  aplicarLockFreq();
  const p=document.querySelector('.page.on');
  if(window._ses && p){ const k=p.id.replace('page-',''); if(!puedeVer(k)) irInicio(); }
}

function checkLogin(){
  const cfg = getConfig();
  // Siempre mostrar login para que el usuario se identifique
  document.getElementById('login-year').textContent   = cfg.year||'2026';
  document.getElementById('login-empresa').textContent = cfg.empresa||'Planta de Beneficio';
  aplicarTema(ls('mtto_tema')==='claro');
  const ses=ls('mtto_sesion');
  if(ses && ses.token && ses.usuario){
    window._ses=ses; window._esDemo=(ses.rol==='demo');
    aplicarRol();
    document.getElementById('login-overlay').classList.add('hidden');
    irInicio();
    refrescarSesion();
  }
}
function aplicarTema(claro){
  document.body.classList.toggle('light',!!claro);
  const b=document.getElementById('tema-btn'); if(b) b.innerHTML=claro?'&#127769;':'&#9728;&#65039;';
}
function toggleTema(){
  const claro=!document.body.classList.contains('light');
  lsSet('mtto_tema',claro?'claro':'oscuro');
  aplicarTema(claro);
  if(document.getElementById('page-informe').classList.contains('on')) renderInforme();
}

// ── BUSCADOR DE EQUIPOS ───────────────────────────────
let _equiposReg = [];

async function populateRegEquipos(){
  populateTecnicoSelect();
  const aId=document.getElementById('reg-area').value||currentArea;
  if(!_equiposCache[aId]) await fetchEquipos(aId);
  const s=document.getElementById('reg-equipo'); s.innerHTML='<option value="">-- Seleccionar equipo --</option>';
  getEquipos(aId).forEach(e=>{ const o=document.createElement('option'); o.value=e.id; o.textContent=e.codigo?`[${e.codigo}] ${e.descripcion.substring(0,44)}`:e.descripcion.substring(0,52); s.appendChild(o); });
}

function filtrarEquipos(q){
  const dropdown = document.getElementById('eq-dropdown');
  if(q) document.getElementById('reg-equipo').value = '';
  // Load equipos if not loaded yet
  if(!_equiposReg || !_equiposReg.length){
    const aId = document.getElementById('reg-area').value || currentArea;
    _equiposReg = getEquipos(aId);
  }
  if(!_equiposReg || !_equiposReg.length){ dropdown.style.display='none'; return; }
  if(q !== undefined && q.length < 1){ dropdown.style.display='none'; return; }
  const ql = q.toLowerCase();
  // Use _equiposReg if loaded, else read from hidden select
  let source = _equiposReg;
  if(!source || !source.length){
    const opts = document.getElementById('reg-equipo-hidden').options;
    source = Array.from(opts).filter(o=>o.value).map(o=>({
      id: o.value,
      descripcion: o.textContent.replace(/^\\[.*?\\] /,''),
      codigo: o.textContent.match(/^\\[(.*?)\\]/)?.[1]||''
    }));
  }
  const source2 = _equiposReg.length ? _equiposReg : source;
  const matches = !ql ? source2.slice(0,15) : source2.filter(e =>
    e.descripcion.toLowerCase().includes(ql) ||
    (e.codigo||'').toLowerCase().includes(ql)
  ).slice(0, 15);
  if(!matches.length){ dropdown.style.display='none'; return; }
  dropdown.innerHTML = matches.map(e => `
    <div onclick="seleccionarEquipo(${e.id},'${e.descripcion.replace(/'/g,"\\'")}','${(e.codigo||'').replace(/'/g,"\\'")}');"
      style="padding:8px 12px;cursor:pointer;font-size:12px;border-bottom:1px solid var(--bd);"
      onmouseover="this.style.background='var(--s2)'" onmouseout="this.style.background=''">
      <span style="color:var(--tb);font-weight:600;">${e.descripcion.substring(0,55)}</span>
      ${e.codigo?`<span style="font-size:10px;color:var(--td);margin-left:6px;font-family:var(--mono);">${e.codigo}</span>`:''}
    </div>`).join('');
  dropdown.style.display = 'block';
}

function seleccionarEquipo(id, desc, codigo){
  document.getElementById('reg-equipo').value = id;
  document.getElementById('reg-equipo-search').value = codigo ? `[${codigo}] ${desc}` : desc;
  document.getElementById('eq-dropdown').style.display = 'none';
}

// Cerrar dropdown al hacer clic fuera
document.addEventListener('click', function(e){
  const dd = document.getElementById('eq-dropdown');
  const inp = document.getElementById('reg-equipo-search');
  if(dd && inp && !dd.contains(e.target) && e.target !== inp){
    dd.style.display = 'none';
  }
});

// ── EDITAR REGISTRO ───────────────────────────────────
function editarRegistro(id){
  const regs = getRegistrosSync();
  const r = regs.find(x=>x.id===id);
  if(!r){ alert('Registro no encontrado'); return; }
  document.getElementById('reg-edit-id').value = id;
  document.getElementById('reg-edit-fecha').value = r.fecha;
  document.getElementById('reg-edit-freq').value = r.frecuencia; aplicarLockFreq();
  document.getElementById('reg-edit-tecnico').value = r.tecnico||'';
  document.getElementById('reg-edit-obs').value = r.obs||'';
  document.getElementById('reg-edit-overlay').classList.add('on');
}

async function guardarEditReg(){
  const id = parseInt(document.getElementById('reg-edit-id').value);
  const regs = getRegistrosSync();
  const idx = regs.findIndex(x=>x.id===id);
  if(idx<0) return;
  const r = {...regs[idx]};
  r.fecha      = document.getElementById('reg-edit-fecha').value;
  r.frecuencia = document.getElementById('reg-edit-freq').value;
  r.tecnico    = document.getElementById('reg-edit-tecnico').value;
  r.obs        = document.getElementById('reg-edit-obs').value;
  try{
    await fetch('/api/registros',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(r)});
  }catch(e){ alert('Error: '+e.message); return; }
  // Update equipo ultima_fecha
  const eq = getEquipos(r.area_id).find(e=>e.id==r.equipo_id);
  if(eq){
    const intervs=(eq.intervenciones||[]).map(iv=>iv.frecuencia===r.frecuencia?{...iv,ultima_fecha:r.fecha}:iv);
    saveEquipo(r.area_id,{...eq,intervenciones:intervs});
    cambiarArea(currentArea);
  }
  closeRegEdit();
  await renderRegistros();
  alert('✅ Registro actualizado');
}

async function eliminarRegistro(){
  const id = parseInt(document.getElementById('reg-edit-id').value);
  if(!confirm('¿Eliminar este registro?')) return;
  try{ await fetch('/api/registros/'+id,{method:'DELETE'}); }
  catch(e){ alert('Error: '+e.message); return; }
  closeRegEdit();
  await renderRegistros();
  cambiarArea(currentArea);
}

function closeRegEdit(e){
  if(!e||e.target===document.getElementById('reg-edit-overlay'))
    document.getElementById('reg-edit-overlay').classList.remove('on');
}

// ── MOSTRAR TAREA AL SELECCIONAR FRECUENCIA ───────────────────
function mostrarTareaFreq(){
  const eqId = document.getElementById('reg-equipo').value;
  const freq  = document.getElementById('reg-freq').value;
  const hint  = document.getElementById('reg-tarea-hint');
  if(!eqId||!freq){ hint.style.display='none'; return; }
  const aId = document.getElementById('reg-area').value||currentArea;
  const eq  = getEquipos(aId).find(e=>e.id==eqId);
  if(!eq){ hint.style.display='none'; return; }
  const iv = (eq.intervenciones||[]).find(i=>i.frecuencia===freq);
  if(iv&&iv.tarea){ hint.textContent='📋 '+iv.tarea; hint.style.display='block'; }
  else { hint.style.display='none'; }
}

let _accCargos=[], _accUsers=[], _accTecs=[];
let _accPerm={};
function simularVista(){
  const v=document.getElementById('sim-sel').value; if(v===''||v==null) return;
  const real=window._real||window._ses; if(!real||real.rol!=='admin') return;
  let ses, nom;
  if(v==='demo'){ const pr={}; SECCIONES_APP.forEach(k=>{ if(k!=='registro') pr[k]='ver'; }); ses=Object.assign({},real,{rol:'demo',permisos:pr}); nom='Usuario Demo'; }
  else { const c=_accCargos[parseInt(v)]; const pr=Object.assign({},_accPerm[c]||{}); if(!SECCIONES_APP.some(k=>pr[k])){ alert('El cargo '+c+' no tiene ninguna sección asignada.'); return; } ses=Object.assign({},real,{rol:'user',permisos:pr}); nom='Cargo '+c; }
  window._real=real; window._ses=ses; window._sim=true; window._esDemo=true;
  let b=document.getElementById('sim-bar');
  if(!b){ b=document.createElement('div'); b.id='sim-bar'; b.style.cssText='position:fixed;left:0;right:0;bottom:0;z-index:99999;background:#7c3aed;color:#fff;padding:10px 14px;display:flex;gap:12px;align-items:center;justify-content:center;font-size:13px;font-weight:600;flex-wrap:wrap;'; document.body.appendChild(b); }
  b.innerHTML='&#128065; Simulando: '+_esc(nom)+' <button onclick="salirSimulacion()" style="background:#fff;color:#7c3aed;border:0;border-radius:8px;padding:5px 12px;font-weight:700;cursor:pointer;">Salir de la simulación</button>';
  aplicarRol(); irInicio();
}
function salirSimulacion(){
  if(window._real){ window._ses=window._real; window._real=null; }
  window._sim=false; window._esDemo=false;
  const b=document.getElementById('sim-bar'); if(b) b.remove();
  aplicarRol();
  const nav=Array.from(document.querySelectorAll('.nav-item')).find(n=>(n.getAttribute('onclick')||'').indexOf("goPage('accesos'")===0);
  goPage('accesos',nav||null);
}
async function renderOnline(){
  const e=document.getElementById('acc-online'); if(!e) return;
  try{
    const r=await fetch('/api/usuarios-en-linea'); if(!r.ok) return; const l=await r.json();
    const rol={admin:'Administrador',demo:'Demo',user:'Usuario'};
    e.innerHTML='<div style="font-size:12px;font-weight:700;color:var(--tb);margin-bottom:6px;"><span style="color:var(--green);">&#9679;</span> Conectados ahora ('+l.length+')</div>'
      +(l.length?l.map(u=>'<span style="display:inline-block;font-size:11px;padding:3px 10px;margin:0 6px 6px 0;border-radius:10px;background:rgba(16,185,129,.12);color:var(--tb);">'+u.usuario+(u.tecnico?' - '+u.tecnico:'')+' <span style="color:var(--td);">('+rol[u.rol]+(u.hace>=60?', hace '+Math.floor(u.hace/60)+' min':'')+')</span></span>').join(''):'<span style="font-size:12px;color:var(--td);">Nadie conectado en este momento.</span>');
  }catch(x){}
}
setInterval(function(){ const p=document.getElementById('page-accesos'); if(p&&p.classList.contains('on')&&document.visibilityState==='visible') renderOnline(); },30000);
setInterval(function(){ if(window._ses&&window._ses.token&&document.visibilityState==='visible'&&navigator.onLine) fetch('/api/me').catch(function(){}); },60000);
async function renderAccesos(){
  renderOnline();
  const eu=document.getElementById('acc-usuarios'), ep=document.getElementById('acc-permisos');
  eu.innerHTML='<div style="padding:8px;color:var(--td);font-size:12px;">Cargando...</div>'; ep.innerHTML='';
  try{
    const [ru,rp,rt]=await Promise.all([fetch('/api/usuarios'),fetch('/api/permisos'),fetch('/api/tecnicos')]);
    if(!ru.ok||!rp.ok) throw new Error('No se pudo cargar. Revisa tu conexión.');
    const us=await ru.json(), pm=await rp.json(), tecs=await rt.json();
    _accUsers=us; _accCargos=pm.cargos; _accTecs=tecs; _accPerm=pm.permisos;
    document.getElementById('sim-sel').innerHTML=pm.cargos.map((c,i)=>'<option value="'+i+'">Cargo: '+_esc(c)+'</option>').join('')+'<option value="demo">Usuario Demo (solo lectura)</option>';
    const th='padding:8px 10px;font-size:11px;color:var(--td);text-align:left;white-space:nowrap;', td='padding:8px 10px;font-size:12px;border-top:1px solid var(--bd);';
    const badge=e=>{ const c=e==='activo'?['rgba(16,185,129,.15)','var(--green)']:e==='pendiente'?['rgba(245,158,11,.18)','var(--yellow)']:['var(--s3)','var(--td)']; return '<span style="font-size:10px;font-weight:700;padding:2px 8px;border-radius:8px;background:'+c[0]+';color:'+c[1]+';">'+e+'</span>'; };
    if(!us.length) eu.innerHTML='<div style="font-size:12px;color:var(--td);">Aún no hay usuarios registrados. Los que se registren desde el login aparecerán aquí.</div>';
    else eu.innerHTML='<div style="overflow-x:auto;"><table style="width:100%;border-collapse:collapse;min-width:560px;"><thead><tr style="background:var(--s2);"><th style="'+th+'">Usuario</th><th style="'+th+'">Estado</th><th style="'+th+'">Técnico vinculado</th><th style="'+th+'">Acciones</th></tr></thead><tbody>'+us.map(u=>{
      const opts='<option value="0">-- sin vincular --</option>'+tecs.map(t=>'<option value="'+t.id+'"'+(t.id===u.tecnico_id?' selected':'')+'>'+t.nombre+(t.cargo?' ('+t.cargo+')':' (sin cargo)')+(t.activo===false?' - de baja':'')+'</option>').join('');
      const aviso=(u.estado==='activo'&&(!u.tecnico_id||!u.cargo))?'<div style="font-size:10px;color:var(--red);margin-top:3px;">No podrá entrar: falta técnico o cargo.</div>':'';
      return '<tr><td style="'+td+'font-weight:600;color:var(--tb);">'+u.usuario+'</td><td style="'+td+'">'+badge(u.estado)+'</td><td style="'+td+'"><select class="filt" style="max-width:230px;" onchange="vincularUsuario('+u.id+',this.value)">'+opts+'</select>'+aviso+'</td><td style="'+td+'white-space:nowrap;">'
        +(u.estado!=='activo'?'<button class="btn-primary" style="font-size:11px;padding:4px 10px;" onclick="estadoUsuario('+u.id+',&#39;activo&#39;)">'+(u.estado==='pendiente'?'Aprobar':'Activar')+'</button> ':'<button class="btn-secondary" style="font-size:11px;padding:4px 10px;" onclick="estadoUsuario('+u.id+',&#39;inactivo&#39;)">Desactivar</button> ')
        +'<button class="btn-icon" onclick="claveUsuario('+u.id+')" title="Cambiar contraseña">&#128273;</button> <button class="btn-icon del" onclick="borrarUsuario('+u.id+')" title="Eliminar usuario">&#128465;</button></td></tr>';
    }).join('')+'</tbody></table></div>';
    if(!pm.cargos.length) ep.innerHTML='<div style="font-size:12px;color:var(--td);">Aún no hay cargos. Ponle un cargo a los técnicos (por ejemplo Supervisor o Técnico) y vuelve aquí.</div>';
    else ep.innerHTML='<table style="width:100%;border-collapse:collapse;min-width:760px;"><thead><tr style="background:var(--s2);"><th style="'+th+'">Cargo</th>'+pm.secciones.map(k=>'<th style="'+th+'">'+SEC_LAB[k]+'</th>').join('')+'</tr></thead><tbody>'+pm.cargos.map((c,i)=>'<tr><td style="'+td+'font-weight:700;color:var(--tb);">'+c+'</td>'+pm.secciones.map(k=>{
      const v=(pm.permisos[c]||{})[k]||'none';
      return '<td style="'+td+'"><select class="filt" style="font-size:11px;padding:3px 4px;" onchange="setPermiso('+i+',&#39;'+k+'&#39;,this.value)"><option value="none"'+(v==='none'?' selected':'')+'>Sin acceso</option><option value="ver"'+(v==='ver'?' selected':'')+'>Ver</option><option value="editar"'+(v==='editar'?' selected':'')+'>'+((k==='actividades'||k==='glpi')?'Editar limitado':'Editar')+'</option>'+((k==='actividades'||k==='glpi')?'<option value="total"'+(v==='total'?' selected':'')+'>Editar todo</option>':'')+'</select></td>';
    }).join('')+'</tr>').join('')+'</tbody></table>';
  }catch(e){ eu.innerHTML='<div style="color:var(--red);font-size:12px;">'+e.message+'</div>'; }
}
async function _accPost(url,body){
  try{ const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}); if(!r.ok){ const d=await r.json().catch(()=>({})); throw new Error(typeof d.detail==='string'?d.detail:'No se pudo guardar'); } return true; }
  catch(e){ alert('Error: '+e.message); return false; }
}
async function vincularUsuario(id,v){ if(await _accPost('/api/usuarios/'+id+'/editar',{tecnico_id:parseInt(v)||0})) renderAccesos(); }
async function estadoUsuario(id,e){ if(await _accPost('/api/usuarios/'+id+'/editar',{estado:e})) renderAccesos(); }
async function claveUsuario(id){
  const u=_accUsers.find(x=>x.id===id); const p=prompt('Nueva contraseña para '+(u?u.usuario:'')+' (mínimo 6 caracteres):'); if(p===null) return;
  if(p.length<6){ alert('La contraseña debe tener al menos 6 caracteres.'); return; }
  if(await _accPost('/api/usuarios/'+id+'/editar',{password:p})) alert('Contraseña actualizada.');
}
async function borrarUsuario(id){
  const u=_accUsers.find(x=>x.id===id); if(!confirm('¿Eliminar el usuario '+(u?u.usuario:'')+'? Esta acción no se puede deshacer.')) return;
  try{ await fetch('/api/usuarios/'+id,{method:'DELETE'}); }catch(e){ alert('Error: '+e.message); }
  renderAccesos();
}
async function setPermiso(i,sec,nivel){ await _accPost('/api/permisos',{cargo:_accCargos[i],seccion:sec,nivel:nivel}); }

function cerrarSesion(){
  if(!confirm('¿Cerrar sesión?')) return;
  document.getElementById('login-user').value='';
  document.getElementById('login-pass').value='';
  document.getElementById('login-error').textContent='';
  try{ localStorage.removeItem('mtto_sesion'); }catch(e){}
  window._ses=null; window._esDemo=false; aplicarRol();
  try{ caches.delete('mtto-v1'); }catch(e){}
  document.getElementById('login-overlay').classList.remove('hidden');
  location.reload();
}

</script>
</body>
</html>
"""

SW_JS = """
const CACHE = 'mtto-v1';
self.addEventListener('install', e => { self.skipWaiting(); e.waitUntil(caches.open(CACHE).then(c => c.add('/')).catch(() => {})); });
self.addEventListener('activate', e => { e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())); });
self.addEventListener('fetch', e => {
  const r = e.request;
  if (r.method !== 'GET') return;
  const u = new URL(r.url);
  if (u.origin !== location.origin || u.pathname.indexOf('/api/debug') === 0) return;
  const key = r.mode === 'navigate' ? '/' : r;
  e.respondWith((async () => {
    const net = fetch(r).then(res => { if (res.ok) { const cp = res.clone(); caches.open(CACHE).then(c => c.put(key, cp)).catch(() => {}); } return res; });
    const cached = await caches.match(key);
    if (!cached) { try { return await net; } catch (err) { return Response.error(); } }
    const lento = new Promise(ok => setTimeout(() => ok(null), 6000));
    try { const res = await Promise.race([net.catch(() => null), lento]); if (res) return res; } catch (err) {}
    return cached;
  })());
});
"""

MANIFEST = {
    "name": "Mantenimiento Preventivo", "short_name": "Mantenimiento", "start_url": "/", "scope": "/",
    "display": "standalone", "background_color": "#0f172a", "theme_color": "#2563eb", "lang": "es",
    "icons": [
        {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"}
    ]
}
ICON_192 = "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"
ICON_512 = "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"

@app.get("/sw.js")
def service_worker():
    return Response(content=SW_JS, media_type="application/javascript", headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})

@app.get("/manifest.json")
def manifest():
    return Response(content=json.dumps(MANIFEST), media_type="application/manifest+json")

@app.get("/icon-192.png")
def icon192():
    return Response(content=base64.b64decode(ICON_192), media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})

@app.get("/icon-512.png")
def icon512():
    return Response(content=base64.b64decode(ICON_512), media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})

@app.get("/")
def root(): return HTMLResponse(content=HTML)
