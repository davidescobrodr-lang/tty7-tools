"""Comandos externos (git, gh, notify-send) tras una interfaz sustituible en tests."""
import json
import subprocess
from pathlib import Path
from typing import Any

from tty7bot import state


class ExtError(Exception):
    """Un comando externo falló o agotó el tiempo."""

    def __init__(self, argv: list[str], code: int | None, stderr: str):
        self.argv = argv
        self.code = code
        self.stderr = stderr
        super().__init__(f"{' '.join(argv)} -> código {code}: {stderr.strip()}")


class Ext:
    def run(self, argv: list[str], *, cwd: Path | None = None,
            input: str | None = None, timeout: float = 60) -> str:
        """Ejecuta sin shell y devuelve stdout."""
        try:
            p = subprocess.run(argv, cwd=cwd, input=input, capture_output=True,
                               text=True, timeout=timeout)
        except subprocess.TimeoutExpired as e:
            err = e.stderr.decode(errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
            raise ExtError(list(argv), None, err or "tiempo agotado") from None
        except OSError as e:
            raise ExtError(list(argv), None, str(e)) from None
        if p.returncode != 0:
            raise ExtError(list(argv), p.returncode, p.stderr)
        return p.stdout

    def json(self, argv: list[str], **kw) -> Any:
        return json.loads(self.run(argv, **kw))

    def notify(self, bot: str, text: str) -> None:
        """Aviso de escritorio. Nunca lanza: un fallo solo se registra."""
        try:
            self.run(["notify-send", f"tty7-bot: {bot}", text])
        except (ExtError, FileNotFoundError, OSError) as e:
            try:
                state.log(bot, f"notify falló: {e} ({text})")
            except OSError:
                pass
