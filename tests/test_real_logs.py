"""Scenarios built from real log data (EDMarketConnector debug log and the journal, 2 Nov 2026).

Times are the journal and plugin log times, UTC. Run from the repository root:
    python -m unittest discover -s tests
"""
import datetime
import time
import unittest

from test_scenarios import (
    add_row, feed, fresh_history, left_at, location, ch, present, suppressed_until,
)


class KillTimeline(unittest.TestCase):
    """Real: Plague lll was killed at 23:51:03 (journal PVPKill) and was re-added at 23:51:45
    (plugin: 'Presence added: plague lll' with overlay), 42 s later."""

    def setUp(self):
        self.h = fresh_history()
        self.sent = self.h.sent
        add_row(self.h, "501", "plague lll")
        add_row(self.h, "502", "Friend")
        location.system, location.state = "Shinrarta Dezhra", 0
        for cid in ("501", "502"):
            location.add_instance(cid, state=0, system="Shinrarta Dezhra")
            location.instance[cid]["here"] = True
        self.h._presence_saved = {"501", "502"}

    def test_test8_kill_leaves_the_list_at_once_with_no_leave_sound(self):
        # journal PVPKill for plague lll
        self.h.note_kill("plague lll")
        self.h._log_presence_changes()
        self.assertFalse(present("501"))
        self.assertTrue(present("502"))
        # a kill is not a departure: no departure record, so no leave sound
        self.assertNotIn("501", location.departed)
        self.h._process_departures()
        self.assertEqual(self.sent, [])

    def test_test9_respawn_inside_window_is_silent_then_announced_once(self):
        self.h.note_kill("plague lll")
        self.h._log_presence_changes()
        # 5 s after the kill: the victim's record is refreshed, but they are still dead
        now = time.time()
        suppressed = suppressed_until(self.h, "501")
        self.assertGreater(suppressed, now)
        feed(self.h, ["501"], datetime.datetime(2026, 11, 3, 23, 51, 8))
        self.assertEqual(self.sent, [])
        self.assertFalse(present("501"))
        # 42 s after the kill (real respawn gap): the window is over, so they announce once
        self.h._gone["501"]["suppress_until"] = time.time() - 1
        feed(self.h, ["501"], datetime.datetime(2026, 11, 3, 23, 51, 45))
        self.assertEqual(self.sent, [["501"]])
        # a later refresh while they are present is not announced again
        feed(self.h, ["501"], datetime.datetime(2026, 11, 3, 23, 52, 10))
        self.assertEqual(self.sent, [["501"]])


class EscapeTimeline(unittest.TestCase):
    """Real: Interdiction Success:false for Nova-Prime-598 at 23:54:41 (journal).
    The target was still on the list afterwards in the old code."""

    def test_test10_escaped_target_leaves_the_list_at_once(self):
        h = fresh_history()
        add_row(h, "601", "Nova-Prime-598")
        location.system, location.state = "Shinrarta Dezhra", 1
        location.add_instance("601", state=1, system="Shinrarta Dezhra")
        location.instance["601"]["here"] = True
        h._presence_saved = {"601"}
        h.note_escape("Nova-Prime-598")
        h._log_presence_changes()
        self.assertFalse(present("601"))
        self.assertIsNone(left_at(h, "601"))
        self.assertNotIn("601", location.departed)


class StationDropAfterKill(unittest.TestCase):
    """Real: Plague lll was killed at 17:11:39 after an interdiction, you entered
    supercruise at 17:12:50 and dropped at Jameson Memorial at 17:14:26. The game
    re-listed Plague at 17:14:29 and the old code announced them again, three
    minutes after the kill. A re-list right after a drop is not a return."""

    def setUp(self):
        self.h = fresh_history()
        add_row(self.h, "501", "plague lll")
        location.system, location.state = "Shinrarta Dezhra", 1
        self.h.note_kill("plague lll")
        # By the time you dock, the 30 s kill window is over.
        self.h._gone["501"]["suppress_until"] = time.time() - 1
        self.h._gone["501"]["removed_at"] = time.time() - 170

    def enter_supercruise_and_drop(self):
        location.set(1, "Shinrarta Dezhra", "SupercruiseEntry")
        location.leave_instance()
        self.h.remember_leave_snapshot()
        self.h.note_instance_reset()
        location.set(0, "Shinrarta Dezhra", "SupercruiseExit")
        self.h.drop_supercruise_arrivals()

    def test_stale_relist_at_station_drop_is_silent(self):
        self.enter_supercruise_and_drop()
        feed(self.h, ["501"], datetime.datetime(2026, 11, 3, 17, 14, 29))
        self.assertEqual(self.h.sent, [])

    def test_return_after_the_drop_guard_is_announced(self):
        self.enter_supercruise_and_drop()
        location.last_drop_ts -= 31
        feed(self.h, ["501"], datetime.datetime(2026, 11, 3, 17, 15, 0))
        self.assertEqual(self.h.sent, [["501"]])


class PresenceGapReturn(unittest.TestCase):
    """Real: Leg-oh-id (id 3381998) beeped at 03:06:49Z, dropped during the
    03:08:22 SupercruiseEntry, and reappeared at 03:12:28Z. The jump left no
    departure record, so the announcement token survived and the return was
    logged as reason=refresh."""

    def setUp(self):
        self.h = fresh_history()
        add_row(self.h, "3381998", "Leg-oh-id")
        location.system, location.state = "Deciat", 1
        feed(self.h, ["3381998"], datetime.datetime(2026, 11, 18, 3, 6, 49))
        self.h._log_presence_changes()
        self.assertEqual(self.h.sent, [["3381998"]])

    def drop_during_jump(self):
        location.jump_ts = time.time()
        location.forget("3381998")
        self.h._log_presence_changes()
        self.assertFalse(present("3381998"))
        self.assertIsNone(left_at(self.h, "3381998"))

    def test_return_after_a_real_gap_beeps_once(self):
        self.drop_during_jump()
        self.h._presence_removed_at["3381998"] = time.time() - 245
        feed(self.h, ["3381998"], datetime.datetime(2026, 11, 18, 3, 12, 28))
        self.assertEqual(self.h.sent, [["3381998"], ["3381998"]])
        self.assertEqual(self.h.seen_data["3381998"]["seen_count"], 3)
        feed(self.h, ["3381998"], datetime.datetime(2026, 11, 18, 3, 13, 36))
        self.assertEqual(self.h.sent, [["3381998"], ["3381998"]])
        self.assertEqual(self.h.seen_data["3381998"]["seen_count"], 3)

    def test_short_relist_stays_silent(self):
        self.drop_during_jump()
        self.h._presence_removed_at["3381998"] = time.time() - 5
        feed(self.h, ["3381998"], datetime.datetime(2026, 11, 18, 3, 12, 28))
        self.assertEqual(self.h.sent, [["3381998"]])

    def test_target_scan_token_is_released_after_a_gap(self):
        self.h.note_target_silent("Leg-oh-id")
        self.drop_during_jump()
        self.h._presence_removed_at["3381998"] = time.time() - 245
        feed(self.h, ["3381998"], datetime.datetime(2026, 11, 18, 3, 12, 28))
        self.assertEqual(self.h.sent, [["3381998"], ["3381998"]])


class RenameTimeline(unittest.TestCase):
    """Real: Shadow Amoras (id 619221) was renamed to fadedpanties on 2 Nov at 19:07.
    The journal then shows PVPKill Victim 'fadedpanties' at 19:07:13. The kill must still count."""

    def test_test11_kill_after_rename_counts_on_the_row(self):
        h = fresh_history()
        add_row(h, "619221", "Shadow Amoras")
        info = h.seen_data["619221"]
        ch.add_alias(info, "Shadow Amoras", "fadedpanties")
        info["name"] = "fadedpanties"
        self.assertEqual(info.get("aliases"), ["Shadow Amoras"])
        # the kill names the new spelling, and the old one still works
        h.record_kill("fadedpanties")
        h.record_kill("fadedpanties")
        h._apply_kill_tally()
        self.assertEqual(h.seen_data["619221"].get("kills"), 2)

    def test_old_alias_does_not_block_a_new_commander_when_its_owner_is_absent(self):
        h = fresh_history()
        add_row(h, "619221", "fadedpanties", aliases=["Shadow Amoras"])
        self.assertNotIn(ch.name_key("Shadow Amoras"), h._known_name_keys())
        location.add_instance("619221", state=0, system="Shinrarta Dezhra")
        location.instance["619221"]["here"] = True
        self.assertIn(ch.name_key("Shadow Amoras"), h._known_name_keys())

    def test_test11_kill_by_old_name_still_finds_the_renamed_commander(self):
        h = fresh_history()
        add_row(h, "619221", "fadedpanties", aliases=["Shadow Amoras"])
        location.add_instance("619221", state=0, system="Shinrarta Dezhra")
        location.instance["619221"]["here"] = True
        h.note_kill("shadow amoras")
        self.assertFalse(present("619221"))


class FailedInterdictionDrop(unittest.TestCase):
    """Real: 24 Nov 2026 21:55:49Z, Interdiction Success:false for Gethiox, then
    SupercruiseExit at 21:55:51Z. Six commanders first heard in supercruise were
    announced as new arrivals on the drop (extra beeps), though the drop-out is a
    new instance and none of them came down with the player."""

    CMDRS = {
        "2286798": "Doc Schmauchpur", "3567067": "NRV *.*", "5388832": "Gethiox",
        "6460022": ".Blashyrkh.", "7599862": "Polarium", "9301808": "Reaper Xeno",
        "9983911": "G1.MICHIGAN",
    }

    def setUp(self):
        self.h = fresh_history()
        for cid, name in self.CMDRS.items():
            add_row(self.h, cid, name)
        location.system, location.state = "Deciat", 1
        feed(self.h, sorted(self.CMDRS), datetime.datetime(2026, 11, 24, 21, 48, 10))
        self.h._log_presence_changes()  # worker tick: everyone is now a supercruise arrival
        self.h.sent.clear()

    def drop(self):
        location.set(0, "Deciat", "SupercruiseExit")
        self.h.drop_supercruise_arrivals()

    def test_failed_interdiction_drop_announces_nobody(self):
        self.h.note_escape("Gethiox")
        self.drop()
        self.assertEqual(self.h.sent, [])
        for cid in self.CMDRS:
            self.assertFalse(present(cid))

    def test_relist_right_after_the_failed_drop_is_silent(self):
        self.h.note_escape("Gethiox")
        self.drop()
        feed(self.h, sorted(self.CMDRS), datetime.datetime(2026, 11, 24, 21, 55, 55))
        self.assertEqual(self.h.sent, [])

    def test_ordinary_drop_does_not_reannounce_already_heard_people(self):
        self.drop()
        self.assertEqual(self.h.sent, [])
        for cid in self.CMDRS:
            self.assertFalse(present(cid))

    def test_ordinary_drop_does_not_announce_unannounced_supercruise_arrivals(self):
        # Someone heard only in supercruise is not in the instance you drop into.
        self.h.machine.announced.clear()
        add_row(self.h, "99", "Late")
        location.supercruise_arrivals.add("99")
        self.drop()
        self.assertEqual(self.h.sent, [])
        self.assertFalse(present("99"))

    def test_drop_long_after_a_failed_interdiction_announces_nobody(self):
        self.h.note_escape("Gethiox")
        location.interdiction_failed_ts -= 60
        self.h.machine.announced.clear()
        self.drop()
        self.assertEqual(self.h.sent, [])



class InterdictionThenSupercruiseEntry(unittest.TestCase):
    """Real: 24 Nov 2026 19:05:15Z Interdiction Success:true of moon cookie, then
    SupercruiseEntry at 19:06:01Z. Commanders first heard in the previous
    supercruise (Old Sauveur) or only re-listed there were silenced as
    relist_silence when going back from normal space to supercruise."""

    def test_previous_supercruise_contacts_beep_after_interdiction_reentry(self):
        h = fresh_history()
        for cid, name in (("1", "Old Sauveur"), ("2", "Elyo Sword"), ("3", "Capybara!"), ("4", "moon cookie")):
            add_row(h, cid, name)
        location.system, location.state = "Deciat", 1
        # Heard in supercruise, then recorded as supercruise arrivals.
        feed(h, ["1", "2", "3", "4"], datetime.datetime(2026, 11, 24, 19, 5, 8))
        h._log_presence_changes()
        h.sent.clear()
        location.interdiction("moon cookie")
        location.interdiction_win = True
        location.set(0, "Deciat", "SupercruiseExit")
        h.drop_supercruise_arrivals()
        h.sent.clear()
        # Back to supercruise ~46 s later, as in the journal. Advance the
        # drop-grace clock so this is not the immediate 12 s re-list window.
        for cid in list(location.supercruise_dropped):
            location.supercruise_dropped[cid] -= 46
        if location.last_drop_ts:
            location.last_drop_ts -= 46
        location.set(1, "Deciat", "SupercruiseEntry")
        location.leave_instance()
        h.remember_leave_snapshot()
        h.note_instance_reset()
        location.state = 1
        feed(h, ["1", "2", "3"], datetime.datetime(2026, 11, 24, 19, 6, 3))
        arrived = sorted(c for s in h.sent for c in s)
        self.assertEqual(arrived, ["1", "2", "3"])
        self.assertNotIn("1", location.leave_snapshot)
        self.assertNotIn("2", location.leave_snapshot)
        self.assertNotIn("3", location.leave_snapshot)

    def test_people_actually_left_in_normal_space_stay_silent(self):
        h = fresh_history()
        add_row(h, "4", "moon cookie")
        location.system, location.state = "Deciat", 0
        location.add_instance("4", state=0, system="Deciat")
        location.instance["4"]["here"] = True
        h._visit["4"] = time.monotonic()
        location.set(1, "Deciat", "SupercruiseEntry")
        location.leave_instance()
        h.remember_leave_snapshot()
        h.note_instance_reset()
        location.state = 1
        feed(h, ["4"], datetime.datetime(2026, 11, 24, 19, 6, 3))
        self.assertEqual(h.sent, [])
        self.assertIn("4", location.leave_snapshot)


class InterdictionTargetJumpedAway(unittest.TestCase):
    """Real: 21 Dec 2026, Arque. KINSUKE TENKO (id 10551295) was heard in
    supercruise at 04:37:03Z, interdicted at 04:37:54Z, and dropped with the
    player at Arque 4 at 04:37:56Z. They jumped to supercruise at 04:38:27Z
    and left that island at 04:38:37Z. The player entered supercruise at
    04:38:40Z. CommanderHistory re-listed KINSUKE at 04:38:42Z and 1.1.42
    beeped escaped_interdiction, though they were not in supercruise with
    the player. No later history update arrived; presence went quiet at
    04:39:42Z.
    """

    def setUp(self):
        self.h = fresh_history(session=datetime.datetime(2026, 12, 21, 4, 23, 30))
        add_row(self.h, "10551295", "unknown")
        location.system, location.state = "Arque", 0
        location.set(1, "Arque", "StartJump")
        location.jump()
        self.h.note_transition_pending("Supercruise")
        location.set(1, "Arque", "SupercruiseEntry")
        location.leave_instance()
        self.h.remember_leave_snapshot()
        self.h.note_instance_reset()
        feed(self.h, ["10551295"], datetime.datetime(2026, 12, 21, 4, 37, 3))
        self.h.seen_data["10551295"]["name"] = "KINSUKE TENKO"
        location.interdiction("KINSUKE TENKO")
        location.interdiction_win = True
        location.interdiction_cooldown = 60.0
        location.set(0, "Arque", "SupercruiseExit")
        self.h.drop_supercruise_arrivals("2026-12-21T04:37:56Z")
        feed(self.h, ["10551295"], datetime.datetime(2026, 12, 21, 4, 38, 0))
        feed(self.h, ["10551295"], datetime.datetime(2026, 12, 21, 4, 38, 32))
        self.h.sent.clear()

    def _enter_supercruise(self):
        location.set(1, "Arque", "StartJump")
        location.jump()
        self.h.note_transition_pending("Supercruise")
        location.set(1, "Arque", "SupercruiseEntry")
        location.leave_instance()
        self.h.remember_leave_snapshot()
        self.h.note_instance_reset()

    def test_relist_after_they_jumped_away_is_not_an_escape(self):
        self._enter_supercruise()
        self.assertIn("10551295", location.leave_snapshot)
        self.assertNotIn("10551295", location.supercruise_arrivals)
        feed(self.h, ["10551295"], datetime.datetime(2026, 12, 21, 4, 38, 42))
        self.assertEqual(self.h.sent, [])

    def test_persistent_listing_after_the_snapshot_window_still_beeps(self):
        self._enter_supercruise()
        feed(self.h, ["10551295"], datetime.datetime(2026, 12, 21, 4, 38, 42))
        self.assertEqual(self.h.sent, [])
        location.leave_snapshot_at -= 30
        feed(self.h, ["10551295"], datetime.datetime(2026, 12, 21, 4, 39, 12))
        self.assertEqual(self.h.sent, [["10551295"]])


class WitchspaceHold(unittest.TestCase):
    """Real: 25 Nov 2026, StartJump Hyperspace to Algorab at 19:55:25Z, then
    Severus Serventus was announced at 19:55:38Z still in witchspace, 6 s
    before FSDJump. The 5 s pending timeout must not release a hyperspace jump.
    """

    def _begin_hyperspace(self, h):
        location.system, location.state = "UGP 281", 1
        location.set(1, "Algorab")
        location.jump()
        h.note_transition_pending("Hyperspace")
        self.assertTrue(h.machine.pending)

    def test_no_beep_during_witchspace_even_after_five_seconds(self):
        h = fresh_history()
        add_row(h, "763218", "Severus Serventus")
        self._begin_hyperspace(h)
        h.machine.pending_since -= 12
        h.release_stale_pending()
        self.assertTrue(h.machine.pending)
        feed(h, ["763218"], datetime.datetime(2026, 11, 25, 19, 55, 38))
        self.assertEqual(h.sent, [])

    def test_beep_on_fsdjump_arrival_after_hold(self):
        h = fresh_history()
        add_row(h, "763218", "Severus Serventus")
        self._begin_hyperspace(h)
        feed(h, ["763218"], datetime.datetime(2026, 11, 25, 19, 55, 38))
        self.assertEqual(h.sent, [])
        location.set(1, "Algorab")
        h.note_hyperspace_arrival()
        h.trigger()
        arrived = sorted(c for s in h.sent for c in s)
        self.assertEqual(arrived, ["763218"])

    def test_mid_jump_startup_does_not_clear_the_hold(self):
        h = fresh_history()
        add_row(h, "763218", "Severus Serventus")
        self._begin_hyperspace(h)
        h.clear_presence("2026-11-25T19:54:28Z")
        self.assertTrue(h.machine.pending)
        h.machine.pending_since -= 12
        h.release_stale_pending()
        feed(h, ["763218"], datetime.datetime(2026, 11, 25, 19, 55, 38))
        self.assertEqual(h.sent, [])

    def test_stale_replayed_journal_is_ignored(self):
        h = fresh_history()
        self.assertTrue(h.take_journal_event("StartJump", "2026-11-25T19:54:18Z"))
        self.assertFalse(h.take_journal_event("FSDJump", "2026-11-25T19:52:14Z"))
        self.assertTrue(h.take_journal_event("FSDJump", "2026-11-25T19:54:37Z"))


class EscapeInterdictionDrop(unittest.TestCase):
    """Real: 25 Nov 2026, EscapeInterdiction of Severus Serventus at 19:56:27Z,
    then SupercruiseExit at 19:58:21Z announced him again as new_arrival.
    """

    def _heard_in_sc(self, h, cid="763218", name="Severus Serventus"):
        add_row(h, cid, name)
        location.system, location.state = "Algorab", 1
        feed(h, [cid], datetime.datetime(2026, 11, 25, 19, 55, 50))
        h._log_presence_changes()
        h.sent.clear()
        return cid

    def _drop(self, h):
        location.set(0, "Algorab", "SupercruiseExit")
        h.drop_supercruise_arrivals()

    def test_drop_within_30s_of_escape_is_quiet(self):
        h = fresh_history()
        cid = self._heard_in_sc(h)
        h.note_quiet_drop()
        self._drop(h)
        self.assertEqual(h.sent, [])
        self.assertFalse(present(cid))

    def test_already_announced_interdictor_is_not_rebeeped_114s_later(self):
        h = fresh_history()
        cid = self._heard_in_sc(h)
        h.note_quiet_drop()
        location.interdiction_failed_ts -= 114
        if location.supercruise_dropped:
            for k in list(location.supercruise_dropped):
                location.supercruise_dropped[k] -= 114
        if location.last_drop_ts:
            location.last_drop_ts -= 114
        self._drop(h)
        arrived = [c for s in h.sent for c in s]
        self.assertNotIn(cid, arrived)

    def test_successful_interdiction_still_keeps_the_target(self):
        h = fresh_history()
        add_row(h, "501", "Target")
        add_row(h, "502", "Bystander")
        location.system, location.state = "Algorab", 1
        feed(h, ["501", "502"], datetime.datetime(2026, 11, 25, 19, 55, 50))
        h._log_presence_changes()
        h.sent.clear()
        location.interdiction("Target")
        location.interdiction_win = True
        location.set(0, "Algorab", "SupercruiseExit")
        h.drop_supercruise_arrivals()
        self.assertTrue(present("501"))
        self.assertFalse(present("502"))


if __name__ == "__main__":
    unittest.main()
