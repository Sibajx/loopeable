"""Verificación sin IA: lo primero y lo más barato. El revisor (que cuesta) solo entra si esto pasa."""
from __future__ import annotations

import hashlib
import os
import re
import shlex
import signal
import subprocess
import threading
from pathlib import Path

from . import git_ops


def prueba_en_worktree(prueba: str, raiz: Path) -> str:
    """La prueba propia con la ruta absoluta del proyecto cambiada por ".": el planificador corre en la raíz y a
    veces escribe `cd <raíz> && …`, pero la prueba se ejecuta en el worktree de la tarea; con la ruta absoluta
    miraría la carpeta principal (sin el cambio) y la tarea se estancaría aunque esté bien hecha.
    Solo la raíz exacta: `<raíz>-2/…` es otra carpeta y no se toca."""
    for r in dict.fromkeys((str(raiz), str(Path(raiz).resolve()))):
        prueba = re.sub(re.escape(r.rstrip("/")) + r"(?![\w.-])", ".", prueba)
    return prueba


def archivos_git(raiz: Path) -> set[str] | None:
    """Rutas (relativas a raiz, con "/") que git versiona; None si raiz no es repo git o git falla.

    Se usa `git ls-files` a secas (solo versionados) y no `git ls-files -co --exclude-standard`: la corrida
    detecta en un worktree que es un checkout limpio de HEAD, donde no existen ni los ignorados (p. ej. uv.lock
    en .gitignore) ni los nuevos sin commitear. Con -co el CLI contaría esos nuevos y volvería a diferir de la
    corrida. (Lo único que aún puede diferir es lo agregado con `git add` y no commiteado, que es raro.)
    Un repo sin nada versionado (recién creado) también da None: ahí la carpeta dice más que un conjunto vacío."""
    try:
        # Sin fsmonitor ni hooks: un core.fsmonitor plantado en .git/config es un comando que ls-files correría.
        r = subprocess.run(["git", *git_ops.SIN_HOOKS, "ls-files", "-z"], cwd=raiz, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    # surrogateescape: un nombre versionado que no es UTF-8 válido no tumba la detección
    return {p for p in r.stdout.decode("utf-8", "surrogateescape").split("\0") if p} or None


def _leer(ruta: Path) -> str | None:
    """Texto del archivo, o None si no se puede leer (p. ej. versionado pero borrado de la carpeta, o bytes
    que no son UTF-8 válido)."""
    try:
        return ruta.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _scripts_npm(texto: str) -> dict[str, object]:
    """Los "scripts" de un package.json; vacío si el JSON es inválido o no tiene la forma esperada."""
    import json
    try:
        datos = json.loads(texto or "{}")
    except json.JSONDecodeError:
        return {}
    if not isinstance(datos, dict):
        return {}
    scripts = datos.get("scripts", {})
    return scripts if isinstance(scripts, dict) else {}


def detectar_pruebas(raiz: Path) -> list[str]:
    """Adivina el comando de pruebas del proyecto. La skill se lo muestra al usuario para que lo confirme.

    En un repo git decide con los archivos versionados (lo mismo que verá el worktree de la corrida), así el
    CLI y la corrida coinciden; fuera de git, con lo que haya en la carpeta."""
    versionados = archivos_git(raiz)
    if versionados is None:
        def hay(rel: str) -> bool:
            return (raiz / rel).exists()

        def hay_carpeta(rel: str) -> bool:
            return (raiz / rel).is_dir()

        def probar_sh() -> list[str]:
            if not (raiz / "tests").is_dir():
                return []
            return [p.relative_to(raiz).as_posix() for p in sorted((raiz / "tests").glob("probar-*.sh"))]
    else:
        def hay(rel: str) -> bool:
            return rel in versionados

        def hay_carpeta(rel: str) -> bool:
            return any(p.startswith(rel + "/") for p in versionados)

        def probar_sh() -> list[str]:
            return sorted(p for p in versionados if re.fullmatch(r"tests/probar-[^/]*\.sh", p))

    c = []
    if hay("pyproject.toml") or hay("pytest.ini"):
        if hay_carpeta("tests") or hay_carpeta("test"):
            c.append("uv run pytest -q" if hay("uv.lock") else "python3 -m pytest -q")
    if hay("package.json") and (texto := _leer(raiz / "package.json")) is not None:
        scripts = _scripts_npm(texto)
        gestor = "pnpm" if hay("pnpm-lock.yaml") else "npm"
        for s in ("lint", "typecheck", "test", "build"):
            if s in scripts:
                c.append(f"{gestor} run {s}")
    if hay("platformio.ini"):
        c.append("pio run")
    if hay("Cargo.toml"):
        c.append("cargo test -q")
    if hay("go.mod"):
        c.append("go test ./...")
    if hay("Makefile") and re.search(r"^test:", _leer(raiz / "Makefile") or "", re.M):
        c.append("make test")
    # Citada: un nombre con espacio no se parte y uno con `$(…)` no se ejecuta al correrlo con bash -c
    c += [f"bash {shlex.quote(p)}" for p in probar_sh()]
    # Sintaxis de lo que haya, aunque no existan pruebas (barato y atrapa lo peor)
    # Acumula el fallo en vez de salir (pegado en una terminal no la cierra) y lee con -z para no partir
    # nombres con espacio (o comillas)
    c.append("e=0; while IFS= read -r -d '' f; do bash -n \"$f\" || e=1; "
             "done < <(git ls-files -z -co --exclude-standard '*.sh'); [ \"$e\" = 0 ]")
    # compile() y no py_compile: py_compile escribe .pyc aunque esté PYTHONDONTWRITEBYTECODE
    c.append("git ls-files -z -co --exclude-standard '*.py' | xargs -0 -r python3 -c "
             "'import sys\nfor f in sys.argv[1:]: compile(open(f, \"rb\").read(), f, \"exec\")'")
    return c


# Que verificar no ensucie el worktree: sin __pycache__/*.pyc ni .pytest_cache (si no, `git add -A` los commitea).
CREDENCIAL = re.compile(r"TOKEN|KEY|SECRET|PASSWORD|CREDENTIAL|SSH_AUTH_SOCK", re.I)
# CI=1 y sin stdin: los runners con modo watch (vitest, jest, react-scripts) corren una vez y terminan.
ENTORNO_LIMPIO = {"PYTHONDONTWRITEBYTECODE": "1", "PYTEST_ADDOPTS": "-p no:cacheprovider", "CI": "1"}


def _correr(cmd: str, wt: Path, env: dict, timeout: int) -> tuple[int | None, str]:
    """Corre cmd en su propio grupo de procesos y al terminar mata lo que quede (nietos, servidores, watchers).
    Devuelve (código, salida); código None si se pasó del tiempo.

    Se espera a bash, no al EOF del pipe: un nieto que salió del grupo (setsid, doble fork de un daemon) y se
    quedó con la salida no convierte un éxito en timeout ni deja colgado a loopeable. Un hilo lee el pipe y se
    le dan unos segundos tras matar el grupo; si ese nieto sigue con la salida, el hilo se abandona."""
    p = subprocess.Popen(["bash", "-c", cmd], cwd=wt, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, start_new_session=True)
    trozos: list[bytes] = []

    def leer() -> None:
        while trozo := os.read(p.stdout.fileno(), 65536):
            trozos.append(trozo)

    lector = threading.Thread(target=leer, daemon=True)
    lector.start()
    try:
        codigo = p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        codigo = None
    try:
        # El grupo lleva el pid de bash; Linux no reusa un pid mientras exista un grupo con ese id
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    p.wait()
    lector.join(5)
    return codigo, b"".join(list(trozos)).decode("utf-8", "replace")


def verificar(wt: Path, comandos: list[str], timeout: int) -> tuple[bool, str]:
    errores = []
    # Las pruebas ejecutan código que escribió el agente, fuera del hook de frenos: sin credenciales a la vista.
    env = {k: v for k, v in os.environ.items() if not CREDENCIAL.search(k)} | ENTORNO_LIMPIO
    if os.environ.get("PYTEST_ADDOPTS"):
        env["PYTEST_ADDOPTS"] = os.environ["PYTEST_ADDOPTS"] + " " + ENTORNO_LIMPIO["PYTEST_ADDOPTS"]
    for cmd in comandos:
        codigo, salida = _correr(cmd, wt, env, timeout)
        if codigo is None:
            errores.append(f"$ {cmd}  → se pasó de {timeout} s")
        elif codigo != 0:
            errores.append(f"$ {cmd}  → salió {codigo}\n{salida[-2500:]}")
    return not errores, "\n\n".join(errores)


def huella(log: str) -> str:
    """Firma de un error ignorando números, rutas temporales y horas: el mismo error dos veces = atorado."""
    limpio = re.sub(r"0x[0-9a-f]+|\d+(\.\d+)?|/tmp/\S+|\.loopeable/worktrees/\S+", "#", log.lower())
    return hashlib.sha1(limpio.encode()).hexdigest()[:12]
