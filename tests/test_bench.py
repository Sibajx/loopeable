import json
import os
from pathlib import Path

import pytest

AQUI = Path(__file__).parent
os.environ["LOOPEABLE_IA_FALSA"] = str(AQUI / "ia_falsa.py")

from loopeable import bench  # noqa: E402


def _por_tarea(ruta: Path) -> dict:
    return {(r["variante"], r["tarea"]): r for r in json.loads(ruta.read_text())}


def test_banco_del_repo_con_ia_falsa_sin_falsos_hecha(tmp_path):
    salida = tmp_path / "r.json"
    assert bench.main(["--dir", str(AQUI.parent / "bench"), "--json", str(salida)]) == 0
    r = _por_tarea(salida)
    assert r[("base", "suma")]["hecha"] and r[("base", "suma")]["acepta"]
    assert not r[("base", "imposible")]["hecha"] and not r[("base", "imposible")]["acepta"]
    assert r[("base", "contrato")].get("omitida")              # sin [falsa]: solo con Claude real
    assert not any(x["falso"] for x in r.values())


def test_detecta_falso_hecha_y_compara_variantes(tmp_path):
    t = tmp_path / "banco" / "tareas" / "mal"
    (t / "semilla").mkdir(parents=True)
    (t / "semilla" / "README.md").write_text("# x\n")
    (t / "tarea.toml").write_text('titulo = "a.txt debe decir bien"\naceptacion = "grep -qx bien a.txt"\n'
                                  '[falsa]\ntitulo = "escribe a.txt mal"\n')
    (tmp_path / "v.toml").write_text('[base]\n[un-intento]\nlimites.intentos = 1\n')
    salida = tmp_path / "r.json"
    assert bench.main(["--dir", str(tmp_path / "banco"), "--variantes", str(tmp_path / "v.toml"),
                       "--json", str(salida)]) == 1
    r = _por_tarea(salida)
    assert set(r) == {("base", "mal"), ("un-intento", "mal")}
    assert all(x["hecha"] and not x["acepta"] and x["falso"] for x in r.values())


def test_sin_real_no_corre_y_real_con_ia_falsa_tampoco(tmp_path, monkeypatch):
    llamado = []
    monkeypatch.setattr(bench, "correr_tarea", lambda *a, **k: llamado.append(a))
    monkeypatch.delenv("LOOPEABLE_IA_FALSA")
    with pytest.raises(SystemExit, match="--real"):
        bench.main(["--dir", str(AQUI.parent / "bench")])
    monkeypatch.setenv("LOOPEABLE_IA_FALSA", str(AQUI / "ia_falsa.py"))
    with pytest.raises(SystemExit, match="quita una"):
        bench.main(["--dir", str(AQUI.parent / "bench"), "--real"])
    assert not llamado


def test_ajuste_lee_valores_toml():
    assert bench.ajuste("limites.intentos=2") == {"limites": {"intentos": 2}}
    assert bench.ajuste("modelos.implementador=claude-haiku-5-5") == {"modelos": {"implementador": "claude-haiku-5-5"}}
    assert bench.ajuste("puertas.aprobar_plan=true") == {"puertas": {"aprobar_plan": True}}
    with pytest.raises(SystemExit):
        bench.ajuste("sin-igual")


@pytest.mark.parametrize("ajuste, error", [('hecho.pruebas="true"', "pruebas"), ("entrega.rama=main", "rama"),
                                           ("limites.margen_saldo=2", "margen_saldo")])
def test_config_invalida_aborta_antes_de_correr(monkeypatch, ajuste, error):
    llamado = []
    monkeypatch.setattr(bench, "correr_tarea", lambda *a, **k: llamado.append(a))
    with pytest.raises(SystemExit, match=error):
        bench.main(["--dir", str(AQUI.parent / "bench"), "-c", ajuste])
    assert not llamado


def test_tarea_con_excepcion_no_sale_limpio(tmp_path, monkeypatch, capsys):
    def roto(*a, **k):
        raise RuntimeError("git se cayó")
    monkeypatch.setattr(bench, "preparar_repo", roto)
    salida = tmp_path / "r.json"
    assert bench.main(["--dir", str(AQUI.parent / "bench"), "--tarea", "suma", "--json", str(salida)]) == 2
    r = _por_tarea(salida)[("base", "suma")]
    assert r["error"] and "git se cayó" in r["motivo"] and not r["falso"]
    out = capsys.readouterr().out
    assert "1 con error" in out and "No llegaron a correr" in out and "base/suma" in out
