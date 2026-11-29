"""Estado de la corrida en SQLite (.loopeable/estado.db): seguro con loops en paralelo y reanudable."""
from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path

from .redactar import redactar

ESQUEMA = """
CREATE TABLE IF NOT EXISTS tareas (
  id TEXT PRIMARY KEY, titulo TEXT, cuerpo TEXT, prioridad INTEGER, estado TEXT,
  depende TEXT, profundidad INTEGER, padre TEXT, intentos INTEGER DEFAULT 0,
  costo REAL DEFAULT 0, nota TEXT DEFAULT '', rama TEXT DEFAULT '', origen TEXT, creado REAL,
  prueba TEXT DEFAULT '', externo INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS eventos (ts REAL, tarea TEXT, tipo TEXT, texto TEXT);
CREATE TABLE IF NOT EXISTS fuentes (ruta TEXT PRIMARY KEY, huella TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS meta (clave TEXT PRIMARY KEY, valor TEXT);
CREATE TABLE IF NOT EXISTS sesiones (ts REAL, tarea TEXT, rol TEXT, modelo TEXT, costo REAL, turnos INTEGER,
  segundos REAL, error INTEGER);
"""

# PROPUESTA → (aprobar) → PENDIENTE → EN_CURSO → HECHA | FALLÓ | ESTANCADA | DECISIÓN | NO_PUDE
TERMINALES = {"HECHA", "FALLÓ", "ESTANCADA", "NO_PUDE"}

# Evento que dejan `reintentar` y `responder`: el reintento automático sobre la base nueva tras un choque al integrar
# se cuenta desde el último (orquestador.loop_tarea), así cada vuelta manual a la cola trae el suyo.
REINICIO_MANUAL = "reinicio-manual"

# Origen que pone el código (orquestador._fuentes_github/_fuentes_notion), nunca el planificador. Solo sirve para
# marcar las tareas de un estado.db anterior a la columna `externo`: el origen de una fuente propia es el nombre del
# archivo, que eliges tú y puede empezar igual («Notion ideas.md»).
ORIGENES_EXTERNOS = ("GitHub #", "Notion ")

# Largo máximo de la prueba propia: más larga, el planificador la pierde (orquestador.planear). Así el aviso del plan y
# `estado` la muestran entera y nada se esconde tras el corte.
MAX_PRUEBA = 500


def origen_externo(t: dict) -> bool:
    """True si la tarea salió de un issue de GitHub o una página de Notion (no de tu bandeja ni de un archivo tuyo).
    Lo dice la columna `externo`, que pone el código al crearla, no el texto de su origen."""
    return bool(t.get("externo"))


def tipo_rechazo(motivo: str) -> str:
    """Categoría de un evento `rechazo` (los motivos los escribe orquestador._rechazo, siempre con el mismo inicio)."""
    for inicio, tipo in (("implementador: la sesión falló", "sesión falló"), ("implementador: dijo LISTO", "sin cambios"),
                         ("pruebas", "pruebas"), ("seguridad", "seguridad"), ("revisor", "revisor")):
        if motivo.startswith(inicio):
            return tipo
    return "otro"


def texto_duracion(segundos: float) -> str:
    s = int(round(segundos))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60:02d} s"
    return f"{s // 3600} h {s % 3600 // 60:02d} min"


def texto_metricas(m: dict) -> list[str]:
    """Las métricas de una tarea en líneas cortas, para `loopeable ver`."""
    L = [f"{m['costo_usd']:.2f} USD · {m['vueltas']} vueltas · {m['sesiones']} sesiones · "
         f"{texto_duracion(m['duracion_s'])} en curso ({texto_duracion(m['segundos_ia'])} en sesiones de IA)"]
    if m["modelos"]:
        L.append("Modelos: " + " · ".join(f"{r} {', '.join(ms)}" for r, ms in m["modelos"].items()))
        L.append("USD por rol: " + " · ".join(f"{r} {c:.2f}" for r, c in m["costo_por_rol"].items()))
    L.append("Rechazos: " + (" · ".join(f"{k} {n}" for k, n in m["rechazos"].items()) or "ninguno"))
    return L


def calcular_metricas(tarea: dict, sesiones: list[dict], eventos: list[dict], ahora: float) -> dict:
    """Métricas de una tarea a partir de sus sesiones y eventos (en cualquier orden). Vueltas = sesiones del
    implementador, sin reiniciarse con frenos ni `reintentar` (a diferencia de `intentos`). Duración = tiempo en
    EN_CURSO sumando cada tramo, sin contar lo que pasó en la cola o esperando una decisión. Un `corte` (Ctrl-C o
    SIGTERM) cierra el tramo: la tarea sigue EN_CURSO, pero con loopeable parado no corre nada."""
    modelos, costo_rol = {}, {}
    for s in sesiones:
        vistos = modelos.setdefault(s["rol"], [])
        for m in (s["modelo"] or "por defecto").split(", "):
            if m not in vistos:
                vistos.append(m)
        costo_rol[s["rol"]] = round(costo_rol.get(s["rol"], 0.0) + (s["costo"] or 0.0), 4)
    rechazos, motivos = {}, []
    duracion, desde = 0.0, None
    for e in sorted(eventos, key=lambda e: e["ts"]):
        if e["tipo"] == "rechazo":
            k = tipo_rechazo(e["texto"])
            rechazos[k] = rechazos.get(k, 0) + 1
            motivos.append(" ".join(e["texto"].split())[:200])      # en una línea; el completo, en eventos
        elif e["tipo"] == "estado":
            if desde is not None:
                duracion += e["ts"] - desde
            desde = e["ts"] if e["texto"] == "EN_CURSO" else None
        elif e["tipo"] == "corte" and desde is not None:
            duracion += e["ts"] - desde
            desde = None
    if desde is not None and tarea["estado"] == "EN_CURSO":
        duracion += ahora - desde
    return {"costo_usd": round(tarea["costo"], 4), "intentos": tarea["intentos"],
            "vueltas": sum(s["rol"] == "implementador" for s in sesiones), "sesiones": len(sesiones),
            "rechazos": rechazos, "motivos_rechazo": motivos, "modelos": modelos, "costo_por_rol": costo_rol,
            "segundos_ia": round(sum(s["segundos"] or 0.0 for s in sesiones), 1), "duracion_s": round(duracion, 1)}


# Costo por sesión (USD) si estado.db aún no tiene historia de ese rol: lo medido en las primeras corridas reales.
# El planificador (~0.27) no entra: cuando se muestra el estimado, el plan ya está hecho y pagado. La puerta de
# seguridad usa el modelo del revisor: sin historia, como una revisión completa.
COSTO_DEFECTO = {"implementador": 0.15, "revisor chico": 0.12, "revisor completo": 0.5, "seguridad": 0.5}


def estimar_costo(historico: dict[str, list[float]], tareas: int, restante: float, seguridad: bool = False,
                  porhacer: int = 0) -> dict:
    """Estimado de una vuelta por tarea: implementador + revisión (+ puerta de seguridad si está encendida). Cada rol
    usa el promedio de `historico` (costos de sesiones pasadas) o COSTO_DEFECTO. La revisión se pondera por cuántas
    fueron chicas o completas; sin historia, completa (el estimado avisa, mejor que sobre). Los reintentos, el
    integrador y el vigía no entran (dependen de cómo vaya la corrida): el tope en código sigue mandando.
    `tareas` son las nuevas por aprobar; `porhacer`, todas las que faltan (nuevas + aprobadas + en curso), que gastan
    el mismo saldo: el aviso de que supera el tope compara ese total."""
    prom = {r: (sum(historico[r]) / len(historico[r]) if historico.get(r) else c) for r, c in COSTO_DEFECTO.items()}
    chicas, completas = len(historico.get("revisor chico", [])), len(historico.get("revisor completo", []))
    p_chica = chicas / (chicas + completas) if chicas + completas else 0.0
    revision = p_chica * prom["revisor chico"] + (1 - p_chica) * prom["revisor completo"]
    partes = {"implementador": prom["implementador"], "revisión": revision}
    if seguridad:
        partes["seguridad"] = prom["seguridad"]
    hay = {"implementador": bool(historico.get("implementador")), "revisión": bool(chicas + completas),
           "seguridad": bool(historico.get("seguridad"))}
    por_tarea = round(sum(partes.values()), 2)
    porhacer = max(porhacer, tareas)
    total, total_porhacer = round(por_tarea * tareas, 2), round(por_tarea * porhacer, 2)
    return {"por_tarea": por_tarea, "total": total, "partes": {r: round(v, 2) for r, v in partes.items()},
            "defecto": [r for r in partes if not hay[r]], "porhacer": porhacer, "total_porhacer": total_porhacer,
            "restante": round(restante, 2), "supera": total_porhacer > restante}


def _fuente_costos(e: dict) -> str:
    """De dónde salen los costos: un rol sin historia usa el valor por defecto y el texto lo dice."""
    if not e["defecto"]:
        return "costos de corridas anteriores"
    if len(e["defecto"]) == len(e["partes"]):
        return "costos por defecto"
    return f"costos de corridas anteriores; {' y '.join(e['defecto'])} por defecto"


def texto_estimado(e: dict, tareas: int) -> str:
    partes = " + ".join(f"{r} {v:.2f}" for r, v in e["partes"].items())
    L = (f"💵 Estimado: ~{e['total']:.2f} USD ({tareas} × ~{e['por_tarea']:.2f}: {partes}; {_fuente_costos(e)}"
         f", una vuelta por tarea, sin reintentos ni conflictos).")
    if e["porhacer"] > tareas:
        L += (f" Con las ya aprobadas quedan {e['porhacer']} por hacer: ~{e['total_porhacer']:.2f} USD.")
    L += f" Quedan {max(0.0, e['restante']):.2f} USD del tope."
    if e["supera"]:
        L += (f"\n⚠️  Lo que queda por hacer (~{e['total_porhacer']:.2f} USD) supera lo que queda del tope "
              f"({max(0.0, e['restante']):.2f} USD): aprueba menos tareas o sube [limites] usd; si no, la corrida "
              "frenará a medias.")
    return L


class Estado:
    def __init__(self, carpeta: Path):
        carpeta.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(carpeta / "estado.db", isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(ESQUEMA)
        columnas = {r[1] for r in self.db.execute("PRAGMA table_info(tareas)")}
        if "prueba" not in columnas:              # estado.db de una versión anterior
            self.db.execute("ALTER TABLE tareas ADD COLUMN prueba TEXT DEFAULT ''")
        if "externo" not in columnas:             # antes se deducía del texto del origen: se marca igual una vez
            self.db.execute("ALTER TABLE tareas ADD COLUMN externo INTEGER DEFAULT 0")
            self.db.execute("UPDATE tareas SET externo=1 WHERE " + " OR ".join("substr(origen,1,?)=?"
                                                                                for _ in ORIGENES_EXTERNOS),
                            [x for o in ORIGENES_EXTERNOS for x in (len(o), o)])

    # ── tareas ──
    def nueva(self, titulo: str, cuerpo: str, prioridad: int = 2, depende: list[str] | None = None,
              profundidad: int = 0, padre: str = "", origen: str = "", estado: str = "PENDIENTE",
              prueba: str = "", externo: bool = False) -> str:
        """`prueba` es el comando propio de la tarea; solo lo llena el planificador, nunca el texto libre. `externo`:
        salió de un issue de GitHub o una página de Notion (texto de terceros); lo pone el código, nunca el origen."""
        n = self.db.execute("SELECT COUNT(*) FROM tareas").fetchone()[0] + 1
        tid = f"T{n:02d}"
        self.db.execute("INSERT INTO tareas (id,titulo,cuerpo,prioridad,estado,depende,profundidad,padre,origen,creado,"
                        "prueba,externo) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (tid, titulo, cuerpo, prioridad, estado, json.dumps(depende or []), profundidad, padre,
                         origen, time.time(), prueba, int(bool(externo))))
        self.evento(tid, "creada", titulo)
        return tid

    def tarea(self, tid: str) -> dict:
        r = self.db.execute("SELECT * FROM tareas WHERE id=?", (tid,)).fetchone()
        if not r:
            raise KeyError(tid)
        d = dict(r)
        d["depende"] = json.loads(d["depende"])
        return d

    def todas(self) -> list[dict]:
        return [self.tarea(r[0]) for r in self.db.execute("SELECT id FROM tareas ORDER BY id")]

    def cambiar(self, tid: str, **campos):
        if "depende" in campos:
            campos["depende"] = json.dumps(campos["depende"])
        sets = ", ".join(f"{k}=?" for k in campos)
        self.db.execute(f"UPDATE tareas SET {sets} WHERE id=?", (*campos.values(), tid))
        if "estado" in campos:
            self.evento(tid, "estado", campos["estado"])

    def sumar_costo(self, tid: str, usd: float):
        self.db.execute("UPDATE tareas SET costo = costo + ? WHERE id=?", (usd, tid))

    def listas(self) -> list[dict]:
        """PENDIENTES cuyas dependencias ya están HECHAS, por prioridad."""
        hechas = {t["id"] for t in self.todas() if t["estado"] == "HECHA"}
        ts = [t for t in self.todas() if t["estado"] == "PENDIENTE" and all(d in hechas for d in t["depende"])]
        return sorted(ts, key=lambda t: (t["prioridad"], t["id"]))

    def bloqueadas_sin_salida(self) -> list[dict]:
        """PENDIENTES que ya no pueden llegar a correr: dependen, aunque sea de forma indirecta, de algo terminado sin
        hacer, en DECISIÓN, que no existe o que cierra un ciclo. Punto fijo: crece desde lo que sí puede acabar."""
        ts = self.todas()
        posibles = {t["id"] for t in ts if t["estado"] in ("HECHA", "EN_CURSO", "PROPUESTA")}
        pendientes = [t for t in ts if t["estado"] == "PENDIENTE"]
        crece = True
        while crece:
            nuevas = {t["id"] for t in pendientes if t["id"] not in posibles and all(d in posibles for d in t["depende"])}
            posibles |= nuevas
            crece = bool(nuevas)
        return [t for t in pendientes if t["id"] not in posibles]

    def depende_de(self, desde: str, hasta: str) -> bool:
        """¿`desde` depende, directa o indirectamente, de `hasta`?"""
        deps = {t["id"]: t["depende"] for t in self.todas()}
        vistas, pila = set(), [desde]
        while pila:
            tid = pila.pop()
            for d in deps.get(tid, []):
                if d == hasta:
                    return True
                if d not in vistas:
                    vistas.add(d)
                    pila.append(d)
        return False

    # ── métricas ──
    def registrar_sesion(self, tid: str, rol: str, modelo: str, costo: float, turnos: int, segundos: float,
                         error: bool):
        self.db.execute("INSERT INTO sesiones VALUES (?,?,?,?,?,?,?,?)",
                        (time.time(), tid, rol, modelo, costo, turnos, segundos, int(error)))

    def metricas(self, tareas: list[dict] | None = None) -> dict[str, dict]:
        """Métricas por ID (ver calcular_metricas) de `tareas` o de todas."""
        ts = self.todas() if tareas is None else tareas
        ses, evs = {}, {}
        for r in self.db.execute("SELECT * FROM sesiones"):
            ses.setdefault(r["tarea"], []).append(dict(r))
        for r in self.db.execute("SELECT * FROM eventos WHERE tipo IN ('rechazo','estado','corte')"):
            evs.setdefault(r["tarea"], []).append(dict(r))
        ahora = time.time()
        return {t["id"]: calcular_metricas(t, ses.get(t["id"], []), evs.get(t["id"], []), ahora) for t in ts}

    def costos_historicos(self) -> dict[str, list[float]]:
        """Costo de cada sesión pasada por rol, leído de los eventos («0.123 USD · chico (…)»); la revisión se separa
        en «revisor chico» y «revisor completo». Las sesiones sin costo o con error no cuentan: cortadas a medias,
        bajarían el promedio de una vuelta entera."""
        r: dict[str, list[float]] = {}
        for e in self.db.execute("SELECT tipo, texto FROM eventos WHERE tipo IN ('implementador','revisor','seguridad')"):
            m = re.match(r"(\d+(?:\.\d+)?) USD(?: · (chico|completo))?", e["texto"] or "")
            if not m or float(m.group(1)) <= 0 or " · error: " in e["texto"]:
                continue
            rol = e["tipo"] if e["tipo"] != "revisor" else f"revisor {m.group(2) or 'completo'}"
            r.setdefault(rol, []).append(float(m.group(1)))
        return r

    # ── eventos, fuentes, meta ──
    def evento(self, tarea: str, tipo: str, texto: str = ""):
        """Los eventos guardan comandos, motivos de negación y salidas: los tokens con forma conocida se tapan."""
        self.db.execute("INSERT INTO eventos VALUES (?,?,?,?)", (time.time(), tarea, tipo, redactar(texto)[:4000]))

    def eventos(self, tarea: str | None = None, limite: int = 50) -> list[dict]:
        q = "SELECT * FROM eventos" + (" WHERE tarea=?" if tarea else "") + " ORDER BY ts DESC LIMIT ?"
        return [dict(r) for r in self.db.execute(q, ((tarea, limite) if tarea else (limite,)))]

    def contar_eventos(self, tarea: str, tipo: str, desde: str | None = None) -> int:
        """Eventos `tipo` de la tarea. Con `desde`, solo los posteriores al último evento de ese tipo (por orden de
        inserción, no por reloj: dos eventos pueden caer en el mismo instante)."""
        if desde is None:
            return self.db.execute("SELECT COUNT(*) FROM eventos WHERE tarea=? AND tipo=?",
                                   (tarea, tipo)).fetchone()[0]
        return self.db.execute(
            "SELECT COUNT(*) FROM eventos WHERE tarea=? AND tipo=? AND rowid > "
            "COALESCE((SELECT MAX(rowid) FROM eventos WHERE tarea=? AND tipo=?), 0)",
            (tarea, tipo, tarea, desde)).fetchone()[0]

    def fuente_vista(self, ruta: str, huella: str) -> bool:
        r = self.db.execute("SELECT huella FROM fuentes WHERE ruta=?", (ruta,)).fetchone()
        return bool(r and r[0] == huella)

    def huella_fuente(self, ruta: str) -> str | None:
        r = self.db.execute("SELECT huella FROM fuentes WHERE ruta=?", (ruta,)).fetchone()
        return r[0] if r else None

    def marcar_fuente(self, ruta: str, huella: str):
        self.db.execute("INSERT OR REPLACE INTO fuentes VALUES (?,?,?)", (ruta, huella, time.time()))

    def meta(self, clave: str, defecto: str = "") -> str:
        r = self.db.execute("SELECT valor FROM meta WHERE clave=?", (clave,)).fetchone()
        return r[0] if r else defecto

    def poner_meta(self, clave: str, valor):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (clave, str(valor)))

    def gasto_total(self) -> float:
        return self.db.execute("SELECT COALESCE(SUM(costo),0) FROM tareas").fetchone()[0] + float(self.meta("costo_extra", "0"))

    def sumar_costo_extra(self, usd: float):
        self.poner_meta("costo_extra", float(self.meta("costo_extra", "0")) + usd)
