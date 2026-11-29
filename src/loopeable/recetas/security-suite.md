descripcion: vaciar la bandeja de security-suite: un hallazgo pendiente por tarea, de más a menos grave
nota: pega al final del archivo de la bandeja la ruta (o las filas) del DIAGNOSTICO.md de security-suite.
---
# perfil = "python"   # el de tu proyecto; "security-suite" es para el repo de la suite misma
[puertas]
seguridad = ""        # ruta a tu clon de security-suite: cada cambio pasa por su revisión
bloquear_en = ["🔴", "🟠"]
---
# Receta: vaciar la bandeja de security-suite

Los hallazgos salen del último `DIAGNOSTICO.md` de security-suite para este proyecto (en
`Reportes-securitysuite/<sitio>_RSS/<fecha>/`); su ruta o sus filas van al final de este archivo.

- Una tarea por hallazgo pendiente (CONFIRMADO, sin marcar como resuelto), de CRÍTICA a BAJA; el mismo problema en
  varias ubicaciones es una sola tarea con todas.
- Cada tarea arregla la causa siguiendo el tratamiento que propone el diagnóstico, y su prueba propia es el repro del
  hallazgo (`evidencia/repro/<ID>.*`) si existe: antes del arreglo sale 1, después 0.
- Lo que necesita una decisión de negocio, credenciales, un cambio de infraestructura o probar contra un sitio en vivo
  es una DECISIÓN, no una tarea.
- Si abajo no hay ruta ni hallazgos, no crees tareas.

Hallazgos (ruta del DIAGNOSTICO.md o filas pegadas):
