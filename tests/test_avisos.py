"""Avisos: la URL de ntfy como secreto (ntfy_env). Sin red: urlopen se sustituye por un falso."""
import pytest

from loopeable import avisos
from loopeable.config import DEFECTO, PLANTILLA, _mezclar, avisos_plan

URL = "https://ntfy.example/tema-secreto"


@pytest.fixture
def enviados(monkeypatch):
    monkeypatch.setattr(avisos, "_SECRETOS", {})
    monkeypatch.delenv("LOOPEABLE_FD_SECRETOS", raising=False)
    monkeypatch.delenv("X", raising=False)
    lista = []
    monkeypatch.setattr(avisos.urllib.request, "urlopen", lambda req, timeout=0: lista.append(req))
    return lista


def test_ntfy_env_gana_sobre_ntfy(monkeypatch, enviados):
    monkeypatch.setenv("X", URL)
    avisos.avisar({"avisos": {"ntfy_env": "X", "ntfy": "https://otro.example/x"}}, "t", "hola")
    assert [r.full_url for r in enviados] == [URL]
    assert enviados[0].get_method() == "POST"


def test_guardar_secretos_retira_la_variable(monkeypatch, enviados):
    monkeypatch.setenv("X", URL)
    cfg = {"avisos": {"ntfy_env": "X"}}
    avisos.guardar_secretos(cfg)
    assert "X" not in avisos.os.environ
    avisos.avisar(cfg, "t", "hola")
    assert [r.full_url for r in enviados] == [URL]
    assert avisos.hosts(cfg["avisos"]) == ["ntfy.example"]


def test_hosts_con_ntfy_env_y_con_ntfy(monkeypatch, enviados):
    monkeypatch.setenv("X", URL)
    assert avisos.hosts({"ntfy_env": "X"}) == ["ntfy.example"]      # como root, antes de entrada.sh
    assert avisos.hosts({"ntfy": URL}) == ["ntfy.example"]
    assert avisos.hosts({}) == []


def test_sin_ntfy_no_manda_nada(monkeypatch, enviados):
    avisos.avisar({"avisos": {}}, "t", "hola")
    avisos.avisar({"avisos": {"ntfy_env": "X", "ntfy": ""}}, "t", "hola")   # X no existe
    assert enviados == []


def test_defecto_y_plantilla_tienen_ntfy_env():
    assert DEFECTO["avisos"]["ntfy_env"] == ""
    assert "ntfy_env" in PLANTILLA


def test_avisos_plan_recomienda_ntfy_env_sin_mostrar_la_url():
    cfg = _mezclar(DEFECTO, {"avisos": {"ntfy": URL}})
    textos = [t for t in avisos_plan(cfg) if "ntfy_env" in t]
    assert len(textos) == 1
    assert URL not in textos[0] and "tema-secreto" not in textos[0]
    assert not any("ntfy" in t for t in avisos_plan(DEFECTO))


def test_gh_token_solo_para_la_entrega(monkeypatch, enviados):
    """GH_TOKEN (por el descriptor o del entorno) sale de os.environ, que heredan las sesiones; solo lo ve gh."""
    leer, escribir = avisos.os.pipe()
    avisos.os.write(escribir, b"GH_TOKEN=del-descriptor\n")
    avisos.os.close(escribir)
    monkeypatch.setenv("LOOPEABLE_FD_SECRETOS", str(leer))
    monkeypatch.setenv("GITHUB_TOKEN", "del-entorno")
    avisos.guardar_secretos({"avisos": {}})
    assert "GITHUB_TOKEN" not in avisos.os.environ and "GH_TOKEN" not in avisos.os.environ
    assert avisos.entorno_gh()["GH_TOKEN"] == "del-descriptor"
    # El CLI del SDK corre con os.environ + options.env: ninguno de los dos lleva el token.
    pytest.importorskip("claude_agent_sdk")
    from loopeable import ia
    opciones = ia.opciones_sdk(ia.Sesion(rol="implementador", prompt="", cwd=avisos.os.getcwd(), env={"A": "1"}))
    assert not {"GH_TOKEN", "GITHUB_TOKEN"} & {*avisos.os.environ, *opciones.env}
    assert not {"del-descriptor", "del-entorno"} & {*avisos.os.environ.values(), *opciones.env.values()}


def test_las_pruebas_no_se_comen_el_token_del_desarrollador(tmp_path):
    """Con GH_TOKEN exportado, ninguna prueba lo ve y al terminar sigue en el entorno (conftest.py)."""
    import shutil
    import subprocess
    import sys
    shutil.copy(avisos.os.path.join(avisos.os.path.dirname(__file__), "conftest.py"), tmp_path)
    (tmp_path / "test_x.py").write_text(
        "import os\nfrom loopeable import avisos\n\n"
        "def test_a():\n    assert 'GH_TOKEN' not in os.environ and 'GITHUB_TOKEN' not in os.environ\n"
        "    avisos.guardar_secretos({})\n    assert not avisos._SECRETOS\n\n"
        "def test_b():\n    assert not avisos._SECRETOS\n")
    (tmp_path / "conftest.py").write_text((tmp_path / "conftest.py").read_text() +
        "\n\ndef pytest_sessionfinish(session):\n    import os\n"
        "    print('FIN', os.environ.get('GH_TOKEN'), os.environ.get('GITHUB_TOKEN'))\n")
    env = {**avisos.os.environ, "GH_TOKEN": "real-host", "GITHUB_TOKEN": "otro-host"}
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-s", "-p", "no:cacheprovider", str(tmp_path)],
                       cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "FIN real-host otro-host" in r.stdout
