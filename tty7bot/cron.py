"""Horarios cron de 5 campos, en hora local sin zona (datetime ingenuo)."""
from dataclasses import dataclass
from datetime import datetime, timedelta

# (mínimo, máximo) de cada campo: minuto, hora, día, mes, día de la semana.
RANGES = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
NAMES = ("minuto", "hora", "día del mes", "mes", "día de la semana")


class CronError(ValueError):
    """La expresión cron no es válida."""


@dataclass(frozen=True)
class Cron:
    minutes: frozenset[int]
    hours: frozenset[int]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]
    dom_star: bool
    dow_star: bool


def _num(text: str, name: str, lo: int, hi: int) -> int:
    if not (text.isascii() and text.isdigit()):
        raise CronError(f"{name}: '{text}' no es un número")
    n = int(text)
    if not lo <= n <= hi:
        raise CronError(f"{name}: {n} fuera del rango {lo}-{hi}")
    return n


def _field(text: str, idx: int) -> frozenset[int]:
    lo, hi = RANGES[idx]
    name = NAMES[idx]
    values: set[int] = set()
    for part in text.split(","):
        base, sep, step_text = part.partition("/")
        step = 1
        if sep:
            step = _num(step_text, name, 1, hi)
        if base == "*":
            start, end = lo, hi
        elif "-" in base:
            a, _, b = base.partition("-")
            start, end = _num(a, name, lo, hi), _num(b, name, lo, hi)
            if start > end:
                raise CronError(f"{name}: rango invertido '{base}'")
        else:
            start = _num(base, name, lo, hi)
            end = hi if sep else start
        values.update(range(start, end + 1, step))
    if idx == 4:
        values = {v % 7 for v in values}
    return frozenset(values)


def parse(expr: str) -> Cron:
    parts = expr.split()
    if len(parts) != 5:
        raise CronError(f"se esperan 5 campos y hay {len(parts)}")
    f = [_field(p, i) for i, p in enumerate(parts)]
    return Cron(f[0], f[1], f[2], f[3], f[4],
                dom_star=parts[2].startswith("*"),
                dow_star=parts[4].startswith("*"))


def _day_ok(c: Cron, t: datetime) -> bool:
    if t.month not in c.months:
        return False
    dom = t.day in c.days
    dow = (t.weekday() + 1) % 7 in c.weekdays
    if not c.dom_star and not c.dow_star:
        return dom or dow
    return dom and dow


def matches(c: Cron, t: datetime) -> bool:
    return t.minute in c.minutes and t.hour in c.hours and _day_ok(c, t)


def is_due(c: Cron, last_fire: datetime, now: datetime) -> bool:
    """True si algún minuto de (last_fire, now] coincide con el horario."""
    t = last_fire.replace(second=0, microsecond=0) + timedelta(minutes=1)
    while t <= now:
        if not _day_ok(c, t):
            t = (t + timedelta(days=1)).replace(hour=0, minute=0)
        elif t.hour not in c.hours:
            t = (t + timedelta(hours=1)).replace(minute=0)
        elif t.minute not in c.minutes:
            t += timedelta(minutes=1)
        else:
            return True
    return False
