"""Varios proyectos en una invocación: `loopeable -C a -C b correr` o `loopeable correr --grupo grupo.toml`.

Corren uno tras otro, cada uno con su candado, su estado.db y sus [limites]; `usd_total` (opcional) topa lo que
gasta toda la invocación sumando los proyectos. En serie a propósito: el tope global se cuenta en código sin repartir
saldo entre procesos y un proyecto que falla al arrancar no frena a los demás.
"""
from __future__ import annotations

import tomllib
from pathlib import Path

from . import config

CLAVES = {"proyectos", "usd_total"}


def leer(ruta: Path) -> tuple[list[Path], float | None]:
    """Proyectos (rutas relativas al toml del grupo) y usd_total de un toml de grupo. ValueError si está mal."""
    ruta = Path(ruta).expanduser()
    try:
        datos = tomllib.loads(ruta.read_text())
    except FileNotFoundError:
        raise ValueError(f"No existe el grupo {ruta}.") from None
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"{ruta} no es un toml válido: {e}") from None
    if extra := set(datos) - CLAVES:
        raise ValueError(f"{ruta}: claves desconocidas {', '.join(sorted(extra))} (van: proyectos, usd_total).")
    ps = datos.get("proyectos")
    if not isinstance(ps, list) or not ps or not all(isinstance(p, str) and p.strip() for p in ps):
        raise ValueError(f'{ruta}: `proyectos` es una lista de carpetas, p. ej. proyectos = ["~/a", "../b"].')
    base = ruta.resolve().parent
    return [base / Path(p).expanduser() for p in ps], validar_usd(datos.get("usd_total"), str(ruta))


def validar_usd(usd, donde: str = "--usd-total") -> float | None:
    if usd is None:
        return None
    if isinstance(usd, bool) or not isinstance(usd, (int, float)) or not usd > 0:
        raise ValueError(f"{donde}: usd_total es un número > 0 (o se omite para no tener tope global).")
    return float(usd)


def raices(rutas: list[Path]) -> list[Path]:
    """Rutas resueltas, sin repetir; ValueError si alguna no es carpeta (antes de correr ninguna)."""
    vistas: list[Path] = []
    for p in rutas:
        r = Path(p).expanduser().resolve()
        if not r.is_dir():
            raise ValueError(f"{r} no existe o no es una carpeta.")
        if r in vistas:
            raise ValueError(f"{r} aparece dos veces: correría dos veces el mismo proyecto.")
        vistas.append(r)
    return vistas


def tope(usd: float, gastado_antes: float, restante_global: float | None) -> float:
    """`usd` del proyecto en esta corrida. Es acumulado en su estado.db, así que el global se suma a lo ya gastado."""
    if restante_global is None:
        return usd
    return min(usd, gastado_antes + max(0.0, restante_global))


async def correr(rutas: list[Path], usd_total: float | None, log=print, fabrica=None) -> dict:
    """Corre cada proyecto en serie. Un error al arrancar uno (sin git, candado ocupado, toml malo) queda en su
    resultado y se sigue con el siguiente; Ctrl-C corta todo."""
    if fabrica is None:
        from .orquestador import Orquestador

        def fabrica(r):
            return Orquestador(r, config.cargar(r), log=log)
    gastado, res = 0.0, {}
    for r in rutas:
        restante = None if usd_total is None else usd_total - gastado
        if restante is not None and restante <= 0:
            res[str(r)] = {"motivo": f"tope global agotado ({gastado:.2f}/{usd_total} USD): no se corrió"}
            continue
        log(f"\n📂 {r}" + ("" if restante is None else f" · quedan {restante:.2f} de {usd_total} USD del grupo"))
        orq, antes = None, 0.0
        try:
            orq = fabrica(r)
            antes = orq.est.gasto_total()
            orq.L["usd"] = tope(orq.L["usd"], antes, restante)
            res[str(r)] = await orq.correr()
        except (Exception, SystemExit) as e:
            texto = e.code if isinstance(e, SystemExit) else f"{type(e).__name__}: {e}"
            log(f"⚠️  {r}: no corrió: {texto}")
            res[str(r)] = {"motivo": f"no corrió: {texto}"}
        if orq is not None:
            gastado += orq.est.gasto_total() - antes
    return {"proyectos": res, "gasto_usd": round(gastado, 3), "usd_total": usd_total}
