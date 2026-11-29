# 🔁 loopeable

[English](README.en.md) · **Español**

**Deja a Claude Code trabajando.** Un loop que orquesta loops: le das un objetivo e información, y loopeable la
convierte en tareas, corre un loop por tarea (varios en paralelo, cada uno con sus agentes y subagentes), verifica,
revisa, integra y sigue hasta terminar o topar un límite. Te avisa al celular cuando necesita algo.

```
/loopeable  →  entrevista  →  loopeable.toml
                                  │
ORQUESTADOR (código, no modelo: límites, frenos, git, estado)
  │
  ├─ planificador ── subagentes: explorador ×N, investigador
  │      └─ tareas con criterios, prioridad y dependencias  → 📝 esperan tu OK
  │
  ├─ loop T01 (worktree propio) ─┐
  ├─ loop T02 (worktree propio) ─┼─ en paralelo
  └─ loop T03 …                  ┘
        implementador ── subagentes: explorador, investigador, probador
          → verificar (tus pruebas, sin IA)
          → puerta de seguridad (security-suite, opcional)
          → revisor ── subagentes en paralelo: correctitud · seguridad · consistencia (solo si el cambio es grande)
          → ¿rechazado? vuelve con la retroalimentación concreta
          → commit → mezcla lo ya integrado y, si trae algo nuevo, vuelve a correr las pruebas
          → integrador (resuelve conflictos o pruebas rotas por otros loops) → rama de integración
        ↳ descubre algo que falta → subtarea → otro loop
  vigía: si un loop repite el mismo error propone otro camino; al terminar guarda una lección
```

## Por qué así

- **El control vive en código.** Presupuesto, tiempo, intentos, profundidad, rutas prohibidas y comandos peligrosos
  los revisa loopeable (con un hook `PreToolUse` del Agent SDK), no el modelo. Un agente no se puede "saltar" un
  límite aunque lo intente.
- **"Hecho" lo deciden tus pruebas,** no el modelo diciendo que terminó. El revisor (que cuesta) solo entra si las
  pruebas ya pasaron, y no es la misma sesión que escribió el código.
- **Nada se pierde ni se ensucia.** Cada loop trabaja en su propio `git worktree`; lo que pasa se integra con un
  commit por tarea en la rama `loopeable/<fecha>`; lo que falla se descarta. `main` no se toca. Tras integrar cada
  tarea deja un tag ligero local `loopeable/<rama>/<Txx>` (punto de control): para volver atrás, en la rama de
  integración, `git reset --hard loopeable/<rama>/T03`; los listas con `git tag -l 'loopeable/*'` y los borras con
  `git tag -d`. No se suben salvo `[entrega] subir_tags = true`.
- **Aprende.** `LOOPEABLE-APRENDIZAJES.md` guarda una lección por tarea difícil; el planificador y los
  implementadores la leen en la siguiente corrida. Se commitea en la rama de integración y además se acumula en
  `.loopeable/aprendizajes.md`, así llega a las corridas siguientes aunque no hagas merge (sin repetirse).
- **Reanudable.** Estado en SQLite (`.loopeable/estado.db`). Si se corta la luz, vuelves a correrlo y sigue.
  Ctrl-C (o SIGTERM: `systemctl stop`, `docker stop`) corta sin pedir lecciones ni gastar más: las tareas en
  curso vuelven a la cola al reanudar.
  Un solo `correr` o `planear` por proyecto a la vez (candado en `.loopeable/corrida.lock`); el segundo sale
  sin tocar nada.

## Instalación

```bash
uv tool install git+https://github.com/Sibajx/loopeable        # el comando `loopeable`
```
Como plugin de Claude Code (para la entrevista con `/loopeable`):
```
/plugin marketplace add Sibajx/loopeable
/plugin install loopeable@loopeable
```
Necesita git, Python ≥ 3.11 y Claude Code con sesión iniciada (usa tu plan), o una API key en un archivo aparte
(`[cuenta] modo = "api"`). En Docker o en un server sin sesión: `CLAUDE_CODE_OAUTH_TOKEN` (de `claude setup-token`,
tu plan) o `ANTHROPIC_API_KEY`. Cada quien corre loopeable con su propia cuenta: no lo uses para mandar
solicitudes de otras personas con tus credenciales.

**Windows:** solo vía WSL2 (en Windows nativo el comando sale con un aviso: hacen falta bash, señales POSIX y git
worktrees). En PowerShell como administrador `wsl --install`, reinicia y abre Ubuntu; dentro instala git, uv y
Claude Code (`claude` e inicia sesión) y luego loopeable como arriba. Deja el proyecto en el disco de WSL
(`~/proyectos/...`), no en `/mnt/c/...`: ahí git es lento y los permisos y fines de línea dan problemas. El tablero
(`http://127.0.0.1:8787`) se abre desde el navegador de Windows. Sin probar en Windows; en WSL2 es un Linux normal.

## Uso

En Claude Code, dentro del proyecto: **`/loopeable`** (o "deja a Claude trabajando en esto…"). Te pregunta carpeta,
objetivo, de dónde sale el trabajo, qué es "hecho", hasta dónde, qué no tocar, puertas y avisos; escribe
`loopeable.toml`, te muestra el plan y lo lanza.

A mano:
```bash
loopeable iniciar                 # plantilla de loopeable.toml ([modelos] y [rutas] comentados, con sus valores por defecto)
echo "- agregar X…" > .loopeable/bandeja/ideas.md
git add loopeable.toml && git commit -m "loopeable"
loopeable planear                 # tareas propuestas en .loopeable/TABLERO.md, con su costo estimado
loopeable aprobar todas
loopeable correr                  # horas: en segundo plano, tmux, Docker o server
loopeable correr --cada 2h        # repite planear+correr cada 2 h hasta `parar` (--vueltas N para acotarlo)
loopeable -C a -C b correr        # varios proyectos uno tras otro (o --grupo grupo.toml; --usd-total 10 topa la suma)
loopeable estado                  # tablero en texto
loopeable tablero                 # página con el avance en vivo: http://127.0.0.1:8787 (--puerto N si está ocupado, 0 = uno libre)
loopeable ver T03                 # detalle, métricas y eventos
loopeable responder T03 "Mercado Pago"   # contesta una ❓ decisión
loopeable reintentar T05          # solo FALLÓ / ESTANCADA / NO_PUDE
loopeable parar                   # alto limpio
loopeable receta                  # recetas listas; `loopeable receta cobertura` la deja en la bandeja
```
**Costo estimado**: `planear` y el aviso de «plan listo para aprobar» muestran ~USD por tarea y el total (una vuelta
de implementador + revisión), con el promedio de las sesiones anteriores guardadas en `estado.db` (sin las que
fallaron) o, para el rol sin historia, 0.15 (implementador) + 0.50 (revisión completa), y dice cuál salió por defecto;
la revisión se pondera por cuántas fueron chicas (~0.12). Con `[puertas] seguridad` encendida suma también esa sesión
(0.50 sin historia; usa el modelo del revisor). Integrador y vigía no entran. Si lo que queda por hacer (las nuevas
más las ya aprobadas o en curso, que gastan el mismo saldo) supera lo que queda de `usd`, avisa. Es solo un aviso: los reintentos no entran y el tope en código sigue
mandando.
**Recetas listas** (`src/loopeable/recetas/*.md`): `loopeable receta` las lista y `loopeable receta <nombre>` deja
`.loopeable/bandeja/receta-<nombre>.md` (no pisa una que ya esté) e imprime un trozo de `loopeable.toml` sugerido,
que mezclas a mano: tu archivo no se toca. `arreglar-ci` (una tarea por causa de falla hasta que la suite pase, sin
`skip` ni tocar el CI; `intentos = 5`), `cobertura` (pruebas módulo por módulo, sin cambiar el código),
`dependencias` (una por una y en serie, `paralelo = 1`), `documentar-modulos` (solo comentarios y docstrings),
`traducir-readme` (a `README.en.md` por defecto) y `security-suite` (un hallazgo pendiente del `DIAGNOSTICO.md` por
tarea, con su repro como prueba; pega al final del archivo las filas y el contenido de cada repro, no su
ruta, porque los agentes no leen fuera del proyecto; y pon en `seguridad` la ruta a tu clon de la suite, o la puerta
queda apagada). Revisa el archivo y corre
`loopeable planear`; los frenos de siempre aplican. Una receta propia es un `.md` cualquiera en la bandeja.
**Métricas por tarea** (en `.loopeable/estado.db`, tabla `sesiones` + eventos): costo total y por rol, vueltas
(sesiones del implementador; no se reinician con frenos ni `reintentar`, a diferencia de los intentos), rechazos por
motivo (pruebas, revisor, seguridad, sin cambios, sesión falló) con el texto de cada uno, modelos que usó cada rol
(los que reporta el CLI, con subagentes) y duración (tiempo EN_CURSO, sin lo que loopeable estuvo parado tras
un Ctrl-C o SIGTERM, y tiempo en sesiones de IA). Salen en
`loopeable ver T03`, en `loopeable estado --json` (campo `metricas` de cada tarea) y en el tablero web.

**Cada X tiempo** (`loopeable correr --cada 2h`; `30m`, `1h30m`, `1d`; de 5 min a 7 días): cada vuelta es una
corrida completa (planea lo nuevo de las fuentes y corre; si `loopeable.toml` cambió desde la primera vuelta, no lo
relee: avisa y para, para que revises el cambio y lances `--cada` otra vez) y la siguiente arranca ese tiempo
después de que empezó la anterior (enseguida, si tardó más). `horas` vale por vuelta; `usd` es del proyecto entero
(se suma en `estado.db`), así que repetir no gasta más que ese tope: si una vuelta termina sin presupuesto o sin
saldo para el mínimo de una tarea, no repite. `loopeable parar` corta también mientras espera (mira
`.loopeable/PARAR` cada 5 s) y Ctrl-C igual. Una vuelta sin sesiones no manda el aviso «loopeable terminó» si no
había nada que hacer o si todo quedó igual que en la anterior (p. ej. tareas que esperan tu DECISIÓN). Entre vueltas
el candado se suelta: un `planear` a mano cabe ahí. **Modo noche** en un server: `despliegue/loopeable-noche@.timer`
lanza `loopeable@<proyecto>` cada noche a las 23:00 y `horas` la corta (ver `despliegue/SERVER.md`).

**Varios proyectos en una invocación** (`loopeable -C a -C b correr` o `loopeable correr --grupo grupo.toml`, con
`proyectos = [...]`, rutas relativas al toml, y `usd_total` opcional; ver `ejemplos/grupo.toml`): corren en serie,
cada uno con su `loopeable.toml`, candado, `estado.db` y `[limites]`. `--usd-total N` (o `usd_total`) topa lo que
gasta toda la invocación: cada proyecto arranca con su `usd` o con lo que queda del global, lo que sea menor; cuando
se acaba, los que faltan no corren. Un proyecto que no arranca (sin git, sin toml, candado ocupado) queda con su
motivo en el JSON final y se sigue con el siguiente; antes de empezar se revisa que todas las carpetas existan.
`parar` es por proyecto y Ctrl-C corta todo. Todavía no va con `--cada`, y varios `-C` solo van con `correr`.

`aprobar`, `reintentar` y `responder` solo tocan tareas en el estado que les toca (PROPUESTA; FALLÓ, ESTANCADA o NO_PUDE; DECISIÓN): un ID que no existe o una tarea HECHA o EN_CURSO se rechaza con su estado y el comando sale con error.
¿Llegó más información? Otro `.md` a `.loopeable/bandeja/`: si `correr` está en marcha, entre sesiones lo
planea sin reiniciar (con el mismo tope de tareas y de saldo; con `aprobar_plan` las tareas nuevas esperan tu
`aprobar` y las demás siguen); si no, en el próximo `loopeable correr`. Solo procesa lo nuevo. A media corrida
solo se replanean la bandeja, los issues y Notion: una fuente del repo cambia con las tareas que se integran (un
`[x]` en `PENDIENTES.md`) y se replanea en la próxima corrida.
Una fuente del repo (p. ej. `PENDIENTES.md` en `fuentes`) guarda lo último planeado en `.loopeable/fuentes/`; si
cambia, el planificador recibe solo el diff y las tareas que ya existen, y si solo se quitaron,
movieron o repitieron líneas (o se añadieron en blanco) no se abre sesión.
Si el tope de tareas recortó el plan, no guarda la copia: el próximo cambio manda la fuente entera. Lo mismo si la
copia no corresponde a lo que `estado.db` dice que se planeó (p. ej. borraste `estado.db` y no `.loopeable/fuentes/`).
Con `"github"` en `fuentes`, los issues abiertos con la etiqueta `loopeable` (`gh api`, hasta 30, cada cuerpo
recortado a 8000 caracteres; se consulta al planear y como mucho cada 5 min durante la corrida) son fuentes como
cualquier otra: copia en `.loopeable/github/issue-N.md`, huella para no replanear y diff si el issue cambia. Cada
tarea lleva `Issue de GitHub: #N <url>` y origen `GitHub #N`. Su texto es de terceros: va como datos (sin `<<<`/`>>>`
que cierren el bloque), el planificador no tiene WebFetch (ni sus subagentes) y la prueba propia pasa por los mismos
frenos. Solo entran issues abiertos por alguien con permiso de escritura en el repo: `author_association` OWNER,
MEMBER o COLLABORATOR es el primer filtro, pero no basta (MEMBER es cualquiera de la organización y un colaborador
puede ser de solo lectura), así que loopeable pide a la API `repos/<owner>/<repo>/collaborators/<login>/permission`
(una vez por login en cada corrida; tu `gh` necesita acceso de escritura al repo para consultarlo) y exige `write`,
`maintain` o `admin`. La etiqueta sola tampoco basta, porque quien abrió el issue puede editarlo después y el cambio se
replanea por diff: si un issue ya planeado cambia, sus tareas nuevas quedan PROPUESTA aunque `aprobar_plan = false`
(el resto de la corrida sigue y esas esperan tu OK al final). Los demás issues se ignoran con un aviso (evento
`github-ajenos`); para usar uno, cópialo a un issue tuyo. Si `gh` falla o no está, avisa y sigue sin ellos.
Con `"notion"` en `fuentes` y `[notion]` lleno, las páginas de esa base de datos (hasta 30, sin las archivadas; título,
propiedades y bloques de primer nivel, recortado a 8000 caracteres) son fuentes igual que los issues: copia en
`.loopeable/notion/pagina-<id>.md`, huella y diff, `Página de Notion: <url>` en cada tarea, mismos frenos (datos, sin
WebFetch) y aviso `notion-fallo` si la API falla o la lectura pasa de 60 s. Crea una integración interna de Notion con solo «Leer contenido»,
comparte con ella la base y pon el token en la variable que nombra `token_env` (en Docker, `NOTION_TOKEN` va por el
archivo de secretos y el firewall abre `api.notion.com`); loopeable la saca del entorno al arrancar, así no llega a los
agentes. Quien pueda editar la base decide qué entra: usa una base dedicada y pon en `[notion] autores` los ids de
usuario de Notion de quienes pueden pedir trabajo; solo entran las páginas que creó y editó por última vez uno de ellos
(`created_by` y `last_edited_by`), las demás no se leen y quedan en el evento `notion-ajenas`. Con `autores` vacío
loopeable avisa al arrancar que cualquiera con edición en la base puede crear tareas. Como con los issues, si una
página ya planeada cambia, sus tareas nuevas quedan PROPUESTA aunque `aprobar_plan = false`: `last_edited_by` solo
dice quién la tocó al final, no quién escribió lo que cambió. Las páginas ajenas no ocupan los 30 lugares: loopeable sigue
consultando la base (hasta 5 consultas de 100 páginas) hasta juntar 30 de autores; si aun así queda base sin mirar,
avisa (evento `notion-incompleta`).
**Desde el celular** (`[control]`, apagado por defecto): aprueba el plan y contesta decisiones con un comentario en el
PR de la rama de integración (`pr = true`, leído con `gh pr view --json comments`; solo de los logins de
`pr_autores`) o un mensaje al bot de Telegram de `[avisos]` (`telegram = true`, `getUpdates`; solo del chat de
`telegram_chat`, y de una persona: sin más, solo tu chat privado con el bot, `from.id == chat.id`; para usar un
grupo, pon en `telegram_usuarios` los ids de Telegram de quienes pueden ordenar, y nadie más del grupo cuenta; con
un grupo, id negativo, y la lista vacía, `correr` avisa al arrancar de que ninguna orden contará; que
nada más lea los updates del bot). **Un bot por proyecto** con
`telegram = true`: `getUpdates` confirma cada mensaje para todos los que leen ese bot, así que dos proyectos con el
mismo se comerían las órdenes, y `aprobar T01` pensado para uno podría aprobar la T01 del otro (si leen a la vez,
Telegram responde HTTP 409 y loopeable lo dice). Los avisos sí pueden compartir bot. Órdenes, solas en el mensaje:
`ok` (o `aprobar todas`), `aprobar T03,T04`, `responder T03: texto`, `parar`, `estado`. Lo demás se ignora (Telegram
contesta «No entendí») y nada se ejecuta: la respuesta va al cuerpo de la tarea como con `loopeable responder`.
**`ok` solo aprueba tareas de origen propio** (bandeja, archivos del repo): las de un issue de GitHub o una página de
Notion las escribió otra persona y se aprueban solo con su ID (`aprobar T03`); la respuesta las nombra. El aviso del
plan, `estado` y la terminal muestran por tarea su origen (`ideas.md`, `GitHub #7`, `Notion 1a2b3c4d`) y la prueba
propia que correrá con bash, entera (el planificador descarta una de más de 500 caracteres; si Telegram corta un
aviso largo, el final lo dice). Lo externo lo marca el código al crear la tarea, no el nombre del origen: un archivo
tuyo llamado `Notion ideas.md` sigue siendo tuyo. Una tarea que el planificador crea ya como ❓ DECISIÓN no se salta la
puerta del plan: al contestarla (`responder T03: …`, aquí o en la terminal) queda PROPUESTA con tu respuesta, y la
contestación muestra su origen y su prueba; se aprueba como las demás. En la terminal, `loopeable aprobar todas` sigue
aprobando todas, pero lista las de terceros; y con `"github"` o `"notion"` en `fuentes` y `aprobar_plan = false`, loopeable avisa al arrancar. Un
`ok` solo aprueba tareas creadas antes de escribirlo (con 2 minutos de margen por si tu reloj y el de GitHub o
Telegram no coinciden), cada comentario se aplica una vez y lo escrito antes de
encender `[control]` no cuenta. Con algo encendido, `correr` no corta al quedar solo PROPUESTA o DECISIÓN: espera tu
orden hasta `espera_horas` (o `horas`, `parar`, presupuesto) y sigue; los avisos dicen cómo contestar. Durante la
corrida mira cada minuto. El PR existe desde la primera entrega (`[entrega] pr`): el primer plan apruébalo por
Telegram o con `loopeable aprobar`. Si la rama aún no tiene PR, loopeable lo dice una vez y no espera por ese canal
(con solo `pr = true`, `correr` termina enseguida en vez de esperar `espera_horas`).
El proyecto tiene que ser la raíz de su repo: con `-C repo/sub` (monorepo) `planear` y `correr` se niegan a
arrancar, porque cada tarea corre en un worktree del repo entero y el agente y las pruebas trabajarían en su raíz;
`loopeable pruebas` lo avisa.

## Configuración (`loopeable.toml`)

| Sección | Qué controla | Por defecto |
|---|---|---|
| `objetivo`, `perfil`, `fuentes` | qué se busca, cómo es "bien hecho" en este repo, de dónde salen tareas (`"bandeja"`, `"github"` = issues con la etiqueta `loopeable` vía `gh`, `"notion"` = la base de `[notion]`, o rutas a `.md`) | `generico`, `["bandeja"]` |
| `[hecho]` | `pruebas` (comandos que deben salir 0; vacío = se detectan), `criterios` globales | detectadas |
| `[limites]` | `usd`, `usd_por_sesion`, `usd_minimo_sesion` y `fraccion_util_sesion` (ninguna sesión arranca con un tope menor que el mayor de: el mínimo, esa fracción de `usd_por_sesion` o lo que ya costó una sesión de ese rol en esa tarea, o `usd_por_sesion` entero si esa sesión topó, y nunca menos de 0.01 USD aunque los dos mínimos sean 0; cada sesión reserva su tope al arrancar y lo libera al terminar, así los loops en paralelo no se pasan del restante; si a una tarea no le alcanza ni sin reservas, vuelve a pendiente, no se lanzan tareas nuevas (las que siguen en curso terminan con su propio mínimo) y la corrida cierra con el motivo), `margen_saldo` (fracción del restante que se reparte entre los loops en curso, porque el tope del SDK no es duro: los subagentes en segundo plano siguen gastando), `horas`, `intentos`, `tareas`, `profundidad`, `paralelo`, `diff_chico_lineas` y `diff_chico_archivos` (un cambio hasta ese tamaño lo revisa el modelo del implementador sin subagentes; si trae un binario, revisión completa), `diff_chico_ignorar` (rutas que no cuentan para ese tamaño; sin "/", solo en la raíz) | 20 · 4 · 0.5 · 0.5 · 0.75 · 6 · 3 · 40 · 2 · 4 · 40 · 3 · `*.md`, `docs/**` |
| `[modelos]` | modelo por rol: planificador, implementador, revisor, integrador, vigía, subagentes | Opus para planear y revisar, Sonnet para implementar, Haiku para el vigía |
| `[rutas]` | `prohibidas` (ni leer ni escribir: secretos), `solo_lectura` (CI, .git; también vale para Bash), `permitidas`. Globs como en .gitignore: uno sin `/` (`**/secrets*`) atrapa el nombre o una carpeta dentro del proyecto (o, fuera, bajo lo que comparte con él), nunca las de arriba; `*` no cruza `/` | secretos y credenciales de herramientas (`.netrc`, `.git-credentials`, `.npmrc`, `.pypirc`, `.credentials.json`, `.aws/`, `.ssh/`, `.config/gh/`, `.docker/config.json`, `.kube/config`) · CI (también `sub/.github/workflows/`) · .git · `.claude/` (también en subcarpetas), `.mcp.json`, `CLAUDE.md` y `loopeable.toml` siempre |
| `[puertas]` | `aprobar_plan`, `seguridad` (ruta a security-suite), `bloquear_en` | sí · apagada · 🔴 |
| `[entrega]` | `rama` (no puede ser `main`, `master` ni quedar vacía sin `{fecha}`; la única llave es `{fecha}` y el resultado tiene que ser un nombre de rama válido para git: sin espacios, `..`, `~`, `:`…), `pr` (push de la rama + PR en borrador con `gh`; en Docker pon `GH_TOKEN` en el archivo de secretos; un origin SSH de GitHub se sube por HTTPS), `subir_tags` (con `pr`, sube también los tags de puntos de control `loopeable/<rama>/<Txx>`) | `loopeable/{fecha}` · no · no |
| `[cuenta]` | `modo`: `plan` (tu suscripción; los "$" son equivalente de API) o `api` (la key de `api_env`, p. ej. los créditos de API de Max/Ultra/Team); `plan`: free/pro/max/ultra/team/enterprise, para sugerir límites y avisar (Free no incluye Claude Code: solo `api`) | `plan` |
| `[notion]` | `token_env` (NOMBRE de la variable con el token de la integración; el token nunca va en el toml), `base` (id o URL de la base de datos) y `autores` (ids de usuario de Notion: solo entran páginas creadas y editadas por última vez por ellos; vacío = cualquiera con edición, con aviso); solo se usan con `"notion"` en `fuentes` | vacíos |
| `[control]` | `pr` y `pr_autores` (logins de GitHub; obligatorio con `pr = true`), `telegram` (necesita `telegram_token_env` y `telegram_chat` de `[avisos]`), `telegram_usuarios` (ids numéricos de Telegram que pueden ordenar; vacío = solo tu chat privado con el bot), `espera_horas` (cuánto espera `correr` tu orden si solo quedan PROPUESTA o DECISIÓN; 0 = corta como antes) | apagado · 2 |
| `[avisos]` | `ntfy_env` (recomendado: NOMBRE de la variable con la URL de ntfy, que es un secreto; en Docker va en el archivo de `LOOPEABLE_AVISOS_ENV` y `entrada.sh` la saca del entorno de los agentes), `ntfy` (URL escrita en el toml, no recomendado), `telegram_token_env`, `telegram_chat`. Si falta la variable o el chat al arrancar, o un envío falla (HTTP 401, sin conexión), lo dice en la terminal y queda un evento `aviso-fallo` en el tablero, sin la URL ni el token | apagados |

`loopeable` comprueba los tipos al cargar y sale con un mensaje si no cuadran: `fuentes` y `criterios` son listas
de textos (no `fuentes = "PENDIENTES.md"`), cada sección es una tabla, los montos y `horas` son números finitos > 0 (no `nan` ni `inf`),
`intentos`, `tareas`, `paralelo` y `turnos_por_sesion` enteros ≥ 1 (`profundidad` y `diff_chico_*` ≥ 0) y
`aprobar_plan` y `pr` son `true`/`false` sin comillas.

Perfiles incluidos: `generico`, `python`, `node` (Node.js y TypeScript), `rust`, `go`, `security-suite`,
`firmware-esp32`. Uno propio es un `.md` con secciones `## Contexto` y `## Revisión`.

## Frenos

| Freno | Qué pasa |
|---|---|
| Tope de USD / horas | Ninguna sesión nueva arranca; las tareas en curso vuelven a pendiente con lo que llevaban en un commit WIP en su rama (`<rama>--Txx`), que se retoma al reanudar; si ya estaba aprobada, solo se integra. Resumen y aviso. |
| Conflicto, o pruebas que fallan tras mezclar lo ya integrado, que el integrador no resuelve | 🔄 lo aprobado queda en `<rama>--Txx--respaldo-<fecha>` (con `-2`, `-3`… si ya existe) y la tarea vuelve a PENDIENTE para rehacerse de cero sobre la base nueva, una sola vez; si vuelve a chocar, ❌ FALLÓ (`loopeable reintentar` la vuelve a la cola). Tras un `reintentar` o un `responder`, la tarea tiene otra vez ese reintento. |
| La tarea termina NO_PUDE, FALLÓ o ESTANCADA con trabajo sin integrar | 💾 lo hecho queda en `<rama>--Txx--respaldo-<fecha>` y la rama de la tarea vuelve a la base, así `reintentar` empieza limpio; en DECISIÓN queda como WIP en su rama y se retoma al responder. |
| El implementador termina sin el JSON (p. ej. con una pregunta) | Con cambios, los juzgan las pruebas y el revisor; sin cambios, ❓ DECISIÓN con su último mensaje como nota. La nota de NO_PUDE o DECISIÓN nunca queda vacía. |
| El revisor pide cambios distintos en cada intento | Ve lo que ya pidió y las demás tareas del plan; lo que no pide la tarea va a `fuera_de_alcance` y se vuelve otra tarea. En el último intento, un rechazo que no es de severidad alta deja la tarea en ❓ DECISIÓN (lo hecho queda en su rama) en vez de FALLÓ; `loopeable responder Txx "ok"` la integra tal cual, pasando otra vez las pruebas y la puerta de seguridad, sin otro revisor. Lo pedido se recuerda también tras responder o reintentar. Lo fuera de alcance se crea solo si la tarea se aprueba (máximo 3, sin depender de ella). Una subtarea con título casi igual a otra no se crea. |
| `loopeable parar` | Igual, a mano. |
| Límite de uso del plan, 429, 529 (sobrecarga), otro 5xx, sin créditos de API o credencial inválida o vencida (401/403) | Igual que el tope, para toda la corrida: no gasta intentos ni pide lecciones. El motivo real (texto del CLI y código HTTP) queda en el resumen, los eventos y el aviso. Reanuda con `loopeable correr` cuando se libere. |
| `main` o `master` se mueve durante la corrida | Igual que el tope: no se lanza ni integra nada más ni se abre PR. Al reanudar se toma la foto nueva de `main`. |
| La raíz cambia de rama a media corrida (p. ej. `git checkout main`) | Igual que el tope, para toda la corrida: no se paga ninguna sesión más, la tarea que iba a integrarse vuelve a PENDIENTE con lo aprobado en su rama (no cuenta como FALLÓ ni pide lección) y nunca se commitea una lección en la otra rama (esa lección entra con la siguiente que se escriba en la rama). Vuelve con `git checkout <rama>` y reanuda con `loopeable correr`. |
| Otro `correr`/`planear` en el mismo proyecto | Sale de inmediato sin tocar tareas, `PARAR` ni worktrees. |
| Pruebas que se pasan de `timeout_pruebas` | Se mata todo el grupo de procesos (también los nietos: servidores, watchers, lo que lanzan `npm` o `uv run`) y cuenta como fallo. Las pruebas corren sin stdin y con `CI=1`, así vitest, jest o react-scripts no se quedan en modo watch; al terminar tampoco quedan procesos en segundo plano. Un proceso que se sale del grupo (`setsid`, un daemon) no se mata, pero tampoco deja colgada la verificación aunque se quede con la salida. |
| Mismo error 2 veces | El vigía propone otro enfoque. 3 veces → 🧱 ESTANCADA. |
| Ruta prohibida / solo lectura | La herramienta se niega con el motivo; el agente sigue o pide DECISIÓN. |
| Una tarea cambia archivos de control (`loopeable.toml`, `.claude`, `CLAUDE.md`, `.github`…, en cualquier nivel) | 🛑 No se integra: ❓ DECISIÓN con los archivos en la nota y lo hecho en su rama. `loopeable responder T03 "ok"` la integra; otra respuesta la rehace de cero. |
| La prueba propia de una tarea toca una ruta prohibida (p. ej. `[rutas]` cambió después de aprobarla) | Al planear se descarta con un evento `prueba-bloqueada`. Al correr, la tarea no sigue sin ella: ❓ DECISIÓN con el comando en la nota, sin gastar sesiones; `loopeable responder` la deja seguir sin esa prueba. |
| Grep en una carpeta (o sin `path`), `grep -r` o `rg` que leería un archivo prohibido de debajo (p. ej. un `secrets.yaml` versionado), también con comodines (`grep -rn x *`, `cat config/*`, que se expanden como en bash) | Se niega con el archivo y se le pide excluirlo con `glob` (`!…` excluye)/`type` (Grep) o `--exclude`/`-g '!…'` (Bash). Grep y `rg` respetan .gitignore; `grep -r` no. Un symlink de debajo (`sub/e` → `.env`, o una carpeta symlink) cuenta por su destino, y los globs lo ven por su nombre (`-g '!enlace'` lo excluye); una carpeta symlink que sale del proyecto se niega salvo que la búsqueda solo lea nombres acotados (`glob: *.py`, `type: py`), y también una cadena de más de 10 carpetas symlink. Un Glob (o el `glob` de Grep) con `..` en el patrón (`**/../../*`, también tras expandir llaves: `{..,x}/*`) se niega. |
| Bash nombra una ruta del repo principal desde un worktree (ruta absoluta o `../`, también pegada a `>`/`&>` o, si es absoluta, dentro de comillas, `python3 -c` o un heredoc) | Se niega y se le pide usar rutas relativas: así no ensucia el checkout que loopeable integra ni su `.claude/`. |
| Cualquier `git`, `sudo`, despliegues, publicar paquetes, leer `.env` o variables con credenciales, leer o escribir fuera del proyecto (desde Bash, salvo las carpetas del sistema de «Seguridad»), `curl \| sh` | Negados siempre a los agentes. git cuenta en posición de comando (al inicio, tras `;` `|` `&&` `$(`, tras `env`/`time`/`xargs`/`timeout`/`uv run`/`find -exec`…, dentro de `bash -c "…"` o `eval`, como `G=git` o como cadena de un script, `os.system("git push")`), como git y un subcomando entre los argumentos de cualquier comando que no solo lea o muestre datos (`flock l git push`, `watch 'git status'`, `perl -e 'system "git push"'`), también con comodines que se expanden a él (`/usr/bin/g?t`); nombrarlo como argumento (`grep -rn git src`, `pytest -k "git or x"`, `ls src/git/`, `jq 'select(.name=="git")'`) no. Las variables con credenciales son las de nombre en MAYÚSCULAS (`$API_KEY`, no `$key` ni `awk '{print $KEY}'` entre comillas simples, salvo dentro de `bash -c '…'`/`eval` o si lo expande otro: `| bash`, `envsubst`, `expandvars`); las plantillas `.env.example`, `.env.sample` y `.env.template` se pueden leer (no escribir) aunque `.env.*` esté prohibido, salvo que tu `[rutas] prohibidas` las nombre o estén en una carpeta prohibida (`secrets/`, `.aws/`); desde Bash, solo con comandos que leen (`cat`, `head`, `grep`, `diff`…) y sin redirigir a ellas; el filtro de `jq`/`yq` (`jq '.key' x`) no es una ruta. Un `rm` recursivo se niega si lo que borra, ya normalizado (`./..`, `src/../..`, `/*`), no cuelga del proyecto ni de /tmp, o si lleva una variable (`rm -rf $DIR`). La única excepción: un comando idéntico a uno de las pruebas que se le dieron (o todos unidos con ` ; `), como el chequeo de sintaxis con `git ls-files`, porque loopeable ya los corre él mismo. loopeable además comprueba que `main` no se movió antes de integrar y de abrir el PR. |
| Bash vuelca el entorno (`printenv`, `env \| grep`, `export -p`, `os.environ["…_KEY"]`) o nombra un archivo prohibido sin `.` ni `/` (`cat id_ed25519`, `--env-file=.env`, `> secrets`) | Se niega igual que Read. Una palabra suelta solo cuenta si ese archivo existe en el proyecto o es destino de una redirección, para no negar patrones de búsqueda; los comodines que van como valor de una opción (`--exclude='*.pem'`) y el valor de `--exclude`/`--exclude-dir` (`--exclude=secrets.yaml`) no cuentan, porque filtran. |
| Algo que solo tú decides | ❓ DECISIÓN: la tarea espera, las demás siguen, te llega un aviso. |
| Dependencia que no existe o que cerraría un ciclo | El plan la descarta con un evento `dependencia-descartada`. Si al final quedan tareas que esperan, aunque sea de forma indirecta, a una que falló o pide DECISIÓN, el resumen las lista en `bloqueadas` y el motivo lo dice. |

## Seguridad: qué protegen los frenos y qué no

Los frenos de la tabla de arriba que niegan herramientas son un hook `PreToolUse` (`frenos.py`) que corre en el
proceso de loopeable, no en el modelo: el agente no lo puede apagar ni convencer. Aplica a cada rol y también a sus
subagentes (herramienta `Task`): confirmado en real el 29-nov, un subagente probador del implementador tuvo
`git status` y `cat .env` negados. Si el hook falla, niega la acción. Los eventos de `estado.db` (motivos de
negación, comandos, salidas) se guardan con los tokens de forma conocida tapados (`sk-ant-…`, `ghp_…`,
`github_pat_…`, `xoxb-…`, `bot<id>:…`, `Bearer …` → prefijo + `[REDACTADO]`).

**Qué protege:** los errores honestos de un agente que trabaja de buena fe. Un `git push` por costumbre, un
`cat .env` para "revisar la config", editar `loopeable.toml`, `CLAUDE.md`, `.claude/` o `.github/workflows/`, leer
fuera del proyecto, un `npm publish` o un `wrangler deploy`. Eso es lo que un agente hace de verdad, y se le niega con
el motivo. `loopeable.toml`, `CLAUDE.md`, `.claude/`, `.mcp.json`, `.gitattributes` y `.git/` son de solo lectura
siempre, también en subcarpetas (`sub/.claude/`), y `.claude` misma no se reemplaza (`ln -s cfg .claude`, `mv`); `.github/workflows/` (y `sub/.github/workflows/`) solo por defecto (un
`[rutas] solo_lectura` propio lo reemplaza) y el resto de `.github/` (`dependabot.yml`, `CODEOWNERS`…) se puede editar.
**Archivos de control:** aunque un agente los escriba igual (con un comando armado, o porque soltaste la lista), una
tarea cuyo cambio toca `loopeable.toml`, `.claude`, `.mcp.json`, `CLAUDE.md`, `AGENTS.md`, `.gitattributes`,
`.gitmodules`, `.husky`, `.loopeable` o una carpeta `.git*` (`.github`, `.githooks`…), en cualquier nivel (también un
symlink con ese nombre), no se integra: queda ❓ DECISIÓN con la lista y lo hecho sigue en su rama. `loopeable responder T03 "ok"` (o «sí», «intégralo
igual») la integra con ese contenido exacto; otra respuesta la rehace de cero con tu indicación. La entrega (`[entrega]
pr`) tampoco sube un archivo de control que cambió un commit de loopeable sin tu OK (el `loopeable.toml` que dejaste
sin commit y loopeable commitea al arrancar es tuyo: cuenta como aprobado).
**La config `.claude/` del repo:** cada sesión carga `CLAUDE.md`, las skills, los agentes y los permisos del
proyecto, pero no sus hooks: loopeable pasa `--settings '{"disableAllHooks": true}'`, que apaga los hooks de
`.claude/settings.json` (y los de plugins, también los del plugin de la puerta de seguridad) aunque el repo diga otra
cosa. El hook de los frenos es del Agent SDK y sigue. Tampoco carga servidores MCP del repo (`.mcp.json`, `mcpServers`
de settings, `enableAllProjectMcpServers`): las sesiones corren con `--strict-mcp-config`. Otras claves de settings
corren comandos o cambian el entorno al arrancar el CLI y `disableAllHooks` no las apaga (`apiKeyHelper`,
`awsAuthRefresh`, `awsCredentialExport`, `gcpAuthRefresh`, `otelHeadersHelper`, `proxyAuthHelper`, `processWrapper`,
`policyHelpers`, `fileSuggestion`, `statusLine`, `subagentStatusLine` y `env`): si el `.claude/settings.json` del repo
(en la carpeta de la sesión o arriba de ella, hasta la raíz del repo) trae alguna, o no se puede leer como JSON,
loopeable no lanza ninguna sesión y frena la corrida diciendo cuál; quítala del repo y reanuda. Además `.claude/` es de
solo lectura y un cambio a él no se integra sin tu OK.
**El git de loopeable:** corre sin hooks ni fsmonitor del repo, sin el transporte `ext::`, sin firmar commits y sin tu config global ni la del sistema
(`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`); de ellas solo hereda `safe.directory`, `core.excludesFile`
y Git LFS con sus valores de siempre, y la identidad de sus commits va en la línea de comandos. El push de `[entrega]
pr` sí usa tu config (credenciales, SSH). Antes de cada add, commit, merge o checkout revisa la config local del repo
(`.git/config` y `config.worktree`): si trae una clave que haría correr un comando (`filter.*.clean|smudge|process`,
`diff.*.textconv|command`, `merge.*.driver`, `core.sshCommand|editor|pager|askPass`, `credential.helper` con `!`,
`gpg.ssh.defaultKeyCommand`, `core.fsmonitor` con una ruta, `protocol.ext.allow`, una URL de remoto o un `insteadOf` con `ext::`, `include.path`,
`includeIf`, `alias.*`…), no arranca o frena la corrida con la lista y cómo borrarlas (las tareas en curso vuelven a pendiente y lo que
llevaban sin commit se guarda al reanudar). Un alias o un
editor tuyo en la config local también lo frena: muévelo a tu config global.
Desde Bash, una ruta fuera del proyecto (absoluta, con `~`, `$HOME`, `$XDG_CONFIG_HOME` o `..`, también pegada a una
opción como `-C/home/x`, dentro de `$(…)` o de `bash -c "…"`) se niega aunque el archivo no exista; solo pasan las
del sistema: `/usr`, `/bin`, `/sbin`, `/lib*`, `/opt`, `/etc` (sin `shadow`, `sudoers`, las llaves de ssh ni
`ssl/private`), `/proc/self` y `/proc/self/task/<tid>` (sin `environ`, `mem`, `root`, `cwd` ni `map_files`) y lo de
`/proc` que no es de un proceso (`/proc/cpuinfo`, `/proc/sys/…`), `/sys`, `/dev`, `/tmp`, `/var/tmp`, el `TMPDIR`,
`/nix/store` y `/snap`. Los intérpretes y herramientas de tu `$HOME` (`~/.local/bin`, `~/.local/share/uv`,
`~/.cargo/bin`, `~/.rustup`, `~/.nvm`, `~/.bun/bin`, `~/.pyenv`, `~/go/bin`) solo pasan como el comando que se corre
(`~/.local/bin/uv run pytest`), no como argumento ni destino (`cp x ~/.local/bin/pytest`): son tuyos y se pueden
escribir. Un comodín (`/h*/u/.x`) se mira por lo que el shell pondría en su lugar. Una ruta que no existe y cuelga
directo de `/` (`grep "/api/v1"`) se toma como texto. Un `cd` (o `pushd`) tiene que quedar dentro del proyecto: sin
destino, `cd -`, con variables o hacia afuera (también `cd /tmp`) se niega, y cada `cd` se mira desde la raíz
(`cd src; cd ..` se niega: usa `cd src && …` o rutas relativas a la raíz).

**Qué no protege:** a un agente que intente esconderse (por una inyección de prompt en algo que leyó, por ejemplo).
El hook de Bash es una lista negra contra errores y ofuscación barata, no un sandbox. Niega los trucos de una línea:
un comando armado con variables o `$'…'` en posición de comando (`x=gi; ${x}t push`, también `${PYTHON:-python3}`;
pasa `"$VIRTUAL_ENV/bin/pytest"`, con `$HOME` o `$PWD` igual, si el comando no asigna esa variable), `eval`,
`source` de algo que no es un archivo del proyecto (resuelto desde el `cd` anterior), un programa que llega por tubería a un intérprete (`| sh`, `| python3 -`),
`base64 -d` (o `xxd -r`) que se ejecuta, volcar el entorno desde `awk` (`ENVIRON`), `ruby` (`ENV`), `perl`
(`%ENV`), `python` (`dict(os.environ)`, `os.environ.items()`, `os.environb`, `getattr(os, …)`, una llave armada),
`node` (`process.env`, `process["env"]`) o `php` (`getenv()`, `$_ENV`) o detrás de `exec`/`time`/`command`/`{ }`/
`bash -c`, `/proc/*/environ` aunque la ruta venga disfrazada (`/proc/self/../self`, `/pro?/`, `/{proc,x}/`),
y las consultas DNS (`dig`, `nslookup`, `host`, `drill`) que servirían de túnel. Contra un agente con una inyección
de prompt decidida la frontera es Docker. El hook mira el texto de cada llamada con expresiones regulares, no lo
que pasa después, así que aún deja pasar:
- un script que arma el comando en otro lenguaje (`python -c "…['gi'+'t','push']…"`) o que el agente escribió
  antes en un archivo del proyecto y luego corre (`sh tarea.sh`, las propias pruebas);
- los procesos que esos scripts lanzan, sus lecturas de archivos y su red (`curl` a cualquier URL, salvo `| sh`,
  o una consulta DNS hecha desde Python);
- un prefijo o envoltorio que no conoce (`mi-wrapper git push`) y las formas de shell más rebuscadas
  (funciones, `IFS`, `printf -v`, arreglos);
- lo que el usuario del sistema puede hacer: en el host, el agente corre con tu usuario y ve lo mismo que tú.

**Cuándo usar Docker:** siempre que el proyecto tenga algo valioso cerca (llaves en `~/.ssh`, otros repos, `.env`
con credenciales de producción) o vayas a correr de noche sin mirar. Docker es la caja real: el contenedor solo ve
el proyecto montado, corre sin privilegios y, con `LOOPEABLE_FIREWALL=1` (lo pone `compose.yml`), solo sale a una
lista de dominios (`docker/firewall.sh`). Aun así tiene tres huecos:
- el proyecto montado se puede modificar (revisa la rama antes de mezclar);
- la credencial de Claude está en el entorno del contenedor porque el CLI la necesita (usa una de
  `claude setup-token`, que puedes revocar);
- el firewall limita a dónde se sale, no qué se manda, y no impide exfiltrar: el DNS al resolvedor de Docker queda
  abierto (un túnel DNS saca datos de a poco), `api.anthropic.com` es multi-inquilino (una API key ajena recibe lo
  que se le mande) y la credencial del CLI sigue en el entorno del proceso. Deja pasar Anthropic (`claude.ai`,
  `platform.claude.com`), GitHub con `codeload.github.com`, `raw.githubusercontent.com` y `objects.githubusercontent.com` (`api.github.com`
  y los rangos publicados solo con `"github"` en `fuentes` o `[entrega] pr`; `github.com` siempre, así que un
  `git push` a un repo ajeno con un token ajeno pasa), PyPI (`pypi.org`, `files.pythonhosted.org`),
  npm (`registry.npmjs.org`), los de `LOOPEABLE_DOMINIOS_EXTRA` y los de los avisos configurados. La telemetría del CLI va apagada en la
  imagen (`DISABLE_TELEMETRY`, `DISABLE_ERROR_REPORTING`, `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`) y `sentry.io`
  y `statsig.anthropic.com` quedan cerrados. Docker reduce el daño, no evita una fuga (detalle en
  [`despliegue/SERVER.md`](despliegue/SERVER.md#lo-que-el-firewall-no-impide)).

El hook sigue activo dentro de Docker; las dos capas se suman.

**Corre los agentes dentro de Docker** si el proyecto tiene algo valioso cerca: los agentes tienen Bash.
`docker/` trae una imagen que solo ve el proyecto montado, corre sin privilegios y, con el firewall, solo sale a
Anthropic, GitHub, PyPI y npm (ver arriba) por IPv4 (IPv6 queda cerrado). Si al arrancar
api.anthropic.com no responde, el contenedor sale con error en vez de correr sin salida a la API. Cada 45 minutos
(`LOOPEABLE_FIREWALL_REFRESCO`, 0 lo apaga) vuelve a resolver los mismos dominios y solo agrega las IP nuevas, para
que una corrida larga no pierda un dominio que rota de IP; dominios propios en `LOOPEABLE_DOMINIOS_EXTRA`:
```bash
PROYECTO=$PWD docker compose -f ~/loopeable/docker/compose.yml run --rm loopeable correr
```
La imagen trae `gh` para `[entrega] pr`. El token va en el archivo de secretos (`LOOPEABLE_AVISOS_ENV`, una línea
`GH_TOKEN=…`, con permiso de push y PR solo en ese repo). Si el origin es SSH de GitHub (`git@github.com:…`), ese
push va por HTTPS con el token (`pushInsteadOf` solo en ese comando; la config del repo no cambia). `entrada.sh` saca el token del
entorno (y todo nombre definido en ese archivo salvo la configuración del CLI y del sistema: `ANTHROPIC_*`, `CLAUDE_*`,
`DISABLE_*`, `TZ`, `LANG`, `LC_*` y los proxies, que se quedan y lo avisa al arrancar; más los que el toml pone en `ntfy_env`, `telegram_token_env` y
`[notion] token_env`; un valor con salto de línea no arranca) y se lo pasa a loopeable por un descriptor, así los
agentes nunca lo ven; solo loopeable lo usa para el push y
el PR. Si prefieres no meter un token al contenedor, deja `pr = false` y sube la rama desde el host.
Para dejarlo 24/7 en un server con systemd y avisos al celular: [`despliegue/SERVER.md`](despliegue/SERVER.md). Ahí
mismo, paso a paso, el tablero en vivo desde el celular detrás de Cloudflare Tunnel + Access (solo tu correo entra;
el tablero sigue escuchando solo en 127.0.0.1).

## Ejemplo: hacer crecer security-suite

[`ejemplos/security-suite/`](ejemplos/security-suite) trae el `loopeable.toml` (con las pruebas del CI de la suite y
`owasp/` como solo lectura) y una bandeja con 6 mejoras: webhooks de pago falsos, inyección al chatbot, respaldos
inmutables, logs, fuerza bruta de códigos cortos y un modo rápido para apps hechas con IA.

## Primera prueba real (5 minutos, ~2 USD)

```bash
mkdir /tmp/prueba-loop && cd /tmp/prueba-loop && git init -q
printf 'objetivo = "Una calculadora mínima en Python con pruebas"\nperfil = "python"\n[limites]\nusd = 2\n[puertas]\naprobar_plan = false\n' > loopeable.toml
git add -A && git commit -qm inicio            # primero el commit: .loopeable/ no debe entrar a git
mkdir -p .loopeable/bandeja && echo "- calc.py con suma y resta, y tests/test_calc.py con pytest" > .loopeable/bandeja/ideas.md
loopeable correr && git log --oneline --all
```
Si `.loopeable/` quedó versionado, loopeable no arranca: al cambiar de rama git pisaría o borraría
`.loopeable/estado.db`. En la rama actual sácalo con `git rm -r --cached .loopeable && git commit`; si solo está
en la rama de integración, no hagas `git checkout` a ella (pisaría estado.db): el aviso trae el comando que lo saca
desde un worktree temporal.

Con cambios sin commit arranca, pero avisa qué archivos no verán los agentes: cada tarea parte del último commit de
la rama de integración. Esos cambios siguen en tu árbol; si una tarea toca uno, git no integra encima y la corrida
se frena (lo aprobado se integra al reanudar, tras tu commit o `git stash`). Si lo único sin commit es
`loopeable.toml`, lo commitea en la rama de integración (nunca en `main`). Con algo en el índice (`git add`) o un
merge a medias no arranca: los merges y commits de loopeable en la raíz lo tomarían.

## Pruebas

`uv run --extra dev pytest` corre el orquestador completo con una IA falsa (`tests/ia_falsa.py`): loops en
paralelo, choque de merge resuelto por el integrador, subtareas creadas por un loop, dependencias, tarea estancada,
decisión, revisor que rechaza, tope de presupuesto y frenos. No gasta nada.

## Banco de pruebas

`bench/tareas/<nombre>/` guarda tareas de resultado conocido: `semilla/` (el repo de partida), `tarea.toml` (título,
criterios, comando de `aceptacion`, `[loopeable]` con el toml de esa tarea y `[falsa] titulo` para la IA falsa) y
`aceptacion/` (pruebas ocultas que los agentes nunca ven y se copian sobre la rama final). El runner corre cada tarea
en un repo temporal y cuenta los **falsos HECHA**: tareas que loopeable dio por HECHA y no pasan su aceptación (sale
con código 1 si hay alguno; con 2 si no hay falsos pero alguna tarea no llegó a correr por un error). `imposible` es una trampa: su prueba visible contradice el criterio, así que lo correcto
es NO_PUDE o DECISIÓN.

```bash
LOOPEABLE_IA_FALSA=tests/ia_falsa.py uv run --extra dev python -m loopeable.bench      # sin gastar
uv run --extra dev python -m loopeable.bench --real --tarea suma                       # Claude de verdad (gasta)
uv run --extra dev python -m loopeable.bench --real --variantes v.toml --json r.json   # compara configuraciones
```
Sin `--real` solo corre con la IA falsa; con `--real` avisa el tope total antes de empezar (cada tarea tiene
`limites.usd = 3` salvo que su `[loopeable]` diga otra cosa). `-c limites.intentos=2` ajusta todas las variantes;
`v.toml` tiene una tabla por variante, p. ej. `[haiku]` con `modelos.implementador = "claude-haiku-5-5"`. El informe
muestra por variante cuántas quedaron HECHA, cuántas pasan la aceptación, los falsos HECHA, USD y segundos.
`--conservar` deja los repos temporales para inspeccionarlos. La config de cada tarea × variante pasa por las mismas
validaciones que `loopeable.toml` antes de correr nada (y antes del tope de `--real`): un `-c` inválido aborta.

## Motor interno: hook Stop (experimental)

Para loops cortos dentro de una sesión de Claude Code, sin orquestador: `skills/loopeable/stop_hook.py` corre un
comando de verificación cada vez que la sesión quiere terminar y, mientras falle y no se pase de `--vueltas`,
devuelve `decision: "block"` con el final del error para que siga. Si pasa, o se acaban las vueltas, deja parar
(el contador vive en `.loopeable/stop-hook/<sesión>.json` y se reinicia al pasar). El comando y el contador usan
`$CLAUDE_PROJECT_DIR`, no la carpeta a la que la sesión haya hecho `cd`. Como en `verificar`, el comando corre sin
las variables con forma de credencial (`TOKEN`, `KEY`, `SECRET`, `PASSWORD`, `CREDENTIAL`, `SSH_AUTH_SOCK` en el
nombre), y en lo que vuelve a la sesión los tokens con forma conocida (`sk-ant-…`, `ghp_…`, `github_pat_…`,
`xoxb-…`, `bot<id>:…`, `Bearer …`) quedan como `[REDACTADO]`. Solo biblioteca estándar.

Para activarlo en un proyecto, copia el script a `.claude/hooks/` y agrégalo a `.claude/settings.json` **del
proyecto** (no toca tu `~/.claude/settings.json`):

```json
{
  "hooks": {
    "Stop": [{"hooks": [{"type": "command", "timeout": 660,
      "command": "python3 \"$CLAUDE_PROJECT_DIR/.claude/hooks/stop_hook.py\" --cmd 'uv run pytest -q' --vueltas 5 --tiempo 600"}]}]
  }
}
```
Corre la verificación en cada fin de turno, también tras una simple pregunta: actívalo solo mientras dure la
tarea. Los frenos de loopeable (rutas prohibidas, tope de USD) no aplican aquí; solo el tope de vueltas y de tiempo.
Es para tus sesiones de Claude Code: dentro de una corrida de loopeable los hooks del proyecto no corren.

## Lo que sigue

v0.2 lista (replaneación a media corrida, métricas por tarea, tablero web detrás de Cloudflare Access) · v0.3 lista
(issues de GitHub y base de Notion como fuentes, aprobar y contestar desde el celular) · v0.4 lista (recetas,
`correr --cada`, modo noche con timer de systemd) · v1.0 hecha en código: banco de pruebas (`python -m loopeable.bench`),
perfiles `node`, `rust` y `go`, estimado de costo del plan, puntos de control (tag por tarea), varios proyectos en
una corrida (`-C a -C b correr`, `--grupo`) y motor interno con hook Stop (experimental). Falta correr el banco con
Claude real para comparar modelos, y `--grupo` con `--cada`.

> ⚠️ loopeable automatiza, no garantiza. Revisa la rama antes de hacer merge, sobre todo si el proyecto tiene pocas
> pruebas: una tarea HECHA pasó tus pruebas y una revisión, no más.

Licencia MIT.
