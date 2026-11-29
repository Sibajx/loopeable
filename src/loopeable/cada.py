"""`loopeable correr --cada 2h`: repite planear+correr cada intervalo hasta PARAR, Ctrl-C o sin presupuesto (o sin saldo).

Cada vuelta es una corrida nueva (relee loopeable.toml; `horas` y los cortes valen por vuelta). `usd` es del proyecto
entero (se suma en estado.db), así que repetir nunca gasta más que ese tope. Si loopeable.toml cambió desde la primera
vuelta (un merge o algo que se coló sin tu OK), no lo relee: avisa y para, y tú lo revisas antes de volver a correr."""
from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path
from typing import Awaitable, Callable

from .config import ARCHIVO

MINIMO = 300            # 5 min: menos martillaría gh, Notion y el control sin dejar avanzar nada
MAXIMO = 7 * 86400
MIRAR_CADA = 5          # segundos entre miradas a PARAR mientras espera la próxima vuelta
_UNIDADES = {"d": 86400, "h": 3600, "m": 60, "s": 1}
_PARTE = re.compile(r"(\d+)([dhms])")


def intervalo(texto: str) -> int:
    """'2h', '30m', '1h30m', '1d' → segundos. Exige unidad (un número suelto sería ambiguo) y entre 5 min y 7 días."""
    t = texto.strip().lower()
    partes = _PARTE.findall(t)
    unidades = [u for _, u in partes]
    if not partes or "".join(n + u for n, u in partes) != t or len(set(unidades)) != len(unidades):
        raise ValueError(f"--cada {texto!r}: usa un número con unidad d, h, m o s (p. ej. 2h, 30m, 1h30m).")
    seg = sum(int(n) * _UNIDADES[u] for n, u in partes)
    if not MINIMO <= seg <= MAXIMO:
        raise ValueError(f"--cada {texto!r}: el intervalo va de {MINIMO // 60} min a {MAXIMO // 86400} días.")
    return seg


def fin(motivo: str, parar: Path) -> str | None:
    """Por qué no repetir tras una vuelta, o None. PARAR se mira también en el disco: la vuelta siguiente lo borraría."""
    if parar.exists() or motivo.startswith("pediste parar"):
        return "pediste parar (.loopeable/PARAR)"
    # usd es acumulado: otra vuelta frenaría igual. «saldo insuficiente» también: lo que queda no da el mínimo de una
    # tarea (sube con lo que ya costó) y sin gastar nada la próxima vuelta llegaría a lo mismo.
    if motivo.startswith(("presupuesto agotado", "saldo insuficiente", TOML_CAMBIO)):
        return motivo
    return None


TOML_CAMBIO = f"{ARCHIVO} cambió desde la primera vuelta"


def _leer(ruta: Path) -> bytes:
    try:
        return ruta.read_bytes()
    except OSError:
        return b""


def vuelta_de(raiz: Path, crear: Callable[[], object], primera=None, mostrar=print) -> Callable[[], Awaitable[dict]]:
    """La vuelta de `correr --cada`: un orquestador nuevo por vuelta (`crear` relee el toml; `primera`, el que ya
    armó la CLI), que calla las vueltas vacías o iguales a la anterior. Antes de cada una compara loopeable.toml con
    el de la primera: si cambió, no corre y devuelve un motivo que `fin` toma como corte, con aviso. Así una vuelta
    nunca toma límites, rutas o comandos que no viste al lanzar `--cada`."""
    inicio = _leer(raiz / ARCHIVO)
    pendiente, anterior, ultimo = [primera] if primera else [], [None], [primera]

    async def vuelta() -> dict:
        if _leer(raiz / ARCHIVO) != inicio:
            motivo = (f"{TOML_CAMBIO}: no lo releo solo; revisa el cambio (git diff {ARCHIVO}) y vuelve a lanzar "
                      "`loopeable correr --cada`")
            if ultimo[0] is not None:
                ultimo[0].avisar("loopeable: --cada se detuvo", motivo, urgente=True)
            mostrar(f"⚠️  {motivo}")
            return {"motivo": motivo}
        o = ultimo[0] = pendiente.pop() if pendiente else crear()
        o.callar_vacia = True           # una vuelta sin sesiones no manda «loopeable terminó» cada 2 h
        o.anterior = anterior[0]        # ni repite el de la anterior si nada cambió
        res = anterior[0] = await o.correr()
        mostrar("\n" + json.dumps(res, ensure_ascii=False, indent=2))
        return res
    return vuelta


def _texto(seg: float) -> str:
    seg = int(seg)
    return f"{seg // 3600} h {seg % 3600 // 60:02d} min" if seg >= 3600 else f"{seg // 60} min"


async def repetir(vuelta: Callable[[], Awaitable[dict]], cada: int, parar: Path, vueltas: int = 0,
                  dormir=asyncio.sleep, reloj=time.monotonic, log=print) -> list[dict]:
    """Corre `vuelta` cada `cada` segundos desde que empezó la anterior (si tardó más, la siguiente sale enseguida).
    Termina con PARAR (también si llega mientras espera), sin presupuesto o tras `vueltas` (0 = sin tope)."""
    resultados: list[dict] = []
    n = 0
    while True:
        if n and parar.exists():        # un PARAR viejo no frena la primera: correr lo limpia, como siempre
            log("⏹️  No repito: pediste parar (.loopeable/PARAR)")
            break
        n += 1
        inicio = reloj()
        log(f"🔁 Vuelta {n}" + (f" de {vueltas}" if vueltas else ""))
        res = await vuelta()
        resultados.append(res)
        if motivo := fin(res.get("motivo", ""), parar):
            log(f"⏹️  No repito: {motivo}")
            break
        if vueltas and n >= vueltas:
            log(f"⏹️  Hechas las {vueltas} vueltas")
            break
        proxima = inicio + cada
        log(f"⏳ Próxima vuelta en {_texto(max(0.0, proxima - reloj()))} (`loopeable parar` la cancela)")
        while (falta := proxima - reloj()) > 0 and not parar.exists():
            await dormir(min(MIRAR_CADA, falta))
    return resultados
