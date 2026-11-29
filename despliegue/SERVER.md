# loopeable en un server (24/7)

Un loop de horas no debería vivir en tu laptop: si se duerme, se detiene. En un server Linux con Docker queda
corriendo aunque cierres todo, y te avisa al celular.

## Una vez

```bash
sudo mkdir -p /srv/loopeable/proyectos && sudo chown -R $USER /srv/loopeable
git clone https://github.com/Sibajx/loopeable /srv/loopeable/loopeable
docker compose -f /srv/loopeable/loopeable/docker/compose.yml build

# Credenciales: en tu máquina corre `claude setup-token` y copia el token
sudo install -m 600 /dev/null /srv/loopeable/secretos.env
echo 'CLAUDE_CODE_OAUTH_TOKEN=...' | sudo tee -a /srv/loopeable/secretos.env >/dev/null

sudo cp /srv/loopeable/loopeable/despliegue/loopeable@.service /etc/systemd/system/
sudo systemctl daemon-reload
```

## Por proyecto

```bash
git clone https://github.com/Sibajx/Security-Suite /srv/loopeable/proyectos/security-suite
cd /srv/loopeable/proyectos/security-suite
cp /srv/loopeable/loopeable/ejemplos/security-suite/loopeable.toml .
git add loopeable.toml && git commit -m "loopeable: configuración"
mkdir -p .loopeable/bandeja && cp /srv/loopeable/loopeable/ejemplos/security-suite/bandeja/*.md .loopeable/bandeja/

# 1) planear y revisar el plan
PROYECTO=$PWD docker compose -f /srv/loopeable/loopeable/docker/compose.yml run --rm loopeable planear
PROYECTO=$PWD docker compose -f /srv/loopeable/loopeable/docker/compose.yml run --rm loopeable aprobar todas
# 2) dejarlo trabajando
sudo systemctl start loopeable@security-suite
journalctl -u loopeable@security-suite -f
```

Para pararlo: `loopeable parar` (dentro del contenedor o creando `.loopeable/PARAR`) termina al acabar las
sesiones en curso. `sudo systemctl stop loopeable@security-suite` pide lo mismo, espera hasta 10 min y luego
corta como Ctrl-C (las tareas en curso guardan su WIP y vuelven a la cola); al final detiene el contenedor
siempre, así no queda un loop huérfano trabajando sobre el repo.

## Modo noche (timer de systemd)

```bash
sudo cp /srv/loopeable/loopeable/despliegue/loopeable-noche@.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now loopeable-noche@security-suite.timer
systemctl list-timers 'loopeable-noche@*'
```

Cada noche a las 23:00 (más hasta 5 min al azar) arranca `loopeable@security-suite`, la misma unidad de arriba.
Pon `horas` en `[limites]` para que termine antes de que empieces a trabajar (p. ej. `horas = 7`); `usd` es del
proyecto entero, no por noche: súbelo cuando quieras que siga gastando. Si ya está corriendo, systemd no lanza otra;
una noche perdida (server apagado) no se recupera de día (`Persistent=false`). Cambia la hora con
`sudo systemctl edit loopeable-noche@security-suite.timer` (`[Timer]`, `OnCalendar=` vacío y luego el nuevo).
Para apagarlo: `sudo systemctl disable --now loopeable-noche@security-suite.timer`.

Sin timer, `correr --cada 2h` repite dentro del mismo contenedor hasta `parar`; para eso cambia `correr` por
`correr --cada 2h` en `ExecStart` de una copia de `loopeable@.service`.

## Verlo desde el celular

- **Avisos:** pon `ntfy_env = "NTFY_URL"` en `[avisos]` y la URL en el archivo de avisos (ver abajo), con
  `NTFY_URL=https://ntfy.sh/<tema-largo-y-secreto>`; suscríbete a ese tema en la app ntfy. La URL es un secreto
  (quien conoce el tema lee y escribe en él): no la escribas en `loopeable.toml` con `ntfy = "..."`, que queda en
  git. Te llega el plan listo, cada ❓ decisión, cada tarea que se atora y el resumen final. El firewall abre el
  dominio de ntfy (o Telegram) solo si `[avisos]` lo usa. La URL de ntfy y el token de Telegram van en un archivo
  aparte (`LOOPEABLE_AVISOS_ENV=/srv/loopeable/avisos.env` en `secretos.env`; el archivo con chmod 600 y
  `NTFY_URL=...` y/o `TELEGRAM_TOKEN=...`), no en `secretos.env`: así los agentes no los ven.

  ```bash
  sudo install -m 600 /dev/null /srv/loopeable/avisos.env
  echo 'NTFY_URL=https://ntfy.sh/<tema-largo-y-secreto>' | sudo tee -a /srv/loopeable/avisos.env >/dev/null
  echo 'LOOPEABLE_AVISOS_ENV=/srv/loopeable/avisos.env' | sudo tee -a /srv/loopeable/secretos.env >/dev/null
  ```

  Puedes usar el nombre que quieras en `ntfy_env`: `entrada.sh` saca del entorno de los agentes todo nombre definido
  en ese archivo y los que el toml pone en `ntfy_env`, `telegram_token_env` y `[notion] token_env`, y se los pasa a
  loopeable por un descriptor. Si alguno siguiera en el entorno, o un valor trae un salto de línea, no arranca. La
  configuración del CLI y del sistema que pongas en ese archivo (`ANTHROPIC_*`, `CLAUDE_*`, `DISABLE_*`, `TZ`, `LANG`,
  `LC_*`, proxies) se queda en el entorno (los agentes la ven) y lo dice al arrancar: no pongas ahí un secreto con
  esos nombres si no es para el CLI.
- **Tablero:** `.loopeable/TABLERO.md` se actualiza en cada cambio (por SSH: `loopeable estado`). Para verlo por web
  en vivo, sigue «Tablero desde el celular» (abajo): `loopeable tablero` detrás de Cloudflare Tunnel + Access.
  Nunca lo publiques sin Access: incluye nombres de archivos y notas de tu código.
- **Contestar una decisión:** `loopeable responder T03 "Mercado Pago"` (por SSH) y vuelve a arrancar el servicio.

## Tablero desde el celular (Cloudflare Tunnel + Access)

`loopeable tablero` es de solo lectura, escucha solo en `127.0.0.1` y responde 403 a cualquier `Host` que no sea
`127.0.0.1` ni `localhost` (contra DNS rebinding). No cambies eso: lo saca del server un túnel `cloudflared` que corre
en el mismo server, y Cloudflare Access pide tu correo antes de dejar pasar a nadie. No abre puertos en el firewall
del server. Necesitas un dominio en Cloudflare (plan gratis) y Zero Trust activado (gratis hasta 50 usuarios).

1. **El tablero en el host, no en Docker.** Dentro del contenedor, `127.0.0.1` es el del contenedor y el túnel no lo
   alcanza; correrlo con `--network host` aplicaría el firewall del contenedor al server. El tablero solo lee
   `estado.db`, así que no necesita la caja. Como el dueño de `/srv/loopeable` (el mismo uid con que el contenedor
   escribe `.loopeable/`; necesita [uv](https://docs.astral.sh/uv/) en el host):

   ```bash
   uv tool install /srv/loopeable/loopeable
   mkdir -p ~/.config/systemd/user
   cp /srv/loopeable/loopeable/despliegue/loopeable-tablero@.service ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now loopeable-tablero@security-suite
   sudo loginctl enable-linger $USER      # que siga vivo sin sesión SSH abierta
   curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8787/                    # 200
   curl -s -o /dev/null -w '%{http_code}\n' -H 'Host: evil.com' http://127.0.0.1:8787/ # 403
   ```

   Tras actualizar el repo, `uv tool install --reinstall /srv/loopeable/loopeable` y
   `systemctl --user restart loopeable-tablero@security-suite`.

2. **Primero Access, después el túnel.** Así el hostname nunca queda abierto ni un minuto. En
   [one.dash.cloudflare.com](https://one.dash.cloudflare.com): *Access → Applications → Add an application →
   Self-hosted*.
   - Nombre: `loopeable`; dominio público: `tablero.tu-dominio.com` (el mismo del túnel); sesión: 24 h o menos.
   - Política: acción **Allow**, regla **Include → Emails** con tu correo (uno por línea si son varios). No uses
     «Everyone» ni dominios de correo enteros (`@gmail.com` deja entrar a cualquiera con Gmail).
   - Método de login: **One-time PIN** (te llega un código al correo) basta; Google o GitHub también sirven.
   - Guarda la aplicación y copia su **Application Audience (AUD) Tag** (en la configuración de la aplicación) y el
     nombre de tu equipo (lo que va antes de `.cloudflareaccess.com` en la página de login de Access).

3. **Instalar `cloudflared` y crear el túnel** (con nombre; los túneles rápidos `trycloudflare.com` no admiten
   Access: nunca los uses para el tablero):

   ```bash
   sudo mkdir -p --mode=0755 /usr/share/keyrings
   curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg | sudo tee /usr/share/keyrings/cloudflare-main.gpg >/dev/null
   echo 'deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main' \
     | sudo tee /etc/apt/sources.list.d/cloudflared.list
   sudo apt-get update && sudo apt-get install cloudflared

   cloudflared tunnel login                      # abre una URL: elige tu dominio; deja ~/.cloudflared/cert.pem
   cloudflared tunnel create loopeable           # imprime el UUID y crea ~/.cloudflared/<UUID>.json
   sudo mkdir -p /etc/cloudflared
   sudo install -m 600 ~/.cloudflared/<UUID>.json /etc/cloudflared/
   sudo install -m 644 /srv/loopeable/loopeable/despliegue/cloudflared.yml /etc/cloudflared/config.yml
   sudoedit /etc/cloudflared/config.yml          # UUID, hostname, equipo y AUD del paso 2
   cloudflared tunnel ingress validate --config /etc/cloudflared/config.yml
   cloudflared tunnel route dns loopeable tablero.tu-dominio.com
   sudo cloudflared service install              # servicio systemd que usa /etc/cloudflared/config.yml
   ```

   Lo que importa del [ejemplo](cloudflared.yml): `service: http://127.0.0.1:8787` (mismo server),
   `httpHostHeader: localhost` (si falta, el tablero responde 403 a todo), `access: required: true` con tu equipo y
   el AUD (cloudflared rechaza lo que no traiga un login válido de Access, aunque alguien borre o afloje la política)
   y la última regla `http_status:404`.

4. **Comprobar.**
   - `curl -sI https://tablero.tu-dominio.com` sin login da `302` hacia `<tu-equipo>.cloudflareaccess.com`. Si da
     `200`, para el túnel (`sudo systemctl stop cloudflared`) y revisa la aplicación de Access.
   - En el celular, abre la URL, pon tu correo y el código: ves el tablero, que se actualiza cada 3 s.
   - Si ves `403` de Python después del login, falta `httpHostHeader: localhost`; si ves `502`, el tablero no está
     corriendo (`systemctl --user status loopeable-tablero@security-suite`).

Otro proyecto a la vez: su propia instancia del servicio con otro puerto (`systemctl --user edit` y
`Environment=PUERTO=8788`), otra regla en el `ingress` con su hostname y otra aplicación de Access para ese hostname
(o agrega el hostname a la misma aplicación). Si los dos usan `[control] telegram = true`, cada uno necesita su propio
bot (token y `telegram_token_env` distintos): con uno compartido, cada instancia se come las órdenes de la otra y
`aprobar T01` podría aprobar la T01 equivocada.

## Lo que el firewall no impide

El firewall del contenedor (`docker/firewall.sh`) limita a dónde se sale, pero no impide que un agente con una
inyección de prompt saque datos del proyecto montado:
- **DNS:** las consultas al resolvedor de Docker quedan abiertas para cualquier nombre (si no, nada resolvería). Un
  túnel DNS (`<datos>.dominio-del-atacante`) saca datos de a poco aunque el puerto 443 esté cerrado.
- **api.anthropic.com es multi-inquilino:** está permitido porque los agentes lo necesitan, y la misma dirección
  acepta la API key de cualquiera. Un agente puede mandar el código a la cuenta de otro.
- **La credencial del CLI está en el entorno:** `CLAUDE_CODE_OAUTH_TOKEN` o `ANTHROPIC_API_KEY` llegan al proceso
  de loopeable y a los agentes, porque el CLI la necesita. Usa una de `claude setup-token`, que puedes revocar, y
  revócala si sospechas de una corrida.
- **github.com queda abierto siempre:** `github.com`, `codeload.github.com` y `*.githubusercontent.com` se resuelven
  aunque el toml no use GitHub, porque las dependencias `git+https` los necesitan. Un `git push` con el token de otra
  cuenta (`https://<token>@github.com/<otro>/<repo>`) saca el código. Si tu proyecto no baja nada de GitHub, la
  DECISIÓN PENDIENTE del INFORME propone cerrarlos.

Lo que sí hace: cierra todo lo que no esté en la lista (y IPv6 entero), apaga la telemetría del CLI
(`sentry.io` y `statsig.anthropic.com` cerrados), abre `api.github.com` (gists y repos con el token de cualquier cuenta) y los rangos de GitHub solo si el
toml usa GitHub y abre los
dominios de avisos solo si están configurados. Los secretos de avisos, de GitHub y de Notion no llegan a los
agentes (ver `docker/entrada.sh`).
