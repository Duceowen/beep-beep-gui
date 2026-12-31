"""Beeps decided by the game's own contact times, and the fixes made with them."""
import datetime
import json
import os
import sys
import types
import unittest
from unittest import mock

from test_scenarios import add_row, feed, fresh_history, present

import commander_history as ch
from commander_history import location

T0 = datetime.datetime(2026, 11, 3, 1, 0, 0)


def at(seconds):
    return T0 + datetime.timedelta(seconds=seconds)


def iso(seconds):
    return at(seconds).strftime("%Y-%m-%dT%H:%M:%SZ")


def in_normal_space(h, *people):
    location.system, location.state = "Sol", 0
    for cid in people:
        add_row(h, cid, "Cmdr" + cid)
    if people:
        feed(h, people, at(-60))
    h.sent.clear()


def start_jump(h, seconds):
    h.take_journal_event("StartJump", iso(seconds))
    location.set(1, "Sol")
    location.jump()
    h.note_transition_pending("Supercruise")


def enter(h, seconds):
    h.take_journal_event("SupercruiseEntry", iso(seconds))
    location.set(1, "Sol")
    location.leave_instance()
    h.remember_leave_snapshot()
    h.note_instance_reset()


def drop(h, seconds):
    h.take_journal_event("SupercruiseExit", iso(seconds))
    location.set(0, "Sol", "SupercruiseExit")
    h.drop_supercruise_arrivals(iso(seconds))


class EnteringSupercruise(unittest.TestCase):
    def test_staged_rows_wait_for_a_late_entry_line(self):
        h = fresh_history()
        in_normal_space(h)
        add_row(h, "5", "Joins")
        start_jump(h, 0)
        feed(h, ["5"], at(4))
        with mock.patch.object(ch.time, "monotonic", return_value=ch.time.monotonic() + 9):
            h.release_stale_pending()
            self.assertEqual(h.sent, [])
        enter(h, 5)
        self.assertEqual(h.sent, [["5"]])

    def test_slow_load_does_not_announce_the_place_you_left(self):
        h = fresh_history()
        in_normal_space(h)
        add_row(h, "5", "Left")
        add_row(h, "6", "Joins")
        start_jump(h, 0)
        feed(h, ["5"], at(2))
        feed(h, ["6"], at(30))
        enter(h, 31)
        self.assertEqual(h.sent, [["6"]])

    def test_someone_who_follows_you_up_beeps_once(self):
        h = fresh_history()
        in_normal_space(h, "1")
        start_jump(h, 0)
        enter(h, 5)
        feed(h, ["1"], at(7))
        self.assertEqual(h.sent, [])
        feed(h, ["1"], at(60))
        self.assertEqual(h.sent, [["1"]])
        feed(h, ["1"], at(120))
        self.assertEqual(h.sent, [["1"]])


class DroppingOut(unittest.TestCase):
    def test_contact_stamped_after_the_drop_is_here_without_a_beep(self):
        h = fresh_history()
        in_normal_space(h)
        start_jump(h, 0)
        enter(h, 5)
        add_row(h, "3", "Along")
        feed(h, ["3"], at(40))
        h._log_presence_changes()
        h.sent.clear()
        drop(h, 60)
        self.assertFalse(present("3"))
        feed(h, ["3"], at(62))
        self.assertEqual(h.sent, [])
        self.assertTrue(present("3"))


class Dying(unittest.TestCase):
    def test_respawn_screen_relist_is_silent_until_you_are_back(self):
        h = fresh_history()
        in_normal_space(h, "1", "2")
        location.leave_instance(record_departures=False, after_death=True)
        h.forget_instance()
        h.note_instance_reset()
        h.clear_presence(iso(5))
        h._batch_until = 0
        feed(h, ["1", "2"], at(10))
        self.assertEqual(h.sent, [])
        h.note_alive(iso(30))
        feed(h, ["1"], at(90))
        self.assertEqual(h.sent, [["1"]])


class EdmcRestart(unittest.TestCase):
    def test_list_saved_after_a_relog_is_restored(self):
        h = fresh_history(session=None)
        h.clear_presence(iso(0))
        h.note_session_start(iso(0))
        h._batch_until = 0
        location.system, location.state = "Sol", 0
        add_row(h, "1", "Here")
        feed(h, ["1"], at(60))
        self.assertEqual(h.sent, [["1"]])
        h.flush_instance_seen(force=True)

        again = fresh_history(session=T0)
        again.instance_seen_path = h.instance_seen_path
        add_row(again, "1", "Here")
        again.restore_instance_seen("Sol", False)
        location.system, location.state = "Sol", 0
        feed(again, ["1"], at(90))
        self.assertEqual(again.sent, [])


class ScanBeforeTheList(unittest.TestCase):
    def scan(self, h, name):
        h.note_ship_present({"event": "ShipTargeted", "TargetLocked": True, "ScanStage": 1,
                             "PilotName": "$cmdr_decorate:#name=%s;" % name,
                             "PilotName_Localised": "CMDR " + name})
        h.note_target_silent(name)

    def test_a_scan_does_not_use_up_the_arrival_beep(self):
        h = fresh_history()
        in_normal_space(h)
        add_row(h, "7", "Quick")
        now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        self.scan(h, "Quick")
        self.assertEqual(h.sent, [])
        feed(h, ["7"], now - datetime.timedelta(seconds=3))
        self.assertEqual(h.sent, [["7"]])

    def test_a_scan_of_someone_already_here_stays_silent(self):
        h = fresh_history()
        in_normal_space(h, "7")
        now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        self.scan(h, "Cmdr7")
        feed(h, ["7"], now)
        self.assertEqual(h.sent, [])


class SavedData(unittest.TestCase):
    def test_former_names_survive_a_sighting(self):
        h = fresh_history()
        in_normal_space(h)
        add_row(h, "1", "New", aliases=["Old"])
        feed(h, ["1"], at(0))
        self.assertEqual(h.seen_data["1"]["aliases"], ["Old"])

    def test_a_kill_does_not_mark_a_row_that_once_had_the_name(self):
        h = fresh_history()
        in_normal_space(h)
        add_row(h, "1", "Victim")
        add_row(h, "2", "Someone", aliases=["Victim"])
        h.note_kill("Victim")
        self.assertIn("1", h._gone)
        self.assertNotIn("2", h._gone)

    def test_damaged_kill_file_uses_the_last_good_copy(self):
        h = fresh_history()
        with open(h.kill_tally_path, "w", encoding="utf-8") as handle:
            json.dump({"victim": 4}, handle)
        self.assertEqual(h._read_kill_tally(), {"victim": 4})
        for damage in (b"", b"\x00" * 40, b"\xff\xfe", b"[]", b'{"victim": "x"}'):
            with open(h.kill_tally_path, "wb") as handle:
                handle.write(damage)
            self.assertEqual(h._read_kill_tally(), {"victim": 4}, damage)

    def test_lost_kill_file_keeps_the_counts_on_the_rows(self):
        h = fresh_history()
        add_row(h, "1", "Victim", kills=4)
        h._kill_tally = h._read_kill_tally()
        h._apply_kill_tally()
        self.assertEqual(h.seen_data["1"]["kills"], 4)
        self.assertEqual(h._kill_tally, {"victim": 4})

    def test_an_edit_during_a_save_is_still_unsaved(self):
        h = fresh_history()
        h.save_seen_commanders()
        with mock.patch.object(ch, "_atomic_write_json", side_effect=lambda *a: h.save_seen_commanders()):
            h.flush_seen_commanders(force=True)
        self.assertTrue(h._seen_dirty)


class DeathBanner(unittest.TestCase):
    def test_only_commanders_are_shown(self):
        names = ("beep_beep", "gui", "myNotebook", "pvp_whois", "overlay_announcer", "load")
        with mock.patch.dict(sys.modules, {n: mock.MagicMock() for n in names[:-1]}):
            sys.modules.pop("load", None)
            import load
        self.assertEqual(load.player_killers({"KillerName": "Jameson Memorial", "KillerShip": "coriolis"}), [])
        self.assertEqual(load.player_killers({}), [])
        self.assertEqual(
            load.player_killers({"KillerName": "Cmdr Bob", "KillerRank": "Elite", "KillerShip": "python"}),
            [("Bob", "Elite", "python")])
        self.assertEqual(
            load.player_killers({"Killers": [{"Name": "Cmdr A", "Rank": "Elite", "Ship": "x"}, {"Name": "Npc"}]}),
            [("A", "Elite", "x")])

    def test_rank_numbers_have_names_and_unnamed_arrivals_share_a_line(self):
        import overlay_announcer as oa
        self.assertEqual(oa._rank_name(5), "Master")
        self.assertEqual(oa._rank_name("Elite"), "Elite")
        self.assertEqual(oa._rank_name(None), "?")
        self.assertEqual(oa._merge_lines(["a", "b", "a"]), ["a (x2)", "b"])


if __name__ == "__main__":
    unittest.main()