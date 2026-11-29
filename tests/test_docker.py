"""Revisa la imagen Docker sin construirla: .dockerignore, instalación desde uv.lock y etiquetas exactas."""

import os
import re
import subprocess
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DOCKERFILE = RAIZ / "docker" / "Dockerfile"
DOCKERIGNORE = RAIZ / ".dockerignore"

EXIGIDAS = [
    ".git", ".venv", ".loopeable", ".env*", "*.pem", "*.key", "__pycache__", ".pytest_cache", "loopeable.toml",
]
NECESARIOS = ["pyproject.toml", "uv.lock", "src", "src/", "docker", "docker/", "README.md", "*.toml", "*.lock", "*.md"]


def _lineas_ignore() -> list[str]:
    return [l.strip() for l in DOCKERIGNORE.read_text().splitlines() if l.strip() and not l.strip().startswith("#")]


def _imagenes() -> list[str]:
    """Las imágenes de cada FROM y COPY --from del Dockerfile."""
    texto = DOCKERFILE.read_text()
    imagenes = re.findall(r"^\s*FROM\s+(?:--platform=\S+\s+)?(\S+)", texto, re.M | re.I)
    imagenes += re.findall(r"COPY\s+--from=(\S+)", texto, re.I)
    return imagenes


def test_dockerignore_excluye_lo_exigido():
    assert DOCKERIGNORE.is_file()
    lineas = _lineas_ignore()
    for entrada in EXIGIDAS:
        assert entrada in lineas, entrada


def test_dockerignore_no_excluye_lo_que_necesita_la_build():
    lineas = _lineas_ignore()
    for archivo in NECESARIOS:
        assert archivo not in lineas, archivo


def test_dockerfile_instala_desde_el_lock():
    texto = DOCKERFILE.read_text()
    assert not re.search(r"pip\s+install[^\n]*/opt/loopeable", texto)
    assert "uv.lock" in texto or "--frozen" in texto
    assert "--frozen" in texto


def test_imagenes_con_etiqueta_exacta():
    imagenes = _imagenes()
    assert len(imagenes) >= 2
    for imagen in imagenes:
        if "@sha256:" in imagen:
            continue
        nombre, _, etiqueta = imagen.rpartition(":")
        assert nombre and "/" not in etiqueta, f"{imagen} sin etiqueta"
        assert etiqueta != "latest", imagen
        assert re.match(r"\d+\.\d+\.\d+", etiqueta), f"{imagen}: la etiqueta necesita versión con parche"


def test_dockerfile_explica_como_fijar_el_digest_sin_inventarlo():
    texto = DOCKERFILE.read_text()
    assert "docker buildx imagetools inspect" in texto
    assert not re.search(r"sha256:[0-9a-f]{64}", texto)


def test_scripts_usan_el_python_del_venv():
    texto = DOCKERFILE.read_text()
    assert "PATH=/opt/venv/bin:$PATH" in texto
    firewall = (RAIZ / "docker" / "firewall.sh").read_text()
    assert "PY=${LOOPEABLE_PYTHON:-/opt/venv/bin/python3}" in firewall and '"$PY" -I -m loopeable.avisos' in firewall


def test_alto_de_systemd_no_deja_el_contenedor_huerfano():
    unidad = (RAIZ / "despliegue" / "loopeable@.service").read_text()
    lineas = {l.split("=", 1)[0]: l.split("=", 1)[1] for l in unidad.splitlines() if l and l[0].isalpha() and "=" in l}
    proyecto = re.search(r"-p (\S+)", lineas["ExecStart"]).group(1)
    filtro = f"label=com.docker.compose.project={proyecto}"
    assert "PARAR" in lineas["ExecStop"] and "docker wait" in lineas["ExecStop"] and filtro in lineas["ExecStop"]
    assert lineas["ExecStopPost"].startswith("-") and "docker stop" in lineas["ExecStopPost"]
    assert filtro in lineas["ExecStopPost"]
    for clave in ("ExecStop", "ExecStopPost"):              # systemd expande `$x`: en la unidad va `$$x`
        assert "$" not in lineas[clave].replace("$$", ""), clave
    assert re.search(r"^\s*init:\s*true", (RAIZ / "docker" / "compose.yml").read_text(), re.M)


FALSOS = {   # binarios falsos: curl solo llega a api.anthropic.com si su IP quedó en el ipset
    "iptables": 'echo "$*" >> "$LOG/iptables"',
    "ip6tables": 'echo "$*" >> "$LOG/ip6"',
    "ipset": '[ "$1" = add ] && echo "$3" >> "$LOG/ipset"; exit 0',
    "dig": 'echo "$3" >> "$LOG/dig"; case " $DIG_FALLA " in *" $3 "*) exit 9;; esac\n'
           'case "$3" in api.anthropic.com) echo 160.79.104.10;;\n'
           '  rotativo.test) echo "10.0.0.$(grep -cx rotativo.test "$LOG/dig")";; *) echo 1.2.3.4;; esac',
    "curl": 'echo "$*" >> "$LOG/curl"; case "$*" in *api.anthropic.com*) grep -qx 160.79.104.10 "$LOG/ipset" 2>/dev/null;; *) exit 7;; esac',
    "jq": 'exit 0',
    # Las esperas largas (la re-resolución) pasan $VUELTAS veces y luego fallan, para que el bucle termine.
    "sleep": '[ "$1" -lt 60 ] && exit 0; echo "$1" >> "$LOG/sleep"\n'
             '[ "$(wc -l < "$LOG/sleep")" -le "${VUELTAS:-0}" ]',
}


def _correr_firewall(tmp_path, dig_falla="", script=RAIZ / "docker" / "firewall.sh", falsos=FALSOS, **extra):
    tmp_path.mkdir()
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for nombre, cuerpo in falsos.items():
        (bin_ / nombre).write_text(f"#!/bin/bash\n{cuerpo}\n")
        (bin_ / nombre).chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "LOG": str(tmp_path), "DIG_FALLA": dig_falla,
           "LOOPEABLE_TOML": "/nada", "LOOPEABLE_DOMINIOS_EXTRA": "", **extra}
    return subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True)


def test_firewall_comprueba_la_api_y_cierra_ipv6(tmp_path):
    bien = _correr_firewall(tmp_path / "bien")
    assert bien.returncode == 0, bien.stderr
    ip6 = (tmp_path / "bien" / "ip6").read_text()
    assert "-P OUTPUT DROP" in ip6 and "-A OUTPUT -o lo -j ACCEPT" in ip6

    mal = _correr_firewall(tmp_path / "mal", dig_falla="api.anthropic.com")    # DNS caído: el ipset sin Anthropic
    assert mal.returncode != 0 and "api.anthropic.com no responde" in mal.stderr
    assert (tmp_path / "mal" / "dig").read_text().split().count("api.anthropic.com") == 3   # reintenta


def test_firewall_sin_ip6tables_no_arranca_con_ipv6_global(tmp_path):
    """Si ip6tables falla, una dirección IPv6 global frena el firewall; solo link-local y loopback no."""
    falso = {**FALSOS, "ip6tables": "exit 1"}
    linklocal = "fe800000000000000000000000000001 02 40 20 80     eth0\n00000000000000000000000000000001 01 80 10 80       lo\n"
    global_ = linklocal + "20010db8000000000000000000000001 02 40 00 80     eth0\n"
    for nombre, texto in (("ll", linklocal), ("global", global_)):
        (tmp_path / f"{nombre}.if_inet6").write_text(texto)
    bien = _correr_firewall(tmp_path / "ll", falsos=falso, LOOPEABLE_IF_INET6=str(tmp_path / "ll.if_inet6"))
    assert bien.returncode == 0, bien.stderr
    mal = _correr_firewall(tmp_path / "global", falsos=falso, LOOPEABLE_IF_INET6=str(tmp_path / "global.if_inet6"))
    assert mal.returncode != 0 and "ip6tables no funciona" in mal.stderr


def test_firewall_re_resuelve_y_solo_agrega(tmp_path):
    """El bucle en segundo plano vuelve a resolver los mismos dominios y suma las IP nuevas sin vaciar reglas."""
    r = _correr_firewall(tmp_path / "f", LOOPEABLE_DOMINIOS_EXTRA="rotativo.test", LOOPEABLE_FIREWALL_REFRESCO="30",
                         VUELTAS="2")     # la salida espera al bucle: termina cuando falla la tercera espera
    assert r.returncode == 0, r.stderr
    assert "cada 30 min" in r.stdout
    log = tmp_path / "f"
    assert (log / "sleep").read_text().split() == ["1800"] * 3
    assert (log / "dig").read_text().split().count("rotativo.test") == 3
    ipset = (log / "ipset").read_text().split()
    assert {"10.0.0.1", "10.0.0.2", "10.0.0.3"} <= set(ipset)
    assert sum(l.startswith("-F") for l in (log / "iptables").read_text().splitlines()) == 1

    apagado = _correr_firewall(tmp_path / "apagado", LOOPEABLE_FIREWALL_REFRESCO="0")
    assert apagado.returncode == 0 and not (tmp_path / "apagado" / "sleep").exists()
    malo = _correr_firewall(tmp_path / "malo", LOOPEABLE_FIREWALL_REFRESCO="1h")
    assert malo.returncode != 0 and not (tmp_path / "malo" / "iptables").exists()


def test_firewall_refresco_con_cero_inicial_es_decimal(tmp_path):
    """08 o 060 no se leen como octal: 08 haría fallar el bucle y 060 esperaría 48 min."""
    for valor, minutos in (("08", 8), ("060", 60)):
        r = _correr_firewall(tmp_path / valor, LOOPEABLE_FIREWALL_REFRESCO=valor, VUELTAS="1")
        assert r.returncode == 0, r.stderr
        assert f"cada {minutos} min" in r.stdout
        assert (tmp_path / valor / "sleep").read_text().split() == [str(minutos * 60)] * 2


def test_firewall_sin_telemetria_y_github_solo_si_se_usa(tmp_path):
    """sentry.io y statsig no se abren (la imagen apaga la telemetría) y los rangos de api.github.com/meta solo si el
    toml usa GitHub: "github" en `fuentes` o `[entrega] pr`."""
    import sys
    firewall = (RAIZ / "docker" / "firewall.sh").read_text()
    lista = firewall[firewall.index("DOMINIOS=("):firewall.index(")", firewall.index("DOMINIOS=("))]
    assert "sentry.io" not in lista and "statsig" not in lista
    for var in ("DISABLE_TELEMETRY=1", "DISABLE_ERROR_REPORTING=1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1"):
        assert re.search(rf"^ENV .*\b{var}\b", DOCKERFILE.read_text(), re.M), var
    tomls = {"nada": 'fuentes = ["bandeja"]\n', "issues": 'fuentes = ["bandeja", "github"]\n',
             "pr": '[entrega]\npr = true\n', "pr_no": '[entrega]\npr = false\n'}
    meta = {}
    for nombre, texto in tomls.items():
        (tmp_path / f"{nombre}.toml").write_text(texto)
        r = _correr_firewall(tmp_path / nombre, LOOPEABLE_TOML=str(tmp_path / f"{nombre}.toml"),
                             LOOPEABLE_PYTHON=sys.executable, LOOPEABLE_FIREWALL_REFRESCO="0")
        assert r.returncode == 0, r.stderr
        log = (tmp_path / nombre / "dig").read_text().split()
        assert "sentry.io" not in log and "statsig.anthropic.com" not in log
        meta[nombre] = "api.github.com/meta" in (tmp_path / nombre / "curl").read_text()
    assert meta == {"nada": False, "issues": True, "pr": True, "pr_no": False}


def test_gh_token_va_por_el_descriptor_y_no_al_entorno(tmp_path):
    """entrada.sh saca GH_TOKEN del entorno (lo heredarían los agentes) y se lo da a loopeable por el descriptor."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    falsos = {"stat": "echo 1000", "loopeable": 'env > "$LOG/env"; cat <&"$LOOPEABLE_FD_SECRETOS" > "$LOG/fd"'}
    for nombre, cuerpo in falsos.items():
        (bin_ / nombre).write_text(f"#!/bin/bash\n{cuerpo}\n")
        (bin_ / nombre).chmod(0o755)
    env = {"PATH": f"{bin_}:{os.environ['PATH']}", "LOG": str(tmp_path), "ANTHROPIC_API_KEY": "x",
           "GH_TOKEN": "ghp_falso", "LOOPEABLE_SECRETOS_AVISOS": "OTRO"}     # una lista propia no lo deja fuera
    r = subprocess.run(["bash", str(RAIZ / "docker" / "entrada.sh"), "correr"], env=env, capture_output=True,
                       text=True)
    assert r.returncode == 0, r.stderr
    assert "GH_TOKEN=ghp_falso" in (tmp_path / "fd").read_text().splitlines()
    assert "ghp_falso" not in (tmp_path / "env").read_text()
    assert "signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg" in DOCKERFILE.read_text()
    assert re.search(r"apt-get install[^\n]*\bgh\b", DOCKERFILE.read_text())


def _correr_entrada(tmp_path, **extra):
    tmp_path.mkdir()
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    falsos = {"stat": "echo 1000", "loopeable": 'env > "$LOG/env"; cat <&"$LOOPEABLE_FD_SECRETOS" > "$LOG/fd"'}
    for nombre, cuerpo in falsos.items():
        (bin_ / nombre).write_text(f"#!/bin/bash\n{cuerpo}\n")
        (bin_ / nombre).chmod(0o755)
    env = {"PATH": f"{bin_}:{os.environ['PATH']}", "LOG": str(tmp_path), "ANTHROPIC_API_KEY": "clave-cli",
           "LOOPEABLE_TOML": "/nada", "LOOPEABLE_ARCHIVO_AVISOS": "/nada", **extra}
    return subprocess.run(["bash", str(RAIZ / "docker" / "entrada.sh"), "correr"], env=env, capture_output=True,
                          text=True)


def test_entrada_saca_los_nombres_del_toml_y_del_archivo_de_avisos(tmp_path):
    """Los nombres de ntfy_env, telegram_token_env y [notion] token_env del toml y todos los del archivo de avisos
    salen del entorno (van por el descriptor) aunque no estén en LOOPEABLE_SECRETOS_AVISOS; la credencial del CLI
    se queda. Un valor con salto de línea o un nombre inválido no arranca."""
    import sys
    toml = tmp_path / "loopeable.toml"
    toml.write_text('[avisos]\nntfy_env = "MI_NTFY"\ntelegram_token_env = "MI_TG"\ntelegram_chat = "1"\n'
                    '[notion]\ntoken_env = "MI_NOTION"\n')
    archivo = tmp_path / "avisos.env"
    archivo.write_text("# comentario\nOTRO_SECRETO=valor-otro\n  export CON_EXPORT=valor-export\n"
                       "ANTHROPIC_API_KEY=clave-cli\n")
    secretos = {"MI_NTFY": "https://ntfy.example/tema", "MI_TG": "123:tg", "MI_NOTION": "secret_notion",
                "OTRO_SECRETO": "valor-otro", "CON_EXPORT": "valor-export"}
    base = {"LOOPEABLE_PYTHON": sys.executable, "LOOPEABLE_TOML": str(toml), "LOOPEABLE_ARCHIVO_AVISOS": str(archivo)}
    r = _correr_entrada(tmp_path / "bien", **base, **secretos)
    assert r.returncode == 0, r.stderr
    entorno = (tmp_path / "bien" / "env").read_text()
    fd = (tmp_path / "bien" / "fd").read_text().splitlines()
    for nombre, valor in secretos.items():
        assert valor not in entorno, nombre
        assert f"{nombre}={valor}" in fd, nombre
    assert "ANTHROPIC_API_KEY=clave-cli" in entorno.splitlines()

    mal = _correr_entrada(tmp_path / "salto", **base, **{**secretos, "MI_TG": "123:tg\nGH_TOKEN=inyectado"})
    assert mal.returncode != 0 and "MI_TG tiene un salto de línea" in mal.stderr
    assert not (tmp_path / "salto" / "env").exists()

    toml.write_text('[avisos]\nntfy_env = "MI-NTFY"\n')
    raro = _correr_entrada(tmp_path / "raro", **base)
    assert raro.returncode != 0 and "no es un nombre de variable válido" in raro.stderr
    assert not (tmp_path / "raro" / "env").exists()


def test_archivo_de_avisos_montado_donde_solo_root_entra():
    compose = (RAIZ / "docker" / "compose.yml").read_text()
    assert "target: /etc/loopeable/avisos.env" in compose and "create_host_path: false" in compose
    assert "install -d -m 0700 /etc/loopeable" in DOCKERFILE.read_text()


def test_entrada_deja_la_configuracion_del_cli_del_archivo_de_avisos(tmp_path):
    """El archivo de avisos es el único env_file: ANTHROPIC_BASE_URL, ANTHROPIC_AUTH_TOKEN, TZ o un proxy puestos ahí
    llegan a loopeable (y al CLI) y no al descriptor; lo dice en la terminal. Los demás nombres sí salen, y un nombre
    de configuración que el toml pide como secreto sale igual."""
    import sys
    archivo = tmp_path / "avisos.env"
    archivo.write_text("NTFY_URL=https://ntfy.example/tema\nANTHROPIC_BASE_URL=http://proxy.local\n"
                       "ANTHROPIC_AUTH_TOKEN=tok-alt\nTZ=America/Mexico_City\nHTTPS_PROXY=http://p:3128\n"
                       "ANTHROPIC_CUSTOM_HEADERS=x\n")
    toml = tmp_path / "loopeable.toml"
    toml.write_text('[avisos]\ntelegram_token_env = "ANTHROPIC_CUSTOM_HEADERS"\ntelegram_chat = "1"\n')
    quedan = {"ANTHROPIC_BASE_URL": "http://proxy.local", "ANTHROPIC_AUTH_TOKEN": "tok-alt",
              "TZ": "America/Mexico_City", "HTTPS_PROXY": "http://p:3128"}
    r = _correr_entrada(tmp_path / "f", LOOPEABLE_ARCHIVO_AVISOS=str(archivo), LOOPEABLE_PYTHON=sys.executable,
                        LOOPEABLE_TOML=str(toml), NTFY_URL="https://ntfy.example/tema", ANTHROPIC_CUSTOM_HEADERS="x",
                        **quedan)
    assert r.returncode == 0, r.stderr
    entorno = (tmp_path / "f" / "env").read_text().splitlines()
    fd = (tmp_path / "f" / "fd").read_text().splitlines()
    for nombre, valor in quedan.items():
        assert f"{nombre}={valor}" in entorno, nombre
        assert not any(l.startswith(f"{nombre}=") for l in fd), nombre
        assert f"entrada: {nombre} viene del archivo de avisos" in r.stderr, nombre
    assert "NTFY_URL=https://ntfy.example/tema" in fd and not any(l.startswith("NTFY_URL=") for l in entorno)
    assert "ANTHROPIC_CUSTOM_HEADERS=x" in fd and not any(l.startswith("ANTHROPIC_CUSTOM_HEADERS=") for l in entorno)
    assert "ANTHROPIC_CUSTOM_HEADERS viene" not in r.stderr


def test_firewall_api_de_github_solo_si_el_toml_usa_github(tmp_path):
    """api.github.com crea gists y repos con el token de cualquier cuenta: sin GitHub en el toml no se resuelve ni
    entra al ipset. github.com sigue (dependencias git+https) y la documentación dice que queda abierto."""
    import sys
    tomls = {"nada": 'fuentes = ["bandeja"]\n', "issues": 'fuentes = ["bandeja", "github"]\n',
             "pr": '[entrega]\npr = true\n'}
    resueltos = {}
    for nombre, texto in tomls.items():
        (tmp_path / f"{nombre}.toml").write_text(texto)
        r = _correr_firewall(tmp_path / nombre, LOOPEABLE_TOML=str(tmp_path / f"{nombre}.toml"),
                             LOOPEABLE_PYTHON=sys.executable, LOOPEABLE_FIREWALL_REFRESCO="0")
        assert r.returncode == 0, r.stderr
        log = (tmp_path / nombre / "dig").read_text().split()
        assert "github.com" in log
        resueltos[nombre] = "api.github.com" in log
    assert resueltos == {"nada": False, "issues": True, "pr": True}
    server = (RAIZ / "despliegue" / "SERVER.md").read_text()
    seccion = server[server.index("## Lo que el firewall no impide"):]
    assert "github.com" in seccion and "git push" in seccion


def test_los_readme_nombran_cada_dominio_fijo_del_firewall():
    """Los dos README dicen a qué dominios sale el contenedor siempre; ninguno de la lista fija de firewall.sh puede
    faltar (codeload.github.com se había quedado fuera, aunque SERVER.md sí lo nombraba)."""
    raiz = Path(__file__).resolve().parent.parent
    fuente = (raiz / "docker" / "firewall.sh").read_text(encoding="utf-8")
    lista = re.search(r"^DOMINIOS=\((.*?)^\)", fuente, re.S | re.M).group(1)
    dominios = lista.split()
    assert "codeload.github.com" in dominios
    for readme in ("README.md", "README.en.md"):
        texto = (raiz / readme).read_text(encoding="utf-8")
        faltan = [d for d in dominios if f"`{d}`" not in texto]
        assert not faltan, f"{readme} no nombra {faltan}"
