"""Recetas listas: archivos válidos, toml sugerido que carga y `loopeable receta` sin IA."""
import pytest

from loopeable import config, recetas
from loopeable.cli import main

ESPERADAS = {"arreglar-ci", "cobertura", "dependencias", "documentar-modulos", "traducir-readme", "security-suite"}


@pytest.mark.parametrize("nombre", sorted(ESPERADAS))
def test_cada_receta_se_lee_y_su_toml_carga_con_la_config(tmp_path, nombre):
    r = recetas.receta(nombre)
    assert r["descripcion"] and r["cuerpo"].strip()
    (tmp_path / config.ARCHIVO).write_text('objetivo = "algo"\n' + r["toml"] + "\n")
    config.cargar(tmp_path)   # el trozo sugerido pasa la validación tal cual


def test_leer_rechaza_recetas_incompletas_o_con_toml_roto():
    with pytest.raises(ValueError):
        recetas.leer("descripcion: x\n---\nsin cuerpo")
    with pytest.raises(ValueError):
        recetas.leer("descripcion: x\n---\n[hecho\n---\ncuerpo")
    r = recetas.leer("descripcion: x\nnota: y\n---\n[limites]\nparalelo = 1\n---\ncuerpo\n---\nmás cuerpo")
    assert r["nota"] == "y" and r["cuerpo"] == "cuerpo\n---\nmás cuerpo\n"


def test_receta_sin_nombre_lista_y_con_nombre_la_deja_en_la_bandeja(tmp_path, capsys):
    assert set(recetas.nombres()) == ESPERADAS
    main(["-C", str(tmp_path), "receta"])
    salida = capsys.readouterr().out
    assert all(n in salida for n in ESPERADAS)
    assert not (tmp_path / ".loopeable").exists()   # listar no crea nada

    main(["-C", str(tmp_path), "receta", "dependencias"])
    salida = capsys.readouterr().out
    ruta = tmp_path / ".loopeable" / "bandeja" / "receta-dependencias.md"
    assert ruta.read_text() == recetas.receta("dependencias")["cuerpo"]
    assert "paralelo = 1" in salida and not (tmp_path / config.ARCHIVO).exists()   # sugiere, no escribe el toml

    ruta.write_text("editada a mano")
    with pytest.raises(SystemExit, match="Ya está"):
        main(["-C", str(tmp_path), "receta", "dependencias"])
    assert ruta.read_text() == "editada a mano"     # no pisa lo que el dueño ya editó


@pytest.mark.parametrize("nombre", ["no-existe", "../perfiles/python", "__init__", "Cobertura"])
def test_receta_desconocida_o_con_ruta_no_escribe_nada(tmp_path, nombre):
    with pytest.raises(SystemExit, match="No existe la receta"):
        main(["-C", str(tmp_path), "receta", nombre])
    assert not (tmp_path / ".loopeable").exists()


def test_security_suite_pide_pegar_filas_y_repro_y_avisa_la_puerta_apagada(tmp_path, capsys):
    # Los agentes no leen fuera del proyecto (frenos.decidir): una ruta al DIAGNOSTICO.md no les sirve.
    from loopeable import frenos
    r = recetas.receta("security-suite")
    assert "ruta (o las filas)" not in r["nota"] and "ruta del DIAGNOSTICO.md o" not in r["cuerpo"]
    assert "filas" in r["nota"] and "repro" in r["nota"] and "repro" in r["cuerpo"]
    afuera = "/home/x/Reportes-securitysuite/s_RSS/2026-11-29/DIAGNOSTICO.md"
    assert frenos.decidir("Read", {"file_path": afuera}, tmp_path, {})
    # Con `seguridad = ""` la puerta queda apagada: la nota que se imprime antes de planear lo dice.
    main(["-C", str(tmp_path), "receta", "security-suite"])
    salida = capsys.readouterr().out
    assert "Antes de planear:" in salida and "APAGADA" in salida and "seguridad" in salida.split("Sugerido")[0]
