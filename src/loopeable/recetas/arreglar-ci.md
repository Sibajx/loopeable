descripcion: arreglar el CI hasta que pase, una tarea por falla
nota: pon en [hecho] pruebas los mismos comandos que corre tu CI; loopeable reintenta hasta `intentos` vueltas por tarea.
---
# objetivo = "Que el CI pase en verde sin saltarse pruebas"
[hecho]
pruebas = []          # los comandos del CI, p. ej. ["uv run pytest -q", "uv run ruff check ."]
criterios = ["No se desactivan, saltan ni borran pruebas para que pase: se arregla el código o la prueba equivocada, con el motivo en el commit."]

[limites]
intentos = 5          # más vueltas por falla que lo normal
---
# Receta: arreglar el CI hasta que pase

Corre los comandos de pruebas del proyecto (los de `[hecho] pruebas`; si no hay, los que corre el CI en
`.github/workflows/` u otro archivo de CI) y anota cada falla distinta.

- Una tarea por causa de falla (no por prueba: diez pruebas rotas por el mismo import son una tarea), de la más
  básica a la más superficial; las que dependan de otra, con su dependencia.
- Cada tarea termina cuando su falla ya no aparece y no rompe otra prueba.
- Una última tarea, que depende de todas: la suite completa pasa de punta a punta.
- No se edita la configuración del CI (es de solo lectura) ni se marcan pruebas como `skip`/`xfail` para pasar.
  Si una prueba está mal de verdad o necesita red, credenciales o un servicio que no hay aquí, es una DECISIÓN.
- Si todo ya pasa, no crees tareas.
