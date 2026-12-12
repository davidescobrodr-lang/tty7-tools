"""Cierre de un worker: publicar según la autonomía del bot y limpiar."""
import json
import os
import re
from pathlib import Path

from tty7bot import state
from tty7bot.botdef import BotDef
from tty7bot.ext import Ext, ExtError
from tty7bot.issues import github_repo, get_issue

MAX_TRIES = 3
DIRTY = "hay cambios sin commit que no se publicaron"
_SHA = re.compile(r"^[0-9a-f]{7,40}$")


def plan_steps(bot: BotDef, run: dict, result: dict | None, has_commits: bool) -> list[str]:
    """Pasos de publicación permitidos, en orden. Nunca superan bot.autonomy."""
    comment = ["comment"] if run.get("issue") else []
    if result is None or result.get("outcome") != "succeeded":
        return comment
    if bot.autonomy == "comment" or not has_commits:
        return comment
    if bot.autonomy == "branch":
        return comment
    if bot.autonomy == "push":
        return ["push"] + comment
    if bot.autonomy == "pr":
        return ["push", "pr"] + comment
    return comment


def _read_result(run: dict) -> dict | None:
    path = Path(run["worktree"]) / ".tty7-tareas" / "resultado.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _has_commits(run: dict, result: dict | None, ext: Ext) -> bool:
    wt = Path(run["worktree"])
    base = None
    try:
        base = (wt / ".tty7-tareas" / "base").read_text(encoding="utf-8").strip()
    except OSError:
        pass
    if not base:
        base = (result or {}).get("base")
    if not isinstance(base, str) or not _SHA.match(base):
        return False
    try:
        out = ext.run(["git", "-C", str(wt), "rev-list", "--count", f"{base}..HEAD"])
        return int(out.strip() or 0) > 0
    except (ExtError, ValueError):
        return False


def _set_status(bot: BotDef, run: dict, status: str, ext: Ext, note: str | None = None,
                local: bool = True) -> None:
    """Refleja el estado en tty7-run. `cerrada` no se guarda en run: el estado final
    local sigue siendo terminada o fallida."""
    if local:
        run["status"] = status
    argv = ["tty7-run", "set", run["run_id"], bot.name, "--status", status]
    if note:
        argv += ["--note", note]
    try:
        ext.run(argv)
    except ExtError as e:
        state.log(bot.name, f"tty7-run set falló ({run['run_id']} {status}): {e}")


def _what(run: dict) -> str:
    return f"#{run['issue']}" if run.get("issue") else (run.get("task") or run["branch"])


def _comment_body(bot: BotDef, run: dict, result: dict | None, event: str) -> str:
    if event == "timeout":
        return (f"El bot superó el tiempo máximo sin terminar. La rama de trabajo es "
                f"`{run['branch']}` (no se publicó nada).")
    if event == "gone":
        return "El worker terminó sin dejar resultado. No se publicó nada."
    if result is None:
        return "El worker no dejó resultado. No se publicó nada."
    lines = [f"Resultado: {result.get('outcome')}", "", str(result.get("summary") or "")]
    if "pr" in run["published"] and run.get("note"):
        lines += ["", f"PR (borrador): {run['note']}"]
    elif "push" in run["published"]:
        lines += ["", f"Rama: `{run['branch']}`"]
    elif result.get("outcome") == "succeeded" and bot.autonomy != "comment":
        # Con "comment" la rama se borra al limpiar: no se nombra.
        lines += ["", f"Rama local: `{run['branch']}` (no publicada)"]
    if result.get("dirty") and bot.autonomy != "comment":
        # Con "comment" nunca se publica nada: la nota no aporta.
        lines += ["", DIRTY]
    return "\n".join(lines).strip()


def _do_step(step: str, bot: BotDef, run: dict, result: dict | None, ext: Ext, event: str) -> None:
    gh = github_repo(bot, ext)
    if step == "push":
        ext.run(["git", "-C", run["worktree"], "push", "-u", "origin", run["branch"]], timeout=300)
    elif step == "pr":
        n = run.get("issue")
        title = get_issue(bot, n, ext)["title"] if n else (run.get("task") or run["branch"])
        body = str((result or {}).get("summary") or "")
        if n:
            body += f"\n\nCloses #{n}"
        url = ext.run(["gh", "pr", "create", "-R", gh, "--draft", "--head", run["branch"],
                       "--base", run["base_branch"], "--title", title, "--body", body]).strip()
        run["note"] = url
    elif step == "comment":
        ext.run(["gh", "issue", "comment", str(run["issue"]), "-R", gh,
                 "--body", _comment_body(bot, run, result, event)])


def finish(bot: BotDef, run: dict, ext: Ext, event: str) -> None:
    """Publica según la autonomía y cierra el worker. El llamador guarda el estado."""
    if run.get("status") in ("terminada", "fallida"):
        return
    result = _read_result(run) if event == "result" else None
    if result is not None and result.get("claude_config_dir") != os.path.expanduser("~/.claude-david"):
        state.log(bot.name, f"{run['branch']}: cuenta incorrecta, no se publica")
        _set_status(bot, run, "fallida", ext, "cuenta incorrecta")
        run["note"] = "cuenta incorrecta"
        ext.notify(bot.name, f"{_what(run)}: el worker usó la cuenta incorrecta, no se publicó nada")
        return
    if event == "result" and result is None:
        state.log(bot.name, f"{run['branch']}: sin resultado legible")
    has_commits = _has_commits(run, result, ext) if result is not None else False
    if result and result.get("dirty"):
        state.log(bot.name, f"{run['branch']}: el worker dejó cambios sin commit")
    for step in plan_steps(bot, run, result, has_commits):
        if step in run["published"]:
            continue
        try:
            _do_step(step, bot, run, result, ext, event)
        except (ExtError, KeyError, ValueError) as e:
            run["publish_tries"] += 1
            state.log(bot.name, f"{run['branch']}: paso {step} falló "
                                f"({run['publish_tries']}/{MAX_TRIES}): {e}")
            if run["publish_tries"] >= MAX_TRIES:
                _set_status(bot, run, "fallida", ext, f"falló la publicación en {step}")
                ext.notify(bot.name, f"{_what(run)}: falló la publicación ({step}) tras {MAX_TRIES} intentos")
            return
        run["published"].append(step)

    ok = event == "result" and result is not None and result.get("outcome") == "succeeded"
    status = "terminada" if ok else "fallida"
    summary = (result or {}).get("summary") or {"timeout": "tiempo agotado",
                                                 "gone": "worker desaparecido"}.get(event, "sin resultado")
    note = str(summary)[:200]
    if (run.get("note") or "").startswith("http"):
        note = f"{run['note']} {note}"
    if result and result.get("dirty") and bot.autonomy != "comment":
        note = f"{note} ({DIRTY})"
    run["note"] = note
    _set_status(bot, run, status, ext, note)
    ext.notify(bot.name, f"{_what(run)}: {status}. {str(summary)[:120]}")
    if event == "timeout":
        return  # el pane queda abierto para inspección
    wt_name = run["branch"].replace("/", "-")
    cleanup = [["tty7", "worktree", "rm", wt_name, "--repo", str(bot.repo), "--close-panes",
                "--force"],  # tty7 guarda antes una copia en refs/tty7/trash/
               ["tty7-trust", "--remove", run["worktree"]]]
    if run.get("tab"):
        # Cerrar el pane deja la pestaña vacía en el workspace de los bots.
        cleanup.append(["tty7", "tab", "close", run["tab"]])
    for argv in cleanup:
        try:
            ext.run(argv)
        except ExtError as e:
            state.log(bot.name, f"limpieza fallida ({' '.join(argv[:3])}): {e}")
    _set_status(bot, run, "cerrada", ext, local=False)
