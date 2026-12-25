"""Naming your own interdiction target when their history row is still unnamed.

Real: 8 Dec 2026, Deciat. Two unnamed commanders in supercruise, scanned as
ghost122 and KAURIK. You interdicted KAURIK. The game stamped ghost122's row at
05:40:09 (leaving supercruise) and KAURIK's at 05:40:12 (after the 05:40:11
drop). Neither was named until KAURIK was typed in by hand.

Run from the repository root:
    python -m unittest discover -s tests
"""
import datetime
import unittest

from test_name_candidates import later
from test_scenarios import add_row, epoch, fresh_history, location, present

SC = datetime.datetime(2026, 12, 8, 5, 39, 2)
EXIT = "2026-12-08T05:40:11Z"
GHOST_STAMP = datetime.datetime(2026, 12, 8, 5, 40, 9)
KAURIK_STAMP = datetime.datetime(2026, 12, 8, 5, 40, 12)


def feed_rows(h, rows):
    """One history update: (id, met time, extra interactions)."""
    entries = [{"CommanderID": int(c), "Interactions": ["Met"] + list(extra), "Epoch": epoch(when)}
               for c, when, extra in rows]
    h.aggregate_most_recent_commanders = lambda first_run=False: {"Interactions": entries}
    h.aggregated_commanders()


def scan(h, name):
    h.note_journal_name({
        "event": "ShipTargeted", "TargetLocked": True, "ScanStage": 3,
        "PilotName": "$cmdr_decorate:#name=%s;" % name, "timestamp": "2026-12-08T05:39:50Z",
    })


class InterdictionNaming(unittest.TestCase):
    def setUp(self):
        self.h = fresh_history()
        self.h.save_seen_commanders = lambda *a, **k: None
        add_row(self.h, "8877626", "unknown")
        add_row(self.h, "5630284", "unknown")
        add_row(self.h, "260900", "Old Sauveur")
        location.system, location.state = "Deciat", 1
        feed_rows(self.h, [("8877626", SC, ()), ("5630284", SC + datetime.timedelta(seconds=10), ())])
        self.h._log_presence_changes()
        scan(self.h, "ghost122")
        scan(self.h, "KAURIK")

    def interdict(self):
        location.interdiction("KAURIK")
        location.interdiction_win = True
        location.set(0, "Deciat", "SupercruiseExit")
        self.h.drop_supercruise_arrivals(EXIT)

    def decide(self):
        watch = self.h._interdiction_name_watch
        if watch:
            watch["decide_at"] = 0
        self.h._note_candidates_tick()

    def name(self, cid):
        return self.h.seen_data[cid]["name"]

    def test_target_is_named_then_the_other_by_elimination(self):
        self.interdict()
        feed_rows(self.h, [("5630284", GHOST_STAMP, ()), ("8877626", KAURIK_STAMP, ())])
        self.decide()
        self.assertEqual(self.name("8877626"), "KAURIK")
        self.assertTrue(present("8877626"))
        with later():
            self.h._note_candidates_tick()
        self.assertEqual(self.name("5630284"), "ghost122")

    def test_target_named_while_still_in_the_instance_does_not_beep(self):
        self.interdict()
        feed_rows(self.h, [("8877626", KAURIK_STAMP, ())])
        self.h.sent.clear()
        self.decide()
        feed_rows(self.h, [("8877626", KAURIK_STAMP + datetime.timedelta(seconds=30), ())])
        self.assertEqual(self.h.sent, [])

    def test_two_rows_stamped_after_the_drop_names_nobody(self):
        self.interdict()
        feed_rows(self.h, [("5630284", KAURIK_STAMP, ()), ("8877626", KAURIK_STAMP, ())])
        self.decide()
        self.assertEqual(self.name("8877626"), "unknown")
        self.assertEqual(self.name("5630284"), "unknown")

    def test_rows_stamped_before_the_drop_do_not_count(self):
        self.interdict()
        feed_rows(self.h, [("5630284", GHOST_STAMP, ()), ("8877626", GHOST_STAMP, ())])
        self.decide()
        self.assertEqual(self.name("8877626"), "unknown")

    def test_rows_after_the_window_do_not_count(self):
        self.interdict()
        late = KAURIK_STAMP + datetime.timedelta(seconds=15)
        feed_rows(self.h, [("5630284", late, ()), ("8877626", KAURIK_STAMP, ())])
        self.decide()
        self.assertEqual(self.name("8877626"), "KAURIK")

    def test_wing_members_are_ignored(self):
        self.interdict()
        feed_rows(self.h, [("260900", KAURIK_STAMP, ("WingMember",)), ("8877626", KAURIK_STAMP, ())])
        self.decide()
        self.assertEqual(self.name("8877626"), "KAURIK")

    def test_only_a_named_row_stamped_names_nobody(self):
        add_row(self.h, "999", "Somebody")
        self.interdict()
        feed_rows(self.h, [("999", KAURIK_STAMP, ())])
        self.decide()
        self.assertEqual(self.name("8877626"), "unknown")

    def test_leaving_inside_the_window_cancels(self):
        self.interdict()
        location.set(1, "Deciat", "SupercruiseEntry")
        location.leave_instance()
        self.h.remember_leave_snapshot()
        self.h.note_instance_reset()
        self.assertIsNone(self.h._interdiction_name_watch)

    def test_leaving_after_the_window_still_decides(self):
        self.interdict()
        feed_rows(self.h, [("8877626", KAURIK_STAMP, ())])
        self.h._interdiction_name_watch["window_end"] = 0
        location.set(1, "Deciat", "SupercruiseEntry")
        location.leave_instance()
        self.h.remember_leave_snapshot()
        self.h.note_instance_reset()
        self.decide()
        self.assertEqual(self.name("8877626"), "KAURIK")
        self.assertFalse(present("8877626"))

    def test_name_already_saved_for_someone_else_is_not_reused(self):
        add_row(self.h, "777", "KAURIK")
        self.interdict()
        feed_rows(self.h, [("8877626", KAURIK_STAMP, ())])
        self.decide()
        self.assertEqual(self.name("8877626"), "unknown")


if __name__ == "__main__":
    unittest.main()
