"""`loopeable correr --cada`: parseo del intervalo y repetición con IA falsa y reloj simulado (sin dormir de verdad)."""
import asyncio
import json

import pytest

from test_orquestador import estados, repo  # noqa: F401  (fija LOOPEABLE_IA_FALSA)

from loopeable import cada, config
from loopeable.cli import main
from loopeable.orquestador import Orquestador


@pytest.mark.parametrize("texto,seg", [("2h", 7200), ("30m", 1800), ("1h30m", 5400), ("1d", 86400),
                                       (" 5M ", 300), ("300s", 300), ("7d", 7 * 86400)])
def test_intervalo_valido(texto, seg):
    assert cada.intervalo(texto) == seg


@pytest.mark.parametrize("texto", ["", "2", "h", "2x", "2h 30m", "-2h", "1h1h", "1.5h", "2h;rm", "4m", "299s",
                                   "8d", "0h"])
def test_intervalo_invalido(texto):
    with pytest.raises(ValueError, match="--cada"):
        cada.intervalo(texto)


def test_cli_rechaza_intervalo_y_vueltas_malos(tmp_path):
    for args in (["correr", "--cada", "1m"], ["correr", "--vueltas", "2"], ["correr", "--cada", "2h", "--vueltas", "-1"]):
        with pytest.raises(SystemExit) as e:
            main(["-C", str(tmp_path), *args])
        assert "--cada" in str(e.value.code) or "--vueltas" in str(e.value.code)
    assert not (tmp_path / ".loopeable").exists()        # cortó antes de tocar nada


class Reloj:
    """Reloj y sleep simulados: dormir solo avanza el tiempo y deja correr un gancho (lo que pasa mientras espera)."""
    def __init__(self, gancho=lambda t: None):
        self.t, self.dormido, self.gancho = 0.0, [], gancho

    def __call__(self):
        return self.t

    async def dormir(self, s):
        self.dormido.append(s)
        self.t += s
        self.gancho(self.t)


def _vuelta(r, avisos=None):
    anterior = [None]                                     # como la vuelta de cli.main

    async def vuelta():
        o = Orquestador(r, config.cargar(r), log=lambda *_: None)
        o.callar_vacia, o.anterior = True, anterior[0]
        if avisos is not None:
            o.avisar = lambda titulo, texto, urgente=False: avisos.append(titulo)
        res = anterior[0] = await o.correr()
        return res
    return vuelta


def test_repite_planea_lo_nuevo_y_respeta_parar_mientras_espera(tmp_path):
    r = repo(tmp_path, [{"titulo": "escribe a.txt uno"}])
    parar = r / ".loopeable" / "PARAR"
    bandeja = r / ".loopeable" / "bandeja"
    plan = {"tareas": [{"titulo": "escribe b.txt dos", "prioridad": 2, "descripcion": "d", "criterios": ["c"]}]}

    def gancho(t):
        if t == 1800:                                     # llega algo nuevo durante la primera espera
            (bandeja / "mas.md").write_text("Más\n```json\n" + json.dumps(plan) + "\n```\n")
        if t >= 3600 + 600:                               # `loopeable parar` durante la segunda espera
            parar.touch()

    reloj, avisos, logs = Reloj(gancho), [], []
    res = asyncio.run(cada.repetir(_vuelta(r, avisos), 3600, parar, dormir=reloj.dormir, reloj=reloj, log=logs.append))

    assert len(res) == 2                                  # la tercera vuelta no arrancó: PARAR llegó esperando
    assert [x["motivo"] for x in res] == ["sin tareas pendientes"] * 2
    from loopeable.estado import Estado
    assert estados(Estado(r / ".loopeable")) == {"escribe a.txt uno": "HECHA", "escribe b.txt dos": "HECHA"}
    assert parar.exists()                                 # nadie lo borró: la próxima corrida a mano lo limpia
    assert max(reloj.dormido) <= cada.MIRAR_CADA          # mira PARAR seguido, no duerme la hora entera
    assert reloj.t < 3600 + 600 + cada.MIRAR_CADA + 1     # cortó en cuanto apareció
    assert any("pediste parar" in l for l in logs)
    assert avisos.count("loopeable terminó") == 2         # las dos vueltas trabajaron


def test_vuelta_vacia_no_avisa_y_parar_durante_la_vuelta_corta_el_bucle(tmp_path):
    r = repo(tmp_path, [{"titulo": "escribe a.txt uno"}])
    parar = r / ".loopeable" / "PARAR"
    parar.touch()                                         # PARAR viejo de otra corrida: no frena la primera
    reloj, avisos = Reloj(), []
    asyncio.run(cada.repetir(_vuelta(r, avisos), 600, parar, vueltas=2, dormir=reloj.dormir, reloj=reloj,
                             log=lambda *_: None))
    assert avisos == ["loopeable terminó"]                # la segunda vuelta no tenía nada: sin aviso

    vuelta = _vuelta(r)

    async def vuelta_que_para():                          # `parar` llega mientras corre: preparar() de la vuelta
        res = await vuelta()                              # siguiente lo borraría, así que se mira tras la vuelta
        parar.touch()
        return res
    res = asyncio.run(cada.repetir(vuelta_que_para, 600, parar, dormir=reloj.dormir, reloj=reloj, log=lambda *_: None))
    assert len(res) == 1


def test_vuelta_sin_sesiones_igual_a_la_anterior_no_avisa(tmp_path):
    # revisión E08: con tareas que esperan una DECISIÓN el motivo no es «sin tareas pendientes», y cada intervalo
    # volvía a mandar «loopeable terminó» aunque nada había cambiado
    r = repo(tmp_path, [{"titulo": "pregunta"}, {"titulo": "escribe b.txt dos", "depende_de": ["pregunta"]}])
    reloj, avisos = Reloj(), []
    res = asyncio.run(cada.repetir(_vuelta(r, avisos), 600, r / ".loopeable" / "PARAR", vueltas=3,
                                   dormir=reloj.dormir, reloj=reloj, log=lambda *_: None))
    assert len(res) == 3 and all(x["motivo"].startswith("sin tareas que se puedan correr") for x in res)
    assert res[1]["tareas"] == res[2]["tareas"] == res[0]["tareas"]
    assert avisos.count("loopeable terminó") == 1         # solo la primera, que sí trabajó


def test_sin_presupuesto_no_repite(tmp_path):
    r = repo(tmp_path, [{"titulo": "caro x.txt"}], limites={"usd": 0.4, "usd_por_sesion": 0.4,
                                                              "usd_minimo_sesion": 0.2})
    reloj = Reloj()
    res = asyncio.run(cada.repetir(_vuelta(r), 600, r / ".loopeable" / "PARAR", dormir=reloj.dormir, reloj=reloj,
                                   log=lambda *_: None))
    assert len(res) == 1 and res[0]["motivo"].startswith("presupuesto agotado")
    assert reloj.dormido == []


def test_saldo_insuficiente_para_una_tarea_no_repite(tmp_path):
    # revisión E08: lo que queda da el mínimo general (freno() no corta) pero no el de T01, que subió con lo que ya
    # costó su sesión anterior. Cada vuelta acababa en «saldo insuficiente» sin gastar y avisaba para siempre.
    r = repo(tmp_path, [{"titulo": "escribe a.txt uno"}], aprobar=True, limites={"usd": 3})
    orq = Orquestador(r, config.cargar(r), log=lambda *_: None)
    asyncio.run(orq.correr())                             # planea y espera el OK
    orq.est.evento("T01", "implementador", "2.500 USD")   # el intento anterior costó 2.50: su mínimo es 2.50
    orq.est.cambiar("T01", estado="PENDIENTE")
    orq.est.sumar_costo_extra(1.0)                        # quedan ~1.99: da el mínimo general (1.5), no el de T01
    orq.soltar_candado()
    reloj, logs = Reloj(), []
    res = asyncio.run(cada.repetir(_vuelta(r), 600, r / ".loopeable" / "PARAR", vueltas=3, dormir=reloj.dormir,
                                   reloj=reloj, log=logs.append))
    assert len(res) == 1 and res[0]["motivo"].startswith("saldo insuficiente")
    assert reloj.dormido == [] and any("No repito: saldo insuficiente" in l for l in logs)


def test_timer_de_modo_noche_lanza_el_servicio_y_no_recupera_noches():
    from pathlib import Path
    dep = Path(__file__).resolve().parent.parent / "despliegue"
    timer = (dep / "loopeable-noche@.timer").read_text()
    assert "Unit=loopeable@%i.service" in timer and (dep / "loopeable@.service").exists()
    assert "Persistent=false" in timer and "OnCalendar=" in timer and "WantedBy=timers.target" in timer
    assert "loopeable-noche@.timer" in (dep / "SERVER.md").read_text()


def test_toml_cambiado_entre_vueltas_avisa_y_no_repite(tmp_path):
    # seguridad ALTO 2: cada vuelta releía loopeable.toml, así que un cambio que se coló al árbol (un merge, un
    # agente con un comando armado) mandaba en la vuelta siguiente: límites, rutas, pruebas. Ahora avisa y para.
    r = repo(tmp_path, [{"titulo": "escribe a.txt uno"}])
    avisos, creados, logs = [], [], []

    def crear():
        o = Orquestador(r, config.cargar(r), log=lambda *_: None)
        o.avisar = lambda titulo, texto, urgente=False: avisos.append((titulo, urgente))
        creados.append(o)
        return o

    def gancho(t):
        if t >= 300:                                      # durante la primera espera
            (r / config.ARCHIVO).write_text((r / config.ARCHIVO).read_text().replace("usd = 5", "usd = 500"))

    reloj = Reloj(gancho)
    vuelta = cada.vuelta_de(r, crear, crear(), mostrar=logs.append)
    res = asyncio.run(cada.repetir(vuelta, 600, r / ".loopeable" / "PARAR", vueltas=3, dormir=reloj.dormir,
                                   reloj=reloj, log=logs.append))
    assert len(res) == 2 and res[1]["motivo"].startswith(cada.TOML_CAMBIO)
    assert len(creados) == 1                              # la segunda vuelta no armó otro orquestador
    assert ("loopeable: --cada se detuvo", True) in avisos
    assert any("No repito" in str(l) and cada.TOML_CAMBIO in str(l) for l in logs)
