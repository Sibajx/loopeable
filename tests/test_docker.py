"""Revisa la imagen Docker sin construirla: .dockerignore, instalación desde uv.lock y etiquetas exactas."""

import re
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
    assert "/opt/venv/bin/python3 -I -m loopeable.avisos" in (RAIZ / "docker" / "firewall.sh").read_text()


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
