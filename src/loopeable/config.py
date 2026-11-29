"""Lee loopeable.toml (en la raíz del proyecto) y rellena los valores por defecto."""
from __future__ import annotations

import copy
import math
import re
import tomllib
from pathlib import Path

from . import notion

ARCHIVO = "loopeable.toml"

DEFECTO: dict = {
    "objetivo": "",
    "perfil": "generico",
    # De dónde sale el trabajo: "bandeja" (.loopeable/bandeja/*.md), "github" (issues abiertos con la etiqueta
    # `loopeable` y autor con permiso de escritura en el repo, vía gh), "notion" (páginas de la base de [notion]) y/o rutas a .md del proyecto (p. ej. PENDIENTES.md)
    "fuentes": ["bandeja"],
    "hecho": {
        "pruebas": [],          # comandos que deben salir 0; vacío = se detectan
        "criterios": [],        # criterios extra que aplican a TODAS las tareas
        "timeout_pruebas": 900,
    },
    "limites": {
        "usd": 20.0,            # tope de gasto de toda la corrida
        "usd_por_sesion": 4.0,  # tope de cada sesión de un agente
        "usd_minimo_sesion": 0.5,   # ninguna sesión arranca con un tope menor (no alcanza ni para cargar el contexto)
        "fraccion_util_sesion": 0.5,  # ni con menos de esta fracción de usd_por_sesion: cierra la corrida sin quemar saldo
        "margen_saldo": 0.75,   # fracción del restante que se reparte entre los loops (el tope del SDK no es duro)
        "horas": 6.0,
        "intentos": 3,          # vueltas de cada loop de tarea
        "tareas": 40,           # tope de tareas (incluye las que crean los loops)
        "profundidad": 2,       # niveles de subtareas (loops que crean loops)
        "paralelo": 4,          # loops de tarea al mismo tiempo
        "turnos_por_sesion": 80,
        # Revisión proporcional: un diff de hasta estas líneas Y archivos lo revisa el modelo del implementador,
        # sin subagentes; uno más grande o con un binario, [modelos] revisor + 3 subagentes en paralelo.
        "diff_chico_lineas": 40,
        "diff_chico_archivos": 3,
        # Rutas que no cuentan para ese tamaño (docs: no necesitan 3 subagentes). Sin "/", solo en la raíz.
        "diff_chico_ignorar": ["*.md", "docs/**"],
    },
    "modelos": {                # vacío = el modelo por defecto de tu Claude Code
        "planificador": "claude-opus-5-5",
        "implementador": "claude-sonnet-5-5",
        "revisor": "claude-opus-5-5",
        "integrador": "claude-sonnet-5-5",
        "vigia": "claude-haiku-5-5",
        "subagentes": "claude-sonnet-5-5",
    },
    "rutas": {
        "permitidas": [],       # vacío = todo, salvo las prohibidas
        # ni leer ni escribir (secretos)
        "prohibidas": [".env", ".env.*", "**/.env", "**/.env.*", "**/*.pem", "**/*.key", "**/id_rsa*",
                       "**/id_ed25519*", "**/id_ecdsa*", "**/id_dsa*",
                       "**/*.p12", "**/credentials*.json", "**/secrets*",
                       # credenciales de herramientas (Claude, gh, AWS, git, npm, PyPI, ssh, docker, kubectl)
                       "**/.credentials.json", "**/.netrc", "**/.git-credentials", "**/.npmrc", "**/.pypirc",
                       "**/.aws/**", "**/.config/gh/**", "**/.ssh/**", "**/.docker/config.json", "**/.kube/config"],
        # se pueden leer pero no escribir
        # (también desde Bash: ahí no se distingue leer de escribir). .claude/, .mcp.json y CLAUDE.md los carga el
        # SDK en la siguiente sesión: un agente que los cambie se daría permisos o instrucciones a sí mismo.
        # `*/**/X/**`: X en una subcarpeta (sub/.github/workflows/), sin mirar la ruta absoluta (un `**/` al inicio
        # también la compara, y un proyecto bajo ~/.github/ o ~/.claude/ quedaría entero de solo lectura).
        "solo_lectura": [".git", ".git/**", "**/.git/**", ".github/workflows/**", "*/**/.github/workflows/**",
                         "loopeable.toml", ".claude/**", "*/**/.claude/**", ".mcp.json", "CLAUDE.md",
                         ".gitattributes"],
    },
    "puertas": {
        "aprobar_plan": True,   # el plan espera tu `loopeable aprobar`
        "seguridad": "",        # ruta al plugin security-suite (vacío = apagada)
        "bloquear_en": ["🔴"],  # veredictos que rechazan la tarea (agrega "🟠" para ser más estricto)
    },
    "entrega": {
        "rama": "loopeable/{fecha}",
        "pr": False,            # abre un PR en borrador con `gh` al terminar (en Docker, con GH_TOKEN por descriptor)
        "subir_tags": False,    # con pr: sube también los tags de puntos de control (loopeable/<rama>/<Txx>)
    },
    "cuenta": {
        # "plan": usa la sesión de Claude Code de esta máquina; consume los límites de tu suscripción y los "$"
        #         del tablero son un equivalente a precios de API, no un cobro.
        # "api":  usa la API key guardada en `api_env` (p. ej. los créditos mensuales de API de Max/Ultra);
        #         los "$" son dinero real de esos créditos y tu plan queda libre para trabajar a mano.
        "modo": "plan",
        # free | pro | max | ultra | team | enterprise — solo para sugerir límites y avisar; no cambia permisos
        "plan": "",
        "api_env": "~/.config/loopeable/api.env",   # archivo (chmod 600) con ANTHROPIC_API_KEY=...
    },
    "avisos": {
        # NOMBRE de la variable con la URL de ntfy (recomendado: la URL es un secreto y así no queda en el toml)
        "ntfy_env": "",
        "ntfy": "",             # URL escrita aquí (no recomendado), p. ej. https://ntfy.sh/mi-tema-secreto
        "telegram_token_env": "",  # NOMBRE de la variable con el token (el valor nunca va aquí)
        "telegram_chat": "",
    },
    "control": {                # aprobar y contestar desde el celular; todo apagado por defecto
        "pr": False,            # lee los comentarios del PR de entrega (gh pr view) de los autores de pr_autores
        "pr_autores": [],       # logins de GitHub autorizados (obligatorio con pr = true)
        "telegram": False,      # lee los mensajes del chat de [avisos] telegram_chat (getUpdates), y de ningún otro
        # ids de usuario de Telegram que pueden ordenar; vacío = solo el chat privado contigo (from.id == chat.id)
        "telegram_usuarios": [],
        "espera_horas": 2.0,    # cuánto espera `correr` una orden si solo quedan PROPUESTA o DECISIÓN (0 = no espera)
    },
    "notion": {                 # solo con "notion" en `fuentes`
        "token_env": "",        # NOMBRE de la variable con el token de la integración (el valor nunca va aquí)
        "base": "",             # id o URL de la base de datos (compártela con la integración)
        # ids de usuario de Notion cuyas páginas entran (creadas y editadas por última vez por uno de ellos);
        # vacío = cualquiera con permiso de edición en la base puede crear tareas (se avisa al arrancar)
        "autores": [],
    },
}


def _mezclar(base: dict, extra: dict) -> dict:
    r = copy.deepcopy(base)
    for k, v in extra.items():
        r[k] = _mezclar(r[k], v) if isinstance(v, dict) and isinstance(r.get(k), dict) else v
    return r


def _nombre_rama_valido(nombre: str) -> bool:
    """Las reglas de `git check-ref-format --branch` que importan aquí, sin llamar a git."""
    if (not nombre or nombre.startswith(("-", "/")) or nombre.endswith(("/", ".")) or nombre == "@"
            or ".." in nombre or "@{" in nombre or "//" in nombre or re.search(r"[\x00-\x20\x7f~^:?*\[\\]", nombre)):
        return False
    return all(p and not p.startswith(".") and not p.endswith(".lock") for p in nombre.split("/"))


# Tipos de lo que el orquestador usa tal cual: un toml raro debe fallar al cargar, no dejar la corrida sin hacer nada
# (`fuentes = "PENDIENTES.md"` se recorre letra por letra) ni reventar después con traceback.
_ENTEROS = {"intentos": 1, "tareas": 1, "paralelo": 1, "turnos_por_sesion": 1,     # nombre: mínimo
            "profundidad": 0, "diff_chico_lineas": 0, "diff_chico_archivos": 0}
_NUMEROS = {"usd": False, "usd_por_sesion": False, "horas": False, "margen_saldo": False,   # nombre: ¿admite 0?
            "usd_minimo_sesion": True, "fraccion_util_sesion": True}


def _es_numero(v) -> bool:
    # TOML admite nan e inf: con `usd = nan` las comparaciones dan False y el freno no salta nunca.
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _lista_texto(v) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def _validar_tipos(cfg: dict) -> None:
    for tabla in ("hecho", "limites", "modelos", "rutas", "puertas", "entrega", "cuenta", "avisos", "notion",
                  "control"):
        if not isinstance(cfg[tabla], dict):
            raise ValueError(f"{ARCHIVO}: [{tabla}] debe ser una tabla.")
    if not isinstance(cfg["perfil"], str):
        raise ValueError(f"{ARCHIVO}: `perfil` debe ser texto.")
    if not _lista_texto(cfg["fuentes"]) or not cfg["fuentes"]:
        raise ValueError(f"{ARCHIVO}: `fuentes` debe ser una lista de textos, p. ej. fuentes = [\"bandeja\", \"PENDIENTES.md\"].")
    if not _lista_texto(cfg["hecho"]["criterios"]):
        raise ValueError(f"{ARCHIVO}: [hecho] criterios debe ser una lista de textos, p. ej. criterios = [\"tests verdes\"].")
    t = cfg["hecho"]["timeout_pruebas"]
    if not _es_numero(t) or t <= 0:
        raise ValueError(f"{ARCHIVO}: [hecho] timeout_pruebas debe ser un número de segundos mayor que 0.")
    L = cfg["limites"]
    for k, minimo in _ENTEROS.items():
        if not isinstance(L[k], int) or isinstance(L[k], bool) or L[k] < minimo:
            raise ValueError(f"{ARCHIVO}: [limites] {k} debe ser un entero ≥ {minimo}.")
    for k, cero in _NUMEROS.items():
        if not _es_numero(L[k]) or L[k] < 0 or (L[k] == 0 and not cero):
            raise ValueError(f"{ARCHIVO}: [limites] {k} debe ser un número {'≥' if cero else '>'} 0.")
    if not _lista_texto(L["diff_chico_ignorar"]):
        raise ValueError(f"{ARCHIVO}: [limites] diff_chico_ignorar debe ser una lista de textos.")
    for k in ("permitidas", "prohibidas", "solo_lectura"):
        if not _lista_texto(cfg["rutas"][k]):
            raise ValueError(f"{ARCHIVO}: [rutas] {k} debe ser una lista de textos.")
    for k, v in cfg["modelos"].items():
        if not isinstance(v, str):
            raise ValueError(f"{ARCHIVO}: [modelos] {k} debe ser texto.")
    p = cfg["puertas"]
    if not isinstance(p["aprobar_plan"], bool):
        raise ValueError(f"{ARCHIVO}: [puertas] aprobar_plan debe ser true o false (sin comillas).")
    if not isinstance(p["seguridad"], str) or not _lista_texto(p["bloquear_en"]):
        raise ValueError(f"{ARCHIVO}: [puertas] seguridad debe ser texto y bloquear_en una lista de textos.")
    for k in ("pr", "subir_tags"):
        if not isinstance(cfg["entrega"][k], bool):
            raise ValueError(f"{ARCHIVO}: [entrega] {k} debe ser true o false (sin comillas).")
    for k in ("modo", "plan", "api_env"):
        if not isinstance(cfg["cuenta"][k], str):
            raise ValueError(f"{ARCHIVO}: [cuenta] {k} debe ser texto.")
    c = cfg["control"]
    if not isinstance(c["pr"], bool) or not isinstance(c["telegram"], bool):
        raise ValueError(f"{ARCHIVO}: [control] pr y telegram deben ser true o false (sin comillas).")
    if not _lista_texto(c["pr_autores"]) or not all(re.fullmatch(r"[A-Za-z0-9-]{1,39}", x) for x in c["pr_autores"]):
        raise ValueError(f"{ARCHIVO}: [control] pr_autores debe ser una lista de logins de GitHub, p. ej. "
                         "pr_autores = [\"tu-usuario\"].")
    if c["pr"] and not c["pr_autores"]:
        raise ValueError(f"{ARCHIVO}: [control] pr = true necesita pr_autores (quién puede aprobar con un "
                         "comentario); sin esa lista cualquiera que comente el PR mandaría.")
    av = cfg["avisos"]
    if c["telegram"] and not (av.get("telegram_token_env") and str(av.get("telegram_chat")).strip()):
        raise ValueError(f"{ARCHIVO}: [control] telegram = true necesita [avisos] telegram_token_env y telegram_chat "
                         "(solo se aceptan mensajes de ese chat).")
    if not isinstance(c["telegram_usuarios"], list) or not all(
            isinstance(x, int) and not isinstance(x, bool) for x in c["telegram_usuarios"]):
        raise ValueError(f"{ARCHIVO}: [control] telegram_usuarios debe ser una lista de ids numéricos de Telegram, "
                         "p. ej. telegram_usuarios = [123456789].")
    if not _es_numero(c["espera_horas"]) or c["espera_horas"] < 0:
        raise ValueError(f"{ARCHIVO}: [control] espera_horas debe ser un número ≥ 0.")
    n = cfg["notion"]
    if not isinstance(n["token_env"], str) or not isinstance(n["base"], str):
        raise ValueError(f"{ARCHIVO}: [notion] token_env y base deben ser texto.")
    if not isinstance(n["autores"], list) or not all(isinstance(x, str) and notion.id_base(x) for x in n["autores"]):
        raise ValueError(f"{ARCHIVO}: [notion] autores debe ser una lista de ids de usuario de Notion (32 caracteres "
                         "hexadecimales, con o sin guiones), p. ej. autores = [\"1a2b3c4d-....\"].")
    if "notion" in cfg["fuentes"]:
        # Un token de Notion (`secret_…` o `ntn_…` y ~45 letras y dígitos) también cumple el patrón de un nombre.
        te = n["token_env"]
        if (not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,39}", te)
                or te.lower().startswith(("secret_", "ntn_"))):
            raise ValueError(f"{ARCHIVO}: con \"notion\" en `fuentes`, [notion] token_env debe ser el NOMBRE de la "
                             "variable con el token (p. ej. token_env = \"NOTION_TOKEN\"), no el token.")
        if not notion.id_base(n["base"]):
            raise ValueError(f"{ARCHIVO}: con \"notion\" en `fuentes`, [notion] base debe ser el id (32 caracteres "
                             "hexadecimales) o la URL de la base de datos.")


def cargar(raiz: Path) -> dict:
    ruta = raiz / ARCHIVO
    if not ruta.exists():
        raise FileNotFoundError(f"No hay {ARCHIVO} en {raiz}. Créalo con /loopeable o `loopeable iniciar`.")
    try:
        cfg = _mezclar(DEFECTO, tomllib.loads(ruta.read_text()))
    except (tomllib.TOMLDecodeError, TypeError, KeyError) as e:   # sintaxis, o una tabla donde va un valor
        raise ValueError(f"{ARCHIVO}: {e}") from None
    validar(cfg)
    return cfg


def validar(cfg: dict) -> None:
    """Todas las comprobaciones de `cargar` sobre una config ya mezclada (la usa también el banco)."""
    if not isinstance(cfg["objetivo"], str):
        raise ValueError(f"{ARCHIVO}: `objetivo` debe ser texto.")
    _validar_tipos(cfg)
    pruebas = cfg["hecho"]["pruebas"]
    if not isinstance(pruebas, list) or not all(isinstance(c, str) and c.strip() for c in pruebas):
        raise ValueError(f"{ARCHIVO}: [hecho] pruebas debe ser una lista de comandos no vacíos, "
                         'p. ej. pruebas = ["uv run pytest -q"].')
    if not cfg["objetivo"].strip():
        raise ValueError(f"{ARCHIVO}: falta `objetivo`.")
    if cfg["cuenta"]["modo"] not in ("plan", "api"):
        raise ValueError(f"{ARCHIVO}: [cuenta] modo debe ser \"plan\" o \"api\".")
    if not 0 < cfg["limites"]["margen_saldo"] <= 1:
        raise ValueError(f"{ARCHIVO}: [limites] margen_saldo debe estar en (0, 1].")
    if not 0 <= cfg["limites"]["fraccion_util_sesion"] <= 1:
        raise ValueError(f"{ARCHIVO}: [limites] fraccion_util_sesion debe estar en [0, 1].")
    rama = cfg["entrega"]["rama"]
    if not isinstance(rama, str):
        raise ValueError(f"{ARCHIVO}: [entrega] rama debe ser texto, p. ej. rama = \"loopeable/{{fecha}}\".")
    # El orquestador hace rama.format(fecha=...): otras llaves ({tema}, {}) reventarían ahí con traceback.
    try:
        ejemplo = rama.format(fecha="2026-01-01_0000")
    except (KeyError, IndexError, ValueError, AttributeError):
        raise ValueError(f"{ARCHIVO}: [entrega] rama solo admite la llave {{fecha}} (rama = \"{rama}\").") from None
    if not _nombre_rama_valido(ejemplo):
        raise ValueError(f"{ARCHIVO}: [entrega] rama no es un nombre de rama válido para git (rama = \"{rama}\"): "
                         "sin espacios, ~ ^ : ? * [ \\, '..', '@{', '//' ni partes que empiecen con '.' o acaben en '.lock'.")
    # Sin {fecha}, espacios ni barras sobrantes: lo que queda no puede ser vacío ni la rama principal.
    # (Antes de integrar se vuelve a comprobar; esto avisa al cargar, antes de gastar nada.)
    base = rama.replace("{fecha}", "").strip().strip("/").strip()
    if base in ("", "main", "master"):
        raise ValueError(f"{ARCHIVO}: [entrega] rama no puede ser la rama principal (main/master) ni quedar vacía "
                         f"(rama = \"{rama}\"); usa algo como rama = \"loopeable/{{fecha}}\".")


PLANES = ("free", "pro", "max", "ultra", "team", "enterprise")

# Sugerencias para correr con modo = "plan" (consume los límites de uso de la suscripción). Son puntos de partida
# conservadores, no reglas de Anthropic: ajústalos según cuánto uso te quede esa semana.
SUGERENCIAS = {
    "pro":        {"paralelo": 1, "planificador": "claude-sonnet-5-5", "revisor": "claude-sonnet-5-5"},
    "max":        {"paralelo": 2, "planificador": "claude-opus-5-5", "revisor": "claude-sonnet-5-5"},
    "ultra":      {"paralelo": 4, "planificador": "claude-opus-5-5", "revisor": "claude-opus-5-5"},
    "team":       {"paralelo": 2, "planificador": "claude-sonnet-5-5", "revisor": "claude-sonnet-5-5"},
    "enterprise": {"paralelo": 2, "planificador": "claude-sonnet-5-5", "revisor": "claude-sonnet-5-5"},
}


def avisos_plan(cfg: dict) -> list[str]:
    """Avisos (y errores) según el tipo de plan. Devuelve textos; lanza SystemExit si no puede funcionar."""
    c, plan = cfg["cuenta"], (cfg["cuenta"].get("plan") or "").lower()
    if plan and plan not in PLANES:
        raise SystemExit(f"[cuenta] plan = \"{plan}\" no es válido: usa uno de {', '.join(PLANES)}.")
    if c["modo"] == "plan" and plan == "free":
        raise SystemExit("El plan Free no incluye Claude Code, así que no puede correr loops con tu plan. "
                         "Usa [cuenta] modo = \"api\" con una API key de platform.claude.com.")
    r = []
    s = SUGERENCIAS.get(plan)
    if c["modo"] == "plan" and s and cfg["limites"]["paralelo"] > s["paralelo"]:
        r.append(f"Con plan {plan} y {cfg['limites']['paralelo']} loops en paralelo puedes agotar tu uso de la semana "
                 f"rápido; sugerido: paralelo = {s['paralelo']}.")
    if c["modo"] == "plan" and plan in ("team", "enterprise"):
        r.append("En Team/Enterprise tu organización puede limitar o medir el uso del Agent SDK; si algo falla por "
                 "permisos, pregúntale a quien administra la cuenta.")
    externas = [f for f in ("github", "notion") if f in (cfg.get("fuentes") or [])]
    if externas and not cfg.get("puertas", {}).get("aprobar_plan", True):
        r.append(f"`fuentes` incluye {' y '.join(externas)} con [puertas] aprobar_plan = false: las tareas que salgan "
                 "de un issue o una página (texto de terceros) correrán sin que las apruebes, prueba propia incluida. "
                 "Pon aprobar_plan = true.")
    if "notion" in (cfg.get("fuentes") or []) and not (cfg.get("notion") or {}).get("autores"):
        r.append("`fuentes` incluye notion con [notion] autores vacío: cualquiera con permiso de edición en la base "
                 "puede crear tareas. Pon en autores los ids de usuario de Notion de quienes pueden pedir trabajo.")
    if cfg.get("avisos", {}).get("ntfy"):
        r.append("[avisos] ntfy tiene la URL escrita en loopeable.toml y quien la vea puede leer tus avisos: "
                 "conviene moverla a una variable de entorno y poner su nombre en [avisos] ntfy_env.")
    return r


def entorno_cuenta(cfg: dict) -> dict[str, str]:
    """Variables de entorno para las sesiones del SDK según [cuenta]. La key nunca se guarda en loopeable.toml."""
    if cfg["cuenta"]["modo"] != "api":
        return {}
    ruta = Path(cfg["cuenta"]["api_env"]).expanduser()
    if not ruta.exists():
        raise SystemExit(f"[cuenta] modo = \"api\" pero no existe {ruta}. Crea el archivo con ANTHROPIC_API_KEY=... "
                         "(chmod 600) o usa modo = \"plan\".")
    if ruta.stat().st_mode & 0o077:
        raise SystemExit(f"{ruta} lo pueden leer otros usuarios: corre `chmod 600 {ruta}`.")
    env = {}
    for linea in ruta.read_text().splitlines():
        linea = linea.strip()
        if linea and not linea.startswith("#") and "=" in linea:
            k, v = linea.split("=", 1)
            env[k.strip().removeprefix("export ").strip()] = v.strip().strip('"\'')
    if not env.get("ANTHROPIC_API_KEY"):
        raise SystemExit(f"{ruta} no tiene ANTHROPIC_API_KEY.")
    return env


PLANTILLA = '''# loopeable.toml — lo que el orquestador necesita saber de este proyecto.
objetivo = "Describe aquí qué quieres lograr"
perfil = "generico"            # generico | python | node | rust | go | security-suite | firmware-esp32 | ruta a un .md
fuentes = ["bandeja"]          # "bandeja" = .loopeable/bandeja/*.md ; "github" = issues con etiqueta loopeable de autores con permiso de escritura (gh) ; "notion" = base de [notion] ; rutas como "PENDIENTES.md"

[hecho]
pruebas = []                   # p. ej. ["uv run pytest -q"]; vacío = loopeable las detecta
criterios = []
timeout_pruebas = 900          # segundos que puede tardar cada comando de pruebas

[limites]
usd = 20
usd_por_sesion = 4
usd_minimo_sesion = 0.5        # ninguna sesión arranca con un tope menor (no alcanzaría); con 0, el piso es 0.01
fraccion_util_sesion = 0.5     # ni con menos de esta fracción de usd_por_sesion: la corrida cierra sin quemar saldo
margen_saldo = 0.75            # fracción del restante que se reparte entre los loops (el tope del SDK no es duro)
horas = 6
intentos = 3
tareas = 40
profundidad = 2
paralelo = 4
turnos_por_sesion = 80
diff_chico_lineas = 40         # hasta 40 líneas y 3 archivos, sin binarios: revisión barata (sin subagentes)
diff_chico_archivos = 3
diff_chico_ignorar = ["*.md", "docs/**"]   # no cuentan para ese tamaño (sin "/", solo en la raíz)

[puertas]
aprobar_plan = true
seguridad = ""                 # ruta a tu clon de security-suite para revisar cada cambio
bloquear_en = ["🔴"]

# Descomenta para cambiarlos. Estos son los valores por defecto; "" = el modelo por defecto de tu Claude Code.
# [modelos]
# planificador = "claude-opus-5-5"
# implementador = "claude-sonnet-5-5"
# revisor = "claude-opus-5-5"          # también la revisión de diffs grandes y la puerta de seguridad
# integrador = "claude-sonnet-5-5"
# vigia = "claude-haiku-5-5"
# subagentes = "claude-sonnet-5-5"

# Frenos de archivos (en código, también desde Bash). Si los cambias, copia la lista entera: reemplaza, no suma.
# [rutas]
# permitidas = []                      # vacío = todo, salvo las prohibidas
# prohibidas = [".env", ".env.*", "**/.env", "**/.env.*", "**/*.pem", "**/*.key", "**/id_rsa*",
#               "**/id_ed25519*", "**/id_ecdsa*", "**/id_dsa*",
#               "**/*.p12", "**/credentials*.json", "**/secrets*",
#               "**/.credentials.json", "**/.netrc", "**/.git-credentials", "**/.npmrc", "**/.pypirc",
#               "**/.aws/**", "**/.config/gh/**", "**/.ssh/**", "**/.docker/config.json",
#               "**/.kube/config"]                                   # ni leer ni escribir
# solo_lectura = [".git", ".git/**", "**/.git/**", ".github/workflows/**", "*/**/.github/workflows/**",
#                 "loopeable.toml", ".claude/**", "*/**/.claude/**", ".mcp.json",
#                 "CLAUDE.md", ".gitattributes"]                     # leer sí, escribir no

[entrega]
rama = "loopeable/{fecha}"
pr = false                     # push + PR en borrador con gh (en Docker: GH_TOKEN en el archivo de secretos)
subir_tags = false             # con pr: sube también los tags locales loopeable/<rama>/<Txx> (puntos de control)

[cuenta]
modo = "plan"                  # plan = tu suscripción · api = la API key de api_env (créditos de API)
plan = ""                      # free | pro | max | ultra | team | enterprise (para sugerencias y avisos)
api_env = "~/.config/loopeable/api.env"

[avisos]
ntfy_env = ""                  # NOMBRE de la variable con la URL de ntfy (p. ej. "NTFY_URL"); la URL es un secreto
# ntfy = ""                    # alternativa no recomendada: la URL escrita aquí queda a la vista
telegram_token_env = ""        # NOMBRE de la variable con el token del bot (el valor nunca va aquí)
telegram_chat = ""             # id del chat que recibe avisos (y, con [control] telegram, el único que ordena)

# Aprobar y contestar decisiones desde el celular (apagado). Órdenes: ok · aprobar T03 · responder T03: texto ·
# parar · estado. Solo de los autores o del chat autorizados; lo demás se ignora y nada se ejecuta.
# [control]
# pr = false                   # comentarios del PR de entrega (necesita [entrega] pr = true y gh)
# pr_autores = []              # logins de GitHub que pueden ordenar, p. ej. ["tu-usuario"]
# telegram = false             # mensajes del chat de [avisos] telegram_chat (chat privado; un bot por proyecto)
# telegram_usuarios = []       # ids de quienes pueden ordenar en un grupo; vacío = solo tu chat privado con el bot
# espera_horas = 2             # cuánto espera `correr` tu orden si solo quedan PROPUESTA o DECISIÓN

# Con "notion" en fuentes: las páginas de esta base son fuentes (texto de terceros: va como datos).
# [notion]
# token_env = "NOTION_TOKEN"   # NOMBRE de la variable con el token de la integración (el valor nunca va aquí)
# base = ""                    # id o URL de la base de datos; compártela con la integración (solo lectura)
# autores = []                 # ids de usuario de Notion: solo entran páginas creadas y editadas por ellos
'''
