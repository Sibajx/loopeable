## Contexto
Proyecto Rust con Cargo. La verificación base es `cargo build`, `cargo test` y `cargo clippy` (todas las features
y el workspace completo si el repo lo usa), con `cargo fmt`. Sigue el manejo de errores del repo (`Result` con
`thiserror`/`anyhow` o tipos propios) y no agregues crates salvo que la tarea lo pida (y entonces en Cargo.toml y
Cargo.lock).

## Revisión
- Compila sin warnings nuevos de rustc ni de clippy; el formato pasa `cargo fmt --check`.
- Sin `unwrap()`/`expect()`/`panic!` nuevos fuera de pruebas salvo invariantes explicadas.
- Todo `unsafe` nuevo tiene un comentario `// SAFETY:` que justifica por qué es correcto.
- Pruebas (`#[test]` o en `tests/`) para el caso normal y los bordes de la lógica nueva.
- Sin crates nuevos no justificados; la documentación (`///`) de la API pública está al día.
