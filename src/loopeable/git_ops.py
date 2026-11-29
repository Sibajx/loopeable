"""Git: rama de integración, un worktree por loop de tarea, commits y merges."""
from __future__ import annotations

import fnmatch
import functools
import os
import re
import subprocess
import time
from pathlib import Path


class ErrorGit(RuntimeError):
    pass


class ErrorConfigGit(ErrorGit):
    """La config local del repo trae claves que harían correr comandos a git (un filtro, un textconv, un driver de
    merge…): el orquestador lo convierte en Freno de la corrida entera."""


# Sin hooks ni fsmonitor del repo: un agente pudo dejar uno en .git/hooks y correría fuera de los frenos al hacer
# commit, merge o checkout. Tampoco el transporte ext:: (`ext::sh -c …` en la URL de un remoto corre ese comando en el
# push, si la config local lo habilita con protocol.ext.allow) ni la firma de commits (con gpg.format=ssh, el
# gpg.ssh.defaultKeyCommand de la config local correría en cada commit y merge). Un -c gana a cualquier config.
SIN_HOOKS = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "protocol.ext.allow=never",
             "-c", "commit.gpgSign=false"]

# Claves de config que hacen que git ejecute un comando (o cargue otra config que lo haga). En .git/config las puede
# plantar un agente desde Bash; un `filter.x.clean` más `* filter=x` en .gitattributes corre en el `git add -A` de
# loopeable, fuera de los frenos. Git guarda en minúsculas la sección y la clave (no la subsección).
PELIGROSAS = re.compile(
    r"^(filter\..+\.(clean|smudge|process)|diff\..+\.(textconv|command)|diff\.external|merge\..+\.driver"
    r"|core\.(sshcommand|editor|pager|askpass|gitproxy|alternaterefscommand)|sequence\.editor|pager\..+"
    r"|gpg\.(.+\.)?program|gpg\.ssh\.defaultkeycommand|include\.path|includeif\..+|alias\..+"
    r"|remote\..+\.(uploadpack|receivepack))$")
# Las que solo son peligrosas con cierto valor: habilitar el transporte ext:: (cualquier valor salvo never) o una URL
# de remoto (o un insteadOf, cuya subsección es la URL nueva) que lo usa.
# core.fsmonitor con una ruta (no un booleano) es un hook que git corre en status, add, diff, grep y ls-files.
BOOLEANOS = {"", "true", "yes", "on", "1", "false", "no", "off", "0"}
PROTOCOLO_EXT = re.compile(r"^protocol\.(ext\.)?allow$")
URL_EXT = re.compile(r"^remote\..+\.(url|pushurl)$")
INSTEADOF_EXT = re.compile(r"^url\.ext::.*\.(insteadof|pushinsteadof)$", re.I)
CREDENCIAL = re.compile(r"^credential\.(.+\.)?helper$")
# Git LFS con sus valores de siempre (`git lfs install`): llama al binario git-lfs y nada más.
LFS = {"filter.lfs.clean": "git-lfs clean -- %f", "filter.lfs.smudge": "git-lfs smudge -- %f",
       "filter.lfs.process": "git-lfs filter-process", "filter.lfs.required": "true"}
# Lo único que se hereda de tu config global y del sistema (las demás no se leen, ver entorno()): safe.directory
# (Docker lo pone en la del sistema), tu gitignore global y LFS con sus valores de siempre.
HEREDABLES = re.compile(r"^(safe\.directory|core\.excludesfile|filter\.lfs\..+)$")
# Subcomandos que no corren filtros, textconv, drivers ni editores: no pagan la revisión de la config local.
SIN_REVISAR = {"rev-parse", "config", "branch", "tag", "ls-files", "ls-tree", "rev-list", "merge-base", "log"}


def entorno(env: dict | None = None, config_global: bool = False) -> dict:
    """El entorno de cada git de loopeable: sin tu config global ni la del sistema (GIT_CONFIG_GLOBAL=/dev/null,
    GIT_CONFIG_NOSYSTEM=1). La identidad de los commits llega con -c. `config_global`: el push la necesita (tus
    credenciales, SSH, insteadOf)."""
    e = dict(os.environ if env is None else env)
    if not config_global:
        e["GIT_CONFIG_NOSYSTEM"], e["GIT_CONFIG_GLOBAL"] = "1", "/dev/null"
    return e


@functools.cache
def heredadas() -> tuple[str, ...]:
    """`-c clave=valor` de HEREDABLES tal como están en tu config global y del sistema."""
    out: list[str] = []
    for alcance in ("--system", "--global"):
        try:
            r = subprocess.run(["git", "config", alcance, "--includes", "-z", "--get-regexp", HEREDABLES.pattern],
                               capture_output=True, text=True, cwd="/", timeout=30)
        except (OSError, subprocess.SubprocessError):
            continue
        for item in r.stdout.split("\0") if r.returncode == 0 else []:
            clave, _, valor = item.partition("\n")
            if clave and (not clave.startswith("filter.") or LFS.get(clave) == valor):
                out += ["-c", f"{clave}={valor}"]
    return tuple(out)


def _leer_config(cwd: Path, alcance: str) -> list[tuple[str, str]]:
    r = subprocess.run(["git", "-C", str(cwd), "config", alcance, "--no-includes", "-z", "--get-regexp", "."],
                       capture_output=True, text=True, env=entorno())
    return [(c, v) for c, _, v in (i.partition("\n") for i in r.stdout.split("\0")) if c]


def _peligrosa(clave: str, valor: str) -> bool:
    v = valor.strip()
    return bool(PELIGROSAS.match(clave) or (CREDENCIAL.match(clave) and v[:1] in ("!", "/"))
                or (clave == "core.fsmonitor" and v.lower() not in BOOLEANOS)
                or (PROTOCOLO_EXT.match(clave) and v.lower() != "never")
                or (URL_EXT.match(clave) and v.lower().startswith("ext::")) or INSTEADOF_EXT.match(clave))


def config_peligrosa(cwd: Path) -> list[str]:
    """Claves de la config local de cwd (y de su config.worktree, si el repo la usa) que harían correr un comando."""
    claves = _leer_config(cwd, "--local")
    if any(c == "extensions.worktreeconfig" and v.lower() in ("true", "yes", "on", "1") for c, v in claves):
        claves += _leer_config(cwd, "--worktree")
    malas = []
    for clave, valor in claves:
        if LFS.get(clave) == valor:
            continue
        if _peligrosa(clave, valor):
            malas.append(clave)
    return sorted(set(malas))


def exigir_config_segura(cwd: Path):
    if malas := config_peligrosa(cwd):
        raise ErrorConfigGit(
            f"la config local de git en {cwd} trae claves que harían correr comandos al hacer add, commit o merge "
            f"({', '.join(malas)[:500]}): loopeable no corre git ahí. Pudo plantarlas un agente: revísalas en "
            f".git/config y bórralas con `git config --local --unset <clave>` antes de reanudar")


def _correr_revisado(cwd: Path, cmd: list[str], env: dict) -> subprocess.CompletedProcess:
    """Corre un git que puede ejecutar algo: revisa la config local antes y otra vez después. La de después no
    impide que corra (la config pudo cambiar entre la revisión y el git: otro agente en paralelo comparte
    .git/config), pero sí que pase en silencio: lanza ErrorConfigGit y la corrida se frena."""
    exigir_config_segura(cwd)
    try:
        return subprocess.run(cmd, capture_output=True, text=True, env=env)
    finally:
        exigir_config_segura(cwd)


def _subcomando(args: tuple) -> str:
    i = 0
    while i < len(args) and args[i] == "-c":
        i += 2
    return args[i] if i < len(args) else ""


def git(cwd: Path, *args, check: bool = True, env: dict | None = None, config_global: bool = False) -> str:
    cmd = ["git", "-C", str(cwd), *SIN_HOOKS, *heredadas(), *args]
    if _subcomando(args) in SIN_REVISAR:
        r = subprocess.run(cmd, capture_output=True, text=True, env=entorno(env, config_global))
    else:
        r = _correr_revisado(cwd, cmd, entorno(env, config_global))
    if check and r.returncode != 0:
        raise ErrorGit(f"git {' '.join(args)}: {(r.stderr or r.stdout).strip()[:800]}")
    return r.stdout.strip()


def es_repo(raiz: Path) -> bool:
    return subprocess.run(["git", "-C", str(raiz), *SIN_HOOKS, *heredadas(), "rev-parse", "--git-dir"], capture_output=True,
                          env=entorno()).returncode == 0


def subcarpeta(raiz: Path) -> str:
    """Ruta de raiz dentro de su repo ("" si es la raíz). Un worktree es del repo entero, así que el agente y las
    pruebas correrían en su raíz y no en la subcarpeta: loopeable no lo soporta."""
    r = subprocess.run(["git", "-C", str(raiz), *SIN_HOOKS, *heredadas(), "rev-parse", "--show-prefix"], capture_output=True,
                       text=True, env=entorno())
    return r.stdout.strip().rstrip("/") if r.returncode == 0 else ""


# Lo que nunca debe entrar a un commit de loopeable aunque el proyecto no tenga .gitignore: el estado de
# loopeable, la basura que dejan las pruebas y los builds, y secretos (los commits salen con `git add -A`).
# Llaves SSH por nombre y no `id_*`: eso dejaría fuera, sin aviso, archivos como id_utils.py.
TMP = ".loopeable-tmp"
EXCLUIR = [".loopeable/", f"{TMP}/", TMP, "__pycache__/", "*.pyc", ".pytest_cache/", ".mypy_cache/", ".ruff_cache/",
           "node_modules/", ".venv/", "dist/", "build/", "*.egg-info/", ".pio/",
           ".env*", "*.pem", "*.key", "*.p12", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*"]


def excluir_carpeta_estado(raiz: Path):
    """Agrega EXCLUIR al info/exclude del repo (lo comparten los worktrees), sin duplicar líneas."""
    excl = Path(git(raiz, "rev-parse", "--git-path", "info/exclude"))
    excl = excl if excl.is_absolute() else raiz / excl
    excl.parent.mkdir(parents=True, exist_ok=True)
    texto = excl.read_text() if excl.exists() else ""
    faltan = [p for p in EXCLUIR if p not in texto.splitlines()]
    if faltan:
        excl.write_text(texto + ("\n" if texto and not texto.endswith("\n") else "") + "\n".join(faltan) + "\n")


def cambios_sin_commit(raiz: Path) -> list[str]:
    """Líneas de `git status --porcelain`, sin contar .loopeable/ (es de loopeable, no del proyecto)."""
    r = _correr_revisado(raiz, ["git", "-C", str(raiz), *SIN_HOOKS, *heredadas(), "status", "--porcelain",
                                "--untracked-files=normal", "--", ".", ":(exclude).loopeable"], entorno())
    if r.returncode != 0:
        raise ErrorGit(f"git status: {(r.stderr or r.stdout).strip()[:800]}")
    return r.stdout.rstrip().splitlines()      # sin strip(): el espacio inicial dice "no está en el índice"


def sucio(raiz: Path) -> bool:
    return bool(cambios_sin_commit(raiz))


def ruta_porcelain(linea: str) -> str:
    """La ruta de una línea de `status --porcelain` (en un renombre, la nueva)."""
    return linea[3:].split(" -> ")[-1].strip('"')


def en_indice(lineas: list[str]) -> list[str]:
    """Las que están en el índice (`git add`) o a medio merge: el siguiente commit o merge en la raíz las tomaría."""
    return [l for l in lineas if l[0] not in " ?" or "U" in l[:2]]


def estado_versionado(raiz: Path, rama: str) -> list[str]:
    """Dónde está versionado .loopeable/: el índice actual y la rama de integración si ya existe. Si lo está, un
    checkout pisa o borra el estado.db ignorado (tareas, gasto, rama) con la copia del commit, o lo quita."""
    donde = []
    if git(raiz, "ls-files", "--", ".loopeable"):
        donde.append(git(raiz, "branch", "--show-current") or "HEAD")
    if git(raiz, "rev-parse", "--verify", "-q", f"refs/heads/{rama}", check=False) and \
            git(raiz, "ls-tree", "-r", "--name-only", f"refs/heads/{rama}", "--", ".loopeable") and rama not in donde:
        donde.append(rama)
    return donde


def como_sacar_estado(actual: str, donde: list[str]) -> str:
    """Comandos para sacar .loopeable/ de git en cada rama de `donde`. En otra rama que la actual, sin checkout en
    el árbol principal: un `git checkout` a esa rama pisaría estado.db con la copia del commit."""
    pasos = []
    for rama in donde:
        if rama == actual:
            pasos.append(f"   en {rama} (la actual): git rm -r -q --cached .loopeable && git commit -qm \"saca .loopeable\"")
        else:
            wt = '"$d/lp"'
            pasos.append(f"   en {rama}, SIN `git checkout {rama}` (pisaría estado.db), desde un worktree temporal: "
                         f"d=$(mktemp -d) && git worktree add -q {wt} {rama} && git -C {wt} rm -r -q --cached "
                         f".loopeable && git -C {wt} commit -qm \"saca .loopeable\" && git worktree remove --force {wt}")
    return "\n".join(pasos)


def preparar_rama(raiz: Path, rama: str):
    actual = git(raiz, "branch", "--show-current")
    if actual == rama:
        return
    existe = git(raiz, "rev-parse", "--verify", "-q", f"refs/heads/{rama}", check=False)
    git(raiz, "checkout", "-q", *([rama] if existe else ["-b", rama]))


def crear_worktree(raiz: Path, base: str, ruta: Path, rama: str) -> bool:
    """Worktree de la tarea en `rama`. Si la rama ya tiene commits que no están en base (trabajo aprobado o un WIP
    que dejó un freno), la conserva y devuelve True; si no, la apunta a base. Un `branch -f` ciego tiraba ese trabajo."""
    if ruta.exists():
        quitar_worktree(raiz, ruta)
    retomar = bool(git(raiz, "rev-parse", "--verify", "-q", f"refs/heads/{rama}", check=False)) and \
        int(git(raiz, "rev-list", "--count", f"{base}..{rama}")) > 0
    if not retomar:
        git(raiz, "branch", "-f", rama, base)
    git(raiz, "worktree", "add", "-q", str(ruta), rama)
    return retomar


def es_worktree(ruta: Path, rama: str) -> bool:
    """Si `ruta` es la raíz de un worktree en `rama`. Una carpeta suelta bajo el repo no cuenta: un `git -C` ahí
    correría en el repo que la contiene."""
    if not (ruta / ".git").is_file():
        return False
    raiz = git(ruta, "rev-parse", "--show-toplevel", check=False)
    return bool(raiz) and Path(raiz).resolve() == ruta.resolve() and git(ruta, "branch", "--show-current",
                                                                          check=False) == rama


def guardar_wip(wt: Path, mensaje: str) -> bool:
    """Commit de lo que haya sin commit en el worktree (antes aborta un merge a medias). True si había algo."""
    git(wt, "merge", "--abort", check=False)
    if not hay_cambios(wt):
        return False
    commit(wt, mensaje)
    return True


def respaldar(wt: Path, rama: str, base: str) -> str:
    """Copia `rama` a `<rama>--respaldo-<fecha>` (con sufijo -2, -3… si ya existe: dos respaldos en el mismo
    segundo no se pisan) y deja el worktree (y la rama) en base. Devuelve la copia."""
    copia = nombre = f"{rama}--respaldo-{time.strftime('%Y%m%d-%H%M%S')}"
    n = 1
    while git(wt, "rev-parse", "--verify", "-q", f"refs/heads/{copia}", check=False):
        n += 1
        copia = f"{nombre}-{n}"
    git(wt, "branch", copia, rama)
    git(wt, "merge", "--abort", check=False)
    descartar(wt, base)
    return copia


def quitar_worktree(raiz: Path, ruta: Path):
    git(raiz, "worktree", "remove", "--force", str(ruta), check=False)
    git(raiz, "worktree", "prune", check=False)


def diff(wt: Path, base: str) -> str:
    git(wt, "add", "-A")
    return git(wt, "diff", "--cached", base, "--stat", "--patch", "--no-color")


def _ignorado(ruta: str, patrones: list[str]) -> bool:
    """Un patrón sin "/" solo vale en la raíz (`*.md` es README.md, no src/agentes/x.md); con "/", la ruta entera."""
    return any(fnmatch.fnmatch(ruta, p) and ("/" in p or "/" not in ruta) for p in patrones)


def tamano_diff(wt: Path, base: str, ignorar: list[str] | None = None) -> tuple[int, int, int]:
    """(líneas agregadas + quitadas, archivos, binarios) del cambio contra base, sin contar las rutas de `ignorar`
    (docs). Un binario cuenta como archivo y aparte: git no da sus líneas y el diff no lo muestra."""
    git(wt, "add", "-A")
    lineas = archivos = binarios = 0
    for fila in git(wt, "diff", "--cached", "--numstat", base).splitlines():
        mas, menos, ruta = fila.split("\t", 2)
        if _ignorado(ruta, ignorar or []):
            continue
        archivos += 1
        binarios += mas == "-"
        lineas += (int(mas) if mas.isdigit() else 0) + (int(menos) if menos.isdigit() else 0)
    return lineas, archivos, binarios


def hay_cambios(wt: Path) -> bool:
    git(wt, "add", "-A")
    return bool(git(wt, "diff", "--cached", "--name-only"))


def commit(wt: Path, mensaje: str):
    git(wt, "add", "-A")
    git(wt, "-c", "user.name=loopeable", "-c", "user.email=loopeable@localhost",
        "commit", "-q", "-m", mensaje)


def descartar(wt: Path, base: str):
    git(wt, "reset", "-q", "--hard", base)
    git(wt, "clean", "-fdq")


def traer_base(wt: Path, base: str) -> list[str]:
    """Mezcla la rama de integración dentro del worktree. Devuelve los archivos en conflicto (vacío = limpio)."""
    r = _correr_revisado(wt, ["git", "-C", str(wt), *SIN_HOOKS, *heredadas(), "-c", "user.name=loopeable",
                              "-c", "user.email=loopeable@localhost", "merge", "--no-edit", "-q", base], entorno())
    if r.returncode == 0:
        return []
    return git(wt, "diff", "--name-only", "--diff-filter=U").splitlines() or ["(merge falló)"]


def marcadores_conflicto(wt: Path) -> str:
    """Líneas versionadas con marcadores de conflicto (`<<<<<<<`, `>>>>>>>`) que dejó el integrador. Sin
    exigir_config_segura (grep no corre filtros ni drivers), pero sí sin fsmonitor ni hooks (SIN_HOOKS)."""
    return subprocess.run(["git", "-C", str(wt), *SIN_HOOKS, *heredadas(), "grep", "-nE", "^(<<<<<<<|>>>>>>>)( |$)"],
                          capture_output=True, text=True, env=entorno()).stdout


PROTEGIDAS = ("main", "master")


def shas(raiz: Path, ramas=PROTEGIDAS) -> dict[str, str]:
    """SHA de cada rama protegida ("" si no existe)."""
    return {r: git(raiz, "rev-parse", "--verify", "-q", f"refs/heads/{r}", check=False) for r in ramas}


class ErrorProtegidas(ErrorGit):
    """main o master se movieron durante la corrida: el orquestador lo convierte en Freno."""


def exigir_intactas(raiz: Path, antes: dict[str, str]):
    """Falla si alguna rama protegida se movió desde que arrancó la corrida (nadie de loopeable la toca)."""
    for rama, ahora in shas(raiz, antes).items():
        if ahora != antes[rama]:
            raise ErrorProtegidas(f"{rama} cambió durante la corrida ({antes[rama][:8] or 'no existía'} → "
                           f"{ahora[:8] or 'borrada'}): no integro ni entrego nada; revisa quién la movió")


class ErrorRamaRaiz(ErrorGit):
    """La raíz ya no está en la rama de integración (alguien hizo checkout a media corrida): el orquestador lo
    convierte en Freno de la corrida entera."""


def rama_actual(raiz: Path) -> str:
    """Rama en la que está la raíz ("" si HEAD está suelto)."""
    return git(raiz, "branch", "--show-current", check=False)


def integrar(raiz: Path, rama_tarea: str, mensaje: str, protegidas: dict[str, str] | None = None,
             rama: str = ""):
    """La rama de la tarea ya contiene a la de integración, así que esto no puede chocar. Antes comprueba que main
    no se movió y que la raíz sigue en la rama de integración."""
    if protegidas is not None:
        exigir_intactas(raiz, protegidas)
    if rama and (actual := rama_actual(raiz)) != rama:
        raise ErrorRamaRaiz(f"la raíz está en {actual or 'HEAD suelto'} y no en {rama}: no integro")
    git(raiz, "-c", "user.name=loopeable", "-c", "user.email=loopeable@localhost",
        "merge", "--no-ff", "-q", "-m", mensaje, rama_tarea)


def nombre_punto(rama: str, tid: str) -> str:
    return f"loopeable/{rama}/{tid}"


def marcar_punto(raiz: Path, rama: str, tid: str) -> str:
    """Tag ligero local en la punta de la rama de integración tras integrar una tarea: para volver atrás con
    `git reset --hard <tag>`. Si ya existía (la tarea se integró otra vez al reanudar), se mueve a la punta nueva.
    Nunca se sube salvo `[entrega] subir_tags`."""
    nombre = nombre_punto(rama, tid)
    git(raiz, "tag", "-f", nombre, f"refs/heads/{rama}")
    return nombre


# Archivos de control: configuran a loopeable, al SDK (lo que carga cada sesión), a git o al CI. Un agente que los
# cambie se daría permisos o instrucciones, o correría código fuera de los frenos (un hook, un workflow), así que
# una tarea que los toca no se integra sin el OK del dueño. Por nombre en cualquier nivel; las carpetas, también
# cualquier carpeta que empiece con `.git` (.github/, .githooks/, .gitlab/).
CONTROL_ARCHIVOS = {"loopeable.toml", ".mcp.json", "CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".gitattributes",
                    ".gitmodules", ".gitlab-ci.yml", ".lfsconfig"}
CONTROL_CARPETAS = {".claude", ".husky", ".loopeable"}
NO_CONTROL = {".gitignore", ".gitkeep", ".git-blame-ignore-revs"}    # empiezan con .git pero no mandan nada


def _carpeta_control(nombre: str) -> bool:
    return nombre in CONTROL_CARPETAS or (nombre.startswith(".git") and nombre not in NO_CONTROL)


def es_control(ruta: str) -> bool:
    """Si la ruta es un archivo de control o está bajo una carpeta de control, en cualquier nivel. También cuenta la
    entrada que se llama como la carpeta (`.claude`, `sub/.github`): git guarda un symlink como archivo, y
    `.claude -> cfg` haría que .claude/settings.json sea cfg/settings.json sin que ninguna ruta del diff lo diga."""
    *carpetas, nombre = ruta.split("/")
    return nombre in CONTROL_ARCHIVOS or _carpeta_control(nombre) or any(_carpeta_control(c) for c in carpetas)


def cambios_control(cwd: Path, desde: str, hasta: str = "HEAD") -> dict[str, str]:
    """{ruta: blob en `hasta`, o "borrado"} de los archivos de control que cambian de `desde` a `hasta`. El blob ata
    una aprobación al contenido: si después cambia, hay que aprobar otra vez."""
    rutas = git(cwd, "diff", "--name-only", "--no-renames", "-z", desde, hasta).split("\0")
    return {r: git(cwd, "rev-parse", "-q", "--verify", f"{hasta}:{r}", check=False) or "borrado"
            for r in rutas if r and es_control(r)}


ARBOL_VACIO = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
AUTOR = "loopeable@localhost"


def control_sin_aprobar(raiz: Path, rama: str, aprobados: dict[str, str], ramas=PROTEGIDAS) -> list[str]:
    """Archivos de control que `rama` cambia respecto de donde partió (main/master; sin ellas, desde cero) con un
    contenido que no aprobó nadie y cuyo último cambio es un commit de loopeable. Los que cambiaste tú pasan."""
    bases = [b for r in ramas if (b := git(raiz, "merge-base", f"refs/heads/{r}", rama, check=False))]
    base = bases[0] if bases else ARBOL_VACIO
    rango = f"{base}..{rama}" if bases else rama
    return [r for r, blob in cambios_control(raiz, base, rama).items()
            if aprobados.get(r) != blob and git(raiz, "log", "-1", "--format=%ae", rango, "--", r) == AUTOR]
