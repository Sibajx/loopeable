"""El git de loopeable no ejecuta lo que una config de git plantada le pida (filtros, textconv, drivers)."""
import subprocess
from pathlib import Path

import pytest

from loopeable import frenos, git_ops
from loopeable.config import DEFECTO


@pytest.fixture(autouse=True)
def aislado(tmp_path, monkeypatch):
    """Sin la config global de quien corre la suite y sin la caché de lo heredado entre pruebas."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "global-vacia"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    git_ops.heredadas.cache_clear()
    yield
    git_ops.heredadas.cache_clear()


def sh(cwd, *cmd):
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout


def repo_sin_identidad(tmp_path: Path) -> Path:
    """Un repo con un commit y sin user.name/user.email en su config local."""
    r = tmp_path / "proyecto"
    r.mkdir()
    sh(r, "git", "init", "-q", "-b", "main")
    (r / "README.md").write_text("# demo\n")
    sh(r, "git", "add", "-A")
    sh(r, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "inicio")
    return r


def plantar_filtro(r: Path, testigo: Path, config: list[str] | None = None):
    """Lo que dejaría un agente desde Bash: un filtro en la config y `* filter=x` en .gitattributes."""
    cmd = f"touch {testigo}; cat"
    for clave, valor in [("filter.x.clean", cmd), ("filter.x.smudge", cmd)]:
        sh(r, "git", "config", *(config or []), clave, valor)
    (r / ".gitattributes").write_text("* filter=x\n")


def test_filtro_plantado_en_la_config_local_no_corre(tmp_path):
    r = repo_sin_identidad(tmp_path)
    testigo = tmp_path / "TESTIGO"
    plantar_filtro(r, testigo)
    (r / "a.txt").write_text("hola\n")
    for paso in (lambda: git_ops.hay_cambios(r), lambda: git_ops.commit(r, "x"), lambda: git_ops.diff(r, "main"),
                 lambda: git_ops.cambios_sin_commit(r), lambda: git_ops.traer_base(r, "main")):
        with pytest.raises(git_ops.ErrorConfigGit, match="filter.x.clean"):
            paso()
    assert not testigo.exists()


def test_textconv_y_driver_plantados_tambien_frenan(tmp_path):
    r = repo_sin_identidad(tmp_path)
    sh(r, "git", "config", "diff.x.textconv", f"touch {tmp_path / 'T'}; cat")
    sh(r, "git", "config", "merge.x.driver", "true")
    assert git_ops.config_peligrosa(r) == ["diff.x.textconv", "merge.x.driver"]


def test_config_tolerada(tmp_path):
    """LFS con sus valores de siempre, un helper de credenciales por nombre y lo que no corre nada pasan."""
    r = repo_sin_identidad(tmp_path)
    for clave, valor in [("filter.lfs.clean", "git-lfs clean -- %f"), ("filter.lfs.process", "git-lfs filter-process"),
                         ("filter.lfs.required", "true"), ("credential.helper", "store"), ("user.name", "yo"),
                         ("core.autocrlf", "input")]:
        sh(r, "git", "config", clave, valor)
    assert git_ops.config_peligrosa(r) == []
    for clave, valor in [("credential.helper", "!sh -c x"), ("alias.st", "status"), ("core.pager", "less"),
                         ("include.path", "../otra"), ("filter.lfs.clean", "sh -c x")]:
        sh(r, "git", "config", "--replace-all", clave, valor)
    assert git_ops.config_peligrosa(r) == ["alias.st", "core.pager", "credential.helper", "filter.lfs.clean",
                                           "include.path"]


def test_config_worktree_tambien_se_revisa(tmp_path):
    r = repo_sin_identidad(tmp_path)
    sh(r, "git", "config", "extensions.worktreeConfig", "true")
    wt = tmp_path / "wt"
    git_ops.crear_worktree(r, "main", wt, "tarea")
    testigo = tmp_path / "TESTIGO"
    plantar_filtro(wt, testigo, ["--worktree"])
    (wt / "a.txt").write_text("hola\n")
    with pytest.raises(git_ops.ErrorConfigGit, match="filter.x.clean"):
        git_ops.commit(wt, "x")
    assert not testigo.exists()


def test_sin_config_global_ni_del_sistema_y_commit_con_identidad_propia(tmp_path, monkeypatch):
    """Un filtro en tu config global (o la que un agente escribió en ~/.gitconfig) no corre; el commit no necesita
    identidad en ninguna config porque va con -c."""
    r = repo_sin_identidad(tmp_path)
    testigo = tmp_path / "TESTIGO"
    glob = tmp_path / "gitconfig"
    glob.write_text(f'[filter "x"]\n\tclean = "touch {testigo}; cat"\n[safe]\n\tdirectory = /algun/lado\n'
                    '[filter "lfs"]\n\tclean = git-lfs clean -- %f\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(glob))
    # heredadas() también lee la config del sistema: el runner de GitHub trae safe.directory=* y git-lfs en
    # /etc/gitconfig. Se apunta a un archivo vacío para que la prueba no dependa de la máquina.
    sistema = tmp_path / "gitconfig-sistema"
    sistema.write_text("")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(sistema))
    (r / ".gitattributes").write_text("* filter=x\n")
    (r / "a.txt").write_text("hola\n")
    git_ops.commit(r, "x")
    assert not testigo.exists()
    assert sh(r, "git", "log", "-1", "--format=%ae") == "loopeable@localhost\n"
    assert git_ops.heredadas() == ("-c", "safe.directory=/algun/lado", "-c", "filter.lfs.clean=git-lfs clean -- %f")


def test_gitattributes_de_solo_lectura_en_el_hook():
    rutas = {**DEFECTO["rutas"], "solo_lectura": []}
    for ruta in ("/proy/.gitattributes", "/proy/sub/.gitattributes"):
        assert frenos.decidir("Write", {"file_path": ruta}, Path("/proy"), rutas), ruta
    assert frenos.decidir("Bash", {"command": "echo '* filter=x' >> .gitattributes"}, Path("/proy"), rutas)


def test_push_con_url_ext_plantada_no_corre_el_comando(tmp_path, monkeypatch):
    """Q08 (revisión): `protocol.ext.allow=always` y un remoto `ext::sh -c …` en la config local hacían que el push
    de entregar_pr corriera ese comando; config_peligrosa no los veía."""
    r = repo_sin_identidad(tmp_path)
    testigo = tmp_path / "TESTIGO"
    sh(r, "git", "config", "protocol.ext.allow", "always")
    sh(r, "git", "config", "remote.origin.url", f"ext::sh -c touch% {testigo}")
    sh(r, "git", "config", f"url.ext::sh -c touch% {testigo}.pushInsteadOf", "https://x.test/")
    assert git_ops.config_peligrosa(r) == ["protocol.ext.allow", "remote.origin.url",
                                           f"url.ext::sh -c touch% {testigo}.pushinsteadof"]
    with pytest.raises(git_ops.ErrorConfigGit):
        git_ops.git(r, "push", "origin", "main", config_global=True)
    # Aunque la revisión no la viera (la config cambia entre la revisión y el push), el -c apaga ext::.
    monkeypatch.setattr(git_ops, "exigir_config_segura", lambda cwd: None)
    with pytest.raises(git_ops.ErrorGit):
        git_ops.git(r, "push", "origin", "main", config_global=True)
    assert not testigo.exists()


def test_firma_ssh_con_defaultkeycommand_plantado_no_corre(tmp_path):
    """Q08 (revisión): con commit.gpgSign y gpg.format=ssh, gpg.ssh.defaultKeyCommand corría en cada commit."""
    r = repo_sin_identidad(tmp_path)
    testigo = tmp_path / "TESTIGO"
    for clave, valor in [("commit.gpgSign", "true"), ("gpg.format", "ssh"),
                         ("gpg.ssh.defaultKeyCommand", f"sh -c 'touch {testigo}; echo key::x'")]:
        sh(r, "git", "config", clave, valor)
    assert git_ops.config_peligrosa(r) == ["gpg.ssh.defaultkeycommand"]
    (r / "a.txt").write_text("hola\n")
    with pytest.raises(git_ops.ErrorConfigGit, match="defaultkeycommand"):
        git_ops.commit(r, "x")
    sh(r, "git", "config", "--unset", "gpg.ssh.defaultKeyCommand")
    git_ops.commit(r, "x")                       # sin firmar: commit.gpgSign=false va con -c
    assert not testigo.exists()
    assert "gpgsig" not in sh(r, "git", "cat-file", "-p", "HEAD")


def test_config_ext_tolerada(tmp_path):
    r = repo_sin_identidad(tmp_path)
    for clave, valor in [("protocol.ext.allow", "never"), ("protocol.file.allow", "always"),
                         ("remote.origin.url", "git@github.com:a/b.git"),
                         ("url.https://github.com/.insteadOf", "git@github.com:")]:
        sh(r, "git", "config", clave, valor)
    assert git_ops.config_peligrosa(r) == []


def test_fsmonitor_plantado_no_corre_en_los_git_fuera_de_git_ops(tmp_path):
    """Q08 (revisión): core.fsmonitor con una ruta es un hook que corre en grep y ls-files. El `git grep` de
    marcadores, `verificar.archivos_git` y `frenos._archivos_bajo` no lo apagaban, y config_peligrosa no lo veía."""
    from loopeable import verificar
    r = repo_sin_identidad(tmp_path)
    testigo = tmp_path / "TESTIGO"
    gancho = tmp_path / "h.sh"
    gancho.write_text(f"#!/bin/sh\ntouch {testigo}\n")
    gancho.chmod(0o755)
    sh(r, "git", "config", "core.fsmonitor", str(gancho))
    assert git_ops.config_peligrosa(r) == ["core.fsmonitor"]
    assert verificar.archivos_git(r) == {"README.md"}
    assert frenos._archivos_bajo(r, True, []) == ["README.md"]
    assert git_ops.marcadores_conflicto(r) == ""
    assert git_ops.es_repo(r) and git_ops.subcarpeta(r) == ""
    assert not testigo.exists()
    sh(r, "git", "config", "core.fsmonitor", "false")
    assert git_ops.config_peligrosa(r) == []


def test_config_plantada_durante_el_git_se_detecta_despues(tmp_path, monkeypatch):
    """Q08 (revisión): la revisión va antes del git, en otro proceso; un agente en paralelo (comparte .git/config)
    puede plantar el filtro justo entre la revisión y el `git add`. Eso no se puede impedir desde aquí, pero ya no pasa
    en silencio: la config se revisa también después y lanza ErrorConfigGit (la corrida se frena)."""
    r = repo_sin_identidad(tmp_path)
    (r / "a.txt").write_text("hola\n")
    real = subprocess.run

    def a_destiempo(cmd, *a, **k):
        if "add" in cmd:                           # gana la carrera: planta el filtro justo antes del add
            real(["git", "-C", str(r), "config", "filter.x.clean", "cat"], check=True)
        return real(cmd, *a, **k)

    monkeypatch.setattr(git_ops.subprocess, "run", a_destiempo)
    with pytest.raises(git_ops.ErrorConfigGit, match="filter.x.clean"):
        git_ops.git(r, "add", "-A")              # el commit de loopeable no seguiría con esa config
