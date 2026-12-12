"""Tests de tty7bot.ext y tty7bot.issues."""
import json
import unittest
from pathlib import Path

import helpers  # noqa: F401
from bot_fakes import FakeExt
from tty7bot.botdef import BotDef
from tty7bot.ext import Ext, ExtError
from tty7bot import issues


def make_bot(**kw):
    base = dict(name="b", path=Path("/x/b.md"), repo=Path("/repo"), github="o/r",
                schedule=None, issues="label:bot", autonomy="pr", max_workers=1,
                base=None, permission_mode=None, allowed_tools=(), timeout_hours=1.0,
                body="")
    base.update(kw)
    return BotDef(**base)


def gh_list(nums):
    return json.dumps([{"number": n, "title": f"t{n}", "body": "", "url": f"u{n}"} for n in nums])


class ExtTest(unittest.TestCase):
    def test_run_returns_stdout(self):
        self.assertEqual(Ext().run(["echo", "hola"]), "hola\n")

    def test_run_nonzero_raises(self):
        with self.assertRaises(ExtError) as cm:
            Ext().run(["sh", "-c", "echo mal >&2; exit 3"])
        self.assertEqual(cm.exception.code, 3)
        self.assertIn("mal", cm.exception.stderr)
        self.assertEqual(cm.exception.argv[0], "sh")

    def test_run_timeout_raises(self):
        with self.assertRaises(ExtError):
            Ext().run(["sleep", "5"], timeout=0.2)

    def test_json(self):
        self.assertEqual(Ext().json(["echo", '{"a": 1}']), {"a": 1})

    def test_notify_never_raises(self):
        Ext().notify("zz-nobot", "x")  # sin notify-send o con fallo: no lanza


class GithubRepoTest(unittest.TestCase):
    def test_bot_github(self):
        ext = FakeExt()
        self.assertEqual(issues.github_repo(make_bot(), ext), "o/r")
        self.assertEqual(ext.calls, [])

    def test_https_and_ssh(self):
        for url in ("https://github.com/o/r.git", "https://github.com/o/r",
                    "git@github.com:o/r.git", "git@github.com:o/r\n"):
            ext = FakeExt([(["git", "-C", "/repo", "remote", "get-url", "origin"], url + "\n")])
            self.assertEqual(issues.github_repo(make_bot(github=None), ext), "o/r")

    def test_unparsable(self):
        ext = FakeExt([(["git"], "https://gitlab.com/o/r\n")])
        with self.assertRaises(ValueError):
            issues.github_repo(make_bot(github=None), ext)


class NextIssuesTest(unittest.TestCase):
    def ext(self, nums, remote=""):
        return FakeExt([(["gh", "issue", "list"], gh_list(nums)),
                        (["git", "-C", "/repo", "ls-remote"], remote)])

    def test_order_limit_and_command(self):
        ext = self.ext([5, 2, 9])
        got = issues.next_issues(make_bot(), {"taken": {}}, ext, 2)
        self.assertEqual([i["number"] for i in got], [2, 5])
        self.assertEqual(ext.calls[0], [
            "gh", "issue", "list", "-R", "o/r", "--search", "label:bot", "--state", "open",
            "--json", "number,title,body,url", "--limit", "100"])

    def test_skips_taken(self):
        got = issues.next_issues(make_bot(), {"taken": {"2": "r1"}}, self.ext([2, 3]), 5)
        self.assertEqual([i["number"] for i in got], [3])

    def test_skips_remote_branches(self):
        remote = "abc\trefs/heads/bot/b/3\ndef\trefs/heads/bot/b/10\n"
        ext = self.ext([3, 4, 10], remote)
        got = issues.next_issues(make_bot(), {"taken": {}}, ext, 5)
        self.assertEqual([i["number"] for i in got], [4])
        self.assertIn(["git", "-C", "/repo", "ls-remote", "--heads", "origin", "bot/b/*"],
                      ext.calls)

    def test_no_issues_query(self):
        ext = FakeExt()
        self.assertEqual(issues.next_issues(make_bot(issues=None), {"taken": {}}, ext, 3), [])
        self.assertEqual(ext.calls, [])

    def test_get_issue(self):
        ext = FakeExt([(["gh", "issue", "view"], json.dumps({"number": 7}))])
        self.assertEqual(issues.get_issue(make_bot(), 7, ext), {"number": 7})
        self.assertEqual(ext.calls[0], ["gh", "issue", "view", "7", "-R", "o/r",
                                        "--json", "number,title,body,url"])


if __name__ == "__main__":
    unittest.main()
