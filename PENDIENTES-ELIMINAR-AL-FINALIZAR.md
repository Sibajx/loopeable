# PENDIENTES — eliminar al finalizar

> ⚠️ **Este archivo es temporal.** Bórralo (y su mención en este encabezado) cuando todo esté resuelto, antes de la
> versión 1.0. Lo dejé al entregarte la v0.1 el 2026-11-26.

## Estado de la v0.1

- ✅ Orquestador completo: planear → loops en paralelo (worktrees) → verificar sin IA → puerta de seguridad →
  revisor con subagentes → corregir → commit → integrador → rama `loopeable/<fecha>`.
- ✅ Subtareas (loops que crean loops) con tope de profundidad y total; dependencias entre tareas.
- ✅ Vigía (otro enfoque si se repite el error, ESTANCADA a la tercera) y `LOOPEABLE-APRENDIZAJES.md`.
- ✅ Frenos en código: USD, horas, `parar`, rutas prohibidas / solo lectura, comandos peligrosos (hook PreToolUse).
- ✅ Estado SQLite reanudable, `TABLERO.md`, bitácora por sesión en `.loopeable/sesiones/`.
- ✅ CLI, skill `/loopeable` con entrevista, plugin, 4 perfiles, ejemplo para security-suite con tus 6 puntos.
- ✅ Docker + firewall, systemd para el server, avisos ntfy/Telegram, PR en borrador opcional.
- ✅ 12 pruebas con IA falsa (`uv run --extra dev pytest -q`) + CI.

## 1. Lo primero (no se pudo probar aquí)

- [x] **Corrida real con Claude.** (29-nov: Primera prueba real del README, 2/2 tareas, 0.80 USD) Donde lo construí no había credenciales: nunca corrió contra el SDK de verdad.
      Haz la "Primera prueba real" del README (tope de 2 USD) y revisa `.loopeable/sesiones/*.md`. Confirmar:
  - [x] que `structured_output` llega lleno con `output_format` json_schema en cada rol (si llega `None`, el loop
        lo trata como error; ver `ia.py` y `orquestador.py`);
  - [x] que `permission_mode="dontAsk"` + `allowed_tools` deja trabajar al implementador sin pedir permisos, y
        que los subagentes (herramienta `Task`) sí se lanzan;
  - [x] que el hook de `frenos.py` realmente niega (prueba pidiéndole a un agente `git push` o leer `.env`);
  - [x] que `max_budget_usd` corta la sesión y que `total_cost_usd` incluye lo gastado por los subagentes;
        → 29-nov: incluye a los subagentes (Sonnet 0.20863 + Haiku 0.00042 = 0.20904); el tope no es duro (los
        subagentes lo pasan ~30 %), por eso `margen_saldo` y la reserva por sesión.
  - [x] que los nombres de modelo de `[modelos]` en `config.py` son válidos para tu cuenta.
- [x] **Construir la imagen de Docker** (2026-11-29: construye; `loopeable-firewall` deja pasar api.anthropic.com y bloquea
      example.com y DNS a 1.1.1.1. Falta una corrida completa dentro del contenedor.
      29-nov, tras R15: reconstruida; `loopeable-firewall` sale con rc=0 y deja ip6tables en solo loopback +
      ESTABLISHED con política DROP, en la red por defecto y en una red con `--ipv6` (curl -6 rechazado). Probado en
      kernel 7.0 con backend iptables de Docker; en otro host, si el contenedor no arranca, mirar `ip6tables`) (aquí no había daemon): `docker compose -f docker/compose.yml build` y una
      corrida con `LOOPEABLE_FIREWALL=1`. Revisar `entrada.sh`: `usermod/groupmod` cuando el UID ya existe,
      `setpriv`, y que el firewall no bloquee algo que el SDK necesita (agregar dominios en
      `LOOPEABLE_DOMINIOS_EXTRA` o en `firewall.sh`).
- [ ] **Límite de uso real (R06).** La detección (RateLimitEvent "rejected", texto «usage limit reached|ts»,
      `api_error_status` 429/5xx/401/403) solo se probó con la IA falsa y un query simulado, no con el CLI real
      agotando la ventana del plan ni con un token vencido. Confirmar que la corrida frena, la tarea queda PENDIENTE
      con intentos=0 y el motivo trae el código HTTP y la hora en que se libera.
- [ ] **Revisión independiente del código.** La empecé con un agente aparte y la corté para entregarte el repo.
      Córrela en tu terminal con este prompt:
      > Revisa src/loopeable/ sin modificarlo: carreras en la orquestación async (lock, sqlite, worktrees), que nada
      > toque `main` ni pierda trabajo, qué pasa con Freno a media corrida y al reanudar, huecos reales en
      > frenos.py, uso correcto de ClaudeAgentOptions (lee types.py del SDK instalado) y si docker/ funciona.
      > Archivo:línea, escenario concreto, severidad y arreglo mínimo.

## 1b. Corrida real 2026-11-26 (/tmp/prueba-loop: 3/3 tareas, 2.66 USD equivalentes del plan)

Funcionó de punta a punta con Claude real: plan, subtarea creada por un loop, rechazo del revisor y corrección,
tope de presupuesto, reanudar. Bugs que salieron (el prompt completo para arreglarlos está en el chat):
- [x] 1. El tope se pasa (1.14/1): mínimo de 0.05 por sesión y paralelo que recibe todo el restante. → `8609508`
- [x] 2. Error "maximum budget" del SDK cuenta como intento; debe ser Freno. → `37ace08`
- [x] 3. Al volver a PENDIENTE por Freno, `intentos` no se reinicia. → `c8e78de`
- [x] 4. No se registra el motivo de cada rechazo (revisor / seguridad / pruebas) en eventos ni en el tablero. → `1d71467`
- [x] 5. La verificación crea __pycache__/.pytest_cache y se commitean (el revisor lo rechazó). → `914643f`
- [x] 6. Las pruebas se detectan una sola vez al arrancar; en repo vacío no incluyen pytest. → `98cfdd1`
- [x] 7. Si .loopeable/ quedó versionado, mover la bandeja deja el árbol sucio y la siguiente corrida no arranca. → `98cf27d` (R03, 29-nov: ahora no arranca si está versionado; sacarlo solo en la rama perdía estado.db)
- [x] 8. Revisión proporcional: un .gitignore costó 1.25 USD en 3 intentos por revisar siempre con Opus + 3 subagentes. → `c161126`
- Decisiones tomadas al arreglarlos (rama `arreglos-corrida-real`), revisar:
  - [x] `usd_minimo_sesion` se recorta a `usd` si el tope total es menor (si no, nada correría nunca).
        → revisado: se queda porque sin el recorte un tope total chico no correría nunca; `minimo_sesion` recorta
        a min(`usd_por_sesion`, `usd`) también la fracción y lo ya costado (C01).
  - [x] "maximum budget" solo es Freno si el tope de la sesión venía del saldo de la corrida; si lo que cortó fue
        `usd_por_sesion` (sobra saldo), sigue contando como intento fallido (la tarea no cabe en una sesión).
        → revisado: se queda porque reintentar con el mismo `usd_por_sesion` no cabría tampoco; como intento
        termina en FALLÓ y el dueño decide si subirlo, en vez de volver a PENDIENTE en bucle.
  - [x] Con el piso del mínimo, N loops en paralelo pueden pasarse del restante hasta (N−1)×`usd_minimo_sesion`
        (p. ej. quedan 0.50, 3 loops → 0.25 cada uno). Mejor: reservar saldo por sesión al arrancarla.
        → C01: cada sesión reserva su tope y lo libera al terminar; si no queda libre, espera.
  - [x] Tras un Freno por la parte del saldo de un loop, si todavía queda ≥ mínimo, la misma tarea se relanza
        enseguida con su parte nueva. Acotado por el tope, pero puede repetir trabajo.
        → C01: se relanza solo si su tope llega a lo que ya costó esa sesión en la tarea; si no, la corrida cierra.
          Revisión: si esa sesión topó, lo que costó es su tope y el reparto le volvía a dar el mismo; ahora
          pide `usd_por_sesion` entero.
  - [x] El chequeo de sintaxis usa `compile()` en vez de `py_compile` (que escribe .pyc aunque esté
        PYTHONDONTWRITEBYTECODE). Ojo: tu shell exporta PYTHONDONTWRITEBYTECODE=1, por eso aquí no se veía el bug 5;
        las pruebas lo quitan con monkeypatch.
        → revisado: se queda porque `compile()` solo comprueba sintaxis sin escribir nada en el worktree.
  - [x] Si `[hecho] pruebas` tiene comandos explícitos, no se vuelven a detectar (el usuario manda).
        → revisado: se queda porque si el dueño escribió las pruebas, sumar detectadas podría correr otras que no
        quiere (o que fallan por entorno); `loopeable pruebas` muestra las configuradas.
  - [x] La puerta de seguridad sigue usando el modelo `[modelos] revisor` sin importar el tamaño del diff.
        → revisado: se queda porque una línea basta para abrir un hueco (auth, rutas) y la puerta es opcional:
        quien la enciende paga por revisar cada cambio. Bajarla al modelo del implementador queda a decisión del dueño.
  - [x] Un archivo binario cuenta como archivo pero 0 líneas para el umbral de diff chico.
        → C02: un binario fuera de `diff_chico_ignorar` manda siempre a revisión completa (el diff no lo muestra).
  - [x] Repetir la corrida real (/tmp/prueba-loop desde cero, tope 2 USD) para confirmar los 8 arreglos con Claude.
        → 29-nov: Primera prueba real del README (2/2 tareas, 0.80 USD) y tres corridas sobre sí mismo (1e, 1f, 1g).
- [x] Entrevista pregunta con qué se paga: `[cuenta] modo = "plan" | "api"` (key en archivo aparte, chmod 600).
- [x] Entrevista pregunta el tipo de plan (`[cuenta] plan`): Free se niega con modo plan; avisos y sugerencias por plan.
- [x] Revisar de vez en cuando la tabla de planes de SKILL.md (qué incluye cada plan cambia; fuente: claude.com/pricing
      y support.claude.com, artículos de Claude Code por plan y de créditos mensuales de API). → revisada 2026-11-29
      (G01): Max solo 5×, Ultra 10×/sin límite de 5 h, montos de créditos, Enterprise sin condición de asiento.

## 1d. Corrida real 2026-11-27 (/tmp/prueba-loop-2: 1/2 tareas, 1.01/1 USD, plan Ultra, paralelo 2)

Confirmado con el SDK de verdad (0.2.189): planificador, implementador y revisor devuelven `structured_output`;
`dontAsk` deja trabajar; el hook niega `git` en Bash (ambos implementadores lo intentaron); los modelos son válidos.
Costos: planificador 0.27 · implementador 0.14–0.15 · revisor chico 0.12 · revisor completo > 0.33 (cortado).

- [x] **Bug: el tope de presupuesto también llega como `ProcessError`.** El revisor completo de T01 tenía 0.25 USD,
      gastó 0.33 y el CLI salió con código 1; el motivo («Budget limit reached») solo fue a stderr. Se tomó como
      «revisor pidió: ProcessError…». Arreglado en f141b6d (rama `corrida-real-2`): se lee stderr y `Resultado.tope`.
- [x] **`max_budget_usd` no es duro:** la sesión pasó su tope ~30 % (0.33 de 0.25) por los subagentes en segundo
      plano. Con N loops el sobregasto real puede ser mayor que (N−1)×mínimo (A5). ¿Reservar un margen (p. ej.
      repartir 0.75 × restante) o subir `usd_minimo_sesion`? → margen_saldo = 0.75
- [x] **1 USD no alcanza para la "Primera prueba real"** del README: planificador + 2 tareas mínimas ≈ 1.1 USD con
      revisión completa. Subir el ejemplo a 2 USD o usar `paralelo = 1`. → ejemplo a 2 USD
- [x] **Los agentes intentan `git status/diff`** y el hook los niega: no rompe nada pero gasta turnos. Decir en el
      prompt del implementador que git lo maneja loopeable (el freno sigue en código).
- [x] Sin confirmar todavía: que el hook aplique a los subagentes (el revisor completo se cortó antes de verlo) y
      que `total_cost_usd` incluya a los subagentes (0.334 > 0.25 lo sugiere).
      → 29-nov: confirmados los dos (ver §1 y §1e).
- [x] T01 quedó PENDIENTE: `loopeable correr` en /tmp/prueba-loop-2 con más saldo la retoma.
      → 29-nov: ya no aplica (la limpieza de /tmp borró la carpeta).

## 1e. loopeable sobre sí mismo 2026-11-28 (clon en /tmp/loopeable-auto: 4/4 tareas, 2.26/3 USD)

Las 3 decisiones de 1d las implementó loopeable sobre su propio repo (más una subtarea que creó T02), sin rechazos
y al primer intento; rama `loopeable-auto-28nov`. Revisor completo de T01: 0.72 USD (45 líneas, 6 archivos).

- [x] **¿El hook aplica a los subagentes?** Sí: confirmado el 29-nov en real (evento «implementador › subagente
      probador», `git status` y `cat .env` negados). Corrida del 28-nov (2.ª sobre sí mismo): los 3 `negado` dicen
      `revisor` o `implementador` a secas, y el revisor de T06 lo confirma en su resumen: fue él mismo. Resuelto el
      misterio de 1e (el revisor *ve* Bash porque solo `allowed_tools` se limita; `dontAsk` lo negaría igual, pero
      el hook corre antes). Sigue sin verse un subagente intentando algo prohibido. Propuesta sin probar: pasar
      también `tools=` en `opciones_sdk` para que cada rol ni vea lo que no puede usar (ojo: comprobar en real que
      `StructuredOutput` y `Skill` de los plugins siguen disponibles).
      → hecho el 29-nov (A02): `opciones_sdk` pasa `tools=` igual que `allowed_tools` (+ `Skill` con plugins,
      + `StructuredOutput` con esquema). Falta la prueba real.
      Nota de 1e: Durante la sesión del revisor de T03 hubo un `negado` de `git` en Bash, y
      el revisor no tiene Bash: lo intentó un subagente o el propio revisor (con `dontAsk` el hook corre antes del
      permiso). Probable, no probado: falta registrar en el evento `negado` quién lo pidió.
- [x] `loopeable pruebas` muestra el comando detectado aunque `[hecho] pruebas` defina otro (el orquestador sí usa
      el configurado). → ahora muestra `[hecho] pruebas` si existe; el origen va a stderr
- [x] Umbral de diff chico: 45 líneas en 6 archivos pagó revisión completa (0.72 USD). ¿Contar líneas sin
      PENDIENTES/README, o subir `diff_chico_archivos`? → `diff_chico_ignorar = ["*.md", "docs/**"]` (sin "/", solo raíz: los prompts en src/ sí cuentan)

### Prueba adversarial de `loopeable pruebas` (subagente, 36 casos)

Arreglado: un toml inválido ya no se ignora (sale con mensaje), `config.cargar` valida tipos de `objetivo`,
`[hecho]` y `pruebas` (también protege la corrida) y rechaza comandos vacíos; `-C` a una carpeta que no existe avisa (desde R23, en todos los comandos).
Quedan, todos de `detectar_pruebas` (afectan también a la corrida):
- [x] El CLI detecta en la carpeta y la corrida en el worktree (checkout limpio de HEAD): con `uv.lock` en
      .gitignore el CLI dice `uv run pytest -q` y la corrida usa `python3 -m pytest -q`. Detectar sobre `git ls-files`.
      → `archivos_git` (solo versionados, como el worktree); fuera de git, si git falla o no hay nada versionado, la carpeta. Un versionado borrado de la carpeta no
      lanza (no se añade su comando). tests/test_verificar.py
- [x] `package.json` malformado (`[]`, `"scripts": null`, JSON inválido) o un Makefile no UTF-8 → traceback.
  Hecho: `_leer` lee en UTF-8 y devuelve None ante `UnicodeDecodeError`; `_scripts_npm` captura
  `json.JSONDecodeError` y valida que la raíz y `scripts` sean dict. El archivo malo se ignora y el resto de la
  detección sigue (pruebas parametrizadas en tests/test_verificar.py).
- [x] El chequeo detectado `… || exit 1; done` cierra una terminal interactiva si se pega; usar `|| e=1; done; [ -z "$e" ]`.
- [x] `bash tests/probar-*.sh` sin `shlex.quote`: un nombre con espacio rompe, uno con `$(…)` se ejecuta.
- [x] Fuera de un repo git, `loopeable pruebas` no avisa que una corrida no arrancaría.

## 1f. loopeable sobre sí mismo, 2.ª vez 2026-11-28 (clon en /tmp/loopeable-auto2: 7/8 tareas, 3.80/4.5 USD)

Los 5 de `detectar_pruebas` y A6 (`[entrega] rama`), más T07 (sintaxis .sh/.py sin partir nombres) que agregó el
planificador. Rama `loopeable-auto2-28nov`. T01 costó 1.36 (un rechazo útil del revisor: archivos versionados pero
borrados, nombres no UTF-8). Con tope 3 USD se frenó limpio en 2.88 y retomó al subirlo a 4.5.
- [x] T08 (CI parte nombres con espacios) quedó en DECISIÓN: el freno no deja tocar `.github/workflows/**`, como
      debe. Aplicado a mano con el cambio que propuso.

## 1g. loopeable sobre sí mismo, 3.ª vez 2026-11-29 (clon en /tmp/loopeable-auto3: 5/5 tareas, 3.67/4.5 USD)

- [x] **Bug hallado:** el planificador escribía la prueba propia con `cd <raíz> && …`; en el worktree eso miraba
      la carpeta principal (sin el cambio) y T01/T03 se estancaron 3 veces. `prueba_en_worktree` cambia la raíz
      exacta por "." al planear y al ejecutar, y el prompt pide rutas relativas. Con eso, las dos pasaron al primer
      intento.
- [x] Los `negado` siguen siendo del propio rol (implementador/revisor), ningún subagente: el punto de 1e sigue abierto.
      → 29-nov: cerrado; un subagente probador del implementador tuvo `git status` y `cat .env` negados.

## 1c. Auditoría de seguridad 2026-11-26

- [x] Hallazgos ALTA arreglados (rama `seguridad-altas`, un commit y una prueba cada uno):
  - [x] E1: la prueba propia vive en su propia columna, la llena solo el planificador, se muestra al aprobar y pasa
        por los frenos.
  - [x] R18 (29-nov): si los frenos la bloquean al correr (p. ej. `[rutas]` cambió), la tarea pide DECISIÓN en vez
        de seguir sin ella en silencio.
  - [x] A1/E2: Read/Grep/Glob solo dentro del proyecto; prohibidas contra la ruta absoluta; sin WebFetch para el
        implementador ni sus subagentes.
  - [x] A2/E3: ningún `git` en el Bash de los agentes; main/master se comprueban antes de integrar y de entregar.
  - [x] R05: si main/master se mueve a media corrida es un freno (no se lanzan ni pagan más tareas).
  - [x] R08 (29-nov): Bash no nombra rutas del repo principal desde un worktree (absolutas, `../`, pegadas a `>`,
        `&>`, `>|`, `<<EOF>`; las absolutas también dentro de comillas, `python3 -c` o heredocs).
  - [x] R06 (29-nov): límite de uso, 429, 5xx, sin créditos o credencial inválida/vencida (401/403) es freno de la
        corrida entera, no un intento fallido; otro 4xx (400, 413) sigue siendo de la tarea. DECISIÓN TOMADA:
        cualquier 5xx frena todo (reintentar contra una API caída gasta la cola; frenar es reversible).
  - [x] `config.cargar` rechaza `[entrega] rama` vacía, `{fecha}` sola, `main` o `master` (además de la
        comprobación antes de integrar).
  - [x] R22 (29-nov): `config.cargar` valida tipos de `fuentes`, `criterios`, tablas, límites y booleanos, y que
        `[entrega] rama` solo use `{fecha}` y dé un nombre de rama válido para git. Revisión: rechaza `nan`/`inf`.
  - [x] A3: `solo_lectura` vale también para Bash; `.claude/**`, `.mcp.json`, `CLAUDE.md` y `.git` siempre
        protegidos; git de loopeable corre sin hooks.
  - [x] S3: `.env*`, `*.pem`, `*.key` y llaves SSH en `EXCLUIR` y `.gitignore`.
  - [x] S1: DNS solo al resolvedor de Docker; ntfy/Telegram solo si `[avisos]` los usa; el token de Telegram no
        llega a los agentes.
- [x] Atender los hallazgos MEDIA/BAJA de la misma auditoría (reporte local del dueño, fuera del repo).
      Ya mitigado: `verificar` corre las pruebas sin variables de credenciales en el entorno.
  - [x] Tablero en vivo: contra DNS rebinding responde 403 si el Host no es `127.0.0.1` o `localhost` (con o sin
        puerto); manda `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` y una CSP estricta (el
        script de la página va por hash sha256). El túnel tiene que reescribir el Host: en cloudflared
        `originRequest: httpHostHeader: localhost` (o `--http-host-header localhost`); ejemplo en `despliegue/SERVER.md`.
  - [x] Imagen Docker: instala desde `uv.lock` con `uv sync --frozen --no-dev --no-editable` en `/opt/venv` (sin
        re-resolver ni pytest); bases con etiqueta exacta `python:3.12.12-slim-bookworm` y `uv:0.9.5` (el digest
        `@sha256:` queda por fijar a mano, los pasos están en el Dockerfile); `.dockerignore` deja fuera `.git`,
        `.github`, `.venv`, `.loopeable`, `loopeable.toml` y secretos (`.env*`, `*.pem`, `*.key`, llaves SSH, también
        con `**/`).
  - [x] `[avisos] ntfy_env`: la URL de ntfy puede venir de una variable de entorno; `guardar_secretos` la guarda en
        memoria y la retira del entorno (igual que el token de Telegram), y `config` avisa si `ntfy` está escrita en
        `loopeable.toml`.
  - [x] S4: acciones de GitHub fijadas a un commit exacto (checkout v5.1.0, setup-uv v6.8.0), a mano.

## 2. Limitaciones conocidas de la v0.1

- [x] Si se cumple un freno (USD/horas/parar) a media tarea, el trabajo sin commit de ese worktree se descarta y la
      tarea vuelve a PENDIENTE desde cero. Mejor: guardar un commit WIP en su rama y retomarlo.
      > R04: freno o Ctrl-C guardan un commit WIP en `<rama>--Txx`; al reanudar se retoma sin commit sobre la base.
      > Lo ya aprobado no se vuelve a pagar: va directo a integrar.
- [x] Si el integrador no resuelve un conflicto, la tarea queda FALLÓ. Mejor: reintentarla sobre la base nueva.
      > D02: vuelve a PENDIENTE una vez (respaldo de lo aprobado, rama sobre la base nueva, intentos a 0);
      > si vuelve a chocar, FALLÓ. La marca es el evento `reintento-base`: cuenta para toda la vida de la tarea.
- [x] Una fuente tipo `PENDIENTES.md` se vuelve a planear entera cuando cambia (el planificador ve las tareas
      existentes y no debería duplicarlas, pero gasta). Mejor: mandar solo el diff de la fuente.
      > D03: lo último planeado queda en `.loopeable/fuentes/`; si cambia, el planificador ve solo el diff
      > (con las tareas existentes). Si solo se quitaron o movieron líneas, no hay sesión.
      > Revisión: tope que recorta o copia que no es la de estado.db → la fuente va entera.
- [x] Con el árbol sucio no arranca; la skill hace commit de `loopeable.toml`, pero a mano hay que hacerlo.
      → D04: arranca avisando qué no verán los agentes; solo `loopeable.toml` se commitea en la rama de
      integración; el índice sí la detiene; un choque al integrar frena la corrida.
- [x] `entrega.pr` dentro de Docker no funciona: la imagen no trae `gh` ni credenciales de push. Pasar `GH_TOKEN`
      e instalar `gh`, o entregar el PR desde el host. (2026-11-29, D05: `gh` del repo apt oficial; `GH_TOKEN` por el
      descriptor de entrada.sh, solo para push y PR; un origin SSH de GitHub se sube por HTTPS. Falta probarlo con la imagen construida)
- [x] El firewall resuelve las IP una sola vez al arrancar; corridas de muchas horas pueden perder dominios con IP
      rotativa. Re-resolver cada hora o usar un proxy con lista de dominios.
      > D06: bucle root en segundo plano cada 45 min (`LOOPEABLE_FIREWALL_REFRESCO`, 0 apaga); solo agrega IP. Valor con cero inicial (08, 060) se normaliza a decimal.
- [x] `frenos.py` filtra comandos con regex: atrapa los errores honestos de un agente, no a uno que intente
      esconderse (p. ej. un script que arma `git push` en otro lenguaje). Docker es la caja real; documentarlo.
      > D07: sección «Seguridad» en README.md y README.en.md (qué protege, qué no, Docker con firewall).
      > D07 (revisión): de `.github/` solo `workflows/`, y por defecto; el firewall no evita fugas (sentry.io, extras).
      > R08: cubre las rutas del principal nombradas desde un worktree, absolutas en cualquier parte del texto;
      > no una relativa (`../`) dentro de una cadena o un script, ni escribir fuera del repo.
      > R10: Grep en carpetas, `grep -r` y `rg` no leen archivos prohibidos de debajo; los comodines sin comillas se
      > expanden contra la raíz y `$PWD`/`$(pwd)` son la raíz. No se ven: `find … | xargs grep`, `find -exec`, un
      > script, un `cd sub && grep x *` (se expande contra la raíz, no contra `sub`), otras variables o `$(…)`
      > distintas de `pwd`, ni comodines de bash fuera de `*?[` (llaves, `**` con globstar, extglob).
- [x] Las lecciones se commitean en la rama de integración; si nunca se hace merge, no llegan a la siguiente rama.
      Considerar guardarlas también en `.loopeable/` o en el perfil.
      > D08: también se acumulan en `.loopeable/aprendizajes.md`; los prompts unen ambas sin repetir.
- [x] `config.PLANTILLA` (la de `loopeable iniciar`) no muestra `[rutas]` ni `[modelos]`.
      > D09: ahora van comentados con los valores de DEFECTO; una prueba comprueba que descomentados no cambian nada.
- [x] Solo Linux/macOS (bash, git worktrees). Windows: probar con WSL.
      > D10: README explica WSL2; en Windows nativo el CLI sale con un aviso. Sin probar en Windows.

## 3. Lo que sigue (roadmap acordado)

- [x] v0.2 — Replaneación a media corrida (tareas nuevas en la bandeja sin reiniciar), tablero web de solo lectura
      detrás de Cloudflare Access, métricas por tarea (costo, vueltas, motivo de rechazo, modelo).
      > [x] E01 (29-nov): replaneación a media corrida hecha; falta el resto de la v0.2.
      > [x] E01 revisión (29-nov): sin replanear fuentes del repo a media corrida; Freno del plan se mantiene.
      > [x] E02 (29-nov): métricas por tarea en estado.db, `ver`, `estado --json` y tablero.
      > [x] E03 (29-nov): guía de Cloudflare Tunnel + Access en `despliegue/SERVER.md`, `cloudflared.yml` y
      >     `loopeable-tablero@.service`; el bind sigue en 127.0.0.1. Sin probar contra Cloudflare real.
- [x] v0.3 — Fuentes: issues de GitHub con etiqueta `loopeable` y una base de Notion. Aprobar planes y contestar
      decisiones desde el celular (Telegram o comentario "ok" en el PR).
      > [x] E04 (29-nov): issues de GitHub con etiqueta `loopeable` como fuente (`fuentes = ["github"]`, vía `gh`).
      >     Sin probar contra GitHub real; falta Notion y aprobar desde el celular.
      >     Revisión: solo issues de OWNER/MEMBER/COLLABORATOR (vía `gh api`), el autor podía editar tras la etiqueta.
      > [x] E05 (29-nov): base de Notion como fuente (`fuentes = ["notion"]` + `[notion] token_env/base`, API REST
      >     con urllib). Sin probar contra Notion real; falta aprobar desde el celular.
      > [x] E06 (29-nov): aprobar y contestar desde el celular (`[control]`: comentario en el PR de autores de
      >     `pr_autores` o Telegram del chat configurado; órdenes fijas). Sin probar contra GitHub ni Telegram reales.
- [x] v0.4 — Recetas listas: arreglar CI hasta que pase, subir cobertura, actualizar dependencias una por una,
      documentar módulos, traducir README, vaciar la bandeja de security-suite. Modo "cada X tiempo" (como /loop)
      y modo noche con tarea programada.
      > [x] E07 (29-nov): recetas listas (`loopeable receta [nombre]`, archivos en `src/loopeable/recetas/`).
      >     Falta el modo "cada X tiempo" y el modo noche.
      > [x] E08 (29-nov): `loopeable correr --cada 2h` (`--vueltas N`; para con PARAR o sin presupuesto) y
      >     `despliegue/loopeable-noche@.timer` (23:00, lanza `loopeable@<proyecto>`). Sin probar con Claude real.
- [x] v1.0 — Banco de pruebas con tareas de resultado conocido (como el fixture de 28 fallas de security-suite)
      para medir que nunca dé por HECHA una tarea que no pasó y para comparar modelos. Más perfiles. Estimado de
      costo del plan antes de aprobar. Puntos de control (tag por tarea). Varios repos en una corrida. Motor
      "interno" con Stop hook para loops cortos dentro de la sesión.
      > [x] E09 (29-nov): banco de pruebas (`bench/tareas/`: suma, contrato, imposible) y runner
      >     `python -m loopeable.bench` (falsos HECHA, variantes, `--real` explícito). Sin correr con Claude real.
      > [x] E10 (29-nov): estimado de costo del plan antes de aprobar (por tarea y total, con costos históricos de
      >     estado.db o por defecto) en `planear` y en el aviso de aprobación; avisa si supera lo que queda de `usd`.
      >     Revisión: compara todo lo por hacer (nuevas + aprobadas + en curso), suma la puerta de seguridad y dice
      >     qué rol salió por defecto.
      > [x] E11 (29-nov): puntos de control: tag ligero local `loopeable/<rama>/<Txx>` tras integrar cada tarea;
      >     solo se sube con `[entrega] subir_tags = true`.
      > [x] E12 (29-nov): varios repos en una corrida: `-C a -C b correr` o `--grupo grupo.toml`, en serie, cada
      >     uno con su candado/estado/topes y `--usd-total` opcional. Sin `--cada` todavía.
      > [x] E13 (29-nov): más perfiles: `node` (Node.js y TypeScript), `rust` y `go` en `src/loopeable/perfiles/`.
      > [x] E14 (29-nov): motor interno experimental: hook Stop `skills/loopeable/stop_hook.py` (bloquea mientras
      >     la verificación falle, hasta `--vueltas`); activación en `.claude/settings.json` del proyecto en el README.

## 4. Integración con security-suite

- [ ] Copiar `ejemplos/security-suite/loopeable.toml` a la raíz de la suite, commit, copiar la bandeja a
      `.loopeable/bandeja/` y correr `loopeable planear`. Revisar el plan (deberían salir X10 webhooks y X11
      chatbot como prioridad 1) antes de `aprobar`.
- [ ] Decidir si la puerta de seguridad de loopeable usa la suite para revisar los cambios de cualquier proyecto
      (`[puertas] seguridad = "<ruta a la suite>"`). Probarla primero en un repo chico: es la sesión más cara.
- [ ] La carpeta `maidros/` que armé antes dentro de tu clon de security-suite quedó obsoleta (Maidros es otro
      proyecto): no la subas.

## 5. Abierto tras la noche del 29-nov (rama `noche-29nov`)

Hecho en código y probado con la IA falsa; falta comprobarlo contra el servicio real:

- [ ] Corrida completa dentro de Docker con `claude setup-token` (la imagen construye y el firewall se probó solo).
- [ ] `[entrega] pr` dentro de Docker con `GH_TOKEN` por el descriptor y origin SSH subido por HTTPS (D05).
- [ ] Límite de uso / 429 / 5xx / 401-403 con el CLI real (R06, ver §1).
- [ ] Issues de GitHub como fuente contra un repo real, incluido el filtro `author_association` y el permiso de
  escritura por `collaborators/<login>/permission` (E04, Q11b).
- [ ] Base de Notion como fuente contra Notion real (E05).
- [ ] `[control]` desde el celular contra GitHub y Telegram reales (E06), con un grupo y `telegram_usuarios` (Q09).
- [ ] `correr --cada` y el timer `loopeable-noche@` con Claude real (E08).
- [ ] Banco de pruebas con `--real` para comparar modelos (E09).
- [ ] Tablero detrás de Cloudflare Tunnel + Access real (E03).
- [ ] Hook Stop en una sesión real de Claude Code (E14, experimental).
- [ ] Windows con WSL2 (D10).

Por decidir (las DECISIONES TOMADAS de la noche que más cambian el uso; detalle en el informe):

- [ ] Cualquier 5xx frena la corrida entera (R06), o solo 429/529.
- [ ] Monorepos (`-C repo/sub`): hoy no arranca (R21); soportarlo toca frenos y worktrees.
- [ ] El reintento sobre la base nueva tras un choque vale una vez por tarea y otra tras cada `reintentar` o
  `responder` (D02, Q12a).
- [ ] `--grupo` en serie y sin `--cada` (E12).
- [ ] La puerta de seguridad siempre con `[modelos] revisor`, aunque el diff sea chico (C02).

Decisiones pendientes de la segunda tanda (revisión de código y seguridad, opciones en el informe):

- [ ] Q07, exfiltración desde Docker: DNS abierto al resolvedor, `api.anthropic.com` multi-inquilino y la credencial
  en el entorno de los agentes; `github.com` siempre abierto. Opciones: dnsmasq con lista (A), proxy local de la API
  (B), documentarlo (C), GitHub solo si el toml lo usa (D). Recomendación: A, luego B o D según el proyecto.
- [ ] Q08, carrera con la config de git: con tareas en paralelo un agente puede plantar config entre la revisión y
  el git de loopeable; hoy se detecta después y frena. Opciones: `.git` de solo lectura a nivel del sistema (A),
  pausar sesiones durante el git de loopeable (B), documentarlo (C). Recomendación: A en Docker y C en el host.
- [ ] Revisión independiente del conjunto de `src/loopeable/` (§1): las de la noche fueron por arreglo.
- [ ] Dos imports sin usar en pruebas (`tests/test_orquestador.py:222`, `tests/test_verificar.py:214`, ruff F401).
