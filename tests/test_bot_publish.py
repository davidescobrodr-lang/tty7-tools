"""Tests de tty7bot.publish."""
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
from tty7bot import publish
from tty7bot.ext import ExtError

GOOD = os.path.expanduser("~/.claude-david")


def res(**kw):
    base = {"outcome": "succeeded", "summary": "hecho", "branch": "bot/b/7",
            "commit": "abc", "base": "000", "files_changed": ["a"], "dirty": False,
            "claude_config_dir": GOOD}
    base.update(kw)
    return base


class PlanTest(unittest.TestCase):
    def test_table(self):
        for aut, steps_iss, steps_free in [
                ("comment", ["comment"], []),
                ("branch", ["comment"], []),
                ("push", ["push", "comment"], ["push"]),
                ("pr", ["push", "pr", "comment"], ["push", "pr"])]:
            bot = make_bot(autonomy=aut)
            with self.subTest(aut=aut):
                self.assertEqual(publish.plan_steps(bot, {"issue": 7}, res(), True), steps_iss)
                self.assertEqual(publish.plan_steps(bot, {"issue": None}, res(), True), steps_free)
                # sin commits: solo comentario
                self.assertEqual(publish.plan_steps(bot, {"issue": 7}, res(), False), ["comment"])
                self.assertEqual(publish.plan_steps(bot, {"issue": None}, res(), False), [])
                # fallo o sin resultado
                self.assertEqual(publish.plan_steps(bot, {"issue": 7}, res(outcome="failed"), True), ["comment"])
                self.assertEqual(publish.plan_steps(bot, {"issue": 7}, None, True), ["comment"])
                self.assertEqual(publish.plan_steps(bot, {"issue": None}, None, True), [])


class FinishTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.tmp)]))
        p = unittest.mock.patch.dict(os.environ, {"TTY7_BOTS_STATE": str(self.tmp / "state")})
        p.start()
        self.addCleanup(p.stop)
        self.wt = self.tmp / "wt"
        self.tareas = self.wt / ".tty7-tareas"
        self.tareas.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.wt)], check=True)
        g = ["git", "-C", str(self.wt), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(g + ["commit", "-q", "--allow-empty", "-m", "base"], check=True)
        self.base = subprocess.run(g + ["rev-parse", "HEAD"], capture_output=True,
                                   text=True, check=True).stdout.strip()
        (self.tareas / "base").write_text(self.base + "\n")
        self.g = g
        self.run_ = {"run_id": "r1", "issue": 7, "task": None, "branch": "bot/b/7",
                     "worktree": str(self.wt), "pane": 5, "status": "trabajando",
                     "published": [], "publish_tries": 0, "note": None, "base_branch": "main"}

    def commit(self):
        subprocess.run(self.g + ["commit", "-q", "--allow-empty", "-m", "x"], check=True)

    def write(self, **kw):
        (self.tareas / "resultado.json").write_text(json.dumps(res(**{"base": self.base, **kw})))

    def ext(self, extra=()):
        count = subprocess.run(self.g + ["rev-list", "--count", f"{self.base}..HEAD"],
                               capture_output=True, text=True, check=True).stdout
        return FakeExt(list(extra) + [
            (["git", "-C", str(self.wt), "rev-list"], count),
            (["git", "-C", str(self.wt), "push"], ""),
            (["gh", "issue", "view"], json.dumps({"title": "Titulo"})),
            (["gh", "pr", "create"], "https://github.com/o/r/pull/9\n"),
            (["gh", "issue", "comment"], ""), (["tty7-run"], ""), (["tty7"], ""),
            (["tty7-trust"], "")])

    def heads(self, ext):
        return [c[:3] for c in ext.calls]

    def test_comment_never_pushes(self):
        self.commit()
        self.write()
        ext = self.ext()
        publish.finish(make_bot(autonomy="comment"), self.run_, ext, "result")
        self.assertFalse(any("push" in c for c in ext.calls))
        self.assertFalse(any(c[:3] == ["gh", "pr", "create"] for c in ext.calls))
        self.assertEqual([c for c in ext.calls if c[:3] == ["gh", "issue", "comment"]].__len__(), 1)
        self.assertEqual(self.run_["status"], "terminada")

    def test_comment_does_not_name_a_deleted_branch(self):
        self.write()
        ext = self.ext()
        publish.finish(make_bot(autonomy="comment"), self.run_, ext, "result")
        com = next(c for c in ext.calls if c[:3] == ["gh", "issue", "comment"])
        self.assertNotIn("Rama", com[com.index("--body") + 1])

    def test_branch_autonomy_names_the_local_branch(self):
        self.commit()
        self.write()
        ext = self.ext()
        publish.finish(make_bot(autonomy="branch"), self.run_, ext, "result")
        com = next(c for c in ext.calls if c[:3] == ["gh", "issue", "comment"])
        self.assertIn("bot/b/7", com[com.index("--body") + 1])

    def test_cleanup_closes_the_tab(self):
        self.write()
        self.run_["tab"] = "tab-1"
        ext = self.ext()
        publish.finish(make_bot(autonomy="comment"), self.run_, ext, "result")
        self.assertIn(["tty7", "tab", "close", "tab-1"], ext.calls)

    def test_pr_flow(self):
        self.commit()
        self.write()
        ext = self.ext()
        publish.finish(make_bot(autonomy="pr", repo=self.tmp), self.run_, ext, "result")
        kinds = [c[0] + (c[3] if c[0] == "git" else c[1] + c[2] if c[0] == "gh" else "")
                 for c in ext.calls]
        order = [k for k in kinds if k in ("gitpush", "ghprcreate", "ghissuecomment")]
        self.assertEqual(order, ["gitpush", "ghprcreate", "ghissuecomment"])
        pr = next(c for c in ext.calls if c[:3] == ["gh", "pr", "create"])
        self.assertIn("--draft", pr)
        self.assertIn("Closes #7", pr[pr.index("--body") + 1])
        self.assertEqual(pr[pr.index("--title") + 1], "Titulo")
        self.assertEqual(pr[pr.index("--base") + 1], "main")
        com = next(c for c in ext.calls if c[:3] == ["gh", "issue", "comment"])
        self.assertIn("https://github.com/o/r/pull/9", com[com.index("--body") + 1])
        self.assertEqual(self.run_["published"], ["push", "pr", "comment"])
        self.assertIn(["tty7", "worktree", "rm", "bot-b-7", "--repo", str(self.tmp), "--close-panes", "--force"], ext.calls)
        self.assertIn(["tty7-trust", "--remove", str(self.wt)], ext.calls)
        sets = [c for c in ext.calls if c[:2] == ["tty7-run", "set"]]
        self.assertEqual(sets[-1][sets[-1].index("--status") + 1], "cerrada")
        self.assertEqual(sets[0][sets[0].index("--status") + 1], "terminada")

    def test_free_task_no_closes_and_title(self):
        self.commit()
        self.write()
        self.run_.update(issue=None, task="limpiar x")
        ext = self.ext()
        publish.finish(make_bot(autonomy="pr", repo=self.tmp), self.run_, ext, "result")
        pr = next(c for c in ext.calls if c[:3] == ["gh", "pr", "create"])
        self.assertNotIn("Closes", pr[pr.index("--body") + 1])
        self.assertEqual(pr[pr.index("--title") + 1], "limpiar x")
        self.assertFalse(any(c[:3] == ["gh", "issue", "comment"] for c in ext.calls))

    def test_wrong_account(self):
        self.commit()
        self.write(claude_config_dir="/home/x/.claude")
        ext = self.ext()
        publish.finish(make_bot(autonomy="pr"), self.run_, ext, "result")
        self.assertFalse(any(c[0] in ("gh", "git") for c in ext.calls))
        self.assertEqual(self.run_["status"], "fallida")
        self.assertEqual(self.run_["note"], "cuenta incorrecta")
        self.assertTrue(ext.notices)

    def test_retry_and_give_up(self):
        self.commit()
        self.write()
        bot = make_bot(autonomy="pr", repo=self.tmp)
        ext = self.ext([(["gh", "pr", "create"], ExtError(["gh"], 1, "boom"))])
        publish.finish(bot, self.run_, ext, "result")
        self.assertEqual(self.run_["published"], ["push"])
        self.assertEqual(self.run_["publish_tries"], 1)
        self.assertEqual(self.run_["status"], "trabajando")
        # segundo intento correcto: sin segundo push
        ext2 = self.ext()
        publish.finish(bot, self.run_, ext2, "result")
        self.assertFalse(any(c[:4] == ["git", "-C", str(self.wt), "push"] for c in ext2.calls))
        self.assertEqual(self.run_["published"], ["push", "pr", "comment"])
        # tres fallos
        self.run_.update(published=[], publish_tries=0, status="trabajando")
        ext3 = self.ext([(["gh", "pr", "create"], ExtError(["gh"], 1, "boom"))])
        for _ in range(3):
            publish.finish(bot, self.run_, ext3, "result")
        self.assertEqual(self.run_["status"], "fallida")
        self.assertEqual(self.run_["publish_tries"], 3)
        self.assertTrue(ext3.notices)

    def test_dirty_is_noted(self):
        self.commit()
        self.write(dirty=True)
        ext = self.ext()
        publish.finish(make_bot(autonomy="pr", repo=self.tmp), self.run_, ext, "result")
        com = next(c for c in ext.calls if c[:3] == ["gh", "issue", "comment"])
        self.assertIn("sin commit", com[com.index("--body") + 1])
        self.assertIn("sin commit", self.run_["note"])

    def test_dirty_not_noted_with_comment(self):
        self.write(dirty=True)
        ext = self.ext()
        publish.finish(make_bot(autonomy="comment"), self.run_, ext, "result")
        com = next(c for c in ext.calls if c[:3] == ["gh", "issue", "comment"])
        self.assertNotIn("sin commit", com[com.index("--body") + 1])
        self.assertNotIn("sin commit", self.run_["note"] or "")

    def test_worker_base_not_passed_to_git(self):
        self.commit()
        (self.tareas / "base").unlink()
        self.write(base="--all")
        ext = self.ext()
        publish.finish(make_bot(autonomy="pr", repo=self.tmp), self.run_, ext, "result")
        self.assertFalse(any("--all..HEAD" in a for c in ext.calls for a in c))
        self.assertFalse(any(c[0] == "git" and "rev-list" in c for c in ext.calls))
        self.assertFalse(any("push" in c for c in ext.calls))

    def test_own_base_file_wins(self):
        self.commit()
        self.write(base="deadbeef")
        ext = self.ext()
        publish.finish(make_bot(autonomy="pr", repo=self.tmp), self.run_, ext, "result")
        rl = next(c for c in ext.calls if "rev-list" in c)
        self.assertEqual(rl[-1], f"{self.base}..HEAD")

    def test_second_finish_is_noop(self):
        self.commit()
        self.write()
        bot = make_bot(autonomy="pr", repo=self.tmp)
        publish.finish(bot, self.run_, self.ext(), "result")
        ext2 = self.ext()
        publish.finish(bot, self.run_, ext2, "result")
        self.assertEqual(ext2.calls, [])
        self.assertEqual(ext2.notices, [])

    def test_timeout_keeps_pane(self):
        self.commit()
        ext = self.ext()
        publish.finish(make_bot(autonomy="pr", repo=self.tmp), self.run_, ext, "timeout")
        self.assertFalse(any("push" in c for c in ext.calls))
        com = next(c for c in ext.calls if c[:3] == ["gh", "issue", "comment"])
        self.assertIn("tiempo", com[com.index("--body") + 1])
        self.assertEqual(self.run_["status"], "fallida")
        self.assertFalse(any(c[:3] == ["tty7", "worktree", "rm"] for c in ext.calls))

    def test_failed_outcome_comments_only(self):
        self.commit()
        self.write(outcome="failed")
        ext = self.ext()
        publish.finish(make_bot(autonomy="pr", repo=self.tmp), self.run_, ext, "result")
        self.assertFalse(any("push" in c for c in ext.calls))
        self.assertEqual(self.run_["status"], "fallida")


if __name__ == "__main__":
    unittest.main()
