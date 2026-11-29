descripcion: documentar cada módulo (qué hace, cómo se usa) sin cambiar su comportamiento
---
# objetivo = "Cada módulo documentado, sin cambiar el comportamiento"
[hecho]
criterios = ["Solo cambian comentarios, docstrings y documentación: ninguna línea de lógica.", "La documentación sigue el idioma y el estilo que el proyecto ya usa."]
---
# Receta: documentar módulos

Recorre los módulos del código fuente (sin dependencias de terceros, código generado ni builds).

- Una tarea por módulo o carpeta pequeña que no tenga documentación útil, hasta 10: el docstring o comentario de
  cabecera del módulo (para qué está y cómo encaja), y el de las funciones o clases públicas que no se entienden por
  su nombre. Nada de comentarios que repiten el código.
- Si el proyecto tiene una carpeta de documentación o un README con la lista de módulos, una tarea final la pone al
  día con lo nuevo.
- Lo que no se puede describir sin adivinar la intención va como pregunta en la nota, no inventado.
