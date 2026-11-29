#!/usr/bin/env bash
# Deja salir al contenedor solo a los dominios de la lista (más los de LOOPEABLE_DOMINIOS_EXTRA y los de los avisos
# que use [avisos] del loopeable.toml, y api.notion.com si `fuentes` tiene "notion"). DNS solo al resolvedor de Docker. Todo lo demás se rechaza.
# IPv6 se rechaza entero (las listas son solo IPv4). Al final comprueba que example.com no responde y que
# api.anthropic.com sí; si no, sale con error y entrada.sh no arranca loopeable.
# api.github.com y los rangos publicados de GitHub (api.github.com/meta) solo se abren si el toml usa GitHub ("github"
# en `fuentes` o `[entrega] pr`): con un token de cualquier cuenta, la API crea gists o repos (una salida para el
# código). github.com, codeload y *.githubusercontent.com quedan siempre (dependencias git+https), así que un
# `git push` a un repo ajeno con un token ajeno sigue siendo posible (ver despliegue/SERVER.md). Sin telemetría: la imagen pone DISABLE_TELEMETRY, DISABLE_ERROR_REPORTING y
# CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC, así que sentry.io y statsig.anthropic.com quedan cerrados (sentry.io acepta
# eventos de cualquier DSN: era una salida para cualquiera).
# Limita a dónde se sale, no qué se manda: el DNS al resolvedor queda abierto y api.anthropic.com es multi-inquilino
# (ver despliegue/SERVER.md, «Lo que el firewall no impide»).
# Inspirado en el devcontainer de referencia de Claude Code.
set -euo pipefail

DOMINIOS=(
  api.anthropic.com claude.ai platform.claude.com
  github.com codeload.github.com objects.githubusercontent.com raw.githubusercontent.com
  pypi.org files.pythonhosted.org registry.npmjs.org
)
read -r -a EXTRA <<< "${LOOPEABLE_DOMINIOS_EXTRA:-}"
DOMINIOS+=("${EXTRA[@]}")
# Los avisos solo abren su dominio si están configurados: un tema público abierto es una salida para cualquiera.
PY=${LOOPEABLE_PYTHON:-/opt/venv/bin/python3}   # solo las pruebas lo cambian
TOML=${LOOPEABLE_TOML:-/trabajo/loopeable.toml}
mapfile -t AVISOS < <("$PY" -I -m loopeable.avisos "$TOML" 2>/dev/null || true)
DOMINIOS+=("${AVISOS[@]}")
GITHUB=0
if "$PY" -I -m loopeable.avisos --github "$TOML" 2>/dev/null; then GITHUB=1; DOMINIOS+=(api.github.com); fi

# El resolvedor de Docker (127.0.0.11 en redes de compose) o, si no, el primero de resolv.conf.
RESOLVEDOR=$(awk '/^nameserver/ {print $2; exit}' /etc/resolv.conf)
RESOLVEDOR=${RESOLVEDOR:-127.0.0.11}

# Minutos entre re-resoluciones (ver el final); se valida antes de tocar nada.
REFRESCO=${LOOPEABLE_FIREWALL_REFRESCO:-45}
if ! [[ "$REFRESCO" =~ ^[0-9]+$ ]]; then
  echo "firewall: LOOPEABLE_FIREWALL_REFRESCO tiene que ser minutos enteros (0 apaga)" >&2; exit 1
fi
REFRESCO=$((10#$REFRESCO))   # en base 10: con cero inicial bash lo leería como octal (08 falla, 060 son 48)

iptables -F OUTPUT
ipset destroy permitidos 2>/dev/null || true
ipset create permitidos hash:net

# Agrega al ipset las IP actuales de DOMINIOS (y los rangos de GitHub). Nunca quita: una IP vieja sigue valiendo.
resolver() {
  for d in "${DOMINIOS[@]}"; do
    [ -z "$d" ] && continue
    # Un fallo pasajero de DNS deja la lista vacía sin error (el for no ve el estado de dig): hasta 3 intentos.
    for intento in 1 2 3; do
      ips=$(dig +short A "$d" 2>/dev/null | grep -E '^[0-9.]+$' || true)
      [ -n "$ips" ] && break
      sleep 2
    done
    for ip in $ips; do
      ipset add permitidos "$ip" -exist
    done
  done
  # Rangos publicados de GitHub (cambian seguido; los IP de dig no siempre bastan), solo si el toml usa GitHub:
  # son miles de direcciones.
  if [ "$GITHUB" = 1 ] && meta=$(curl -fsS --max-time 10 https://api.github.com/meta); then
    for r in $(echo "$meta" | jq -r '(.web + .api + .git)[]' | grep -v ':'); do ipset add permitidos "$r" -exist; done
  fi
}
resolver

iptables -A OUTPUT -o lo -j ACCEPT
iptables -A OUTPUT -p udp -d 127.0.0.11 --dport 53 -j ACCEPT
iptables -A OUTPUT -p tcp -d 127.0.0.11 --dport 53 -j ACCEPT
if [ "$RESOLVEDOR" != "127.0.0.11" ]; then
  iptables -A OUTPUT -p udp -d "$RESOLVEDOR" --dport 53 -j ACCEPT
  iptables -A OUTPUT -p tcp -d "$RESOLVEDOR" --dport 53 -j ACCEPT
fi
iptables -A OUTPUT -m state --state ESTABLISHED,RELATED -j ACCEPT
iptables -A OUTPUT -m set --match-set permitidos dst -j ACCEPT
iptables -A OUTPUT -j REJECT --reject-with icmp-admin-prohibited

# IPv6: solo loopback. Si ip6tables no funciona y el contenedor tiene IPv6 global, no se arranca sin filtro.
if ip6tables -F OUTPUT 2>/dev/null; then
  ip6tables -A OUTPUT -o lo -j ACCEPT
  ip6tables -A OUTPUT -m state --state ESTABLISHED,RELATED -j ACCEPT
  ip6tables -A OUTPUT -j REJECT
  ip6tables -P OUTPUT DROP
# Scope 20 (link-local) y 10 (loopback) no salen del host; cualquier otro sí. La ruta se cambia solo en las pruebas.
elif awk '$6 != "lo" && $4 !~ /^(20|10)$/ {f=1} END {exit !f}' "${LOOPEABLE_IF_INET6:-/proc/net/if_inet6}" 2>/dev/null; then
  echo "firewall: el contenedor tiene IPv6 y ip6tables no funciona; desactiva IPv6 en la red de Docker" >&2; exit 1
fi

if curl -fsS --max-time 5 https://example.com >/dev/null 2>&1; then
  echo "firewall: example.com respondió y no debía" >&2; exit 1
fi
# Cualquier respuesta HTTP (también un 404) vale: lo que importa es que haya conexión.
if ! curl -sS --max-time 10 -o /dev/null https://api.anthropic.com; then
  echo "firewall: api.anthropic.com no responde (¿falló el DNS al arrancar?)" >&2; exit 1
fi
echo "firewall: salida limitada a ${#DOMINIOS[@]} dominios"

# Re-resolución periódica (LOOPEABLE_FIREWALL_REFRESCO minutos, 45 por defecto, 0 la apaga): corridas largas no
# pierden dominios con IP rotativa. Queda como root en segundo plano (los agentes no pueden matarlo) y usa la lista
# ya armada: no relee loopeable.toml, que los agentes pueden editar. Solo agrega IP; nunca vuelve a vaciar reglas.
if [ "$REFRESCO" -gt 0 ]; then
  (
    set +e
    while sleep $((REFRESCO * 60)); do
      resolver || echo "firewall: falló la re-resolución; sigue con las IP que ya tenía" >&2
    done
  ) </dev/null >/dev/null &
  disown
  echo "firewall: re-resuelve los dominios cada $REFRESCO min"
fi
