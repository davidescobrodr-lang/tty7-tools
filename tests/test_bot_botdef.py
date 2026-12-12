"""Tests de tty7bot.botdef: definiciones de bots."""
import os
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import helpers  # noqa: F401  (ajusta sys.path)
from tty7bot import botdef
from tty7bot.botdef import BotDef, BotError


class BotDefTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.bots = self.tmp / "bots"
        self.bots.mkdir()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)

    def write(self, name, front, body="Hola\n"):
        path = self.bots / name
        path.write_text(f"+++\n{front}\n+++\n{body}")
        return path

    def test_full_definition(self):
        path = self.write("fix-bugs.md", f'''repo = "{self.repo}"
github = "dtmen/tty7"
schedule = "0 3 * * *"
issues = "label:bug"
autonomy = "pr"
max_workers = 3
base = "main"
permission_mode = "acceptEdits"
allowed_tools = ["Bash", "Read"]
timeout_hours = 2.5''', "\n  Cuerpo del bot  \n\n")
        b = botdef.load_bot(path)
        self.assertIsInstance(b, BotDef)
        self.assertEqual(b.name, "fix-bugs")
        self.assertEqual(b.path, path)
        self.assertEqual(b.repo, self.repo)
        self.assertEqual(b.github, "dtmen/tty7")
        self.assertEqual(b.schedule, "0 3 * * *")
        self.assertEqual(b.issues, "label:bug")
        self.assertEqual(b.autonomy, "pr")
        self.assertEqual(b.max_workers, 3)
        self.assertEqual(b.base, "main")
        self.assertEqual(b.permission_mode, "acceptEdits")
        self.assertEqual(b.allowed_tools, ("Bash", "Read"))
        self.assertEqual(b.timeout_hours, 2.5)
        self.assertEqual(b.body, "Cuerpo del bot")

    def test_tilde_expanded(self):
        home = self.tmp / "home"
        (home / "r").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(home / "r")], check=True)
        old = os.environ.get("HOME")
        os.environ["HOME"] = str(home)
        try:
            b = botdef.load_bot(self.write("a.md", 'repo = "~/r"'))
        finally:
            if old is None:
                del os.environ["HOME"]
            else:
                os.environ["HOME"] = old
        self.assertEqual(b.repo, home / "r")

    def test_defaults(self):
        b = botdef.load_bot(self.write("a.md", f'repo = "{self.repo}"'))
        self.assertEqual(b.autonomy, "comment")
        self.assertEqual(b.max_workers, 1)
        self.assertEqual(b.timeout_hours, 4)
        self.assertEqual(b.allowed_tools, ())
        for f in ("github", "schedule", "issues", "base", "permission_mode"):
            self.assertIsNone(getattr(b, f))

    def test_unknown_key_is_invalid(self):
        p = self.write("a.md", f'repo = "{self.repo}"\ncolour = "red"')
        with self.assertRaisesRegex(BotError, "colour"):
            botdef.load_bot(p)

    def test_missing_repo(self):
        with self.assertRaisesRegex(BotError, "repo"):
            botdef.load_bot(self.write("a.md", 'github = "x/y"'))

    def test_bad_autonomy(self):
        p = self.write("a.md", f'repo = "{self.repo}"\nautonomy = "yolo"')
        with self.assertRaisesRegex(BotError, "autonomy"):
            botdef.load_bot(p)

    def test_bad_max_workers(self):
        for v in ("0", '"2"', "true", "1.5"):
            p = self.write("a.md", f'repo = "{self.repo}"\nmax_workers = {v}')
            with self.assertRaisesRegex(BotError, "max_workers"):
                botdef.load_bot(p)

    def test_bad_timeout_and_types(self):
        for line in ("timeout_hours = 0", 'timeout_hours = "1"',
                     "timeout_hours = true", "schedule = 5",
                     "allowed_tools = [1]", 'allowed_tools = "Bash"'):
            p = self.write("a.md", f'repo = "{self.repo}"\n{line}')
            with self.assertRaises(BotError, msg=line):
                botdef.load_bot(p)

    def test_bad_cron(self):
        for value in ('"* * *"', '"61 * * * *"', '""'):
            p = self.write("a.md", f'repo = "{self.repo}"\nschedule = {value}')
            with self.assertRaisesRegex(BotError, "schedule", msg=value):
                botdef.load_bot(p)

    def test_repo_not_git(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        with self.assertRaisesRegex(BotError, "git"):
            botdef.load_bot(self.write("a.md", f'repo = "{plain}"'))

    def test_repo_missing_dir(self):
        with self.assertRaisesRegex(BotError, "repo"):
            botdef.load_bot(self.write("a.md", f'repo = "{self.tmp}/nope"'))

    def test_missing_front_matter(self):
        p = self.bots / "a.md"
        p.write_text("solo texto\n")
        with self.assertRaisesRegex(BotError, "front matter"):
            botdef.load_bot(p)

    def test_unclosed_front_matter(self):
        p = self.bots / "a.md"
        p.write_text(f'+++\nrepo = "{self.repo}"\n')
        with self.assertRaisesRegex(BotError, "front matter"):
            botdef.load_bot(p)

    def test_bad_toml(self):
        with self.assertRaisesRegex(BotError, "TOML"):
            botdef.load_bot(self.write("a.md", "repo = = ="))

    def test_bad_name(self):
        p = self.write("Bug_Fix.md", f'repo = "{self.repo}"')
        with self.assertRaisesRegex(BotError, "nombre"):
            botdef.load_bot(p)

    def test_load_all_keeps_going(self):
        self.write("zeta.md", f'repo = "{self.repo}"')
        self.write("broken.md", 'repo = "/no/existe"')
        (self.bots / "notas.txt").write_text("ignorar")
        res = botdef.load_all(self.bots)
        self.assertEqual(len(res), 2)
        self.assertIsInstance(res[0], tuple)
        self.assertEqual(res[0][0], "broken")
        self.assertIsInstance(res[0][1], str)
        self.assertIsInstance(res[1], BotDef)
        self.assertEqual(res[1].name, "zeta")

    def test_non_utf8_file_does_not_crash(self):
        self.write("zeta.md", f'repo = "{self.repo}"')
        (self.bots / "feo.md").write_bytes(b"\xff")
        with self.assertRaisesRegex(BotError, "UTF-8"):
            botdef.load_bot(self.bots / "feo.md")
        res = botdef.load_all(self.bots)
        self.assertEqual([r[0] if isinstance(r, tuple) else r.name for r in res],
                         ["feo", "zeta"])
        self.assertIsInstance(res[0], tuple)
        self.assertIsInstance(res[1], BotDef)

    def test_permission_mode_allowed_values(self):
        for mode in ("default", "acceptEdits", "plan", "dontAsk", "auto"):
            p = self.write("pm.md", f'repo = "{self.repo}"\npermission_mode = "{mode}"')
            self.assertEqual(botdef.load_bot(p).permission_mode, mode)

    def test_permission_mode_rejects_others(self):
        for mode in ("bypassPermissions", "yolo"):
            p = self.write("pm.md", f'repo = "{self.repo}"\npermission_mode = "{mode}"')
            with self.assertRaisesRegex(BotError, mode):
                botdef.load_bot(p)

    def test_superscript_digit_schedule_is_invalid_bot(self):
        self.write("zeta.md", f'repo = "{self.repo}"')
        self.write("sup.md", f'repo = "{self.repo}"\nschedule = "² * * * *"')
        res = botdef.load_all(self.bots)
        self.assertEqual(res[0][0], "sup")
        self.assertIn("schedule", res[0][1])
        self.assertIsInstance(res[1], BotDef)

    def test_load_all_catches_any_exception(self):
        self.write("zeta.md", f'repo = "{self.repo}"')
        self.write("alfa.md", f'repo = "{self.repo}"')
        real = botdef.load_bot

        def fake(path):
            if path.stem == "alfa":
                raise RuntimeError("inesperado")
            return real(path)

        with unittest.mock.patch.object(botdef, "load_bot", fake):
            res = botdef.load_all(self.bots)
        self.assertEqual(res[0], ("alfa", "inesperado"))
        self.assertIsInstance(res[1], BotDef)

    def test_load_all_missing_dir(self):
        self.assertEqual(botdef.load_all(self.tmp / "nada"), [])

    def test_dirs_from_env(self):
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ["TTY7_BOTS_DIR"] = "/x/bots"
        os.environ["TTY7_BOTS_STATE"] = "/x/state"
        self.assertEqual(botdef.bots_dir(), Path("/x/bots"))
        self.assertEqual(botdef.state_dir(), Path("/x/state"))
        del os.environ["TTY7_BOTS_DIR"], os.environ["TTY7_BOTS_STATE"]
        self.assertEqual(botdef.bots_dir(), Path.home() / ".config/tty7-bots")
        self.assertEqual(botdef.state_dir(), Path.home() / ".local/state/tty7-bots")


if __name__ == "__main__":
    unittest.main()
