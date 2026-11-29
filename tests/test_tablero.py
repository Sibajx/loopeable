"""Tablero web: rechazo de Host ajeno (DNS rebinding) y encabezados de seguridad."""
import base64
import hashlib
import http.client
import re
import threading

import pytest

from loopeable import tablero
from loopeable.tablero import CSP, PAGINA, crear_servidor


@pytest.fixture
def servidor(tmp_path, monkeypatch):
    llamadas = []
    original = tablero.datos

    def datos_espia(raiz):
        llamadas.append(raiz)
        return original(raiz)

    monkeypatch.setattr(tablero, "datos", datos_espia)
    srv = crear_servidor(tmp_path, 0)
    hilo = threading.Thread(target=srv.serve_forever, daemon=True)
    hilo.start()
    try:
        yield srv.server_address[1], llamadas
    finally:
        srv.shutdown()
        srv.server_close()
        hilo.join(timeout=5)


def pedir(puerto, ruta, host):
    c = http.client.HTTPConnection("127.0.0.1", puerto, timeout=5)
    try:
        c.putrequest("GET", ruta, skip_host=True)
        if host is not None:
            c.putheader("Host", host)
        c.endheaders()
        r = c.getresponse()
        r.read()
        return r
    finally:
        c.close()


@pytest.mark.parametrize("ruta", ["/", "/estado.json"])
@pytest.mark.parametrize("host", ["127.0.0.1:{p}", "localhost", "LocalHost:{p}", "127.0.0.1"])
def test_host_local_responde_200_con_encabezados(servidor, ruta, host):
    puerto, _ = servidor
    r = pedir(puerto, ruta, host.format(p=puerto))
    assert r.status == 200
    assert r.getheader("X-Content-Type-Options") == "nosniff"
    assert r.getheader("X-Frame-Options") == "DENY"
    assert r.getheader("Referrer-Policy") == "no-referrer"
    assert r.getheader("Content-Security-Policy") == CSP


@pytest.mark.parametrize("host", ["evil.com", "evil.com:{p}", "EVIL.com:80", "localhost.evil.com", "[::1]:{p}", ""])
def test_host_ajeno_responde_403_sin_leer_datos(servidor, host):
    puerto, llamadas = servidor
    r = pedir(puerto, "/estado.json", host.format(p=puerto))
    assert r.status == 403
    assert llamadas == []


def test_sin_host_responde_403(servidor):
    puerto, llamadas = servidor
    assert pedir(puerto, "/estado.json", None).status == 403
    assert llamadas == []


def test_csp_restrictiva_con_hash_del_script():
    assert "unsafe-eval" not in CSP
    assert "http:" not in CSP and "https:" not in CSP and "*" not in CSP
    assert "connect-src 'self'" in CSP
    assert "default-src 'none'" in CSP and "frame-ancestors 'none'" in CSP
    script = re.search(r"<script>(.*?)</script>", PAGINA, re.S).group(1)
    esperado = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    assert f"script-src 'sha256-{esperado}'" in CSP


def test_csp_sigue_a_la_pagina():
    otra = tablero._csp("<html><script>alert(1)</script></html>")
    assert otra != CSP
    assert base64.b64encode(hashlib.sha256(b"alert(1)").digest()).decode() in otra


def test_host_sin_puerto():
    f = tablero._host_sin_puerto
    assert f("LocalHost:8787") == "localhost"
    assert f("127.0.0.1") == "127.0.0.1"
    assert f("[::1]:8787") == "[::1]"
    assert f(None) == ""


def test_servir_puerto_ocupado_sale_con_mensaje_y_puerto_0_usa_el_real(tmp_path, monkeypatch, capsys):
    ocupado = crear_servidor(tmp_path, 0)
    try:
        with pytest.raises(SystemExit, match="--puerto"):
            tablero.servir(tmp_path, ocupado.server_address[1], abrir=False)
    finally:
        ocupado.server_close()
    for fuera in (70000, -1):   # error de dedo: OverflowError de bind, también con mensaje
        with pytest.raises(SystemExit, match="--puerto"):
            tablero.servir(tmp_path, fuera, abrir=False)

    abiertas = []
    monkeypatch.setattr(tablero.webbrowser, "open", abiertas.append)
    monkeypatch.setattr(tablero.ThreadingHTTPServer, "serve_forever", lambda self: None)
    tablero.servir(tmp_path, 0, abrir=True)
    assert abiertas and ":0/" not in abiertas[0]
    assert abiertas[0] in capsys.readouterr().out


def test_guia_cloudflare_access_cuadra_con_el_tablero():
    """E03: el ejemplo de cloudflared y la unidad del tablero no abren nada fuera de 127.0.0.1 y pasan el Host."""
    from pathlib import Path
    dep = Path(__file__).resolve().parent.parent / "despliegue"
    cfg = re.sub(r"\s*#.*", "", (dep / "cloudflared.yml").read_text())   # sin comentarios
    servicios = re.findall(r"^\s*-?\s*service:\s*(\S+)", cfg, re.M)
    assert servicios[-1] == "http_status:404"                         # la última regla no reenvía nada
    for s in servicios[:-1]:
        assert re.fullmatch(r"http://(127\.0\.0\.1|localhost):\d+", s), s
    hosts = re.findall(r"httpHostHeader:\s*(\S+)", cfg)
    assert hosts and len(hosts) == len(servicios) - 1                 # cada regla al tablero reescribe el Host
    assert all(tablero._host_sin_puerto(h) in tablero.HOSTS_PERMITIDOS for h in hosts)
    assert re.search(r"access:\s*\n\s*required:\s*true", cfg)        # cloudflared exige el JWT de Access

    unidad = (dep / "loopeable-tablero@.service").read_text()
    exec_start = re.search(r"^ExecStart=(.*)$", unidad, re.M).group(1)
    assert " tablero " in exec_start and "--sin-abrir" in exec_start and "0.0.0.0" not in unidad
    assert not re.search(r"^User=root", unidad, re.M)

    guia = (dep / "SERVER.md").read_text()
    for frase in ("Cloudflare Tunnel + Access", "Include → Emails", "httpHostHeader: localhost",
                  "cloudflared.yml", "loopeable-tablero@.service", "trycloudflare.com"):
        assert frase in guia, frase
    assert "--http-host-header" not in guia                           # túnel rápido: sin Access, no se ofrece
    # El bind no cambió: sigue solo en 127.0.0.1.
    srv = crear_servidor(Path("."), 0)
    try:
        assert srv.server_address[0] == "127.0.0.1"
    finally:
        srv.server_close()
