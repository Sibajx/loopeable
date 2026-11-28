# Lo que loopeable aprendió de este repo

- Si una verificación corre sobre un worktree de HEAD, la detección de archivos debe usar el mismo criterio que ese worktree (archivos versionados, por ejemplo `git ls-files`), no `Path.exists` sobre la carpeta del usuario. Los archivos ignorados o sin commitear pueden existir localmente y no existir en el worktree, así que el comando anunciado y el ejecutado divergen.  _(T01, 2026-11-28)_
