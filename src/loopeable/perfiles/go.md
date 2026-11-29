## Contexto
Proyecto Go con módulos. La verificación base es `go build ./...`, `go vet ./...` y `go test ./...` (con `-race`
si el repo lo usa), y el código pasa `gofmt`. Errores como valores, envueltos con `%w` cuando agregan contexto;
sin dependencias nuevas salvo que la tarea lo pida (y entonces `go.mod` y `go.sum` al día con `go mod tidy`).

## Revisión
- Compila, `go vet` limpio y formato de `gofmt`.
- Ningún error ignorado (`_ = f()` o sin revisar) sin explicar; nada de `panic` en código de librería.
- Goroutines con salida clara (context o canal de cierre), sin fugas ni carreras; `defer` para cerrar recursos.
- Pruebas de tabla con `testing` para el caso normal y los bordes de la lógica nueva.
- Sin módulos nuevos no justificados; los identificadores exportados tienen comentario de documentación.
