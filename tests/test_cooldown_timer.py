import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cooldown_timer as cd  # noqa: E402


class CooldownTimer(unittest.TestCase):
    def setUp(self):
        cd.stop()

    def tearDown(self):
        cd.stop()

    def test_active_window_has_a_safety_cap(self):
        cd.start("Target", "501", seconds=60.0, now=100.0)
        self.assertTrue(cd.is_active(100.0))
        self.assertTrue(cd.is_active(160.0))
        self.assertFalse(cd.is_active(200.0))

    def test_stop_clears_everything(self):
        cd.start("Target", "501", seconds=60.0, now=100.0)
        cd.stop()
        self.assertFalse(cd.is_active(100.0))

    def test_status_edge_requires_a_fresh_event(self):
        self.assertFalse(cd.fresh_context(0.0, False, now=100.0))
        self.assertFalse(cd.fresh_context(95.0, True, now=100.0))
        self.assertFalse(cd.fresh_context(80.0, False, now=100.0))
        self.assertTrue(cd.fresh_context(99.0, False, now=100.0))

    def test_interdiction_event_seconds(self):
        self.assertEqual(cd.seconds_for_event("Interdiction", {"Success": True}), 60.0)
        self.assertEqual(cd.seconds_for_event("Interdiction", {"Success": False}), 60.0)
        self.assertEqual(cd.seconds_for_event("Interdicted", {"Submitted": True}), 10.0)
        self.assertEqual(cd.seconds_for_event("Interdicted", {"Submitted": False}), 60.0)

    def test_status_flag_edges(self):
        cd._status_active = False
        self.assertIsNone(cd.note_status_flags(0))
        self.assertEqual(cd.note_status_flags(cd.FSD_COOLDOWN_FLAG), "start")
        self.assertIsNone(cd.note_status_flags(cd.FSD_COOLDOWN_FLAG))
        self.assertEqual(cd.note_status_flags(1 << 16), "end")
        self.assertIsNone(cd.note_status_flags(0))
        cd._status_active = False

    def test_in_ship_flag(self):
        self.assertTrue(cd.in_ship(cd.IN_SHIP_FLAG | cd.FSD_COOLDOWN_FLAG))
        self.assertFalse(cd.in_ship(0))
        self.assertFalse(cd.in_ship(None))


if __name__ == "__main__":
    unittest.main()
