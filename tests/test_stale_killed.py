"""A leftover Killed flag is not a kill that just happened.

Real: 23 Dec 2026, Beep Beep 1.1.44. Bilowik arrived in supercruise with
interactions ['Met', 'WingMember', 'DestoyedInLaunchable', 'Killed'] left
over from a kill days earlier. The plugin logged reason=kill and stayed
silent. A stale Killed on arrival must beep as a new arrival. A Killed
flag that appears after this session already saw the commander still
suppresses the kill bump, and a real kill still silences the supercruise
re-list.

Run from the repository root:
    python -m unittest discover -s tests
"""
import datetime
import json
import os
import tempfile
import time
import unittest

from test_scenarios import add_row, enter_supercruise, epoch, feed, fresh_history, location, present


BILOWIK_ID = "1175473"
STALE_FLAGS = ["Met", "WingMember", "DestoyedInLaunchable", "Killed"]
SESSION = datetime.datetime(2026, 12, 23, 18, 21, 12)
ARRIVAL = datetime.datetime(2026, 12, 24, 4, 4, 29)


def feed_flags(h, cid, when, flags):
    """One CommanderHistory update for this commander with the given interactions."""
    entries = [{"CommanderID": int(cid), "Interactions": list(flags), "Epoch": epoch(when)}]
    h.aggregate_most_recent_commanders = lambda first_run=False: {"Interactions": entries}
    h.aggregated_commanders()


def capture_decisions(h):
    """Record (id, beep, reason) for every announce/skip decision."""
    decisions = []
    original = h._beep_decision

    def spy(cmdr_id, beep, reason):
        decisions.append((str(cmdr_id), bool(beep), reason))
        return original(cmdr_id, beep, reason)

    h._beep_decision = spy
    return decisions


def write_history(folder, rows, mtime):
    path = os.path.join(folder, "Commander1.cmdrHistory")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"Interactions": rows}, handle)
    os.utime(path, (mtime, mtime))
    return path


class StaleKilledArrival(unittest.TestCase):
    def setUp(self):
        self.h = fresh_history(session=SESSION)
        add_row(self.h, BILOWIK_ID, "Bilowik")
        location.system = "Pegasi Sector ID-G a12-3"
        location.state = 1

    def test_dec23_stale_killed_in_supercruise_beeps_new_arrival(self):
        # 7:54 PT supercruise, 8:04 PT Bilowik listed with leftover Killed.
        # No PVPKill this session. He must beep, not stay silent as a kill.
        decisions = capture_decisions(self.h)
        feed_flags(self.h, BILOWIK_ID, ARRIVAL, STALE_FLAGS)
        self.assertEqual(self.h.sent, [[BILOWIK_ID]])
        self.assertTrue(present(BILOWIK_ID))
        self.assertIn((BILOWIK_ID, True, "new_arrival"), decisions)
        self.assertNotIn((BILOWIK_ID, False, "kill"), decisions)

    def test_startup_row_with_killed_then_newer_epoch_beeps(self):
        # Case (a): already in CommanderHistory at startup with Killed, then
        # a newer epoch when they arrive later.
        folder = tempfile.mkdtemp()
        self.h._resolved_history_dir = folder
        self.h.commander_history_dir = folder
        write_history(
            folder,
            [{
                "CommanderID": int(BILOWIK_ID),
                "Epoch": epoch(SESSION),
                "Interactions": STALE_FLAGS,
            }],
            1796616760.5,
        )
        self.h.aggregated_commanders_load()
        self.assertIn("Killed", self.h.last_interactions.get(BILOWIK_ID, set()))

        decisions = capture_decisions(self.h)
        feed_flags(self.h, BILOWIK_ID, ARRIVAL, STALE_FLAGS)
        self.assertEqual(self.h.sent, [[BILOWIK_ID]])
        self.assertIn((BILOWIK_ID, True, "new_arrival"), decisions)
        self.assertNotIn((BILOWIK_ID, False, "kill"), decisions)

    def test_unlisted_at_startup_arrives_with_killed_beeps(self):
        # Case (b): not in the startup snapshot (or scrolled back into the
        # top rows) and arrives with Killed when no kill occurred.
        self.assertNotIn(BILOWIK_ID, self.h.last_interactions)
        decisions = capture_decisions(self.h)
        feed_flags(self.h, BILOWIK_ID, ARRIVAL, STALE_FLAGS)
        self.assertEqual(self.h.sent, [[BILOWIK_ID]])
        self.assertIn((BILOWIK_ID, True, "new_arrival"), decisions)
        self.assertNotIn((BILOWIK_ID, False, "kill"), decisions)

    def test_stale_killed_in_normal_space_also_beeps(self):
        location.state = 0
        decisions = capture_decisions(self.h)
        feed_flags(self.h, BILOWIK_ID, ARRIVAL, STALE_FLAGS)
        self.assertEqual(self.h.sent, [[BILOWIK_ID]])
        self.assertIn((BILOWIK_ID, True, "new_arrival"), decisions)

    def test_destoyed_in_launchable_without_new_kill_still_beeps(self):
        decisions = capture_decisions(self.h)
        feed_flags(
            self.h,
            BILOWIK_ID,
            ARRIVAL,
            ["Met", "WingMember", "DestoyedInLaunchable"],
        )
        self.assertEqual(self.h.sent, [[BILOWIK_ID]])
        self.assertIn((BILOWIK_ID, True, "new_arrival"), decisions)


class GenuineKillStillSuppresses(unittest.TestCase):
    def setUp(self):
        self.h = fresh_history()
        add_row(self.h, "1", "Victim")
        add_row(self.h, "2", "Friend")
        location.system, location.state = "Sol", 0

    def test_killed_flag_appearing_after_sighting_is_silent(self):
        feed(self.h, ["1"], datetime.datetime(2026, 11, 3, 1, 0))
        self.assertEqual(self.h.sent, [["1"]])
        self.h.sent.clear()
        decisions = capture_decisions(self.h)
        feed_flags(self.h, "1", datetime.datetime(2026, 11, 3, 1, 1), ["Met", "Killed"])
        self.assertEqual(self.h.sent, [])
        self.assertFalse(present("1"))
        self.assertIn(("1", False, "kill"), decisions)

    def test_journal_kill_then_history_killed_stays_silent(self):
        feed(self.h, ["1", "2"], datetime.datetime(2026, 11, 3, 1, 0))
        self.h.sent.clear()
        self.h.note_kill("Victim")
        decisions = capture_decisions(self.h)
        feed_flags(self.h, "1", datetime.datetime(2026, 11, 3, 1, 1), ["Met", "Killed"])
        self.assertEqual(self.h.sent, [])
        self.assertFalse(present("1"))
        self.assertTrue(any(reason in ("kill", "kill_suppress") for _, _, reason in decisions))

    def test_kill_relist_supercruise_still_silent(self):
        feed(self.h, ["1", "2"], datetime.datetime(2026, 11, 15, 4, 19, 29))
        self.h.sent.clear()
        self.h.note_kill("Victim")
        # History bump from the kill itself stays quiet.
        feed_flags(self.h, "1", datetime.datetime(2026, 11, 15, 4, 21, 50), ["Met", "Killed"])
        self.assertEqual(self.h.sent, [])
        self.h._gone["1"]["suppress_until"] = time.time() - 1
        enter_supercruise(self.h)
        decisions = capture_decisions(self.h)
        feed_flags(self.h, "1", datetime.datetime(2026, 11, 15, 4, 24, 2), ["Met", "Killed"])
        self.assertEqual(self.h.sent, [])
        self.assertIn(("1", False, "kill_relist_supercruise"), decisions)

    def test_startup_baseline_then_new_killed_flag_is_a_kill(self):
        # Plugin started while they were already listed without Killed.
        # A later Killed on that row is a kill that just happened.
        folder = tempfile.mkdtemp()
        self.h._resolved_history_dir = folder
        self.h.commander_history_dir = folder
        write_history(
            folder,
            [{"CommanderID": 1, "Epoch": epoch(datetime.datetime(2026, 11, 3, 1, 0)), "Interactions": ["Met"]}],
            1796616760.5,
        )
        self.h.aggregated_commanders_load()
        location.add_instance("1", state=0, system="Sol")
        location.instance["1"]["here"] = True
        decisions = capture_decisions(self.h)
        feed_flags(self.h, "1", datetime.datetime(2026, 11, 3, 1, 1), ["Met", "Killed"])
        self.assertEqual(self.h.sent, [])
        self.assertFalse(present("1"))
        self.assertIn(("1", False, "kill"), decisions)


if __name__ == "__main__":
    unittest.main()
