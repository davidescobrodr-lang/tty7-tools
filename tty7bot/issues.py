"""Selección de issues para un bot."""
import re

from tty7bot.botdef import BotDef
from tty7bot.ext import Ext

_FIELDS = "number,title,body,url"
_URL = re.compile(r"(?:github\.com[:/])([^/\s]+/[^/\s]+?)(?:\.git)?/?$")


def github_repo(bot: BotDef, ext: Ext) -> str:
    """owner/repo de GitHub: de la definición o del remoto origin."""
    if bot.github:
        return bot.github
    url = ext.run(["git", "-C", str(bot.repo), "remote", "get-url", "origin"]).strip()
    m = _URL.search(url)
    if not m:
        raise ValueError(f"no se pudo deducir el repo de GitHub desde {url!r}")
    return m.group(1)


def next_issues(bot: BotDef, data: dict, ext: Ext, limit: int) -> list[dict]:
    if bot.issues is None:
        return []
    repo = github_repo(bot, ext)
    found = ext.json(["gh", "issue", "list", "-R", repo, "--search", bot.issues,
                      "--state", "open", "--json", _FIELDS, "--limit", "100"])
    out = ext.run(["git", "-C", str(bot.repo), "ls-remote", "--heads", "origin",
                   f"bot/{bot.name}/*"])
    prefix = f"refs/heads/bot/{bot.name}/"
    branched = {ref[len(prefix):] for line in out.splitlines()
                if (ref := line.split("\t")[-1].strip()).startswith(prefix)}
    taken = data.get("taken", {})
    free = [i for i in sorted(found, key=lambda i: i["number"])
            if str(i["number"]) not in taken and str(i["number"]) not in branched]
    return free[:limit]


def get_issue(bot: BotDef, n: int, ext: Ext) -> dict:
    return ext.json(["gh", "issue", "view", str(n), "-R", github_repo(bot, ext),
                     "--json", _FIELDS])
