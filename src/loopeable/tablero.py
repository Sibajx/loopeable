"""`loopeable tablero`: una página local que muestra el avance en vivo (se actualiza sola cada 3 s).

Solo escucha en 127.0.0.1 y solo lee .loopeable/estado.db: no puede cambiar nada de la corrida.
Para verla desde el celular, ponla detrás de un túnel con Cloudflare Access (ver despliegue/SERVER.md).

Contra DNS rebinding, solo responde si el encabezado Host es 127.0.0.1 o localhost (con o sin puerto); si no, 403.
Por eso el túnel tiene que reescribir el Host: en cloudflared, `originRequest: httpHostHeader: localhost` en el
ingress, o `--http-host-header localhost` en la línea de comandos.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import time
import tomllib
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .estado import Estado

PAGINA = r"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>loopeable</title>
<style>
:root{--bg:#0f1115;--card:#171a21;--borde:#262b36;--txt:#e6e8ee;--sub:#8b93a7;--ok:#3fb950;--run:#58a6ff;
--warn:#d29922;--bad:#f85149;--q:#bc8cff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--txt);font:14px/1.45 system-ui,sans-serif}
header{padding:18px 22px;border-bottom:1px solid var(--borde);display:flex;gap:14px;align-items:baseline;flex-wrap:wrap}
h1{font-size:18px;margin:0}.sub{color:var(--sub);font-size:13px}
main{padding:18px 22px;display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(200px,1fr))}
.card{background:var(--card);border:1px solid var(--borde);border-radius:10px;padding:14px 16px}
.big{font-size:26px;font-weight:600;margin-top:2px}.barra{height:8px;background:#222733;border-radius:6px;overflow:hidden;margin-top:10px}
.barra>div{height:100%;transition:width .5s}.ancho{grid-column:1/-1}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--borde);vertical-align:top}
th{color:var(--sub);font-weight:500;font-size:12px}td.n{text-align:right;font-variant-numeric:tabular-nums}
.chip{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;border:1px solid currentColor;white-space:nowrap}
.HECHA{color:var(--ok)}.EN_CURSO{color:var(--run)}.PENDIENTE,.PROPUESTA{color:var(--sub)}.DECISIÓN{color:var(--q)}
.FALLÓ,.ESTANCADA,.NO_PUDE{color:var(--bad)}.nota{color:var(--sub);font-size:12px;max-width:520px}
.ev{font-family:ui-monospace,monospace;font-size:12px;color:var(--sub);max-height:260px;overflow:auto}
.ev div{white-space:pre-wrap;padding:2px 0;border-bottom:1px dashed #1f2430}.vivo{width:8px;height:8px;border-radius:50%;background:var(--ok);display:inline-block;margin-right:6px}
.alerta{border-color:var(--q)}.ev .rechazo{color:var(--warn)}
</style></head><body>
<header><h1>🔁 loopeable</h1><span class="sub" id="rama"></span><span class="sub" id="act"></span></header>
<main>
  <div class="card"><div class="sub">Tareas hechas</div><div class="big" id="hechas">–</div><div class="barra"><div id="bh" style="background:var(--ok);width:0"></div></div></div>
  <div class="card"><div class="sub" id="lgasto">Gasto</div><div class="big" id="gasto">–</div><div class="barra"><div id="bg" style="background:var(--warn);width:0"></div></div></div>
  <div class="card"><div class="sub">Loops corriendo ahora</div><div class="big" id="corriendo">–</div></div>
  <div class="card" id="cdec"><div class="sub">Esperan tu decisión</div><div class="big" id="dec">–</div></div>
  <div class="card ancho"><table><thead><tr><th>ID</th><th>Tarea</th><th>Estado</th><th>Prio</th><th class="n" title="sesiones del implementador (intento actual entre paréntesis)">Vueltas</th><th class="n">USD</th><th class="n" title="tiempo en curso">Duración</th><th>Nota</th></tr></thead><tbody id="filas"></tbody></table></div>
  <div class="card ancho"><div class="sub" style="margin-bottom:6px">Últimos eventos</div><div class="ev" id="ev"></div></div>
</main>
<script>
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const hora=t=>new Date(t*1000).toLocaleTimeString();
const dur=s=>s<60?Math.round(s)+" s":s<3600?Math.floor(s/60)+" min":Math.floor(s/3600)+" h "+Math.floor(s%3600/60)+" min";
const met=m=>{if(!m)return "";const r=Object.entries(m.rechazos).map(([k,n])=>k+" "+n).join(" · ");
  const mo=Object.entries(m.modelos).map(([k,v])=>k+" "+v.join(", ")).join(" · ");
  return (r?`<div>rechazos: ${esc(r)}</div>`:"")+(mo?`<div>modelos: ${esc(mo)}</div>`:"")};
async function tick(){
  try{
    const d=await (await fetch("estado.json",{cache:"no-store"})).json();
    const ts=d.tareas, n=ts.length, h=ts.filter(t=>t.estado==="HECHA").length;
    document.getElementById("rama").textContent=d.rama?("rama "+d.rama):"sin corrida todavía";
    document.getElementById("act").innerHTML='<span class="vivo"></span>actualizado '+new Date().toLocaleTimeString();
    document.getElementById("hechas").textContent=h+" / "+n;
    document.getElementById("bh").style.width=(n?100*h/n:0)+"%";
    document.getElementById("lgasto").textContent=d.modo==="api"?"Gasto (créditos de API)":"Consumo del plan (equivalente en USD de API)";
    document.getElementById("gasto").textContent="$"+d.gasto_usd.toFixed(2)+(d.tope_usd?" / $"+d.tope_usd:"");
    document.getElementById("bg").style.width=(d.tope_usd?Math.min(100,100*d.gasto_usd/d.tope_usd):0)+"%";
    document.getElementById("corriendo").textContent=ts.filter(t=>t.estado==="EN_CURSO").length;
    const dec=ts.filter(t=>t.estado==="DECISIÓN").length;
    document.getElementById("dec").textContent=dec;document.getElementById("cdec").classList.toggle("alerta",dec>0);
    document.getElementById("filas").innerHTML=ts.map(t=>`<tr><td>${esc(t.id)}</td><td>${esc(t.titulo)}${t.padre?` <span class="sub">↳ ${esc(t.padre)}</span>`:""}</td>
      <td><span class="chip ${esc(t.estado)}">${esc(t.estado)}</span></td><td>${t.prioridad}</td>
      <td class="n">${t.metricas.vueltas} (${t.intentos})</td><td class="n">${t.costo.toFixed(2)}</td>
      <td class="n">${t.metricas.duracion_s?dur(t.metricas.duracion_s):"–"}</td>
      <td class="nota">${esc(t.nota).slice(0,220)}${met(t.metricas)}</td></tr>`).join("")||'<tr><td colspan="8" class="sub">Sin tareas todavía.</td></tr>';
    document.getElementById("ev").innerHTML=d.eventos.map(e=>`<div class="${e.tipo==="rechazo"?"rechazo":""}">${hora(e.ts)} · ${esc(e.tarea)} · ${esc(e.tipo)} ${esc(e.texto.slice(0,e.tipo==="rechazo"?700:160))}</div>`).join("");
  }catch(e){document.getElementById("act").textContent="sin conexión con loopeable tablero"}
}
tick();setInterval(tick,3000);
</script></body></html>"""


def _csp(pagina: str) -> str:
    """CSP restrictiva: el único script permitido es el <script> en línea de la página, por su hash sha256."""
    m = re.search(r"<script>(.*?)</script>", pagina, re.S)
    hashes = ""
    if m:
        digest = base64.b64encode(hashlib.sha256(m.group(1).encode()).digest()).decode()
        hashes = f" 'sha256-{digest}'"
    return (f"default-src 'none'; script-src{hashes}; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


CSP = _csp(PAGINA)
HOSTS_PERMITIDOS = ("127.0.0.1", "localhost")
ENCABEZADOS_SEGURIDAD = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": CSP,
}


def _host_sin_puerto(host: str | None) -> str:
    """'LocalHost:8787' -> 'localhost'; '[::1]:8787' -> '[::1]'. Vacío si no hay Host."""
    host = (host or "").strip().lower()
    if host.startswith("["):
        fin = host.find("]")
        return host[: fin + 1] if fin != -1 else host
    return host.rsplit(":", 1)[0] if ":" in host else host


def datos(raiz: Path) -> dict:
    tope, modo = None, "plan"
    cfg = raiz / "loopeable.toml"
    if cfg.exists():
        try:
            c = tomllib.loads(cfg.read_text())
            tope = c.get("limites", {}).get("usd", 20)
            modo = c.get("cuenta", {}).get("modo", "plan")
        except tomllib.TOMLDecodeError:
            pass
    if not (raiz / ".loopeable" / "estado.db").exists():  # solo lee: no crea .loopeable en cada petición
        return {"rama": None, "modo": modo, "gasto_usd": 0.0, "tope_usd": tope, "tareas": [], "eventos": [],
                "ahora": time.time()}
    est = Estado(raiz / ".loopeable")
    ts = est.todas()
    metricas = est.metricas(ts)
    for t in ts:
        t.pop("cuerpo", None)
        t["metricas"] = metricas[t["id"]]
    return {"rama": est.meta("rama"), "modo": modo, "gasto_usd": est.gasto_total(), "tope_usd": tope, "tareas": ts,
            "eventos": est.eventos(limite=40), "ahora": time.time()}


class Manejador(BaseHTTPRequestHandler):
    raiz: Path  # la fija crear_servidor() en una subclase

    def do_GET(self):
        # Antes que nada, el Host: una página ajena con DNS rebinding llega con su propio nombre de dominio.
        if _host_sin_puerto(self.headers.get("Host")) not in HOSTS_PERMITIDOS:
            self.send_error(403)
            return
        if self.path.startswith("/estado.json"):
            cuerpo, tipo = json.dumps(datos(self.raiz), ensure_ascii=False).encode(), "application/json"
        elif self.path in ("/", "/index.html"):
            cuerpo, tipo = PAGINA.encode(), "text/html; charset=utf-8"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", tipo)
        self.send_header("Cache-Control", "no-store")
        for k, v in ENCABEZADOS_SEGURIDAD.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(cuerpo)

    def log_message(self, *a):
        pass


def crear_servidor(raiz: Path, puerto: int) -> ThreadingHTTPServer:
    """Servidor del tablero sobre 127.0.0.1 (puerto 0 = uno libre). No lo arranca: eso es serve_forever()."""
    manejador = type("ManejadorTablero", (Manejador,), {"raiz": raiz})
    return ThreadingHTTPServer(("127.0.0.1", puerto), manejador)


def servir(raiz: Path, puerto: int = 8787, abrir: bool = True):
    try:
        srv = crear_servidor(raiz, puerto)
    except (OSError, OverflowError) as e:  # ocupado, sin permiso o fuera de 0-65535: mensaje, no traceback
        raise SystemExit(f"No se pudo abrir el tablero en el puerto {puerto}: {str(getattr(e, 'strerror', None) or e).rstrip('.')}. "
                         "Usa otro con --puerto N (0 = uno libre).")
    url = f"http://127.0.0.1:{srv.server_address[1]}/"   # el real: con --puerto 0 lo elige el sistema
    print(f"Tablero en {url}  (Ctrl+C para cerrarlo; la corrida sigue aunque lo cierres)")
    if abrir:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
