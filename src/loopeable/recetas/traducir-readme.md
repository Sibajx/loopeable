descripcion: traducir el README (al inglés por defecto) y dejar las dos versiones enlazadas
nota: si quieres otro idioma, cámbialo en el archivo de la bandeja.
---
# objetivo = "README traducido y al día con el original"
[hecho]
criterios = ["La traducción dice lo mismo que el original: mismos comandos, tablas, enlaces y advertencias, sin agregar ni quitar."]
---
# Receta: traducir el README

Idioma de destino: inglés (archivo `README.en.md`; para otro idioma, `README.<código>.md`).

- Si la traducción no existe, una tarea la crea completa a partir de `README.md`; si existe, una tarea por sección
  que quedó atrás del original (compáralas sección por sección).
- Los bloques de código, comandos, nombres de opciones y rutas quedan tal cual; se traducen los textos y comentarios.
- Una tarea final agrega al principio de cada versión el enlace a la otra si falta.
- No cambies el README original salvo ese enlace.
