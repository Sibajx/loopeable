"""Las opciones que se le pasan al Agent SDK se construyen bien para cada rol (sin red ni API key)."""
from pathlib import Path

import pytest

from loopeable import config, frenos, ia, roles
from loopeable.config import DEFECTO

pytest.importorskip("claude_agent_sdk")


def test_opciones_implementador_con_subagentes_y_hook():
    s = ia.Sesion(rol="implementador", prompt="x", cwd=Path("/tmp"), modelo="claude-sonnet-5-5",
                  herramientas=roles.TRABAJO, editar=True, esquema=roles.ESQUEMA_IMPLEMENTAR,
                  subagentes=roles.subagentes(roles.PARA_IMPLEMENTAR, "claude-sonnet-5-5"),
                  hook_pre=frenos.hook(Path("/tmp"), DEFECTO["rutas"]), usd_max=2.0, turnos_max=50,
                  env={"ANTHROPIC_API_KEY": "sk-ant-x"})
    o = ia.opciones_sdk(s)
    assert o.permission_mode == "dontAsk"
    assert "Task" in o.allowed_tools and "Edit" in o.allowed_tools
    assert set(o.agents) == {"explorador", "investigador", "probador"}
    assert o.agents["explorador"].tools == ["Read", "Grep", "Glob"]
    assert o.output_format["type"] == "json_schema"
    assert o.max_budget_usd == 2.0 and o.hooks["PreToolUse"]
    assert o.env == {"ENABLE_CLAUDEAI_MCP_SERVERS": "false", "ANTHROPIC_API_KEY": "sk-ant-x"}


def test_opciones_revisor_solo_lectura():
    s = ia.Sesion(rol="revisor", prompt="x", cwd=Path("/tmp"), herramientas=roles.LECTURA, editar=False,
                  esquema=roles.ESQUEMA_REVISION, subagentes=roles.subagentes(roles.PARA_REVISAR, ""))
    o = ia.opciones_sdk(s)
    assert "Edit" in o.disallowed_tools and "Write" in o.disallowed_tools
    assert all(a.tools and "Edit" not in a.tools and "Bash" not in a.tools for a in o.agents.values())


def test_plantillas_sin_variables_sueltas():
    for nombre in ["planificador", "implementador", "revisor", "integrador", "vigia", "seguridad"]:
        assert "{{" not in roles.plantilla(nombre)
    for p in ["generico", "python", "security-suite", "firmware-esp32"]:
        ctx, rev = roles.perfil(p, Path("/tmp"))
        assert ctx.strip() and rev.strip()


@pytest.mark.parametrize("nombre,clave", [("node", "tsc --noEmit"), ("rust", "cargo clippy"), ("go", "go vet")])
def test_perfiles_node_rust_go_se_cargan_por_nombre_y_desde_el_toml(tmp_path, nombre, clave):
    ctx, rev = roles.perfil(nombre, tmp_path)
    assert ctx.startswith("## Sobre este proyecto\n") and clave in ctx
    assert "## Revisión" not in ctx and rev.startswith("- ") and len(rev.splitlines()) >= 4
    (tmp_path / "loopeable.toml").write_text(f'objetivo = "x"\nperfil = "{nombre}"\n')
    assert roles.perfil(config.cargar(tmp_path)["perfil"], tmp_path) == (ctx, rev)


def test_error_del_api_registra_el_motivo_real_y_es_limite(monkeypatch):
    # El CLI manda un fallo del API como is_error con subtype "success" y errors vacío: antes quedaba "success".
    import claude_agent_sdk
    from claude_agent_sdk import RateLimitEvent, ResultMessage
    from claude_agent_sdk.types import RateLimitInfo

    async def query(prompt, options):
        yield RateLimitEvent(rate_limit_info=RateLimitInfo(status="rejected", resets_at=1764460800), uuid="u",
                             session_id="s")
        yield ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=True, num_turns=1,
                            session_id="s", result="API Error: Claude AI usage limit reached", api_error_status=429)

    monkeypatch.delenv("LOOPEABLE_IA_FALSA", raising=False)
    monkeypatch.setattr(ia, "_falsa", None)
    monkeypatch.setattr(claude_agent_sdk, "query", query)
    import asyncio
    r = asyncio.run(ia.correr(ia.Sesion(rol="implementador", prompt="x", cwd=Path("/tmp"))))
    assert r.error == "API Error: Claude AI usage limit reached (HTTP 429)"
    assert r.limite and not r.tope and r.reanuda == 1764460800


def test_cada_rol_solo_ve_sus_herramientas():
    s = ia.Sesion(rol="revisor", prompt="x", cwd=Path("/tmp"), herramientas=roles.LECTURA,
                  esquema=roles.ESQUEMA_REVISION, subagentes=roles.subagentes(roles.PARA_REVISAR, ""))
    o = ia.opciones_sdk(s)
    assert "Bash" not in o.tools and "Edit" not in o.tools
    assert set(o.allowed_tools) == {"Read", "Grep", "Glob", "Task"}
    assert set(o.tools) == set(o.allowed_tools) | {"StructuredOutput"}
    con_plugins = ia.opciones_sdk(ia.Sesion(rol="implementador", prompt="x", cwd=Path("/tmp"),
                                            herramientas=roles.TRABAJO, plugins=["/tmp/plugin"]))
    assert "Skill" in con_plugins.tools and "Skill" in con_plugins.allowed_tools
    assert "StructuredOutput" not in con_plugins.tools and "Task" not in con_plugins.tools
    assert roles.LECTURA == ["Read", "Grep", "Glob"]       # no se modificó la lista del rol


def _correr_con(monkeypatch, *mensajes, error=None):
    """Corre ia.correr con un query simulado que entrega `mensajes` y luego lanza `error` (como el CLI real)."""
    import asyncio

    import claude_agent_sdk

    async def query(prompt, options):
        for m in mensajes:
            yield m
        if error:
            raise error

    monkeypatch.delenv("LOOPEABLE_IA_FALSA", raising=False)
    monkeypatch.setattr(ia, "_falsa", None)
    monkeypatch.setattr(claude_agent_sdk, "query", query)
    return asyncio.run(ia.correr(ia.Sesion(rol="implementador", prompt="x", cwd=Path("/tmp"))))


def _fallo_api(status, texto):
    from claude_agent_sdk import ResultMessage
    from claude_agent_sdk._errors import ResultError
    datos = {"subtype": "success", "is_error": True, "result": texto, "api_error_status": status,
             "terminal_reason": "api_error"}
    return (ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=True, num_turns=1,
                          session_id="s", result=texto, api_error_status=status),
            ResultError("Claude Code returned an error result", data=datos, exit_code=1))


def test_un_400_de_la_tarea_no_es_limite_aunque_llegue_resulterror_api_error(monkeypatch):
    # Antes terminal_reason "api_error" del ResultError marcaba límite: Freno, la tarea volvía a PENDIENTE y la cola
    # quedaba bloqueada en ella para siempre. Un 400 es de la tarea: intento fallido.
    msg, err = _fallo_api(400, "API Error: 400 prompt is too long")
    r = _correr_con(monkeypatch, msg, error=err)
    assert "(HTTP 400)" in r.error and not r.limite
    msg, err = _fallo_api(529, "API Error: 529 overloaded")
    assert _correr_con(monkeypatch, msg, error=err).limite
    from claude_agent_sdk._errors import ResultError
    sin_codigo = ResultError("timeout", data={"terminal_reason": "api_error"}, exit_code=1)
    assert _correr_con(monkeypatch, error=sin_codigo).limite      # sin código HTTP (red, timeout): sí frena


def test_hora_de_liberacion_sale_del_texto_si_no_llego_ratelimitevent(monkeypatch):
    msg, err = _fallo_api(429, "Claude AI usage limit reached|1764460800")
    r = _correr_con(monkeypatch, msg, error=err)
    assert r.limite and r.reanuda == 1764460800
    assert ia.hora_libera("API Error: 529 overloaded") is None


def test_modelos_de_la_sesion_salen_de_model_usage(monkeypatch):
    # Revisión E02: la métrica de modelos usa los que reporta el CLI (con subagentes), no el configurado.
    from claude_agent_sdk import ResultMessage
    uso = {"claude-opus-5-5": {"inputTokens": 1}, "claude-haiku-5-5": {"inputTokens": 2}}
    r = _correr_con(monkeypatch, ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False,
                                               num_turns=1, session_id="s", result="ok", model_usage=uso))
    assert r.modelos == ["claude-opus-5-5", "claude-haiku-5-5"] and not r.error
    sin = _correr_con(monkeypatch, ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False,
                                                 num_turns=1, session_id="s", result="ok"))
    assert sin.modelos == []


def test_sin_conectores_de_claude_ai_ni_mcp_personales():
    # Corrida real del 29-nov: los conectores de claude.ai entraban como herramientas diferidas (~150k tokens) y un
    # plan de una línea costó 1.8 USD. Ninguna sesión los carga, salvo que el proyecto lo pida en env.
    o = ia.opciones_sdk(ia.Sesion(rol="planificador", prompt="x", cwd=Path("/tmp")))
    assert o.strict_mcp_config is True
    assert o.env["ENABLE_CLAUDEAI_MCP_SERVERS"] == "false"
    pisado = ia.opciones_sdk(ia.Sesion(rol="planificador", prompt="x", cwd=Path("/tmp"),
                                      env={"ENABLE_CLAUDEAI_MCP_SERVERS": "true"}))
    assert pisado.env["ENABLE_CLAUDEAI_MCP_SERVERS"] == "true"


def test_sesion_no_corre_hooks_ni_mcp_del_repo_pero_si_los_frenos():
    # El .claude/settings.json del repo trabajado se carga en cada sesión (setting_sources=["project"], para tener
    # CLAUDE.md y sus skills): sus hooks de tipo command correrían fuera de los frenos. disableAllHooks por --settings
    # los apaga (y los de plugins); el hook PreToolUse de los frenos es del SDK y sigue. strict_mcp_config deja
    # fuera .mcp.json y los mcpServers de settings.
    import json

    from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

    s = ia.Sesion(rol="implementador", prompt="x", cwd=Path("/tmp"), herramientas=roles.TRABAJO, editar=True,
                  hook_pre=frenos.hook(Path("/tmp"), DEFECTO["rutas"]))
    o = ia.opciones_sdk(s)
    assert json.loads(o.settings) == {"disableAllHooks": True}
    assert o.strict_mcp_config is True and o.setting_sources == ["project"] and o.hooks["PreToolUse"]
    o.cli_path = "/bin/true"
    cmd = SubprocessCLITransport(prompt="x", options=o)._build_command()
    assert json.loads(cmd[cmd.index("--settings") + 1])["disableAllHooks"] is True
    assert "--strict-mcp-config" in cmd and "--setting-sources=project" in cmd
