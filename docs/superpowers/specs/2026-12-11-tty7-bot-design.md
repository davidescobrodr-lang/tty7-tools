# tty7-bot — diseño

Fecha: 2026-12-11. Repo: `tty7-tools` (Python 3.12, solo biblioteca estándar).

## Intención

David quiere **bots especializados** al estilo de Orca (https://github.com/stablyai/orca),
pero locales y sin canales de chat. Un bot es un agente con nombre y propósito que:

- se despierta **con un horario**,
- **revisa issues de GitHub** según una búsqueda,
- trabaja en un worktree con `claude-david` y, según su autonomía, **abre PRs**,
- es **alcanzable desde otros agentes** por la CLI.

Es una **versión local** para aprender qué debe hacer un bot. Lo aprendido será la base de una
propuesta futura para el repo de tty7 (en Rust, dentro del servidor). Por eso el formato del
archivo del bot y el modelo de autonomía importan más que el código.

## Objetivos

- Un comando `tty7-bot` en `tty7-tools/bin/`, instalado por `install.sh` como los demás.
- Definiciones globales en `~/.config/tty7-bots/<nombre>.md`.
- Horario con un timer de systemd del usuario que ejecuta `tty7-bot tick`.
- Issues de GitHub con `gh` (ya autenticado). Comentarios y PRs con `gh`.
- Workers visibles en panes de tty7, en un workspace propio llamado `bots`.
- Permisos del worker declarados en el `.md`. Lo no declarado se aprueba a mano en el pane.
- Aviso de escritorio (`notify-send`) cuando un worker espera una respuesta o termina.

## No objetivos

- Slack, Telegram, webhooks, Linear, Google. Fuera.
- Memoria del bot (`MEMORY.md` de Orca). No se pidió.
- Respuesta automática a permisos (enviar teclas al pane). Descartado por riesgo.
- Cambios en tty7 (Rust). Este prototipo solo usa la CLI `tty7`.
- Vista propia en la GUI. La GUI ya muestra los panes y el estado de los agentes.

## Anti-objetivos (fallas aunque "funcione")

- Que un worker use la cuenta de trabajo (`claude` / `~/.claude`). Siempre `claude-david`.
- `--dangerously-skip-permissions`, nunca.
- Que el bot tome dos veces el mismo issue, o lance workers sin límite.
- Que el bot publique algo (comentario, push, PR) por encima de su `autonomy`.
- Que un worker trabado bloquee el `tick` o a otros bots.
- Que el timer pise el trabajo del usuario: los panes van al workspace `bots`, nunca al suyo.

## Enfoques considerados

1. **Prototipo en `tty7-tools` (Python, sobre la CLI de tty7).** ← elegido. Rápido de iterar,
   reutiliza `tty7 worktree new`, `tty7 wait`, `tty7 agents`, `tty7-run`, `tty7-done`, `tty7-ask`.
   Costo: para el repo hay que reescribirlo en Rust.
2. **Directo en tty7 (Rust, servidor).** Más cerca de la propuesta, pero cada iteración exige
   compilar tty7 y fija el formato antes de usarlo. Descartado por ahora.
3. (Para el repo, más adelante: issue con el diseño y después PRs por fases.)

## Lo que se construye

### Definición del bot — `~/.config/tty7-bots/<nombre>.md`

Front matter TOML entre líneas `+++` (se lee con `tomllib`, stdlib). El cuerpo Markdown es el
propósito y las instrucciones del bot: se agrega al prompt de cada worker.

```markdown
+++
repo = "~/prj/tty7"                 # repo local (clon) donde se crean los worktrees
github = "l0ng-ai/tty7"             # opcional; por defecto, el remoto `origin` del repo
schedule = "0 9 * * 1-5"            # cron de 5 campos, hora local; opcional
issues = "is:open label:bot:bugfix" # búsqueda de `gh issue list --search`; opcional
autonomy = "comment"                # comment | branch | push | pr  (por defecto: comment)
max_workers = 1                     # por bot (por defecto 1)
base = "main"                       # rama de partida; por defecto la rama por defecto del remoto
permission_mode = "acceptEdits"     # pasa a --permission-mode; opcional
allowed_tools = ["Edit", "Bash(cargo test:*)"]   # pasa a --allowedTools; opcional
+++

Eres el bot de bugs de tty7. Reproduce el bug con un test antes de arreglarlo…
```

Reglas:
- El nombre del bot es el nombre del archivo (`[a-z0-9-]+`).
- Un campo desconocido o un valor inválido → el bot se marca **inválido**: `tty7-bot ls` lo
  muestra con el error y `tick` no lo ejecuta. Nunca se adivina.
- `repo` admite `~`. Debe ser un repo git existente.
- Sin `schedule`, el bot solo corre con `tty7-bot run`.
- Sin `issues`, un disparo por horario o por `run` sin tarea no hace nada (y lo registra).

### Autonomía

| Nivel | El worker puede… | Lo que publica el bot |
|---|---|---|
| `comment` | leer y analizar; no commitea | un comentario en el issue con el resumen del worker |
| `branch` | commitear en su rama local | comentario con el nombre de la rama |
| `push` | igual que `branch` | push de la rama a `origin` + comentario |
| `pr` | igual que `branch` | push + `gh pr create` (borrador) + comentario con el enlace |

- **Quien publica es el bot, no el worker.** El worker solo trabaja en su worktree y entrega con
  `tty7-done`. El bot lee `resultado.json` y hace el comentario, el push o el PR según
  `autonomy`. Así el nivel se aplica en código, no depende de que el modelo obedezca.
- Con `comment`, si el worker igual dejó commits, el bot no los publica (y lo anota).
- El PR se abre como **borrador** (`--draft`).
- Un `run` con tarea libre (sin issue) publica lo mismo, pero sin comentario en un issue: el
  resultado queda en el registro de la corrida.

### Comandos

| Comando | Qué hace |
|---|---|
| `tty7-bot ls [--json]` | Lista los bots: nombre, repo, horario, autonomía, válido/inválido, workers activos, próxima ejecución. |
| `tty7-bot show <bot> [--json]` | La definición ya leída y las últimas corridas del bot. |
| `tty7-bot run <bot> ["tarea"] [--issue N] [--wait] [--json]` | Lanza un worker ahora. Con tarea libre, trabaja en esa tarea. Con `--issue N`, en ese issue. Sin ninguna, toma el siguiente issue de la búsqueda. Imprime el id de la corrida y vuelve. Con `--wait`, espera el final y devuelve el resultado (código de salida 0 si `succeeded`). |
| `tty7-bot tick` | Lo ejecuta el timer. Para cada bot válido: (1) avanza las corridas activas (ver "Ciclo de una corrida"); (2) si su `schedule` venció desde el último disparo y hay cupo, toma issues nuevos de la búsqueda y lanza workers. Nunca bloquea: cada paso usa timeouts cortos. |
| `tty7-bot install-timer` / `uninstall-timer` | Escribe/borra `~/.config/systemd/user/tty7-bot.{service,timer}` (cada 5 min) y ejecuta `systemctl --user daemon-reload` + `enable --now` / `disable --now`. |

"Alcanzable desde otros agentes" = cualquier agente puede ejecutar `tty7-bot run <bot> "…"` (y
`ls` / `show` con `--json` para descubrir los bots).

### Estado

- `~/.local/state/tty7-bots/<bot>.json`: último disparo del horario y los issues tomados
  (`issue → {run, estado}`), para no repetir trabajo. Un issue cuyo worker terminó no se vuelve a
  tomar (aunque siga abierto) hasta que alguien quite la marca con `tty7-bot run --issue N`.
- Las corridas se registran con `tty7-run` (una corrida de `tty7-run` por disparo, con un worker
  por issue). Estados: los de `tty7-run` (`pendiente`, `trabajando`, `pregunta`, `terminada`,
  `fallida`, `cerrada`).
- Escritura atómica y bloqueo de archivo (`fcntl.flock`) en el estado, porque el timer y un
  `run` manual pueden coincidir.

### Ciclo de una corrida

1. `git -C <repo> fetch`; `tty7 worktree new --repo <repo> --branch bot/<bot>/<issue|slug>
   --from origin/<base> --ws bots --json` (sin `--agent`). Crear el workspace `bots` si no
   existe.
2. Escribir la tarea en `<worktree>/.tty7-tareas/tarea.md`: el cuerpo del `.md` del bot, el issue
   (título, cuerpo, URL) o la tarea libre, la autonomía en palabras, y el contrato de entrega
   (`tty7-done`; `tty7-ask` para preguntas). `.tty7-tareas/` va a `info/exclude`; `base` se escribe
   como hoy.
3. `tty7-trust <worktree>`.
4. En el pane del worktree: `claude-david [--permission-mode M] [--allowedTools …]
   "Lee .tty7-tareas/tarea.md y cumple la tarea."`. Si el arranque muestra el diálogo de
   herramientas de navegador, aceptar la opción por defecto (como la regla de CLAUDE.md).
5. `tick` (o `run --wait`) consulta cada worker activo:
   - `resultado.json` existe → verificar `claude_config_dir == ~/.claude-david` (si no, fallida y
     aviso); publicar según `autonomy`; corrida `terminada`/`fallida`; aviso de escritorio; cerrar
     el pane, `tty7-trust --remove` y quitar el worktree (la rama queda si se publicó o si hay
     commits).
   - `tty7-ask --show` tiene pregunta, o `tty7 agents --json` muestra al agente `waiting` con
     `prompt` → corrida `pregunta`; **un** aviso de escritorio por pregunta (por su `id`), con el
     bot, el issue y el pane. El usuario responde en el pane en la GUI.
   - Ninguna de las anteriores → sigue `trabajando`.
6. Un worker sin progreso por más de `timeout` (por defecto 4 h, campo opcional `timeout_hours`)
   → `fallida`, aviso, y el pane queda abierto para inspección.

### Límites

- `max_workers` por bot y **4 workers en total** entre todos los bots (corridas `trabajando` o
  `pregunta`). Si no hay cupo, el issue espera al siguiente `tick`.

### Avisos

`notify-send "tty7-bot: <bot>" "<qué pasa> — <issue> — pane %N"`. Si `notify-send` falla, solo se
registra en el log del bot (`~/.local/state/tty7-bots/<bot>.log`).

## Tests

`unittest`, como el resto de `tty7-tools`. Cubrir con dobles para `tty7`, `gh`, `git`, `claude-david`
y `notify-send` (los tests existentes ya simulan comandos externos — seguir `tests/helpers.py`):

- lectura del `.md`: válido, campo desconocido, autonomía inválida, cron inválido, repo inexistente;
- cron: próximo disparo y "venció desde el último" (incluye cambios de día y semana);
- `tick`: no repite issues, respeta `max_workers` y el tope global de 4, no bloquea con un worker
  trabado;
- publicación por nivel de autonomía (cada nivel publica exactamente lo suyo, `comment` nunca hace
  push);
- cuenta incorrecta en `resultado.json` → fallida, nada publicado;
- un aviso por pregunta, no uno por `tick`;
- `install-timer` escribe las unidades correctas (sin ejecutar `systemctl` en el test).

## Decisiones tomadas tras la revisión del constructor

Marcadas como **decisión de Claude** (David puede corregirlas al leer):

1. **Entorno del timer.** Verificado: el entorno de `systemctl --user` ya tiene `PATH` con
   `~/.local/bin`, `DBUS_SESSION_BUS_ADDRESS`, `DISPLAY` y `WAYLAND_DISPLAY`, y `tty7` encuentra
   el servidor con un entorno vacío (sin `TTY7_*`). Aun así la unidad fija
   `Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin` para no depender de eso.
   `gh` usa su auth guardada en `~/.config/gh`. *(decisión de Claude)*
2. **Pane del worker.** `tty7 worktree new --json` no documenta su salida. La Tarea 1 del plan
   es un **spike** que crea un worktree de prueba y fija la receta exacta (id del pane: de la
   salida `--json` o de `tty7 ws tree --json` filtrando por `cwd`), y después la cierra. Los
   comandos al pane van con `tty7 send <pane> "<cmd>" --enter`. *(decisión de Claude)*
3. **Fuente de verdad.** El estado del bot (`~/.local/state/tty7-bots/<bot>.json`) es la fuente
   de verdad: guarda por corrida el pane, el worktree, la rama, el issue, la última actividad y
   los pasos de publicación hechos. `tty7-run` se llama por nombre (subproceso) solo para que
   la corrida aparezca en `tty7-run ls`. Una corrida de `tty7-run` **por worker** (no por
   disparo), para que no quede abierta entre `tick`s. Si discrepan, gana el estado del bot.
   *(decisión de Claude)*
4. **Progreso y timeout.** "Progreso" = cambia `activity`/`turns`/`status` del agente en
   `tty7 agents --json` (campos verificados). Un worker en `waiting` **nunca** vence: espera tu
   respuesta en la GUI aunque pase la noche. Solo vence `working`/`idle` sin cambios por
   `timeout_hours` (campo válido, por defecto 4). *(decisión de Claude)*
5. **Publicación.** Cada paso (comentario, push, PR) se registra en el estado al terminar, así
   un reintento no duplica nada. Si un paso falla, se reintenta en los siguientes `tick`s hasta
   3 veces y después la corrida queda `fallida` con aviso. Sin `resultado.json`, o con
   `outcome = failed`: solo un comentario con el resumen del fallo (si hay issue), nunca push
   ni PR. `succeeded` sin commits en `branch`/`push`/`pr`: se publica como `comment`. `dirty`
   true: no se publica lo que no está en commit, y se anota. *(decisión de Claude)*
6. **Siguiente issue.** `gh issue list --search <issues> --json number,title,body,url` ordenado
   del más antiguo al más nuevo. Se saltan los issues ya tomados y los que tienen una rama
   `bot/<bot>/<n>` en el remoto o un PR abierto que la use. *(decisión de Claude)*
7. **Concurrencia.** `tick` toma un `flock` no bloqueante sobre `~/.local/state/tty7-bots/tick.lock`
   durante todo el `tick`. Si otro `tick` lo tiene, sale sin hacer nada. `run` toma el mismo
   lock solo para reservar cupo y escribir el estado. Si `tty7` no responde, `tick` sale con
   un aviso en el log y no toca las corridas. *(decisión de Claude)*
8. **Horario vencido.** Se dispara **una vez** aunque haya varios horarios perdidos (equipo
   apagado). Un bot sin estado no se dispara de inmediato: el primer `last_fire` es "ahora".
   *(decisión de Claude)*
9. **`run` manual.** Con tarea libre o `--issue N` ignora `schedule` y la búsqueda, y quita la
   marca de "tomado" de ese issue. Respeta `max_workers` y el tope de 4: si no hay cupo, sale
   con código 3 y un mensaje, sin encolar. *(decisión de Claude)*
10. **Autonomía dentro del worker.** Además del control en la publicación, el bot pasa
    siempre `--disallowedTools "Bash(git push:*)" "Bash(gh:*)"` al worker, y con `comment`
    también `"Bash(git commit:*)"`. La tarea dice en palabras qué no debe hacer. Sin
    `permission_mode`, se usa el modo por defecto de Claude Code (pide permiso). `tty7-done`
    funciona igual con `comment` (sin commits, `files_changed` vacío). *(decisión de Claude)*

11. **Issue fallido.** Decisión de David: el issue queda marcado como tomado. El bot comenta el
    fallo y no lo vuelve a tomar. Para reintentar: `tty7-bot run <bot> --issue N`.

## Lo que queda al constructor

Estructura interna del script (un archivo o un paquete pequeño), el parser de cron (5 campos con
`*`, listas, rangos y pasos), el texto exacto de los comentarios y avisos, y el formato de
`ls`/`show`.
