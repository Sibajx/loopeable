descripcion: vaciar la bandeja de security-suite: un hallazgo pendiente por tarea, de más a menos grave
nota: pega al final del archivo de la bandeja las filas del DIAGNOSTICO.md y el contenido de cada `evidencia/repro/<ID>.*` (no su ruta: los agentes no leen fuera del proyecto). En el toml sugerido `seguridad = ""` deja la puerta APAGADA: pon la ruta a tu clon de security-suite para que revise cada cambio y `bloquear_en` cuente.
---
# perfil = "python"   # el de tu proyecto; "security-suite" es para el repo de la suite misma
[puertas]
seguridad = ""        # ¡vacío = puerta apagada y bloquear_en no hace nada! Pon la ruta a tu clon de security-suite
bloquear_en = ["🔴", "🟠"]
---
# Receta: vaciar la bandeja de security-suite

Los hallazgos salen del último `DIAGNOSTICO.md` de security-suite para este proyecto. Ese archivo y sus repros viven
fuera del proyecto (`Reportes-securitysuite/<sitio>_RSS/<fecha>/`), donde ningún agente puede leer: por eso sus filas
y el contenido de cada repro van pegados al final de este archivo. Una ruta sola no sirve.

- Una tarea por hallazgo pendiente (CONFIRMADO, sin marcar como resuelto), de CRÍTICA a BAJA; el mismo problema en
  varias ubicaciones es una sola tarea con todas.
- Cada tarea arregla la causa siguiendo el tratamiento que propone el diagnóstico. Si abajo está pegado el repro del
  hallazgo, copia su contenido completo en la descripción de la tarea: el implementador lo guarda dentro del proyecto
  como su prueba propia (antes del arreglo sale 1, después 0). Si no hay repro, la prueba la escribe el implementador.
- Lo que necesita una decisión de negocio, credenciales, un cambio de infraestructura o probar contra un sitio en vivo
  es una DECISIÓN, no una tarea.
- Si abajo no hay filas pegadas (solo una ruta, o nada), no crees tareas: crea una DECISIÓN que pida pegar las filas.

Hallazgos (filas pegadas del DIAGNOSTICO.md y, debajo, el contenido de cada `evidencia/repro/<ID>.*`):
