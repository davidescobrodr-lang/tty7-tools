"""Workers de los bots: arranque en un worktree de tty7 con claude-david."""
import json
import re
import shlex
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

from tty7bot import state
from tty7bot.botdef import BotDef
from tty7bot.ext import Ext, ExtError

WORKSPACE = "bots"
# El worker siempre puede entregar y preguntar sin pedir permiso.
DELIVERY_TOOLS = ("Bash(tty7-done:*)", "Bash(tty7-ask:*)")
PROMPT = "Lee .tty7-tareas/tarea.md y cumple la tarea."
EXCLUDE = ".tty7-tareas/"
# claude-david tarda en aparecer en `tty7 agents`: antes de verlo, su ausencia no es "gone".
GRACE = timedelta(minutes=10)
BROWSER_DIALOG = "keep browser tools off"
CLOSE_ANSWER = "(respondida en el pane)"


def _has_workspace(ext: Ext) -> bool:
    data = ext.json(["tty7", "ws", "ls", "--json"])
    return any(w.get("name") == WORKSPACE for w in data.get("workspaces", []))


def ensure_workspace(ext: Ext) -> None:
    """Crea el workspace `bots` si falta. Si crearlo falla, otro tick pudo crearlo."""
    if _has_workspace(ext):
        return
    try:
        ext.run(["tty7", "ws", "new", WORKSPACE, "--json"])
    except ExtError:
        if not _has_workspace(ext):
            raise


def slug(text: str, limit: int = 30) -> str:
    """Texto -> [a-z0-9-], sin tildes, de hasta `limit` caracteres."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")[:limit].strip("-")


def task_text(bot: BotDef, issue: dict | None, task: str | None) -> str:
    parts = [bot.body.strip(), ""]
    if issue is not None:
        parts += ["## Issue", "", f"**#{issue['number']} {issue['title']}**",
                  f"URL: {issue['url']}", "", issue.get("body") or "(sin descripción)"]
    else:
        parts += ["## Tarea", "", task or ""]
    if bot.autonomy == "comment":
        permiso = ("No hagas commits. Solo lee y analiza. Escribe tu conclusión en el "
                   "resumen de `tty7-done`.")
    else:
        permiso = "Haz commit de tus cambios en esta rama."
    parts += ["", "## Qué puedes hacer", "", permiso,
              "Nunca hagas push. Nunca uses `gh`.",
              "", "## Entrega", "",
              "Al terminar ejecuta `tty7-done --outcome succeeded|failed --summary \"<resumen>\"`.",
              "Ejecútalo también si fallas.",
              "Si falta una decisión, ejecuta `tty7-ask \"<pregunta>\"` y termina tu turno.",
              ""]
    return "\n".join(parts)


def claude_argv(bot: BotDef) -> list[str]:
    # El prompt va primero: --allowedTools y --disallowedTools son variádicas y se lo tragarían.
    argv = ["claude-david", PROMPT]
    if bot.permission_mode:
        argv += ["--permission-mode", bot.permission_mode]
    allowed = list(bot.allowed_tools) + [t for t in DELIVERY_TOOLS if t not in bot.allowed_tools]
    argv += ["--allowedTools", *allowed]
    denied = ["Bash(git push:*)", "Bash(gh:*)"]
    if bot.autonomy == "comment":
        denied.append("Bash(git commit:*)")
    argv += ["--disallowedTools", *denied]
    return argv


def _add_exclude(repo: Path, ext: Ext) -> None:
    common = ext.run(["git", "-C", str(repo), "rev-parse", "--git-common-dir"]).strip()
    common_path = Path(common)
    if not common_path.is_absolute():
        common_path = repo / common_path
    exclude = common_path / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    current = exclude.read_text() if exclude.exists() else ""
    if EXCLUDE not in current.splitlines():
        sep = "" if not current or current.endswith("\n") else "\n"
        exclude.write_text(current + sep + EXCLUDE + "\n")


def _check_branch_free(repo: Path, branch: str, wt_name: str, ext: Ext) -> None:
    """Lanza ExtError si la rama ya existe. No borra nada: la limpieza es manual."""
    argv = ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"]
    try:
        ext.run(argv)
    except ExtError as e:
        if e.code == 1:
            return  # la rama no existe
        raise
    raise ExtError(argv, None,
                   f"la rama {branch} ya existe en {repo} (quedó de una corrida anterior). "
                   f"Bórrala a mano antes de reintentar: `tty7 worktree rm {wt_name} --repo {repo}` "
                   f"o `git -C {repo} branch -D {branch}`")


def start(bot: BotDef, ext: Ext, *, issue: dict | None = None, task: str | None = None) -> dict:
    repo = str(bot.repo)
    ext.run(["git", "-C", repo, "fetch", "origin"])
    base = bot.base
    if not base:
        head = ext.run(["git", "-C", repo, "symbolic-ref", "--short",
                        "refs/remotes/origin/HEAD"]).strip()
        base = head.removeprefix("origin/")
    ensure_workspace(ext)

    if issue is not None:
        branch = f"bot/{bot.name}/{issue['number']}"
        objective = issue["title"]
    else:
        branch = f"bot/{bot.name}/{slug(task or '') or 'tarea'}"
        objective = task or ""
    wt_name = branch.replace("/", "-")
    _check_branch_free(bot.repo, branch, wt_name, ext)
    info = ext.json(["tty7", "worktree", "new", wt_name, "--repo", repo, "--branch", branch,
                     "--from", f"origin/{base}", "--ws", WORKSPACE, "--no-setup", "--json"])
    path = str(info["path"])
    pane = int(info["pane"])
    try:
        tareas = Path(path) / ".tty7-tareas"
        tareas.mkdir(parents=True, exist_ok=True)
        (tareas / "tarea.md").write_text(task_text(bot, issue, task), encoding="utf-8")
        head = ext.run(["git", "-C", path, "rev-parse", "HEAD"]).strip()
        (tareas / "base").write_text(head + "\n", encoding="utf-8")
        _add_exclude(bot.repo, ext)
        ext.run(["tty7-trust", path])
        run_id = ext.run(["tty7-run", "new", f"{bot.name}: {objective}"]).strip()
        ext.run(["tty7-run", "add", run_id, bot.name, "--pane", f"%{pane}",
                 "--worktree", path, "--branch", branch])
        ext.run(["tty7-run", "set", run_id, bot.name, "--status", "trabajando"])
        ext.run(["tty7", "send", f"%{pane}",
                 f"cd {shlex.quote(path)} && {shlex.join(claude_argv(bot))}", "--enter"])
    except (ExtError, OSError) as e:
        state.log(bot.name, f"arranque fallido en {branch}: {e}")
        cleanup = [["tty7", "worktree", "rm", wt_name, "--repo", repo, "--close-panes", "--force", "--json"],
                   ["tty7-trust", "--remove", path]]
        if info.get("tab"):
            cleanup.append(["tty7", "tab", "close", info["tab"]])
        for argv in cleanup:
            try:
                ext.run(argv)
            except ExtError as e2:
                state.log(bot.name, f"limpieza fallida ({' '.join(argv[:3])}): {e2}")
        if isinstance(e, ExtError):
            raise
        raise ExtError(["tty7-bot", "start"], None, str(e)) from e

    now = datetime.now().astimezone().isoformat(timespec="seconds")
    record = {"run_id": run_id, "issue": issue["number"] if issue is not None else None,
              "task": task if issue is None else None, "branch": branch, "worktree": path,
              "pane": pane, "status": "trabajando", "started": now, "last_activity": now,
              "agent_sig": None, "notified_question": None, "published": [],
              "publish_tries": 0, "note": None, "base_branch": base,
              "tab": info.get("tab")}
    data = state.load(bot.name)
    data["runs"][run_id] = record
    if issue is not None:
        data["taken"][str(issue["number"])] = run_id
    state.save(bot.name, data)
    return record


def agents_by_pane(ext: Ext) -> dict[int, dict]:
    """pane_id -> estado del agente. Lanza ExtError si tty7 no responde."""
    data = ext.json(["tty7", "agents", "--json"])
    return {int(a["pane_id"]): a.get("state") or {} for a in data.get("agents", [])}


def _set_status(bot: BotDef, run: dict, status: str, ext: Ext) -> None:
    """Cambia run.status y lo refleja en tty7-run. Un fallo solo se registra."""
    if run.get("status") == status:
        return
    run["status"] = status
    try:
        ext.run(["tty7-run", "set", run["run_id"], bot.name, "--status", status])
    except ExtError as e:
        state.log(bot.name, f"tty7-run set falló ({run['run_id']} {status}): {e}")


def _question_id(tareas: Path, agent: dict | None) -> tuple[str, str] | None:
    """(id, tipo) de la pregunta abierta, o None. Tipo: ask, waiting o done."""
    f = tareas / "pregunta.json"
    try:
        text = f.read_text(encoding="utf-8")
        mtime = f.stat().st_mtime_ns
    except OSError:
        text = None
    if text is not None:
        try:
            qid = json.loads(text).get("time")
        except (ValueError, AttributeError):
            qid = None
        return (str(qid) if qid is not None else f"archivo:{mtime}"), "ask"
    if agent is not None and agent.get("status") == "waiting":
        return f"waiting:{agent.get('activity')}", "waiting"
    if agent is not None and agent.get("status") == "done":
        # Terminó su turno sin tty7-done: necesita al usuario.
        return f"done:{agent.get('turns')}", "done"
    return None


def _greater(new, old) -> bool:
    try:
        return new is not None and old is not None and new > old
    except TypeError:
        return False


def _browser_dialog(bot: BotDef, run: dict, ext: Ext) -> None:
    """Acepta una sola vez el diálogo de herramientas de navegador del arranque."""
    if run.get("browser_dialog"):
        return
    pane = f"%{run['pane']}"
    try:
        text = ext.run(["tty7", "capture", pane, "--plain"])
        if BROWSER_DIALOG in text.lower():
            ext.run(["tty7", "send", pane, "--enter"])
            run["browser_dialog"] = True
    except ExtError as e:
        state.log(bot.name, f"no se pudo revisar el diálogo de navegador en {pane}: {e}")


def _answered(bot: BotDef, run: dict, agent: dict, ext: Ext) -> str | None:
    """Si el agente avanzó desde el aviso de la pregunta de tty7-ask, la cierra.

    Devuelve None (sin avance), "closed" o "failed" (el cierre falló: cuenta
    como progreso y el próximo poll lo reintenta sin repetir el aviso)."""
    sig = run.get("question_sig")
    if sig is None:
        run["question_sig"] = {"turns": agent.get("turns"), "activity": agent.get("activity")}
        return None
    if agent.get("status") != "working" or not (
            _greater(agent.get("turns"), sig.get("turns"))
            or _greater(agent.get("activity"), sig.get("activity"))):
        return None
    try:
        ext.run(["tty7-ask", "--close", run["worktree"], "--answer", CLOSE_ANSWER])
    except ExtError as e:
        state.log(bot.name, f"tty7-ask --close falló en {run['worktree']}: {e}")
        return "failed"
    return "closed"


def poll(bot: BotDef, run: dict, agents: dict[int, dict], ext: Ext, now: datetime) -> str:
    """Mira un worker. Muta `run` sin guardarlo. Devuelve result, question, working, timeout o gone."""
    tareas = Path(run["worktree"]) / ".tty7-tareas"
    if (tareas / "resultado.json").exists():
        return "result"
    agent = agents.get(int(run["pane"]))
    if agent is not None:
        run["seen"] = True
    elif not run.get("seen") and now - datetime.fromisoformat(run["started"]) < GRACE:
        # Arranque: claude-david aún no aparece. No hay timeout ni gone.
        _browser_dialog(bot, run, ext)
        if _question_id(tareas, None) is None:
            return "working"
    else:
        return "gone"  # desapareció tras verlo, o nunca apareció en la gracia
    found = _question_id(tareas, agent)
    closed = None
    if found is not None and found[1] == "ask" and agent is not None \
            and run.get("notified_question") == found[0]:
        closed = _answered(bot, run, agent, ext)
        if closed is not None:
            found = None
            run["agent_sig"] = None  # fuerza "progreso" abajo
    if found is not None:
        qid, kind = found
        _set_status(bot, run, "pregunta", ext)
        # Mientras haya pregunta el reloj de inactividad no corre.
        run["last_activity"] = now.isoformat(timespec="seconds")
        run["agent_sig"] = None
        if qid != run.get("notified_question"):
            where = f"issue #{run['issue']} — " if run.get("issue") is not None else ""
            what = ("El worker terminó su turno sin entregar resultado"
                    if kind == "done" else "El worker espera una respuesta")
            ext.notify(bot.name, f"{what} — {where}workspace {WORKSPACE}, pane %{run['pane']}")
            run["notified_question"] = qid
            run["question_sig"] = ({"turns": agent.get("turns"), "activity": agent.get("activity")}
                                   if agent is not None else None)
        return "question"
    if closed != "failed":
        run["notified_question"] = None
        run["question_sig"] = None
    _set_status(bot, run, "trabajando", ext)
    sig = [agent.get("status"), agent.get("activity"), agent.get("turns")]
    if sig != run.get("agent_sig"):
        run["agent_sig"] = sig
        run["last_activity"] = now.isoformat(timespec="seconds")
        return "working"
    last = datetime.fromisoformat(run["last_activity"])
    if now - last > timedelta(hours=bot.timeout_hours):
        return "timeout"
    return "working"
