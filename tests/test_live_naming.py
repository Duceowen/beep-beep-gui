# -*- coding: utf-8 -*-
import os
import sys
import tempfile
import time
import tkinter as tk
import types
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# EDMC modules are only present inside the plugin host.
if "config" not in sys.modules:
    _edmc_config = types.ModuleType("config")
    _edmc_config.appname = "EDMarketConnector"
    sys.modules["config"] = _edmc_config
if "myNotebook" not in sys.modules:
    sys.modules["myNotebook"] = types.ModuleType("myNotebook")

import commander_history  # noqa: E402
import naming_window  # noqa: E402
from commander_names import UnknownNameResolver  # noqa: E402
from name_candidates import SETTLE_SECONDS, NameCandidates, fill_by_elimination  # noqa: E402

T = 1_000_000.0


class LiveSolver(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.c = NameCandidates(lambda: os.path.join(folder.name, "names.json"))

    def meet(self, cid, at):
        self.c.note_present([cid], at + 6, from_history=True, stamps={cid: at})

    def test_names_the_only_one_without_leaving(self):
        self.meet("1", T)
        self.c.set_here(["1"], T + 6)
        self.c.note_heard("scan", "Bob", (), heard_at=T + 20, now=T + 20)
        self.assertEqual(self.c.infer(["1"], (), T + 21), [])
        due = T + 20 + SETTLE_SECONDS
        self.assertTrue(self.c.solve_due(due))
        self.assertEqual(self.c.infer(["1"], (), due), [("1", "Bob")])

    def test_later_arrival_does_not_block(self):
        self.meet("1", T)
        self.c.set_here(["1"], T + 6)
        self.c.note_heard("scan", "Bob", (), heard_at=T + 20, now=T + 20)
        self.meet("2", T + 25)
        self.c.set_here(["1", "2"], T + 31)
        self.assertEqual(self.c.infer(["1", "2"], (), T + 40), [("1", "Bob")])

    def test_two_people_are_offered_and_not_guessed(self):
        for cid in ("1", "2"):
            self.meet(cid, T)
        self.c.set_here(["1", "2"], T + 6)
        self.c.note_heard("scan", "Bob", (), heard_at=T + 20, now=T + 20)
        self.assertEqual(self.c.infer(["1", "2"], (), T + 60), [])
        self.assertEqual(self.c.candidates_by_id(["1", "2"]), {"1": ["Bob"], "2": ["Bob"]})

    def test_naming_one_settles_the_other(self):
        for cid in ("1", "2"):
            self.meet(cid, T)
        self.c.set_here(["1", "2"], T + 6)
        self.c.note_heard("scan", "Bob", (), heard_at=T + 20, now=T + 20)
        self.c.note_heard("scan", "Al", (), heard_at=T + 21, now=T + 21)
        self.assertEqual(self.c.infer(["2"], ("al",), T + 60), [("2", "Bob")])

    def test_just_met_but_not_listed_blocks_a_guess(self):
        self.meet("1", T)
        self.meet("2", T)
        self.c.set_here(["2"], T + 6)
        self.c.note_heard("scan", "Bob", (), heard_at=T + 7, now=T + 7)
        self.assertEqual(self.c.infer(["1", "2"], (), T + 30), [])

    def test_a_visit_still_counts_after_it_ends(self):
        for cid in ("1", "2"):
            self.meet(cid, T)
        self.c.note_heard("scan", "Bob", (), heard_at=T + 20, now=T + 20)
        self.assertTrue(self.c.close_visit(T + 100))
        self.meet("1", T + 500)
        self.meet("3", T + 500)
        self.c.set_here(["1", "3"], T + 506)
        self.c.note_heard("scan", "Bob", (), heard_at=T + 520, now=T + 520)
        self.assertEqual(self.c.infer(["1", "2", "3"], (), T + 540), [("1", "Bob")])


class Elimination(unittest.TestCase):
    def test_last_one_follows(self):
        options = {"1": ["Al", "Bob"], "2": ["Al", "Bob"]}
        self.assertEqual(fill_by_elimination(options, {"1": "al"}), {"2": "Bob"})

    def test_nothing_without_a_choice_or_with_a_tie(self):
        self.assertEqual(fill_by_elimination({"1": ["Al"]}, {}), {})
        options = {"1": ["Al", "Bob"], "2": ["Bob"], "3": ["Bob"]}
        self.assertEqual(fill_by_elimination(options, {"1": "Al"}), {})


class Wiring(unittest.TestCase):
    """The journal, the history manager and the solver together."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.m = commander_history.CommanderHistoryManager()
        self.m.plugin_dir = folder.name
        for cid in ("1", "2"):
            self.m.seen_data[cid] = {"commander_id": cid, "name": "unknown", "sound": "neutral"}
        here = {cid: {"here": True} for cid in ("1", "2")}
        for p in (
            patch.object(commander_history.location, "get_instance", lambda: here),
            patch.object(commander_history.location, "instance", here),
            patch.object(self.m, "save_seen_commanders", lambda *a, **k: None),
            patch.object(self.m.recorder, "record", lambda *a, **k: None),
        ):
            p.start()
            self.addCleanup(p.stop)

    def scan(self, name):
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.m.note_journal_name({
            "event": "ShipTargeted", "timestamp": stamp, "TargetLocked": True, "ScanStage": 3,
            "PilotName": "$cmdr_decorate:#name=%s;" % name,
        })

    def test_hand_name_settles_the_other_while_here(self):
        self.m._note_candidates_tick()
        self.scan("Bobby Tables")
        self.scan("Alice Springs")
        self.assertEqual(sorted(self.m.candidate_names("1")), ["Alice Springs", "Bobby Tables"])
        self.m.seen_data["1"]["name"] = "Alice Springs"
        self.m.note_manual_name("1")
        for heard in self.m.name_candidates._visit_names.values():
            heard["at"] -= SETTLE_SECONDS
        self.m._note_candidates_tick()
        self.assertEqual(self.m.seen_data["2"]["name"], "Bobby Tables")
        self.assertLess(abs(heard["t"] - time.time()), 5)

    def test_resolver_only_handles_kills_and_wings(self):
        self.assertTrue(self.m._names.roles_only)
        r = UnknownNameResolver(roles_only=True)
        entry = {"event": "PVPKill", "Victim": "Bob", "timestamp": "2026-01-01T00:00:00Z"}
        r.note_journal(entry, T, {"1", "2"}, set())
        self.assertEqual(r.resolve({"1", "2"}, T + 1, set(), killed_unknown_ids=["2"]), [("2", "Bob")])


class FakeHistory:
    def __init__(self, options):
        self.options = options
        self.seen_data = {cid: {"name": "unknown", "sound": "neutral"} for cid in options}

    def unnamed_here(self):
        return [c for c, i in self.seen_data.items() if i["name"] == "unknown"]

    def candidate_names(self, cid):
        return list(self.options.get(cid, ()))

    def seconds_since_met(self, _cid):
        return 130


class Window(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as err:
            self.skipTest(str(err))
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.saved = []
        self.gui = types.SimpleNamespace(
            window=self.root, _track_toplevel=lambda w: None, _apply_topmost=lambda w: None,
            apply_edmc_theme=lambda w: None, _move_popup=lambda *a: None, save_commanders=self.saved.extend,
        )
        both = ["Al", "Bob"]
        self.history = FakeHistory({"1": both, "2": both})
        p = patch.object(naming_window, "history_inst", self.history)
        p.start()
        self.addCleanup(p.stop)
        self.w = naming_window.NamingWindow(self.gui, "2")

    def buttons(self, cid):
        return [b.cget("text") for b in self.w.rows[cid].picks.winfo_children()]

    def test_pick_fills_the_other_and_saves_both(self):
        self.assertEqual(list(self.w.rows), ["2", "1"])
        self.assertEqual(self.buttons("1"), ["Al", "Bob"])
        self.w.pick("2", "Al")
        self.assertEqual(self.w.rows["1"].name.get(), "Bob")
        self.assertEqual(self.buttons("1"), ["Bob"])
        self.w.save()
        self.assertEqual(self.saved, [("2", "Al", "neutral"), ("1", "Bob", "neutral")])

    def test_changing_the_pick_changes_the_rest(self):
        self.w.pick("2", "Al")
        self.w.pick("2", "Bob")
        self.assertEqual(self.w.rows["1"].name.get(), "Al")
        self.w.rows["2"].name.set("")
        self.assertEqual(self.w.rows["1"].name.get(), "")

    def test_same_name_twice_is_refused(self):
        self.w.rows["1"].name.set("Zed")
        self.w.rows["2"].name.set("zed")
        self.w.save()
        self.assertEqual(self.saved, [])
        self.assertTrue(self.w.message.cget("text"))

    def test_refresh_adds_arrivals_and_locks_named_rows(self):
        self.w.rows["1"].name.set("Zed")
        self.history.seen_data["2"]["name"] = "Al"
        self.history.seen_data["3"] = {"name": "unknown", "sound": "neutral"}
        self.w._refresh()
        self.assertEqual(self.w.rows["1"].name.get(), "Zed")
        self.assertTrue(self.w.rows["2"].done)
        self.assertIn("3", self.w.rows)
        self.w.save()
        self.assertEqual(self.saved, [("1", "Zed", "neutral")])


if __name__ == "__main__":
    unittest.main()
