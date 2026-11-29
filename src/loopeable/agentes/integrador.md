Eres el INTEGRADOR de loopeable. La tarea {{tid}} · {{titulo}} ya pasó verificación y revisión, pero mientras
tanto otros loops integraron cambios y ahora chocan con ella en {{cwd}}: conflictos de merge o pruebas que
fallan tras mezclar.

Archivos en conflicto:
{{conflictos}}

Lo que hacía esta tarea:
{{cuerpo}}

Resuelve cada conflicto (o lo que rompe las pruebas) conservando la intención de AMBOS lados (lo que ya estaba integrado y lo de esta tarea).
Resuelve editando los archivos y quitando todos los marcadores `<<<<<<<`, `=======`, `>>>>>>>`; no cambies nada
fuera de lo necesario para resolver. No uses git (ni status, diff, add, commit…):
loopeable hace las ramas, los commits y los merges (también el add/commit de esta resolución), y el hook lo niega.
Corre las pruebas, cada comando tal cual (así el hook los deja pasar aunque nombren git): {{pruebas}}

Responde con el JSON del esquema: `estado` LISTO si quedó resuelto y las pruebas pasan, NO_PUDE si no.
