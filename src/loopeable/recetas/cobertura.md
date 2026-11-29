descripcion: subir la cobertura de pruebas módulo por módulo, empezando por lo menos cubierto
---
# objetivo = "Subir la cobertura de pruebas sin cambiar el comportamiento"
[hecho]
criterios = ["Solo se agregan pruebas: si una prueba destapa un error del código, se deja como DECISIÓN en vez de cambiar el comportamiento.", "Las pruebas nuevas no usan red ni dependen del orden o de la hora."]
---
# Receta: subir la cobertura

Mide la cobertura con la herramienta que el proyecto ya tenga (pytest-cov, `cargo llvm-cov`, `go test -cover`,
c8/istanbul…). Si no hay ninguna instalada, no agregues dependencias: elige los módulos por lectura del código y de
las pruebas existentes.

- Una tarea por módulo o archivo con poca cobertura y lógica que valga la pena (ramas, errores, casos borde), del
  menos cubierto al más; hasta 8 tareas. Deja fuera código generado, de terceros y puntos de entrada triviales.
- Cada tarea agrega pruebas en el estilo de las que ya hay (mismo framework, misma carpeta, mismos fixtures) y dice en
  su nota la cobertura del módulo antes y después, si se pudo medir.
- No cambies código de producción para hacerlo "probable"; si hace falta, es una DECISIÓN.
