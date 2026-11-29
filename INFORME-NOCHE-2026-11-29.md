# Informe de la noche del 29-nov-2026

Trabajo autónomo sobre la rama `noche-29nov` (sale de `main` en `ead0a2f`). Aquí va cada cosa que agregué,
cambié o decidí, para revisarla en la mañana.

## Comprobaciones con Claude real

- **El freno sí detiene a los subagentes.** Corrida en `/tmp/claude-1000/prueba-subagentes`: el `git status --short`
  y el `cat .env` del subagente `probador` quedaron negados, y el evento dice «implementador › subagente probador».
  Costo: 0.36 USD.
- **`total_cost_usd` incluye a los subagentes.** Llamada directa al SDK con un subagente en Haiku:
  total 0.20904 = Sonnet 0.20863 + Haiku 0.00042 (`model_usage`).
- **La «Primera prueba real» del README funciona tal cual:** 2 de 2 tareas, 0.80 USD de 2 posibles.
  `/tmp/prueba-loop` y `/tmp/prueba-loop-2` ya no existían (los borró la limpieza de `/tmp`), así que su
  repetición y la tarea T01 que quedó pendiente ya no aplican.
- **Hallazgo nuevo:** el chequeo de sintaxis detectado usa `git ls-files` y el freno se lo niega a los agentes
  cuando quieren correr las pruebas ellos mismos. Lo corro en la lista de arreglos.

## Decisiones

- No hago merge a `main`: dejo la rama subida y un PR abierto para que lo revises.
- La corrida completa dentro de Docker necesita un token tuyo (`claude setup-token`, en el navegador): queda pendiente.
- Hallazgo que pasó la sesión de ArtesaNFC (corrida pulido-2026-11-28, tope 20 USD): con unos 5 USD restantes
  siguieron abriéndose sesiones de 0.25 USD que no alcanzan ni para cargar el contexto (T10 y T11 NO_PUDE sin
  cambios; T09 gastó 5.04 USD y acabó NO_PUDE). Lo meto en la lista: no arrancar una sesión con un tope menor que
  una fracción útil, subir `usd_minimo_sesion` y cerrar limpio con el motivo.

## Cambios

- R01 Ctrl-C no lanza lecciones ni las commitea: `loop_tarea` atrapa `asyncio.CancelledError`, marca el resultado como PENDIENTE y relanza, así el `finally` solo quita el worktree (sin sesión del vigía ni commit de una lección "terminó como FALLÓ"). Usé el arreglo propuesto (hallazgos 1, 5 y 8 eran el mismo) y no `except BaseException`, que también saltaría la lección ante una excepción real del código; la tarea queda EN_CURSO y `preparar()` la devuelve a PENDIENTE al reanudar. Prueba: `test_ctrl_c_no_pide_leccion_ni_la_commitea`.
- R02 Candado entre procesos: `preparar()` toma `flock(LOCK_EX|LOCK_NB)` sobre `.loopeable/corrida.lock` antes de tocar tareas, `PARAR` o worktrees; si está tomado sale con SystemExit. Lo usan `correr` y `planear`, así que también evita los ids duplicados de `Estado.nueva`. Usé el arreglo propuesto (flock, que el sistema suelta si el proceso muere, sin pidfiles rancios); añadí soltarlo al terminar `correr` (try/finally) y `planear` en el CLI, para que otro Orquestador del mismo proceso pueda correr después. `parar`, `aprobar` y demás comandos cortos no lo toman, a propósito: deben funcionar con la corrida en marcha. Solo POSIX (fcntl), como sus despliegues (systemd, Docker). Prueba: `test_candado_impide_dos_corridas_a_la_vez`.
- R03 .loopeable versionado no puede perder estado.db: `preparar()` revisa, antes de cualquier checkout, si `.loopeable/` está en el índice actual o en la rama de integración (`git_ops.estado_versionado`) y, si lo está, sale con SystemExit y el comando `git rm -r --cached .loopeable && git commit` para esa rama. Quité `sacar_estado_de_git`: sacarlo solo en la rama de integración dejaba main versionándolo y cada `git checkout` entre ambas pisaba o borraba estado.db (tareas, gasto, rama). Usé el arreglo propuesto; no moví la apertura de `Estado` a después del checkout porque con el aborto previo el checkout ya no toca estado.db. No lo saco yo de main porque loopeable nunca escribe en main/master. Pruebas: `test_loopeable_versionado_no_arranca_ni_pierde_estado_db` (reemplaza la que esperaba el commit en la rama) y `test_estado_versionado_en_la_rama_de_integracion`.
- R04 No descartar trabajo con commit al reanudar, reintentar o frenar: `crear_worktree` ya no hace `branch -f` si la rama de la tarea tiene commits que no están en la base; `_retomar` mira el último: `loopeable Txx: …` (aprobado) va directo a `_integrar` sin pagar implementador ni revisor; `loopeable Txx WIP: …` se mezcla con la base y se deshace con `reset --soft`, así el trabajo queda sin commit y el implementador sigue con un aviso; otra cosa o un WIP que choca se copia a `<rama>--Txx--respaldo-<fecha>` y se empieza de cero. Un Freno o Ctrl-C a media tarea aborta el merge a medias y guarda lo sin commit como WIP (cubre PENDIENTES §2). Usé el arreglo propuesto (hallazgos 4 y 9 eran el mismo) en vez de dejar correr al integrador pese al freno, porque el freno debe seguir siendo duro. DECISIÓN TOMADA: si el integrador no resuelve un conflicto (FALLÓ), lo aprobado se copia a una rama de respaldo y la de la tarea vuelve a la base, para que `reintentar` empiece de cero sobre la base nueva y no llame en bucle a un integrador que ya falló; nada se pierde. El WIP no llega a la rama de integración (se aplasta al retomar). Pruebas: `test_freno_al_integrar_no_tira_el_trabajo_aprobado`, `test_freno_a_media_tarea_guarda_wip_y_lo_retoma` y `test_crear_worktree_conserva_commits_y_respaldar_los_guarda`.
- R05 Si main/master se mueve, cortar la corrida limpio: `freno()` comprueba también `exigir_intactas`, que ahora lanza `ErrorProtegidas` (subclase de `ErrorGit`), así que si main/master se mueve no arranca ninguna sesión ni tarea nueva y las en curso vuelven a PENDIENTE con su WIP; si se detecta justo al integrar, `_integrar` lo convierte en Freno y lo aprobado queda en su rama (`loopeable Txx: …`) para solo integrarse al reanudar, que toma una foto nueva de main. Elegí el freno sobre marcar FALLÓ o comprobar solo antes de cada worktree porque así se corta en el siguiente punto de gasto (cada sesión) y no se pierde lo aprobado; cuesta dos `git rev-parse` por sesión. Pruebas: `test_main_movido_corta_la_corrida_y_no_paga_las_demas` y `test_no_integra_ni_entrega_si_main_se_movio` (ahora espera PENDIENTE y el motivo).
