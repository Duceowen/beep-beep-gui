"""Matching journal names to unnamed history ids across instance visits.

Run from the repository root:
    python -m unittest discover -s tests
"""
import os
import tempfile
import time
import types
import unittest
from unittest import mock

from test_scenarios import add_row, fresh_history, location
import name_candidates as nc


def store():
    folder = tempfile.mkdtemp()
    return nc.NameCandidates(lambda: os.path.join(folder, "name_candidates.json"))


def visit(s, names, ids, kind="scan"):
    for name in names:
        s.note_heard(kind, name, set())
    s.note_present(ids)
    return s.close_visit()


def later(seconds=nc.SETTLE_SECONDS + 1):
    """Move the matcher's clock on, past the wait for late history rows."""
    real = time.time
    return mock.patch.object(nc, "time", types.SimpleNamespace(time=lambda: real() + seconds))


def settled(s, unknown, known):
    with later():
        return s.infer(unknown, known)


class Rule(unittest.TestCase):
    def test_nobody_is_named_before_the_rows_have_settled(self):
        s = store()
        visit(s, ["A1"], ["1"])
        self.assertEqual(s.infer({"1"}, set()), [])
        self.assertEqual(settled(s, {"1"}, set()), [("1", "A1")])

    def test_three_names_three_unknowns_names_nobody(self):
        s = store()
        visit(s, ["AlduinFirst", "Phanlix", "Swoosho"], ["1", "2", "3"])
        self.assertEqual(settled(s, {"1", "2", "3"}, set()), [])

    def test_second_visit_with_a_different_crowd_pins_the_name(self):
        s = store()
        visit(s, ["AlduinFirst", "Phanlix"], ["1", "2"])
        visit(s, ["AlduinFirst"], ["1", "9"])
        # AlduinFirst is pinned to 1, which leaves 2 as the only owner for Phanlix.
        self.assertEqual(sorted(settled(s, {"1", "2", "9"}, set())), [("1", "AlduinFirst"), ("2", "Phanlix")])

    def test_elimination_after_others_are_named(self):
        s = store()
        visit(s, ["AlduinFirst", "Phanlix", "Swoosho"], ["1", "2", "3"])
        # 2 and 3 were named some other way (typed in, kill, wing...).
        result = settled(s, {"1"}, {"phanlix", "swoosho"})
        self.assertEqual(result, [("1", "AlduinFirst")])

    def test_naming_cascades(self):
        s = store()
        visit(s, ["A1", "B2"], ["1", "2"])
        visit(s, ["A1"], ["1"])
        self.assertEqual(sorted(settled(s, {"1", "2"}, set())), [("1", "A1"), ("2", "B2")])

    def test_one_id_claimed_by_two_names_names_neither(self):
        s = store()
        visit(s, ["A1", "B2"], ["1"])
        self.assertEqual(settled(s, {"1"}, set()), [])

    def test_wing_names_are_not_evidence(self):
        s = store()
        visit(s, ["Wingmate"], ["1"], kind="wing")
        self.assertEqual(settled(s, {"1"}, set()), [])

    def test_saved_names_are_never_reused(self):
        s = store()
        visit(s, ["Taken"], ["1"])
        self.assertEqual(settled(s, {"1"}, {"taken"}), [])

    def test_late_history_ids_join_the_closed_visit(self):
        s = store()
        s.note_heard("scan", "A1", set())
        s.note_present(["1"], now=100.0)
        s.close_visit(now=100.0)
        s.note_present(["2"], now=105.0, from_history=True)   # the real owner's row arrives after you left
        self.assertEqual(s.infer({"1", "2"}, set()), [])

    def test_next_instance_presence_does_not_join_the_closed_visit(self):
        s = store()
        s.note_heard("scan", "A1", set())
        s.note_present(["1"], now=100.0)
        s.close_visit(now=100.0)
        s.note_present(["2"], now=103.0)   # someone already in the next instance
        self.assertEqual(s.infer({"1", "2"}, set()), [("1", "A1")])

    def test_candidates_for_display(self):
        s = store()
        visit(s, ["AlduinFirst", "Phanlix", "Swoosho"], ["1", "2", "3"])
        self.assertEqual(s.candidates_for("2", {"1", "2", "3"}, set()), ["AlduinFirst", "Phanlix", "Swoosho"])
        self.assertEqual(s.candidates_for("2", {"1", "2", "3"}, {"phanlix"}), ["AlduinFirst", "Swoosho"])

    def test_saved_and_loaded(self):
        s = store()
        visit(s, ["A1", "B2"], ["1", "2"])
        s.save()
        t = nc.NameCandidates(s._path_fn)
        t.load()
        visit(t, ["A1"], ["1"])
        self.assertIn(("1", "A1"), settled(t, {"1", "2"}, set()))


class InPlugin(unittest.TestCase):
    def setUp(self):
        self.h = fresh_history()
        self.h.name_candidates = store()
        for cid in ("1", "2", "3"):
            add_row(self.h, cid, "unknown")
        add_row(self.h, "50", "Colmillowolf")
        location.system, location.state = "Deciat", 0
        for cid in ("1", "2", "3"):
            location.add_instance(cid, 0, "Deciat")
            location.instance[cid]["here"] = True

    def scan(self, name):
        self.h.note_journal_name({
            "event": "ShipTargeted", "TargetLocked": True, "ScanStage": 1,
            "PilotName": "$cmdr_decorate:#name=%s;" % name,
        })

    def test_typed_names_leave_the_last_one(self):
        for name in ("AlduinFirst", "Phanlix", "Swoosho"):
            self.scan(name)
        self.h._note_candidates_tick()
        self.h.forget_pending_names()          # supercruise: the visit ends
        self.h._note_candidates_tick()
        self.assertEqual(self.h.candidate_names("1"), ["AlduinFirst", "Phanlix", "Swoosho"])
        self.h.seen_data["2"]["name"] = "Phanlix"
        self.h.seen_data["3"]["name"] = "Swoosho"
        self.h._candidates_due = True
        self.h._note_candidates_tick()
        self.assertEqual(self.h.seen_data["1"]["name"], "unknown")
        # The worker comes back to it by itself once the wait is over.
        with later():
            self.h._note_candidates_tick()
        self.assertEqual(self.h.seen_data["1"]["name"], "AlduinFirst")

    def test_spelling_of_a_saved_commander_is_not_given_away(self):
        for cid in ("2", "3"):
            location.forget(cid)
        self.scan("COILMILLOWOLF")              # journal spelling of Colmillowolf
        self.h._note_candidates_tick()
        self.h.forget_pending_names()
        self.h._candidates_due = True
        with later():
            self.h._note_candidates_tick()
        self.assertEqual(self.h.seen_data["1"]["name"], "unknown")

    def test_replayed_journal_lines_do_not_count(self):
        self.h.note_journal_name({
            "event": "ShipTargeted", "TargetLocked": True, "ScanStage": 1,
            "PilotName": "$cmdr_decorate:#name=Ghost;",
        }, live=False)
        self.assertFalse(self.h.name_candidates.heard_this_visit("Ghost"))


if __name__ == "__main__":
    unittest.main()
