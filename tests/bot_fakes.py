"""Dobles de prueba para tty7bot (usados por los tests de los bots)."""
import helpers  # noqa: F401  (ajusta sys.path)
from tty7bot.ext import Ext


class FakeExt(Ext):
    """Ext sin procesos reales.

    responses: lista de (prefijo_argv, respuesta). Gana la primera que coincide
    por prefijo y se reutiliza. Si la respuesta es una Exception, se lanza.
    """

    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.calls: list[list[str]] = []
        self.notices: list[tuple[str, str]] = []

    def run(self, argv, *, cwd=None, input=None, timeout=60):
        argv = list(argv)
        self.calls.append(argv)
        for prefix, resp in self.responses:
            if argv[:len(prefix)] == list(prefix):
                if isinstance(resp, Exception):
                    raise resp
                return resp
        raise AssertionError(f"argv sin respuesta en FakeExt: {argv}")

    def notify(self, bot, text):
        self.notices.append((bot, text))
