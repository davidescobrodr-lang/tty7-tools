"""Definiciones de bots: archivos Markdown con front matter TOML."""
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from tty7bot import cron

AUTONOMY = ("comment", "branch", "push", "pr")
# bypassPermissions queda fuera: un bot nunca salta los permisos.
PERMISSION_MODES = ("default", "acceptEdits", "plan", "dontAsk", "auto")
NAME_RE = re.compile(r"^[a-z0-9-]+$")
KEYS = {
    "repo", "github", "schedule", "issues", "autonomy", "max_workers",
    "base", "permission_mode", "allowed_tools", "timeout_hours",
}


class BotError(Exception):
    """La definición de un bot no es válida."""


@dataclass(frozen=True)
class BotDef:
    name: str
    path: Path
    repo: Path
    github: str | None
    schedule: str | None
    issues: str | None
    autonomy: str
    max_workers: int
    base: str | None
    permission_mode: str | None
    allowed_tools: tuple[str, ...]
    timeout_hours: float
    body: str


def bots_dir() -> Path:
    env = os.environ.get("TTY7_BOTS_DIR")
    return Path(env) if env else Path.home() / ".config" / "tty7-bots"


def state_dir() -> Path:
    env = os.environ.get("TTY7_BOTS_STATE")
    return Path(env) if env else Path.home() / ".local" / "state" / "tty7-bots"


def _split(text: str) -> tuple[str, str]:
    lines = text.splitlines()
    if not lines or lines[0] != "+++":
        raise BotError("falta el front matter: el archivo debe empezar con una línea +++")
    for i in range(1, len(lines)):
        if lines[i] == "+++":
            return "\n".join(lines[1:i]), "\n".join(lines[i + 1:])
    raise BotError("front matter sin cerrar: falta la segunda línea +++")


def _opt_str(data: dict, key: str) -> str | None:
    value = data.get(key)
    if value is not None and not isinstance(value, str):
        raise BotError(f"{key} debe ser texto")
    return value


def load_bot(path: Path) -> BotDef:
    name = path.stem
    if not NAME_RE.match(name):
        raise BotError(f"nombre inválido '{name}': usa solo a-z, 0-9 y guiones")
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as e:
        raise BotError(f"el archivo no es UTF-8 válido: {e}") from e
    except OSError as e:
        raise BotError(f"no se pudo leer el archivo: {e}") from e
    front, body = _split(text)
    try:
        data = tomllib.loads(front)
    except tomllib.TOMLDecodeError as e:
        raise BotError(f"TOML inválido en el front matter: {e}") from e

    unknown = sorted(set(data) - KEYS)
    if unknown:
        raise BotError("clave desconocida: " + ", ".join(unknown))

    repo_raw = data.get("repo")
    if repo_raw is None:
        raise BotError("falta la clave obligatoria repo")
    if not isinstance(repo_raw, str) or not repo_raw:
        raise BotError("repo debe ser una ruta (texto)")
    repo = Path(repo_raw).expanduser()
    if not repo.is_dir():
        raise BotError(f"repo no existe o no es un directorio: {repo}")
    if not (repo / ".git").exists():
        raise BotError(f"repo no es un repositorio git: {repo}")

    autonomy = data.get("autonomy", "comment")
    if autonomy not in AUTONOMY:
        raise BotError(f"autonomy debe ser una de: {', '.join(AUTONOMY)}")

    max_workers = data.get("max_workers", 1)
    if isinstance(max_workers, bool) or not isinstance(max_workers, int) or max_workers < 1:
        raise BotError("max_workers debe ser un entero >= 1")

    timeout = data.get("timeout_hours", 4)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise BotError("timeout_hours debe ser un número > 0")

    tools = data.get("allowed_tools", [])
    if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools):
        raise BotError("allowed_tools debe ser una lista de textos")

    permission_mode = _opt_str(data, "permission_mode")
    if permission_mode is not None and permission_mode not in PERMISSION_MODES:
        raise BotError(f"permission_mode '{permission_mode}' no permitido: usa uno de "
                       + ", ".join(PERMISSION_MODES))

    schedule = _opt_str(data, "schedule")
    if schedule is not None:
        try:
            cron.parse(schedule)
        except cron.CronError as e:
            raise BotError(f"schedule inválido: {e}") from e

    return BotDef(
        name=name,
        path=path,
        repo=repo,
        github=_opt_str(data, "github"),
        schedule=schedule,
        issues=_opt_str(data, "issues"),
        autonomy=autonomy,
        max_workers=max_workers,
        base=_opt_str(data, "base"),
        permission_mode=permission_mode,
        allowed_tools=tuple(tools),
        timeout_hours=timeout,
        body=body.strip(),
    )


def load_all(bots_dir: Path) -> list[BotDef | tuple[str, str]]:
    """Carga todos los *.md; un bot inválido se devuelve como (nombre, error)."""
    if not bots_dir.is_dir():
        return []
    result: list[BotDef | tuple[str, str]] = []
    for path in sorted(bots_dir.glob("*.md")):
        try:
            result.append(load_bot(path))
        except Exception as e:  # cualquier fallo marca solo este bot como inválido
            result.append((path.stem, str(e)))
    return result
