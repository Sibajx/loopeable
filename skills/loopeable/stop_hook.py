#!/usr/bin/env python3
"""Motor interno (experimental): hook Stop de Claude Code para loops cortos dentro de la sesión.

Mientras el comando de verificación falle y no se pase de N vueltas, devuelve decision "block" con el error para
que la sesión siga. Si pasa, o se acaban las vueltas, deja parar. Solo usa la biblioteca estándar.

    python3 stop_hook.py --cmd "uv run pytest -q" --vueltas 5 --tiempo 600

El comando corre y el contador vive en `$CLAUDE_PROJECT_DIR` (o el `cwd` de la entrada si falta), en
`.loopeable/stop-hook/<session_id>.json`; se reinicia cuando la verificación pasa.
"""
import argparse
import json
import os
import re
import signal
import subprocess
import sys
from pathlib import Path

MAX_ERROR = 3000   # caracteres del final de la salida que se devuelven a la sesión
ESPERA_PIPE = 2    # segundos para leer lo que quede tras matar el grupo por tiempo
# Igual que verificar.CREDENCIAL de loopeable: variables que no ve el comando (lo escribió o lo cambia el modelo).
CREDENCIAL = re.compile(r"TOKEN|KEY|SECRET|PASSWORD|CREDENTIAL|SSH_AUTH_SOCK", re.I)
# Tokens con forma conocida (Anthropic, GitHub, Slack, bot de Telegram, Bearer): se tapan en la salida que vuelve
# al modelo y queda solo el prefijo (grupo 1). Copia de loopeable/redactar.py (este script va suelto); una prueba
# exige que sean iguales.
PATRONES = [re.compile(p, f) for p, f in (
    (r"(sk-ant-)[A-Za-z0-9_-]{8,}", 0),
    (r"\b(gh[pousr]_)[A-Za-z0-9]{20,}", 0),
    (r"\b(github_pat_)[A-Za-z0-9_]{20,}", 0),
    (r"\b(xox[bp]-)[A-Za-z0-9-]{10,}", 0),
    (r"\b(bot\d+:)[A-Za-z0-9_-]{20,}", 0),
    (r"\b(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}", re.I),
)]


def redactar(texto: str) -> str:
    for patron in PATRONES:
        texto = patron.sub(r"\1[REDACTADO]", texto)
    return texto


def correr(cmd: str, cwd: str, tiempo: int) -> tuple[int, str]:
    """Corre el comando en su propio grupo, sin stdin, con CI=1 y sin variables con forma de credencial; al pasarse
    del tiempo mata el grupo."""
    p = subprocess.Popen(cmd, shell=True, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                         start_new_session=True,
                         env={**{k: v for k, v in os.environ.items() if not CREDENCIAL.search(k)}, "CI": "1"})
    try:
        salida, _ = p.communicate(timeout=tiempo)
        return p.returncode, salida
    except subprocess.TimeoutExpired:
        codigo = p.poll()   # si el comando ya salió, lo que sigue abierto es un nieto que heredó el pipe
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            salida, _ = p.communicate(timeout=ESPERA_PIPE)
        except subprocess.TimeoutExpired as e:
            # un proceso separado con setsid sigue escribiendo: se cierra el pipe y se queda lo leído
            salida = (e.output or b"").decode("utf-8", "replace") if isinstance(e.output, bytes) else e.output or ""
            p.stdout.close()
            p.wait()
        if codigo is None:
            return 124, (salida or "") + f"\n[se pasó de {tiempo} s]"
        return codigo, (salida or "") + f"\n[salió con {codigo}, pero un proceso hijo siguió con la salida abierta]"


def _archivo(cwd: str, sesion: str) -> Path:
    nombre = re.sub(r"[^A-Za-z0-9_-]", "_", sesion or "sin-sesion")[:100]
    return Path(cwd) / ".loopeable" / "stop-hook" / f"{nombre}.json"


def decidir(entrada: dict, cmd: str, vueltas: int, tiempo: int = 600, correr=correr) -> dict | None:
    """Devuelve el JSON de salida del hook, o None para dejar parar."""
    if not cmd or vueltas < 1:
        return None
    # la raíz del proyecto, no el cwd de la sesión, que cambia con cada `cd` de Claude
    cwd = os.environ.get("CLAUDE_PROJECT_DIR") or entrada.get("cwd") or os.getcwd()
    archivo = _archivo(cwd, str(entrada.get("session_id", "")))
    try:
        hechas = int(json.loads(archivo.read_text()).get("vueltas", 0))
    except (OSError, ValueError, AttributeError):
        hechas = 0
    codigo, salida = correr(cmd, cwd, tiempo)
    if codigo == 0:
        archivo.unlink(missing_ok=True)
        return None
    if hechas >= vueltas:
        archivo.unlink(missing_ok=True)
        return {"systemMessage": f"loopeable: `{cmd}` sigue fallando tras {vueltas} vueltas; se deja parar."}
    archivo.parent.mkdir(parents=True, exist_ok=True)
    archivo.write_text(json.dumps({"vueltas": hechas + 1}))
    cola = redactar(salida)[-MAX_ERROR:]
    return {"decision": "block",
            "reason": f"La verificación `{redactar(cmd)}` falla (código {codigo}, vuelta {hechas + 1} de {vueltas}). "
                      f"Arréglalo antes de terminar. Final de la salida:\n{cola}"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Hook Stop de loopeable (motor interno, experimental)")
    ap.add_argument("--cmd", default=os.environ.get("LOOPEABLE_STOP_CMD", ""), help="comando de verificación")
    ap.add_argument("--vueltas", type=int, default=int(os.environ.get("LOOPEABLE_STOP_VUELTAS", "5")))
    ap.add_argument("--tiempo", type=int, default=int(os.environ.get("LOOPEABLE_STOP_TIEMPO", "600")),
                    help="segundos por corrida del comando")
    a = ap.parse_args(argv)
    try:
        entrada = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        entrada = {}
    if not isinstance(entrada, dict):
        entrada = {}
    salida = decidir(entrada, a.cmd, a.vueltas, a.tiempo)
    if salida:
        print(json.dumps(salida, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
