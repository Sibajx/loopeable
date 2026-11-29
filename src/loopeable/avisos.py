"""Avisos al celular (ntfy y/o Telegram). Si fallan, no detienen la corrida, pero `avisar` devuelve qué canal
falló (sin URL ni token) para que el orquestador lo deje en la terminal y en los eventos.

El token de Telegram y la URL de ntfy de `ntfy_env` (quien la conoce lee y escribe en el tema) no se quedan en
el entorno: `guardar_secretos` los saca de os.environ al arrancar, así no lo
heredan las sesiones de los agentes (que tienen Bash) ni las pruebas. En Docker llega por un descriptor
(LOOPEABLE_FD_SECRETOS, ver docker/entrada.sh) para que tampoco aparezca en /proc/1/environ.
El token de GitHub (GH_TOKEN o GITHUB_TOKEN) sigue el mismo camino: solo loopeable lo usa, para el push y el PR
de `[entrega] pr` (`entorno_gh`). El de Notion (la variable de `[notion] token_env`) también: solo lo usa
loopeable para leer la base (`secreto`).
"""
from __future__ import annotations

import json
import os
import sys
import tomllib
import urllib.error
import urllib.parse
import urllib.request

_SECRETOS: dict[str, str] = {}
GH = ("GH_TOKEN", "GITHUB_TOKEN")   # gh usa cualquiera de los dos; ninguno llega a los agentes


def guardar_secretos(cfg: dict):
    """Guarda en memoria el token de Telegram, la URL de ntfy (ntfy_env), el de GitHub y el de Notion y los quita
    del entorno del proceso (las sesiones heredan os.environ)."""
    fd = os.environ.pop("LOOPEABLE_FD_SECRETOS", "")
    if fd.isdigit():
        try:
            with os.fdopen(int(fd), encoding="utf-8") as f:
                for linea in f.read().splitlines():
                    if "=" in linea:
                        k, v = linea.split("=", 1)
                        _SECRETOS[k.strip()] = v.strip()
        except OSError:
            pass
    for nombre in (*nombres_secretos(cfg), *GH):
        if nombre in os.environ:
            _SECRETOS[nombre] = os.environ.pop(nombre)


def nombres_secretos(cfg: dict) -> list[str]:
    """Nombres de las variables secretas que nombra el toml: [avisos] telegram_token_env y ntfy_env, [notion]
    token_env. docker/entrada.sh las saca del entorno antes de arrancar loopeable."""
    a = cfg.get("avisos") if isinstance(cfg.get("avisos"), dict) else {}
    n = cfg.get("notion") if isinstance(cfg.get("notion"), dict) else {}
    r = [a.get("telegram_token_env"), a.get("ntfy_env"), n.get("token_env")]
    return [x for x in r if isinstance(x, str) and x]


def secreto(nombre: str) -> str:
    """El valor guardado de una variable secreta (o, si aún no se guardó, la del entorno); vacío si no hay."""
    return (_SECRETOS.get(nombre) or os.environ.get(nombre, "")) if nombre else ""


def entorno_gh() -> dict[str, str]:
    """Entorno para `git push` y `gh pr create`: el del proceso más el token de GitHub guardado, si hay."""
    env = dict(os.environ)
    token = next((_SECRETOS[n] for n in GH if _SECRETOS.get(n)), "")
    if token:
        env["GH_TOKEN"] = token
    return env


def _url_ntfy(cfg_avisos: dict) -> str:
    """URL de ntfy: la de la variable `ntfy_env` (en memoria o, si aún no se guardó, en el entorno) o, si no hay
    ntfy_env, la escrita en `ntfy`. ntfy_env tiene prioridad."""
    nombre = cfg_avisos.get("ntfy_env") or ""
    if nombre:
        return _SECRETOS.get(nombre) or os.environ.get(nombre, "")
    return cfg_avisos.get("ntfy") or ""


def hosts(cfg_avisos: dict) -> list[str]:
    """Dominios que necesitan los avisos configurados (para el firewall del contenedor)."""
    r = []
    url = _url_ntfy(cfg_avisos)   # firewall.sh lo llama antes de que entrada.sh saque la variable del entorno
    if url:
        r.append(urllib.parse.urlparse(url).hostname or "")
    if cfg_avisos.get("telegram_token_env") and cfg_avisos.get("telegram_chat"):
        r.append("api.telegram.org")
    return [h for h in r if h]


def _motivo(e: Exception) -> str:
    """Motivo de un fallo de envío sin la URL (ntfy) ni el token (Telegram)."""
    if isinstance(e, urllib.error.HTTPError):
        return f"HTTP {e.code}"
    if isinstance(e, urllib.error.URLError):
        return f"sin conexión ({type(e.reason).__name__})"
    return type(e).__name__


def revisar(cfg: dict) -> list[str]:
    """Avisos configurados que no pueden salir (variable vacía, falta el chat o el token), y órdenes de Telegram que no
    contarían (grupo sin [control] telegram_usuarios). Tras guardar_secretos."""
    a, r = cfg.get("avisos", {}), []
    nombre = a.get("ntfy_env") or ""
    if nombre and not _url_ntfy(a):
        r.append(f"[avisos] ntfy_env = \"{nombre}\", pero esa variable no está definida: no saldrán avisos por ntfy.")
    tg = a.get("telegram_token_env") or ""
    if tg and not (_SECRETOS.get(tg) or os.environ.get(tg)):
        r.append(f"[avisos] telegram_token_env = \"{tg}\", pero esa variable no está definida: no saldrán avisos "
                 "por Telegram.")
    if bool(tg) != bool(a.get("telegram_chat")):
        r.append("[avisos] Telegram necesita telegram_token_env y telegram_chat; falta "
                 f"{'telegram_chat' if tg else 'telegram_token_env'}: no saldrán avisos por Telegram.")
    c = cfg.get("control") or {}
    if (c.get("telegram") and str(a.get("telegram_chat") or "").strip().startswith("-")
            and not c.get("telegram_usuarios")):
        # Un id negativo es un grupo; sin telegram_usuarios, control.mensajes_telegram solo acepta el chat privado y
        # descarta todo lo del grupo sin contestar: el «ok» no aprobaría y `correr` esperaría en vano.
        r.append(f"[avisos] telegram_chat = \"{str(a['telegram_chat']).strip()}\" es un grupo y [control] "
                 "telegram_usuarios está vacío: ninguna orden de ese grupo contará. Pon en telegram_usuarios los ids "
                 "de Telegram de quienes pueden ordenar, o usa tu chat privado con el bot.")
    return r


MAX_TELEGRAM = 4000        # Telegram rechaza mensajes de más de 4096 caracteres


def texto_telegram(texto: str) -> str:
    """El mensaje de Telegram, cortado a MAX_TELEGRAM con una marca al final: en un plan largo, el origen y la prueba
    propia de las últimas tareas no desaparecen sin que se note."""
    if len(texto) <= MAX_TELEGRAM:
        return texto
    marca = "\n\n[… mensaje cortado: falta el resto; antes de aprobar, mira cada tarea con `loopeable ver Txx`]"
    return texto[:MAX_TELEGRAM - len(marca)] + marca


def avisar(cfg: dict, titulo: str, texto: str, urgente: bool = False) -> list[str]:
    """Manda el aviso por los canales configurados. Devuelve los fallos ("ntfy: HTTP 404"), vacío si salió."""
    a, fallos = cfg.get("avisos", {}), []
    url = _url_ntfy(a)
    if url:
        try:
            req = urllib.request.Request(url, data=texto.encode(), method="POST",
                                         headers={"Title": titulo.encode("utf-8").decode("latin-1", "ignore"),
                                                  "Priority": "high" if urgente else "default",
                                                  "Tags": "repeat"})
            urllib.request.urlopen(req, timeout=10)
        except Exception as e:
            fallos.append(f"ntfy: {_motivo(e)}")
    elif a.get("ntfy_env"):
        fallos.append("ntfy: la variable de ntfy_env no está definida")
    nombre = a.get("telegram_token_env") or ""
    token = _SECRETOS.get(nombre) or os.environ.get(nombre, "")
    if token and a.get("telegram_chat"):
        try:
            datos = json.dumps({"chat_id": a["telegram_chat"], "text": texto_telegram(f"{titulo}\n\n{texto}")}).encode()
            req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=datos,
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=10)
        except Exception as e:
            fallos.append(f"Telegram: {_motivo(e)}")
    elif nombre or a.get("telegram_chat"):
        fallos.append("Telegram: falta el token o telegram_chat")
    return fallos

def hosts_toml(cfg: dict) -> list[str]:
    """Dominios de los avisos y, si `fuentes` tiene "notion", el de la API de Notion."""
    r = hosts(cfg.get("avisos", {}) if isinstance(cfg.get("avisos"), dict) else {})
    if isinstance(cfg.get("fuentes"), list) and "notion" in cfg["fuentes"]:
        r.append("api.notion.com")
    return r


def necesita_github(cfg: dict) -> bool:
    """¿Usa GitHub loopeable mismo? Con "github" en `fuentes` o `[entrega] pr` (y `[control] pr`, que la necesita)."""
    fuentes = cfg.get("fuentes") if isinstance(cfg.get("fuentes"), list) else []
    entrega = cfg.get("entrega") if isinstance(cfg.get("entrega"), dict) else {}
    control = cfg.get("control") if isinstance(cfg.get("control"), dict) else {}
    return "github" in fuentes or entrega.get("pr") is True or control.get("pr") is True


if __name__ == "__main__":
    # python3 -I -m loopeable.avisos <loopeable.toml>: dominios para el firewall.
    # python3 -I -m loopeable.avisos --github <loopeable.toml>: sale con 0 si el toml usa GitHub (firewall.sh abre
    # entonces los rangos publicados de GitHub); con 1 si no o si no se pudo leer.
    # python3 -I -m loopeable.avisos --secretos <loopeable.toml>: nombres de las variables secretas (entrada.sh).
    args = sys.argv[1:]
    github = args[:1] == ["--github"]
    secretos = args[:1] == ["--secretos"]
    if github or secretos:
        args = args[1:]
    try:
        with open(args[0], "rb") as f:
            cfg = tomllib.load(f)
    except (OSError, IndexError, tomllib.TOMLDecodeError):
        sys.exit(1 if github else 0)
    if github:
        sys.exit(0 if necesita_github(cfg) else 1)
    if secretos:
        print("\n".join(nombres_secretos(cfg)))
        sys.exit(0)
    print("\n".join(hosts_toml(cfg)))
