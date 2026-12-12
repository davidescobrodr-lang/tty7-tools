"""Tests de tty7bot.cron: horarios cron."""
import time
import unittest
from datetime import datetime

import helpers  # noqa: F401  (ajusta sys.path)
from tty7bot import cron
from tty7bot.cron import CronError


class ParseTest(unittest.TestCase):
    def test_range_and_hour(self):
        c = cron.parse("0 9 * * 1-5")
        self.assertEqual(c.hours, {9})
        self.assertEqual(c.weekdays, {1, 2, 3, 4, 5})

    def test_step_and_sunday(self):
        self.assertEqual(cron.parse("*/15 * * * *").minutes, {0, 15, 30, 45})
        self.assertEqual(cron.parse("0 0 * * 7").weekdays, {0})

    def test_lists_and_range_step(self):
        c = cron.parse("1,5 0-10/5 * * *")
        self.assertEqual(c.minutes, {1, 5})
        self.assertEqual(c.hours, {0, 5, 10})

    def test_rejects(self):
        for expr in ("* * * *", "60 * * * *", "* * * * 8", "a * * * *",
                     "*/0 * * * *", "", "5-1 * * * *", "* * 0 * *",
                     "² * * * *", "*/² * * * *", "٣ * * * *"):
            with self.assertRaises(CronError, msg=expr):
                cron.parse(expr)


class MatchTest(unittest.TestCase):
    def test_weekdays(self):
        c = cron.parse("0 9 * * 1-5")
        self.assertTrue(cron.matches(c, datetime(2026, 12, 11, 9, 0)))
        self.assertFalse(cron.matches(c, datetime(2026, 12, 12, 9, 0)))
        self.assertFalse(cron.matches(c, datetime(2026, 12, 11, 9, 1)))

    def test_dom_or_dow(self):
        c = cron.parse("0 0 1 * 1")
        self.assertTrue(cron.matches(c, datetime(2026, 12, 7, 0, 0)))
        self.assertTrue(cron.matches(c, datetime(2026, 12, 1, 0, 0)))
        self.assertFalse(cron.matches(c, datetime(2026, 12, 2, 0, 0)))


class IsDueTest(unittest.TestCase):
    def test_due(self):
        c = cron.parse("0 9 * * 1-5")
        last = datetime(2026, 12, 10, 9, 0)
        self.assertFalse(cron.is_due(c, last, datetime(2026, 12, 11, 8, 59)))
        self.assertTrue(cron.is_due(c, last, datetime(2026, 12, 11, 9, 0)))

    def test_missed_week_fires(self):
        c = cron.parse("0 9 * * 1-5")
        self.assertTrue(cron.is_due(c, datetime(2026, 12, 4, 9, 0),
                                    datetime(2026, 12, 11, 10, 0)))

    def test_month_end(self):
        c = cron.parse("0 0 1 * *")
        self.assertTrue(cron.is_due(c, datetime(2026, 11, 30, 12, 0),
                                    datetime(2026, 12, 1, 0, 0)))

    def test_last_fire_excluded(self):
        c = cron.parse("0 9 * * *")
        t = datetime(2026, 12, 10, 9, 0)
        self.assertFalse(cron.is_due(c, t, t))

    def test_year_gap_is_fast(self):
        c = cron.parse("0 9 29 2 *")
        start = time.monotonic()
        cron.is_due(c, datetime(2025, 12, 11, 0, 0), datetime(2026, 12, 11, 0, 0))
        self.assertLess(time.monotonic() - start, 1)


if __name__ == "__main__":
    unittest.main()
