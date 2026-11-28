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
