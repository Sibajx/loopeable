"""Recetas listas: una tarea frecuente empaquetada como archivo para la bandeja y un trozo de toml sugerido.

Cada receta es un `<nombre>.md` de esta carpeta con tres partes separadas por líneas `---`:
cabecera (`descripcion: ...` y, opcional, `nota: ...`), toml sugerido y el texto que va a la bandeja.
"""
from __future__ import annotations

import re
import tomllib
from pathlib import Path

AQUI = Path(__file__).parent
_NOMBRE = re.compile(r"[a-z0-9][a-z0-9-]*")


def nombres() -> list[str]:
    return sorted(p.stem for p in AQUI.glob("*.md") if _NOMBRE.fullmatch(p.stem))


def leer(texto: str) -> dict:
    """Separa una receta en descripcion, nota, toml y cuerpo. Falla si le falta una parte o el toml no es válido."""
    partes = re.split(r"^---[ \t]*$", texto, maxsplit=2, flags=re.M)
    if len(partes) != 3:
        raise ValueError("una receta necesita cabecera, toml y cuerpo separados por líneas ---")
    cab = {}
    for linea in partes[0].splitlines():
        if ":" in linea:
            k, v = linea.split(":", 1)
            cab[k.strip()] = v.strip()
    toml, cuerpo = partes[1].strip(), partes[2].strip()
    if not cab.get("descripcion") or not cuerpo:
        raise ValueError("una receta necesita `descripcion:` y cuerpo")
    tomllib.loads(toml)  # que lo sugerido se pueda pegar tal cual
    return {"descripcion": cab["descripcion"], "nota": cab.get("nota", ""), "toml": toml, "cuerpo": cuerpo + "\n"}


def receta(nombre: str) -> dict:
    """La receta `nombre` (solo las de esta carpeta: un nombre con / o .. no existe). KeyError si no está."""
    if nombre not in nombres():
        raise KeyError(nombre)
    return leer((AQUI / f"{nombre}.md").read_text())


def dejar(raiz: Path, nombre: str) -> tuple[Path, dict]:
    """Escribe la receta en .loopeable/bandeja/receta-<nombre>.md. No pisa una que ya esté (FileExistsError)."""
    r = receta(nombre)
    bandeja = raiz / ".loopeable" / "bandeja"
    bandeja.mkdir(parents=True, exist_ok=True)
    ruta = bandeja / f"receta-{nombre}.md"
    with open(ruta, "x") as f:   # "x": falla si existe, sin carrera entre comprobar y escribir
        f.write(r["cuerpo"])
    return ruta, r
