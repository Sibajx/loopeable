# 🔁 loopeable

**English** · [Español](README.md)

**Leave Claude Code working.** A loop that orchestrates loops: give it a goal and information, and loopeable turns it
into tasks, runs one loop per task (several in parallel, each with its own agents and subagents), verifies, reviews,
integrates, and keeps going until it's done or hits a limit. It pings your phone when it needs you.

```
ORCHESTRATOR (code, not the model: limits, brakes, git, state)
  ├─ planner ── subagents: explorer ×N, researcher → tasks with criteria, priority, dependencies → 📝 await your OK
  ├─ loop T01 (own worktree) ┐
  ├─ loop T02 (own worktree) ┼ in parallel
  └─ loop T03 …              ┘
       implementer (+ explorer, researcher, tester) → verify (your tests, no AI) → security gate (security-suite,
       optional) → reviewer (+ correctness · security · consistency in parallel, only for big diffs) → fix … →
       commit → merge what is already integrated (tests run again if it brought anything new) → integrator
       ↳ finds something missing → subtask → another loop
  watcher: proposes a new approach when a loop repeats the same error; records a lesson at the end
```

- **Control lives in code.** Budget, time, attempts, depth, forbidden paths and dangerous commands are enforced by
  loopeable through an Agent SDK `PreToolUse` hook — an agent cannot talk its way past them.
- **"Done" is decided by your tests,** not by the model saying so. The (expensive) reviewer only runs after tests
  pass, in a fresh session that didn't write the code.
- **Clean history.** Each loop works in its own `git worktree`; passing tasks become one commit each on
  `loopeable/<date>`; failures are discarded. `main` is never touched. After each task is merged, a local
  lightweight tag `loopeable/<branch>/<Txx>` marks a checkpoint: go back with `git reset --hard loopeable/<branch>/T03`
  on the integration branch. Tags are never pushed unless `[entrega] subir_tags = true` (with `pr = true`).
- **Learns.** `LOOPEABLE-APRENDIZAJES.md` keeps one lesson per hard task, read by the next run. It is committed on
  the integration branch and also accumulated in `.loopeable/aprendizajes.md`, so it reaches later runs even if you
  never merge (without duplicates).
- **Resumable.** SQLite state in `.loopeable/estado.db`. Ctrl-C (or SIGTERM: `systemctl stop`, `docker stop`) stops without asking
  for lessons or spending more; tasks in progress go back to the queue on resume. Only one `correr` or `planear` per project at a time
  (lock in `.loopeable/corrida.lock`); a second one exits without touching anything. Hitting the plan's usage
  limit, a 429, a 529/5xx, running out of API credits or an invalid or expired credential (401/403) stops the whole
  run (tasks go back to pending without spending attempts) and logs the real reason with its HTTP status.
- **Budget-aware.** No session starts with a cap below the largest of `[limites] usd_minimo_sesion` (0.5),
  `fraccion_util_sesion` (0.5) × `usd_por_sesion`, or what a session of that role already cost on that task (all of `usd_por_sesion` if it hit its cap), and never below 0.01 USD even with both minimums at 0; each
  session reserves its cap while it runs, so parallel loops can't overshoot what's left, and when a task doesn't
  fit even then it goes back to pending, no new tasks start (running ones finish with their own minimum) and the run
  ends with the reason. Only `margen_saldo` (0.75) of what's left is split across the running loops, since the SDK's per-session cap isn't
  hard (background subagents keep spending). Diffs up to `diff_chico_lineas` (40) lines and `diff_chico_archivos` (3)
  files get a cheap review (implementer's model, no subagents); root Markdown and `docs/**` don't count
  (`diff_chico_ignorar`); a binary file outside those always gets the full review. Every rejected attempt is logged with its reason
  (`loopeable ver T03`, web board).
- **Per-task metrics.** Cost (total and per role), rounds (implementer sessions; unlike attempts, they don't reset
  on brakes or `reintentar`), rejections by reason with each reason's text, models each role actually used, and
  duration (time IN PROGRESS, minus the time loopeable sat stopped after Ctrl-C or SIGTERM, and time in AI
  sessions). Stored in `estado.db`; shown in `loopeable ver T03`,
  `loopeable estado --json` (`metricas` field of each task) and the web board.

## Install & use

```bash
uv tool install git+https://github.com/Sibajx/loopeable
```
As a Claude Code plugin: `/plugin marketplace add Sibajx/loopeable` then `/plugin install loopeable@loopeable`, and
run **`/loopeable`** inside your project: it interviews you (folder, goal, work source, definition of done, limits,
paths not to touch, gates, notifications), writes `loopeable.toml`, shows the plan and launches it.

CLI: `iniciar` (template; `[modelos]` and `[rutas]` commented out at their defaults) · `planear` · `aprobar todas` · `correr` · `estado` · `ver T03` · `responder T03 "..."` ·
`reintentar` · `parar` · `pruebas` · `receta`. Ready-made recipes: `loopeable receta` lists them
(`arreglar-ci` until the suite passes, `cobertura`, `dependencias` one at a time, `documentar-modulos`,
`traducir-readme`, `security-suite` to work through its findings: paste the `DIAGNOSTICO.md` rows and each repro's contents, not
their path, since agents can't read outside the project, and set `seguridad` to your suite clone or the gate stays off) and `loopeable receta <name>` drops
`.loopeable/bandeja/receta-<name>.md` (never overwriting one) and prints a suggested `loopeable.toml` snippet to merge
by hand. `loopeable correr --cada 2h` (`30m`, `1h30m`, `1d`; 5 min to 7 days; `--vueltas N` caps the rounds) repeats
plan+run, each round a fresh run starting that long after the previous one started (if `loopeable.toml` changed
since the first round it is not reloaded: it notifies and stops, so you review the change and relaunch `--cada`); `horas` is per round, `usd` is
project-wide (summed in `estado.db`), so repeating never spends more and a round that runs out of budget (or of balance for a task's
minimum) ends the loop; `loopeable parar` also stops it while waiting. Night mode on a server: `despliegue/loopeable-noche@.timer`
starts `loopeable@<project>` every night at 23:00 and `horas` ends it (see `despliegue/SERVER.md`).
Several projects in one invocation: `loopeable -C a -C b correr` or `loopeable correr --grupo grupo.toml`
(`proyectos = [...]`, paths relative to the toml, optional `usd_total`; see `ejemplos/grupo.toml`). They run one after
another, each with its own `loopeable.toml`, lock, `estado.db` and `[limites]`; `--usd-total N` (or `usd_total`) caps
the whole invocation: each project starts with its `usd` or what is left of the global cap, whichever is lower, and
once it runs out the rest are skipped. A project that fails to start is reported in the final JSON and the next one
runs. Not yet combined with `--cada`; several `-C` only work with `correr`.
Cost estimate: `planear` and the "plan ready to approve" notice show ~USD per task and in total (one implementer pass
plus review), averaging past sessions in `estado.db` (failed ones excluded) or, for a role with no history, 0.15
(implementer) + 0.50 (full review), saying which one used the default; review is weighted by how many were small
(~0.12). With `[puertas] seguridad` on it also adds that session (0.50 with no history; it uses the reviewer model).
Integrator and watcher are not counted. It warns when all the work still to do (new tasks plus approved or running
ones, which spend the same budget) exceeds what is left of `usd`; it is only a warning (retries are not counted) and
the budget cap is still enforced in code.
New information? Drop another `.md` in `.loopeable/bandeja/`: a running `correr` plans it between sessions
without restarting (same task and budget caps); otherwise the next run picks it up. Mid-run only the inbox, issues
and Notion are re-planned: repo sources change as tasks merge (a `[x]` in `PENDIENTES.md`), so they wait for the next run.
A repo source such as `PENDIENTES.md` is re-planned from its diff only (last planned copy in `.loopeable/fuentes/`).
Add `"github"` to `fuentes` to plan from open issues labeled `loopeable` (`gh api`, up to 30, bodies cut at
8000 chars): same fingerprint and diff as any source, each task references `Issue de GitHub: #N <url>`. Issue text is
untrusted: passed as data, the planner gets no WebFetch, and its test command goes through the same brakes. Only
issues opened by someone with write access to the repo are read: `author_association` (OWNER, MEMBER, COLLABORATOR)
is only a first filter, since a member may be anyone in the org and a collaborator may be read-only, so loopeable asks
`repos/<owner>/<repo>/collaborators/<login>/permission` (once per login per run; your `gh` needs write access to the
repo to query it) and requires `write`, `maintain` or `admin`. The label alone is not enough either, since the issue
can be edited after it is labeled and the change is re-planned from its diff: when an already planned issue changes,
its new tasks stay PROPUESTA even with `aprobar_plan = false` (the rest of the run goes on; those wait for your OK at
the end). Others are skipped with a warning (`github-ajenos` event); copy one into your own issue to use it.
Add `"notion"` to `fuentes` and fill `[notion]` (`token_env` = NAME of the variable holding a read-only internal
integration token, `base` = database id or URL, shared with the integration) to plan from that database's pages (up to
30, not archived; title, properties and top-level blocks, cut at 8000 chars; REST API via urllib, cut off after 60 s in total). Same fingerprint,
diff and brakes as issues; each task references `Página de Notion: <url>`. The token is removed from the environment at
start (in Docker, `NOTION_TOKEN` goes in the secrets file and the firewall opens `api.notion.com`). Set
`[notion] autores` to the Notion user ids allowed to request work: only pages created and last edited by one of them
(`created_by`, `last_edited_by`) are read, the rest are skipped (`notion-ajenas` event). With `autores` empty loopeable
warns at start that anyone with edit access to the database can create tasks. As with issues, when an already planned
page changes its new tasks stay PROPUESTA even with `aprobar_plan = false`: `last_edited_by` only tells who touched it
last, not who wrote what changed. Skipped pages do not take up the 30 slots: loopeable keeps querying the
database (up to 5 queries of 100 pages) until it has 30 from `autores`; if pages are still left unread, it warns
(`notion-incompleta` event).
From your phone (`[control]`, off by default): approve the plan and answer decisions with a comment on the
integration-branch PR (`pr = true` + `pr_autores` = allowed GitHub logins, read with `gh pr view --json comments`) or
a message to the `[avisos]` Telegram bot (`telegram = true`, `getUpdates`, only from `telegram_chat`, and by default
only your private chat with the bot, `from.id == chat.id`; to use a group, list the allowed Telegram user ids in
`telegram_usuarios` and nobody else in it counts; with a group, negative id, and an empty list, `correr` warns at
startup that no command will count). Use **one bot
per project** with `telegram = true`: `getUpdates` acknowledges each message for every reader of that bot, so two
projects sharing one would eat each other's commands, and `aprobar T01` meant for one could approve the other's T01
(simultaneous readers get HTTP 409, which loopeable reports). Notifications alone can share a bot. Commands, alone
in the message: `ok`, `aprobar T03,T04`, `responder T03: text`, `parar`, `estado`; anything else is ignored and nothing
is executed. `ok` only approves tasks from your own sources (inbox, repo files): tasks planned from a GitHub issue or
a Notion page were written by someone else and are approved only by id (`aprobar T03`); the reply names them. The
plan notice, `estado` and the terminal show each task's origin (`ideas.md`, `GitHub #7`, `Notion 1a2b3c4d`) and the
test command it will run with bash, in full (the planner drops one longer than 500 characters; if Telegram cuts a
long notice, its end says so). The code marks a task as third-party when it creates it, not by the origin's name: a
file of yours called `Notion ideas.md` is still yours. A task the planner creates already as ❓ DECISIÓN does not skip
the plan gate: answering it (`responder T03: …`, here or in the terminal) leaves it PROPUESTA with your answer, and the
reply shows its origin and test command; approve it like the rest. In the terminal `loopeable aprobar todas` still approves everything but lists the
third-party ones, and with `"github"` or `"notion"` in `fuentes` and `aprobar_plan = false` loopeable warns at start.
`ok` only approves tasks created before it was written (with a 2-minute margin for clock skew), each comment applies once, and with `[control]`
on `correr` waits up to `espera_horas` for your answer instead of stopping. The PR exists after the first delivery,
so approve the first plan via Telegram or `loopeable aprobar`. If the branch has no PR yet, loopeable says so once
and does not wait on that channel (with only `pr = true`, `correr` ends right away instead of waiting `espera_horas`).
Commit your project before creating `.loopeable/bandeja/` (if `.loopeable/` ends up in git, loopeable refuses to
start, since switching branches would overwrite or delete `.loopeable/estado.db`; on the current branch run
`git rm -r --cached .loopeable && git commit`; if only the integration branch has it, don't check it out, which would
overwrite estado.db: the message gives a command that fixes it from a temporary worktree).
Uncommitted changes don't stop a run, but loopeable lists the files agents won't see (each task starts from the
last commit of the integration branch); they stay in your tree, and if a task touches one, git won't merge over it
and the run stops (approved work is merged on resume, after you commit or `git stash`). If `loopeable.toml` is the
only uncommitted file, it is committed on the integration branch (never on `main`). Staged changes or a half-done
merge do stop it, since loopeable's own merges and commits in the root would pick them up.
The project must be the root of its repo: with `-C repo/sub` (monorepo) `planear` and `correr` refuse to start,
since each task runs in a worktree of the whole repo; `loopeable pruebas` warns about it.

Needs git, Python ≥ 3.11 and Claude credentials (`ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN` from
`claude setup-token`). Run agents inside Docker (`docker/`, sandboxed, optional egress firewall that re-resolves its
domains every 45 min, `LOOPEABLE_FIREWALL_REFRESCO`, 0 disables) when anything valuable is nearby — agents have Bash. The image ships `gh` for `[entrega] pr`: put `GH_TOKEN` in the secrets
file (`LOOPEABLE_AVISOS_ENV`; a GitHub SSH origin is pushed over HTTPS); `entrada.sh` hands it to loopeable through a file descriptor, never to
the agents (likewise every name defined in that file except CLI and system settings — `ANTHROPIC_*`,
`CLAUDE_*`, `DISABLE_*`, `TZ`, `LANG`, `LC_*` and proxies stay, with a note at startup — and the ones the toml sets in `ntfy_env`, `telegram_token_env`
and `[notion] token_env`; a value with a line break stops the start). For 24/7 on a server with systemd and phone notifications, see
[`despliegue/SERVER.md`](despliegue/SERVER.md); it also walks through viewing the live dashboard from your phone
behind Cloudflare Tunnel + Access (email policy; the dashboard still listens only on 127.0.0.1).

**Windows:** WSL2 only (on native Windows the command exits with a notice: it needs bash, POSIX signals and git
worktrees). In an admin PowerShell run `wsl --install`, reboot and open Ubuntu; inside, install git, uv and Claude Code
(run `claude` and log in), then loopeable as above. Keep the project on the WSL disk (`~/projects/...`), not under
`/mnt/c/...` (slow git, permission and line-ending trouble). Open the board (`http://127.0.0.1:8787`) from the Windows
browser. Not tested on Windows; WSL2 is a regular Linux.

## Security: what the brakes cover and what they don't

The tool brakes are a `PreToolUse` hook (`frenos.py`) running in loopeable's process, not in the model: an agent
can't turn it off or talk it down. It applies to every role and to their subagents (`Task` tool): confirmed in a
real run on 29 Nov, when an implementer's tester subagent had `git status` and `cat .env` denied. If the hook
itself fails, the action is denied. Events in `estado.db` (deny reasons, commands, outputs) are stored with
known token shapes masked (`sk-ant-…`, `ghp_…`, `github_pat_…`, `xoxb-…`, `bot<id>:…`, `Bearer …` → `[REDACTADO]`).

**What it covers:** honest mistakes by an agent working in good faith — a habitual `git push`, `cat .env` to "check
the config", editing `loopeable.toml`, `CLAUDE.md`, `.claude/` or `.github/workflows/`, reading outside the project,
`npm publish`, `wrangler deploy`. That's what agents actually do, and they get denied with the reason.
`loopeable.toml`, `CLAUDE.md`, `.claude/`, `.mcp.json`, `.gitattributes` and `.git/` are always read-only, in
subfolders too
(`sub/.claude/`), and `.claude` itself can't be replaced (`ln -s cfg .claude`, `mv`); `.github/workflows/` (and `sub/.github/workflows/`) only by default (your own `[rutas]
solo_lectura` replaces it), and the rest of `.github/` (`dependabot.yml`, `CODEOWNERS`…) can be edited.
**Control files:** even if an agent writes them anyway (with a crafted command, or because you loosened the list), a
task whose change touches `loopeable.toml`, `.claude`, `.mcp.json`, `CLAUDE.md`, `AGENTS.md`, `.gitattributes`,
`.gitmodules`, `.husky`, `.loopeable` or a `.git*` folder (`.github`, `.githooks`…), at any level (a symlink with that
name too), is not integrated:
it becomes ❓ DECISIÓN with the list, and the work stays on its branch. `loopeable responder T03 "ok"` integrates that
exact content; any other answer redoes it from scratch with your note. Delivery (`[entrega] pr`) won't push a control
file changed by a loopeable commit without your OK either (the `loopeable.toml` you left uncommitted, which loopeable
commits at start, is yours: it counts as approved).
**The repo's `.claude/` config:** each session loads the project's `CLAUDE.md`, skills, agents and permissions,
but not its hooks: loopeable passes `--settings '{"disableAllHooks": true}'`, which turns off the hooks in
`.claude/settings.json` (and plugin hooks, including the security-gate plugin's) whatever the repo says. The brakes'
hook belongs to the Agent SDK and keeps running. Nor does it load the repo's MCP servers (`.mcp.json`, settings
`mcpServers`, `enableAllProjectMcpServers`): sessions run with `--strict-mcp-config`. Other settings keys run
commands or change the environment when the CLI starts, and `disableAllHooks` does not turn them off (`apiKeyHelper`,
`awsAuthRefresh`, `awsCredentialExport`, `gcpAuthRefresh`, `otelHeadersHelper`, `proxyAuthHelper`, `processWrapper`,
`policyHelpers`, `fileSuggestion`, `statusLine`, `subagentStatusLine` and `env`): if the repo's `.claude/settings.json`
(in the session folder or above it, up to the repo root) has any of them, or cannot be read as JSON, loopeable starts
no session and stops the run naming it; remove it from the repo and resume. On top of that `.claude/` is read-only
and a change to it is not integrated without your OK.
**loopeable's own git:** runs without the repo's hooks or fsmonitor, without the `ext::` transport, without signing
commits and without your global or system config
(`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`); from those it only inherits `safe.directory`,
`core.excludesFile` and Git LFS with its standard values, and its commit identity goes on the command line. The
`[entrega] pr` push does use your config (credentials, SSH). Before every add, commit, merge or checkout it checks the
repo's local config (`.git/config` and `config.worktree`): if it has a key that would run a command
(`filter.*.clean|smudge|process`, `diff.*.textconv|command`, `merge.*.driver`, `core.sshCommand|editor|pager|askPass`,
`credential.helper` with `!`, `gpg.ssh.defaultKeyCommand`, `core.fsmonitor` with a path, `protocol.ext.allow`, a remote URL or `insteadOf` with
`ext::`, `include.path`, `includeIf`, `alias.*`…), it won't start, or it stops the run (tasks in progress go back to pending and their uncommitted work is saved
when you resume), with the
list and how to remove them. Your own alias or editor in the local config stops it too: move it to your global config.
From Bash, a path outside the project (absolute, with `~`, `$HOME`, `$XDG_CONFIG_HOME` or `..`, also glued to an
option like `-C/home/x`, inside `$(…)` or `bash -c "…"`) is denied even if the file doesn't exist; only system paths
pass: `/usr`, `/bin`, `/sbin`, `/lib*`, `/opt`, `/etc` (minus `shadow`, `sudoers`, ssh host keys and `ssl/private`),
`/proc/self` and `/proc/self/task/<tid>` (minus `environ`, `mem`, `root`, `cwd` and `map_files`) and the parts of
`/proc` that aren't a process (`/proc/cpuinfo`, `/proc/sys/…`), `/sys`, `/dev`, `/tmp`, `/var/tmp`, the `TMPDIR`,
`/nix/store` and `/snap`. The interpreters and tools in your `$HOME` (`~/.local/bin`, `~/.local/share/uv`,
`~/.cargo/bin`, `~/.rustup`, `~/.nvm`, `~/.bun/bin`, `~/.pyenv`, `~/go/bin`) only pass as the command being run
(`~/.local/bin/uv run pytest`), not as an argument or target (`cp x ~/.local/bin/pytest`): they're yours and
writable. A wildcard (`/h*/u/.x`) is judged by what the shell would put in its place. A path that doesn't exist and
hangs straight off `/` (`grep "/api/v1"`) is taken as text. A `cd` (or `pushd`) has to stay inside the project: no
target, `cd -`, variables or a path outside (`cd /tmp` too) are denied, and each `cd` is judged from the root
(`cd src; cd ..` is denied: use `cd src && …` or paths relative to the root).

**What it doesn't:** an agent trying to hide (say, after a prompt injection in something it read). The Bash hook
is a blocklist against mistakes and cheap obfuscation, not a sandbox. It denies one-line tricks: a command built from
variables or `$'…'` in command position (`x=gi; ${x}t push`, also `${PYTHON:-python3}`; `"$VIRTUAL_ENV/bin/pytest"`,
or the same with `$HOME` or `$PWD`, passes if the command doesn't assign that variable), `eval`, `source` of anything
that isn't a project file (resolved from the previous `cd`), a program piped into an interpreter (`| sh`, `| python3 -`), `base64 -d` (or `xxd -r`) that gets executed,
dumping the environment from `awk` (`ENVIRON`), `ruby` (`ENV`), `perl` (`%ENV`), `python` (`dict(os.environ)`,
`os.environ.items()`, `os.environb`, `getattr(os, …)`, a built-up key), `node` (`process.env`, `process["env"]`)
or `php` (`getenv()`, `$_ENV`) or behind `exec`/`time`/`command`/`{ }`/`bash -c`, `/proc/*/environ` even with a
disguised path (`/proc/self/../self`, `/pro?/`, `/{proc,x}/`), and DNS lookups (`dig`, `nslookup`, `host`,
`drill`) that could serve as a tunnel. Against a determined prompt-injected agent the boundary is Docker. The hook
matches each call's text with regular expressions, not what happens afterwards, so it still lets through:
- a script that builds the command in another language (`python -c "…['gi'+'t','push']…"`), or one the agent first
  wrote into a project file and then runs (`sh task.sh`, the tests themselves);
- the processes those scripts start, their file reads and their network (`curl` to any URL, except `| sh`, or a
  DNS lookup made from Python);
- a prefix or wrapper it doesn't know (`my-wrapper git push`) and fancier shell forms (functions, `IFS`,
  `printf -v`, arrays);
- whatever the OS user can do: on the host, the agent runs as you and sees what you see.

**When to use Docker:** whenever something valuable is nearby (`~/.ssh` keys, other repos, `.env` files with
production credentials) or you'll run unattended overnight. Docker is the real box: the container only sees the
mounted project, runs unprivileged and, with `LOOPEABLE_FIREWALL=1` (set by `compose.yml`), only reaches a list of
domains (`docker/firewall.sh`). It still has three gaps:
- the mounted project can be modified (review the branch before merging);
- the Claude credential is in the container's environment because the CLI needs it (use one from
  `claude setup-token`, which you can revoke);
- the firewall limits where traffic goes, not what is sent, and does not prevent exfiltration: DNS to Docker's
  resolver stays open (a DNS tunnel leaks data slowly), `api.anthropic.com` is multi-tenant (someone else's API key
  receives whatever is sent) and the CLI credential is still in the process environment. It allows Anthropic
  (`claude.ai`, `platform.claude.com`), GitHub with `codeload.github.com`, `raw.githubusercontent.com` and `objects.githubusercontent.com` (`api.github.com` and the published ranges only with `"github"` in `fuentes` or
  `[entrega] pr`; `github.com` always, so a `git push` to someone else's repo with their token gets through), PyPI (`pypi.org`, `files.pythonhosted.org`), npm (`registry.npmjs.org`), whatever is in `LOOPEABLE_DOMINIOS_EXTRA` and the configured notification domains. The
  CLI's telemetry is off in the image (`DISABLE_TELEMETRY`, `DISABLE_ERROR_REPORTING`,
  `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`) and `sentry.io` and `statsig.anthropic.com` stay closed. Docker limits
  the damage; it doesn't prevent a leak (details in `despliegue/SERVER.md`).

The hook stays active inside Docker; the two layers add up.

Tests: `uv run --extra dev pytest` exercises the whole orchestrator with a fake AI — no cost.
Benchmark: `bench/tareas/` holds tasks with a known outcome and hidden acceptance tests; `python -m loopeable.bench`
counts **false DONEs** (tasks marked HECHA that fail acceptance; exit code 1 if any; 2 if none but some task errored before finishing) and compares configs with
`--variantes`. Without `--real` it only runs with the fake AI (`LOOPEABLE_IA_FALSA=tests/ia_falsa.py`); `--real`
calls Claude and costs money.

Bundled profiles: `generico`, `python`, `node` (Node.js and TypeScript), `rust`, `go`, `security-suite`,
`firmware-esp32`; your own is a `.md` with `## Contexto` and `## Revisión` sections.

Internal engine (experimental): `skills/loopeable/stop_hook.py` is a Stop hook for short loops inside one Claude Code
session, no orchestrator: it runs a check command whenever the session wants to stop and blocks it (with the tail of
the error) while the check fails, up to `--vueltas` rounds and `--tiempo` seconds. The command runs without
credential-like environment variables, and known token shapes are masked in what goes back to the session. Enable it in the project's
`.claude/settings.json` only while the task lasts (snippet in the Spanish README, «Motor interno»); loopeable's brakes
(forbidden paths, USD cap) don't apply there. It is for your own Claude Code sessions: inside a loopeable run the
project's hooks don't run.

> ⚠️ loopeable automates; it doesn't guarantee. Review the branch before merging. MIT licensed.
