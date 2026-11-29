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
    assert o.env == {"ANTHROPIC_API_KEY": "sk-ant-x"}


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
