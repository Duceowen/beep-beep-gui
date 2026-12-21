"""Scenario tests for the notification rules.

Run from the repository root:  python -m unittest discover -s tests
The EDMC-only modules are replaced with small stand-ins, so no game or EDMC is needed.
"""
import datetime
import json
import logging
import os
import sys
import tempfile
import time
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def _stub(name, **attrs):
    mod = types.ModuleType(name)
    mod.__dict__.update(attrs)
    sys.modules[name] = mod
    return mod


class _Config:
    def get_config(self, key, default=None):
        return default

    def set_config(self, key, value):
        pass

    def save_config(self):
        pass


class _Log:
    def __getattr__(self, name):
        return lambda *a, **k: None


_stub("beep_beep_config", config=_Config())
_stub("logutil", log=_Log())
logging.disable(logging.CRITICAL)

import commander_history as ch  # noqa: E402
from commander_history import location  # noqa: E402


def epoch(when: datetime.datetime) -> int:
    return int((when - datetime.datetime(1601, 1, 1)).total_seconds())


def fresh_history(session=datetime.datetime(2026, 11, 3, 0, 0, 0)):
    location.__init__()
    h = ch.CommanderHistoryManager()
    h.plugin_dir = tempfile.mkdtemp()
    h.instance_seen_path = os.path.join(h.plugin_dir, "instance_seen.json")
    h.json_file_path = os.path.join(h.plugin_dir, "seen.json")
    h.kill_tally_path = os.path.join(h.plugin_dir, "kill_tally.json")
    h._kill_tally = {}
    h.seen_data = {}
    h.set_session_start(session)
    h._batch_until = 0
    sent = []
    h._sound_listener = lambda infos: sent.append([i["commander_id"] for i in infos])
    h.sent = sent
    return h


def add_row(h, cid, name, **kw):
    row = {"commander_id": cid, "name": name, "sound": "neutral",
           "last_seen": "2026-11-03T00:00:00", "seen_count": 1, "kills": 0}
    row.update(kw)
    h.seen_data[cid] = row


def left_at(h, cid):
    return h._gone.get(cid, {}).get("left_at")


def suppressed_until(h, cid):
    return h._gone.get(cid, {}).get("suppress_until")


def present(cid):
    return bool(location.instance.get(cid, {}).get("here"))


def feed(h, cmdr_ids, when):
    """One CommanderHistory update listing these commanders as met at `when`."""
    entries = [{"CommanderID": int(c), "Interactions": ["Met"], "Epoch": epoch(when) + i}
               for i, c in enumerate(cmdr_ids)]
    h.aggregate_most_recent_commanders = lambda first_run=False: {"Interactions": entries}
    h.aggregated_commanders()


class Arrivals(unittest.TestCase):
    def test_new_commander_in_normal_space_beeps(self):
        h = fresh_history()
        add_row(h, "11", "NewPerson")
        location.system, location.state = "Sol", 0
        feed(h, ["11"], datetime.datetime(2026, 11, 3, 1, 5))
        self.assertEqual(h.sent, [["11"]])

    def test_refresh_of_present_commander_is_silent_and_stays(self):
        h = fresh_history()
        add_row(h, "10", "Stayer")
        location.system, location.state = "Sol", 0
        location.add_instance("10", state=0, system="Sol")
        location.instance["10"]["here"] = True
        feed(h, ["10"], datetime.datetime(2026, 11, 3, 1, 0))
        self.assertTrue(present("10"))
        self.assertEqual(h.sent, [])
        self.assertIsNone(left_at(h, "10"))


class Supercruise(unittest.TestCase):
    def setUp(self):
        self.h = fresh_history()
        for cid, name in [("1", "Friend"), ("2", "Other")]:
            add_row(self.h, cid, name)
            location.add_instance(cid, state=0, system="Sol")
            location.instance[cid]["here"] = True
            self.h._visit[cid] = None
        location.system, location.state = "Sol", 0
        location.set(1, "Sol", "SupercruiseEntry")
        location.leave_instance()
        self.h.remember_leave_snapshot()
        self.h.note_instance_reset()

    def test_supercruise_relist_of_people_you_left_is_silent(self):
        location.state = 1
        feed(self.h, ["1", "2"], datetime.datetime(2026, 11, 3, 1, 28))
        self.assertEqual(self.h.sent, [])

    def test_rebuilding_the_snapshot_refreshes_its_timestamp(self):
        location.leave_snapshot_at = 0.0
        self.h.remember_leave_snapshot()
        self.assertGreater(location.leave_snapshot_at, 0.0)

    def test_new_commander_in_supercruise_beeps(self):
        add_row(self.h, "3", "Arrives")
        location.state = 1
        feed(self.h, ["3"], datetime.datetime(2026, 11, 3, 1, 28))
        self.assertEqual(self.h.sent, [["3"]])

    def test_commander_first_heard_in_supercruise_is_dropped_on_drop_out(self):
        add_row(self.h, "3", "Arrives")
        location.state = 1
        feed(self.h, ["3"], datetime.datetime(2026, 11, 3, 1, 28))
        self.h._log_presence_changes()  # the worker tick that records supercruise arrivals
        self.assertTrue(present("3"))
        location.set(0, "Sol", "SupercruiseExit")
        self.h.drop_supercruise_arrivals()
        self.assertFalse(present("3"))

    def test_drop_in_keeps_people_left_behind_silent(self):
        location.state = 1
        feed(self.h, ["1", "2"], datetime.datetime(2026, 11, 3, 1, 28))
        self.assertEqual(self.h.sent, [])
        location.set(0, "Sol", "SupercruiseExit")
        self.h.drop_supercruise_arrivals()
        feed(self.h, ["1", "2"], datetime.datetime(2026, 11, 3, 1, 29))
        self.assertEqual(self.h.sent, [])

    def test_removal_at_supercruise_entry_is_not_a_departure(self):
        self.assertIsNone(left_at(self.h, "1"))
        self.assertIsNone(left_at(self.h, "2"))


class InterdictionDrop(unittest.TestCase):
    def test_indicted_target_stays_in_the_instance(self):
        h = fresh_history()
        add_row(h, "501", "Target")
        add_row(h, "502", "Bystander")
        location.system, location.state = "Shinrarta Dezhra", 1
        feed(h, ["501", "502"], datetime.datetime(2026, 11, 3, 1, 28))
        h._log_presence_changes()
        self.assertTrue(present("501"))
        self.assertTrue(present("502"))
        location.interdiction("Target")
        location.set(0, "Shinrarta Dezhra", "SupercruiseExit")
        h.drop_supercruise_arrivals()
        self.assertTrue(present("501"))
        self.assertFalse(present("502"))


class InterdictionCooldown(unittest.TestCase):
    def test_win_starts_the_timer_at_the_drop(self):
        h = fresh_history()
        add_row(h, "501", "Target")
        location.system, location.state = "Shinrarta Dezhra", 1
        feed(h, ["501"], datetime.datetime(2026, 11, 3, 1, 28))
        h._log_presence_changes()
        calls = []
        h.subscribe_cooldown(lambda name, cid, seconds: calls.append((name, cid, seconds)))
        location.interdiction("Target")
        location.interdiction_cooldown = 60.0
        location.interdiction_win = True
        location.set(0, "Shinrarta Dezhra", "SupercruiseExit")
        h.drop_supercruise_arrivals()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "Target")
        self.assertEqual(calls[0][1], "501")
        self.assertEqual(calls[0][2], 60.0)
        self.assertFalse(location.interdiction_win)

    def test_incoming_submitted_interdiction_uses_the_explicit_ten_seconds(self):
        h = fresh_history()
        add_row(h, "502", "Interdictor")
        location.system, location.state = "Shinrarta Dezhra", 1
        feed(h, ["502"], datetime.datetime(2026, 11, 3, 1, 28))
        h._log_presence_changes()
        calls = []
        h.subscribe_cooldown(lambda name, cid, seconds: calls.append((name, cid, seconds)))
        location.interdiction("Interdictor")
        location.interdiction_cooldown = 10.0
        location.interdiction_win = False
        location.interdiction_self = True
        location.set(0, "Shinrarta Dezhra", "SupercruiseExit")
        h.drop_supercruise_arrivals()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "Interdictor")
        self.assertEqual(calls[0][2], 10.0)
        self.assertFalse(location.interdiction_self)

    def test_incoming_fought_interdiction_uses_sixty_seconds(self):
        h = fresh_history()
        add_row(h, "502", "Interdictor")
        location.system, location.state = "Shinrarta Dezhra", 1
        feed(h, ["502"], datetime.datetime(2026, 11, 3, 1, 28))
        h._log_presence_changes()
        calls = []
        h.subscribe_cooldown(lambda name, cid, seconds: calls.append((name, cid, seconds)))
        location.interdiction("Interdictor")
        location.interdiction_cooldown = 60.0
        location.interdiction_win = False
        location.interdiction_self = True
        location.set(0, "Shinrarta Dezhra", "SupercruiseExit")
        h.drop_supercruise_arrivals()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][2], 60.0)

    def test_commander_following_into_supercruise_stays_silent(self):
        h = fresh_history()
        add_row(h, "4760318", "Max Falcon10")
        location.system, location.state = "Sorbago", 0
        feed(h, ["4760318"], datetime.datetime(2026, 11, 19, 1, 23))
        h._log_presence_changes()
        self.assertEqual(h.sent, [["4760318"]])

        # StartJump stages the next listing; SupercruiseEntry commits it.
        h.note_transition_pending("Supercruise")
        feed(h, ["4760318"], datetime.datetime(2026, 11, 19, 1, 24))
        h.remember_leave_snapshot()
        location.leave_instance()
        h.note_instance_reset()
        # The supercruise re-list of someone you left behind is not a beep.
        self.assertEqual(h.sent, [["4760318"]])

    def test_relist_after_a_real_presence_gap_beeps(self):
        h = fresh_history()
        add_row(h, "4760318", "Max Falcon10")
        location.system, location.state = "Sorbago", 0
        feed(h, ["4760318"], datetime.datetime(2026, 11, 19, 0, 57))
        h._log_presence_changes()
        self.assertEqual(h.sent, [["4760318"]])

        # Drop out of supercruise without leaving them behind.
        location.set(1, "Sorbago", "SupercruiseEntry")
        location.leave_instance()
        h.remember_leave_snapshot()
        location.leave_snapshot.discard("4760318")
        h.note_instance_reset()
        location.set(0, "Sorbago", "SupercruiseExit")
        h.drop_supercruise_arrivals()
        h._log_presence_changes()
        self.assertFalse(present("4760318"))

        # They reappear two minutes later. A supercruise drop leaves no departure
        # record, so only the presence-gap marker tracks the real absence.
        h._presence_removed_at["4760318"] = time.time() - 120
        h._gone.get("4760318", {}).pop("left_at", None)
        feed(h, ["4760318"], datetime.datetime(2026, 11, 19, 1, 0))
        self.assertEqual(h.sent, [["4760318"], ["4760318"]])

    def test_history_absence_reports_a_departed_target(self):
        h = fresh_history()
        departed = []
        h.subscribe_cooldown_left(departed.append)
        h._history_listed = {"501", "502"}
        h._track_history_absence([{"CommanderID": 502}])
        self.assertEqual(departed, ["501"])

    def test_incoming_interdiction_does_not_start_the_timer(self):
        h = fresh_history()
        add_row(h, "501", "Target")
        location.system, location.state = "Shinrarta Dezhra", 1
        feed(h, ["501"], datetime.datetime(2026, 11, 3, 1, 28))
        h._log_presence_changes()
        calls = []
        h.subscribe_cooldown(lambda name, cid, seconds: calls.append((name, cid, seconds)))
        location.interdiction("Target")
        location.interdiction_cooldown = 60.0
        location.interdiction_win = False
        location.set(0, "Shinrarta Dezhra", "SupercruiseExit")
        h.drop_supercruise_arrivals()
        self.assertEqual(calls, [])


class KillsAndEscapes(unittest.TestCase):
    def test_kill_removes_victim_and_leaves_others(self):
        h = fresh_history()
        add_row(h, "1", "Victim")
        add_row(h, "2", "Friend")
        for cid in ("1", "2"):
            location.add_instance(cid, state=0, system="Sol")
            location.instance[cid]["here"] = True
        h.note_kill("victim")
        self.assertFalse(present("1"))
        self.assertTrue(present("2"))
        self.assertIsNotNone(suppressed_until(h, "1"))

    def test_kill_matches_an_earlier_name(self):
        h = fresh_history()
        add_row(h, "9", "NewName")
        h.seen_data["9"]["aliases"] = ["OldName"]
        location.add_instance("9", state=0, system="Sol")
        location.instance["9"]["here"] = True
        h.note_kill("oldname")
        self.assertFalse(present("9"))

    def test_escape_removes_target(self):
        h = fresh_history()
        add_row(h, "5", "Runner")
        location.add_instance("5", state=0, system="Sol")
        location.instance["5"]["here"] = True
        h.note_escape("runner")
        self.assertFalse(present("5"))

    def test_respawn_inside_window_is_suppressed_then_announced(self):
        h = fresh_history()
        add_row(h, "1", "Victim")
        location.system, location.state = "Sol", 0
        h.note_kill("victim")
        # inside the 30 s window: the update is ignored
        h._gone["1"]["suppress_until"] = time.time() + 30
        feed(h, ["1"], datetime.datetime(2026, 11, 3, 1, 5))
        self.assertEqual(h.sent, [])
        # after the window: a new sighting is announced
        h._gone["1"].pop("suppress_until", None)
        feed(h, ["1"], datetime.datetime(2026, 11, 3, 1, 6))
        self.assertEqual(h.sent, [["1"]])


def enter_supercruise(h, system=None):
    """StartJump then SupercruiseEntry, the same order as the journal."""
    system = system or location.system or "Sol"
    location.set(1, system, "StartJump")
    location.jump()
    h.note_transition_pending("Supercruise")
    location.set(1, system, "SupercruiseEntry")
    location.leave_instance()
    h.remember_leave_snapshot()
    h.note_instance_reset()


class KillReturnAfterSupercruise(unittest.TestCase):
    """BowserJR was killed, then supercruise, then CommanderHistory listed them
    again. That return must beep. The same return in normal space already did.
    A commander who was not killed must not start beeping on a repeat listing.
    """

    def setUp(self):
        self.h = fresh_history()
        add_row(self.h, "1", "BowserJR")
        add_row(self.h, "2", "Friend")
        location.system, location.state = "Sol", 0
        feed(self.h, ["1", "2"], datetime.datetime(2026, 11, 15, 4, 19, 29))
        self.assertEqual(self.h.sent, [["1", "2"]])
        self.h.sent.clear()
        self.h.note_kill("BowserJR")
        self.assertNotIn("1", self.h.machine.announced)
        self.assertIn("2", self.h.machine.announced)

    def test_suppress_window_stays_quiet(self):
        feed(self.h, ["1"], datetime.datetime(2026, 11, 15, 4, 21, 50))
        self.assertEqual(self.h.sent, [])
        self.assertFalse(present("1"))

    def test_return_while_still_in_supercruise_stays_silent(self):
        feed(self.h, ["1"], datetime.datetime(2026, 11, 15, 4, 21, 50))
        self.assertEqual(self.h.sent, [])
        self.h._gone["1"]["suppress_until"] = time.time() - 1
        enter_supercruise(self.h)
        self.assertTrue(location.instance_reset_pending)
        self.assertNotIn("1", self.h.machine.announced)
        self.assertFalse(self.h._gone.get("1", {}).get("departed"))
        feed(self.h, ["1", "2"], datetime.datetime(2026, 11, 15, 4, 24, 2))
        # The killed commander is left behind in the old instance. The game
        # re-lists them in supercruise; that is not a return.
        self.assertEqual(self.h.sent, [])
        self.h.sent.clear()
        feed(self.h, ["1", "2"], datetime.datetime(2026, 11, 15, 4, 25, 0))
        self.assertEqual(self.h.sent, [])

    def test_return_after_supercruise_exit_beeps_once(self):
        self.h._gone["1"].pop("suppress_until", None)
        enter_supercruise(self.h)
        location.set(0, "Sol", "SupercruiseExit")
        self.h.drop_supercruise_arrivals()
        feed(self.h, ["1", "2"], datetime.datetime(2026, 11, 15, 4, 24, 2))
        self.assertEqual(self.h.sent, [])
        self.assertFalse(present("1"))
        location.last_drop_ts -= 31
        feed(self.h, ["1", "2"], datetime.datetime(2026, 11, 15, 4, 26, 0))
        self.assertEqual(self.h.sent, [["1"]])
        self.assertTrue(present("1"))
        self.h.sent.clear()
        feed(self.h, ["1", "2"], datetime.datetime(2026, 11, 15, 4, 27, 0))
        self.assertEqual(self.h.sent, [])

    def test_supercruise_during_the_kill_window_does_not_beep(self):
        location.set(1, "Sol", "StartJump")
        location.jump()
        self.h.note_transition_pending("Supercruise")
        feed(self.h, ["1", "2"], datetime.datetime(2026, 11, 15, 4, 21, 50))
        location.set(1, "Sol", "SupercruiseEntry")
        location.leave_instance()
        self.h.remember_leave_snapshot()
        self.h.note_instance_reset()
        # Both were in the instance you left, so the supercruise re-list is not
        # a beep - the killed commander stays quiet too.
        self.assertEqual(self.h.sent, [])
        self.assertNotIn("1", self.h.machine.announced)
        self.h._gone["1"]["suppress_until"] = time.time() - 1
        feed(self.h, ["1", "2"], datetime.datetime(2026, 11, 15, 4, 24, 2))
        # Still in supercruise: a re-list of the killed commander is not a return.
        self.assertEqual(self.h.sent, [])
        self.h.sent.clear()
        feed(self.h, ["1"], datetime.datetime(2026, 11, 15, 4, 25, 0))
        self.assertEqual(self.h.sent, [])

    def test_kill_then_supercruise_timeout_stays_silent(self):
        # Bilowik, 17 Dec: kill, suppress 30 s, StartJump, history row staged,
        # 5 s pending timeout commits it. The old code beeped new_arrival.
        self.h._gone["1"]["suppress_until"] = time.time() - 1
        location.set(1, "Sol", "StartJump")
        location.jump()
        self.h.note_transition_pending("Supercruise")
        feed(self.h, ["1"], datetime.datetime(2026, 11, 15, 4, 21, 50))
        self.h.machine.pending_since = time.monotonic() - 10
        self.h.release_stale_pending()
        self.assertEqual(self.h.sent, [])

    def test_return_in_normal_space_still_beeps_once(self):
        self.h._gone["1"]["suppress_until"] = time.time() + 30
        feed(self.h, ["1"], datetime.datetime(2026, 11, 15, 4, 21, 50))
        self.assertEqual(self.h.sent, [])
        self.h._gone["1"].pop("suppress_until", None)
        feed(self.h, ["1"], datetime.datetime(2026, 11, 15, 4, 24, 2))
        self.assertEqual(self.h.sent, [["1"]])
        self.h.sent.clear()
        feed(self.h, ["1", "2"], datetime.datetime(2026, 11, 15, 4, 25, 0))
        self.assertEqual(self.h.sent, [])
        self.assertTrue(present("2"))

    def test_friend_listed_again_after_supercruise_stays_silent(self):
        enter_supercruise(self.h)
        feed(self.h, ["2"], datetime.datetime(2026, 11, 15, 4, 24, 2))
        self.assertEqual(self.h.sent, [])
        location.set(0, "Sol", "SupercruiseExit")
        self.h.drop_supercruise_arrivals()
        location.last_drop_ts -= 31
        feed(self.h, ["2"], datetime.datetime(2026, 11, 15, 4, 26, 0))
        self.assertEqual(self.h.sent, [])

    def test_kill_after_interdiction_drop_then_supercruise_stays_silent(self):
        # The fight in the log: interdiction, drop, kill, later supercruise, return.
        h = fresh_history()
        add_row(h, "1", "BowserJR")
        add_row(h, "2", "Friend")
        location.system, location.state = "Sol", 0
        feed(h, ["1", "2"], datetime.datetime(2026, 11, 15, 4, 19, 29))
        h.sent.clear()
        location.interdiction("BowserJR")
        location.set(0, "Sol", "SupercruiseExit")
        h.drop_supercruise_arrivals()
        h.sent.clear()
        h.note_kill("BowserJR")
        h._gone["1"]["suppress_until"] = time.time() - 1
        if location.last_drop_ts is not None:
            location.last_drop_ts -= 120
        enter_supercruise(h)
        feed(h, ["1", "2"], datetime.datetime(2026, 11, 15, 4, 24, 2))
        # In supercruise the game re-lists the killed commander; that is not a return.
        self.assertEqual(h.sent, [])
        h.sent.clear()
        feed(h, ["1"], datetime.datetime(2026, 11, 15, 4, 25, 0))
        self.assertEqual(h.sent, [])

    def test_relist_of_left_behind_target_is_not_an_escape(self):
        # The target was in the instance you left. The supercruise re-list of
        # that instance is not evidence that they are in supercruise with you.
        h = fresh_history()
        add_row(h, "5", "Runner")
        location.system, location.state = "Sol", 0
        feed(h, ["5"], datetime.datetime(2026, 11, 15, 4, 19, 29))
        h.sent.clear()
        h._watch_escaped_target("Runner")
        enter_supercruise(h)
        feed(h, ["5"], datetime.datetime(2026, 11, 15, 4, 24, 2))
        self.assertEqual(h.sent, [])
        # Once the leave-snapshot window is over, a persistent listing counts.
        location.leave_snapshot_at -= 30
        feed(h, ["5"], datetime.datetime(2026, 11, 15, 4, 25, 0))
        self.assertEqual(h.sent, [["5"]])

    def test_escape_return_after_supercruise_beeps_once(self):
        h = fresh_history()
        add_row(h, "5", "Runner")
        location.system, location.state = "Sol", 0
        feed(h, ["5"], datetime.datetime(2026, 11, 15, 4, 19, 29))
        h.sent.clear()
        h.note_escape("Runner")
        h._gone["5"].pop("suppress_until", None)
        enter_supercruise(h)
        feed(h, ["5"], datetime.datetime(2026, 11, 15, 4, 24, 2))
        self.assertEqual(h.sent, [["5"]])
        h.sent.clear()
        feed(h, ["5"], datetime.datetime(2026, 11, 15, 4, 25, 0))
        self.assertEqual(h.sent, [])


class DropOutOrder(unittest.TestCase):
    def test_arrival_just_before_drop_out_is_still_dropped(self):
        h = fresh_history()
        location.system, location.state = "Sol", 0
        location.set(1, "Sol", "SupercruiseEntry")
        location.leave_instance()
        h.remember_leave_snapshot()
        h.note_instance_reset()
        add_row(h, "3", "LateArrival")
        location.state = 1
        feed(h, ["3"], datetime.datetime(2026, 11, 3, 1, 28))
        # no worker tick here: the drop-out is handled first, as in load.py
        h.record_presence_now()
        location.set(0, "Sol", "SupercruiseExit")
        h.drop_supercruise_arrivals()
        self.assertFalse(present("3"))

    def test_arrival_between_start_jump_and_entry_is_still_dropped(self):
        h = fresh_history()
        location.system, location.state = "Sol", 0
        add_row(h, "3", "Roookie Mistake")
        location.set(1, "Sol", "StartJump")
        feed(h, ["3"], datetime.datetime(2026, 11, 3, 1, 28))
        self.assertTrue(present("3"))
        location.set(1, "Sol", "SupercruiseEntry")
        location.leave_instance()
        h.remember_leave_snapshot()
        h.note_instance_reset()
        # First heard during the jump: a supercruise arrival, not someone left behind.
        self.assertNotIn("3", location.leave_snapshot)
        self.assertIn("3", location.supercruise_arrivals)
        location.set(0, "Sol", "SupercruiseExit")
        h.drop_supercruise_arrivals()
        self.assertFalse(present("3"))
        h.sent.clear()
        feed(h, ["3"], datetime.datetime(2026, 11, 3, 1, 29))
        self.assertEqual(h.sent, [])


class StaleAnnouncementAfterSupercruise(unittest.TestCase):
    """A commander beeped earlier, then unheard for over 10 minutes, then gone
    into supercruise with you. Their id must not survive the supercruise commit
    as "already announced", or their return is silenced as a refresh."""

    def test_stale_announced_commander_returning_in_supercruise_beeps(self):
        h = fresh_history()
        location.system, location.state = "Sol", 0
        add_row(h, "12", "Blubpotato")
        location.add_instance("12", state=0, system="Sol")
        location.instance["12"]["here"] = True
        h.machine.note_announced("12")
        h._visit["12"] = time.monotonic() - 1200  # not heard for 20 minutes
        enter_supercruise(h, "Sol")
        h._log_presence_changes()  # the worker tick that records the removal
        self.assertNotIn("12", h.machine.announced)
        # Re-listed in supercruise, well after the re-add window.
        location.state = 1
        feed(h, ["12"], datetime.datetime(2026, 11, 16, 21, 17, 0))
        self.assertEqual(h.sent, [["12"]])

    def test_announced_commander_still_left_behind_stays_silent(self):
        h = fresh_history()
        location.system, location.state = "Sol", 0
        add_row(h, "13", "Recent")
        location.add_instance("13", state=0, system="Sol")
        location.instance["13"]["here"] = True
        h.machine.note_announced("13")
        h._visit["13"] = time.monotonic() - 30  # heard a moment ago
        enter_supercruise(h, "Sol")
        h._log_presence_changes()
        self.assertIn("13", location.leave_snapshot)
        location.state = 1
        feed(h, ["13"], datetime.datetime(2026, 11, 16, 21, 17, 0))
        self.assertEqual(h.sent, [])


class LongSupercruiseRelist(unittest.TestCase):
    def test_left_behind_commander_relisted_later_in_supercruise_is_silent(self):
        h = fresh_history()
        location.system, location.state = "Sol", 0
        add_row(h, "7", "Stayer")
        location.add_instance("7", state=0, system="Sol")
        location.instance["7"]["here"] = True
        h._visit["7"] = None
        location.set(1, "Sol", "SupercruiseEntry")
        location.leave_instance()
        h.remember_leave_snapshot()
        h.note_instance_reset()
        # the first worker tick after entry, then a re-list about a minute later
        feed(h, ["7"], datetime.datetime(2026, 11, 3, 1, 28))
        h.sent.clear()
        feed(h, ["7"], datetime.datetime(2026, 11, 3, 1, 29))
        self.assertEqual(h.sent, [])

    def test_long_met_gap_on_left_behind_commander_beeps_once(self):
        h = fresh_history()
        location.system, location.state = "Sol", 0
        add_row(h, "794593", "Lackedlightning", last_seen="2026-11-09T04:24:17")
        location.add_instance("794593", state=0, system="Sol")
        location.instance["794593"]["here"] = True
        feed(h, ["794593"], datetime.datetime(2026, 11, 9, 4, 24, 18))
        h.sent.clear()
        location.set(1, "Sol", "SupercruiseEntry")
        location.leave_instance()
        h.remember_leave_snapshot()
        h.note_instance_reset()
        # The row stayed listed. The next Met epoch is 32 minutes later.
        feed(h, ["794593"], datetime.datetime(2026, 11, 9, 4, 56, 47))
        self.assertEqual(h.sent, [["794593"]])
        h.sent.clear()
        # Later refreshes of the returned commander stay silent.
        feed(h, ["794593"], datetime.datetime(2026, 11, 9, 4, 57, 36))
        feed(h, ["794593"], datetime.datetime(2026, 11, 9, 5, 3, 38))
        self.assertEqual(h.sent, [])
        self.assertTrue(present("794593"))

    def test_ten_minute_gap_on_left_behind_commander_is_silent(self):
        h = fresh_history()
        location.system, location.state = "Sol", 0
        add_row(h, "9", "BriefReturn", last_seen="2026-11-09T04:24:17")
        location.add_instance("9", state=0, system="Sol")
        location.instance["9"]["here"] = True
        feed(h, ["9"], datetime.datetime(2026, 11, 9, 4, 24, 18))
        h.sent.clear()
        location.set(1, "Sol", "SupercruiseEntry")
        location.leave_instance()
        h.remember_leave_snapshot()
        h.note_instance_reset()
        # Ten minutes is inside the normal history refresh band, so stay quiet.
        feed(h, ["9"], datetime.datetime(2026, 11, 9, 4, 34, 18))
        self.assertEqual(h.sent, [])

    def test_long_met_gap_while_still_present_is_silent(self):
        h = fresh_history()
        location.system, location.state = "Sol", 0
        add_row(h, "7", "DockAFK", last_seen="2026-11-09T04:24:17")
        location.add_instance("7", state=0, system="Sol")
        location.instance["7"]["here"] = True
        feed(h, ["7"], datetime.datetime(2026, 11, 9, 4, 24, 18))
        h.sent.clear()
        location.set(1, "Sol", "SupercruiseEntry")
        location.leave_instance()
        h.remember_leave_snapshot()
        h.note_instance_reset()
        # The row is re-listed while they are still in the instance.
        location.add_instance("7", state=1, system="Sol")
        location.instance["7"]["here"] = True
        feed(h, ["7"], datetime.datetime(2026, 11, 9, 4, 56, 47))
        self.assertEqual(h.sent, [])


class StartupInSupercruise(unittest.TestCase):
    """EDMC restarted while the journal says you are in supercruise, but the saved
    instance list cannot be restored. The synthesized StartUp must resume supercruise."""

    def test_journal_supercruise_resumes_even_without_saved_list(self):
        h = fresh_history()
        h.restore_instance_seen("Deciat", True)
        self.assertTrue(h.take_resume_supercruise())

    def test_commander_jumping_into_supercruise_beeps(self):
        h = fresh_history()
        location.system, location.state = "Deciat", 1
        add_row(h, "12162006", "Odyssey Cyprust")
        feed(h, ["12162006"], datetime.datetime(2026, 11, 9, 5, 39, 3))
        self.assertEqual(h.sent, [["12162006"]])

    def test_normal_space_startup_does_not_resume_supercruise(self):
        h = fresh_history()
        h.restore_instance_seen("Deciat", False)
        self.assertFalse(h.take_resume_supercruise())


class LoadWindowWithDeliveryLag(unittest.TestCase):
    """Real: LoadGame at 23:28:37 (journal), EDMC delivered it at 23:28:44.7, and a new
    commander was heard at 23:28:50.9 (about 14 s after the load) and was not announced."""

    def test_arrival_about_14s_after_load_is_announced(self):
        from unittest import mock
        h = fresh_history(session=datetime.datetime(2026, 11, 3, 17, 35, 56))
        location.system, location.state = "Crucis Sector EQ-Y b4", 0
        add_row(h, "77", "Newcomer")
        h.aggregate_most_recent_commanders = lambda first_run=False: {"Interactions": [
            {"CommanderID": 77, "Interactions": ["Met"],
             "Epoch": epoch(datetime.datetime(2026, 11, 3, 23, 28, 50))}]}
        now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        loadgame = (now - datetime.timedelta(seconds=7.7)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with mock.patch.object(ch.time, "monotonic", return_value=1000.0):
            h.clear_presence(loadgame)
        # the worker tick about 6.2 s after delivery, which is about 14 s after the load
        with mock.patch.object(ch.time, "monotonic", return_value=1006.2):
            h.aggregated_commanders()
        self.assertEqual(h.sent, [["77"]])


class DeathAfterKillInInstance(unittest.TestCase):
    """Real: Nostromo was in your instance, you killed them, then you died. The re-list
    after the death must not announce them as a new arrival in the instance you respawn in."""

    def test_killed_commander_relisted_after_your_death_is_silent(self):
        h = fresh_history()
        location.system, location.state = "Shinrarta Dezhra", 0
        add_row(h, "9", "USCSS-Nostromo")
        location.add_instance("9", state=0, system="Shinrarta Dezhra")
        location.instance["9"]["here"] = True
        h._visit["9"] = None
        h.note_kill("USCSS-Nostromo")
        self.assertFalse(present("9"))
        h._gone["9"].pop("suppress_until", None)  # test the death rule, not the kill window
        location.set(0, "Shinrarta Dezhra", "Died")
        location.leave_instance(record_departures=False, after_death=True)
        h.forget_instance()
        h.note_instance_reset()
        h.sent.clear()
        feed(h, ["9"], datetime.datetime(2026, 11, 3, 23, 59, 37))
        self.assertEqual(h.sent, [])


class InterdictionUnknownTarget(unittest.TestCase):
    def test_unresolved_target_is_kept_when_rows_are_unknown(self):
        h = fresh_history()
        add_row(h, "501", "unknown")
        add_row(h, "502", "unknown")
        add_row(h, "503", "Bystander")
        location.system, location.state = "Shinrarta Dezhra", 1
        feed(h, ["501", "502", "503"], datetime.datetime(2026, 11, 3, 1, 28))
        h._log_presence_changes()
        location.interdiction("Korvin Amberskiy")
        location.set(0, "Shinrarta Dezhra", "SupercruiseExit")
        h.drop_supercruise_arrivals()
        self.assertTrue(present("501"))
        self.assertTrue(present("502"))
        self.assertFalse(present("503"))


class RestartInSupercruise(unittest.TestCase):
    def saved_visit(self, members):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "instance_seen.json")
        now = time.time()
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"session_start": "2026-11-03T00:00:00", "system": "Sol",
                       "members": members, "recent": {m: now for m in members}}, handle)
        return path

    def restore(self, path, in_supercruise):
        location.__init__()
        h = ch.CommanderHistoryManager()
        h.plugin_dir = os.path.dirname(path)
        h.instance_seen_path = path
        h.set_session_start(datetime.datetime(2026, 11, 3, 0, 0, 0))
        h.restore_instance_seen("Sol", in_supercruise=in_supercruise)
        return h

    def test_restart_in_supercruise_marks_nobody_present(self):
        self.restore(self.saved_visit(["101", "102"]), in_supercruise=True)
        self.assertFalse(present("101"))
        self.assertFalse(present("102"))
        self.assertEqual(location.state, 1)
        self.assertEqual(set(location.leave_snapshot), {"101", "102"})

    def test_restart_in_supercruise_relist_stays_silent_at_drop_in(self):
        h = self.restore(self.saved_visit(["101", "102"]), in_supercruise=True)
        h.sent = []
        h._sound_listener = lambda infos: h.sent.append([i["commander_id"] for i in infos])
        h._batch_until = 0
        for cid in ("101", "102"):
            h.seen_data[cid] = {"commander_id": cid, "name": cid, "sound": "neutral",
                                "last_seen": "2026-11-03T00:00:00", "seen_count": 1, "kills": 0}
        feed(h, ["101", "102"], datetime.datetime(2026, 11, 3, 1, 0))
        self.assertEqual(h.sent, [])
        self.assertTrue(h.take_resume_supercruise())
        location.set(0, "Sol", "SupercruiseExit")
        h.drop_supercruise_arrivals()
        feed(h, ["101", "102"], datetime.datetime(2026, 11, 3, 1, 2))
        self.assertEqual(h.sent, [])

    def test_restart_in_normal_space_marks_recent_present(self):
        self.restore(self.saved_visit(["101"]), in_supercruise=False)
        self.assertTrue(present("101"))
        self.assertNotEqual(location.state, 1)

    def test_journal_says_supercruise_entry(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "Journal.2026-11-03T000000.01.log")
        lines = [
            {"event": "LoadGame", "StarSystem": "Sol", "timestamp": "2026-11-03T00:00:00Z"},
            {"event": "SupercruiseEntry", "StarSystem": "Sol", "timestamp": "2026-11-03T00:10:00Z"},
        ]
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(json.dumps(x) for x in lines) + "\n")
        self.assertTrue(ch.read_in_supercruise(d))
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"event": "SupercruiseExit", "StarSystem": "Sol",
                                     "timestamp": "2026-11-03T00:11:00Z"}) + "\n")
        self.assertFalse(ch.read_in_supercruise(d))

class StartJumpAtRestart(unittest.TestCase):
    def journal(self, lines):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "Journal.2026-11-03T000000.01.log")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(json.dumps(x) for x in lines) + "\n")
        return d

    def test_supercruise_jump_started_counts_as_supercruise(self):
        d = self.journal([
            {"event": "LoadGame", "StarSystem": "Sol", "timestamp": "2026-11-03T00:00:00Z"},
            {"event": "SupercruiseExit", "StarSystem": "Sol", "timestamp": "2026-11-03T00:05:00Z"},
            {"event": "StartJump", "JumpType": "Supercruise", "timestamp": "2026-11-03T00:06:00Z"},
        ])
        self.assertTrue(ch.read_in_supercruise(d))

    def test_exit_after_the_jump_counts_as_normal_space(self):
        d = self.journal([
            {"event": "StartJump", "JumpType": "Supercruise", "timestamp": "2026-11-03T00:06:00Z"},
            {"event": "SupercruiseExit", "StarSystem": "Sol", "timestamp": "2026-11-03T00:07:00Z"},
        ])
        self.assertFalse(ch.read_in_supercruise(d))

    def test_hyperspace_jump_is_not_supercruise(self):
        d = self.journal([
            {"event": "StartJump", "JumpType": "Hyperspace", "StarSystem": "Kivah", "timestamp": "2026-11-03T00:06:00Z"},
        ])
        self.assertFalse(ch.read_in_supercruise(d))

class UnknownSystemDoesNotOverwrite(unittest.TestCase):
    def test_no_flush_while_system_is_unknown(self):
        h = fresh_history()
        path = h.instance_seen_path
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"session_start": "2026-11-03T00:00:00", "system": "Sol",
                       "members": ["7"], "recent": {"7": time.time()}}, handle)
        location.system = None
        h._visit = {"9": None}
        h._instance_dirty = True
        h._instance_saved_at = 0
        h.flush_instance_seen(force=True)
        with open(path, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle).get("system"), "Sol")

    def test_flush_writes_once_system_is_known(self):
        h = fresh_history()
        location.system = None
        h._visit = {"9": None}
        h._instance_dirty = True
        h._instance_saved_at = 0
        h.flush_instance_seen(force=True)
        self.assertFalse(os.path.exists(h.instance_seen_path))
        location.system = "Sol"
        h.flush_instance_seen(force=True)
        with open(h.instance_seen_path, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle).get("system"), "Sol")

class DeathKeepsOldPeopleSilent(unittest.TestCase):
    def test_relist_after_death_is_silent_and_new_people_announce(self):
        h = fresh_history()
        add_row(h, "1", "JoshLike")
        add_row(h, "2", "Newcomer")
        location.system, location.state = "Sol", 0
        location.add_instance("1", state=0, system="Sol")
        location.instance["1"]["here"] = True
        h._visit["1"] = None
        location.leave_instance(record_departures=False)
        h.forget_instance()
        self.assertIn("1", location.leave_snapshot)
        location.state = 0
        feed(h, ["1"], datetime.datetime(2026, 11, 3, 4, 17, 38))
        self.assertEqual(h.sent, [])
        self.assertFalse(present("1"))
        feed(h, ["1", "2"], datetime.datetime(2026, 11, 3, 4, 18, 0))
        self.assertEqual(h.sent, [["2"]])

    def test_jump_after_death_clears_the_snapshot(self):
        h = fresh_history()
        location.leave_snapshot = {"1"}
        location.death_snapshot = True
        location.system = "Sol"
        location.set(1, "Vega")
        location.jump()
        self.assertEqual(location.leave_snapshot, set())
        self.assertFalse(location.death_snapshot)

class ClearSnapshotTogether(unittest.TestCase):
    def test_load_clears_supercruise_arrivals_too(self):
        h = fresh_history()
        location.system, location.state = "Sol", 1
        location.supercruise_arrivals.add("77")
        location.leave_snapshot = {"77"}
        h.clear_presence("2026-11-03T05:00:00Z")
        self.assertEqual(location.supercruise_arrivals, set())
        self.assertEqual(location.leave_snapshot, set())

    def test_jump_clears_snapshot_and_arrivals_together(self):
        h = fresh_history()
        location.supercruise_arrivals.add("77")
        location.leave_snapshot = {"77"}
        location.system = "Sol"
        location.set(1, "Vega")
        location.jump()
        self.assertEqual(location.supercruise_arrivals, set())
        self.assertEqual(location.leave_snapshot, set())

class DroppedArrivalsStayOut(unittest.TestCase):
    """Real: Valanga and BrokenWeltall were heard in supercruise, dropped at the drop-out,
    then re-added by the next normal-space update and kept showing Now."""

    def test_dropped_supercruise_arrival_is_not_re_added_by_the_next_update(self):
        h = fresh_history()
        add_row(h, "701", "Valanga")
        location.system, location.state = "Shinrarta Dezhra", 1
        location.set(1, "Shinrarta Dezhra", "SupercruiseEntry")
        location.leave_instance()
        h.remember_leave_snapshot()
        h.note_instance_reset()
        location.state = 1
        location.add_instance("701", state=1, system="Shinrarta Dezhra")
        location.instance["701"]["here"] = True
        location.supercruise_arrivals.add("701")
        h._presence_saved = {"701"}
        location.set(0, "Shinrarta Dezhra", "SupercruiseExit")
        h.drop_supercruise_arrivals()
        self.assertFalse(present("701"))
        feed(h, ["701"], datetime.datetime(2026, 11, 3, 4, 28, 6))
        self.assertFalse(present("701"))
        # Neither the drop nor the immediate re-list beeps.
        self.assertEqual(h.sent, [])

    def test_supercruise_contacts_stay_silent_on_drop(self):
        h = fresh_history()
        for cid, name in (("701", "One"), ("702", "Two")):
            add_row(h, cid, name)
        location.system, location.state = "Shinrarta Dezhra", 1
        location.set(1, "Shinrarta Dezhra", "SupercruiseEntry")
        location.leave_instance()
        h.remember_leave_snapshot()
        h.note_instance_reset()
        for cid in ("701", "702"):
            location.supercruise_arrivals.add(cid)
        h._presence_saved = {"701", "702"}
        overlays = []
        h.subscribe_overlay(lambda entries: overlays.extend(str(e.get("commander_id")) for e in entries))
        location.set(0, "Shinrarta Dezhra", "SupercruiseExit")
        h.drop_supercruise_arrivals()
        self.assertEqual(sorted(cid for group in h.sent for cid in group), [])
        self.assertEqual(sorted(overlays), [])

    def test_update_after_grace_period_shows_and_announces(self):
        h = fresh_history()
        add_row(h, "703", "Returns")
        location.system, location.state = "Shinrarta Dezhra", 0
        location.supercruise_dropped = {"703": time.time() - 60}
        feed(h, ["703"], datetime.datetime(2026, 11, 3, 4, 29, 0))
        self.assertTrue(present("703"))
        self.assertEqual(h.sent, [["703"]])

    def test_jump_lets_a_commander_be_announced_again(self):
        h = fresh_history()
        add_row(h, "702", "Back")
        location.supercruise_dropped = {"702": time.time()}
        location.system = "Shinrarta Dezhra"
        location.set(1, "Vega")
        location.jump()
        self.assertEqual(location.supercruise_dropped, {})

class ArrivalDecision(unittest.TestCase):
    def test_new_commander_outside_the_batch_beeps(self):
        h = fresh_history()
        self.assertTrue(h._decide_new_arrival("1", in_batch=False))

    def test_load_batch_is_quiet_for_a_saved_commander(self):
        h = fresh_history()
        add_row(h, "1", "Known")
        self.assertFalse(h._decide_new_arrival("1", in_batch=True))
        self.assertNotIn("1", h._announced_at)

    def test_load_batch_does_not_hide_an_unnamed_commander(self):
        h = fresh_history()
        self.assertTrue(h._decide_new_arrival("1", in_batch=True))

    def test_recent_announce_is_quiet_until_departed(self):
        h = fresh_history()
        self.assertTrue(h._decide_new_arrival("1", in_batch=False))
        self.assertFalse(h._decide_new_arrival("1", in_batch=False))
        h._gone.setdefault("1", {})["departed"] = True
        self.assertTrue(h._decide_new_arrival("1", in_batch=False))

class QuietTimeoutReturn(unittest.TestCase):
    """Real: Valanga's low wake was seen at 05:09. The quiet timeout removed them, then a
    normal-space update re-added and announced them at 05:10. They had left."""

    def setUp(self):
        self.h = fresh_history()
        add_row(self.h, "801", "Valanga")
        location.system, location.state = "Shinrarta Dezhra", 0
        location.add_instance("801", state=0, system="Shinrarta Dezhra")
        location.instance["801"]["here"] = True
        self.h._visit["801"] = time.monotonic() - 10_000
        self.h._presence_saved = {"801"}

    def test_return_after_quiet_timeout_stays_silent(self):
        self.h._expire_quiet_presence()
        self.assertTrue(present("801"))  # the quiet timeout only fades Now; presence stays
        feed(self.h, ["801"], datetime.datetime(2026, 11, 3, 5, 10, 23))
        self.assertEqual(self.h.sent, [])  # silent; the game still lists them, so Now may show

    def test_jump_lets_a_quiet_commander_announce_again(self):
        self.h._expire_quiet_presence()
        self.h.note_jump("2026-11-03T05:20:00Z")
        # A real FSD jump changes the system, which empties the instance.
        location.instance.clear()
        location.system = "Kivah"
        feed(self.h, ["801"], datetime.datetime(2026, 11, 3, 5, 21, 0))
        self.assertEqual(self.h.sent, [["801"]])

    def test_death_lets_a_quiet_commander_announce_again(self):
        self.h._expire_quiet_presence()
        self.h.forget_instance()
        self.assertNotIn("quiet_left", self.h._gone.get("801", {}))

class RelistRule(unittest.TestCase):
    def setUp(self):
        self.h = fresh_history()
        location.leave_snapshot = {"11"}
        self.now = time.time()
        location.leave_snapshot_at = self.now

    def test_supercruise_relist_of_someone_left_is_silenced(self):
        location.state = 1
        location.instance_reset_pending = True
        self.assertTrue(self.h._is_relist_silenced("11", self.now))

    def test_death_relist_of_someone_left_is_silenced(self):
        location.state = 0
        location.death_snapshot = True
        self.assertTrue(self.h._is_relist_silenced("11", self.now))

    def test_someone_not_in_the_snapshot_is_never_silenced(self):
        location.state = 1
        location.instance_reset_pending = True
        self.assertFalse(self.h._is_relist_silenced("99", self.now))

    def test_drop_grace_silences_then_releases(self):
        location.state = 0
        location.leave_snapshot = set()
        location.supercruise_dropped = {"11": self.now}
        self.assertTrue(self.h._is_relist_silenced("11", self.now + 5))
        self.assertFalse(self.h._is_relist_silenced("11", self.now + 60))

class SameSessionStart(unittest.TestCase):
    """Real: EDMC reloaded during a session (synthesized StartUp). The game re-listed everyone
    already here and they were announced, because the post-load window was never opened."""

    def test_same_session_start_opens_a_quiet_window_from_now(self):
        h = fresh_history(session=datetime.datetime(2026, 11, 3, 5, 39, 38))
        location.system, location.state = "Shinrarta Dezhra", 0
        h.clear_presence("2026-11-03T05:39:38Z")
        self.assertGreater(h._batch_until, time.monotonic() + 30)
        add_row(h, "901", "AlreadyHere")
        feed(h, ["901"], datetime.datetime(2026, 11, 3, 5, 42, 34))
        self.assertEqual(h.sent, [])
        self.assertTrue(present("901"))

class QuietReturnAfterSupercruise(unittest.TestCase):
    """Real: Defiant act and roshinator were removed by the quiet timeout at 05:50. You entered
    supercruise at 05:58 and dropped back in at 05:59, and they stayed silent."""

    def test_drop_in_after_supercruise_announces_a_quiet_removed_commander(self):
        h = fresh_history()
        add_row(h, "1001", "Defiant act")
        location.system, location.state = "Shinrarta Dezhra", 0
        location.add_instance("1001", state=0, system="Shinrarta Dezhra")
        location.instance["1001"]["here"] = True
        h._visit["1001"] = time.monotonic() - 10_000
        h._presence_saved = {"1001"}
        h._expire_quiet_presence()
        location.set(1, "Shinrarta Dezhra", "SupercruiseEntry")
        location.leave_instance()
        h.remember_leave_snapshot()
        h.note_instance_reset()
        location.set(0, "Shinrarta Dezhra", "SupercruiseExit")
        h.drop_supercruise_arrivals()
        feed(h, ["1001"], datetime.datetime(2026, 11, 3, 5, 59, 14))
        self.assertEqual(h.sent, [["1001"]])

class QuietReturnAfterHyperspace(unittest.TestCase):
    """A hyperspace jump (FSDJump) starts a new instance, so a quiet-timeout removal must not
    silence the return in the system you jumped to."""

    def test_fsd_jump_lets_a_quiet_removed_commander_announce(self):
        h = fresh_history()
        add_row(h, "1101", "Quiet")
        location.system, location.state = "Shinrarta Dezhra", 0
        location.add_instance("1101", state=0, system="Shinrarta Dezhra")
        location.instance["1101"]["here"] = True
        h._visit["1101"] = time.monotonic() - 10_000
        h._presence_saved = {"1101"}
        h._expire_quiet_presence()
        h.note_jump("2026-11-03T06:10:00Z")
        # A real FSD jump changes the system, which empties the instance.
        location.instance.clear()
        location.system = "Kivah"
        feed(h, ["1101"], datetime.datetime(2026, 11, 3, 6, 10, 30))
        self.assertEqual(h.sent, [["1101"]])

class MergedRecord(unittest.TestCase):
    def test_kill_removal_is_not_a_leave(self):
        h = fresh_history()
        add_row(h, "1", "Victim")
        location.add_instance("1", state=0, system="Sol"); location.instance["1"]["here"] = True
        h.note_kill("victim")
        h._log_presence_changes()
        self.assertIsNone(left_at(h, "1"))

    def test_escape_removal_is_not_a_leave(self):
        h = fresh_history()
        add_row(h, "5", "Runner")
        location.add_instance("5", state=0, system="Sol"); location.instance["5"]["here"] = True
        h.note_escape("runner")
        h._log_presence_changes()
        self.assertIsNone(left_at(h, "5"))

    def test_quiet_timeout_marks_departed_so_return_announces(self):
        h = fresh_history()
        add_row(h, "7", "Quiet")
        location.system, location.state = "Sol", 0
        location.add_instance("7", state=0, system="Sol"); location.instance["7"]["here"] = True
        h._announced_at["7"] = time.monotonic() - 10
        h._gone.setdefault("7", {})["departed"] = True
        self.assertTrue(h._should_announce("7", time.monotonic()))
        self.assertFalse(h._gone["7"].get("departed"))

    def test_load_keeps_active_kill_window(self):
        h = fresh_history()
        add_row(h, "3", "Dead")
        h._gone["3"] = {"departed": True, "suppress_until": time.time() + 30}
        h._clear_departures()
        self.assertIsNotNone(suppressed_until(h, "3"))
        self.assertNotIn("departed", h._gone["3"])

class Persistence(unittest.TestCase):
    def save(self, h, members, recent_ids, system="Sol", session=datetime.datetime(2026, 11, 3, 0, 0, 0)):
        h._visit = {m: None for m in members}
        for cid in recent_ids:
            h._visit[cid] = time.monotonic()
        location.system = system
        h._instance_dirty = True
        h._instance_saved_at = 0
        h.flush_instance_seen(force=True)

    def load(self, path, session, system):
        location.__init__()
        h = ch.CommanderHistoryManager()
        h.plugin_dir = os.path.dirname(path)
        h.instance_seen_path = path
        h.set_session_start(session)
        h.restore_instance_seen(system)
        return h

    def test_same_system_restores_recent_and_not_old(self):
        h = fresh_history()
        self.save(h, ["a", "b"], ["a"])
        h2 = self.load(h.instance_seen_path, datetime.datetime(2026, 11, 3, 0, 0, 0), "Sol")
        self.assertTrue(present("a"))
        self.assertFalse(present("b"))
        self.assertIn("b", h2._visit)

    def test_different_system_restores_nothing(self):
        h = fresh_history()
        self.save(h, ["a"], ["a"], system="Sol")
        self.load(h.instance_seen_path, datetime.datetime(2026, 11, 3, 0, 0, 0), "Kivah")
        self.assertFalse(present("a"))

    def test_different_session_restores_nothing(self):
        h = fresh_history()
        self.save(h, ["a"], ["a"], system="Sol")
        self.load(h.instance_seen_path, datetime.datetime(2026, 11, 4, 0, 0, 0), "Sol")
        self.assertFalse(present("a"))

    def test_synthesized_startup_after_restore_keeps_presence_once(self):
        h = fresh_history()
        self.save(h, ["a"], ["a"], system="Sol")
        h2 = self.load(h.instance_seen_path, datetime.datetime(2026, 11, 3, 0, 0, 0), "Sol")
        location.set(0, "Sol")
        self.assertTrue(present("a"))
        h2.clear_presence(None)
        self.assertTrue(present("a"))
        h2.clear_presence(None)
        self.assertFalse(present("a"))

    def test_jump_writes_the_list_at_once(self):
        h = fresh_history()
        h._visit = {"x": None}
        location.system = "Sol"
        h.note_jump("2026-11-03T01:00:00Z")
        self.assertTrue(os.path.exists(h.instance_seen_path))

    def test_death_writes_an_empty_list_at_once(self):
        h = fresh_history()
        self.save(h, ["x"], [], system="Sol")
        h.forget_instance()
        with open(h.instance_seen_path, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle).get("members"), [])


class Journal(unittest.TestCase):
    def test_current_system_is_last_arrival_not_a_jump_target(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "Journal.2026-11-03T000000.01.log")
        lines = [
            {"event": "LoadGame", "StarSystem": "Shinrarta Dezhra", "timestamp": "2026-11-03T00:00:00Z"},
            {"event": "FSDJump", "StarSystem": "Kivah", "timestamp": "2026-11-03T00:30:00Z"},
            {"event": "StartJump", "JumpType": "Hyperspace", "StarSystem": "Timbalderis",
             "timestamp": "2026-11-03T00:31:00Z"},
        ]
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(json.dumps(x) for x in lines) + "\n")
        self.assertEqual(ch.read_current_system(d), "Kivah")
        self.assertIsNone(ch.read_current_system(tempfile.mkdtemp()))


if __name__ == "__main__":
    unittest.main()
