"""loopeable — deja a Claude Code trabajando con un loop que orquesta loops.

  loopeable iniciar               crea loopeable.toml (mejor: usa /loopeable en Claude Code, que te entrevista)
  loopeable planear               convierte las fuentes nuevas en tareas (no implementa nada)
  loopeable aprobar todas|T01,T02 aprueba tareas propuestas
  loopeable correr                planea lo nuevo y corre los loops hasta terminar o topar un límite
  loopeable correr --cada 2h      repite planear+correr cada intervalo hasta `parar` (o sin presupuesto)
  loopeable -C a -C b correr      corre varios proyectos uno tras otro (o --grupo grupo.toml; --usd-total N)
  loopeable estado                tablero de tareas (texto)
  loopeable tablero               página local con el avance en vivo (http://127.0.0.1:8787)
  loopeable ver T03               detalle y eventos de una tarea
  loopeable responder T03 "..."   contesta una DECISIÓN; la tarea vuelve a la cola
  loopeable reintentar [T03,...]  vuelve a la cola las FALLÓ / ESTANCADA / NO_PUDE
  loopeable parar                 termina limpio después de la sesión en curso
  loopeable pruebas               muestra el comando de pruebas que usará una corrida
  loopeable receta [nombre]       lista las recetas listas o deja una en la bandeja (y sugiere el toml)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import sys
from pathlib import Path

from . import config
from .estado import REINICIO_MANUAL, Estado, origen_externo, texto_estimado, texto_metricas


AVISO_WINDOWS = ("loopeable no corre en Windows nativo: necesita bash, señales POSIX y git worktrees. "
                 "Usa WSL2: instálalo con `wsl --install`, abre Ubuntu e instala ahí git, uv y Claude Code; "
                 "deja el proyecto dentro de WSL (~/...), no en /mnt/c. Detalles en el README (Windows).")


def aviso_plataforma(nombre: str = os.name) -> str | None:
    """Mensaje para cortar en Windows nativo (os.name == "nt"); None en Linux/macOS/WSL."""
    return AVISO_WINDOWS if nombre == "nt" else None


def _sigterm_como_ctrl_c():
    """systemd (`systemctl stop`) y `docker stop` mandan SIGTERM: que corte igual que Ctrl-C (las tareas en curso
    guardan su WIP y vuelven a la cola). Sin manejador, el python que es PID 1 del contenedor lo ignoraría."""
    def manejar(_s, frame):
        h = signal.getsignal(signal.SIGINT)        # dentro de asyncio.run, el del Runner: cancela la tarea principal
        if not callable(h):
            raise KeyboardInterrupt
        h(signal.SIGINT, frame)
    signal.signal(signal.SIGTERM, manejar)


def _raiz(a) -> Path:
    return Path(a.proyecto[0] if a.proyecto else ".").expanduser().resolve()


def _tarea(est: Estado, tid: str) -> dict:
    try:
        return est.tarea(tid)
    except KeyError:
        sys.exit(f"No existe la tarea {tid}. Mira los IDs con `loopeable estado`.")


def _ids(est: Estado, texto: str, estados: set[str]) -> tuple[list[str], list[str]]:
    """IDs a tocar y rechazos. Un ID explícito también tiene que existir y estar en `estados`: un error al
    escribirlo no reabre una tarea HECHA o EN_CURSO ni se reporta como hecho."""
    if texto in ("", "todas", "todo"):
        return [t["id"] for t in est.todas() if t["estado"] in estados], []
    actual = {t["id"]: t["estado"] for t in est.todas()}
    ok, malos = [], []
    for i in dict.fromkeys(x.strip() for x in texto.split(",") if x.strip()):
        if i not in actual:
            malos.append(f"{i} no existe")
        elif actual[i] not in estados:
            malos.append(f"{i} está {actual[i]}")
        else:
            ok.append(i)
    return ok, malos


def _rechazos(malos: list[str], estados: set[str]):
    if malos:
        sys.exit(f"Sin tocar: {'; '.join(malos)} (solo aplica a {' / '.join(sorted(estados))}).")


def _receta(raiz: Path, nombre: str | None):
    from . import recetas
    if not nombre:
        print("Recetas (`loopeable receta <nombre>` la deja en .loopeable/bandeja/):")
        for n in recetas.nombres():
            print(f"  {n:20} {recetas.receta(n)['descripcion']}")
        return
    try:
        ruta, r = recetas.dejar(raiz, nombre)
    except KeyError:
        sys.exit(f"No existe la receta {nombre!r}. Hay: {', '.join(recetas.nombres())}.")
    except FileExistsError:
        sys.exit(f"Ya está {raiz / '.loopeable' / 'bandeja' / f'receta-{nombre}.md'}: edítala o bórrala primero.")
    print(f"Receta en {ruta}. Revísala y corre `loopeable planear`.")
    if r["nota"]:
        print(f"Antes de planear: {r['nota']}")
    print(f"\nSugerido para loopeable.toml (mézclalo a mano; no se toca tu archivo):\n\n{r['toml']}")


def _correr_grupo(a):
    from . import grupo
    if a.cada:
        sys.exit("--cada todavía no va con varios proyectos ni con --usd-total: lanza un `correr --cada` por proyecto.")
    if a.grupo and a.proyecto:
        sys.exit("Usa --grupo o -C, no los dos: los proyectos del grupo van en su toml.")
    try:
        # sin -C ni --grupo (`correr --usd-total N`): la carpeta actual, como `correr` a secas
        rutas, usd = grupo.leer(Path(a.grupo)) if a.grupo else (a.proyecto or ["."], None)
        if a.usd_total is not None:          # el de la línea de comandos manda sobre el del toml
            usd = grupo.validar_usd(a.usd_total)
        raices = grupo.raices(rutas)
    except ValueError as e:
        sys.exit(str(e))
    _sigterm_como_ctrl_c()
    res = asyncio.run(grupo.correr(raices, usd))
    print("\n" + json.dumps(res, ensure_ascii=False, indent=2))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="loopeable", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-C", "--proyecto", action="append",
                    help="carpeta del proyecto (por defecto, la actual); repetido, solo con `correr`")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("iniciar")
    sub.add_parser("planear")
    p = sub.add_parser("aprobar"); p.add_argument("ids", nargs="?", default="todas")
    p = sub.add_parser("correr")
    p.add_argument("--cada", help="repite cada intervalo (2h, 30m, 1h30m; de 5 min a 7 días) hasta `parar`")
    p.add_argument("--vueltas", type=int, default=0, help="con --cada: cuántas vueltas como mucho (0 = sin tope)")
    p.add_argument("--grupo", help="toml con `proyectos = [...]` y `usd_total` opcional: los corre uno tras otro")
    p.add_argument("--usd-total", type=float, help="tope de gasto de toda la invocación, sumando los proyectos")
    p = sub.add_parser("estado"); p.add_argument("--json", action="store_true")
    p = sub.add_parser("ver"); p.add_argument("id")
    p = sub.add_parser("responder"); p.add_argument("id"); p.add_argument("respuesta")
    p = sub.add_parser("reintentar"); p.add_argument("ids", nargs="?", default="todas")
    sub.add_parser("parar")
    sub.add_parser("pruebas")
    p = sub.add_parser("receta"); p.add_argument("nombre", nargs="?")
    p = sub.add_parser("tablero"); p.add_argument("--puerto", type=int, default=8787)
    p.add_argument("--sin-abrir", action="store_true")
    a = ap.parse_args(argv)          # --help sí funciona en Windows; lo demás corta con el aviso
    if aviso := aviso_plataforma():
        sys.exit(aviso)
    if a.cmd != "correr" and len(a.proyecto or []) > 1:
        sys.exit("Varios -C solo van con `correr`; los demás comandos son de un proyecto.")
    cada = None
    if a.cmd == "correr":
        if a.vueltas < 0 or (a.vueltas and not a.cada):
            sys.exit("--vueltas va con --cada y es un número ≥ 0.")
        if a.grupo or len(a.proyecto or []) > 1 or a.usd_total is not None:
            _correr_grupo(a)
            return
        if a.cada:
            from .cada import intervalo
            try:
                cada = intervalo(a.cada)
            except ValueError as e:
                sys.exit(str(e))
    raiz = _raiz(a)
    if not raiz.is_dir():  # un -C mal escrito no crea carpeta/.loopeable ni responde «Sin tareas»
        sys.exit(f"{raiz} no existe o no es una carpeta.")

    if a.cmd == "iniciar":
        ruta = raiz / config.ARCHIVO
        if ruta.exists():
            sys.exit(f"{ruta} ya existe.")
        ruta.write_text(config.PLANTILLA)
        (raiz / ".loopeable" / "bandeja").mkdir(parents=True, exist_ok=True)
        print(f"Creado {ruta}. Edítalo, pon ideas en .loopeable/bandeja/*.md y corre `loopeable correr`.")
        return

    if a.cmd == "receta":
        _receta(raiz, a.nombre)
        return

    if a.cmd == "tablero":
        from .tablero import servir
        servir(raiz, a.puerto, not a.sin_abrir)
        return

    if a.cmd == "pruebas":
        # Lo mismo que usará una corrida (orquestador.comandos_ahora): [hecho] pruebas manda; si no hay, se detecta.
        from .verificar import detectar_pruebas
        try:
            cmds = config.cargar(raiz)["hecho"]["pruebas"]
            origen = "de [hecho] pruebas en loopeable.toml" if cmds else "detectado"
        except FileNotFoundError:  # sin loopeable.toml solo queda lo detectado
            cmds, origen = [], "detectado (no hay loopeable.toml: una corrida no arrancaría)"
        except ValueError as e:     # un toml inválido no se ignora: la corrida tampoco arrancaría
            sys.exit(str(e))
        cmds = cmds or detectar_pruebas(raiz)
        print(f"# {origen}", file=sys.stderr)  # a stderr: stdout queda limpio para copiarlo
        from .git_ops import es_repo, subcarpeta
        if not es_repo(raiz):
            print(f"# aviso: {raiz} no está en un repo git; una corrida no arrancaría aquí porque exige git "
                  "(haz `git init` y un primer commit).", file=sys.stderr)
        elif sub := subcarpeta(raiz):
            print(f"# aviso: {raiz} es la subcarpeta {sub}/ de un repo; una corrida no arrancaría aquí (corre en "
                  "worktrees del repo entero): usa -C con la raíz del repo.", file=sys.stderr)
        print("\n".join(cmds))
        return

    if a.cmd in ("estado", "ver", "aprobar", "responder", "reintentar", "parar") \
            and not (raiz / ".loopeable" / "estado.db").exists():
        # Comandos que solo miran o retocan tareas: sin estado.db no hay nada que tocar y no se crea .loopeable.
        if a.cmd == "estado":
            print(json.dumps({"tareas": [], "gasto_usd": 0.0, "rama": None}, indent=2) if a.json
                  else "Sin tareas todavía.")
            return
        sys.exit(f"No hay tareas en {raiz} (falta .loopeable/estado.db): corre `loopeable planear` o `correr`.")

    est = Estado(raiz / ".loopeable")
    if a.cmd == "estado":
        ts = est.todas()
        if a.json:
            metricas = est.metricas(ts)
            for t in ts:
                t["metricas"] = metricas[t["id"]]
            print(json.dumps({"tareas": ts, "gasto_usd": est.gasto_total(), "rama": est.meta("rama")},
                             ensure_ascii=False, indent=2))
            return
        tablero = raiz / ".loopeable" / "TABLERO.md"
        print(tablero.read_text() if tablero.exists() else "Sin tareas todavía.")
        return
    if a.cmd == "ver":
        t = _tarea(est, a.id)
        prueba = f"\n\nPrueba propia (se ejecuta con bash): `{t['prueba']}`" if t["prueba"] else ""
        print(f"# {t['id']} · {t['titulo']}  [{t['estado']}]\n\n{t['cuerpo']}{prueba}\n\nNota: {t['nota']}\n")
        print("Métricas: " + "\n  ".join(texto_metricas(est.metricas([t])[t["id"]])) + "\n")
        for e in reversed(est.eventos(a.id, 30)):
            texto = e["texto"] if e["tipo"] == "rechazo" else e["texto"][:160]   # el motivo completo
            primera, *resto = texto.splitlines() or [""]
            print(f"  {e['tipo']:14} {primera}")
            for linea in resto:
                print(f"  {'':14} {linea}")
        return
    if a.cmd == "aprobar":
        estados = {"PROPUESTA"}
        ids, malos = _ids(est, a.ids, estados)
        for i in ids:
            est.cambiar(i, estado="PENDIENTE")
            if est.tarea(i)["prueba"]:
                print(f"{i} correrá su prueba propia: {est.tarea(i)['prueba']}")
        print(f"Aprobadas: {', '.join(ids) or 'ninguna'}. Corre `loopeable correr`.")
        externas = [est.tarea(i) for i in ids if origen_externo(est.tarea(i)["origen"])]
        if externas and a.ids in ("", "todas", "todo"):
            # En la terminal «todas» sigue aprobando todo (eres tú, con el plan delante), pero lo de terceros se nombra.
            print("⚠️  Entre ellas hay tareas escritas por terceros (issues de GitHub, páginas de Notion); revísalas "
                  "con `loopeable ver`:\n" + "\n".join(f"   {t['id']} ({t['origen']}): {t['titulo'][:80]}"
                                                       for t in externas))
        _rechazos(malos, estados)
        return
    if a.cmd == "responder":
        from .control import responder
        t = _tarea(est, a.id)
        if responder(est, a.id, a.respuesta):
            sys.exit(f"{a.id} está {t['estado']}, no espera una decisión; no se tocó.")
        print(f"{a.id} vuelve a la cola con tu respuesta.")
        return
    if a.cmd == "reintentar":
        estados = {"FALLÓ", "ESTANCADA", "NO_PUDE"}
        ids, malos = _ids(est, a.ids, estados)
        for i in ids:
            est.evento(i, REINICIO_MANUAL, "reintentar")   # vuelve a dar el reintento automático sobre la base nueva
            est.cambiar(i, estado="PENDIENTE", intentos=0)
        print(f"De vuelta a la cola: {', '.join(ids) or 'ninguna'}.")
        _rechazos(malos, estados)
        return
    if a.cmd == "parar":
        (raiz / ".loopeable" / "PARAR").touch()
        print("loopeable parará al terminar las sesiones en curso.")
        return

    from .orquestador import Orquestador
    _sigterm_como_ctrl_c()
    cfg = config.cargar(raiz)
    orq = Orquestador(raiz, cfg)
    if a.cmd == "planear":
        orq.preparar()
        try:
            asyncio.run(orq.planear())
        finally:
            orq.soltar_candado()
        print((raiz / ".loopeable" / "TABLERO.md").read_text())
        porhacer = orq.por_hacer()
        if porhacer:
            print(texto_estimado(orq.estimado(porhacer), porhacer))
        return
    if a.cmd == "correr" and cada:
        from .cada import repetir, vuelta_de
        vuelta = vuelta_de(raiz, lambda: Orquestador(raiz, config.cargar(raiz)), orq,
                           lambda texto: print(texto, flush=True))
        asyncio.run(repetir(vuelta, cada, raiz / ".loopeable" / "PARAR", a.vueltas))
        return
    if a.cmd == "correr":
        res = asyncio.run(orq.correr())
        print("\n" + json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
