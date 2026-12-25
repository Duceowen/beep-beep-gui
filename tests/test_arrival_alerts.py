# -*- coding: utf-8 -*-
import os
import sys
import tempfile
import time
import types
import unittest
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
import overlay_announcer as overlay  # noqa: E402


def row(name="Bob", sound="neutral", seen=1, kills=0, cid="1"):
    return {"commander_id": cid, "name": name, "sound": sound, "seen_count": seen, "kills": kills}


class ArrivalLines(unittest.TestCase):
    def test_plain_arrival_is_unchanged(self):
        self.assertEqual(overlay._format_line(row()), "Commander Bob has jumped in")
        self.assertEqual(overlay._format_line(row(name="unknown")), "A commander has jumped in")

    def test_tag_and_history(self):
        self.assertEqual(
            overlay._format_line(row(sound="ganker", seen=14, kills=3)),
            "GANKER: Bob - seen 14x, killed 3x",
        )
        self.assertEqual(
            overlay._format_line(row(sound="quack", seen=2)),
            "Commander Bob has jumped in - seen 2x",
        )

    def test_missing_or_bad_counts(self):
        self.assertEqual(
            overlay._format_line({"commander_id": "1", "name": "Bob", "kills": "bad"}),
            "Commander Bob has jumped in",
        )

    def test_follow_up(self):
        self.assertEqual(overlay._format_line(row(seen=2), True), "That was Bob - seen 2x")


class OverlayMessage(unittest.TestCase):
    def setUp(self):
        self.sent = []
        overlay._active.clear()
        for p in (
            patch.object(overlay, "_send", self.sent.append),
            patch.object(overlay, "_initialised", True),
            patch.object(overlay.config, "get_config", lambda key, default=None: True),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(overlay.clear_connected)

    def test_color_per_tag(self):
        for sound, color in (
            ("foe", "#ff3b3b"), ("neutral", "#ff8c00"), ("quack", "#ff8c00"),
            ("ganker", "#4da6ff"), ("friend", "#13ec39"),
        ):
            overlay.clear_connected()
            overlay.announce_connected([row(sound=sound)])
            self.assertEqual(self.sent[-1]["color"], color, sound)

    def test_group_color_order(self):
        colors = []
        for cid, sound in enumerate(("friend", "ganker", "neutral", "foe")):
            overlay.announce_connected([row(sound=sound, cid=str(cid))])
            colors.append(self.sent[-1]["color"])
        self.assertEqual(colors, ["#13ec39", "#4da6ff", "#ff8c00", "#ff3b3b"])
        self.assertEqual(self.sent[-1]["text"].splitlines()[:2], ["FRIEND: Bob", "GANKER: Bob"])


class LateNames(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.m = commander_history.CommanderHistoryManager()
        self.m.plugin_dir = folder.name
        self.m.recorder.enabled_override = False
        self.shown, self.named, self.sounds = [], [], []
        self.m.subscribe_overlay(self.shown.extend)
        self.m.subscribe_named(self.named.extend)
        self.m.subscribe_sound(self.sounds.extend)
        self.location = commander_history.location
        self.location.instance.clear()
        self.location.wing = False
        self.addCleanup(self.location.instance.clear)
        self.m.seen_data = {"1": row(name="unknown")}

    def test_jump_arrival_reaches_the_overlay(self):
        self.m._emit_arrival("1", "new_arrival")
        self.assertEqual(len(self.sounds), 1)
        self.assertEqual(len(self.shown), 1)

    def test_named_once_without_a_second_sound(self):
        self.m._emit_arrival("1", "new_arrival")
        self.m._announce_late_names()
        self.assertEqual(self.named, [])
        self.m.seen_data["1"]["name"] = "Bob"
        self.m._announce_late_names()
        self.m._announce_late_names()
        self.assertEqual([e["name"] for e in self.named], ["Bob"])
        self.assertEqual(len(self.sounds), 1)

    def test_no_follow_up_after_they_leave(self):
        self.m._emit_arrival("1", "new_arrival")
        self.location.instance.clear()
        self.m.seen_data["1"]["name"] = "Bob"
        self.m._announce_late_names()
        self.assertEqual(self.named, [])

    def test_no_follow_up_when_you_typed_the_name(self):
        self.m._emit_arrival("1", "new_arrival")
        self.m.seen_data["1"]["name"] = "Bob"
        self.m.note_manual_name("1")
        self.m._announce_late_names()
        self.assertEqual(self.named, [])

    def test_no_follow_up_after_the_time_limit(self):
        self.m._emit_arrival("1", "new_arrival")
        self.m._awaiting_name["1"] = time.monotonic() - 601
        self.m.seen_data["1"]["name"] = "Bob"
        self.m._announce_late_names()
        self.assertEqual(self.named, [])

    def test_known_arrival_gets_no_follow_up(self):
        self.m.seen_data["1"]["name"] = "Bob"
        self.m._emit_arrival("1", "new_arrival")
        self.m._announce_late_names()
        self.assertEqual(self.named, [])

    def test_history_file_arrival_then_scan_name(self):
        """The normal path: a CommanderHistory row, then the name turns up."""
        self.m.seen_data = {}
        epoch = int(time.time()) + 11644473600
        data = {"Interactions": [{"CommanderID": 77, "Epoch": epoch, "Interactions": ["Met"]}]}
        self.m.save_seen_commanders = lambda: None
        with patch.object(self.location, "system", "Sol"), patch.object(
            self.m, "aggregate_most_recent_commanders", return_value=data
        ):
            self.m.aggregated_commanders()
        self.assertEqual([e["commander_id"] for e in self.shown], ["77"])
        self.m.seen_data["77"]["name"] = "Bob"
        self.m._announce_late_names()
        self.assertEqual([e["name"] for e in self.named], ["Bob"])


if __name__ == "__main__":
    unittest.main()
