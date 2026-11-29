"""Una base de datos de Notion como fuente del planificador: API REST con urllib (sin dependencias nuevas).

Solo lee: consulta la base (`POST /databases/{id}/query`) y los bloques de primer nivel de cada página. Topes en
código: cuántas páginas, cuántos bloques y cuánto texto. El token sale de la variable que nombra `[notion]
token_env` y avisos.guardar_secretos lo saca del entorno al arrancar, como el de Telegram. El texto es de terceros:
el orquestador lo pasa como datos (sin `<<<`/`>>>`, ver roles.sin_delimitadores) y sin WebFetch.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request

from .roles import sin_delimitadores

API = "https://api.notion.com/v1"
VERSION = "2022-06-28"
HOST = "api.notion.com"
MAX_PAGINAS = 30
POR_CONSULTA = 100          # páginas por consulta a la base (el máximo de la API)
MAX_CONSULTAS = 5           # consultas a la base por lectura: las páginas ajenas no ocupan los MAX_PAGINAS lugares
MAX_BLOQUES = 100
MAX_TEXTO = 8000
MAX_RESPUESTA = 5_000_000   # bytes por respuesta: una base enorme no llena la memoria
TIMEOUT = 30                # segundos por llamada
MAX_SEGUNDOS = 60           # tope de toda la lectura: corre en un hilo (asyncio.to_thread, como gh), así no
                            # congela el bucle; el tope evita que una corrida espere a Notion sin fin


def id_base(texto: str) -> str:
    """El id (32 hex, sin guiones) a partir del id o de la URL (el último antes de `?`, que trae el de la vista);
    vacío si no hay uno válido."""
    hallados = re.findall(r"(?<![0-9a-f])([0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12})(?![0-9a-f])",
                          str(texto).lower().split("?")[0])
    return hallados[-1].replace("-", "") if hallados else ""


def _motivo(e: Exception) -> str:
    """Motivo de un fallo sin el token."""
    if isinstance(e, urllib.error.HTTPError):
        return f"HTTP {e.code}"
    if isinstance(e, urllib.error.URLError):
        return f"sin conexión ({type(e.reason).__name__})"
    return type(e).__name__


def _pedir(token: str, ruta: str, datos: dict | None = None, limite: float | None = None) -> dict:
    """Una llamada a la API; con `limite` (time.monotonic) el timeout no pasa de ahí."""
    espera = TIMEOUT if limite is None else min(TIMEOUT, limite - time.monotonic())
    if espera <= 0:
        raise RuntimeError(f"tardó más de {MAX_SEGUNDOS} s")
    req = urllib.request.Request(
        API + ruta, data=None if datos is None else json.dumps(datos).encode(),
        method="GET" if datos is None else "POST",
        headers={"Authorization": f"Bearer {token}", "Notion-Version": VERSION, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=espera) as r:
            cuerpo = r.read(MAX_RESPUESTA + 1)
    except Exception as e:
        raise RuntimeError(_motivo(e)) from None
    if len(cuerpo) > MAX_RESPUESTA:
        raise RuntimeError("respuesta demasiado grande")
    try:
        d = json.loads(cuerpo)
    except ValueError:
        raise RuntimeError("respuesta que no es JSON") from None
    if not isinstance(d, dict):
        raise RuntimeError("respuesta inesperada")
    return d


def _rico(lista) -> str:
    return "".join(str(t.get("plain_text") or "") for t in lista or [] if isinstance(t, dict))


def _valor(p: dict) -> str:
    """Una propiedad de la página como texto; vacío si es de un tipo que no aporta (personas, relaciones…)."""
    tipo = p.get("type")
    v = p.get(tipo)
    if tipo in ("title", "rich_text"):
        return _rico(v)
    if tipo in ("select", "status"):
        return str((v or {}).get("name") or "")
    if tipo == "multi_select":
        return ", ".join(str(o.get("name") or "") for o in v or [] if isinstance(o, dict))
    if tipo == "checkbox":
        return "sí" if v else "no"
    if tipo == "date":
        return str((v or {}).get("start") or "")
    if tipo in ("number", "url", "email", "phone_number"):
        return "" if v is None else str(v)
    return ""


_PREFIJO = {"heading_1": "# ", "heading_2": "## ", "heading_3": "### ", "bulleted_list_item": "- ",
            "numbered_list_item": "1. ", "quote": "> ", "callout": "> "}


def texto_pagina(pagina: dict, bloques: list) -> str:
    """La página como fuente: título, propiedades (por nombre, así la huella no cambia por el orden) y el texto de
    sus bloques de primer nivel. Sin fechas de edición, recortada y sin `<<<`/`>>>`."""
    props = pagina.get("properties") or {}
    titulo, lineas = "", []
    for nombre in sorted(props):
        p = props[nombre]
        if not isinstance(p, dict):
            continue
        if p.get("type") == "title":
            titulo = " ".join(_valor(p).split())[:300]
        elif valor := " ".join(_valor(p).split()):
            lineas.append(f"- {' '.join(str(nombre).split())[:100]}: {valor[:500]}")
    cuerpo = []
    for b in bloques:
        if not isinstance(b, dict) or not isinstance(b.get(b.get("type")), dict):
            continue
        tipo, contenido = b["type"], b[b["type"]]
        texto = _rico(contenido.get("rich_text"))
        if tipo == "to_do":
            texto = ("[x] " if contenido.get("checked") else "[ ] ") + texto
        elif tipo == "code":
            texto = f"```\n{texto}\n```"
        if texto.strip():
            cuerpo.append(_PREFIJO.get(tipo, "") + texto)
    texto = "\n".join(lineas) + ("\n\n" if lineas else "") + "\n\n".join(cuerpo)
    texto = sin_delimitadores(texto.replace("\r\n", "\n"))
    if len(texto) > MAX_TEXTO:
        texto = texto[:MAX_TEXTO] + f"\n[… recortado a {MAX_TEXTO} caracteres]"
    return f"# Página de Notion: {sin_delimitadores(titulo) or '(sin título)'}\n\n{texto.strip()}\n"


def _usuario(u) -> str:
    """El id (32 hex) de un objeto usuario de la API (`created_by`, `last_edited_by`); vacío si no viene."""
    return id_base(u.get("id") or "") if isinstance(u, dict) else ""


def leer_base(token: str, base: str, autores=(), ignoradas: list | None = None,
              resumen: dict | None = None) -> list[dict]:
    """Las páginas de la base (hasta MAX_PAGINAS, sin las archivadas): [{id, url, texto}]. RuntimeError si falla o
    si todo junto pasa de MAX_SEGUNDOS (con la API lenta, hasta 35 llamadas de 30 s bloquearían el bucle asyncio).
    Con `autores` (ids de usuario), solo entran las páginas que creó y editó por última vez uno de ellos: cualquiera
    con edición en la base podría escribir una página nueva o cambiar una ya planeada. Las demás no se leen (ni sus
    bloques) y sus ids van a `ignoradas`. Las ajenas no cuentan para el tope: la consulta sigue por páginas (hasta
    MAX_CONSULTAS de POR_CONSULTA) hasta juntar MAX_PAGINAS propias, así nadie desplaza las tuyas creando muchas. Si
    aun así quedan páginas sin mirar, `resumen["incompleta"]` queda en True (el orquestador lo avisa)."""
    permitidos = {id_base(a) for a in autores} - {""}
    base = id_base(base)
    if not base:
        raise RuntimeError("[notion] base no es un id de base válido")
    if not token:
        raise RuntimeError("la variable de [notion] token_env no está definida")
    limite = time.monotonic() + MAX_SEGUNDOS
    paginas, cursor = [], None
    for consulta in range(MAX_CONSULTAS):
        pedido = {"page_size": POR_CONSULTA} | ({"start_cursor": cursor} if cursor else {})
        d = _pedir(token, f"/databases/{base}/query", pedido, limite)
        for p in (d.get("results") or [])[:POR_CONSULTA]:
            if len(paginas) >= MAX_PAGINAS:
                break
            if not isinstance(p, dict) or p.get("object") != "page" or p.get("archived") or p.get("in_trash"):
                continue
            pid = id_base(p.get("id") or "")
            if not pid:
                continue
            if permitidos and not (_usuario(p.get("created_by")) in permitidos
                                   and _usuario(p.get("last_edited_by")) in permitidos):
                if ignoradas is not None:
                    ignoradas.append(pid)
                continue
            hijos = _pedir(token, f"/blocks/{pid}/children?page_size={MAX_BLOQUES}", limite=limite)
            url = str(p.get("url") or "")
            paginas.append({"id": pid, "texto": texto_pagina(p, (hijos.get("results") or [])[:MAX_BLOQUES]),
                            "url": url if re.fullmatch(r"https://(www\.)?notion\.so/[^\s<>]+", url) else ""})
        cursor = d.get("next_cursor") if d.get("has_more") else None
        if len(paginas) >= MAX_PAGINAS or not isinstance(cursor, str) or not cursor:
            break
    else:
        if resumen is not None:                         # MAX_CONSULTAS llenas y la base sigue: quedan sin mirar
            resumen["incompleta"] = True
    return paginas
