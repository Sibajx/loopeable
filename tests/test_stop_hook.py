"""Motor interno: el hook Stop de skills/loopeable/stop_hook.py con entradas JSON simuladas. Sin Claude ni red."""
import importlib.util
import json
import os
import time
import subprocess
import sys
from pathlib import Path

RUTA = Path(__file__).resolve().parents[1] / "skills" / "loopeable" / "stop_hook.py"
_spec = importlib.util.spec_from_file_location("stop_hook", RUTA)
stop_hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stop_hook)


def _entorno(**extra):
    """Entorno sin el CLAUDE_PROJECT_DIR de quien corre las pruebas (si corren dentro de Claude Code)."""
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    return {**env, **extra}


def _hook(tmp_path, cmd, vueltas=2, sesion="s1", tiempo=30, cwd=None, env=None):
    entrada = {"session_id": sesion, "cwd": str(cwd or tmp_path), "hook_event_name": "Stop", "stop_hook_active": False}
    r = subprocess.run([sys.executable, str(RUTA), "--cmd", cmd, "--vueltas", str(vueltas), "--tiempo", str(tiempo)],
                       input=json.dumps(entrada), capture_output=True, text=True, timeout=60, env=env or _entorno())
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout) if r.stdout.strip() else None


def test_bloquea_mientras_falla_y_deja_parar_al_pasar_el_tope_o_al_pasar(tmp_path):
    falla = f'{sys.executable} -c "import sys; print(\'assert 1 == 2\'); sys.exit(1)"'
    for n in (1, 2):
        s = _hook(tmp_path, falla)
        assert s["decision"] == "block"
        assert f"vuelta {n} de 2" in s["reason"] and "assert 1 == 2" in s["reason"]
    s = _hook(tmp_path, falla)                       # tercera vez: se acabaron las vueltas
    assert "decision" not in s and "2 vueltas" in s["systemMessage"]
    assert _hook(tmp_path, falla)["decision"] == "block"   # el contador se reinició
    assert _hook(tmp_path, f"{sys.executable} -c pass") is None
    assert not (tmp_path / ".loopeable" / "stop-hook" / "s1.json").exists()


def test_sin_comando_o_entrada_rara_deja_parar(tmp_path):
    assert stop_hook.decidir({"cwd": str(tmp_path)}, "", 5) is None
    r = subprocess.run([sys.executable, str(RUTA), "--cmd", "false"], input="no es json",
                       capture_output=True, text=True, timeout=60, cwd=tmp_path, env=_entorno())
    assert r.returncode == 0 and json.loads(r.stdout)["decision"] == "block"


def test_session_id_no_escapa_de_la_carpeta(tmp_path):
    ruta = stop_hook._archivo(str(tmp_path), "../../etc/x")
    assert ruta.parent == tmp_path / ".loopeable" / "stop-hook"


def test_salida_que_no_es_utf8_no_tumba_el_hook(tmp_path):
    s = _hook(tmp_path, "printf 'antes \\377\\376 despues'; exit 1")
    assert s["decision"] == "block" and "antes" in s["reason"] and "despues" in s["reason"]


def test_tope_de_tiempo_mata_el_grupo_y_no_espera_a_procesos_separados(tmp_path):
    t0 = time.monotonic()
    s = _hook(tmp_path, "echo empieza; sleep 5", tiempo=1)
    assert s["decision"] == "block" and "código 124" in s["reason"] and "empieza" in s["reason"]
    assert "se pasó de 1 s" in s["reason"]
    # un nieto que se separa con setsid y hereda el pipe: no se le espera y se informa el código real
    separado = f'{sys.executable} -c "import os, time; os.setsid(); time.sleep(8)" & exit 1'
    s = _hook(tmp_path, separado, tiempo=1)
    assert s["decision"] == "block" and "código 1," in s["reason"]
    assert time.monotonic() - t0 < 8


def test_usa_la_raiz_del_proyecto_aunque_la_sesion_haga_cd(tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    env = _entorno(CLAUDE_PROJECT_DIR=str(tmp_path))
    falla = f'{sys.executable} -c "import os, sys; print(\'en\', os.getcwd()); sys.exit(1)"'
    s = _hook(tmp_path, falla, cwd=sub, env=env)
    assert f"en {tmp_path}\n" in s["reason"] and "vuelta 1 de 2" in s["reason"]
    assert (tmp_path / ".loopeable" / "stop-hook" / "s1.json").exists() and not (sub / ".loopeable").exists()
    assert "vuelta 2 de 2" in _hook(tmp_path, falla, cwd=tmp_path, env=env)["reason"]   # el contador no se reinicia


def test_sin_credenciales_en_el_entorno_y_tokens_tapados_en_la_salida(tmp_path):
    # Q13 (seguridad BAJO 12): el comando recibía {**os.environ} entero y la cola de su salida volvía al modelo.
    # Ahora el entorno se filtra como en verificar.py (CREDENCIAL) y los tokens con forma conocida se tapan.
    from loopeable import verificar
    assert stop_hook.CREDENCIAL.pattern == verificar.CREDENCIAL.pattern
    tokens = ["sk-ant-api03-" + "a" * 30, "ghp_" + "B" * 36, "github_pat_" + "C1_" * 10, "xoxb-123-456-" + "d" * 12,
              "bot123456789:" + "AAE" * 10, "Bearer " + "e.f-g" * 6]
    (tmp_path / "tokens.txt").write_text("\n".join(tokens) + "\n")     # fuera del comando, que también se muestra
    env = _entorno(LOOPEABLE_SECRET_X="var-secreta-1", MI_TOKEN="var-secreta-2", OTRA="se-ve")
    salida = _hook(tmp_path, 'cat tokens.txt; echo "v=$LOOPEABLE_SECRET_X/$MI_TOKEN/$OTRA"; exit 1', env=env)
    razon = salida["reason"]
    assert "v=//se-ve" in razon
    for t in tokens:
        assert t not in razon, t
        assert t[:4] in razon                             # queda el prefijo, para saber qué se tapó
    assert razon.count("[REDACTADO]") == len(tokens)


def test_patrones_del_hook_iguales_a_los_de_loopeable():
    # El hook va suelto y lleva su copia de los patrones de loopeable/redactar.py: no pueden separarse.
    from loopeable import redactar
    assert [(p.pattern, p.flags) for p in stop_hook.PATRONES] == [(p.pattern, p.flags) for p in redactar.PATRONES]
