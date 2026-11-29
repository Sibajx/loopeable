"""Frenos que el modelo no puede saltarse: un hook PreToolUse que niega rutas prohibidas y comandos peligrosos.

Corre en el proceso de loopeable, no en el modelo: aunque un agente "decida" hacer push o leer el .env, la
herramienta se le niega con el motivo, y el agente sigue trabajando con eso en cuenta.
"""
from __future__ import annotations

import fnmatch
import glob as _glob
import os
import re
import shlex
import subprocess
from pathlib import Path

from . import git_ops

# Lo que nunca se hace solo: queda para una puerta humana.
# git, completo: con opciones globales (`git -C . push`), plomería (`update-ref`) o `branch -f` se mueve main o se
# hace push; una lista de subcomandos siempre deja huecos. Los agentes ven el cambio con el diff que les da loopeable.
GIT = "git: lo maneja loopeable (ramas, commits, merges y push), nunca un agente"

COMANDOS_PROHIBIDOS = [
    (r"\bsudo\b|\bsu\s+-", "sin privilegios de administrador"),
    # rm recursivo (-rf, -r -f, -R, --recursive --force, la opción antes o después) sobre / ~ $HOME o ..
    (r"\brm\s(?=(?:[^;&|\n]*?\s)?(-[a-z]*r[a-z]*|--recursive)(\s|$))(?:[^;&|\n]*?\s)?(/|~|\$\{?HOME\}?|\.\.)"
     r"(\s|$|/)", "borrado recursivo fuera del proyecto"),
    (r"(curl|wget)[^|]*\|\s*(ba)?sh", "ejecutar scripts descargados"),
    (r"\b(wrangler\s+(deploy|publish)|vercel\b.*--prod|netlify\s+deploy|fly\s+deploy|kubectl\s+(apply|delete)|"
     r"terraform\s+(apply|destroy)|docker\s+push|npm\s+publish|twine\s+upload|uv\s+publish)\b",
     "despliegues y publicaciones: requieren tu OK"),
    # .env y .env.local, no las plantillas sin secretos (.env.example, .env.sample, .env.template).
    (r"\bcat\s+[^|;]*\.env(?!\.(example|sample|template)(?![\w.-]))\b|\bsecurity\s+find-generic-password\b", "leer secretos"),
    # Volcar el entorno: printenv con o sin nombre; en posición de comando, env (también /usr/bin/env o con opciones,
    # env -0), set, export -p o declare -p/-x solos o con | > ; & ) `. `cd env &&` o `venv env` (virtualenv) no.
    (r"(?<![\w.-])printenv\b|(^|[;&|(`\n]\s*)((\S*/)?env(\s+-\S+)*|set|export(\s+-p)?|declare\s+-[a-z]*[px][a-z]*)"
     r"\s*($|[|>;&)`])", "leer secretos del entorno"),
    # os.environ["X_KEY"], os.getenv('GH_TOKEN'), process.env.API_SECRET, ENV.fetch("…"): el nombre en mayúsculas.
    (r"(environ|getenv|process\.env|(?-i:ENV))(\.get|\.fetch)?\W{1,4}"
     r"(?-i:[A-Z0-9_]*(TOKEN|KEY|SECRET|PASSWORD|CREDENTIAL))", "leer secretos del entorno"),
    (r"/proc/[^\s/]+/environ\b", "leer secretos del entorno"),
    (r":\(\)\s*\{\s*:\|:&\s*\};:", "fork bomb"),
]


def _resolver(ruta: str, raiz: Path) -> Path:
    try:
        p = Path(ruta).expanduser()
    except RuntimeError:  # `~usuario` que no existe: bash lo deja literal, como ruta relativa
        p = Path(ruta)
    return (p if p.is_absolute() else raiz / p).resolve()


def _existe(ruta: str, raiz: Path) -> bool:
    try:
        return _resolver(ruta, raiz).exists()
    except (OSError, RuntimeError, ValueError):
        return False


def _rel(ruta: str, raiz: Path) -> str | None:
    """Ruta relativa a la raíz del trabajo, o None si cae fuera (también si un symlink lleva afuera)."""
    try:
        return _resolver(ruta, raiz).relative_to(raiz.resolve()).as_posix()
    except ValueError:
        return None


def _glob_re(patron: str) -> re.Pattern:
    """Glob por segmentos: `*` y `?` no cruzan `/`; `**/` son cero o más carpetas y `/**` al final, todo lo de abajo
    (fnmatch deja que `*` cruce `/`, y `**/secrets*` atrapaba cualquier ruta con `/secrets` en una carpeta padre)."""
    out, i = "", 0
    while i < len(patron):
        if patron.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif patron.startswith("**", i):
            out, i = out + ".*", i + 2
        elif patron[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif patron[i] == "?":
            out, i = out + "[^/]", i + 1
        elif patron[i] == "[" and (fin := patron.find("]", i + 2)) != -1:
            clase = patron[i + 1:fin]
            out, i = out + "[" + ("^" + clase[1:] if clase.startswith("!") else clase) + "]", fin + 1
        else:
            out, i = out + re.escape(patron[i]), i + 1
    return re.compile(out + r"\Z")


def _bajo_comun(absoluta: Path, raiz: Path) -> str:
    """De una ruta fuera de la raíz, lo que queda por debajo de lo que comparte con ella (`/home/u/otro/secrets/x`
    con raíz `/home/u/proy` → `otro/secrets/x`): sus carpetas cuentan, las de arriba del proyecto no."""
    comun = Path(os.path.commonpath([absoluta, raiz.resolve()]))
    return absoluta.relative_to(comun).as_posix()


# Plantillas de .env que por convención no llevan secretos: se pueden leer aunque `.env.*` esté prohibido.
PLANTILLAS_ENV = {".env.example", ".env.sample", ".env.template"}


def _patron_env(nombre: str) -> bool:
    """Si el último segmento de un patrón es uno de .env con comodín (`.env.*`, `.env*`): el que deja pasar a las
    plantillas. `*`, `**`, `secrets*` o `.e*` no lo son."""
    return bool(re.search(r"[*?\[]", nombre)) and nombre.startswith(".env")


def _coincide(ruta: str, raiz: Path, patrones: list[str], plantillas: bool = False, fuera: bool = True) -> str | None:
    """El patrón que atrapa a la ruta. Uno sin `/` (`.env`, `**/secrets*`) se compara, como en .gitignore, con el
    nombre y con cada carpeta de la ruta relativa a la raíz (fuera de ella, de la parte bajo lo que comparten), nunca
    con las carpetas de arriba del proyecto. Uno con `/` se compara por segmentos con la relativa y, si empieza con
    `**/`, `/` o `~`, también con la absoluta ya resuelta (así `**/.git/**` atrapa el .git del repo principal visto
    desde un worktree). `fuera=False`: uno sin `/` solo mira rutas dentro de la raíz (la solo lectura: lo de fuera ya
    lo frena estar fuera, con un motivo que dice eso)."""
    absoluta = _resolver(ruta, raiz)
    rel = _rel(ruta, raiz)
    plantilla = plantillas and absoluta.name in PLANTILLAS_ENV and Path(ruta).name in PLANTILLAS_ENV
    for patron in patrones:
        resto = patron[3:] if patron.startswith("**/") else patron
        # `.env.*` o `config/.env*` no alcanzan a la plantilla; un patrón que la nombra sin comodín, sí, y uno de
        # carpeta (`**/secrets*`, `**/.aws/**`, `secretos/*`) también: la excepción es para el nombre, no la carpeta.
        if plantilla and _patron_env(resto.rsplit("/", 1)[-1]):
            if "/" in resto:
                continue
            carpetas = (rel or _bajo_comun(absoluta, raiz)).split("/")[:-1]
            if any(fnmatch.fnmatchcase(n, resto) for n in carpetas):
                return patron
            continue
        if "/" not in resto:
            if rel is None and not fuera:
                continue
            nombres = [absoluta.name, Path(ruta).name] + (rel or _bajo_comun(absoluta, raiz)).split("/")
            if any(fnmatch.fnmatchcase(n, resto) for n in nombres):
                return patron
            continue
        exp = _glob_re(str(Path(patron).expanduser()) if patron.startswith("~") else patron)
        candidatos = ([rel] if rel is not None else []) + \
            ([absoluta.as_posix()] if patron.startswith(("**/", "/", "~")) else [])
        if any(exp.match(x) for x in candidatos):
            return patron
    return None


def _ejemplo(patron: str) -> str:
    """Un nombre concreto que cumple el patrón prohibido (`**/*.pem` → `x.pem`), para probarlo contra un glob."""
    return Path(patron.replace("**/", "")).name.replace("*", "x").replace("?", "x")


def _variables(texto: str, raiz: Path) -> str:
    """`$HOME`/`${HOME}` → `~` y `$PWD`/`${PWD}`/`$(pwd)`/`` `pwd` `` → la raíz (el cwd de Bash al empezar)."""
    texto = re.sub(r"\$(\{HOME\}|HOME(?!\w))", "~", texto)
    return re.sub(r"\$(\{PWD\}|PWD(?!\w))|\$\(\s*pwd\s*\)|`\s*pwd\s*`", lambda _: str(raiz), texto)


def _sin_comillas(cmd: str) -> set[str]:
    """Las palabras con comodín que el shell expandiría: sin comillas ni `\\` (`grep '.*' x` no se expande)."""
    try:
        crudas = shlex.split(cmd, posix=False)
    except ValueError:
        crudas = cmd.split()
    return {w for w in crudas if re.search(r"[*?\[]", w) and not re.search(r"['\"\\]", w)}


def _expandir(palabra: str, raiz: Path) -> list[str]:
    """Lo que el shell pone en lugar de una palabra con comodines (`config/*` → sus archivos), relativo a la raíz.
    Sin coincidencias, bash la deja literal."""
    p = os.path.expanduser(_variables(palabra, raiz))
    try:
        hallados = sorted(_glob.glob(p if os.path.isabs(p) else str(raiz / p)))
    except (OSError, ValueError, re.error):
        hallados = []
    return hallados or [palabra]


def glob_prohibido(glob: str, prohibidas: list[str]) -> str | None:
    """Si un comodín (`.e*`, `*.pem`, `.ssh/*`) alcanza a un archivo prohibido. Un nombre sin letras (`*`, `*.*`)
    solo cuenta por la carpeta que lo precede."""
    nombre = Path(glob).name
    sin_letras = not re.sub(r"[*?\[\].]", "", nombre)
    for patron in prohibidas:
        resto = patron[3:] if patron.startswith("**/") else patron
        if "/" in resto.rstrip("/"):
            # `**/.kube/config`, `**/.ssh/**`: el ejemplo lleva sus carpetas (`.kube/config`, `.ssh/x`) y se compara
            # con la cola del glob, no con el nombre suelto (si no, `conf*` o `x*` alcanzarían a cualquiera).
            # Como en bash, un `.` inicial se escribe explícito: `*` o `**` no alcanzan `.aws` ni `.kube`.
            ejemplo = Path(re.sub(r"\*+|\?", "x", resto)).parts
            cola = Path(glob).parts[-len(ejemplo):]
            if len(cola) == len(ejemplo) and all(fnmatch.fnmatchcase(e, g) and (g.startswith(".") or
                                                                                 not e.startswith("."))
                                                 for e, g in zip(ejemplo, cola)):
                return patron
        elif not sin_letras and fnmatch.fnmatch(_ejemplo(patron), nombre):
            return patron
    return None


# Extensiones de los `type` más comunes de ripgrep; un tipo que no está aquí no excluye nada (se niega de más).
_TIPOS = {"py": {"py", "pyi"}, "js": {"js", "jsx", "mjs", "cjs"}, "ts": {"ts", "tsx", "mts", "cts"},
          "rust": {"rs"}, "go": {"go"}, "java": {"java"}, "c": {"c", "h"}, "cpp": {"cpp", "cc", "cxx", "hpp", "h"},
          "sh": {"sh", "bash", "zsh"}, "md": {"md", "markdown"}, "markdown": {"md", "markdown"},
          "html": {"html", "htm"}, "css": {"css", "scss"}, "toml": {"toml"}, "julia": {"jl"}, "rb": {"rb"},
          "ruby": {"rb"}, "php": {"php"}, "sql": {"sql"}, "astro": {"astro"}, "vue": {"vue"}, "svelte": {"svelte"}}


def _llaves(glob: str) -> list[str]:
    """`*.{ts,tsx}` → `*.ts`, `*.tsx` (como ripgrep; fnmatch no entiende llaves)."""
    m = re.search(r"\{([^{}]*)\}", glob)
    if not m:
        return [glob]
    return [x for alt in m.group(1).split(",") for x in _llaves(glob[:m.start()] + alt + glob[m.end():])]


def _cumple(rel: str, globs: list[str], carpetas: bool = False) -> bool:
    """Si la ruta (relativa a la carpeta de la búsqueda) cumple algún glob: sin `/`, contra el nombre (y contra
    cada carpeta si `carpetas`, como un `!glob` de rg); con `/`, por segmentos contra la ruta."""
    partes = rel.split("/")
    for g in globs:
        for e in _llaves(g):
            if "/" in e.strip("/"):
                if _glob_re(e.lstrip("/")).match(rel):
                    return True
            elif any(fnmatch.fnmatchcase(n, e.strip("/")) for n in (partes if carpetas else partes[-1:])):
                return True
    return False


def _archivos_bajo(carpeta: Path, gitignore: bool, excluir_dirs: list[str]) -> list[str]:
    """Rutas (relativas a `carpeta`) que una búsqueda recursiva leería. Con `gitignore` (Grep, rg), lo que git no
    ignora; sin eso (grep -r) o fuera de un repo, todo salvo .git."""
    if gitignore:
        try:
            # Sin fsmonitor ni hooks: un core.fsmonitor plantado en .git/config correría en este ls-files.
            r = subprocess.run(["git", *git_ops.SIN_HOOKS, "ls-files", "-z", "-co", "--exclude-standard"],
                               cwd=carpeta, capture_output=True, timeout=30)
            if r.returncode == 0:
                return [x for x in r.stdout.decode("utf-8", "surrogateescape").split("\0") if x]
        except (OSError, subprocess.SubprocessError):
            pass
    out = []
    for base, dirs, archivos in os.walk(carpeta):
        dirs[:] = [d for d in dirs if d != ".git" and not any(fnmatch.fnmatchcase(d, e) for e in excluir_dirs)]
        rb = Path(base).relative_to(carpeta).as_posix()
        # os.walk no entra en una carpeta symlink (grep -R sí): va como una entrada más y se resuelve después
        enlaces = [d for d in dirs if (Path(base) / d).is_symlink()]
        out += [a if rb == "." else f"{rb}/{a}" for a in archivos + enlaces]
    return out


def _acotada(incluir: list[str], tipo: str | None, prohibidas: list[str]) -> bool:
    """Si la búsqueda solo lee archivos de nombre conocido que no alcanzan una ruta prohibida (`-g '*.py'`, glob de
    Grep `*.{ts,tsx}`, `type: py`): entonces puede pasar por una carpeta symlink que sale del proyecto sin recorrerla."""
    if tipo and tipo in _TIPOS:
        return not any(glob_prohibido(f"x.{ext}", prohibidas) for ext in _TIPOS[tipo])
    globs = [e for g in incluir for e in _llaves(g)]
    return bool(globs) and all(re.sub(r"[*?\[\].]", "", Path(e).name) and not glob_prohibido(e, prohibidas)
                               for e in globs)


MAX_SALTOS = 10            # carpetas symlink encadenadas: más que esto se niega (grep -R sigue la cadena entera)


def prohibido_en_busqueda(carpeta: str, raiz: Path, prohibidas: list[str], incluir: list[str] = (),
                          excluir: list[str] = (), tipo: str | None = None, gitignore: bool = True,
                          excluir_dirs: list[str] = (), excluir_carpetas: bool = True,
                          _prefijo: str = "", _vistas: frozenset = frozenset()) -> str | None:
    """El primer archivo prohibido (relativo a la raíz) que leería una búsqueda recursiva en `carpeta`, o None.
    `incluir`/`excluir` son los globs de la búsqueda (glob de Grep, -g de rg, --include/--exclude de grep) y `tipo`
    su `type`; `excluir_carpetas`: si `excluir` también saca carpetas (`-g '!config'` de rg; --exclude de grep no).
    Solo recorre carpetas dentro del proyecto (una `carpeta` fuera ya la niega Read/Grep por su path). Un symlink
    (`sub/e` → `.env`, o una carpeta symlink) se juzga por su destino, como lo leería `grep -R`; una carpeta symlink
    se recorre con su nombre como prefijo de la ruta que ven los globs (`-g 'enlace/*'`, `-g '!enlace'`), se niega si
    lleva fuera del proyecto o si la cadena pasa de MAX_SALTOS, y un ciclo (una carpeta ya recorrida) se salta, como
    hace grep."""
    base = _rel(carpeta, raiz)
    dirp = _resolver(carpeta, raiz)
    if base is None or not dirp.is_dir():
        return None
    vistas = _vistas | {dirp}
    nombres = [p[3:] if p.startswith("**/") else p for p in prohibidas]
    con_barra = any("/" in n for n in nombres)
    for rel in sorted(_archivos_bajo(dirp, gitignore, list(excluir_dirs))):
        desde_raiz = rel if base == "." else f"{base}/{rel}"
        visto = f"{_prefijo}/{rel}" if _prefijo else rel        # la ruta como la ve la búsqueda (por el enlace)
        enlace = (dirp / rel).is_symlink()
        if enlace and (dirp / rel).is_dir():
            if excluir and _cumple(visto, list(excluir), carpetas=excluir_carpetas):
                continue
            destino = (dirp / rel).resolve()
            if _rel(str(destino), raiz) is None:
                if _acotada(incluir, tipo, prohibidas):
                    continue                              # solo lee `*.py` o `type: py` de fuera: nada prohibido
                return f"{desde_raiz}, que lleva fuera del proyecto"
            if destino in vistas:
                continue                                  # ciclo: grep -R avisa y no lo vuelve a recorrer
            if len(_vistas) >= MAX_SALTOS:
                return f"{desde_raiz}, tras más de {MAX_SALTOS} carpetas symlink encadenadas"
            if f := prohibido_en_busqueda(str(destino), raiz, prohibidas, incluir, excluir, tipo, gitignore,
                                          excluir_dirs, excluir_carpetas, visto, vistas):
                return f
            continue
        if not enlace and not con_barra and not any(fnmatch.fnmatchcase(s, n) for s in desde_raiz.split("/")
                                                    for n in nombres):
            continue                                      # descarte barato antes de resolver la ruta (no un symlink)
        if incluir and not _cumple(visto, list(incluir)):
            continue
        if excluir and _cumple(visto, list(excluir), carpetas=excluir_carpetas):
            continue
        if tipo and tipo in _TIPOS and Path(rel).suffix.lstrip(".") not in _TIPOS[tipo]:
            continue
        if _coincide(desde_raiz, raiz, prohibidas, plantillas=True):
            return desde_raiz
    return None


_GREPS = {"grep", "egrep", "fgrep"}
_RGS = {"rg", "ag", "ack", "ack-grep"}
# Opciones que toman el siguiente argumento (para no confundir su valor con el patrón o una carpeta).
_CON_VALOR = {"-e", "-f", "-m", "-A", "-B", "-C", "-d", "-D", "-g", "-t", "-T", "-j", "-M", "--glob", "--iglob",
              "--type", "--type-not", "--include", "--exclude", "--exclude-dir", "--regexp", "--file",
              "--max-count", "--context", "--after-context", "--before-context", "--max-depth", "--threads",
              "--encoding", "--type-add", "--ignore-file", "--ignore-dir", "--pre", "--sort", "--sortr"}


def busqueda_recursiva_prohibida(cmd: str, raiz: Path, prohibidas: list[str]) -> str | None:
    """Motivo si un `grep -r`/`rg`/`ag` del comando leería un archivo prohibido de las carpetas que recorre
    (nombrar `.` o `config` no nombra al archivo, así que el filtro por palabras no lo ve)."""
    cmd = _variables(cmd, raiz)                          # antes de partir: `$(pwd)` lleva paréntesis
    try:
        lx = shlex.shlex(cmd, posix=True, punctuation_chars=";&|()")
        lx.whitespace_split = True
        palabras = list(lx)
    except ValueError:
        palabras = cmd.split()
    expandibles = _sin_comillas(cmd)
    segmentos, actual = [], []
    for w in palabras:
        if w and set(w) <= set(";&|()"):
            segmentos.append(actual)
            actual = []
        else:
            actual.append(w)
    segmentos.append(actual)
    for seg in segmentos:
        i = next((k for k, w in enumerate(seg) if Path(w).name in _GREPS | _RGS), None)
        if i is None:
            continue
        es_grep = Path(seg[i]).name in _GREPS
        args, recursivo, gitignore = seg[i + 1:], not es_grep, not es_grep
        incluir, excluir, excluir_dirs, tipo, sueltos, hay_e, j = [], [], [], None, [], False, 0
        while j < len(args):
            a = args[j]
            op, _, val = a.partition("=") if a.startswith("--") else (a, "", "")
            if a == "--":
                sueltos += args[j + 1:]
                break
            if es_grep and (m := re.fullmatch(r"-([a-zA-Z]{2,})", a)):     # -rn, -rne patrón, -Rl …
                letras = re.split(r"[ef]", m.group(1), maxsplit=1)
                recursivo = recursivo or bool(set(letras[0]) & {"r", "R"})
                if len(letras) > 1:                          # -e/-f dentro del grupo: el resto o el siguiente es el valor
                    hay_e = True
                    j += 1 if letras[1] else 2
                    continue
                j += 1
                continue
            if not es_grep and (m := re.fullmatch(r"(-[a-zA-Z])(.+)", a)) and m.group(1) in _CON_VALOR | {"-r"}:
                op, val = m.groups()                         # valor pegado: -tpy, -g*.py, -m5
            if not es_grep and op in ("-r", "--replace"):    # en rg, -r es --replace y toma un valor
                j += 1 if val else 2
                continue
            if op in _CON_VALOR and not val and j + 1 < len(args):
                j, val = j + 1, args[j + 1]
            if op in ("-r", "-R", "--recursive", "--dereference-recursive"):
                recursivo = True
            elif op in ("-d", "--directories") and val == "recurse":
                recursivo = True
            elif op.startswith("--no-ignore") or re.fullmatch(r"-u+", op) or op == "--unrestricted":
                gitignore = False
            elif op in ("-e", "--regexp", "-f", "--file"):
                hay_e = True
            elif op == "--include":
                incluir.append(val)
            elif op == "--exclude":
                excluir.append(val)
            elif op == "--exclude-dir":
                excluir_dirs.append(val)
            elif op in ("-g", "--glob", "--iglob"):
                (excluir if val.startswith("!") else incluir).append(val.lstrip("!"))
            elif op in ("-t", "--type"):
                tipo = val
            elif not a.startswith("-"):
                sueltos.append(a)
            j += 1
        if not recursivo:
            continue
        for carpeta in (sueltos if hay_e else sueltos[1:]) or ["."]:
            # `grep -rn x *` o `config/*`: la carpeta llega sin expandir; cada resultado se mira según lo que sea
            # (los archivos sueltos ya los revisa comando_bloqueado).
            for ruta in _expandir(carpeta, raiz) if carpeta in expandibles else [carpeta]:
                if f := prohibido_en_busqueda(ruta, raiz, prohibidas, incluir, excluir, tipo, gitignore,
                                           excluir_dirs, excluir_carpetas=not es_grep):
                    return (f"la búsqueda recursiva en {carpeta} lee un archivo prohibido ({f}): exclúyelo con "
                            f"--exclude/--exclude-dir o -g '!…', o busca en carpetas más acotadas")
    return None


def ruta_bloqueada(ruta: str, raiz: Path, permitidas: list[str], prohibidas: list[str],
                   escribir: bool, solo_lectura: list[str] = (), fuera: bool | None = None,
                   plantillas: bool | None = None) -> str | None:
    """`fuera`: si se niega una ruta fuera del proyecto (por defecto, solo al escribir). `plantillas`: si se puede
    nombrar una plantilla de .env (por defecto, solo al leer)."""
    rel = _rel(ruta, raiz)
    if rel is None and (escribir or fuera):
        return f"{ruta} está fuera del proyecto"
    patron = _coincide(ruta, raiz, prohibidas, plantillas=not escribir if plantillas is None else plantillas)
    if patron:
        return f"{rel or ruta} es una ruta prohibida ({patron})"
    if escribir:
        patron = _coincide(ruta, raiz, solo_lectura, fuera=False)
        if patron:
            return f"{rel} es de solo lectura ({patron})"
    if escribir and permitidas and not any(fnmatch.fnmatch(rel, p) or rel.startswith(p.rstrip("*/") + "/")
                                           for p in permitidas):
        return f"{rel} no está en las rutas permitidas: {', '.join(permitidas)}"
    return None


def _prefijo_fijo(glob: str) -> str:
    """La parte de un glob antes del primer comodín (`/home/x/.ssh/*` → `/home/x/.ssh`)."""
    partes = []
    for parte in Path(glob).parts:
        if re.search(r"[*?\[]", parte):
            break
        partes.append(parte)
    return str(Path(*partes)) if partes else "."


_GIT = r"(?<![\w.-])git(?![\w.-])"
# Comandos que corren el que les sigue: tras ellos (y sus opciones) viene otra posición de comando. El valor de cada
# opción que lo toma se salta (`timeout -s KILL 5 git`, `xargs -n 1 git`, `uv run --extra dev git`).
_PREFIJOS = {
    "env": {"-u", "--unset", "-C", "--chdir"}, "time": {"-f", "--format", "-o", "--output"}, "exec": {"-a"},
    "command": set(), "builtin": set(), "nohup": set(), "setsid": set(), "chronic": set(), "unbuffer": set(),
    "sudo": {"-u", "-g", "-C", "-h", "-p", "-U", "-r", "-t"}, "doas": {"-u", "-C"},
    "nice": {"-n", "--adjustment"}, "ionice": {"-c", "-n", "-p", "--class", "--classdata"},
    "timeout": {"-s", "--signal", "-k", "--kill-after"}, "stdbuf": {"-i", "-o", "-e"},
    "watch": {"-n", "--interval", "-d", "--differences"}, "strace": {"-o", "-e", "-p", "-s", "-u"},
    "ltrace": {"-o", "-e", "-p", "-s", "-u"},
    "xargs": {"-I", "-n", "-P", "-L", "-s", "-d", "-E", "-a", "--arg-file", "--max-args", "--max-procs",
              "--delimiter", "--replace", "--max-lines", "--max-chars", "--eof", "--process-slot-var"},
    "parallel": {"-j", "--jobs", "-S", "--sshlogin", "--joblog", "-a", "--arg-file"},
    "uvx": {"--from", "--with", "--python", "-p", "--index", "--index-url"}, "bunx": set(),
    "npx": {"-p", "--package", "-c", "--call"},
}
# Subcomandos que corren un comando: `uv run`, `poetry run`, `pnpm exec`…
_SUBPREFIJOS = {("uv", "run"): {"--extra", "--with", "--with-requirements", "--python", "-p", "--group", "--package",
                                "--directory", "--project", "--env-file", "--index", "--index-url", "--only-group",
                                "--no-group", "--with-editable"},
                ("poetry", "run"): set(), ("pipenv", "run"): set(), ("pdm", "run"): set(), ("hatch", "run"): set(),
                ("pnpm", "exec"): set(), ("pnpm", "dlx"): set(), ("npm", "exec"): {"-c", "--call", "-p"},
                ("yarn", "dlx"): set(), ("bun", "x"): set(), ("bundle", "exec"): set(), ("cargo", "run"): set()}
_PALABRAS_SHELL = {"!", "{", "}", "if", "then", "else", "elif", "do", "while", "until", "fi", "done", "coproc"}
# Comandos que solo leen o muestran sus argumentos como datos: ni corren otro comando ni el texto que reciben
# (`grep -rn "git push" docs`, `echo 'usa git'`, `jq 'select(.name=="git")'`). Con cualquier otro, un argumento que
# es un comando de git (`flock l git push`, `watch 'git status'`, `perl -e 'system "git push"'`) se niega.
_DATOS = {"grep", "egrep", "fgrep", "rg", "ag", "ack", "ack-grep", "echo", "printf", "jq", "yq", "gojq", "jaq", "xq",
          "ls", "cat", "head", "tail", "wc", "sort", "uniq", "cut", "tr", "diff", "cmp", "test", "[", "touch", "mkdir",
          "file", "stat", "basename", "dirname", "realpath", "readlink", "column", "less", "more", "nl", "man",
          "which", "type", "whereis", "true", "false", ":", "cd", "pushd", "rm", "rmdir", "cp", "mv", "ln"}
# Subcomandos de git (y opciones globales, `git -C x push`): tras la palabra git, dicen que es un comando de git y no
# texto (`pytest -k "git or frenos"` no lo es).
_GIT_SUB = {"push", "pull", "fetch", "commit", "add", "rm", "mv", "status", "log", "diff", "show", "checkout", "switch",
            "branch", "merge", "rebase", "reset", "revert", "tag", "stash", "clone", "init", "remote", "config",
            "update-ref", "symbolic-ref", "cherry-pick", "restore", "worktree", "submodule", "gc", "am", "apply",
            "bisect", "blame", "clean", "describe", "format-patch", "grep", "ls-files", "ls-tree", "ls-remote", "notes",
            "reflog", "rev-parse", "rev-list", "send-email", "shortlog", "sparse-checkout", "filter-branch",
            "filter-repo", "fsck", "archive", "bundle", "cat-file", "hash-object", "read-tree", "write-tree",
            "commit-tree", "mktag", "replace", "prune", "repack", "maintenance", "credential", "lfs", "subtree",
            "pack-refs", "update-index", "fast-import", "hook", "var", "help", "version"}


def _es_comando_git(palabras: list[str], k: int) -> bool:
    """Si `palabras[k]` es git (o un comodín que lo alcanza) seguido de un subcomando o de una opción global: así
    se lee un comando de git escrito como argumento de otro (`flock l git push`), no un `git` suelto como texto."""
    if not _es_git(palabras[k]) or ("/" in palabras[k] and not palabras[k].startswith("/")):
        return False                                       # src/git: una carpeta del proyecto, no el binario
    sig = palabras[k + 1] if k + 1 < len(palabras) else ""
    return sig in _GIT_SUB or bool(re.fullmatch(r"-[CcpP]|--[a-z][\w-]*(=.*)?", sig, re.S))


def _git_en_texto(texto: str, prof: int) -> bool:
    """Si un texto que otro comando podría correr como código (`watch 'git status'`, el `-e` de perl, una cadena de
    un script) lleva un comando de git: git en posición de comando seguido de un subcomando u opción, en cualquier
    nivel de comillas."""
    if prof > 6:
        return True
    for seg in _segmentos(texto):
        for k, w in enumerate(seg):
            if _es_comando_git(seg, k):
                return True
            if re.search(r"\s|[;&|()`]", w) and _git_en_texto(w, prof + 1):
                return True
    return False
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "mksh", "ash", "busybox", "script"}
_FIND_EXEC = {"-exec", "-execdir", "-ok", "-okdir", "-x", "-X", "--exec", "--exec-batch"}


def _es_git(palabra: str) -> bool:
    """Si una palabra en posición de comando corre git: `git`, `/usr/bin/git` o un comodín que el shell expandiría a
    él (`/usr/bin/g?t`, `g[i]t`, `gi*`, `{git,ls}`); se niega aunque no haya nada que expandir."""
    for alt in _llaves(palabra):
        nombre = Path(alt.rstrip("/")).name
        if nombre == "git" or (re.search(r"[*?\[]", nombre) and fnmatch.fnmatchcase("git", nombre)):
            return True
    return False


def _sustituciones(texto: str) -> list[str]:
    """Lo de adentro de cada `$(…)` y `` `…` `` (sus paréntesis anidados incluidos)."""
    out = []
    for m in re.finditer(r"\$\(|`", texto):
        if m.group() == "`":
            fin = texto.find("`", m.end())
            out.append(texto[m.end():fin if fin != -1 else len(texto)])
            continue
        nivel, i = 1, m.end()
        while i < len(texto) and nivel:
            nivel += {"(": 1, ")": -1}.get(texto[i], 0)
            i += 1
        out.append(texto[m.end():i - (0 if nivel else 1)])
    return out


def _segmentos(texto: str) -> list[list[str]]:
    """Las palabras (ya sin comillas) de cada comando simple, partido por ; & | ( ) y saltos de línea."""
    try:
        lx = shlex.shlex(texto.replace("\n", " ; "), posix=True, punctuation_chars=";&|()")
        lx.whitespace_split = True
        palabras = list(lx)
    except ValueError:
        palabras = re.split(r"\s+|(?=[;&|()])|(?<=[;&|()])", texto.replace("\n", ";"))
    segmentos, actual = [], []
    for w in palabras:
        if w and set(w) <= set(";&|()"):
            segmentos.append(actual)
            actual = []
        elif w:
            actual.append(w)
    return segmentos + [actual]


def _solo_datos(cmd: str) -> bool:
    """Si cada comando simple es de _DATOS (sin sustituciones `$(…)` ni `` ` ``, que corren otra cosa)."""
    if _sustituciones(cmd):
        return False
    for seg in _segmentos(cmd):
        palabras = [w for w in seg if not re.fullmatch(r"[A-Za-z_]\w*=.*", w, re.S) and w not in _PALABRAS_SHELL]
        if palabras and Path(palabras[0]).name not in _DATOS:
            return False
    return True


def ejecuta_git(cmd: str, prof: int = 0) -> bool:
    """Si el comando corre git: la palabra en posición de comando (al inicio o tras ; | & ( && || $( `, tras
    asignaciones `X=1`, palabras del shell como `then`/`do`/`!`, y tras prefijos que corren otro comando: env, time,
    exec, command, xargs, nice, timeout, `uv run`, `find -exec`…), dentro de `bash -c "…"`/`eval`/`<<<`, en
    cualquier lugar de una sustitución `$(…)`, como valor de una asignación o alias (`G=git`), como cadena literal
    de un script (`subprocess.run(['git', …])`, `os.system("git push")`), o como comando de git (git y un subcomando)
    entre los argumentos de cualquier comando que no sea de _DATOS (`flock l git push`, `watch 'git status'`,
    `perl -e 'system "ls; git push"'`). Nombrar git como argumento (`grep -rn git src`, `ls src/git/`,
    `pytest -k "git or x"`, `jq 'select(.name=="git")'`) no cuenta."""
    if prof > 6:
        return True                                        # anidado de más: mejor negar
    # La cadena literal de un script (`['git', …]`, `("git push")`) solo cuenta si algún comando puede correr código:
    # en `grep -rn "\['git'" src` o `jq 'select(.name=="git")'` es un patrón o un filtro.
    if (re.search(r"[\[(,={$]\s*['\"]\s*(\S*/)?" + _GIT, cmd) and not _solo_datos(cmd)) or \
            re.search(r"\$\{[^}]*git(?![\w.-])", cmd):
        return True
    if any(re.search(_GIT, s) for s in _sustituciones(cmd)):
        return True
    for seg in _segmentos(cmd):
        if any(re.fullmatch(r"[A-Za-z_][\w-]*=\s*(\S*/)?git(\s.*)?", w, re.S) for w in seg):
            return True                                    # G=git, alias g=git, X="git push"
        if _git_en_segmento(seg, prof):
            return True
    return False


def _git_en_segmento(seg: list[str], prof: int) -> bool:
    i = 0
    while i < len(seg):
        w = seg[i]
        if w in _PALABRAS_SHELL or re.fullmatch(r"[A-Za-z_]\w*(\[[^]]*\])?\+?=.*", w, re.S):
            i += 1
            continue
        if w.startswith("<<<"):                            # here-string suelto: `<<< "git push"` como entrada
            return ejecuta_git(w[3:] or (seg[i + 1] if i + 1 < len(seg) else ""), prof + 1)
        if _es_git(w):
            return True
        if re.search(r"\s|[;&|()`]", w) and _git_en_texto(w, prof + 1):
            return True                                    # watch 'git status': el comando llega como un texto
        nombre = Path(w).name
        resto = seg[i + 1:]
        if "<<<" in resto:                                 # bash <<< "git push"
            k = resto.index("<<<")
            if k + 1 < len(resto) and nombre in _SHELLS | {"eval"} and ejecuta_git(resto[k + 1], prof + 1):
                return True
        if nombre in _SHELLS:                              # bash -c "…", sh -lc '…', script -qc "…"
            k = next((k for k, a in enumerate(resto) if re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", a)), None)
            return k is not None and k + 1 < len(resto) and ejecuta_git(resto[k + 1], prof + 1)
        if nombre == "eval":
            return ejecuta_git(" ".join(resto), prof + 1)
        if nombre in ("find", "fd", "fdfind"):
            for k, a in enumerate(resto):
                if a in _FIND_EXEC and _git_en_segmento(resto[k + 1:], prof):
                    return True
            return False
        sub = (nombre, resto[0]) if resto else None
        if sub in _SUBPREFIJOS:
            valores, i = _SUBPREFIJOS[sub], i + 2
        elif nombre in _PREFIJOS:
            valores, i = _PREFIJOS[nombre], i + 1
        elif nombre in _DATOS:
            return False
        else:
            # Cualquier otro comando puede correr lo que recibe (flock l git push, chrt 0 git push, perl -e '…'):
            # un comando de git entre sus argumentos, sueltos o dentro de un texto, se niega.
            return any(_es_comando_git(resto, k) or (re.search(r"\s|[;&|()`]", a) and _git_en_texto(a, prof + 1))
                       for k, a in enumerate(resto))
        # Opciones del prefijo (y el valor de las que lo toman), luego `timeout 5`/`nice 10`: un número o duración.
        while i < len(seg) and seg[i].startswith("-") and seg[i] != "-":
            if nombre == "env" and seg[i] in ("-S", "--split-string") and i + 1 < len(seg):
                return ejecuta_git(seg[i + 1], prof + 1)   # env -S "git push"
            if nombre == "env" and (m := re.fullmatch(r"(?:-S|--split-string=)(.+)", seg[i], re.S)):
                return ejecuta_git(m.group(1), prof + 1)   # env -S'git push', pegado
            if seg[i] == "--":
                i += 1
                break
            i += 2 if seg[i] in valores and "=" not in seg[i] else 1
        if nombre == "timeout" and i < len(seg) and re.fullmatch(r"[\d.]+[smhd]?", seg[i]):
            i += 1
    return False


# --- Ofuscación barata: lista negra contra errores y trucos de una línea, no un sandbox (la frontera es Docker). ---

_INTERPRETES = re.compile(r"(?:(?:ba|z|da|k|mk|a)?sh|python[\d.]*|pypy[\d.]*|perl|ruby|node|nodejs|bun|deno|php|"
                          r"lua|tclsh|osascript)")
# El código en línea de cada intérprete (`python -c`, `perl -e`): con él, lo que llega por la tubería son datos.
_CODIGO_EN_LINEA = {"sh": "c", "python": "c", "pypy": "c", "php": "r"}
_DNS = {"dig", "nslookup", "host", "drill", "delv", "kdig"}
_VUELCA_ENV = "leer secretos del entorno"


def _sin_heredocs(cmd: str) -> str:
    """El comando sin el cuerpo de sus heredocs (`cat > f.py <<'EOF' … EOF` es texto, no comandos), salvo los que van
    a un shell o a eval (`bash <<EOF`), cuyo cuerpo sí se corre. Lee el texto como bash: un `<<` entre comillas, en
    un comentario, en `<<<` o en aritmética (`$((1<<2))`) no abre un heredoc, y lo que sigue se revisa."""
    out, pendientes, i, n = [], [], 0, len(cmd)
    comillas, aritmetica = "", 0
    while i < n:
        c = cmd[i]
        if c == "\n" and not comillas and not aritmetica and pendientes:
            out.append(c)
            i += 1
            for delim in pendientes:                        # cada cuerpo, en orden, hasta su delimitador
                while i < n:
                    fin = cmd.find("\n", i)
                    fin = n if fin < 0 else fin
                    linea, i = cmd[i:fin], fin + 1
                    if linea.strip() == delim:
                        break
            pendientes = []
            continue
        if c == "\\" and comillas != "'":
            out.append(cmd[i:i + 2])
            i += 2
            continue
        if comillas:
            if c == comillas:
                comillas = ""
        elif aritmetica:
            aritmetica += {"(": 1, ")": -1}.get(c, 0)
        elif c in "'\"":
            comillas = c
        elif cmd.startswith("((", i):
            aritmetica = 2
            out.append("((")
            i += 2
            continue
        elif c == "#" and (i == 0 or cmd[i - 1] in " \t\n;&|()"):
            fin = cmd.find("\n", i)
            i = n if fin < 0 else fin                        # el comentario no cuenta; su salto de línea sí
            continue
        elif cmd.startswith("<<<", i):
            out.append("<<<")
            i += 3
            continue
        elif cmd.startswith("<<", i):
            m = re.match(r"<<-?[ \t]*((?:[^\s;&|<>()'\"\\]|'[^']*'|\"[^\"]*\"|\\.)+)", cmd[i:])
            if m:
                inicio = cmd.rfind("\n", 0, i) + 1
                delim = re.sub(r"['\"\\]", "", m.group(1))
                if not re.search(r"(?<![\w.-])((ba|z|da|k|mk|a)?sh|eval|source)(?![\w.-])", cmd[inicio:i]):
                    pendientes.append(delim)
                out.append(m.group())
                i += m.end()
                continue
        out.append(c)
        i += 1
    return "".join(out)


def _comandos(cmd: str, prof: int = 0):
    """Cada palabra en posición de comando y sus argumentos: (palabra, args). Como `_git_en_segmento`, entra en
    `$(…)`, `bash -c "…"`, eval, `<<<`, `find -exec`, `{ …; }` y los prefijos que corren otro comando (exec, time,
    command, env, xargs, `uv run`…); cada prefijo también sale como comando (para ver un `exec env` solo)."""
    if prof > 6:
        yield "eval", []                                    # anidado de más: que se niegue
        return
    for sub in _sustituciones(cmd):
        yield from _comandos(sub, prof + 1)
    for seg in _segmentos(cmd):
        yield from _comandos_segmento(seg, prof)


def _comandos_segmento(seg: list[str], prof: int):
    i = 0
    while i < len(seg):
        w = seg[i]
        if w in _PALABRAS_SHELL or w == "$" or re.fullmatch(r"[A-Za-z_]\w*(\[[^]]*\])?\+?=.*", w, re.S):
            i += 1                                          # `$` solo: un `$(…)`, que ya se revisa adentro
            continue
        if w.startswith("<<<"):
            yield from _comandos(w[3:] or (seg[i + 1] if i + 1 < len(seg) else ""), prof + 1)
            return
        resto = seg[i + 1:]
        yield w, resto
        nombre = Path(w).name
        if "<<<" in resto and nombre in _SHELLS | {"eval"}:
            k = resto.index("<<<")
            if k + 1 < len(resto):
                yield from _comandos(resto[k + 1], prof + 1)
        if nombre in _SHELLS:
            k = next((k for k, a in enumerate(resto) if re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", a)), None)
            if k is not None and k + 1 < len(resto):
                yield from _comandos(resto[k + 1], prof + 1)
            return
        if nombre == "eval":
            yield from _comandos(" ".join(resto), prof + 1)
            return
        if nombre in ("find", "fd", "fdfind"):
            for k, a in enumerate(resto):
                if a in _FIND_EXEC:
                    yield from _comandos_segmento(resto[k + 1:], prof)
            return
        sub = (nombre, resto[0]) if resto else None
        if sub in _SUBPREFIJOS:
            valores, i = _SUBPREFIJOS[sub], i + 2
        elif nombre in _PREFIJOS:
            valores, i = _PREFIJOS[nombre], i + 1
        else:
            return
        while i < len(seg) and seg[i].startswith("-") and seg[i] != "-":
            if nombre == "env" and seg[i] in ("-S", "--split-string") and i + 1 < len(seg):
                yield from _comandos(seg[i + 1], prof + 1)
                return
            if seg[i] == "--":
                i += 1
                break
            i += 2 if seg[i] in valores and "=" not in seg[i] else 1
        if nombre == "timeout" and i < len(seg) and re.fullmatch(r"[\d.]+[smhd]?", seg[i]):
            i += 1


def _vuelca_entorno(nombre: str, args: list[str]) -> bool:
    """Si un comando, ya en posición de comando, lista el entorno: `env`/`printenv` sin comando detrás, `set` solo,
    `export`/`export -p`, `declare`/`typeset` sin nombres (`declare -px`)."""
    if nombre == "printenv":
        return True
    if nombre == "env":
        j = 0
        while j < len(args) and (args[j].startswith("-") or "=" in args[j]):
            j += 2 if args[j] in _PREFIJOS["env"] else 1
        return j >= len(args)
    if nombre == "set":
        return not args
    if nombre in ("export", "declare", "typeset", "local", "readonly"):
        return all(a.startswith("-") for a in args)
    return False


def _fuera_o_dudoso(ruta: str, raiz: Path, cwd: Path | None = None) -> bool:
    """Si `source X` lee algo que no es un archivo del proyecto: fuera de él, /dev/stdin, `<(…)` o con variables.
    `cwd`: la carpeta a la que llevó un `cd` anterior del mismo comando (`cd sub && source ../.venv/bin/activate`).
    Como un `cd` en una subshell o una tubería no cambia el cwd, también se niega si desde la raíz la ruta cae
    fuera y existe."""
    if not ruta or re.search(r"[$<>`]", ruta):
        return True
    try:
        raiz_real = raiz.resolve()
        if not _resolver(ruta, cwd or raiz).is_relative_to(raiz_real):
            return True
        return cwd is not None and _rel(ruta, raiz) is None and _existe(ruta, raiz)
    except (OSError, RuntimeError, ValueError):
        return True


def _tuberia_a_interprete(cmd: str) -> bool:
    """`… | sh`, `| bash -s`, `| python3 -`, `| perl`: el intérprete lee el programa de la tubería. Con un script
    del proyecto (`| python3 x.py`), un módulo (`| python3 -m json.tool`) o código en línea (`| python3 -c …`), lo
    que llega son datos."""
    for m in re.finditer(r"\|&?\s*((?:(?:env|exec|command|time|nohup|nice|stdbuf)(?:\s+-\S+)*\s+)*)(\S*/)?("
                         + _INTERPRETES.pattern + r")(?![\w.-])([^;&|)\n]*)", cmd):
        nombre, args = m.group(3), m.group(4).split()
        base = re.sub(r"[\d.]+$", "", nombre)
        letra = _CODIGO_EN_LINEA.get("sh" if base in _SHELLS else base, "e")
        if any(re.fullmatch(rf"-[a-zA-Z]*{letra}[a-zA-Z]*|--(command|eval)(=.*)?", a) for a in args):
            continue
        if base in _SHELLS and any(re.fullmatch(r"-[a-zA-Z]*s[a-zA-Z]*", a) for a in args):
            return True
        if any(not a.startswith("-") for a in args):
            continue
        return True
    return False


_DECODIFICA = re.compile(r"(?<![\w.-])(base64|base32|basenc)(?![\w.-])[^|;&\n]*\s(-d|-D|--decode)(?![\w-])|"
                         r"(?<![\w.-])xxd(?![\w.-])[^|;&\n]*\s-r|"
                         r"(?<![\w.-])openssl(?![\w.-])[^|;&\n]*\b(base64|enc)\b[^|;&\n]*\s-d(?![\w-])")
_EJECUTA = re.compile(r"\$\(|`|(?<![\w.-])(eval|source)(?![\w.-])|(^|[;&|(\s])\.\s|<<<|<\(|"
                      r"(?<![\w.-])((ba|z|da|k|mk|a)?sh|script|busybox)(?![\w.-])")
# Volcar el entorno desde un lenguaje: awk ENVIRON, perl %ENV, ruby ENV, os.environ, process.env, Deno/Bun.env.
# Leer una variable con nombre literal (ENVIRON["HOME"], os.environ["HOME"], ENV.fetch("PATH")) sí pasa.
_LIT = r"""\s*(?:'[\w.-]*'|"[\w.-]*")\s*"""
_AWK = re.compile(r"(?<![\w.-])[gmn]?awk(?![\w.-])")
_ENVIRON_AWK = re.compile(r"(?-i:\bENVIRON\b)(?!\s*\[\s*\"[\w.-]*\"\s*\])")
_ENTORNO_EN_CODIGO = [
    re.compile(r"%ENV\b|(?-i:\$ENV)\s*\{(?!\s*['\"]?[\w.-]*['\"]?\s*\})"),                   # perl
    re.compile(r"process\s*\.\s*env\b(?!\s*\.\s*[A-Za-z_]\w*|\s*\[" + _LIT + r"\])"),   # node
    re.compile(r"(?<![\w$.])process\s*\["),                                           # process["env"]
    re.compile(r"(?<![\w$])(Deno|Bun)\s*\.\s*env\b(?!\s*\.\s*get\s*\(" + _LIT + r"\))"),
]
_PYTHON = re.compile(r"(?<![\w.-])(python[\d.]*|pypy[\d.]*|ipython)(?![\w-])")
# Python: tras quitar las lecturas con nombre literal (`os.environ['HOME']`, `environ.get("X")`) y un `from os import
# environ` sin alias, cualquier otro uso de environ/environb (`.environ`, `print(environ)`, `e=environ;`), un
# getattr(os, …) que no sea un literal ajeno, vars(os) u os.__dict__ vuelca el entorno o arma el nombre.
_ENVIRON_PY = re.compile(r"\.\s*environb?\b|\benvironb?\b\s*(?:[.\[)\],};=\n]|\s+as\b)|"
                         r"\bgetattr\s*\(\s*os\s*,(?!\s*(['\"])(?!environ)\w*\1\s*[,)])|"
                         r"\bvars\s*\(\s*os\s*\)|\bos\s*\.\s*__dict__")
_ENVIRON_LITERAL = re.compile(r"environb?\s*(\[" + _LIT + r"\]|\.\s*(get|setdefault|pop)\s*\("
                              + _LIT + r"[,)])")
_IMPORT_ENVIRON = re.compile(r"\bfrom\s+os\s+import\s+environb?\b(?!\s*(,|as\b))")
_GETENV_NO_LITERAL = re.compile(r"getenv\s*\((?!" + _LIT + r"[,)])")
_PHP = re.compile(r"(?<![\w.-])php[\d.]*(?![\w.-])")
_ENV_PHP = re.compile(r"(?-i:\$_(ENV|SERVER))\b(?!\s*\[" + _LIT + r"\])")
_RUBY = re.compile(r"(?<![\w.-])(ruby|irb|jruby|erb)(?![\w.-])")
_ENV_RUBY = re.compile(r"(?-i:(?<![\w$.%])ENV\b)(?!\s*\[" + _LIT + r"\]|\s*\.\s*(fetch|key\?|"
                       r"has_key\?|include\?)\s*\(?" + _LIT + r"[,)]?)")


def _entorno_en_codigo(cmd: str) -> bool:
    """Si un script en línea vuelca el entorno entero o lee una variable con nombre armado (`'AN'+'THROPIC…'`)."""
    if any(p.search(cmd) for p in _ENTORNO_EN_CODIGO) or (_AWK.search(cmd) and _ENVIRON_AWK.search(cmd)):
        return True
    if _PYTHON.search(cmd):
        sin_literales = _IMPORT_ENVIRON.sub("", _ENVIRON_LITERAL.sub("", cmd))
        if _ENVIRON_PY.search(sin_literales) or _GETENV_NO_LITERAL.search(cmd):
            return True
    if _PHP.search(cmd) and (_ENV_PHP.search(cmd) or _GETENV_NO_LITERAL.search(cmd)):
        return True
    return bool(_RUBY.search(cmd) and _ENV_RUBY.search(cmd))


def _proc_environ(cmd: str) -> bool:
    """`/proc/<pid>/environ` (también de un hilo, `task/N/environ`) tras normalizar la ruta (`/proc/self/../self`,
    `/proc//1/`), con comodines (`/proc/*/env*`, `/pro?/`, `/[p]roc/`), llaves (`/{proc,x}/`) o comillas
    (`/pr''oc/`), o un `environ` relativo en un comando que nombra /proc."""
    try:
        palabras = shlex.split(cmd, posix=True)
    except ValueError:
        palabras = cmd.split()
    # El texto tal cual y cada palabra como la ve bash: sin comillas ni `\\` y con las llaves expandidas.
    textos = [cmd] + [x for w in palabras for x in (_llaves(w) if w.count("{") <= 6 else [w])]
    nombra_proc = False
    for texto in textos:
        for m in re.finditer(r"/[^\s'\"`;|&<>()]*", texto):
            ruta = os.path.normpath("/" + m.group().lstrip("/"))
            primera = ruta.split("/")[1]
            if not primera or not fnmatch.fnmatchcase("proc", primera):
                continue
            nombra_proc = True
            ruta = "/proc" + ruta[len(primera) + 1:]
            for ejemplo in ("/proc/self/environ", "/proc/1/environ", "/proc/self/task/1/environ"):
                if ruta == ejemplo or (re.search(r"[*?\[]", ruta) and fnmatch.fnmatchcase(ejemplo, ruta)):
                    return True
            if re.fullmatch(r"/proc/[^/]+(/task/[^/]+)?/environ", ruta):
                return True
    return nombra_proc and bool(re.search(r"(?<![\w.-])environ(?![\w.-])", cmd))


# Variables estándar que solo dan la carpeta de una ruta literal (`"$VIRTUAL_ENV/bin/pytest"`): el nombre del
# comando sigue escrito tal cual y lo revisan las demás reglas (git, fuera del proyecto…).
_VARS_RUTA = ("VIRTUAL_ENV", "HOME", "PWD")


def _ruta_de_entorno(w: str, cmd: str) -> bool:
    """Si la palabra es `$VAR/…` o `${VAR}/…` con VAR de _VARS_RUTA, el resto literal, y el comando no asigna VAR
    (`VIRTUAL_ENV=/usr/bin; $VIRTUAL_ENV/git`): cualquier mención de VAR que no sea `$VAR`/`${VAR}` lo impide."""
    m = re.fullmatch(r"\$(\{(\w+)\}|(\w+))/[^$`'\"\\{}*?\[]*", w)
    var = m and (m.group(2) or m.group(3))
    if var not in _VARS_RUTA:
        return False
    return not re.search(rf"(?<![$\w{{]){var}(?!\w)", cmd)


def ofuscado(cmd: str, raiz: Path) -> str | None:
    """Motivo si el comando usa un truco barato para esconder lo que corre o para volcar el entorno. Es una lista
    negra contra errores y ofuscación de una línea, no un sandbox: contra un agente decidido, la frontera es Docker."""
    if _proc_environ(cmd) or _entorno_en_codigo(cmd):
        return _VUELCA_ENV
    if _DECODIFICA.search(cmd) and (_EJECUTA.search(cmd) or _tuberia_a_interprete(cmd)) or \
            re.search(r"\b(exec|eval)\s*\(.*b64decode|b64decode.*\b(exec|eval)\s*\(", cmd, re.S):
        return "decodificar (base64, xxd -r…) y ejecutar lo decodificado: escribe el comando tal cual"
    if _tuberia_a_interprete(_sin_heredocs(cmd)):
        return "pasar un programa por una tubería a un intérprete (| sh, | python3 -): usa un archivo del proyecto"
    cwd = None                                              # tras un `cd` del mismo comando
    for w, args in _comandos(_sin_heredocs(cmd)):
        nombre = Path(w).name or w                          # Path(".").name es ""
        if nombre in ("cd", "pushd"):
            destinos = [a for a in args if not re.fullmatch(r"-[LPe@]+|--", a)]
            if destinos and not re.search(r"[$`*?\[{~]", destinos[0]):
                cwd = Path(os.path.normpath((cwd or raiz) / destinos[0]))
        if re.search(r"\$[{\w'\"@*#?!$-]", w) and not _ruta_de_entorno(w, cmd):
            return f"comando armado con variables o $'…' ({w}): escribe el nombre del comando tal cual"
        if nombre == "eval":
            return "eval: escribe el comando directamente"
        if nombre in ("source", ".") and _fuera_o_dudoso(args[0] if args else "", raiz, cwd):
            return f"source de algo que no es un archivo del proyecto ({' '.join(args[:1]) or 'nada'})"
        if nombre in _DNS:
            return f"consultas DNS ({nombre}): pueden sacar datos por un túnel DNS"
        if _vuelca_entorno(nombre, args):
            return _VUELCA_ENV
    return None


_VAR_SECRETA = re.compile(r"\$\{?[A-Z0-9_]*(TOKEN|KEY|SECRET|PASSWORD|CREDENTIAL)[A-Z0-9_]*")
# Comandos que corren como shell o expanden el texto que reciben: ahí `'…$API_KEY…'` sí se expande (`bash -c`,
# eval, `env -S`, `<<<`, una tubería a un shell, envsubst, `os.path.expandvars`).
_CORRE_TEXTO = re.compile(r"(?<![\w.-])((ba|z|da|k|mk|a)?sh|script|busybox)\s+(-\S+\s+)*-[a-zA-Z]*c|"
                          r"(?<![\w.-])eval(?![\w.-])|(?<![\w.-])env\s+(-\S+\s+)*(-S|--split-string)|<<<|"
                          r"\|&?\s*(\S*/)?((ba|z|da|k|mk|a)?sh|busybox)(?![\w.-])|(?<![\w.-])envsubst(?![\w.-])|"
                          r"expandvars")


def _sin_comillas_simples(cmd: str) -> str:
    """El comando sin lo que va entre comillas simples (ahí el shell no expande `$X`; `awk '{print $KEY}'`)."""
    out, i, doble = [], 0, False
    while i < len(cmd):
        c = cmd[i]
        if c == "\\":
            out.append(cmd[i:i + 2])
            i += 2
            continue
        if c == '"':
            doble = not doble
        elif c == "'" and not doble:
            fin = cmd.find("'", i + 1)
            i = len(cmd) if fin == -1 else fin + 1
            out.append(" ")
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _variable_secreta(cmd: str) -> bool:
    """Si el comando expande una variable de entorno con credenciales: `$API_KEY`, `${GH_TOKEN}`. Solo nombres en
    MAYÚSCULAS (`$key` de un `for` o `$monkey` no) y fuera de comillas simples, salvo que el texto lo corra o lo
    expanda otro (`bash -c '…'`, `eval`, `<<<`, `| bash`, `envsubst`, `expandvars`)."""
    return bool(_VAR_SECRETA.search(cmd if _CORRE_TEXTO.search(cmd) else _sin_comillas_simples(cmd)))


_JQS = {"jq", "yq", "gojq", "jaq", "xq"}
# Comandos que solo leen los archivos que nombran (sin opciones que escriban, como `sort -o` o `sed -i`).
_LECTORES = {"cat", "head", "tail", "less", "more", "bat", "batcat", "grep", "egrep", "fgrep", "rg", "ag", "ack",
             "diff", "cmp", "wc", "file", "stat", "ls", "jq", "yq", "gojq", "nl", "md5sum", "sha1sum", "sha256sum",
             "strings", "echo", "printf", "test", "["}
_JQ_VALOR = {"--arg": 2, "--argjson": 2, "--slurpfile": 2, "--rawfile": 2, "--indent": 1, "-L": 1, "--tab": 0}


def _filtros_jq(cmd: str) -> list[str]:
    """El filtro de cada jq/yq (`jq '.key' package.json` → `.key`): es una expresión, no una ruta. Con `-f`/`--from-file`
    el primer argumento ya es un archivo, así que no se cuenta."""
    out = []
    for seg in _segmentos(cmd):
        i = next((k for k, w in enumerate(seg) if Path(w).name in _JQS), None)
        if i is None:
            continue
        j, args = 0, seg[i + 1:]
        while j < len(args):
            a = args[j]
            if a in ("-f", "--from-file") or re.fullmatch(r"-[a-zA-Z]*f[a-zA-Z]*", a):
                break
            if a.startswith("-") and a != "-":
                j += 1 + _JQ_VALOR.get(a, 0)
                continue
            out.append(a)
            break
    return out


BORRADO_FUERA = "borrado recursivo fuera del proyecto"


def _temporales() -> list[Path]:
    """Donde un borrado recursivo fuera del proyecto sí vale: /tmp, /var/tmp y el TMPDIR (si no es tu $HOME)."""
    casa, out = Path.home().resolve(), [Path("/tmp").resolve(), Path("/var/tmp").resolve()]
    tmp = os.environ.get("TMPDIR")
    if tmp and Path(tmp).is_absolute() and Path(tmp).resolve() != Path("/") and \
            not casa.is_relative_to(Path(tmp).resolve()):
        out.append(Path(tmp).resolve())
    return out


def _rm_recursivo_fuera(cmd: str, raiz: Path) -> bool:
    """Si un `rm` recursivo (-r, -R, -fr, --recursive, la opción antes o después) borra algo que no cuelga del
    proyecto: por la ruta normalizada, no por cómo empieza (`./..`, `src/../..`, `/*`, `/home`), o con una variable
    que no se puede revisar (`$DIR`). La carpeta que se borra cuenta por su nombre (un symlink se borra, no se sigue);
    lo de dentro de /tmp y /var/tmp sí se puede limpiar, salvo una carpeta que contenga al proyecto."""
    raiz_real = raiz.resolve()
    for w, args in _comandos(_sin_heredocs(_variables(cmd, raiz))):
        if Path(w).name != "rm":
            continue
        opciones = args[:args.index("--")] if "--" in args else args
        if not any(re.fullmatch(r"-[a-zA-Z]*[rR][a-zA-Z]*|--recursive", a) for a in opciones):
            continue
        sueltos = [a for a in opciones if not a.startswith("-") or a == "-"] + \
            (args[args.index("--") + 1:] if "--" in args else [])
        for t in sueltos:
            if re.search(r"[$`]", t):
                return True
            for x in ([_prefijo_fijo(t)] + _expandir(t, raiz)) if re.search(r"[*?\[]", t) else [t]:
                try:
                    p = Path(x).expanduser()
                except RuntimeError:                       # `~nadie`: literal, relativo al proyecto
                    continue
                normal = Path(os.path.normpath(p if p.is_absolute() else raiz / p))
                real = normal.parent.resolve() / normal.name if normal.name else normal
                if raiz_real.is_relative_to(real):           # el proyecto o una carpeta que lo contiene
                    if real != raiz_real:
                        return True
                    continue
                if not real.is_relative_to(raiz_real) and not any(real.is_relative_to(d) and real != d
                                                                  for d in _temporales()):
                    return True
    return False


def comando_bloqueado(cmd: str, raiz: Path, prohibidas: list[str], solo_lectura: list[str] = (),
                      principal: Path | None = None) -> str | None:
    """Motivo para negar un comando de Bash. Desde Bash no se distingue leer de escribir, así que una ruta de
    `solo_lectura` tampoco se puede nombrar (para leerla está Read). `principal`: el checkout principal cuando `raiz`
    es un worktree dentro de él; nombrar una ruta suya que no sea del worktree se niega (un `sed -i` o un `>` ahí
    ensucia el checkout que loopeable integra, y su .claude/ queda sin la protección de solo lectura)."""
    for patron, motivo in COMANDOS_PROHIBIDOS:
        if re.search(patron, cmd, re.I):
            return motivo
    if _rm_recursivo_fuera(cmd, raiz):
        return BORRADO_FUERA
    if ejecuta_git(cmd):
        return GIT
    if motivo := ofuscado(cmd, raiz):
        return motivo
    if _variable_secreta(cmd):
        return "leer secretos del entorno"
    try:
        palabras = shlex.split(cmd, posix=True)
    except ValueError:
        palabras = cmd.split()
    previa, expandibles, filtros = "", _sin_comillas(cmd), _filtros_jq(cmd)
    # Desde Bash una plantilla de .env solo se puede leer: con lectores (cat, head, grep…) y sin redirigir a ella.
    # `echo X > .env.example`, `sed -i … .env.example` o `cp x .env.example` la escriben.
    solo_lee = all(Path(w).name in _LECTORES for w, _ in _comandos(_sin_heredocs(cmd)))
    for w in palabras:                       # tocar archivos prohibidos desde Bash (cat .env, > .env, cp key …)
        # Cada trozo entre = y < > & (--env-file=.env, 2>secrets). Uno sin / ni . (id_ed25519, secrets) solo cuenta
        # si existe en el proyecto o es el destino de una redirección: así un patrón (`grep -rn token src`) no cuenta.
        destino = bool(re.fullmatch(r"\d*(>>?|>\||&>>?|<)", previa)) or bool(re.match(r"\d*[<>&]", w))
        # El valor de --exclude/--exclude-dir (pegado o en la palabra siguiente) filtra, no nombra: es justo lo que
        # pide el mensaje de busqueda_recursiva_prohibida; si no alcanza a excluir, esa revisión lo niega igual.
        # Lo que siga pegado tras < > & (--exclude=x>secrets) sí se revisa.
        filtro = r"[^<>&]*" if previa in ("--exclude", "--exclude-dir") else r"(--exclude(-dir)?=[^<>&]*)?"
        previa = w
        if w in filtros and not destino:     # `jq '.key' x`: el filtro es una expresión, no un archivo
            filtros.remove(w)                # una vez por filtro: el mismo texto en otro comando sí se revisa
            continue
        for t in (t for t in re.split(r"[=<>&]", re.sub(rf"^{filtro}", "", w)) if t):
            con_ruta = "/" in t or "." in t or t.startswith("~") or destino
            if re.search(r"[*?\[]", t):
                if w.startswith("-"):        # comodín como valor de una opción (--exclude='*.pem'): filtra, no nombra
                    continue
                if glob_prohibido(t, prohibidas):
                    return f"el comando alcanza una ruta prohibida ({w})"
                if w in expandibles:         # `cat config/*`: lo que el shell pondría en su lugar
                    for x in _expandir(t, raiz):
                        if x != t and not os.path.isdir(x) and _coincide(x, raiz, prohibidas):
                            return f"el comando toca una ruta prohibida ({w} → {_rel(x, raiz) or x})"
            ruta = _variables(t, raiz)
            if not (con_ruta or _existe(ruta, raiz)):
                continue
            if ruta_bloqueada(ruta, raiz, [], prohibidas, escribir=False, plantillas=solo_lee and not destino):
                return f"el comando toca una ruta prohibida ({w})"
            if patron := _coincide(ruta, raiz, solo_lectura, fuera=False):
                return f"el comando toca una ruta de solo lectura ({w}, {patron}): cámbiala con Edit si se puede"
        if principal is not None:
            # Cada trozo entre redirecciones (hi>/r/x, &>/r/x, >|/r/x, cat<<EOF>/r/x) y tras = (--salida=/r/x).
            for t in (t for t in re.split(r"[<>|&]+", w) if t):
                for ruta in [t] + ([t.split("=", 1)[1]] if "=" in t else []):
                    ruta = _variables(ruta, raiz)
                    if ("/" in ruta or ruta.startswith((".", "~"))) and _rel(ruta, raiz) is None \
                            and _rel(str(_resolver(ruta, raiz)), principal) is not None:
                        return (f"el comando toca la carpeta principal del repo, no tu worktree ({w}): "
                                f"usa rutas relativas a {raiz}")
    if principal is not None and (t := _nombra_principal(cmd, raiz, principal)):
        return f"el comando toca la carpeta principal del repo, no tu worktree ({t}): usa rutas relativas a {raiz}"
    if motivo := _fuera_del_proyecto(cmd, raiz):
        return motivo
    return busqueda_recursiva_prohibida(cmd, raiz, prohibidas)


# Fuera del proyecto, Bash solo nombra lo del sistema que hace falta para correr pruebas y herramientas: binarios y
# librerías, /etc sin sus secretos, /proc y /dev, y los temporales. Lo demás de fuera (tu $HOME, otros proyectos) se
# niega, exista o no el archivo.
SISTEMA = ["/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/opt", "/etc", "/sys", "/tmp",
           "/var/tmp", "/nix/store", "/snap"]
# Los intérpretes y herramientas que instalan uv, pip, cargo, rustup, nvm, bun, pyenv y go en tu $HOME: son tuyos y se
# pueden escribir, así que solo pasan como el comando que se corre (`~/.local/bin/uv run pytest`), nunca como argumento
# o destino (`cp x ~/.local/bin/pytest`, `> ~/.cargo/bin/cargo`): eso dejaría un binario cambiado fuera del worktree.
EJECUTABLES_USUARIO = ["~/.local/bin", "~/.local/share/uv", "~/.cargo/bin", "~/.rustup", "~/.nvm", "~/.bun/bin",
                       "~/.pyenv", "~/go/bin"]
# Dentro de /etc, lo que guarda secretos (casi todo pide root, pero no siempre).
ETC_SECRETOS = ["/etc/shadow*", "/etc/gshadow*", "/etc/sudoers*", "/etc/ssh/ssh_host_*", "/etc/ssl/private/**",
                "/etc/security/opasswd", "/etc/NetworkManager/system-connections/**", "/etc/wireguard/**"]
# Bajo /proc/self (y /proc/self/task/<tid>), lo que no se nombra: su entorno, su memoria y sus atajos a / o al cwd.
PROC_PROHIBIDOS = ["environ", "mem", "root", "cwd", "map_files"]


def _sistema() -> list[Path]:
    """Las carpetas de SISTEMA ya resueltas, más el TMPDIR de loopeable si no es tu $HOME ni algo encima de él."""
    casa = Path.home().resolve()
    lista = [Path(x).expanduser().resolve() for x in SISTEMA]
    tmp = os.environ.get("TMPDIR")
    if tmp and Path(tmp).is_absolute():
        t = Path(tmp).resolve()
        if t != Path("/") and not casa.is_relative_to(t):
            lista.append(t)
    return lista


def _proc_permitido(normal: str) -> bool:
    """Si una ruta (normalizada, sin resolver) de /proc se puede nombrar: lo que no es de un proceso (`/proc/cpuinfo`,
    `/proc/sys/kernel/osrelease`) y lo de `/proc/self` o `/proc/thread-self`, también por `task/<tid>/`, salvo
    PROC_PROHIBIDOS en cualquier nivel (también con un comodín con letras que los alcance, `r*t`). `/proc/<pid>` no."""
    partes = normal.split("/")[2:]
    if not partes:
        return True
    p0 = partes[0]
    comodin = bool(re.search(r"[*?\[]", p0))
    if p0.isdigit() or (comodin and any(fnmatch.fnmatchcase(x, p0) for x in ("1", "42"))):
        return False
    if p0 not in ("self", "thread-self") and not (comodin and any(fnmatch.fnmatchcase(x, p0)
                                                                  for x in ("self", "thread-self"))):
        return True
    return not any(re.search(r"[a-z]", seg) and fnmatch.fnmatchcase(n, seg) for seg in partes[1:]
                   for n in PROC_PROHIBIDOS)


def _xdg(m: re.Match) -> str:
    """`$XDG_CONFIG_HOME` y sus hermanas → su valor, o el de siempre (`~/.config`): ahí vive ~/.config/gh."""
    defecto = {"CONFIG": "~/.config", "DATA": "~/.local/share", "CACHE": "~/.cache", "STATE": "~/.local/state"}
    return os.environ.get(f"XDG_{m.group(1)}_HOME") or defecto[m.group(1)]


def _palabras_bash(cmd: str, prof: int = 0) -> list[tuple[str, bool]]:
    """Cada palabra del comando con si está en posición de comando. Entra en `$(…)`, `` `…` ``, `bash -c "…"`, `eval`
    y `<<<`, donde el shell vuelve a partir el texto (`bash -c "cat ~/.x"` nombra `~/.x`)."""
    if prof > 6:
        return []
    out = []
    for sub in _sustituciones(cmd):
        out += _palabras_bash(sub, prof + 1)
    for seg in _segmentos(cmd):
        cmds = set()
        for w, resto in _comandos_segmento(seg, prof):
            i = len(seg) - len(resto) - 1
            if 0 <= i < len(seg) and seg[i] == w and seg[i + 1:] == resto:
                cmds.add(i)
        out += [(x, k in cmds) for k, x in enumerate(seg)]
        for k, x in enumerate(seg):
            nombre = Path(x).name
            if x.startswith("<<<"):
                out += _palabras_bash(x[3:] or (seg[k + 1] if k + 1 < len(seg) else ""), prof + 1)
            elif k in cmds and nombre == "eval":
                out += _palabras_bash(" ".join(seg[k + 1:]), prof + 1)
            elif k in cmds and nombre in _SHELLS:
                c = next((j for j in range(k + 1, len(seg)) if re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", seg[j])), None)
                if c is not None and c + 1 < len(seg):
                    out += _palabras_bash(seg[c + 1], prof + 1)
    return out


_SALE_DEL_PROYECTO = ("el comando toca una ruta fuera del proyecto ({}): desde Bash solo se nombran el proyecto y lo "
                      "del sistema (/usr, /etc, /tmp, los intérpretes…); usa rutas relativas")


def _cd_fuera(cmd: str, raiz: Path) -> str | None:
    """Motivo si un `cd`/`pushd` deja el cwd fuera del proyecto: sin destino (`cd` va a tu $HOME), `cd -`, un destino
    con variables o que resuelve afuera. Después, una ruta relativa ya no cuelga del proyecto y no se podría revisar."""
    for w, args in _comandos(_sin_heredocs(cmd)):
        if Path(w).name not in ("cd", "pushd", "chdir"):
            continue
        destinos = [a for a in args if not re.fullmatch(r"-[LPe@]+|--", a)]
        destino = destinos[0] if destinos else ""
        if not destino or destino == "-" or re.search(r"[$`]", destino):
            return (f"cd fuera del proyecto ({' '.join([w] + args[:1])}): el cwd tiene que quedar dentro de "
                    f"{raiz}; usa rutas relativas o un cd a una carpeta del proyecto")
        candidatos = _expandir(destino, raiz) if re.search(r"[*?\[]", destino) else [destino]
        for c in candidatos:
            try:
                fuera = _rel(c, raiz) is None
            except (OSError, RuntimeError, ValueError):
                fuera = True
            if fuera:
                return (f"cd fuera del proyecto ({w} {destino}): el cwd tiene que quedar dentro de {raiz}; usa "
                        f"rutas relativas o un cd a una carpeta del proyecto")
    return None


def _fuera_del_proyecto(cmd: str, raiz: Path) -> str | None:
    """Motivo si una palabra nombra una ruta fuera del proyecto (absoluta, con `~`, `$HOME` o `..`, también pegada a
    una opción, `-C/home/x`) que no es del sistema: desde Bash no se distingue leer de escribir, y ahí afuera están
    ~/.netrc, ~/.config/gh y los .env de otros proyectos. Un comodín (`/h*/u/.x`) se mira por lo que el shell pondría
    en su lugar; una ruta que no existe y cuelga directo de `/` (`grep "/api/v1"`) es texto, no una ruta. También
    niega un `cd` que saque el cwd del proyecto."""
    cmd = re.sub(r"\$\{?XDG_(CONFIG|DATA|CACHE|STATE)_HOME\}?(?!\w)", _xdg, _variables(cmd, raiz))
    if motivo := _cd_fuera(cmd, raiz):
        return motivo
    sistema = usuario = None
    raiz_real = raiz.resolve()

    def sale(t: str, es_comando: bool) -> bool:
        nonlocal sistema, usuario
        try:
            p = Path(t).expanduser()
        except RuntimeError:                # `~nadie`: bash lo deja literal, relativo al proyecto
            return False
        p = p if p.is_absolute() else raiz / p
        normal = Path(os.path.normpath(p))
        if normal.is_relative_to("/dev") or (normal.is_relative_to("/proc") and _proc_permitido(str(normal))):
            return False                    # sin resolver: /proc/self y /dev/stdin llevan al proceso del hook
        try:
            real = p.resolve()
        except (OSError, RuntimeError, ValueError):
            real = normal
        if real.is_relative_to(raiz_real):
            return False
        if sistema is None:
            sistema = _sistema()
            usuario = [Path(x).expanduser().resolve() for x in EJECUTABLES_USUARIO]
        if any(real.is_relative_to(d) for d in sistema + (usuario if es_comando else [])) and \
                not any(_glob_re(x).match(real.as_posix()) for x in ETC_SECRETOS):
            return False
        existente = real
        while not existente.exists() and existente != existente.parent:
            existente = existente.parent
        return real.exists() or existente != Path("/")

    for w, es_comando in _palabras_bash(cmd):
        # Con las llaves expandidas, como bash (`/{home,x}/yo/.netrc` nombra /home/yo/.netrc).
        trozos = [t for x in (_llaves(w) if w.count("{") <= 6 else [w]) for t in re.split(r"[=<>&]", x) if t]
        for t in trozos:
            t = re.sub(r"^-[A-Za-z](?=[/~])", "", t)        # -C/home/x, -o~/salida: el valor va pegado
            if not (t.startswith(("/", "~")) or ".." in t.split("/")):
                continue
            if re.search(r"[*?\[]", t):
                # lo que el shell pondría en su lugar (con o sin dotglob); sin coincidencias, queda literal
                try:
                    hallados = _glob.iglob(os.path.expanduser(t) if t.startswith("~") else
                                           (t if t.startswith("/") else str(raiz / t)), include_hidden=True)
                    for k, x in enumerate(hallados):
                        if k >= 500:                # una lista enorme (/usr/lib/*): basta con las primeras
                            break
                        if sale(x, es_comando and k == 0):
                            return _SALE_DEL_PROYECTO.format(w)
                except (OSError, ValueError, re.error):
                    pass
            if sale(t, es_comando):
                return _SALE_DEL_PROYECTO.format(w)
    return None


def _nombra_principal(cmd: str, raiz: Path, principal: Path) -> str | None:
    """La ruta absoluta del principal en cualquier parte del texto (dentro de comillas, de `python3 -c` o de un
    heredoc), salvo la que sigue con la del worktree. Con frontera de ruta: /repo no atrapa /repo2 ni /x/repo."""
    for p in {str(principal), str(principal.resolve())}:
        wts = {str(raiz), str(raiz.resolve())}
        for m in re.finditer(rf"(?<![\w.~/-]){re.escape(p)}(?![\w.-])", cmd):
            resto = cmd[m.start():]
            if any(re.match(rf"{re.escape(w)}(?![\w.-])", resto) for w in wts):
                continue
            return re.match(r"[^\s'\"]*", resto).group()
    return None


# Solo lectura aunque el loopeable.toml del proyecto reemplace la lista: git, la config de loopeable y lo que el SDK
# carga en cada sesión (.claude/, .mcp.json, CLAUDE.md). Los nombres sin `/` valen en cualquier nivel; para carpetas,
# `*/**/.claude/**` atrapa sub/.claude/settings.json (el SDK lo carga si una sesión corre en sub/) solo dentro del
# proyecto: con `**/` al inicio también miraría la ruta absoluta y un proyecto bajo ~/.claude/ quedaría bloqueado.
# .gitattributes (en cualquier nivel) elige qué filtro, textconv o driver de merge corre git sobre cada archivo.
# `.claude` sin `/` atrapa además la carpeta misma en cualquier nivel del proyecto: un `ln -s cfg .claude` o
# `mv cfg sub/.claude` no la reemplaza por otra que el agente sí puede escribir.
SIEMPRE_SOLO_LECTURA = [".git", ".git/**", "**/.git/**", "loopeable.toml", ".claude", ".claude/**", "*/**/.claude/**",
                        ".mcp.json", "CLAUDE.md", ".gitattributes"]


def decidir(herramienta: str, entrada: dict, raiz: Path, rutas: dict, principal: Path | None = None,
            permitidos: list[str] = ()) -> str | None:
    """Devuelve el motivo para negar, o None si se permite. `principal`: el repo principal si `raiz` es un worktree.
    `permitidos`: los comandos de verificación que se le dieron al agente; uno idéntico (o todos unidos con ` ; `,
    como llegan a {{pruebas}}) pasa aunque nombre git: loopeable ya los corre él mismo, fuera del hook."""
    perm, proh = rutas.get("permitidas", []), rutas.get("prohibidas", [])
    sl = list(rutas.get("solo_lectura", [])) + SIEMPRE_SOLO_LECTURA
    if herramienta in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        return ruta_bloqueada(entrada.get("file_path") or entrada.get("notebook_path") or "", raiz, perm, proh, True, sl)
    if herramienta in ("Read", "Grep", "Glob"):
        # Leer solo dentro del proyecto: fuera están ~/.ssh, api.env y los .env de otros proyectos.
        ruta = entrada.get("file_path") or entrada.get("path") or ""
        if ruta and (motivo := ruta_bloqueada(ruta, raiz, perm, proh, False, fuera=True)):
            return motivo
        for glob in (entrada.get("glob") or "", entrada.get("pattern") or "" if herramienta == "Glob" else ""):
            if not glob:
                continue
            # `**/../../*` deja el prefijo fijo en `.` y el glob sube igual: ningún `..` en el patrón, tampoco tras
            # expandir las llaves (`{..,x}/*`, `.{.,}/*`), que el Glob y el glob de Grep expanden.
            for alt in _llaves(glob):
                if ".." in re.split(r"[/\\]", alt):
                    return f"{glob} usa `..`: escribe el patrón con rutas dentro del proyecto"
                if not alt.startswith("!") and (motivo := glob_prohibido(alt, proh)):
                    return f"{glob} alcanza una ruta prohibida ({motivo})"
                base = Path(ruta).expanduser() / _prefijo_fijo(alt) if ruta else _prefijo_fijo(alt)
                if _rel(str(base), raiz) is None:
                    return f"{glob} está fuera del proyecto"
        if herramienta == "Grep":
            # Grep en una carpeta (o sin path) también lee los archivos prohibidos que no están en .gitignore.
            # Un glob con `!` (`!*.md`) excluye, como `-g '!…'` de rg: todo lo demás se lee.
            glob = entrada.get("glob") or ""
            incluir, excluir = ([], [glob[1:]]) if glob.startswith("!") else ([glob] if glob else [], [])
            if f := prohibido_en_busqueda(ruta or ".", raiz, proh, incluir, excluir, tipo=entrada.get("type")):
                return f"la búsqueda lee un archivo prohibido ({f}): usa glob o type para no incluirlo"
        return None
    if herramienta == "Bash":
        cmd = (entrada.get("command") or "").strip()
        if cmd and permitidos and cmd in {c.strip() for c in permitidos} | {" ; ".join(permitidos)}:
            return None
        return comando_bloqueado(entrada.get("command", ""), raiz, proh, sl, principal)
    return None


def hook(raiz: Path, rutas: dict, al_negar=None, principal: Path | None = None, permitidos: list[str] = ()):
    """Crea el callback PreToolUse para el Agent SDK. `al_negar(herramienta, motivo, quien)`: quien es el tipo de
    subagente que pidió la acción (el SDK manda agent_id/agent_type solo dentro de un subagente) o "" si fue el
    agente principal de la sesión. `principal`: el repo principal cuando `raiz` es un worktree suyo. `permitidos`: los
    comandos de verificación que el agente puede correr tal cual (ver decidir)."""
    async def pre_tool_use(entrada, tool_use_id, contexto):
        # Fail-closed: si el hook falla, el CLI deja pasar la acción sin freno; mejor negarla.
        try:
            motivo = decidir(entrada.get("tool_name", ""), entrada.get("tool_input", {}) or {}, raiz, rutas,
                             principal, list(permitidos))
        except Exception as e:
            motivo = f"no pude evaluar la acción ({type(e).__name__}); se niega por seguridad"
        if not motivo:
            return {}
        if al_negar:
            quien = (entrada.get("agent_type") or "subagente") if entrada.get("agent_id") else ""
            al_negar(entrada.get("tool_name", ""), motivo, quien)
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": f"loopeable lo bloquea: {motivo}"}}
    return pre_tool_use
