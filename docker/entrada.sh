#!/usr/bin/env bash
# Arranca el firewall (si se pidió) como root y luego corre loopeable como el usuario `loop`.
set -euo pipefail

if [ "${LOOPEABLE_FIREWALL:-0}" = "1" ]; then
  if [ "$(id -u)" = "0" ]; then
    loopeable-firewall
  else
    echo "LOOPEABLE_FIREWALL=1 necesita arrancar como root con cap NET_ADMIN" >&2; exit 1
  fi
fi

if [ -z "${ANTHROPIC_API_KEY:-}${CLAUDE_CODE_OAUTH_TOKEN:-}" ]; then
  echo "Falta ANTHROPIC_API_KEY o CLAUDE_CODE_OAUTH_TOKEN (créalo con: claude setup-token)" >&2; exit 1
fi

# Secretos de avisos (los nombres en LOOPEABLE_SECRETOS_AVISOS): fuera del entorno de loopeable, porque los agentes
# corren con su mismo usuario y podrían leer /proc/1/environ. Le llegan por el descriptor 3 y loopeable los guarda
# en memoria (avisos.guardar_secretos). Salen también, sin que haga falta listarlos:
# - el token de GitHub (GH_TOKEN o GITHUB_TOKEN, para [entrega] pr): solo loopeable lo usa, para el push y el PR;
# - NOTION_TOKEN y los nombres que el toml pone en [avisos] ntfy_env y telegram_token_env y en [notion] token_env;
# - todo nombre definido en el archivo de avisos (LOOPEABLE_AVISOS_ENV, que compose.yml monta de solo lectura en
#   /etc/loopeable/avisos.env, carpeta que solo root puede abrir), salvo la configuración del CLI y del sistema
#   que el archivo también puede traer (es el único env_file del contenedor): ANTHROPIC_*, CLAUDE_*, DISABLE_*, TZ,
#   LANG, LC_* y las variables de proxy (ver pasa_al_cli). Esas se quedan en el entorno y lo dice en la terminal.
# Si alguno sigue en el entorno, o un valor trae un salto de línea (rompería el formato NOMBRE=valor por línea del
# descriptor), no arranca.
PY=${LOOPEABLE_PYTHON:-/opt/venv/bin/python3}                     # solo las pruebas cambian estas tres
TOML=${LOOPEABLE_TOML:-/trabajo/loopeable.toml}
ARCHIVO=${LOOPEABLE_ARCHIVO_AVISOS:-/etc/loopeable/avisos.env}
read -r -a nombres <<< "GH_TOKEN GITHUB_TOKEN NOTION_TOKEN ${LOOPEABLE_SECRETOS_AVISOS:-TELEGRAM_TOKEN NTFY_URL}"
mapfile -t del_toml < <("$PY" -I -m loopeable.avisos --secretos "$TOML" 2>/dev/null || true)
nombres+=("${del_toml[@]}")
# Configuración que el CLI o el sistema leen del entorno: si vino en el archivo de avisos, se queda (sacarla haría que
# el CLI use otro endpoint o pierda su credencial sin decir nada). Solo vale para los nombres del archivo: un nombre
# del toml o de LOOPEABLE_SECRETOS_AVISOS sale siempre.
pasa_al_cli() {
  case "$1" in
    ANTHROPIC_*|CLAUDE_*|DISABLE_*|TZ|LANG|LANGUAGE|LC_*) return 0;;
    HTTP_PROXY|HTTPS_PROXY|NO_PROXY|ALL_PROXY|http_proxy|https_proxy|no_proxy|all_proxy) return 0;;
  esac
  return 1
}
quedan=()
if [ -f "$ARCHIVO" ] && [ -r "$ARCHIVO" ]; then
  while IFS= read -r linea || [ -n "$linea" ]; do
    if [[ "$linea" =~ ^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)[[:space:]]*= ]]; then
      if pasa_al_cli "${BASH_REMATCH[2]}"; then
        quedan+=("${BASH_REMATCH[2]}")
      else
        nombres+=("${BASH_REMATCH[2]}")
      fi
    fi
  done < "$ARCHIVO"
fi
secretos=""
for v in "${nombres[@]}"; do
  case "$v" in ""|ANTHROPIC_API_KEY|CLAUDE_CODE_OAUTH_TOKEN|LOOPEABLE_SECRETOS_AVISOS) continue;; esac
  if ! [[ "$v" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]]; then
    echo "entrada: \"$v\" no es un nombre de variable válido (solo letras, números y _); corrígelo en loopeable.toml o en LOOPEABLE_SECRETOS_AVISOS" >&2
    exit 1
  fi
  if [ -n "${!v+x}" ]; then
    if [[ "${!v}" == *$'\n'* || "${!v}" == *$'\r'* ]]; then
      echo "entrada: el valor de $v tiene un salto de línea; ponlo en una sola línea" >&2; exit 1
    fi
    [ -n "${!v}" ] && secretos+="$v=${!v}"$'\n'
    unset "$v" 2>/dev/null || true
  fi
done
for v in "${nombres[@]}"; do
  case "$v" in ""|ANTHROPIC_API_KEY|CLAUDE_CODE_OAUTH_TOKEN|LOOPEABLE_SECRETOS_AVISOS) continue;; esac
  if [ -n "${!v+x}" ] || grep -q "^$v=" < <(env); then
    echo "entrada: $v sigue en el entorno y los agentes lo verían; no arranco" >&2; exit 1
  fi
done
for v in "${quedan[@]}"; do
  case "$v" in ANTHROPIC_API_KEY|CLAUDE_CODE_OAUTH_TOKEN) continue;; esac
  [ -n "${!v+x}" ] || continue     # no estaba definida, o el toml también la nombra y ya salió
  echo "entrada: $v viene del archivo de avisos y se queda en el entorno (configuración del CLI o del sistema; los agentes la ven)" >&2
done
unset LOOPEABLE_SECRETOS_AVISOS nombres del_toml quedan
exec 3< <(printf '%s' "$secretos")
unset secretos
export LOOPEABLE_FD_SECRETOS=3

# El repo montado es tuyo; el usuario del contenedor toma tu UID para no dejar archivos de root.
uid=$(stat -c %u /trabajo)
gid=$(stat -c %g /trabajo)
if [ "$(id -u)" = "0" ]; then
  [ "$uid" != "0" ] && usermod -u "$uid" loop 2>/dev/null || true
  [ "$gid" != "0" ] && groupmod -g "$gid" loop 2>/dev/null || true
  exec setpriv --reuid=loop --regid=loop --init-groups env HOME=/home/loop loopeable "$@"
fi
exec loopeable "$@"
