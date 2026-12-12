"""CLI de tty7-bot: ls, show, run, tick y el timer de systemd."""
import argparse
import dataclasses
import json
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from tty7bot import botdef, cron, issues, publish, state, worker
from tty7bot.botdef import BotDef
from tty7bot.ext import Ext, ExtError

GLOBAL_MAX = 4
POLL_SECONDS = 15
TERMINAL_EVENTS = ("result", "timeout", "gone")
# Fallos de `tty7 agents`: no responde o devuelve algo que no es el JSON esperado.
AGENTS_ERRORS = (ExtError, ValueError, KeyError, TypeError)
NO_SEARCH = "el bot no tiene búsqueda `issues`: no hay nada que tomar"
sleep = time.sleep  # sustituible en tests


def _now() -> datetime:
    return datetime.now().astimezone()


def _aware(text: str) -> datetime:
    t = datetime.fromisoformat(text)
    return t if t.tzinfo else t.astimezone()


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def _err(msg: str) -> None:
    print(msg, file=sys.stderr)


def _next_fire(expr: str, now: datetime) -> datetime | None:
    """Próximo minuto que cumple el horario (máximo un año), o None."""
    c = cron.parse(expr)
    t = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
    limit = now + timedelta(days=366)
    while t <= limit:
        if not cron._day_ok(c, t):
            t = (t + timedelta(days=1)).replace(hour=0, minute=0)
        elif t.hour not in c.hours:
            t = (t + timedelta(hours=1)).replace(minute=0)
        elif t.minute not in c.minutes:
            t += timedelta(minutes=1)
        else:
            return t
    return None


def _find_bot(name: str) -> BotDef | None:
    """Devuelve el bot válido o None tras imprimir el motivo."""
    for b in botdef.load_all(botdef.bots_dir()):
        if isinstance(b, tuple):
            if b[0] == name:
                _err(f"el bot '{name}' es inválido: {b[1]}")
                return None
        elif b.name == name:
            return b
    _err(f"no existe el bot '{name}'")
    return None


def _active(name: str) -> int | str:
    try:
        return state.active_count(name)
    except Exception as e:  # estado ilegible: no debe romper ls
        return f"? ({e})"


# ---------------------------------------------------------------- ls / show

def cmd_ls(args, now: datetime) -> int:
    rows = []
    for b in botdef.load_all(botdef.bots_dir()):
        if isinstance(b, tuple):
            rows.append({"name": b[0], "valid": False, "error": b[1]})
            continue
        nxt = _next_fire(b.schedule, now) if b.schedule else None
        rows.append({"name": b.name, "valid": True, "repo": str(b.repo),
                     "schedule": b.schedule, "autonomy": b.autonomy,
                     "active": _active(b.name),
                     "next_fire": _iso(nxt) if nxt else None})
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    for r in rows:
        if not r["valid"]:
            print(f"{r['name']}  INVÁLIDO: {r['error']}")
        else:
            print(f"{r['name']}  {r['repo']}  {r['schedule'] or '-'}  {r['autonomy']}  "
                  f"activos={r['active']}  próximo={r['next_fire'] or '-'}")
    return 0


def cmd_show(args, now: datetime) -> int:
    bot = _find_bot(args.bot)
    if bot is None:
        return 2
    try:
        data = state.load(bot.name)
    except Exception as e:
        _err(f"estado ilegible de {bot.name}: {e}")
        return 1
    runs = sorted(data["runs"].values(), key=lambda r: r.get("started") or "")[-10:]
    definition = {k: (str(v) if not isinstance(v, (str, int, float, type(None), tuple)) else v)
                  for k, v in dataclasses.asdict(bot).items()}
    if args.json:
        print(json.dumps({"bot": definition, "last_fire": data["last_fire"], "runs": runs},
                         ensure_ascii=False, indent=2, default=list))
        return 0
    for k, v in definition.items():
        if k != "body":
            print(f"{k}: {v}")
    print(f"last_fire: {data['last_fire'] or '-'}")
    print("corridas:")
    for r in runs:
        what = f"issue #{r['issue']}" if r.get("issue") is not None else (r.get("task") or "")
        print(f"  {r['run_id']}  {r['status']}  {what}  {r.get('note') or ''}".rstrip())
    if not runs:
        print("  (ninguna)")
    return 0


# ---------------------------------------------------------------- run

def _has_capacity(bot: BotDef) -> str | None:
    """None si hay capacidad; si no, el motivo."""
    if state.active_count(bot.name) >= bot.max_workers:
        return f"el bot '{bot.name}' ya tiene {bot.max_workers} worker(s) activo(s)"
    if state.active_count() >= GLOBAL_MAX:
        return f"ya hay {GLOBAL_MAX} workers activos en total"
    return None



def _step(bot: BotDef, run: dict, agents: dict, ext: Ext, now: datetime) -> str:
    """Un paso de poll y finish sobre una corrida activa. Devuelve el evento.

    Si un paso de publicación falló, la corrida sigue activa y poll vuelve a
    devolver "result" mientras exista resultado.json: finish reintenta."""
    event = worker.poll(bot, run, agents, ext, now)
    if event in TERMINAL_EVENTS:
        publish.finish(bot, run, ext, event)
    return event


def _wait(bot: BotDef, run_id: str, ext: Ext, now: Callable[[], datetime]) -> dict:
    """Espera a que la corrida salga de ACTIVE. Devuelve su registro final."""
    while True:
        try:
            agents = worker.agents_by_pane(ext)
        except AGENTS_ERRORS as e:
            state.log(bot.name, f"tty7 no responde: {e!r}")
            agents = None
        with state.TickLock(blocking=True):
            data = state.load(bot.name)
            run = data["runs"][run_id]
            if run["status"] in state.ACTIVE and agents is not None:
                _step(bot, run, agents, ext, now())
                state.save(bot.name, data)
            if run["status"] not in state.ACTIVE:
                return run
        sleep(POLL_SECONDS)


def cmd_run(args, ext: Ext, now: Callable[[], datetime]) -> int:
    if args.task and args.issue is not None:
        _err("usa una tarea libre o --issue N, no los dos")
        return 2
    bot = _find_bot(args.bot)
    if bot is None:
        return 2
    issue = None
    if args.issue is not None:
        try:
            issue = issues.get_issue(bot, args.issue, ext)
        except ExtError as e:
            _err(f"no se pudo leer el issue: {e}")
            return 1
    try:
        with state.TickLock(blocking=True):
            try:
                why = _has_capacity(bot)
            except Exception as e:  # estado ilegible de algún bot
                _err(f"no se pudo contar los workers activos: {e}")
                return 1
            if why:
                _err(f"sin capacidad: {why}")
                return 3
            data = state.load(bot.name)
            key = str(args.issue)
            previous = None
            if args.issue is not None:
                busy = [r["run_id"] for r in data["runs"].values()
                        if r.get("status") in state.ACTIVE and r.get("issue") == args.issue]
                if busy:
                    _err(f"el issue #{args.issue} ya tiene una corrida activa ({busy[0]}): "
                         "espera a que termine")
                    return 3
                previous = data["taken"].pop(key, None)
                state.save(bot.name, data)
            elif not args.task:
                if bot.issues is None:
                    state.log(bot.name, f"run sin tarea: {NO_SEARCH}")
                # La selección va dentro del bloqueo: un tick no puede tomar el mismo issue.
                found = issues.next_issues(bot, data, ext, 1)
                if not found:
                    if args.json:
                        print(json.dumps({"run_id": None, "reason": "no hay issues"}))
                    else:
                        print("no hay issues")
                    return 0
                issue = found[0]
            try:
                record = worker.start(bot, ext, issue=issue, task=None if issue else args.task)
            except ExtError:
                if previous is not None:  # el reintento falló: el issue sigue tomado
                    data = state.load(bot.name)
                    data["taken"][key] = previous
                    state.save(bot.name, data)
                raise
    except ExtError as e:
        _err(f"no se pudo arrancar el worker: {e}")
        return 1
    if args.wait:
        print(f"{record['run_id']}: esperando al worker...", file=sys.stderr if args.json else sys.stdout)
        record = _wait(bot, record["run_id"], ext, now)
    if args.json:
        print(json.dumps(record, ensure_ascii=False))
    elif args.wait:
        print(f"{record['run_id']}: {record['status']}")
    else:
        print(record["run_id"])
    return 0 if not args.wait or record["status"] == "terminada" else 1


# ---------------------------------------------------------------- tick

def _poll_runs(bot: BotDef, agents: dict, ext: Ext, now: datetime) -> None:
    data = state.load(bot.name)
    active = [r for r in data["runs"].values() if r.get("status") in state.ACTIVE]
    if not active:
        return
    try:
        for run in active:
            try:
                _step(bot, run, agents, ext, now)
            except Exception as e:  # una corrida rota no frena a las demás
                state.log(bot.name, f"error en la corrida {run.get('run_id')}: {e!r}")
    finally:
        state.save(bot.name, data)


def _fire(bot: BotDef, ext: Ext, now: datetime) -> None:
    data = state.load(bot.name)
    if data["last_fire"] is None:
        data["last_fire"] = _iso(now)  # primera vez: no dispara (decisión 8)
        state.save(bot.name, data)
        return
    if not cron.is_due(cron.parse(bot.schedule), _aware(data["last_fire"]), now):
        return
    data["last_fire"] = _iso(now)
    state.save(bot.name, data)
    try:
        free = min(bot.max_workers - state.active_count(bot.name),
                   GLOBAL_MAX - state.active_count())
    except Exception as e:
        state.log(bot.name, f"no se pudo contar workers activos, no se arranca nada: {e!r}")
        return
    if bot.issues is None:
        state.log(bot.name, f"horario cumplido: {NO_SEARCH}")
        return
    if free <= 0:
        state.log(bot.name, "horario cumplido pero sin capacidad")
        return
    for issue in issues.next_issues(bot, data, ext, free):
        try:
            worker.start(bot, ext, issue=issue)
        except ExtError as e:
            state.log(bot.name, f"no se pudo arrancar el issue #{issue['number']}: {e}")
            break


def cmd_tick(ext: Ext, now_fn: Callable[[], datetime]) -> int:
    try:
        lock = state.TickLock(blocking=False)
        lock.__enter__()
    except state.LockBusy:
        return 0
    try:
        bots = [b for b in botdef.load_all(botdef.bots_dir()) if not isinstance(b, tuple)]
        try:
            agents = worker.agents_by_pane(ext)
        except AGENTS_ERRORS as e:
            for b in bots:
                state.log(b.name, f"tty7 no responde, tick omitido: {e!r}")
            return 0
        for bot in bots:
            try:
                now = now_fn()
                _poll_runs(bot, agents, ext, now)
                if bot.schedule:
                    _fire(bot, ext, now)
            except Exception as e:  # un bot no frena a los demás
                state.log(bot.name, f"error en el tick: {e!r}")
        return 0
    finally:
        lock.__exit__(None, None, None)


# ---------------------------------------------------------------- timer

SERVICE = """[Unit]
Description=tty7-bot: revisa los workers y dispara los horarios

[Service]
Type=oneshot
Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=%h/.local/bin/tty7-bot tick
"""

TIMER = """[Unit]
Description=Ejecuta tty7-bot tick cada 5 minutos

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
Persistent=true

[Install]
WantedBy=timers.target
"""


def _unit_dir() -> Path:
    env = os.environ.get("XDG_CONFIG_HOME")
    base = Path(env) if env else Path.home() / ".config"
    return base / "systemd" / "user"


def cmd_install_timer(ext: Ext) -> int:
    d = _unit_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        (d / "tty7-bot.service").write_text(SERVICE, encoding="utf-8")
        (d / "tty7-bot.timer").write_text(TIMER, encoding="utf-8")
        ext.run(["systemctl", "--user", "daemon-reload"])
        ext.run(["systemctl", "--user", "enable", "--now", "tty7-bot.timer"])
    except (ExtError, OSError) as e:
        _err(f"no se pudo instalar el timer: {e}")
        return 1
    print(f"timer instalado en {d}")
    return 0


def cmd_uninstall_timer(ext: Ext) -> int:
    d = _unit_dir()
    try:
        try:
            ext.run(["systemctl", "--user", "disable", "--now", "tty7-bot.timer"])
        except ExtError as e:  # p. ej. el timer ya no existe: se borran los archivos igual
            _err(f"aviso: {e}")
        for name in ("tty7-bot.service", "tty7-bot.timer"):
            (d / name).unlink(missing_ok=True)
        ext.run(["systemctl", "--user", "daemon-reload"])
    except (ExtError, OSError) as e:
        _err(f"no se pudo desinstalar el timer: {e}")
        return 1
    print("timer desinstalado")
    return 0


# ---------------------------------------------------------------- main

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tty7-bot",
                                description="Bots que lanzan workers de Claude Code en tty7.")
    sub = p.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("ls", help="lista los bots")
    ls.add_argument("--json", action="store_true", help="salida JSON")
    show = sub.add_parser("show", help="muestra un bot y sus últimas 10 corridas")
    show.add_argument("bot")
    show.add_argument("--json", action="store_true", help="salida JSON")
    run = sub.add_parser("run", help="arranca un worker ahora")
    run.add_argument("bot")
    run.add_argument("task", nargs="?", help="tarea libre (sin issue)")
    run.add_argument("--issue", type=int, help="número del issue (lo retoma si ya estaba tomado)")
    run.add_argument("--wait", action="store_true", help="espera a que el worker termine")
    run.add_argument("--json", action="store_true", help="imprime la corrida en JSON")
    sub.add_parser("tick", help="revisa los workers y dispara los horarios (para el timer)")
    sub.add_parser("install-timer", help="instala y activa el timer de systemd del usuario")
    sub.add_parser("uninstall-timer", help="desactiva y borra el timer de systemd")
    return p


def main(argv: list[str] | None = None, ext: Ext | None = None,
         now: Callable[[], datetime] = _now) -> int:
    args = build_parser().parse_args(argv)
    ext = ext or Ext()
    if args.cmd == "ls":
        return cmd_ls(args, now())
    if args.cmd == "show":
        return cmd_show(args, now())
    if args.cmd == "run":
        return cmd_run(args, ext, now)
    if args.cmd == "install-timer":
        return cmd_install_timer(ext)
    if args.cmd == "uninstall-timer":
        return cmd_uninstall_timer(ext)
    return cmd_tick(ext, now)
