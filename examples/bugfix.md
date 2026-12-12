+++
# Bot de ejemplo. Copia este archivo a ~/.config/tty7-bots/bugfix.md.
# El nombre del archivo es el nombre del bot (solo a-z, 0-9 y guiones).

# Ruta de un clon local. Es un valor de ejemplo: cámbialo por tu repo.
repo = "~/prj/mi-repo"
# github = "usuario/mi-repo"   # opcional; por defecto, el remoto origin

# Cron de 5 campos, hora local: lunes a viernes a las 9:00.
schedule = "0 9 * * 1-5"
# Búsqueda de `gh issue list --search`.
issues = "is:open label:bot:bugfix"

# comment: el bot solo comenta en el issue. No hace commits ni push.
# Otros niveles: branch, push, pr.
autonomy = "comment"
max_workers = 1

# Lo declarado aquí corre sin pedir permiso. Lo demás detiene al worker
# y tú lo apruebas en su pane.
permission_mode = "acceptEdits"
allowed_tools = ["Read", "Grep", "Glob", "Bash(git log:*)", "Bash(git diff:*)"]
timeout_hours = 4
+++

Eres el bot de bugs de este repositorio.

1. Lee el issue y busca el código involucrado.
2. Reproduce el bug. Si no puedes, dilo.
3. Explica la causa probable y propone un arreglo.

Con esta autonomía no haces commits. Entrega un resumen claro con `tty7-done`.
