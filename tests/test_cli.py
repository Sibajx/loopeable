"""Pruebas del CLI que no necesitan IA."""
import pytest

from loopeable.cli import main
from loopeable.verificar import detectar_pruebas


def _proyecto(tmp_path, extra=""):
    (tmp_path / "Cargo.toml").write_text("[package]\nname = \"x\"\n")  # para que haya algo que detectar
    (tmp_path / "loopeable.toml").write_text('objetivo = "algo"\n' + extra)
    return tmp_path


def test_pruebas_muestra_las_de_hecho_si_estan_configuradas(tmp_path, capsys):
    r = _proyecto(tmp_path, '[hecho]\npruebas = ["make check"]\n')
    main(["-C", str(r), "pruebas"])
    salida = capsys.readouterr()
    assert salida.out == "make check\n"          # lo mismo que usará una corrida, y nada más en stdout
    assert "cargo test" not in salida.out
    assert "[hecho] pruebas" in salida.err      # el origen va a stderr


def test_pruebas_sin_hecho_pruebas_muestra_lo_detectado(tmp_path, capsys):
    r = _proyecto(tmp_path)
    main(["-C", str(r), "pruebas"])
    assert capsys.readouterr().out == "\n".join(detectar_pruebas(r)) + "\n"


def test_pruebas_sin_loopeable_toml_muestra_lo_detectado(tmp_path, capsys):
    (tmp_path / "Cargo.toml").write_text("")
    main(["-C", str(tmp_path), "pruebas"])
    assert capsys.readouterr().out == "\n".join(detectar_pruebas(tmp_path)) + "\n"


def test_pruebas_avisa_por_stderr_si_no_hay_repo_git(tmp_path, capsys):
    r = _proyecto(tmp_path, '[hecho]\npruebas = ["make check"]\n')
    main(["-C", str(r), "pruebas"])
    salida = capsys.readouterr()
    assert salida.out == "make check\n"          # stdout sigue siendo solo los comandos
    assert "git" in salida.err and "git init" in salida.err


def test_pruebas_no_avisa_dentro_de_un_repo_git(tmp_path, capsys):
    import subprocess
    r = _proyecto(tmp_path, '[hecho]\npruebas = ["make check"]\n')
    subprocess.run(["git", "init", "-q", str(r)], check=True)
    main(["-C", str(r), "pruebas"])
    salida = capsys.readouterr()
    assert salida.out == "make check\n"
    assert "git init" not in salida.err


@pytest.mark.parametrize("toml", [
    '[hecho]\npruebas = ["make check"]\n',                       # sin objetivo
    'objetivo = "x"\n[hecho]\npruebas = "uv run pytest -q"\n',   # cadena en vez de lista
    'objetivo = "x"\n[hecho]\npruebas = [1]\n',
    'objetivo = "x"\n[hecho]\npruebas = [""]\n',                 # apagaría las pruebas sin avisar
    'objetivo = "x"\nhecho = "pytest"\n',
    'objetivo = 5\n',
    'objetivo = "x"\n[hecho\n',                                   # sintaxis
])
def test_pruebas_con_toml_invalido_sale_con_mensaje_claro(tmp_path, toml):
    (tmp_path / "loopeable.toml").write_text(toml)
    with pytest.raises(SystemExit) as e:
        main(["-C", str(tmp_path), "pruebas"])
    assert "loopeable.toml" in str(e.value.code)


def test_pruebas_con_carpeta_inexistente(tmp_path):
    with pytest.raises(SystemExit) as e:
        main(["-C", str(tmp_path / "no-existe"), "pruebas"])
    assert "no existe" in str(e.value.code)


def test_sigterm_corta_como_ctrl_c():
    """systemd y `docker stop` mandan SIGTERM: la corrida se cancela por el mismo camino que Ctrl-C."""
    import asyncio
    import os
    import signal

    from loopeable.cli import _sigterm_como_ctrl_c

    antes = signal.getsignal(signal.SIGTERM)
    vio = []

    async def corrida():
        asyncio.get_running_loop().call_later(0.05, os.kill, os.getpid(), signal.SIGTERM)
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:          # el `except CancelledError` de loop_tarea guarda el WIP
            vio.append("cancelada")
            raise

    try:
        _sigterm_como_ctrl_c()
        with pytest.raises(KeyboardInterrupt):
            asyncio.run(corrida())
        assert vio == ["cancelada"]
    finally:
        signal.signal(signal.SIGTERM, antes)


def test_ids_explicitos_se_validan_por_existencia_y_estado(tmp_path, capsys):
    from loopeable.estado import Estado
    est = Estado(tmp_path / ".loopeable")
    t1 = est.nueva("hecha", "x", estado="HECHA")
    t2 = est.nueva("en curso", "x", estado="EN_CURSO")
    t3 = est.nueva("falló", "x", estado="FALLÓ")
    t4 = est.nueva("propuesta", "x", estado="PROPUESTA")
    c = ["-C", str(tmp_path)]
    errores = []
    for argv in (["reintentar", f"{t1},{t3},T3"], ["aprobar", f"{t1},{t2},{t4}"]):
        with pytest.raises(SystemExit) as e:
            main(c + argv)
        errores.append(str(e.value.code))            # sys.exit(texto): sale con código 1, no como éxito
    salida = capsys.readouterr()
    assert "De vuelta a la cola: T03." in salida.out and "Aprobadas: T04." in salida.out
    assert "T3 no existe" in errores[0] and "T01 está HECHA" in errores[0]
    assert "T02 está EN_CURSO" in errores[1]
    assert est.tarea(t1)["estado"] == "HECHA" and est.tarea(t2)["estado"] == "EN_CURSO"
    assert est.tarea(t3)["estado"] == "PENDIENTE" and est.tarea(t4)["estado"] == "PENDIENTE"
    assert not est.eventos("T3", 5)                  # sin eventos huérfanos
    with pytest.raises(SystemExit, match="no espera una decisión"):
        main(c + ["responder", t1, "ok"])
    assert est.tarea(t1)["estado"] == "HECHA"
    for argv in (["ver", "T9"], ["responder", "T9", "ok"]):
        with pytest.raises(SystemExit, match="No existe la tarea T9"):
            main(c + argv)


@pytest.mark.parametrize("args", [["estado"], ["ver", "T01"], ["aprobar"], ["reintentar"], ["parar"],
                                  ["tablero", "--sin-abrir"], ["planear"]])
def test_c_a_carpeta_inexistente_avisa_y_no_crea_nada(tmp_path, args):
    falta = tmp_path / "loopable"
    with pytest.raises(SystemExit) as e:
        main(["-C", str(falta), *args])
    assert "no existe" in str(e.value.code)
    assert not falta.exists()


def test_consultas_sin_estado_no_crean_loopeable(tmp_path, capsys):
    from loopeable.tablero import datos
    main(["-C", str(tmp_path), "estado"])
    assert "Sin tareas" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="No hay tareas"):
        main(["-C", str(tmp_path), "ver", "T01"])
    assert datos(tmp_path)["tareas"] == []
    assert not (tmp_path / ".loopeable").exists()


def test_windows_nativo_corta_con_aviso_de_wsl(tmp_path, monkeypatch):
    from loopeable import cli
    assert cli.aviso_plataforma("posix") is None
    assert "WSL2" in cli.aviso_plataforma("nt")
    monkeypatch.setattr(cli, "aviso_plataforma", lambda: cli.AVISO_WINDOWS)  # simula os.name == "nt"
    with pytest.raises(SystemExit) as e:
        main(["-C", str(tmp_path), "iniciar"])
    assert "WSL2" in str(e.value.code)
    assert not (tmp_path / "loopeable.toml").exists()   # corta antes de tocar nada
