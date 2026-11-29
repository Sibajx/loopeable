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

  Si en `ntfy_env` usas otro nombre que no sea `NTFY_URL`, agrega en ese archivo `LOOPEABLE_SECRETOS_AVISOS` con
  todos los nombres separados por espacios (ver `docker/compose.yml`).
- **Tablero:** `.loopeable/TABLERO.md` se actualiza en cada cambio. Para verlo por web, sírvelo detrás de Cloudflare
  Access (por ejemplo con un túnel `cloudflared` a un servidor estático de solo lectura sobre `.loopeable/`).
  Nunca lo publiques sin Access: incluye nombres de archivos y notas de tu código.
- **Tablero en vivo (`loopeable tablero`):** escucha solo en 127.0.0.1 y, contra DNS rebinding, responde 403 a
  cualquier petición cuyo `Host` no sea `127.0.0.1` ni `localhost`. Si lo pones detrás de un túnel `cloudflared`
  (siempre con Access), el túnel tiene que reescribir el `Host`; si no, verás 403:

  ```yaml
  # ~/.cloudflared/config.yml
  ingress:
    - hostname: tablero.tu-dominio.com
      service: http://127.0.0.1:8787
      originRequest:
        httpHostHeader: localhost
    - service: http_status:404
  ```

  o, con un túnel rápido: `cloudflared tunnel --url http://127.0.0.1:8787 --http-host-header localhost`.
- **Contestar una decisión:** `loopeable responder T03 "Mercado Pago"` (por SSH) y vuelve a arrancar el servicio.
