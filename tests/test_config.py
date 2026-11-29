from pathlib import Path

import pytest

from loopeable import config


def toml(tmp_path: Path, *lineas: str) -> Path:
    (tmp_path / "loopeable.toml").write_text("\n".join(['objetivo = "probar"', *lineas]) + "\n")
    return tmp_path


@pytest.mark.parametrize("rama", ["main", "master", "", "{fecha}", " main ", "/master/", "{fecha}/"])
def test_entrega_rama_principal_o_vacia_se_rechaza(tmp_path, rama):
    r = toml(tmp_path, "[entrega]", f'rama = "{rama}"')
    with pytest.raises(ValueError, match=r"\[entrega\] rama"):
        config.cargar(r)


def test_entrega_rama_no_texto_se_rechaza(tmp_path):
    r = toml(tmp_path, "[entrega]", "rama = 3")
    with pytest.raises(ValueError, match=r"\[entrega\] rama"):
        config.cargar(r)


def test_entrega_rama_valida_se_acepta(tmp_path):
    r = toml(tmp_path, "[entrega]", 'rama = "loopeable/{fecha}"')
    assert config.cargar(r)["entrega"]["rama"] == "loopeable/{fecha}"


def test_entrega_rama_por_defecto_se_acepta(tmp_path):
    assert config.cargar(toml(tmp_path))["entrega"]["rama"] == config.DEFECTO["entrega"]["rama"]


@pytest.mark.parametrize("lineas, campo", [
    (['fuentes = "PENDIENTES.md"'], "fuentes"),             # se recorría letra por letra y no planeaba nada
    (["fuentes = []"], "fuentes"),
    (["[hecho]", 'criterios = "tests verdes"'], "criterios"),
    (["[hecho]", 'timeout_pruebas = "900"'], "timeout_pruebas"),
    (["limites = 5"], r"\[limites\]"),                      # antes: TypeError con traceback
    (["[limites]", 'margen_saldo = "0.5"'], "margen_saldo"),
    (["[limites]", "paralelo = 0"], "paralelo"),            # nunca lanzaba loops y terminaba "bien"
    (["[limites]", "intentos = 0"], "intentos"),
    (["[limites]", "tareas = 2.5"], "tareas"),
    (["[limites]", "usd = true"], "usd"),
    (["[limites]", "horas = 0"], "horas"),
    (["[puertas]", 'aprobar_plan = "false"'], "aprobar_plan"),   # el texto se tomaba como verdadero
    (["[entrega]", 'pr = "no"'], "pr"),
    (["cuenta = 1"], r"\[cuenta\]"),
])
def test_tipos_raros_se_rechazan_con_valueerror(tmp_path, lineas, campo):
    with pytest.raises(ValueError, match=campo):
        config.cargar(toml(tmp_path, *lineas))


@pytest.mark.parametrize("rama", ["loopeable/{fecha}-{tema}", "loopeable/{}", "loopeable/{fecha.year}",
                                  "loopeable/{fecha", "loopeable/{fecha} noche", "loopeable/a..b", "loopeable/x.lock",
                                  "loopeable/.oculta", "loopeable//{fecha}", "loopeable/{fecha}~1"])
def test_entrega_rama_con_otras_llaves_o_invalida_para_git_se_rechaza(tmp_path, rama):
    with pytest.raises(ValueError, match=r"\[entrega\] rama"):
        config.cargar(toml(tmp_path, "[entrega]", f'rama = "{rama}"'))


def test_tipos_validos_y_plantilla_se_aceptan(tmp_path):
    cfg = config.cargar(toml(tmp_path, 'fuentes = ["bandeja", "PENDIENTES.md"]', "[limites]", "usd = 2",
                             "profundidad = 0", "usd_minimo_sesion = 0", "[entrega]", 'rama = "noche/{fecha}-x"'))
    assert cfg["limites"]["usd"] == 2 and cfg["fuentes"] == ["bandeja", "PENDIENTES.md"]
    (tmp_path / "loopeable.toml").write_text(config.PLANTILLA)
    assert config.cargar(tmp_path)["puertas"]["aprobar_plan"] is True
