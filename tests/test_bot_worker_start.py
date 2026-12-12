"""Tests de tty7bot.worker (arranque de un worker)."""
import json
import os
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import helpers  # noqa: F401
from bot_fakes import FakeExt
from test_bot_issues import make_bot
from tty7bot import state, worker
from tty7bot.ext import ExtError

PROMPT = "Lee .tty7-tareas/tarea.md y cumple la tarea."
ISSUE = {"number": 7, "title": "Arreglar el login", "body": "Falla con tildes", "url": "https://gh/x/7"}


class StartTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.tmp)]))
        p = unittest.mock.patch.dict(os.environ, {"TTY7_BOTS_STATE": str(self.tmp / "state")})
        p.start()
        self.addCleanup(p.stop)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.wt = self.tmp / "wt dir"
        self.wt.mkdir()
        self.common = str(self.repo / ".git")
        self.bot = make_bot(name="deps", repo=self.repo)

    def ext(self, send=""):
        r = str(self.repo)
        return FakeExt([
            (["git", "-C", r, "fetch"], ""),
            (["git", "-C", r, "symbolic-ref"], "origin/main\n"),
            (["git", "-C", r, "rev-parse", "--verify"], ExtError(["git"], 1, "")),
            (["tty7", "ws", "ls"], json.dumps({"workspaces": [{"id": "1", "name": "bots"}]})),
            (["tty7", "worktree", "new"], json.dumps({"path": str(self.wt), "pane": 42, "tab": "tab-1"})),
            (["git", "-C", r, "rev-parse", "--git-common-dir"], self.common + "\n"),
            (["git", "-C", str(self.wt), "rev-parse"], "abc123\n"),
            (["tty7-trust"], ""),
            (["tty7-run", "new"], "run-9\n"),
            (["tty7-run", "add"], ""),
            (["tty7-run", "set"], ""),
            (["tty7", "send"], send),
            (["tty7", "worktree", "rm"], "{}"),
            (["tty7", "tab", "close"], "{}"),
        ])

    def test_start_issue_runs_steps_in_order(self):
        ext = self.ext()
        run = worker.start(self.bot, ext, issue=ISSUE)
        worker.start(self.bot, self.ext(), issue=ISSUE)
        keys = [c[:2] if c[0] != "tty7" else c[:3] for c in ext.calls]
        self.assertEqual(keys, [
            ["git", "-C"], ["git", "-C"], ["tty7", "ws", "ls"], ["git", "-C"],
            ["tty7", "worktree", "new"], ["git", "-C"], ["git", "-C"],
            ["tty7-trust", str(self.wt)], ["tty7-run", "new"], ["tty7-run", "add"],
            ["tty7-run", "set"], ["tty7", "send", "%42"],
        ])
        self.assertEqual(ext.calls[0][3:], ["fetch", "origin"])
        self.assertEqual(ext.calls[3], ["git", "-C", str(self.repo), "rev-parse", "--verify",
                                        "--quiet", "refs/heads/bot/deps/7"])
        new = ext.calls[4]
        self.assertEqual(new[3], "bot-deps-7")
        self.assertIn("bot/deps/7", new)
        self.assertEqual(new[new.index("--from") + 1], "origin/main")
        self.assertEqual(new[new.index("--ws") + 1], "bots")
        self.assertIn("--no-setup", new)
        self.assertNotIn("--agent", new)
        self.assertEqual(ext.calls[9], ["tty7-run", "add", "run-9", "deps", "--pane", "%42",
                                         "--worktree", str(self.wt), "--branch", "bot/deps/7"])
        self.assertEqual(ext.calls[10], ["tty7-run", "set", "run-9", "deps", "--status", "trabajando"])
        send = ext.calls[11]
        self.assertTrue(send[3].startswith(f"cd '{self.wt}' && claude-david"))
        self.assertEqual(send[-1], "--enter")
        tarea = (self.wt / ".tty7-tareas" / "tarea.md").read_text()
        for s in ("Arreglar el login", "https://gh/x/7", "tty7-done"):
            self.assertIn(s, tarea)
        self.assertEqual((self.wt / ".tty7-tareas" / "base").read_text().strip(), "abc123")
        exclude = (self.repo / ".git" / "info" / "exclude").read_text()
        self.assertEqual(exclude.count(".tty7-tareas/"), 1)
        data = state.load("deps")
        self.assertEqual(data["taken"]["7"], "run-9")
        self.assertEqual(data["runs"]["run-9"]["status"], "trabajando")
        self.assertEqual(data["runs"]["run-9"], run)
        self.assertEqual(run["base_branch"], "main")
        self.assertEqual(run["pane"], 42)
        self.assertEqual(run["issue"], 7)

    def test_claude_argv_comment_blocks_commit(self):
        bot = make_bot(autonomy="comment", permission_mode="acceptEdits", allowed_tools=("Read", "Bash(ls:*)"))
        self.assertEqual(worker.claude_argv(bot), [
            "claude-david", PROMPT, "--permission-mode", "acceptEdits",
            "--allowedTools", "Read", "Bash(ls:*)", "Bash(tty7-done:*)", "Bash(tty7-ask:*)",
            "--disallowedTools", "Bash(git push:*)", "Bash(gh:*)", "Bash(git commit:*)"])

    def test_claude_argv_pr(self):
        argv = worker.claude_argv(make_bot(autonomy="pr"))
        self.assertEqual(argv, [
            "claude-david", PROMPT, "--allowedTools", "Bash(tty7-done:*)", "Bash(tty7-ask:*)",
            "--disallowedTools", "Bash(git push:*)", "Bash(gh:*)"])
        self.assertEqual(argv[1], PROMPT)
        self.assertNotIn("--dangerously-skip-permissions", argv)
        self.assertNotIn("-p", argv)

    def test_delivery_tools_always_allowed_once(self):
        bot = make_bot(allowed_tools=("Bash(tty7-done:*)", "Read"))
        argv = worker.claude_argv(bot)
        self.assertEqual(argv.count("Bash(tty7-done:*)"), 1)
        self.assertEqual(argv.count("Bash(tty7-ask:*)"), 1)

    def test_start_stores_tab(self):
        run = worker.start(self.bot, self.ext(), issue=ISSUE)
        self.assertEqual(run["tab"], "tab-1")

    def test_free_task_branch_slug(self):
        ext = self.ext()
        run = worker.start(self.bot, ext, task="Actualiza las dependencias!")
        self.assertEqual(run["branch"], "bot/deps/actualiza-las-dependencias")
        self.assertEqual(state.load("deps")["taken"], {})
        self.assertIsNone(run["issue"])
        self.assertEqual(run["task"], "Actualiza las dependencias!")

    def test_failure_after_worktree_cleans_up(self):
        ext = self.ext(send=ExtError(["tty7", "send"], 1, "boom"))
        with self.assertRaises(ExtError):
            worker.start(self.bot, ext, issue=ISSUE)
        self.assertTrue(any(c[:3] == ["tty7", "worktree", "rm"] and "--close-panes" in c and "--force" in c for c in ext.calls))
        self.assertIn(["tty7-trust", "--remove", str(self.wt)], ext.calls)
        self.assertIn(["tty7", "tab", "close", "tab-1"], ext.calls)
        self.assertEqual(state.load("deps")["taken"], {})

    def test_oserror_is_wrapped_after_cleanup(self):
        ext = self.ext()
        blocker = self.tmp / "file"
        blocker.write_text("x")
        ext.responses[4] = (["tty7", "worktree", "new"], json.dumps({"path": str(blocker / "sub"), "pane": 42}))
        with self.assertRaises(ExtError) as cm:
            worker.start(self.bot, ext, issue=ISSUE)
        self.assertIsInstance(cm.exception.__cause__, OSError)
        self.assertTrue(any(c[:3] == ["tty7", "worktree", "rm"] for c in ext.calls))
        self.assertEqual(state.load("deps")["taken"], {})

    def test_existing_branch_refuses_without_deleting(self):
        ext = self.ext()
        ext.responses[2] = (["git", "-C", str(self.repo), "rev-parse", "--verify"], "abc\n")
        with self.assertRaises(ExtError) as cm:
            worker.start(self.bot, ext, issue=ISSUE)
        msg = str(cm.exception)
        self.assertIn("bot/deps/7", msg)
        self.assertIn(f"tty7 worktree rm bot-deps-7 --repo {self.repo}", msg)
        self.assertIn(f"git -C {self.repo} branch -D bot/deps/7", msg)
        self.assertFalse(any(c[:3] == ["tty7", "worktree", "new"] for c in ext.calls))
        self.assertFalse(any(c[:3] == ["tty7", "worktree", "rm"] for c in ext.calls))
        self.assertFalse(any("branch" in c and "-D" in c for c in ext.calls))
        self.assertEqual(state.load("deps")["runs"], {})

    def test_workspace_created_once(self):
        ext = FakeExt([(["tty7", "ws", "ls"], json.dumps({"workspaces": [{"id": "1", "name": "otro"}]})),
                       (["tty7", "ws", "new"], "{}")])
        worker.ensure_workspace(ext)
        self.assertIn(["tty7", "ws", "new", "bots", "--json"], ext.calls)
        ext = FakeExt([(["tty7", "ws", "ls"], json.dumps({"workspaces": [{"id": "1", "name": "bots"}]}))])
        worker.ensure_workspace(ext)
        self.assertEqual(len(ext.calls), 1)


if __name__ == "__main__":
    unittest.main()
