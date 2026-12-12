"""Tests de tty7bot.state: estado y bloqueo."""
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import helpers  # noqa: F401  (ajusta sys.path)
from tty7bot import state


class StateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name) / "estado"
        patcher = unittest.mock.patch.dict(os.environ, {"TTY7_BOTS_STATE": str(self.dir)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_load_default(self):
        self.assertEqual(state.load("a"), {"last_fire": None, "taken": {}, "runs": {}})

    def test_save_round_trip(self):
        data = {"last_fire": "x", "taken": {"1": "r1"}, "runs": {"r1": {"status": "trabajando"}}}
        state.save("a", data)
        self.assertEqual(state.load("a"), data)

    def test_save_is_atomic(self):
        state.save("a", {"last_fire": None, "taken": {}, "runs": {}})
        state.save("a", {"last_fire": "y", "taken": {}, "runs": {}})
        self.assertEqual([p.name for p in self.dir.iterdir()], ["a.json"])

    def test_active_count(self):
        def runs(*sts):
            return {"last_fire": None, "taken": {},
                    "runs": {str(i): {"status": s} for i, s in enumerate(sts)}}
        state.save("a", runs("trabajando", "pregunta", "terminada"))
        state.save("b", runs("trabajando", "fallida"))
        self.assertEqual(state.active_count("a"), 2)
        self.assertEqual(state.active_count("b"), 1)
        self.assertEqual(state.active_count(), 3)
        self.assertEqual(state.active_count("nada"), 0)

    def test_tick_lock_busy(self):
        code = ("import sys; sys.path.insert(0, %r); from tty7bot import state; import time; "
                "l = state.TickLock(); l.__enter__(); print('ok', flush=True); time.sleep(2)"
                % str(Path(__file__).resolve().parent.parent))
        child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        self.addCleanup(child.wait)
        self.assertEqual(child.stdout.readline().strip(), "ok")
        with self.assertRaises(state.LockBusy):
            with state.TickLock(blocking=False):
                pass
        child.wait()
        with state.TickLock(blocking=False):
            pass

    def test_log_appends(self):
        state.log("a", "uno")
        state.log("a", "dos")
        lines = (self.dir / "a.log").read_text().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].endswith(" uno"))
        self.assertTrue(lines[1].endswith(" dos"))


if __name__ == "__main__":
    unittest.main()
