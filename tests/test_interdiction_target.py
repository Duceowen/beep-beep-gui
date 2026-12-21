"""Your own interdiction target: quiet on the drop, announced if they get away.

Real: 5 Dec 2026, a chase in Njambalba. jellowiggler beeped on every
interdiction drop (you know who you pulled), but at 05:38:30 was silenced on
supercruise re-entry and was interdicted again ten seconds later.

Run from the repository root:
    python -m unittest discover -s tests
"""
import datetime
import unittest

from test_scenarios import add_row, feed, fresh_history, location, present

T0 = datetime.datetime(2026, 12, 5, 5, 37, 4)
T1 = datetime.datetime(2026, 12, 5, 5, 38, 30)


class OwnInterdictionTarget(unittest.TestCase):
    def setUp(self):
        self.h = fresh_history()
        add_row(self.h, "4", "jellowiggler")
        add_row(self.h, "5", "Zurv4n")
        location.system, location.state = "Njambalba", 1
        feed(self.h, ["4", "5"], T0)            # both heard in supercruise
        self.h._log_presence_changes()
        self.h.sent.clear()

    def interdict(self, mine=True):
        location.interdiction("jellowiggler")
        if mine:
            location.interdiction_win = True
        else:
            location.interdiction_self = True
        location.set(0, "Njambalba", "SupercruiseExit")
        self.h.drop_supercruise_arrivals()

    def back_to_supercruise(self, system="Njambalba", seconds_later=40):
        for cid in list(location.supercruise_dropped):
            location.supercruise_dropped[cid] -= seconds_later
        if location.last_drop_ts:
            location.last_drop_ts -= seconds_later
        location.set(1, system, "SupercruiseEntry")
        location.leave_instance()
        self.h.remember_leave_snapshot()
        self.h.note_instance_reset()
        location.state = 1

    def beeped(self):
        return sorted(c for group in self.h.sent for c in group)

    def test_your_own_target_does_not_beep_on_the_drop(self):
        self.interdict(mine=True)
        self.assertEqual(self.h.sent, [])
        self.assertTrue(present("4"))

    def test_being_interdicted_still_beeps(self):
        self.interdict(mine=False)
        self.assertIn("4", self.beeped())

    def test_left_behind_target_relist_is_silent_then_persistent_listing_beeps(self):
        # The target dropped with you and was still in the instance you left.
        # The supercruise re-list of that instance is not evidence they are
        # in supercruise with you. A listing that lasts past the snapshot
        # window is.
        self.interdict(mine=True)
        self.back_to_supercruise()
        feed(self.h, ["4"], T1)
        self.assertEqual(self.beeped(), [])
        self.assertIn("4", location.leave_snapshot)
        location.leave_snapshot_at -= 30
        feed(self.h, ["4"], T1 + datetime.timedelta(seconds=25))
        self.assertEqual(self.beeped(), ["4"])
        # A later refresh in the same supercruise is quiet.
        self.h.sent.clear()
        feed(self.h, ["4"], T1 + datetime.timedelta(seconds=40))
        self.assertEqual(self.h.sent, [])

    def test_target_who_left_the_instance_beeps_on_reentry(self):
        # They jumped away before you went back up, so they are not someone
        # you left behind. A supercruise listing is the escape return.
        self.interdict(mine=True)
        location.forget("4")
        self.back_to_supercruise()
        feed(self.h, ["4"], T1)
        self.assertEqual(self.beeped(), ["4"])

    def test_only_the_target_is_forced_through(self):
        self.interdict(mine=True)
        self.back_to_supercruise()
        feed(self.h, ["4", "5"], T1)
        # 5 was only heard in the previous supercruise, so they beep.
        # 4 was left behind in normal space, so the immediate re-list does not.
        self.assertEqual(self.beeped(), ["5"])
        location.leave_snapshot_at -= 30
        self.h.sent.clear()
        feed(self.h, ["4"], T1 + datetime.timedelta(seconds=25))
        self.assertEqual(self.beeped(), ["4"])

    def test_kill_cancels_the_watch(self):
        self.interdict(mine=True)
        self.h.note_kill("jellowiggler")
        self.assertIsNone(self.h._escape_watch)

    def test_hyperspace_jump_cancels_the_watch(self):
        self.interdict(mine=True)
        self.h.note_transition_pending("Hyperspace")
        self.assertIsNone(self.h._escape_watch)

    def test_other_system_does_not_count(self):
        self.interdict(mine=True)
        self.back_to_supercruise(system="Elsewhere")
        self.assertIsNone(self.h._escape_watch)

    def test_window_expires(self):
        self.interdict(mine=True)
        self.back_to_supercruise()
        self.h._escape_watch["until"] -= 200
        feed(self.h, ["4"], T1)
        self.assertNotIn("escaped", str(self.h._escape_watch))
        self.assertIsNone(self.h._escape_watch)

    def test_failed_interdiction_target_beeps_on_reentry(self):
        self.h.note_escape("jellowiggler")
        location.set(0, "Njambalba", "SupercruiseExit")
        self.h.drop_supercruise_arrivals()
        self.h.sent.clear()
        self.back_to_supercruise()
        feed(self.h, ["4"], T1)
        self.assertIn("4", self.beeped())


if __name__ == "__main__":
    unittest.main()
