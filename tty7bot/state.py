"""Estado por bot, registro y bloqueo del tick."""
import fcntl
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

from tty7bot.botdef import state_dir

ACTIVE = ("trabajando", "pregunta")


class LockBusy(Exception):
    """Otro proceso tiene el bloqueo del tick."""


class TickLock:
    """Bloqueo exclusivo con flock sobre state_dir()/tick.lock."""

    def __init__(self, blocking: bool = False):
        self.blocking = blocking
        self._fd: int | None = None

    def __enter__(self) -> "TickLock":
        state_dir().mkdir(parents=True, exist_ok=True)
        fd = os.open(state_dir() / "tick.lock", os.O_RDWR | os.O_CREAT, 0o600)
        flags = fcntl.LOCK_EX | (0 if self.blocking else fcntl.LOCK_NB)
        try:
            fcntl.flock(fd, flags)
        except BlockingIOError:
            os.close(fd)
            raise LockBusy("otro tick tiene el bloqueo") from None
        self._fd = fd
        return self

    def __exit__(self, *exc) -> None:
        if self._fd is not None:
            os.close(self._fd)  # cerrar el descriptor libera el flock
            self._fd = None


def _path(bot: str, ext: str) -> Path:
    return state_dir() / f"{bot}.{ext}"


def load(bot: str) -> dict:
    try:
        return json.loads(_path(bot, "json").read_text())
    except FileNotFoundError:
        return {"last_fire": None, "taken": {}, "runs": {}}


def save(bot: str, data: dict) -> None:
    """Escritura atómica: archivo temporal y os.replace."""
    state_dir().mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=state_dir(), prefix=f"{bot}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, _path(bot, "json"))
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def log(bot: str, msg: str) -> None:
    state_dir().mkdir(parents=True, exist_ok=True)
    with open(_path(bot, "log"), "a") as f:
        f.write(f"{datetime.now().astimezone().isoformat(timespec='seconds')} {msg}\n")


def active_count(bot: str | None = None) -> int:
    if bot is not None:
        names = [bot]
    else:
        d = state_dir()
        names = [p.stem for p in d.glob("*.json")] if d.is_dir() else []
    return sum(1 for n in names for r in load(n)["runs"].values()
               if r.get("status") in ACTIVE)
