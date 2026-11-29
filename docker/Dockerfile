# Caja de arena de loopeable: los agentes tienen Bash libre, así que corren aquí y no en tu máquina.
# - Solo ve el proyecto montado en /trabajo (no tu $HOME, ni tus llaves SSH, ni tus .env de otros proyectos).
# - Corre como usuario sin privilegios.
# - Con LOOPEABLE_FIREWALL=1 (y cap NET_ADMIN) solo puede salir a la lista de dominios de firewall.sh.
#
# Imágenes base con etiqueta exacta (con parche) para que la build sea reproducible. Para fijarlas además por digest:
#   docker buildx imagetools inspect python:3.12.12-slim-bookworm
#   docker buildx imagetools inspect ghcr.io/astral-sh/uv:0.9.5
# y luego usa `FROM imagen@sha256:<digest>` (o `COPY --from=imagen@sha256:<digest>`) con el digest que te dé.
FROM python:3.12.12-slim-bookworm

RUN apt-get update \
 && apt-get install -y --no-install-recommends git bash ca-certificates curl jq iptables ipset dnsutils \
      build-essential nodejs npm \
 && rm -rf /var/lib/apt/lists/*

# gh para [entrega] pr, del repo apt oficial de GitHub firmado con su llave (apt verifica los paquetes con ella).
# No trae credenciales: GH_TOKEN llega a loopeable por el descriptor de entrada.sh, nunca a los agentes.
RUN install -d -m 0755 /etc/apt/keyrings \
 && curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
      -o /etc/apt/keyrings/githubcli-archive-keyring.gpg \
 && chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg \
 && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg]" \
      "https://cli.github.com/packages stable main" > /etc/apt/sources.list.d/github-cli.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends gh \
 && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.9.5 /uv /uvx /usr/local/bin/

RUN useradd --create-home --uid 1000 --shell /bin/bash loop \
 && git config --system --add safe.directory '*' \
 && install -d -m 0700 /etc/loopeable     # ahí monta compose.yml el archivo de avisos: solo root lo abre

# Instala desde uv.lock con `uv sync --frozen`: usa exactamente las versiones probadas y falla si el lock no cuadra,
# nunca re-resuelve (un `pip install` tomaría lo último que permita pyproject). Va a un venv propio en /opt/venv con el
# python de la imagen (UV_PYTHON_DOWNLOADS=never: no baja otro). --no-dev y sin extras: pytest (extra `dev`) no entra.
# --no-editable copia el paquete al venv en vez de enlazar /opt/loopeable. El venv va primero en PATH, así
# `loopeable` (entrada.sh) resuelve al del venv; firewall.sh llama a /opt/venv/bin/python3 explícito.
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1
ENV PATH=/opt/venv/bin:$PATH
# Sin telemetría ni reportes de errores del CLI: el firewall ya no abre sentry.io ni statsig.anthropic.com.
ENV DISABLE_TELEMETRY=1 DISABLE_ERROR_REPORTING=1 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1

COPY . /opt/loopeable
RUN cd /opt/loopeable \
 && uv sync --frozen --no-dev --no-editable --no-cache --python /usr/local/bin/python3 \
 && install -m 0755 /opt/loopeable/docker/firewall.sh /usr/local/bin/loopeable-firewall \
 && install -m 0755 /opt/loopeable/docker/entrada.sh /usr/local/bin/loopeable-entrada

WORKDIR /trabajo
ENTRYPOINT ["loopeable-entrada"]
CMD ["correr"]
