"""Motor interno: el hook Stop de skills/loopeable/stop_hook.py con entradas JSON simuladas. Sin Claude ni red."""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

RUTA = Path(__file__).resolve().parents[1] / "skills" / "loopeable" / "stop_hook.py"
_spec = importlib.util.spec_from_file_location("stop_hook", RUTA)
stop_hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stop_hook)


def _hook(tmp_path, cmd, vueltas=2, sesion="s1"):
    entrada = {"session_id": sesion, "cwd": str(tmp_path), "hook_event_name": "Stop", "stop_hook_active": False}
    r = subprocess.run([sys.executable, str(RUTA), "--cmd", cmd, "--vueltas", str(vueltas), "--tiempo", "30"],
                       input=json.dumps(entrada), capture_output=True, text=True, timeout=60)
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
                       capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert r.returncode == 0 and json.loads(r.stdout)["decision"] == "block"


def test_session_id_no_escapa_de_la_carpeta(tmp_path):
    ruta = stop_hook._archivo(str(tmp_path), "../../etc/x")
    assert ruta.parent == tmp_path / ".loopeable" / "stop-hook"


def test_salida_que_no_es_utf8_no_tumba_el_hook(tmp_path):
    s = _hook(tmp_path, "printf 'antes \\377\\376 despues'; exit 1")
    assert s["decision"] == "block" and "antes" in s["reason"] and "despues" in s["reason"]
