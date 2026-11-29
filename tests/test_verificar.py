"""Pruebas de detectar_pruebas sobre carpetas y repos git temporales (git init, commit, worktree add), sin IA."""
import re
import subprocess

import pytest

from loopeable import verificar
from loopeable.verificar import archivos_git, detectar_pruebas


def sin_git_alrededor(monkeypatch, tmp_path):
    """Que git no encuentre un repo por encima de tmp_path ni use GIT_DIR/GIT_WORK_TREE del entorno."""
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    monkeypatch.delenv("GIT_DIR", raising=False)
    monkeypatch.delenv("GIT_WORK_TREE", raising=False)


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                   cwd=cwd, check=True, capture_output=True)


def test_repo_con_uv_lock_ignorado_detecta_igual_que_el_worktree(tmp_path):
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "pyproject.toml").write_text("[project]\nname = \"x\"\n")
    (repo / "tests" / "test_a.py").write_text("def test_a():\n    pass\n")
    (repo / "tests" / "probar-uno.sh").write_text("true\n")
    (repo / ".gitignore").write_text("uv.lock\n")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "inicio")
    (repo / "uv.lock").write_text("")                         # existe en la carpeta, pero ignorado
    (repo / "tests" / "probar-nuevo.sh").write_text("true\n")  # nuevo sin commitear: no estará en el worktree
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "--detach", str(wt), "HEAD")
    en_repo, en_wt = detectar_pruebas(repo), detectar_pruebas(wt)
    assert en_repo == en_wt
    assert "uv run pytest -q" not in en_repo
    assert "python3 -m pytest -q" in en_repo
    assert "bash tests/probar-uno.sh" in en_repo
    assert "bash tests/probar-nuevo.sh" not in en_repo


def _repo_con(tmp_path, archivos):
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    for rel, texto in archivos.items():
        (repo / rel).write_text(texto)
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "inicio")
    return repo


@pytest.mark.parametrize("rel,bueno,malo", [
    ("tests/probar-a b.sh", "true\n", "if then\n"),
    ("tests/util a b.sh", "true\n", "if then\n"),               # sin probar-: solo lo atrapa el bash -n
    ("tests/mod a b.py", "x = 1\n", "def (:\n"),
])
def test_sintaxis_con_espacio_en_el_nombre_no_parte_la_ruta(tmp_path, monkeypatch, rel, bueno, malo):
    sin_git_alrededor(monkeypatch, tmp_path)
    repo = _repo_con(tmp_path, {rel: bueno})
    ok, log = verificar.verificar(repo, detectar_pruebas(repo), timeout=60)
    assert ok, log
    (repo / rel).write_text(malo)
    git(repo, "commit", "-qam", "roto")
    ok, log = verificar.verificar(repo, detectar_pruebas(repo), timeout=60)
    assert not ok
    assert rel.split("/")[1] in log                            # el error menciona el archivo entero


def test_carpeta_sin_git_detecta_como_antes(tmp_path, monkeypatch):
    sin_git_alrededor(monkeypatch, tmp_path)
    (tmp_path / "tests").mkdir()
    (tmp_path / "pyproject.toml").write_text("")
    (tmp_path / "uv.lock").write_text("")
    (tmp_path / "Cargo.toml").write_text("")
    (tmp_path / "tests" / "probar-b.sh").write_text("true\n")
    (tmp_path / "tests" / "probar-a.sh").write_text("true\n")
    assert archivos_git(tmp_path) is None
    c = detectar_pruebas(tmp_path)
    assert c[:4] == ["uv run pytest -q", "cargo test -q", "bash tests/probar-a.sh", "bash tests/probar-b.sh"]


def test_probar_sh_con_espacio_o_sustitucion_se_cita(tmp_path, monkeypatch):
    sin_git_alrededor(monkeypatch, tmp_path)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "probar-a b.sh").write_text("exit 0\n")
    (tmp_path / "tests" / "probar-$(touch x).sh").write_text("exit 0\n")
    (tmp_path / "tests" / "probar-foo.sh").write_text("exit 0\n")
    c = detectar_pruebas(tmp_path)
    assert "bash 'tests/probar-a b.sh'" in c
    assert "bash tests/probar-foo.sh" in c
    ok, log = verificar.verificar(tmp_path, c, timeout=30)
    assert ok, log
    assert not (tmp_path / "x").exists()
    assert not (tmp_path / "tests" / "x").exists()


def chequeo_sh(c):
    return next(x for x in c if "bash -n" in x)


@pytest.mark.parametrize("invalido", [False, True])
@pytest.mark.parametrize("con_sh", [False, True])
def test_chequeo_sintaxis_sh_sin_exit_falla_solo_con_sh_invalido(tmp_path, invalido, con_sh):
    if invalido and not con_sh:
        pytest.skip("sin .sh no hay inválido")
    repo = tmp_path / "repo"
    (repo / "con espacio").mkdir(parents=True)
    (repo / "a.txt").write_text("x\n")
    if con_sh:
        (repo / "bien.sh").write_text("echo hola\n")
        (repo / "con espacio" / "mal y bien.sh").write_text("if then\n" if invalido else "true\n")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "inicio")
    c = detectar_pruebas(repo)
    assert not any(re.search(r"\bexit\b", x) for x in c)
    ok, log = verificar.verificar(repo, [chequeo_sh(c)], timeout=30)
    assert ok is not invalido, log


def test_repo_sin_ignorados_detecta_lo_mismo_que_la_carpeta(tmp_path):
    (tmp_path / "test").mkdir()
    (tmp_path / "pytest.ini").write_text("")
    (tmp_path / "test" / "test_a.py").write_text("")
    (tmp_path / "uv.lock").write_text("")
    (tmp_path / "go.mod").write_text("")
    (tmp_path / "Makefile").write_text("test:\n\ttrue\n")
    antes = detectar_pruebas(tmp_path)
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "inicio")
    assert archivos_git(tmp_path) is not None
    assert detectar_pruebas(tmp_path) == antes
    assert antes[:3] == ["uv run pytest -q", "go test ./...", "make test"]


def test_versionados_borrados_de_la_carpeta_no_lanzan(tmp_path):
    (tmp_path / "package.json").write_text('{"scripts": {"test": "x"}}')
    (tmp_path / "Makefile").write_text("test:\n\ttrue\n")
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "inicio")
    (tmp_path / "package.json").unlink()
    (tmp_path / "Makefile").unlink()
    c = detectar_pruebas(tmp_path)
    assert "npm run test" not in c and "make test" not in c


def test_git_que_falla_usa_la_carpeta(tmp_path, monkeypatch):
    (tmp_path / "tests").mkdir()
    (tmp_path / "pyproject.toml").write_text("")
    (tmp_path / "uv.lock").write_text("")

    def lanza(*a, **k):
        raise OSError("sin git")
    monkeypatch.setattr(verificar.subprocess, "run", lanza)
    assert archivos_git(tmp_path) is None
    assert detectar_pruebas(tmp_path)[0] == "uv run pytest -q"

    monkeypatch.setattr(verificar.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 128, b"", b"fatal"))
    assert archivos_git(tmp_path) is None
    assert detectar_pruebas(tmp_path)[0] == "uv run pytest -q"


def test_nombre_versionado_no_utf8_no_tumba_la_deteccion(tmp_path, monkeypatch):
    salida = b"pyproject.toml\0tests/t\xff.py\0uv.lock\0"
    monkeypatch.setattr(verificar.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, salida, b""))
    assert "tests/t\udcff.py" in archivos_git(tmp_path)
    assert detectar_pruebas(tmp_path)[0] == "uv run pytest -q"


def test_repo_sin_nada_versionado_usa_la_carpeta(tmp_path, monkeypatch):
    sin_git_alrededor(monkeypatch, tmp_path)
    (tmp_path / "tests").mkdir()
    (tmp_path / "pyproject.toml").write_text("")
    git(tmp_path, "init", "-q")
    assert archivos_git(tmp_path) is None
    assert detectar_pruebas(tmp_path)[0] == "python3 -m pytest -q"


@pytest.mark.parametrize("nombre, contenido", [
    ("package.json", b"[]"),
    ("package.json", b'{"scripts": null}'),
    ("package.json", b'{"scripts": []}'),
    ("package.json", b"{no json"),
    ("package.json", b"\xff\xfe"),
    ("Makefile", b"\xff\xfe\ntest:\n\ttrue\n"),
], ids=["package-lista", "package-scripts-null", "package-scripts-lista", "package-invalid-json",
        "package-no-utf8", "makefile-no-utf8"])
def test_archivo_malformado_se_ignora_y_sigue_la_deteccion(tmp_path, monkeypatch, nombre, contenido):
    sin_git_alrededor(monkeypatch, tmp_path)
    (tmp_path / nombre).write_bytes(contenido)
    (tmp_path / "Cargo.toml").write_text("")
    c = detectar_pruebas(tmp_path)
    assert "cargo test -q" in c
    assert not any(x.startswith(("npm run", "pnpm run")) or x == "make test" for x in c)


def test_package_json_valido_sigue_dando_lint_y_test(tmp_path, monkeypatch):
    sin_git_alrededor(monkeypatch, tmp_path)
    (tmp_path / "package.json").write_text('{"scripts": {"test": "x", "lint": "y"}}')
    c = detectar_pruebas(tmp_path)
    assert c[:2] == ["npm run lint", "npm run test"]


def test_pruebas_sin_stdin_con_ci_y_sin_nietos_al_pasarse_del_tiempo(tmp_path):
    """Un runner con modo watch ve CI=1 y stdin cerrado; al vencer el plazo muere todo el grupo, no solo bash."""
    import os
    import time
    ok, log = verificar.verificar(tmp_path, ['[ "$CI" = 1 ] && [ "$(readlink /proc/$$/fd/0)" = /dev/null ]'], 30)
    assert ok, log
    # Nieto que sigue con la salida abierta (como un servidor de fixture) y otro que la suelta (en segundo plano)
    cmd = "sleep 60 >/dev/null 2>&1 & echo $! > suelto; sleep 60 & echo $! > nieto; wait"
    t = time.monotonic()
    ok, log = verificar.verificar(tmp_path, [cmd], 1)
    assert not ok and "se pasó de 1 s" in log and time.monotonic() - t < 10
    for nombre in ("suelto", "nieto"):
        _esperar_muerto(int((tmp_path / nombre).read_text()), nombre)
    # Un comando que termina bien tampoco deja procesos en segundo plano
    ok, log = verificar.verificar(tmp_path, ["sleep 60 >/dev/null 2>&1 & echo $! > suelto"], 30)
    assert ok, log
    _esperar_muerto(int((tmp_path / "suelto").read_text()), "suelto")


def _esperar_muerto(pid: int, nombre: str) -> None:
    """Hasta 5 s a que el proceso muera (zombi esperando a init o ya recogido)."""
    import time
    for _ in range(50):
        try:
            with open(f"/proc/{pid}/stat") as f:
                if f.read().split(")")[-1].split()[0] == "Z":
                    return
        except FileNotFoundError:
            return
        time.sleep(0.1)
    raise AssertionError(f"{nombre} ({pid}) siguió vivo")


def test_nieto_fuera_del_grupo_con_la_salida_no_cuelga_verificar(tmp_path):
    """Un nieto con setsid (daemon, fixture con start_new_session) se queda con stdout: verificar vuelve igual,
    al vencer el plazo y también cuando las pruebas pasan (no lo convierte en timeout)."""
    import os
    import signal
    import time
    cmd = "setsid sleep 30 & echo $! > escapado; echo hola"
    try:
        t = time.monotonic()
        ok, log = verificar.verificar(tmp_path, [cmd + "; sleep 30"], 1)
        assert not ok and "se pasó de 1 s" in log and time.monotonic() - t < 9
        os.kill(int((tmp_path / "escapado").read_text()), signal.SIGKILL)
        t = time.monotonic()
        codigo, salida = verificar._correr(cmd, tmp_path, dict(os.environ), 20)
        assert codigo == 0 and "hola" in salida and time.monotonic() - t < 9
    finally:
        try:
            os.kill(int((tmp_path / "escapado").read_text()), signal.SIGKILL)
        except (OSError, ValueError):
            pass
