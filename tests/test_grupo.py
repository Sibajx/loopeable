"""Varios proyectos en una invocación (`-C a -C b correr`, `--grupo`, `--usd-total`), con la IA falsa."""
import asyncio
import json

import pytest

from test_orquestador import estados, repo  # noqa: F401  (fija LOOPEABLE_IA_FALSA)

from loopeable import grupo
from loopeable.cli import main
from loopeable.estado import Estado


def _dos(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a = repo(tmp_path / "a", [{"titulo": "escribe a.txt uno"}, {"titulo": "escribe b.txt dos"}], paralelo=1)
    b = repo(tmp_path / "b", [{"titulo": "escribe c.txt tres"}])
    return a, b


def test_dos_repos_en_una_corrida_cada_uno_con_su_estado(tmp_path, capsys):
    a, b = _dos(tmp_path)
    (tmp_path / "nogit").mkdir()                      # uno que no arranca no frena a los demás
    main(["-C", str(a), "-C", str(tmp_path / "nogit"), "-C", str(b), "correr"])
    out = capsys.readouterr().out
    res = json.loads(out[out.rindex('{\n  "proyectos"'):])
    assert set(res["proyectos"]) == {str(a), str(tmp_path / "nogit"), str(b)}
    assert "no corrió" in res["proyectos"][str(tmp_path / "nogit")]["motivo"]
    assert res["usd_total"] is None and res["gasto_usd"] > 0
    assert estados(Estado(a / ".loopeable")) == {"escribe a.txt uno": "HECHA", "escribe b.txt dos": "HECHA"}
    assert estados(Estado(b / ".loopeable")) == {"escribe c.txt tres": "HECHA"}
    assert not (tmp_path / "nogit" / ".loopeable" / "estado.db").exists()


def test_tope_global_se_reparte_en_serie(tmp_path):
    a, b = _dos(tmp_path)
    res = asyncio.run(grupo.correr([a, b], 0.05, log=lambda *_: None))
    assert res["gasto_usd"] <= 0.05
    # b arranca con lo que dejó a: su tope es lo que queda del global, no su `usd = 5`
    assert "/0.04 USD" in res["proyectos"][str(b)]["motivo"]
    assert Estado(a / ".loopeable").gasto_total() + Estado(b / ".loopeable").gasto_total() <= 0.05


def test_sin_saldo_global_no_corre_los_que_faltan(tmp_path):
    class Falso:
        def __init__(self, gasto):
            self.L, self.gasto = {"usd": 5}, gasto
            self.est = self

        def gasto_total(self):
            return self.gasto

        async def correr(self):
            self.gasto += 1.0
            return {"motivo": "sin tareas pendientes", "tope": self.L["usd"]}

    previos = {"a": 2.0, "b": 0.0}
    res = asyncio.run(grupo.correr(["a", "b"], 1.0, log=lambda *_: None, fabrica=lambda r: Falso(previos[r])))
    assert res["proyectos"]["a"]["tope"] == 3.0       # lo gastado antes + el global
    assert "tope global agotado" in res["proyectos"]["b"]["motivo"]
    assert res["gasto_usd"] == 1.0


def test_leer_grupo_y_errores(tmp_path):
    (tmp_path / "x").mkdir()
    g = tmp_path / "grupo.toml"
    g.write_text('proyectos = ["x", "~"]\nusd_total = 3\n')
    rutas, usd = grupo.leer(g)
    assert rutas[0] == tmp_path / "x" and usd == 3.0
    for texto in ("proyectos = []", 'proyectos = ["x"]\nusd_total = 0', 'proyectos = ["x"]\notra = 1',
                  'proyectos = "x"', "no es toml ="):
        g.write_text(texto)
        with pytest.raises(ValueError):
            grupo.leer(g)
    with pytest.raises(ValueError, match="dos veces"):
        grupo.raices([tmp_path / "x", tmp_path / "x" / ".." / "x"])
    assert grupo.tope(5, 1.0, None) == 5 and grupo.tope(5, 1.0, 2.0) == 3.0 and grupo.tope(5, 1.0, -1) == 1.0


def test_cli_grupo_valida_antes_de_correr(tmp_path):
    (tmp_path / "x").mkdir()
    casos = [["-C", str(tmp_path / "x"), "-C", str(tmp_path / "falta"), "correr"],
             ["-C", str(tmp_path / "x"), "-C", str(tmp_path / "x"), "estado"],
             ["-C", str(tmp_path / "x"), "correr", "--usd-total", "0"],
             ["-C", str(tmp_path / "x"), "-C", str(tmp_path), "correr", "--cada", "2h"],
             ["-C", str(tmp_path / "x"), "correr", "--grupo", str(tmp_path / "g.toml")]]
    for args in casos:
        with pytest.raises(SystemExit) as e:
            main(args)
        assert isinstance(e.value.code, str)
    assert not (tmp_path / "x" / ".loopeable").exists()


def test_usd_total_sin_C_corre_la_carpeta_actual(tmp_path, monkeypatch, capsys):
    a, _ = _dos(tmp_path)
    monkeypatch.chdir(a)                              # sin -C: la carpeta actual, como `correr` a secas
    main(["correr", "--usd-total", "5"])
    out = capsys.readouterr().out
    res = json.loads(out[out.rindex('{\n  "proyectos"'):])
    assert list(res["proyectos"]) == [str(a.resolve())] and res["usd_total"] == 5
    assert estados(Estado(a / ".loopeable")) == {"escribe a.txt uno": "HECHA", "escribe b.txt dos": "HECHA"}
