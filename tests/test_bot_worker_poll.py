"""Tests de tty7bot.worker.poll y agents_by_pane."""
import json
import os
import subprocess
import tempfile
import unittest
import unittest.mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

import helpers  # noqa: F401
from bot_fakes import FakeExt
from test_bot_issues import make_bot
from tty7bot import worker
from tty7bot.ext import ExtError

T0 = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)


class PollTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.tmp)]))
        p = unittest.mock.patch.dict(os.environ, {"TTY7_BOTS_STATE": str(self.tmp / "state")})
        p.start()
        self.addCleanup(p.stop)
        self.tareas = self.tmp / "wt" / ".tty7-tareas"
        self.tareas.mkdir(parents=True)
        self.bot = make_bot(name="deps", repo=self.tmp, timeout_hours=4)
        self.ext = FakeExt([(["tty7-run", "set"], "")])
        self.run_ = {"run_id": "r1", "issue": 7, "task": None, "branch": "b",
                     "worktree": str(self.tmp / "wt"), "pane": 5, "status": "trabajando",
                     "started": T0.isoformat(), "last_activity": T0.isoformat(),
                     "agent_sig": None, "notified_question": None, "published": [],
                     "publish_tries": 0, "note": None, "base_branch": "main"}

    def agent(self, status="working", activity=1, turns=1):
        return {5: {"status": status, "activity": activity, "turns": turns}}

    def test_result_wins_over_waiting(self):
        (self.tareas / "resultado.json").write_text("{}")
        self.assertEqual(worker.poll(self.bot, self.run_, self.agent("waiting"), self.ext, T0), "result")

    def test_pregunta_file_notifies_once_per_id(self):
        f = self.tareas / "pregunta.json"
        f.write_text(json.dumps({"question": "?", "time": "t1"}))
        a = self.agent()
        self.assertEqual(worker.poll(self.bot, self.run_, a, self.ext, T0), "question")
        self.assertEqual(self.run_["status"], "pregunta")
        self.assertEqual(len(self.ext.notices), 1)
        self.assertIn("#7", self.ext.notices[0][1])
        self.assertIn("%5", self.ext.notices[0][1])
        worker.poll(self.bot, self.run_, a, self.ext, T0)
        self.assertEqual(len(self.ext.notices), 1)
        f.write_text(json.dumps({"question": "?", "time": "t2"}))
        worker.poll(self.bot, self.run_, a, self.ext, T0)
        self.assertEqual(len(self.ext.notices), 2)

    def test_waiting_never_times_out(self):
        a = self.agent("waiting", activity=3)
        self.assertEqual(worker.poll(self.bot, self.run_, a, self.ext, T0), "question")
        self.assertEqual(len(self.ext.notices), 1)
        later = T0 + timedelta(hours=10)
        self.assertEqual(worker.poll(self.bot, self.run_, a, self.ext, later), "question")
        self.assertEqual(len(self.ext.notices), 1)

    def test_timeout_when_signature_unchanged(self):
        a = self.agent()
        self.assertEqual(worker.poll(self.bot, self.run_, a, self.ext, T0), "working")
        late = T0 + timedelta(hours=4, minutes=1)
        self.assertEqual(worker.poll(self.bot, self.run_, a, self.ext, late), "timeout")

    def test_signature_change_resets_activity(self):
        worker.poll(self.bot, self.run_, self.agent(), self.ext, T0)
        t = T0 + timedelta(hours=3)
        self.assertEqual(worker.poll(self.bot, self.run_, self.agent(activity=2), self.ext, t), "working")
        self.assertEqual(datetime.fromisoformat(self.run_["last_activity"]), t)
        later = t + timedelta(hours=3)
        self.assertEqual(worker.poll(self.bot, self.run_, self.agent(activity=2), self.ext, later), "working")

    def test_timeout_clock_restarts_after_question(self):
        worker.poll(self.bot, self.run_, self.agent(), self.ext, T0)
        w = self.agent("waiting")
        for h in (0, 5, 10):
            self.assertEqual(worker.poll(self.bot, self.run_, w, self.ext, T0 + timedelta(hours=h)), "question")
        back = T0 + timedelta(hours=10, minutes=1)
        self.assertEqual(worker.poll(self.bot, self.run_, self.agent(), self.ext, back), "working")

    def test_done_without_result_is_question_never_timeout(self):
        a = self.agent("done", turns=4)
        self.assertEqual(worker.poll(self.bot, self.run_, a, self.ext, T0), "question")
        self.assertEqual(self.run_["status"], "pregunta")
        self.assertEqual(worker.poll(self.bot, self.run_, a, self.ext, T0 + timedelta(minutes=1)), "question")
        self.assertEqual(len(self.ext.notices), 1)
        self.assertIn("#7", self.ext.notices[0][1])
        self.assertIn("%5", self.ext.notices[0][1])
        self.assertEqual(worker.poll(self.bot, self.run_, a, self.ext, T0 + timedelta(hours=10)), "question")

    def test_repeated_id_notifies_again_after_question_ends(self):
        w = self.agent("waiting", activity=3)
        worker.poll(self.bot, self.run_, w, self.ext, T0)
        worker.poll(self.bot, self.run_, self.agent(), self.ext, T0)
        self.assertIsNone(self.run_["notified_question"])
        worker.poll(self.bot, self.run_, w, self.ext, T0)
        self.assertEqual(len(self.ext.notices), 2)

    def test_pregunta_vanishing_is_not_an_error(self):
        f = self.tareas / "pregunta.json"
        f.write_text("{}")
        with unittest.mock.patch.object(Path, "stat", side_effect=FileNotFoundError(2, "no existe")):
            self.assertEqual(worker.poll(self.bot, self.run_, self.agent(), self.ext, T0), "working")

    def test_pane_missing_is_gone(self):
        self.assertEqual(worker.poll(self.bot, self.run_, {}, self.ext, T0), "gone")

    def test_status_returns_to_trabajando_and_syncs(self):
        self.run_["status"] = "pregunta"
        worker.poll(self.bot, self.run_, self.agent(), self.ext, T0)
        self.assertEqual(self.run_["status"], "trabajando")
        self.assertIn(["tty7-run", "set", "r1", "deps", "--status", "trabajando"], self.ext.calls)

    def test_set_failure_does_not_break_poll(self):
        ext = FakeExt([(["tty7-run", "set"], ExtError(["tty7-run"], 1, "x"))])
        a = self.agent("waiting")
        self.assertEqual(worker.poll(self.bot, self.run_, a, ext, T0), "question")


class AgentsTest(unittest.TestCase):
    def test_maps_by_pane(self):
        data = {"agents": [{"pane_id": 5, "agent": "Claude", "state": {"status": "idle"}}]}
        ext = FakeExt([(["tty7", "agents"], json.dumps(data))])
        self.assertEqual(worker.agents_by_pane(ext), {5: {"status": "idle"}})

    def test_raises_when_tty7_fails(self):
        ext = FakeExt([(["tty7", "agents"], ExtError(["tty7"], 1, "no"))])
        with self.assertRaises(ExtError):
            worker.agents_by_pane(ext)


if __name__ == "__main__":
    unittest.main()
