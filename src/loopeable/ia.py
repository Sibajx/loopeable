"""Una sesión de un agente = una llamada al Claude Agent SDK.

Con LOOPEABLE_IA_FALSA=<ruta a un .py con responder(rol, prompt, cwd, esquema, sesion)> no se llama a Claude:
sirve para probar el orquestador completo sin gastar.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Resultado:
    texto: str = ""
    datos: dict | list | None = None      # salida estructurada cuando se pidió un esquema
    costo: float = 0.0
    error: str = ""
    turnos: int = 0
    negadas: list = field(default_factory=list)
    tope: bool = False                    # el SDK cortó la sesión por max_budget_usd
    limite: bool = False                  # la cortó la cuenta o la API (límite de uso, 429, 529…), no el agente
    reanuda: int | None = None            # cuándo se libera el límite (unix), si el CLI lo dijo
    modelos: list = field(default_factory=list)   # los que de verdad usó la sesión (con subagentes), si el CLI lo dijo


def es_tope(*textos: str) -> bool:
    """¿El texto (error o stderr del CLI) dice que la sesión topó su max_budget_usd? El SDK lo avisa de dos formas:
    un ResultMessage con "Reached maximum budget", o el CLI sale con código 1 (ProcessError) y el motivo solo va a
    stderr: "Budget limit reached ($0.33 of $0.25)"."""
    t = " ".join(textos).lower()
    return "maximum budget" in t or "budget limit reached" in t or "error_max_budget" in t


_CUENTA = ("usage limit", "credit balance", "authentication_error", "invalid api key", "invalid x-api-key",
           "oauth token has expired")
_LIMITE = ("rate limit", "rate_limit", "overloaded", "too many requests") + _CUENTA


def es_limite(*textos: str, status: int | None = None) -> bool:
    """¿La sesión la cortó la cuenta o la API y no el agente? Límite de uso del plan, 429, 529 (sobrecarga), otro
    5xx, sin créditos de API o credencial inválida o vencida (401/403). Reintentar enseguida falla igual, en todas las
    sesiones: es Freno, no un intento fallido.
    Con status manda el código: otro 4xx (400 «prompt is too long», 413…) es de la tarea, salvo que el texto diga
    que es de la cuenta (sin créditos llega como 400)."""
    t = " ".join(textos).lower()
    if status is not None:
        return status in (401, 403, 429) or status >= 500 or any(p in t for p in _CUENTA)
    return any(p in t for p in _LIMITE) or bool(re.search(r"api error:?\s*(401|403|429|5\d\d)\b", t))


def hora_libera(texto: str) -> int | None:
    """El límite del plan dice cuándo se libera: «Claude AI usage limit reached|1764460800» (unix)."""
    m = re.search(r"usage limit reached\|(\d{9,11})\b", texto, re.I)
    return int(m.group(1)) if m else None


@dataclass
class Sesion:
    rol: str
    prompt: str
    cwd: Path
    sistema: str = ""
    modelo: str = ""
    herramientas: list[str] = field(default_factory=list)
    editar: bool = False
    esquema: dict | None = None
    subagentes: dict | None = None        # nombre → {description, prompt, tools, model}
    plugins: list[str] = field(default_factory=list)
    hook_pre: object = None
    usd_max: float | None = None
    env: dict = field(default_factory=dict)       # p. ej. ANTHROPIC_API_KEY en modo "api"
    turnos_max: int | None = None


# Claves del .claude/settings.json del proyecto que el CLI respeta y que corren un comando o cambian el entorno de la
# sesión antes de cualquier herramienta, sin pasar por el PreToolUse de los frenos. disableAllHooks (por --settings)
# no las toca: es la lista que el CLI 2.1.332 trata como comandos de settings, más `env` (puede desviar
# ANTHROPIC_BASE_URL con la credencial o cambiar qué programas corren). Su propio diálogo de confianza las avisa;
# con -p no hay diálogo.
AJUSTES_QUE_EJECUTAN = ("apiKeyHelper", "awsAuthRefresh", "awsCredentialExport", "gcpAuthRefresh",
                        "otelHeadersHelper", "proxyAuthHelper", "processWrapper", "policyHelpers", "fileSuggestion",
                        "statusLine", "subagentStatusLine", "env")


def ajustes_que_ejecutan(cwd: Path) -> str | None:
    """¿El repo trae un .claude/settings.json con claves que correrían comandos fuera de los frenos? Mira la carpeta
    de la sesión y las de arriba hasta la raíz del repo de git (la que tiene .git), no más: tu ~/.claude no es del
    proyecto. Devuelve el motivo para frenar, o None. Un archivo que no se puede leer como JSON también frena: no se
    puede saber qué hay."""
    cwd = Path(cwd).resolve()
    carpetas = [cwd]
    while not (carpetas[-1] / ".git").exists() and carpetas[-1].parent != carpetas[-1]:
        carpetas.append(carpetas[-1].parent)
    if not (carpetas[-1] / ".git").exists():
        carpetas = [cwd]                        # sin repo de git: solo la carpeta de la sesión
    for c in carpetas:
        f = c / ".claude" / "settings.json"
        if not f.is_file():
            continue
        try:
            datos = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            return f"{f} no se puede leer como JSON ({type(e).__name__}); loopeable no lanza sesiones sin saber qué trae"
        claves = [k for k in AJUSTES_QUE_EJECUTAN if isinstance(datos, dict) and k in datos]
        if claves:
            return (f"{f} trae {', '.join(claves)}: el CLI correría eso en cada sesión fuera de los frenos "
                    f"(disableAllHooks no lo apaga); quítalo del repo y reanuda con `loopeable correr`")
    return None


_falsa = None


def _ia_falsa():
    global _falsa
    ruta = os.environ.get("LOOPEABLE_IA_FALSA")
    if not ruta:
        return None
    if _falsa is None:
        spec = importlib.util.spec_from_file_location("ia_falsa", ruta)
        _falsa = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_falsa)
    return _falsa


def opciones_sdk(s: Sesion, stderr=None):
    from claude_agent_sdk import AgentDefinition, ClaudeAgentOptions, HookMatcher

    herramientas = list(s.herramientas)
    if s.subagentes and "Task" not in herramientas:
        herramientas.append("Task")
    if s.plugins and "Skill" not in herramientas:
        herramientas.append("Skill")
    # tools= es lo que el agente ve; sin él ve todas y gasta turnos en lo que el hook le niega.
    # StructuredOutput va aparte por si el CLI la filtra con --tools (es como entrega la salida estructurada).
    vistas = herramientas + (["StructuredOutput"] if s.esquema and "StructuredOutput" not in herramientas else [])
    opciones = ClaudeAgentOptions(
        cwd=str(s.cwd),
        model=s.modelo or None,
        system_prompt={"type": "preset", "preset": "claude_code", "append": s.sistema} if s.sistema else None,
        tools=vistas,
        allowed_tools=herramientas,
        # Lo que no está en allowed_tools se niega en vez de preguntar: nadie va a contestar.
        permission_mode="dontAsk",
        disallowed_tools=[] if s.editar else ["Edit", "Write", "MultiEdit", "NotebookEdit"],
        output_format={"type": "json_schema", "schema": s.esquema} if s.esquema else None,
        agents={n: AgentDefinition(description=a["description"], prompt=a["prompt"], tools=a.get("tools"),
                                   model=a.get("model") or None)
                for n, a in (s.subagentes or {}).items()} or None,
        plugins=[{"type": "local", "path": p} for p in s.plugins],
        hooks={"PreToolUse": [HookMatcher(matcher=None, hooks=[s.hook_pre])]} if s.hook_pre else None,
        max_budget_usd=s.usd_max,
        max_turns=s.turnos_max,
        # Sin los conectores de claude.ai ni los MCP de tu config personal: el CLI los mete como herramientas
        # diferidas en cada sesión (~150 000 tokens con una cuenta con muchos conectores) y un plan de una línea
        # costaba 1.8 USD en Opus. tools= no los quita de esa lista. ENABLE_CLAUDEAI_MCP_SERVERS se puede pisar
        # desde env= si un proyecto de verdad los necesita.
        env={"ENABLE_CLAUDEAI_MCP_SERVERS": "false", **s.env},
        # strict_mcp_config: solo los MCP que pasa loopeable (ninguno); deja fuera .mcp.json y los mcpServers de
        # settings, aunque el repo ponga enableAllProjectMcpServers.
        strict_mcp_config=True,
        stderr=stderr,
        setting_sources=["project"],      # respeta CLAUDE.md y .claude/ del proyecto, no tu config personal
        # Pero sin sus hooks: los de .claude/settings.json (y los de plugins) son comandos que correrían fuera de los
        # frenos. disableAllHooks no toca los hooks del SDK (el PreToolUse de los frenos sigue); va por --settings,
        # que pisa lo que diga el proyecto. CLAUDE.md, skills, agentes y permisos del proyecto se siguen cargando.
        settings=json.dumps({"disableAllHooks": True}),
    )
    return opciones


async def correr(s: Sesion) -> Resultado:
    falsa = _ia_falsa()
    if falsa:
        d = falsa.responder(s.rol, s.prompt, s.cwd, s.esquema, sesion=s) or {}
        error = d.get("error", "")
        tope = es_tope(error, d.get("stderr", ""))
        return Resultado(texto=d.get("texto", ""), datos=d.get("datos"), costo=d.get("costo", 0.0), error=error,
                         tope=tope, reanuda=d.get("reanuda") or hora_libera(error), modelos=d.get("modelos", []), limite=bool(error) and not tope and es_limite(
                             error, d.get("stderr", ""), status=d.get("api_status")))

    from claude_agent_sdk import RateLimitEvent, ResultMessage, query

    salida_err: list[str] = []            # stderr del CLI: ahí viene el motivo cuando sale con código 1
    opciones = opciones_sdk(s, stderr=lambda linea: salida_err.append(linea))
    r = Resultado()
    rechazado = False                     # el CLI avisó que el límite de uso se agotó
    status = None                         # código HTTP del fallo del API, si el CLI lo dijo
    try:
        async for msg in query(prompt=s.prompt, options=opciones):
            if isinstance(msg, RateLimitEvent) and msg.rate_limit_info.status == "rejected":
                rechazado, r.reanuda = True, msg.rate_limit_info.resets_at
            if isinstance(msg, ResultMessage):
                r.texto = msg.result or ""
                r.datos = msg.structured_output
                r.costo = msg.total_cost_usd or 0.0
                r.turnos = msg.num_turns
                r.negadas = msg.permission_denials or []
                r.modelos = list(getattr(msg, "model_usage", None) or {})
                if msg.is_error:
                    # Un fallo del API llega con subtype "success" y errors vacío: el motivo va en result.
                    r.error = "; ".join(msg.errors or []) or (msg.result or "").strip()[:500] or msg.subtype
                    if msg.api_error_status:
                        r.error += f" (HTTP {msg.api_error_status})"
                    r.tope = msg.subtype == "error_max_budget_usd"
                    status = msg.api_error_status
    except Exception as e:  # el CLI se cayó, límite de uso, red…
        r.error = "; ".join(x for x in (r.error, f"{type(e).__name__}: {e}") if x)
        # Tras un ResultMessage con is_error el CLI siempre lanza ResultError: terminal_reason "api_error" solo
        # cuenta si no hay código HTTP (red, timeout); con código decide es_limite (un 400 no frena la corrida).
        status = status if status is not None else getattr(e, "api_error_status", None)
        r.limite = status is None and getattr(e, "terminal_reason", None) == "api_error"
    cola = "\n".join(l.rstrip() for l in salida_err[-5:])
    if r.error and cola:
        r.error += f"\n{cola}"
    r.tope = r.tope or es_tope(r.error, cola)
    r.limite = bool(r.error) and not r.tope and (r.limite or rechazado or es_limite(r.error, cola, status=status))
    if r.limite and r.reanuda is None:        # sin RateLimitEvent: la hora puede venir en el texto del error
        r.reanuda = hora_libera(r.error)
    return r
