"""Wing mute uses the current journal roster, not a leftover WingMember flag.

Real: 21 Dec 2026. After a wing with Bilowik and Redovic Draconis ended,
a new wing formed with only Bilowik. Redovic arrived with stale
interactions ['Met', 'WingMember'] and was muted even though he was not
in the current wing. After he rejoined, the mute was correct again.

Run from the repository root:
    python -m unittest discover -s tests
"""
import datetime
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from test_scenarios import add_row, epoch, fresh_history, location, ch


BILOWIK_ID = "1175473"
REDOVIC_ID = "8413543"
T0 = datetime.datetime(2026, 12, 21, 20, 36, 34)


def feed_rows(h, rows):
    """One history update: (id, met time, extra interactions)."""
    entries = [
        {"CommanderID": int(c), "Interactions": ["Met"] + list(extra), "Epoch": epoch(when)}
        for c, when, extra in rows
    ]
    h.aggregate_most_recent_commanders = lambda first_run=False: {"Interactions": entries}
    h.aggregated_commanders()


def start_wing(*names):
    """Journal WingJoin/WingAdd: you are in a wing with these mates."""
    location.set_wing(True)
    location.wing_roster.clear()
    if names:
        location.add_wing_roster(names)


def leave_wing():
    location.set_wing(False)
    location.wing_changed()
    location.clear_wing_join_names()
    location.wing_join = None


def expire_join_silence():
    """Drop the short WingJoin/WingAdd silence so the mute rule is what decides."""
    location.wing_join = None
    location.clear_wing_join_names()


def leave_instance(h):
    location.set(1, location.system or "Sol", "SupercruiseEntry")
    location.leave_instance()
    h.remember_leave_snapshot()
    h.note_instance_reset()
    location.clear_snapshot()
    location.state = 0


class StaleWingMemberMute(unittest.TestCase):
    def setUp(self):
        self.h = fresh_history()
        add_row(self.h, BILOWIK_ID, "Bilowik")
        add_row(self.h, REDOVIC_ID, "Redovic Draconis")
        location.system, location.state = "Sol", 0

    def test_dec21_stale_wingmember_beeps_until_they_rejoin(self):
        # 12:36 PT: wing with Bilowik. 3:24 PT: Redovic joins. Both muted.
        start_wing("Bilowik")
        expire_join_silence()
        feed_rows(self.h, [(BILOWIK_ID, T0, ("WingMember",))])
        self.assertEqual(self.h.sent, [])

        start_wing("Bilowik", "Redovic Draconis")
        expire_join_silence()
        feed_rows(self.h, [(REDOVIC_ID, T0 + datetime.timedelta(hours=3, minutes=17), ("WingMember",))])
        self.assertEqual(self.h.sent, [])

        # 4:16 PT: wing ended. They are no longer in the instance.
        leave_wing()
        leave_instance(self.h)
        self.h.sent.clear()

        # 5:24 PT: new wing with only Bilowik.
        start_wing("Bilowik")
        expire_join_silence()
        self.assertEqual(location.wing_roster, {"bilowik"})

        # 5:35 PT: Redovic listed with leftover WingMember. He must beep.
        feed_rows(
            self.h,
            [(REDOVIC_ID, T0 + datetime.timedelta(hours=4, minutes=59), ("WingMember",))],
        )
        self.assertEqual(self.h.sent, [[REDOVIC_ID]])
        self.assertFalse(self.h._wing_muted(REDOVIC_ID))

        # 5:53 PT: Redovic rejoins. A later arrival must be muted again.
        leave_instance(self.h)
        self.h.sent.clear()
        location.add_wing_roster(["Redovic Draconis"])
        expire_join_silence()
        feed_rows(
            self.h,
            [(REDOVIC_ID, T0 + datetime.timedelta(hours=5, minutes=30), ("WingMember",))],
        )
        self.assertEqual(self.h.sent, [])
        self.assertTrue(self.h._wing_muted(REDOVIC_ID))

    def test_unnamed_wingmember_still_muted_when_roster_is_populated(self):
        add_row(self.h, "99", "unknown")
        start_wing("Bilowik")
        expire_join_silence()
        feed_rows(self.h, [("99", T0, ("WingMember",))])
        self.assertEqual(self.h.sent, [])
        self.assertTrue(self.h._wing_muted("99"))

    def test_named_roster_mate_muted_without_wingmember_flag(self):
        start_wing("Bilowik")
        expire_join_silence()
        feed_rows(self.h, [(BILOWIK_ID, T0, ())])
        self.assertEqual(self.h.sent, [])
        self.assertTrue(self.h._wing_muted(BILOWIK_ID))

    def test_empty_roster_still_mutes_named_wingmember(self):
        # Plugin started mid-wing: journal set wing=True but live WingAdd lines
        # were never seen, so the roster is still empty.
        location.set_wing(True)
        expire_join_silence()
        self.assertFalse(location.wing_roster)
        feed_rows(self.h, [(REDOVIC_ID, T0, ("WingMember",))])
        self.assertEqual(self.h.sent, [])
        self.assertTrue(self.h._wing_muted(REDOVIC_ID))

    def test_wing_join_batch_does_not_silence_stale_named_wingmember(self):
        start_wing("Bilowik")
        location.wing_changed()
        feed_rows(self.h, [(REDOVIC_ID, T0, ("WingMember",))])
        self.assertEqual(self.h.sent, [[REDOVIC_ID]])

    def test_wing_join_batch_still_silences_unnamed_wingmember(self):
        add_row(self.h, "99", "unknown")
        start_wing("Bilowik")
        location.wing_changed()
        feed_rows(self.h, [("99", T0, ("WingMember",))])
        self.assertEqual(self.h.sent, [])

    def test_wing_notify_on_still_beeps_current_wingmate(self):
        start_wing("Redovic Draconis")
        expire_join_silence()
        with patch.object(
            ch.config,
            "get_config",
            side_effect=lambda key, default=None: True if key == "wing_notify" else default,
        ):
            feed_rows(self.h, [(REDOVIC_ID, T0, ("WingMember",))])
            self.assertEqual(self.h.sent, [[REDOVIC_ID]])
            self.assertFalse(self.h._wing_muted(REDOVIC_ID))

    def test_not_in_wing_stale_flag_does_not_mute(self):
        location.set_wing(False)
        feed_rows(self.h, [(REDOVIC_ID, T0, ("WingMember",))])
        self.assertEqual(self.h.sent, [[REDOVIC_ID]])
        self.assertFalse(self.h._wing_muted(REDOVIC_ID))


class WingRosterFromJournal(unittest.TestCase):
    def _write_journal(self, events):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "Journal.2026-12-21T203634.01.log")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(json.dumps(event) for event in events) + "\n")
        return folder

    def test_roster_is_mates_since_last_wing_leave(self):
        folder = self._write_journal([
            {"event": "WingJoin", "Others": []},
            {"event": "WingAdd", "Name": "Bilowik"},
            {"event": "WingAdd", "Name": "Redovic Draconis"},
            {"event": "WingLeave"},
            {"event": "WingJoin", "Others": []},
            {"event": "WingAdd", "Name": "Bilowik"},
        ])
        self.assertEqual(ch.read_current_wing_roster(folder), ["Bilowik"])

    def test_roster_empty_after_wing_leave(self):
        folder = self._write_journal([
            {"event": "WingJoin", "Others": ["Bilowik"]},
            {"event": "WingLeave"},
        ])
        self.assertEqual(ch.read_current_wing_roster(folder), [])

    def test_wing_join_others_are_included(self):
        folder = self._write_journal([
            {"event": "WingJoin", "Others": ["Bilowik", "Redovic Draconis"]},
        ])
        self.assertEqual(
            ch.read_current_wing_roster(folder),
            ["Bilowik", "Redovic Draconis"],
        )
