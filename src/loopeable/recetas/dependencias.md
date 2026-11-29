descripcion: actualizar las dependencias una por una, cada una con sus pruebas en verde
---
# objetivo = "Dependencias al día, una por una y con las pruebas en verde"
[hecho]
criterios = ["Cada tarea actualiza una sola dependencia (y el lockfile); si su versión nueva rompe algo que no se arregla en esa tarea, se deja la versión anterior y se explica en la nota."]

[limites]
paralelo = 1          # en serie: dos tareas a la vez chocarían en el mismo lockfile
---
# Receta: actualizar dependencias una por una

Lista las dependencias directas desactualizadas con la herramienta del proyecto (`uv lock --upgrade --dry-run` o
`uv tree --outdated`, `npm outdated`, `cargo outdated` si está, `go list -u -m all`…). Si no se puede consultar,
compara las versiones del manifiesto con las del lockfile y no inventes versiones.

- Una tarea por dependencia directa, primero los parches y menores, después las mayores; cada una depende de la
  anterior, para que corran en serie sobre el mismo lockfile.
- Una mayor va sola y con lo que diga su changelog o guía de migración (busca la oficial); si el cambio que exige es
  grande o toca la API pública del proyecto, es una DECISIÓN.
- No agregues dependencias nuevas ni cambies de herramienta de paquetes.
- Si todas están al día, no crees tareas.
