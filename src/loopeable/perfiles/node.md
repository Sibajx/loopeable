## Contexto
Proyecto Node.js o TypeScript. Usa el gestor que marque el lockfile (npm, pnpm, yarn o bun) y no mezcles lockfiles.
Si hay `tsconfig.json`, el código nuevo es TypeScript con tipos estrictos como el resto; la verificación base es
`tsc --noEmit` (o el script `typecheck`), el linter del repo y sus pruebas (`npm test` o el runner que ya use:
vitest, jest, node:test). Sin dependencias nuevas salvo que la tarea lo pida (y entonces en package.json y el lock).

## Revisión
- Compila sin errores de tipos; nada de `any`, `@ts-ignore` o `as unknown as` nuevos sin explicar.
- Pruebas con el runner del repo para el caso normal y los bordes; las promesas se esperan (sin `await` olvidados).
- Errores manejados: sin `catch {}` vacíos ni rechazos de promesas sin capturar.
- Sin dependencias nuevas no justificadas; si las hay, el lockfile está actualizado y es uno solo.
- Nada de secretos en el código ni en el bundle del cliente; los tipos exportados y el README reflejan la API.
