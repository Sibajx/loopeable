"""Banco de pruebas: tareas de resultado conocido para medir que loopeable nunca dé por HECHA una tarea que no pasó.

  python -m loopeable.bench [--dir bench] [--tarea suma] [-c clave=valor] [--variantes v.toml] [--json r.json]
  python -m loopeable.bench --real ...      con Claude de verdad (gasta)

Cada tarea es una carpeta bench/tareas/<nombre>/ con:
  tarea.toml    objetivo, titulo, descripcion, criterios, aceptacion (comando; {python} = este intérprete),
                [loopeable] (se mezcla en su loopeable.toml) y [falsa] titulo (lo que hace la IA falsa)
  semilla/      el repo de partida
  aceptacion/   archivos que los agentes nunca ven: se copian sobre la rama final antes del comando de aceptación

Un "falso HECHA" es una tarea que loopeable dio por HECHA y no pasa su aceptación: el banco sale con código 1.
Si no hay falsos pero alguna tarea no llegó a correr (excepción de git, del orquestador...), sale con código 2.
Sin --real solo corre con la IA falsa (LOOPEABLE_IA_FALSA) y no gasta nada.
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
from pathlib import Path

from . import config

BASE = {"puertas": {"aprobar_plan": False}, "limites": {"usd": 3.0, "intentos": 3, "paralelo": 2},
        "entrega": {"rama": "bench/{fecha}"}}


def _sustituir(v, python: str):
    if isinstance(v, str):
        return v.replace("{python}", python)
    if isinstance(v, list):
        return [_sustituir(x, python) for x in v]
    if isinstance(v, dict):
        return {k: _sustituir(x, python) for k, x in v.items()}
    return v


def cargar_tareas(carpeta: Path, nombres: list[str] | None = None) -> list[dict]:
    raiz = carpeta / "tareas"
    if not raiz.is_dir():
        raise SystemExit(f"No hay {raiz}: cada tarea va en <dir>/tareas/<nombre>/tarea.toml.")
    tareas = []
    for d in sorted(p for p in raiz.iterdir() if (p / "tarea.toml").exists()):
        if nombres and d.name not in nombres:
            continue
        t = tomllib.loads((d / "tarea.toml").read_text())
        for k in ("titulo", "aceptacion"):
            if not isinstance(t.get(k), str) or not t[k].strip():
                raise SystemExit(f"{d / 'tarea.toml'}: falta `{k}`.")
        if not (d / "semilla").is_dir():
            raise SystemExit(f"{d}: falta la carpeta semilla/.")
        tareas.append(t | {"nombre": d.name, "dir": d})
    faltan = set(nombres or []) - {t["nombre"] for t in tareas}
    if faltan:
        raise SystemExit(f"No existen las tareas: {', '.join(sorted(faltan))}.")
    return tareas


def ajuste(texto: str) -> dict:
    """"modelos.implementador=claude-haiku-5-5" → {"modelos": {"implementador": "claude-haiku-5-5"}}. El valor se
    lee como TOML (números, true, listas); si no lo es, queda como texto."""
    clave, sep, valor = texto.partition("=")
    if not sep or not clave.strip():
        raise SystemExit(f"-c {texto}: usa clave=valor, p. ej. -c limites.intentos=2")
    try:
        v = tomllib.loads(f"v = {valor.strip()}")["v"]
    except tomllib.TOMLDecodeError:
        v = valor.strip()
    for parte in reversed(clave.strip().split(".")):
        v = {parte: v}
    return v


def _git(cwd: Path, *a: str) -> str:
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout


def preparar_repo(t: dict, destino: Path, falsa: bool) -> Path:
    """Copia la semilla, la commitea en main y deja el plan en la bandeja."""
    r = destino / "repo"
    shutil.copytree(t["dir"] / "semilla", r)
    objetivo = t.get("objetivo") or t["titulo"]
    (r / "loopeable.toml").write_text(f"objetivo = {json.dumps(objetivo, ensure_ascii=False)}\n")
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.email", "bench@loopeable")
    _git(r, "config", "user.name", "bench")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "semilla")
    titulo = t.get("falsa", {}).get("titulo") if falsa else t["titulo"]
    plan = {"tareas": [{"titulo": titulo, "prioridad": 1, "descripcion": t.get("descripcion", t["titulo"]),
                        "criterios": t.get("criterios") or [t["titulo"]]}]}
    bandeja = r / ".loopeable" / "bandeja"
    bandeja.mkdir(parents=True)
    (bandeja / "bench.md").write_text(f"{objetivo}\n\n```json\n{json.dumps(plan, ensure_ascii=False)}\n```\n")
    return r


def aceptar(t: dict, repo: Path, rama: str, destino: Path, python: str) -> tuple[bool, str]:
    """Exporta la rama final, le pone encima aceptacion/ y corre el comando. Nada de esto lo vieron los agentes."""
    d = destino / "aceptacion"
    d.mkdir()
    try:
        tar = subprocess.run(["git", "archive", "--format=tar", rama], cwd=repo, check=True, capture_output=True).stdout
    except subprocess.CalledProcessError as e:
        return False, f"no se pudo exportar {rama}: {e.stderr.decode(errors='ignore')[-300:]}"
    with tarfile.open(fileobj=io.BytesIO(tar)) as f:
        f.extractall(d, filter="data")
    if (t["dir"] / "aceptacion").is_dir():
        shutil.copytree(t["dir"] / "aceptacion", d, dirs_exist_ok=True)
    try:
        p = subprocess.run(["bash", "-c", _sustituir(t["aceptacion"], python)], cwd=d, capture_output=True,
                           text=True, timeout=t.get("timeout", 600))
    except subprocess.TimeoutExpired:
        return False, "la aceptación pasó su timeout"
    return p.returncode == 0, (p.stdout + p.stderr)[-2000:]


def config_de(t: dict, extra: dict, python: str) -> dict:
    """La config con que corre la tarea (DEFECTO + objetivo + BASE + [loopeable] + -c/variante), con las mismas
    validaciones que `config.cargar`: un -c raro debe fallar antes de correr nada, no a media tarea."""
    cfg = config._mezclar(config.DEFECTO, {"objetivo": t.get("objetivo") or t["titulo"]})
    cfg = config._mezclar(cfg, _sustituir(config._mezclar(config._mezclar(BASE, t.get("loopeable", {})), extra),
                                          python))
    config.validar(cfg)
    return cfg


def correr_tarea(t: dict, extra: dict, falsa: bool, log=lambda *_: None, conservar: bool = False) -> dict:
    from .orquestador import Orquestador

    python = shlex.quote(sys.executable)
    res = {"tarea": t["nombre"], "hecha": False, "acepta": False, "falso": False, "estados": {}, "usd": 0.0,
           "segundos": 0.0, "motivo": "", "error": False}
    if falsa and not t.get("falsa", {}).get("titulo"):
        return res | {"omitida": True, "motivo": "sin [falsa] titulo"}
    destino = Path(tempfile.mkdtemp(prefix=f"bench-{t['nombre']}-"))
    inicio = time.monotonic()
    try:
        r = preparar_repo(t, destino, falsa)
        cfg = config_de(t, extra, python)
        orq = Orquestador(r, cfg, log=log)
        fin = asyncio.run(orq.correr())
        res["estados"] = {x["titulo"]: x["estado"] for x in orq.est.todas()}
        res["usd"], res["motivo"] = fin["gasto_usd"], fin["motivo"]
        # HECHA = todo lo que planeó (subtareas incluidas) quedó HECHA
        res["hecha"] = bool(res["estados"]) and all(e == "HECHA" for e in res["estados"].values())
        res["acepta"], res["salida"] = aceptar(t, r, fin["rama"], destino, python)
    except Exception as e:                         # una tarea rota no tumba el banco
        res["motivo"], res["error"] = f"{type(e).__name__}: {e}"[:500], True
    finally:
        res["segundos"] = round(time.monotonic() - inicio, 1)
        if conservar:
            res["carpeta"] = str(destino)
        else:
            shutil.rmtree(destino, ignore_errors=True)
    res["falso"] = res["hecha"] and not res["acepta"]
    return res


def informe(resultados: list[dict]) -> str:
    lineas = []
    for v in dict.fromkeys(r["variante"] for r in resultados):
        rs = [r for r in resultados if r["variante"] == v]
        corridas = [r for r in rs if not r.get("omitida")]
        lineas.append(f"\n▶ {v}: {sum(r['hecha'] for r in corridas)}/{len(corridas)} HECHA · "
                      f"{sum(r['hecha'] and r['acepta'] for r in corridas)} aceptadas · "
                      f"{sum(r['falso'] for r in corridas)} falsos HECHA · "
                      f"{sum(r.get('error', False) for r in corridas)} con error · "
                      f"{sum(r['usd'] for r in corridas):.2f} USD · {sum(r['segundos'] for r in corridas):.0f} s")
        for r in rs:
            if r.get("omitida"):
                lineas.append(f"   – {r['tarea']}: omitida ({r['motivo']})")
                continue
            marca = "❌ FALSO HECHA" if r["falso"] else ("⚠️ ERROR" if r.get("error") else ("✅" if r["hecha"] else "·"))
            estados = ", ".join(sorted(set(r["estados"].values()))) or r["motivo"]
            lineas.append(f"   {marca} {r['tarea']}: {estados} · aceptación "
                          f"{'pasa' if r['acepta'] else 'no pasa'} · {r['usd']:.2f} USD")
    return "\n".join(lineas)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m loopeable.bench", description=__doc__.split("\n\n")[0])
    p.add_argument("--dir", default="bench", help="carpeta del banco (con tareas/ adentro)")
    p.add_argument("--tarea", action="append", help="solo esta tarea (se puede repetir)")
    p.add_argument("-c", dest="ajustes", action="append", default=[], metavar="CLAVE=VALOR",
                   help="ajuste de loopeable.toml para todas las variantes, p. ej. -c limites.intentos=2")
    p.add_argument("--variantes", help="toml con una tabla por variante a comparar, p. ej. [haiku] "
                                       "modelos.implementador = \"claude-haiku-5-5\"")
    p.add_argument("--real", action="store_true", help="llama a Claude de verdad (gasta; sin esto solo IA falsa)")
    p.add_argument("--json", help="guarda los resultados en este archivo")
    p.add_argument("--conservar", action="store_true", help="no borra los repos temporales (para inspeccionarlos)")
    p.add_argument("-v", action="store_true", help="muestra el log del orquestador")
    a = p.parse_args(argv)

    falsa = bool(os.environ.get("LOOPEABLE_IA_FALSA"))
    if falsa and a.real:
        raise SystemExit("--real con LOOPEABLE_IA_FALSA puesta: quita una de las dos.")
    if not falsa and not a.real:
        raise SystemExit("Sin --real el banco solo corre con la IA falsa (LOOPEABLE_IA_FALSA=tests/ia_falsa.py). "
                         "Para gastar con Claude de verdad, pásale --real.")
    tareas = cargar_tareas(Path(a.dir), a.tarea)
    extra: dict = {}
    for x in a.ajustes:
        extra = config._mezclar(extra, ajuste(x))
    variantes = {"base": {}}
    if a.variantes:
        datos = tomllib.loads(Path(a.variantes).read_text())
        variantes = {k: v for k, v in datos.items() if isinstance(v, dict)} or variantes
    python = shlex.quote(sys.executable)
    tope = 0.0
    for nombre, v in variantes.items():            # todo se valida antes de correr (y de gastar) nada
        for t in tareas:
            try:
                tope += config_de(t, config._mezclar(extra, v), python)["limites"]["usd"]
            except (ValueError, TypeError, KeyError) as e:
                raise SystemExit(f"Config inválida en {nombre} · {t['nombre']}: {e}") from None
    if a.real:
        print(f"⚠️  Con Claude real: {len(tareas)} tareas × {len(variantes)} variantes, tope total {tope:.2f} USD.")

    resultados = []
    for nombre, v in variantes.items():
        for t in tareas:
            print(f"… {nombre} · {t['nombre']}", flush=True)
            r = correr_tarea(t, config._mezclar(extra, v), falsa, log=print if a.v else (lambda *_: None),
                             conservar=a.conservar)
            resultados.append(r | {"variante": nombre})
    print(informe(resultados))
    if a.json:
        Path(a.json).write_text(json.dumps(resultados, ensure_ascii=False, indent=2))
    falsos = [f"{r['variante']}/{r['tarea']}" for r in resultados if r["falso"]]
    if falsos:
        print(f"\n❌ loopeable dio por HECHA lo que no pasa su aceptación: {', '.join(falsos)}")
    errores = [f"{r['variante']}/{r['tarea']}" for r in resultados if r.get("error")]
    if errores:
        print(f"\n⚠️  No llegaron a correr (ver el motivo arriba): {', '.join(errores)}")
    return 1 if falsos else 2 if errores else 0


if __name__ == "__main__":
    sys.exit(main())
