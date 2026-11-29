"""Control desde el celular ([control], apagado por defecto): aprobar el plan y contestar decisiones con un
comentario en el PR de entrega o un mensaje de Telegram.

Solo cuenta lo que viene del autor (login de GitHub en `pr_autores`) o del chat (`[avisos] telegram_chat`)
autorizados, y solo cinco órdenes fijas (`interpretar`); todo lo demás se ignora. El texto nunca se ejecuta:
la respuesta de una DECISIÓN va al cuerpo de la tarea, como con `loopeable responder`.
"""
from __future__ import annotations

import json
import re
import subprocess
import urllib.error
import urllib.request
from datetime import datetime

from . import avisos
from .estado import MAX_PRUEBA, REINICIO_MANUAL, origen_externo

MAX_RESPUESTA = 2000        # caracteres de una respuesta a DECISIÓN
MAX_UPDATES = 50            # mensajes de Telegram por consulta
CADA = 60                   # segundos entre consultas mientras corren tareas
TOLERANCIA_RELOJ = 120      # s: `creado` usa tu reloj y la fecha de la orden el de GitHub/Telegram
ESPERA_TG = 25              # long polling de Telegram mientras se espera una orden sin tareas en curso

_ID = r"T\d{1,4}"
_ORDEN = re.compile(rf"""\s*/?(?:
      (?P<ok>ok|aprobar(?:\s+todas?)?)
    | aprobar\s+(?P<ids>{_ID}(?:\s*,\s*{_ID})*)
    | responder\s+(?P<tid>{_ID})\s*:\s*(?P<texto>\S.*)
    | (?P<parar>parar)
    | (?P<estado>estado)
    )(?:@\w+)?\s*$""", re.I | re.S | re.X)


def interpretar(texto: str) -> tuple | None:
    """La orden de un comentario o mensaje, o None si no es exactamente una de estas (mayúsculas aparte, con o sin
    «/» al inicio como en Telegram):
      ok | aprobar | aprobar todas      → ("aprobar", "todas")   (solo las de origen propio, ver `aprobar`)
      aprobar T03[,T04]                 → ("aprobar", "T03,T04")
      responder T03: texto              → ("responder", "T03", texto)
      parar | estado                    → ("parar",) | ("estado",)"""
    m = _ORDEN.fullmatch(texto or "")
    if not m:
        return None
    if m["ok"]:
        return ("aprobar", "todas")
    if m["ids"]:
        return ("aprobar", ",".join(i.strip().upper() for i in m["ids"].split(",")))
    if m["tid"]:
        return ("responder", m["tid"].upper(), m["texto"].strip()[:MAX_RESPUESTA])
    return ("parar",) if m["parar"] else ("estado",)


def aprobar(est, texto: str, hasta: float) -> tuple[list[str], list[str]]:
    """PROPUESTA → PENDIENTE. Devuelve (aprobadas, rechazos). Solo tareas creadas antes de la orden (`hasta`,
    epoch): un «ok» no aprueba lo que se planeó después, que el dueño no vio. Un ID explícito tiene que existir.
    `creado` sale del reloj local y `hasta` del servidor del mensaje: con TOLERANCIA_RELOJ s de margen, un reloj
    local adelantado no hace perder un «ok» legítimo.
    «ok» / «todas» solo aprueba tareas de origen propio (bandeja, archivos del repo): las de un issue de GitHub o una
    página de Notion las escribió un tercero y necesitan su ID explícito («aprobar T03»), que el dueño haya leído."""
    hasta += TOLERANCIA_RELOJ
    ts = {t["id"]: t for t in est.todas()}
    if texto in ("", "todas", "todo"):
        vistas = [i for i, t in ts.items() if t["estado"] == "PROPUESTA" and t["creado"] <= hasta]
        ids = [i for i in vistas if not origen_externo(ts[i])]
        malos = [f"{i} viene de {ts[i]['origen']} (texto de terceros): apruébala con «aprobar {i}»"
                 for i in vistas if origen_externo(ts[i])]
    else:
        ids, malos = [], []
        for i in dict.fromkeys(x.strip() for x in texto.split(",") if x.strip()):
            if i not in ts or ts[i]["creado"] > hasta:
                malos.append(f"{i} no existía al escribir la orden" if i in ts else f"{i} no existe")
            elif ts[i]["estado"] != "PROPUESTA":
                malos.append(f"{i} está {ts[i]['estado']}")
            else:
                ids.append(i)
    for i in ids:
        est.cambiar(i, estado="PENDIENTE")
    return ids, malos


# Una respuesta hecha solo de estas palabras aprueba integrar archivos de control («ok», «sí, intégralo igual»).
AFIRMATIVAS = {"ok", "okay", "si", "sí", "yes", "dale", "va", "adelante", "aprobado", "apruebo", "apruebalo",
               "apruébalo", "integra", "integralo", "intégralo", "integrar", "igual"}


def afirmativa(texto: str) -> bool:
    palabras = re.findall(r"\w+", texto.lower())
    return bool(palabras) and all(p in AFIRMATIVAS for p in palabras)


def sin_aprobar(tid: str) -> str:
    """Clave meta de una tarea que el planificador creó ya en DECISIÓN con [puertas] aprobar_plan: nunca pasó por la
    aprobación del plan, así que contestarla la deja PROPUESTA, no en la cola (`responder`)."""
    return f"sin-aprobar:{tid}"


def responder(est, tid: str, respuesta: str) -> str | None:
    """DECISIÓN → PENDIENTE con la respuesta en el cuerpo. None si salió; si no, el motivo. Si la DECISIÓN era por
    archivos de control (orquestador._integrar), una respuesta afirmativa guarda la aprobación de ese contenido
    exacto; cualquier otra la rechaza y la tarea se rehace de cero con tu respuesta.
    Si la DECISIÓN la pidió el planificador al crearla (`sin_aprobar`), queda PROPUESTA: contestar no es aprobar su
    prueba propia ni, si viene de un issue o de Notion, su texto; se aprueba como cualquier otra."""
    try:
        t = est.tarea(tid)
    except KeyError:
        return f"{tid} no existe"
    if t["estado"] != "DECISIÓN":
        return f"{tid} está {t['estado']}, no espera una decisión"
    if pendiente := est.meta(f"control-pendiente:{tid}"):
        si = afirmativa(respuesta)
        est.poner_meta(f"control-{'aprobado' if si else 'rechazado'}:{tid}", pendiente)
        est.poner_meta(f"control-pendiente:{tid}", "")
        est.evento(tid, "control-aprobado" if si else "control-rechazado", f"{respuesta[:200]} · {pendiente[:1000]}")
    if est.meta(f"revisor-pendiente:{tid}"):
        # DECISIÓN del revisor (último intento sin acuerdo): «ok» la integra tal cual tras pasar las pruebas y la
        # puerta de seguridad; cualquier otra respuesta sigue con un intento normal y tu indicación en el cuerpo.
        est.poner_meta(f"revisor-pendiente:{tid}", "")
        if afirmativa(respuesta):
            est.poner_meta(f"revisor-aceptado:{tid}", "1")
            est.evento(tid, "revisor-aceptado", respuesta[:200])
    est.evento(tid, REINICIO_MANUAL, "responder")   # vuelve a dar el reintento automático sobre la base nueva
    sin_ok = bool(est.meta(sin_aprobar(tid)))
    est.poner_meta(sin_aprobar(tid), "")
    est.cambiar(tid, cuerpo=t["cuerpo"] + f"\n\nRespuesta del dueño a «{t['nota']}»: {respuesta}",
                estado="PROPUESTA" if sin_ok else "PENDIENTE", nota="", intentos=0)
    return None


def texto_respondida(est, tid: str) -> str:
    """Lo que se contesta tras un `responder` que salió: a la cola, o PROPUESTA (con su origen y prueba) si nunca se
    aprobó."""
    t = est.tarea(tid)
    if t["estado"] != "PROPUESTA":
        return f"{tid} vuelve a la cola con tu respuesta."
    return (f"{tid} guardó tu respuesta y queda PROPUESTA: el planificador la creó pidiendo una decisión, sin pasar "
            f"por la aprobación del plan. Apruébala con «aprobar {tid}».\n" + detalle_propuesta(t, "   "))


def detalle_propuesta(t: dict, sangria: str = "     ") -> str:
    """Origen y prueba propia de una tarea, para el aviso de plan y `estado`: lo que aprobarla deja correr."""
    externo = origen_externo(t)
    L = [f"{sangria}origen: {t.get('origen') or '(sin origen)'}" +
         (f" — texto de terceros: «ok» no la aprueba, usa «aprobar {t['id']}»" if externo else "")]
    if prueba := t.get("prueba"):
        # Entera: el planificador no guarda una de más de MAX_PRUEBA. Si una vieja la pasa, el corte se dice.
        resto = len(prueba) - MAX_PRUEBA
        L.append(f"{sangria}prueba propia (se ejecutará con bash): {prueba[:MAX_PRUEBA]}" +
                 (f" [… y {resto} caracteres más que no se muestran: léela con `loopeable ver {t['id']}`]"
                  if resto > 0 else ""))
    return "\n".join(L)


def texto_estado(est) -> str:
    cuenta: dict[str, int] = {}
    ts = est.todas()
    for t in ts:
        cuenta[t["estado"]] = cuenta.get(t["estado"], 0) + 1
    L = [" · ".join(f"{k}: {v}" for k, v in cuenta.items()) or "sin tareas",
         f"Gasto: {est.gasto_total():.2f} USD"]
    L += [f"{t['id']} {t['estado']}: {t['titulo'][:80]}" + (f" — {t['nota'][:200]}" if t["nota"] else "") +
          "\n" + detalle_propuesta(t, "   ")
          for t in ts if t["estado"] in ("PROPUESTA", "DECISIÓN")]
    return "\n".join(L)


def aplicar(est, carpeta, orden: tuple, hasta: float) -> tuple[str, bool]:
    """Aplica una orden ya interpretada, escrita en `hasta` (epoch). Devuelve (texto para contestar, si cambió
    alguna tarea o pidió parar)."""
    if orden[0] == "aprobar":
        ids, malos = aprobar(est, orden[1], hasta)
        texto = f"Aprobadas: {', '.join(ids) or 'ninguna'}." + (f" Sin tocar: {'; '.join(malos)}." if malos else "")
        return texto, bool(ids)
    if orden[0] == "responder":
        malo = responder(est, orden[1], orden[2])
        return (f"Sin tocar: {malo}." if malo else texto_respondida(est, orden[1])), not malo
    if orden[0] == "parar":
        (carpeta / "PARAR").touch()
        return "loopeable parará al terminar las sesiones en curso.", True
    return texto_estado(est), False


# ───────────────────── de dónde llegan ─────────────────────

def _fecha(iso: str) -> float:
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return 0.0


class SinPR(RuntimeError):
    """La rama todavía no tiene PR (gh: «no pull requests found»): no habrá comentarios hasta la primera entrega."""


def comentarios_pr(rama: str, autores: list[str], desde: float, vistos: set[str],
                   cwd) -> list[tuple[str, str, float]]:
    """(id, texto, fecha) de los comentarios nuevos del PR de `rama` escritos por un autor autorizado después de `desde`
    (epoch). Lanza SinPR si la rama no tiene PR, y RuntimeError si gh falla por otra cosa (sin red)."""
    r = subprocess.run(["gh", "pr", "view", rama, "--json", "comments"], cwd=cwd, capture_output=True, text=True,
                       env={**avisos.entorno_gh(), "GH_PROMPT_DISABLED": "1"}, timeout=60)
    if r.returncode != 0:
        lineas = (r.stderr or r.stdout).strip().splitlines()
        if "no pull requests found" in (r.stderr or r.stdout).lower():
            raise SinPR(lineas[-1][:200])
        raise RuntimeError(lineas[-1][:200] if lineas else f"gh salió con {r.returncode}")
    permitidos = {a.lower() for a in autores}
    nuevos = []
    for c in json.loads(r.stdout or "{}").get("comments") or []:
        cid, autor = str(c.get("id") or ""), str((c.get("author") or {}).get("login") or "").lower()
        fecha = _fecha(c.get("createdAt") or "")
        if cid and cid not in vistos and autor in permitidos and fecha >= desde:
            nuevos.append((cid, str(c.get("body") or ""), fecha))
    return nuevos


def _api_telegram(token: str, metodo: str, datos: dict, timeout: float) -> dict:
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{metodo}", data=json.dumps(datos).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(1_000_000) or b"{}")


def _persona_autorizada(m: dict, usuarios: set[str]) -> bool:
    """Quién escribió, no solo dónde. Con [control] telegram_usuarios, su from.id tiene que estar en la lista (así
    sirve un grupo). Sin ella, solo vale el chat privado con el bot: chat.type == "private" y from.id == chat.id; en
    un grupo, cualquiera que entre aprobaría, pararía o contestaría."""
    de, chat = str((m.get("from") or {}).get("id") or ""), m.get("chat") or {}
    if usuarios:
        return de in usuarios
    return chat.get("type") == "private" and bool(de) and de == str(chat.get("id"))


def mensajes_telegram(cfg: dict, offset: int, desde: float,
                      espera: int = 0) -> tuple[list[tuple[str, float]], int]:
    """([(texto, fecha)], offset siguiente) de los mensajes nuevos del chat autorizado escritos después de `desde` por
    una persona autorizada (_persona_autorizada). Los demás (otro chat, otra persona, un bot, editados, sin texto) se
    descartan igual: el offset avanza para no volver a leerlos.
    Lanza la excepción de urllib si falla (el motivo se muestra con avisos._motivo, sin el token)."""
    a = cfg["avisos"]
    usuarios = {str(x) for x in ((cfg.get("control") or {}).get("telegram_usuarios") or [])}
    token = avisos.secreto(a.get("telegram_token_env") or "")
    datos = {"offset": offset, "timeout": espera, "limit": MAX_UPDATES, "allowed_updates": ["message"]}
    r = _api_telegram(token, "getUpdates", datos, espera + 15)
    textos = []
    for u in r.get("result") or []:
        if isinstance(u.get("update_id"), int):
            offset = max(offset, u["update_id"] + 1)
        m = u.get("message") or {}
        if (str((m.get("chat") or {}).get("id")) == str(a["telegram_chat"]).strip()
                and _persona_autorizada(m, usuarios)
                and not (m.get("from") or {}).get("is_bot") and isinstance(m.get("text"), str)
                and (m.get("date") or 0) >= desde):
            textos.append((m["text"], float(m["date"])))
    return textos, offset


def motivo_telegram(e: Exception) -> str:
    """Motivo de un fallo de getUpdates sin el token. HTTP 409: otro proceso lee el mismo bot a la vez; getUpdates
    confirma los updates para todos, así que dos proyectos con un bot se comerían las órdenes (y T01 es T01 en ambos)."""
    m = avisos._motivo(e)
    if isinstance(e, urllib.error.HTTPError) and e.code == 409:
        m += ": otro proceso lee este bot (¿otro proyecto con [control] telegram?); usa un bot por proyecto"
    return m


def contestar_telegram(cfg: dict, texto: str) -> str | None:
    """Respuesta al chat autorizado (nunca a otro). None si salió; si no, el motivo sin el token."""
    a = cfg["avisos"]
    try:
        _api_telegram(avisos.secreto(a.get("telegram_token_env") or ""), "sendMessage",
                      {"chat_id": a["telegram_chat"], "text": avisos.texto_telegram(texto)}, 10)
        return None
    except Exception as e:
        return avisos._motivo(e)
