# tty7-tools

Herramientas pequeñas para delegar trabajo a agentes en panes de [tty7](https://github.com/l0ng-ai/tty7).
Copian ideas de Orca (historial de sesiones, entrega estructurada, preguntas, registro de corridas)
sin otra aplicación en memoria. Solo Python 3 (biblioteca estándar).

## Instalar

```bash
./install.sh          # symlinks en ~/.local/bin; no cambia archivos reales con el mismo nombre
```

## Comandos

| Comando | Quién lo usa | Qué hace |
|---|---|---|
| `claude-sesiones [texto] [--aqui] [--cuenta david\|trabajo] [-n N] [-v] [--todas] [--json]` | tú | Lista las sesiones de `~/.claude-david` y `~/.claude`. Oculta las de `/tmp` (workers y pruebas); `--todas` las muestra. Con `-v`, muestra el comando de resume con la cuenta correcta. |
| `tty7-done --outcome succeeded\|failed --summary "..." [--base REF]` | worker | Escribe `.tty7-tareas/resultado.json`: resultado, rama, commit, archivos cambiados, `dirty`, `CLAUDE_CONFIG_DIR`. |
| `tty7-ask "<pregunta>" [--options "a,b"]` | worker | Escribe `.tty7-tareas/pregunta.json`. El worker termina su turno después. |
| `tty7-ask --show DIR` / `--close DIR --answer "..."` | coordinador | Muestra la pregunta abierta / la archiva en `.tty7-tareas/preguntas/` con la respuesta. |
| `tty7-trust DIR` / `tty7-trust --remove DIR` | coordinador | Marca DIR como confiable en `~/.claude-david/.claude.json` (`--config-dir` cambia la cuenta). Así `claude-david` no muestra el diálogo de confianza. Usa la raíz de cada worktree. |
| `tty7-cmd [--timeout S] [--cwd DIR] '<comando>'` / `--close` / `--pane` | agente | Ejecuta el comando en un pane de comandos visible, a la derecha de `$TTY7_PANE`, y devuelve la salida y el código de salida. Reusa el pane si está vivo. Si no, abre uno. `--pane` imprime su id sin abrir uno. No sirve para comandos interactivos ni servidores. |
| `tty7-run new\|add\|set\|show\|ls` | coordinador | Registro de corridas en `~/.local/state/tty7-runs/` (o `$TTY7_RUNS_DIR`). Estados: `pendiente`, `trabajando`, `pregunta`, `terminada`, `fallida`, `cerrada`. |
| `tty7-bot ls\|show\|run\|tick\|install-timer\|uninstall-timer` | tú y otros agentes | Bots que lanzan workers de `claude-david` en un workspace `bots` de tty7. Ver la sección Bots. |

## Flujo

1. El coordinador crea la corrida (`tty7-run new`), el worktree y `.tty7-tareas/base`. Después confía en el worktree (`tty7-trust`).
2. Abre una pane, registra el worker (`tty7-run add`) y lanza `claude-david`.
3. Espera con `tty7 wait` en segundo plano.
4. El worker pregunta con `tty7-ask` o entrega con `tty7-done`.
5. El coordinador lee `resultado.json`, verifica la cuenta y el commit, y cierra (`tty7-trust --remove`, `tty7-run set ... cerrada`).

La regla completa está en `~/.claude-david/CLAUDE.md` ("Subagentes de superpowers en panes de tty7").

## Bots

`tty7-bot` es un agente con nombre y propósito. Se despierta con un horario, busca issues de GitHub y lanza un worker (`claude-david`) en un pane del workspace `bots` de tty7. Nunca usa tu workspace.

### Definir un bot

Cada bot es un archivo `~/.config/tty7-bots/<nombre>.md` (o `$TTY7_BOTS_DIR`). El nombre usa solo `a-z`, `0-9` y guiones. El archivo tiene un front matter TOML entre líneas `+++`. El cuerpo en Markdown es el propósito del bot y se agrega al prompt de cada worker. Una clave desconocida o un valor inválido marca el bot como inválido: `ls` muestra el error y `tick` no lo ejecuta.

| Clave | Qué hace |
|---|---|
| `repo` | Obligatoria. Clon local (admite `~`). Debe ser un repo git. |
| `github` | `owner/repo`. Por defecto, el remoto `origin`. |
| `schedule` | Cron de 5 campos, hora local. Sin él, el bot solo corre con `tty7-bot run`. |
| `issues` | Búsqueda de `gh issue list --search`. Sin ella, un disparo sin tarea no hace nada y lo registra en el log del bot. |
| `autonomy` | `comment` (por defecto), `branch`, `push` o `pr`. |
| `max_workers` | Workers a la vez por bot (por defecto 1). El total entre todos los bots es 4. |
| `base` | Rama de partida. Por defecto, la rama por defecto del remoto. |
| `permission_mode` | Se pasa a `--permission-mode`. Valores: `default`, `acceptEdits`, `plan`, `dontAsk` o `auto`. Otro valor (también `bypassPermissions`) marca el bot como inválido. Sin él, Claude Code pide permiso. |
| `allowed_tools` | Lista que se pasa a `--allowedTools`. El bot agrega siempre `Bash(tty7-done:*)` y `Bash(tty7-ask:*)`. |
| `timeout_hours` | Horas sin progreso antes de marcar la corrida `fallida` (por defecto 4). |

Hay un ejemplo comentado en `examples/bugfix.md`. Su `repo` es un valor de ejemplo: cámbialo.

### Autonomía

El bot publica, no el worker. El worker solo trabaja en su worktree y entrega con `tty7-done`. El bot lee `resultado.json` y publica hasta el nivel de `autonomy`. Los PR son borradores.

| Nivel | El worker puede | El bot publica |
|---|---|---|
| `comment` | Leer y analizar. No hace commits. | Un comentario en el issue con el resumen. |
| `branch` | Hacer commits en su rama local. | Un comentario con el nombre de la rama. |
| `push` | Igual que `branch`. | Push de la rama a `origin` y un comentario. |
| `pr` | Igual que `branch`. | Push, un PR en borrador y un comentario con el enlace. |

Además, el bot lanza siempre al worker con `--disallowedTools "Bash(git push:*)" "Bash(gh:*)"`. Con `comment` agrega `"Bash(git commit:*)"`.

### Permisos

Lo que declara el `.md` (`permission_mode` y `allowed_tools`) corre sin preguntar. Cualquier otra cosa detiene al worker. El bot envía un aviso de escritorio una sola vez. El aviso nombra el workspace (`bots`) y el pane. Abre el workspace con `Ctrl+Shift+O` y aprueba la acción en el pane. Un worker que espera tu respuesta no vence nunca. Un worker que terminó su turno sin `tty7-done` se trata igual.

Si el worker preguntó con `tty7-ask`, respondes en el pane. Cuando el agente vuelve a trabajar y avanza, el bot cierra la pregunta con `tty7-ask --close <worktree> --answer "(respondida en el pane)"`. Si el agente desaparece con una pregunta abierta, la corrida termina como `fallida` (worker desaparecido).

`claude-david` tarda en aparecer en `tty7 agents`. Durante los primeros 10 minutos, un worker que el bot todavía no vio cuenta como `trabajando`. En ese tiempo, si el pane muestra el diálogo de herramientas de navegador, el bot acepta la opción por defecto ("No, keep browser tools off") una vez. Después de verlo, o después de los 10 minutos, un worker ausente es un worker desaparecido.

### Comandos

```bash
tty7-bot ls [--json]                  # bots, validez, workers activos, próxima ejecución
tty7-bot show <bot> [--json]          # definición y últimas 10 corridas
tty7-bot run <bot> ["tarea"] [--issue N] [--wait] [--json]
tty7-bot install-timer                # timer de systemd del usuario (cada 5 minutos)
tty7-bot uninstall-timer
```

`run` ignora `schedule` y `issues` cuando recibe una tarea o `--issue N`. Sin ellos, toma el siguiente issue de la búsqueda. Códigos de salida:

- `0`: bien.
- `1`: error, o la corrida no terminó en `terminada` con `--wait`.
- `2`: el bot no existe o es inválido.
- `3`: no hay cupo (`max_workers` del bot o 4 en total). No encola.

Con `--json`, `run` imprime un solo documento JSON.

Una tarea libre y `--issue N` juntos dan el código `2`. Si el issue `N` tiene una corrida activa (`trabajando` o `pregunta`), `run --issue N` no cambia nada y sale con el código `3`.

Un issue que falló queda tomado: el bot comenta el fallo y no lo repite. Para reintentarlo, ejecuta `tty7-bot run <bot> --issue N`. Si el arranque falla, el issue queda tomado como antes.

Al terminar, el bot borra el worktree con `tty7 worktree rm --force`. Antes de borrar, tty7 guarda una copia en `refs/tty7/trash/<nombre>`, así que nada se pierde. La rama se borra solo si no tiene commits sin integrar. Un worktree vencido (`timeout`) o con la cuenta incorrecta queda abierto para revisarlo.

El bot no arranca un worker si la rama `bot/<bot>/<issue|tarea>` ya existe en el clon local. Revisa la rama y bórrala a mano con una de estas opciones:

```bash
tty7 worktree rm bot-<bot>-<N> --repo <repo> --force   # si el worktree sigue ahí
git -C <repo> branch -D bot/<bot>/<N>          # si solo queda la rama
```

### Timer

`tty7-bot install-timer` escribe `tty7-bot.service` y `tty7-bot.timer` en `$XDG_CONFIG_HOME/systemd/user` (por defecto `~/.config/systemd/user`). Después ejecuta `systemctl --user daemon-reload` y `enable --now`. El timer ejecuta `tty7-bot tick` 2 minutos después del arranque y cada 5 minutos. Cada `tick` avanza las corridas activas y dispara los horarios vencidos. Un horario perdido se dispara una sola vez. El estado queda en `~/.local/state/tty7-bots/`. `install.sh` debe haber enlazado `tty7-bot` en `~/.local/bin`.

## Tests

```bash
python3 -m unittest discover -s tests
```

## Licencia

MIT. Ver `LICENSE`.
