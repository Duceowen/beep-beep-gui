"""Worker tick cost and the slow-timing log lines.

Run from the repository root:
    python -m unittest discover -s tests
"""
import datetime
import time
import unittest

from test_name_candidates import later
from test_scenarios import add_row, ch, fresh_history, location


class _Capture:
    def __init__(self):
        self.lines = []

    def warning(self, msg, *args):
        self.lines.append(msg % args)

    def __getattr__(self, name):
        return lambda *a, **k: None


class SlowLog(unittest.TestCase):
    def setUp(self):
        self.capture = _Capture()
        self.real_log = ch.log
        ch.log = self.capture
        self.addCleanup(setattr, ch, "log", self.real_log)
        self.slow = ch._SlowLog()

    def test_fast_tick_is_silent(self):
        self.slow.tick(5.0, 20.0, [("aggregated_commanders", 10.0)])
        self.assertEqual(self.capture.lines, [])

    def test_slow_tick_names_the_slowest_steps(self):
        self.slow.tick(0.0, 400.0, [("flush_seen_commanders", 30.0), ("aggregated_commanders", 360.0)])
        self.assertEqual(len(self.capture.lines), 1)
        self.assertIn("SLOWTICK", self.capture.lines[0])
        self.assertTrue(self.capture.lines[0].index("aggregated_commanders") < self.capture.lines[0].index("flush_seen_commanders"))

    def test_late_wake_is_reported(self):
        self.slow.tick(300.0, 5.0, [])
        self.assertIn("woke 300 ms late", self.capture.lines[0])

    def test_one_line_per_window_with_a_skip_count(self):
        for _ in range(4):
            self.slow.tick(0.0, 400.0, [("x", 400.0)])
        self.assertEqual(len(self.capture.lines), 1)
        self.slow._last["tick"] -= ch._SLOW_LOG_EVERY + 1
        self.slow.tick(0.0, 400.0, [("x", 400.0)])
        self.assertIn("(3 more since last report)", self.capture.lines[-1])

    def test_poll_and_journal_lines(self):
        self.slow.poll(150.0, 2.0)
        self.slow.journal("FSDJump", 120.0)
        self.slow.journal("Music", 3.0)
        self.assertEqual(len(self.capture.lines), 2)
        self.assertIn("SLOWPOLL", self.capture.lines[0])
        self.assertIn("SLOWJOURNAL", self.capture.lines[1])


class LazyKnownNames(unittest.TestCase):
    def setUp(self):
        self.h = fresh_history()
        add_row(self.h, "1", "unknown")
        add_row(self.h, "2", "Taken Name")
        location.system, location.state = "Deciat", 0
        location.add_instance("1", 0, "Deciat")
        location.instance["1"]["here"] = True
        self.built = []
        real = self.h._known_name_keys

        def counted():
            self.built.append(1)
            return real()

        self.h._known_name_keys = counted
        self.stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def chat(self, name):
        self.h.note_journal_name({"event": "ReceiveText", "Channel": "local", "From": name, "timestamp": self.stamp})

    def settle(self, key):
        self.h._names._pending[key].noted_at -= 30
        self.h._names._unknown_since["1"] = time.time() - 30

    def test_idle_tick_does_not_scan_the_saved_list(self):
        self.h._resolve_unknown_names()
        self.assertEqual(self.built, [])

    def test_waiting_name_is_still_given_to_the_unknown(self):
        self.chat("Fresh Name")
        self.h._note_candidates_tick()
        self.assertEqual(self.h.seen_data["1"]["name"], "unknown")
        with later():
            self.h._note_candidates_tick()
        self.assertEqual(self.h.seen_data["1"]["name"], "Fresh Name")

    def test_saved_name_is_not_given_to_another_commander(self):
        self.chat("Taken Name")
        if "taken name" in self.h._names._pending:
            self.settle("taken name")
        self.h._resolve_unknown_names()
        with later():
            self.h._note_candidates_tick()
        self.assertEqual(self.h.seen_data["1"]["name"], "unknown")


class WorkerLoop(unittest.TestCase):
    def test_runs_ticks_and_stops(self):
        import threading
        h = fresh_history()
        worker = threading.Thread(target=h.worker_loop)
        worker.start()
        time.sleep(0.2)
        h.worker_stop_event.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertGreater(h._tick, 0)


if __name__ == "__main__":
    unittest.main()
