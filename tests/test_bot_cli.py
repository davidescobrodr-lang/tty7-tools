"""Tests de tty7bot.cli y bin/tty7-bot."""
import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
import unittest.mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

import helpers
from bot_fakes import FakeExt
from tty7bot import cli, state
from tty7bot.ext import ExtError

TZ = timezone(timedelta(hours=-3))
T0 = datetime(2026, 1, 5, 10, 0, tzinfo=TZ)


def fake_start_factory(counter):
    def fake_start(bot, ext, *, issue=None, task=None):
        counter[0] += 1
        rid = f"r{counter[0]}"
        rec = {"run_id": rid, "issue": issue["number"] if issue else None, "task": task,
               "branch": f"bot/{bot.name}/{rid}", "worktree": "/nonexistent/wt", "pane": 40 + counter[0],
               "status": "trabajando", "started": T0.isoformat(), "last_activity": T0.isoformat(),
               "agent_sig": None, "notified_question": None, "published": [], "publish_tries": 0,
               "note": None, "base_branch": "main"}
        data = state.load(bot.name)
        data["runs"][rid] = rec
        if issue:
            data["taken"][str(issue["number"])] = rid
        state.save(bot.name, data)
        return rec
    return fake_start


class CliBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.tmp)]))
        self.bots = self.tmp / "bots"
        self.bots.mkdir()
        self.env = {"TTY7_BOTS_DIR": str(self.bots), "TTY7_BOTS_STATE": str(self.tmp / "state")}
        p = unittest.mock.patch.dict(os.environ, self.env)
        p.start()
        self.addCleanup(p.stop)
        self.counter = [0]
        p = unittest.mock.patch.object(cli.worker, "start",
                                      side_effect=fake_start_factory(self.counter))
        self.start = p.start()
        self.addCleanup(p.stop)
        p = unittest.mock.patch.object(cli, "sleep", lambda s: None)
        p.start()
        self.addCleanup(p.stop)

    def make_bot(self, name, **kw):
        repo = self.tmp / f"repo-{name}"
        (repo / ".git").mkdir(parents=True, exist_ok=True)
        lines = [f'repo = "{repo}"', 'github = "o/r"']
        for k, v in kw.items():
            lines.append(f"{k} = {json.dumps(v)}")
        (self.bots / f"{name}.md").write_text("+++\n" + "\n".join(lines) + "\n+++\ncuerpo\n")

    def call(self, *argv, ext=None, now=T0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv), ext=ext or FakeExt(), now=lambda: now)
        return code, out.getvalue(), err.getvalue()

    def tty7_agents(self, panes=()):
        return ("tty7", "agents"), json.dumps({"agents": [{"pane_id": p, "state": {"status": "working"}} for p in panes]})

    def gh(self, nums):
        return [
            (["gh", "issue", "list"], json.dumps([{"number": n, "title": f"t{n}", "body": "", "url": "u"} for n in nums])),
            (["git", "-C"], ""),
        ]

    def log_text(self, name):
        p = Path(self.env["TTY7_BOTS_STATE"]) / f"{name}.log"
        return p.read_text() if p.exists() else ""


class LsShowTest(CliBase):
    def test_ls_valid_and_invalid(self):
        self.make_bot("ok", schedule="0 12 * * *")
        (self.bots / "mal.md").write_text("sin front matter")
        code, out, _ = self.call("ls")
        self.assertEqual(code, 0)
        self.assertIn("ok", out)
        self.assertIn("INVÁLIDO", out)
        code, out, _ = self.call("ls", "--json")
        rows = {r["name"]: r for r in json.loads(out)}
        self.assertTrue(rows["ok"]["valid"])
        self.assertFalse(rows["mal"]["valid"])
        self.assertTrue(rows["ok"]["next_fire"].startswith("2026-01-05T12:00"))

    def test_show(self):
        self.make_bot("ok")
        self.call("run", "ok", "haz algo")
        code, out, _ = self.call("show", "ok")
        self.assertEqual(code, 0)
        self.assertIn("r1", out)
        code, out, _ = self.call("show", "ok", "--json")
        self.assertEqual(json.loads(out)["runs"][0]["run_id"], "r1")
        self.assertEqual(self.call("show", "nada")[0], 2)


class RunTest(CliBase):
    def test_free_task_and_capacity(self):
        self.make_bot("a")
        code, out, _ = self.call("run", "a", "tarea libre")
        self.assertEqual((code, out.strip()), (0, "r1"))
        self.assertIn("r1", state.load("a")["runs"])
        code, _, err = self.call("run", "a", "otra")
        self.assertEqual(code, 3)
        self.assertIn("capacidad", err)

    def test_global_cap(self):
        for n in "abcde":
            self.make_bot(n)
        for n in "abcd":
            self.assertEqual(self.call("run", n, "x")[0], 0)
        self.assertEqual(self.call("run", "e", "x")[0], 3)

    def test_unknown_and_invalid(self):
        (self.bots / "mal.md").write_text("x")
        self.assertEqual(self.call("run", "nada", "x")[0], 2)
        self.assertEqual(self.call("run", "mal", "x")[0], 2)

    def test_issue_retakes(self):
        self.make_bot("a", max_workers=2)
        data = state.load("a")
        data["taken"]["7"] = "vieja"
        state.save("a", data)
        ext = FakeExt([(["gh", "issue", "view"], json.dumps({"number": 7, "title": "t", "body": "", "url": "u"}))])
        code, _, _ = self.call("run", "a", "--issue", "7", ext=ext)
        self.assertEqual(code, 0)
        self.assertEqual(self.start.call_args.kwargs["issue"]["number"], 7)
        self.assertEqual(state.load("a")["taken"]["7"], "r1")

    def test_no_issues(self):
        self.make_bot("a")
        code, out, _ = self.call("run", "a", ext=FakeExt(self.gh([])))
        self.assertEqual(code, 0)
        self.assertIn("no hay issues", out)

    def test_wait_exit_codes(self):
        for result, expected in (("terminada", 0), ("fallida", 1)):
            with self.subTest(result):
                self.make_bot("a")
                calls = []

                def fake_poll(bot, run, agents, ext, now):
                    calls.append(1)
                    return "working" if len(calls) < 3 else "result"

                def fake_finish(bot, run, ext, event):
                    run["status"] = result

                ext = FakeExt([self.tty7_agents((41,))])
                with unittest.mock.patch.object(cli.worker, "poll", fake_poll), \
                        unittest.mock.patch.object(cli.publish, "finish", fake_finish):
                    code, _, _ = self.call("run", "a", "x", "--wait", ext=ext)
                self.assertEqual((code, len(calls)), (expected, 3))
                self.counter[0] = 0
                subprocess.run(["rm", "-rf", self.env["TTY7_BOTS_STATE"]])


class FixRound1Test(CliBase):
    def test_run_picks_issue_inside_lock(self):
        self.make_bot("a", issues="label:bot")
        seen = {}

        def fake_next(bot, data, ext, limit):
            seen["locked"] = True
            try:
                with state.TickLock(blocking=False):
                    seen["locked"] = False
            except state.LockBusy:
                pass
            return [{"number": 5, "title": "t", "body": "", "url": "u"}]

        with unittest.mock.patch.object(cli.issues, "next_issues", fake_next):
            self.assertEqual(self.call("run", "a")[0], 0)
        self.assertTrue(seen["locked"])

    def test_published_run_without_result_not_finished(self):
        self.make_bot("a")
        self.call("run", "a", "x")
        data = state.load("a")
        data["runs"]["r1"]["published"] = ["push"]
        state.save("a", data)
        ext = FakeExt([self.tty7_agents((41,))])
        with unittest.mock.patch.object(cli.worker, "poll", return_value="working"), \
                unittest.mock.patch.object(cli.publish, "finish") as fin:
            self.call("tick", ext=ext)
        fin.assert_not_called()

    def test_published_run_with_result_calls_finish(self):
        self.make_bot("a")
        self.call("run", "a", "x")
        wt = self.tmp / "wt"
        (wt / ".tty7-tareas").mkdir(parents=True)
        (wt / ".tty7-tareas" / "resultado.json").write_text("{}")
        data = state.load("a")
        data["runs"]["r1"]["published"] = ["push"]
        data["runs"]["r1"]["worktree"] = str(wt)
        state.save("a", data)
        ext = FakeExt([self.tty7_agents((41,))])
        with unittest.mock.patch.object(cli.publish, "finish") as fin:
            self.call("tick", ext=ext)
        self.assertEqual(fin.call_args.args[3], "result")

    def test_json_wait_single_document(self):
        self.make_bot("a")

        def fake_finish(bot, run, ext, event):
            run["status"] = "terminada"

        ext = FakeExt([self.tty7_agents((41,))])
        with unittest.mock.patch.object(cli.worker, "poll", return_value="result"), \
                unittest.mock.patch.object(cli.publish, "finish", fake_finish):
            code, out, _ = self.call("run", "a", "x", "--json", "--wait", ext=ext)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["status"], "terminada")

    def test_json_no_issues(self):
        self.make_bot("a", issues="label:bot")
        code, out, _ = self.call("run", "a", "--json", ext=FakeExt(self.gh([])))
        self.assertEqual(json.loads(out), {"run_id": None, "reason": "no hay issues"})

    def test_capacity_count_error(self):
        self.make_bot("a")
        Path(self.env["TTY7_BOTS_STATE"]).mkdir(parents=True, exist_ok=True)
        (Path(self.env["TTY7_BOTS_STATE"]) / "a.json").write_text("{roto")
        code, _, err = self.call("run", "a", "x")
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", err)


class FinalFixTest(CliBase):
    VIEW = (["gh", "issue", "view"], json.dumps({"number": 7, "title": "t", "body": "", "url": "u"}))

    def test_issue_with_active_run_is_refused(self):
        self.make_bot("a", max_workers=2)
        self.assertEqual(self.call("run", "a", "--issue", "7", ext=FakeExt([self.VIEW]))[0], 0)
        before = state.load("a")
        code, _, err = self.call("run", "a", "--issue", "7", ext=FakeExt([self.VIEW]))
        self.assertEqual(code, 3)
        self.assertIn("#7", err)
        self.assertIn("r1", err)
        self.assertEqual(self.start.call_count, 1)
        self.assertEqual(state.load("a"), before)

    def test_issue_start_failure_restores_taken(self):
        self.make_bot("a")
        data = state.load("a")
        data["taken"]["7"] = "vieja"
        state.save("a", data)
        self.start.side_effect = ExtError(["tty7"], 1, "boom")
        code, _, err = self.call("run", "a", "--issue", "7", ext=FakeExt([self.VIEW]))
        self.assertEqual(code, 1)
        self.assertIn("boom", err)
        self.assertEqual(state.load("a")["taken"], {"7": "vieja"})

    def test_task_and_issue_together_rejected(self):
        self.make_bot("a")
        code, _, err = self.call("run", "a", "tarea", "--issue", "7", ext=FakeExt([self.VIEW]))
        self.assertEqual(code, 2)
        self.assertIn("--issue", err)
        self.assertEqual(self.start.call_count, 0)

    def test_wait_does_not_kill_fresh_worker(self):
        self.make_bot("a")
        replies = iter([{}, {}, {41: {"status": "working", "activity": 1, "turns": 1}}, {}])
        events = []

        def fake_finish(bot, run, ext, event):
            events.append(event)
            run["status"] = "fallida"

        with unittest.mock.patch.object(cli.worker, "agents_by_pane", lambda ext: next(replies)), \
                unittest.mock.patch.object(cli.publish, "finish", fake_finish):
            code, _, _ = self.call("run", "a", "x", "--wait", ext=FakeExt([(["tty7", "capture"], "")]))
        self.assertEqual(code, 1)
        self.assertEqual(events, ["gone"])
        self.assertEqual(next(replies, "agotado"), "agotado")  # gone solo tras verlo y perderlo

    def test_tick_malformed_agents_reply(self):
        self.make_bot("a")
        self.call("run", "a", "x")
        for reply in ("no es json", json.dumps({"agents": [{"sin_pane": 1}]}),
                      json.dumps({"agents": [{"pane_id": None}]})):
            with self.subTest(reply):
                ext = FakeExt([(("tty7", "agents"), reply)])
                self.assertEqual(self.call("tick", ext=ext)[0], 0)
                self.assertIn("tty7 no responde", self.log_text("a"))
                self.assertEqual(state.load("a")["runs"]["r1"]["status"], "trabajando")

    def test_run_without_issues_search_logs(self):
        self.make_bot("a")
        code, out, _ = self.call("run", "a")
        self.assertEqual(code, 0)
        self.assertIn("no hay issues", out)
        self.assertIn("issues", self.log_text("a"))

    def test_fire_without_issues_search_logs(self):
        self.make_bot("a", schedule="* * * * *")
        data = state.load("a")
        data["last_fire"] = (T0 - timedelta(minutes=5)).isoformat()
        state.save("a", data)
        self.assertEqual(self.call("tick", ext=FakeExt([self.tty7_agents()]))[0], 0)
        self.assertIn("issues", self.log_text("a"))
        self.assertEqual(self.start.call_count, 0)


class TickTest(CliBase):
    def test_busy_lock_is_silent(self):
        self.make_bot("a", schedule="* * * * *")
        ext = FakeExt([self.tty7_agents()])
        with state.TickLock(blocking=False):
            self.assertEqual(self.call("tick", ext=ext)[0], 0)
        self.assertEqual(ext.calls, [])

    def test_tty7_unreachable(self):
        self.make_bot("a")
        self.call("run", "a", "x")
        ext = FakeExt([(("tty7", "agents"), ExtError(["tty7", "agents"], 1, "caído"))])
        self.assertEqual(self.call("tick", ext=ext)[0], 0)
        self.assertIn("tty7 no responde", self.log_text("a"))
        self.assertEqual(state.load("a")["runs"]["r1"]["status"], "trabajando")

    def test_first_sight_then_fire(self):
        self.make_bot("a", schedule="0 11 * * *", max_workers=3, issues="label:bot")
        ext = FakeExt([self.tty7_agents()] + self.gh([1, 2, 3, 4]))
        self.assertEqual(self.call("tick", ext=ext, now=T0)[0], 0)
        self.assertEqual(self.start.call_count, 0)
        self.assertEqual(state.load("a")["last_fire"], T0.isoformat(timespec="seconds"))
        later = T0 + timedelta(hours=1, minutes=5)
        with unittest.mock.patch.object(cli.worker, "poll", return_value="working"):
            self.assertEqual(self.call("tick", ext=ext, now=later)[0], 0)
        self.assertEqual(self.start.call_count, 3)  # min(max_workers=3, issues=4)
        self.assertEqual(state.load("a")["last_fire"], later.isoformat(timespec="seconds"))

    def test_one_bot_raising_does_not_stop_others(self):
        self.make_bot("a")
        self.make_bot("b")
        self.call("run", "a", "x")
        self.call("run", "b", "x")
        ext = FakeExt([self.tty7_agents((41, 42))])

        def fake_poll(bot, run, agents, ext, now):
            if bot.name == "a":
                raise RuntimeError("roto")
            run["note"] = "visto"
            return "working"

        with unittest.mock.patch.object(cli.worker, "poll", fake_poll):
            self.assertEqual(self.call("tick", ext=ext)[0], 0)
        self.assertIn("roto", self.log_text("a"))
        self.assertEqual(state.load("b")["runs"]["r2"]["note"], "visto")

    def test_corrupt_state_still_polls_others(self):
        self.make_bot("a", schedule="* * * * *")
        self.make_bot("b")
        self.call("run", "b", "x")
        (Path(self.env["TTY7_BOTS_STATE"]) / "a.json").write_text("{roto")
        ext = FakeExt([self.tty7_agents((41,))])
        with unittest.mock.patch.object(cli.worker, "poll", return_value="working") as poll:
            self.assertEqual(self.call("tick", ext=ext)[0], 0)
        self.assertEqual(poll.call_count, 1)
        self.assertIn("error en el tick", self.log_text("a"))


class TimerTest(CliBase):
    def setUp(self):
        super().setUp()
        self.xdg = self.tmp / "xdg"
        p = unittest.mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.xdg)})
        p.start()
        self.addCleanup(p.stop)
        self.unit_dir = self.xdg / "systemd" / "user"

    def ext(self):
        return FakeExt([(["systemctl"], "")])

    def test_install_writes_units_and_enables(self):
        ext = self.ext()
        self.assertEqual(self.call("install-timer", ext=ext)[0], 0)
        service = (self.unit_dir / "tty7-bot.service").read_text()
        timer = (self.unit_dir / "tty7-bot.timer").read_text()
        for line in ("Type=oneshot",
                     "Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin",
                     "ExecStart=%h/.local/bin/tty7-bot tick"):
            self.assertIn(line, service.splitlines())
        for line in ("OnBootSec=2min", "OnUnitActiveSec=5min", "Persistent=true",
                     "WantedBy=timers.target"):
            self.assertIn(line, timer.splitlines())
        self.assertEqual(ext.calls, [
            ["systemctl", "--user", "daemon-reload"],
            ["systemctl", "--user", "enable", "--now", "tty7-bot.timer"]])

    def test_uninstall_removes_units(self):
        self.call("install-timer", ext=self.ext())
        ext = self.ext()
        self.assertEqual(self.call("uninstall-timer", ext=ext)[0], 0)
        self.assertFalse((self.unit_dir / "tty7-bot.service").exists())
        self.assertFalse((self.unit_dir / "tty7-bot.timer").exists())
        self.assertEqual(ext.calls, [
            ["systemctl", "--user", "disable", "--now", "tty7-bot.timer"],
            ["systemctl", "--user", "daemon-reload"]])

    def test_uninstall_without_units_still_succeeds(self):
        self.assertEqual(self.call("uninstall-timer", ext=self.ext())[0], 0)

    def test_systemctl_failure_gives_exit_1(self):
        ext = FakeExt([(["systemctl"], ExtError(["systemctl"], 1, "boom"))])
        code, _, err = self.call("install-timer", ext=ext)
        self.assertEqual(code, 1)
        self.assertIn("boom", err)


class ExampleTest(unittest.TestCase):
    def test_bugfix_example_is_valid(self):
        from tty7bot import botdef
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d) / "repo"
            (repo / ".git").mkdir(parents=True)
            text = (helpers.ROOT / "examples" / "bugfix.md").read_text()
            lines = [f'repo = "{repo}"' if l.startswith("repo =") else l
                     for l in text.splitlines()]
            self.assertTrue(any(l.startswith("repo = ") for l in lines))
            path = Path(d) / "bugfix.md"
            path.write_text("\n".join(lines) + "\n")
            bot = botdef.load_bot(path)
            self.assertEqual(bot.autonomy, "comment")


class BinTest(unittest.TestCase):
    def test_help(self):
        r = helpers.run("tty7-bot", "--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("tick", r.stdout)


if __name__ == "__main__":
    unittest.main()
