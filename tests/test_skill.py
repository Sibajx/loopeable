"""La tabla de planes de SKILL.md sigue a config.PLANES y dice cuándo se revisó."""
import re
from pathlib import Path

from loopeable.config import PLANES

SKILL = Path(__file__).resolve().parents[1] / "skills" / "loopeable" / "SKILL.md"


def test_tabla_de_planes_de_skill_cubre_planes_y_cita_fecha():
    texto = SKILL.read_text(encoding="utf-8")
    filas = re.findall(r"^\s*\| (\w+) \|", texto, re.M)
    planes = [f.lower() for f in filas if f.lower() in PLANES]
    assert planes == list(PLANES)                        # una fila por plan, en el mismo orden
    assert re.search(r"claude\.com/pricing el \d{4}-\d{2}-\d{2}", texto)  # fecha de consulta citada
    fila_max = next(l for l in texto.splitlines() if l.strip().startswith("| Max |"))
    assert "20×" not in fila_max and "20x" not in fila_max  # Max 20x pasó a ser Ultra (2026-11-29)
