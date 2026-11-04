"""Isolated tests for automatic end-of-day recap scheduling."""
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path

from types import SimpleNamespace
from app import create_app, recap_due


SHANGHAI = timezone(timedelta(hours=8))


def run_immediate(coroutine):
    try:
        return coroutine.send(None)
    except StopIteration as result:
        return result.value


class RecapScheduleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent.parent)
        self.app = create_app(self.temp.name)
        self.routes = {(route.path, method): route.endpoint for route in self.app.routes
                       for method in getattr(route, 'methods', [])}

    def tearDown(self):
        self.temp.cleanup()

    def test_schedule_defaults_off_and_persists_explicit_choice(self):
        get_schedule = self.routes[('/api/recap-schedule', 'GET')]
        save_schedule = self.routes[('/api/recap-schedule', 'POST')]
        self.assertFalse(get_schedule()['enabled'])

        def json_body(body):
            async def read():
                return body
            return SimpleNamespace(json=read)

        enabled = run_immediate(save_schedule(json_body({'enabled': True})))
        self.assertTrue(enabled['enabled'])

        restarted = create_app(self.temp.name)
        get_restarted = next(route.endpoint for route in restarted.routes
                             if route.path == '/api/recap-schedule' and 'GET' in route.methods)
        self.assertTrue(get_restarted()['enabled'])

    def test_schedule_rejects_ambiguous_values(self):
        save_schedule = self.routes[('/api/recap-schedule', 'POST')]
        def json_body(body):
            async def read():
                return body
            return SimpleNamespace(json=read)
        with self.assertRaisesRegex(ValueError, '明确开启或关闭'):
            run_immediate(save_schedule(json_body({'enabled': 'yes'})))


class RecapDueTests(unittest.TestCase):
    def test_weekday_runs_once_at_or_after_close_and_not_on_weekends(self):
        self.assertFalse(recap_due(datetime(2026, 11, 2, 16, 9, tzinfo=SHANGHAI), True))
        self.assertTrue(recap_due(datetime(2026, 11, 2, 16, 10, tzinfo=SHANGHAI), True))
        self.assertFalse(recap_due(datetime(2026, 11, 2, 16, 11, tzinfo=SHANGHAI), True,
                                   '2026-11-02'))
        self.assertFalse(recap_due(datetime(2026, 11, 7, 16, 0, tzinfo=SHANGHAI), True))
        self.assertFalse(recap_due(datetime(2026, 11, 2, 16, 0, tzinfo=SHANGHAI), False))

    def test_utc_input_is_evaluated_in_shanghai_time(self):
        self.assertTrue(recap_due(datetime(2026, 11, 2, 8, 10, tzinfo=timezone.utc), True))


if __name__ == '__main__':
    unittest.main()
